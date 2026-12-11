"""Token Monitor Hub 文件读取测试。数据全是缩小的合成 fixture，不含真实账号 / 项目。"""
import copy
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tm_source
from tm_source import build_snapshot

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hub-devices.synthetic.json"
NOW = datetime(2026, 10, 28, 9, 10, tzinfo=timezone.utc)


def load_raw():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def provider(snap, key):
    return next(p for p in snap.quota if p.key == key)


def items(p):
    return [(i.l, i.left) for i in p.items]


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()
        self.snap = build_snapshot(self.raw, NOW)

    def test_totals_and_today_sum_over_devices(self):
        self.assertEqual(self.snap.total_tokens, 6_500_000_000)
        self.assertAlmostEqual(self.snap.total_cost, 2100.0)
        self.assertEqual(self.snap.today_tokens, 1_130_000_000)
        self.assertAlmostEqual(self.snap.today_cost, 311.5)

    def test_device_whose_today_has_ended_is_left_out_of_today(self):
        self.raw["devices"]["dev-b"]["periodWindows"]["today"]["endsAt"] = "2026-10-28T08:00:00.000Z"
        snap = build_snapshot(self.raw, NOW)
        self.assertEqual(snap.today_tokens, 1_000_000_000)
        self.assertAlmostEqual(snap.today_cost, 300.0)
        self.assertEqual(snap.total_tokens, 6_500_000_000)  # 累计不受影响

    def test_models_top8_by_tokens_with_share_of_total(self):
        # 快照保留前 8（models 消息仍只发前 5，见 test_dashboard_v2.ModelsTests）
        self.assertEqual([(m.name, m.tokens, m.pct) for m in self.snap.models], [
            ("claude-opus-5-5", 4_200_000_000, 65),
            ("gpt-6.1-sol", 1_000_000_000, 15),
            ("claude-sonnet-5-5", 500_000_000, 8),
            ("deepseek-v4.1-flash", 300_000_000, 5),   # 与 gpt-5.6-sol 同量，按名字排
            ("gpt-5.6-sol", 300_000_000, 5),
            ("claude-haiku-5-5", 100_000_000, 2),
            ("other-model", 50_000_000, 1),       # 与 tiny-model 同量，按名字排
            ("tiny-model", 50_000_000, 1),
        ])

    def test_today_models_sum_live_devices_with_today_total_as_denominator(self):
        self.assertEqual([(m.name, m.tokens, m.pct) for m in self.snap.today_models], [
            ("claude-opus-5-5", 730_000_000, 65), ("claude-sonnet-5-5", 300_000_000, 27),
            ("deepseek-v4.1-flash", 100_000_000, 9)])
        self.raw["devices"]["dev-b"]["periodWindows"]["today"]["endsAt"] = "2026-10-28T08:00:00.000Z"
        snap = build_snapshot(self.raw, NOW)   # dev-b 的今天已过：不计入今日模型
        self.assertEqual([(m.name, m.pct) for m in snap.today_models],
                         [("claude-opus-5-5", 60), ("claude-sonnet-5-5", 30), ("deepseek-v4.1-flash", 10)])

    def test_quota_has_only_the_four_providers_in_fixed_order(self):
        self.assertEqual([p.name for p in self.snap.quota], ["Claude", "Codex", "Antigravity", "DeepSeek"])

    def test_all_quota_includes_extra_configured_providers(self):
        self.raw["devices"]["dev-a"]["limits"]["providers"].extend([
            {"provider": "opencode", "status": "ok", "accountLabel": "Go",
             "updatedAt": "2026-10-28T09:09:00.000Z",
             "windows": [{"kind": "session", "usedPercent": 20}, {"kind": "weekly", "usedPercent": 50}]},
            {"provider": "zai", "status": "ok", "updatedAt": "2026-10-28T09:09:00.000Z",
             "balance": {"amount": 12.5, "currency": "CNY"}},
            {"provider": "workbuddy", "status": "notConfigured"},
        ])
        snap = build_snapshot(self.raw, NOW)
        self.assertEqual([p.key for p in snap.quota], ["claude", "codex", "antigravity", "deepseek"])
        self.assertEqual([p.key for p in snap.all_quota], ["claude", "codex", "antigravity", "deepseek", "opencode", "zai"])
        oc = next(p for p in snap.all_quota if p.key == "opencode")
        self.assertEqual((oc.name, oc.plan, items(oc)), ("OpenCode", "Go", [("5h", 80), ("Week", 50)]))
        zai = next(p for p in snap.all_quota if p.key == "zai")
        self.assertEqual((zai.name, zai.bal), ("GLM", "¥12.50"))

    def test_opencode_monthly_billing_window_becomes_text_when_two_bars_exist(self):
        self.raw["devices"]["dev-a"]["limits"]["providers"].append({
            "provider": "opencode", "status": "ok", "accountLabel": "Go",
            "updatedAt": "2026-10-28T09:09:00.000Z",
            "windows": [
                {"kind": "session", "label": "", "usedPercent": 0, "resetsAt": "2026-10-28T14:00:00.000Z"},
                {"kind": "weekly", "label": "", "usedPercent": 4, "resetsAt": "2026-11-02T00:00:00.000Z"},
                {"kind": "billing", "label": "", "usedPercent": 25, "resetsAt": "2026-11-20T20:12:36.000Z",
                 "windowMinutes": 43200},
            ],
        })
        snap = build_snapshot(self.raw, NOW)
        oc = next(p for p in snap.all_quota if p.key == "opencode")
        self.assertEqual(items(oc), [("5h", 100), ("Week", 96)])
        self.assertEqual([(t.name, t.lefts) for t in oc.txt], [("Month", (75,))])
        self.assertEqual(oc.txt[0].resets, (datetime(2026, 11, 20, 20, 12, 36, tzinfo=timezone.utc),))
        self.assertIsNone(oc.bal)

    def test_monthly_billing_window_becomes_bar_when_slots_available(self):
        dev = self.raw["devices"]["dev-a"]
        codex = next(x for x in dev["limits"]["providers"] if x["provider"] == "codex")
        codex["accountLabel"] = "Free"
        codex["windows"] = [{
            "kind": "billing", "label": "Monthly", "usedPercent": 2,
            "resetsAt": "2026-11-17T01:21:25.000Z", "windowMinutes": 43200,
        }]
        snap = build_snapshot(self.raw, NOW)
        p = provider(snap, "codex")
        self.assertEqual((p.plan, items(p), p.txt, p.bal), ("Free", [("Month", 98)], (), None))
        self.assertEqual(p.items[0].resets_at, datetime(2026, 11, 17, 1, 21, 25, tzinfo=timezone.utc))

    def test_quota_picks_newest_ok_reading_across_devices(self):
        claude = provider(self.snap, "claude")  # dev-b 的 ok 读数（09:09:50）比 dev-a（09:09:00）新；unavailable 被忽略
        self.assertTrue(claude.ok)
        self.assertEqual(claude.plan, "Max 5x")
        self.assertEqual(items(claude), [("5h", 60), ("Week", 63)])   # 带标签的 Fable 窗口不要
        codex = provider(self.snap, "codex")      # dev-a 更新（09:09:40 vs 09:05:00）
        self.assertEqual(items(codex), [("5h", 53), ("Week", 93)])
        self.assertEqual(codex.items[0].resets_at, datetime(2026, 10, 28, 11, 56, tzinfo=timezone.utc))

    def test_antigravity_gemini_is_two_bars_and_other_groups_are_text(self):
        p = provider(self.snap, "antigravity")
        # Gemini 5h 100% / 周 96.8% 各一条（不再合并）；Claude/GPT 5h 71.7% / 周 63.6%；Argon 周 0%
        self.assertEqual(items(p), [("Gem 5h", 100), ("Gem Week", 97)])
        self.assertEqual(p.items[0].resets_at, datetime(2026, 10, 28, 14, 9, tzinfo=timezone.utc))
        self.assertEqual([(t.name, t.lefts) for t in p.txt], [("4 Argon", (0,)), ("C/G", (72, 64))])
        self.assertEqual(p.txt[1].resets[1], datetime(2026, 10, 30, 6, 14, 46, tzinfo=timezone.utc))

    def test_antigravity_tolerates_missing_groups_and_windows(self):
        dev = self.raw["devices"]["dev-a"]
        ag = next(x for x in dev["limits"]["providers"] if x["provider"] == "antigravity")
        ag["windows"] = [
            {"kind": "weekly", "label": "Claude/GPT weekly", "usedPercent": 95, "resetsAt": "2026-10-30T06:00:00.000Z"},
            {"kind": "session", "label": "Gemini 5-hour", "usedPercent": 10, "resetsAt": "2026-10-28T12:00:00.000Z"},
            {"kind": "weekly", "label": "Brand New Group weekly", "usedPercent": 1},
        ]
        p = provider(build_snapshot(self.raw, NOW), "antigravity")
        self.assertEqual(items(p), [("Gem 5h", 90)])                    # 没有 Gemini 周窗口：只有一条
        self.assertEqual([(t.name, t.lefts) for t in p.txt], [("C/G", (None, 5))])   # 缺 5h：写 --
        ag["windows"] = []
        p = provider(build_snapshot(self.raw, NOW), "antigravity")
        self.assertEqual((p.items, p.txt, p.bal), ((), (), None))

    def test_argon_name_comes_from_the_label(self):
        dev = self.raw["devices"]["dev-a"]
        ag = next(x for x in dev["limits"]["providers"] if x["provider"] == "antigravity")
        ag["windows"] = [{"kind": "weekly", "label": "Gemini 5 Argon weekly", "usedPercent": 40}]
        self.assertEqual(provider(build_snapshot(self.raw, NOW), "antigravity").txt[0].name, "5 Argon")

    def test_at_most_two_bars_per_provider(self):
        dev = self.raw["devices"]["dev-a"]
        cl = next(x for x in dev["limits"]["providers"] if x["provider"] == "claude")
        cl["updatedAt"] = "2026-10-28T09:10:00.000Z"
        cl["windows"] += [{"kind": "weekly", "usedPercent": 1}, {"kind": "session", "usedPercent": 2}]
        self.assertEqual(len(provider(build_snapshot(self.raw, NOW), "claude").items), 2)

    def test_deepseek_balance_and_plan_abbreviation(self):
        p = provider(self.snap, "deepseek")
        self.assertEqual((p.plan, p.bal, p.items), ("PAYG", "¥38.66", ()))
        self.raw["devices"]["dev-a"]["limits"]["providers"][3]["balance"]["currency"] = "USD"
        self.assertEqual(provider(build_snapshot(self.raw, NOW), "deepseek").bal, "$38.66")

    def test_provider_without_any_ok_reading_keeps_last_known_windows(self):
        for dev in self.raw["devices"].values():
            for p in dev["limits"]["providers"]:
                if p["provider"] == "codex":
                    p["status"] = "unavailable"
        codex = provider(build_snapshot(self.raw, NOW), "codex")
        self.assertTrue(codex.ok)
        self.assertTrue(codex.stale)
        self.assertTrue(codex.items)   # 应用关了也保留最后一次读数

        # 连 windows 都没有的失败记录才退化成空占位
        for dev in self.raw["devices"].values():
            for p in dev["limits"]["providers"]:
                if p["provider"] == "codex":
                    p["windows"] = []
        codex = provider(build_snapshot(self.raw, NOW), "codex")
        self.assertFalse(codex.ok)
        self.assertEqual(codex.items, ())
        # notConfigured 的不显示
        for dev in self.raw["devices"].values():
            dev["limits"]["providers"] = [p for p in dev["limits"]["providers"] if p["provider"] != "deepseek"]
        self.assertNotIn("deepseek", [p.key for p in build_snapshot(self.raw, NOW).quota])

    def test_daily_is_summed_by_date_and_known_from_is_latest_first_date(self):
        d = self.snap.daily
        self.assertEqual(d["2026-10-22"], 300_000_000)   # a:0 + b:300M
        self.assertEqual(d["2026-10-23"], 500_000_000)
        self.assertEqual(d["2026-10-28"], 1_130_000_000)
        self.assertNotIn("2026-10-24", d)
        self.assertAlmostEqual(self.snap.daily_cost["2026-10-28"], 311.5)
        self.assertEqual(self.snap.daily_known_from, "2026-10-22")  # dev-b 从 10-22 才开始记录

    def test_observed_at_is_newest_device_update(self):
        self.assertEqual(self.snap.observed_at, datetime(2026, 10, 28, 9, 9, 30, tzinfo=timezone.utc))
        self.assertEqual(set(self.snap.device_updated_at), {"dev-a", "dev-b"})
        self.assertEqual(self.snap.device_updated_at["dev-b"].minute, 0)

    def test_tolerates_missing_and_garbage_fields(self):
        for raw in ({}, {"devices": None}, {"devices": {"x": 5}}, {"devices": {"x": {"periods": []}}}):
            snap = build_snapshot(raw, NOW)
            self.assertEqual((snap.total_tokens, snap.today_tokens, snap.models, snap.quota), (0, 0, (), ()))
            self.assertIsNone(snap.observed_at)
        weird = copy.deepcopy(self.raw)
        weird["devices"]["dev-a"]["periods"]["allTime"]["totalTokens"] = "n/a"
        weird["devices"]["dev-a"]["limits"]["providers"][0]["windows"][0]["usedPercent"] = None
        weird["devices"]["dev-a"]["updatedAt"] = "yesterday"
        snap = build_snapshot(weird, NOW)
        self.assertEqual(snap.total_tokens, 1_500_000_000)
        self.assertEqual(snap.observed_at.minute, 0)  # 只剩 dev-b 的 09:00

    def test_left_rounds_half_up_and_clamps(self):
        dev = self.raw["devices"]["dev-a"]
        cl = dev["limits"]["providers"][0]
        cl["windows"] = [{"kind": "session", "usedPercent": 41.5}, {"kind": "weekly", "usedPercent": 130}]
        dev["limits"]["providers"][0]["updatedAt"] = "2026-10-28T09:10:00.000Z"  # 比 dev-b 新
        self.assertEqual(items(provider(build_snapshot(self.raw, NOW), "claude")),
                         [("5h", 59), ("Week", 0)])


