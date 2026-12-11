"""数据明细页的纯排版：页顶周期胶囊 + 7 个板块（模型、额度、工具、项目、会话、设备、趋势）。

数据来自 detail_data.build_detail()（DetailData），数字格式一律用 tm_format（移植自 Token Monitor）。
每个板块的画法对照 Token Monitor（下称 TM）的 dashboard：
- 模型 / 工具：Attribution 卡的行（dashboard.js renderBreakdown，dashboard.css .dash-bd-row），每组最多 6 行；
  点开一行列出 输入（缓存命中）/ 输入（缓存未命中）/ 输出（app.js renderToolDetailAccordion）。
- 额度：Limits 卡（dashboard.js renderQuotas，styles.css .home-limit-*），windowMinutes 画时间进度刻度。
- 项目：Work panel · Workspaces（dashboard.js 2272-2358），最多 12 行。
- 会话：Work panel · Sessions（renderSessionRowsHtml），最多 12 行。
- 设备：Work panel · Devices（dashboard.js 2237-2268）。
- 趋势：Trends 页（renderTrends + usageCharts.dailyBarsChart / candleChart）+ 每日明细（renderDailyLedger）。

全部是纯函数（文字测量注入，不依赖任何界面库）：build_card(sid, section, ctx) -> Ops（画图指令 + 点击区）。
Qt 的 qt/detail.py 用 QPainter 画这些 Ops。

对外（Qt / 测试）：
    normalize_period / normalize_layout / normalize_trend   # config 与周期 / 趋势选项
    make_palette(colors)                                    # 设计 token -> 明细页配色
    build_card(sid, section, ctx) -> Ops                    # 一张板块卡片的画图指令 + 点击区
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable

import detail_data
import tm_colors
import tm_format
import tm_format

# ---------------------------------------------------------------- 常量

SECTION_IDS: tuple[str, ...] = ("models", "quota", "tools", "projects", "sessions", "devices", "trend")
SECTION_TITLES = {"models": "模型", "quota": "额度", "tools": "工具", "projects": "项目",
                  "sessions": "会话", "devices": "设备", "trend": "趋势"}
PERIODS: tuple[str, ...] = detail_data.PERIODS
PERIOD_LABELS = detail_data.PERIOD_LABELS
DEFAULT_PERIOD = "today"
_PERIOD_ALIASES = {"allTime": "all", "alltime": "all", "last7": "7d", "last30": "30d"}

ATTR_ROWS = 6        # TM renderBreakdown：每组 slice(0, 6)
WORK_ROWS = 12       # TM 会话 / 工作区 slice(0, 12)
DETAIL_ROWS = 8      # 展开后的子行（TM drawer 的模型子行 slice(0, 8)）
LEDGER_PAGE = 60     # TM 每日明细每页 60 行
QUOTA_ACCOUNTS = 24  # TM homeLimitAccounts limit=24

TREND_DEFAULTS = {"mode": "bars", "metric": "tokens", "stack": "client"}
TREND_CHOICES = {"mode": (("bars", "柱状图"), ("kline", "K 线")),
                 "metric": (("tokens", "Tokens"), ("cost", "成本")),
                 "stack": (("client", "按工具"), ("model", "按模型"))}

EMPTY_TEXT = {"zero": "本周期暂无使用", "unsupported": "该周期不提供此明细", "unavailable": "暂无数据"}
ELLIPSIS = "…"

Measure = Callable[[str, str], float]


def normalize_period(value: Any) -> str:
    key = str(value or "")
    key = _PERIOD_ALIASES.get(key, key)
    return key if key in PERIODS else DEFAULT_PERIOD


def normalize_layout(order: Any, hidden: Any = None) -> tuple[list[str], list[str]]:
    """config 里的顺序 / 隐藏 -> (完整顺序, 隐藏列表)：去重、丢掉不认识的 id（含旧版表格 id）、缺的按默认顺序补在后面。"""
    seq = order if isinstance(order, (list, tuple)) else []
    ids = [i for i in dict.fromkeys(str(x) for x in seq) if i in SECTION_IDS]
    ids += [i for i in SECTION_IDS if i not in ids]
    hid_src = hidden if isinstance(hidden, (list, tuple, set)) else []
    hid = {str(x) for x in hid_src} & set(SECTION_IDS)
    return ids, [i for i in ids if i in hid]


def normalize_trend(opts: Any) -> dict:
    out = dict(TREND_DEFAULTS)
    if isinstance(opts, dict):
        for name, choices in TREND_CHOICES.items():
            if opts.get(name) in {k for k, _ in choices}:
                out[name] = opts[name]
    return out


# ---------------------------------------------------------------- 颜色

def _hex(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def mix(a: str, b: str, t: float) -> str:
    """a 往 b 混 t（0..1）；两端都是 #rrggbb。"""
    try:
        ra, ga, ba = _hex(a)
        rb, gb, bb = _hex(b)
    except (ValueError, IndexError):
        return a
    t = max(0.0, min(1.0, t))
    return "#%02x%02x%02x" % (round(ra + (rb - ra) * t), round(ga + (gb - ga) * t), round(ba + (bb - ba) * t))


def make_palette(colors: dict) -> dict:
    """数据明细的界面配色：全部来自设计规范 token（ui_tokens.token_colors），浅深通用。
    数据系列（模型 / 工具 / 厂商）不在这里，走 tm_colors（TM 品牌色，设计规范允许的例外）。"""
    dark = bool(colors.get("dark"))

    def tok(key: str) -> str:
        return colors.get(key) or ui_tokens.TOKENS[key][1 if dark else 0]

    card, ink = tok("raised"), tok("ink")
    ink2, ink3, line = tok("ink_2"), tok("ink_3"), tok("line")
    ochre, moss, red = tok("ochre"), tok("moss"), tok("vermilion")
    return {
        "bg": tok("canvas"), "card": card, "line": line, "line_strong": tok("line_strong"),
        "ink": ink, "ink2": ink2, "ink3": ink3, "hover": tok("hover"), "select": tok("select"),
        "sunken": tok("sunken"), "track": mix(card, ink, 0.085), "fill": mix(card, ink, 0.72),
        "grid": mix(card, ink, 0.07), "axis": mix(card, ink, 0.18),
        "warn": ochre, "err": red, "ok": moss, "low_text": mix(ink, ochre, 0.62),
        "tip_bg": ink, "tip_fg": tok("on_ink"),
    }


