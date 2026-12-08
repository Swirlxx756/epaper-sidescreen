"""detail_view 的布局纯函数（文字测量注入，不依赖 Tk / 显示器）。"""
from __future__ import annotations

import copy
import sys
import time
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import detail_view as dv  # noqa: E402


def fake_measure(text: str, kind: str = "text") -> int:
    """ASCII 10px、其它 20px；粗体每字 +1px。"""
    w = sum(10 if ord(ch) < 128 else 20 for ch in text)
    return w + (len(text) if kind == "bold" else 0)


M = dv.Metrics(pad=10, pad_tight=4, card_pad=12, gap=12, margin=4, row_h=26, head_h=22, title_h=24,
               note_h=18, note_gap=4, table_gap=8, min_text=60)


def wide_section() -> dict:
    return {
        "title": "模型 · 汇总",
        "columns": ["模型", "今日", "本月", "累计（全部时间）", "今日费用", "累计费用"],
        "short": ["模型", "今日", "本月", "累计", "今日", "累计"],
        "groups": [["", 1], ["Tokens", 3], ["费用", 2]],
        "align": ["w", "e", "e", "e", "e", "e"],
        "rows": [
            ["claude-opus-5-5-with-a-long-name", "345,348,638", "967,911,970", "20,927,994,058", "$28.83", "$6,584.21"],
            ["glm-5.3", "0", "1,234", "999,999", "$0.00", "$1.00"],
        ],
        "note": "",
    }


def narrow_section() -> dict:
    return {"title": "每日活动", "columns": ["日期", "Tokens", "费用", "活跃时长"],
            "rows": [["合计", "800", "$4.00", "40m 00s"], ["2026-12-03", "300", "$1.50", "10m 00s"]],
            "align": ["w", "e", "e", "e"], "note": ""}


def natural_width(sec: dict) -> int:
    lay = dv.plan_table(sec, fake_measure, M, 10 ** 6)
    return lay.card_w


class CompactNumberTests(unittest.TestCase):
    def test_compact_format_and_carry(self):
        cases = {
            0: "0", 999: "999", 1000: "1.0K", 1234: "1.234K", 10_000: "10.0K",
            999_949: "999.9K", 999_950: "1.0M", 999_999: "1.0M", 1_000_000: "1.0M",
            345_348_638: "345.3M", 20_927_994_058: "20.93B", 999_999_999: "1.0B",
            1_997_722_596: "1.998B", 12_300_000: "12.3M", -5_420_798: "-5.421M",
        }
        for n, want in cases.items():
            self.assertEqual(dv.compact_number(n), want, n)

    def test_compact_cell_only_when_shorter(self):
        self.assertIsNone(dv.compact_cell("1,234"))            # "1.234K" 不比原来短
        self.assertEqual(dv.compact_cell("345,348,638"), "345.3M")
        self.assertEqual(dv.compact_cell("440,121（跨天）"), "440.1K（跨天）")
        self.assertIsNone(dv.compact_cell("$6,584.21"))        # 金额不压缩
        self.assertIsNone(dv.compact_cell("12-03 18:40:30"))
        self.assertIsNone(dv.compact_cell("0"))

    def test_compact_carry_in_every_unit(self):
        cases = {
            999_949_999: "999.9M",
            999_950_000: "1.0B",          # 999.95M 四舍五入后进位
            999_499_999: "999.5M",
            999_999_999_999: "1.0T",
            -999_950_000: "-1.0B",
        }
        for n, want in cases.items():
            self.assertEqual(dv.compact_number(n), want, n)


