"""CLI 子命令容错：别名、唯一前缀、会话 ID 直呼与拼写建议。"""

import contextlib
import io
import unittest

from transcripts.cli import build_parser, preprocess_argv


def parse(argv):
    return build_parser().parse_args(preprocess_argv(list(argv)))


def error_message(argv):
    buf = io.StringIO()
    with contextlib.redirect_stderr(buf):
        try:
            build_parser().parse_args(preprocess_argv(list(argv)))
        except SystemExit:
            return buf.getvalue()
    raise AssertionError(f"预期报错：{argv}")


class SubcommandAliasTest(unittest.TestCase):
    def test_view_aliases(self):
        for alias in ("view", "show", "cat", "read", "get"):
            args = parse(["zcode", alias, "sess_x"])
            self.assertEqual(args.func.__name__, "cmd_zcode_view")
            self.assertEqual(args.session_id, "sess_x")

    def test_list_alias(self):
        self.assertEqual(parse(["zcode", "ls"]).func.__name__, "cmd_zcode_list")
        self.assertEqual(parse(["zcode", "l"]).func.__name__, "cmd_zcode_list")

    def test_save_alias(self):
        self.assertEqual(parse(["zcode", "dump", "sess_x"]).func.__name__, "cmd_zcode_save")

    def test_source_alias(self):
        args = parse(["zc", "show", "sess_x"])
        self.assertEqual(args.func.__name__, "cmd_zcode_view")
        self.assertEqual(parse(["cx", "ls"]).func.__name__, "cmd_codex_list")

    def test_top_level_search_alias(self):
        self.assertEqual(parse(["find", "关键词"]).func.__name__, "cmd_search")


class PrefixAndCaseTest(unittest.TestCase):
    def test_unique_prefix(self):
        self.assertEqual(parse(["zcode", "ind"]).func.__name__, "cmd_zcode_index")
        self.assertEqual(parse(["zcode", "vi", "sess_x"]).func.__name__, "cmd_zcode_view")

    def test_case_insensitive(self):
        args = parse(["ZC", "SHOW", "sess_x"])
        self.assertEqual(args.func.__name__, "cmd_zcode_view")

    def test_ambiguous_prefix_reports_candidates(self):
        message = error_message(["zcode", "s"])
        self.assertIn("有歧义", message)
        self.assertIn("search", message)
        self.assertIn("save", message)

    def test_typo_suggestion(self):
        self.assertIn("view", error_message(["zcode", "viwe"]))


class SessionIdShorthandTest(unittest.TestCase):
    def test_source_level(self):
        args = parse(["zcode", "sess_4d77bfb7"])
        self.assertEqual(args.func.__name__, "cmd_zcode_view")
        self.assertEqual(args.session_id, "sess_4d77bfb7")

    def test_top_level_zcode(self):
        self.assertEqual(parse(["sess_4d77bfb7"]).func.__name__, "cmd_zcode_view")

    def test_top_level_kilo(self):
        args = parse(["ses_dfc9b279"])
        self.assertEqual(args.func.__name__, "cmd_kilo_view")
        self.assertEqual(args.session_id, "ses_dfc9b279")

    def test_top_level_codex_uuid(self):
        self.assertEqual(
            parse(["123e4567-e89b-12d3-a456-426614174000"]).func.__name__, "cmd_codex_view"
        )


class SourceDefaultTest(unittest.TestCase):
    def test_source_defaults_to_list(self):
        self.assertEqual(parse(["zcode"]).func.__name__, "cmd_zcode_list")

    def test_source_default_keeps_options(self):
        args = parse(["zcode", "-n", "3"])
        self.assertEqual(args.func.__name__, "cmd_zcode_list")
        self.assertEqual(args.limit, 3)

    def test_source_alias_defaults_to_list(self):
        self.assertEqual(parse(["zc"]).func.__name__, "cmd_zcode_list")
        self.assertEqual(parse(["k"]).func.__name__, "cmd_kilo_list")

    def test_source_help_not_rewritten(self):
        self.assertEqual(preprocess_argv(["zcode", "--help"]), ["zcode", "--help"])
