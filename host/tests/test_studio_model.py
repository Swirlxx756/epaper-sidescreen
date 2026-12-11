"""studio_model 单元测试。"""
from __future__ import annotations

import sys
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import studio_model as sm  # noqa: E402
import studio_presets  # noqa: E402


class SchemaTests(unittest.TestCase):
    def test_every_type_has_schema_size_defaults(self):
        for t, name in sm.ELEMENT_TYPES:
            self.assertTrue(name)
            self.assertIn(t, sm.PROP_SCHEMA)
            w, h = sm.default_size(t)
            self.assertGreaterEqual(w, 1)
            self.assertGreaterEqual(h, 1)
            props = sm.default_props(t)
            if t != "component":
                self.assertEqual(sm.normalize_props(t, props), props, t)
        self.assertEqual(len(sm.ELEMENT_TYPES), 11)
        self.assertEqual(sm.ELEMENT_TYPES[-1], ("classic", "经典面板"))
        self.assertIn(("component", "组件"), sm.ELEMENT_TYPES)

    def test_schema_covers_contract_keys(self):
        def keys(t):
            out = set()
            for it in sm.PROP_SCHEMA[t]:
                out.update(it["keys"] if it["kind"] == "dither" else [it["key"]])
            return out
        self.assertEqual(keys("text"), {"text", "size", "bold", "color", "align", "valign", "fit", "wrap", "upper", "font"})
        self.assertEqual(keys("rect"), {"fill", "stroke", "stroke_w", "radius", "dash"})
        self.assertEqual(keys("bar"), {"field", "value", "color", "track", "style", "segments", "invert", "direction"})
        self.assertEqual(keys("ring"), {"field", "value", "thickness", "color", "track", "sweep",
                                        "center", "center_size", "center_bold"})
        self.assertEqual(keys("chart"), {"field", "field2", "kind", "color", "alert_color", "labels", "label_size",
                                         "baseline", "max_marker", "last_marker", "font"})
        self.assertEqual(keys("icon"), {"name", "field", "color", "accent"})
        self.assertTrue({"path", "algorithm", "fit"} <= keys("image"))
        self.assertEqual(keys("list"), {"source", "max_items", "size", "row_h", "marker", "show_value",
                                        "color", "alert_color", "divider"})
        for t, items in sm.PROP_SCHEMA.items():
            for it in items:
                self.assertIn(it["group"], ("内容", "数据", "样式"))

    def test_default_props_are_copies(self):
        a = sm.default_props("text")
        a["text"] = "x"
        self.assertEqual(sm.default_props("text")["text"], "文字")
        self.assertEqual(sm.default_props("bar")["field"], "quota.Claude.5h_left")
        self.assertIsNone(sm.default_props("bar")["value"])