class EdgeCaseLayoutTests(unittest.TestCase):
    def test_ragged_rows_are_padded_or_trimmed(self):
        sec = {"title": "参差", "columns": ["A", "B", "C"],
               "rows": [["1"], ["1", "2", "3", "4"], []], "align": ["w", "e"]}
        t = dv.normalize(sec)
        self.assertEqual(t.rows, [["1", "", ""], ["1", "2", "3"], ["", "", ""]])
        self.assertEqual(t.align, ["w", "e", "e"])            # 少给的 align 用 e 补齐
        lay = dv.plan_table(t, fake_measure, M, 800)
        self.assertEqual([len(r) for r in lay.cells], [3, 3, 3])
        self.assertEqual(lay.card_w, max(sum(lay.col_w), fake_measure("参差", "bold")) + 2 * M.card_pad)

    def test_empty_columns_become_placeholder_column(self):
        t = dv.normalize({"title": "空", "columns": [], "rows": []})
        self.assertEqual(t.columns, ["—"])
        self.assertTrue(t.empty)
        self.assertEqual(t.display, [["—"]])
        lay = dv.plan_table(t, fake_measure, M, 800)
        self.assertEqual(len(lay.cells), 1)

    def test_zero_avail_still_keeps_numbers_and_headers(self):
        sec = wide_section()
        t = dv.normalize(sec)
        lay = dv.plan_table(sec, fake_measure, M, 1)
        self.assertEqual(lay.level, dv.LEVEL_SCROLL)
        edges = dv.col_edges(lay.col_w)
        for i in range(len(t.columns)):
            self.assertGreaterEqual(edges[i + 1] - edges[i],
                                    fake_measure(t.short[i], "bold") + 2 * lay.pad)
        for r, row in enumerate(lay.cells):
            for i, cell in enumerate(row):
                if t.align[i] == "e":
                    self.assertIn(cell, {t.rows[r][i], dv.compact_cell(t.rows[r][i])})
                    self.assertNotIn(dv.ELLIPSIS, cell)

    def test_flow_layout_with_zero_width_avail(self):
        pos, total_w, total_h = dv.flow_layout([(200, 50), (300, 40)], 0, 10)
        self.assertEqual(pos, [(0, 0), (0, 60)])
        self.assertEqual((total_w, total_h), (300, 100))

    def test_signature_catches_all_presentation_fields(self):
        a = wide_section()
        b = copy.deepcopy(a)
        self.assertEqual(dv.section_signature(a), dv.section_signature(b))
        for mutate in (lambda s: s["groups"].append(["额外", 1]),
                       lambda s: s.update(merge=[0]),
                       lambda s: s.update(tones=[["err"] * len(s["columns"])] * len(s["rows"])),
                       lambda s: s.update(short=list(reversed(s["short"])))):
            b = copy.deepcopy(a)
            mutate(b)
            self.assertNotEqual(dv.section_signature(a), dv.section_signature(b))

    def test_metrics_scale_with_dpi(self):
        m2 = dv.make_metrics(lambda n: int(n * 2), 37, 37, 32)
        self.assertEqual((m2.pad, m2.pad_tight, m2.card_pad, m2.margin), (18, 8, 24, 8))
        self.assertGreaterEqual(m2.row_h, 55)
        sec = wide_section()
        lay = dv.plan_table(sec, fake_measure, m2, 700)
        self.assertIn(lay.level, (dv.LEVEL_SCROLL, dv.LEVEL_TRUNCATE))
        self.assertGreater(len(lay.cells), 0)


