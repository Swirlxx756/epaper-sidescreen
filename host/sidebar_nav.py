#!/usr/bin/env python3
"""左侧栏导航部件（纯 Tk，不依赖 gui）：IconButton / NavTile / TileAccordion / SidebarShell。

- IconButton：Canvas 画线图标（‹ › ⋯ ≡），悬停圆角底色
- NavTile / TileAccordion：扁平大块列表（手风琴），选中块左边 4px 强调色条 + 浅底；整体可滚动，
  滚轮在内部任何控件（包括之后才加进去的）上都转发到这里
- SidebarShell：顶栏（标题 + 收起按钮）+ 内容区 + 44px 收起竖条（展开按钮 + 图标列）
"""
from __future__ import annotations

from typing import Callable

try:  # tkinter 不可用时（无显示环境）模块仍可导入
    import tkinter as tk
    from tkinter import ttk
except Exception:  # noqa: BLE001  # pragma: no cover
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]

RAIL_W = 44          # 收起竖条宽（96 DPI 逻辑像素）
HEADER_H = 44        # 顶栏高
BTN = 28             # 顶栏按钮边长
TILE_H = 52          # 块高度
BAR_W = 4            # 选中块左边条宽
ICONS = ("chevron_left", "chevron_right", "more", "menu")
_SELF_SCROLL = ("Text", "Listbox", "Treeview")   # 自己会滚的控件：不抢它们的滚轮


def _mix(w, c1: str, c2: str, t: float) -> str:
    """c1 和 c2 按 t 混色（0 = c1，1 = c2）；解析失败返回 c2。"""
    try:
        a, b = w.winfo_rgb(c1), w.winfo_rgb(c2)
        return "#%02x%02x%02x" % tuple(int((x + (y - x) * t) / 257) for x, y in zip(a, b))
    except Exception:  # noqa: BLE001
        return c2


def _is_dark(w, c: str) -> bool:
    try:
        r, g, b = (v / 257 for v in w.winfo_rgb(c))
        return (0.299 * r + 0.587 * g + 0.114 * b) < 128
    except Exception:  # noqa: BLE001
        return False


def accent_of(w, colors: dict) -> str:
    return colors.get("accent") or ("#4cc2ff" if _is_dark(w, colors["bg"]) else "#0078d4")


def _round_rect(cv, x0, y0, x1, y1, r, **kw):
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1,
           x0 + r, y1, x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return cv.create_polygon(pts, smooth=True, **kw)


class _Tip:
    """极简悬停提示。"""

    def __init__(self, widget, text: str, colors: dict):
        self.w, self.text, self.c = widget, text, colors
        self.win = None
        self.job = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _enter(self, _e=None):
        self._hide()
        self.job = self.w.after(450, self._show)

    def _show(self):
        self.job = None
        try:
            x, y = self.w.winfo_pointerxy()
            self.win = tk.Toplevel(self.w)
            self.win.wm_overrideredirect(True)
            self.win.wm_geometry(f"+{x + 14}+{y + 18}")
            tk.Label(self.win, text=self.text, bg=self.c["field"], fg=self.c["fg"], bd=0, padx=8, pady=3,
                     highlightthickness=1, highlightbackground=self.c["border"],
                     font=("Microsoft YaHei UI", 9)).pack()
        except Exception:  # noqa: BLE001
            self.win = None

    def _hide(self, _e=None):
        if self.job is not None:
            try:
                self.w.after_cancel(self.job)
            except Exception:  # noqa: BLE001
                pass
            self.job = None
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self.win = None


