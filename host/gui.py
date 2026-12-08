#!/usr/bin/env python3
"""墨水屏副屏 · 上位机小窗口（tkinter）。

把 epaper_host.py 的 v2 推送会话包进一个窗口：选串口或 Wi-Fi 板子、连接 / 断开、改显示设置、
看最近推送的数据（墨水屏预览 + 明细）和日志；USB 连着时还能给板子配 Wi-Fi（配网…）。协议逻辑全部复用
epaper_host（Link / V2Pusher / push_v2），这里不重写。屏幕预览由固件自己的绘图代码离线编出的
epaper_render.exe 画（firmware/test/preview/build.sh），所以和真屏不会走样。

  py -3.14 host/gui.py      # 带控制台
  pyw -3.14 host/gui.py     # 无控制台
  pyw -3.14 host/gui.py --tray   # 不弹窗口，直接在托盘里运行（开机自启用的就是这个）

关窗口 = 收进托盘，继续推送；托盘图标右键「退出」才真正退出。同一时间只能开一个。

只支持 v2 固件；板子是 v1 固件时只显示状态，不推送（v1 统计请用 epaper_host.py）。
文件分三层，前两层不依赖 tkinter，可无界面测试：
  1. 纯函数 / 小类：配置保存、摘要格式化、预览渲染、日志队列
  2. HostWorker：后台线程里跑一个 v2 会话（等价于 main() 的 v2 循环）
  3. App / WifiDialog：窗口，只管控件和轮询队列

窗口分两列：左 = 连接 + 页面推送 + 功能标签页（额度 / 待办 / 设置 / 日志），右 = 主展示区（屏幕预览 / 数据明细）。
装了 sv-ttk 就用 Windows 11 风格并跟随系统明暗，没装用原生主题；颜色全部从主题取，不写死。
"""
from __future__ import annotations

import logging
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dash_image  # noqa: E402
import dashboard_v2  # noqa: E402
import detail_tables  # noqa: E402
import detail_view  # noqa: E402
import discovery  # noqa: E402
import epaper_host as host  # noqa: E402
import sidebar_nav  # noqa: E402
import studio_model  # noqa: E402
import studio_tab  # noqa: E402
import tm_source  # noqa: E402
import todo_page  # noqa: E402
import weather  # noqa: E402
import gui_dialogs  # noqa: E402
import gui_helpers  # noqa: E402
import gui_tray  # noqa: E402
from gui_dialogs import SCAN_TIMEOUT_S, WifiDialog  # noqa: E402,F401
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
PREVIEW_DEBOUNCE_MS = 500   # 一轮推送的几条消息陆续到，攒一下再渲染
PREVIEW_RESIZE_DEBOUNCE_MS = 60  # 拖窗口改变大小时的防抖间隔
STUDIO_SAVE_DEBOUNCE_MS = 350    # 画布工坊编辑防抖写盘与 PPM 生成间隔
PREVIEW_SCALE = 2          # 初始默认 2 倍（800×600）；窗口显示后随预览区自适应等比放大
LOG_FONTS = ("Cascadia Mono", "Consolas")
UI_FONT = "Microsoft YaHei UI"
UI_PT = 10
GAP = 6                    # 分组之间的间距（96 DPI 下的像素）
SIDEBAR_TITLE = "墨水屏副屏"
PAGE_ICONS = {"auto": "◐", "dash": "▤", "weather": "☀", "todo": "☑", "studio": "▦"}
LEFT_COL_W = 320           # 左列固定宽度（96 DPI），保持常驻、切 Tab 零跳变
DEFAULT_W, DEFAULT_H = 1420, 840    # 统一宽敞默认窗口尺寸（96 DPI；高分屏按缩放与屏幕可用区夹紧）
STUDIO_DEFAULT_W, STUDIO_DEFAULT_H = 1420, 840   # 画布工坊独立弹窗默认宽敞尺寸
MIN_W, MIN_H = 900, 560
SCREEN_MARGIN = 80         # 任务栏 + 标题栏
_UNSET = object()
AUTO_PORT = "自动"
NO_PORT_HINT = "没有找到串口"
DISCONNECTED_PAGE_TEXT = "没连接板子，不能推送"
REFRESHING_TEXT = "屏幕刷新中，约 20 秒…"
REFRESH_TIMEOUT_MS = 45000          # 固件没有「开始刷新」事件：最多等这么久再放开按钮
WX_PLACEHOLDER = "输入城市名（中文或英文）"


def apply_theme(root) -> str:
    """装了 sv-ttk（Sun Valley，Windows 11 风格）就用它并跟随系统明暗 -> "light" / "dark"；没装或出错 -> ""（用原生主题）。"""
    try:
        import sv_ttk
        sv_ttk.set_theme("dark" if system_dark() else "light", root)
        return sv_ttk.get_theme(root)
    except Exception:  # noqa: BLE001 - 没有 sv-ttk 也要能跑
        return ""




