#!/usr/bin/env python3
"""U8g2 点阵字体解码：画布工坊用固件同一套字形（helv / logisoso / 文泉驿）画字，和真屏一致。

字库来自固件依赖 U8g2_for_Adafruit_GFX 的 u8g2_fonts.c，提取成 fw_fonts.bin（名字 + 长度 + 原始字节）。
格式见 u8g2 源码 u8g2_font.c：23 字节头 + 逐字形 RLE 位流（低位先读）。
"""
from __future__ import annotations

import struct
from functools import lru_cache
from pathlib import Path

from PIL import Image

FONT_FILE = Path(__file__).resolve().parent / "fw_fonts.bin"

# 固件字体清单（界面下拉框用）：名字 -> 中文说明
FONT_LABELS: dict[str, str] = {
    "helvR08": "Helvetica 8", "helvB08": "Helvetica 粗 8",
    "helvR10": "Helvetica 10", "helvB10": "Helvetica 粗 10",
    "helvB12": "Helvetica 粗 12", "helvB14": "Helvetica 粗 14",
    "helvR18": "Helvetica 18", "helvB18": "Helvetica 粗 18", "helvB24": "Helvetica 粗 24",
    "logisoso20": "Logisoso 20 (数字)", "logisoso24": "Logisoso 24 (数字)",
    "logisoso28": "Logisoso 28 (数字)", "logisoso32": "Logisoso 32 (数字)",
    "logisoso38": "Logisoso 38 (纯数字)", "logisoso54": "Logisoso 54 (数字)",
    "wqy12": "文泉驿 12 (中文)", "wqy14": "文泉驿 14 (中文)",
}
_FILE_NAMES = {
    "helvR08": "helvR08_tf", "helvB08": "helvB08_tf", "helvR10": "helvR10_tf", "helvB10": "helvB10_tf",
    "helvB12": "helvB12_tf", "helvB14": "helvB14_tf", "helvR18": "helvR18_tf", "helvB18": "helvB18_tf",
    "helvB24": "helvB24_tf", "logisoso20": "logisoso20_tr", "logisoso24": "logisoso24_tr",
    "logisoso28": "logisoso28_tr", "logisoso32": "logisoso32_tr", "logisoso38": "logisoso38_tn",
    "logisoso54": "logisoso54_tr", "wqy12": "wqy12_t_chinese3", "wqy14": "wqy14_t_chinese3",
}


@lru_cache(maxsize=1)
def _raw_fonts() -> dict[str, bytes]:
    out: dict[str, bytes] = {}
    try:
        data = FONT_FILE.read_bytes()
    except OSError:
        return out
    i = 0
    while i < len(data):
        n = data[i]
        name = data[i + 1:i + 1 + n].decode()
        i += 1 + n
        (ln,) = struct.unpack_from("<I", data, i)
        i += 4
        out[name] = data[i:i + ln]
        i += ln
    return out


def available() -> bool:
    return bool(_raw_fonts())


class _Bits:
    __slots__ = ("d", "p", "b")

    def __init__(self, d: bytes, p: int) -> None:
        self.d, self.p, self.b = d, p, 0

    def u(self, cnt: int) -> int:
        d, p, b = self.d, self.p, self.b
        val = d[p] >> b
        nb = b + cnt
        if nb >= 8:
            s = 8 - b
            p += 1
            if p < len(d):
                val |= d[p] << s
            nb -= 8
        self.p, self.b = p, nb
        return val & ((1 << cnt) - 1)

    def s(self, cnt: int) -> int:
        return self.u(cnt) - (1 << (cnt - 1))


class U8Font:
    """一套 U8g2 字体：取字形、量宽度、画到 1-bit mask。"""

    def __init__(self, name: str, data: bytes) -> None:
        self.name = name
        self.d = data
        h = data
        self.glyph_cnt = h[0]
        self.bp0, self.bp1 = h[2], h[3]
        self.bw, self.bh, self.bx, self.by, self.bd = h[4], h[5], h[6], h[7], h[8]
        self.max_w, self.max_h = h[9], h[10]
        sb = lambda v: v - 256 if v > 127 else v  # noqa: E731
        self.ascent = sb(h[13])          # 大写 A 的高度
        self.descent = sb(h[14])         # g 的下沉（负数）
        self.pos_A = (h[17] << 8) | h[18]
        self.pos_a = (h[19] << 8) | h[20]
        self.pos_uni = (h[21] << 8) | h[22]
        self._cache: dict[int, tuple | None] = {}

    # ---- 字形查找 -------------------------------------------------------
    def _find(self, cp: int) -> int | None:
        d = self.d
        p = 23
        if cp <= 255:
            if cp >= ord("a"):
                p += self.pos_a
            elif cp >= ord("A"):
                p += self.pos_A
            while p < len(d):
                e = d[p]
                if e == 0:
                    return None
                if e == cp:
                    return p + 2
                step = d[p + 1]
                if step == 0:
                    return None
                p += step
            return None
        p += self.pos_uni
        if self.pos_uni == 0 or p + 4 > len(d):
            return None
        table = p
        while True:
            off = (d[table] << 8) | d[table + 1]
            e = (d[table + 2] << 8) | d[table + 3]
            p += off
            table += 4
            if e >= cp or table + 4 > len(d):
                break
        while p + 3 <= len(d):
            e = (d[p] << 8) | d[p + 1]
            if e == 0:
                return None
            if e == cp:
                return p + 3
            step = d[p + 2]
            if step == 0:
                return None
            p += step
        return None

    def glyph(self, cp: int):
        """-> (w, h, x, y, dx, rows) ；rows 为 h 行 w 位的布尔列表。缺字返回 None。"""
        if cp in self._cache:
            return self._cache[cp]
        g = None
        p = self._find(cp)
        if p is not None:
            r = _Bits(self.d, p)
            w, h = r.u(self.bw), r.u(self.bh)
            x, y, dx = r.s(self.bx), r.s(self.by), r.s(self.bd)
            rows = [[False] * w for _ in range(h)]
            if w > 0 and h > 0:
                cx = cy = 0
                while cy < h:
                    a, b = r.u(self.bp0), r.u(self.bp1)
                    while True:
                        for cnt, on in ((a, False), (b, True)):
                            for _ in range(cnt):
                                if cy < h and on:
                                    rows[cy][cx] = True
                                cx += 1
                                if cx >= w:
                                    cx = 0
                                    cy += 1
                        if r.u(1) == 0:
                            break
            g = (w, h, x, y, dx, rows)
        self._cache[cp] = g
        return g

    def advance(self, cp: int) -> int:
        g = self.glyph(cp)
        return g[4] if g else 0

    def has(self, cp: int) -> bool:
        return self.glyph(cp) is not None


