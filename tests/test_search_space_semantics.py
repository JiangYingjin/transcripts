"""跨来源空格语义测试：空格 = AND，无空格 = 连续子串。"""

import json
import os
import sqlite3
import tempfile
import unittest

from transcripts import codex, kilocode
from transcripts.textutil import bigrams, fold


def _session(db, sid, title, created=1000):
    db.execute(
        "INSERT INTO session(id, project_id, title, slug, time_created, time_updated) "
        "VALUES(?,?,?,?,?,?)",
        (sid, "proj", title, sid, created, created),
    )


def _message_part(db, sid, mid, text, created=1000):
    db.execute(
        "INSERT INTO message(id, session_id, data, time_created) VALUES(?,?,?,?)",
        (mid, sid, json.dumps({"role": "user"}), created),
    )
    db.execute(
        "INSERT INTO part(id, message_id, session_id, data, time_created) VALUES(?,?,?,?,?)",
        (mid + "_p", mid, sid, json.dumps({"type": "text", "text": text}), created),
    )
    rowid = db.execute("SELECT rowid FROM part WHERE id=?", (mid + "_p",)).fetchone()[0]
    for gram in set(bigrams(fold(text))):
        db.execute("INSERT OR IGNORE INTO recall_bigram(gram, rowid) VALUES(?,?)", (gram, rowid))


class KiloSpaceSemanticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        path = os.path.join(self.tmp.name, "kilo.db")
        db = sqlite3.connect(path)
        db.executescript(
            """
            CREATE TABLE session(id TEXT PRIMARY KEY, project_id TEXT, title TEXT,
              slug TEXT, time_created INTEGER, time_updated INTEGER);
            CREATE TABLE message(id TEXT PRIMARY KEY, session_id TEXT, data TEXT,
              time_created INTEGER);
            CREATE TABLE part(id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT,
              data TEXT, time_created INTEGER);
            CREATE TABLE recall_bigram(gram INTEGER NOT NULL, rowid INTEGER NOT NULL,
              PRIMARY KEY(gram, rowid)) WITHOUT ROWID;
            """
        )
        # 两个词在不同 part：AND 应命中
        _session(db, "s1", "普通标题")
        _message_part(db, "s1", "m1", "这里提到音频", 1000)
        _message_part(db, "s1", "m2", "这里提到设备", 1100)
        # 两个词都在标题：应命中
        _session(db, "s2", "音频 设备 总结")
        # 标题只有第一个词：不应因标题部分命中而混入
        _session(db, "s3", "音频 单独")
        _message_part(db, "s3", "m3", "正文无关", 1200)
        # 连续子串：无空格应命中，空格 AND 也应命中
        _session(db, "s4", "连续词")
        _message_part(db, "s4", "m4", "上游TTFT 排查", 1300)
        # 只有上游：空格查询不应命中
        _session(db, "s5", "只有上游")
        _message_part(db, "s5", "m5", "上游有点慢", 1400)
        db.commit()
        db.close()

        self.old_paths = kilocode.KILO_DB_PATHS
        self.old_projects = kilocode.KILO_PROJECT_NAMES
        kilocode.KILO_DB_PATHS = [("test", path)]
        kilocode.KILO_PROJECT_NAMES = {}

    def tearDown(self):
        kilocode.KILO_DB_PATHS = self.old_paths
        kilocode.KILO_PROJECT_NAMES = self.old_projects
        self.tmp.cleanup()

    def ids(self, query):
        return {s["id"] for s in kilocode.list_sessions(search_q=query)}

    def test_space_is_and_and_no_space_is_contiguous(self):
        self.assertEqual(self.ids("音频 设备"), {"s1", "s2"})
        self.assertEqual(self.ids("音频设备"), set())
        self.assertEqual(self.ids("上游 TTFT"), {"s4"})
        self.assertEqual(self.ids("上游TTFT"), {"s4"})


class CodexSpaceSemanticsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "sessions")
        os.makedirs(self.root)
        self.old_roots = codex.SESSION_ROOTS
        self.old_index = codex.SESSION_INDEX
        codex.SESSION_ROOTS = (self.root,)
        codex.SESSION_INDEX = os.path.join(self.tmp.name, "session_index.jsonl")
        self.old_codex_index = os.environ.get("TRANSCRIPTS_CODEX_INDEX")
        os.environ["TRANSCRIPTS_CODEX_INDEX"] = os.path.join(self.tmp.name, "codex_index.sqlite")
        self._write(
            "a",
            "音频 与 设备 分开出现",
            "音频 here\n设备 there",
        )
        self._write("b", "连续词", "上游TTFT 排查")
        with open(codex.SESSION_INDEX, "w", encoding="utf-8") as f:
            f.writelines(
                json.dumps({"id": sid, "thread_name": sid, "updated_at": "2026-11-19T00:00:00Z"}) + "\n"
                for sid in ("a", "b")
            )

    def _write(self, sid, title, text):
        path = os.path.join(self.root, f"{sid}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "session_meta", "payload": {"id": sid, "timestamp": "2026-11-19T00:00:00Z"}}) + "\n")
            f.write(
                json.dumps(
                    {
                        "type": "response_item",
                        "payload": {
                            "type": "message",
                            "role": "user",
                            "content": [{"type": "input_text", "text": text}],
                        },
                    }
                )
                + "\n"
            )

    def tearDown(self):
        codex.SESSION_ROOTS = self.old_roots
        codex.SESSION_INDEX = self.old_index
        if self.old_codex_index is None:
            os.environ.pop("TRANSCRIPTS_CODEX_INDEX", None)
        else:
            os.environ["TRANSCRIPTS_CODEX_INDEX"] = self.old_codex_index
        self.tmp.cleanup()

    def ids(self, query):
        return {s["id"] for s in codex.list_sessions(search_q=query, quiet=True)}

    def test_space_is_and_and_no_space_is_contiguous(self):
        self.assertEqual(self.ids("音频 设备"), {"a"})
        self.assertEqual(self.ids("音频设备"), set())
        self.assertEqual(self.ids("上游 TTFT"), {"b"})
        self.assertEqual(self.ids("上游TTFT"), {"b"})


if __name__ == "__main__":
    unittest.main()