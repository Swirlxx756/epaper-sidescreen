"""画布工坊 V4 成品组件：把 (w, h, props, ctx) 展开成一组绝对坐标的基础元素（见 docs/studio-v4.md「成品组件」）。

渲染（studio_render）和「拆成元素」（EditorController.explode_selected）共用 expand_component，所以两者一致。

排版原则（瑞士 / 编辑部风格）：
  * 字号层级说话：大号数字 32-56，标签 10 号大写，中文小字 12。
  * 红色只给告警（取字段的 is_alert）；4px 栅格；1px 实线分区。
  * 所有文字按「基线」摆放（同一行的大小字号底边对齐），并在展开时用真实字体量宽度，放不下就逐级缩小，不溢出。
  * 所有子元素夹在组件框内；子元素的 props 全部落在 studio_model 的合法取值内，拆开后和渲染完全一样。
"""
from __future__ import annotations

import re
from datetime import date
from functools import partial
from typing import Any, Callable

import coerce
from studio_canvas import get_font, has_cjk, text_width

FONT_SIZES = (10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64)

# 字形墨迹高度（实测）：拉丁大写字母 / 中文
_CAP = {10: 8, 12: 9, 14: 9, 16: 11, 20: 14, 24: 17, 28: 20, 32: 23, 40: 28, 48: 34, 56: 40, 64: 45}
_CJK = {10: 12, 12: 12, 14: 14, 16: 15, 20: 19, 24: 23, 28: 26, 32: 30, 40: 37, 48: 44, 56: 51, 64: 59}

COMPONENTS: dict[str, dict] = {}
_IMPL: dict[str, Callable[["_B", dict, dict], None]] = {}


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _snap(size: int) -> int:
    """取不大于 size 的合法字号。"""
    best = FONT_SIZES[0]
    for s in FONT_SIZES:
        if s <= size:
            best = s
    return best


def _ink(size: int, cjk: bool = False) -> int:
    return (_CJK if cjk else _CAP)[_snap(size)]


def _pick(avail: int, sizes: tuple[int, ...], cjk: bool = False) -> int:
    """sizes（从大到小）里第一个墨迹高度不超过 avail 的；都放不下取最小的。"""
    for s in sizes:
        if _ink(s, cjk) <= avail:
            return s
    return sizes[-1]


_clampi = partial(coerce.clamp_int, booleans=True)   # bool 当 0/1（旧 _clampi 语义）


def _resolve_field(ctx: dict, fid: str):
    try:
        import studio_data
        return studio_data.resolve_field(ctx, fid, {})
    except Exception:  # noqa: BLE001
        return None


def _fmt_alert(ctx: dict, fid: str) -> bool:
    rf = _resolve_field(ctx, fid)
    return bool(rf is not None and rf.is_alert)


def _harnesses(ctx: dict) -> dict[str, dict]:
    try:
        import studio_data
        h = studio_data._ctx_harnesses(ctx)  # noqa: SLF001 - 同包内部接口，缺数据时回落样例
        return h if isinstance(h, dict) else {}
    except Exception:  # noqa: BLE001
        h = ctx.get("harnesses") if isinstance(ctx, dict) else None
        return h if isinstance(h, dict) else {}


_SHORT = {"claude": "CLAUDE", "codex": "CODEX", "antigravity": "AGY", "opencode": "OCODE",
          "deepseek": "DEEPSEEK", "zai": "GLM", "glm": "GLM", "workbuddy": "WB", "zcode": "ZCODE",
          "gemini": "GEMINI", "dsh": "DSH"}


def _short_name(key: str, name: str, limit: int = 8) -> str:
    s = _SHORT.get(key) or name.upper()
    return s if len(s) <= limit else s[:limit]


def _quota_rows(ctx: dict) -> list[dict]:
    """额度行：先有窗口的厂商（取最紧的窗口），再是只有余额的厂商。"""
    rows: list[dict] = []
    bal: list[dict] = []
    for key, h in _harnesses(ctx).items():
        if not isinstance(h, dict):
            continue
        name = str(h.get("name") or key)
        wins = [w for w in (h.get("windows") or []) if isinstance(w, dict)]
        if wins:
            idx = min(range(len(wins)), key=lambda i: float(wins[i].get("left_pct", 100)))
            w = wins[idx]
            fid = f"harness.{key}.win.{idx}"
            rows.append({"key": key, "name": name, "win": str(w.get("label") or ""), "idx": idx,
                         "reset": str(w.get("reset_str") or ""), "left": float(w.get("left_pct", 0)),
                         "fid": fid, "alert": _fmt_alert(ctx, fid), "nwin": len(wins)})
        elif h.get("balance"):
            bal.append({"key": key, "name": name, "balance": str(h.get("balance")), "alert": False,
                        "fid": f"harness.{key}.balance"})
    if not rows and not bal:
        rows = [{"key": "claude", "name": "Claude", "win": "5h", "idx": 0, "reset": "", "left": 0.0,
                 "fid": "quota.Claude.5h_left", "alert": False, "nwin": 1}]
    for r in bal:
        r["balance_row"] = True
    return rows + bal


# ---------------------------------------------------------------------------
# 天气组件共用：直接读 ctx 的富天气字典；缺字段就少画，绝不编造
# ---------------------------------------------------------------------------
_WEEKDAYS_EN = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")


def _wx(ctx: dict) -> dict:
    try:
        import studio_data
        wx = studio_data._ctx_weather(ctx)
        if isinstance(wx, dict):
            return wx
    except Exception:  # noqa: BLE001
        pass
    wx = ctx.get("weather") if isinstance(ctx, dict) else None
    return wx if isinstance(wx, dict) else {}


def _wx_daily(ctx: dict) -> list[dict]:
    daily = _wx(ctx).get("daily")
    return [d for d in daily if isinstance(d, dict)] if isinstance(daily, list) else []


def _wx_icon_name(code: Any) -> str:
    """WMO code -> studio_render 图标名（和固件 kindOf 同一套分档）。"""
    try:
        c = int(code)
    except (TypeError, ValueError):
        return "cloud"
    if c == 0:
        return "sun"
    if c in (1, 2):
        return "partly"
    if c in (45, 48):
        return "fog"
    if c in (71, 73, 75, 77, 85, 86):
        return "snow"
    if c >= 95:
        return "storm"
    if (51 <= c <= 67) or (80 <= c <= 82):
        return "rain"
    return "cloud"


def _fmetrics(font: str) -> tuple[int, int]:
    try:
        import u8g2_font as u8
        f = u8.get(font)
        if f is not None:
            return u8.metrics(f)
    except Exception:  # noqa: BLE001
        pass
    return (10, 2)


def _fww(text: str, font: str = "helvB08") -> int:
    try:
        import u8g2_font as u8
        f = u8.get(font)
        if f is not None:
            # 取 getUTF8Width 与字形墨迹宽度的较大值：既保证按固件口径排版，又不会被渲染器截断 1px
            return max(u8.text_width(f, str(text)), u8.fw_width(f, str(text)))
    except Exception:  # noqa: BLE001
        pass
    return text_width(get_font(10, "B" in font, has_cjk(str(text))), str(text))


def _fwt(b: _B, x: int, base: int, w: int, text: str, font: str = "helvB08",
         color: str = "black", align: str = "left") -> int:
    """固件点阵字体的一行字：base 为基线，宽度 w 放不下时渲染器按字体截断。"""
    s = str(text if text is not None else "")
    if not s or w < 4:
        return 0
    asc, desc = _fmetrics(font)
    h = max(4, asc + desc + 2)
    b._add("text", x, base - asc, max(4, w), h, {
        "text": s, "size": 10, "bold": False, "color": color, "align": align,
        "valign": "top", "fit": "clip", "wrap": False, "upper": False, "font": font})
    return min(w, _fww(s, font))


def _tag(b: _B, x: int, y: int, w: int, text: str, *, font: str = "helvB08",
         fg: str = "white", bg: str = "black", pad: int = 3) -> int:
    """反白小标签（固件 tagRight / 天气状态标签）：返回占用宽度。"""
    asc, _desc = _fmetrics(font)
    tw = min(max(4, w), _fww(text, font) + pad * 2)
    h = asc + 4
    b.rect(x, y, tw, h, bg, "none")
    _fwt(b, x + pad, y + asc + 2, max(4, tw - pad * 2), text, font, fg)
    return tw


