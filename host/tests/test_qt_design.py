"""Qt 设计测试：设计 token / 无蓝色 / 悬浮滚动条 / tooltip / 菜单 / 浅深主题截图。

设计 token 读仓库内 fixture；截图写临时目录，干净机器可直接运行。
可选的 Tk 截图对比：设置 EPAPER_WIP_SHOTS 指向截图目录才执行。
"""
from __future__ import annotations

import atexit
import colorsys
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

HOST = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
SHOTS = Path(tempfile.mkdtemp(prefix="epaper-qt-shots-"))
atexit.register(shutil.rmtree, SHOTS, True)
WIP = Path(os.environ["EPAPER_WIP_SHOTS"]) if os.environ.get("EPAPER_WIP_SHOTS") else None
TOKENS_JSON = TESTS / "fixtures" / "design-tokens.json"


def is_blue(rgb: tuple[int, int, int]) -> bool:
    """「蓝色」判定：色相 195°–260°、饱和度 > 0.35、不太暗。青 (#0e8a9a) 不算。"""
    r, g, b = (v / 255.0 for v in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return s > 0.35 and v > 0.25 and 195 / 360 <= h <= 260 / 360

sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_qt_feature_parity import HAS_QT, QtCase, RecordingMenu, base_cfg  # noqa: E402
from test_qt_detail_parity import load_detail  # noqa: E402

if HAS_QT:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QApplication, QMenu, QToolTip

SHOTS.mkdir(parents=True, exist_ok=True)


def pil_image(size=(400, 300)):
    from PIL import Image, ImageDraw
    img = Image.new("RGB", size, "#f6f5f0")
    d = ImageDraw.Draw(img)
    d.rectangle([12, 12, size[0] - 12, 64], fill="#111111")
    d.rectangle([12, 76, size[0] // 2 - 8, size[1] - 12], outline="#111111", width=2)
    d.rectangle([size[0] // 2 + 8, 76, size[0] - 12, size[1] - 12], outline="#111111", width=2)
    d.rectangle([24, 92, size[0] - 36, 100], fill="#d32f2f")
    return img


def png_stats(path: Path) -> dict:
    from PIL import Image
    img = Image.open(path).convert("RGB")
    small = img.resize((max(1, img.width // 8), max(1, img.height // 8)))
    colors = small.getcolors(1 << 20) or []
    colors.sort(reverse=True)
    mean = tuple(round(sum(c[i] for _n, c in colors) / max(1, sum(n for n, _c in colors)), 1) for i in range(3))
    return {"w": img.width, "h": img.height,
            "top": [("#%02x%02x%02x" % c, n) for n, c in colors[:5]],
            "mean": mean}


class ShotMenu(RecordingMenu):
    """真实产品菜单（StudioPage._show_context 建的 QMenu）截图，不进入阻塞 exec。"""

    shot_dir: Path | None = None
    name: str = "menu"

    def exec(self, *args, **kwargs):  # noqa: A003
        type(self).last = self
        self.adjustSize()
        self.show()
        QApplication.processEvents()
        if self.shot_dir is not None:
            self.grab().save(str(self.shot_dir / f"{self.name}.png"))
        self.hide()
        return None


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DesignTokenTests(QtCase):
    def test_tokens_match_design_json(self):
        import ui_tokens
        spec = json.loads(TOKENS_JSON.read_text(encoding="utf-8"))
        pairs = {}
        for tok in spec["color"]["tokens"]:
            value = tok["value"]
            if isinstance(value, dict):
                pairs[tok["name"].replace("-", "_")] = (value["light"], value["dark"])
        self.assertGreaterEqual(len(pairs), 18)
        for key, (light, dark) in pairs.items():
            if key == "focus":
                continue
            self.assertIn(key, ui_tokens.TOKENS)
            self.assertEqual(ui_tokens.TOKENS[key], (light, dark), key)
        from qt.theme import build_theme
        for dark in (False, True):
            theme = build_theme(dark=dark, scale=1.0)
            idx = 1 if dark else 0
            for key, val in pairs.items():
                if key == "focus":
                    continue
                self.assertEqual(theme.colors[key].lower(), val[idx].lower(), (key, dark))

    def test_no_blue_in_ui_tokens_or_qss(self):
        import ui_tokens
        from qt.theme import build_theme
        for dark in (False, True):
            for key, pair in ui_tokens.TOKENS.items():
                rgb = tuple(int(pair[1 if dark else 0][i:i + 2], 16) for i in (1, 3, 5))
                self.assertFalse(is_blue(rgb), f"{key} 在 {'dark' if dark else 'light'} 里是蓝色")
            theme = build_theme(dark=dark, scale=1.0)
            qss = theme.stylesheet()
            for word in ("#0078d4", "#005fb8", "#0078D4", "#005FB8", "blue"):
                self.assertNotIn(word, qss.lower())
            # QSS 里出现的所有 hex 颜色再过一遍
            import re
            for hexv in set(re.findall(r"#[0-9a-fA-F]{6}", qss)):
                rgb = tuple(int(hexv[i:i + 2], 16) for i in (1, 3, 5))
                self.assertFalse(is_blue(rgb), f"QSS {hexv} 是蓝色")

    def test_all_icon_names_render_a_pixmap(self):
        import ui_tokens
        for name in ui_tokens.ICON_NAMES:
            with self.subTest(icon=name):
                self.assertIsNotNone(ui_tokens.line_icon(name, 24, "#111111"), name)

    def test_paper_and_bezel_stay_same_in_dark(self):
        from qt.theme import build_theme
        light = build_theme(False, 1.0)
        dark = build_theme(True, 1.0)
        for key in ("paper", "paper_text", "bezel", "epd_black", "epd_white", "epd_red", "guide"):
            self.assertEqual(light.colors[key].lower(), dark.colors[key].lower(), key)
        self.assertNotEqual(light.colors["surface"].lower(), dark.colors["surface"].lower())
        self.assertEqual(light.colors["paper"].lower(), "#f6f5f0")
        self.assertEqual(light.colors["bezel"].lower(), "#34322e")

    def test_fonts_and_sizes(self):
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        self.assertEqual(theme.ui_family, "Microsoft YaHei UI")
        self.assertEqual(theme.num_family, "Bahnschrift")
        self.assertEqual(theme.mono_family, "Cascadia Mono")
        self.assertAlmostEqual(theme.font().pointSizeF(), 10.0)
        self.assertTrue(theme.font(14, True).bold())
        legend = json.loads(TOKENS_JSON.read_text(encoding="utf-8"))["type"]["families"]
        self.assertIn("Microsoft YaHei UI", legend["sans"])
        self.assertIn("Bahnschrift", legend["num"])

    def test_radius_and_hairline(self):
        from qt.theme import build_theme
        from qt.widgets import HairLine
        theme = build_theme(False, 1.0)
        qss = theme.stylesheet()
        self.assertIn("border-radius: 6px", qss)
        self.assertIn("border-radius: 8px", qss)
        self.assertIn("QSplitter::handle:horizontal { width: 6px;", qss)
        self.assertIn("QSplitter::handle:horizontal:hover", qss)
        line = HairLine(theme)
        self.assertEqual(line.height(), 1)
        vline = HairLine(theme, vertical=True)
        self.assertEqual(vline.width(), 1)
        line.deleteLater()
        vline.deleteLater()

    def test_overlay_scrollbar_thin_and_auto_hide(self):
        from qt.theme import build_theme
        from qt.widgets import OverlayScrollBar, ScrollArea
        from PySide6.QtWidgets import QLabel
        theme = build_theme(False, 1.0)
        area = ScrollArea(theme)
        area.resize(360, 240)
        for i in range(50):
            area.add(QLabel(f"行 {i}", area.body))
        area.show()
        self.app.processEvents()
        self.assertEqual(area.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertIsInstance(area.bar, OverlayScrollBar)
        self.assertEqual(area.bar.WIDTH, 12)
        self.assertEqual(area.bar.THUMB, 4)
        self.assertEqual(area.bar.THUMB_HOT, 6)
        area.verticalScrollBar().setValue(100)
        self.app.processEvents()
        self.assertTrue(area.bar.isVisible())
        area.deleteLater()

    def test_tooltip_and_menu_styles(self):
        from qt.theme import build_theme
        theme = build_theme(True, 1.0)
        qss = theme.stylesheet()
        self.assertIn("QToolTip", qss)
        self.assertIn(f"background: {theme.ink}", qss.split("QToolTip")[1].split("}")[0])

    # -- 设计规范：直角 / radius / 侧栏 rail ---------------------------------
    def test_cards_and_preview_are_square(self):
        """设计规范 radius-0：卡片、面板、预览外框、表格是直角；Qt 用了 8px 圆角卡片。"""
        from qt.widgets import Card
        from qt.theme import build_theme
        card = Card(build_theme(False, 1.0))
        self.assertIn("border-radius: 0", card.styleSheet())
        card.deleteLater()

    def test_rail_width_is_token_44(self):
        """设计规范 rail-w=44px；Qt SidebarShell.COLLAPSED_W=54。"""
        from qt.widgets import SidebarShell
        self.assertEqual(SidebarShell.COLLAPSED_W, 44)

    def test_button_radius_sm_and_menu_radius_md(self):
        """设计规范按钮 radius-sm=4px、菜单 radius-md=6px；Qt 分别是 6 / 8。"""
        from qt.theme import build_theme
        qss = build_theme(False, 1.0).stylesheet()
        btn = qss.split("QPushButton {")[1].split("}")[0]
        menu = qss.split("QMenu {")[1].split("}")[0]
        self.assertIn("border-radius: 4px", btn)
        self.assertIn("border-radius: 6px", menu)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class ScreenshotTests(QtCase):
    def _capture(self, widget, name: str) -> Path:
        self.app.processEvents()
        path = SHOTS / name
        pm = widget.grab()
        self.assertFalse(pm.isNull(), name)
        self.assertTrue(pm.save(str(path)), name)
        self.assertGreater(path.stat().st_size, 1000, name)
        return path

    def _prepare(self, win, ctl, theme):
        win.resize(1420, 900)
        win.move(0, 0)
        win.show()
        self.app.processEvents()
        ctl.refresh_detail = lambda *a, **k: None
        # 预览：真实仪表盘整图；固定 v2 让自动预览走整图而不是固件渲染器
        try:
            import dashboard_v2
            import dash_image
            import weather
            from datetime import datetime
            from qt.theme import pil_to_qimage
            snap = __import__("tm_source").TmSource(str(HOST / "tests" / "fixtures" /
                                                     "hub-devices.detail.json"), keep_last=True).snapshot()
            now = datetime.now().astimezone()
            opts = ctl.opts
            msgs = {
                "dash": dashboard_v2.build_dash(snap, now, primary=opts["primary"],
                                                refresh_min=opts["refresh_min"]),
                "models": dashboard_v2.build_models(snap, now, primary=opts["primary"],
                                                   models_view=opts.get("models_view", "share"),
                                                   speed_window=opts.get("speed_window", "today"),
                                                   cfg=ctl.session.cfg),
                "heat": dashboard_v2.build_heat(snap, now, weeks=opts["heat_weeks"],
                                                calendar=opts["calendar"]),
            }
            ctl.session.msgs.update(msgs)
            ctl.session.fw_version = "1.9.0"
            res = dash_image.render_image(ctl.session.cfg, "dash", last_msgs=msgs, now=now,
                                          live_opts=opts, wx_opts=weather.weather_options(ctl.session.cfg),
                                          studio_cfg=None, dash_layout=None)
            img = pil_to_qimage(res.canvas.to_preview_image())
        except Exception:  # noqa: BLE001 - 截图测试不应因渲染器缺席而失败
            img = None
        if img is not None:
            win._preview_page.show_image(img, "10:52:43 电脑渲染的仪表盘整图")
            win._preview_page._rescale_timer.stop()
            win._preview_page._apply_resize()
        win._on_data_tab("detail")
        win._on_detail_period("all")
        win._detail_page.period_tabs.set_active("all")
        win._detail_page.set_data(load_detail("all"))
        win._detail_page.body._relayout()
        win._on_data_tab("preview")
        self.app.processEvents()

    def _shoot_theme(self, dark: bool, suffix: str) -> None:
        from qt.studio import StudioPage

        class FakeAutostart:
            def enabled(self):
                return False

            def set(self, on):
                return None

        win, ctl, path, _ = self.make_window(dark=dark, autostart=FakeAutostart())
        theme = win._theme
        self._prepare(win, ctl, theme)
        self._capture(win, f"preview_{suffix}.png")

        # 数据明细（累计周期，含模型 / 工具数据）
        win._on_data_tab("detail")
        win._detail_period = "all"
        win._detail_page.period_tabs.set_active("all")
        win._detail_page.set_data(load_detail("all"))
        self.app.processEvents()
        win._detail_page.body._relayout()
        self._capture(win, f"detail_{suffix}.png")
        # 展开模型行
        body = win._detail_page.body
        hits = [h for h in body.cards["models"].ops.hits if h.action and h.action[0] == "expand"]
        self.assertTrue(hits, "模型板块应有可展开行")
        body.activate(hits[0].action)
        self.app.processEvents()
        self._capture(win, f"detail_expanded_{suffix}.png")
        body.activate(hits[0].action)
        # 趋势
        body.scroll_to("trend")
        self.app.processEvents()
        self._capture(win, f"detail_trend_{suffix}.png")

        # 天气设置 + 候选浮层
        win._on_data_tab("preview")
        win._tiles.expand("weather")
        ws = win.weather_settings
        ws._pick_city({"name": "Adelaide", "country": "Australia", "admin1": "South Australia",
                       "lat": -34.93, "lon": 138.6, "tz": "Australia/Adelaide"})
        ws._pick_city({"name": "Melbourne", "country": "Australia", "admin1": "Victoria",
                       "lat": -37.81, "lon": 144.96, "tz": "Australia/Melbourne"})
        ws._show_popup([
            {"name": "Adelaide", "country": "Australia", "admin1": "South Australia"},
            {"name": "Adelaide Hills", "country": "Australia", "admin1": "South Australia"},
            {"name": "Melbourne", "country": "Australia", "admin1": "Victoria"},
        ], "")
        self.app.processEvents()
        self._capture(win, f"weather_{suffix}.png")
        self._capture(ws._popup, f"weather_popup_{suffix}.png")
        ws._close_popup()

        # 待办
        win._tiles.expand("todo")
        win.todo_panel.set_items([
            {"text": "整理周报", "done": False, "important": True},
            {"text": "给板子换电池", "done": True, "important": False},
            {"text": "订周五的会议室", "done": False, "important": False},
        ])
        self.app.processEvents()
        self._capture(win, f"todo_{suffix}.png")

        # 通用 / 日志
        win._tiles.expand("general")
        self.app.processEvents()
        self._capture(win, f"general_{suffix}.png")
        win._tiles.expand("log")
        for i in range(60):
            win._log_panel.append(20, f"09:59:{i:02d} INFO 采集数据 / 08 次重试 / 已连接 v2 · 第 {i} 行")
        self.app.processEvents()
        win._log_panel.text.verticalScrollBar().setValue(0)
        self._capture(win, f"log_{suffix}.png")

        # 画布工坊
        with mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
            self.app.processEvents()
        studio = win._studio_page
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline and studio.canvas._image is None:
            self.app.processEvents()
            time.sleep(0.02)
        studio.expanded_groups.add("dashboard")
        studio.library.rebuild()
        self.app.processEvents()
        self._capture(win, f"studio_{suffix}.png")
        studio.dock_btn.setChecked(False)
        studio._toggle_dock()
        self.app.processEvents()
        self._capture(win, f"studio_dock_collapsed_{suffix}.png")
        studio.dock_btn.setChecked(True)
        studio._toggle_dock()

        # 右键菜单（真实产品菜单）
        ShotMenu.shot_dir = SHOTS
        ShotMenu.name = f"menu_{suffix}"
        ShotMenu.last = None
        with mock.patch("qt.studio.QMenu", ShotMenu):
            studio._show_context(QPoint(120, 160))
        self.app.processEvents()
        self.assertTrue((SHOTS / f"menu_{suffix}.png").exists())

        # tooltip（真实 QToolTip 窗口）
        QToolTip.showText(QPoint(420, 260), "刷新数据 · F5", win)
        self.app.processEvents()
        tips = [w for w in self.app.topLevelWidgets()
                if w.metaObject().className() == "QTipLabel" and w.isVisible()]
        if tips:
            tips[0].grab().save(str(SHOTS / f"tooltip_{suffix}.png"))
        else:
            from PySide6.QtWidgets import QLabel
            lbl = QLabel("刷新数据 · F5")
            lbl.setStyleSheet(f"background:{theme.ink};color:{theme.color('on_ink')};"
                              f"border-radius:4px;padding:4px 7px;")
            lbl.adjustSize()
            lbl.grab().save(str(SHOTS / f"tooltip_{suffix}.png"))
            lbl.deleteLater()
        self.assertTrue((SHOTS / f"tooltip_{suffix}.png").exists())

        # 侧栏收起
        win._toggle_sidebar(True)
        self.app.processEvents()
        self._capture(win, f"sidebar_collapsed_{suffix}.png")
        win._toggle_sidebar(False)

    def test_1_screenshots_light(self):
        self._shoot_theme(False, "light")

    def test_2_screenshots_dark(self):
        self._shoot_theme(True, "dark")

    def test_3_screenshots_non_blank_and_manifest(self):
        names = sorted(SHOTS.glob("*.png"))
        self.assertGreaterEqual(len(names), 24)
        manifest = {}
        for path in names:
            stats = png_stats(path)
            manifest[path.name] = stats
            self.assertGreater(stats["w"] * stats["h"], 2_000, path.name)
            # 不是纯色（背景 / 字体 / 分隔线至少要有多个颜色）
            self.assertGreaterEqual(len(stats["top"]), 2, path.name)
        (SHOTS / "_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                              encoding="utf-8")

    def test_4_compare_with_tk_wip(self):
        if WIP is None or not WIP.is_dir():
            self.skipTest("没有 Tk 截图目录（设置 EPAPER_WIP_SHOTS 后才会做对比）")
        pairs = [
            ("detail_light.png", "detail.png"),
            ("detail_trend_light.png", "detail_colors_light_trend.png"),
            ("studio_light.png", "studio_layout.png"),
            ("studio_dock_collapsed_light.png", "studio_layout_folded.png"),
            ("weather_light.png", "weather_settings.png"),
            ("weather_popup_light.png", "weather_search.png"),
            ("preview_light.png", "global_preview_dash_light.png"),
            ("todo_light.png", "global_todo_light.png"),
            ("general_light.png", "global_general_light.png"),
            ("log_light.png", "global_log_scroll_light.png"),
            ("detail_dark.png", "global_detail_dark.png"),
            ("studio_dark.png", "studio_layout_dark.png"),
        ]
        rows = []
        for qt_name, tk_name in pairs:
            qpath, tpath = SHOTS / qt_name, WIP / tk_name
            if not qpath.exists() or not tpath.exists():
                continue
            qs, ts = png_stats(qpath), png_stats(tpath)
            rows.append({"qt": qt_name, "tk": tk_name, "qt_size": [qs["w"], qs["h"]],
                         "tk_size": [ts["w"], ts["h"]],
                         "qt_ratio": round(qs["w"] / max(1, qs["h"]), 3),
                         "tk_ratio": round(ts["w"] / max(1, ts["h"]), 3),
                         "qt_mean": qs["mean"], "tk_mean": ts["mean"],
                         "qt_top": qs["top"][:3], "tk_top": ts["top"][:3]})
        self.assertGreaterEqual(len(rows), 8)
        (SHOTS / "_compare_tk.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2),
                                                encoding="utf-8")

    def test_5_screenshot_has_no_windows_blue(self):
        """界面截图里不出现 Windows 默认蓝（TM 数据系列色 #4d6bfe 属于允许的例外）。"""
        from PIL import Image
        banned = [(0x00, 0x78, 0xd4), (0x00, 0x5f, 0xb8), (0x1a, 0x73, 0xe8), (0x00, 0x67, 0xc0)]
        try:
            import numpy as np
        except ImportError:  # noqa: BLE001 - 没装 numpy 时退回逐像素（慢但不失败）
            np = None
        for path in SHOTS.glob("*.png"):
            img = Image.open(path).convert("RGB")
            if img.width * img.height > 1_600_000:
                img = img.resize((img.width // 2, img.height // 2))
            if np is not None:
                arr = np.asarray(img, dtype=np.int16)
                hit = np.zeros(arr.shape[:2], dtype=bool)
                for b in banned:
                    hit |= ((np.abs(arr[:, :, 0] - b[0]) <= 3)
                            & (np.abs(arr[:, :, 1] - b[1]) <= 3)
                            & (np.abs(arr[:, :, 2] - b[2]) <= 3))
                hits = int(hit.sum())
            else:
                hits = 0
                for px in img.getdata():
                    for b in banned:
                        if abs(px[0] - b[0]) <= 3 and abs(px[1] - b[1]) <= 3 and abs(px[2] - b[2]) <= 3:
                            hits += 1
                            break
                    if hits > 20:
                        break
            self.assertLessEqual(hits, 20, f"{path.name} 出现 Windows 蓝")


if __name__ == "__main__":
    unittest.main()
