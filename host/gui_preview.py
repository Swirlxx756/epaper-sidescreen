#!/usr/bin/env python3
"""上位机右列「屏幕预览」「画布工坊」Tab 与页面推送控制（GuiPreviewMixin）。"""
from __future__ import annotations

import logging
from datetime import datetime

import dash_image
import studio_tab
import todo_page
from gui_helpers import (
    BEZEL,
    PAGE_CN,
    PAPER,
    PAPER_TEXT,
    RENDER_MISSING_TEXT,
    _hhmm_ts,
    fit_preview_size,
    page_error_text,
    preview_input,
    scale_preview_image,
    tint_preview_paper,
)

log = logging.getLogger("epaper_host.gui")

PREVIEW_RESIZE_DEBOUNCE_MS = 60  # 拖窗口改变大小时的防抖间隔
STUDIO_SAVE_DEBOUNCE_MS = 350    # 画布工坊编辑防抖写盘与 PPM 生成间隔
STUDIO_DEFAULT_W, STUDIO_DEFAULT_H = 1420, 840   # 画布工坊独立弹窗默认宽敞尺寸
SCREEN_MARGIN = 80
DISCONNECTED_PAGE_TEXT = "没连接板子，不能推送"
REFRESHING_TEXT = "屏幕刷新中，约 20 秒…"
REFRESH_TIMEOUT_MS = 45000          # 固件没有「开始刷新」事件：最多等这么久再放开按钮


class GuiPreviewMixin:
    """屏幕预览、画布工坊嵌入与独立工作台、页面推送与整屏刷新状态机。"""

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

    def _studio_sidebar_w(self) -> int:
        """画布工坊侧栏宽度（96 DPI，用户拖过就是拖后的值）：外壳在画布工坊时用它。"""
        try:
            return int(self.studio_tab._ui.get("left_w") or self._left_col_w())
        except Exception:  # noqa: BLE001
            return self._left_col_w()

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

    # -- 页面 / 推送 / 立即刷新 ----------------------------------------------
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
        """「推送」(refresh=False) / 「立即推送」(refresh=True)。"""
        page = self.page_var.get()
        if page not in todo_page.PAGE_KEYS:
            return
        if not self._controls_free():
            self.page_status_var.set(DISCONNECTED_PAGE_TEXT if not self.can_send_page() else "屏幕刷新中，稍等…")
            return
        tail = [todo_page.page_msg(page, self.fw_version)] + ([todo_page.refresh_now_msg()] if refresh else [])
        self._push_refresh = refresh
        self.worker.request_reset()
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
            self.cfg, "dash", last_msgs=self.msgs, now=self._now_dt(), live_opts=self.opts,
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
        self._refresh_job = self.root.after(self._refresh_timeout_ms(), lambda: self._end_refresh(None))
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

    # -- 屏幕预览 ------------------------------------------------------------
    def _schedule_preview(self) -> None:
        if self._closing:
            return
        if self._preview_job is not None:
            self.root.after_cancel(self._preview_job)
        self._preview_job = self.root.after(self._preview_debounce_ms(), self._start_preview)

    def preview_online(self) -> bool:
        """板子算在线 = 上位机正连着它推 v2。断开后板子过一会儿会画离线图标，预览直接画出那个样子。"""
        return self.link_info[1] == "v2"

    def _dash_view(self) -> bool:
        return self.view_page in ("auto", "dash")

    def _shown_ppm(self) -> bytes | None:
        """屏幕预览标签现在该显示的那张图（1×）。"""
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
                self._show_dash_image_view()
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
            self.preview.submit(preview_input(self.msgs), self.preview_online())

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
        if ppm is None:
            log.warning("屏幕预览：%s", note)
            self._dash_note = note
            if dash:
                if self.preview_ppm is None:
                    self._show_placeholder("预览渲染失败，原因见下方")
                self.preview_note_var.set(note)
            return
        self.preview_ppm = ppm
        if self._preview_image_mode():
            return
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
        self._update_tile_subtitles()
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
        """自动 / 仪表盘页（固件 >= 1.9.0）的预览：按现在的数据和设置渲染仪表盘整图。"""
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
        self.wx_previewer.request(self.wx)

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
