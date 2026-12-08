"""画布工坊界面（studio_tab.StudioTab）测试：真 Tk，不可用时跳过。"""
from __future__ import annotations

import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import studio_sidebar  # noqa: E402
import studio_tab  # noqa: E402

COLORS = {"bg": "#f0f0f0", "fg": "#000000", "field": "#ffffff", "sel": "#cce4f7", "muted": "#666666",
          "border": "#c8c8c8", "warn": "#b36b00", "err": "#cc2222"}
CHANGE_WAIT = studio_tab.CHANGE_DEBOUNCE_MS + 150


def _walk(w):
    yield w
    for ch in w.winfo_children():
        yield from _walk(ch)


def hide_window(win, size: str = "1400x860"):
    """窗口保持映射（事件模拟要用），但看不见、不上任务栏、不抢焦点。Tk / Toplevel 通用。"""
    win.overrideredirect(True)
    win.geometry(f"{size}+-32000+-32000")
    try:
        win.attributes("-alpha", 0.0)
        if sys.platform == "win32":
            win.attributes("-toolwindow", True)
    except Exception:  # noqa: BLE001
        pass


class TabTestBase(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter
            self.root = tkinter.Tk()
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"tkinter 不可用：{e}")
        hide_window(self.root)
        self.changes: list = []
        self.applies: list = []
        self.pushes: list = []
        self.tab = studio_tab.StudioTab(
            self.root, studio_cfg=None, app_cfg={}, last_msgs={}, colors=COLORS, ui_scale=1.0,
            on_change=lambda cfg, res: self.changes.append((cfg, res)),
            on_apply=lambda cfg, res: self.applies.append((cfg, res)),
            on_push=lambda res, refresh: self.pushes.append((res, refresh)),
            on_toggle_sidebar=lambda: True, on_popout=lambda: None)
        self.tab.pack(fill="both", expand=True)
        self.addCleanup(self._cleanup)
        self.c = self.tab.controller
        self.root.deiconify()
        self.pump_until(lambda: self.tab.sidebar.winfo_width() > 1 and self.tab.canvas.winfo_width() >= 200, 100)

    def _cleanup(self):
        try:
            self.tab.cancel_jobs()
        except Exception:  # noqa: BLE001
            pass
        self.root.destroy()

    def pump(self, ms: int = 0):
        end = time.monotonic() + ms / 1000.0
        self.root.update_idletasks()
        self.root.update()
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)

    def pump_until(self, predicate, timeout_ms: int = 500, interval: float = 0.005) -> bool:
        """按需等待：只跑到 predicate() 为真（或超时），不再无条件睡固定毫秒数。"""
        end = time.monotonic() + timeout_ms / 1000.0
        self.root.update_idletasks()
        self.root.update()
        while not predicate():
            if time.monotonic() >= end:
                return False
            self.root.update()
            time.sleep(interval)
        return True

    def ensure_stage(self):
        """画布在未显示的窗口里可能没有实际尺寸：手动给个尺寸并重排。"""
        cv = self.tab.canvas
        if cv.winfo_width() < 200:
            cv.configure(width=900, height=700)
            self.pump()
        self.tab._on_canvas_configure()

    def widget_xy(self, lx: float, ly: float) -> tuple[int, int]:
        """逻辑坐标 → 画布控件内的事件坐标。"""
        cv = self.tab.canvas
        cx, cy = self.tab.logical_to_canvas(lx, ly)
        return int(cx - cv.canvasx(0)), int(cy - cv.canvasy(0))

    def mouse(self, kind: str, lx: float, ly: float, state: int = 0):
        x, y = self.widget_xy(lx, ly)
        self.tab.canvas.event_generate(kind, x=x, y=y, state=state)
        self.root.update()

    def fire(self, widget, seq: str, **kw):
        """键盘事件要发给有焦点的控件。"""
        widget.focus_force()
        self.root.update()
        widget.event_generate(seq, **kw)
        self.root.update()

    def key(self, keysym: str, state: int = 0):
        return self.tab._on_key(SimpleNamespace(keysym=keysym, state=state, widget=self.tab.canvas))

    def add_rect(self, x=20, y=30, w=60, h=40):
        el = self.c.add_element("rect", x, y, w, h)
        self.tab.refresh()
        return el


class ConstructTests(TabTestBase):
    def test_public_api_present(self):
        t = self.tab
        for name in ("frame", "pack", "grid", "controller", "push_btn", "action_status_var", "set_push_enabled",
                     "set_sidebar_collapsed_label", "set_status", "sync_external_config", "update_data_context",
                     "cancel_jobs", "on_push_clicked", "sidebar", "lib", "set_zoom", "zoom_step", "sidebar_page"):
            self.assertTrue(hasattr(t, name), name)
        self.assertEqual(studio_tab.MAX_COMPRESSED, 32768)

    def test_initial_render_and_size_label(self):
        t = self.tab
        self.assertIsNotNone(t._last_res)
        self.assertRegex(t.size_var.get(), r"^\d+\.\d KB / 32 KB$")
        self.assertEqual(t._rendered_version, self.c.version)
        self.assertEqual(t.layers.order, [e["id"] for e in reversed(self.c.elements())])
        self.assertIn(t.layout_var.get(), [n for _, n in self.c.layout_choices()])

    def test_oversize_turns_red(self):
        t = self.tab
        res = dict(t._last_res)
        res.update(size_bytes=40000, fits_32k=False)
        t._update_bottom(res)
        self.assertEqual(str(t.size_label.cget("fg")), COLORS["err"])
        self.assertEqual(t.size_var.get(), "39.1 KB / 32 KB")

    def test_set_status_and_push_enabled(self):
        t = self.tab
        t.set_status("你好")
        self.assertEqual(t.action_status_var.get(), "你好")
        t.set_push_enabled(False)
        self.assertTrue(t.push_btn.instate(["disabled"]))
        self.assertTrue(t.push_menu_btn.instate(["disabled"]))
        t.set_push_enabled(True)
        self.assertFalse(t.push_btn.instate(["disabled"]))
        self.assertFalse(t.push_menu_btn.instate(["disabled"]))

    def test_near_limit_turns_yellow_and_says_so(self):
        t = self.tab
        res = dict(t._last_res)
        res.update(size_bytes=int(32768 * 0.95), fits_32k=True, max_bytes=32768)
        t._update_bottom(res)
        self.assertIn("接近上限", t.size_var.get())
        self.assertEqual(str(t.size_label.cget("fg")), COLORS["warn"])
        res.update(size_bytes=1000)
        t._update_bottom(res)
        self.assertNotIn("接近上限", t.size_var.get())
        self.assertEqual(str(t.size_label.cget("fg")), COLORS["fg"])

    def test_sidebar_label(self):
        """工具栏上的收起按钮已删除：sidebar_btn / sidebar_tip 为 None，标签更新是空操作。"""
        t = self.tab
        self.assertIsNone(t.sidebar_btn)
        self.assertIsNone(t.sidebar_tip)
        t.set_sidebar_collapsed_label(True)
        self.assertTrue(t._sidebar_collapsed)
        t.set_sidebar_collapsed_label(False)
        self.assertFalse(t._sidebar_collapsed)


class ElementTests(TabTestBase):
    def test_add_button_updates_layers_and_render(self):
        n0 = len(self.c.elements())
        v0 = self.tab._rendered_version
        self.tab.add_btns["rect"].invoke()
        self.pump()
        els = self.c.elements()
        self.assertEqual(len(els), n0 + 1)
        self.assertEqual(els[-1]["type"], "rect")
        layers = self.tab.layers
        self.assertEqual(layers.order, [e["id"] for e in reversed(els)])
        self.assertEqual(layers.order[0], els[-1]["id"])  # 顶层在最上面
        self.assertEqual(layers.selected, [els[-1]["id"]])
        self.assertEqual(layers.panel_row, els[-1]["id"])
        self.assertGreater(self.tab._rendered_version, v0)
        self.assertEqual(self.tab._rendered_version, self.c.version)

    def test_every_basic_type_has_add_button(self):
        types = {t for t, _ in self.c.element_types() if t not in ("component", "classic")}
        self.assertEqual(set(self.tab.add_btns), types)
        for t in sorted(types):
            self.tab.add_btns[t].invoke()
        self.pump()
        self.assertEqual({e["type"] for e in self.c.elements()} & types, types)

    def test_component_kinds_are_library_cards(self):
        comps = self.c.component_choices()
        ids = {k["id"] for g in self.c.library_groups() for k in g["cards"]}
        for kind, _label, _cat in comps:
            self.assertIn(f"kind:{kind}", ids)

    def test_component_add_and_explode(self):
        comps = self.c.component_choices()
        if not comps:
            self.skipTest("studio_components 还没有组件")
        self.tab.on_insert_card(f"kind:{comps[0][0]}")
        self.pump()
        n_comp = sum(e["type"] == "component" for e in self.c.elements())
        el = self.c.get(self.c.selection[0])
        self.assertEqual(el["type"], "component")
        self.assertTrue(hasattr(self.tab, "explode_btn"))
        self.tab.explode_btn.invoke()
        self.pump()
        self.assertEqual(sum(e["type"] == "component" for e in self.c.elements()), n_comp - 1)

    def test_layer_hide_lock_and_rename(self):
        el = self.add_rect()
        self.tab._on_layer_toggle(el["id"], "hidden")
        self.assertTrue(self.c.get(el["id"])["hidden"])
        self.assertEqual(self.tab.layers.rows[el["id"]]["eye"].cget("text"), "○")
        self.tab._on_layer_toggle(el["id"], "locked")
        self.assertTrue(self.c.get(el["id"])["locked"])
        self.assertEqual(self.tab.layers.rows[el["id"]]["lock"].cget("text"), "锁")

    def test_layer_rename_shows_in_tree(self):
        el = self.add_rect()
        self.c.set_meta(el["id"], name="我的框", hidden=True)
        self.tab.refresh()
        row = self.tab.layers.rows[el["id"]]
        self.assertEqual(row["name"].cget("text"), "我的框")
        self.assertEqual(row["eye"].cget("text"), "○")
        self.assertEqual(row["lock"].cget("text"), "")
        self.assertEqual(str(row["name"].cget("fg")), COLORS["muted"])   # 隐藏的行变灰
        self.c.set_meta(el["id"], hidden=False, locked=True)
        self.tab.refresh()
        self.assertEqual(self.tab.layers.rows[el["id"]]["eye"].cget("text"), "●")
        self.assertEqual(self.tab.layers.rows[el["id"]]["lock"].cget("text"), "锁")

    def test_layer_selection_sync_both_ways(self):
        a = self.add_rect(10, 10)
        b = self.add_rect(100, 100)
        self.tab._on_layer_click(a["id"], SimpleNamespace(state=0))
        self.assertEqual(self.c.selection, [a["id"]])
        self.assertEqual(self.tab.layers.selected, [a["id"]])
        self.c.select([b["id"]])
        self.tab.refresh()
        self.assertEqual(self.tab.layers.selected, [b["id"]])
        self.tab._on_layer_click(a["id"], SimpleNamespace(state=0x4))     # Ctrl 加选
        self.assertEqual(set(self.c.selection), {a["id"], b["id"]})
        self.tab._on_layer_click(a["id"], SimpleNamespace(state=0x4))     # Ctrl 再点 = 取消
        self.assertEqual(self.c.selection, [b["id"]])


