"""EditorController 单元测试（不依赖界面库）。"""
from __future__ import annotations

import importlib
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import studio_editor as se  # noqa: E402
import studio_model as sm  # noqa: E402


def _el(eid, x, y, w, h, type_="rect", **kw):
    d = {"id": eid, "type": type_, "x": x, "y": y, "w": w, "h": h, "props": {}}
    d.update(kw)
    return d


def make(elements=None, **kw):
    cfg = {"version": 4, "active": "main",
           "layouts": {"main": {"name": "主", "elements": elements or []}}}
    cfg.update(kw)
    return se.EditorController(cfg)


def _module_ok(name):
    try:
        importlib.import_module(name)
        return True
    except Exception:
        return False


HAS_RENDER = _module_ok("studio_render") and _module_ok("studio_canvas")


def geo(c, eid):
    e = c.get(eid)
    return (e["x"], e["y"], e["w"], e["h"])


class BasicTests(unittest.TestCase):
    def test_default_controller(self):
        c = se.EditorController()
        self.assertTrue(c.elements())
        self.assertEqual(c.to_config()["version"], 4)

    def test_add_update_delete(self):
        c = make()
        v0 = c.version
        e = c.add_element("text")
        self.assertGreater(c.version, v0)
        self.assertEqual((e["x"], e["y"], e["w"], e["h"]), (140, 140, 120, 20))
        self.assertEqual(c.selection, [e["id"]])
        self.assertTrue(c.update_props(e["id"], {"size": 24, "bogus": 1}))
        self.assertEqual(c.get(e["id"])["props"]["size"], 24)
        self.assertNotIn("bogus", c.get(e["id"])["props"])
        self.assertFalse(c.update_props(e["id"], {"size": 24}))
        self.assertTrue(c.set_geometry(e["id"], x=5, w=2))
        self.assertEqual(geo(c, e["id"]), (5, 140, 4, 20))
        self.assertTrue(c.set_meta(e["id"], name="标题", hidden=True))
        self.assertEqual(c.get(e["id"])["name"], "标题")
        self.assertEqual(c.delete_selected(), 1)
        self.assertEqual(c.elements(), [])
        with self.assertRaises(ValueError):
            c.add_element("nope")

    def test_elements_returns_copy(self):
        c = make([_el("a", 0, 0, 10, 10)])
        c.elements()[0]["x"] = 99
        self.assertEqual(geo(c, "a")[0], 0)

    def test_locked_cannot_geometry_or_drag(self):
        c = make([_el("a", 10, 10, 50, 20, locked=True)])
        self.assertFalse(c.set_geometry("a", x=0))
        c.select(["a"])
        self.assertEqual(c.hit_test(50, 20)[0], "a")
        self.assertIn(c.hit_test(50, 20)[1], (None, "move"))
        self.assertEqual(c.begin_drag(20, 15), "move")
        c.update_drag(60, 60)
        self.assertFalse(c.end_drag())
        self.assertEqual(geo(c, "a"), (10, 10, 50, 20))
        self.assertFalse(c.nudge(5, 5))
        self.assertTrue(c.set_meta("a", name="x"))


class SelectionTests(unittest.TestCase):
    def test_group_click_selects_group(self):
        c = make([_el("a", 0, 0, 20, 20, group="g"), _el("b", 100, 0, 20, 20, group="g"),
                  _el("c", 200, 0, 20, 20)])
        c.begin_drag(10, 10)
        self.assertEqual(c.selection, ["a", "b"])
        c.end_drag()
        self.assertEqual(c.selection_bbox(), (0, 0, 120, 20))
        c.select(["c"])
        self.assertEqual(c.selection, ["c"])
        c.select(["a"], additive=True)
        self.assertEqual(c.selection, ["a", "b", "c"])
        c.select(["a"], additive=True)
        self.assertEqual(c.selection, ["c"])

    def test_click_selected_keeps_selection(self):
        c = make([_el("a", 0, 0, 20, 20), _el("b", 100, 0, 20, 20)])
        c.select_all()
        self.assertEqual(c.begin_drag(10, 10), "move")
        self.assertEqual(c.selection, ["a", "b"])
        c.end_drag()

    def test_marquee_selects_on_intersection(self):
        c = make([_el("a", 10, 10, 20, 20), _el("b", 100, 100, 20, 20), _el("c", 15, 15, 100, 100)])
        self.assertEqual(c.begin_drag(0, 0), "marquee")
        c.update_drag(5, 5)
        self.assertEqual(c.selection, [])
        c.update_drag(25, 25)           # 只碰到一角也算
        self.assertEqual(c.selection, ["a", "c"])
        c.update_drag(50, 50)
        self.assertEqual(c.selection, ["a", "c"])
        self.assertEqual(c.marquee, (0, 0, 50, 50))
        c.update_drag(130, 130)
        self.assertEqual(c.selection, ["a", "b", "c"])
        c.end_drag()
        self.assertIsNone(c.marquee)
        self.assertFalse(c.can_undo())

    def test_marquee_group_and_hidden(self):
        c = make([_el("a", 10, 10, 20, 20, group="g"), _el("b", 300, 200, 20, 20, group="g"),
                  _el("h", 40, 40, 10, 10, hidden=True)])
        c.begin_drag(0, 0)
        c.update_drag(60, 60)
        self.assertEqual(c.selection, ["a", "b"])

    def test_blank_click_clears(self):
        c = make([_el("a", 0, 0, 20, 20)])
        c.select(["a"])
        c.begin_drag(300, 250)
        self.assertEqual(c.selection, [])
        c.end_drag()

    def test_additive_click_toggles(self):
        c = make([_el("a", 0, 0, 20, 20), _el("b", 100, 0, 20, 20)])
        c.select(["a"])
        self.assertEqual(c.begin_drag(110, 10, additive=True), "move")
        self.assertEqual(c.selection, ["a", "b"])
        c.end_drag()
        self.assertIsNone(c.begin_drag(110, 10, additive=True))
        self.assertEqual(c.selection, ["a"])

    def test_hit_test_top_most_and_handles(self):
        c = make([_el("a", 0, 0, 100, 100), _el("b", 50, 50, 100, 100)])
        self.assertEqual(c.hit_test(60, 60), ("b", None))
        self.assertEqual(c.hit_test(10, 10), ("a", None))
        self.assertEqual(c.hit_test(300, 250), (None, None))
        c.select(["b"])
        self.assertEqual(c.hit_test(60, 60), ("b", "move"))
        self.assertEqual(c.hit_test(150, 150), ("b", "se"))
        self.assertEqual(c.hit_test(50, 50), ("b", "nw"))
        self.assertEqual(c.hit_test(100, 50), ("b", "n"))
        self.assertEqual(c.hit_test(50, 100), ("b", "w"))
        c.select_all()  # 两个独立元素：没有手柄
        self.assertNotEqual(c.hit_test(150, 150)[1], "se")

    def test_hidden_not_hit(self):
        c = make([_el("a", 0, 0, 100, 100, hidden=True)])
        self.assertEqual(c.hit_test(10, 10), (None, None))

    def test_thin_line_is_hittable(self):
        c = make([_el("l", 10, 50, 100, 1, "line")])
        self.assertEqual(c.hit_test(50, 52)[0], "l")


