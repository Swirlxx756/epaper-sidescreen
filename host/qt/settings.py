"""侧栏设置面板：显示设置、额度厂商、天气多城市、待办、通用与日志。"""
from __future__ import annotations

import copy
import logging

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QPushButton, QRadioButton, QSizePolicy, QSpinBox,
    QStyledItemDelegate, QVBoxLayout, QWidget,
)

import dashboard_v2
import tm_source
import todo_page
import weather
from .controller import Task
from .lifecycle import is_alive
from .theme import Theme
from .widgets import ComboBox, HairLine, IconButton, SegmentedTabs, attach_overlay_scroll


class Section(QWidget):
    """带标题的一小节。"""

    def __init__(self, theme: Theme, title: str = "", parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        self.vbox = QVBoxLayout(self)
        self.vbox.setContentsMargins(0, 0, 0, 0)
        self.vbox.setSpacing(6)
        if title:
            lbl = QLabel(title, self)
            lbl.setFont(theme.font(theme.base_pt, True))
            self.vbox.addWidget(lbl)
        self.body = QWidget(self)
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(5)
        self.vbox.addWidget(self.body)

    def add(self, widget) -> None:
        self.body_layout.addWidget(widget)

    def row(self, label: str, widget, *, gap: int = 8) -> QWidget:
        row = QWidget(self.body)
        h = QHBoxLayout(row)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(gap)
        lb = QLabel(label, row)
        lb.setObjectName("Muted")
        h.addWidget(lb)
        if isinstance(widget, QWidget):
            h.addWidget(widget, 1)
        else:
            h.addLayout(widget, 1)
        self.body_layout.addWidget(row)
        return row


def _hint(theme: Theme, text: str = "") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("Muted")
    lbl.setWordWrap(True)
    lbl.setFont(theme.font(theme.base_pt - 1))
    return lbl


class StudioSettings(Section):
    """侧栏「画布」页：选「推送的画布」（决定屏幕上显示哪个布局，与画布工坊里正在编辑哪个无关）。
    push_box 下面是 data_body：按所选画布的组件显示数据设置（DashSettings 放这里），没有内容时整块隐藏。"""

    push_layout_changed = Signal(str)       # 用户在下拉框里选了另一个画布（布局 id）

    def __init__(self, theme: Theme, open_studio, parent=None) -> None:
        super().__init__(theme, "", parent)
        self.push_box = ComboBox(self.body)
        self.push_box.setToolTip("屏幕上推送的画布；在画布工坊里改别的画布不会影响它")
        self.push_box.currentIndexChanged.connect(self._on_push_changed)
        self.row("推送的画布", self.push_box)
        self.push_hint = _hint(theme, "画布工坊只负责设计，这里选中的画布才会推送到屏幕。")
        self.add(self.push_hint)
        self.data_body = QWidget(self.body)           # 步骤 3：所选画布的数据设置放这里
        self.data_layout = QVBoxLayout(self.data_body)
        self.data_layout.setContentsMargins(0, 0, 0, 0)
        self.data_layout.setSpacing(5)
        self.data_body.hide()
        self.add(self.data_body)
        self.open_btn = QPushButton("打开画布工坊", self.body)
        self.open_btn.clicked.connect(open_studio)
        self.add(self.open_btn)

    def set_data_widget(self, widget: QWidget) -> None:
        """放进 data_body 的数据设置控件（DashSettings）。"""
        self.data_layout.addWidget(widget)

    def set_data_visible(self, show: bool) -> None:
        """没有要显示的数据设置时整块隐藏。"""
        self.data_body.setVisible(bool(show))

    def set_layouts(self, choices: list[tuple[str, str]], current: str | None) -> None:
        """刷新下拉框（不触发 push_layout_changed）。choices = [(布局 id, 名字)]。"""
        self.push_box.blockSignals(True)
        self.push_box.clear()
        for lid, name in choices:
            self.push_box.addItem(name, lid)
        self.push_box.setCurrentIndex(max(0, self.push_box.findData(current)))
        self.push_box.blockSignals(False)

    def current_layout(self) -> str | None:
        data = self.push_box.currentData()
        return data if isinstance(data, str) else None

    def _on_push_changed(self, _i: int) -> None:
        lid = self.current_layout()
        if lid:
            self.push_layout_changed.emit(lid)


class DashSettings(Section):
    """数据显示设置（v2.*）。title 为空时不画标题（嵌在侧栏「画布」页里用）；
    set_visible_keys 按设置键（primary / calendar / models_view / speed_window / quota_providers）显示或隐藏行。"""

    def __init__(self, theme: Theme, controller, apply_option, parent=None, title: str = "显示") -> None:
        super().__init__(theme, title, parent)
        self._theme = theme
        self._ctl = controller
        self._apply = apply_option
        self._rows: dict[str, list[QWidget]] = {}
        self._quota_sig: tuple = ()
        self.primary_group = QWidget(self.body)
        pr = QHBoxLayout(self.primary_group)
        pr.setContentsMargins(0, 0, 0, 0)
        pr.setSpacing(12)
        self._primary_buttons: dict[str, QRadioButton] = {}
        for key, label in (("today", "今日"), ("total", "累计")):
            rb = QRadioButton(label, self.primary_group)
            rb.toggled.connect(lambda on, k=key: self._on_primary(k) if on else None)
            pr.addWidget(rb)
            self._primary_buttons[key] = rb
        self._rows["primary"] = [self.row("主显示", self.primary_group)]
        self.calendar = QCheckBox("活动显示为日历", self.body)
        self.calendar.toggled.connect(self._on_calendar)
        self.add(self.calendar)
        self._rows["calendar"] = [self.calendar]
        self.models_view = ComboBox(self.body)
        self.models_view.addItem("占比", "share")
        self.models_view.addItem("生成速率", "speed")
        self.models_view.currentIndexChanged.connect(self._on_models)
        self._rows["models_view"] = [self.row("模型面板", self.models_view)]
        self.speed_window = ComboBox(self.body)
        for key, label in (("today", "今日"), ("week", "近 7 天"), ("month", "本月"), ("all", "全部")):
            self.speed_window.addItem(label, key)
        self.speed_window.currentIndexChanged.connect(self._on_models)
        self._rows["speed_window"] = [self.row("速率窗口", self.speed_window)]
        self._quota_rule = HairLine(theme)
        self.add(self._quota_rule)
        self.quota_title = QLabel("额度厂商", self.body)
        self.quota_title.setFont(theme.font(theme.base_pt - 0.5, True))
        self.add(self.quota_title)
        self.quota_list = QListWidget(self.body)
        self.quota_list.setObjectName("CompactList")
        self.quota_list.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.quota_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.quota_list.setMaximumHeight(320)
        self.quota_list.setFont(theme.font(theme.base_pt - 0.5))
        self.quota_list.itemChanged.connect(self._commit_quota)
        attach_overlay_scroll(self.quota_list, theme)
        self.add(self.quota_list)
        bar = QWidget(self.body)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        self.scan_btn = QPushButton("扫描厂商", bar)
        self.scan_btn.setObjectName("Ghost")
        self.scan_btn.setIcon(theme.icon("search", 14, theme.ink2))
        self.scan_btn.clicked.connect(self.refresh_catalog)
        self.reset_btn = QPushButton("恢复默认", bar)
        self.reset_btn.setObjectName("Ghost")
        self.reset_btn.setIcon(theme.icon("reset", 14, theme.ink2))
        self.reset_btn.clicked.connect(self.reset_quota)
        bl.addWidget(self.scan_btn)
        bl.addWidget(self.reset_btn)
        bl.addStretch(1)
        self.add(bar)
        self.quota_status = _hint(theme)
        self.add(self.quota_status)
        self._rows["quota_providers"] = [self._quota_rule, self.quota_title, self.quota_list, bar, self.quota_status]
        self.quota_list.model().rowsMoved.connect(lambda *_a: self._commit_quota())
        self.refresh(initial=True)

    def refresh(self, initial: bool = False) -> None:
        opts = self._ctl.opts
        for key, rb in self._primary_buttons.items():
            rb.blockSignals(True)
            rb.setChecked(opts.get("primary", "today") == key)
            rb.blockSignals(False)
        self.calendar.blockSignals(True)
        self.calendar.setChecked(bool(opts.get("calendar")))
        self.calendar.blockSignals(False)
        self.models_view.blockSignals(True)
        idx = self.models_view.findData(opts.get("models_view", "share"))
        self.models_view.setCurrentIndex(max(0, idx))
        self.models_view.blockSignals(False)
        self.speed_window.blockSignals(True)
        idx = self.speed_window.findData(opts.get("speed_window", "today"))
        self.speed_window.setCurrentIndex(max(0, idx))
        self.speed_window.blockSignals(False)
        self.speed_window.setEnabled(opts.get("models_view") == "speed")
        sig = tuple(opts.get("quota_providers") or ())
        if initial or sig != self._quota_sig:      # 另一处（仪表页 / 侧栏画布页）改了额度厂商：这里跟着重建
            self._rebuild_quota()

    def set_visible_keys(self, keys) -> None:
        """只显示 keys 里的设置行（None = 全部）；其余隐藏。"""
        for key, widgets in self._rows.items():
            show = keys is None or key in keys
            for w in widgets:
                w.setVisible(show)

    def _rebuild_quota(self) -> None:
        enabled = set(self._ctl.opts.get("quota_providers") or [])
        order = list(self._ctl.opts.get("quota_providers") or [])
        all_keys = list(dict.fromkeys([*order, *tm_source.PROVIDERS.keys(),
                                       *(self._ctl.session.cfg.get("_quota_known") or [])]))
        self._quota_sig = tuple(order)
        self.quota_list.blockSignals(True)
        self.quota_list.clear()
        for key in all_keys:
            item = QListWidgetItem(tm_source.provider_display_name(key), self.quota_list)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsDragEnabled)
            item.setCheckState(Qt.CheckState.Checked if (not enabled or key in enabled)
                               else Qt.CheckState.Unchecked)
        self.quota_list.blockSignals(False)
        row_h = self.quota_list.sizeHintForRow(0) if self.quota_list.count() else 30
        self.quota_list.setFixedHeight(min(400, max(44, int(row_h or 30) * self.quota_list.count() + 6)))

    def _commit_quota(self) -> None:
        keys = []
        for i in range(self.quota_list.count()):
            item = self.quota_list.item(i)
            if item.checkState() == Qt.CheckState.Checked:
                keys.append(item.data(Qt.ItemDataRole.UserRole))
        self._quota_sig = tuple(keys)               # 先记下，免得 _apply 里刷新时把正在操作的列表重建掉
        self._apply(quota_providers=keys or None)

    def _on_primary(self, key: str) -> None:
        self._apply(primary=key)

    def _on_calendar(self, on: bool) -> None:
        self._apply(calendar=bool(on))

    def _on_models(self, *_args) -> None:
        view = self.models_view.currentData() or "share"
        window = self.speed_window.currentData() or "today"
        self.speed_window.setEnabled(view == "speed")
        self._apply(models_view=view, speed_window=window)

    def reset_quota(self) -> None:
        self._apply(quota_providers=None)
        self._rebuild_quota()

    def refresh_catalog(self) -> None:
        self.quota_status.setText("扫描中…")
        ctl = self._ctl
        tm_file = ctl.opts.get("tm_file")

        def work():
            snap = tm_source.TmSource(tm_file, keep_last=True).snapshot()
            keys = [p.key for p in (snap.all_quota if snap else ())]
            return keys

        task = Task("quota_catalog", work)
        task.signals.finished.connect(self._on_catalog)
        task.signals.failed.connect(self._on_catalog_failed)
        ctl.start_task(task)

    def _on_catalog(self, _token: str, keys) -> None:
        if not is_alive(self):
            return
        self.quota_status.setText(f"找到 {len(keys)} 家厂商" if keys else "没有读到厂商")
        cfg = self._ctl.session.cfg
        cfg["_quota_known"] = list(dict.fromkeys([*keys, *tm_source.PROVIDERS.keys()]))
        self._rebuild_quota()

    def _on_catalog_failed(self, _token: str, err: str) -> None:
        if not is_alive(self):
            return
        self.quota_status.setText(f"扫描失败：{err}")