class NormalizeElementTests(unittest.TestCase):
    def test_bad_values_fall_back(self):
        e = sm.normalize_element({
            "id": "a", "type": "text", "x": "12", "y": "abc", "w": 1, "h": None,
            "props": {"size": 13, "bold": "yes", "color": "pink", "align": "mid", "junk": 1,
                      "text": 5, "wrap": True},
            "extra": 1, "hidden": "x", "locked": True, "group": "",
        }, set())
        self.assertEqual((e["x"], e["y"]), (12, 0))
        self.assertEqual(e["w"], 4)
        self.assertEqual(e["h"], 20)
        p = e["props"]
        self.assertEqual((p["size"], p["bold"], p["color"], p["align"]), (14, False, "black", "left"))
        self.assertEqual(p["text"], "5")
        self.assertTrue(p["wrap"])
        self.assertNotIn("junk", p)
        self.assertNotIn("extra", e)
        self.assertFalse(e["hidden"])
        self.assertTrue(e["locked"])
        self.assertIsNone(e["group"])

    def test_range_clamped_and_choice_int(self):
        e = sm.normalize_element({"type": "rect", "props": {"stroke_w": 99, "radius": -3}}, set())
        self.assertEqual(e["props"]["stroke_w"], 4)
        self.assertEqual(e["props"]["radius"], 0)
        r = sm.normalize_element({"type": "ring", "props": {"sweep": "270", "thickness": True}}, set())
        self.assertEqual(r["props"]["sweep"], 270)
        self.assertEqual(r["props"]["thickness"], 6)
        b = sm.normalize_element({"type": "bar", "props": {"value": 150}}, set())
        self.assertEqual(b["props"]["value"], 100)
        b = sm.normalize_element({"type": "bar", "props": {"value": None}}, set())
        self.assertIsNone(b["props"]["value"])

    def test_line_min_size_one(self):
        e = sm.normalize_element({"type": "line", "w": 0, "h": 0}, set())
        self.assertEqual((e["w"], e["h"]), (1, 1))

    def test_invalid_elements(self):
        self.assertIsNone(sm.normalize_element("x", set()))
        self.assertIsNone(sm.normalize_element({"type": "nope"}, set()))

    def test_id_dedupe(self):
        used: set[str] = set()
        a = sm.normalize_element({"id": "e1", "type": "text"}, used)
        b = sm.normalize_element({"id": "e1", "type": "text"}, used)
        c = sm.normalize_element({"type": "text"}, used)
        self.assertEqual(len({a["id"], b["id"], c["id"]}), 3)
        self.assertEqual(a["id"], "e1")

    def test_new_id(self):
        used = {"e1", "e2"}
        n = sm.new_id("e", used)
        self.assertNotIn(n, {"e1", "e2"})
        self.assertIn(n, used)

    def test_image_dither_keys(self):
        e = sm.normalize_element({"type": "image", "props": {"path": "a.png", "algorithm": "zzz",
                                                              "gamma": 99}}, set())
        self.assertEqual(e["props"]["path"], "a.png")
        self.assertNotEqual(e["props"]["algorithm"], "zzz")
        self.assertLessEqual(e["props"]["gamma"], 3.0)

    def test_component_without_module_keeps_dict(self):
        e = sm.normalize_element({"type": "component", "w": 190, "h": 90,
                                  "props": {"kind": "zz_missing", "foo": 1}}, set())
        self.assertEqual(e["props"]["kind"], "zz_missing")
        self.assertEqual(e["props"]["foo"], 1)
        e = sm.normalize_element({"type": "component", "props": {"kind": 5}}, set())
        self.assertEqual(e["props"]["kind"], "")


FALLBACK = {"tokens": (199, 72), "quota": (199, 208), "status": (199, 18), "activity": (200, 154),
            "trend": (200, 72), "models": (200, 70), "full": (400, 300)}


class ClassicTests(unittest.TestCase):
    def _no_fw(self):
        # firmware_render 不存在 / 导入失败时走兜底尺寸
        return mock.patch.dict(sys.modules, {"firmware_render": None})

    def test_fixed_size_fallback(self):
        with self._no_fw():
            for panel, wh in FALLBACK.items():
                self.assertEqual(sm.fixed_size("classic", {"panel": panel}), wh)
            self.assertEqual(sm.fixed_size("classic", {"panel": "zzz"}), FALLBACK["tokens"])
            self.assertEqual(sm.fixed_size("classic", None), FALLBACK["tokens"])
            for t in ("text", "rect", "component", "line"):
                self.assertIsNone(sm.fixed_size(t, {}))

    def test_fixed_size_uses_firmware_render(self):
        import types
        fake = types.SimpleNamespace(CLASSIC_PANELS={
            "tokens": {"label": "代币", "x": 0, "y": 0, "w": 111, "h": 33}})
        with mock.patch.dict(sys.modules, {"firmware_render": fake}):
            self.assertEqual(sm.fixed_size("classic", {"panel": "tokens"}), (111, 33))
            self.assertEqual(sm.fixed_size("classic", {"panel": "quota"}), FALLBACK["quota"])
            self.assertIn(("tokens", "代币"), sm.classic_panel_options())

    def test_default_props_and_options(self):
        self.assertEqual(sm.default_props("classic"), {"panel": "tokens", "hide_badge": False})
        opts = [o[0] for o in sm.PROP_SCHEMA["classic"][0]["options"]]
        self.assertEqual(opts, [k for k in FALLBACK if k != "models"])   # models 已迁移成组件
        self.assertTrue(all(o[1] for o in sm.PROP_SCHEMA["classic"][0]["options"]))

    def test_normalize_forces_fixed_size(self):
        with self._no_fw():
            e = sm.normalize_element({"type": "classic", "x": 5, "y": 6, "w": 10, "h": 999,
                                      "props": {"panel": "quota"}}, set())
            self.assertEqual((e["w"], e["h"]), FALLBACK["quota"])
            self.assertEqual((e["x"], e["y"]), (5, 6))
            e = sm.normalize_element({"type": "classic", "props": {"panel": "bogus"}}, set())
            self.assertEqual(e["props"], {"panel": "tokens", "hide_badge": False})
            self.assertEqual((e["w"], e["h"]), FALLBACK["tokens"])
            e = sm.normalize_element({"type": "classic"}, set())
            self.assertEqual((e["w"], e["h"]), FALLBACK["tokens"])
            self.assertEqual(sm.min_size("classic", {"panel": "full"}), (400, 300))

    def test_line_dither_dash(self):
        item = next(i for i in sm.PROP_SCHEMA["line"] if i["key"] == "dash")
        self.assertIn(("dither", "网点"), item["options"])
        self.assertEqual(sm.normalize_props("line", {"dash": "dither"})["dash"], "dither")
        self.assertEqual(sm.normalize_props("line", {"dash": "nope"})["dash"], "solid")
        # rect 的线型不含 dither
        self.assertEqual(sm.normalize_props("rect", {"dash": "dither"})["dash"], "solid")


