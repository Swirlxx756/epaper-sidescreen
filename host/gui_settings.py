#!/usr/bin/env python3
"""上位机设置面板、额度厂商排序与离线天气配置（GuiSettingsMixin）。"""
from __future__ import annotations

import logging
import threading

import dashboard_v2
import tm_source
import weather
from gui_helpers import (
    MODELS_VIEW_CN,
    PRIMARY_CN,
    SPEED_WINDOW_CN,
    _hhmm_ts,
    cmd_error_text,
    quota_provider_brief,
    refresh_label,
    refresh_minutes,
)

log = logging.getLogger("epaper_host.gui")
WX_PLACEHOLDER = "输入城市名（中文或英文）"


class GuiSettingsMixin:
    """自动页、仪表盘显示设置、额度厂商列表与离线天气搜索配置。"""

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
        """通用：屏幕刷新间隔、鼠标电量、开机自启、板子 Wi-Fi。"""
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
        self.settings_wifi_btn = ttk.Button(wifi_row, text="推送新 Wi-Fi…", command=self.open_wifi_dialog,
                                            state="disabled")
        self.settings_wifi_btn.pack(side="right")
        self.wifi_perm_hint_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(sets, textvariable=self.wifi_perm_hint_var, style="Muted.TLabel")),
                            self.wifi_perm_hint_var, row=4, column=0, columnspan=2, sticky="ew", pady=(S(2), 0))
        self.settings_status_var = tk.StringVar()
        self._grid_when_set(self._wrap(ttk.Label(sets, textvariable=self.settings_status_var, style="Err.TLabel")),
                            self.settings_status_var, row=5, column=0, columnspan=2, sticky="ew", pady=(S(2), 0))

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

    # -- 显示设置回调 -------------------------------------------------------
    def _build_models_msg(self, now) -> dict:
        return dashboard_v2.build_models(
            self._last_snap, now, primary=self.opts["primary"],
            models_view=self.opts.get("models_view", "share"),
            speed_window=self.opts.get("speed_window", "today"), cfg=self.cfg)

    def _rebuild_dash_preview_for_opts(self, *, primary: bool = False, calendar: bool = False, refresh: bool = False,
                                       models: bool = False) -> None:
        """修改主显示 / 日历 / 刷新间隔 / 模型面板后立即按最新 self.opts 重建对应消息并刷新屏幕预览。"""
        if models and self._last_snap is None and self.opts.get("models_view") == "speed":
            self.msgs["models"] = self._build_models_msg(self._now_dt())   # 速率不依赖 Token Monitor 快照
            self._render_summary()
            if self._dash_view():
                self._refresh_preview_note()
            return
        if self._last_snap is not None:
            now = self._now_dt()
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
        if self._last_snap is not None:
            self.msgs["quota"] = dashboard_v2.build_quota(
                self._last_snap, self._now_dt(), self.quota_providers)
            self._render_summary()
        elif "quota" in self.msgs:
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
            self._show_weather_view()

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

        def run():
            try:
                self.events.put(("geo", sid, self._geocode_fn(name), ""))
            except Exception as e:  # noqa: BLE001 - 网络 / 解析失败只提示，不弹窗
                self.events.put(("geo", sid, None, f"{type(e).__name__}: {e}"))
        threading.Thread(target=run, daemon=True, name="geocode").start()

    def _on_geo(self, sid: int, results: list[dict] | None, error: str) -> None:
        if sid != self._wx_search_id:
            return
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