# ---------------------------------------------------------------------------- IconButton
class IconButton:
    """Canvas 画线条图标的方形按钮；size 是像素（调用方传已按 DPI 缩放的值）。"""

    def __init__(self, parent, icon: str, command: Callable[[], None] | None, *, colors: dict, size: int = 28,
                 tooltip: str | None = None):
        self.colors = colors
        self.size = size
        self._icon = icon
        self._cmd = command
        self._hover = False
        self._down = False
        self.widget = tk.Canvas(parent, width=size, height=size, bg=colors["bg"], bd=0, highlightthickness=0,
                                cursor="hand2")
        w = self.widget
        w.bind("<Enter>", lambda _e: self._set(hover=True))
        w.bind("<Leave>", lambda _e: self._set(hover=False, down=False))
        w.bind("<ButtonPress-1>", lambda _e: self._set(down=True))
        w.bind("<ButtonRelease-1>", self._release)
        if tooltip:
            self.tip = _Tip(w, tooltip, colors)
        self._draw()

    def set_icon(self, icon: str) -> None:
        self._icon = icon
        self._draw()

    def invoke(self) -> None:
        if self._cmd:
            self._cmd()

    def _set(self, hover=None, down=None) -> None:
        if hover is not None:
            self._hover = hover
        if down is not None:
            self._down = down
        self._draw()

    def _release(self, e) -> None:
        was = self._down
        self._down = False
        self._draw()
        if was and 0 <= e.x < self.size and 0 <= e.y < self.size:
            self.invoke()

    def _draw(self) -> None:
        cv, s, c = self.widget, self.size, self.colors
        cv.delete("all")
        if self._hover:
            fill = _mix(cv, c["sel"], c["fg"], 0.10) if self._down else c["sel"]
            _round_rect(cv, 1, 1, s - 1, s - 1, max(4, s * 0.28), fill=fill, outline="")
        lw = max(2, round(s * 0.075))
        fg = c["fg"]
        pts = {"chevron_left": [(0.60, 0.28), (0.40, 0.50), (0.60, 0.72)],
               "chevron_right": [(0.40, 0.28), (0.60, 0.50), (0.40, 0.72)]}.get(self._icon)
        if pts:
            cv.create_line(*[v * s for p in pts for v in p], fill=fg, width=lw, capstyle="round", joinstyle="round")
        elif self._icon == "more":
            r = max(1.6, s * 0.058)
            for fx in (0.27, 0.5, 0.73):
                cv.create_oval(fx * s - r, 0.5 * s - r, fx * s + r, 0.5 * s + r, fill=fg, outline="")
        elif self._icon == "menu":
            for fy in (0.33, 0.5, 0.67):
                cv.create_line(0.28 * s, fy * s, 0.72 * s, fy * s, fill=fg, width=lw, capstyle="round")