class CanvasTests(TabTestBase):
    def setUp(self):
        super().setUp()
        self.c.apply_preset("blank")
        self.tab.refresh()
        self.ensure_stage()

    def test_coordinate_roundtrip(self):
        t = self.tab
        s = t.scale
        self.assertGreaterEqual(s, 1)
        cx, cy = t.logical_to_canvas(10, 20)
        self.assertEqual((cx, cy), (t._ox + 10 * s, t._oy + 20 * s))
        self.assertEqual(t.canvas_to_logical(cx, cy), (10, 20))
        self.assertEqual(t.canvas_to_logical(t._ox, t._oy), (0, 0))

    def test_zoom_modes(self):
        t = self.tab
        for mode in (1, 2, 3, 4, 8):
            t.set_zoom(mode)
            self.assertEqual(t.scale, mode)
            self.assertEqual(t._photo.width(), 400 * mode)
            self.assertEqual(t._photo.height(), 300 * mode)
        t.set_zoom(1.5)
        self.assertEqual(t.scale, 1.5)
        self.assertEqual((t._photo.width(), t._photo.height()), (600, 450))
        t.set_zoom("fit")
        self.assertGreaterEqual(t.scale, 1)
        self.assertLessEqual(t.scale, 4)
        self.assertEqual(t.scale * 4, int(t.scale * 4))  # 步进 0.25

    def test_fractional_scale_coordinates(self):
        t = self.tab
        t.set_zoom(1.5)
        cx, cy = t.logical_to_canvas(10, 20)
        self.assertEqual((cx, cy), (t._ox + 15, t._oy + 30))
        self.assertEqual(t.canvas_to_logical(cx, cy), (10, 20))

    def test_fractional_scale_click_and_drag(self):
        self.c.set_snap(False)
        el = self.add_rect(20, 30, 60, 40)
        self.tab.set_zoom(1.5)
        self.mouse("<ButtonPress-1>", 50, 50)
        self.mouse("<B1-Motion>", 70, 50, state=0x100)
        self.mouse("<ButtonRelease-1>", 70, 50)
        self.assertEqual(self.c.get(el["id"])["x"], 40)

    def test_fit_fills_available_space(self):
        t = self.tab
        t.set_zoom("fit")
        vw, vh = t.canvas.winfo_width(), t.canvas.winfo_height()
        m = t.S(studio_tab.STAGE_MARGIN)
        raw = min((vw - 2 * m) / 400, (vh - 2 * m) / 300)
        self.assertLess(raw - t.scale, 0.25 + 1e-6)
        self.assertGreaterEqual(t.scale, 1.5)  # 1400 宽窗口、侧栏收窄后至少 1.5 倍

    def test_paper_is_centered_integer_scale(self):
        t = self.tab
        t.set_zoom(2)
        vw = t.canvas.winfo_width()
        self.assertEqual(t._ox, (max(vw, 800 + 2 * t.S(studio_tab.STAGE_MARGIN)) - 800) // 2)

    def test_click_selects_element(self):
        el = self.add_rect(20, 30, 60, 40)
        self.c.clear_selection()
        self.tab.refresh()
        self.mouse("<ButtonPress-1>", 50, 50)
        self.mouse("<ButtonRelease-1>", 50, 50)
        self.assertEqual(self.c.selection, [el["id"]])
        self.assertEqual(self.tab.layers.selected, [el["id"]])
        self.assertEqual(self.tab._insp_key[0], "el")
        # 侧栏上半部仍是组件库；属性在图层列表里选中行的正下方展开
        self.assertEqual(self.tab.sidebar_page, "library")
        self.assertEqual(self.tab.layers.panel_row, el["id"])
        self.assertEqual(self.tab.layers.panel.winfo_manager(), "grid")

    def test_click_blank_clears_selection(self):
        self.add_rect(20, 30, 60, 40)
        self.mouse("<ButtonPress-1>", 380, 280)
        self.mouse("<ButtonRelease-1>", 380, 280)
        self.assertEqual(self.c.selection, [])

    def test_drag_moves_element_and_renders_on_release(self):
        el = self.add_rect(20, 30, 60, 40)
        self.c.set_snap(False)
        self.tab.refresh()
        v0 = self.tab._rendered_version
        self.mouse("<ButtonPress-1>", 50, 50)
        self.mouse("<B1-Motion>", 70, 60, state=0x100)
        self.assertTrue(self.tab._dragging)
        self.mouse("<B1-Motion>", 90, 80, state=0x100)
        self.mouse("<ButtonRelease-1>", 90, 80)
        self.assertFalse(self.tab._dragging)
        now = self.c.get(el["id"])
        self.assertEqual((now["x"], now["y"]), (60, 60))
        self.assertGreater(self.tab._rendered_version, v0)
        self.assertEqual(self.tab._rendered_version, self.c.version)
        self.assertTrue(self.c.can_undo())

    def test_drag_render_is_throttled_fast_then_full_on_release(self):
        self.add_rect(20, 30, 60, 40)
        self.c.set_snap(False)
        self.tab.flush_change()                 # 清掉 add_rect 留下的防抖回调，拖动中不应再有完整渲染
        calls = []
        orig = self.c.render
        self.c.render = lambda **kw: (calls.append(kw), orig(**kw))[1]
        self.mouse("<ButtonPress-1>", 50, 50)
        calls.clear()
        for i in range(30):
            self.mouse("<B1-Motion>", 51 + i, 50, state=0x100)
        self.assertLess(len(calls), 30)
        self.assertTrue(calls)
        self.assertTrue(all(kw.get("fast") for kw in calls), calls)  # 拖动中一律 fast
        n = len(calls)
        self.mouse("<ButtonRelease-1>", 80, 50)
        self.assertGreater(len(calls), n)  # 松手后立即完整渲染一次
        self.assertFalse(calls[-1].get("fast"))
        self.assertFalse(self.tab._last_res.get("fast"))

    def test_configure_without_scale_change_keeps_photo(self):
        """画布 <Configure> 在倍率 / 逻辑尺寸不变时：不新建 PhotoImage、不重缩放、不重画叠加物。"""
        t = self.tab
        t.set_zoom(2)
        builds, photo = t._photo_builds, t._photo
        redraws = []
        orig = t._draw_overlay
        t._draw_overlay = lambda: (redraws.append(1), orig())[1]
        painted = t._painted
        for _ in range(5):
            t._on_canvas_configure()
        self.assertEqual(t._photo_builds, builds)
        self.assertIs(t._photo, photo)
        self.assertIs(t._painted, painted)
        self.assertEqual(redraws, [])
        # 倍率变了才重画
        t.set_zoom(3)
        self.assertGreater(t._photo_builds, builds)
        self.assertGreaterEqual(len(redraws), 1)

    def test_configure_does_not_construct_photoimage(self):
        from PIL import ImageTk
        t = self.tab
        t.set_zoom(2)
        made = []
        orig = ImageTk.PhotoImage
        ImageTk.PhotoImage = lambda *a, **kw: (made.append(1), orig(*a, **kw))[1]
        try:
            for _ in range(3):
                t._on_canvas_configure()
        finally:
            ImageTk.PhotoImage = orig
        self.assertEqual(made, [])

    def test_same_size_render_pastes_into_existing_photo(self):
        t = self.tab
        t.set_zoom(2)
        builds, photo = t._photo_builds, t._photo
        self.add_rect()
        t.refresh(force=True)
        self.assertEqual(t._photo_builds, builds)
        self.assertIs(t._photo, photo)

    def test_overlay_follows_when_only_offset_changes(self):
        t = self.tab
        self.add_rect(20, 30, 60, 40)
        t.set_zoom(2)
        t._draw_overlay()
        before = [t.canvas.coords(i) for i in t.canvas.find_withtag("ov")]
        t._ox += 7  # 偏移变了而倍率没变：叠加物整体跟着挪，不重画
        t._layout_canvas()
        after = [t.canvas.coords(i) for i in t.canvas.find_withtag("ov")]
        self.assertEqual(len(before), len(after))
        self.assertNotEqual(before, after)

    def test_ctrl_wheel_zooms_around_mouse(self):
        t = self.tab
        t.set_zoom(4)  # 4 倍时画布比窗口大，缩放才有滚动余地
        cv = t.canvas
        t.canvas.xview_moveto(0.3)
        t.canvas.yview_moveto(0.3)
        ex, ey = 300, 220
        pt = t.canvas_to_logical(cv.canvasx(ex), cv.canvasy(ey))
        t._on_wheel(SimpleNamespace(state=0x4, delta=120, x=ex, y=ey))
        self.assertEqual(t.scale, 6)  # 档位：4 → 6
        self.assertEqual(t.zoom_var.get(), "6×")
        pt2 = t.canvas_to_logical(cv.canvasx(ex), cv.canvasy(ey))
        self.assertAlmostEqual(pt2[0], pt[0], delta=2.0)  # 鼠标下的逻辑点基本没动
        self.assertAlmostEqual(pt2[1], pt[1], delta=2.0)
        t._on_wheel(SimpleNamespace(state=0x4, delta=-120, x=ex, y=ey))
        self.assertEqual(t.scale, 4)
        pt3 = t.canvas_to_logical(cv.canvasx(ex), cv.canvasy(ey))
        self.assertAlmostEqual(pt3[0], pt[0], delta=2.0)
        self.assertEqual([v for _, v in studio_tab.ZOOM_CHOICES],
                         ["fit", 1, 1.25, 1.5, 2, 2.5, 3, 4, 6, 8])

    def test_zoom_step_clamps_at_ends(self):
        t = self.tab
        t.set_zoom(8)
        t.zoom_step(1)
        self.assertEqual(t.scale, 8)
        t.set_zoom(1)
        t.zoom_step(-1)
        self.assertEqual(t.scale, 1)

    def test_space_and_middle_button_pan(self):
        t = self.tab
        t.set_zoom(8)
        self.pump()
        cv = t.canvas
        self.assertLess(cv.winfo_width(), t._rw)  # 8 倍时画布比窗口大，能平移
        x0 = cv.xview()[0]
        t._on_space_down()
        self.assertEqual(str(cv.cget("cursor")), "fleur")
        t._on_press(SimpleNamespace(x=200, y=200, state=0))
        self.assertTrue(t._panning)
        self.assertFalse(t._dragging)
        t._on_motion(SimpleNamespace(x=100, y=150, state=0x100))
        self.assertGreater(cv.xview()[0], x0)
        t._on_release(SimpleNamespace(x=100, y=150, state=0))
        self.assertFalse(t._panning)
        t._on_space_up()
        self.assertEqual(str(cv.cget("cursor")), "")
        x1 = cv.xview()[0]
        t._on_pan_press(SimpleNamespace(x=100, y=100))
        t._on_pan_motion(SimpleNamespace(x=150, y=100))
        self.assertLess(cv.xview()[0], x1)
        t._on_pan_release()
        self.assertFalse(t._panning)

    def test_resize_by_handle(self):
        el = self.add_rect(20, 30, 60, 40)
        self.c.set_snap(False)
        self.tab.refresh()
        self.mouse("<ButtonPress-1>", 80, 70)  # se 手柄
        self.mouse("<B1-Motion>", 100, 90, state=0x100)
        self.mouse("<ButtonRelease-1>", 100, 90)
        now = self.c.get(el["id"])
        self.assertEqual((now["w"], now["h"]), (80, 60))

    def test_marquee_selects(self):
        a = self.add_rect(20, 30, 40, 40)
        b = self.add_rect(100, 30, 40, 40)
        self.c.clear_selection()
        self.tab.refresh()
        self.mouse("<ButtonPress-1>", 10, 20)
        self.mouse("<B1-Motion>", 200, 120, state=0x100)
        self.assertIsNotNone(self.c.marquee)
        self.assertTrue(self.tab.canvas.find_withtag("ov"))
        self.mouse("<ButtonRelease-1>", 200, 120)
        self.assertEqual(set(self.c.selection), {a["id"], b["id"]})
        self.assertEqual(self.tab._insp_key[0], "multi")

    def test_overlay_has_selection_box_and_eight_handles(self):
        self.add_rect(20, 30, 60, 40)
        self.tab._draw_overlay()
        items = self.tab.canvas.find_withtag("ov")
        rects = [i for i in items if self.tab.canvas.type(i) == "rectangle"]
        self.assertEqual(len(rects), 1 + 8)

    def _group_of_two(self):
        a = self.add_rect(20, 30, 40, 40)
        b = self.add_rect(100, 30, 40, 40)
        self.c.select([a["id"], b["id"]])
        self.c.group_selected()
        self.tab.refresh()
        return a, b

    def test_double_click_group_enters_isolation_and_esc_exits(self):
        a, b = self._group_of_two()
        gid = self.c.get(a["id"])["group"]
        self.assertIsNone(self.c.isolated_group)
        x, y = self.widget_xy(30, 40)
        self.tab._on_double(SimpleNamespace(x=x, y=y))
        self.assertEqual(self.c.isolated_group, gid)
        self.assertTrue(self.tab.iso_banner.winfo_manager())
        self.assertIn("Esc", self.tab.iso_banner.cget("text"))
        # 组内元素可单独选中
        self.mouse("<ButtonPress-1>", 30, 40)
        self.mouse("<ButtonRelease-1>", 30, 40)
        self.assertEqual(self.c.selection, [a["id"]])
        self.key("Escape")
        self.assertIsNone(self.c.isolated_group)
        self.assertEqual(self.tab.iso_banner.winfo_manager(), "")

    def test_click_outside_group_exits_isolation(self):
        a, _b = self._group_of_two()
        self.c.enter_group(a["id"])
        self.tab.refresh()
        self.mouse("<ButtonPress-1>", 380, 280)
        self.mouse("<ButtonRelease-1>", 380, 280)
        self.assertIsNone(self.c.isolated_group)
        self.assertEqual(self.tab.iso_banner.winfo_manager(), "")

    def test_isolation_dims_outside_elements_with_stipple(self):
        a, _b = self._group_of_two()
        other = self.add_rect(250, 200, 40, 40)
        self.c.enter_group(a["id"])
        self.tab.refresh()
        dim = list(self.tab.canvas.find_withtag("dim"))
        self.assertEqual(len(dim), len(self.c.dimmed_ids()))
        self.assertIn(other["id"], self.c.dimmed_ids())
        self.assertTrue(all(self.tab.canvas.itemcget(i, "stipple") for i in dim))
        self.c.exit_group()
        self.tab.refresh()
        self.assertEqual(self.tab.canvas.find_withtag("dim"), ())

    def test_escape_clears_selection_when_not_isolated(self):
        el = self.add_rect()
        self.assertEqual(self.tab.layers.panel_row, el["id"])
        self.key("Escape")
        self.assertEqual(self.c.selection, [])
        self.assertEqual(self.tab.layers.panel_row, None)
        self.assertEqual(self.tab.layers.panel.winfo_manager(), "")
        self.assertEqual(self.tab.sidebar_page, "library")

    def test_double_click_text_focuses_inspector(self):
        self.c.add_element("text", 20, 30, 100, 20)
        self.tab.refresh()
        calls = []
        self.tab.focus_text_input = lambda: calls.append(1) or True
        x, y = self.widget_xy(40, 40)
        self.tab._on_double(SimpleNamespace(x=x, y=y))
        self.assertTrue(calls)
        self.assertIsNotNone(self.tab._primary_input)

    def test_nudge_keys(self):
        el = self.add_rect(20, 30, 60, 40)
        self.c.set_snap(False)
        self.key("Right")
        self.assertEqual(self.c.get(el["id"])["x"], 21)
        self.key("Down", state=0x1)
        self.assertEqual(self.c.get(el["id"])["y"], 40)
        self.key("Left")
        self.assertEqual(self.c.get(el["id"])["x"], 20)

    def test_shortcuts(self):
        el = self.add_rect()
        n = len(self.c.elements())
        self.key("d", 0x4)
        self.assertEqual(len(self.c.elements()), n + 1)
        self.key("z", 0x4)
        self.assertEqual(len(self.c.elements()), n)
        self.key("y", 0x4)
        self.assertEqual(len(self.c.elements()), n + 1)
        self.key("Delete")
        self.assertEqual(len(self.c.elements()), n)
        self.key("a", 0x4)
        self.assertEqual(len(self.c.selection), n)
        self.key("g", 0x4)
        self.assertEqual(len({e["group"] for e in self.c.elements()}), 1)
        self.key("g", 0x5)
        self.assertTrue(all(not e["group"] for e in self.c.elements()))
        self.key("Escape")
        self.assertEqual(self.c.selection, [])
        self.assertIsNone(self.key("F5"))
        self.assertTrue(self.c.get(el["id"]))

    def test_copy_paste_shortcuts(self):
        self.add_rect()
        n = len(self.c.elements())
        self.key("c", 0x4)
        self.key("v", 0x4)
        self.assertEqual(len(self.c.elements()), n + 1)

    def test_key_binding_installed_on_canvas(self):
        self.assertTrue(self.tab.canvas.bind("<Key>"))
        # 图层行是自绘的 Label（没有 Treeview / 键盘焦点）：点击、双击、悬停都绑在行上
        self.assertFalse(hasattr(self.tab, "layer_tree"))
        el = self.add_rect()
        row = self.tab.layers.rows[el["id"]]
        for w in (row["frame"], row["name"], row["eye"], row["lock"]):
            self.assertTrue(w.bind("<Button-1>"), str(w))
        self.assertTrue(row["name"].bind("<Double-Button-1>"))
        self.assertTrue(row["name"].bind("<Enter>"))


class InspectorTests(TabTestBase):
    def test_sidebar_page_stays_library_and_props_unfold_below_selected_row(self):
        t = self.tab
        self.c.clear_selection()
        t.refresh()
        self.assertEqual(t.sidebar_page, "library")
        self.assertEqual(t.page_lib.winfo_manager(), "place")
        self.assertEqual(t.layers.panel.winfo_manager(), "")          # 没选中：属性面板收起
        el = self.add_rect()
        self.assertEqual(t.sidebar_page, "library")                   # 上半部永远是组件库
        self.assertEqual(t.page_lib.winfo_manager(), "place")
        self.assertEqual(t.layers.panel_row, el["id"])
        self.assertEqual(t.layers.panel.winfo_manager(), "grid")
        self.assertEqual(int(t.layers.panel.grid_info()["row"]),
                         2 * t.layers.rows[el["id"]]["index"] + 1)    # 正好在选中行下面
        t.collapse_btn.invoke()                                       # 收起属性（清除选中）
        self.assertEqual(self.c.selection, [])
        self.assertEqual(t.layers.panel.winfo_manager(), "")
        self.c.select([el["id"]])
        t.refresh()
        self.assertEqual(t.layers.panel_row, el["id"])

    def test_click_blank_returns_to_library(self):
        self.c.apply_preset("blank")
        self.tab.refresh()
        self.ensure_stage()
        self.add_rect(20, 30, 60, 40)
        self.assertEqual(self.tab.layers.panel.winfo_manager(), "grid")
        self.mouse("<ButtonPress-1>", 380, 280)
        self.mouse("<ButtonRelease-1>", 380, 280)
        self.assertEqual(self.tab.layers.panel_row, None)
        self.assertEqual(self.tab.layers.panel.winfo_manager(), "")
        self.assertEqual(self.tab.sidebar_page, "library")

    def test_props_form_not_rebuilt_when_selection_unchanged(self):
        el = self.add_rect()
        t = self.tab
        entry = t._geom_entries["x"]
        t.refresh()
        t.refresh(force=True)
        self.assertIs(t._geom_entries["x"], entry)
        self.assertEqual(t._insp_key[:2], ("el", el["id"]))

    def test_geometry_entry_commits_on_return(self):
        el = self.add_rect(20, 30, 60, 40)
        t = self.tab
        t._geom_vars["x"].set("44")
        self.fire(t._geom_entries["x"], "<Return>")
        self.pump()
        self.assertEqual(self.c.get(el["id"])["x"], 44)
        t._geom_vars["w"].set("90")
        t._geom_entries["w"].event_generate("<FocusOut>")
        self.pump()
        self.assertEqual(self.c.get(el["id"])["w"], 90)

    def test_geometry_entry_arrow_keys(self):
        el = self.add_rect(20, 30, 60, 40)
        ent = self.tab._geom_entries["y"]
        self.fire(ent, "<Up>")
        self.assertEqual(self.c.get(el["id"])["y"], 31)
        self.fire(ent, "<Down>")
        self.fire(ent, "<Down>")
        self.assertEqual(self.c.get(el["id"])["y"], 29)

    def test_name_entry(self):
        el = self.add_rect()
        ent = self.tab._name_entry
        ent.insert(0, "标题框")
        self.fire(ent, "<Return>")
        self.assertEqual(self.c.get(el["id"])["name"], "标题框")
        self.assertEqual(self.tab.layers.rows[el["id"]]["name"].cget("text"), "标题框")

    def test_text_property_writes_back(self):
        el = self.c.add_element("text", 10, 10, 120, 20)
        self.tab.refresh()
        w = self.tab._primary_input
        w.delete("1.0", "end")
        w.insert("1.0", "你好 {tm.today_tokens}")
        self.fire(w, "<KeyRelease>", keysym="a")
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["text"], "你好 {tm.today_tokens}")

    def test_spinbox_writes_back_with_coalesce(self):
        el = self.add_rect()
        sp = [w for w in _walk(self.tab.insp) if w.winfo_class() == "TSpinbox"]
        self.assertGreaterEqual(len(sp), 2)
        radius = sp[1]  # 描边粗细、圆角
        undo0 = len(self.c._undo)
        for v in (2, 3, 4, 5):
            radius.set(v)
            self.fire(radius, "<KeyRelease>", keysym="5")
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["radius"], 5)
        self.assertEqual(len(self.c._undo) - undo0, 1)

    def test_choice_and_color_and_bool(self):
        el = self.c.add_element("text", 10, 10, 120, 20)
        self.tab.refresh()
        boxes = [w for w in _walk(self.tab.insp) if w.winfo_class() == "TCombobox"]
        boxes[0].set("24")
        boxes[0].event_generate("<<ComboboxSelected>>")
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["size"], 24)
        swatches = [w for w in _walk(self.tab.insp) if w.winfo_class() == "Canvas"]
        self.assertGreaterEqual(len(swatches), 3)
        # 颜色色块：自动 / 黑 / 红 / 白（顺序随 schema），逐个点直到出现红色
        got = []
        for sw in swatches:
            sw.event_generate("<Button-1>", x=3, y=3)
            self.pump()
            got.append(self.c.get(el["id"])["props"]["color"])
            if got[-1] == "red":
                break
        self.assertEqual(self.c.get(el["id"])["props"]["color"], "red", got)
        checks = [w for w in _walk(self.tab.insp) if w.winfo_class() == "TCheckbutton"]
        before = self.c.get(el["id"])["props"]["bold"]
        checks[0].invoke()
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["bold"], not before)

    def test_inspector_not_rebuilt_when_value_changes(self):
        el = self.c.add_element("text", 10, 10, 120, 20)
        self.tab.refresh()
        entry = self.tab._geom_entries["x"]
        self.c.update_props(el["id"], {"size": 20})
        self.tab.refresh()
        self.assertIs(self.tab._geom_entries["x"], entry)
        self.assertTrue(entry.winfo_exists())

    def test_inspector_syncs_after_undo(self):
        el = self.add_rect(20, 30, 60, 40)
        self.c.set_geometry(el["id"], x=77)
        self.tab.refresh()
        self.assertEqual(self.tab._geom_vars["x"].get(), "77")
        self.tab.on_undo()
        self.assertEqual(self.tab._geom_vars["x"].get(), "20")

    def test_when_hides_fields(self):
        el = self.c.add_element("chart", 10, 10, 180, 60)
        self.tab.refresh()
        key_before = self.tab._insp_key
        self.assertIn("labels", key_before[3])
        self.c.update_props(el["id"], {"kind": "heat"})
        self.tab.refresh()
        self.assertNotIn("labels", self.tab._insp_key[3])
        self.assertNotEqual(key_before, self.tab._insp_key)

    def test_field_picker_lists_and_picks(self):
        el = self.c.add_element("bar", 10, 10, 120, 8)
        self.tab.refresh()
        self.assertTrue(self.tab._popups)
        pop = self.tab._popups[0]
        pop.show("")
        self.assertTrue(pop.visible)
        self.assertTrue([r for r in pop.rows if r])
        pop.move(1)
        target = pop.rows[pop.lb.curselection()[0]]["id"]
        self.assertTrue(pop.pick_current())
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["field"], target)
        self.assertFalse(pop.visible)

    def test_field_picker_query_filters(self):
        self.c.add_element("bar", 10, 10, 120, 8)
        self.tab.refresh()
        pop = self.tab._popups[0]
        pop.show("")
        n_all = len([r for r in pop.rows if r])
        pop.show("claude")
        n_q = len([r for r in pop.rows if r])
        self.assertLessEqual(n_q, n_all)
        pop.hide()

    def test_insert_field_into_text(self):
        el = self.c.add_element("text", 10, 10, 120, 20)
        self.tab.refresh()
        w = self.tab._primary_input
        w.delete("1.0", "end")
        btn = [b for b in _walk(self.tab.insp) if b.winfo_class() == "TButton" and b.cget("text") == "插入字段"][0]
        btn.invoke()
        pop = self.tab._popups[-1]
        pop.move(1)
        fid = pop.rows[pop.lb.curselection()[0]]["id"]
        pop.pick_current()
        self.pump()
        self.assertEqual(self.c.get(el["id"])["props"]["text"], "{" + fid + "}")

    def test_image_picker_uses_file_dialog_callback(self):
        asked = []
        self.tab._file_dialog = lambda **kw: (asked.append(kw), "C:/x/pic.png")[1]
        el = self.c.add_element("image", 10, 10, 120, 90)
        self.tab.refresh()
        self.tab.image_btn.invoke()
        self.assertTrue(asked and "filetypes" in asked[0])
        self.assertEqual(self.c.get(el["id"])["props"]["path"], "C:/x/pic.png")

    def test_dither_panel_collapsible(self):
        self.c.add_element("image", 10, 10, 120, 90)
        self.tab.refresh()
        combos0 = [w for w in _walk(self.tab.insp) if w.winfo_class() == "TCombobox" and w.winfo_ismapped()]
        toggles = [b for b in _walk(self.tab.insp) if b.winfo_class() == "TButton" and b.cget("textvariable")]
        self.assertTrue(toggles)
        toggles[0].invoke()
        self.assertTrue(self.tab._dither_open)
        self.pump()
        combos1 = [w for w in _walk(self.tab.insp) if w.winfo_class() == "TCombobox"]
        self.assertGreaterEqual(len(combos1), 2)  # 算法 / 适应方式
        self.assertEqual(len(combos0), 0)

    def test_multi_select_panel_and_group_button(self):
        self.add_rect(10, 10)
        self.add_rect(100, 10)
        self.c.select_all()
        self.tab.refresh()
        self.assertEqual(self.tab._insp_key[0], "multi")
        self.tab.group_btn.invoke()
        self.assertEqual(len({e["group"] for e in self.c.elements() if e["group"]}), 1)
        self.assertFalse(self.tab.ungroup_btn.instate(["disabled"]))


