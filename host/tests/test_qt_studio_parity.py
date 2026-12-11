"""Qt 画布工坊：组件库 / 停靠区 / 画布交互 / 对齐分组 / 撤销 / 布局 / 属性面板 / 推送。"""
from __future__ import annotations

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
import os
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from test_qt_feature_parity import (  # noqa: E402
    FIXTURE_TM, HAS_QT, QtCase, RecordingMenu, base_cfg,
)

if HAS_QT:
    from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt
    from PySide6.QtGui import QDropEvent, QKeyEvent
    from PySide6.QtWidgets import (
        QCheckBox, QComboBox, QLabel, QLineEdit, QSpinBox, QToolButton,
    )


class FakeCtl:
    def __init__(self) -> None:
        self.tasks = []

    def start_task(self, task) -> None:
        self.tasks.append(task)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioCase(QtCase):
    def make_studio(self, *, studio_cfg=None, dark=False):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        theme = build_theme(dark=dark, scale=1.0)
        self.use_theme(theme)
        ctl = FakeCtl()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, card, widget: None):
            page = StudioPage(theme, ctl, studio_cfg=studio_cfg, app_cfg=base_cfg())
        page.resize(1280, 820)
        page.show()
        self.app.processEvents()
        page.canvas.set_image(None, page.controller.canvas_size)
        self.addCleanup(page.deleteLater)
        return page, theme

    def card(self, page, card_id):
        for group in page.controller.library_groups():
            for c in group.get("cards") or []:
                if c.get("id") == card_id:
                    return c
        raise AssertionError(card_id)

    def add_elements(self, page, n=2, card_id="preset:classic:e1"):
        ids = []
        for i in range(n):
            got = page.controller.insert_card(card_id, 20 + i * 220, 20)
            ids.append(got[0])
        page.controller.select(ids)
        page.canvas.update()
        return ids


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioLibraryTests(StudioCase):
    def test_component_groups_and_search(self):
        page, _ = self.make_studio()
        groups = page.controller.library_groups()
        self.assertGreaterEqual(len(groups), 3)
        self.assertGreater(sum(len(g.get("cards") or []) for g in groups), 40)
        heads = page.library.findChildren(QToolButton)
        text = [b.text() for b in heads]
        self.assertIn("仪表盘", text)
        # 展开一组（先写进 expanded_groups 再重建；见下面的展开缺口用例）
        page.expanded_groups.add("dashboard")
        page.library.rebuild()
        self.app.processEvents()
        from qt.studio import LibraryCard
        cards = page.library.findChildren(LibraryCard)
        self.assertGreater(len(cards), 0)
        # 搜索过滤
        page.library.search.setText("天气")
        self.app.processEvents()
        names = [c.card.get("name", "") for c in page.library.findChildren(LibraryCard) if c.isVisible()]
        self.assertTrue(all("天气" in n or not n for n in names))
        page.library.search.clear()
        self.app.processEvents()

    def test_expand_group_shows_cards(self):
        """bug：组件库分组初始折叠时不会生成卡片；展开只显示空容器，必须搜索/重建才出卡片。"""
        page, _ = self.make_studio()
        head = next(b for b in page.library.findChildren(QToolButton) if b.text() == "仪表盘")
        head.setChecked(True)
        self.app.processEvents()
        from qt.studio import LibraryCard
        self.assertTrue(page.library.findChildren(LibraryCard), "展开分组后应能看到组件卡片")

    def test_tooltip_and_card_click_emits(self):
        page, _ = self.make_studio()
        page.expanded_groups.add("dashboard")
        page.library.rebuild()
        self.app.processEvents()
        from qt.studio import LibraryCard
        cards = page.library.findChildren(LibraryCard)
        self.assertTrue(cards)
        picked = []
        page.library.card_picked.connect(picked.append)
        cards[0].clicked.emit(cards[0].card["id"])
        self.assertEqual(picked, [cards[0].card["id"]])
        self.assertIn("×", cards[0].toolTip())

    def test_drag_drop_inserts_card(self):
        from qt.studio import CARD_MIME
        page, _ = self.make_studio()
        card = self.card(page, "preset:classic:e1")
        n0 = len(page.controller.elements())
        mime = QMimeData()
        mime.setData(CARD_MIME, card["id"].encode("utf-8"))
        event = QDropEvent(QPointF(200, 160), Qt.DropAction.CopyAction, mime,
                           Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        page.canvas.dropEvent(event)
        self.app.processEvents()
        self.assertEqual(len(page.controller.elements()), n0 + 1)
        self.assertTrue(page.controller.selection)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioDockTests(StudioCase):
    def test_dock_panels_and_visibility(self):
        page, _ = self.make_studio()
        self.assertFalse(page.dock.isHidden())
        self.assertTrue(page.dock_btn.isChecked())
        self.assertFalse(page.props_panel.isHidden())
        self.assertFalse(page.layers_panel.isHidden())
        # 没有胶囊：只有两个带标题栏的面板
        self.assertFalse(hasattr(page, "dock_tabs"))
        self.assertFalse(hasattr(page, "lib_tabs"))
        self.assertEqual([h.text() for h in page._dock_heads.values()], ["图层", "属性"])
        # 每个面板可以单独折叠 / 展开
        page.toggle_panel("layers")
        self.assertTrue(page.layers_panel.isHidden())
        self.assertFalse(page.props_panel.isHidden())
        self.assertEqual(page.controller.ui_prefs()["dock_folded"], ["layers"])
        page.toggle_panel("layers")
        self.assertFalse(page.layers_panel.isHidden())
        # 整体收起 / 展开
        page.dock_btn.setChecked(False)
        page._toggle_dock()
        self.assertTrue(page.dock.isHidden())
        self.assertTrue(page.dock_rail.isVisible())
        self.assertTrue(page.controller.ui_prefs()["dock_collapsed"])
        emitted = []
        page.config_changed.connect(emitted.append)
        page._save_timer.stop()
        page._emit_config()
        self.assertTrue(emitted)
        self.assertTrue(emitted[0]["ui"]["dock_collapsed"])
        # 重新打开
        page.dock_btn.setChecked(True)
        page._toggle_dock()
        self.assertFalse(page.dock.isHidden())
        self.assertTrue(page.dock_rail.isHidden())
        # 竖条上的图标也能展开
        page.dock_btn.setChecked(False)
        page._toggle_dock()
        page.dock_expand_btn.click()
        self.assertFalse(page.dock.isHidden())
        self.assertTrue(page.dock_rail.isHidden())
        self.assertTrue(page.dock_btn.isChecked())

    def test_dock_collapsed_restored_from_config(self):
        from qt.studio import StudioPage
        from qt.theme import build_theme
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        base = __import__("studio_editor", fromlist=["EditorController"]).EditorController(
            None, app_cfg=base_cfg(), last_msgs={}).to_config()
        base["ui"]["dock_collapsed"] = True
        base["ui"]["right_w"] = 420
        ctl = FakeCtl()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            page = StudioPage(theme, ctl, studio_cfg=base, app_cfg=base_cfg())
        page.resize(1200, 800)
        page.show()
        self.app.processEvents()
        self.assertTrue(page.dock.isHidden())
        self.assertTrue(page.dock_rail.isVisible())
        self.assertFalse(page.dock_btn.isChecked())
        page.deleteLater()

    def test_layers_show_display_names_not_ids(self):
        page, _ = self.make_studio()
        self.add_elements(page, 2)
        page.layers_panel.refresh()
        texts = [page.layers_panel.list.item(i).text()
                 for i in range(page.layers_panel.list.count())]
        self.assertTrue(texts)
        import studio_model
        labels = {str(v.get("label")) for v in studio_model.classic_panels().values()}
        ids = {e["id"] for e in page.controller.elements()}
        for text in texts:
            self.assertTrue(text)
            self.assertNotIn("{", text)
            self.assertFalse(any(i == text or text.startswith(i + " ") or f"· {i}" in text
                                 for i in ids), text)
        self.assertTrue(any(any(label and label in text for label in labels) for text in texts))
        # 选中行高亮
        page.controller.select([page.controller.elements()[0]["id"]])
        page.layers_panel.refresh()
        selected = [page.layers_panel.list.item(i) for i in range(page.layers_panel.list.count())
                    if page.layers_panel.list.item(i).isSelected()]
        self.assertEqual(len(selected), 1)

    def test_props_has_no_long_empty_hint(self):
        page, _ = self.make_studio()
        page.props_panel.refresh(None)
        texts = [w.text() for w in page.props_panel.findChildren(QLabel)]
        self.assertNotIn("选中画布上的元素后，在这里改属性。", texts)

    def test_dock_width_saved(self):
        page, _ = self.make_studio()
        page.split.setSizes([680, 420])
        self.app.processEvents()
        actual = page.split.sizes()[1]
        page._on_split_moved(680, 0)
        prefs = page.controller.ui_prefs()
        self.assertAlmostEqual(prefs["right_w"], actual, delta=2)
        self.assertGreaterEqual(page.split.handleWidth(), 6)

    def test_dock_width_restored_on_reopen(self):
        """缺：right_w 写进 config，但 StudioPage 构造时固定 setSizes([800,300])，重开不恢复宽度。"""
        from qt.studio import StudioPage
        from qt.theme import build_theme
        page, _ = self.make_studio()
        page.split.setSizes([680, 420])
        self.app.processEvents()
        page._on_split_moved(680, 0)
        cfg = page.controller.to_config()
        theme = build_theme(False, 1.0)
        self.use_theme(theme)
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            page2 = StudioPage(theme, FakeCtl(), studio_cfg=cfg, app_cfg=base_cfg())
        page2.resize(1280, 820)
        page2.show()
        self.app.processEvents()
        self.assertAlmostEqual(page2.split.sizes()[1], page.split.sizes()[1], delta=8)
        page2.deleteLater()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioCanvasTests(StudioCase):
    def test_snap_to_other_element_and_alt_disables(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        self.assertTrue(lid)
        self.assertTrue(c.set_active_layout(lid))
        a = c.insert_card("preset:classic:e1", 20, 20)[0]
        b = c.insert_card("preset:classic:e1", 300, 20)[0]
        ea = c.get(a)
        eb = c.get(b)
        self.assertEqual((ea["x"], ea["y"]), (20, 20))
        c.select([a])
        # 抓住元素中心，把它的右边缘拖到 b 的左边缘附近（差 3px）
        c.begin_drag(ea["x"] + ea["w"] / 2, ea["y"] + ea["h"] / 2)
        want_x = eb["x"] - ea["w"] + 3
        c.update_drag(want_x + ea["w"] / 2, ea["y"] + ea["h"] / 2)
        self.assertEqual(c.get(a)["x"], eb["x"] - ea["w"], "应吸附到另一个元素的左边缘")
        self.assertTrue(c.drag_guides)
        c.end_drag()
        # Alt 临时关闭吸附：同样操作保留 3px 差（网格 2px 会有 1px 修正，允差 2）
        c.set_geometry(a, x=20, y=20)
        c.begin_drag(20 + ea["w"] / 2, 20 + ea["h"] / 2)
        c.update_drag(want_x + ea["w"] / 2, 20 + ea["h"] / 2, alt=True)
        self.assertLessEqual(abs(c.get(a)["x"] - want_x), 2)
        c.end_drag()
        c.set_geometry(a, x=20, y=20)
        # 关掉吸附也不贴边
        c.set_snap(False)
        c.begin_drag(20 + ea["w"] / 2, 20 + ea["h"] / 2)
        c.update_drag(want_x + ea["w"] / 2, 20 + ea["h"] / 2)
        self.assertLessEqual(abs(c.get(a)["x"] - want_x), 2)
        c.end_drag()

    def test_group_ungroup_undo_redo(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        a = c.insert_card("preset:classic:e1", 20, 20)[0]
        b = c.insert_card("preset:classic:e1", 260, 20)[0]
        c.select([a, b])
        gid = c.group_selected()
        self.assertTrue(gid)
        self.assertEqual(c.get(a)["group"], gid)
        self.assertEqual(c.get(b)["group"], gid)
        self.assertTrue(c.ungroup_selected())
        self.assertIsNone(c.get(a)["group"])
        # 撤销 / 重做
        self.assertTrue(c.undo())
        self.assertEqual(c.get(a)["group"], gid)
        self.assertTrue(c.redo())
        self.assertIsNone(c.get(a)["group"])

    def test_align_and_distribute(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        ids = [c.insert_card("preset:classic:e1", 20 + i * 230, 20 + i * 90)[0] for i in range(3)]
        c.select(ids)
        self.assertTrue(c.align("left"))
        self.assertEqual({c.get(i)["x"] for i in ids}, {20})
        self.assertTrue(c.align("top"))
        self.assertEqual({c.get(i)["y"] for i in ids}, {20})
        # 水平分布：x 间距相等
        c.set_geometry(ids[1], x=140)
        c.set_geometry(ids[2], x=400)
        c.select(ids)
        self.assertTrue(c.distribute("h"))
        xs = sorted(c.get(i)["x"] for i in ids)
        self.assertAlmostEqual(xs[1] - xs[0], xs[2] - xs[1], delta=3)

    def test_keyboard_shortcuts(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        eid = c.insert_card("preset:classic:e1", 40, 40)[0]
        c.select([eid])
        canvas = page.canvas
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(c.get(eid)["x"], 41)
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.ShiftModifier))
        self.assertEqual(c.get(eid)["x"], 51)
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier))
        self.assertNotEqual(c.get(eid)["x"], 51)
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier))
        self.assertEqual(c.get(eid)["x"], 51)
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier))
        self.assertEqual(len(c.elements()), 2)
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(len(c.elements()), 1)

    def test_escape_exits_group_and_clears_selection(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        a = c.insert_card("preset:classic:e1", 20, 20)[0]
        b = c.insert_card("preset:classic:e1", 260, 20)[0]
        c.select([a, b])
        gid = c.group_selected()
        c.select([a])
        c.enter_group(gid)
        self.assertEqual(c.isolated_group, gid)
        page.canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
        self.assertIsNone(c.isolated_group)
        self.assertEqual(c.selection, [])

    def test_select_all_and_zoom_and_pan(self):
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        c.insert_card("preset:classic:e1", 20, 20)
        c.insert_card("preset:classic:e1", 260, 20)
        canvas = page.canvas
        canvas.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier))
        self.assertEqual(len(c.selection), 2)

        class Wheel:
            def angleDelta(self):
                return QPoint(0, 120)

            def position(self):
                return QPointF(canvas.width() / 2, canvas.height() / 2)

        z0 = canvas.zoom
        canvas.wheelEvent(Wheel())
        self.assertGreater(canvas.zoom, z0)
        self.assertGreater(canvas._zoom, 0)

        from PySide6.QtGui import QMouseEvent
        center = QPointF(canvas.width() / 2, canvas.height() / 2)
        press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, center, center,
                            Qt.MouseButton.MiddleButton, Qt.MouseButton.MiddleButton,
                            Qt.KeyboardModifier.NoModifier)
        move = QMouseEvent(QMouseEvent.Type.MouseMove, center + QPointF(30, 20), center,
                           Qt.MouseButton.NoButton, Qt.MouseButton.MiddleButton,
                           Qt.KeyboardModifier.NoModifier)
        release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, center + QPointF(30, 20), center,
                              Qt.MouseButton.MiddleButton, Qt.MouseButton.NoButton,
                              Qt.KeyboardModifier.NoModifier)
        before = QPointF(canvas._offset)
        canvas.mousePressEvent(press)
        canvas.mouseMoveEvent(move)
        self.assertNotEqual(canvas._offset, before)
        canvas.mouseReleaseEvent(release)
        self.assertFalse(canvas._panning)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioLayoutTests(StudioCase):
    def test_new_duplicate_delete_layout(self):
        page, _ = self.make_studio()
        n0 = page.layout_box.count()
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("第二版", True)):
            page._new_layout()
        self.app.processEvents()
        self.assertEqual(page.layout_box.count(), n0 + 1)
        self.assertIn("第二版", [page.layout_box.itemText(i) for i in range(page.layout_box.count())])
        active = page.controller.active_layout_id
        page._dup_layout()
        self.app.processEvents()
        self.assertEqual(page.layout_box.count(), n0 + 2)
        with mock.patch("PySide6.QtWidgets.QMessageBox.question",
                        return_value=__import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.StandardButton.Yes):
            page._del_layout()
        self.app.processEvents()
        self.assertEqual(page.layout_box.count(), n0 + 1)
        self.assertNotEqual(page.controller.active_layout_id, active)

    def test_layout_box_switch_and_emit_config(self):
        page, _ = self.make_studio()
        with mock.patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("X", True)):
            page._new_layout()
        page.controller.set_ui_prefs(right_w=333)
        page.canvas.update()
        emitted = []
        page.config_changed.connect(emitted.append)
        page._save_timer.stop()
        page._emit_config()
        self.assertTrue(emitted)
        self.assertEqual(emitted[0]["ui"]["right_w"], 333)
        self.assertEqual(emitted[0]["active"], page.controller.active_layout_id)

    def test_toolbar_buttons(self):
        page, _ = self.make_studio()
        self.assertEqual(page.refresh_btn.icon_name, "refresh")
        self.assertEqual(page.refresh_btn.text(), "")
        self.assertIn("刷新数据", page.refresh_btn.toolTip())
        # 「推送并立即刷屏」已删除；推送旁只保留刷新图标
        self.assertFalse(hasattr(page, "push_now_btn"))
        self.assertFalse(hasattr(page, "popout_btn"))
        self.assertEqual(page.push_btn.text(), "推送")
        self.assertFalse(page.push_btn.isEnabled() is None)
        # 工具栏图标不再复用（对齐 / 停靠 / 重命名 / 吸附 各不相同）
        icons = [page.rename_btn.icon_name, page.snap_btn.icon_name,
                 page.align_btn.icon_name, page.dock_btn.icon_name]
        self.assertEqual(len(set(icons)), len(icons))
        for btn in (page.rename_btn, page.snap_btn, page.align_btn, page.dock_btn,
                    page.more_btn, page.refresh_btn):
            self.assertTrue(btn.toolTip(), btn.icon_name)
        # 刷新按钮走「重读数据后重画」
        calls = []
        page.request_render = lambda **kw: calls.append(kw)
        page.refresh_btn.click()
        self.assertEqual(calls[-1].get("refresh_data"), True)
        # 推送按钮只发信号，由主窗口统一 push_page()
        requested = []
        page.push_requested.connect(requested.append)
        page.push_btn.click()
        self.assertEqual(requested, [False])

    def test_more_menu_has_popout(self):
        page, _ = self.make_studio()
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page._show_more_menu()
        texts = [a.text() for a in RecordingMenu.last.actions() if not a.isSeparator()]
        self.assertIn("独立窗口", texts)
        RecordingMenu.last.deleteLater()
        got = []
        page.popout_requested.connect(lambda: got.append(True))
        page._open_popout()
        self.assertEqual(got, [True])

    def test_push_renders_in_background_and_emits_result(self):
        page, _ = self.make_studio()
        from qt.studio import Task
        calls = []
        before = time.perf_counter()
        with mock.patch("qt.studio.studio_editor.EditorController.render",
                        side_effect=lambda **kw: (time.sleep(0.3) or {"ok": False, "error": "x"})):
            page.render_for_push(False)
            elapsed = time.perf_counter() - before
        self.assertLess(elapsed, 0.12, "渲染不能在界面线程同步执行")
        # 任务被交给控制器（FakeCtl 不执行），且没有同步调用 render
        self.assertTrue(page._ctl.tasks)

    def test_context_menu_actions(self):
        page, _ = self.make_studio()
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page._show_context(QPoint(20, 20))
        texts = [a.text() for a in RecordingMenu.last.actions() if not a.isSeparator()]
        for label in ("复制", "粘贴", "删除", "置于顶层", "置于底层", "编组", "解组", "退出组编辑", "全选"):
            self.assertIn(label, texts)
        RecordingMenu.last.deleteLater()

    def test_canvas_double_click_group_enters_and_edit_requested(self):
        """bug：双击组只检查元素 type=="group"（实际分组是元素上的 group 字段），不会进入组编辑。"""
        page, _ = self.make_studio()
        c = page.controller
        lid = c.new_layout("测试", None)
        c.set_active_layout(lid)
        a = c.insert_card("preset:classic:e1", 20, 20)[0]
        b = c.insert_card("preset:classic:e1", 260, 20)[0]
        c.select([a, b])
        gid = c.group_selected()
        requested = []
        page.canvas.edit_requested.connect(lambda: requested.append(1))
        bb = c.selection_bbox()
        x, y = bb[0] + 2, bb[1] + 2
        pos = page.canvas.to_screen(x, y)
        from PySide6.QtGui import QMouseEvent
        ev = QMouseEvent(QMouseEvent.Type.MouseButtonDblClick, pos, pos, Qt.MouseButton.LeftButton,
                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
        page.canvas.mouseDoubleClickEvent(ev)
        self.assertEqual(c.isolated_group, gid)
        self.assertEqual(requested, [1])


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioPropsTests(StudioCase):
    def test_prop_panel_all_control_types(self):
        page, _ = self.make_studio()
        c = page.controller
        ids = c.insert_card("builtin_ring_stat", 40, 40)
        self.assertTrue(ids)
        eid = ids[0]
        page.props_panel.refresh(eid)
        self.app.processEvents()
        self.assertTrue(page.props_panel.findChildren(QSpinBox))
        self.assertTrue(page.props_panel.findChildren(QLineEdit))
        self.assertTrue(page.props_panel.findChildren(QComboBox))
        self.assertTrue(page.props_panel.findChildren(QCheckBox))
        # 名称 / XYWH / 隐藏 / 锁定
        from PySide6.QtWidgets import QLabel
        texts = [w.text() for w in page.props_panel.findChildren(QLabel)]
        self.assertTrue(any("名称" in t for t in texts))
        self.assertTrue(any("位置" in t for t in texts))
        self.assertTrue(any("类型" in t for t in texts))
        prefixes = {b.prefix().strip() for b in page.props_panel.findChildren(QSpinBox)}
        self.assertTrue({"X", "Y", "宽", "高"} <= prefixes, prefixes)
        checks = [c.text() for c in page.props_panel.findChildren(QCheckBox)]
        self.assertIn("隐藏", checks)
        self.assertIn("锁定", checks)

    def test_prop_edit_updates_controller_and_emits(self):
        page, _ = self.make_studio()
        c = page.controller
        eid = c.insert_card("builtin_ring_stat", 40, 40)[0]
        page.props_panel.refresh(eid)
        self.app.processEvents()
        boxes = page.props_panel.findChildren(QSpinBox)
        xbox = next(b for b in boxes if b.prefix().strip() == "X")
        xbox.setValue(123)
        self.app.processEvents()
        self.assertEqual(c.get(eid)["x"], 123)

    def test_image_field_and_field_picker(self):
        from PySide6.QtWidgets import QWidget
        page, _ = self.make_studio()
        row = page.props_panel._build_field(
            {"key": "src", "label": "图片", "kind": "image"}, "")
        self.assertIsNotNone(row)
        self.assertTrue(row.findChildren(QLineEdit))
        row2 = page.props_panel._build_field(
            {"key": "field", "label": "字段", "kind": "field"}, "")
        self.assertIsNotNone(row2)
        self.assertTrue(row2.findChildren(QLineEdit))
        # 字段选择菜单
        edit = row2.findChildren(QLineEdit)[0]
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page.props_panel._pick_field(edit, "field")
        self.assertTrue(RecordingMenu.last.actions())
        RecordingMenu.last.deleteLater()

    def test_props_empty_state(self):
        page, _ = self.make_studio()
        page.props_panel.refresh(None)
        self.assertFalse(hasattr(page.props_panel, "empty"))
        texts = [w.text() for w in page.props_panel.scroll.body.findChildren(QLabel)]
        self.assertFalse(any("选中画布" in t for t in texts))


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioMainWindowTests(QtCase):
    def test_lazy_load_and_sidebar_switch(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
            self.app.processEvents()
        self.assertIsNotNone(win._studio_page)
        self.assertEqual(win.sidebar.title_label.text(), "画布工坊")
        self.assertIs(win.sidebar._content, win._studio_page.sidebar)
        self.assertFalse(win._studio_page.push_btn.isEnabled())
        # 回预览恢复
        win._on_data_tab("preview")
        self.assertEqual(win.sidebar.title_label.text(), "墨水屏副屏")
        self.assertIs(win.sidebar._content, win._left_panel)

    def test_studio_push_result_sends_frames_and_page(self):
        from qt.studio import StudioPage
        win, ctl, path, _ = self.make_window()
        worker = __import__("test_qt_feature_parity", fromlist=["FakeWorker"]).FakeWorker()
        ctl.session.worker = worker
        ctl.session.link_info = ("serial", "v2")
        with mock.patch.object(StudioPage, "request_render", lambda self, **kw: None), \
                mock.patch.object(StudioPage, "request_card_preview", lambda self, c, w: None):
            win._on_data_tab("studio")
            self.app.processEvents()
        res = {"payload": b"f1", "fits_32k": True, "size_bytes": 1234,
               "image": None, "status_text": "OK", "frames": [b"f1"]}
        win._on_studio_push_ready(res, True)
        tag, msg, timeout = worker.commands[-1]
        self.assertEqual(tag, "studio")
        self.assertEqual(msg[0], b"f1")
        self.assertTrue(win._todo_busy)
        self.assertEqual(win.page_status.text().count("推送画布"), 1)
        win._on_cmd("studio", {"ok": True})
        self.assertFalse(win._todo_busy)
        self.assertFalse(win._studio_dirty)
        self.assertTrue(win._refreshing)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioMissingFeatureTests(StudioCase):
    def test_layout_rename_entry(self):
        """缺：Tk 布局菜单有「重命名布局…」，Qt 工具栏只有新建/复制/删除。"""
        page, _ = self.make_studio()
        self.assertTrue(hasattr(page, "_rename_layout") or hasattr(page, "rename_btn"))

    def test_save_selection_as_component(self):
        """缺：Tk 属性面板常驻「存为组件」并写进组件库；Qt 没有入口（editor.end_component_edit 未接 UI）。"""
        page, _ = self.make_studio()
        eid = page.controller.insert_card("preset:classic:e1", 20, 20)[0]
        page.controller.select([eid])
        page.props_panel.refresh(eid)
        self.assertTrue(hasattr(page, "on_save_card") or hasattr(page.props_panel, "save_card_btn"))

    def test_component_edit_mode(self):
        """缺：独立组件编辑模式（进入组件、编辑画布、保存回组件库）。"""
        page, _ = self.make_studio()
        self.assertTrue(hasattr(page, "edit_component") or hasattr(page, "component_edit_bar"))

    def test_dither_property_editor(self):
        """缺：属性面板 dither 类型直接 return None，Tk 有逐项抖动参数编辑器。"""
        page, _ = self.make_studio()
        row = page.props_panel._build_field(
            {"key": "dither", "label": "抖动", "kind": "dither",
             "options": [("none", "无"), ("floyd", "Floyd-Steinberg")]}, "none")
        self.assertIsNotNone(row)

    def test_alignment_actions_in_context_menu(self):
        """缺：右键菜单没有对齐 / 分布；Tk 有 6 个对齐 + 2 个分布。"""
        page, _ = self.make_studio()
        with mock.patch("qt.studio.QMenu", RecordingMenu):
            page._show_context(QPoint(20, 20))
        texts = [a.text() for a in RecordingMenu.last.actions()]
        self.assertIn("左对齐", texts)

    def test_dock_folded_persisted(self):
        page, _ = self.make_studio()
        page.toggle_panel("props")
        page._save_timer.stop()
        page._emit_config()
        self.assertEqual(page.controller.ui_prefs().get("dock_folded"), ["props"])

    def test_grid_step_setting(self):
        """缺：Tk 布局菜单可选吸附网格 1/2/4/8px，Qt 只有开关。"""
        page, _ = self.make_studio()
        self.assertTrue(hasattr(page, "grid_box") or hasattr(page, "grid_menu"))

    def test_no_save_or_apply_button(self):
        """设计规范「没有保存和应用按钮」；Qt 工具栏保留了「应用」按钮。"""
        page, _ = self.make_studio()
        self.assertFalse(hasattr(page, "apply_btn") and page.apply_btn.isVisible())

    def test_refresh_tooltip_says_refresh_data(self):
        """设计规范 / 改动清单：刷新图标悬停提示「刷新数据」；Qt 写「重读实时数据并重画」。"""
        page, _ = self.make_studio()
        self.assertIn("刷新数据", page.refresh_btn.toolTip())

    def test_each_dock_panel_can_fold_independently(self):
        """缺：Tk 停靠区每个面板有独立折叠状态（ui.dock_folded）；Qt 属性/图层是胶囊切换，不记折叠。"""
        page, _ = self.make_studio()
        self.assertTrue(hasattr(page, "toggle_panel"))


if __name__ == "__main__":
    unittest.main()
