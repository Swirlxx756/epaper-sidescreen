"""画布工坊（Qt）：工具栏 / 画布 / 组件库 / 属性 / 图层 / 停靠区。"""
from __future__ import annotations

import copy
import logging
import re
from datetime import datetime

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor, QDrag, QFontMetrics, QImage, QKeyEvent, QPainter, QPen, QPixmap, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMainWindow, QMenu, QPlainTextEdit, QPushButton,
    QSizePolicy, QSpinBox, QSplitter, QToolButton, QVBoxLayout, QWidget,
)

import studio_editor
import studio_model
import todo_page
from .controller import Task
from .lifecycle import Lifecycle, is_alive
from .theme import Theme, pil_to_qimage
from .widgets import ComboBox, DOCK_SPLIT_QSS, HairLine, IconButton, ScrollArea, SidebarShell

log = logging.getLogger("epaper_host.qt.studio")

CARD_MIME = "application/x-epaper-studio-card"
ELEMENT_MIME = "application/x-epaper-studio-element"

_TYPE_LABELS = dict(studio_model.ELEMENT_TYPES)


def element_type_label(element: dict, controller) -> str:
    """元素的显示名：组件 / 经典面板取注册表里的中文名，其余按元素类型。"""
    type_ = str(element.get("type") or "")
    props = element.get("props") or {}
    if type_ == "component":
        kind = str(props.get("kind") or "")
        try:
            for k, label, _cat in controller.component_choices():
                if k == kind:
                    return str(label)
        except Exception:  # noqa: BLE001
            pass
        return "组件"
    if type_ == "classic":
        panel = str(props.get("panel") or "")
        try:
            info = studio_model.classic_panels().get(panel)
            if info and info.get("label"):
                return str(info["label"])
        except Exception:  # noqa: BLE001
            pass
        return "经典面板"
    return _TYPE_LABELS.get(type_, type_)


def _option_label(type_: str, key: str, value) -> str:
    for item in studio_model.PROP_SCHEMA.get(type_, []):
        if item.get("key") == key:
            for opt_value, opt_label in item.get("options") or []:
                if opt_value == value:
                    return str(opt_label)
    return str(value or "")


def _short_label(text: str) -> str:
    text = str(text or "").strip()
    for mark in (" (", "（"):
        if mark in text:
            text = text.split(mark, 1)[0]
    return text.strip()


def element_summary(element: dict, field_labels: dict | None = None) -> str:
    """列表 / 属性标题里的一行内容摘要（不显示内部 id）。"""
    props = element.get("props") or {}
    type_ = element.get("type")
    if type_ == "text":
        text = " ".join(str(props.get("text") or "").split())
        if "{" in text and field_labels:
            def repl(match) -> str:
                key = match.group(1).split("|", 1)[0].strip()
                label = field_labels.get(key)
                return _short_label(label) if label else key.rsplit(".", 1)[-1]

            text = re.sub(r"\{([^{}]+)\}", repl, text)
        return " ".join(text.split())[:20]
    if type_ == "image":
        path = str(props.get("path") or "").replace("\\", "/")
        return path.rsplit("/", 1)[-1][:20]
    if type_ == "icon":
        return _option_label("icon", "name", props.get("name"))
    return ""


