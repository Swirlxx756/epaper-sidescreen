"""dash_image：固件版本门槛、线上页映射、整图来源、设置指纹。纯函数，不启动 Tk / 不联网。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import dash_image as di  # noqa: E402
import studio_presets  # noqa: E402


class VersionTests(unittest.TestCase):
    def test_parse_fw(self):
        cases = {"1.9.0": (1, 9, 0), "v1.9.0-rc1": (1, 9, 0), "1.10": (1, 10), "2": (2,),
                 "": None, None: None, "nope": None, "v": None}
        for ver, want in cases.items():
            with self.subTest(ver=ver):
                self.assertEqual(di.parse_fw(ver), want)

    def test_fw_supports_image_mode(self):
        for ver in ("1.9.0", "v1.9.0", "1.9.1", "2.0.0", "1.10.0"):
            self.assertTrue(di.fw_supports_image_mode(ver), ver)
        for ver in (None, "", "1.8.9", "1.8.0", "0.9.9", "unknown"):
            self.assertFalse(di.fw_supports_image_mode(ver), ver)


class WirePageTests(unittest.TestCase):
    def test_new_firmware_maps_auto_and_studio_to_auto_img_and_dash_to_todo(self):
        for ver in ("1.9.0", "v1.9.2", "2.0.0"):
            self.assertEqual(di.wire_page("auto", ver), "auto_img")
            self.assertEqual(di.wire_page("studio", ver), "auto_img")
            self.assertEqual(di.wire_page("dash", ver), "todo")
            self.assertEqual(di.wire_page("weather", ver), "weather")
            self.assertEqual(di.wire_page("todo", ver), "todo")

    def test_old_or_unknown_firmware_keeps_old_mapping(self):
        for ver in (None, "", "1.8.0"):
            self.assertEqual(di.wire_page("auto", ver), "auto")
            self.assertEqual(di.wire_page("dash", ver), "dash")
            self.assertEqual(di.wire_page("studio", ver), "todo")   # 画布图一直走图片槽
            self.assertEqual(di.wire_page("weather", ver), "weather")


class ImageSourceTests(unittest.TestCase):
    def test_new_firmware_auto_and_dash_use_host_image(self):
        for page in ("auto", "dash"):
            self.assertEqual(di.image_source(page, "1.9.0"), "dash", page)
        self.assertEqual(di.image_source("studio", "1.8.0"), "studio")   # 画布任何固件都由电脑渲染
        self.assertEqual(di.image_source("studio", None), "studio")

    def test_old_firmware_or_other_pages_do_not(self):
        for page in ("auto", "dash"):
            self.assertIsNone(di.image_source(page, "1.8.0"), page)
            self.assertIsNone(di.image_source(page, None), page)
        for page in ("weather", "todo"):
            self.assertIsNone(di.image_source(page, "1.9.0"), page)


class LayoutTests(unittest.TestCase):
    def test_layout_choices_and_fallback(self):
        cfg = {"layouts": {"a": {"name": "第一页"}, "b": {"name": ""}, "bad": "x"}}
        self.assertEqual(di.layout_choices(cfg), [("a", "第一页"), ("b", "b")])
        self.assertEqual(di.layout_choices(None), [])
        # 空布局会被规范化丢掉 -> 回落内置经典
        self.assertIsNone(di.layout_elements({"layouts": {"a": {"name": "A", "elements": []}}}, "a")[1])
        one = {"version": 4, "active": "a", "layouts": {"a": {"name": "A", "elements": [
            {"id": "e1", "type": "text", "x": 1, "y": 2, "w": 50, "h": 20, "props": {"text": "hi"}}]}}}
        elements, lid = di.layout_elements(one, "a")
        self.assertEqual((len(elements), lid), (1, "a"))
        self.assertIsNone(di.layout_elements(cfg, "missing")[1])
        stdout, lid2 = di.layout_elements(cfg, None)
        self.assertIsNone(lid2)
        self.assertEqual([e["id"] for e in stdout],
                         [e["id"] for e in studio_presets.PRESETS["classic"]["elements"]])
        self.assertIsNot(stdout, studio_presets.PRESETS["classic"]["elements"])   # 深拷贝

    def test_effective_cfg_overlays_live_weather_and_studio(self):
        cfg = {"v2": {"primary": "today", "calendar": False, "speed_window": "today"}, "other": 1}
        out = di.effective_cfg(cfg, {"primary": "total", "speed_window": None}, {"place": "X"},
                               {"layouts": {}})
        self.assertEqual(out["other"], 1)
        self.assertEqual(out["v2"]["primary"], "total")
        self.assertEqual(out["v2"]["speed_window"], "today")   # None 不覆盖，保留默认
        self.assertEqual(out["v2"]["weather"], {"place": "X"})
        self.assertEqual(out["v2"]["studio"], {"layouts": {}})

    def test_settings_key_covers_live_options_and_used_layout(self):
        studio = {"layouts": {"a": {"name": "A", "elements": []},
                              "b": {"name": "B", "elements": []}}}
        base = {"primary": "today", "calendar": False, "models_view": "share",
                "speed_window": "today"}
        k = di.settings_key("dash", studio, "a", base)
        self.assertEqual(k, di.settings_key("dash", studio, "a", dict(base)))
        self.assertNotEqual(k, di.settings_key("dash", studio, "b", base))
        self.assertNotEqual(k, di.settings_key("dash", studio, "a", {**base, "speed_window": "week"}))
        self.assertNotEqual(k, di.settings_key("studio", studio, None, base))
        studio2 = {"layouts": {"a": {"name": "A", "elements": [{"id": "e1"}]},
                               "b": {"name": "B", "elements": []}}}
        self.assertNotEqual(k, di.settings_key("dash", studio2, "a", base))   # 布局内容变了
        self.assertEqual(di.settings_key("studio", studio, None, base),
                         di.settings_key("studio", studio, "b", {**base}))     # 画布来源不看布局 id

    def test_studio_settings_key_only_follows_push_layout(self):
        def cfg(push, a_els, b_els):
            return {"version": 4, "active": "b", "push_layout": push,
                    "layouts": {"a": {"name": "A", "elements": a_els}, "b": {"name": "B", "elements": b_els}}}
        base = {"primary": "today"}
        k = di.settings_key("studio", cfg("a", [], []), None, base)
        self.assertEqual(k, di.settings_key("studio", cfg("a", [], [{"id": "x"}]), None, base))   # 改别的画布：不变
        self.assertNotEqual(k, di.settings_key("studio", cfg("a", [{"id": "x"}], []), None, base))  # 改推送画布
        self.assertNotEqual(k, di.settings_key("studio", cfg("b", [], []), None, base))           # 换推送画布

    def test_studio_render_uses_push_layout_not_active(self):
        studio = {"version": 4, "active": "b", "push_layout": "a",
                  "layouts": {"a": {"name": "A", "elements": []}, "b": {"name": "B", "elements": []}}}
        res = di.render_image({}, "studio", studio_cfg=studio)
        self.assertEqual(res.layout, "a")


if __name__ == "__main__":
    unittest.main()
