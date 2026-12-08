"""左侧栏部件（host/sidebar_nav.py）测试：IconButton / NavTile / TileAccordion / SidebarShell。真 Tk，不可用时跳过。"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sidebar_nav  # noqa: E402

COLORS = {"bg": "#f3f3f3", "fg": "#1b1b1b", "field": "#ffffff", "sel": "#dbe9f7", "muted": "#666666",
          "border": "#c8c8c8", "accent": "#0078d4"}
FONTS = {"title": ("Segoe UI", 10, "bold"), "sub": ("Segoe UI", 9), "icon": ("Segoe UI Symbol", 12)}


class _TkTest(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            self.tk = tkinter
            self.root = tkinter.Tk()
        except Exception as e:  # noqa: BLE001 - 没有显示环境时跳过
            self.skipTest(f"tkinter 不可用：{e}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)


class IconButtonTests(_TkTest):
    def test_invoke_runs_command_and_without_command_is_safe(self):
        calls = []
        btn = sidebar_nav.IconButton(self.root, "more", lambda: calls.append(1), colors=COLORS, size=28)
        self.assertEqual(btn.widget.winfo_class(), "Canvas")
        btn.invoke()
        btn.invoke()
        self.assertEqual(calls, [1, 1])
        btn.set_icon("menu")
        self.assertTrue(btn.widget.find_all())                        # 换图标后仍然画了东西
        empty = sidebar_nav.IconButton(self.root, "chevron_left", None, colors=COLORS)
        empty.invoke()                                                 # 没有命令：不报错
        self.assertEqual(empty.size, 28)


class TileAccordionTests(_TkTest):
    def setUp(self):
        super().setUp()
        self.selects: list[str] = []
        self.expands: list[str | None] = []
        self.acc = sidebar_nav.TileAccordion(self.root, colors=COLORS, fonts=FONTS)
        self.acc.frame.pack(fill="both", expand=True)
        self.acc.on_select = self.selects.append
        self.acc.on_expand = self.expands.append
        self.a = self.acc.add_tile("a", "自动", "⚙", "离线 10 分钟切天气")
        self.b = self.acc.add_tile("b", "仪表盘", "▤", "今日 · 占比")
        self.c = self.acc.add_tile("c", "分隔", "≡", selectable=False)
        self.root.update_idletasks()

    def test_select_marks_only_one_tile(self):
        self.acc.select("a")
        self.assertEqual(self.acc.selected, "a")
        self.assertTrue(self.a.selected)
        self.assertFalse(self.b.selected)
        self.acc.select("missing")                                     # 未知 key -> 全部取消
        self.assertIsNone(self.acc.selected)
        self.assertFalse(self.a.selected)
        self.assertEqual(self.selects, [])                             # select 不回调 on_select

    def test_expand_is_accordion(self):
        self.a.body.pack_forget()
        self.acc.expand("a")
        self.assertEqual(self.acc.expanded, "a")
        self.assertTrue(self.a.expanded)
        self.assertEqual(self.a.body.winfo_manager(), "pack")
        self.acc.expand("b")
        self.assertEqual(self.acc.expanded, "b")
        self.assertFalse(self.a.expanded)
        self.assertEqual(self.a.body.winfo_manager(), "")
        self.assertEqual(self.b.body.winfo_manager(), "pack")
        self.acc.expand(None)
        self.assertIsNone(self.acc.expanded)
        self.assertEqual(self.b.body.winfo_manager(), "")
        self.assertEqual(self.expands, ["a", "b", None])

    def test_click_selects_and_toggles_expand(self):
        self.acc.click("a")
        self.assertEqual((self.acc.selected, self.acc.expanded), ("a", "a"))
        self.assertEqual(self.selects, ["a"])
        self.assertTrue(self.a.selected)
        self.acc.click("a")                                            # 再点一次收起，但仍是选中页
        self.assertEqual((self.acc.selected, self.acc.expanded), ("a", None))
        self.assertEqual(self.selects, ["a", "a"])
        self.assertEqual(self.expands, ["a", None])

    def test_non_selectable_tile_only_expands(self):
        self.acc.select("b")
        self.acc.click("c")
        self.assertEqual(self.acc.selected, "b")                       # 不可选：页面不变
        self.assertEqual(self.acc.expanded, "c")
        self.assertEqual(self.selects, [])
        self.acc.click("nope")                                         # 未知 key：什么都不做
        self.assertEqual(self.acc.expanded, "c")

    def test_subtitle_hidden_when_empty(self):
        self.a.set_subtitle("离线 5 分钟切天气")
        self.assertEqual(self.a.sub.cget("text"), "离线 5 分钟切天气")
        self.assertEqual(self.a.sub.winfo_manager(), "pack")
        self.a.set_subtitle("")
        self.assertEqual(self.a.sub.winfo_manager(), "")


class SidebarShellTests(_TkTest):
    def setUp(self):
        super().setUp()
        self.toggles: list[bool] = []
        self.shell = sidebar_nav.SidebarShell(self.root, colors=COLORS, fonts=FONTS, width=320, title="墨水屏副屏")
        self.shell.frame.pack(fill="both", expand=True)
        self.shell.on_toggle = self.toggles.append
        self.root.update_idletasks()

    def test_collapsed_swaps_main_and_rail(self):
        self.assertEqual(self.shell.main.winfo_manager(), "pack")
        self.assertEqual(self.shell.rail.winfo_manager(), "")
        self.shell.set_collapsed(True)
        self.assertTrue(self.shell.collapsed)
        self.assertEqual(int(self.shell.frame.cget("width")), sidebar_nav.RAIL_W)
        self.assertEqual(self.shell.main.winfo_manager(), "")
        self.assertEqual(self.shell.rail.winfo_manager(), "pack")
        self.shell.set_collapsed(False)
        self.assertFalse(self.shell.collapsed)
        self.assertEqual(int(self.shell.frame.cget("width")), 320)
        self.assertEqual(self.shell.main.winfo_manager(), "pack")
        self.assertEqual(self.shell.rail.winfo_manager(), "")

    def test_collapse_and_expand_buttons_invoke_callbacks(self):
        self.shell.collapse_btn.invoke()
        self.assertTrue(self.shell.collapsed)
        self.shell.expand_btn.invoke()
        self.assertFalse(self.shell.collapsed)
        self.assertEqual(self.toggles, [True, False])

    def test_set_content_swaps_only_one_body_child(self):
        first = self.tk.Frame(self.shell.body)
        second = self.tk.Frame(self.shell.body)
        self.shell.set_content(first)
        self.assertEqual(first.winfo_manager(), "pack")
        self.shell.set_content(second)
        self.assertEqual(first.winfo_manager(), "")
        self.assertEqual(second.winfo_manager(), "pack")
        self.shell.set_content(second)                                 # 同一个控件重复设置：保持
        self.assertEqual(second.winfo_manager(), "pack")

    def test_rail_add_and_click(self):
        clicked: list[str] = []
        self.shell.on_rail_click = clicked.append
        self.shell.rail_add("dash", "▤", "仪表盘")
        self.shell.rail_add("dash", "▤", "重复")                        # 同 key 只保留一个
        self.assertEqual(list(self.shell._rail_btns), ["dash"])
        self.shell.rail_add("todo", "☑", "待办")
        self.shell._rail_btns["dash"].cmd()
        self.shell._rail_btns["todo"].cmd()
        self.assertEqual(clicked, ["dash", "todo"])
        self.shell.rail_select("todo")
        self.assertTrue(self.shell._rail_btns["todo"].selected)
        self.assertFalse(self.shell._rail_btns["dash"].selected)
        self.shell.rail_select(None)
        self.assertFalse(self.shell._rail_btns["todo"].selected)

    def test_title_updates(self):
        self.shell.set_title("画布工坊")
        self.assertEqual(self.shell.title_label.cget("text"), "画布工坊")


if __name__ == "__main__":
    unittest.main()