class ToolbarTests(TabTestBase):
    def test_undo_redo_buttons_state_and_action(self):
        n = len(self.c.elements())
        self.tab.add_btns["line"].invoke()
        self.assertFalse(self.tab.undo_btn.instate(["disabled"]))
        self.tab.undo_btn.invoke()
        self.assertEqual(len(self.c.elements()), n)
        self.assertFalse(self.tab.redo_btn.instate(["disabled"]))
        self.tab.redo_btn.invoke()
        self.assertEqual(len(self.c.elements()), n + 1)

    def test_align_group_z_buttons(self):
        a = self.add_rect(10, 10, 30, 30)
        b = self.add_rect(100, 60, 30, 30)
        self.c.select([a["id"], b["id"]])
        self.tab.refresh()
        self.tab.align_btns["left"].invoke()
        self.assertEqual(self.c.get(a["id"])["x"], self.c.get(b["id"])["x"])
        self.tab.group_btn.invoke()
        self.assertTrue(self.c.get(a["id"])["group"])
        self.tab.ungroup_btn.invoke()
        self.assertFalse(self.c.get(a["id"])["group"])
        self.c.select([a["id"]])
        self.tab.refresh()
        self.tab.z_btns["front"].invoke()
        self.assertEqual(self.c.elements()[-1]["id"], a["id"])
        self.tab.z_btns["bottom"].invoke()
        self.assertEqual(self.c.elements()[0]["id"], a["id"])

    def test_snap_toggle(self):
        self.tab.snap_var.set(False)
        self.tab.on_snap_toggle()
        self.assertFalse(self.c.snap_enabled)

    def test_new_layout_from_template_menu(self):
        """新建布局 ▸ 模板：空白 + 各预设；预设只是模板，不覆盖当前布局。"""
        t = self.tab
        m = t.new_menu
        labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1)]
        self.assertEqual(labels[0], "空白布局")
        presets = [n for pid, n in self.c.preset_choices() if pid != "blank"]
        self.assertEqual(labels[1:], presets)
        top = [t.layout_menu.entrycget(i, "label") for i in range(t.layout_menu.index("end") + 1)
               if t.layout_menu.type(i) in ("command", "cascade")]
        self.assertIn("新建布局", top)
        self.assertNotIn("套用预设（替换当前布局）", top)
        orig_id = self.c.active_layout_id
        orig_n = len(self.c.elements())
        n = len(self.c.layout_choices())
        t._ask_text = lambda title, initial="": initial
        m.invoke(1)  # 第一个预设
        self.pump()
        self.assertEqual(len(self.c.layout_choices()), n + 1)
        self.assertNotEqual(self.c.active_layout_id, orig_id)
        self.assertGreater(len(self.c.elements()), 0)
        self.assertEqual(t.layout_var.get(), presets[0])
        self.assertEqual(t.layers.order, [e["id"] for e in reversed(self.c.elements())])
        self.c.set_active_layout(orig_id)  # 原布局原样还在
        self.assertEqual(len(self.c.elements()), orig_n)
        m.invoke(0)  # 空白
        self.assertEqual(len(self.c.elements()), 0)

    def test_refresh_and_grid_menus(self):
        t = self.tab
        self.assertEqual(t.refresh_var.get(), "跟随全局")
        t.refresh_menu.invoke(3)  # 30 分钟
        self.assertEqual(self.c.get_refresh_min(), 30)
        t.refresh()
        self.assertEqual(t.refresh_var.get(), "30 分钟")
        t.grid_menu.invoke(2)  # 4 px
        self.assertEqual(self.c.grid_step, 4)
        self.assertEqual(t.grid_var.get(), 4)

    def test_snap_hint_mentions_alt(self):
        texts = [w.cget("text") for w in _walk(self.tab.toolbar) if w.winfo_class() == "Label"]
        self.assertFalse(any("Alt" in str(x) for x in texts))       # 「Alt 临时关闭」标签已删除
        self.assertIn("Alt", self.tab.snap_btn._tip_obj.text)        # 悬停提示仍说明可按 Alt 临时关闭

    def test_sample_data_toggle(self):
        t = self.tab
        self.assertFalse(self.c.sample_data)
        t.sample_var.set(True)
        t.on_sample_toggle()
        self.assertTrue(self.c.sample_data)
        self.assertEqual(t._rendered_version, self.c.version)
        self.assertIn("示例", t.action_status_var.get())
        t.sample_var.set(False)
        t.on_sample_toggle()
        self.assertFalse(self.c.sample_data)

    def test_push_button_and_dropdown_menu(self):
        t = self.tab
        self.assertEqual(t.push_btn.cget("text"), "推送")
        self.assertFalse(hasattr(t, "push_now_btn"))
        self.assertEqual(t.push_menu.entrycget(0, "label"), "刷新数据后推送")
        t.push_btn.invoke()
        t.push_menu.invoke(0)
        self.assertEqual([r for _, r in self.pushes], [False, True])
        self.assertTrue(self.pushes[1][0]["fresh"])

    def test_layout_menu_actions(self):
        t = self.tab
        n = len(self.c.layout_choices())
        t._ask_text = lambda title, initial="": "第二页"
        t.on_new_layout()
        self.assertEqual(len(self.c.layout_choices()), n + 1)
        self.assertEqual(t.layout_var.get(), "第二页")
        t.on_duplicate_layout()
        self.assertEqual(len(self.c.layout_choices()), n + 2)
        t._ask_text = lambda title, initial="": "改名了"
        t.on_rename_layout()
        self.assertEqual(t.layout_var.get(), "改名了")
        t._confirm = lambda title, msg: True
        t.on_delete_layout()
        self.assertEqual(len(self.c.layout_choices()), n + 1)
        t.layout_box.current(0)
        t._on_layout_selected()
        self.assertEqual(self.c.active_layout_id, self.c.layout_choices()[0][0])

    def test_last_layout_cannot_be_deleted(self):
        t = self.tab
        t._confirm = lambda title, msg: True
        while len(self.c.layout_choices()) > 1:
            t.on_delete_layout()
        t.on_delete_layout()
        self.assertEqual(len(self.c.layout_choices()), 1)
        self.assertIn("至少", t.action_status_var.get())


