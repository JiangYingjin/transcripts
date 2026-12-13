"""view 投影：轮次切片、工具/推理档位、预算降级（stdlib unittest）。"""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from transcripts import cli, kilocode, zcode
from transcripts.projection import (
    Message,
    Part,
    RenderOpts,
    Turn,
    render_patch,
    render_tool,
    render_tool_summary,
    select_turns,
)

NOW_MS = int(time.time() * 1000)


def _msg(role, kind=None, visibility=None):
    data = {"role": role, "semantics": {"kind": kind}}
    if visibility:
        data["visibility"] = visibility
    return json.dumps(data)


def _text(text, synthetic=False):
    data = {"type": "text", "text": text}
    if synthetic:
        data["synthetic"] = 1
    return json.dumps(data)


def _reasoning(text):
    return json.dumps({"type": "reasoning", "text": text})


def _tool(name, inp, out="", err=""):
    return json.dumps(
        {"type": "tool", "tool": name, "state": {"input": inp, "output": out, "error": err}},
        ensure_ascii=False,
    )


def _make_turns():
    """三轮：每轮 user 正文 + assistant（推理/工具/正文）。"""
    turns = []
    for i in range(1, 4):
        user = Message(role="user", parts=[Part("text", {"type": "text", "text": f"问题 {i}"})])
        assistant = Message(
            role="assistant",
            parts=[
                Part("reasoning", {"type": "reasoning", "text": f"推理 {i}"}),
                Part(
                    "tool",
                    {
                        "type": "tool",
                        "tool": "Bash",
                        "state": {"input": {"command": f"echo {i}"}, "output": "ok\n"},
                    },
                ),
                Part("text", {"type": "text", "text": f"回答 {i}"}),
            ],
        )
        turns.append(Turn(index=i, is_prompt=True, messages=[user, assistant]))
    return turns


class SelectTurnsTest(unittest.TestCase):
    def setUp(self):
        self.turns = _make_turns()

    def test_no_slice(self):
        selected, desc = select_turns(self.turns)
        self.assertEqual(len(selected), 3)
        self.assertIsNone(desc)

    def test_last(self):
        selected, desc = select_turns(self.turns, last=1)
        self.assertEqual(len(selected), 1)
        self.assertEqual(selected[0].index, 3)
        self.assertEqual(desc, "最近 1/3 轮")

    def test_last_more_than_total(self):
        selected, desc = select_turns(self.turns, last=99)
        self.assertEqual(len(selected), 3)
        self.assertEqual(desc, "最近 3/3 轮")

    def test_last_zero(self):
        selected, desc = select_turns(self.turns, last=0)
        self.assertEqual(selected, [])
        self.assertEqual(desc, "最近 0/3 轮")

    def test_single_turn(self):
        selected, desc = select_turns(self.turns, turn=2)
        self.assertEqual([t.index for t in selected], [2])
        self.assertEqual(desc, "第 2/3 轮")

    def test_turn_out_of_range(self):
        selected, desc = select_turns(self.turns, turn=9)
        self.assertEqual(selected, [])
        self.assertIn("不存在", desc)

    def test_range(self):
        selected, desc = select_turns(self.turns, turns_range=(2, 3))
        self.assertEqual([t.index for t in selected], [2, 3])
        self.assertEqual(desc, "第 2-3/3 轮")

    def test_empty_prompts(self):
        selected, desc = select_turns([], last=1)
        self.assertEqual(selected, [])
        self.assertEqual(desc, "最近 0/0 轮")


class RenderToolSummaryTest(unittest.TestCase):
    def test_output_shape(self):
        line = render_tool_summary(
            {"tool": "Bash", "state": {"input": {"command": "ls"}, "output": "a\nb\n"}}
        )
        self.assertEqual(line, "[工具: Bash] ls → 2 行 / 4 字符")

    def test_error_wins(self):
        line = render_tool_summary(
            {"tool": "Bash", "state": {"input": {"command": "false"}, "output": "x", "error": "exit 1"}}
        )
        self.assertIn("错误: exit 1", line)
        self.assertNotIn("字符", line)

    def test_no_output(self):
        line = render_tool_summary({"tool": "Read", "state": {"input": {"file_path": "/a/b.md"}}})
        self.assertEqual(line, "[工具: Read] /a/b.md")

    def test_long_input_truncated(self):
        line = render_tool_summary({"tool": "Bash", "state": {"input": {"command": "x" * 300}}})
        self.assertLess(len(line), 130)
        self.assertIn("…", line)


