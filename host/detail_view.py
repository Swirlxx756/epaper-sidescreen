"""数据明细：用一个 tk.Canvas 自绘全部表格（不用 Treeview，也不在 Canvas 里嵌子控件）。

上半部分是布局纯函数：文字测量函数由调用方注入（measure(text, kind) -> 像素，kind = "text"/"bold"/"small"），
不依赖 Tk，可以直接单测。下半部分 DetailView 只负责把布局画到 Canvas 上、处理滚动 / 悬停 / 吸顶表头。

section 字段见 detail_tables：title / columns / rows / align / note，可选 groups / short / merge / tones。
"""
from __future__ import annotations

import bisect
import math
import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Callable

ELLIPSIS = "…"
WEAK_VALUES = frozenset({"0", "$0.00", "—", ""})      # 弱化显示，让有值的数字突出
TOTAL_LABEL = "合计"
_TOKEN_RE = re.compile(r"^(-?\d{1,3}(?:,\d{3})+)(.*)$")   # 千分位整数（可带“（跨天）”这类后缀）
_UNITS = ("K", "M", "B", "T")

# 降级档位：宽表放不下时依次尝试
LEVEL_NATURAL, LEVEL_TIGHT, LEVEL_COMPACT, LEVEL_TRUNCATE, LEVEL_SCROLL = range(5)

Measure = Callable[[str, str], float]


# ---------------------------------------------------------------- 纯函数：数字 / 文字

def compact_number(n: int) -> str:
    """紧凑数字：<1000 原样；否则 4 位有效数字 + K/M/B/T，去掉多余的 0 但至少留一位小数。
    345,348,638 -> 345.3M；20,927,994,058 -> 20.93B；999,999 -> 1.0M（进位到下一个单位）。"""
    n = int(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    if n < 1000:
        return f"{sign}{n}"
    unit = 0
    value = Decimal(n) / 1000
    while True:
        digits = len(str(int(value))) if value >= 1 else 1
        q = Decimal(1).scaleb(-max(0, 4 - digits))
        text = str(value.quantize(q, rounding=ROUND_HALF_UP))
        if Decimal(text) >= 1000 and unit < len(_UNITS) - 1:
            value /= 1000
            unit += 1
            continue
        break
    if "." in text:
        text = text.rstrip("0")
        if text.endswith("."):
            text += "0"
    return f"{sign}{text}{_UNITS[unit]}"


def compact_cell(cell: str) -> str | None:
    """千分位整数单元格的紧凑写法（只在确实更短时返回，否则 None）。"""
    m = _TOKEN_RE.match(cell)
    if not m:
        return None
    short = compact_number(int(m.group(1).replace(",", ""))) + m.group(2)
    return short if len(short) < len(cell) else None


def is_weak(cell: str) -> bool:
    return cell.strip() in WEAK_VALUES


def truncate_text(text: str, max_w: float, measure: Measure, kind: str = "text") -> str:
    """超过 max_w 就截断并补省略号（二分查找最长前缀）。"""
    if measure(text, kind) <= max_w:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid] + ELLIPSIS, kind) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + ELLIPSIS if lo else ELLIPSIS


def _tokens_for_wrap(text: str) -> list[str]:
    """换行单位：连续的 ASCII 非空白字符算一个词，其余（中文、空白）逐字。"""
    out: list[str] = []
    word = ""
    for ch in text:
        if ord(ch) < 128 and not ch.isspace():
            word += ch
            continue
        if word:
            out.append(word)
            word = ""
        out.append(ch)
    if word:
        out.append(word)
    return out


def wrap_text(text: str, max_w: float, measure: Measure, kind: str = "small") -> list[str]:
    """按宽度贪心换行（逐字测量并缓存，不依赖 Tk 的换行规则）。"""
    if not text:
        return []
    max_w = max(1.0, max_w)

    def width(s: str) -> float:
        return sum(measure(ch, kind) for ch in s)

    lines: list[str] = []
    line, line_w = "", 0.0
    for tok in _tokens_for_wrap(text):
        tw = width(tok)
        if tok == "\n":
            lines.append(line)
            line, line_w = "", 0.0
            continue
        if line_w + tw <= max_w:
            line += tok
            line_w += tw
            continue
        if tok.isspace():
            lines.append(line)
            line, line_w = "", 0.0
            continue
        if tw > max_w:                       # 一个词比整行还宽：按字拆
            for ch in tok:
                cw = measure(ch, kind)
                if line_w + cw > max_w and line:
                    lines.append(line)
                    line, line_w = "", 0.0
                line += ch
                line_w += cw
            continue
        lines.append(line)
        line, line_w = tok, tw
    if line:
        lines.append(line)
    return [ln.strip() for ln in lines if ln.strip()]


# ---------------------------------------------------------------- 纯函数：表格布局

@dataclass(frozen=True)
class Metrics:
    pad: int = 10            # 普通列内边距（单侧）
    pad_tight: int = 5       # 收紧后的列内边距
    card_pad: int = 12       # 卡片内边距
    gap: int = 12            # 卡片间距
    margin: int = 4          # 画布四周留白
    row_h: int = 26
    head_h: int = 22         # 每层表头高度
    title_h: int = 24
    note_h: int = 18         # 说明文字行高
    note_gap: int = 4
    table_gap: int = 8       # 标题 / 说明与表格之间
    min_text: int = 70       # 文本列截断后的最小宽度


def make_metrics(S: Callable[[float], int], text_ls: int, bold_ls: int, small_ls: int) -> Metrics:
    return Metrics(pad=S(9), pad_tight=S(4), card_pad=S(12), gap=S(12), margin=S(4),
                   row_h=max(S(24), int(text_ls * 1.5)), head_h=max(S(20), int(bold_ls * 1.3)),
                   title_h=max(S(20), int(bold_ls * 1.35)), note_h=max(S(14), int(small_ls * 1.2)),
                   note_gap=S(4), table_gap=S(8), min_text=S(56))


