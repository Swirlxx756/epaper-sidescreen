"""画布工坊外壳：右侧停靠区（SidebarShell）、折叠表头、工具栏进左侧栏、画布底色。"""
from __future__ import annotations

import copy
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS.parent))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))

from test_qt_studio_parity import HAS_QT, StudioCase  # noqa: E402
from test_qt_feature_parity import QtCase  # noqa: E402

if HAS_QT:
    from PySide6.QtGui import QColor, QImage
    from PySide6.QtWidgets import QWidget


def _is_inside(w, root) -> bool:
    while w is not None:
        if w is root:
            return True
        w = w.parentWidget()
    return False


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioShellTests(StudioCase):
    def test_dock_is_right_sidebar_shell(self):
        from qt.widgets import SidebarShell
        page, _ = self.make_studio()
        self.assertIsInstance(page.dock, SidebarShell)
        self.assertEqual(page.dock.side, "right")
        self.assertEqual(page.dock.objectName(), "Sidebar")
        self.assertEqual(page.dock.rail_keys(), ["layers", "props"])
        self.assertFalse(hasattr(page, "dock_btn"))
        self.assertFalse(hasattr(page, "dock_rail"))

    def test_collapse_expand_and_prefs(self):
        page, _ = self.make_studio()
        page.dock.collapse_btn.click()
        self.app.processEvents()
        self.assertTrue(page.dock.collapsed)
        self.assertEqual(page.dock.width(), 44)
        self.assertTrue(page.controller.ui_prefs()["dock_collapsed"])
        self.assertFalse(page.split.handle(1).isEnabled())
        page.toggle_dock()
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertGreaterEqual(page.dock.width(), 240)
        self.assertFalse(page.controller.ui_prefs()["dock_collapsed"])
        page._toggle_dock()
        self.assertTrue(page.dock.collapsed)
        page._expand_dock()
        self.assertFalse(page.dock.collapsed)

    def test_window_resize_keeps_dock_width(self):
        page, _ = self.make_studio()
        w0 = page.dock.width()
        page.resize(1500, 820)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(page.dock.width(), w0)
        page.toggle_dock()
        page.resize(1100, 820)
        self.app.processEvents()
        self.app.processEvents()
        self.assertEqual(page.dock.width(), 44)

    def test_folding_both_keeps_dock_open(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        page.toggle_panel("props")
        self.assertFalse(page.dock.collapsed)
        self.assertFalse(page.controller.ui_prefs().get("dock_collapsed"))
        self.assertEqual(page._dock_folded(), ["layers", "props"])
        # 收起再展开：保持两块折叠的状态，不擅自展开
        page.toggle_dock()
        page.toggle_dock()
        self.assertFalse(page.dock.collapsed)
        self.assertEqual(page._dock_folded(), ["layers", "props"])

    def test_headers_packed_at_top(self):
        page, _ = self.make_studio()
        page.toggle_panel("layers")
        self.app.processEvents()
        hl, hp = page._dock_heads["layers"], page._dock_heads["props"]
        self.assertLess(hl.geometry().y(), 40)
        self.assertLess(hp.geometry().y() - hl.geometry().bottom(), 20)
        # 两块都折叠（直接套用，不触发自动收起）：表头仍贴顶
        page._apply_dock_folded(["layers", "props"], save=False)
        self.app.processEvents()
        self.assertLess(hp.geometry().y() - hl.geometry().bottom(), 20)

    def test_rail_click_expands_and_unfolds(self):
        page, _ = self.make_studio()
        page.toggle_panel("props")
        page.toggle_panel("layers")
        page.set_dock_collapsed(True)
        page.dock.rail_clicked.emit("props")
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertFalse(page.props_panel.isHidden())
        self.assertTrue(page.layers_panel.isHidden())
        self.assertEqual(page._dock_folded(), ["layers"])

    def test_toolbar_lives_in_sidebar(self):
        page, _ = self.make_studio()
        self.assertFalse(hasattr(page, "toolbar"))
        for name in ("layout_box", "layout_menu_btn", "undo_btn", "redo_btn",
                     "snap_btn", "grid_box", "zoom_box", "align_btn", "sample"):
            self.assertTrue(_is_inside(getattr(page, name), page.sidebar), name)
        self.assertTrue(_is_inside(page.library, page.sidebar))
        for name in ("refresh_btn", "push_btn", "more_btn"):   # 推送一组在画布底部状态栏
            self.assertTrue(_is_inside(getattr(page, name), page.status_bar), name)
        self.assertEqual(page.undo_btn.icon_name, "undo")
        self.assertEqual(page.redo_btn.icon_name, "redo")

    def test_sidebar_rows_fit_320_and_260(self):
        page, _ = self.make_studio()
        for w in (320, 260):
            page.sidebar.setParent(None)
            page.sidebar.resize(w, 700)
            page.sidebar.show()
            self.app.processEvents()
            for name in ("layout_box", "layout_menu_btn", "align_btn", "zoom_box", "sample"):
                btn = getattr(page, name)
                r = btn.mapTo(page.sidebar, btn.rect().topRight())
                self.assertLessEqual(r.x(), w, (w, name))
                self.assertGreater(btn.width(), 20)
            page.sidebar.hide()

    def test_edit_mode_hides_tools(self):
        page, _ = self.make_studio()
        page.sidebar.show()
        page.edit_component(None)
        self.assertTrue(page.layout_section.isHidden())
        self.assertTrue(page.component_edit_bar.isVisible())

    def test_canvas_background_matches_page(self):
        for dark in (False, True):
            page, theme = self.make_studio(dark=dark)
            img = QImage(page.canvas.size(), QImage.Format.Format_ARGB32)
            page.canvas.render(img)
            px = QColor(img.pixel(2, 2))
            self.assertEqual(px.name(), QColor(theme.color("bg")).name())
            self.assertNotEqual(px.name(), QColor(theme.color("stage")).name())


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class WindowLevelDockTests(QtCase):
    """右侧 dock 挂在主窗口 / 独立窗口层级：整窗高度，标题行与左侧栏对齐。"""

    def _studio(self):
        win, ctl, _path, _root = self.make_window()
        win.show()
        win._on_data_tab("studio")
        self.app.processEvents()
        self.app.processEvents()
        return win, win._studio_page

    def test_dock_hosted_at_window_level_and_only_in_studio(self):
        win, page = self._studio()
        dock = page.dock
        self.assertIs(dock.parentWidget(), win.win_split)
        self.assertFalse(_is_inside(dock, win.stack))
        self.assertTrue(dock.isVisible())
        for tab in ("preview", "detail", "studio", "detail", "preview", "studio"):
            win._on_data_tab(tab)
            self.app.processEvents()
            self.assertEqual(dock.isVisible(), tab == "studio", tab)
            self.assertIs(dock.parentWidget(), win.win_split)
            self.assertFalse(dock.isWindow())

    def test_title_rows_aligned_and_full_height(self):
        win, page = self._studio()
        left, right = win.sidebar, page.dock
        self.assertEqual(left.title_label.mapToGlobal(left.title_label.rect().topLeft()).y(),
                         right.title_label.mapToGlobal(right.title_label.rect().topLeft()).y())
        self.assertEqual(left.title_label.height(), right.title_label.height())
        self.assertEqual(right.height(), left.height())
        self.assertEqual(right.mapToGlobal(right.rect().topLeft()).y(),
                         left.mapToGlobal(left.rect().topLeft()).y())

    def test_collapse_expand_and_drag_persist(self):
        win, page = self._studio()
        sp = win.win_split
        page.set_dock_collapsed(True)
        self.app.processEvents()
        self.assertEqual(page.dock.width(), 44)
        self.assertFalse(sp.handle(1).isEnabled())
        self.assertEqual(page.dock.mapToGlobal(page.dock.rect().topRight()).x() + 1,
                         win.mapToGlobal(win.rect().topRight()).x() + 1)
        page.toggle_dock()
        self.app.processEvents()
        self.assertTrue(sp.handle(1).isEnabled())
        total = sum(sp.sizes())
        for want in (300, 400, 260):
            sp.moveSplitter(total - want, 1)
            self.app.processEvents()
            self.assertAlmostEqual(page.dock.width(), want, delta=8)
            self.assertAlmostEqual(page.controller.ui_prefs()["right_w"], want, delta=8)

    def test_narrow_window_auto_collapses_dock_without_saving(self):
        win, page = self._studio()
        win.resize(1000, 800)
        self.app.processEvents()
        win._toggle_sidebar(False)           # 窄窗里手动展开左侧栏：画布不足 420 -> 右 dock 自动收
        self.app.processEvents()
        self.assertTrue(page.dock.collapsed)
        self.assertFalse(page.controller.ui_prefs().get("dock_collapsed"))
        win.resize(1420, 900)
        self.app.processEvents()
        self.assertFalse(page.dock.collapsed)
        self.assertGreaterEqual(page.dock.width(), 240)

    def test_popout_has_dock_as_third_splitter_child(self):
        win, ctl, _p, _r = self.make_window()
        win.open_studio_popout()
        pop = win._studio_popout
        self.addCleanup(pop.close)
        self.app.processEvents()
        sp = pop.split
        self.assertEqual(sp.count(), 3)
        self.assertIs(sp.widget(0), pop.page.sidebar)
        self.assertIs(sp.widget(1), pop.page)
        self.assertIs(sp.widget(2), pop.page.dock)
        pop.page.toggle_dock()
        self.app.processEvents()
        self.assertEqual(pop.page.dock.width(), 44)
        pop.page.toggle_dock()
        self.app.processEvents()
        self.assertGreaterEqual(pop.page.dock.width(), 240)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioShellRegressionTests(StudioCase):
    def test_dock_can_be_dragged_repeatedly(self):
        page, _ = self.make_studio()
        page.resize(1400, 820)
        self.app.processEvents()
        self.app.processEvents()
        total = sum(page.split.sizes())
        for want in (300, 380, 260):
            page.split.moveSplitter(total - want, 1)
            self.app.processEvents()
            self.assertAlmostEqual(page.dock.width(), want, delta=8)
        self.assertGreater(page.dock.maximumWidth(), page.dock.minimumWidth())

    def test_sync_config_keeps_own_ui_prefs_and_edit(self):
        import copy
        page, _ = self.make_studio()
        page.sidebar.show()
        before = page.controller.ui_prefs()
        other = copy.deepcopy(page.controller.to_config())
        other.setdefault("ui", {})
        other["ui"] = dict(other["ui"], dock_collapsed=True, dock_folded=["props"], right_w=500)
        lays = other.get("layouts") or {}
        for lay in lays.values():
            if isinstance(lay, dict):
                lay["name"] = "别处改的名字"
        page.edit_component(None)
        page.sync_config(other)
        self.assertEqual(page.controller.ui_prefs().get("dock_folded"), before.get("dock_folded"))
        self.assertEqual(page.controller.ui_prefs().get("dock_collapsed"), before.get("dock_collapsed"))
        self.assertTrue(page.controller.editing_component)
        self.assertTrue(page.layout_section.isHidden())
        self.assertTrue(page.component_edit_bar.isVisible())
        page.on_cancel_component()           # 同步后仍能正常退出编辑（之前 _comp_saved=None 会 TypeError）
        self.assertFalse(page.controller.editing_component)
        self.assertFalse(page.layout_section.isHidden())
        self.assertFalse(page.component_edit_bar.isVisible())
        self.assertFalse(page.controller.can_undo() if hasattr(page.controller, "can_undo") else page.controller._undo)

    def test_expand_with_both_folded_keeps_folds(self):
        page, _ = self.make_studio()
        page._apply_dock_folded(["layers", "props"])
        page.set_dock_collapsed(True)
        page.set_dock_collapsed(False)
        self.assertEqual(page._dock_folded(), ["layers", "props"])


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class StudioSyncRegressionTests(StudioCase):
    def test_sync_keeps_component_undo_stack(self):
        import copy
        page, _ = self.make_studio()
        ctl = page.controller
        page.edit_component(None)
        ctl._undo.append({"marker": 1})
        other = copy.deepcopy(ctl.to_config())
        for lay in (other.get("layouts") or {}).values():
            if isinstance(lay, dict):
                lay["name"] = "别处改的名字"
        page.sync_config(other)
        self.assertTrue(ctl.editing_component)
        self.assertEqual(ctl._undo, [{"marker": 1}])


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class PopoutUiPrefsTests(QtCase):
    def test_popout_does_not_overwrite_main_dock_prefs(self):
        win, ctl, _path, _root = self.make_window()
        win.show()
        win._on_data_tab("studio")
        self.app.processEvents()
        main_ui = win._studio_page.controller.ui_prefs()
        cfg = copy.deepcopy(win._studio_page.controller.to_config())
        cfg["ui"] = dict(cfg.get("ui") or {}, dock_collapsed=True, right_w=500)
        win._on_popout_config(cfg)
        saved = (win._session.studio_cfg or {}).get("ui") or {}
        self.assertEqual(bool(saved.get("dock_collapsed")), bool(main_ui.get("dock_collapsed")))
        self.assertNotEqual(saved.get("right_w"), 500)
