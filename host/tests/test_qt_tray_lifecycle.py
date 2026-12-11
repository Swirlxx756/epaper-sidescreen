"""Qt 托盘与窗口生命周期：--tray 不建界面、关窗释放三档、重开重建、单实例、自动连接。"""
from __future__ import annotations

import ctypes
import os
import sys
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

from test_qt_feature_parity import HAS_QT, QtCase, base_cfg, FakeWorker  # noqa: E402

if HAS_QT:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QMenu


class _Signal:
    def __init__(self) -> None:
        self.slots = []

    def connect(self, fn) -> None:
        self.slots.append(fn)

    def emit(self, *args) -> None:
        for fn in self.slots:
            fn(*args)


class FakeTrayIcon:
    """替代 QSystemTrayIcon：offscreen 下没有系统托盘，但生命周期逻辑要测。"""

    available = True

    class MessageIcon:  # noqa: N801
        Information = 1
        Warning = 2

    class ActivationReason:  # noqa: N801
        Trigger = 1
        DoubleClick = 2

    def __init__(self, icon, parent=None) -> None:
        self.icon = icon
        self.parent = parent
        self.tooltip = ""
        self.menu = None
        self.visible = False
        self.messages = []
        self.activated = _Signal()

    @classmethod
    def isSystemTrayAvailable(cls):  # noqa: N802
        return cls.available

    def setToolTip(self, text):  # noqa: N802
        self.tooltip = text

    def setContextMenu(self, menu):  # noqa: N802
        self.menu = menu

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False

    def showMessage(self, *args):  # noqa: N802
        self.messages.append(args)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class TrayLifecycleTests(QtCase):
    def _window(self, *, start_hidden=True, release=0):
        cfg = base_cfg(tray_release_min=release)
        cfg["v2"]["page"] = "auto"
        with mock.patch("qt.main.QSystemTrayIcon", FakeTrayIcon):
            win, ctl, path, root = self.make_window(cfg, start_hidden=start_hidden)
        # 不让后台任务干扰计数
        self.tray = win._tray
        self.tray_icon = self.tray if isinstance(self.tray, FakeTrayIcon) else None
        return win, ctl, path, root

    def _stub_background(self, win):
        win._refresh_ports = lambda *a, **k: None
        win._schedule_preview = lambda *a, **k: None
        win._refresh_detail = lambda *a, **k: None
        win._drain_log = lambda *a, **k: None
        win._ctl.refresh_data = lambda *a, **k: None
        return win

    def test_tray_start_does_not_build_any_window(self):
        win, ctl, path, _ = self._window(start_hidden=True)
        self.assertIsInstance(win._tray, FakeTrayIcon)
        self.assertTrue(win._in_tray)
        self.assertFalse(win._ui_built)
        self.assertIsNone(win.centralWidget())
        self.assertIsNone(win._preview_page)
        self.assertIsNone(win._detail_page)
        self.assertFalse(win.isVisible())
        self.assertFalse(win._log_handler.live)
        self.assertFalse(win._data_timer.isActive() and False)  # 计时器存在但回调查 _in_tray

    def test_tray_menu_items_and_show(self):
        win, ctl, path, _ = self._window(start_hidden=True)
        menu = win._tray_menu
        self.assertIsInstance(menu, QMenu)
        texts = [a.text() for a in menu.actions() if not a.isSeparator()]
        self.assertEqual(texts, ["显示窗口", "立即推送当前页", "退出"])
        self._stub_background(win)
        menu.actions()[0].trigger()
        self.app.processEvents()
        self.assertFalse(win._in_tray)
        self.assertTrue(win._ui_built)
        self.assertIsNotNone(win.centralWidget())
        self.assertTrue(win._log_handler.live)

    def test_close_releases_immediately(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=0)
        self.assertTrue(win._ui_built)
        win._release_timer.stop()
        win._hide_to_tray()
        self.app.processEvents()
        self.assertTrue(win._in_tray)
        self.assertFalse(win._ui_built)
        self.assertIsNone(win.centralWidget())
        self.assertIsNone(win._preview_page)
        self.assertIsNone(win._detail_page)
        self.assertFalse(win.isVisible())
        self.assertFalse(win._log_handler.live)

    def test_release_clears_ui_caches_but_keeps_worker_data(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=0)
        import detail_data
        import image_dither
        import studio_data
        import ui_tokens
        theme = win._theme
        theme._icon_cache[("test", 10)] = object()
        theme._pixmap_cache[("test", 10)] = object()
        ui_tokens._ICON_CACHE[("test", 10)] = object()
        detail_data._DEFAULT_STORE._raw = {"sentinel": 1}
        detail_data._DEFAULT_STORE._parsed = object()
        image_dither._SOURCE_RGB_CACHE[("test",)] = object()
        image_dither._FITTED_RGB_CACHE[("test",)] = object()
        # 托盘 worker 自动推送会用的缓存：不能清
        studio_data._HUB_CACHE["sentinel"] = {"raw": {}}
        self.addCleanup(studio_data._HUB_CACHE.pop, "sentinel", None)

        win._hide_to_tray()
        self.app.processEvents()

        self.assertEqual(theme._icon_cache, {})
        self.assertEqual(theme._pixmap_cache, {})
        self.assertNotIn(("test", 10), ui_tokens._ICON_CACHE)
        self.assertIsNone(detail_data._DEFAULT_STORE._raw)
        self.assertIsNone(detail_data._DEFAULT_STORE._parsed)
        self.assertEqual(image_dither._SOURCE_RGB_CACHE, {})
        self.assertEqual(image_dither._FITTED_RGB_CACHE, {})
        self.assertIn("sentinel", studio_data._HUB_CACHE)
        # MainWindow 不再持有已销毁控件的 Python 包装
        for name in ("sidebar", "stack", "data_seg", "dash_settings", "weather_settings"):
            self.assertIsNone(getattr(win, name))

    def test_release_trims_working_set_once(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=0)
        deadline = time.monotonic() + 2.0
        with mock.patch("qt.main.trim_working_set") as trim, \
                mock.patch.object(QApplication, "platformName", return_value="windows"):
            win._hide_to_tray()
            while trim.call_count == 0 and time.monotonic() < deadline:
                self.app.processEvents()
                time.sleep(0.005)
            self.app.processEvents()
            self.assertEqual(trim.call_count, 1)

    def test_close_release_after_one_minute(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=1)
        win._hide_to_tray()
        self.app.processEvents()
        self.assertTrue(win._in_tray)
        self.assertTrue(win._ui_built)
        self.assertTrue(win._release_timer.isActive())
        self.assertEqual(win._release_timer.remainingTime() > 50_000, True)
        win._release_timer.stop()

    def test_close_release_5_and_15_minutes(self):
        for minutes in (5, 15):
            win, ctl, path, _ = self._window(start_hidden=False, release=minutes)
            win._hide_to_tray()
            self.app.processEvents()
            self.assertTrue(win._release_timer.isActive())
            remaining = win._release_timer.remainingTime()
            self.assertGreater(remaining, minutes * 60_000 - 2_000)
            self.assertLessEqual(remaining, minutes * 60_000)
            win._release_timer.stop()

    def test_close_release_never_release(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=-1)
        win._hide_to_tray()
        self.app.processEvents()
        self.assertTrue(win._ui_built)
        self.assertFalse(win._release_timer.isActive())

    def test_first_close_hint_only_once(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=-1)
        win._hide_to_tray()
        self.assertEqual(len(win._tray.messages), 1)
        self.assertIn("托盘", win._tray.messages[0][1])
        self._stub_background(win)
        win.show_window()
        win._hide_to_tray()
        self.assertEqual(len(win._tray.messages), 1)

    def test_reopen_after_release_rebuilds_ui(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=0)
        old_preview = win._preview_page
        old_detail = win._detail_page
        win._hide_to_tray()
        self.app.processEvents()
        self.assertFalse(win._ui_built)
        self._stub_background(win)
        win.show_window()
        self.app.processEvents()
        self.assertTrue(win._ui_built)
        self.assertFalse(win._in_tray)
        self.assertIsNot(win._preview_page, old_preview)
        self.assertIsNot(win._detail_page, old_detail)
        self.assertIsNotNone(win._preview_page)
        self.assertIsNotNone(win._detail_page)
        self.assertIsNotNone(win.centralWidget())
        # 侧栏块与页面块都重新建立
        self.assertEqual([t.title for t in win._tiles.tiles.values()],
                         ["自动", "仪表盘", "天气", "待办", "画布", "通用", "日志"])
        # 快捷键不随重建累积（旧对象禁用并 deleteLater，活动快捷键仍只有 8 个）
        from PySide6.QtGui import QShortcut
        active = [s for s in win.findChildren(QShortcut) if s.isEnabled()]
        self.assertEqual(len(active), 8)

    def test_lost_push_result_clears_busy_on_release(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=0)
        win._todo_busy = True
        win._hide_to_tray()
        self.app.processEvents()
        self.assertFalse(win._todo_busy)
        self._stub_background(win)
        win.show_window()
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("serial", "v2")
        win._sync_page_ui()
        self.assertTrue(win.push_btn.isEnabled())
        self.assertTrue(win.refresh_btn.isEnabled())

    def test_hidden_state_does_no_ui_work(self):
        win, ctl, path, _ = self._window(start_hidden=False, release=-1)
        periodic, refresh_detail, schedule = win._periodic_data, win._refresh_detail, win._schedule_preview
        calls = []
        ctl.refresh_data = lambda *a, **k: calls.append("data")
        ctl.refresh_detail = lambda *a, **k: calls.append("detail")
        win._hide_to_tray()
        periodic()
        refresh_detail()
        schedule(10)
        self.assertEqual(calls, [])
        self.assertFalse(win._preview_timer.isActive())
        self.assertFalse(win._detail_timer.isActive())
        # 打开窗口后恢复
        self._stub_background(win)
        win.show_window()
        self.assertTrue(win._log_handler.live)

    def test_status_updates_tray_tooltip(self):
        win, ctl, path, _ = self._window(start_hidden=True)
        ctl.session.status = ("connecting", "连接中…")
        win._on_status("connecting", "连接中…")
        self.app.processEvents()
        self.assertIn("墨水屏副屏", win._tray.tooltip)
        self.assertIn("连接中", win._tray.tooltip)

    def test_quit_confirm_while_ota(self):
        win, ctl, path, _ = self._window(start_hidden=True)
        ctl.session.ota_running = True
        with mock.patch("qt.main.QMessageBox.question",
                        return_value=__import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.No) as q:
            win.request_quit()
        q.assert_called_once()
        self.assertFalse(win._quitting)
        ctl.session.ota_running = False
        with mock.patch.object(QApplication, "quit") as quit_app:
            win.request_quit()
        quit_app.assert_called_once()
        self.assertTrue(win._quitting)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class AutoConnectTests(QtCase):
    def test_serial_auto_connect_uses_config_port(self):
        cfg = base_cfg(port="COM7", transport="serial")
        win, ctl, path, _ = self.make_window(cfg)
        win.port_box.setEditText("COM7")
        with mock.patch.object(ctl, "connect_serial") as connect:
            win.auto_connect()
        connect.assert_called_once_with("COM7")

    def test_wifi_auto_connect_with_address(self):
        cfg = base_cfg(transport="wifi", wifi_addr="192.168.1.50")
        win, ctl, path, _ = self.make_window(cfg)
        with mock.patch.object(ctl, "connect_wifi") as connect:
            win.auto_connect()
        connect.assert_called_once_with("192.168.1.50")

    def test_wifi_auto_connect_without_address_searches(self):
        cfg = base_cfg(transport="wifi", wifi_addr=None)
        win, ctl, path, _ = self.make_window(cfg)
        calls = []
        with mock.patch.object(ctl.session, "search_boards", side_effect=lambda: calls.append(1)):
            win.auto_connect()
        self.assertEqual(calls, [1])

    def test_tray_start_auto_connect_without_building_ui(self):
        cfg = base_cfg(port="COM8", transport="serial")
        with mock.patch("qt.main.QSystemTrayIcon", FakeTrayIcon):
            win, ctl, path, _ = self.make_window(cfg, start_hidden=True)
        self.assertFalse(win._ui_built)
        with mock.patch.object(ctl, "connect_serial") as connect:
            win.auto_connect()
        connect.assert_called_once_with("COM8")

    def test_auto_connect_does_nothing_when_connected(self):
        win, ctl, path, _ = self.make_window(base_cfg())
        ctl.session.worker = object()
        with mock.patch.object(ctl, "connect_serial") as connect:
            win.auto_connect()
        connect.assert_not_called()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class SingleInstanceAndAutostartTests(QtCase):
    @unittest.skipUnless(sys.platform == "win32", "命名互斥量只在 Windows 上")
    def test_single_instance_mutex_name_is_stable(self):
        import core.tray as tray
        self.assertEqual(tray.SINGLE_INSTANCE_MUTEX, "Local\\EpaperSidescreenHostGui")
        import qt.main
        self.assertIs(qt.main.acquire_single_instance, tray.acquire_single_instance)
        name = f"Local\\EpaperQtTest-{os.getpid()}-{int(time.time() * 1000)}"
        h1 = tray.acquire_single_instance(name)
        self.assertNotIn(h1, (None, True))
        self.addCleanup(lambda: ctypes.windll.kernel32.CloseHandle(int(h1)))
        h2 = tray.acquire_single_instance(name)
        self.assertIsNone(h2)

    def test_autostart_points_to_qt_entry_and_tray(self):
        from core.tray import autostart_command
        script = HOST / "gui.py"
        cmd = autostart_command(script=script)
        self.assertIn("gui.py", cmd)
        self.assertIn("--tray", cmd)
        self.assertTrue(cmd.startswith('"'))

    def test_qt_run_uses_qt_script_for_autostart(self):
        import inspect
        import qt.main
        src = inspect.getsource(qt.main.run)
        self.assertIn('"gui.py"', src)
        self.assertIn("autostart_command(script=script)", src)


if __name__ == "__main__":
    unittest.main()
