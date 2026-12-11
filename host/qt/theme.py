"""Qt 主题：颜色 token、字体、图标与全局样式表。"""
from __future__ import annotations

import os
import sys
import tempfile
from dataclasses import dataclass, field

from PySide6.QtGui import QColor, QFont, QIcon, QImage, QPixmap
from PySide6.QtWidgets import QApplication

import ui_tokens


def detect_dark() -> bool:
    try:
        from core.helpers import system_dark
        return bool(system_dark())
    except Exception:  # noqa: BLE001
        return False


def mix(a: str, b: str, t: float) -> str:
    from detail_layout import mix as _mix
    return _mix(a, b, t)


def pil_to_qimage(pil) -> QImage:
    """PIL RGBA -> QImage（深拷贝，PIL 图释放后仍有效）。"""
    if pil.mode != "RGBA":
        pil = pil.convert("RGBA")
    data = pil.tobytes("raw", "RGBA")
    img = QImage(data, pil.width, pil.height, pil.width * 4, QImage.Format.Format_RGBA8888)
    return img.copy()


def pil_to_pixmap(pil, dpr: float = 1.0) -> QPixmap:
    pm = QPixmap.fromImage(pil_to_qimage(pil))
    if dpr and dpr != 1.0:
        pm.setDevicePixelRatio(dpr)
    return pm


