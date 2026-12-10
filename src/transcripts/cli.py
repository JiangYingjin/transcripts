"""transcripts CLI — 查询与导出多种 Agent 会话记录。"""

import argparse
import difflib
import json
import re
import sqlite3
import sys

from . import codex, cursor, kilocode, prompts, zcode

# 子命令别名：同义词/缩写，降低「show vs view」这类记忆成本
ALIASES = {
    "list": ("ls", "l"),
    "search": ("find", "grep"),
    "view": ("show", "cat", "read", "get"),
    "dialog": ("dlg", "chat"),
    "tail": ("t",),
    "info": ("i",),
    "save": ("export", "dump"),
    "favorite": ("fav",),
    "favorites": ("favs", "stars"),
    "index": ("idx", "reindex"),
    "prompts": ("prompt", "p"),
}

# 会话 ID 形态 → 来源；顺序有意义（sess_ 必须先于 ses_ 判断）
SOURCE_BY_ID = (
    (re.compile(r"^sess_"), "zcode"),
    (re.compile(r"^ses_"), "kilo"),
    (re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I), "codex"),
)
TOP_SOURCES = ("zcode", "kilo", "codex", "cursor")
SOURCE_ALIASES = {
    "zcode": ("zc",),
    "kilo": ("kilocode", "kc"),
    "codex": ("cx",),
    "cursor": (),
}
SOURCE_CANON = {"search": "search", "find": "search", "grep": "search"}
for _canon, _aliases in SOURCE_ALIASES.items():
    SOURCE_CANON[_canon] = _canon
    SOURCE_CANON.update({alias: _canon for alias in _aliases})
del _canon, _aliases


def _canonical_source(name: str) -> str | None:
    """来源名 → 规范名；支持大小写与唯一前缀。"""
    lowered = name.lower()
    if lowered in SOURCE_CANON:
        return SOURCE_CANON[lowered]
    hits = {SOURCE_CANON[key] for key in SOURCE_CANON if key.startswith(lowered)}
    return next(iter(hits)) if len(hits) == 1 else None


def _looks_like_session_id(value: str) -> bool:
    return any(pattern.match(value) for pattern, _ in SOURCE_BY_ID)


class _FlexibleParser(argparse.ArgumentParser):
    """跳过子命令的 choices 预校验，改由 _FlexibleSubParsers 做宽容解析。"""

    def _check_value(self, action, value):
        if isinstance(action, _FlexibleSubParsers):
            return
        super()._check_value(action, value)


class _FlexibleSubParsers(argparse._SubParsersAction):
    """宽容的子命令解析：别名已在 map 中；再支持唯一前缀、ID 直呼、拼写建议。"""

    def __call__(self, parser, namespace, values, option_string=None):
        if values and isinstance(values[0], str) and values[0] not in self._name_parser_map:
            name = values[0]
            prefix = self._resolve_prefix(name)
            if prefix is not None:
                values = [prefix, *values[1:]]
            elif _looks_like_session_id(name) and "view" in self._name_parser_map:
                # `zcode sess_xxx` 等价于 `zcode view sess_xxx`
                values = ["view", *values]
            else:
                self._fail(parser, name)
        super().__call__(parser, namespace, values, option_string)

    def _resolve_prefix(self, name: str) -> str | None:
        if not name or name.startswith("-"):
            return None
        lowered = name.lower()
        hits = [key for key in self._name_parser_map if key.lower().startswith(lowered)]
        targets = {id(self._name_parser_map[key]): key for key in hits}
        return next(iter(targets.values())) if len(targets) == 1 else None

    def _canonical_names(self) -> list[str]:
        seen, names = set(), []
        for key, target in self._name_parser_map.items():
            if id(target) not in seen:
                seen.add(id(target))
                names.append(key)
        return names

    def _fail(self, parser, name: str) -> None:
        names = self._canonical_names()
        lowered = name.lower()
        prefix_hits = [
            n for n in names
            if n.lower().startswith(lowered) or any(a.startswith(lowered) for a in ALIASES.get(n, ()))
        ]
        if len(prefix_hits) > 1:
            parser.error(f"子命令 {name!r} 有歧义：{', '.join(prefix_hits)}；请写完整或用更长的前缀")
        close = difflib.get_close_matches(lowered, [n.lower() for n in names], n=3, cutoff=0.5)
        lower_map = {n.lower(): n for n in names}
        msg = f"未知子命令 {name!r}（可选：{', '.join(names)}）"
        if close:
            msg += f"。你是不是想用：{', '.join(lower_map[c] for c in close)}？"
        else:
            msg += f"。运行 `{parser.prog} --help` 查看用法。"
        parser.error(msg)


