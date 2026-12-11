"""侧栏图标轨跟随模式 / SidebarShell 通用化 / 新图标。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(HOST))
if str(TESTS) not in sys.path:
    sys.path.insert(0, str(TESTS))
os.environ.setdefault("EPAPER_QT", "1")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import test_qt_feature_parity as parity  # noqa: E402

NEW_ICONS = ("models", "quota", "tools", "projects", "sessions", "devices", "trend",
             "layout", "library", "layers", "props", "undo", "redo", "push")


@unittest.skipUnless(parity.HAS_QT, "PySide6 未安装")
class SidebarShellTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = parity.ensure_app()

    def test_right_side_collapse_button_first(self):
        from qt.theme import build_theme
        from qt.widgets import SidebarShell
        theme = build_theme(dark=False, scale=1.0)
        shell = SidebarShell(theme, title="x", side="right", shortcut_hint="Ctrl+Shift+B")
        lay = shell._head.layout()
        self.assertIs(lay.itemAt(0).widget(), shell.collapse_btn)
        self.assertIn("收起右侧栏", shell.collapse_btn.toolTip())
        shell.set_collapsed(True)
        self.assertIn("展开右侧栏", shell.expand_btn.toolTip())
        self.assertIn("Ctrl+Shift+B", shell.expand_btn.toolTip())
        left = SidebarShell(theme, title="x")
        self.assertIs(left._head.layout().itemAt(1).widget(), left.collapse_btn)
        self.assertEqual(left.collapse_btn.toolTip(), "收起左侧栏 · Ctrl+B")

    def test_rail_set_replaces_buttons(self):
        from PySide6.QtWidgets import QToolButton
        from qt.theme import build_theme
        from qt.widgets import SidebarShell
        shell = SidebarShell(build_theme(dark=False, scale=1.0))
        shell.rail_set([("a", "dash", "A"), ("b", "todo", "B")])
        shell.rail_select("a")
        self.assertEqual(shell.rail_keys(), ["a", "b"])
        shell.rail_set([("c", "log", "C")])
        self.app.sendPostedEvents(None, 0)
        self.assertEqual(shell.rail_keys(), ["c"])
        btns = [b for b in shell._rail.findChildren(QToolButton)]
        self.assertEqual(len(btns), 2)          # 展开按钮 + c
        shell.rail_add("d", "log", "D")
        self.assertEqual(shell.rail_keys(), ["c", "d"])
        w = QToolButton()
        shell.add_head_widget(w)
        self.assertGreaterEqual(shell._head.layout().indexOf(w), 0)

    def test_new_icons_render_in_both_themes(self):
        from qt.theme import build_theme
        for dark in (False, True):
            theme = build_theme(dark=dark, scale=1.0)
            for name in NEW_ICONS:
                icon = theme.icon(name, 20)
                self.assertFalse(icon.isNull(), f"{name} dark={dark}")
                self.assertFalse(icon.pixmap(20, 20).toImage().isNull())


@unittest.skipUnless(parity.HAS_QT, "PySide6 未安装")
class RailModeTests(parity.QtCase):
    def test_rail_follows_mode(self):
        win, *_ = self.make_window()
        self.assertEqual(win.sidebar.rail_keys(), ["auto", "dash", "weather", "todo", "studio"])
        win._on_data_tab("detail")
        keys = win.sidebar.rail_keys()
        self.assertEqual(keys, win._detail_visible_ids())
        self.assertTrue(keys)
        win._on_data_tab("studio")
        self.assertEqual(win.sidebar.rail_keys(), ["undo", "redo", "layout", "library", "push"])
        win._on_data_tab("preview")
        self.assertEqual(win.sidebar.rail_keys(), ["auto", "dash", "weather", "todo", "studio"])

    def test_detail_rail_click_does_not_expand(self):
        win, *_ = self.make_window()
        win._on_data_tab("detail")
        win._toggle_sidebar(True)
        self.assertTrue(win.sidebar.collapsed)
        key = win.sidebar.rail_keys()[-1]
        win.sidebar.rail_clicked.emit(key)
        self.assertTrue(win.sidebar.collapsed)
        self.assertEqual(win.detail_nav._current, key)
        self.assertEqual(win.sidebar._rail_selected, key)

    def test_detail_rail_tracks_hidden_sections(self):
        win, *_ = self.make_window()
        win._on_data_tab("detail")
        win._on_detail_layout(list(win._detail_order), ["quota"])
        self.assertNotIn("quota", win.sidebar.rail_keys())
        self.assertEqual(win.sidebar.rail_keys(), win._detail_visible_ids())

    def test_preview_selection_not_overwritten_in_detail(self):
        win, *_ = self.make_window()
        win._on_data_tab("detail")
        sel = win.sidebar._rail_selected
        win._sync_tiles()
        self.assertEqual(win.sidebar._rail_selected, sel)
        self.assertNotEqual(sel, win._page)

    def test_studio_rail_actions(self):
        win, *_ = self.make_window()
        win._on_data_tab("studio")
        page = win._studio_page
        if page is None:
            self.skipTest("画布工坊未加载")
        calls = []
        page._undo = lambda: calls.append("undo")
        page._redo = lambda: calls.append("redo")
        pushes = []
        page.push_requested.connect(lambda r: pushes.append(r))
        win._toggle_sidebar(True)
        for k in ("undo", "redo", "push"):
            win.sidebar.rail_clicked.emit(k)
        self.assertEqual(calls, ["undo", "redo"])
        self.assertEqual(pushes, [False])
        self.assertTrue(win.sidebar.collapsed)
        win.sidebar.rail_clicked.emit("library")
        self.assertFalse(win.sidebar.collapsed)

    def test_toggle_dock_hotkey_safe(self):
        win, *_ = self.make_window()
        win._toggle_studio_dock_hotkey()        # 非画布模式：什么也不做
        win._on_data_tab("studio")
        win._toggle_studio_dock_hotkey()        # 方法缺失也不崩


if __name__ == "__main__":
    unittest.main()