# ---------------------------------------------------------------------------- NavTile
class NavTile:
    """一个大块：header（整行可点）+ body（展开内容放这里）。由 TileAccordion.add_tile 创建。"""

    def __init__(self, acc: "TileAccordion", key: str, title: str, icon: str, subtitle: str, selectable: bool):
        self.key = key
        self.selectable = selectable
        self._acc = acc
        self._selected = False
        self._expanded = False
        self._hover = False
        c, f, S = acc.colors, acc.fonts, acc.S
        self._accent = accent_of(acc.inner, c)
        self._muted_icon = _mix(acc.inner, c["fg"], c["bg"], 0.25)
        self._hover_bg = _mix(acc.inner, c["bg"], c["sel"], 0.55)
        self._sel_hover_bg = _mix(acc.inner, c["sel"], c["fg"], 0.05)
        self.frame = tk.Frame(acc.inner, bg=c["bg"], bd=0, highlightthickness=0)
        self.header = tk.Frame(self.frame, bg=c["bg"], height=S(TILE_H), bd=0, highlightthickness=0, cursor="hand2")
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self.bar = tk.Frame(self.header, bg=c["bg"], width=S(BAR_W), bd=0, highlightthickness=0)
        self.bar.pack(side="left", fill="y")
        box = tk.Frame(self.header, bg=c["bg"], width=S(44), bd=0, highlightthickness=0)
        box.pack(side="left", fill="y")
        box.pack_propagate(False)
        self.icon = tk.Label(box, text=icon, bg=c["bg"], fg=self._muted_icon, font=f["icon"], bd=0)
        self.icon.pack(expand=True)
        self._cs = S(14)
        self.chev = tk.Canvas(self.header, width=self._cs, height=self._cs, bg=c["bg"], bd=0, highlightthickness=0)
        self.chev.pack(side="right", padx=(S(4), S(14)))
        text = tk.Frame(self.header, bg=c["bg"], bd=0, highlightthickness=0)
        text.pack(side="left", fill="both", expand=True)
        mid = tk.Frame(text, bg=c["bg"], bd=0, highlightthickness=0)
        mid.pack(expand=True, anchor="w")
        self.title = tk.Label(mid, text=title, bg=c["bg"], fg=c["fg"], font=f["title"], bd=0, anchor="w")
        self.title.pack(anchor="w")
        self.sub = tk.Label(mid, text="", bg=c["bg"], fg=c["muted"], font=f["sub"], bd=0, anchor="w")
        self._text_parts = (text, mid)
        self._bg_widgets = (self.header, box, self.icon, self.chev, text, mid, self.title, self.sub)
        self.body = tk.Frame(self.frame, bg=c["bg"], bd=0, highlightthickness=0)
        for w in (self.header, box, self.icon, self.chev, text, mid, self.title, self.sub):
            w.bind("<Button-1>", lambda _e: acc.click(self.key))
            w.bind("<Enter>", lambda _e: self._hover_check(), add="+")
            w.bind("<Leave>", lambda _e: self.frame.after_idle(self._hover_check), add="+")
        self.set_subtitle(subtitle)
        self._paint()

    # -- 状态 ----------------------------------------------------------------
    @property
    def selected(self) -> bool:
        return self._selected

    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_subtitle(self, text: str) -> None:
        text = text or ""
        self.sub.configure(text=text)
        if text:
            self.sub.pack(anchor="w", pady=(1, 0))
        else:
            self.sub.pack_forget()

    def _set_selected(self, on: bool) -> None:
        if on != self._selected:
            self._selected = on
            self._paint()

    def _set_expanded(self, on: bool) -> None:
        if on == self._expanded:
            return
        self._expanded = on
        if on:
            S = self._acc.S
            self.body.pack(fill="x", padx=(S(18), S(14)), pady=(S(2), S(10)))
        else:
            self.body.pack_forget()
        self._paint()

    def _hover_check(self) -> None:
        try:
            px, py = self.header.winfo_pointerxy()
            x0, y0 = self.header.winfo_rootx(), self.header.winfo_rooty()
            over = x0 <= px < x0 + self.header.winfo_width() and y0 <= py < y0 + self.header.winfo_height()
            over = over and self.header.winfo_containing(px, py) is not None
        except Exception:  # noqa: BLE001
            return
        if over != self._hover:
            self._hover = over
            self._paint()

    def _draw_chev(self, fg: str) -> None:
        """▾ / ▸：画线条，任意缩放都清晰。"""
        cv, s = self.chev, self._cs
        cv.delete("all")
        pts = ((0.22, 0.36), (0.5, 0.64), (0.78, 0.36)) if self._expanded else ((0.36, 0.22), (0.64, 0.5), (0.36, 0.78))
        cv.create_line(*[v * s for p in pts for v in p], fill=fg, width=max(2, round(s * 0.14)),
                       capstyle="round", joinstyle="round")

    def _paint(self) -> None:
        c = self._acc.colors
        bg = (self._sel_hover_bg if self._hover else c["sel"]) if self._selected else \
            (self._hover_bg if self._hover else c["bg"])
        try:
            for w in self._bg_widgets:
                w.configure(bg=bg)
            self.bar.configure(bg=self._accent if self._selected else bg)
            self.icon.configure(fg=self._accent if self._selected else self._muted_icon)
            self._draw_chev(c["fg"] if self._expanded else c["muted"])
        except tk.TclError:  # 控件已销毁
            pass