class CardLibraryTests(TabTestBase):
    def card_event(self, widget, kind, x_root, y_root):
        return SimpleNamespace(x_root=x_root, y_root=y_root, x=0, y=0, widget=widget, state=0, kind=kind)

    def canvas_root_xy(self, lx, ly):
        """逻辑坐标 → 屏幕坐标（落在画布控件里）。"""
        wx, wy = self.widget_xy(lx, ly)
        cv = self.tab.canvas
        return cv.winfo_rootx() + wx, cv.winfo_rooty() + wy

    def first_card(self):
        for g in self.c.library_groups():
            if g["id"] != "mine" and g["cards"]:
                self.tab.lib.expand(g["id"])  # 内置分组默认收起：用前先显式展开，格子才会建出来
                return g, g["cards"][0]
        self.skipTest("没有可用卡片")

    def test_builtin_groups_collapsed_and_mine_expanded_by_default(self):
        t = self.tab
        t.lib.refresh(force=True)
        builtin = [g["id"] for g in self.c.library_groups() if g["builtin"]]
        self.assertTrue(builtin)
        for gid in builtin:
            self.assertFalse(t.lib.is_expanded(gid), gid)   # 内置分组默认收起
        self.assertTrue(t.lib.is_expanded("mine"))          # 用户分组默认展开
        # 收起的分组不建卡片格子 / 缩略图（此时「我的组件」是空的）
        self.assertEqual(t.lib._cell_of, {})
        self.assertEqual(t._thumbs, {})

    def test_groups_listed_and_each_has_header(self):
        t = self.tab
        t.lib.refresh(force=True)
        gids = [g["id"] for g in self.c.library_groups()]
        self.assertEqual(list(t.lib.headers), gids)
        self.assertEqual(gids, ["mine", "dashboard", "weather_time", "other"])
        self.assertEqual([t.lib.headers[g]["head"].winfo_children()[1].cget("text")
                          for g in gids[1:]], ["仪表盘", "天气与时间", "其他"])
        # 示例卡片并入「其他」，预设 / 类型卡片也都在前三个内置分组里
        other_ids = [k["id"] for k in next(g for g in self.c.library_groups() if g["id"] == "other")["cards"]]
        self.assertTrue(any(i.startswith("kind:") for i in other_ids))
        all_ids = [k["id"] for g in self.c.library_groups() for k in g["cards"]]
        self.assertTrue(any(i.startswith("preset:") for i in all_ids))
        self.assertNotIn("samples", gids)

    def test_thumbnails_cached_and_lazy(self):
        t = self.tab
        g, _card = self.first_card()                    # 只展开一个分组
        cards = g["cards"]
        self.assertTrue(cards)
        t.lib.fill_now()
        self.assertEqual(set(t._thumbs), {k["id"] for k in cards})
        made = len(t._thumbs)
        t.lib.refresh(force=True)  # 重建格子不重画缩略图（走缓存）
        t.lib.fill_now()
        self.assertEqual(len(t._thumbs), made)
        self.assertEqual(set(t._thumbs), {k["id"] for k in cards})

    def test_collapse_expand_and_remember(self):
        t = self.tab
        gid = next(g["id"] for g in self.c.library_groups() if g["id"] == "dashboard")
        self.assertFalse(t.lib.is_expanded(gid))        # 内置分组默认收起
        body = t.lib.headers[gid]["body"]
        self.assertEqual(body.winfo_manager(), "")
        t.lib.expand(gid)
        self.assertTrue(t.lib.is_expanded(gid))
        self.assertEqual(body.winfo_manager(), "grid")
        t.lib.toggle(gid)
        self.assertFalse(t.lib.is_expanded(gid))
        self.assertEqual(body.winfo_manager(), "")
        self.assertEqual(t.lib.headers[gid]["arrow"].cget("text"), "▸")
        self.assertIn(gid, self.c.ui_prefs()["collapsed"])  # 写进配置
        self.assertIn(gid, t._config()["ui"]["collapsed"])
        # 用保存下来的配置新开一个窗口：还是收起的
        cfg = t._config()
        t2 = studio_tab.StudioTab(
            self.root, studio_cfg=cfg, app_cfg={}, last_msgs={}, colors=COLORS, ui_scale=1.0,
            on_change=lambda *a: None, on_apply=lambda *a: None, on_push=lambda *a: None)
        self.addCleanup(t2.cancel_jobs)
        self.assertFalse(t2.lib.is_expanded(gid))
        t.lib.toggle(gid)
        self.assertEqual(body.winfo_manager(), "grid")
        self.assertNotIn(gid, self.c.ui_prefs()["collapsed"])

    def test_header_click_toggles(self):
        t = self.tab
        gid = next(g["id"] for g in self.c.library_groups() if g["id"] == "weather_time")
        self.assertFalse(t.lib.is_expanded(gid))        # 内置分组默认收起
        t.lib.headers[gid]["head"].event_generate("<Button-1>")
        self.assertTrue(t.lib.is_expanded(gid))         # 点一下展开
        t.lib.headers[gid]["head"].event_generate("<Button-1>")
        self.assertFalse(t.lib.is_expanded(gid))        # 再点一下收起

    def test_single_click_selects_but_does_not_insert(self):
        t = self.tab
        _g, card = self.first_card()
        n = len(self.c.elements())
        cell = t.lib._cell_of[card["id"]]
        t.lib._press(self.card_event(cell, "press", 5, 5), card)
        t.lib._release(self.card_event(cell, "release", 5, 5))
        self.assertEqual(len(self.c.elements()), n)
        self.assertEqual(t.lib.selected_card, card["id"])
        self.assertEqual(str(cell.cget("highlightbackground")), t._pal["accent"])

    def test_double_click_inserts_at_default_position(self):
        t = self.tab
        _g, card = self.first_card()
        n = len(self.c.elements())
        t.lib._double(card)
        self.assertGreater(len(self.c.elements()), n)
        self.assertTrue(self.c.selection)
        # 插入后选中新元素 → 属性在图层行下面展开
        self.assertEqual(t.sidebar_page, "library")
        self.assertEqual(t.layers.panel_row, self.c.selection[0])
        self.assertEqual(t.layers.panel.winfo_manager(), "grid")

    def test_drag_thumbnail_to_canvas_inserts_at_drop_position(self):
        t = self.tab
        self.c.apply_preset("blank")
        t.refresh()
        self.ensure_stage()
        _g, card = self.first_card()
        cell = t.lib._cell_of[card["id"]]
        sx, sy = cell.winfo_rootx() + 5, cell.winfo_rooty() + 5
        t.lib._press(self.card_event(cell, "press", sx, sy), card)
        tx, ty = self.canvas_root_xy(200, 150)
        t.lib._motion(self.card_event(cell, "motion", sx + 2, sy + 2))  # 没超过阈值：还不算拖
        self.assertFalse(t.lib.dragging)
        t.lib._motion(self.card_event(cell, "motion", tx, ty))
        self.assertTrue(t.lib.dragging)
        self.assertTrue(t.canvas.find_withtag("drop"))  # 画布上的放置预览框
        want = t.card_drop_origin(card, 200, 150)
        n = len(self.c.elements())
        t.lib._release(self.card_event(cell, "release", tx, ty))
        self.assertEqual(t.canvas.find_withtag("drop"), ())
        new = [e for e in self.c.elements()]
        self.assertGreater(len(new), n)
        self.assertEqual(sorted(self.c.selection), sorted(e["id"] for e in new))
        bx = min(e["x"] for e in new)
        by = min(e["y"] for e in new)
        self.assertEqual((bx, by), want)  # 松手位置 = 放置位置（卡片中心）

    def test_release_inside_sidebar_does_not_insert(self):
        t = self.tab
        _g, card = self.first_card()
        cell = t.lib._cell_of[card["id"]]
        sx, sy = cell.winfo_rootx() + 5, cell.winfo_rooty() + 5
        n = len(self.c.elements())
        t.lib._press(self.card_event(cell, "press", sx, sy), card)
        t.lib._motion(self.card_event(cell, "motion", sx + 40, sy + 40))
        self.assertTrue(t.lib.dragging)
        self.assertEqual(t.canvas.find_withtag("drop"), ())  # 没拖到画布上：没有预览框
        t.lib._release(self.card_event(cell, "release", sx + 40, sy + 40))
        self.assertEqual(len(self.c.elements()), n)

    def test_escape_cancels_drag(self):
        t = self.tab
        _g, card = self.first_card()
        cell = t.lib._cell_of[card["id"]]
        tx, ty = self.canvas_root_xy(100, 100)
        t.lib._press(self.card_event(cell, "press", 0, 0), card)
        t.lib._motion(self.card_event(cell, "motion", tx, ty))
        self.assertTrue(t.canvas.find_withtag("drop"))
        n = len(self.c.elements())
        self.key("Escape")
        self.assertFalse(t.lib.dragging)
        self.assertEqual(t.canvas.find_withtag("drop"), ())
        t.lib._release(self.card_event(cell, "release", tx, ty))
        self.assertEqual(len(self.c.elements()), n)

    def test_drop_origin_clamped_into_canvas(self):
        t = self.tab
        card = {"w": 100, "h": 50}
        self.assertEqual(t.card_drop_origin(card, -50, -50), (0, 0))
        self.assertEqual(t.card_drop_origin(card, 9999, 9999), (300, 250))

    def test_group_create_rename_delete(self):
        t = self.tab
        names = iter(["新分组A", "改名了"])
        t._ask_text = lambda title, initial="": next(names)
        n = len(self.c.library_groups())
        t.lib.on_new_group()
        gs = self.c.library_groups()
        self.assertEqual(len(gs), n + 1)
        g = next(g for g in gs if g["name"] == "新分组A")
        self.assertTrue(g["editable"])
        self.assertIn(g["id"], t.lib.headers)
        t.lib.on_rename_group(g["id"])
        self.assertIn("改名了", [x["name"] for x in self.c.library_groups()])
        t._confirm = lambda title, msg: True
        t.lib.on_delete_group(g["id"])
        self.assertEqual(len(self.c.library_groups()), n)
        self.assertNotIn(g["id"], t.lib.headers)

    def test_save_move_copy_delete_cards(self):
        t = self.tab
        self.add_rect()
        t._ask_text = lambda title, initial="": "我的卡"
        t.on_save_card()
        mine = next(g for g in self.c.library_groups() if g["id"] == "mine")
        card = next(k for k in mine["cards"] if k["name"] == "我的卡")
        t.on_back_to_library()  # 收起属性：新卡片出现在「我的组件」里
        self.assertIn(card["id"], t.lib._cell_of)
        # 移到新分组
        t._ask_text = lambda title, initial="": "分组B"
        t.lib.on_new_group()
        gid = next(g["id"] for g in self.c.library_groups() if g["name"] == "分组B")
        t.lib.move_card(card["id"], gid)
        self.assertIn(card["id"], [k["id"] for g in self.c.library_groups() if g["id"] == gid for k in g["cards"]])
        # 内置卡片复制到我的组件
        _g, builtin = self.first_card()
        n_mine = len(next(g for g in self.c.library_groups() if g["id"] == "mine")["cards"])
        t.lib.copy_to_mine(builtin["id"])
        self.assertEqual(len(next(g for g in self.c.library_groups() if g["id"] == "mine")["cards"]), n_mine + 1)
        # 删除用户卡片
        t.lib.delete_card(card["id"])
        self.assertNotIn(card["id"], [k["id"] for g in self.c.library_groups() for k in g["cards"]])

    def test_card_and_group_context_menus(self):
        t = self.tab
        self.add_rect()
        t._ask_text = lambda title, initial="": "我的卡"
        t.on_save_card()
        t._ask_text = lambda title, initial="": "分组B"
        t.lib.on_new_group()
        t.on_back_to_library()  # 收起属性（右键菜单只在库可见时用得到）
        mine = next(g for g in self.c.library_groups() if g["id"] == "mine")
        user_card = mine["cards"][0]
        m = t.lib.build_card_menu(user_card, "mine")
        labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
        self.assertEqual(labels, ["插入到画布", "编辑", "移动到分组", "删除"])
        sub = m.nametowidget(m.entrycget(2, "menu"))
        self.assertEqual([sub.entrycget(i, "label") for i in range(sub.index("end") + 1)], ["分组B"])
        g_builtin, builtin = self.first_card()
        m = t.lib.build_card_menu(builtin, g_builtin["id"])
        labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
        self.assertEqual(labels, ["插入到画布", "编辑", "复制到我的组件"])
        self.assertEqual(m.entrycget(1, "state"), "disabled")  # 内置卡片不能直接编辑
        gm = t.lib.build_group_menu(mine)
        self.assertEqual(gm.entrycget(0, "label"), "新建分组…")
        self.assertEqual(gm.entrycget(1, "state"), "normal")
        self.assertEqual(gm.entrycget(2, "state"), "disabled")  # 「我的组件」不能删
        builtin_group = next(g for g in self.c.library_groups() if not g["editable"])
        gm = t.lib.build_group_menu(builtin_group)
        self.assertEqual(gm.entrycget(1, "state"), "disabled")
        self.assertEqual(gm.entrycget(2, "state"), "disabled")

    def test_library_not_rebuilt_unless_signature_changes(self):
        t = self.tab
        t.lib.refresh(force=True)
        head = t.lib.headers["mine"]["head"]
        self.c.add_element("rect")
        t.on_back_to_library()
        t.refresh()
        self.assertIs(t.lib.headers["mine"]["head"], head)  # 元素改动不重建组件库
        self.c.create_group("新组")
        t.refresh()
        self.assertIsNot(t.lib.headers["mine"]["head"], head)  # 库变了才重建

    def test_basic_element_icons_in_library_top(self):
        t = self.tab
        for b in t.lib.add_btns.values():
            self.assertTrue(str(b).startswith(str(t.lib.outer)))
            self.assertTrue(b._tip_obj.text)
        self.assertEqual(t.lib.new_comp_btn.cget("text"), "＋ 新建组件")
        self.assertEqual(t.lib.new_group_btn.cget("text"), "＋ 新建分组")

    def test_grid_columns_follow_width_without_rebuild(self):
        t = self.tab
        self.first_card()                               # 展开一个有卡片的分组
        t.lib.fill_now()
        cells = dict(t.lib._cell_of)
        t.set_sidebar_width_px(t.S(440))
        self.pump_until(lambda: t.sidebar.winfo_width() == t.S(440), 100)
        t.lib._on_width()
        self.assertEqual(t.lib._cell_of, cells)  # 同一批格子，只是重排
        cols_wide = t.lib._cols
        t.set_sidebar_width_px(t.S(240))
        self.pump_until(lambda: t.sidebar.winfo_width() == t.S(240), 100)
        t.lib._on_width()
        self.assertLessEqual(t.lib._cols, cols_wide)


