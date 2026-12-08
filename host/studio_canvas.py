"""画布工坊 V4 绘图底层：双平面画布、字体、打包、数据上下文。

从 V3 的 studio_layout.py 搬来，去掉组件外框 / 预设 / 旧配置归一化。
"""
from __future__ import annotations

import copy
import json
import logging
import math
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

import dashboard_v2
import tm_source
import todo_page
import weather as weather_mod

log = logging.getLogger("epaper_host.studio")

CANVAS_W = 400
CANVAS_H = 300
PLANE_BYTES = (CANVAS_W // 8) * CANVAS_H  # 15000
MAX_COMPRESSED = 32768
MAX_COMPRESSED_DEFAULT = MAX_COMPRESSED


PAPER_RGB_DEFAULT = (246, 245, 240)
BLACK_RGB_DEFAULT = (24, 24, 26)
RED_RGB_DEFAULT = (196, 40, 36)

# 复用 firmware/src/dither.h 的 4×4 Bayer 阈值表（0..15）
BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)
BAYER_INK_LEVELS: tuple[int, ...] = (0, 2, 4, 8, 12, 16)  # 0..5 -> 0/12.5/25/50/75/100%

# 12 档热力表：1..8 为白->红渐变，9..12 为红底上叠加黑点
HEAT_RED_THRESH: tuple[int, ...] = (0, 2, 4, 6, 8, 10, 12, 14, 16, 16, 16, 16, 16)

# ---------------------------------------------------------------------------
# V4 1-Bit 像素级字体引擎（手工点阵字库优先：SimSun 12/14 + Tahoma 11/12/13/15 + Bahnschrift >=18）
# ---------------------------------------------------------------------------
_WIN_FONTS_DIR = Path("C:/Windows/Fonts")
_CJK_BITMAP_FILES = ("simsun.ttc", "SimSun.ttc")
_CJK_LARGE_BOLD_FILES = ("msyhbd.ttc", "Dengb.ttf", "msyh.ttc", "simhei.ttf")
_CJK_LARGE_REG_FILES = ("msyh.ttc", "Deng.ttf", "simsun.ttc")
_ASCII_BITMAP_REG_FILES = ("tahoma.ttf", "Tahoma.ttf")
_ASCII_BITMAP_BOLD_FILES = ("tahomabd.ttf", "Tahomabd.ttf", "tahoma.ttf")
_ASCII_HERO_FILES = ("bahnschrift.ttf", "Bahnschrift.ttf", "tahomabd.ttf")

# 记录每个缓存字体对象的 (effective_size, bold, cjk)，供 DualPlaneCanvas.text 自动防止豆腐块
_FONT_META: dict[int, tuple[int, bool, bool]] = {}


def _find_win_font(candidates: tuple[str, ...]) -> str | None:
    if not _WIN_FONTS_DIR.is_dir():
        return None
    for name in candidates:
        p = _WIN_FONTS_DIR / name
        if p.is_file():
            return str(p)
    return None


def _snap_font_size(size: int, bold: bool, cjk: bool) -> int:
    req = max(8, min(72, int(size)))
    if cjk:
        if req <= 12:
            return 12
        if req <= 14:
            return 14
        if req <= 16:
            return 16
        return req
    if req <= 11:
        return 11
    if req == 12:
        return 12
    if req <= 14:
        return 13
    if req <= 17:
        return 15
    return req


@lru_cache(maxsize=128)
def get_font(size: int = 12, bold: bool = False, cjk: bool = False) -> ImageFont.ImageFont:
    """加载面向 1-bit 墨水屏优化的高锐度字体。

    - 中文 <=14px 强制使用 Windows 宋体 (`simsun.ttc`) 精确 12px / 14px 内嵌单色点阵字形，绝不糊笔
    - 中文 >=16px 使用微软雅黑粗体 / 宋体 16px
    - 英文/数字 <=17px 强制对齐 Tahoma / Tahoma Bold (`11 / 12 / 13 / 15`)，下限锁定 11px
    - 英文/数字 >=18px 切换工业紧凑无衬线 `bahnschrift.ttf`，复刻原生固件 Logisoso 视觉气质
    """
    eff_sz = _snap_font_size(size, bold, cjk)
    font_path: str | None = None
    if cjk:
        if eff_sz <= 14 or (eff_sz == 16 and not bold):
            font_path = _find_win_font(_CJK_BITMAP_FILES)
        else:
            font_path = _find_win_font(_CJK_LARGE_BOLD_FILES if bold else _CJK_LARGE_REG_FILES)
    else:
        if eff_sz >= 18:
            font_path = _find_win_font(_ASCII_HERO_FILES)
        else:
            font_path = _find_win_font(_ASCII_BITMAP_BOLD_FILES if bold else _ASCII_BITMAP_REG_FILES)

    f: ImageFont.ImageFont
    if font_path:
        try:
            f = ImageFont.truetype(font_path, eff_sz)
        except OSError:
            f = todo_page._font(bold, eff_sz) if cjk else todo_page._ui_font(bold, eff_sz)
    else:
        f = todo_page._font(bold, eff_sz) if cjk else todo_page._ui_font(bold, eff_sz)
    _FONT_META[id(f)] = (eff_sz, bool(bold), bool(cjk))
    return f


def text_width(font: ImageFont.ImageFont, s: str) -> int:
    if not s:
        return 0
    return int(round(font.getlength(s)))


def text_bbox_size(font: ImageFont.ImageFont, s: str) -> tuple[int, int, int, int]:
    """返回 (left, top, width, height) 精确像素边界，便于视觉居中。"""
    if not s:
        return 0, 0, 0, 0
    l, t, r, b = font.getbbox(s)
    return int(l), int(t), max(0, int(r - l)), max(0, int(b - t))


def truncate_text(s: str, font: ImageFont.ImageFont, max_w: int, ellipsis: str = "…") -> str:
    """按像素宽度截断文本，超出时末尾加省略号。"""
    s = str(s or "")
    if max_w <= 0 or not s:
        return ""
    if text_width(font, s) <= max_w:
        return s
    ell_w = text_width(font, ellipsis)
    if ell_w > max_w:
        return ""
    lo, hi = 0, len(s)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if text_width(font, s[:mid] + ellipsis) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return (s[:lo].rstrip() + ellipsis) if lo > 0 else ellipsis


def has_cjk(s: str) -> bool:
    for ch in s:
        if ord(ch) >= 0x2E80:
            return True
    return False


