"""zcode_source：ZCode 账本 -> 当前会话解码速度。"""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import zcode_source as zs  # noqa: E402

SCHEMA = """
CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT, directory TEXT, title TEXT,
  time_created INTEGER, time_updated INTEGER, time_archived INTEGER, time_deleted INTEGER);
CREATE TABLE model_usage (session_id TEXT, turn_id TEXT, query_source TEXT, model_id TEXT, status TEXT,
  started_at INTEGER, completed_at INTEGER, duration_ms INTEGER, time_to_first_token_ms INTEGER,
  input_tokens INTEGER, output_tokens INTEGER, reasoning_tokens INTEGER,
  cache_read_input_tokens INTEGER, cache_creation_input_tokens INTEGER, computed_total_tokens INTEGER);
"""


def make_db(rows, sessions):
    tmp = Path(tempfile.mkdtemp(prefix="ss-zcode-"))
    path = tmp / "db.sqlite"
    con = sqlite3.connect(path)
    con.executescript(SCHEMA)
    for sid, title, updated in sessions:
        con.execute("INSERT INTO session (id,parent_id,directory,title,time_updated) VALUES (?,NULL,'C:/x',?,?)",
                    (sid, title, updated))
    for row in rows:
        con.execute(
            """INSERT INTO model_usage (session_id, turn_id, query_source, model_id, status, started_at,
                 completed_at, duration_ms, time_to_first_token_ms, input_tokens, output_tokens,
                 reasoning_tokens, cache_read_input_tokens, cache_creation_input_tokens, computed_total_tokens)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            row,
        )
    con.commit()
    con.close()
    return path


def row(sid, out, reason, dur, ttft, inp=1000, completed=1000, status="completed"):
    # output_tokens 已包含 reasoning；computed_total = input + output
    return (sid, "t1", "main_turn", "glm-5.3", status, completed - dur, completed, dur, ttft,
            inp, out, reason, 0, 0, inp + out)


class TestSnapshot(unittest.TestCase):
    def test_decode_uses_output_only_and_excludes_ttft(self):
        path = make_db(
            [row("sess_a", 100, 40, 2000, 500), row("sess_b", 50, 10, 1000, 0)],
            [("sess_a", "A", 2000), ("sess_b", "B", 1000)],
        )
        s = zs.snapshot(path, "sess_a", ttl=0)
        self.assertIsNotNone(s)
        self.assertEqual(s["decode_tok_s"], 66.7)   # 100 / (2s - 0.5s)，不是 140 / 1.5s
        self.assertEqual(s["whole_tok_s"], 50.0)    # 100 / 2s
        self.assertEqual(s["last_tok_s"], 50.0)
        self.assertEqual(s["last_tpm"], 33000)      # (1000 in + 100 out) / 2s * 60
        self.assertEqual(s["last_decode_tok_s"], 66.7)

    def test_decode_numerator_matches_ttft_rows(self):
        path = make_db(
            [row("sess_a", 100, 0, 2000, 500, completed=1000),
             row("sess_a", 900, 0, 1000, 0, completed=2000)],
            [("sess_a", "A", 2000)],
        )
        s = zs.snapshot(path, "sess_a", ttl=0)
        self.assertEqual(s["decode_tok_s"], 66.7)   # 只算有 TTFT 的 100 tok / 1.5s
        self.assertEqual(s["whole_tok_s"], 333.3)   # 两行 1000 tok / 3s

    def test_picks_latest_top_level_session(self):
        path = make_db(
            [row("sess_old", 10, 0, 1000, 100, completed=1000),
             row("sess_subagent_x", 999, 0, 1000, 100, completed=9000),
             row("sess_new", 100, 0, 2000, 500, completed=5000)],
            [("sess_old", "Old", 1000), ("sess_new", "New", 5000), ("sess_subagent_x", "Sub", 9000)],
        )
        s = zs.snapshot(path, None, ttl=0)
        self.assertEqual(s["session_id"], "sess_new")
        self.assertEqual(s["decode_tok_s"], 66.7)

    def test_missing_or_empty_db_returns_none(self):
        self.assertIsNone(zs.snapshot(Path(tempfile.mkdtemp()) / "nope.sqlite", None, ttl=0))
        path = make_db([], [])
        self.assertIsNone(zs.snapshot(path, None, ttl=0))


if __name__ == "__main__":
    unittest.main()