class LayoutTests(unittest.TestCase):
    def test_natural_width_does_not_stretch(self):
        sec = narrow_section()
        lay = dv.plan_table(sec, fake_measure, M, 5000)
        self.assertEqual(lay.level, dv.LEVEL_NATURAL)
        t = dv.normalize(sec)
        expect = []
        for i in range(4):
            content = max([fake_measure(t.short[i], "bold")] +
                          [fake_measure(r[i], "bold" if r[0] == "合计" else "text") for r in t.rows])
            expect.append(content + 2 * M.pad)
        self.assertEqual(lay.col_w, expect)
        self.assertEqual(lay.card_w, sum(expect) + 2 * M.card_pad)
        self.assertLess(lay.card_w, 1000)                       # 远小于可用宽度，没有被拉满

    def test_card_at_least_title_width_and_note_wraps_inside(self):
        sec = {"title": "一个特别特别特别长的标题文字", "columns": ["A"], "rows": [["1"]],
               "note": "说明" * 40}
        lay = dv.plan_table(sec, fake_measure, M, 5000)
        title_w = fake_measure(sec["title"], "bold")
        self.assertEqual(lay.card_w, title_w + 2 * M.card_pad)
        inner = lay.card_w - 2 * M.card_pad
        self.assertGreater(len(lay.note_lines), 1)
        for ln in lay.note_lines:
            self.assertLessEqual(fake_measure(ln, "small"), inner)
        self.assertEqual("".join(lay.note_lines), sec["note"])

    def test_degradation_order(self):
        sec = wide_section()
        w0 = natural_width(sec)
        self.assertEqual(dv.plan_table(sec, fake_measure, M, w0).level, dv.LEVEL_NATURAL)
        lay1 = dv.plan_table(sec, fake_measure, M, w0 - 1)
        self.assertEqual(lay1.level, dv.LEVEL_TIGHT)
        self.assertEqual(lay1.cells[0][1], "345,348,638")       # 只收紧内边距，数字还是完整的
        lay2 = dv.plan_table(sec, fake_measure, M, lay1.card_w - 1)
        self.assertEqual(lay2.level, dv.LEVEL_COMPACT)
        self.assertEqual(lay2.cells[0][1], "345.3M")
        self.assertEqual(lay2.cells[0][3], "20.93B")
        self.assertEqual(lay2.cells[1][3], "1.0M")
        self.assertEqual(lay2.cells[1][2], "1,234")             # 压缩后不更短就保留原样
        self.assertEqual(lay2.cells[0][0], sec["rows"][0][0])   # 这一档还不截断名字
        lay3 = dv.plan_table(sec, fake_measure, M, lay2.card_w - 40)
        self.assertEqual(lay3.level, dv.LEVEL_TRUNCATE)
        self.assertTrue(lay3.cells[0][0].endswith(dv.ELLIPSIS))
        self.assertLessEqual(lay3.card_w, lay2.card_w - 40)
        self.assertEqual(lay3.cells[1][0], "glm-5.3")           # 短名字不截
        lay4 = dv.plan_table(sec, fake_measure, M, 200)
        self.assertEqual(lay4.level, dv.LEVEL_SCROLL)
        self.assertGreater(lay4.card_w, 200)                     # 只能横向滚动

    def test_numbers_and_headers_never_cut(self):
        for sec in (wide_section(), narrow_section()):
            t = dv.normalize(sec)
            for avail in range(60, 2400, 23):
                lay = dv.plan_table(sec, fake_measure, M, avail)
                edges = dv.col_edges(lay.col_w)
                for i in range(len(t.columns)):
                    width = edges[i + 1] - edges[i]
                    self.assertGreaterEqual(width, fake_measure(t.short[i], "bold") + 2 * lay.pad)
                    for r, row in enumerate(lay.cells):
                        kind = "bold" if r in t.total_rows else "text"
                        self.assertLessEqual(fake_measure(row[i], kind) + 2 * lay.pad, width)
                        if t.align[i] == "e":
                            self.assertIn(row[i], {t.rows[r][i], dv.compact_cell(t.rows[r][i])})
                            self.assertNotIn(dv.ELLIPSIS, row[i])
                for label, s, e in t.groups:
                    if label:
                        self.assertGreaterEqual(edges[e] - edges[s], fake_measure(label, "bold") + 2 * lay.pad)

    def test_numeric_text_columns_are_not_truncated(self):
        sec = {"title": "设备", "columns": ["主机名", "更新时间"], "align": ["w", "w"],
               "rows": [["a-very-long-hostname-indeed", "12-03 18:40:30"]]}
        lay = dv.plan_table(sec, fake_measure, M, 260)
        self.assertEqual(lay.cells[0][1], "12-03 18:40:30")
        self.assertTrue(lay.cells[0][0].endswith(dv.ELLIPSIS))

    def test_shrink_to_fit_cuts_widest_first(self):
        out = dv.shrink_to_fit([300, 120, 50], {0: 60, 1: 60}, 100)
        self.assertEqual(out, [200, 120, 50])
        out = dv.shrink_to_fit([300, 280, 50], {0: 60, 1: 60}, 100)
        self.assertEqual(out[0], out[1])
        self.assertGreaterEqual(300 + 280 - out[0] - out[1], 100)
        out = dv.shrink_to_fit([100, 90], {0: 60, 1: 60}, 500)   # 削到底也不够
        self.assertEqual(out, [60, 60])

    def test_flow_layout_wraps_and_keeps_order(self):
        pos, total_w, total_h = dv.flow_layout([(300, 100), (300, 50), (500, 80), (100, 10)], 650, 10)
        self.assertEqual(pos, [(0, 0), (310, 0), (0, 110), (510, 110)])
        self.assertEqual(total_w, 610)
        self.assertEqual(total_h, 190)
        pos, _w, _h = dv.flow_layout([(900, 10), (100, 10)], 650, 10)  # 太宽的卡片自己占一排
        self.assertEqual(pos, [(0, 0), (0, 20)])
        self.assertEqual(dv.flow_layout([], 650, 10), ([], 0, 0))

    def test_keep_layout_only_for_small_truncation_changes(self):
        sec = wide_section()
        compact_w = dv.plan_table(sec, fake_measure, M, natural_width(sec) - 1).card_w - 1
        compact_w = dv.plan_table(sec, fake_measure, M, compact_w).card_w
        a = dv.plan_table(sec, fake_measure, M, compact_w - 60)
        b = dv.plan_table(sec, fake_measure, M, compact_w - 30)
        self.assertEqual((a.level, b.level), (dv.LEVEL_TRUNCATE, dv.LEVEL_TRUNCATE))
        self.assertTrue(dv.keep_layout(a, b, compact_w - 30, 64))
        self.assertFalse(dv.keep_layout(b, a, compact_w - 60, 64))   # 旧布局放不下了
        c = dv.plan_table(sec, fake_measure, M, 10 ** 6)
        self.assertFalse(dv.keep_layout(a, c, 10 ** 6, 64))


