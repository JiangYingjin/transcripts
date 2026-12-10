"""ZCode 会话：读取 ~/.zcode/cli/db/db.sqlite 的查询、格式化、导出与检索。"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from . import paths, zcode_index
from .projection import (
    Message,
    Part,
    RenderOpts,
    Turn,
    fmt_kb,
    render_patch,
    render_tool,
    select_turns,
    shrink_to_budget,
    trunc,
)

CHINA_TZ = ZoneInfo("Asia/Shanghai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"
DEFAULT_DB_PATH = os.path.expanduser("~/.zcode/cli/db/db.sqlite")
VISIBLE_TYPES = ("interactive", "fork")
AUX_TYPES = ("selection_side_chat", "subagent_child", "workflow_child", "nested_workflow_child")


def db_path() -> str:
    return os.path.expanduser(os.environ.get("TRANSCRIPTS_ZCODE_DB") or DEFAULT_DB_PATH)


def _connect(readonly: bool = True) -> sqlite3.Connection | None:
    path = db_path()
    if not os.path.isfile(path):
        return None
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    else:
        conn = sqlite3.connect(path, timeout=30)
        conn.execute("PRAGMA busy_timeout=15000")
    conn.row_factory = sqlite3.Row
    return conn


def _session_columns(conn: sqlite3.Connection) -> set[str]:
    try:
        return {row[1] for row in conn.execute("PRAGMA table_info(session)")}
    except sqlite3.OperationalError:
        return set()


def _has_task_type(conn: sqlite3.Connection) -> bool:
    return "task_type" in _session_columns(conn)


def _parse_since(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip()
    now = datetime.now(CHINA_TZ)
    try:
        if value.endswith("d"):
            days = int(value[:-1])
            return int((now - timedelta(days=days)).timestamp() * 1000)
        dt = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=CHINA_TZ)
        return int(dt.timestamp() * 1000)
    except (ValueError, TypeError):
        return None


def _project(directory: str | None, project_id: str | None) -> str:
    if directory:
        name = os.path.basename(directory.rstrip("/"))
        if name:
            return name
    return project_id or "default"


def _message_counts(conn: sqlite3.Connection, ids: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        ph = ",".join("?" * len(chunk))
        for sid, n in conn.execute(
            f"SELECT session_id, count(*) FROM message WHERE session_id IN ({ph}) GROUP BY session_id",
            chunk,
        ):
            counts[sid] = n
    return counts


def _row_to_dict(row: sqlite3.Row, conn: sqlite3.Connection, counts: dict[str, int]) -> dict:
    sid = row["id"]
    created = datetime.fromtimestamp((row["time_created"] or 0) / 1000, tz=CHINA_TZ)
    updated = datetime.fromtimestamp((row["time_updated"] or 0) / 1000, tz=CHINA_TZ)
    return {
        "id": sid,
        "title": (row["title"] or "").strip() or row["slug"] or sid,
        "project": _project(row["directory"], row["project_id"]),
        "directory": row["directory"] or "",
        "db_label": "zcode",
        "task_type": (row["task_type"] if "task_type" in row.keys() else None) or "interactive",  # noqa: SIM118
        "time_created": created.strftime(TIME_FMT),
        "time_created_ts": row["time_created"] or 0,
        "time_updated": updated.strftime(TIME_FMT),
        "time_updated_ts": row["time_updated"] or 0,
        "msg_count": counts.get(sid, 0),
        "hits": 0,
        "snippets": [],
    }


def _type_filter(show_all: bool, types: tuple[str, ...] | None) -> tuple[str, ...] | None:
    if types:
        return types
    if show_all:
        return None
    return VISIBLE_TYPES


def list_sessions(
    search_q: str | None = None,
    *,
    show_all: bool = False,
    limit: int | None = None,
    types: tuple[str, ...] | None = None,
    here: bool = False,
    since: str | None = None,
    include_current: bool = False,
    quiet: bool = False,
) -> list[dict]:
    if search_q:
        return search_sessions(
            search_q,
            show_all=show_all,
            limit=limit,
            types=types,
            here=here,
            since=since,
            include_current=include_current,
            quiet=quiet,
        )

    conn = _connect(readonly=True)
    if conn is None:
        return []
    try:
        cols = _session_columns(conn)
        where = []
        params: list = []
        if "time_deleted" in cols:
            where.append("time_deleted IS NULL")
        allowed = _type_filter(show_all, types)
        if allowed and "task_type" in cols:
            where.append("task_type IN (" + ",".join("?" * len(allowed)) + ")")
            params.extend(allowed)
        if here:
            directory = os.environ.get("ZCODE_PROJECT_DIR")
            workspace = os.environ.get("ZCODE_WORKSPACE_IDENTITY")
            if directory:
                where.append("directory = ?")
                params.append(directory)
            elif workspace and "workspace_id" in cols:
                where.append("workspace_id = ?")
                params.append(workspace)
        sql = (
            "SELECT id, title, slug, directory, project_id, time_created, time_updated"
            + (", task_type" if "task_type" in cols else "")
            + " FROM session"
            + (" WHERE " + " AND ".join(where) if where else "")
            + " ORDER BY time_updated DESC"
        )
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        counts = _message_counts(conn, [r["id"] for r in rows])
        return [_row_to_dict(r, conn, counts) for r in rows]
    finally:
        conn.close()


def search_sessions(
    query: str,
    *,
    show_all: bool = False,
    limit: int | None = None,
    types: tuple[str, ...] | None = None,
    here: bool = False,
    since: str | None = None,
    include_current: bool = False,
    quiet: bool = False,
) -> list[dict]:
    current = None if include_current else os.environ.get("ZCODE_SESSION_ID")
    here_dir = os.environ.get("ZCODE_PROJECT_DIR") if here else None
    here_workspace = os.environ.get("ZCODE_WORKSPACE_IDENTITY") if here else None
    allowed = _type_filter(show_all, types)
    since_ms = _parse_since(since)

    conn = _connect(readonly=False)
    if conn is not None:
        try:
            stats = zcode_index.sync(conn)
            if not quiet and stats.get("rebuilt"):
                print(
                    f"[transcripts] zcode 索引已重建：{stats['indexed_parts']} parts / "
                    f"{stats['indexed_grams']} grams / {stats['seconds']}s",
                    file=sys.stderr,
                    flush=True,
                )
            rows = zcode_index.search(
                conn,
                query,
                types=allowed,
                exclude_session_id=current,
                since_ms=since_ms,
                here_dir=here_dir,
                here_workspace=here_workspace,
                limit=limit,
            )
            return _attach_meta(conn, rows)
        except (sqlite3.Error, OSError):
            pass
        finally:
            conn.close()

    # 索引不可写/损坏：降级为过滤后的 LIKE
    conn = _connect(readonly=True)
    if conn is None:
        return []
    try:
        rows = zcode_index.search_fallback(
            conn,
            query,
            types=allowed,
            exclude_session_id=current,
            limit=limit,
        )
        return _attach_meta(conn, rows)
    finally:
        conn.close()


def _attach_meta(conn: sqlite3.Connection, rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    ids = [r["id"] for r in rows]
    counts = _message_counts(conn, ids)
    cols = _session_columns(conn)
    meta: dict[str, sqlite3.Row] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        ph = ",".join("?" * len(chunk))
        select = "id, title, slug, directory, project_id, time_created, time_updated"
        if "task_type" in cols:
            select += ", task_type"
        for row in conn.execute(f"SELECT {select} FROM session WHERE id IN ({ph})", chunk):
            meta[row["id"]] = row
    out = []
    for item in rows:
        row = meta.get(item["id"])
        if not row:
            continue
        base = _row_to_dict(row, conn, counts)
        base["hits"] = item.get("hits", 0)
        base["snippets"] = item.get("snippets", [])
        out.append(base)
    return out


def get_session_meta(session_id: str) -> dict | None:
    conn = _connect(readonly=True)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT title, slug, directory, project_id, time_created FROM session WHERE id=?",
            (session_id,),
        ).fetchone()
        if not row:
            return None
        created = datetime.fromtimestamp((row["time_created"] or 0) / 1000, tz=CHINA_TZ)
        return {
            "title": (row["title"] or "").strip() or row["slug"] or session_id,
            "created": created,
            "directory": row["directory"] or "",
        }
    finally:
        conn.close()


def _text_by_message(conn: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    """批量取消息的正文（只保留真实 text part，按 part 顺序拼接）。"""
    texts: dict[str, list[str]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        ph = ",".join("?" * len(chunk))
        rows = conn.execute(
            f"SELECT message_id, data FROM part WHERE message_id IN ({ph}) "
            "AND json_extract(data,'$.type')='text' "
            "AND coalesce(json_extract(data,'$.synthetic'),0)=0 "
            "AND coalesce(json_extract(data,'$.ignored'),0)=0 "
            "ORDER BY sequence, id",
            chunk,
        )
        for mid, data in rows:
            try:
                text = (json.loads(data) or {}).get("text") or ""
            except (TypeError, json.JSONDecodeError):
                continue
            if text.strip():
                texts.setdefault(mid, []).append(text.strip())
    return {mid: "\n\n".join(parts) for mid, parts in texts.items()}


def _assistant_tail(text: str, chars: int = 100) -> str:
    text = text.strip()
    if len(text) <= chars * 2:
        return text
    return text[:chars] + " …… " + text[-chars:]


def _attach_assistant_tails(conn: sqlite3.Connection, rows: list[dict]) -> None:
    """为每条 prompt 找同一 turn 内最后一条 assistant 回复的头尾摘要。"""
    by_session: dict[str, list[dict]] = {}
    for row in rows:
        by_session.setdefault(row["session_id"], []).append(row)

    for sid, items in by_session.items():
        base_sql = (
            "SELECT id, json_extract(data,'$.role') role, "
            "json_extract(data,'$.semantics.kind') kind "
            "FROM message WHERE session_id=? ORDER BY "
        )
        try:
            msgs = conn.execute(base_sql + "sequence, time_created, id", (sid,)).fetchall()
        except sqlite3.Error:
            try:
                msgs = conn.execute(base_sql + "time_created, id", (sid,)).fetchall()
            except sqlite3.Error:
                continue
        pos = {m["id"]: i for i, m in enumerate(msgs)}
        pending: dict[str, str] = {}
        for item in items:
            idx = pos.get(item["message_id"])
            if idx is None:
                continue
            target = None
            for j in range(idx + 1, len(msgs)):
                role = (msgs[j]["role"] or "").lower()
                kind = msgs[j]["kind"]
                if role == "user" and kind in (None, "", "user_prompt"):
                    break
                if role == "assistant" and kind in (None, "", "assistant_response", "timeline_event"):
                    target = msgs[j]["id"]
            if target:
                pending[target] = item["message_id"]

        if not pending:
            continue
        texts = _text_by_message(conn, list(pending))
        by_message = {item["message_id"]: item for item in items}
        for asst_id, prompt_id in pending.items():
            by_message[prompt_id]["assistant"] = _assistant_tail(texts.get(asst_id, ""))


def recent_prompts(
    since_ms: int | None = None,
    *,
    limit: int | None = None,
    show_all: bool = False,
    here: bool = False,
    with_assistant: bool = False,
) -> list[dict]:
    """最近的用户 prompts（排除系统提醒、压缩摘要、子代理/侧聊等）。

    返回按时间倒序；`limit` 为 SQL 候选上限（调用方通常放大后自行截断）。
    """
    conn = _connect(readonly=True)
    if conn is None:
        return []
    try:
        cols = _session_columns(conn)
        where = [
            "json_extract(m.data,'$.role')='user'",
            (
                "coalesce(json_extract(m.data,'$.semantics.kind'),'user_prompt')"
                " IN ('','user_prompt')"
            ),
            "coalesce(json_extract(m.data,'$.visibility'),'') != 'model-only'",
        ]
        params: list = []
        if since_ms:
            where.append("m.time_created >= ?")
            params.append(since_ms)
        if "time_deleted" in cols:
            where.append("s.time_deleted IS NULL")
        allowed = _type_filter(show_all, None)
        if allowed and "task_type" in cols:
            where.append("coalesce(s.task_type,'interactive') IN (" + ",".join("?" * len(allowed)) + ")")
            params.extend(allowed)
        if here:
            directory = os.environ.get("ZCODE_PROJECT_DIR")
            workspace = os.environ.get("ZCODE_WORKSPACE_IDENTITY")
            if directory:
                where.append("s.directory = ?")
                params.append(directory)
            elif workspace and "workspace_id" in cols:
                where.append("s.workspace_id = ?")
                params.append(workspace)

        sql = (
            "SELECT m.id, m.session_id, m.time_created, s.title, s.slug, s.directory, s.project_id "
            "FROM message m JOIN session s ON s.id=m.session_id "
            "WHERE " + " AND ".join(where) + " ORDER BY m.time_created DESC"
        )
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        if not rows:
            return []

        texts = _text_by_message(conn, [r["id"] for r in rows])
        out: list[dict] = []
        for row in rows:
            text = texts.get(row["id"], "").strip()
            if not text:
                continue
            ts = row["time_created"] or 0
            out.append(
                {
                    "time": datetime.fromtimestamp(ts / 1000, tz=CHINA_TZ).strftime(TIME_FMT),
                    "time_ts": ts / 1000,
                    "source": "zcode",
                    "session_id": row["session_id"],
                    "session_title": (row["title"] or "").strip() or row["slug"] or row["session_id"],
                    "project": _project(row["directory"], row["project_id"]),
                    "text": text,
                    "message_id": row["id"],
                    "assistant": "",
                }
            )
        if with_assistant:
            _attach_assistant_tails(conn, out)
        return out
    finally:
        conn.close()


def strip_agent_frame(text: str) -> str:
    marker = "report follows:"
    idx = text.find(marker)
    if idx != -1:
        text = text[idx + len(marker) :]
    return "\n".join(line.removeprefix("  ") for line in text.splitlines()).strip()


def _render_part(part: Part, opts: RenderOpts, *, include_synthetic: bool) -> str:
    p = part.pdata
    ptype = part.kind
    if ptype == "text":
        text = p.get("text") or ""
        if not text.strip():
            return ""
        if p.get("synthetic") and not include_synthetic:
            return ""
        return text
    if ptype == "reasoning":
        if opts.reasoning == "off":
            return ""
        text = p.get("text") or ""
        if not text.strip():
            return ""
        return f"[推理] {trunc(text, opts.reasoning_limit)}"
    if ptype == "tool":
        return render_tool(p, opts, strip_agent=True)
    if ptype == "patch":
        return render_patch(p, opts)
    if ptype == "timeline":
        ttype = p.get("timelineType")
        if ttype == "model_change":
            model = (p.get("toModel") or {}).get("label") or (p.get("toModel") or {}).get("modelID")
            return f"[模型切换 → {model or '?'}]"
        if ttype == "context_compaction":
            return "[上下文压缩]"
        if ttype == "session_fork":
            return "[会话分叉]"
        if ttype == "goal_verification":
            return "[目标校验]"
        return ""
    if ptype == "compaction":
        return "[上下文压缩]"
    if ptype == "file":
        name = p.get("filename") or os.path.basename(p.get("url") or "")
        return f"[附件: {name}]" if name else ""
    return ""


def _render_turns(turns: list[Turn], opts: RenderOpts, *, include_synthetic: bool) -> str:
    lines: list[str] = []
    for turn in turns:
        for msg in turn.messages:
            content = [_render_part(p, opts, include_synthetic=include_synthetic) for p in msg.parts]
            body = "\n\n".join(x for x in content if x and x.strip())
            if body:
                lines.append("## User" if msg.role == "user" else "## Assistant")
                lines.append("")
                lines.append(body)
                lines.append("")
    return "\n".join(lines)


def _collect_turns(conn: sqlite3.Connection, session_id: str) -> list[Turn]:
    """按「真实 user prompt」切分轮次；parts 按 part 顺序挂在消息上。"""
    cur = conn.execute(
        "SELECT id, data, time_created, sequence FROM message "
        "WHERE session_id=? ORDER BY sequence, time_created, id",
        (session_id,),
    )
    messages = cur.fetchall()
    cur.close()
    cur = conn.execute(
        "SELECT message_id, data, sequence, time_created, id FROM part "
        "WHERE session_id=? ORDER BY sequence, time_created, id",
        (session_id,),
    )
    parts = cur.fetchall()
    cur.close()
    by_message: dict[str, list[Part]] = {}
    for part in parts:
        try:
            pdata = json.loads(part["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        by_message.setdefault(part["message_id"], []).append(
            Part(kind=pdata.get("type", ""), pdata=pdata)
        )

    turns: list[Turn] = []
    current = Turn(index=0, is_prompt=False)
    prompt_index = 0
    for msg in messages:
        try:
            mdata = json.loads(msg["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        role = (mdata.get("role") or "").lower()
        if role not in ("user", "assistant"):
            continue
        if (mdata.get("visibility") or "") == "model-only":
            continue
        kind = (mdata.get("semantics") or {}).get("kind")
        if role == "user" and kind not in (None, "user_prompt", "compact_summary"):
            continue
        if role == "assistant" and kind not in (None, "assistant_response", "timeline_event"):
            continue
        if role == "user" and kind in (None, "", "user_prompt"):
            prompt_index += 1
            if current.messages:
                turns.append(current)
            current = Turn(index=prompt_index, is_prompt=True)
        current.messages.append(
            Message(role=role, parts=by_message.get(msg["id"], []))
        )
    if current.messages:
        turns.append(current)
    return turns


def _first_prompt_text(turns: list[Turn], limit: int = 120) -> str:
    """会话第一条真实 user prompt 的一行摘要（给 tail 提供任务起点）。"""
    for turn in turns:
        for msg in turn.messages:
            if msg.role != "user":
                continue
            for part in msg.parts:
                if part.kind != "text" or part.pdata.get("synthetic"):
                    continue
                text = (part.pdata.get("text") or "").strip()
                if text:
                    flat = " ".join(text.split())
                    return flat[:limit] + ("…" if len(flat) > limit else "")
    return ""


def format_session(
    session_id: str,
    *,
    full: bool = False,
    include_synthetic: bool = False,
    last: int | None = None,
    turn: int | None = None,
    turns_range: tuple[int, int] | None = None,
    brief: bool = False,
    tools: str | None = None,
    reasoning: str | None = None,
    max_chars: int | None = None,
    first_prompt_preview: bool = False,
    next_steps: bool = False,
) -> str:
    conn = _connect(readonly=True)
    if conn is None:
        return "（数据库不存在）"
    try:
        srow = conn.execute("SELECT * FROM session WHERE id=?", (session_id,)).fetchone()
        if not srow:
            return "（会话不存在）"
        title = (srow["title"] or "").strip() or srow["slug"] or session_id
        directory = srow["directory"] or ""
        created = datetime.fromtimestamp((srow["time_created"] or 0) / 1000, tz=CHINA_TZ)
        updated = datetime.fromtimestamp((srow["time_updated"] or 0) / 1000, tz=CHINA_TZ)
        task_type = srow["task_type"] if "task_type" in srow.keys() else "interactive"  # noqa: SIM118

        meta = [
            f"项目：{_project(directory, srow['project_id'])}",
            f"类型：{task_type or 'interactive'}",
            "来源：zcode",
            f"创建时间：{created.strftime(TIME_FMT)}",
            f"更新时间：{updated.strftime(TIME_FMT)}",
        ]
        if directory:
            meta.insert(1, f"工作区：{directory}")

        all_turns = _collect_turns(conn, session_id)
        selected, scope_desc = select_turns(
            all_turns, last=last, turn=turn, turns_range=turns_range
        )
        opts = RenderOpts.from_flags(full=full, brief=brief, tools=tools, reasoning=reasoning)
        dropped = 0
        shrunk = False
        if max_chars:
            selected, dropped, shrunk = shrink_to_budget(
                selected,
                lambda turns, o: _render_turns(turns, o, include_synthetic=include_synthetic),
                opts,
                max_chars,
            )

        body = _render_turns(selected, opts, include_synthetic=include_synthetic)
        lines = [f"# {title}", " ｜ ".join(meta), ""]

        projected = (
            scope_desc is not None
            or brief
            or tools is not None
            or reasoning is not None
            or max_chars is not None
        )
        if projected:
            base_opts = RenderOpts.from_flags()
            base_chars = len(_render_turns(all_turns, base_opts, include_synthetic=include_synthetic))
            out_chars = len(body)
            ratio = f"-{(1 - out_chars / base_chars) * 100:.1f}%" if base_chars else "-0%"
            parts = []
            if scope_desc:
                parts.append(scope_desc)
            parts.append(f"工具={opts.tools}")
            parts.append(f"推理={opts.reasoning}")
            if shrunk:
                parts.append("预算降级")
            if dropped:
                parts.append(f"丢弃最早 {dropped} 轮")
            note = f" ｜ 正文 {fmt_kb(base_chars)} → {fmt_kb(out_chars)}（{ratio}）"
            if max_chars and out_chars > max_chars:
                note += f" ｜ 已到最小投影仍超预算（目标 {fmt_kb(max_chars)}）"
            lines.append("投影：" + " ｜ ".join(parts) + note)
            lines.append("")

        # tail 场景：最后几轮常是碎片交互，补一行首轮请求提供任务起点
        if first_prompt_preview and not any(t.index == 1 for t in selected):
            preview = _first_prompt_text(all_turns)
            if preview:
                lines.append(f"首轮请求：{preview}")
                lines.append("")

        # 范围提示：让调用方知道只看到一部分、以及如何看更多
        if next_steps:
            total_prompts = sum(1 for t in all_turns if t.is_prompt)
            shown_prompts = sum(1 for t in selected if t.is_prompt)
            if shown_prompts < total_prompts:
                lines.append(
                    f"提示：仅显示最后 {shown_prompts}/{total_prompts} 轮。"
                    "更多轮次用 `-n N`；全部对话正文用 `dialog <id>`。"
                )
                lines.append("")

        if body:
            lines.append(body)
        return "\n".join(lines)
    finally:
        conn.close()


def _safe_title(title: str) -> str:
    return "".join(c if c.isalnum() or c in " _-." else "_" for c in title).strip()[:60]


def format_info(session_id: str, *, max_turns: int = 20) -> str:
    """会话概览：规模统计 + 每轮 user prompt 首行 + 最后一条回复的末尾。"""
    conn = _connect(readonly=True)
    if conn is None:
        return "（数据库不存在）"
    try:
        srow = conn.execute("SELECT * FROM session WHERE id=?", (session_id,)).fetchone()
        if not srow:
            return "（会话不存在）"
        title = (srow["title"] or "").strip() or srow["slug"] or session_id
        directory = srow["directory"] or ""
        created = datetime.fromtimestamp((srow["time_created"] or 0) / 1000, tz=CHINA_TZ)
        updated = datetime.fromtimestamp((srow["time_updated"] or 0) / 1000, tz=CHINA_TZ)
        task_type = srow["task_type"] if "task_type" in srow.keys() else "interactive"  # noqa: SIM118

        turns = _collect_turns(conn, session_id)
        prompts = [t for t in turns if t.is_prompt]
        tool_calls = tool_errors = 0
        text_chars = 0
        for turn in turns:
            for msg in turn.messages:
                for part in msg.parts:
                    if part.kind == "tool":
                        tool_calls += 1
                        if (part.pdata.get("state") or {}).get("error"):
                            tool_errors += 1
                    elif part.kind == "text" and not part.pdata.get("synthetic"):
                        text_chars += len(part.pdata.get("text") or "")

        lines = [f"# {title}"]
        meta = [f"项目：{_project(directory, srow['project_id'])}", f"类型：{task_type or 'interactive'}", "来源：zcode"]
        if directory:
            meta.insert(1, f"工作区：{directory}")
        lines.append(" ｜ ".join(meta))
        lines.append(f"创建：{created.strftime(TIME_FMT)} ｜ 更新：{updated.strftime(TIME_FMT)}")
        msg_count = sum(len(t.messages) for t in turns)
        scale = f"规模：{len(prompts)} 轮 ｜ 消息 {msg_count} 条 ｜ 正文 {fmt_kb(text_chars)}"
        if tool_calls:
            scale += f" ｜ 工具 {tool_calls} 次"
            if tool_errors:
                scale += f"（失败 {tool_errors}）"
        lines.append(scale)
        lines.append("")

        lines.append("## 轮次")
        for turn in prompts[:max_turns]:
            lines.append(f"{turn.index}. {_first_prompt_text([turn], 80)}")
        if len(prompts) > max_turns:
            lines.append(f"…（共 {len(prompts)} 轮，仅列前 {max_turns} 条）")
        lines.append("")

        last_reply = ""
        for turn in reversed(turns):
            for msg in reversed(turn.messages):
                if msg.role != "assistant":
                    continue
                for part in reversed(msg.parts):
                    if part.kind == "text" and not part.pdata.get("synthetic"):
                        text = (part.pdata.get("text") or "").strip()
                        if text:
                            last_reply = text
                            break
                if last_reply:
                    break
            if last_reply:
                break
        if last_reply:
            if len(last_reply) > 300:
                last_reply = "…" + last_reply[-300:]
            lines.append("## 最后回复")
            lines.append(last_reply)
            lines.append("")
        lines.append("提示：读全部对话正文用 `dialog <id>`；只看末尾用 `tail <id>`。")
        return "\n".join(lines)
    finally:
        conn.close()


def save_session(session_id: str, output_dir: str | None = None) -> str:
    output_dir = output_dir or paths.export_dir()
    body = format_session(session_id, full=True)
    if body in ("会话不存在", "（会话不存在）", "（数据库不存在）"):
        raise FileNotFoundError(f"会话不存在: {session_id}")
    os.makedirs(output_dir, exist_ok=True)
    meta = get_session_meta(session_id)
    title = meta["title"] if meta else session_id
    created = meta["created"].strftime("%Y%m%d") if meta else ""
    suffix = f"_{created}" if created else ""
    path = os.path.join(output_dir, f"zcode_{_safe_title(title)}{suffix}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


def index_stats(rebuild: bool = False) -> dict:
    conn = _connect(readonly=False)
    if conn is None:
        raise RuntimeError(f"ZCode 数据库不存在: {db_path()}")
    try:
        return zcode_index.sync(conn, rebuild=rebuild)
    finally:
        conn.close()


def session_exists(session_id: str) -> bool:
    conn = _connect(readonly=True)
    if conn is None:
        return False
    try:
        return conn.execute("SELECT 1 FROM session WHERE id=?", (session_id,)).fetchone() is not None
    finally:
        conn.close()