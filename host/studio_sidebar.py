#!/usr/bin/env python3
"""画布工坊侧栏部件：可拖动分隔条、可滚动容器、组件库（分组 + 缩略图 + 拖到画布）。

只通过 StudioTab（及其 EditorController）工作，不含数据模型逻辑：
  - SashDrag：分隔条拖动时只画一条预览线，松手才调用 on_commit（拖动过程不触发任何重排 / 重绘）
  - ScrollFrame：竖向可滚动容器，滚轮在内部所有控件上都转发到这里
  - LibraryPanel：组件库。一列可展开 / 收起的分组，展开后是缩略图网格（列数随宽度，宽度变了只重排不重建）；
    缩略图分批在空闲时间里生成并缓存；拖缩略图到画布，松手位置就是放置位置
"""
from __future__ import annotations

import logging
from typing import Any, Callable

from PIL import Image

try:  # tkinter 不可用时（无显示环境）模块仍可导入
    import tkinter as tk
    from tkinter import ttk
except Exception:  # noqa: BLE001  # pragma: no cover
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]

log = logging.getLogger("epaper_host.studio_sidebar")

FONT = "Microsoft YaHei UI"
CARD_COL_W = 100          # 缩略图网格一列的逻辑宽度
DRAG_START_PX = 5         # 按住移动超过这么多像素才算开始拖
THUMB_BATCH = 4           # 每个空闲回合最多生成几张缩略图
ICON_COL_W = 36           # 基础元素图标一格宽度


def _walk_widgets(w):
    for ch in w.winfo_children():
        yield ch
        yield from _walk_widgets(ch)


class ScrollFrame:
    """竖向可滚动容器；滚轮在内部所有控件上都转发到这里。"""

    def __init__(self, parent, bg: str):
        self.on_scroll: Callable[[], None] | None = None   # 视图滚动 / 变化时的回调（组件库按需生成缩略图）
        self.outer = tk.Frame(parent, bg=bg, bd=0, highlightthickness=0)
        self.outer.rowconfigure(0, weight=1)
        self.outer.columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(self.outer, bg=bg, bd=0, highlightthickness=0)
        self.vsb = ttk.Scrollbar(self.outer, orient="vertical", command=self.canvas.yview)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        self.canvas.configure(yscrollcommand=self._on_scroll)
        self.inner = tk.Frame(self.canvas, bg=bg, bd=0, highlightthickness=0)
        self._win = self.canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda _e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.bind_wheel(self.canvas)

    def _on_scroll(self, first, last):
        self.vsb.set(first, last)
        if self.on_scroll is not None:
            self.on_scroll()
        if float(first) <= 0.0 and float(last) >= 1.0:
            self.vsb.grid_remove()
        else:
            self.vsb.grid(row=0, column=1, sticky="ns")

    def _wheel(self, e):
        first, last = self.canvas.yview()
        if first <= 0.0 and last >= 1.0:
            return "break"
        step = -1 if e.delta > 0 else 1
        self.canvas.yview_scroll(step * 2, "units")
        return "break"

    def bind_wheel(self, widget):
        widget.bind("<MouseWheel>", self._wheel)
        for ch in widget.winfo_children():
            self.bind_wheel(ch)

    def clear(self):
        for ch in self.inner.winfo_children():
            ch.destroy()


class SashDrag:
    """分隔条拖动：按下 / 拖动时只在 host 上画一条预览线，松手才调用 on_commit(position)。

    orient="v"：竖条（左右拖），position 是预览线左缘在 host 内的 x；
    orient="h"：横条（上下拖），position 是预览线上缘在 host 内的 y。
    clamp(position) -> position 负责夹住范围。
    """

    LINE_PX = 2

    def __init__(self, sash, host, orient: str, clamp: Callable[[float], float],
                 on_commit: Callable[[float], None], color: str):
        self.sash, self.host, self.orient = sash, host, orient
        self.clamp, self.on_commit, self.color = clamp, on_commit, color
        self.line = None
        self._start = 0.0
        self._base = 0.0
        self.position = 0.0
        sash.bind("<ButtonPress-1>", self.press)
        sash.bind("<B1-Motion>", self.motion)
        sash.bind("<ButtonRelease-1>", self.release)

    @property
    def dragging(self) -> bool:
        return self.line is not None

    def _root(self, e) -> float:
        return e.x_root if self.orient == "v" else e.y_root

    def press(self, e) -> None:
        self.cancel()
        if self.orient == "v":
            self._base = self.sash.winfo_rootx() - self.host.winfo_rootx()
        else:
            self._base = self.sash.winfo_rooty() - self.host.winfo_rooty()
        self._start = self._root(e)
        self.line = tk.Frame(self.host, bg=self.color, bd=0, highlightthickness=0)
        self.position = self.clamp(self._base)
        self._draw()

    def motion(self, e) -> None:
        if self.line is None:
            return
        self.position = self.clamp(self._base + (self._root(e) - self._start))
        self._draw()

    def release(self, _e=None) -> None:
        if self.line is None:
            return
        pos = self.position
        self.cancel()
        self.on_commit(pos)

    def cancel(self) -> None:
        if self.line is not None:
            try:
                self.line.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.line = None

    def _draw(self) -> None:
        if self.orient == "v":
            self.line.place(x=int(self.position), y=0, width=self.LINE_PX, relheight=1)
        else:
            self.line.place(x=0, y=int(self.position), height=self.LINE_PX, relwidth=1)
        self.line.lift()