# ---------------------------------------------------------------- 文字

def truncate_text(text: str, max_w: float, measure: Measure, kind: str = "text") -> str:
    """放不下就截断加省略号（二分）。"""
    text = str(text)
    if max_w <= 0:
        return ""
    if measure(text, kind) <= max_w:
        return text
    ell = measure(ELLIPSIS, kind)
    if ell > max_w:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid], kind) + ell <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ELLIPSIS


def pct1(share: float) -> str:
    """TM 归因行 / 图例：(share*100).toFixed(1) + '%'（JS 舍入，不是银行家舍入）。"""
    return f"{tm_format.js_to_fixed(share * 100, 1)}%"


def delta_text(delta: float | None) -> str:
    """TM 每日明细的环比：Math.round，正数带 +；没有为 —。"""
    if delta is None:
        return "—"
    r = math.floor(delta + 0.5)
    return f"+{r}%" if r > 0 else f"{r}%"


def _short_time(moment: datetime | None) -> str:
    if not isinstance(moment, datetime):
        return "—"
    try:
        return moment.astimezone().strftime("%m-%d %H:%M")
    except (ValueError, OSError):
        return moment.strftime("%m-%d %H:%M")


# ---------------------------------------------------------------- 画图指令

@dataclass(slots=True)
class Hit:
    x0: float
    y0: float
    x1: float
    y1: float
    action: tuple | None = None    # ("expand", sid, key) / ("trend", name, value) / ("solo", key) / ("page", n)
    hover: bool = True             # 悬停时铺 hover 底色
    tip: str | None = None         # 悬停提示


class Ops:
    """一张卡片的画图指令（内容坐标：x 从 0 到内容宽，y 从卡片顶）+ 点击 / 悬停区。"""
    __slots__ = ("items", "hits", "h")

    def __init__(self) -> None:
        self.items: list[tuple[str, tuple, dict]] = []
        self.hits: list[Hit] = []
        self.h = 0

    def rect(self, x0, y0, x1, y1, fill: str, outline: str = "") -> None:
        if x1 - x0 <= 0 or y1 - y0 <= 0:
            return
        self.items.append(("rect", (x0, y0, x1, y1), {"fill": fill, "outline": outline, "width": 1 if outline else 0}))

    def text(self, x, y, s: str, kind: str, fill: str, anchor: str = "w") -> None:
        if s:
            self.items.append(("text", (x, y), {"text": s, "font": kind, "fill": fill, "anchor": anchor}))

    def line(self, coords: tuple, fill: str, width: float = 1) -> None:
        self.items.append(("line", tuple(coords), {"fill": fill, "width": width}))

    def icon(self, x, y, name: str, px: int, color: str) -> None:
        self.items.append(("icon", (x, y), {"name": name, "px": px, "color": color}))

    def hit(self, x0, y0, x1, y1, action=None, hover: bool = True, tip: str | None = None) -> None:
        self.hits.append(Hit(x0, y0, x1, y1, action, hover, tip))

    def texts(self) -> list[str]:
        return [opts["text"] for kind, _c, opts in self.items if kind == "text"]


@dataclass
class Ctx:
    """排版上下文：测量函数、行高、缩放、配色、内容宽、板块自己的交互状态。"""
    measure: Measure
    ls: dict
    S: Callable[[float], int]
    pal: dict
    w: int
    now: datetime | None = None
    color: Callable[[str, str], str] = lambda _kind, _key: "#000000"
    dark: bool = False
    expanded: str | None = None
    trend: dict = field(default_factory=lambda: dict(TREND_DEFAULTS))
    solo: str | None = None
    page: int = 0
    multi_device: bool = False


def _status_text(status: str) -> str:
    return EMPTY_TEXT.get(status, EMPTY_TEXT["unavailable"])


def _empty(ops: Ops, y: float, ctx: Ctx, text: str) -> float:
    h = max(ctx.S(36), ctx.ls["small"] + ctx.S(16))
    ops.text(0, y + h / 2, text, "small", ctx.pal["ink2"])
    return y + h


