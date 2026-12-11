#!/usr/bin/env python3
"""设计 token 与线性图标（纯 Pillow，无界面库依赖）。

原 ui_widgets.py 里 Qt / 明细排版共用的部分；Tk 控件随 Tk 界面删除。
"""
from __future__ import annotations

import logging

log = logging.getLogger("epaper_host.ui_tokens")

# ---------------------------------------------------------------------------- 设计 token
# name -> (浅色, 深色)；与 design/tokens.json 一致
TOKENS: dict[str, tuple[str, str]] = {
    "canvas": ("#efece4", "#141311"), "surface": ("#f5f3ed", "#1b1a17"), "raised": ("#fbfaf6", "#23211e"),
    "sunken": ("#e7e3d9", "#0f0e0d"), "hover": ("#ebe7dd", "#292723"), "select": ("#e3ded1", "#302d29"),
    "ink": ("#1f1d1a", "#ece8df"), "ink_2": ("#5f5a52", "#a8a196"), "ink_3": ("#8a847a", "#6f6a61"),
    "on_ink": ("#fbfaf6", "#141311"), "line": ("#dcd7cc", "#2e2b27"), "line_strong": ("#8b8478", "#777166"),
    "vermilion": ("#b8321f", "#ef6a5a"), "vermilion_soft": ("#f6e3dd", "#3a1f1a"),
    "moss": ("#346b40", "#7fbf8a"), "moss_soft": ("#e2ebdf", "#1d2a1f"),
    "ochre": ("#8a540b", "#e0a64a"), "ochre_soft": ("#f3e8d2", "#2e2414"),
    "paper": ("#f6f5f0", "#f6f5f0"), "paper_text": ("#555555", "#555555"), "bezel": ("#34322e", "#34322e"),
    "stage": ("#4a4742", "#2a2825"), "guide": ("#0e8a9a", "#0e8a9a"),
    "epd_black": ("#111111", "#111111"), "epd_white": ("#ffffff", "#ffffff"), "epd_red": ("#d32f2f", "#d32f2f"),
}


def token_colors(dark: bool) -> dict:
    i = 1 if dark else 0
    return {k: v[i] for k, v in TOKENS.items()}


# ---------------------------------------------------------------------------- 线性图标
# 24 栅格、1.9 线宽、圆头圆角、不填色（个别实心点）。与 assets/Icons、侧栏导航图标同一套笔触。
ICON_NAMES = ("auto", "dash", "weather", "todo", "studio", "general", "log",
              "refresh", "push_refresh", "scan", "search", "copy", "clear", "reset", "up", "down",
              "plus", "close", "more", "check", "save", "wifi", "chip", "menu",
              "pencil", "grid", "align", "panel", "popout", "star",
              "models", "quota", "tools", "projects", "sessions", "devices", "trend", "layout",
              "library", "layers", "props", "undo", "redo", "push",
              "side_l", "side_r",
              "el_text", "el_rect", "el_line", "el_bar", "el_ring", "el_chart", "el_icon",
              "el_image", "el_list")
_ICON_CACHE: dict = {}


def clear_icon_cache() -> None:
    """关窗释放：PIL 图标下次按需重画（每个只有几十 KB，图的是不留引用）。"""
    _ICON_CACHE.clear()