def _blend(widget, c1: str, c2: str, t: float) -> str:
    """两个颜色按 t 混合（0 = c1，1 = c2）；颜色名解析失败就返回 c2。"""
    try:
        a = widget.winfo_rgb(c1)
        b = widget.winfo_rgb(c2)
        return "#%02x%02x%02x" % tuple(int((x + (y - x) * t) / 257) for x, y in zip(a, b))
    except Exception:  # noqa: BLE001
        return c2


class LayerList:
    """图层列表：自绘的行（缩略图 + 「类型 · 样式」+ 显隐 / 锁），可滚动。
    属性面板（self.panel）是列表里的一项，放在选中行的正下方（手风琴）；多选时放在第一个选中行下面。
    所有交互都回调 tab：_on_layer_click / _on_layer_toggle / _on_layer_double / _on_layer_hover。"""

    THUMB_W, THUMB_H = 40, 26

    def __init__(self, tab, parent):
        self.tab = tab
        pal, S = tab._pal, tab.S
        self.scroll = ScrollFrame(parent, pal["bg"])
        self.scroll.outer.pack(fill="both", expand=True, padx=(S(4), 0), pady=(0, S(4)))
        self.inner = self.scroll.inner
        self.inner.columnconfigure(0, weight=1)
        self.rows: dict[str, dict] = {}
        self.order: list[str] = []
        self.selected: list[str] = []
        self.hover: str | None = None
        self.anchor: str | None = None
        self.panel_row: str | None = None
        self._row_tips: list = []
        self._hover_bg = _blend(self.inner, pal["bg"], pal["sel"], 0.45)
        # 属性面板：左侧一条强调色竖线，表示属于上面那一行
        self.panel = tk.Frame(self.inner, bg=pal["bg"], bd=0, highlightthickness=0)
        self.panel.columnconfigure(1, weight=1)
        tk.Frame(self.panel, width=S(3), bg=pal["accent"]).grid(row=0, column=0, sticky="ns")
        self.panel_body = tk.Frame(self.panel, bg=pal["bg"], bd=0, highlightthickness=0)
        self.panel_body.grid(row=0, column=1, sticky="nsew")
        tk.Frame(self.panel, height=1, bg=pal["border"]).grid(row=1, column=0, columnspan=2, sticky="ew")

    # ------------------------------------------------------------------ 行
    def rebuild(self, items: list[dict]) -> None:
        """items 从上到下：{"id","title","hidden","locked"}。面板不销毁，只摘下再放回。"""
        tab, pal, S = self.tab, self.tab._pal, self.tab.S
        self.panel.grid_remove()
        for ent in self.rows.values():
            ent["frame"].destroy()
        old_tips, self._row_tips = self._row_tips, []
        for t in old_tips:
            try:
                t._hide()
                tab._tips.remove(t)
            except Exception:  # noqa: BLE001
                pass
        self.rows = {}
        self.order = [it["id"] for it in items]
        if not items:
            empty = self.rows.get("__empty__")
            if empty is None:
                lab = tk.Label(self.inner, text="空", bg=pal["bg"], fg=pal["muted"], font=(FONT, 9))
                lab.grid(row=0, column=0, sticky="w", padx=S(10), pady=S(6))
                self.rows["__empty__"] = {"frame": lab}
        for i, it in enumerate(items):
            eid = it["id"]
            hidden = bool(it.get("hidden"))
            fg = pal["muted"] if hidden else pal["fg"]
            fr = tk.Frame(self.inner, bg=pal["bg"], bd=0, highlightthickness=0, cursor="hand2")
            fr.grid(row=2 * i, column=0, sticky="ew")
            fr.columnconfigure(1, weight=1)
            box = tk.Frame(fr, bg="#ffffff", width=S(self.THUMB_W), height=S(self.THUMB_H), bd=0,
                           highlightthickness=1, highlightbackground=pal["border"])
            box.grid(row=0, column=0, padx=(S(6), S(6)), pady=S(2))
            box.pack_propagate(False)
            thumb = tk.Label(box, bg="#ffffff", bd=0)
            thumb.pack(expand=True)
            name = tk.Label(fr, text=it["title"], bg=pal["bg"], fg=fg, font=(FONT, 9), anchor="w", width=1)
            name.grid(row=0, column=1, sticky="ew")
            eye = tk.Label(fr, text="○" if hidden else "●", bg=pal["bg"], fg=fg, font=(FONT, 9), width=3)
            eye.grid(row=0, column=2)
            lock = tk.Label(fr, text="锁" if it.get("locked") else "", bg=pal["bg"], fg=pal["fg"], font=(FONT, 9), width=3)
            lock.grid(row=0, column=3, padx=(0, S(4)))
            ent = {"frame": fr, "box": box, "thumb": thumb, "name": name, "eye": eye, "lock": lock, "index": i,
                   "hidden": hidden, "photo": None}
            self.rows[eid] = ent
            for w in (fr, box, thumb, name):
                w.bind("<Button-1>", lambda e, k=eid: tab._on_layer_click(k, e))
                w.bind("<Double-Button-1>", lambda e, k=eid: tab._on_layer_double(k, e))
            eye.bind("<Button-1>", lambda e, k=eid: tab._on_layer_toggle(k, "hidden"))
            lock.bind("<Button-1>", lambda e, k=eid: tab._on_layer_toggle(k, "locked"))
            for w, text in ((eye, "点击隐藏" if not hidden else "点击显示"),
                            (lock, "点击解锁" if it.get("locked") else "点击锁定（锁定后画布上不能选中 / 拖动）")):
                n0 = len(tab._tips)
                tab._tip(w, text)
                self._row_tips.extend(tab._tips[n0:])
            for w in (fr, box, thumb, name, eye, lock):
                w.bind("<Enter>", lambda _e, k=eid: self._enter(k), add="+")
                w.bind("<Leave>", lambda e, k=eid: self._leave(k, e), add="+")
            self._paint(eid)
        self.scroll.bind_wheel(self.inner)
        self.place_panel()

    def _enter(self, eid: str) -> None:
        if self.hover != eid:
            self.tab._on_layer_hover(eid)

    def _leave(self, eid: str, e) -> None:
        """指针移到同一行的子控件上不算离开。"""
        ent = self.rows.get(eid)
        if ent is None:
            return
        try:
            w = ent["frame"].winfo_containing(e.x_root, e.y_root)
        except Exception:  # noqa: BLE001
            w = None
        while w is not None:
            if w is ent["frame"]:
                return
            w = getattr(w, "master", None)
        if self.hover == eid:
            self.tab._on_layer_hover(None)

    def _paint(self, eid: str) -> None:
        ent = self.rows.get(eid)
        if ent is None or "name" not in ent:
            return
        pal = self.tab._pal
        bg = pal["sel"] if eid in self.selected else self._hover_bg if eid == self.hover else pal["bg"]
        for k in ("frame", "name", "eye", "lock"):
            try:
                ent[k].configure(bg=bg)
            except Exception:  # noqa: BLE001
                pass

    def set_hover(self, eid: str | None) -> None:
        old, self.hover = self.hover, eid
        if old and old != eid:
            self._paint(old)
        if eid:
            self._paint(eid)

    def set_selection(self, ids: list[str]) -> None:
        old = list(self.selected)
        self.selected = [i for i in self.order if i in set(ids)]
        for i in set(old) | set(self.selected):
            self._paint(i)
        self.place_panel()

    # ------------------------------------------------------------------ 属性面板位置
    def place_panel(self) -> None:
        """面板放在第一个选中行（列表里最上面那个）的正下方；没选中就摘下。"""
        first = self.selected[0] if self.selected else None
        ent = self.rows.get(first) if first else None
        if ent is None or "index" not in ent:
            self.panel.grid_remove()
            self.panel_row = None
            return
        self.panel_row = first
        self.panel.grid(row=2 * ent["index"] + 1, column=0, sticky="ew", padx=(self.tab.S(4), 0))
        self.panel.lift()

    def see(self, eid: str | None) -> None:
        """把这一行（选中时连同属性面板的开头）滚进可视区域。"""
        ent = self.rows.get(eid) if eid else None
        if ent is None or "frame" not in ent:
            return
        cv = self.scroll.canvas
        try:
            self.inner.update_idletasks()
            total = max(1, self.inner.winfo_height())
            vh = cv.winfo_height()
            if vh <= 1 or total <= vh:
                return
            y0 = ent["frame"].winfo_y()
            h = ent["frame"].winfo_height()
            top = cv.canvasy(0)
            if y0 < top:
                cv.yview_moveto(y0 / total)
            elif y0 + h > top + vh:
                cv.yview_moveto(min(y0, total - vh) / total if h >= vh else (y0 + h - vh) / total)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 缩略图 / 改名
    def set_thumb(self, eid: str, photo) -> None:
        ent = self.rows.get(eid)
        if ent is None or "thumb" not in ent:
            return
        ent["photo"] = photo
        try:
            ent["thumb"].configure(image=photo or "")
        except Exception:  # noqa: BLE001
            pass

    def begin_rename(self, eid: str, text: str, on_done: Callable[[str, bool], None]):
        """在名称位置放一个输入框；返回输入框（没有这一行返回 None）。"""
        ent = self.rows.get(eid)
        if ent is None or "name" not in ent:
            return None
        var = tk.StringVar(value=text)
        entry = ttk.Entry(ent["frame"], textvariable=var)
        ent["name"].grid_remove()
        entry.grid(row=0, column=1, sticky="ew", pady=self.tab.S(1))
        entry.focus_set()
        entry.select_range(0, "end")

        def done(commit: bool) -> None:
            try:
                val = var.get().strip()
                entry.destroy()
                if "name" in ent:
                    ent["name"].grid()
            except Exception:  # noqa: BLE001
                return
            on_done(val, commit)

        entry.bind("<Return>", lambda _e: done(True))
        entry.bind("<Escape>", lambda _e: done(False))
        entry.bind("<FocusOut>", lambda _e: done(True))
        return entry