def _accordion(ops: Ops, y: float, x0: float, ctx: Ctx, rows: list[tuple[str, str | None, str]]) -> float:
    """TM 展开卡（.accordion-row）：左边灰色标签 + 占比，右边数值。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    y += S(5)
    lh = max(ctx.ls["small"], ctx.ls["num_s"]) + S(3)
    for label, pct, value in rows:
        cy = y + lh / 2
        vw = m(value, "num_s")
        room = ctx.w - x0 - vw - S(12)
        pw = m(pct, "small") + S(6) if pct else 0
        name = truncate_text(label, room - pw, m, "small")
        ops.text(x0, cy, name, "small", p["ink2"])
        if pct:
            ops.text(x0 + m(name, "small") + S(6), cy, pct, "small", p["ink2"])
        ops.text(ctx.w, cy, value, "num_s", p["ink"], anchor="e")
        y += lh
    return y + S(2)


def _token_rows(parts) -> list[tuple[str, str | None, str]]:
    """展开卡三数（+ 未分类 >0 时再一行）；命中 / 未命中显示占输入的百分比（TM tokenInputPercentages）。"""
    fmt = tm_format.format_compact_tokens
    rows = [("输入（缓存命中）", tm_format.detail_percent_label(parts.input_hit_pct), fmt(parts.input_cache_hit)),
            ("输入（缓存未命中）", tm_format.detail_percent_label(parts.input_miss_pct), fmt(parts.input_cache_miss)),
            ("输出", None, fmt(parts.output))]
    if parts.unclassified > 0:
        rows.append(("未分类", None, fmt(parts.unclassified)))
    return rows


def _row_sep(ops: Ops, y: float, ctx: Ctx) -> None:
    ops.line((ctx.S(8), y, ctx.w - ctx.S(8), y), ctx.pal["line"])


# ---------------------------------------------------------------- 板块：模型 / 工具（TM Attribution）

def _attr_columns(ctx: Ctx, vals: list[str], names: list[str] = ()) -> tuple[float, float, float, float, float]:
    """grid-template-columns: minmax(110px,1.35fr) minmax(56px,.9fr) minmax(48px,auto) 42px；gap 10px。
    TM 的归因卡只有半屏宽；这里板块占满整行，名称列不超过最长的名字，多出的宽度给相对条。"""
    S, w = ctx.S, ctx.w
    gap, pct_w = S(10), S(44)
    val_w = max([S(48)] + [ctx.measure(v, "num") for v in vals])
    rest = max(0.0, w - pct_w - val_w - 3 * gap)
    name_w = rest * 1.35 / 2.25
    if names:
        name_w = min(name_w, max(S(110), max(ctx.measure(n, "text") for n in names) + S(15) + S(24)))
    if name_w < S(110):
        name_w = min(rest, S(110))
    bar_w = rest - name_w
    return name_w, bar_w, val_w, pct_w, gap


def build_attribution(sid: str, section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows[:ATTR_ROWS])
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    kind = "client" if sid == "tools" else "model"
    vals = [tm_format.format_compact_tokens(r.tokens) for r in rows]
    name_w, bar_w, val_w, pct_w, gap = _attr_columns(ctx, vals, [r.name for r in rows])
    rh = max(ctx.ls["text"], ctx.ls["num"]) + 2 * S(5)
    sw = S(8)
    pad = S(7)
    for r, val in zip(rows, vals):
        key = getattr(r, "key", None) or r.name
        color = ctx.color(kind, key)
        cy = y + rh / 2
        ops.hit(-pad, y, ctx.w + pad, y + rh, ("expand", sid, key))
        ops.rect(0, cy - sw / 2, sw, cy + sw / 2, color)
        tx = sw + S(7)
        ops.text(tx, cy, truncate_text(r.name, name_w - tx, m, "text"), "text", p["ink"])
        bx = name_w + gap
        if bar_w >= S(12):
            bh = S(5)
            ops.rect(bx, cy - bh / 2, bx + bar_w, cy + bh / 2, p["track"])
            fw = bar_w * max(0.0, min(1.0, r.rel_width))
            ops.rect(bx, cy - bh / 2, bx + fw, cy + bh / 2, color)
        vx = bx + bar_w + gap + val_w
        ops.text(vx, cy, val, "num", p["ink"], anchor="e")
        ops.text(ctx.w, cy, pct1(r.share), "num_s", p["ink2"], anchor="e")
        y += rh
        if ctx.expanded == key:
            y = _accordion(ops, y, tx, ctx, _token_rows(r.parts))
    return y


# ---------------------------------------------------------------- 板块：额度（TM Limits）

def _quota_reading(w) -> str:
    """TM formatQuotaWindowReading（默认显示剩余）。"""
    if w.plan_status == "expired":
        return "已过期"
    if str(w.detail or "").lower() == "unlimited":
        return "无限制"
    if w.value:
        return str(w.value)
    if w.is_credits:
        return w.credits_text or w.detail or "—"
    if w.remaining_percent is None:
        return w.detail or "—"
    return f"{math.floor(w.remaining_percent + 0.5)}%"


def build_quota(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    accounts = list(section.accounts[:QUOTA_ACCOUNTS])
    if not accounts:
        return _empty(ops, y, ctx, "暂未配置额度监控")
    now = ctx.now
    # 全部窗口共享一套列（TM 用 subgrid）：10px | label fit-content(40%) | reset fit-content(26%) | track 1fr | value
    rows = []
    for acc in accounts:
        wins = [(w.display_label or w.label or w.kind, tm_format.format_reset_short(w.resets_at, now) if w.resets_at else "",
                 _quota_reading(w), w) for w in acc.windows]
        rows.append((acc, wins))
    col_gap = S(8)
    mark_w = S(10)
    all_w = [w for _a, ws in rows for w in ws]
    label_w = min(ctx.w * 0.40, max([0.0] + [m(lb, "small") for lb, _r, _v, _w in all_w]))
    reset_w = min(ctx.w * 0.26, max([0.0] + [m(rs, "small") for _l, rs, _v, _w in all_w]))
    value_w = max([0.0] + [m(v, "num_s") for _l, _r, v, _w in all_w])
    track_x = mark_w + col_gap + label_w + col_gap + reset_w + col_gap
    track_w = max(S(28), ctx.w - track_x - col_gap - value_w)
    head_h = max(ctx.ls["text"], S(16))
    wh = max(ctx.ls["small"], S(16))
    for i, (acc, wins) in enumerate(rows):
        if i:
            y += S(9)
            ops.line((0, y, ctx.w, y), p["line"])
            y += S(9)
        cy = y + head_h / 2
        ms = S(8)
        ops.rect(0, cy - ms / 2, ms, cy + ms / 2, tm_colors.provider_color(acc.provider_id, ctx.dark))
        x = mark_w + S(8)
        plan = acc.plan or ""
        plan_w = min(ctx.w * 0.42, m(plan, "small")) if plan else 0
        badge = f"{acc.reset_credits_count}" if acc.reset_credits_count > 0 else ""
        badge_w = (S(11) + S(2) + m(badge, "small") + S(6)) if badge else 0
        name = acc.name or acc.provider_id
        if acc.account_name:
            name = f"{name} · {acc.account_name}"
        name = truncate_text(name, ctx.w - x - plan_w - badge_w - S(8), m, "text")
        ops.text(x, cy, name, "text", p["ink"] if acc.ok and not acc.stale else p["ink2"])
        if badge:
            bx = x + m(name, "text") + S(6)
            ops.icon(bx + S(11) / 2, cy, "refresh", S(11), p["ink2"])
            ops.text(bx + S(11) + S(2), cy, badge, "small", p["ink2"])
            ops.hit(bx, cy - S(8), bx + badge_w, cy + S(8), None, hover=False,
                    tip=f"可重置 {acc.reset_credits_count} 次")
        if plan:
            ops.text(ctx.w, cy, truncate_text(plan, plan_w, m, "small"), "small", p["ink2"], anchor="e")
        y += head_h + S(6)
        if not wins:
            ops.text(mark_w + col_gap, y + wh / 2, "—", "small", p["ink2"])
            y += wh
            continue
        for j, (label, reset, value, w) in enumerate(wins):
            if j:
                y += S(3)
            cy = y + wh / 2
            lx = mark_w + col_gap
            ops.text(lx, cy, truncate_text(label, label_w, m, "small"), "small", p["ink2"])
            if reset:
                rx = lx + label_w + col_gap + reset_w
                ops.text(rx, cy, truncate_text(reset, reset_w, m, "small"), "small",
                         p["err"] if w.exhausted else p["ink2"], anchor="e")
            has_meter = w.show_meter and w.remaining_percent is not None
            if has_meter:
                th = S(4)
                ty0, ty1 = cy - th / 2, cy + th / 2
                bar = p["err"] if w.exhausted else p["warn"] if w.low else p["fill"]
                track = p["track"]
                if w.untouched:
                    bar = mix(bar, p["card"], 0.28)
                ops.rect(track_x, ty0, track_x + track_w, ty1, track)
                fill = max(0.0, min(100.0, w.fill_percent)) / 100.0
                ops.rect(track_x, ty0, track_x + track_w * fill, ty1, bar)
                pace = w.pace_remaining_percent
                if pace is not None:
                    px = track_x + track_w * max(0.0, min(100.0, pace)) / 100.0
                    ops.rect(px - 1, ty0, px + 1, ty1, p["card"])             # 刻槽：匀速使用时现在应剩到这里
                    ops.rect(px - 0.5, ty0 - S(4), px + 0.5, ty0 - S(1), p["ink2"])
                    elapsed = w.elapsed_percent
                    tip = f"时间已过 {math.floor(elapsed + 0.5)}%" if elapsed is not None else None
                    ops.hit(track_x, cy - S(6), track_x + track_w, cy + S(6), None, hover=False, tip=tip)
            vcolor = p["err"] if w.exhausted else p["low_text"] if w.low else p["ink2"] if w.untouched else p["ink"]
            ops.text(ctx.w, cy, value, "num_s", vcolor, anchor="e")
            y += wh
    return y


# ---------------------------------------------------------------- 板块：项目（TM Workspaces）

def build_projects(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows[:WORK_ROWS])
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    pad_y, pad_x = S(7), S(8)
    l1 = max(ctx.ls["text"], ctx.ls["num"])
    l2 = max(ctx.ls["small"], ctx.ls["num_s"])
    bh = max(3, S(3.5))
    for i, r in enumerate(rows):
        if i:
            _row_sep(ops, y, ctx)
        h = pad_y + l1 + S(3) + l2 + S(3) + bh + S(1) + pad_y
        ops.hit(-pad_x, y, ctx.w + pad_x, y + h, ("expand", "projects", r.key))
        yy = y + pad_y
        tok = tm_format.format_compact_tokens(r.tokens)
        tw = m(tok, "num")
        ops.text(0, yy + l1 / 2, truncate_text(r.name, ctx.w - tw - S(10), m, "text"), "text", p["ink"])
        ops.text(ctx.w, yy + l1 / 2, tok, "num", p["ink"], anchor="e")
        yy += l1 + S(3)
        cost = tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens)
        cw = m(cost, "num_s")
        room = ctx.w - cw - S(10)
        x = 0.0
        cy = yy + l2 / 2
        for key, label, _tokens, share in r.clients[:3]:
            text = f"{label} {tm_format.format_share(share)}"
            need = S(7) + S(4) + m(text, "small")
            if x + need > room:
                break
            ops.rect(x, cy - S(1.5), x + S(7), cy + S(1.5), ctx.color("client", key))
            ops.text(x + S(11), cy, text, "small", p["ink2"])
            x += need + S(10)
        if len(r.clients) > 3 and x + m(f"+{len(r.clients) - 3}", "small") <= room:
            ops.text(x, cy, f"+{len(r.clients) - 3}", "small", p["ink2"])
        ops.text(ctx.w, cy, cost, "num_s", p["ink2"], anchor="e")
        yy += l2 + S(3) + S(1)
        ops.rect(0, yy, ctx.w, yy + bh, p["track"])
        fw = ctx.w * max(0.0, min(1.0, r.rel_width))
        # TM 用工具颜色渐变（clientGradient）当条背景；这里按各工具占比分段
        x = 0.0
        for key, _label, _tokens, share in r.clients:
            seg = fw * max(0.0, share)
            if seg <= 0:
                continue
            ops.rect(x, yy, min(fw, x + seg), yy + bh, ctx.color("client", key))
            x += seg
        if x < fw - 0.5:
            ops.rect(x, yy, fw, yy + bh, p["fill"])
        y += h
        if ctx.expanded == r.key:
            sub = [(name, tm_format.format_share(share), tm_format.format_compact_tokens(tokens))
                   for name, tokens, share in r.models[:DETAIL_ROWS]]
            y = _accordion(ops, y - pad_y + S(2), 0, ctx, sub) + pad_y
    return y


# ---------------------------------------------------------------- 板块：会话（TM Sessions）

def build_sessions(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows[:WORK_ROWS])
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    pad_y, pad_x, gap, sw = S(7), S(8), S(10), S(8)
    l1 = max(ctx.ls["text"], ctx.ls["num"])
    l2 = max(ctx.ls["small"], ctx.ls["num_s"])
    h = pad_y + l1 + S(3) + l2 + pad_y
    metrics = [(tm_format.format_compact_tokens(r.tokens), tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens))
               for r in rows]
    mw = max(max(m(tok, "num"), m(cost, "num_s")) for tok, cost in metrics)
    for i, (r, (tok, cost)) in enumerate(zip(rows, metrics)):
        if i:
            _row_sep(ops, y, ctx)
        ops.hit(-pad_x, y, ctx.w + pad_x, y + h, ("expand", "sessions", r.key))
        cy1 = y + pad_y + l1 / 2
        cy2 = y + pad_y + l1 + S(3) + l2 / 2
        ops.rect(0, (cy1 + cy2) / 2 - sw / 2, sw, (cy1 + cy2) / 2 + sw / 2, ctx.color("client", r.client))
        bx = sw + gap
        room = ctx.w - bx - mw - gap
        ops.text(bx, cy1, truncate_text(r.name, room, m, "text"), "text", p["ink"])
        meta = [r.device_name] if ctx.multi_device and r.device_name else []
        meta += [x for x in (r.project if r.project != r.name else "", r.model_label or r.model) if x]
        ops.text(bx, cy2, truncate_text(" · ".join(meta) or r.client_label, room, m, "small"), "small", p["ink2"])
        ops.text(ctx.w, cy1, tok, "num", p["ink"], anchor="e")
        ops.text(ctx.w, cy2, cost, "num_s", p["ink2"], anchor="e")
        y += h
        if ctx.expanded == r.key:
            sub = [(name, None, tm_format.format_compact_tokens(tokens)) for name, tokens in r.models[:DETAIL_ROWS]]
            sub.append(("调用", None, f"{r.messages:,}"))
            sub.append(("最近使用", None, _short_time(r.last_used_at)))
            y = _accordion(ops, y - pad_y + S(2), bx, ctx, sub) + pad_y
    return y


# ---------------------------------------------------------------- 板块：设备（TM Devices）

def build_devices(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows)
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    pad_y, pad_x, gap, sw = S(7), S(8), S(10), S(8)
    l1 = max(ctx.ls["text"], ctx.ls["num"])
    l2 = max(ctx.ls["small"], ctx.ls["num_s"])
    bh = max(3, S(3.5))
    h = pad_y + l1 + S(3) + l2 + S(3) + bh + pad_y
    valid = section.shares_valid

    def metric(r) -> tuple[str, str]:
        usable = r.tokens is not None and r.status not in ("expired", "missing")
        tok = tm_format.format_compact_tokens(r.tokens) if usable else "—"
        pct = f"{math.floor(r.share * 100 + 0.5)}%" if valid and r.share is not None else "—"
        return tok, pct

    metrics = [metric(r) for r in rows]
    mw = max(max(m(tok, "num"), m(pct, "num_s")) for tok, pct in metrics)
    for i, (r, (tok, pct)) in enumerate(zip(rows, metrics)):
        if i:
            _row_sep(ops, y, ctx)
        ops.hit(-pad_x, y, ctx.w + pad_x, y + h, ("expand", "devices", r.id))
        weak = r.stale
        fg = p["ink2"] if weak else p["ink"]
        cy1 = y + pad_y + l1 / 2
        cy2 = y + pad_y + l1 + S(3) + l2 / 2
        ops.rect(0, (cy1 + cy2) / 2 - sw / 2, sw, (cy1 + cy2) / 2 + sw / 2, p["ink3"] if weak else p["ink2"])
        bx = sw + gap
        room = ctx.w - bx - mw - gap
        badge = "本机" if r.is_local else ""
        badge_w = m(badge, "small") + S(10) + S(6) if badge else 0
        name = truncate_text(r.name, room - badge_w, m, "text")
        ops.text(bx, cy1, name, "text", fg)
        if badge:
            x0 = bx + m(name, "text") + S(6)
            ops.rect(x0, cy1 - ctx.ls["small"] / 2, x0 + badge_w - S(6), cy1 + ctx.ls["small"] / 2, p["sunken"])
            ops.text(x0 + S(5), cy1, badge, "small", fg)
        ops.text(bx, cy2, truncate_text(r.platform_label or "—", room, m, "small"), "small", p["ink2"])
        by = cy2 + l2 / 2 + S(3)
        ops.rect(bx, by, bx + room, by + bh, p["track"])
        if valid and r.share is not None:
            ops.rect(bx, by, bx + room * max(0.02, min(1.0, r.share)), by + bh, p["fill"])
        ops.text(ctx.w, cy1, tok, "num", fg, anchor="e")
        ops.text(ctx.w, cy2, pct, "num_s", p["ink2"], anchor="e")
        y += h
        if ctx.expanded == r.id:
            sub = [(t.label, tm_format.format_share(t.share), tm_format.format_compact_tokens(t.tokens))
                   for t in r.top_tools]
            if r.session_count is not None:
                sub.append(("会话", None, f"{r.session_count:,}"))
            if r.cost is not None:
                sub.append(("费用", None, tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens)))
            sub.append(("更新", None, _short_time(r.updated_at)))
            y = _accordion(ops, y - pad_y + S(2), bx, ctx, sub) + pad_y
    return y


# ---------------------------------------------------------------- 板块：趋势（TM Trends + 每日明细）

def _metric_value(item, metric: str) -> float:
    return float(item.cost if metric == "cost" else item.tokens)


def _series_of(point, stack: str):
    return point.models if stack == "model" else point.clients


def trend_series(points, stack: str, metric: str) -> tuple[list[str], dict, dict]:
    """TM dailyBarsChart 的 keys：按周期内总量降序、同值按名字升序。返回 (keys, totals, labels)。"""
    totals: dict[str, float] = {}
    labels: dict[str, str] = {}
    for pt in points:
        for s in _series_of(pt, stack):
            totals[s.id] = totals.get(s.id, 0.0) + _metric_value(s, metric)
            labels.setdefault(s.id, s.label or s.id)
    keys = tm_colors.series_order(totals)
    return keys, totals, labels


def candle_buckets(points, metric: str, bucket_days: int) -> list[dict]:
    """TM candleChart：从最新一天往回每 bucket_days 天一组；只有 has_record 的天参与 OHLC。"""
    days = sorted(points, key=lambda p: p.date)
    if not days:
        return []
    from datetime import date as _date
    last = _date.fromisoformat(days[-1].date)
    groups: dict[int, list] = {}
    for d in days:
        idx = (last - _date.fromisoformat(d.date)).days // max(1, bucket_days)
        groups.setdefault(idx, []).append(d)
    out = []
    for idx in sorted(groups, reverse=True):
        ds = groups[idx]
        rec = [d for d in ds if d.has_record]
        values = [_metric_value(d, metric) for d in rec] or [0.0]
        out.append({"key": ds[0].date, "end": ds[-1].date, "has_record": bool(rec), "open": values[0],
                    "close": values[-1], "high": max(values), "low": min(values),
                    "up": values[-1] >= values[0]})
    return out


def _segmented(ops: Ops, x_right: float, cy: float, name: str, value: str, ctx: Ctx) -> float:
    """一组小分段切换（设计规范 SegmentedTabs 的小号）：画在 x_right 左边，返回左边界。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    choices = TREND_CHOICES[name]
    pad, ins = S(9), S(2)
    widths = [m(label, "small") + 2 * pad for _k, label in choices]
    total = sum(widths) + 2 * ins
    h = ctx.ls["small"] + S(8)
    x0 = x_right - total
    ops.rect(x0, cy - h / 2, x_right, cy + h / 2, p["sunken"])
    x = x0 + ins
    for (key, label), w in zip(choices, widths):
        on = key == value
        if on:
            ops.rect(x, cy - h / 2 + ins, x + w, cy + h / 2 - ins, p["card"], outline=p["line"])
        ops.text(x + w / 2, cy, label, "small", p["ink"] if on else p["ink2"], anchor="center")
        ops.hit(x, cy - h / 2, x + w, cy + h / 2, None if on else ("trend", name, key), hover=False)
        x += w
    return x0


