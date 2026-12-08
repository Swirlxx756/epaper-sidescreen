import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import firmware_render as fr  # noqa: E402
import studio_canvas  # noqa: E402
import studio_presets  # noqa: E402
import studio_render  # noqa: E402
from PIL import ImageChops  # noqa: E402

PANELS = [k for k in fr.CLASSIC_PANELS if k != "full"]


def _ctx():
    return studio_canvas.build_studio_data_context({})


def _box(p):
    return p["x"], p["y"], p["x"] + p["w"], p["y"] + p["h"]


class PanelsTest(unittest.TestCase):
    def test_contract(self):
        self.assertEqual(set(PANELS), {"tokens", "quota", "status", "activity", "trend", "models"})
        for k, p in fr.CLASSIC_PANELS.items():
            self.assertEqual(set(p), {"label", "x", "y", "w", "h"}, k)

    def test_inside_screen_and_no_overlap(self):
        for k, p in fr.CLASSIC_PANELS.items():
            x0, y0, x1, y1 = _box(p)
            self.assertTrue(0 <= x0 < x1 <= 400 and 0 <= y0 < y1 <= 300, k)
        for i, a in enumerate(PANELS):
            for b in PANELS[i + 1:]:
                ax0, ay0, ax1, ay1 = _box(fr.CLASSIC_PANELS[a])
                bx0, by0, bx1, by1 = _box(fr.CLASSIC_PANELS[b])
                self.assertFalse(ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1, (a, b))

    def test_no_separator_inside_panels(self):
        seps = [(199, 4, 1, 292), (6, 72, 188, 1), (6, 281, 188, 1), (206, 155, 188, 1), (206, 229, 188, 1)]
        for k in PANELS:
            px0, py0, px1, py1 = _box(fr.CLASSIC_PANELS[k])
            for x, y, w, h in seps:
                self.assertFalse(px0 < x + w and x < px1 and py0 < y + h and y < py1, (k, (x, y)))


class RenderTest(unittest.TestCase):
    def setUp(self):
        fr._cache.clear()

    @unittest.skipIf(fr.find_renderer() is None, "epaper_render.exe 未编译")
    def test_preset_matches_firmware_pixel_exact(self):
        ctx = _ctx()
        full = fr.render_dashboard(ctx)
        self.assertEqual(full.size, (400, 300))
        cv = studio_render.render_layout(studio_presets.PRESETS["classic"]["elements"], ctx)
        mine = cv.to_preview_image(paper_rgb=(255, 255, 255), black_rgb=(0, 0, 0), red_rgb=(200, 20, 20))
        diff = ImageChops.difference(full, mine).convert("L").point(lambda v: 255 if v else 0)
        self.assertIsNone(diff.getbbox())

    def test_default_preset_is_classic_first(self):
        self.assertEqual(studio_presets.DEFAULT_PRESET_ID, "classic")
        self.assertEqual(next(iter(studio_presets.PRESETS)), "classic")

    def test_missing_renderer_draws_placeholder(self):
        el = {"id": "c", "type": "classic", "x": 6, "y": 0, "w": 188, "h": 72, "props": {"panel": "tokens"}}
        with mock.patch.object(fr, "find_renderer", return_value=None):
            self.assertIsNone(fr.render_dashboard(_ctx()))
            self.assertIsNone(fr.panel_masks(_ctx(), "tokens"))
            cv = studio_render.render_layout([el], _ctx())
        self.assertIsNotNone(cv.black.getbbox())

    def test_cache_hits(self):
        ctx = _ctx()
        exe = Path("fake.exe")
        ppm = b"P6\n400 300\n255\n" + b"\xff" * (400 * 300 * 3)
        run = mock.Mock(return_value=mock.Mock(returncode=0, stdout=ppm, stderr=b""))
        with mock.patch.object(fr, "find_renderer", return_value=exe), mock.patch.object(fr.subprocess, "run", run):
            a = fr.render_dashboard(ctx)
            b = fr.render_dashboard(ctx)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(a.size, b.size)
        self.assertEqual(run.call_args.kwargs["timeout"], 5.0)

    def test_cache_bounded_and_failure_cached(self):
        exe = Path("fake.exe")
        run = mock.Mock(side_effect=OSError("boom"))
        with mock.patch.object(fr, "find_renderer", return_value=exe), mock.patch.object(fr.subprocess, "run", run):
            for i in range(12):
                self.assertIsNone(fr.render_dashboard({"dash": {"v": 1, "type": "dash", "n": i}}))
        self.assertLessEqual(len(fr._cache), 8)


