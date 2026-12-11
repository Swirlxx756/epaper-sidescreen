"""studio_components / studio_presets 单元测试：展开落在框内、props 合法、垃圾输入、预设往返与打包大小。"""
from __future__ import annotations

import copy
import datetime as _dt
import hashlib
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))

import studio_canvas  # noqa: E402
import studio_components as comp  # noqa: E402
import studio_data as sd  # noqa: E402
import studio_model as sm  # noqa: E402
import studio_presets  # noqa: E402
import studio_render  # noqa: E402

CTX = studio_canvas.build_studio_data_context({}, {})
KINDS = [
    "metric", "token_total", "quota_list", "weather_now", "weather_hourly", "weather_header",
    "weather_updated", "weather_cond_tag", "weather_alert", "weather_range", "weather_metrics",
    "weather_daily", "todo", "activity", "models", "clock_date", "status_bar", "life_progress", "pace",
]


def comp_el(kind, variant, w, h, **extra):
    props = comp.component_default_props(kind, variant)
    props.update(extra)
    return {"id": "c1", "type": "component", "x": 20, "y": 30, "w": w, "h": h, "props": props}


def sizes(kind, variant=None):
    spec = comp.COMPONENTS[kind]
    vmin = (((spec.get("min_by_variant") or {}).get(variant)) if variant else None) or spec["min_size"]
    return [tuple(vmin), tuple(spec["default_size"]), (400, 300)]


class RegistryTests(unittest.TestCase):
    def test_all_kinds_registered(self):
        self.assertEqual(sorted(comp.COMPONENTS), sorted(KINDS))
        for kind, spec in comp.COMPONENTS.items():
            self.assertTrue(spec["label"])
            self.assertTrue(spec["category"])
            self.assertTrue(2 <= len(spec["variants"]) <= (6 if kind in ("metric", "clock_date") else 4), kind)
            for k in ("default_size", "min_size", "props"):
                self.assertIn(k, spec)
            self.assertGreaterEqual(spec["default_size"][0], spec["min_size"][0])
            self.assertGreaterEqual(spec["default_size"][1], spec["min_size"][1])
            for v, vmin in (spec.get("min_by_variant") or {}).items():
                self.assertIn(v, [x[0] for x in spec["variants"]])
                self.assertGreaterEqual(vmin[0], spec["min_size"][0])
                self.assertGreaterEqual(vmin[1], spec["min_size"][1])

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
                for w, h in sizes(kind, vid):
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
        badge = comp.expand_component(comp_el("token_total", "panel", 188, 72, show_badge=True), CTX)
        no_badge = comp.expand_component(comp_el("token_total", "panel", 188, 72, show_badge=False), CTX)
        self.assertEqual([(k["type"], k["props"]["panel"]) for k in badge], [("classic", "tokens")])
        self.assertFalse(badge[0]["props"]["hide_badge"])
        self.assertTrue(no_badge[0]["props"]["hide_badge"])
        # 经典面板的固件像素能力与原 token_panel 完全一致
        direct = {"id": "d", "type": "classic", "x": 20, "y": 30, "w": 188, "h": 72,
                  "props": {"panel": "tokens", "hide_badge": False}}
        a = studio_render.render_layout([comp_el("token_total", "panel", 188, 72, show_badge=True)], CTX)
        b = studio_render.render_layout([direct], CTX)
        self.assertEqual(a.to_planes(), b.to_planes())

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
                    {"kind": "quota_list", "provider": ["x"]},
                    {"kind": "clock_date", "title": 12, "text": None},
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
                                  "props": {"kind": "quota_list", "provider": "codex", "variant": "bars"}}, set())
        self.assertEqual(e["props"]["provider"], "codex")
        self.assertGreaterEqual(e["w"], comp.COMPONENTS["quota_list"]["min_size"][0])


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


