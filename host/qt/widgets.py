"""Qt 通用部件：图标按钮、悬浮滚动条、分段胶囊、侧栏手风琴、卡片与浮层。"""
from __future__ import annotations

from typing import Callable, Iterable

from PySide6.QtCore import QEvent, QPoint, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QFont, QFontMetrics, QMouseEvent, QPainter, QPainterPath, QPalette, QPen,
)
from PySide6.QtWidgets import (
    QAbstractScrollArea, QComboBox, QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from .lifecycle import is_alive
from .theme import Theme, mix


class HairLine(QFrame):
    """1px 分隔线（用背景色画，主题切换不会变成系统灰）。"""

    def __init__(self, theme: Theme, *, vertical: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setObjectName("HairLine")
        if vertical:
            self.setFixedWidth(1)
            self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        else:
            self.setFixedHeight(1)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.set_color(theme.line)

    def set_color(self, color: str) -> None:
        self.setStyleSheet(f"background:{color};border:none;")


class VSpace(QWidget):
    def __init__(self, h: int, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(max(0, int(h)))


class ElideLabel(QLabel):
    """单行省略标签；完整文字放 tooltip。"""

    def __init__(self, text: str = "", parent=None, *, mode=Qt.TextElideMode.ElideRight) -> None:
        super().__init__(parent)
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setText(text)

    def setText(self, text: str) -> None:  # noqa: N802 - Qt 命名
        self._full = text or ""
        self.setToolTip(self._full)
        self._elide()

    def text(self) -> str:
        return self._full

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._elide()

    def _elide(self) -> None:
        fm = QFontMetrics(self.font())
        super().setText(fm.elidedText(self._full, self._mode, max(0, self.width() - 2)))


class IconButton(QToolButton):
    """线性图标按钮；可带文字（图标在左）。"""

    def __init__(self, parent, theme: Theme, icon: str, command: Callable | None = None, *,
                 text: str = "", tooltip: str = "", size: int = 28, icon_size: int = 18,
                 checkable: bool = False, color: str | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._icon_name = icon
        self._color = color
        self._command = command
        self._size = int(size)
        self.setAutoRaise(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                else Qt.ToolButtonStyle.ToolButtonIconOnly)
        self.setIconSize(QSize(icon_size, icon_size))
        self.setFixedHeight(self._size)
        if text:
            self.setText(text)
            self.setFont(theme.font(theme.base_pt - 0.5))
            self.setStyleSheet(
                f"QToolButton{{border:1px solid {theme.line};border-radius:4px;padding:2px 8px;"
                f"background:{theme.card};color:{theme.ink};}}"
                f"QToolButton:hover{{background:{theme.hover};}}"
                f"QToolButton:pressed{{background:{theme.select};}}"
                f"QToolButton:disabled{{color:{theme.ink3};background:{theme.color('sunken')};}}")
        else:
            self.setFixedWidth(self._size)
        if tooltip:
            self.setToolTip(tooltip)
        self.set_icon(icon)
        if command is not None:
            self.clicked.connect(lambda _=False: command())
        self.setCheckable(checkable)

    def set_icon(self, name: str) -> None:
        self._icon_name = name
        self.setIcon(self._theme.icon(name, self.iconSize().width(), self._color))

    @property
    def icon_name(self) -> str:
        return self._icon_name

    def set_state(self, enabled: bool) -> None:
        self.setEnabled(bool(enabled))


class ComboBox(QComboBox):
    """下拉框：QSS 会吃掉系统箭头，这里补一个细线条 chevron（深浅色跟随文字色）。"""

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        col = self.palette().color(QPalette.ColorRole.WindowText if not self.isEnabled()
                                   else QPalette.ColorRole.Text)
        if not col.isValid():
            col = self.palette().color(QPalette.ColorRole.WindowText)
        if not self.isEnabled():
            col.setAlpha(120)
        pen = QPen(col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                   Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        cx = self.width() - 13.0
        cy = self.height() / 2.0 + 0.5
        p.drawLine(QPointF(cx - 3.5, cy - 2.0), QPointF(cx, cy + 1.8))
        p.drawLine(QPointF(cx, cy + 1.8), QPointF(cx + 3.5, cy - 2.0))
        p.end()


class OverlayScrollBar(QWidget):
    """叠在滚动区域右缘的悬浮细条：不占宽度，指针进入 / 滚动时出现，离开后淡出（这里直接隐藏）。"""

    WIDTH = 12
    THUMB = 4
    THUMB_HOT = 6
    HIDE_MS = 750

    def __init__(self, area: QAbstractScrollArea, theme: Theme) -> None:
        super().__init__(area.viewport())
        self._area = area
        self._theme = theme
        self._hover = False
        self._drag = False
        self._drag_dy = 0.0
        self._drag_start = 0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._maybe_hide)
        self.setMouseTracking(True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, False)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setToolTip("")
        area.viewport().installEventFilter(self)
        area.verticalScrollBar().valueChanged.connect(self._on_value)
        area.verticalScrollBar().rangeChanged.connect(self._on_value)
        self._sync_geometry()

    def _alive(self) -> bool:
        return is_alive(self) and is_alive(self._area)

    def _bar(self):
        return self._area.verticalScrollBar()

    def _sync_geometry(self) -> None:
        if not self._alive():
            return
        vp = self._area.viewport()
        self.setGeometry(max(0, vp.width() - self.WIDTH), 0, self.WIDTH, max(1, vp.height()))
        self.raise_()

    def _on_value(self, *_args) -> None:
        if not self._alive():
            return
        self._sync_geometry()
        self.update()
        self._poke()

    def _poke(self) -> None:
        if not self._alive():
            return
        if self._bar().maximum() <= self._bar().minimum():
            self.setVisible(False)
            return
        self.setVisible(True)
        self.raise_()
        self._timer.start(self.HIDE_MS)

    def _maybe_hide(self) -> None:
        if not self._alive():
            return
        if not (self._hover or self._drag or self._bar().isSliderDown()):
            self.setVisible(False)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if not self._alive():
            return False
        if obj is self._area.viewport():
            if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
                self._sync_geometry()
                self.update()
            elif event.type() == QEvent.Type.Enter:
                self._hover = True
                self._poke()
            elif event.type() == QEvent.Type.Leave:
                self._hover = False
                self._maybe_hide()
        return super().eventFilter(obj, event)

    def _track(self) -> tuple[float, float, float]:
        if not self._alive():
            return 0, max(1.0, float(self.height())), 26.0
        bar = self._bar()
        span = max(1.0, float(self.height()))
        total = bar.maximum() - bar.minimum() + bar.pageStep()
        total = max(1.0, float(total))
        frac = bar.pageStep() / total
        th = max(26.0, span * min(1.0, frac))
        if bar.maximum() <= bar.minimum():
            return 0, span, th
        pos = (bar.value() - bar.minimum()) / max(1.0, bar.maximum() - bar.minimum())
        y = (span - th) * max(0.0, min(1.0, pos))
        return y, span, th

    def paintEvent(self, event) -> None:  # noqa: N802
        y, span, th = self._track()
        if self._bar().maximum() <= self._bar().minimum():
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hot = self._hover or self._drag
        w = self.THUMB_HOT if hot else self.THUMB
        x = self.width() - w - (2 if hot else 4)
        color = QColor(mix(self._theme.card, self._theme.ink, 0.34 if hot else 0.22))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawRoundedRect(QRectF(x, y + 2, w, th - 4), w / 2, w / 2)
        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        y, span, th = self._track()
        if QRectF(0, y, self.width(), th).contains(event.position()):
            self._drag = True
            self._drag_dy = event.position().y() - y
            self._drag_start = self._bar().value()
        else:
            self._jump_to(event.position().y())
        self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if not self._drag:
            return
        y, span, th = self._track()
        frac = (event.position().y() - self._drag_dy) / max(1.0, span - th)
        bar = self._bar()
        value = bar.minimum() + round(frac * (bar.maximum() - bar.minimum()))
        bar.setValue(max(bar.minimum(), min(bar.maximum(), value)))

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        self._drag = False
        self._maybe_hide()

    def _jump_to(self, y: float) -> None:
        bar = self._bar()
        span = max(1.0, float(self.height()))
        _, _, th = self._track()
        frac = (y - th / 2) / max(1.0, span - th)
        value = bar.minimum() + round(frac * (bar.maximum() - bar.minimum()))
        bar.setValue(max(bar.minimum(), min(bar.maximum(), value)))

    def wheelEvent(self, event) -> None:  # noqa: N802
        # 指针在细条上也能滚
        bar = self._bar()
        step = -1 if event.angleDelta().y() > 0 else 1
        bar.setValue(bar.value() + step * bar.singleStep() * 3)
        self._poke()


def attach_overlay_scroll(area: QAbstractScrollArea, theme: Theme) -> OverlayScrollBar:
    area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    bar = OverlayScrollBar(area, theme)
    bar.hide()
    return bar


class ScrollArea(QScrollArea):
    """垂直滚动区 + 全局悬浮滚动条 + 透明背景；内容用 `set_body`。"""

    def __init__(self, theme: Theme, parent=None, *, margins=(0, 0, 0, 0), spacing: int = 0) -> None:
        super().__init__(parent)
        self.theme = theme
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setObjectName("Transparent")
        self.viewport().setAutoFillBackground(False)
        self.body = QWidget()
        self.body.setObjectName("Surface")
        self.vbox = QVBoxLayout(self.body)
        self.vbox.setContentsMargins(*margins)
        self.vbox.setSpacing(spacing)
        self.setWidget(self.body)
        self.bar = attach_overlay_scroll(self, theme)

    def set_body(self, widget: QWidget) -> None:
        while self.vbox.count():
            item = self.vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self.vbox.addWidget(widget)

    def add(self, widget: QWidget, stretch: int = 0) -> None:
        self.vbox.addWidget(widget, stretch)

    def add_stretch(self, stretch: int = 1) -> None:
        self.vbox.addStretch(stretch)


class SegmentedTabs(QWidget):
    """胶囊分段条（周期 / 右侧数据页 / 天气源）。自绘，选中项是浅色胶囊。"""

    changed = Signal(str)

    def __init__(self, theme: Theme, items: Iterable[tuple[str, str]] = (), parent=None, *,
                 on_select: Callable[[str], None] | None = None, font: QFont | None = None,
                 compact: bool = False) -> None:
        super().__init__(parent)
        self._theme = theme
        self._items: list[tuple[str, str]] = list(items)
        self._active: str | None = None
        self._hover: str | None = None
        self._press: str | None = None
        self._font = font or theme.font(theme.base_pt)
        self._compact = compact
        self._pad_x = 10 if compact else 13
        self._pad_y = 4 if compact else 5
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if on_select is not None:
            self.changed.connect(on_select)
        self._sync_size()

    # -- 数据 ---------------------------------------------------------------
    def set_active(self, key: str | None) -> None:
        if key == self._active:
            return
        self._active = key
        self.update()

    @property
    def active(self) -> str | None:
        return self._active

    def _sync_size(self) -> None:
        fm = QFontMetrics(self._font)
        widths = [fm.horizontalAdvance(t) + self._pad_x * 2 for _k, t in self._items]
        h = fm.height() + self._pad_y * 2
        self.setFixedSize(max(24, sum(widths) + 6), h)

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(self.width(), self.height())

    # -- 绘制 ---------------------------------------------------------------
    def _rects(self) -> list[tuple[str, str, QRectF]]:
        fm = QFontMetrics(self._font)
        out = []
        x = 3.0
        for key, text in self._items:
            w = fm.horizontalAdvance(text) + self._pad_x * 2
            out.append((key, text, QRectF(x, 3, w, self.height() - 6)))
            x += w
        return out

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        c = self._theme.colors
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c.get("sunken")))
        p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 6, 6)
        p.setFont(self._font)
        for key, text, r in self._rects():
            active = key == self._active
            hover = key == self._hover
            if active:
                p.setBrush(QColor(self._theme.card))
                p.setPen(QPen(QColor(self._theme.line), 1))
                p.drawRoundedRect(r.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
            elif hover:
                p.setBrush(QColor(self._theme.hover))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(r, 4, 4)
            p.setPen(QColor(self._theme.ink if active else self._theme.ink2))
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
        if self.hasFocus():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(self._theme.line_strong), 1))
            p.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1), 6, 6)
        p.end()

    def focusInEvent(self, event) -> None:  # noqa: N802
        super().focusInEvent(event)
        self.update()

    def focusOutEvent(self, event) -> None:  # noqa: N802
        super().focusOutEvent(event)
        self.update()

    def _key_at(self, pos: QPoint) -> str | None:
        for key, _text, r in self._rects():
            if r.contains(QPointF(pos)):
                return key
        return None

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        key = self._key_at(event.position().toPoint())
        if key != self._hover:
            self._hover = key
            self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = None
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = self._key_at(event.position().toPoint())

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton:
            return
        key = self._key_at(event.position().toPoint())
        if key is not None and key == self._press and key != self._active:
            self.set_active(key)
            self.changed.emit(key)
        self._press = None

    def keyPressEvent(self, event) -> None:  # noqa: N802
        keys = [k for k, _ in self._items]
        if not keys:
            return
        i = keys.index(self._active) if self._active in keys else 0
        if event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self.set_active(keys[max(0, i - 1)])
            self.changed.emit(self._active or "")
        elif event.key() in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self.set_active(keys[min(len(keys) - 1, i + 1)])
            self.changed.emit(self._active or "")
        else:
            super().keyPressEvent(event)


