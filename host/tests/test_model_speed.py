"""model_speed：tokscale 速率口径与后台刷新。"""
from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import model_speed as ms  # noqa: E402


def _e(client, model, out, ms_, reasoning=0, samples=10):
    return {"client": client, "model": model, "output": out,
            "performance": {"totalDurationMs": ms_, "timedOutputTokens": out,
                            "timedReasoningTokens": reasoning, "sampleCount": samples}}


class TestFormula(unittest.TestCase):
    def test_reasoning_added_only_for_disjoint_clients(self):
        self.assertEqual(ms.effective_timed_output(_e("zcode", "m", 100, 1000, 50))[0], 150)
        self.assertEqual(ms.effective_timed_output(_e("antigravity-cli", "m", 100, 1000, 50))[0], 150)
        self.assertEqual(ms.effective_timed_output(_e("claude", "m", 100, 1000, 50))[0], 100)
        e = _e("x", "m", 1, 1)
        del e["client"]
        e["source"] = "Codex"
        e["performance"]["timedReasoningTokens"] = 4
        self.assertEqual(ms.effective_timed_output(e)[0], 5)

    def test_zero_duration_skipped(self):
        rows = ms.speed_rows([_e("claude", "a", 100, 0), {"client": "claude", "model": "b", "performance": None}])
        self.assertEqual(rows, [])

    def test_weighted_not_averaged(self):
        # 同名模型两个客户端：(100+900)/(1s+9s)=100 tok/s，而算术平均会是 100
        # 换一组能区分的：(100 + 100)/(1s + 9s) = 20，算术平均 = (100+11.1)/2
        rows = ms.speed_rows([_e("claude", "m", 100, 1000), _e("codex", "m", 100, 9000)])
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["tps"], 20.0)

    def test_sorted_desc(self):
        rows = ms.speed_rows([_e("claude", "slow", 10, 1000), _e("claude", "fast", 100, 1000)])
        self.assertEqual([r["model"] for r in rows], ["fast", "slow"])

    def test_window_args(self):
        a = ms.window_args(date(2026, 12, 2))
        self.assertIn("today:2026-12-02:2026-12-02", a)
        self.assertIn("week:2026-11-26:2026-12-02", a)
        self.assertIn("d30:2026-11-03:2026-12-02", a)
        self.assertIn("month:2026-12-01:2026-12-02", a)
        self.assertIn("all::", a)
        self.assertEqual(len(a), 2 * len(ms.WINDOWS))

    def test_d30_window_exists_and_is_29_days_back(self):
        self.assertIn("d30", ms.WINDOWS)
        # 30 天窗口与 tm_source 的 periods["30d"] 同口径：含今天共 30 天
        args = ms.window_args(date(2026, 3, 1))
        self.assertIn("d30:2026-01-31:2026-03-01", args)      # 跨月 + 2 月
        args = ms.window_args(date(2026, 1, 1))
        self.assertIn("d30:2025-12-03:2026-01-01", args)      # 跨年

    def test_parse_windows(self):
        self.assertEqual(ms.parse_windows({"entries": [1]}), {"today": [1]})
        self.assertEqual(ms.parse_windows({"windows": {"week": {"entries": [2]}}}), {"week": [2]})
        self.assertEqual(ms.parse_windows(None), {})

    def test_fmt(self):
        self.assertEqual(ms.fmt_tps(None), "—")
        self.assertEqual(ms.fmt_tps(123.4), "123")
        self.assertEqual(ms.fmt_tps(12.0), "12")
        self.assertEqual(ms.fmt_tps(1.25), "1.25")


