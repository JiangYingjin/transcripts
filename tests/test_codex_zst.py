"""Codex .jsonl.zst 支持：解压、session id、list / search / view 三条路径。"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest

from transcripts import codex

SID_A = "019ede01-d638-7593-bd7b-c7e015eb45da"
SID_B = "01a06d26-4829-7150-a1e6-964f71253902"
SID_C = "01a0ae9f-060a-70a0-8ab6-4e815ce09d35"


def _records(sid, text, timestamp="2026-09-05T00:00:00Z"):
    return [
        {"type": "session_meta", "payload": {"session_id": sid, "timestamp": timestamp}},
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "user",
                "content": [{"type": "input_text", "text": text}],
            },
        },
        {
            "type": "response_item",
            "payload": {
                "type": "message",
                "role": "assistant",
                "content": [{"type": "output_text", "text": f"收到：{text}"}],
            },
        },
    ]


def _write(path, records):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for record in records:
            f.write(json.dumps(record) + "\n")


def _compress(src, dst):
    """优先 zstandard 包，其次系统 zstd；都不可用则返回 False。"""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    try:
        import zstandard
    except ImportError:
        zstandard = None
    if zstandard is not None:
        with open(src, "rb") as fin, open(dst, "wb") as fout:
            zstandard.ZstdCompressor().copy_stream(fin, fout)
        return True
    exe = shutil.which("zstd")
    if not exe:
        return False
    subprocess.run([exe, "-q", "-f", src, "-o", dst], check=True)
    return True


class CodexZstTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = os.path.join(self.tmp.name, "sessions")
        self.archived = os.path.join(self.tmp.name, "archived_sessions")
        os.makedirs(self.root)
        os.makedirs(self.archived)

        self.old_roots = codex.SESSION_ROOTS
        self.old_index = codex.SESSION_INDEX
        codex.SESSION_ROOTS = (self.root, self.archived)
        codex.SESSION_INDEX = os.path.join(self.tmp.name, "session_index.jsonl")
        self.old_codex_index = os.environ.get("TRANSCRIPTS_CODEX_INDEX")
        os.environ["TRANSCRIPTS_CODEX_INDEX"] = os.path.join(self.tmp.name, "codex_index.sqlite")
        self.addCleanup(self._restore)

        raw = os.path.join(self.tmp.name, "a.jsonl")
        _write(raw, _records(SID_A, "把 rules 合并 到 AGENTS.md"))
        zst = os.path.join(self.root, "2026", "09", "05", f"rollout-2026-09-05T10-00-00-{SID_A}.jsonl.zst")
        if not _compress(raw, zst):
            raise unittest.SkipTest("zstandard 包与 zstd 命令均不可用")

        # archived_sessions 根下的压缩文件
        raw_b = os.path.join(self.tmp.name, "b.jsonl")
        _write(raw_b, _records(SID_B, "上游TTFT 排查", timestamp="2026-09-06T00:00:00Z"))
        self.b_path = os.path.join(self.archived, f"rollout-2026-09-06T00-00-00-{SID_B}.jsonl.zst")
        _compress(raw_b, self.b_path)

        # 未压缩 .jsonl 行为必须保留
        self.c_path = os.path.join(self.root, f"{SID_C}.jsonl")
        _write(self.c_path, _records(SID_C, "音频 与 设备 分开出现"))

    def _restore(self):
        codex.SESSION_ROOTS = self.old_roots
        codex.SESSION_INDEX = self.old_index
        if self.old_codex_index is None:
            os.environ.pop("TRANSCRIPTS_CODEX_INDEX", None)
        else:
            os.environ["TRANSCRIPTS_CODEX_INDEX"] = self.old_codex_index

    def ids(self, query=None):
        return {s["id"] for s in codex.list_sessions(search_q=query, quiet=True)}

    def test_list_reads_zst_and_plain(self):
        sessions = {s["id"]: s for s in codex.list_sessions(quiet=True)}
        self.assertEqual(set(sessions), {SID_A, SID_B, SID_C})
        self.assertEqual(sessions[SID_A]["msg_count"], 2)
        self.assertEqual(sessions[SID_B]["msg_count"], 2)
        self.assertTrue(sessions[SID_A]["path"].endswith(".jsonl.zst"))
        self.assertTrue(sessions[SID_B]["path"].startswith(self.archived))
        # 无 session_index 时标题回退为 session id
        self.assertEqual(sessions[SID_A]["title"], SID_A)

    def test_search_reads_compressed_body(self):
        self.assertEqual(self.ids("合并 rules"), {SID_A})
        self.assertEqual(self.ids("合并AGENTS"), set())
        self.assertEqual(self.ids("上游 TTFT"), {SID_B})
        self.assertEqual(self.ids("上游TTFT"), {SID_B})
        self.assertEqual(self.ids("音频 设备"), {SID_C})

    def test_view_compressed_session(self):
        self.assertEqual(codex._strip_session_suffix("x.jsonl.zst"), "x")
        self.assertEqual(codex._strip_session_suffix("x.jsonl"), "x")
        body = codex.format_session(SID_A)
        self.assertIn("## User", body)
        self.assertIn("把 rules 合并 到 AGENTS.md", body)
        self.assertIn("## Assistant", body)
        self.assertEqual(codex.format_session("019ede01-0000-0000-0000-000000000000"), "（会话不存在）")

    def test_session_segments_deduped_and_search_unions(self):
        # 续跑会把同一会话拆成多个 rollout 文件：列表只显示一行（最新一段），
        # 检索仍按各段并集命中。
        sid = "01a10000-1111-7111-8111-111111111111"
        day = os.path.join(self.root, "2026", "09", "09")
        old_raw = os.path.join(self.tmp.name, "old.jsonl")
        _write(old_raw, _records(sid, "旧段内容 合并 rules", timestamp="2026-09-09T01:00:00Z"))
        _compress(old_raw, os.path.join(day, f"rollout-2026-09-09T01-00-00-{sid}.jsonl.zst"))
        new_raw = os.path.join(self.tmp.name, "new.jsonl")
        _write(new_raw, _records(sid, "新段内容", timestamp="2026-09-09T02:00:00Z"))
        _compress(new_raw, os.path.join(day, f"rollout-2026-09-09T02-00-00-{sid}_turn2.jsonl.zst"))

        rows = [s for s in codex.list_sessions(quiet=True) if s["id"] == sid]
        self.assertEqual(len(rows), 1)
        self.assertIn("turn2", rows[0]["path"])
        self.assertEqual(self.ids("旧段内容"), {sid})
        self.assertIn("新段内容", codex.format_session(sid))

    def test_subagent_rollout_uses_child_thread_id(self):
        parent = "01a20000-3333-7333-8333-333333333333"
        child = "01a20000-4444-7444-8444-444444444444"
        parent_path = os.path.join(self.root, "2026", "12", "16", f"{parent}.jsonl")
        _write(
            parent_path,
            [
                {
                    "type": "session_meta",
                    "payload": {"session_id": parent, "id": parent, "timestamp": "2026-12-16T00:00:00Z"},
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": "父线程问题"}],
                    },
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "父线程回答"}],
                    },
                },
            ],
        )
        child_path = os.path.join(self.root, "2026", "12", "16", f"{child}.jsonl")
        _write(
            child_path,
            [
                {
                    "type": "session_meta",
                    "payload": {
                        "session_id": parent,
                        "id": child,
                        "parent_thread_id": parent,
                        "agent_nickname": "Kuhn",
                        "agent_path": "/root/probe",
                        "timestamp": "2026-12-16T00:00:05Z",
                    },
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "user",
                        "content": [{"type": "input_text", "text": "子任务问题"}],
                    },
                },
                {
                    "type": "response_item",
                    "payload": {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "子任务回答"}],
                    },
                },
            ],
        )
        sessions = {s["id"]: s for s in codex.list_sessions(quiet=True)}
        self.assertIn(parent, sessions)
        self.assertIn(child, sessions)
        self.assertIn("父线程回答", codex.format_session(parent))
        child_body = codex.format_session(child)
        self.assertIn("子任务回答", child_body)
        self.assertNotIn("父线程回答", child_body)
        self.assertEqual(self.ids("子任务"), {child})
        self.assertEqual(self.ids("父线程"), {parent})

    def test_corrupt_zst_is_skipped(self):
        bad = os.path.join(self.root, "2026", "09", "07", f"rollout-bad-{SID_C}.jsonl.zst")
        os.makedirs(os.path.dirname(bad), exist_ok=True)
        with open(bad, "wb") as f:
            f.write(b"not a zstd frame")
        self.assertIn(SID_A, self.ids())
        self.assertIn(SID_B, self.ids())

    def test_synthetic_user_messages_excluded(self):
        sid = "01a10000-2222-7222-8222-222222222222"
        path = os.path.join(self.root, "2026", "09", "11", f"{sid}.jsonl")
        _write(path, [
            {
                "type": "session_meta",
                "payload": {"session_id": sid, "timestamp": "2026-09-11T00:00:00Z"},
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{
                        "type": "input_text",
                        "text": "# AGENTS.md instructions\n\n<INSTRUCTIONS>\n合并 rules 的系统说明\n</INSTRUCTIONS>",
                    }],
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "user",
                    "content": [{"type": "input_text", "text": "真实请求：修 zstd"}],
                },
            },
            {
                "type": "response_item",
                "payload": {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": "好的"}],
                },
            },
        ])
        # 注入文本不应产生检索命中；真实请求仍可检索。
        self.assertEqual(self.ids("合并 rules"), {SID_A})
        self.assertEqual(self.ids("真实请求"), {sid})
        body = codex.format_session(sid)
        self.assertNotIn("AGENTS.md instructions", body)
        self.assertIn("真实请求：修 zstd", body)


if __name__ == "__main__":
    unittest.main()