class LibraryPanel:
    """组件库：顶部「新建组件 / 新建分组 / 基础元素图标」，下面是分组列表。"""

    def __init__(self, tab, parent):
        self.tab = tab
        pal, S = tab._pal, tab.S
        self.outer = tk.Frame(parent, bg=pal["bg"], bd=0, highlightthickness=0)
        self.collapsed: set[str] = set(tab._ui.get("collapsed") or ())
        self.groups: list[dict] = []
        self.headers: dict[str, dict] = {}     # 分组 id -> {"head","arrow","body","cells","built"}
        self.selected_card: str | None = None
        self._cell_of: dict[str, Any] = {}
        self._sig = None
        self._ver = -1
        self._dirty = True
        self._cols = 0
        self._queue: list[tuple[Any, str]] = []
        self._fill_job = None
        self._drag: dict | None = None
        self._icon_cols = 0
        self._stale = False

        # 整个上半部是一张可滚动的列表：最上面一块「顶部区」（新建按钮 / 基础元素图标），下面是分组
        self.scroll = ScrollFrame(self.outer, pal["bg"])
        self.scroll.outer.pack(fill="both", expand=True)
        self.scroll.canvas.bind("<Configure>", self._on_width, add="+")
        self.scroll.on_scroll = self._schedule_fill
        self.outer.bind("<Map>", lambda _e: self._schedule_fill())
        inner = self.scroll.inner
        inner.columnconfigure(0, weight=1)
        self.head_area = tk.Frame(inner, bg=pal["bg"], bd=0, highlightthickness=0)
        self.head_area.grid(row=0, column=0, sticky="ew")
        ha = self.head_area

        top = tk.Frame(ha, bg=pal["bg"])
        top.pack(fill="x", padx=S(8), pady=(S(8), S(4)))
        top.columnconfigure(0, weight=1, uniform="lib_top")
        top.columnconfigure(1, weight=1, uniform="lib_top")
        self.new_comp_btn = ttk.Button(top, text="＋ 新建组件", command=tab.on_new_component,
                                       style=tab._accent_style, takefocus=False)
        self.new_comp_btn.grid(row=0, column=0, sticky="ew", padx=(0, S(3)), ipady=S(2))
        self.new_group_btn = ttk.Button(top, text="＋ 新建分组", command=self.on_new_group, takefocus=False)
        self.new_group_btn.grid(row=0, column=1, sticky="ew", padx=(S(3), 0), ipady=S(2))
        tab._tip(self.new_comp_btn, "从一块空白画布开始做自己的组件")
        tab._tip(self.new_group_btn, "新建一个自己的分组，用来整理「我的组件」")

        # 基础元素：一排图标，点一下加到画布默认位置
        types = [(t, n) for t, n in tab._safe(lambda: tab.controller.element_types(), [])
                 if t not in ("component", "classic")]
        self.add_btns: dict[str, Any] = {}
        holder = tk.Frame(ha, bg=pal["bg"])
        holder.pack(fill="x", padx=S(6), pady=(0, S(4)))
        self._icon_holder = holder
        for t, n in types:
            self.add_btns[t] = tab._ibtn(holder, tab.type_icon(t), lambda tt=t: tab.on_add_element(tt), f"添加{n}")
        holder.bind("<Configure>", lambda _e: self._layout_icons())
        self._layout_icons(force=True)
        tk.Frame(ha, height=1, bg=pal["border"]).pack(fill="x")
        self.scroll.bind_wheel(ha)
        self.card_menu = tk.Menu(tab.frame, tearoff=0)
        self.group_menu = tk.Menu(tab.frame, tearoff=0)

    # ------------------------------------------------------------------ 基础元素图标
    def _layout_icons(self, force: bool = False) -> None:
        w = self._icon_holder.winfo_width()
        cols = max(3, w // self.tab.S(ICON_COL_W)) if w > 1 else 6
        if cols == self._icon_cols and not force:
            return
        self._icon_cols = cols
        for i, b in enumerate(self.add_btns.values()):
            b.grid(row=i // cols, column=i % cols, padx=self.tab.S(1), pady=self.tab.S(1))

    # ------------------------------------------------------------------ 刷新
    def refresh(self, force: bool = False) -> None:
        """库签名变了才重建；版本没变直接返回。"""
        c = self.tab.controller
        if not force and not self._dirty and c.version == self._ver:
            return
        self._ver = c.version
        self._dirty = False
        groups = self.tab.library_groups()
        sig = tuple((g["id"], g.get("name", ""), bool(g.get("editable")),
                     tuple((k["id"], k.get("name", ""), k.get("w"), k.get("h"), k.get("section"))
                           for k in g.get("cards", ())))
                    for g in groups)
        if sig == self._sig and not force:
            return
        self._sig = sig
        self.groups = groups
        self._rebuild()

    def mark_dirty(self) -> None:
        self._dirty = True

    def reload_prefs(self) -> None:
        """外部配置变了：重新读展开状态（库签名没变就不重建）。"""
        new = set(self.tab._ui.get("collapsed") or ())
        changed = new != self.collapsed
        self.collapsed = new
        self.refresh(force=False)
        if changed:
            for gid in self.headers:
                self._apply_group(gid)

    def on_show(self) -> None:
        """侧栏切回组件库：数据变过的话，这时才重画缩略图。"""
        if self._stale:
            self._stale = False
            self.invalidate_thumbs()

    def mark_stale(self) -> None:
        """实时数据变了：库在眼前就立刻重画缩略图，否则等下次显示再画。"""
        if self.tab.sidebar_page == "library":
            self.invalidate_thumbs()
        else:
            self._stale = True

    def _rebuild(self) -> None:
        tab, pal, S = self.tab, self.tab._pal, self.tab.S
        self._cancel_fill()
        self._queue = []
        self._cell_of = {}
        self.headers = {}
        self._cols = 0
        sf = self.scroll
        for ch in sf.inner.winfo_children():
            if ch is not self.head_area:
                ch.destroy()
        inner = sf.inner
        inner.columnconfigure(0, weight=1)
        for r, g in enumerate(self.groups):
            gid = g["id"]
            head = tk.Frame(inner, bg=pal["bg"], cursor="hand2", bd=0, highlightthickness=0)
            head.grid(row=2 * r + 1, column=0, sticky="ew", padx=S(4), pady=(S(4), 0))
            head.columnconfigure(1, weight=1)
            arrow = tk.Label(head, text="", bg=pal["bg"], fg=pal["fg"], font=(FONT, 9, "bold"), width=2)
            arrow.grid(row=0, column=0, sticky="w")
            name = tk.Label(head, text=str(g.get("name", gid)), bg=pal["bg"], fg=pal["fg"], font=(FONT, 9, "bold"),
                            anchor="w")
            name.grid(row=0, column=1, sticky="w")
            cnt = tk.Label(head, text=str(len(g.get("cards", ()))), bg=pal["bg"], fg=pal["muted"], font=(FONT, 8))
            cnt.grid(row=0, column=2, sticky="e", padx=(0, S(6)))
            for w in (head, arrow, name, cnt):
                w.bind("<Button-1>", lambda _e, i=gid: self.toggle(i))
                w.bind("<Button-3>", lambda e, gg=g: self._group_popup(e, gg))
            body = tk.Frame(inner, bg=pal["bg"], bd=0, highlightthickness=0)
            self.headers[gid] = {"head": head, "arrow": arrow, "body": body, "cells": [], "built": False,
                                 "row": 2 * r + 2}
            self._apply_group(gid)
        sf.bind_wheel(inner)

    # ------------------------------------------------------------------ 分组展开 / 收起
    def is_expanded(self, gid: str) -> bool:
        return gid not in self.collapsed

    def toggle(self, gid: str) -> None:
        if gid not in self.headers:
            return
        if gid in self.collapsed:
            self.collapsed.discard(gid)
        else:
            self.collapsed.add(gid)
        self._apply_group(gid)
        self.tab._save_ui(collapsed=sorted(self.collapsed))

    def expand(self, gid: str) -> None:
        if gid in self.collapsed:
            self.toggle(gid)

    def _apply_group(self, gid: str) -> None:
        ent = self.headers.get(gid)
        if ent is None:
            return
        expanded = self.is_expanded(gid)
        ent["arrow"].configure(text="▾" if expanded else "▸")
        if expanded:
            if not ent["built"]:
                self._build_body(gid)
            ent["body"].grid(row=ent["row"], column=0, sticky="ew", padx=self.tab.S(4))
        else:
            ent["body"].grid_remove()

    def _group(self, gid: str) -> dict | None:
        return next((g for g in self.groups if g["id"] == gid), None)

    # ------------------------------------------------------------------ 缩略图网格
    def _build_body(self, gid: str) -> None:
        tab, pal, S = self.tab, self.tab._pal, self.tab.S
        ent, g = self.headers[gid], self._group(gid)
        ent["built"] = True
        body = ent["body"]
        cards = list(g.get("cards", ())) if g else []
        if not cards:
            tk.Label(body, text="空", bg=pal["bg"], fg=pal["muted"], font=(FONT, 8)).grid(
                row=0, column=0, sticky="w", padx=S(8), pady=S(2))
            return
        max_h = S(52)
        ent["items"] = []                 # 版面顺序：("section", 小标题控件) / ("cell", 卡片格)
        last_sec = None
        for card in cards:
            cid = card["id"]
            sec = card.get("section") or None
            if sec and sec != last_sec:
                sl = tk.Label(body, text=str(sec), bg=pal["bg"], fg=pal["muted"], font=(FONT, 8, "bold"), anchor="w")
                ent["items"].append(("section", sl))
            last_sec = sec or last_sec
            cell = tk.Frame(body, bg=pal["bg"], bd=0, highlightthickness=1, highlightbackground=pal["border"],
                            cursor="hand2")
            box = tk.Frame(cell, bg="#ffffff", height=max_h + S(8))
            box.pack(fill="x", padx=S(3), pady=(S(3), 0))
            box.pack_propagate(False)
            img = tk.Label(box, bg="#ffffff", bd=0)
            img.pack(expand=True)
            tk.Label(cell, text=str(card.get("name", "")), bg=pal["bg"], fg=pal["fg"], font=(FONT, 9), anchor="w").pack(
                fill="x", padx=S(5))
            sub = f"{card.get('w', '')}×{card.get('h', '')}"
            tk.Label(cell, text=sub, bg=pal["bg"], fg=pal["muted"], font=(FONT, 8), anchor="w").pack(
                fill="x", padx=S(5), pady=(0, S(3)))
            for w in (cell, *_walk_widgets(cell)):
                w.bind("<ButtonPress-1>", lambda e, k=card: self._press(e, k))
                w.bind("<B1-Motion>", self._motion)
                w.bind("<ButtonRelease-1>", self._release)
                w.bind("<Double-Button-1>", lambda e, k=card: self._double(k))
                w.bind("<Button-3>", lambda e, k=card, gg=gid: self._card_popup(e, k, gg))
                w.bind("<Enter>", lambda _e, i=cid: self._paint_cell(i, hover=True), add="+")
                w.bind("<Leave>", lambda _e, i=cid: self._paint_cell(i), add="+")
            ent["cells"].append((cid, cell))
            ent["items"].append(("cell", cell))
            self._cell_of[cid] = cell
            self._queue.append((img, cid))
            self._paint_cell(cid)
        self._layout_body(ent, force=True)
        self.scroll.bind_wheel(body)
        self._schedule_fill()

    def _paint_cell(self, cid: str, hover: bool = False) -> None:
        cell = self._cell_of.get(cid)
        if cell is None:
            return
        pal = self.tab._pal
        on = hover or cid == self.selected_card
        try:
            cell.configure(highlightbackground=pal["accent"] if on else pal["border"])
        except Exception:  # noqa: BLE001
            pass

    def select_card(self, cid: str | None) -> None:
        old = self.selected_card
        self.selected_card = cid
        if old:
            self._paint_cell(old)
        if cid:
            self._paint_cell(cid)

    def _cols_now(self) -> int:
        w = self.scroll.canvas.winfo_width()
        return max(1, (w - self.tab.S(16)) // self.tab.S(CARD_COL_W)) if w > 1 else 2

    def _on_width(self, _e=None) -> None:
        self._schedule_fill()
        cols = self._cols_now()
        if cols == self._cols:
            return
        self._cols = cols
        for ent in self.headers.values():
            if ent["built"]:
                self._layout_body(ent, force=True)

    def _layout_body(self, ent: dict, force: bool = False) -> None:
        cols = self._cols = self._cols_now()
        body, S = ent["body"], self.tab.S
        for i in range(max(cols, 8)):
            body.columnconfigure(i, weight=1 if i < cols else 0, uniform="cards" if i < cols else "")
        row = col = 0
        for kind, w in ent.get("items") or [("cell", c) for _i, c in ent["cells"]]:
            if kind == "section":
                if col:
                    row, col = row + 1, 0
                w.grid(row=row, column=0, columnspan=cols, sticky="ew", padx=S(6), pady=(S(4), 0))
                row += 1
                continue
            w.grid(row=row, column=col, sticky="nsew", padx=S(3), pady=S(3))
            col += 1
            if col >= cols:
                row, col = row + 1, 0

    def _thumb(self, cid: str):
        tab = self.tab
        ph = tab._thumbs.get(cid)
        if ph is None:
            from PIL import ImageTk
            S = tab.S
            try:
                im = tab.controller.card_preview(cid, scale=2).convert("RGB")
                im.thumbnail((S(CARD_COL_W - 14), S(52)), Image.LANCZOS)
                ph = ImageTk.PhotoImage(im, master=tab.frame)
            except Exception:  # noqa: BLE001
                log.debug("card preview failed", exc_info=True)
                ph = ""
            tab._thumbs[cid] = ph
        return ph

    def _schedule_fill(self) -> None:
        if self._fill_job is None and self._queue and not self.tab._closed:
            self._fill_job = self.tab.frame.after(1, self._fill_step)

    def _visible(self, label) -> bool:
        """缩略图所在的格子在（或接近）可视区域内；侧栏没显示（比如在别的标签页）时一个都不生成。"""
        cv = self.scroll.canvas
        if not cv.winfo_ismapped():
            return False
        vh = cv.winfo_height()
        if vh <= 1:
            return True
        try:
            top = cv.canvasy(0)
            y = label.winfo_rooty() - self.scroll.inner.winfo_rooty()
            return top - vh // 2 <= y <= top + vh + vh // 2
        except Exception:  # noqa: BLE001
            return True

    def _fill_step(self) -> None:
        """每个空闲回合只给可视区域内的格子生成缩略图（最多 THUMB_BATCH 张）；滚动 / 展开时再继续。"""
        self._fill_job = None
        done = 0
        for i in range(len(self._queue)):
            if done >= THUMB_BATCH:
                break
            if self._visible(self._queue[i - done][0]):
                self._queue_pop(i - done)
                done += 1
        if done and self._queue:
            self._schedule_fill()

    def _queue_pop(self, i: int) -> None:
        label, cid = self._queue.pop(i)
        self._fill(label, cid)

    def _fill(self, label, cid: str) -> None:
        try:
            ph = self._thumb(cid)
            if ph:
                label.configure(image=ph)
        except Exception:  # noqa: BLE001  # 控件已被重建销毁
            pass

    def fill_now(self) -> None:
        """立刻生成所有等待中的缩略图（测试 / 导出用）。"""
        self._cancel_fill()
        while self._queue:
            self._queue_pop(0)

    def invalidate_thumbs(self, user_only: bool = False) -> None:
        """丢掉缩略图缓存（user_only：只丢用户卡片的），已建好的格子重新排队生成。"""
        tab = self.tab
        mine = {k["id"] for g in self.groups for k in g.get("cards", ()) if not k.get("builtin")}
        for cid in list(tab._thumbs):
            if not user_only or cid in mine:
                tab._thumbs.pop(cid, None)
        self._queue = []
        for ent in self.headers.values():
            if not ent["built"]:
                continue
            for cid, cell in ent["cells"]:
                if user_only and cid not in mine:
                    continue
                lab = next((w for w in _walk_widgets(cell) if w.winfo_class() == "Label"), None)
                if lab is not None:
                    self._queue.append((lab, cid))
        self._schedule_fill()

    def _cancel_fill(self) -> None:
        if self._fill_job is not None:
            try:
                self.tab.frame.after_cancel(self._fill_job)
            except Exception:  # noqa: BLE001
                pass
            self._fill_job = None

    def cancel_jobs(self) -> None:
        self._cancel_fill()

    # ------------------------------------------------------------------ 拖到画布
    def _press(self, e, card: dict) -> None:
        self.select_card(card["id"])
        self._drag = {"card": card, "x": e.x_root, "y": e.y_root, "active": False}

    def _motion(self, e) -> None:
        d = self._drag
        if not d:
            return
        if not d["active"]:
            if abs(e.x_root - d["x"]) + abs(e.y_root - d["y"]) < DRAG_START_PX:
                return
            d["active"] = True
        self.tab.update_drop_preview(d["card"], e.x_root, e.y_root)

    def _release(self, e) -> None:
        d, self._drag = self._drag, None
        self.tab.hide_drop_preview()
        if not d or not d["active"]:
            return  # 单击只是选中高亮；在侧栏内松手不插入
        self.tab.drop_card(d["card"], e.x_root, e.y_root)

    def cancel_drag(self) -> bool:
        was = self._drag is not None and self._drag["active"]
        self._drag = None
        self.tab.hide_drop_preview()
        return was

    @property
    def dragging(self) -> bool:
        return self._drag is not None and self._drag["active"]

    def _double(self, card: dict) -> None:
        self._drag = None
        self.tab.hide_drop_preview()
        self.tab.on_insert_card(card["id"])

    # ------------------------------------------------------------------ 右键菜单
    def build_card_menu(self, card: dict, gid: str) -> "tk.Menu":
        tab = self.tab
        cid = card["id"]
        m = self.card_menu
        m.delete(0, "end")
        for ch in m.winfo_children():
            ch.destroy()
        user = not card.get("builtin")
        m.add_command(label="插入到画布", command=lambda: tab.on_insert_card(cid))
        can_edit = user and tab._can_edit_components() and not tab._editing
        m.add_command(label="编辑", command=lambda: tab.on_edit_card(cid), state="normal" if can_edit else "disabled")
        if not user:
            m.add_command(label="复制到我的组件", command=lambda: self.copy_to_mine(cid))
        else:
            sub = tk.Menu(m, tearoff=0)
            for g in self.groups:
                if g.get("editable") and g["id"] != gid:
                    sub.add_command(label=str(g.get("name", g["id"])), command=lambda i=g["id"]: self.move_card(cid, i))
            m.add_cascade(label="移动到分组", menu=sub, state="normal" if sub.index("end") is not None else "disabled")
            m.add_separator()
            m.add_command(label="删除", command=lambda: self.delete_card(cid))
        return m

    def _card_popup(self, e, card: dict, gid: str) -> None:
        m = self.build_card_menu(card, gid)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def build_group_menu(self, g: dict) -> "tk.Menu":
        m = self.group_menu
        m.delete(0, "end")
        gid = g["id"]
        editable = bool(g.get("editable"))
        m.add_command(label="新建分组…", command=self.on_new_group)
        m.add_command(label="重命名…", command=lambda: self.on_rename_group(gid), state="normal" if editable else "disabled")
        m.add_command(label="删除分组", command=lambda: self.on_delete_group(gid),
                      state="normal" if editable and gid != "mine" else "disabled")
        return m

    def _group_popup(self, e, g: dict) -> None:
        m = self.build_group_menu(g)
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    # ------------------------------------------------------------------ 库操作（全部交给 controller）
    def _api(self, name: str):
        fn = getattr(self.tab.controller, name, None)
        if not callable(fn):
            self.tab.set_status("当前版本还不支持这个操作")
            return None
        return fn

    def _after_change(self) -> None:
        """库变了（分组 / 卡片）：标脏后让界面刷新，库签名变了才重建。"""
        self._dirty = True
        self.tab.refresh()

    def on_new_group(self) -> None:
        fn = self._api("create_group")
        name = self.tab._ask_text("新建分组", "新分组") if fn else ""
        if fn and name:
            self.collapsed.discard(fn(name))  # 新分组默认展开
            self._after_change()
            self.tab.set_status(f"已新建分组「{name}」")

    def on_rename_group(self, gid: str) -> None:
        fn = self._api("rename_group")
        g = self._group(gid)
        name = self.tab._ask_text("重命名分组", str((g or {}).get("name", ""))) if fn and g else ""
        if fn and name and fn(gid, name):
            self._after_change()

    def on_delete_group(self, gid: str) -> None:
        fn = self._api("delete_group")
        g = self._group(gid)
        if not fn or not g:
            return
        if self.tab._confirm("删除分组", f"删除分组「{g.get('name', '')}」？其中的组件会移回「我的组件」。"):
            if fn(gid):
                self.collapsed.discard(gid)
                self._after_change()

    def move_card(self, cid: str, gid: str) -> None:
        fn = self._api("move_card")
        if fn and fn(cid, gid):
            self.collapsed.discard(gid)
            self._after_change()

    def copy_to_mine(self, cid: str) -> None:
        fn = self._api("copy_card_to_mine")
        if not fn:
            return
        new = fn(cid, "mine")
        if new:
            self.collapsed.discard("mine")
            self._after_change()
            self.tab.set_status("已复制到「我的组件」，可以右键编辑")

    def delete_card(self, cid: str) -> None:
        if self.tab.controller.delete_card(cid):
            self.tab._thumbs.pop(cid, None)
            if self.selected_card == cid:
                self.selected_card = None
        self._after_change()

