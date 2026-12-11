"""tm_colors：Token Monitor 品牌配色表的移植（纯数据 / 纯函数，不依赖 Tk）。"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))

import tm_colors as tc  # noqa: E402


class ClientColorTests(unittest.TestCase):
    def test_known_colors_match_tm_vendor_table(self):
        want = {
            "claude": "#cc7c5e",
            "codex": "#49a3b0",
            "antigravity": "#4285f4",
            "deepseek": "#4d6bfe",
            "openrouter": "#6566F1",
            "minimax": "#f23f5d",
            "nvidia": "#74B71B",
            "thirdparty": "#8090A6",
        }
        for key, color in want.items():
            with self.subTest(key=key):
                self.assertEqual(tc.client_color(key), color)
                self.assertEqual(tc.client_color(key, dark=True), tc.display_color(color))

    def test_gemini_client_uses_client_presentation(self):
        # vendorPresentation.js:120：工具色是深墨，不是模型侧的 Google 蓝
        self.assertEqual(tc.client_color("gemini"), tc.display_color("#1E1E2E"))
        self.assertEqual(tc.client_color("gemini", dark=True), tc.INK_DARK)

    def test_near_black_is_lifted_in_light_and_ink_in_dark(self):
        for key in ("opencode", "cursor", "grok", "zai", "mimo"):
            with self.subTest(key=key):
                self.assertEqual(tc.client_color(key), tc.display_color("#000000"))
                self.assertEqual(tc.client_color(key, dark=True), tc.INK_DARK)

    def test_widget_variants_for_dark(self):
        self.assertEqual(tc.client_color("cline", dark=True), "#53616D")
        self.assertEqual(tc.client_color("qwen", dark=True), "#7771F4")
        self.assertEqual(tc.client_color("zed", dark=True), "#5C8BFF")
        self.assertEqual(tc.client_color("doubao", dark=True), "#5064FF")

    def test_unknown_and_alias_use_tm_fallbacks(self):
        self.assertEqual(tc.client_color("no-such-client"), tc.DEFAULT_VENDOR_COLOR)
        self.assertEqual(tc.client_color(""), tc.DEFAULT_VENDOR_COLOR)
        self.assertEqual(tc.client_color(None), tc.DEFAULT_VENDOR_COLOR)
        self.assertEqual(tc.client_color("antigravity-cli"), tc.client_color("antigravity"))

    def test_provider_colors(self):
        self.assertEqual(tc.provider_color("claude"), tc.client_color("claude"))
        self.assertEqual(tc.provider_color("factory"), tc.client_color("droid"))
        self.assertEqual(tc.provider_color("factory", dark=True), tc.INK_DARK)
        self.assertEqual(tc.provider_color("newapi"), tc.DEFAULT_VENDOR_COLOR)


class ModelColorTests(unittest.TestCase):
    def test_vendor_rules(self):
        cases = {
            "claude-sonnet-4-5": "claude",
            "gpt-5-codex": "codex",
            "o3-mini": "codex",
            "gemini-2.5-pro": "gemini",
            "deepseek-v4.1-flash": "deepseek",
            "kimi-k3-256k": "kimi",
            "glm-4.6": "zai",
            "qwen3-coder": "qwen",
            "hy4-flash": "hunyuan",
            "big-pickle": "opencode",
            "mystery-model": None,
        }
        for name, vendor in cases.items():
            with self.subTest(name=name):
                self.assertEqual(tc.model_vendor_for(name), vendor)

    def test_alias_merges_before_lookup(self):
        for a, b in (("deepseek-flash", "deepseek-v4.1-flash"),
                     ("claude-sonnet-4-5-20250929", "claude-sonnet-4-5"),
                     ("gemini-2.5-pro-high", "gemini-2.5-pro")):
            with self.subTest(a=a, b=b):
                self.assertEqual(tc.model_color(a), tc.model_color(b))
                self.assertEqual(tc.model_color(a, dark=True), tc.model_color(b, dark=True))

    def test_known_model_colors(self):
        self.assertEqual(tc.model_color("claude-sonnet-4-5"), "#cc7c5e")
        self.assertEqual(tc.model_color("gpt-5-codex"), "#49a3b0")
        self.assertEqual(tc.model_color("deepseek-flash"), "#4d6bfe")
        self.assertEqual(tc.model_color("glm-4.6"), tc.display_color("#000000"))
        self.assertEqual(tc.model_color("glm-4.6", dark=True), tc.INK_DARK)
        self.assertEqual(tc.model_color("kimi-k2", dark=True), tc.INK_DARK)

    def test_gemini_model_keeps_google_blue_in_dark(self):
        self.assertEqual(tc.model_color("gemini-2.5-pro"), "#4285f4")
        self.assertEqual(tc.model_color("gemini-2.5-pro", dark=True), "#4285f4")

    def test_unknown_model_hash_is_stable(self):
        # JS: hash * 31 + charCode | 0；'mystery-model' 落在第 4 个兜底色
        self.assertEqual(tc.model_color("mystery-model"), "#d97bc4")
        self.assertEqual(tc.model_color("mystery-model", dark=True), "#d97bc4")
        self.assertEqual(tc.model_color("Mystery-Model"), "#d97bc4")
        self.assertIn(tc.model_color("another-unknown"), tc.FALLBACK_MODEL_COLORS)
        self.assertEqual(tc.model_color("another-unknown"), tc.model_color("another-unknown"))


class OrderAndLiftTests(unittest.TestCase):
    def test_source_line_table_covers_every_vendor(self):
        ids = set(tc.VENDOR_PRESENTATION) | {"factory", "newapi", "sub2api"}
        self.assertEqual(set(tc.VENDOR_SOURCE_LINES), ids)
        self.assertTrue(all(isinstance(v, int) and v > 0 for v in tc.VENDOR_SOURCE_LINES.values()))

    def test_series_order_total_desc_then_name(self):
        totals = {"b": 10, "a": 10, "c": 30, "d": 0}
        self.assertEqual(tc.series_order(totals), ["c", "a", "b", "d"])
        self.assertEqual(tc.series_order({}), [])

    def test_display_color_lifts_near_black(self):
        self.assertEqual(tc.display_color("#000000"), "#7f7f7f")
        self.assertEqual(tc.display_color("#ecebe8"), "#ecebe8")     # 已经够亮
        self.assertEqual(tc.display_color("#cc7c5e"), "#cc7c5e")

    def test_no_tkinter_dependency(self):
        code = "import sys, tm_colors; raise SystemExit(0 if 'tkinter' not in sys.modules else 1)"
        got = subprocess.run([sys.executable, "-c", code], cwd=HOST, capture_output=True, text=True)
        self.assertEqual(got.returncode, 0, got.stderr)


if __name__ == "__main__":
    unittest.main()