def preprocess_argv(argv: list[str]) -> list[str]:
    """宽容改写：源名（含别名/前缀）默认 list、裸会话 ID 直呼 view。"""
    if not argv or argv[0].startswith("-"):
        return argv
    head = argv[0]
    source = _canonical_source(head)
    if source is not None:
        rest = argv[1:]
        if source in TOP_SOURCES and (not rest or rest[0].startswith("-")):
            if rest not in (["-h"], ["--help"]):
                return [source, "list", *rest]
        return argv
    for pattern, src in SOURCE_BY_ID:
        if pattern.match(head):
            return [src, "view", *argv]
    return argv


def cmd_cursor_list(args):
    files = cursor.list_files(search_q=args.search)
    if not files:
        print("（无记录）")
        return
    for f in files:
        print(f"{f['mtime_display']}  {f['size']:>8}B  {f['name']}")


def cmd_cursor_view(args):
    content, basename = cursor.read_file(args.filekey, download=args.download)
    if content is None:
        print("文件不存在或非法路径", file=sys.stderr)
        sys.exit(1)
    if args.download:
        out_path = args.output or basename or f"{args.filekey.replace('/', '_')}"
        with open(out_path, "wb") as f:
            f.write(content)
        print(f"已保存到 {out_path}")
    else:
        print(content if isinstance(content, str) else content.decode("utf-8", errors="replace"))


def cmd_cursor_search(args):
    results = cursor.rg_matching_filekeys(args.pattern)
    if results is None:
        print("（rg 不可用或无匹配）")
        return
    if not results:
        print("（无匹配）")
        return
    for proj, rel in sorted(results):
        print(f"{proj}/{rel}")


def cmd_kilo_list(args):
    sessions = kilocode.list_sessions(
        search_q=args.search,
        show_all=args.all,
        fav_only=args.fav,
    )
    if not sessions:
        print("（无会话）")
        return
    fav_ids = kilocode.get_favorited_ids()
    for s in sessions:
        fav = "★" if s["id"] in fav_ids else " "
        print(f"{fav} {s['time_updated']}  {s['msg_count']:>3}条  [{s['db_label']}]  {s['title']}  ({s['id']})")


def cmd_kilo_view(args):
    turns_range = _parse_turns_range(args.turns) if args.turns else None
    body = kilocode.format_session(
        args.session_id,
        last=args.last,
        turn=args.turn,
        turns_range=turns_range,
        brief=args.brief,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
    )
    if body == "（会话不存在）":
        print(body, file=sys.stderr)
        sys.exit(1)
    if args.download:
        if args.output:
            out_path = args.output
        else:
            meta = kilocode.get_session_meta(args.session_id)
            if meta:
                fname = f"{kilocode._safe_title(meta['title'])}_{meta['created'].strftime('%Y%m%d')}.md"
            else:
                fname = f"{args.session_id}.md"
            out_path = fname
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(body)
        print(f"已保存到 {out_path}")
    else:
        print(body)


def cmd_kilo_dialog(args):
    body = kilocode.format_session(
        args.session_id,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
    )
    if body == "（会话不存在）":
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_kilo_tail(args):
    body = kilocode.format_session(
        args.session_id,
        last=args.last,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
        first_prompt_preview=True,
        next_steps=True,
    )
    if body == "（会话不存在）":
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_kilo_info(args):
    body = kilocode.format_info(args.session_id, max_turns=args.max_turns)
    if body == "（会话不存在）":
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_kilo_save(args):
    try:
        path = kilocode.save_session(args.session_id)
        print(path)
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


