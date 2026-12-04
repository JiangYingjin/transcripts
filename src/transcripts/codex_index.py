"""Codex 会话索引：避免每次 search/list 全量解压 .jsonl(.zst)。

设计：
- 索引库放在 `~/.local/share/transcripts/codex_index.sqlite`（可用
  `TRANSCRIPTS_CODEX_INDEX` 覆盖），与 Codex 自身数据目录解耦；
- 只缓存 user/assistant 的 message 正文（Codex JSONL 里这部分通常仅占压缩包
  的 0.2% 左右），元数据（标题/时间/消息数）一并入表；
- 按文件 `mtime_ns + size` 增量：未变化文件直接跳过，不再解压；
- 文件删除/归档后，同步清理对应索引行。
"""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime

from . import codex
from .textutil import fold, like_escape, parse_terms

DEFAULT_INDEX_PATH = os.path.expanduser("~/.local/share/transcripts/codex_index.sqlite")
SCHEMA_VERSION = "1"

SCHEMA_SQL = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    (
        "CREATE TABLE IF NOT EXISTS file ("
        "path TEXT PRIMARY KEY, mtime_ns INTEGER NOT NULL, size INTEGER NOT NULL, "
        "session_id TEXT NOT NULL, title TEXT NOT NULL, title_fold TEXT NOT NULL, "
        "cwd TEXT, updated_ts REAL NOT NULL, msg_count INTEGER NOT NULL DEFAULT 0)"
    ),
    "CREATE INDEX IF NOT EXISTS file_session ON file(session_id, updated_ts DESC)",
    (
        "CREATE TABLE IF NOT EXISTS message ("
        "id INTEGER PRIMARY KEY, file_path TEXT NOT NULL, session_id TEXT NOT NULL, "
        "seq INTEGER NOT NULL, role TEXT NOT NULL, ts REAL NOT NULL, "
        "text TEXT NOT NULL, text_fold TEXT NOT NULL)"
    ),
    "CREATE INDEX IF NOT EXISTS message_session ON message(session_id, ts, role)",
    "CREATE INDEX IF NOT EXISTS message_file ON message(file_path)",
)


def index_path() -> str:
    return os.path.expanduser(os.environ.get("TRANSCRIPTS_CODEX_INDEX") or DEFAULT_INDEX_PATH)


def _connect(readonly: bool = True) -> sqlite3.Connection | None:
    path = index_path()
    if readonly and not os.path.isfile(path):
        return None
    if readonly:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    else:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        conn = sqlite3.connect(path, timeout=30)
        conn.execute("PRAGMA busy_timeout=15000")
        conn.execute("PRAGMA journal_mode=WAL")
    conn.row_factory = sqlite3.Row
    return conn


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    try:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    except sqlite3.OperationalError:
        return None
    return row[0] if row else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def _ensure_schema(conn: sqlite3.Connection) -> None:
    for sql in SCHEMA_SQL:
        conn.execute(sql)


def _parse_ts(value: str | None) -> float:
    if not value:
        return 0.0
    try:
        return datetime.fromisoformat(str(value)).timestamp()
    except ValueError:
        return 0.0


def _parse_file(path: str, index: dict[str, dict], st: os.stat_result):
    """解析单个 rollout，返回 (file 行, message 行列表)；不可读返回 None。"""
    mtime = st.st_mtime
    sid = ""
    meta: dict = {}
    messages: list[tuple[int, str, float, str]] = []
    msg_count = 0
    seq = 0
    for record in codex._read_records(path):
        rtype = record.get("type")
        if rtype == "session_meta":
            if not meta:
                meta = record.get("payload") or {}
                sid = meta.get("session_id") or meta.get("id") or ""
            continue
        if rtype != "response_item":
            continue
        payload = record.get("payload") or {}
        if payload.get("type") != "message":
            continue
        msg_count += 1
        role = (payload.get("role") or "").lower()
        if role not in ("user", "assistant"):
            continue
        text = codex._record_text(record).strip()
        if not text:
            continue
        if role == "user" and codex._is_synthetic_record(record, text):
            continue
        ts = codex._record_ts(record) or mtime
        messages.append((seq, role, ts, text))
        seq += 1

    sid = sid or codex._strip_session_suffix(os.path.basename(path))
    row = index.get(sid, {})
    title = row.get("thread_name") or sid
    updated_ts = (
        _parse_ts(row.get("updated_at"))
        or _parse_ts(meta.get("timestamp"))
        or mtime
    )
    file_row = (
        path,
        st.st_mtime_ns,
        st.st_size,
        sid,
        title,
        fold(title),
        meta.get("cwd") or "",
        updated_ts,
        msg_count,
    )
    return file_row, messages