class _CityDelegate(QStyledItemDelegate):
    """城市行右侧画一个 × 删除按钮（点整行仍是选中 / 设为当前）。"""

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme

    def paint(self, painter, option, index) -> None:  # noqa: N802
        super().paint(painter, option, index)
        r = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(self._theme.ink3), 1.4))
        cx, cy = r.right() - 14, r.center().y()
        painter.drawLine(QPointF(cx - 4, cy - 4), QPointF(cx + 4, cy + 4))
        painter.drawLine(QPointF(cx - 4, cy + 4), QPointF(cx + 4, cy - 4))
        painter.restore()


class WeatherSettings(Section):
    """天气源 + 城市列表 + 搜索候选浮层。"""

    state_changed = Signal(object)

    def __init__(self, theme: Theme, controller, parent=None) -> None:
        super().__init__(theme, "天气", parent)
        self._theme = theme
        self._ctl = controller
        self.state = weather.load_weather(controller.session.cfg)
        self._search = weather.CitySearch()
        self._bridge = _SearchBridge(self)
        self._bridge.results.connect(self._on_results)
        self._popup: CityPopup | None = None
        self._results: list[dict] = []
        self._seq = 0
        self._status = ""
        self._loading = False

        self.source_seg = SegmentedTabs(theme, [(s["id"], s["name"]) for s in weather.WEATHER_SOURCES],
                                        self.body, on_select=self._on_source, font=theme.font(theme.base_pt - 0.5))
        self.source_seg.set_active(self.state.get("source", "board"))
        src_row = QWidget(self.body)
        src_l = QHBoxLayout(src_row)
        src_l.setContentsMargins(0, 0, 0, 0)
        src_l.setSpacing(8)
        src_label = QLabel("天气源", src_row)
        src_label.setObjectName("Muted")
        src_l.addWidget(src_label)
        src_l.addWidget(self.source_seg)
        src_l.addStretch(1)
        self.add(src_row)
        # 板子联网取才有的字段
        self.board_fields = QWidget(self.body)
        bf = QVBoxLayout(self.board_fields)
        bf.setContentsMargins(0, 0, 0, 0)
        bf.setSpacing(5)
        self.on_check = QCheckBox("离线后切到天气页", self.board_fields)
        self.on_check.toggled.connect(self._on_toggle)
        bf.addWidget(self.on_check)
        line = QWidget(self.board_fields)
        ll = QHBoxLayout(line)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(5)
        ll.addWidget(QLabel("等待", line))
        self.after_spin = QSpinBox(line)
        self.after_spin.setRange(*weather.AFTER_MIN_RANGE)
        self.after_spin.setSuffix(" 分钟")
        self.after_spin.setToolTip("离线多少分钟后切到天气页")
        self.after_spin.valueChanged.connect(self._on_after)
        ll.addWidget(self.after_spin)
        ll.addStretch(1)
        bf.addWidget(line)
        self.add(self.board_fields)
        self.wx_status = _hint(theme)
        self.add(self.wx_status)

        self.city_entry = QLineEdit(self.body)
        self.city_entry.setPlaceholderText("搜索城市")
        self.city_entry.textEdited.connect(self._on_type)
        self.city_entry.returnPressed.connect(self._pick_current)
        self.city_entry.installEventFilter(self)
        self.add(self.city_entry)
        self.city_list = QListWidget(self.body)
        self.city_list.setFont(theme.font(theme.base_pt - 0.5))
        self.city_list.setMaximumHeight(150)
        self.city_list.setMouseTracking(True)
        self.city_list.setItemDelegate(_CityDelegate(theme, self.city_list))
        self.city_list.installEventFilter(self)
        self.city_list.viewport().installEventFilter(self)
        self.city_list.itemClicked.connect(self._on_city_click)
        attach_overlay_scroll(self.city_list, theme)
        self.add(self.city_list)
        bar = QWidget(self.body)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        self.remove_btn = IconButton(bar, theme, "clear", self.remove_current, size=27, icon_size=15,
                                    tooltip="删除当前城市")
        self.select_btn = IconButton(bar, theme, "check", self.select_current, size=27, icon_size=15,
                                     tooltip="设为当前城市")
        bl.addWidget(self.select_btn)
        bl.addWidget(self.remove_btn)
        bl.addStretch(1)
        self.add(bar)
        self._sync()

    def _emit(self) -> None:
        self.state = weather.normalize_weather(self.state)
        self.state_changed.emit(copy.deepcopy(self.state))
        self._sync()

    def _sync(self) -> None:
        self.source_seg.set_active(self.state.get("source", "board"))
        source = self.state.get("source", "board")
        src = next((s for s in weather.WEATHER_SOURCES if s["id"] == source), weather.WEATHER_SOURCES[0])
        self.source_seg.setToolTip(str(src.get("note") or ""))
        self.board_fields.setVisible(source == "board")
        self.wx_status.setVisible(source == "board")
        self.on_check.blockSignals(True)
        self.on_check.setChecked(bool(self.state.get("on")))
        self.on_check.blockSignals(False)
        self.after_spin.blockSignals(True)
        self.after_spin.setValue(int(self.state.get("after_min", weather.AFTER_MIN_DEFAULT)))
        self.after_spin.blockSignals(False)
        current = self.state.get("current", -1)
        self.city_list.blockSignals(True)
        self.city_list.clear()
        for i, city in enumerate(self.state.get("cities") or []):
            text = ("● " if i == current else "○ ") + weather.format_city_line(city)
            item = QListWidgetItem(text, self.city_list)
            item.setData(Qt.ItemDataRole.UserRole, i)
            if i == current:
                f = item.font()
                f.setBold(True)
                item.setFont(f)
        self.city_list.blockSignals(False)
        self.city_list.setCurrentRow(current if 0 <= current < self.city_list.count() else -1)
        row_h = self.city_list.sizeHintForRow(0) if self.city_list.count() else 30
        self.city_list.setFixedHeight(max(46, min(200, int(row_h or 30) * self.city_list.count() + 6)))
        self.remove_btn.setEnabled(bool(self.state.get("cities")))
        self.select_btn.setEnabled(bool(self.state.get("cities")))

    def set_board_status(self, text: str) -> None:
        self.wx_status.setText(text)

    def _on_source(self, key: str) -> None:
        self.state = weather.update_settings(self.state, source=key)
        self._emit()

    def _on_toggle(self, on: bool) -> None:
        self.state = weather.update_settings(self.state, on=bool(on))
        self._emit()

    def _on_after(self, value: int) -> None:
        self.state = weather.update_settings(self.state, after_min=int(value))
        self._emit()

    def _on_city_click(self, item: QListWidgetItem) -> None:
        index = item.data(Qt.ItemDataRole.UserRole)
        self.state = weather.select_city(self.state, index)
        self._emit()

    def select_current(self) -> None:
        row = self.city_list.currentRow()
        if row >= 0:
            self.state = weather.select_city(self.state, row)
            self._emit()

    def remove_current(self) -> None:
        row = self.city_list.currentRow()
        if row < 0:
            return
        self.state = weather.remove_city(self.state, row)
        self._emit()

    # -- 搜索 ---------------------------------------------------------------
    def _on_type(self, text: str) -> None:
        text = text.strip()
        if not text:
            self._close_popup()
            return
        self._seq += 1
        seq = self._seq
        self._search.request(text, lambda q, r, e, s=seq: self._bridge.results.emit(q, (r, e), str(s)))

    def _on_results(self, _query: str, payload, seq: str) -> None:
        if int(seq) != self._seq:
            return
        self._results = payload[0] or []
        err = payload[1]
        if err:
            self._show_popup([], f"搜索失败：{err}")
        elif not self._results:
            self._show_popup([], "没有找到这个城市")
        else:
            self._show_popup(self._results, "")

    def _show_popup(self, results: list[dict], message: str) -> None:
        if self._popup is None:
            self._popup = CityPopup(self._theme, self)
            self._popup.picked.connect(self._pick_city)
        self._popup.set_results(results, message)
        pos = self.city_entry.mapToGlobal(QPoint(0, self.city_entry.height() + 2))
        self._popup.move(pos)
        self._popup.setFixedWidth(max(260, self.city_entry.width()))
        self._popup.show()

    def _close_popup(self) -> None:
        if self._popup is not None:
            self._popup.hide()

    def _pick_current(self) -> None:
        if self._popup is not None and self._popup.isVisible():
            self._popup.pick_current()

    def _pick_city(self, city: dict) -> None:
        self.state = weather.add_city(self.state, city, select=True)
        self.city_entry.clear()
        self._close_popup()
        self._emit()

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj is self.city_list.viewport() and event.type() == QEvent.Type.MouseButtonRelease:
            pos = event.position().toPoint()
            if pos.x() >= self.city_list.viewport().width() - 26:
                index = self.city_list.indexAt(pos)
                if index.isValid():
                    self.state = weather.remove_city(self.state, index.row())
                    self._emit()
                    return True
        if obj is self.city_entry and event.type() == QEvent.Type.KeyPress:
            if self._popup is not None and self._popup.isVisible():
                if event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                    self._popup.move_selection(1 if event.key() == Qt.Key.Key_Down else -1)
                    return True
                if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    self._popup.pick_current()
                    return True
                if event.key() == Qt.Key.Key_Escape:
                    self._close_popup()
                    return True
        return super().eventFilter(obj, event)

    def shutdown(self) -> None:
        self._search.close()
        self._close_popup()