class SizeBoundaryTests(unittest.TestCase):
    """极小/超宽/超高尺寸不抛异常，子元素永远在框内（新组件尤其要能优雅降级）。"""

    def test_extreme_sizes(self):
        ctx = fixed_ctx()
        for kind in KINDS:
            spec = comp.COMPONENTS[kind]
            for vid, _ in spec["variants"]:
                vmin = ((spec.get("min_by_variant") or {}).get(vid)) or spec["min_size"]
                for w, h in ((1, 1), (4, 4), (16, 8), (40, 20), (vmin[0], 300), (400, vmin[1]), (400, 300)):
                    el = comp_el(kind, vid, w, h)
                    kids = comp.expand_component(el, ctx)
                    for k in kids:
                        tag = (kind, vid, w, h, k["type"])
                        self.assertGreaterEqual(k["x"], el["x"], tag)
                        self.assertGreaterEqual(k["y"], el["y"], tag)
                        self.assertLessEqual(k["x"] + k["w"], el["x"] + w, tag)
                        self.assertLessEqual(k["y"] + k["h"], el["y"] + h, tag)
                        self.assertGreaterEqual(k["w"], 1, tag)
                        self.assertGreaterEqual(k["h"], 1, tag)


FIXED_NOW = _dt.datetime(2026, 12, 9, 12, 0, tzinfo=_dt.timezone(_dt.timedelta(hours=10, minutes=30)))


def fixed_ctx():
    """固定数据上下文：只用手写的 now + studio_data 的确定性样例（不读本机遥测/配置）。"""
    return {"now": FIXED_NOW,
            "weather": sd.sample_rich_weather("Shanghai", FIXED_NOW),
            "harnesses": sd.sample_hub_analytics(FIXED_NOW)["harnesses"]}


def _planes_hash(cv) -> str:
    black, red = cv.to_planes()
    return hashlib.sha256(black + red).hexdigest()


# 合并前（旧组件实现）在同一固定数据上下文下的渲染像素哈希，用来证明迁移后的合并组件逐像素一致。
LEGACY_HASHES = {
    "token_total/hero": "dd901f9eba51c4ffaf9a14d177159a0938e73c95038a6397205837b3632ab233",
    "token_total/compact": "6f3a0412c9db6fe9fd6336ddb4e85aaf72c4ab9be9bd6f9d4df1f39916273814",
    "token_total/ring": "87c79f42d0f00f9e100705a56b3a505816f2380bc52d97eeb5e5fee91c2b3d51",
    "quota_list/bars": "5368c92f71abecfcd36c0836106cfe2107cc30f1f27c820d44e36877405b8f0e",
    "quota_list/rings": "cc7472b19f7a673a102ee9cc0d32f44e897963da6452f3fdee482d843fb8fe3c",
    "quota_list/table": "ee791929bb0b80556a87b2e4c57bbe9bc839af2c4e68296edcb4c42a4bd45b26",
    "quota_single/rings": "6c0581ee3089b484a61177da9fb7e5ef995bc6b3003013d5c76bbcf94907ec37",
    "quota_single/bars": "636501766146d515583fd71330d16c5a425dda8668c674fed76cd13a648ca274",
    "weather_12h/curve": "e05ed5fd22bb4aa83950e4a448fdd6700fdfe021e0d19e2e0f660f8e1b2ecfd1",
    "weather_12h/rain": "a44043d1d3cb10b758870095997763d21203c862af0cfa855cef87b90a6d98c9",
    "weather_12h/area": "fa56431908eec49a887b4c47c9a3f906bfd5facc04fcb7efd6dab40528fb4667",
    "clock_date/date": "b2539e7771a7f43a93a9ff4922ca98eefe765993364b066a94cb2123690ee488",
    "clock_date/time": "52b36f130368be30a19088015e342f9ea133100d3f27120191a2d59041b710dc",
    "clock_date/line": "cbe6a3020367d0ad887dc0a2eb454d07de41f04b72b66387f9f2bdd71b5d6459",
    "countdown/days": "641317e9fc0d68a33389da6857ac19f4629848567c9b0808475a4f5e3479c715",
    "countdown/slogan": "bdbc7fdc22b30ca0d9ab4e55d8c7f774ba2103404a27be11e9daa634c0851d0d",
    "countdown/both": "a5d17524ebae7a0f7dd41d7bfe8b0eb29a19ba881cfef9ef6828e3dff55ecf91",
}

