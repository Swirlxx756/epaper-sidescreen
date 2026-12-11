"""Qt 性能断言：切页 / 切周期 / 画布拖动 / 预览渲染的重活都不在界面线程同步执行。"""
from __future__ import annotations

import os
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

HOST = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_qt_feature_parity import FIXTURE_TM, HAS_QT, QtCase, base_cfg  # noqa: E402

if HAS_QT:
    from PySide6.QtCore import QTimer
    from PIL import Image


def wait_until(app, predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class BackgroundRenderTests(QtCase):
    def test_detail_refresh_is_off_main_thread(self):
        import detail_data
        win, ctl, path, _ = self.make_window()
        seen = {}
        real = detail_data.build_detail
        ctl.detail_ready.connect(lambda data, period: seen.setdefault("period", period))

        def slow(raw, period, *a, **k):
            seen["thread"] = threading.current_thread()
            time.sleep(0.45)
            return real(raw, period)

        with mock.patch.object(detail_data, "build_detail", slow), \
                mock.patch.object(ctl._detail_src, "refresh", lambda: None):
            t0 = time.perf_counter()
            ctl.refresh_detail("all")
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.12, "refresh_detail 不能在界面线程里解析数据")
            self.assertIs(seen.get("thread"), None, "渲染应尚未在界面线程完成")
            self.assertTrue(wait_until(self.app, lambda: "period" in seen))
        self.assertIsNot(seen["thread"], threading.main_thread())
        self.assertEqual(seen["period"], "all")
        ctl.pool.waitForDone(5000)

    def test_detail_period_switch_does_not_block(self):
        import detail_data
        win, ctl, path, _ = self.make_window()
        real = detail_data.build_detail

        def slow(raw, period, *a, **k):
            time.sleep(0.4)
            return real(raw, period)

        with mock.patch.object(detail_data, "build_detail", slow), \
                mock.patch.object(ctl._detail_src, "refresh", lambda: None):
            t0 = time.perf_counter()
            win._on_detail_period("7d")
            elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.12, "切周期只应发后台任务，不能同步解析")
        ctl.pool.waitForDone(5000)

    def test_preview_switch_does_not_block(self):
        import qt.controller as qc
        win, ctl, path, _ = self.make_window()
        ctl.session.fw_version = "1.9.0"

        class Canvas:
            def to_preview_image(self):
                return Image.new("RGB", (8, 8))

        class Rendered:
            canvas = Canvas()

        with mock.patch.object(qc.dash_image, "render_image",
                               side_effect=lambda *a, **k: (time.sleep(0.4), Rendered())[1]):
            t0 = time.perf_counter()
            win._refresh_preview()
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.12, "预览重渲染不能同步占住界面线程")
            ctl.pool.waitForDone(5000)

    def test_studio_drag_frame_render_is_off_main_thread(self):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        import studio_editor
        win, ctl, path, _ = self.make_window()
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        mode = {}

        def slow_render(self, **kw):
            mode["thread"] = threading.current_thread()
            mode["kw"] = dict(kw)
            time.sleep(0.4)
            return {"preview": None, "status_text": "x"}

        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            page = StudioPage(theme, ctl, studio_cfg=None, app_cfg=base_cfg())
        page.resize(1200, 800)
        page.show()
        self.app.processEvents()
        with mock.patch.object(studio_editor.EditorController, "render", slow_render):
            t0 = time.perf_counter()
            page.on_canvas_changed(True)     # 拖动中的快速渲染
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.12, "拖动单帧不能在界面线程渲染")
            self.assertTrue(wait_until(self.app, lambda: "thread" in mode, timeout=3.0))
        self.assertIsNot(mode["thread"], threading.main_thread())
        ctl.pool.waitForDone(5000)
        page.deleteLater()

    def test_ui_event_loop_stays_responsive_during_render(self):
        import qt.controller as qc
        win, ctl, path, _ = self.make_window()
        ticks = []
        timer = QTimer()
        timer.setInterval(10)
        timer.timeout.connect(lambda: ticks.append(time.monotonic()))
        timer.start()

        class Canvas:
            def to_preview_image(self):
                return Image.new("RGB", (8, 8))

        class Rendered:
            canvas = Canvas()

        def slow(*a, **k):
            time.sleep(0.5)
            return Rendered()

        with mock.patch.object(qc.dash_image, "render_image", slow):
            ctl.render_dash("dash-preview")
            end = time.monotonic() + 0.3
            while time.monotonic() < end:
                self.app.processEvents()
                time.sleep(0.005)
        timer.stop()
        self.assertGreaterEqual(len(ticks), 5, "后台渲染时界面线程仍应能处理计时器 / 事件")
        ctl.pool.waitForDone(5000)

    def test_todo_render_and_push_are_background(self):
        import qt.controller as qc
        win, ctl, path, _ = self.make_window()
        seen = {}

        def slow(items, *a, **k):
            seen["thread"] = threading.current_thread()
            time.sleep(0.35)
            return Image.new("L", (8, 8)), Image.new("L", (8, 8))

        with mock.patch.object(qc.todo_page, "render_todo", slow):
            t0 = time.perf_counter()
            ctl.render_todo([{"text": "x", "done": False}])
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.12)
            self.assertTrue(wait_until(self.app, lambda: "thread" in seen))
        self.assertIsNot(seen["thread"], threading.main_thread())
        ctl.pool.waitForDone(5000)

    def test_detail_paint_reuses_pixmaps(self):
        from qt.detail import DetailPage
        from qt.theme import build_theme
        import detail_data
        import detail_layout
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        page = DetailPage(theme, period="all")
        page.resize(1180, 900)
        page.show()
        self.app.processEvents()
        raw = __import__("json").loads(FIXTURE_TM.read_text(encoding="utf-8"))
        page.set_data(detail_data.build_detail(raw, "all"))
        page.body._relayout()
        self.app.processEvents()
        page.body.grab()
        self.app.processEvents()
        calls = []
        real = detail_layout.build_card
        with mock.patch.object(detail_layout, "build_card", side_effect=lambda *a, **k: calls.append(1) or real(*a, **k)):
            t0 = time.perf_counter()
            page.body.grab()
            page.body.grab()
            elapsed = time.perf_counter() - t0
        self.assertEqual(calls, [], "重绘不应重新排版")
        self.assertLess(elapsed, 0.3)
        page.deleteLater()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class NoBlockingIoOnMainThreadTests(QtCase):
    def test_switch_pages_returns_fast(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(ctl, "refresh_detail") as refresh:
            t0 = time.perf_counter()
            for key in ("detail", "studio", "preview", "detail"):
                with mock.patch("qt.main.MainWindow._load_studio", lambda self: None):
                    win._on_data_tab(key)
            elapsed = time.perf_counter() - t0
        self.assertLess(elapsed, 0.3)
        self.assertTrue(refresh.called)
        # 切页不写盘
        self.assertFalse(ctl.saver._q.qsize() > 5)

    def test_refresh_data_is_background(self):
        import qt.controller as qc
        win, ctl, path, _ = self.make_window()
        mode = {}

        def slow(*a, **k):
            mode["thread"] = threading.current_thread()
            time.sleep(0.35)
            return {}

        with mock.patch.object(qc.dashboard_v2, "build_all", slow):
            t0 = time.perf_counter()
            ctl.refresh_data()
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.12)
            self.assertTrue(wait_until(self.app, lambda: "thread" in mode))
        self.assertIsNot(mode["thread"], threading.main_thread())
        ctl.pool.waitForDone(5000)


if __name__ == "__main__":
    unittest.main()