def line_icon(name: str, px: int, color: str):
    """4× 超采样画一个线性图标 -> RGBA PIL 图；不认识的名字 / 没有 Pillow 返回 None。"""
    key = (name, int(px), color)
    if key in _ICON_CACHE:
        return _ICON_CACHE[key]
    out = None
    try:
        import math
        from PIL import Image, ImageDraw
        k = 4
        s = max(8, int(px)) * k
        u = s / 24.0
        lw = max(2, int(round(1.9 * u)))
        img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        col = color

        def seg(*pts):
            xy = [(x * u, y * u) for x, y in pts]
            d.line(xy, fill=col, width=lw, joint="curve")
            for x, y in (xy[0], xy[-1]):
                d.ellipse([x - lw / 2, y - lw / 2, x + lw / 2, y + lw / 2], fill=col)

        def box(x0, y0, x1, y1, r=2.5):
            d.rounded_rectangle([x0 * u, y0 * u, x1 * u, y1 * u], radius=r * u, outline=col, width=lw)

        def dot(x, y, r):
            d.ellipse([(x - r) * u, (y - r) * u, (x + r) * u, (y + r) * u], fill=col)

        def arc(cx, cy, r, a0, a1):
            d.arc([(cx - r) * u, (cy - r) * u, (cx + r) * u, (cy + r) * u], a0, a1, fill=col, width=lw)

        def arrow_head(x, y, ang, size=3.2):
            """在 (x, y) 画一个指向 ang（度）的 V 形箭头。"""
            a = math.radians(ang)
            for da in (150, -150):
                b = a + math.radians(da)
                seg((x, y), (x + size * math.cos(b), y + size * math.sin(b)))

        if name == "auto":
            for start in (25, 205):
                arc(12, 12, 7, start, start + 130)
                a = math.radians(start + 130)
                ex, ey = 12 + 7 * math.cos(a), 12 + 7 * math.sin(a)
                seg((ex, ey), (ex + 3 * math.cos(a + 2.2), ey + 3 * math.sin(a + 2.2)))
                seg((ex, ey), (ex + 3 * math.cos(a + 0.4), ey + 3 * math.sin(a + 0.4)))
        elif name == "dash":
            box(4, 4, 11, 13, 1.8)
            box(13, 4, 20, 9, 1.8)
            box(4, 15, 11, 20, 1.8)
            box(13, 11, 20, 20, 1.8)
        elif name == "weather":
            d.ellipse([5.5 * u, 3.5 * u, 12.5 * u, 10.5 * u], outline=col, width=lw)
            for ang in range(0, 360, 60):
                a = math.radians(ang - 30)
                seg((9 + 5.3 * math.cos(a), 7 + 5.3 * math.sin(a)), (9 + 6.8 * math.cos(a), 7 + 6.8 * math.sin(a)))
            clear = (0, 0, 0, 0)
            d.rounded_rectangle([8 * u, 12 * u, 22 * u, 21 * u], radius=4.5 * u, fill=clear)
            d.ellipse([11 * u, 9 * u, 19 * u, 17 * u], fill=clear)
            d.rounded_rectangle([9 * u, 13 * u, 21 * u, 20 * u], radius=3.5 * u, fill=col)
            d.ellipse([12 * u, 10 * u, 18.5 * u, 16.5 * u], fill=col)
        elif name == "todo":
            box(4, 4, 20, 20, 4)
            seg((8, 12.2), (11, 15.2), (16, 9))
        elif name == "studio":
            box(3, 6, 15, 20, 2.5)
            seg((10, 15), (20, 4.5))
            dot(9, 16, 1.7)
        elif name == "general":
            for y, x in ((7, 9), (12, 15), (17, 8)):
                seg((4, y), (20, y))
                dot(x, y, 2.6)
        elif name == "log":
            box(3, 5, 21, 19, 3)
            seg((7, 10), (10, 12), (7, 14))
            seg((12.5, 15), (16.5, 15))
        elif name == "refresh":          # 开口圆弧 + 箭头（顺时针）
            arc(12, 12, 7.5, 40, 330)
            a = math.radians(330)
            ex, ey = 12 + 7.5 * math.cos(a), 12 + 7.5 * math.sin(a)
            seg((ex, ey), (ex, ey - 4.2))
            seg((ex, ey), (ex - 4.2, ey))
        elif name == "push_refresh":     # 屏幕 + 里面一道闪电（推送并立即刷屏）
            box(3, 5, 21, 17, 2)
            seg((9, 21), (15, 21))
            seg((13, 7.5), (10.5, 11.5), (13.5, 11.5), (11, 15))
        elif name == "scan":             # 端口重新扫描：两段循环箭头（同 auto 的笔触，小一圈）
            for start in (30, 210):
                arc(12, 12, 6.5, start, start + 120)
                a = math.radians(start + 120)
                ex, ey = 12 + 6.5 * math.cos(a), 12 + 6.5 * math.sin(a)
                seg((ex, ey), (ex + 2.8 * math.cos(a + 2.2), ey + 2.8 * math.sin(a + 2.2)))
                seg((ex, ey), (ex + 2.8 * math.cos(a + 0.4), ey + 2.8 * math.sin(a + 0.4)))
        elif name == "search":
            d.ellipse([4 * u, 4 * u, 16 * u, 16 * u], outline=col, width=lw)
            seg((14.5, 14.5), (20, 20))
        elif name == "copy":
            box(8, 8, 20, 20, 2.2)
            seg((16, 4.5), (6.5, 4.5), (4.5, 6.5), (4.5, 16))
        elif name == "clear":            # 垃圾桶
            seg((4, 7), (20, 7))
            seg((9.5, 7), (9.5, 4.5), (14.5, 4.5), (14.5, 7))
            seg((6.5, 7), (7.5, 20), (16.5, 20), (17.5, 7))
            seg((10.5, 11), (10.5, 16))
            seg((13.5, 11), (13.5, 16))
        elif name == "reset":            # 逆时针箭头
            arc(12, 12.5, 7, 180 + 30, 180 + 330)
            a = math.radians(180 + 30)
            ex, ey = 12 + 7 * math.cos(a), 12.5 + 7 * math.sin(a)
            seg((ex, ey), (ex - 0.3, ey - 4.2))
            seg((ex, ey), (ex + 4.0, ey - 0.6))
        elif name == "up":
            seg((12, 19), (12, 5))
            seg((6.5, 10.5), (12, 5), (17.5, 10.5))
        elif name == "down":
            seg((12, 5), (12, 19))
            seg((6.5, 13.5), (12, 19), (17.5, 13.5))
        elif name == "plus":
            seg((12, 5), (12, 19))
            seg((5, 12), (19, 12))
        elif name == "close":
            seg((6.5, 6.5), (17.5, 17.5))
            seg((17.5, 6.5), (6.5, 17.5))
        elif name == "more":
            for x in (6, 12, 18):
                dot(x, 12, 1.7)
        elif name == "check":
            seg((5.5, 12.5), (10, 17), (18.5, 7.5))
        elif name == "save":
            box(4, 4, 20, 20, 2.5)
            seg((8, 4.5), (8, 9), (16, 9), (16, 4.5))
            seg((8, 20), (8, 14.5), (16, 14.5), (16, 20))
        elif name == "wifi":
            for r in (9, 5.5):
                arc(12, 18, r, 225, 315)
            dot(12, 18, 1.6)
        elif name == "menu":             # 侧栏折叠 / 展开：三条横线
            for y in (7, 12, 17):
                seg((5, y), (19, y))
        elif name == "chip":             # 固件：芯片
            box(6.5, 6.5, 17.5, 17.5, 2)
            for t in (9.5, 14.5):
                seg((t, 3), (t, 6.5))
                seg((t, 17.5), (t, 21))
                seg((3, t), (6.5, t))
                seg((17.5, t), (21, t))
        elif name == "pencil":           # 重命名 / 编辑
            seg((15.5, 4.5), (19.5, 8.5))
            seg((18.5, 5.5), (8, 16), (5.5, 18.5), (4, 20))
            seg((4, 20), (6.5, 19.2))
        elif name == "grid":             # 吸附网格
            box(4, 4, 20, 20, 2.2)
            for t in (9.3, 14.7):
                seg((t, 4), (t, 20))
                seg((4, t), (20, t))
        elif name == "align":            # 对齐 / 分布：左对齐的几行字
            seg((4, 5.5), (20, 5.5))
            seg((4, 12), (15, 12))
            seg((4, 18.5), (18, 18.5))
            seg((4, 3), (4, 21))
        elif name == "panel":            # 右侧停靠区
            box(3, 4, 21, 20, 2.2)
            seg((14.5, 4), (14.5, 20))
            seg((16.8, 9), (18.8, 12), (16.8, 15))
        elif name == "popout":           # 独立窗口
            box(3.5, 8, 16, 20.5, 2)
            seg((11, 13), (21, 3))
            seg((15, 3), (21, 3), (21, 9))
        elif name == "star":             # 重要 / 收藏
            pts = []
            for i in range(10):
                r = 8.2 if i % 2 == 0 else 3.6
                a = -math.pi / 2 + i * math.pi / 5
                pts.append((12 + r * math.cos(a), 12 + r * math.sin(a)))
            seg(*pts, pts[0])
        elif name == "models":           # 模型：三层叠放的板
            box(4, 4, 20, 8, 1.6)
            box(4, 10, 20, 14, 1.6)
            box(4, 16, 20, 20, 1.6)
            dot(7.5, 6, 0.9)
            dot(7.5, 12, 0.9)
            dot(7.5, 18, 0.9)
        elif name == "quota":            # 额度：仪表盘
            arc(12, 14, 8.5, 180, 360)
            seg((3.5, 14), (6, 14))
            seg((18, 14), (20.5, 14))
            seg((12, 14), (16, 9))
            dot(12, 14, 1.6)
            seg((7, 19), (17, 19))
        elif name == "tools":            # 工具：扳手
            seg((4.5, 19.5), (13.5, 10.5))
            arc(16.5, 7.5, 4.2, 350, 280)
        elif name == "projects":         # 项目：文件夹
            seg((3.5, 8), (3.5, 18), (20.5, 18), (20.5, 8), (11, 8), (9.5, 5.5), (3.5, 5.5), (3.5, 8))
        elif name == "sessions":         # 会话：对话气泡
            box(3.5, 4.5, 20.5, 16, 3)
            seg((8, 16), (8, 20.5), (12.5, 16))
            seg((8, 9), (16, 9))
            seg((8, 12), (13, 12))
        elif name == "devices":          # 设备：显示器
            box(3, 4, 21, 16, 2)
            seg((12, 16), (12, 20))
            seg((7.5, 20), (16.5, 20))
        elif name == "trend":            # 趋势：折线图
            seg((4, 4), (4, 20), (20, 20))
            seg((7.5, 15), (11, 10.5), (14, 13), (19, 6.5))
        elif name == "layout":           # 布局：页面分区
            box(3.5, 3.5, 20.5, 20.5, 2.2)
            seg((3.5, 9), (20.5, 9))
            seg((10, 9), (10, 20.5))
        elif name == "library":          # 组件库：三本书
            box(4, 4, 8.5, 20, 1.2)
            box(10, 4, 14.5, 20, 1.2)
            seg((16.5, 5.5), (20, 4.6), (21, 8), (17.5, 19.5), (15.5, 18.5))
        elif name == "layers":           # 图层：叠放的菱形
            seg((12, 3.5), (21, 8.5), (12, 13.5), (3, 8.5), (12, 3.5))
            seg((3, 12.5), (12, 17.5), (21, 12.5))
            seg((3, 16.5), (12, 21.5), (21, 16.5))
        elif name == "props":            # 属性：滑杆
            for y, x in ((6.5, 9), (12, 15), (17.5, 8)):
                seg((4, y), (20, y))
                d.ellipse([(x - 2.4) * u, (y - 2.4) * u, (x + 2.4) * u, (y + 2.4) * u],
                          fill=(0, 0, 0, 0))
                d.ellipse([(x - 2.4) * u, (y - 2.4) * u, (x + 2.4) * u, (y + 2.4) * u],
                          outline=col, width=lw)
        elif name in ("undo", "redo"):   # 撤销 / 重做：互为镜像的弯箭头
            m = -1 if name == "redo" else 1

            def fx(x):
                return x if m == 1 else 24 - x
            seg((fx(8.5), 4.5), (fx(4.5), 8.5), (fx(8.5), 12.5))
            seg((fx(4.5), 8.5), (fx(14), 8.5), (fx(19.5), 12.8), (fx(19.5), 14.5),
                (fx(15), 19.5), (fx(8), 19.5))
        elif name == "push":             # 推送：箭头进入屏幕
            box(3, 4, 21, 16, 2)
            seg((9, 20), (15, 20))
            seg((12, 6.5), (12, 13))
            seg((8.8, 9.7), (12, 6.5), (15.2, 9.7))
        elif name in ("side_l", "side_r"):
            # 侧栏开合：圆角方框 + 靠侧栏一边的一条短竖线（右侧栏镜像）
            box(3, 4.5, 21, 19.5, 3)
            xs = 16.5 if name == "side_r" else 7.5
            seg((xs, 9), (xs, 15))
        elif name == "el_text":          # 元素：文字
            seg((5, 6), (19, 6))
            seg((12, 6), (12, 19))
            seg((9.5, 19), (14.5, 19))
        elif name == "el_rect":          # 元素：矩形
            box(4, 6, 20, 18, 1.8)
        elif name == "el_line":          # 元素：线条
            seg((4, 18), (20, 6))
        elif name == "el_bar":           # 元素：进度条
            box(3, 9, 21, 15, 3)
            d.rounded_rectangle([3 * u, 9 * u, 14 * u, 15 * u], radius=3 * u, fill=col)
        elif name == "el_ring":          # 元素：圆环（部分填满）
            arc(12, 12, 7.5, 0, 360)
            d.arc([4.5 * u - lw, 4.5 * u - lw, 19.5 * u + lw, 19.5 * u + lw], 270, 90,
                  fill=col, width=lw * 2)
        elif name == "el_chart":         # 元素：柱状图
            for x, top in ((6, 13), (10.5, 8), (15, 11), (19, 5)):
                seg((x, 20), (x, top))
        elif name == "el_icon":          # 元素：图标（太阳）
            arc(12, 12, 3.6, 0, 360)
            for i in range(8):
                a = i * math.pi / 4
                seg((12 + 6.2 * math.cos(a), 12 + 6.2 * math.sin(a)),
                    (12 + 8.4 * math.cos(a), 12 + 8.4 * math.sin(a)))
        elif name == "el_image":         # 元素：图片（山 + 太阳）
            box(3.5, 5, 20.5, 19, 2)
            seg((3.5, 17), (9, 11.5), (13, 15.5), (15.5, 13), (20.5, 17.5))
            dot(15.5, 9, 1.5)
        elif name == "el_list":          # 元素：列表
            for y in (7, 12, 17):
                dot(5.5, y, 1.3)
                seg((9, y), (19.5, y))
        else:
            _ICON_CACHE[key] = None
            return None
        out = img.resize((int(px), int(px)), Image.Resampling.LANCZOS)
    except Exception:  # noqa: BLE001
        log.debug("line_icon failed", exc_info=True)
        out = None
    _ICON_CACHE[key] = out
    return out