# ---------------------------------------------------------------------------- TileAccordion
class TileAccordion:
    """可滚动的大块列表（手风琴：同一时间只展开一块）。"""

    def __init__(self, parent, *, colors: dict, fonts: dict, scale=lambda v: v):
        self.colors, self.fonts, self.S = colors, fonts, scale
        self.tiles: dict[str, NavTile] = {}
        self.on_select: Callable[[str], None] | None = None
        self.on_expand: Callable[[str | None], None] | None = None
        self.selected: str | None = None
        self.expanded: str | None = None
        bg = colors["bg"]
        self.frame = tk.Frame(parent, bg=bg, bd=0, highlightthickness=0)
        self.frame.rowconfigure(0, weight=1)
        self.frame.columnconfigure(0, weight=1)
        self._canvas = tk.Canvas(self.frame, bg=bg, bd=0, highlightthickness=0, yscrollincrement=scale(18))
        self._vsb = ttk.Scrollbar(self.frame, orient="vertical", command=self._canvas.yview)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self._canvas.configure(yscrollcommand=self._on_yview)
        self.inner = tk.Frame(self._canvas, bg=bg, bd=0, highlightthickness=0)
        self._win = self._canvas.create_window(0, 0, window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", self._on_inner)
        self._canvas.bind("<Configure>", self._on_canvas)
        # 滚轮：给本控件内所有（含之后新增的）控件的 bindtags 最前面加一个专用 tag；指针一进入控件就补上
        self._tag = f"NavWheel{id(self)}"
        self.frame.bind_class(self._tag, "<MouseWheel>", self._on_wheel)
        self.frame.bind_all("<Enter>", self._tag_on_enter, add="+")

    # -- 滚动 ----------------------------------------------------------------
    def _on_yview(self, first, last) -> None:
        self._vsb.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            self._vsb.grid_remove()
        else:
            self._vsb.grid(row=0, column=1, sticky="ns")

    def _on_inner(self, _e=None) -> None:
        self._canvas.configure(scrollregion=(0, 0, self.inner.winfo_reqwidth(), self.inner.winfo_reqheight()))

    def _on_canvas(self, e) -> None:
        self._canvas.itemconfigure(self._win, width=e.width)

    def _overflows(self) -> bool:
        first, last = self._canvas.yview()
        return not (first <= 0.0 and last >= 1.0)

    def _on_wheel(self, e):
        if self._overflows():
            step = -1 if e.delta > 0 else 1
            n = max(1, abs(int(e.delta)) // 120)
            self._canvas.yview_scroll(step * n * 2, "units")
        return "break"

    def _tag_on_enter(self, e) -> None:
        w = e.widget
        try:
            if isinstance(w, str):
                w = self.frame.nametowidget(w)
            path, root = str(w), str(self.frame)
            if path != root and not path.startswith(root + "."):
                return
            if w.winfo_toplevel() is not self.frame.winfo_toplevel() or w.winfo_class() in _SELF_SCROLL:
                return
            tags = w.bindtags()
            if self._tag not in tags:
                w.bindtags((self._tag,) + tuple(tags))
        except Exception:  # noqa: BLE001
            pass

    def _see(self, tile: NavTile) -> None:
        """把块（展开后连同内容开头）滚进可视区域。"""
        try:
            self.inner.update_idletasks()
            cv = self._canvas
            total = max(1, self.inner.winfo_reqheight())
            vh = cv.winfo_height()
            if vh <= 1 or total <= vh:
                return
            y0, h = tile.frame.winfo_y(), tile.frame.winfo_reqheight()
            top = cv.canvasy(0)
            if y0 < top or h >= vh:
                cv.yview_moveto(min(y0, total - vh) / total)
            elif y0 + h > top + vh:
                cv.yview_moveto((y0 + h - vh) / total)
        except Exception:  # noqa: BLE001
            pass

    # -- 内容 ----------------------------------------------------------------
    def add_tile(self, key: str, title: str, icon: str, subtitle: str = "", selectable: bool = True) -> NavTile:
        tile = NavTile(self, key, title, icon, subtitle, selectable)
        tile.frame.pack(fill="x", pady=(0, self.S(2)))
        self.tiles[key] = tile
        return tile

    def add_separator(self) -> None:
        S = self.S
        tk.Frame(self.inner, height=1, bg=self.colors["border"], bd=0, highlightthickness=0).pack(
            fill="x", padx=S(14), pady=(S(6), S(8)))

    def select(self, key: str | None) -> None:
        self.selected = key if key in self.tiles else None
        for k, t in self.tiles.items():
            t._set_selected(k == self.selected)

    def expand(self, key: str | None) -> None:
        self.expanded = key if key in self.tiles else None
        for k, t in self.tiles.items():
            t._set_expanded(k == self.expanded)
        if self.expanded:
            self.frame.after_idle(lambda k=self.expanded: self.tiles.get(k) and self._see(self.tiles[k]))
        if self.on_expand:
            self.on_expand(self.expanded)

    def click(self, key: str) -> None:
        tile = self.tiles.get(key)
        if tile is None:
            return
        if tile.selectable:
            self.select(key)
            if self.on_select:
                self.on_select(key)
        self.expand(None if self.expanded == key else key)


# ---------------------------------------------------------------------------- SidebarShell
class _RailButton:
    """收起竖条里的页面图标按钮（Canvas 画字形，悬停 / 选中圆角底色）。"""

    def __init__(self, parent, glyph: str, command, colors: dict, font, size: int, tooltip: str):
        self.colors, self.size, self.glyph, self.font = colors, size, glyph, font
        self.cmd = command
        self.hover = False
        self.selected = False
        self.widget = tk.Canvas(parent, width=size, height=size, bg=colors["bg"], bd=0, highlightthickness=0,
                                cursor="hand2")
        self.widget.bind("<Enter>", lambda _e: self._set(hover=True))
        self.widget.bind("<Leave>", lambda _e: self._set(hover=False))
        self.widget.bind("<ButtonRelease-1>", lambda e: self.cmd() if 0 <= e.x < size and 0 <= e.y < size else None)
        if tooltip:
            self.tip = _Tip(self.widget, tooltip, colors)
        self._accent = accent_of(self.widget, colors)
        self._draw()

    def _set(self, hover=None, selected=None) -> None:
        if hover is not None:
            self.hover = hover
        if selected is not None:
            self.selected = selected
        self._draw()

    def _draw(self) -> None:
        cv, s, c = self.widget, self.size, self.colors
        cv.delete("all")
        if self.selected or self.hover:
            _round_rect(cv, 1, 1, s - 1, s - 1, max(4, s * 0.25), fill=c["sel"], outline="")
        if self.selected:
            cv.create_line(1, s * 0.28, 1, s * 0.72, fill=self._accent, width=3, capstyle="round")
        cv.create_text(s / 2, s / 2, text=self.glyph, font=self.font,
                       fill=self._accent if self.selected else c["fg"])


class SidebarShell:
    """顶栏（标题 + 收起按钮）+ 内容区；收起时只剩 44px 竖条（展开按钮 + 页面图标列）。"""

    def __init__(self, parent, *, colors: dict, fonts: dict, scale=lambda v: v, title: str = "墨水屏副屏",
                 width: int = 320):
        self.colors, self.fonts, self.S = colors, fonts, scale
        self.width = width
        self.collapsed = False
        self.on_toggle: Callable[[bool], None] | None = None
        self.on_rail_click: Callable[[str], None] | None = None
        self._rail_btns: dict[str, _RailButton] = {}
        c, S = colors, scale
        self.frame = tk.Frame(parent, bg=c["bg"], bd=0, highlightthickness=0, width=S(width), height=1)
        self.frame.pack_propagate(False)
        self.border = tk.Frame(self.frame, bg=c["border"], width=1, bd=0, highlightthickness=0)
        self.border.pack(side="right", fill="y")

        # 展开态：顶栏 + 内容
        self.main = tk.Frame(self.frame, bg=c["bg"], bd=0, highlightthickness=0)
        self.header = tk.Frame(self.main, bg=c["bg"], height=S(HEADER_H), bd=0, highlightthickness=0)
        self.header.pack(fill="x")
        self.header.pack_propagate(False)
        self.title_label = tk.Label(self.header, text=title, bg=c["bg"], fg=c["fg"], font=fonts["title"], bd=0,
                                    anchor="w")
        self.title_label.place(x=S(16), rely=0.5, anchor="w")
        self.collapse_btn = IconButton(self.header, "chevron_left", self._on_collapse, colors=c, size=S(BTN),
                                       tooltip="收起侧栏")
        self.collapse_btn.widget.place(relx=1.0, x=-S(8), y=S(8), anchor="ne")
        self.body = tk.Frame(self.main, bg=c["bg"], bd=0, highlightthickness=0)
        self.body.pack(fill="both", expand=True)

        # 收起态：竖条
        self.rail = tk.Frame(self.frame, bg=c["bg"], bd=0, highlightthickness=0)
        self.expand_btn = IconButton(self.rail, "chevron_right", self._on_expand, colors=c, size=S(BTN),
                                     tooltip="展开侧栏")
        self.expand_btn.widget.pack(side="top", pady=(S(8), S(8)))

        self.main.pack(side="left", fill="both", expand=True)

    # -- 回调 ----------------------------------------------------------------
    def _on_collapse(self) -> None:
        self.set_collapsed(True)
        if self.on_toggle:
            self.on_toggle(True)

    def _on_expand(self) -> None:
        self.set_collapsed(False)
        if self.on_toggle:
            self.on_toggle(False)

    # -- 接口 ----------------------------------------------------------------
    def set_title(self, text: str) -> None:
        self.title_label.configure(text=text)

    def set_content(self, widget) -> None:
        for ch in self.body.winfo_children():
            if ch is widget:
                continue
            m = ch.winfo_manager()
            if m == "grid":
                ch.grid_remove()
            elif m == "pack":
                ch.pack_forget()
            elif m == "place":
                ch.place_forget()
        if widget.winfo_manager() == "grid":
            widget.grid_forget()
        widget.pack(fill="both", expand=True)

    def set_width(self, width: int) -> None:
        """展开时的宽度（96 DPI 像素）；收起时不变，下次展开生效。"""
        self.width = int(width)
        if not self.collapsed:
            self.frame.configure(width=self.S(self.width))

    def set_collapsed(self, collapsed: bool) -> None:
        self.collapsed = bool(collapsed)
        S = self.S
        self.frame.configure(width=S(RAIL_W) if self.collapsed else S(self.width))
        if self.collapsed:
            self.main.pack_forget()
            self.rail.pack(side="left", fill="both", expand=True)
        else:
            self.rail.pack_forget()
            self.main.pack(side="left", fill="both", expand=True)

    def rail_add(self, key: str, glyph: str, tooltip: str = "") -> None:
        if key in self._rail_btns:
            return
        S = self.S
        btn = _RailButton(self.rail, glyph, lambda k=key: self.on_rail_click and self.on_rail_click(k),
                          self.colors, self.fonts["icon"], S(36), tooltip)
        btn.widget.pack(side="top", pady=(0, S(2)))
        self._rail_btns[key] = btn

    def rail_select(self, key: str | None) -> None:
        """高亮竖条里的某个页面图标（可选，供调用方同步当前页）。"""
        for k, b in self._rail_btns.items():
            b._set(selected=(k == key))