DEFAULT_UI = {"left_w": 240, "right_w": 260, "tab": "add", "collapsed": [], "sidebar_split": 0.62,
              "dock_collapsed": False, "dock_folded": [], "collapsed_set": False}


class UiPrefTests(unittest.TestCase):
    def test_collapsed_and_split(self):
        ui = sm.normalize_ui({"collapsed": ["a", "a", " b ", 3, "", None], "sidebar_split": 0.95})
        self.assertEqual(ui["collapsed"], ["a", "b"])
        self.assertEqual(ui["sidebar_split"], 0.8)
        self.assertTrue(ui["collapsed_set"])  # 旧配置：非空 collapsed 视为用户动过
        self.assertEqual(sm.normalize_ui({"sidebar_split": 0.01})["sidebar_split"], 0.2)
        self.assertEqual(sm.normalize_ui({"sidebar_split": "x", "collapsed": "abc"}),
                         {**DEFAULT_UI})
        self.assertEqual(sm.normalize_ui({"sidebar_split": True})["sidebar_split"], 0.62)

    def test_dock_defaults_and_normalization(self):
        ui = sm.normalize_ui({})
        self.assertEqual((ui["right_w"], ui["dock_collapsed"], ui["dock_folded"]), (260, False, []))
        self.assertEqual(sm.normalize_ui({"right_w": 300})["right_w"], 300)   # 不再把 300 当未设置
        ui = sm.normalize_ui({"dock_collapsed": True, "dock_folded": ["props", "x", "layers", "props", 3]})
        self.assertIs(ui["dock_collapsed"], True)
        self.assertEqual(ui["dock_folded"], ["layers", "props"])
        self.assertIs(sm.normalize_ui({"dock_collapsed": 1})["dock_collapsed"], False)
        self.assertEqual(sm.normalize_ui({"dock_folded": "layers"})["dock_folded"], [])

    def test_collapsed_set_flag_cases(self):
        # ① 输入里 collapsed_set is True → True（即使 collapsed 为空）
        self.assertIs(sm.normalize_ui({"collapsed_set": True})["collapsed_set"], True)
        self.assertIs(sm.normalize_ui({"collapsed_set": True, "collapsed": []})["collapsed_set"], True)
        # ② 没有 collapsed_set 键、但 collapsed 是非空列表（旧配置）→ True
        self.assertIs(sm.normalize_ui({"collapsed": ["a"]})["collapsed_set"], True)
        # ③ 其余 → False
        self.assertIs(sm.normalize_ui({})["collapsed_set"], False)
        self.assertIs(sm.normalize_ui({"collapsed": []})["collapsed_set"], False)
        self.assertIs(sm.normalize_ui({"collapsed_set": "yes"})["collapsed_set"], False)
        # 明确存了 False 时，旧的非空 collapsed 也不会被当成“动过”
        self.assertIs(sm.normalize_ui({"collapsed_set": False, "collapsed": ["a"]})["collapsed_set"], False)

    def test_default_ui(self):
        cfg = sm.normalize_studio_config(None)
        self.assertEqual(cfg["ui"], DEFAULT_UI)

    def test_roundtrip_and_idempotent(self):
        cfg = sm.normalize_studio_config({"version": 4, "ui": {"left_w": 300, "right_w": 400, "tab": "layers"}})
        self.assertEqual(cfg["ui"], {**DEFAULT_UI, "left_w": 300, "right_w": 400, "tab": "layers"})
        self.assertEqual(sm.normalize_studio_config(cfg), cfg)

    def test_range_validation(self):
        ui = sm.normalize_studio_config({"version": 4, "ui": {"left_w": 10, "right_w": 9999}})["ui"]
        self.assertEqual((ui["left_w"], ui["right_w"]), (180, 520))
        ui = sm.normalize_studio_config({"version": 4, "ui": {"left_w": 9999, "right_w": 1}})["ui"]
        self.assertEqual((ui["left_w"], ui["right_w"]), (480, 240))
        ui = sm.normalize_studio_config({"version": 4, "ui": {"left_w": 180, "right_w": 520}})["ui"]
        self.assertEqual((ui["left_w"], ui["right_w"]), (180, 520))

    def test_garbage_ui(self):
        for bad in (None, 5, "x", [], {"left_w": "abc", "right_w": None, "tab": 7}, {"left_w": True}):
            ui = sm.normalize_studio_config({"version": 4, "ui": bad})["ui"]
            self.assertEqual(ui, DEFAULT_UI, bad)


