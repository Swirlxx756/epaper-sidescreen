"""qt_review.md 审核问题的回归测试（全部 offscreen + 临时 config）。"""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import logging
import os
import sys
import time
import unittest
from contextlib import redirect_stderr
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HOST = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_qt_feature_parity import (  # noqa: E402
    HAS_QT, FakeWorker, QtCase, RecordingMenu, base_cfg,
)

if HAS_QT:
    import core.helpers as helpers
    import discovery
    from PySide6.QtCore import QCoreApplication, QEvent, QSize, Qt
    from PySide6.QtGui import QImage, QResizeEvent, QShortcut
    from PySide6.QtWidgets import QMessageBox
    from qt.lifecycle import is_alive


class FakeCtl:
    """StudioPage 只需要 start_task。"""

    def __init__(self) -> None:
        self.tasks = []

    def start_task(self, task) -> None:
        self.tasks.append(task)


def _studio_page(test: "QtCase", *, last_msgs: dict | None = None):
    from qt.studio import StudioPage
    from qt.theme import build_theme
    theme = build_theme(False, 1.0)
    test.use_theme(theme)
    ctl = FakeCtl()
    with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
            mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
        page = StudioPage(theme, ctl, studio_cfg=None, app_cfg=base_cfg(), last_msgs=last_msgs)
    test.addCleanup(lambda: page.deleteLater() if is_alive(page) else None)
    return page


def _connected(win, ctl):
    worker = FakeWorker()
    ctl.session.worker = worker
    ctl.session.link_info = ("serial", "v2")
    return worker


