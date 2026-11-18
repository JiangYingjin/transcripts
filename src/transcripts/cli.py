"""transcripts CLI — 查询与导出多种 Agent 会话记录。"""

import argparse
import sys

from . import codex, cursor, kilocode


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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="transcripts",
        description="查询与导出 KiloCode / OpenCode / Codex / Cursor 会话记录",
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
    p.add_argument("pattern", help="搜索关键词")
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
    p.add_argument("pattern", help="搜索关键词")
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
    p.add_argument("pattern")
    p.set_defaults(func=cmd_codex_search)

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