@dataclass
class Table:
    """一张表规整后的数据（与布局无关）。"""
    title: str
    columns: list[str]
    short: list[str]
    rows: list[list[str]]
    align: list[str]
    note: str
    groups: list[tuple[str, int, int]]       # (组标题, 起始列, 结束列不含)；标题为空 = 单列不分组
    two_level: bool
    tones: list[list[str]]
    merge: list[int]
    display: list[list[str]]                 # 合并后的显示文字（重复的厂商/计划置空）
    sep_before: set[int]                     # 这些行上方画分隔线
    total_rows: set[int]
    empty: bool = False


def normalize(sec: dict) -> Table:
    columns = [str(c) for c in (sec.get("columns") or ["—"])]
    n = len(columns)
    raw_rows = [list(r) for r in (sec.get("rows") or [])]
    empty = not raw_rows
    rows = [[("" if i >= len(r) or r[i] is None else str(r[i])) for i in range(n)] for r in raw_rows] or [["—"] * n]
    raw_align = list(sec.get("align") or [])
    if raw_align:
        align = [("e" if a == "e" else "w") for a in raw_align][:n]
        align += ["e"] * (n - len(align))
    else:
        align = ["w"] + ["e"] * (n - 1)
    short = [str(s) for s in (sec.get("short") or [])]
    if len(short) != n:
        short = list(columns)
    groups: list[tuple[str, int, int]] = []
    pos = 0
    for item in sec.get("groups") or []:
        try:
            label, span = str(item[0]), int(item[1])
        except (TypeError, ValueError, IndexError):
            groups = []
            break
        if span <= 0 or pos + span > n:
            groups = []
            break
        groups.append((label, pos, pos + span))
        pos += span
    if pos != n:
        groups = []
    if not groups:
        groups = [("", i, i + 1) for i in range(n)]
    two_level = any(label for label, _s, _e in groups)
    tones_in = sec.get("tones") or []
    tones = []
    for r in range(len(rows)):
        t = list(tones_in[r]) if r < len(tones_in) and isinstance(tones_in[r], (list, tuple)) else []
        tones.append([str(t[i]) if i < len(t) and t[i] else "" for i in range(n)])
    merge = sorted({int(i) for i in (sec.get("merge") or []) if 0 <= int(i) < n})
    display = [list(r) for r in rows]
    sep_before: set[int] = set()
    if merge and not empty:
        for r in range(1, len(rows)):
            if rows[r][0] != rows[r - 1][0]:
                sep_before.add(r)
            for i in merge:
                if all(rows[r][j] == rows[r - 1][j] for j in range(i + 1)):
                    display[r][i] = ""
    total_rows = {r for r, row in enumerate(rows) if row and row[0] == TOTAL_LABEL} if not empty else set()
    for r in total_rows:
        if r > 0:
            sep_before.add(r)
        if r + 1 < len(rows):
            sep_before.add(r + 1)
    return Table(str(sec.get("title") or ""), columns, short, rows, align, str(sec.get("note") or ""),
                 groups, two_level, tones, merge, display, sep_before, total_rows, empty)


@dataclass
class TableLayout:
    table: Table
    level: int
    col_w: list[int]
    cells: list[list[str]]       # 最终显示文字（可能紧凑 / 截断）
    table_w: int
    card_w: int
    card_h: int
    note_lines: list[str]
    head_rows: int
    pad: int
    # 卡片内的相对位置
    note_top: int = 0
    head_top: int = 0
    rows_top: int = 0
    altered: set = field(default_factory=set)   # (r, c)：显示值和原值不同

    @property
    def head_h_total(self) -> int:
        return self.rows_top - self.head_top

    def signature(self) -> tuple:
        return (self.level, tuple(self.col_w), self.card_w, self.card_h)


def _cell_kind(t: Table, r: int) -> str:
    return "bold" if r in t.total_rows else "text"


def _content_widths(t: Table, cells: list[list[str]], measure: Measure) -> list[float]:
    n = len(t.columns)
    widths = [measure(t.short[i], "bold") for i in range(n)]
    for r, row in enumerate(cells):
        kind = _cell_kind(t, r)
        for i in range(n):
            if row[i]:
                w = measure(row[i], kind)
                if w > widths[i]:
                    widths[i] = w
    return widths


def column_widths(t: Table, content: list[float], pad: int, measure: Measure) -> list[int]:
    """每列宽 = 内容（含表头）+ 两侧内边距；分组标题比组内列总宽还宽时把差额平摊进组内各列。"""
    col = [int(math.ceil(w)) + 2 * pad for w in content]
    for label, s, e in t.groups:
        if not label:
            continue
        need = int(math.ceil(measure(label, "bold"))) + 2 * pad
        have = sum(col[s:e])
        if have < need:
            extra = need - have
            span = e - s
            for k, i in enumerate(range(s, e)):
                col[i] += extra // span + (1 if k < extra % span else 0)
    return col


_NUMERIC_RE = re.compile(r"^[\d\s.,:/%+\-—$¥()]*$")


def _numeric_column(t: Table, col: int) -> bool:
    """整列都是数字 / 日期 / 时间这类（没有字母、汉字）的左对齐列也不截断。"""
    return all(_NUMERIC_RE.match(row[col]) for row in t.rows)


def _header_floor(t: Table, measure: Measure) -> list[float]:
    return [measure(t.short[i], "bold") for i in range(len(t.columns))]


@dataclass
class Variants:
    """与可用宽度无关、可按 section 缓存的中间结果。"""
    title_w: int
    base_content: list[float]
    compact_cells: list[list[str]]
    compact_content: list[float]
    altered_compact: set


def table_variants(t: Table, measure: Measure) -> Variants:
    n = len(t.columns)
    compact_cells = [list(r) for r in t.display]
    altered = set()
    for r, row in enumerate(compact_cells):
        for i in range(n):
            if t.align[i] == "e" and row[i]:
                short = compact_cell(row[i])
                if short is not None:
                    row[i] = short
                    altered.add((r, i))
    return Variants(int(math.ceil(measure(t.title, "bold"))), _content_widths(t, t.display, measure),
                    compact_cells, _content_widths(t, compact_cells, measure), altered)


