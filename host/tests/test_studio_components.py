"""studio_components / studio_presets 单元测试：展开落在框内、props 合法、垃圾输入、预设往返与打包大小。"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))

import studio_canvas  # noqa: E402
import studio_components as comp  # noqa: E402
import studio_model as sm  # noqa: E402
import studio_presets  # noqa: E402
import studio_render  # noqa: E402

CTX = studio_canvas.build_studio_data_context({}, {})
KINDS = [
    "metric", "token_total", "token_panel", "quota_list", "quota_single", "weather_now", "weather_12h", "todo",
    "activity", "models", "clock_date", "status_bar", "countdown", "life_progress", "pace",
]


def comp_el(kind, variant, w, h, **extra):
    props = comp.component_default_props(kind, variant)
    props.update(extra)
    return {"id": "c1", "type": "component", "x": 20, "y": 30, "w": w, "h": h, "props": props}


def sizes(kind):
    spec = comp.COMPONENTS[kind]
    return [tuple(spec["min_size"]), tuple(spec["default_size"]), (400, 300)]


class RegistryTests(unittest.TestCase):
    def test_all_kinds_registered(self):
        self.assertEqual(sorted(comp.COMPONENTS), sorted(KINDS))
        for kind, spec in comp.COMPONENTS.items():
            self.assertTrue(spec["label"])
            self.assertTrue(spec["category"])
            self.assertTrue(2 <= len(spec["variants"]) <= (6 if kind == "metric" else 4), kind)
            for k in ("default_size", "min_size", "props"):
                self.assertIn(k, spec)
            self.assertGreaterEqual(spec["default_size"][0], spec["min_size"][0])
            self.assertGreaterEqual(spec["default_size"][1], spec["min_size"][1])

    def test_choices_and_schema(self):
        ch = comp.component_choices()
        self.assertEqual({c[0] for c in ch}, set(KINDS))
        for kind in KINDS:
            schema = comp.component_prop_schema(kind)
            self.assertEqual(schema[0]["key"], "variant")
            self.assertEqual(schema[0]["kind"], "choice")
            for it in schema:
                self.assertIn(it["kind"], ("choice", "bool", "int", "text", "field"))
                self.assertIn(it["group"], ("内容", "数据", "样式"))
        self.assertEqual(comp.component_prop_schema("nope"), [])

    def test_default_props(self):
        for kind in KINDS:
            first = comp.COMPONENTS[kind]["variants"][0][0]
            p = comp.component_default_props(kind)
            self.assertEqual((p["kind"], p["variant"]), (kind, first))
            self.assertEqual(comp.normalize_component_props(p), p)
            last = comp.COMPONENTS[kind]["variants"][-1][0]
            self.assertEqual(comp.component_default_props(kind, last)["variant"], last)
            self.assertEqual(comp.component_default_props(kind, "zzz")["variant"], first)


class ExpandTests(unittest.TestCase):
    def test_children_inside_frame_and_valid(self):
        for kind in KINDS:
            for vid, _ in comp.COMPONENTS[kind]["variants"]:
                for w, h in sizes(kind):
                    for ctx in (CTX, {}):
                        el = comp_el(kind, vid, w, h)
                        kids = comp.expand_component(el, ctx)
                        self.assertTrue(kids, (kind, vid, w, h))
                        for k in kids:
                            tag = (kind, vid, w, h, k["type"])
                            self.assertNotEqual(k["type"], "component")
                            self.assertGreaterEqual(k["x"], el["x"], tag)
                            self.assertGreaterEqual(k["y"], el["y"], tag)
                            self.assertLessEqual(k["x"] + k["w"], el["x"] + el["w"], tag)
                            self.assertLessEqual(k["y"] + k["h"], el["y"] + el["h"], tag)
                            mn = 1 if k["type"] == "line" else 4
                            self.assertGreaterEqual(k["w"], mn, tag)
                            self.assertGreaterEqual(k["h"], mn, tag)
                            # 拆开后（normalize）和直接渲染完全一致：props 全在合法取值内
                            norm = sm.normalize_element(copy.deepcopy(k), set())
                            self.assertIsNotNone(norm, tag)
                            for key, val in k["props"].items():
                                self.assertEqual(norm["props"].get(key), val, tag + (key,))
                            for key in ("x", "y", "w", "h"):
                                self.assertEqual(norm[key], k[key], tag)

    def test_token_panel_variants_control_badge(self):
        classic = comp.expand_component(comp_el("token_panel", "classic", 188, 72), CTX)
        no_badge = comp.expand_component(comp_el("token_panel", "no_badge", 188, 72), CTX)
        self.assertEqual([(k["type"], k["props"]["panel"]) for k in classic], [("classic", "tokens")])
        self.assertFalse(classic[0]["props"]["hide_badge"])
        self.assertTrue(no_badge[0]["props"]["hide_badge"])

    def test_render_matches_exploded(self):
        for kind in KINDS:
            vid = comp.COMPONENTS[kind]["variants"][-1][0]
            w, h = comp.COMPONENTS[kind]["default_size"]
            el = comp_el(kind, vid, w, h)
            a = studio_render.render_layout([el], CTX)
            kids = [sm.normalize_element(k, set()) for k in comp.expand_component(el, CTX)]
            b = studio_render.render_layout(kids, CTX)
            self.assertEqual(a.to_planes(), b.to_planes(), kind)
            self.assertTrue(a.black.getbbox() or a.red.getbbox(), kind)

    def test_deterministic(self):
        el = comp_el("quota_list", "bars", 188, 150)
        self.assertEqual(comp.expand_component(el, CTX), comp.expand_component(el, CTX))

    def test_unknown_kind_raises(self):
        with self.assertRaises(ValueError):
            comp.expand_component({"x": 0, "y": 0, "w": 50, "h": 50, "props": {"kind": "nope"}}, CTX)

    def test_garbage_in_expand(self):
        for props in (None, [], "x", {"kind": "todo", "variant": 5, "max_items": "abc", "rule": "yes"}):
            el = {"id": "z", "type": "component", "x": 0, "y": 0, "w": 100, "h": 60, "props": props}
            try:
                comp.expand_component(el, CTX)
            except ValueError:
                pass

    def test_quota_rows_follow_ctx(self):
        el = comp_el("quota_list", "bars", 188, 200, max_rows=8)
        texts = [k["props"]["text"] for k in comp.expand_component(el, CTX) if k["type"] == "text"]
        for name in ("Claude", "Codex"):
            self.assertIn(name, texts)
        one = dict(CTX)
        one["harnesses"] = {"claude": CTX["harnesses"]["claude"]}
        texts = [k["props"]["text"] for k in comp.expand_component(el, one) if k["type"] == "text"]
        self.assertIn("Claude", texts)
        self.assertNotIn("Codex", texts)


class NormalizeTests(unittest.TestCase):
    def test_garbage(self):
        for raw in (None, 5, "abc", [], {}, {"kind": 3}, {"kind": None, "variant": []},
                    {"kind": "todo", "variant": "nope", "max_items": 999, "rule": "x", "junk": 1},
                    {"kind": "quota_single", "provider": ["x"]},
                    {"kind": "countdown", "title": 12, "text": None},
                    {"kind": "unknown_future", "foo": 1}):
            out = comp.normalize_component_props(raw)
            self.assertIsInstance(out, dict)
            self.assertIsInstance(out["kind"], str)
            self.assertIsInstance(out["variant"], str)
            self.assertEqual(comp.normalize_component_props(out), out)
        t = comp.normalize_component_props({"kind": "todo", "variant": "nope", "max_items": 999, "rule": "x", "junk": 1})
        self.assertEqual(t, {"kind": "todo", "variant": "list", "rule": True, "max_items": 8})
        self.assertEqual(comp.normalize_component_props({"kind": "unknown_future", "foo": 1})["foo"], 1)

    def test_through_model(self):
        e = sm.normalize_element({"type": "component", "x": 1, "y": 2, "w": 1, "h": 1,
                                  "props": {"kind": "quota_single", "provider": "codex", "variant": "bars"}}, set())
        self.assertEqual(e["props"]["provider"], "codex")
        self.assertGreaterEqual(e["w"], comp.COMPONENTS["quota_single"]["min_size"][0])


FID_PCT = "quota.Claude.5h_left"
FID_SERIES = "tm.models_series"
FID_PLAIN = "tm.today_tokens"


def metric_el(variant, w, h, field=FID_PCT, **extra):
    return comp_el("metric", variant, w, h, field=field, **extra)


def texts_of(kids):
    return [k["props"]["text"] for k in kids if k["type"] == "text"]


class MetricTests(unittest.TestCase):
    VARIANTS = ["number", "ring", "bar", "spark", "list", "inline"]
    SIZES = [(72, 28), (150, 72), (220, 120), (400, 300)]

    def test_registry(self):
        spec = comp.COMPONENTS["metric"]
        self.assertEqual([v for v, _ in spec["variants"]], self.VARIANTS)
        self.assertEqual(spec["category"], "通用")
        self.assertEqual(list(comp.COMPONENTS)[0], "metric")
        first = comp.component_choices()[0]
        self.assertEqual((first[0], first[2]), ("metric", "通用"))
        keys = [i["key"] for i in comp.component_prop_schema("metric")]
        for k in ("variant", "field", "label", "show_sub", "accent", "value_size"):
            self.assertIn(k, keys)
        field = next(i for i in comp.component_prop_schema("metric") if i["key"] == "field")
        self.assertEqual(field["kind"], "field")
        self.assertNotIn("kinds", field)

    def test_inside_frame_all_variants_sizes_fields(self):
        for vid in self.VARIANTS:
            for w, h in self.SIZES:
                for fid in (FID_PCT, FID_SERIES, FID_PLAIN, "no.such.field", ""):
                    for extra in ({}, {"value_size": 48, "show_sub": False, "rule": False},
                                  {"label": "很长的中文标签用来测试放不放得下", "accent": "red"}):
                        for ctx in (CTX, {}):
                            el = metric_el(vid, w, h, fid, **extra)
                            kids = comp.expand_component(el, ctx)
                            tag = (vid, w, h, fid, tuple(extra))
                            self.assertTrue(kids, tag)
                            for k in kids:
                                self.assertGreaterEqual(k["x"], el["x"], tag)
                                self.assertGreaterEqual(k["y"], el["y"], tag)
                                self.assertLessEqual(k["x"] + k["w"], el["x"] + el["w"], tag)
                                self.assertLessEqual(k["y"] + k["h"], el["y"] + el["h"], tag)
                                norm = sm.normalize_element(copy.deepcopy(k), set())
                                self.assertIsNotNone(norm, tag)
                                for key, val in k["props"].items():
                                    self.assertEqual(norm["props"].get(key), val, tag + (key,))

    def test_text_sizes_legal(self):
        for vid in self.VARIANTS:
            for w, h in self.SIZES:
                kids = comp.expand_component(metric_el(vid, w, h, FID_SERIES, value_size=56), CTX)
                for k in kids:
                    if k["type"] == "text":
                        self.assertIn(k["props"]["size"], comp.FONT_SIZES)

    def test_render_matches_exploded(self):
        for vid in self.VARIANTS:
            for fid in (FID_PCT, FID_SERIES):
                el = metric_el(vid, 150, 72, fid)
                a = studio_render.render_layout([el], CTX)
                kids = [sm.normalize_element(k, set()) for k in comp.expand_component(el, CTX)]
                b = studio_render.render_layout(kids, CTX)
                self.assertEqual(a.to_planes(), b.to_planes(), (vid, fid))
                self.assertTrue(a.black.getbbox() or a.red.getbbox(), (vid, fid))

    def test_pct_field_uses_field(self):
        for vid, typ in (("ring", "ring"), ("bar", "bar")):
            kids = comp.expand_component(metric_el(vid, 150, 72, FID_PCT), CTX)
            els = [k for k in kids if k["type"] == typ]
            self.assertEqual(len(els), 1, vid)
            self.assertEqual(els[0]["props"]["field"], FID_PCT)
            self.assertIsNone(els[0]["props"]["value"])
            self.assertNotIn("无百分比", texts_of(kids))

    def test_mismatch_keeps_style(self):
        # ring / bar：字段没有百分比 → 仍是 ring / bar，用 0 渲染，副文字写「无百分比」
        for vid, typ in (("ring", "ring"), ("bar", "bar")):
            kids = comp.expand_component(metric_el(vid, 150, 72, FID_PLAIN), CTX)
            els = [k for k in kids if k["type"] == typ]
            self.assertEqual(len(els), 1, vid)
            self.assertEqual(els[0]["props"]["value"], 0)
            self.assertEqual(els[0]["props"]["field"], "")
            self.assertIn("无百分比", texts_of(kids), vid)
            # 元素类型集合和匹配字段时一致
            good = comp.expand_component(metric_el(vid, 150, 72, FID_PCT), CTX)
            self.assertEqual({k["type"] for k in kids} - {"text"}, {k["type"] for k in good} - {"text"})
            # 关掉副文字也不会悄悄隐藏提示
            kids = comp.expand_component(metric_el(vid, 150, 72, FID_PLAIN, show_sub=False), CTX)
            self.assertIn("无百分比", texts_of(kids), vid)
        # spark / list：字段没有序列 → 仍是 spark（chart 元素）/ list，写「无序列」
        kids = comp.expand_component(metric_el("spark", 150, 72, FID_PLAIN), CTX)
        self.assertEqual([k for k in kids if k["type"] == "chart"][0]["props"]["field"], FID_PLAIN)
        self.assertIn("无序列", texts_of(kids))
        kids = comp.expand_component(metric_el("list", 150, 72, FID_PLAIN), CTX)
        self.assertIn("无序列", texts_of(kids))
        # 有序列时不出现提示
        for vid in ("spark", "list"):
            kids = comp.expand_component(metric_el(vid, 220, 120, FID_SERIES), CTX)
            self.assertNotIn("无序列", texts_of(kids), vid)

    def test_list_rows_follow_series(self):
        # 用固定样例数据，避免本机 Token Monitor 当天模型数变化导致行数抖动
        ctx = studio_canvas.build_studio_data_context(
            {"v2": {"tm_file": "__studio_components_test_nonexistent__.json"}}, {})
        kids = comp.expand_component(metric_el("list", 220, 200, FID_SERIES), ctx)
        self.assertGreaterEqual(len(texts_of(kids)), 6)

    def test_accent_and_label(self):
        kids = comp.expand_component(metric_el("number", 150, 72, accent="red"), CTX)
        big = max((k for k in kids if k["type"] == "text"), key=lambda k: k["props"]["size"])
        self.assertEqual(big["props"]["color"], "red")
        kids = comp.expand_component(metric_el("number", 150, 72, accent="black", label="我的{指标}"), CTX)
        self.assertIn("我的{{指标}}", texts_of(kids))  # 花括号被转义，不会当模板解析
        big = max((k for k in kids if k["type"] == "text"), key=lambda k: k["props"]["size"])
        self.assertEqual(big["props"]["color"], "black")
        # 标签留空：用字段名
        kids = comp.expand_component(metric_el("number", 150, 72, label="  "), CTX)
        self.assertTrue(any(t for t in texts_of(kids)))

    def test_value_size_is_a_cap(self):
        def big(vs):
            kids = comp.expand_component(metric_el("number", 400, 300, value_size=vs), CTX)
            return max(k["props"]["size"] for k in kids if k["type"] == "text")
        self.assertEqual(big("auto"), 56)
        self.assertEqual(big(24), 24)
        self.assertLessEqual(big(56), 56)
        kids = comp.expand_component(metric_el("number", 100, 36, value_size=56), CTX)
        self.assertLessEqual(max(k["props"]["size"] for k in kids if k["type"] == "text"), 24)

    def test_normalize(self):
        n = comp.normalize_component_props({"kind": "metric", "variant": "zzz", "field": 5, "label": None,
                                            "show_sub": "x", "accent": "blue", "value_size": 13, "rule": 1})
        self.assertEqual(n, {"kind": "metric", "variant": "number", "field": "quota.Claude.5h_left", "label": "",
                             "show_sub": True, "accent": "auto", "value_size": "auto", "rule": True})
        n = comp.normalize_component_props({"kind": "metric", "field": "  tm.trend_15d ", "value_size": 24,
                                            "accent": "red", "variant": "spark", "label": 12})
        self.assertEqual((n["field"], n["value_size"], n["accent"], n["variant"], n["label"]),
                         ("tm.trend_15d", 24, "red", "spark", "12"))
        self.assertEqual(comp.normalize_component_props(n), n)
        self.assertEqual(comp.normalize_component_props({"kind": "metric", "value_size": "40"})["value_size"], "auto")


class PresetTests(unittest.TestCase):
    def test_default_and_blank(self):
        self.assertIn(studio_presets.DEFAULT_PRESET_ID, studio_presets.PRESETS)
        self.assertEqual(studio_presets.PRESETS["dashboard"]["name"], "仪表盘")
        self.assertEqual(studio_presets.DEFAULT_PRESET_ID, "classic")
        self.assertEqual(studio_presets.PRESETS["blank"]["elements"], [])
        self.assertTrue(6 <= len(studio_presets.PRESETS) <= 12)

    def test_presets_roundtrip_and_size(self):
        for pid, preset in studio_presets.PRESETS.items():
            cfg = sm.normalize_studio_config({
                "version": 4, "active": "main",
                "layouts": {"main": {"name": preset["name"], "elements": copy.deepcopy(preset["elements"])}}})
            els = cfg["layouts"]["main"]["elements"]
            self.assertEqual(len(els), len(preset["elements"]), pid)
            self.assertEqual(sm.normalize_studio_config(copy.deepcopy(cfg)), cfg, pid)
            cv = studio_render.render_layout(els, CTX)
            data, _crc = studio_canvas.pack_canvas(cv)
            self.assertLessEqual(len(data), studio_canvas.MAX_COMPRESSED, pid)
            for e in (els if pid not in ("classic", "overview") else []):   # 经典仪表盘是固件原版布局，不留 8px 边距
                self.assertGreaterEqual(e["x"], 8, pid)
                self.assertGreaterEqual(e["y"], 8, pid)
                self.assertLessEqual(e["x"] + e["w"], 392, pid)
                self.assertLessEqual(e["y"] + e["h"], 292, pid)

    def test_library_cards(self):
        self.assertTrue(8 <= len(studio_presets.LIBRARY_CARDS) <= 12)
        ids = set()
        for c in studio_presets.LIBRARY_CARDS:
            self.assertNotIn(c["id"], ids)
            ids.add(c["id"])
            card = sm.normalize_card(copy.deepcopy(c), set())
            self.assertIsNotNone(card)
            self.assertEqual(len(card["elements"]), len(c["elements"]))
            for e in card["elements"]:
                self.assertNotEqual(e["type"], "component")
                self.assertLessEqual(e["x"] + e["w"], c["w"], c["id"])
                self.assertLessEqual(e["y"] + e["h"], c["h"], c["id"])
            img = studio_render.render_elements_preview(c["elements"], CTX, c["w"], c["h"])
            self.assertEqual(img.size, (c["w"], c["h"]))


if __name__ == "__main__":
    unittest.main()


class ModelsAutoRowsTests(unittest.TestCase):
    """models 组件 max_rows=0（默认）= 按高度填满；各变体随高度变化显示更多行。"""

    CTX8 = studio_canvas.build_sample_context()      # 8 个模型

    def _rows(self, variant, h, max_rows=0):
        el = comp_el("models", variant, 188, h, max_rows=max_rows)
        ch = comp.expand_component(el, self.CTX8)
        if variant == "dense":   # 紧凑排行：每行一个粗体 token 数（helvB08），减去标题
            return sum(1 for c in ch if c["type"] == "text" and c["props"].get("font") == "helvB08") - 1
        return sum(1 for c in ch if c["type"] == "text" and c["props"].get("align") == "right")

    def test_schema_allows_zero_and_default_zero(self):
        item = next(i for i in comp.component_prop_schema("models") if i["key"] == "max_rows")
        self.assertEqual((item["min"], item["max"], item["default"]), (0, 20, 0))
        for variant in ("bars", "list", "top1", "dense"):
            self.assertEqual(comp.component_default_props("models", variant)["max_rows"], 0)
        self.assertEqual(comp.normalize_component_props({"kind": "models", "max_rows": 0})["max_rows"], 0)
        self.assertEqual(comp.normalize_component_props({"kind": "models", "max_rows": 99})["max_rows"], 20)
        self.assertEqual(comp.normalize_component_props({"kind": "models", "max_rows": -3})["max_rows"], 0)

    def test_taller_shows_more_rows(self):
        for variant in ("bars", "list", "dense"):
            counts = [self._rows(variant, h) for h in (40, 70, 100, 150, 300)]
            self.assertEqual(counts, sorted(counts), variant)
            self.assertGreater(counts[-1], counts[0] + 2, variant)
            self.assertEqual(counts[-1], 8, variant)       # 数据只有 8 行：填满后不再多

    def test_max_rows_still_caps(self):
        for variant in ("bars", "list", "dense"):
            self.assertEqual(self._rows(variant, 300, max_rows=2), 2, variant)
            self.assertEqual(self._rows(variant, 300, max_rows=0), 8, variant)

    def test_children_stay_inside_box(self):
        for variant in ("bars", "list", "dense"):
            el = comp_el("models", variant, 188, 220)
            for c in comp.expand_component(el, self.CTX8):
                self.assertGreaterEqual(c["y"], el["y"])
                self.assertLessEqual(c["y"] + c["h"], el["y"] + el["h"], variant)

    def test_classic_preset_models_is_dense_component(self):
        els = studio_presets.PRESETS["classic"]["elements"]
        self.assertFalse([e for e in els if e["type"] == "classic" and e["props"].get("panel") == "models"])
        m = [e for e in els if e["type"] == "component" and e["props"].get("kind") == "models"]
        self.assertEqual(len(m), 1)
        self.assertEqual((m[0]["props"]["variant"], m[0]["props"]["max_rows"]), ("dense", 0))
        self.assertEqual((m[0]["x"], m[0]["y"], m[0]["h"]), (206, 230, 70))


class ModelsSpeedTests(unittest.TestCase):
    """models 组件「数据 = 生成速率」：读 ctx["model_speed"]（tokscale），行跟占比视图走。"""

    CTX = studio_canvas.build_sample_context()

    def _texts(self, variant, h=150, ctx=None, **props):
        el = comp_el("models", variant, 188, h, metric="speed", **props)
        return [c["props"]["text"] for c in comp.expand_component(el, ctx or self.CTX) if c["type"] == "text"]

    def test_schema_has_metric_and_window(self):
        keys = {i["key"]: i for i in comp.component_prop_schema("models")}
        self.assertEqual(keys["metric"]["default"], "follow")     # 默认跟随仪表盘设置
        self.assertEqual(keys["window"]["when"], {"key": "metric", "in": ["speed"]})
        self.assertEqual(comp.normalize_component_props({"kind": "models", "metric": "speed"})["metric"], "speed")
        self.assertEqual(comp.normalize_component_props({"kind": "models", "metric": "x"})["metric"], "follow")

    def test_bars_show_tps(self):
        t = self._texts("bars")
        self.assertTrue(any(x.startswith("SPEED") for x in t))
        self.assertIn("87.4 tok/s", t)
        self.assertIn("claude-opus-4-6-thinking-20260101", t)

    def test_rows_are_the_share_rows_in_the_same_order(self):
        """速率视图的行 = 占比视图的行：不额外加模型，也不把没有速率的行删掉。"""
        ctx = self.CTX
        share = [c["props"]["text"] for c in comp.expand_component(comp_el("models", "list", 188, 300), ctx)
                 if c["type"] == "text"]
        speed = self._texts("list", 300)
        share_names = ctx["models"]["m"]
        for row in share_names:
            self.assertIn(row[0], speed)
        self.assertNotIn("claude-haiku-5-5", speed)      # 只有 tokscale 记录但不是占比行
        names = {r[0] for r in share_names}
        self.assertEqual([x for x in speed if x in names], [r[0] for r in share_names])
        self.assertIn("MODELS", share)

    def test_dense_uses_unit_column(self):
        t = self._texts("dense")
        self.assertIn("SPEED TODAY", t)
        self.assertIn("tok/s", t)
        self.assertIn("87.4", t)

    def test_invalid_window_falls_back_to_today(self):
        t = self._texts("list", 300, window="live")       # 已删除 live：窗口回落 today
        self.assertIn("SPEED TODAY", t)
        self.assertIn("87.4", t)

    def test_follow_uses_dash_opts(self):
        ctx = dict(self.CTX, dash_opts={"primary": "today", "calendar": False,
                                        "models_view": "speed", "speed_window": "week"})
        t = [c["props"]["text"] for c in comp.expand_component(
            comp_el("models", "list", 188, 300), ctx) if c["type"] == "text"]
        self.assertIn("SPEED 7D", t)
        self.assertIn("87.4", t)

    def test_share_metric_ignores_dash_opts(self):
        ctx = dict(self.CTX, dash_opts={"primary": "today", "calendar": False,
                                        "models_view": "speed", "speed_window": "week"})
        t = [c["props"]["text"] for c in comp.expand_component(
            comp_el("models", "bars", 188, 80, metric="share"), ctx) if c["type"] == "text"]
        self.assertIn("MODELS", t)
        self.assertTrue(any(x.endswith("%") for x in t))

    def test_empty_speed_shows_dash(self):
        ctx = dict(self.CTX, model_speed={})
        el = comp_el("models", "bars", 188, 80, metric="speed")
        texts = [c["props"]["text"] for c in comp.expand_component(el, ctx) if c["type"] == "text"]
        self.assertIn("— tok/s", texts)
        self.assertIn("claude-opus-4-6-thinking-20260101", texts)

    def test_share_default_unchanged(self):
        el = comp_el("models", "bars", 188, 80)
        texts = [c["props"]["text"] for c in comp.expand_component(el, self.CTX) if c["type"] == "text"]
        self.assertTrue(any(x.endswith("%") for x in texts))
        self.assertIn("MODELS", texts)


class SampleContextDashOptsTests(unittest.TestCase):
    """「示例数据」的 dash_opts 跟随 cfg["v2"]；画布上的模型组件开示例数据也能切占比 / 速率。"""

    CFG = {"v2": {"primary": "total", "calendar": True, "models_view": "speed", "speed_window": "week"}}

    def test_dash_opts_follow_cfg_v2(self):
        ctx = studio_canvas.build_sample_context(cfg=self.CFG)
        self.assertEqual(ctx["dash_opts"], {"primary": "total", "calendar": True,
                                           "models_view": "speed", "speed_window": "week"})
        self.assertTrue(ctx["sample_data"])

    def test_default_sample_context_stays_share_today(self):
        ctx = studio_canvas.build_sample_context()
        self.assertEqual(ctx["dash_opts"], {"primary": "today", "calendar": False,
                                           "models_view": "share", "speed_window": "today"})

    def test_follow_model_component_renders_speed_from_sample_cfg(self):
        ctx = studio_canvas.build_sample_context(cfg=self.CFG)
        el = comp_el("models", "list", 188, 300)                # 默认 metric=follow
        texts = [c["props"]["text"] for c in comp.expand_component(el, ctx) if c["type"] == "text"]
        self.assertIn("SPEED 7D", texts)