class ConfigTests(unittest.TestCase):
    def test_garbage_gives_default_layout(self):
        for raw in (None, 5, "x", [], {}):
            cfg = sm.normalize_studio_config(raw)
            self.assertEqual(cfg["version"], 4)
            self.assertIn(cfg["active"], cfg["layouts"])
            self.assertTrue(sm.active_elements(cfg))
            self.assertNotIn("legacy", cfg)

    def test_v3_migrates_to_legacy(self):
        v3 = {"enabled": True, "active_preset": "x", "grid_snap": 4, "refresh_min": 15,
              "layouts": {"x": {"name": "n", "widgets": []}}, "custom_cards": []}
        cfg = sm.normalize_studio_config(v3)
        self.assertEqual(cfg["legacy"], v3)
        self.assertEqual(cfg["refresh_min"], 15)
        self.assertEqual(cfg["version"], 4)
        self.assertTrue(sm.active_elements(cfg))

    def test_v4_roundtrip_idempotent(self):
        cfg = sm.normalize_studio_config({
            "version": 4, "refresh_min": 0, "active": "b",
            "layouts": {"a": {"name": "A", "elements": [{"id": "e1", "type": "text"}]},
                        "b": {"name": "B", "elements": []}},
            "library": [{"id": "c1", "name": "卡", "elements": [{"type": "rect", "x": 5, "y": 5}]}],
            "legacy": {"old": 1},
        })
        self.assertEqual(cfg["active"], "b")
        self.assertEqual(cfg["refresh_min"], 0)
        self.assertEqual(cfg["legacy"], {"old": 1})
        self.assertEqual(sm.normalize_studio_config(cfg), cfg)

    def test_bad_v4_parts(self):
        cfg = sm.normalize_studio_config({"version": 4, "active": "zz", "refresh_min": -3,
                                          "layouts": {"a": 5, "": {}, "b": {"elements": "x"}},
                                          "library": [5, {"elements": []}]})
        self.assertEqual(list(cfg["layouts"]), ["b"])
        self.assertEqual(cfg["active"], "b")
        self.assertIsNone(cfg["refresh_min"])
        self.assertEqual(cfg["library"], [])

    def test_duplicate_ids_in_layout(self):
        cfg = sm.normalize_studio_config({"version": 4, "layouts": {"m": {"name": "m", "elements": [
            {"id": "q", "type": "text"}, {"id": "q", "type": "rect"}]}}})
        ids = [e["id"] for e in sm.active_elements(cfg)]
        self.assertEqual(len(set(ids)), 2)

    def test_presets_are_valid(self):
        self.assertIn(studio_presets.DEFAULT_PRESET_ID, studio_presets.PRESETS)
        self.assertIn("blank", studio_presets.PRESETS)
        for pid, p in studio_presets.PRESETS.items():
            n = sm.normalize_elements(p["elements"])
            self.assertEqual(len(n), len(p["elements"]), pid)
        for c in studio_presets.LIBRARY_CARDS:
            n = sm.normalize_elements(c["elements"])
            self.assertEqual(len(n), len(c["elements"]), c["id"])
            for e in n:
                self.assertLessEqual(e["x"] + e["w"], c["w"])
                self.assertLessEqual(e["y"] + e["h"], c["h"])


