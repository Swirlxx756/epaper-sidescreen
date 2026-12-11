"""屏幕预览页：细边框、4:3 预览、推送 / 刷新状态。"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

import ui_tokens
from .theme import Theme
from .widgets import Badge, ElideLabel, IconButton

PAPER = ui_tokens.TOKENS["paper"][0]
PAPER_TEXT = ui_tokens.TOKENS["paper_text"][0]


EPD_W, EPD_H = 400, 300


class ScreenView(QWidget):
    """细边框里的 4:3 墨水屏；按物理像素整数倍最近邻放大，保持像素锐利。"""

    FRAME_PAD = 5      # 纸面到外框的留白（逻辑 px）
    FRAME_RADIUS = 6   # 外框圆角（逻辑 px）
    MARGIN = 4         # 外框到控件边缘（逻辑 px）

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self._image: QImage | None = None
        self._source: QImage | None = None
        self._pm: QPixmap | None = None
        self._pm_key: tuple | None = None
        self._placeholder = "还没有推送过数据"
        self.setMinimumSize(320, 240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_image(self, image: QImage | None) -> None:
        self._source = image
        self._image = image
        self._pm_key = None
        self._rescale()
        self.update()

    def set_placeholder(self, text: str) -> None:
        self._placeholder = text or ""
        self._source = None
        self._image = None
        self._pm = None
        self._pm_key = None
        self.update()

    # -- 几何 ---------------------------------------------------------------
    def _dpr(self) -> float:
        try:
            dpr = float(self.devicePixelRatioF())
        except Exception:  # noqa: BLE001
            dpr = 1.0
        return dpr if dpr > 0 else 1.0

    @staticmethod
    def _base_size(img: QImage | None) -> tuple[int, int, int]:
        """返回 (基准宽, 基准高, 源相对基准的整数倍)。源是 400×300 整数倍时按墨水屏原生分辨率处理。"""
        if img is None or img.isNull():
            return EPD_W, EPD_H, 1
        w, h = img.width(), img.height()
        if w % EPD_W == 0 and h % EPD_H == 0 and w // EPD_W == h // EPD_H >= 1:
            return EPD_W, EPD_H, w // EPD_W
        return w, h, 0  # 0 = 非原生倍数，只能平滑缩放

    def _avail_phys(self, dpr: float) -> tuple[int, int]:
        inset = self.MARGIN + self.FRAME_PAD + 1
        aw = int((self.width() - inset * 2) * dpr)
        ah = int((self.height() - inset * 2) * dpr)
        return max(1, aw), max(1, ah)

    def _plan(self) -> tuple[int, int, str, int]:
        """计算纸面物理像素尺寸与缩放方式：(pw, ph, mode, k)。mode ∈ {'int', 'smooth'}。"""
        dpr = self._dpr()
        aw, ah = self._avail_phys(dpr)
        bw, bh, mult = self._base_size(self._source)
        # 可用区域里最大的同比例尺寸
        if aw * bh <= ah * bw:
            fw, fh = aw, max(1, aw * bh // bw)
        else:
            fw, fh = max(1, ah * bw // bh), ah
        if mult >= 1 or self._source is None:
            k = min(aw // bw, ah // bh)
            if k >= 1 and bw * k >= 0.75 * fw:
                return bw * k, bh * k, "int", k
        return fw, fh, "smooth", 0

    def _paper_rect(self) -> QRectF:
        dpr = self._dpr()
        pw, ph, _mode, _k = self._plan()
        # 左上角对齐到物理像素，避免整数倍图再被插值
        x = int((self.width() * dpr - pw) / 2) / dpr
        y = int((self.height() * dpr - ph) / 2) / dpr
        return QRectF(x, y, pw / dpr, ph / dpr)

    def _rescale(self) -> None:
        img = self._source
        if img is None or img.isNull():
            self._pm = None
            self._pm_key = None
            return
        dpr = self._dpr()
        pw, ph, mode, k = self._plan()
        key = (img.cacheKey(), pw, ph, mode, round(dpr, 3))
        if key == self._pm_key and self._pm is not None:
            return
        bw, bh, mult = self._base_size(img)
        src = img
        if mult > 1:  # 预放大过的原生图先还原成 400×300
            src = img.scaled(bw, bh, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.FastTransformation)
        if (src.width(), src.height()) == (pw, ph):
            out = src
        elif mode == "int":
            out = src.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.FastTransformation)
        else:
            if mult >= 1:
                # 先最近邻放大到不小于目标的整数倍，再平滑缩到目标：字形边缘均匀，不扭曲
                up = max(1, -(-pw // bw), -(-ph // bh))
                if up > 1:
                    src = src.scaled(bw * up, bh * up, Qt.AspectRatioMode.IgnoreAspectRatio,
                                     Qt.TransformationMode.FastTransformation)
            out = src.scaled(pw, ph, Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        pm = QPixmap.fromImage(out)
        pm.setDevicePixelRatio(dpr)
        self._pm = pm
        self._pm_key = key

    def resizeEvent(self, event) -> None:  # noqa: N802
        self._rescale()
        super().resizeEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._source is not None and self._pm is not None:
            dpr = self._dpr()
            pw, ph, mode, _k = self._plan()
            if self._pm_key is None or self._pm_key[1:] != (pw, ph, mode, round(dpr, 3)):
                self._rescale()  # DPR 变化（换屏）时兜底
        paper = self._paper_rect()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad = self.FRAME_PAD
        frame = paper.adjusted(-pad - 0.5, -pad - 0.5, pad + 0.5, pad + 0.5)
        pen = QPen(QColor(self._theme.color("line_strong", "#8b8478")))
        pen.setWidthF(1.0)
        pen.setCosmetic(True)
        p.setPen(pen)
        p.setBrush(QColor(self._theme.color("raised", "#ffffff")))
        p.drawRoundedRect(frame, self.FRAME_RADIUS, self.FRAME_RADIUS)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(PAPER))
        p.drawRect(paper)
        if self._pm is not None:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, False)
            p.drawPixmap(paper.topLeft(), self._pm)
        elif self._placeholder:
            p.setPen(QColor(PAPER_TEXT))
            p.setFont(self._theme.font(self._theme.base_pt + 1))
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