_has_cjk = has_cjk


# ---------------------------------------------------------------------------
# 双平面 1-bit 画布（支持可选透明通道追踪，供 120FPS RGBA 瓦片缓存）
# ---------------------------------------------------------------------------
def _intersect_box(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> tuple[int, int, int, int] | None:
    x0 = max(a[0], b[0])
    y0 = max(a[1], b[1])
    x1 = min(a[2], b[2])
    y1 = min(a[3], b[3])
    if x1 <= x0 or y1 <= y0:
        return None
    return (x0, y0, x1, y1)


def _to_1bit(img: Image.Image) -> Image.Image:
    if img.mode == "1":
        return img
    if img.mode != "L":
        img = img.convert("L")
    return img.point(lambda v: 255 if v >= 128 else 0, mode="1")


class DualPlaneCanvas:
    """黑/红双位平面画布，严格 1-bit 无抗锯齿，黑红互斥。

    像素值约定：`1`（非零）= 有墨，`0` = 无墨（纸白）。
    写 `"black"` 自动清除同位置红墨；写 `"red"` 自动清除同位置黑墨；写 `"white"` 双平面清零。
    当 `track_alpha=True` 时，同步维护 1-bit `self.alpha` 标记所有被绘制过的像素（含白底与白描边），
    使 `to_preview_rgba()` 为透明悬浮组件和异形切角/投影边框输出像素精确的透明通道。
    """

    def __init__(self, width: int = CANVAS_W, height: int = CANVAS_H, *, track_alpha: bool = False):
        self.width = max(1, int(width))
        self.height = max(1, int(height))
        self.black = Image.new("1", (self.width, self.height), 0)
        self.red = Image.new("1", (self.width, self.height), 0)
        self._track_alpha = bool(track_alpha)
        self.alpha: Image.Image | None = Image.new("1", (self.width, self.height), 0) if self._track_alpha else None
        self._clip: tuple[int, int, int, int] = (0, 0, self.width, self.height)

    @property
    def clip_box(self) -> tuple[int, int, int, int]:
        return self._clip

    def set_clip(self, box: tuple[int, int, int, int] | None) -> None:
        full = (0, 0, self.width, self.height)
        if box is None:
            self._clip = full
            return
        x0, y0, x1, y1 = (int(v) for v in box)
        inter = _intersect_box(full, (x0, y0, x1, y1))
        self._clip = inter if inter is not None else (0, 0, 0, 0)

    @contextmanager
    def clip(self, box: tuple[int, int, int, int]):
        prev = self._clip
        inter = _intersect_box(prev, (int(box[0]), int(box[1]), int(box[2]), int(box[3])))
        self._clip = inter if inter is not None else (0, 0, 0, 0)
        try:
            yield
        finally:
            self._clip = prev

    def _apply_mask(
        self,
        x: int,
        y: int,
        mask: Image.Image,
        color: str = "black",
        clip_box: tuple[int, int, int, int] | None = None,
    ) -> None:
        eff_clip = self._clip
        if clip_box is not None:
            inter = _intersect_box(eff_clip, (int(clip_box[0]), int(clip_box[1]), int(clip_box[2]), int(clip_box[3])))
            if inter is None:
                return
            eff_clip = inter
        if eff_clip[2] <= eff_clip[0] or eff_clip[3] <= eff_clip[1]:
            return

        mw, mh = mask.size
        src_box = (x, y, x + mw, y + mh)
        inter = _intersect_box(src_box, eff_clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter
        m = _to_1bit(mask)
        if (ix0, iy0, ix1, iy1) != src_box:
            m = m.crop((ix0 - x, iy0 - y, ix1 - x, iy1 - y))

        if color == "black":
            self.black.paste(1, (ix0, iy0), m)
            self.red.paste(0, (ix0, iy0), m)
        elif color == "red":
            self.red.paste(1, (ix0, iy0), m)
            self.black.paste(0, (ix0, iy0), m)
        elif color == "white":
            self.black.paste(0, (ix0, iy0), m)
            self.red.paste(0, (ix0, iy0), m)
        else:
            raise ValueError(f"unsupported ink color: {color!r}")
        if self.alpha is not None:
            self.alpha.paste(1, (ix0, iy0), m)

    def clear_alpha_polygon(self, points: list[tuple[int, int]] | tuple[tuple[int, int], ...]) -> None:
        """在 alpha 追踪模式下抠空多边形区域（用于 45° 机甲切角外侧保持真透明）。"""
        if self.alpha is None or len(points) < 3:
            return
        pts = [(int(p[0]), int(p[1])) for p in points]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if bw <= 0 or bh <= 0:
            return
        m = Image.new("1", (bw, bh), 0)
        ImageDraw.Draw(m).polygon([(px - x0, py - y0) for px, py in pts], fill=1)
        src_box = (x0, y0, x0 + bw, y0 + bh)
        inter = _intersect_box(src_box, self._clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter
        if (ix0, iy0, ix1, iy1) != src_box:
            m = m.crop((ix0 - x0, iy0 - y0, ix1 - x0, iy1 - y0))
        self.alpha.paste(0, (ix0, iy0), m)

    def point(self, xy: tuple[int, int], color: str = "black") -> None:
        px, py = int(xy[0]), int(xy[1])
        cx0, cy0, cx1, cy1 = self._clip
        if not (cx0 <= px < cx1 and cy0 <= py < cy1):
            return
        if color == "black":
            self.black.putpixel((px, py), 1)
            self.red.putpixel((px, py), 0)
        elif color == "red":
            self.red.putpixel((px, py), 1)
            self.black.putpixel((px, py), 0)
        elif color == "white":
            self.black.putpixel((px, py), 0)
            self.red.putpixel((px, py), 0)
        else:
            raise ValueError(f"unsupported ink color: {color!r}")
        if self.alpha is not None:
            self.alpha.putpixel((px, py), 1)

    def rect(
        self,
        box: tuple[int, int, int, int],
        color: str = "black",
        fill: bool = False,
        width: int = 1,
    ) -> None:
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 < x0 or y1 < y0:
            return
        inter = _intersect_box((x0, y0, x1 + 1, y1 + 1), self._clip)
        if inter is None:
            return
        if fill:
            ix0, iy0, ix1, iy1 = inter
            if color == "black":
                self.black.paste(1, (ix0, iy0, ix1, iy1))
                self.red.paste(0, (ix0, iy0, ix1, iy1))
            elif color == "red":
                self.red.paste(1, (ix0, iy0, ix1, iy1))
                self.black.paste(0, (ix0, iy0, ix1, iy1))
            elif color == "white":
                self.black.paste(0, (ix0, iy0, ix1, iy1))
                self.red.paste(0, (ix0, iy0, ix1, iy1))
            else:
                raise ValueError(f"unsupported ink color: {color!r}")
            if self.alpha is not None:
                self.alpha.paste(1, (ix0, iy0, ix1, iy1))
            return

        w = max(1, int(width))
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        m = Image.new("1", (bw, bh), 0)
        ImageDraw.Draw(m).rectangle((0, 0, bw - 1, bh - 1), outline=1, width=w)
        self._apply_mask(x0, y0, m, color)

    def polygon(
        self,
        points: list[tuple[int, int]] | tuple[tuple[int, int], ...],
        color: str = "black",
        fill: bool = False,
    ) -> None:
        pts = [(int(p[0]), int(p[1])) for p in points]
        if len(pts) < 3:
            return
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if bw <= 0 or bh <= 0:
            return
        m = Image.new("1", (bw, bh), 0)
        d = ImageDraw.Draw(m)
        shifted = [(px - x0, py - y0) for px, py in pts]
        if fill:
            d.polygon(shifted, fill=1)
        else:
            d.polygon(shifted, outline=1)
        self._apply_mask(x0, y0, m, color)

    def round_rect(
        self,
        box: tuple[int, int, int, int],
        radius: int = 3,
        color: str = "black",
        fill: bool = False,
        width: int = 1,
    ) -> None:
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 < x0 or y1 < y0:
            return
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        r = max(0, min(int(radius), bw // 2, bh // 2))
        if r == 0:
            self.rect(box, color=color, fill=fill, width=width)
            return
        m = Image.new("1", (bw, bh), 0)
        d = ImageDraw.Draw(m)
        if r == 1 and bw >= 3 and bh >= 3:
            if fill:
                d.rectangle((1, 0, bw - 2, bh - 1), fill=1)
                d.rectangle((0, 1, bw - 1, bh - 2), fill=1)
            else:
                w = max(1, int(width))
                for i in range(min(w, bw // 2, bh // 2)):
                    d.line([(1 + i, i), (bw - 2 - i, i)], fill=1)
                    d.line([(1 + i, bh - 1 - i), (bw - 2 - i, bh - 1 - i)], fill=1)
                    d.line([(i, 1 + i), (i, bh - 2 - i)], fill=1)
                    d.line([(bw - 1 - i, 1 + i), (bw - 1 - i, bh - 2 - i)], fill=1)
                if w >= 2 and bw >= 4 and bh >= 4:
                    for px, py in ((1, 1), (bw - 2, 1), (1, bh - 2), (bw - 2, bh - 2)):
                        d.point((px, py), fill=1)
        else:
            if fill:
                d.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=r, fill=1)
            else:
                d.rounded_rectangle((0, 0, bw - 1, bh - 1), radius=r, outline=1, width=max(1, int(width)))
        self._apply_mask(x0, y0, m, color)

    def line(
        self,
        xy: list[tuple[int, int]] | tuple[tuple[int, int], ...],
        color: str = "black",
        width: int = 1,
    ) -> None:
        pts = [(int(p[0]), int(p[1])) for p in xy]
        if len(pts) < 2:
            return
        w = max(1, int(width))
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        pad = w + 1
        x0 = min(xs) - pad
        y0 = min(ys) - pad
        x1 = max(xs) + pad
        y1 = max(ys) + pad
        bw, bh = x1 - x0 + 1, y1 - y0 + 1
        if bw <= 0 or bh <= 0:
            return
        m = Image.new("1", (bw, bh), 0)
        ImageDraw.Draw(m).line([(px - x0, py - y0) for px, py in pts], fill=1, width=w)
        self._apply_mask(x0, y0, m, color)

    def dotted_hline(self, x0: int, y: int, x1: int, color: str = "black", step: int = 2) -> None:
        x0, y, x1 = int(x0), int(y), int(x1)
        if x1 < x0:
            x0, x1 = x1, x0
        step = max(1, int(step))
        cx0, cy0, cx1, cy1 = self._clip
        if not (cy0 <= y < cy1):
            return
        sx = max(x0, cx0)
        ex = min(x1, cx1 - 1)
        if sx > ex:
            return
        rem = (sx - x0) % step
        if rem:
            sx += step - rem
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None
        if color == "black":
            for px in range(sx, ex + 1, step):
                bp[px, y] = 1
                rp[px, y] = 0
                if ap is not None:
                    ap[px, y] = 1
        elif color == "red":
            for px in range(sx, ex + 1, step):
                rp[px, y] = 1
                bp[px, y] = 0
                if ap is not None:
                    ap[px, y] = 1
        elif color == "white":
            for px in range(sx, ex + 1, step):
                bp[px, y] = 0
                rp[px, y] = 0
                if ap is not None:
                    ap[px, y] = 1
        else:
            raise ValueError(f"unsupported ink color: {color!r}")

    def dotted_vline(self, x: int, y0: int, y1: int, color: str = "black", step: int = 2) -> None:
        x, y0, y1 = int(x), int(y0), int(y1)
        if y1 < y0:
            y0, y1 = y1, y0
        step = max(1, int(step))
        cx0, cy0, cx1, cy1 = self._clip
        if not (cx0 <= x < cx1):
            return
        sy = max(y0, cy0)
        ey = min(y1, cy1 - 1)
        if sy > ey:
            return
        rem = (sy - y0) % step
        if rem:
            sy += step - rem
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None
        if color == "black":
            for py in range(sy, ey + 1, step):
                bp[x, py] = 1
                rp[x, py] = 0
                if ap is not None:
                    ap[x, py] = 1
        elif color == "red":
            for py in range(sy, ey + 1, step):
                rp[x, py] = 1
                bp[x, py] = 0
                if ap is not None:
                    ap[x, py] = 1
        elif color == "white":
            for py in range(sy, ey + 1, step):
                bp[x, py] = 0
                rp[x, py] = 0
                if ap is not None:
                    ap[x, py] = 1
        else:
            raise ValueError(f"unsupported ink color: {color!r}")

    def checker_rect(self, box: tuple[int, int, int, int], color: str = "black", phase: int = 0) -> None:
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 < x0 or y1 < y0:
            return
        inter = _intersect_box((x0, y0, x1 + 1, y1 + 1), self._clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None
        p = int(phase) & 1
        if color == "black":
            for py in range(iy0, iy1):
                for px in range(ix0, ix1):
                    if ((px + py) & 1) == p:
                        bp[px, py] = 1
                        rp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        elif color == "red":
            for py in range(iy0, iy1):
                for px in range(ix0, ix1):
                    if ((px + py) & 1) == p:
                        rp[px, py] = 1
                        bp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        elif color == "white":
            for py in range(iy0, iy1):
                for px in range(ix0, ix1):
                    if ((px + py) & 1) == p:
                        bp[px, py] = 0
                        rp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        else:
            raise ValueError(f"unsupported ink color: {color!r}")

    def bayer_fill(self, box: tuple[int, int, int, int], level: int = 2, color: str = "black") -> None:
        lvl = max(0, min(5, int(level)))
        if lvl == 0:
            return
        if lvl == 5:
            self.rect(box, color=color, fill=True)
            return
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 < x0 or y1 < y0:
            return
        inter = _intersect_box((x0, y0, x1 + 1, y1 + 1), self._clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter
        thresh = BAYER_INK_LEVELS[lvl]
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None
        if color == "black":
            for py in range(iy0, iy1):
                row = BAYER_4X4[py & 3]
                for px in range(ix0, ix1):
                    if row[px & 3] < thresh:
                        bp[px, py] = 1
                        rp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        elif color == "red":
            for py in range(iy0, iy1):
                row = BAYER_4X4[py & 3]
                for px in range(ix0, ix1):
                    if row[px & 3] < thresh:
                        rp[px, py] = 1
                        bp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        elif color == "white":
            for py in range(iy0, iy1):
                row = BAYER_4X4[py & 3]
                for px in range(ix0, ix1):
                    if row[px & 3] < thresh:
                        bp[px, py] = 0
                        rp[px, py] = 0
                        if ap is not None:
                            ap[px, py] = 1
        else:
            raise ValueError(f"unsupported ink color: {color!r}")

    def heat_cell(self, box: tuple[int, int, int, int], level: int) -> None:
        lvl = max(0, min(12, int(level)))
        if lvl == 0:
            return
        x0, y0, x1, y1 = (int(v) for v in box)
        if x1 < x0 or y1 < y0:
            return
        inter = _intersect_box((x0, y0, x1 + 1, y1 + 1), self._clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter
        rt = HEAT_RED_THRESH[lvl]
        bt = HEAT_BLK_THRESH[lvl]
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None
        for py in range(iy0, iy1):
            row = BAYER_4X4[py & 3]
            for px in range(ix0, ix1):
                t = row[px & 3]
                if t < bt:
                    bp[px, py] = 1
                    rp[px, py] = 0
                    if ap is not None:
                        ap[px, py] = 1
                elif t < rt:
                    rp[px, py] = 1
                    bp[px, py] = 0
                    if ap is not None:
                        ap[px, py] = 1

    def ring_progress(
        self,
        cx: float,
        cy: float,
        radius: float,
        thickness: int,
        pct: float,
        *,
        start_deg: float = -90.0,
        sweep_deg: float = 360.0,
        fg_color: str = "black",
        track_style: str = "bayer",
        track_color: str = "black",
        ticks: int = 0,
        tick_color: str = "black",
        round_caps: bool = True,
        clockwise: bool = True,
    ) -> None:
        r_out = float(radius)
        if r_out < 2.0:
            return
        thick = max(1, min(int(round(thickness)), int(r_out)))
        r_in = max(0.0, r_out - thick)
        r_mid = 0.5 * (r_out + r_in)
        cap_r = 0.5 * thick
        cap_r2 = cap_r * cap_r

        pct_clamped = max(0.0, min(100.0, float(pct)))
        abs_sweep = max(0.0, min(360.0, float(sweep_deg)))
        is_full_circle = abs_sweep >= 359.999
        fg_sweep = abs_sweep * (pct_clamped / 100.0)
        sign = 1.0 if clockwise else -1.0

        start_rad = math.radians(start_deg)
        s_cap_x = cx + r_mid * math.cos(start_rad)
        s_cap_y = cy + r_mid * math.sin(start_rad)

        end_track_rad = math.radians(start_deg + sign * abs_sweep)
        et_cap_x = cx + r_mid * math.cos(end_track_rad)
        et_cap_y = cy + r_mid * math.sin(end_track_rad)

        end_fg_rad = math.radians(start_deg + sign * fg_sweep)
        ef_cap_x = cx + r_mid * math.cos(end_fg_rad)
        ef_cap_y = cy + r_mid * math.sin(end_fg_rad)

        use_track_caps = round_caps and not is_full_circle and thick >= 3
        use_fg_caps = round_caps and (0.0 < fg_sweep < 359.5) and thick >= 3

        bx0 = int(math.floor(cx - r_out))
        by0 = int(math.floor(cy - r_out))
        bx1 = int(math.ceil(cx + r_out)) + 1
        by1 = int(math.ceil(cy + r_out)) + 1
        inter = _intersect_box((bx0, by0, bx1, by1), self._clip)
        if inter is None:
            return
        ix0, iy0, ix1, iy1 = inter

        r_out_sq = (r_out + 0.35) ** 2
        r_in_sq_guard = max(0.0, (r_in - 1.5)) ** 2
        bp = self.black.load()
        rp = self.red.load()
        ap = self.alpha.load() if self.alpha is not None else None

        def put_ink(px: int, py: int, col: str) -> None:
            if col == "black":
                bp[px, py] = 1
                rp[px, py] = 0
            elif col == "red":
                rp[px, py] = 1
                bp[px, py] = 0
            elif col == "white":
                bp[px, py] = 0
                rp[px, py] = 0
            if ap is not None:
                ap[px, py] = 1

        atan2 = math.atan2
        hypot = math.hypot
        rad2deg = 180.0 / math.pi

        for py in range(iy0, iy1):
            dy = py - cy
            dy2 = dy * dy
            bayer_row = BAYER_4X4[py & 3]
            for px in range(ix0, ix1):
                dx = px - cx
                d2 = dx * dx + dy2
                if d2 > r_out_sq:
                    continue
                if r_in > 2.0 and d2 < r_in_sq_guard:
                    continue

                d = hypot(dx, dy)
                in_annulus = (r_in <= d <= r_out)
                if d < 1e-6:
                    rel = 0.0
                else:
                    ang = atan2(dy, dx) * rad2deg
                    rel = ((ang - start_deg) if clockwise else (start_deg - ang)) % 360.0

                in_fg = False
                if pct_clamped > 0.0:
                    if in_annulus and (fg_sweep >= 359.999 or rel <= fg_sweep):
                        in_fg = True
                    elif use_fg_caps:
                        if ((px - s_cap_x) ** 2 + (py - s_cap_y) ** 2 <= cap_r2) or (
                            (px - ef_cap_x) ** 2 + (py - ef_cap_y) ** 2 <= cap_r2
                        ):
                            if d <= r_out + 0.15:
                                in_fg = True

                if in_fg:
                    put_ink(px, py, fg_color)
                    continue

                if track_style == "none":
                    continue
                in_track = False
                if in_annulus and (is_full_circle or rel <= abs_sweep):
                    in_track = True
                elif use_track_caps:
                    if ((px - s_cap_x) ** 2 + (py - s_cap_y) ** 2 <= cap_r2) or (
                        (px - et_cap_x) ** 2 + (py - et_cap_y) ** 2 <= cap_r2
                    ):
                        if d <= r_out + 0.15:
                            in_track = True

                if not in_track:
                    continue

                if track_style == "bayer":
                    if bayer_row[px & 3] < 4:
                        put_ink(px, py, track_color)
                elif track_style == "outline":
                    on_edge = (d >= r_out - 1.0) or (d <= r_in + 1.0)
                    if not on_edge and not is_full_circle and not use_track_caps:
                        end_ang_tol = 90.0 / max(4.0, r_mid)
                        if rel <= end_ang_tol or abs(rel - abs_sweep) <= end_ang_tol:
                            on_edge = True
                    if on_edge:
                        put_ink(px, py, track_color)
                elif track_style == "dotted":
                    if abs(d - r_mid) <= 0.75 and ((px + py) & 1) == 0:
                        put_ink(px, py, track_color)

        if ticks > 0 and r_in >= 6.0:
            tick_len = 3.0 if r_in >= 14.0 else 2.0
            r_t0 = max(1.0, r_in - 1.5 - tick_len)
            r_t1 = max(1.0, r_in - 1.5)
            n_marks = ticks if is_full_circle else (ticks + 1)
            for k in range(n_marks):
                frac = k / float(ticks)
                ang_rad = math.radians(start_deg + sign * abs_sweep * frac)
                ca, sa = math.cos(ang_rad), math.sin(ang_rad)
                x_a = int(round(cx + r_t0 * ca))
                y_a = int(round(cy + r_t0 * sa))
                x_b = int(round(cx + r_t1 * ca))
                y_b = int(round(cy + r_t1 * sa))
                self.line([(x_a, y_a), (x_b, y_b)], color=tick_color, width=1)

    def text(
        self,
        xy: tuple[int, int],
        s: str,
        font: ImageFont.ImageFont | None = None,
        color: str = "black",
        *,
        size: int = 12,
        bold: bool = False,
        cjk: bool | None = None,
        align: str = "left",
        max_w: int | None = None,
        halo: str | None = None,
    ) -> int:
        s = str(s or "")
        if not s:
            return 0
        if font is None:
            use_cjk = has_cjk(s) if cjk is None else cjk
            font = get_font(size=size, bold=bold, cjk=use_cjk)
        elif has_cjk(s):
            meta = _FONT_META.get(id(font))
            if meta is not None and not meta[2]:
                font = get_font(size=meta[0], bold=meta[1], cjk=True)
        if max_w is not None:
            s = truncate_text(s, font, max_w)
            if not s:
                return 0
        l, t, tw, th = text_bbox_size(font, s)
        if tw <= 0 or th <= 0:
            return 0
        x, y = int(xy[0]), int(xy[1])
        if align == "center":
            x = x - tw // 2 - l
        elif align == "right":
            x = x - tw - l

        pad = 2
        mw = tw + pad * 2
        mh = th + pad * 2
        m = Image.new("1", (mw, mh), 0)
        d = ImageDraw.Draw(m)
        d.fontmode = "1"
        d.text((pad - l, pad - t), s, fill=1, font=font)
        mx = x + l - pad
        my = y + t - pad
        if halo:
            offsets = ((-1, -1), (0, -1), (1, -1), (-1, 0), (1, 0), (-1, 1), (0, 1), (1, 1)) if halo == "white" else ((-1, 0), (1, 0), (0, -1), (0, 1))
            for ox, oy in offsets:
                self._apply_mask(mx + ox, my + oy, m, halo)
        self._apply_mask(mx, my, m, color)
        return tw

    def truncate_text(self, s: str, font: ImageFont.ImageFont, max_w: int, ellipsis: str = "…") -> str:
        return truncate_text(s, font, max_w, ellipsis=ellipsis)

    def paste_masks(
        self,
        x: int,
        y: int,
        black_mask: Image.Image | None,
        red_mask: Image.Image | None,
        clip_box: tuple[int, int, int, int] | None = None,
    ) -> None:
        x, y = int(x), int(y)
        if black_mask is not None:
            self._apply_mask(x, y, black_mask, "black", clip_box=clip_box)
        if red_mask is not None:
            self._apply_mask(x, y, red_mask, "red", clip_box=clip_box)

    def to_planes(self) -> tuple[bytes, bytes]:
        b = self.black.tobytes()
        r = self.red.tobytes()
        if self.width == CANVAS_W and self.height == CANVAS_H:
            if len(b) != PLANE_BYTES or len(r) != PLANE_BYTES:
                raise ValueError(f"unexpected plane sizes: {len(b)}, {len(r)}")
        return b, r

    def to_preview_image(
        self,
        paper_rgb: tuple[int, int, int] = PAPER_RGB_DEFAULT,
        black_rgb: tuple[int, int, int] = BLACK_RGB_DEFAULT,
        red_rgb: tuple[int, int, int] = RED_RGB_DEFAULT,
    ) -> Image.Image:
        img = Image.new("RGB", (self.width, self.height), paper_rgb)
        img.paste(black_rgb, mask=self.black)
        img.paste(red_rgb, mask=self.red)
        return img

    def to_preview_rgba(
        self,
        paper_rgb: tuple[int, int, int] = PAPER_RGB_DEFAULT,
        black_rgb: tuple[int, int, int] = BLACK_RGB_DEFAULT,
        red_rgb: tuple[int, int, int] = RED_RGB_DEFAULT,
    ) -> Image.Image:
        """转为带精准透明通道的 RGBA 预览图（未绘制像素 alpha=0，含白底/白描边像素 alpha=255）。"""
        rgb = self.to_preview_image(paper_rgb=paper_rgb, black_rgb=black_rgb, red_rgb=red_rgb)
        if self.alpha is None:
            return rgb.convert("RGBA")
        alpha_l = self.alpha.point(lambda v: 255 if v else 0, mode="L")
        rgba = rgb.convert("RGBA")
        rgba.putalpha(alpha_l)
        return rgba


def pack_canvas(canvas: DualPlaneCanvas, max_compressed: int = MAX_COMPRESSED_DEFAULT) -> tuple[bytes, int]:
    """使用 todo_page 的标准 PackBits RLE 打包画布并返回 `(compressed_bytes, crc32)`。"""
    b_bytes, r_bytes = canvas.to_planes()
    comp = todo_page.packbits_encode(b_bytes) + todo_page.packbits_encode(r_bytes)
    if max_compressed is not None and len(comp) > max_compressed:
        raise ValueError(f"compressed canvas too big ({len(comp)} > {max_compressed})")
    return comp, todo_page.crc32(comp)


# ---------------------------------------------------------------------------
# 通用容器外观渲染引擎 (draw_widget_chrome)


# ---------------------------------------------------------------------------
# 统一数据上下文构建（对接 studio_data 0ms mtime 缓存与深度遥测）
# ---------------------------------------------------------------------------
_WEATHER_CACHE = weather_mod.ForecastCache()
_LOCAL_TM_CACHE: dict[str, tm_source.TmSource] = {}


def parse_open_meteo_weather(raw_json: bytes | str | dict, place: str = "") -> dict[str, Any]:
    if isinstance(raw_json, (bytes, bytearray)):
        data = json.loads(raw_json.decode("utf-8"))
    elif isinstance(raw_json, str):
        data = json.loads(raw_json)
    elif isinstance(raw_json, dict):
        data = raw_json
    else:
        raise ValueError("unsupported weather payload")

    cur = data.get("current") if isinstance(data.get("current"), dict) else {}
    daily_raw = data.get("daily") if isinstance(data.get("daily"), dict) else {}

    temp = cur.get("temperature_2m")
    feels = cur.get("apparent_temperature")
    hum = cur.get("relative_humidity_2m")
    wind = cur.get("wind_speed_10m")
    code = int(cur.get("weather_code", 0) or 0)
    is_day = int(cur.get("is_day", 1) if cur.get("is_day") is not None else 1)

    dates = daily_raw.get("time") or []
    codes = daily_raw.get("weather_code") or []
    tmaxs = daily_raw.get("temperature_2m_max") or []
    tmins = daily_raw.get("temperature_2m_min") or []
    pops = daily_raw.get("precipitation_probability_max") or []

    daily: list[dict[str, Any]] = []
    for i in range(min(len(dates), 5)):
        daily.append({
            "date": str(dates[i]),
            "code": int(codes[i]) if i < len(codes) and codes[i] is not None else code,
            "tmax": round(float(tmaxs[i])) if i < len(tmaxs) and tmaxs[i] is not None else None,
            "tmin": round(float(tmins[i])) if i < len(tmins) and tmins[i] is not None else None,
            "pop": int(pops[i]) if i < len(pops) and pops[i] is not None else 0,
        })

    alert = _weather_alert_label(code, temp, daily[0]["pop"] if daily else 0)
    return {
        "ok": True,
        "place": place or "Local",
        "temp": round(float(temp)) if temp is not None else None,
        "feels_like": round(float(feels)) if feels is not None else None,
        "humidity": int(round(float(hum))) if hum is not None else None,
        "wind": round(float(wind)) if wind is not None else None,
        "code": code,
        "is_day": bool(is_day),
        "daily": daily,
        "alert": alert,
        "sample": False,
    }


def _weather_alert_label(code: int, temp: float | None, pop: int) -> str:
    if code >= 95:
        return "STORM"
    if code in (65, 67, 82):
        return "HEAVY RAIN"
    if code in (75, 86):
        return "SNOW"
    if temp is not None and float(temp) >= 35:
        return "HEAT"
    if temp is not None and float(temp) <= 0:
        return "FREEZE"
    if pop >= 70:
        return f"RAIN {pop}%"
    return ""


def _sample_weather(place: str = "Shanghai", now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now()
    base_d = now.date()
    return {
        "ok": True,
        "place": place or "Shanghai",
        "temp": 22,
        "feels_like": 21,
        "humidity": 56,
        "wind": 12,
        "code": 2,
        "is_day": True,
        "daily": [
            {"date": (base_d + timedelta(days=0)).isoformat(), "code": 2, "tmax": 25, "tmin": 16, "pop": 15},
            {"date": (base_d + timedelta(days=1)).isoformat(), "code": 61, "tmax": 21, "tmin": 15, "pop": 75},
            {"date": (base_d + timedelta(days=2)).isoformat(), "code": 0, "tmax": 24, "tmin": 14, "pop": 10},
            {"date": (base_d + timedelta(days=3)).isoformat(), "code": 3, "tmax": 23, "tmin": 15, "pop": 25},
        ],
        "alert": "",
        "sample": True,
    }


def _sample_dashboard_msgs(now: datetime) -> dict[str, dict[str, Any]]:
    end = now.date()
    start, days = dashboard_v2.heat_window(end, 10)
    digits = []
    trend = []
    active = 0
    for i in range(days):
        wave = (math.sin(i * 0.42) + 1.0) * 0.5
        wd = (start + timedelta(days=i)).weekday()
        factor = 0.35 if wd >= 5 else 1.0
        val = int(round(wave * factor * 12))
        if i % 9 == 0:
            val = 0
        if i == days - 1:
            val = 9
        digits.append(dashboard_v2.HEAT_DIGITS[max(0, min(12, val))])
        trend.append(dashboard_v2.B64[max(0, min(63, int(val * 5)))])
        if val > 0:
            active += 1

    return {
        "dash": {
            "v": 2,
            "type": "dash",
            "st": "ok",
            "time": now.strftime("%m-%d %H:%M"),
            "main": {"l": "TODAY", "tok": "148,620,400", "cost": "$12.40"},
            "alt": {"l": "TOTAL", "tok": "7.13B"},
            "today_tokens_raw": 148_620_400,
            "total_tokens_raw": 7_130_000_000,
            "sample": True,
        },
        "quota": {
            "v": 2,
            "type": "quota",
            "st": "ok",
            "p": [
                {
                    "n": "Claude",
                    "plan": "Max 5x",
                    "i": [
                        {"l": "5h", "left": 78, "rst": "2h14m"},
                        {"l": "Week", "left": 62, "rst": "3d8h"},
                    ],
                },
                {
                    "n": "Codex",
                    "plan": "Plus",
                    "i": [
                        {"l": "5h", "left": 92, "rst": "4h05m"},
                        {"l": "Week", "left": 45, "rst": "5d2h"},
                    ],
                },
                {
                    "n": "Antigravity",
                    "plan": "Pro",
                    "i": [
                        {"l": "Gem 5h", "left": 65, "rst": "1h30m"},
                        {"l": "Gem Week", "left": 12, "rst": "2d6h"},
                        {"l": "C/G 5h", "left": 72, "rst": "2h10m"},
                        {"l": "C/G Week", "left": 64, "rst": "3d1h"},
                    ],
                },
                {
                    "n": "DeepSeek",
                    "plan": "PAYG",
                    "bal": "¥38.60",
                    "txt": [{"s": "Today ¥4.20"}],
                },
            ],
            "sample": True,
        },
        "models": {
            "v": 2,
            "type": "models",
            "st": "ok",
            "scope": "TODAY",
            "m": [
                ["claude-opus-4-6", "84.2M", 57],
                ["gpt-5.4-codex", "36.1M", 24],
                ["gemini-3.1-pro", "19.8M", 13],
                ["deepseek-v3.2", "8.5M", 6],
            ],
            "sample": True,
        },
        "heat": {
            "v": 2,
            "type": "heat",
            "st": "ok",
            "start": start.isoformat(),
            "end": end.isoformat(),
            "rows": 7,
            "d": "".join(digits),
            "t": "".join(trend),
            "peak": "820M",
            "active": active,
            "sample": True,
        },
        "mouse": {
            "v": 2,
            "type": "mouse",
            "st": "ok",
            "pct": 76,
            "chg": False,
            "at": now.strftime("%H:%M"),
            "sample": True,
        },
    }


def _sample_todos() -> list[dict[str, Any]]:
    return [
        {"text": "评审 Studio 画布引擎与三色抖动", "done": False, "important": True},
        {"text": "测试 ESP32 32KB RLE 传输固件", "done": False, "important": False},
        {"text": "整理周报与 Token 成本统计", "done": True, "important": False},
        {"text": "给鼠标充电并检查固件 OTA", "done": False, "important": False},
    ]


def _cached_weather_only(lat: float, lon: float) -> bytes | None:
    key = (round(lat, 4), round(lon, 4))
    with _WEATHER_CACHE._lock:
        if key == _WEATHER_CACHE._key and _WEATHER_CACHE._body:
            if _WEATHER_CACHE._clock() - _WEATHER_CACHE._at < _WEATHER_CACHE._ttl:
                return _WEATHER_CACHE._body
    return None


def _get_cached_tm_source(tm_file: Any) -> tm_source.TmSource:
    key = str(tm_file or "")
    src = _LOCAL_TM_CACHE.get(key)
    if src is None:
        src = tm_source.TmSource(tm_file, keep_last=True)
        _LOCAL_TM_CACHE[key] = src
    return src


def _model_speed_rows(cfg: dict) -> dict[str, list[dict]]:
    """tokscale 各模型速率（后台刷新的缓存，永不阻塞）：{today|week|month|all: [{model, tps, out, ms, samples}]}。"""
    try:
        import model_speed
        src = model_speed.shared_source(cfg)
        return {w: src.rows(w) for w in model_speed.WINDOWS}
    except Exception as exc:  # noqa: BLE001
        log.debug("model speed unavailable: %s", exc)
        return {}


def _sample_model_speed() -> dict[str, list[dict]]:
    import studio_data
    return studio_data.sample_model_speed()


def _dash_opts(v2: dict) -> dict[str, Any]:
    """画布数据上下文里的仪表盘设置（来自 cfg["v2"]）：primary / calendar / models_view / speed_window。"""
    sw = str(v2.get("speed_window") or "today")
    return {
        "primary": "total" if v2.get("primary") == "total" else "today",
        "calendar": bool(v2.get("calendar")),
        "models_view": "speed" if v2.get("models_view") == "speed" else "share",
        "speed_window": sw if sw in ("today", "week", "month", "all") else "today",
    }


def build_studio_data_context(
    cfg: dict | None,
    last_msgs: dict | None = None,
    allow_network_weather: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """构建渲染 Studio 画布所需的统一数据上下文，复用持久化 mtime 缓存并调用 `studio_data.enrich_studio_context`。"""
    cfg = cfg if isinstance(cfg, dict) else {}
    msgs_in = last_msgs if isinstance(last_msgs, dict) else {}
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()

    v2 = cfg.get("v2") if isinstance(cfg.get("v2"), dict) else {}
    samples = _sample_dashboard_msgs(now)

    need_tm = any(k not in msgs_in for k in ("dash", "quota", "models", "heat"))
    built: dict[str, dict] = {}
    models_msg: dict | None = None
    try:
        snap = None
        try:
            import studio_data as _sd
            if hasattr(_sd, "get_cached_hub_data"):
                _, snap, _, _ = _sd.get_cached_hub_data(v2.get("tm_file"), now, keep_last=True)
        except Exception:  # noqa: BLE001
            snap = None
        if snap is None:
            src = _get_cached_tm_source(v2.get("tm_file"))
            snap = src.snapshot(now)
        if snap is not None and dashboard_v2.tm_state(snap, now) != "na":
            primary = str(v2.get("primary") or "today")
            if need_tm:
                built = dashboard_v2.build_all(
                    snap,
                    None,
                    now,
                    primary=primary,
                    heat_rows=int(v2.get("heat_rows") or 7),
                    heat_weeks=int(v2.get("heat_weeks") or 10),
                    calendar=bool(v2.get("calendar")),
                    refresh_min=int(v2.get("refresh_min") or 3),
                    quota_providers=v2.get("quota_providers"),
                    models_view=str(v2.get("models_view") or "share"),
                    speed_window=str(v2.get("speed_window") or "today"),
                    cfg=cfg,
                )
                built["dash"]["today_tokens_raw"] = snap.today_tokens
                built["dash"]["total_tokens_raw"] = snap.total_tokens
            # 画布组件按自己的高度显示模型行，可以比固件 models 消息（最多 5 项）更多
            rows = snap.models if primary == "total" else snap.today_models
            models_msg = dashboard_v2.build_models(snap, now, primary=primary)
            models_msg["m"] = [[m.name, dashboard_v2.fmt_tokens(m.tokens), m.pct] for m in rows]
    except Exception as exc:  # noqa: BLE001
        log.debug("studio local tm snapshot unavailable: %s", exc)

    ctx: dict[str, Any] = {"now": now, "model_speed": _model_speed_rows(cfg), "dash_opts": _dash_opts(v2)}
    try:
        import zcode_source
        ctx["zcode"] = zcode_source.snapshot(cfg.get("zcode_db"), cfg.get("zcode_session"))
    except Exception as exc:  # noqa: BLE001
        log.debug("zcode stats unavailable: %s", exc)
        ctx["zcode"] = None
    for k in ("dash", "quota", "models", "heat", "mouse"):
        candidate = msgs_in.get(k)
        if k == "models" and isinstance(models_msg, dict):
            ctx[k] = models_msg
        elif isinstance(candidate, dict) and candidate.get("st") != "na":
            ctx[k] = candidate
        elif k in built and built[k].get("st") != "na":
            ctx[k] = built[k]
        else:
            ctx[k] = samples[k]

    if str(v2.get("models_view") or "") == "speed":
        # 经典面板预览的 MODELS 走速率视图；ctx["models"] 仍是占比（studio 数据字段按占比解析），固件预览读 models_wire
        try:
            mm = ctx["models"] if isinstance(ctx.get("models"), dict) else {}
            ctx["models_wire"] = dashboard_v2.speed_msg(
                [str(r[0]) for r in (mm.get("m") or []) if r], str(mm.get("st") or "ok"),
                _dash_opts(v2)["speed_window"], cfg)
        except Exception as exc:  # noqa: BLE001
            log.debug("studio speed models unavailable: %s", exc)

    wx_opts = weather_mod.weather_options(cfg)
    place = (wx_opts or {}).get("place") or "Shanghai"
    if isinstance(msgs_in.get("weather"), dict):
        ctx["weather"] = msgs_in["weather"]
    else:
        wx_data = None
        if wx_opts and wx_opts.get("lat") is not None and wx_opts.get("lon") is not None:
            lat, lon = float(wx_opts["lat"]), float(wx_opts["lon"])
            try:
                raw_body = _WEATHER_CACHE.get(lat, lon) if allow_network_weather else _cached_weather_only(lat, lon)
                if raw_body:
                    wx_data = parse_open_meteo_weather(raw_body, place=place)
            except Exception as exc:  # noqa: BLE001
                log.debug("studio weather fetch unavailable: %s", exc)
        ctx["weather"] = wx_data if wx_data is not None else _sample_weather(place=place, now=now)

    if isinstance(msgs_in.get("todos"), list):
        ctx["todos"] = todo_page.normalize_items(msgs_in["todos"])
    elif isinstance(v2.get("todo"), dict) and "items" in v2["todo"]:
        ctx["todos"] = todo_page.todo_items(cfg)
    else:
        ctx["todos"] = _sample_todos()

    try:
        import studio_data
    except ImportError:
        studio_data = None
    if studio_data is not None:
        try:
            ctx = studio_data.enrich_studio_context(ctx, cfg=cfg, allow_network_weather=allow_network_weather)
            if hasattr(studio_data, "data_generation"):
                ctx["_gen"] = studio_data.data_generation(ctx)
        except Exception as exc:  # noqa: BLE001
            log.debug("studio_data.enrich_studio_context failed safely: %s", exc)

    return ctx


def build_sample_context(now: datetime | None = None, cfg: dict | None = None) -> dict[str, Any]:
    """「示例数据」开关用的满数据样例上下文：所有来源都用内置样例，列表填满、文字偏长，方便暴露溢出。

    不读本机遥测 / 配置 / 网络（pc_stats 除外，它是 5 秒缓存的本机读数）。
    """
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    samples = _sample_dashboard_msgs(now)
    samples["models"]["m"] = [
        ["claude-opus-4-6-thinking-20260101", "84.2M", 38], ["gpt-5.4-codex-high", "36.1M", 17],
        ["gemini-3.1-pro-preview", "19.8M", 12], ["deepseek-v3.2-exp", "8.5M", 9],
        ["claude-sonnet-4-5", "6.4M", 7], ["qwen3-coder-plus", "4.2M", 6],
        ["kimi-k2-thinking", "2.9M", 5], ["glm-4.6", "1.7M", 3],
    ]
    v2 = (cfg or {}).get("v2") if isinstance(cfg, dict) else None
    # 示例数据也跟随当前仪表盘设置（占比 / 速率等），否则开着示例数据时切换没反应
    ctx: dict[str, Any] = {"now": now, "model_speed": _sample_model_speed(),
                           "dash_opts": _dash_opts(v2 if isinstance(v2, dict) else {})}
    ctx["zcode"] = {
        "session_id": "sess_sample", "title": "示例会话：ZCode 解码速度与长标题溢出测试",
        "model": "glm-5.3", "calls": 122,
        "decode_tok_s": 111.6, "whole_tok_s": 62.0,
        "last_tok_s": 72.3, "last_tpm": 717400, "last_decode_tok_s": 99.3,
    }
    for k in ("dash", "quota", "models", "heat", "mouse"):
        ctx[k] = samples[k]
    ctx["weather"] = _sample_weather(place="Shanghai", now=now)
    ctx["todos"] = _sample_todos() + [
        {"text": "给下周的画布工坊评审准备演示用的示例数据和截图", "done": False, "important": True},
        {"text": "回复邮件并同步固件升级计划", "done": False, "important": False},
        {"text": "备份配置文件到网盘", "done": True, "important": False},
        {"text": "检查额度重置时间", "done": False, "important": False},
        {"text": "整理桌面", "done": False, "important": False},
        {"text": "读论文：长上下文缓存命中率分析", "done": False, "important": False},
        {"text": "购买墨水屏备用排线", "done": False, "important": True},
        {"text": "更新 README", "done": True, "important": False},
    ]
    import studio_data
    ctx = studio_data.enrich_studio_context(ctx, cfg=None, allow_network_weather=False)
    ctx["sample_data"] = True
    return ctx