class ModelsFollowMigrationTests(unittest.TestCase):
    @staticmethod
    def _raw(metric="share"):
        return {
            "version": 4,
            "layouts": {"main": {"name": "主", "elements": [
                {"id": "m1", "type": "component", "x": 0, "y": 0, "w": 200, "h": 70,
                 "props": {"kind": "models", "variant": "dense", "metric": metric}},
                {"id": "q1", "type": "component", "x": 0, "y": 80, "w": 200, "h": 60,
                 "props": {"kind": "quota", "metric": "share"}},
            ]}},
            "library": [{"id": "c1", "name": "卡", "elements": [
                {"id": "lm", "type": "component", "props": {"kind": "models", "metric": "share"}},
            ]}],
        }

    def test_share_migrates_to_follow_once_in_layouts_and_library(self):
        cfg = sm.normalize_studio_config(self._raw())
        self.assertIs(cfg["models_follow"], True)
        self.assertEqual(cfg["layouts"]["main"]["elements"][0]["props"]["metric"], "follow")
        self.assertEqual(cfg["library"][0]["elements"][0]["props"]["metric"], "follow")
        self.assertEqual(cfg["layouts"]["main"]["elements"][1]["props"]["metric"], "share")  # 非 models 组件不动

    def test_already_migrated_config_keeps_user_choice_of_share(self):
        cfg = sm.normalize_studio_config(self._raw())
        cfg["layouts"]["main"]["elements"][0]["props"]["metric"] = "share"   # 用户之后手选「占比」
        again = sm.normalize_studio_config(cfg)
        self.assertIs(again["models_follow"], True)
        self.assertEqual(again["layouts"]["main"]["elements"][0]["props"]["metric"], "share")
        self.assertEqual(sm.normalize_studio_config(again), again)           # 幂等

    def test_speed_metric_is_left_alone(self):
        cfg = sm.normalize_studio_config(self._raw(metric="speed"))
        self.assertEqual(cfg["layouts"]["main"]["elements"][0]["props"]["metric"], "speed")



class PushLayoutTests(unittest.TestCase):
    def _raw(self, **extra):
        return {"version": sm.STUDIO_VERSION, "active": "b",
                "layouts": {"a": {"name": "A", "elements": []}, "b": {"name": "B", "elements": []}}, **extra}

    def test_missing_falls_back_to_active(self):
        self.assertEqual(sm.normalize_studio_config(self._raw())["push_layout"], "b")
        self.assertEqual(sm.push_layout_id(self._raw()), "b")

    def test_valid_is_kept_and_decoupled_from_active(self):
        cfg = sm.normalize_studio_config(self._raw(push_layout="a"))
        self.assertEqual((cfg["push_layout"], cfg["active"]), ("a", "b"))
        self.assertEqual(sm.normalize_studio_config(cfg)["push_layout"], "a")

    def test_invalid_falls_back(self):
        self.assertEqual(sm.normalize_studio_config(self._raw(push_layout="gone"))["push_layout"], "b")
        self.assertEqual(sm.normalize_studio_config(self._raw(push_layout=3))["push_layout"], "b")
        self.assertEqual(sm.push_layout_id({"push_layout": "x", "layouts": {"z": {"elements": []}}}), "z")
        self.assertIsNone(sm.push_layout_id({"layouts": {}}))
        self.assertIsNone(sm.push_layout_id(None))

    def test_push_elements(self):
        raw = self._raw(push_layout="a")
        raw["layouts"]["a"]["elements"] = [{"id": "t1", "type": "text", "x": 0, "y": 0, "w": 40, "h": 20,
                                            "props": {"text": "hi"}}]
        els, lid = sm.push_elements(raw)
        self.assertEqual(lid, "a")
        self.assertEqual([e["id"] for e in els], ["t1"])
        self.assertEqual(sm.push_elements(None)[1], sm.normalize_studio_config(None)["push_layout"])