def shrink_to_fit(content: list[float], lows: dict[int, float], excess: float) -> list[float]:
    """文本列“削峰”：先削最宽的列，直到总共省出 excess；每列不低于 lows[i]。返回新内容宽度。"""
    out = list(content)
    if excess <= 0 or not lows:
        return out

    def saved(cap: float) -> float:
        return sum(max(0.0, content[i] - max(cap, low)) for i, low in lows.items())

    if saved(0) <= excess:
        for i, low in lows.items():
            out[i] = min(content[i], low)
        return out
    lo, hi = 0, int(math.ceil(max(content[i] for i in lows)))
    while lo < hi:                     # 最大的 cap 使 saved(cap) >= excess
        mid = (lo + hi + 1) // 2
        if saved(mid) >= excess:
            lo = mid
        else:
            hi = mid - 1
    for i, low in lows.items():
        out[i] = min(content[i], max(lo, low))
    return out


def plan_table(sec: dict | Table, measure: Measure, m: Metrics, avail: float,
               variants: Variants | None = None) -> TableLayout:
    """按可用宽度选档位：① 正常 ② 收紧内边距 ③ token 大数紧凑 ④ 文本列省略号 ⑤ 横向滚动。
    数字列和表头永远按完整宽度给，不截断。"""
    t = sec if isinstance(sec, Table) else normalize(sec)
    n = len(t.columns)
    v = variants or table_variants(t, measure)
    title_w = v.title_w
    compact_cells = v.compact_cells

    def card_w_of(col: list[int]) -> int:
        return max(sum(col), title_w) + 2 * m.card_pad

    chosen = None
    attempts = ((LEVEL_NATURAL, t.display, v.base_content, m.pad, set()),
                (LEVEL_TIGHT, t.display, v.base_content, m.pad_tight, set()),
                (LEVEL_COMPACT, compact_cells, v.compact_content, m.pad_tight, v.altered_compact))
    for level, cells, content, pad, altered in attempts:
        col = column_widths(t, content, pad, measure)
        if card_w_of(col) <= avail:
            chosen = (level, cells, pad, col, altered)
            break
    if chosen is None:
        pad = m.pad_tight
        content = v.compact_content
        floor = _header_floor(t, measure)
        col = column_widths(t, content, pad, measure)
        excess = card_w_of(col) - avail
        text_cols = [i for i in range(n) if t.align[i] == "w" and not _numeric_column(t, i)]
        lows = {i: max(floor[i], min(content[i], m.min_text)) for i in text_cols}
        new_content = shrink_to_fit(content, lows, excess)
        altered_compact = v.altered_compact
        cells = [list(r) for r in compact_cells]
        altered = set(altered_compact)
        for i in text_cols:
            if new_content[i] < content[i]:
                limit = int(new_content[i])
                for r, row in enumerate(cells):
                    if row[i]:
                        cut_text = truncate_text(row[i], limit, measure, _cell_kind(t, r))
                        if cut_text != row[i]:
                            row[i] = cut_text
                            altered.add((r, i))
        content = _content_widths(t, cells, measure)
        col = column_widths(t, content, pad, measure)
        level = LEVEL_TRUNCATE if card_w_of(col) <= avail else LEVEL_SCROLL
        chosen = (level, cells, pad, col, altered)

    level, cells, pad, col, altered = chosen
    table_w = sum(col)
    card_w = card_w_of(col)
    inner_w = card_w - 2 * m.card_pad
    note_lines = wrap_text(t.note, inner_w, measure, "small")
    head_rows = 2 if t.two_level else 1
    y = m.card_pad + m.title_h
    note_top = y
    if note_lines:
        y += m.note_gap + len(note_lines) * m.note_h
    y += m.table_gap
    head_top = y
    rows_top = head_top + head_rows * m.head_h
    card_h = rows_top + len(cells) * m.row_h + m.card_pad
    return TableLayout(t, level, col, cells, table_w, card_w, card_h, note_lines, head_rows, pad,
                       note_top=note_top, head_top=head_top, rows_top=rows_top, altered=altered)


def keep_layout(old: TableLayout, new: TableLayout, avail: float, slack: int) -> bool:
    """拖窗口时的迟滞：同在“截断”档、旧布局仍放得下、且新布局只宽出不到 slack 像素，就沿用旧布局。"""
    return (old.level == new.level == LEVEL_TRUNCATE and old.card_w <= avail
            and new.card_w - old.card_w < slack)


def flow_layout(sizes: list[tuple[int, int]], avail: float, gap: int) -> tuple[list[tuple[int, int]], int, int]:
    """流式排版：按原顺序从左到右放，放不下换行；同一排顶部对齐。返回 (各卡片左上角, 总宽, 总高)。"""
    pos: list[tuple[int, int]] = []
    x = y = row_h = 0
    total_w = 0
    for w, h in sizes:
        if x > 0 and x + w > avail:
            y += row_h + gap
            x = row_h = 0
        pos.append((x, y))
        total_w = max(total_w, x + w)
        x += w + gap
        row_h = max(row_h, h)
    return pos, total_w, (y + row_h if sizes else 0)


def col_edges(col_w: list[int]) -> list[int]:
    edges = [0]
    for w in col_w:
        edges.append(edges[-1] + w)
    return edges


def column_at(edges: list[int], x: float) -> int:
    """x（相对表格左边）落在哪一列；不在表格内返回 -1。"""
    if x < 0 or x >= edges[-1]:
        return -1
    return bisect.bisect_right(edges, x) - 1


def group_of(t: Table, col: int) -> tuple[str, int, int]:
    for g in t.groups:
        if g[1] <= col < g[2]:
            return g
    return ("", col, col + 1)


def key_columns(t: Table) -> list[int]:
    """行标签列：开头连续的左对齐、不分组的列（最多 3 列）。"""
    out = []
    for i in range(len(t.columns)):
        if t.align[i] != "w" or group_of(t, i)[0]:
            break
        out.append(i)
        if len(out) == 3:
            break
    return out


