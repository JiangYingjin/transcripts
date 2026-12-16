"""Codex 会话：读取 ~/.codex 下的 JSONL / JSONL.ZST rollout 记录。"""

import io
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from . import paths
from .textutil import fold, parse_terms

CHINA_TZ = ZoneInfo("Asia/Shanghai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"
CODEX_HOME = os.path.expanduser("~/.codex")
SESSION_INDEX = os.path.join(CODEX_HOME, "session_index.jsonl")
SESSION_ROOTS = (
    os.path.join(CODEX_HOME, "sessions"),
    os.path.join(CODEX_HOME, "archived_sessions"),
)

# 长后缀在前：避免 ".jsonl.zst" 被当成 ".jsonl" 截断
SESSION_SUFFIXES = (".jsonl.zst", ".jsonl")
# zstandard 包不可用时的兜底二进制（PATH 之外再试常见绝对路径）
ZSTD_FALLBACKS = ("/usr/bin/zstd", "/usr/local/bin/zstd", "/usr/local/miniforge3/bin/zstd")

# Codex 每轮会把 AGENTS.md、环境信息等作为 user message 注入；检索/查看时排除，
# 否则每条会话都会命中同一批系统文本，真实用户请求会被淹没。
SYNTHETIC_USER_PREFIXES = (
    "# AGENTS.md instructions",
    "<INSTRUCTIONS>",
    "<environment_context",
    "<user_instructions",
    "<recommended_plugins",
    "<in-app-browser-context",
)


def _is_synthetic_user_text(text: str) -> bool:
    head = text.lstrip()
    return any(head.startswith(prefix) for prefix in SYNTHETIC_USER_PREFIXES)


def _is_synthetic_record(record: dict, text: str) -> bool:
    payload = record.get("payload") or {}
    return payload.get("role") == "user" and _is_synthetic_user_text(text)


def _strip_session_suffix(name: str) -> str:
    for suffix in SESSION_SUFFIXES:
        if name.endswith(suffix):
            return name[: -len(suffix)]
    return name


def _iter_lines(path: str):
    """按行产出文本；.jsonl.zst 流式解压，不整体载入内存。"""
    if path.endswith(".zst"):
        yield from _zstd_lines(path)
        return
    with open(path, encoding="utf-8") as f:
        yield from f


def _zstd_lines(path: str):
    """解压错误统一转为 OSError（按不可读文件跳过）；缺后端则抛出清晰错误。"""

    try:
        yield from _zstd_lines_inner(path)
    except (OSError, RuntimeError):
        raise
    except Exception as exc:  # zstandard.ZstdError 等
        raise OSError(f"zstd 解压失败：{path}: {exc}") from exc


def _zstd_lines_inner(path: str):
    try:
        import zstandard
    except ImportError:
        zstandard = None

    if zstandard is not None:
        with open(path, "rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as reader:
            with io.TextIOWrapper(reader, encoding="utf-8", errors="replace") as text:
                yield from text
        return

    exe = next(
        (p for p in (shutil.which("zstd"), *ZSTD_FALLBACKS) if p and os.path.exists(p)),
        None,
    )
    if not exe:
        raise RuntimeError(
            "读取 .jsonl.zst 需要 Python 包 zstandard 或系统 zstd 命令，请安装其中之一"
        )
    proc = subprocess.Popen(
        [exe, "-dc", os.fspath(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        with io.TextIOWrapper(proc.stdout, encoding="utf-8", errors="replace") as text:
            yield from text
    finally:
        stderr = proc.stderr.read() if proc.stderr else b""
        if proc.stderr:
            proc.stderr.close()
        code = proc.wait()
    if code != 0:
        raise OSError(
            f"zstd 解压失败（exit {code}）：{path}: {stderr.decode('utf-8', 'replace').strip()}"
        )


def _read_records(path: str):
    try:
        for line in _iter_lines(path):
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue
    except OSError:
        return


def _iter_files():
    for root in SESSION_ROOTS:
        if not os.path.isdir(root):
            continue
        for dirpath, _dirs, names in os.walk(root):
            for name in names:
                if name.endswith(SESSION_SUFFIXES):
                    yield os.path.join(dirpath, name)


def _session_id(path: str) -> str:
    for record in _read_records(path):
        if record.get("type") == "session_meta":
            payload = record.get("payload") or {}
            # 子 agent 的 rollout 里 session_id 指向父线程，thread id 才是它自己的 ID。
            return payload.get("id") or payload.get("session_id") or ""
    return _strip_session_suffix(os.path.basename(path))


def _scan(path: str, with_text: bool = False):
    """单次遍历取 sid / session_meta / 消息数 /（可选）正文。

    压缩 rollout 单文件可达上百 MB，list 时避免为同一文件重复解压多次。
    """
    sid = ""
    meta: dict = {}
    msg_count = 0
    chunks: list[str] = []
    for record in _read_records(path):
        rtype = record.get("type")
        if rtype == "session_meta":
            if not meta:
                meta = record.get("payload") or {}
                sid = meta.get("id") or meta.get("session_id") or ""
        elif rtype == "response_item" and (record.get("payload") or {}).get("type") == "message":
            msg_count += 1
        if with_text:
            text = _record_text(record)
            if not _is_synthetic_record(record, text):
                chunks.append(text)
    if not sid:
        sid = _strip_session_suffix(os.path.basename(path))
    return sid, meta, msg_count, ("\n".join(chunks) if with_text else None)


def _load_index() -> dict[str, dict]:
    result = {}
    try:
        with open(SESSION_INDEX, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("id"):
                    result[row["id"]] = row
    except OSError:
        pass
    return result


def _text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(_text(item) for item in value)
    if isinstance(value, dict):
        return _text(value.get("text") or value.get("input_text") or value.get("output_text") or "")
    return ""


def _record_text(record: dict) -> str:
    payload = record.get("payload") or {}
    item = payload.get("item") or {}
    content = payload.get("content") or item.get("content") or []
    if isinstance(content, str):
        return content
    return "".join(
        _text(block.get("text") or block.get("input_text") or block.get("output_text") or block.get("content"))
        for block in content if isinstance(block, dict)
    ).strip()


def _metadata(path: str, index: dict[str, dict], sid: str = "", meta: dict | None = None) -> dict:
    sid = sid or _session_id(path)
    row = index.get(sid, {})
    if meta is None:
        meta = next((r.get("payload", {}) for r in _read_records(path) if r.get("type") == "session_meta"), {})
    timestamp = row.get("updated_at") or meta.get("timestamp") or ""
    try:
        updated = datetime.fromisoformat(timestamp)
        updated_display = updated.astimezone(CHINA_TZ).strftime(TIME_FMT)
        updated_ts = updated.timestamp()
    except (TypeError, ValueError):
        updated_display, updated_ts = "未知时间", 0
    title = row.get("thread_name") or sid

    return {"id": sid, "title": title, "path": path, "updated": updated_display, "updated_ts": updated_ts}


def _use_index(*, quiet: bool = False) -> bool:
    """同步并复用 Codex 索引；索引不可用时返回 False（调用方回退慢扫描）。"""
    try:
        from . import codex_index
    except ImportError:
        return False
    try:
        first = not codex_index.is_ready()
        if first and not quiet:
            print(
                "[transcripts] 首次构建 Codex 索引（约 20s），之后增量更新…",
                file=sys.stderr,
                flush=True,
            )
        stats = codex_index.sync()
        if not quiet and not first and stats.get("written_files") and stats.get("seconds", 0) >= 1:
            print(
                f"[transcripts] codex 索引已更新：{stats['written_files']} 文件 / "
                f"{stats['messages']} 条消息 / {stats['seconds']}s",
                file=sys.stderr,
                flush=True,
            )
        return True
    except (OSError, sqlite3.Error):
        return False


def list_sessions(search_q: str | None = None, *, quiet: bool = False) -> list[dict]:
    if _use_index(quiet=quiet):
        try:
            from . import codex_index

            return codex_index.list_sessions(search_q)
        except sqlite3.Error:
            pass

    index = _load_index()
    terms = parse_terms(search_q) if search_q else []
    # 同一会话续跑会拆成多个 rollout 文件（同 session_id）；按 id 去重，
    # 展示最新一段，但检索命中取各段并集。
    newest: dict[str, dict] = {}
    hits: dict[str, bool] = {}
    for path in _iter_files():
        sid, meta_payload, msg_count, haystack = _scan(path, with_text=bool(terms))
        meta = _metadata(path, index, sid=sid, meta=meta_payload)
        meta["msg_count"] = msg_count
        hit = not terms or all(term in fold(meta["title"] + "\n" + (haystack or "")) for term in terms)
        hits[sid] = hits.get(sid, False) or hit
        prev = newest.get(sid)
        if prev is None or meta["updated_ts"] >= prev["updated_ts"]:
            newest[sid] = meta
    result = [meta for sid, meta in newest.items() if hits[sid]]
    result.sort(key=lambda item: item["updated_ts"], reverse=True)
    return result


def _session_path(session_id: str) -> str | None:
    if _use_index(quiet=True):
        try:
            from . import codex_index

            found = codex_index.session_path(session_id)
            if found:
                return found
        except sqlite3.Error:
            pass

    # 新 rollout 文件名含 session_id，先按文件名筛选，避免对全部文件解压
    candidates = [path for path in _iter_files() if session_id in os.path.basename(path)]
    matches = [path for path in candidates if _session_id(path) == session_id]
    if not matches:
        matches = [path for path in _iter_files() if path not in candidates and _session_id(path) == session_id]
    if not matches:
        return None
    index = _load_index()
    return max(matches, key=lambda path: _metadata(path, index)["updated_ts"])


def _record_ts(record: dict) -> float:
    value = record.get("timestamp")
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def _assistant_tail(text: str, chars: int = 100) -> str:
    text = text.strip()
    if len(text) <= chars * 2:
        return text
    return text[:chars] + " …… " + text[-chars:]


def recent_prompts(
    since_ts: float | None = None,
    *,
    limit: int | None = None,
    with_assistant: bool = False,
) -> list[dict]:
    """最近的用户 prompts（优先走索引，避免每次解压全部 rollout）。

    索引不可用时回退到文件扫描：先用 mtime 粗筛窗口，再按 record
    timestamp 精筛，避免为窗口外的压缩文件做无谓解压。
    """
    if _use_index(quiet=True):
        try:
            from . import codex_index

            return codex_index.recent_prompts(since_ts, limit=limit, with_assistant=with_assistant)
        except sqlite3.Error:
            pass

    index = _load_index()
    out: list[dict] = []
    for path in _iter_files():
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            continue
        if since_ts and mtime + 3600 < since_ts:
            continue

        sid = ""
        meta: dict = {}
        prompts: list[dict] = []
        for record in _read_records(path):
            rtype = record.get("type")
            if rtype == "session_meta":
                if not meta:
                    meta = record.get("payload") or {}
                    sid = meta.get("id") or meta.get("session_id") or ""
                continue
            if rtype != "response_item":
                continue
            payload = record.get("payload") or {}
            if payload.get("type") != "message":
                continue
            role = payload.get("role") or ""
            text = _record_text(record).strip()
            if not text:
                continue
            if role == "user":
                if _is_synthetic_record(record, text):
                    continue
                ts = _record_ts(record) or mtime
                if since_ts and ts < since_ts:
                    continue
                prompts.append({"time_ts": ts, "text": text, "assistant": ""})
            elif role == "assistant" and with_assistant and prompts:
                prompts[-1]["assistant"] = _assistant_tail(text)

        if not prompts:
            continue
        sid = sid or _strip_session_suffix(os.path.basename(path))
        row = index.get(sid, {})
        title = row.get("thread_name") or sid
        project = os.path.basename((meta.get("cwd") or "").rstrip("/"))
        if limit:
            prompts = prompts[-limit:]
        for prompt in prompts:
            out.append(
                {
                    "time": datetime.fromtimestamp(prompt["time_ts"], tz=CHINA_TZ).strftime(TIME_FMT),
                    "time_ts": prompt["time_ts"],
                    "source": "codex",
                    "session_id": sid,
                    "session_title": title,
                    "project": project,
                    "text": prompt["text"],
                    "assistant": prompt["assistant"],
                }
            )
    out.sort(key=lambda item: item["time_ts"], reverse=True)
    return out


def format_session(session_id: str) -> str:
    path = _session_path(session_id)
    if not path:
        return "（会话不存在）"
    meta = _metadata(path, _load_index())
    lines = [f"# {meta['title']}", f"来源：codex ｜ 更新时间：{meta['updated']}", ""]
    for record in _read_records(path):
        if record.get("type") != "response_item":
            continue
        payload = record.get("payload") or {}
        if payload.get("type") != "message":
            continue
        role = payload.get("role") or ""
        text = _record_text(record)
        if not text or _is_synthetic_record(record, text):
            continue
        label = "## User" if role == "user" else "## Assistant"
        lines.extend([label, "", text, ""])
    return "\n".join(lines)


def get_session_meta(session_id: str) -> dict | None:
    path = _session_path(session_id)
    if not path:
        return None
    meta = _metadata(path, _load_index())
    try:
        created = datetime.fromtimestamp(os.path.getctime(path), tz=CHINA_TZ)
    except OSError:
        created = datetime.now(CHINA_TZ)
    return {"title": meta["title"], "created": created}


def save_session(session_id: str, output_dir: str | None = None) -> str:
    output_dir = output_dir or paths.export_dir()
    body = format_session(session_id)
    if body == "（会话不存在）":
        raise FileNotFoundError(f"会话不存在: {session_id}")
    os.makedirs(output_dir, exist_ok=True)
    meta = get_session_meta(session_id)
    title = meta["title"] if meta else session_id
    safe = "".join(c if c.isalnum() or c in " _-." else "_" for c in title).strip()[:60]
    path = os.path.join(output_dir, f"codex_{safe}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(body)
    return path


def index_stats(rebuild: bool = False) -> dict:
    """构建/更新 Codex 索引并返回统计信息。"""
    from . import codex_index

    return codex_index.sync(rebuild=rebuild)
