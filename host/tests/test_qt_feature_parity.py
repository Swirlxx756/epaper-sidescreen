"""Qt 版功能对照：连接 / 推送 / 预览 / 侧栏 / 天气 / 待办 / 日志 / 配网。

全部用例 offscreen 运行，配置写在临时目录，不碰用户 config.json，不连真实板子。
"""
from __future__ import annotations

import copy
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
sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent, QFontDatabase, QImage, QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QLabel, QLineEdit, QListWidget, QMenu, QMessageBox,
        QPushButton, QRadioButton, QSpinBox, QToolButton,
    )
    HAS_QT = True
except Exception:  # noqa: BLE001
    HAS_QT = False

FIXTURE_TM = HOST / "tests" / "fixtures" / "hub-devices.detail.json"


def ensure_app():
    """进程内唯一的 QApplication；offscreen 平台没有字体库，手动注册 Windows 字体。"""
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    if not getattr(app, "_epaper_fonts_loaded", False):
        for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "segoeuib.ttf",
                     "bahnschrift.ttf", "consola.ttf", "seguisym.ttf"):
            path = Path("C:/Windows/Fonts") / name
            if path.exists():
                QFontDatabase.addApplicationFont(str(path))
        app._epaper_fonts_loaded = True
    return app


def base_cfg(**overrides) -> dict:
    import epaper_host as host
    cfg = copy.deepcopy(host.DEFAULT_CONFIG)
    cfg.update({
        "port": None,
        "transport": "serial",
        "wifi_addr": None,
        "ota_token": None,
        "tray_release_min": 0,
    })
    v2 = copy.deepcopy(host.DEFAULT_V2)
    v2["tm_file"] = str(FIXTURE_TM)
    cfg["v2"] = v2
    cfg.update(overrides)
    return cfg


class FakeTray:
    def __init__(self) -> None:
        self.messages: list[tuple] = []
        self.tooltip = ""
        self.hidden = False

    def setToolTip(self, text: str) -> None:  # noqa: N802
        self.tooltip = text

    def showMessage(self, *args) -> None:  # noqa: N802
        self.messages.append(args)

    def hide(self) -> None:
        self.hidden = True

    def setContextMenu(self, menu) -> None:  # noqa: N802
        self.menu = menu


class RecordingMenu(QMenu):
    """QMenu.exec 是 C++ 槽，mock.patch.object 拦不住；用子类覆盖 exec 来非阻塞地截获菜单。"""

    last: "RecordingMenu | None" = None

    def exec(self, *args, **kwargs):  # noqa: A003 - Qt 命名
        type(self).last = self
        return None