class _SearchBridge(QObject):
    results = Signal(str, object, str)


class CityPopup(QFrame):
    picked = Signal(dict)

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self._theme = theme
        self._results: list[dict] = []
        self.setStyleSheet(f"QFrame{{background:{theme.card};border:1px solid {theme.line};border-radius:6px;}}")
        try:
            from PySide6.QtWidgets import QGraphicsDropShadowEffect
            from PySide6.QtGui import QColor as _QC
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(18)
            shadow.setOffset(0, 4)
            shadow.setColor(_QC(0, 0, 0, 70))
            self.setGraphicsEffect(shadow)
        except Exception:  # noqa: BLE001
            pass
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self.list = QListWidget(self)
        self.list.setFrameShape(QFrame.Shape.NoFrame)
        self.list.setStyleSheet(
            f"QListWidget{{background:transparent;border:none;}}"
            f"QListWidget::item{{padding:5px 7px;border-radius:5px;}}"
            f"QListWidget::item:selected{{background:{theme.select};color:{theme.ink};}}")
        self.list.itemClicked.connect(self._on_click)
        lay.addWidget(self.list)
        self.msg = QLabel("", self)
        self.msg.setObjectName("Muted")
        self.msg.setFont(theme.font(theme.base_pt - 1))
        self.msg.setMargin(7)
        lay.addWidget(self.msg)

    def set_results(self, results: list[dict], message: str) -> None:
        self._results = results
        self.list.clear()
        for r in results:
            QListWidgetItem(weather.format_city_line(r), self.list)
        self.list.setVisible(bool(results))
        self.msg.setText(message)
        self.msg.setVisible(bool(message))
        h = 34 * max(1, min(7, len(results))) + (28 if message else 8)
        self.setFixedHeight(min(270, max(38, h)))

    def move_selection(self, delta: int) -> None:
        if self.list.count() == 0:
            return
        row = max(0, min(self.list.count() - 1, self.list.currentRow() + delta))
        self.list.setCurrentRow(row)

    def pick_current(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self._results):
            self.picked.emit(dict(self._results[row]))
            self.hide()

    def _on_click(self, item: QListWidgetItem) -> None:
        row = self.list.row(item)
        if 0 <= row < len(self._results):
            self.picked.emit(dict(self._results[row]))
            self.hide()