def cmd_kilo_favorite(args):
    favorited = kilocode.toggle_favorite(args.session_id, title=args.title or "")
    print("已收藏" if favorited else "已取消收藏")


def cmd_codex_list(args):
    sessions = codex.list_sessions(search_q=args.search)
    if not sessions:
        print("（无会话）")
        return
    for s in sessions:
        print(f"{s['updated']}  {s['msg_count']:>3}条  [codex]  {s['title']}  ({s['id']})")


def cmd_codex_view(args):
    body = codex.format_session(args.session_id)
    if body == "（会话不存在）":
        print(body, file=sys.stderr)
        sys.exit(1)
    if args.download:
        out_path = args.output or f"{args.session_id}.md"
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(body)
        print(f"已保存到 {out_path}")
    else:
        print(body)


def cmd_codex_save(args):
    try:
        print(codex.save_session(args.session_id))
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


def cmd_codex_search(args):
    sessions = codex.list_sessions(search_q=args.pattern)
    if not sessions:
        print("（无匹配）")
        return
    for s in sessions:
        print(f"{s['updated']}  [codex]  {s['title']}  ({s['id']})")


def cmd_codex_index(args):
    try:
        stats = codex.index_stats(rebuild=args.rebuild)
    except (OSError, sqlite3.Error) as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return
    print(
        f"ok rebuilt={stats['rebuilt']} scanned={stats['scanned_files']} "
        f"written={stats['written_files']} removed={stats['removed_files']} "
        f"messages={stats['indexed_messages']} bytes={stats['indexed_bytes']} "
        f"seconds={stats['seconds']}"
    )


def cmd_kilo_favorites(args):
    favs = kilocode.list_favorites()
    if not favs:
        print("（无收藏）")
        return
    for f in favs:
        print(f"{f['session_id']}  {f['title']}")


def cmd_kilo_search(args):
    sessions = kilocode.list_sessions(search_q=args.pattern, show_all=args.all)
    if not sessions:
        print("（无匹配）")
        return
    for s in sessions:
        print(f"{s['time_updated']}  [{s['db_label']}]  {s['title']}  ({s['id']})")


def _zcode_types(value: str | None) -> tuple[str, ...] | None:
    if not value:
        return None
    return tuple(x.strip() for x in value.split(",") if x.strip())


def _zcode_label(task_type: str) -> str:
    short = {
        "subagent_child": "subagent",
        "selection_side_chat": "side",
        "workflow_child": "workflow",
        "nested_workflow_child": "workflow",
    }.get(task_type, task_type)
    return "zcode" if short == "interactive" else f"zcode/{short}"


def _print_zcode_rows(sessions, show_snippets=True):
    for s in sessions:
        print(
            f"{s['time_updated']}  {s['msg_count']:>3}条  "
            f"[{_zcode_label(s['task_type'])}]  {s['title']}  ({s['id']})"
        )
        if show_snippets:
            for snippet in s.get("snippets", [])[:2]:
                print(f"    {snippet}")


def cmd_zcode_list(args):
    types = _zcode_types(args.type)
    sessions = zcode.list_sessions(
        search_q=args.search,
        show_all=args.all,
        limit=args.limit,
        types=types,
        here=args.here,
        since=args.since,
        include_current=args.include_current,
        quiet=args.quiet,
    )
    if args.json:
        print(json.dumps(sessions, ensure_ascii=False, indent=2))
        return
    if not sessions:
        print("（无会话）" if not args.search else "（无匹配）")
        return
    _print_zcode_rows(sessions, show_snippets=bool(args.search))


def cmd_zcode_search(args):
    sessions = zcode.search_sessions(
        args.pattern,
        show_all=args.all,
        limit=args.limit,
        types=_zcode_types(args.type),
        here=args.here,
        since=args.since,
        include_current=args.include_current,
        quiet=args.quiet,
    )
    if args.json:
        print(json.dumps(sessions, ensure_ascii=False, indent=2))
        return
    if not sessions:
        print("（无匹配）")
        return
    _print_zcode_rows(sessions)


