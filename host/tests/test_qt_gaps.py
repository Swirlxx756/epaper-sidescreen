"""Qt 版补齐项回归：数据明细侧栏、画布工坊入口、主窗口快捷键与窗口几何。

这些用例对应 Qt 迁移对照清单里的缺口（G 侧栏 / 画布 / 主窗口 / 设计偏差）。
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

HOST = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_qt_feature_parity import (  # noqa: E402
    HAS_QT, QtCase, RecordingMenu, base_cfg,
)

if HAS_QT:
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtGui import QShortcut
    from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QLineEdit, QToolButton

    import detail_layout


class FakeStudioCtl:
    """StudioPage 只需要 start_task（后台渲染在测试里 mock 掉）。"""

    def __init__(self) -> None:
        self.tasks = []

    def start_task(self, task) -> None:
        self.tasks.append(task)


def _load_detail():
    import detail_data
    import json
    fixture = Path(__file__).resolve().parent / "fixtures" / "hub-devices.detail.json"
    return detail_data.build_detail(json.loads(fixture.read_text(encoding="utf-8")), "all")


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailSidebarGapTests(QtCase):
    def _detail_window(self):
        win, ctl, path, _ = self.make_window()
        win._on_data_tab("detail")
        win._detail_page.set_data(_load_detail())
        self.app.processEvents()
        return win, ctl, path

    def test_sidebar_lists_only_sections_and_restores(self):
        win, ctl, path = self._detail_window()
        self.assertEqual([t.title for t in win._tiles.tiles.values()],
                         ["模型", "额度", "工具", "项目", "会话", "设备", "趋势"])
        self.assertIs(win._tiles, win.detail_nav)
        self.assertTrue(win.detail_nav.settings_btn.toolTip())
        # 点击侧栏滚动到对应板块
        before = win._detail_page.scroll.verticalScrollBar().value()
        quota_y = win._detail_page.body.cards["quota"].y
        win.detail_nav.tiles["quota"].clicked.emit("quota")
        self.app.processEvents()
        self.assertNotEqual(quota_y, before)
        self.assertGreaterEqual(win._detail_page.scroll.verticalScrollBar().value(), 0)
        self.assertEqual(win.detail_nav._current, "quota")
        # 离开明细恢复页面块
        win._on_data_tab("preview")
        self.assertEqual([t.title for t in win._tiles.tiles.values()],
                         ["自动", "仪表盘", "天气", "待办", "画布", "通用", "日志"])

    def test_scroll_highlight_is_throttled_and_updates_nav(self):
        win, ctl, path = self._detail_window()
        body = win._detail_page.body
        body.scroll_to("quota")
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and win.detail_nav._current != "quota":
            self.app.processEvents()
            time.sleep(0.02)
        self.assertEqual(win.detail_nav._current, "quota")
        # 高亮只在滚动事件后的短定时器里更新，没有常驻轮询
        self.assertTrue(win._detail_page._vis_timer.isSingleShot())

    def test_layout_menu_moves_and_settings_dialog_edits(self):
        from qt.detail import DetailLayoutDialog
        win, ctl, path = self._detail_window()
        page = win._detail_page
        seen = []
        page.layout_changed.connect(lambda order, hidden: seen.append((list(order), list(hidden))))
        # 右键菜单上移当前板块
        with mock.patch("qt.detail.QMenu", RecordingMenu):
            page._popup_layout(QPoint(4, 4))
        down = next(a for a in RecordingMenu.last.actions() if a.text() == "下移当前板块")
        before = list(page.body.order)
        down.trigger()
        self.assertNotEqual(list(page.body.order), before)
        self.assertTrue(seen)
        # 设置对话框：勾掉一个板块 + 上移
        dlg_seen = []
        dlg = DetailLayoutDialog(win._theme, page.body.order, page.body.hidden, win)
        dlg.layout_changed.connect(page.apply_layout)
        dlg.layout_changed.connect(lambda order, hidden: dlg_seen.append((list(order), list(hidden))))
        dlg.list.setCurrentRow(1)
        dlg._move(-1)
        self.assertTrue(dlg_seen)
        self.assertEqual(dlg_seen[-1][0][0], page.body.order[0])
        dlg.list.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertIn(dlg.list.item(0).data(Qt.ItemDataRole.UserRole), dlg_seen[-1][1])
        # 应用后主窗口写 config（v2.detail_order / v2.detail_hidden）
        page.apply_layout(dlg_seen[-1][0], dlg_seen[-1][1])
        data = self.wait_config(
            path, lambda d: "v2" in d and (d["v2"].get("detail_hidden") or []))
        self.assertEqual(data["v2"]["detail_order"], dlg_seen[-1][0])
        self.assertIn(dlg.list.item(0).data(Qt.ItemDataRole.UserRole), data["v2"]["detail_hidden"])
        self.assertNotIn(dlg.list.item(0).data(Qt.ItemDataRole.UserRole),
                         [t.key for t in win.detail_nav.tiles.values()])
        dlg.deleteLater()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioGapTests(QtCase):
    def _studio(self, cfg=None):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            page = StudioPage(theme, FakeStudioCtl(), studio_cfg=cfg, app_cfg=base_cfg())
        page.resize(1280, 820)
        page.show()
        self.app.processEvents()
        self.addCleanup(page.deleteLater)
        return page, theme

    def test_layout_rename_entry(self):
        page, _ = self._studio()
        self.assertTrue(hasattr(page, "layout_menu_btn") and hasattr(page, "_rename_layout"))
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("第二版", True)):
            page._rename_layout()
        self.assertIn("第二版", [page.layout_box.itemText(i) for i in range(page.layout_box.count())])
        self.assertEqual(dict(page.controller.layout_choices())[page.controller.active_layout_id], "第二版")

    def test_save_selection_as_component(self):
        from qt.studio import LibraryCard
        page, _ = self._studio()
        eid = page.controller.insert_card("preset:classic:e1", 20, 20)[0]
        page.controller.select([eid])
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("我的卡片", True)):
            card = page.on_save_card()
        self.assertTrue(card)
        mine = next(g for g in page.controller.library_groups() if g["id"] == "mine")
        self.assertIn("我的卡片", [c["name"] for c in mine["cards"]])
        self.assertIn("mine", page.expanded_groups)
        self.assertIn("我的卡片", [c.card.get("name") for c in page.library.findChildren(LibraryCard)])

    def test_component_edit_enter_edit_save_and_cancel(self):
        page, _ = self._studio()
        page.edit_component(None)
        self.assertTrue(page.controller.editing_component)
        self.assertTrue(page.component_edit_bar.isVisible())
        self.assertTrue(page.layout_section.isHidden())
        page.controller.insert_card("preset:classic:e1", 10, 10)
        page.comp_name_edit.setText("组件甲")
        page._save_timer.stop()
        emitted = []
        page.config_changed.connect(emitted.append)
        page.on_save_component()
        page._save_timer.stop()
        page._emit_config()
        self.app.processEvents()
        self.assertFalse(page.controller.editing_component)
        self.assertFalse(page.component_edit_bar.isVisible())
        self.assertFalse(page.layout_section.isHidden())
        self.assertTrue(emitted)
        names = [c["name"] for g in page.controller.library_groups() for c in g["cards"]]
        self.assertIn("组件甲", names)
        # 取消：编辑不写回组件库
        before = [c["name"] for g in page.controller.library_groups() for c in g["cards"]]
        page.edit_component(None)
        page.controller.insert_card("preset:classic:e1", 10, 10)
        from PySide6.QtWidgets import QMessageBox
        with mock.patch("PySide6.QtWidgets.QMessageBox.question",
                        return_value=QMessageBox.StandardButton.Yes):
            page.on_cancel_component()
        self.assertFalse(page.controller.editing_component)
        after = [c["name"] for g in page.controller.library_groups() for c in g["cards"]]
        self.assertEqual(before, after)

    def test_dither_property_editor_has_per_key_controls(self):
        from qt.studio import PropsPanel
        page, _ = self._studio()
        eid = page.controller.insert_card("preset:classic:e1", 20, 20)[0]
        page.controller.select([eid])
        row = page.props_panel._build_field(
            {"key": "dither", "label": "抖动", "kind": "dither", "keys": ["algorithm", "allow_red", "gamma"]},
            {"algorithm": "waveshare", "allow_red": True, "gamma": 1.0})
        self.assertIsNotNone(row)
        self.assertTrue(row.findChildren(QComboBox))
        self.assertTrue(row.findChildren(QCheckBox))
        self.assertTrue(row.findChildren(QLineEdit) or row.findChildren(QComboBox))

    def test_align_actions_in_context_menu_and_toolbar(self):
        page, _ = self._studio()
        ids = [page.controller.insert_card("preset:classic:e1", 20 + i * 230, 20)[0] for i in range(3)]
        page.controller.select(ids)
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page._show_context(QPoint(20, 20))
        texts = [a.text() for a in RecordingMenu.last.actions()]
        for label in ("左对齐", "水平居中", "右对齐", "顶对齐", "垂直居中", "底对齐",
                      "水平等距分布", "垂直等距分布"):
            self.assertIn(label, texts)
        action = next(a for a in RecordingMenu.last.actions() if a.text() == "左对齐")
        action.trigger()
        self.assertEqual({page.controller.get(i)["x"] for i in ids}, {20})
        self.assertTrue(hasattr(page, "align_btn"))

    def test_grid_step_selector(self):
        page, _ = self._studio()
        self.assertTrue(hasattr(page, "grid_box"))
        idx = page.grid_box.findData(8)
        self.assertGreaterEqual(idx, 0)
        page.grid_box.setCurrentIndex(idx)
        self.assertEqual(page.controller.grid_step, 8)
        self.assertEqual(page.controller.snap_enabled, True)

    def test_dock_panels_fold_independently_and_restore(self):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        page, _ = self._studio()
        self.assertFalse(page.props_panel.isHidden())
        self.assertFalse(page.layers_panel.isHidden())
        page.toggle_panel("props")
        self.assertTrue(page.props_panel.isHidden())
        self.assertFalse(page.layers_panel.isHidden())
        cfg = page.controller.to_config()
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            page2 = StudioPage(theme, FakeStudioCtl(), studio_cfg=cfg, app_cfg=base_cfg())
        page2.resize(1280, 820)
        page2.show()
        self.app.processEvents()
        self.assertTrue(page2.props_panel.isHidden())
        self.assertFalse(page2.layers_panel.isHidden())
        page2.deleteLater()

    def test_dock_width_restored_and_no_apply_button(self):
        page, _ = self._studio()
        self.assertFalse(hasattr(page, "apply_btn"))
        self.assertIn("刷新数据", page.refresh_btn.toolTip())
        page.split.setSizes([680, 420])
        self.app.processEvents()
        page._on_split_moved(680, 0)
        self.assertAlmostEqual(page.controller.ui_prefs()["right_w"], page.split.sizes()[1], delta=2)

    def test_library_expand_creates_cards_and_double_click_group_enters(self):
        from qt.studio import LibraryCard
        page, _ = self._studio()
        head = next(b for b in page.library.findChildren(QToolButton) if b.text() == "仪表盘")
        head.setChecked(True)
        self.app.processEvents()
        self.assertTrue(page.library.findChildren(LibraryCard))
        # 双击组内元素进入组编辑
        c = page.controller
        lid = c.new_layout("组测试", None)
        c.set_active_layout(lid)
        a = c.insert_card("preset:classic:e1", 20, 20)[0]
        b = c.insert_card("preset:classic:e1", 260, 20)[0]
        c.select([a, b])
        gid = c.group_selected()
        page.canvas.set_image(None, c.canvas_size)
        page.canvas.resize(800, 600)
        bb = c.selection_bbox()
        pos = page.canvas.to_screen(bb[0] + 2, bb[1] + 2)
        from PySide6.QtGui import QMouseEvent
        ev = QMouseEvent(QMouseEvent.Type.MouseButtonDblClick, pos, pos, Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        page.canvas.mouseDoubleClickEvent(ev)
        self.assertEqual(c.isolated_group, gid)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class MainWindowGapTests(QtCase):
    def test_shortcuts_and_tooltips(self):
        win, ctl, path, _ = self.make_window()
        shortcuts = {s.key().toString(): s for s in win.findChildren(QShortcut) if s.isEnabled()}
        for key in ("Ctrl+P", "Ctrl+Shift+P", "Ctrl+B", "F5"):
            self.assertIn(key, shortcuts)
        calls = []
        win.push_page = lambda refresh=True: calls.append(refresh)
        shortcuts["Ctrl+P"].activated.emit()
        shortcuts["Ctrl+Shift+P"].activated.emit()      # 立即推送 = push_page(True)
        self.assertEqual(calls, [False, True])
        self.assertIn("Ctrl+P", win.push_btn.toolTip())
        self.assertIn("刷新数据", win.refresh_btn.toolTip())
        before = win.sidebar.collapsed
        shortcuts["Ctrl+B"].activated.emit()
        self.assertNotEqual(win.sidebar.collapsed, before)

    def test_detail_nav_does_not_float_over_sidebar(self):
        win, ctl, path, _ = self.make_window()
        self.assertFalse(win.detail_nav.isVisible())
        win._on_data_tab("detail")
        self.app.processEvents()
        self.assertTrue(win.detail_nav.isVisible())
        win._on_data_tab("preview")
        self.app.processEvents()
        self.assertFalse(win.detail_nav.isVisible())
        self.assertIsNone(win.detail_nav.parentWidget())
        # 页面块「自动」没有设置内容，不显示展开箭头、点击也不展开
        auto = win._tiles.tiles["auto"]
        self.assertFalse(auto.expandable)
        win._tiles.expand("auto")
        self.assertIsNone(win._tiles.expanded)

    def test_window_geometry_saved_and_restored(self):
        win, ctl, path, _ = self.make_window()
        win.resize(1200, 700)
        win.move(30, 40)
        win._save_geometry(wait=True)
        import json
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("window_w", "window_h", "window_x", "window_y"):
            self.assertIn(key, data)
        self.assertEqual(data["window_w"], win.width())
        self.assertEqual(data["window_h"], win.height())
        # 用保存下来的几何重开：尺寸与位置被恢复（离屏屏可能夹住，所以按屏幕可用区域算期望）
        from PySide6.QtWidgets import QApplication
        g = QApplication.primaryScreen().availableGeometry()
        want_w = max(900, min(data["window_w"], g.width()))
        want_h = max(560, min(data["window_h"], g.height()))
        want_x = max(g.x(), min(data["window_x"], g.x() + g.width() - want_w))
        want_y = max(g.y(), min(data["window_y"], g.y() + g.height() - want_h))
        win2, ctl2, path2, _ = self.make_window(
            {"window_w": data["window_w"], "window_h": data["window_h"],
             "window_x": data["window_x"], "window_y": data["window_y"]}, design_size=False)
        self.assertEqual((win2.width(), win2.height()), (want_w, want_h))
        self.assertEqual((win2.x(), win2.y()), (want_x, want_y))

    def test_narrow_window_auto_collapses_sidebar(self):
        win, ctl, path, _ = self.make_window()
        win.resize(1000, 700)
        self.app.processEvents()
        self.assertTrue(win.sidebar.collapsed)
        win.resize(1420, 900)
        self.app.processEvents()
        self.assertFalse(win.sidebar.collapsed)

    def test_connected_card_two_rows_cancel_and_weather_label(self):
        from test_qt_feature_parity import FakeWorker
        win, ctl, path, _ = self.make_window()
        # 连接中按钮文字「取消」
        ctl.session.worker = FakeWorker()
        ctl.session.status = ("connecting", "连接中…")
        win._sync_conn_widgets()
        self.assertEqual(win.conn_btn.text(), "取消")
        # 已连接：方式 / 端口框藏起来
        ctl.session.link_info = ("serial", "v2")
        win._sync_page_ui()
        self.assertTrue(win.serial_radio.isHidden())
        self.assertTrue(win.wifi_radio.isHidden())
        self.assertTrue(win.port_box.isHidden())
        # 天气源可 Tab 到，且有行标签
        ws = win.weather_settings
        self.assertNotEqual(ws.source_seg.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertIn("天气源", [lb.text() for lb in ws.findChildren(QLabel)])


if __name__ == "__main__":
    unittest.main()
