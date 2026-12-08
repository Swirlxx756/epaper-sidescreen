#!/usr/bin/env python3
"""墨水屏副屏 · 画布工坊 V5 界面（元素级自由排版，侧栏并入主窗口最左栏）。

只通过 studio_editor.EditorController 工作：本文件不含任何数据模型逻辑。
  - 侧栏 self.sidebar：嵌在主窗口时（给了 sidebar_parent）由 gui 把它 grid 到最左列、整条替换连接栏；
    独立弹窗里放在自己 frame 的左列。上半部：没选中东西是组件库（分组 + 缩略图，拖到画布放置），
    选中元素换成属性（← 组件库 返回、常驻动作条、存为组件、属性表单）；下半部常驻图层；
    侧栏宽度和上下分隔都是「拖动时画预览线，松手才应用」（见 studio_sidebar）
  - 主区：顶部工具条（布局 / ⋯ / 撤销重做 / 吸附 / 缩放 / 示例数据 / 独立窗口 / 收起侧栏），
    组件编辑模式下换成一条编辑条；中间画布；底栏（体积、状态、推送 + ▾ 菜单）
  - 画布：选择框、手柄、参考线、框选、隔离编辑遮罩都是叠加物；<Configure> 只在倍率 / 尺寸变化时才重缩放贴图；
    拖动中只动叠加物并用 render(fast=True) 节流重渲染（≤每 50ms 一次），松手后立刻完整渲染
"""
from __future__ import annotations

import logging
import math
import os
import sys
import time
from pathlib import Path
from typing import Any, Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))

from PIL import Image, ImageDraw, ImageFont  # noqa: E402

try:  # tkinter 不可用时（无显示环境）模块仍可导入，构造 StudioTab 才会失败
    import tkinter as tk
    from tkinter import ttk
except Exception:  # noqa: BLE001  # pragma: no cover
    tk = None  # type: ignore[assignment]
    ttk = None  # type: ignore[assignment]

from studio_editor import EditorController  # noqa: E402
from studio_sidebar import FONT, LayerList, LibraryPanel, SashDrag  # noqa: E402
from studio_sidebar import ScrollFrame as _ScrollFrame  # noqa: E402,F401

try:
    import image_dither as _dither
except Exception:  # noqa: BLE001  # pragma: no cover
    _dither = None

log = logging.getLogger("epaper_host.studio_tab")

CANVAS_W = 400
CANVAS_H = 300
MAX_COMPRESSED = 32768
RENDER_INTERVAL_MS = 50
CHANGE_DEBOUNCE_MS = 300
POLL_MS = 200
HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")
HANDLE_CURSORS = {
    "nw": "size_nw_se", "se": "size_nw_se", "ne": "size_ne_sw", "sw": "size_ne_sw",
    "n": "sb_v_double_arrow", "s": "sb_v_double_arrow",
    "e": "sb_h_double_arrow", "w": "sb_h_double_arrow", "move": "fleur",
}
ZOOM_CHOICES = (("适应", "fit"), ("1×", 1), ("1.25×", 1.25), ("1.5×", 1.5), ("2×", 2), ("2.5×", 2.5), ("3×", 3),
                ("4×", 4), ("6×", 6), ("8×", 8))
STAGE_MARGIN = 14
FIT_STEP = 0.25
FIT_MAX = 4.0
FIT_MAX_EDIT = 8.0
REFRESH_CHOICES = (("跟随全局", None), ("10 分钟", 10), ("15 分钟", 15), ("30 分钟", 30), ("仅手动", 0))
GRID_CHOICES = (1, 2, 4, 8)
SWATCH_COLORS = {"black": "#111111", "red": "#d32f2f", "white": "#ffffff"}
DITHER_LABELS = {
    "algorithm": "算法", "fit": "适应方式", "black_level": "黑场", "white_level": "白场",
    "gamma": "伽马", "contrast": "对比度", "brightness": "亮度", "red_boost": "红色增强",
    "allow_red": "允许红色", "invert": "反相", "rotate": "旋转", "crop_x": "裁切 X", "crop_y": "裁切 Y",
}
DITHER_RANGES = {  # key -> (lo, hi, step, is_float)
    "black_level": (0, 254, 1, False), "white_level": (1, 255, 1, False),
    "gamma": (0.2, 3.0, 0.05, True), "contrast": (0.2, 3.0, 0.05, True),
    "brightness": (-1.0, 1.0, 0.05, True), "red_boost": (0.0, 3.0, 0.05, True),
    "crop_x": (0.0, 1.0, 0.05, True), "crop_y": (0.0, 1.0, 0.05, True),
}
ALIGN_BUTTONS = (
    ("left", "align_left", "左对齐"), ("hcenter", "align_hcenter", "水平居中"), ("right", "align_right", "右对齐"),
    ("top", "align_top", "顶对齐"), ("vmiddle", "align_vmiddle", "垂直居中"), ("bottom", "align_bottom", "底对齐"),
)
DIST_BUTTONS = (("h", "dist_h", "水平等距分布（至少 3 个）"), ("v", "dist_v", "垂直等距分布（至少 3 个）"))
Z_BUTTONS = (
    ("front", "z_front", "置于顶层"), ("fwd", "z_fwd", "上移一层"),
    ("back", "z_back", "下移一层"), ("bottom", "z_bottom", "置于底层"),
)
UI_LEFT = (220, 480, 300)    # 侧栏宽度 最小 / 最大 / 默认（逻辑像素，乘 ui_scale）
LEGACY_LEFT_W = 240         # 旧版 ui 的默认左栏宽：当作「没设过」，改用和主窗口左栏同宽的默认值
UI_SPLIT = (0.2, 0.8, 0.5)   # 侧栏上半部（仪表盘设置 + 组件库）占的比例 最小 / 最大 / 默认；下半部是图层（属性在选中行下展开）
LEGACY_SPLIT = 0.62         # 旧版默认（属性占上半部时）：当作「没设过」，改用新的默认
SASH_PX = 6
NEAR_LIMIT = 0.9            # 压缩体积超过上限的这个比例就提示「接近上限」
HINT_CLASSIC = "经典面板与固件仪表盘完全一致，只能移动"
HINT_EDITING = "组件编辑中"
THUMB_REFRESH_S = 30        # 实时数据变化时，组件库缩略图最多这么久重画一次


def format_size(size_bytes: int, max_bytes: int = MAX_COMPRESSED) -> str:
    return f"{size_bytes / 1024:.1f} KB / {max_bytes / 1024:.0f} KB"


def _luma(color: str, root) -> float:
    try:
        r, g, b = root.winfo_rgb(color)
        return (0.299 * r + 0.587 * g + 0.114 * b) / 65535.0
    except Exception:  # noqa: BLE001
        return 1.0


def _when_ok(when: dict | None, props: dict, defaults: dict) -> bool:
    if not when:
        return True
    cur = props.get(when.get("key"), defaults.get(when.get("key")))
    if "in" in when:
        return cur in when["in"]
    if "not_in" in when:
        return cur not in when["not_in"]
    if "eq" in when:
        return cur == when["eq"]
    if "ne" in when:
        return cur != when["ne"]
    if "truthy" in when:
        return bool(cur) == bool(when["truthy"])
    return True


# ---------------------------------------------------------------------- 图标
# 优先用 Windows 11 自带的 Segoe Fluent Icons，其次 Segoe MDL2 Assets；字体里没有合适字形的用 PIL 画。
_ICON_FONT_FILES = ("SegoeIcons.ttf", "segmdl2.ttf")
GLYPHS: dict[str, Any] = {
    "undo": 0xE7A7, "redo": 0xE7A6, "more": 0xE712, "snap": 0xE80A, "zoom": 0xE71E,
    "popout": 0xE8A7, "sidebar_hide": 0xE8A0, "sidebar_show": 0xE89F,
    "text": 0xE8D2, "image": 0xEB9F, "list": 0xEA37, "chart": 0xE9D2, "icon": 0xE734,
    "z_front": 0xE898, "z_fwd": 0xE74A, "z_back": 0xE74B, "z_bottom": (0xE898, "flipv"),
    "delete": 0xE74D, "copy": 0xE8C8, "paste": 0xE77F, "edit": 0xE70F, "save": 0xE74E,
    "close": 0xE711, "add": 0xE710, "clear": 0xE711,
}


def _draw_rrect(d, box, r, width, fill=None):
    d.rounded_rectangle(box, radius=r, outline=255, width=max(1, int(round(width))), fill=fill)


def _custom_icon(name: str, d, u: float) -> bool:
    """在 16×16 方格坐标系里画单色图标（u = 每格像素数）。返回是否画了。"""
    w = 1.25 * u

    def R(x0, y0, x1, y1, fill=True, r=0.6):
        d.rounded_rectangle((x0 * u, y0 * u, x1 * u - 1, y1 * u - 1), radius=r * u, fill=255 if fill else None,
                            outline=None if fill else 255, width=max(1, int(round(w))))

    def L(x0, y0, x1, y1, ww=w):
        d.line((x0 * u, y0 * u, x1 * u, y1 * u), fill=255, width=max(1, int(round(ww))))

    if name == "align_left":
        R(1, 1, 2.4, 15); R(4, 3, 14, 7); R(4, 9.5, 10, 13.5)
    elif name == "align_hcenter":
        R(7.3, 1, 8.7, 15); R(2.5, 3, 13.5, 7); R(5, 9.5, 11, 13.5)
    elif name == "align_right":
        R(13.6, 1, 15, 15); R(2, 3, 12, 7); R(6, 9.5, 12, 13.5)
    elif name == "align_top":
        R(1, 1, 15, 2.4); R(3, 4, 7, 14); R(9.5, 4, 13.5, 10)
    elif name == "align_vmiddle":
        R(1, 7.3, 15, 8.7); R(3, 2.5, 7, 13.5); R(9.5, 5, 13.5, 11)
    elif name == "align_bottom":
        R(1, 13.6, 15, 15); R(3, 2, 7, 12); R(9.5, 6, 13.5, 12)
    elif name == "dist_h":
        R(1, 1, 2.4, 15); R(13.6, 1, 15, 15); R(6.3, 3.5, 9.7, 12.5)
    elif name == "dist_v":
        R(1, 1, 15, 2.4); R(1, 13.6, 15, 15); R(3.5, 6.3, 12.5, 9.7)
    elif name == "group":
        for t in (1.5, 4.5, 7.5, 10.5, 13.5):  # 虚线外框
            L(t, 1.5, t + 1.5, 1.5); L(t, 14.5, t + 1.5, 14.5); L(1.5, t, 1.5, t + 1.5); L(14.5, t, 14.5, t + 1.5)
        R(4, 4, 8.5, 8.5, fill=False, r=0.8); R(7.5, 7.5, 12, 12, fill=False, r=0.8)
    elif name == "ungroup":
        R(1.5, 1.5, 7, 7, fill=False, r=0.8); R(9, 9, 14.5, 14.5, fill=False, r=0.8)
    elif name == "rect":
        R(2, 3.5, 14, 12.5, fill=False, r=1.4)
    elif name == "line":
        L(3, 13, 13, 3, 1.5 * u)
    elif name == "bar":
        R(1.5, 5, 14.5, 11, fill=False, r=1.6); R(3.5, 7, 8.5, 9, r=0.4)
    elif name == "ring":
        d.ellipse((2 * u, 2 * u, 14 * u - 1, 14 * u - 1), outline=255, width=max(1, int(round(1.6 * u))))
        d.arc((2 * u, 2 * u, 14 * u - 1, 14 * u - 1), -90, 40, fill=255, width=max(1, int(round(3 * u))))
    elif name == "metric":
        R(2, 9, 4.6, 14); R(6.7, 5, 9.3, 14); R(11.4, 2, 14, 14)
    elif name == "newcomp":
        R(2, 2, 14, 14, fill=False, r=1.6); L(8, 5, 8, 11); L(5, 8, 11, 8)
    else:
        return False
    return True


