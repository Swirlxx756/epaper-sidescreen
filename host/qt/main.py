"""Qt 主窗口：左侧栏 + 屏幕预览 / 画布工坊 / 数据明细 + 托盘与后台连接。"""
from __future__ import annotations

import os

# 直接 import qt.main（而不是走 gui.py）时也要在 numpy 之前限线程：
# studio_model -> image_dither -> numpy 是 import 期就发生的。
for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

import copy
import gc
import logging
import queue
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QCloseEvent, QIcon, QImage, QKeySequence, QPixmapCache, QShortcut
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QMainWindow, QMenu, QMessageBox,
    QProgressBar, QPushButton, QRadioButton, QSplitter, QStackedWidget, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)

import dash_image
import detail_data
import detail_layout
import discovery
import epaper_host as host
import core.helpers as helpers
import image_dither
import studio_components
import studio_model
import todo_page
import ui_tokens
import weather
from core.tray import RegistryAutostart, TRAY_TITLE, acquire_single_instance, tray_image

from .controller import AppController, Task
from .detail import DetailNav, DetailPage
from .dialogs import WifiDialog, ask_ota_file
from .lifecycle import is_alive, trim_working_set
from .preview import PreviewPage
from .settings import DashSettings, GeneralSettings, LogPanel, StudioSettings, TodoPanel, WeatherSettings, _hint
from .theme import Theme, apply_window_chrome, build_theme, pil_to_pixmap
from .widgets import (
    Card, ComboBox, DOCK_SPLIT_QSS, ElideLabel, IconButton, ScrollArea, SegmentedTabs, SidebarShell,
    TileAccordion,
)

log = logging.getLogger("epaper_host.qt")

PAGE_TITLES = dict(todo_page.PAGES)
PREVIEW_DEBOUNCE_MS = 450
REFRESH_TIMEOUT_MS = 45000
LEFT_W = 320
DEFAULT_W, DEFAULT_H = 1420, 840
SCREEN_MARGIN = 80
PUSH_WATCHDOG_MS = 60_000


class _LogHandler(logging.Handler):
    """日志 -> 队列 + 最近 500 条；界面线程定时取走。"""

    def __init__(self) -> None:
        super().__init__(logging.INFO)
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
        self.queue: queue.Queue = queue.Queue()
        self.backlog = []
        self.live = True

    def emit(self, record: logging.LogRecord) -> None:
        try:
            item = (record.levelno, self.format(record))
            self.backlog.append(item)
            if len(self.backlog) > 500:
                del self.backlog[:len(self.backlog) - 500]
            if self.live:
                self.queue.put_nowait(item)
        except Exception:  # noqa: BLE001
            self.handleError(record)

    def drain(self, limit: int = 200):
        out = []
        while len(out) < limit:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                break
        return out

    def set_live(self, live: bool) -> None:
        self.live = bool(live)

    def replay(self) -> None:
        self.queue = queue.Queue()
        for item in self.backlog:
            self.queue.put_nowait(item)


class _AutoHideLabel(QLabel):
    """没有文字时自动隐藏的标签。"""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self.setVisible(bool(text))

    def setText(self, text: str) -> None:  # noqa: N802
        super().setText(text or "")
        self.setVisible(bool(text))