class NavTile(QWidget):
    """侧栏大块：图标 + 标题 + 副标题 + 展开箭头；点击标题选择，点击箭头展开。"""

    clicked = Signal(str)
    toggled = Signal(str, bool)

    HEADER_H = 48
    BAR_W = 3

    def __init__(self, theme: Theme, key: str, title: str, icon: str, subtitle: str = "",
                 *, selectable: bool = True, expandable: bool = True, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.key = key
        self.title = title
        self.subtitle = subtitle or ""
        self.selectable = selectable
        self.expandable = expandable
        self._icon = icon
        self._selected = False
        self._expanded = False
        self._hover = False
        self._press = False
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedHeight(self.HEADER_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.body = QWidget(self.parentWidget())
        self.body.setVisible(False)

    def set_subtitle(self, text: str) -> None:
        self.subtitle = text or ""
        self.update()

    def set_selected(self, on: bool) -> None:
        if on != self._selected:
            self._selected = bool(on)
            self.update()

    def set_expanded(self, on: bool) -> None:
        if on == self._expanded:
            return
        self._expanded = bool(on)
        self.body.setVisible(self._expanded)
        self.update()
        self.toggled.emit(self.key, self._expanded)

    @property
    def expanded(self) -> bool:
        return self._expanded

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(0, 0, self.width(), self.height())
        if self._selected:
            bg = self._theme.select
        elif self._hover:
            bg = self._theme.hover
        else:
            bg = self._theme.color("surface")
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg))
        p.drawRoundedRect(r.adjusted(0, 1, 0, -1), 7, 7)
        if self._selected:
            p.setBrush(QColor(self._theme.ink))
            p.drawRoundedRect(QRectF(0, 10, self.BAR_W, self.height() - 20), 1.5, 1.5)
        # 图标
        icon_color = self._theme.ink if self._selected else self._theme.ink2
        pix = self._theme.pixmap(self._icon if self._icon in ui_icon_names() else "dash", 20, icon_color)
        if not pix.isNull():
            p.drawPixmap(QPointF(15, (self.height() - 20) / 2), pix)
        # 文本
        x = 48
        title_font = self._theme.font(self._theme.base_pt + 0.5, self._selected)
        p.setFont(title_font)
        p.setPen(QColor(self._theme.ink if self._selected else self._theme.color("fg")))
        title_h = QFontMetrics(title_font).height()
        sub_font = self._theme.font(self._theme.base_pt - 1)
        sub_h = QFontMetrics(sub_font).height() if self.subtitle else 0
        total = title_h + (sub_h + 1 if self.subtitle else 0)
        ty = (self.height() - total) / 2 + QFontMetrics(title_font).ascent()
        fm = QFontMetrics(title_font)
        p.drawText(QPointF(x, ty), fm.elidedText(self.title, Qt.TextElideMode.ElideRight, self.width() - x - 34))
        if self.subtitle:
            p.setFont(sub_font)
            p.setPen(QColor(self._theme.ink2))
            sf = QFontMetrics(sub_font)
            p.drawText(QPointF(x, ty + sf.height() + 1),
                       sf.elidedText(self.subtitle, Qt.TextElideMode.ElideRight, self.width() - x - 34))
        # 展开箭头（没有设置内容的页面不画）
        if self.expandable:
            cx, cy = self.width() - 19, self.height() / 2
            p.setPen(QPen(QColor(self._theme.ink2 if self._expanded else self._theme.ink3), 1.6,
                          Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
            path = QPainterPath()
            if self._expanded:
                path.moveTo(cx - 4, cy - 2)
                path.lineTo(cx, cy + 2)
                path.lineTo(cx + 4, cy - 2)
            else:
                path.moveTo(cx - 2, cy - 4)
                path.lineTo(cx + 2, cy)
                path.lineTo(cx - 2, cy + 4)
            p.drawPath(path)
        p.end()

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = True
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() != Qt.MouseButton.LeftButton or not self._press:
            return
        self._press = False
        if self.expandable and event.position().x() >= self.width() - 34:
            self.set_expanded(not self._expanded)
        else:
            self.clicked.emit(self.key)
        self.update()

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()


def ui_icon_names() -> set[str]:
    import ui_tokens
    return set(ui_tokens.ICON_NAMES)


class TileAccordion(QWidget):
    """大块列表；同一时间只展开一块。scroll=False 时由外层滚动区负责滚动。"""

    selected_changed = Signal(str)
    expanded_changed = Signal(str)

    def __init__(self, theme: Theme, parent=None, *, scroll: bool = True) -> None:
        super().__init__(parent)
        self._theme = theme
        self.tiles: dict[str, NavTile] = {}
        self.selected: str | None = None
        self.expanded: str | None = None
        self.vbox = QVBoxLayout(self)
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(2)
        self._scroll = ScrollArea(theme) if scroll else None
        if self._scroll is not None:
            self._scroll.setStyleSheet("background:transparent;")
            self.vbox.addWidget(self._scroll)
            self._inner = self._scroll.body
            self._inner_layout = self._scroll.vbox
        else:
            self._inner = QWidget(self)
            self._inner_layout = QVBoxLayout(self._inner)
            self._inner_layout.setContentsMargins(0, 0, 0, 0)
            self.vbox.addWidget(self._inner)
        self._inner_layout.setContentsMargins(0, 0, 0, 0)
        self._inner_layout.setSpacing(2)
        self._inner_layout.addStretch(1)
        self._ensure_timer = QTimer(self)
        self._ensure_timer.setSingleShot(True)
        self._ensure_timer.setInterval(0)
        self._ensure_timer.timeout.connect(self._ensure_pending)
        self._ensure_key: str | None = None

    def add_tile(self, key: str, title: str, icon: str, subtitle: str = "", *,
                 selectable: bool = True, expandable: bool = True) -> NavTile:
        tile = NavTile(self._theme, key, title, icon, subtitle, selectable=selectable,
                       expandable=expandable, parent=self._inner)
        tile.clicked.connect(self._on_tile_click)
        tile.toggled.connect(self._on_tile_toggle)
        body_holder = QWidget(self._inner)
        bl = QVBoxLayout(body_holder)
        bl.setContentsMargins(18, 2, 10, 8)
        bl.setSpacing(6)
        tile.body = body_holder
        body_holder.setVisible(False)
        idx = max(0, self._inner_layout.count() - 1)
        self._inner_layout.insertWidget(idx, tile)
        self._inner_layout.insertWidget(idx + 1, body_holder)
        self.tiles[key] = tile
        return tile

    def add_separator(self) -> None:
        idx = max(0, self._inner_layout.count() - 1)
        self._inner_layout.insertWidget(idx, HairLine(self._theme))
        spacer = VSpace(4, self._inner)
        self._inner_layout.insertWidget(idx + 1, spacer)

    def _on_tile_click(self, key: str) -> None:
        tile = self.tiles[key]
        if tile.selectable:
            self.select(key)
            self.selected_changed.emit(key)
        if not tile.expandable:
            return
        if self.expanded == key:
            self.expand(None)
        else:
            self.expand(key)

    def _on_tile_toggle(self, key: str, on: bool) -> None:
        if on:
            self.expand(key, emit=False)
            self.expanded_changed.emit(key)
        elif self.expanded == key:
            self.expanded = None

    def expand(self, key: str | None, *, emit: bool = True) -> None:
        if key is not None and key in self.tiles and not self.tiles[key].expandable:
            key = None
        for k, tile in self.tiles.items():
            if k != key and tile.expanded:
                tile.set_expanded(False)
        if key is not None and key in self.tiles:
            self.tiles[key].set_expanded(True)
            self.expanded = key
            self._ensure_key = key
            self._ensure_timer.start(0)
        else:
            self.expanded = None

    def select(self, key: str | None) -> None:
        self.selected = key
        for k, tile in self.tiles.items():
            tile.set_selected(k == key)

    def click(self, key: str) -> None:
        tile = self.tiles.get(key)
        if tile is None:
            return
        self._on_tile_click(key)

    def _ensure_visible(self, tile: NavTile) -> None:
        if self._scroll is not None:
            self._scroll.ensureWidgetVisible(tile, 0, 10)
            return
        parent = self.parentWidget()
        while parent is not None and not isinstance(parent, QAbstractScrollArea):
            parent = parent.parentWidget()
        if isinstance(parent, QAbstractScrollArea):
            parent.ensureWidgetVisible(tile, 0, 10)

    def _ensure_pending(self) -> None:
        key, self._ensure_key = self._ensure_key, None
        if key is None:
            return
        tile = self.tiles.get(key)
        if tile is not None and tile.isVisible():
            self._ensure_visible(tile)


# 窗口级分割器（中央列 | 右侧 dock）的把手：无边线（左侧栏旁没有线），仅悬停时淡淡高亮。
DOCK_SPLIT_QSS = (
    "QSplitter#DockSplit::handle:horizontal{background:transparent;border:none;width:6px;}"
    "QSplitter#DockSplit::handle:horizontal:hover{background:rgba(128,128,128,0.18);}")


class SidebarShell(QWidget):
    """侧栏外壳：标题行 + 折叠按钮 + 内容区 + 折叠后的图标轨。左右两侧通用（side="left" / "right"）。"""

    COLLAPSED_W = 44
    toggle_requested = Signal(bool)
    rail_clicked = Signal(str)

    def __init__(self, theme: Theme, parent=None, *, title: str = "墨水屏副屏", width: int = 320,
                 side: str = "left", shortcut_hint: str = "Ctrl+B", side_name: str | None = None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._title = title
        self._width = int(width)
        self._collapsed = False
        self._side = "right" if side == "right" else "left"
        self._hint = shortcut_hint
        self._side_name = side_name or ("右侧栏" if self._side == "right" else "左侧栏")
        self.setObjectName("Sidebar")
        self.setFixedWidth(self._width)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)
        self._head = QWidget(self)
        hl = QHBoxLayout(self._head)
        hl.setContentsMargins(8, 10, 14, 4) if self._side == "right" else hl.setContentsMargins(14, 10, 8, 4)
        hl.setSpacing(6)
        self._head_layout = hl
        self.title_label = ElideLabel(title, self._head)
        self.title_label.setObjectName("H2")
        self.title_label.setFont(theme.font(theme.base_pt + 1.5, True))
        icon = "side_r" if self._side == "right" else "side_l"
        self.collapse_btn = IconButton(self._head, theme, icon, self._toggle, size=26, icon_size=17)
        self.collapse_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if self._side == "right":
            hl.addWidget(self.collapse_btn)
            hl.addWidget(self.title_label, 1)
        else:
            hl.addWidget(self.title_label, 1)
            hl.addWidget(self.collapse_btn)
        self._outer.addWidget(self._head)

        self._body = QWidget(self)
        self._body_layout = QVBoxLayout(self._body)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(0)
        self._outer.addWidget(self._body, 1)
        self._content: QWidget | None = None

        self._rail = QWidget(self)
        self._rail.setObjectName("Rail")
        self._rail_layout = QVBoxLayout(self._rail)
        self._rail_layout.setContentsMargins(4, 6, 4, 8)
        self._rail_layout.setSpacing(4)
        self.expand_btn = IconButton(self._rail, theme, icon, self._toggle, size=30, icon_size=18)
        self.expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._rail_layout.addWidget(self.expand_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        self._rail_layout.addStretch(1)
        self._rail_buttons: dict[str, IconButton] = {}
        self._rail_selected: str | None = None
        self._outer.addWidget(self._rail, 1)
        self._rail.hide()
        self.sync_collapse_tip()

    @property
    def side(self) -> str:
        return self._side

    def add_head_widget(self, widget: QWidget) -> None:
        """在标题行放额外小控件：紧挨折叠按钮（左侧栏在其左边，右侧栏在其右边）。"""
        idx = self._head_layout.indexOf(self.collapse_btn)
        self._head_layout.insertWidget(idx + 1 if self._side == "right" else idx, widget)

    def set_content(self, widget: QWidget) -> None:
        if widget is self._content:
            return
        if self._content is not None:
            # 先隐藏再摘出：setParent(None) 会让可见控件变成独立顶层窗口，
            # 残留在原位置画出按钮（数据明细的设置按钮曾浮在侧栏标题旁）。
            self._content.hide()
            self._content.setParent(None)
        self._content = widget
        self._body_layout.addWidget(widget)
        widget.show()

    def set_title(self, text: str) -> None:
        self._title = text
        self.title_label.setText(text)

    def set_width(self, width: int) -> None:
        self._width = int(width)
        if not self._collapsed:
            self.setFixedWidth(self._width)

    def remember_width(self, width: int) -> None:
        """只记下展开宽度、不锁死（放在 QSplitter 里由分隔条拖宽时用）。"""
        self._width = int(width)

    def set_collapsed(self, collapsed: bool) -> None:
        self._collapsed = bool(collapsed)
        self._head.setVisible(not self._collapsed)
        self._body.setVisible(not self._collapsed)
        self._rail.setVisible(self._collapsed)
        self.setFixedWidth(self.COLLAPSED_W if self._collapsed else self._width)
        self.sync_collapse_tip()

    @property
    def collapsed(self) -> bool:
        return self._collapsed

    def _toggle(self) -> None:
        self.toggle_requested.emit(not self._collapsed)

    def rail_add(self, key: str, icon: str, tooltip: str = "") -> None:
        btn = IconButton(self._rail, self._theme, icon, lambda k=key: self.rail_clicked.emit(k),
                         tooltip=tooltip, size=34, icon_size=19)
        self._rail_buttons[key] = btn
        self._rail_layout.insertWidget(self._rail_layout.count() - 1, btn, 0,
                                       Qt.AlignmentFlag.AlignHCenter)
        if key == self._rail_selected:
            self._style_rail_button(key, btn)

    def rail_set(self, items) -> None:
        """整体替换图标轨：items = [(key, icon, tooltip), ...]；展开按钮保留在最上面。"""
        for btn in self._rail_buttons.values():
            self._rail_layout.removeWidget(btn)
            btn.hide()
            btn.setParent(None)
            btn.deleteLater()
        self._rail_buttons = {}
        self._rail_selected = None
        for item in items:
            key, icon = item[0], item[1]
            self.rail_add(key, icon, item[2] if len(item) > 2 else "")

    def rail_keys(self) -> list[str]:
        return list(self._rail_buttons)

    def _style_rail_button(self, k: str, btn: IconButton) -> None:
        sel = k == self._rail_selected
        btn.setProperty("selected", sel)
        btn.setStyleSheet(
            f"QToolButton{{background:{self._theme.select if sel else 'transparent'};border-radius:4px;}}"
            f"QToolButton:hover{{background:{self._theme.hover};}}")

    def rail_select(self, key: str | None) -> None:
        self._rail_selected = key
        for k, btn in self._rail_buttons.items():
            self._style_rail_button(k, btn)

    def sync_collapse_tip(self) -> None:
        tail = f" · {self._hint}" if self._hint else ""
        self.collapse_btn.setToolTip(("展开" if self._collapsed else "收起") + self._side_name + tail)
        self.expand_btn.setToolTip("展开" + self._side_name + tail)


class Card(QFrame):
    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.setObjectName("Card")
        self.setStyleSheet(f"QFrame#Card{{background:{theme.card};border:1px solid {theme.line};border-radius: 0;}}")


class Badge(QLabel):
    def __init__(self, text: str, theme: Theme, *, tone: str = "muted", parent=None) -> None:
        super().__init__(text, parent)
        self._theme = theme
        self.setFont(theme.font(theme.base_pt - 1.5))
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        c = {"muted": self._theme.ink2, "ok": self._theme.color("ok"), "warn": self._theme.color("warn"),
             "err": self._theme.color("err"), "ink": self._theme.ink}.get(tone, self._theme.ink2)
        bg = {"muted": self._theme.color("sunken"), "ok": self._theme.color("moss_soft"),
              "warn": self._theme.color("ochre_soft"), "err": self._theme.color("vermilion_soft")}.get(
            tone, self._theme.color("sunken"))
        self.setStyleSheet(f"QLabel{{color:{c};background:{bg};border-radius:5px;padding:1px 6px;}}")



