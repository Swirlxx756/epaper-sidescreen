"""detail_tables：数据明细表格的纯函数测试。"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import detail_tables as dt  # noqa: E402
import tm_source  # noqa: E402


def _period(tokens=0, cost=0.0, models=None, client_models=None, costs=None, client_costs=None):
    return {
        "tokens": tokens, "cost": cost,
        "cache_read": tokens // 2, "cache_write": 0, "output": tokens // 10, "unclassified": 0,
        "models": dict(models or {}), "model_costs": {}, "model_cache_reads": {}, "model_cache_writes": {},
        "model_outputs": {}, "clients": {}, "client_costs": {},
        "client_cache_reads": {}, "client_cache_writes": {}, "client_outputs": {},
        "client_models": dict(client_models or {}), "client_model_costs": dict(client_costs or {}),
    }


def snapshot():
    snap = tm_source.TmSnapshot()
    snap.periods = {
        "today": _period(300, 1.5, {"deepseek-v4.1-flash": 300}, {"zcode": {"deepseek-v4.1-flash": 300}},
                         client_costs={"zcode": {"deepseek-v4.1-flash": 1.5}}),
        "month": _period(800, 4.0, {"deepseek-v4.1-flash": 800}, {"zcode": {"deepseek-v4.1-flash": 800}}),
        "allTime": _period(
            1500, 9.0,
            {"deepseek-v4.1-flash": 900, "deepseek-flash": 600},
            {"zcode": {"deepseek-v4.1-flash": 900}, "dsh": {"deepseek-flash": 600}},
            client_costs={"zcode": {"deepseek-v4.1-flash": 6.0}, "dsh": {"deepseek-flash": 3.0}},
        ),
    }
    snap.history = {"active_days": 3, "current_streak": 2, "longest_streak": 3, "peak_day_tokens": 800,
                    "favorite_model": "deepseek-v4.1-flash", "messages": 12, "active_time_ms": 3_600_000,
                    "first_date": "2026-12-01", "last_date": "2026-12-03"}
    snap.daily_totals = [
        {"date": "2026-12-03", "tokens": 300, "cost": 1.5, "active_ms": 600_000},
        {"date": "2026-12-02", "tokens": 500, "cost": 2.5, "active_ms": 1_800_000},
    ]
    snap.devices = [{"id": "pc", "hostname": "PC", "os": "Windows", "platform": "win32",
                     "updated_at": datetime(2026, 12, 3, 1, 2, 3, tzinfo=timezone.utc),
                     "today_valid": True, "today_tokens": 300, "today_cost": 1.5,
                     "month_tokens": 800, "month_cost": 4.0, "total_tokens": 1500, "total_cost": 9.0}]
    snap.observed_at = datetime(2026, 12, 3, 1, 2, 3, tzinfo=timezone.utc)
    snap.all_quota = ()
    return snap


class DetailTablesTests(unittest.TestCase):
    def test_sections_cover_all_sources(self):
        sections = dt.build_sections({"mouse": {"st": "ok", "pct": 80}}, {"snap": snapshot(), "zcode": None,
                                                                       "weather": None, "todos": [], "board": None,
                                                                       "msg_times": {}}, datetime(2026, 12, 3, 1, tzinfo=timezone.utc))
        titles = [s["title"] for s in sections]
        for title in ("概览（跨设备）", "模型 · 按客户端", "模型 · 汇总", "额度", "每日活动", "设备"):
            self.assertIn(title, titles)

    def test_client_model_rows_keep_different_deepseek_ids(self):
        sections = dt.build_sections({}, {"snap": snapshot(), "speeds": {"rows": {}, "status": {}}},
                                     datetime(2026, 12, 3, 1, tzinfo=timezone.utc))
        table = next(s for s in sections if s["title"] == "模型 · 按客户端")
        rows = {(row[0], row[1]): row for row in table["rows"]}
        self.assertIn(("zcode", "deepseek-v4.1-flash"), rows)
        self.assertIn(("dsh", "deepseek-flash"), rows)
        self.assertEqual(rows[("zcode", "deepseek-v4.1-flash")][4], "900")
        self.assertEqual(rows[("dsh", "deepseek-flash")][4], "600")

    def test_daily_total_and_device_rows(self):
        sections = dt.build_sections({}, {"snap": snapshot()}, datetime(2026, 12, 3, 1, tzinfo=timezone.utc))
        daily = next(s for s in sections if s["title"] == "每日活动")
        self.assertEqual(daily["rows"][0][0], "合计")
        self.assertEqual(daily["rows"][0][1], "800")
        devices = next(s for s in sections if s["title"] == "设备")
        self.assertEqual(devices["rows"][0][0], "pc")
        self.assertEqual(devices["rows"][0][4], "1,500")

    def test_zcode_rows_helper(self):
        rows = dt._zcode_rows({
            "session_id": "sess_a", "title": "T", "model": "glm", "calls": 10,
            "decode_tok_s": 111.6, "whole_tok_s": 62.0, "last_tok_s": 72.3,
            "last_decode_tok_s": 99.3, "last_tpm": 717400,
        })
        self.assertEqual(rows[4][1], "111.6 tok/s")
        self.assertIn("717,400", rows[8][1])

    def test_group_fields_are_consistent(self):
        sections = dt.build_sections({}, {"snap": snapshot()}, datetime(2026, 12, 3, 1, tzinfo=timezone.utc))
        by_title = {s["title"]: s for s in sections}
        for sec in sections:
            n = len(sec["columns"])
            if "groups" in sec:
                self.assertEqual(sum(span for _label, span in sec["groups"]), n, sec["title"])
                self.assertTrue(all(span > 0 for _label, span in sec["groups"]))
            if "short" in sec:
                self.assertEqual(len(sec["short"]), n, sec["title"])
            if "tones" in sec:
                self.assertEqual([len(t) for t in sec["tones"]], [len(r) for r in sec["rows"]])
            self.assertEqual(len(sec["align"]), n)
        summary = by_title["模型 · 汇总"]
        self.assertEqual([g[0] for g in summary["groups"]], ["", "Tokens", "占比", "费用", "速度 tok/s"])
        self.assertEqual(summary["short"][1:4], ["今日", "本月", "累计"])
        self.assertEqual(by_title["概览（跨设备）"]["short"], ["指标", "今日", "本月", "累计"])
        self.assertEqual([g[0] for g in by_title["设备"]["groups"]], ["", "", "Tokens", "费用", "", ""])
        self.assertEqual([g[0] for g in by_title["模型 · 按客户端"]["groups"]], ["", "", "Tokens", "费用"])
        self.assertEqual(by_title["额度"]["merge"], [0, 1])

    def test_quota_tones(self):
        tones = dt._quota_tones([
            ["Claude", "Pro", "5h", "100%", "—", "—", "正常"],
            ["Claude", "Pro", "Week", "20%", "—", "—", "偏旧"],
            ["Antigravity", "", "C/G", "—/0%", "—", "—", "无数据"],
            ["DeepSeek", "PAYG", "余额", "¥58.68", "—", "—", "正常"],
        ])
        self.assertEqual(tones[0], [""] * 7)
        self.assertEqual((tones[1][3], tones[1][6]), ("err", "warn"))
        self.assertEqual((tones[2][3], tones[2][6]), ("err", "muted"))
        self.assertEqual(tones[3][3], "")

    def test_empty_snapshot_never_raises(self):
        sections = dt.build_sections({}, {}, datetime(2026, 12, 3, 1, tzinfo=timezone.utc))
        self.assertIsInstance(sections, list)
        for section in sections:
            self.assertTrue(section["columns"])
            for row in section["rows"]:
                self.assertEqual(len(row), len(section["columns"]))


if __name__ == "__main__":
    unittest.main()