# ---------------------------------------------------------------------------
# 构建器：把相对组件左上角的几何 / 文字落成基础元素
# ---------------------------------------------------------------------------
class _B:
    def __init__(self, el: dict, ctx: dict) -> None:
        self.ox = _clampi(el.get("x"), -5000, 5000, 0)
        self.oy = _clampi(el.get("y"), -5000, 5000, 0)
        self.w = max(1, _clampi(el.get("w"), 1, 5000, 1))
        self.h = max(1, _clampi(el.get("h"), 1, 5000, 1))
        self.ctx = ctx if isinstance(ctx, dict) else {}
        self.out: list[dict] = []
        self.eid = str(el.get("id") or "c")
        self._rt: Callable | None = None

    # -- 基础 ---------------------------------------------------------------
    def _add(self, typ: str, x: int, y: int, w: int, h: int, props: dict) -> None:
        x, y, w, h = int(x), int(y), int(w), int(h)
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.w, x + w), min(self.h, y + h)
        nw, nh = x1 - x0, y1 - y0
        if nw < 1 or nh < 1:
            return
        if typ != "line" and (nw < 4 or nh < 4):
            return
        self.out.append({"id": f"{self.eid}.{len(self.out) + 1}", "type": typ,
                         "x": self.ox + x0, "y": self.oy + y0, "w": nw, "h": nh,
                         "name": "", "group": None, "hidden": False, "locked": False, "props": props})

    def _tpl(self, tpl: str) -> tuple[str, bool]:
        if self._rt is None:
            try:
                from studio_render import resolve_template
                self._rt = resolve_template
            except Exception:  # noqa: BLE001
                self._rt = lambda t, c: (str(t), False)
        return self._rt(tpl, self.ctx)

    def measure(self, tpl: str, size: int, bold: bool = False, upper: bool = False) -> int:
        s, _ = self._tpl(tpl)
        if upper:
            s = s.upper()
        return text_width(get_font(_snap(size), bold, has_cjk(s)), s)

    # -- 文字（按基线摆放，自动缩字号）----------------------------------------
    def tx(self, x: int, base: int, w: int, tpl: str, size: int = 12, bold: bool = False,
           align: str = "left", color: str | None = None, floor: int | None = None,
           upper: bool = False, auto_red: bool = False, mid: int | None = None) -> int:
        """放一行文字。base=基线（字底）的 y；mid 不为 None 时改为按墨迹中线 y 居中。
        返回实际占用的宽度（用来排左右相邻的元素）。"""
        s, alert = self._tpl(tpl)
        shown = s.upper() if upper else s
        if not shown:
            return 0
        cjk = has_cjk(shown)
        fl = _snap(floor if floor else (12 if cjk else 10))
        cands = [v for v in FONT_SIZES if fl <= v <= max(fl, _snap(size))]
        chosen = cands[0]
        for sz in reversed(cands):
            if text_width(get_font(sz, bold, cjk), shown) <= w:
                chosen = sz
                break
        used = min(w, text_width(get_font(chosen, bold, cjk), shown))
        ink = _ink(chosen, cjk)
        top = (mid - ink // 2) if mid is not None else (base - ink + (1 if cjk else 0))
        col = color or ("red" if (auto_red and alert) else "black")
        self._add("text", x, top, w, ink + (2 if cjk else 5), {
            "text": tpl, "size": chosen, "bold": bool(bold), "color": col, "align": align,
            "valign": "top", "fit": "clip", "wrap": False, "upper": bool(upper)})
        return used

    def txr(self, edge: int, base: int, maxw: int, tpl: str, size: int = 12, bold: bool = False,
            color: str | None = None, floor: int | None = None, upper: bool = False,
            auto_red: bool = False, mid: int | None = None) -> int:
        """右对齐：文字右缘贴在 edge，最多占 maxw 宽。"""
        maxw = max(4, min(maxw, edge))
        return self.tx(edge - maxw, base, maxw, tpl, size, bold, "right", color, floor, upper, auto_red, mid)

    def lab(self, x: int, base: int, w: int, text: str, align: str = "left", color: str | None = None) -> int:
        """10 号大写粗体小标签。"""
        return self.tx(x, base, w, text, 10, True, align, color, upper=True)

    def para(self, x: int, y: int, w: int, h: int, tpl: str, size: int = 14, bold: bool = False,
             color: str = "black", valign: str = "top", align: str = "left") -> None:
        """多行换行文字（交给渲染器按框缩放）。"""
        self._add("text", x, y, w, h, {
            "text": tpl, "size": _snap(size), "bold": bool(bold), "color": color, "align": align,
            "valign": valign, "fit": "shrink", "wrap": True, "upper": False})

    # -- 其它元素 -------------------------------------------------------------
    def hline(self, x: int, y: int, w: int, color: str = "black", dash: str = "solid") -> None:
        self._add("line", x, y, w, 1, {"color": color, "width": 1, "dash": dash})

    def vline(self, x: int, y: int, h: int, color: str = "black") -> None:
        self._add("line", x, y, 1, h, {"color": color, "width": 1, "dash": "solid"})

    def rect(self, x: int, y: int, w: int, h: int, fill: str = "black", stroke: str = "none") -> None:
        self._add("rect", x, y, w, h, {"fill": fill, "stroke": stroke, "stroke_w": 1, "radius": 0, "dash": "solid"})

    def bar(self, x: int, y: int, w: int, h: int, field: str = "", value: float | None = None,
            color: str = "auto", track: str = "line", style: str = "solid", direction: str = "h") -> None:
        v = None if value is None else _clampi(value, 0, 100, 0)
        self._add("bar", x, y, w, h, {"field": field, "value": v, "color": color, "track": track,
                                      "style": style, "segments": 10, "invert": False, "direction": direction})

    def ring(self, x: int, y: int, d: int, field: str = "", value: float | None = None, center: str = "",
             center_size: int = 12, thickness: int = 5, color: str = "auto", track: str = "dither",
             sweep: int = 360) -> None:
        v = None if value is None else _clampi(value, 0, 100, 0)
        self._add("ring", x, y, d, d, {"field": field, "value": v, "thickness": _clampi(thickness, 1, 20, 5),
                                       "color": color, "track": track, "sweep": 270 if sweep < 360 else 360,
                                       "center": center, "center_size": _snap(center_size), "center_bold": True})

    def chart(self, x: int, y: int, w: int, h: int, field: str, kind: str = "bars", color: str = "black",
              labels: str = "ends", baseline: bool = True, max_marker: bool = True, field2: str = "") -> None:
        self._add("chart", x, y, w, h, {"field": field, "field2": field2, "kind": kind, "color": color,
                                        "alert_color": "red", "labels": labels, "label_size": 10,
                                        "baseline": baseline, "max_marker": max_marker})

    def icon(self, x: int, y: int, size: int, name: str, field: str = "", color: str = "black",
             accent: str = "red") -> None:
        self._add("icon", x, y, size, size, {"name": name, "field": field, "color": color, "accent": accent})

    def list_(self, x: int, y: int, w: int, h: int, source: str, max_items: int, size: int = 12,
              row_h: int = 18, marker: str = "auto", show_value: bool = False, divider: bool = False) -> None:
        self._add("list", x, y, w, h, {"source": source, "max_items": _clampi(max_items, 1, 30, 5),
                                       "size": _snap(size), "row_h": _clampi(row_h, 8, 64, 18), "marker": marker,
                                       "show_value": show_value, "color": "black", "alert_color": "red",
                                       "divider": divider})

    # -- 版式积木 -------------------------------------------------------------
    def head(self, p: dict, label: str, right: str | None = None, right_bold: bool = True) -> int:
        """顶线（可关）+ 10 号大写标签（+ 右侧小字）。返回正文起始 y。"""
        rule = bool(p.get("rule", True))
        y = 0
        if rule:
            self.hline(0, 0, self.w)
            y = 5
        base = y + 8
        lw = self.measure(label, 10, True, True)
        if right and lw + 14 + self.measure(right, 10, right_bold, True) <= self.w:
            self.txr(self.w, base, self.w - lw - 14, right, 10, right_bold, upper=True)
        self.lab(0, base, max(8, self.w), label)
        return y + 8 + 7


# ---------------------------------------------------------------------------
# 属性描述
# ---------------------------------------------------------------------------
def _pv(key: str, label: str, kind: str, default: Any, group: str = "样式", **kw) -> dict:
    d = {"key": key, "label": label, "kind": kind, "default": default, "group": group}
    d.update(kw)
    return d


def _rule_prop() -> dict:
    return _pv("rule", "顶部分隔线", "bool", True)


def _register(kind: str, label: str, category: str, variants: list[tuple[str, str]],
              default_size: tuple[int, int], min_size: tuple[int, int], props: list[dict],
              min_by_variant: dict[str, tuple[int, int]] | None = None):
    def deco(fn):
        COMPONENTS[kind] = {"label": label, "category": category, "variants": list(variants),
                            "default_size": default_size, "min_size": min_size, "props": props}
        if min_by_variant:
            COMPONENTS[kind]["min_by_variant"] = dict(min_by_variant)
        _IMPL[kind] = fn
        return fn
    return deco


# ===========================================================================
# metric  通用指标：任选一个数据字段 + 六种样式
# ===========================================================================
_VALUE_SIZE_OPTS = [("auto", "自动")] + [(s, str(s)) for s in (12, 14, 16, 20, 24, 28, 32, 40, 48, 56)]
_AUTO_MID = (32, 28, 24, 20, 16, 14, 12, 10)
_AUTO_ROW = (24, 20, 16, 14, 12, 10)


def _esc(s: str) -> str:
    """字面文字转成模板（转义花括号）。"""
    return s.replace("{", "{{").replace("}", "}}")


def _vsizes(p: dict, auto: tuple[int, ...]) -> tuple[int, ...]:
    """value_size 为数字时，它是上限（再按框的高度逐级缩小）；auto 时用 auto 序列。"""
    vs = p.get("value_size")
    if isinstance(vs, int) and not isinstance(vs, bool):
        out = tuple(x for x in reversed(FONT_SIZES) if 10 <= x <= vs)
        return out or (10,)
    return auto


class _M:
    """metric 的字段信息：值 / 副文字 / 百分比 / 序列 / 颜色。"""

    def __init__(self, b: _B, p: dict, ctx: dict) -> None:
        fid = str(p.get("field") or "")
        ok = bool(fid) and not any(c in fid for c in "{}|")
        self.rf = _resolve_field(ctx, fid) if ok else None
        self.vtpl = "{" + fid + "}" if ok else "--"
        self.stpl = "{" + fid + "|sub}" if ok else ""
        self.ptpl = "{" + fid + "|pct}" if ok else "--"
        self.fid = fid if ok else ""
        rf = self.rf
        lab = str(p.get("label") or "").strip()
        if not lab:
            lab = str(getattr(rf, "label", "") or "").strip() or fid or "指标"
        self.label = _esc(lab[:40])
        self.value = b._tpl(self.vtpl)[0]  # noqa: SLF001
        self.sub = b._tpl(self.stpl)[0] if self.stpl else ""  # noqa: SLF001
        self.pct = getattr(rf, "pct", None) if rf is not None else None
        self.series = [x for x in (getattr(rf, "series", None) or []) if isinstance(x, dict)]
        acc = p.get("accent", "auto")
        alert = bool(getattr(rf, "is_alert", False)) if rf is not None else False
        self.color = "red" if (acc == "red" or (acc == "auto" and alert)) else "black"
        self.show_sub = bool(p.get("show_sub", True))
        self.cjk = has_cjk(self.value)


@_register("metric", "指标", "通用",
           [("number", "大数字"), ("ring", "圆环"), ("bar", "进度条"),
            ("spark", "迷你图"), ("list", "列表"), ("inline", "单行")],
           (150, 72), (72, 28),
           [_pv("field", "数据字段", "field", "quota.Claude.5h_left", "数据"),
            _pv("label", "标签（留空用字段名）", "text", "", "内容"),
            _pv("show_sub", "显示副文字", "bool", True, "内容"),
            _pv("accent", "强调色", "choice", "auto", "样式",
                options=[("auto", "自动"), ("black", "黑"), ("red", "红")]),
            _pv("value_size", "数值字号", "choice", "auto", "样式", options=_VALUE_SIZE_OPTS),
            _rule_prop()])
def _metric(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    m = _M(b, p, ctx)
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    col = m.color

    if v == "number":
        show_label = room >= 28
        top = y0 + (15 if show_label else 0)
        sub = m.stpl if (m.show_sub and m.sub) else ""
        use_sub = bool(sub) and room - (15 if show_label else 0) - 20 >= _ink(20, m.cjk)
        avail = h - top - (20 if use_sub else 0)
        size = _pick(avail, _vsizes(p, (56, 48, 40, 32, 28, 24, 20, 16, 14, 12, 10)), m.cjk)
        ink = _ink(size, m.cjk)
        if show_label:
            b.lab(0, y0 + 8, w, m.label)
        base = top + ink if (show_label or use_sub) else top + max(0, (avail - ink) // 2) + ink
        b.tx(0, base, w, m.vtpl, size, True, "left", col)
        if use_sub:
            b.tx(0, base + 8 + 12, w, sub, 12, False)
        return

    if v == "ring":
        has = m.pct is not None
        fid_args = (m.fid, None) if has else ("", 0)
        sub = (m.stpl if (m.show_sub and m.sub) else "") if has else "无百分比"
        side = w >= 110
        if side:
            D = max(24, min(room, w * 42 // 100, 76))
        else:
            reserve = 14 + (14 if not has and room >= 70 else 0)
            D = max(16, min(w, room - reserve if room - reserve >= 24 else room, 76))
        thick = 7 if D >= 64 else (6 if D >= 52 else (5 if D >= 40 else (3 if D >= 24 else 2)))
        cap = 24 if D >= 64 else (20 if D >= 52 else (16 if D >= 40 else 12))
        vs = p["value_size"]
        csz = min(vs, cap) if isinstance(vs, int) else (16 if D >= 64 else (14 if D >= 52 else 12))
        if D < 28:
            center = ""
        elif has:
            center = m.ptpl + ("%" if D >= 48 else "")
        else:
            center = "0%" if D >= 48 else "0"
        if side:
            top = y0 + max(0, (room - D) // 2)
            b.ring(0, top, D, *fid_args, center, csz, thick, col)
            x0, wr = D + 12, max(8, w - D - 12)
            two = bool(sub) and D >= 36
            block = 8 + (17 if two else 0)
            base = top + max(8, (D - block) // 2 + 8)
            b.tx(x0, base, wr, m.label, 10, True, upper=True)
            if two:
                b.tx(x0, base + 17, wr, m.stpl if has else "无百分比", 12, False)
        else:
            rx = max(0, (w - D) // 2)
            b.ring(rx, y0, D, *fid_args, center, csz, thick, col)
            ly = y0 + D + 4 + 8
            if ly <= h - 1:
                b.tx(0, ly, w, m.label, 10, True, "center", upper=True)
            if not has and ly + 14 <= h - 1:
                b.tx(0, ly + 14, w, "无百分比", 10, False, "center")
        return

    if v == "bar":
        has = m.pct is not None
        sub = (m.stpl if (m.show_sub and m.sub) else "") if has else "无百分比"
        bh = 6
        sub_need = 16
        use_sub = bool(sub) and room >= _ink(16, m.cjk) + 6 + bh + sub_need
        avail = room - (6 + bh) - (sub_need if use_sub else 0)
        size = _pick(avail, _vsizes(p, _AUTO_MID), m.cjk)
        base = y0 + _ink(size, m.cjk)
        labw_est = b.measure(m.label, 10, True, True)
        vmax = max(w * 2 // 5, min(w * 3 // 5, w - labw_est - 8))
        vw = b.txr(w, base, vmax, m.vtpl, size, True, col)
        b.tx(0, base, max(8, w - vw - 8), m.label, 10, True, upper=True)
        by = base + 6
        bh = 8 if size >= 28 else 6
        if has:
            b.bar(0, by, w, bh, m.fid, None, col, "line")
        else:
            b.bar(0, by, w, bh, "", 0, col, "line")
        if use_sub:
            b.tx(0, by + bh + 16, w, sub, 12, False)
        return

    if v == "spark":
        has = bool(m.series)
        sub = (m.stpl if (m.show_sub and m.sub) else "") if has else "无序列"
        sizes = _vsizes(p, _AUTO_ROW)
        if room < 44:
            size = _pick(room - 3, sizes, m.cjk)
            ink = _ink(size, m.cjk)
            base = y0 + max(0, (room - ink) // 2) + ink
            vw = b.txr(w, base, max(8, w * 2 // 5), m.vtpl, size, True, col)
            cw = w - vw - 8
            if cw >= 24:
                b.chart(0, y0, cw, room, m.fid, "line", "black", "none", True, False)
            return
        size = _pick(room - 6 - 24, sizes, m.cjk)
        base = y0 + _ink(size, m.cjk)
        labw_est = b.measure(m.label, 10, True, True)
        vw = b.txr(w, base, max(8, min(w * 3 // 5, w - labw_est - 8)), m.vtpl, size, True, col)
        b.tx(0, base, max(8, w - vw - 8), m.label, 10, True, upper=True)
        cy = base + 6
        use_sub = bool(sub) and h - cy >= 24 + 16
        ch = h - cy - (16 if use_sub else 0)
        b.chart(0, cy, w, max(4, ch), m.fid, "line", "black", "none", True, False)
        if use_sub:
            b.tx(0, h - 3, w, sub, 12, False)
        return

    if v == "list":
        top = y0
        if room >= 15 + 18:
            top = y0 + 15
            lw = b.measure(m.label, 10, True, True)
            if m.vtpl != "--" and lw + 14 + b.measure(m.vtpl, 10, True, True) <= w:
                b.txr(w, y0 + 8, w - lw - 14, m.vtpl, 10, True, upper=True)
            b.lab(0, y0 + 8, w, m.label)
        vs = p.get("value_size")
        fs = min(20, max(10, vs)) if isinstance(vs, int) else 12
        rh = max(18, fs + 6)
        items = m.series
        if not items:
            b.tx(0, 0, w, "无序列", 12, False, mid=top + rh // 2)
            return
        n = max(1, min(len(items), (h - top) // rh, 30))
        for i, it in enumerate(items[:n]):
            mid = top + i * rh + rh // 2
            lab = _esc(str(it.get("label") or ""))
            val = str(it.get("sub") or "")
            if not val and isinstance(it.get("value"), (int, float)):
                val = f"{it['value']:g}"
            acc = p.get("accent", "auto")
            vcol = "red" if (acc == "red" or (acc == "auto" and it.get("alert"))) else "black"
            vw = b.txr(w, 0, max(8, w // 2), _esc(val), fs, True, vcol, mid=mid) if val else 0
            b.tx(0, 0, max(8, w - vw - 8), lab, fs, False, "left", mid=mid, floor=10)
        return

    # inline：标签 …… 值
    sub = m.stpl if (m.show_sub and m.sub) else ""
    use_sub = bool(sub) and room >= 24 + 16
    avail = room - (16 if use_sub else 0)
    size = _pick(avail - 4, _vsizes(p, _AUTO_ROW), m.cjk)
    rowh = min(avail, max(24, _ink(size, m.cjk) + 8))
    mid = y0 + rowh // 2
    vw = b.txr(w, 0, max(8, w * 3 // 5), m.vtpl, size, True, col, mid=mid)
    lw = b.tx(0, 0, max(8, w - vw - 8 - 10), m.label, 10, True, "left", upper=True, mid=mid)
    lx, rx = lw + 6, w - vw - 6
    if rx - lx >= 8:
        b.hline(lx, mid + 3, rx - lx, "black", "dotted")
    if use_sub:
        b.tx(0, y0 + rowh + 12, w, sub, 12, False)


# ===========================================================================
# token_total  今日 / 累计 Token 与费用（含原 token_panel 的经典固件面板）
# ===========================================================================
@_register("token_total", "Token 用量", "用量",
           [("hero", "大数字"), ("compact", "紧凑一行"), ("ring", "目标进度环"),
            ("panel", "经典固件面板")],
           (188, 88), (88, 28),
           [_rule_prop(), _pv("show_total", "显示费用与累计", "bool", True, "内容"),
            _pv("show_badge", "显示内置 TODAY/TOTAL 角标", "bool", True, "样式",
                when={"key": "variant", "in": ["panel"]})],
           min_by_variant={"panel": (188, 72)})
def _token_total(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    if v == "panel":
        # 原 token_panel：整块复用固件 Dashboard 的 TOKENS 面板（字体、字号、基线、费用都与真屏一致）
        b._add("classic", 0, 0, min(w, 188), min(h, 72),
               {"panel": "tokens", "hide_badge": not p["show_badge"]})
        return
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    if v == "ring":
        D = max(28, min(h - y0, w * 42 // 100, 76))
        thick = 6 if D >= 56 else (5 if D >= 40 else 3)
        csz = 16 if D >= 64 else (14 if D >= 52 else 12)
        center = "{tm.today_goal_pct|pct}%" if D >= 48 else "{tm.today_goal_pct|pct}"
        b.ring(0, y0 + max(0, (h - y0 - D) // 2), D, "tm.today_goal_pct", None, center, csz, thick, "auto")
        x0 = D + 12
        wr = max(8, w - x0)
        top = y0 + max(0, (h - y0 - D) // 2)
        use_lab = D >= 44
        foot = p["show_total"] and D >= 56
        if use_lab:
            b.lab(x0, top + 8, wr, "TODAY")
        avail = D - ((8 + 7) if use_lab else 0) - (22 if foot else 0)
        size = _pick(avail, (32, 28, 24, 20, 16), False)
        base = top + ((8 + 7) if use_lab else max(0, (D - _ink(size)) // 2)) + _ink(size)
        b.tx(x0, base, wr, "{tm.today_tokens}", size, True)
        if foot:
            fb = top + D - 3
            lw = b.measure("COST", 10, True, True)
            b.lab(x0, fb, lw + 2, "COST")
            b.tx(x0 + lw + 8, fb, max(8, wr - lw - 8), "{tm.today_cost}", 12, True)
        return
    if v == "compact":
        room = h - y0
        if room >= 31:
            b.lab(0, y0 + 8, w, "TODAY")
            if p["show_total"]:
                b.lab(0, y0 + 8, w, "COST", "right")
            size = _pick(room - 15, (32, 28, 24, 20), False)
            base = y0 + 15 + _ink(size)
        else:
            size = _pick(room, (24, 20, 16), False)
            base = y0 + _ink(size) + max(0, (room - _ink(size)) // 2)
        cost_w = 0
        if p["show_total"]:
            cost_w = b.txr(w, base - 1, w // 2, "{tm.today_cost}", 16 if size >= 20 else 12, True)
        b.tx(0, base, max(8, w - cost_w - 8), "{tm.today_tokens}", size, True)
        return
    # hero
    if h - y0 < 44:
        size = _pick(h - y0 - 3, (32, 28, 24, 20, 16), False)
        b.tx(0, y0 + max(0, (h - y0 - _ink(size)) // 2) + _ink(size), w, "{tm.today_tokens}", size, True)
        return
    top = b.head(p, "TODAY", "GOAL {tm.today_goal_pct|pct}%")
    foot = p["show_total"] and (h - top) >= 52
    avail = h - top - (21 if foot else 0)
    size = _pick(avail, (56, 48, 40, 32, 28, 24, 20, 16), False)
    b.tx(0, top + _ink(size), w, "{tm.today_tokens}", size, True)
    if foot:
        fb = h - 3
        lw = b.measure("COST", 10, True, True)
        b.lab(0, fb, lw + 2, "COST")
        b.tx(lw + 8, fb, max(8, w // 2 - lw - 8), "{tm.today_cost}", 12, True)
        tw = b.txr(w, fb, max(8, w // 2 - 4), "{tm.total_tokens}", 12, True)
        b.lab(0, fb, max(8, w - tw - 6), "TOTAL", "right")


# ===========================================================================
# quota_list  多家 / 单家额度（原 quota_list + quota_single）
# ===========================================================================
_PROVIDERS = [("claude", "Claude"), ("codex", "Codex"), ("antigravity", "Antigravity"),
              ("opencode", "OpenCode"), ("deepseek", "DeepSeek"), ("zai", "GLM")]
_PROVIDERS_ALL = [("all", "全部厂商")] + _PROVIDERS

@_register("quota_list", "额度", "用量",
           [("bars", "进度条列表"), ("rings", "迷你圆环"), ("table", "紧凑文字表")],
           (188, 150), (72, 36),
           [_rule_prop(),
            _pv("provider", "厂商（单家视图）", "choice", "all", "数据", options=list(_PROVIDERS_ALL)),
            _pv("max_rows", "最多厂商数", "int", 4, "内容", min=1, max=8, step=1,
                when={"key": "provider", "in": ["all"]})])
def _quota_list(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    if p["provider"] != "all":
        _quota_single_layout(b, p, ctx)
        return
    rows_all = _quota_rows(ctx)
    maxr = p["max_rows"]
    y0 = 0
    if p["rule"]:
        b.hline(0, 0, w)
        y0 = 5
    room = h - y0
    if v == "rings":
        rows = [r for r in rows_all if not r.get("balance_row")][:maxr] or rows_all[:1]
        n = len(rows)
        best = None
        for cols in range(n, 0, -1):
            nrows = -(-n // cols)
            gap = 8
            d = min((w - gap * (cols - 1)) // cols, (room - nrows * 14 - (nrows - 1) * 6) // nrows, 64)
            score = d if n % cols == 0 else d - 10
            if d >= 28 and (best is None or score > best[3]):
                best = (d, cols, nrows, score)
        if best is None:
            cols = max(1, min(n, w // 30))
            d = max(12, min(w // cols - 4, room - 14))
            best = (d, cols, -(-n // cols), 0)
        d, cols, nrows = best[:3]
        cell_w = (w - 0) // cols
        for i, r in enumerate(rows):
            cx = (i % cols) * cell_w + (cell_w - d) // 2
            cy = y0 + (i // cols) * (d + 14 + 6)
            thick = 6 if d >= 56 else (5 if d >= 40 else (4 if d >= 30 else 3))
            csz = 14 if d >= 56 else (12 if d >= 40 else 10)
            ctr = f"{{{r['fid']}|pct}}" if d < 44 else f"{{{r['fid']}|pct}}%"
            b.ring(cx, cy, d, r["fid"], None, ctr if d >= 28 else "", csz, thick, "auto")
            b.tx(i % cols * cell_w, cy + d + 4 + 8, cell_w, _short_name(r["key"], r["name"], 8), 10, True,
                 "center", upper=True, color="red" if r["alert"] else "black")
        return
    if v == "table":
        rh = 18
        n = max(1, min(maxr, len(rows_all), room // rh))
        rows = rows_all[:n]
        rw = 44 if w >= 150 else 0
        for i, r in enumerate(rows):
            base = y0 + i * rh + 13
            col = "red" if r["alert"] else "black"
            if r.get("balance_row"):
                b.tx(0, base, max(8, w - 60), r["name"], 12, True)
                b.tx(0, base, w, "{" + r["fid"] + "}", 12, True, "right")
                continue
            pw = b.txr(w - rw - (4 if rw else 0), base, 40, "{" + r["fid"] + "|pct}%", 12, True, col)
            if rw:
                b.txr(w, base, rw, r["reset"], 10, False)
            win_w = b.measure(r["win"], 10, False, True) + 2 if w >= 120 else 0
            if win_w:
                b.tx(w - rw - (4 if rw else 0) - pw - 6 - win_w, base, win_w, r["win"], 10, False, "left", upper=True)
            name_w = max(8, w - rw - (4 if rw else 0) - pw - 6 - win_w - 6)
            b.tx(0, base, name_w, r["name"], 12, True, "left", col if r["alert"] else "black")
        return
    # bars
    rh_min = 28
    n = max(1, min(maxr, len(rows_all), room // rh_min))
    rh = min(40, room // n)
    rows = rows_all[:n]
    for i, r in enumerate(rows):
        ry = y0 + i * rh
        base = ry + 11
        col = "red" if r["alert"] else "black"
        if r.get("balance_row"):
            b.tx(0, base, max(8, w - 60), r["name"], 12, True)
            b.tx(0, base, w, "{" + r["fid"] + "}", 16, True, "right")
            continue
        pw = b.txr(w, base, w // 2, "{" + r["fid"] + "|pct}%", 16, True, col)
        wl = 0
        if w >= 120:
            wl = b.measure(r["win"], 10, False, True) + 2
            b.tx(w - pw - 8 - wl, base, wl, r["win"], 10, False, "left", upper=True)
            wl += 8
        b.tx(0, base, max(8, w - pw - 8 - wl), r["name"], 12, True, "left")
        b.bar(0, base + 6, w, 6, r["fid"], None, "auto", "line")


# ---------------------------------------------------------------------------
# 单家视图（原 quota_single）：provider != all 时由 quota_list 分派到这里
# ---------------------------------------------------------------------------
def _quota_single_layout(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    key = p["provider"]
    hs = _harnesses(ctx)
    hh = hs.get(key) or {}
    name = str(hh.get("name") or dict(_PROVIDERS).get(key, key))
    plan = str(hh.get("plan") or "")
    wins = [x for x in (hh.get("windows") or []) if isinstance(x, dict)][:3]
    top = b.head(p, name, plan or None, right_bold=False)
    if not wins:
        room = h - top
        size = _pick(room - 14, (32, 28, 24, 20, 16), False)
        fid = f"harness.{key}.balance"
        b.tx(0, top + _ink(size), w, "{" + fid + "}", size, True)
        b.tx(0, min(h - 1, top + _ink(size) + 8 + 12), w, "{" + fid + "|sub}", 12, False)
        return
    n = len(wins)
    if v in ("bars", "table"):
        room = h - top
        rh = max(24, min(44, room // n))
        for i, wd in enumerate(wins):
            ry = top + i * rh
            fid = f"harness.{key}.win.{i}"
            alert = _fmt_alert(ctx, fid)
            base = ry + 11
            pw = b.txr(w, base, w // 2, "{" + fid + "|pct}%", 16, True, "red" if alert else "black")
            lw = b.lab(0, base, max(8, w - pw - 8), str(wd.get("label") or ""))
            if rh >= 32 and wd.get("reset_str"):
                b.tx(lw + 8, base, max(8, w - pw - lw - 16), str(wd.get("reset_str")), 10, False, "left")
            by = base + 6
            b.bar(0, by, w, 6, fid, None, "auto", "line")
        return
    gap = 8
    cell = (w - gap * (n - 1)) // n
    lab_h = 8 + 4 + 8 + 4 + 8
    d = max(20, min(cell, h - top - lab_h - 4, 72))
    thick = 7 if d >= 64 else (6 if d >= 52 else (5 if d >= 40 else 3))
    csz = 16 if d >= 64 else (14 if d >= 52 else 12)
    for i, wd in enumerate(wins):
        fid = f"harness.{key}.win.{i}"
        cx = i * (cell + gap)
        rx = cx + (cell - d) // 2
        ctr = f"{{{fid}|pct}}%" if d >= 48 else f"{{{fid}|pct}}"
        b.ring(rx, top, d, fid, None, ctr, csz, thick, "auto")
        ly = top + d + 4 + 8
        b.tx(cx, ly, cell, str(wd.get("label") or ""), 10, True, "center", upper=True)
        if h - (ly + 4 + 8) >= 0 and wd.get("reset_str"):
            b.tx(cx, ly + 4 + 8, cell, str(wd.get("reset_str")), 10, False, "center")


# ===========================================================================
# weather_now  天气
# ===========================================================================
@_register("weather_now", "当前天气", "天气",
           [("hero", "大温度 + 图标"), ("line", "紧凑一行")],
           (188, 84), (88, 28),
           [_rule_prop(), _pv("detail", "显示体感与湿度", "bool", True, "内容")])
def _weather_now(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    if v == "line":
        isz = max(12, min(24, room, 32))
        isz = isz if isz < 24 else 24
        b.icon(0, y0 + (room - isz) // 2, isz, "weather")
        x0 = isz + 8
        mid = y0 + room // 2
        tsz = _pick(room, (24, 20, 16), False)
        tw = b.tx(x0, 0, max(8, w - x0), "{wx.temp}", tsz, True, mid=mid)
        rest = w - x0 - tw - 8
        if rest >= 40:
            b.tx(x0 + tw + 8, 0, rest, "{wx.temp|sub}", 12, False, mid=mid)
        return
    # hero
    isz = max(16, min(room - 4, 48, w * 30 // 100))
    tw_max = max(8, w - isz - 12)
    detail = p["detail"] and room >= 62
    sub_row = room >= 46
    need_below = (20 if detail else 0) + (20 if sub_row else 0)
    tsz = _pick(room - need_below, (56, 48, 40, 32, 28, 24, 20, 16), False)
    b.tx(0, y0 + _ink(tsz), tw_max, "{wx.temp}", tsz, True)
    b.icon(w - isz, y0, isz, "weather")
    y = y0 + _ink(tsz)
    if sub_row:
        y += 8 + 12
        b.tx(0, y, max(8, w - isz - 8), "{wx.temp|sub}", 12, False)
    if detail:
        fb = h - 1
        a = b.measure("FEELS", 10, True, True)
        b.lab(0, fb, a + 2, "FEELS")
        fw = b.tx(a + 6, fb, 44, "{wx.feels_like}", 12, True)
        hx = a + 6 + fw + 14
        b.lab(hx, fb, 30, "RH")
        b.tx(hx + 22, fb, max(8, w - hx - 22), "{wx.humidity}", 12, True)


# ===========================================================================
# weather_hourly  12 小时逐时天气（原 weather_12h + weather_now 的降雨柱）
# ===========================================================================
@_register("weather_hourly", "逐时天气", "天气",
           [("overlay", "温度 + 降雨叠加"), ("curve", "温度曲线"), ("rain", "降雨柱"), ("area", "温度面积")],
           (184, 76), (80, 40),
           [_rule_prop()])
def _weather_hourly(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    if v == "overlay":
        top = b.head(p, "NEXT 12H", "RAIN MAX {wx.rain_prob_12h}")
        b.chart(0, top, w, h - top, "wx.hourly_temp_12h", "overlay", "black", "all", True, True,
                field2="wx.hourly_rain_12h")
        return
    if v == "rain":
        top = b.head(p, "RAIN 12H", "MAX {wx.rain_prob_12h}")
        b.chart(0, top, w, h - top, "wx.hourly_rain_12h", "bars", "black", "ends", True, True)
    else:
        top = b.head(p, "TEMP 12H", "{wx.hourly_temp_12h}")
        b.chart(0, top, w, h - top, "wx.hourly_temp_12h", "line" if v == "curve" else "area", "black", "ends",
                True, True)


# ===========================================================================
# weather_header  城市 + 日期标题（固件左上角标题行）
# ===========================================================================
@_register("weather_header", "城市标题", "天气",
           [("full", "城市 + 日期"), ("compact", "只用城市")],
           (188, 24), (64, 14),
           [_rule_prop(), _pv("show_date", "显示日期与星期", "bool", True, "内容")])
def _weather_header(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    base = y0 + max(8, min(15, room))
    right = w
    if v == "full" and p["show_date"]:
        wd = str(_resolve_field(ctx, "wx.weekday").value or "")
        dt = str(_resolve_field(ctx, "wx.updated_date").value or "")
        if wd and wd != "--":
            ww = min(_fww(wd, "helvB10"), max(0, w // 3))
            if ww >= 8:
                _fwt(b, w - ww, base, ww, wd, "helvB10", "red")
                right = w - ww - 5
        if dt and dt != "--":
            dw = min(_fww(dt, "helvB10"), max(0, w // 3))
            if dw >= 8 and right - dw - 4 >= w // 3:
                _fwt(b, right - dw, base, dw, dt, "helvB10", "black")
                right -= dw + 6
    place = str(_resolve_field(ctx, "wx.place").value or "")
    place = place.upper() or "--"
    b.tx(0, base, max(8, right), _esc(place), 14, True, "left", "black", upper=True)


# ===========================================================================
# weather_updated  天气更新时间（固件底栏 UPD HH:MM）
# ===========================================================================
@_register("weather_updated", "更新时间", "天气",
           [("line", "状态行"), ("full", "日期 + 时间"), ("badge", "反白时间")],
           (188, 20), (60, 14),
           [_rule_prop()])
def _weather_updated(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    tm = str(_resolve_field(ctx, "wx.updated_time").value or "")
    tm = tm if tm and tm != "--" else "--"
    up = f"UPD {tm}"
    mid = y0 + room // 2
    if v == "badge":
        asc, _ = _fmetrics("helvB08")
        tw = min(w, _fww(up, "helvB08") + 6)
        _tag(b, max(0, w - tw), y0 + max(0, (room - (asc + 4)) // 2), tw, up)
        return
    if v == "full":
        dt = str(_resolve_field(ctx, "wx.updated_date").value or "")
        if dt and dt != "--":
            _fwt(b, 0, mid + 4, max(8, w // 3), dt, "helvB08", "black")
        _fwt(b, w // 3, mid + 4, max(8, w - w // 3), up, "helvR08", "black", "right")
        return
    _fwt(b, 0, mid + 4, max(8, w // 2), "WEATHER", "helvB08", "black")
    _fwt(b, w // 2, mid + 4, max(8, w - w // 2), up, "helvR08", "black", "right")


# ===========================================================================
# weather_cond_tag  反白天气状态标签（固件 ROW3 的 CLEAR / PARTLY CLOUDY 标签）
# ===========================================================================
@_register("weather_cond_tag", "天气标签", "天气",
           [("solid", "反白标签"), ("outline", "描边标签")],
           (140, 24), (60, 16),
           [_rule_prop(),
            _pv("text", "文字", "choice", "en", "内容", options=[("en", "英文"), ("cn", "中文")]),
            _pv("show_feels", "显示体感温度", "bool", True, "内容")])
def _weather_cond_tag(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    use_sys = p["text"] == "cn"
    font = "helvB08"
    wx = _wx(ctx)
    if "code" in wx:
        cond = str(_resolve_field(ctx, "wx.cond_en" if p["text"] == "en" else "wx.cond").value or "--")
    else:
        cond = "--"
    feels = str(_resolve_field(ctx, "wx.feels_like").value or "--")
    feels_txt = f"FEELS {feels.replace('°C', '°').replace('°F', '°')}"
    if use_sys:
        size = 12
        tag_h = _ink(size, True) + 4
        cw = text_width(get_font(size, True, True), cond)
        asc = 0
    else:
        asc, _ = _fmetrics(font)
        tag_h = asc + 4
        cw = _fww(cond, font)
    tag_y = y0 + max(0, (room - tag_h) // 2)
    show_feels = bool(p["show_feels"]) and room >= tag_h and w >= 100
    fw = _fww(feels_txt, "helvR08") if show_feels else 0
    max_tag = w - (fw + 8 if show_feels else 0)
    tw = min(max(8, max_tag), max(8, cw + 6))
    if v == "outline":
        b.rect(0, tag_y, tw, tag_h, "none", "black")
        color = "black"
    else:
        b.rect(0, tag_y, tw, tag_h, "black", "none")
        color = "white"
    if use_sys:
        b.tx(3, tag_y + tag_h - 4, max(4, tw - 6), _esc(cond), size, True, "left", color)
    else:
        _fwt(b, 3, tag_y + asc + 2, max(4, tw - 6), _esc(cond), font, color)
    if show_feels and tw + fw + 8 <= w:
        _fwt(b, w - fw, tag_y + (asc + 2 if not use_sys else tag_h - 4), fw, _esc(feels_txt),
             "helvR08", "black")


# ===========================================================================
# weather_alert  天气预警（固件 RANGE 标题行的红点 + 红色小字）
# ===========================================================================
@_register("weather_alert", "天气预警", "天气",
           [("dot", "红点 + 文本"), ("tag", "反白标签"), ("bar", "满宽色条")],
           (140, 22), (60, 14),
           [_rule_prop(), _pv("show_sub", "显示详情", "bool", False, "内容")])
def _weather_alert(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    rf = _resolve_field(ctx, "wx.alert")
    wx = _wx(ctx)
    has_wx = any(k in wx for k in ("code", "temp", "temp_c", "wind", "wind_speed", "precipitation", "daily", "hourly"))
    txt = str(getattr(rf, "value", "") or "--") if has_wx else "--"
    sub = str(getattr(rf, "sub", "") or "") if has_wx else ""
    alert = bool(getattr(rf, "is_alert", False)) and has_wx
    col = "red" if alert else "black"
    if v == "dot":
        dot = 5
        mid = y0 + room // 2
        b.rect(0, mid - dot // 2, dot, dot, col, "none")
        b.tx(dot + 6, mid + 4, max(8, w - dot - 6), _esc(txt), 12, True, "left", col)
        return
    if v == "tag":
        tag_h = _ink(10, True) + 4
        tw = min(w, max(8, text_width(get_font(10, True, has_cjk(txt)), txt) + 7))
        ty = y0 + max(0, (room - tag_h) // 2)
        b.rect(0, ty, tw, tag_h, col, "none")
        b.tx(3, ty + tag_h - 4, max(4, tw - 6), _esc(txt), 10, True, "left", "white")
        return
    # bar
    two = bool(p["show_sub"] and sub and room >= 28)
    bh = min(room, 26 if two else 18) if room >= 14 else room
    by = y0 + max(0, (room - bh) // 2)
    b.rect(0, by, w, bh, col, "none")
    if two:
        b.tx(4, by + 12, max(8, w - 8), _esc(txt), 12, True, "left", "white")
        b.tx(4, by + 24, max(8, w - 8), _esc(sub), 10, False, "left", "white")
    else:
        b.tx(4, by + bh // 2 + 4, max(8, w - 8), _esc(txt), 12, True, "left", "white")


# ===========================================================================
# weather_range  今日温度区间条（固件 TODAY RANGE：低..高 + 红色 NOW 标记）
# ===========================================================================
def _range_values(ctx: dict) -> tuple[float | None, str, str, str]:
    rf = _resolve_field(ctx, "wx.range_pct")
    pct = float(rf.pct) if (rf is not None and rf.pct is not None) else None
    lo = str(_resolve_field(ctx, "wx.lo").value or "--")
    hi = str(_resolve_field(ctx, "wx.hi").value or "--")
    cur = str(_resolve_field(ctx, "wx.temp").value or "--")
    return pct, lo, hi, cur


@_register("weather_range", "温度区间", "天气",
           [("bar", "区间条"), ("line", "一行")],
           (184, 52), (88, 28),
           [_rule_prop(), _pv("show_now", "标出当前温度", "bool", True, "内容")])
def _weather_range(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    pct, lo, hi, cur = _range_values(ctx)
    if pct is None:
        b.tx(0, 0, w, "--", 12, False, "center", mid=y0 + room // 2)
        return
    pct = max(0.0, min(100.0, pct))
    lo = lo if lo and lo != "--" else "-"
    hi = hi if hi and hi != "--" else "-"
    cur_txt = f"NOW {cur.replace('°C', '°').replace('°F', '°')}" if cur and cur != "--" else "NOW --"
    if v == "line":
        mid = y0 + room // 2
        lw = _fwt(b, 0, mid + 4, max(8, w // 5), lo, "helvB10", "black")
        hw = _fwt(b, w - max(8, w // 5), mid + 4, max(8, w // 5), hi, "helvB10", "black", "right")
        bx0, bx1 = lw + 6, w - hw - 6
        if bx1 - bx0 >= 12:
            by = mid - 3
            mx = bx0 + int(round((bx1 - bx0) * pct / 100.0))
            b.rect(bx0, by, bx1 - bx0, 6, "none", "black")
            if mx > bx0:
                b.rect(bx0 + 1, by + 1, max(1, mx - bx0 - 1), 4, "black", "none")
            b.icon(max(0, mx - 4), max(0, by - 10), 8, "tri_down", color="red")
        return
    # bar
    show_title = room >= 34
    if show_title:
        b.lab(0, y0 + 8, w, "TODAY RANGE")
    bar_h = 9 if room >= 30 else 6
    bar_y = y0 + (15 if show_title else 0) + (14 if (p["show_now"] and room >= 42) else 4)
    bar_y = min(bar_y, max(y0 + 2, h - bar_h - 10))
    lo_w = _fww(lo, "helvB10")
    hi_w = _fww(hi, "helvB10")
    bx0 = min(w // 3, lo_w + 8)
    bx1 = max(bx0 + 8, w - min(w // 3, hi_w + 8))
    if bx1 - bx0 >= 8:
        mx = bx0 + int(round((bx1 - bx0) * pct / 100.0))
        b.rect(bx0, bar_y, bx1 - bx0 + 1, bar_h, "none", "black")
        if mx > bx0:
            b.rect(bx0, bar_y, max(1, mx - bx0), bar_h, "black", "none")
        if p["show_now"] and room >= 42:
            tw = _fww(cur_txt, "helvB08")
            tx = max(0, min(w - tw, mx - tw // 2))
            _fwt(b, tx, bar_y - 12, max(8, tw + 2), _esc(cur_txt), "helvB08", "black")
            b.icon(max(0, mx - 4), max(0, bar_y - 10), 8, "tri_down", color="red")
    _fwt(b, 0, bar_y + bar_h, max(8, w // 3), lo, "helvB10", "black")
    _fwt(b, w - max(8, w // 3), bar_y + bar_h, max(8, w // 3), hi, "helvB10", "black", "right")


# ===========================================================================
# weather_metrics  湿度 / 风 / 紫外线 / 气压 / 日出日落指标
# ===========================================================================
_METRICS = [("rain", "RAIN CHANCE", "wx.rain_prob_12h"),
            ("humidity", "HUMIDITY", "wx.humidity"),
            ("wind", "WIND", "wx.wind"),
            ("uv", "UV", "wx.uv"),
            ("pressure", "PRESSURE", "wx.pressure"),
            ("daylight", "SUNRISE / SET", "wx.daylight")]


def _metric_items(p: dict) -> list[tuple[str, str, str]]:
    return [(lab, fid, key) for key, lab, fid in _METRICS if p.get(key)] or [("HUMIDITY", "wx.humidity", "humidity")]


@_register("weather_metrics", "天气指标", "天气",
           [("rows", "指标行"), ("grid", "两列网格")],
           (188, 128), (88, 40),
           [_rule_prop(),
            _pv("rain", "降雨概率", "bool", True, "内容"),
            _pv("humidity", "湿度", "bool", True, "内容"),
            _pv("wind", "风", "bool", True, "内容"),
            _pv("uv", "紫外线", "bool", True, "内容"),
            _pv("pressure", "气压", "bool", True, "内容"),
            _pv("daylight", "日出日落", "bool", True, "内容")])
def _weather_metrics(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    items = _metric_items(p)
    if v == "grid":
        top = b.head(p, "TODAY")
        room = h - top
        n = len(items)
        rows = -(-n // 2)
        if room < 8:
            b.tx(0, 0, w, "--", 10, False, "center", mid=top + max(1, room // 2))
            return
        cell_h = max(8, room // rows)
        cell_w = max(8, w // 2)
        wx = _wx(ctx)
        for i, (lab, fid, _key) in enumerate(items):
            cx = (i % 2) * cell_w
            cy = top + (i // 2) * cell_h
            rf = _resolve_field(ctx, fid)
            if fid == "wx.rain_prob_12h" and not (wx.get("hourly") or wx.get("daily")):
                rf = None
            col = "red" if (rf is not None and rf.is_alert) else "black"
            _fwt(b, cx, cy + 8, max(8, cell_w - 4), lab, "helvB08", "black")
            val = f"{{{fid}}}" if rf is not None else "--"
            size = 14 if cell_h >= 28 else 12
            b.tx(cx, cy + min(cell_h - 2, 8 + 8 + 12), max(8, cell_w - 4), val, size, True, "left", col)
        return
    top = b.head(p, "TODAY")
    room = h - top
    if room < 10:
        b.tx(0, 0, w, "--", 10, False, "center", mid=top + max(1, room // 2))
        return
    n = max(1, min(len(items), room // 14))
    pitch = room // n
    wx = _wx(ctx)
    for i, (lab, fid, _key) in enumerate(items[:n]):
        base = top + i * pitch + min(pitch, 22) - 5
        rf = _resolve_field(ctx, fid)
        if fid == "wx.rain_prob_12h" and not (wx.get("hourly") or wx.get("daily")):
            rf = None
        col = "red" if (rf is not None and rf.is_alert) else "black"
        val = f"{{{fid}}}" if rf is not None else "--"
        vw = min(max(8, w * 3 // 5), _fww(str(getattr(rf, "value", "--") or "--"), "helvB10") + 2)
        _fwt(b, 0, base, max(8, w - vw - 6), lab, "helvR08", "black")
        _fwt(b, w - vw, base, vw, val, "helvB10", col, "right")


# ===========================================================================
# weather_daily  逐日预报（固件 3 DAYS：星期 / 图标 / 高低温 / 降雨%）
# ===========================================================================
def _day_rows(ctx: dict, n_max: int) -> list[dict]:
    def iv(v):
        try:
            return int(round(float(v)))
        except (TypeError, ValueError):
            return None

    out = []
    for idx, d in enumerate(_wx_daily(ctx)[:n_max]):
        dt = None
        try:
            dt = date.fromisoformat(str(d.get("date") or "")[:10])
        except ValueError:
            pass
        hi = iv(d.get("tmax"))
        lo = iv(d.get("tmin"))
        out.append({
            "label": _WEEKDAYS_EN[dt.weekday()] if dt else "--",
            "code": iv(d.get("code")),
            "hi": hi if hi is not None else iv(d.get("tmax_c")),
            "lo": lo if lo is not None else iv(d.get("tmin_c")),
            "pop": iv(d.get("pop")),
        })
    return out


@_register("weather_daily", "逐日预报", "天气",
           [("rows", "逐日列表"), ("compact", "紧凑文字")],
           (184, 132), (88, 54),
           [_rule_prop(), _pv("days", "显示天数", "int", 3, "内容", min=1, max=5, step=1),
            _pv("show_rain", "显示降雨概率", "bool", True, "内容"),
            _pv("show_icon", "显示天气图标", "bool", True, "内容")])
def _weather_daily(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    rows = _day_rows(ctx, int(p["days"]))
    if v == "compact":
        top = b.head(p, f"{len(rows) or p['days']} DAYS")
        room = h - top
        if not rows:
            b.tx(0, top + 12, w, "--", 12, False)
            return
        n = len(rows)
        pitch = max(10, room // n)
        for i, d in enumerate(rows):
            base = top + i * pitch + min(12, pitch) - 2
            _fwt(b, 0, base, max(8, w // 4), d["label"], "helvB08", "black")
            hi = f"{d['hi']}°" if isinstance(d["hi"], int) else "--"
            lo = f"{d['lo']}°" if isinstance(d["lo"], int) else "--"
            _fwt(b, w // 4, base, max(8, w // 2), f"{hi}/{lo}", "helvB10", "black")
            if p["show_rain"]:
                pop = f"{d['pop']}%" if isinstance(d["pop"], int) else "--"
                alert = isinstance(d["pop"], int) and d["pop"] >= 60
                _fwt(b, w - max(8, w // 4), base, max(8, w // 4), pop, "helvB10",
                     "red" if alert else "black", "right")
        return
    # rows
    top = b.head(p, f"{len(rows) or p['days']} DAYS", "HI / LO · RAIN" if p["show_rain"] else "HI / LO")
    room = h - top
    if not rows:
        b.tx(0, top + 12, w, "--", 12, False)
        return
    n = len(rows)
    pitch = max(10, room // n)
    icon_s = min(28, max(10, pitch - 6), max(10, w // 5))
    name_w = min(52, max(28, w * 27 // 100))
    for i, d in enumerate(rows):
        ry = top + i * pitch
        anchor = ry + min(pitch // 2 + 2, pitch - 4)
        base = anchor + 5
        _fwt(b, 0, base, max(8, name_w - 2), d["label"], "helvB12", "black")
        x = name_w
        if p["show_icon"] and d.get("code") is not None:
            b.icon(x, max(ry, anchor - icon_s // 2), icon_s, _wx_icon_name(d["code"]), color="black", accent="black")
            x += icon_s + 4
        hi = f"{d['hi']}°" if isinstance(d["hi"], int) else "--"
        lo = f"{d['lo']}°" if isinstance(d["lo"], int) else "--"
        rain_w = 0
        if p["show_rain"]:
            pop = f"{d['pop']}%" if isinstance(d["pop"], int) else "--"
            rain_w = max(18, _fww(pop, "helvB10") + 12)
            alert = isinstance(d["pop"], int) and d["pop"] >= 60
            _fwt(b, w - rain_w + 10, base, max(8, rain_w - 10), pop, "helvB10",
                 "red" if alert else "black", "right")
            b.icon(max(x, w - rain_w), max(ry, anchor - 5), 10, "drop", color="red" if alert else "black",
                   accent="red" if alert else "black")
        avail = w - x - rain_w - 4
        hi_w = _fww(hi, "helvB10")
        lo_w = _fww(lo, "helvR10")
        total = hi_w + lo_w + 11
        if avail >= total:
            _fwt(b, x, base, hi_w + 1, hi, "helvB10", "black")
            _fwt(b, x + hi_w + 2, base, 8, "/", "helvR10", "black")
            _fwt(b, x + hi_w + 9, base, lo_w + 1, lo, "helvR10", "black")
        elif avail >= 12:
            _fwt(b, x, base, avail, f"{hi}/{lo}", "helvB10", "black")
        if i < n - 1:
            b.hline(0, ry + pitch - 1, w, "black", "dither")


# ===========================================================================
# todo
# ===========================================================================
@_register("todo", "待办", "效率",
           [("list", "清单"), ("ring", "完成度环 + 首条待办")],
           (188, 112), (88, 32),
           [_rule_prop(), _pv("max_items", "最多条数", "int", 5, "内容", min=1, max=8, step=1)])
def _todo(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    if v == "ring":
        y0 = 5 if p["rule"] else 0
        if p["rule"]:
            b.hline(0, 0, w)
        room = h - y0
        D = max(28, min(room, w * 38 // 100, 72))
        top = y0 + max(0, (room - D) // 2)
        thick = 6 if D >= 56 else (5 if D >= 40 else 3)
        b.ring(0, top, D, "todo.done_pct", None, "{todo.done_pct|pct}%" if D >= 48 else "{todo.done_pct|pct}",
               16 if D >= 64 else (14 if D >= 52 else 12), thick, "black")
        x0 = D + 12
        wr = max(8, w - x0)
        alert = _fmt_alert(ctx, "todo.next_item")
        small = D < 44
        if not small:
            b.lab(x0, top + 8, wr, "NEXT")
        ty = top + (0 if small else 8 + 8)
        sub_h = 12 + 4 if room >= 56 else 0
        b.para(x0, ty, wr, max(14, top + D - ty - sub_h), "{todo.next_item}", 12 if small else 14, False,
               "red" if alert else "black", "middle" if small else "top")
        if sub_h:
            b.tx(x0, top + D - 2, wr, "{todo.counts|sub}", 12, False)
        return
    if h < 44:
        y0 = 5 if p["rule"] else 0
        if p["rule"]:
            b.hline(0, 0, w)
        b.list_(0, y0, w, h - y0, "todo", 1, 12, 18, "auto", False, False)
        return
    top = b.head(p, "TODO", "{todo.done_pct|pct}% DONE")
    n = max(1, min(p["max_items"], (h - top) // 18))
    b.list_(0, top, w, min(h - top, n * 18), "todo", n, 12, 18, "auto", False, False)


# ===========================================================================
# activity  热力图 / 15 日趋势
# ===========================================================================
@_register("activity", "活跃度", "用量",
           [("heat", "活跃热力图"), ("trend", "15 日趋势柱")],
           (184, 92), (80, 40),
           [_rule_prop()])
def _activity(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    if v == "trend":
        top = b.head(p, "15D TREND", "PEAK {tm.peak_day}")
        b.chart(0, top, w, h - top, "tm.trend_15d", "bars", "black", "ends", True, True)
        return
    top = b.head(p, "ACTIVITY", "PEAK {tm.peak_day}")
    room = h - top
    cols = 10
    try:
        import studio_render as sr
        heat = ctx.get("heat") if isinstance(ctx.get("heat"), dict) else {}
        start, vals = sr._heat_levels(heat)  # noqa: SLF001
        if vals:
            off = (start.weekday() + 1) % 7 if start else 0
            total = (off + len(vals) + 6) // 7
            cols = max(1, total - sr._heat_trim(vals, off))  # noqa: SLF001
    except Exception:  # noqa: BLE001
        pass
    s = max(3, min(room // 7, 14, w // cols))
    gw = min(w, cols * s)
    b.chart(0, top, gw, min(room, 7 * s), "tm.heat", "heat", "black", "none", False, True)
    sx = gw + 14
    if w - sx >= 44:
        sw = w - sx
        b.lab(sx, top + 8, sw, "STREAK")
        size = _pick(min(room - 18, 34), (32, 28, 24, 20, 16), False)
        rf = _resolve_field(ctx, "streak.current")
        num = re.search(r"\d+", rf.value) if rf is not None else None
        b.tx(sx, top + 8 + 6 + _ink(size), sw, num.group(0) if num else "--", size, True)
        b.lab(sx, top + 8 + 6 + _ink(size) + 8 + 4, sw, "DAYS")


# ===========================================================================
# models  模型排行
# ===========================================================================
def _models_mode(ctx: dict, p: dict) -> tuple[str, str]:
    """(metric, window)：metric "follow" / 缺省 = 跟随仪表盘设置（ctx["dash_opts"]）；"speed" 用组件自己的窗口。"""
    metric = p.get("metric") or "follow"
    if metric == "follow":
        try:
            import studio_data
            o = studio_data.dash_opts_of(ctx)
        except Exception:  # noqa: BLE001
            o = {"models_view": "share", "speed_window": "today"}
        return ("speed" if o["models_view"] == "speed" else "share"), o["speed_window"]
    win = p.get("window")
    return ("speed" if metric == "speed" else "share"), (win if win in _SPEED_WIN_TAG else "today")


def _model_rows(ctx: dict, p: dict | None = None) -> list[dict]:
    """模型行。行和顺序永远跟「占比」一致；speed 时右侧数字换成该模型在 tokscale 里的平均速率（没有记录 "—"）。

    每行：name、pct（条长，0..100）、tok（紧凑排行中间列 / 文字排行右侧）、right（占比条右侧）、
    big（主力模型大字）、unit（紧凑排行最后一列）。"""
    p = p or {}
    metric, win = _models_mode(ctx, p)
    rf = _resolve_field(ctx, "tm.models_series")
    share = []
    for pt in (rf.series if rf is not None else []) or []:
        if isinstance(pt, dict):
            share.append(pt)
    if metric == "speed":
        try:
            from model_speed import fmt_tps, match_speed
        except Exception:  # noqa: BLE001
            return []
        try:
            import studio_data
            _, srows = studio_data.tp_window_rows(ctx, win)
        except Exception:  # noqa: BLE001
            srows = []
        vals = [match_speed(srows, str(pt.get("label") or "")) for pt in share]
        mx = max((v for v in vals if v), default=0.0) or 1.0
        rows = []
        for pt, tps in zip(share, vals):
            v = "—" if tps is None else fmt_tps(tps)
            rows.append({"name": str(pt.get("label") or ""), "pct": (tps or 0.0) / mx * 100.0, "tok": v,
                         "right": f"{v} tok/s", "big": v, "big_unit": "TOK/S", "unit": "tok/s"})
        return rows
    rows = []
    for pt in share:
        sub = str(pt.get("sub") or "")
        tok = sub.split(" (")[0] if sub else ""
        try:
            pct = float(pt.get("value") or 0)
        except (TypeError, ValueError):
            pct = 0.0
        ptxt = f"{int(round(pct))}%"
        rows.append({"name": str(pt.get("label") or ""), "pct": pct, "tok": tok, "right": ptxt,
                     "big": ptxt, "big_unit": (tok + " TOKENS") if tok else "", "unit": ptxt})
    return rows


_SPEED_WIN_TAG = {"today": "TODAY", "week": "7D", "month": "MONTH", "all": "ALL"}


def _models_title(p: dict, ctx: dict | None = None) -> str:
    metric, win = _models_mode(ctx or {}, p)
    if metric == "speed":
        return "SPEED " + _SPEED_WIN_TAG.get(win, "")
    return "MODELS"


def _fw_text(b: _B, x: int, y: int, w: int, text: str, font: str, align: str = "left") -> None:
    """固件字体的文字元素（y 为文字框顶，基线 = y + asc；框高 10 够 8 号字带上/下伸部）。"""
    b._add("text", x, y, max(4, w), 10, {
        "text": text, "size": 10, "bold": False, "color": "black", "align": align,
        "valign": "top", "fit": "clip", "wrap": False, "upper": False, "font": font})


def _models_dense(b: _B, p: dict, ctx: dict) -> None:
    """固件 MODELS 面板的紧凑排版（helv 8 号、11px 行距）：组件高度决定能放几行，宽度决定列位。"""
    w, h = b.w, b.h
    rows = _model_rows(ctx, p)
    title = _models_title(p, ctx)
    try:
        import u8g2_font as u8
        fr, fb = u8.get("helvR08"), u8.get("helvB08")
    except Exception:  # noqa: BLE001
        fr = fb = None
    if fr is None or fb is None or not u8.available():  # 固件字体不可用：退回系统字体排版
        _models(b, {**p, "variant": "list"}, ctx)
        return
    if p.get("rule", True):
        b.hline(0, 0, w)
    _fw_text(b, 0, 3, u8.fw_width(fb, title) + 1, title, "helvB08")
    first, pitch = 23, 11
    room = max(1, (h - first - 2) // pitch + 1)
    n = max(0, min(p["max_rows"] or room, len(rows), room))   # max_rows=0：按高度填满
    if not rows or n == 0:
        if h >= first + 8:
            _fw_text(b, 0, first - 8, w, "--", "helvR08")
        return
    # 逐像素照搬固件 drawModels：COL_R1 = 宽 - 1；p.right(f, xr, s) 画在 xr - width(s)；width 为 getUTF8Width 口径
    r1 = w - 1
    speed = _models_mode(ctx, p)[0] == "speed"
    tok_r = r1 - u8.fw_width(fr, "tok/s" if speed else "100%") - 5   # 固件：占比视图按 "100%"、速率视图按 "tok/s"
    for i, r in enumerate(rows[:n]):
        y = first - 8 + i * pitch
        tok = (r["tok"] or "--").replace("—", "--")   # 固件字体没有破折号
        pct = r["unit"]
        tok_w = u8.fw_width(fb, tok)
        pct_w = u8.fw_width(fr, pct)
        name = r["name"] or "--"
        if len(name) > 24:                          # 固件 setModelName：超过 24 字先截成 23 字 + ~
            name = name[:23] + "~"
        name_w = max(8, tok_r - tok_w - 4)
        if u8.fw_width(fr, name) > name_w:        # 和固件一样：放不下就截断并以 ~ 结尾
            while len(name) > 1:
                name = name[:-1]
                cand = name + "~"
                if u8.fw_width(fr, cand) <= name_w:
                    name = cand
                    break
        _fw_text(b, 0, y, name_w, _esc(name), "helvR08")
        _fw_text(b, tok_r - tok_w, y, u8.text_width(fb, tok) + 2, _esc(tok), "helvB08")
        if pct:
            _fw_text(b, r1 - pct_w, y, u8.text_width(fr, pct) + 2, pct, "helvR08")


@_register("models", "模型排行", "用量",
           [("bars", "占比条"), ("list", "文字排行"), ("top1", "主力模型"), ("dense", "紧凑排行")],
           (184, 84), (88, 32),
           [_rule_prop(),
            _pv("metric", "数据", "choice", "follow", "内容",
                options=[("follow", "跟随仪表盘设置"), ("share", "占比"), ("speed", "平均生成速率 (tok/s)")]),
            _pv("window", "速率统计", "choice", "today", "内容",
                options=[("today", "今日均速"), ("week", "近 7 天均速"), ("month", "本月均速"),
                         ("all", "全部均速")], when={"key": "metric", "in": ["speed"]}),
            _pv("max_rows", "最多行数 (0=按高度填满)", "int", 0, "内容", min=0, max=20, step=1)])
def _models(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    rows = _model_rows(ctx, p)
    if v == "dense":
        _models_dense(b, p, ctx)
        return
    top = b.head(p, _models_title(p, ctx))
    if not rows:
        b.tx(0, top + 12, w, "--", 12, False)
        return
    if v == "top1":
        r = rows[0]
        room = h - top
        nsz = _pick(room - 12 - 12, (24, 20, 16, 14, 12), False)
        b.tx(0, top + _ink(nsz), w, r["name"], nsz, True)
        psz = _pick(room - _ink(nsz) - 12, (40, 32, 28, 24, 20, 16, 12), False)
        base = top + _ink(nsz) + 10 + _ink(psz)
        pw = b.tx(0, base, w // 2, r["big"], psz, True)
        if r["big_unit"]:
            b.tx(pw + 10, base, max(8, w - pw - 10), r["big_unit"], 10, False, upper=True)
        return
    if v == "list":
        rh = 18
        n = max(1, min(p["max_rows"] or 99, len(rows), (h - top) // rh))
        for i, r in enumerate(rows[:n]):
            base = top + i * rh + 11
            pw = b.txr(w, base, w // 2, r["tok"] or r["right"], 12, True)
            b.tx(0, base, max(8, w - pw - 8), r["name"], 12, False)
        return
    rh_min = 22
    n = max(1, min(p["max_rows"] or 99, len(rows), (h - top) // rh_min))
    rh = min(32, (h - top) // n)
    mx = max((r["pct"] for r in rows[:n]), default=1.0) or 1.0
    for i, r in enumerate(rows[:n]):
        ry = top + i * rh
        base = ry + 10
        pw = b.txr(w, base, w // 2, r["right"], 12, True)
        b.tx(0, base, max(8, w - pw - 8), r["name"], 12, False)
        b.bar(0, base + 5, w, 5 if rh >= 22 else 4, "", r["pct"] / mx * 100.0, "black", "line")


# ===========================================================================
# clock_date
# ===========================================================================
_MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
_WEEKDAYS = ["MONDAY", "TUESDAY", "WEDNESDAY", "THURSDAY", "FRIDAY", "SATURDAY", "SUNDAY"]


def _now(ctx: dict):
    from datetime import datetime
    n = ctx.get("now") if isinstance(ctx, dict) else None
    return n if hasattr(n, "year") and hasattr(n, "isocalendar") else datetime.now()


@_register("clock_date", "日期 / 倒数", "时间",
           [("date", "大日期"), ("time", "大时间"), ("line", "一行"),
            ("days", "倒数日"), ("slogan", "标语"), ("both", "倒数 + 标语")],
           (120, 72), (56, 24),
           [_rule_prop(),
            _pv("title", "标题（空=用倒数日名称）", "text", "", "内容",
                when={"key": "variant", "in": ["days", "both"]}),
            _pv("text", "标语（空=用自定义标语字段）", "text", "", "内容", multiline=True, template=True,
                when={"key": "variant", "in": ["slogan", "both"]})])
def _clock_date(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    now = _now(ctx)
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    if v in ("days", "slogan", "both"):
        _countdown_body(b, p, ctx, y0, room)
        return
    if v == "line":
        mid = y0 + room // 2
        cw = b.txr(w, 0, w // 2 if w >= 100 else w, "{time.clock}", 16 if room >= 16 else 12, True, mid=mid)
        if w >= 100:
            b.tx(0, 0, max(8, w - cw - 8), "{time.date_week}", 12, True, mid=mid)
        return
    if v == "time":
        foot = room >= 44
        size = _pick(room - (21 if foot else 0), (56, 48, 40, 32, 28, 24, 20), False)
        b.tx(0, y0 + _ink(size), w, "{time.clock}", size, True)
        if foot:
            fb = h - 3
            ww = b.txr(w, fb, w // 2, f"W{now.isocalendar()[1]:02d}", 10, True)
            b.tx(0, fb, max(8, w - ww - 8), "{time.date_week}", 12, False)
        return
    # date
    foot = room >= 48
    size = _pick(room - (21 if foot else 0), (56, 48, 40, 32, 28, 24, 20), False)
    day = f"{now.day:02d}"
    dw = b.tx(0, y0 + _ink(size), w, day, size, True)
    mx = dw + 10
    if w - mx >= 36:
        b.tx(mx, y0 + 11, w - mx, _MONTHS[now.month - 1], 16, True)
        b.tx(mx, y0 + _ink(size), w - mx, str(now.year), 10, False)
    if foot:
        fb = h - 3
        cw = b.txr(w, fb, w // 2, "{time.weekday}", 12, True)
        b.tx(0, fb, max(8, w - cw - 8), _WEEKDAYS[now.weekday()], 10, True)


# ===========================================================================
# status_bar
# ===========================================================================
@_register("status_bar", "底部状态栏", "状态",
           [("line", "细线"), ("solid", "反白条")],
           (384, 20), (120, 14),
           [])
def _status_bar(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    solid = v == "solid"
    fg = "white" if solid else "black"
    if solid:
        b.rect(0, 0, w, h, "black", "none")
    else:
        b.hline(0, 0, w)
    mid = (h + (0 if solid else 1)) // 2
    pad = 4 if solid else 0
    # 右侧：连接状态、电量
    x = w - pad
    if w >= 200:
        link_alert = _fmt_alert(ctx, "hw.link_status")
        lw = b.txr(w - pad, 0, min(110, w // 3), "{hw.link_status}", 12, False,
                   ("red" if link_alert else fg), mid=mid)
        dot = 5
        b.rect(w - pad - lw - 6 - dot, mid - dot // 2, dot, dot, "white" if solid else ("red" if link_alert else "black"))
        x = w - pad - lw - 6 - dot - 12
    isz = max(12, min(16, h - 4))
    if w >= 140:
        pw = b.txr(x, 0, 40, "{hw.mouse_pct|pct}%", 12, True, fg, mid=mid)
        b.icon(x - pw - 4 - isz, mid - isz // 2, isz, "battery", "hw.mouse_pct", fg, "red")
        x = x - pw - 4 - isz - 12
    # 左侧：日期、同步时间
    dwid = b.tx(pad, 0, max(8, (w // 3) if w >= 200 else w - pad * 2), "{time.date_week}", 12, True, "left", fg, mid=mid)
    sx = pad + dwid + 16
    if x - sx >= 60:
        lw2 = b.measure("SYNC", 10, True) + 2
        b.tx(sx, 0, lw2, "SYNC", 10, True, "left", fg, mid=mid)
        b.tx(sx + lw2 + 6, 0, max(8, x - sx - lw2 - 6), "{time.clock}", 12, True, "left", fg, mid=mid)


# ===========================================================================
# 倒数日 / 标语（原 countdown，现为 clock_date 的 days / slogan / both 样式）
# ===========================================================================
def _countdown_body(b: _B, p: dict, ctx: dict, y0: int, room: int) -> None:
    v, w, h = p["variant"], b.w, b.h
    slogan = p["text"].strip() or "{custom.text}"
    title = p["title"].strip() or "{custom.countdown|label}"
    if v == "slogan":
        b.lab(0, y0 + 8, w, "MEMO")
        top = y0 + 8 + 7
        b.para(0, top, w, max(4, h - top), slogan, 32, True, "black", "top")
        return
    rf = _resolve_field(ctx, "custom.countdown")
    val = rf.value if rf is not None else "--"
    m = re.search(r"\d+", val or "")
    big = m.group(0) if m else (val or "--")
    # 标题
    tw = b.tx(0, y0 + 12, w, title, 12, True)
    both = v == "both"
    if both:
        n_foot = 0
        slog_h = max(0, min(h - y0 - 12 - 4 - 28 - 6, 40))
        show_slogan = slog_h >= 14
    else:
        show_slogan = False
        slog_h = 0
    foot = (not both) and room >= 52
    avail = room - 12 - 6 - (14 if foot else 0) - (slog_h + 6 if show_slogan else 0)
    size = _pick(avail, (56, 48, 40, 32, 28, 24, 20), False)
    base = y0 + 12 + 6 + _ink(size)
    nw = b.tx(0, base, max(8, w - 36), big, size, True)
    if m:
        b.lab(nw + 6, base, max(8, w - nw - 6), "DAYS")
    if foot:
        b.tx(0, h - 1, w, "{custom.countdown|sub}", 12, False)
    if show_slogan:
        b.para(0, base + 8, w, h - base - 8, slogan, 14, False, "black", "top")


# ===========================================================================
# life_progress  今日 / 本周 / 本月 / 今年
# ===========================================================================
_LIFE = [("day", "TODAY", "time.day_pct"), ("week", "WEEK", "time.week_pct"),
         ("month", "MONTH", "time.month_pct"), ("year", "YEAR", "time.year_pct")]


@_register("life_progress", "时间进度", "时间",
           [("bars", "进度条组"), ("inline", "紧凑行"), ("rings", "迷你圆环")],
           (188, 92), (88, 28),
           [_rule_prop(),
            _pv("day", "今日", "bool", True, "内容"), _pv("week", "本周", "bool", True, "内容"),
            _pv("month", "本月", "bool", False, "内容"), _pv("year", "今年", "bool", True, "内容")])
def _life_progress(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    items = [(lab, fid) for k, lab, fid in _LIFE if p.get(k)] or [(_LIFE[0][1], _LIFE[0][2])]
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    n = len(items)
    if v == "rings":
        gap = 8
        cell = (w - gap * (n - 1)) // n
        d = max(24, min(cell, room - 14, 64))
        thick = 6 if d >= 56 else (5 if d >= 40 else 3)
        for i, (lab, fid) in enumerate(items):
            cx = i * (cell + gap)
            rx = cx + (cell - d) // 2
            b.ring(rx, y0, d, fid, None, f"{{{fid}|pct}}%" if d >= 44 else f"{{{fid}|pct}}",
                   14 if d >= 56 else 12, thick, "black")
            b.tx(cx, y0 + d + 4 + 8, cell, lab, 10, True, "center", upper=True)
        return
    if v == "inline":
        rh = max(16, min(24, room // n))
        for i, (lab, fid) in enumerate(items):
            mid = y0 + i * rh + rh // 2
            lw = 44 if w >= 120 else 38
            b.tx(0, 0, lw, lab, 10, True, "left", upper=True, mid=mid)
            pw = b.txr(w, 0, 34, "{" + fid + "|pct}%", 12, True, mid=mid)
            bx = lw + 4
            b.bar(bx, mid - 3, max(8, w - bx - 34 - 8), 6, fid, None, "black", "line")
        return
    rh = max(24, min(40, room // n))
    for i, (lab, fid) in enumerate(items):
        ry = y0 + i * rh
        base = ry + 11
        pw = b.txr(w, base, w // 2, "{" + fid + "|pct}%", 16, True)
        b.lab(0, base, max(8, w - pw - 8), lab)
        b.bar(0, base + 6, w, 6, fid, None, "black", "line")


# ===========================================================================
# pace  最紧配速预警
# ===========================================================================
@_register("pace", "配速预警", "用量",
           [("big", "大数字"), ("line", "一行")],
           (188, 88), (88, 24),
           [_rule_prop()])
def _pace(b: _B, p: dict, ctx: dict) -> None:
    v, w, h = p["variant"], b.w, b.h
    alert = _fmt_alert(ctx, "pace.worst")
    col = "red" if alert else "black"
    y0 = 5 if p["rule"] else 0
    if p["rule"]:
        b.hline(0, 0, w)
    room = h - y0
    if v == "line" or room < 34:
        mid = y0 + room // 2
        lw = b.lab(0, mid + 4, 40, "PACE")
        vw = b.tx(lw + 8, 0, 56, "{pace.worst}", 16 if room >= 16 else 12, True, "left", col, mid=mid)
        rest = w - lw - 8 - vw - 8
        if rest >= 30:
            b.tx(lw + 8 + vw + 8, 0, rest, "{pace.worst|sub}", 12, False, mid=mid)
        return
    b.lab(0, y0 + 8, w, "PACE")
    top = y0 + 8 + 7
    sub_lines = 2 if room >= 80 else 1
    sub_h = (12 + 18 * (sub_lines - 1)) + 6
    bar_h = 14
    size = _pick(room - 8 - 7 - sub_h - bar_h, (48, 40, 32, 28, 24, 20, 16), False)
    base = top + _ink(size)
    b.tx(0, base, max(8, w // 2), "{pace.worst}", size, True, "left", col)
    y = base + 8
    b.bar(0, y, w, 6, "pace.worst", None, "auto", "line")
    b.vline(w // 2, y - 3, 12)
    b.para(0, y + 6 + 6, w, max(14, h - (y + 12)), "{pace.worst|sub}", 12, False, "black", "top")


# ===========================================================================
# 公开接口
# ===========================================================================
_CATEGORY_ORDER = ["通用", "用量", "天气", "时间", "效率", "状态"]


def component_choices() -> list[tuple[str, str, str]]:
    out = [(k, v["label"], v["category"]) for k, v in COMPONENTS.items()]
    out.sort(key=lambda t: (_CATEGORY_ORDER.index(t[2]) if t[2] in _CATEGORY_ORDER else 99,))
    return out


def _variant_item(kind: str) -> dict:
    spec = COMPONENTS[kind]
    return _pv("variant", "样式", "choice", spec["variants"][0][0], "样式", options=list(spec["variants"]))


def component_prop_schema(kind: str) -> list[dict]:
    """属性描述（variant 选择 + 该组件参数），格式同 studio_model.PROP_SCHEMA。"""
    if kind not in COMPONENTS:
        return []
    return [_variant_item(kind)] + [dict(x) for x in COMPONENTS[kind]["props"]]


def component_default_props(kind: str, variant: str | None = None) -> dict:
    if kind not in COMPONENTS:
        return {"kind": str(kind or ""), "variant": ""}
    ids = [v[0] for v in COMPONENTS[kind]["variants"]]
    out: dict[str, Any] = {"kind": kind, "variant": variant if variant in ids else ids[0]}
    for it in COMPONENTS[kind]["props"]:
        out[it["key"]] = it["default"]
    return out


def _norm_item(item: dict, raw: Any) -> Any:
    kind, default = item["kind"], item["default"]
    if kind == "bool":
        return raw if isinstance(raw, bool) else default
    if kind == "int":
        return coerce.clamp_int(raw, item["min"], item["max"], default)
    if kind == "choice":
        for o in item.get("options", []):
            if raw == o[0] and type(raw) is type(o[0]):
                return o[0]
        return default
    if kind == "field":
        return raw.strip()[:200] if isinstance(raw, str) else default
    if kind == "text":
        if isinstance(raw, str):
            return raw[:200]
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return str(raw)
        return default
    return default


def normalize_component_props(props: Any) -> dict:
    """任意输入 → 合法 props：未知 kind 原样保留（kind 变成字符串），已知 kind 校验每个参数。"""
    src = props if isinstance(props, dict) else {}
    kind = src.get("kind")
    if not isinstance(kind, str):
        kind = ""
    if kind not in COMPONENTS:
        out = dict(src)
        out["kind"] = kind
        if not isinstance(out.get("variant"), str):
            out["variant"] = ""
        return out
    spec = COMPONENTS[kind]
    ids = [v[0] for v in spec["variants"]]
    out = {"kind": kind, "variant": src.get("variant") if src.get("variant") in ids else ids[0]}
    for it in spec["props"]:
        k = it["key"]
        out[k] = _norm_item(it, src[k]) if k in src else it["default"]
    return out


def expand_component(el: dict, ctx: dict) -> list[dict]:
    """把 component 元素展开成绝对坐标的基础元素列表（全部落在 el 的框内）。未知 kind 抛 ValueError。"""
    if not isinstance(el, dict):
        raise TypeError("element must be a dict")
    props = normalize_component_props(el.get("props"))
    kind = props.get("kind")
    if kind not in _IMPL:
        raise ValueError(f"unknown component kind: {kind!r}")
    b = _B(el, ctx if isinstance(ctx, dict) else {})
    _IMPL[kind](b, props, b.ctx)
    return b.out


# ===========================================================================
# 全局数据设置映射（侧栏「画布」页按所选画布的内容显示哪些设置行）
# ===========================================================================
# 设置键 = 仪表页 / 侧栏共用的 v2.* 选项：primary 主显示、models_view 模型面板、speed_window 速率窗口、
# quota_providers 额度厂商、calendar 活动显示为日历。以后新组件 / 新字段在这里声明自己用到哪些即可，UI 不用改。
SETTING_KEYS: tuple[str, ...] = ("primary", "models_view", "speed_window", "quota_providers", "calendar")


def _models_settings(p: dict) -> frozenset[str]:
    # metric 缺省 / "follow" 才跟随全局；写死 share / speed 的用组件自己的窗口，不需要全局项
    return frozenset({"models_view", "speed_window"}) if (p.get("metric") or "follow") == "follow" else frozenset()


# 组件 kind -> 设置键集合，或 (props -> 集合) 的函数
COMPONENT_SETTINGS: dict[str, Any] = {
    "models": _models_settings,
    "token_total": frozenset({"primary"}),
    "quota_list": frozenset({"quota_providers"}),
    "activity": frozenset({"calendar"}),
}

# 经典面板 panel -> 设置键集合
CLASSIC_SETTINGS: dict[str, frozenset[str]] = {
    "tokens": frozenset({"primary"}),
    "quota": frozenset({"quota_providers"}),
    "activity": frozenset({"calendar"}),
    "models": frozenset({"models_view", "speed_window"}),
    "full": frozenset({"primary", "calendar", "quota_providers", "models_view", "speed_window"}),
}

# 数据字段（精确 id 或以 "." 结尾的前缀）-> 设置键集合；字段出现在 text 模板 {field|修饰}、
# bar/ring/chart 的 field / field2、metric 组件的 field 里都算
FIELD_SETTINGS: dict[str, frozenset[str]] = {
    "tm.primary_full": frozenset({"primary"}),
    "tm.primary_cost": frozenset({"primary"}),
    "tm.primary_label": frozenset({"primary"}),
    "tm.today_full": frozenset({"primary"}),
    "tm.total_short": frozenset({"primary"}),
    "tm.alt_short": frozenset({"primary"}),
    "tm.alt_label": frozenset({"primary"}),
    "cache.": frozenset({"primary"}),
    "roi.multiplier": frozenset({"primary"}),
    "tm.heat": frozenset({"calendar"}),
}

_TPL_FIELD_RE = re.compile(r"\{([^{}|]+)(?:\|[^{}]*)?\}")


def field_settings(fid: Any) -> frozenset[str]:
    """单个数据字段 id 需要的全局设置键。"""
    if not isinstance(fid, str) or not fid:
        return frozenset()
    out: set[str] = set()
    for key, need in FIELD_SETTINGS.items():
        if fid == key or (key.endswith(".") and fid.startswith(key)):
            out |= need
    return frozenset(out)


def element_settings(el: Any) -> frozenset[str]:
    """一个（未展开的）元素需要的全局设置键：component 看 kind，classic 看 panel，其余看绑定的字段。"""
    if not isinstance(el, dict):
        return frozenset()
    props = el.get("props") if isinstance(el.get("props"), dict) else {}
    typ = el.get("type")
    out: set[str] = set()
    if typ == "component":
        need = COMPONENT_SETTINGS.get(props.get("kind"))
        if callable(need):
            need = need(props)
        out |= set(need or ())
    elif typ == "classic":
        out |= CLASSIC_SETTINGS.get(props.get("panel"), frozenset())
    for key in ("field", "field2"):
        out |= field_settings(props.get(key))
    tpl = props.get("text")
    if typ == "text" and isinstance(tpl, str):
        for m in _TPL_FIELD_RE.finditer(tpl.replace("{{", "").replace("}}", "")):
            out |= field_settings(m.group(1).strip())
    return frozenset(out)


def needed_settings(elements: Any) -> frozenset[str]:
    """推送布局的元素列表 -> 需要显示的全局设置键集合（SETTING_KEYS 的子集）。"""
    out: set[str] = set()
    for el in elements if isinstance(elements, (list, tuple)) else ():
        out |= element_settings(el)
    return frozenset(k for k in out if k in SETTING_KEYS)