class TableModelTests(unittest.TestCase):
    def test_groups_ranges(self):
        t = dv.normalize(wide_section())
        self.assertTrue(t.two_level)
        self.assertEqual(t.groups, [("", 0, 1), ("Tokens", 1, 4), ("费用", 4, 6)])
        self.assertEqual(dv.group_of(t, 3), ("Tokens", 1, 4))
        self.assertEqual(dv.column_label(t, 5), ["费用", "累计"])
        self.assertEqual(dv.column_label(t, 0), ["模型"])

    def test_bad_groups_fall_back_to_single_level(self):
        sec = wide_section()
        sec["groups"] = [["", 1], ["Tokens", 9]]
        t = dv.normalize(sec)
        self.assertFalse(t.two_level)
        self.assertEqual(len(t.groups), len(t.columns))
        sec["short"] = ["x"]                                      # 长度不对就用完整列名
        self.assertEqual(dv.normalize(sec).short, sec["columns"])

    def test_merge_tones_and_separators(self):
        sec = {"title": "额度", "columns": ["厂商", "计划", "项目", "剩余"], "align": ["w", "w", "w", "e"],
               "rows": [["Claude", "Pro", "5h", "100%"], ["Claude", "Pro", "Week", "12%"],
                        ["Codex", "Pro", "Month", "97%"]],
               "merge": [0, 1], "tones": [["", "", "", ""], ["", "", "", "err"], ["", "", "", ""]]}
        t = dv.normalize(sec)
        self.assertEqual(t.display[1][:2], ["", ""])             # 同厂商同计划只显示第一行
        self.assertEqual(t.display[2][:2], ["Codex", "Pro"])     # 换厂商后计划照常显示
        self.assertEqual(t.rows[1][0], "Claude")                 # 数据仍然完整
        self.assertEqual(t.sep_before, {2})
        self.assertEqual(t.tones[1][3], "err")
        self.assertEqual(dv.tip_lines(t, 1, 3), ("Claude · Pro · Week · 剩余", "12%"))

    def test_total_row_and_tip_lines(self):
        t = dv.normalize(narrow_section())
        self.assertEqual(t.total_rows, {0})
        self.assertIn(1, t.sep_before)
        t = dv.normalize(wide_section())
        self.assertEqual(dv.tip_lines(t, 0, 5), ("claude-opus-5-5-with-a-long-name · 费用 · 累计", "$6,584.21"))
        self.assertEqual(dv.tip_lines(t, 0, 0), ("模型", "claude-opus-5-5-with-a-long-name"))
        client = {"title": "按客户端", "columns": ["客户端", "模型", "今日"], "align": ["w", "w", "e"],
                  "groups": [["", 1], ["", 1], ["Tokens", 1]], "rows": [["claude", "opus", "1"]]}
        self.assertEqual(dv.tip_lines(dv.normalize(client), 0, 2), ("claude · opus · Tokens · 今日", "1"))

    def test_empty_rows(self):
        t = dv.normalize({"title": "空", "columns": ["A", "B"], "rows": []})
        self.assertTrue(t.empty)
        self.assertEqual(t.display, [["—", "—"]])
        lay = dv.plan_table(t, fake_measure, M, 800)
        self.assertEqual(len(lay.cells), 1)
        t = dv.normalize({})
        self.assertEqual(t.columns, ["—"])

    def test_weak_values(self):
        for cell in ("0", "$0.00", "—", ""):
            self.assertTrue(dv.is_weak(cell))
        for cell in ("10", "$0.01", "0%", "合计"):
            self.assertFalse(dv.is_weak(cell))


