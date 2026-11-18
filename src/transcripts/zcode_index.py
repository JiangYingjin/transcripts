"""ZCode 会话正文检索索引（part 级 CJK bigram + 正文缓存）。

设计：
- 索引写在 ZCode 会话库内的派生表 transcripts_recall_*，可随时 DROP；
- 只索引“真实对话”语料：非 synthetic 的 text part、附件文件名、tool error、
  Agent hand-back；不索引 reasoning / 成功工具输出 / 系统注入文本；
- fork / selection_side_chat 只索引 session.time_created 之后的新内容，继承前缀
  由父会话覆盖，避免重复命中；
- 按 part rowid 增量 + 尾部重检，捕获 ZCode 流式写入对同一 part 的更新。
"""

from __future__ import annotations

import hashlib
import sqlite3
import time

from .textutil import bigrams, fold, like_escape, parse_terms, term_grams

SCHEMA_VERSION = "1"
META_TABLE = "transcripts_recall_meta"
BIGRAM_TABLE = "transcripts_recall_bigram"
TEXT_TABLE = "transcripts_recall_text"
TAIL_ROWS = 1500
BATCH_ROWS = 1000

SOURCE_WEIGHT = {
    "user": 4,
    "assistant": 3,
    "file": 2,
    "agent": 2,
    "error": 1,
}

SCHEMA_SQL = (
    (
        f"CREATE TABLE IF NOT EXISTS {META_TABLE} ("
        "key TEXT PRIMARY KEY, value TEXT NOT NULL)"
    ),
    (
        f"CREATE TABLE IF NOT EXISTS {BIGRAM_TABLE} ("
        "gram INTEGER NOT NULL, rowid INTEGER NOT NULL, "
        "PRIMARY KEY (gram, rowid)) WITHOUT ROWID"
    ),
    (
        f"CREATE TABLE IF NOT EXISTS {TEXT_TABLE} ("
        "rowid INTEGER PRIMARY KEY, part_id TEXT, session_id TEXT NOT NULL, "
        "role TEXT, source TEXT, text TEXT NOT NULL, text_fold TEXT NOT NULL, "
        "text_hash TEXT NOT NULL, time_updated INTEGER)"
    ),
    f"CREATE INDEX IF NOT EXISTS {BIGRAM_TABLE}_rowid ON {BIGRAM_TABLE}(rowid)",
    f"CREATE INDEX IF NOT EXISTS {TEXT_TABLE}_session ON {TEXT_TABLE}(session_id)",
)