if __name__ == "__main__":
    unittest.main()


class ClassicModelsMigrationTests(unittest.TestCase):
    def test_classic_models_becomes_dense_component(self):
        e = sm.normalize_element({"id": "m1", "type": "classic", "x": 206, "y": 230, "w": 188, "h": 70,
                                  "props": {"panel": "models"}}, set())
        self.assertEqual(e["type"], "component")
        self.assertEqual((e["props"]["kind"], e["props"]["variant"], e["props"]["max_rows"]),
                         ("models", "dense", 0))
        self.assertEqual((e["x"], e["y"], e["w"], e["h"]), (206, 230, 188, 70))   # 坐标尺寸保持
        self.assertEqual(e["id"], "m1")

    def test_missing_size_uses_panel_size_and_other_panels_untouched(self):
        e = sm.normalize_element({"type": "classic", "props": {"panel": "models"}}, set())
        self.assertEqual((e["type"], e["w"], e["h"]), ("component", 200, 70))
        q = sm.normalize_element({"type": "classic", "props": {"panel": "quota"}}, set())
        self.assertEqual(q["type"], "classic")

    def test_migration_is_idempotent_and_in_config(self):
        old = {"version": 4, "layouts": {"main": {"name": "旧", "elements": [
            {"id": "a", "type": "classic", "x": 0, "y": 0, "props": {"panel": "models"}}]}}}
        cfg = sm.normalize_studio_config(old)
        self.assertEqual(cfg["layouts"]["main"]["elements"][0]["type"], "component")
        self.assertEqual(sm.normalize_studio_config(cfg), cfg)

    def test_panel_options_exclude_models(self):
        self.assertNotIn("models", [k for k, _ in sm.classic_panel_options()])
        self.assertIn("quota", [k for k, _ in sm.classic_panel_options()])

    def test_instantiate_preset_has_no_classic_models(self):
        import studio_presets
        for pid, p in studio_presets.PRESETS.items():
            for e in sm.instantiate_elements(p["elements"]):
                self.assertFalse(e["type"] == "classic" and e["props"]["panel"] == "models", pid)


class LibraryGroupConfigTests(unittest.TestCase):
    def test_old_config_gets_mine_group_and_folder(self):
        card = {"id": "c1", "name": "旧卡", "elements": [
            {"id": "a", "type": "rect", "x": 0, "y": 0, "w": 10, "h": 10, "props": {}}]}
        cfg = sm.normalize_studio_config({"version": 4, "library": [card]})
        self.assertEqual(cfg["library_groups"], [{"id": "mine", "name": "我的组件"}])
        self.assertEqual(cfg["library"][0]["folder"], "mine")

    def test_groups_normalized(self):
        raw = {"version": 4, "library_groups": [
            {"id": "g1", "name": " 工作 "}, {"id": "g1", "name": "重复"}, {"id": "mine", "name": "我的"},
            {"id": "", "name": "x"}, 5, {"id": "g2"}],
            "library": [{"id": "c1", "name": "a", "folder": "g1", "elements": [
                {"type": "rect", "x": 0, "y": 0, "w": 5, "h": 5}]},
                {"id": "c2", "name": "b", "folder": "ghost", "elements": [
                    {"type": "rect", "x": 0, "y": 0, "w": 5, "h": 5}]}]}
        cfg = sm.normalize_studio_config(raw)
        self.assertEqual([g["id"] for g in cfg["library_groups"]], ["mine", "g1", "g2"])
        self.assertEqual(cfg["library_groups"][0]["name"], "我的")
        self.assertEqual(cfg["library_groups"][1]["name"], "工作")
        self.assertEqual([c["folder"] for c in cfg["library"]], ["g1", "mine"])   # 不存在的分组回到 mine
        self.assertEqual(sm.normalize_studio_config(cfg), cfg)
