"""KiloCode 会话: 从 SQLite 数据库中查询与格式化会话记录。"""

import json
import os
import sqlite3
from datetime import datetime
from zoneinfo import ZoneInfo

from . import paths
from .projection import (
    Message,
    Part,
    RenderOpts,
    Turn,
    fmt_kb,
    render_patch,
    render_tool_summary,
    select_turns,
    shrink_to_budget,
    trunc,
)
from .textutil import CJK, fold, like_escape, parse_terms, term_grams

CHINA_TZ = ZoneInfo("Asia/Shanghai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"

KILO_DB_PATHS = [
    ("kilo", os.path.expanduser("~/.local/share/kilo/kilo.db")),
    ("opencode", os.path.expanduser("~/.local/share/opencode/opencode.db")),
    ("kilo-server", os.path.expanduser("~/.local/share/kilo-server/kilo/kilo.db")),
    ("opencode-server", os.path.expanduser("~/.local/share/kilo-server/opencode/opencode.db")),
]

KILO_PROJECT_NAMES: dict[str, dict[str, tuple[str, str]]] = {}


def _each_db():
    for label, db_path in KILO_DB_PATHS:
        if os.path.isfile(db_path):
            db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            yield label, db
            db.close()


def _load_projects_for_db(db) -> dict[str, tuple[str, str]]:
    projects = {}
    try:
        rows = db.execute("SELECT id, name, worktree FROM project").fetchall()
        for r in rows:
            name = r["name"] or os.path.basename(r["worktree"]) or "unknown"
            projects[r["id"]] = (name, r["worktree"])
    except sqlite3.OperationalError:
        pass
    return projects


def _ensure_projects():
    if KILO_PROJECT_NAMES:
        return
    for label, db_path in KILO_DB_PATHS:
        if os.path.isfile(db_path):
            db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            db.row_factory = sqlite3.Row
            try:
                KILO_PROJECT_NAMES[label] = _load_projects_for_db(db)
            finally:
                db.close()


def _session_title(session_row) -> str:
    t = (session_row["title"] or "").strip()
    if t:
        return t
    return session_row["slug"] or session_row["id"]


def _project_name(project_id: str, db_label: str) -> str:
    _ensure_projects()
    projects = KILO_PROJECT_NAMES.get(db_label, {})
    info = projects.get(project_id)
    return info[0] if info else project_id


def _message_count(db, session_id: str) -> int:
    try:
        (cnt,) = db.execute(
            "SELECT count(*) FROM message WHERE session_id=?", (session_id,)
        ).fetchone()
        return cnt
    except sqlite3.OperationalError:
        return 0


def _has_bigram_table(db) -> bool:
    try:
        row = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='recall_bigram'"
        ).fetchone()
        return row is not None
    except sqlite3.OperationalError:
        return False


def _is_pure_cjk(term: str) -> bool:
    return bool(term) and all(CJK.match(ch) for ch in term)


def _filter_candidates_like(db, session_ids: set[str], term: str) -> set[str]:
    """在候选会话内用 SQL LIKE 预筛某个词（正文任意 part），避免把全部候选
    会话的 part 都读进 Python 再 fold。"""
    if not session_ids:
        return set()
    ids = sorted(session_ids)
    matched: set[str] = set()
    like = f"%{like_escape(term)}%"
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        ph = ",".join("?" * len(chunk))
        sql = (
            "SELECT DISTINCT p.session_id FROM part p "
            "JOIN message m ON m.id=p.message_id AND m.session_id=p.session_id "
            f"WHERE p.session_id IN ({ph}) "
            "AND json_extract(p.data,'$.type')='text' "
            "AND coalesce(json_extract(p.data,'$.synthetic'),0)=0 "
            "AND coalesce(json_extract(p.data,'$.ignored'),0)=0 "
            "AND json_extract(m.data,'$.role') IN ('user','assistant') "
            "AND json_extract(p.data,'$.text') LIKE ? ESCAPE '\\'"
        )
        for (sid,) in db.execute(sql, (*chunk, like)):
            matched.add(sid)
    return matched