@dataclass
class Theme:
    dark: bool = False
    accent: str = ""
    scale: float = 1.0
    colors: dict = field(default_factory=dict)
    ui_family: str = "Microsoft YaHei UI"
    mono_family: str = "Cascadia Mono"
    num_family: str = "Bahnschrift"
    base_pt: float = 10.0
    _icon_cache: dict = field(default_factory=dict, repr=False)
    _pixmap_cache: dict = field(default_factory=dict, repr=False)

    # -- 颜色 ---------------------------------------------------------------
    def color(self, key: str, fallback: str = "#000000") -> str:
        return self.colors.get(key) or fallback

    def c(self, key: str) -> QColor:
        return QColor(self.color(key))

    @property
    def bg(self) -> str:
        return self.color("surface")

    @property
    def canvas(self) -> str:
        return self.color("canvas")

    @property
    def card(self) -> str:
        return self.color("raised")

    @property
    def ink(self) -> str:
        return self.color("ink")

    @property
    def ink2(self) -> str:
        return self.color("ink_2")

    @property
    def ink3(self) -> str:
        return self.color("ink_3")

    @property
    def line(self) -> str:
        return self.color("line")

    @property
    def line_strong(self) -> str:
        return self.color("line_strong")

    @property
    def hover(self) -> str:
        return self.color("hover")

    @property
    def select(self) -> str:
        return self.color("select")

    @property
    def accent_color(self) -> str:
        return self.accent or self.ink

    # -- 字体 ---------------------------------------------------------------
    def font(self, pt: float | None = None, bold: bool = False, *, family: str | None = None) -> QFont:
        f = QFont(family or self.ui_family)
        f.setPointSizeF(max(6.0, (pt if pt is not None else self.base_pt)))
        if bold:
            f.setWeight(QFont.Weight.DemiBold)
        f.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
        return f

    def num_font(self, pt: float | None = None, bold: bool = False) -> QFont:
        return self.font(pt, bold, family=self.num_family)

    def mono_font(self, pt: float | None = None) -> QFont:
        return self.font(pt, False, family=self.mono_family)

    # -- 图标 ---------------------------------------------------------------
    def icon(self, name: str, size: int = 20, color: str | None = None) -> QIcon:
        dpr = self.scale if self.scale > 1.2 else 1.0
        key = (name, int(size), color or self.ink, round(dpr, 2))
        hit = self._icon_cache.get(key)
        if hit is not None:
            return hit
        px = max(8, int(round(size * dpr)))
        pil = ui_tokens.line_icon(name, px, color or self.ink)
        if pil is None:
            icon = QIcon()
        else:
            icon = QIcon(pil_to_pixmap(pil, dpr))
        self._icon_cache[key] = icon
        return icon

    def pixmap(self, name: str, size: int = 20, color: str | None = None) -> QPixmap:
        key = (name, int(size), color or self.ink, round(self.scale, 2))
        hit = self._pixmap_cache.get(key)
        if hit is not None:
            return hit
        px = max(8, int(round(size * self.scale)))
        pil = ui_tokens.line_icon(name, px, color or self.ink)
        pix = pil_to_pixmap(pil, self.scale) if pil is not None else QPixmap()
        self._pixmap_cache[key] = pix
        return pix

    def check_mark_path(self) -> str | None:
        """QSS 勾选框的对勾图片（深浅色各自与 on_ink 同色），写到临时目录。"""
        color = self.color("on_ink", "#ffffff")
        path = os.path.join(tempfile.gettempdir(), f"epaper-check-{color.lstrip('#')}.png")
        if not os.path.exists(path):
            pil = ui_tokens.line_icon("check", 40, color)
            if pil is None:
                return None
            try:
                pil.save(path, "PNG")
            except Exception:  # noqa: BLE001
                return None
        return path.replace("\\", "/")

    def clear_caches(self) -> None:
        """关窗回托盘：图标位图下次打开按需重画，不必常驻。"""
        self._icon_cache.clear()
        self._pixmap_cache.clear()

    # -- 全局样式 -----------------------------------------------------------
    def stylesheet(self) -> str:
        c = self.colors
        dark = self.dark
        bg, canvas, card = c.get("surface"), c.get("canvas"), c.get("raised")
        ink, ink2, ink3 = c.get("ink"), c.get("ink_2"), c.get("ink_3")
        line, hover, sel = c.get("line"), c.get("hover"), c.get("select")
        line_strong = c.get("line_strong") or line
        sunken, on_ink = c.get("sunken"), c.get("on_ink")
        moss, ochre, verm = c.get("moss"), c.get("ochre"), c.get("vermilion")
        check = self.check_mark_path()
        check_rule = f'image: url("{check}");' if check else ""
        return f"""
        QWidget {{ color: {ink}; font-size: {self.base_pt:.1f}pt; }}
        QMainWindow, QDialog {{ background: {bg}; }}
        QWidget#Page, QWidget#Surface {{ background: {bg}; }}
        QWidget#CanvasPage {{ background: {canvas}; }}
        QLabel {{ background: transparent; }}
        QLabel#Muted {{ color: {ink2}; }}
        QLabel#Weak {{ color: {ink3}; }}
        QLabel#Err {{ color: {verm}; }}
        QLabel#Warn {{ color: {ochre}; }}
        QLabel#Ok {{ color: {moss}; }}
        QLabel#H1 {{ font-size: {self.base_pt + 4:.1f}pt; font-weight: 600; }}
        QLabel#H2 {{ font-size: {self.base_pt + 1:.1f}pt; font-weight: 600; }}
        QLabel#Num {{ font-family: "{self.num_family}"; }}
        QPushButton {{
            background: {card}; border: 1px solid {line}; border-radius: 4px;
            padding: 5px 12px; color: {ink};
        }}
        QPushButton:hover {{ background: {hover}; }}
        QPushButton:pressed {{ background: {sel}; }}
        QPushButton:focus {{ border-color: {line_strong}; }}
        QPushButton:disabled {{ color: {ink3}; border-color: {line}; background: {sunken}; }}
        QPushButton#Primary {{
            background: {ink}; color: {on_ink}; border: 1px solid {ink}; font-weight: 600;
        }}
        QPushButton#Primary:hover {{ background: {mix(ink, card, 0.14)}; }}
        QPushButton#Primary:disabled {{ background: {ink3}; border-color: {ink3}; color: {bg}; }}
        QPushButton#Ghost {{
            background: transparent; border: none; padding: 4px 8px; color: {ink2};
        }}
        QPushButton#Ghost:hover, QPushButton#Ghost:focus {{ background: {hover}; color: {ink}; }}
        QPushButton#Danger {{ color: {verm}; }}
        QToolButton {{
            background: transparent; border: none; border-radius: 4px; padding: 3px;
        }}
        QToolButton:hover {{ background: {hover}; }}
        QToolButton:pressed {{ background: {sel}; }}
        QToolButton:checked {{ background: {sel}; }}
        QToolButton:focus {{ border: 1px solid {line_strong}; padding: 2px; }}
        
        QToolButton:disabled {{ color: {ink3}; }}
        QLineEdit, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
            background: {card}; border: 1px solid {line}; border-radius: 4px;
            padding: 4px 7px; selection-background-color: {sel}; selection-color: {ink};
        }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
            border-color: {ink3};
        }}
        QLineEdit:disabled, QPlainTextEdit:disabled {{ color: {ink3}; background: {sunken}; }}
        QSpinBox::up-button, QSpinBox::down-button,
        QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
            width: 0; border: none; background: transparent;
        }}
        QComboBox {{
            background: {card}; border: 1px solid {line}; border-radius: 4px;
            padding: 3px 22px 3px 7px; min-height: 20px;
        }}
        QComboBox:hover {{ background: {hover}; }}
        QComboBox:focus {{ border-color: {line_strong}; }}
        QComboBox::drop-down {{ border: none; width: 20px; }}
        QComboBox QAbstractItemView {{
            background: {card}; border: 1px solid {line}; selection-background-color: {sel};
            selection-color: {ink}; outline: 0;
        }}
        QCheckBox, QRadioButton {{ spacing: 6px; background: transparent; }}
        QCheckBox::indicator, QRadioButton::indicator {{ width: 14px; height: 14px; }}
        QCheckBox::indicator {{ border: 1px solid {line_strong}; border-radius: 4px; background: {card}; }}
        QCheckBox::indicator:hover {{ border-color: {ink3}; }}
        QCheckBox::indicator:checked {{
            background: {ink}; border-color: {ink}; {check_rule}
        }}
        QRadioButton::indicator {{ border: 1px solid {line_strong}; border-radius: 8px; background: {card}; }}
        QRadioButton::indicator:hover {{ border-color: {ink3}; }}
        QRadioButton::indicator:checked {{
            border: 1px solid {ink};
            background: qradialgradient(cx:0.5, cy:0.5, radius:0.5, fx:0.5, fy:0.5,
                stop:0 {ink}, stop:0.48 {ink}, stop:0.56 {card}, stop:1 {card});
        }}
        QScrollArea {{ background: transparent; border: none; }}
        QScrollArea > QWidget > QWidget {{ background: transparent; }}
        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
        QScrollBar::handle:vertical {{ background: {mix(card, ink, 0.28)}; border-radius: 3px; min-height: 26px; margin: 2px 3px; }}
        QScrollBar::handle:vertical:hover {{ background: {mix(card, ink, 0.46)}; margin: 2px 2px; }}
        QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
        QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
        QScrollBar::handle:horizontal {{ background: {mix(card, ink, 0.28)}; border-radius: 3px; min-width: 26px; margin: 3px 2px; }}
        QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
        QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
        QTabWidget::pane {{ border: none; background: {bg}; }}
        QTabBar::tab {{
            background: transparent; color: {ink2}; padding: 5px 12px; margin-right: 2px;
            border: 1px solid transparent; border-radius: 4px;
        }}
        QTabBar::tab:hover {{ background: {hover}; }}
        QTabBar::tab:selected {{ background: {card}; color: {ink}; border-color: {line}; }}
        QMenu {{
            background: {card}; border: 1px solid {line}; border-radius: 6px; padding: 5px;
        }}
        QMenu::item {{ padding: 5px 22px 5px 12px; border-radius: 4px; color: {ink}; }}
        QMenu::item:selected {{ background: {sel}; }}
        QMenu::item:disabled {{ color: {ink3}; }}
        QMenu::separator {{ height: 1px; background: {line}; margin: 4px 8px; }}
        QToolTip {{
            background: {ink}; color: {on_ink}; border: none; border-radius: 4px; padding: 4px 7px;
        }}
        QSplitter::handle {{ background: transparent; }}
        QSplitter::handle:horizontal {{ width: 6px; border-left: 1px solid {line}; }}
        QSplitter::handle:horizontal:hover {{ border-left-color: {ink2}; background: {hover}; }}
        QSplitter::handle:vertical {{ height: 6px; border-top: 1px solid {line}; }}
        QSplitter::handle:vertical:hover {{ border-top-color: {ink2}; background: {hover}; }}
        QListWidget, QTreeWidget, QTableWidget {{
            background: {card}; border: 1px solid {line}; border-radius: 4px; outline: 0;
        }}
        QListWidget::item, QTreeWidget::item {{ padding: 4px 6px; border-radius: 4px; }}
        QListWidget#CompactList::item {{ padding: 2px 6px; }}
        QListWidget:focus, QTreeWidget:focus, QTableWidget:focus {{ border-color: {line_strong}; }}
        QListWidget::indicator, QTreeWidget::indicator {{
            width: 14px; height: 14px; border: 1px solid {line_strong}; border-radius: 4px; background: {card};
        }}
        QListWidget::indicator:checked, QTreeWidget::indicator:checked {{
            background: {ink}; border-color: {ink}; {check_rule}
        }}
        QListWidget::item:selected, QTreeWidget::item:selected {{ background: {sel}; color: {ink}; }}
        QListWidget::item:hover, QTreeWidget::item:hover {{ background: {hover}; }}
        QProgressBar {{
            background: {sunken}; border: none; border-radius: 4px; height: 7px; text-align: center;
            color: {ink2}; font-size: {self.base_pt - 1:.1f}pt;
        }}
        QProgressBar::chunk {{ background: {ink}; border-radius: 4px; }}
        QFrame#HairLine {{ background: {line}; border: none; }}
        QFrame#Card {{ background: {card}; border: 1px solid {line}; border-radius: 0; }}
        QFrame#Toolbar {{ background: {bg}; border-bottom: 1px solid {line}; }}
        QFrame#Dock {{ background: {bg}; border-left: 1px solid {line}; }}
        QWidget#Sidebar {{ background: {bg}; }}
        QWidget#Rail {{ background: {sunken}; }}
        QScrollArea#Transparent {{ background: transparent; border: none; }}
        """


