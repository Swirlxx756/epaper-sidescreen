"""屏幕预览页：设备外框、4:3 预览、推送 / 刷新状态。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

import core.helpers as helpers
import ui_tokens
from .theme import Theme
from .widgets import Badge, ElideLabel, IconButton

BEZEL = ui_tokens.TOKENS["bezel"][0]
PAPER = ui_tokens.TOKENS["paper"][0]
PAPER_TEXT = ui_tokens.TOKENS["paper_text"][0]


class ScreenView(QWidget):
    """深色外框里的 4:3 墨水屏；图按可用空间等比放大，整数倍时保持像素锐利。"""

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._image: QImage | None = None
        self._source: QImage | None = None
        self._pm: QPixmap | None = None
        self._placeholder = "还没有推送过数据"
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_image(self, image: QImage | None) -> None:
        self._source = image
        self._image = image
        self._rescale()
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text or ""
        self._source = None
        self._image = None
        self._pm = None
        self.update()

    def _target(self) -> tuple[int, int]:
        pad = int(round(10 * self._theme.scale))
        return helpers.fit_preview_size(max(100, self.width() - pad * 2),
                                            max(100, self.height() - pad * 2))

    def _rescale(self) -> None:
        img = self._source
        if img is None:
            self._pm = None
            return
        tw, th = self._target()
        if abs(tw - img.width()) < 2 and abs(th - img.height()) < 2:
            pm = QPixmap.fromImage(img)
        else:
            scaled = img.scaled(tw, th, Qt.AspectRatioMode.IgnoreAspectRatio,
                                Qt.TransformationMode.SmoothTransformation)
            pm = QPixmap.fromImage(scaled)
        pm.setDevicePixelRatio(1.0)
        self._pm = pm

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._rescale()
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        tw, th = self._target()
        pad = int(round(10 * self._theme.scale))
        bx, by = (self.width() - tw) / 2 - pad, (self.height() - th) / 2 - pad
        bw, bh = tw + pad * 2, th + pad * 2
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(BEZEL))
        p.drawRect(QRectF(bx, by, bw, bh))
        paper = QRectF(bx + pad, by + pad, tw, th)
        p.setBrush(QColor(PAPER))
        p.drawRect(paper)
        if self._pm is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            p.drawPixmap(QPointF(paper.x(), paper.y()), self._pm)
        elif self._placeholder:
            p.setPen(QColor(PAPER_TEXT))
            f = self._theme.font(self._theme.base_pt + 1)
            p.setFont(f)
            p.drawText(paper.adjusted(20, 20, -20, -20),
                       Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._placeholder)
        p.end()


class PreviewPage(QWidget):
    """屏幕预览 + 底部状态 / 刷新按钮。"""

    refresh_clicked = Signal()

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.view_page = "auto"
        self._rescale_timer = QTimer(self)
        self._rescale_timer.setSingleShot(True)
        self._rescale_timer.setInterval(60)
        self._rescale_timer.timeout.connect(self._apply_resize)
        self._pending_image: QImage | None = None
        self.setObjectName("Page")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(6)
        self.screen = ScreenView(theme, self)
        lay.addWidget(self.screen, 1)

        row = QHBoxLayout()
        row.setContentsMargins(4, 0, 4, 0)
        row.setSpacing(8)
        self.note = ElideLabel("", self)
        self.note.setObjectName("Muted")
        self.note.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row.addWidget(self.note, 1)
        self.badge = Badge("", theme, tone="muted", parent=self)
        self.badge.hide()
        row.addWidget(self.badge)
        self.refresh_btn = IconButton(self, theme, "refresh", self.refresh_clicked.emit,
                                      tooltip="刷新数据 · F5", size=28, icon_size=17)
        row.addWidget(self.refresh_btn)
        lay.addLayout(row)

    # -- 状态 ---------------------------------------------------------------
    def set_page(self, key: str) -> None:
        self.view_page = key

    def set_note(self, text: str) -> None:
        self.note.setText(text or "")
        self.note.setToolTip(text or "")

    def set_badge(self, text: str, tone: str = "muted") -> None:
        if not text:
            self.badge.hide()
            return
        self.badge.setText(text)
        self.badge.set_tone(tone)
        self.badge.show()

    def show_image(self, image: QImage | None, note: str = "") -> None:
        if image is None:
            self._pending_image = None
            self._rescale_timer.stop()
            self.screen.set_placeholder(note or self.screen._placeholder)
            self.set_note("")
            self.set_badge("")
            return
        self._pending_image = image
        self._rescale_timer.start()
        self.set_note(note)

    def _apply_resize(self) -> None:
        if self._pending_image is not None:
            self.screen.set_image(self._pending_image)
            self._pending_image = None

    def set_placeholder(self, text: str, note: str = "") -> None:
        self._pending_image = None
        self._rescale_timer.stop()
        self.screen.set_placeholder(text)
        self.set_note(note)
        self.set_badge("")

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._rescale_timer.start()
        super().resizeEvent(event)