class _TodoDelegate(QStyledItemDelegate):
    """待办行右侧画一个 × 删除。"""

    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme

    def paint(self, painter, option, index) -> None:  # noqa: N802
        super().paint(painter, option, index)
        r = option.rect
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QPen(QColor(self._theme.ink3), 1.2))
        cx, cy = r.right() - 14, r.center().y()
        painter.drawLine(QPointF(cx - 4, cy - 4), QPointF(cx + 4, cy + 4))
        painter.drawLine(QPointF(cx - 4, cy + 4), QPointF(cx + 4, cy - 4))
        painter.restore()


class TodoPanel(Section):
    """待办编辑：几行就几行高，支持完成 / 重要 / 上下移动 / 编辑。"""

    changed = Signal(list)

    def __init__(self, theme: Theme, items: list[dict], parent=None) -> None:
        super().__init__(theme, "", parent)
        self._theme = theme
        self.items = copy.deepcopy(items)
        self.list = QListWidget(self.body)
        self.list.setFont(theme.font(theme.base_pt))
        self.list.setWordWrap(True)
        self.list.setMinimumHeight(50)
        self.list.setMinimumWidth(0)
        self.list.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setItemDelegate(_TodoDelegate(theme, self.list))
        self.list.installEventFilter(self)
        self.list.viewport().installEventFilter(self)
        self.list.itemClicked.connect(self._on_click)
        self.list.itemDoubleClicked.connect(lambda item: self._edit_row(self.list.row(item)))
        self.add(self.list)
        bar = QWidget(self.body)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)
        self.add_btn = IconButton(bar, theme, "plus", self.add_item, text="添加", size=26, icon_size=15)
        self.edit_btn = IconButton(bar, theme, "pencil", self._edit_current, size=26, icon_size=15, tooltip="编辑")
        self.done_btn = IconButton(bar, theme, "check", self.toggle_done, size=26, icon_size=15, tooltip="完成 / 未完成")
        self.imp_btn = IconButton(bar, theme, "star", self.toggle_important, size=26, icon_size=15, tooltip="重要")
        self.del_btn = IconButton(bar, theme, "clear", self.delete_current, size=26, icon_size=15, tooltip="删除")
        self.up_btn = IconButton(bar, theme, "up", lambda: self.move(-1), size=26, icon_size=15, tooltip="上移")
        self.down_btn = IconButton(bar, theme, "down", lambda: self.move(1), size=26, icon_size=15, tooltip="下移")
        for b in (self.add_btn, self.edit_btn, self.done_btn, self.imp_btn, self.del_btn, self.up_btn, self.down_btn):
            bl.addWidget(b)
        bl.addStretch(1)
        self.add(bar)
        self.limit_hint = _hint(theme)
        self.limit_hint.setObjectName("Warn")
        self.limit_hint.hide()
        self.add(self.limit_hint)
        self._editor: QLineEdit | None = None
        self._edit_row_idx: int | None = None
        self.refresh()

    def refresh(self, select: int | None = None) -> None:
        row = select if select is not None else self.list.currentRow()
        self.list.blockSignals(True)
        self.list.clear()
        for i, it in enumerate(self.items):
            mark = "☑" if it.get("done") else "☐"
            star = " ★" if it.get("important") else ""
            item = QListWidgetItem(f"{mark}  {it.get('text', '')}{star}", self.list)
            item.setData(Qt.ItemDataRole.UserRole, i)
            if it.get("important"):
                f = item.font()
                f.setBold(True)
                item.setFont(f)
            if it.get("done"):
                f = item.font()
                f.setStrikeOut(True)
                item.setFont(f)
                item.setForeground(QColor(self._theme.ink3))
        self.list.blockSignals(False)
        if 0 <= row < len(self.items):
            self.list.setCurrentRow(row)
        rows_h = sum(max(26, self.list.sizeHintForRow(i)) for i in range(self.list.count()))
        self.list.setFixedHeight(max(50, rows_h + 4))
        has_items = bool(self.items)
        self.list.setVisible(has_items)
        for b in (self.edit_btn, self.done_btn, self.imp_btn, self.del_btn, self.up_btn, self.down_btn):
            b.setVisible(has_items)

    def _current(self) -> int | None:
        row = self.list.currentRow()
        return row if 0 <= row < len(self.items) else None

    def _commit(self, select: int | None = None) -> None:
        self.changed.emit(copy.deepcopy(self.items))
        self.refresh(select)

    def _on_click(self, item: QListWidgetItem) -> None:
        # 点最左边的方框 / 勾 = 切换完成；点文字只是选中
        from PySide6.QtGui import QCursor
        x = self.list.viewport().mapFromGlobal(QCursor.pos()).x()
        if x <= 30:
            idx = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(idx, int) and 0 <= idx < len(self.items):
                self.items[idx]["done"] = not self.items[idx].get("done")
                self._commit(idx)

    def add_item(self) -> None:
        if len(self.items) >= todo_page.ITEMS_MAX:
            self.limit_hint.setText(f"最多 {todo_page.ITEMS_MAX} 条，先删掉一些")
            self.limit_hint.show()
            return
        self.limit_hint.hide()
        self.items.append({"text": "新待办", "done": False, "important": False})
        self._commit(len(self.items) - 1)
        self._start_edit(len(self.items) - 1)

    def _edit_current(self) -> None:
        idx = self._current()
        if idx is not None:
            self._start_edit(idx)

    def _edit_row(self, idx: int) -> None:
        self._start_edit(idx)

    def _start_edit(self, idx: int) -> None:
        self._cancel_edit()
        rect = self.list.visualItemRect(self.list.item(idx))
        self._editor = QLineEdit(self.list.viewport())
        self._editor.setText(self.items[idx].get("text", ""))
        self._editor.setGeometry(rect.adjusted(28, 1, -4, -1))
        self._editor.show()
        self._editor.setFocus()
        self._editor.selectAll()
        self._editor.returnPressed.connect(self._finish_edit)
        self._editor.editingFinished.connect(self._finish_edit)
        self._editor.installEventFilter(self)
        self._edit_row_idx = idx

    def _finish_edit(self) -> None:
        if self._editor is None or self._edit_row_idx is None:
            return
        text = todo_page.clean_text(self._editor.text())
        idx = self._edit_row_idx
        self._cancel_edit()
        if text:
            self.items[idx]["text"] = text
            self._commit(idx)
        else:
            self.refresh()

    def _cancel_edit(self) -> None:
        if self._editor is not None:
            self._editor.deleteLater()
            self._editor = None
        self._edit_row_idx = None

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        from PySide6.QtCore import QEvent
        if obj is self.list.viewport() and event.type() == QEvent.Type.MouseButtonRelease:
            pos = event.position().toPoint()
            if pos.x() >= self.list.viewport().width() - 26:
                index = self.list.indexAt(pos)
                if index.isValid():
                    self.list.setCurrentRow(index.row())
                    self.delete_current()
                    return True
        if event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if obj is self.list and key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
                self.delete_current()
                return True
            if obj is self._editor and key == Qt.Key.Key_Escape:
                self._cancel_edit()
                self.refresh()
                return True
        return super().eventFilter(obj, event)

    def delete_current(self) -> None:
        idx = self._current()
        if idx is None:
            return
        del self.items[idx]
        self._commit(min(idx, len(self.items) - 1))

    def move(self, delta: int) -> None:
        idx = self._current()
        if idx is None:
            return
        j = idx + delta
        if 0 <= j < len(self.items):
            self.items[idx], self.items[j] = self.items[j], self.items[idx]
            self._commit(j)

    def toggle_done(self) -> None:
        idx = self._current()
        if idx is not None:
            self.items[idx]["done"] = not self.items[idx].get("done")
            self._commit(idx)

    def toggle_important(self) -> None:
        idx = self._current()
        if idx is not None:
            self.items[idx]["important"] = not self.items[idx].get("important")
            self._commit(idx)

    def set_items(self, items: list[dict]) -> None:
        self.items = copy.deepcopy(items)
        self.refresh()