def sync(rebuild: bool = False) -> dict:
    """增量同步 Codex 索引；返回统计信息。索引不可用时抛 OSError/sqlite3.Error。"""
    started = time.time()
    conn = _connect(readonly=False)
    if conn is None:
        raise OSError(f"无法创建 Codex 索引: {index_path()}")
    try:
        _ensure_schema(conn)
        rebuilt = rebuild or _meta_get(conn, "schema_version") != SCHEMA_VERSION
        if rebuilt:
            conn.execute("DELETE FROM message")
            conn.execute("DELETE FROM file")
            conn.commit()

        index = codex._load_index()
        known = {
            row["path"]: row
            for row in conn.execute("SELECT path, mtime_ns, size FROM file")
        }
        current: set[str] = set()
        scanned = written = messages = 0
        with conn:  # 单事务：失败整体回滚，不留下半套索引
            for path in codex._iter_files():
                current.add(path)
                try:
                    st = os.stat(path)
                except OSError:
                    continue
                old = known.get(path)
                if old and old["mtime_ns"] == st.st_mtime_ns and old["size"] == st.st_size:
                    continue
                scanned += 1
                try:
                    parsed = _parse_file(path, index, st)
                except OSError:
                    continue
                if parsed is None:
                    continue
                file_row, msg_rows = parsed
                conn.execute("DELETE FROM message WHERE file_path=?", (path,))
                conn.execute(
                    "INSERT OR REPLACE INTO file"
                    "(path, mtime_ns, size, session_id, title, title_fold, cwd, updated_ts, msg_count)"
                    " VALUES(?,?,?,?,?,?,?,?,?)",
                    file_row,
                )
                conn.executemany(
                    "INSERT INTO message(file_path, session_id, seq, role, ts, text, text_fold)"
                    " VALUES(?,?,?,?,?,?,?)",
                    [
                        (path, file_row[3], seq, role, ts, text, fold(text))
                        for seq, role, ts, text in msg_rows
                    ],
                )
                written += 1
                messages += len(msg_rows)

            stale = set(known) - current
            for path in stale:
                conn.execute("DELETE FROM message WHERE file_path=?", (path,))
                conn.execute("DELETE FROM file WHERE path=?", (path,))

            _meta_set(conn, "schema_version", SCHEMA_VERSION)
            _meta_set(conn, "last_sync", int(time.time()))
            _meta_set(conn, "files", str(len(current)))
        return {
            "rebuilt": rebuilt,
            "scanned_files": scanned,
            "written_files": written,
            "removed_files": len(stale),
            "messages": messages,
            "seconds": round(time.time() - started, 3),
            **stats(conn),
        }
    finally:
        conn.close()


def is_ready() -> bool:
    """索引文件存在且已有数据。"""
    conn = _connect(readonly=True)
    if conn is None:
        return False
    try:
        return conn.execute("SELECT 1 FROM file LIMIT 1").fetchone() is not None
    except sqlite3.OperationalError:
        return False
    finally:
        conn.close()


def stats(conn: sqlite3.Connection | None = None) -> dict:
    own = conn is None
    if own:
        conn = _connect(readonly=True)
    if conn is None:
        return {"indexed_files": 0, "indexed_messages": 0, "indexed_bytes": 0}
    try:
        files = conn.execute("SELECT count(*) FROM file").fetchone()[0]
        msg_count, msg_bytes = conn.execute(
            "SELECT count(*), coalesce(sum(length(text)),0) FROM message"
        ).fetchone()
        return {
            "indexed_files": files,
            "indexed_messages": msg_count,
            "indexed_bytes": msg_bytes,
        }
    except sqlite3.OperationalError:
        return {"indexed_files": 0, "indexed_messages": 0, "indexed_bytes": 0}
    finally:
        if own:
            conn.close()


def _latest_files_sql(where: str = "", params: tuple = ()) -> tuple[str, tuple]:
    # 同一会话续跑会有多个 rollout，session_index 的 updated_at 是会话级，
    # 多文件时间相同；用 mtime_ns 做 tie-break，保证每次选中同一段（最新写入）。
    sql = (
        "SELECT f.session_id, f.title, f.path, f.updated_ts, f.msg_count "
        "FROM file f WHERE f.rowid = ("
        "SELECT f2.rowid FROM file f2 WHERE f2.session_id=f.session_id "
        "ORDER BY f2.updated_ts DESC, f2.mtime_ns DESC LIMIT 1)"
    )
    if where:
        sql += " AND " + where
    sql += " ORDER BY f.updated_ts DESC"
    return sql, params