class _Icons:
    """按主题色生成并缓存 PhotoImage 图标。"""

    def __init__(self, master, px: int, fg: str, bg: str, accent: str):
        self.master, self.px = master, px
        self._font_path = ""
        windir = os.environ.get("WINDIR", r"C:\Windows")
        dirs = [Path(windir) / "Fonts", Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts"]
        for fn in _ICON_FONT_FILES:
            for dd in dirs:
                if (dd / fn).is_file():
                    self._font_path = str(dd / fn)
                    break
            if self._font_path:
                break
        self.colors = {"normal": self._rgb(fg), "accent": self._rgb(accent)}
        f, b = self.colors["normal"], self._rgb(bg)
        self.colors["disabled"] = tuple(int(f[i] * 0.4 + b[i] * 0.6) for i in range(3))
        self.colors["muted"] = tuple(int(f[i] * 0.6 + b[i] * 0.4) for i in range(3))
        self.colors["white"] = (255, 255, 255)
        self._masks: dict[str, Image.Image] = {}
        self._photos: dict[tuple[str, str], Any] = {}

    def _rgb(self, color: str) -> tuple[int, int, int]:
        try:
            r, g, b = self.master.winfo_rgb(color)
            return r // 257, g // 257, b // 257
        except Exception:  # noqa: BLE001
            return (0, 0, 0)

    def mask(self, name: str) -> Image.Image:
        m = self._masks.get(name)
        if m is not None:
            return m
        K = 4
        n = self.px * K
        im = Image.new("L", (n, n), 0)
        d = ImageDraw.Draw(im)
        if not _custom_icon(name, d, n / 16.0):
            spec = GLYPHS.get(name)
            cp, flip = (spec if isinstance(spec, tuple) else (spec, ""))
            drawn = False
            if cp and self._font_path:
                try:
                    font = ImageFont.truetype(self._font_path, int(n * 0.92))
                    ch = chr(cp)
                    bb = d.textbbox((0, 0), ch, font=font)
                    d.text(((n - (bb[2] - bb[0])) / 2 - bb[0], (n - (bb[3] - bb[1])) / 2 - bb[1]), ch, font=font, fill=255)
                    drawn = True
                except Exception:  # noqa: BLE001
                    log.debug("icon font failed", exc_info=True)
            if not drawn:
                d.rounded_rectangle((n * 0.2, n * 0.2, n * 0.8, n * 0.8), radius=n * 0.1, outline=255, width=K)
            if flip == "flipv":
                im = im.transpose(Image.FLIP_TOP_BOTTOM)
        m = im.resize((self.px, self.px), Image.LANCZOS)
        self._masks[name] = m
        return m

    def get(self, name: str, kind: str = "normal"):
        key = (name, kind)
        ph = self._photos.get(key)
        if ph is None:
            from PIL import ImageTk
            rgb = self.colors.get(kind, self.colors["normal"])
            img = Image.new("RGBA", (self.px, self.px), rgb + (255,))
            img.putalpha(self.mask(name))
            ph = ImageTk.PhotoImage(img, master=self.master)
            self._photos[key] = ph
        return ph


class _Tip:
    """悬停提示。"""

    colors = ("#ffffe1", "#202020")  # 背景 / 前景，StudioTab 按主题改写

    def __init__(self, widget, text: str):
        self.widget, self.text = widget, text
        self._job = None
        self._win = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _enter(self, _e=None):
        self._hide()
        self._job = self.widget.after(550, self._show)

    def _show(self):
        self._job = None
        try:
            w = tk.Toplevel(self.widget)
            w.wm_overrideredirect(True)
            tk.Label(w, text=self.text, bg=self.colors[0], fg=self.colors[1], relief="solid", bd=1,
                     font=(FONT, 9), padx=6, pady=2).pack()
            w.wm_geometry(f"+{self.widget.winfo_rootx() + 4}+{self.widget.winfo_rooty() + self.widget.winfo_height() + 4}")
            self._win = w
        except Exception:  # noqa: BLE001
            self._win = None

    def _hide(self, _e=None):
        if self._job is not None:
            try:
                self.widget.after_cancel(self._job)
            except Exception:  # noqa: BLE001
                pass
            self._job = None
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:  # noqa: BLE001
                pass
            self._win = None


class _FieldPopup:
    """数据字段下拉：Entry 下方弹出 Listbox，按分类分组，每项「名称 · 当前值」。"""

    def __init__(self, tab: "StudioTab", anchor, on_pick: Callable[[str], None], kinds=None, min_width: int = 260):
        self.tab, self.anchor, self.on_pick = tab, anchor, on_pick
        self.kinds = list(kinds) if kinds else None
        self.min_width = min_width
        self.win = None
        self.lb = None
        self.rows: list[dict | None] = []   # None = 分类标题
        self._click_bind = None

    @property
    def visible(self) -> bool:
        return self.win is not None

    def show(self, query: str = "") -> None:
        tab = self.tab
        try:
            fields = tab.controller.data_fields(query=query, kinds=self.kinds)
        except Exception:  # noqa: BLE001
            log.debug("data_fields failed", exc_info=True)
            fields = []
        cats = dict(tab._safe(lambda: tab.controller.data_categories(), []))
        order = list(cats.keys())
        groups: dict[str, list[dict]] = {}
        for f in fields:
            groups.setdefault(f.get("category", ""), []).append(f)
        keys = [k for k in order if k in groups] + [k for k in groups if k not in order]
        self.rows = []
        lines: list[str] = []
        for k in keys:
            self.rows.append(None)
            lines.append(f" {cats.get(k, k) or '其他'}")
            for f in groups[k][:300]:
                self.rows.append(f)
                prev = str(f.get("preview", "") or "")
                lines.append(f"   {f.get('label', f.get('id'))}" + (f" · {prev}" if prev else ""))
        if self.win is None:
            self._create()
        lb = self.lb
        lb.delete(0, "end")
        for i, line in enumerate(lines):
            lb.insert("end", line)
            if self.rows[i] is None:
                lb.itemconfigure(i, foreground=tab._pal["muted"], background=tab._pal["bg"], selectbackground=tab._pal["bg"],
                                 selectforeground=tab._pal["muted"])
        if not lines:
            lb.insert("end", "   （没有匹配的字段）")
            lb.itemconfigure(0, foreground=tab._pal["muted"])
        h = max(1, min(10, len(lines)))
        lb.configure(height=h)
        self._place()
        self.move(1, first=True)

    def _create(self) -> None:
        tab = self.tab
        win = tk.Toplevel(self.anchor)
        win.wm_overrideredirect(True)
        try:
            win.wm_attributes("-topmost", True)
        except Exception:  # noqa: BLE001
            pass
        lb = tk.Listbox(win, activestyle="none", exportselection=False, takefocus=0, bd=0, highlightthickness=1,
                        highlightbackground=tab._pal["border"], bg=tab._pal["field"], fg=tab._pal["fg"],
                        selectbackground=tab._pal["accent"], selectforeground="#ffffff", font=(FONT, 9))
        sb = ttk.Scrollbar(win, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        lb.bind("<Button-1>", self._click, add="+")
        lb.bind("<Motion>", self._hover)
        lb.bind("<MouseWheel>", lambda e: (lb.yview_scroll(-1 if e.delta > 0 else 1, "units"), "break")[1])
        self.win, self.lb = win, lb
        self._click_bind = self.anchor.winfo_toplevel().bind("<Button-1>", self._outside, add="+")

    def _place(self) -> None:
        try:
            self.anchor.update_idletasks()
            x = self.anchor.winfo_rootx()
            y = self.anchor.winfo_rooty() + self.anchor.winfo_height() + 1
            w = max(self.anchor.winfo_width(), self.tab.S(self.min_width))
            self.win.update_idletasks()
            h = self.win.winfo_reqheight()
            sw, sh = self.win.winfo_screenwidth(), self.win.winfo_screenheight()
            if x + w > sw:
                x = max(0, sw - w)
            if y + h > sh:
                y = max(0, self.anchor.winfo_rooty() - h - 1)
            self.win.wm_geometry(f"{w}x{h}+{x}+{y}")
        except Exception:  # noqa: BLE001
            pass

    def hide(self) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:  # noqa: BLE001
                pass
        self.win = self.lb = None
        self.rows = []
        if self._click_bind is not None:
            self._click_bind = None

    def _outside(self, e) -> None:
        w = e.widget
        if self.win is None:
            return
        try:
            if str(w).startswith(str(self.win)) or w is self.anchor:
                return
        except Exception:  # noqa: BLE001
            pass
        self.hide()

    def _row_at(self, y: int) -> int:
        return self.lb.nearest(y)

    def _hover(self, e) -> None:
        i = self._row_at(e.y)
        if 0 <= i < len(self.rows) and self.rows[i] is not None:
            self.lb.selection_clear(0, "end")
            self.lb.selection_set(i)

    def _click(self, e):
        i = self._row_at(e.y)
        if 0 <= i < len(self.rows) and self.rows[i] is not None:
            self._pick(i)
        return "break"

    def _pick(self, i: int) -> None:
        f = self.rows[i]
        self.hide()
        if f is not None:
            self.on_pick(str(f.get("id", "")))

    def move(self, delta: int, first: bool = False) -> None:
        if self.lb is None or not self.rows:
            return
        cur = self.lb.curselection()
        i = (cur[0] if cur else (-1 if delta > 0 else len(self.rows)))
        if first:
            i = -1
        n = len(self.rows)
        for _ in range(n):
            i += delta
            if i < 0 or i >= n:
                return
            if self.rows[i] is not None:
                self.lb.selection_clear(0, "end")
                self.lb.selection_set(i)
                self.lb.see(i)
                return

    def pick_current(self) -> bool:
        if self.lb is None:
            return False
        cur = self.lb.curselection()
        if cur and self.rows[cur[0]] is not None:
            self._pick(cur[0])
            return True
        return False


class _FormHost:
    """属性表单的容器：表单是图层列表里的一块，滚动由整张图层列表负责（接口和 ScrollFrame 一致）。"""

    def __init__(self, inner, scroll):
        self.inner, self._scroll = inner, scroll
        self.canvas = scroll.canvas
        self.outer = inner

    def clear(self) -> None:
        for ch in self.inner.winfo_children():
            ch.destroy()

    def bind_wheel(self, widget) -> None:
        self._scroll.bind_wheel(widget)


class StudioTab:
    """画布工坊界面。构造参数见 docs/studio-v4.md，gui.py 依赖这些签名。"""

    def __init__(
        self,
        parent,
        *,
        studio_cfg,
        app_cfg,
        last_msgs,
        colors,
        ui_scale,
        on_change,
        on_apply,
        on_push,
        on_toggle_sidebar=None,
        on_popout=None,
        sidebar_collapsed=False,
        file_dialog=None,
        sidebar_parent=None,
        dash_options=None,
        on_dash_option=None,
    ):
        if tk is None:  # pragma: no cover
            raise RuntimeError("tkinter 不可用")
        self.tk, self.ttk = tk, ttk
        self.parent = parent
        # 仪表盘设置（和主窗口设置页同一份）：主显示 / 日历 / 模型面板 / 速率统计 / 屏幕刷新
        self._dash_opts: dict[str, Any] = {"primary": "today", "calendar": False, "models_view": "share",
                                           "speed_window": "today", "refresh_min": 3,
                                           "dash_layout": None, "dash_layouts": []}
        if isinstance(dash_options, dict):
            self._dash_opts.update({k: v for k, v in dash_options.items() if k in self._dash_opts})
        self._on_dash_option = on_dash_option
        self.ui_scale = max(1.0, float(ui_scale or 1.0))
        self.on_change = on_change
        self.on_apply = on_apply
        self.on_push = on_push
        self._on_toggle_sidebar = on_toggle_sidebar
        self.on_sidebar_width = None   # 嵌入主窗口时由 gui 设置：侧栏宽度变了就调用 (宽度, 96 DPI)
        self._on_popout = on_popout
        self._sidebar_collapsed = bool(sidebar_collapsed)
        self._file_dialog = file_dialog
        self._sidebar_parent = sidebar_parent
        self.controller = EditorController(studio_cfg, app_cfg=app_cfg, last_msgs=last_msgs)

        self._pal = self._make_palette(parent, colors)

        # 状态
        self._last_res: dict | None = None
        self._rendered_version = -1
        self._emitted_version = self.controller.version
        self._last_render_t = 0.0
        self._render_job = None
        self._change_job = None
        self._poll_job = None
        self._toolbar_job = None
        self._insp_job = None
        self._dragging = False
        self._drag_kind: str | None = None
        self._moved = False
        self._press_xy = (0, 0)
        self._press_hit: str | None = None
        self._hover_id: str | None = None
        self._zoom_mode: Any = "fit"
        self._scale = 2.0
        self._ox = self._oy = 0
        self._rw = self._rh = 0
        self._geom_key = None          # (倍率, 逻辑宽, 逻辑高)：变了才重缩放贴图
        self._sr = None
        self._photo = None
        self._photo_builds = 0         # 新建过几次 PhotoImage（尺寸不变时只 paste，不新建）
        self._painted = None           # (预览图对象, 贴图像素尺寸)
        self._preview_img: Image.Image | None = None
        self._layers_sig = None
        self._layer_syncing = False
        self._layer_hover_id: str | None = None      # 鼠标在图层行上：画布上对应元素画高亮虚框
        self._layer_thumbs: dict[str, tuple] = {}    # 元素 id -> (裁剪内容哈希, 外接框, PhotoImage)
        self._layer_thumb_job = None
        self._variant_names: dict[str, dict[str, str]] = {}
        self._thumbs: dict[str, Any] = {}
        self._thumb_inval_t = 0.0
        self._space = False            # 按住空格：拖动平移画布
        self._panning = False
        self._iso_banner_on = False
        self._seen_iso = None
        self._no_fast = False          # 后端 render 还不认 fast 参数
        self._page = ""
        self._insp_key = None
        self._setters: list[Callable[[], None]] = []
        self._primary_input = None
        self._dither_open = False
        self._field_label_cache: dict[str, str] | None = None
        self._popups: list[_FieldPopup] = []
        self._layout_ids: list[str] = []
        self._layout_sig = None
        self._seen_sel: tuple = ()
        self._rename_entry = None
        self._tips: list[_Tip] = []
        self._comp_labels: dict[str, str] = {
            c[0]: c[1] for c in self._safe(lambda: list(self.controller.component_choices()), [])}
        self._closed = False
        self._editing = False
        self._edit_seen: dict | None = None
        self._saved_zoom: Any = None
        self._push_ext = True
        self._cw, self._ch = CANVAS_W, CANVAS_H
        ui0 = None
        try:
            ui0 = self.controller.ui_prefs()
        except Exception:  # noqa: BLE001
            try:
                ui0 = self.controller.to_config().get("ui")
            except Exception:  # noqa: BLE001
                pass
        if not isinstance(ui0, dict) and isinstance(studio_cfg, dict):
            ui0 = studio_cfg.get("ui")
        self._ui = self._clean_ui(ui0)

        self.action_status_var = tk.StringVar()
        self._build()
        self.refresh(force=True, notify=False)
        self._poll_job = self.frame.after(POLL_MS, self._poll)

    # ------------------------------------------------------------------ 基础
    def S(self, n: float) -> int:
        return int(round(n * self.ui_scale))

    def _safe(self, fn, default=None):
        try:
            return fn()
        except Exception:  # noqa: BLE001
            log.debug("controller call failed", exc_info=True)
            return default

    def _make_palette(self, root, colors) -> dict:
        c = dict(colors or {})
        bg = c.get("bg") or "#f0f0f0"
        fg = c.get("fg") or "#000000"
        dark = _luma(bg, root) < 0.5
        pal = {
            "bg": bg, "fg": fg, "field": c.get("field") or bg,
            "muted": c.get("muted") or fg, "border": c.get("border") or "#999999",
            "warn": c.get("warn") or "#b36b00", "err": c.get("err") or "#cc2222",
            "sel": c.get("sel") or "#cce4f7",
            "accent": "#4cc2ff" if dark else "#0078d4",
            "stage": "#2b2c2f" if dark else "#4a4d52",
            "guide": "#ff3b30", "dark": dark,
        }
        return pal

    # ------------------------------------------------------------------ 构建
    def _lbl(self, parent, text="", *, muted=False, bold=False, small=False, **kw):
        size = 8 if small else 9
        font = (FONT, size, "bold") if bold else (FONT, size)
        return tk.Label(parent, text=text, bg=self._pal["bg"], fg=self._pal["muted"] if muted else self._pal["fg"],
                        font=font, **kw)

    def _sep(self, parent, vertical=False):
        if vertical:
            return tk.Frame(parent, width=1, bg=self._pal["border"])
        return tk.Frame(parent, height=1, bg=self._pal["border"])

    def _tip(self, widget, text):
        if text:
            self._tips.append(_Tip(widget, text))

    def _build(self) -> None:
        S, pal = self.S, self._pal
        style = ttk.Style(self.parent)
        self._accent_style = "Accent.TButton" if style.layout("Accent.TButton") else "TButton"
        self._tool_style = "Studio.Toolbutton" if style.layout("Toolbutton") else "TButton"
        self._compact_style = "Studio.Compact.Toolbutton" if style.layout("Toolbutton") else "TButton"
        self._check_style = "Studio.TCheckbutton"
        self._radio_style = "Studio.TRadiobutton"
        try:
            style.configure("Studio.Toolbutton", background=pal["bg"], foreground=pal["fg"], padding=(S(4), S(3)))
            style.configure("Studio.Compact.Toolbutton", background=pal["bg"], foreground=pal["fg"],
                            padding=(S(2), S(2)))
            style.configure("Studio.TCheckbutton", background=pal["bg"], foreground=pal["fg"])
            style.configure("Studio.TRadiobutton", background=pal["bg"], foreground=pal["fg"])
        except Exception:  # noqa: BLE001
            pass
        try:
            style.configure("Studio.Treeview", rowheight=S(24), font=(FONT, 9))
        except Exception:  # noqa: BLE001
            pass
        _Tip.colors = ("#2d2d2d", "#f0f0f0") if pal["dark"] else ("#fffbe6", "#202020")
        self.icons = _Icons(self.parent, S(16), pal["fg"], pal["bg"], pal["accent"])

        self.frame = tk.Frame(self.parent, bg=pal["bg"], bd=0, highlightthickness=0)
        self.frame.rowconfigure(0, weight=1)
        own_sidebar = self._sidebar_parent is None
        self.sidebar = tk.Frame(self.frame if own_sidebar else self._sidebar_parent, bg=pal["bg"], bd=0,
                                highlightthickness=0, height=1)
        if own_sidebar:  # 独立弹窗：侧栏放在自己 frame 的最左列；嵌在主窗口时由 gui 摆放
            self.sidebar.grid(row=0, column=0, sticky="ns")
        mcol = 1 if own_sidebar else 0
        self.main = tk.Frame(self.frame, bg=pal["bg"], bd=0, highlightthickness=0)
        self.main.grid(row=0, column=mcol, sticky="nsew")
        self.frame.columnconfigure(mcol, weight=1)
        self.main.rowconfigure(2, weight=1)
        self.main.columnconfigure(0, weight=1)

        self._build_toolbar()
        self._build_edit_bar()
        self.top_sep = tk.Frame(self.main, height=1, bg=pal["border"])
        self.top_sep.grid(row=1, column=0, sticky="ew")
        self.center = tk.Frame(self.main, bg=pal["stage"], bd=0, highlightthickness=0)
        self.center.grid(row=2, column=0, sticky="nsew")
        self._build_sidebar()
        self._build_canvas()
        self._sep(self.main).grid(row=3, column=0, sticky="ew")
        self._build_bottom()

    # -- 顶栏 ---------------------------------------------------------------
    def type_icon(self, type_: str) -> str:
        """基础元素类型 → 图标名。"""
        return type_ if type_ in GLYPHS or type_ in ("rect", "line", "bar", "ring") else "rect"

    def _ibtn(self, parent, name: str, cmd, tip: str = "", *, var=None, compact: bool = False):
        """图标按钮（带悬停提示）。var 不为 None 时是开关；compact 用更窄的内边距（侧栏动作条）。"""
        ic = self.icons
        style = self._compact_style if compact else self._tool_style
        spec = (ic.get(name), "disabled", ic.get(name, "disabled"))
        if var is not None:
            b = ttk.Checkbutton(parent, variable=var, command=cmd, style=style, takefocus=False)
            spec = spec + ("selected", ic.get(name, "accent"))
        else:
            b = ttk.Button(parent, command=cmd, style=style, takefocus=False)
        b.configure(image=spec)
        b._tip_obj = _Tip(b, tip)
        self._tips.append(b._tip_obj)
        return b

    def _vsep(self, parent):
        return tk.Frame(parent, width=1, height=self.S(18), bg=self._pal["border"])

    def _build_toolbar(self) -> None:
        S, pal = self.S, self._pal
        bar = tk.Frame(self.main, bg=pal["bg"], bd=0, highlightthickness=0)
        bar.grid(row=0, column=0, sticky="ew", padx=S(8), pady=S(4))
        self.toolbar = bar
        # 布局 + ⋯
        self.layout_var = tk.StringVar()
        self.layout_box = ttk.Combobox(bar, textvariable=self.layout_var, state="readonly", width=16)
        self.layout_box.pack(side="left")
        self.layout_box.bind("<<ComboboxSelected>>", self._on_layout_selected)
        self._tip(self.layout_box, "切换布局")
        mb = ttk.Menubutton(bar, style=self._tool_style, takefocus=False)
        mb.configure(image=(self.icons.get("more"), "disabled", self.icons.get("more", "disabled")))
        self.layout_menu = tk.Menu(mb, tearoff=0)
        lm = self.layout_menu
        # 新建布局 ▸ 模板：空白 + 每个预设（预设只当模板用，不再覆盖当前布局）
        self.new_menu = tk.Menu(lm, tearoff=0)
        self.new_menu.add_command(label="空白布局", command=lambda: self.on_new_layout(None))
        for pid, name in self._safe(lambda: self.controller.preset_choices(), []):
            if pid != "blank":
                self.new_menu.add_command(label=name, command=lambda p=pid: self.on_new_layout(p))
        lm.add_cascade(label="新建布局", menu=self.new_menu)
        lm.add_command(label="重命名布局…", command=self.on_rename_layout)
        lm.add_command(label="复制布局", command=self.on_duplicate_layout)
        lm.add_command(label="删除布局", command=self.on_delete_layout)
        lm.add_separator()
        self.refresh_var = tk.StringVar()
        self.refresh_menu = tk.Menu(lm, tearoff=0)
        for lbl, val in REFRESH_CHOICES:
            self.refresh_menu.add_radiobutton(label=lbl, value=lbl, variable=self.refresh_var,
                                              command=lambda v=val: self.on_set_refresh(v))
        lm.add_cascade(label="刷新频率", menu=self.refresh_menu)
        self.grid_var = tk.IntVar()
        self.grid_menu = tk.Menu(lm, tearoff=0)
        for g in GRID_CHOICES:
            self.grid_menu.add_radiobutton(label=f"{g} px", value=g, variable=self.grid_var,
                                           command=lambda v=g: self.on_set_grid(v))
        lm.add_cascade(label="吸附网格", menu=self.grid_menu)
        lm.add_separator()
        lm.add_command(label="设为当前页", command=self.on_apply_clicked)
        lm.add_command(label="刷新数据", command=self.on_refresh_data)
        mb["menu"] = lm
        mb.pack(side="left", padx=(S(2), 0))
        self.more_btn = mb
        self._tip(mb, "更多：新建 / 重命名 / 复制 / 删除布局，刷新频率，吸附网格，设为当前页")
        self._vsep(bar).pack(side="left", padx=S(8))
        # 撤销 / 重做
        self.undo_btn = self._ibtn(bar, "undo", self.on_undo, "撤销 (Ctrl+Z)")
        self.redo_btn = self._ibtn(bar, "redo", self.on_redo, "重做 (Ctrl+Y)")
        self.undo_btn.pack(side="left")
        self.redo_btn.pack(side="left")
        self._vsep(bar).pack(side="left", padx=S(8))
        # 吸附 / 缩放
        self.snap_var = tk.BooleanVar(value=bool(self._safe(lambda: self.controller.snap_enabled, True)))
        self.snap_btn = self._ibtn(bar, "snap", self.on_snap_toggle, "网格 / 参考线吸附（拖动时按住 Alt 临时关闭）", var=self.snap_var)
        self.snap_btn.pack(side="left")
        tk.Label(bar, image=self.icons.get("zoom", "muted"), bg=pal["bg"], bd=0).pack(side="left", padx=(S(10), S(3)))
        self.zoom_var = tk.StringVar(value="适应")
        zb = ttk.Combobox(bar, textvariable=self.zoom_var, state="readonly", width=6, values=[lbl for lbl, _ in ZOOM_CHOICES])
        zb.pack(side="left")
        zb.bind("<<ComboboxSelected>>", self._on_zoom_selected)
        self.zoom_box = zb
        self._tip(zb, "画布缩放（Ctrl + 滚轮以鼠标为中心缩放；按住空格或中键拖动平移）")
        self._vsep(bar).pack(side="left", padx=S(8))
        self.sample_var = tk.BooleanVar(value=bool(self._safe(lambda: getattr(self.controller, "sample_data", False), False)))
        self.sample_btn = ttk.Checkbutton(bar, text="示例数据", variable=self.sample_var, command=self.on_sample_toggle,
                                          style=self._check_style, takefocus=False)
        self.sample_btn.pack(side="left")
        self._tip(self.sample_btn, "打开后用一份「满数据」样例排版（每个字段都有值、列表填满），方便看溢出；关掉回到实时数据")
        # 右侧：独立窗口
        self.sidebar_btn = None
        self.sidebar_tip = None
        self.popout_btn = None
        if self._on_popout is not None:
            self.popout_btn = self._ibtn(bar, "popout", lambda: self._on_popout(), "在独立窗口里打开画布工坊")
            self.popout_btn.pack(side="right")

    def _build_edit_bar(self) -> None:
        S, pal = self.S, self._pal
        eb = tk.Frame(self.main, bg=pal["bg"], bd=0, highlightthickness=0)
        self.edit_bar = eb
        tk.Frame(eb, width=S(4), bg=pal["accent"]).pack(side="left", fill="y", padx=(0, S(8)))
        tk.Label(eb, text="正在编辑组件：", bg=pal["bg"], fg=pal["accent"], font=(FONT, 10, "bold")).pack(side="left")
        self.comp_name_var = tk.StringVar()
        self.comp_name_entry = ttk.Entry(eb, textvariable=self.comp_name_var, width=18)
        self.comp_name_entry.pack(side="left", padx=(S(4), S(12)), pady=S(5))
        self.comp_name_entry.bind("<Return>", lambda _e: self.frame.focus_set())
        tk.Label(eb, text="尺寸", bg=pal["bg"], fg=pal["muted"], font=(FONT, 9)).pack(side="left", padx=(0, S(4)))
        self.comp_w_var, self.comp_h_var = tk.StringVar(), tk.StringVar()
        self.comp_w_spin = ttk.Spinbox(eb, from_=24, to=400, increment=1, textvariable=self.comp_w_var, width=5)
        self.comp_h_spin = ttk.Spinbox(eb, from_=24, to=300, increment=1, textvariable=self.comp_h_var, width=5)
        self.comp_w_spin.pack(side="left")
        tk.Label(eb, text="×", bg=pal["bg"], fg=pal["muted"], font=(FONT, 9)).pack(side="left", padx=S(3))
        self.comp_h_spin.pack(side="left")
        for sp in (self.comp_w_spin, self.comp_h_spin):
            sp.configure(command=self._commit_comp_size)
            sp.bind("<Return>", lambda _e: self._commit_comp_size())
            sp.bind("<FocusOut>", lambda _e: self._commit_comp_size())
        self._vsep(eb).pack(side="left", padx=S(10))
        self.edit_undo_btn = self._ibtn(eb, "undo", self.on_undo, "撤销 (Ctrl+Z)")
        self.edit_redo_btn = self._ibtn(eb, "redo", self.on_redo, "重做 (Ctrl+Y)")
        self.edit_undo_btn.pack(side="left")
        self.edit_redo_btn.pack(side="left")
        self.comp_cancel_btn = ttk.Button(eb, text="取消", command=self.on_cancel_component, takefocus=False)
        self.comp_save_btn = ttk.Button(eb, text="保存", command=self.on_save_component, style=self._accent_style, takefocus=False)
        self.comp_cancel_btn.pack(side="right", padx=(S(6), S(8)))
        self.comp_save_btn.pack(side="right")
        self._tip(self.comp_save_btn, "保存到「我的组件」并回到整屏")
        self._tip(self.comp_cancel_btn, "放弃修改，回到整屏")

    # -- 侧栏 ---------------------------------------------------------------
    def _build_sidebar(self) -> None:
        S, pal = self.S, self._pal
        sb = self.sidebar
        sb.configure(width=S(self._ui["left_w"]))
        sw = S(SASH_PX)
        # 右缘：细拖动条（拖动时只画预览线，松手才改宽度）
        self.side_sash = tk.Frame(sb, width=sw, bg=pal["bg"], cursor="sb_h_double_arrow", bd=0, highlightthickness=0)
        self.side_sash.pack_propagate(False)
        self.side_sash.place(relx=1.0, x=0, y=0, relheight=1, anchor="ne")
        tk.Frame(self.side_sash, width=1, bg=pal["border"]).pack(side="right", fill="y")
        # 预览线画在顶层窗口上：嵌在主窗口侧栏外壳里时，外壳只有当前宽度，画在 sb.master 会被裁掉
        self._side_drag = SashDrag(self.side_sash, sb.winfo_toplevel(), "v", self._clamp_side_pos, self._commit_side_pos,
                                   pal["accent"])
        body = tk.Frame(sb, bg=pal["bg"], bd=0, highlightthickness=0)
        body.place(x=0, y=0, relwidth=1, relheight=1, width=-sw)
        self.side_body = body
        self.top_area = tk.Frame(body, bg=pal["bg"], bd=0, highlightthickness=0)
        self.vsash = tk.Frame(body, bg=pal["bg"], cursor="sb_v_double_arrow", bd=0, highlightthickness=0)
        tk.Frame(self.vsash, height=1, bg=pal["border"]).pack(fill="x", pady=(S(SASH_PX) // 2, 0))
        self.layer_area = tk.Frame(body, bg=pal["bg"], bd=0, highlightthickness=0)
        self._vdrag = SashDrag(self.vsash, body, "h", self._clamp_split_pos, self._commit_split_pos, pal["accent"])
        self._apply_split()
        self.lib = LibraryPanel(self, self.top_area)
        self.page_lib = self.lib.outer
        self.page_lib.place(x=0, y=0, relwidth=1, relheight=1)
        self.add_btns = self.lib.add_btns
        self._build_layers(self.layer_area)
        self._build_props_page(self.layers.panel_body)
        self._page = "lib"

    @property
    def sidebar_page(self) -> str:
        """侧栏上半部永远是组件库（属性在下面图层列表里、选中行的正下方展开）。"""
        return "library"

    def _build_props_page(self, host) -> None:
        """属性面板：放在图层列表里选中行的正下方（手风琴）。里面是 标题行 + 动作条 + 存为组件 + 属性表单。"""
        S, pal = self.S, self._pal
        hdr = tk.Frame(host, bg=pal["bg"])
        hdr.pack(fill="x", padx=S(8), pady=(S(6), S(2)))
        self.collapse_btn = ttk.Button(hdr, text="收起 ▴", command=self.on_back_to_library, takefocus=False,
                                       style=self._compact_style)
        self.collapse_btn.pack(side="right")
        self._tip(self.collapse_btn, "收起属性（再点一次这一行、Esc、点画布空白处也可以）")
        self.insp_title = self._lbl(hdr, "", bold=True, anchor="w")
        self.insp_title.pack(side="left", fill="x", expand=True)
        # 常驻动作条：不可用就置灰，不再时有时无
        bar = tk.Frame(host, bg=pal["bg"])
        bar.pack(fill="x", padx=S(6), pady=(S(4), 0))
        r1 = tk.Frame(bar, bg=pal["bg"])
        r1.pack(fill="x")
        self.align_btns, self.dist_btns, self.z_btns = {}, {}, {}
        for edge, icon, tip in ALIGN_BUTTONS:
            b = self._ibtn(r1, icon, lambda e=edge: self.on_align(e), tip + "（多选对齐到选区）", compact=True)
            b.pack(side="left")
            self.align_btns[edge] = b
        self._vsep(r1).pack(side="left", padx=S(4))
        for axis, icon, tip in DIST_BUTTONS:
            b = self._ibtn(r1, icon, lambda a=axis: self.on_distribute(a), tip, compact=True)
            b.pack(side="left")
            self.dist_btns[axis] = b
        r2 = tk.Frame(bar, bg=pal["bg"])
        r2.pack(fill="x", pady=(S(2), 0))
        self.group_btn = self._ibtn(r2, "group", self.on_group, "编组 (Ctrl+G)", compact=True)
        self.ungroup_btn = self._ibtn(r2, "ungroup", self.on_ungroup, "解组 (Ctrl+Shift+G)", compact=True)
        self.group_btn.pack(side="left")
        self.ungroup_btn.pack(side="left")
        self._vsep(r2).pack(side="left", padx=S(4))
        zfn = {"front": lambda: self.controller.bring_to_front(), "fwd": lambda: self.controller.bring_forward(),
               "back": lambda: self.controller.send_backward(), "bottom": lambda: self.controller.send_to_back()}
        for key, icon, tip in Z_BUTTONS:
            b = self._ibtn(r2, icon, lambda f=zfn[key]: self._act(f), tip, compact=True)
            b.pack(side="left")
            self.z_btns[key] = b
        self.save_card_btn = ttk.Button(host, text="存为组件", command=self.on_save_card, takefocus=False)
        self.save_card_btn.pack(fill="x", padx=S(8), pady=(S(4), S(4)))
        self._tip(self.save_card_btn, "把选中的元素存进组件库的「我的组件」")
        self._sep(host).pack(fill="x", pady=(0, S(2)))
        self.insp = tk.Frame(host, bg=pal["bg"], bd=0, highlightthickness=0)
        self.insp.pack(fill="x")
        self.insp_scroll = _FormHost(self.insp, self.layers.scroll)

    def on_back_to_library(self) -> None:
        """收起属性（清除选中）。"""
        self.controller.clear_selection()
        self.refresh()

    def _build_layers(self, host) -> None:
        """图层区：标题 + 自绘的可滚动行列表（缩略图 / 名称 / 显隐 / 锁），选中行下方是属性面板。"""
        S, pal = self.S, self._pal
        self._lbl(host, "图层", bold=True, muted=True, small=True).pack(anchor="w", padx=S(10), pady=(S(4), S(2)))
        self.layers = LayerList(self, host)
        self.layers.scroll.outer.bind("<Map>", lambda _e: self._schedule_layer_thumbs(), add="+")

    # -- 侧栏宽度 / 上下分隔：拖动时画预览线，松手才应用 --------------------------
    def _side_x(self) -> int:
        host = self.sidebar.master
        return self.sidebar.winfo_rootx() - host.winfo_rootx()

    def _clamp_side_pos(self, pos: float) -> float:
        sw, x0 = self.S(SASH_PX), self._side_x()
        return max(x0 + self.S(UI_LEFT[0]) - sw, min(x0 + self.S(UI_LEFT[1]) - sw, pos))

    def _commit_side_pos(self, pos: float) -> None:
        self.set_sidebar_width_px(pos - self._side_x() + self.S(SASH_PX))

    def set_sidebar_width_px(self, px: float) -> None:
        w = max(UI_LEFT[0], min(UI_LEFT[1], int(round(px / self.ui_scale))))
        self.sidebar.configure(width=self.S(w))
        self._save_ui(left_w=w)
        cb = getattr(self, "on_sidebar_width", None)   # 主窗口：侧栏外壳跟着改宽
        if callable(cb):
            try:
                cb(w)
            except Exception:  # noqa: BLE001
                log.exception("on_sidebar_width failed")

    def _clamp_split_pos(self, pos: float) -> float:
        h = self.side_body.winfo_height()
        if h <= 1:
            return pos
        return max(UI_SPLIT[0] * h, min(UI_SPLIT[1] * h, pos))

    def _commit_split_pos(self, pos: float) -> None:
        h = self.side_body.winfo_height()
        if h > 1:
            self.set_sidebar_split(pos / h)

    def set_sidebar_split(self, ratio: float) -> None:
        r = round(max(UI_SPLIT[0], min(UI_SPLIT[1], float(ratio))), 3)
        self._save_ui(sidebar_split=r)
        self._apply_split()

    def _apply_split(self) -> None:
        r, sh = self._ui["sidebar_split"], self.S(SASH_PX)
        self.top_area.place(x=0, y=0, relwidth=1, relheight=r)
        self.vsash.place(x=0, rely=r, relwidth=1, height=sh)
        self.layer_area.place(x=0, rely=r, y=sh, relwidth=1, relheight=1 - r, height=-sh)

    def _apply_sidebar_prefs(self) -> None:
        self.sidebar.configure(width=self.S(self._ui["left_w"]))
        self._apply_split()

    def _classic_options(self) -> list[tuple[str, str]]:
        names = dict(self._safe(lambda: list(self.controller.element_types()), []))
        if "classic" not in names:
            return []
        try:
            import studio_model as sm
            fn = getattr(sm, "classic_panel_options", None)
            return list(fn()) if fn else []
        except Exception:  # noqa: BLE001
            return []

    # -- 中间画布 -----------------------------------------------------------
    def _build_canvas(self) -> None:
        S, pal = self.S, self._pal
        self.center.rowconfigure(0, weight=1)
        self.center.columnconfigure(0, weight=1)
        cv = tk.Canvas(self.center, bg=pal["stage"], bd=0, highlightthickness=0, takefocus=True)
        self.canvas = cv
        self._hsb = ttk.Scrollbar(self.center, orient="horizontal", command=cv.xview)
        self._vsb = ttk.Scrollbar(self.center, orient="vertical", command=cv.yview)
        cv.grid(row=0, column=0, sticky="nsew")
        cv.configure(xscrollcommand=lambda a, b: self._auto_sb(self._hsb, a, b, 1, 0, "ew"),
                     yscrollcommand=lambda a, b: self._auto_sb(self._vsb, a, b, 0, 1, "ns"))
        self._shadow_id = cv.create_rectangle(0, 0, 0, 0, fill="#000000", outline="", stipple="gray25")
        self._paper_id = cv.create_image(0, 0, anchor="nw")
        self._border_id = cv.create_rectangle(0, 0, 0, 0, outline="#111111", width=1)
        cv.bind("<Configure>", self._on_canvas_configure)
        cv.bind("<ButtonPress-1>", self._on_press)
        cv.bind("<B1-Motion>", self._on_motion)
        cv.bind("<ButtonRelease-1>", self._on_release)
        cv.bind("<Motion>", self._on_hover)
        cv.bind("<Leave>", self._on_leave)
        cv.bind("<Double-Button-1>", self._on_double)
        cv.bind("<Button-3>", self._on_context)
        cv.bind("<Key>", self._on_key)
        cv.bind("<MouseWheel>", self._on_wheel)
        cv.bind("<ButtonPress-2>", self._on_pan_press)
        cv.bind("<B2-Motion>", self._on_pan_motion)
        cv.bind("<ButtonRelease-2>", self._on_pan_release)
        cv.bind("<KeyPress-space>", self._on_space_down)
        cv.bind("<KeyRelease-space>", self._on_space_up)
        self.canvas_menu = tk.Menu(self.frame, tearoff=0)
        self.iso_banner = tk.Label(cv, text="正在编辑组 · Esc 退出", bg=pal["accent"], fg="#ffffff",
                                   font=(FONT, 9, "bold"), padx=S(10), pady=S(2))

    def _auto_sb(self, sb, first, last, row, col, sticky):
        sb.set(first, last)
        if float(first) <= 0.0 and float(last) >= 1.0:
            sb.grid_remove()
        else:
            sb.grid(row=row, column=col, sticky=sticky)

    # -- 底栏 ---------------------------------------------------------------
    def _build_bottom(self) -> None:
        S, pal = self.S, self._pal
        bot = tk.Frame(self.main, bg=pal["bg"], bd=0, highlightthickness=0)
        bot.grid(row=4, column=0, sticky="ew", padx=S(10), pady=S(6))
        self.bottom = bot
        self.size_var = tk.StringVar(value=f"-- / {MAX_COMPRESSED // 1024} KB")
        self.size_label = tk.Label(bot, textvariable=self.size_var, bg=pal["bg"], fg=pal["fg"], font=(FONT, 9, "bold"))
        self.size_label.pack(side="left")
        self.render_status_var = tk.StringVar()
        self.render_status_label = tk.Label(bot, textvariable=self.render_status_var, bg=pal["bg"], fg=pal["muted"],
                                            font=(FONT, 9))
        self.render_status_label.pack(side="left", padx=(S(10), 0))
        # 推送：一个按钮 + 旁边小箭头菜单「刷新数据后推送」
        pf = tk.Frame(bot, bg=pal["bg"])
        pf.pack(side="right", padx=(S(6), 0))
        self.push_btn = ttk.Button(pf, text="推送", command=lambda: self.on_push_clicked(refresh=False),
                                   style=self._accent_style, takefocus=False)
        self.push_btn.pack(side="left")
        # 普通按钮 + 手动弹菜单：ttk.Menubutton 自带指示箭头，再写 ▾ 会出现两个箭头
        self.push_menu_btn = ttk.Button(pf, text="▾", width=2, takefocus=False)
        self.push_menu = tk.Menu(self.push_menu_btn, tearoff=0)
        self.push_menu.add_command(label="刷新数据后推送", command=lambda: self.on_push_clicked(refresh=True))

        def post_push_menu(b=self.push_menu_btn):
            try:
                self.push_menu.tk_popup(b.winfo_rootx(), b.winfo_rooty() + b.winfo_height())
            finally:
                self.push_menu.grab_release()
        self.push_menu_btn.configure(command=post_push_menu)
        self.push_menu_btn.pack(side="left", padx=(S(1), 0))
        self._tip(self.push_btn, "推送到屏幕（数据未变则不闪屏）")
        self._tip(self.push_menu_btn, "更多推送方式：刷新数据后推送")
        tk.Label(bot, textvariable=self.action_status_var, bg=pal["bg"], fg=pal["muted"], font=(FONT, 9),
                 anchor="e").pack(side="right", fill="x", expand=True, padx=(S(10), S(6)))

    # -- 界面偏好 -----------------------------------------------------------
    @staticmethod
    def _clean_ui(d) -> dict:
        d = d if isinstance(d, dict) else {}
        try:
            lw = int(round(float(d.get("left_w"))))
        except (TypeError, ValueError):
            lw = None
        if lw is None or lw == LEGACY_LEFT_W:
            lw = UI_LEFT[2]
        try:
            sp = float(d.get("sidebar_split"))
        except (TypeError, ValueError):
            sp = UI_SPLIT[2]
        if abs(sp - LEGACY_SPLIT) < 1e-6:
            sp = UI_SPLIT[2]
        raw = d.get("collapsed")
        collapsed = list(dict.fromkeys(str(x) for x in raw)) if isinstance(raw, (list, tuple)) else []
        return {"left_w": max(UI_LEFT[0], min(UI_LEFT[1], lw)),
                "sidebar_split": round(max(UI_SPLIT[0], min(UI_SPLIT[1], sp)), 3),
                "collapsed": collapsed}

    def _save_ui(self, **kw) -> None:
        """把界面偏好（left_w / sidebar_split / collapsed）写回 studio_cfg["ui"]。"""
        changed = {k: v for k, v in kw.items() if self._ui.get(k) != v}
        if not changed:
            return
        self._ui.update(changed)
        setter = getattr(self.controller, "set_ui_prefs", None)
        if callable(setter):
            try:
                setter(**changed)
            except Exception:  # noqa: BLE001
                log.debug("set_ui failed", exc_info=True)
        if not self._closed:
            self._schedule_change()

    def _config(self) -> dict:
        """controller.to_config() 加上界面偏好 ui。"""
        cfg = self.controller.to_config()
        ui = dict(cfg.get("ui") or {}) if isinstance(cfg.get("ui"), dict) else {}
        ui.update(self._ui)
        cfg["ui"] = ui
        return cfg

    # ================================================================== 刷新
    def refresh(self, *, force: bool = False, notify: bool = True, immediate: bool = True,
                defer_inspector: bool = False) -> None:
        """按 controller 当前状态同步界面，按需：图片只在 version 变化（或 force）时重渲染；
        侧栏上半部是组件库（只在库签名变化时重建）；属性在图层列表里选中行的正下方展开，同一对象只同步数值。"""
        if self._closed:
            return
        c = self.controller
        if self._sync_edit_mode():
            force = True
            immediate = True
        if force or c.version != self._rendered_version:
            if immediate:
                self._do_render(notify=notify)
            else:
                self._request_render()
        self._refresh_layout_box()
        self._refresh_toolbar_state()
        self._refresh_layers()
        if c.selection:
            if defer_inspector:
                if self._insp_job is None:
                    self._insp_job = self.frame.after_idle(self._deferred_inspector)
            else:
                self._refresh_inspector()
        if not self._dragging:
            self.lib.refresh()
        self._seen_sel = tuple(c.selection)
        self._seen_iso = self._isolated()
        self._sync_iso_banner()
        self._draw_overlay()

    def _deferred_inspector(self) -> None:
        self._insp_job = None
        if not self._closed and self.controller.selection:
            self._refresh_inspector()

    def _poll(self) -> None:
        self._poll_job = None
        try:
            if self._closed or not self.frame.winfo_exists():
                return
            c = self.controller
            if not self._dragging and (c.version != self._rendered_version or tuple(c.selection) != self._seen_sel
                                       or self._isolated() != self._seen_iso):
                self.refresh()
        except Exception:  # noqa: BLE001
            log.debug("poll failed", exc_info=True)
        try:
            self._poll_job = self.frame.after(POLL_MS, self._poll)
        except Exception:  # noqa: BLE001
            pass

    # -- 渲染 ---------------------------------------------------------------
    def _request_render(self) -> None:
        """拖动中的节流渲染：距上次渲染不足 50ms 就排一个尾部任务。"""
        wait_ms = RENDER_INTERVAL_MS - (time.monotonic() - self._last_render_t) * 1000.0
        if wait_ms <= 0:
            self._cancel(self._render_job)
            self._render_job = None
            self._do_render(notify=False, fast=self._dragging)
        elif self._render_job is None:
            self._render_job = self.frame.after(int(wait_ms) + 1, self._render_job_fire)

    def _render_job_fire(self) -> None:
        self._render_job = None
        if not self._closed:
            self._do_render(notify=False, fast=self._dragging)

    def _cancel(self, job) -> None:
        if job is not None:
            try:
                self.frame.after_cancel(job)
            except Exception:  # noqa: BLE001
                pass

    def _render_call(self, refresh_data: bool, fast: bool) -> dict:
        """fast=True（拖动中）：跳过压缩，用上次完整结果的体积；后端还不认 fast 时退回完整渲染。"""
        c = self.controller
        if fast and not self._no_fast:
            try:
                return c.render(refresh_data=refresh_data, fast=True)
            except TypeError:
                self._no_fast = True
        return c.render(refresh_data=refresh_data)

    def _do_render(self, *, notify: bool = True, refresh_data: bool = False, fast: bool = False) -> dict | None:
        self._cancel(self._render_job)
        self._render_job = None
        try:
            res = self._render_call(refresh_data, fast)
        except Exception as e:  # noqa: BLE001
            log.exception("render failed")
            self.render_status_var.set(f"渲染失败：{e}")
            self.render_status_label.configure(fg=self._pal["err"])
            return None
        self._last_res = res
        self._last_render_t = time.monotonic()
        self._rendered_version = self.controller.version
        self._preview_img = res.get("preview")
        self._paint_preview()
        self._schedule_layer_thumbs()
        self._update_bottom(res)
        if notify and self._rendered_version != self._emitted_version and not self._dragging:
            self._schedule_change()
        return res

    def _update_bottom(self, res: dict) -> None:
        pal = self._pal
        if self._editing:
            self.size_var.set(str(res.get("status_text", "") or "") or "组件")
            self.size_label.configure(fg=pal["fg"])
            self.render_status_var.set(f"{HINT_EDITING}，不能推送")
            self.render_status_label.configure(fg=pal["accent"])
            return
        size = int(res.get("size_bytes", 0) or 0)
        mx = int(res.get("max_bytes", MAX_COMPRESSED) or MAX_COMPRESSED)
        fits = bool(res.get("fits_32k", True))
        near = fits and size >= NEAR_LIMIT * mx
        self.size_var.set(format_size(size, mx) + ("（接近上限）" if near else ""))
        self.size_label.configure(fg=pal["err"] if not fits else pal["warn"] if near else pal["fg"])
        level = res.get("status_level", "ok")
        self.render_status_var.set(str(res.get("status_text", "") or "") if level != "ok" else "")
        self.render_status_label.configure(
            fg={"error": pal["err"], "warn": pal["warn"]}.get(level, pal["muted"]))

    def _schedule_change(self) -> None:
        if self._editing:  # 组件编辑中不向外发整屏配置，退出编辑后再发
            return
        self._cancel(self._change_job)
        self._change_job = self.frame.after(CHANGE_DEBOUNCE_MS, self._emit_change)

    def _emit_change(self) -> None:
        self._change_job = None
        c = self.controller
        if self._dragging:   # 拖动中不做完整渲染、不往外发半截配置：推迟到松手后
            self._change_job = self.frame.after(CHANGE_DEBOUNCE_MS, self._emit_change)
            return
        if self._rendered_version != c.version or self._last_res is None or self._last_res.get("fast"):
            self._do_render(notify=False)
        self._emitted_version = c.version
        if self._editing:
            return
        if callable(self.on_change) and self._last_res is not None:
            try:
                self.on_change(self._config(), self._last_res)
            except Exception:  # noqa: BLE001
                log.exception("on_change failed")

    def flush_change(self) -> None:
        """立刻发出还在防抖里的 on_change（测试 / 关闭窗口时用）。"""
        if self._change_job is not None:
            self._cancel(self._change_job)
            self._emit_change()

    # -- 画布几何 -----------------------------------------------------------
    def _on_canvas_configure(self, _e=None) -> None:
        """画布尺寸变了：倍率 / 逻辑尺寸没变就只挪坐标（叠加物跟着 move），不重缩放贴图、不重画叠加物。"""
        if self._layout_canvas():
            self._paint_preview()
            self._draw_overlay()

    def _canvas_dims(self) -> tuple[int, int]:
        """当前画布逻辑尺寸：整屏 400×300，组件编辑模式下是组件尺寸。"""
        sz = self._safe(lambda: getattr(self.controller, "canvas_size", None))
        try:
            return int(sz[0]), int(sz[1])
        except Exception:  # noqa: BLE001
            return CANVAS_W, CANVAS_H

    def _layout_canvas(self) -> bool:
        """重算倍率和纸张位置。返回「倍率 / 逻辑尺寸是否变了」（变了才需要重画贴图和叠加物）。"""
        cv = self.canvas
        vw, vh = max(1, cv.winfo_width()), max(1, cv.winfo_height())
        m = self.S(STAGE_MARGIN)
        cw, ch = self._canvas_dims()
        if self._zoom_mode == "fit":
            raw = min((vw - 2 * m) / cw, (vh - 2 * m) / ch)
            s = min(FIT_MAX_EDIT if self._editing else FIT_MAX, max(1.0, math.floor(raw / FIT_STEP + 1e-6) * FIT_STEP))
        else:
            s = float(self._zoom_mode)
        pw, ph = int(round(cw * s)), int(round(ch * s))
        rw, rh = max(vw, pw + 2 * m), max(vh, ph + 2 * m)
        ox, oy = (rw - pw) // 2, (rh - ph) // 2
        key = (s, cw, ch)
        rescaled = key != self._geom_key
        dx, dy = ox - self._ox, oy - self._oy
        self._geom_key = key
        self._scale, self._cw, self._ch = s, cw, ch
        self._ox, self._oy, self._rw, self._rh = ox, oy, rw, rh
        if self._sr != (rw, rh):
            self._sr = (rw, rh)
            cv.configure(scrollregion=(0, 0, rw, rh))
        if rescaled or dx or dy:
            cv.coords(self._paper_id, ox, oy)
            cv.coords(self._shadow_id, ox + 3, oy + 4, ox + pw + 3, oy + ph + 4)
            cv.coords(self._border_id, ox - 1, oy - 1, ox + pw, oy + ph)
            if not rescaled:
                cv.move("ov", dx, dy)
        return rescaled

    def _paint_preview(self) -> None:
        """把预览图画到贴图上：同样的图 + 同样的像素尺寸不重画；尺寸没变用 paste 复用 PhotoImage。"""
        img = self._preview_img
        if img is None:
            return
        from PIL import ImageTk
        self._layout_canvas()
        s = self._scale
        size = (int(round(self._cw * s)), int(round(self._ch * s)))
        if self._painted is not None and self._painted[0] is img and self._painted[1] == size:
            return
        self._painted = (img, size)
        big = img if size == img.size else img.resize(size, Image.NEAREST)
        ph = self._photo
        if ph is not None and (ph.width(), ph.height()) == size:
            ph.paste(big)
            return
        self._photo = ImageTk.PhotoImage(big, master=self.canvas)
        self._photo_builds += 1
        self.canvas.itemconfigure(self._paper_id, image=self._photo)

    @property
    def scale(self) -> float:
        return self._scale

    def canvas_to_logical(self, cx: float, cy: float) -> tuple[float, float]:
        """画布控件坐标（已含滚动偏移）→ 逻辑像素（0..400 / 0..300）。"""
        return (cx - self._ox) / self._scale, (cy - self._oy) / self._scale

    def logical_to_canvas(self, x: float, y: float) -> tuple[float, float]:
        return self._ox + x * self._scale, self._oy + y * self._scale

    def _event_logical(self, e) -> tuple[int, int]:
        cx, cy = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        lx, ly = self.canvas_to_logical(cx, cy)
        half = 0.5 / self._scale  # 小数倍率下按最近的屏幕像素取整，避免来回抖 1px
        return int(math.floor(lx + half)), int(math.floor(ly + half))

    def _sync_zoom_label(self) -> None:
        mode = self._zoom_mode
        for lbl, val in ZOOM_CHOICES:
            if val == mode:
                self.zoom_var.set(lbl)
                return
        self.zoom_var.set(f"{float(mode):g}×")

    def _on_zoom_selected(self, _e=None) -> None:
        label = self.zoom_var.get()
        for lbl, val in ZOOM_CHOICES:
            if lbl == label:
                self._zoom_mode = val
        self.zoom_box.selection_clear()
        self._on_canvas_configure()

    def set_zoom(self, mode, anchor: tuple[int, int] | None = None) -> None:
        """mode: "fit" 或 ZOOM_CHOICES 里的倍率（任意正数也行）。anchor=(x, y) 是画布控件内的鼠标位置：
        缩放后让鼠标下面的那个逻辑点留在原地（以鼠标为中心缩放）。"""
        cv = self.canvas
        pt = None
        if anchor is not None:
            pt = self.canvas_to_logical(cv.canvasx(anchor[0]), cv.canvasy(anchor[1]))
        self._zoom_mode = mode
        self._sync_zoom_label()
        self._on_canvas_configure()
        if pt is not None:
            cx, cy = self.logical_to_canvas(*pt)
            cv.xview_moveto(max(0.0, (cx - anchor[0]) / max(1, self._rw)))
            cv.yview_moveto(max(0.0, (cy - anchor[1]) / max(1, self._rh)))

    def zoom_step(self, direction: int, anchor: tuple[int, int] | None = None) -> None:
        """按档位放大（direction>0）/ 缩小：从当前实际倍率走到相邻的一档。"""
        steps = [v for _, v in ZOOM_CHOICES if v != "fit"]
        cur = self._scale
        if direction > 0:
            nxt = next((v for v in steps if v > cur + 1e-6), steps[-1])
        else:
            nxt = next((v for v in reversed(steps) if v < cur - 1e-6), steps[0])
        self.set_zoom(nxt, anchor=anchor)

    def _on_wheel(self, e):
        if e.state & 0x4:
            self.zoom_step(1 if e.delta > 0 else -1, anchor=(e.x, e.y))
        else:
            first, last = self.canvas.yview()
            if first > 0.0 or last < 1.0:
                self.canvas.yview_scroll(-2 if e.delta > 0 else 2, "units")
        return "break"

    # -- 平移：按住空格或中键拖动 ---------------------------------------------
    def _on_space_down(self, _e=None):
        if not self._space:
            self._space = True
            self.canvas.configure(cursor="fleur")
        return "break"

    def _on_space_up(self, _e=None):
        self._space = False
        self._panning = False
        self.canvas.configure(cursor="")
        return "break"

    def _on_pan_press(self, e) -> None:
        self.canvas.scan_mark(e.x, e.y)
        self._panning = True

    def _on_pan_motion(self, e) -> None:
        if self._panning:
            self.canvas.scan_dragto(e.x, e.y, gain=1)

    def _on_pan_release(self, _e=None) -> None:
        self._panning = False

    # -- 组件库拖到画布：放置预览框 / 落点 -----------------------------------------
    def _canvas_pointer(self, x_root: int, y_root: int):
        """屏幕坐标落在画布控件内就返回对应的逻辑坐标，否则 None。"""
        cv = self.canvas
        ex, ey = x_root - cv.winfo_rootx(), y_root - cv.winfo_rooty()
        if 0 <= ex < cv.winfo_width() and 0 <= ey < cv.winfo_height():
            return self.canvas_to_logical(cv.canvasx(ex), cv.canvasy(ey))
        return None

    def card_drop_origin(self, card: dict, lx: float, ly: float) -> tuple[int, int]:
        """卡片中心放在鼠标位置时的左上角逻辑坐标（夹到画布内）。"""
        w, h = int(card.get("w", 0) or 0), int(card.get("h", 0) or 0)
        x = max(0, min(max(0, self._cw - w), int(round(lx - w / 2))))
        y = max(0, min(max(0, self._ch - h), int(round(ly - h / 2))))
        return x, y

    def update_drop_preview(self, card: dict, x_root: int, y_root: int) -> None:
        cv = self.canvas
        pt = self._canvas_pointer(x_root, y_root)
        cv.delete("drop")
        if pt is None:
            return
        x, y = self.card_drop_origin(card, *pt)
        x0, y0 = self.logical_to_canvas(x, y)
        s = self._scale
        acc = self._pal["accent"]
        cv.create_rectangle(x0, y0, x0 + int(card.get("w", 0)) * s, y0 + int(card.get("h", 0)) * s, outline=acc,
                            fill=acc, stipple="gray25", width=2, dash=(5, 3), tags="drop")

    def hide_drop_preview(self) -> None:
        self.canvas.delete("drop")

    def drop_card(self, card: dict, x_root: int, y_root: int) -> bool:
        """松手：落在画布内就把卡片插到那里（松手位置 = 卡片中心）。"""
        pt = self._canvas_pointer(x_root, y_root)
        if pt is None:
            return False
        x, y = self.card_drop_origin(card, *pt)
        self.on_insert_card(card["id"], x, y)
        return True

    # -- 叠加物 -------------------------------------------------------------
    def _draw_overlay(self) -> None:
        cv = self.canvas
        cv.delete("ov")
        c, pal = self.controller, self._pal
        acc = pal["accent"]
        s = self._scale
        L = self.logical_to_canvas
        sel = list(c.selection)
        # 隔离编辑：组外元素蒙一层白色 stipple，组的外框画虚线
        iso = self._isolated()
        if iso:
            for eid in self._safe(lambda: list(c.dimmed_ids()), []) or []:
                el = c.get(eid)
                if el:
                    x0, y0 = L(el["x"], el["y"])
                    cv.create_rectangle(x0, y0, x0 + el["w"] * s, y0 + el["h"] * s, fill="#ffffff", outline="",
                                        stipple="gray50", tags=("ov", "dim"))
            box = self._group_bbox(iso)
            if box:
                x0, y0 = L(box[0], box[1])
                cv.create_rectangle(x0, y0, x0 + box[2] * s, y0 + box[3] * s, outline=acc, dash=(6, 3), width=1,
                                    tags="ov")
        # 悬停（鼠标在画布元素上，或在图层行上）
        hov = self._layer_hover_id or self._hover_id
        if hov and hov not in sel:
            el = c.get(hov)
            if el:
                x0, y0 = L(el["x"], el["y"])
                cv.create_rectangle(x0, y0, x0 + el["w"] * s, y0 + el["h"] * s, outline=acc, dash=(3, 3), width=1, tags="ov")
        # 选择框
        if sel:
            if len(sel) > 1:
                for eid in sel:
                    el = c.get(eid)
                    if el:
                        x0, y0 = L(el["x"], el["y"])
                        cv.create_rectangle(x0, y0, x0 + el["w"] * s, y0 + el["h"] * s, outline=acc, width=1, tags="ov")
            bb = self._safe(c.selection_bbox)
            if bb:
                bx, by, bw, bh = bb
                x0, y0 = L(bx, by)
                x1, y1 = x0 + bw * s, y0 + bh * s
                single = len(sel) == 1
                groups = {(c.get(i) or {}).get("group") for i in sel}
                whole_group = len(groups) == 1 and None not in groups
                cv.create_rectangle(x0, y0, x1, y1, outline=acc, width=2 if single else 1,
                                    dash=() if single or whole_group else (4, 3), tags="ov")
                locked = any((c.get(i) or {}).get("locked") for i in sel)
                fixed = single and self._is_fixed(c.get(sel[0]))
                if (single or whole_group) and not locked and not fixed:
                    hs = self.S(4)
                    xm, ym = (x0 + x1) / 2, (y0 + y1) / 2
                    pts = {"nw": (x0, y0), "n": (xm, y0), "ne": (x1, y0), "e": (x1, ym),
                           "se": (x1, y1), "s": (xm, y1), "sw": (x0, y1), "w": (x0, ym)}
                    for name in HANDLES:
                        px, py = pts[name]
                        cv.create_rectangle(px - hs, py - hs, px + hs, py + hs, fill="#ffffff", outline=acc, width=1.5,
                                            tags="ov")
        # 参考线
        top, bottom = L(0, 0)[1] - self.S(10), L(0, self._ch)[1] + self.S(10)
        left, right = L(0, 0)[0] - self.S(10), L(self._cw, 0)[0] + self.S(10)
        for axis, v in list(self._safe(lambda: c.drag_guides, []) or []):
            if axis == "v":
                x = L(v, 0)[0]
                cv.create_line(x, top, x, bottom, fill=pal["guide"], width=1, tags="ov")
            else:
                y = L(0, v)[1]
                cv.create_line(left, y, right, y, fill=pal["guide"], width=1, tags="ov")
        # 框选
        mq = self._safe(lambda: c.marquee)
        if mq:
            x0, y0 = L(min(mq[0], mq[2]), min(mq[1], mq[3]))
            x1, y1 = L(max(mq[0], mq[2]), max(mq[1], mq[3]))
            cv.create_rectangle(x0, y0, x1, y1, outline=acc, fill=acc, stipple="gray12", width=1, dash=(3, 2), tags="ov")
        cv.tag_raise("ov")

    # -- 画布事件 -----------------------------------------------------------
    def _isolated(self):
        return self._safe(lambda: getattr(self.controller, "isolated_group", None))

    def _group_bbox(self, gid) -> tuple[int, int, int, int] | None:
        els = [e for e in self.controller.elements() if e.get("group") == gid]
        if not els:
            return None
        x0 = min(e["x"] for e in els)
        y0 = min(e["y"] for e in els)
        return x0, y0, max(e["x"] + e["w"] for e in els) - x0, max(e["y"] + e["h"] for e in els) - y0

    def _sync_iso_banner(self) -> None:
        on = bool(self._isolated())
        if on == self._iso_banner_on:
            return
        self._iso_banner_on = on
        if on:
            self.iso_banner.place(relx=0.5, y=self.S(8), anchor="n")
            self.iso_banner.lift()
        else:
            self.iso_banner.place_forget()

    def exit_group(self) -> None:
        fn = getattr(self.controller, "exit_group", None)
        if callable(fn):
            fn()
        self.refresh()

    def _on_press(self, e) -> None:
        c = self.controller
        self.canvas.focus_set()
        self._hide_popups()
        if self._space:
            self._on_pan_press(e)
            return
        lx, ly = self._event_logical(e)
        shift = bool(e.state & 0x1)
        iso = self._isolated()
        if iso:  # 隔离编辑：点组外空白退出
            hit = self._safe(lambda: c.hit_test(lx, ly), (None, None))[0]
            box = self._group_bbox(iso)
            if hit is None and (box is None or not (box[0] <= lx <= box[0] + box[2] and box[1] <= ly <= box[1] + box[3])):
                self.exit_group()
                return
        self._press_xy = (e.x, e.y)
        self._moved = False
        self._press_hit = self._safe(lambda: c.hit_test(lx, ly), (None, None))[0]
        kind = c.begin_drag(lx, ly, additive=shift)
        self._drag_kind = kind
        self._dragging = bool(kind)
        self.refresh(immediate=False)

    def _on_motion(self, e) -> None:
        if self._panning:
            self.canvas.scan_dragto(e.x, e.y, gain=1)
            return
        if not self._drag_kind:
            return
        if abs(e.x - self._press_xy[0]) + abs(e.y - self._press_xy[1]) >= 3:
            self._moved = True
        lx, ly = self._event_logical(e)
        alt_mask = 0x20000 if sys.platform == "win32" else 0x8
        self.controller.update_drag(lx, ly, shift=bool(e.state & 0x1), alt=bool(e.state & alt_mask))
        self._draw_overlay()
        self._request_render()
        self._update_geometry_fields()

    def _on_release(self, e) -> None:
        if self._panning:
            self._panning = False
            return
        if not self._drag_kind:
            return
        c = self.controller
        c.end_drag()
        kind = self._drag_kind
        self._drag_kind = None
        self._dragging = False
        if (kind == "move" and not self._moved and not (e.state & 0x1) and self._press_hit
                and len(c.selection) > 1 and self._press_hit in c.selection and not self._isolated()):
            el = c.get(self._press_hit)
            if el and not el.get("group"):
                c.select([self._press_hit])
        self.refresh(force=True)

    def _on_hover(self, e) -> None:
        if self._dragging or self._space:
            return
        lx, ly = self._event_logical(e)
        eid, handle = self._safe(lambda: self.controller.hit_test(lx, ly), (None, None))
        cursor = HANDLE_CURSORS.get(handle or "", "") if eid else ""
        if self.canvas.cget("cursor") != cursor:
            self.canvas.configure(cursor=cursor)
        if eid != self._hover_id:
            self._hover_id = eid
            self.layers.set_hover(eid)      # 画布上悬停的元素，图层里对应行同步高亮
            self._draw_overlay()

    def _on_leave(self, _e=None) -> None:
        if self._hover_id is not None and not self._dragging:
            self._hover_id = None
            self.layers.set_hover(None)
            self._draw_overlay()

    def _on_double(self, e) -> None:
        """双击：编组 → 进入隔离编辑；文字元素 → 光标进属性里的文字框。"""
        lx, ly = self._event_logical(e)
        eid = self._safe(lambda: self.controller.hit_test(lx, ly), (None, None))[0]
        el = self.controller.get(eid) if eid else None
        if not el:
            return
        enter = getattr(self.controller, "enter_group", None)
        if el.get("group") and not self._isolated() and callable(enter):
            enter(eid)
            self.refresh()
            return
        if el.get("type") == "text":
            self.refresh()
            self.focus_text_input()

    def focus_text_input(self) -> bool:
        """把焦点放进检查器的文字输入框（双击文字元素时用）。"""
        w = self._primary_input
        if w is None:
            return False
        try:
            w.focus_set()
            if isinstance(w, tk.Text):
                w.tag_add("sel", "1.0", "end-1c")
                w.mark_set("insert", "end-1c")
            else:
                w.select_range(0, "end")
                w.icursor("end")
            return True
        except Exception:  # noqa: BLE001
            return False

    def _on_context(self, e) -> None:
        c = self.controller
        lx, ly = self._event_logical(e)
        eid = self._safe(lambda: c.hit_test(lx, ly), (None, None))[0]
        if eid and eid not in c.selection:
            c.select([eid])
            self.refresh()
        m = self._build_context_menu()
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _build_context_menu(self) -> "tk.Menu":
        """按当前选中重建右键菜单（单独成函数，测试可以直接读菜单项）。"""
        c = self.controller
        m = self.canvas_menu
        m.delete(0, "end")
        for ch in m.winfo_children():  # 上次的子菜单
            ch.destroy()
        sel = list(c.selection)
        n = len(sel)
        has = n > 0
        st = "normal" if has else "disabled"
        grouped = any((c.get(i) or {}).get("group") for i in sel)
        m.add_command(label="复制", accelerator="Ctrl+C", command=lambda: self._act(c.copy_selected), state=st)
        m.add_command(label="粘贴", accelerator="Ctrl+V", command=lambda: self._act(c.paste))
        m.add_command(label="复制一份", accelerator="Ctrl+D", command=lambda: self._act(c.duplicate_selected), state=st)
        m.add_command(label="删除", accelerator="Del", command=lambda: self._act(c.delete_selected), state=st)
        m.add_separator()
        z = tk.Menu(m, tearoff=0)
        for key, _icon, tip in Z_BUTTONS:
            fn = {"front": c.bring_to_front, "fwd": c.bring_forward, "back": c.send_backward, "bottom": c.send_to_back}[key]
            z.add_command(label=tip, command=lambda f=fn: self._act(f))
        m.add_cascade(label="层级", menu=z, state=st)
        a = tk.Menu(m, tearoff=0)
        for edge, _icon, tip in ALIGN_BUTTONS:
            a.add_command(label=tip, command=lambda ed=edge: self.on_align(ed))
        if n >= 3:
            a.add_separator()
            for axis, _icon, tip in DIST_BUTTONS:
                a.add_command(label=tip.split("（")[0], command=lambda ax=axis: self.on_distribute(ax))
        m.add_cascade(label="对齐", menu=a, state=st)
        m.add_command(label="编组", accelerator="Ctrl+G", command=self.on_group, state="normal" if n >= 2 else "disabled")
        m.add_command(label="解组", accelerator="Ctrl+Shift+G", command=self.on_ungroup, state="normal" if grouped else "disabled")
        m.add_separator()
        m.add_command(label="存为组件", command=self.on_save_card, state=st)
        if has and any((c.get(i) or {}).get("type") == "component" for i in sel):
            m.add_command(label="拆成元素", command=self.on_explode)
        return m

    def _on_key(self, e):
        c = self.controller
        k = e.keysym
        ctrl = bool(e.state & 0x4)
        shift = bool(e.state & 0x1)
        if ctrl:
            kl = k.lower()
            if kl == "c":
                c.copy_selected()
            elif kl == "v":
                c.paste()
            elif kl == "d":
                c.duplicate_selected()
            elif kl == "z":
                c.redo() if shift else c.undo()
            elif kl == "y":
                c.redo()
            elif kl == "g":
                c.ungroup_selected() if shift else c.group_selected()
            elif kl == "a":
                c.select_all()
            else:
                return None
        elif k in ("Delete", "BackSpace"):
            c.delete_selected()
        elif k == "Escape":
            if self.lib.cancel_drag():
                pass
            elif self._isolated():
                c.exit_group()
            else:
                c.clear_selection()
        elif k in ("Left", "Right", "Up", "Down") and e.widget is self.canvas:
            step = 10 if shift else 1
            dx = {"Left": -step, "Right": step}.get(k, 0)
            dy = {"Up": -step, "Down": step}.get(k, 0)
            c.nudge(dx, dy)
        else:
            return None
        self.refresh()
        return "break"

    # ------------------------------------------------------------------ 工具栏动作
    def _act(self, fn, *a, **kw):
        res = fn(*a, **kw)
        self.refresh()
        return res

    def on_undo(self) -> None:
        self._act(self.controller.undo)

    def on_redo(self) -> None:
        self._act(self.controller.redo)

    def on_align(self, edge: str) -> None:
        self._act(self.controller.align, edge)

    def on_distribute(self, axis: str) -> None:
        self._act(self.controller.distribute, axis)

    def on_group(self) -> None:
        self._act(self.controller.group_selected)

    def on_ungroup(self) -> None:
        self._act(self.controller.ungroup_selected)

    def on_explode(self) -> None:
        self._act(self.controller.explode_selected)

    def on_snap_toggle(self) -> None:
        self.controller.set_snap(bool(self.snap_var.get()))

    def on_add_element(self, type_: str) -> None:
        self._act(self.controller.add_element, type_)
        self.canvas.focus_set()

    def on_insert_card(self, card_id: str, x: int | None = None, y: int | None = None) -> None:
        """把组件库里的卡片插到画布：x, y 是卡片左上角逻辑坐标，不给就放默认位置（居中）。"""
        self._act(self.controller.insert_card, card_id, x, y)
        self.canvas.focus_set()

    def on_sample_toggle(self) -> None:
        fn = getattr(self.controller, "set_sample_data", None)
        if not callable(fn):
            self.sample_var.set(False)
            self.set_status("当前版本还不支持示例数据")
            return
        fn(bool(self.sample_var.get()))
        self._thumb_inval_t = time.monotonic()
        self.lib.invalidate_thumbs()
        self.refresh(force=True)
        self.set_status("已切到示例数据" if self.sample_var.get() else "已切回实时数据")

    def on_set_refresh(self, v) -> None:
        self._act(self.controller.set_refresh_min, v)

    def on_set_grid(self, step: int) -> None:
        self.controller.set_snap(bool(self.controller.snap_enabled), step)
        self.grid_var.set(self.controller.grid_step)

    def on_save_card(self) -> None:
        """把选中的元素存为「我的组件」。"""
        c = self.controller
        if not c.selection:
            self.set_status("先选中要保存的元素")
            return
        name = self._ask_text("存为组件", "我的组件")
        if not name:
            return
        card = self._act(c.save_selection_as_card, name)
        if card:
            self.lib.expand("mine")
        self.set_status(f"已存为组件「{name}」，在组件库的「我的组件」里" if card else "保存组件失败")

    def library_groups(self) -> list[dict]:
        """组件库分组：controller.library_groups() 的原样结果。"""
        return list(self._safe(lambda: self.controller.library_groups(), []) or [])

    # -- 组件编辑模式 -------------------------------------------------------
    @property
    def editing_component(self) -> bool:
        return self._editing

    def _can_edit_components(self) -> bool:
        return hasattr(self.controller, "begin_component_edit")

    def on_new_component(self) -> None:
        if not self._can_edit_components():
            self.set_status("当前版本还不支持新建组件")
            return
        if self._editing:
            return
        self._act(self.controller.begin_component_edit, None, w=190, h=90, name="新组件")
        self.canvas.focus_set()

    def on_edit_card(self, card_id: str) -> None:
        if not self._can_edit_components() or self._editing:
            return
        card = next((d for d in self._safe(lambda: list(self.controller.library_cards()), []) if d["id"] == card_id), None)
        if card is None:
            return
        self._act(self.controller.begin_component_edit, card_id, w=int(card.get("w", 190) or 190),
                  h=int(card.get("h", 90) or 90), name=str(card.get("name") or "新组件"))
        self.canvas.focus_set()

    def on_save_component(self) -> None:
        """保存编辑中的组件，回到整屏并切到「我的组件」。"""
        if not self._editing:
            return
        name = self.comp_name_var.get().strip() or "新组件"
        self._commit_comp_size()
        card = self.controller.end_component_edit(True, name=name)
        self._thumbs.pop((card or {}).get("id", ""), None)  # 重做过的组件：缩略图要重画
        self.lib.expand("mine")
        self.lib.mark_dirty()
        self.refresh(force=True)
        self._schedule_change()
        self.set_status(f"已保存组件「{(card or {}).get('name', name)}」" if card else "保存组件失败")

    def on_cancel_component(self) -> None:
        if not self._editing:
            return
        if self._safe(lambda: self.controller.can_undo(), False) and not self._confirm("放弃修改", "放弃对这个组件的修改？"):
            return
        self.controller.end_component_edit(False)
        self.refresh(force=True)
        self._schedule_change()
        self.set_status("已取消编辑")

    def _commit_comp_size(self) -> None:
        c = self.controller
        ed = self._edit_state()
        if not ed or not hasattr(c, "set_component_canvas_size"):
            return
        try:
            w = max(24, min(400, int(round(float(self.comp_w_var.get())))))
            h = max(24, min(300, int(round(float(self.comp_h_var.get())))))
        except ValueError:
            self._load_edit_fields(ed, force=True)
            return
        if (w, h) != (int(ed.get("w", 0)), int(ed.get("h", 0))):
            c.set_component_canvas_size(w, h)
            self.refresh()
        self._load_edit_fields(self._edit_state(), force=True)

    def _edit_state(self):
        return self._safe(lambda: getattr(self.controller, "editing_component", None))

    def _load_edit_fields(self, ed, force: bool = False) -> None:
        if not ed:
            return
        for var, val, w in ((self.comp_name_var, str(ed.get("name", "")), self.comp_name_entry),
                            (self.comp_w_var, str(ed.get("w", "")), self.comp_w_spin),
                            (self.comp_h_var, str(ed.get("h", "")), self.comp_h_spin)):
            if (force or not self._focused(w)) and var.get() != val:
                var.set(val)

    def _sync_edit_mode(self) -> bool:
        """按 controller.editing_component 切换顶栏 / 推送按钮 / 缩放。返回是否发生了模式切换。"""
        ed = self._edit_state()
        on = bool(ed)
        if on == self._editing:
            if on:
                self._load_edit_fields(ed)
            return False
        self._editing = on
        if on:
            self.toolbar.grid_remove()
            self.edit_bar.grid(row=0, column=0, sticky="ew", padx=(0, self.S(8)), pady=self.S(2))
            self.top_sep.configure(bg=self._pal["accent"], height=self.S(2))
            self._saved_zoom = self._zoom_mode
            self._zoom_mode = "fit"
            self._sync_zoom_label()
            self._load_edit_fields(ed, force=True)
        else:
            self.edit_bar.grid_remove()
            self.toolbar.grid()
            self.top_sep.configure(bg=self._pal["border"], height=1)
            if self._saved_zoom is not None:
                self._zoom_mode = self._saved_zoom
                self._sync_zoom_label()
            self._saved_zoom = None
        self._insp_key = None
        self._layers_sig = None
        self._apply_push_state()
        for b in (self.lib.new_comp_btn, self.lib.new_group_btn):
            try:
                b.state(["disabled"] if on else ["!disabled"])
            except Exception:  # noqa: BLE001
                pass
        self._cancel(self._toolbar_job)
        self._toolbar_job = self.frame.after_idle(self._on_canvas_configure)
        return True

    def _apply_push_state(self) -> None:
        state = "normal" if (self._push_ext and not self._editing) else "disabled"
        for b in (self.push_btn, self.push_menu_btn):
            b.configure(state=state)

    def _is_fixed(self, el) -> bool:
        """尺寸固定的元素（经典面板）：不画缩放手柄，W/H 不可改。"""
        if not el:
            return False
        try:
            import studio_model as sm
            fn = getattr(sm, "fixed_size", None)
            if fn is not None:
                return fn(el.get("type"), el.get("props")) is not None
        except Exception:  # noqa: BLE001
            pass
        return el.get("type") == "classic"

    # -- 布局 ---------------------------------------------------------------
    def _on_layout_selected(self, _e=None) -> None:
        if self._editing:
            return
        i = self.layout_box.current()
        if 0 <= i < len(self._layout_ids):
            self._act(self.controller.set_active_layout, self._layout_ids[i])
        self.layout_box.selection_clear()

    def _refresh_layout_box(self) -> None:
        c = self.controller
        choices = self._safe(lambda: list(c.layout_choices()), [])
        sig = (tuple(choices), c.active_layout_id)
        if sig == self._layout_sig:
            return
        self._layout_sig = sig
        self._layout_ids = [i for i, _ in choices]
        self.layout_box.configure(values=[n for _, n in choices])
        if c.active_layout_id in self._layout_ids:
            self.layout_box.current(self._layout_ids.index(c.active_layout_id))

    def on_new_layout(self, preset_id: str | None = None) -> None:
        """新建布局；preset_id 给了就用该预设当模板（不覆盖任何现有布局），None 是空白。"""
        default = dict(self._safe(lambda: self.controller.preset_choices(), [])).get(preset_id, "新布局")
        name = self._ask_text("新建布局", default)
        if name:
            lid = self.controller.new_layout(name, preset_id)
            self._act(self.controller.set_active_layout, lid)

    def on_rename_layout(self) -> None:
        c = self.controller
        cur = dict(c.layout_choices()).get(c.active_layout_id, "")
        name = self._ask_text("重命名布局", cur)
        if name:
            self._act(c.rename_layout, c.active_layout_id, name)

    def on_duplicate_layout(self) -> None:
        c = self.controller
        lid = c.duplicate_layout(c.active_layout_id)
        if lid:
            self._act(c.set_active_layout, lid)

    def on_delete_layout(self) -> None:
        c = self.controller
        if len(c.layout_choices()) <= 1:
            self.set_status("至少要保留一个布局")
            return
        name = dict(c.layout_choices()).get(c.active_layout_id, "")
        if self._confirm("删除布局", f"删除布局「{name}」？此操作不可撤销。"):
            self._act(c.delete_layout, c.active_layout_id)

    def _confirm(self, title: str, msg: str) -> bool:
        from tkinter import messagebox
        return bool(messagebox.askyesno(title, msg, parent=self.frame))

    def _ask_text(self, title: str, initial: str = "") -> str:
        """小输入框（模态）。测试里可以直接替换本方法。"""
        top = tk.Toplevel(self.frame)
        top.title(title)
        top.transient(self.frame.winfo_toplevel())
        top.resizable(False, False)
        top.configure(bg=self._pal["bg"])
        result = {"v": ""}
        var = tk.StringVar(value=initial)
        ent = ttk.Entry(top, textvariable=var, width=28)
        ent.pack(padx=self.S(14), pady=(self.S(14), self.S(8)))
        row = tk.Frame(top, bg=self._pal["bg"])
        row.pack(fill="x", padx=self.S(14), pady=(0, self.S(12)))

        def ok(_e=None):
            result["v"] = var.get().strip()
            top.destroy()

        ttk.Button(row, text="取消", command=top.destroy).pack(side="right")
        ttk.Button(row, text="确定", command=ok, style=self._accent_style).pack(side="right", padx=(0, self.S(6)))
        ent.bind("<Return>", ok)
        top.bind("<Escape>", lambda _e: top.destroy())
        top.update_idletasks()
        try:
            fr = self.frame.winfo_toplevel()
            x = fr.winfo_rootx() + (fr.winfo_width() - top.winfo_reqwidth()) // 2
            y = fr.winfo_rooty() + (fr.winfo_height() - top.winfo_reqheight()) // 3
            top.geometry(f"+{max(0, x)}+{max(0, y)}")
        except Exception:  # noqa: BLE001
            pass
        ent.focus_set()
        ent.select_range(0, "end")
        try:
            top.grab_set()
        except Exception:  # noqa: BLE001
            pass
        top.wait_window()
        return result["v"]

    def _refresh_toolbar_state(self) -> None:
        c = self.controller
        sel = c.selection
        n = len(sel)

        def st(btn, on):
            btn.state(["!disabled"] if on else ["disabled"])

        can_u, can_r = bool(c.can_undo()), bool(c.can_redo())
        for b in (self.undo_btn, self.edit_undo_btn):
            st(b, can_u)
        for b in (self.redo_btn, self.edit_redo_btn):
            st(b, can_r)
        for b in self.align_btns.values():
            st(b, n >= 1)
        for b in self.dist_btns.values():
            st(b, n >= 3)
        st(self.group_btn, n >= 2)
        grouped = any((c.get(i) or {}).get("group") for i in sel)
        st(self.ungroup_btn, grouped)
        for b in self.z_btns.values():
            st(b, n >= 1)
        st(self.save_card_btn, n >= 1)
        if bool(self.snap_var.get()) != bool(c.snap_enabled):
            self.snap_var.set(bool(c.snap_enabled))
        if bool(self.sample_var.get()) != bool(getattr(c, "sample_data", False)):
            self.sample_var.set(bool(getattr(c, "sample_data", False)))
        rv = c.get_refresh_min()
        label = next((lbl for lbl, val in REFRESH_CHOICES if val == rv), f"{rv} 分钟")
        if self.refresh_var.get() != label:
            self.refresh_var.set(label)
        if self.grid_var.get() != c.grid_step:
            self.grid_var.set(c.grid_step)

    # -- 图层 ---------------------------------------------------------------
    def _variant_label(self, kind: str, variant) -> str:
        """组件「样式」的中文名（取自属性表单里 variant 选项）；查不到返回空串。"""
        names = self._variant_names.get(kind)
        if names is None:
            names = {}
            try:
                for it in self._schema_for({"type": "component", "props": {"kind": kind}}):
                    if it.get("key") == "variant":
                        names = {str(v): str(n) for v, n in (it.get("options") or ())}
                        break
            except Exception:  # noqa: BLE001
                names = {}
            self._variant_names[kind] = names
        return names.get(str(variant), "")

    def _element_title(self, el: dict) -> str:
        """图层行 / 属性标题：用户起的名字优先，否则「类型 · 样式」（例如「活跃度 · 热力」）。"""
        if el.get("name"):
            return str(el["name"])
        props = el.get("props") or {}
        if el.get("type") == "component":
            kind = props.get("kind", "")
            base = self._comp_labels.get(kind) or "组件"
            style = self._variant_label(kind, props.get("variant"))
            return f"{base} · {style}" if style else base
        base = dict(self._type_names()).get(el.get("type"), str(el.get("type")))
        if el.get("type") == "classic":
            panel = props.get("panel", "")
            label = dict(self._classic_options()).get(panel, "")
            return f"{base} · {label}" if label else base
        return base

    def _type_names(self) -> list:
        return self._safe(lambda: list(self.controller.element_types()), [])

    def _refresh_layers(self) -> None:
        c = self.controller
        els = list(c.elements())

        def style_key(e):
            p = e.get("props") or {}
            if e.get("type") == "component":
                return (p.get("kind"), p.get("variant"))
            return (p.get("panel"),) if e.get("type") == "classic" else None

        sig = tuple((e["id"], e.get("name", ""), e.get("type"), bool(e.get("hidden")), bool(e.get("locked")),
                     e.get("group"), style_key(e)) for e in els)
        lay = self.layers
        if sig != self._layers_sig:
            self._layers_sig = sig
            self._end_rename()
            self._layer_hover_id = None
            lay.hover = None
            items = [{"id": e["id"], "title": ("▸ " if e.get("group") else "") + self._element_title(e),
                      "hidden": bool(e.get("hidden")), "locked": bool(e.get("locked"))} for e in reversed(els)]
            lay.rebuild(items)
            alive = {e["id"] for e in els}
            for k in [k for k in self._layer_thumbs if k not in alive]:
                self._layer_thumbs.pop(k, None)
            self._layer_thumbs_apply()
            self._schedule_layer_thumbs()
        before = lay.panel_row
        lay.set_selection(list(c.selection))
        if lay.selected and (lay.panel_row != before or tuple(c.selection) != self._seen_sel):
            lay.see(lay.panel_row)

    # -- 图层行事件（LayerList 回调）--------------------------------------------
    def _on_layer_click(self, eid: str, e):
        """单击 = 选中并在这一行下面展开属性；再点这一行（已是唯一选中）= 收起；Ctrl 加减选；Shift 连选。"""
        c, lay = self.controller, self.layers
        self._end_rename()
        ctrl, shift = bool(e.state & 0x4), bool(e.state & 0x1)
        sel = list(c.selection)
        if shift and lay.anchor in lay.order and eid in lay.order:
            a, b = lay.order.index(lay.anchor), lay.order.index(eid)
            c.select(lay.order[min(a, b):max(a, b) + 1])
        elif ctrl:
            c.select([i for i in sel if i != eid] if eid in sel else [*sel, eid])
            lay.anchor = eid
        else:
            if sel == [eid]:
                c.clear_selection()
            else:
                c.select([eid])
            lay.anchor = eid
        self.canvas.focus_set()
        self.refresh()
        return "break"

    def _on_layer_toggle(self, eid: str, key: str):
        el = self.controller.get(eid)
        self._end_rename()
        if el:
            self.controller.set_meta(eid, **{key: not el.get(key)})
            self.refresh()
        return "break"

    def _on_layer_double(self, eid: str, _e=None):
        self.begin_rename(eid)
        return "break"

    def _on_layer_hover(self, eid: str | None) -> None:
        """鼠标移到图层行上（None = 离开）：这一行高亮，画布上对应元素画虚线框。"""
        self._layer_hover_id = eid
        self.layers.set_hover(eid)
        self._draw_overlay()

    # -- 图层缩略图（元素外接框裁剪自当前预览图；内容没变就不重建）-----------------------
    def _schedule_layer_thumbs(self, delay: int = 120) -> None:
        if self._layer_thumb_job is None and not self._closed:
            try:
                self._layer_thumb_job = self.frame.after(delay, self._layer_thumbs_run)
            except Exception:  # noqa: BLE001
                self._layer_thumb_job = None

    def _layer_thumbs_run(self) -> None:
        self._layer_thumb_job = None
        if self._closed:
            return
        if self._dragging:      # 拖动中不重画缩略图，松手后再来
            self._schedule_layer_thumbs(250)
            return
        try:
            if not self.layers.scroll.canvas.winfo_ismapped():
                return          # 侧栏没显示：等 <Map> 再画
        except Exception:  # noqa: BLE001
            return
        self._update_layer_thumbs()

    def _layer_thumbs_apply(self) -> None:
        """行重建后，把缓存里的缩略图贴回去。"""
        for eid, ent in self._layer_thumbs.items():
            self.layers.set_thumb(eid, ent[2])

    def _update_layer_thumbs(self) -> None:
        img = self._preview_img
        if img is None:
            return
        from PIL import ImageTk
        S = self.S
        f = img.width / max(1, self._cw)
        maxw, maxh = S(LayerList.THUMB_W - 4), S(LayerList.THUMB_H - 4)
        for el in self.controller.elements():
            eid = el["id"]
            if eid not in self.layers.rows:
                continue
            box = (max(0, int(round(el["x"] * f))), max(0, int(round(el["y"] * f))),
                   min(img.width, int(round((el["x"] + el["w"]) * f))),
                   min(img.height, int(round((el["y"] + el["h"]) * f))))
            if box[2] <= box[0] or box[3] <= box[1]:
                continue
            try:
                crop = img.crop(box).convert("RGB")
                key = (box, hash(crop.tobytes()))
                old = self._layer_thumbs.get(eid)
                if old is not None and old[0] == key:
                    continue
                crop.thumbnail((maxw, maxh), Image.LANCZOS)
                ph = ImageTk.PhotoImage(crop, master=self.frame)
            except Exception:  # noqa: BLE001
                log.debug("layer thumb failed", exc_info=True)
                continue
            self._layer_thumbs[eid] = (key, box, ph)
            self.layers.set_thumb(eid, ph)

    def begin_rename(self, eid: str) -> None:
        self._end_rename()
        el = self.controller.get(eid)
        if not el:
            return

        def done(val: str, commit: bool) -> None:
            self._rename_entry = None
            cur = self.controller.get(eid)
            if commit and cur is not None and val != (cur.get("name") or ""):
                self.controller.set_meta(eid, name=val)
                self.refresh()

        self._rename_entry = self.layers.begin_rename(eid, el.get("name") or self._element_title(el), done)

    def _end_rename(self) -> None:
        ent = self._rename_entry
        if ent is not None:
            try:
                ent.event_generate("<FocusOut>")
            except Exception:  # noqa: BLE001
                pass

    # ================================================================== 检查器
    def _schema_for(self, el: dict) -> list[dict]:
        c = self.controller
        try:
            if el.get("type") == "component":
                return list(c.prop_schema("component", el))
            return list(c.prop_schema(el.get("type")))
        except Exception:  # noqa: BLE001
            log.debug("prop_schema failed", exc_info=True)
            return []

    def _inspector_key(self):
        c = self.controller
        sel = tuple(c.selection)
        if not sel:
            return ("none",)
        if len(sel) > 1:
            groups = {(c.get(i) or {}).get("group") for i in sel}
            return ("multi", sel, groups.pop() if len(groups) == 1 else None)
        el = c.get(sel[0])
        if not el:
            return ("none",)
        schema = self._schema_for(el)
        defaults = {it["key"]: it.get("default") for it in schema if "key" in it}
        props = el.get("props") or {}
        vis = tuple(it["key"] for it in schema if _when_ok(it.get("when"), props, defaults))
        extra = (props.get("kind"), props.get("variant")) if el.get("type") == "component" else ()
        return ("el", sel[0], el.get("type"), vis, extra)

    def _refresh_inspector(self) -> None:
        key = self._inspector_key()
        if key != self._insp_key:
            prev = self._insp_key
            keep = prev is not None and prev[:2] == key[:2]
            y = self.insp_scroll.canvas.yview()[0] if keep else 0.0
            self._insp_key = key
            self._build_inspector(key)
            if keep:
                self.insp.update_idletasks()
                self.insp_scroll.canvas.yview_moveto(y)
        else:
            self._sync_inspector_values()

    def _sync_inspector_values(self) -> None:
        for fn in self._setters:
            try:
                fn()
            except Exception:  # noqa: BLE001
                log.debug("setter failed", exc_info=True)

    def _focused(self, widget) -> bool:
        try:
            return self.frame.focus_get() is widget
        except Exception:  # noqa: BLE001
            return False

    def _build_inspector(self, key) -> None:
        self._hide_popups()
        self.insp_scroll.clear()
        self._setters = []
        self._primary_input = None
        self._rename_guard = False
        form = self.insp
        form.columnconfigure(1, weight=1)
        if key[0] == "none":
            self.insp_title.configure(text="")
        elif key[0] == "multi":
            self.insp_title.configure(text=f"已选 {len(key[1])} 个")
            self._build_multi_panel(form, key)
        else:
            self._build_element_panel(form, key[1])
        self.insp_scroll.bind_wheel(form)

    # -- 通用行 -------------------------------------------------------------
    def _row_label(self, form, row, text) -> None:
        tk.Label(form, text=text, bg=self._pal["bg"], fg=self._pal["muted"], font=(FONT, 9), anchor="w", width=7,
                 justify="left").grid(row=row, column=0, sticky="nw", padx=(self.S(10), self.S(4)), pady=(self.S(4), self.S(2)))

    def _group_header(self, form, row, text) -> None:
        f = tk.Frame(form, bg=self._pal["bg"])
        f.grid(row=row, column=0, columnspan=2, sticky="ew", padx=self.S(10), pady=(self.S(10), self.S(2)))
        f.columnconfigure(1, weight=1)
        tk.Label(f, text=text, bg=self._pal["bg"], fg=self._pal["fg"], font=(FONT, 9, "bold")).grid(row=0, column=0, sticky="w")
        tk.Frame(f, height=1, bg=self._pal["border"]).grid(row=0, column=1, sticky="ew", padx=(self.S(6), 0))

    def on_refresh_data(self) -> None:
        self._do_render(notify=False, refresh_data=True)
        self._sync_inspector_values()
        self.set_status("已刷新数据")

    # -- 多选面板 -----------------------------------------------------------
    def _build_multi_panel(self, form, key) -> None:
        S, c = self.S, self.controller
        sel = key[1]
        grouped = key[2]
        bb = self._safe(c.selection_bbox)
        txt = f"共 {len(sel)} 个元素" + ("，已编组" if grouped else "")
        if bb:
            txt += f"\n外接框 {bb[2]} × {bb[3]}，位置 ({bb[0]}, {bb[1]})"
        tk.Label(form, text=txt, bg=self._pal["bg"], fg=self._pal["fg"], font=(FONT, 9), justify="left", anchor="w").grid(
            row=0, column=0, columnspan=2, sticky="w", padx=S(10), pady=S(8))

    # -- 单个元素面板 ---------------------------------------------------------
    def _build_element_panel(self, form, eid: str) -> None:
        S, c, pal = self.S, self.controller, self._pal
        el = c.get(eid)
        if not el:
            return
        r = 0
        is_comp = el.get("type") == "component"
        fixed = self._is_fixed(el)
        title = self._element_title({**el, "name": ""})
        self.insp_title.configure(text="属性")
        if is_comp:
            row = tk.Frame(form, bg=pal["bg"])
            row.grid(row=r, column=0, columnspan=2, sticky="ew", padx=S(10), pady=(S(6), S(2)))
            tk.Label(row, text=f"组件类型：{title}", bg=pal["bg"], fg=pal["fg"], font=(FONT, 9, "bold")).pack(side="left")
            r += 1
            xb = ttk.Button(form, text="拆成元素", command=self.on_explode, style=self._accent_style, takefocus=False)
            xb.grid(row=r, column=0, columnspan=2, sticky="ew", padx=S(10), pady=(S(2), S(4)))
            self.explode_btn = xb
            self._tip(xb, "把组件展开成一组普通元素，之后可以逐个修改（可撤销）")
            r += 1
        if fixed:
            panel = (el.get("props") or {}).get("panel", "")
            label = dict(self._classic_options()).get(panel, panel)
            self._row_label(form, r, "面板")
            tk.Label(form, text=label, bg=pal["bg"], fg=pal["fg"], font=(FONT, 9, "bold"), anchor="w").grid(
                row=r, column=1, sticky="w", pady=(S(4), S(2)))
            r += 1
        # 名称
        self._row_label(form, r, "名称")
        name_var = tk.StringVar(value=el.get("name", ""))
        ne = ttk.Entry(form, textvariable=name_var)
        ne.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))

        def name_commit(_e=None):
            cur = c.get(eid)
            if cur is None:
                return
            v = name_var.get().strip()
            if v != cur.get("name", ""):
                c.set_meta(eid, name=v)
                self.refresh(defer_inspector=True)

        ne.bind("<Return>", name_commit)
        ne.bind("<FocusOut>", name_commit)
        self._name_entry = ne

        def name_set():
            cur = c.get(eid)
            if cur is not None and not self._focused(ne) and name_var.get() != cur.get("name", ""):
                name_var.set(cur.get("name", ""))

        self._setters.append(name_set)
        self._tip(ne, f"留空则显示「{title}」")
        r += 1
        # 几何
        gf = tk.Frame(form, bg=pal["bg"])
        gf.grid(row=r, column=0, columnspan=2, sticky="ew", padx=S(10), pady=S(2))
        self._geom_vars: dict[str, Any] = {}
        self._geom_entries: dict[str, Any] = {}
        for i, (k, lab) in enumerate((("x", "X"), ("y", "Y"), ("w", "W"), ("h", "H"))):
            col = (i % 2) * 2
            rr = i // 2
            tk.Label(gf, text=lab, bg=pal["bg"], fg=pal["muted"], font=(FONT, 9), width=2).grid(row=rr, column=col, sticky="w",
                                                                                              pady=S(2))
            v = tk.StringVar(value=str(el.get(k, 0)))
            e = ttk.Entry(gf, textvariable=v, width=7)
            e.grid(row=rr, column=col + 1, sticky="ew", padx=(0, S(8)), pady=S(2))
            gf.columnconfigure(col + 1, weight=1)
            self._geom_vars[k] = v
            self._geom_entries[k] = e
            if fixed and k in ("w", "h"):
                e.state(["disabled"])
            else:
                self._bind_geom(e, v, eid, k)
        self._setters.append(self._update_geometry_fields)
        r += 1
        # 属性表单
        schema = self._schema_for(el)
        defaults = {it["key"]: it.get("default") for it in schema if "key" in it}
        props = el.get("props") or {}
        groups: dict[str, list[dict]] = {}
        for it in schema:
            if fixed:
                break
            if it.get("key") == "kind" and is_comp:
                continue
            if not _when_ok(it.get("when"), props, defaults):
                continue
            groups.setdefault(it.get("group") or "", []).append(it)
        for gname, items in groups.items():
            self._group_header(form, r, gname or "属性")
            r += 1
            for it in items:
                r = self._build_field(form, r, eid, it)

    def _bind_geom(self, entry, var, eid, key) -> None:
        c = self.controller

        def commit(_e=None):
            try:
                v = int(round(float(var.get())))
            except ValueError:
                self._update_geometry_fields(force=True)
                return
            cur = c.get(eid)
            if cur is None:
                return
            if cur.get(key) != v:
                c.set_geometry(eid, **{key: v})
                self.refresh(defer_inspector=True)
            self._update_geometry_fields(force=True)

        def step(delta):
            def fn(e):
                try:
                    v = int(round(float(var.get())))
                except ValueError:
                    v = (c.get(eid) or {}).get(key, 0)
                mult = 10 if (e.state & 0x1) else 1
                var.set(str(v + delta * mult))
                commit()
                return "break"
            return fn

        entry.bind("<Return>", commit)
        entry.bind("<FocusOut>", commit)
        entry.bind("<Up>", step(1))
        entry.bind("<Down>", step(-1))

    def _update_geometry_fields(self, force: bool = False) -> None:
        sel = self.controller.selection
        if len(sel) != 1 or not getattr(self, "_geom_vars", None):
            return
        el = self.controller.get(sel[0])
        if not el:
            return
        for k, v in self._geom_vars.items():
            ent = self._geom_entries.get(k)
            try:
                if not ent.winfo_exists():
                    return
            except Exception:  # noqa: BLE001
                return
            if (force or not self._focused(ent)) and v.get() != str(el.get(k, 0)):
                v.set(str(el.get(k, 0)))

    # -- 表单字段 -----------------------------------------------------------
    def _commit(self, eid: str, key: str, value, *, coalesce: bool = False, continuous: bool = False) -> None:
        c = self.controller
        kw = {"coalesce_key": f"{eid}:{key}"} if coalesce else {}
        c.update_props(eid, {key: value}, **kw)
        self.refresh(immediate=not continuous, defer_inspector=True)

    def _cur(self, eid: str, item: dict):
        el = self.controller.get(eid)
        props = (el or {}).get("props") or {}
        return props.get(item["key"], item.get("default"))

    def _build_field(self, form, r: int, eid: str, item: dict) -> int:
        kind = item.get("kind")
        label = item.get("label", item.get("key", ""))
        if kind == "bool":
            return self._f_bool(form, r, eid, item, label)
        if kind == "dither":
            return self._f_dither(form, r, eid, item)
        self._row_label(form, r, label)
        builder = {
            "text": self._f_text, "int": self._f_int, "choice": self._f_choice, "color": self._f_color,
            "field": self._f_field, "image": self._f_image,
        }.get(kind, self._f_text)
        builder(form, r, eid, item)
        return r + 1

    def _f_bool(self, form, r, eid, item, label) -> int:
        S = self.S
        var = tk.BooleanVar(value=bool(self._cur(eid, item)))
        cb = ttk.Checkbutton(form, text=label, variable=var, takefocus=False, style=self._check_style,
                             command=lambda: self._commit(eid, item["key"], bool(var.get())))
        cb.grid(row=r, column=0, columnspan=2, sticky="w", padx=S(10), pady=S(2))
        self._setters.append(lambda: var.set(bool(self._cur(eid, item))))
        return r + 1

    def _f_text(self, form, r, eid, item) -> None:
        S, pal = self.S, self._pal
        key = item["key"]
        cell = tk.Frame(form, bg=pal["bg"])
        cell.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))
        cell.columnconfigure(0, weight=1)
        multiline = bool(item.get("multiline"))
        template = bool(item.get("template"))
        guard = {"set": False}
        if multiline:
            w = tk.Text(cell, height=3, wrap="word", font=(FONT, 9), bg=pal["field"], fg=pal["fg"], insertbackground=pal["fg"],
                        relief="flat", bd=0, highlightthickness=1, highlightbackground=pal["border"],
                        highlightcolor=pal["accent"], undo=True, padx=4, pady=3)
            w.grid(row=0, column=0, sticky="ew")
            w.insert("1.0", str(self._cur(eid, item) or ""))

            def get_text():
                return w.get("1.0", "end-1c")

            def set_text(v):
                w.delete("1.0", "end")
                w.insert("1.0", v)

            def on_edit(_e=None):
                if guard["set"]:
                    return
                self._commit(eid, key, get_text(), coalesce=True, continuous=True)

            for seq in ("<KeyRelease>", "<<Paste>>", "<<Cut>>"):
                w.bind(seq, lambda e: self.frame.after_idle(on_edit))
            w.bind("<Tab>", lambda _e: (self.frame.tk_focusNext().focus_set(), "break")[1])
            ins_index = lambda: w.index("insert")  # noqa: E731
            insert_text = lambda s: (w.insert(w.index("insert"), s), on_edit())  # noqa: E731
        else:
            var = tk.StringVar(value=str(self._cur(eid, item) or ""))
            w = ttk.Entry(cell, textvariable=var)
            w.grid(row=0, column=0, sticky="ew")

            def get_text():
                return var.get()

            def set_text(v):
                var.set(v)

            def on_edit(*_a):
                if guard["set"]:
                    return
                self._commit(eid, key, var.get(), coalesce=True, continuous=True)

            var.trace_add("write", on_edit)
            ins_index = lambda: w.index("insert")  # noqa: E731
            insert_text = lambda s: w.insert(w.index("insert"), s)  # noqa: E731

        def setter():
            if self._focused(w):
                return
            cur = str(self._cur(eid, item) or "")
            if get_text() != cur:
                guard["set"] = True
                try:
                    set_text(cur)
                finally:
                    guard["set"] = False

        self._setters.append(setter)
        if self._primary_input is None:
            self._primary_input = w
        if template:
            b = ttk.Button(cell, text="插入字段", takefocus=False,
                           command=lambda: self._open_insert_popup(b, insert_text))
            b.grid(row=1, column=0, sticky="w", pady=(S(3), 0))
            self._tip(b, "把数据字段作为 {字段ID} 插入到光标处")

    def _open_insert_popup(self, anchor, insert_text) -> None:
        self._hide_popups()
        pop = _FieldPopup(self, anchor, lambda fid: insert_text("{" + fid + "}"), kinds=None)
        self._popups.append(pop)
        pop.show("")

    def _hide_popups(self) -> None:
        for p in self._popups:
            p.hide()
        self._popups = []

    def _f_int(self, form, r, eid, item) -> None:
        S = self.S
        lo, hi, step = item.get("min", 0), item.get("max", 9999), item.get("step", 1)
        nullable = bool(item.get("nullable"))
        cell = tk.Frame(form, bg=self._pal["bg"])
        cell.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))
        sp = self._spin(cell, eid, item["key"], lo, hi, step, False, nullable,
                        lambda: self._cur(eid, item), width=8)
        sp.pack(side="left")
        if nullable:
            self._tip(sp, "留空 = 不用")

    def _spin(self, parent, eid, key, lo, hi, step, is_float, nullable, getter, width=8):
        S = self.S
        guard = {"set": False}

        def fmt(v):
            if v is None:
                return ""
            return f"{float(v):.2f}".rstrip("0").rstrip(".") if is_float else str(int(v))

        var = tk.StringVar(value=fmt(getter()))
        sp = ttk.Spinbox(parent, from_=lo, to=hi, increment=step, textvariable=var, width=width, takefocus=True)

        def commit(*_a):
            if guard["set"]:
                return
            txt = var.get().strip()
            if txt == "":
                if not nullable:
                    return
                val = None
            else:
                try:
                    val = float(txt)
                except ValueError:
                    return
                val = max(lo, min(hi, val))
                val = round(val, 3) if is_float else int(round(val))
            self._commit(eid, key, val, coalesce=True, continuous=True)

        sp.configure(command=commit)
        sp.bind("<Return>", lambda _e: (commit(), self._fix_spin(sp, var, fmt, getter)))
        sp.bind("<FocusOut>", lambda _e: (commit(), self._fix_spin(sp, var, fmt, getter)))
        sp.bind("<KeyRelease>", lambda e: commit() if e.keysym not in ("Tab", "Shift_L", "Shift_R") else None)

        def setter():
            if self._focused(sp):
                return
            t = fmt(getter())
            if var.get() != t:
                guard["set"] = True
                try:
                    var.set(t)
                finally:
                    guard["set"] = False

        self._setters.append(setter)
        return sp

    def _fix_spin(self, sp, var, fmt, getter) -> None:
        try:
            var.set(fmt(getter()))
        except Exception:  # noqa: BLE001
            pass

    def _f_choice(self, form, r, eid, item) -> None:
        S = self.S
        opts = list(item.get("options", []))
        labels = [str(o[1]) for o in opts]
        values = [o[0] for o in opts]
        var = tk.StringVar()
        cb = ttk.Combobox(form, textvariable=var, values=labels, state="readonly")
        cb.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))

        def label_of(v):
            for val, lab in zip(values, labels):
                if val == v or str(val) == str(v):
                    return lab
            return str(v)

        var.set(label_of(self._cur(eid, item)))

        def on_sel(_e=None):
            i = cb.current()
            if 0 <= i < len(values):
                self._commit(eid, item["key"], values[i])
            cb.selection_clear()

        cb.bind("<<ComboboxSelected>>", on_sel)
        self._setters.append(lambda: var.set(label_of(self._cur(eid, item))))

    def _f_color(self, form, r, eid, item) -> None:
        S, pal = self.S, self._pal
        opts = list(item.get("options", [])) or [("black", "黑"), ("red", "红"), ("white", "白")]
        cell = tk.Frame(form, bg=pal["bg"])
        cell.grid(row=r, column=1, sticky="w", padx=(0, S(10)), pady=S(2))
        sw: dict[Any, tk.Canvas] = {}
        size = S(22)

        def draw(cv, val, selected):
            cv.delete("all")
            if val == "auto":
                cv.create_polygon(2, 2, size - 2, 2, 2, size - 2, fill=SWATCH_COLORS["black"], outline="")
                cv.create_polygon(size - 2, 2, size - 2, size - 2, 2, size - 2, fill=SWATCH_COLORS["red"], outline="")
            else:
                cv.create_rectangle(2, 2, size - 2, size - 2, fill=SWATCH_COLORS.get(val, "#888888"), outline=pal["border"])
            if selected:
                cv.create_rectangle(0, 0, size - 1, size - 1, outline=pal["accent"], width=2)

        def refresh_all():
            cur = self._cur(eid, item)
            for val, cv in sw.items():
                draw(cv, val, val == cur)

        for val, lab in opts:
            cv = tk.Canvas(cell, width=size, height=size, bg=pal["bg"], highlightthickness=0, bd=0, cursor="hand2")
            cv.pack(side="left", padx=(0, S(4)))
            sw[val] = cv
            cv.bind("<Button-1>", lambda _e, v=val: (self._commit(eid, item["key"], v), refresh_all()))
            self._tip(cv, str(lab))
        refresh_all()
        self._setters.append(refresh_all)

    # -- 字段选择器 ---------------------------------------------------------
    def _field_labels(self) -> dict[str, str]:
        if self._field_label_cache is None:
            fields = self._safe(lambda: self.controller.data_fields(), []) or []
            self._field_label_cache = {f["id"]: f.get("label", f["id"]) for f in fields}
        return self._field_label_cache

    def _field_display(self, fid: str) -> str:
        if not fid:
            return "（无）"
        label = self._field_labels().get(fid, fid)
        prev = self._safe(lambda: self.controller.field_preview(fid), "") or ""
        return f"{label} · {prev}" if prev else label

    def _f_field(self, form, r, eid, item) -> None:
        S = self.S
        key = item["key"]
        cell = tk.Frame(form, bg=self._pal["bg"])
        cell.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))
        cell.columnconfigure(0, weight=1)
        var = tk.StringVar(value=self._field_display(self._cur(eid, item) or ""))
        ent = ttk.Entry(cell, textvariable=var)
        ent.grid(row=0, column=0, sticky="ew")
        clear = ttk.Button(cell, text="×", width=2, takefocus=False, style=self._tool_style,
                           command=lambda: (self._commit(eid, key, ""), var.set(self._field_display(""))))
        clear.grid(row=0, column=1, padx=(S(2), 0))
        self._tip(clear, "清除字段绑定")

        def pick(fid):
            self._commit(eid, key, fid)
            var.set(self._field_display(fid))
            self.frame.focus_set()

        pop = _FieldPopup(self, ent, pick, kinds=item.get("kinds"))
        self._popups.append(pop)
        state = {"restore": None}

        def on_focus_in(_e=None):
            state["restore"] = None
            ent.select_range(0, "end")
            pop.show("")

        def on_focus_out(_e=None):
            def later():
                if not self._focused(ent):
                    pop.hide()
                    var.set(self._field_display(self._cur(eid, item) or ""))
            self.frame.after(150, later)

        def on_key(e):
            if e.keysym in ("Up", "Down", "Return", "Escape", "Tab", "Shift_L", "Shift_R", "Control_L", "Control_R"):
                return
            pop.show(var.get())

        def on_down(_e):
            if not pop.visible:
                pop.show("")
            else:
                pop.move(1)
            return "break"

        def on_up(_e):
            pop.move(-1)
            return "break"

        def on_return(_e):
            if pop.visible and pop.pick_current():
                return "break"
            return None

        def on_escape(_e):
            pop.hide()
            var.set(self._field_display(self._cur(eid, item) or ""))
            self.frame.focus_set()
            return "break"

        def on_click(_e):
            if not pop.visible:
                pop.show("")

        ent.bind("<FocusIn>", on_focus_in)
        ent.bind("<FocusOut>", on_focus_out)
        ent.bind("<KeyRelease>", on_key)
        ent.bind("<Down>", on_down)
        ent.bind("<Up>", on_up)
        ent.bind("<Return>", on_return)
        ent.bind("<Escape>", on_escape)
        ent.bind("<Button-1>", on_click, add="+")
        self._setters.append(lambda: None if self._focused(ent) else var.set(self._field_display(self._cur(eid, item) or "")))

    # -- 图片 / 抖动 --------------------------------------------------------
    def _ask_open_file(self, **kwargs) -> str:
        kwargs.setdefault("parent", self.frame)
        if self._file_dialog is not None:
            return self._file_dialog(**kwargs) or ""
        from tkinter import filedialog
        return filedialog.askopenfilename(**kwargs) or ""

    def _f_image(self, form, r, eid, item) -> None:
        S = self.S
        cell = tk.Frame(form, bg=self._pal["bg"])
        cell.grid(row=r, column=1, sticky="ew", padx=(0, S(10)), pady=S(2))
        cell.columnconfigure(0, weight=1)
        name_var = tk.StringVar()

        def show():
            p = str(self._cur(eid, item) or "")
            name_var.set(os.path.basename(p) if p else "未选择")

        def choose():
            path = self._ask_open_file(
                title="选择图片", filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp *.gif *.webp"), ("所有文件", "*.*")])
            if path:
                self._commit(eid, item["key"], str(path))
                show()

        b = ttk.Button(cell, text="选择图片…", command=choose, takefocus=False)
        b.grid(row=0, column=0, sticky="w")
        x = ttk.Button(cell, text="清除", command=lambda: (self._commit(eid, item["key"], ""), show()), takefocus=False,
                       style=self._tool_style, width=4)
        x.grid(row=0, column=1, padx=(S(4), 0))
        tk.Label(cell, textvariable=name_var, bg=self._pal["bg"], fg=self._pal["muted"], font=(FONT, 8), anchor="w").grid(
            row=1, column=0, columnspan=2, sticky="w")
        self.image_btn = b
        show()
        self._setters.append(show)

    def _f_dither(self, form, r, eid, item) -> int:
        S, pal = self.S, self._pal
        keys = list(item.get("keys") or [])
        holder = tk.Frame(form, bg=pal["bg"])
        holder.grid(row=r, column=0, columnspan=2, sticky="ew", padx=S(10), pady=(S(6), 0))
        holder.columnconfigure(0, weight=1)
        arrow = tk.StringVar()
        btn = ttk.Button(holder, textvariable=arrow, style=self._tool_style, takefocus=False)
        btn.grid(row=0, column=0, sticky="w")
        body = tk.Frame(holder, bg=pal["bg"])
        body.columnconfigure(1, weight=1)

        def apply_open():
            arrow.set(("▾ " if self._dither_open else "▸ ") + (item.get("label") or "抖动参数"))
            if self._dither_open:
                body.grid(row=1, column=0, sticky="ew")
            else:
                body.grid_remove()

        def toggle():
            self._dither_open = not self._dither_open
            apply_open()
            self.insp_scroll.bind_wheel(body)

        btn.configure(command=toggle)
        apply_open()
        defaults = dict(getattr(_dither, "DEFAULTS", {}) or {})
        for i, k in enumerate(keys):
            lab = DITHER_LABELS.get(k, k)
            default = defaults.get(k)
            key = k

            def cur(kk=key, d=default):
                v = ((self.controller.get(eid) or {}).get("props") or {}).get(kk, d)
                return d if v is None else v

            tk.Label(body, text=lab, bg=pal["bg"], fg=pal["muted"], font=(FONT, 9), anchor="w", width=7).grid(
                row=i, column=0, sticky="w", pady=S(2))
            if isinstance(default, bool):
                var = tk.BooleanVar(value=bool(cur()))
                cb = ttk.Checkbutton(body, variable=var, takefocus=False, style=self._check_style,
                                     command=lambda kk=key, v=var: self._commit(eid, kk, bool(v.get())))
                cb.grid(row=i, column=1, sticky="w")
                self._setters.append(lambda v=var, c=cur: v.set(bool(c())))
            elif k in ("algorithm", "fit", "rotate"):
                if k == "algorithm" and _dither is not None:
                    opts = [(a, _dither.ALGORITHM_LABELS_CN.get(a, a)) for a in _dither.ALGORITHMS]
                elif k == "fit" and _dither is not None:
                    opts = [(a, _dither.FIT_LABELS_CN.get(a, a)) for a in _dither.FIT_MODES]
                else:
                    opts = [(0, "0°"), (90, "90°"), (180, "180°"), (270, "270°")]
                labels = [o[1] for o in opts]
                var = tk.StringVar()
                cbx = ttk.Combobox(body, textvariable=var, values=labels, state="readonly")
                cbx.grid(row=i, column=1, sticky="ew", pady=S(2))

                def lab_of(v, opts=opts):
                    for val, ll in opts:
                        if val == v or str(val) == str(v):
                            return ll
                    return str(v)

                var.set(lab_of(cur()))

                def on_sel(_e=None, cbx=cbx, opts=opts, kk=key):
                    j = cbx.current()
                    if 0 <= j < len(opts):
                        self._commit(eid, kk, opts[j][0])
                    cbx.selection_clear()

                cbx.bind("<<ComboboxSelected>>", on_sel)
                self._setters.append(lambda v=var, c=cur, lo=lab_of: v.set(lo(c())))
            else:
                lo, hi, step, is_float = DITHER_RANGES.get(k, (0, 255, 1, isinstance(default, float)))
                sp = self._spin(body, eid, key, lo, hi, step, is_float, False, cur, width=8)
                sp.grid(row=i, column=1, sticky="w", pady=S(2))
        return r + 1

    # ================================================================== 底栏 / 对外
    def on_apply_clicked(self) -> None:
        if self._editing:
            self.set_status(f"{HINT_EDITING}，先保存或取消")
            return
        res = self._do_render(notify=False, refresh_data=False) or self._last_res
        if res is None:
            return
        if not res.get("fits_32k", True):
            self.set_status("压缩体积超出 32 KB，无法设为当前页")
            return
        if callable(self.on_apply):
            self.on_apply(self._config(), res)

    def on_push_clicked(self, refresh: bool = False) -> None:
        if self._editing:
            self.set_status(f"{HINT_EDITING}，不能推送")
            return
        res = self._do_render(notify=False, refresh_data=True)
        if res is None:
            self.set_status("渲染失败，无法推送")
            return
        res["fresh"] = True
        if not res.get("fits_32k", True):
            self.set_status("压缩体积超出 32 KB，无法推送")
            return
        if callable(self.on_push):
            self.on_push(res, refresh)

    def set_push_enabled(self, enabled: bool) -> None:
        self._push_ext = bool(enabled)
        self._apply_push_state()

    def set_sidebar_collapsed_label(self, collapsed: bool) -> None:
        self._sidebar_collapsed = bool(collapsed)

    def on_toggle_sidebar_clicked(self) -> None:
        if self._on_toggle_sidebar is not None:
            self._on_toggle_sidebar()

    def set_status(self, text: str) -> None:
        self.action_status_var.set(str(text or ""))

    # -- 仪表盘设置：已移到主窗口侧栏，这里只保留兼容接口 --------------------------
    @property
    def dash_options(self) -> dict:
        return dict(self._dash_opts)

    def on_dash_option(self, key: str, value) -> None:
        """侧栏里改了一项仪表盘设置：记下并交给 gui（它走主窗口设置页同一套处理函数、写同一份配置）。"""
        if key not in self._dash_opts:
            return
        self._dash_opts[key] = value
        fn = self._on_dash_option
        if callable(fn):
            try:
                fn(key, value)
            except Exception:  # noqa: BLE001
                log.exception("on_dash_option failed")

    def set_dash_options(self, opts: dict | None) -> None:
        """gui 回推当前的仪表盘设置（主窗口设置页改了、或配置重载）：只刷新控件，不回调。"""
        if not isinstance(opts, dict):
            return
        self._dash_opts.update({k: v for k, v in opts.items() if k in self._dash_opts})

    def sync_external_config(self, cfg) -> None:
        """外部（另一个窗口 / 配置文件）改了配置：载入、重画，但不回调 on_change。"""
        self.controller.load_config(cfg)
        ui = self._safe(lambda: self.controller.ui_prefs())
        if not isinstance(ui, dict):
            ui = (cfg or {}).get("ui") if isinstance(cfg, dict) else None
        self._ui = self._clean_ui(ui)
        self._apply_sidebar_prefs()
        self.lib.reload_prefs()
        self.lib.invalidate_thumbs(user_only=True)
        self._layers_sig = None
        self._layout_sig = None
        self._insp_key = None
        self._field_label_cache = None
        self._cancel(self._change_job)
        self._change_job = None
        self._hover_id = None
        self.refresh(force=True, notify=False)
        self._emitted_version = self.controller.version

    def update_data_context(self, last_msgs=None, app_cfg=None) -> dict:
        self.controller.set_data_context(last_msgs=last_msgs, app_cfg=app_cfg)
        self._field_label_cache = None
        if time.monotonic() - self._thumb_inval_t > THUMB_REFRESH_S:  # 实时数据变了：缩略图隔一阵才重画
            self._thumb_inval_t = time.monotonic()
            self.lib.mark_stale()
        res = self._do_render(notify=False) or self._last_res or {}
        self._sync_inspector_values()
        return res

    def cancel_jobs(self) -> None:
        """关闭窗口前调用：先把还在防抖里的改动发出去，再取消所有定时任务。"""
        try:
            if self._change_job is not None:
                self.flush_change()
        except Exception:  # noqa: BLE001
            pass
        self._closed = True
        self.lib.cancel_jobs()
        for attr in ("_render_job", "_change_job", "_poll_job", "_insp_job", "_toolbar_job", "_layer_thumb_job"):
            job = getattr(self, attr, None)
            if job is not None:
                self._cancel(job)
                setattr(self, attr, None)
        self._hide_popups()
        for t in self._tips:
            t._hide()

    # -- 容器代理 -----------------------------------------------------------
    def pack(self, **kw):
        self.frame.pack(**kw)

    def grid(self, **kw):
        self.frame.grid(**kw)
