#!/usr/bin/env python3
"""上位机待办列表面板与编辑逻辑（GuiTodoMixin）。"""
from __future__ import annotations

import todo_page
from gui_tray import _TodoTreeCompat


class GuiTodoMixin:
    """待办事项的界面构建、滚动、增删改查、星标/完成切换与排序。"""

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
