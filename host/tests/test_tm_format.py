"""tm_format 与 Token Monitor 显示一致性测试。

期望值来自 TM 源码（shared/compactTokens.js、compactMoney.js、currency.js、
limits/balanceDisplay.js、toolDetails.js、usageAttributionRows.js、
dashboard/dashboard.js）在 Node 下的实际输出。
"""
from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tm_format as f  # noqa: E402

NOW = datetime(2026, 3, 11, 10, 0, tzinfo=timezone.utc)


class CompactTokensTests(unittest.TestCase):
    def test_western_units(self):
        expected = {
            0: "0",
            1: "1",
            999: "999",
            1000: "1K",
            1500: "1.5K",
            999_499: "999.5K",
            999_500: "999.5K",
            999_999: "1M",
            1_000_000: "1M",
            1_234_567: "1.2M",
            1_234_567_890: "1.2B",
            7_130_000_000: "7.1B",
        }
        for value, text in expected.items():
            with self.subTest(value=value):
                self.assertEqual(f.format_compact_tokens(value), text)

    def test_localized_zh_units(self):
        expected = {
            9_999: "9999",
            10_000: "1万",
            12_345: "1.23万",
            999_999: "100万",
            1_000_000: "100万",
            123_456_789: "1.23亿",
        }
        for value, text in expected.items():
            with self.subTest(value=value):
                self.assertEqual(f.format_compact_tokens(value, "localized", "zh-Hans-CN"), text)

    def test_localized_requires_cjk_locale(self):
        self.assertEqual(f.format_compact_tokens(12_345, "localized", "en-US"), "12.3K")
        self.assertEqual(f.format_compact_tokens(12_345, "localized", "ja-JP"), "1.23万")

    def test_exact_tokens(self):
        self.assertEqual(f.format_exact_tokens(1_234_567), "1,234,567")
        self.assertEqual(f.format_exact_tokens(-5), "0")


class ToFixedTests(unittest.TestCase):
    """JS Number.prototype.toFixed 的 .5 / 浮点表示边界（期望值来自 Node）。"""

    def test_binary_representation_wins_over_decimal_tie(self):
        self.assertEqual(f._js_to_fixed(1.005, 2), "1.00")
        self.assertEqual(f._js_to_fixed(2.675, 2), "2.67")
        self.assertEqual(f._js_to_fixed(10.125, 2), "10.13")

    def test_exact_ties_round_away_from_zero(self):
        self.assertEqual(f._js_to_fixed(1.25, 1), "1.3")
        self.assertEqual(f._js_to_fixed(2.25, 1), "2.3")
        self.assertEqual(f._js_to_fixed(-1.25, 1), "-1.3")
        self.assertEqual(f._js_to_fixed(-0.125, 2), "-0.13")
        self.assertEqual(f._js_to_fixed(-0.0001, 2), "-0.00")
        self.assertEqual(f._js_to_fixed(-0.0, 2), "0.00")

    def test_public_formatters_follow_to_fixed(self):
        self.assertEqual(f.format_compact_tokens(1_250_000_000), "1.3B")
        self.assertEqual(f.format_compact_tokens(1_250_000), "1.3M")
        self.assertEqual(f.format_cost_compact(1_250_000), "$1.3M")
        self.assertEqual(f.format_cost(10.125), "$10.13")
        self.assertEqual(f.format_money(10.125), "$10.13")
        self.assertEqual(f.format_money(1.005), "$1.00")
        self.assertEqual(f.format_money(2.675), "$2.67")
        self.assertEqual(f.format_compact_value(1.25, fraction_digits=1), "1.3")
        self.assertEqual(f.format_compact_value(1.005, fraction_digits=2), "1.00")


class CostTests(unittest.TestCase):
    def test_usd_cost(self):
        expected = {
            0: "$0.0000",
            0.004: "$0.0040",
            0.125: "$0.1250",
            0.5: "$0.5000",
            9.999: "$9.9990",
            10: "$10.00",
            12.345: "$12.35",
            999.99: "$999.99",
            1000: "$1000.00",
            1234.5: "$1234.50",
            1_234_567: "$1234567.00",
        }
        for value, text in expected.items():
            with self.subTest(value=value):
                self.assertEqual(f.format_cost(value), text)

    def test_compact_usd_cost(self):
        self.assertEqual(f.format_cost_compact(0), "$0.0000")
        self.assertEqual(f.format_cost_compact(999.99), "$999.99")
        self.assertEqual(f.format_cost_compact(1000), "$1K")
        self.assertEqual(f.format_cost_compact(1234.5), "$1.2K")
        self.assertEqual(f.format_cost_compact(1_234_567), "$1.2M")

    def test_currency_conversion(self):
        # TM 内置汇率：CNY 6.8 / JPY 158（currency.js:9-24）
        self.assertEqual(f.format_cost(1.234, "CNY"), "¥8.39")
        self.assertEqual(f.format_cost_compact(2000, "CNY"), "¥13.6K")
        self.assertEqual(f.format_cost(1234.5, "JPY"), "JP¥195051")
        self.assertEqual(f.format_cost_compact(1234.5, "JPY"), "JP¥195.1K")

    def test_unpriced_cost_is_dash_not_zero(self):
        self.assertEqual(f.format_cost(0, unpriced_tokens=10), "—")
        self.assertEqual(f.format_cost_compact(0, unpriced_tokens=10), "—")
        self.assertEqual(f.format_cost(0.5, unpriced_tokens=10), "$0.5000")

    def test_money_for_balance(self):
        self.assertEqual(f.format_money(58.68, "CNY"), "¥58.68")
        self.assertEqual(f.format_money(58.68, "USD"), "$58.68")
        self.assertEqual(f.format_money(12, "HKD"), "HKD 12.00")
        self.assertEqual(f.format_money(None, "CNY"), "")


