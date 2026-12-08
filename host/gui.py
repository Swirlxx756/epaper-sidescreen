#!/usr/bin/env python3
"""墨水屏副屏 · 上位机小窗口（tkinter）。

把 epaper_host.py 的 v2 推送会话包进一个窗口：选串口或 Wi-Fi 板子、连接 / 断开、改显示设置、
看最近推送的数据（墨水屏预览 + 明细）和日志；USB 或已配对 Wi-Fi 连着时还能直接向板子推送新 Wi-Fi。
协议逻辑全部复用 epaper_host（Link / V2Pusher / push_v2），这里不重写。

  py -3.14 host/gui.py        # 带控制台
  pyw -3.14 host/gui.py       # 无控制台
  pyw -3.14 host/gui.py --tray   # 不弹窗口，直接在托盘里运行（开机自启用这个）

模块划分：
  - gui_helpers.py : 纯函数、摘要格式化、预览渲染、日志队列与主题辅助
  - gui_dialogs.py : 配网弹窗（WifiDialog）与托盘提示窗构建
  - gui_tray.py    : 系统托盘（Tray）、Windows 开机自启、单实例互斥
  - gui_settings.py: 自动/仪表盘设置、额度厂商拖拽排序、离线天气城市搜索
  - gui_todo.py    : 待办列表面板与编辑交互
  - gui_preview.py : 屏幕预览、画布工坊 Tab / 独立工作台与页面推送状态机
  - gui_summary.py : 数据明细表格视图与日志面板
"""
from __future__ import annotations

import logging
import queue
import sys
import threading
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dash_image  # noqa: E402,F401
import dashboard_v2  # noqa: E402
import detail_tables  # noqa: E402,F401
import detail_view  # noqa: E402,F401
import discovery  # noqa: E402
import epaper_host as host  # noqa: E402
import gui_dialogs  # noqa: E402
import gui_helpers  # noqa: E402,F401
import gui_tray  # noqa: E402,F401
import sidebar_nav  # noqa: E402
import studio_model  # noqa: E402
import studio_tab  # noqa: E402,F401
import tm_source  # noqa: E402
import todo_page  # noqa: E402
import weather  # noqa: E402
from gui_dialogs import SCAN_TIMEOUT_S, WifiDialog, build_tray_note_window  # noqa: E402,F401
from gui_helpers import (  # noqa: E402,F401
    BEZEL,
    CMD_ERR_CN,
    FIRMWARE_DIR,
    FW_OUTDATED_WARN,
    KIND_CN,
    LABELS_CN,
    LOCAL_FIELDS,
    LOG_FILE,
    LOG_LOGGERS,
    LOG_MAX_LINES,
    MODELS_VIEW_CN,
    OLD_FW_TEXT,
    OTA_ERR_CN,
    PAGE_CN,
    PAPER,
    PAPER_RGB,
    PAPER_TEXT,
    PASS_MAX_BYTES,
    PREVIEW_TIMEOUT_S,
    PRIMARY_CN,
    QueueLogHandler,
    RENDER_BUILD_CMD,
    RENDER_EXE,
    RENDER_MISSING_TEXT,
    RENDER_SOURCES,
    SECRET_KEYS,
    SOURCE_FW_VERSION,
    SPEED_SCOPE_CN,
    SPEED_WINDOW_CN,
    SSID_MAX_BYTES,
    STATE_STYLE,
    TODO_SHOW,
    WIFI_ST_CN,
    WX_PREVIEW_NO_CITY,
    PreviewRenderer,
    WeatherPreviewer,
    _PAPER_LUTS,
    _board_lines,
    _hhmm_ts,
    _hhmmss,
    _is_speed_models,
    _local_lines,
    _model_lines,
    _provider_line,
    _push_lines,
    _speed_lines,
    _sv_color,
    _todo_lines,
    _weather_lines,
    addr_for_display,
    apply_tk_scaling,
    attach_log_handler,
    board_addr,
    board_label,
    center_over,
    cmd_error_text,
    current_pc_wifi_ssid,
    default_config_path,
    detach_log_handler,
    enable_dpi_awareness,
    find_renderer,
    fit_preview_size,
    format_screen,
    format_summary,
    format_wifi_status,
    fw_outdated,
    list_serial_ports,
    mix_color,
    ota_error_text,
    page_error_text,
    parse_fw_version,
    preview_input,
    quota_provider_brief,
    refresh_label,
    refresh_minutes,
    render_preview,
    render_weather,
    renderer_candidates,
    renderer_stale,
    save_config,
    scale_preview_image,
    setup_file_log,
    signal_text,
    system_dark,
    theme_colors,
    tint_preview_paper,
    todo_row,
    wifi_url,
)
from gui_preview import (  # noqa: E402,F401
    DISCONNECTED_PAGE_TEXT,
    PREVIEW_RESIZE_DEBOUNCE_MS,
    REFRESH_TIMEOUT_MS,
    REFRESHING_TEXT,
    STUDIO_DEFAULT_H,
    STUDIO_DEFAULT_W,
    STUDIO_SAVE_DEBOUNCE_MS,
    GuiPreviewMixin,
)
from gui_settings import WX_PLACEHOLDER, GuiSettingsMixin  # noqa: E402,F401
from gui_summary import GuiSummaryMixin  # noqa: E402
from gui_todo import GuiTodoMixin  # noqa: E402
from gui_tray import (  # noqa: E402,F401
    AUTOSTART_KEY,
    AUTOSTART_NAME,
    SINGLE_INSTANCE_MUTEX,
    TRAY_TITLE,
    RegistryAutostart,
    Tray,
    _MenuEntry,
    _TodoTreeCompat,
    acquire_single_instance,
    autostart_command,
    tray_image,
)
from worker import COMMAND_MAX_S, WIFI_PROBE_S, HostWorker, ObservedPusher  # noqa: E402,F401

log = logging.getLogger("epaper_host.gui")

POLL_MS = 200
CLOSE_JOIN_S = 8.0
PREVIEW_DEBOUNCE_MS = 500   # 一轮推送的几条消息陆续到，攒一下再渲染（测试会 patch 本常量）
PREVIEW_SCALE = 2
LOG_FONTS = ("Cascadia Mono", "Consolas")
UI_FONT = "Microsoft YaHei UI"
UI_PT = 10
GAP = 6
SIDEBAR_TITLE = "墨水屏副屏"
PAGE_ICONS = {"auto": "◐", "dash": "▤", "weather": "☀", "todo": "☑", "studio": "▦"}
LEFT_COL_W = 320
DEFAULT_W, DEFAULT_H = 1420, 840
MIN_W, MIN_H = 900, 560
SCREEN_MARGIN = 80
AUTO_PORT = "自动"
NO_PORT_HINT = "没有找到串口"


def apply_theme(root) -> str:
    """装了 sv-ttk（Sun Valley，Windows 11 风格）就用它并跟随系统明暗 -> "light" / "dark"；没装或出错 -> ""（用原生主题）。"""
    try:
        import sv_ttk
        sv_ttk.set_theme("dark" if system_dark() else "light", root)
        return sv_ttk.get_theme(root)
    except Exception:  # noqa: BLE001 - 没有 sv-ttk 也要能跑
        return ""