class GeneralSettings(Section):
    def __init__(self, theme: Theme, controller, *, autostart, open_wifi, save_top, parent=None) -> None:
        super().__init__(theme, "通用", parent)
        self._theme = theme
        self._ctl = controller
        self._autostart = autostart
        self._open_wifi = open_wifi
        self._save_top = save_top
        self.refresh = ComboBox(self.body)
        for m in dashboard_v2.REFRESH_MINUTES:
            from core.helpers import refresh_label
            self.refresh.addItem(refresh_label(m), m)
        idx = self.refresh.findData(controller.opts.get("refresh_min", 3))
        self.refresh.setCurrentIndex(max(0, idx))
        self.refresh.currentIndexChanged.connect(self._on_refresh)
        self.row("屏幕刷新", self.refresh)
        self.mouse = QCheckBox("读取鼠标电量", self.body)
        self.mouse.setChecked(bool(controller.opts.get("mouse")))
        self.mouse.toggled.connect(lambda on: self._ctl.set_option(mouse=bool(on)))
        self.add(self.mouse)
        self.autostart = QCheckBox("开机自启", self.body)
        if autostart is not None:
            try:
                self.autostart.setChecked(bool(autostart.enabled()))
            except OSError:
                pass
            self.autostart.toggled.connect(self._on_autostart)
            self.add(self.autostart)
        self.release = ComboBox(self.body)
        for label, value in (("立即", 0), ("1 分钟后", 1), ("5 分钟后", 5), ("15 分钟后", 15), ("不释放", -1)):
            self.release.addItem(label, value)
        from core.tray import RELEASE_KEY
        cur = controller.session.cfg.get(RELEASE_KEY, 0)
        idx = self.release.findData(cur)
        self.release.setCurrentIndex(max(0, idx))
        self.release.currentIndexChanged.connect(
            lambda _i: self._save_top(**{RELEASE_KEY: self.release.currentData()}))
        self.row("关窗释放内存", self.release)
        self.wifi_btn = IconButton(self.body, theme, "wifi", self._open_wifi, text="配置…",
                                   size=28, icon_size=16, tooltip="板子 Wi-Fi + 配置")
        self.row("板子 Wi-Fi", self.wifi_btn)
        self.wifi_hint = _hint(theme)
        self.add(self.wifi_hint)
        self.status = QLabel("", self.body)
        self.status.setObjectName("Err")
        self.status.setWordWrap(True)
        self.status.setFont(theme.font(theme.base_pt - 1))
        self.add(self.status)

    def _on_refresh(self, _i: int) -> None:
        self._ctl.set_option(refresh_min=int(self.refresh.currentData()))

    def _on_autostart(self, on: bool) -> None:
        try:
            self._autostart.set(bool(on))
            self.status.setText("")
        except OSError as exc:
            self.status.setText(f"设置开机自启失败：{exc}")
            self.autostart.blockSignals(True)
            self.autostart.setChecked(not on)
            self.autostart.blockSignals(False)

    def set_wifi_enabled(self, on: bool, hint: str = "") -> None:
        self.wifi_btn.setEnabled(bool(on))
        self.wifi_hint.setText(hint)

    def set_status(self, text: str) -> None:
        self.status.setText(text)


