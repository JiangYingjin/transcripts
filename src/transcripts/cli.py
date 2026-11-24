"""transcripts CLI — 查询与导出多种 Agent 会话记录。"""

import argparse
import json
import sys

from . import codex, cursor, kilocode, zcode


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
    body = kilocode.format_session(args.session_id)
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


def cmd_zcode_view(args):
    body = zcode.format_session(
        args.session_id,
        full=args.full,
        include_synthetic=args.include_synthetic,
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="transcripts",
        description="查询与导出 ZCode / KiloCode / OpenCode / Codex / Cursor 会话记录",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # cursor
    cp = sub.add_parser("cursor", help="Cursor agent-transcripts 操作")
    csub = cp.add_subparsers(dest="subcommand", required=True)

    p = csub.add_parser("list", help="列出 transcripts 文件，按 mtime 倒序")
    p.add_argument("-s", "--search", help="按内容搜索（rg）")
    p.set_defaults(func=cmd_cursor_list)

    p = csub.add_parser("view", help="查看或下载单文件")
    p.add_argument("filekey", help="project_name/rel_path")
    p.add_argument("-d", "--download", action="store_true", help="下载原始文件")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.set_defaults(func=cmd_cursor_view)

    p = csub.add_parser("search", help="按内容搜索文件（rg）")
    p.add_argument("pattern", nargs="+", help="rg 模式；多个词合并为同一 pattern")
    p.set_defaults(func=cmd_cursor_search)

    # kilocode
    kp = sub.add_parser("kilo", help="KiloCode 会话操作")
    ksub = kp.add_subparsers(dest="subcommand", required=True)

    p = ksub.add_parser("list", help="列出会话，按更新时间倒序")
    p.add_argument("-s", "--search", help="按标题/内容搜索")
    p.add_argument("-a", "--all", action="store_true", help="包含 server DB")
    p.add_argument("--fav", action="store_true", help="仅显示收藏")
    p.set_defaults(func=cmd_kilo_list)

    p = ksub.add_parser("view", help="查看或下载会话详情")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 .txt")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.set_defaults(func=cmd_kilo_view)

    p = ksub.add_parser("save", help="保存会话到 /var/lib/kilo/exports/")
    p.add_argument("session_id")
    p.set_defaults(func=cmd_kilo_save)

    p = ksub.add_parser("favorite", help="收藏/取消收藏会话")
    p.add_argument("session_id")
    p.add_argument("-t", "--title", help="收藏标题")
    p.set_defaults(func=cmd_kilo_favorite)

    p = ksub.add_parser("favorites", help="列出收藏的会话")
    p.set_defaults(func=cmd_kilo_favorites)

    p = ksub.add_parser("search", help="按内容搜索会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.add_argument("-a", "--all", action="store_true", help="包含 server DB")
    p.set_defaults(func=cmd_kilo_search)

    cp = sub.add_parser("codex", help="Codex 会话操作")
    csub = cp.add_subparsers(dest="subcommand", required=True)

    p = csub.add_parser("list", help="列出 Codex 会话")
    p.add_argument("-s", "--search", help="按标题/内容搜索")
    p.set_defaults(func=cmd_codex_list)

    p = csub.add_parser("view", help="查看或下载 Codex 会话")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 Markdown")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.set_defaults(func=cmd_codex_view)

    p = csub.add_parser("save", help="保存 Codex 会话")
    p.add_argument("session_id")
    p.set_defaults(func=cmd_codex_save)

    p = csub.add_parser("search", help="按内容搜索 Codex 会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.set_defaults(func=cmd_codex_search)

    # zcode
    zp = sub.add_parser("zcode", help="ZCode 会话操作")
    zsub = zp.add_subparsers(dest="subcommand", required=True)

    p = zsub.add_parser("list", help="列出 ZCode 会话，按更新时间倒序")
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

    p = zsub.add_parser("search", help="按正文搜索 ZCode 会话")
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

    p = zsub.add_parser("view", help="查看或下载 ZCode 会话")
    p.add_argument("session_id")
    p.add_argument("-d", "--download", action="store_true", help="下载为 Markdown")
    p.add_argument("-o", "--output", help="下载保存路径")
    p.add_argument("--full", action="store_true", help="不截断工具输出/推理")
    p.add_argument("--include-synthetic", action="store_true", help="显示系统注入文本（调试用）")
    p.set_defaults(func=cmd_zcode_view)

    p = zsub.add_parser("save", help="保存 ZCode 会话到 /var/lib/kilo/exports/")
    p.add_argument("session_id")
    p.add_argument("-o", "--output-dir", default=zcode.DEFAULT_EXPORT_DIR)
    p.set_defaults(func=cmd_zcode_save)

    p = zsub.add_parser("index", help="维护 ZCode 正文检索索引")
    p.add_argument("--rebuild", action="store_true", help="全量重建")
    p.add_argument("--json", action="store_true", help="输出 JSON")
    p.set_defaults(func=cmd_zcode_index)

    # 跨来源搜索
    p = sub.add_parser("search", help="跨 ZCode / Kilo / Codex 搜索会话")
    p.add_argument("pattern", nargs="+", help="搜索关键词（多个词可直接跟写，空格为 AND）")
    p.add_argument("--source", default="zcode,kilo,codex", help="来源：zcode,kilo,codex")
    p.add_argument("-n", "--limit", type=int, default=10, help="每个来源最多条数（默认 10）")
    p.add_argument("-a", "--all", action="store_true", help="包含所有会话/DB")
    p.add_argument("--here", action="store_true", help="ZCode 仅当前工作区")
    p.add_argument("--since", help="ZCode 起始时间：7d 或 YYYY-MM-DD")
    p.set_defaults(func=cmd_search)

    return parser


def merge_pattern_args(args):
    """把 search 的多个位置参数合并为一个空格串：`search a b` 等价于 `search "a b"`。"""
    pattern = getattr(args, "pattern", None)
    if isinstance(pattern, list):
        args.pattern = " ".join(pattern)


def main():
    parser = build_parser()
    args = parser.parse_args()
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