class DragTests(unittest.TestCase):
    def test_move_with_grid_snap(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.select(["a"])
        self.assertEqual(c.begin_drag(110, 110), "move")
        self.assertTrue(c.update_drag(113, 110))
        self.assertEqual(geo(c, "a")[:2], (104, 100))
        c.end_drag()

    def test_move_guides_and_alt(self):
        c = make([_el("a", 100, 100, 50, 20), _el("o", 200, 50, 40, 40)])
        c.select(["a"])
        c.begin_drag(110, 110)
        c.update_drag(159, 110)  # x=149, 右边缘 199 -> 吸附到 200
        self.assertEqual(geo(c, "a")[:2], (150, 100))
        self.assertIn(("v", 200), c.drag_guides)
        c.update_drag(159, 110, alt=True)
        self.assertEqual(geo(c, "a")[0], 149)
        self.assertEqual(c.drag_guides, [])
        c.end_drag()
        self.assertEqual(c.drag_guides, [])

    def test_canvas_edge_and_center_guides(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.select(["a"])
        c.begin_drag(110, 110)
        c.update_drag(110 - 98, 110)  # x=2 -> 吸附到 0
        self.assertEqual(geo(c, "a")[0], 0)
        self.assertIn(("v", 0), c.drag_guides)
        c.update_drag(110 + 77, 110 + 41)  # 中心 x=202 -> 200 ; 中心 y=151 -> 150
        self.assertEqual(geo(c, "a")[:2], (175, 140))
        self.assertIn(("v", 200), c.drag_guides)
        self.assertIn(("h", 150), c.drag_guides)
        c.end_drag()

    def test_snap_disabled(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        c.begin_drag(110, 110)
        c.update_drag(113, 111)
        self.assertEqual(geo(c, "a")[:2], (103, 101))
        c.end_drag()

    def test_shift_locks_axis(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        c.begin_drag(110, 110)
        c.update_drag(130, 115, shift=True)
        self.assertEqual(geo(c, "a")[:2], (120, 100))
        c.end_drag()

    def test_drag_single_undo_step(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        c.begin_drag(110, 110)
        for i in range(1, 6):
            c.update_drag(110 + i * 3, 110)
        self.assertTrue(c.end_drag())
        self.assertEqual(geo(c, "a")[0], 115)
        self.assertTrue(c.undo())
        self.assertEqual(geo(c, "a")[0], 100)
        self.assertFalse(c.can_undo())
        self.assertTrue(c.redo())
        self.assertEqual(geo(c, "a")[0], 115)

    def test_click_without_move_no_undo(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.begin_drag(110, 110)
        self.assertFalse(c.end_drag())
        self.assertFalse(c.can_undo())

    def test_group_move(self):
        c = make([_el("a", 0, 0, 20, 20, group="g"), _el("b", 100, 0, 20, 20, group="g")])
        c.set_snap(False)
        c.begin_drag(10, 10)
        c.update_drag(20, 30)
        self.assertEqual((geo(c, "a")[:2], geo(c, "b")[:2]), ((10, 20), (110, 20)))
        c.end_drag()

    def test_resize_single(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        self.assertEqual(c.begin_drag(150, 120), "resize:se")
        c.update_drag(170, 130)
        self.assertEqual(geo(c, "a"), (100, 100, 70, 30))
        c.update_drag(0, 0)
        self.assertEqual(geo(c, "a"), (100, 100, 4, 4))
        c.end_drag()
        self.assertTrue(c.undo())
        self.assertEqual(geo(c, "a"), (100, 100, 50, 20))

    def test_resize_nw_and_edge(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        self.assertEqual(c.begin_drag(100, 100), "resize:nw")
        c.update_drag(90, 95)
        self.assertEqual(geo(c, "a"), (90, 95, 60, 25))
        c.end_drag()

    def test_resize_shift_keeps_ratio(self):
        c = make([_el("a", 100, 100, 50, 20)])
        c.set_snap(False)
        c.select(["a"])
        c.begin_drag(150, 120)
        c.update_drag(200, 125, shift=True)  # 宽 100 -> 比例 2.0
        self.assertEqual(geo(c, "a"), (100, 100, 100, 40))
        c.end_drag()

    def test_resize_group_scales_members(self):
        c = make([_el("a", 0, 0, 100, 20, group="g"), _el("b", 100, 0, 100, 20, group="g")])
        c.set_snap(False)
        c.select(["a"])
        self.assertEqual(c.begin_drag(200, 20), "resize:se")
        c.update_drag(400, 40)
        self.assertEqual(geo(c, "a"), (0, 0, 200, 40))
        self.assertEqual(geo(c, "b"), (200, 0, 200, 40))
        c.update_drag(0, 0)
        for i in "ab":
            self.assertGreaterEqual(geo(c, i)[2], 4)
            self.assertGreaterEqual(geo(c, i)[3], 4)
        c.end_drag()
        self.assertTrue(c.undo())
        self.assertEqual(geo(c, "b"), (100, 0, 100, 20))

    def test_resize_locked_group_disallowed(self):
        c = make([_el("a", 0, 0, 100, 20, group="g", locked=True), _el("b", 100, 0, 100, 20, group="g")])
        c.select(["a"])
        self.assertNotEqual(c.hit_test(200, 20)[1], "se")

    def test_resize_snaps_to_guide(self):
        c = make([_el("a", 100, 100, 50, 20), _el("o", 200, 0, 20, 20)])
        c.select(["a"])
        c.begin_drag(150, 120)
        c.update_drag(198, 120)  # 右边缘 198 -> 200
        self.assertEqual(geo(c, "a")[2], 100)
        self.assertIn(("v", 200), c.drag_guides)
        c.end_drag()

    def test_nudge_coalesces(self):
        c = make([_el("a", 10, 10, 20, 20)])
        c.select(["a"])
        for _ in range(3):
            self.assertTrue(c.nudge(1, 0))
        self.assertEqual(geo(c, "a")[0], 13)
        self.assertTrue(c.undo())
        self.assertEqual(geo(c, "a")[0], 10)
        self.assertFalse(c.can_undo())


class ArrangeTests(unittest.TestCase):
    def test_align_multi(self):
        c = make([_el("a", 10, 10, 20, 20), _el("b", 100, 50, 40, 10), _el("c", 60, 90, 10, 10)])
        c.select_all()
        c.align("left")
        self.assertEqual([geo(c, i)[0] for i in "abc"], [10, 10, 10])
        c.align("right")
        self.assertEqual([geo(c, i)[0] + geo(c, i)[2] for i in "abc"], [50, 50, 50])
        c.align("top")
        self.assertEqual({geo(c, i)[1] for i in "abc"}, {10})
        c.align("vmiddle")
        self.assertEqual({geo(c, i)[1] + geo(c, i)[3] / 2 for i in "abc"}, {20.0})
        c.align("bottom")
        self.assertEqual({geo(c, i)[1] + geo(c, i)[3] for i in "abc"}, {30})
        c.align("hcenter")
        self.assertEqual({geo(c, i)[0] + geo(c, i)[2] / 2 for i in "abc"}, {30.0})

    def test_align_single_to_canvas(self):
        c = make([_el("a", 10, 10, 100, 20)])
        c.select(["a"])
        c.align("hcenter")
        c.align("bottom")
        self.assertEqual(geo(c, "a"), (150, 280, 100, 20))
        c.align("left")
        c.align("top")
        self.assertEqual(geo(c, "a")[:2], (0, 0))

    def test_align_group_as_unit(self):
        c = make([_el("a", 10, 10, 20, 20, group="g"), _el("b", 60, 10, 20, 20, group="g")])
        c.select(["a"])
        c.align("left")
        self.assertEqual((geo(c, "a")[0], geo(c, "b")[0]), (0, 50))

    def test_distribute(self):
        c = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10), _el("c", 100, 0, 10, 10)])
        c.select_all()
        self.assertTrue(c.distribute("h"))
        self.assertEqual([geo(c, i)[0] for i in "abc"], [0, 50, 100])
        c2 = make([_el("a", 0, 0, 10, 10), _el("b", 0, 20, 10, 10)])
        c2.select_all()
        self.assertFalse(c2.distribute("v"))
        c3 = make([_el("a", 0, 0, 10, 10), _el("b", 0, 5, 10, 20), _el("c", 0, 100, 10, 10)])
        c3.select_all()
        c3.distribute("v")
        a, b, cc = (geo(c3, i) for i in "abc")
        self.assertEqual(b[1] - (a[1] + a[3]), cc[1] - (b[1] + b[3]))

    def test_z_order(self):
        c = make([_el(i, 0, 0, 10, 10) for i in "abcd"])
        ids = lambda: [e["id"] for e in c.elements()]  # noqa: E731
        c.select(["b"])
        c.bring_to_front()
        self.assertEqual(ids(), ["a", "c", "d", "b"])
        c.send_to_back()
        self.assertEqual(ids(), ["b", "a", "c", "d"])
        c.bring_forward()
        self.assertEqual(ids(), ["a", "b", "c", "d"])
        c.send_backward()
        c.send_backward()
        self.assertEqual(ids(), ["b", "a", "c", "d"])
        c.select(["a", "c"])
        c.bring_forward()
        self.assertEqual(ids(), ["b", "d", "a", "c"])
        c.bring_to_front()
        self.assertFalse(c.bring_to_front())

    def test_group_ungroup(self):
        c = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10), _el("c", 40, 0, 10, 10)])
        c.select(["a", "b"])
        self.assertIsNone(make([_el("a", 0, 0, 5, 5)]).group_selected())
        gid = c.group_selected()
        self.assertTrue(gid)
        self.assertEqual(c.get("a")["group"], gid)
        c.select(["a"])
        self.assertEqual(c.selection, ["a", "b"])
        self.assertTrue(c.ungroup_selected())
        c.select(["a"])
        self.assertEqual(c.selection, ["a"])
        self.assertFalse(c.ungroup_selected())


class ClipboardTests(unittest.TestCase):
    def test_duplicate(self):
        c = make([_el("a", 10, 10, 20, 20, group="g"), _el("b", 40, 10, 20, 20, group="g")])
        c.select(["a"])
        ids = c.duplicate_selected()
        self.assertEqual(len(ids), 2)
        self.assertEqual(c.selection, ids)
        self.assertEqual(geo(c, ids[0]), (18, 18, 20, 20))
        gs = {c.get(i)["group"] for i in ids}
        self.assertEqual(len(gs), 1)
        self.assertNotIn(c.get("a")["group"], gs)
        self.assertEqual(len(c.elements()), 4)
        c.undo()
        self.assertEqual(len(c.elements()), 2)

    def test_copy_paste(self):
        c = make([_el("a", 10, 10, 20, 20)])
        self.assertEqual(c.paste(), [])
        c.select(["a"])
        self.assertTrue(c.copy_selected())
        p1 = c.paste()
        p2 = c.paste()
        self.assertEqual(geo(c, p1[0])[:2], (18, 18))
        self.assertEqual(geo(c, p2[0])[:2], (26, 26))
        self.assertEqual(len({"a", p1[0], p2[0]}), 3)
        self.assertEqual(c.selection, p2)
        c.delete_selected()
        self.assertEqual(len(c.elements()), 2)


class UndoTests(unittest.TestCase):
    def test_undo_redo(self):
        c = make()
        e = c.add_element("text")
        c.update_props(e["id"], {"size": 24})
        self.assertTrue(c.undo())
        self.assertEqual(c.get(e["id"])["props"]["size"], 14)
        self.assertTrue(c.undo())
        self.assertEqual(c.elements(), [])
        self.assertFalse(c.undo())
        self.assertTrue(c.can_redo())
        self.assertTrue(c.redo())
        self.assertTrue(c.redo())
        self.assertFalse(c.redo())
        self.assertEqual(c.get(e["id"])["props"]["size"], 24)

    def test_new_action_clears_redo(self):
        c = make()
        c.add_element("text")
        c.undo()
        c.add_element("rect")
        self.assertFalse(c.can_redo())

    def test_coalesce_key(self):
        c = make()
        e = c.add_element("text")
        for s in (16, 20, 24):
            c.update_props(e["id"], {"size": s}, coalesce_key="size")
        c.update_props(e["id"], {"bold": True})
        c.update_props(e["id"], {"size": 28}, coalesce_key="size")
        c.undo()
        self.assertEqual(c.get(e["id"])["props"]["size"], 24)
        c.undo()
        self.assertEqual(c.get(e["id"])["props"]["bold"], False)
        c.undo()
        self.assertEqual(c.get(e["id"])["props"]["size"], 14)
        c.undo()
        self.assertEqual(c.elements(), [])

    def test_limit_100(self):
        c = make()
        for _ in range(120):
            c.add_element("rect")
        n = 0
        while c.undo():
            n += 1
        self.assertEqual(n, 100)
        self.assertEqual(len(c.elements()), 20)

    def test_load_config_resets_history(self):
        c = make()
        c.add_element("rect")
        c.load_config(c.to_config())
        self.assertFalse(c.can_undo())
        self.assertEqual(c.selection, [])


class CardTests(unittest.TestCase):
    def test_builtin_listed_first_and_undeletable(self):
        c = make()
        cards = c.library_cards()
        self.assertTrue(cards and cards[0]["builtin"])
        self.assertFalse(c.delete_card(cards[0]["id"]))

    def test_save_and_insert(self):
        c = make([_el("a", 30, 40, 20, 20, group="g"), _el("b", 60, 50, 30, 10, group="g"),
                  _el("z", 300, 200, 10, 10)])
        self.assertIsNone(c.save_selection_as_card("x"))
        c.select(["a"])
        card = c.save_selection_as_card("我的卡")
        self.assertEqual((card["w"], card["h"], card["builtin"]), (60, 20, False))
        self.assertEqual([x["id"] for x in c.library_cards() if not x["builtin"]], [card["id"]])
        saved = c.to_config()["library"][0]
        self.assertEqual(sorted((e["x"], e["y"]) for e in saved["elements"]), [(0, 0), (30, 10)])
        ids = c.insert_card(card["id"], 100, 100)
        self.assertEqual(len(ids), 2)
        self.assertEqual(c.selection, ids)
        self.assertEqual(sorted(geo(c, i)[:2] for i in ids), [(100, 100), (130, 110)])
        self.assertEqual(len({c.get(i)["group"] for i in ids}), 1)
        self.assertIsNotNone(c.get(ids[0])["group"])
        ids2 = c.insert_card(card["id"])
        self.assertEqual(len(set(ids) | set(ids2)), 4)
        self.assertEqual(min(geo(c, i)[0] for i in ids2), (400 - 60) // 2)
        self.assertEqual(min(geo(c, i)[1] for i in ids2), (300 - 20) // 2)
        self.assertEqual(c.insert_card("nope"), [])
        self.assertTrue(c.delete_card(card["id"]))
        self.assertEqual([x for x in c.library_cards() if not x["builtin"]], [])
        self.assertTrue(c.undo())
        self.assertEqual(len([x for x in c.library_cards() if not x["builtin"]]), 1)

    def test_insert_builtin(self):
        c = make()
        card = c.library_cards()[0]
        ids = c.insert_card(card["id"])
        self.assertTrue(ids)
        self.assertEqual(sorted(set(c.selection)), sorted(ids))
        bx, by, bw, bh = c.selection_bbox()
        self.assertEqual(bw, card["w"])
        self.assertLessEqual(bh, card["h"])

    def test_card_roundtrip_in_config(self):
        c = make([_el("a", 0, 0, 20, 20)])
        c.select(["a"])
        c.save_selection_as_card("k")
        c2 = se.EditorController(c.to_config())
        self.assertEqual(len([x for x in c2.library_cards() if not x["builtin"]]), 1)


class LayoutTests(unittest.TestCase):
    def test_layout_crud(self):
        c = make([_el("a", 0, 0, 10, 10)])
        self.assertEqual(c.layout_choices(), [("main", "主")])
        self.assertFalse(c.delete_layout("main"))
        lid = c.new_layout("新的")
        self.assertEqual(c.active_layout_id, "main")
        self.assertEqual(len(c.layout_choices()), 2)
        self.assertTrue(c.set_active_layout(lid))
        self.assertEqual(c.elements(), [])
        pid = c.preset_choices()[-1][0]
        c2 = c.new_layout("带预设", preset_id=pid)
        c.set_active_layout(c2)
        self.assertEqual(bool(c.elements()), bool(__import__("studio_presets").PRESETS[pid]["elements"]))
        dup = c.duplicate_layout("main")
        self.assertEqual(len(c.layout_choices()), 4)
        c.set_active_layout(dup)
        self.assertEqual(len(c.elements()), 1)
        self.assertTrue(c.rename_layout(dup, "改名"))
        self.assertIn((dup, "改名"), c.layout_choices())
        self.assertTrue(c.delete_layout(dup))
        self.assertNotEqual(c.active_layout_id, dup)
        self.assertFalse(c.set_active_layout("nope"))

    def test_push_layout_is_independent_of_active_and_survives_delete(self):
        c = make([_el("a", 0, 0, 10, 10)])
        self.assertEqual(c.to_config()["push_layout"], "main")
        lid = c.new_layout("新的")
        c.set_active_layout(lid)                              # 工坊切到别的画布：推送目标不变
        self.assertEqual(c.to_config()["push_layout"], "main")
        self.assertEqual(se.EditorController(c.to_config()).to_config()["push_layout"], "main")
        c.set_active_layout("main")
        c.set_active_layout(lid)
        self.assertTrue(c.delete_layout("main"))               # 删掉推送中的布局：回落到剩下的第一个
        self.assertEqual(c.to_config()["push_layout"], lid)
        c.undo()
        self.assertEqual(c.to_config()["push_layout"], "main")

    def test_apply_preset_undoable(self):
        c = make([_el("a", 0, 0, 10, 10)])
        pid = [p for p, _ in c.preset_choices() if p != "blank"][0]
        self.assertTrue(c.apply_preset(pid))
        self.assertTrue(len(c.elements()) > 0)
        c.apply_preset("blank")
        self.assertEqual(c.elements(), [])
        self.assertFalse(c.apply_preset("nope"))
        c.undo()
        c.undo()
        self.assertEqual([e["id"] for e in c.elements()], ["a"])

    def test_config_roundtrip(self):
        c = make([_el("a", 5, 6, 20, 20, "text", group="g", name="n")], refresh_min=15)
        cfg = c.to_config()
        self.assertEqual(cfg["refresh_min"], 15)
        c2 = se.EditorController(cfg)
        self.assertEqual(c2.to_config(), cfg)
        cfg["layouts"]["main"]["elements"].clear()
        self.assertEqual(len(c.elements()), 1)
        c.set_refresh_min(0)
        self.assertEqual(c.get_refresh_min(), 0)
        self.assertEqual(c.to_config()["refresh_min"], 0)

    def test_legacy_preserved(self):
        c = se.EditorController({"enabled": True, "layouts": {"x": {"widgets": []}}, "refresh_min": 5})
        cfg = c.to_config()
        self.assertEqual(cfg["legacy"]["enabled"], True)
        self.assertEqual(cfg["refresh_min"], 5)
        self.assertTrue(c.elements())


class DataTests(unittest.TestCase):
    def setUp(self):
        if not _module_ok("studio_canvas"):
            self.skipTest("studio_canvas 不可用")

    def test_data_fields(self):
        c = make()
        cats = c.data_categories()
        self.assertTrue(cats)
        pct = c.data_fields(kinds=["pct"])
        self.assertTrue(pct)
        self.assertEqual(set(pct[0]), {"id", "label", "category", "kind", "preview"})
        series = c.data_fields(kinds=["series"])
        self.assertTrue(series)
        q = c.data_fields(query=pct[0]["id"])
        self.assertTrue(any(f["id"] == pct[0]["id"] for f in q))
        self.assertTrue(all(f["category"] == cats[0][0] for f in c.data_fields(category=cats[0][0])))
        self.assertIsInstance(c.field_preview(pct[0]["id"]), str)


@unittest.skipUnless(HAS_RENDER, "studio_render 尚未就绪")
class RenderTests(unittest.TestCase):
    def test_render_default(self):
        c = se.EditorController()
        res = c.render()
        self.assertEqual(res["error"], "")
        self.assertEqual(res["preview"].size, (400, 300))
        self.assertTrue(res["fits_32k"])
        self.assertIsInstance(res["payload"], bytes)
        self.assertRegex(res["status_text"], r"^\d+\.\d KB / 32 KB$")
        self.assertIn(res["status_level"], ("ok", "warn"))
        again = c.render()
        self.assertEqual(again["crc"], res["crc"])
        c.render(refresh_data=True)

    def test_render_never_raises(self):
        c = make([_el("a", 0, 0, 10, 10)])
        with mock.patch.dict(sys.modules, {"studio_render": None}):
            res = c.render()
        self.assertTrue(res["error"])
        self.assertEqual(res["status_level"], "error")
        self.assertEqual(res["preview"].size, (400, 300))
        self.assertIsNone(res["payload"])

    def test_card_preview(self):
        c = se.EditorController()
        card = c.library_cards()[0]
        img = c.card_preview(card["id"], scale=2)
        self.assertEqual(img.size, (card["w"] * 2, card["h"] * 2))
        self.assertIsNone(c.card_preview("nope"))


class FakeRenderTests(unittest.TestCase):
    """用假的 studio_render / studio_canvas 验证大小判断和状态。"""

    def _fake_modules(self, payload_len):
        from PIL import Image
        canvas = mock.Mock()
        canvas.to_preview_image.return_value = Image.new("RGB", (400, 300), "white")
        render = types.ModuleType("studio_render")
        render.render_layout = lambda els, ctx, width=400, height=300, **kw: canvas
        render.RenderCache = lambda: None
        cv = types.ModuleType("studio_canvas")
        cv.MAX_COMPRESSED = 32768
        cv.build_studio_data_context = lambda cfg, msgs, net=False: {}
        cv.pack_canvas = lambda c, m=None: (b"x" * payload_len, 1234)
        return {"studio_render": render, "studio_canvas": cv}

    def test_status_levels(self):
        c = make()
        with mock.patch.dict(sys.modules, self._fake_modules(12595)):
            r = c.render()
        self.assertEqual((r["status_text"], r["status_level"], r["fits_32k"]), ("12.3 KB / 32 KB", "ok", True))
        self.assertEqual(r["crc"], 1234)
        with mock.patch.dict(sys.modules, self._fake_modules(33000)):
            r = c.render()
        self.assertEqual((r["status_level"], r["fits_32k"], r["payload"]), ("error", False, None))
        self.assertEqual(r["size_bytes"], 33000)
        self.assertEqual(r["error"], "")
        with mock.patch.dict(sys.modules, self._fake_modules(31000)):
            self.assertEqual(c.render()["status_level"], "warn")

    def test_ctx_cache(self):
        c = make()
        mods = self._fake_modules(10)
        calls = []
        mods["studio_canvas"].build_studio_data_context = lambda cfg, msgs, net=False: calls.append(net) or {}
        with mock.patch.dict(sys.modules, mods):
            c.render()
            c.render()
            self.assertEqual(len(calls), 1)
            c.render(refresh_data=True, allow_network_weather=True)
            self.assertEqual(calls, [False, True])
            c.set_data_context(last_msgs={"a": 1})
            c.render()
            self.assertEqual(len(calls), 3)


def _fake_components():
    m = types.ModuleType("studio_components")
    m.COMPONENTS = {"demo": {"label": "演示", "category": "测试", "variants": [("a", "A"), ("b", "B")],
                             "default_size": (100, 50), "min_size": (60, 30), "props": []}}
    m.component_choices = lambda: [("demo", "演示", "测试")]
    m.component_prop_schema = lambda kind: [{"key": "variant", "label": "样式", "kind": "choice",
                                             "options": [("a", "A"), ("b", "B")]}]
    m.component_default_props = lambda kind, variant=None: {"kind": kind, "variant": variant or "a"}

    def norm(p):
        out = dict(p)
        if out.get("variant") not in ("a", "b"):
            out["variant"] = "a"
        return out
    m.normalize_component_props = norm
    m.expand_component = lambda el, ctx: [
        {"type": "text", "x": el["x"], "y": el["y"], "w": el["w"], "h": 14, "props": {"text": "hi"}},
        {"type": "rect", "x": el["x"], "y": el["y"] + 20, "w": el["w"], "h": 10, "props": {}},
    ]
    return m


class ComponentTests(unittest.TestCase):
    def setUp(self):
        p = mock.patch.dict(sys.modules, {"studio_components": _fake_components()})
        p.start()
        self.addCleanup(p.stop)

    def test_choices_and_add(self):
        c = make()
        c._ctx = {}
        self.assertEqual(c.component_choices(), [("demo", "演示", "测试")])
        e = c.add_component("demo", "b", x=10, y=20)
        self.assertEqual((e["x"], e["y"], e["w"], e["h"]), (10, 20, 100, 50))
        self.assertEqual(e["props"], {"kind": "demo", "variant": "b"})
        self.assertEqual(c.selection, [e["id"]])
        e2 = c.add_component("demo")
        self.assertEqual((e2["x"], e2["y"]), (150, 125))
        with self.assertRaises(ValueError):
            c.add_component("zzz")

    def test_prop_schema(self):
        c = make()
        e = c.add_component("demo")
        sch = c.prop_schema("component", e)
        self.assertEqual(sch[0]["key"], "variant")
        self.assertEqual(c.prop_schema("component", e["id"])[0]["key"], "variant")
        self.assertEqual(c.prop_schema("component"), [])
        self.assertEqual(c.prop_schema("text")[0]["key"], "text")

    def test_update_component_props_normalized(self):
        c = make()
        e = c.add_component("demo")
        self.assertTrue(c.update_props(e["id"], {"variant": "b", "extra": 1}))
        self.assertEqual(c.get(e["id"])["props"]["variant"], "b")
        c.update_props(e["id"], {"variant": "zz"})
        self.assertEqual(c.get(e["id"])["props"]["variant"], "a")

    def test_min_size_on_resize(self):
        c = make()
        e = c.add_component("demo", x=100, y=100)
        c.set_snap(False)
        self.assertTrue(c.set_geometry(e["id"], w=5, h=5))
        self.assertEqual(geo(c, e["id"])[2:], (60, 30))
        c.set_geometry(e["id"], w=100, h=50)
        c.select([e["id"]])
        self.assertEqual(c.begin_drag(200, 150), "resize:se")
        c.update_drag(0, 0)
        self.assertEqual(geo(c, e["id"]), (100, 100, 60, 30))
        c.end_drag()
        self.assertEqual(sm.normalize_element({"type": "component", "w": 1, "h": 1,
                                               "props": {"kind": "demo"}}, set())["w"], 60)

    def test_explode(self):
        c = make([_el("z", 300, 250, 10, 10)])
        e = c.add_component("demo", x=10, y=10)
        ids = c.explode_selected()
        self.assertEqual(len(ids), 2)
        self.assertEqual(c.selection, ids)
        els = c.elements()
        self.assertEqual([x["type"] for x in els], ["rect", "text", "rect"])
        self.assertNotIn(e["id"], [x["id"] for x in els])
        groups = {c.get(i)["group"] for i in ids}
        self.assertEqual(len(groups), 1)
        self.assertIsNotNone(groups.pop())
        self.assertEqual(geo(c, ids[0])[:2], (10, 10))
        c.undo()
        self.assertEqual([x["type"] for x in c.elements()], ["rect", "component"])
        self.assertEqual(c.explode_selected() if not c.selection else [], [])

    def test_explode_without_component_selected(self):
        c = make([_el("a", 0, 0, 10, 10)])
        c.select(["a"])
        self.assertEqual(c.explode_selected(), [])


class NoComponentModuleTests(unittest.TestCase):
    def test_graceful(self):
        c = make()
        with mock.patch.dict(sys.modules, {"studio_components": None}):
            self.assertEqual(c.component_choices(), [])
            with self.assertRaises(ValueError):
                c.add_component("demo")
            self.assertEqual(c.explode_selected(), [])


if __name__ == "__main__":
    unittest.main()


class ClassicTests(unittest.TestCase):
    def _classic(self, c, panel="quota", x=10, y=20):
        return c.add_element("classic", x, y, props={"panel": panel})

    def test_add_uses_fixed_size_and_centers(self):
        c = make()
        e = c.add_element("classic", props={"panel": "quota"})
        w, h = sm.fixed_size("classic", {"panel": "quota"})
        self.assertEqual((e["w"], e["h"]), (w, h))
        self.assertEqual((e["x"], e["y"]), ((400 - w) // 2, (300 - h) // 2))
        e2 = c.add_element("classic", 0, 0, 5, 5)  # 传了 w/h 也无效
        self.assertEqual((e2["w"], e2["h"]), sm.fixed_size("classic", {"panel": "tokens"}))

    def test_set_geometry_ignores_wh(self):
        c = make()
        e = self._classic(c)
        w, h = e["w"], e["h"]
        self.assertFalse(c.set_geometry(e["id"], w=10, h=10))
        self.assertTrue(c.set_geometry(e["id"], x=33, y=44, w=10, h=10))
        self.assertEqual(geo(c, e["id"]), (33, 44, w, h))

    def test_panel_change_updates_size(self):
        c = make()
        e = self._classic(c, "tokens")
        self.assertTrue(c.update_props(e["id"], {"panel": "full"}))
        self.assertEqual(geo(c, e["id"])[2:], (400, 300))
        c.undo()
        self.assertEqual(geo(c, e["id"])[2:], sm.fixed_size("classic", {"panel": "tokens"}))

    def test_no_handles_and_drag_handle_noop(self):
        c = make()
        e = self._classic(c, "quota", 50, 40)
        c.select([e["id"]])
        self.assertEqual(c.hit_test(50 + e["w"] - 1, 40 + e["h"] - 1), (e["id"], "move"))
        self.assertEqual(c.hit_test(50, 40), (e["id"], "move"))
        before = geo(c, e["id"])
        # 在右下角手柄的位置按下：只能移动，不会缩放
        self.assertEqual(c.begin_drag(50 + e["w"] - 1, 40 + e["h"] - 1), "move")
        c.update_drag(50 + e["w"] + 20, 40 + e["h"] + 20)
        c.end_drag()
        x, y, w, h = geo(c, e["id"])
        self.assertEqual((w, h), before[2:])

    def test_normal_element_still_has_handles(self):
        c = make([_el("a", 10, 10, 50, 40)])
        c.select(["a"])
        self.assertEqual(c.hit_test(60, 50), ("a", "se"))

    def test_group_scale_only_moves_classic(self):
        c = make([_el("r", 0, 0, 100, 50)])
        cl = self._classic(c, "tokens", 0, 60)
        c.select(["r", cl["id"]])
        self.assertIsNotNone(c.group_selected())
        cw, ch = cl["w"], cl["h"]
        bx, by, bw, bh = c.selection_bbox()
        # 组可以缩放（手柄在 bbox 的右下角）
        self.assertEqual(c.hit_test(bx + bw, by + bh), (c.selection[0], "se"))
        self.assertEqual(c.begin_drag(bx + bw, by + bh), "resize:se")
        c.update_drag(bx + bw + bw, by + bh + bh)  # 放大一倍
        c.end_drag()
        self.assertEqual(geo(c, cl["id"])[2:], (cw, ch))
        self.assertGreater(geo(c, cl["id"])[1], 60)  # 位置随组缩放移动
        self.assertGreater(geo(c, "r")[2], 100)  # 普通元素正常缩放

    def test_group_of_only_classic_has_no_handles(self):
        c = make()
        a = self._classic(c, "tokens", 0, 0)
        b = self._classic(c, "trend", 0, 100)
        c.select([a["id"], b["id"]])
        c.group_selected()
        bx, by, bw, bh = c.selection_bbox()
        eid, handle = c.hit_test(bx + bw, by + bh)
        self.assertNotIn(handle, ("se", "nw", "ne", "sw", "n", "s", "e", "w"))

    def test_prop_schema_labels(self):
        c = make()
        schema = c.prop_schema("classic")
        panel = next(i for i in schema if i["key"] == "panel")
        self.assertEqual([o[0] for o in panel["options"]],
                         ["tokens", "quota", "status", "activity", "trend", "full"])
        self.assertTrue(all(o[1] for o in panel["options"]))
        self.assertIn(("classic", "经典面板"), c.element_types())

    def test_config_roundtrip(self):
        c = make()
        e = self._classic(c, "quota")
        c2 = se.EditorController(c.to_config())
        self.assertEqual(geo(c2, e["id"])[2:], sm.fixed_size("classic", {"panel": "quota"}))

    def test_old_classic_models_panel_migrates_on_load(self):
        old = {"version": 4, "active": "main", "layouts": {"main": {"name": "旧", "elements": [
            _el("m", 206, 230, 200, 70, "classic", props={"panel": "models"})]}}}
        c = se.EditorController(old)
        e = c.get("m")
        self.assertEqual(e["type"], "component")
        self.assertEqual(e["props"]["kind"], "models")
        self.assertEqual(e["props"]["variant"], "dense")
        self.assertEqual(e["props"]["max_rows"], 0)
        self.assertEqual(geo(c, "m"), (206, 230, 200, 70))
        # 迁移后可以拉高
        self.assertTrue(c.set_geometry("m", h=120))
        self.assertEqual(c.get("m")["h"], 120)


class ComponentEditTests(unittest.TestCase):
    def test_blank_start(self):
        c = make([_el("a", 0, 0, 10, 10)])
        self.assertIsNone(c.editing_component)
        self.assertEqual(c.canvas_size, (400, 300))
        c.begin_component_edit()
        self.assertEqual(c.editing_component, {"card_id": None, "name": "新组件", "w": 190, "h": 90})
        self.assertEqual(c.canvas_size, (190, 90))
        self.assertEqual(c.elements(), [])
        self.assertEqual(c.selection, [])

    def test_blank_start_args_clamped(self):
        c = make()
        c.begin_component_edit(None, 1000, 1, "  我的  ")
        self.assertEqual(c.editing_component, {"card_id": None, "name": "我的", "w": 400, "h": 24})

    def test_add_centers_on_component_canvas(self):
        c = make()
        c.begin_component_edit(None, 100, 60)
        e = c.add_element("rect", w=20, h=10)
        self.assertEqual((e["x"], e["y"]), (40, 25))

    def test_save_new_card(self):
        c = make([_el("a", 0, 0, 10, 10)])
        n_before = len(c.library_cards())
        c.begin_component_edit(None, 120, 50)
        c.add_element("rect", 5, 5, 30, 20)
        c.add_element("text", 40, 5)
        card = c.end_component_edit(True, name="好卡")
        self.assertIsNone(c.editing_component)
        self.assertEqual(c.canvas_size, (400, 300))
        self.assertEqual((card["name"], card["w"], card["h"], card["builtin"]), ("好卡", 120, 50, False))
        cards = c.library_cards()
        self.assertEqual(len(cards), n_before + 1)
        self.assertIn(card["id"], [x["id"] for x in cards])
        self.assertEqual(card["folder"], "mine")
        self.assertEqual([e["id"] for e in c.elements()], ["a"])  # 整屏不受影响
        ids = c.insert_card(card["id"], 0, 0)
        self.assertEqual(len(ids), 2)
        # 保存进 config
        self.assertEqual(c.to_config()["library"][-1]["w"], 120)

    def test_discard_and_empty_not_saved(self):
        c = make()
        n = len(c.library_cards())
        c.begin_component_edit()
        c.add_element("rect")
        self.assertIsNone(c.end_component_edit(False))
        self.assertEqual(len(c.library_cards()), n)
        c.begin_component_edit()
        self.assertIsNone(c.end_component_edit(True))  # 空画布不存
        self.assertEqual(len(c.library_cards()), n)
        self.assertIsNone(c.editing_component)
        self.assertIsNone(c.end_component_edit(True))  # 不在编辑模式

    def test_edit_existing_user_card_overwrites(self):
        c = make([_el("a", 0, 0, 10, 10)])
        c.select(["a"])
        card = c.save_selection_as_card("我的卡")
        n = len(c.library_cards())
        c.begin_component_edit(card["id"])
        self.assertEqual(c.editing_component["card_id"], card["id"])
        self.assertEqual(c.editing_component["name"], "我的卡")
        self.assertEqual(len(c.elements()), 1)
        c.add_element("rect", 0, 0, 5, 5)
        c.set_component_canvas_size(60, 40)
        saved = c.end_component_edit(True)
        self.assertEqual(saved["id"], card["id"])
        self.assertEqual(len(c.library_cards()), n)
        again = next(x for x in c.library_cards() if x["id"] == card["id"])
        self.assertEqual((again["w"], again["h"]), (60, 40))
        c.begin_component_edit(card["id"])
        self.assertEqual(len(c.elements()), 2)
        c.end_component_edit(False)

    def test_edit_builtin_saves_as_new(self):
        c = make()
        builtin = next(x for x in c.library_cards() if x["builtin"])
        n = len(c.library_cards())
        c.begin_component_edit(builtin["id"])
        info = c.editing_component
        self.assertEqual((info["card_id"], info["w"], info["h"]), (builtin["id"], builtin["w"], builtin["h"]))
        self.assertTrue(c.elements())
        card = c.end_component_edit(True, name="改过的")
        self.assertNotEqual(card["id"], builtin["id"])
        self.assertFalse(card["builtin"])
        cards = c.library_cards()
        self.assertEqual(len(cards), n + 1)
        self.assertTrue(next(x for x in cards if x["id"] == builtin["id"])["builtin"])  # 内置卡片不变

    def test_unknown_card_is_noop(self):
        c = make()
        c.begin_component_edit("nope")
        self.assertIsNone(c.editing_component)

    def test_begin_while_editing_is_ignored(self):
        c = make()
        c.begin_component_edit(None, 100, 50, "甲")
        c.add_element("rect")
        c.begin_component_edit(None, 300, 200, "乙")
        self.assertEqual(c.editing_component["name"], "甲")
        self.assertEqual(len(c.elements()), 1)

    def test_set_canvas_size_undoable_and_clamped(self):
        c = make()
        c.begin_component_edit(None, 100, 50)
        self.assertTrue(c.set_component_canvas_size(500, 5))
        self.assertEqual(c.canvas_size, (400, 24))
        self.assertFalse(c.set_component_canvas_size(400, 24))
        c.undo()
        self.assertEqual(c.canvas_size, (100, 50))
        c.redo()
        self.assertEqual(c.canvas_size, (400, 24))
        c2 = make()
        self.assertFalse(c2.set_component_canvas_size(100, 100))  # 不在编辑模式

    def test_snap_and_align_use_component_canvas(self):
        c = make()
        c.begin_component_edit(None, 100, 60)
        e = c.add_element("rect", 10, 10, 20, 20)
        c.select([e["id"]])
        c.align("right")
        self.assertEqual(geo(c, e["id"])[0], 80)
        c.align("bottom")
        self.assertEqual(geo(c, e["id"])[1], 40)
        c.align("hcenter")
        c.align("vmiddle")
        self.assertEqual(geo(c, e["id"])[:2], (40, 20))
        # 吸附到组件画布右边界（x=100），而不是整屏中线 200
        c.set_geometry(e["id"], 0, 0)
        c.begin_drag(10, 10)
        c.update_drag(10 + 79, 10)  # 目标 x = 79：右缘 99 → 吸附到 100
        c.end_drag()
        self.assertEqual(geo(c, e["id"])[0] + 20, 100)
        # 画布外的参考线不会吸附：整屏中线 x=200、整屏底边 y=300 都不在 targets 里
        xs, ys = c._targets({e["id"]})
        self.assertEqual(sorted(xs), [0, 50, 100])
        self.assertEqual(sorted(ys), [0, 30, 60])

    def test_render_returns_no_payload(self):
        c = make()
        c.begin_component_edit(None, 190, 90)
        c.add_element("text", 10, 10)
        res = c.render()
        self.assertEqual(res["error"], "")
        self.assertEqual(res["preview"].size, (190, 90))
        self.assertIsNone(res["payload"])
        self.assertIsNone(res["crc"])
        self.assertEqual(res["status_text"], "组件 190×90")
        c.set_component_canvas_size(60, 40)
        res = c.render()
        self.assertEqual(res["preview"].size, (60, 40))
        self.assertEqual(res["status_text"], "组件 60×40")
        c.end_component_edit(False)
        res = c.render()
        self.assertEqual(res["preview"].size, (400, 300))
        self.assertIsInstance(res["payload"], bytes)

    def test_undo_isolation(self):
        c = make()
        c.add_element("rect")
        c.add_element("rect")
        self.assertEqual(len(c.elements()), 2)
        c.begin_component_edit(None, 100, 50)
        self.assertFalse(c.can_undo())  # 编辑模式下撤销栈是独立的
        self.assertFalse(c.undo())
        c.add_element("text")
        c.add_element("text")
        self.assertTrue(c.undo())
        self.assertEqual(len(c.elements()), 1)
        self.assertTrue(c.undo())
        self.assertFalse(c.undo())
        self.assertEqual(c.elements(), [])
        c.add_element("text")  # 留一个撤销记录在组件栈里
        c.end_component_edit(False)
        # 退出后恢复整屏撤销栈：能撤销之前的两次添加，而且不会误碰组件编辑的步骤
        self.assertEqual(len(c.elements()), 2)
        self.assertTrue(c.undo())
        self.assertEqual(len(c.elements()), 1)
        self.assertTrue(c.undo())
        self.assertEqual(c.elements(), [])
        self.assertFalse(c.undo())
        self.assertTrue(c.redo())
        self.assertTrue(c.redo())
        self.assertEqual(len(c.elements()), 2)

    def test_redo_stack_restored_too(self):
        c = make()
        c.add_element("rect")
        c.undo()
        self.assertTrue(c.can_redo())
        c.begin_component_edit()
        self.assertFalse(c.can_redo())
        c.end_component_edit(False)
        self.assertTrue(c.can_redo())

    def test_selection_restored(self):
        c = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10)])
        c.select(["b"])
        c.begin_component_edit()
        self.assertEqual(c.selection, [])
        c.end_component_edit(False)
        self.assertEqual(c.selection, ["b"])

    def test_saving_is_undoable_on_main_stack(self):
        c = make()
        n = len(c.library_cards())
        c.begin_component_edit()
        c.add_element("rect")
        c.end_component_edit(True)
        self.assertEqual(len(c.library_cards()), n + 1)
        self.assertTrue(c.undo())
        self.assertEqual(len(c.library_cards()), n)

    def test_layout_ops_blocked_while_editing(self):
        c = make()
        lid = c.new_layout("二")
        c.begin_component_edit()
        self.assertFalse(c.set_active_layout(lid))
        self.assertFalse(c.apply_preset(c.preset_choices()[0][0]))
        c.end_component_edit(False)
        self.assertTrue(c.set_active_layout(lid))

    def test_edit_mode_elements_do_not_leak_into_config(self):
        c = make([_el("a", 0, 0, 10, 10)])
        c.begin_component_edit()
        c.add_element("rect")
        cfg = c.to_config()
        self.assertEqual([e["id"] for e in cfg["layouts"]["main"]["elements"]], ["a"])
        c.load_config(cfg)  # 重新载入会退出编辑模式
        self.assertIsNone(c.editing_component)
        self.assertEqual(c.canvas_size, (400, 300))

    def test_group_ids_unique_when_loading_card(self):
        c = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10)])
        c.select(["a", "b"])
        c.group_selected()
        card = c.save_selection_as_card("组")
        c.begin_component_edit(card["id"])
        els = c.elements()
        self.assertEqual(len(els), 2)
        self.assertEqual(len({e["id"] for e in els}), 2)
        self.assertEqual(len({e["group"] for e in els}), 1)
        c.end_component_edit(False)