def _search_session_ids(db, terms: list[str]) -> set[str] | None:
    """CJK 词走 recall_bigram 候选 + 精确校验；无 CJK/无索引时返回 None 走旧 LIKE 路径。"""
    cjk_terms = [t for t in terms if term_grams(t)]
    if not cjk_terms or not _has_bigram_table(db):
        return None

    candidate: set[str] | None = None
    for term in cjk_terms:
        grams = term_grams(term)
        ph = ",".join("?" * len(grams))
        rows = db.execute(
            "SELECT p.session_id FROM recall_bigram rb JOIN part p ON p.rowid=rb.rowid "
            f"WHERE rb.gram IN ({ph}) GROUP BY rb.rowid HAVING count(DISTINCT rb.gram)=?",
            (*grams, len(grams)),
        ).fetchall()
        matched = {r[0] for r in rows}
        candidate = matched if candidate is None else candidate & matched
        if not candidate:
            break
    if candidate is None:
        candidate = set()

    # 标题/slug 命中也纳入候选
    title_rows: dict[str, tuple[str, str]] = {}
    for term in terms:
        like = f"%{like_escape(term)}%"
        for sid, title, slug in db.execute(
            "SELECT id, title, slug FROM session "
            "WHERE title LIKE ? ESCAPE '\\' OR slug LIKE ? ESCAPE '\\'",
            (like, like),
        ):
            title_rows[sid] = (title or "", slug or "")
    if not candidate and not title_rows:
        return set()

    title_ok = {
        sid for sid, (title, slug) in title_rows.items()
        if all(term in fold(title + " " + slug) for term in terms)
    }

    # 2 字纯 CJK 词只有一个 bigram，倒排交集本身精确；3+ 字纯 CJK 或含
    # Latin/数字的混合词则对 body text 做 SQL LIKE（大小写不敏感、子串精确）。
    filtered = set(candidate)
    for term in terms:
        if _is_pure_cjk(term) and len(term_grams(term)) <= 1:
            continue
        filtered = _filter_candidates_like(db, filtered, term)
        if not filtered:
            return title_ok
    return filtered | title_ok


def list_sessions(search_q: str | None = None, show_all: bool = False, fav_only: bool = False) -> list[dict]:
    favorited_ids = None
    if fav_only:
        favorited_ids = get_favorited_ids()
        if not favorited_ids:
            return []

    all_sessions = []
    for db_label, db in _each_db():
        if not show_all and db_label in ("kilo-server", "opencode-server"):
            continue
        try:
            where = ""
            params = []
            if search_q:
                terms = parse_terms(search_q)
                matched_ids = _search_session_ids(db, terms) if terms else set()
                if matched_ids is not None:
                    if not matched_ids:
                        rows = []
                    else:
                        ids = sorted(matched_ids)
                        chunks = []
                        for i in range(0, len(ids), 500):
                            chunk = ids[i : i + 500]
                            chunks.append("s.id IN (" + ",".join("?" * len(chunk)) + ")")
                            params.extend(chunk)
                        where = "WHERE " + " OR ".join(chunks)
                        rows = db.execute(
                            f"""SELECT s.id, s.project_id, s.title, s.slug,
                                       s.time_created, s.time_updated
                                FROM session s {where}
                                ORDER BY s.time_updated DESC""",
                            params,
                        ).fetchall()
                else:
                    # 纯 Latin/1 字查询没有 bigram 候选，退化为标题/slug/message
                    # 元数据的逐词 AND（与 ZCode/Kilo CJK 路径的空格语义一致）。
                    clauses = []
                    params = []
                    for term in terms:
                        like = f"%{like_escape(term)}%"
                        clauses.append(
                            "(s.title LIKE ? ESCAPE '\\' OR s.slug LIKE ? ESCAPE '\\' "
                            "OR EXISTS (SELECT 1 FROM message m WHERE m.session_id = s.id "
                            "AND m.data LIKE ? ESCAPE '\\'))"
                        )
                        params.extend([like, like, like])
                    where = "WHERE " + " AND ".join(clauses) if clauses else ""
                    rows = db.execute(
                        f"""SELECT s.id, s.project_id, s.title, s.slug,
                                   s.time_created, s.time_updated
                            FROM session s {where}
                            ORDER BY s.time_updated DESC""",
                        params,
                    ).fetchall()
            else:
                rows = db.execute(
                    """SELECT s.id, s.project_id, s.title, s.slug,
                               s.time_created, s.time_updated
                        FROM session s
                        ORDER BY s.time_updated DESC"""
                ).fetchall()
            for r in rows:
                if favorited_ids is not None and r["id"] not in favorited_ids:
                    continue
                all_sessions.append({
                    "id": r["id"],
                    "title": _session_title(r),
                    "project": _project_name(r["project_id"], db_label),
                    "db_label": db_label,
                    "time_created": datetime.fromtimestamp(r["time_created"] / 1000, tz=CHINA_TZ).strftime(TIME_FMT),
                    "time_created_ts": r["time_created"],
                    "time_updated": datetime.fromtimestamp(r["time_updated"] / 1000, tz=CHINA_TZ).strftime(TIME_FMT),
                    "time_updated_ts": r["time_updated"],
                    "msg_count": _message_count(db, r["id"]),
                })
        except sqlite3.OperationalError:
            pass

    all_sessions.sort(key=lambda x: x["time_updated_ts"], reverse=True)
    return all_sessions