def trend_controls_width(ctx: Ctx) -> float:
    S, m = ctx.S, ctx.measure
    total = 0.0
    for choices in TREND_CHOICES.values():
        total += sum(m(label, "small") + 2 * S(9) for _k, label in choices) + 2 * S(2) + S(8)
    return total


def _trend_controls(ops: Ops, y: float, ctx: Ctx, right: float) -> None:
    x = right
    for name in ("stack", "metric", "mode"):
        x = _segmented(ops, x, y, name, ctx.trend[name], ctx) - ctx.S(8)


def build_trend(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    points = list(section.points)
    if section.status != "ready" or not points:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    mode, metric, stack = ctx.trend["mode"], ctx.trend["metric"], ctx.trend["stack"]
    fmt_tick = tm_format.format_cost_compact if metric == "cost" else tm_format.format_compact_tokens
    fmt_val = (lambda v: tm_format.format_cost(v)) if metric == "cost" else tm_format.format_compact_tokens
    ch = S(220)
    pl, pr, pt, pb = S(56), S(14), S(10), S(24)
    px0, py0 = pl, y + pt
    pw, ph = max(S(40), ctx.w - pl - pr), ch - pt - pb
    n = len(points)
    if mode == "kline":
        target = max(8, round(pw / S(24)))
        bucket = 2 if n <= 10 else max(3, round(n / target))
        candles = candle_buckets(points, metric, bucket)
        max_v = max([1.0] + [c["high"] for c in candles])
        slots = candles
    else:
        keys, _totals, labels = trend_series(points, stack, metric)
        day_totals = [sum(_metric_value(s, metric) for s in _series_of(pt_, stack)) for pt_ in points]
        max_v = max([1.0] + day_totals)
        slots = points
    # 网格：TM yAxisSvg 画 0..4 共 5 条，刻度文字在左侧右对齐
    for i in range(5):
        gy = py0 + ph - ph * i / 4
        ops.line((px0, gy, px0 + pw, gy), p["grid"])
        ops.text(px0 - S(8), gy, fmt_tick(max_v * i / 4), "small", p["ink2"], anchor="e")
    count = max(1, len(slots))
    slot = pw / count
    every = max(1, math.ceil(count / 9))

    def yof(v: float) -> float:
        return py0 + ph - ph * v / max_v

    if mode == "kline":
        body_w = slot * (1 - 0.4)
        for i, c in enumerate(candles):
            x = px0 + i * slot + (slot - body_w) / 2
            if c["has_record"]:
                color = p["ok"] if c["up"] else p["err"]
                top, bot = max(c["open"], c["close"]), min(c["open"], c["close"])
                by0 = yof(top)
                bh_ = max(1.0, yof(bot) - by0)
                wx = x + body_w / 2
                ops.line((wx, yof(c["high"]), wx, yof(c["low"])), color, width=max(1, S(1.5)))
                ops.rect(x, by0, x + body_w, by0 + bh_, color)
            span = tm_format.short_date(c["key"])
            if c["end"] != c["key"]:
                span += "–" + tm_format.short_date(c["end"])
            tip = (f"{span}  开 {fmt_val(c['open'])} · 收 {fmt_val(c['close'])} · "
                   f"高 {fmt_val(c['high'])} · 低 {fmt_val(c['low'])}")
            ops.hit(px0 + i * slot, py0, px0 + (i + 1) * slot, py0 + ph, None, hover=False, tip=tip)
            if i % every == 0:
                ops.text(x + body_w / 2, y + ch - S(8), tm_format.short_date(c["key"]), "small", p["ink2"], anchor="center")
    else:
        bar_w = slot * (1 - 0.3)
        solo = ctx.solo
        for i, pt_ in enumerate(points):
            x = px0 + i * slot + (slot - bar_w) / 2
            values = {s.id: _metric_value(s, metric) for s in _series_of(pt_, stack)}
            cum = 0.0
            for k in keys:
                if k not in values:
                    continue
                h_ = ph * values[k] / max_v
                if h_ <= 0:
                    continue
                color = ctx.color(stack, k)
                if solo and solo != k:
                    color = mix(color, p["card"], 0.84)
                ops.rect(x, py0 + ph - cum - h_, x + bar_w, py0 + ph - cum, color)
                cum += h_
            tip = f"{tm_format.short_date(pt_.date)}  {fmt_val(day_totals[i])}"
            ops.hit(px0 + i * slot, py0, px0 + (i + 1) * slot, py0 + ph, None, hover=False, tip=tip)
            if i % every == 0:
                ops.text(x + bar_w / 2, y + ch - S(8), tm_format.short_date(pt_.date), "small", p["ink2"], anchor="center")
    ops.line((px0, py0 + ph, px0 + pw, py0 + ph), p["axis"])
    y += ch
    if mode != "kline":
        y = _trend_legend(ops, y + S(8), ctx, points, stack, metric)
    y = _ledger(ops, y + S(14), section, ctx, points, stack)
    return y


def _trend_legend(ops: Ops, y: float, ctx: Ctx, points, stack: str, metric: str) -> float:
    """TM renderLegend：grid repeat(auto-fill, minmax(210px,1fr))；每行 色块+名称 | 值 | 1 位小数占比；点击单独显示。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    keys, totals, labels = trend_series(points, stack, metric)
    rows = [(k, totals[k]) for k in keys if totals[k] > 0]
    if not rows:
        return y
    grand = sum(v for _k, v in rows) or 1.0
    gap_x, gap_y = S(12), S(4)
    ncol = max(1, int((ctx.w + gap_x) // (S(240) + gap_x)))
    cw = (ctx.w - gap_x * (ncol - 1)) / ncol
    rh = ctx.ls["text"] + 2 * S(5)
    pad = S(8)
    fmt = (lambda v: tm_format.format_cost(v)) if metric == "cost" else tm_format.format_compact_tokens
    for idx, (k, v) in enumerate(rows):
        r, c = divmod(idx, ncol)
        x0 = c * (cw + gap_x)
        y0 = y + r * (rh + gap_y)
        cy = y0 + rh / 2
        dim = bool(ctx.solo and ctx.solo != k)
        if ctx.solo == k:
            ops.rect(x0, y0, x0 + cw, y0 + rh, p["select"])
        ops.hit(x0, y0, x0 + cw, y0 + rh, ("solo", k))
        color = ctx.color(stack, k)
        fg = p["ink3"] if dim else p["ink"]
        pct = pct1(v / grand)
        val = fmt(v)
        pct_w = max(S(44), m(pct, "num_s"))
        val_w = m(val, "num_s")
        ops.rect(x0 + pad, cy - S(5), x0 + pad + S(10), cy + S(5), mix(color, p["card"], 0.6) if dim else color)
        name_x = x0 + pad + S(10) + S(8)
        room = x0 + cw - pad - pct_w - S(10) - val_w - S(10) - name_x
        ops.text(name_x, cy, truncate_text(labels.get(k, k), room, m, "text"), "text", fg)
        ops.text(x0 + cw - pad - pct_w - S(10), cy, val, "num_s", fg, anchor="e")
        ops.text(x0 + cw - pad, cy, pct, "num_s", p["ink3"] if dim else p["ink2"], anchor="e")
    nrows = math.ceil(len(rows) / ncol)
    return y + nrows * rh + (nrows - 1) * gap_y


def ledger_columns(ctx: Ctx) -> list[float]:
    """TM .dash-ledger-row：92px | minmax(110px,1fr) | 90px | 84px | 70px，gap 10px。返回各列右边界之外的起点。"""
    S = ctx.S
    fixed = [S(92), 0, S(90), S(84), S(70)]
    gap = S(10)
    tool = max(S(60), ctx.w - sum(fixed) - 4 * gap)
    widths = [fixed[0], tool, fixed[2], fixed[3], fixed[4]]
    if sum(widths) + 4 * gap > ctx.w:          # 窄：日期 / 数字列按比例缩
        k = max(0.4, (ctx.w - 4 * gap - S(60)) / max(1, sum(fixed)))
        widths = [fixed[0] * k, S(60), fixed[2] * k, fixed[3] * k, fixed[4] * k]
    xs, x = [], 0.0
    for wd in widths:
        xs.append((x, x + wd))
        x += wd + gap
    return xs


def _ledger(ops: Ops, y: float, section, ctx: Ctx, points, stack: str) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.ledger)
    ops.text(0, y + ctx.ls["bold"] / 2, "每日明细", "bold", p["ink"])
    if rows:
        ops.text(ctx.w, y + ctx.ls["bold"] / 2, f"{len(rows)} 天", "small", p["ink2"], anchor="e")
    y += ctx.ls["bold"] + S(6)
    if not rows:
        return _empty(ops, y, ctx, "暂无使用历史")
    cols = ledger_columns(ctx)
    pad = S(8)
    hh = ctx.ls["small"] + 2 * S(6)
    heads = ["日期", "主要模型" if stack == "model" else "主要工具", "Tokens", "成本", "环比"]
    for i, (label, (x0, x1)) in enumerate(zip(heads, cols)):
        ops.text(x1 if i >= 2 else x0, y + hh / 2, label, "small", p["ink2"], anchor="e" if i >= 2 else "w")
    y += hh
    ops.line((0, y, ctx.w, y), p["line"])
    by_date = {pt_.date: pt_ for pt_ in points}
    last_page = max(0, math.ceil(len(rows) / LEDGER_PAGE) - 1)
    page = max(0, min(ctx.page, last_page))
    start = page * LEDGER_PAGE
    rh = max(ctx.ls["text"], ctx.ls["num"]) + 2 * S(6)
    for r in rows[start:start + LEDGER_PAGE]:
        cy = y + rh / 2
        ops.hit(-pad, y, ctx.w + pad, y + rh, ("expand", "trend", r.date))
        pt_ = by_date.get(r.date)
        if stack == "model":
            top = pt_.models[0] if pt_ is not None and pt_.models else None
            top_id, top_label = (top.id, top.label) if top else ("", "")
        else:
            top_id, top_label = r.top_client_id, r.top_client_label
        (d0, _d1), (t0, t1), (_k0, k1), (_c0, c1), (_e0, e1) = cols
        ops.text(d0, cy, tm_format.short_date(r.date), "num", p["ink"])
        if top_label:
            ops.rect(t0, cy - S(4), t0 + S(8), cy + S(4), ctx.color(stack, top_id))
            ops.text(t0 + S(14), cy, truncate_text(top_label, t1 - t0 - S(14), m, "text"), "text", p["ink"])
        else:
            ops.text(t0, cy, "—", "text", p["ink2"])
        ops.text(k1, cy, tm_format.format_compact_tokens(r.tokens), "num", p["ink"], anchor="e")
        ops.text(c1, cy, tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens), "num", p["ink"], anchor="e")
        d = r.delta_percent
        dcol = p["ink2"] if d is None or math.floor(d + 0.5) == 0 else p["ok"] if d > 0 else p["err"]
        ops.text(e1, cy, delta_text(d), "num_s", dcol, anchor="e")
        y += rh
        if ctx.expanded == r.date and pt_ is not None:
            series = list(_series_of(pt_, stack))
            day_max = max([1] + [s.tokens for s in series])
            y = _day_bars(ops, y, ctx, series, day_max, stack)
    if last_page > 0:
        y += S(6)
        nh = ctx.ls["small"] + 2 * S(6)
        cy = y + nh / 2
        prev_on, next_on = page > 0, page < last_page
        ops.text(0, cy, "上一页", "small", p["ink"] if prev_on else p["ink3"])
        ops.hit(-S(4), y, m("上一页", "small") + S(4), y + nh, ("page", page - 1) if prev_on else None, hover=prev_on)
        mid = f"第 {start + 1}–{min(start + LEDGER_PAGE, len(rows))} 条，共 {len(rows)} 条"
        ops.text(ctx.w / 2, cy, mid, "small", p["ink2"], anchor="center")
        ops.text(ctx.w, cy, "下一页", "small", p["ink"] if next_on else p["ink3"], anchor="e")
        nw = m("下一页", "small")
        ops.hit(ctx.w - nw - S(4), y, ctx.w + S(4), y + nh, ("page", page + 1) if next_on else None, hover=next_on)
        y += nh
    return y


def _day_bars(ops: Ops, y: float, ctx: Ctx, series, day_max: int, stack: str) -> float:
    """TM day drawer：按当前轴列出当天各工具 / 模型的 tokens 横向条。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    y += S(4)
    lh = max(ctx.ls["small"], ctx.ls["num_s"]) + S(5)
    label_w = min(ctx.w * 0.35, max([0.0] + [m(s.label or s.id, "small") for s in series]))
    x0 = S(14)
    vals = [tm_format.format_compact_tokens(s.tokens) for s in series]
    val_w = max([0.0] + [m(v, "num_s") for v in vals])
    bx = x0 + S(14) + label_w + S(10)
    bw = max(S(20), ctx.w - bx - val_w - S(10))
    for s, v in zip(series, vals):
        cy = y + lh / 2
        color = ctx.color(stack, s.id)
        ops.rect(x0, cy - S(4), x0 + S(8), cy + S(4), color)
        ops.text(x0 + S(14), cy, truncate_text(s.label or s.id, label_w, m, "small"), "small", p["ink2"])
        ops.rect(bx, cy - S(2.5), bx + bw, cy + S(2.5), p["track"])
        ops.rect(bx, cy - S(2.5), bx + bw * s.tokens / max(1, day_max), cy + S(2.5), color)
        ops.text(ctx.w, cy, v, "num_s", p["ink"], anchor="e")
        y += lh
    return y + S(4)


# ---------------------------------------------------------------- 一张卡片

def _partial(section) -> bool:
    return not getattr(section, "complete", True) and getattr(section, "status", "") == "ready"


def head_height(ctx: Ctx) -> int:
    return ctx.S(12) + max(ctx.ls["bold"], ctx.ls["small"] + ctx.S(8)) + ctx.S(8)


def build_card(sid: str, section, ctx: Ctx) -> Ops:
    """一张板块卡片的画图指令：标题行 + 内容；坐标是内容坐标（x 0..ctx.w，y 从卡片顶开始）。"""
    S, p = ctx.S, ctx.pal
    ops = Ops()
    top = S(12)
    th = max(ctx.ls["bold"], ctx.ls["small"] + S(8))
    cy = top + th / 2
    ops.text(0, cy, SECTION_TITLES.get(sid, sid), "bold", p["ink"])
    title_w = ctx.measure(SECTION_TITLES.get(sid, sid), "bold")
    y = top + th + S(8)
    if sid == "trend" and section is not None and section.status == "ready" and section.points:
        cw = trend_controls_width(ctx)
        if title_w + S(16) + cw <= ctx.w:
            _trend_controls(ops, cy, ctx, ctx.w)
        else:                                   # 太窄：控件挪到标题下一行
            _trend_controls(ops, y + th / 2, ctx, ctx.w)
            y += th + S(8)
    elif sid == "quota" and section is not None and section.accounts:
        ops.text(ctx.w, cy, "剩余", "small", p["ink2"], anchor="e")
    elif section is not None and _partial(section):
        ops.text(ctx.w, cy, "部分数据", "small", p["ink2"], anchor="e")
    if section is None:
        y = _empty(ops, y, ctx, EMPTY_TEXT["unavailable"])
    elif sid in ("models", "tools"):
        y = build_attribution(sid, section, ctx, ops, y)
    elif sid == "quota":
        y = build_quota(section, ctx, ops, y)
    elif sid == "projects":
        y = build_projects(section, ctx, ops, y)
    elif sid == "sessions":
        y = build_sessions(section, ctx, ops, y)
    elif sid == "devices":
        y = build_devices(section, ctx, ops, y)
    elif sid == "trend":
        y = build_trend(section, ctx, ops, y)
    ops.h = int(math.ceil(y + S(12)))
    return ops


def section_of(data, sid: str):
    """DetailData 上的板块字段名就是板块 id。"""
    return None if data is None else getattr(data, sid, None)