class UiPrefTests(unittest.TestCase):
    def test_defaults_and_roundtrip(self):
        c = make()
        # 配置里没存过 ui.collapsed：内置分组（预设 / 组件类型 / 示例）默认收起
        builtin = [g["id"] for g in c.library_groups() if g["builtin"]]
        base = {"left_w": 240, "right_w": 260, "tab": "add", "collapsed": builtin, "sidebar_split": 0.62,
                "dock_collapsed": False, "dock_folded": [], "collapsed_set": False}
        self.assertEqual(c.ui_prefs(), base)
        self.assertEqual(c.to_config()["ui"], c.ui_prefs())
        v = c.version
        out = c.set_ui_prefs(left_w=300, tab="layers")
        self.assertEqual(out, {**base, "left_w": 300, "tab": "layers"})
        self.assertIs(out["collapsed_set"], False)  # 只改宽度 / 标签不动展开状态
        self.assertEqual(c.version, v)              # 界面偏好不算画面改动：不触发重渲染 / 推送
        c2 = se.EditorController(c.to_config())
        self.assertEqual(c2.ui_prefs(), out)

    def test_dock_prefs_roundtrip(self):
        c = make()
        out = c.set_ui_prefs(dock_collapsed=True, dock_folded=["props", "layers", "props"])
        self.assertIs(out["dock_collapsed"], True)
        self.assertEqual(out["dock_folded"], ["layers", "props"])
        self.assertEqual(se.EditorController(c.to_config()).ui_prefs(), out)

    def test_range_clamped(self):
        c = make()
        c.set_ui_prefs(left_w=10, right_w=9999)
        self.assertEqual((c.ui_prefs()["left_w"], c.ui_prefs()["right_w"]), (180, 520))
        c.set_ui_prefs(left_w=9999, right_w=1)
        self.assertEqual((c.ui_prefs()["left_w"], c.ui_prefs()["right_w"]), (480, 240))

    def test_no_change_no_version_bump_and_not_undoable(self):
        c = make()
        v = c.version
        c.set_ui_prefs(left_w=240)
        self.assertEqual(c.version, v)
        c.set_ui_prefs(left_w=260)
        self.assertFalse(c.can_undo())

    def test_garbage_in_config(self):
        c = se.EditorController({"version": 4, "ui": {"left_w": "x", "right_w": 5000, "tab": 3}})
        self.assertEqual({k: c.ui_prefs()[k] for k in ("left_w", "right_w", "tab")},
                         {"left_w": 240, "right_w": 520, "tab": "add"})

    def test_collapsed_defaults_to_builtin_groups_unless_saved(self):
        # ① 空配置：内置分组全部收起，用户分组「我的组件」展开
        c = se.EditorController({})
        builtin = [g["id"] for g in c.library_groups() if g["builtin"]]
        self.assertTrue(builtin)
        self.assertEqual(c.ui_prefs()["collapsed"], builtin)
        self.assertNotIn("mine", c.ui_prefs()["collapsed"])
        self.assertIs(c.ui_prefs()["collapsed_set"], False)
        # ② 明确存过空列表（collapsed_set=True）：尊重存的，不套默认
        saved_empty = se.EditorController({"version": 4, "ui": {"collapsed": [], "collapsed_set": True}})
        self.assertEqual(saved_empty.ui_prefs()["collapsed"], [])
        # ②b 旧配置（没有 collapsed_set，collapsed 非空）：保留用户收起的列表
        old = se.EditorController({"version": 4, "ui": {"collapsed": ["preset:dashboard"]}})
        self.assertEqual(old.ui_prefs()["collapsed"], ["preset:dashboard"])
        self.assertIs(old.ui_prefs()["collapsed_set"], True)
        # ③ set_ui_prefs 后 to_config() 往返保持
        c.set_ui_prefs(collapsed=["preset:dashboard", "samples"])
        cfg = c.to_config()
        self.assertEqual(cfg["ui"]["collapsed"], ["preset:dashboard", "samples"])
        self.assertIs(cfg["ui"]["collapsed_set"], True)
        again = se.EditorController(cfg)
        self.assertEqual(again.ui_prefs()["collapsed"], ["preset:dashboard", "samples"])
        self.assertIs(again.ui_prefs()["collapsed_set"], True)