class App(GuiSettingsMixin, GuiTodoMixin, GuiPreviewMixin, GuiSummaryMixin):
    """主窗口。左列：连接卡片 / 页面快捷推送 / 功能块；右列：屏幕预览 / 画布工坊 / 数据明细。"""

    def __init__(self, root, cfg: dict | None = None, config_path: Path | None = None,
                 ports_fn=list_serial_ports, worker_factory=HostWorker, discover_fn=discovery.discover,
                 file_dialog=None, geocode_fn=weather.search_city, weather_fetch=None, renderer="auto",
                 tray_factory=None, autostart=None, start_hidden=False):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.config_path = Path(config_path) if config_path else default_config_path()
        self._ports_fn = ports_fn
        self._worker_factory = worker_factory
        self._discover_fn = discover_fn
        self._geocode_fn = geocode_fn
        self._file_dialog = file_dialog
        self.autostart = autostart
        self.tray = None
        self._tray_hint_shown = False
        self.renderer_note = ""
        if renderer == "auto":
            exe = find_renderer()
            renderer = [str(exe)] if exe else None
            if exe and renderer_stale(exe):
                self.renderer_note = "渲染器比固件源码旧，预览可能和真屏不同；请重新编译（" + RENDER_BUILD_CMD + "）"
        self.preview_ppm: bytes | None = None
        self._preview_img = None
        self._preview_job = None
        self._resize_job = None
        self._placeholder_text = ""
        self.ota_running = False
        self.fw_version: str | None = None
        self._img_mode_probe: bool | None = None
        self._fw_seen: str | None = None
        self._dash_img_ppm: bytes | None = None
        self._dash_img_note: str = ""
        self._old_fw_hint_logged = False
        self._pair_hint_shown = False
        self.worker: HostWorker | None = None
        self.wifi_dialog: WifiDialog | None = None
        self.link_info: tuple = (None, None)
        self.wifi_status: dict | None = None
        self.wifi_note = ""
        self.display_fault: str | None = None
        self.last_refresh: datetime | None = None
        self.silent = False
        self.silent_age: float | None = None
        self._status: tuple[str, str] = ("idle", STATE_STYLE["idle"][1])
        self._connected_addr = ""
        self._found: list[dict] = []
        self._addr_map: dict[str, str] = {}
        self._searching = False
        self.events: queue.Queue = queue.Queue()
        self.preview = PreviewRenderer(renderer, self.events) if renderer else None
        self.wx_previewer = WeatherPreviewer(renderer, self.events, fetch=weather_fetch)
        self.wx_ppm: bytes | None = None
        self.wx_note = ""
        self.wx_text = ""
        self._dash_note = ""
        self._todo_view_ppm: bytes | None = None
        self.msgs: dict[str, dict] = {}
        self.msg_times: dict[str, datetime] = {}
        self.refresh_count = 0
        self._closing = False
        self._in_tray = False
        self._user_stop = False
        self._port_map: dict[str, str] = {}
        self._conn_error = False
        self.refreshing = False
        self._refresh_job = None
        self._push_page: str | None = None
        self._push_refresh = False

        self.load_error = ""
        if cfg is None:
            try:
                cfg = host.load_config(self.config_path if self.config_path.exists() else None)
            except (OSError, ValueError) as e:
                self.load_error = f"读取 {self.config_path.name} 失败，使用默认值：{e}"
                cfg = dict(host.DEFAULT_CONFIG)
        self.cfg = cfg
        self.opts = host.v2_options(cfg)
        self.quota_providers: list[str] | None = (
            list(self.opts["quota_providers"]) if self.opts.get("quota_providers") is not None else None)
        self._quota_known: list[str] = self._initial_quota_known()
        self._quota_info: dict[str, str] = {}
        self._last_snap: tm_source.TmSnapshot | None = None
        self._zcode_stats: dict | None = None
        self._zcode_stats_at = 0.0
        self._zcode_busy = False
        self.wx = weather.weather_options(cfg)
        self._wx_results: list[dict] = []
        self._wx_search_id = 0
        self.todo_items = todo_page.todo_items(cfg)
        v2cfg = cfg.get("v2") if isinstance(cfg.get("v2"), dict) else {}
        raw_studio = v2cfg.get("studio") if isinstance(v2cfg.get("studio"), dict) else None
        self.studio_cfg = studio_model.normalize_studio_config(raw_studio)
        if raw_studio is not None and "refresh_min" in raw_studio and "refresh_min" not in self.studio_cfg:
            self.studio_cfg["refresh_min"] = raw_studio["refresh_min"]
        self._studio_view_ppm: bytes | None = None
        self._studio_view_note: str = ""
        self._studio_dirty: bool = True
        self._studio_pushed_ts: str = ""
        self._studio_ctx_dirty: bool = False
        self._studio_last_size: int | None = None
        self._fw_outdated_note: str = ""
        self._studio_save_job = None
        self._studio_pending_save: bool = False
        self._studio_pending_preview = None
        self._studio_pending_note: str = ""
        self.studio_tab = None
        self.studio_popout = None
        self.studio_popout_tab = None
        self._sidebar_collapsed: bool = False
        self._sidebar_before_studio: bool | None = None
        self._auto_collapsed_studio: bool = False
        self.page = v2cfg.get("page") if v2cfg.get("page") in todo_page.PAGE_KEYS else "auto"
        self.view_page = self.page
        self._todo_dirty = True
        self._todo_busy = False
        self.transport_var_init = cfg.get("transport") if cfg.get("transport") in ("serial", "wifi") else "serial"

        self.log_handler = QueueLogHandler()
        attach_log_handler(self.log_handler)

        root.title("墨水屏副屏 · 上位机")
        self._set_window_icon()
        self.preview_scale = PREVIEW_SCALE
        self._preview_size: tuple[int, int] = (400 * self.preview_scale, 300 * self.preview_scale)
        self._setup_style()
        root.minsize(self.S(MIN_W), self.S(MIN_H))
        self._build()
        self._show_placeholder("")
        root.update_idletasks()
        root.protocol("WM_DELETE_WINDOW", self.on_window_close)
        if tray_factory is not None:
            try:
                self.tray = tray_factory(self.events)
                log.info("托盘图标已创建")
            except Exception as e:  # noqa: BLE001
                log.warning("托盘图标不可用，关闭窗口会直接退出：%s", e, exc_info=True)
        if start_hidden and self.tray is not None:
            root.withdraw()
            self._in_tray = True
        self._initial_geometry()
        self.refresh_ports(initial=True)
        self._refresh_addr_values()
        self._show_transport()
        self._update_wifi_ui()
        self._update_wx_ui()
        self._render_summary()
        self._update_page_ui()
        self._sync_page_highlight(repaint=True)
        root.after(150, lambda: self._sync_page_highlight(repaint=True))
        if not self._dash_view():
            self._show_view()
        if self.load_error:
            log.warning("%s", self.load_error)
        if host.serial is None:
            log.error("未安装 pyserial：pip install -r requirements.txt")
        self._poll_job = root.after(POLL_MS, self._poll)

    # -- 供拆分模块访问的 gui.py 命名空间钩子（便于测试 patch gui.*） ----------
    @staticmethod
    def _now_dt() -> datetime:
        return datetime.now().astimezone()

    @staticmethod
    def _preview_debounce_ms() -> int:
        return PREVIEW_DEBOUNCE_MS

    @staticmethod
    def _refresh_timeout_ms() -> int:
        return REFRESH_TIMEOUT_MS

    @staticmethod
    def _refresh_data_modules():
        return tm_source, dashboard_v2

    @staticmethod
    def _left_col_w() -> int:
        return LEFT_COL_W

    # -- 样式 / 主题 -------------------------------------------------------
    def S(self, n: float) -> int:
        """按界面缩放换算像素（96 DPI = 1）。"""
        return int(round(n * self.ui_scale))

    def _setup_style(self) -> None:
        """主题（sv-ttk 跟随系统明暗，没装就用原生）、字体、颜色。"""
        import tkinter.font as tkfont
        root = self.root
        try:
            self.ui_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except Exception:  # noqa: BLE001
            self.ui_scale = 1.0
        self.theme = apply_theme(root)
        self.dark = self.theme == "dark"
        families = set(tkfont.families(root))
        self.ui_family = UI_FONT if UI_FONT in families else tkfont.nametofont("TkDefaultFont", root=root).actual("family")
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont", "TkCaptionFont", "TkTooltipFont"):
            try:
                tkfont.nametofont(name, root=root).configure(family=self.ui_family, size=UI_PT)
            except Exception:  # noqa: BLE001
                pass
        for name, pt, bold in (("SunValleyBodyFont", UI_PT, False), ("SunValleyBodyStrongFont", UI_PT, True),
                               ("SunValleyCaptionFont", UI_PT - 1, False), ("SunValleyBodyLargeFont", UI_PT + 2, False),
                               ("SunValleySubtitleFont", UI_PT + 4, True), ("SunValleyTitleFont", UI_PT + 8, True)):
            try:
                tkfont.nametofont(name, root=root).configure(family=self.ui_family, size=pt,
                                                             weight="bold" if bold else "normal")
            except Exception:  # noqa: BLE001
                pass
        self.font_bold = tkfont.Font(root=root, family=self.ui_family, size=UI_PT, weight="bold")
        self.font_status = tkfont.Font(root=root, family=self.ui_family, size=UI_PT + 1, weight="bold")
        self.font_text = tkfont.Font(root=root, family=self.ui_family, size=UI_PT)
        self.font_strike = tkfont.Font(root=root, family=self.ui_family, size=UI_PT, overstrike=True)
        mono = next((f for f in LOG_FONTS if f in families), None)
        self.font_mono = tkfont.Font(root=root, family=mono, size=UI_PT - 1) if mono else \
            tkfont.nametofont("TkFixedFont", root=root)

        style = self.ttk.Style(root)
        if not self.theme and sys.platform == "win32" and "vista" in style.theme_names():
            style.theme_use("vista")
        self.colors = theme_colors(root, style, self.theme)
        c = self.colors
        style.configure("TLabelframe.Label", font=self.font_bold)
        style.configure("Muted.TLabel", foreground=c["muted"])
        style.configure("Err.TLabel", foreground=c["err"])
        style.configure("Status.TLabel", font=self.font_status)
        style.configure("Placeholder.TEntry", foreground=c["muted"])
        style.configure("TNotebook.Tab", padding=(self.S(12), self.S(3)))
        style.configure("Treeview", rowheight=max(self.S(24), int(self.font_text.metrics("linespace") * 1.7)))
        root.configure(background=c["bg"])

    def _text_widget_colors(self) -> dict:
        c = self.colors
        return {"background": c["field"], "foreground": c["fg"], "insertbackground": c["fg"],
                "highlightthickness": 1, "highlightbackground": c["border"], "highlightcolor": c["border"],
                "relief": "flat"}

    def _wrap(self, label, width: int | None = None):
        """让标签的 wraplength 跟着它被分到的宽度走。"""
        init_w = width or self.S(340)
        label.configure(wraplength=init_w)
        label._last_wrap = init_w

        def _on_cfg(e, l=label):
            nw = max(self.S(240), e.width - 2)
            if abs(nw - getattr(l, "_last_wrap", 0)) >= 2:
                l._last_wrap = nw
                l.configure(wraplength=nw)

        label.bind("<Configure>", _on_cfg)
        return label

    def _grid_when_set(self, label, var, **grid) -> None:
        """状态行：有文字才占一行，空着不留空白。"""
        label.grid(**grid)
        if not var.get():
            label.grid_remove()
        var.trace_add("write", lambda *_: label.grid() if var.get() else label.grid_remove())

    def _set_window_icon(self) -> None:
        try:
            from PIL import ImageTk
            self._window_icons = [ImageTk.PhotoImage(tray_image(s), master=self.root) for s in (64, 32, 16)]
            self.root.iconphoto(True, *self._window_icons)
        except Exception:  # noqa: BLE001
            pass

    # -- 构建主骨架与左侧栏 -------------------------------------------------
    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        import tkinter.font as tkfont
        root, S = self.root, self.S
        c = self.colors
        root.columnconfigure(0, weight=0)
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)

        families = set(tkfont.families(root))
        icon_family = "Segoe UI Symbol" if "Segoe UI Symbol" in families else self.ui_family
        nav_fonts = {
            "title": tkfont.Font(root=root, family=self.ui_family, size=UI_PT + 1, weight="bold"),
            "sub": tkfont.Font(root=root, family=self.ui_family, size=UI_PT - 1),
            "icon": tkfont.Font(root=root, family=icon_family, size=16),
        }
        self._nav_fonts = nav_fonts
        shell = sidebar_nav.SidebarShell(root, colors=c, fonts=nav_fonts, scale=S, title=SIDEBAR_TITLE,
                                         width=LEFT_COL_W)
        shell.frame.grid(row=0, column=0, sticky="nsew")
        shell.on_toggle = lambda collapsed: self.toggle_left_sidebar(collapsed)
        shell.on_rail_click = self._on_rail_click
        self.sidebar_shell = shell

        left = ttk.Frame(shell.body, padding=(S(10), S(2), S(10), S(8)))
        left.columnconfigure(0, weight=1)
        left.rowconfigure(5, weight=1)
        self.left_panel = left
        shell.set_content(left)

        right = ttk.Frame(root, padding=(S(4), S(6), S(6), S(6)))
        right.grid(row=0, column=1, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(0, weight=1)
        self.right_panel = right

        self.save_error_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(left, textvariable=self.save_error_var, style="Err.TLabel")),
                            self.save_error_var, row=0, column=0, sticky="ew", pady=(0, S(4)))
        self.fw_warn_var = tk.StringVar()
        self.fw_warn_lbl = self._wrap(ttk.Label(left, textvariable=self.fw_warn_var, style="Err.TLabel"))
        self._grid_when_set(self.fw_warn_lbl, self.fw_warn_var, row=1, column=0, sticky="ew", pady=(0, S(4)))

        self._build_conn_card(left)

        head = ttk.Frame(left)
        head.grid(row=3, column=0, sticky="ew", pady=(S(10), S(4)))
        ttk.Label(head, text="页面", font=self.font_bold).pack(side="left")
        self.push_now_btn = ttk.Button(head, text="立即推送", command=self.push_page)
        self.push_now_btn.pack(side="right")
        self.push_page_btn = ttk.Button(head, text="推送", style="Accent.TButton",
                                        command=lambda: self.push_page(refresh=False))
        self.push_page_btn.pack(side="right", padx=(0, S(6)))
        self.page_var = tk.StringVar(value=self.page)
        self.page_radios: list = []
        self.page_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(left, textvariable=self.page_status_var, style="Status.TLabel")),
                            self.page_status_var, row=4, column=0, sticky="ew", pady=(0, S(4)))

        tiles = sidebar_nav.TileAccordion(left, colors=c, fonts=nav_fonts, scale=S)
        tiles.frame.grid(row=5, column=0, sticky="nsew")
        tiles.on_select = self._on_page_tile
        self.page_tiles = tiles
        for key, title in todo_page.PAGES:
            tiles.add_tile(key, title, PAGE_ICONS[key])
        tiles.add_separator()
        tiles.add_tile("general", "通用", "⚙", selectable=False)
        tiles.add_tile("log", "日志", "≡", selectable=False)
        for key, title in todo_page.PAGES:
            shell.rail_add(key, PAGE_ICONS[key], title)
        body = {k: self._tile_box(tiles.tiles[k]) for k in tiles.tiles}
        self._build_auto_settings(body["auto"])
        self._build_dash_settings(body["dash"])
        self._build_weather_settings(body["weather"])
        self._build_todo_list(body["todo"])
        ttk.Button(body["studio"], text="打开画布工坊", command=self._open_studio_tab).grid(row=0, column=0, sticky="w")
        self._build_general_settings(body["general"])
        self._build_log_panel(body["log"])
        self.page_var.trace_add("write", lambda *_: self._sync_page_highlight())
        self._sync_page_highlight()
        self._update_tile_subtitles()

        try:
            ttk.Style(right).configure("DataTabs.TNotebook.Tab", padding=(S(12), S(3)))
        except Exception:  # noqa: BLE001
            pass
        self.data_tabs = ttk.Notebook(right, style="DataTabs.TNotebook")
        self.data_tabs.grid(row=0, column=0, sticky="nsew")
        self._build_preview_tab()
        self._build_studio_tab()
        self._build_summary_tab()
        self.data_tabs.bind("<<NotebookTabChanged>>", self._on_data_tab_changed)

    def _tile_box(self, tile):
        box = self.ttk.Frame(tile.body)
        box.pack(fill="x", pady=(0, self.S(8)))
        box.columnconfigure(0, weight=1)
        return box

    def _build_conn_card(self, left) -> None:
        """连接卡片：状态 + 连接按钮 + ⋯ 菜单；方式 / 端口 / 扫描；一行灰色板子信息。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        c = self.colors
        card = tk.Frame(left, bg=c["bg"], bd=0, highlightthickness=1, highlightbackground=c["border"],
                        highlightcolor=c["border"])
        card.grid(row=2, column=0, sticky="ew")
        conn = ttk.Frame(card, padding=(S(8), S(6), S(6), S(8)))
        conn.pack(fill="x")
        conn.columnconfigure(1, weight=1)
        self.conn_card = conn
        self.dot = tk.Label(conn, text="●", fg=STATE_STYLE["idle"][0], bg=c["bg"], bd=0,
                            font=(self.ui_family, UI_PT + 3))
        self.dot.grid(row=0, column=0, sticky="w")
        self.status_var = tk.StringVar(value=STATE_STYLE["idle"][1])
        self.status_label = self._wrap(ttk.Label(conn, textvariable=self.status_var, style="Status.TLabel"))
        self.status_label.grid(row=0, column=1, sticky="ew", padx=S(6))
        self.conn_btn = ttk.Button(conn, text="连接", style="Accent.TButton", command=self.toggle_connection)
        self.conn_btn.grid(row=0, column=2, sticky="e")
        self.conn_more_btn = sidebar_nav.IconButton(conn, "more", self._show_conn_menu, colors=c, size=S(28),
                                                    tooltip="推送新 Wi-Fi / 升级固件")
        self.conn_more_btn.widget.grid(row=0, column=3, sticky="e", padx=(S(4), 0))
        self.conn_menu = tk.Menu(self.root, tearoff=0)
        self.conn_menu.add_command(label="推送 / 配置 Wi-Fi…", command=self.open_wifi_dialog)
        self.conn_menu.add_command(label="升级固件…", command=self.start_ota)
        self.wifi_btn = _MenuEntry(self.conn_menu, 0)
        self.ota_btn = _MenuEntry(self.conn_menu, 1)

        modes = ttk.Frame(conn)
        modes.grid(row=1, column=0, columnspan=3, sticky="w", pady=(S(6), 0))
        self.transport_var = tk.StringVar(value=self.transport_var_init)
        self.mode_radios = [
            ttk.Radiobutton(modes, text=text, value=key, variable=self.transport_var, command=self.on_transport)
            for text, key in (("USB", "serial"), ("Wi-Fi", "wifi"))]
        for r in self.mode_radios:
            r.pack(side="left", padx=(0, S(10)))
        self.refresh_btn = ttk.Button(conn, text="扫描", width=5, command=self.refresh_ports)
        self.refresh_btn.grid(row=1, column=3, sticky="e", pady=(S(6), 0))
        self.search_btn = ttk.Button(conn, text="搜索", width=5, command=self.search_boards)
        self.search_btn.grid(row=1, column=3, sticky="e", pady=(S(6), 0))
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(conn, textvariable=self.port_var, width=10)
        self.port_box.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(S(5), 0))
        self.addr_var = tk.StringVar(value=addr_for_display(self.cfg.get("wifi_addr") or ""))
        self.addr_box = ttk.Combobox(conn, textvariable=self.addr_var, width=10)
        self.addr_box.grid(row=2, column=0, columnspan=4, sticky="ew", pady=(S(5), 0))
        self.conn_hint_var = tk.StringVar()
        self.conn_hint = self._wrap(ttk.Label(conn, textvariable=self.conn_hint_var, style="Muted.TLabel"))
        self.conn_hint.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(S(4), 0))
        self.conn_hint.grid_remove()
        self.push_var = tk.StringVar(value="上次推送 --:--:--")
        self.fw_var = tk.StringVar()
        self.wifi_var = tk.StringVar()
        self.screen_var = tk.StringVar()
        self.info_var = tk.StringVar()
        self.screen_label = self._wrap(ttk.Label(conn, textvariable=self.info_var, style="Muted.TLabel"))
        self.screen_label.grid(row=4, column=0, columnspan=4, sticky="ew", pady=(S(5), 0))
        for v in (self.push_var, self.fw_var, self.wifi_var, self.screen_var):
            v.trace_add("write", lambda *_: self._update_info_line())
        self._update_info_line()
        self.ota_bar = ttk.Progressbar(conn, mode="determinate", maximum=100)
        self.ota_bar.grid(row=5, column=0, columnspan=4, sticky="ew", pady=(S(6), 0))
        self.ota_bar.grid_remove()

    def _update_info_line(self) -> None:
        parts = [v.get() for v in (self.push_var, self.fw_var, self.wifi_var, self.screen_var)]
        self.info_var.set(" · ".join(p for p in parts if p and not p.endswith("—")))

    def _show_conn_menu(self) -> None:
        w = self.conn_more_btn.widget
        try:
            self.conn_menu.tk_popup(w.winfo_rootx(), w.winfo_rooty() + w.winfo_height())
        finally:
            self.conn_menu.grab_release()

    # -- 左侧栏：页面块 / 副标题 / 折叠 -------------------------------------------
    def _sync_page_highlight(self, repaint: bool = False) -> None:
        key = self.page_var.get()
        if repaint:
            self.page_tiles.select(None)
        self.page_tiles.select(key)
        self.sidebar_shell.rail_select(key)

    def _on_page_tile(self, key: str) -> None:
        if key != self.page_var.get():
            self.page_var.set(key)
        self.on_page()

    def _on_rail_click(self, key: str) -> None:
        self.toggle_left_sidebar(False)
        if key in todo_page.PAGE_KEYS:
            self.page_var.set(key)
            self.on_page()
        self._apply_left_bar()
        self.page_tiles.expand(key)

    def _open_studio_tab(self) -> None:
        if self.studio_tab is not None:
            self.data_tabs.select(self.studio_tab.frame)

    def _update_tile_subtitles(self) -> None:
        tiles = getattr(self, "page_tiles", None)
        if tiles is None:
            return
        wx = self._wx_current()
        subs = {
            "auto": f"离线 {wx['after_min']} 分钟切天气" if wx["on"] else "不切天气",
            "dash": f"{PRIMARY_CN.get(self.opts.get('primary'), '今日')} · "
                    f"{MODELS_VIEW_CN.get(self.opts.get('models_view', 'share'), '占比')}",
            "weather": wx["place"] if wx.get("lat") is not None and wx.get("place") else "未设置城市",
            "todo": self._todo_subtitle(),
            "studio": self._studio_subtitle(),
        }
        for key, text in subs.items():
            tile = tiles.tiles.get(key)
            if tile is not None:
                tile.set_subtitle(text)

    def _todo_subtitle(self) -> str:
        if not self.todo_items:
            return "暂无待办"
        left = sum(1 for it in self.todo_items if not it.get("done"))
        return f"{left} 项未完成" if left else "全部完成"

    def _studio_subtitle(self) -> str:
        cfg = self.studio_cfg if isinstance(self.studio_cfg, dict) else {}
        layouts = cfg.get("layouts") if isinstance(cfg.get("layouts"), dict) else {}
        lay = layouts.get(cfg.get("active"))
        name = lay.get("name") if isinstance(lay, dict) else None
        return name.strip() if isinstance(name, str) and name.strip() else "画布"

    def toggle_left_sidebar(self, collapsed: bool | None = None, *, _auto: bool = False) -> bool:
        want = (not self._sidebar_collapsed) if collapsed is None else bool(collapsed)
        if not _auto:
            self._auto_collapsed_studio = False
            self._sidebar_before_studio = None
        self._sidebar_collapsed = want
        self._apply_left_bar()
        return want

    def _apply_left_bar(self) -> None:
        studio = self.studio_tab is not None and self._is_studio_tab_active()
        shell = self.sidebar_shell
        shell.set_title("画布工坊" if studio else SIDEBAR_TITLE)
        shell.set_content(self.studio_tab.sidebar if studio else self.left_panel)
        shell.set_width(self._studio_sidebar_w() if studio else LEFT_COL_W)
        shell.set_collapsed(self._sidebar_collapsed)

    # -- 窗口大小 ----------------------------------------------------------
    def _initial_geometry(self) -> None:
        root = self.root
        visible = root.state() == "normal"
        if visible:
            root.withdraw()
        for _ in range(3):
            root.update()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight() - SCREEN_MARGIN
        w = min(max(self.S(DEFAULT_W), root.winfo_reqwidth()), sw)
        h = min(max(self.S(DEFAULT_H), root.winfo_reqheight()), sh)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        if visible:
            root.deiconify()

    def _fit_window(self) -> None:
        root = self.root
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight() - SCREEN_MARGIN
        mapped = bool(root.winfo_ismapped())
        cur_w, cur_h = (root.winfo_width(), root.winfo_height()) if mapped else (0, 0)
        need_w, need_h = root.winfo_reqwidth(), root.winfo_reqheight()
        if need_w <= cur_w and need_h <= cur_h:
            return
        w, h = min(max(need_w, cur_w), sw), min(max(need_h, cur_h), sh)
        x, y = (root.winfo_x(), root.winfo_y()) if mapped else ((sw - w) // 2, (sh - h) // 3)
        root.geometry(f"{w}x{h}+{max(0, min(x, sw - w))}+{max(0, min(y, sh - h))}")

    # -- 串口 / Wi-Fi / 连接 ------------------------------------------------
    def refresh_ports(self, initial: bool = False) -> None:
        self._port_error = ""
        try:
            ports = self._ports_fn()
        except Exception as e:  # noqa: BLE001
            ports = []
            log.warning("枚举串口失败: %s", e)
            self._port_error = "枚举串口失败（见日志）"
        self._port_map = {host.describe_port(p): p.device for p in ports}
        self.port_box["values"] = [AUTO_PORT, *self._port_map]
        if initial or not self.port_var.get():
            want = self.cfg.get("port")
            want = None if not want or host.is_tcp_port(str(want)) else str(want)
            for text, dev in self._port_map.items():
                if dev == want:
                    self.port_var.set(text)
                    break
            else:
                self.port_var.set(want or AUTO_PORT)
        self._update_conn_hint()

    def selected_port(self) -> str | None:
        text = self.port_var.get().strip()
        if not text or text == AUTO_PORT:
            return None
        return self._port_map.get(text) or text.split()[0]

    def _update_conn_hint(self) -> None:
        if self._conn_error and self.worker is not None:
            hint = "连不上，自动重试中"
        elif self.transport() == "wifi":
            hint = "" if self.addr_var.get().strip() else "填板子 IP，或点「搜索」"
        elif self._port_error:
            hint = self._port_error
        elif not self._port_map:
            hint = NO_PORT_HINT
        else:
            sel = self.selected_port()
            hint = "" if sel is None or sel in self._port_map.values() else f"没有找到 {sel}"
        self.conn_hint_var.set(hint)
        if hint:
            self.conn_hint.grid()
        else:
            self.conn_hint.grid_remove()

    def transport(self) -> str:
        return "wifi" if self.transport_var.get() == "wifi" else "serial"

    def _show_transport(self) -> None:
        wifi = self.transport() == "wifi"
        for show, hide in ((self.addr_box, self.port_box), (self.search_btn, self.refresh_btn)) if wifi else \
                          ((self.port_box, self.addr_box), (self.refresh_btn, self.search_btn)):
            hide.grid_remove()
            show.grid()
        self._update_conn_hint()

    def on_transport(self) -> None:
        self._show_transport()
        self.cfg["transport"] = self.transport()
        self._save_top(transport=self.transport())

    def _refresh_addr_values(self) -> None:
        self._addr_map = {board_label(b): board_addr(b) for b in self._found}
        last = addr_for_display(self.cfg.get("wifi_addr") or "")
        values = list(self._addr_map)
        if last and last not in self._addr_map.values():
            values.append(last)
            self._addr_map[last] = last
        self.addr_box["values"] = values

    def selected_addr(self) -> str | None:
        text = self.addr_var.get().strip()
        if not text:
            return None
        return self._addr_map.get(text) or text

    def search_boards(self) -> None:
        if self._searching or self.worker is not None:
            return
        self._searching = True
        self.search_btn.configure(state="disabled", text="搜索中…")
        self._set_status("connecting", "正在局域网里搜索板子…")

        def run():
            try:
                self.events.put(("found", self._discover_fn()))
            except Exception as e:  # noqa: BLE001
                self.events.put(("found_error", f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True, name="discover").start()

    def _on_found(self, boards: list[dict] | None, error: str = "") -> None:
        self._searching = False
        self.search_btn.configure(state="disabled" if self.worker is not None else "normal", text="搜索")
        idle = (lambda text: self._set_status("idle", text)) if self.worker is None else (lambda text: None)
        if boards is None:
            log.warning("搜索板子失败: %s", error)
            idle("搜索失败（见日志），可以手动填 IP")
            return
        self._found = boards
        self._refresh_addr_values()
        if not boards:
            log.warning("没有找到板子：确认板子已连上 Wi-Fi，或手动填它的 IP（广播被路由器拦住时常见）")
            idle("没找到板子，可以手动填 IP")
            return
        log.info("找到 %d 块板子：%s", len(boards), "；".join(board_label(b) for b in boards))
        idle(f"找到 {len(boards)} 块板子")
        saved = addr_for_display(self.cfg.get("wifi_addr") or "")
        pick = next((b for b in boards if board_addr(b) == saved), None) or \
            (boards[0] if len(boards) == 1 else None)
        if pick is not None and (not self.addr_var.get().strip() or self.selected_addr() == saved):
            self.addr_var.set(board_label(pick))
        self._update_conn_hint()

    def on_board_connected(self, ip, port=None) -> None:
        """配网成功：把板子的 IP 记成 wifi_addr（预填，不自动切方式）。"""
        if not isinstance(ip, str) or not ip:
            return
        addr = ip if port in (None, discovery.DEFAULT_TCP_PORT) else f"{ip}:{port}"
        self.cfg["wifi_addr"] = addr
        self._save_top(wifi_addr=addr)
        self._refresh_addr_values()
        self.addr_var.set(addr)
        log.info("板子已连上 Wi-Fi：%s（已填入 Wi-Fi 地址）", addr)

    def auto_connect(self) -> None:
        if self.worker is not None:
            return
        if self.transport() == "wifi" and not self.selected_addr():
            self.search_boards()
            return
        self.toggle_connection()

    # -- 配网 & OTA ---------------------------------------------------------
    def can_provision(self) -> bool:
        transport, proto = self.link_info
        if self.worker is None or proto != "v2" or self.wifi_unsupported():
            return False
        if transport == "serial":
            return True
        return transport == "tcp" and bool(self.cfg.get("ota_token"))

    def wifi_unsupported(self) -> bool:
        return self.wifi_note.startswith("固件不支持")

    def wifi_text(self) -> str:
        transport, proto = self.link_info
        if transport is None:
            return "—"
        if transport == "tcp":
            return f"已通过 Wi-Fi 连接 {self._connected_addr}"
        if proto == "v1":
            return "固件是 v1，不支持"
        if self.wifi_note:
            return self.wifi_note
        return format_wifi_status(self.wifi_status) if self.wifi_status else "读取中…"

    def _update_screen_ui(self) -> None:
        text, bad = format_screen(self.link_info[0] is not None, self.display_fault, self.last_refresh)
        self.screen_var.set(text)
        self.screen_label.configure(foreground=STATE_STYLE["error"][0] if bad else "")

    def _update_wifi_ui(self) -> None:
        self._update_screen_ui()
        self.fw_var.set("固件：" + (self.fw_version or "—"))
        self.wifi_var.set("Wi-Fi：" + self.wifi_text())
        prov_state = "normal" if self.can_provision() else "disabled"
        self.wifi_btn.configure(state=prov_state)
        if getattr(self, "settings_wifi_btn", None) is not None:
            self.settings_wifi_btn.configure(state=prov_state)
        if getattr(self, "wifi_perm_hint_var", None) is not None:
            need_pair = (self.worker is not None and self.link_info == ("tcp", "v2")
                         and not self.cfg.get("ota_token") and not self.wifi_unsupported())
            self.wifi_perm_hint_var.set(
                "提示：首次用 USB 连一次上位机完成自动配对后，即可无线推送新 Wi-Fi" if need_pair else ""
            )
        self.ota_btn.configure(state="normal" if self.can_ota() else "disabled")
        self._update_page_ui()
        if self.wifi_dialog is not None:
            self.wifi_dialog.set_connected(self.can_provision())

    def can_ota(self) -> bool:
        return (self.worker is not None and self.link_info == ("tcp", "v2")
                and bool(self.cfg.get("ota_token")) and not self.ota_running)

    def _ask_firmware_file(self) -> str:
        build = Path(__file__).resolve().parents[1] / "firmware" / ".pio" / "build" / "waveshare_esp32_42tri"
        kwargs = {"title": "选择固件文件", "filetypes": [("固件", "*.bin"), ("所有文件", "*.*")],
                  "initialdir": str(build) if build.is_dir() else None, "parent": self.root}
        if self._file_dialog is not None:
            return self._file_dialog(**kwargs) or ""
        from tkinter import filedialog
        return filedialog.askopenfilename(**{k: v for k, v in kwargs.items() if v is not None}) or ""

    def start_ota(self) -> None:
        if not self.can_ota():
            return
        path = self._ask_firmware_file()
        if not path:
            return
        image, err = host.read_firmware(path)
        if err:
            self._set_status("error", ota_error_text(err))
            log.warning("%s：%s", Path(path).name, ota_error_text(err))
            return
        if not self.ask_yes_no("升级固件", f"把 {Path(path).name}（{len(image) // 1024} KB）写入板子？\n\n"
                               "升级期间屏幕不刷新，大约 1 分钟；完成后板子自动重启。"
                               "如果新固件起不来，板子会自动回到旧固件。"):
            return
        self.ota_running = True
        self.worker.request_ota(image, self.cfg["ota_token"])
        self._set_status("connecting", "升级固件中 0%")
        self._show_ota_bar(0)
        log.info("准备升级固件：%s", Path(path).name)
        self._update_wifi_ui()

    def _show_ota_bar(self, pct: int | None) -> None:
        if pct is None:
            self.ota_bar.grid_remove()
            return
        self.ota_bar.configure(value=pct)
        self.ota_bar.grid()

    def _on_ota(self, ev: tuple) -> None:
        if ev[1] == "progress":
            sent, total = ev[2], ev[3]
            pct = sent * 100 // max(1, total)
            self._set_status("connecting", f"升级固件中 {pct}%")
            self._show_ota_bar(pct)
            return
        res = ev[2]
        self.ota_running = False
        self._show_ota_bar(None)
        if res.get("ok"):
            self._set_status("connecting", "升级完成，板子正在重启…")
            log.info("升级完成，板子正在重启…（重连后会显示新的固件版本）")
        else:
            text = ota_error_text(res.get("err", ""))
            self._set_status("error", text)
            log.warning("%s", text)
        self._update_wifi_ui()

    def _on_auto_pair(self, res: dict) -> None:
        token = (res.get("pair") or {}).get("token") if res.get("ok") else None
        if token:
            if self.cfg.get("ota_token") != token:
                self.cfg["ota_token"] = token
                self._save_top(ota_token=token)
                log.info("已和板子配对，之后可以通过 Wi-Fi 升级固件或无线推送新 Wi-Fi")
        elif res.get("err") not in ("stopped", "not_connected"):
            log.info("板子没有给配对码（%s），这块固件不支持 Wi-Fi 升级", res.get("err") or "无回复")
        self._update_wifi_ui()

    def open_wifi_dialog(self) -> None:
        if not self.can_provision():
            return
        if self.wifi_dialog is not None:
            self.wifi_dialog.top.lift()
            return
        self.wifi_dialog = WifiDialog(self)

    def send_command(self, tag: str, msg: dict, timeout: float = 5.0) -> bool:
        if self.worker is None:
            return False
        self.worker.request_command(tag, msg, timeout)
        return True

    def ask_yes_no(self, title: str, message: str, parent=None) -> bool:
        from tkinter import messagebox
        return bool(messagebox.askyesno(title, message, parent=parent or self.root))

    def toggle_connection(self) -> None:
        if self.worker is not None:
            if self.ota_running and not self.ask_yes_no(
                    "正在升级固件", "固件还在写入板子。现在断开会中断升级（板子仍是旧固件，不会变砖）。\n\n仍要断开吗？"):
                return
            self._user_stop = True
            self.worker.stop()
            self.conn_btn.configure(state="disabled", text="断开中…")
            self._set_status("connecting", "正在断开…")
            return
        if host.serial is None:
            self._set_status("error", "未安装 pyserial")
            return
        if self.transport() == "wifi":
            addr = self.selected_addr()
            if not addr:
                self._set_status("error", "请先点「搜索」，或填写板子的 IP")
                return
            port = wifi_url(addr)
            self._connected_addr = addr_for_display(addr)
            if self.cfg.get("wifi_addr") != self._connected_addr:
                self.cfg["wifi_addr"] = self._connected_addr
                self._save_top(wifi_addr=self._connected_addr)
        else:
            port = self.selected_port()
        self._user_stop = False
        self._conn_error = False
        self.worker = self._worker_factory(
            self.cfg, port, self.events, ports_fn=self._ports_fn,
            options={**self.opts, "primary": self.primary_var.get(), "mouse": self.mouse_var.get(),
                     "calendar": bool(self.calendar_var.get())})
        self.worker.start()
        self.conn_btn.configure(text="断开")
        self._lock_inputs(True)
        self._set_status("connecting", "连接中…")
        self._update_wifi_ui()

    def _lock_inputs(self, locked: bool) -> None:
        state = "disabled" if locked else "normal"
        for w in (self.port_box, self.addr_box, self.search_btn, self.refresh_btn, *self.mode_radios):
            w.configure(state=state)

    def _set_status(self, state: str, text: str | None = None) -> None:
        self._status = (state, text or STATE_STYLE[state][1])
        self._render_status()

    def _render_status(self) -> None:
        state, text = self._status
        color = STATE_STYLE[state][0]
        if self.silent and state in ("v2", "v1"):
            color = STATE_STYLE["connecting"][0]
            age = f"，已 {int(self.silent_age)} 秒没有回复" if self.silent_age else ""
            text = f"无响应{age}"
        self.dot.configure(fg=color)
        self.status_var.set(text)
        if self.tray is not None:
            self.tray.set_title(f"{TRAY_TITLE} · {text}")

    def _report_save(self, err: str) -> None:
        self.save_error_var.set(f"保存设置失败：{err}。改动只在本次运行里有效。" if err else "")

    def _save(self, **updates) -> None:
        self._report_save(host.save_config_checked(self.config_path, None, v2=updates))

    def _save_top(self, **updates) -> None:
        self._report_save(host.save_config_checked(self.config_path, updates))

    # -- 轮询 --------------------------------------------------------------
    def _poll(self) -> None:
        if self._closing:
            return
        try:
            self._drain_events()
            self._drain_log()
        finally:
            if not self._closing:
                self._poll_job = self.root.after(POLL_MS, self._poll)

    def _drain_events(self) -> None:
        changed = False
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            kind = ev[0]
            if kind == "status":
                self._set_status(ev[1], ev[2])
                if self.worker is not None:
                    self._conn_error = ev[1] == "error"
                    self._lock_inputs(not self._conn_error)
                    self._update_conn_hint()
            elif kind == "msg":
                self.msgs[ev[1]] = ev[2]
                self.msg_times[ev[1]] = ev[3] if isinstance(ev[3], datetime) else datetime.now()
                self.push_var.set("上次推送 " + _hhmm_ts(ev[3]))
                changed = True
            elif kind == "link":
                self.link_info = (ev[1], ev[2])
                self._schedule_preview()
                if ev[1] is None:
                    self.wifi_status, self.wifi_note = None, ""
                elif self.link_info == ("tcp", "v2") and not self.cfg.get("ota_token") and not self._pair_hint_shown:
                    self._pair_hint_shown = True
                    log.info("还没和板子配对：用 USB 线连一次上位机后，就能通过 Wi-Fi 升级固件或无线推送新 Wi-Fi")
                self._update_wifi_ui()
            elif kind == "wifi":
                if ev[1] == "status":
                    self.wifi_status, self.wifi_note = ev[2], ""
                    self._update_wifi_ui()
                if self.wifi_dialog is not None:
                    self.wifi_dialog.handle(ev)
            elif kind == "cmd":
                if ev[1] == "auto_status":
                    self._on_auto_status(ev[2])
                elif ev[1] == "auto_pair":
                    self._on_auto_pair(ev[2])
                elif ev[1] in ("todo", "page", "studio", "dashimg"):
                    self._on_ui_cmd(ev[1], ev[2])
                elif self.wifi_dialog is not None:
                    self.wifi_dialog.handle(ev)
            elif kind == "fault":
                self.display_fault = ev[1]
                self._update_screen_ui()
            elif kind == "refreshed":
                self.last_refresh = ev[1]
                self.refresh_count += 1
                self._update_screen_ui()
                self._end_refresh(ev[1])
            elif kind == "silent":
                self.silent, self.silent_age = bool(ev[1]), ev[2]
                self._render_status()
            elif kind == "reboot":
                log.info("板子刚重启过")
                self.last_refresh = None
                self.refresh_count = 0
                self._update_screen_ui()
            elif kind == "port":
                self._on_port_followed(ev[1])
            elif kind == "todo_auto":
                if ev[1].get("ok"):
                    self.todo_status_var.set(f"{_hhmm_ts()} 日期变了，已自动重新推送待办")
            elif kind == "studio_auto":
                if ev[1].get("ok"):
                    ppm = ev[1].get("ppm")
                    if isinstance(ppm, (bytes, bytearray)) and ppm:
                        self._studio_view_ppm = bytes(ppm)
                    elif self.studio_tab is not None:
                        try:
                            self.studio_tab.controller.set_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
                            r_auto = self.studio_tab.controller.render(refresh_data=True)
                            self._studio_view_ppm = todo_page.to_ppm(r_auto["preview"])
                        except Exception:  # noqa: BLE001
                            pass
                    self._studio_pending_preview = None
                    self._studio_dirty = False
                    self._studio_pushed_ts = _hhmm_ts()
                    self._studio_view_note = f"{self._studio_pushed_ts} 画布工坊"
                    if self.view_page == "studio":
                        self._show_studio_view()
                    if self.studio_tab is not None:
                        self.studio_tab.set_status(f"{self._studio_pushed_ts} 已后台自动更新画布")
                elif self.studio_tab is not None:
                    err_txt = page_error_text(ev[1].get("err", ""), studio_size=ev[1].get("size"))
                    self.studio_tab.set_status(err_txt)
            elif kind == "dash_auto":
                self._on_dash_auto(ev[1])
            elif kind == "img_mode":
                self._img_mode_probe = bool(ev[1])
                self._schedule_preview()
            elif kind == "fw":
                self.fw_version = ev[1]
                if ev[1]:
                    self._fw_seen = ev[1]
                self.fw_var.set("固件：" + (ev[1] or "—"))
                if fw_outdated(ev[1]):
                    self.fw_warn_var.set(
                        f"板载固件 {ev[1]} 落后于当前源码 {SOURCE_FW_VERSION}，建议点击「升级固件…」；"
                        "升级后仪表盘改由电脑渲染，以后改显示不用再刷固件"
                    )
                    self._fw_outdated_note = f"板载固件 {ev[1]} 落后于源码 {SOURCE_FW_VERSION}，建议「升级固件…」"
                    log.warning("板子固件版本 %s 落后于当前源码 %s，建议升级固件（升级后仪表盘改由电脑渲染，以后改显示不用再刷固件）",
                                ev[1], SOURCE_FW_VERSION)
                else:
                    self.fw_warn_var.set("")
                    self._fw_outdated_note = ""
                    if ev[1]:
                        log.info("板子固件版本 %s", ev[1])
                self._refresh_preview_note()
                if self._dash_view():
                    self._schedule_preview()
            elif kind == "ota":
                self._on_ota(ev)
            elif kind == "tray":
                if ev[1] == "show":
                    self.show_window()
                elif ev[1] == "quit":
                    if self.request_quit():
                        return
            elif kind == "local_msgs":
                if self._on_local_msgs(ev[1], ev[2], ev[3] if len(ev) > 3 else None):
                    changed = True
            elif kind == "zcode_stats":
                self._on_zcode_stats(ev[1])
            elif kind == "quota_catalog":
                self._on_quota_catalog(ev[1], ev[2])
            elif kind == "preview":
                self._on_preview(ev[1], ev[2])
            elif kind == "wxpreview":
                self._on_wx_preview(ev[1], ev[2])
            elif kind == "geo":
                self._on_geo(ev[1], ev[2], ev[3])
            elif kind == "wx":
                self._on_wx(ev[1], ev[2])
            elif kind == "found":
                self._on_found(ev[1])
            elif kind == "found_error":
                self._on_found(None, ev[1])
            elif kind == "done":
                self.worker = None
                self.link_info, self.wifi_status, self.wifi_note = (None, None), None, ""
                self.display_fault = self.last_refresh = self.fw_version = None
                self.refresh_count = 0
                self.fw_warn_var.set("")
                self._fw_outdated_note = ""
                self.silent, self.silent_age, self._conn_error = False, None, False
                self.ota_running = False
                self._show_ota_bar(None)
                self._todo_busy = False
                self.refreshing = False
                if self._refresh_job is not None:
                    self.root.after_cancel(self._refresh_job)
                    self._refresh_job = None
                self.wx_status_var.set("")
                self.conn_btn.configure(state="normal", text="连接")
                self._lock_inputs(False)
                self._show_transport()
                self._update_wifi_ui()
                self._schedule_preview()
                if self._user_stop:
                    self._set_status("idle")
        if changed:
            self._render_summary()

    def _on_port_followed(self, device: str) -> None:
        if self.transport() != "serial" or self.selected_port() is None or not device:
            return
        text = next((t for t, d in self._port_map.items() if d == device), device)
        self.port_var.set(text)

    def _on_auto_status(self, res: dict) -> None:
        if res.get("ok"):
            if res.get("status"):
                self.wifi_status, self.wifi_note = res["status"], ""
        elif any(k in res.get("err", "") for k in ("unknown", "bad_type", "unsupported")):
            self.wifi_note = "固件不支持 Wi-Fi（需 1.3.0 以上）"
        elif res.get("err") not in ("stopped", "not_connected"):
            self.wifi_note = f"读取失败（{cmd_error_text(res.get('err', ''))}）"
        self._update_wifi_ui()

    # -- 托盘 / 关闭 -------------------------------------------------------
    def show_window(self) -> None:
        if self._in_tray:
            self._in_tray = False
            self._schedule_preview()
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def on_window_close(self) -> None:
        if self.tray is None:
            log.info("关闭窗口：没有托盘，直接退出")
            self.request_quit()
            return
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            if not self.cfg.get("tray_note_off"):
                self._show_tray_note()
        self.root.withdraw()
        self._in_tray = True

    def _build_tray_note(self):
        return build_tray_note_window(self, TRAY_TITLE)

    def _tray_note_dialog(self) -> bool:
        top, dont, ok = self._build_tray_note()
        center_over(top, self.root)
        try:
            top.grab_set()
        except self.tk.TclError:
            pass
        ok.focus_set()
        self.root.wait_window(top)
        return bool(dont.get())

    def _show_tray_note(self) -> None:
        if self._tray_note_dialog():
            self.cfg["tray_note_off"] = True
            self._save_top(tray_note_off=True)

    def request_quit(self) -> bool:
        if self.ota_running:
            self.show_window()
            if not self.ask_yes_no("正在升级固件", "固件还在写入板子，现在退出会中断升级"
                                   "（板子仍是旧固件，不会变砖）。\n\n仍要退出吗？"):
                return False
        self.on_close()
        return True

    def on_close(self) -> None:
        self._closing = True
        self.flush_studio_save()
        if self.studio_tab is not None:
            self.studio_tab.cancel_jobs()
        if self.studio_popout_tab is not None:
            self.studio_popout_tab.cancel_jobs()
            self.studio_popout_tab = None
        if self.studio_popout is not None:
            try:
                self.studio_popout.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.studio_popout = None
        if getattr(self, "detail_view", None) is not None:
            self.detail_view.cancel_jobs()
        for job in (self._preview_job, self._resize_job, self._refresh_job, self._studio_save_job, self._detail_job):
            if job is not None:
                self.root.after_cancel(job)
        self._preview_job = self._resize_job = self._refresh_job = self._studio_save_job = self._detail_job = None
        if self._poll_job is not None:
            self.root.after_cancel(self._poll_job)
            self._poll_job = None
        if self.wifi_dialog is not None:
            self.wifi_dialog.close()
        if self.worker is not None:
            self.worker.stop()
            self.worker.join(CLOSE_JOIN_S)
        detach_log_handler(self.log_handler)
        if self.tray is not None:
            self.tray.stop()
        self.root.destroy()


def main(argv: list[str] | None = None) -> int:
    import argparse
    import tkinter as tk
    ap = argparse.ArgumentParser(description="墨水屏副屏上位机（窗口 + 托盘）")
    ap.add_argument("--tray", action="store_true", help="启动时不显示窗口，只在托盘里运行")
    args = ap.parse_args(argv)
    setup_file_log()
    log.info("上位机启动（%s）", sys.executable)
    instance = acquire_single_instance()
    if instance is None:
        log.info("已经有一个上位机在运行，这次不启动")
        if not args.tray:
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showinfo(TRAY_TITLE, "上位机已经在运行了，请点任务栏托盘里的图标打开窗口。", parent=r)
            r.destroy()
        return 0
    enable_dpi_awareness()
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EpaperSidescreen.Host")
        except (OSError, AttributeError):
            pass
    root = tk.Tk()
    apply_tk_scaling(root)
    autostart = RegistryAutostart() if sys.platform == "win32" else None
    app = App(root, tray_factory=Tray, autostart=autostart, start_hidden=args.tray)
    root.after(150, app.refresh_quota_catalog)
    root.after(300, app.auto_connect)
    root.mainloop()
    log.info("上位机退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