class StudioCanvas(QWidget):
    """画布：贴渲染图 + 选择框 / 手柄 / 网格吸附线 / 框选。"""

    changed = Signal(bool)          # True = 快速渲染（拖动中）
    selection_changed = Signal()
    edit_requested = Signal()
    context_requested = Signal(QPoint)

    def __init__(self, theme: Theme, controller: studio_editor.EditorController, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._ctl = controller
        self._image: QImage | None = None
        self._pm: QPixmap | None = None
        self._canvas_size = controller.canvas_size
        self._zoom = 0.0                # 0 = 适应
        self._offset = QPointF(0, 0)
        self._panning = False
        self._pan_start = QPointF(0, 0)
        self._drag = False
        self._hover_handle: str | None = None
        self._space = False
        self._drag_render_timer = QTimer(self)
        self._drag_render_timer.setSingleShot(True)
        self._drag_render_timer.setInterval(90)
        self._drag_render_timer.timeout.connect(lambda: self.changed.emit(True))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setMinimumSize(400, 300)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    # -- 变换 ---------------------------------------------------------------
    def set_image(self, image: QImage | None, size: tuple[int, int] | None = None) -> None:
        self._image = image
        self._pm = QPixmap.fromImage(image) if image is not None else None
        if size:
            self._canvas_size = size
        self.update()

    def set_zoom(self, zoom: float) -> None:
        self._zoom = max(0.0, float(zoom))
        self._offset = QPointF(0, 0)
        self.update()

    @property
    def zoom(self) -> float:
        if self._zoom > 0:
            return self._zoom
        cw, ch = self._canvas_size
        return max(0.2, min((self.width() - 48) / max(1, cw), (self.height() - 48) / max(1, ch)))

    def _origin(self) -> QPointF:
        cw, ch = self._canvas_size
        z = self.zoom
        return QPointF((self.width() - cw * z) / 2, (self.height() - ch * z) / 2) + self._offset

    def to_logical(self, pos: QPointF) -> tuple[float, float]:
        o = self._origin()
        z = self.zoom
        return (pos.x() - o.x()) / z, (pos.y() - o.y()) / z

    def to_screen(self, x: float, y: float) -> QPointF:
        o = self._origin()
        z = self.zoom
        return QPointF(o.x() + x * z, o.y() + y * z)

    # -- 绘制 ---------------------------------------------------------------
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        # 与「屏幕预览」页一致：画在页面底色上，纸面只有细边 + 很淡的影子
        p.fillRect(self.rect(), QColor(self._theme.color("bg")))
        cw, ch = self._canvas_size
        o = self._origin()
        z = self.zoom
        paper = QRectF(o.x(), o.y(), cw * z, ch * z)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(0, 0, 0, 36 if self._theme.dark else 22))
        p.drawRect(paper.translated(2, 2))
        p.setBrush(QColor(self._theme.color("paper")))
        p.drawRect(paper)
        if self._pm is not None:
            pm = self._pm
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, z < 1.0)
            p.drawPixmap(paper, pm, QRectF(pm.rect()))
        border = QPen(QColor(self._theme.color("line_strong", "#8b8478")), 1)
        border.setCosmetic(True)
        p.setPen(border)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(paper)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self._paint_overlay(p, o, z)
        if self._ctl.editing_component and not self._ctl._els():
            self._paint_empty_hint(p, paper)
        p.end()

    EMPTY_HINT = ("① 从左侧「基础元素」点一下或拖进来",
                  "② 选中元素，在右侧「属性」里绑定数据字段",
                  "③ 点上方「保存」，组件会出现在「我的组件」")

    def _paint_empty_hint(self, p: QPainter, paper: QRectF) -> None:
        """组件编辑模式下画布还是空的：在纸面下方提示三步做法。"""
        p.setPen(QColor(self._theme.ink2))
        p.setFont(self._theme.font(self._theme.base_pt - 0.5))
        fm = QFontMetrics(p.font())
        lh = fm.height() + 4
        block_h = lh * len(self.EMPTY_HINT)
        w = max(fm.horizontalAdvance(t) for t in self.EMPTY_HINT)
        if paper.height() >= block_h + 16 and paper.width() >= w + 16:
            y = paper.center().y() - block_h / 2      # 纸面够大：写在纸面中间
        else:
            y = min(paper.bottom() + 14, self.height() - block_h - 6)   # 纸面太小：写在下方
        x = paper.center().x() - w / 2
        for i, t in enumerate(self.EMPTY_HINT):
            p.drawText(QPointF(x, y + fm.ascent() + i * lh), t)

    def _paint_overlay(self, p: QPainter, o: QPointF, z: float) -> None:
        ctl = self._ctl
        sel = ctl.selection_bbox()
        dimmed = ctl.dimmed_ids()
        if dimmed:
            for e in ctl.elements():
                if e["id"] not in dimmed:
                    continue
                r = QRectF(o.x() + e["x"] * z, o.y() + e["y"] * z, e["w"] * z, e["h"] * z)
                p.fillRect(r, QColor(0, 0, 0, 90))
        if sel is not None:
            x, y, w, h = sel
            r = QRectF(o.x() + x * z, o.y() + y * z, w * z, h * z)
            p.setPen(QPen(QColor(self._theme.color("guide")), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(r)
            if ctl._handles_allowed():
                p.setBrush(QColor("#ffffff"))
                p.setPen(QPen(QColor(self._theme.color("guide")), 1.4))
                for name, (hx, hy) in ctl._handle_points(sel).items():
                    cx, cy = o.x() + hx * z, o.y() + hy * z
                    p.drawRect(QRectF(cx - 3.5, cy - 3.5, 7, 7))
        for axis, pos in ctl.drag_guides:
            if axis == "v":
                x = o.x() + pos * z
                p.setPen(QPen(QColor(self._theme.color("guide")), 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, 0), QPointF(x, self.height()))
            else:
                y = o.y() + pos * z
                p.setPen(QPen(QColor(self._theme.color("guide")), 1, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(0, y), QPointF(self.width(), y))
        m = ctl.marquee
        if m is not None:
            r = QRectF(o.x() + m[0] * z, o.y() + m[1] * z,
                       (m[2] - m[0]) * z, (m[3] - m[1]) * z)
            p.setPen(QPen(QColor(self._theme.color("guide")), 1))
            p.setBrush(QColor(14, 138, 154, 28))
            p.drawRect(r)
        iso = ctl.isolated_group
        if iso:
            group = [e for e in ctl.elements() if e.get("group") == iso]
            if group:
                x = min(e["x"] for e in group)
                y = min(e["y"] for e in group)
                x1 = max(e["x"] + e["w"] for e in group)
                y1 = max(e["y"] + e["h"] for e in group)
                p.setPen(QPen(QColor(self._theme.color("guide")), 1, Qt.PenStyle.DotLine))
                p.drawRect(QRectF(o.x() + x * z - 2, o.y() + y * z - 2, (x1 - x) * z + 4, (y1 - y) * z + 4))

    # -- 鼠标 ---------------------------------------------------------------
    def _logical(self, event) -> tuple[float, float]:
        return self.to_logical(event.position())

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = True
            self._pan_start = event.position() - self._offset
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._space:
                self._panning = True
                self._pan_start = event.position() - self._offset
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                return
            x, y = self._logical(event)
            kind = self._ctl.begin_drag(x, y, additive=bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier))
            self._drag = kind is not None
            self.selection_changed.emit()
            self.update()
            if self._drag and kind != "marquee":
                self._drag_render_timer.start()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._panning:
            self._offset = event.position() - self._pan_start
            self.update()
            return
        x, y = self._logical(event)
        if self._drag:
            changed = self._ctl.update_drag(
                x, y, shift=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier),
                alt=bool(event.modifiers() & Qt.KeyboardModifier.AltModifier))
            if changed:
                self.selection_changed.emit()
                if not self._drag_render_timer.isActive():
                    self._drag_render_timer.start()
            self.update()
            return
        eid, handle = self._ctl.hit_test(x, y)
        self._hover_handle = handle
        if handle not in (None, "move"):
            cursors = {"nw": Qt.CursorShape.SizeFDiagCursor, "se": Qt.CursorShape.SizeFDiagCursor,
                       "ne": Qt.CursorShape.SizeBDiagCursor, "sw": Qt.CursorShape.SizeBDiagCursor,
                       "n": Qt.CursorShape.SizeVerCursor, "s": Qt.CursorShape.SizeVerCursor,
                       "e": Qt.CursorShape.SizeHorCursor, "w": Qt.CursorShape.SizeHorCursor}
            self.setCursor(cursors.get(handle, Qt.CursorShape.ArrowCursor))
        elif eid is not None:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.MiddleButton:
            self._panning = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            return
        if event.button() == Qt.MouseButton.LeftButton:
            if self._panning:
                self._panning = False
                self.setCursor(Qt.CursorShape.ArrowCursor)
                return
            if self._drag:
                self._drag = False
                changed = self._ctl.end_drag()
                self.selection_changed.emit()
                self.update()
                if changed:
                    self.changed.emit(False)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        x, y = self._logical(event)
        eid, handle = self._ctl.hit_test(x, y)
        if eid is None:
            return
        e = self._ctl.get(eid)
        if e and e.get("group"):
            self._ctl.enter_group(e["group"])
            self.selection_changed.emit()
            self.update()
        self.edit_requested.emit()

    def wheelEvent(self, event) -> None:  # noqa: N802
        step = 1.12 if event.angleDelta().y() > 0 else 1 / 1.12
        old = self.zoom
        new = max(0.25, min(6.0, old * step))
        if abs(new - old) < 0.001:
            return
        # 围绕指针缩放
        before = self.to_logical(event.position())
        factor = new / old
        self._zoom = new
        after = self.to_logical(event.position())
        self._offset += QPointF((after[0] - before[0]) * new, (after[1] - before[1]) * new)
        self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        mod = event.modifiers()
        key = event.key()
        if key == Qt.Key.Key_Space:
            self._space = True
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            event.accept()
            return
        if key == Qt.Key.Key_Delete or key == Qt.Key.Key_Backspace:
            if self._ctl.delete_selected():
                self._changed()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            dx = -1 if key == Qt.Key.Key_Left else 1 if key == Qt.Key.Key_Right else 0
            dy = -1 if key == Qt.Key.Key_Up else 1 if key == Qt.Key.Key_Down else 0
            step = 10 if mod & Qt.KeyboardModifier.ShiftModifier else 1
            if self._ctl.nudge(dx * step, dy * step):
                self._changed()
        elif key == Qt.Key.Key_Escape:
            self._ctl.exit_group()
            self._ctl.clear_selection()
            self.selection_changed.emit()
            self.update()
        elif key == Qt.Key.Key_Z and mod & Qt.KeyboardModifier.ControlModifier:
            if self._ctl.undo() if not (mod & Qt.KeyboardModifier.ShiftModifier) else self._ctl.redo():
                self._changed()
        elif key == Qt.Key.Key_Y and mod & Qt.KeyboardModifier.ControlModifier:
            if self._ctl.redo():
                self._changed()
        elif key == Qt.Key.Key_C and mod & Qt.KeyboardModifier.ControlModifier:
            self._ctl.copy_selected()
        elif key == Qt.Key.Key_V and mod & Qt.KeyboardModifier.ControlModifier:
            if self._ctl.paste():
                self._changed()
        elif key == Qt.Key.Key_D and mod & Qt.KeyboardModifier.ControlModifier:
            if self._ctl.duplicate_selected():
                self._changed()
        elif key == Qt.Key.Key_G and mod & Qt.KeyboardModifier.ControlModifier:
            if mod & Qt.KeyboardModifier.ShiftModifier:
                if self._ctl.ungroup_selected():
                    self._changed()
            elif self._ctl.group_selected():
                self._changed()
        elif key == Qt.Key.Key_A and mod & Qt.KeyboardModifier.ControlModifier:
            self._ctl.select_all()
            self.selection_changed.emit()
            self.update()
        else:
            super().keyPressEvent(event)

    def keyReleaseEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Space:
            self._space = False
            self.setCursor(Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().keyReleaseEvent(event)

    def _changed(self) -> None:
        self.selection_changed.emit()
        self.update()
        self.changed.emit(False)

    def contextMenuEvent(self, event) -> None:  # noqa: N802
        self.context_requested.emit(event.globalPos())

    # -- 拖放 ---------------------------------------------------------------
    def dragEnterEvent(self, event) -> None:  # noqa: N802
        md = event.mimeData()
        if md.hasFormat(CARD_MIME) or md.hasFormat(ELEMENT_MIME):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:  # noqa: N802
        md = event.mimeData()
        if md.hasFormat(CARD_MIME) or md.hasFormat(ELEMENT_MIME):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:  # noqa: N802
        md = event.mimeData()
        x, y = self.to_logical(event.position())
        if md.hasFormat(ELEMENT_MIME):
            type_ = bytes(md.data(ELEMENT_MIME)).decode("utf-8", "ignore")
            if self.drop_element(type_, x, y):
                self._changed()
        else:
            card_id = bytes(md.data(CARD_MIME)).decode("utf-8", "ignore")
            if self._ctl.insert_card(card_id, int(x), int(y)):
                self._changed()
        event.acceptProposedAction()

    def drop_element(self, type_: str, x: float, y: float) -> bool:
        """在逻辑坐标 (x, y) 处放一个基础元素（以落点为中心，夹在画布内）。"""
        if type_ not in dict(PALETTE_ELEMENTS):
            return False
        w, h = studio_model.default_size(type_)
        cw, ch = self._ctl.canvas_size
        nx = int(max(0, min(cw - w, x - w / 2)))
        ny = int(max(0, min(ch - h, y - h / 2)))
        self._ctl.add_element(type_, nx, ny)
        return True


# 基础元素面板：(类型, 图标)。component / classic 走组件库，不在这里。
PALETTE_ELEMENTS: tuple[tuple[str, str], ...] = (
    ("text", "el_text"), ("rect", "el_rect"), ("line", "el_line"), ("bar", "el_bar"),
    ("ring", "el_ring"), ("chart", "el_chart"), ("icon", "el_icon"), ("image", "el_image"),
    ("list", "el_list"),
)


class ElementTile(QToolButton):
    """基础元素小方块：点击插到画布中间，拖动放到指定位置。"""

    picked = Signal(str)

    def __init__(self, theme: Theme, type_: str, icon: str, parent=None) -> None:
        super().__init__(parent)
        self.type_ = type_
        self._press: QPoint | None = None
        label = _TYPE_LABELS.get(type_, type_)
        self.setText(label)
        self.setIcon(theme.icon(icon, 18))
        self.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        self.setFont(theme.font(theme.base_pt - 1.5))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(f"添加{label}：点一下放到画布中间，或拖到画布上")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(46)
        self.setStyleSheet(
            "QToolButton{border:none;border-radius:5px;padding:3px 0;}"
            f"QToolButton:hover{{background:{theme.hover};}}")

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (self._press is not None and event.buttons() & Qt.MouseButton.LeftButton
                and (event.position().toPoint() - self._press).manhattanLength()
                >= QApplication.startDragDistance()):
            self._press = None
            self.setDown(False)
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(ELEMENT_MIME, self.type_.encode("utf-8"))
            drag.setMimeData(mime)
            drag.setPixmap(self.icon().pixmap(22, 22))
            drag.exec(Qt.DropAction.CopyAction)
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        clicked = self._press is not None and self.rect().contains(event.position().toPoint())
        self._press = None
        super().mouseReleaseEvent(event)
        if clicked and event.button() == Qt.MouseButton.LeftButton:
            self.picked.emit(self.type_)


class ElementPalette(QWidget):
    """九种基础元素，5 列网格。"""

    element_picked = Signal(str)
    COLS = 5

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(2)
        grid.setVerticalSpacing(2)
        self.tiles: dict[str, ElementTile] = {}
        for i, (type_, icon) in enumerate(PALETTE_ELEMENTS):
            tile = ElementTile(theme, type_, icon, self)
            tile.picked.connect(self.element_picked.emit)
            self.tiles[type_] = tile
            grid.addWidget(tile, i // self.COLS, i % self.COLS)


class LibraryCard(QWidget):
    clicked = Signal(str)
    edit_requested = Signal(str)

    def __init__(self, theme: Theme, card: dict, pixmap: QPixmap | None, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.card = card
        self._pm = pixmap
        self.setFixedHeight(58)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip(f"{card.get('name')} · {card.get('w')}×{card.get('h')}\n点击插入，拖到画布指定位置")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._click_timer = QTimer(self)
        self._click_timer.setSingleShot(True)
        self._click_timer.setInterval(max(120, QApplication.doubleClickInterval()))
        self._click_timer.timeout.connect(lambda: self.clicked.emit(str(self.card.get("id"))))
        tip = ("编辑（内置组件会另存一份到「我的组件」）" if card.get("builtin")
               else "编辑这个组件")
        self.edit_btn = IconButton(self, theme, "pencil", self._request_edit, size=24, icon_size=14,
                                   tooltip=tip)
        self.edit_btn.hide()                 # 鼠标移上来才出现

    def _request_edit(self) -> None:
        self._click_timer.stop()
        self.edit_requested.emit(str(self.card.get("id")))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.edit_btn.move(self.width() - self.edit_btn.width() - 5, 5)

    def enterEvent(self, event) -> None:  # noqa: N802
        self.edit_btn.show()
        self.edit_btn.raise_()
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self.edit_btn.hide()
        self.update()
        super().leaveEvent(event)

    def set_pixmap(self, pm: QPixmap) -> None:
        self._pm = pm
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        hover = self.underMouse()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self._theme.hover if hover else self._theme.color("surface")))
        p.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 6, 6)
        box = QRectF(6, 6, 72, 46)
        p.setBrush(QColor("#ffffff"))
        p.setPen(QPen(QColor(self._theme.line), 1))
        p.drawRect(box)
        if self._pm is not None and not self._pm.isNull():
            sz = self._pm.size()
            scale = min(box.width() / max(1, sz.width()), box.height() / max(1, sz.height()))
            w, h = sz.width() * scale, sz.height() * scale
            target = QRectF(box.center().x() - w / 2, box.center().y() - h / 2, w, h)
            p.drawPixmap(target, self._pm, QRectF(self._pm.rect()))
        p.setPen(QColor(self._theme.ink))
        p.setFont(self._theme.font(self._theme.base_pt - 0.5))
        fm = QFontMetrics(p.font())
        text = fm.elidedText(str(self.card.get("name") or ""), Qt.TextElideMode.ElideRight,
                             int(self.width() - 94 - (28 if hover else 0)))
        p.drawText(QPointF(86, 24), text)
        p.setPen(QColor(self._theme.ink2))
        p.setFont(self._theme.font(self._theme.base_pt - 2))
        p.drawText(QPointF(86, 41), f"{self.card.get('w')}×{self.card.get('h')}")
        p.end()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self._click_timer.start()
        super().mouseReleaseEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if event.buttons() & Qt.MouseButton.LeftButton:
            self._click_timer.stop()
            drag = QDrag(self)
            mime = QMimeData()
            mime.setData(CARD_MIME, str(self.card.get("id")).encode("utf-8"))
            drag.setMimeData(mime)
            if self._pm is not None:
                drag.setPixmap(self._pm.scaled(72, 48, Qt.AspectRatioMode.KeepAspectRatio,
                                               Qt.TransformationMode.SmoothTransformation))
            drag.exec(Qt.DropAction.CopyAction)

    def mouseDoubleClickEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._request_edit()
        super().mouseDoubleClickEvent(event)


class LibraryPanel(QWidget):
    """左侧栏「组件」区：新建组件 + 搜索、基础元素、组件库分组（我的组件在最前、默认展开）。"""

    card_picked = Signal(str)
    card_edit_requested = Signal(str)
    new_component_requested = Signal()
    element_picked = Signal(str)

    def __init__(self, theme: Theme, page: "StudioPage", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._page = page
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(5)
        self.new_component_btn = IconButton(self, theme, "plus", self.new_component_requested.emit,
                                            text="新建组件", size=27, icon_size=15,
                                            tooltip="从空白画布开始做一个组件：加基础元素 → 绑定数据 → 保存")
        top.addWidget(self.new_component_btn)
        self.search = QLineEdit(self)
        self.search.setPlaceholderText("搜索组件…")
        self.search.textChanged.connect(lambda _t: self.rebuild())
        top.addWidget(self.search, 1)
        lay.addLayout(top)
        self.elements_label = self._sub("基础元素")
        lay.addWidget(self.elements_label)
        self.palette = ElementPalette(theme, self)
        self.palette.element_picked.connect(self.element_picked.emit)
        lay.addWidget(self.palette)
        lay.addWidget(self._sub("组件库"))
        self.scroll = ScrollArea(theme, self, margins=(0, 0, 2, 0), spacing=4)
        lay.addWidget(self.scroll, 1)
        self.rebuild()

    def _sub(self, text: str) -> QLabel:
        lab = QLabel(text, self)
        lab.setObjectName("Muted")
        lab.setFont(self._theme.font(self._theme.base_pt - 1))
        return lab

    def rebuild(self) -> None:
        body = self.scroll.body
        while self.scroll.vbox.count():
            item = self.scroll.vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        query = self.search.text().strip().lower()
        ctl = self._page.controller
        for group in ctl.library_groups():
            all_cards = group.get("cards") or []
            cards = [c for c in all_cards
                     if not query or query in str(c.get("name", "")).lower()]
            mine_empty = group["id"] == studio_model.DEFAULT_GROUP_ID and not all_cards and not query
            if not cards and not mine_empty:
                continue
            head = QToolButton(body)
            head.setCheckable(True)
            head.setChecked(group["id"] in self._page.expanded_groups)
            head.setArrowType(Qt.ArrowType.DownArrow if head.isChecked() else Qt.ArrowType.RightArrow)
            head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            head.setText(str(group.get("name") or group["id"]))
            head.setFont(self._theme.font(self._theme.base_pt, True))
            head.setStyleSheet("QToolButton{border:none;padding:3px;text-align:left;}")
            holder = QWidget(body)
            holder_layout = QVBoxLayout(holder)
            holder_layout.setContentsMargins(0, 0, 0, 0)
            holder_layout.setSpacing(3)
            holder.setVisible(head.isChecked())
            holder.setProperty("cards_ready", False)
            if mine_empty:
                hint = QLabel("还没有自己的组件。点「新建组件」从空白开始，"
                              "或在画布上选中元素后点右侧的「存为组件」。", holder)
                hint.setObjectName("Muted")
                hint.setWordWrap(True)
                hint.setFont(self._theme.font(self._theme.base_pt - 1))
                holder_layout.addWidget(hint)
                holder.setProperty("cards_ready", True)
                self.empty_hint = hint
            head.toggled.connect(lambda on, gid=group["id"], box=holder, h=head, cs=cards:
                                 self._toggle(gid, box, h, cs, on))
            self.scroll.vbox.addWidget(head)
            self.scroll.vbox.addWidget(holder)
            if head.isChecked():
                self._fill_group(holder, cards)
        self.scroll.vbox.addStretch(1)

    def _fill_group(self, holder: QWidget, cards: list[dict]) -> None:
        if holder.property("cards_ready"):
            return
        holder.setProperty("cards_ready", True)
        layout = holder.layout()
        for card in cards:
            widget = LibraryCard(self._theme, card, None, holder)
            widget.clicked.connect(self.card_picked.emit)
            widget.edit_requested.connect(self.card_edit_requested.emit)
            layout.addWidget(widget)
            self._page.request_card_preview(card, widget)

    def _toggle(self, gid: str, holder: QWidget, head: QToolButton, cards: list[dict], on: bool) -> None:
        head.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        if on:
            self._fill_group(holder, cards)
            holder.setVisible(True)
            self._page.expanded_groups.add(gid)
        else:
            holder.setVisible(False)
            self._page.expanded_groups.discard(gid)


class PropsPanel(QWidget):
    """属性检查器：几何 + schema 字段。"""

    changed = Signal()

    def __init__(self, theme: Theme, page: "StudioPage", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._page = page
        self._eid: str | None = None
        self._loading = False
        self._pending_prop: tuple | None = None
        self._prop_timer = QTimer(self)
        self._prop_timer.setSingleShot(True)
        self._prop_timer.setInterval(260)
        self._prop_timer.timeout.connect(self._flush_prop)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.save_card_btn = QPushButton("存为组件", self)
        self.save_card_btn.setToolTip("把选中的元素存进组件库的「我的组件」")
        self.save_card_btn.clicked.connect(page.on_save_card)
        self.explode_btn = QPushButton("拆成元素", self)
        self.explode_btn.setToolTip("把成品组件拆成一组文字 / 线条等基础元素，可以逐个修改，再存为自己的组件")
        self.explode_btn.clicked.connect(page._explode)
        btns = QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(5)
        btns.addWidget(self.save_card_btn, 1)
        btns.addWidget(self.explode_btn, 1)
        lay.addLayout(btns)
        self.scroll = ScrollArea(theme, self, margins=(0, 0, 2, 0), spacing=6)
        lay.addWidget(self.scroll, 1)

    def refresh(self, eid: str | None) -> None:
        self._eid = eid
        self._prop_timer.stop()
        self._pending_prop = None
        while self.scroll.vbox.count():
            item = self.scroll.vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        self.explode_btn.setVisible(False)
        if not eid:
            n = len(self._page.controller.selection)
            self.save_card_btn.setEnabled(n > 1)
            self.save_card_btn.setVisible(n > 1)     # 多选时也能直接存为组件
            empty = QLabel(f"已选 {n} 个元素" if n > 1 else "未选择", self.scroll.body)
            empty.setObjectName("Muted")
            empty.setFont(self._theme.font(self._theme.base_pt - 1))
            self.scroll.vbox.addWidget(empty)
            self.scroll.vbox.addStretch(1)
            return
        self.save_card_btn.setVisible(True)
        self.save_card_btn.setEnabled(True)
        e = self._page.controller.get(eid)
        if e is None:
            return
        self.explode_btn.setVisible(e.get("type") == "component")
        self._loading = True
        name = QLineEdit(str(e.get("name") or ""), self.scroll.body)
        name.editingFinished.connect(lambda: self._set_meta("name", name.text()))
        self._field("名称", name)
        geo = QWidget(self.scroll.body)
        from PySide6.QtWidgets import QGridLayout
        gl = QGridLayout(geo)
        gl.setContentsMargins(0, 0, 0, 0)
        gl.setHorizontalSpacing(3)
        gl.setVerticalSpacing(3)
        for i, (key, label) in enumerate((("x", "X"), ("y", "Y"), ("w", "宽"), ("h", "高"))):
            box = QSpinBox(geo)
            box.setRange(-1000, 5000)
            box.setValue(int(e.get(key, 0)))
            box.setPrefix(label + " ")
            box.valueChanged.connect(lambda v, k=key: self._set_geo(k, v))
            gl.addWidget(box, i // 2, i % 2)
        self._field("位置", geo)
        opts = QWidget(self.scroll.body)
        ol = QHBoxLayout(opts)
        ol.setContentsMargins(0, 0, 0, 0)
        for key, label in (("hidden", "隐藏"), ("locked", "锁定")):
            from PySide6.QtWidgets import QCheckBox
            cb = QCheckBox(label, opts)
            cb.setChecked(bool(e.get(key)))
            cb.toggled.connect(lambda on, k=key: self._set_meta(k, bool(on)))
            ol.addWidget(cb)
        self._field("", opts)
        type_label = QLabel(f"类型：{element_type_label(e, self._page.controller)}", self.scroll.body)
        type_label.setObjectName("Muted")
        type_label.setFont(self._theme.font(self._theme.base_pt - 1))
        self.scroll.vbox.addWidget(type_label)
        schema = self._page.controller.prop_schema(e["type"], e)
        props = e.get("props") or {}
        for item in schema:
            if not self._when_ok(item.get("when"), props):
                continue
            widget = self._build_field(item, props.get(item["key"]))
            if widget is not None:
                self.scroll.vbox.addWidget(widget)
        self.scroll.vbox.addStretch(1)
        self._loading = False

    def _when_ok(self, when: dict | None, props: dict) -> bool:
        if not when:
            return True
        return props.get(when.get("key")) in when.get("in", [])

    def _field(self, label: str, widget: QWidget) -> None:
        row = QWidget(self.scroll.body)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(5)
        if label:
            lb = QLabel(label, row)
            lb.setObjectName("Muted")
            lb.setFixedWidth(88)
            lb.setWordWrap(True)
            rl.addWidget(lb)
        rl.addWidget(widget, 1)
        self.scroll.vbox.addWidget(row)

    def _build_field(self, item: dict, value) -> QWidget | None:
        key, kind = item["key"], item["kind"]
        row = QWidget(self.scroll.body)
        rl = QHBoxLayout(row)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(5)
        lb = QLabel(str(item.get("label", key)), row)
        lb.setObjectName("Muted")
        lb.setFixedWidth(88)
        lb.setWordWrap(True)
        lb.setToolTip(str(item.get("label", key)))
        rl.addWidget(lb)
        if kind == "bool":
            from PySide6.QtWidgets import QCheckBox
            w = QCheckBox(row)
            w.setChecked(bool(value))
            w.toggled.connect(lambda on, k=key: self._set_prop(k, bool(on)))
        elif kind == "int":
            w = QSpinBox(row)
            w.setRange(int(item.get("min", -9999)), int(item.get("max", 9999)))
            w.setSingleStep(int(item.get("step", 1)))
            if value is None and item.get("nullable"):
                w.setSpecialValueText("自动")
                w.setMinimum(int(item.get("min", 0)) - 1)
                w.setValue(int(item.get("min", 0)) - 1)
            else:
                w.setValue(int(value if value is not None else item.get("default") or 0))
            w.valueChanged.connect(
                lambda v, k=key, it=item: self._set_prop(k, None if (it.get("nullable") and v < it.get("min", 0))
                                                         else int(v)))
        elif kind == "choice":
            w = ComboBox(row)
            for opt_key, opt_label in item.get("options") or []:
                w.addItem(str(opt_label), opt_key)
            idx = w.findData(value)
            w.setCurrentIndex(max(0, idx))
            w.currentIndexChanged.connect(lambda _i, k=key, box=w: self._set_prop(k, box.currentData()))
        elif kind == "color":
            w = ComboBox(row)
            for opt_key, opt_label in item.get("options") or []:
                w.addItem(str(opt_label), opt_key)
            idx = w.findData(value)
            w.setCurrentIndex(max(0, idx))
            w.currentIndexChanged.connect(lambda _i, k=key, box=w: self._set_prop(k, box.currentData()))
        elif kind == "text":
            if item.get("multiline"):
                w = QPlainTextEdit(row)
                w.setFixedHeight(62)
                w.setPlainText(str(value or ""))
                w.textChanged.connect(lambda k=key, box=w: self._debounce_prop(k, box.toPlainText()))
            else:
                w = QLineEdit(str(value or ""), row)
                w.editingFinished.connect(lambda k=key, box=w: self._set_prop(k, box.text()))
        elif kind == "field":
            w = QWidget(row)
            fl = QHBoxLayout(w)
            fl.setContentsMargins(0, 0, 0, 0)
            fl.setSpacing(3)
            edit = QLineEdit(str(value or ""), w)
            edit.editingFinished.connect(lambda k=key, box=edit: self._set_prop(k, box.text()))
            btn = IconButton(w, self._theme, "more", lambda e=edit, k=key: self._pick_field(e, k),
                             size=24, icon_size=14, tooltip="选择数据字段")
            fl.addWidget(edit, 1)
            fl.addWidget(btn)
            w._edit = edit
        elif kind == "image":
            w = QWidget(row)
            fl = QHBoxLayout(w)
            fl.setContentsMargins(0, 0, 0, 0)
            edit = QLineEdit(str(value or ""), w)
            edit.editingFinished.connect(lambda k=key, box=edit: self._set_prop(k, box.text()))
            btn = IconButton(w, self._theme, "search", lambda e=edit, k=key: self._browse_image(e, k),
                             size=24, icon_size=14, tooltip="选择图片")
            fl.addWidget(edit, 1)
            fl.addWidget(btn)
        elif kind == "dither":
            w = self._build_dither(item, value)
        else:
            return None
        rl.addWidget(w, 1)
        return row

    def _build_dither(self, item: dict, value) -> QWidget:
        """逐项抖动参数：布尔 / 枚举 / 数值都写回 props.dither。"""
        params: dict = dict(value) if isinstance(value, dict) else {}
        try:
            import image_dither
            defaults = dict(getattr(image_dither, "DEFAULTS", None) or
                            image_dither.DitherParams().to_dict())
            algs = [(a, getattr(image_dither, "ALGORITHM_LABELS_CN", {}).get(a, a))
                    for a in image_dither.ALGORITHMS]
            fits = [(a, getattr(image_dither, "FIT_LABELS_CN", {}).get(a, a))
                    for a in image_dither.FIT_MODES]
        except Exception:  # noqa: BLE001
            defaults = dict(getattr(studio_model, "_DITHER_DEFAULTS", {}) or {})
            algs = [("waveshare", "Waveshare")]
            fits = [("cover", "裁切填满"), ("contain", "完整显示"), ("stretch", "拉伸")]
        labels = {"algorithm": "算法", "fit": "适应方式", "black_level": "黑场", "white_level": "白场",
                  "gamma": "伽马", "contrast": "对比度", "brightness": "亮度", "red_boost": "红色增强",
                  "allow_red": "允许红色", "invert": "反相", "rotate": "旋转",
                  "crop_x": "裁切 X", "crop_y": "裁切 Y"}
        box = QWidget(self.scroll.body)
        grid = QGridLayout(box)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(5)
        grid.setVerticalSpacing(3)

        def commit() -> None:
            self._set_prop("dither", dict(params))

        keys = list(item.get("keys") or params.keys() or defaults.keys())
        for i, key in enumerate(keys):
            default = defaults.get(key)
            cur = params.get(key, default)
            lab = QLabel(labels.get(key, key), box)
            lab.setObjectName("Muted")
            lab.setFixedWidth(88)
            lab.setWordWrap(True)
            grid.addWidget(lab, i, 0)
            if isinstance(default, bool):
                from PySide6.QtWidgets import QCheckBox
                ctrl = QCheckBox(box)
                ctrl.setChecked(bool(cur))
                ctrl.toggled.connect(lambda on, k=key: (params.__setitem__(k, bool(on)), commit()))
            elif key in ("algorithm", "fit", "rotate"):
                opts = algs if key == "algorithm" else fits if key == "fit" else [(0, "0°"), (90, "90°"),
                                                                                  (180, "180°"), (270, "270°")]
                ctrl = ComboBox(box)
                for val, text in opts:
                    ctrl.addItem(str(text), val)
                idx = next((j for j in range(ctrl.count()) if ctrl.itemData(j) == cur), 0)
                ctrl.setCurrentIndex(idx)
                ctrl.currentIndexChanged.connect(
                    lambda _j, k=key, b=ctrl: (params.__setitem__(k, b.currentData()), commit()))
            else:
                ranges = {"black_level": (0, 254), "white_level": (1, 255), "gamma": (0.2, 3.0),
                          "contrast": (0.2, 3.0), "brightness": (-1.0, 1.0), "red_boost": (0.0, 3.0),
                          "crop_x": (0.0, 1.0), "crop_y": (0.0, 1.0)}
                lo, hi = ranges.get(key, (0, 255))
                if isinstance(default, float):
                    ctrl = QDoubleSpinBox(box)
                    ctrl.setDecimals(2)
                    ctrl.setSingleStep(0.05)
                else:
                    ctrl = QSpinBox(box)
                ctrl.setRange(lo, hi)
                ctrl.setValue(float(cur) if isinstance(default, float) else int(cur if cur is not None else lo))
                ctrl.valueChanged.connect(lambda v, k=key: (params.__setitem__(k, v), commit()))
            grid.addWidget(ctrl, i, 1)
        grid.setColumnStretch(1, 1)
        return box

    def _pick_field(self, edit: QLineEdit, key: str) -> None:
        menu = QMenu(self)
        menu.setFont(self._theme.font(self._theme.base_pt - 1))
        fields = self._page.controller.data_fields(edit.text())
        for f in fields[:80]:
            act = menu.addAction(f"{f.get('label') or f.get('id')}  ·  {f.get('id')}")
            act.triggered.connect(lambda _c=False, i=f.get("id"): (edit.setText(str(i)),
                                                                   self._set_prop(key, str(i))))
        if not fields:
            menu.addAction("没有匹配的字段").setEnabled(False)
        try:
            menu.exec(edit.mapToGlobal(QPoint(0, edit.height())))
        finally:
            menu.deleteLater()

    def _browse_image(self, edit: QLineEdit, key: str) -> None:
        from PySide6.QtWidgets import QFileDialog
        path, _ = QFileDialog.getOpenFileName(self, "选择图片", "",
                                              "图片 (*.png *.jpg *.jpeg *.bmp *.gif);;所有文件 (*.*)")
        if path:
            edit.setText(path)
            self._set_prop(key, path)

    def _set_prop(self, key: str, value) -> None:
        if self._loading or not self._eid:
            return
        if self._page.controller.update_props(self._eid, {key: value}):
            self._page.on_edited(self._eid, False)

    def _debounce_prop(self, key: str, value) -> None:
        self._pending_prop = (self._eid, key, value)
        self._prop_timer.start()

    def _flush_prop(self) -> None:
        item, self._pending_prop = self._pending_prop, None
        if item is not None:
            eid, key, value = item
            if eid and eid == self._eid:
                self._set_prop(key, value)

    def _set_geo(self, key: str, value: int) -> None:
        if self._loading or not self._eid:
            return
        if self._page.controller.set_geometry(self._eid, **{key: int(value)}):
            self._page.on_edited(self._eid, False)

    def _set_meta(self, key: str, value) -> None:
        if self._loading or not self._eid:
            return
        if self._page.controller.set_meta(self._eid, **{key: value}):
            self._page.on_edited(self._eid, False)


class LayersPanel(QWidget):
    def __init__(self, theme: Theme, page: "StudioPage", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._page = page
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.list = QListWidget(self)
        self.list.setFont(theme.font(theme.base_pt - 0.5))
        self.list.itemClicked.connect(lambda item: self._select(item))
        from .widgets import attach_overlay_scroll
        attach_overlay_scroll(self.list, theme)
        lay.addWidget(self.list, 1)
        bar = QWidget(self)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(3)
        from .widgets import IconButton as IB
        for icon, tip, fn in (("up", "上移", lambda: page._reorder("front")),
                              ("down", "下移", lambda: page._reorder("back")),
                              ("copy", "复制", lambda: page._duplicate()),
                              ("clear", "删除", lambda: page._delete())):
            b = IB(bar, theme, icon, fn, size=25, icon_size=14, tooltip=tip)
            bl.addWidget(b)
        bl.addStretch(1)
        lay.addWidget(bar)
        self._fields: dict[str, str] = {}
        self._type_cache: dict[tuple, str] = {}
        self.refresh()

    def _field_labels(self) -> dict[str, str]:
        if not self._fields:
            try:
                self._fields = {str(f.get("id")): str(f.get("label") or "")
                                for f in self._page.controller.data_fields("")}
            except Exception:  # noqa: BLE001
                self._fields = {}
        return self._fields

    def _label(self, e: dict) -> str:
        props = e.get("props") or {}
        key = (e.get("type"), props.get("kind"), props.get("panel"))
        label = self._type_cache.get(key)
        if label is None:
            label = element_type_label(e, self._page.controller)
            self._type_cache[key] = label
        name = str(e.get("name") or "").strip()
        summary = element_summary(e, self._field_labels())
        title = name or label
        if name and label:
            title = f"{name} · {label}"
        if summary and summary != title and summary != label:
            title = f"{title} · {summary}"
        if e.get("hidden"):
            title += " · 隐藏"
        if e.get("locked"):
            title += " · 锁定"
        return title

    def refresh(self) -> None:
        self.list.clear()
        ctl = self._page.controller
        sel = set(ctl.selection)
        for e in reversed(ctl.elements()):
            text = self._label(e)
            item = QListWidgetItem(text, self.list)
            item.setData(Qt.ItemDataRole.UserRole, e["id"])
            item.setToolTip(f"{text} · {e['w']}×{e['h']}")
            if e["id"] in sel:
                item.setSelected(True)

    def _select(self, item: QListWidgetItem) -> None:
        eid = item.data(Qt.ItemDataRole.UserRole)
        self._page.controller.select([eid])
        self._page.canvas.selection_changed.emit()
        self._page.canvas.update()


class StudioPage(QWidget):
    """画布工坊页。左侧只有组件库；右侧停靠区放图层 / 属性两个可折叠面板。"""

    config_changed = Signal(dict)
    push_requested = Signal(bool)     # 由主窗口统一走 push_page()；参数保留兼容
    edit_mode_changed = Signal(bool)
    push_ready = Signal(object, bool)
    preview_ready = Signal(object, str)
    popout_requested = Signal()
    dock_collapsed_changed = Signal(bool, bool)   # (收起?, 是否用户操作；自动收起为 False)

    def __init__(self, theme: Theme, controller, *, studio_cfg: dict | None = None,
                 app_cfg: dict | None = None, last_msgs: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._ctl = controller
        self._life = Lifecycle()
        self.expanded_groups: set[str] = {studio_model.DEFAULT_GROUP_ID}   # 「我的组件」默认展开
        self._last_msgs: dict = last_msgs or {}
        self.controller = studio_editor.EditorController(
            studio_cfg, app_cfg=app_cfg or {}, last_msgs=self._last_msgs)
        self._app_cfg = app_cfg or {}
        self._preview_token = 0
        self._push_token = 0
        self._last_selection: tuple = ()
        self._props_ready = False
        self._last_cfg = copy.deepcopy(self.controller.to_config())
        self._push_allowed = True
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.setInterval(350)
        self._save_timer.timeout.connect(self._emit_config)
        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(320)
        self._render_refresh = False
        self._render_timer.timeout.connect(self._fire_render_timer)
        self.setObjectName("Page")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # 左侧栏（主窗口 / 独立窗口放进 SidebarShell），从上到下：
        #   编辑工具（无标题）→ 布局 → 组件（新建 / 搜索、基础元素、组件库，占满剩余高度）。
        # 推送 / 刷新 / 更多在画布底部状态栏。组件编辑模式下隐藏「布局」。
        self.sidebar = QWidget()
        sl = QVBoxLayout(self.sidebar)
        sl.setContentsMargins(10, 2, 7, 8)
        sl.setSpacing(8)

        def block(parent_layout):
            w = QWidget(self.sidebar)
            v = QVBoxLayout(w)
            v.setContentsMargins(0, 0, 0, 0)
            v.setSpacing(6)
            parent_layout.addWidget(w)
            return w, v

        def row(holder, v, *, spacing: int = 5):
            w = QWidget(holder)
            h = QHBoxLayout(w)
            h.setContentsMargins(0, 0, 0, 0)
            h.setSpacing(spacing)
            v.addWidget(w)
            return h

        def section(holder, v, text: str):
            lab = QLabel(text, holder)
            lab.setFont(theme.font(theme.base_pt, True))
            v.addWidget(lab)
            return lab

        def ib(parent, icon, slot, tip, **kw):
            return IconButton(parent, theme, icon, slot, size=26, icon_size=15, tooltip=tip, **kw)

        # ① 编辑工具
        self.tools, tv = block(sl)
        r = row(self.tools, tv)
        self.undo_btn = ib(self.tools, "undo", lambda: self._undo(), "撤销 Ctrl+Z")
        self.redo_btn = ib(self.tools, "redo", lambda: self._redo(), "重做 Ctrl+Y")
        self.snap_btn = ib(self.tools, "grid", self._toggle_snap, "吸附对齐（拖动时按住 Alt 临时关闭）",
                           checkable=True)
        self.snap_btn.setChecked(self.controller.snap_enabled)
        self.align_btn = ib(self.tools, "align", self._show_align_menu, "对齐 / 分布")
        for b_ in (self.undo_btn, self.redo_btn, self.snap_btn, self.align_btn):
            r.addWidget(b_)
        r.addStretch(1)
        r = row(self.tools, tv)
        self.grid_box = ComboBox(self.tools)
        for step in (1, 2, 4, 8):
            self.grid_box.addItem(f"{step} px", step)
        idx = self.grid_box.findData(getattr(self.controller, "grid_step", 2))
        self.grid_box.setCurrentIndex(max(0, idx))
        self.grid_box.setMinimumWidth(56)
        self.grid_box.setToolTip("吸附网格档位")
        self.grid_box.currentIndexChanged.connect(self._on_grid_step)
        self.zoom_box = ComboBox(self.tools)
        for label, value in (("适应", 0), ("50%", 0.5), ("75%", 0.75), ("100%", 1.0),
                             ("150%", 1.5), ("200%", 2.0), ("300%", 3.0)):
            self.zoom_box.addItem(label, value)
        self.zoom_box.setMinimumWidth(56)
        self.zoom_box.setToolTip("画布缩放")
        self.zoom_box.currentIndexChanged.connect(self._on_zoom)
        from PySide6.QtWidgets import QCheckBox
        self.sample = QCheckBox("样例数据", self.tools)
        self.sample.setToolTip("设计时用样例数据填满组件，看排满时的效果")
        self.sample.setChecked(bool(getattr(self.controller, "sample_data", False)))
        self.sample.toggled.connect(self._toggle_sample)
        r.addWidget(self.grid_box, 1)
        r.addWidget(self.zoom_box, 1)
        r.addWidget(self.sample)
        sl.addWidget(HairLine(theme))

        # ② 布局（组件编辑模式下隐藏）
        self.layout_section, lv = block(sl)
        section(self.layout_section, lv, "布局")
        r = row(self.layout_section, lv)
        self.layout_box = ComboBox(self.layout_section)
        self.layout_box.setMinimumWidth(60)
        self.layout_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.layout_box.currentIndexChanged.connect(self._on_layout)
        r.addWidget(self.layout_box, 1)
        self.layout_menu_btn = ib(self.layout_section, "more", self._show_layout_menu,
                                  "重命名 / 新建 / 复制 / 删除布局")
        r.addWidget(self.layout_menu_btn)
        self.layout_line = HairLine(theme)
        sl.addWidget(self.layout_line)

        # ③ 组件
        self.components_title = QLabel("组件", self.sidebar)
        self.components_title.setFont(theme.font(theme.base_pt, True))
        sl.addWidget(self.components_title)
        self.library = LibraryPanel(theme, self, self.sidebar)
        self.library.card_picked.connect(self._insert_card)
        self.library.card_edit_requested.connect(self.edit_component)
        self.library.new_component_requested.connect(lambda: self.edit_component(None))
        self.library.element_picked.connect(self._add_element)
        sl.addWidget(self.library, 1)

        self.component_edit_bar = QFrame(self)
        self.component_edit_bar.setObjectName("Toolbar")
        el = QHBoxLayout(self.component_edit_bar)
        el.setContentsMargins(10, 5, 8, 5)
        el.setSpacing(6)
        accent = QFrame(self.component_edit_bar)
        accent.setFixedWidth(4)
        accent.setStyleSheet(f"background:{theme.color('guide')};border:none;")
        el.addWidget(accent)
        edit_title = QLabel("正在编辑组件：", self.component_edit_bar)
        edit_title.setFont(theme.font(theme.base_pt, True))
        el.addWidget(edit_title)
        self.comp_name_edit = QLineEdit(self.component_edit_bar)
        self.comp_name_edit.setMinimumWidth(150)
        self.comp_name_edit.editingFinished.connect(self._commit_component_meta)
        el.addWidget(self.comp_name_edit)
        el.addWidget(QLabel("尺寸", self.component_edit_bar))
        self.comp_w_spin = QSpinBox(self.component_edit_bar)
        self.comp_w_spin.setRange(24, 400)
        self.comp_w_spin.setFixedWidth(74)
        self.comp_w_spin.valueChanged.connect(self._commit_component_meta)
        el.addWidget(self.comp_w_spin)
        el.addWidget(QLabel("×", self.component_edit_bar))
        self.comp_h_spin = QSpinBox(self.component_edit_bar)
        self.comp_h_spin.setRange(24, 300)
        self.comp_h_spin.setFixedWidth(74)
        self.comp_h_spin.valueChanged.connect(self._commit_component_meta)
        el.addWidget(self.comp_h_spin)
        el.addStretch(1)
        self.comp_undo_btn = IconButton(self.component_edit_bar, theme, "reset", self._undo,
                                        size=26, icon_size=15, tooltip="撤销 Ctrl+Z")
        self.comp_redo_btn = IconButton(self.component_edit_bar, theme, "refresh", self._redo,
                                        size=26, icon_size=15, tooltip="重做 Ctrl+Y")
        el.addWidget(self.comp_undo_btn)
        el.addWidget(self.comp_redo_btn)
        self.comp_cancel_btn = QPushButton("取消", self.component_edit_bar)
        self.comp_cancel_btn.clicked.connect(self.on_cancel_component)
        self.comp_save_btn = QPushButton("保存", self.component_edit_bar)
        self.comp_save_btn.setObjectName("Primary")
        self.comp_save_btn.clicked.connect(self.on_save_component)
        el.addWidget(self.comp_cancel_btn)
        el.addWidget(self.comp_save_btn)
        self.component_edit_bar.hide()
        outer.addWidget(self.component_edit_bar)

        self.split = QSplitter(Qt.Orientation.Horizontal, self)
        self.split.setChildrenCollapsible(False)
        self.canvas = StudioCanvas(theme, self.controller, self.split)
        self.split.addWidget(self.canvas)
        prefs = self.controller.ui_prefs() or {}
        self._dock_w = int(prefs.get("right_w") or 260) * theme.scale
        self._dock_w = max(240 * theme.scale, min(520 * theme.scale, self._dock_w))
        self._dock_size_pending = False
        self.dock = SidebarShell(theme, self.split, title="图层 / 属性", width=int(self._dock_w),
                                 side="right", shortcut_hint="Ctrl+Shift+B", side_name="右侧栏")
        body = QWidget()
        dl = QVBoxLayout(body)
        dl.setContentsMargins(8, 2, 8, 6)
        dl.setSpacing(4)
        self._dock_layout = dl
        self._dock_heads: dict[str, QToolButton] = {}
        self.layers_panel = LayersPanel(theme, self, body)
        self.props_panel = PropsPanel(theme, self, body)
        for i, (pid, title, panel) in enumerate(
                (("layers", "图层", self.layers_panel), ("props", "属性", self.props_panel))):
            if i:
                dl.addWidget(HairLine(theme))
            head = QToolButton(body)
            head.setCheckable(True)
            head.setChecked(True)
            head.setCursor(Qt.CursorShape.PointingHandCursor)
            head.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            head.setText(title)
            head.setFont(theme.font(theme.base_pt, True))
            head.setStyleSheet(
                "QToolButton{border:none;padding:4px 4px;text-align:left;}"
                f"QToolButton:hover{{background:{theme.hover};border-radius:4px;}}")
            head.setToolTip(("折叠" if head.isChecked() else "展开") + title)
            head.toggled.connect(lambda on, p=pid: self._on_dock_fold_click(p, on))
            self._dock_heads[pid] = head
            dl.addWidget(head)
            dl.addWidget(panel, 1)
        dl.addStretch(0)                     # 两个面板都折叠时才占位，表头始终贴顶
        self.dock.set_content(body)
        self.dock.rail_set([("layers", "layers", "图层"), ("props", "props", "属性")])
        self.dock.rail_clicked.connect(self._on_dock_rail)
        self.dock.toggle_requested.connect(lambda collapsed: self.set_dock_collapsed(collapsed))
        self.split.addWidget(self.dock)
        self.split.setStretchFactor(0, 1)
        self.split.setStretchFactor(1, 0)
        self._dock_split = self.split         # 当前承载 dock 的分割器；adopt_dock() 后换成窗口级分割器
        self.split.splitterMoved.connect(self._on_split_moved)
        outer.addWidget(self.split, 1)
        self._dock_visible = not bool(prefs.get("dock_collapsed"))
        self._apply_dock_state()
        self._apply_dock_folded(list(prefs.get("dock_folded") or []), save=False)
        self.split.setSizes([800, int(self._dock_w)])

        bottom = QWidget(self)
        bl = QHBoxLayout(bottom)
        bl.setContentsMargins(10, 3, 8, 4)
        bl.setSpacing(6)
        self.size_label = QLabel("-- / 32 KB", bottom)
        self.size_label.setObjectName("Num")
        self.size_label.setFont(theme.num_font(theme.base_pt - 0.5, True))
        self.size_label.setToolTip("推送数据大小 / 上限")
        self.status_label = QLabel("", bottom)
        self.status_label.setObjectName("Muted")
        bl.addWidget(self.status_label, 1)
        bl.addWidget(self.size_label)
        self.refresh_btn = IconButton(bottom, theme, "refresh", self._refresh_data,
                                      size=26, icon_size=15, tooltip="刷新数据 · F5")
        self.push_btn = QPushButton("推送", bottom)
        self.push_btn.setObjectName("Primary")
        self.push_btn.setToolTip("推送画布 · Ctrl+P")
        self.push_btn.clicked.connect(lambda: self.push_requested.emit(False))
        self.more_btn = IconButton(bottom, theme, "more", self._show_more_menu,
                                   size=26, icon_size=15, tooltip="更多")
        bl.addWidget(self.refresh_btn)
        bl.addWidget(self.push_btn)
        bl.addWidget(self.more_btn)
        self.status_bar = bottom
        outer.addWidget(bottom)

        self.canvas.changed.connect(self.on_canvas_changed)
        self.canvas.selection_changed.connect(self._on_selection)
        self.canvas.edit_requested.connect(self._focus_props)
        self.canvas.context_requested.connect(self._show_context)

        self._sync_layouts()
        self._on_selection()
        self._sync_edit_mode()
        self.request_render(full=True)

    # -- 数据 / 配置 ---------------------------------------------------------
    def set_context(self, last_msgs: dict, app_cfg: dict, *, refresh: bool = False) -> None:
        self._last_msgs = last_msgs or {}
        self._app_cfg = app_cfg or {}
        self.controller.set_data_context(last_msgs=self._last_msgs, app_cfg=self._app_cfg)
        if refresh:
            self._render_refresh = True
            self._render_timer.start()

    def sync_config(self, studio_cfg: dict) -> None:
        if not isinstance(studio_cfg, dict):
            return
        content = {k: v for k, v in studio_cfg.items() if k != "ui"}
        mine = {k: v for k, v in self.controller.to_config().items() if k != "ui"}
        if content != mine:
            ctl = self.controller
            # 只同步内容：保留本页自己的界面偏好（停靠区宽度 / 收起 / 折叠）和进行中的组件编辑
            ui = copy.deepcopy(getattr(ctl, "_ui", None))
            editing = None
            if ctl.editing_component:
                # 组件编辑状态整套留下（含退出时要恢复的 _comp_saved），否则保存 / 取消会因 _comp_saved=None 报错
                editing = {k: getattr(ctl, k) for k in
                           ("_comp", "_comp_els", "_comp_saved", "selection", "_last_key")}
                # load_config 会就地 clear() 撤销栈，必须拷贝
                editing["_undo"], editing["_redo"] = list(ctl._undo), list(ctl._redo)
            ctl.load_config(studio_cfg)
            if isinstance(ui, dict):
                ctl._ui = ui
            if editing is not None:
                for k, v in editing.items():
                    setattr(ctl, k, v)
                saved = ctl._comp_saved
                if isinstance(saved, dict):
                    # 整屏撤销栈是同步前的内容，留着会让一次 Ctrl+Z 把别处的改动撤掉
                    saved["undo"], saved["redo"] = [], []
                    saved["selection"] = []
                ctl.version += 1
            self._sync_edit_mode()
            self._sync_layouts()
            self._last_cfg = copy.deepcopy(self.controller.to_config())
            self.request_render(full=True)

    def _sync_layouts(self) -> None:
        self.layout_box.blockSignals(True)
        self.layout_box.clear()
        for lid, name in self.controller.layout_choices():
            self.layout_box.addItem(name, lid)
        idx = self.layout_box.findData(self.controller.active_layout_id)
        self.layout_box.setCurrentIndex(max(0, idx))
        self.layout_box.blockSignals(False)

    # -- 渲染 ---------------------------------------------------------------
    def invalidate(self) -> None:
        """页面即将销毁 / 独立窗口关闭：停掉防抖，作废所有在途渲染结果。"""
        self._life.invalidate()
        self._render_timer.stop()
        self._save_timer.stop()
        self.canvas._drag_render_timer.stop()

    def _stale(self, token: int) -> bool:
        return self._life.stale(token) or not is_alive(self)

    def request_render(self, *, full: bool = True, refresh_data: bool = False) -> None:
        token = self._preview_token = self._preview_token + 1
        gen = self._life.token()
        cfg = copy.deepcopy(self.controller.to_config())
        comp = self.controller.snapshot_component_edit()
        app_cfg = copy.deepcopy(self._app_cfg)
        msgs = copy.deepcopy(self._last_msgs)

        def work():
            ctl = studio_editor.EditorController(cfg, app_cfg=app_cfg, last_msgs=msgs)
            ctl.set_data_context(last_msgs=msgs, app_cfg=app_cfg)
            if comp is not None:
                ctl.resume_component_edit(comp)
            res = ctl.render(refresh_data=refresh_data, fast=not full)
            preview = res.get("preview")
            image = pil_to_qimage(preview) if preview is not None else None
            return res, image

        task = Task("studio_render", work)
        task.signals.finished.connect(lambda _t, r: self._on_render(r, token, gen))
        task.signals.failed.connect(lambda _t, e: self._on_render_error(e, token, gen))
        self._ctl.start_task(task)

    def _on_render(self, result, token: int, gen: int) -> None:
        if self._stale(gen) or token != self._preview_token:
            return
        res, image = result
        self.canvas.set_image(image, self.controller.canvas_size)
        self.size_label.setText(f"{res.get('status_text') or '--'}")
        tone = res.get("status_level") or "ok"
        self.size_label.setStyleSheet(
            f"color:{ {'ok': self._theme.color('ok'), 'warn': self._theme.color('warn'), 'error': self._theme.color('err')}.get(tone, self._theme.ink)};")
        if res.get("error"):
            self.status_label.setText(str(res["error"]))
        else:
            self.status_label.setText("")
        self.preview_ready.emit(image, f"{datetime.now().strftime('%H:%M:%S')} 画布工坊 · {res.get('status_text', '')}")

    def _on_render_error(self, err: str, token: int, gen: int) -> None:
        if self._stale(gen) or token != self._preview_token:
            return
        self.status_label.setText(f"渲染失败：{err}")
        self.status_label.setStyleSheet(f"color:{self._theme.color('err')};")

    def request_card_preview(self, card: dict, widget: LibraryCard) -> None:
        cid = card.get("id")
        gen = self._life.token()
        cfg = copy.deepcopy(self.controller.to_config())
        app_cfg = copy.deepcopy(self._app_cfg)
        msgs = copy.deepcopy(self._last_msgs)

        def work():
            try:
                ctl = studio_editor.EditorController(cfg, app_cfg=app_cfg, last_msgs=msgs)
                ctl.set_data_context(last_msgs=msgs, app_cfg=app_cfg)
                img = ctl.card_preview(cid, 1)
            except Exception:
                return None
            return pil_to_qimage(img) if img is not None else None

        task = Task(f"cardpreview:{cid}", work)

        def _done(_t, img):
            if self._stale(gen) or not is_alive(widget):
                return
            try:
                if img is not None and widget.isVisible():
                    widget.set_pixmap(QPixmap.fromImage(img))
            except RuntimeError:
                pass

        task.signals.finished.connect(_done)
        self._ctl.start_task(task)

    def _refresh_data(self) -> None:
        self.controller.set_data_context(last_msgs=self._last_msgs, app_cfg=self._app_cfg)
        self.request_render(full=True, refresh_data=True)

    # -- 编辑 / 通知 ---------------------------------------------------------
    def on_canvas_changed(self, fast: bool) -> None:
        self.layers_panel.refresh()
        self._schedule_save()
        if fast:
            self.request_render(full=False)
        else:
            self._render_refresh = False
            self._render_timer.start()

    def _fire_render_timer(self) -> None:
        refresh = self._render_refresh
        self._render_refresh = False
        self.request_render(full=True, refresh_data=refresh)

    def on_edited(self, eid: str, fast: bool = False) -> None:
        self.canvas.update()
        self.layers_panel.refresh()
        self._schedule_save()
        if fast:
            self.request_render(full=False)
        else:
            self._render_refresh = False
            self._render_timer.start()

    def _schedule_save(self) -> None:
        self._save_timer.start()

    def _emit_config(self) -> None:
        if self.controller.editing_component:
            return
        cfg = self.controller.to_config()
        if cfg != self._last_cfg:
            self._last_cfg = copy.deepcopy(cfg)
            self.config_changed.emit(cfg)

    def _on_selection(self) -> None:
        sel = self.controller.selection
        key = tuple(sel)
        if key == self._last_selection and self._props_ready:
            self.canvas.update()
            return
        self._last_selection = key
        self._props_ready = True
        eid = sel[0] if len(sel) == 1 else None
        self.props_panel.refresh(eid)
        self.layers_panel.refresh()
        self.canvas.update()

    def _focus_props(self) -> None:
        """双击画布 / 选中元素时确保属性面板可见（但不收起图层）。"""
        folded = [p for p in self._dock_folded() if p != "props"]
        self._apply_dock_folded(folded)
        if not self._dock_visible:
            self.set_dock_collapsed(False)

    def _dock_folded(self) -> list[str]:
        return list((self.controller.ui_prefs() or {}).get("dock_folded") or [])

    def _on_dock_fold_click(self, pid: str, on: bool) -> None:
        folded = self._dock_folded()
        if on and pid in folded:
            folded.remove(pid)
        elif not on and pid not in folded:
            folded.append(pid)
        self._apply_dock_folded(folded)

    def toggle_panel(self, pid: str) -> None:
        """单独折叠 / 展开一个停靠面板（写 ui.dock_folded）。"""
        if pid not in ("props", "layers"):
            return
        folded = self._dock_folded()
        if pid in folded:
            folded.remove(pid)
        else:
            folded.append(pid)
        self._apply_dock_folded(folded)

    def _apply_dock_folded(self, folded, *, save: bool = True) -> None:
        """折叠 / 展开图层、属性两块。两块都折叠时只剩两行表头贴顶，右侧栏本身不收起。"""
        folded = [p for p in ("layers", "props") if p in set(folded)]
        for pid, panel in (("layers", self.layers_panel), ("props", self.props_panel)):
            on = pid not in folded
            panel.setVisible(on)
            head = self._dock_heads.get(pid)
            if head is not None:
                head.blockSignals(True)
                head.setChecked(on)
                head.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)  # 与组件库分组表头一致
                head.setToolTip(("折叠" if on else "展开") + head.text())
                head.blockSignals(False)
        if save:
            try:
                self.controller.set_ui_prefs(dock_folded=folded)
            except Exception:  # noqa: BLE001
                pass
            self._schedule_save()

    def _on_dock_rail(self, key: str) -> None:
        """点收起轨上的图标：展开右侧面板并展开对应的那个面板。"""
        if key not in ("layers", "props"):
            return
        folded = [p for p in self._dock_folded() if p != key]
        self._apply_dock_folded(folded)
        self.set_dock_collapsed(False)
        target = self.layers_panel.list if key == "layers" else self.props_panel
        try:
            target.setFocus()
        except Exception:  # noqa: BLE001
            pass

    def _apply_dock_state(self) -> None:
        """按 _dock_visible 套用 SidebarShell 的展开 / 收起（收起固定 44px，展开可拖宽）。"""
        scale = self._theme.scale
        self.dock.set_width(int(self._dock_w))
        self.dock.set_collapsed(not self._dock_visible)
        if self._dock_visible:
            self.dock.setMinimumWidth(int(240 * scale))
            self.dock.setMaximumWidth(int(520 * scale))
        sp = self._dock_split
        di = sp.indexOf(self.dock)
        handle = sp.handle(di) if di > 0 else None
        if handle is not None:
            handle.setEnabled(self._dock_visible)

    def adopt_dock(self, splitter) -> None:
        """把右侧 dock 挪到窗口级分割器 splitter 的最后一格（整窗高度、与左侧栏对齐）。

        dock 的折叠 / 折起 / 记宽逻辑仍由本页负责；调用方负责 dock 的显示 / 隐藏。
        先隐藏再摘出，避免可见控件在重设父控件时闪成独立顶层窗口。
        """
        dock = self.dock
        dock.hide()
        try:
            self._dock_split.splitterMoved.disconnect(self._on_split_moved)
        except (RuntimeError, TypeError):
            pass
        dock.setParent(None)
        splitter.setChildrenCollapsible(False)
        splitter.addWidget(dock)
        self._dock_split = splitter
        di = splitter.indexOf(dock)
        for i in range(splitter.count()):
            splitter.setStretchFactor(i, 1 if i == di - 1 else 0)
        splitter.splitterMoved.connect(self._on_split_moved)
        self._apply_dock_state()
        self._schedule_dock_sizes()

    def schedule_dock_sizes(self) -> None:
        self._schedule_dock_sizes()

    def dock_wanted_width(self) -> int:
        """dock 展开时想要的宽度（供窄窗自动收起估算）。"""
        return int(max(240 * self._theme.scale, min(520 * self._theme.scale, self._dock_w)))

    def set_dock_collapsed(self, collapsed: bool, *, save: bool = True) -> None:
        collapsed = bool(collapsed)
        if collapsed == (not self._dock_visible):
            return
        self._dock_visible = not collapsed
        self._apply_dock_state()
        self._apply_dock_sizes()
        self.dock_collapsed_changed.emit(collapsed, bool(save))
        if save:
            try:
                self.controller.set_ui_prefs(dock_collapsed=collapsed)
            except Exception:  # noqa: BLE001
                pass
            self._schedule_save()

    def toggle_dock(self) -> None:
        self.set_dock_collapsed(self._dock_visible)

    _toggle_dock = toggle_dock

    def _expand_dock(self) -> None:
        self.set_dock_collapsed(False)

    def _apply_dock_sizes(self) -> None:
        self._dock_size_pending = False
        if not is_alive(self) or not is_alive(getattr(self, "dock", None)):
            return
        sp = self._dock_split
        di = sp.indexOf(self.dock)
        if di < 1 or self.dock.isHidden():
            return
        sizes = sp.sizes()
        total = sp.width() - sp.handleWidth() * max(0, sp.count() - 1)
        if total < 320:
            return
        fixed = sum(sizes[:di - 1])           # dock 前面除紧邻的那一格外保持原宽
        if not self._dock_visible:
            target = 44
        else:
            target = max(240 * self._theme.scale, min(520 * self._theme.scale, self._dock_w))
            target = min(target, max(1, total - fixed - 320))
        new = list(sizes)
        new[di] = int(target)
        new[di - 1] = max(1, total - fixed - int(target))
        sp.setSizes(new)

    def _schedule_dock_sizes(self) -> None:
        if self._dock_size_pending:
            return
        self._dock_size_pending = True
        QTimer.singleShot(0, self._apply_dock_sizes)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._schedule_dock_sizes()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        self._schedule_dock_sizes()

    def _on_split_moved(self, _pos: int, _index: int) -> None:
        if not self._dock_visible:
            return
        sizes = self._dock_split.sizes()
        di = self._dock_split.indexOf(self.dock)
        if di < 1 or di >= len(sizes) or sizes[di] <= 0:
            return
        self._dock_w = sizes[di]
        self.dock.remember_width(int(sizes[di]))   # 不能 setFixedWidth：拖一次后就再也拖不动
        try:
            self.controller.set_ui_prefs(right_w=int(sizes[di] / max(1, self._theme.scale)))
        except Exception:  # noqa: BLE001
            pass
        self._schedule_save()

    # -- 组件 ---------------------------------------------------------------
    def on_save_card(self, *_args):
        """把选中的元素存为「我的组件」。"""
        from PySide6.QtWidgets import QInputDialog
        if not self.controller.selection:
            self.set_status("先选中要保存的元素")
            return None
        name, ok = QInputDialog.getText(self, "存为组件", "组件名称：", text="我的组件")
        if not ok or not name.strip():
            return None
        card = self.controller.save_selection_as_card(name.strip())
        if card:
            self.expanded_groups.add("mine")
            self.library.rebuild()
            self._schedule_save()
            self.set_status(f"已存为组件「{name.strip()}」，在组件库的「我的组件」里")
        else:
            self.set_status("保存组件失败")
        return card

    def edit_component(self, card_id: str | None = None) -> None:
        """进入组件编辑模式：编辑库里的卡片，或从空白画布新建一个组件。"""
        if self.controller.editing_component:
            return
        if card_id:
            card = next((c for c in self.controller.library_cards() if c.get("id") == card_id), None)
            if card is None:
                return
            self.controller.begin_component_edit(card_id, w=int(card.get("w", 190) or 190),
                                                  h=int(card.get("h", 90) or 90),
                                                  name=str(card.get("name") or "新组件"))
        else:
            self.controller.begin_component_edit(None, w=190, h=90, name="新组件")
        self._sync_edit_mode()
        self.canvas.set_zoom(0.0)
        self.request_render(full=True)

    def on_new_component(self) -> None:
        self.edit_component(None)

    def on_edit_card(self, card_id: str) -> None:
        self.edit_component(card_id)

    def _commit_component_meta(self) -> None:
        ed = self.controller.editing_component
        if not ed:
            return
        w = int(self.comp_w_spin.value())
        h = int(self.comp_h_spin.value())
        changed = (w, h) != (int(ed.get("w", 0)), int(ed.get("h", 0)))
        if changed and self.controller.set_component_canvas_size(w, h):
            self.request_render(full=True)

    def on_save_component(self) -> None:
        if not self.controller.editing_component:
            return
        self._commit_component_meta()
        name = self.comp_name_edit.text().strip() or "新组件"
        card = self.controller.end_component_edit(True, name=name)
        self._sync_edit_mode()
        self._sync_layouts()
        if card:
            self.expanded_groups.add("mine")
            self.library.rebuild()
            self.set_status(f"已保存组件「{card.get('name', name)}」")
        else:
            self.set_status("保存组件失败")
        self._schedule_save()
        self.request_render(full=True)

    def on_cancel_component(self) -> None:
        if not self.controller.editing_component:
            return
        from PySide6.QtWidgets import QMessageBox
        if self.controller.can_undo() and QMessageBox.question(
                self, "放弃修改", "放弃对这个组件的修改？") != QMessageBox.StandardButton.Yes:
            return
        self.controller.end_component_edit(False)
        self._sync_edit_mode()
        self.set_status("已取消编辑")
        self.request_render(full=True)

    def _sync_edit_mode(self) -> None:
        ed = self.controller.editing_component
        on = bool(ed)
        self.layout_section.setVisible(not on)     # 编辑组件时只留编辑工具和「组件」区
        self.layout_line.setVisible(not on)
        self.component_edit_bar.setVisible(on)
        if on:
            self.comp_name_edit.setText(str(ed.get("name", "")))
            self.comp_w_spin.blockSignals(True)
            self.comp_h_spin.blockSignals(True)
            self.comp_w_spin.setValue(int(ed.get("w", 190)))
            self.comp_h_spin.setValue(int(ed.get("h", 90)))
            self.comp_w_spin.blockSignals(False)
            self.comp_h_spin.blockSignals(False)
        self._apply_push_state()
        self.edit_mode_changed.emit(on)

    def _apply_push_state(self) -> None:
        editing = bool(self.controller.editing_component)
        on = bool(getattr(self, "_push_allowed", True) and not editing)
        self.push_btn.setEnabled(on)

    # -- 工具栏动作 ---------------------------------------------------------
    def _show_more_menu(self) -> None:
        menu = QMenu(self)
        menu.addAction("独立窗口").triggered.connect(self._open_popout)
        try:
            menu.exec(self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height())))
        finally:
            menu.deleteLater()

    def _show_layout_menu(self) -> None:
        menu = QMenu(self)
        for label, fn in (("重命名…", self._rename_layout), ("新建布局…", self._new_layout),
                          ("复制当前布局", self._dup_layout), (None, None), ("删除当前布局…", self._del_layout)):
            if label is None:
                menu.addSeparator()
                continue
            menu.addAction(label).triggered.connect(lambda _c=False, f=fn: f())
        btn = self.layout_menu_btn
        try:
            menu.exec(btn.mapToGlobal(QPoint(0, btn.height())))
        finally:
            menu.deleteLater()

    def _toggle_sample(self, on: bool) -> None:
        try:
            self.controller.set_sample_data(bool(on))
            self.request_render(full=True)
        except Exception:  # noqa: BLE001
            pass

    def _add_element(self, type_: str) -> None:
        """基础元素面板点击：放到画布中间并选中。"""
        try:
            self.controller.add_element(type_)
        except ValueError:
            return
        self._changed_from_action()
        self._focus_props()

    def _explode(self) -> None:
        if self.controller.explode_selected():
            self._changed_from_action()
            self.set_status("已拆成元素，可以逐个修改")

    def _open_popout(self) -> None:
        self.popout_requested.emit()

    def _on_layout(self, _idx: int) -> None:
        lid = self.layout_box.currentData()
        if lid and self.controller.set_active_layout(lid):
            self.canvas.update()
            self._schedule_save()
            self.request_render(full=True)

    def _rename_layout(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        cur = dict(self.controller.layout_choices()).get(self.controller.active_layout_id, "")
        name, ok = QInputDialog.getText(self, "重命名布局", "布局名称：", text=cur)
        if ok and name.strip():
            if self.controller.rename_layout(self.controller.active_layout_id, name.strip()):
                self._sync_layouts()
                self._schedule_save()
                self.set_status(f"布局已重命名为「{name.strip()}」")

    def _on_grid_step(self, _i: int) -> None:
        step = self.grid_box.currentData()
        if step:
            self.controller.set_snap(bool(self.controller.snap_enabled), int(step))

    def _show_align_menu(self) -> None:
        menu = QMenu(self)
        for label, fn in (
                ("左对齐", lambda: self._align("left")), ("水平居中", lambda: self._align("hcenter")),
                ("右对齐", lambda: self._align("right")), ("顶对齐", lambda: self._align("top")),
                ("垂直居中", lambda: self._align("vmiddle")), ("底对齐", lambda: self._align("bottom"))):
            menu.addAction(label).triggered.connect(lambda _c=False, f=fn: f())
        menu.addSeparator()
        menu.addAction("水平等距分布").triggered.connect(lambda: self._distribute("h"))
        menu.addAction("垂直等距分布").triggered.connect(lambda: self._distribute("v"))
        try:
            menu.exec(self.align_btn.mapToGlobal(QPoint(0, self.align_btn.height())))
        finally:
            menu.deleteLater()

    def _align(self, edge: str) -> None:
        if self.controller.align(edge):
            self._changed_from_action()

    def _distribute(self, axis: str) -> None:
        if self.controller.distribute(axis):
            self._changed_from_action()

    def _insert_card(self, card_id: str) -> None:
        if self.controller.insert_card(card_id):
            self._changed_from_action()

    def _new_layout(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        name, ok = QInputDialog.getText(self, "新建布局", "布局名称：")
        if ok and name.strip():
            self.controller.new_layout(name.strip())
            self._sync_layouts()
            self._schedule_save()
            self.request_render(full=True)

    def _dup_layout(self) -> None:
        if self.controller.duplicate_layout(self.controller.active_layout_id):
            self._sync_layouts()
            self._schedule_save()
            self.request_render(full=True)

    def _del_layout(self) -> None:
        from PySide6.QtWidgets import QMessageBox
        if QMessageBox.question(self, "删除布局", "删除当前布局？") == QMessageBox.StandardButton.Yes:
            if self.controller.delete_layout(self.controller.active_layout_id):
                self._sync_layouts()
                self._schedule_save()
                self.request_render(full=True)

    def _undo(self) -> None:
        if self.controller.undo():
            self._changed_from_action()

    def _redo(self) -> None:
        if self.controller.redo():
            self._changed_from_action()

    def _toggle_snap(self) -> None:
        self.controller.set_snap(self.snap_btn.isChecked())

    def _changed_from_action(self) -> None:
        self._sync_layouts()
        self.canvas.update()
        self._last_selection = ()
        self._on_selection()
        self._schedule_save()
        self.request_render(full=True)

    def _on_zoom(self, _i: int) -> None:
        self.canvas.set_zoom(float(self.zoom_box.currentData() or 0))

    def _reorder(self, edge: str) -> None:
        if edge == "front":
            if self.controller.bring_forward():
                self.on_edited("", False)
        else:
            if self.controller.send_backward():
                self.on_edited("", False)

    def _duplicate(self) -> None:
        if self.controller.duplicate_selected():
            self._changed_from_action()

    def _delete(self) -> None:
        if self.controller.delete_selected():
            self._changed_from_action()

    def _show_context(self, pos: QPoint) -> None:
        menu = QMenu(self)
        actions = [
            ("复制", lambda: self.controller.copy_selected()),
            ("粘贴", lambda: self.controller.paste()),
            ("复制一份", lambda: self.controller.duplicate_selected()),
            ("删除", lambda: self.controller.delete_selected()),
            (None, None),
            ("置于顶层", lambda: self.controller.bring_to_front()),
            ("置于底层", lambda: self.controller.send_to_back()),
            ("上移一层", lambda: self.controller.bring_forward()),
            ("下移一层", lambda: self.controller.send_backward()),
            (None, None),
            ("编组", lambda: self.controller.group_selected()),
            ("解组", lambda: self.controller.ungroup_selected()),
            ("退出组编辑", lambda: self.controller.exit_group()),
            (None, None),
            ("左对齐", lambda: self._align("left")),
            ("水平居中", lambda: self._align("hcenter")),
            ("右对齐", lambda: self._align("right")),
            ("顶对齐", lambda: self._align("top")),
            ("垂直居中", lambda: self._align("vmiddle")),
            ("底对齐", lambda: self._align("bottom")),
            ("水平等距分布", lambda: self._distribute("h")),
            ("垂直等距分布", lambda: self._distribute("v")),
            (None, None),
            ("存为组件", self.on_save_card),
            ("全选", lambda: self.controller.select_all()),
        ]
        for label, fn in actions:
            if label is None:
                menu.addSeparator()
                continue
            act = menu.addAction(label)
            act.triggered.connect(lambda _c=False, f=fn: self._context_action(f))
        try:
            menu.exec(pos)
        finally:
            menu.deleteLater()

    def _context_action(self, fn) -> None:
        res = fn()
        if res:
            self._changed_from_action()
        else:
            self.canvas.update()

    def set_push_enabled(self, on: bool) -> None:
        self._push_allowed = bool(on)
        self._apply_push_state()

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def render_for_push(self, refresh: bool, gen: int = 0) -> None:
        if self.controller.editing_component:
            self.set_status("正在编辑组件，先保存或取消")
            self.push_ready.emit({"error": "正在编辑组件，先保存或取消", "_gen": gen}, refresh)
            return
        token = self._push_token = self._push_token + 1
        life_gen = self._life.token()
        cfg = copy.deepcopy(self.controller.to_config())
        app_cfg = copy.deepcopy(self._app_cfg)
        msgs = copy.deepcopy(self._last_msgs)

        def work():
            ctl = studio_editor.EditorController(cfg, app_cfg=app_cfg, last_msgs=msgs)
            ctl.set_data_context(last_msgs=msgs, app_cfg=app_cfg)
            res = dict(ctl.render(refresh_data=True))
            if res.get("fits_32k") and res.get("payload"):
                res["frames"] = todo_page.build_frames(res["payload"], img_id=todo_page.IMG_ID)
            preview = res.get("preview")
            image = pil_to_qimage(preview) if preview is not None else None
            if image is not None:
                res["image"] = image
            return res, image

        task = Task("studio_push", work)
        task.signals.finished.connect(
            lambda _t, r: self._on_push_render(r, token, life_gen, refresh, gen))
        task.signals.failed.connect(
            lambda _t, e: self._on_push_error(e, token, life_gen, refresh, gen))
        self._ctl.start_task(task)

    def _on_push_render(self, result, token: int, life_gen: int, refresh: bool, gen: int) -> None:
        if self._stale(life_gen) or token != self._push_token:
            return
        res, image = result
        if isinstance(res, dict):
            res = dict(res)
            res["_gen"] = gen
        self.canvas.set_image(image, self.controller.canvas_size)
        self.push_ready.emit(res, refresh)

    def _on_push_error(self, err: str, token: int, life_gen: int, refresh: bool, gen: int) -> None:
        if self._stale(life_gen) or token != self._push_token:
            return
        self.set_status(f"画布渲染失败：{err}")
        self.push_ready.emit({"error": f"画布渲染失败：{err}", "_gen": gen}, refresh)


class StudioPopout(QMainWindow):
    """画布工坊独立工作台：左侧组件库 + 画布 / 属性坞，与主窗口配置双向同步。"""

    def __init__(self, theme: Theme, controller, *, studio_cfg: dict | None = None,
                 app_cfg: dict | None = None, last_msgs: dict | None = None, parent=None) -> None:
        super().__init__(parent)
        from PySide6.QtWidgets import QMainWindow, QSplitter
        self.setWindowTitle("墨水屏副屏 · 视觉画布独立工作台")
        self._theme = theme
        self._first_show = True
        self.resize(1420, 840)
        wrap = QWidget(self)
        lay = QHBoxLayout(wrap)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.page = StudioPage(theme, controller, studio_cfg=studio_cfg, app_cfg=app_cfg,
                               last_msgs=last_msgs, parent=wrap)
        split = QSplitter(Qt.Orientation.Horizontal, wrap)
        split.setObjectName("DockSplit")
        split.setChildrenCollapsible(False)
        split.setStyleSheet(DOCK_SPLIT_QSS)
        split.addWidget(self.page.sidebar)
        split.addWidget(self.page)
        self.page.adopt_dock(split)         # [组件库 | 画布 | 图层/属性]，右 dock 整窗高度
        self.page.dock.show()
        split.setSizes([320, 1100 - self.page.dock_wanted_width(), self.page.dock_wanted_width()])
        self.split = split
        lay.addWidget(split)
        self.setCentralWidget(wrap)
        self.page.sidebar.setMinimumWidth(260)
        self.page.more_btn.hide()          # 已经在独立窗口里，不再提供「独立窗口」
        from PySide6.QtGui import QKeySequence, QShortcut
        self._dock_shortcut = QShortcut(QKeySequence("Ctrl+Shift+B"), self, activated=self.page.toggle_dock)

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if self._first_show:
            self._first_show = False
            return
        if not self.page._life.closed:
            self.page.request_render(full=True)

    def closeEvent(self, event) -> None:  # noqa: N802
        page = getattr(self, "page", None)
        if page is not None:
            try:
                page._save_timer.stop()
                page._emit_config()
            finally:
                page.invalidate()
        super().closeEvent(event)
