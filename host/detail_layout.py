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
import ui_tokens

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
TREND_MIN_DAYS = 7   # 趋势图裁掉开头没有记录的天后至少保留的天数

# 横条 / 列宽上限（逻辑 px，经 ctx.S 缩放）：卡片再宽，条也不跟着拉长，数值紧跟在条后面
ATTR_BAR_MAX = 200
ATTR_NAME_MAX = 240
QUOTA_TRACK_MAX = 220
DEVICE_BAR_MAX = 220
DEVICE_TEXT_MAX = 280
PROJECT_NAME_MAX = 260
PROJECT_BAR_MAX = 200
SESSION_TEXT_MAX = 520
LEGEND_COL_W = 260
LEDGER_COMP_W = 104
LEDGER_NAME_MAX = 200
DAY_BAR_MAX = 140
WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")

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


def _accordion(ops: Ops, y: float, x0: float, ctx: Ctx, rows: list[tuple[str, str | None, str]],
               right: float | None = None) -> float:
    """TM 展开卡（.accordion-row）：左边灰色标签 + 占比，数值右对齐到 right（默认内容右边）。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    right = ctx.w if right is None else min(ctx.w, right)
    y += S(5)
    lh = max(ctx.ls["small"], ctx.ls["num_s"]) + S(3)
    for label, pct, value in rows:
        cy = y + lh / 2
        vw = m(value, "num_s")
        room = right - x0 - vw - S(12)
        pw = m(pct, "small") + S(6) if pct else 0
        name = truncate_text(label, room - pw, m, "small")
        ops.text(x0, cy, name, "small", p["ink2"])
        if pct:
            ops.text(x0 + m(name, "small") + S(6), cy, pct, "small", p["ink2"])
        ops.text(right, cy, value, "num_s", p["ink"], anchor="e")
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

def attr_cost_text(row) -> str:
    """模型 / 工具行右侧的价格：没有已知价格（全部未计价）为 —；部分 token 未计价时在已知价格后加 +。"""
    unpriced = int(getattr(row, "unpriced_tokens", 0) or 0)
    text = tm_format.format_cost(row.cost, unpriced_tokens=unpriced)
    return text + "+" if unpriced > 0 and text != "—" else text


def _attr_columns(ctx: Ctx, vals: list[str], names: list[str] = (),
                  costs: list[str] = ()) -> tuple[float, float, float, float, float]:
    """TM grid-template-columns: minmax(110px,1.35fr) minmax(56px,.9fr) minmax(48px,auto) 42px；gap 10px。
    列宽按栏宽收缩：名称列 ≤ ATTR_NAME_MAX（超出省略号）、相对条 ≤ ATTR_BAR_MAX，数值 / 价格紧跟在条后。
    窄时条先缩。第四列是价格（原来是占比）。"""
    S, w = ctx.S, ctx.w
    gap = S(10)
    pct_w = max([S(40)] + [ctx.measure(c, "num_s") for c in costs])
    val_w = max([S(48)] + [ctx.measure(v, "num") for v in vals])
    rest = max(0.0, w - pct_w - val_w - 3 * gap)
    longest = max([0.0] + [ctx.measure(n, "text") for n in names]) + S(15) + S(8) if names else S(ATTR_NAME_MAX)
    name_w = min(S(ATTR_NAME_MAX), max(S(110), longest))
    name_w = min(name_w, max(min(rest, S(110)), rest - S(56)))   # 窄时至少给条留 56
    bar_w = max(0.0, min(S(ATTR_BAR_MAX), rest - name_w))
    return name_w, bar_w, val_w, pct_w, gap


def attr_right(ctx: Ctx, vals: list[str], names: list[str] = (), costs: list[str] = ()) -> float:
    """归因行内容的右边界（价格列右边）。"""
    name_w, bar_w, val_w, pct_w, gap = _attr_columns(ctx, vals, names, costs)
    return min(ctx.w, name_w + gap + bar_w + gap + val_w + gap + pct_w)


def build_attribution(sid: str, section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows[:ATTR_ROWS])
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    kind = "client" if sid == "tools" else "model"
    vals = [tm_format.format_compact_tokens(r.tokens) for r in rows]
    names = [r.name for r in rows]
    costs = [attr_cost_text(r) for r in rows]
    name_w, bar_w, val_w, pct_w, gap = _attr_columns(ctx, vals, names, costs)
    right = attr_right(ctx, vals, names, costs)
    rh = max(ctx.ls["text"], ctx.ls["num"]) + 2 * S(5)
    sw = S(8)
    pad = S(7)
    for r, val, cost in zip(rows, vals, costs):
        key = getattr(r, "key", None) or r.name
        color = ctx.color(kind, key)
        cy = y + rh / 2
        ops.hit(-pad, y, right + pad, y + rh, ("expand", sid, key))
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
        ops.text(right, cy, cost, "num_s", p["ink2"], anchor="e")
        y += rh
        if ctx.expanded == key:
            y = _accordion(ops, y, tx, ctx, _token_rows(r.parts), right=right)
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


def _quota_rows(section, ctx: Ctx) -> list:
    now = ctx.now
    rows = []
    for acc in list(section.accounts[:QUOTA_ACCOUNTS]):
        wins = [(w.display_label or w.label or w.kind, tm_format.format_reset_short(w.resets_at, now) if w.resets_at else "",
                 _quota_reading(w), w) for w in acc.windows]
        rows.append((acc, wins))
    return rows


def quota_columns(rows, ctx: Ctx) -> dict:
    """全部窗口共享一套列（TM 用 subgrid）：10px | label | reset | track（≤ QUOTA_TRACK_MAX）| value。
    value 紧跟在 track 后面（左对齐），不再推到卡片最右。返回各列 x 与内容右边界 right。"""
    S, m = ctx.S, ctx.measure
    col_gap = S(8)
    mark_w = S(10)
    all_w = [w for _a, ws in rows for w in ws]
    label_w = min(ctx.w * 0.36, S(180), max([0.0] + [m(lb, "small") for lb, _r, _v, _w in all_w]))
    reset_w = min(ctx.w * 0.24, S(140), max([0.0] + [m(rs, "small") for _l, rs, _v, _w in all_w]))
    value_w = max([m("剩余", "small")] + [m(v, "num_s") for _l, _r, v, _w in all_w])
    track_x = mark_w + col_gap + label_w + col_gap + reset_w + col_gap
    track_w = max(S(28), min(S(QUOTA_TRACK_MAX), ctx.w - track_x - col_gap - value_w))
    value_x = track_x + track_w + col_gap
    right = min(ctx.w, value_x + value_w)
    right = max(right, min(ctx.w, S(260)))              # 账户名 / 套餐行不要挤得太窄（栏窄时随栏宽收缩）
    return {"gap": col_gap, "mark_w": mark_w, "label_w": label_w, "reset_w": reset_w, "value_w": value_w,
            "track_x": track_x, "track_w": track_w, "value_x": value_x, "right": right}


def build_quota(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = _quota_rows(section, ctx)
    if not rows:
        return _empty(ops, y, ctx, "暂未配置额度监控")
    cols = quota_columns(rows, ctx)
    col_gap, mark_w, label_w, reset_w = cols["gap"], cols["mark_w"], cols["label_w"], cols["reset_w"]
    track_x, track_w, value_x, right = cols["track_x"], cols["track_w"], cols["value_x"], cols["right"]
    head_h = max(ctx.ls["text"], S(16))
    wh = max(ctx.ls["small"], S(16))
    for i, (acc, wins) in enumerate(rows):
        if i:
            y += S(9)
            ops.line((0, y, right, y), p["line"])
            y += S(9)
        cy = y + head_h / 2
        ms = S(8)
        ops.rect(0, cy - ms / 2, ms, cy + ms / 2, tm_colors.provider_color(acc.provider_id, ctx.dark))
        x = mark_w + S(8)
        plan = acc.plan or ""
        plan_w = min(right * 0.42, m(plan, "small")) if plan else 0
        badge = f"{acc.reset_credits_count}" if acc.reset_credits_count > 0 else ""
        badge_w = (S(11) + S(2) + m(badge, "small") + S(6)) if badge else 0
        name = acc.name or acc.provider_id
        if acc.account_name:
            name = f"{name} · {acc.account_name}"
        name = truncate_text(name, right - x - plan_w - badge_w - S(8), m, "text")
        ops.text(x, cy, name, "text", p["ink"] if acc.ok and not acc.stale else p["ink2"])
        if badge:
            bx = x + m(name, "text") + S(6)
            ops.icon(bx + S(11) / 2, cy, "refresh", S(11), p["ink2"])
            ops.text(bx + S(11) + S(2), cy, badge, "small", p["ink2"])
            ops.hit(bx, cy - S(8), bx + badge_w, cy + S(8), None, hover=False,
                    tip=f"可重置 {acc.reset_credits_count} 次")
        if plan:
            ops.text(right, cy, truncate_text(plan, plan_w, m, "small"), "small", p["ink2"], anchor="e")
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
            ops.text(value_x, cy, value, "num_s", vcolor)
            y += wh
    return y


# ---------------------------------------------------------------- 板块：项目（TM Workspaces）

def build_projects(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.rows[:WORK_ROWS])
    if not rows:
        status = section.status if section.status != "ready" else "zero"
        return _empty(ops, y, ctx, _status_text(status))
    pad_y, pad_x, gap = S(7), S(8), S(10)
    l1 = max(ctx.ls["text"], ctx.ls["num"])
    l2 = max(ctx.ls["small"], ctx.ls["num_s"])
    bh = S(5)
    toks = [tm_format.format_compact_tokens(r.tokens) for r in rows]
    costs = [tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens) for r in rows]
    # 列：名称（≤ PROJECT_NAME_MAX）| 短条（≤ PROJECT_BAR_MAX）| tokens；第二行 工具占比 …… 成本（与 tokens 右对齐）
    val_w = max([m(t, "num") for t in toks] + [m(c, "num_s") for c in costs])
    longest = max(m(r.name, "text") for r in rows) + S(8)
    name_w = min(S(PROJECT_NAME_MAX), max(S(140), longest))
    rest = ctx.w - val_w - 2 * gap
    name_w = min(name_w, max(min(rest, S(110)), rest - S(56)))
    bar_w = max(0.0, min(S(PROJECT_BAR_MAX), rest - name_w))
    right = min(ctx.w, name_w + gap + bar_w + gap + val_w) if bar_w > 0 else min(ctx.w, name_w + gap + val_w)
    bx = name_w + gap
    h = pad_y + l1 + S(3) + l2 + pad_y
    for i, (r, tok, cost) in enumerate(zip(rows, toks, costs)):
        if i:
            ops.line((S(8), y, right - S(8), y), p["line"])
        ops.hit(-pad_x, y, right + pad_x, y + h, ("expand", "projects", r.key))
        cy = y + pad_y + l1 / 2
        ops.text(0, cy, truncate_text(r.name, name_w, m, "text"), "text", p["ink"])
        ops.text(right, cy, tok, "num", p["ink"], anchor="e")
        if bar_w >= S(12):
            ops.rect(bx, cy - bh / 2, bx + bar_w, cy + bh / 2, p["track"])
            fw = bar_w * max(0.0, min(1.0, r.rel_width))
            # TM 用工具颜色渐变（clientGradient）当条背景；这里按各工具占比分段
            x = bx
            for key, _label, _tokens, share in r.clients:
                seg = fw * max(0.0, share)
                if seg <= 0:
                    continue
                ops.rect(x, cy - bh / 2, min(bx + fw, x + seg), cy + bh / 2, ctx.color("client", key))
                x += seg
            if x < bx + fw - 0.5:
                ops.rect(x, cy - bh / 2, bx + fw, cy + bh / 2, p["fill"])
        cy = y + pad_y + l1 + S(3) + l2 / 2
        room = right - m(cost, "num_s") - gap
        x = 0.0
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
        ops.text(right, cy, cost, "num_s", p["ink2"], anchor="e")
        y += h
        if ctx.expanded == r.key:
            sub = [(name, tm_format.format_share(share), tm_format.format_compact_tokens(tokens))
                   for name, tokens, share in r.models[:DETAIL_ROWS]]
            y = _accordion(ops, y - pad_y + S(2), 0, ctx, sub, right=right) + pad_y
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
    bx = sw + gap
    right = min(ctx.w, bx + S(SESSION_TEXT_MAX) + gap + mw)    # 数值跟在文字列后，不推到卡片最右
    for i, (r, (tok, cost)) in enumerate(zip(rows, metrics)):
        if i:
            ops.line((S(8), y, right - S(8), y), p["line"])
        ops.hit(-pad_x, y, right + pad_x, y + h, ("expand", "sessions", r.key))
        cy1 = y + pad_y + l1 / 2
        cy2 = y + pad_y + l1 + S(3) + l2 / 2
        ops.rect(0, (cy1 + cy2) / 2 - sw / 2, sw, (cy1 + cy2) / 2 + sw / 2, ctx.color("client", r.client))
        room = right - bx - mw - gap
        ops.text(bx, cy1, truncate_text(r.name, room, m, "text"), "text", p["ink"])
        meta = [r.device_name] if ctx.multi_device and r.device_name else []
        meta += [x for x in (r.project if r.project != r.name else "", r.model_label or r.model) if x]
        ops.text(bx, cy2, truncate_text(" · ".join(meta) or r.client_label, room, m, "small"), "small", p["ink2"])
        ops.text(right, cy1, tok, "num", p["ink"], anchor="e")
        ops.text(right, cy2, cost, "num_s", p["ink2"], anchor="e")
        y += h
        if ctx.expanded == r.key:
            sub = [(name, None, tm_format.format_compact_tokens(tokens)) for name, tokens in r.models[:DETAIL_ROWS]]
            sub.append(("调用", None, f"{r.messages:,}"))
            sub.append(("最近使用", None, _short_time(r.last_used_at)))
            y = _accordion(ops, y - pad_y + S(2), bx, ctx, sub, right=right) + pad_y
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
    bx = sw + gap
    room = max(S(40), min(S(DEVICE_TEXT_MAX), ctx.w - bx - mw - gap))   # 文字列；数值紧跟其后
    bar_w = min(S(DEVICE_BAR_MAX), room)
    need = max([S(40)] + [m(r.name, "text") + ((m("本机", "small") + S(16)) if r.is_local else 0) for r in rows]
               + [m(r.platform_label or "—", "small") for r in rows])
    room = max(bar_w, min(room, need))          # 文字列按实际内容收窄，数值紧跟条 / 文字之后
    right = bx + room + gap + mw
    for i, (r, (tok, pct)) in enumerate(zip(rows, metrics)):
        if i:
            ops.line((S(8), y, right - S(8), y), p["line"])
        ops.hit(-pad_x, y, right + pad_x, y + h, ("expand", "devices", r.id))
        weak = r.stale
        fg = p["ink2"] if weak else p["ink"]
        cy1 = y + pad_y + l1 / 2
        cy2 = y + pad_y + l1 + S(3) + l2 / 2
        ops.rect(0, (cy1 + cy2) / 2 - sw / 2, sw, (cy1 + cy2) / 2 + sw / 2, p["ink3"] if weak else p["ink2"])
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
        ops.rect(bx, by, bx + bar_w, by + bh, p["track"])
        if valid and r.share is not None:
            ops.rect(bx, by, bx + bar_w * max(0.02, min(1.0, r.share)), by + bh, p["fill"])
        ops.text(right, cy1, tok, "num", fg, anchor="e")
        ops.text(right, cy2, pct, "num_s", p["ink2"], anchor="e")
        y += h
        if ctx.expanded == r.id:
            sub = [(t.label, tm_format.format_share(t.share), tm_format.format_compact_tokens(t.tokens))
                   for t in r.top_tools]
            if r.session_count is not None:
                sub.append(("会话", None, f"{r.session_count:,}"))
            if r.cost is not None:
                sub.append(("费用", None, tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens)))
            sub.append(("更新", None, _short_time(r.updated_at)))
            y = _accordion(ops, y - pad_y + S(2), bx, ctx, sub, right=right) + pad_y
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


def _point_active(pt) -> bool:
    return bool(pt.has_record and (pt.tokens > 0 or pt.cost > 0 or pt.clients or pt.models))


TREND_GAP_DAYS = 30      # 开头零星几天后隔了这么久才真正开始用 → 那几天不进图
TREND_STRAY_SHARE = 0.02  # 且它们合计不到总量的这个比例


def trim_leading_points(points, min_days: int = TREND_MIN_DAYS) -> list:
    """去掉开头没有任何记录的天（如“累计”从周期首日算起、数据却晚很多才开始），至少保留 min_days 天。
    开头若只有零星几天（合计 < 2%），之后空了 ≥ 30 天才连续使用，也一并裁掉，免得左半边整片空白。
    （只影响趋势图与图例；每日明细照常列出全部有记录的天。）"""
    pts = sorted(points, key=lambda p: p.date)
    active = [i for i, pt in enumerate(pts) if _point_active(pt)]
    first = active[0] if active else len(pts)
    total = sum(max(0, pts[i].tokens) for i in active) or 1
    before = 0
    for a, b in zip(active, active[1:]):
        before += max(0, pts[a].tokens)
        if before / total >= TREND_STRAY_SHARE:
            break
        if b - a > TREND_GAP_DAYS:
            first = b
    start = max(0, min(first, len(pts) - min_days))
    return pts[start:]


def build_trend(section, ctx: Ctx, ops: Ops, y: float) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    points = trim_leading_points(section.points)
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
    y = _ledger(ops, y + S(14), section, ctx, section.points, stack)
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
    # 固定列宽（不随卡片拉伸），数值紧挨名称
    cw = min(ctx.w, S(LEGEND_COL_W))
    ncol = max(1, int((ctx.w + gap_x) // (cw + gap_x)))
    rh = ctx.ls["text"] + 2 * S(5)
    pad = S(8)
    fmt = (lambda v: tm_format.format_cost(v)) if metric == "cost" else tm_format.format_compact_tokens
    vals = [fmt(v) for _k, v in rows]
    val_w = max(m(s, "num_s") for s in vals)
    pct_w = max([S(40)] + [m(pct1(v / grand), "num_s") for _k, v in rows])
    for idx, ((k, v), val) in enumerate(zip(rows, vals)):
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
        ops.rect(x0 + pad, cy - S(5), x0 + pad + S(10), cy + S(5), mix(color, p["card"], 0.6) if dim else color)
        name_x = x0 + pad + S(10) + S(8)
        room = x0 + cw - pad - pct_w - S(8) - val_w - S(10) - name_x
        ops.text(name_x, cy, truncate_text(labels.get(k, k), room, m, "text"), "text", fg)
        ops.text(x0 + cw - pad - pct_w - S(8), cy, val, "num_s", fg, anchor="e")
        ops.text(x0 + cw - pad, cy, pct, "num_s", p["ink3"] if dim else p["ink2"], anchor="e")
    nrows = math.ceil(len(rows) / ncol)
    return y + nrows * rh + (nrows - 1) * gap_y


LEDGER_COLUMNS = ("date", "comp", "name", "msgs", "active", "tokens", "cost", "delta")
_LEDGER_DROP = ("msgs", "active", "comp")        # 窄时按这个顺序去掉列
_LEDGER_RIGHT = {"msgs", "active", "tokens", "cost", "delta"}


def ledger_columns(ctx: Ctx) -> dict[str, tuple[float, float]]:
    """每日明细的列：日期+星期 | 构成条 | 主要工具/模型 | 消息 | 活跃 | Tokens | 成本 | 环比，gap 12px。
    列宽固定（名称列 ≤ LEDGER_NAME_MAX），不随卡片拉伸；窄时依次去掉 消息 / 活跃 / 构成，再按比例缩。
    返回 {列名: (x0, x1)}，按显示顺序。"""
    S, m = ctx.S, ctx.measure
    gap = S(12)
    fixed = {
        "date": max(S(80), m("12/31", "num") + S(6) + m("周四", "small")),
        "comp": S(LEDGER_COMP_W),
        "msgs": max(S(48), m("消息", "small"), m("9,999", "num_s")),
        "active": max(S(56), m("23h59m", "num_s")),
        "tokens": max(S(64), m("999.9M", "num")),
        "cost": max(S(72), m("$9,999.99", "num")),
        "delta": max(S(48), m("+999%", "num_s")),
    }
    name_min = S(80)
    keys = list(LEDGER_COLUMNS)

    def need(ks) -> float:
        return sum(fixed[k] for k in ks if k != "name") + name_min + gap * (len(ks) - 1)

    for drop in _LEDGER_DROP:
        if need(keys) <= ctx.w:
            break
        keys.remove(drop)
    widths = {k: fixed.get(k, 0.0) for k in keys}
    room = ctx.w - sum(widths.values()) - gap * (len(keys) - 1)
    widths["name"] = max(S(60), min(S(LEDGER_NAME_MAX), room))
    total = sum(widths.values()) + gap * (len(keys) - 1)
    if total > ctx.w:                               # 仍然放不下：按比例缩
        k = max(0.4, ctx.w / total)
        widths = {key: wd * k for key, wd in widths.items()}
        gap *= k
    out: dict[str, tuple[float, float]] = {}
    x = 0.0
    for key in keys:
        out[key] = (x, x + widths[key])
        x += widths[key] + gap
    return out


def _weekday(date_key: str) -> str:
    from datetime import date as _date
    try:
        return WEEKDAYS[_date.fromisoformat(str(date_key)[:10]).weekday()]
    except ValueError:
        return ""


def active_text(ms) -> str:
    """活跃时长：'3h12m' / '45m'；没有为 —。"""
    try:
        ms = float(ms or 0)
    except (TypeError, ValueError):
        ms = 0.0
    if ms <= 0:
        return "—"
    return tm_format.format_duration_compact(ms).replace(" ", "")


def _stack_bar(ops: Ops, x0: float, cy: float, width: float, h: float, series, total: float,
               ctx: Ctx, stack: str) -> None:
    """一天里各工具 / 模型占比的堆叠短条。"""
    ops.rect(x0, cy - h / 2, x0 + width, cy + h / 2, ctx.pal["track"])
    if total <= 0:
        return
    x = x0
    for s in series:
        seg = width * max(0, s.tokens) / total
        if seg <= 0:
            continue
        ops.rect(x, cy - h / 2, min(x0 + width, x + seg), cy + h / 2, ctx.color(stack, s.id))
        x += seg


def _ledger(ops: Ops, y: float, section, ctx: Ctx, points, stack: str) -> float:
    S, m, p = ctx.S, ctx.measure, ctx.pal
    rows = list(section.ledger)
    cols = ledger_columns(ctx)
    right = max(x1 for _x0, x1 in cols.values())
    ops.text(0, y + ctx.ls["bold"] / 2, "每日明细", "bold", p["ink"])
    if rows:
        ops.text(right, y + ctx.ls["bold"] / 2, f"{len(rows)} 天", "small", p["ink2"], anchor="e")
    y += ctx.ls["bold"] + S(6)
    if not rows:
        return _empty(ops, y, ctx, "暂无使用历史")
    pad = S(8)
    hh = ctx.ls["small"] + 2 * S(6)
    heads = {"date": "日期", "comp": "构成", "name": "主要模型" if stack == "model" else "主要工具",
             "msgs": "消息", "active": "活跃", "tokens": "Tokens", "cost": "成本", "delta": "环比"}
    for key, (x0, x1) in cols.items():
        if key in _LEDGER_RIGHT:
            ops.text(x1, y + hh / 2, heads[key], "small", p["ink2"], anchor="e")
        else:
            ops.text(x0, y + hh / 2, heads[key], "small", p["ink2"])
    y += hh
    ops.line((0, y, right, y), p["line"])
    by_date = {pt_.date: pt_ for pt_ in points}
    last_page = max(0, math.ceil(len(rows) / LEDGER_PAGE) - 1)
    page = max(0, min(ctx.page, last_page))
    start = page * LEDGER_PAGE
    rh = max(ctx.ls["text"], ctx.ls["num"]) + 2 * S(6)
    for r in rows[start:start + LEDGER_PAGE]:
        cy = y + rh / 2
        pt_ = by_date.get(r.date)
        series = sorted(_series_of(pt_, stack), key=lambda s: -s.tokens) if pt_ is not None else []
        day_total = sum(max(0, s.tokens) for s in series)
        tip = None
        if series and day_total > 0:
            tip = " · ".join(f"{s.label or s.id} {tm_format.format_share(s.tokens / day_total)}" for s in series[:4])
        ops.hit(-pad, y, right + pad, y + rh, ("expand", "trend", r.date), tip=tip)
        if stack == "model":
            top = series[0] if series else None
            top_id, top_label = (top.id, top.label or top.id) if top else ("", "")
        else:
            top_id, top_label = r.top_client_id, r.top_client_label
        d0, d1 = cols["date"]
        ds = tm_format.short_date(r.date)
        ops.text(d0, cy, ds, "num", p["ink"])
        wd = _weekday(r.date)
        if wd and d0 + m(ds, "num") + S(5) + m(wd, "small") <= d1 + 1:
            ops.text(d0 + m(ds, "num") + S(5), cy, wd, "small", p["ink2"])
        if "comp" in cols:
            c0, c1 = cols["comp"]
            _stack_bar(ops, c0, cy, c1 - c0, S(7), series, day_total, ctx, stack)
        t0, t1 = cols["name"]
        if top_label:
            ops.rect(t0, cy - S(4), t0 + S(8), cy + S(4), ctx.color(stack, top_id))
            ops.text(t0 + S(14), cy, truncate_text(top_label, t1 - t0 - S(14), m, "text"), "text", p["ink"])
        else:
            ops.text(t0, cy, "—", "text", p["ink2"])
        if "msgs" in cols:
            ops.text(cols["msgs"][1], cy, f"{r.messages:,}" if r.messages else "—", "num_s",
                     p["ink2"] if not r.messages else p["ink"], anchor="e")
        if "active" in cols:
            act = active_text(r.active_ms)
            ops.text(cols["active"][1], cy, act, "num_s", p["ink2"] if act == "—" else p["ink"], anchor="e")
        ops.text(cols["tokens"][1], cy, tm_format.format_compact_tokens(r.tokens), "num", p["ink"], anchor="e")
        ops.text(cols["cost"][1], cy, tm_format.format_cost(r.cost, unpriced_tokens=r.unpriced_tokens), "num",
                 p["ink"], anchor="e")
        d = r.delta_percent
        dcol = p["ink2"] if d is None or math.floor(d + 0.5) == 0 else p["ok"] if d > 0 else p["err"]
        ops.text(cols["delta"][1], cy, delta_text(d), "num_s", dcol, anchor="e")
        y += rh
        if ctx.expanded == r.date and pt_ is not None:
            y = _day_bars(ops, y, ctx, pt_, right)
    if last_page > 0:
        y += S(6)
        nh = ctx.ls["small"] + 2 * S(6)
        cy = y + nh / 2
        prev_on, next_on = page > 0, page < last_page
        ops.text(0, cy, "上一页", "small", p["ink"] if prev_on else p["ink3"])
        ops.hit(-S(4), y, m("上一页", "small") + S(4), y + nh, ("page", page - 1) if prev_on else None, hover=prev_on)
        mid = f"第 {start + 1}–{min(start + LEDGER_PAGE, len(rows))} 条，共 {len(rows)} 条"
        ops.text(right / 2, cy, mid, "small", p["ink2"], anchor="center")
        ops.text(right, cy, "下一页", "small", p["ink"] if next_on else p["ink3"], anchor="e")
        nw = m("下一页", "small")
        ops.hit(right - nw - S(4), y, right + S(4), y + nh, ("page", page + 1) if next_on else None, hover=next_on)
        y += nh
    return y


def _day_list(ops: Ops, x0: float, y: float, ctx: Ctx, title: str, series, kind: str,
              label_w: float, bar_w: float, val_w: float, pct_w: float) -> float:
    """展开日的一组：小标题 + 每行 色块 名称 短条 tokens 占比。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    lh = max(ctx.ls["small"], ctx.ls["num_s"]) + S(5)
    ops.text(x0, y + lh / 2, title, "small", p["ink2"])
    y += lh
    total = sum(max(0, s.tokens) for s in series) or 1
    top = max([1] + [s.tokens for s in series])
    for s in series[:DETAIL_ROWS]:
        cy = y + lh / 2
        color = ctx.color(kind, s.id)
        ops.rect(x0, cy - S(4), x0 + S(8), cy + S(4), color)
        lx = x0 + S(14)
        ops.text(lx, cy, truncate_text(s.label or s.id, label_w, m, "small"), "small", p["ink2"])
        bx = lx + label_w + S(8)
        ops.rect(bx, cy - S(2.5), bx + bar_w, cy + S(2.5), p["track"])
        ops.rect(bx, cy - S(2.5), bx + bar_w * max(0, s.tokens) / top, cy + S(2.5), color)
        vx = bx + bar_w + S(8) + val_w
        ops.text(vx, cy, tm_format.format_compact_tokens(s.tokens), "num_s", p["ink"], anchor="e")
        ops.text(vx + S(8) + pct_w, cy, tm_format.format_share(s.tokens / total), "num_s", p["ink2"], anchor="e")
        y += lh
    if len(series) > DETAIL_ROWS:
        ops.text(x0 + S(14), y + lh / 2, f"另 {len(series) - DETAIL_ROWS} 项", "small", p["ink2"])
        y += lh
    return y


