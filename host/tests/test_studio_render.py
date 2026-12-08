"""studio_render 的单元测试：模板、各元素渲染、裁剪、容错、确定性、打包大小、component 展开。"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

HOST = Path(__file__).resolve().parents[1]
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))

import studio_canvas  # noqa: E402
import studio_render  # noqa: E402

CTX = studio_canvas.build_studio_data_context({}, {})


def el(typ: str, x: int, y: int, w: int, h: int, eid: str = "e1", **props):
    return {"id": eid, "type": typ, "x": x, "y": y, "w": w, "h": h, "hidden": False, "locked": False,
            "group": None, "name": "", "props": props}


SAMPLES = [
    el("text", 20, 20, 100, 20, text="Token {tm.today_tokens}", size=14),
    el("rect", 20, 20, 60, 40, fill="dither", radius=6, dash="dashed"),
    el("line", 20, 20, 80, 1),
    el("bar", 20, 20, 100, 10, field="quota.Claude.5h_left"),
    el("bar", 20, 20, 12, 60, value=50, direction="v", style="segments"),
    el("ring", 20, 20, 64, 64),
    el("ring", 20, 20, 64, 64, sweep=270, track="outline"),
    el("chart", 20, 20, 160, 60, kind="line"),
    el("chart", 20, 20, 160, 60, kind="area"),
    el("chart", 20, 20, 160, 60, kind="bars"),
    el("chart", 20, 20, 160, 60, kind="dots"),
    el("chart", 20, 20, 160, 70, kind="heat"),
    el("icon", 20, 20, 24, 24, name="weather"),
    el("icon", 20, 20, 32, 32, name="battery"),
    el("image", 20, 20, 100, 80),
    el("list", 20, 20, 180, 80, source="todo"),
    el("list", 20, 20, 180, 80, source="quota"),
    el("list", 20, 20, 180, 80, source="series:tm.models_series"),
]


def ink_bbox(cv):
    from PIL import ImageChops
    merged = ImageChops.logical_or(cv.black, cv.red)
    return merged.getbbox()


class TemplateTests(unittest.TestCase):
    def test_plain_and_unknown(self):
        self.assertEqual(studio_render.resolve_template("hello", CTX), ("hello", False))
        self.assertEqual(studio_render.resolve_template("{no.such.field}", CTX)[0], "--")
        self.assertEqual(studio_render.resolve_template("a{}b", CTX)[0], "a--b")

    def test_escape(self):
        self.assertEqual(studio_render.resolve_template("{{x}} {{", CTX)[0], "{x} {")
        self.assertEqual(studio_render.resolve_template("open {", CTX)[0], "open {")

    def test_modifiers(self):
        fid = "quota.Claude.5h_left"
        rf = studio_render.studio_data.resolve_field(CTX, fid, {})
        self.assertEqual(studio_render.resolve_template("{%s}" % fid, CTX)[0], rf.value)
        self.assertEqual(studio_render.resolve_template("{%s|sub}" % fid, CTX)[0], rf.sub)
        self.assertEqual(studio_render.resolve_template("{%s|label}" % fid, CTX)[0], rf.label)
        pct = studio_render.resolve_template("{%s|pct}%%" % fid, CTX)[0]
        self.assertEqual(pct, f"{int(round(rf.pct))}%")
        self.assertEqual(studio_render.resolve_template("{tm.today_tokens|pct}", CTX)[0], "--")

    def test_alert_flag(self):
        ctx = {"quota": {"p": [{"n": "Claude", "i": [{"l": "5h", "left": 3, "rst": "1h"}]}]}}
        _, alert = studio_render.resolve_template("{quota.Claude.5h_left}", ctx)
        _, none = studio_render.resolve_template("plain", ctx)
        self.assertFalse(none)
        self.assertIsInstance(alert, bool)


class ElementTests(unittest.TestCase):
    def test_each_element_draws_and_stays_in_box(self):
        for e in SAMPLES:
            with self.subTest(type=e["type"], props=e["props"]):
                # 把元素放在 (100, 100)，周围留白，检查墨点不越过自己的框
                e2 = dict(e, x=100, y=100)
                cv = studio_render.render_layout([e2], CTX)
                bbox = ink_bbox(cv)
                self.assertIsNotNone(bbox, "元素什么都没画")
                x0, y0, x1, y1 = bbox
                self.assertGreaterEqual(x0, 100)
                self.assertGreaterEqual(y0, 100)
                self.assertLessEqual(x1, 100 + e["w"])
                self.assertLessEqual(y1, 100 + e["h"])

    def test_clip_when_partly_offscreen(self):
        cv = studio_render.render_layout([el("rect", -20, -20, 60, 60, fill="black")], CTX)
        self.assertEqual(ink_bbox(cv), (0, 0, 40, 40))
        cv = studio_render.render_layout([el("rect", 380, 280, 60, 60, fill="red")], CTX)
        self.assertEqual(ink_bbox(cv), (380, 280, 400, 300))

    def test_hidden_skipped(self):
        e = el("rect", 10, 10, 30, 30, fill="black")
        e["hidden"] = True
        self.assertIsNone(ink_bbox(studio_render.render_layout([e], CTX)))

    def test_bad_element_does_not_break_others(self):
        good = el("rect", 10, 10, 30, 30, eid="g", fill="black")
        bad = el("bar", 100, 10, 50, 10, eid="b", field="quota.Claude.5h_left")
        def boom(*args, **kwargs):
            raise RuntimeError("boom")

        with mock.patch.dict(studio_render._DRAWERS, {"bar": boom}):
            cv = studio_render.render_layout([bad, good, "garbage", {"type": "rect"}], CTX)
        # good 完整画出，bad 的框里有一个红色 ×
        self.assertEqual(cv.black.crop((10, 10, 40, 40)).getbbox(), (0, 0, 30, 30))
        self.assertIsNotNone(cv.red.crop((100, 10, 150, 20)).getbbox())

    def test_bar_fill_proportional(self):
        cv = studio_render.render_layout([el("bar", 0, 0, 102, 8, value=50, field="", track="none", color="black")], CTX)
        self.assertEqual(cv.black.getbbox(), (0, 0, 51, 8))
        cv = studio_render.render_layout([el("bar", 0, 0, 100, 8, value=30, field="", invert=True, track="none")], CTX)
        self.assertEqual(cv.black.getbbox(), (0, 0, 70, 8))

    def test_bar_auto_color_alert(self):
        ctx = {"quota": {"p": [{"n": "Claude", "i": [{"l": "5h", "left": 2, "rst": "1h"}]}]}}
        cv = studio_render.render_layout([el("bar", 0, 0, 100, 8, field="quota.Claude.5h_left", track="none")], ctx)
        if studio_render._resolve(ctx, "quota.Claude.5h_left").is_alert:
            self.assertIsNotNone(cv.red.getbbox())

    def test_ring_progress_monotonic(self):
        def count(v):
            cv = studio_render.render_layout([el("ring", 0, 0, 64, 64, field="", value=v, track="none", center="")], CTX)
            return sum(cv.black.crop((0, 0, 64, 64)).tobytes().count(b"\xff") for _ in (0,)) and \
                sum(bin(b).count("1") for b in cv.black.tobytes())
        c0, c50, c100 = count(0), count(50), count(100)
        self.assertEqual(c0, 0)
        self.assertTrue(c0 < c50 < c100)

    def test_ring_symmetric_full(self):
        cv = studio_render.render_layout([el("ring", 0, 0, 40, 40, field="", value=100, track="none", center="", color="black")], CTX)
        img = cv.black.crop((0, 0, 40, 40))
        from PIL import ImageOps
        self.assertEqual(img.tobytes(), ImageOps.mirror(img).tobytes())

    def test_icons_all_draw(self):
        names = ["weather", "sun", "cloud", "rain", "snow", "storm", "fog", "battery", "bolt", "check", "box",
                 "star", "dot", "arrow_up", "arrow_down", "clock", "calendar", "flame"]
        for n in names:
            for size in (16, 24, 48):
                with self.subTest(name=n, size=size):
                    cv = studio_render.render_layout([el("icon", 0, 0, size, size, name=n)], CTX)
                    self.assertIsNotNone(ink_bbox(cv))

    def test_weather_icon_follows_code(self):
        def render(code):
            ctx = dict(CTX, weather={"code": code})
            return studio_render.render_layout([el("icon", 0, 0, 32, 32, name="weather")], ctx).to_planes()
        self.assertNotEqual(render(0), render(61))
        self.assertNotEqual(render(61), render(95))

    def test_list_respects_max_items(self):
        e1 = el("list", 0, 0, 180, 100, source="todo", max_items=1, row_h=18)
        e4 = el("list", 0, 0, 180, 100, source="todo", max_items=4, row_h=18)
        b1 = studio_render.render_layout([e1], CTX)
        b4 = studio_render.render_layout([e4], CTX)
        self.assertLessEqual(ink_bbox(b1)[3], 18)
        self.assertGreater(ink_bbox(b4)[3], 36)

    def test_chart_empty_series_ok(self):
        cv = studio_render.render_layout([el("chart", 0, 0, 100, 50, field="no.such")], CTX)
        self.assertIsNotNone(ink_bbox(cv))

    def test_text_fit_shrink_reduces_size(self):
        txt = "Shrink me please, this is long"
        shrink = studio_render.render_layout([el("text", 0, 0, 100, 40, text=txt, size=24, fit="shrink")], CTX)
        clip = studio_render.render_layout([el("text", 0, 0, 100, 40, text=txt, size=24, fit="clip")], CTX)
        hs = ink_bbox(shrink)
        hc = ink_bbox(clip)
        self.assertLess(hs[3] - hs[1], hc[3] - hc[1])
        self.assertLessEqual(hs[2], 100)
        self.assertLessEqual(hc[2], 100)

    def test_text_valign_middle_centers_glyphs(self):
        cv = studio_render.render_layout([el("text", 0, 0, 80, 40, text="HHH", size=14, valign="middle")], CTX)
        x0, y0, x1, y1 = ink_bbox(cv)
        self.assertLessEqual(abs(y0 - (40 - y1)), 1)

    def test_text_wrap_multiline(self):
        cv = studio_render.render_layout(
            [el("text", 0, 0, 60, 80, text="aaa bbb ccc ddd eee fff ggg", size=12, wrap=True)], CTX)
        self.assertGreater(ink_bbox(cv)[3], 20)
        self.assertLessEqual(ink_bbox(cv)[2], 60)

    def test_rect_stroke_inside_box(self):
        cv = studio_render.render_layout([el("rect", 10, 10, 30, 20, stroke_w=3, radius=5)], CTX)
        self.assertEqual(ink_bbox(cv), (10, 10, 40, 30))

    def test_line_vertical(self):
        cv = studio_render.render_layout([el("line", 10, 10, 1, 40)], CTX)
        self.assertEqual(ink_bbox(cv), (10, 10, 11, 50))

    def test_classic_tokens_can_hide_badge(self):
        from PIL import Image, ImageDraw
        black = Image.new("1", (188, 72), 0)
        d = ImageDraw.Draw(black)
        d.rectangle((0, 54, 45, 67), fill=1)       # 内置 TODAY/TOTAL 角标
        d.rectangle((150, 58, 185, 66), fill=1)    # 右侧副行
        red = Image.new("1", (188, 72), 0)
        with mock.patch("firmware_render.panel_masks", return_value=(black, red)):
            plain = studio_render.render_layout(
                [el("classic", 0, 0, 188, 72, panel="tokens", hide_badge=False)], CTX)
            clean = studio_render.render_layout(
                [el("classic", 0, 0, 188, 72, panel="tokens", hide_badge=True)], CTX)

        def ink(cv, box):
            return cv.black.crop(box).histogram()[1]

        self.assertGreater(ink(plain, (0, 54, 50, 69)), 0)
        self.assertEqual(ink(clean, (0, 54, 50, 69)), 0)
        self.assertGreater(ink(clean, (140, 54, 188, 69)), 0)   # 副行仍在


class DeterminismAndPackTests(unittest.TestCase):
    def test_deterministic(self):
        elems = [dict(e, x=(i % 3) * 130, y=(i // 3) * 48) for i, e in enumerate(SAMPLES)]
        a = studio_render.render_layout(elems, CTX).to_planes()
        b = studio_render.render_layout(elems, CTX).to_planes()
        self.assertEqual(a, b)

    def test_pack_under_32k(self):
        elems = [
            el("text", 8, 8, 200, 40, text="{tm.today_tokens}", size=40, bold=True),
            el("chart", 8, 60, 190, 70, kind="heat"),
            el("chart", 208, 60, 184, 70, kind="area"),
            el("list", 8, 140, 190, 90, source="todo"),
            el("ring", 208, 140, 80, 80),
            el("rect", 300, 140, 90, 90, fill="dither"),
        ]
        cv = studio_render.render_layout(elems, CTX)
        comp, crc = studio_canvas.pack_canvas(cv)
        self.assertLessEqual(len(comp), studio_canvas.MAX_COMPRESSED)
        self.assertIsInstance(crc, int)

    def test_preview_image(self):
        img = studio_render.render_elements_preview(SAMPLES[:2], CTX, 120, 80, scale=2)
        self.assertEqual(img.size, (240, 160))
        self.assertEqual(img.mode, "RGB")


class ComponentTests(unittest.TestCase):
    def _fake_module(self, expand):
        mod = types.ModuleType("studio_components")
        mod.expand_component = expand
        return mod

    def test_expand_and_clip(self):
        def expand(e, ctx):
            return [
                el("rect", e["x"], e["y"], 20, 10, eid="c1", fill="black"),
                el("rect", e["x"] + 30, e["y"], 200, 200, eid="c2", fill="red", stroke="none"),  # 越出组件框，应被裁掉
                {**el("rect", e["x"], e["y"] + 20, 5, 5, eid="c3", fill="black"), "hidden": True},
            ]
        comp = el("component", 50, 60, 60, 40, kind="demo")
        with mock.patch.dict(sys.modules, {"studio_components": self._fake_module(expand)}):
            cv = studio_render.render_layout([comp], CTX)
        self.assertEqual(cv.black.getbbox(), (50, 60, 70, 70))
        self.assertEqual(cv.red.getbbox(), (80, 60, 110, 100))

    def test_missing_module_placeholder(self):
        comp = el("component", 50, 60, 100, 40, kind="token_total")
        with mock.patch.dict(sys.modules, {"studio_components": None}):
            cv = studio_render.render_layout([comp], CTX)
        self.assertEqual(ink_bbox(cv), (50, 60, 150, 100))

    def test_expand_raises_placeholder(self):
        def boom(e, ctx):
            raise RuntimeError("x")
        comp = el("component", 10, 10, 100, 40, kind="bad")
        with mock.patch.dict(sys.modules, {"studio_components": self._fake_module(boom)}):
            cv = studio_render.render_layout([comp, el("rect", 200, 10, 20, 20, fill="black")], CTX)
        self.assertEqual(ink_bbox(cv), (10, 10, 220, 50))

    def test_nested_component_ignored(self):
        def expand(e, ctx):
            return [el("component", e["x"], e["y"], 10, 10, kind="inner"), el("rect", e["x"], e["y"], 8, 8, fill="black")]
        comp = el("component", 0, 0, 40, 40, kind="outer")
        with mock.patch.dict(sys.modules, {"studio_components": self._fake_module(expand)}):
            cv = studio_render.render_layout([comp], CTX)
        self.assertEqual(cv.black.getbbox(), (0, 0, 8, 8))


if __name__ == "__main__":
    unittest.main()


class RenderCacheTests(unittest.TestCase):
    """逐元素贴片缓存：和无缓存渲染逐像素一致，属性 / 数据上下文 / 画布尺寸变化都会让缓存失效。"""

    @staticmethod
    def _planes(cv):
        return cv.black.tobytes(), cv.red.tobytes()

    def _layouts(self):
        import studio_model as sm
        import studio_presets
        out = [[dict(e) for e in SAMPLES]]
        for pid, p in studio_presets.PRESETS.items():
            out.append(sm.instantiate_elements(p["elements"]))
        # 重叠 + 白墨 + 越界 + 隐藏
        out.append([el("rect", 10, 10, 80, 60, "a", fill="black"),
                    el("rect", 30, 20, 40, 20, "b", fill="white", stroke="none"),
                    el("text", 380, 280, 100, 40, "c", text="clip me", color="red"),
                    {**el("text", 0, 0, 50, 20, "d", text="hidden"), "hidden": True},
                    el("line", -10, 5, 500, 1, "e", dash="dither")])
        return out

    def test_matches_uncached_pixels(self):
        cache = studio_render.RenderCache()
        for els in self._layouts():
            ref = studio_render.render_layout(els, CTX)
            for _ in range(2):          # 第二遍全部命中
                got = studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
                self.assertEqual(self._planes(got), self._planes(ref))
        self.assertGreater(cache.hits, 0)

    def test_hits_when_unchanged_and_only_moved_element_misses(self):
        cache = studio_render.RenderCache()
        els = [el("rect", 10, 10, 50, 30, "a"), el("text", 10, 50, 80, 20, "b", text="x")]
        studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
        m0 = cache.misses
        studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
        self.assertEqual(cache.misses, m0)
        els[0] = {**els[0], "x": 40}
        studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
        self.assertEqual(cache.misses, m0 + 1)

    def test_prop_change_invalidates(self):
        cache = studio_render.RenderCache()
        a = [el("text", 10, 10, 100, 20, "a", text="one", color="black")]
        b = [el("text", 10, 10, 100, 20, "a", text="one", color="red")]
        studio_render.render_layout(a, CTX, cache=cache, ctx_key=1)
        got = studio_render.render_layout(b, CTX, cache=cache, ctx_key=1)
        self.assertEqual(self._planes(got), self._planes(studio_render.render_layout(b, CTX)))
        self.assertNotEqual(self._planes(got), self._planes(studio_render.render_layout(a, CTX)))

    def test_ctx_key_change_invalidates(self):
        cache = studio_render.RenderCache()
        els = [el("text", 10, 10, 200, 20, "a", text="{tm.today_tokens}")]
        ctx2 = dict(CTX, dash={**CTX["dash"], "main": {**CTX["dash"]["main"], "tok": "999,999"},
                               "today_tokens_raw": 999999})
        studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
        got = studio_render.render_layout(els, ctx2, cache=cache, ctx_key=2)
        self.assertEqual(self._planes(got), self._planes(studio_render.render_layout(els, ctx2)))
        # 不给 ctx_key 就不用缓存（永远正确）
        got = studio_render.render_layout(els, ctx2, cache=cache)
        self.assertEqual(self._planes(got), self._planes(studio_render.render_layout(els, ctx2)))

    def test_canvas_size_in_key(self):
        cache = studio_render.RenderCache()
        els = [el("rect", 10, 10, 50, 30, "a", fill="black"), el("line", 0, 5, 500, 1, "b")]
        for w, h in ((400, 300), (120, 50), (400, 300)):
            got = studio_render.render_layout(els, CTX, width=w, height=h, cache=cache, ctx_key=1)
            self.assertEqual((got.width, got.height), (w, h))
            ref = studio_render.render_layout(els, CTX, width=w, height=h)
            self.assertEqual(self._planes(got), self._planes(ref))

    def test_image_file_change_invalidates(self):
        import os
        import tempfile
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "a.png")
            Image.new("RGB", (20, 20), "black").save(path)
            e = el("image", 5, 5, 20, 20, "i", path=path)
            cache = studio_render.RenderCache()
            first = studio_render.render_layout([e], CTX, cache=cache, ctx_key=1)
            Image.new("RGB", (20, 20), "white").save(path)
            st = os.stat(path)
            os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
            second = studio_render.render_layout([e], CTX, cache=cache, ctx_key=1)
            self.assertEqual(self._planes(second), self._planes(studio_render.render_layout([e], CTX)))
            self.assertNotEqual(self._planes(first), self._planes(second))

    def test_lru_bound(self):
        cache = studio_render.RenderCache(max_tiles=8)
        els = [el("rect", i, i, 5, 5, f"e{i}") for i in range(20)]
        studio_render.render_layout(els, CTX, cache=cache, ctx_key=1)
        self.assertLessEqual(len(cache), 8)