class HelperTests(unittest.TestCase):
    def test_truncate_text(self):
        self.assertEqual(dv.truncate_text("abc", 30, fake_measure), "abc")
        cut = dv.truncate_text("abcdefghij", 55, fake_measure)
        self.assertTrue(cut.endswith(dv.ELLIPSIS))
        self.assertLessEqual(fake_measure(cut), 55)
        self.assertEqual(cut, "abc" + dv.ELLIPSIS)

    def test_wrap_text_keeps_words(self):
        lines = dv.wrap_text("hello world 中文说明 again", 80, fake_measure)
        for ln in lines:
            self.assertLessEqual(fake_measure(ln, "small"), 80)
        self.assertIn("hello", lines)
        self.assertEqual("".join(lines).replace(" ", ""), "helloworld中文说明again")
        self.assertEqual(dv.wrap_text("", 80, fake_measure), [])
        long = dv.wrap_text("x" * 25, 100, fake_measure)          # 超长单词按字拆
        self.assertEqual(long, ["x" * 10, "x" * 10, "x" * 5])

    def test_column_at(self):
        edges = dv.col_edges([10, 20, 30])
        self.assertEqual(edges, [0, 10, 30, 60])
        self.assertEqual(dv.column_at(edges, 0), 0)
        self.assertEqual(dv.column_at(edges, 10), 1)
        self.assertEqual(dv.column_at(edges, 59.5), 2)
        self.assertEqual(dv.column_at(edges, 60), -1)
        self.assertEqual(dv.column_at(edges, -1), -1)

    def test_place_tip_flips_and_clamps(self):
        view = (0, 0, 400, 300)
        self.assertEqual(dv.place_tip(100, 100, 80, 40, view, off=10), (110, 110))
        self.assertEqual(dv.place_tip(380, 100, 80, 40, view, off=10), (290, 110))   # 贴右翻到左
        self.assertEqual(dv.place_tip(100, 290, 80, 40, view, off=10), (110, 240))   # 贴底翻到上
        x, y = dv.place_tip(5, 5, 500, 40, view, off=10)                              # 比视区还宽：夹住
        self.assertEqual((x, y), (0, 15))

    def test_fit_tip_lines_truncates_to_view_width(self):
        lines = ("claude-opus-5-5 · 费用 · 累计", "x" * 40)
        self.assertEqual(dv.fit_tip_lines(lines, 10_000, fake_measure), lines)
        l1, l2 = dv.fit_tip_lines(lines, 120, fake_measure)
        self.assertLessEqual(fake_measure(l1, "small"), 120)
        self.assertLessEqual(fake_measure(l2, "bold"), 120)
        self.assertTrue(l1.endswith(dv.ELLIPSIS) and l2.endswith(dv.ELLIPSIS))
        self.assertEqual(dv.fit_tip_lines(("名称", ""), 5, fake_measure)[1], "")

    def test_section_signature_changes_with_content(self):
        a = wide_section()
        b = wide_section()
        self.assertEqual(dv.section_signature(a), dv.section_signature(b))
        b["rows"][0][1] = "1"
        self.assertNotEqual(dv.section_signature(a), dv.section_signature(b))


