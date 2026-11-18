"""Codex 会话：读取 ~/.codex 下的 JSONL rollout 记录。"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

from .textutil import fold, parse_terms

CHINA_TZ = ZoneInfo("Asia/Shanghai")
TIME_FMT = "%Y-%m-%d %H:%M:%S"
CODEX_HOME = os.path.expanduser("~/.codex")
SESSION_INDEX = os.path.join(CODEX_HOME, "session_index.jsonl")
SESSION_ROOTS = (
    os.path.join(CODEX_HOME, "sessions"),
    os.path.join(CODEX_HOME, "archived_sessions"),
)


def _session_id(path: str) -> str:
    for record in _read_records(path):
        if record.get("type") == "session_meta":
            payload = record.get("payload") or {}
            return payload.get("session_id") or payload.get("id") or ""
    return os.path.basename(path).removesuffix(".jsonl")


def _read_records(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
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
                if name.endswith(".jsonl"):
                    yield os.path.join(dirpath, name)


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


def _metadata(path: str, index: dict[str, dict]) -> dict:
    sid = _session_id(path)
    row = index.get(sid, {})
    meta: dict = next((r.get("payload", {}) for r in _read_records(path) if r.get("type") == "session_meta"), {})
    timestamp = row.get("updated_at") or meta.get("timestamp") or ""
    try:
        updated = datetime.fromisoformat(timestamp)
        updated_display = updated.astimezone(CHINA_TZ).strftime(TIME_FMT)
        updated_ts = updated.timestamp()
    except (TypeError, ValueError):
        updated_display, updated_ts = "未知时间", 0
    title = row.get("thread_name") or sid

    return {"id": sid, "title": title, "path": path, "updated": updated_display, "updated_ts": updated_ts}


def list_sessions(search_q: str | None = None) -> list[dict]:
    index = _load_index()
    result = []
    for path in _iter_files():
        meta = _metadata(path, index)
        if search_q:
            terms = parse_terms(search_q)
            if terms:
                haystack = fold(
                    meta["title"] + "\n"
                    + "\n".join(_record_text(record) for record in _read_records(path))
                )
                if not all(term in haystack for term in terms):
                    continue
        meta["msg_count"] = sum(
            1 for record in _read_records(path)
            if record.get("type") == "response_item"
            and (record.get("payload") or {}).get("type") == "message"
        )
        result.append(meta)
    result.sort(key=lambda item: item["updated_ts"], reverse=True)
    return result


def _session_path(session_id: str) -> str | None:
    for path in _iter_files():
        if _session_id(path) == session_id:
            return path
    return None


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
        if not text:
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


def save_session(session_id: str, output_dir: str = "/var/lib/kilo/exports") -> str:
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
