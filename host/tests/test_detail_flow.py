"""数据明细：瀑布流分栏排版（离屏 Qt）。"""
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

from test_qt_feature_parity import HAS_QT, QtCase  # noqa: E402
from test_qt_detail_parity import load_detail  # noqa: E402

if HAS_QT:
    from PySide6.QtCore import QPoint


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailFlowTests(QtCase):
    def _page(self, width: int):
        from qt.detail import DetailPage
        from qt.theme import build_theme
        theme = build_theme(dark=False, scale=1.0)
        self.use_theme(theme)
        page = DetailPage(theme, period="all")
        page.resize(width, 900)
        page.show()
        self.app.processEvents()
        page.set_data(load_detail("all"))
        page.body._relayout()
        self.app.processEvents()
        self.addCleanup(page.deleteLater)
        return page

    def _second(self, body):
        xs = sorted(self._cols(body))
        return min(self._cols(body)[xs[1]], key=lambda c: c.y)

    def _cols(self, body):
        cols: dict[int, list] = {}
        for sid in body.section_ids():
            c = body.cards[sid]
            if sid not in body._SPAN:
                cols.setdefault(c.x, []).append(c)
        return cols

    def test_wide_viewport_masonry_columns_without_overlap(self):
        body = self._page(1400).body
        cols = self._cols(body)
        self.assertGreaterEqual(len(cols), 2)
        cards = [body.cards[s] for s in body.section_ids() if s not in body._SPAN]
        self.assertEqual(len({c.w for c in cards}), 1)
        for xs in cols.values():                      # 栏内：上一张底 + gap = 下一张顶
            xs.sort(key=lambda c: c.y)
            for a, b in zip(xs, xs[1:]):
                self.assertGreaterEqual(b.y, a.y + a.h + body._gap)
        allc = [body.cards[s] for s in body.section_ids()]
        for i, a in enumerate(allc):
            for b in allc[i + 1:]:
                apart = (a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y or b.y + b.h <= a.y)
                self.assertTrue(apart, (a.sid, b.sid))
        for c in allc:
            self.assertLessEqual(c.x + c.w, body.width() - body._margin + 1)

    def test_cards_go_to_shortest_column_and_stack_tightly(self):
        body = self._page(1400).body
        gap = body._gap
        nxt: dict[int, int] = {x: body._margin for x in self._cols(body)}
        for sid in body.section_ids():
            c = body.cards[sid]
            if sid in body._SPAN:
                self.assertEqual(c.y, max(nxt.values()))
                nxt = {x: c.y + c.h + gap for x in nxt}
            else:
                self.assertEqual(c.y, nxt[c.x])
                self.assertEqual(c.y, min(nxt.values()))
                nxt[c.x] = c.y + c.h + gap

    def test_trend_spans_full_block_width(self):
        body = self._page(1400).body
        trend = body.cards["trend"]
        xs = [c.x for s, c in body.cards.items() if s != "trend"]
        right = max(c.x + c.w for s, c in body.cards.items() if s != "trend")
        self.assertEqual(trend.x, min(xs))
        self.assertEqual(trend.x + trend.w, right)
        for s, c in body.cards.items():
            if s != "trend" and c.y < trend.y:
                self.assertLessEqual(c.y + c.h, trend.y)

    def test_narrow_viewport_is_single_column(self):
        body = self._page(420).body
        cards = [body.cards[s] for s in body.section_ids()]
        self.assertEqual(len({c.x for c in cards}), 1)
        self.assertEqual(len({c.w for c in cards}), 1)
        self.assertEqual(len({c.y for c in cards}), len(cards))

    def test_relayout_is_fast(self):
        import time
        body = self._page(1400).body
        t0 = time.perf_counter()
        for _ in range(20):
            body._relayout()
        per = (time.perf_counter() - t0) / 20
        print(f"relayout {per * 1000:.2f} ms")
        self.assertLess(per, 0.05)

    def test_models_card_hugs_content(self):
        body = self._page(1400).body
        avail = body._avail_width()
        card = body.cards["models"]
        self.assertLess(card.w, avail * 0.7)
        right = 0.0
        for kind, coords, opts in card.ops.items:
            if kind == "rect":
                right = max(right, coords[2])
            elif kind == "text" and opts.get("anchor", "w") == "e":
                right = max(right, coords[0])
            elif kind == "text":
                right = max(right, coords[0] + body._measure(opts["text"], opts["font"]))
        self.assertGreaterEqual(card.w - 2 * body._S(16) + 1, right)

    def test_hit_and_scroll_in_second_column(self):
        body = self._page(1400).body
        second = self._second(body)
        hits = [h for h in second.ops.hits if h.action]
        if hits:
            h = hits[0]
            pos = QPoint(int(second.x + body._S(16) + h.x0 + 2), int(second.y + (h.y0 + h.y1) / 2))
            got = body._hit_test(pos)
            self.assertIsNotNone(got)
            self.assertEqual(got[0].sid, second.sid)
        self.assertTrue(body.scroll_to(second.sid))
        self.app.processEvents()
        self.assertEqual(body.visible_section(), second.sid)

    # ---- 评审修复回归 ----
    def _ctx_for(self, w):
        import detail_layout
        from qt.theme import build_theme
        theme = build_theme(dark=False, scale=1.0)
        self.use_theme(theme)
        from PySide6.QtGui import QFontMetricsF
        fm = QFontMetricsF(theme.font())
        return detail_layout.Ctx(measure=lambda t, k="text": fm.horizontalAdvance(str(t)),
                                 ls={"bold": 18, "text": 18, "small": 16, "num": 18, "num_s": 16},
                                 S=lambda n: int(round(n)), pal=detail_layout.make_palette(theme.colors),
                                 w=w, now=None, multi_device=True)

    def test_fit_card_never_elides_more_than_full_width(self):
        import dataclasses
        import detail_layout
        data = load_detail("all")
        long = "very-long-name-" * 6
        sections = {
            "models": dataclasses.replace(data.models, rows=tuple(
                dataclasses.replace(r, name=long + str(i)) for i, r in enumerate(data.models.rows))),
            "projects": dataclasses.replace(data.projects, rows=tuple(
                dataclasses.replace(r, name=long + str(i)) for i, r in enumerate(data.projects.rows))),
            "sessions": dataclasses.replace(data.sessions, rows=tuple(
                dataclasses.replace(r, name=long + str(i), title=long + str(i))
                for i, r in enumerate(data.sessions.rows))),
        }
        for sid, section in sections.items():
            for w in (560, 760, 1000):
                with self.subTest(sid=sid, w=w):
                    ctx = self._ctx_for(w)
                    full = detail_layout.build_card(sid, section, ctx)
                    ops, cw = detail_layout.fit_card(sid, section, ctx, min_w=320)
                    self.assertLessEqual(cw, w)
                    texts = lambda o: [x[2]["text"] for x in o.items if x[0] == "text"]
                    self.assertEqual(texts(ops), texts(full))

    def test_focus_dropped_when_data_changes_layout(self):
        from qt.detail import DetailPage
        from qt.theme import build_theme
        theme = build_theme(dark=False, scale=1.0)
        self.use_theme(theme)
        page = DetailPage(theme, period="all")
        page.resize(900, 600)
        page.show()
        self.app.processEvents()
        self.addCleanup(page.deleteLater)
        body = page.body
        body.set_data(None)
        body._relayout()
        self.assertTrue(body.scroll_to("trend"))
        body.set_data(load_detail("all"))
        body._relayout()
        self.app.processEvents()
        if body._scroll_top() == 0:
            self.assertEqual(body.visible_section(), body.section_ids()[0])

    def test_context_target_resolves_clicked_card(self):
        body = self._page(1400)
        page = body
        b = page.body
        second = self._second(b)
        local = QPoint(int(second.x + second.w // 2), int(second.y + 5))
        self.assertEqual(page._context_target(b.mapToGlobal(local)), second.sid)
        self.assertNotEqual(b.visible_section(), second.sid)
        gap = QPoint(int(second.x - b._gap // 2), int(second.y + 5))
        self.assertEqual(page._context_target(b.mapToGlobal(gap)), b.visible_section())
        from unittest import mock
        with mock.patch("qt.detail.QMenu") as menu:
            menu.return_value.addAction.return_value = mock.MagicMock()
            page._popup_layout(b.mapToGlobal(local), second.sid)
        order = list(b.order)
        i = order.index(second.sid)
        if i > 0:
            page._move_visible_section(-1, second.sid)
            self.assertEqual(b.order[i - 1], second.sid)

    def test_hover_cleared_on_relayout(self):
        body = self._page(1400).body
        sid = next(s for s in body.section_ids() if any(h.action for h in body.cards[s].ops.hits))
        body._hover = (sid, 0)
        body.expanded["__x"] = None
        body.ledger_page = body.ledger_page          # no-op
        body.cards[sid].sig = None                   # 强制该卡重排
        body._relayout()
        self.assertIsNone(body._hover)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailVisibleCoverTests(DetailFlowTests):
    def test_visible_section_prefers_card_covering_top(self):
        page = self._page(1400)
        page.resize(1400, 500)
        self.app.processEvents()
        body = page.body
        bar = page.scroll.verticalScrollBar()
        for v in range(0, bar.maximum() + 1, 7):
            bar.setValue(v)
            self.app.processEvents()
            top = body._scroll_top() + body._margin
            sid = body.visible_section()
            covering = [s for s in body.section_ids()
                        if body.cards[s].y <= top < body.cards[s].y + body.cards[s].h]
            if covering:
                self.assertIn(sid, covering, (v, sid, covering))