def _add_view_projection_args(p) -> None:
    """view 的投影参数：范围（轮次）+ 内容类型 + 总量预算。"""
    p.add_argument(
        "--last",
        nargs="?",
        const=1,
        type=int,
        default=None,
        metavar="N",
        help="只保留最近 N 轮（不带值 = 1 轮）",
    )
    p.add_argument("--turn", type=int, help="只保留第 N 轮（1-based）")
    p.add_argument("--turns", help="只保留轮次区间，如 2-4 或 3")
    p.add_argument(
        "--brief",
        action="store_true",
        help="速读预设：工具=summary、推理=off（可被 --tools/--reasoning 覆盖）",
    )
    p.add_argument(
        "--tools",
        choices=["off", "errors", "summary", "short", "full"],
        default=None,
        help="工具块投影：off 省略 / errors 只看失败 / summary 一行摘要 / short 默认截断 / full 全文",
    )
    p.add_argument(
        "--reasoning",
        choices=["off", "short", "full"],
        default=None,
        help="推理投影：off 省略 / short 默认 500 字 / full 全文",
    )
    p.add_argument(
        "--max-chars",
        type=int,
        default=None,
        metavar="N",
        help="正文总字符预算，超出按「工具输出→推理→工具输入→旧轮次」降级",
    )


def _add_dialog_args(p) -> None:
    """dialog：输出全部轮次的对话正文（工具/推理都省略）。"""
    p.add_argument("session_id")
    p.add_argument(
        "--tools",
        choices=["off", "errors", "summary", "short", "full"],
        default="off",
        help="工具块投影（默认 off；errors 只看失败调用）",
    )
    p.add_argument(
        "--reasoning",
        choices=["off", "short", "full"],
        default="off",
        help="推理投影（默认 off）",
    )
    p.add_argument(
        "--max-chars", type=int, default=None, metavar="N", help="正文总字符预算，超出自动降级"
    )


def _add_tail_args(p) -> None:
    """tail：只看最后 N 轮对话正文（默认 3 轮，附首轮请求摘要与范围提示）。"""
    p.add_argument("session_id")
    p.add_argument(
        "-n",
        "--last",
        type=int,
        default=3,
        metavar="N",
        help="保留最后 N 轮（默认 3）",
    )
    p.add_argument(
        "--tools",
        choices=["off", "errors", "summary", "short", "full"],
        default="off",
        help="工具块投影（默认 off；errors 只看失败调用）",
    )
    p.add_argument(
        "--reasoning",
        choices=["off", "short", "full"],
        default="off",
        help="推理投影（默认 off）",
    )
    p.add_argument(
        "--max-chars", type=int, default=None, metavar="N", help="正文总字符预算，超出自动降级"
    )


def _parse_turns_range(value: str) -> tuple[int, int]:
    """`--turns 2-4` / `--turns 3` → (a, b)。"""
    value = value.strip()
    if "-" in value:
        a, b = value.split("-", 1)
        return int(a), int(b)
    n = int(value)
    return n, n


def cmd_zcode_view(args):
    turns_range = _parse_turns_range(args.turns) if args.turns else None
    body = zcode.format_session(
        args.session_id,
        full=args.full,
        include_synthetic=args.include_synthetic,
        last=args.last,
        turn=args.turn,
        turns_range=turns_range,
        brief=args.brief,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
    )
    if body in ("（会话不存在）", "（数据库不存在）"):
        print(body, file=sys.stderr)
        sys.exit(1)
    if args.download:
        if args.output:
            out_path = args.output
        else:
            meta = zcode.get_session_meta(args.session_id)
            if meta:
                fname = f"zcode_{zcode._safe_title(meta['title'])}_{meta['created'].strftime('%Y%m%d')}.md"
            else:
                fname = f"zcode_{args.session_id}.md"
            out_path = fname
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(body)
        print(f"已保存到 {out_path}")
    else:
        print(body)