class CallbackTests(TabTestBase):
    def test_on_change_debounced_and_carries_render(self):
        self.add_rect()
        self.assertEqual(self.changes, [])
        self.pump_until(lambda: len(self.changes) >= 1, CHANGE_WAIT)
        self.assertEqual(len(self.changes), 1)
        cfg, res = self.changes[0]
        self.assertEqual(cfg["version"], 4)
        self.assertIn("preview", res)
        self.assertEqual(len(cfg["layouts"][cfg["active"]]["elements"]), len(self.c.elements()))

    def test_burst_of_edits_emits_once(self):
        el = self.add_rect()
        for x in range(30, 40):
            self.c.set_geometry(el["id"], x=x)
            self.tab.refresh()
        self.pump_until(lambda: len(self.changes) >= 1, CHANGE_WAIT)
        self.assertEqual(len(self.changes), 1)

    def test_flush_change_and_cancel_jobs_flush(self):
        self.add_rect()
        self.tab.flush_change()
        self.assertEqual(len(self.changes), 1)
        self.add_rect(50, 50)
        self.tab.cancel_jobs()
        self.assertEqual(len(self.changes), 2)
        self.assertIsNone(self.tab._change_job)

    def test_drag_does_not_emit_until_release(self):
        self.ensure_stage()
        el = self.add_rect(20, 30, 60, 40)
        self.tab.flush_change()
        self.changes.clear()
        self.c.set_snap(False)
        self.mouse("<ButtonPress-1>", 50, 50)
        self.mouse("<B1-Motion>", 60, 50, state=0x100)
        self.pump(CHANGE_WAIT)
        self.assertEqual(self.changes, [])
        self.mouse("<ButtonRelease-1>", 60, 50)
        self.pump_until(lambda: len(self.changes) >= 1, CHANGE_WAIT)
        self.assertEqual(len(self.changes), 1)
        cfg = self.changes[0][0]
        moved = [e for e in cfg["layouts"][cfg["active"]]["elements"] if e["id"] == el["id"]][0]
        self.assertEqual(moved["x"], 30)

    def test_poll_picks_up_isolation_changes(self):
        a = self.add_rect(20, 30, 40, 40)
        b = self.add_rect(100, 30, 40, 40)
        self.c.select([a["id"], b["id"]])
        self.c.group_selected()
        self.tab.refresh()
        self.c.enter_group(a["id"])
        self.pump_until(lambda: bool(self.tab.iso_banner.winfo_manager()), studio_tab.POLL_MS * 3)
        self.assertTrue(self.tab.iso_banner.winfo_manager())

    def test_poll_picks_up_external_controller_edits(self):
        n = len(self.tab.layers.order)
        self.c.add_element("rect")
        self.pump_until(lambda: len(self.tab.layers.order) == n + 1, studio_tab.POLL_MS * 3)
        self.assertEqual(len(self.tab.layers.order), n + 1)

    def test_push_calls_back_with_refresh_flag(self):
        self.tab.push_btn.invoke()
        self.tab.push_menu.invoke(0)
        self.assertEqual([r for _, r in self.pushes], [False, True])
        res = self.pushes[0][0]
        self.assertTrue(res["fresh"])
        self.assertTrue(res["fits_32k"])
        self.tab.on_push_clicked(refresh=True)
        self.assertEqual(len(self.pushes), 3)

    def test_push_blocked_when_too_big(self):
        orig = self.c.render

        def big(**kw):
            r = orig(**kw)
            r.update(fits_32k=False, size_bytes=40000)
            return r

        self.c.render = big
        self.tab.on_push_clicked()
        self.assertEqual(self.pushes, [])
        self.assertIn("32 KB", self.tab.action_status_var.get())

    def test_push_disabled_buttons_do_nothing(self):
        self.tab.set_push_enabled(False)
        self.tab.push_btn.invoke()
        self.assertEqual(self.pushes, [])
        self.tab.set_push_enabled(True)
        self.tab.push_btn.invoke()
        self.assertEqual(len(self.pushes), 1)

    def test_apply_callback(self):
        self.tab.on_apply_clicked()
        self.assertEqual(len(self.applies), 1)
        cfg, res = self.applies[0]
        self.assertEqual(cfg["version"], 4)
        self.assertIn("preview", res)

    def test_sync_external_config_no_on_change(self):
        cfg = self.c.to_config()
        cfg["layouts"][cfg["active"]]["name"] = "外部改名"
        self.tab.sync_external_config(cfg)
        self.pump(CHANGE_WAIT)
        self.assertEqual(self.changes, [])
        self.assertEqual(self.tab.layout_var.get(), "外部改名")

    def test_update_data_context_returns_render(self):
        res = self.tab.update_data_context(last_msgs={}, app_cfg={})
        self.assertIn("preview", res)
        self.assertIs(self.tab._last_res, res)

    def test_toggle_sidebar_callback(self):
        """工具栏按钮删了，但兼容回调还在：gui 仍可调用 on_toggle_sidebar_clicked。"""
        t = self.tab
        called = []
        t._on_toggle_sidebar = lambda: (called.append("t"), True)[1]
        self.assertIsNone(t.sidebar_btn)
        t.on_toggle_sidebar_clicked()
        self.assertEqual(called, ["t"])