# 旧 id + 选项 -> 旧实现几何（用于像素对比）。token_panel 的经典面板像素单独在 ExpandTests 里对比。
LEGACY_CASES = {
    "token_total/hero": ("token_total", "hero", 188, 88, {}),
    "token_total/compact": ("token_total", "compact", 188, 88, {}),
    "token_total/ring": ("token_total", "ring", 188, 88, {}),
    "quota_list/bars": ("quota_list", "bars", 188, 150, {"max_rows": 4}),
    "quota_list/rings": ("quota_list", "rings", 188, 150, {"max_rows": 4}),
    "quota_list/table": ("quota_list", "table", 188, 150, {"max_rows": 4}),
    "quota_single/rings": ("quota_single", "rings", 140, 104, {"provider": "claude"}),
    "quota_single/bars": ("quota_single", "bars", 140, 104, {"provider": "claude"}),
    "weather_12h/curve": ("weather_12h", "curve", 184, 76, {}),
    "weather_12h/rain": ("weather_12h", "rain", 184, 76, {}),
    "weather_12h/area": ("weather_12h", "area", 184, 76, {}),
    "clock_date/date": ("clock_date", "date", 120, 72, {}),
    "clock_date/time": ("clock_date", "time", 120, 72, {}),
    "clock_date/line": ("clock_date", "line", 120, 72, {}),
    "countdown/days": ("countdown", "days", 120, 72, {}),
    "countdown/slogan": ("countdown", "slogan", 120, 72, {}),
    "countdown/both": ("countdown", "both", 120, 72, {}),
}