def list_sessions(search_q: str | None = None, limit: int | None = None) -> list[dict]:
    conn = _connect(readonly=True)
    if conn is None:
        return []
    try:
        terms = parse_terms(search_q) if search_q else []
        params: list = []
        if terms:
            ids: set[str] | None = None
            for term in terms:
                like = f"%{like_escape(term)}%"
                hits = {
                    row[0]
                    for row in conn.execute(
                        "SELECT DISTINCT session_id FROM message "
                        "WHERE text_fold LIKE ? ESCAPE '\\'",
                        (like,),
                    )
                }
                hits.update(
                    row[0]
                    for row in conn.execute(
                        "SELECT session_id FROM file WHERE title_fold LIKE ? ESCAPE '\\'",
                        (like,),
                    )
                )
                ids = hits if ids is None else (ids & hits)
                if not ids:
                    return []
            ph = ",".join("?" * len(ids))
            sql, params = _latest_files_sql(f"f.session_id IN ({ph})", tuple(ids))
        else:
            sql, params = _latest_files_sql()

        rows = conn.execute(sql, params).fetchall()
        out = [
            {
                "id": row["session_id"],
                "title": row["title"],
                "path": row["path"],
                "updated": datetime.fromtimestamp(row["updated_ts"], tz=codex.CHINA_TZ).strftime(
                    codex.TIME_FMT
                )
                if row["updated_ts"]
                else "未知时间",
                "updated_ts": row["updated_ts"],
                "msg_count": row["msg_count"],
            }
            for row in rows
        ]
        return out[:limit] if limit else out
    finally:
        conn.close()


def session_path(session_id: str) -> str | None:
    conn = _connect(readonly=True)
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT path FROM file WHERE session_id=? "
            "ORDER BY updated_ts DESC, mtime_ns DESC LIMIT 1",
            (session_id,),
        ).fetchone()
        return row[0] if row else None
    except sqlite3.OperationalError:
        return None
    finally:
        conn.close()


def _assistant_tail(text: str, chars: int = 100) -> str:
    text = text.strip()
    if len(text) <= chars * 2:
        return text
    return text[:chars] + " …… " + text[-chars:]


def _assistant_after(conn: sqlite3.Connection, session_id: str, ts: float) -> str:
    row = conn.execute(
        "SELECT MIN(ts) FROM message WHERE session_id=? AND role='user' AND ts>?",
        (session_id, ts),
    ).fetchone()
    next_ts = row[0] if row else None
    if next_ts is None:
        sql = (
            "SELECT text FROM message WHERE session_id=? AND role='assistant' AND ts>? "
            "ORDER BY ts DESC LIMIT 1"
        )
        params = (session_id, ts)
    else:
        sql = (
            "SELECT text FROM message WHERE session_id=? AND role='assistant' "
            "AND ts>? AND ts<? ORDER BY ts DESC LIMIT 1"
        )
        params = (session_id, ts, next_ts)
    found = conn.execute(sql, params).fetchone()
    return _assistant_tail(found[0]) if found else ""


def recent_prompts(
    since_ts: float | None = None,
    *,
    limit: int | None = None,
    with_assistant: bool = False,
) -> list[dict]:
    conn = _connect(readonly=True)
    if conn is None:
        return []
    try:
        where = ["m.role='user'"]
        params: list = []
        if since_ts:
            where.append("m.ts >= ?")
            params.append(since_ts)
        sql = (
            "SELECT m.session_id, m.ts, m.text, f.title, f.cwd "
            "FROM message m JOIN file f ON f.path=m.file_path "
            "WHERE " + " AND ".join(where) + " ORDER BY m.ts DESC"
        )
        if limit:
            sql += " LIMIT ?"
            params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        out = []
        for row in rows:
            assistant = _assistant_after(conn, row["session_id"], row["ts"]) if with_assistant else ""
            out.append(
                {
                    "time": datetime.fromtimestamp(row["ts"], tz=codex.CHINA_TZ).strftime(
                        codex.TIME_FMT
                    ),
                    "time_ts": row["ts"],
                    "source": "codex",
                    "session_id": row["session_id"],
                    "session_title": row["title"],
                    "project": os.path.basename((row["cwd"] or "").rstrip("/")),
                    "text": row["text"],
                    "assistant": assistant,
                }
            )
        return out
    finally:
        conn.close()