class UiLayoutTests(TabTestBase):
    def test_flat_structure_no_left_right_panes_inside(self):
        """画布工坊自己没有左右栏：主区只有 工具条 + 画布 + 底栏，侧栏是单独的一条。"""
        t = self.tab
        for gone in ("body_pw", "left", "right", "multi_bar", "right_hdr", "tab_btns", "page_add", "page_mine",
                     "add_area", "card_scroll"):
            self.assertFalse(hasattr(t, gone), gone)
        self.assertTrue(str(t.toolbar).startswith(str(t.main)))
        self.assertTrue(str(t.canvas).startswith(str(t.main)))
        self.assertTrue(str(t.bottom).startswith(str(t.main)))
        self.assertFalse(str(t.sidebar).startswith(str(t.main)))
        # 独立弹窗：侧栏放在自己 frame 的最左列
        self.assertEqual(t.sidebar.winfo_manager(), "grid")
        self.assertEqual(int(t.sidebar.grid_info()["column"]), 0)
        self.assertEqual(int(t.main.grid_info()["column"]), 1)
        self.assertTrue(t.sidebar.winfo_x() < t.main.winfo_x())
        self.assertEqual(t.sidebar.winfo_width(), studio_tab.UI_LEFT[2])
        self.assertTrue(str(t.layers.inner).startswith(str(t.sidebar)))  # 图层常驻侧栏下半部
        self.assertTrue(str(t.layers.panel).startswith(str(t.layers.inner)))  # 属性面板就在图层列表里
        self.assertTrue(str(t.lib.outer).startswith(str(t.sidebar)))

    def test_embedded_sidebar_parent_is_left_to_caller(self):
        """给了 sidebar_parent：侧栏建在那下面，studio frame 里只剩主区，由调用方（gui）摆放侧栏。"""
        holder = __import__("tkinter").Frame(self.root)
        t2 = studio_tab.StudioTab(
            self.root, studio_cfg=None, app_cfg={}, last_msgs={}, colors=COLORS, ui_scale=1.0,
            on_change=lambda *a: None, on_apply=lambda *a: None, on_push=lambda *a: None, sidebar_parent=holder)
        self.addCleanup(t2.cancel_jobs)
        self.assertTrue(str(t2.sidebar).startswith(str(holder)))
        self.assertEqual(t2.sidebar.winfo_manager(), "")
        self.assertEqual(int(t2.main.grid_info()["column"]), 0)

    def test_sidebar_width_drag_draws_preview_line_and_applies_on_release(self):
        t = self.tab
        self.pump_until(lambda: t.sidebar.winfo_width() > 1, 100)
        w0 = t.sidebar.winfo_width()
        d = t._side_drag
        calls = []
        orig = t._on_canvas_configure
        t._on_canvas_configure = lambda *a: (calls.append(1), orig(*a))[1]
        photo_builds = t._photo_builds
        d.press(SimpleNamespace(x_root=t.side_sash.winfo_rootx(), y_root=10))
        self.assertTrue(d.dragging)
        self.assertEqual(d.line.winfo_class(), "Frame")
        for dx in (10, 40, 90):
            d.motion(SimpleNamespace(x_root=t.side_sash.winfo_rootx() + dx, y_root=10))
            self.pump()
        self.assertEqual(t.sidebar.winfo_width(), w0)  # 拖动过程中宽度不变，只有一条线在动
        self.assertEqual(t._photo_builds, photo_builds)
        self.assertEqual(t._ui["left_w"], studio_tab.UI_LEFT[2])  # 还没松手：偏好没变
        d.release()
        self.assertFalse(d.dragging)
        self.pump_until(lambda: t.sidebar.winfo_width() == w0 + 90, 200)
        self.assertEqual(t.sidebar.winfo_width(), w0 + 90)
        self.assertEqual(t._ui["left_w"], w0 + 90)
        self.assertEqual(t._config()["ui"]["left_w"], w0 + 90)
        self.assertEqual(self.c.ui_prefs()["left_w"], w0 + 90)
        # 缩到最小 / 最大会被夹住
        d.press(SimpleNamespace(x_root=t.side_sash.winfo_rootx(), y_root=10))
        d.motion(SimpleNamespace(x_root=t.side_sash.winfo_rootx() + 3000, y_root=10))
        d.release()
        self.assertEqual(t._ui["left_w"], studio_tab.UI_LEFT[1])
        d.press(SimpleNamespace(x_root=t.side_sash.winfo_rootx(), y_root=10))
        d.motion(SimpleNamespace(x_root=t.side_sash.winfo_rootx() - 3000, y_root=10))
        d.release()
        self.assertEqual(t._ui["left_w"], studio_tab.UI_LEFT[0])

    def test_sidebar_split_drag_applies_on_release_only(self):
        t = self.tab
        self.pump_until(lambda: t.side_body.winfo_height() > 1, 100)
        h = t.side_body.winfo_height()
        r0 = t._ui["sidebar_split"]
        self.assertAlmostEqual(r0, studio_tab.UI_SPLIT[2], places=2)
        top0 = t.top_area.winfo_height()
        d = t._vdrag
        d.press(SimpleNamespace(x_root=5, y_root=t.vsash.winfo_rooty()))
        self.assertTrue(d.dragging)
        d.motion(SimpleNamespace(x_root=5, y_root=t.vsash.winfo_rooty() - 120))
        self.pump()
        self.assertEqual(t.top_area.winfo_height(), top0)  # 拖动中上下两块不动
        self.assertEqual(t._ui["sidebar_split"], r0)
        d.release()
        self.pump_until(lambda: abs(t.top_area.winfo_height() - t._ui["sidebar_split"] * h) <= 2, 200)
        self.assertLess(t._ui["sidebar_split"], r0)
        self.assertAlmostEqual(t.top_area.winfo_height(), t._ui["sidebar_split"] * h, delta=2)
        self.assertEqual(self.c.ui_prefs()["sidebar_split"], t._ui["sidebar_split"])
        t.set_sidebar_split(5)  # 夹到 0.8
        self.assertEqual(t._ui["sidebar_split"], studio_tab.UI_SPLIT[1])
        t.set_sidebar_split(-1)
        self.assertEqual(t._ui["sidebar_split"], studio_tab.UI_SPLIT[0])

    def test_sidebar_prefs_persist_and_restore(self):
        t = self.tab
        t.set_sidebar_width_px(t.S(333))
        t.set_sidebar_split(0.5)
        t.flush_change()
        ui = self.changes[-1][0]["ui"]
        self.assertEqual((ui["left_w"], ui["sidebar_split"]), (333, 0.5))
        t2 = studio_tab.StudioTab(
            self.root, studio_cfg=t._config(), app_cfg={}, last_msgs={}, colors=COLORS, ui_scale=1.0,
            on_change=lambda *a: None, on_apply=lambda *a: None, on_push=lambda *a: None)
        self.addCleanup(t2.cancel_jobs)
        self.assertEqual((t2._ui["left_w"], t2._ui["sidebar_split"]), (333, 0.5))
        self.assertEqual(int(t2.sidebar.cget("width")), 333)

    def test_clean_ui_defaults_and_clamps(self):
        c = studio_tab.StudioTab._clean_ui
        self.assertEqual(c(None), {"left_w": studio_tab.UI_LEFT[2], "sidebar_split": studio_tab.UI_SPLIT[2],
                                   "collapsed": []})
        self.assertEqual(c({"left_w": 240})["left_w"], studio_tab.UI_LEFT[2])  # 旧版默认值当作没设
        self.assertEqual(c({"left_w": 9999})["left_w"], studio_tab.UI_LEFT[1])
        self.assertEqual(c({"left_w": 10})["left_w"], studio_tab.UI_LEFT[0])
        self.assertEqual(c({"sidebar_split": 0.01})["sidebar_split"], 0.2)
        self.assertEqual(c({"collapsed": ["a", "a", "b", 3]})["collapsed"], ["a", "b", "3"])
        self.assertEqual(c({"collapsed": "x"})["collapsed"], [])

    def test_toolbar_is_icon_buttons_with_tips(self):
        t = self.tab
        for b in (t.undo_btn, t.redo_btn, t.snap_btn, t.more_btn):
            self.assertTrue(str(b.cget("image")))
            self.assertTrue(b._tip_obj.text if hasattr(b, "_tip_obj") else True)
        for b in t.add_btns.values():
            self.assertTrue(b._tip_obj.text)
        self.assertEqual(t.snap_btn.winfo_class(), "TCheckbutton")

    def test_context_menu_items(self):
        t = self.tab
        self.add_rect()
        m = t._build_context_menu()
        labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
        for want in ("复制", "粘贴", "复制一份", "删除", "层级", "编组", "解组", "存为组件"):
            self.assertIn(want, labels)
        self.assertNotIn("拆成元素", labels)
        comps = self.c.component_choices()
        if comps:
            self.tab.on_insert_card(f"kind:{comps[0][0]}")
            m = t._build_context_menu()
            labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
            self.assertIn("拆成元素", labels)

    def test_action_bar_is_resident_and_greys_out(self):
        """对齐 6 + 分布 2 + 编组/解组 + 层级 4 常驻在属性区顶部，不可用置灰，不再时有时无。"""
        t = self.tab
        self.assertEqual((len(t.align_btns), len(t.dist_btns), len(t.z_btns)), (6, 2, 4))
        for b in [*t.align_btns.values(), *t.dist_btns.values(), *t.z_btns.values(), t.group_btn, t.ungroup_btn]:
            self.assertTrue(str(b).startswith(str(t.layers.panel_body)), b)
        self.assertTrue(str(t.save_card_btn).startswith(str(t.layers.panel_body)))
        self.assertTrue(str(t.collapse_btn).startswith(str(t.layers.panel_body)))
        a = self.add_rect(10, 10)
        dis = lambda b: b.instate(["disabled"])  # noqa: E731
        self.assertEqual(t.layers.panel.winfo_manager(), "grid")
        self.assertFalse(dis(t.align_btns["left"]))
        self.assertFalse(dis(t.z_btns["front"]))
        self.assertTrue(dis(t.dist_btns["h"]))
        self.assertTrue(dis(t.group_btn))
        self.assertTrue(dis(t.ungroup_btn))
        self.assertFalse(dis(t.save_card_btn))
        b = self.add_rect(100, 10)
        c3 = self.add_rect(180, 10)
        self.c.select([a["id"], b["id"], c3["id"]])
        t.refresh()
        self.assertFalse(dis(t.dist_btns["h"]))
        self.assertFalse(dis(t.group_btn))
        self.assertTrue(dis(t.ungroup_btn))
        t.group_btn.invoke()
        self.assertFalse(dis(t.ungroup_btn))
        self.c.clear_selection()
        t.refresh()
        for btn in [*t.align_btns.values(), *t.dist_btns.values(), *t.z_btns.values(), t.group_btn, t.ungroup_btn,
                    t.save_card_btn]:
            self.assertTrue(dis(btn))  # 没选中东西：全部置灰（动作条仍在，只是侧栏此时显示组件库）

    def test_toolbar_has_no_align_or_layer_buttons_on_top(self):
        t = self.tab
        for b in list(t.align_btns.values()) + list(t.z_btns.values()) + [t.group_btn, t.ungroup_btn]:
            self.assertFalse(str(b).startswith(str(t.toolbar)))

    def test_bottom_bar_has_no_apply_button(self):
        self.assertFalse(hasattr(self.tab, "apply_btn"))
        labels = [self.tab.layout_menu.entrycget(i, "label") for i in range(self.tab.layout_menu.index("end") + 1)
                  if self.tab.layout_menu.type(i) in ("command", "cascade")]
        self.assertIn("设为当前页", labels)

    def test_props_page_header_and_form(self):
        t = self.tab
        el = self.add_rect()
        self.assertEqual(t.collapse_btn.cget("text"), "收起 ▴")
        self.assertEqual(t.save_card_btn.cget("text"), "存为组件")
        self.assertTrue(str(t.insp).startswith(str(t.layers.panel_body)))
        self.assertIn(el["id"], t.layers.order)
        self.assertEqual(t.layers.panel.winfo_manager(), "grid")
        self.assertTrue(t._geom_entries)

    def test_save_selection_from_props_page(self):
        t = self.tab
        self.add_rect()
        t._ask_text = lambda title, initial="": "存的卡"
        t.save_card_btn.invoke()
        mine = next(g for g in self.c.library_groups() if g["id"] == "mine")
        self.assertIn("存的卡", [k["name"] for k in mine["cards"]])
        self.assertTrue(t.lib.is_expanded("mine"))


