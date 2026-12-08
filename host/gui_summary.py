#!/usr/bin/env python3
"""上位机右列「数据明细」表格与左列「日志」面板（GuiSummaryMixin）。"""
from __future__ import annotations

import logging
import threading
import time

import detail_tables
import detail_view
from gui_helpers import (
    LOG_MAX_LINES,
    SOURCE_FW_VERSION,
    SPEED_WINDOW_CN,
    format_screen,
    format_summary,
    fw_outdated,
    mix_color,
)

log = logging.getLogger("epaper_host.gui")
UI_PT = 10


class GuiSummaryMixin:
    """数据明细表格视图、ZCode 账本异步采集、本地刷新与日志面板。"""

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

        import tkinter.font as tkfont
        self.font_small = tkfont.Font(root=self.root, family=self.ui_family, size=UI_PT - 1)
        self.detail_view = detail_view.DetailView(
            ds, fonts={"text": self.font_text, "bold": self.font_bold, "small": self.font_small},
            palette=self._detail_palette(), S=S)
        self.detail_canvas = self.detail_view.canvas
        self.detail_canvas.bind_all("<MouseWheel>", self._on_detail_wheel, add="+")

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
        什么也不发给板子（板子照常按推送节奏拿数据）。鼠标沿用最近一次推送的那条。"""
        self.refresh_data_btn.configure(state="disabled")
        o = self.opts
        args = (o.get("tm_file"), self.primary_var.get(), o["heat_rows"], o["heat_weeks"],
                bool(self.calendar_var.get()), o["refresh_min"], o.get("quota_providers"),
                o.get("models_view", "share"), o.get("speed_window", "today"), self.cfg)
        tm_mod, dv_mod = self._refresh_data_modules()
        now_dt = self._now_dt()

        def run():
            tm_file, primary, rows, weeks, calendar, refresh_min, quota_providers, mview, swin, cfg = args
            try:
                snap = tm_mod.TmSource(tm_file, keep_last=True).snapshot()
                msgs = dv_mod.build_all(snap, None, now_dt, primary, rows, weeks,
                                        calendar, refresh_min, quota_providers, mview, swin, cfg)
                self.events.put(("local_msgs", msgs, "", snap))
            except Exception as e:  # noqa: BLE001 - 读坏了只记日志
                self.events.put(("local_msgs", None, f"{type(e).__name__}: {e}", None))
        threading.Thread(target=run, name="refresh-data", daemon=True).start()

    def _on_local_msgs(self, msgs: dict | None, err: str, snap=None) -> bool:
        self.refresh_data_btn.configure(state="normal")
        if msgs is None:
            log.warning("刷新数据失败：%s", err)
            return False
        if snap is not None:
            self._merge_quota_snapshot(snap)
        if "mouse" in self.msgs:
            msgs.pop("mouse")
        self.msgs.update(msgs)
        log.info("已刷新预览数据（没有发给板子）")
        return True
