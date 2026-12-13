"""最近 user prompts：三源过滤、排序与 assistant 摘要（stdlib unittest）。"""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from transcripts import codex, kilocode, prompts, zcode

NOW_MS = int(time.time() * 1000)


def _msg(role, kind=None, visibility=None):
    data = {"role": role, "semantics": {"kind": kind}}
    if visibility:
        data["visibility"] = visibility
    return json.dumps(data)


def _part(ptype="text", text="", synthetic=False, ignored=False):
    data = {"type": ptype, "text": text}
    if synthetic:
        data["synthetic"] = 1
    if ignored:
        data["ignored"] = 1
    return json.dumps(data)


class ZCodePromptsTest(unittest.TestCase):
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
            "INSERT INTO session VALUES('sess_a','p','w',NULL,'slug','/home/user/proj','标题 A',"
            "'1',?,?,'interactive',NULL)",
            (NOW_MS - 5000, NOW_MS - 1000),
        )
        conn.execute(
            "INSERT INTO session VALUES('sess_b','p','w',NULL,'slug','/home/user/proj','子代理',"
            "'1',?,?,'subagent_child',NULL)",
            (NOW_MS - 5000, NOW_MS - 1000),
        )
        rows = [
            # m1 真实 prompt
            ("m1", "sess_a", NOW_MS - 4000, NOW_MS - 4000, _msg("user", "user_prompt")),
            # m2 assistant 回答
            ("m2", "sess_a", NOW_MS - 3000, NOW_MS - 3000, _msg("assistant", "assistant_response")),
            # m3 系统提醒（应排除）
            ("m3", "sess_a", NOW_MS - 2000, NOW_MS - 2000, _msg("user", "system_reminder")),
            # m4 压缩摘要（应排除）
            ("m4", "sess_a", NOW_MS - 1500, NOW_MS - 1500, _msg("user", "compact_summary")),
            # m5 model-only（应排除）
            ("m5", "sess_a", NOW_MS - 1200, NOW_MS - 1200, _msg("user", "user_prompt", "model-only")),
            # m6 子代理会话（默认排除）
            ("m6", "sess_b", NOW_MS - 1000, NOW_MS - 1000, _msg("user", "user_prompt")),
            # m7 真实 prompt（最新）
            ("m7", "sess_a", NOW_MS - 500, NOW_MS - 500, _msg("user", "user_prompt")),
        ]
        conn.executemany("INSERT INTO message(id,session_id,time_created,time_updated,data) VALUES(?,?,?,?,?)", rows)
        parts = [
            ("p1", "m1", "sess_a", NOW_MS - 4000, NOW_MS - 4000, _part(text="第一个真实问题")),
            ("p1s", "m1", "sess_a", NOW_MS - 4000, NOW_MS - 4000, _part(text="系统注入", synthetic=True)),
            ("p2", "m2", "sess_a", NOW_MS - 3000, NOW_MS - 3000, _part(text="第一个回答")),
            ("p3", "m3", "sess_a", NOW_MS - 2000, NOW_MS - 2000, _part(text="提醒文本")),
            ("p4", "m4", "sess_a", NOW_MS - 1500, NOW_MS - 1500, _part(text="压缩摘要文本")),
            ("p5", "m5", "sess_a", NOW_MS - 1200, NOW_MS - 1200, _part(text="model only 文本")),
            ("p6", "m6", "sess_b", NOW_MS - 1000, NOW_MS - 1000, _part(text="子代理问题")),
            ("p7", "m7", "sess_a", NOW_MS - 500, NOW_MS - 500, _part(text="第二个真实问题")),
        ]
        conn.executemany("INSERT INTO part VALUES(?,?,?,?,?,?,0)", parts)
        conn.commit()
        conn.close()

    def tearDown(self):
        self.tmp.cleanup()

    def _rows(self, **kwargs):
        with mock.patch.dict(os.environ, {"TRANSCRIPTS_ZCODE_DB": self.db_path}):
            return zcode.recent_prompts(**kwargs)

    def test_only_real_user_prompts(self):
        rows = self._rows(since_ms=NOW_MS - 86400_000)
        self.assertEqual([r["text"] for r in rows], ["第二个真实问题", "第一个真实问题"])
        self.assertEqual(rows[0]["source"], "zcode")

    def test_show_all_includes_aux_sessions(self):
        rows = self._rows(since_ms=NOW_MS - 86400_000, show_all=True)
        self.assertEqual(len(rows), 3)
        self.assertIn("子代理问题", [r["text"] for r in rows])

    def test_assistant_tail_respects_turn_boundary(self):
        rows = self._rows(since_ms=NOW_MS - 86400_000, with_assistant=True)
        by_text = {r["text"]: r["assistant"] for r in rows}
        self.assertEqual(by_text["第一个真实问题"], "第一个回答")
        self.assertEqual(by_text["第二个真实问题"], "")


class KiloPromptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "kilo.db")
        conn = sqlite3.connect(self.db_path)
        conn.executescript(
            """
            CREATE TABLE project(id TEXT PRIMARY KEY, name TEXT, worktree TEXT);
            CREATE TABLE session(
              id TEXT PRIMARY KEY, project_id TEXT NOT NULL, parent_id TEXT,
              slug TEXT NOT NULL, directory TEXT NOT NULL, title TEXT NOT NULL,
              version TEXT NOT NULL, time_created INTEGER NOT NULL, time_updated INTEGER NOT NULL);
            CREATE TABLE message(
              id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER,
              time_updated INTEGER, data TEXT);
            CREATE TABLE part(
              id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT,
              time_created INTEGER, time_updated INTEGER, data TEXT);
            INSERT INTO project VALUES('proj','proj','/home/user/proj');
            """
        )
        conn.execute(
            "INSERT INTO session VALUES('ses_a','proj',NULL,'slug','/home/user/proj','主会话','1',?,?)",
            (NOW_MS - 5000, NOW_MS - 1000),
        )
        conn.execute(
            "INSERT INTO session VALUES('ses_sub','proj','ses_a','slug','/home/user/proj','子会话','1',?,?)",
            (NOW_MS - 5000, NOW_MS - 1000),
        )
        conn.execute(
            "INSERT INTO session VALUES('ses_t','proj',NULL,'slug','/home/user/proj','task subagent','1',?,?)",
            (NOW_MS - 5000, NOW_MS - 1000),
        )
        conn.executemany(
            "INSERT INTO message(id,session_id,time_created,time_updated,data) VALUES(?,?,?,?,?)",
            [
                ("m1", "ses_a", NOW_MS - 4000, NOW_MS - 4000, json.dumps({"role": "user"})),
                ("m2", "ses_a", NOW_MS - 3000, NOW_MS - 3000, json.dumps({"role": "assistant"})),
                ("m3", "ses_sub", NOW_MS - 2000, NOW_MS - 2000, json.dumps({"role": "user"})),
                ("m4", "ses_t", NOW_MS - 1000, NOW_MS - 1000, json.dumps({"role": "user"})),
            ],
        )
        conn.executemany(
            "INSERT INTO part VALUES(?,?,?,?,?,?)",
            [
                ("p1", "m1", "ses_a", NOW_MS - 4000, NOW_MS - 4000, _part(text="Kilo 问题")),
                ("p2", "m2", "ses_a", NOW_MS - 3000, NOW_MS - 3000, _part(text="Kilo 回答")),
                ("p3", "m3", "ses_sub", NOW_MS - 2000, NOW_MS - 2000, _part(text="子会话问题")),
                ("p4", "m4", "ses_t", NOW_MS - 1000, NOW_MS - 1000, _part(text="标题含 subagent")),
            ],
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

    def test_excludes_subagent_sessions(self):
        rows = kilocode.recent_prompts(NOW_MS - 86400_000)
        self.assertEqual([r["text"] for r in rows], ["Kilo 问题"])
        self.assertEqual(rows[0]["project"], "proj")

    def test_show_all_and_assistant(self):
        rows = kilocode.recent_prompts(NOW_MS - 86400_000, show_all=True, with_assistant=True)
        self.assertEqual(len(rows), 3)
        by_text = {r["text"]: r["assistant"] for r in rows}
        self.assertEqual(by_text["Kilo 问题"], "Kilo 回答")


class CodexPromptsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "sessions")
        os.makedirs(os.path.join(self.root, "2026", "12", "04"))
        self.path = os.path.join(self.root, "2026", "12", "04", "rollout-a.jsonl")
        records = [
            {"type": "session_meta", "payload": {"session_id": "sid-a", "cwd": "/home/user/proj"}},
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "# AGENTS.md instructions\n系统规则"}],
                },
                "timestamp": "2026-12-04T09:00:00Z",
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "Codex 真实问题"}],
                },
                "timestamp": "2026-12-04T09:01:00Z",
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "Codex 回答"}],
                },
                "timestamp": "2026-12-04T09:02:00Z",
            },
        ]
        with open(self.path, "w", encoding="utf-8") as f:
            f.writelines(json.dumps(record) + "\n" for record in records)
        self.saved_roots = codex.SESSION_ROOTS
        self.saved_index = os.environ.get("TRANSCRIPTS_CODEX_INDEX")
        codex.SESSION_ROOTS = (self.root,)
        os.environ["TRANSCRIPTS_CODEX_INDEX"] = os.path.join(self.tmp.name, "codex_index.sqlite")

    def tearDown(self):
        codex.SESSION_ROOTS = self.saved_roots
        if self.saved_index is None:
            os.environ.pop("TRANSCRIPTS_CODEX_INDEX", None)
        else:
            os.environ["TRANSCRIPTS_CODEX_INDEX"] = self.saved_index
        self.tmp.cleanup()

    def test_filters_synthetic_and_attaches_assistant(self):
        rows = codex.recent_prompts(with_assistant=True)
        self.assertEqual([r["text"] for r in rows], ["Codex 真实问题"])
        self.assertEqual(rows[0]["assistant"], "Codex 回答")
        self.assertEqual(rows[0]["session_id"], "sid-a")
        self.assertEqual(rows[0]["project"], "proj")

    def test_since_filter(self):
        self.assertEqual(codex.recent_prompts(since_ts=time.time() + 86400), [])


class ParseSinceTest(unittest.TestCase):
    def test_days(self):
        since = prompts.parse_since_ms(None, 7)
        self.assertAlmostEqual(since / 1000, time.time() - 7 * 86400, delta=60)

    def test_days_zero_is_unlimited(self):
        self.assertIsNone(prompts.parse_since_ms(None, 0))

    def test_since_overrides_days(self):
        since = prompts.parse_since_ms("2026-12-01", 1)
        self.assertIsNotNone(since)
        self.assertGreater(since, prompts.parse_since_ms(None, 30))

    def test_invalid_since(self):
        self.assertIsNone(prompts.parse_since_ms("not-a-date", None))


if __name__ == "__main__":
    unittest.main()