class TestMatching(unittest.TestCase):
    def test_aggregate_uses_merged_model_names(self):
        got = ms.aggregate([_e("workbuddy", "hy4-flash-free", 10, 1000),
                            _e("codebuddy", "hy4-flash", 20, 1000),
                            _e("workbuddy", "hy4-free", 30, 1000),
                            _e("workbuddy", "hy4", 40, 1000),
                            _e("dsh", "deepseek-flash", 5, 1000),
                            _e("zcode", "deepseek-v4.1-flash", 15, 1000)])
        self.assertEqual({k: (v["out"], v["ms"]) for k, v in got.items()},
                         {"hy4-flash": (30.0, 2000.0), "hy4": (70.0, 2000.0),
                          "deepseek-v4.1-flash": (20.0, 2000.0)})

    def test_match_speed_canonical_name(self):
        rows = [{"model": "claude-opus-5-5", "tps": 88.0, "out": 88.0, "ms": 1000.0},
                {"model": "claude-opus-4-6", "tps": 87.4, "out": 87.4, "ms": 1000.0}]
        self.assertEqual(ms.match_speed(rows, "claude-opus-5-5"), 88.0)
        self.assertEqual(ms.match_speed(rows, "Claude/claude-opus-4-6-thinking-20260101"), 87.4)
        self.assertIsNone(ms.match_speed(rows, "claude-sonnet-5-5"))
        self.assertIsNone(ms.match_speed([], "claude-opus-5-5"))
        self.assertIsNone(ms.match_speed(rows, ""))

    def test_match_speed_sums_variants_weighted(self):
        rows = [{"model": "claude-opus-4-6", "tps": 100.0, "out": 100.0, "ms": 1000.0},
                {"model": "claude-opus-4-6-thinking", "tps": 10.0, "out": 100.0, "ms": 9000.0}]
        # 合并后同名：分子分母分别累加 (200 / 10s = 20)，不是对 100 和 10 求平均
        self.assertAlmostEqual(ms.match_speed(rows, "claude-opus-4-6"), 20.0)

    def test_match_speed_merges_alias_and_free_variants(self):
        rows = [{"model": "deepseek-flash", "out": 100.0, "ms": 1000.0},
                {"model": "deepseek-v4.1-flash", "out": 300.0, "ms": 3000.0},
                {"model": "hy4-flash-free", "out": 50.0, "ms": 1000.0},
                {"model": "hy4-flash", "out": 50.0, "ms": 1000.0}]
        self.assertAlmostEqual(ms.match_speed(rows, "deepseek-v4.1-flash"), 100.0)
        self.assertAlmostEqual(ms.match_speed(rows, "hy4-flash-free"), 50.0)


class TestSource(unittest.TestCase):
    def _src(self, payloads):
        t = [0.0]
        it = iter(payloads)
        src = ms.ModelSpeedSource(cmd="fake", runner=lambda _a: next(it), clock=lambda: t[0])
        return src, t

    def test_refresh_replaces_rows_and_keeps_one_snapshot_per_window(self):
        p1 = {"windows": {"today": {"entries": [_e("claude", "m", 1000, 10000)]}}}
        p2 = {"windows": {"today": {"entries": [_e("claude", "m", 1500, 12000)]}}}
        src, _t = self._src([p1, p2])
        src.interval = 1e9  # rows() 不触发后台刷新
        self.assertTrue(src.refresh_now())
        self.assertAlmostEqual(src.rows("today")[0]["tps"], 100.0)   # 1000 / 10s
        self.assertNotIn("live", src.rows("today")[0])                # 已删除「实时」字段
        self.assertTrue(src.refresh_now())
        self.assertAlmostEqual(src.rows("today")[0]["tps"], 125.0)   # 1500 / 12s

    def test_windows_are_independent(self):
        payload = {"windows": {"today": {"entries": [_e("claude", "fast", 100, 1000)]},
                               "week": {"entries": [_e("claude", "slow", 100, 10000)]}}}
        src, _t = self._src([payload])
        src.interval = 1e9
        src.refresh_now()
        self.assertEqual([r["model"] for r in src.rows("today")], ["fast"])
        self.assertEqual([r["model"] for r in src.rows("week")], ["slow"])
        self.assertEqual(src.rows("month"), [])                       # 没下发的窗口 = 空，不回落

    def test_failure_keeps_old_data(self):
        def boom(_a):
            raise RuntimeError("x")
        src = ms.ModelSpeedSource(cmd="fake", runner=boom, clock=lambda: 0.0)
        self.assertFalse(src.refresh_now())
        self.assertEqual(src.rows("week"), [])
        self.assertIn("x", src.status()["error"])

    def test_single_flight(self):
        src = ms.ModelSpeedSource(cmd="fake", runner=lambda _a: {}, clock=lambda: 0.0)
        src._busy = True
        self.assertFalse(src.refresh_now())


if __name__ == "__main__":
    unittest.main()
