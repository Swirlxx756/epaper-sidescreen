"""数据明细页：7 个板块 + 周期胶囊 + TM 配色（QPainter 复用 detail_layout 的纯排版）。"""
from __future__ import annotations

from PySide6.QtCore import QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QScrollArea, QSizePolicy, QToolTip, QVBoxLayout, QWidget,
)

import detail_data
import detail_layout
import tm_colors
from .theme import Theme
from .widgets import IconButton, ScrollArea, SegmentedTabs, attach_overlay_scroll


class _Card:
    __slots__ = ("sid", "ops", "x", "y", "w", "h", "pixmap", "sig")

    def __init__(self, sid: str) -> None:
        self.sid = sid
        self.ops = None
        self.x = 0
        self.w = 0
        self.y = 0
        self.h = 0
        self.pixmap: QPixmap | None = None
        self.sig = None


class DetailBody(QWidget):
    """滚动内容：卡片按当前宽度排版，每张卡缓存成 QPixmap，滚动只贴图。
    瀑布流分栏（最多 3 栏、栏内同宽），趋势通栏；整块在滚动区里水平居中。"""

    _SPAN = frozenset({"trend"})        # 通栏卡片

    visible_section_changed = Signal(object)
    trend_changed = Signal(dict)
    layout_changed = Signal(list, list)
    context_requested = Signal(QPoint)

    def __init__(self, theme: Theme, parent=None, *, period: str = "today",
                 order=None, hidden=None, trend=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._S = lambda n: int(round(n * theme.scale))
        self._pal = detail_layout.make_palette(theme.colors)
        self._dark = bool(theme.dark)
        self.period = detail_layout.normalize_period(period)
        self.order, self.hidden = detail_layout.normalize_layout(order, hidden)
        self.trend = detail_layout.normalize_trend(trend)
        self.data = None
        self.expanded: dict[str, str | None] = {}
        self.solo: dict[str, str | None] = {}
        self.ledger_page = 0
        self.cards: dict[str, _Card] = {}
        self._ids: list[str] = []
        self._width = 0                  # 整块（最宽一行）的宽度
        self._vpw = 0
        self._focus_scroll = -1
        self._focus: str | None = None   # 最近一次 scroll_to 的板块（同一行多张卡时用来消歧）
        self._margin = self._S(16)
        self._gap = self._S(16)
        self._ox = self._margin          # 卡片左边 x（居中后可能大于 margin）
        self._hover: tuple[str, int] | None = None
        self._layout_sig: tuple = ()
        self._nat: dict[str, tuple] = {}   # sid -> (sig, ops, 自然卡宽)
        self._pointer: QPoint | None = None
        self._visible: str | None = None
        self._measure_cache: dict[tuple[str, str], float] = {}
        self._fonts = {
            "bold": theme.font(theme.base_pt, True),
            "text": theme.font(theme.base_pt),
            "small": theme.font(theme.base_pt - 1),
            "num": theme.num_font(theme.base_pt),
            "num_s": theme.num_font(theme.base_pt - 1),
        }
        self._fm = {k: QFontMetricsF(f) for k, f in self._fonts.items()}
        self._ls = {k: fm.height() for k, fm in self._fm.items()}
        self._icons: dict[tuple, QPixmap] = {}
        self._relayout_timer = QTimer(self)
        self._relayout_timer.setSingleShot(True)
        self._relayout_timer.setInterval(20)
        self._relayout_timer.timeout.connect(self._relayout)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    # -- 数据 ---------------------------------------------------------------
    def set_data(self, data) -> None:
        self.data = data
        self._relayout()

    def set_period(self, period: str) -> None:
        period = detail_layout.normalize_period(period)
        if period == self.period:
            return
        self.period = period
        self.ledger_page = 0
        self.expanded.clear()
        self._focus = None
        self._relayout()

    def set_layout(self, order, hidden=None) -> None:
        order, hidden = detail_layout.normalize_layout(order, hidden)
        if (order, hidden) == (self.order, self.hidden):
            return
        self.order, self.hidden = order, hidden
        self._relayout()

    def set_trend(self, opts: dict) -> None:
        trend = detail_layout.normalize_trend(dict(self.trend, **(opts or {})))
        if trend != self.trend:
            self.trend = trend
            self._relayout()

    def section_ids(self) -> list[str]:
        return list(self._ids)

    def visible_section(self) -> str | None:
        if not self._ids:
            return None
        top = self._scroll_top() + self._margin
        last = self._ids[0]
        best = None
        best_x = 0
        cover = None                        # 分栏排版：优先取盖住视口顶边的卡（多张时取最靠左）
        for sid in self._ids:
            card = self.cards[sid]
            if card.y <= top < card.y + card.h and (cover is None or card.x < self.cards[cover].x):
                cover = sid
            if top >= card.y and (best is None or card.y > best or (card.y == best and card.x < best_x)):
                best, best_x, last = card.y, card.x, sid
        if cover is not None:
            last = cover
            best = self.cards[cover].y
        focus = self.cards.get(self._focus) if self._focus else None
        if focus is not None and best is not None and self._scroll_top() == self._focus_scroll:
            area = self._area()
            clamped = area is not None and self._scroll_top() >= area.verticalScrollBar().maximum()
            covers = focus.y <= top < focus.y + focus.h
            if covers or focus.y == best or (clamped and focus.y >= top):   # 盖住顶边 / 滚到底够不着顶时以它为准
                return self._focus
        return last

    def _scroll_top(self) -> int:
        area = self._area()
        return area.verticalScrollBar().value() if area is not None else 0

    def _area(self) -> QScrollArea | None:
        w = self.parentWidget()
        while w is not None and not isinstance(w, QScrollArea):
            w = w.parentWidget()
        return w if isinstance(w, QScrollArea) else None

    # -- 排版 ---------------------------------------------------------------
    def _measure(self, text: str, kind: str = "text") -> float:
        key = (text, kind)
        val = self._measure_cache.get(key)
        if val is None:
            val = self._fm[kind].horizontalAdvance(str(text))
            if len(self._measure_cache) > 4000:
                self._measure_cache.clear()
            self._measure_cache[key] = val
        return val

    def _color_for(self, kind: str, key: str) -> str:
        if kind == "model":
            return tm_colors.model_color(key, self._dark)
        return tm_colors.client_color(key, self._dark)

    def _ctx(self, sid: str, width: int):
        data = self.data
        multi = bool(data is not None and len(data.devices.rows) > 1)
        stack = self.trend["stack"]
        return detail_layout.Ctx(
            measure=self._measure, ls=self._ls, S=self._S, pal=self._pal, w=width,
            now=getattr(data, "generated_at", None), color=self._color_for, dark=self._dark,
            expanded=self.expanded.get(sid), trend=dict(self.trend), solo=self.solo.get(stack),
            page=self.ledger_page, multi_device=multi)

    def _viewport_width(self) -> int:
        area = self._area()
        return area.viewport().width() if area is not None else self.width()

    def _avail_width(self, vpw: int | None = None) -> int:
        """单张卡最宽可用宽度（视口减两侧边距，至少 S(320)）。"""
        vpw = self._viewport_width() if vpw is None else vpw
        return max(self._S(320), vpw - 2 * self._margin)

    def _relayout(self) -> None:
        """瀑布流分栏：栏数 n 由可用宽度决定（<=3），栏宽 = 可用宽度平分，所有栏内卡片同宽；
        按阅读顺序把每张卡放进当前最短的一栏（并列取最左）。trend 是通栏卡：
        遇到它就先到最高一栏的下面，占满整块宽度，其后的栏卡接着在它下面继续（尊重用户排序）。"""
        vpw = self._viewport_width()
        avail = self._avail_width(vpw)
        self._vpw = vpw
        pad = self._S(32)
        gap = self._gap
        ids = [sid for sid in self.order if sid not in self.hidden]
        for sid in list(self.cards):
            if sid not in ids:
                self.cards.pop(sid, None)
        for sid in list(self._nat):
            if sid not in ids:
                self._nat.pop(sid, None)
        sections = {sid: detail_layout.section_of(self.data, sid) for sid in ids}
        # 1) 栏数只看可用宽度：每栏至少 S(320)（三栏要每栏 S(400)），栏宽 = 可用宽度平分；
        #    卡片内容随栏宽收缩（名称省略号、条变短）。单栏时按内容自然宽度排（贴合内容、居中）。
        col_ids = [sid for sid in ids if sid not in self._SPAN]
        n = 3 if avail >= 3 * self._S(400) + 2 * gap else 2 if avail >= 2 * self._S(320) + gap else 1
        n = max(1, min(n, len(col_ids)))
        if n > 1:
            col_w = (avail - (n - 1) * gap) // n
            self._nat.clear()              # 自然宽度缓存只在单栏用，免得多栏时误复用旧排版
        else:
            nat_w = 0
            for sid in col_ids:
                nsig = self._sig(sid, sections[sid], avail)
                nat = self._nat.get(sid)
                if nat is None or nat[0] != nsig:
                    ops, cw = detail_layout.fit_card(sid, sections[sid], self._ctx(sid, avail - pad),
                                                     min_w=self._S(320) - pad)
                    nat = self._nat[sid] = (nsig, ops, min(avail, cw + pad))
                nat_w = max(nat_w, nat[2])
            col_w = min(avail, max(self._S(320), nat_w)) if col_ids else avail
        block_w = n * col_w + (n - 1) * gap
        # 2) 按最终宽度建卡（宽度正好等于自然宽度时复用）
        refit = False
        for sid in ids:
            card = self.cards.get(sid)
            if card is None:
                card = self.cards[sid] = _Card(sid)
            bw = block_w if sid in self._SPAN else col_w
            sig = self._sig(sid, sections[sid], bw)
            if card.ops is None or card.sig != sig:
                nat = self._nat.get(sid)
                if nat is not None and nat[2] == bw:
                    ops = nat[1]
                elif sid in self._SPAN:
                    ops, _cw = detail_layout.fit_card(sid, sections[sid], self._ctx(sid, bw - pad),
                                                      min_w=self._S(320) - pad)
                else:
                    ops = detail_layout.build_card(sid, sections[sid], self._ctx(sid, bw - pad))
                card.ops = ops
                card.w = bw
                card.sig = sig
                card.h = int(ops.h)
                card.pixmap = None
                refit = True
        # 3) 摆放
        x0 = self._margin + max(0, (vpw - 2 * self._margin - block_w) // 2)
        nxt = [self._margin] * n
        for sid in ids:
            c = self.cards[sid]
            if sid in self._SPAN:
                c.x, c.y = x0, max(nxt)
                nxt = [c.y + c.h + gap] * n
            else:
                col = nxt.index(min(nxt))
                c.x, c.y = x0 + col * (col_w + gap), nxt[col]
                nxt[col] = c.y + c.h + gap
        y = max(nxt)
        self._ids = ids
        sig = tuple((sid, self.cards[sid].x, self.cards[sid].y, self.cards[sid].w, self.cards[sid].h)
                    for sid in ids)
        if sig != self._layout_sig:
            self._layout_sig = sig
            refit = True
        if refit and self._hover is not None:
            self._hover = None            # hits 下标可能已指向别的卡
            self.setCursor(Qt.CursorShape.ArrowCursor)
        self._ox = x0
        self._width = block_w if ids else 0
        content_h = (y - gap + self._margin) if ids else 2 * self._margin
        self.setMinimumHeight(content_h)
        self.setMaximumHeight(content_h)
        self.resize(max(1, block_w + 2 * self._margin, vpw), max(1, content_h))
        self.update()
        self._check_visible()

    def _sig(self, sid: str, section, width: int) -> tuple:
        data = self.data
        extra: tuple = ()
        if sid == "sessions":
            extra += (bool(data is not None and len(data.devices.rows) > 1),)
        if sid == "quota":
            extra += (getattr(data, "generated_at", None),)
        if sid == "trend":
            extra += (tuple(sorted(self.trend.items())), self.solo.get(self.trend["stack"]), self.ledger_page)
        return (section, width, self.expanded.get(sid), extra)

    # -- 绘制 ---------------------------------------------------------------
    def _ensure_pixmap(self, card: _Card) -> QPixmap:
        if card.pixmap is not None:
            return card.pixmap
        dpr = self._theme.scale if self._theme.scale > 1.2 else 1.0
        pm = QPixmap(int(card.w * dpr), int(max(1, card.h) * dpr))
        pm.setDevicePixelRatio(dpr)
        pm.fill(QColor(self._pal["card"]))
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        self._paint_ops(p, card)
        p.end()
        card.pixmap = pm
        return pm

    def _font(self, kind: str) -> QFont:
        return self._fonts.get(kind, self._fonts["text"])

    def _paint_ops(self, p: QPainter, card: _Card) -> None:
        p.setPen(QPen(QColor(self._pal["line"]), 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(QRectF(0.5, 0.5, card.w - 1, card.h - 1))
        ox, oy = self._S(16), 0
        for kind, coords, opts in card.ops.items:
            if kind == "rect":
                x0, y0, x1, y1 = coords
                rect = QRectF(ox + x0, oy + y0, x1 - x0, y1 - y0)
                p.setPen(QPen(QColor(opts["outline"]), opts["width"]) if opts.get("outline") else Qt.PenStyle.NoPen)
                p.setBrush(QColor(opts["fill"]))
                p.drawRect(rect)
            elif kind == "text":
                x, y = coords
                text = opts["text"]
                font = self._font(opts["font"])
                p.setFont(font)
                p.setPen(QColor(opts["fill"]))
                fm = self._fm.get(opts["font"], self._fm["text"])
                anchor = opts.get("anchor", "w")
                if anchor == "w":
                    pos = QPointF(ox + x, oy + y + fm.ascent() - fm.height() / 2)
                elif anchor == "e":
                    pos = QPointF(ox + x - fm.horizontalAdvance(text), oy + y + fm.ascent() - fm.height() / 2)
                elif anchor == "nw":
                    pos = QPointF(ox + x, oy + y + fm.ascent())
                elif anchor == "center":
                    pos = QPointF(ox + x - fm.horizontalAdvance(text) / 2, oy + y + fm.ascent() - fm.height() / 2)
                else:
                    pos = QPointF(ox + x, oy + y + fm.ascent())
                p.drawText(pos, text)
            elif kind == "line":
                pts = list(coords)
                p.setPen(QPen(QColor(opts["fill"]), max(1, opts.get("width", 1))))
                for i in range(0, len(pts) - 2, 2):
                    p.drawLine(QPointF(ox + pts[i], oy + pts[i + 1]),
                               QPointF(ox + pts[i + 2], oy + pts[i + 3]))
            elif kind == "icon":
                x, y = coords
                key = (opts["name"], int(opts["px"]), opts["color"])
                pm = self._icons.get(key)
                if pm is None:
                    pm = self._theme.pixmap(opts["name"], int(opts["px"]), opts["color"])
                    self._icons[key] = pm
                if not pm.isNull():
                    p.drawPixmap(QPointF(ox + x - pm.width() / 2, oy + y - pm.height() / 2), pm)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.fillRect(event.rect(), QColor(self._pal["bg"]))
        for sid in self._ids:
            card = self.cards[sid]
            if card.y > event.rect().bottom() + 200 or card.y + card.h < event.rect().top() - 200:
                continue
            pm = self._ensure_pixmap(card)
            p.drawPixmap(QPointF(card.x, card.y), pm)
            if self._hover is not None and self._hover[0] == sid:
                self._paint_hover(p, card, self._hover[1])
        p.end()

    def _paint_hover(self, p: QPainter, card: _Card, idx: int) -> None:
        if card.ops is None or idx >= len(card.ops.hits):
            return
        h = card.ops.hits[idx]
        if not h.action:
            return
        ox, oy = card.x + self._S(16), card.y
        p.setPen(Qt.PenStyle.NoPen)
        c = QColor(self._pal["hover"])
        c.setAlpha(150)
        p.setBrush(c)
        p.drawRoundedRect(QRectF(ox + h.x0, oy + h.y0, h.x1 - h.x0, h.y1 - h.y0), 5, 5)

    # -- 命中 / 交互 ---------------------------------------------------------
    def _hit_test(self, pos: QPoint):
        y = pos.y()
        for sid in self._ids:
            card = self.cards[sid]
            if card.y <= y < card.y + card.h and card.x <= pos.x() < card.x + card.w:
                lx = pos.x() - card.x - self._S(16)
                ly = y - card.y
                for i in range(len(card.ops.hits) - 1, -1, -1):
                    h = card.ops.hits[i]
                    if h.x0 <= lx < h.x1 and h.y0 <= ly < h.y1:
                        return card, i, h
        return None

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        self._pointer = event.position().toPoint()
        got = self._hit_test(self._pointer)
        new_hover = (got[0].sid, got[1]) if got is not None and got[2].action else None
        if new_hover != self._hover:
            self._hover = new_hover
            self.setCursor(Qt.CursorShape.PointingHandCursor if new_hover else Qt.CursorShape.ArrowCursor)
            self.update()
        if got is not None and got[2].tip:
            QToolTip.showText(event.globalPosition().toPoint(), got[2].tip, self)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._pointer = None
        if self._hover is not None:
            self._hover = None
            self.update()
        super().leaveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        got = self._hit_test(event.position().toPoint())
        if got is not None and got[2].action:
            self.activate(got[2].action)

    def section_at(self, pos: QPoint) -> str | None:
        """body 坐标 -> 点到的卡片 sid（落在卡片之间返回 None）。"""
        for sid in self._ids:
            c = self.cards[sid]
            if c.x <= pos.x() < c.x + c.w and c.y <= pos.y() < c.y + c.h:
                return sid
        return None

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self.context_requested.emit(event.globalPos())

    def activate(self, action: tuple) -> None:
        kind = action[0]
        if kind == "expand":
            _k, sid, key = action
            self.expanded[sid] = None if self.expanded.get(sid) == key else key
            self.expand_changed()
        elif kind == "trend":
            _k, name, value = action
            if self.trend.get(name) != value:
                self.trend = detail_layout.normalize_trend(dict(self.trend, **{name: value}))
                if name == "stack":
                    self.expanded.pop("trend", None)
                self._relayout()
                self.trend_changed.emit(dict(self.trend))
        elif kind == "solo":
            stack = self.trend["stack"]
            self.solo[stack] = None if self.solo.get(stack) == action[1] else action[1]
            self._relayout()
        elif kind == "page":
            self.ledger_page = max(0, int(action[1]))
            self.expanded.pop("trend", None)
            self._relayout()

    def expand_changed(self) -> None:
        self._relayout()

    def scroll_to(self, sid: str) -> bool:
        card = self.cards.get(sid)
        area = self._area()
        if card is None or area is None:
            return False
        self._focus = sid
        bar = area.verticalScrollBar()
        bar.setValue(max(0, card.y - self._margin))
        self._focus_scroll = bar.value()
        self._check_visible()             # 滚动值没变时不会有滚动事件，主动通知一次
        return True

    def _check_visible(self) -> None:
        sid = self.visible_section()
        if sid != self._visible:
            self._visible = sid
            self.visible_section_changed.emit(sid)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # 宽度变了才重排（高度变化由 setMinimumHeight 引起）
        area = self._area()
        if area is not None:
            if self._width <= 0 or abs(area.viewport().width() - self._vpw) > 1:
                self._relayout_timer.start()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._relayout_timer.start(0)


class DetailNavTile(QWidget):
    """数据明细左侧导航的一行：只写板块名；选中时 select 底 + 4px ink 指示条。"""

    clicked = Signal(str)

    HEIGHT = 38

    def __init__(self, theme: Theme, sid: str, title: str, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.key = sid
        self.title = title
        self._selected = False
        self._hover = False
        self.setFixedHeight(self.HEIGHT)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setToolTip(title)

    def set_selected(self, on: bool) -> None:
        on = bool(on)
        if on != self._selected:
            self._selected = on
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._selected:
            bg = self._theme.select
        elif self._hover:
            bg = self._theme.hover
        else:
            bg = self._theme.color("surface")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRect(QRectF(0, 1, self.width(), self.height() - 2))
        if self._selected:
            p.setBrush(QColor(self._theme.ink))
            p.drawRect(QRectF(0, 7, 4, self.height() - 14))
        p.setPen(QColor(self._theme.ink if self._selected else self._theme.ink2))
        p.setFont(self._theme.font(self._theme.base_pt, self._selected))
        p.drawText(QRectF(16, 0, self.width() - 24, self.height()),
                   Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.title)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(self._theme.line_strong), 1))
            p.drawRect(QRectF(0.5, 1.5, self.width() - 1, self.height() - 3))
        p.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit(self.key)
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.clicked.emit(self.key)
            event.accept()
            return
        super().keyPressEvent(event)

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()


class DetailNav(QWidget):
    """数据明细专用左侧栏：7 个板块名 + 一个板块顺序 / 显示设置按钮。"""

    section_selected = Signal(str)
    settings_requested = Signal()

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.tiles: dict[str, DetailNavTile] = {}
        self._current: str | None = None
        self._ids: list[str] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.scroll = ScrollArea(theme, self, margins=(8, 6, 4, 4), spacing=1)
        self._inner = self.scroll.vbox
        lay.addWidget(self.scroll, 1)
        foot = QWidget(self)
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(10, 4, 8, 6)
        fl.addStretch(1)
        self.settings_btn = IconButton(foot, theme, "general", self.settings_requested.emit,
                                       size=28, icon_size=17, tooltip="板块顺序 / 显示")
        fl.addWidget(self.settings_btn)
        lay.addWidget(foot)

    def set_sections(self, ids) -> None:
        ids = [sid for sid in ids if sid in detail_layout.SECTION_TITLES]
        if ids == self._ids:
            return
        while self._inner.count():
            item = self._inner.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self.tiles = {}
        self._ids = ids
        for sid in ids:
            tile = DetailNavTile(self._theme, sid, detail_layout.SECTION_TITLES[sid], self.scroll.body)
            tile.clicked.connect(self._on_click)
            self._inner.addWidget(tile)
            self.tiles[sid] = tile
        self._inner.addStretch(1)
        if self._current not in self.tiles:
            self._current = ids[0] if ids else None
        self._sync_selected()

    def _on_click(self, sid: str) -> None:
        self.set_current(sid)
        self.section_selected.emit(sid)

    def set_current(self, sid: str | None) -> None:
        if sid not in self.tiles:
            return
        self._current = sid
        self._sync_selected()

    def _sync_selected(self) -> None:
        for sid, tile in self.tiles.items():
            tile.set_selected(sid == self._current)


class DetailLayoutDialog(QDialog):
    """板块顺序 / 显隐设置：上移 / 下移 + 勾选，改完立即写回页面与配置。"""

    layout_changed = Signal(list, list)
    reset_requested = Signal()

    def __init__(self, theme: Theme, order, hidden, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setWindowTitle("数据明细 · 板块")
        self.setModal(True)
        self.setMinimumWidth(320)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        self.list = QListWidget(self)
        self.list.setFont(theme.font(theme.base_pt - 0.5))
        order = detail_layout.normalize_layout(order, hidden)[0]
        hid = set(detail_layout.normalize_layout(order, hidden)[1])
        self._loading = True
        for sid in order:
            item = QListWidgetItem(detail_layout.SECTION_TITLES[sid], self.list)
            item.setData(Qt.ItemDataRole.UserRole, sid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked if sid in hid else Qt.CheckState.Checked)
        self._loading = False
        self.list.itemChanged.connect(lambda _i: self._emit())
        lay.addWidget(self.list, 1)
        row = QHBoxLayout()
        row.setSpacing(4)
        self.up_btn = IconButton(self, theme, "up", lambda: self._move(-1), text="上移", size=26, icon_size=14)
        self.down_btn = IconButton(self, theme, "down", lambda: self._move(1), text="下移", size=26, icon_size=14)
        row.addWidget(self.up_btn)
        row.addWidget(self.down_btn)
        row.addStretch(1)
        reset = QPushButton("恢复默认", self)
        reset.clicked.connect(self._reset)
        row.addWidget(reset)
        done = QPushButton("完成", self)
        done.setObjectName("Primary")
        done.clicked.connect(self.accept)
        row.addWidget(done)
        lay.addLayout(row)

    def _order(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def _hidden(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())
                if self.list.item(i).checkState() == Qt.CheckState.Unchecked]

    def _move(self, delta: int) -> None:
        row = self.list.currentRow()
        j = row + delta
        if row < 0 or not (0 <= j < self.list.count()):
            return
        item = self.list.takeItem(row)
        self.list.insertItem(j, item)
        self.list.setCurrentRow(j)
        self._emit()

    def _emit(self) -> None:
        if self._loading:
            return
        self.layout_changed.emit(self._order(), self._hidden())

    def _reset(self) -> None:
        self.reset_requested.emit()
        self._loading = True
        self.list.clear()
        for sid in detail_layout.SECTION_IDS:
            item = QListWidgetItem(detail_layout.SECTION_TITLES[sid], self.list)
            item.setData(Qt.ItemDataRole.UserRole, sid)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
        self._loading = False
        self.layout_changed.emit(list(detail_layout.SECTION_IDS), [])


class DetailPage(QWidget):
    """周期胶囊 + 滚动明细 + 布局菜单。"""

    period_changed = Signal(str)
    trend_changed = Signal(dict)
    layout_changed = Signal(list, list)
    reset_layout_requested = Signal()

    def __init__(self, theme: Theme, parent=None, *, period: str = "today", order=None,
                 hidden=None, trend=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setObjectName("Page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QWidget(self)
        hl = QHBoxLayout(head)
        hl.setContentsMargins(12, 6, 8, 6)
        hl.setSpacing(6)
        self.period_tabs = SegmentedTabs(theme, [(k, detail_data.PERIOD_LABELS[k]) for k in detail_data.PERIODS],
                                         self, on_select=self._on_period)
        self.period_tabs.set_active(period)
        hl.addWidget(self.period_tabs)
        hl.addStretch(1)
        lay.addWidget(head)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setObjectName("Transparent")
        self.scroll.viewport().setAutoFillBackground(False)
        self.body = DetailBody(theme, self.scroll, period=period, order=order, hidden=hidden, trend=trend)
        self.scroll.setWidget(self.body)
        self.bar = attach_overlay_scroll(self.scroll, theme)
        self.body.trend_changed.connect(self.trend_changed.emit)
        self.body.context_requested.connect(self._show_context_menu_at)
        lay.addWidget(self.scroll, 1)
        self._vis_timer = QTimer(self)
        self._vis_timer.setSingleShot(True)
        self._vis_timer.setInterval(60)
        self._vis_timer.timeout.connect(self.body._check_visible)
        self.scroll.verticalScrollBar().valueChanged.connect(lambda _v: self._vis_timer.start())
        self._order = self.body.order
        self._hidden = self.body.hidden

    def set_data(self, data) -> None:
        self.body.set_data(data)

    def set_period(self, period: str) -> None:
        self.period_tabs.set_active(period)
        self.body.set_period(period)

    def set_trend(self, opts: dict) -> None:
        self.body.set_trend(opts)

    def set_layout(self, order, hidden=None, *, emit: bool = False) -> None:
        self._order, self._hidden = detail_layout.normalize_layout(order, hidden)
        self.body.set_layout(self._order, self._hidden)
        if emit:
            self.layout_changed.emit(list(self._order), list(self._hidden))

    def apply_layout(self, order, hidden=None) -> None:
        self.set_layout(order, hidden, emit=True)

    def scroll_to(self, sid: str) -> bool:
        return self.body.scroll_to(sid)

    def visible_section(self) -> str | None:
        return self.body.visible_section()

    def open_settings_dialog(self) -> None:
        dlg = DetailLayoutDialog(self._theme, self.body.order, self.body.hidden, self)
        dlg.layout_changed.connect(self.apply_layout)
        dlg.reset_requested.connect(self.reset_layout_requested.emit)
        dlg.exec()

    def _on_period(self, key: str) -> None:
        self.body.set_period(key)
        self.period_changed.emit(key)

    # -- 布局菜单 -----------------------------------------------------------
    def _context_target(self, pos: QPoint) -> str | None:
        """全局坐标 -> 右键点中的板块；点在卡片之间则退回当前可见板块。"""
        return self.body.section_at(self.body.mapFromGlobal(pos)) or self.body.visible_section()

    def _show_context_menu_at(self, pos: QPoint) -> None:
        self._popup_layout(pos, self._context_target(pos))

    def _popup_layout(self, pos: QPoint, target: str | None = None) -> None:
        menu = QMenu(self)
        menu.setFont(self._theme.font())
        current = target if target is not None else self.body.visible_section()
        order = list(self.body.order)
        for sid in order:
            act = menu.addAction(detail_layout.SECTION_TITLES[sid])
            act.setCheckable(True)
            act.setChecked(sid not in self.body.hidden)
            act.triggered.connect(lambda checked, s=sid: self._toggle_section(s, checked))
        can_up = current in order and order.index(current) > 0
        can_down = current in order and order.index(current) < len(order) - 1
        up = menu.addAction("上移当前板块")
        up.setEnabled(bool(can_up))
        up.triggered.connect(lambda: self._move_visible_section(-1, current))
        down = menu.addAction("下移当前板块")
        down.setEnabled(bool(can_down))
        down.triggered.connect(lambda: self._move_visible_section(1, current))
        menu.addSeparator()
        reset = menu.addAction("恢复默认布局")
        reset.triggered.connect(self.reset_layout_requested.emit)
        try:
            menu.exec(pos)
        finally:
            menu.deleteLater()

    def _move_visible_section(self, delta: int, sid: str | None = None) -> None:
        if sid is None:
            sid = self.body.visible_section()
        order = list(self.body.order)
        if sid not in order:
            return
        i = order.index(sid)
        j = i + delta
        if not (0 <= j < len(order)):
            return
        order[i], order[j] = order[j], order[i]
        self.set_layout(order, self.body.hidden)
        self.layout_changed.emit(list(self.body.order), list(self.body.hidden))

    def _toggle_section(self, sid: str, shown: bool) -> None:
        order = list(self.body.order)
        hidden = [s for s in self.body.hidden if s != sid]
        if not shown and sid not in hidden:
            hidden.append(sid)
        self.set_layout(order, hidden)
        self.layout_changed.emit(list(self.body.order), list(self.body.hidden))