class SidebarTests(TabTestBase):
    def test_layer_rows_use_type_style_title_and_show_thumbnail(self):
        t = self.tab
        el = self.c.add_element("component", 20, 30, 100, 50, props={"kind": "models", "variant": "bars"})
        t.refresh()
        self.pump()
        row = t.layers.rows[el["id"]]
        self.assertEqual(row["name"].cget("text"), "模型排行 · 占比条")
        t._update_layer_thumbs()
        self.assertIn(el["id"], t._layer_thumbs)
        self.assertIsNotNone(row["photo"])                 # 行里贴上了裁剪出来的缩略图
        r = self.add_rect(150, 30)
        self.assertEqual(t.layers.rows[r["id"]]["name"].cget("text"), "矩形")

    def test_empty_layer_list_says_empty(self):
        t = self.tab
        t._ask_text = lambda title, initial="": "空布局"
        t.on_new_layout(None)
        self.pump()
        self.assertEqual(self.c.elements(), [])
        texts = [w.cget("text") for w in _walk(t.layers.inner) if w.winfo_class() == "Label"]
        self.assertIn("空", texts)                          # 空状态文字改成「空」

    def test_hover_highlight_is_two_way(self):
        t = self.tab
        el = self.add_rect(20, 30, 60, 40)
        t._on_layer_hover(el["id"])
        self.assertEqual(t.layers.hover, el["id"])
        self.assertTrue(t.canvas.find_withtag("ov"))       # 画布上画出悬停虚框
        t._on_layer_hover(None)
        self.assertIsNone(t.layers.hover)
        self.ensure_stage()
        x, y = self.widget_xy(50, 50)
        t._on_hover(SimpleNamespace(x=x, y=y))
        self.assertEqual(t.layers.hover, el["id"])         # 画布上悬停 → 图层行高亮
        t._on_leave()
        self.assertIsNone(t.layers.hover)

    def test_dash_settings_section_is_gone_but_compat_interface_remains(self):
        """侧栏「仪表盘设置」区（lib.dash / DashSettings）删除；dash_options 只留数据上下文兼容接口。"""
        t = self.tab
        self.assertFalse(hasattr(t.lib, "dash"))
        self.assertFalse(hasattr(studio_sidebar, "DashSettings"))
        self.assertEqual(t.dash_options["models_view"], "share")
        got = []
        t._on_dash_option = lambda k, v: got.append((k, v))
        t.on_dash_option("models_view", "speed")
        self.assertEqual(t.dash_options["models_view"], "speed")
        self.assertEqual(got, [("models_view", "speed")])
        t.on_dash_option("no_such_key", "x")                     # 未知键忽略，也不回调
        self.assertEqual(got, [("models_view", "speed")])

    def test_set_dash_options_updates_context_without_callback(self):
        t = self.tab
        got = []
        t._on_dash_option = lambda k, v: got.append((k, v))
        t.set_dash_options({"primary": "total", "calendar": True, "models_view": "share",
                            "speed_window": "month", "refresh_min": 10,
                            "dash_layout": "lay1", "dash_layouts": [("lay1", "布局一")]})
        opts = t.dash_options
        self.assertEqual((opts["primary"], opts["calendar"]), ("total", True))
        self.assertEqual((opts["models_view"], opts["speed_window"]), ("share", "month"))
        self.assertEqual(opts["refresh_min"], 10)
        self.assertEqual(got, [])                                # gui 回推不触发 on_dash_option
        t.set_dash_options(None)                                 # 垃圾输入不改已有值
        self.assertEqual(t.dash_options["primary"], "total")


