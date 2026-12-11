"""detail_layout：数据明细页各板块的纯排版（文字测量注入，不打开任何窗口）。

数据来自 tests/fixtures/hub-devices.detail.json（脱敏合成），经 detail_data.build_detail。
"""
from __future__ import annotations

import colorsys
import dataclasses
import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import detail_data as dd  # noqa: E402
import detail_layout as dv  # noqa: E402
import tm_colors  # noqa: E402
import ui_tokens  # noqa: E402

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "hub-devices.detail.json"
NOW = datetime(2026, 3, 11, 10, 0, tzinfo=timezone.utc)
RAW = json.loads(FIXTURE.read_text(encoding="utf-8"))
LS = {"bold": 20, "text": 19, "small": 17, "num": 18, "num_s": 16}
OLD_CONTROLS = ("↑", "↓", "▾", "⋮⋮", "≡")


def is_blue(rgb: tuple[int, int, int]) -> bool:
    """色相 195°–260°、饱和度 > 0.35、不太暗；青 (#0e8a9a) 不算。"""
    r, g, b = (v / 255.0 for v in rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    return s > 0.35 and v > 0.25 and 195 / 360 <= h <= 260 / 360


def fake_measure(text: str, kind: str = "text") -> int:
    """ASCII 7px、其它 13px（粗体 +1）。"""
    return sum(7 if ord(ch) < 128 else 13 for ch in str(text)) + (len(str(text)) if kind == "bold" else 0)


def palette(dark: bool = False) -> dict:
    return dv.make_palette(dict(ui_tokens.token_colors(dark), dark=dark))


def ctx(w: int = 640, dark: bool = False, **kw) -> dv.Ctx:
    return dv.Ctx(measure=fake_measure, ls=LS, S=lambda v: int(round(v)), pal=palette(dark), w=w, now=NOW,
                  dark=dark, **kw)


def data(period: str = "7d", raw=RAW):
    return dd.build_detail(raw, period, NOW)


def hex_rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def all_colors(ops: dv.Ops) -> set[str]:
    out = set()
    for _kind, _c, opts in ops.items:
        for key in ("fill", "outline", "color"):
            if opts.get(key):
                out.add(opts[key])
    return out


class NormalizeTests(unittest.TestCase):
    def test_period_aliases_and_fallback(self):
        for key in dv.PERIODS:
            self.assertEqual(dv.normalize_period(key), key)
        self.assertEqual(dv.normalize_period("allTime"), "all")
        self.assertEqual(dv.normalize_period("last30"), "30d")
        self.assertEqual(dv.normalize_period("bogus"), "today")
        self.assertEqual(dv.normalize_period(None), "today")
        self.assertEqual([dv.PERIOD_LABELS[k] for k in dv.PERIODS],
                         ["今日", "昨日", "本周", "7天", "30天", "本月", "累计"])

    def test_layout_drops_old_ids_dedupes_and_appends_missing(self):
        order, hidden = dv.normalize_layout(["trend", "overview", "trend", "models", "model_summary"],
                                            ["quota", "daily", "nope"])
        self.assertEqual(order, ["trend", "models", "quota", "tools", "projects", "sessions", "devices"])
        self.assertEqual(hidden, ["quota"])
        self.assertEqual(dv.normalize_layout(None, None), (list(dv.SECTION_IDS), []))
        self.assertEqual(list(dv.SECTION_IDS), ["models", "quota", "tools", "projects", "sessions", "devices", "trend"])

    def test_trend_options(self):
        self.assertEqual(dv.normalize_trend(None), dv.TREND_DEFAULTS)
        self.assertEqual(dv.normalize_trend({"mode": "kline", "metric": "cost", "stack": "x"}),
                         {"mode": "kline", "metric": "cost", "stack": "client"})


class HelperTests(unittest.TestCase):
    def test_truncate(self):
        self.assertEqual(dv.truncate_text("abc", 100, fake_measure), "abc")
        cut = dv.truncate_text("abcdefghijklmnop", 50, fake_measure)
        self.assertTrue(cut.endswith(dv.ELLIPSIS))
        self.assertLessEqual(fake_measure(cut), 50)
        self.assertEqual(dv.truncate_text("abc", 0, fake_measure), "")

    def test_number_formats_follow_tm(self):
        self.assertEqual(dv.pct1(0.5983), "59.8%")
        self.assertEqual(dv.pct1(0), "0.0%")
        self.assertEqual(dv.delta_text(None), "—")
        self.assertEqual(dv.delta_text(149.6), "+150%")
        self.assertEqual(dv.delta_text(-93.4), "-93%")
        self.assertEqual(dv.delta_text(0.2), "0%")

    def test_mix(self):
        self.assertEqual(dv.mix("#000000", "#ffffff", 0.5), "#808080")
        self.assertEqual(dv.mix("#123456", "#ffffff", 0), "#123456")

    def test_palette_has_no_blue_light_and_dark(self):
        for dark in (False, True):
            pal = palette(dark)
            colors = [v for v in pal.values() if isinstance(v, str)]
            for c in colors:
                self.assertFalse(is_blue(hex_rgb(c)), (dark, c))
            self.assertEqual(pal["card"], ui_tokens.token_colors(dark)["raised"])
            self.assertEqual(pal["ink"], ui_tokens.token_colors(dark)["ink"])
            self.assertNotIn("series", pal)                     # 数据系列色走 tm_colors

    def test_series_colors_follow_tm_brand(self):
        for dark in (False, True):
            c = ctx(dark=dark, color=lambda kind, key, d=dark: (
                tm_colors.model_color(key, d) if kind == "model" else tm_colors.client_color(key, d)))
            self.assertEqual(c.color("client", "claude"), tm_colors.client_color("claude", dark))
            self.assertEqual(c.color("model", "claude-sonnet-4-5"),
                             tm_colors.model_color("claude-sonnet-4-5", dark))


class AttributionTests(unittest.TestCase):
    def test_model_rows_like_tm_attribution(self):
        d = data("7d")
        ops = dv.build_card("models", d.models, ctx())
        texts = ops.texts()
        self.assertEqual(texts[0], "模型")
        row = d.models.rows[0]
        self.assertIn(row.name, texts)
        from tm_format import format_compact_tokens
        self.assertIn(format_compact_tokens(row.tokens), texts)
        self.assertIn(dv.attr_cost_text(row), texts)            # 行内显示价格，不再显示占比
        self.assertNotIn(f"{row.share * 100:.1f}%", texts)
        self.assertFalse(any(t.endswith("%") for t in texts))
        expands = [h.action for h in ops.hits if h.action and h.action[0] == "expand"]
        self.assertEqual(len(expands), min(len(d.models.rows), dv.ATTR_ROWS))

    def test_attr_cost_text_unpriced(self):
        from types import SimpleNamespace as NS
        from tm_format import format_cost
        self.assertEqual(dv.attr_cost_text(NS(cost=12.5, unpriced_tokens=0)), format_cost(12.5))
        self.assertTrue(dv.attr_cost_text(NS(cost=12.5, unpriced_tokens=0)).startswith("$"))
        self.assertEqual(dv.attr_cost_text(NS(cost=0.0, unpriced_tokens=500)), "—")      # 全部未计价
        self.assertEqual(dv.attr_cost_text(NS(cost=2.0, unpriced_tokens=500)), format_cost(2.0) + "+")  # 部分未计价

    def test_attribution_fits_narrow_column(self):
        d = data("7d")
        for sid in ("models", "tools"):
            ops = dv.build_card(sid, dv.section_of(d, sid), ctx(w=288))
            self.assertLessEqual(_max_x(ops), 288, sid)

    def test_expanded_model_row_lists_three_numbers(self):
        d = data("7d")
        row = d.models.rows[0]
        collapsed = dv.build_card("models", d.models, ctx())
        ops = dv.build_card("models", d.models, ctx(expanded=row.name))
        texts = ops.texts()
        for label in ("输入（缓存命中）", "输入（缓存未命中）", "输出"):
            self.assertIn(label, texts)
            self.assertNotIn(label, collapsed.texts())
        from tm_format import detail_percent_label, format_compact_tokens
        p = row.parts
        self.assertIn(format_compact_tokens(p.input_cache_hit), texts)
        self.assertIn(format_compact_tokens(p.input_cache_miss), texts)
        self.assertIn(format_compact_tokens(p.output), texts)
        self.assertIn(detail_percent_label(p.input_hit_pct), texts)
        self.assertNotIn("未分类", texts)                       # 未分类 = 0 时不加行
        self.assertGreater(ops.h, collapsed.h)

    def test_unclassified_row_only_when_positive(self):
        d = data("7d")
        row = d.models.rows[0]
        parts = dataclasses.replace(row.parts, unclassified=42)
        rows = dv._token_rows(parts)
        self.assertEqual([r[0] for r in rows], ["输入（缓存命中）", "输入（缓存未命中）", "输出", "未分类"])

    def test_tools_rows_and_expand(self):
        d = data("30d")
        tool = d.tools.rows[0]
        ops = dv.build_card("tools", d.tools, ctx(expanded=tool.key))
        self.assertEqual(ops.texts()[0], "工具")
        self.assertIn(tool.name, ops.texts())
        self.assertIn("输入（缓存命中）", ops.texts())
        self.assertIn(("expand", "tools", tool.key), [h.action for h in ops.hits])

    def test_at_most_six_rows(self):
        d = data("7d")
        many = tuple(dataclasses.replace(d.models.rows[0], name=f"m{i}") for i in range(10))
        sec = dataclasses.replace(d.models, rows=many)
        ops = dv.build_card("models", sec, ctx())
        self.assertEqual(len([h for h in ops.hits if h.action and h.action[0] == "expand"]), 6)


class SectionTests(unittest.TestCase):
    def test_every_section_builds_for_every_period(self):
        for period in dv.PERIODS:
            d = data(period)
            for sid in dv.SECTION_IDS:
                for dark in (False, True):
                    with self.subTest(period=period, sid=sid, dark=dark):
                        ops = dv.build_card(sid, dv.section_of(d, sid), ctx(dark=dark))
                        self.assertGreater(ops.h, 40)
                        self.assertEqual(ops.texts()[0], dv.SECTION_TITLES[sid])

    def test_empty_data_every_section(self):
        empty = dd.build_detail(None, "today", NOW)
        want = {"models": "暂无数据", "tools": "暂无数据", "projects": "暂无数据", "sessions": "暂无数据",
                "devices": "该周期不提供此明细", "trend": "该周期不提供此明细", "quota": "暂未配置额度监控"}
        for sid in dv.SECTION_IDS:
            with self.subTest(sid=sid):
                ops = dv.build_card(sid, dv.section_of(empty, sid), ctx())
                self.assertIn(want[sid], ops.texts())
                self.assertFalse([h for h in ops.hits if h.action])
        self.assertIn("暂无数据", dv.build_card("models", None, ctx()).texts())

    def test_zero_and_unsupported_texts(self):
        d = data("7d")
        zero = dataclasses.replace(d.models, status="zero", rows=())
        self.assertIn("本周期暂无使用", dv.build_card("models", zero, ctx()).texts())
        sessions_all = data("all").sessions
        self.assertEqual(sessions_all.status, "unsupported")
        self.assertIn("该周期不提供此明细", dv.build_card("sessions", sessions_all, ctx()).texts())

    def test_partial_note(self):
        d = data("7d")
        sec = dataclasses.replace(d.projects, complete=False)
        self.assertIn("部分数据", dv.build_card("projects", sec, ctx()).texts())
        self.assertNotIn("部分数据", dv.build_card("projects", dataclasses.replace(sec, complete=True), ctx()).texts())

    def test_quota_windows_reset_and_time_tick(self):
        d = data("7d")
        ops = dv.build_card("quota", d.quota, ctx())
        texts = ops.texts()
        acc = d.quota.accounts[0]
        self.assertIn(acc.name, " ".join(texts))
        self.assertIn("剩余", texts)
        for w in acc.windows:
            self.assertIn(dv._quota_reading(w), texts)
        paced = [w for a in d.quota.accounts for w in a.windows if w.pace_remaining_percent is not None]
        self.assertTrue(paced)
        tips = [h.tip for h in ops.hits if h.tip and h.tip.startswith("时间已过")]
        self.assertEqual(len(tips), len(paced))                 # 每个有 windowMinutes 的窗口一道时间刻度
        codex = [a for a in d.quota.accounts if a.reset_credits_count > 0]
        self.assertTrue(codex)
        self.assertIn(str(codex[0].reset_credits_count), texts)
        self.assertTrue(any(k == "icon" and o["name"] == "refresh" for k, _c, o in ops.items))
        self.assertIn(f"可重置 {codex[0].reset_credits_count} 次", [h.tip for h in ops.hits])

    def test_quota_reading_rules(self):
        acc = data("7d").quota.accounts[0]
        w = acc.windows[0]
        self.assertEqual(dv._quota_reading(dataclasses.replace(w, plan_status="expired")), "已过期")
        self.assertEqual(dv._quota_reading(dataclasses.replace(w, plan_status="", value="", is_credits=False,
                                                                detail="", remaining_percent=41.5)), "42%")
        self.assertEqual(dv._quota_reading(dataclasses.replace(w, plan_status="", value="", is_credits=True,
                                                                credits_text="¥58.68")), "¥58.68")

    def test_projects_sessions_devices(self):
        d = data("7d")
        proj = d.projects.rows[0]
        ops = dv.build_card("projects", d.projects, ctx(expanded=proj.key))
        self.assertIn(proj.name, ops.texts())
        self.assertTrue(any(t.endswith("%") for t in ops.texts()))
        if proj.models:
            self.assertIn(proj.models[0][0], ops.texts())
        sess = d.sessions.rows[0]
        ops = dv.build_card("sessions", d.sessions, ctx(expanded=sess.key))
        self.assertIn("调用", ops.texts())
        self.assertIn("最近使用", ops.texts())
        self.assertLessEqual(len([h for h in ops.hits if h.action]), dv.WORK_ROWS)
        dev = d.devices.rows[0]
        ops = dv.build_card("devices", d.devices, ctx(expanded=dev.id))
        self.assertIn(dev.name, " ".join(ops.texts()))
        self.assertIn("更新", ops.texts())

    def test_device_expired_shows_dash_not_zero(self):
        d = data("7d")
        rows = (dataclasses.replace(d.devices.rows[0], tokens=None, status="expired", share=None),)
        sec = dataclasses.replace(d.devices, rows=rows, shares_valid=False)
        texts = dv.build_card("devices", sec, ctx()).texts()
        self.assertGreaterEqual(texts.count("—"), 2)
        self.assertNotIn("0", texts)

    def test_no_old_card_controls(self):
        d = data("30d")
        for sid in dv.SECTION_IDS:
            ops = dv.build_card(sid, dv.section_of(d, sid), ctx())
            for t in ops.texts():
                for sym in OLD_CONTROLS:
                    self.assertNotIn(sym, t, (sid, t))
            kinds = {h.action[0] for h in ops.hits if h.action}
            self.assertLessEqual(kinds, {"expand", "trend", "solo", "page"}, sid)
            self.assertFalse(any(a[0] == "trend" and a[1] == "period" for a in (h.action for h in ops.hits if h.action)))

    def test_sections_use_tokens_and_tm_series_colors(self):
        d = data("30d")
        for dark in (False, True):
            pal = palette(dark)
            allowed = {v for v in pal.values() if isinstance(v, str)}
            for r in d.tools.rows:
                allowed.add(tm_colors.client_color(r.key, dark))
            for p in d.trend.points:
                for s in p.clients:
                    allowed.add(tm_colors.client_color(s.id, dark))
                for s in p.models:
                    allowed.add(tm_colors.model_color(s.id, dark))
            for r in d.models.rows:
                allowed.add(tm_colors.model_color(r.name, dark))
            for a in d.quota.accounts:
                allowed.add(tm_colors.provider_color(a.provider_id, dark))
            allowed |= set(tm_colors.FALLBACK_MODEL_COLORS)
            # 趋势图 / 图例的弱化色：品牌色往卡片底混
            allowed |= {dv.mix(c, pal["card"], t)
                        for c in list(allowed) for t in (0.28, 0.6, 0.84)}
            for sid in dv.SECTION_IDS:
                c = ctx(dark=dark, color=lambda kind, key, dd_=dark: (
                    tm_colors.model_color(key, dd_) if kind == "model" else tm_colors.client_color(key, dd_)))
                used = all_colors(dv.build_card(sid, dv.section_of(d, sid), c))
                extra = used - allowed
                self.assertFalse(extra, (sid, dark, extra))


class TrendTests(unittest.TestCase):
    def test_series_order_by_total_then_name(self):
        d = data("30d")
        keys, totals, labels = dv.trend_series(d.trend.points, "client", "tokens")
        self.assertEqual(keys, sorted(totals, key=lambda k: (-totals[k], k)))
        self.assertTrue(all(k in labels for k in keys))

    def test_bars_legend_ledger(self):
        d = data("30d")
        ops = dv.build_card("trend", d.trend, ctx(w=900))
        texts = ops.texts()
        for t in ("柱状图", "K 线", "Tokens", "成本", "按工具", "按模型", "每日明细", "日期", "主要工具", "环比"):
            self.assertIn(t, texts)
        self.assertIn(("trend", "mode", "kline"), [h.action for h in ops.hits])
        solos = [h.action for h in ops.hits if h.action and h.action[0] == "solo"]
        self.assertTrue(solos)
        ledger_rows = [h.action for h in ops.hits if h.action and h.action[0] == "expand"]
        self.assertEqual(len(ledger_rows), len(d.trend.ledger))
        from tm_format import short_date
        self.assertIn(short_date(d.trend.ledger[0].date), texts)

    def test_kline_and_cost_and_model_axis(self):
        d = data("30d")
        ops = dv.build_card("trend", d.trend, ctx(w=900, trend={"mode": "kline", "metric": "cost", "stack": "model"}))
        texts = ops.texts()
        self.assertIn("主要模型", texts)
        self.assertFalse([h for h in ops.hits if h.action and h.action[0] == "solo"])   # K 线没有图例
        self.assertTrue([h for h in ops.hits if h.tip and "开" in h.tip])
        candles = dv.candle_buckets(d.trend.points, "tokens", 3)
        self.assertEqual(candles[-1]["end"], d.trend.points[-1].date)
        for c in candles:
            self.assertLessEqual(c["low"], c["high"])

    def test_ledger_pages_of_sixty(self):
        d = data("30d")
        base = d.trend.ledger[0]
        many = tuple(dataclasses.replace(base, date=f"2025-{1 + i // 28:02d}-{1 + i % 28:02d}") for i in range(130))
        sec = dataclasses.replace(d.trend, ledger=many)
        ops = dv.build_card("trend", sec, ctx(w=900))
        rows = [h for h in ops.hits if h.action and h.action[0] == "expand"]
        self.assertEqual(len(rows), dv.LEDGER_PAGE)
        self.assertIn("第 1–60 条，共 130 条", ops.texts())
        self.assertIn(("page", 1), [h.action for h in ops.hits])
        last = dv.build_card("trend", sec, ctx(w=900, page=2))
        self.assertEqual(len([h for h in last.hits if h.action and h.action[0] == "expand"]), 10)
        self.assertNotIn(("page", 3), [h.action for h in last.hits])

    def test_day_expand_lists_series(self):
        d = data("30d")
        day = d.trend.ledger[0]
        ops = dv.build_card("trend", d.trend, ctx(w=900, expanded=day.date))
        pt = next(p for p in d.trend.points if p.date == day.date)
        for s in pt.clients:
            self.assertIn(s.label, " ".join(ops.texts()))


def _rects(ops: dv.Ops) -> list[tuple]:
    return [c for kind, c, _o in ops.items if kind == "rect"]


def _max_x(ops: dv.Ops, skip_title: bool = True) -> float:
    """所有文字 / 矩形的最右 x（e 锚点文字按 x 本身，w 锚点按 x + 宽）。"""
    xs = []
    for i, (kind, c, o) in enumerate(ops.items):
        if skip_title and c[1] < 45:             # 标题行（部分数据 / 剩余 / 趋势控件）不算
            continue
        if kind == "rect":
            xs.append(c[2])
        elif kind == "text":
            x = c[0] + (fake_measure(o["text"], o["font"]) if o.get("anchor", "w") == "w" else 0)
            xs.append(x)
    return max(xs)


class CompactWidthTests(unittest.TestCase):
    """卡片再宽，横条也不拉长，数值紧跟在条后。"""

    W = 1300

    def test_attribution_bars_short_values_close(self):
        d = data("7d")
        for sid in ("models", "tools"):
            ops = dv.build_card(sid, dv.section_of(d, sid), ctx(w=self.W))
            tracks = [r for r in _rects(ops) if r[3] - r[1] <= 6 and r[2] - r[0] > 20]
            self.assertTrue(tracks)
            self.assertTrue(all(r[2] - r[0] <= dv.ATTR_BAR_MAX for r in tracks), sid)
            self.assertLess(_max_x(ops), 700, sid)
            rows = [h for h in ops.hits if h.action and h.action[0] == "expand"]
            self.assertTrue(all(h.x1 < 720 for h in rows))

    def test_quota_track_short_value_follows(self):
        d = data("7d")
        ops = dv.build_card("quota", d.quota, ctx(w=self.W))
        tracks = [r for r in _rects(ops) if r[2] - r[0] > 30]
        self.assertTrue(all(r[2] - r[0] <= dv.QUOTA_TRACK_MAX for r in tracks))
        self.assertLess(_max_x(ops), 700)

    def test_devices_projects_sessions_compact(self):
        d = data("7d")
        for sid, cap in (("devices", dv.DEVICE_BAR_MAX), ("projects", dv.PROJECT_BAR_MAX)):
            ops = dv.build_card(sid, dv.section_of(d, sid), ctx(w=self.W))
            bars = [r for r in _rects(ops) if r[3] - r[1] <= 6 and r[2] - r[0] > 20]
            self.assertTrue(bars, sid)
            self.assertTrue(all(r[2] - r[0] <= cap + 0.5 for r in bars), sid)
            self.assertLess(_max_x(ops), 800, sid)
        ops = dv.build_card("sessions", d.sessions, ctx(w=self.W))
        self.assertLess(_max_x(ops), 800)

    def test_trend_legend_columns_fixed(self):
        d = data("30d")
        ops = dv.build_card("trend", d.trend, ctx(w=self.W))
        solos = [h for h in ops.hits if h.action and h.action[0] == "solo"]
        self.assertTrue(solos)
        self.assertTrue(all(h.x1 - h.x0 <= dv.LEGEND_COL_W for h in solos))


class LedgerDetailTests(unittest.TestCase):
    def test_columns_and_drop_when_narrow(self):
        wide = dv.ledger_columns(ctx(w=900))
        self.assertEqual(list(wide), list(dv.LEDGER_COLUMNS))
        narrow = dv.ledger_columns(ctx(w=520))
        self.assertNotIn("msgs", narrow)
        for key in ("date", "name", "tokens", "cost", "delta"):
            self.assertIn(key, narrow)
        self.assertLessEqual(max(x1 for _x0, x1 in narrow.values()), 520 + 0.5)
        tiny = dv.ledger_columns(ctx(w=320))
        self.assertNotIn("comp", tiny)

    def test_row_has_weekday_messages_active_and_composition(self):
        d = data("30d")
        ops = dv.build_card("trend", d.trend, ctx(w=900))
        texts = ops.texts()
        for t in ("构成", "消息", "活跃"):
            self.assertIn(t, texts)
        r = d.trend.ledger[0]
        self.assertIn(dv._weekday(r.date), texts)
        self.assertIn(dv.active_text(r.active_ms), texts)
        self.assertEqual(dv.active_text(0), "—")
        self.assertEqual(dv.active_text(3 * 3600_000 + 12 * 60_000), "3h12m")

    def test_expanded_day_lists_tools_and_models(self):
        d = data("30d")
        day = d.trend.ledger[0]
        pt = next(p for p in d.trend.points if p.date == day.date)
        ops = dv.build_card("trend", d.trend, ctx(w=900, expanded=day.date))
        joined = " ".join(ops.texts())
        self.assertIn("按工具", ops.texts())
        if pt.models:
            self.assertIn("按模型", ops.texts())
            self.assertIn(pt.models[0].label, joined)


class TrendTrimTests(unittest.TestCase):
    def _pt(self, date, tokens):
        return dd.TrendPoint(date=date, has_record=tokens > 0, known=True, tokens=tokens, cost=0.0,
                             unpriced_tokens=0, messages=0, active_ms=0,
                             clients=(dd.SeriesValue("claude", "Claude", tokens, 0.0),) if tokens else (),
                             models=(), top_client_id="", top_client_label="")

    def _days(self, n, start="2026-01-01"):
        from datetime import date, timedelta
        d0 = date.fromisoformat(start)
        return [(d0 + timedelta(days=i)).isoformat() for i in range(n)]

    def test_leading_empty_days_trimmed_keep_seven(self):
        days = self._days(60)
        pts = [self._pt(d, 100 if i >= 50 else 0) for i, d in enumerate(days)]
        out = dv.trim_leading_points(pts)
        self.assertEqual(out[0].date, days[50])
        pts = [self._pt(d, 100 if i >= 57 else 0) for i, d in enumerate(days)]
        self.assertEqual(len(dv.trim_leading_points(pts)), dv.TREND_MIN_DAYS)

    def test_stray_early_days_before_long_gap_trimmed(self):
        days = self._days(200)
        pts = [self._pt(d, 5 if i == 0 else 10_000 if i >= 150 else 0) for i, d in enumerate(days)]
        self.assertEqual(dv.trim_leading_points(pts)[0].date, days[150])
        big = [self._pt(d, 100_000 if i == 0 else 10_000 if i >= 150 else 0) for i, d in enumerate(days)]
        self.assertEqual(dv.trim_leading_points(big)[0].date, days[0])     # 早期不是零星 → 不裁

    def test_all_period_chart_starts_at_data(self):
        d = data("all")
        if d.trend.status == "ready":
            ops = dv.build_card("trend", d.trend, ctx(w=900))
            self.assertGreater(ops.h, 40)


class UnsupportedCompactTests(unittest.TestCase):
    def test_unsupported_is_single_line(self):
        sec = data("all").sessions
        self.assertEqual(sec.status, "unsupported")
        ops = dv.build_card("sessions", sec, ctx())
        self.assertIn("该周期不提供此明细", ops.texts())
        zero = dv.build_card("models", dataclasses.replace(data("7d").models, status="zero", rows=()), ctx())
        self.assertLess(ops.h, zero.h)
        self.assertLessEqual(ops.h, dv.head_height(ctx()) + 12)
        self.assertFalse([h for h in ops.hits if h.action])


if __name__ == "__main__":
    unittest.main()