def column_label(t: Table, col: int) -> list[str]:
    label = group_of(t, col)[0]
    return [label, t.short[col]] if label else [t.short[col]]


def tip_lines(t: Table, r: int, c: int) -> tuple[str, str]:
    """悬停提示：第一行“行标签 · 分组 · 列名”，第二行完整值。"""
    parts = [t.rows[r][j] for j in key_columns(t) if j != c and t.rows[r][j]]
    head = " · ".join(parts + column_label(t, c))
    value = t.rows[r][c] or "（空）"
    return head, value


def place_tip(px: float, py: float, tw: float, th: float, view: tuple[float, float, float, float],
              off: float = 14) -> tuple[float, float]:
    """提示框放在指针右下；贴右 / 下边就翻到左 / 上；最后夹在可视区内。"""
    left, top, right, bottom = view
    x = px + off
    y = py + off
    if x + tw > right:
        x = px - off - tw
    if y + th > bottom:
        y = py - off - th
    x = max(left, min(x, right - tw))
    y = max(top, min(y, bottom - th))
    return x, y


def fit_tip_lines(lines: tuple[str, str], max_w: float, measure: Measure) -> tuple[str, str]:
    """提示框比可视区还宽时把两行各自截断（省略号），保证提示框不超出可视区。"""
    l1, l2 = lines
    max_w = max(1.0, max_w)
    return truncate_text(l1, max_w, measure, "small"), (truncate_text(l2, max_w, measure, "bold") if l2 else l2)


def section_signature(sec: dict) -> str:
    keys = ("title", "columns", "rows", "align", "note", "groups", "short", "merge", "tones")
    return repr(tuple(sec.get(k) for k in keys))


EMPTY_SECTION = {"title": "数据明细", "columns": ["状态"], "rows": [["还没有 Token Monitor 快照"]],
                 "align": ["w"], "note": ""}


# ---------------------------------------------------------------- Canvas 视图

# 图层（从下到上）：卡片底/斑马纹/分隔线 < 悬停底色 < 数据文字 < 表头底 < 表头悬停 < 表头文字 < 提示框
LAYERS = ("L0", "L1", "L2", "L3", "L4", "L5", "L6")


@dataclass
class _Card:
    sig: str
    layout: TableLayout
    x: int = 0
    y: int = 0
    off: int = 0             # 吸顶表头当前下移量
    tag: str = ""
    htag: str = ""
    items: dict = field(default_factory=dict)   # key -> (item id, 上次的选项)
    pending: bool = False    # 还没画（首次构建时在视区外）


