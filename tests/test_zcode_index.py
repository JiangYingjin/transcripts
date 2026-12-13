"""ZCode 检索索引单元测试（stdlib unittest，无外部依赖）。"""

import json
import os
import sqlite3
import tempfile
import unittest

from transcripts import zcode_index


def _msg(role, kind, created, visibility=None):
    data = {
        "role": role,
        "time": {"created": created},
        "semantics": {"kind": kind},
    }
    if visibility:
        data["visibility"] = visibility
    return json.dumps(data)


def _text_part(text, synthetic=False):
    data = {"type": "text", "text": text}
    if synthetic:
        data["synthetic"] = 1
    return json.dumps(data)


class ZCodeIndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "db.sqlite")
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(
            """
            CREATE TABLE session(
              id TEXT PRIMARY KEY, project_id TEXT, workspace_id TEXT, parent_id TEXT,
              slug TEXT, directory TEXT, title TEXT, version TEXT,
              time_created INTEGER, time_updated INTEGER,
              task_type TEXT NOT NULL DEFAULT 'interactive', time_deleted INTEGER);
            CREATE TABLE message(
              id TEXT PRIMARY KEY, session_id TEXT, time_created INTEGER,
              time_updated INTEGER, data TEXT);
            CREATE TABLE part(
              id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT,
              time_created INTEGER, time_updated INTEGER, data TEXT, sequence INTEGER);
            CREATE INDEX part_session_idx ON part(session_id);
            """
        )
        s = self.conn.execute
        # 正常会话
        s(
            "INSERT INTO session VALUES('sess_parent','proj','ws',NULL,'slug',"
            "'/home/user/proj','PARENT_TITLE_UNIQUE 网络','1',1000,7000,'interactive',NULL)"
        )
        s(
            "INSERT INTO message VALUES('m1','sess_parent',1000,1000,?)",
            (_msg("user", "user_prompt", 1000),),
        )
        s(
            "INSERT INTO part VALUES('p1','m1','sess_parent',1000,1000,?,0)",
            (_text_part("真实的用户问题 网络设备 ALPHA_ONLY"),),
        )
        s(
            "INSERT INTO part VALUES('p1s','m1','sess_parent',1000,1000,?,1)",
            (_text_part("ENV_MARKER_SHOULD_NOT_MATCH", synthetic=True),),
        )
        s(
            "INSERT INTO message VALUES('m2','sess_parent',1100,1100,?)",
            (_msg("assistant", "assistant_response", 1100),),
        )
        s(
            "INSERT INTO part VALUES('p2','m2','sess_parent',1100,1100,?,0)",
            (_text_part("这是助手的回答 网络设备 BETA_ONLY"),),
        )
        s(
            "INSERT INTO part VALUES('p3','m2','sess_parent',1100,1100,?,1)",
            (
                json.dumps(
                    {
                        "type": "tool",
                        "tool": "Bash",
                        "state": {"status": "error", "error": "ERR_UNIQUE_TOKEN"},
                    }
                ),
            ),
        )
        s(
            "INSERT INTO part VALUES('p4','m1','sess_parent',1000,1000,?,2)",
            (json.dumps({"type": "file", "filename": "attachment-unique.txt"}),),
        )
        s(
            "INSERT INTO part VALUES('p5','m2','sess_parent',1100,1100,?,2)",
            (
                json.dumps(
                    {
                        "type": "tool",
                        "tool": "Agent",
                        "state": {
                            "status": "completed",
                            "output": "[Subagent hand-back] report follows:\n  SUBAGENT_UNIQUE_REPORT",
                        },
                    }
                ),
            ),
        )
        # 3 字 CJK 假阳：包含 甲乙/乙丙 两个 bigram，但不包含连续 甲乙丙
        s(
            "INSERT INTO message VALUES('m3','sess_parent',1200,1200,?)",
            (_msg("assistant", "assistant_response", 1200),),
        )
        s(
            "INSERT INTO part VALUES('p6','m3','sess_parent',1200,1200,?,0)",
            (_text_part("甲乙X乙丙"),),
        )
        # fork：继承前缀 + 新内容
        s(
            "INSERT INTO session VALUES('sess_fork','proj','ws','sess_parent','slug',"
            "'/home/user/proj','Fork of 真实标题','1',5000,8000,'fork',NULL)"
        )
        s(
            "INSERT INTO message VALUES('fm1','sess_fork',1000,1000,?)",
            (_msg("user", "user_prompt", 1000),),
        )
        s(
            "INSERT INTO part VALUES('fp1','fm1','sess_fork',1000,1000,?,0)",
            (_text_part("真实的用户问题 网络设备"),),
        )
        s(
            "INSERT INTO message VALUES('fm2','sess_fork',6000,6000,?)",
            (_msg("user", "user_prompt", 6000),),
        )
        s(
            "INSERT INTO part VALUES('fp2','fm2','sess_fork',6000,6000,?,0)",
            (_text_part("分叉里的新内容 FORK_ONLY"),),
        )
        # 全 synthetic 的噪声会话
        s(
            "INSERT INTO session VALUES('sess_noise','proj','ws',NULL,'slug',"
            "'/home/user/proj','噪声会话','1',2000,2000,'interactive',NULL)"
        )
        s(
            "INSERT INTO message VALUES('nm1','sess_noise',2000,2000,?)",
            (_msg("user", "system_reminder", 2000),),
        )
        s(
            "INSERT INTO part VALUES('np1','nm1','sess_noise',2000,2000,?,0)",
            (_text_part("网络伪命中 NOISE_ONLY", synthetic=True),),
        )
        # 已删除会话
        s(
            "INSERT INTO session VALUES('sess_deleted','proj','ws',NULL,'slug',"
            "'/home/user/proj','已删除','1',3000,3000,'interactive',1)"
        )
        s(
            "INSERT INTO message VALUES('dm1','sess_deleted',3000,3000,?)",
            (_msg("user", "user_prompt", 3000),),
        )
        s(
            "INSERT INTO part VALUES('dp1','dm1','sess_deleted',3000,3000,?,0)",
            (_text_part("DELETED_ONLY"),),
        )
        self.conn.commit()
        zcode_index.sync(self.conn, rebuild=True)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def ids(self, query):
        return {r["id"] for r in zcode_index.search(self.conn, query)}

    def test_synthetic_and_deleted_excluded(self):
        self.assertEqual(self.ids("NOISE_ONLY"), set())
        self.assertEqual(self.ids("ENV_MARKER_SHOULD_NOT_MATCH"), set())
        self.assertEqual(self.ids("DELETED_ONLY"), set())

    def test_fork_boundary(self):
        self.assertEqual(self.ids("真实的用户问题"), {"sess_parent"})
        self.assertEqual(self.ids("FORK_ONLY"), {"sess_fork"})

    def test_file_error_and_agent(self):
        self.assertEqual(self.ids("ERR_UNIQUE_TOKEN"), {"sess_parent"})
        self.assertEqual(self.ids("attachment-unique"), {"sess_parent"})
        self.assertEqual(self.ids("SUBAGENT_UNIQUE_REPORT"), {"sess_parent"})

    def test_exact_cjk_verification(self):
        # 两个 bigram 都在，但不是连续子串，不能命中
        self.assertEqual(self.ids("甲乙丙"), set())
        self.assertEqual(self.ids("甲乙"), {"sess_parent"})

    def test_latin_one_char_and_mixed(self):
        self.assertEqual(self.ids("UNIQUE_TOKEN"), {"sess_parent"})
        self.assertEqual(self.ids("网"), {"sess_parent"})
        self.assertEqual(self.ids("网络 FORK_ONLY"), set())
        self.assertEqual(self.ids("网络 设备"), {"sess_parent"})

    def test_title_hit(self):
        self.assertEqual(self.ids("PARENT_TITLE_UNIQUE"), {"sess_parent"})

    def test_and_across_parts_and_contiguous(self):
        # 两个词分别在不同 part 中，session 级 AND 仍命中
        self.assertEqual(self.ids("ALPHA_ONLY BETA_ONLY"), {"sess_parent"})
        # 无空格视为连续子串，不应命中
        self.assertEqual(self.ids("ALPHA_ONLYBETA_ONLY"), set())

    def test_incremental_update(self):
        self.conn.execute(
            "UPDATE part SET data=?, time_updated=9000 WHERE id='p2'",
            (_text_part("这是更新后的 增量新内容"),),
        )
        self.conn.commit()
        zcode_index.sync(self.conn)
        self.assertEqual(self.ids("增量新内容"), {"sess_parent"})
        self.assertEqual(self.ids("这是助手的回答"), set())

    def test_rebuild_consistency(self):
        before = self.ids("网络 设备")
        zcode_index.sync(self.conn, rebuild=True)
        self.assertEqual(before, self.ids("网络 设备"))


if __name__ == "__main__":
    unittest.main()