class ModelNameTests(unittest.TestCase):
    def test_build_snapshot_merges_same_model_after_canonicalisation(self):
        raw = {"devices": {
            "d1": {"periods": {
                "allTime": {"totalTokens": 1000, "models": {
                    "claude-opus-4-6-thinking-20260101": 400,
                    "claude-opus-4-6": 600,
                }},
                "today": {"totalTokens": 200, "models": {
                    "claude-opus-4-6-high": 50,
                    "claude-opus-4-6": 150,
                }},
            }},
            "d2": {"periods": {
                "allTime": {"totalTokens": 1000, "models": {
                    "gemini-4-hydrogen-tiered-high": 300,
                    "gemini-4-hydrogen": 200,
                }},
                "today": {"totalTokens": 100, "models": {
                    "gemini-4-hydrogen": 100,
                }},
            }},
        }}
        snap = build_snapshot(raw, NOW)
        self.assertEqual([(m.name, m.tokens, m.pct) for m in snap.models],
                         [("claude-opus-4-6", 1000, 50), ("gemini-4-hydrogen", 500, 25)])
        self.assertEqual([(m.name, m.tokens, m.pct) for m in snap.today_models],
                         [("claude-opus-4-6", 200, 67), ("gemini-4-hydrogen", 100, 33)])
        # 周期聚合在数据入口就合并，数据明细 / 画布 / 墨水屏共用同一份结果
        self.assertEqual(snap.periods["allTime"]["models"],
                         {"claude-opus-4-6": 1000, "gemini-4-hydrogen": 500})
        self.assertEqual(snap.periods["today"]["models"],
                         {"claude-opus-4-6": 200, "gemini-4-hydrogen": 100})

    def test_build_snapshot_merges_free_region_and_alias_in_periods(self):
        raw = {"devices": {"d1": {"periods": {
            "allTime": {
                "totalTokens": 100, "costUsd": 1.0,
                "models": {
                    "hy4-flash-free": 1, "hy4-flash": 2,
                    "hy4-free": 3, "hy4": 4,
                    "deepseek-flash": 5, "deepseek-v4.1-flash": 6,
                    "deepseek-v4.1-flash-sg": 7, "gpt-4o-mini": 8,
                },
                "modelCosts": {"hy4-flash-free": 0.1, "hy4-flash": 0.2, "deepseek-flash": 0.3},
                "modelCacheReads": {"hy4-free": 10, "hy4": 20},
                "modelThroughput": {
                    "hy4-flash-free": {"timedOutputTokens": 10, "timedDurationMs": 1000},
                    "hy4-flash": {"timedOutputTokens": 20, "timedDurationMs": 1000},
                },
                "clientModels": {"dsh": {"deepseek-flash": 5}, "zcode": {"deepseek-v4.1-flash": 6}},
            },
        }}}}
        snap = build_snapshot(raw, NOW)
        p = snap.periods["allTime"]
        self.assertEqual(p["models"], {"hy4-flash": 3, "hy4": 7, "deepseek-v4.1-flash": 18,
                                       "gpt-4o-mini": 8})
        self.assertEqual(set(p["model_costs"]), {"hy4-flash", "deepseek-v4.1-flash"})
        self.assertAlmostEqual(p["model_costs"]["hy4-flash"], 0.3)
        self.assertAlmostEqual(p["model_costs"]["deepseek-v4.1-flash"], 0.3)
        self.assertEqual(p["model_cache_reads"], {"hy4": 30})
        self.assertEqual(p["model_throughput"], {"hy4-flash": {"out": 30.0, "ms": 2000.0}})
        # 「模型 · 按客户端」保留各客户端上报的原始 ID，不做合并
        self.assertEqual(p["client_models"], {"dsh": {"deepseek-flash": 5},
                                              "zcode": {"deepseek-v4.1-flash": 6}})


class TmSourceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "hub-devices.json"
        self.src = tm_source.TmSource(self.path)

    def write(self, text, mtime):
        self.path.write_text(text, encoding="utf-8")
        os.utime(self.path, ns=(mtime, mtime))

    def test_missing_file_gives_none_without_raising(self):
        self.assertIsNone(self.src.snapshot(NOW))
        self.assertIn("FileNotFoundError", self.src.last_error)

    def test_reads_fixture_and_picks_up_changes(self):
        text = FIXTURE.read_text(encoding="utf-8")
        self.write(text, 1_000_000_000)
        self.assertEqual(self.src.snapshot(NOW).total_tokens, 6_500_000_000)
        raw = json.loads(text)
        raw["devices"]["dev-b"]["periods"]["allTime"]["totalTokens"] = 2_500_000_000
        self.write(json.dumps(raw), 2_000_000_000)
        self.assertEqual(self.src.snapshot(NOW).total_tokens, 7_500_000_000)

    def test_half_written_file_keeps_last_good_result(self):
        text = FIXTURE.read_text(encoding="utf-8")
        self.write(text, 1_000_000_000)
        self.assertIsNotNone(self.src.snapshot(NOW))
        self.write(text[: len(text) // 2], 2_000_000_000)  # 写到一半
        snap = self.src.snapshot(NOW)
        self.assertEqual(snap.total_tokens, 6_500_000_000)
        self.assertIn("JSONDecodeError", self.src.last_error)
        self.write(text, 3_000_000_000)  # 写完 -> 恢复
        self.assertIsNotNone(self.src.snapshot(NOW))
        self.assertIsNone(self.src.last_error)

    def test_bad_first_read_then_good(self):
        self.write("{ not json", 1)
        self.assertIsNone(self.src.snapshot(NOW))
        self.write(FIXTURE.read_text(encoding="utf-8"), 2)
        self.assertIsNotNone(self.src.snapshot(NOW))

    def test_unchanged_file_is_not_reparsed(self):
        self.write(FIXTURE.read_text(encoding="utf-8"), 1_000_000_000)
        self.src.snapshot(NOW)
        raw = self.src._raw
        self.src.snapshot(NOW)
        self.assertIs(self.src._raw, raw)

    def test_default_path_is_under_appdata(self):
        old = os.environ.get("APPDATA")
        os.environ["APPDATA"] = r"C:\Fake\Roaming"
        try:
            self.assertEqual(tm_source.TmSource().path.name, "hub-devices.json")
            self.assertEqual(tm_source.TmSource().path.parent.name, "Token Monitor")
            self.assertEqual(tm_source.TmSource("%APPDATA%/x.json").path.parts[-1], "x.json")
        finally:
            if old is None:
                del os.environ["APPDATA"]
            else:
                os.environ["APPDATA"] = old


# ---------------------------------------------------------------------------
# 7d / 30d periods (fixedRanges + history.daily fallback)
# ---------------------------------------------------------------------------
PERIOD_NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
PERIOD_REF = PERIOD_NOW.date()


def _d(back: int) -> str:
    return (PERIOD_REF - timedelta(days=back)).isoformat()


def _daily(back: int, tokens: int, *, cost: float | None = None, cache_read: int = 0,
           cache_write: int = 0, output: int = 0, unclassified: int = 0,
           model: str = "m", client: str = "c") -> dict:
    cost = tokens / 100.0 if cost is None else cost
    return {
        "date": _d(back), "tokens": tokens, "cost": cost,
        "cacheReadTokens": cache_read, "cacheWriteTokens": cache_write,
        "outputTokens": output, "unclassifiedTokens": unclassified,
        "perModel": {model: {"tokens": tokens, "cost": cost, "cacheReadTokens": cache_read,
                             "cacheWriteTokens": cache_write, "outputTokens": output,
                             "unclassifiedTokens": unclassified}},
        "perClient": {client: {"tokens": tokens, "cost": cost, "cacheReadTokens": cache_read,
                               "cacheWriteTokens": cache_write, "outputTokens": output}},
    }


def _fixed(tokens: int, *, cost: float | None = None, cache_read: int = 0, cache_write: int = 0,
           output: int = 0, unclassified: int = 0, model: str = "a", client: str = "c") -> dict:
    cost = tokens / 100.0 if cost is None else cost
    return {"totals": {
        "totalTokens": tokens, "costUsd": cost,
        "cacheReadTokens": cache_read, "cacheWriteTokens": cache_write,
        "outputTokens": output, "unclassifiedTokens": unclassified,
        "models": {model: tokens}, "modelCosts": {model: cost},
        "clients": {client: tokens}, "clientCosts": {client: cost},
        "clientModels": {client: {model: tokens}}, "clientModelCosts": {client: {model: cost}},
        "modelThroughput": {model: {"timedOutputTokens": output, "timedDurationMs": 1000}},
    }}


class PeriodWindowTests(unittest.TestCase):
    """7d / 30d 都是从「今天往前数」：7d 含今天共 7 天，30d 含今天共 30 天。"""

    def _raw(self, *, periods=None, daily=None, ranges=None, today_valid: bool = True) -> dict:
        dev: dict = {"periods": periods or {}, "history": {"daily": daily or []}}
        if today_valid:
            dev["periodWindows"] = {"today": {"endsAt": (PERIOD_NOW + timedelta(hours=2)).isoformat()}}
        raw: dict = {"devices": {"d1": dev}}
        if ranges is not None:
            raw["fixedRanges"] = {"d1": {"ranges": ranges}}
        return raw

    def test_fixed_ranges_are_preferred_and_30d_excludes_the_31st_day(self):
        ranges = {
            _d(30): _fixed(9999, model="old"),
            _d(29): _fixed(1000, cache_read=100, output=10),
            _d(7): _fixed(200, cache_read=20, output=2),
            _d(6): _fixed(300, cache_read=30, output=3),
            _d(1): _fixed(400, cache_read=40, output=4),
            _d(0): _fixed(500, cache_read=50, output=5),
        }
        periods = {"today": {
            "totalTokens": 500, "costUsd": 5.0, "cacheReadTokens": 50, "outputTokens": 5,
            "models": {"a": 500}, "modelCosts": {"a": 5.0}, "clients": {"c": 500},
            "clientCosts": {"c": 5.0}, "clientModels": {"c": {"a": 500}},
            "clientModelCosts": {"c": {"a": 5.0}},
            "modelThroughput": {"a": {"timedOutputTokens": 5, "timedDurationMs": 1000}},
        }}
        # history.daily 也有今天 / 昨天，但 fixedRanges 存在时不能重复计入
        daily = [_daily(0, 1), _daily(1, 2)]
        snap = build_snapshot(self._raw(periods=periods, daily=daily, ranges=ranges), PERIOD_NOW)

        p7, p30 = snap.periods["7d"], snap.periods["30d"]
        self.assertEqual((p7["tokens"], p30["tokens"]), (1200, 2400))        # 300 + 400 + 500 / + 200 + 1000
        self.assertEqual((p7["cost"], p30["cost"]), (12.0, 24.0))
        self.assertEqual((p7["cache_read"], p30["cache_read"]), (120, 240))  # daily 的 1 / 2 不能混进来
        self.assertEqual((p7["output"], p30["output"]), (12, 24))
        self.assertEqual(p7["models"], {"a": 1200})
        self.assertEqual(p7["clients"], {"c": 1200})
        self.assertEqual(p7["model_costs"], {"a": 12.0})
        self.assertEqual(p7["client_models"], {"c": {"a": 1200}})
        self.assertEqual(p7["model_throughput"], {"a": {"out": 12.0, "ms": 3000.0}})
        self.assertEqual(snap.periods["today"]["tokens"], 500)               # 今日不被 daily 覆盖

    def test_daily_fallback_sums_only_last_7_and_30_days(self):
        daily = [
            _daily(1, 200, cache_read=20, output=10),
            _daily(6, 400, cache_read=40, cache_write=4, output=20, unclassified=1),
            _daily(7, 800, cache_read=80, output=40),
            _daily(29, 1600, cache_read=160, output=80),
            _daily(30, 3200, cache_read=320, output=160),
        ]
        snap = build_snapshot(self._raw(daily=daily), PERIOD_NOW)
        p7, p30 = snap.periods["7d"], snap.periods["30d"]
        self.assertEqual((p7["tokens"], p30["tokens"]), (600, 3000))
        self.assertEqual((p7["cost"], p30["cost"]), (6.0, 30.0))
        self.assertEqual((p7["models"], p7["model_costs"]), ({"m": 600}, {"m": 6.0}))
        self.assertEqual((p7["clients"], p7["client_costs"]), ({"c": 600}, {"c": 6.0}))
        self.assertEqual(p7["model_outputs"], {"m": 30})                     # 每模型输出能带过来
        self.assertEqual(p7["model_throughput"], {})                        # 单日记录没有耗时

    def test_daily_fallback_keeps_row_level_cache_and_output_totals(self):
        """已知缺口：_daily_row_to_period 没把 daily 行顶层的 cache/output/unclassified 带进 period。"""
        daily = [
            _daily(1, 200, cache_read=20, cache_write=2, output=10),
            _daily(6, 400, cache_read=40, cache_write=4, output=20, unclassified=1),
        ]
        snap = build_snapshot(self._raw(daily=daily), PERIOD_NOW)
        p7 = snap.periods["7d"]
        self.assertEqual((p7["cache_read"], p7["cache_write"], p7["output"], p7["unclassified"]),
                         (60, 6, 30, 1))

    def test_today_period_fills_the_ref_date_when_no_daily_row_exists(self):
        periods = {"today": {
            "totalTokens": 500, "costUsd": 5.0, "cacheReadTokens": 50, "cacheWriteTokens": 5,
            "outputTokens": 7, "unclassifiedTokens": 2, "clients": {"c": 500},
            "clientCosts": {"c": 5.0}, "models": {"m": 500}, "modelCosts": {"m": 5.0},
            "modelOutputs": {"m": 7}, "clientModels": {"c": {"m": 500}},
            "modelThroughput": {"m": {"timedOutputTokens": 7, "timedDurationMs": 1000}},
        }}
        snap = build_snapshot(self._raw(periods=periods, daily=[_daily(1, 200)]), PERIOD_NOW)
        p7, p30 = snap.periods["7d"], snap.periods["30d"]
        self.assertEqual((p7["tokens"], p30["tokens"]), (700, 700))          # 今天只加一次
        self.assertEqual((p7["cache_read"], p7["output"], p7["unclassified"]), (50, 7, 2))
        self.assertEqual(p7["models"], {"m": 700})
        self.assertEqual(p7["clients"], {"c": 700})
        self.assertEqual(p7["model_throughput"], {"m": {"out": 7.0, "ms": 1000.0}})

    def test_date_boundaries_are_inclusive(self):
        daily = [_daily(6, 300), _daily(7, 700), _daily(29, 1100), _daily(30, 1300)]
        snap = build_snapshot(self._raw(daily=daily), PERIOD_NOW)
        self.assertEqual(snap.periods["7d"]["tokens"], 300)                  # 6 天前算，7 天前不算
        self.assertEqual(snap.periods["30d"]["tokens"], 300 + 700 + 1100)    # 29 天前算，30 天前不算

    def test_7d_today_slice_uses_fresh_today_period_not_older_daily_row(self):
        """已知缺口：daily 今天的数据有 perModel 时，7d 会用它而不是更新的 periods.today，
        结果可能「近 7 天」比「今日」还小（近 7 天理应包含今日）。"""
        periods = {"today": {"totalTokens": 500, "costUsd": 5.0, "models": {"m": 500},
                             "modelCosts": {"m": 5.0}}}
        snap = build_snapshot(self._raw(periods=periods, daily=[_daily(0, 100)]), PERIOD_NOW)
        self.assertGreaterEqual(snap.periods["7d"]["tokens"], snap.periods["today"]["tokens"])


if __name__ == "__main__":
    unittest.main()