# ======================================================================
# V5：组件库分组
# ======================================================================
def _gids(c):
    return [g["id"] for g in c.library_groups()]


def _group(c, gid):
    return next(g for g in c.library_groups() if g["id"] == gid)


class LibraryGroupTests(unittest.TestCase):
    def test_group_order_and_shape(self):
        import studio_components
        import studio_presets
        c = se.EditorController()
        groups = c.library_groups()
        ids = [g["id"] for g in groups]
        # 4 个分组：用户分组 → 仪表盘 → 天气与时间 → 其他（示例卡片并入「其他」）
        self.assertEqual(ids, ["mine", "dashboard", "weather_time", "other"])
        self.assertEqual([g["name"] for g in groups[1:]], ["仪表盘", "天气与时间", "其他"])
        mine = groups[0]
        self.assertEqual((mine["name"], mine["builtin"], mine["editable"], mine["cards"]), ("我的组件", False, True, []))
        for g in groups[1:]:
            self.assertTrue(g["builtin"] and not g["editable"], g["id"])
            for card in g["cards"]:
                self.assertTrue({"id", "name", "w", "h", "builtin"} <= set(card))
                self.assertTrue(card["builtin"] and card["w"] > 0 and card["h"] > 0)
        # 仪表盘分组的卡片都带 section，并按固定 section 顺序排列
        order = ("用量", "额度", "活动", "模型", "状态")
        dash = _group(c, "dashboard")
        self.assertTrue(dash["cards"])
        self.assertTrue(all(x.get("section") in order for x in dash["cards"]))
        self.assertEqual([order.index(x["section"]) for x in dash["cards"]],
                         sorted(order.index(x["section"]) for x in dash["cards"]))
        # 预设组件去重：同一 (kind, variant) / (classic, panel) 只出现一次
        keys = set()
        for pid, p in studio_presets.PRESETS.items():
            if pid == "blank":
                continue
            for e in p["elements"]:
                if e["type"] not in ("component", "classic"):
                    continue
                pr = e.get("props") or {}
                key = ("classic", pr.get("panel")) if e["type"] == "classic" else (pr.get("kind"), pr.get("variant"))
                keys.add(key)
        derived_ids = [x["id"] for g in groups for x in g["cards"] if x["id"].startswith(("preset:", "kind:"))]
        self.assertEqual(len(derived_ids), len(set(derived_ids)))
        self.assertEqual(len([x for x in derived_ids if x.startswith("preset:")]), len(keys))
        # 示例卡片（LIBRARY_CARDS）在「其他」分组末尾，不再单独成组
        other_ids = [x["id"] for x in _group(c, "other")["cards"]]
        self.assertEqual(other_ids[-len(studio_presets.LIBRARY_CARDS):],
                         [x["id"] for x in studio_presets.LIBRARY_CARDS])
        self.assertTrue(all(g["name"] in ("仪表盘", "天气与时间", "其他") for g in groups[1:]))

    def test_card_id_conventions(self):
        import studio_components
        import studio_presets
        c = se.EditorController()
        seen, want = set(), []
        for pid, p in studio_presets.PRESETS.items():
            if pid == "blank":
                continue
            for e in p["elements"]:
                if e["type"] not in ("component", "classic"):
                    continue
                pr = e.get("props") or {}
                key = ("classic", pr.get("panel")) if e["type"] == "classic" else (pr.get("kind"), pr.get("variant"))
                if key in seen:
                    continue
                seen.add(key)
                want.append(f"preset:{pid}:{e['id']}")             # 线条等装饰元素不出卡片
        got = [x["id"] for g in c.library_groups() for x in g["cards"] if x["id"].startswith("preset:")]
        self.assertEqual(sorted(got), sorted(want))
        cards = {x["id"]: x for g in c.library_groups() for x in g["cards"]}
        names = {x["name"] for x in cards.values()}
        self.assertIn("模型排行", names)
        kinds = [x["id"] for x in cards.values() if x["id"].startswith("kind:")]
        self.assertEqual(sorted(kinds), sorted(f"kind:{k}" for k, _l, _c in studio_components.component_choices()))
        self.assertIn("kind:models", kinds)
        # 每张卡片的 id 都能插回画布
        c2 = make()
        for cid in [*want, *kinds]:
            self.assertTrue(c2.insert_card(cid, 0, 0), cid)

    def test_library_cards_is_flattened_groups(self):
        c = se.EditorController()
        flat = [x for g in c.library_groups() for x in g["cards"]]
        self.assertEqual(c.library_cards(), flat)

    def test_every_card_previews_and_inserts(self):
        c = se.EditorController()
        for card in c.library_cards():
            img = c.card_preview(card["id"], scale=1)
            self.assertEqual(img.size, (card["w"], card["h"]), card["id"])
        c2 = make()
        for card in c.library_cards():
            ids = c2.insert_card(card["id"], 0, 0)
            self.assertTrue(ids, card["id"])
            self.assertTrue(all(c2.get(i) for i in ids))
        self.assertEqual(c2.insert_card("nope"), [])
        self.assertEqual(c2.insert_card("preset:overview:zzz"), [])
        self.assertIsNone(c2.card_preview("kind:nope"))

    def test_preset_card_is_exact_copy_of_element(self):
        import studio_presets
        c = make()
        # 去重后 models/dense 只在最早出现的预设（classic e6）里有一张卡片
        src = next(e for e in studio_presets.PRESETS["classic"]["elements"] if e["id"] == "e6")
        ids = c.insert_card("preset:classic:e6", 20, 30)
        self.assertEqual(len(ids), 1)
        e = c.get(ids[0])
        self.assertEqual((e["x"], e["y"], e["w"], e["h"]), (20, 30, src["w"], src["h"]))
        self.assertEqual(e["props"]["kind"], "models")
        self.assertIsNone(e["group"])
        self.assertEqual(c.selection, ids)

    def test_insert_card_position_clamped_and_grouped(self):
        c = make()
        card = next(x for x in c.library_cards() if x["id"] == "builtin_dual_metric")   # 多元素
        ids = c.insert_card(card["id"], 9999, -50)
        self.assertEqual(len(ids), 5)
        bb = sm.elements_bbox([c.get(i) for i in ids])
        self.assertEqual((bb[0] + bb[2], bb[1]), (400, 0))        # 卡片右缘贴画布右缘，顶贴 0
        self.assertEqual(len({c.get(i)["group"] for i in ids}), 1)
        self.assertIsNotNone(c.get(ids[0])["group"])
        self.assertEqual(c.selection, ids)
        # 不给坐标：居中
        c.delete_selected()
        ids = c.insert_card("kind:todo")
        e = c.get(ids[0])
        self.assertEqual((e["x"], e["y"]), ((400 - e["w"]) // 2, (300 - e["h"]) // 2))
        # 单元素卡片不编组
        self.assertIsNone(e["group"])

    def test_create_rename_delete_group(self):
        c = make()
        v = c.version
        gid = c.create_group("  工作  ")
        self.assertGreater(c.version, v)
        self.assertIn(gid, _gids(c))
        self.assertEqual(_group(c, gid)["name"], "工作")
        self.assertTrue(_group(c, gid)["editable"])
        self.assertEqual(_gids(c)[:2], ["mine", gid])
        g2 = c.create_group("")
        self.assertNotEqual(g2, gid)
        self.assertEqual(_group(c, g2)["name"], "新分组")
        v = c.version
        self.assertTrue(c.rename_group(gid, "学习"))
        self.assertGreater(c.version, v)
        self.assertEqual(_group(c, gid)["name"], "学习")
        v = c.version
        self.assertFalse(c.rename_group(gid, "学习"))           # 没变
        self.assertEqual(c.version, v)
        self.assertFalse(c.rename_group("preset:dashboard", "x"))
        self.assertFalse(c.rename_group("samples", "x"))
        self.assertFalse(c.rename_group("nope", "x"))
        v = c.version
        self.assertTrue(c.delete_group(g2))
        self.assertGreater(c.version, v)
        self.assertNotIn(g2, _gids(c))
        self.assertFalse(c.delete_group("mine"))
        self.assertFalse(c.delete_group("preset:dashboard"))
        self.assertFalse(c.delete_group("samples"))
        self.assertFalse(c.delete_group("nope"))
        self.assertIn("mine", _gids(c))

    def test_group_ops_are_undoable(self):
        c = make()
        gid = c.create_group("A")
        self.assertTrue(c.undo())
        self.assertNotIn(gid, _gids(c))
        self.assertTrue(c.redo())
        self.assertIn(gid, _gids(c))

    def test_move_card_and_delete_group_moves_back(self):
        c = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10)])
        gid = c.create_group("G")
        c.select(["a"])
        card = c.save_selection_as_card("卡A", group=gid)
        self.assertEqual(card["folder"], gid)
        self.assertEqual([x["id"] for x in _group(c, gid)["cards"]], [card["id"]])
        self.assertEqual(_group(c, "mine")["cards"], [])
        c.select(["b"])
        card2 = c.save_selection_as_card("卡B")                    # 默认进「我的组件」
        self.assertEqual(card2["folder"], "mine")
        self.assertEqual([x["id"] for x in _group(c, "mine")["cards"]], [card2["id"]])
        v = c.version
        self.assertTrue(c.move_card(card2["id"], gid))
        self.assertGreater(c.version, v)
        self.assertEqual({x["id"] for x in _group(c, gid)["cards"]}, {card["id"], card2["id"]})
        self.assertTrue(c.move_card(card2["id"], "mine"))
        # 只限用户卡片 → 用户分组
        self.assertFalse(c.move_card("builtin_streak", gid))
        self.assertFalse(c.move_card("kind:models", gid))
        self.assertFalse(c.move_card(card["id"], "samples"))
        self.assertFalse(c.move_card(card["id"], "preset:dashboard"))
        self.assertFalse(c.move_card(card["id"], "nope"))
        self.assertFalse(c.move_card("nope", gid))
        # 删组：卡片回到 mine
        self.assertTrue(c.delete_group(gid))
        self.assertEqual({x["id"] for x in _group(c, "mine")["cards"]}, {card["id"], card2["id"]})
        self.assertEqual({x["folder"] for x in c.to_config()["library"]}, {"mine"})

    def test_save_selection_unknown_group_falls_back(self):
        c = make([_el("a", 0, 0, 10, 10)])
        c.select(["a"])
        self.assertEqual(c.save_selection_as_card("x", group="ghost")["folder"], "mine")
        self.assertEqual(c.save_selection_as_card("y", group="preset:dashboard")["folder"], "mine")
        c.clear_selection()
        self.assertIsNone(c.save_selection_as_card("z"))

    def test_copy_card_to_mine(self):
        c = make()
        gid = c.create_group("G")
        for src in ("kind:models", "preset:classic:e6", "builtin_streak"):
            n = len(c.to_config()["library"])
            new = c.copy_card_to_mine(src, group=gid)
            self.assertIsNotNone(new, src)
            self.assertEqual(len(c.to_config()["library"]), n + 1)
            card = next(x for x in _group(c, gid)["cards"] if x["id"] == new)
            self.assertFalse(card["builtin"])
            self.assertTrue(c.insert_card(new, 0, 0))
        mine = c.copy_card_to_mine("kind:todo")
        self.assertIn(mine, [x["id"] for x in _group(c, "mine")["cards"]])
        # 用户卡片也能再复制；内置卡片不被改动
        again = c.copy_card_to_mine(mine)
        self.assertNotEqual(again, mine)
        self.assertIsNone(c.copy_card_to_mine("nope"))
        # 复制出来的卡片可编辑（沿用组件编辑模式），改动不影响内置
        c.begin_component_edit(new)
        self.assertEqual(c.editing_component["card_id"], new)
        c.end_component_edit(False)

    def test_config_roundtrip_and_old_config(self):
        c = make([_el("a", 0, 0, 10, 10)])
        gid = c.create_group("G")
        c.select(["a"])
        card = c.save_selection_as_card("卡", group=gid)
        cfg = c.to_config()
        self.assertEqual(cfg["library_groups"], [{"id": "mine", "name": "我的组件"}, {"id": gid, "name": "G"}])
        self.assertEqual(cfg["library"][0]["folder"], gid)
        c2 = se.EditorController(cfg)
        self.assertEqual(_group(c2, gid)["name"], "G")
        self.assertEqual([x["id"] for x in _group(c2, gid)["cards"]], [card["id"]])
        self.assertEqual(c2.to_config(), cfg)
        # 旧配置（没有 library_groups / folder）
        old = {k: v for k, v in cfg.items() if k != "library_groups"}
        old["library"] = [{k: v for k, v in x.items() if k != "folder"} for x in cfg["library"]]
        c3 = se.EditorController(old)
        self.assertEqual(_gids(c3)[0], "mine")
        self.assertEqual([x["id"] for x in _group(c3, "mine")["cards"]], [card["id"]])
        self.assertNotIn(gid, _gids(c3))

    def test_card_edit_keeps_folder(self):
        c = make([_el("a", 0, 0, 10, 10)])
        gid = c.create_group("G")
        c.select(["a"])
        card = c.save_selection_as_card("卡", group=gid)
        c.begin_component_edit(card["id"])
        c.add_element("rect", 30, 30, 10, 10)
        out = c.end_component_edit(True)
        self.assertEqual(out["id"], card["id"])
        self.assertEqual(out["folder"], gid)
        self.assertEqual([x["id"] for x in _group(c, gid)["cards"]], [card["id"]])

    def test_card_preview_cached_until_data_changes(self):
        c = se.EditorController()
        with mock.patch("studio_render.render_elements_preview",
                        wraps=__import__("studio_render").render_elements_preview) as m:
            a = c.card_preview("kind:models", 2)
            b = c.card_preview("kind:models", 2)
            self.assertEqual(m.call_count, 1)
            self.assertEqual(a.tobytes(), b.tobytes())
            c.card_preview("kind:models", 1)                # 缩放不同 → 另算
            self.assertEqual(m.call_count, 2)
            c.set_data_context(last_msgs={})                # 数据上下文换了
            c.card_preview("kind:models", 2)
            self.assertEqual(m.call_count, 3)
            c.set_sample_data(True)
            c.card_preview("kind:models", 2)
            self.assertEqual(m.call_count, 4)

    def test_ui_prefs_collapsed_and_split(self):
        c = make()
        # 配置里没存过 ui.collapsed：内置分组默认收起，用户分组保持展开
        builtin = [g["id"] for g in c.library_groups() if g["builtin"]]
        self.assertEqual(c.ui_prefs()["collapsed"], builtin)
        self.assertNotIn("mine", c.ui_prefs()["collapsed"])
        self.assertEqual(c.ui_prefs()["sidebar_split"], 0.62)
        v = c.version
        out = c.set_ui_prefs(collapsed=["preset:dashboard", "samples", "samples"], sidebar_split=0.9)
        self.assertEqual(out["collapsed"], ["preset:dashboard", "samples"])
        self.assertEqual(out["sidebar_split"], 0.8)
        self.assertEqual(c.version, v)
        self.assertEqual(c.set_ui_prefs(sidebar_split=0.05)["sidebar_split"], 0.2)
        v = c.version
        c.set_ui_prefs(collapsed=["preset:dashboard", "samples"])
        self.assertEqual(c.version, v)
        self.assertFalse(c.can_undo())
        c2 = se.EditorController(c.to_config())
        self.assertEqual(c2.ui_prefs()["collapsed"], ["preset:dashboard", "samples"])
        self.assertEqual(c2.ui_prefs()["sidebar_split"], 0.2)
        # 返回值是副本
        c.ui_prefs()["collapsed"].append("x")
        self.assertNotIn("x", c.ui_prefs()["collapsed"])
        # 保留旧参数
        self.assertEqual(c.set_ui_prefs(left_w=300, right_w=300, tab="add")["left_w"], 300)