class App:
    """主窗口。左列：连接卡片 / 页面快捷推送 / 功能标签页（额度·待办·设置·日志）；右列：屏幕预览·数据明细。"""

    def __init__(self, root, cfg: dict | None = None, config_path: Path | None = None,
                 ports_fn=list_serial_ports, worker_factory=HostWorker, discover_fn=discovery.discover,
                 file_dialog=None, geocode_fn=weather.search_city, weather_fetch=None, renderer="auto", tray_factory=None, autostart=None, start_hidden=False):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.config_path = Path(config_path) if config_path else default_config_path()
        self._ports_fn = ports_fn
        self._worker_factory = worker_factory
        self._discover_fn = discover_fn
        self._geocode_fn = geocode_fn
        self._file_dialog = file_dialog          # (**askopenfilename 参数) -> 路径或 ""；测试里替换掉
        self.autostart = autostart               # RegistryAutostart 或测试替身；None = 不显示开机自启
        self.tray = None                         # 有托盘时关窗口 = 收进托盘
        self._tray_hint_shown = False
        # 预览渲染器命令："auto" = 找编好的 epaper_render；None = 没有（显示编译提示）；测试里传假渲染器
        self.renderer_note = ""
        if renderer == "auto":
            exe = find_renderer()
            renderer = [str(exe)] if exe else None
            if exe and renderer_stale(exe):
                self.renderer_note = "渲染器比固件源码旧，预览可能和真屏不同；请重新编译（" + RENDER_BUILD_CMD + "）"
        self.preview_ppm: bytes | None = None     # 最近一次渲染结果（1×）
        self._preview_img = None                  # PhotoImage 要留引用，否则被回收
        self._preview_job = None
        self._resize_job = None
        self._placeholder_text = ""
        self.ota_running = False
        self.fw_version: str | None = None       # 本次连接上板子报的固件版本
        self._img_mode_probe: bool | None = None  # 版本未知时 worker 试探出的「是否支持整图模式」
        self._fw_seen: str | None = None         # 最近一次见过的板子固件版本（断开后预览仍按它决定画不画整图）
        self._dash_img_ppm: bytes | None = None  # 固件 >= 1.9.0：电脑渲染的仪表盘整图（预览 / 刚推送的那张）
        self._dash_img_note: str = ""
        self._old_fw_hint_logged = False
        self._pair_hint_shown = False
        self.worker: HostWorker | None = None
        self.wifi_dialog: WifiDialog | None = None
        self.link_info: tuple = (None, None)     # (transport, proto) of the live connection
        self.wifi_status: dict | None = None     # last `WIFI status` of the board (USB serial only)
        self.wifi_note = ""                      # e.g. firmware too old for Wi-Fi
        self.display_fault: str | None = None    # board's display-fault DIAG line on this connection
        self.last_refresh: datetime | None = None  # last "refresh done" the board reported
        self.silent = False                      # 已连接但 > 90 秒没有回复
        self.silent_age: float | None = None
        self._status: tuple[str, str] = ("idle", STATE_STYLE["idle"][1])
        self._connected_addr = ""
        self._found: list[dict] = []
        self._addr_map: dict[str, str] = {}
        self._searching = False
        self.events: queue.Queue = queue.Queue()
        self.preview = PreviewRenderer(renderer, self.events) if renderer else None
        self.wx_previewer = WeatherPreviewer(renderer, self.events, fetch=weather_fetch)
        self.wx_ppm: bytes | None = None          # 天气页预览（1×）；wx_note = 没有图时要显示的文字
        self.wx_note = ""
        self.wx_text = ""                         # 没有图时预览区里的文字（没设置城市 / 拉取失败）
        self._dash_note = ""
        self._todo_view_ppm: bytes | None = None  # 屏幕预览标签里的待办页（待办改了就作废）
        self.msgs: dict[str, dict] = {}
        self.msg_times: dict[str, datetime] = {}  # 每类消息上次推送的时间（数据明细用）
        self.refresh_count = 0                    # 本次连接里屏幕刷新完成的次数
        self._closing = False
        self._in_tray = False                     # 窗口收在托盘里：不渲染预览，显示时补渲染一次
        self._user_stop = False
        self._port_map: dict[str, str] = {}
        self._conn_error = False                  # 工作线程在重试连接
        self.refreshing = False                   # 屏幕正在刷新（命令成功后到 refreshed / 超时）
        self._refresh_job = None
        self._push_page: str | None = None        # 「推送」/「立即推送」已交给工作线程、还没有结果的页面
        self._push_refresh = False                # 这次推送带不带 refresh_now（立即推送）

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
        self.wx = weather.weather_options(cfg)        # 规整后的 v2.weather；没配过 = None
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
        self.studio_tab: studio_tab.StudioTab | None = None
        self.studio_popout = None
        self.studio_popout_tab: studio_tab.StudioTab | None = None
        self._sidebar_collapsed: bool = False
        self._sidebar_before_studio: bool | None = None
        self._auto_collapsed_studio: bool = False
        self.page = v2cfg.get("page") if v2cfg.get("page") in todo_page.PAGE_KEYS else "auto"   # 屏幕当前（上次推送 / 保存）
        self.view_page = self.page                # 屏幕预览标签正在看的页面（单选框）；点它不会发给板子
        self._todo_dirty = True                   # 待办改过（或这次运行还没推送过）：推送「待办」页要先推图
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
            except Exception as e:  # noqa: BLE001 - 没有 pystray / Pillow 等：关窗口就是退出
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
        root.after(150, lambda: self._sync_page_highlight(repaint=True))   # sv-ttk 空闲时会重置自绘控件的底色
        if not self._dash_view():
            self._show_view()                  # 上次选的是待办 / 天气：预览标签直接显示它
        if self.load_error:
            log.warning("%s", self.load_error)
        if host.serial is None:
            log.error("未安装 pyserial：pip install -r requirements.txt")
        self._poll_job = root.after(POLL_MS, self._poll)

    # -- 样式 / 主题 -------------------------------------------------------
    def S(self, n: float) -> int:
        """按界面缩放换算像素（96 DPI = 1）。"""
        return int(round(n * self.ui_scale))

    def _setup_style(self) -> None:
        """主题（sv-ttk 跟随系统明暗，没装就用原生）、字体、颜色。所有颜色从主题里取，不写死。"""
        import tkinter.font as tkfont
        root = self.root
        try:
            self.ui_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        except Exception:  # noqa: BLE001
            self.ui_scale = 1.0
        self.theme = apply_theme(root)               # "light" / "dark" / ""（没有 sv-ttk）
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
            try:   # sv-ttk 的字体是负数像素（不跟 DPI），换成磅数 + 雅黑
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
        """让标签的 wraplength 跟着它被分到的宽度走，不写死像素。起始值只是第一次布局用的上限。"""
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
        """窗口和任务栏的图标：和托盘一样的小屏幕（不设的话是 Tk 默认的羽毛）。"""
        try:
            from PIL import ImageTk
            self._window_icons = [ImageTk.PhotoImage(tray_image(s), master=self.root) for s in (64, 32, 16)]
            self.root.iconphoto(True, *self._window_icons)
        except Exception:  # noqa: BLE001 - 没有 Pillow 就用默认图标
            pass

    # -- 构建界面 ----------------------------------------------------------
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

        # 保存失败 / 固件版本落后提示放在最上面：没出错时不占位置
        self.save_error_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(left, textvariable=self.save_error_var, style="Err.TLabel")),
                            self.save_error_var, row=0, column=0, sticky="ew", pady=(0, S(4)))
        self.fw_warn_var = tk.StringVar()
        self.fw_warn_lbl = self._wrap(ttk.Label(left, textvariable=self.fw_warn_var, style="Err.TLabel"))
        self._grid_when_set(self.fw_warn_lbl, self.fw_warn_var, row=1, column=0, sticky="ew", pady=(0, S(4)))

        self._build_conn_card(left)

        # ---- 页面：大块列表，点开就是该功能的设置 ----
        head = ttk.Frame(left)
        head.grid(row=3, column=0, sticky="ew", pady=(S(10), S(4)))
        ttk.Label(head, text="页面", font=self.font_bold).pack(side="left")
        self.push_now_btn = ttk.Button(head, text="立即推送", command=self.push_page)
        self.push_now_btn.pack(side="right")
        self.push_page_btn = ttk.Button(head, text="推送", style="Accent.TButton",
                                        command=lambda: self.push_page(refresh=False))
        self.push_page_btn.pack(side="right", padx=(0, S(6)))
        self.page_var = tk.StringVar(value=self.page)
        self.page_radios: list = []                           # 页面选择在 page_tiles 里
        self.page_status_var = tk.StringVar()                  # 只写推送 / 刷新的进度和错误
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

        # ---- 右列主展示区：屏幕预览 / 画布工坊 / 数据明细 ----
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
        """块展开内容的容器：往里 grid 控件。"""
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
                                                    tooltip="配网 / 升级固件")
        self.conn_more_btn.widget.grid(row=0, column=3, sticky="e", padx=(S(4), 0))
        self.conn_menu = tk.Menu(self.root, tearoff=0)
        self.conn_menu.add_command(label="配网…", command=self.open_wifi_dialog)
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
        self.conn_hint.grid_remove()                     # 有提示才占一行（_update_conn_hint）
        # 一行灰字：上次推送 · 固件 · Wi-Fi · 屏幕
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

    def _build_quota_list(self, parent) -> None:
        """额度厂商：勾选 + 拖动排序，扫描 / 恢复默认。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        lf = ttk.Frame(parent)
        lf.grid(row=0, column=0, sticky="ew")
        lf.columnconfigure(0, weight=1)
        canvas = tk.Canvas(lf, bg=self.colors["bg"], bd=0, highlightthickness=0, width=S(100), height=S(130))
        sb = ttk.Scrollbar(lf, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        canvas.grid(row=0, column=0, sticky="ew")
        sb.grid(row=0, column=1, sticky="ns")
        self.quota_canvas = canvas
        self.quota_list_frame = ttk.Frame(canvas)
        self.quota_list_frame.columnconfigure(1, weight=1)
        win_id = canvas.create_window((0, 0), window=self.quota_list_frame, anchor="nw")
        self.quota_list_frame.bind("<Configure>", lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")))
        canvas.bind("<Configure>", lambda e, c=canvas, wid=win_id: c.itemconfigure(wid, width=e.width))
        canvas.bind("<MouseWheel>", lambda e, c=canvas: (c.yview_scroll(int(-1 * (e.delta / 120)), "units"), "break")[1])
        self.quota_vars: dict[str, tk.BooleanVar] = {}
        self.quota_checks: dict[str, ttk.Checkbutton] = {}
        bar = ttk.Frame(parent)
        bar.grid(row=1, column=0, sticky="w", pady=(S(6), 0))
        self.quota_scan_btn = ttk.Button(bar, text="扫描厂商", command=self.refresh_quota_catalog)
        self.quota_scan_btn.pack(side="left", padx=(0, S(6)))
        self.quota_reset_btn = ttk.Button(bar, text="恢复默认", command=self.quota_reset_default)
        self.quota_reset_btn.pack(side="left")
        self.quota_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(parent, textvariable=self.quota_status_var, style="Muted.TLabel")),
                            self.quota_status_var, row=2, column=0, sticky="ew", pady=(S(4), 0))
        self._refresh_quota_list()

    def _build_todo_list(self, td) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        lf = ttk.Frame(td)
        lf.grid(row=0, column=0, sticky="ew")
        lf.columnconfigure(0, weight=1)
        canvas = tk.Canvas(lf, bg=self.colors["field"], bd=0, highlightthickness=1, width=S(100), height=S(170),
                           highlightbackground=self.colors["border"], highlightcolor=self.colors["border"])
        sb = ttk.Scrollbar(lf, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        canvas.grid(row=0, column=0, sticky="ew")
        sb.grid(row=0, column=1, sticky="ns")
        self.todo_canvas = canvas
        self.todo_list_frame = tk.Frame(canvas, bg=self.colors["field"], bd=0)
        self.todo_list_frame.columnconfigure(0, weight=1)
        win_id = canvas.create_window((0, 0), window=self.todo_list_frame, anchor="nw")
        self.todo_list_frame.bind("<Configure>", lambda _e, c=canvas: c.configure(scrollregion=c.bbox("all")))
        canvas.bind("<Configure>",
                    lambda e, c=canvas, wid=win_id: (c.itemconfigure(wid, width=e.width), self._update_todo_wrap(e.width)))
        canvas.bind("<MouseWheel>", self._on_todo_wheel)
        canvas.bind("<Delete>", lambda _e: self.todo_delete())
        self.todo_list_frame.bind("<MouseWheel>", self._on_todo_wheel)
        self.todo_list_frame.bind("<Delete>", lambda _e: self.todo_delete())
        self.todo_empty = tk.Label(canvas, text="还没有待办", justify="center",
                                   bg=self.colors["field"], fg=self.colors["muted"], font=self.font_text)
        self._todo_selected: int | None = None
        self.todo_row_frames: list = []
        self.todo_done_vars: list = []
        self.todo_done_checks: list = []
        self.todo_star_btns: list = []
        self.todo_text_labels: list = []
        self.todo_del_btns: list = []
        self.todo_done_var = tk.BooleanVar(value=False)
        self.todo_imp_var = tk.BooleanVar(value=False)
        self.todo_tree = _TodoTreeCompat(self)
        side = ttk.Frame(td)
        side.grid(row=1, column=0, sticky="w", pady=(S(6), 0))
        for text, cmd in (("上移", lambda: self.todo_move(-1)), ("下移", lambda: self.todo_move(1)),
                          ("删除", self.todo_delete)):
            ttk.Button(side, text=text, width=4, command=cmd).pack(side="left", padx=(0, S(4)))
        self.todo_update_btn = ttk.Button(side, text="保存", width=4, command=self.todo_update)
        self.todo_update_btn.pack(side="left")
        edit = ttk.Frame(td)
        edit.grid(row=2, column=0, sticky="ew", pady=(S(6), 0))
        self.todo_text_var = tk.StringVar()
        self.todo_entry = ttk.Entry(edit, textvariable=self.todo_text_var)
        self.todo_entry.pack(side="left", fill="x", expand=True)
        self.todo_entry.bind("<Return>", lambda _e: self.todo_commit())
        self.todo_entry.bind("<Escape>", lambda _e: self.todo_cancel_edit())
        self.todo_add_btn = ttk.Button(edit, text="添加", width=5, command=self.todo_add)
        self.todo_add_btn.pack(side="left", padx=(S(6), 0))
        self.todo_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(td, textvariable=self.todo_status_var, style="Status.TLabel")),
                            self.todo_status_var, row=3, column=0, sticky="ew", pady=(S(4), 0))
        self._refresh_todo_tree()

    def _build_log_panel(self, lg) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        lg.columnconfigure(0, weight=1)
        self.log_text = tk.Text(lg, height=12, width=10, wrap="none", state="disabled", font=self.font_mono,
                                padx=S(6), pady=S(4), **self._text_widget_colors())
        sb = ttk.Scrollbar(lg, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        self.log_text.grid(row=0, column=0, sticky="ew")
        sb.grid(row=0, column=1, sticky="ns")
        self.log_text.tag_configure("warn", foreground=self.colors["warn"])
        self.log_text.tag_configure("err", foreground=self.colors["err"])
        bar = ttk.Frame(lg)
        bar.grid(row=1, column=0, columnspan=2, sticky="e", pady=(S(4), 0))
        ttk.Button(bar, text="复制", width=4, command=self.log_copy).pack(side="left", padx=(0, S(4)))
        ttk.Button(bar, text="清空", width=4, command=self.log_clear).pack(side="left")
        self._build_log_menu()

    def _build_auto_settings(self, box) -> None:
        """自动页：离线多久后切天气。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        cur = self.wx or {}
        row = ttk.Frame(box)
        row.grid(row=0, column=0, sticky="w")
        self.wx_on_var = tk.BooleanVar(value=bool(cur.get("on")))
        ttk.Checkbutton(row, text="离线", variable=self.wx_on_var, command=self.on_wx_toggle).pack(side="left")
        lo, hi = weather.AFTER_MIN_RANGE
        self.wx_after_var = tk.StringVar(value=str(cur.get("after_min", weather.AFTER_MIN_DEFAULT)))
        self.wx_after_spin = ttk.Spinbox(row, from_=lo, to=hi, width=4, textvariable=self.wx_after_var,
                                         command=self.on_wx_after)
        self.wx_after_spin.pack(side="left", padx=S(4))
        self.wx_after_spin.bind("<FocusOut>", lambda _e: self.on_wx_after(revert=True))
        self.wx_after_spin.bind("<Return>", lambda _e: self.on_wx_after())
        ttk.Label(row, text="分钟后切到天气").pack(side="left")
        self.wx_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(box, textvariable=self.wx_status_var, style="Muted.TLabel")),
                            self.wx_status_var, row=1, column=0, sticky="ew", pady=(S(3), 0))

    def _build_dash_settings(self, box) -> None:
        """仪表盘页：主显示、活动日历、模型面板（占比 / 速率 + 统计窗口）、额度厂商。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        sets = ttk.Frame(box)
        sets.grid(row=0, column=0, sticky="ew")
        ttk.Label(sets, text="主显示").grid(row=0, column=0, sticky="w")
        self.primary_var = tk.StringVar(value=self.opts["primary"])
        prim = ttk.Frame(sets)
        prim.grid(row=0, column=1, sticky="w", padx=S(8))
        for key in dashboard_v2.PRIMARIES:
            ttk.Radiobutton(prim, text=PRIMARY_CN.get(key, key), value=key, variable=self.primary_var,
                            command=self.on_primary).pack(side="left", padx=(0, S(10)))
        self.calendar_var = tk.BooleanVar(value=bool(self.opts["calendar"]))
        ttk.Checkbutton(sets, text="活动显示为日历", variable=self.calendar_var,
                        command=self.on_calendar).grid(row=1, column=0, columnspan=2, sticky="w", pady=(S(5), 0))
        ttk.Label(sets, text="模型面板").grid(row=2, column=0, sticky="w", pady=(S(5), 0))
        mrow = ttk.Frame(sets)
        mrow.grid(row=2, column=1, sticky="w", padx=S(8), pady=(S(5), 0))
        self.models_view_var = tk.StringVar(value=MODELS_VIEW_CN.get(self.opts.get("models_view", "share"), "占比"))
        self.models_view_box = ttk.Combobox(mrow, textvariable=self.models_view_var, state="readonly", width=8,
                                            values=list(MODELS_VIEW_CN.values()))
        self.models_view_box.pack(side="left")
        self.models_view_box.bind("<<ComboboxSelected>>", lambda _e: self.on_models_view())
        self.speed_window_var = tk.StringVar(value=SPEED_WINDOW_CN.get(self.opts.get("speed_window", "today"), "今日"))
        self.speed_window_box = ttk.Combobox(mrow, textvariable=self.speed_window_var, state="readonly", width=8,
                                             values=list(SPEED_WINDOW_CN.values()))
        self.speed_window_box.pack(side="left", padx=(S(6), 0))
        self.speed_window_box.bind("<<ComboboxSelected>>", lambda _e: self.on_models_view())
        self._sync_speed_window_state()
        ttk.Label(box, text="额度厂商").grid(row=1, column=0, sticky="w", pady=(S(10), S(4)))
        quota = ttk.Frame(box)
        quota.grid(row=2, column=0, sticky="ew")
        quota.columnconfigure(0, weight=1)
        self._build_quota_list(quota)

    def _build_general_settings(self, sets) -> None:
        """通用：屏幕刷新间隔、鼠标电量、开机自启。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        ttk.Label(sets, text="屏幕刷新").grid(row=0, column=0, sticky="w")
        self.refresh_var = tk.StringVar(value=refresh_label(self.opts["refresh_min"]))
        self.refresh_box = ttk.Combobox(sets, textvariable=self.refresh_var, state="readonly", width=14,
                                        values=[refresh_label(m) for m in dashboard_v2.REFRESH_MINUTES])
        self.refresh_box.grid(row=0, column=1, sticky="w", padx=S(8))
        self.refresh_box.bind("<<ComboboxSelected>>", lambda _e: self.on_refresh())
        self.mouse_var = tk.BooleanVar(value=bool(self.opts["mouse"]))
        ttk.Checkbutton(sets, text="读取鼠标电量", variable=self.mouse_var,
                        command=self.on_mouse).grid(row=1, column=0, columnspan=2, sticky="w", pady=(S(5), 0))
        if self.autostart is not None:
            self.autostart_var = tk.BooleanVar(value=self.autostart.enabled())
            ttk.Checkbutton(sets, text="开机自启", variable=self.autostart_var,
                            command=self.on_autostart).grid(row=2, column=0, columnspan=2, sticky="w", pady=(S(5), 0))
        wifi_row = ttk.Frame(sets)
        wifi_row.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(S(8), 0))
        ttk.Label(wifi_row, text="板子 Wi-Fi").pack(side="left")
        self.settings_wifi_btn = ttk.Button(wifi_row, text="配置 Wi-Fi…", command=self.open_wifi_dialog,
                                            state="disabled")
        self.settings_wifi_btn.pack(side="right")
        self.settings_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(sets, textvariable=self.settings_status_var, style="Err.TLabel")),
                            self.settings_status_var, row=4, column=0, columnspan=2, sticky="ew", pady=(S(2), 0))

    def _build_weather_settings(self, wx) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        self.wx_city_var = tk.StringVar(value=WX_PLACEHOLDER)
        self.wx_city_entry = ttk.Entry(wx, textvariable=self.wx_city_var, style="Placeholder.TEntry")
        self.wx_city_entry.grid(row=0, column=0, sticky="ew", padx=(0, S(6)))
        self.wx_city_entry.bind("<FocusIn>", lambda _e: self._city_focus(True))
        self.wx_city_entry.bind("<FocusOut>", lambda _e: self._city_focus(False))
        self.wx_city_entry.bind("<Return>", lambda _e: self.search_city())
        self.wx_search_btn = ttk.Button(wx, text="搜索", width=5, command=self.search_city)
        self.wx_search_btn.grid(row=0, column=1)
        self.wx_pick_var = tk.StringVar()
        self.wx_pick_box = ttk.Combobox(wx, textvariable=self.wx_pick_var, state="readonly", width=10)
        self.wx_pick_box.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(S(5), 0))
        self.wx_pick_box.bind("<<ComboboxSelected>>", lambda _e: self.on_wx_pick())
        self.wx_pick_box.bind("<Return>", lambda _e: self.on_wx_pick())
        self.wx_place_var = tk.StringVar()                    # 城市写在块的副标题里，这里只留变量
        self._grid_when_set(self._wrap(ttk.Label(wx, textvariable=self.wx_status_var, style="Muted.TLabel")),
                            self.wx_status_var, row=2, column=0, columnspan=2, sticky="ew", pady=(S(3), 0))

    # -- 左侧栏：页面块 / 副标题 / 折叠 -------------------------------------------
    def _sync_page_highlight(self, repaint: bool = False) -> None:
        """页面块 / 竖条图标的选中高亮跟着 page_var；repaint = 强制重画（主题刚套用完）。"""
        key = self.page_var.get()
        if repaint:
            self.page_tiles.select(None)
        self.page_tiles.select(key)
        self.sidebar_shell.rail_select(key)

    def _on_page_tile(self, key: str) -> None:
        """点了页面块：选中这一页（只切预览，不发给板子）。"""
        if key != self.page_var.get():
            self.page_var.set(key)
        self.on_page()

    def _on_rail_click(self, key: str) -> None:
        """收起状态下点竖条上的页面图标：展开侧栏、选中这一页、展开它的设置。"""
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
        """各页面块的副标题：随底层状态变（离线切天气 / 主显示 · 模型面板 / 城市 / 未完成待办 / 画布布局名）。"""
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

    def _build_preview_tab(self) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        pv = ttk.Frame(self.data_tabs, padding=(S(4), S(4), S(4), S(4)))
        self.data_tabs.add(pv, text="屏幕预览")
        self.preview_tab = pv
        pv.columnconfigure(0, weight=1)
        pv.rowconfigure(0, weight=1)
        pad = S(4)
        self._bezel_pad = pad
        self.preview_stage = tk.Frame(
            pv, bg=self.colors["bg"], bd=0, highlightthickness=0,
            width=400 * self.preview_scale + pad * 2,
            height=300 * self.preview_scale + pad * 2)
        self.preview_stage.grid(row=0, column=0, sticky="nsew")
        self.preview_stage.pack_propagate(False)
        self.preview_stage.grid_propagate(False)
        self.preview_stage.bind("<Configure>", self._on_preview_stage_configure)
        bezel = tk.Frame(self.preview_stage, bg=BEZEL, padx=pad, pady=pad)     # 深色边框衬出米色的墨水屏
        bezel.place(relx=0.5, rely=0.5, anchor="center")
        self.preview_bezel = bezel
        self.preview_label = tk.Label(bezel, bd=0, highlightthickness=0, compound="center", justify="center",
                                      fg=PAPER_TEXT, bg=PAPER, font=self.font_text, anchor="center")
        self.preview_label.pack()
        row = ttk.Frame(pv)
        row.grid(row=1, column=0, sticky="ew", pady=(S(4), 0))
        self.refresh_data_btn = ttk.Button(row, text="立即刷新数据", command=self.refresh_data)
        self.refresh_data_btn.pack(side="right")
        self.preview_note_var = tk.StringVar()
        ttk.Label(row, textvariable=self.preview_note_var, style="Muted.TLabel", anchor="w").pack(
            side="left", fill="x", expand=True, padx=(0, S(6)))

    def _build_studio_tab(self) -> None:
        self.studio_tab = studio_tab.StudioTab(
            self.data_tabs,
            studio_cfg=self.studio_cfg,
            app_cfg=self.cfg,
            last_msgs=self.msgs,
            colors=self.colors,
            ui_scale=self.ui_scale,
            on_change=self._on_studio_change,
            on_apply=self._on_studio_apply,
            on_push=self._on_studio_push,
            on_popout=self.open_studio_popout,
            sidebar_collapsed=self._sidebar_collapsed,
            file_dialog=self._file_dialog,
            sidebar_parent=self.sidebar_shell.body,   # 侧栏放在左侧栏外壳里：画布工坊激活时替换页面栏
        )
        self.data_tabs.add(self.studio_tab.frame, text="画布工坊")
        self.studio_tab.on_sidebar_width = self._on_studio_sidebar_width
        self.studio_tab.set_push_enabled(False)

    def toggle_left_sidebar(self, collapsed: bool | None = None, *, _auto: bool = False) -> bool:
        """手动收起 / 展开最左侧栏（收起后只留一条图标竖条）。默认常驻不自动折叠，避免切 Tab 跳变。"""
        want = (not self._sidebar_collapsed) if collapsed is None else bool(collapsed)
        if not _auto:
            self._auto_collapsed_studio = False
            self._sidebar_before_studio = None
        self._sidebar_collapsed = want
        self._apply_left_bar()
        return want

    def _apply_left_bar(self) -> None:
        """摆放最左栏：画布工坊标签激活时，顶栏标题换成「画布工坊」、内容换成画布工坊侧栏；其他标签恢复连接 + 页面栏。"""
        studio = self.studio_tab is not None and self._is_studio_tab_active()
        shell = self.sidebar_shell
        shell.set_title("画布工坊" if studio else SIDEBAR_TITLE)
        shell.set_content(self.studio_tab.sidebar if studio else self.left_panel)
        shell.set_width(self._studio_sidebar_w() if studio else LEFT_COL_W)
        shell.set_collapsed(self._sidebar_collapsed)

    def _studio_sidebar_w(self) -> int:
        """画布工坊侧栏宽度（96 DPI，用户拖过就是拖后的值）：外壳在画布工坊时用它。"""
        try:
            return int(self.studio_tab._ui.get("left_w") or LEFT_COL_W)
        except Exception:  # noqa: BLE001
            return LEFT_COL_W

    def _on_studio_sidebar_width(self, w: int) -> None:
        if self.studio_tab is not None and self._is_studio_tab_active():
            self.sidebar_shell.set_width(int(w))

    def open_studio_popout(self):
        """打开独立的 1280×820 可调大小画布工作台窗口，与主窗口配置和推送状态实时双向同步。"""
        if self.studio_popout is not None:
            try:
                if self.studio_popout.winfo_exists():
                    self.studio_popout.deiconify()
                    self.studio_popout.lift()
                    self.studio_popout.focus_force()
                    return self.studio_popout
            except Exception:  # noqa: BLE001
                self.studio_popout = None
                self.studio_popout_tab = None

        tk = self.tk
        top = tk.Toplevel(self.root)
        top.title("墨水屏副屏 · 视觉画布独立工作台")
        top.configure(background=self.colors["bg"])
        sw = max(640, top.winfo_screenwidth() - 40)
        sh = max(480, top.winfo_screenheight() - SCREEN_MARGIN)
        w = min(self.S(STUDIO_DEFAULT_W), sw)
        h = min(self.S(STUDIO_DEFAULT_H), sh)
        top.minsize(min(self.S(1040), w), min(self.S(660), h))
        top.geometry(f"{w}x{h}")

        tab = studio_tab.StudioTab(
            top,
            studio_cfg=self.studio_cfg,
            app_cfg=self.cfg,
            last_msgs=self.msgs,
            colors=self.colors,
            ui_scale=self.ui_scale,
            on_change=self._on_popout_studio_change,
            on_apply=self._on_studio_apply,
            on_push=self._on_studio_push,
            file_dialog=self._file_dialog,
        )
        tab.pack(fill="both", expand=True)
        tab.set_push_enabled(self._controls_free() and not self._todo_busy)

        def _close_popout() -> None:
            self.flush_studio_save()
            try:
                tab.cancel_jobs()
            except Exception:  # noqa: BLE001
                pass
            self.studio_popout = None
            self.studio_popout_tab = None
            try:
                top.destroy()
            except Exception:  # noqa: BLE001
                pass

        top.protocol("WM_DELETE_WINDOW", _close_popout)
        self.studio_popout = top
        self.studio_popout_tab = tab
        return top

    def _on_popout_studio_change(self, studio_cfg: dict, render_res: dict) -> None:
        self._on_studio_change(studio_cfg, render_res, source="popout")

    def _build_summary_tab(self) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        ds = ttk.Frame(self.data_tabs, padding=(S(8), S(8), S(8), S(6)))
        self.data_tabs.add(ds, text="数据明细")
        self.summary_tab = ds
        self._detail_job = None
        self._detail_extras: dict | None = None
        self._detail_sections: list[dict] | None = None
        self._detail_dirty = True
        ds.columnconfigure(0, weight=1)
        ds.rowconfigure(0, weight=1)

        # 整页表格画在一个 Canvas 上（detail_view），不用 Treeview：sv-ttk 的 Treeview 重绘太慢。
        import tkinter.font as tkfont
        self.font_small = tkfont.Font(root=self.root, family=self.ui_family, size=UI_PT - 1)
        self.detail_view = detail_view.DetailView(
            ds, fonts={"text": self.font_text, "bold": self.font_bold, "small": self.font_small},
            palette=self._detail_palette(), S=S)
        self.detail_canvas = self.detail_view.canvas
        self.detail_canvas.bind_all("<MouseWheel>", self._on_detail_wheel, add="+")

        # 保留一份纯文本（复制/测试用），不显示在界面上。
        colors = self._text_widget_colors()
        colors.update(background=self.colors["bg"], highlightthickness=0)
        self.summary = tk.Text(ds, height=1, width=1, wrap="word", state="disabled", cursor="arrow",
                               font=self.font_text, spacing1=1, spacing3=1, **colors)
        self.summary.tag_configure("h", font=self.font_bold, spacing1=6)
        self.summary.tag_configure("muted", foreground=self.colors["muted"])

    def _on_detail_wheel(self, event) -> None:
        """只滚数据明细的表格区；鼠标在别的标签页时不动它。"""
        try:
            widget = self.detail_canvas.winfo_containing(event.x_root, event.y_root)
        except Exception:  # noqa: BLE001
            return
        if widget is self.detail_canvas:
            self.detail_view.scroll_wheel(event)

    def _detail_palette(self) -> dict:
        """数据明细的配色：全部从主题色派生（明暗主题通用）。"""
        c = self.colors
        fg, field = c["fg"], c["field"]

        def mix(a: str, b: str, t: float) -> str:
            return mix_color(self.root, a, b, t)

        return {
            "bg": c["bg"], "card": field, "fg": fg,
            "border": mix(fg, field, 0.86), "grid": mix(fg, field, 0.86), "sep": mix(fg, field, 0.68),
            "zebra": mix(fg, field, 0.972), "head_bg": mix(fg, field, 0.945), "head_fg": mix(fg, field, 0.3),
            "weak": mix(fg, field, 0.62), "note": mix(fg, field, 0.5),
            "hov_row": mix(c["sel"], field, 0.45), "hov_col": mix(c["sel"], field, 0.55),
            "hov_cell": c["sel"], "hov_head": c["sel"],
            "tip_bg": mix(fg, field, 0.1), "tip_border": mix(fg, field, 0.25),
            "tip_fg": field, "tip_sub": mix(field, fg, 0.3),
            "err": c["err"], "warn": c["warn"],
        }

    def _render_detail_tables(self, sections: list[dict]) -> None:
        view = getattr(self, "detail_view", None)
        if view is not None:
            view.update(sections)

    def _build_log_menu(self) -> None:
        tk = self.tk
        c = self.colors
        self.log_menu = tk.Menu(self.root, tearoff=0, bg=c["field"], fg=c["fg"])
        self.log_menu.add_command(label="复制", command=self.log_copy)
        self.log_menu.add_command(label="清空", command=self.log_clear)
        self.log_text.bind("<Button-3>", self._on_log_menu)
        self.log_text.bind("<Control-c>", lambda _e: (self.log_copy(), "break")[1])

    def _on_log_menu(self, event) -> None:
        self.log_text.focus_set()
        try:
            self.log_menu.tk_popup(event.x_root, event.y_root)
        finally:
            self.log_menu.grab_release()

    def log_copy(self) -> None:
        """复制选中的日志；没选就复制全部。"""
        t = self.log_text
        try:
            text = t.get("sel.first", "sel.last")
        except self.tk.TclError:
            text = t.get("1.0", "end-1c")
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)

    def log_clear(self) -> None:
        t = self.log_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.configure(state="disabled")

    # -- 窗口大小 ----------------------------------------------------------
    def _initial_geometry(self) -> None:
        """默认约 1000×680（按 DPI 缩放），不超出屏幕；内容更大时撑到内容大小。"""
        root = self.root
        visible = root.state() == "normal"
        if visible:
            root.withdraw()                    # 先别显示：update() 让换行标签按真实宽度重排，再量大小
        for _ in range(3):
            root.update()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight() - SCREEN_MARGIN
        w = min(max(self.S(DEFAULT_W), root.winfo_reqwidth()), sw)
        h = min(max(self.S(DEFAULT_H), root.winfo_reqheight()), sh)
        root.geometry(f"{w}x{h}+{max(0, (sw - w) // 2)}+{max(0, (sh - h) // 3)}")
        if visible:
            root.deiconify()

    # -- 串口 --------------------------------------------------------------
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
        """None = 自动检测（交给工作线程）。"""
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
            hint = "" if sel is None or sel in self._port_map.values() else \
                f"没有找到 {sel}"
        self.conn_hint_var.set(hint)
        if hint:
            self.conn_hint.grid()
        else:
            self.conn_hint.grid_remove()

    # -- 方式 / Wi-Fi 地址 / 搜索 ---------------------------------------------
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
        """下拉框内容：发现到的板子（name (id) ip）+ 上次用过的地址。"""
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
            except Exception as e:  # noqa: BLE001 - 搜索失败只报告，不影响窗口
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
        """启动时按保存的方式自动连接；Wi-Fi 方式还没有地址就先搜索。"""
        if self.worker is not None:
            return
        if self.transport() == "wifi" and not self.selected_addr():
            self.search_boards()
            return
        self.toggle_connection()

    # -- 配网 -----------------------------------------------------------------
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
        self.ota_btn.configure(state="normal" if self.can_ota() else "disabled")
        self._update_page_ui()
        if self.wifi_dialog is not None:
            self.wifi_dialog.set_connected(self.can_provision())

    # -- 升级固件（Wi-Fi） -----------------------------------------------------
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
        """连上 USB 后自动要的一次配对码：存进配置（只在变了时写），配对码不进日志。"""
        token = (res.get("pair") or {}).get("token") if res.get("ok") else None
        if token:
            if self.cfg.get("ota_token") != token:
                self.cfg["ota_token"] = token
                self._save_top(ota_token=token)
                log.info("已和板子配对，之后可以通过 Wi-Fi 升级固件")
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

    # -- 连接 / 断开 -------------------------------------------------------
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
            port = self.selected_port()      # "自动" = None：工作线程自己检测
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

    # -- 显示设置 ----------------------------------------------------------
    def _report_save(self, err: str) -> None:
        self.save_error_var.set(f"保存设置失败：{err}。改动只在本次运行里有效。" if err else "")

    def _save(self, **updates) -> None:
        self._report_save(host.save_config_checked(self.config_path, None, v2=updates))

    def _save_top(self, **updates) -> None:
        self._report_save(host.save_config_checked(self.config_path, updates))

    def _build_models_msg(self, now) -> dict:
        return dashboard_v2.build_models(
            self._last_snap, now, primary=self.opts["primary"],
            models_view=self.opts.get("models_view", "share"),
            speed_window=self.opts.get("speed_window", "today"), cfg=self.cfg)

    def _rebuild_dash_preview_for_opts(self, *, primary: bool = False, calendar: bool = False, refresh: bool = False,
                                       models: bool = False) -> None:
        """修改主显示 / 日历 / 刷新间隔 / 模型面板后立即按最新 self.opts 重建对应消息并刷新屏幕预览。"""
        if models and self._last_snap is None and self.opts.get("models_view") == "speed":
            self.msgs["models"] = self._build_models_msg(datetime.now().astimezone())   # 速率不依赖 Token Monitor 快照
            self._render_summary()
            if self._dash_view():
                self._refresh_preview_note()
            return
        if self._last_snap is not None:
            now = datetime.now().astimezone()
            if primary or refresh:
                self.msgs["dash"] = dashboard_v2.build_dash(
                    self._last_snap, now,
                    primary=self.opts["primary"],
                    refresh_min=self.opts["refresh_min"],
                )
            if primary or models:
                self.msgs["models"] = self._build_models_msg(now)
            if calendar:
                self.msgs["heat"] = dashboard_v2.build_heat(
                    self._last_snap, now,
                    weeks=self.opts["heat_weeks"],
                    calendar=self.opts["calendar"],
                )
            self._render_summary()
            if self._dash_view():
                if not self._dash_note:
                    self._dash_note = f"{_hhmm_ts()} 仪表盘预览"
                self._refresh_preview_note()
        elif self.msgs:
            self.refresh_data()

    def _remember_v2(self, **kw) -> None:
        """把设置写进内存里的 cfg["v2"]（画布数据上下文的 dash_opts 从这里读），磁盘由 _save 负责。"""
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2.update(kw)

    def on_primary(self) -> None:
        primary = self.primary_var.get()
        self.opts["primary"] = primary
        self._remember_v2(primary=primary)
        if self.worker is not None:
            self.worker.request_options(primary=primary)
        self._save(primary=primary)
        self._rebuild_dash_preview_for_opts(primary=True)
        self._sync_studio_data()   # 画布上的主/副周期数字、标签和费用立即跟着切换
        self._update_tile_subtitles()

    def on_refresh(self) -> None:
        minutes = refresh_minutes(self.refresh_var.get())
        if minutes is None or minutes == self.opts["refresh_min"]:
            return
        self.opts["refresh_min"] = minutes
        self._remember_v2(refresh_min=minutes)
        if self.worker is not None:
            self.worker.request_options(refresh_min=minutes)
        self._save(refresh_min=minutes)
        self._rebuild_dash_preview_for_opts(refresh=True)
        self._update_tile_subtitles()

    def on_autostart(self) -> None:
        on = bool(self.autostart_var.get())
        try:
            self.autostart.set(on)
        except OSError as e:
            log.error("设置开机自启失败: %s", e)
            self.settings_status_var.set(f"设置开机自启失败：{e}")
            self.autostart_var.set(not on)
            return
        self.settings_status_var.set("")
        log.info("已%s开机自启", "打开" if on else "关闭")

    def on_calendar(self) -> None:
        calendar = bool(self.calendar_var.get())
        self.opts["calendar"] = calendar
        self._remember_v2(calendar=calendar)
        if self.worker is not None:
            self.worker.request_options(calendar=calendar)
        self._save(calendar=calendar)
        self._rebuild_dash_preview_for_opts(calendar=True)
        self._sync_studio_data()
        self._update_tile_subtitles()

    def _sync_speed_window_state(self) -> None:
        on = self.opts.get("models_view") == "speed"
        self.speed_window_box.configure(state="readonly" if on else "disabled")

    def on_models_view(self, view: str | None = None, window: str | None = None) -> None:
        """模型面板：占比 / 生成速率，速率统计窗口。实时下发给推送线程并保存。
        不带参数 = 读设置页的下拉框；带参数（画布工坊侧栏）= 先写进下拉框再处理。"""
        if view in MODELS_VIEW_CN:
            self.models_view_var.set(MODELS_VIEW_CN[view])
        if window in SPEED_WINDOW_CN:
            self.speed_window_var.set(SPEED_WINDOW_CN[window])
        rev_v = {v: k for k, v in MODELS_VIEW_CN.items()}
        rev_w = {v: k for k, v in SPEED_WINDOW_CN.items()}
        mv = rev_v.get(self.models_view_var.get(), "share")
        sw = rev_w.get(self.speed_window_var.get(), "today")
        if mv == self.opts.get("models_view") and sw == self.opts.get("speed_window"):
            self._sync_speed_window_state()
            return
        self.opts["models_view"] = mv
        self.opts["speed_window"] = sw
        self._remember_v2(models_view=mv, speed_window=sw)
        self._sync_speed_window_state()
        if self.worker is not None:
            self.worker.request_options(models_view=mv, speed_window=sw)
        self._save(models_view=mv, speed_window=sw)
        self._rebuild_dash_preview_for_opts(models=True)
        self._sync_studio_data()    # 画布里「跟随仪表盘设置」的模型组件立刻换成占比 / 速率
        self._update_tile_subtitles()

    def on_mouse(self) -> None:
        self.opts["mouse"] = bool(self.mouse_var.get())
        self._save(mouse=self.opts["mouse"])
        if self.worker is not None:
            log.info("鼠标读取设置已保存，下次连接生效")

    # -- 额度展示栏配置 ----------------------------------------------------
    def _initial_quota_known(self) -> list[str]:
        """初始列表：用户自定义顺序在前，默认 4 家补在后面（去重保序）。"""
        order: list[str] = []
        for k in (self.quota_providers or []):
            if k not in order:
                order.append(k)
        for k in tm_source.PROVIDERS:
            if k not in order:
                order.append(k)
        return order

    def quota_enabled_keys(self) -> list[str]:
        """当前勾选显示的厂商 key 列表。"""
        if self.quota_providers is None:
            return [k for k in self._quota_known if k in tm_source.PROVIDERS]
        enabled = set(self.quota_providers)
        return [k for k in self._quota_known if k in enabled]

    def _refresh_quota_list(self) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        parent = self.quota_list_frame
        for child in parent.winfo_children():
            child.destroy()
        self.quota_vars = {}
        self.quota_checks = {}
        self.quota_row_frames: dict[str, tk.Frame] = {}
        self._quota_drag_key: str | None = None
        self._quota_drag_changed = False
        enabled = set(self.quota_enabled_keys())
        c = self.colors
        for row_idx, key in enumerate(self._quota_known):
            row = tk.Frame(parent, bg=c["bg"], bd=0, highlightthickness=0)
            row.grid(row=row_idx, column=0, columnspan=2, sticky="ew", pady=S(1))
            row.columnconfigure(2, weight=1)
            self.quota_row_frames[key] = row

            grip = tk.Label(row, text="⠿", bg=c["bg"], fg=c["muted"], font=self.font_text,
                            padx=S(3), cursor="fleur")
            grip.grid(row=0, column=0, sticky="w")

            var = tk.BooleanVar(value=key in enabled)
            self.quota_vars[key] = var
            cb = ttk.Checkbutton(
                row, text=tm_source.provider_display_name(key),
                variable=var, command=self.on_quota_toggle)
            cb.grid(row=0, column=1, sticky="w", pady=S(1))
            self.quota_checks[key] = cb

            info = self._quota_info.get(key, "")
            drag_ws = [row, grip]
            if info:
                lbl = tk.Label(row, text=info, bg=c["bg"], fg=c["muted"], font=self.font_text,
                               anchor="w", cursor="fleur")
                lbl.grid(row=0, column=2, sticky="ew", padx=(S(6), S(2)), pady=S(1))
                drag_ws.append(lbl)

            for drag_w in drag_ws:
                drag_w.bind("<ButtonPress-1>", lambda e, k=key: self._on_quota_drag_start(k, e))
                drag_w.bind("<B1-Motion>", self._on_quota_drag_motion)
                drag_w.bind("<ButtonRelease-1>", self._on_quota_drag_end)

    def _set_quota_row_bg(self, key: str, bg: str) -> None:
        row = self.quota_row_frames.get(key)
        if row is None:
            return
        row.configure(bg=bg)
        for ch in row.winfo_children():
            if isinstance(ch, self.tk.Label):
                ch.configure(bg=bg)

    def _regrid_quota_rows(self) -> None:
        for idx, k in enumerate(self._quota_known):
            row = self.quota_row_frames.get(k)
            if row is not None:
                row.grid_configure(row=idx)

    def _on_quota_drag_start(self, key: str, _event=None) -> None:
        self._quota_drag_key = key
        self._quota_drag_changed = False
        self._set_quota_row_bg(key, self.colors["sel"])

    def _on_quota_drag_motion(self, event) -> None:
        key = self._quota_drag_key
        if not key or key not in self._quota_known:
            return
        cur = self._quota_known.index(key)
        # 根据鼠标纵坐标找到目标行索引，实时交换位置（拖出上下边界时吸附到首/尾）
        target = cur
        bounds: list[tuple[int, int, int]] = []
        for idx, k in enumerate(self._quota_known):
            row = self.quota_row_frames.get(k)
            if row is None:
                continue
            y0 = row.winfo_rooty()
            y1 = y0 + max(1, row.winfo_height())
            bounds.append((idx, y0, y1))
            if y0 <= event.y_root <= y1:
                target = idx
                break
        else:
            if bounds:
                if event.y_root < bounds[0][1]:
                    target = bounds[0][0]
                elif event.y_root > bounds[-1][2]:
                    target = bounds[-1][0]
        if target != cur:
            self._quota_known.insert(target, self._quota_known.pop(cur))
            self._quota_drag_changed = True
            self._regrid_quota_rows()

    def _on_quota_drag_end(self, _event=None) -> None:
        key = self._quota_drag_key
        changed = self._quota_drag_changed
        self._quota_drag_key = None
        self._quota_drag_changed = False
        if key:
            self._set_quota_row_bg(key, self.colors["bg"])
        if changed:
            enabled = set(self.quota_enabled_keys())
            new_list = [k for k in self._quota_known if k in enabled]
            self._apply_quota_providers(new_list)
            self._refresh_quota_list()

    def _sync_quota_vars(self) -> None:
        if list(self.quota_vars) != self._quota_known:
            self._refresh_quota_list()
            return
        enabled = set(self.quota_enabled_keys())
        for key, var in self.quota_vars.items():
            want = key in enabled
            if bool(var.get()) != want:
                var.set(want)

    def _apply_quota_providers(self, providers: list[str] | None) -> None:
        self.quota_providers = list(providers) if providers is not None else None
        self.opts["quota_providers"] = self.quota_providers
        self._save(quota_providers=self.quota_providers)
        if self.worker is not None:
            self.worker.request_options(quota_providers=self.quota_providers)
        self._sync_quota_vars()
        # 如果已有本地快照，立刻重算 quota 消息并刷新预览与数据明细
        if self._last_snap is not None:
            self.msgs["quota"] = dashboard_v2.build_quota(
                self._last_snap, datetime.now().astimezone(), self.quota_providers)
            self._render_summary()
        elif "quota" in self.msgs:
            # 只有推送过的 quota 消息（没有完整 snap）：本地重新拉取同步预览
            self.refresh_data()

    def on_quota_toggle(self) -> None:
        new_list = [k for k in self._quota_known if self.quota_vars.get(k) and self.quota_vars[k].get()]
        self._apply_quota_providers(new_list)

    def quota_move(self, key: str, delta: int) -> None:
        if key not in self._quota_known:
            return
        i = self._quota_known.index(key)
        j = i + delta
        if not 0 <= j < len(self._quota_known):
            return
        self._quota_known[i], self._quota_known[j] = self._quota_known[j], self._quota_known[i]
        enabled = set(self.quota_enabled_keys())
        new_list = [k for k in self._quota_known if k in enabled]
        self._apply_quota_providers(new_list)
        self._refresh_quota_list()

    def quota_reset_default(self) -> None:
        extras = [k for k in self._quota_known if k not in tm_source.PROVIDERS]
        self._quota_known = [*tm_source.PROVIDERS.keys(), *extras]
        self._apply_quota_providers(None)
        self._refresh_quota_list()
        self.quota_status_var.set("已恢复默认")

    def _merge_quota_snapshot(self, snap: tm_source.TmSnapshot | None) -> None:
        if snap is None:
            return
        self._last_snap = snap
        pool = getattr(snap, "all_quota", ()) or snap.quota
        seen = set(self._quota_known)
        for p in pool:
            self._quota_info[p.key] = quota_provider_brief(p)
            if p.key not in seen:
                seen.add(p.key)
                self._quota_known.append(p.key)
        self._refresh_quota_list()

    def refresh_quota_catalog(self) -> None:
        """后台读一次 Token Monitor 文件，发现所有可用厂商并更新「额度」标签页列表。"""
        self.quota_scan_btn.configure(state="disabled")
        tm_file = self.opts.get("tm_file")

        def run():
            try:
                snap = tm_source.TmSource(tm_file, keep_last=True).snapshot()
                self.events.put(("quota_catalog", snap, ""))
            except Exception as e:  # noqa: BLE001
                self.events.put(("quota_catalog", None, f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, name="quota-catalog", daemon=True).start()

    def _on_quota_catalog(self, snap: tm_source.TmSnapshot | None, err: str) -> None:
        self.quota_scan_btn.configure(state="normal")
        if err:
            self.quota_status_var.set(f"扫描厂商失败：{err}")
            return
        if snap is None:
            self.quota_status_var.set("未读取到 Token Monitor 数据文件")
            return
        self._merge_quota_snapshot(snap)
        pool = getattr(snap, "all_quota", ()) or snap.quota
        self.quota_status_var.set(f"检测到 {len(pool)} 家厂商")

    # -- 天气页 ------------------------------------------------------------
    def _wx_current(self) -> dict:
        return self.wx or {"on": False, "place": "", "lat": None, "lon": None,
                           "after_min": weather.AFTER_MIN_DEFAULT}

    def _update_wx_ui(self) -> None:
        cur = self._wx_current()
        if cur["lat"] is not None:
            self.wx_place_var.set(f"已保存：{cur['place']}（{cur['lat']:.2f}, {cur['lon']:.2f}）")
        else:
            self.wx_place_var.set("还没选城市")
        self._update_tile_subtitles()

    def _city_focus(self, focus_in: bool) -> None:
        text = self.wx_city_var.get()
        if focus_in and text == WX_PLACEHOLDER:
            self.wx_city_var.set("")
            self.wx_city_entry.configure(style="TEntry")
        elif not focus_in and not text.strip():
            self.wx_city_var.set(WX_PLACEHOLDER)
            self.wx_city_entry.configure(style="Placeholder.TEntry")

    def _city_text(self) -> str:
        text = self.wx_city_var.get().strip()
        return "" if text == WX_PLACEHOLDER else text

    def _save_wx(self, **changes) -> None:
        """改 v2.weather 的几个字段：存 config.json、同步给工作线程（连着时发给板子）。"""
        cur = {**self._wx_current(), **changes}
        conf = weather.weather_config(cur["on"], cur["place"], cur["lat"], cur["lon"], cur["after_min"])
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2["weather"] = conf
        self.wx = weather.weather_options(self.cfg)
        self._save(weather=conf)
        if self.worker is not None:
            self.worker.request_weather(self.wx)
        self._update_wx_ui()
        self._sync_studio_data()
        if self.view_page == "weather" and ("lat" in changes or "lon" in changes):
            self._show_weather_view()                    # 换了城市：预览跟着换

    def on_wx_toggle(self) -> None:
        self._save_wx(on=bool(self.wx_on_var.get()))

    def on_wx_after(self, revert: bool = False) -> None:
        lo, hi = weather.AFTER_MIN_RANGE
        saved = self._wx_current()["after_min"]
        try:
            v = int(self.wx_after_var.get())
        except ValueError:
            v = None
        if v is None or not lo <= v <= hi:
            self.wx_status_var.set(f"分钟数要填 {lo}–{hi} 之间的整数（现在仍是 {saved}）")
            if revert:
                self.wx_after_var.set(str(saved))
            return
        self.wx_status_var.set("")
        if self.wx is not None and v == self.wx["after_min"]:
            return
        self._save_wx(after_min=v)

    def search_city(self) -> None:
        name = self._city_text()
        if not name:
            self.wx_status_var.set("先输入城市名（中文或英文）")
            return
        self._wx_search_id += 1
        sid = self._wx_search_id
        self.wx_search_btn.configure(state="disabled", text="搜索中…")

        def run():      # 不在 Tk 线程里联网
            try:
                self.events.put(("geo", sid, self._geocode_fn(name), ""))
            except Exception as e:  # noqa: BLE001 - 网络 / 解析失败只提示，不弹窗
                self.events.put(("geo", sid, None, f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True, name="geocode").start()

    def _on_geo(self, sid: int, results: list[dict] | None, error: str) -> None:
        if sid != self._wx_search_id:
            return                                    # 已有更新的搜索
        self.wx_search_btn.configure(state="normal", text="搜索")
        if results is None:
            log.warning("城市搜索失败: %s", error)
            self.wx_status_var.set("城市搜索失败（要联网；详见日志）")
            return
        self._wx_results = results
        self.wx_pick_box["values"] = [r["label"] for r in results]
        if not results:
            self.wx_pick_var.set("")
            self.wx_status_var.set("没找到这个城市，换个写法试试（比如英文名）")
            return
        self.wx_status_var.set(f"找到 {len(results)} 个：用 ↑↓ 选一个，按 Enter 确定" if len(results) > 1 else "")
        if len(results) == 1:
            self.wx_pick_box.current(0)
            self.on_wx_pick()
        else:
            self.wx_pick_box.current(0)
            self.wx_pick_box.focus_set()

    def on_wx_pick(self) -> None:
        i = self.wx_pick_box.current()
        if not 0 <= i < len(self._wx_results):
            return
        r = self._wx_results[i]
        self._save_wx(place=r["place"], lat=r["lat"], lon=r["lon"])
        self.wx_status_var.set("")
        log.info("天气城市已设为 %s", r["place"])

    def _on_wx(self, kind: str, data) -> None:
        if kind == "status":
            self.wx_status_var.set("板子：" + weather.format_wx_status(data))
        elif kind == "unsupported":
            self.wx_status_var.set("板子：" + weather.format_wx_status({"unsupported": True}))
        else:
            self.wx_status_var.set(f"板子没有接受天气设置（{cmd_error_text(str(data))}）")

    # -- 页面 / 推送 / 立即刷新 / 待办 ----------------------------------------------
    def can_send_page(self) -> bool:
        return self.worker is not None and self.link_info[1] == "v2"

    def _controls_free(self) -> bool:
        """能发页面 / 刷新命令：连着 v2、屏幕没在刷新、没在升级。"""
        return self.can_send_page() and not self.refreshing and not self.ota_running

    def _update_page_ui(self) -> None:
        free = self._controls_free()
        for b in (self.push_page_btn, self.push_now_btn):
            b.configure(state="normal" if free and not self._todo_busy else "disabled")
        if self.studio_tab is not None:
            self.studio_tab.set_push_enabled(free and not self._todo_busy)
        if self.studio_popout_tab is not None:
            self.studio_popout_tab.set_push_enabled(free and not self._todo_busy)

    def _send_ui_command(self, tag: str, msg, timeout: float, doing: str) -> bool:
        if not self._controls_free():
            self.page_status_var.set(DISCONNECTED_PAGE_TEXT if not self.can_send_page() else "屏幕刷新中，稍等…")
            return False
        self.page_status_var.set(doing)
        return self.send_command(tag, msg, timeout)

    def on_page(self) -> None:
        """点单选框：只切换屏幕预览标签的内容，什么也不发给板子（要推送点「推送」/「立即推送」）。"""
        page = self.page_var.get()
        if page not in todo_page.PAGE_KEYS:
            return
        self.view_page = page
        self.data_tabs.select(self.preview_tab)
        self._show_view()

    def push_page(self, refresh: bool = True) -> None:
        """「推送」(refresh=False)：把选中的页面发给板子，全部数据块下一轮重发，屏幕按刷新间隔自己更新。
        「立即推送」(refresh=True)：同样发送，再加 refresh_now 让屏幕马上整屏刷新（不受最短间隔限制）。
        待办页要是改过 / 还没推过，先带上待办图（一条命令，最多刷新一次）。"""
        page = self.page_var.get()
        if page not in todo_page.PAGE_KEYS:
            return
        if not self._controls_free():
            self.page_status_var.set(DISCONNECTED_PAGE_TEXT if not self.can_send_page() else "屏幕刷新中，稍等…")
            return
        tail = [todo_page.page_msg(page, self.fw_version)] + ([todo_page.refresh_now_msg()] if refresh else [])
        self._push_refresh = refresh
        self.worker.request_reset()                    # 顺便把全部数据块重发一遍（原来的「重新推送数据」）
        if page == "studio":
            self._push_studio_frames(render_res=None, refresh=refresh)
            return
        if page in ("auto", "dash") and self._image_mode():
            self._push_dash_frames(page, refresh)
            return
        if page in ("auto", "dash") and not self._old_fw_hint_logged:
            self._old_fw_hint_logged = True
            log.info("板子固件 %s 由固件自己画仪表盘；升级固件（>= %s）后仪表盘改由电脑渲染，以后改显示不用再刷固件",
                     self.fw_version or "未知", ".".join(map(str, todo_page.IMAGE_MODE_FW)))
        if page == "todo" and self._todo_dirty:
            try:
                frames, _img = todo_page.push_frames(self.todo_items, refresh=False)
            except ValueError:
                self.page_status_var.set(page_error_text("too_big"))
                return
            except Exception as e:  # noqa: BLE001
                self.page_status_var.set(f"渲染失败：{type(e).__name__}: {e}")
                return
            self._todo_busy = True
            self._push_page = page
            self.page_status_var.set("推送待办图和页面…")
            self.send_command("todo", [*frames, *tail], 8.0)
            self._update_page_ui()
            return
        if self._send_ui_command("page", tail, 8.0, f"推送「{PAGE_CN[page]}」…"):
            self._push_page = page

    def _push_studio_frames(self, render_res: dict | None = None, refresh: bool = True) -> None:
        """渲染并推送画布工坊帧（id="todo"，页面映射到 todo 槽位以兼容 1.6+ 与 32KB 固件）。"""
        if not self._controls_free():
            msg = DISCONNECTED_PAGE_TEXT if not self.can_send_page() else "屏幕刷新中，稍等…"
            self.page_status_var.set(msg)
            if self.studio_tab is not None:
                self.studio_tab.set_status(msg)
            return
        if self.studio_tab is None:
            return
        self._push_refresh = refresh
        self.worker.request_reset()
        res = None
        try:
            # 推送前强制用最新数据上下文重新渲染，绝不把过期缓存或示例数据推上板子
            self.studio_tab.controller.set_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
            if isinstance(render_res, dict) and render_res.get("payload") and render_res.get("fresh"):
                res = render_res
            else:
                res = self.studio_tab.controller.render(refresh_data=True)
            if not res.get("fits_32k") or not res.get("payload"):
                raise ValueError("too_big")
            frames = todo_page.build_frames(res["payload"], img_id=todo_page.IMG_ID)
        except ValueError:
            err_msg = page_error_text("too_big", studio_size=res["size_bytes"] if isinstance(res, dict) else studio_tab.MAX_COMPRESSED + 1)
            self.page_status_var.set(err_msg)
            self.studio_tab.set_status(err_msg)
            return
        except Exception as e:  # noqa: BLE001
            err_msg = f"画布渲染失败：{type(e).__name__}: {e}"
            self.page_status_var.set(err_msg)
            self.studio_tab.set_status(err_msg)
            return
        self._studio_last_size = int(res["size_bytes"])
        self._studio_view_ppm = todo_page.to_ppm(res["preview"])
        self._studio_pending_preview = None
        self._studio_view_note = f"{_hhmm_ts()} 画布工坊 · {res['status_text']}"
        if self.view_page == "studio":
            self._show_studio_view()
        tail = [todo_page.page_msg("studio", self.fw_version)] + ([todo_page.refresh_now_msg()] if refresh else [])
        self._todo_busy = True
        self._push_page = "studio"
        doing = f"推送画布（{res['size_bytes'] / 1024.0:.1f} KB）…"
        self.page_status_var.set(doing)
        self.studio_tab.set_status(doing)
        self.send_command("studio", [*frames, *tail], 12.0)
        self._update_page_ui()

    def _image_mode(self) -> bool:
        """板子固件 >= 1.9.0（版本已知）：自动 / 仪表盘页由电脑渲染整图推送。"""
        return todo_page.fw_supports_image_mode(self.fw_version) or (not self.fw_version and bool(self._img_mode_probe))

    def _preview_image_mode(self) -> bool:
        """预览用：同 _image_mode，断开连接后按最近见过的固件版本算。"""
        return (todo_page.fw_supports_image_mode(self.fw_version or self._fw_seen)
                or (not (self.fw_version or self._fw_seen) and bool(self._img_mode_probe)))

    def dash_layout(self) -> str | None:
        """仪表盘整图固定用内置经典仪表盘（画布布局只在「画布」页用）。"""
        return None

    def _render_dash_image(self):
        """用最新数据和设置在电脑上渲染仪表盘整图（dash_image.Rendered）；GUI 线程里调用。"""
        return dash_image.render_image(
            self.cfg, "dash", last_msgs=self.msgs, now=datetime.now().astimezone(), live_opts=self.opts,
            wx_opts=self.wx, studio_cfg=self.studio_cfg, dash_layout=self.dash_layout())

    def _dash_layout_name(self) -> str:
        return dash_image.BUILTIN_LABEL

    def _push_dash_frames(self, page: str, refresh: bool) -> None:
        """固件 >= 1.9.0 的「自动 / 仪表盘」：渲染仪表盘整图，推图 + page + (refresh_now)。"""
        try:
            res = self._render_dash_image()
            frames = todo_page.build_frames(res.payload, img_id=todo_page.IMG_ID)
        except dash_image.RenderUnavailable as e:
            self.page_status_var.set(f"仪表盘整图渲染不出来：{e}")
            return
        except ValueError:
            self.page_status_var.set(page_error_text("too_big", studio_size=studio_tab.MAX_COMPRESSED + 1))
            return
        except Exception as e:  # noqa: BLE001
            self.page_status_var.set(f"仪表盘整图渲染失败：{type(e).__name__}: {e}")
            return
        try:
            self._dash_img_ppm = todo_page.to_ppm(res.canvas.to_preview_image())
        except Exception:  # noqa: BLE001
            log.debug("仪表盘整图预览编码失败", exc_info=True)
        self._dash_img_note = f"{_hhmm_ts()} 电脑渲染的仪表盘整图（{self._dash_layout_name()}），推给板子的就是这张"
        if self._dash_view():
            self._show_preview_image()
            self._refresh_preview_note()
        tail = [todo_page.page_msg(page, self.fw_version)] + ([todo_page.refresh_now_msg()] if refresh else [])
        self._todo_busy = True
        self._push_page = page
        self.page_status_var.set(f"推送仪表盘整图（{len(res.payload) / 1024.0:.1f} KB）…")
        self.send_command("dashimg", [*frames, *tail], 12.0)
        self._update_page_ui()

    def _on_dash_auto(self, result: dict) -> None:
        """worker 后台重渲染推送了仪表盘整图：预览换成刚推的那张。"""
        if not result.get("ok"):
            log.warning("仪表盘整图后台推送失败：%s", result.get("err") or "未知")
            return
        ppm = result.get("ppm")
        if isinstance(ppm, (bytes, bytearray)) and ppm:
            self._dash_img_ppm = bytes(ppm)
        self._dash_img_note = f"{_hhmm_ts()} 已后台推送仪表盘整图（{self._dash_layout_name()}）"
        if self._dash_view() and self._preview_image_mode():
            self._show_preview_image()
            self._refresh_preview_note()

    def _page_pushed(self, page: str) -> None:
        """命令成功：这一页就是屏幕当前的页面，保存到 config。"""
        self.page = page
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2["page"] = page
        self._save(page=page)
        if self.worker is not None and hasattr(self.worker, "request_studio"):
            self.worker.request_studio(page=page, studio_cfg=self.studio_cfg)

    def _pushed_without_refresh(self, page: str | None) -> None:
        self.page_status_var.set(f"已推送「{PAGE_CN[page or self.page]}」{_hhmm_ts()}，屏幕按刷新间隔更新")
        self._update_page_ui()

    def _begin_refresh(self, src: str) -> None:
        """命令成功后：固件没有「开始刷新」事件，自己进入「刷新中」，等 refreshed 或超时。"""
        self.refreshing = True
        if self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
        self._refresh_job = self.root.after(REFRESH_TIMEOUT_MS, lambda: self._end_refresh(None))
        self._set_refresh_text(REFRESHING_TEXT)
        self._update_page_ui()

    def _end_refresh(self, when: datetime | None) -> None:
        if not self.refreshing:
            return
        self.refreshing = False
        if self._refresh_job is not None:
            self.root.after_cancel(self._refresh_job)
            self._refresh_job = None
        self._set_refresh_text(f"屏幕已刷新 {_hhmm_ts(when)}" if when else
                               "没有收到刷新完成的回复（屏幕可能已经刷新，看一眼确认）")
        self._update_page_ui()

    def _set_refresh_text(self, text: str) -> None:
        self.page_status_var.set(text)

    def _on_ui_cmd(self, tag: str, res: dict) -> None:
        pushed = None
        if tag in ("page", "todo", "studio", "dashimg"):
            pushed, self._push_page = self._push_page, None
        if tag in ("todo", "studio", "dashimg"):
            self._todo_busy = False
            if res.get("ok"):
                if tag == "todo":
                    self._todo_dirty = False
                    self._studio_dirty = True
                elif tag == "dashimg":
                    self._todo_dirty = True
                    self._studio_dirty = True
                else:
                    self._studio_dirty = False
                    self._studio_pushed_ts = _hhmm_ts()
                    self._todo_dirty = True
                if pushed:
                    self._page_pushed(pushed)
                if self._push_refresh:
                    self._begin_refresh(tag)
                else:
                    self._pushed_without_refresh(pushed)
                if tag == "studio" and self.studio_tab is not None:
                    self.studio_tab.set_status(
                        "已推送并触发强刷" if self._push_refresh else f"已推送画布 {_hhmm_ts()}"
                    )
                self._refresh_preview_note()
            else:
                err_txt = page_error_text(
                    res.get("err", ""),
                    studio_size=self._studio_last_size if tag == "studio" else None,
                )
                self.page_status_var.set(err_txt)
                if tag == "studio" and self.studio_tab is not None:
                    self.studio_tab.set_status(err_txt)
                log.warning("推送%s失败：%s", {"studio": "画布", "dashimg": "仪表盘整图"}.get(tag, "待办"), res.get("err") or "未知")
                self._update_page_ui()
            return
        if res.get("ok"):
            if tag == "page" and pushed:
                self._page_pushed(pushed)
            if self._push_refresh:
                self._begin_refresh(tag)
            else:
                self._pushed_without_refresh(pushed)
            self._refresh_preview_note()
        else:
            self.page_status_var.set(page_error_text(res.get("err", "")))
            log.info("%s 命令没有成功：%s", tag, res.get("err") or "未知")
            self._update_page_ui()

    # 待办编辑
    def _on_todo_wheel(self, event) -> None:
        if self.todo_items:
            self.todo_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _update_todo_wrap(self, canvas_w: int) -> None:
        wrap = max(self.S(110), canvas_w - self.S(96))
        for lbl in self.todo_text_labels:
            if lbl.winfo_exists():
                lbl.configure(wraplength=wrap)

    def _see_todo(self, idx: int) -> None:
        if not (0 <= idx < len(self.todo_row_frames)):
            return
        self.todo_canvas.update_idletasks()
        bbox = self.todo_canvas.bbox("all")
        if not bbox:
            return
        total_h = max(1, bbox[3] - bbox[1])
        row = self.todo_row_frames[idx]
        y0, y1 = row.winfo_y(), row.winfo_y() + row.winfo_height()
        top, bot = self.todo_canvas.yview()
        if y0 < top * total_h:
            self.todo_canvas.yview_moveto(y0 / total_h)
        elif y1 > bot * total_h:
            view_h = (bot - top) * total_h
            self.todo_canvas.yview_moveto(max(0.0, (y1 - view_h) / total_h))

    def _todo_row_bg(self, idx: int) -> str:
        return self.colors["sel"] if idx == self._todo_selected else self.colors["field"]

    def _update_todo_highlight(self) -> None:
        for i, row in enumerate(self.todo_row_frames):
            bg = self._todo_row_bg(i)
            row.configure(bg=bg)
            self.todo_star_btns[i].configure(bg=bg)
            self.todo_text_labels[i].configure(bg=bg)
            self.todo_del_btns[i].configure(bg=bg)

    def _select_todo(self, idx: int | None, focus_list: bool = False) -> None:
        if idx is not None and not (0 <= idx < len(self.todo_items)):
            idx = None
        self._todo_selected = idx
        self._update_todo_highlight()
        if focus_list:
            self.todo_canvas.focus_set()
        self._on_todo_select()

    def _refresh_todo_tree(self, select: int | None = None) -> None:
        tk, ttk, S = self.tk, self.ttk, self.S
        parent = self.todo_list_frame
        for child in parent.winfo_children():
            child.destroy()
        self.todo_row_frames = []
        self.todo_done_vars = []
        self.todo_done_checks = []
        self.todo_star_btns = []
        self.todo_text_labels = []
        self.todo_del_btns = []
        self._todo_selected = select if (select is not None and 0 <= select < len(self.todo_items)) else None
        self._render_summary_text()
        self._update_tile_subtitles()
        c = self.colors
        wrap = max(S(110), self.todo_canvas.winfo_width() - S(96))
        for i, it in enumerate(self.todo_items):
            bg = self._todo_row_bg(i)
            row = tk.Frame(parent, bg=bg, padx=S(4), pady=S(3))
            row.grid(row=i, column=0, sticky="ew")
            row.columnconfigure(2, weight=1)
            done = bool(it["done"])
            imp = bool(it["important"])
            var = tk.BooleanVar(value=done)
            cb = ttk.Checkbutton(
                row, variable=var,
                command=lambda idx=i, v=var: self.todo_toggle_done(idx, bool(v.get())))
            cb.grid(row=0, column=0, sticky="w")
            star_fg = c["muted"] if (done or not imp) else c["err"]
            star = tk.Label(row, text="★" if imp else "☆", fg=star_fg, bg=bg,
                            font=self.font_text, width=2, cursor="hand2")
            star.grid(row=0, column=1, sticky="w")
            star.bind("<Button-1>", lambda _e, idx=i: self.todo_toggle_important(idx))
            text_fg = c["muted"] if done else (c["err"] if imp else c["fg"])
            text_font = self.font_strike if done else self.font_text
            lbl = tk.Label(row, text=it["text"], fg=text_fg, bg=bg, font=text_font,
                           anchor="w", justify="left", wraplength=wrap)
            lbl.grid(row=0, column=2, sticky="ew", padx=(S(2), S(4)))
            lbl.bind("<Button-1>", lambda _e, idx=i: self._select_todo(idx, focus_list=True))
            lbl.bind("<Double-Button-1>", lambda _e, idx=i: self._on_todo_double(idx))
            del_btn = tk.Label(row, text="×", fg=c["muted"], bg=bg, font=self.font_text,
                               padx=S(4), cursor="hand2")
            del_btn.grid(row=0, column=3, sticky="e")
            del_btn.bind("<Button-1>", lambda _e, idx=i: self.todo_delete(idx))
            del_btn.bind("<Enter>", lambda _e, b=del_btn: b.configure(fg=c["err"]))
            del_btn.bind("<Leave>", lambda _e, b=del_btn: b.configure(fg=c["muted"]))
            row.bind("<Button-1>", lambda _e, idx=i: self._select_todo(idx, focus_list=True))
            row.bind("<Double-Button-1>", lambda _e, idx=i: self._on_todo_double(idx))
            for w in (row, cb, star, lbl, del_btn):
                w.bind("<MouseWheel>", self._on_todo_wheel)
            self.todo_row_frames.append(row)
            self.todo_done_vars.append(var)
            self.todo_done_checks.append(cb)
            self.todo_star_btns.append(star)
            self.todo_text_labels.append(lbl)
            self.todo_del_btns.append(del_btn)
        if self.todo_items:
            self.todo_empty.place_forget()
            if self._todo_selected is not None:
                self._see_todo(self._todo_selected)
        else:
            self.todo_empty.place(relx=0.5, rely=0.5, anchor="center")
        self._on_todo_select()

    def _selected_todo(self) -> int | None:
        i = self._todo_selected
        return i if (i is not None and 0 <= i < len(self.todo_items)) else None

    def _update_todo_mode(self) -> None:
        i = self._selected_todo()
        full = len(self.todo_items) >= todo_page.ITEMS_MAX
        self.todo_update_btn.configure(state="normal" if i is not None else "disabled")
        self.todo_add_btn.configure(state="disabled" if full else "normal")

    def _on_todo_select(self) -> None:
        i = self._selected_todo()
        if i is None or i >= len(self.todo_items):
            self.todo_done_var.set(False)
            self.todo_imp_var.set(False)
        else:
            it = self.todo_items[i]
            self.todo_text_var.set(it["text"])
            self.todo_done_var.set(it["done"])
            self.todo_imp_var.set(it["important"])
        self._update_todo_mode()

    def _on_todo_double(self, idx: int) -> None:
        if 0 <= idx < len(self.todo_items):
            self._select_todo(idx)
            self.todo_entry.focus_set()
            self.todo_entry.selection_range(0, "end")
            self.todo_entry.icursor("end")

    def todo_toggle_done(self, idx: int, value: bool | None = None) -> None:
        if not (0 <= idx < len(self.todo_items)):
            return
        new_val = (not self.todo_items[idx]["done"]) if value is None else bool(value)
        self.todo_items[idx]["done"] = new_val
        self._save_todo(self._selected_todo())

    def todo_toggle_important(self, idx: int, value: bool | None = None) -> None:
        if not (0 <= idx < len(self.todo_items)):
            return
        new_val = (not self.todo_items[idx]["important"]) if value is None else bool(value)
        self.todo_items[idx]["important"] = new_val
        self._save_todo(self._selected_todo())

    def _save_todo(self, select: int | None = None) -> None:
        conf = todo_page.todo_config(self.todo_items)
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2["todo"] = conf
        self._save(todo=conf)
        self._todo_dirty = True
        self._todo_view_ppm = None
        self._sync_studio_data()
        self._refresh_todo_tree(select)
        if self.view_page == "todo":
            self._show_todo_view()
        else:                                          # 改了待办就在「屏幕预览」里看待办页（只预览，不推送）
            self.page_var.set("todo")
            self.on_page()

    def todo_commit(self) -> None:
        """输入框里按 Enter：选中了一行 = 保存修改，否则 = 添加。"""
        if self._selected_todo() is not None:
            self.todo_update()
        else:
            self.todo_add()

    def todo_cancel_edit(self) -> None:
        self._select_todo(None)
        self.todo_text_var.set("")

    def todo_add(self) -> None:
        text = todo_page.clean_text(self.todo_text_var.get())
        if len(self.todo_items) >= todo_page.ITEMS_MAX:
            self.todo_status_var.set(f"最多 {todo_page.ITEMS_MAX} 条，先删掉一些")
            return
        if not text:
            return
        self.todo_items.append({"text": text, "done": False, "important": False})
        self._save_todo(None)                              # 不选中新行：下一次 Enter 还是添加
        self._see_todo(len(self.todo_items) - 1)
        self.todo_text_var.set("")
        self.todo_status_var.set("")
        self.todo_entry.focus_set()

    def todo_update(self) -> None:
        i = self._selected_todo()
        text = todo_page.clean_text(self.todo_text_var.get())
        if i is None or not text:
            return
        self.todo_items[i]["text"] = text
        self._save_todo(None)
        self.todo_text_var.set("")
        self.todo_entry.focus_set()

    def todo_delete(self, idx: int | None = None) -> None:
        explicit = idx is not None
        i = idx if explicit else self._selected_todo()
        if i is None or not (0 <= i < len(self.todo_items)):
            return
        cur_sel = self._selected_todo()
        del self.todo_items[i]
        if explicit:
            if cur_sel is None or cur_sel == i or not self.todo_items:
                next_sel = None
            elif cur_sel > i:
                next_sel = cur_sel - 1
            else:
                next_sel = cur_sel
        else:
            next_sel = min(i, len(self.todo_items) - 1) if self.todo_items else None
        self._save_todo(next_sel)
        if not self.todo_items or (explicit and cur_sel == i):
            self.todo_text_var.set("")

    def todo_move(self, d: int) -> None:
        i = self._selected_todo()
        if i is None or not 0 <= i + d < len(self.todo_items):
            return
        items = self.todo_items
        items[i], items[i + d] = items[i + d], items[i]
        self._save_todo(i + d)

    def on_todo_flags(self) -> None:
        i = self._selected_todo()
        if i is None:
            return
        self.todo_items[i]["done"] = bool(self.todo_done_var.get())
        self.todo_items[i]["important"] = bool(self.todo_imp_var.get())
        self._save_todo(i)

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
                    self._lock_inputs(not self._conn_error)      # 重试连接时输入框保持可改
                    self._update_conn_hint()
            elif kind == "msg":
                self.msgs[ev[1]] = ev[2]
                self.msg_times[ev[1]] = ev[3] if isinstance(ev[3], datetime) else datetime.now()
                self.push_var.set("上次推送 " + _hhmm_ts(ev[3]))
                changed = True
            elif kind == "link":
                self.link_info = (ev[1], ev[2])
                self._schedule_preview()          # 在线 / 离线图标跟着变
                if ev[1] is None:
                    self.wifi_status, self.wifi_note = None, ""
                elif self.link_info == ("tcp", "v2") and not self.cfg.get("ota_token") and not self._pair_hint_shown:
                    self._pair_hint_shown = True
                    log.info("还没和板子配对：用 USB 线连一次上位机后，就能通过 Wi-Fi 升级固件")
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
                    self._schedule_preview()      # 整图模式和旧固件的预览来源不同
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
                if self._user_stop:   # 非用户主动断开 = 会话异常退出，保留错误状态
                    self._set_status("idle")
        if changed:
            self._render_summary()

    def _on_port_followed(self, device: str) -> None:
        """工作线程发现串口号变了、改用了另一个：显示跟着变（选「自动」时不动）。"""
        if self.transport() != "serial" or self.selected_port() is None or not device:
            return
        text = next((t for t, d in self._port_map.items() if d == device), device)
        self.port_var.set(text)

    def _on_auto_status(self, res: dict) -> None:
        """连上 USB 后自动问的一次 wifi_status 的结果。"""
        if res.get("ok"):
            if res.get("status"):
                self.wifi_status, self.wifi_note = res["status"], ""
        elif any(k in res.get("err", "") for k in ("unknown", "bad_type", "unsupported")):
            self.wifi_note = "固件不支持 Wi-Fi（需 1.3.0 以上）"
        elif res.get("err") not in ("stopped", "not_connected"):
            self.wifi_note = f"读取失败（{cmd_error_text(res.get('err', ''))}）"
        self._update_wifi_ui()

    def _drain_log(self) -> None:
        items = self.log_handler.drain()
        if not items:
            return
        t = self.log_text
        at_end = t.yview()[1] >= 0.999
        t.configure(state="normal")
        for level, text in items:
            tag = "err" if level >= logging.ERROR else "warn" if level >= logging.WARNING else ()
            t.insert("end", text + "\n", tag)
        extra = int(t.index("end-1c").split(".")[0]) - LOG_MAX_LINES
        if extra > 0:
            t.delete("1.0", f"{extra + 1}.0")
        t.configure(state="disabled")
        if at_end:
            t.see("end")

    def _summary_extras(self) -> dict:
        """数据明细补全用的状态：全部来自 gui 已有的数据和 model_speed 的缓存，不发网络请求。"""
        extras: dict = {"todos": list(self.todo_items), "msg_times": dict(self.msg_times)}
        try:
            import model_speed
            src = model_speed.shared_source(self.cfg)
            extras["speeds"] = {"rows": {w: src.rows(w) for w in SPEED_WINDOW_CN}, "status": src.status()}
        except Exception:  # noqa: BLE001
            log.debug("summary speeds failed", exc_info=True)
        extras["snap"] = self._last_snap
        extras["zcode"] = self._zcode_stats_cached()
        try:
            import studio_data
            extras["pc"] = studio_data.get_pc_stats()
        except Exception:  # noqa: BLE001
            log.debug("summary pc stats failed", exc_info=True)
        extras["local"] = self.msgs.get("local") or self.msgs.get("pc")
        extras["weather"] = self._cached_weather()
        transport, proto = self.link_info
        addr = ""
        if transport == "tcp":
            addr = self._connected_addr
        elif transport is not None:
            addr = str(getattr(self.worker, "port", "") or "") if self.worker is not None else ""
        screen, _bad = format_screen(transport is not None, self.display_fault, self.last_refresh)
        extras["board"] = {
            "fw": self.fw_version, "fw_source": SOURCE_FW_VERSION,
            "fw_outdated": bool(self.fw_version and fw_outdated(self.fw_version)),
            "link": (transport, proto) if transport is not None else None, "addr": addr,
            "wifi": self.wifi_text() if transport is not None and self.wifi_status else "",
            "screen": screen if transport is not None else "", "refresh_count": self.refresh_count if transport is not None else None,
        }
        return extras

    def _zcode_stats_cached(self) -> dict | None:
        """ZCode 账本查询放后台线程；Tk 主线程只用最近一次结果，避免锁库时卡界面。"""
        now = time.monotonic()
        if not self._zcode_busy and (self._zcode_stats is None or now - self._zcode_stats_at > 5.0):
            self._zcode_busy = True
            db = self.cfg.get("zcode_db")
            sid = self.cfg.get("zcode_session")

            def run():
                try:
                    import zcode_source
                    value = zcode_source.snapshot(db, sid)
                except Exception:  # noqa: BLE001
                    value = None
                self.events.put(("zcode_stats", value, ""))

            threading.Thread(target=run, name="zcode-stats", daemon=True).start()
        return self._zcode_stats

    def _on_zcode_stats(self, value: dict | None) -> None:
        self._zcode_stats = value
        self._zcode_stats_at = time.monotonic()
        self._zcode_busy = False
        if self._is_summary_tab_active():
            self._schedule_detail_render()

    def _cached_weather(self) -> dict | None:
        """画布工坊用的富天气缓存（10 分钟内存缓存，只读，不联网）；没设置城市 / 缓存没有就是 None。"""
        wx = self.wx
        if not wx or wx.get("lat") is None or wx.get("lon") is None:
            return None
        try:
            import studio_data
            return studio_data.get_cached_rich_weather(wx["lat"], wx["lon"], wx.get("place") or "")
        except Exception:  # noqa: BLE001
            return None

    def _render_summary_text(self) -> None:
        """只重画数据明细文字（待办 / 天气这类不影响预览的变化用）。"""
        t = getattr(self, "summary", None)
        if t is None:
            return
        first = t.yview()[0]
        t.configure(state="normal")
        t.delete("1.0", "end")
        extras = self._summary_extras()
        lines = format_summary(self.msgs, extras)
        for i, line in enumerate(lines):
            tag = "h" if line.startswith("【") else "muted" if "尚未推送" in line or "无数据" in line else ()
            t.insert("end", "\n" if i else "")
            t.insert("end", line, tag)
        t.configure(state="disabled")
        t.yview_moveto(first)
        self._detail_extras = extras
        # 不再维护手写的“数据 key”（容易漏字段）：只标脏。页面可见时（120 ms 合并）重建 sections，
        # 由 DetailView 按每张表的实际显示内容签名跳过没变的表；页面不可见时什么都不做。
        self._detail_sections = None
        self._detail_dirty = True
        if self._is_summary_tab_active():
            self._schedule_detail_render()

    def _is_summary_tab_active(self) -> bool:
        tab = getattr(self, "summary_tab", None)
        if tab is None:
            return False
        try:
            return str(self.data_tabs.select()) == str(tab)
        except Exception:  # noqa: BLE001
            return False

    def _schedule_detail_render(self) -> None:
        if self._detail_job is not None:
            return
        self._detail_job = self.root.after(120, self._render_detail_now)

    def _render_detail_now(self) -> None:
        self._detail_job = None
        if getattr(self, "_closing", False):
            return
        try:
            if not self.root.winfo_exists():
                return
        except Exception:  # noqa: BLE001
            return
        if not self._is_summary_tab_active():
            return
        if self._detail_sections is None:
            extras = self._detail_extras or self._summary_extras()
            self._detail_sections = detail_tables.build_sections(self.msgs, extras)
        self._render_detail_tables(self._detail_sections)
        self._detail_dirty = False

    def _render_summary(self) -> None:
        """数据明细（文字）立刻更新；屏幕预览稍等一下再渲染（见 _schedule_preview）。"""
        self._render_summary_text()
        self._sync_studio_data()
        self._schedule_preview()

    def refresh_data(self) -> None:
        """立即刷新数据：马上重读 Token Monitor 文件，按当前显示设置重算数据块，只更新屏幕预览和数据明细，
        什么也不发给板子（板子照常按推送节奏拿数据）。鼠标沿用最近一次推送的那条（读鼠标要等接收器的报告）。"""
        self.refresh_data_btn.configure(state="disabled")
        o = self.opts
        args = (o.get("tm_file"), self.primary_var.get(), o["heat_rows"], o["heat_weeks"],
                bool(self.calendar_var.get()), o["refresh_min"], o.get("quota_providers"),
                o.get("models_view", "share"), o.get("speed_window", "today"), self.cfg)

        def run():      # 读文件不放在 Tk 线程里
            tm_file, primary, rows, weeks, calendar, refresh_min, quota_providers, mview, swin, cfg = args
            try:
                snap = tm_source.TmSource(tm_file, keep_last=True).snapshot()
                msgs = dashboard_v2.build_all(snap, None, datetime.now().astimezone(), primary, rows, weeks,
                                              calendar, refresh_min, quota_providers, mview, swin, cfg)
                self.events.put(("local_msgs", msgs, "", snap))
            except Exception as e:  # noqa: BLE001 - 读坏了只记日志
                self.events.put(("local_msgs", None, f"{type(e).__name__}: {e}", None))
        threading.Thread(target=run, name="refresh-data", daemon=True).start()

    def _on_local_msgs(self, msgs: dict | None, err: str, snap: tm_source.TmSnapshot | None = None) -> bool:
        self.refresh_data_btn.configure(state="normal")
        if msgs is None:
            log.warning("刷新数据失败：%s", err)
            return False
        if snap is not None:
            self._merge_quota_snapshot(snap)
        if "mouse" in self.msgs:
            msgs.pop("mouse")                        # 鼠标保留最近一次推送的读数
        self.msgs.update(msgs)
        log.info("已刷新预览数据（没有发给板子）")
        return True

    # -- 屏幕预览 ------------------------------------------------------------
    def _schedule_preview(self) -> None:
        if self._closing:
            return
        if self._preview_job is not None:
            self.root.after_cancel(self._preview_job)
        self._preview_job = self.root.after(PREVIEW_DEBOUNCE_MS, self._start_preview)

    def preview_online(self) -> bool:
        """板子算在线 = 上位机正连着它推 v2。断开后板子过一会儿会画离线图标，预览直接画出那个样子。"""
        return self.link_info[1] == "v2"

    def _dash_view(self) -> bool:
        return self.view_page in ("auto", "dash")

    def _shown_ppm(self) -> bytes | None:
        """屏幕预览标签现在该显示的那张图（1×）：自动 / 仪表盘 = 实时仪表盘，待办 = 待办页，天气 = 天气页，画布 = 画布工坊。"""
        if self.view_page == "todo":
            return self._todo_view_ppm
        if self.view_page == "weather":
            return self.wx_ppm
        if self.view_page == "studio":
            return self._studio_view_ppm
        if self._preview_image_mode() and self._dash_img_ppm is not None:
            return self._dash_img_ppm
        return self.preview_ppm

    def _start_preview(self) -> None:
        self._preview_job = None
        if self._in_tray:
            return                         # 藏在托盘时不跑渲染器；msgs 照常更新，show_window 时补渲染
        dash = self._dash_view()
        if self._preview_image_mode():
            if dash:
                self._show_dash_image_view()      # 固件 >= 1.9.0：显示电脑渲染的整图，和推给板子的是同一份
            return
        if self.preview is None:
            if dash:
                self._show_placeholder(RENDER_MISSING_TEXT)
                self.preview_note_var.set("")
        elif not self.msgs:
            if dash:
                self._show_placeholder("还没有推送过数据。\n连上板子后，这里显示屏幕将要画出的内容。")
                self.preview_note_var.set(self.renderer_note)
        else:
            self.preview.submit(preview_input(self.msgs), self.preview_online())   # 看别的页时也照常渲染，切回来就是新的

    def _preview_sync_badge(self, page: str) -> str:
        """明确告知用户当前预览是否已推送到板子，避免「仅本地预览」与真屏混淆。"""
        if page == "studio":
            if self.page == "studio" and not self._studio_dirty:
                return f"已推送到板子{(' ' + self._studio_pushed_ts) if self._studio_pushed_ts else ''}"
            return "仅本地预览，点「推送」生效"
        if page == "todo":
            if self.page == "todo" and not self._todo_dirty:
                return "已推送到板子"
            return "仅本地预览，点「推送」生效"
        if page == "weather":
            return "已推送到板子" if self.page == "weather" else "仅本地预览，点「推送」生效"
        # auto / dash
        if self.page == page and self.preview_online():
            return "已推送到板子"
        if self.page != page:
            return "仅本地预览，点「推送」生效"
        return "板子未连接（本地预览）"

    def _compose_preview_note(self, base: str, page: str) -> str:
        parts = [p for p in (base, self._preview_sync_badge(page), self._fw_outdated_note) if p]
        return " · ".join(parts)

    def _refresh_preview_note(self) -> None:
        v = self.view_page
        if v == "studio":
            self.preview_note_var.set(self._compose_preview_note(self._studio_view_note or "画布工坊预览", "studio"))
        elif v == "todo":
            if self._todo_view_ppm is not None:
                self.preview_note_var.set(self._compose_preview_note(f"{_hhmm_ts()} 待办页，按现在的待办渲染", "todo"))
        elif v == "weather":
            if self.wx_ppm is not None:
                self.preview_note_var.set(self._compose_preview_note(self.wx_note, "weather"))
        elif self._preview_image_mode() and self._dash_img_note:
            self.preview_note_var.set(self._compose_preview_note(self._dash_img_note, v))
        elif self._dash_note:
            self.preview_note_var.set(self._compose_preview_note(self._dash_note, v))

    def _on_preview(self, ppm: bytes | None, note: str) -> None:
        dash = self._dash_view()
        if ppm is None:                    # 渲染失败：旧图（如果有）留着，提示换成原因
            log.warning("屏幕预览：%s", note)
            self._dash_note = note
            if dash:
                if self.preview_ppm is None:
                    self._show_placeholder("预览渲染失败，原因见下方")
                self.preview_note_var.set(note)
            return
        self.preview_ppm = ppm
        if self._preview_image_mode():
            return                         # 整图模式下预览显示 host 渲染的整图，固件渲染器的结果只留作备用
        bits = [note or f"{_hhmm_ts()} 按固件绘图代码渲染" + ("" if self.preview_online() else "（板子离线时的样子）")]
        if self.renderer_note:
            bits.append(self.renderer_note)
        self._dash_note = "；".join(bits)
        if dash:
            self._show_preview_image()
            self.preview_note_var.set(self._compose_preview_note(self._dash_note, self.view_page))

    def _show_view(self) -> None:
        """按 view_page 刷新屏幕预览标签（点单选框 / 改了待办 / 换了城市 / 改了画布时）。"""
        v = self.view_page
        if v == "todo":
            self._show_todo_view()
        elif v == "weather":
            self._show_weather_view()
        elif v == "studio":
            self._show_studio_view()
        elif self._preview_image_mode():
            self._show_dash_image_view()
        elif self.preview_ppm is not None:
            self._show_preview_image()
            self.preview_note_var.set(self._compose_preview_note(self._dash_note, v))
        else:
            self._start_preview()

    # -- 画布工坊（Studio）联动 ----------------------------------------------
    def _is_studio_tab_active(self) -> bool:
        if self.studio_tab is None:
            return False
        try:
            return str(self.data_tabs.select()) == str(self.studio_tab.frame)
        except Exception:  # noqa: BLE001
            return False

    def _on_data_tab_changed(self, _event=None) -> None:
        """切 Tab：画布工坊激活时最左栏换成画布工坊侧栏，切走恢复；不改窗口 geometry、不自动折/展；仅按需同步画布数据。"""
        self._apply_left_bar()
        if self._is_studio_tab_active() and self.studio_tab is not None and self._studio_ctx_dirty:
            self._studio_ctx_dirty = False
            self.studio_tab.update_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
        if self._is_summary_tab_active():
            self._schedule_detail_render()

    def _sync_studio_data(self) -> None:
        """实时数据（Token / 额度 / 待办 / 天气）变化时同步给画布工坊，并按需刷新预览。"""
        if self.studio_tab is None:
            return
        self.studio_tab.controller.set_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
        self._studio_view_ppm = None
        if self._is_studio_tab_active():
            self._studio_ctx_dirty = False
            res = self.studio_tab.update_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
            self._studio_pending_preview = res.get("preview")
            self._studio_pending_note = f"{_hhmm_ts()} 画布工坊 · {res['status_text']}"
        else:
            self._studio_ctx_dirty = True
        if self.studio_popout_tab is not None:
            try:
                self.studio_popout_tab.update_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
            except Exception:  # noqa: BLE001
                pass
        if self.view_page == "studio":
            self._show_studio_view()

    def _on_studio_change(self, studio_cfg: dict, render_res: dict, *, source: str = "embedded") -> None:
        self.studio_cfg = studio_cfg
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2["studio"] = studio_cfg
        self._studio_dirty = True
        self._studio_pending_save = True
        self._update_tile_subtitles()            # 画布布局改名 / 切换后，「画布」块的副标题跟着变
        if isinstance(render_res, dict) and render_res.get("preview") is not None:
            self._studio_pending_preview = render_res["preview"]
            self._studio_pending_note = f"{_hhmm_ts()} 画布工坊 · {render_res.get('status_text', '')}"
            self._studio_view_ppm = None
        if source == "embedded" and self.studio_popout_tab is not None:
            self.studio_popout_tab.sync_external_config(studio_cfg)
        elif source == "popout" and self.studio_tab is not None:
            self.studio_tab.sync_external_config(studio_cfg)
        if self.worker is not None and hasattr(self.worker, "request_studio"):
            self.worker.request_studio(studio_cfg=studio_cfg)
        if self._studio_save_job is not None:
            try:
                self.root.after_cancel(self._studio_save_job)
            except Exception:  # noqa: BLE001
                pass
        if not self._closing:
            try:
                self._studio_save_job = self.root.after(STUDIO_SAVE_DEBOUNCE_MS, self.flush_studio_save)
            except Exception:  # noqa: BLE001
                self.flush_studio_save()

    def flush_studio_save(self) -> None:
        """立即落盘待保存的画布工坊配置，并按需生成屏幕预览 PPM。"""
        if self._studio_save_job is not None:
            try:
                self.root.after_cancel(self._studio_save_job)
            except Exception:  # noqa: BLE001
                pass
            self._studio_save_job = None
        if self._studio_pending_save:
            self._studio_pending_save = False
            self._save(studio=self.studio_cfg)
        if self._studio_pending_preview is not None:
            preview = self._studio_pending_preview
            note = self._studio_pending_note
            self._studio_pending_preview = None
            self._studio_view_ppm = todo_page.to_ppm(preview)
            self._studio_view_note = note
            if self.view_page == "studio" and not self._closing:
                self._show_preview_image()
                self.preview_note_var.set(self._compose_preview_note(self._studio_view_note, "studio"))

    def _on_studio_apply(self, studio_cfg: dict, render_res: dict) -> None:
        self._on_studio_change(studio_cfg, render_res)
        self.flush_studio_save()
        self.page_var.set("studio")
        self.view_page = "studio"
        self.data_tabs.select(self.preview_tab)
        self._show_studio_view()

    def _on_studio_push(self, render_res: dict, refresh: bool) -> None:
        self.flush_studio_save()
        self.page_var.set("studio")
        self.view_page = "studio"
        self._push_studio_frames(render_res=render_res, refresh=refresh)

    def _show_dash_image_view(self) -> None:
        """自动 / 仪表盘页（固件 >= 1.9.0）的预览：按现在的数据和设置渲染仪表盘整图（将要推送的那张）。"""
        try:
            res = self._render_dash_image()
            self._dash_img_ppm = todo_page.to_ppm(res.canvas.to_preview_image())
        except dash_image.RenderUnavailable as e:
            self._show_placeholder(f"仪表盘整图渲染不出来：{e}")
            self.preview_note_var.set("")
            return
        except Exception as e:  # noqa: BLE001 - 渲染失败只提示，旧图（如果有）留着
            log.warning("仪表盘整图预览渲染失败：%s", type(e).__name__)
            if self._dash_img_ppm is None:
                self._show_placeholder(f"仪表盘整图渲染失败：{type(e).__name__}: {e}")
                self.preview_note_var.set("")
                return
        self._dash_img_note = f"{_hhmm_ts()} 电脑渲染的仪表盘整图（{self._dash_layout_name()}）"
        self._show_preview_image()
        self.preview_note_var.set(self._compose_preview_note(self._dash_img_note, self.view_page))

    def _show_studio_view(self) -> None:
        if self._studio_pending_preview is not None:
            self._studio_view_ppm = todo_page.to_ppm(self._studio_pending_preview)
            self._studio_view_note = self._studio_pending_note
            self._studio_pending_preview = None
        if self._studio_view_ppm is None:
            if self.studio_tab is None:
                return
            try:
                self.studio_tab.controller.set_data_context(last_msgs=self.msgs, app_cfg=self.cfg)
                res = self.studio_tab.controller.render()
                self._studio_view_ppm = todo_page.to_ppm(res["preview"])
                self._studio_view_note = f"{_hhmm_ts()} 画布工坊 · {res['status_text']}"
            except Exception as e:  # noqa: BLE001
                self._show_placeholder(f"画布渲染失败：{type(e).__name__}: {e}")
                self.preview_note_var.set("")
                return
        self._show_preview_image()
        self.preview_note_var.set(self._compose_preview_note(self._studio_view_note or f"{_hhmm_ts()} 画布工坊预览", "studio"))

    def _show_todo_view(self) -> None:
        if self._todo_view_ppm is None:
            try:
                black, red = todo_page.render_todo(self.todo_items)
                self._todo_view_ppm = todo_page.to_ppm(todo_page.to_rgb(black, red))
            except Exception as e:  # noqa: BLE001 - 字体 / Pillow 出问题只提示
                self._show_placeholder(f"待办页渲染失败：{type(e).__name__}: {e}")
                self.preview_note_var.set("")
                return
        self._show_preview_image()
        self.preview_note_var.set(self._compose_preview_note(f"{_hhmm_ts()} 待办页，按现在的待办渲染", "todo"))

    def _show_weather_view(self) -> None:
        if self.wx_ppm is not None:
            self._show_preview_image()
            self.preview_note_var.set(self._compose_preview_note(self.wx_note, "weather"))
        else:
            self._show_placeholder("正在拉取天气…")
            self.preview_note_var.set("")
        self.wx_previewer.request(self.wx)             # 10 分钟内同一座城市用缓存，不会重复联网

    def _on_wx_preview(self, ppm: bytes | None, note: str) -> None:
        self.wx_ppm = ppm
        self._render_summary_text()
        if ppm is not None:
            self.wx_note = f"{_hhmm_ts()} 天气页，按固件绘图代码渲染（数据来自 Open-Meteo）"
            if self.renderer_note:
                self.wx_note += "；" + self.renderer_note
        else:
            self.wx_note, self.wx_text = "", note
            if "没有设置城市" not in note:
                log.warning("天气预览：%s", note)
        if self.view_page == "weather":
            if ppm is not None:
                self._show_preview_image()
                self.preview_note_var.set(self._compose_preview_note(self.wx_note, "weather"))
            else:
                self._show_placeholder(note)
                self.preview_note_var.set("")

    def _preview_target_size(self) -> tuple[int, int]:
        return self._preview_size

    def _on_preview_stage_configure(self, event) -> None:
        if self._closing or not self.root.winfo_ismapped():
            return
        avail_w = event.width - self._bezel_pad * 2
        avail_h = event.height - self._bezel_pad * 2
        if avail_w < 100 or avail_h < 100:
            return
        target = fit_preview_size(avail_w, avail_h)
        if abs(target[0] - self._preview_size[0]) < 2 and abs(target[1] - self._preview_size[1]) < 2:
            return
        self._preview_size = target
        if self._resize_job is not None:
            self.root.after_cancel(self._resize_job)
        self._resize_job = self.root.after(PREVIEW_RESIZE_DEBOUNCE_MS, self._apply_preview_resize)

    def _apply_preview_resize(self) -> None:
        self._resize_job = None
        if self._closing:
            return
        if self._shown_ppm() is not None:
            self._show_preview_image()
        else:
            self._show_placeholder(self._placeholder_text)

    def _show_preview_image(self) -> None:
        ppm = self._shown_ppm()
        if not ppm:
            return
        tw, th = self._preview_target_size()
        try:
            import io
            from PIL import Image, ImageTk
            pil = Image.open(io.BytesIO(ppm))
            pil = tint_preview_paper(pil)
            if pil.size != (tw, th):
                pil = scale_preview_image(pil, tw, th)
            img = ImageTk.PhotoImage(pil, master=self.root)
        except Exception:  # noqa: BLE001 - 没有 Pillow 时退回 Tk 原生整数倍缩放
            img = self.tk.PhotoImage(master=self.root, data=ppm, format="ppm")
            scale = max(1, min(tw // 400, th // 300))
            if scale > 1:
                img = img.zoom(scale)
        self._preview_img = img
        self.preview_label.configure(image=img, text="")

    def _show_placeholder(self, text: str) -> None:
        """还没有图时：和预览区目标尺寸一样大的浅色底 + 一段说明文字。"""
        self._placeholder_text = text
        w, h = self._preview_target_size()
        try:
            from PIL import Image, ImageTk
            img = ImageTk.PhotoImage(Image.new("RGB", (w, h), PAPER), master=self.root)
        except Exception:  # noqa: BLE001
            img = self.tk.PhotoImage(master=self.root, width=w, height=h)
            img.put(PAPER, to=(0, 0, w, h))
        self._preview_img = img
        self.preview_label.configure(image=img, text=text, wraplength=max(200, w - 40))

    def _fit_window(self) -> None:
        """窗口放不下内容时撑大，但不超出屏幕（必要时往上 / 往左挪）；用户拉大的窗口不缩回去。"""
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

    # -- 托盘 / 关闭 -------------------------------------------------------
    def show_window(self) -> None:
        if self._in_tray:
            self._in_tray = False
            self._schedule_preview()       # 藏起来期间错过的更新，现在补渲染一次
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def on_window_close(self) -> None:
        """窗口的 ×：有托盘就收进托盘（连接和推送照常，升级也照常），没有托盘就退出。"""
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
        """一次性提示窗（还没 grab / 显示）-> (Toplevel, 「不再提示」变量, 确定按钮)。"""
        tk, ttk, S = self.tk, self.ttk, self.S
        top = tk.Toplevel(self.root)
        top.title(TRAY_TITLE)
        top.transient(self.root)
        top.resizable(False, False)
        outer = ttk.Frame(top, padding=S(16))
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="已收进托盘", style="Status.TLabel").pack(anchor="w")
        ttk.Label(outer, wraplength=S(340), justify="left",
                  text="窗口关了，但上位机还在托盘里运行，继续给屏幕推送。\n"
                       "点托盘图标可以再打开窗口；右键托盘图标选「退出」才会真正退出。"
                  ).pack(anchor="w", pady=(S(6), S(10)))
        dont = tk.BooleanVar(value=False)
        ttk.Checkbutton(outer, text="不再提示", variable=dont).pack(anchor="w")
        ok = ttk.Button(outer, text="知道了", command=top.destroy)
        ok.pack(anchor="e", pady=(S(10), 0))
        top.bind("<Return>", lambda _e: top.destroy())
        top.bind("<Escape>", lambda _e: top.destroy())
        return top, dont, ok

    def _tray_note_dialog(self) -> bool:
        """弹出一次性提示，返回有没有勾「不再提示」。"""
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
        """真正退出前的确认：升级固件期间先问一句。返回 True = 已退出。"""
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
    if instance is None:   # 已经有一个在跑（多半在托盘里）：两个会抢同一块板子
        log.info("已经有一个上位机在运行，这次不启动")
        if not args.tray:
            from tkinter import messagebox
            r = tk.Tk()
            r.withdraw()
            messagebox.showinfo(TRAY_TITLE, "上位机已经在运行了，请点任务栏托盘里的图标打开窗口。", parent=r)
            r.destroy()
        return 0
    enable_dpi_awareness()     # 必须在创建 Tk 之前
    if sys.platform == "win32":    # 任务栏按自己的身份分组，显示窗口图标，而不是 pythonw 的图标
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("EpaperSidescreen.Host")
        except (OSError, AttributeError):
            pass
    root = tk.Tk()
    apply_tk_scaling(root)
    autostart = None
    if sys.platform == "win32":
        autostart = RegistryAutostart()
    app = App(root, tray_factory=Tray, autostart=autostart, start_hidden=args.tray)
    root.after(150, app.refresh_quota_catalog)  # 启动时扫描一次 Token Monitor 里的厂商列表
    root.after(300, app.auto_connect)  # 打开即按保存的方式（串口 / Wi-Fi）自动连接
    root.mainloop()
    log.info("上位机退出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