class MergedComponentTests(unittest.TestCase):
    """合并组件：旧 ID 迁移后与旧实现逐像素一致（固定数据上下文），且旧显示能力都还在。"""

    @classmethod
    def setUpClass(cls):
        cls.ctx = fixed_ctx()

    def test_legacy_pixels_unchanged(self):
        for key, (kind, variant, w, h, extra) in LEGACY_CASES.items():
            raw = {"id": "c1", "type": "component", "x": 20, "y": 30, "w": w, "h": h,
                   "props": {"kind": kind, "variant": variant, **extra}}
            e = sm.normalize_element(raw, set())
            self.assertIsNotNone(e, key)
            got = _planes_hash(studio_render.render_layout([e], self.ctx))
            self.assertEqual(got, LEGACY_HASHES[key], key)

    def test_token_total_covers_panel(self):
        spec = comp.COMPONENTS["token_total"]
        ids = [v for v, _ in spec["variants"]]
        for v in ("hero", "compact", "ring", "panel"):
            self.assertIn(v, ids)
        schema = {i["key"]: i for i in comp.component_prop_schema("token_total")}
        self.assertIn("show_total", schema)
        self.assertEqual(schema["show_badge"]["when"], {"key": "variant", "in": ["panel"]})
        self.assertEqual(comp.normalize_component_props(
            {"kind": "token_total", "variant": "panel", "show_badge": False})["show_badge"], False)
        # 面板样式需要完整 188x72（变体最小尺寸）
        self.assertEqual(sm.component_min_size({"kind": "token_total", "variant": "panel"}), (188, 72))
        self.assertEqual(sm.component_min_size({"kind": "token_total", "variant": "compact"}),
                         tuple(spec["min_size"]))

    def test_quota_list_covers_single(self):
        spec = comp.COMPONENTS["quota_list"]
        self.assertEqual([v for v, _ in spec["variants"]], ["bars", "rings", "table"])
        self.assertNotIn("quota_single", comp.COMPONENTS)
        opts = next(i for i in comp.component_prop_schema("quota_list") if i["key"] == "provider")["options"]
        self.assertEqual(opts[0], ("all", "全部厂商"))
        for k, _n in comp._PROVIDERS:  # noqa: SLF001
            self.assertIn((k, _n), opts)
        kids = comp.expand_component(comp_el("quota_list", "rings", 140, 104, provider="claude"), self.ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("Claude", texts)
        self.assertNotIn("Codex", texts)          # 单家视图只画这一家
        kids = comp.expand_component(comp_el("quota_list", "bars", 188, 150, provider="all"), self.ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("Claude", texts)
        self.assertIn("Codex", texts)

    def test_clock_date_covers_countdown(self):
        ids = [v for v, _ in comp.COMPONENTS["clock_date"]["variants"]]
        for v in ("date", "time", "line", "days", "slogan", "both"):
            self.assertIn(v, ids)
        self.assertNotIn("countdown", comp.COMPONENTS)
        schema = {i["key"]: i for i in comp.component_prop_schema("clock_date")}
        self.assertEqual(schema["title"]["when"], {"key": "variant", "in": ["days", "both"]})
        self.assertEqual(schema["text"]["when"], {"key": "variant", "in": ["slogan", "both"]})
        kids = comp.expand_component(comp_el("clock_date", "days", 120, 72, title="春节"), self.ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("春节", texts)

    def test_weather_hourly_covers_12h_and_rain(self):
        ids = [v for v, _ in comp.COMPONENTS["weather_hourly"]["variants"]]
        for v in ("overlay", "curve", "rain", "area"):
            self.assertIn(v, ids)
        self.assertNotIn("weather_12h", comp.COMPONENTS)
        self.assertEqual([v for v, _ in comp.COMPONENTS["weather_now"]["variants"]], ["hero", "line"])
        kids = comp.expand_component(comp_el("weather_hourly", "overlay", 182, 112), self.ctx)
        chart = next(k for k in kids if k["type"] == "chart")
        self.assertEqual((chart["props"]["kind"], chart["props"]["field"], chart["props"]["field2"]),
                         ("overlay", "wx.hourly_temp_12h", "wx.hourly_rain_12h"))


class MigrationTests(unittest.TestCase):
    OLD = [
        ({"kind": "token_panel", "variant": "classic"}, "token_total", "panel", {"show_badge": True}),
        ({"kind": "token_panel", "variant": "no_badge"}, "token_total", "panel", {"show_badge": False}),
        ({"kind": "quota_single", "variant": "rings", "provider": "claude"}, "quota_list", "rings",
         {"provider": "claude"}),
        ({"kind": "quota_single", "variant": "bars", "provider": "codex"}, "quota_list", "bars",
         {"provider": "codex"}),
        ({"kind": "countdown", "variant": "days"}, "clock_date", "days", {}),
        ({"kind": "countdown", "variant": "slogan"}, "clock_date", "slogan", {}),
        ({"kind": "countdown", "variant": "both"}, "clock_date", "both", {}),
        ({"kind": "weather_12h", "variant": "curve"}, "weather_hourly", "curve", {}),
        ({"kind": "weather_12h", "variant": "rain"}, "weather_hourly", "rain", {}),
        ({"kind": "weather_12h", "variant": "area"}, "weather_hourly", "area", {}),
        ({"kind": "weather_now", "variant": "rain"}, "weather_hourly", "overlay", {}),
    ]

    def test_each_old_id_maps_and_is_idempotent(self):
        for old, kind, variant, extra in self.OLD:
            raw = {"id": "e1", "type": "component", "x": 8, "y": 8, "w": 180, "h": 80, "props": dict(old)}
            e = sm.normalize_element(copy.deepcopy(raw), set())
            self.assertEqual((e["props"]["kind"], e["props"]["variant"]), (kind, variant), old)
            for k, v in extra.items():
                self.assertEqual(e["props"][k], v, (old, k))
            again = sm.normalize_element(copy.deepcopy(e), set())
            self.assertEqual(again["props"], e["props"], old)

    def test_migrates_layouts_and_library_without_losing_geometry(self):
        old_el = {"id": "e9", "type": "component", "x": 12, "y": 34, "w": 188, "h": 72,
                  "props": {"kind": "token_panel", "variant": "no_badge"}}
        raw = {"version": 4, "layouts": {"main": {"name": "旧", "elements": [copy.deepcopy(old_el)]}},
               "library": [{"id": "c1", "name": "卡", "elements": [copy.deepcopy(old_el)]}]}
        cfg = sm.normalize_studio_config(raw)
        lay = cfg["layouts"]["main"]["elements"][0]
        card = cfg["library"][0]["elements"][0]
        for e in (lay, card):
            self.assertEqual((e["props"]["kind"], e["props"]["variant"], e["props"]["show_badge"]),
                             ("token_total", "panel", False))
            self.assertEqual((e["x"], e["y"], e["w"], e["h"]), (12, 34, 188, 72))
        self.assertEqual(sm.normalize_studio_config(copy.deepcopy(cfg)), cfg)

    def test_real_host_config_migrates_readonly(self):
        import json
        path = HOST / "config.json"
        if not path.is_file():
            self.skipTest("no config.json")
        before = path.read_bytes()
        st = (json.loads(before).get("v2") or {}).get("studio")
        if not isinstance(st, dict) or not st:
            self.skipTest("no studio config")
        cfg = sm.normalize_studio_config(st)
        self.assertEqual(path.read_bytes(), before)          # 只读验证，绝不改写
        self.assertEqual(sm.normalize_studio_config(copy.deepcopy(cfg)), cfg)
        old_kinds, new_kinds = [], []
        for lid, lay in st.get("layouts", {}).items():
            for e in lay.get("elements", []):
                if isinstance(e, dict) and e.get("type") == "component":
                    old_kinds.append((e.get("props") or {}).get("kind"))
        new_els = [e for lay in cfg["layouts"].values() for e in lay["elements"]]
        new_kinds = [(e.get("props") or {}).get("kind") for e in new_els if e["type"] == "component"]
        self.assertEqual(len(old_kinds), len(new_kinds))
        for bad in ("token_panel", "quota_single", "countdown", "weather_12h"):
            self.assertNotIn(bad, new_kinds)
        if "token_panel" in old_kinds:
            panel = next(e for e in new_els if (e.get("props") or {}).get("kind") == "token_total"
                         and (e.get("props") or {}).get("variant") == "panel")
            self.assertIs(panel["props"]["show_badge"], False)   # 原 no_badge


class WeatherComponentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ctx = fixed_ctx()

    def test_sparse_weather_degrades_without_inventing(self):
        ctx = {"now": FIXED_NOW, "weather": {"place": "Test"}}
        for kind in ("weather_now", "weather_hourly", "weather_header", "weather_updated",
                     "weather_cond_tag", "weather_alert", "weather_range", "weather_metrics", "weather_daily"):
            for v, _ in comp.COMPONENTS[kind]["variants"]:
                for w, h in sizes(kind, v):
                    el = comp_el(kind, v, w, h)
                    kids = comp.expand_component(el, ctx)
                    self.assertTrue(kids, (kind, v, w, h))
                    texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
                    self.assertNotIn("CLEAR", texts, (kind, v))
                    for k in kids:
                        norm = sm.normalize_element(copy.deepcopy(k), set())
                        self.assertIsNotNone(norm, (kind, v, k["type"]))

    def test_overlay_renders_line_and_rain(self):
        el = comp_el("weather_hourly", "overlay", 182, 112)
        cv = studio_render.render_layout([el], self.ctx)
        self.assertIsNotNone(cv.black.getbbox())
        self.assertIsNotNone(cv.red.getbbox())          # 红色降雨柱
        kids = comp.expand_component(el, self.ctx)
        chart = next(k for k in kids if k["type"] == "chart")
        self.assertEqual(chart["props"]["labels"], "all")

    def test_weather_data_fields(self):
        self.assertEqual(sd.resolve_field(self.ctx, "wx.updated_time").value, "12:00")
        self.assertEqual(sd.resolve_field(self.ctx, "wx.updated_date").value, "12-09")
        self.assertEqual(sd.resolve_field(self.ctx, "wx.weekday").value, "WED")
        d3 = sd.resolve_field(self.ctx, "wx.daily_3d")
        self.assertEqual([pt["label"] for pt in d3.series], ["WED", "THU", "FRI"])
        self.assertIn("未来3日", d3.sub)

    def test_daily_rows(self):
        kids = comp.expand_component(comp_el("weather_daily", "rows", 184, 132), self.ctx)
        names = [k["props"]["text"] for k in kids if k["type"] == "text" and k["props"].get("font") == "helvB12"]
        self.assertEqual(names, ["WED", "THU", "FRI"])
        self.assertEqual(sum(1 for k in kids if k["type"] == "icon" and k["props"]["name"] != "drop"), 3)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("82%", texts)
        self.assertIn("25°", texts)
        self.assertIn("16°", texts)
        # 天数选项生效
        kids = comp.expand_component(comp_el("weather_daily", "rows", 184, 132, days=2), self.ctx)
        names = [k["props"]["text"] for k in kids if k["type"] == "text" and k["props"].get("font") == "helvB12"]
        self.assertEqual(names, ["WED", "THU"])

    def test_metrics_cover_all_indicators(self):
        for variant in ("rows", "grid"):
            kids = comp.expand_component(comp_el("weather_metrics", variant, 188, 150), self.ctx)
            texts = [studio_render.resolve_template(k["props"]["text"], self.ctx)[0]
                     for k in kids if k["type"] == "text"]
            for lab in ("RAIN CHANCE", "HUMIDITY", "WIND", "UV", "PRESSURE", "SUNRISE / SET"):
                self.assertIn(lab, texts, (variant, lab))
            self.assertIn("62%", texts, variant)        # 湿度
            self.assertIn("14 km/h", texts, variant)    # 风速
            self.assertIn("1014 hPa", texts, variant)   # 气压
            self.assertIn("06:28 / 17:14", texts, variant)  # 日出 / 日落

    def test_range_marks_now(self):
        kids = comp.expand_component(comp_el("weather_range", "bar", 184, 52), self.ctx)
        self.assertTrue(any(k["type"] == "icon" and k["props"]["name"] == "tri_down" for k in kids))
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("16°", texts)
        self.assertIn("25°", texts)
        self.assertIn("NOW 24°", texts)
        self.assertEqual(sum(1 for k in kids if k["type"] == "rect"), 2)  # 底轨 + 已填充到 NOW

    def test_header_updated_and_tag(self):
        kids = comp.expand_component(comp_el("weather_header", "full", 188, 24), self.ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("SHANGHAI", texts)
        self.assertIn("12-09", texts)
        self.assertIn("WED", texts)
        kids = comp.expand_component(comp_el("weather_updated", "line", 188, 20), self.ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("UPD 12:00", texts)
        kids = comp.expand_component(comp_el("weather_cond_tag", "solid", 160, 24), self.ctx)
        rect = next(k for k in kids if k["type"] == "rect")
        tag = next(k for k in kids if k["type"] == "text" and k["props"].get("color") == "white")
        self.assertEqual((rect["props"]["fill"], tag["props"]["text"]), ("black", "PARTLY CLOUDY"))
        self.assertTrue(any("FEELS 23" in k["props"]["text"] for k in kids if k["type"] == "text"))

    def test_alert_severity_is_red(self):
        ctx = dict(self.ctx)
        wx = dict(ctx["weather"])
        wx["code"] = 95
        ctx["weather"] = wx
        kids = comp.expand_component(comp_el("weather_alert", "dot", 160, 22), ctx)
        dot = next(k for k in kids if k["type"] == "rect")
        self.assertEqual(dot["props"]["fill"], "red")
        texts = [k for k in kids if k["type"] == "text"]
        self.assertTrue(texts and all(k["props"]["color"] == "red" for k in texts))
        self.assertIn("雷暴预警", texts[0]["props"]["text"])

    def test_updated_and_header_use_weather_time(self):
        ctx = dict(self.ctx)
        wx = dict(ctx["weather"])
        wx.pop("time", None)
        ctx["weather"] = wx
        kids = comp.expand_component(comp_el("weather_updated", "line", 188, 20), ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertIn("UPD --", texts)
        kids = comp.expand_component(comp_el("weather_header", "full", 188, 24), ctx)
        texts = [k["props"]["text"] for k in kids if k["type"] == "text"]
        self.assertNotIn("12-09", texts)                      # 缺更新时间就不画日期
        self.assertIn("SHANGHAI", texts)


class NeededSettingsTests(unittest.TestCase):
    """侧栏「画布」页按推送布局内容显示哪些全局数据设置。"""

    def _el(self, typ, **props):
        return {"id": "e", "type": typ, "x": 0, "y": 0, "w": 50, "h": 50, "props": props}

    def test_empty_and_plain_elements_need_nothing(self):
        self.assertEqual(comp.needed_settings([]), frozenset())
        self.assertEqual(comp.needed_settings(None), frozenset())
        self.assertEqual(comp.needed_settings([self._el("rect"), self._el("text", text="你好 {time.clock}")]),
                         frozenset())
        self.assertEqual(comp.needed_settings([comp_el("clock_date", "full", 190, 60)]), frozenset())

    def test_components(self):
        n = comp.needed_settings
        self.assertEqual(n([comp_el("models", "list", 188, 100)]), {"models_view", "speed_window"})
        self.assertEqual(n([comp_el("models", "list", 188, 100, metric="share")]), frozenset())
        self.assertEqual(n([comp_el("models", "list", 188, 100, metric="speed")]), frozenset())
        self.assertEqual(n([comp_el("token_total", "panel", 190, 80)]), {"primary"})
        self.assertEqual(n([comp_el("quota_list", "list", 190, 80)]), {"quota_providers"})
        self.assertEqual(n([comp_el("activity", "heat", 190, 90)]), {"calendar"})

    def test_classic_panels(self):
        n = comp.needed_settings
        self.assertEqual(n([self._el("classic", panel="tokens")]), {"primary"})
        self.assertEqual(n([self._el("classic", panel="quota")]), {"quota_providers"})
        self.assertEqual(n([self._el("classic", panel="activity")]), {"calendar"})
        self.assertEqual(n([self._el("classic", panel="status")]), frozenset())
        self.assertEqual(n([self._el("classic", panel="full")]), set(comp.SETTING_KEYS))

    def test_field_bindings(self):
        n = comp.needed_settings
        self.assertEqual(n([comp_el("metric", "number", 150, 72, field="tm.primary_cost")]), {"primary"})
        self.assertEqual(n([comp_el("metric", "number", 150, 72, field="cache.hit_pct")]), {"primary"})
        self.assertEqual(n([comp_el("metric", "number", 150, 72, field="quota.Claude.5h_left")]), frozenset())
        self.assertEqual(n([self._el("bar", field="roi.multiplier")]), {"primary"})
        self.assertEqual(n([self._el("chart", field="tm.heat")]), {"calendar"})
        self.assertEqual(n([self._el("text", text="{tm.primary_label} {tm.primary_full|sub}")]), {"primary"})
        self.assertEqual(n([self._el("text", text="{{tm.primary_label}}")]), frozenset())   # 转义的花括号是字面文字

    def test_union_and_garbage(self):
        els = [comp_el("models", "list", 188, 100), comp_el("token_total", "panel", 190, 80),
               "垃圾", None, {"type": "component", "props": "x"}]
        self.assertEqual(comp.needed_settings(els), {"models_view", "speed_window", "primary"})

    def test_all_declared_keys_are_valid(self):
        known = set(comp.SETTING_KEYS)
        for need in [*comp.CLASSIC_SETTINGS.values(), *comp.FIELD_SETTINGS.values()]:
            self.assertLessEqual(set(need), known)
        for kind, need in comp.COMPONENT_SETTINGS.items():
            self.assertIn(kind, comp.COMPONENTS)
            self.assertLessEqual(set(need(comp.component_default_props(kind)) if callable(need) else need), known)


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