class MainWindow(QMainWindow):
    def __init__(self, controller: AppController, theme: Theme, *, start_hidden: bool = False,
                 autostart=None, auto_connect: bool = True, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._ctl = controller
        self._session = controller.session
        self._start_hidden = bool(start_hidden)
        self._ui_built = False
        self._in_tray = False
        self._quitting = False
        self._release_pending = False
        self._tray = None
        self._tray_hint_shown = False
        self._wifi_dialog: WifiDialog | None = None
        self._autostart = autostart
        self._studio_page = None
        self._studio_popout = None
        self._left_panel = None
        self._bodies: dict[str, QWidget] = {}
        self._detail_page = None
        self.detail_nav: DetailNav | None = None
        self._preview_page = None
        self._log_panel = None
        self._tiles = None
        self._main_tiles = None
        self._auto_collapsed = False
        self._narrow_hold = False
        self._dock_auto_collapsed = False
        self._dock_hold = False
        self._studio_render_pending = False
        self._shortcuts: list[QShortcut] = []
        self._page = self._session.page
        self._view_page = self._page
        self._transport = "wifi" if self._session.cfg.get("transport") == "wifi" else "serial"
        self._push_gen = 0
        self._push_req: dict | None = None
        self._push_cmds: dict[str, list[dict]] = {}
        self._refreshing = False
        self._todo_busy = False
        self._todo_dirty = True
        self._studio_dirty = True
        self._studio_ctx_dirty = False
        self._push_ts = ""
        self._refresh_ts = ""
        self._studio_image: QImage | None = None
        self._studio_note = ""
        self._dash_image: QImage | None = None
        self._dash_note = ""
        self._firmware_image: QImage | None = None
        self._firmware_note = ""
        self._todo_image: QImage | None = None
        self._weather_image: QImage | None = None
        self._weather_note = ""
        self._placeholder = ""
        self._detail_period = detail_layout.normalize_period(
            (self._session.cfg.get("v2") or {}).get("detail_period"))
        v2 = self._session.cfg.get("v2") if isinstance(self._session.cfg.get("v2"), dict) else {}
        self._detail_order, self._detail_hidden = detail_layout.normalize_layout(
            v2.get("detail_order"), v2.get("detail_hidden"))
        self._detail_trend = detail_layout.normalize_trend(v2.get("detail_trend"))
        self._release_timer = QTimer(self)
        self._release_timer.setSingleShot(True)
        self._release_timer.timeout.connect(self._release_now)
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(lambda: self._end_refresh(None))
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(PREVIEW_DEBOUNCE_MS)
        self._preview_timer.timeout.connect(self._refresh_preview)
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(80)
        self._resize_timer.timeout.connect(self._refresh_preview)
        self._detail_timer = QTimer(self)
        self._detail_timer.setSingleShot(True)
        self._detail_timer.setInterval(120)
        self._detail_timer.timeout.connect(self._refresh_detail)
        self._log_timer = QTimer(self)
        self._log_timer.setInterval(240)
        self._log_timer.timeout.connect(self._drain_log)
        self._data_timer = QTimer(self)
        self._data_timer.setInterval(20000)
        self._data_timer.timeout.connect(self._periodic_data)
        self._push_watchdog = QTimer(self)
        self._push_watchdog.setSingleShot(True)
        self._push_watchdog.setInterval(PUSH_WATCHDOG_MS)
        self._push_watchdog.timeout.connect(self._push_timeout)
        self._geom_timer = QTimer(self)
        self._geom_timer.setSingleShot(True)
        self._geom_timer.setInterval(600)
        self._geom_timer.timeout.connect(self._save_geometry)

        self.setWindowTitle("墨水屏副屏 · 上位机")
        self.setMinimumSize(900, 560)
        self.resize(DEFAULT_W, DEFAULT_H)
        self._restore_geometry()
        icon = pil_to_pixmap(tray_image(64))
        self.setWindowIcon(QIcon(icon))
        self._log_handler = _LogHandler()
        helpers.attach_log_handler(self._log_handler)
        self._connect_controller()
        self._build_tray()
        self._log_timer.start()
        self._data_timer.start()
        if not (self._start_hidden and self._tray is not None):
            self.build_ui()
            self.show()
            self._save_geometry(wait=True)
            QTimer.singleShot(0, self._after_show)
        else:
            self._in_tray = True
            self._log_handler.set_live(False)
        if auto_connect:
            QTimer.singleShot(500, self.auto_connect)

    # ---------------------------------------------------------------- 控制器
    def _connect_controller(self) -> None:
        c = self._ctl
        c.status_changed.connect(self._on_status)
        c.link_changed.connect(self._on_link)
        c.msg_added.connect(self._on_msg)
        c.wifi_event.connect(self._on_wifi)
        c.cmd_event.connect(self._on_cmd)
        c.fault_changed.connect(lambda _f: self._update_info())
        c.refreshed.connect(self._on_refreshed)
        c.silent_changed.connect(lambda _s, _a: self._on_status(*self._session.status))
        c.fw_changed.connect(self._on_fw)
        c.worker_done.connect(self._on_worker_done)
        c.other_event.connect(self._on_other)
        c.data_ready.connect(self._on_data)
        c.detail_ready.connect(self._on_detail)
        c.preview_image.connect(self._on_firmware_preview)
        c.dash_ready.connect(self._on_dash_ready)
        c.studio_preview.connect(self._on_studio_preview)
        c.weather_preview.connect(self._on_weather_preview)
        c.todo_preview.connect(self._on_todo_preview)
        c.dash_push_ready.connect(self._on_dash_push_ready)
        c.todo_push_ready.connect(self._on_todo_push_ready)
        c.studio_push_ready.connect(self._on_studio_push_ready)
        c.save_error.connect(lambda e: self._show_save_error(e))
        c.options_changed.connect(self._on_options_changed)

    # ---------------------------------------------------------------- 托盘
    def _build_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(QIcon(pil_to_pixmap(tray_image(64))), self)
        tray.setToolTip(TRAY_TITLE)
        menu = QMenu()
        menu.setFont(self._theme.font())
        act_show = menu.addAction("显示窗口")
        act_show.triggered.connect(self.show_window)
        act_push = menu.addAction("立即推送当前页")
        act_push.triggered.connect(self._tray_push_now)
        menu.addSeparator()
        act_quit = menu.addAction("退出")
        act_quit.triggered.connect(self.request_quit)
        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self._tray = tray
        self._tray_menu = menu

    def _tray_push_now(self) -> None:
        """托盘菜单「立即推送当前页」：窗口界面已释放就先恢复，再按「立即推送」处理。"""
        if not self._ui_built:
            self.show_window()
        if self._ui_built:
            self.push_page(True)

    def _on_tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.Trigger, QSystemTrayIcon.ActivationReason.DoubleClick):
            self.show_window()

    # ---------------------------------------------------------------- 窗口生命周期
    def _center(self) -> None:
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            return
        g = screen.availableGeometry()
        w = min(self.width(), g.width())
        h = min(self.height(), g.height() - SCREEN_MARGIN // 2)
        self.resize(w, h)
        self.move(g.x() + max(0, (g.width() - w) // 2), g.y() + max(0, (g.height() - h) // 3))

    def _restore_geometry(self) -> None:
        """恢复上次窗口大小 / 位置；第一次启动或数据非法时居中。"""
        cfg = self._session.cfg
        screen = self.screen() or QApplication.primaryScreen()
        g = screen.availableGeometry() if screen is not None else None
        try:
            w = int(cfg.get("window_w") or 0)
            h = int(cfg.get("window_h") or 0)
            x = int(cfg.get("window_x") or 0)
            y = int(cfg.get("window_y") or 0)
        except (TypeError, ValueError):
            w = h = x = y = 0
        if g is not None and w >= 900 and h >= 560:
            w = min(w, g.width())
            h = min(h, g.height())
            x = max(g.x(), min(x, g.x() + g.width() - w))
            y = max(g.y(), min(y, g.y() + g.height() - h))
            self.resize(w, h)
            self.move(x, y)
            return
        self._center()

    def _save_geometry(self, *, wait: bool = False) -> None:
        if self._quitting and not self.isVisible():
            return
        values = {"window_w": int(self.width()), "window_h": int(self.height()),
                  "window_x": int(self.x()), "window_y": int(self.y())}
        self._session.remember_top(**values)
        try:
            self._ctl.saver.save(updates=values, wait=wait)
        except Exception:  # noqa: BLE001
            pass

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if hasattr(self, "_geom_timer"):
            self._geom_timer.start()
        if getattr(self, "_ui_built", False):
            self._apply_narrow_sidebar()

    def moveEvent(self, event) -> None:  # noqa: N802
        super().moveEvent(event)
        if hasattr(self, "_geom_timer"):
            self._geom_timer.start()

    def _apply_narrow_sidebar(self) -> None:
        """宽度 < 1100px 自动收成图标轨；手动展开后本次窄窗不再自动收（L13）。"""
        if not hasattr(self, "sidebar") or self.sidebar is None:
            return
        if self.width() < 1100:
            if not self._narrow_hold and not self.sidebar.collapsed:
                self._auto_collapsed = True
                self.sidebar.set_collapsed(True)
        else:
            self._narrow_hold = False
            if self._auto_collapsed:
                self._auto_collapsed = False
                self.sidebar.set_collapsed(False)
        self._apply_narrow_dock()

    CANVAS_MIN_W = 420

    def _apply_narrow_dock(self) -> None:
        """画布不足 ~420px 时自动收起右侧 dock（不写偏好）；空间够了再恢复。"""
        page = self._studio_page
        if page is None or not is_alive(page) or self.data_seg is None or self.data_seg.active != "studio":
            return
        need = (self.sidebar.width() + 12 + self.win_split.handleWidth() + self.CANVAS_MIN_W
                + page.dock_wanted_width())
        if self.width() < need:
            if not self._dock_hold and page._dock_visible:
                self._dock_auto_collapsed = True
                page.set_dock_collapsed(True, save=False)
        else:
            self._dock_hold = False
            if self._dock_auto_collapsed:
                self._dock_auto_collapsed = False
                page.set_dock_collapsed(False, save=False)

    def _on_dock_collapsed_changed(self, collapsed: bool, user: bool) -> None:
        if user:                              # 手动操作后不再由自动逻辑接管
            self._dock_auto_collapsed = False
            self._dock_hold = not collapsed

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        apply_window_chrome(self, self._theme.dark)

    def _after_show(self) -> None:
        if not self._ui_built:
            return
        self._refresh_ports(initial=True)
        QTimer.singleShot(120, lambda: self._refresh_preview())
        QTimer.singleShot(300, self._ctl.refresh_data)
        QTimer.singleShot(180, self._refresh_detail)
        self._log_handler.replay()

    def show_window(self) -> None:
        self._release_timer.stop()
        was_hidden = self._in_tray
        self._in_tray = False
        if not self._ui_built:
            self.build_ui()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self._sync_studio_editing()
        self._log_handler.set_live(True)
        if was_hidden:
            if self._log_panel is not None and is_alive(self._log_panel):
                self._log_panel.clear()          # 回放最近 500 条时不要和窗口里已有的重复
            self._log_handler.replay()
            self._drain_log()
            self._refresh_ports(initial=True)
            self._schedule_preview(80)
            self._ctl.refresh_data()
            self._refresh_detail()
            if self._studio_page is not None:
                try:
                    self._studio_page.request_render(full=True)
                except RuntimeError:
                    self._studio_page = None

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        if self._quitting or self._tray is None:
            event.accept()
            if not self._quitting:
                self.request_quit()
            return
        event.ignore()
        self._hide_to_tray()

    def _hide_to_tray(self) -> None:
        if self._in_tray:
            self.hide()
            return
        self._in_tray = True
        self._preview_timer.stop()
        self._detail_timer.stop()
        self._save_geometry()
        if self._studio_page is not None:
            try:
                self._studio_page._save_timer.stop()
                self._studio_page._emit_config()
                self._studio_page._render_timer.stop()
            except Exception:  # noqa: BLE001
                pass
        if self._studio_popout is not None and is_alive(self._studio_popout):
            try:
                self._studio_popout.page._save_timer.stop()
                self._studio_popout.page._emit_config()
            except Exception:  # noqa: BLE001
                pass
        self._sync_studio_editing()
        self.hide()
        self._log_handler.set_live(False)
        if not self._tray_hint_shown and not self._session.cfg.get("tray_note_off"):
            self._tray_hint_shown = True
            try:
                self._tray.showMessage(TRAY_TITLE, "已收进托盘，继续给屏幕推送。右键托盘图标可退出。",
                                       QSystemTrayIcon.MessageIcon.Information, 3500)
            except Exception:  # noqa: BLE001
                pass
        minutes = self.release_minutes()
        if minutes == 0:
            self._release_now()
        elif minutes > 0:
            self._release_timer.start(minutes * 60_000)

    def release_minutes(self) -> int:
        from core.tray import RELEASE_KEY
        valid = {0, 1, 5, 15, -1}
        v = self._session.cfg.get(RELEASE_KEY, 0)
        return v if isinstance(v, int) and not isinstance(v, bool) and v in valid else 0

    def _release_now(self) -> None:
        if not self._in_tray or not self._ui_built:
            return
        self._discard_ui()
        log.info("窗口界面已释放")
        # deleteLater 的控件要等回到事件循环才真正销毁；销毁完再 gc + 归还 Working Set。
        self._release_pending = True
        QTimer.singleShot(0, self._finish_release)

    def _finish_release(self) -> None:
        """控件树销毁后的收尾：派发 DeferredDelete、回收 Python 对象、归还 Working Set。"""
        if not self._release_pending:
            return
        self._release_pending = False
        if self._ui_built:          # 0ms 内又打开了窗口：不回收
            return
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        gc.collect()
        # 离屏测试进程不需要回收 WS（否则会把测试进程自己的代码页换出去，拖慢后续用例）。
        if QApplication.platformName() not in ("offscreen", "minimal"):
            trim_working_set()

    def _release_caches(self) -> None:
        """清掉只有界面会用的大缓存；托盘 worker 推送需要的留在 session / controller。"""
        try:
            QPixmapCache.clear()
        except Exception:  # noqa: BLE001
            pass
        self._theme.clear_caches()
        try:
            detail_data.clear_cache()        # 数据明细解析结果（文件大时是内存大头）
        except Exception:  # noqa: BLE001
            pass
        try:
            ui_tokens.clear_icon_cache()     # PIL 图标
        except Exception:  # noqa: BLE001
            pass
        try:
            image_dither.clear_cache()       # 画布工坊背景图的解码 / 适配缓存
        except Exception:  # noqa: BLE001
            pass

    def _discard_ui(self) -> None:
        self._ui_built = False
        self._preview_timer.stop()
        self._detail_timer.stop()
        self._resize_timer.stop()
        self._refresh_timer.stop()
        self._push_watchdog.stop()
        self._push_req = None
        self._push_cmds = {}
        self._todo_busy = False
        self._refreshing = False
        self._studio_ctx_dirty = False
        self._studio_render_pending = False
        studio_page = self._studio_page
        popout = self._studio_popout
        if getattr(self, "weather_settings", None) is not None:
            try:
                self.weather_settings.shutdown()
            except Exception:  # noqa: BLE001
                pass
        if popout is not None:
            try:
                if is_alive(popout):
                    popout.page._save_timer.stop()
                    popout.page._emit_config()
                    popout.page.invalidate()
                    popout.close()
            except Exception:  # noqa: BLE001
                pass
            self._studio_popout = None
        self._session.request_studio_editing(())       # 界面释放：工坊不再编辑任何布局
        if studio_page is not None:
            try:
                studio_page._save_timer.stop()
                studio_page.invalidate()
            except Exception:  # noqa: BLE001
                pass
        if self._wifi_dialog is not None:
            self._wifi_dialog.close()
            self._wifi_dialog = None
        # 切到画布页时左侧设置面板被 setParent(None) 摘出了中央控件树，要单独释放
        left = self._left_panel
        if left is not None and left.parentWidget() is None:
            left.deleteLater()
        if self.detail_nav is not None and self.detail_nav.parentWidget() is None:
            self.detail_nav.deleteLater()
        if studio_page is not None:
            side = getattr(studio_page, "sidebar", None)
            if side is not None and side.parentWidget() is None:
                side.deleteLater()
        self._left_panel = None
        self._bodies = {}
        self.save_error = None
        self.fw_warn = None
        for shortcut in self._shortcuts:
            shortcut.setEnabled(False)
            shortcut.deleteLater()
        self._shortcuts = []
        central = self.takeCentralWidget()
        if central is not None:
            central.deleteLater()
        self._preview_page = None
        self._detail_page = None
        self._studio_page = None
        self._log_panel = None
        self._tiles = None
        self._main_tiles = None
        self.detail_nav = None
        self._studio_image = self._dash_image = self._firmware_image = self._todo_image = self._weather_image = None
        # 控件树已经 deleteLater；不要再用 MainWindow 的属性持有它们的 Python 包装
        # （包装上还挂着各自的属性字典 / 子控件列表，托盘常驻时白白占内存）。
        self._center_col = self._center_layout = None
        for name in ("sidebar", "win_split", "data_seg", "stack","_studio_placeholder", "_conn_card",
                     "dot", "status_label", "conn_btn", "more_btn", "serial_radio", "wifi_radio",
                     "scan_btn", "search_btn", "port_box", "addr_box", "conn_hint", "info_label",
                     "ota_bar", "refresh_btn", "push_btn", "push_now_btn", "page_status", "studio_settings",
                     "dash_settings", "studio_data_settings", "weather_settings", "todo_panel", "general_settings"):
            setattr(self, name, None)
        self._release_caches()

    def request_quit(self) -> None:
        if self._session.ota_running:
            self.show_window()
            if QMessageBox.question(self, "正在升级固件",
                                    "固件还在写入板子，现在退出会中断升级（板子仍是旧固件，不会变砖）。\n\n仍要退出吗？") \
                    != QMessageBox.StandardButton.Yes:
                return
        self._quitting = True
        self._save_geometry(wait=True)
        if self._studio_page is not None:
            try:
                self._studio_page._save_timer.stop()
                self._studio_page._emit_config()
                self._studio_page.invalidate()
            except Exception:  # noqa: BLE001
                pass
        if self._studio_popout is not None and is_alive(self._studio_popout):
            try:
                self._studio_popout.page._save_timer.stop()
                self._studio_popout.page._emit_config()
                self._studio_popout.page.invalidate()
            except Exception:  # noqa: BLE001
                pass
        if getattr(self, "weather_settings", None) is not None:
            try:
                self.weather_settings.shutdown()
            except Exception:  # noqa: BLE001
                pass
        try:
            self._ctl.close()
        except Exception:  # noqa: BLE001
            pass
        helpers.detach_log_handler(self._log_handler)
        if self._tray is not None:
            self._tray.hide()
        QApplication.quit()

    # ---------------------------------------------------------------- 建界面
    def build_ui(self) -> None:
        if self._ui_built:
            return
        self._ui_built = True
        root = QWidget(self)
        root.setObjectName("Page")
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = SidebarShell(self._theme, root, title=TRAY_TITLE, width=LEFT_W)
        self.sidebar.toggle_requested.connect(self._toggle_sidebar)
        self.sidebar.rail_clicked.connect(self._on_rail_click)
        lay.addWidget(self.sidebar)
        # 窗口级分割器：[ 中央列（标签 + 页） | 右侧 dock（仅画布工坊） ]，dock 整窗高度、与左侧栏对齐
        self.win_split = QSplitter(Qt.Orientation.Horizontal, root)
        self.win_split.setObjectName("DockSplit")
        self.win_split.setChildrenCollapsible(False)
        self.win_split.setStyleSheet(DOCK_SPLIT_QSS)
        right = QWidget(self.win_split)
        right.setObjectName("Page")
        self._center_col = right
        rl = QVBoxLayout(right)
        self._center_layout = rl
        rl.setContentsMargins(6, 5, 6, 5)
        rl.setSpacing(5)
        self.data_seg = SegmentedTabs(self._theme, [("preview", "屏幕预览"), ("studio", "画布工坊"),
                                                    ("detail", "数据明细")], right,
                                      on_select=self._on_data_tab)
        seg_row = QHBoxLayout()
        seg_row.setContentsMargins(4, 0, 0, 0)
        seg_row.addWidget(self.data_seg)
        seg_row.addStretch(1)
        rl.addLayout(seg_row)
        self.stack = QStackedWidget(right)
        self._preview_page = PreviewPage(self._theme, self.stack)
        self._preview_page.refresh_clicked.connect(self.refresh_data)
        self._studio_placeholder = self._placeholder_page("画布工坊在打开时加载…")
        self._detail_page = DetailPage(self._theme, self.stack, period=self._detail_period,
                                       order=self._detail_order, hidden=self._detail_hidden,
                                       trend=self._detail_trend)
        self._detail_page.period_changed.connect(self._on_detail_period)
        self._detail_page.trend_changed.connect(self._on_detail_trend)
        self._detail_page.layout_changed.connect(self._on_detail_layout)
        self._detail_page.reset_layout_requested.connect(self._reset_detail_layout)
        self.detail_nav = DetailNav(self._theme, self)
        self.detail_nav.hide()              # 等切到数据明细再挂进侧栏（否则会浮在窗口左上角）
        self.detail_nav.section_selected.connect(self._on_detail_nav_click)
        self.detail_nav.settings_requested.connect(self._open_detail_settings)
        self._detail_page.body.visible_section_changed.connect(self._on_detail_visible)
        self.stack.addWidget(self._preview_page)
        self.stack.addWidget(self._studio_placeholder)
        self.stack.addWidget(self._detail_page)
        rl.addWidget(self.stack, 1)
        self.win_split.addWidget(right)
        self.win_split.setStretchFactor(0, 1)
        lay.addWidget(self.win_split, 1)
        self.setCentralWidget(root)
        self._build_sidebar()
        self._main_tiles = self._tiles
        self.data_seg.set_active("preview")
        self.stack.setCurrentIndex(0)
        self._sync_tiles()
        self._show_transport()
        self._update_info()
        self._render_status()
        self._sync_page_ui()
        self._sync_conn_widgets()
        self._log_timer.start()
        self._data_timer.start()
        self._install_shortcuts()
        self._apply_narrow_sidebar()

    def _placeholder_page(self, text: str) -> QWidget:
        w = QWidget()
        w.setObjectName("Page")
        v = QVBoxLayout(w)
        lbl = QLabel(text, w)
        lbl.setObjectName("Muted")
        lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        v.addWidget(lbl)
        return w

    def _install_shortcuts(self) -> None:
        self._shortcuts = [
            QShortcut(QKeySequence("F5"), self, activated=self.refresh_data),
            QShortcut(QKeySequence("Ctrl+1"), self, activated=lambda: self.data_seg.changed.emit("preview")),
            QShortcut(QKeySequence("Ctrl+2"), self, activated=lambda: self.data_seg.changed.emit("studio")),
            QShortcut(QKeySequence("Ctrl+3"), self, activated=lambda: self.data_seg.changed.emit("detail")),
            QShortcut(QKeySequence("Ctrl+P"), self, activated=lambda: self.push_page(False)),
            QShortcut(QKeySequence("Ctrl+Shift+P"), self, activated=lambda: self.push_page(True)),
            QShortcut(QKeySequence("Ctrl+B"), self, activated=self._toggle_sidebar_hotkey),
            QShortcut(QKeySequence("Ctrl+Shift+B"), self, activated=self._toggle_studio_dock_hotkey),
        ]

    def _toggle_studio_dock_hotkey(self) -> None:
        if not self._ui_built or self._left_mode() != "studio":
            return
        fn = getattr(self._studio_page, "toggle_dock", None)
        if callable(fn):
            fn()

    def _toggle_sidebar_hotkey(self) -> None:
        if not self._ui_built:
            return
        self._toggle_sidebar(not self.sidebar.collapsed)

    # ---------------------------------------------------------------- 侧栏
    def _build_sidebar(self) -> None:
        theme = self._theme
        panel = ScrollArea(theme, margins=(10, 2, 7, 8), spacing=9)
        self._left_panel = panel
        self.sidebar.set_content(panel)
        self.save_error = _hint(theme)
        self.save_error.setObjectName("Err")
        self.save_error.hide()
        panel.vbox.addWidget(self.save_error)
        self.fw_warn = _hint(theme)
        self.fw_warn.setObjectName("Warn")
        self.fw_warn.hide()
        panel.vbox.addWidget(self.fw_warn)

        self._build_conn_card(panel.body)
        panel.vbox.addWidget(self._conn_card)

        head = QWidget(panel.body)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(0, 2, 0, 0)
        hl.setSpacing(5)
        title = QLabel("页面", head)
        title.setFont(theme.font(theme.base_pt, True))
        hl.addWidget(title)
        hl.addStretch(1)
        self.refresh_btn = IconButton(head, theme, "refresh", self.refresh_data,
                                      size=27, icon_size=16, tooltip="刷新数据 · F5")
        self.push_btn = QPushButton("推送", head)
        self.push_btn.setToolTip("推送 · Ctrl+P")
        self.push_btn.clicked.connect(lambda: self.push_page(False))
        self.push_now_btn = QPushButton("立即推送", head)
        self.push_now_btn.setToolTip("推送并让屏幕马上全刷 · Ctrl+Shift+P")
        self.push_now_btn.clicked.connect(lambda: self.push_page(True))
        hl.addWidget(self.refresh_btn)
        hl.addWidget(self.push_now_btn)
        hl.addWidget(self.push_btn)
        panel.vbox.addWidget(head)

        self.page_status = _AutoHideLabel("", panel.body)   # 空文字时不占位，避免「页面」下面一段空白
        self.page_status.setObjectName("Muted")
        self.page_status.setWordWrap(True)
        self.page_status.setFont(theme.font(theme.base_pt - 0.5))
        panel.vbox.addWidget(self.page_status)

        self._tiles = TileAccordion(theme, panel.body, scroll=False)
        self._tiles.selected_changed.connect(self._on_page_tile)
        for key, title in todo_page.PAGES:
            self._tiles.add_tile(key, title, key if key else "auto", " ", expandable=(key != "auto"))
        self._tiles.add_separator()
        self._tiles.add_tile("general", "通用", "general", selectable=False)
        self._tiles.add_tile("log", "日志", "log", selectable=False)
        panel.vbox.addWidget(self._tiles, 1)
        self._rebuild_rail("preview")

        # 各页设置块
        self._bodies: dict[str, QWidget] = {}
        self.dash_settings = DashSettings(theme, self._ctl, self._apply_option, self)
        self._add_body("dash", self.dash_settings)

        self.weather_settings = WeatherSettings(theme, self._ctl, self)
        self.weather_settings.state_changed.connect(self._on_weather_state)
        self._add_body("weather", self.weather_settings)

        self.todo_panel = TodoPanel(theme, todo_page.todo_items(self._session.cfg), self)
        self.todo_panel.changed.connect(self._on_todo_items)
        self._add_body("todo", self.todo_panel)

        self.studio_settings = StudioSettings(theme, lambda: self._on_data_tab("studio"), self)
        self.studio_settings.push_layout_changed.connect(self._on_push_layout_chosen)
        # 画布页的数据设置：和仪表页同一份 v2.* 值，只显示推送画布用到的行
        self.studio_data_settings = DashSettings(theme, self._ctl, self._apply_option, self, title="")
        self.studio_settings.set_data_widget(self.studio_data_settings)
        self._add_body("studio", self.studio_settings)
        self._sync_push_layout_box()

        self.general_settings = GeneralSettings(theme, self._ctl, autostart=self._autostart,
                                                open_wifi=self.open_wifi_dialog,
                                                save_top=self._ctl.save_top, parent=self)
        self._add_body("general", self.general_settings)

        self._log_panel = LogPanel(theme, self)
        self._add_body("log", self._log_panel)

        self._tiles.expand(None)
        self._update_tile_subtitles()
        self._sync_page_ui()

    def _add_body(self, key: str, widget: QWidget) -> None:
        tile = self._tiles.tiles[key]
        holder = tile.body
        lay = holder.layout()
        if lay is None:
            lay = QVBoxLayout(holder)
            lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(widget)
        self._bodies[key] = widget

    def _toggle_sidebar(self, collapsed: bool) -> None:
        self._auto_collapsed = False
        if not collapsed and self.width() < 1100:
            self._narrow_hold = True          # 用户在窄窗里主动展开：本次不再自动收起
        self.sidebar.set_collapsed(bool(collapsed))
        self._apply_narrow_dock()

    _PAGE_RAIL = (("auto", "auto"), ("dash", "dash"), ("weather", "weather"),
                  ("todo", "todo"), ("studio", "studio"))
    _STUDIO_RAIL = (("undo", "undo", "撤销"), ("redo", "redo", "重做"), ("layout", "layout", "布局"),
                    ("library", "library", "组件"))

    def _left_mode(self) -> str:
        active = self.data_seg.active
        if self._studio_page is not None and active == "studio":
            return "studio"
        if active == "detail" and self.detail_nav is not None:
            return "detail"
        return "preview"

    def _rebuild_rail(self, mode: str | None = None) -> None:
        """折叠后的图标轨跟随当前模式：预览=页面图标，明细=板块图标，画布工坊=工具图标。"""
        mode = mode or self._left_mode()
        self._rail_mode = mode
        if mode == "detail":
            items = [(sid, sid, detail_layout.SECTION_TITLES.get(sid, sid))
                     for sid in self._detail_visible_ids()]
        elif mode == "studio":
            items = list(self._STUDIO_RAIL)
        else:
            items = [(k, i, PAGE_TITLES.get(k, k)) for k, i in self._PAGE_RAIL]
        self.sidebar.rail_set(items)
        self._sync_rail_selection()

    def _sync_rail_selection(self) -> None:
        mode = getattr(self, "_rail_mode", "preview")
        if mode == "preview":
            self.sidebar.rail_select(self._page)
        elif mode == "detail":
            self.sidebar.rail_select(getattr(self.detail_nav, "_current", None))
        else:
            self.sidebar.rail_select(None)

    def _detail_visible_ids(self) -> list[str]:
        if self._detail_page is None:
            return []
        args = self._detail_page.body
        return [sid for sid in args.order if sid not in args.hidden]

    def _on_rail_click(self, key: str) -> None:
        mode = getattr(self, "_rail_mode", "preview")
        if mode == "detail":
            self._on_detail_nav_click(key)
            return
        if mode == "studio":
            page = self._studio_page
            if key in ("library", "layout"):
                self._toggle_sidebar(False)
            elif page is not None and key == "undo" and hasattr(page, "_undo"):
                page._undo()
            elif page is not None and key == "redo" and hasattr(page, "_redo"):
                page._redo()
            return
        self._toggle_sidebar(False)
        self._on_page_tile(key)

    # ---------------------------------------------------------------- 连接卡片
    def _build_conn_card(self, parent) -> None:
        theme = self._theme
        card = Card(theme, parent)
        self._conn_card = card
        v = QVBoxLayout(card)
        v.setContentsMargins(9, 7, 7, 8)
        v.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dot = QLabel("●", card)
        self.dot.setFont(theme.font(theme.base_pt + 2))
        row.addWidget(self.dot)
        self.status_label = ElideLabel("未连接", card)
        self.status_label.setFont(theme.font(theme.base_pt + 1, True))
        row.addWidget(self.status_label, 1)
        self.conn_btn = QPushButton("连接", card)
        self.conn_btn.setObjectName("Primary")
        self.conn_btn.clicked.connect(self.toggle_connection)
        row.addWidget(self.conn_btn)
        self.more_btn = IconButton(card, theme, "more", self._show_conn_menu, size=27, icon_size=16,
                                   tooltip="Wi-Fi / 固件")
        row.addWidget(self.more_btn)
        v.addLayout(row)

        modes = QHBoxLayout()
        modes.setSpacing(8)
        self.serial_radio = QRadioButton("USB", card)
        self.wifi_radio = QRadioButton("Wi-Fi", card)
        self.serial_radio.toggled.connect(lambda on: self._on_transport("serial") if on else None)
        self.wifi_radio.toggled.connect(lambda on: self._on_transport("wifi") if on else None)
        modes.addWidget(self.serial_radio)
        modes.addWidget(self.wifi_radio)
        modes.addStretch(1)
        self.scan_btn = IconButton(card, theme, "scan", lambda: self._refresh_ports(),
                                   text="扫描", size=26, icon_size=14, tooltip="重新扫描串口")
        self.search_btn = IconButton(card, theme, "search", self.search_boards,
                                     text="搜索", size=26, icon_size=14, tooltip="在局域网里搜索板子")
        modes.addWidget(self.scan_btn)
        modes.addWidget(self.search_btn)
        v.addLayout(modes)

        self.port_box = ComboBox(card)
        self.port_box.setEditable(True)
        self.addr_box = ComboBox(card)
        self.addr_box.setEditable(True)
        v.addWidget(self.port_box)
        v.addWidget(self.addr_box)
        self.conn_hint = _hint(theme)
        self.conn_hint.hide()
        v.addWidget(self.conn_hint)
        self.info_label = QLabel("", card)
        self.info_label.setObjectName("Muted")
        self.info_label.setWordWrap(True)
        self.info_label.setFont(theme.font(theme.base_pt - 1))
        v.addWidget(self.info_label)
        self.ota_bar = QProgressBar(card)
        self.ota_bar.setRange(0, 100)
        self.ota_bar.setTextVisible(True)
        self.ota_bar.hide()
        v.addWidget(self.ota_bar)
        self._port_map: dict[str, str] = {}
        self._addr_map: dict[str, str] = {}
        self._port_error = ""
        self._transport = "wifi" if self._session.cfg.get("transport") == "wifi" else "serial"
        # 构造时只显示，不触发 _on_transport 写盘（L10）
        self.serial_radio.blockSignals(True)
        self.wifi_radio.blockSignals(True)
        self.serial_radio.setChecked(self._transport == "serial")
        self.wifi_radio.setChecked(self._transport == "wifi")
        self.serial_radio.blockSignals(False)
        self.wifi_radio.blockSignals(False)
        self.addr_box.setEditText(helpers.addr_for_display(self._session.cfg.get("wifi_addr") or ""))
        self._show_transport()
        if self._session.found:
            self._on_found(self._session.found)

    def _show_conn_menu(self) -> None:
        menu = QMenu(self)
        menu.setFont(self._theme.font())
        act_wifi = menu.addAction("推送 / 配置 Wi-Fi…")
        act_wifi.triggered.connect(self.open_wifi_dialog)
        act_ota = menu.addAction("升级固件…")
        act_ota.triggered.connect(self.start_ota)
        act_wifi.setEnabled(self.can_provision())
        act_ota.setEnabled(self.can_ota())
        try:
            menu.exec(self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height())))
        finally:
            menu.deleteLater()

    def _on_transport(self, key: str) -> None:
        if key not in ("serial", "wifi"):
            return
        self._transport = key
        self._session.cfg["transport"] = key
        self._session.remember_top(transport=key)
        self._ctl.saver.save(updates={"transport": key})
        self._show_transport()

    def _show_transport(self) -> None:
        self._sync_conn_card()
        self._update_conn_hint()

    def _sync_conn_card(self) -> None:
        """已连接后连接卡收成两行：状态行 + 信息行，方式 / 端口框藏起来。"""
        if not self._ui_built:
            return
        linked = self._session.worker is not None and self._session.link_info[0] is not None
        for w in (self.serial_radio, self.wifi_radio):
            w.setVisible(not linked)
        if linked:
            for w in (self.scan_btn, self.search_btn, self.port_box, self.addr_box):
                w.hide()
        else:
            wifi = self._transport == "wifi"
            self.scan_btn.setVisible(not wifi)
            self.search_btn.setVisible(wifi)
            self.port_box.setVisible(not wifi)
            self.addr_box.setVisible(wifi)
        self._update_conn_hint()

    def _refresh_ports(self, initial: bool = False) -> None:
        if not self._ui_built:
            return

        def work():
            return helpers.list_serial_ports()

        task = Task("ports", work)
        task.signals.finished.connect(lambda _t, ports: self._on_ports(ports, initial))
        task.signals.failed.connect(lambda _t, e: self._on_ports([], initial))
        self._ctl.start_task(task)

    def _on_ports(self, ports, initial: bool) -> None:
        if not self._ui_built:
            return
        self._port_map = {}
        for p in ports or []:
            try:
                self._port_map[host.describe_port(p)] = p.device
            except Exception:  # noqa: BLE001
                continue
        self.port_box.blockSignals(True)
        current = self.port_box.currentText()
        self.port_box.clear()
        self.port_box.addItem("自动")
        for text in self._port_map:
            self.port_box.addItem(text)
        if initial or not current:
            want = self._session.cfg.get("port")
            want = None if not want or host.is_tcp_port(str(want)) else str(want)
            picked = next((t for t, d in self._port_map.items() if d == want), want or "自动")
            self.port_box.setEditText(picked)
        else:
            self.port_box.setEditText(current)
        self.port_box.blockSignals(False)
        self._update_conn_hint()

    def _selected_port(self) -> str | None:
        text = self.port_box.currentText().strip()
        if not text or text == "自动":
            return None
        return self._port_map.get(text) or text.split()[0]

    def _selected_addr(self) -> str | None:
        text = self.addr_box.currentText().strip()
        if not text:
            return None
        return self._addr_map.get(text) or text

    def _update_conn_hint(self) -> None:
        if not self._ui_built:
            return
        linked = self._session.worker is not None and self._session.link_info[0] is not None
        if self._session.conn_error and self._session.worker is not None:
            hint = "连不上，自动重试中"
        elif linked:
            hint = ""
        elif self._transport == "wifi":
            hint = "" if self._selected_addr() else "填板子 IP，或点「搜索」"
        elif self._port_error:
            hint = self._port_error
        elif not self._port_map:
            hint = "没有找到串口"
        else:
            hint = ""
        self.conn_hint.setText(hint)
        self.conn_hint.setVisible(bool(hint))

    def _search_boards(self) -> None:
        if self._session.worker is not None or self._session.searching:
            return
        self.search_btn.setEnabled(False)
        self._session.search_boards()

    def search_boards(self) -> None:
        self._search_boards()

    def _on_found(self, boards: list[dict]) -> None:
        self.search_btn.setEnabled(True)
        self._addr_map = {helpers.board_label(b): helpers.board_addr(b) for b in boards}
        self.addr_box.blockSignals(True)
        self.addr_box.clear()
        for label in self._addr_map:
            self.addr_box.addItem(label)
        if boards:
            pick = next((b for b in boards if helpers.board_addr(b) ==
                         helpers.addr_for_display(self._session.cfg.get("wifi_addr") or "")), None)
            if pick is None and len(boards) == 1:
                pick = boards[0]
            if pick is not None:
                self.addr_box.setEditText(helpers.board_label(pick))
        self.addr_box.blockSignals(False)

    def toggle_connection(self) -> None:
        if self._session.worker is not None:
            if self._session.ota_running:
                self.show_window()
                if QMessageBox.question(
                        self, "正在升级固件",
                        "固件还在写入板子，现在断开会中断升级（板子仍是旧固件，不会变砖）。\n\n仍要断开吗？") \
                        != QMessageBox.StandardButton.Yes:
                    return
            self._session.user_stop = True
            self._ctl.disconnect()
            self.conn_btn.setEnabled(False)
            self.conn_btn.setText("断开中…")
            self._set_status("connecting", "正在断开…")
            return
        if host.serial is None:
            self._set_status("error", "未安装 pyserial")
            return
        if self._transport == "wifi":
            addr = self._selected_addr()
            if not addr:
                self._set_status("error", "请先点「搜索」，或填写板子的 IP")
                return
            self._ctl.connect_wifi(addr)
        else:
            self._ctl.connect_serial(self._selected_port())
        if self._session.worker is None:
            self.conn_btn.setText("连接")
            self._lock_inputs(False)
            return
        self._lock_inputs(True)
        self._sync_conn_widgets()
        self._set_status("connecting", "连接中…")

    def _lock_inputs(self, locked: bool) -> None:
        if not self._ui_built:
            return
        for w in (self.port_box, self.addr_box, self.search_btn, self.scan_btn,
                  self.serial_radio, self.wifi_radio):
            w.setEnabled(not locked)

    def _sync_conn_widgets(self) -> None:
        if not self._ui_built:
            return
        if self._session.worker is not None:
            state = self._session.status[0]
            if self._session.user_stop:
                self.conn_btn.setEnabled(False)
                self.conn_btn.setText("断开中…")
            elif state == "connecting" and not self._session.ota_running and not self._session.conn_error:
                self.conn_btn.setEnabled(True)
                self.conn_btn.setText("取消")
            else:
                self.conn_btn.setEnabled(True)
                self.conn_btn.setText("断开")
            self._lock_inputs(not self._session.conn_error)
        else:
            self.conn_btn.setEnabled(True)
            self.conn_btn.setText("连接")
            self._lock_inputs(False)
        if self._session.searching:
            self.search_btn.setEnabled(False)
        if self._session.ota_running:
            self.ota_bar.setValue(0)
            self.ota_bar.show()
        self._sync_conn_card()
        self._update_conn_hint()

    def auto_connect(self) -> None:
        if self._session.worker is not None:
            return
        if not self._ui_built:
            # 托盘启动：不建界面也能按配置连上
            if self._transport == "wifi":
                addr = helpers.addr_for_display(self._session.cfg.get("wifi_addr") or "")
                if addr:
                    self._ctl.connect_wifi(addr)
            else:
                port = self._session.cfg.get("port")
                self._ctl.connect_serial(None if not port or host.is_tcp_port(str(port)) else str(port))
            return
        if self._transport == "wifi":
            if not self._selected_addr():
                self._search_boards()
                return
        self.toggle_connection()

    # ---------------------------------------------------------------- 状态 / 信息
    def _on_status(self, state: str, text: str) -> None:
        if state in ("idle", "error"):
            self._clear_push_state()
            self._set_push_busy(False)
            self._refreshing = False
            self._refresh_timer.stop()
        self._render_status()
        if self._session.worker is not None:
            self._session.conn_error = state == "error"
            self._lock_inputs(not self._session.conn_error)
            self._update_conn_hint()
        self._sync_page_ui()
        self._sync_conn_widgets()

    def _set_status(self, state: str, text: str | None = None) -> None:
        self._session.set_status(state, text)

    def _render_status(self) -> None:
        state, text = self._session.status
        if self._session.silent and state in ("v2", "v1"):
            color = helpers.state_color("connecting", self._theme.colors)
            age = f"，已 {int(self._session.silent_age)} 秒没有回复" if self._session.silent_age else ""
            text = f"无响应{age}"
        else:
            color = helpers.state_color(state, self._theme.colors)
        if self._ui_built and hasattr(self, "dot"):
            self.dot.setStyleSheet(f"color:{color};")
            self.status_label.setText(text)
        if self._tray is not None:
            self._tray.setToolTip(f"{TRAY_TITLE} · {text}"[:127])

    def _update_info(self) -> None:
        if not self._ui_built:
            return
        parts = []
        if self._push_ts:
            parts.append("推送 " + self._push_ts[:5])
        if self._session.fw_version:
            parts.append("固件 " + self._session.fw_version)
        if self._session.link_info[0] == "tcp":
            parts.append("Wi-Fi " + helpers.addr_for_display(self._session.cfg.get("wifi_addr") or ""))
        elif self._session.wifi_status:
            parts.append("Wi-Fi " + helpers.format_wifi_status(self._session.wifi_status))
        text, bad = helpers.format_screen(self._session.link_info[0] is not None,
                                              self._session.display_fault, self._session.last_refresh)
        if text and not text.endswith("—") and "还没收到" not in text:
            stamp = text.replace("屏幕：上次刷新完成 ", "")[:5]
            if not self._push_ts or (self._refresh_ts and self._refresh_ts != self._push_ts):
                parts.append("刷新 " + stamp)
        if hasattr(self, "info_label"):
            self.info_label.setText(" · ".join(parts))
        if hasattr(self, "dot") and bad:
            self.dot.setStyleSheet(f"color:{self._theme.color('err')};")

    def _on_link(self, transport, proto) -> None:
        if transport is None:
            self._clear_push_state()
            self._set_push_busy(False)
            self._refreshing = False
            self._refresh_timer.stop()
        self._update_info()
        self._sync_page_ui()
        if self._ui_built and hasattr(self, "general_settings") and self.general_settings is not None:
            self.general_settings.set_wifi_enabled(
                self.can_provision(),
                "首次用 USB 连一次完成配对后，才能无线改 Wi-Fi"
                if transport == "tcp" and proto == "v2" and not self._session.cfg.get("ota_token") else "")
        self._schedule_preview(50)
        if self._ui_built:
            self._ctl.refresh_data()

    def _on_fw(self, ver: str | None) -> None:
        if self._ui_built and hasattr(self, "fw_warn") and self.fw_warn is not None:
            self.fw_warn.setVisible(bool(ver and helpers.fw_outdated(ver)))
            if ver and helpers.fw_outdated(ver):
                self.fw_warn.setText(f"板载固件 {ver} 落后于源码 {helpers.SOURCE_FW_VERSION}，建议「升级固件…」")
            else:
                self.fw_warn.setText("")
        self._update_info()
        self._schedule_preview(50)

    def _on_worker_done(self) -> None:
        if self._ui_built and hasattr(self, "conn_btn"):
            self.conn_btn.setEnabled(True)
            self.conn_btn.setText("连接")
            self._lock_inputs(False)
        self._clear_push_state()
        self._set_push_busy(False)
        self._refreshing = False
        self._refresh_timer.stop()
        self._session.status = ("idle", "未连接")
        self._on_fw(None)
        self._render_status()
        self._update_info()
        self._sync_page_ui()
        self._schedule_preview(100)

    def _on_refreshed(self, when) -> None:
        self._refresh_ts = when.strftime("%H:%M:%S") if hasattr(when, "strftime") else str(when)
        self._end_refresh(when if isinstance(when, datetime) else None)
        self._update_info()

    def _update_studio_context(self, *, data_changed: bool = False) -> None:
        """主画布页 + 独立工作台共用同一份实时数据（M6/M10/M11）。"""
        active = (self._ui_built and not self._in_tray and self.data_seg.active == "studio")
        if self._studio_page is not None and is_alive(self._studio_page):
            self._studio_page.set_context(self._session.msgs, self._session.cfg,
                                          refresh=(active and data_changed))
            if data_changed and not active:
                self._studio_ctx_dirty = True
        pop = self._studio_popout
        if pop is not None and is_alive(pop):
            try:
                refresh = bool(data_changed and pop.isVisible() and not self._in_tray)
                pop.page.set_context(self._session.msgs, self._session.cfg, refresh=refresh)
            except RuntimeError:
                self._studio_popout = None

    def _on_msg(self, _kind: str, _msg: dict, when: datetime) -> None:
        self._push_ts = when.strftime("%H:%M:%S") if hasattr(when, "strftime") else ""
        self._update_info()
        self._schedule_preview(120)
        self._update_studio_context(data_changed=True)
        if self._ui_built and self.data_seg.active == "detail":
            self._detail_timer.start()

    # ---------------------------------------------------------------- 数据明细
    def _refresh_detail(self) -> None:
        if not self._ui_built or self._detail_page is None or self._in_tray:
            return
        self._ctl.refresh_detail(self._detail_period)

    def _on_detail(self, data, period: str) -> None:
        if not self._ui_built or self._detail_page is None:
            return
        if period != self._detail_period:
            return
        self._detail_page.set_data(data)

    def _on_detail_period(self, period: str) -> None:
        period = detail_layout.normalize_period(period)
        if period == self._detail_period:
            return
        self._detail_period = period
        self._ctl.save_v2(detail_period=period)
        self._refresh_detail()

    def _sync_detail_nav(self) -> None:
        if self.detail_nav is None or self._detail_page is None:
            return
        args = self._detail_page.body
        visible = [sid for sid in args.order if sid not in args.hidden]
        self.detail_nav.set_sections(visible)
        sid = args.visible_section() or (visible[0] if visible else None)
        self.detail_nav.set_current(sid)
        if getattr(self, "_rail_mode", "preview") == "detail":
            if self.sidebar.rail_keys() != visible:
                self._rebuild_rail("detail")
            else:
                self._sync_rail_selection()

    def _on_detail_nav_click(self, sid: str) -> None:
        if self._detail_page is None:
            return
        self._detail_page.scroll_to(sid)
        self.detail_nav.set_current(sid)
        if getattr(self, "_rail_mode", "preview") == "detail":
            self._sync_rail_selection()

    def _on_detail_visible(self, sid) -> None:
        if self.detail_nav is not None and sid:
            self.detail_nav.set_current(sid)
            if getattr(self, "_rail_mode", "preview") == "detail":
                self._sync_rail_selection()

    def _open_detail_settings(self) -> None:
        if self._detail_page is not None:
            self._detail_page.open_settings_dialog()

    def _on_detail_trend(self, opts: dict) -> None:
        self._detail_trend = detail_layout.normalize_trend(opts)
        self._ctl.save_v2(detail_trend=dict(self._detail_trend))

    def _on_detail_layout(self, order, hidden) -> None:
        self._detail_order, self._detail_hidden = detail_layout.normalize_layout(order, hidden)
        if self._detail_page is not None:
            self._detail_page.set_layout(self._detail_order, self._detail_hidden)
        self._sync_detail_nav()
        self._ctl.save_v2(detail_order=list(self._detail_order), detail_hidden=list(self._detail_hidden))

    def _reset_detail_layout(self) -> None:
        self._detail_order, self._detail_hidden = list(detail_layout.SECTION_IDS), []
        if self._detail_page is not None:
            self._detail_page.set_layout(self._detail_order, self._detail_hidden)
        self._sync_detail_nav()
        self._ctl.save_v2(detail_order=list(self._detail_order), detail_hidden=[])

    # ---------------------------------------------------------------- 数据 / 设置
    def _on_data(self, snap, msgs) -> None:
        if not self._ui_built:
            return
        if self._preview_page is not None:
            self._preview_page.refresh_btn.setEnabled(True)
        self._update_tile_subtitles()
        if self._detail_page is not None and self.data_seg.active == "detail":
            self._refresh_detail()
        self._refresh_dash_settings()
        self._update_studio_context(data_changed=True)
        self._schedule_preview(50)

    def _periodic_data(self) -> None:
        if not self._ui_built or self._in_tray:
            return
        self._ctl.refresh_data()

    def _apply_option(self, **values) -> None:
        self._ctl.set_option(**values)
        self._ctl.refresh_data()
        self._refresh_dash_settings()
        self._update_tile_subtitles()
        self._schedule_preview(80)
        self._update_studio_context(data_changed=True)

    def _refresh_dash_settings(self) -> None:
        """仪表页和侧栏画布页共用同一份 v2.* 值：任何一边改了，两边都按最新值刷新显示。"""
        for name in ("dash_settings", "studio_data_settings"):
            panel = getattr(self, name, None)
            if panel is not None and is_alive(panel):
                panel.refresh()

    def _sync_studio_data_rows(self) -> None:
        """按推送画布用到的组件 / 字段，显示侧栏「画布」页对应的数据设置行；一行都没有就整块隐藏。"""
        box = getattr(self, "studio_settings", None)
        panel = getattr(self, "studio_data_settings", None)
        if box is None or panel is None or not is_alive(box) or not is_alive(panel):
            return
        elements, _lid = studio_model.push_elements(self._studio_cfg_norm())
        keys = studio_components.needed_settings(elements)
        panel.set_visible_keys(keys)
        box.set_data_visible(bool(keys))

    def _on_options_changed(self) -> None:
        self._update_tile_subtitles()

    def _on_weather_state(self, state: dict) -> None:
        self._ctl.set_weather(state)
        self._weather_image = None
        self._update_tile_subtitles()
        self._schedule_preview(60)

    def _on_todo_items(self, items: list[dict]) -> None:
        self._todo_dirty = True
        self._ctl.set_todo(items)
        self._update_tile_subtitles()
        # 改完待办会切到待办预览（只切预览，不落盘 page）
        self._page = self._view_page = "todo"
        self._sync_tiles()
        self.data_seg.set_active("preview")
        self._on_data_tab("preview")
        self._schedule_preview(60)

    def _update_tile_subtitles(self) -> None:
        tiles = self._main_tiles or self._tiles
        if tiles is None:
            return
        wx = weather.load_weather(self._session.cfg)
        city = weather.current_city(wx)
        opts = self._session.opts
        subs = {
            "auto": f"离线 {wx['after_min']} 分钟切天气" if wx.get("on") and wx.get("source") != "host" else "不切天气",
            "dash": f"{helpers.PRIMARY_CN.get(opts.get('primary'), '今日')} · "
                    f"{helpers.MODELS_VIEW_CN.get(opts.get('models_view', 'share'), '占比')}",
            "weather": (city or {}).get("name") or "未设置城市",
            "todo": self._todo_subtitle(),
            "studio": self._studio_subtitle(),
        }
        for key, text in subs.items():
            tile = tiles.tiles.get(key)
            if tile is not None:
                tile.set_subtitle(text)

    def _todo_subtitle(self) -> str:
        items = todo_page.todo_items(self._session.cfg)
        if not items:
            return "暂无待办"
        left = sum(1 for it in items if not it.get("done"))
        return f"{left} 项未完成" if left else "全部完成"

    def _studio_subtitle(self) -> str:
        """tile 副标题：推送的画布名（不是工坊里正在编辑的）。"""
        cfg = self._studio_cfg_norm()
        names = dict(dash_image.layout_choices(cfg))
        return names.get(studio_model.push_layout_id(cfg), "") or "画布"

    def _studio_cfg_norm(self) -> dict:
        """已存的画布配置（归一化；还没存过 = 默认布局）。"""
        return self._session.studio_cfg or studio_model.normalize_studio_config(None)

    def _sync_push_layout_box(self) -> None:
        """侧栏「画布」页的「推送的画布」下拉框：跟随已存配置里的布局和 push_layout。"""
        box = getattr(self, "studio_settings", None)
        if box is None or not is_alive(box):
            return
        cfg = self._studio_cfg_norm()
        box.set_layouts(dash_image.layout_choices(cfg), studio_model.push_layout_id(cfg))
        self._sync_studio_data_rows()

    def _on_push_layout_chosen(self, lid: str) -> None:
        """在侧栏选了推送哪个画布：写 v2.studio.push_layout，其余照常走 _on_studio_config。"""
        cur = self._studio_cfg_norm()
        if studio_model.push_layout_id(cur) == lid:
            return
        self._flush_studio_pages()       # 工坊里 350ms 内还没落盘的改动先存下，免得按旧配置回写把它丢掉
        raw = self._session.cfg.get("v2", {}).get("studio") if isinstance(self._session.cfg.get("v2"), dict) else None
        base = raw if isinstance(raw, dict) and raw.get("version") == studio_model.STUDIO_VERSION else cur
        cfg = copy.deepcopy(base)
        cfg["push_layout"] = lid
        self._on_studio_config(cfg)

    def _sync_studio_editing(self) -> None:
        """告诉 worker 工坊正在编辑哪些布局：编辑的是推送布局时它暂停后台自动重推，离开工坊后恢复。"""
        ids: set[str] = set()
        if self._ui_built and not self._in_tray:
            page = self._studio_page
            if page is not None and is_alive(page) and self.data_seg.active == "studio":
                ids.add(page.controller.active_layout_id)
        pop = self._studio_popout
        if pop is not None and is_alive(pop):
            try:
                if pop.isVisible():
                    ids.add(pop.page.controller.active_layout_id)
            except RuntimeError:
                pass
        if frozenset(ids) != self._session.studio_editing:
            self._session.request_studio_editing(ids)

    def _show_save_error(self, err: str) -> None:
        if not self._ui_built:
            return
        if hasattr(self, "save_error") and self.save_error is not None and is_alive(self.save_error):
            self.save_error.setText(f"保存设置失败：{err}。改动只在本次运行里有效。" if err else "")
            self.save_error.setVisible(bool(err))

    # ---------------------------------------------------------------- 左侧页面
    def _sync_tiles(self) -> None:
        tiles = self._main_tiles or self._tiles
        if tiles is None:
            return
        tiles.select(self._page)
        if getattr(self, "_rail_mode", "preview") == "preview":
            self.sidebar.rail_select(self._page)

    def _on_page_tile(self, key: str) -> None:
        if key not in todo_page.PAGE_KEYS:
            return
        # 只切换「预览里看哪一页 / 下次推送哪一页」；真正的 page 在推送成功后落盘（M3）
        self._page = key
        self._view_page = key
        self._sync_tiles()
        self._on_data_tab("preview")
        self.data_seg.set_active("preview")
        if key == "studio" and self._studio_image is None:
            self._ensure_studio_preview()
        self._schedule_preview(20)

    def _sync_page_ui(self) -> None:
        if not self._ui_built:
            return
        free = self._controls_free()
        enabled = free and not self._todo_busy
        self.push_btn.setEnabled(enabled)
        self.push_now_btn.setEnabled(enabled)
        if self._wifi_dialog is not None and is_alive(self._wifi_dialog):
            self._wifi_dialog.set_connected(self.can_provision())
        elif self._wifi_dialog is not None:
            self._wifi_dialog = None
        self._sync_conn_card()

    # ---------------------------------------------------------------- 右侧页
    def _on_data_tab(self, key: str) -> None:
        idx = {"preview": 0, "studio": 1, "detail": 2}.get(key, 0)
        if key == "studio" and self._studio_page is None:
            self._load_studio()
        self.stack.setCurrentIndex(idx)
        self.data_seg.set_active(key)
        self._apply_left_bar()
        if key != "studio":
            self._flush_studio_pages()         # 离开工坊：改动立刻落盘，worker 恢复自动重推
        self._sync_studio_editing()
        if key == "detail":
            self._sync_detail_nav()
            self._refresh_detail()
        elif key == "preview":
            self._schedule_preview(10)
        elif key == "studio" and self._studio_page is not None:
            refresh = self._studio_ctx_dirty
            self._studio_ctx_dirty = False
            self._studio_page.set_context(self._session.msgs, self._session.cfg, refresh=refresh)
            if self._studio_image is not None:
                self._preview_page.show_image(self._studio_image, self._studio_note)

    def _apply_left_bar(self) -> None:
        active = self.data_seg.active
        page = self._studio_page
        want_dock = page is not None and active == "studio"
        if page is not None and is_alive(page) and page.dock.isVisibleTo(self.win_split) != want_dock:
            # 先显示 / 隐藏 dock（它已是窗口级分割器的子控件，不会重设父控件，不会闪成顶层窗口）
            m = self._center_layout.contentsMargins()
            self._center_layout.setContentsMargins(m.left(), m.top(), 0 if want_dock else 6, m.bottom())
            page.dock.setVisible(want_dock)
            if want_dock:
                page._apply_dock_sizes()          # 同步套用，免得先按最小宽度画一帧再跳
                page.schedule_dock_sizes()
        if self._studio_page is not None and active == "studio":
            self.sidebar.set_title("画布工坊")
            self.sidebar.set_content(self._studio_page.sidebar)
            self._tiles = self._main_tiles
            self._apply_narrow_dock()
        elif active == "detail" and self.detail_nav is not None:
            self.sidebar.set_title("数据明细")
            self._sync_detail_nav()
            self.sidebar.set_content(self.detail_nav)
            self._tiles = self.detail_nav
        else:
            self.sidebar.set_title(TRAY_TITLE)
            self.sidebar.set_content(self._left_panel)
            self._tiles = self._main_tiles
        self._rebuild_rail()

    # ---------------------------------------------------------------- 画布工坊
    def _load_studio(self) -> None:
        if self._studio_page is not None:
            return
        from .studio import StudioPage
        page = StudioPage(self._theme, self._ctl, studio_cfg=self._session.studio_cfg,
                          app_cfg=self._session.cfg, last_msgs=self._session.msgs, parent=self.stack)
        page.set_context(self._session.msgs, self._session.cfg)
        self._studio_ctx_dirty = False
        page.config_changed.connect(self._on_studio_config)
        page.edit_mode_changed.connect(lambda _on: self._sync_page_ui())
        page.popout_requested.connect(self.open_studio_popout)
        page.dock_collapsed_changed.connect(self._on_dock_collapsed_changed)
        page.adopt_dock(self.win_split)       # dock 挂到窗口级（整窗高度）；显示 / 隐藏见 _apply_left_bar
        idx = self.stack.indexOf(self._studio_placeholder)
        self.stack.insertWidget(idx, page)
        self.stack.removeWidget(self._studio_placeholder)
        self._studio_placeholder.deleteLater()
        self._studio_page = page
        self._apply_left_bar()
        self._sync_page_ui()

    def _ensure_studio_preview(self) -> None:
        """预览页选中「画布」时按需加载并渲染一次，不要停在「正在渲染…」（L10）。"""
        if self._studio_image is None and not self._studio_render_pending:
            self._studio_render_pending = True
            self._ctl.render_studio()

    def _on_popout_config(self, cfg: dict) -> None:
        """主窗口已有画布工坊时，界面偏好（右侧栏宽度 / 收起 / 折叠）以主窗口为准，独立窗口不覆盖存盘值。"""
        # 主窗口还没加载画布工坊时，独立窗口是唯一有右侧栏的地方，它的偏好照常保存
        if isinstance(cfg, dict) and self._studio_page is not None and is_alive(self._studio_page):
            cfg = dict(cfg)
            cfg["ui"] = self._studio_page.controller.ui_prefs()
        self._on_studio_config(cfg)

    def _on_studio_config(self, cfg: dict) -> None:
        old = self._session.studio_cfg or {}
        # 比较归一化后的内容：页面 to_config 可能省略默认键（models_follow 等）
        old_norm = studio_model.normalize_studio_config(old) if old else {}
        new_norm = studio_model.normalize_studio_config(cfg)
        content_old = {k: v for k, v in old_norm.items() if k != "ui"}
        content_new = {k: v for k, v in new_norm.items() if k != "ui"}
        ui_only = content_old == content_new
        # 屏幕上的内容只取决于推送布局：编辑别的画布不算「画布有改动」
        push_changed = (dash_image.settings_key("studio", old, None, None)
                        != dash_image.settings_key("studio", cfg, None, None))
        self._session.remember_v2(studio=cfg)
        if ui_only:
            # 只改分隔条 / 收起组件库：只存盘，不让 worker 后台重渲染（L8）
            self._ctl.saver.save(v2={"studio": cfg})
        else:
            self._ctl.set_studio_cfg(cfg)
        if self._studio_page is not None:
            self._studio_page.sync_config(cfg)
        if self._studio_popout is not None and is_alive(self._studio_popout):
            self._studio_popout.page.sync_config(cfg)
        if ui_only:
            return
        self._sync_push_layout_box()
        self._sync_studio_editing()
        self._update_tile_subtitles()
        if not push_changed:
            return
        self._studio_dirty = True
        self._schedule_preview(80)

    def open_studio_popout(self) -> None:
        if self._studio_popout is not None and is_alive(self._studio_popout):
            self._studio_popout.showNormal()
            self._studio_popout.raise_()
            self._studio_popout.activateWindow()
            return
        self._studio_popout = None
        from .studio import StudioPopout
        pop = StudioPopout(self._theme, self._ctl, studio_cfg=self._session.studio_cfg,
                           app_cfg=self._session.cfg, last_msgs=self._session.msgs, parent=None)
        pop.page.set_context(self._session.msgs, self._session.cfg)
        pop.page.config_changed.connect(self._on_popout_config)
        pop.page.edit_mode_changed.connect(lambda _on: self._sync_page_ui())
        pop.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        pop.destroyed.connect(lambda *_a: self._on_popout_destroyed())
        self._studio_popout = pop
        pop.show()
        self._sync_page_ui()
        self._sync_studio_editing()

    def _on_popout_destroyed(self) -> None:
        self._studio_popout = None
        if self._ui_built:
            self._sync_studio_editing()

    def _on_studio_preview(self, image, note: str) -> None:
        if not self._ui_built:
            return
        self._studio_image = image
        self._studio_note = note or ""
        self._studio_render_pending = False
        if self.data_seg.active == "preview" and self._view_page == "studio":
            self._show_preview_for_page()

    def _on_studio_push_ready(self, res, refresh: bool) -> None:
        if not self._ui_built:
            return
        req = self._push_ctx("studio", refresh, res, "studio")
        if req is None:
            return
        if not isinstance(res, dict):
            self._push_failed("画布渲染失败", req=req)
            return
        if res.get("error"):
            self._push_failed(f"画布：{res['error']}", req=req)
            return
        # 结果的契约没有 "ok"：以 error / fits_32k / payload 为准（H1）
        if not res.get("fits_32k"):
            msg = helpers.page_error_text("too_big", studio_size=int(res.get("size_bytes") or 0))
            self._push_failed(msg, req=req)
            return
        try:
            frames = res.get("frames") or todo_page.build_frames(res["payload"], img_id=todo_page.IMG_ID)
        except Exception as exc:  # noqa: BLE001
            self._push_failed(f"画布分块失败：{exc}", req=req)
            return
        self._studio_image = res.get("image")
        self._studio_note = f"{datetime.now().strftime('%H:%M:%S')} 推送的画布 · {res.get('status_text', '')}".rstrip(" ·")
        self._page = self._view_page = "studio"
        self._sync_tiles()
        page = req.get("page") or "studio"
        self.page_status.setText(f"推送画布（{res.get('size_bytes', 0) / 1024:.1f} KB）…")
        self._set_push_busy(True)
        if not self._send_push("studio", [*frames, *self._page_tail(page, req.get("refresh"))], 12.0):
            self._push_failed("还没连上板子", req=req)
            return
        self._track_push_cmd("studio", req)
        self._sync_page_ui()

    # ---------------------------------------------------------------- 预览
    def _schedule_preview(self, delay: int | None = None) -> None:
        if not self._ui_built or self._in_tray or self.data_seg.active != "preview":
            return
        self._preview_timer.start(int(delay if delay is not None else PREVIEW_DEBOUNCE_MS))

    def _refresh_preview(self) -> None:
        if not self._ui_built or self._in_tray or self._preview_page is None:
            return
        if self.data_seg.active != "preview":
            return
        page = self._view_page
        self._preview_page.set_page(page)
        self._preview_page.set_badge(self._preview_badge(page))
        if page == "studio":
            self._ctl.render_studio()          # 渲染推送布局（与工坊里正在编辑哪个无关）
            self._show_preview_for_page()
            return
        if page == "todo":
            self._ctl.render_todo(self.todo_panel.items)
            return
        if page == "weather":
            wx = weather.weather_options(self._session.cfg)
            if not wx or wx.get("lat") is None:
                self._preview_page.set_placeholder(helpers.WX_PREVIEW_NO_CITY)
                return
            if self._weather_image is None:
                self._preview_page.set_placeholder("正在拉取天气…")
            else:
                self._preview_page.show_image(self._weather_image, self._compose_note(self._weather_note, "weather"))
            self._ctl.request_weather_preview()
            return
        if self._session.image_mode():
            self._ctl.render_dash("dash-preview")
        else:
            self._ctl.submit_firmware_preview(self._session.link_info[1] == "v2")

    def _show_preview_for_page(self) -> None:
        page = self._view_page
        self._preview_page.set_badge(self._preview_badge(page))
        if page == "studio":
            if self._studio_image is not None:
                self._preview_page.show_image(self._studio_image, self._compose_note(self._studio_note, "studio"))
            else:
                self._preview_page.set_placeholder("画布正在渲染…")
        elif page == "todo":
            if self._todo_image is not None:
                self._preview_page.show_image(self._todo_image, self._compose_note("待办页，按现在的待办渲染", "todo"))
            else:
                self._preview_page.set_placeholder("正在渲染待办…")
        elif page == "weather":
            if self._weather_image is not None:
                self._preview_page.show_image(self._weather_image, self._compose_note(self._weather_note, "weather"))
            else:
                self._preview_page.set_placeholder("正在拉取天气…")
        elif self._dash_image is not None:
            self._preview_page.show_image(self._dash_image, self._compose_note(self._dash_note, page))
        elif self._firmware_image is not None:
            self._preview_page.show_image(self._firmware_image, self._compose_note(self._firmware_note, page))

    def _on_dash_ready(self, image, note: str, token: str) -> None:
        if not self._ui_built:
            return
        if token.startswith("dash-preview") or token == "dash_auto":
            if image is not None:
                self._dash_image = image
                self._dash_note = note or f"{datetime.now().strftime('%H:%M:%S')} 电脑渲染的仪表盘整图"
            if self._view_page in ("auto", "dash"):
                if image is not None:
                    self._preview_page.show_image(image, self._compose_note(self._dash_note, self._view_page))
                elif token.startswith("dash-preview"):
                    self._preview_page.set_placeholder(note or "仪表盘整图渲染失败")
            return

    def _on_firmware_preview(self, image, note: str, token: str) -> None:
        if not self._ui_built:
            return
        if image is None:
            if self._view_page in ("auto", "dash") and not self._session.image_mode():
                self._preview_page.set_placeholder(note or "预览渲染失败")
            return
        self._firmware_image = image
        self._firmware_note = note or ""
        if self._view_page in ("auto", "dash") and not self._session.image_mode():
            self._preview_page.show_image(image, self._compose_note(note, self._view_page))

    def _on_todo_preview(self, image, note: str) -> None:
        if not self._ui_built:
            return
        if image is not None:
            self._todo_image = image
        if self._view_page == "todo":
            if image is not None:
                self._preview_page.show_image(image, self._compose_note("待办页，按现在的待办渲染", "todo"))
            elif note:
                self._preview_page.set_placeholder(note)

    def _on_weather_preview(self, image, note: str, token: str) -> None:
        if not self._ui_built:
            return
        if image is None:
            self._weather_image = None
            if self._view_page == "weather":
                self._preview_page.set_placeholder(note or "天气预览失败")
            return
        self._weather_image = image
        self._weather_note = note or "天气页"
        if self._view_page == "weather":
            self._preview_page.show_image(image, self._compose_note(self._weather_note, "weather"))

    def _compose_note(self, base: str, page: str = "") -> str:
        # 徽章单独由 PreviewPage.set_badge() 显示，不再拼进状态文字（M4）
        return base

    def _preview_badge(self, page: str) -> str:
        if page == "studio":
            if self._page == "studio" and not self._studio_dirty:
                return "已推送到板子"
            return "未推送"
        if page == "todo":
            if self._page == "todo" and not self._todo_dirty:
                return "已推送到板子"
            return "未推送"
        if page == "weather":
            return "已推送到板子" if self._page == "weather" else "未推送"
        if self._page == page and self._session.link_info[1] == "v2":
            return "已推送到板子"
        if self._page != page:
            return "未推送"
        return "未连接"

    # ---------------------------------------------------------------- 推送
    def _controls_free(self) -> bool:
        return self._session.can_send_page and not self._refreshing and not self._session.ota_running

    def can_provision(self) -> bool:
        transport, proto = self._session.link_info
        if self._session.worker is None or proto != "v2":
            return False
        if self._session.wifi_note.startswith("固件不支持"):
            return False
        if transport == "serial":
            return True
        return transport == "tcp" and bool(self._session.cfg.get("ota_token"))

    def can_ota(self) -> bool:
        return (self._session.worker is not None and self._session.link_info == ("tcp", "v2")
                and bool(self._session.cfg.get("ota_token")) and not self._session.ota_running)

    def _send_push(self, tag: str, msg, timeout: float) -> bool:
        try:
            return bool(self._session.send_command(tag, msg, timeout))
        except Exception:  # noqa: BLE001 - worker 刚好停止时不能把 busy 留在 True
            log.exception("发送推送命令失败")
            return False

    def _set_push_busy(self, busy: bool) -> None:
        """推送忙状态的唯一入口：按钮禁用、看门狗、收托盘 / 断线时统一清除（H2）。"""
        self._todo_busy = bool(busy)
        if busy:
            self._push_watchdog.start()
        else:
            self._push_watchdog.stop()
        self._sync_page_ui()

    def _push_timeout(self) -> None:
        if not self._todo_busy:
            return
        self._clear_push_state()
        self._set_push_busy(False)
        self.page_status.setText("推送没有收到板子的回复，可以看一眼屏幕或重试")

    def _clear_push_state(self) -> None:
        self._push_req = None
        self._push_cmds = {}

    def _track_push_cmd(self, tag: str, req: dict) -> None:
        self._push_cmds.setdefault(tag, []).append(req)

    def _take_push_cmd(self, tag: str) -> dict | None:
        pending = self._push_cmds.get(tag)
        req = pending.pop(0) if pending else None
        if pending is not None and not pending:
            self._push_cmds.pop(tag, None)
        if req is None and self._push_req is not None and self._push_req.get("tag") == tag:
            req = self._push_req
        if req is self._push_req:
            self._push_req = None
        return req

    def _push_request(self, page: str, refresh: bool, tag: str) -> dict:
        self._push_gen += 1
        req = {"gen": self._push_gen, "page": page, "refresh": bool(refresh), "tag": tag}
        self._push_req = req
        return req

    def _push_ctx(self, page: str, refresh: bool, result, tag: str) -> dict | None:
        """校验异步推送结果是否属于当前请求；手工调用（无 _gen）时补一个请求。"""
        req = self._push_req
        gen = result.get("_gen") if isinstance(result, dict) else None
        if gen is not None and (req is None or req.get("gen") != gen):
            return None
        if req is None:
            self._push_gen += 1
            req = {"gen": gen if gen is not None else self._push_gen,
                   "page": page, "refresh": bool(refresh), "tag": tag}
            self._push_req = req
        return req

    def _push_failed(self, msg: str, *, req: dict | None = None) -> None:
        if req is not None:
            for pending in self._push_cmds.values():
                if req in pending:
                    pending.remove(req)
        if req is None or req is self._push_req:
            self._push_req = None
        self._set_push_busy(False)
        self.page_status.setText(msg)

    def _page_tail(self, page: str, refresh) -> list:
        """推送末尾的切页消息；「立即推送」（refresh）再附一条 refresh_now，让屏幕马上全刷。"""
        tail = [todo_page.page_msg(page, self._session.fw_version)]
        if refresh:
            tail.append(todo_page.refresh_now_msg())
        return tail

    def _flush_studio_pages(self) -> None:
        """把工坊里还没落盘的改动同步进已存配置（推送读的是已存配置）。"""
        pages = [self._studio_page]
        if self._studio_popout is not None and is_alive(self._studio_popout):
            pages.append(self._studio_popout.page)
        for page in pages:
            if page is not None and is_alive(page):
                try:
                    page._save_timer.stop()
                    page._emit_config()
                except Exception:  # noqa: BLE001
                    pass

    def push_page(self, refresh: bool = False) -> None:
        """推送当前页；refresh=True 是「立即推送」（推送后屏幕马上全刷）。画布页推的是 push_layout 指定的画布。"""
        page = self._page
        if page not in todo_page.PAGE_KEYS:
            return
        if not self._controls_free():
            self.page_status.setText("没连接板子，不能推送" if not self._session.can_send_page else "屏幕刷新中，稍等…")
            return
        if self._todo_busy:
            self.page_status.setText("正在推送，稍等…")
            return
        self._session.request_reset()
        if page == "studio":
            tag = "studio"
        elif page in ("auto", "dash") and self._session.image_mode():
            tag = "dashimg"
        elif page == "todo":
            tag = "todo"
        else:
            tag = "page"
        req = self._push_request(page, refresh, tag)
        if page == "studio":
            self._flush_studio_pages()
            self._page_status("正在渲染画布…")
            self._set_push_busy(True)
            self._ctl.prepare_studio_push(refresh, gen=req["gen"])
            return
        if page in ("auto", "dash") and self._session.image_mode():
            self._page_status("正在渲染仪表盘整图…")
            self._set_push_busy(True)
            self._ctl.prepare_dash_push(page, gen=req["gen"])
            return
        if page == "todo":
            self._set_push_busy(True)
            self._page_status("推送待办图和页面…")
            self._ctl.prepare_todo_push(self.todo_panel.items, gen=req["gen"])
            return
        self._page_status(f"推送「{PAGE_TITLES.get(page, page)}」…")
        if not self._send_push("page", self._page_tail(page, refresh), 8.0):
            self._push_failed("还没连上板子", req=req)
            return
        self._track_push_cmd("page", req)
        self._sync_page_ui()

    def _page_status(self, text: str) -> None:
        self.page_status.setText(text)

    def _on_dash_push_ready(self, result: dict, token: str) -> None:
        if not self._ui_built:
            return
        req = self._push_ctx((self._page if self._page in ("auto", "dash") else "auto"), False, result, "dashimg")
        if req is None:
            return
        if not result.get("ok"):
            self._push_failed(result.get("err") or "仪表盘整图渲染失败", req=req)
            return
        image = result.get("image")
        if image is not None:
            self._dash_image = image
            self._dash_note = result.get("note") or ""
            if self._view_page in ("auto", "dash"):
                self._preview_page.show_image(image, self._compose_note(self._dash_note, self._view_page))
        page = req.get("page") or self._page
        self._page_status(f"推送仪表盘整图（{result.get('size', 0) / 1024:.1f} KB）…")
        self._set_push_busy(True)
        if not self._send_push("dashimg", [*result["frames"], *self._page_tail(page, req.get("refresh"))], 12.0):
            self._push_failed("还没连上板子", req=req)
            return
        self._track_push_cmd("dashimg", req)
        self._sync_page_ui()

    def _on_todo_push_ready(self, result: dict, token: str) -> None:
        if not self._ui_built:
            return
        req = self._push_ctx("todo", False, result, "todo")
        if req is None:
            return
        if not result.get("ok"):
            self._push_failed(result.get("err") or "待办渲染失败", req=req)
            return
        image = result.get("image")
        if image is not None:
            self._todo_image = image
        self._set_push_busy(True)
        if not self._send_push("todo", [*result["frames"], *self._page_tail("todo", req.get("refresh"))], 8.0):
            self._push_failed("还没连上板子", req=req)
            return
        self._track_push_cmd("todo", req)
        self._sync_page_ui()

    def _on_cmd(self, tag: str, res: dict) -> None:
        if self._wifi_dialog is not None and is_alive(self._wifi_dialog):
            self._wifi_dialog.handle_event(("cmd", tag, res))
        if tag == "auto_status":
            if res.get("ok"):
                if res.get("status"):
                    self._session.wifi_status = res["status"]
                    self._session.wifi_note = ""
            else:
                err = res.get("err", "")
                if any(k in err for k in ("unknown", "bad_type", "unsupported")):
                    self._session.wifi_note = "固件不支持 Wi-Fi（需 1.3.0 以上）"
                elif err not in ("stopped", "not_connected"):
                    self._session.wifi_note = f"读取失败（{helpers.cmd_error_text(err)}）"
            self._update_info()
            return
        if tag == "auto_pair":
            pair = res.get("pair") or {}
            token = pair.get("token") if res.get("ok") else None
            if token and self._session.cfg.get("ota_token") != token:
                self._session.cfg["ota_token"] = token
                self._ctl.save_top(ota_token=token)
                log.info("已和板子配对，之后可以通过 Wi-Fi 升级固件或无线推送新 Wi-Fi")
                if hasattr(self, "general_settings") and self.general_settings is not None:
                    if self._ui_built:
                        self.general_settings.set_wifi_enabled(self.can_provision())
            return
        if tag not in ("page", "todo", "studio", "dashimg"):
            return
        # 每个 tag 单独排队：不同页面的命令结果不会拿错 page/refresh（M5）
        req = self._take_push_cmd(tag)
        if tag in ("todo", "studio", "dashimg") and self._push_req is None:
            self._set_push_busy(False)
        if not self._ui_built:
            return
        pushed = req.get("page") if req else None
        refresh = bool(req.get("refresh")) if req else False
        if res.get("ok"):
            if tag == "todo":
                self._todo_dirty = False
                self._studio_dirty = True
            elif tag == "dashimg":
                self._todo_dirty = True
                self._studio_dirty = True
            elif tag == "studio":
                self._studio_dirty = False
                self._todo_dirty = True
                if self._studio_page is not None and is_alive(self._studio_page):
                    self._studio_page.set_status(
                        "已推送并触发强刷" if refresh else f"已推送画布 {datetime.now().strftime('%H:%M:%S')}")
            if pushed:
                self._session.page_pushed(pushed)
                # page 只在真正推送成功后落盘（M3）
                self._ctl.save_v2(page=pushed)
                self._page = self._view_page = pushed
                self._sync_tiles()
            if refresh:
                self._begin_refresh(tag)
            else:
                self.page_status.setText(
                    f"已推送「{PAGE_TITLES.get(pushed or self._page, self._page)}」"
                    f"{datetime.now().strftime('%H:%M:%S')}，屏幕按刷新间隔更新")
        else:
            err = helpers.page_error_text(res.get("err", ""))
            self.page_status.setText(err)
            if self._studio_page is not None and tag == "studio" and is_alive(self._studio_page):
                self._studio_page.set_status(err)
            log.warning("推送失败：%s", res.get("err") or "未知")
        if self._preview_page is not None and is_alive(self._preview_page):
            self._preview_page.set_badge(self._preview_badge(self._view_page))
        self._sync_page_ui()
        self._update_info()

    def _begin_refresh(self, src: str) -> None:
        self._refreshing = True
        self._refresh_timer.start(REFRESH_TIMEOUT_MS)
        self.page_status.setText("屏幕刷新中，约 20 秒…")
        self._sync_page_ui()

    def _end_refresh(self, when: datetime | None) -> None:
        if not self._refreshing:
            return
        self._refreshing = False
        self._refresh_timer.stop()
        if when is not None:
            ts = when.strftime("%H:%M:%S") if hasattr(when, "strftime") else str(when)
            self.page_status.setText(f"屏幕已刷新 {ts}")
        else:
            self.page_status.setText("没有收到刷新完成的回复（屏幕可能已经刷新，看一眼确认）")
        self._sync_page_ui()

    # ---------------------------------------------------------------- WiFi / OTA
    def wifi_text(self) -> str:
        transport, proto = self._session.link_info
        if transport is None:
            return "—"
        if transport == "tcp":
            return "已通过 Wi-Fi 连接 " + helpers.addr_for_display(self._session.cfg.get("wifi_addr") or "")
        if proto == "v1":
            return "固件是 v1，不支持"
        if self._session.wifi_note:
            return self._session.wifi_note
        return helpers.format_wifi_status(self._session.wifi_status) if self._session.wifi_status else "读取中…"

    def open_wifi_dialog(self) -> None:
        if not self.can_provision():
            return
        if self._wifi_dialog is not None and is_alive(self._wifi_dialog):
            self._wifi_dialog.show()
            self._wifi_dialog.raise_()
            return
        self._wifi_dialog = None
        self._wifi_dialog = WifiDialog(self._theme, self._ctl, self, self)
        self._wifi_dialog.show()
        self._wifi_dialog.raise_()

    def on_board_connected(self, ip, port=None) -> None:
        if not isinstance(ip, str) or not ip:
            return
        addr = ip if port in (None, discovery.DEFAULT_TCP_PORT) else f"{ip}:{port}"
        self._session.cfg["wifi_addr"] = addr
        self._session.remember_top(wifi_addr=addr)
        self._ctl.save_top(wifi_addr=addr)
        self.addr_box.setEditText(addr)

    def start_ota(self) -> None:
        if not self.can_ota():
            return
        path = ask_ota_file(self._theme, self)
        if not path:
            return
        image, err = host.read_firmware(path)
        if err:
            self._set_status("error", helpers.ota_error_text(err))
            return
        if QMessageBox.question(self, "升级固件",
                                f"把 {Path(path).name}（{len(image) // 1024} KB）写入板子？\n\n"
                                "升级期间屏幕不刷新，大约 1 分钟；完成后板子自动重启。"
                                "如果新固件起不来，板子会自动回到旧固件。") != QMessageBox.StandardButton.Yes:
            return
        self._session.ota_running = True
        self._session.request_ota(image, self._session.cfg["ota_token"])
        self._set_status("connecting", "升级固件中 0%")
        self.ota_bar.setValue(0)
        self.ota_bar.show()

    def _on_ota_progress(self, sent: int, total: int) -> None:
        pct = sent * 100 // max(1, total)
        self._set_status("connecting", f"升级固件中 {pct}%")
        self.ota_bar.setValue(pct)
        self.ota_bar.show()

    def _on_ota_done(self, res: dict) -> None:
        self._session.ota_running = False
        self.ota_bar.hide()
        if res.get("ok"):
            self._set_status("connecting", "升级完成，板子正在重启…")
        else:
            self._set_status("error", helpers.ota_error_text(res.get("err", "")))
        self._sync_page_ui()

    # ---------------------------------------------------------------- 事件
    def _on_other(self, ev: tuple) -> None:
        kind = ev[0] if ev else ""
        if kind == "found":
            if self._ui_built:
                self._on_found(ev[1] or [])
        elif kind == "found_error":
            if self._ui_built and hasattr(self, "search_btn"):
                self.search_btn.setEnabled(True)
                self.conn_hint.setText("搜索失败（见日志），可以手动填 IP")
                self.conn_hint.setVisible(True)
        elif kind == "wx":
            if not self._ui_built or not hasattr(self, "weather_settings"):
                return
            if ev[1] == "status":
                self.weather_settings.set_board_status(weather.format_wx_status(ev[2]))
            elif ev[1] == "unsupported":
                self.weather_settings.set_board_status("板子固件不支持天气页")
            elif ev[1] == "error":
                self.weather_settings.set_board_status(f"天气同步失败：{ev[2]}")
        elif kind == "ota":
            if not self._ui_built:
                return
            if ev[1] == "progress":
                self._on_ota_progress(int(ev[2]), int(ev[3]))
            elif ev[1] == "done":
                self._on_ota_done(ev[2] or {})
        elif kind == "preview_stale":
            self._schedule_preview(30)
        elif kind == "todo_auto":
            if ev[1].get("ok"):
                self._todo_dirty = False
                if self._ui_built:
                    self.page_status.setText(f"{datetime.now().strftime('%H:%M:%S')} 日期变了，已自动重新推送待办")
                    if self._preview_page is not None and is_alive(self._preview_page):
                        self._preview_page.set_badge(self._preview_badge(self._view_page))
        elif kind == "studio_auto":
            if ev[1].get("ok"):
                self._studio_dirty = False
                if self._ui_built:
                    if self._preview_page is not None and is_alive(self._preview_page):
                        self._preview_page.set_badge(self._preview_badge(self._view_page))
                    if self._studio_page is not None:
                        self._studio_page.set_status(f"{datetime.now().strftime('%H:%M:%S')} 已后台自动更新画布")
            elif self._ui_built:
                self.page_status.setText(helpers.page_error_text(ev[1].get("err", "")))
        elif kind == "dash_auto":
            if self._ui_built:
                self._dash_note = f"{datetime.now().strftime('%H:%M:%S')} 已后台推送仪表盘整图"
        elif kind == "img_mode":
            self._schedule_preview(30)
        elif kind == "reboot":
            self._update_info()
        elif kind == "port":
            if self._ui_built:
                self._on_port_followed(ev[1] if len(ev) > 1 else None)

    def _on_port_followed(self, device) -> None:
        """串口自动换到新设备时同步端口框（worker 的 ("port", device) 事件）。"""
        if self._transport != "serial" or not device:
            return
        text = next((t for t, d in self._port_map.items() if d == device), str(device))
        self.port_box.setEditText(text)

    def _on_wifi(self, kind: str, data: dict) -> None:
        if self._wifi_dialog is not None:
            self._wifi_dialog.handle_event(("wifi", kind, data))
        if kind == "status":
            self._update_info()
        self._sync_page_ui()

    def _drain_log(self) -> None:
        items = self._log_handler.drain()
        if not items:
            return
        if self._ui_built and self._log_panel is not None:
            for level, text in items:
                self._log_panel.append(level, text)

    def refresh_data(self) -> None:
        if self._preview_page is not None:
            self._preview_page.refresh_btn.setEnabled(False)
        self._ctl.refresh_data()
        self._schedule_preview(80)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape and self._studio_page is not None:
            self._studio_page.controller.clear_selection()
            self._studio_page.canvas.update()
        super().keyPressEvent(event)


def run(argv: list[str] | None = None) -> int:
    """入口：单实例、DPI、托盘、自动连接。"""
    import argparse

    # 双保险：正常从 gui.py / 本模块 import 时上面已经设过；直接调用 run() 也不会漏。
    for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(_name, "1")

    ap = argparse.ArgumentParser(description="墨水屏副屏上位机（Qt）")
    ap.add_argument("--tray", action="store_true", help="启动时只在托盘里运行")
    ap.add_argument("--light", action="store_true", help="强制浅色")
    ap.add_argument("--dark", action="store_true", help="强制深色")
    ap.add_argument("--config", default=None, help="指定 config.json 路径（默认脚本旁）")
    args = ap.parse_args(argv)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    smoke = os.environ.get("EPAPER_QT_SMOKE")
    instance = True if smoke else acquire_single_instance()
    if instance is None:
        if args.tray:
            return 0
        app = QApplication.instance() or QApplication(sys.argv)
        QMessageBox.information(None, TRAY_TITLE, "上位机已经在运行了，请点任务栏托盘里的图标打开窗口。")
        return 0
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName("EpaperSidescreenHost")
    app.setQuitOnLastWindowClosed(False)
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EpaperSidescreen.Host")
        except Exception:  # noqa: BLE001
            pass
    helpers.setup_file_log()
    theme = build_theme(False if args.light else True if args.dark else None)
    app.setStyleSheet(theme.stylesheet())
    app.setFont(theme.font())
    controller = AppController(None, Path(args.config) if args.config else None, app)
    controller.save_error.connect(lambda e: log.error("保存设置失败：%s", e))
    autostart = None
    if sys.platform == "win32":
        from core.tray import autostart_command
        script = Path(__file__).resolve().parents[1] / "gui.py"
        autostart = RegistryAutostart(command_fn=lambda: autostart_command(script=script))
    win = MainWindow(controller, theme, start_hidden=args.tray, autostart=autostart)
    smoke = os.environ.get("EPAPER_QT_SMOKE")
    if smoke:
        QTimer.singleShot(max(300, int(float(smoke) * 1000)), win.request_quit)
    log.info("Qt 上位机启动")
    rc = app.exec()
    log.info("Qt 上位机退出")
    return rc