_HAS_EDIT = hasattr(__import__("studio_editor").EditorController, "begin_component_edit")


@unittest.skipUnless(_HAS_EDIT, "controller 还没有组件编辑模式")
class ComponentEditTests(TabTestBase):
    def test_enter_save_and_return_to_mine_tab(self):
        t = self.tab
        n = len(self.c.library_cards())
        t.on_new_component()
        self.pump()
        self.assertTrue(t.editing_component)
        self.assertEqual(t.edit_bar.winfo_manager(), "grid")
        self.assertEqual(t.toolbar.winfo_manager(), "")
        self.assertEqual(t.comp_w_var.get(), "190")
        self.assertTrue(t.push_btn.instate(["disabled"]))
        self.assertTrue(t.lib.new_comp_btn.instate(["disabled"]))
        self.assertIn("组件编辑中", t.render_status_var.get())
        self.assertEqual(t._canvas_dims(), (190, 90))
        t.add_btns["rect"].invoke()
        t.comp_name_var.set("我的新组件")
        t.on_save_component()
        self.pump()
        self.assertFalse(t.editing_component)
        self.assertTrue(t.lib.is_expanded("mine"))
        self.assertEqual(len(self.c.library_cards()), n + 1)
        self.assertEqual(t.lib.new_comp_btn.instate(["disabled"]), False)
        self.assertEqual(t.toolbar.winfo_manager(), "grid")
        self.assertTrue(t.push_btn.instate(["!disabled"]))
        self.assertEqual(t._canvas_dims(), (400, 300))

    def test_size_fields_resize_canvas(self):
        t = self.tab
        t.on_new_component()
        t.comp_w_var.set("220")
        t.comp_h_var.set("100")
        t._commit_comp_size()
        self.assertEqual(self.c.canvas_size, (220, 100))
        self.assertEqual(t._canvas_dims(), (220, 100))

    def test_cancel_restores_screen(self):
        t = self.tab
        n = len(self.c.elements())
        t.on_new_component()
        t.add_btns["rect"].invoke()
        t._confirm = lambda title, msg: True
        t.on_cancel_component()
        self.assertFalse(t.editing_component)
        self.assertEqual(len(self.c.elements()), n)

    def test_push_blocked_while_editing(self):
        t = self.tab
        t.on_new_component()
        t.on_push_clicked()
        self.assertEqual(self.pushes, [])
        t.set_push_enabled(True)
        self.assertTrue(t.push_btn.instate(["disabled"]))

    def test_edit_user_card_from_context_menu(self):
        t = self.tab
        self.add_rect()
        t._ask_text = lambda title, initial="": "要编辑的"
        t.on_save_card()
        mine = next(g for g in self.c.library_groups() if g["id"] == "mine")
        card = next(k for k in mine["cards"] if k["name"] == "要编辑的")
        m = t.lib.build_card_menu(card, "mine")
        self.assertEqual(m.entrycget(1, "state"), "normal")
        m.invoke(1)
        self.assertTrue(t.editing_component)
        self.assertEqual(t.comp_name_var.get(), "要编辑的")


_HAS_CLASSIC = "classic" in dict(__import__("studio_model").ELEMENT_TYPES)


@unittest.skipUnless(_HAS_CLASSIC, "没有 classic 元素")
class ClassicTests(TabTestBase):
    def test_classic_has_no_handles_and_disabled_wh(self):
        t = self.tab
        el = self.c.add_element("classic", props={"panel": "tokens"})
        t.refresh()
        t._draw_overlay()
        rects = [i for i in t.canvas.find_withtag("ov") if t.canvas.type(i) == "rectangle"]
        self.assertEqual(len(rects), 1)  # 只有选择框，没有 8 个手柄
        self.assertTrue(t._geom_entries["w"].instate(["disabled"]))
        self.assertTrue(t._geom_entries["h"].instate(["disabled"]))
        self.assertFalse(t._geom_entries["x"].instate(["disabled"]))
        self.assertFalse(hasattr(t, "explode_btn") and t.explode_btn.winfo_exists())
        texts = [w.cget("text") for w in _walk(t.insp) if w.winfo_class() == "Label"]
        self.assertNotIn(studio_tab.HINT_CLASSIC, texts)       # 「Alt / 只能移动」的灰字说明已删除
        m = t._build_context_menu()
        labels = [m.entrycget(i, "label") for i in range(m.index("end") + 1) if m.type(i) != "separator"]
        self.assertNotIn("拆成元素", labels)


if __name__ == "__main__":
    unittest.main()