def cmd_zcode_dialog(args):
    body = zcode.format_session(
        args.session_id,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
    )
    if body in ("（会话不存在）", "（数据库不存在）"):
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_zcode_tail(args):
    body = zcode.format_session(
        args.session_id,
        last=args.last,
        tools=args.tools,
        reasoning=args.reasoning,
        max_chars=args.max_chars,
        first_prompt_preview=True,
        next_steps=True,
    )
    if body in ("（会话不存在）", "（数据库不存在）"):
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_zcode_info(args):
    body = zcode.format_info(args.session_id, max_turns=args.max_turns)
    if body in ("（会话不存在）", "（数据库不存在）"):
        print(body, file=sys.stderr)
        sys.exit(1)
    print(body)


def cmd_zcode_save(args):
    try:
        print(zcode.save_session(args.session_id, output_dir=args.output_dir))
    except FileNotFoundError as e:
        print(e, file=sys.stderr)
        sys.exit(1)


def cmd_zcode_index(args):
    try:
        stats = zcode.index_stats(rebuild=args.rebuild)
    except RuntimeError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    if args.json:
        print(json.dumps(stats, ensure_ascii=False, indent=2))
        return
    print(
        f"ok rebuilt={stats['rebuilt']} parts={stats['indexed_parts']} "
        f"grams={stats['indexed_grams']} bytes={stats['indexed_bytes']} "
        f"written={stats['written_rows']} seconds={stats['seconds']}"
    )


def cmd_search(args):
    sources = [s.strip() for s in args.source.split(",") if s.strip()]
    limit = args.limit
    any_hit = False
    for source in sources:
        try:
            if source == "zcode":
                rows = zcode.list_sessions(
                    search_q=args.pattern,
                    show_all=args.all,
                    limit=limit,
                    here=args.here,
                    since=args.since,
                    quiet=True,
                )
            elif source == "kilo":
                rows = kilocode.list_sessions(search_q=args.pattern, show_all=args.all)
                rows = rows[:limit] if limit else rows
            elif source == "codex":
                rows = codex.list_sessions(search_q=args.pattern)
                rows = rows[:limit] if limit else rows
            else:
                continue
        except Exception as e:  # noqa: BLE001 - 单源失败不影响其他来源
            print(f"[{source}] 搜索失败: {e}", file=sys.stderr)
            continue
        if not rows:
            continue
        any_hit = True
        print(f"== {source} ({len(rows)}) ==")
        if source == "zcode":
            _print_zcode_rows(rows)
        elif source == "kilo":
            for s in rows:
                print(f"{s['time_updated']}  [{s['db_label']}]  {s['title']}  ({s['id']})")
        else:
            for s in rows:
                print(f"{s['updated']}  [codex]  {s['title']}  ({s['id']})")
    if not any_hit:
        print("（无匹配）")


def _prompt_sources(value: str) -> list[str]:
    sources = []
    for part in value.split(","):
        name = _canonical_source(part.strip())
        if name and name in ("zcode", "kilo", "codex"):
            sources.append(name)
    return sources


def cmd_prompts(args):
    since_ms = prompts.parse_since_ms(args.since, args.days)
    if args.since and since_ms is None:
        print(f"无效时间: {args.since}（支持 7d 或 YYYY-MM-DD）", file=sys.stderr)
        sys.exit(2)
    candidate = args.limit * 4 if args.limit else None
    rows: list[dict] = []
    for source in _prompt_sources(args.source):
        try:
            if source == "zcode":
                rows += zcode.recent_prompts(
                    since_ms,
                    limit=candidate,
                    show_all=args.all,
                    here=args.here,
                    with_assistant=args.with_assistant,
                )
            elif source == "kilo":
                rows += kilocode.recent_prompts(
                    since_ms,
                    limit=candidate,
                    show_all=args.all,
                    with_assistant=args.with_assistant,
                )
            elif source == "codex":
                rows += codex.recent_prompts(
                    since_ms / 1000 if since_ms else None,
                    limit=candidate,
                    with_assistant=args.with_assistant,
                )
        except Exception as e:  # noqa: BLE001 - 单源失败不影响其他来源
            print(f"[prompts] {source} 查询失败: {e}", file=sys.stderr)

    rows = [row for row in rows if len(row["text"]) >= args.min_len]
    rows.sort(key=lambda row: row["time_ts"], reverse=True)
    if args.limit:
        rows = rows[: args.limit]
    for row in rows:
        row.pop("message_id", None)

    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return
    if not rows:
        print("（无匹配）")
        return
    print(prompts.render(rows, full=args.full))