class DetailViewTkTests(unittest.TestCase):
    """真实 Tk Canvas 上的布局 / 增量更新 / 悬停 / 吸顶回归测试；无显示器时自动跳过。"""

    PALETTE = {
        "bg": "#f3f3f3", "card": "#ffffff", "fg": "#000000", "border": "#cccccc", "grid": "#cccccc",
        "sep": "#aaaaaa", "zebra": "#f7f7f7", "head_bg": "#eeeeee", "head_fg": "#333333",
        "weak": "#777777", "note": "#666666", "hov_row": "#e6f0fa", "hov_col": "#eef5fc",
        "hov_cell": "#dce8f5", "hov_head": "#cfe0f0", "tip_bg": "#222222", "tip_border": "#444444",
        "tip_fg": "#ffffff", "tip_sub": "#bbbbbb", "err": "#cc2222", "warn": "#b36b00",
    }

    @classmethod
    def setUpClass(cls):
        try:
            import tkinter as tk
            import tkinter.font as tkfont
            root = tk.Tk()
            root.geometry("900x650+40+40")
            root.update_idletasks()
        except Exception as exc:  # noqa: BLE001 - 无显示器 / 无 Tk
            raise unittest.SkipTest(f"Tk 不可用：{exc}")
        cls.tk = tk
        cls.root = root
        cls.font_text = tkfont.Font(root=root, family="Segoe UI", size=10)
        cls.font_bold = tkfont.Font(root=root, family="Segoe UI", size=10, weight="bold")
        cls.font_small = tkfont.Font(root=root, family="Segoe UI", size=9)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.root.destroy()
        except Exception:  # noqa: BLE001
            pass

    def setUp(self):
        self.frame = self.tk.Frame(self.root)
        self.frame.pack(fill="both", expand=True)
        self.view = dv.DetailView(
            self.frame,
            fonts={"text": self.font_text, "bold": self.font_bold, "small": self.font_small},
            palette=self.PALETTE, S=lambda n: int(n))
        self.root.update_idletasks()
        self.root.update()
        self.base_items = len(self.view.canvas.find_all())     # 固定的悬停 / 提示 item

    def tearDown(self):
        for job in (self.view._resize_job, self.view._settle_job, self.view._pending_job):
            if job is not None:
                try:
                    self.view.canvas.after_cancel(job)
                except Exception:  # noqa: BLE001
                    pass
        self.view._resize_job = self.view._settle_job = self.view._pending_job = None
        try:
            self.frame.destroy()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.root.update_idletasks()
            self.root.update()
        except Exception:  # noqa: BLE001
            pass

    def _sec(self, title, ncols=4, nrows=3, prefix="v", note=""):
        return {"title": title,
                "columns": [f"列{i}" for i in range(ncols)],
                "rows": [[f"{prefix}{r}-{i}" for i in range(ncols)] for r in range(nrows)],
                "align": ["w"] + ["e"] * (ncols - 1), "note": note}

    def _flush(self):
        for _ in range(80):
            if not any(card.pending for card in self.view.cards.values()):
                break
            self.view._build_pending()
            self.root.update()
        self.root.update_idletasks()
        self.root.update()

    def _assert_accounted(self):
        total = len(self.view.canvas.find_all())
        expected = self.base_items + sum(len(card.items) for card in self.view.cards.values())
        self.assertEqual(total, expected, "Canvas 上有未记账的残留 item")

    def _assert_inside_cards(self):
        c = self.view.canvas
        for title, card in self.view.cards.items():
            if card.pending:
                continue
            rect = card.items.get("card")
            self.assertIsNotNone(rect, title)
            outer = c.bbox(rect[0])
            for iid in c.find_withtag(card.tag):
                box = c.bbox(iid)
                if not box:
                    continue
                self.assertGreaterEqual(box[0], outer[0] - 1, (title, c.type(iid), box, outer))
                self.assertGreaterEqual(box[1], outer[1] - 1, (title, c.type(iid), box, outer))
                self.assertLessEqual(box[2], outer[2] + 1, (title, c.type(iid), box, outer))
                self.assertLessEqual(box[3], outer[3] + 1, (title, c.type(iid), box, outer))

    def test_update_churn_has_no_item_leak_or_stale_card_items(self):
        initial = [self._sec("A", 4, 4, "a"), self._sec("B", 6, 3, "b"), self._sec("C", 3, 6, "c")]
        self.view.update(initial)
        self._flush()
        self._assert_accounted()
        self._assert_inside_cards()

        variants = [
            [initial[2], initial[0], initial[1]],                         # 改序
            [self._sec("A", 4, 1, "x"), self._sec("B", 2, 5, "y")],       # 改行数 / 列数 / 删除 C
            [self._sec("A", 4, 1, "x"), self._sec("B", 2, 5, "y"), self._sec("D", 1, 1)],
            [],                                                          # 空 sections
            [self._sec("E", 8, 2, "e")],
            [self._sec("E", 8, 2, "changed", note="一句说明")],           # 同标题新数据
        ]
        for secs in variants:
            self.view.update(secs)
            self._flush()
            self._assert_accounted()
            self._assert_inside_cards()

        # 回到初始数据：仍不能有旧 item 残留
        self.view.update(copy.deepcopy(initial))
        self._flush()
        self._assert_accounted()
        self._assert_inside_cards()

    def test_row_and_column_shrink_removes_stale_cell_keys(self):
        sec = self._sec("变短", 5, 6, "s", note="第一版说明")
        self.view.update([sec])
        self._flush()
        card = self.view.cards["变短"]
        self.view.update([self._sec("变短", 2, 2, "n", note="新的说明\n第二行")])
        self._flush()
        card = self.view.cards["变短"]
        lay = card.layout
        expected_cells = {("cell", r, i) for r, row in enumerate(lay.cells) for i, cell in enumerate(row) if cell}
        actual_cells = {k for k in card.items if isinstance(k, tuple) and k and k[0] == "cell"}
        self.assertEqual(actual_cells, expected_cells)
        expected_zebra = {("zebra", r) for r in range(1, len(lay.cells), 2)}
        self.assertEqual({k for k in card.items if isinstance(k, tuple) and k and k[0] == "zebra"}, expected_zebra)
        expected_notes = {("note", i) for i in range(len(lay.note_lines))}
        self.assertEqual({k for k in card.items if isinstance(k, tuple) and k and k[0] == "note"}, expected_notes)
        self._assert_accounted()
        self._assert_inside_cards()

    def test_sticky_header_and_hover_after_both_scrolls(self):
        ncols, nrows = 20, 80
        sec = {"title": "宽长表", "columns": [f"列{i}" for i in range(ncols)],
               "rows": [[f"{r}-{i}" for i in range(ncols)] for r in range(nrows)],
               "align": ["w"] + ["e"] * (ncols - 1), "note": ""}
        self.view.update([sec])
        self._flush()
        card = self.view.cards["宽长表"]
        c = self.view.canvas
        c.yview_moveto(0.25)
        c.xview_moveto(0.35)
        self.root.update()
        lay = card.layout
        head0 = card.y + lay.head_top
        rows_bottom = card.y + lay.rows_top + len(lay.cells) * self.view.m.row_h
        expected = max(head0, min(c.canvasy(0), rows_bottom - lay.head_h_total))
        hbg = c.bbox(card.items["hbg"][0])
        self.assertLessEqual(abs(hbg[1] - (expected - 1)), 1, (hbg, expected, card.off))
        self.assertGreaterEqual(hbg[0], c.bbox(card.items["card"][0])[0] - 1)
        self.assertLessEqual(hbg[2], c.bbox(card.items["card"][0])[2] + 1)

        mx = int(c.winfo_width() / 2)
        top_y = int(c.canvasy(0) + 5)
        hit = self.view.hit_test(c.canvasx(mx), top_y)
        self.assertIsNotNone(hit)
        self.assertIs(hit[0], card)
        self.assertEqual(hit[1], -1)                           # 吸顶表头

        # 悬停在表头：提示框要落在可视区内
        self.view._on_motion(types.SimpleNamespace(x=mx, y=5))
        self.root.update()
        tip = c.bbox(self.view.tip_bg)
        view_l, view_t = c.canvasx(0), c.canvasy(0)
        view_r, view_b = c.canvasx(c.winfo_width()), c.canvasy(c.winfo_height())
        self.assertGreaterEqual(tip[0], view_l - 1)
        self.assertGreaterEqual(tip[1], view_t - 1)
        self.assertLessEqual(tip[2], view_r + 1)
        self.assertLessEqual(tip[3], view_b + 1)

        # 数据行仍能命中（吸顶表头下面）
        dy = int(c.canvasy(0) + lay.head_h_total + self.view.m.row_h * 1.5)
        hit = self.view.hit_test(c.canvasx(mx), dy)
        self.assertIsNotNone(hit)
        self.assertGreaterEqual(hit[1], 0)
        self.view._on_motion(types.SimpleNamespace(x=mx, y=int(dy - c.canvasy(0))))
        self.root.update()
        self.assertEqual(c.itemcget(self.view.h_row, "state"), "normal")

    def test_empty_sections_and_rows(self):
        self.view.update([])
        self._flush()
        self.assertEqual(self.view.card_count(), 1)
        self._assert_accounted()
        self._assert_inside_cards()
        self.view.update([{"title": "空表", "columns": ["A", "B"], "rows": [], "align": ["w", "e"]}])
        self._flush()
        card = self.view.cards["空表"]
        self.assertTrue(card.layout.table.empty)
        self.assertEqual(card.layout.cells, [["—", "—"]])
        self._assert_accounted()
        self._assert_inside_cards()

    def test_no_change_update_rebuilds_and_recounts_nothing(self):
        secs = [self._sec("A", 4, 3), self._sec("B", 2, 4)]
        self.assertTrue(self.view.update(secs))
        self._flush()
        builds = self.view.stats["builds"]
        self.assertFalse(self.view.update(copy.deepcopy(secs)))
        self.assertEqual(self.view.stats["builds"], builds)
        self._assert_accounted()

    def test_wheel_only_scrolls_when_content_overflows(self):
        self.view.update([self._sec("小", 2, 1)])
        self._flush()
        c = self.view.canvas
        before = c.yview()
        self.view.scroll_wheel(types.SimpleNamespace(delta=-120, state=0))
        self.assertEqual(c.yview(), before)                    # 不足一屏：不可滚

        self.view.update([self._sec("高", 3, 80)])
        self._flush()
        before = c.yview()
        self.view.scroll_wheel(types.SimpleNamespace(delta=-120, state=0))
        self.root.update()
        self.assertGreater(c.yview()[0], before[0])

        wide = {"title": "宽", "columns": [f"很长的列头{i}" for i in range(24)],
                "rows": [["值"] * 24], "align": ["w"] + ["e"] * 23, "note": ""}
        self.view.update([wide])
        self._flush()
        self.assertTrue(self.view._hbar_shown)
        before = c.xview()
        self.view.scroll_wheel(types.SimpleNamespace(delta=-120, state=0x1))
        self.root.update()
        self.assertGreater(c.xview()[0], before[0])

    def test_long_tip_is_truncated_inside_view(self):
        long_name = "一个非常非常长的模型名称" * 8
        self.view.update([{"title": "提示", "columns": ["名称", "值"], "rows": [[long_name, "1"]],
                           "align": ["w", "e"]}])
        self._flush()
        c = self.view.canvas
        card = self.view.cards["提示"]
        x = int(card.x + self.view.m.card_pad + 4)
        y = int(card.y + card.layout.rows_top + self.view.m.row_h / 2)
        self.view._on_motion(types.SimpleNamespace(x=x, y=y))
        self.root.update()
        tip = c.bbox(self.view.tip_bg)
        self.assertGreaterEqual(tip[0], c.canvasx(0) - 1)
        self.assertLessEqual(tip[2], c.canvasx(c.winfo_width()) + 1)
        self.assertTrue(c.itemcget(self.view.tip_2, "text").endswith(dv.ELLIPSIS))

    def test_height_only_relayout_refreshes_hover(self):
        self.view.update([self._sec("悬停", 3, 3)])
        self._flush()
        card = self.view.cards["悬停"]
        x = int(card.x + self.view.m.card_pad + 4)
        y = int(card.y + card.layout.rows_top + self.view.m.row_h / 2)
        self.view._on_motion(types.SimpleNamespace(x=x, y=y))
        self.assertIsNotNone(self.view._hover_key)
        self.view._pointer = (x, y)
        # 高度变化引发的重排：可用宽度不变，也要按实际指针刷新悬停（指针不在画布上 -> 收起）
        orig = self.view.canvas.winfo_pointerxy
        self.view.canvas.winfo_pointerxy = lambda: (-10_000, -10_000)
        try:
            self.view._relayout()
        finally:
            self.view.canvas.winfo_pointerxy = orig
        self.assertIsNone(self.view._hover_key)
        self.assertEqual(self.view.canvas.itemcget(self.view.tip_bg, "state"), "hidden")

    def test_pause_resume_and_destroy_cancel_jobs(self):
        self.view.update([self._sec("任务", 3, 3)])
        self.view._on_configure(None)
        self.assertIsNotNone(self.view._resize_job)
        self.view.pause()
        self.assertEqual((self.view._resize_job, self.view._settle_job, self.view._pending_job), (None, None, None))
        self.assertTrue(self.view._need_relayout)
        self.view._on_configure(None)
        self.assertIsNone(self.view._resize_job)                 # 暂停期间不排定时器
        self.view.resume()
        self.assertFalse(self.view._paused)
        self.assertFalse(self.view._need_relayout)
        self.view._on_configure(None)
        self.assertIsNotNone(self.view._settle_job)
        self.frame.destroy()                                      # <Destroy> 取消全部定时器
        self.assertEqual((self.view._resize_job, self.view._settle_job, self.view._pending_job), (None, None, None))

    def test_tiny_canvas_width_does_not_crash_or_overflow(self):
        self.frame.pack_propagate(False)
        self.frame.configure(width=1, height=1)
        self.view.canvas.configure(width=1, height=1)
        self.root.update_idletasks()
        self.root.update()
        self.view.update([self._sec("窄", 6, 3), self._sec("更窄", 2, 2)])
        self._flush()
        self.assertGreaterEqual(self.view._avail_width(), 200)
        self._assert_accounted()
        self._assert_inside_cards()


if __name__ == "__main__":
    unittest.main()