@lru_cache(maxsize=32)
def get(name: str) -> U8Font | None:
    raw = _raw_fonts().get(_FILE_NAMES.get(name, name))
    return U8Font(name, raw) if raw else None


# ---------------------------------------------------------------------------
# 混排：ASCII 用主字体，中文自动落到文泉驿；同一基线
# ---------------------------------------------------------------------------
def _cjk_for(main: U8Font) -> U8Font | None:
    return get("wqy14" if (main.ascent >= 10) else "wqy12")


def _font_for_char(main: U8Font, ch: str) -> U8Font | None:
    cp = ord(ch)
    if main.has(cp):
        return main
    if cp > 127:
        alt = _cjk_for(main)
        if alt is not None and alt.has(cp):
            return alt
    # logisoso38 纯数字：字母落到同高的 logisoso32
    if main.name == "logisoso38":
        alt = get("logisoso32")
        if alt is not None and alt.has(cp):
            return alt
    return None


def text_width(main: U8Font, s: str) -> int:
    w = 0
    for ch in s:
        f = _font_for_char(main, ch)
        w += f.advance(ord(ch)) if f else max(3, main.ascent // 2)
    return w


def fw_width(main: U8Font, s: str) -> int:
    """和固件 U8g2_for_Adafruit_GFX::getUTF8Width 同口径：最后一个字不用字距，而用字形实际宽度 + x 偏移。"""
    w = text_width(main, s)
    if not s:
        return w
    f = _font_for_char(main, s[-1])
    g = f.glyph(ord(s[-1])) if f else None
    if g and g[0] != 0:
        w += g[0] + g[2] - g[4]
    return w


def metrics(main: U8Font, s: str = "") -> tuple[int, int]:
    """(ascent, descent)：基线以上 / 以下的像素（descent 为正数）；含中文时取两者最大。"""
    asc, desc = main.ascent, -main.descent
    if any(ord(c) > 127 for c in s):
        alt = _cjk_for(main)
        if alt is not None:
            asc, desc = max(asc, alt.ascent), max(desc, -alt.descent)
    return asc, desc


def truncate(main: U8Font, s: str, max_w: int, ellipsis: str = "...") -> str:
    if text_width(main, s) <= max_w:
        return s
    ew = text_width(main, ellipsis)
    out = s
    while out and text_width(main, out) + ew > max_w:
        out = out[:-1]
    return (out.rstrip() + ellipsis) if out else ""


def draw(mask: Image.Image, x: int, baseline: int, s: str, main: U8Font) -> int:
    """把文字画到 'L' mask（255=有墨）；返回结束的 x。"""
    px = mask.load()
    W, H = mask.size
    cx = x
    for ch in s:
        f = _font_for_char(main, ch)
        if f is None:
            cx += max(3, main.ascent // 2)
            continue
        g = f.glyph(ord(ch))
        w, h, gx, gy, dx, rows = g
        top = baseline - (h + gy)
        left = cx + gx
        for ry in range(h):
            yy = top + ry
            if 0 <= yy < H:
                row = rows[ry]
                for rx in range(w):
                    if row[rx]:
                        xx = left + rx
                        if 0 <= xx < W:
                            px[xx, yy] = 255
        cx += dx
    return cx


# 自动选字：按 (字号, 粗体, 是否以数字为主) 映射到固件里同级别的字体
_BOLD_STEPS = ((9, "helvB08"), (11, "helvB10"), (13, "helvB12"), (17, "helvB14"), (23, "helvB18"), (999, "helvB24"))
_REG_STEPS = ((9, "helvR08"), (15, "helvR10"), (999, "helvR18"))
_NUM_STEPS = ((21, "logisoso20"), (25, "logisoso24"), (29, "logisoso28"), (35, "logisoso32"),
              (45, "logisoso38"), (999, "logisoso54"))


def auto_font(size: int, bold: bool, s: str) -> str:
    core = [c for c in s if not c.isspace()]
    numeric = bool(core) and sum(c.isdigit() or c in ".,:%$¥-+/×" for c in core) >= 0.6 * len(core)
    if size >= 20 and numeric:
        steps = _NUM_STEPS
    elif bold:
        steps = _BOLD_STEPS
    else:
        steps = _REG_STEPS
    for lim, name in steps:
        if size <= lim:
            return name
    return steps[-1][1]