# ======================================================================
# V5：隔离编辑（就地编辑组）
# ======================================================================
def _iso_layout():
    return make([_el("a", 10, 10, 40, 40, group="g1"), _el("b", 60, 10, 40, 40, group="g1"),
                 _el("o", 200, 10, 40, 40), _el("p", 10, 100, 40, 40, group="g2"),
                 _el("q", 60, 100, 40, 40, group="g2"), _el("h", 20, 20, 10, 10, hidden=True, group="g1")])


class IsolationTests(unittest.TestCase):
    def test_enter_by_group_id_and_by_element(self):
        c = _iso_layout()
        self.assertIsNone(c.isolated_group)
        self.assertEqual(c.dimmed_ids(), [])
        self.assertTrue(c.enter_group("g1"))
        self.assertEqual(c.isolated_group, "g1")
        c.exit_group()
        self.assertIsNone(c.isolated_group)
        self.assertTrue(c.enter_group("b"))
        self.assertEqual(c.isolated_group, "g1")
        self.assertEqual(c.selection, ["b"])               # 传元素 id：进入后选中它
        self.assertFalse(c.enter_group("o"))                # 未编组元素
        self.assertFalse(c.enter_group("nope"))
        self.assertEqual(c.isolated_group, "g1")            # 失败不改变状态

    def test_enter_bumps_version_and_exit_noop_when_not_isolated(self):
        c = _iso_layout()
        v = c.version
        c.exit_group()
        self.assertEqual(c.version, v)
        c.enter_group("g1")
        self.assertGreater(c.version, v)
        v = c.version
        c.exit_group()
        self.assertGreater(c.version, v)

    def test_hit_test_only_inside_group(self):
        c = _iso_layout()
        self.assertEqual(c.hit_test(210, 20)[0], "o")
        self.assertEqual(c.hit_test(20, 110)[0], "p")
        c.enter_group("g1")
        self.assertEqual(c.hit_test(210, 20), (None, None))     # 组外不可点
        self.assertEqual(c.hit_test(20, 110), (None, None))
        self.assertEqual(c.hit_test(70, 20)[0], "b")

    def test_dimmed_ids(self):
        c = _iso_layout()
        c.enter_group("g1")
        self.assertEqual(c.dimmed_ids(), ["o", "p", "q"])
        c.exit_group()
        self.assertEqual(c.dimmed_ids(), [])

    def test_select_limited_and_single(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.select(["a"])
        self.assertEqual(c.selection, ["a"])                  # 单个选中，不扩成整组
        c.select(["o"])
        self.assertEqual(c.selection, [])                      # 组外选不中
        c.select(["a", "o", "p"])
        self.assertEqual(c.selection, ["a"])
        c.select(["b"], additive=True)
        self.assertEqual(c.selection, ["a", "b"])
        c.select(["p"], additive=True)
        self.assertEqual(c.selection, ["a", "b"])
        c.select_all()
        self.assertEqual(c.selection, ["a", "b", "h"])         # 只含组内元素
        c.exit_group()
        c.select(["a"])
        self.assertEqual(c.selection, ["a", "b", "h"])         # 退出后恢复整组选择

    def test_exit_expands_selection_to_whole_group(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.select(["a"])
        c.exit_group()
        self.assertEqual(c.selection, ["a", "b", "h"])

    def test_drag_select_and_move_single_element(self):
        c = _iso_layout()
        c.enter_group("g1")
        self.assertEqual(c.begin_drag(20, 20), "move")        # 点中 a
        self.assertEqual(c.selection, ["a"])
        c.set_snap(False)
        c.update_drag(30, 25)
        c.end_drag()
        self.assertEqual(geo(c, "a"), (20, 15, 40, 40))
        self.assertEqual(geo(c, "b"), (60, 10, 40, 40))        # 同组的 b 没动
        # 点组外空白 / 组外元素：开始框选，不选中组外元素
        self.assertEqual(c.begin_drag(210, 20), "marquee")
        c.end_drag()
        self.assertEqual(c.selection, [])

    def test_marquee_only_inside_group(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.begin_drag(300, 250)
        c.update_drag(0, 0)                                     # 覆盖整个画布
        self.assertEqual(c.selection, ["a", "b"])               # 隐藏的 h、组外的都不选
        c.end_drag()
        c.exit_group()
        c.begin_drag(300, 250)
        c.update_drag(0, 0)
        self.assertEqual(set(c.selection), {"a", "b", "h", "o", "p", "q"})   # 退出后整组（含隐藏成员）

    def test_auto_exit_when_group_gone(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.select(["a", "b", "h"])
        c.ungroup_selected()
        self.assertIsNone(c.isolated_group)
        c.undo()
        self.assertIsNone(c.isolated_group)                     # 撤销后不会自己再进入
        # 撤销到组不存在
        c2 = make([_el("a", 0, 0, 10, 10), _el("b", 20, 0, 10, 10)])
        c2.select(["a", "b"])
        gid = c2.group_selected()
        c2.enter_group(gid)
        self.assertEqual(c2.isolated_group, gid)
        c2.undo()
        self.assertIsNone(c2.isolated_group)
        self.assertEqual(c2.dimmed_ids(), [])
        c2.select(["a"])
        self.assertEqual(c2.selection, ["a"])

    def test_auto_exit_on_layout_switch_and_load(self):
        cfg = {"version": 4, "active": "x", "layouts": {
            "x": {"name": "X", "elements": [_el("a", 0, 0, 10, 10, group="g1"), _el("b", 20, 0, 10, 10, group="g1")]},
            "y": {"name": "Y", "elements": [_el("c", 0, 0, 10, 10, group="g1"), _el("d", 20, 0, 10, 10, group="g1")]}}}
        c = se.EditorController(cfg)
        c.enter_group("g1")
        self.assertTrue(c.set_active_layout("y"))
        self.assertIsNone(c.isolated_group)                     # 同名组 id 也不保留
        c.enter_group("g1")
        c.load_config(cfg)
        self.assertIsNone(c.isolated_group)
        c.enter_group("g1")
        c.apply_preset("dashboard")
        self.assertIsNone(c.isolated_group)

    def test_delete_group_members_exits(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.select_all()
        c.delete_selected()
        self.assertIsNone(c.isolated_group)
        self.assertEqual([e["id"] for e in c.elements()], ["o", "p", "q"])

    def test_component_edit_resets_isolation(self):
        c = _iso_layout()
        c.enter_group("g1")
        c.begin_component_edit()
        self.assertIsNone(c.isolated_group)
        c.end_component_edit(False)
        self.assertIsNone(c.isolated_group)


class MarqueeIntersectTests(unittest.TestCase):
    def test_touching_edge_counts(self):
        c = make([_el("a", 50, 50, 20, 20), _el("far", 200, 200, 10, 10)])
        c.begin_drag(0, 0)
        c.update_drag(50, 50)               # 框右下角正好碰到 a 的左上角
        self.assertEqual(c.selection, ["a"])
        c.update_drag(49, 49)
        self.assertEqual(c.selection, [])
        c.end_drag()
        c.begin_drag(70, 70)
        c.update_drag(90, 90)               # 从 a 右下角相切出发
        self.assertEqual(c.selection, ["a"])

    def test_partial_overlap_selects_whole_group(self):
        c = make([_el("a", 10, 10, 20, 20, group="g"), _el("b", 300, 200, 20, 20, group="g"),
                  _el("n", 100, 10, 20, 20)])
        c.begin_drag(25, 25)
        c.update_drag(40, 40)               # 只擦到 a 的一角
        self.assertEqual(c.selection, ["a", "b"])
        c.end_drag()

    def test_hidden_not_selected_and_additive_keeps_base(self):
        c = make([_el("a", 10, 10, 20, 20), _el("h", 10, 10, 20, 20, hidden=True), _el("z", 200, 200, 20, 20)])
        c.select(["z"])
        c.begin_drag(0, 0, additive=True)
        c.update_drag(15, 15)
        self.assertEqual(c.selection, ["a", "z"])

    def test_shrinking_marquee_deselects(self):
        c = make([_el("a", 10, 10, 20, 20), _el("b", 100, 10, 20, 20)])
        c.begin_drag(0, 0)
        c.update_drag(110, 20)
        self.assertEqual(c.selection, ["a", "b"])
        c.update_drag(20, 20)
        self.assertEqual(c.selection, ["a"])


# ======================================================================
# V5：示例数据
# ======================================================================
class SampleDataTests(unittest.TestCase):
    def test_toggle_and_version(self):
        c = make()
        self.assertFalse(c.sample_data)
        v = c.version
        c.set_sample_data(False)
        self.assertEqual(c.version, v)                          # 没变化不加版本
        c.set_sample_data(True)
        self.assertTrue(c.sample_data)
        self.assertGreater(c.version, v)
        v = c.version
        c.set_sample_data(True)
        self.assertEqual(c.version, v)
        c.set_sample_data(False)
        self.assertFalse(c.sample_data)
        self.assertGreater(c.version, v)
        self.assertFalse(c.can_undo())                          # 视图开关不进撤销栈

    @unittest.skipUnless(HAS_RENDER, "需要真实渲染模块")
    def test_sample_context_is_full(self):
        import studio_data
        c = make()
        c.set_sample_data(True)
        fields = c.data_fields()
        self.assertGreater(len(fields), 100)
        for f in fields:
            self.assertNotIn(c.field_preview(f["id"]), ("--", "", None), f["id"])
        ctx = c._get_ctx()
        self.assertGreaterEqual(len(ctx["todos"]), 10)
        self.assertEqual(len(ctx["models"]["m"]), 8)
        self.assertTrue(studio_data.list_data_fields(ctx))

    @unittest.skipUnless(HAS_RENDER, "需要真实渲染模块")
    def test_sample_data_changes_render_and_restores(self):
        els = [{"id": "l", "type": "list", "x": 0, "y": 0, "w": 300, "h": 200,
                "props": {"source": "todo", "max_items": 30, "row_h": 18}}]
        c = make(els)
        real_msgs = {"todos": [{"text": "只有一条", "done": False}]}
        c.set_data_context(last_msgs=real_msgs)
        real = c.render()["canvas"]
        c.set_sample_data(True)
        sample = c.render()["canvas"]
        self.assertNotEqual(real.black.tobytes(), sample.black.tobytes())
        c.set_sample_data(False)
        back = c.render()["canvas"]
        self.assertEqual(real.black.tobytes(), back.black.tobytes())
        self.assertEqual(real.red.tobytes(), back.red.tobytes())

    def test_sample_flag_not_in_config(self):
        c = make()
        c.set_sample_data(True)
        self.assertNotIn("sample_data", c.to_config())
        self.assertFalse(se.EditorController(c.to_config()).sample_data)


# ======================================================================
# V5：fast 渲染 + 渲染缓存
# ======================================================================
def _planes(canvas):
    return canvas.black.tobytes(), canvas.red.tobytes()


@unittest.skipUnless(HAS_RENDER, "需要真实渲染模块")
class FastRenderTests(unittest.TestCase):
    def _uncached(self, c):
        import studio_render
        w, h = c.canvas_size
        return studio_render.render_layout(c.elements(), c._get_ctx(), width=w, height=h)

    def test_fast_skips_pack_and_reuses_last_full_result(self):
        import studio_canvas
        c = make([_el("a", 10, 10, 50, 30, fill="black", props={"fill": "black"})])
        with mock.patch.object(studio_canvas, "pack_canvas", wraps=studio_canvas.pack_canvas) as pk:
            full = c.render()
            self.assertEqual(pk.call_count, 1)
            self.assertFalse(full["fast"])
            c.set_geometry("a", x=40)
            fast = c.render(fast=True)
            self.assertEqual(pk.call_count, 1)                  # 没打包
            self.assertTrue(fast["fast"])
            self.assertEqual(fast["size_bytes"], full["size_bytes"])    # 沿用上次完整结果
            self.assertEqual((fast["status_text"], fast["status_level"], fast["fits_32k"], fast["max_bytes"]),
                             (full["status_text"], full["status_level"], full["fits_32k"], full["max_bytes"]))
            self.assertIsNone(fast["payload"])
            self.assertIsNone(fast["crc"])
            self.assertEqual(fast["error"], "")
            self.assertEqual(fast["preview"].size, (400, 300))
            done = c.render()                                   # 松手后完整渲染重新打包
            self.assertEqual(pk.call_count, 2)
            self.assertFalse(done["fast"])
            self.assertIsNotNone(done["payload"])

    def test_fast_before_any_full_render(self):
        c = make([_el("a", 10, 10, 50, 30)])
        r = c.render(fast=True)
        self.assertTrue(r["fast"])
        self.assertEqual((r["size_bytes"], r["error"]), (0, ""))
        self.assertEqual(r["preview"].size, (400, 300))

    def test_fast_pixels_equal_uncached(self):
        c = make([_el("a", 10, 10, 50, 30, props={"fill": "black"}),
                  _el("t", 30, 20, 120, 20, "text", props={"text": "{tm.today_tokens}", "size": 14})])
        c.render()
        for i in range(5):
            c.set_geometry("a", x=10 + i * 7, y=10 + i)
            r = c.render(fast=True)
            self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)))

    def test_cache_correct_across_presets_and_edits(self):
        for pid in ("overview", "classic", "dashboard", "weather_todo", "mixed"):
            c = se.EditorController()
            c.apply_preset(pid)
            r = c.render()
            self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)), pid)
            r = c.render(fast=True)                             # 全命中
            self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)), pid)
            e = next(e for e in c.elements() if e["type"] in ("component", "classic", "chart"))
            c.set_geometry(e["id"], x=e["x"] + 3, y=e["y"] + 2)
            self.assertEqual(_planes(c.render(fast=True)["canvas"]), _planes(self._uncached(c)), pid)
            c.set_meta(e["id"], hidden=True)
            self.assertEqual(_planes(c.render(fast=True)["canvas"]), _planes(self._uncached(c)), pid)
            c.undo()
            c.undo()
            self.assertEqual(_planes(c.render()["canvas"]), _planes(self._uncached(c)), pid)

    def test_cache_invalidated_by_props(self):
        c = make([_el("t", 10, 10, 200, 30, "text", props={"text": "AAA", "color": "black", "size": 20})])
        a = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(a), _planes(self._uncached(c)))
        c.update_props("t", {"text": "BBB"})
        b = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(b), _planes(self._uncached(c)))
        self.assertNotEqual(_planes(a), _planes(b))
        c.update_props("t", {"color": "red"})
        r = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(r), _planes(self._uncached(c)))
        self.assertNotEqual(_planes(b), _planes(r))
        c.update_props("t", {"text": "AAA", "color": "black"})
        self.assertEqual(_planes(c.render(fast=True)["canvas"]), _planes(a))      # 回到原样，结果也回到原样

    def test_cache_invalidated_by_data_context(self):
        c = make([_el("t", 10, 10, 300, 40, "text", props={"text": "{tm.today_tokens}", "size": 28})])
        c.set_data_context(last_msgs={"dash": {"v": 2, "type": "dash", "st": "ok", "today_tokens_raw": 1,
                                               "main": {"l": "TODAY", "tok": "1,111", "cost": "$1"},
                                               "alt": {"l": "TOTAL", "tok": "1B"}}})
        a = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(a), _planes(self._uncached(c)))
        c.set_data_context(last_msgs={"dash": {"v": 2, "type": "dash", "st": "ok", "today_tokens_raw": 2,
                                               "main": {"l": "TODAY", "tok": "88,888,888", "cost": "$2"},
                                               "alt": {"l": "TOTAL", "tok": "2B"}}})
        b = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(b), _planes(self._uncached(c)))
        self.assertNotEqual(_planes(a), _planes(b))

    def test_cache_invalidated_by_sample_toggle_and_refresh(self):
        c = se.EditorController()
        c.apply_preset("overview")
        a = c.render()["canvas"]
        gen = c._ctx_gen
        c.set_sample_data(True)
        b = c.render(fast=True)["canvas"]
        self.assertGreater(c._ctx_gen, gen)
        self.assertEqual(_planes(b), _planes(self._uncached(c)))
        self.assertNotEqual(_planes(a), _planes(b))
        c.set_sample_data(False)
        d = c.render(fast=True)["canvas"]
        self.assertEqual(_planes(d), _planes(self._uncached(c)))
        gen = c._ctx_gen
        c.render(refresh_data=True)
        self.assertGreater(c._ctx_gen, gen)

    def test_cache_invalidated_by_canvas_size(self):
        c = make([_el("a", 10, 10, 60, 40, props={"fill": "black"}), _el("l", 0, 20, 500, 1, "line")])
        c.render()
        c.begin_component_edit(None, 100, 60)
        c.add_element("rect", 5, 5, 30, 20, props={"fill": "black"})
        r = c.render(fast=True)
        self.assertEqual((r["canvas"].width, r["canvas"].height), (100, 60))
        self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)))
        c.set_component_canvas_size(150, 90)
        r = c.render(fast=True)
        self.assertEqual((r["canvas"].width, r["canvas"].height), (150, 90))
        self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)))
        c.end_component_edit(False)
        r = c.render()
        self.assertEqual((r["canvas"].width, r["canvas"].height), (400, 300))
        self.assertEqual(_planes(r["canvas"]), _planes(self._uncached(c)))

    def test_render_does_not_mutate_elements(self):
        c = se.EditorController()
        c.apply_preset("overview")
        before = c.elements()
        c.render()
        c.render(fast=True)
        self.assertEqual(c.elements(), before)

    def test_drag_benchmark(self):
        """拖动一个元素时 render(fast=True) 的每帧耗时（中位数打印出来；测试阈值 60ms，目标 < 15ms）。"""
        import statistics
        import time
        report = []
        for pid in ("overview", "classic"):
            c = se.EditorController()
            c.apply_preset(pid)
            c.render()
            movers = [e for e in c.elements() if e["type"] in ("classic", "component", "chart")][:4]
            times = []
            for m in movers:
                for i in range(1, 13):                          # 每帧位置都不同，避免命中自己的旧贴片
                    c.set_geometry(m["id"], x=m["x"] + i, y=m["y"] + i // 2)
                    t0 = time.perf_counter()
                    r = c.render(fast=True)
                    times.append((time.perf_counter() - t0) * 1000.0)
                    self.assertEqual(r["error"], "")
                c.set_geometry(m["id"], x=m["x"], y=m["y"])
            med = statistics.median(times)
            report.append(f"{pid}: median {med:.2f} ms, max {max(times):.2f} ms")
            self.assertLess(med, 60.0, pid)
        print("\n[drag fast render] " + " | ".join(report))