if __name__ == "__main__":
    unittest.main()


class SpeedViewTest(unittest.TestCase):
    """MODELS 面板的速率视图：预览读 ctx["models_wire"]，ctx["models"] 仍是占比（studio 数据字段用）。"""

    SPEED = {"v": 2, "type": "models", "st": "ok", "view": "speed", "scope": "7D",
             "m": [["claude-opus-5-5", "153", -1], ["gpt-6.1-sol", "42.3", -1]]}

    def setUp(self):
        fr._cache.clear()

    def test_encode_input_prefers_models_wire(self):
        ctx = {"models": {"v": 2, "type": "models", "st": "ok", "scope": "TODAY", "m": [["a", "1M", 100]]},
               "models_wire": self.SPEED}
        data = fr.encode_input(ctx).decode("utf-8")
        self.assertIn('"view":"speed"', data)
        self.assertNotIn('"scope":"TODAY"', data)
        self.assertNotIn("view", fr.encode_input({"models": ctx["models"]}).decode("utf-8"))

    def test_studio_context_builds_models_wire_for_speed_view(self):
        src = mock.Mock(rows=mock.Mock(side_effect=lambda w="today": [{"model": "m1", "tps": 77.0}] if w == "week" else []))
        cfg = {"v2": {"models_view": "speed", "speed_window": "week"}}
        no_tm = mock.Mock(snapshot=lambda now: None)
        share_msg = {"v": 2, "type": "models", "st": "ok", "scope": "TODAY",
                     "m": [["m1", "1.00M", 100], ["m2", "500K", 50]]}
        with mock.patch("model_speed.shared_source", return_value=src), \
                mock.patch("studio_data.get_cached_hub_data", return_value=(None, None, None, None)), \
                mock.patch.object(studio_canvas, "_get_cached_tm_source", return_value=no_tm):
            ctx = studio_canvas.build_studio_data_context(cfg, {"models": share_msg})
            share = studio_canvas.build_studio_data_context({}, {"models": share_msg})
        self.assertEqual(ctx["models_wire"]["view"], "speed")
        # 行 = 占比视图的行（同模型同顺序）；没有速率记录的显示 "--"
        self.assertEqual((ctx["models_wire"]["scope"], ctx["models_wire"]["m"]),
                         ("7D", [["m1", "77", -1], ["m2", "--", -1]]))
        self.assertEqual([r[0] for r in ctx["models"]["m"]], ["m1", "m2"])
        self.assertNotEqual(ctx["models"].get("view"), "speed")
        self.assertNotIn("models_wire", share)

    @unittest.skipIf(fr.find_renderer() is None, "epaper_render.exe 未编译")
    def test_speed_panel_renders_differently_from_share(self):
        base = _ctx()
        share = fr.render_dashboard(base)
        spd = fr.render_dashboard({**base, "models_wire": self.SPEED})
        self.assertIsNotNone(spd)
        box = (206, 230, 400, 300)
        self.assertIsNotNone(ImageChops.difference(share.crop(box), spd.crop(box)).getbbox())
        outside = (0, 0, 400, 228)   # 其他面板不变
        self.assertIsNone(ImageChops.difference(share.crop(outside), spd.crop(outside)).getbbox())