class ResetAndDurationTests(unittest.TestCase):
    def test_reset_short(self):
        self.assertEqual(f.format_reset_short("2026-03-11T12:00:00Z", NOW), "2h")
        self.assertEqual(f.format_reset_short("2026-03-11T11:05:00Z", NOW), "1h 5m")
        self.assertEqual(f.format_reset_short("2026-03-11T11:00:00Z", NOW), "1h")
        self.assertEqual(f.format_reset_short("2026-03-11T10:30:00Z", NOW), "30m")
        self.assertEqual(f.format_reset_short("2026-03-11T10:00:30Z", NOW), "1m")
        self.assertEqual(f.format_reset_short("2026-03-11T09:59:30Z", NOW), "<1m")
        self.assertEqual(f.format_reset_short("2026-03-11T09:59:00Z", NOW), "<1m")
        self.assertEqual(f.format_reset_short("2026-03-11T09:58:00Z", NOW), "")
        self.assertEqual(f.format_reset_short("2026-03-12T13:00:00Z", NOW), "1d 3h")
        self.assertEqual(f.format_reset_short("2026-03-12T10:00:00Z", NOW), "1d")
        self.assertEqual(f.format_reset_short(None, NOW), "")

    def test_duration_compact(self):
        self.assertEqual(f.format_duration_compact(0), "0m")
        self.assertEqual(f.format_duration_compact(30_000), "1m")
        self.assertEqual(f.format_duration_compact(3_599_000), "1h 0m")
        self.assertEqual(f.format_duration_compact(3_660_000), "1h 1m")

    def test_window_pace_and_elapsed(self):
        self.assertAlmostEqual(f.window_pace_remaining_percent(300, "2026-03-11T12:00:00Z", NOW), 40.0)
        self.assertAlmostEqual(f.window_elapsed_percent(300, "2026-03-11T12:00:00Z", NOW), 60.0)
        self.assertIsNone(f.window_pace_remaining_percent(None, "2026-03-11T12:00:00Z", NOW))
        self.assertIsNone(f.window_pace_remaining_percent(300, None, NOW))
        self.assertIsNone(f.window_pace_remaining_percent(300, "2026-03-11T09:00:00Z", NOW))
        self.assertIsNone(f.window_pace_remaining_percent(300, "2026-03-11T18:00:00Z", NOW))


class PercentAndLabelTests(unittest.TestCase):
    def test_share(self):
        self.assertEqual(f.format_share(0.004), "<1%")
        self.assertEqual(f.format_share(0.005), "<1%")
        self.assertEqual(f.format_share(0.01), "1%")
        self.assertEqual(f.format_share(0.5), "50%")
        self.assertEqual(f.format_share(1.2), "120%")

    def test_detail_percent_label(self):
        self.assertEqual(f.detail_percent_label(0.4), "<1%")
        self.assertEqual(f.detail_percent_label(0.5), "<1%")
        self.assertEqual(f.detail_percent_label(1), "1%")
        self.assertEqual(f.detail_percent_label(99.6), "100%")
        self.assertEqual(f.detail_percent_label(120), "100%")

    def test_token_input_percentages(self):
        hit, miss = f.token_input_percentages(300, 150)
        self.assertAlmostEqual(hit, 2 / 3 * 100)
        self.assertAlmostEqual(miss, 1 / 3 * 100)
        self.assertEqual(f.token_input_percentages(0, 0), (0.0, 0.0))

    def test_usage_cost_label(self):
        self.assertEqual(f.format_usage_cost(0.5, 0), "$0.5000")
        self.assertEqual(f.format_usage_cost(0.5, 100), "$0.5000 + 100 unclassified")
        self.assertEqual(f.format_usage_cost(0, 100), "— (100 unclassified)")
        self.assertEqual(f.format_usage_cost_compact(1, 100), "$1.0000 + ?")
        self.assertEqual(f.format_usage_cost_compact(0, 100), "—")

    def test_detail_pct1_uses_js_tofixed(self):
        import detail_layout
        self.assertEqual(detail_layout.pct1(0.1225), "12.3%")
        self.assertEqual(detail_layout.pct1(0.1224), "12.2%")

    def test_short_date(self):
        self.assertEqual(f.short_date("2026-03-09"), "3/9")
        self.assertEqual(f.short_date("bad"), "bad")

    def test_tm_source_named_aliases(self):
        self.assertEqual(f.compact_tokens(1500), "1.5K")
        self.assertEqual(f.compact_money(1000), "$1K")
        self.assertEqual(f.compact_value(1500), "1.5K")


if __name__ == "__main__":
    unittest.main()