def _meta_get(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute(
        f"SELECT value FROM {META_TABLE} WHERE key=?", (key,)
    ).fetchone()
    return row[0] if row else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        f"INSERT INTO {META_TABLE}(key, value) VALUES(?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def ensure_schema(conn: sqlite3.Connection) -> None:
    for sql in SCHEMA_SQL:
        conn.execute(sql)


def _session_columns(conn: sqlite3.Connection) -> set[str]:
    try:
        return {row[1] for row in conn.execute("PRAGMA table_info(session)")}
    except sqlite3.OperationalError:
        return set()


def _source_sql(conn: sqlite3.Connection) -> tuple[str, str]:
    """返回 (fork 去重条件, time_deleted 条件)，按实际列自适应。"""
    cols = _session_columns(conn)
    fork = "1=1"
    if "task_type" in cols and "time_created" in cols:
        fork = (
            "(s.task_type NOT IN ('fork', 'selection_side_chat') "
            "OR m.time_created >= s.time_created)"
        )
    deleted = "s.time_deleted IS NULL" if "time_deleted" in cols else "1=1"
    return fork, deleted


def _clean_agent_output(text: str) -> str:
    marker = "report follows:"
    idx = text.find(marker)
    if idx != -1:
        text = text[idx + len(marker) :]
    lines = []
    for line in text.splitlines():
        lines.append(line.removeprefix("  "))
    return "\n".join(lines).strip()


def _searchable_rows(
    conn: sqlite3.Connection, after_rowid: int
) -> list[tuple[int, str, str, str, str, str, int]]:
    """返回 rowid > after_rowid 的可检索 row：
    (part_rowid, part_id, session_id, role, source, text, time_updated)
    """
    fork_sql, deleted_sql = _source_sql(conn)
    base = (
        "FROM part p "
        "JOIN message m ON m.id = p.message_id AND m.session_id = p.session_id "
        "JOIN session s ON s.id = p.session_id "
        f"WHERE p.rowid > ? AND {fork_sql} AND {deleted_sql} "
    )
    rows: list[tuple[int, str, str, str, str, str, int]] = []

    text_sql = (
        "SELECT p.rowid, p.id, p.session_id, json_extract(m.data,'$.role'), "
        "json_extract(p.data,'$.text'), p.time_updated "
        + base
        + "AND json_extract(p.data,'$.type')='text' "
        "AND coalesce(json_extract(p.data,'$.synthetic'),0)=0 "
        "AND json_extract(m.data,'$.role') IN ('user','assistant') "
        "AND coalesce(json_extract(m.data,'$.visibility'),'') <> 'model-only'"
    )
    for rowid, pid, sid, role, text, updated in conn.execute(text_sql, (after_rowid,)):
        if text and text.strip():
            rows.append((rowid, pid, sid, role or "assistant", role or "assistant", text, updated or 0))

    file_sql = (
        "SELECT p.rowid, p.id, p.session_id, 'reference', "
        "json_extract(p.data,'$.filename'), p.time_updated "
        + base
        + "AND json_extract(p.data,'$.type')='file' "
        "AND coalesce(json_extract(m.data,'$.visibility'),'') <> 'model-only'"
    )
    for rowid, pid, sid, role, text, updated in conn.execute(file_sql, (after_rowid,)):
        if text and text.strip():
            rows.append((rowid, pid, sid, role, "file", text, updated or 0))

    error_sql = (
        "SELECT p.rowid, p.id, p.session_id, 'reference', "
        "json_extract(p.data,'$.state.error'), p.time_updated "
        + base
        + "AND json_extract(p.data,'$.type')='tool' "
        "AND json_extract(p.data,'$.state.status')='error' "
        "AND coalesce(json_extract(m.data,'$.visibility'),'') <> 'model-only'"
    )
    for rowid, pid, sid, role, text, updated in conn.execute(error_sql, (after_rowid,)):
        if text and text.strip():
            rows.append((rowid, pid, sid, role, "error", text, updated or 0))

    agent_sql = (
        "SELECT p.rowid, p.id, p.session_id, 'reference', "
        "json_extract(p.data,'$.state.output'), p.time_updated "
        + base
        + "AND json_extract(p.data,'$.type')='tool' "
        "AND json_extract(p.data,'$.tool')='Agent' "
        "AND json_extract(p.data,'$.state.status')='completed'"
    )
    for rowid, pid, sid, role, text, updated in conn.execute(agent_sql, (after_rowid,)):
        if text and text.strip():
            cleaned = _clean_agent_output(text)
            if cleaned:
                rows.append((rowid, pid, sid, role, "agent", cleaned, updated or 0))
    return rows


def _write_rows(
    conn: sqlite3.Connection,
    rows: list[tuple[int, str, str, str, str, str, int]],
) -> tuple[int, int]:
    """写入/更新索引行；返回 (实际写入 part 数, 新增 gram 数)。"""
    if not rows:
        return 0, 0
    rowids = [row[0] for row in rows]
    existing: dict[int, tuple[str, str, str, str]] = {}
    for i in range(0, len(rowids), 500):
        chunk = rowids[i : i + 500]
        placeholders = ",".join("?" * len(chunk))
        for rid, pid, sid, source, h in conn.execute(
            f"SELECT rowid, part_id, session_id, source, text_hash FROM {TEXT_TABLE} "
            f"WHERE rowid IN ({placeholders})",
            chunk,
        ):
            existing[rid] = (pid, sid, source, h)

    written = 0
    grams_written = 0
    pending = 0
    for rowid, pid, sid, role, source, text, updated in rows:
        text = text.strip()
        if not text:
            continue
        digest = hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()
        old = existing.get(rowid)
        if old and old[0] == pid and old[1] == sid and old[2] == source and old[3] == digest:
            continue
        folded = fold(text)
        conn.execute(f"DELETE FROM {BIGRAM_TABLE} WHERE rowid=?", (rowid,))
        grams = sorted(set(bigrams(folded)))
        if grams:
            conn.executemany(
                f"INSERT OR IGNORE INTO {BIGRAM_TABLE}(gram, rowid) VALUES(?, ?)",
                [(g, rowid) for g in grams],
            )
        conn.execute(
            f"INSERT INTO {TEXT_TABLE}"
            "(rowid, part_id, session_id, role, source, text, text_fold, text_hash, time_updated) "
            "VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(rowid) DO UPDATE SET "
            "part_id=excluded.part_id, session_id=excluded.session_id, role=excluded.role, "
            "source=excluded.source, text=excluded.text, text_fold=excluded.text_fold, "
            "text_hash=excluded.text_hash, time_updated=excluded.time_updated",
            (rowid, pid, sid, role, source, text, folded, digest, updated),
        )
        written += 1
        grams_written += len(grams)
        pending += 1
        if pending >= BATCH_ROWS:
            conn.commit()
            pending = 0
    conn.commit()
    return written, grams_written


def _source_state(conn: sqlite3.Connection) -> tuple[int, int, str | None]:
    part_count = conn.execute("SELECT count(*) FROM part").fetchone()[0]
    max_rowid = conn.execute("SELECT coalesce(max(rowid),0) FROM part").fetchone()[0]
    watermark_id = None
    if max_rowid:
        row = conn.execute("SELECT id FROM part WHERE rowid=?", (max_rowid,)).fetchone()
        watermark_id = row[0] if row else None
    return part_count, max_rowid, watermark_id


def sync(conn: sqlite3.Connection, rebuild: bool = False) -> dict:
    """增量同步索引；rebuild=True 时全量重建。返回统计信息。"""
    started = time.time()
    ensure_schema(conn)
    part_count, max_rowid, watermark_id = _source_state(conn)

    meta_version = _meta_get(conn, "schema_version")
    meta_state = _meta_get(conn, "state")
    stored_last = int(_meta_get(conn, "last_rowid") or 0)
    stored_count = int(_meta_get(conn, "part_count") or 0)
    stored_wm_id = _meta_get(conn, "watermark_part_id")

    need_rebuild = (
        rebuild
        or meta_version != SCHEMA_VERSION
        or meta_state != "ready"
        or (stored_last == 0 and part_count > 0)
        or part_count < stored_count
        or max_rowid < stored_last
    )
    if not need_rebuild and stored_last:
        row = conn.execute("SELECT id FROM part WHERE rowid=?", (stored_last,)).fetchone()
        if row is None or (stored_wm_id and row[0] != stored_wm_id):
            need_rebuild = True

    rows: list[tuple[int, str, str, str, str, str, int]]
    if need_rebuild:
        _meta_set(conn, "state", "building")
        conn.commit()
        conn.execute(f"DELETE FROM {BIGRAM_TABLE}")
        conn.execute(f"DELETE FROM {TEXT_TABLE}")
        conn.commit()
        rows = _searchable_rows(conn, 0)
    else:
        tail_start = max(0, stored_last - TAIL_ROWS)
        rows = _searchable_rows(conn, tail_start)

    written, grams_written = _write_rows(conn, rows)

    _meta_set(conn, "schema_version", SCHEMA_VERSION)
    _meta_set(conn, "last_rowid", max_rowid)
    _meta_set(conn, "part_count", part_count)
    _meta_set(conn, "watermark_part_id", watermark_id or "")
    _meta_set(conn, "state", "ready")
    _meta_set(conn, "last_sync", int(time.time()))
    conn.commit()

    return {
        "rebuilt": need_rebuild,
        "scanned_rows": len(rows),
        "written_rows": written,
        "grams_written": grams_written,
        "seconds": round(time.time() - started, 3),
        **stats(conn),
    }


def stats(conn: sqlite3.Connection) -> dict:
    text_count, text_bytes = conn.execute(
        f"SELECT count(*), coalesce(sum(length(text)),0) FROM {TEXT_TABLE}"
    ).fetchone()
    try:
        gram_count = conn.execute(f"SELECT count(*) FROM {BIGRAM_TABLE}").fetchone()[0]
    except sqlite3.OperationalError:
        gram_count = 0
    return {
        "indexed_parts": text_count,
        "indexed_bytes": text_bytes,
        "indexed_grams": gram_count,
        "last_rowid": int(_meta_get(conn, "last_rowid") or 0),
    }


def _match_rows(
    conn: sqlite3.Connection, sql: str, params: tuple
) -> dict[str, set[int]]:
    out: dict[str, set[int]] = {}
    for sid, rid in conn.execute(sql, params):
        out.setdefault(sid, set()).add(rid)
    return out


def _term_matches(
    conn: sqlite3.Connection, term: str
) -> tuple[dict[str, set[int]], int]:
    """返回 {session_id: {rowid}} 与候选 part 数。"""
    grams = term_grams(term)
    like = f"%{like_escape(term)}%"
    if grams:
        placeholders = ",".join("?" * len(grams))
        rowids = [
            row[0]
            for row in conn.execute(
                f"SELECT rowid FROM {BIGRAM_TABLE} WHERE gram IN ({placeholders}) "
                "GROUP BY rowid HAVING count(DISTINCT gram)=?",
                (*grams, len(grams)),
            )
        ]
        if not rowids:
            return {}, 0
        out: dict[str, set[int]] = {}
        for i in range(0, len(rowids), 500):
            chunk = rowids[i : i + 500]
            ph = ",".join("?" * len(chunk))
            sql = (
                f"SELECT rt.session_id, rt.rowid FROM {TEXT_TABLE} rt "
                "JOIN part p ON p.rowid = rt.rowid AND p.id = rt.part_id "
                f"WHERE rt.rowid IN ({ph}) AND rt.text_fold LIKE ? ESCAPE '\\'"
            )
            for sid, rid in conn.execute(sql, (*chunk, like)):
                out.setdefault(sid, set()).add(rid)
        return out, len(rowids)

    sql = (
        f"SELECT rt.session_id, rt.rowid FROM {TEXT_TABLE} rt "
        "JOIN part p ON p.rowid = rt.rowid AND p.id = rt.part_id "
        "WHERE rt.text_fold LIKE ? ESCAPE '\\'"
    )
    return _match_rows(conn, sql, (like,)), -1


def _snippet(text: str, term: str) -> str | None:
    folded = fold(text)
    pos = folded.find(term)
    if pos < 0:
        return None
    start = max(0, pos - 40)
    end = min(len(text), pos + len(term) + 60)
    body = " ".join(text[start:end].split())
    if not body:
        return None
    return ("…" if start > 0 else "") + body + ("…" if end < len(text) else "")


def _session_snippets(
    conn: sqlite3.Connection, session_id: str, terms: list[str]
) -> tuple[list[str], int, bool]:
    """返回 (片段列表, 最佳 source 权重, 是否整句命中)。"""
    rows = conn.execute(
        f"SELECT rt.rowid, rt.text, rt.text_fold, rt.role, rt.source "
        f"FROM {TEXT_TABLE} rt JOIN part p ON p.rowid = rt.rowid AND p.id = rt.part_id "
        "WHERE rt.session_id=? ORDER BY rt.rowid",
        (session_id,),
    ).fetchall()
    phrase = fold(" ".join(terms))
    phrase_hit = False
    best_weight = 0
    snippets: list[str] = []
    seen: set[str] = set()
    for _rid, text, folded, role, source in rows:
        weight = SOURCE_WEIGHT.get(source or role or "", 0)
        matched = False
        for term in terms:
            if term in folded:
                matched = True
                break
        if not matched:
            continue
        if not phrase_hit and phrase and phrase in folded:
            phrase_hit = True
        best_weight = max(best_weight, weight)
        if len(snippets) < 2:
            for term in terms:
                snip = _snippet(text, term)
                if snip and snip not in seen:
                    seen.add(snip)
                    snippets.append(snip)
                    break
    return snippets, best_weight, phrase_hit


def search(
    conn: sqlite3.Connection,
    query: str,
    *,
    types: tuple[str, ...] | None = None,
    exclude_session_id: str | None = None,
    since_ms: int | None = None,
    here_dir: str | None = None,
    here_workspace: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    """检索会话，返回按相关度排序的 session 摘要（不含完整会话元数据）。"""
    terms = parse_terms(query)
    if not terms:
        return []

    per_term: list[dict[str, set[int]]] = []
    for term in terms:
        matches, _ = _term_matches(conn, term)
        per_term.append(matches)

    session_ids = set.intersection(*(set(m.keys()) for m in per_term)) if per_term else set()

    # 标题/目录命中单独 union
    title_hits: dict[str, int] = {}
    title_sql = (
        "SELECT id, title, slug, directory FROM session WHERE 1=1"
    )
    cols = _session_columns(conn)
    if "time_deleted" in cols:
        title_sql += " AND time_deleted IS NULL"
    full_title_ids: set[str] = set()
    for sid, title, slug, directory in conn.execute(title_sql):
        hay = fold(" ".join(x or "" for x in (title, slug, directory)))
        count = sum(1 for term in terms if term in hay)
        if count:
            title_hits[sid] = count
            if count == len(terms):
                full_title_ids.add(sid)
    session_ids |= full_title_ids

    if not session_ids:
        return []

    meta: dict[str, dict] = {}
    id_list = list(session_ids)
    for i in range(0, len(id_list), 500):
        chunk = id_list[i : i + 500]
        ph = ",".join("?" * len(chunk))
        select = "id, title, slug, directory, time_created, time_updated, project_id"
        extra = ""
        if "task_type" in cols:
            extra += ", task_type"
        if "time_deleted" in cols:
            extra += ", time_deleted"
        if "workspace_id" in cols:
            extra += ", workspace_id"
        for row in conn.execute(f"SELECT {select}{extra} FROM session WHERE id IN ({ph})", chunk):
            item = dict(row)
            meta[item["id"]] = item

    results = []
    for sid in session_ids:
        item = meta.get(sid)
        if not item:
            continue
        if item.get("time_deleted"):
            continue
        task_type = item.get("task_type") or "interactive"
        if types and task_type not in types:
            continue
        if exclude_session_id and sid == exclude_session_id:
            continue
        if since_ms and int(item.get("time_updated") or 0) < since_ms:
            continue
        if here_dir and item.get("directory") != here_dir:
            continue
        if here_workspace and item.get("workspace_id") != here_workspace:
            continue

        matched_rows: set[int] = set()
        for m in per_term:
            matched_rows |= m.get(sid, set())
        snippets, best_weight, phrase_hit = _session_snippets(conn, sid, terms)
        results.append(
            {
                "id": sid,
                "title": (item.get("title") or "").strip() or item.get("slug") or sid,
                "task_type": task_type,
                "directory": item.get("directory") or "",
                "time_created": int(item.get("time_created") or 0),
                "time_updated": int(item.get("time_updated") or 0),
                "hits": len(matched_rows),
                "snippets": snippets,
                "title_hits": title_hits.get(sid, 0),
                "_rank": (
                    0 if phrase_hit else 1,
                    -title_hits.get(sid, 0),
                    -best_weight,
                    -int(item.get("time_updated") or 0),
                    sid,
                ),
            }
        )

    results.sort(key=lambda x: x["_rank"])
    for item in results:
        item.pop("_rank", None)
    if limit is not None:
        results = results[:limit]
    if limit is not None:
        results = results[:limit]
    return results


def search_fallback(
    conn: sqlite3.Connection,
    query: str,
    *,
    types: tuple[str, ...] | None = None,
    exclude_session_id: str | None = None,
    limit: int | None = None,
) -> list[dict]:
    """索引不可写/缺失时的降级：过滤 synthetic + fork 边界后的 LIKE。"""
    terms = parse_terms(query)
    if not terms:
        return []
    fork_sql, deleted_sql = _source_sql(conn)
    cols = _session_columns(conn)
    clauses = [
        "json_extract(p.data,'$.type')='text'",
        "coalesce(json_extract(p.data,'$.synthetic'),0)=0",
        "json_extract(m.data,'$.role') IN ('user','assistant')",
        "coalesce(json_extract(m.data,'$.visibility'),'') <> 'model-only'",
        f"({fork_sql})",
        f"({deleted_sql})",
    ]
    params: list = []
    for term in terms:
        clauses.append("p.data LIKE ? ESCAPE '\\'")
        params.append(f"%{like_escape(term)}%")
    sql = (
        "SELECT DISTINCT s.id, s.title, s.slug, s.directory, s.time_created, s.time_updated"
        + (", s.task_type" if "task_type" in cols else "")
        + " FROM part p JOIN message m ON m.id=p.message_id AND m.session_id=p.session_id "
        "JOIN session s ON s.id=p.session_id "
        "WHERE " + " AND ".join(clauses) + " ORDER BY s.time_updated DESC"
    )
    results = []
    for row in conn.execute(sql, params):
        item = dict(row)
        sid = item["id"]
        if exclude_session_id and sid == exclude_session_id:
            continue
        task_type = item.get("task_type") or "interactive"
        if types and task_type not in types:
            continue
        results.append(
            {
                "id": sid,
                "title": (item.get("title") or "").strip() or item.get("slug") or sid,
                "task_type": task_type,
                "directory": item.get("directory") or "",
                "time_created": int(item.get("time_created") or 0),
                "time_updated": int(item.get("time_updated") or 0),
                "hits": 0,
                "snippets": [],
                "title_hits": 0,
            }
        )
    return results