def _add_prompts_args(p, *, source: str | None) -> None:
    if source is None:
        p.add_argument("--source", default="zcode,kilo,codex", help="来源：zcode,kilo,codex")
    else:
        p.set_defaults(source=source)
    p.add_argument("-n", "--limit", type=int, default=50, help="最多条数（默认 50）")
    p.add_argument("--days", type=int, default=7, help="最近 N 天（默认 7，0 = 不限）")
    p.add_argument("--since", help="起始时间：7d 或 YYYY-MM-DD（优先于 --days）")
    p.add_argument("--min-len", type=int, default=0, help="过滤过短消息（默认 0）")
    p.add_argument("-a", "--all", action="store_true", help="包含子代理/侧聊/子会话")
    p.add_argument("--here", action="store_true", help="ZCode 仅当前工作区")
    p.add_argument("--with-assistant", action="store_true", help="附同 turn 最后一条 assistant 回复摘要")
    p.add_argument("--full", action="store_true", help="不截断 prompt 文本")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_prompts)


def build_parser() -> argparse.ArgumentParser:
    parser = _FlexibleParser(
        prog="transcripts",
        description="查询与导出 ZCode / KiloCode / OpenCode / Codex / Cursor 会话记录",
    )
    sub = parser.add_subparsers(dest="command", required=True, action=_FlexibleSubParsers)

    # cursor
    cp = sub.add_parser("cursor", aliases=SOURCE_ALIASES["cursor"], help="Cursor agent-transcripts 操作")
    csub = cp.add_subparsers(dest="subcommand", required=True, action=_FlexibleSubParsers)

    p = csub.add_parser("list", aliases=ALIASES["list"], help="列出 transcripts 文件，按 mtime 倒序")
    p.add_argument("-s", "--search", help="按内容搜索（rg）")
    p.set_defaults(func=cmd_cursor_list)

    p = csub.add_parser("view", aliases=ALIASES["view"], help="查看或下载单文件")
    p.add_argument("filekey", help="project_name/rel_path")
    p.add_argument("-d", "--download", action="store_true", help="下载原始文件")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.set_defaults(func=cmd_cursor_view)

    p = csub.add_parser("search", aliases=ALIASES["search"], help="按内容搜索文件（rg）")
    p.add_argument("pattern", nargs="+", help="rg 模式；多个词合并为同一 pattern")
    p.set_defaults(func=cmd_cursor_search)

    # kilocode
    kp = sub.add_parser("kilo", aliases=SOURCE_ALIASES["kilo"], help="KiloCode 会话操作")
    ksub = kp.add_subparsers(dest="subcommand", required=True, action=_FlexibleSubParsers)

    p = ksub.add_parser("list", aliases=ALIASES["list"], help="列出会话，按更新时间倒序")
    p.add_argument("-s", "--search", help="按标题/内容搜索")
    p.add_argument("-a", "--all", action="store_true", help="包含 server DB")
    p.add_argument("--fav", action="store_true", help="仅显示收藏")
    p.set_defaults(func=cmd_kilo_list)

    p = ksub.add_parser("view", aliases=ALIASES["view"], help="查看或下载会话详情")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 .txt")
    p.add_argument("-o", "--output", help="下载保存路径")
    _add_view_projection_args(p)
    p.set_defaults(func=cmd_kilo_view)

    p = ksub.add_parser("dialog", aliases=ALIASES["dialog"], help="查看全部对话正文（工具/推理省略）")
    _add_dialog_args(p)
    p.set_defaults(func=cmd_kilo_dialog)

    p = ksub.add_parser("tail", aliases=ALIASES["tail"], help="查看会话最后 N 轮对话正文（工具/推理默认省略）")
    _add_tail_args(p)
    p.set_defaults(func=cmd_kilo_tail)

    p = ksub.add_parser("info", aliases=ALIASES["info"], help="会话概览：轮次目录、规模统计与最后回复")
    p.add_argument("session_id")
    p.add_argument("-n", "--max-turns", type=int, default=20, help="最多列出的轮次数（默认 20）")
    p.set_defaults(func=cmd_kilo_info)

    p = ksub.add_parser("save", aliases=ALIASES["save"], help="保存会话到默认导出目录（可用 TRANSCRIPTS_EXPORT_DIR 覆盖）")
    p.add_argument("session_id")
    p.set_defaults(func=cmd_kilo_save)

    p = ksub.add_parser("favorite", aliases=ALIASES["favorite"], help="收藏/取消收藏会话")
    p.add_argument("session_id")
    p.add_argument("-t", "--title", help="收藏标题")
    p.set_defaults(func=cmd_kilo_favorite)

    p = ksub.add_parser("favorites", aliases=ALIASES["favorites"], help="列出收藏的会话")
    p.set_defaults(func=cmd_kilo_favorites)

    p = ksub.add_parser("search", aliases=ALIASES["search"], help="按内容搜索会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.add_argument("-a", "--all", action="store_true", help="包含 server DB")
    p.set_defaults(func=cmd_kilo_search)

    p = ksub.add_parser("prompts", aliases=ALIASES["prompts"], help="最近的用户 prompts")
    _add_prompts_args(p, source="kilo")

    cp = sub.add_parser("codex", aliases=SOURCE_ALIASES["codex"], help="Codex 会话操作")
    csub = cp.add_subparsers(dest="subcommand", required=True, action=_FlexibleSubParsers)

    p = csub.add_parser("list", aliases=ALIASES["list"], help="列出 Codex 会话")
    p.add_argument("-s", "--search", help="按标题/内容搜索")
    p.set_defaults(func=cmd_codex_list)

    p = csub.add_parser("view", aliases=ALIASES["view"], help="查看或下载 Codex 会话")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 Markdown")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.set_defaults(func=cmd_codex_view)

    p = csub.add_parser("save", aliases=ALIASES["save"], help="保存 Codex 会话")
    p.add_argument("session_id")
    p.set_defaults(func=cmd_codex_save)

    p = csub.add_parser("search", aliases=ALIASES["search"], help="按内容搜索 Codex 会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.set_defaults(func=cmd_codex_search)

    p = csub.add_parser("prompts", aliases=ALIASES["prompts"], help="最近的用户 prompts")
    _add_prompts_args(p, source="codex")

    p = csub.add_parser("index", aliases=ALIASES["index"], help="维护 Codex 正文索引")
    p.add_argument("--rebuild", action="store_true", help="全量重建")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_codex_index)

    # zcode
    zp = sub.add_parser("zcode", aliases=SOURCE_ALIASES["zcode"], help="ZCode 会话操作")
    zsub = zp.add_subparsers(dest="subcommand", required=True, action=_FlexibleSubParsers)

    p = zsub.add_parser("list", aliases=ALIASES["list"], help="列出 ZCode 会话，按更新时间倒序")
    p.add_argument("-s", "--search", help="按标题/正文搜索")
    p.add_argument("-a", "--all", action="store_true", help="包含子代理/侧聊等辅助会话")
    p.add_argument("-n", "--limit", type=int, help="最多显示条数")
    p.add_argument("--type", help="会话类型，逗号分隔（interactive,fork,subagent_child,...）")
    p.add_argument("--here", action="store_true", help="仅当前 ZCode 工作区")
    p.add_argument("--since", help="起始时间：7d 或 YYYY-MM-DD")
    p.add_argument("--include-current", action="store_true", help="包含当前会话")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--quiet", action="store_true", help="不输出索引构建提示")
    p.set_defaults(func=cmd_zcode_list)

    p = zsub.add_parser("search", aliases=ALIASES["search"], help="按正文搜索 ZCode 会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.add_argument("-a", "--all", action="store_true", help="包含子代理/侧聊等辅助会话")
    p.add_argument("-n", "--limit", type=int, default=20, help="最多显示条数（默认 20）")
    p.add_argument("--type", help="会话类型，逗号分隔")
    p.add_argument("--here", action="store_true", help="仅当前 ZCode 工作区")
    p.add_argument("--since", help="起始时间：7d 或 YYYY-MM-DD")
    p.add_argument("--include-current", action="store_true", help="包含当前会话")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.add_argument("--quiet", action="store_true", help="不输出索引构建提示")
    p.set_defaults(func=cmd_zcode_search)

    p = zsub.add_parser("prompts", aliases=ALIASES["prompts"], help="最近的用户 prompts")
    _add_prompts_args(p, source="zcode")

    p = zsub.add_parser("view", aliases=ALIASES["view"], help="查看或下载 ZCode 会话")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 Markdown")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.add_argument("--full", action="store_true", help="不截断工具输出/推理（= --tools full --reasoning full）")
    p.add_argument("--include-synthetic", action="store_true", help="显示系统注入文本（调试用）")
    _add_view_projection_args(p)
    p.set_defaults(func=cmd_zcode_view)

    p = zsub.add_parser("dialog", aliases=ALIASES["dialog"], help="查看全部对话正文（工具/推理省略，价值密度最高的入口）")
    _add_dialog_args(p)
    p.set_defaults(func=cmd_zcode_dialog)

    p = zsub.add_parser("tail", aliases=ALIASES["tail"], help="查看会话最后 N 轮对话正文（工具/推理默认省略）")
    _add_tail_args(p)
    p.set_defaults(func=cmd_zcode_tail)

    p = zsub.add_parser("info", aliases=ALIASES["info"], help="会话概览：轮次目录、规模统计与最后回复")
    p.add_argument("session_id")
    p.add_argument("-n", "--max-turns", type=int, default=20, help="最多列出的轮次数（默认 20）")
    p.set_defaults(func=cmd_zcode_info)

    p = zsub.add_parser("save", aliases=ALIASES["save"], help="保存 ZCode 会话到默认导出目录（可用 TRANSCRIPTS_EXPORT_DIR 覆盖）")
    p.add_argument("session_id")
    p.add_argument("-o", "--output-dir", default=None)
    p.set_defaults(func=cmd_zcode_save)

    p = zsub.add_parser("index", aliases=ALIASES["index"], help="维护 ZCode 正文检索索引")
    p.add_argument("--rebuild", action="store_true", help="全量重建")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_zcode_index)

    # 跨来源搜索
    p = sub.add_parser("search", aliases=ALIASES["search"], help="跨 ZCode / Kilo / Codex 搜索会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.add_argument("--source", default="zcode,kilo,codex", help="来源：zcode,kilo,codex")
    p.add_argument("-n", "--limit", type=int, default=10, help="每个来源最多条数（默认 10）")
    p.add_argument("-a", "--all", action="store_true", help="包含所有会话/DB")
    p.add_argument("--here", action="store_true", help="ZCode 仅当前工作区")
    p.add_argument("--since", help="ZCode 起始时间：7d 或 YYYY-MM-DD")
    p.set_defaults(func=cmd_search)

    # 跨来源最近 user prompts
    p = sub.add_parser("prompts", aliases=ALIASES["prompts"], help="跨 ZCode / Kilo / Codex 查看最近用户 prompts")
    _add_prompts_args(p, source=None)

    return parser


def merge_pattern_args(args):
    """把 search 的多个位置参数合并为一个空格串：`search a b` 等价于 `search "a b"`。"""
    pattern = getattr(args, "pattern", None)
    if isinstance(pattern, list):
        args.pattern = " ".join(pattern)


def main(argv: list[str] | None = None):
    parser = build_parser()
    args = parser.parse_args(preprocess_argv(list(sys.argv[1:] if argv is None else argv)))
    merge_pattern_args(args)
    try:
        args.func(args)
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except Exception:  # noqa: BLE001, S110
            pass
        return 0


if __name__ == "__main__":
    main()
