"""CLI 入参兼容：search 支持多词直接跟写（等价于引号合并为一个串）。"""

import unittest

from transcripts.cli import build_parser, merge_pattern_args


def parse(argv):
    args = build_parser().parse_args(argv)
    merge_pattern_args(args)
    return args


class SearchPatternArgsTest(unittest.TestCase):
    def test_top_level_multi_word(self):
        args = parse(["search", "国际", "职位", "5000"])
        self.assertEqual(args.pattern, "国际 职位 5000")

    def test_single_word_unchanged(self):
        self.assertEqual(parse(["search", "上游TTFT"]).pattern, "上游TTFT")

    def test_quoted_single_arg_unchanged(self):
        self.assertEqual(parse(["search", "国际 职位"]).pattern, "国际 职位")

    def test_options_after_words(self):
        args = parse(["search", "国际", "职位", "-n", "30", "--source", "zcode"])
        self.assertEqual(args.pattern, "国际 职位")
        self.assertEqual(args.limit, 30)
        self.assertEqual(args.source, "zcode")

    def test_options_before_words(self):
        args = parse(["zcode", "search", "-n", "5", "--since", "7d", "国际", "职位"])
        self.assertEqual(args.pattern, "国际 职位")
        self.assertEqual(args.limit, 5)
        self.assertEqual(args.since, "7d")

    def test_each_source_search_supports_multi_word(self):
        for argv in (
            ["kilo", "search", "国际", "职位"],
            ["codex", "search", "国际", "职位"],
            ["zcode", "search", "国际", "职位"],
            ["cursor", "search", "国际", "职位"],
        ):
            self.assertEqual(parse(argv).pattern, "国际 职位", argv)


if __name__ == "__main__":
    unittest.main()