def _flush_deferred(app) -> None:
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _wait(test, predicate, timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        test.app.processEvents()
        if predicate():
            return True
        time.sleep(0.02)
    return False


def _open_studio(test, win):
    from qt.studio import StudioPage
    with mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
        win._on_data_tab("studio")
    test.assertTrue(_wait(test, lambda: win._studio_page is not None))
    return win._studio_page


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class HighSeverityRegressionTests(QtCase):
    def test_h1_studio_push_accepts_render_result_without_ok(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
        res = {"payload": b"x", "frames": [b"f1"], "fits_32k": True,
               "size_bytes": 1024, "image": None, "status_text": "1.0 KB / 32 KB"}
        win._on_studio_push_ready(res, False)
        self.assertTrue(worker.commands, "真实 render 结果没有 ok 键也应发送 studio 命令")
        self.assertEqual(worker.commands[-1][0], "studio")
        self.assertEqual(worker.commands[-1][1][0], b"f1")
        self.assertNotIn("失败", win.page_status.text())
        win._on_cmd("studio", {"ok": True})

    def test_h1_too_big_uses_32kb_message(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
        win._on_studio_push_ready({"payload": None, "fits_32k": False, "size_bytes": 40000}, False)
        self.assertEqual(worker.commands, [])
        self.assertIn("32 KB", win.page_status.text())
        self.assertFalse(win._todo_busy)

    def test_h2_busy_cleared_on_release_and_late_command(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
        win._set_push_busy(True)
        self.assertTrue(win._todo_busy)
        win._discard_ui()
        self.assertFalse(win._todo_busy)
        win._on_cmd("todo", {"ok": True})  # 界面已释放，迟到的结果不能抛异常
        # 重开界面后推送按钮应恢复
        win._refresh_ports = lambda *a, **k: None
        win._schedule_preview = lambda *a, **k: None
        win._refresh_detail = lambda *a, **k: None
        ctl.refresh_data = lambda *a, **k: None
        win.show_window()
        win._sync_page_ui()
        self.assertTrue(win.push_btn.isEnabled())

    def test_h2_send_failure_and_link_loss_clear_busy(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        with mock.patch.object(ctl, "prepare_todo_push"):
            win._page = "todo"
            win.push_page(False)
        self.assertTrue(win._todo_busy)
        req = win._push_req
        with mock.patch.object(ctl.session, "send_command", return_value=False):
            win._on_todo_push_ready({"ok": True, "frames": [b"x"], "_gen": req["gen"]}, "todo_push")
        self.assertFalse(win._todo_busy)
        self.assertIn("没连上", win.page_status.text())
        win._set_push_busy(True)
        win._on_link(None, None)
        self.assertFalse(win._todo_busy)

    def test_h3_studio_callbacks_after_page_destroyed_are_ignored(self):
        page = _studio_page(self)
        preview_token = page._preview_token
        gen = page._life.token()
        page.deleteLater()
        _flush_deferred(self.app)
        self.assertFalse(is_alive(page))
        with redirect_stderr(io.StringIO()):
            page._on_render(({"preview": None, "status_text": "x"}, None), preview_token, gen)
            page._on_render_error("boom", preview_token, gen)
        self.assertEqual(page._life.token(), gen)

    def test_h3_popout_close_during_render_does_not_touch_deleted_page(self):
        win, ctl, path, _ = self.make_window()
        err = io.StringIO()
        with redirect_stderr(err):
            win.open_studio_popout()
            pop = win._studio_popout
            pop.close()                      # 初始渲染还在途
            end = time.monotonic() + 3.0
            while time.monotonic() < end and ctl.pool.activeThreadCount():
                self.app.processEvents()
                time.sleep(0.01)
            ctl.pool.waitForDone(5000)
            self.app.processEvents()
        self.assertNotIn("already deleted", err.getvalue())

    def test_h1_sidebar_push_renders_push_layout_and_sends(self):
        """侧栏「推送」（画布页）→ 控制器按 push_layout 后台渲染 → worker 收到 studio 命令。"""
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        win._page = win._view_page = "studio"
        win.push_page(False)
        self.assertTrue(_wait(self, lambda: any(c[0] == "studio" for c in worker.commands)),
                        "侧栏推送没有发出 studio 命令")
        self.assertTrue(win._todo_busy)
        win._on_cmd("studio", {"ok": True})
        self.assertFalse(win._todo_busy)
        self.assertFalse(win._studio_dirty)

    def test_h1_studio_refresh_icon_does_not_push(self):
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        page = _open_studio(self, win)
        page.refresh_btn.click()
        self.assertFalse(_wait(self, lambda: any(c[0] == "studio" for c in worker.commands), 0.3))
        self.assertFalse(win._todo_busy)

    def test_h1_popout_has_no_push_entry(self):
        win, ctl, path, _ = self.make_window()
        page = _open_studio(self, win)
        page._open_popout()
        self.app.processEvents()
        pop = win._studio_popout
        self.assertIsNotNone(pop)
        self.assertFalse(hasattr(pop.page, "push_btn"))
        pop.close()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class MediumRegressionTests(QtCase):
    def test_m1_component_edit_does_not_block_push(self):
        """推送读的是已存的推送布局，工坊里编辑组件不影响侧栏推送。"""
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        page = _open_studio(self, win)
        page.edit_component(None)
        win._page = win._view_page = "studio"
        self.app.processEvents()
        self.assertTrue(win.push_btn.isEnabled())
        self.assertTrue(win.push_now_btn.isEnabled())
        page.controller.end_component_edit(False)
        page._sync_edit_mode()

    def test_sidebar_push_layout_dropdown_and_push_now(self):
        import studio_model
        from test_qt_feature_parity import FakeWorker  # noqa: F401
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        box = win.studio_settings.push_box
        cfg = win._studio_cfg_norm()
        self.assertEqual(box.currentData(), studio_model.push_layout_id(cfg))
        win._ctl.set_studio_cfg({**cfg, "layouts": {**cfg["layouts"], "second": {"name": "第二", "elements": []}}})
        win._sync_push_layout_box()
        self.assertEqual(box.count(), 2)
        before_active = ctl.session.studio_cfg["active"]
        box.setCurrentIndex(box.findData("second"))
        self.assertEqual(ctl.session.studio_cfg["push_layout"], "second")
        self.assertEqual(ctl.session.studio_cfg["active"], before_active)     # 工坊编辑的布局不变
        self.assertEqual(win._studio_subtitle(), "第二")
        # 立即推送 = 推送 + refresh_now
        import todo_page
        win._page = win._view_page = "weather"
        worker.commands.clear()
        win._sync_page_ui()
        self.assertTrue(win.push_now_btn.isEnabled())
        win.push_now_btn.click()
        self.assertIn(todo_page.refresh_now_msg(), worker.commands[-1][1])

    def test_sidebar_canvas_data_rows_follow_push_layout(self):
        """侧栏画布页的数据设置：只显示推送画布用到的行，没有就整块隐藏；两页共用同一份值。"""
        import studio_components as comp
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        ss, ds = win.studio_settings, win.studio_data_settings

        def el(i, kind, **extra):
            props = comp.component_default_props(kind)
            props.update(extra)
            return {"id": i, "type": "component", "x": 0, "y": 0, "w": 190, "h": 90, "props": props}

        cfg = win._studio_cfg_norm()
        layouts = {"plain": {"name": "纯时间", "elements": [el("a", "clock_date")]},
                   "usage": {"name": "用量", "elements": [el("b", "models"), el("c", "token_total")]},
                   "quota": {"name": "额度", "elements": [el("d", "quota_list")]}}
        win._ctl.set_studio_cfg({**cfg, "layouts": layouts, "active": "plain", "push_layout": "plain"})
        win._sync_push_layout_box()
        self.assertTrue(ss.data_body.isHidden())

        ss.push_box.setCurrentIndex(ss.push_box.findData("usage"))
        self.app.processEvents()
        self.assertFalse(ss.data_body.isHidden())
        self.assertFalse(ds._rows["primary"][0].isHidden())
        self.assertFalse(ds._rows["models_view"][0].isHidden())
        self.assertFalse(ds._rows["speed_window"][0].isHidden())
        self.assertTrue(ds.calendar.isHidden())
        self.assertTrue(ds.quota_list.isHidden())

        ss.push_box.setCurrentIndex(ss.push_box.findData("quota"))
        self.app.processEvents()
        self.assertFalse(ds.quota_list.isHidden())
        self.assertTrue(ds._rows["primary"][0].isHidden())
        self.assertTrue(ds._rows["models_view"][0].isHidden())

        # 两页共用一份值：侧栏画布页改了，仪表页的控件跟着变（反之亦然）
        ss.push_box.setCurrentIndex(ss.push_box.findData("usage"))
        ds._primary_buttons["total"].setChecked(True)
        self.assertEqual(ctl.opts.get("primary"), "total")
        self.assertTrue(win.dash_settings._primary_buttons["total"].isChecked())
        win.dash_settings._primary_buttons["today"].setChecked(True)
        self.assertTrue(ds._primary_buttons["today"].isChecked())

    def test_sidebar_push_layout_switch_keeps_pending_studio_edit(self):
        """侧栏切「推送的画布」时，工坊里 350ms 内还没落盘的改动不能被旧配置回写丢掉。"""
        import studio_model
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        page = _open_studio(self, win)
        self.app.processEvents()
        lid = page.controller.new_layout("第二")
        page._save_timer.stop()
        page._emit_config()
        self.app.processEvents()
        self.assertEqual(studio_model.push_layout_id(ctl.session.studio_cfg), "main")
        e = page.controller.add_element("text", props={"text": "还没存盘"})
        page._schedule_save()
        self.assertTrue(page._save_timer.isActive())
        win._on_push_layout_chosen(lid)
        self.app.processEvents()
        self.assertEqual(studio_model.push_layout_id(ctl.session.studio_cfg), lid)
        kept = [x["id"] for x in ctl.session.studio_cfg["layouts"]["main"]["elements"]]
        self.assertIn(e["id"], kept, "切推送目标前要先落盘工坊的改动")

    def test_m2_catalog_result_after_settings_deleted_is_ignored(self):
        from qt.settings import DashSettings
        from qt.theme import build_theme
        from test_qt_feature_parity import base_cfg

        class Ctl:
            opts = {"tm_file": str(HOST / "tests" / "fixtures" / "hub-devices.detail.json")}
            session = SimpleNamespace(cfg={})

            def start_task(self, task) -> None:
                self.task = task

        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        ctl = Ctl()
        ds = DashSettings(theme, ctl, lambda **kw: None)
        ds.show()
        self.app.processEvents()
        ds.refresh_catalog()
        task = ctl.task
        ds.deleteLater()
        _flush_deferred(self.app)
        err = io.StringIO()
        with redirect_stderr(err):
            task.run()
        self.assertNotIn("already deleted", err.getvalue())

    def test_m4_preview_badge_does_not_leak_to_other_page(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        _open_studio(self, win)
        win._studio_dirty = False
        win._page = win._view_page = "studio"
        win.data_seg.set_active("preview")
        win._show_preview_for_page()
        self.assertEqual(win._preview_page.badge.text(), "已推送到板子")
        win._on_page_tile("todo")
        win._refresh_preview()
        self.assertEqual(win._preview_page.badge.text(), "未推送")
        self.assertNotIn("已推送到板子", win._preview_page.note.text())
        self.assertNotIn("未推送", win._preview_page.note.text())

    def test_m5_preview_is_not_rendered_when_page_hidden(self):
        win, ctl, path, _ = self.make_window()
        win._on_data_tab("detail")
        win._schedule_preview(10)
        self.assertFalse(win._preview_timer.isActive())

    def test_m9_splitter_handle_is_wide_with_hover(self):
        from qt.theme import build_theme
        qss = build_theme(False, 1.0).stylesheet()
        self.assertIn("QSplitter::handle:horizontal { width: 6px;", qss)
        self.assertIn("QSplitter::handle:horizontal:hover", qss)

    def test_m10_todo_list_grows_and_has_no_inner_scroll(self):
        win, ctl, path, _ = self.make_window()
        panel = win.todo_panel
        panel.set_items([{"text": str(i), "done": False, "important": False} for i in range(12)])
        self.app.processEvents()
        self.assertEqual(panel.list.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.assertGreater(panel.list.height(), 12 * 24)
        panel.set_items([{"text": str(i), "done": False, "important": False} for i in range(60)])
        self.app.processEvents()
        self.assertFalse(panel.list.verticalScrollBar().isVisible())

    def test_m3_page_is_saved_only_after_push_success(self):
        win, ctl, path, _ = self.make_window()
        before = json.loads(path.read_text(encoding="utf-8"))["v2"].get("page")
        win._on_page_tile("weather")
        time.sleep(0.3)
        self.app.processEvents()
        after_select = json.loads(path.read_text(encoding="utf-8"))["v2"].get("page")
        self.assertEqual(after_select, before, "选中页面不能写 v2.page")
        worker = _connected(win, ctl)
        win.push_page(False)
        self.assertEqual(win._push_req["page"], "weather")
        # 推送期间再切页，结果仍必须记到请求里的 weather
        win._page = "todo"
        win._on_cmd("page", {"ok": True})
        data = self.wait_config(path, lambda d: (d.get("v2") or {}).get("page") == "weather")
        self.assertEqual(data["v2"]["page"], "weather")
        self.assertEqual(ctl.session.page, "weather")
        self.assertTrue(worker.commands)

    def test_m4_unrelated_decode_does_not_invalidate_other_channel(self):
        win, ctl, path, _ = self.make_window()
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        weather, todo = [], []
        ctl.weather_preview.connect(lambda i, n, t: weather.append(t))
        ctl.todo_preview.connect(lambda i, n: todo.append(1))
        w_gen = ctl._next_img_gen("weather")
        ctl._next_img_gen("todo")          # 待办渲染开始
        ctl._on_decoded(img, "weather", "weather", w_gen, "x")
        self.assertEqual(weather, ["weather"], "待办代次不能作废天气解码")
        ctl._next_img_gen("firmware")      # 固件解码开始
        t_gen = ctl._next_img_gen("todo")
        ctl._on_todo(img, "todo", t_gen)
        self.assertEqual(todo, [1])

    def test_m5_async_push_result_is_bound_to_request(self):
        import todo_page
        win, ctl, path, _ = self.make_window()
        worker = _connected(win, ctl)
        with mock.patch.object(ctl, "prepare_todo_push"):
            win._page = "todo"
            win.push_page(True)
        req = win._push_req
        self.assertTrue(win._todo_busy)
        worker.commands.clear()
        win._on_todo_push_ready({"ok": True, "frames": [b"stale"], "_gen": req["gen"] + 1}, "todo_push")
        self.assertEqual(worker.commands, [], "旧请求的结果不能发送")
        self.assertTrue(win._todo_busy)
        win._on_todo_push_ready({"ok": True, "frames": [b"f1"], "_gen": req["gen"]}, "todo_push")
        tag, msg, _ = worker.commands[-1]
        self.assertEqual(tag, "todo")
        self.assertEqual(msg[0], b"f1")
        self.assertIn(todo_page.refresh_now_msg(), msg)
        win._on_cmd("todo", {"ok": True})

    def test_m5_page_result_does_not_consume_async_request(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        win._page = "weather"
        win.push_page(False)
        with mock.patch.object(ctl, "prepare_todo_push"):
            win._page = "todo"
            win.push_page(False)
        self.assertTrue(win._todo_busy)
        win._on_cmd("page", {"ok": True})
        self.assertEqual(ctl.session.page, "weather")
        self.assertTrue(win._todo_busy, "page 命令结果不能清掉待办推送的 busy")
        win._on_cmd("todo", {"ok": True})
        self.assertFalse(win._todo_busy)

    def test_m6_popout_context_follows_live_messages(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win.open_studio_popout()
            pop = win._studio_popout
            ctl.session.msgs["dash"] = {"v": 2, "type": "dash", "n": 1}
            win._on_msg("dash", ctl.session.msgs["dash"], datetime.now())
        self.assertIn("dash", pop.page._last_msgs)
        pop.close()
        self.app.processEvents()

    def test_m7_popout_push_state_and_close_flush(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win.open_studio_popout()
            pop = win._studio_popout
            pop.page.controller.set_ui_prefs(right_w=333)
            pop.page._save_timer.start()
        pop.close()
        self.app.processEvents()
        data = self.wait_config(
            path, lambda d: ((d.get("v2") or {}).get("studio") or {}).get("ui", {}).get("right_w") == 333)
        self.assertEqual(data["v2"]["studio"]["ui"]["right_w"], 333)

    def test_m8_shortcuts_do_not_accumulate(self):
        win, ctl, path, _ = self.make_window()
        self.assertEqual(len(win.findChildren(QShortcut)), 8)
        win._discard_ui()
        _flush_deferred(self.app)
        win.build_ui()
        self.app.processEvents()
        self.assertEqual(len(win.findChildren(QShortcut)), 8)

    def test_m9_left_panel_is_released_when_detached(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
        left = win._left_panel
        self.assertIsNotNone(left)
        self.assertIsNone(left.parentWidget())
        win._discard_ui()
        _flush_deferred(self.app)
        self.assertFalse(is_alive(left))
        self.assertIsNone(win._left_panel)
        self.assertEqual(win._bodies, {})

    def test_m10_switching_back_rerenders_when_data_arrived(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
            page = win._studio_page
            token = page._preview_token
            win._on_data_tab("preview")
            ctl.session.msgs["dash"] = {"v": 2, "type": "dash"}
            win._on_msg("dash", ctl.session.msgs["dash"], datetime.now())
            self.assertTrue(win._studio_ctx_dirty)
            win._on_data_tab("studio")
        self.assertFalse(win._studio_ctx_dirty)
        self.assertTrue(page._render_timer.isActive())
        page.request_render = lambda **kw: setattr(page, "_preview_token", page._preview_token + 1)
        page._fire_render_timer()
        self.assertGreater(page._preview_token, token)

    def test_m10_studio_first_frame_uses_live_messages(self):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        seen = {}

        def capture(self, **kw):
            seen["msgs"] = dict(self._last_msgs)

        with mock.patch.object(StudioPage, "request_render", capture), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            StudioPage(theme, FakeCtl(), studio_cfg=None, app_cfg=base_cfg(),
                       last_msgs={"dash": {"v": 2}}).deleteLater()
        self.assertIn("dash", seen["msgs"])

    def test_m11_tray_hides_studio_render_work(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
            page = win._studio_page
            page._render_timer.stop()
            win._in_tray = True
            ctl.session.msgs["dash"] = {"v": 2, "type": "dash"}
            win._on_msg("dash", ctl.session.msgs["dash"], datetime.now())
            self.assertFalse(page._render_timer.isActive())

    def test_m12_save_error_after_release_does_not_touch_deleted_label(self):
        win, ctl, path, _ = self.make_window()
        win._discard_ui()
        _flush_deferred(self.app)
        with redirect_stderr(io.StringIO()):
            win._show_save_error("boom")
        self.assertIsNone(win.save_error)

    def test_m13_disconnect_during_ota_asks_first(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        ctl.session.ota_running = True
        with mock.patch("qt.main.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.No) as ask, \
                mock.patch.object(ctl, "disconnect") as disconnect:
            win.toggle_connection()
        ask.assert_called_once()
        disconnect.assert_not_called()
        with mock.patch("qt.main.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(ctl, "disconnect") as disconnect:
            win.toggle_connection()
        disconnect.assert_called_once()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class LowSeverityRegressionTests(QtCase):
    def test_l1_popup_menus_are_deleted(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch("qt.main.QMenu", RecordingMenu):
            win._show_conn_menu()
        menu = RecordingMenu.last
        dead = []
        menu.destroyed.connect(lambda *_a: dead.append(1))
        _flush_deferred(self.app)
        self.assertEqual(dead, [1])

    def test_l2_tile_accordion_timer_belongs_to_widget(self):
        from qt.theme import build_theme
        from qt.widgets import TileAccordion
        theme = build_theme(False, 1.0)
        acc = TileAccordion(theme)
        acc.add_tile("a", "A", "auto", " ")
        acc.expand("a")
        self.assertIs(acc._ensure_timer.parent(), acc)
        self.assertTrue(acc._ensure_timer.isSingleShot())
        acc.deleteLater()
        _flush_deferred(self.app)
        self.assertFalse(is_alive(acc))

    def test_l3_detail_resize_uses_one_restartable_timer(self):
        from qt.detail import DetailPage
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        page = DetailPage(theme)
        page.resize(820, 620)
        page.show()
        self.app.processEvents()
        body = page.body
        body._width = 0
        body._relayout_timer.stop()
        with mock.patch("qt.detail.QTimer.singleShot") as single:
            for _ in range(3):
                body.resizeEvent(QResizeEvent(QSize(801, 620), QSize(800, 620)))
        single.assert_not_called()
        self.assertTrue(body._relayout_timer.isActive())
        page.deleteLater()

    def test_l4_tray_note_respects_config(self):
        cfg = base_cfg(tray_note_off=True)
        win, ctl, path, _ = self.make_window(cfg, fake_tray=True)
        win._hide_to_tray()
        self.assertEqual(win._tray.messages, [])
        cfg = base_cfg(tray_note_off=False)
        win2, ctl2, path2, _ = self.make_window(cfg, fake_tray=True)
        win2._hide_to_tray()
        self.assertEqual(len(win2._tray.messages), 1)

    def test_l5_port_reboot_and_auto_status_events(self):
        import core.helpers as helpers
        win, ctl, path, _ = self.make_window()
        win._transport = "serial"
        win._port_map = {"COM5 板子": "COM5"}
        win._on_other(("port", "COM5"))
        self.assertEqual(win.port_box.currentText(), "COM5 板子")
        ctl.session.last_refresh = datetime.now()
        ctl.session.refresh_count = 3
        ctl.session.events.put(("reboot",))
        ctl.session.poll()
        self.assertIsNone(ctl.session.last_refresh)
        self.assertEqual(ctl.session.refresh_count, 0)
        win._on_cmd("auto_status", {"ok": False, "err": "unsupported"})
        self.assertIn("不支持", ctl.session.wifi_note)
        self.assertEqual(ctl.session.wifi_note, "固件不支持 Wi-Fi（需 1.3.0 以上）")
        self.assertTrue(helpers.format_wifi_status is not None)

    def test_l6_todo_items_max_and_auto_preview(self):
        import todo_page
        win, ctl, path, _ = self.make_window()
        panel = win.todo_panel
        panel.set_items([{"text": str(i), "done": False, "important": False}
                         for i in range(todo_page.ITEMS_MAX)])
        panel.add_item()
        self.assertEqual(len(panel.items), todo_page.ITEMS_MAX)
        self.assertFalse(panel.limit_hint.isHidden())
        self.assertIn(str(todo_page.ITEMS_MAX), panel.limit_hint.text())
        win._on_data_tab("detail")
        win._on_todo_items([{"text": "x", "done": False, "important": False}])
        self.assertEqual(win._view_page, "todo")
        self.assertEqual(win.data_seg.active, "preview")

    def test_l7_perf_module_removed(self):
        self.assertIsNone(importlib.util.find_spec("qt.perf"))
        import qt.main as qm
        src = Path(qm.__file__).read_text(encoding="utf-8")
        self.assertNotIn("EPAPER_QT_MARKS", src)
        self.assertNotIn("perf.mark", src)

    def test_l8_ui_only_studio_change_does_not_tell_worker(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
        cfg = win._studio_page.controller.to_config()
        win._session.remember_v2(studio=copy.deepcopy(cfg))
        ui = dict(cfg.get("ui") or {})
        ui["right_w"] = 444
        cfg["ui"] = ui
        with mock.patch.object(ctl, "set_studio_cfg") as set_cfg, \
                mock.patch.object(ctl.saver, "save") as save:
            win._on_studio_config(cfg)
        set_cfg.assert_not_called()
        save.assert_called_once()
        cfg2 = json.loads(json.dumps(cfg))
        cfg2["layouts"]["main"]["elements"][0]["x"] += 1
        with mock.patch.object(ctl, "set_studio_cfg") as set_cfg:
            win._on_studio_config(cfg2)
        set_cfg.assert_called_once()

    def test_l9_close_checks_thread_pool_and_stops_renderers(self):
        from qt.controller import AppController
        cfg, path, _root = self.temp_cfg()
        ctl = AppController(cfg, path, self.app)
        with mock.patch.object(ctl.pool, "waitForDone", return_value=False), \
                mock.patch.object(ctl.saver, "wait"), \
                self.assertLogs("epaper_host.qt", level="WARNING") as logs:
            ctl.close()
        self.assertTrue(any("后台渲染" in line for line in logs.output))
        q = __import__("queue").Queue()
        r = helpers.PreviewRenderer(["x"], q, render_fn=lambda *a: (None, ""))
        r.stop()
        self.assertFalse(r.submit(b"x", True))
        w = helpers.WeatherPreviewer(None, q)
        w.stop()
        w.request(None)

    def test_l10_window_construction_does_not_write_transport(self):
        from qt.controller import ConfigSaver
        with mock.patch.object(ConfigSaver, "save") as save:
            win, ctl, path, _ = self.make_window()
            transport_saves = [c for c in save.call_args_list
                              if (c.kwargs.get("updates") or {}).get("transport")]
            self.assertEqual(transport_saves, [])
            win.wifi_radio.setChecked(True)
            self.app.processEvents()
            transport_saves = [c for c in save.call_args_list
                              if (c.kwargs.get("updates") or {}).get("transport") == "wifi"]
            self.assertTrue(transport_saves)

    def test_l11_unused_state_removed(self):
        from qt.controller import AppController
        win, ctl, path, _ = self.make_window()
        self.assertFalse(hasattr(win, "_storage"))
        self.assertFalse(hasattr(win._preview_page, "_last_image"))
        self.assertFalse(hasattr(win._preview_page, "set_push_enabled"))
        self.assertFalse(hasattr(ctl, "detail_raw"))
        self.assertFalse(hasattr(ctl, "build_live_messages"))
        self.assertFalse(hasattr(ctl.session, "render_dashboard"))
        self.assertFalse(hasattr(AppController, "build_live_messages"))

    def test_l12_theme_pixmap_cache(self):
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        a = theme.pixmap("dash", 20, "#111111")
        b = theme.pixmap("dash", 20, "#111111")
        self.assertIs(a, b)
        self.assertFalse(a.isNull())

    def test_l13_found_boards_restored_after_rebuild(self):
        win, ctl, path, _ = self.make_window()
        ctl.session.found = [{"name": "desk", "ip": "192.168.1.5", "port": 7330, "id": "b1"}]
        win._discard_ui()
        _flush_deferred(self.app)
        win.build_ui()
        self.app.processEvents()
        self.assertGreaterEqual(win.addr_box.count(), 1)
        self.assertIn("desk", win.addr_box.currentText())

    def test_l14_conn_hint_refreshes_with_connection_state(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        ctl.session.conn_error = True
        win._sync_conn_widgets()
        self.assertIn("连不上", win.conn_hint.text())
        self.assertTrue(win.conn_hint.isVisible())
        ctl.session.conn_error = False
        win._sync_conn_widgets()
        self.assertNotIn("连不上", win.conn_hint.text())

    def test_l1_log_replay_after_tray_does_not_duplicate(self):
        cfg = base_cfg(tray_release_min=-1)
        win, ctl, path, _ = self.make_window(cfg, fake_tray=True)
        win._tiles.expand("log")
        win._log_panel.clear()
        win._log_handler.emit(logging.LogRecord("epaper_host", logging.INFO, __file__, 1,
                                                "第一次", (), None))
        win._drain_log()
        self.assertIn("第一次", win._log_panel.text.toPlainText())
        win._hide_to_tray()
        win._log_handler.emit(logging.LogRecord("epaper_host", logging.INFO, __file__, 2,
                                                "隐藏期间", (), None))
        win._refresh_ports = lambda *a, **k: None
        win._schedule_preview = lambda *a, **k: None
        win._refresh_detail = lambda *a, **k: None
        ctl.refresh_data = lambda *a, **k: None
        win.show_window()
        text = win._log_panel.text.toPlainText()
        self.assertEqual(text.count("第一次"), 1)
        self.assertIn("隐藏期间", text)

    def test_l3_background_studio_frame_updates_cached_image(self):
        from PySide6.QtGui import QImage
        win, ctl, path, _ = self.make_window()
        img = QImage(8, 8, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        gen = ctl._next_img_gen("studio")
        ctl._on_decoded(img, "studio", "studio_auto", gen, "已后台更新画布")
        self.assertIs(win._studio_image, img)
        win._todo_dirty = True
        win._on_other(("todo_auto", {"ok": True}))
        self.assertFalse(win._todo_dirty)

    def test_l7_old_firmware_without_wifi_cannot_provision(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        ctl.session.wifi_note = "固件不支持 Wi-Fi（需 1.3.0 以上）"
        self.assertFalse(win.can_provision())
        ctl.session.wifi_note = ""
        self.assertTrue(win.can_provision())

    def test_l8_default_port_does_not_swallow_other_ports(self):
        win, ctl, path, _ = self.make_window()
        win.on_board_connected("192.168.1.5", discovery.DEFAULT_TCP_PORT)
        self.assertEqual(win._session.cfg["wifi_addr"], "192.168.1.5")
        win.on_board_connected("192.168.1.5", 1883)
        self.assertEqual(win._session.cfg["wifi_addr"], "192.168.1.5:1883")

    def test_l10_selecting_studio_preview_renders_push_layout(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_page_tile("studio")
        self.assertIsNone(win._studio_page)          # 预览渲染推送布局，不需要加载工坊
        self.assertTrue(win._studio_render_pending or win._studio_image is not None)

    def test_l11_sidebar_has_only_outer_scroll(self):
        win, ctl, path, _ = self.make_window()
        self.assertIsNone(win._tiles._scroll)
        from qt.widgets import TileAccordion
        acc = TileAccordion(win._theme, scroll=False)
        self.assertIsNone(acc._scroll)
        acc.deleteLater()

    def test_l13_manual_expand_survives_narrow_resize(self):
        win, ctl, path, _ = self.make_window()
        win.resize(1000, 800)
        win._apply_narrow_sidebar()
        self.assertTrue(win.sidebar.collapsed)
        win._toggle_sidebar_hotkey()
        self.assertFalse(win.sidebar.collapsed)
        win._apply_narrow_sidebar()
        self.assertFalse(win.sidebar.collapsed, "手动展开后不能被下一次 resize 自动收起")
        win.resize(1420, 900)
        win._apply_narrow_sidebar()
        self.assertFalse(win.sidebar.collapsed)

    def test_l14_disconnect_clears_refresh_state_immediately(self):
        win, ctl, path, _ = self.make_window()
        _connected(win, ctl)
        win._begin_refresh("page")
        self.assertTrue(win._refreshing)
        win._on_status("error", "连接断开")
        self.assertFalse(win._refreshing)
        self.assertFalse(win._refresh_timer.isActive())
        win._begin_refresh("page")
        win._on_link(None, None)
        self.assertFalse(win._refreshing)

    def test_l15_empty_port_config_matches_tk_auto(self):
        from types import SimpleNamespace
        win, ctl, path, _ = self.make_window()
        ports = [SimpleNamespace(device="COM9", vid=0x303A, pid=0x1001,
                                 description="USB JTAG/serial debug unit", manufacturer="Espressif")]
        win._on_ports(ports, initial=True)
        self.assertEqual(win.port_box.currentText(), "自动")
        self.assertIsNone(win._selected_port())
        win.port_box.setCurrentIndex(1)
        self.assertEqual(win._selected_port(), "COM9")


if __name__ == "__main__":
    unittest.main()
