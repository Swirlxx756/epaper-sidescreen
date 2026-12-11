"""数据明细数据层测试（tests/fixtures/hub-devices.detail.json 为脱敏合成数据）。

覆盖：7 个周期、三细分口径、多设备合并、模型别名合并、缓存/固定区间优先级、
会话/项目/设备/额度/趋势、状态区分（zero vs unsupported）、解析缓存。
"""
from __future__ import annotations

import dataclasses
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import detail_data as dd  # noqa: E402
from detail_data import build_detail  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hub-devices.detail.json"
NOW = datetime(2026, 3, 11, 10, 0, tzinfo=timezone.utc)

PERIOD_TOTALS = {
    "today": (800, 0.8),
    "yesterday": (320, 0.32),
    "week": (1270, 1.27),
    "7d": (1300, 1.3),
    "30d": (1425, 1.425),
    "month": (5500, 5.5),
    "all": (12000, 12.0),
}

PERIOD_WINDOWS = {
    "today": ("2026-03-11", "2026-03-11"),
    "yesterday": ("2026-03-10", "2026-03-10"),
    "week": ("2026-03-09", "2026-03-11"),
    "7d": ("2026-03-05", "2026-03-11"),
    "30d": ("2026-02-10", "2026-03-11"),
    "month": ("2026-03-01", "2026-03-11"),
    "all": ("2026-02-10", "2026-03-11"),
}


def load_raw() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def rows(section) -> dict:
    return {row.name: row for row in section.rows}


class FixtureSanitizationTests(unittest.TestCase):
    def test_fixture_has_no_account_secrets(self):
        text = FIXTURE.read_text(encoding="utf-8")
        self.assertNotIn("accountKey", text)
        self.assertNotIn("accountEmail", text)
        self.assertNotIn("@", text)


class PeriodTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_all_seven_periods_sum(self):
        for period, (tokens, cost) in PERIOD_TOTALS.items():
            with self.subTest(period=period):
                data = build_detail(self.raw, period, NOW)
                self.assertEqual(data.period, period)
                self.assertEqual(data.models.total_tokens, tokens)
                self.assertAlmostEqual(data.models.total_cost, cost, places=6)
                self.assertEqual(data.period_info.days, len(dd._date_range(*PERIOD_WINDOWS[period])))

    def test_period_windows_and_sources(self):
        for period, window in PERIOD_WINDOWS.items():
            with self.subTest(period=period):
                data = build_detail(self.raw, period, NOW)
                self.assertEqual((data.period_info.start, data.period_info.end), window)
                self.assertEqual(data.period_info.label, dd.PERIOD_LABELS[period])
        self.assertTrue(build_detail(self.raw, "today", NOW).period_info.native)
        self.assertTrue(build_detail(self.raw, "month", NOW).period_info.native)
        self.assertTrue(build_detail(self.raw, "all", NOW).period_info.native)
        self.assertFalse(build_detail(self.raw, "7d", NOW).period_info.native)

    def test_week_starts_on_monday(self):
        data = build_detail(self.raw, "week", NOW)
        self.assertEqual(data.period_info.start, "2026-03-09")  # 周一
        self.assertEqual(dd._range_for("week", "2026-03-15"), ("2026-03-09", "2026-03-15"))  # 周日仍属本周

    def test_yesterday_uses_fixed_range_totals_before_history_row(self):
        data = build_detail(self.raw, "yesterday", NOW)
        claude = rows(data.models)["claude-sonnet-4-5"]
        self.assertEqual(claude.tokens, 220)      # fixedRanges 220 > history.daily 200
        self.assertEqual(data.models.total_tokens, 320)

    def test_live_today_overrides_stale_history_row(self):
        data = build_detail(self.raw, "week", NOW)
        # 3/11 history 行只有 300/250，periods.today 是 500/300
        self.assertEqual(data.models.total_tokens, 1270)
        self.assertEqual(rows(data.models)["claude-sonnet-4-5"].tokens, 820)  # 100 + 220 + 500
        self.assertEqual(rows(data.models)["deepseek-v4.1-flash"].tokens, 450)  # 50 + 100 + 300

    def test_all_time_uses_native_period_not_history(self):
        data = build_detail(self.raw, "all", NOW)
        self.assertTrue(data.period_info.native)
        self.assertEqual(data.models.total_tokens, 12000)  # 9000 + 3000
        self.assertEqual([row.name for row in data.models.rows],
                         ["claude-sonnet-4-5", "deepseek-v4.1-flash"])

    def test_tm_source_detail_entry(self):
        import tempfile
        import tm_source
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "hub-devices.json"
            path.write_text(json.dumps(self.raw), encoding="utf-8")
            source = tm_source.TmSource(path)
            data = source.detail("week", NOW)
            self.assertIsNotNone(data)
            self.assertEqual(data.models.total_tokens, 1270)
            self.assertIs(source.raw, source.raw)
            self.assertEqual(source.raw["devices"]["alpha"]["deviceId"], "alpha")

    def test_unknown_period_rejected(self):
        with self.assertRaises(ValueError):
            build_detail(self.raw, "quarter", NOW)
        self.assertEqual(build_detail(self.raw, "allTime", NOW).period, "all")

    def test_totals_match_tm_source_multi_device_merge(self):
        """多设备合并与现有 tm_source.build_snapshot 完全同口径。"""
        import tm_source
        snap = tm_source.build_snapshot(self.raw, NOW)
        for period, key in (("today", "today"), ("7d", "7d"), ("30d", "30d"),
                            ("month", "month"), ("all", "allTime")):
            with self.subTest(period=period):
                data = build_detail(self.raw, period, NOW)
                self.assertEqual(data.models.total_tokens, snap.periods[key]["tokens"])
                self.assertAlmostEqual(data.models.total_cost, snap.periods[key]["cost"], places=6)
                merged = {row.name: row.tokens for row in data.models.rows}
                self.assertEqual(merged, snap.periods[key]["models"])


class ComponentTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_today_section_and_row_anatomy(self):
        data = build_detail(self.raw, "today", NOW)
        part = data.models.parts
        self.assertEqual((part.total, part.cache_read, part.cache_write, part.output, part.unclassified),
                         (800, 480, 80, 80, 0))
        self.assertEqual(part.cache_miss, 160)          # 800 - 480 - 80 - 80 - 0
        self.assertEqual(part.input_cache_hit, 480)
        self.assertEqual(part.input_cache_miss, 240)    # cacheWrite 80 并入展开卡未命中
        self.assertAlmostEqual(part.cache_hit_rate, 2 / 3)

        row = rows(data.models)["claude-sonnet-4-5"]
        self.assertEqual((row.parts.cache_read, row.parts.cache_write, row.parts.output, row.parts.unclassified),
                         (300, 50, 50, 0))
        self.assertEqual(row.parts.cache_miss, 100)
        self.assertEqual(row.parts.input_cache_hit, 300)
        self.assertEqual(row.parts.input_cache_miss, 150)   # 300 + 50 写入 + 100 未命中
        self.assertAlmostEqual(row.parts.input_hit_pct, 2 / 3 * 100)
        self.assertAlmostEqual(row.parts.input_miss_pct, 1 / 3 * 100)

    def test_cache_write_is_folded_only_in_accordion_triple(self):
        data = build_detail(self.raw, "today", NOW)
        row = {tool.key: tool for tool in data.tools.rows}["claude"]
        self.assertEqual(row.parts.cache_miss, 100)
        self.assertEqual(row.parts.input_cache_miss, 150)
        self.assertEqual(row.parts.cache_write, 50)

    def test_history_without_components_is_all_unclassified(self):
        data = build_detail(self.raw, "30d", NOW)
        legacy = rows(data.models)["legacy-model"]
        self.assertEqual(legacy.tokens, 40)
        self.assertEqual((legacy.parts.cache_read, legacy.parts.cache_write, legacy.parts.output),
                         (0, 0, 0))
        self.assertEqual(legacy.parts.unclassified, 40)
        self.assertEqual(legacy.parts.cache_miss, 0)
        self.assertEqual(legacy.parts.input_cache_miss, 0)
        self.assertIsNone(legacy.parts.cache_hit_rate)

    def test_30d_section_components_reconcile(self):
        data = build_detail(self.raw, "30d", NOW)
        part = data.models.parts
        self.assertEqual((part.total, part.cache_read, part.cache_write, part.output, part.unclassified),
                         (1425, 831, 138, 139, 40))
        self.assertEqual(part.cache_miss, 277)                 # 1425 - 831 - 138 - 139 - 40
        self.assertEqual(part.input_cache_miss, 415)           # 138 写入并入
        self.assertEqual(part.total, part.cache_read + part.cache_write + part.cache_miss
                         + part.output + part.unclassified)


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_model_alias_merge_date_and_thinking_and_fixed_alias(self):
        data = build_detail(self.raw, "7d", NOW)
        names = [row.name for row in data.models.rows]
        self.assertEqual(names, ["claude-sonnet-4-5", "deepseek-v4.1-flash"])
        self.assertNotIn("claude-sonnet-4-5-20250929", names)
        self.assertNotIn("deepseek-flash", names)
        month = build_detail(self.raw, "month", NOW)
        self.assertEqual(rows(month.models)["deepseek-v4.1-flash"].tokens, 2500)  # 1000 + 1500

    def test_model_rows_sorted_with_shares_and_relative_width(self):
        data = build_detail(self.raw, "today", NOW)
        first, second = data.models.rows
        self.assertEqual((first.name, first.tokens, second.name, second.tokens),
                         ("claude-sonnet-4-5", 500, "deepseek-v4.1-flash", 300))
        self.assertAlmostEqual(first.share, 500 / 800)
        self.assertAlmostEqual(second.share, 300 / 800)
        self.assertEqual((first.rel_width, second.rel_width), (1.0, 0.6))
        self.assertEqual(data.models.max_tokens, 500)

    def test_tool_rows_and_model_subrows(self):
        data = build_detail(self.raw, "today", NOW)
        claude, codex = data.tools.rows
        self.assertEqual((claude.key, claude.name, claude.tokens), ("claude", "Claude Code", 500))
        self.assertEqual((codex.key, codex.name, codex.tokens), ("codex", "Codex", 300))
        self.assertEqual(len(claude.models), 1)
        self.assertEqual(claude.models[0].name, "claude-sonnet-4-5")
        self.assertAlmostEqual(claude.models[0].share, 1.0)
        self.assertEqual(claude.parts.input_cache_miss, 150)

    def test_history_fallback_keeps_single_model_tool_subrow(self):
        """没有 periods / fixedRanges 时按历史日行回退：单模型要能确定工具→模型归属。"""
        raw = load_raw()
        for dev in raw["devices"].values():
            dev["periods"].pop("today", None)
        data = build_detail(raw, "today", NOW)
        claude, codex = data.tools.rows
        self.assertEqual((claude.key, claude.tokens), ("claude", 300))
        self.assertEqual([(m.name, m.tokens) for m in claude.models], [("claude-sonnet-4-5", 300)])
        self.assertEqual((codex.key, codex.tokens), ("codex", 250))
        self.assertEqual([(m.name, m.tokens) for m in codex.models], [("deepseek-v4.1-flash", 250)])
        self.assertAlmostEqual(claude.models[0].cost, 0.3)

    def test_unattributed_tokens_are_reported_not_faked(self):
        raw = load_raw()
        raw["devices"]["alpha"]["periods"]["today"]["totalTokens"] = 600
        data = build_detail(raw, "today", NOW)
        self.assertEqual(data.models.unattributed_tokens, 100)
        self.assertEqual(data.models.unattributed_cost, 0.0)
        self.assertFalse(data.models.complete)
        self.assertEqual(data.models.reason, "model-remainder")
        with self.assertRaises(KeyError):
            rows(data.models)["__unattributed"]


class ProjectAndSessionTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_week_projects_complete_and_ordered(self):
        data = build_detail(self.raw, "week", NOW)
        alpha, beta = data.projects.rows
        self.assertEqual((alpha.name, alpha.tokens), ("Alpha", 820))
        self.assertEqual((beta.name, beta.tokens), ("Beta", 450))
        self.assertTrue(data.projects.complete)
        self.assertEqual(data.projects.unattributed_tokens, 0)
        self.assertEqual(alpha.clients[0][:3], ("claude", "Claude Code", 820))
        self.assertAlmostEqual(alpha.clients[0][3], 1.0)

    def test_7d_projects_have_unattributed_days(self):
        data = build_detail(self.raw, "7d", NOW)
        self.assertFalse(data.projects.complete)     # 3/5、3/6 没有 project page
        self.assertEqual(data.projects.reason, "project-detail-partial")
        self.assertEqual(data.projects.unattributed_tokens, 30)
        self.assertEqual(sum(row.tokens for row in data.projects.rows), 1270)
        # TM 的项目占比分母是“已归因项目 tokens”之和，不是周期总量。
        self.assertAlmostEqual(data.projects.rows[0].share, 820 / 1270)
        self.assertAlmostEqual(data.projects.rows[1].share, 450 / 1270)

    def test_30d_projects_report_remainder(self):
        data = build_detail(self.raw, "30d", NOW)
        self.assertEqual(sum(row.tokens for row in data.projects.rows), 1270)
        self.assertEqual(data.projects.unattributed_tokens, 155)
        self.assertEqual(data.projects.unattributed_cost, round(1.425 - 1.27, 6))

    def test_month_projects_merge_by_label(self):
        data = build_detail(self.raw, "month", NOW)
        merged = rows(data.projects)
        self.assertEqual(merged["Alpha"].tokens, 3000)
        self.assertEqual(merged["Beta"].tokens, 2500)   # alpha 1000 + beta 1500

    def test_week_sessions_cover_all_six_rows(self):
        data = build_detail(self.raw, "week", NOW)
        self.assertEqual(data.sessions.status, dd.STATUS_READY)
        self.assertTrue(data.sessions.complete)
        self.assertEqual(data.sessions.session_count, 6)
        self.assertEqual(data.sessions.total_tokens, 1270)
        self.assertEqual([row.name for row in data.sessions.rows],
                         ["Live Alpha", "Live Beta", "Day Two", "Beta Day Two", "Day One", "Beta Day One"])
        self.assertEqual(data.sessions.rows[0].client_label, "Claude Code")
        self.assertEqual(data.sessions.rows[0].model_label, "claude-sonnet-4-5")

    def test_same_session_key_across_devices_merges_like_tm(self):
        """跨设备同名 session 按 TM mergeSession 相加，而不是取 tokens 最大的那条。"""
        raw = load_raw()
        older = {
            "client": "claude", "sessionId": "s1", "totalTokens": 100, "costUsd": 0.1,
            "messageCount": 2, "startedAt": "2026-03-11T08:00:00.000Z",
            "lastUsedAt": "2026-03-11T09:50:00.000Z", "projectLabel": "P1", "title": "Newer",
            "models": {"claude-opus-5-5": 100}, "latestModel": "claude-opus-5-5",
        }
        bigger = {
            "client": "claude", "sessionId": "s1", "totalTokens": 300, "costUsd": 0.3,
            "messageCount": 3, "startedAt": "2026-03-11T08:30:00.000Z",
            "lastUsedAt": "2026-03-11T09:30:00.000Z", "projectLabel": "P2", "title": "Older",
            "models": {"claude-sonnet-5": 300}, "latestModel": "claude-sonnet-5",
        }
        raw["devices"]["alpha"]["periods"]["today"]["sessions"] = {"claude:s1": older}
        raw["devices"]["alpha"]["periods"]["today"]["totalTokens"] = 100
        raw["devices"]["beta"]["periods"]["today"]["sessions"] = {"claude:s1": bigger}
        raw["devices"]["beta"]["periods"]["today"]["totalTokens"] = 300
        data = build_detail(raw, "today", NOW)
        self.assertEqual(data.sessions.session_count, 1)
        row = data.sessions.rows[0]
        self.assertEqual((row.key, row.tokens, row.cost, row.messages), ("claude:s1", 400, 0.4, 5))
        self.assertEqual(row.name, "Newer")                  # 最近使用的那条决定标题
        self.assertEqual(row.project, "P1")
        self.assertEqual(row.model, "claude-opus-5-5")
        self.assertEqual(row.models, (("claude-sonnet-5", 300), ("claude-opus-5-5", 100)))
        self.assertEqual(row.started_at.isoformat(), "2026-03-11T08:00:00+00:00")
        self.assertEqual(row.last_used_at.isoformat(), "2026-03-11T09:50:00+00:00")
        self.assertEqual(data.sessions.total_tokens, 400)
        self.assertTrue(data.sessions.complete)

    def test_7d_sessions_partial_when_days_lack_pages(self):
        data = build_detail(self.raw, "7d", NOW)
        self.assertEqual(data.sessions.status, dd.STATUS_READY)
        self.assertFalse(data.sessions.complete)
        self.assertEqual(data.sessions.reason, "session-detail-partial")
        self.assertEqual(data.sessions.session_count, 6)

    def test_all_time_sessions_are_unsupported_not_zero(self):
        data = build_detail(self.raw, "all", NOW)
        self.assertEqual(data.sessions.status, dd.STATUS_UNSUPPORTED)
        self.assertEqual(data.sessions.reason, "all-time-sessions-unavailable")
        self.assertEqual(data.sessions.rows, ())
        self.assertEqual(data.sessions.total_tokens, 12000)
        self.assertIn("all-time-sessions-unavailable", data.notes)

    def test_zero_period_is_zero_not_unsupported(self):
        raw = load_raw()
        raw["devices"]["alpha"]["periods"]["today"].update({
            "totalTokens": 0, "costUsd": 0, "cacheReadTokens": 0, "cacheWriteTokens": 0,
            "outputTokens": 0, "unclassifiedTokens": 0, "models": {}, "modelCosts": {},
            "clients": {}, "clientCosts": {}, "clientModels": {}, "clientModelCosts": {},
            "projects": {}, "sessions": {},
        })
        raw["devices"]["beta"]["periods"]["today"].update({
            "totalTokens": 0, "costUsd": 0, "cacheReadTokens": 0, "cacheWriteTokens": 0,
            "outputTokens": 0, "unclassifiedTokens": 0, "models": {}, "modelCosts": {},
            "clients": {}, "clientCosts": {}, "clientModels": {}, "clientModelCosts": {},
            "projects": {}, "sessions": {},
        })
        # 去掉当天的历史行，否则“今天”的逐日回退仍会看到旧值。
        for dev in raw["devices"].values():
            dev["history"]["daily"] = [row for row in dev["history"]["daily"] if row["date"] != "2026-03-11"]
        data = build_detail(raw, "today", NOW)
        self.assertEqual(data.models.status, dd.STATUS_ZERO)
        self.assertEqual(data.models.rows, ())
        self.assertEqual(data.sessions.status, dd.STATUS_ZERO)
        self.assertEqual(data.projects.status, dd.STATUS_ZERO)
        self.assertEqual(data.trend.status, dd.STATUS_ZERO)
        self.assertEqual(data.devices.status, dd.STATUS_ZERO)


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_device_rows_period_usage_and_share(self):
        data = build_detail(self.raw, "today", NOW)
        alpha, beta = data.devices.rows
        self.assertEqual((alpha.id, alpha.name, alpha.kind), ("alpha", "alpha", "laptop"))
        self.assertEqual(alpha.platform_label, "Windows 11 Pro 24H2")
        self.assertEqual((alpha.tokens, beta.tokens), (500, 300))
        self.assertAlmostEqual(alpha.share, 0.625)
        self.assertAlmostEqual(beta.share, 0.375)
        self.assertEqual(alpha.session_count, 1)
        self.assertTrue(alpha.online)
        self.assertEqual(alpha.top_tools[0].key, "claude")
        self.assertAlmostEqual(alpha.top_tools[0].share, 1.0)

    def test_30d_history_gap_marks_device_partial_and_hides_shares(self):
        data = build_detail(self.raw, "30d", NOW)
        by_id = {row.id: row for row in data.devices.rows}
        self.assertEqual(by_id["beta"].status, "partial")
        self.assertIsNone(by_id["beta"].share)   # TM 的 hasShares 只在完整时给百分比
        self.assertFalse(data.devices.shares_valid)
        self.assertFalse(data.devices.complete)
        self.assertIn("history-starts-after-range:beta", data.notes)

    def test_expired_today_is_excluded_and_shown_as_unknown(self):
        raw = load_raw()
        raw["devices"]["beta"]["periodWindows"]["today"] = {
            "key": "2026-03-10", "endsAt": "2026-03-10T16:00:00.000Z",
        }
        data = build_detail(raw, "today", NOW)
        self.assertEqual(data.models.total_tokens, 500)
        beta = {row.id: row for row in data.devices.rows}["beta"]
        self.assertEqual(beta.status, "expired")
        self.assertIsNone(beta.tokens)
        self.assertIsNone(beta.share)
        self.assertFalse(data.devices.shares_valid)
        self.assertEqual(data.period_info.accounting, "partial")

    def test_all_devices_expired_is_unavailable_not_zero(self):
        raw = load_raw()
        for dev in raw["devices"].values():
            dev["periodWindows"]["today"] = {"key": "2026-03-10", "endsAt": "2026-03-10T16:00:00.000Z"}
        data = build_detail(raw, "today", NOW)
        self.assertEqual(data.models.status, dd.STATUS_UNAVAILABLE)
        self.assertEqual(data.devices.status, dd.STATUS_UNAVAILABLE)
        self.assertEqual(data.accounting.status, dd.STATUS_UNAVAILABLE)
        self.assertIn("today-window-expired:alpha", data.notes)

    def test_unknown_device_kind_normalizes_to_computer(self):
        raw = load_raw()
        raw["devices"]["beta"]["deviceKind"] = "toaster"
        data = build_detail(raw, "today", NOW)
        beta = {row.id: row for row in data.devices.rows}["beta"]
        self.assertEqual(beta.kind, "computer")

    def test_device_day_uses_period_window_timezone(self):
        raw = load_raw()
        # 上海时间已是 3/12 01:00，今天窗口过期；周区间应到 3/12。
        now = datetime(2026, 3, 11, 17, 0, tzinfo=timezone.utc)
        data = build_detail(raw, "week", now)
        self.assertEqual(data.period_info.end, "2026-03-12")


class QuotaTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()
        self.data = build_detail(self.raw, "today", NOW)
        self.accounts = {account.provider_id: account for account in self.data.quota.accounts}

    def test_account_order_is_least_remaining_first(self):
        self.assertEqual([account.provider_id for account in self.data.quota.accounts],
                         ["antigravity", "opencode", "claude", "codex", "deepseek"])
        self.assertEqual(self.data.quota.status, dd.STATUS_READY)

    def test_claude_picks_newest_ok_reading_across_devices(self):
        claude = self.accounts["claude"]
        self.assertEqual((claude.plan, len(claude.windows)), ("Pro", 2))
        self.assertEqual([window.remaining_percent for window in claude.windows], [90.0, 60.0])
        self.assertEqual([window.display_label for window in claude.windows], ["Session", "Weekly"])
        session, weekly = claude.windows
        self.assertEqual((session.window_minutes, weekly.window_minutes), (300.0, 10080.0))
        self.assertAlmostEqual(session.pace_remaining_percent, 40.0)
        self.assertAlmostEqual(session.elapsed_percent, 60.0)
        self.assertAlmostEqual(weekly.pace_remaining_percent, 4 / 7 * 100)
        self.assertEqual(session.resets_at, datetime(2026, 3, 11, 12, 0, tzinfo=timezone.utc))

    def test_codex_reset_credits_and_monthly_window(self):
        codex = self.accounts["codex"]
        self.assertEqual(codex.reset_credits_count, 2)
        self.assertEqual(codex.reset_credits_next_expiry,
                         datetime(2026, 3, 12, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(len(codex.reset_credits_expirations), 2)
        window = codex.windows[0]
        self.assertEqual((window.display_label, window.kind, window.remaining_percent),
                         ("Monthly", "billing", 95.0))
        self.assertEqual(window.window_minutes, 43200.0)
        self.assertIsNotNone(window.pace_remaining_percent)

    def test_antigravity_keeps_label_order_and_capitalizes_weekly(self):
        windows = self.accounts["antigravity"].windows
        self.assertEqual([window.display_label for window in windows],
                         ["Gemini 5-hour", "Gemini Weekly", "Claude/GPT 5-hour", "Claude/GPT Weekly"])
        self.assertEqual(windows[0].label, "Gemini 5-hour")
        self.assertTrue(windows[2].exhausted)
        self.assertEqual(windows[2].remaining_percent, 0.0)
        self.assertTrue(windows[1].low)

    def test_opencode_billing_window_has_minutes_and_pace(self):
        windows = self.accounts["opencode"].windows
        self.assertEqual([window.kind for window in windows], ["session", "weekly", "billing"])
        billing = windows[2]
        self.assertEqual(billing.window_minutes, 43200.0)
        self.assertAlmostEqual(billing.remaining_percent, 43.0)
        self.assertIsNotNone(billing.elapsed_percent)

    def test_deepseek_credits_window(self):
        window = self.accounts["deepseek"].windows[0]
        self.assertTrue(window.is_credits)
        self.assertEqual(window.credits_text, "¥58.68")
        self.assertEqual(window.remaining, 58.68)
        self.assertEqual(window.remaining_percent, 100.0)
        self.assertIsNone(window.pace_remaining_percent)
        self.assertEqual(self.accounts["deepseek"].balance.today_spend, 1.23)

    def test_unavailable_with_last_reading_is_stale_not_hidden(self):
        raw = load_raw()
        alpha = raw["devices"]["alpha"]["limits"]["providers"]
        opencode = next(p for p in alpha if p["provider"] == "opencode")
        opencode["status"] = "unavailable"
        # beta 有更新的失败记录（没有 windows），不能遮住 alpha 的最后可读读数。
        beta = raw["devices"]["beta"]["limits"]["providers"]
        beta_opencode = next(p for p in beta if p["provider"] == "opencode")
        beta_opencode["updatedAt"] = "2026-03-11T09:59:59.000Z"
        data = build_detail(raw, "today", NOW)
        account = {a.provider_id: a for a in data.quota.accounts}["opencode"]
        self.assertTrue(account.ok)
        self.assertTrue(account.stale)
        self.assertEqual(len(account.windows), 3)

    def test_not_configured_provider_without_windows_is_skipped(self):
        self.assertNotIn("workbuddy", self.accounts)
        # unavailable 但没有任何可显示读数，也不会出现
        self.assertNotIn("zai", self.accounts)


class TrendTests(unittest.TestCase):
    def setUp(self):
        self.raw = load_raw()

    def test_week_points_ledger_and_delta(self):
        data = build_detail(self.raw, "week", NOW)
        self.assertEqual([point.date for point in data.trend.points],
                         ["2026-03-09", "2026-03-10", "2026-03-11"])
        self.assertEqual([point.tokens for point in data.trend.points], [150, 320, 800])
        self.assertEqual([row.date for row in data.trend.ledger],
                         ["2026-03-11", "2026-03-10", "2026-03-09"])
        self.assertAlmostEqual(data.trend.ledger[0].delta_percent, 150.0)
        self.assertAlmostEqual(data.trend.ledger[1].delta_percent, (320 - 150) / 150 * 100)
        self.assertIsNone(data.trend.ledger[2].delta_percent)

    def test_7d_pads_zero_days_but_ledger_keeps_recorded_days(self):
        data = build_detail(self.raw, "7d", NOW)
        self.assertEqual(len(data.trend.points), 7)
        self.assertEqual(len(data.trend.ledger), 5)
        self.assertEqual([point.tokens for point in data.trend.points[:2]], [10, 20])
        self.assertFalse(data.trend.points[2].has_record)
        self.assertTrue(data.trend.points[2].known)

    def test_trend_series_are_per_day_and_use_labels(self):
        data = build_detail(self.raw, "week", NOW)
        last = data.trend.points[-1]
        self.assertEqual([(value.id, value.label, value.tokens) for value in last.clients],
                         [("claude", "Claude Code", 500), ("codex", "Codex", 300)])
        self.assertEqual(last.top_client_id, "claude")
        self.assertEqual(last.top_client_label, "Claude Code")
        self.assertEqual(last.active_ms, 5000 + 2500)

    def test_all_time_trend_is_partial_against_all_time_totals(self):
        data = build_detail(self.raw, "all", NOW)
        self.assertEqual(data.trend.status, dd.STATUS_READY)
        self.assertFalse(data.trend.complete)
        self.assertEqual(data.trend.total_tokens, 1425)   # 历史逐日只覆盖能落日的部分
        self.assertEqual(data.trend.total_tokens < data.models.total_tokens, True)

    def test_trend_known_range(self):
        data = build_detail(self.raw, "30d", NOW)
        self.assertEqual(data.trend.known_from, "2026-02-10")
        self.assertEqual(data.trend.known_through, "2026-03-11")
        self.assertTrue(all(point.known for point in data.trend.points))
        self.assertFalse(data.trend.complete)             # beta 的逐日历史从 2/15 才开始


class CacheTests(unittest.TestCase):
    def setUp(self):
        dd.clear_cache()
        self.raw = load_raw()

    def tearDown(self):
        dd.clear_cache()

    def test_same_raw_object_parses_once_across_periods(self):
        with mock.patch.object(dd, "_parse_hub", wraps=dd._parse_hub) as wrapped:
            build_detail(self.raw, "today", NOW)
            build_detail(self.raw, "7d", NOW)
            build_detail(self.raw, "all", NOW)
        self.assertEqual(wrapped.call_count, 1)

    def test_new_raw_object_reparses(self):
        with mock.patch.object(dd, "_parse_hub", wraps=dd._parse_hub) as wrapped:
            build_detail(self.raw, "today", NOW)
            build_detail(load_raw(), "today", NOW)
        self.assertEqual(wrapped.call_count, 2)

    def test_clear_cache_forces_reparse(self):
        with mock.patch.object(dd, "_parse_hub", wraps=dd._parse_hub) as wrapped:
            build_detail(self.raw, "today", NOW)
            dd.clear_cache()
            build_detail(self.raw, "today", NOW)
        self.assertEqual(wrapped.call_count, 2)


class ImmutabilityTests(unittest.TestCase):
    def test_dataclasses_are_frozen(self):
        data = build_detail(load_raw(), "today", NOW)
        with self.assertRaises(dataclasses.FrozenInstanceError):
            data.period = "7d"  # type: ignore[misc]
        with self.assertRaises(dataclasses.FrozenInstanceError):
            data.models.rows[0].tokens = 1  # type: ignore[misc]
        self.assertIsInstance(data.models.rows, tuple)
        self.assertIsInstance(data.tools.rows, tuple)

    def test_missing_devices_is_unavailable_not_crash(self):
        data = build_detail({"version": 1, "devices": {}}, "today", NOW)
        self.assertEqual(data.models.status, dd.STATUS_UNAVAILABLE)
        self.assertEqual(data.quota.status, dd.STATUS_UNSUPPORTED)
        self.assertEqual(data.sessions.status, dd.STATUS_UNAVAILABLE)
        self.assertEqual(data.accounting.devices_total, 0)


if __name__ == "__main__":
    unittest.main()
