"""model_alias：模型名合并（唯一规则表）测试。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import model_alias as ma  # noqa: E402


class FreeSuffixTests(unittest.TestCase):
    def test_free_merges_into_paid_name(self):
        for raw, want in (("hy4-flash-free", "hy4-flash"), ("hy4-free", "hy4"),
                          ("glm-5.3-flash-free", "glm-5.3-flash"),
                          ("mimo-v2.6-flash-free", "mimo-v2.6-flash"),
                          ("openrouter/x:free", "x"),
                          ("HY4-FREE", "hy4")):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), want)

    def test_hy4_and_hy4_flash_are_different_models(self):
        self.assertEqual(ma.canonical_model("hy4"), "hy4")
        self.assertEqual(ma.canonical_model("hy4-flash"), "hy4-flash")
        self.assertNotEqual(ma.canonical_model("hy4"), ma.canonical_model("hy4-flash"))
        self.assertNotEqual(ma.canonical_model("hy4-free"), ma.canonical_model("hy4-flash-free"))


class RegionSuffixTests(unittest.TestCase):
    def test_region_suffixes_are_stripped(self):
        for raw, want in (("deepseek-v4.1-flash-sg", "deepseek-v4.1-flash"),
                          ("deepseek-v4-1-flash-sg", "deepseek-v4-1-flash"),
                          ("model-us", "model"), ("model-eu", "model"),
                          ("model-cn", "model"), ("model-hk", "model"),
                          ("model_sg", "model")):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), want)

    def test_short_variant_suffixes_are_not_regions(self):
        for raw in ("hy4-preview-f", "gemini-3.8-flash-n", "gemini-3.8-flash-q",
                    "minimax-m3-pay", "gemini-4-argon-trial", "step-5-preview"):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), raw)


class DateAndTierSuffixTests(unittest.TestCase):
    def test_date_suffixes(self):
        for raw in ("model-20250101", "model-2025-01-01", "model@20250101",
                    "model_20250101", "model20250101"):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), "model")

    def test_thinking_tier_suffixes(self):
        for tail in ("high", "low", "medium", "thinking", "minimal", "xhigh",
                     "tiered", "tiered-high"):
            with self.subTest(tail=tail):
                self.assertEqual(ma.canonical_model(f"model-{tail}"), "model")

    def test_max_is_part_of_real_model_names(self):
        """qwen3-max / gpt-5.1-codex-max 是独立模型，不能当思考档位剥掉。"""
        for raw in ("qwen3-max", "gpt-5.1-codex-max", "gpt-5.2-codex-max"):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), raw)

    def test_whole_date_is_kept(self):
        for raw in ("2026-12-09", "@2026-12-09", "12345678"):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), raw)

    def test_suffixes_stack_and_repeat(self):
        for raw, want in (("claude-opus-4-6-thinking-20260101", "claude-opus-4-6"),
                          ("claude-opus-4-6-2026-01-01-high", "claude-opus-4-6"),
                          ("provider/gemini-4-hydrogen-tiered-high", "gemini-4-hydrogen"),
                          ("model-high-free", "model"),
                          ("model-free-20260101", "model"),
                          ("model-sg-20260101", "model"),
                          ("model-free-free", "model")):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), want)

    def test_non_tier_words_are_untouched(self):
        for raw in ("highway-model", "model-high-quality", "gpt-4o-mini",
                    "gemini-3.8-flash-n", "glm-5.3-flashx", "kimi-k3-2"):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), raw)


class PathAndAliasTests(unittest.TestCase):
    def test_path_prefix_uses_last_segment(self):
        for raw, want in (("openrouter/anthropic/claude-opus-5-5", "claude-opus-5-5"),
                          ("provider/gemini-4-hydrogen-tiered-high", "gemini-4-hydrogen"),
                          ("  provider/model  ", "model"),
                          ("Claude/Opus-5-5", "opus-5-5")):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), want)

    def test_fixed_alias_deepseek_flash(self):
        for raw, want in (("deepseek-flash", "deepseek-v4.1-flash"),
                          ("DeepSeek/DeepSeek-Flash", "deepseek-v4.1-flash"),
                          ("deepseek-flash-sg", "deepseek-v4.1-flash"),
                          ("deepseek-flash-free", "deepseek-v4.1-flash")):
            with self.subTest(raw=raw):
                self.assertEqual(ma.canonical_model(raw), want)

    def test_claude_prefix_is_part_of_display_name(self):
        # 显示名保留 claude- 前缀（Token Monitor / 屏幕上一直如此）
        self.assertEqual(ma.canonical_model("claude-opus-5-5"), "claude-opus-5-5")

    def test_empty(self):
        self.assertEqual(ma.canonical_model(""), "")
        self.assertEqual(ma.canonical_model("   "), "")

    def test_idempotent(self):
        names = ("hy4-flash-free", "hy4", "hy4-flash", "deepseek-flash",
                 "deepseek-v4.1-flash-sg", "claude-opus-4-6-thinking-20260101",
                 "openrouter/anthropic/claude-opus-5-5", "gpt-4o-mini",
                 "gemini-3.8-flash-tiered", "glm-5.3-flash-free")
        for name in names:
            with self.subTest(name=name):
                once = ma.canonical_model(name)
                self.assertEqual(ma.canonical_model(once), once)


class RealDataNoFalseMergeTests(unittest.TestCase):
    """hub-devices.json 里真实出现的名字：这些互不相同的模型不能被合并。"""

    def test_distinct_real_models_stay_distinct(self):
        groups = (
            ("hy4", "hy4-flash"),
            ("hy4-preview", "hy4-preview-f"),
            ("gemini-3.8-flash-n", "gemini-3.8-flash-q"),
            ("glm-5.3-flash", "glm-5.3-flashx"),
            ("deepseek-v4.1-flash", "deepseek-v4-flash", "deepseek-v4-pro"),
            ("kimi-k3", "kimi-k3-2"),
            ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"),
            ("minimax-m3-pay", "minimax-m3.1-flash"),
            ("gpt-4o-mini", "gpt-4o"),
        )
        for group in groups:
            with self.subTest(group=group):
                merged = [ma.canonical_model(name) for name in group]
                self.assertEqual(len(set(merged)), len(set(group)), merged)

    def test_known_merges_from_real_data(self):
        self.assertEqual(ma.canonical_model("hy4-free"), ma.canonical_model("hy4"))
        self.assertEqual(ma.canonical_model("hy4-flash-free"), ma.canonical_model("hy4-flash"))
        self.assertEqual(ma.canonical_model("gemini-4-hydrogen-tiered-high"), "gemini-4-hydrogen")
        self.assertEqual(ma.canonical_model("gemini-3.8-flash-tiered"), "gemini-3.8-flash")
        self.assertEqual(ma.canonical_model("deepseek-v4.1-flash-sg"), "deepseek-v4.1-flash")
        self.assertEqual(ma.canonical_model("deepseek-flash"), "deepseek-v4.1-flash")


class MergeValuesTests(unittest.TestCase):
    def test_merge_model_values_sums_after_canonicalisation(self):
        got = ma.merge_model_values({
            "hy4-flash-free": 1_000,
            "hy4-flash": 2_000,
            "hy4-free": 300,
            "hy4": 400,
            "deepseek-flash": 5,
            "deepseek-v4.1-flash": 7,
        })
        self.assertEqual(got, {"hy4-flash": 3_000, "hy4": 700, "deepseek-v4.1-flash": 12})

    def test_merge_model_values_cast(self):
        self.assertEqual(ma.merge_model_values({"a-free": "1.5", "a": 2}, float),
                         {"a": 3.5})
        self.assertEqual(ma.merge_model_values({"a-free": "1", "a": 2}, int),
                         {"a": 3})

    def test_add_model_values_accumulates_into_existing(self):
        dst = {"hy4": 1}
        got = ma.add_model_values(dst, {"hy4-free": 2, "hy4-flash-free": 3})
        self.assertIs(got, dst)
        self.assertEqual(dst, {"hy4": 3, "hy4-flash": 3})

    def test_empty_and_none(self):
        self.assertEqual(ma.merge_model_values(None), {})
        self.assertEqual(ma.merge_model_values({}), {})
        dst = {}
        ma.add_model_values(dst, None)
        self.assertEqual(dst, {})


if __name__ == "__main__":
    unittest.main()