class RenderPatchTest(unittest.TestCase):
    def test_summary_files_only(self):
        opts = RenderOpts.from_flags(tools="summary")
        self.assertEqual(
            render_patch({"type": "patch", "files": ["/a.py", "/b.py"]}, opts),
            "[编辑: /a.py, /b.py]",
        )

    def test_short_files_only_keeps_list(self):
        # Kilo 的 patch 只有 files 字段；short 档也不能丢「改了哪些文件」
        opts = RenderOpts.from_flags()
        self.assertEqual(render_patch({"type": "patch", "files": ["/a.py"]}, opts), "[编辑: /a.py]")

    def test_off_and_errors_hide(self):
        for mode in ("off", "errors"):
            opts = RenderOpts.from_flags(tools=mode)
            self.assertEqual(render_patch({"type": "patch", "files": ["/a.py"]}, opts), "")

    def test_diff_text(self):
        opts = RenderOpts.from_flags(tools="full")
        body = render_patch({"type": "patch", "files": ["/a.py"], "text": "-old\n+new"}, opts)
        self.assertIn("[编辑差异: /a.py]", body)
        self.assertIn("+new", body)

    def test_many_files_truncated_in_summary(self):
        opts = RenderOpts.from_flags(tools="summary")
        files = [f"/f{i}.py" for i in range(8)]
        self.assertTrue(render_patch({"type": "patch", "files": files}, opts).endswith("…]"))


class RenderToolErrorsTest(unittest.TestCase):
    def test_success_hidden(self):
        opts = RenderOpts.from_flags(tools="errors")
        self.assertEqual(render_tool({"tool": "Bash", "state": {"input": {"command": "ls"}, "output": "ok"}}, opts), "")

    def test_failure_shown(self):
        opts = RenderOpts.from_flags(tools="errors")
        line = render_tool(
            {"tool": "Bash", "state": {"input": {"command": "false"}, "error": "exit 1"}}, opts
        )
        self.assertIn("[工具: Bash] false", line)
        self.assertIn("错误: exit 1", line)


class RenderOptsTest(unittest.TestCase):
    def test_zcode_defaults(self):
        opts = RenderOpts.from_flags()
        self.assertEqual((opts.tools, opts.reasoning), ("short", "short"))
        self.assertEqual(opts.tool_out_limit, 2000)
        self.assertEqual(opts.reasoning_limit, 500)

    def test_kilo_defaults_keep_history(self):
        opts = RenderOpts.from_flags(source="kilo")
        self.assertEqual(opts.tool_out_limit, 300)
        self.assertEqual(opts.reasoning_limit, 200)
        self.assertIsNone(opts.tool_in_limit)

    def test_brief(self):
        opts = RenderOpts.from_flags(brief=True)
        self.assertEqual((opts.tools, opts.reasoning), ("summary", "off"))

    def test_explicit_overrides_brief(self):
        opts = RenderOpts.from_flags(brief=True, reasoning="full")
        self.assertEqual(opts.reasoning, "full")
        self.assertIsNone(opts.reasoning_limit)

    def test_full(self):
        opts = RenderOpts.from_flags(full=True)
        self.assertEqual((opts.tools, opts.reasoning), ("full", "full"))
        self.assertIsNone(opts.tool_out_limit)
        self.assertIsNone(opts.reasoning_limit)


class TailCliTest(unittest.TestCase):
    def _parse(self, argv):
        return cli.build_parser().parse_args(cli.preprocess_argv(argv))

    def test_tail_defaults(self):
        args = self._parse(["zcode", "tail", "sess_x"])
        self.assertEqual(args.last, 3)
        self.assertEqual(args.tools, "off")
        self.assertEqual(args.reasoning, "off")

    def test_dialog_defaults(self):
        args = self._parse(["zcode", "dialog", "sess_x"])
        self.assertEqual(args.func.__name__, "cmd_zcode_dialog")
        self.assertFalse(hasattr(args, "last"))
        self.assertEqual(args.tools, "off")
        self.assertEqual(args.reasoning, "off")

    def test_dialog_alias(self):
        args = self._parse(["zc", "dlg", "sess_x"])
        self.assertEqual(args.func.__name__, "cmd_zcode_dialog")

    def test_kilo_dialog(self):
        args = self._parse(["kilo", "chat", "ses_x"])
        self.assertEqual(args.func.__name__, "cmd_kilo_dialog")

    def test_tail_alias_and_count(self):
        args = self._parse(["zc", "t", "sess_x", "-n", "5"])
        self.assertEqual(args.last, 5)
        self.assertEqual(args.func.__name__, "cmd_zcode_tail")

    def test_kilo_tail(self):
        args = self._parse(["kilo", "tail", "ses_x"])
        self.assertEqual(args.func.__name__, "cmd_kilo_tail")
        self.assertEqual(args.last, 3)

    def test_info_defaults(self):
        args = self._parse(["zcode", "info", "sess_x"])
        self.assertEqual(args.max_turns, 20)
        self.assertEqual(args.func.__name__, "cmd_zcode_info")

    def test_info_alias(self):
        args = self._parse(["zc", "i", "sess_x", "-n", "5"])
        self.assertEqual(args.max_turns, 5)

    def test_tail_overrides(self):
        args = self._parse(["zcode", "tail", "sess_x", "--tools", "summary", "--reasoning", "short"])
        self.assertEqual(args.tools, "summary")
        self.assertEqual(args.reasoning, "short")


class ZCodeFormatProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "db.sqlite")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE session(
              id TEXT PRIMARY KEY, project_id TEXT, workspace_id TEXT, parent_id TEXT,
              slug TEXT, directory TEXT, title TEXT, version TEXT,
              time_created INTEGER, time_updated INTEGER,
              task_type TEXT NOT NULL DEFAULT 'interactive', time_deleted INTEGER);
            CREATE TABLE message(
              id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER,
              time_updated INTEGER, data TEXT, sequence INTEGER);
            CREATE TABLE part(
              id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT,
              time_created INTEGER, time_updated INTEGER, data TEXT, sequence INTEGER);
            """
        )
        conn.execute(
            "INSERT INTO session VALUES('sess_p','p','w',NULL,'slug','/home/user/proj','标题 P',"
            "'1',?,?,'interactive',NULL)",
            (NOW_MS - 9000, NOW_MS),
        )
        seq = 0
        for i in range(1, 4):
            uid, aid = f"m_u{i}", f"m_a{i}"
            conn.execute(
                "INSERT INTO message VALUES(?, 'sess_p', ?, ?, ?, ?)",
                (uid, NOW_MS - 9000 + i * 100, NOW_MS, _msg("user", "user_prompt"), seq),
            )
            seq += 1
            conn.execute(
                "INSERT INTO part VALUES(?, ?, 'sess_p', ?, ?, ?, ?)",
                (f"p_u{i}", uid, NOW_MS, NOW_MS, _text(f"问题 {i}"), seq),
            )
            seq += 1
            conn.execute(
                "INSERT INTO message VALUES(?, 'sess_p', ?, ?, ?, ?)",
                (aid, NOW_MS - 9000 + i * 100 + 1, NOW_MS, _msg("assistant", "assistant_response"), seq),
            )
            seq += 1
            for suffix, data in (
                ("r", _reasoning(f"推理 {i}")),
                ("t", _tool("Bash", {"command": f"echo {i}"}, "ok\n")),
                ("x", _text(f"回答 {i}")),
            ):
                conn.execute(
                    "INSERT INTO part VALUES(?, ?, 'sess_p', ?, ?, ?, ?)",
                    (f"p_a{i}{suffix}", aid, NOW_MS, NOW_MS, data, seq),
                )
                seq += 1
        conn.commit()
        conn.close()
        self.env = mock.patch.dict(os.environ, {"TRANSCRIPTS_ZCODE_DB": self.db_path})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def test_default_keeps_full_view(self):
        body = zcode.format_session("sess_p")
        self.assertIn("问题 1", body)
        self.assertIn("回答 3", body)
        self.assertIn("[工具: Bash]", body)
        self.assertIn("[推理] 推理 3", body)
        self.assertNotIn("投影：", body)

    def test_last_brief_only_final_turn_text(self):
        body = zcode.format_session("sess_p", last=1, brief=True)
        self.assertIn("问题 3", body)
        self.assertIn("回答 3", body)
        self.assertNotIn("问题 1", body)
        self.assertNotIn("[推理]", body)
        self.assertIn("[工具: Bash] echo 3 → 1 行 / 3 字符", body)
        self.assertNotIn("输出:", body)
        self.assertIn("投影：最近 1/3 轮", body)

    def test_tools_summary_single_line(self):
        body = zcode.format_session("sess_p", turn=2, tools="summary")
        self.assertIn("[工具: Bash] echo 2 → 1 行 / 3 字符", body)
        self.assertNotIn("输出:", body)
        self.assertIn("问题 2", body)
        self.assertNotIn("问题 3", body)

    def test_reasoning_off(self):
        body = zcode.format_session("sess_p", reasoning="off")
        self.assertNotIn("[推理]", body)
        self.assertIn("[工具: Bash]", body)

    def test_tools_full(self):
        body = zcode.format_session("sess_p", tools="full", reasoning="full")
        self.assertIn("输出: ok", body)
        self.assertIn("[推理] 推理 1", body)

    def test_budget_shrinks_and_reports(self):
        body = zcode.format_session("sess_p", max_chars=1)
        self.assertIn("预算降级", body)
        self.assertIn("已到最小投影仍超预算", body)

    def test_tail_includes_first_prompt(self):
        body = zcode.format_session(
            "sess_p", last=1, tools="off", reasoning="off", first_prompt_preview=True
        )
        self.assertIn("首轮请求：问题 1", body)

    def test_tail_short_session_no_duplicate(self):
        body = zcode.format_session("sess_p", last=99, first_prompt_preview=True)
        self.assertNotIn("首轮请求：", body)

    def test_tail_next_steps_hint(self):
        body = zcode.format_session(
            "sess_p", last=1, tools="off", reasoning="off", next_steps=True
        )
        self.assertIn("仅显示最后 1/3 轮", body)
        self.assertIn("dialog <id>", body)

    def test_tail_next_steps_hidden_when_all_shown(self):
        body = zcode.format_session("sess_p", last=99, tools="off", reasoning="off", next_steps=True)
        self.assertNotIn("提示：仅显示", body)

    def test_info_outline(self):
        body = zcode.format_info("sess_p")
        self.assertIn("规模：3 轮", body)
        self.assertIn("工具 3 次", body)
        self.assertIn("## 轮次", body)
        self.assertIn("1. 问题 1", body)
        self.assertIn("3. 问题 3", body)
        self.assertIn("## 最后回复", body)
        self.assertIn("回答 3", body)
        self.assertIn("提示：读全部对话正文用 `dialog <id>`", body)

    def test_info_max_turns(self):
        body = zcode.format_info("sess_p", max_turns=2)
        self.assertIn("2. 问题 2", body)
        self.assertNotIn("3. 问题 3", body)
        self.assertIn("共 3 轮", body)

    def test_info_missing(self):
        self.assertEqual(zcode.format_info("nope"), "（会话不存在）")

    def test_missing_session(self):
        self.assertEqual(zcode.format_session("nope"), "（会话不存在）")


class KiloFormatProjectionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "kilo.db")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE session(
              id TEXT PRIMARY KEY, project_id TEXT, slug TEXT, title TEXT,
              time_created INTEGER, time_updated INTEGER);
            CREATE TABLE message(
              id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER, data TEXT);
            CREATE TABLE part(
              id TEXT PRIMARY KEY, message_id TEXT, data TEXT);
            """
        )
        conn.execute(
            "INSERT INTO session VALUES('s1','proj','slug','标题 K',?,?)",
            (NOW_MS - 9000, NOW_MS),
        )
        for i in range(1, 3):
            uid, aid = f"mu{i}", f"ma{i}"
            conn.execute(
                "INSERT INTO message VALUES(?, 's1', ?, ?)",
                (uid, NOW_MS - 9000 + i * 100, json.dumps({"role": "user"})),
            )
            conn.execute(
                "INSERT INTO part VALUES(?, ?, ?)",
                (f"pu{i}", uid, json.dumps({"type": "text", "text": f"K问题 {i}"})),
            )
            conn.execute(
                "INSERT INTO message VALUES(?, 's1', ?, ?)",
                (aid, NOW_MS - 9000 + i * 100 + 1, json.dumps({"role": "assistant"})),
            )
            for suffix, data in (
                ("r", {"type": "reasoning", "text": f"K推理 {i}"}),
                (
                    "t",
                    {"type": "tool", "tool": "Bash", "state": {"input": {"command": f"echo {i}"}, "output": "ok\n"}},
                ),
                ("x", {"type": "text", "text": f"K回答 {i}"}),
            ):
                conn.execute(
                    "INSERT INTO part VALUES(?, ?, ?)",
                    (f"pa{i}{suffix}", aid, json.dumps(data, ensure_ascii=False)),
                )
        conn.commit()
        conn.close()
        self.saved_paths = kilocode.KILO_DB_PATHS
        self.saved_projects = kilocode.KILO_PROJECT_NAMES
        kilocode.KILO_DB_PATHS = [("kilo", self.db_path)]
        kilocode.KILO_PROJECT_NAMES = {}

    def tearDown(self):
        kilocode.KILO_DB_PATHS = self.saved_paths
        kilocode.KILO_PROJECT_NAMES = self.saved_projects
        self.tmp.cleanup()

    def test_default_keeps_history_format(self):
        body = kilocode.format_session("s1")
        self.assertIn("[工具调用: Bash] 输入:", body)
        self.assertIn("[推理] K推理 1", body)
        self.assertNotIn("投影：", body)

    def test_last_brief(self):
        body = kilocode.format_session("s1", last=1, brief=True)
        self.assertIn("K问题 2", body)
        self.assertIn("K回答 2", body)
        self.assertNotIn("K问题 1", body)
        self.assertNotIn("[推理]", body)
        self.assertNotIn("[工具调用", body)
        self.assertIn("投影：最近 1/2 轮", body)

    def test_turn_slice(self):
        body = kilocode.format_session("s1", turn=1)
        self.assertIn("K问题 1", body)
        self.assertNotIn("K问题 2", body)


if __name__ == "__main__":
    unittest.main()