class DetailView:
    """数据明细画布。gui 只需创建它、传主题颜色 / 字体 / S()，然后调用 update(sections)。"""

    RESIZE_DELAY_MS = 90
    SETTLE_DELAY_MS = 400
    PENDING_DELAY_MS = 30

    def __init__(self, parent, *, fonts: dict, palette: dict, S: Callable[[float], int]):
        import tkinter as tk
        from tkinter import ttk

        view = self

        class _Canvas(tk.Canvas):
            """滚动视图变化时同步吸顶表头 / 悬停（在 Tk 重绘之前完成，一次滚动只重绘一次）。"""

            def yview(self, *args):
                res = super().yview(*args)
                if args:
                    view._on_view_changed()
                return res

            def xview(self, *args):
                res = super().xview(*args)
                if args:
                    view._on_view_changed()
                return res

            def yview_moveto(self, fraction):
                self.yview("moveto", fraction)

            def yview_scroll(self, number, what):
                self.yview("scroll", number, what)

            def xview_moveto(self, fraction):
                self.xview("moveto", fraction)

            def xview_scroll(self, number, what):
                self.xview("scroll", number, what)

        self.fonts = fonts
        self.p = palette
        self.S = S
        self.m = make_metrics(S, fonts["text"].metrics("linespace"), fonts["bold"].metrics("linespace"),
                              fonts["small"].metrics("linespace"))
        self._measure_cache: dict[tuple[str, str], int] = {}
        self._prep_cache: dict[str, tuple[Table, Variants]] = {}
        self.cards: dict[str, _Card] = {}
        self.order: list[str] = []
        self._seq = 0
        self._sigs: list[str] | None = None
        self._sections: list[dict] = []
        self._avail = 0
        self._content = (0, 0)
        self._region: tuple | None = None
        self._resize_job = None
        self._settle_job = None
        self._pending_job = None
        self._paused = False
        self._need_relayout = False
        self._loose = False
        self._hover_key = None
        self._pointer: tuple[int, int] | None = None
        self.stats = {"builds": 0, "moves": 0, "relayouts": 0}

        canvas = _Canvas(parent, highlightthickness=0, background=palette["bg"], borderwidth=0,
                         yscrollincrement=max(1, self.m.row_h), xscrollincrement=max(1, S(40)))
        self.vbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        self.hbar = ttk.Scrollbar(parent, orient="horizontal", command=canvas.xview)
        canvas.configure(yscrollcommand=self.vbar.set, xscrollcommand=self.hbar.set)
        canvas.grid(row=0, column=0, sticky="nsew")
        self.vbar.grid(row=0, column=1, sticky="ns")
        self.hbar.grid(row=1, column=0, sticky="ew")
        self.hbar.grid_remove()
        self._hbar_shown = False
        self.canvas = canvas
        self._make_hover_items()
        canvas.bind("<Configure>", self._on_configure)
        canvas.bind("<Motion>", self._on_motion)
        canvas.bind("<Leave>", self._on_leave)
        canvas.bind("<Destroy>", self._on_destroy, add="+")
        # 切标签页时 Notebook 只 unmap 父 Frame；最小化时是顶层窗口。
        self._parent = parent
        for widget in (canvas, parent):
            widget.bind("<Unmap>", self._on_unmap, add="+")
            widget.bind("<Map>", self._on_map, add="+")
        try:
            canvas.winfo_toplevel().bind("<Map>", self._on_map, add="+")
        except Exception:  # noqa: BLE001
            pass

    # -- 测量 ---------------------------------------------------------------
    def measure(self, text: str, kind: str = "text") -> int:
        """逐字测量再求和（Tk/GDI 不做字距调整，和整串测量结果一致），字宽缓存：
        font.measure 每次 ~0.1 ms，逐串测量会占掉大半首次渲染时间。"""
        cache = self._measure_cache
        font = self.fonts[kind]
        total = 0
        for ch in text:
            key = (ch, kind)
            w = cache.get(key)
            if w is None:
                o = ord(ch)        # 中日韩表意字 / 全角标点在雅黑里等宽：用一个代表字测一次
                rep = "中" if (0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF01 <= o <= 0xFF5E) else ch
                rkey = (rep, kind)
                w = cache.get(rkey)
                if w is None:
                    w = cache[rkey] = font.measure(rep)
                cache[key] = w
            total += w
        return total

    def _prepared(self, sec: dict, sig: str) -> tuple[Table, Variants]:
        got = self._prep_cache.get(sig)
        if got is None:
            t = normalize(sec)
            got = (t, table_variants(t, self.measure))
            if len(self._prep_cache) > 64:
                self._prep_cache.clear()
            self._prep_cache[sig] = got
        return got

    # -- 公共接口 -----------------------------------------------------------
    def update(self, sections: list[dict]) -> bool:
        """数据没变返回 False（零重绘）；否则只重画变化了的卡片，其余用 canvas.move 挪位。"""
        sections = list(sections) or [EMPTY_SECTION]
        sigs = [section_signature(s) for s in sections]
        if sigs == self._sigs:
            return False
        self._sigs = sigs
        self._sections = sections
        self._avail = self._avail_width()
        self._sync(sections, sigs, force_titles=set())
        return True

    def card_count(self) -> int:
        return len(self.cards)

    # -- 可见性 / 生命周期 ---------------------------------------------------
    def _viewable(self) -> bool:
        try:
            return bool(self.canvas.winfo_exists()) and bool(self.canvas.winfo_viewable())
        except Exception:  # noqa: BLE001
            return False

    def _cancel(self, attr: str) -> bool:
        job = getattr(self, attr)
        if job is None:
            return False
        setattr(self, attr, None)
        try:
            self.canvas.after_cancel(job)
        except Exception:  # noqa: BLE001
            pass
        return True

    def cancel_jobs(self) -> None:
        """取消全部定时器（销毁 / 退出时调用）。"""
        for attr in ("_resize_job", "_settle_job", "_pending_job"):
            self._cancel(attr)

    def pause(self) -> None:
        """页面不可见：停掉补画 / 重排定时器、收起悬停，等重新可见再继续（不在隐藏页空转）。"""
        resized = self._cancel("_resize_job") | self._cancel("_settle_job")
        self._cancel("_pending_job")
        self._need_relayout = self._need_relayout or resized
        self._paused = True
        self._pointer = None
        self._hide_hover()

    def resume(self) -> None:
        """页面重新可见：补上暂停期间的重排，继续补画离屏卡片。"""
        if not self._paused or not self._viewable():
            return
        self._paused = False
        if self._sigs is None:
            return
        if self._need_relayout or self._avail_width() != self._avail or self._loose:
            self._need_relayout = False
            self._relayout(settle=True)
        self._schedule_pending()

    def _on_unmap(self, event) -> None:
        if event.widget in (self.canvas, self._parent):
            self.pause()

    def _on_map(self, event) -> None:
        if self._paused:
            self.resume()

    def _on_destroy(self, event) -> None:
        if event.widget is self.canvas:
            self.cancel_jobs()

    def scroll_wheel(self, event) -> None:
        delta = getattr(event, "delta", 0) or 0
        if not delta:
            return
        steps = int(-delta / 120) or (-1 if delta > 0 else 1)
        shift = bool(getattr(event, "state", 0) & 0x0001)
        if shift:
            if self._content[0] > self.canvas.winfo_width():
                self.canvas.xview_scroll(steps, "units")
        elif self._content[1] > self.canvas.winfo_height():
            self.canvas.yview_scroll(steps, "units")

    # -- 布局同步 -----------------------------------------------------------
    def _avail_width(self) -> int:
        """可用宽度向下取整到 S(8) 的倍数：拖窗口时小幅变化不触发重排（偏保守，卡片不会超出视区）。"""
        w = self.canvas.winfo_width()
        if w <= 1:
            w = self.canvas.winfo_reqwidth()
        q = max(1, self.S(8))
        avail = w - 2 * self.m.margin
        return max(self.S(200), avail - avail % q)

    def _sync(self, sections: list[dict], sigs: list[str], force_titles: set[str], allow_keep: bool = False) -> None:
        m = self.m
        self._loose = False
        titles = [str(s.get("title") or "") for s in sections]
        for title in list(self.cards):
            if title not in titles:
                self.canvas.delete(self.cards.pop(title).tag)
        layouts: dict[str, tuple[TableLayout, bool]] = {}
        for sec, sig, title in zip(sections, sigs, titles):
            card = self.cards.get(title)
            table, variants = self._prepared(sec, sig)
            lay = plan_table(table, self.measure, m, self._avail, variants)
            if card is None or card.sig != sig or title in force_titles:
                rebuild = True
            elif card.layout.signature() == lay.signature():
                rebuild = False
            elif allow_keep and keep_layout(card.layout, lay, self._avail, self.S(64)):
                lay, rebuild = card.layout, False       # 截断档位只差几十像素：沿用旧布局，拖窗口时不反复重建
                self._loose = True
            else:
                rebuild = True
            layouts[title] = (lay, rebuild)
        pos, total_w, total_h = flow_layout([(layouts[t][0].card_w, layouts[t][0].card_h) for t in titles],
                                            self._avail, m.gap)
        built = False
        c = self.canvas
        margin = self.S(300)
        near_top, near_bottom = c.canvasy(0) - margin, c.canvasy(max(c.winfo_height(), 1)) + margin
        for (title, sig), (px, py) in zip(zip(titles, sigs), pos):
            lay, rebuild = layouts[title]
            x, y = px + m.margin, py + m.margin
            card = self.cards.get(title)
            if card is None:
                self._seq += 1
                card = _Card(sig, lay, x, y, 0, f"c{self._seq}", f"h{self._seq}")
                self.cards[title] = card
                if y > near_bottom or y + lay.card_h < near_top:
                    card.pending = True         # 首次构建时视区外的卡片稍后再画，先让可见部分出来
                else:
                    built |= self._render_card(card)
            elif card.pending:
                card.sig, card.layout, card.x, card.y = sig, lay, x, y
            elif rebuild:                       # 原地重画：已有 item 只改坐标 / 变了的文字
                card.sig, card.layout, card.x, card.y, card.off = sig, lay, x, y, 0
                built |= self._render_card(card)
            elif (card.x, card.y) != (x, y):
                self.canvas.move(card.tag, x - card.x, y - card.y)
                card.x, card.y = x, y
                self.stats["moves"] += 1
        self.order = titles
        if built:
            self._raise_layers()
        self._set_content(total_w + 2 * m.margin, total_h + 2 * m.margin)
        self._update_sticky()
        self._refresh_hover()
        self._schedule_pending()

    def _raise_layers(self) -> None:
        for layer in LAYERS[1:]:
            self.canvas.tag_raise(layer)

    def _schedule_pending(self) -> None:
        if self._paused:
            return
        if self._pending_job is None and any(card.pending for card in self.cards.values()):
            self._pending_job = self.canvas.after(self.PENDING_DELAY_MS, self._build_pending)

    def _build_pending(self, only_visible: bool = False) -> None:
        """补画视区外还没画的卡片：定时器里一次一张；滚动到它们时立刻画。页面不可见就暂停。"""
        if not only_visible:
            self._pending_job = None
        if not self._viewable():
            self.pause()
            return
        c = self.canvas
        top, bottom = c.canvasy(0), c.canvasy(max(c.winfo_height(), 1))
        built = False
        for title in self.order:
            card = self.cards.get(title)
            if card is None or not card.pending:
                continue
            visible = card.y < bottom and card.y + card.layout.card_h > top
            if only_visible and not visible:
                continue
            card.pending = False
            self._render_card(card)
            built = True
            if not only_visible:
                break
        if built:
            self._raise_layers()
            self._update_sticky()
        if not only_visible:
            self._schedule_pending()

    def _set_content(self, w: int, h: int) -> None:
        self._content = (w, h)
        cw = max(1, self.canvas.winfo_width())
        region = (0, 0, max(w, 1), max(h, 1))
        if region != self._region:          # 滚动区域没变就不碰（会连带重画 sv-ttk 滚动条）
            self._region = region
            self.canvas.configure(scrollregion=region)
        need_h = w > cw
        if need_h != self._hbar_shown:
            self._hbar_shown = need_h
            if need_h:
                self.hbar.grid()
            else:
                self.hbar.grid_remove()
                self.canvas.xview_moveto(0)

    def _on_configure(self, event) -> None:
        if self._sigs is None:
            return
        if self._paused:
            self._need_relayout = True
            return
        c = self.canvas
        self._cancel("_resize_job")
        self._cancel("_settle_job")
        self._resize_job = c.after(self.RESIZE_DELAY_MS, self._relayout)
        self._settle_job = c.after(self.SETTLE_DELAY_MS, lambda: self._relayout(settle=True))

    def _relayout(self, settle: bool = False) -> None:
        """窗口尺寸变了：可用宽度变化导致档位 / 换行变化时才动；否则只更新滚动条。
        拖动中（settle=False）允许沿用差不多的截断布局；停下后（settle=True）按精确宽度再排一次。"""
        if settle:
            self._settle_job = None
        else:
            self._resize_job = None
        if not self._viewable():
            self._need_relayout = True
            self.pause()
            return
        avail = self._avail_width()
        if avail != self._avail or (settle and self._loose):
            self._avail = avail
            self.stats["relayouts"] += 1
            self._sync(self._sections, self._sigs or [], force_titles=set(), allow_keep=not settle)
        else:
            self._set_content(*self._content)
            self._update_sticky()
            self._refresh_hover()       # 只改了高度：悬停 / 提示按新视区重新定位或收起

    # -- 绘制 ---------------------------------------------------------------
    def _render_card(self, card: _Card) -> bool:
        """按 key 画卡片：key 已有的 item 只改坐标和变化了的选项（不重新创建，Tk 文字 item 创建很贵），
        新 key 创建，用不到的删除。返回是否创建了新 item（需要重排图层）。"""
        self.stats["builds"] += 1
        c, p, m, lay = self.canvas, self.p, self.m, card.layout
        t = lay.table
        x0, y0 = card.x, card.y
        tag, htag = card.tag, card.htag
        f_text, f_bold, f_small = self.fonts["text"], self.fonts["bold"], self.fonts["small"]
        L0, L2, L3, L5 = (tag, "L0"), (tag, "L2"), (tag, htag, "L3"), (tag, htag, "L5")
        items = card.items
        used: set = set()
        created = False

        def emit(key, kind: str, coords: tuple, tags: tuple, **opts) -> None:
            nonlocal created
            old = items.get(key)
            if old is None:
                iid = getattr(c, "create_" + kind)(*coords, tags=tags, **opts)
                items[key] = (iid, opts)
                created = True
            else:
                iid, prev = old
                c.coords(iid, *coords)
                diff = {k: v for k, v in opts.items() if prev.get(k) != v}
                if diff:
                    c.itemconfigure(iid, **diff)
                    items[key] = (iid, opts)
            used.add(key)

        def rect(key, coords, tags, **opts):
            emit(key, "rectangle", coords, tags, **opts)

        def line(key, coords, tags, **opts):
            emit(key, "line", coords, tags, **opts)

        def text(key, coords, tags, **opts):
            emit(key, "text", coords, tags, **opts)

        rect("card", (x0, y0, x0 + lay.card_w, y0 + lay.card_h), (tag, "L0", "card"),
             fill=p["card"], outline=p["border"], width=1)
        tx = x0 + m.card_pad
        text("title", (tx, y0 + m.card_pad + m.title_h / 2), L2, text=t.title, anchor="w", font=f_bold, fill=p["fg"])
        ny = y0 + lay.note_top + m.note_gap
        for k, ln in enumerate(lay.note_lines):
            text(("note", k), (tx, ny + m.note_h / 2), L2, text=ln, anchor="w", font=f_small, fill=p["note"])
            ny += m.note_h

        edges = col_edges(lay.col_w)
        tw = lay.table_w
        hy = y0 + lay.head_top
        ry = y0 + lay.rows_top
        n_rows = len(lay.cells)
        bottom = ry + n_rows * m.row_h
        hh = m.head_h

        # 数据区：斑马纹、组分隔线、行分隔线
        for r in range(1, n_rows, 2):
            rect(("zebra", r), (tx, ry + r * m.row_h, tx + tw, ry + (r + 1) * m.row_h), L0, fill=p["zebra"], outline="")
        group_lines = [s for _label, s, _e in t.groups[1:]] if any(lab for lab, _s, _e in t.groups) else []
        for s in group_lines:
            line(("gline", s), (tx + edges[s], ry, tx + edges[s], bottom), L0, fill=p["grid"])
        for r in sorted(t.sep_before):
            if 0 < r < n_rows:
                line(("sep", r), (tx, ry + r * m.row_h, tx + tw, ry + r * m.row_h), L0, fill=p["sep"])
        line("bottom", (tx, bottom, tx + tw, bottom), L0, fill=p["grid"])

        # 表头（吸顶时整体下移）
        rect("hbg", (tx, hy, tx + tw, ry), L3, fill=p["head_bg"], outline="")
        for s in group_lines:
            line(("hgline", s), (tx + edges[s], hy, tx + edges[s], ry), L3, fill=p["grid"])
        line("hsep", (tx, ry - 1, tx + tw, ry - 1), L3, fill=p["sep"])
        pad = lay.pad
        for label, s, e in t.groups:
            if label:
                gx0, gx1 = tx + edges[s], tx + edges[e]
                text(("glabel", s), ((gx0 + gx1) / 2, hy + hh / 2), L5, text=label, anchor="center",
                     font=f_bold, fill=p["head_fg"])
                line(("gul", s), (gx0 + pad, hy + hh - 1, gx1 - pad, hy + hh - 1), L3, fill=p["grid"])
        for i in range(len(t.columns)):
            label = group_of(t, i)[0]
            if lay.head_rows == 2 and not label:
                cy = hy + hh                       # 不分组的列：表头跨两层，垂直居中
            else:
                cy = hy + (lay.head_rows - 1) * hh + hh / 2
            right = t.align[i] == "e"
            x = tx + (edges[i + 1] - pad if right else edges[i] + pad)
            text(("head", i), (x, cy), L5, text=t.short[i], anchor="e" if right else "w", font=f_bold,
                 fill=p["head_fg"])

        # 单元格
        for r, row in enumerate(lay.cells):
            cy = ry + r * m.row_h + m.row_h / 2
            total = r in t.total_rows
            font = f_bold if total else f_text
            tones = t.tones[r]
            for i, cell in enumerate(row):
                if not cell:
                    continue
                tone = tones[i]
                if tone in ("err", "warn"):
                    fill = p[tone]
                elif tone == "muted" or (is_weak(t.rows[r][i]) and not total):
                    fill = p["weak"]
                else:
                    fill = p["fg"]
                right = t.align[i] == "e"
                x = tx + (edges[i + 1] - pad if right else edges[i] + pad)
                text(("cell", r, i), (x, cy), L2, text=cell, anchor="e" if right else "w", font=font, fill=fill)

        for key in [k for k in items if k not in used]:
            c.delete(items.pop(key)[0])
        return created

    # -- 吸顶表头 -----------------------------------------------------------
    def _on_view_changed(self) -> None:
        if self._pending_job is not None:
            self._build_pending(only_visible=True)
        self._update_sticky()
        self._refresh_hover()

    def _update_sticky(self) -> None:
        c = self.canvas
        top = c.canvasy(0)
        m = self.m
        for card in self.cards.values():
            if card.pending:
                continue
            lay = card.layout
            head0 = card.y + lay.head_top
            hh = lay.head_h_total
            rows_bottom = card.y + lay.rows_top + len(lay.cells) * m.row_h
            want = 0
            if top > head0:      # 表头底边最多贴到本表最后一行的底边，随表格一起滚走
                want = max(0, int(min(top - head0, rows_bottom - hh - head0)))
            if want != card.off:
                c.move(card.htag, 0, want - card.off)
                card.off = want

    # -- 悬停 ---------------------------------------------------------------
    def _make_hover_items(self) -> None:
        c, p = self.canvas, self.p
        hid = "hidden"
        self.h_row = c.create_rectangle(0, 0, 0, 0, fill=p["hov_row"], outline="", state=hid, tags=("L1", "hov"))
        self.h_col = c.create_rectangle(0, 0, 0, 0, fill=p["hov_col"], outline="", state=hid, tags=("L1", "hov"))
        self.h_cell = c.create_rectangle(0, 0, 0, 0, fill=p["hov_cell"], outline="", state=hid, tags=("L1", "hov"))
        self.h_head = c.create_rectangle(0, 0, 0, 0, fill=p["hov_head"], outline="", state=hid, tags=("L4", "hov"))
        self.h_group = c.create_rectangle(0, 0, 0, 0, fill=p["hov_head"], outline="", state=hid, tags=("L4", "hov"))
        self.tip_bg = c.create_rectangle(0, 0, 0, 0, fill=p["tip_bg"], outline=p["tip_border"], state=hid, tags=("L6", "tip"))
        self.tip_1 = c.create_text(0, 0, text="", anchor="nw", font=self.fonts["small"], fill=p["tip_sub"], state=hid, tags=("L6", "tip"))
        self.tip_2 = c.create_text(0, 0, text="", anchor="nw", font=self.fonts["bold"], fill=p["tip_fg"], state=hid, tags=("L6", "tip"))

    def _hide_hover(self) -> None:
        if self._hover_key is None:
            return
        self._hover_key = None
        c = self.canvas
        c.itemconfigure("hov", state="hidden")
        c.itemconfigure("tip", state="hidden")

    def _on_leave(self, _event=None) -> None:
        self._pointer = None
        self._hide_hover()

    def _on_motion(self, event) -> None:
        self._pointer = (event.x, event.y)
        self._hover_at(event.x, event.y)

    def _refresh_hover(self) -> None:
        if self._pointer is None:
            return
        c = self.canvas
        try:
            px, py = c.winfo_pointerxy()
            x, y = px - c.winfo_rootx(), py - c.winfo_rooty()
        except Exception:  # noqa: BLE001
            return
        if 0 <= x < c.winfo_width() and 0 <= y < c.winfo_height():
            self._pointer = (x, y)
            self._hover_at(x, y, force=True)
        else:
            self._on_leave()

    def hit_test(self, cx: float, cy: float):
        """画布坐标 -> (卡片, 行, 列)；行 = -1 表示表头。没命中返回 None。"""
        m = self.m
        for title in self.order:
            card = self.cards.get(title)
            if card is None or card.pending:
                continue
            lay = card.layout
            tx = card.x + m.card_pad
            if not (tx <= cx < tx + lay.table_w):
                continue
            head_top = card.y + lay.head_top + card.off
            rows_top = card.y + lay.rows_top
            rows_bottom = rows_top + len(lay.cells) * m.row_h
            if not (card.y + lay.head_top <= cy < rows_bottom):
                continue
            col = column_at(col_edges(lay.col_w), cx - tx)
            if col < 0:
                return None
            if head_top <= cy < head_top + lay.head_h_total:
                return card, -1, col
            if cy < rows_top:
                return None
            return card, int((cy - rows_top) // m.row_h), col
        return None

    def _hover_at(self, x: int, y: int, force: bool = False) -> None:
        c, m = self.canvas, self.m
        cx, cy = c.canvasx(x), c.canvasy(y)
        hit = self.hit_test(cx, cy)
        if hit is None:
            self._hide_hover()
            return
        card, r, col = hit
        lay, t = card.layout, card.layout.table
        key = (card.tag, r, col, card.off)
        if key == self._hover_key and not force:
            self._move_tip(cx, cy)
            return
        self._hover_key = key
        edges = col_edges(lay.col_w)
        tx = card.x + m.card_pad
        x0, x1 = tx + edges[col], tx + edges[col + 1]
        head_top = card.y + lay.head_top + card.off
        rows_top = card.y + lay.rows_top
        rows_bottom = rows_top + len(lay.cells) * m.row_h
        hh = m.head_h
        label, gs, ge = group_of(t, col)
        if lay.head_rows == 2 and label:
            c.coords(self.h_head, x0, head_top + hh, x1, head_top + 2 * hh)
            c.coords(self.h_group, tx + edges[gs], head_top, tx + edges[ge], head_top + hh)
            c.itemconfigure(self.h_group, state="normal")
        else:
            c.coords(self.h_head, x0, head_top, x1, head_top + lay.head_h_total)
            c.itemconfigure(self.h_group, state="hidden")
        c.itemconfigure(self.h_head, state="normal")
        col_top = max(rows_top, head_top + lay.head_h_total)
        c.coords(self.h_col, x0, col_top, x1, rows_bottom)
        c.itemconfigure(self.h_col, state="normal")
        if r < 0 or t.empty:
            c.itemconfigure(self.h_row, state="hidden")
            c.itemconfigure(self.h_cell, state="hidden")
            if r < 0:
                full = t.columns[col]
                lines = (" · ".join(column_label(t, col)), full if full != t.short[col] else "")
            else:
                lines = (t.title, t.rows[0][col] if t.rows else "")
        else:
            y0 = rows_top + r * m.row_h
            c.coords(self.h_row, tx, y0, tx + lay.table_w, y0 + m.row_h)
            c.coords(self.h_cell, x0, y0, x1, y0 + m.row_h)
            c.itemconfigure(self.h_row, state="normal")
            c.itemconfigure(self.h_cell, state="normal")
            lines = tip_lines(t, r, col)
        self._show_tip(lines, cx, cy)

    def _show_tip(self, lines: tuple[str, str], cx: float, cy: float) -> None:
        c = self.canvas
        pad = self.S(8)
        l1, l2 = fit_tip_lines(lines, c.winfo_width() - 2 * pad, self.measure)
        c.itemconfigure(self.tip_1, text=l1)
        c.itemconfigure(self.tip_2, text=l2)
        h1 = self.fonts["small"].metrics("linespace")
        h2 = self.fonts["bold"].metrics("linespace") if l2 else 0
        w = max(self.measure(l1, "small"), self.measure(l2, "bold") if l2 else 0)
        self._tip_size = (w + 2 * pad, h1 + h2 + 2 * pad + (self.S(2) if l2 else 0), h1)
        c.itemconfigure("tip", state="normal")
        if not l2:
            c.itemconfigure(self.tip_2, state="hidden")
        self._move_tip(cx, cy)

    def _move_tip(self, cx: float, cy: float) -> None:
        c = self.canvas
        tw, th, h1 = getattr(self, "_tip_size", (0, 0, 0))
        view = (c.canvasx(0), c.canvasy(0), c.canvasx(c.winfo_width()), c.canvasy(c.winfo_height()))
        x, y = place_tip(cx, cy, tw, th, view, off=self.S(14))
        pad = self.S(8)
        c.coords(self.tip_bg, x, y, x + tw, y + th)
        c.coords(self.tip_1, x + pad, y + pad)
        c.coords(self.tip_2, x + pad, y + pad + h1 + self.S(2))
