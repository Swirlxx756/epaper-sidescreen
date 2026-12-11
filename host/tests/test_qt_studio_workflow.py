"""画布工坊本轮新功能：右侧栏折叠 / 侧栏按钮 / 左侧栏顺序 / 推送组 / 元素面板 / 组件工作流 / 主窗口图标轨。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from test_qt_studio_parity import HAS_QT, StudioCase  # noqa: E402
from test_qt_feature_parity import RecordingMenu  # noqa: E402

if HAS_QT:
    import ui_tokens
    from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent, QEnterEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QLabel
    from qt.studio import ELEMENT_MIME, PALETTE_ELEMENTS, LibraryCard, StudioCanvas
    from qt.widgets import SidebarShell


def _is_inside(w, root) -> bool:
    while w is not None:
        if w is root:
            return True
        w = w.parentWidget()
    return False


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioDockFoldTests(StudioCase):
    """右侧栏：两块面板折叠不收起停靠区，表头贴顶，收起轨点击只展开对应面板。"""

    def test_folding_both_keeps_dock_open(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        page.toggle_panel("props")
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertEqual(page._dock_folded(), ["layers", "props"])
        self.assertTrue(page.layers_panel.isHidden())
        self.assertTrue(page.props_panel.isHidden())

    def test_headers_packed_at_top_when_folded(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        page.toggle_panel("props")
        self.app.processEvents()
        hl, hp = page._dock_heads["layers"], page._dock_heads["props"]
        self.assertLess(hl.geometry().y(), 40)
        self.assertLess(hp.geometry().y() - hl.geometry().bottom(), 20)
        self.assertFalse(hl.isChecked())
        self.assertFalse(hp.isChecked())

    def test_collapse_expand_keeps_folds(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        page.toggle_panel("props")
        page.set_dock_collapsed(True)
        self.app.processEvents()
        self.assertTrue(page.dock.collapsed)
        page.set_dock_collapsed(False)
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertEqual(page._dock_folded(), ["layers", "props"])

    def test_rail_click_expands_and_unfolds_only_one(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        page.toggle_panel("props")
        page.set_dock_collapsed(True)
        self.app.processEvents()
        page.dock.rail_clicked.emit("layers")
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertEqual(page._dock_folded(), ["props"])
        self.assertFalse(page.layers_panel.isHidden())
        self.assertTrue(page.props_panel.isHidden())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class SidebarShellButtonTests(StudioCase):
    """左右侧栏外壳：折叠按钮图标 / 提示语，以及新线性图标都能画出来。"""

    def test_collapse_button_icons_and_tips(self):
        page, theme = self.make_studio()
        left = SidebarShell(theme, side="left")
        right = SidebarShell(theme, side="right", shortcut_hint="Ctrl+Shift+B")
        self.addCleanup(left.deleteLater)
        self.addCleanup(right.deleteLater)
        self.assertEqual(left.collapse_btn.icon_name, "side_l")
        self.assertEqual(left.expand_btn.icon_name, "side_l")
        self.assertEqual(right.collapse_btn.icon_name, "side_r")
        self.assertEqual(right.expand_btn.icon_name, "side_r")
        self.assertEqual(left.collapse_btn.toolTip(), "收起左侧栏 · Ctrl+B")
        left.set_collapsed(True)
        self.assertEqual(left.collapse_btn.toolTip(), "展开左侧栏 · Ctrl+B")
        self.assertIn("右侧栏", page.dock.collapse_btn.toolTip())
        self.assertIn("Ctrl+Shift+B", page.dock.collapse_btn.toolTip())

    def test_line_icons_draw(self):
        names = ("side_l", "side_r",
                 "el_text", "el_rect", "el_line", "el_bar", "el_ring", "el_chart",
                 "el_icon", "el_image", "el_list")
        for name in names:
            img = ui_tokens.line_icon(name, 24, "#000000")
            self.assertIsNotNone(img, name)
            self.assertEqual(img.size, (24, 24), name)
        left = ui_tokens.line_icon("side_l", 24, "#000000")
        right = ui_tokens.line_icon("side_r", 24, "#000000")
        self.assertNotEqual(left.tobytes(), right.tobytes())     # 左右互为镜像
        from PIL import ImageOps
        self.assertEqual(ImageOps.mirror(left).getbbox(), right.getbbox())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioSidebarOrderTests(StudioCase):
    """左侧栏从上到下：编辑工具 → 布局 → 组件库，不再有「编辑」分节标题。"""

    def _sidebar(self, page):
        page.sidebar.resize(320, 760)
        page.sidebar.show()
        self.app.processEvents()

    def test_vertical_order(self):
        page, _ = self.make_studio()
        self._sidebar(page)
        labels = [lab.text() for lab in page.sidebar.findChildren(QLabel)]
        self.assertNotIn("编辑", labels)
        self.assertIn("布局", [lab.text() for lab in page.layout_section.findChildren(QLabel)])
        self.assertEqual(page.components_title.text(), "组件")

        def top(w):
            return w.mapTo(page.sidebar, QPoint(0, 0)).y()

        order = [page.tools, page.layout_section, page.components_title, page.library]
        ys = [top(w) for w in order]
        self.assertEqual(ys, sorted(ys))
        # 工具区内部：第一行按钮在上，第二行下拉 / 勾选在下
        for name in ("undo_btn", "redo_btn", "snap_btn", "align_btn"):
            self.assertLessEqual(top(getattr(page, name)), top(page.grid_box) + 1, name)
        ys2 = [top(page.grid_box), top(page.zoom_box), top(page.sample)]
        self.assertLess(max(ys2) - min(ys2), 8)
        xs2 = [w.mapTo(page.sidebar, QPoint(0, 0)).x()
               for w in (page.grid_box, page.zoom_box, page.sample)]
        self.assertEqual(xs2, sorted(xs2))
        # 布局框与菜单按钮属于布局区
        for name in ("layout_box", "layout_menu_btn"):
            self.assertTrue(_is_inside(getattr(page, name), page.layout_section), name)

    def test_layout_menu_actions(self):
        page, _ = self.make_studio()
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page.layout_menu_btn.click()
        texts = [a.text() for a in RecordingMenu.last.actions() if a.text()]
        for key in ("重命名", "新建", "复制", "删除"):
            self.assertTrue(any(key in t for t in texts), (key, texts))

    def test_sample_toggle_calls_controller(self):
        page, _ = self.make_studio()
        with mock.patch.object(page.controller, "set_sample_data",
                               wraps=page.controller.set_sample_data) as spy:
            page.sample.setChecked(True)
            self.app.processEvents()
        spy.assert_called_with(True)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioPushGroupTests(StudioCase):
    """推送一组在画布底部状态栏；编辑组件时禁用推送。"""

    def test_push_group_lives_in_status_bar(self):
        page, _ = self.make_studio()
        for name in ("refresh_btn", "push_btn", "more_btn"):
            w = getattr(page, name)
            self.assertTrue(_is_inside(w, page.status_bar), name)
            self.assertFalse(_is_inside(w, page.sidebar), name)
        got = []
        page.push_requested.connect(got.append)
        page.push_btn.click()
        self.app.processEvents()
        self.assertEqual(got, [False])

    def test_push_disabled_in_component_edit(self):
        page, _ = self.make_studio()
        self.assertTrue(page.push_btn.isEnabled())
        page.edit_component(None)
        self.app.processEvents()
        self.assertFalse(page.push_btn.isEnabled())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioPaletteTests(StudioCase):
    """基础元素面板：九种元素、点击插入、画布拖放夹在画布内。"""

    def test_palette_keys_and_emit_adds_each_type(self):
        page, _ = self.make_studio()
        tiles = page.library.palette.tiles
        types = [t for t, _icon in PALETTE_ELEMENTS]
        self.assertEqual(sorted(tiles), sorted(types))
        self.assertEqual(len(tiles), 9)
        for type_ in types:
            n = len(page.controller.elements())
            tiles[type_].picked.emit(type_)
            self.app.processEvents()
            els = page.controller.elements()
            self.assertEqual(len(els), n + 1, type_)
            self.assertEqual(els[-1]["type"], type_)
            self.assertEqual(page.controller.selection, [els[-1]["id"]])
            self.assertEqual(page.props_panel._eid, els[-1]["id"], type_)

    def test_tile_click_adds_and_props_shows_it(self):
        page, _ = self.make_studio()
        page.sidebar.resize(320, 760)
        page.sidebar.show()
        self.app.processEvents()
        n = len(page.controller.elements())
        QTest.mouseClick(page.library.palette.tiles["line"], Qt.MouseButton.LeftButton)
        self.app.processEvents()
        els = page.controller.elements()
        self.assertEqual(len(els), n + 1)
        self.assertEqual(els[-1]["type"], "line")
        self.assertEqual(page.props_panel._eid, els[-1]["id"])
        self.assertFalse(page.props_panel.isHidden())
        self.assertNotIn("props", page._dock_folded())

    def test_drop_element_centers_and_clamps(self):
        page, _ = self.make_studio()
        ctl = page.controller
        cw, ch = ctl.canvas_size
        self.assertTrue(page.canvas.drop_element("rect", 0, 0))
        e = ctl.elements()[-1]
        self.assertEqual(e["type"], "rect")
        self.assertGreaterEqual(e["x"], 0)
        self.assertGreaterEqual(e["y"], 0)
        self.assertLessEqual(e["x"] + e["w"], cw)
        self.assertLessEqual(e["y"] + e["h"], ch)
        # 远处落点夹在画布右下角
        self.assertTrue(page.canvas.drop_element("rect", 9999, 9999))
        e = ctl.elements()[-1]
        self.assertEqual(e["x"], cw - e["w"])
        self.assertEqual(e["y"], ch - e["h"])
        # 正常落点：元素以落点为中心
        self.assertTrue(page.canvas.drop_element("rect", cw / 2, ch / 2))
        e = ctl.elements()[-1]
        self.assertLessEqual(abs(e["x"] + e["w"] / 2 - cw / 2), 1)
        self.assertLessEqual(abs(e["y"] + e["h"] / 2 - ch / 2), 1)
        # 未知类型不插入
        n = len(ctl.elements())
        self.assertFalse(page.canvas.drop_element("nope", 10, 10))
        self.assertEqual(len(ctl.elements()), n)

    def test_canvas_drop_event_adds_element(self):
        page, _ = self.make_studio()
        n = len(page.controller.elements())
        mime = QMimeData()
        mime.setData(ELEMENT_MIME, b"rect")
        event = QDropEvent(QPointF(page.canvas.width() / 2, page.canvas.height() / 2),
                           Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                           Qt.KeyboardModifier.NoModifier)
        page.canvas.dropEvent(event)
        els = page.controller.elements()
        self.assertEqual(len(els), n + 1)
        self.assertEqual(els[-1]["type"], "rect")


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioComponentWorkflowTests(StudioCase):
    """组件工作流：空提示、编辑模式、保存组件、卡片悬停编辑按钮、属性面板多选 / 拆解。"""

    def test_mine_group_empty_hint(self):
        page, _ = self.make_studio()
        self.assertIn("mine", page.expanded_groups)
        mine = next(g for g in page.controller.library_groups() if g["id"] == "mine")
        self.assertFalse(mine.get("cards"))
        hint = page.library.empty_hint
        self.assertIsNotNone(hint)
        self.assertIn("新建组件", hint.text())
        self.assertIn("存为组件", hint.text())

    def test_edit_mode_canvas_and_panels(self):
        page, _ = self.make_studio()
        page.sidebar.resize(320, 760)
        page.sidebar.show()
        self.app.processEvents()
        page.edit_component(None)
        self.app.processEvents()
        self.assertTrue(page.layout_section.isHidden())
        self.assertTrue(page.tools.isVisible())
        self.assertTrue(page.library.isVisible())
        self.assertTrue(page.component_edit_bar.isVisible())
        self.assertEqual(page.controller.elements(), [])
        self.assertEqual(len(StudioCanvas.EMPTY_HINT), 3)
        self.assertFalse(page.canvas.grab().isNull())

    def test_save_component_from_edit_creates_card(self):
        page, _ = self.make_studio()
        page.sidebar.resize(320, 760)
        page.sidebar.show()
        self.app.processEvents()
        page.edit_component(None)
        page.library.palette.tiles["text"].picked.emit("text")
        els = page.controller.elements()
        self.assertEqual([e["type"] for e in els], ["text"])
        page.comp_name_edit.setText("测试组件")
        page.on_save_component()
        self.app.processEvents()
        self.assertFalse(page.controller.editing_component)
        mine = next(g for g in page.controller.library_groups() if g["id"] == "mine")
        self.assertIn("测试组件", [c.get("name") for c in mine.get("cards") or []])
        page.library.rebuild()
        self.app.processEvents()
        cards = [c for c in page.library.findChildren(LibraryCard)
                 if c.card.get("name") == "测试组件"]
        self.assertTrue(cards)

    def test_library_card_edit_button_on_hover(self):
        page, theme = self.make_studio()
        card = LibraryCard(theme, {"id": "card_demo", "name": "演示", "w": 120, "h": 40}, None)
        self.addCleanup(card.deleteLater)
        self.assertTrue(card.edit_btn.isHidden())       # 默认隐藏
        card.resize(220, 58)
        card.move(500, 400)                              # 离屏鼠标停在 (0,0)，别让卡片一显示就 hover
        card.show()
        self.app.processEvents()
        self.assertTrue(card.edit_btn.isHidden())
        QApplication.sendEvent(card, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
        self.app.processEvents()
        self.assertTrue(card.edit_btn.isVisible())       # 移上来才出现
        got = []
        card.edit_requested.connect(got.append)
        QTest.mouseClick(card.edit_btn, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(got, ["card_demo"])
        QApplication.sendEvent(card, QEvent(QEvent.Type.Leave))
        self.app.processEvents()
        self.assertTrue(card.edit_btn.isHidden())

    def test_props_panel_multi_selection(self):
        page, _ = self.make_studio()
        panel = page.props_panel
        page.controller.clear_selection()
        page.canvas.selection_changed.emit()
        self.app.processEvents()
        self.assertTrue(panel.save_card_btn.isHidden())  # 未选中：不显示存为组件
        page.controller.select_all()
        page.canvas.selection_changed.emit()
        self.app.processEvents()
        n = len(page.controller.selection)
        self.assertGreaterEqual(n, 2)
        self.assertFalse(panel.save_card_btn.isHidden())
        self.assertTrue(panel.save_card_btn.isVisible())
        self.assertTrue(panel.save_card_btn.isEnabled())
        labels = [lab.text() for lab in panel.findChildren(QLabel)]
        self.assertIn(f"已选 {n} 个元素", labels)

    def test_props_panel_explode_only_for_component(self):
        page, _ = self.make_studio()
        ctl = page.controller
        panel = page.props_panel
        comp = ctl.add_component("metric")
        ctl.select([comp["id"]])
        page.canvas.selection_changed.emit()
        self.app.processEvents()
        self.assertFalse(panel.explode_btn.isHidden())
        self.assertTrue(panel.explode_btn.isVisible())
        # 单选普通元素时不显示拆解
        line_id = next(e["id"] for e in ctl.elements() if e["type"] == "line")
        ctl.select([line_id])
        page.canvas.selection_changed.emit()
        self.app.processEvents()
        self.assertTrue(panel.explode_btn.isHidden())
        # 拆解后组件消失，换成同组的基础元素
        ctl.select([comp["id"]])
        page.canvas.selection_changed.emit()
        self.app.processEvents()
        panel.explode_btn.click()
        self.app.processEvents()
        els = ctl.elements()
        self.assertNotIn(comp["id"], [e["id"] for e in els])
        new_ids = page.controller.selection
        self.assertTrue(new_ids)
        groups = {ctl.get(i).get("group") for i in new_ids}
        self.assertEqual(len(groups), 1)
        self.assertNotIn(None, groups)
        group_types = {e["type"] for e in els if e.get("group") in groups}
        self.assertNotIn("component", group_types)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioMainRailTests(unittest.TestCase):
    """主窗口折叠轨在画布工坊模式下的按键顺序与文案。"""

    def test_rail_order_and_labels(self):
        from qt.main import MainWindow
        rail = MainWindow._STUDIO_RAIL
        self.assertEqual([item[0] for item in rail],
                         ["undo", "redo", "layout", "library", "push"])
        self.assertEqual(dict((item[0], item[2]) for item in rail)["library"], "组件")


if __name__ == "__main__":
    unittest.main()