def _text_by_message(db, ids: list[str]) -> dict[str, str]:
    """批量取消息正文（只保留真实 text part，按插入顺序拼接）。"""
    texts: dict[str, list[str]] = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        ph = ",".join("?" * len(chunk))
        rows = db.execute(
            f"SELECT message_id, data FROM part WHERE message_id IN ({ph}) "
            "AND json_extract(data,'$.type')='text' "
            "AND coalesce(json_extract(data,'$.synthetic'),0)=0 "
            "AND coalesce(json_extract(data,'$.ignored'),0)=0 ORDER BY rowid",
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


def _attach_assistant_tails(db, rows: list[dict]) -> None:
    by_session: dict[str, list[dict]] = {}
    for row in rows:
        by_session.setdefault(row["session_id"], []).append(row)

    for sid, items in by_session.items():
        try:
            msgs = db.execute(
                "SELECT id, json_extract(data,'$.role') role FROM message "
                "WHERE session_id=? ORDER BY time_created, id",
                (sid,),
            ).fetchall()
        except sqlite3.OperationalError:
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
                if role == "user":
                    break
                if role == "assistant":
                    target = msgs[j]["id"]
            if target:
                pending[target] = item["message_id"]

        if not pending:
            continue
        texts = _text_by_message(db, list(pending))
        by_message = {item["message_id"]: item for item in items}
        for asst_id, prompt_id in pending.items():
            by_message[prompt_id]["assistant"] = _assistant_tail(texts.get(asst_id, ""))


def recent_prompts(
    since_ms: int | None = None,
    *,
    limit: int | None = None,
    show_all: bool = False,
    with_assistant: bool = False,
) -> list[dict]:
    """最近的用户 prompts（默认排除子代理会话）。

    返回按时间倒序；`limit` 为每个 DB 的候选上限。
    """
    out: list[dict] = []
    for db_label, db in _each_db():
        try:
            cols = {row[1] for row in db.execute("PRAGMA table_info(session)")}
            where = [
                "json_extract(m.data,'$.role')='user'",
                "coalesce(json_extract(m.data,'$.visibility'),'') != 'model-only'",
            ]
            params: list = []
            if since_ms:
                where.append("m.time_created >= ?")
                params.append(since_ms)
            if not show_all:
                if "parent_id" in cols:
                    where.append("s.parent_id IS NULL")
                where.append("coalesce(s.title,'') NOT LIKE '%subagent%'")
            sql = (
                "SELECT m.id, m.session_id, m.time_created, s.title, s.slug, s.project_id "
                "FROM message m JOIN session s ON s.id = m.session_id "
                "WHERE " + " AND ".join(where) + " ORDER BY m.time_created DESC"
            )
            if limit:
                sql += " LIMIT ?"
                params.append(limit)
            rows = db.execute(sql, params).fetchall()
            if not rows:
                continue

            texts = _text_by_message(db, [r["id"] for r in rows])
            db_rows: list[dict] = []
            for row in rows:
                text = texts.get(row["id"], "").strip()
                if not text:
                    continue
                ts = row["time_created"] or 0
                title = (row["title"] or "").strip() or row["slug"] or row["session_id"]
                db_rows.append(
                    {
                        "time": datetime.fromtimestamp(ts / 1000, tz=CHINA_TZ).strftime(TIME_FMT),
                        "time_ts": ts / 1000,
                        "source": db_label,
                        "session_id": row["session_id"],
                        "session_title": title,
                        "project": _project_name(row["project_id"], db_label),
                        "text": text,
                        "message_id": row["id"],
                        "assistant": "",
                    }
                )
            if with_assistant:
                _attach_assistant_tails(db, db_rows)
            out.extend(db_rows)
        except sqlite3.OperationalError:
            continue
    out.sort(key=lambda item: item["time_ts"], reverse=True)
    return out


def _collect_turns(db: sqlite3.Connection, session_id: str) -> list[Turn]:
    """按 user 消息切分轮次；parts 按 rowid 顺序挂在消息上。"""
    cur = db.execute(
        """SELECT id, data, time_created
           FROM message WHERE session_id=?
           ORDER BY time_created, id""",
        (session_id,),
    )
    msgs = cur.fetchall()
    cur.close()
    turns: list[Turn] = []
    current = Turn(index=0, is_prompt=False)
    prompt_index = 0
    for msg in msgs:
        try:
            mdata = json.loads(msg["data"])
        except (TypeError, json.JSONDecodeError):
            continue
        role = (mdata.get("role") or "").lower()
        if role not in ("user", "assistant"):
            continue
        if role == "user":
            prompt_index += 1
            if current.messages:
                turns.append(current)
            current = Turn(index=prompt_index, is_prompt=True)
        cur = db.execute(
            "SELECT data FROM part WHERE message_id=? ORDER BY rowid",
            (msg["id"],),
        )
        raw_parts = cur.fetchall()
        cur.close()
        collected: list[Part] = []
        for (pdata_raw,) in raw_parts:
            try:
                pdata = json.loads(pdata_raw)
            except (TypeError, json.JSONDecodeError):
                continue
            collected.append(Part(kind=pdata.get("type", ""), pdata=pdata))
        current.messages.append(Message(role=role, parts=collected))
    if current.messages:
        turns.append(current)
    return turns


def _render_kilo_tool(pdata: dict, opts: RenderOpts) -> str:
    """Kilo 的工具块：summary 与 ZCode 统一；short/full 保持历史格式与默认截断。"""
    if opts.tools == "off":
        return ""
    if opts.tools == "summary":
        return render_tool_summary(pdata)
    name = pdata.get("tool", "")
    state = pdata.get("state") or {}
    inp = state.get("input", {})
    out = state.get("output", "")
    err = state.get("error", "")
    snippet = f"[工具调用: {name}] 输入: {trunc(json.dumps(inp, ensure_ascii=False), opts.tool_in_limit)}"
    if out:
        snippet += f"\n输出: {trunc(out, opts.tool_out_limit)}"
    if err:
        snippet += f"\n错误: {trunc(err, opts.tool_err_limit)}"
    return snippet


def _render_part(part: Part, opts: RenderOpts) -> str:
    p = part.pdata
    ptype = part.kind
    if ptype == "tool":
        return _render_kilo_tool(p, opts)
    if ptype == "reasoning":
        if opts.reasoning == "off":
            return ""
        rtext = p.get("text", "")
        if rtext:
            return f"[推理] {trunc(rtext, opts.reasoning_limit)}"
        return ""
    if ptype == "patch":
        return render_patch(p, opts)
    return ""


def _render_turns(turns: list[Turn], opts: RenderOpts) -> str:
    lines: list[str] = []
    for turn in turns:
        for msg in turn.messages:
            content_parts: list[str] = []
            for part in msg.parts:
                if part.kind == "text":
                    # 保持历史行为：text part 无条件拼接（含空串）
                    content_parts.append(part.pdata.get("text", ""))
                elif part.kind in ("step-start", "step-finish"):
                    continue
                else:
                    rendered = _render_part(part, opts)
                    if rendered:
                        content_parts.append(rendered)
            content = "\n\n".join(content_parts)
            label = "## User" if msg.role == "user" else "## Assistant"
            lines.append(f"{label}\n\n{content}")
            lines.append("")
    return "\n".join(lines)


def _first_prompt_text(turns: list[Turn], limit: int = 120) -> str:
    """会话第一条 user 消息的一行摘要（给 tail 提供任务起点）。"""
    for turn in turns:
        for msg in turn.messages:
            if msg.role != "user":
                continue
            for part in msg.parts:
                if part.kind != "text":
                    continue
                text = (part.pdata.get("text") or "").strip()
                if text:
                    flat = " ".join(text.split())
                    return flat[:limit] + ("…" if len(flat) > limit else "")
    return ""


def format_session(
    session_id: str,
    *,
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
    lines = []
    for db_label, db in _each_db():
        try:
            srow = db.execute(
                "SELECT title, slug, project_id, time_created FROM session WHERE id=?",
                (session_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            continue
        if not srow:
            continue
        title = _session_title(srow)
        project = _project_name(srow["project_id"], db_label)
        created = datetime.fromtimestamp(srow["time_created"] / 1000, tz=CHINA_TZ).strftime(TIME_FMT)
        lines.append(f"# {title}")
        lines.append(f"项目：{project} ｜ 来源：{db_label} ｜ 创建时间：{created}")
        lines.append("")

        turns = _collect_turns(db, session_id)
        selected, scope_desc = select_turns(
            turns, last=last, turn=turn, turns_range=turns_range
        )
        opts = RenderOpts.from_flags(
            brief=brief, tools=tools, reasoning=reasoning, source="kilo"
        )
        dropped = 0
        shrunk = False
        if max_chars:
            selected, dropped, shrunk = shrink_to_budget(
                selected,
                lambda t, o: _render_turns(t, o),
                opts,
                max_chars,
            )

        body = _render_turns(selected, opts)
        projected = (
            scope_desc is not None
            or brief
            or tools is not None
            or reasoning is not None
            or max_chars is not None
        )
        if projected:
            base_chars = len(_render_turns(turns, RenderOpts.from_flags(source="kilo")))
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
            preview = _first_prompt_text(turns)
            if preview:
                lines.append(f"首轮请求：{preview}")
                lines.append("")

        # 范围提示：让调用方知道只看到一部分、以及如何看更多
        if next_steps:
            total_prompts = sum(1 for t in turns if t.is_prompt)
            shown_prompts = sum(1 for t in selected if t.is_prompt)
            if shown_prompts < total_prompts:
                lines.append(
                    f"提示：仅显示最后 {shown_prompts}/{total_prompts} 轮。"
                    "更多轮次用 `-n N`；全部对话正文用 `dialog <id>`。"
                )
                lines.append("")

        if body:
            lines.append(body)
        break

    if not lines:
        return "（会话不存在）"
    return "\n".join(lines)


def format_info(session_id: str, *, max_turns: int = 20) -> str:
    """会话概览：规模统计 + 每轮 user prompt 首行 + 最后一条回复的末尾。"""
    for db_label, db in _each_db():
        try:
            srow = db.execute(
                "SELECT title, slug, project_id, time_created FROM session WHERE id=?",
                (session_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            continue
        if not srow:
            continue
        title = _session_title(srow)
        project = _project_name(srow["project_id"], db_label)
        created = datetime.fromtimestamp(srow["time_created"] / 1000, tz=CHINA_TZ).strftime(TIME_FMT)
        turns = _collect_turns(db, session_id)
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
                    elif part.kind == "text":
                        text_chars += len(part.pdata.get("text") or "")

        lines = [f"# {title}", f"项目：{project} ｜ 来源：{db_label}", f"创建：{created}"]
        scale = (
            f"规模：{len(prompts)} 轮 ｜ 消息 {sum(len(t.messages) for t in turns)} 条"
            f" ｜ 正文 {fmt_kb(text_chars)}"
        )
        if tool_calls:
            scale += f" ｜ 工具 {tool_calls} 次"
            if tool_errors:
                scale += f"（失败 {tool_errors}）"
        lines.extend([scale, ""])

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
                    if part.kind == "text":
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
    return "（会话不存在）"


def get_session_meta(session_id: str) -> dict | None:
    for db_label, db in _each_db():
        try:
            srow = db.execute(
                "SELECT title, slug, time_created FROM session WHERE id=?",
                (session_id,),
            ).fetchone()
        except sqlite3.OperationalError:
            continue
        if srow:
            title = _session_title(srow)
            created = datetime.fromtimestamp(srow["time_created"] / 1000, tz=CHINA_TZ)
            return {"title": title, "created": created}
    return None


def _safe_title(title: str) -> str:
    return "".join(c if c.isalnum() or c in " _-." else "_" for c in title).strip()[:60]


def save_session(session_id: str, output_dir: str | None = None) -> str:
    output_dir = output_dir or paths.export_dir()
    body = format_session(session_id)
    if body == "（会话不存在）":
        raise FileNotFoundError(f"会话不存在: {session_id}")
    os.makedirs(output_dir, exist_ok=True)
    meta = get_session_meta(session_id)
    if meta:
        fname = f"{_safe_title(meta['title'])}_{meta['created'].strftime('%Y%m%d')}.md"
    else:
        fname = f"{session_id}.md"
    filepath = os.path.join(output_dir, fname)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write(body)
    return filepath


FAVORITES_AVAILABLE = False
_mysql_exec = None


def _mysql_connect():
    """收藏用的 MySQL 连接：全部通过环境变量配置，不依赖本机 Django 配置。"""
    import pymysql
    from pymysql.cursors import DictCursor

    kwargs = {
        "user": os.environ.get("TRANSCRIPTS_MYSQL_USER") or os.environ.get("USER") or "root",
        "password": os.environ.get("TRANSCRIPTS_MYSQL_PASSWORD", ""),
        "database": os.environ.get("TRANSCRIPTS_MYSQL_DATABASE", "default"),
        "cursorclass": DictCursor,
    }
    host = os.environ.get("TRANSCRIPTS_MYSQL_HOST")
    if host:
        kwargs["host"] = host
        kwargs["port"] = int(os.environ.get("TRANSCRIPTS_MYSQL_PORT", "3306"))
    else:
        kwargs["unix_socket"] = os.environ.get(
            "TRANSCRIPTS_MYSQL_SOCKET", "/var/run/mysqld/mysqld.sock"
        )
    return pymysql.connect(**kwargs)


def _init_mysql():
    global _mysql_exec, FAVORITES_AVAILABLE
    if FAVORITES_AVAILABLE or _mysql_exec is not None:
        return
    try:
        import pymysql  # noqa: F401

        def mysql_exec(sql, args=()):
            conn = _mysql_connect()
            try:
                with conn.cursor() as cur:
                    cur.execute(sql, args)
                    if sql.strip().upper().startswith("SELECT"):
                        return cur.fetchall()
                    conn.commit()
                    return []
            finally:
                conn.close()

        _mysql_exec = mysql_exec
        FAVORITES_AVAILABLE = True
    except Exception:
        FAVORITES_AVAILABLE = False


def get_favorited_ids() -> set[str]:
    _init_mysql()
    if not _mysql_exec:
        return set()
    try:
        rows = _mysql_exec("SELECT session_id FROM kilo_favorite ORDER BY created_at DESC")
        return {r["session_id"] for r in rows} if rows else set()
    except Exception:
        return set()


def toggle_favorite(session_id: str, title: str = "") -> bool:
    _init_mysql()
    if not _mysql_exec:
        raise RuntimeError("MySQL 不可用，无法操作收藏")
    existing = _mysql_exec("SELECT id FROM kilo_favorite WHERE session_id=%s", (session_id,))
    if existing:
        _mysql_exec("DELETE FROM kilo_favorite WHERE session_id=%s", (session_id,))
        return False
    _mysql_exec(
        "INSERT INTO kilo_favorite (session_id, title) VALUES (%s, %s)",
        (session_id, title or session_id),
    )
    return True


def list_favorites() -> list[dict]:
    _init_mysql()
    if not _mysql_exec:
        return []
    try:
        rows = _mysql_exec(
            "SELECT session_id, title, created_at FROM kilo_favorite ORDER BY created_at DESC"
        ) or []
        return [
            {"session_id": r["session_id"], "title": r["title"], "created_at": str(r.get("created_at") or "")}
            for r in rows
        ]
    except Exception:
        return []
