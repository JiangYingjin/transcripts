"""Codex 正文索引：首次构建、增量、检索与 prompts（stdlib unittest）。"""

import json
import os
import sqlite3
import tempfile
import time
import unittest
from unittest import mock

from transcripts import codex, codex_index

SID = "01a20000-0000-7000-8000-000000000001"


def _records(sid, prompt, answer, synthetic=False):
    records = [
        {"type": "session_meta", "payload": {"session_id": sid, "cwd": "/home/user/proj"}},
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
                "role": "developer",
                "content": [{"type": "input_text", "text": "DEVONLY developer 指令"}],
            },
            "timestamp": "2026-12-04T09:00:30Z",
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": prompt}],
            },
            "timestamp": "2026-12-04T09:01:00Z",
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": answer}],
            },
            "timestamp": "2026-12-04T09:02:00Z",
        },
    ]
    if synthetic:
        records.append(
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": prompt}],
                },
                "timestamp": "2026-12-04T09:03:00Z",
            }
        )
    return records


def _write(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.writelines(json.dumps(record) + "\n" for record in records)


class CodexIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = os.path.join(self.tmp.name, "sessions")
        self.root = root
        self.index = os.path.join(self.tmp.name, "index.sqlite")
        self.session_index = os.path.join(self.tmp.name, "session_index.jsonl")
        self.path = os.path.join(root, "2026", "12", "04", "rollout-a.jsonl")
        _write(self.path, _records(SID, "真实问题 alpha", "回答 beta"))
        with open(self.session_index, "w", encoding="utf-8") as f:
            f.write(
                json.dumps(
                    {
                        "id": SID,
                        "thread_name": "索引测试会话",
                        "updated_at": "2026-12-04T09:02:30Z",
                    }
                )
                + "\n"
            )
        self.env = mock.patch.dict(
            os.environ,
            {"TRANSCRIPTS_CODEX_INDEX": self.index},
        )
        self.env.start()
        self.saved_roots = codex.SESSION_ROOTS
        self.saved_index = codex.SESSION_INDEX
        codex.SESSION_ROOTS = (root,)
        codex.SESSION_INDEX = self.session_index

    def tearDown(self):
        codex.SESSION_ROOTS = self.saved_roots
        codex.SESSION_INDEX = self.saved_index
        self.env.stop()
        self.tmp.cleanup()

    def test_first_sync_filters_synthetic(self):
        stats = codex_index.sync()
        self.assertTrue(stats["rebuilt"])
        self.assertEqual(stats["written_files"], 1)
        self.assertEqual(stats["indexed_messages"], 2)  # 1 user + 1 assistant
        self.assertTrue(codex_index.is_ready())

    def test_incremental_skips_unchanged(self):
        codex_index.sync()
        stats = codex_index.sync()
        self.assertFalse(stats["rebuilt"])
        self.assertEqual(stats["scanned_files"], 0)
        self.assertEqual(stats["written_files"], 0)

    def test_list_and_search(self):
        codex_index.sync()
        rows = codex_index.list_sessions()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["title"], "索引测试会话")
        self.assertEqual(rows[0]["msg_count"], 4)  # 含 synthetic user + developer（与旧 list 口径一致）

        self.assertEqual(len(codex_index.list_sessions("alpha")), 1)
        # 多个词可以跨消息命中（alpha 在 user、beta 在 assistant）
        self.assertEqual(len(codex_index.list_sessions("alpha beta")), 1)
        self.assertEqual(codex_index.list_sessions("不存在的词"), [])
        # developer 系统消息不入正文索引
        self.assertEqual(codex_index.list_sessions("DEVONLY"), [])

    def test_file_change_reindexes(self):
        codex_index.sync()
        time.sleep(0.02)
        _write(self.path, _records(SID, "第二个问题 gamma", "第二个回答"))
        stats = codex_index.sync()
        self.assertEqual(stats["scanned_files"], 1)
        self.assertEqual(stats["written_files"], 1)
        self.assertEqual(len(codex_index.list_sessions("gamma")), 1)
        # 旧正文已被替换
        self.assertEqual(codex_index.list_sessions("alpha"), [])

    def test_removed_file_cleans_index(self):
        codex_index.sync()
        os.remove(self.path)
        stats = codex_index.sync()
        self.assertEqual(stats["removed_files"], 1)
        self.assertEqual(codex_index.list_sessions(), [])

    def test_recent_prompts_and_assistant(self):
        codex_index.sync()
        rows = codex_index.recent_prompts(with_assistant=True)
        self.assertEqual([r["text"] for r in rows], ["真实问题 alpha"])
        self.assertEqual(rows[0]["assistant"], "回答 beta")
        self.assertEqual(rows[0]["session_title"], "索引测试会话")

    def test_session_path(self):
        codex_index.sync()
        self.assertEqual(codex_index.session_path(SID), self.path)
        self.assertIsNone(codex_index.session_path("nope"))

    def test_codex_list_uses_index(self):
        codex.list_sessions(quiet=True)
        before = os.path.getmtime(self.index)
        rows = codex.list_sessions(quiet=True)
        self.assertEqual(len(rows), 1)
        self.assertGreaterEqual(os.path.getmtime(self.index), before)

    def test_fallback_when_index_unavailable(self):
        with mock.patch.object(codex_index, "sync", side_effect=sqlite3.OperationalError("boom")):
            rows = codex.list_sessions(quiet=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], SID)


if __name__ == "__main__":
    unittest.main()