def _day_bars(ops: Ops, y: float, ctx: Ctx, point, right: float | None = None) -> float:
    """TM day drawer：当天按工具、按模型各列一组短横条（tokens + 占比）；够宽并排，不够上下排。"""
    S, m, p = ctx.S, ctx.measure, ctx.pal
    right = ctx.w if right is None else min(ctx.w, right)
    groups = [(t, sorted(ss, key=lambda s: -s.tokens), kind)
              for t, ss, kind in (("按工具", point.clients, "client"), ("按模型", point.models, "model")) if ss]
    if not groups:
        return y
    every = [s for _t, ss, _k in groups for s in ss[:DETAIL_ROWS]]
    label_w = min(S(150), max(m(s.label or s.id, "small") for s in every))
    val_w = max(m(tm_format.format_compact_tokens(s.tokens), "num_s") for s in every)
    pct_w = max(S(30), m("100%", "num_s"))
    x0 = S(14)
    bar_w = S(DAY_BAR_MAX)
    col_w = S(14) + label_w + S(8) + bar_w + S(8) + val_w + S(8) + pct_w
    side = len(groups) > 1 and x0 + 2 * col_w + S(32) <= right
    if not side and x0 + col_w > right:
        bar_w = max(S(24), bar_w - (x0 + col_w - right))
        col_w = S(14) + label_w + S(8) + bar_w + S(8) + val_w + S(8) + pct_w
    y0 = y + S(4)
    pad = S(6)
    start = len(ops.items)
    if side:
        bottoms = [_day_list(ops, x0 + i * (col_w + S(32)), y0 + pad, ctx, t, ss, k, label_w, bar_w, val_w, pct_w)
                   for i, (t, ss, k) in enumerate(groups)]
        y1 = max(bottoms)
    else:
        y1 = y0 + pad
        for i, (t, ss, k) in enumerate(groups):
            if i:
                y1 += S(4)
            y1 = _day_list(ops, x0, y1, ctx, t, ss, k, label_w, bar_w, val_w, pct_w)
    y1 += pad
    # 底色铺在最前面（画在内容下层）
    ops.items.insert(start, ("rect", (0, y0, right, y1), {"fill": p["sunken"], "outline": "", "width": 0}))
    return y1 + S(4)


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
    if (sid != "quota" and section is not None and getattr(section, "status", "") == "unsupported"
            and not getattr(section, "rows", ())):
        # 该周期不提供此明细：只占标题一行，提示跟在标题后面
        hx = title_w + S(14)
        ops.text(hx, cy, truncate_text(_status_text("unsupported"), ctx.w - hx, ctx.measure, "small"),
                 "small", p["ink2"])
        ops.h = int(math.ceil(top + th + S(12)))
        return ops
    if sid == "trend" and section is not None and section.status == "ready" and section.points:
        cw = trend_controls_width(ctx)
        if title_w + S(16) + cw <= ctx.w:
            _trend_controls(ops, cy, ctx, ctx.w)
        else:                                   # 太窄：控件挪到标题下一行
            _trend_controls(ops, y + th / 2, ctx, ctx.w)
            y += th + S(8)
    elif sid == "quota" and section is not None and section.accounts:
        ops.text(quota_columns(_quota_rows(section, ctx), ctx)["value_x"], cy, "剩余", "small", p["ink2"])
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