def build_theme(dark: bool | None = None, scale: float | None = None) -> Theme:
    dark = detect_dark() if dark is None else bool(dark)
    if scale is None:
        app = QApplication.instance()
        scale = app.devicePixelRatio() if app is not None else 1.0
    tokens = ui_tokens.token_colors(dark)
    colors = {**tokens, "dark": dark,
              "bg": tokens["surface"], "fg": tokens["ink"], "field": tokens["raised"],
              "canvas_bg": tokens["canvas"], "sidebar_bg": tokens["surface"],
              "card_bg": tokens["raised"], "card_border": tokens["line"], "subtle_bg": tokens["sunken"],
              "muted": tokens["ink_2"], "border": tokens["line_strong"], "sel": tokens["select"],
              "accent": tokens["ink"], "accent_fg": tokens["on_ink"], "accent_soft": tokens["select"],
              "ok": tokens["moss"], "warn": tokens["ochre"], "err": tokens["vermilion"]}
    ui_family = "Microsoft YaHei UI"
    mono = "Cascadia Mono"
    num = "Bahnschrift"
    return Theme(dark=dark, scale=float(scale or 1.0), colors=colors, ui_family=ui_family,
                 mono_family=mono, num_family=num)


def apply_window_chrome(widget, dark: bool) -> None:
    """Windows 11 深色标题栏 + 圆角；失败静默。"""
    if sys.platform != "win32":
        return
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is not None and app.platformName().lower() not in ("windows", "windows:darkmode=2"):
            return
        import ctypes
        from ctypes import wintypes
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwm = ctypes.windll.dwmapi
        dwm.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]
        dwm.DwmSetWindowAttribute.restype = ctypes.c_long

        def set_attr(attr: int, value: int) -> None:
            v = ctypes.c_int(value)
            dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), attr, ctypes.byref(v), ctypes.sizeof(v))

        set_attr(20, 1 if dark else 0)
        set_attr(33, 2)
    except Exception:  # noqa: BLE001
        pass