class FakeWorker:
    """只满足 session 的「已连接」判定与几个 request_* 调用。"""

    def __init__(self) -> None:
        self.commands: list[tuple] = []
        self.options: list[dict] = []
        self.resets = 0
        self.stopped = False

    def request_command(self, tag, msg, timeout=5.0) -> None:
        self.commands.append((tag, msg, timeout))

    def request_options(self, **values) -> None:
        self.options.append(values)

    def request_reset(self) -> None:
        self.resets += 1

    def request_weather(self, opts) -> None:
        pass

    def request_studio(self, **values) -> None:
        pass

    def request_ota(self, image, token) -> None:
        pass

    def stop(self) -> None:
        self.stopped = True

    def join(self, timeout=None) -> None:
        pass


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class QtCase(unittest.TestCase):
    """临时配置 + 离屏主窗口的公共夹具。"""

    @classmethod
    def setUpClass(cls):
        cls.app = ensure_app()

    # -- 临时配置 -----------------------------------------------------------
    def temp_cfg(self, cfg: dict | None = None) -> tuple[dict, Path, Path]:
        root = Path(tempfile.mkdtemp(prefix="epaper-qt-test-"))
        self.addCleanup(lambda: shutil.rmtree(root, ignore_errors=True))
        cfg = copy.deepcopy(cfg if cfg is not None else base_cfg())
        path = root / "config.json"
        path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        return cfg, path, root

    def wait_config(self, path: Path, predicate, timeout: float = 3.0) -> dict:
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            self.app.processEvents()
            try:
                last = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                last = None
            if last is not None and predicate(last):
                return last
            time.sleep(0.02)
        self.fail(f"config 没有在 {timeout}s 内写入期望值，最后内容：{last!r}")

    # -- 主窗口 -------------------------------------------------------------
    def make_window(self, cfg: dict | None = None, *, dark: bool = False,
                    fake_tray: bool = False, start_hidden: bool = False,
                    auto_connect: bool = False, autostart=None, design_size: bool = True):
        from qt.controller import AppController
        from qt.main import MainWindow
        from qt.theme import build_theme

        cfg, path, root = self.temp_cfg(cfg)
        theme = build_theme(dark=dark, scale=1.0)
        self.use_theme(theme)
        ctl = AppController(cfg, path, self.app)
        patches = [mock.patch.object(MainWindow, "_after_show", lambda self: None)]
        if fake_tray:
            def _tray(self):
                self._tray = FakeTray()
                self._tray_menu = QMenu()
            patches.append(mock.patch.object(MainWindow, "_build_tray", _tray))
        for p in patches:
            p.start()
        try:
            win = MainWindow(ctl, theme, start_hidden=start_hidden,
                             auto_connect=auto_connect, autostart=autostart)
        finally:
            for p in reversed(patches):
                p.stop()
        # 离屏平台默认屏只有 800×800，窗口会被夹到最小 900（<1100 会触发窄窗自动收侧栏）。
        # 测试统一用设计稿的 1420×900，避免侧栏被自动收起后 isVisible() 全是 False。
        if design_size:
            win.resize(1420, 900)
            win._save_geometry(wait=True)
        win._data_timer.stop()
        win._log_timer.stop()
        self.app.processEvents()
        self.addCleanup(self._teardown_window, win, ctl)
        return win, ctl, path, root

    def _teardown_window(self, win, ctl) -> None:
        try:
            win._release_timer.stop()
            win._preview_timer.stop()
            win._detail_timer.stop()
            win._resize_timer.stop()
            win._refresh_timer.stop()
            win._data_timer.stop()
            win._log_timer.stop()
            for attr in ("weather_settings", "_weather"):
                w = getattr(win, attr, None)
                if w is not None and hasattr(w, "shutdown"):
                    w.shutdown()
            if win._ui_built:
                win._discard_ui()
            try:
                ctl.close()
            except Exception:  # noqa: BLE001
                pass
            try:
                import core.helpers as helpers
                helpers.detach_log_handler(win._log_handler)
            except Exception:  # noqa: BLE001
                pass
            if getattr(win, "_tray", None) is not None:
                try:
                    win._tray.hide()
                except Exception:  # noqa: BLE001
                    pass
            win.deleteLater()
            self.app.processEvents()
        except Exception:  # noqa: BLE001 - 清理失败不应掩盖真正的断言
            pass

    def use_theme(self, theme) -> None:
        # setStyleSheet 会让 Qt 重新 polish 全应用的所有控件；测试里反复设置会越来越慢。
        # 同一套主题只设一次（真实程序也是启动时设一次）。
        key = (bool(theme.dark), round(float(theme.scale), 2))
        if getattr(self.app, "_epaper_theme_key", None) == key:
            return
        self.app.setStyleSheet(theme.stylesheet())
        self.app.setFont(theme.font())
        self.app._epaper_theme_key = key

    # -- 小工具 -------------------------------------------------------------
    def click(self, widget) -> None:
        if isinstance(widget, QToolButton):
            widget.click()
        elif isinstance(widget, QCheckBox):
            widget.click()
        elif hasattr(widget, "click"):
            widget.click()

    def set_combo(self, box: QComboBox, data) -> None:
        idx = box.findData(data)
        self.assertGreaterEqual(idx, 0, f"{data!r} 不在下拉框里")
        box.setCurrentIndex(idx)

    def send_key(self, widget, key, mods=Qt.KeyboardModifier.NoModifier) -> None:
        self.app.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, key, mods))


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class ConnectionTests(QtCase):
    def test_sidebar_pages_and_transport_switch(self):
        win, ctl, path, _ = self.make_window()
        self.assertEqual([t.title for t in win._tiles.tiles.values()],
                         ["自动", "仪表盘", "天气", "待办", "画布", "通用", "日志"])
        self.assertEqual(win.data_seg._items,
                         [("preview", "屏幕预览"), ("studio", "画布工坊"), ("detail", "数据明细")])
        # 默认 USB：端口框可见，IP 框隐藏
        self.assertFalse(win.port_box.isHidden())
        self.assertTrue(win.addr_box.isHidden())
        win.wifi_radio.setChecked(True)
        self.app.processEvents()
        self.assertTrue(win.port_box.isHidden())
        self.assertFalse(win.addr_box.isHidden())
        self.assertTrue(win.scan_btn.isHidden())
        self.assertFalse(win.search_btn.isHidden())
        self.assertEqual(ctl.session.cfg["transport"], "wifi")
        self.wait_config(path, lambda d: d.get("transport") == "wifi")
        self.assertFalse(ctl.session.cfg["v2"].get("_epaper_test"))

    def test_refresh_ports_populates_combo_and_hint(self):
        from types import SimpleNamespace
        win, ctl, path, _ = self.make_window()
        ports = [SimpleNamespace(device="COM9", vid=0x303A, pid=0x1001,
                                 description="USB JTAG/serial debug unit", manufacturer="Espressif")]
        win._on_ports(ports, initial=True)
        self.assertEqual(win.port_box.itemText(0), "自动")
        self.assertEqual(win.port_box.count() >= 2, True)
        self.assertEqual(win.port_box.currentText(), "自动")
        win.port_box.setCurrentIndex(1)
        self.assertEqual(win._selected_port(), "COM9")
        self.assertFalse(win.conn_hint.isVisible())
        # 没有串口时提示
        win._on_ports([], initial=False)
        self.assertEqual(win.conn_hint.text(), "没有找到串口")
        self.assertTrue(win.conn_hint.isVisible())

    def test_scan_and_search_are_background_actions(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(ctl, "start_task") as start:
            win.scan_btn.click()
            self.assertTrue(start.called)
        calls = []
        with mock.patch.object(ctl.session, "search_boards", side_effect=lambda: calls.append(1)):
            win.search_btn.click()
        self.assertEqual(calls, [1])
        self.assertFalse(win.search_btn.isEnabled())
        win._on_found([{"name": "desk", "ip": "192.168.1.5", "port": 7330, "id": "b1"}])
        self.assertTrue(win.search_btn.isEnabled())
        self.assertGreaterEqual(win.addr_box.count(), 1)

    def test_connect_and_disconnect_flow(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(ctl, "connect_serial") as connect:
            win.toggle_connection()
        connect.assert_called_once()
        # 模拟已建 worker：按钮变断开、输入锁定
        ctl.session.worker = FakeWorker()
        win._sync_conn_widgets()
        self.assertEqual(win.conn_btn.text(), "断开")
        self.assertFalse(win.port_box.isEnabled())
        with mock.patch.object(ctl, "disconnect") as disconnect:
            win.toggle_connection()
        disconnect.assert_called_once()
        self.assertEqual(win.conn_btn.text(), "断开中…")
        ctl.session.worker = None
        win._on_worker_done()
        self.assertEqual(win.conn_btn.text(), "连接")
        self.assertTrue(win.port_box.isEnabled())

    def test_wifi_without_address_is_refused(self):
        win, ctl, path, _ = self.make_window()
        win.wifi_radio.setChecked(True)
        win.toggle_connection()
        self.assertIn("搜索", win.status_label.text())
        self.assertIsNone(ctl.session.worker)

    def test_conn_menu_has_wifi_and_ota_entries(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch("qt.main.QMenu", RecordingMenu):
            win._show_conn_menu()
        menu = RecordingMenu.last
        self.assertIsNotNone(menu)
        actions = [(a.text(), a.isEnabled()) for a in menu.actions()]
        texts = [t for t, _ in actions]
        self.assertIn("推送 / 配置 Wi-Fi…", texts)
        self.assertIn("升级固件…", texts)
        self.assertFalse(dict(actions)["升级固件…"])   # 未连接时不可用
        menu.deleteLater()

    def test_ota_entry_is_guarded(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch("qt.main.ask_ota_file") as ask:
            win.start_ota()
        ask.assert_not_called()
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("tcp", "v2")
        ctl.session.cfg["ota_token"] = "t"
        self.assertTrue(win.can_ota())
        with mock.patch("qt.main.ask_ota_file", return_value="") as ask:
            win.start_ota()
        ask.assert_called_once()

    def test_ota_progress_and_done_update_ui(self):
        win, ctl, path, _ = self.make_window()
        win._on_other(("ota", "progress", 37, 100))
        self.app.processEvents()
        self.assertEqual(win.ota_bar.value(), 37)
        self.assertTrue(win.ota_bar.isVisible())
        self.assertIn("37%", win.status_label.text())
        win._on_other(("ota", "done", {"ok": True}))
        self.app.processEvents()
        self.assertFalse(ctl.session.ota_running)
        self.assertFalse(win.ota_bar.isVisible())
        self.assertIn("升级完成", win.status_label.text())
        win._on_other(("ota", "done", {"ok": False, "err": "bad_image"}))
        self.app.processEvents()
        self.assertIn("固件", win.status_label.text())

    def test_ota_file_confirm_and_request(self):
        win, ctl, path, root = self.make_window()
        worker = FakeWorker()
        ctl.session.worker = worker
        ctl.session.link_info = ("tcp", "v2")
        ctl.session.cfg["ota_token"] = "tok"
        fw = root / "fw.bin"
        fw.write_bytes(b"\xe9" + b"\x00" * 2048)
        requested = []
        ctl.session.request_ota = lambda image, token: requested.append((len(image), token))
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("qt.main.ask_ota_file", return_value=str(fw)), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            win.start_ota()
        self.assertEqual(requested, [])
        self.assertFalse(ctl.session.ota_running)
        with mock.patch("qt.main.ask_ota_file", return_value=str(fw)), \
                mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win.start_ota()
        self.assertEqual(len(requested), 1)
        self.assertTrue(ctl.session.ota_running)
        self.assertTrue(win.ota_bar.isVisible())
        self.assertIn("0%", win.status_label.text())

    def test_firmware_warning_banner(self):
        import core.helpers as helpers
        win, ctl, path, _ = self.make_window()
        win._on_fw("1.0.0")
        self.app.processEvents()
        self.assertFalse(win.fw_warn.isHidden())
        self.assertIn(helpers.SOURCE_FW_VERSION, win.fw_warn.text())
        win._on_fw(helpers.SOURCE_FW_VERSION)
        self.assertTrue(win.fw_warn.isHidden())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class PushAndPreviewTests(QtCase):
    def _connected(self, win, ctl):
        worker = FakeWorker()
        ctl.session.worker = worker
        ctl.session.link_info = ("serial", "v2")
        return worker

    def test_push_page_and_push_refresh_payload(self):
        import todo_page
        win, ctl, path, _ = self.make_window()
        worker = self._connected(win, ctl)
        win._page = "weather"
        win.push_page(False)
        tag, msg, timeout = worker.commands[-1]
        self.assertEqual(tag, "page")
        self.assertEqual(msg[0], todo_page.page_msg("weather", None))
        self.assertEqual(len(msg), 1)
        self.assertGreater(worker.resets, 0)
        worker.commands.clear()
        win.push_page(True)
        tag, msg, _ = worker.commands[-1]
        self.assertEqual(tag, "page")
        self.assertIn(todo_page.refresh_now_msg(), msg)

    def test_push_is_disabled_when_disconnected_or_busy(self):
        win, ctl, path, _ = self.make_window()
        self.assertFalse(win.push_btn.isEnabled())
        win.push_page(True)
        self.assertIn("没连接", win.page_status.text())
        worker = self._connected(win, ctl)
        ctl.session.ota_running = True
        win._sync_page_ui()
        self.assertFalse(win.push_btn.isEnabled())
        ctl.session.ota_running = False
        win._sync_page_ui()
        self.assertTrue(win.push_btn.isEnabled())
        self.assertTrue(worker)

    def test_preview_refresh_icon_and_badge(self):
        win, ctl, path, _ = self.make_window()
        self.assertEqual(win._preview_page.refresh_btn.icon_name, "refresh")
        self.assertIn("F5", win._preview_page.refresh_btn.toolTip())
        self.assertEqual(win._preview_page.refresh_btn.text(), "")
        img = QImage(400, 300, QImage.Format.Format_RGB32)
        img.fill(Qt.GlobalColor.white)
        win._preview_page.show_image(img, "10:00:00 · 测试")
        win._preview_page._rescale_timer.stop()
        win._preview_page._apply_resize()
        self.app.processEvents()
        self.assertIsNotNone(win._preview_page.screen._pm)
        win._preview_page.set_page("auto")
        win._page = "auto"
        ctl.session.link_info = ("serial", "v2")
        self.assertEqual(win._preview_badge("auto"), "已推送到板子")
        self.assertEqual(win._preview_badge("todo"), "未推送")

    def test_refresh_button_reloads_data_and_recovers(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(ctl, "refresh_data") as refresh:
            win._preview_page.refresh_btn.click()
        refresh.assert_called_once()
        self.assertFalse(win._preview_page.refresh_btn.isEnabled())
        win._on_data(None, {})
        self.assertTrue(win._preview_page.refresh_btn.isEnabled())

    def test_hotkeys(self):
        from PySide6.QtGui import QShortcut
        win, ctl, path, _ = self.make_window()
        shortcuts = [s.key().toString() for s in win.findChildren(QShortcut)]
        self.assertIn("F5", shortcuts)
        self.assertIn("Ctrl+1", shortcuts)
        self.assertIn("Ctrl+2", shortcuts)
        self.assertIn("Ctrl+3", shortcuts)
        # 设计规范：Ctrl+P / Ctrl+Shift+P（立即推送）/ Ctrl+B
        self.assertIn("Ctrl+P", shortcuts)
        self.assertIn("Ctrl+Shift+P", shortcuts)
        self.assertIn("Ctrl+B", shortcuts)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class SidebarSettingsTests(QtCase):
    def test_dash_settings_all_controls(self):
        win, ctl, path, _ = self.make_window()
        ds = win.dash_settings
        self.assertEqual([b.text() for b in ds._primary_buttons.values()], ["今日", "累计"])
        ds._primary_buttons["total"].setChecked(True)
        ds.calendar.setChecked(True)
        self.set_combo(ds.models_view, "speed")
        self.set_combo(ds.speed_window, "week")
        self.app.processEvents()
        self.assertEqual(ctl.opts["primary"], "total")
        self.assertTrue(ctl.opts["calendar"])
        self.assertEqual(ctl.opts["models_view"], "speed")
        self.assertEqual(ctl.opts["speed_window"], "week")
        self.assertTrue(ds.speed_window.isEnabled())
        data = self.wait_config(path, lambda d: (d.get("v2") or {}).get("models_view") == "speed")
        self.assertEqual(data["v2"]["primary"], "total")
        self.assertTrue(data["v2"]["calendar"])
        self.assertEqual(data["v2"]["speed_window"], "week")
        self.set_combo(ds.models_view, "share")
        self.assertFalse(ds.speed_window.isEnabled())

    def test_quota_list_reorder_and_visibility(self):
        win, ctl, path, _ = self.make_window()
        ds = win.dash_settings
        self.assertGreater(ds.quota_list.count(), 3)
        # 取消第一家 => 写入 quota_providers（不含它）
        first = ds.quota_list.item(0)
        key = first.data(Qt.ItemDataRole.UserRole)
        first.setCheckState(Qt.CheckState.Unchecked)
        self.app.processEvents()
        self.assertNotIn(key, ctl.opts["quota_providers"])
        self.wait_config(path, lambda d: key not in ((d.get("v2") or {}).get("quota_providers") or []))
        # 恢复默认
        ds.reset_quota()
        self.app.processEvents()
        self.assertIsNone(ctl.opts["quota_providers"])
        # 扫描厂商走后台上报
        with mock.patch.object(ctl, "start_task") as start:
            ds.refresh_catalog()
        self.assertTrue(start.called)
        self.assertIn("扫描", ds.quota_status.text())
        ds._on_catalog("quota_catalog", ["acme"])
        self.assertIn("1", ds.quota_status.text())
        self.assertIn("acme", [ds.quota_list.item(i).data(Qt.ItemDataRole.UserRole)
                               for i in range(ds.quota_list.count())])

    def test_general_settings_items_and_persist(self):
        win, ctl, path, _ = self.make_window()
        g = win.general_settings
        self.assertEqual(g.refresh.count(), len(__import__("dashboard_v2").REFRESH_MINUTES))
        self.set_combo(g.refresh, 10)
        g.mouse.setChecked(True)
        self.set_combo(g.release, 5)
        self.app.processEvents()
        self.assertEqual(ctl.opts["refresh_min"], 10)
        self.assertTrue(ctl.opts["mouse"])
        self.assertEqual(ctl.session.cfg["tray_release_min"], 5)
        data = self.wait_config(path, lambda d: d.get("tray_release_min") == 5)
        self.assertEqual(data["v2"]["refresh_min"], 10)
        self.assertTrue(data["v2"]["mouse"])
        # 三档 + 立即 + 不释放
        values = [g.release.itemData(i) for i in range(g.release.count())]
        self.assertEqual(values, [0, 1, 5, 15, -1])
        # 未连接时配置 Wi-Fi 按钮禁用
        g.set_wifi_enabled(False)
        self.assertFalse(g.wifi_btn.isEnabled())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class WeatherSettingsTests(QtCase):
    def test_sources_and_board_fields(self):
        import weather
        win, ctl, path, _ = self.make_window()
        ws = win.weather_settings
        self.assertEqual([k for k, _ in ws.source_seg._items],
                         [s["id"] for s in weather.WEATHER_SOURCES])
        self.assertEqual(ws.source_seg.active, "board")
        self.assertFalse(ws.board_fields.isHidden())
        ws.source_seg.set_active("host")
        ws._on_source("host")
        self.app.processEvents()
        self.assertTrue(ws.board_fields.isHidden())
        self.assertEqual(ws.state["source"], "host")
        self.wait_config(path, lambda d: ((d.get("v2") or {}).get("weather") or {}).get("source") == "host")

    def test_city_add_select_remove(self):
        win, ctl, path, _ = self.make_window()
        ws = win.weather_settings
        city = {"name": "Adelaide", "country": "Australia", "admin1": "South Australia",
                "lat": -34.93, "lon": 138.6, "tz": "Australia/Adelaide"}
        ws._pick_city(city)
        self.app.processEvents()
        self.assertEqual(len(ws.state["cities"]), 1)
        self.assertEqual(ws.state["current"], 0)
        self.assertIn("Adelaide", ws.city_list.item(0).text())
        self.assertIn("●", ws.city_list.item(0).text())
        self.assertTrue(ws.remove_btn.isEnabled())
        # 再加一个，设为当前，再删
        ws._pick_city({"name": "Melbourne", "lat": -37.8, "lon": 144.9, "country": "Australia"})
        self.assertEqual(len(ws.state["cities"]), 2)
        ws.city_list.setCurrentRow(0)
        ws.select_current()
        self.assertEqual(ws.state["current"], 0)
        ws.city_list.setCurrentRow(1)
        ws.remove_current()
        self.assertEqual(len(ws.state["cities"]), 1)
        self.assertEqual(ws.state["cities"][0]["name"], "Adelaide")
        data = self.wait_config(path, lambda d: len(((d.get("v2") or {}).get("weather") or {}).get("cities") or []) == 1)
        self.assertEqual(data["v2"]["weather"]["cities"][0]["name"], "Adelaide")

    def test_city_popup_keyboard_and_mouse(self):
        from qt.settings import CityPopup
        import weather
        win, ctl, path, _ = self.make_window()
        ws = win.weather_settings
        results = [{"name": "Adelaide", "lat": -34.9, "lon": 138.6, "country": "Australia"},
                   {"name": "Adelaide Hills", "lat": -34.9, "lon": 138.7, "country": "Australia"}]
        ws._show_popup(results, "")
        self.app.processEvents()
        popup = ws._popup
        self.assertIsInstance(popup, CityPopup)
        self.assertTrue(popup.isVisible())
        self.assertEqual(popup.list.count(), 2)
        # ↓ 两次 + ↑ 一次 => 选中第 1 行（从 currentRow=-1 开始）
        self.send_key(ws.city_entry, Qt.Key.Key_Down)
        self.send_key(ws.city_entry, Qt.Key.Key_Down)
        self.send_key(ws.city_entry, Qt.Key.Key_Up)
        self.assertEqual(popup.list.currentRow(), 0)
        self.send_key(ws.city_entry, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertFalse(popup.isVisible())
        self.assertEqual(ws.state["cities"][0]["name"], "Adelaide")
        # 鼠标点选
        ws._show_popup(results, "")
        self.app.processEvents()
        ws._popup._on_click(ws._popup.list.item(1))
        self.app.processEvents()
        self.assertEqual(ws.state["cities"][-1]["name"], "Adelaide Hills")
        # Esc 关闭
        ws._show_popup(results, "")
        self.app.processEvents()
        self.send_key(ws.city_entry, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(ws._popup.isVisible())

    def test_search_error_and_empty_messages(self):
        win, ctl, path, _ = self.make_window()
        ws = win.weather_settings
        ws._search.request = lambda text, cb: cb(text, [], "boom")
        ws._on_type("nowhere")
        self.app.processEvents()
        self.assertTrue(ws._popup.isVisible())
        self.assertTrue(ws._popup.msg.isVisible())
        self.assertIn("搜索失败", ws._popup.msg.text())
        ws._search.request = lambda text, cb: cb(text, [], None)
        ws._on_type("nowhere2")
        self.app.processEvents()
        self.assertIn("没有找到", ws._popup.msg.text())

    def test_weather_keyboard_source_navigation(self):
        """设计规范：分段条可用左右键切换；Tk 版对天气源显式绑定了 Left/Right。"""
        win, ctl, path, _ = self.make_window()
        seg = win.weather_settings.source_seg
        seg.setFocus()
        before = seg.active
        self.send_key(seg, Qt.Key.Key_Right)
        self.app.processEvents()
        self.assertNotEqual(seg.active, before)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class TodoPanelTests(QtCase):
    def _panel(self):
        win, ctl, path, _ = self.make_window()
        return win, ctl, path, win.todo_panel

    def test_add_edit_delete_and_persist(self):
        win, ctl, path, panel = self._panel()
        n0 = len(panel.items)
        panel.add_item()
        self.assertEqual(len(panel.items), n0 + 1)
        self.assertEqual(panel.items[-1]["text"], "新待办")
        panel._editor.setText("买牛奶")
        panel._finish_edit()
        self.assertEqual(panel.items[-1]["text"], "买牛奶")
        self.assertEqual(panel.list.currentRow(), n0)
        panel.delete_current()
        self.assertEqual(len(panel.items), n0)
        data = self.wait_config(
            path, lambda d: isinstance((d.get("v2") or {}).get("todo"), dict)
            and len((d["v2"]["todo"].get("items")) or []) == n0)
        self.assertEqual(len(data["v2"]["todo"]["items"]), n0)

    def test_todo_icons_are_distinct(self):
        win, ctl, path, panel = self._panel()
        self.assertEqual(panel.edit_btn.icon_name, "pencil")
        self.assertEqual(panel.imp_btn.icon_name, "star")
        self.assertEqual(panel.add_btn.icon_name, "plus")
        self.assertNotEqual(panel.edit_btn.icon_name, panel.imp_btn.icon_name)

    def test_done_important_move_and_click_box(self):
        win, ctl, path, panel = self._panel()
        panel.set_items([{"text": "A", "done": False, "important": False},
                         {"text": "B", "done": False, "important": False}])
        panel.list.setCurrentRow(0)
        panel.toggle_done()
        self.assertTrue(panel.items[0]["done"])
        self.assertIn("☑", panel.list.item(0).text())
        panel.toggle_important()
        self.assertTrue(panel.items[0]["important"])
        self.assertIn("★", panel.list.item(0).text())
        panel.move(1)
        self.assertEqual([i["text"] for i in panel.items], ["B", "A"])
        # 点左侧方框切换完成
        panel.items[0]["done"] = False
        panel.items[1]["done"] = False
        item = panel.list.item(1)
        with mock.patch("PySide6.QtGui.QCursor.pos", return_value=panel.list.viewport().mapToGlobal(QPoint(8, 10))):
            panel._on_click(item)
        self.assertFalse(panel.items[0]["done"])
        self.assertTrue(panel.items[1]["done"])

    def test_edit_double_click_and_empty_text_keeps_old(self):
        win, ctl, path, panel = self._panel()
        panel.set_items([{"text": "旧", "done": False, "important": False}])
        panel._edit_row(0)
        self.assertIsNotNone(panel._editor)
        panel._editor.setText("  ")
        panel._finish_edit()
        self.assertEqual(panel.items[0]["text"], "旧")
        panel._edit_row(0)
        panel._editor.setText("新")
        panel._finish_edit()
        self.assertEqual(panel.items[0]["text"], "新")

    def test_height_tracks_rows_and_has_no_inner_scroll(self):
        win, ctl, path, panel = self._panel()
        panel.set_items([{"text": str(i), "done": False, "important": False} for i in range(3)])
        h3 = panel.list.height()
        panel.set_items([{"text": str(i), "done": False, "important": False} for i in range(8)])
        h8 = panel.list.height()
        self.assertGreater(h8, h3)
        panel.set_items([{"text": str(i), "done": False, "important": False} for i in range(20)])
        self.assertGreater(panel.list.height(), h8)
        self.assertEqual(panel.list.verticalScrollBarPolicy(), Qt.ScrollBarPolicy.ScrollBarAlwaysOff)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class LogPanelTests(QtCase):
    def test_append_copy_clear_and_colors(self):
        win, ctl, path, _ = self.make_window()
        panel = win._log_panel
        import logging
        panel.append(logging.INFO, "09:00:00 INFO hello")
        panel.append(logging.WARNING, "09:00:01 WARNING warn")
        panel.append(logging.ERROR, "09:00:02 ERROR bad <tag>")
        self.assertIn("hello", panel.text.toPlainText())
        self.assertIn("warn", panel.text.toPlainText())
        self.assertIn("<tag>", panel.text.toPlainText())
        panel.copy()
        self.assertIn("hello", QApplication.clipboard().text())
        panel.clear()
        self.assertEqual(panel.text.toPlainText(), "")
        self.assertEqual(panel.text.maximumBlockCount(), 500)

    def test_log_drain_from_handler(self):
        win, ctl, path, _ = self.make_window()
        win._log_handler.queue.put_nowait((20, "X INFO line"))
        win._drain_log()
        self.assertIn("line", win._log_panel.text.toPlainText())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class WifiDialogTests(QtCase):
    def test_dialog_controls_and_password_cleared(self):
        win, ctl, path, _ = self.make_window()
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("serial", "v2")
        from qt.dialogs import WifiDialog
        dlg = WifiDialog(win._theme, ctl, win, win)
        self.assertEqual(dlg.windowTitle(), "推送 / 配置板子 Wi-Fi")
        self.assertEqual(dlg.tree.columnCount(), 3)
        self.assertEqual(dlg.password.echoMode(), QLineEdit.EchoMode.Password)
        dlg.show_pass.setChecked(True)
        self.assertEqual(dlg.password.echoMode(), QLineEdit.EchoMode.Normal)
        dlg.password.setText("secret")
        dlg.close()
        self.assertEqual(dlg.password.text(), "")
        dlg.deleteLater()

    def test_write_validation_and_command(self):
        win, ctl, path, _ = self.make_window()
        worker = FakeWorker()
        ctl.session.worker = worker
        ctl.session.link_info = ("serial", "v2")
        from qt.dialogs import WifiDialog
        dlg = WifiDialog(win._theme, ctl, win, win)
        dlg.write()
        self.assertIn("请先选", dlg.status.text())
        dlg.ssid.setText("x" * 40)
        dlg.write()
        self.assertIn("名称太长", dlg.status.text())
        dlg.ssid.setText("Home")
        dlg.password.setText("p" * 80)
        dlg.write()
        self.assertIn("密码太长", dlg.status.text())
        dlg.password.setText("pw")
        dlg.write()
        tag, msg, _timeout = worker.commands[-1]
        self.assertEqual(tag, "set")
        self.assertEqual(msg["ssid"], "Home")
        self.assertTrue(dlg._busy)
        dlg.deleteLater()

    def test_scan_result_fills_tree_and_tcp_token(self):
        win, ctl, path, _ = self.make_window()
        worker = FakeWorker()
        ctl.session.worker = worker
        ctl.session.link_info = ("tcp", "v2")
        ctl.session.cfg["ota_token"] = "tok"
        from qt.dialogs import WifiDialog
        dlg = WifiDialog(win._theme, ctl, win, win)
        dlg.scan()
        tag, msg, _ = worker.commands[-1]
        self.assertEqual(tag, "scan")
        self.assertEqual(msg["token"], "tok")
        dlg.handle_event(("cmd", "scan", {"ok": True, "scan": [
            {"ssid": "Home", "rssi": -48, "sec": True},
            {"ssid": "Cafe", "rssi": -70, "sec": False},
        ]}))
        self.assertEqual(dlg.tree.topLevelItemCount(), 2)
        self.assertEqual(dlg.tree.topLevelItem(0).text(0), "Home")
        self.assertIn("开放", dlg.tree.topLevelItem(1).text(2))
        dlg._on_select(dlg.tree.topLevelItem(1), 0)
        self.assertEqual(dlg.ssid.text(), "Cafe")
        dlg.deleteLater()

    def test_dialog_survives_status_sync_and_reopens(self):
        win, ctl, path, _ = self.make_window()
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("serial", "v2")
        win.open_wifi_dialog()
        dlg = win._wifi_dialog
        self.assertIsNotNone(dlg)
        # 每个 wifi/link/status 事件都会走 _sync_page_ui；不能因缺 set_connected 抛错
        win._sync_page_ui()
        self.assertTrue(dlg.write_btn.isEnabled())
        self.assertTrue(dlg.scan_btn.isEnabled())
        ctl.session.worker = None
        ctl.session.link_info = (None, None)
        win._sync_page_ui()
        self.assertFalse(dlg.write_btn.isEnabled())
        self.assertFalse(dlg.scan_btn.isEnabled())
        self.assertIn("断开", dlg.status.text())
        # 直接按连接状态刷新也能恢复动作按钮（旧回归：缺 set_connected）
        dlg.set_connected(True)
        self.assertTrue(dlg.scan_btn.isEnabled())
        # 关闭后主窗口不再持有旧对话框；可以重新打开一个新的
        dlg.close()
        self.app.processEvents()
        self.assertIsNone(win._wifi_dialog)
        self.assertFalse(hasattr(win, "wifi_dialog"))
        from qt.lifecycle import is_alive
        self.assertFalse(is_alive(dlg))
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("serial", "v2")
        win.open_wifi_dialog()
        self.assertIsNot(win._wifi_dialog, dlg)
        win._wifi_dialog.close()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class ConfigKeyParityTests(QtCase):
    def test_v2_keys_match_tk_names(self):
        win, ctl, path, _ = self.make_window()
        ctl.set_option(primary="total", calendar=True, models_view="speed",
                       speed_window="week", refresh_min=10, mouse=True)
        ctl.set_weather({"source": "host", "on": True, "after_min": 10,
                         "cities": [{"name": "Adelaide", "lat": -34.9, "lon": 138.6}],
                         "current": 0})
        ctl.set_todo([{"text": "A", "done": False, "important": False}])
        ctl.set_studio_cfg(ctl.session.studio_cfg or {})
        ctl.save_v2(detail_period="7d", detail_trend={"mode": "kline"},
                    detail_order=["trend", "models"], detail_hidden=["quota"])
        ctl.save_top(tray_release_min=5, transport="wifi")
        ctl.save_v2(page="weather")
        ctl.session.page_pushed("weather")
        data = self.wait_config(
            path,
            lambda d: (d.get("v2") or {}).get("detail_period") == "7d"
            and (d.get("v2") or {}).get("page") == "weather")
        v2 = data["v2"]
        for key in ("primary", "calendar", "models_view", "speed_window", "refresh_min", "mouse",
                    "weather", "todo", "studio", "page", "detail_period", "detail_trend",
                    "detail_order", "detail_hidden"):
            self.assertIn(key, v2)
        self.assertEqual(data["tray_release_min"], 5)
        self.assertEqual(data["transport"], "wifi")
        self.assertEqual(v2["weather"]["source"], "host")
        self.assertEqual(v2["todo"]["items"][0]["text"], "A")
        self.assertEqual(v2["detail_order"][:2], ["trend", "models"])
        # 没有产生 Tk 不认识的同名不同义键
        for legacy in ("detail_section_order", "todo_items", "wx", "dash_primary"):
            self.assertNotIn(legacy, v2)

    def test_helper_defaults_are_not_written_accidentally(self):
        win, ctl, path, _ = self.make_window()
        before = path.read_text(encoding="utf-8")
        self.app.processEvents()
        self.assertEqual(path.read_text(encoding="utf-8"), before)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class MissingFeatureTests(QtCase):
    """Tk 版 / 设计规范要求、Qt 版补齐的功能（回归测试）。"""

    def test_global_push_hotkeys(self):
        """缺 Ctrl+P / Ctrl+Shift+P（设计规范「键盘」；Tk 版有 push_page 快捷键约定）。"""
        from PySide6.QtGui import QShortcut
        win, ctl, path, _ = self.make_window()
        shortcuts = [s.key().toString() for s in win.findChildren(QShortcut)]
        self.assertIn("Ctrl+P", shortcuts)

    def test_sidebar_collapse_hotkey(self):
        """缺 Ctrl+B 收起/展开侧栏（设计规范「键盘」）。"""
        from PySide6.QtGui import QShortcut
        win, ctl, path, _ = self.make_window()
        shortcuts = [s.key().toString() for s in win.findChildren(QShortcut)]
        self.assertIn("Ctrl+B", shortcuts)

    def test_window_size_position_restored(self):
        """设计规范要求记住窗口大小/位置；Qt 版只恢复页面与侧栏，没有窗口几何。"""
        win, ctl, path, _ = self.make_window()
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertIn("window_w", data)

    def test_push_button_tooltip_mentions_shortcut(self):
        """设计规范：快捷键写在按钮悬停提示里（「推送 · Ctrl+P」）。"""
        win, ctl, path, _ = self.make_window()
        self.assertIn("Ctrl+P", win.push_btn.toolTip())

    def test_segmented_tabs_are_tab_focusable(self):
        """设计规范「每个按钮都能 Tab 到」；Qt SegmentedTabs（周期 / 数据页 / 天气源）focusPolicy=NoFocus。"""
        from PySide6.QtCore import Qt
        win, ctl, path, _ = self.make_window()
        self.assertNotEqual(win.data_seg.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertNotEqual(win.weather_settings.source_seg.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_connected_card_collapses(self):
        """设计规范「已连接后连接卡片收成两行，USB / Wi-Fi 和端口框藏起来」；Qt 始终显示。"""
        win, ctl, path, _ = self.make_window()
        ctl.session.worker = FakeWorker()
        ctl.session.link_info = ("serial", "v2")
        win._sync_page_ui()
        self.assertTrue(win.port_box.isHidden())
        self.assertTrue(win.serial_radio.isHidden())

    def test_connecting_button_says_cancel(self):
        """设计规范连接按钮文字：未连接「连接」→ 连接中「取消」→ 已连接「断开」；Qt 连接中显示「断开」。"""
        win, ctl, path, _ = self.make_window()
        ctl.session.worker = FakeWorker()
        ctl.session.status = ("connecting", "连接中…")
        win._sync_conn_widgets()
        self.assertEqual(win.conn_btn.text(), "取消")


if __name__ == "__main__":
    unittest.main()