def _content_right(ops: Ops, w: float, S) -> float:
    """卡片内容真正用到的右边界；贴着内容宽跟着伸缩的东西（右对齐的"部分数据"、分隔线）不算。"""
    right = 0.0
    for kind, coords, opts in ops.items:
        if kind == "rect":
            r = coords[2]
        elif kind == "text":
            x = coords[0]
            anchor = opts.get("anchor", "w")
            adv = opts.get("_adv", 0.0)
            if anchor == "e":
                if x >= w - 0.5:
                    continue
                r = x
            elif anchor == "center":
                r = x + adv / 2
            else:
                r = x + adv
        elif kind == "line":
            xs = coords[0::2]
            r = max(xs)
            if r >= w - S(8) - 0.5:
                continue
        elif kind == "icon":
            r = coords[0] + opts["px"] / 2
        else:
            continue
        right = max(right, r)
    return right


def fit_card(sid: str, section, ctx: Ctx, min_w: float = 0) -> tuple[Ops, int]:
    """按内容自然宽度排卡片：先按最大内容宽 ctx.w 排一遍，量出最右边；更窄就按那个宽度重排。
    返回 (ops, 内容宽)。趋势图的图表是流式的，直接用满宽。"""
    from dataclasses import replace
    full = build_card(sid, section, ctx)
    if sid == "trend" or ctx.w <= min_w:
        return full, int(ctx.w)
    # 文字宽度靠 ctx.measure 重新量（Ops 只存了文本与字体名）
    for i, (kind, coords, opts) in enumerate(full.items):
        if kind == "text":
            opts["_adv"] = ctx.measure(opts["text"], opts["font"])
    need = math.ceil(_content_right(full, ctx.w, ctx.S))
    for it in full.items:
        it[2].pop("_adv", None)
    need = max(int(min_w), need)
    if need >= ctx.w - ctx.S(2):
        return full, int(ctx.w)
    full_texts = [o["text"] for k, _c, o in full.items if k == "text"]

    def attempt(w: int):
        ops = build_card(sid, section, replace(ctx, w=w))
        for kind, coords, opts in ops.items:
            if kind == "text":
                opts["_adv"] = ctx.measure(opts["text"], opts["font"])
        again = math.ceil(_content_right(ops, w, ctx.S))
        for it in ops.items:
            it[2].pop("_adv", None)
        same = [o["text"] for k, _c, o in ops.items if k == "text"] == full_texts
        return ops, again <= w and same

    ops, ok = attempt(need)
    if ok:
        return ops, int(need)
    # 右对齐列没算进 need，缩窄后左侧标签被多省略了：二分找"文字与满宽完全一致"的最小宽度
    lo, hi = need, int(ctx.w)
    best = None
    while hi - lo > 1:
        mid = (lo + hi) // 2
        o2, ok2 = attempt(mid)
        if ok2:
            hi, best = mid, o2
        else:
            lo = mid
    if best is None:
        return full, int(ctx.w)
    return best, int(hi)


def section_of(data, sid: str):
    """DetailData 上的板块字段名就是板块 id。"""
    return None if data is None else getattr(data, sid, None)
