"""画布工坊 V4 元素渲染：把元素列表画到 DualPlaneCanvas 上（见 docs/studio-v4.md）。

接口：render_layout / render_elements_preview / resolve_template。
所有绘制都是 1-bit 无抗锯齿，渲染结果是确定的（同输入同字节）。
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from collections import OrderedDict
from datetime import date, timedelta
from functools import partial
from typing import Any

from PIL import Image, ImageChops, ImageDraw

import coerce
import dashboard_v2
import studio_data
from studio_canvas import (
    DualPlaneCanvas,
    get_font,
    has_cjk,
    text_bbox_size,
    text_width,
    truncate_text,
)

log = logging.getLogger("epaper_host.studio")

FONT_SIZES = (10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64)
INKS = ("black", "red", "white")

DEFAULTS: dict[str, dict[str, Any]] = {
    "text": {"text": "文字", "size": 14, "bold": False, "color": "black", "align": "left",
             "valign": "top", "fit": "shrink", "wrap": False, "upper": False, "font": "system"},
    "rect": {"fill": "none", "stroke": "black", "stroke_w": 1, "radius": 0, "dash": "solid"},
    "line": {"color": "black", "width": 1, "dash": "solid"},
    "bar": {"field": "quota.Claude.5h_left", "value": None, "color": "auto", "track": "outline",
            "style": "solid", "segments": 10, "invert": False, "direction": "h"},
    "ring": {"field": "quota.Claude.5h_left", "value": None, "thickness": 6, "color": "auto",
             "track": "dither", "sweep": 360, "center": "{quota.Claude.5h_left|pct}%",
             "center_size": 16, "center_bold": True},
    "chart": {"field": "tm.trend_15d", "field2": "", "kind": "line", "color": "black", "alert_color": "red",
              "labels": "ends", "label_size": 10, "baseline": True, "max_marker": True, "last_marker": False},
    "icon": {"name": "weather", "field": "", "color": "black", "accent": "red"},
    "image": {"path": ""},
    "list": {"source": "todo", "max_items": 5, "size": 12, "row_h": 18, "marker": "auto",
             "show_value": True, "color": "black", "alert_color": "red", "divider": False},
    "component": {},
}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
# 取值小工具（实现见 coerce.py）；_int 连 default 一起裁剪，与旧实现一致
_int = partial(coerce.as_int, clamp_default=True)
_bool = coerce.as_bool


def _ink(v: Any, default: str = "black") -> str:
    return v if v in INKS else default


def _props(el: dict) -> dict[str, Any]:
    p = dict(DEFAULTS.get(str(el.get("type")), {}))
    raw = el.get("props")
    if isinstance(raw, dict):
        p.update(raw)
    return p


def _paste(cv: DualPlaneCanvas, x: int, y: int, mask: Image.Image, color: str) -> None:
    cv._apply_mask(x, y, mask, color)  # noqa: SLF001 - 同包内部接口


def _fill(cv: DualPlaneCanvas, x0: int, y0: int, x1: int, y1: int, color: str) -> None:
    if x1 >= x0 and y1 >= y0:
        cv.rect((x0, y0, x1, y1), color, fill=True)


def _pattern_mask(x: int, y: int, w: int, h: int, region: Image.Image | None = None) -> Image.Image:
    """25% 网点（绝对坐标，偶数行偶数列），可选限制在 region 内。"""
    row_a = [1 if ((x + i) & 1) == 0 else 0 for i in range(w)]
    row_b = [0] * w
    data: list[int] = []
    for j in range(h):
        data.extend(row_a if ((y + j) & 1) == 0 else row_b)
    m = Image.new("1", (w, h), 0)
    m.putdata(data)
    if region is not None:
        m = ImageChops.logical_and(m, region.convert("1"))
    return m


def _dots(cv: DualPlaneCanvas, x0: int, y0: int, x1: int, y1: int, color: str = "black",
          region: Image.Image | None = None) -> None:
    w, h = x1 - x0 + 1, y1 - y0 + 1
    if w <= 0 or h <= 0:
        return
    _paste(cv, x0, y0, _pattern_mask(x0, y0, w, h, region), color)


def _checker(cv: DualPlaneCanvas, x0: int, y0: int, x1: int, y1: int, color: str = "black") -> None:
    cv.checker_rect((x0, y0, x1, y1), color)


def _field_ink(color: Any, alert: bool, default: str = "black") -> str:
    if color == "auto":
        return "red" if alert else "black"
    return _ink(color, default)


def _resolve(ctx: dict, fid: str) -> Any:
    return studio_data.resolve_field(ctx, fid, {})


# ---------------------------------------------------------------------------
# 模板
# ---------------------------------------------------------------------------
def resolve_template(text: str, ctx: dict) -> tuple[str, bool]:
    """{字段ID} / {字段ID|sub|label|pct|unit}；未知字段 -> `--`；`{{` `}}` 转义。返回 (文字, 是否含 alert 字段)。"""
    s = str(text if text is not None else "")
    out: list[str] = []
    alert = False
    i, n = 0, len(s)
    while i < n:
        ch = s[i]
        if ch == "{":
            if i + 1 < n and s[i + 1] == "{":
                out.append("{")
                i += 2
                continue
            j = s.find("}", i + 1)
            if j < 0:
                out.append(s[i:])
                break
            inner = s[i + 1:j]
            fid, _, mod = inner.partition("|")
            fid, mod = fid.strip(), mod.strip().lower()
            try:
                rf = _resolve(ctx, fid)
            except Exception:  # noqa: BLE001
                rf = None
            if rf is None or not fid:
                out.append("--")
            else:
                alert = alert or bool(rf.is_alert)
                if mod == "sub":
                    out.append(str(rf.sub))
                elif mod == "label":
                    out.append(str(rf.label))
                elif mod == "unit":
                    out.append(str(rf.unit))
                elif mod == "pct":
                    out.append(str(int(round(rf.pct))) if rf.pct is not None else "--")
                elif mod == "num":
                    # 只取数字：24°C -> 24（大号 Logisoso 没有 ° 字形，单位另外写）
                    mm = re.search(r"-?\d+(?:\.\d+)?", str(rf.value))
                    out.append(mm.group(0) if mm else "--")
                elif mod == "int":
                    # 去掉小数部分：$3,675.29 -> $3,675；19.7B 这类带单位的缩写不动
                    out.append(re.sub(r"(\d)\.\d+(?![0-9A-Za-z])", r"\1", str(rf.value)))
                else:
                    out.append(str(rf.value))
            i = j + 1
        elif ch == "}":
            out.append("}")
            i += 2 if (i + 1 < n and s[i + 1] == "}") else 1
        else:
            out.append(ch)
            i += 1
    return "".join(out), alert


# ---------------------------------------------------------------------------
# 文字
# ---------------------------------------------------------------------------
_TOKEN_RE = re.compile(r"\s+|[⺀-￿]|[^\s⺀-￿]+")


def _wrap_lines(text: str, font: Any, max_w: int) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        cur = ""
        for tok in _TOKEN_RE.findall(para):
            if text_width(font, cur + tok) <= max_w or not cur.strip():
                if not cur and tok.isspace():
                    continue
                cur += tok
                while text_width(font, cur) > max_w and len(cur) > 1 and not cur.isspace():
                    k = len(cur) - 1
                    while k > 1 and text_width(font, cur[:k]) > max_w:
                        k -= 1
                    lines.append(cur[:k])
                    cur = cur[k:]
            else:
                lines.append(cur.rstrip())
                cur = tok.lstrip()
        lines.append(cur.rstrip())
    return lines


def _ref_metrics(font: Any, cjk: bool) -> tuple[int, int]:
    """(参考字形顶部偏移, 参考字形高度)：拉丁用 H，中文用「国」。"""
    _, t, _, h = text_bbox_size(font, "国" if cjk else "H")
    return t, max(1, h)


def _fit_sizes(size: int) -> list[int]:
    return [s for s in FONT_SIZES if s <= size][::-1] or [10]


def _line_h(size: int, cjk: bool) -> int:
    """换行时的行距（基线到基线）：中文（含中英混排，整行走宋体点阵）要松一点。"""
    if cjk:
        return int(round(size * 1.5))
    return int(round(size * (1.15 if size >= 24 else 1.3)))


def _draw_text_block(cv: DualPlaneCanvas, x: int, y: int, w: int, h: int, s: str, *, size: int,
                     bold: bool, color: str, align: str, valign: str, fit: str, wrap: bool) -> None:
    if not s:
        return
    cjk = has_cjk(s)
    sizes = [size] + [v for v in _fit_sizes(size) if v != size] if size not in FONT_SIZES else _fit_sizes(size)
    if fit != "shrink":
        sizes = [size]
    chosen = sizes[-1]
    lines: list[str] = []
    for sz in sizes:
        f = get_font(sz, bold, cjk)
        _, rh_ = _ref_metrics(f, cjk)
        lh_ = _line_h(sz, cjk)
        if wrap:
            lines = _wrap_lines(s, f, w)
            ok = rh_ + (len(lines) - 1) * lh_ <= h
        else:
            lines = s.split("\n")
            widest = max(text_width(f, ln) for ln in lines)
            ink_h = max(text_bbox_size(f, ln)[3] for ln in lines)
            ok = widest <= w and rh_ + (len(lines) - 1) * lh_ <= h and ink_h <= h
        chosen = sz
        if ok:
            break
    font = get_font(chosen, bold, cjk)
    ax = x if align == "left" else (x + w // 2 if align == "center" else x + w)
    ref_t, ref_h = _ref_metrics(font, cjk)
    if len(lines) == 1 and not wrap:
        ln = truncate_text(lines[0], font, w)
        if not ln:
            return
        _, t, _, th = text_bbox_size(font, ln)
        # 以参考字形（拉丁 H / 中文「国」）定位，同一字号的不同文字基线一致；再夹回框内，绝不被裁
        if valign == "middle":
            top = y + (h - ref_h) // 2
        elif valign == "bottom":
            top = y + h - ref_h
        else:
            top = y
        oy = top - ref_t
        if th <= h:
            oy = max(y - t, min(oy, y + h - th - t))
        cv.text((ax, oy), ln, font, color, align=align)
        return
    lh = _line_h(chosen, cjk)
    block = ref_h + (len(lines) - 1) * lh          # 第一行字顶到最后一行字底
    top = y if valign == "top" else (y + (h - block) // 2 if valign == "middle" else y + h - block)
    for i, ln in enumerate(lines):
        ln = truncate_text(ln, font, w)
        if not ln:
            continue
        oy = top + i * lh - ref_t
        cv.text((ax, oy), ln, font, color, align=align)


# 固件字体（U8g2 点阵）：font="fw" 按字号自动选，或直接给字体名（helvB12 / logisoso32 / wqy14 …）
_FW_SHRINK = ("helvB24", "helvB18", "helvB14", "helvB12", "helvB10", "helvB08")
_FW_SHRINK_R = ("helvR18", "helvR10", "helvR08")
_FW_SHRINK_N = ("logisoso54", "logisoso38", "logisoso32", "logisoso28", "logisoso24", "logisoso20", "helvB14", "helvB12")


def _fw_candidates(name: str) -> list[str]:
    for chain in (_FW_SHRINK_N, _FW_SHRINK, _FW_SHRINK_R):
        if name in chain:
            return list(chain[chain.index(name):])
    return [name]


def _draw_text_fw(cv: DualPlaneCanvas, x: int, y: int, w: int, h: int, s: str, *, font: str, size: int,
                  bold: bool, color: str, align: str, valign: str, fit: str, wrap: bool) -> bool:
    import u8g2_font as u8
    if not s or not u8.available():
        return not s
    name = u8.auto_font(size, bold, s) if font == "fw" else font
    cands = _fw_candidates(name) if fit == "shrink" else [name]
    lines: list[str] = []
    f = None
    for nm in cands:
        f = u8.get(nm)
        if f is None:
            continue
        asc, desc = u8.metrics(f, s)
        lh = asc + desc + 2
        if wrap:
            lines, cur = [], ""
            for tok in _TOKEN_RE.findall(s):
                cand = cur + tok
                if cur and u8.text_width(f, cand.rstrip()) > w:
                    lines.append(cur.rstrip())
                    cur = tok.lstrip()
                else:
                    cur = cand
            if cur.strip():
                lines.append(cur.rstrip())
        else:
            lines = s.split("\n")
        if max(u8.text_width(f, ln) for ln in lines) <= w and asc + (len(lines) - 1) * lh <= h + desc:
            break
    if f is None:
        return False
    asc, desc = u8.metrics(f, s)
    lh = asc + desc + 2
    block = asc + (len(lines) - 1) * lh
    if valign == "middle":
        base0 = y + (h - block) // 2 + asc
    elif valign == "bottom":
        base0 = y + h - desc - (len(lines) - 1) * lh
    else:
        base0 = y + asc
    mask = Image.new("L", (max(1, w), max(1, h)), 0)
    for i, ln in enumerate(lines):
        ln = u8.truncate(f, ln, w)
        tw = u8.text_width(f, ln)
        lx = 0 if align == "left" else ((w - tw) // 2 if align == "center" else w - tw)
        u8.draw(mask, lx, base0 - y + i * lh, ln, f)
    ink = color if color in ("black", "red", "white") else "black"
    cv._apply_mask(x, y, mask, ink)
    return True


def _draw_text(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    s, alert = resolve_template(str(p.get("text", "")), ctx)
    if _bool(p.get("upper")):
        s = s.upper()
    color = _field_ink(p.get("color"), alert)
    font = str(p.get("font") or "system")
    if font != "system":
        ok = _draw_text_fw(
            cv, x, y, w, h, s, font=font, size=_int(p.get("size"), 14, 8, 72), bold=_bool(p.get("bold")),
            color=color, align=p.get("align") if p.get("align") in ("left", "center", "right") else "left",
            valign=p.get("valign") if p.get("valign") in ("top", "middle", "bottom") else "top",
            fit="clip" if p.get("fit") == "clip" else "shrink", wrap=_bool(p.get("wrap")),
        )
        if ok:
            return
    _draw_text_block(
        cv, x, y, w, h, s,
        size=_int(p.get("size"), 14, 8, 72), bold=_bool(p.get("bold")), color=color,
        align=p.get("align") if p.get("align") in ("left", "center", "right") else "left",
        valign=p.get("valign") if p.get("valign") in ("top", "middle", "bottom") else "top",
        fit="clip" if p.get("fit") == "clip" else "shrink", wrap=_bool(p.get("wrap")),
    )


# ---------------------------------------------------------------------------
# rect / line
# ---------------------------------------------------------------------------
def _dash_keep(dash: str, i: int) -> bool:
    if dash == "dashed":
        return (i % 6) < 4
    if dash == "dotted":
        return (i % 2) == 0
    return True


def _draw_rect(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    fill = str(p.get("fill", "none"))
    stroke = str(p.get("stroke", "black"))
    sw = _int(p.get("stroke_w"), 1, 1, 4)
    radius = max(0, min(_int(p.get("radius"), 0, 0, 12), w // 2, h // 2))
    dash = str(p.get("dash", "solid"))

    def shape(outline_w: int | None) -> Image.Image:
        m = Image.new("1", (w, h), 0)
        d = ImageDraw.Draw(m)
        box = [0, 0, w - 1, h - 1]
        if outline_w is None:
            if radius:
                d.rounded_rectangle(box, radius, fill=1)
            else:
                d.rectangle(box, fill=1)
        elif radius:
            d.rounded_rectangle(box, radius, outline=1, width=outline_w)
        else:
            d.rectangle(box, outline=1, width=outline_w)
        return m

    if fill != "none":
        region = shape(None)
        if fill in ("black", "red", "white"):
            _paste(cv, x, y, region, fill)
        elif fill in ("dither", "dither_red"):
            _paste(cv, x, y, region, "white")
            _paste(cv, x, y, _pattern_mask(x, y, w, h, region), "red" if fill == "dither_red" else "black")
    if stroke in INKS:
        ring = shape(sw)
        if dash != "solid":
            keep = Image.new("1", (w, h), 0)
            keep.putdata([1 if _dash_keep(dash, i + j) else 0 for j in range(h) for i in range(w)])
            ring = ImageChops.logical_and(ring, keep)
        _paste(cv, x, y, ring, stroke)


def _draw_line(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    color = _ink(p.get("color"))
    width = _int(p.get("width"), 1, 1, 4)
    dash = str(p.get("dash", "solid"))
    m = Image.new("1", (w, h), 0)
    px = m.load()
    # dither：固件 dither::hLine / vLine 的 50% 网点；按画布绝对坐标，(x+y) 为偶数处有墨（4x4 Bayer 级别 3）
    dither = dash == "dither"
    if w >= h:
        y0 = max(0, (h - width) // 2)
        for i in range(w):
            for j in range(y0, min(h, y0 + width)):
                if ((x + i + y + j) % 2 == 0) if dither else _dash_keep(dash, i):
                    px[i, j] = 1
    else:
        x0 = max(0, (w - width) // 2)
        for j in range(h):
            for i in range(x0, min(w, x0 + width)):
                if ((x + i + y + j) % 2 == 0) if dither else _dash_keep(dash, j):
                    px[i, j] = 1
    _paste(cv, x, y, m, color)


# ---------------------------------------------------------------------------
# bar
# ---------------------------------------------------------------------------
def _value_pct(p: dict, ctx: dict) -> tuple[float, bool]:
    fid = str(p.get("field") or "").strip()
    if fid:
        rf = _resolve(ctx, fid)
        pct = float(rf.pct) if rf.pct is not None else 0.0
        alert = bool(rf.is_alert)
    else:
        try:
            pct = float(p.get("value") if p.get("value") is not None else 0)
        except (TypeError, ValueError):
            pct = 0.0
        alert = False
    pct = max(0.0, min(100.0, pct))
    if _bool(p.get("invert")):
        pct = 100.0 - pct
    return pct, alert


def _draw_bar(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    pct, alert = _value_pct(p, ctx)
    color = _field_ink(p.get("color"), alert)
    track = str(p.get("track", "outline"))
    style = str(p.get("style", "solid"))
    vertical = p.get("direction") == "v"
    L, T = (h, w) if vertical else (w, h)

    def rect(l0: int, l1: int, t0: int, t1: int, col: str, mode: str = "solid") -> None:
        if l1 < l0 or t1 < t0:
            return
        if vertical:
            bx0, bx1, by0, by1 = x + t0, x + t1, y + L - 1 - l1, y + L - 1 - l0
        else:
            bx0, bx1, by0, by1 = x + l0, x + l1, y + t0, y + t1
        if mode == "solid":
            _fill(cv, bx0, by0, bx1, by1, col)
        elif mode == "dots":
            _dots(cv, bx0, by0, bx1, by1, col)
        elif mode == "outline":
            cv.rect((bx0, by0, bx1, by1), col, width=1)

    if track == "line":
        line_t = 0 if vertical else T - 1          # 横条：基线在底部；竖条：在左侧
        rect(0, L - 1, line_t, line_t, "black")
        in_t0, in_t1, in_l0, in_l1 = 0, T - 1, 0, L - 1
    elif track == "outline" and style == "solid":
        rect(0, L - 1, 0, T - 1, "black", "outline")
        pad = 2 if (T >= 5 and L >= 5) else 0
        in_t0, in_t1, in_l0, in_l1 = pad, T - 1 - pad, pad, L - 1 - pad
    else:
        in_t0, in_t1, in_l0, in_l1 = 0, T - 1, 0, L - 1
        if track == "dither" and style == "solid":
            rect(0, L - 1, 0, T - 1, "black", "dots")

    inner_len = in_l1 - in_l0 + 1
    if inner_len <= 0:
        return
    if style == "segments":
        nseg = _int(p.get("segments"), 10, 2, 100)
        gap = 1 if inner_len >= nseg * 3 else 0
        lit = int(round(nseg * pct / 100.0))
        for i in range(nseg):
            s0 = in_l0 + (i * inner_len) // nseg
            s1 = in_l0 + ((i + 1) * inner_len) // nseg - 1 - gap
            if s1 < s0:
                s1 = s0
            if i < lit:
                rect(s0, s1, in_t0, in_t1, color)
            elif track == "outline":
                rect(s0, s1, in_t0, in_t1, "black", "outline" if (in_t1 - in_t0) >= 2 and (s1 - s0) >= 2 else "dots")
            elif track == "dither":
                rect(s0, s1, in_t0, in_t1, "black", "dots")
        if track == "line":
            pass
        return
    n = int(round(inner_len * pct / 100.0))
    if pct > 0 and n == 0:
        n = 1
    if n > 0:
        rect(in_l0, in_l0 + n - 1, in_t0, in_t1, color)


# ---------------------------------------------------------------------------
# ring
# ---------------------------------------------------------------------------
def _ring_masks(D: int, thick: int, start: float, sweep: float, pct: float) -> tuple[Image.Image, Image.Image, Image.Image]:
    """返回 (整条轨道 mask, 进度 mask, 轨道边界 mask)，整像素、无毛边。"""
    track = Image.new("1", (D, D), 0)
    fg = Image.new("1", (D, D), 0)
    tp, fp = track.load(), fg.load()
    c = (D - 1) / 2.0
    r_out = D / 2.0
    r_in = max(0.0, r_out - thick)
    fg_sweep = sweep * pct / 100.0
    for j in range(D):
        dy = j - c
        for i in range(D):
            dx = i - c
            d = math.hypot(dx, dy)
            if d >= r_out or d < r_in:
                continue
            if sweep >= 359.99:
                rel = 0.0
            else:
                rel = (math.degrees(math.atan2(dy, dx)) - start) % 360.0
                if rel > sweep:
                    continue
            tp[i, j] = 1
            if sweep >= 359.99:
                rel = (math.degrees(math.atan2(dy, dx)) - start) % 360.0
            if pct >= 99.99 or (pct > 0 and rel <= fg_sweep):
                fp[i, j] = 1
    edge = Image.new("1", (D, D), 0)
    ep = edge.load()
    for j in range(D):
        for i in range(D):
            if not tp[i, j]:
                continue
            for ni, nj in ((i - 1, j), (i + 1, j), (i, j - 1), (i, j + 1)):
                if ni < 0 or nj < 0 or ni >= D or nj >= D or not tp[ni, nj]:
                    ep[i, j] = 1
                    break
    return track, fg, edge


def _draw_ring(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    pct, alert = _value_pct(p, ctx)
    color = _field_ink(p.get("color"), alert)
    D = min(w, h)
    if D < 4:
        return
    ox, oy = x + (w - D) // 2, y + (h - D) // 2
    thick = _int(p.get("thickness"), 6, 1, 20)
    thick = min(thick, D // 2)
    sweep = 270.0 if _int(p.get("sweep"), 360) < 360 else 360.0
    start = 135.0 if sweep < 360 else -90.0
    track_m, fg_m, edge_m = _ring_masks(D, thick, start, sweep, pct)
    track = str(p.get("track", "dither"))
    if track == "dither":
        _paste(cv, ox, oy, _pattern_mask(ox, oy, D, D, track_m), "black")
    elif track == "outline":
        _paste(cv, ox, oy, edge_m, "black")
    elif track == "solid_black":
        _paste(cv, ox, oy, track_m, "black")
    if pct > 0:
        _paste(cv, ox, oy, fg_m, color)
    center = str(p.get("center") or "")
    if center:
        s, c_alert = resolve_template(center, ctx)
        inner = max(4, D - 2 * thick - 2)
        if sweep < 360:
            inner = max(4, int((D - 2 * thick) * 0.9))
        csize = _int(p.get("center_size"), 16, 8, 72)
        bold = _bool(p.get("center_bold"), True)
        cjk = has_cjk(s)
        for sz in _fit_sizes(csize):
            font = get_font(sz, bold, cjk)
            csize = sz
            if text_width(font, s) <= inner:
                break
        font = get_font(csize, bold, cjk)
        _, t, _, th = text_bbox_size(font, s)
        cy = oy + D // 2 + (D // 8 if sweep < 360 else 0)
        cv.text((ox + D // 2, cy - th // 2 - t), s, font, "red" if c_alert else "black", align="center")


# ---------------------------------------------------------------------------
# chart
# ---------------------------------------------------------------------------
def _heat_levels(heat: dict) -> tuple[date | None, list[int | None]]:
    try:
        start = date.fromisoformat(str(heat.get("start") or ""))
    except ValueError:
        start = None
    out: list[int | None] = []
    for ch in str(heat.get("d") or ""):
        if ch == "-":
            out.append(None)
        else:
            k = dashboard_v2.HEAT_DIGITS.find(ch)
            out.append(k if k >= 0 else 0)
    return start, out


def _heat_trim(vals: list[int | None], off: int) -> int:
    """返回要丢弃的最左侧列数：整列空白，或只有零星几格、紧跟一整列空白的「孤岛」列。"""
    cols_total = (off + len(vals) + 6) // 7

    def col_cells(c: int) -> list[int | None]:
        return [vals[k] for k in range(c * 7 - off, c * 7 - off + 7) if 0 <= k < len(vals)]

    def nz(c: int) -> int:
        return sum(1 for v in col_cells(c) if v)

    c = 0
    while c < cols_total - 1:
        if nz(c) == 0 or (nz(c) <= 3 and nz(c + 1) == 0):
            c += 1
        else:
            break
    return c


def _draw_heat(cv: DualPlaneCanvas, x: int, y: int, w: int, h: int, p: dict, ctx: dict) -> None:
    heat = ctx.get("heat") if isinstance(ctx.get("heat"), dict) else {}
    start, vals = _heat_levels(heat)
    if not vals:
        return
    off = (start.weekday() + 1) % 7 if start else 0     # 第一列从周日算起
    cols_total = (off + len(vals) + 6) // 7
    lead = _heat_trim(vals, off)                         # 左侧零星孤岛不画，网格从有内容的那一周开始
    cols_shown = max(1, cols_total - lead)
    s = min(h // 7, w // cols_shown)
    if s < 3:
        s = max(3, min(h // 7, 12))
    s = max(2, s)
    cols_fit = max(1, w // s)
    skip = lead + max(0, cols_shown - cols_fit)
    maxv = max((v for v in vals if v), default=0)
    base_col = _ink(p.get("color"))
    alert_col = _ink(p.get("alert_color"), "red") if p.get("alert_color") != "none" else base_col
    gx = x
    cell = s - 1 if s >= 4 else s
    for idx, v in enumerate(vals):
        slot = off + idx
        col, row = slot // 7 - skip, slot % 7
        if col < 0 or v is None:
            continue
        cx0, cy0 = gx + col * s, y + row * s
        cx1, cy1 = cx0 + cell - 1, cy0 + cell - 1
        if v <= 0:
            cv.point((cx0 + cell // 2, cy0 + cell // 2), base_col)
        elif v == maxv and maxv >= 3:
            _fill(cv, cx0, cy0, cx1, cy1, alert_col)
        elif v >= 5:
            _fill(cv, cx0, cy0, cx1, cy1, base_col)
        else:
            _checker(cv, cx0, cy0, cx1, cy1, base_col)


def _series_values(rf: Any) -> list[dict]:
    out = []
    for pt in (rf.series or []):
        if not isinstance(pt, dict):
            continue
        try:
            v = float(pt.get("value") or 0.0)
        except (TypeError, ValueError):
            v = 0.0
        out.append({"v": max(0.0, v), "label": str(pt.get("label") or ""), "alert": bool(pt.get("alert"))})
    return out


def _draw_chart(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    kind = str(p.get("kind", "line"))
    fid = str(p.get("field") or "")
    if kind == "heat" or fid == "tm.heat":
        _draw_heat(cv, x, y, w, h, p, ctx)
        return
    color = _ink(p.get("color"))
    acol_raw = p.get("alert_color", "red")
    acol = None if acol_raw == "none" else _ink(acol_raw, "red")
    labels = str(p.get("labels", "ends"))
    lsize = _int(p.get("label_size"), 10, 8, 24)
    pts = _series_values(_resolve(ctx, fid)) if fid else []
    pts2 = _series_values(_resolve(ctx, str(p.get("field2") or ""))) if (kind == "overlay" and p.get("field2")) else []

    lfont = get_font(lsize, False, False)
    lab_t, lab_h = _ref_metrics(lfont, False)
    fw_lab = str(p.get("font") or "system") != "system"
    if fw_lab:
        import u8g2_font as _u8
        _lf = _u8.get("helvR08" if lsize < 12 else "helvR10")
        if _lf is not None:
            _a, _d = _u8.metrics(_lf)
            lab_h = _a + _d
        else:
            fw_lab = False
    show_labels = labels in ("ends", "all") and len(pts) >= 1
    zone = lab_h + 3 if show_labels else 0
    y1 = y + h - 1 - zone                     # 基线所在行
    base_on = _bool(p.get("baseline"), True)
    if base_on:
        _fill(cv, x, y1, x + w - 1, y1, "black")
    base_y = y1 - 1 if base_on else y1        # 数据的 0 值所在行
    top_y = y + (2 if _bool(p.get("max_marker"), True) and kind in ("line", "area", "dots", "overlay") else 0)
    sh = base_y - top_y                       # 值域像素高度
    if not pts or sh < 2:
        if not pts:
            cv.text((x + w // 2, y + h // 2 - 5), "--", get_font(12), "black", align="center")
        return
    n = len(pts)
    maxv = max(pt["v"] for pt in pts) or 1.0
    max_idx = max(range(n), key=lambda i: pts[i]["v"])
    do_max = _bool(p.get("max_marker"), True) and acol is not None and pts[max_idx]["v"] > 0
    do_last = _bool(p.get("last_marker"), False) and acol is not None

    minv = min(pt["v"] for pt in pts)
    lo = 0.0
    if kind in ("line", "area", "dots", "overlay") and maxv > minv and minv >= 0.4 * maxv:
        lo = max(0.0, minv - 0.25 * (maxv - minv))     # 温度之类变化小的曲线：不从 0 起算，否则一条平线

    def vy(v: float) -> int:
        return base_y - int(round((v - lo) / ((maxv - lo) or 1.0) * sh))

    centers: list[int] = []
    if kind == "bars":
        bx = [x + (i * w) // n for i in range(n + 1)]
        gap = 1 if (bx[1] - bx[0]) >= 3 else 0
        for i, pt in enumerate(pts):
            x0, x1 = bx[i], bx[i + 1] - 1 - gap
            if x1 < x0:
                x1 = x0
            centers.append((x0 + x1) // 2)
            if pt["v"] <= 0:
                cv.point((x0 + (x1 - x0) // 2, base_y), color)
                continue
            ytop = min(base_y, vy(pt["v"]))
            hot = acol is not None and (pt["alert"] or (do_max and i == max_idx) or (do_last and i == n - 1))
            _fill(cv, x0, ytop, x1, base_y, acol if hot else color)
    else:
        xs = [x + (round(i * (w - 1) / (n - 1)) if n > 1 else (w - 1) // 2) for i in range(n)]
        ys = [vy(pt["v"]) for pt in pts]
        centers = xs
        if kind == "overlay" and pts2:
            # 叠加图：温度折线下面垫细降雨柱（同固件 NEXT 12H 的红色 5px 柱）
            band = max(6, min(26, sh * 45 // 100))
            col = acol or color
            half = 2 if w >= 100 else 1
            for i, pt in enumerate(pts2[:n]):
                v = max(0.0, min(100.0, pt["v"]))
                if v <= 0:
                    continue
                bh = max(2, int(round(v * band / 100.0)))
                xx = xs[i]
                _fill(cv, max(x, xx - half), max(top_y, base_y - bh + 1),
                      min(x + w - 1, xx + half), base_y, col)
        if kind == "area" and n >= 2:
            for i in range(n - 1):
                xa, xb, ya, yb = xs[i], xs[i + 1], ys[i], ys[i + 1]
                for xx in range(xa, xb + 1):
                    t = 0.0 if xb == xa else (xx - xa) / (xb - xa)
                    yy = int(round(ya + (yb - ya) * t))
                    if yy + 1 <= base_y:
                        _dots(cv, xx, yy + 1, xx, base_y, color)
        if kind in ("line", "area", "overlay"):
            if n >= 2:
                cv.line(list(zip(xs, ys)), color, width=2 if (kind in ("line", "overlay") and sh >= 24) else 1)
            else:
                cv.point((xs[0], ys[0]), color)
        elif kind == "dots":
            r = 1 if w / max(1, n) < 8 else 2
            for xx, yy in zip(xs, ys):
                _fill(cv, xx - r + 1, yy - r + 1, xx + r - 1 + (1 if r == 1 else 0), yy + r - 1 + (1 if r == 1 else 0), color)
        for i, (xx, yy) in enumerate(zip(xs, ys)):
            hot = acol is not None and (pts[i]["alert"] or (do_max and i == max_idx))
            if hot and kind != "bars":
                _fill(cv, xx - 1, yy - 1, xx + 1, yy + 1, acol)

    if show_labels and fw_lab:
        fnm = "helvR08" if lsize < 12 else "helvR10"
        ly = y + h - lab_h
        if labels == "ends" or n <= 2:
            _draw_text_fw(cv, x, ly, w // 2, lab_h, pts[0]["label"], font=fnm, size=lsize, bold=False,
                          color="black", align="left", valign="top", fit="clip", wrap=False)
            if n > 1:
                _draw_text_fw(cv, x + w // 2, ly, w - w // 2, lab_h, pts[-1]["label"], font=fnm, size=lsize,
                              bold=False, color="black", align="right", valign="top", fit="clip", wrap=False)
        else:
            import u8g2_font as _u8
            _lf = _u8.get(fnm)
            last_r = x - 4
            for i, pt in enumerate(pts):
                tw = _u8.text_width(_lf, pt["label"])
                cx = min(max(centers[i], x + tw // 2), x + w - (tw + 1) // 2)
                if cx - tw // 2 > last_r + 3:
                    _draw_text_fw(cv, cx - tw // 2, ly, tw + 1, lab_h, pt["label"], font=fnm, size=lsize,
                                  bold=False, color="black", align="left", valign="top", fit="clip", wrap=False)
                    last_r = cx + (tw + 1) // 2
    elif show_labels:
        ly = y + h - lab_h - lab_t
        if labels == "ends":
            cv.text((x, ly), pts[0]["label"], lfont, "black", align="left")
            if n > 1:
                cv.text((x + w, ly), pts[-1]["label"], lfont, "black", align="right")
        else:
            last_r = x - 4
            for i, pt in enumerate(pts):
                tw = text_width(lfont, pt["label"])
                cx = min(max(centers[i], x + tw // 2), x + w - (tw + 1) // 2)
                if cx - tw // 2 > last_r + 3:
                    cv.text((cx, ly), pt["label"], lfont, "black", align="center")
                    last_r = cx + (tw + 1) // 2


# ---------------------------------------------------------------------------
# icon
# ---------------------------------------------------------------------------
_K = 8  # 超采样倍数


def _weather_kind(code: int) -> str:
    if code in (0, 1):
        return "sun"
    if code == 2:
        return "partly"
    if code in (45, 48):
        return "fog"
    if code == 3:
        return "cloud"
    if code in (71, 73, 75, 77, 85, 86):
        return "snow"
    if code >= 95:
        return "storm"
    return "rain"


class _Ico:
    """24 单位栅格上的图标画板：base 层与 accent 层，超采样后阈值化。"""

    def __init__(self, n: int):
        self.n = n
        S = n * _K
        self.u = S / 24.0
        spx = 1 if n < 28 else (2 if n < 44 else 3)
        self.sw = spx * _K
        self.B = Image.new("L", (S, S), 0)
        self.A = Image.new("L", (S, S), 0)
        self.db = ImageDraw.Draw(self.B)
        self.da = ImageDraw.Draw(self.A)

    def P(self, pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
        return [(a * self.u, b * self.u) for a, b in pts]

    def circle(self, d: Any, cx: float, cy: float, r: float, val: int = 255) -> None:
        u = self.u
        if r > 0:
            d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u - 1, (cy + r) * u - 1], fill=val)

    def ring(self, d: Any, cx: float, cy: float, r: float) -> None:
        u = self.u
        d.ellipse([(cx - r) * u, (cy - r) * u, (cx + r) * u - 1, (cy + r) * u - 1], outline=255, width=self.sw)

    def line(self, d: Any, pts: list[tuple[float, float]], width: int | None = None) -> None:
        w = width or self.sw
        d.line(self.P(pts), fill=255, width=w, joint="curve")
        for px, py in self.P(pts)[::len(pts) - 1 if len(pts) > 1 else 1]:
            d.ellipse([px - w / 2, py - w / 2, px + w / 2, py + w / 2], fill=255)

    def poly(self, d: Any, pts: list[tuple[float, float]], val: int = 255) -> None:
        d.polygon(self.P(pts), fill=val)

    def rect(self, d: Any, x0: float, y0: float, x1: float, y1: float, val: int = 255) -> None:
        u = self.u
        d.rectangle([x0 * u, y0 * u, x1 * u - 1, y1 * u - 1], fill=val)

    def cloud(self, d: Any, ox: float = 0.0, oy: float = 0.0, sc: float = 1.0, *, outline: bool = True,
              solid_val: int = 255) -> None:
        inset = self.sw / self.u
        cx0, cy0 = 12.5, 12.0

        def T(px: float, py: float) -> tuple[float, float]:
            return (cx0 + (px - cx0) * sc + ox, cy0 + (py - cy0) * sc + oy)

        def shape(ins: float, val: int) -> None:
            for (cx, cy, r) in ((7.5, 14.5, 4.5), (12.5, 10.5, 5.5), (17.5, 14.5, 4.5)):
                tx, ty = T(cx, cy)
                self.circle(d, tx, ty, r * sc - ins, val)
            x0, y0 = T(7.5, 13.0)
            x1, y1 = T(17.5, 19.0)
            self.rect(d, x0, y0, x1, y1 - ins, val)

        shape(0.0, solid_val)
        if outline:
            shape(inset, 0)

    def masks(self) -> tuple[Image.Image, Image.Image]:
        n = self.n

        def down(img: Image.Image) -> Image.Image:
            return img.resize((n, n), Image.BOX).point(lambda v: 255 if v >= 112 else 0, mode="1")

        a = down(self.A)
        b = down(self.B)
        b = ImageChops.logical_and(b, ImageChops.invert(a.convert("1")))
        return b, a


def _build_icon(name: str, n: int, ctx: dict, p: dict) -> tuple[Image.Image, Image.Image]:
    ic = _Ico(n)
    db, da = ic.db, ic.da
    sw_u = ic.sw / ic.u
    if name == "weather":
        wx = ctx.get("weather") if isinstance(ctx.get("weather"), dict) else {}
        try:
            code = int(wx.get("code", 0) or 0)
        except (TypeError, ValueError):
            code = 0
        name = _weather_kind(code)
    if name == "sun":
        ic.circle(da, 12, 12, 4.6)
        for k in range(8):
            a = math.radians(k * 45)
            ic.line(da, [(12 + 8 * math.cos(a), 12 + 8 * math.sin(a)), (12 + 11 * math.cos(a), 12 + 11 * math.sin(a))])
    elif name == "partly":
        ic.circle(da, 16.5, 8, 3.8)
        for k in range(8 if n >= 24 else 0):
            a = math.radians(k * 45)
            if math.sin(a) > 0.5 and math.cos(a) < -0.5 or (math.cos(a) < -0.9):
                continue
            ic.line(da, [(16.5 + 6.2 * math.cos(a), 8 + 6.2 * math.sin(a)), (16.5 + 8.6 * math.cos(a), 8 + 8.6 * math.sin(a))])
        ic.cloud(da, -1.5, 3.0, 0.85, outline=False, solid_val=0)  # 云后面留白
        ic.cloud(db, -1.5, 3.0, 0.85)
    elif name == "cloud":
        ic.cloud(db, -0.2, 0.0, 1.0)
    elif name == "fog":
        ic.cloud(db, 0, -3.5, 0.85)
        ic.line(db, [(4.5, 19), (19.5, 19)])
        ic.line(db, [(7.5, 22.2), (16.5, 22.2)])
    elif name == "rain":
        ic.cloud(db, 0, -3.5, 0.9)
        for x0 in (8.0, 12.5, 17.0):
            ic.line(db, [(x0 + 0.8, 17.6), (x0 - 0.8, 21.6)])
    elif name == "snow":
        ic.cloud(db, 0, -3.5, 0.9)
        for (cx, cy) in ((8.5, 18.5), (13, 20.8), (17.5, 18.5)):
            ic.circle(db, cx, cy, max(1.0, sw_u * 0.75))
    elif name == "storm":
        ic.cloud(db, 0, -3.5, 0.9)
        pts = [(13.8, 13.2), (8.6, 20.2), (12.2, 20.2), (10.4, 24.0), (16.4, 16.6), (12.8, 16.6)]
        ic.poly(da, pts)
    elif name == "battery":
        fid = str(p.get("field") or "hw.mouse_pct")
        pct, alert = 0.0, False
        try:
            rf = _resolve(ctx, fid)
            pct = float(rf.pct) if rf.pct is not None else 0.0
            alert = bool(rf.is_alert)
        except Exception:  # noqa: BLE001
            pass
        pct = max(0.0, min(100.0, pct))
        u = ic.u
        db.rectangle([1.5 * u, 6.5 * u, 20.5 * u - 1, 17.5 * u - 1], outline=255, width=ic.sw)
        ic.rect(db, 20.5, 10, 22.5, 14)
        inner_l, inner_r = 1.5 + sw_u + 1.0, 20.5 - sw_u - 1.0
        fw = (inner_r - inner_l) * pct / 100.0
        if pct > 0:
            fw = max(fw, 1.0)
            ic.rect(da if (alert or pct <= 20) else db, inner_l, 6.5 + sw_u + 1.0, inner_l + fw, 17.5 - sw_u - 1.0)
    elif name == "bolt":
        ic.poly(da, [(14.5, 2), (6, 13.5), (11.2, 13.5), (9.2, 22), (18, 10), (12.8, 10)])
    elif name == "check":
        ic.ring(db, 12, 12, 10.2)
        ic.line(db, [(7, 12.3), (10.6, 15.8), (17, 8.6)], ic.sw)
    elif name == "box":
        u = ic.u
        db.rectangle([3.5 * u, 7.5 * u, 20.5 * u - 1, 20.5 * u - 1], outline=255, width=ic.sw)
        ic.line(db, [(3.5, 12), (20.5, 12)])
        ic.rect(da, 9.5, 14.5, 14.5, 16.5)
        ic.poly(db, [(3.5, 7.5), (6, 3.5), (18, 3.5), (20.5, 7.5)], 255)
        ic.poly(db, [(5.6, 7.5), (7.2, 5.2), (16.8, 5.2), (18.4, 7.5)], 0)
    elif name == "star":
        pts = []
        for k in range(10):
            r = 10.5 if k % 2 == 0 else 4.4
            a = math.radians(-90 + k * 36)
            pts.append((12 + r * math.cos(a), 12.8 + r * math.sin(a)))
        ic.poly(da, pts)
    elif name == "dot":
        ic.circle(da, 12, 12, 6.5)
    elif name == "drop":
        # 小雨滴：圆底 + 上尖，固件天气页 drop() 同形
        ic.poly(da, [(12, 1.5), (7.4, 12.0), (16.6, 12.0)])
        ic.circle(da, 12, 14.0, 5.0)
    elif name == "tri_down":
        ic.poly(da, [(2.5, 4.0), (21.5, 4.0), (12, 20.5)])
    elif name == "arrow_up":
        ic.poly(db, [(12, 2.5), (20.5, 12), (14.6, 12), (14.6, 21.5), (9.4, 21.5), (9.4, 12), (3.5, 12)])
    elif name == "arrow_down":
        ic.poly(db, [(12, 21.5), (20.5, 12), (14.6, 12), (14.6, 2.5), (9.4, 2.5), (9.4, 12), (3.5, 12)])
    elif name == "clock":
        ic.ring(db, 12, 12, 10.2)
        ic.line(db, [(12, 12), (12, 6)])
        ic.line(db, [(12, 12), (16.2, 14.4)])
        ic.circle(da, 12, 12, max(1.3, sw_u))
    elif name == "calendar":
        u = ic.u
        db.rectangle([3.5 * u, 5 * u, 20.5 * u - 1, 21 * u - 1], outline=255, width=ic.sw)
        ic.rect(db, 3.5, 5, 20.5, 9.5)
        ic.line(db, [(8, 2.5), (8, 6.5)])
        ic.line(db, [(16, 2.5), (16, 6.5)])
        ic.rect(da, 13.5, 13.5, 17.5, 17.5)
    elif name == "flame":
        outer = [(12, 1.5), (15.2, 6.2), (18.8, 11.4), (19.2, 16), (16.6, 20.6), (12, 22.5), (7.4, 20.6),
                 (4.8, 16), (5.4, 11.8), (8.2, 8.6), (9.6, 11.2), (10.4, 5.6)]
        ic.poly(da, outer)
        ic.poly(da, [(12, 11), (14.6, 15.2), (14.4, 19.4), (12, 21), (9.6, 19.4), (9.4, 15.6)], 0)
    else:
        ic.rect(db, 4, 4, 20, 20)
    return ic.masks()


def _draw_icon(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    n = min(w, h)
    if n < 6:
        return
    base, acc = _build_icon(str(p.get("name", "weather")), n, ctx, p)
    color = _ink(p.get("color"))
    accent = p.get("accent")
    accent = color if accent == "none" else _ink(accent, "red")
    ox, oy = x + (w - n) // 2, y + (h - n) // 2
    _paste(cv, ox, oy, base, color)
    _paste(cv, ox, oy, acc, accent)


# ---------------------------------------------------------------------------
# image
# ---------------------------------------------------------------------------
def _draw_image(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    path = str(p.get("path") or "").strip()
    if path:
        try:
            import image_dither
            params = {k: p[k] for k in image_dither.DitherParams().to_dict() if k in p}
            _, bm, rm = image_dither.dither_image(path, width=w, height=h, params=params)
            _fill(cv, x, y, x + w - 1, y + h - 1, "white")
            cv.paste_masks(x, y, bm, rm)
            return
        except Exception as exc:  # noqa: BLE001
            log.debug("studio image %r unavailable: %s", path, exc)
    # 占位：细框 + 对角线
    cv.rect((x, y, x + w - 1, y + h - 1), "black", width=1)
    m = Image.new("1", (w, h), 0)
    d = ImageDraw.Draw(m)
    d.line([(0, 0), (w - 1, h - 1)], fill=1)
    d.line([(0, h - 1), (w - 1, 0)], fill=1)
    _paste(cv, x, y, ImageChops.logical_and(m, _pattern_mask_inv(w, h)), "black")


def _pattern_mask_inv(w: int, h: int) -> Image.Image:
    """对角线虚化用的 2 开 1 关掩码，让占位更轻。"""
    m = Image.new("1", (w, h), 0)
    m.putdata([0 if (i + j) % 3 == 2 else 1 for j in range(h) for i in range(w)])
    return m


# ---------------------------------------------------------------------------
# list
# ---------------------------------------------------------------------------
def _fmt_num(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def _list_rows(p: dict, ctx: dict) -> list[dict[str, Any]]:
    src = str(p.get("source", "todo"))
    rows: list[dict[str, Any]] = []
    if src == "todo":
        for it in (ctx.get("todos") or []):
            if isinstance(it, dict):
                rows.append({"label": str(it.get("text", "")), "right": "", "alert": bool(it.get("important")) and not it.get("done"),
                             "done": bool(it.get("done")), "todo": True})
    elif src == "quota":
        quota = ctx.get("quota") if isinstance(ctx.get("quota"), dict) else {}
        for pv in (quota.get("p") or []):
            if not isinstance(pv, dict):
                continue
            lefts = [it.get("left") for it in (pv.get("i") or []) if isinstance(it, dict) and isinstance(it.get("left"), (int, float))]
            if lefts:
                m = min(lefts)
                right, alert = f"{int(round(m))}%", m <= 15
            else:
                right, alert = str(pv.get("bal") or "--"), False
            rows.append({"label": str(pv.get("n") or pv.get("name") or ""), "right": right, "alert": alert, "done": False})
    elif src.startswith("series:"):
        rf = _resolve(ctx, src[7:])
        for pt in (rf.series or []):
            if not isinstance(pt, dict):
                continue
            right = str(pt.get("sub") or "")
            if not right and pt.get("value") is not None:
                try:
                    right = _fmt_num(float(pt["value"]))
                except (TypeError, ValueError):
                    right = str(pt["value"])
            rows.append({"label": str(pt.get("label", "")), "right": right, "alert": bool(pt.get("alert")), "done": False})
    return rows


def _draw_list(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    rows = _list_rows(p, ctx)
    size = _int(p.get("size"), 12, 8, 72)
    row_h = _int(p.get("row_h"), 18, 8, 80)
    max_items = _int(p.get("max_items"), 5, 1, 50)
    color = _ink(p.get("color"))
    acol = _ink(p.get("alert_color"), "red") if p.get("alert_color") != "none" else color
    marker = str(p.get("marker", "auto"))
    if marker == "auto":
        marker = "check" if str(p.get("source", "todo")) == "todo" else "none"
    show_value = _bool(p.get("show_value"), True)
    divider = _bool(p.get("divider"))
    if not rows:
        rows = [{"label": "--", "right": "", "alert": False, "done": False}]
    n = max(1, min(max_items, len(rows), h // row_h if h >= row_h else 1))
    ms = max(5, size - 3) | 1 if marker == "check" else 0
    for i, row in enumerate(rows[:n]):
        ry = y + i * row_h
        ink = acol if row["alert"] else color
        label = row["label"]
        if marker == "check":
            by = ry + (row_h - ms) // 2
            cv.rect((x, by, x + ms - 1, by + ms - 1), ink, width=1)
            if row["done"]:
                cv.line([(x + 2, by + ms // 2), (x + ms // 3 + 1, by + ms - 3), (x + ms - 3, by + 2)], ink, width=1)
            tx = x + ms + 5
        elif marker == "dot":
            d = 3 if size < 16 else 4
            by = ry + (row_h - d) // 2
            _fill(cv, x, by, x + d - 1, by + d - 1, ink)
            tx = x + d + 5
        elif marker == "num":
            ns = f"{i + 1}"
            f_n = get_font(size, True, False)
            nt, nh = _ref_metrics(f_n, False)
            cv.text((x, ry + (row_h - nh) // 2 - nt), ns, f_n, ink)
            tx = x + text_width(f_n, "00") + 3
        else:
            tx = x
        right = row["right"] if show_value else ""
        cjk_r = has_cjk(right)
        f_r = get_font(size, True, cjk_r)
        rw = text_width(f_r, right) if right else 0
        if right:
            rt, rh = _ref_metrics(f_r, cjk_r)
            cv.text((x + w, ry + (row_h - rh) // 2 - rt), right, f_r, ink, align="right")
        cjk = has_cjk(label)
        f_l = get_font(size, False, cjk)
        lt, lh = _ref_metrics(f_l, cjk)
        avail = x + w - tx - (rw + 6 if right else 0)
        s = truncate_text(label, f_l, avail)
        if s:
            ty = ry + (row_h - lh) // 2 - lt
            tw = cv.text((tx, ty), s, f_l, ink)
            if row["done"] and tw:
                sy = ry + row_h // 2
                _fill(cv, tx, sy, tx + tw - 1, sy, ink)
        if divider and i < n - 1:
            cv.dotted_hline(x, ry + row_h - 1, x + w - 1, "black", step=2)


# ---------------------------------------------------------------------------
# component / 调度
# ---------------------------------------------------------------------------
def _draw_classic(cv: DualPlaneCanvas, el: dict, p: dict, x: int, y: int, w: int, h: int, ctx: dict) -> None:
    """固件整屏仪表盘里的一块面板（epaper_render.exe 渲染后裁出）；渲染器不可用时画占位框。"""
    import firmware_render  # 延迟导入
    masks = firmware_render.panel_masks(ctx, str(p.get("panel") or "full"))
    if masks is None:
        _dots(cv, x, y, x + w - 1, y + h - 1, "black")
        cv.rect((x, y, x + w - 1, y + h - 1), "black", width=1)
        font = get_font(12, False, True)
        label = truncate_text("需编译固件预览渲染器", font, max(4, w - 8))
        if label:
            tw = text_width(font, label)
            _, t, _, th = text_bbox_size(font, label)
            cx, cy = x + w // 2, y + h // 2
            _fill(cv, cx - tw // 2 - 2, cy - th // 2 - 2, cx - tw // 2 + tw + 1, cy - th // 2 + th + 1, "white")
            cv.text((cx, cy - th // 2 - t), label, font, "black", align="center")
        return
    black, red = masks
    _fill(cv, x, y, x + black.width - 1, y + black.height - 1, "white")
    cv.paste_masks(x, y, black, red)
    # tokens 面板可去掉内置的 TODAY/TOTAL 角标，把口徑標簽留给底部状态栏
    if str(p.get("panel") or "") == "tokens" and _bool(p.get("hide_badge")):
        _fill(cv, x, y + 54, x + 49, y + 68, "white")


_DRAWERS = {
    "classic": _draw_classic,
    "text": _draw_text, "rect": _draw_rect, "line": _draw_line, "bar": _draw_bar, "ring": _draw_ring,
    "chart": _draw_chart, "icon": _draw_icon, "image": _draw_image, "list": _draw_list,
}


def _draw_error_mark(cv: DualPlaneCanvas, x: int, y: int, w: int, h: int) -> None:
    n = max(3, min(7, w, h))
    cv.line([(x, y), (x + n - 1, y + n - 1)], "red")
    cv.line([(x, y + n - 1), (x + n - 1, y)], "red")


def _draw_component_placeholder(cv: DualPlaneCanvas, x: int, y: int, w: int, h: int, name: str) -> None:
    _dots(cv, x, y, x + w - 1, y + h - 1, "black")
    cv.rect((x, y, x + w - 1, y + h - 1), "black", width=1)
    font = get_font(12, False, has_cjk(name))
    label = truncate_text(name or "component", font, max(4, w - 8))
    if label:
        tw = text_width(font, label)
        _, t, _, th = text_bbox_size(font, label)
        cx, cy = x + w // 2, y + h // 2
        _fill(cv, cx - tw // 2 - 2, cy - th // 2 - 2, cx - tw // 2 + tw + 1, cy - th // 2 + th + 1, "white")
        cv.text((cx, cy - th // 2 - t), label, font, "black", align="center")


def _draw_component(cv: DualPlaneCanvas, el: dict, x: int, y: int, w: int, h: int, ctx: dict, depth: int) -> None:
    props = el.get("props") if isinstance(el.get("props"), dict) else {}
    kind = str(props.get("kind") or "component")
    try:
        import studio_components  # 延迟导入：模块可能还不存在
        children = studio_components.expand_component(el, ctx)
        if not isinstance(children, (list, tuple)):
            raise TypeError("expand_component must return a list")
    except Exception as exc:  # noqa: BLE001
        log.debug("component %r unavailable: %s", kind, exc)
        _draw_component_placeholder(cv, x, y, w, h, kind)
        return
    for ch in children:
        if isinstance(ch, dict) and ch.get("type") != "component":
            _draw_element(cv, ch, ctx, depth + 1)


def _draw_element(cv: DualPlaneCanvas, el: Any, ctx: dict, depth: int = 0) -> None:
    if not isinstance(el, dict) or el.get("hidden") or depth > 1:
        return
    typ = str(el.get("type") or "")
    x, y = _int(el.get("x"), 0), _int(el.get("y"), 0)
    w, h = _int(el.get("w"), 0), _int(el.get("h"), 0)
    if w < 1 or h < 1:
        return
    box = (x, y, x + w, y + h)
    with cv.clip(box):
        try:
            if typ == "component":
                _draw_component(cv, el, x, y, w, h, ctx, depth)
            elif typ in _DRAWERS:
                _DRAWERS[typ](cv, el, _props(el), x, y, w, h, ctx)
        except Exception as exc:  # noqa: BLE001
            log.debug("studio element %r (%s) failed: %s", el.get("id"), typ, exc, exc_info=True)
            _draw_error_mark(cv, x, y, w, h)


class RenderCache:
    """逐元素贴片缓存：键 = (元素渲染签名, 数据上下文代数, 画布尺寸)，值 = 该元素单独画出的 (黑, 红, 覆盖) 位图。

    每个元素在透明图层（track_alpha）上单独绘制，贴回画布时「覆盖」位置的黑 / 红平面整体替换，
    结果和直接按顺序绘制逐像素一致。元素属性、数据上下文、画布尺寸任何一个变化都会换键，旧贴片自然失效。
    """

    def __init__(self, max_tiles: int = 600) -> None:
        self._tiles: OrderedDict[Any, Any] = OrderedDict()
        self.max_tiles = max(8, int(max_tiles))
        self.hits = 0
        self.misses = 0

    def clear(self) -> None:
        self._tiles.clear()

    def __len__(self) -> int:
        return len(self._tiles)

    def get(self, key: Any) -> Any:
        if key in self._tiles:
            self._tiles.move_to_end(key)
            self.hits += 1
            return self._tiles[key]
        self.misses += 1
        return _MISS

    def put(self, key: Any, tile: Any) -> None:
        self._tiles[key] = tile
        self._tiles.move_to_end(key)
        while len(self._tiles) > self.max_tiles:
            self._tiles.popitem(last=False)


_MISS = object()


def element_signature(el: dict) -> str:
    """影响渲染结果的元素字段（id / 名称 / 分组 / 锁定不影响像素，不计入）。image 额外带上文件修改时间。"""
    props = el.get("props") if isinstance(el.get("props"), dict) else {}
    sig = [el.get("type"), el.get("x"), el.get("y"), el.get("w"), el.get("h"), props]
    if el.get("type") == "image" and props.get("path"):
        try:
            sig.append(os.stat(str(props["path"])).st_mtime_ns)
        except OSError:
            sig.append(None)
    return json.dumps(sig, sort_keys=True, default=str, ensure_ascii=False)


def _element_tile(el: dict, ctx: dict, width: int, height: int):
    """在透明图层上单独绘制元素，返回 (x0, y0, black, red, alpha) 裁到元素框；什么都没画返回 None。"""
    layer = DualPlaneCanvas(width, height, track_alpha=True)
    _draw_element(layer, el, ctx)
    bbox = layer.alpha.getbbox()
    if bbox is None:
        return None
    return (bbox[0], bbox[1], layer.black.crop(bbox), layer.red.crop(bbox), layer.alpha.crop(bbox))


def render_layout(elements: list[dict], ctx: dict, *, width: int = 400, height: int = 300,
                  cache: RenderCache | None = None, ctx_key: Any = None) -> DualPlaneCanvas:
    """cache 非空时按元素缓存贴片；ctx_key 是数据上下文的代数（上下文换了就必须换），不给则不使用缓存。"""
    cv = DualPlaneCanvas(width, height)
    ctx = ctx if isinstance(ctx, dict) else {}
    if cache is None or ctx_key is None:
        for el in elements or []:
            _draw_element(cv, el, ctx)
        return cv
    size = (int(cv.width), int(cv.height))
    for el in elements or []:
        if not isinstance(el, dict) or el.get("hidden"):
            continue
        key = (element_signature(el), ctx_key, size)
        tile = cache.get(key)
        if tile is _MISS:
            tile = _element_tile(el, ctx, *size)
            cache.put(key, tile)
        if tile is None:
            continue
        x0, y0, black, red, alpha = tile
        cv.black.paste(black, (x0, y0), alpha)
        cv.red.paste(red, (x0, y0), alpha)
    return cv


def render_elements_preview(elements: list[dict], ctx: dict, w: int, h: int, *, scale: int = 1) -> Image.Image:
    cv = render_layout(elements, ctx, width=w, height=h)
    img = cv.to_preview_image()
    s = max(1, int(scale))
    if s > 1:
        img = img.resize((img.width * s, img.height * s), Image.NEAREST)
    return img