class LogPanel(QWidget):
    def __init__(self, theme: Theme, parent=None) -> None:
        super().__init__(parent)
        self._theme = theme
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        from PySide6.QtWidgets import QPlainTextEdit
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFont(theme.mono_font(theme.base_pt - 1))
        self.text.setMinimumHeight(int(round(210 * theme.scale)))
        self.text.setMaximumBlockCount(500)
        self.text.setStyleSheet(f"QPlainTextEdit{{background:{theme.card};border:1px solid {theme.line};"
                                f"border-radius:6px;padding:4px;}}")
        lay.addWidget(self.text, 1)
        from .widgets import attach_overlay_scroll
        attach_overlay_scroll(self.text, theme)
        bar = QWidget(self)
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(4)
        self.copy_btn = IconButton(bar, theme, "copy", self.copy, text="复制", size=26, icon_size=15)
        self.clear_btn = IconButton(bar, theme, "clear", self.clear, text="清空", size=26, icon_size=15)
        bl.addStretch(1)
        bl.addWidget(self.copy_btn)
        bl.addWidget(self.clear_btn)
        lay.addWidget(bar)

    def append(self, level: int, text: str) -> None:
        if level >= logging.ERROR:
            self.text.appendHtml(f'<span style="color:{self._theme.color("err")}">{_html(text)}</span>')
        elif level >= logging.WARNING:
            self.text.appendHtml(f'<span style="color:{self._theme.color("warn")}">{_html(text)}</span>')
        else:
            self.text.appendPlainText(text)

    def copy(self) -> None:
        from PySide6.QtWidgets import QApplication
        cur = self.text.textCursor()
        text = cur.selectedText() if cur.hasSelection() else self.text.toPlainText()
        QApplication.clipboard().setText(text)

    def clear(self) -> None:
        self.text.clear()


def _html(text: str) -> str:
    return (text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace(" ", "&nbsp;"))
