"""Qt 数据明细：7 周期 / 7 板块 / 展开三数 / 额度刻度 / 趋势切换 / 每日账本 / 左侧栏。

对照 Tk 版 detail_layout.py（同一套纯排版 build_card）与设计规范。
"""
from __future__ import annotations

import copy
import dataclasses
import json
import sys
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

from test_qt_feature_parity import FIXTURE_TM, HAS_QT, QtCase, RecordingMenu  # noqa: E402

if HAS_QT:
    from PySide6.QtCore import QPoint, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QMenu


def click_tab(tabs, key: str) -> None:
    """真实鼠标点击分段胶囊（set_active 由 click 逻辑完成，而不是直接改属性）。"""
    for k, _text, rect in tabs._rects():
        if k == key:
            pos = rect.center()
            press = QMouseEvent(QMouseEvent.Type.MouseButtonPress, pos, pos,
                                Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                Qt.KeyboardModifier.NoModifier)
            release = QMouseEvent(QMouseEvent.Type.MouseButtonRelease, pos, pos,
                                  Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton,
                                  Qt.KeyboardModifier.NoModifier)
            tabs.mousePressEvent(press)
            tabs.mouseReleaseEvent(release)
            return
    raise AssertionError(f"没有 {key!r} 这个胶囊")


def load_detail(period: str = "all"):
    import detail_data
    raw = json.loads(FIXTURE_TM.read_text(encoding="utf-8"))
    return detail_data.build_detail(raw, period)


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailPageTests(QtCase):
    def _page(self, *, dark=False, period="all"):
        from qt.detail import DetailPage
        from qt.theme import build_theme
        theme = build_theme(dark=dark, scale=1.0)
        self.use_theme(theme)
        page = DetailPage(theme, period=period)
        page.resize(1180, 900)
        page.show()
        self.app.processEvents()
        data = load_detail(period)
        page.set_data(data)
        page.body._relayout()
        self.app.processEvents()
        self.addCleanup(page.deleteLater)
        return page, data

    def _hits(self, body, sid, kind):
        card = body.cards[sid]
        return [h for h in card.ops.hits if h.action and h.action[0] == kind]

    def test_seven_period_pills_and_signal(self):
        import detail_data
        page, _ = self._page(period="today")
        self.assertEqual([k for k, _ in page.period_tabs._items], list(detail_data.PERIODS))
        self.assertEqual(len(page.period_tabs._items), 7)
        seen = []
        page.period_changed.connect(seen.append)
        click_tab(page.period_tabs, "7d")
        self.assertEqual(page.body.period, "7d")
        self.assertEqual(seen, ["7d"])
        self.assertEqual(page.period_tabs.active, "7d")

    def test_card_width_capped_and_centered(self):
        page, _ = self._page()
        page.resize(1700, 900)
        self.app.processEvents()
        body = page.body
        body._relayout()
        self.app.processEvents()
        cap = body._S(body.MAX_CARD_W)
        self.assertLessEqual(body._width, cap)
        vpw = page.scroll.viewport().width()
        self.assertGreater(body._ox, body._margin)
        self.assertLessEqual(abs((body._ox - 0) - (vpw - body._ox - body._width)), 2)   # 左右留白相等
        # 命中坐标跟着居中偏移
        card = body.cards["models"]
        h = next(h for h in card.ops.hits if h.action and h.action[0] == "expand")
        pos = QPoint(int(body._ox + body._S(16) + h.x0 + 2), int(card.y + (h.y0 + h.y1) / 2))
        got = body._hit_test(pos)
        self.assertIsNotNone(got)
        self.assertEqual(got[2].action, h.action)

    def test_seven_sections_and_cards(self):
        import detail_layout
        page, data = self._page()
        self.assertEqual(page.body.section_ids(),
                         ["models", "quota", "tools", "projects", "sessions", "devices", "trend"])
        self.assertEqual(page.body.section_ids(), list(detail_layout.SECTION_IDS))
        for sid in detail_layout.SECTION_IDS:
            card = page.body.cards[sid]
            self.assertGreater(card.h, 30, sid)
            self.assertGreater(card.y, 0, sid)
            self.assertGreater(len(card.ops.texts()), 1, sid)
        # 容器高度 = 卡片总高 + 间距
        self.assertGreater(page.body.minimumHeight(), 1000)

    def test_model_row_expands_three_numbers(self):
        page, _ = self._page()
        body = page.body
        card = body.cards["models"]
        h0 = card.h
        hits = [h for h in card.ops.hits if h.action and h.action[0] == "expand"]
        self.assertTrue(hits, "模型行应可展开")
        key = hits[0].action[2]
        body.activate(hits[0].action)
        self.assertEqual(body.expanded["models"], key)
        card = body.cards["models"]
        self.assertGreater(card.h, h0)
        text = " ".join(card.ops.texts())
        self.assertIn("输入（缓存命中）", text)
        self.assertIn("输入（缓存未命中）", text)
        self.assertIn("输出", text)
        # 再点一次收起
        hits = [h for h in card.ops.hits if h.action and h.action[0] == "expand" and h.action[2] == key]
        body.activate(hits[0].action)
        self.assertIsNone(body.expanded["models"])
        self.assertEqual(body.cards["models"].h, h0)

    def test_tool_row_expands_three_numbers(self):
        page, _ = self._page()
        body = page.body
        hits = [h for h in body.cards["tools"].ops.hits if h.action and h.action[0] == "expand"]
        self.assertTrue(hits)
        body.activate(hits[0].action)
        text = " ".join(body.cards["tools"].ops.texts())
        self.assertIn("输入（缓存命中）", text)
        self.assertIn("输入（缓存未命中）", text)
        self.assertIn("输出", text)

    def test_quota_scale_and_codex_reset_credits(self):
        page, data = self._page()
        card = page.body.cards["quota"]
        texts = card.ops.texts()
        self.assertIn("剩余", texts)
        # windowMinutes -> 时间进度刻度（track 背景 + 已用 + 重置标记都是 line/rect）
        quota_rects = [op for op in card.ops.items if op[0] == "rect"]
        self.assertGreater(len(quota_rects), 10)
        codex = next(a for a in data.quota.accounts if a.provider_id == "codex")
        self.assertGreater(codex.reset_credits_count, 0)
        tips = [h.tip for h in card.ops.hits if h.tip]
        self.assertTrue(any("可重置" in t and str(codex.reset_credits_count) in t for t in tips), tips)
        self.assertIn(str(codex.reset_credits_count), texts)
        # 每个额度账户都画出窗口标签 / 百分比
        joined = " ".join(texts)
        self.assertIn("%", joined)

    def test_trend_modes_metric_and_stack_switch(self):
        page, data = self._page()
        body = page.body
        seen = []
        body.trend_changed.connect(lambda opts: seen.append(dict(opts)))
        for name, value in (("mode", "kline"), ("metric", "cost"), ("stack", "model")):
            hits = [h for h in body.cards["trend"].ops.hits
                    if h.action and h.action[0] == "trend" and h.action[1] == name and h.action[2] == value]
            self.assertTrue(hits, f"缺少趋势切换 {name}={value}")
            body.activate(hits[0].action)
            self.app.processEvents()
            self.assertEqual(body.trend[name], value)
        self.assertTrue(seen)
        self.assertEqual(seen[-1]["mode"], "kline")
        self.assertEqual(seen[-1]["metric"], "cost")
        self.assertEqual(seen[-1]["stack"], "model")
        # 两种图都建得出来
        self.assertGreater(body.cards["trend"].h, 100)

    def test_trend_solo_and_daily_ledger(self):
        page, data = self._page()
        body = page.body
        solo_hits = [h for h in body.cards["trend"].ops.hits if h.action and h.action[0] == "solo"]
        self.assertTrue(solo_hits, "点击图例应能单独查看一个系列")
        body.activate(solo_hits[0].action)
        self.assertEqual(body.solo[body.trend["stack"]], solo_hits[0].action[1])
        # 每日账本
        card = body.cards["trend"]
        h0 = card.h
        self.assertIn("每日明细", card.ops.texts())
        import tm_format
        for row in data.trend.ledger[:3]:
            self.assertIn(tm_format.short_date(row.date), card.ops.texts())
        # 展开某一天 -> 当天工具 / 模型明细（选一个当天也有趋势点的日期）
        point_dates = {p.date for p in data.trend.points}
        day_hits = [h for h in card.ops.hits
                    if h.action and h.action[0] == "expand" and h.action[1] == "trend"
                    and h.action[2] in point_dates]
        self.assertTrue(day_hits)
        body.activate(day_hits[0].action)
        self.assertEqual(body.expanded["trend"], day_hits[0].action[2])
        self.assertGreater(body.cards["trend"].h, h0)

    def test_daily_ledger_paging(self):
        page, data = self._page()
        body = page.body
        base = data.trend.ledger[0]
        rows = []
        for i in range(130):
            rows.append(dataclasses.replace(base, date=f"2025-{i // 28 + 1:02d}-{i % 28 + 1:02d}",
                                            tokens=100 + i))
        data = dataclasses.replace(data, trend=dataclasses.replace(data.trend, ledger=rows))
        body.set_data(data)
        card = body.cards["trend"]
        self.assertIn("第 1–60 条，共 130 条", card.ops.texts())
        next_hits = [h for h in card.ops.hits if h.action == ("page", 1)]
        self.assertTrue(next_hits)
        body.activate(next_hits[0].action)
        self.assertEqual(body.ledger_page, 1)
        self.assertIn("第 61–120 条，共 130 条", body.cards["trend"].ops.texts())
        body.activate(("page", 2))
        self.assertIn("第 121–130 条，共 130 条", body.cards["trend"].ops.texts())

    def test_layout_hide_order_and_anchors(self):
        import detail_layout
        page, _ = self._page()
        body = page.body
        order = list(detail_layout.SECTION_IDS)
        body.set_layout(order, ["quota"])
        self.assertNotIn("quota", body.section_ids())
        self.assertIsNone(body.cards.get("quota"))
        # 自定义顺序：趋势放最前
        order2 = ["trend", *[s for s in order if s != "trend"]]
        body.set_layout(order2, [])
        self.assertEqual(body.section_ids()[0], "trend")
        anchors = [body.cards[s].y for s in body.section_ids()]
        self.assertEqual(anchors, sorted(anchors))
        # 恢复默认
        body.set_layout(detail_layout.SECTION_IDS, [])
        self.assertEqual(body.section_ids(), list(detail_layout.SECTION_IDS))

    def test_scroll_to_and_visible_section(self):
        page, _ = self._page()
        body = page.body
        self.assertTrue(body.scroll_to("quota"))
        self.app.processEvents()
        self.assertEqual(body.visible_section(), "quota")
        self.assertTrue(body.scroll_to("trend"))
        self.app.processEvents()
        self.assertIn(body.visible_section(), ("trend", "devices", "sessions"))

    def test_layout_menu_lists_sections_and_reset(self):
        page, _ = self._page()
        reset = []
        page.reset_layout_requested.connect(lambda: reset.append(1))
        with mock.patch("qt.detail.QMenu", RecordingMenu):
            page._popup_layout(QPoint(4, 4))
        menu = RecordingMenu.last
        self.assertIsNotNone(menu)
        actions = [(a.text(), a.isChecked(), a.isEnabled()) for a in menu.actions() if not a.isSeparator()]
        separators = sum(1 for a in menu.actions() if a.isSeparator())
        texts = [t for t, _c, _e in actions]
        for sid, title in [("models", "模型"), ("quota", "额度"), ("tools", "工具"), ("projects", "项目"),
                           ("sessions", "会话"), ("devices", "设备"), ("trend", "趋势")]:
            self.assertIn(title, texts)
        self.assertIn("恢复默认布局", texts)
        self.assertEqual(separators, 1)
        self.assertTrue(dict((t, c) for t, c, _e in actions)["模型"])
        # 触发恢复默认动作
        menu.actions()[-1].trigger()
        self.assertEqual(reset, [1])
        menu.deleteLater()

    def test_context_menu_opens_same_layout_menu(self):
        page, _ = self._page()
        seen = []

        class PosMenu(RecordingMenu):
            def exec(self, *args, **kwargs):  # noqa: A003
                seen.append(args[0] if args else None)
                type(self).last = self
                return None

        with mock.patch("qt.detail.QMenu", PosMenu):
            page._show_context_menu_at(QPoint(12, 34))
        self.assertEqual(seen, [QPoint(12, 34)])

    def test_hidden_section_toggle_signal_and_height(self):
        page, _ = self._page()
        h0 = page.body.minimumHeight()
        changed = []
        page.layout_changed.connect(lambda order, hidden: changed.append((list(order), list(hidden))))
        page._toggle_section("devices", False)
        self.assertIn("devices", page.body.hidden)
        self.assertLess(page.body.minimumHeight(), h0)
        self.assertEqual(changed[-1][1], ["devices"])
        page._toggle_section("devices", True)
        self.assertNotIn("devices", page.body.hidden)
        self.assertEqual(page.body.minimumHeight(), h0)

    def test_dark_theme_builds_and_uses_tm_colors(self):
        page, _ = self._page(dark=True)
        self.assertTrue(page.body._dark)
        import tm_colors
        self.assertEqual(page.body._color_for("model", "deepseek-v4.1-flash"),
                         tm_colors.model_color("deepseek-v4.1-flash", True))
        self.assertEqual(page.body._color_for("client", "claude"),
                         tm_colors.client_color("claude", True))
        # 纸色 / 卡片色来自 token
        self.assertEqual(page.body._pal["card"].lower(), "#23211e")
        self.assertEqual(page.body._pal["bg"].lower(), "#141311")


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailMainWindowTests(QtCase):
    def test_detail_period_persists_and_refreshes_in_background(self):
        win, ctl, path, _ = self.make_window()
        with mock.patch.object(ctl, "refresh_detail") as refresh:
            win._on_data_tab("detail")
            refresh.assert_called_with(win._detail_period)
            refresh.reset_mock()
            click_tab(win._detail_page.period_tabs, "7d")
            refresh.assert_called_once_with("7d")
        data = self.wait_config(path, lambda d: (d.get("v2") or {}).get("detail_period") == "7d")
        self.assertEqual(win._detail_period, "7d")
        self.assertEqual(win._detail_page.period_tabs.active, "7d")
        self.assertEqual(data["v2"]["detail_period"], "7d")

    def test_detail_layout_persists(self):
        win, ctl, path, _ = self.make_window()
        win._detail_page._toggle_section("quota", False)
        data = self.wait_config(path, lambda d: "quota" in ((d.get("v2") or {}).get("detail_hidden") or []))
        self.assertEqual(data["v2"]["detail_hidden"], ["quota"])
        self.assertIn("quota", win._detail_page.body.hidden)
        # 恢复默认
        win._reset_detail_layout()
        self.assertEqual(win._detail_page.body.section_ids(),
                         ["models", "quota", "tools", "projects", "sessions", "devices", "trend"])
        self.wait_config(path, lambda d: not ((d.get("v2") or {}).get("detail_hidden") or []))

    def test_detail_trend_persists(self):
        win, ctl, path, _ = self.make_window()
        win._on_detail_trend({"mode": "kline", "metric": "cost", "stack": "model"})
        data = self.wait_config(path, lambda d: ((d.get("v2") or {}).get("detail_trend") or {}).get("mode") == "kline")
        self.assertEqual(data["v2"]["detail_trend"],
                         {"mode": "kline", "metric": "cost", "stack": "model"})
        self.assertEqual(win._detail_trend["metric"], "cost")

    def test_trend_toggle_from_page_updates_window(self):
        win, ctl, path, _ = self.make_window()
        win._detail_page.set_data(load_detail("all"))
        self.app.processEvents()
        body = win._detail_page.body
        hits = [h for h in body.cards["trend"].ops.hits
                if h.action and h.action[0] == "trend" and h.action[1:3] == ("mode", "kline")]
        body.activate(hits[0].action)
        self.app.processEvents()
        self.assertEqual(win._detail_trend["mode"], "kline")
        self.wait_config(path, lambda d: ((d.get("v2") or {}).get("detail_trend") or {}).get("mode") == "kline")


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class DetailMissingFeatureTests(QtCase):
    def _page(self, *, dark=False, period="all"):
        return DetailPageTests._page(self, dark=dark, period=period)

    def test_detail_sidebar_lists_seven_sections(self):
        """切到数据明细后左侧栏只列 7 板块（点击定位 / 滚动高亮 / 设置按钮）。"""
        win, ctl, path, _ = self.make_window()
        win._on_data_tab("detail")
        self.assertEqual([t.title for t in win._tiles.tiles.values()],
                         ["模型", "额度", "工具", "项目", "会话", "设备", "趋势"])

    def test_detail_layout_can_be_reordered_from_ui(self):
        """布局菜单可以上移 / 下移改板块顺序。"""
        page, _ = self._page()
        with mock.patch("qt.detail.QMenu", RecordingMenu):
            page._popup_layout(QPoint(4, 4))
        texts = [a.text() for a in RecordingMenu.last.actions()]
        self.assertTrue(any("上移" in t for t in texts))

    def test_visible_section_highlight_in_sidebar(self):
        """滚动 / 切到明细时左侧栏有当前板块高亮。"""
        win, ctl, path, _ = self.make_window()
        win._on_data_tab("detail")
        self.assertTrue(hasattr(win, "detail_nav") and win.detail_nav._current)


if __name__ == "__main__":
    unittest.main()
