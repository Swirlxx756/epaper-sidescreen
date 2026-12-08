"""Studio V2 原子数据中心单元测试（不依赖 tkinter、不联网）。"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import studio_data as sd
import studio_canvas as sl

T_NOW = datetime(2026, 11, 26, 14, 30, tzinfo=timezone.utc)


def _make_open_meteo_payload(
    now: datetime = T_NOW,
    *,
    cur_temp: float = 22.4,
    cur_feels: float = 20.1,
    cur_hum: int = 60,
    cur_precip: float = 0.0,
    cur_code: int = 2,
    cur_wind: float = 15.0,
    cur_wdir: float = 135.0,
    cur_pressure: float = 1013.2,
    rain_hours: dict[int, tuple[int, float, int]] | None = None,
    day1_tmax: float = 19.0,
) -> dict:
    """构造 Open-Meteo 富预报 JSON 样本。rain_hours: {offset_h: (prob, precip_mm, code)}。"""
    base = now.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    rain_hours = rain_hours or {}
    h_time, h_temp, h_prob, h_prec, h_code, h_uv = [], [], [], [], [], []
    for k in range(36):
        dt = base + timedelta(hours=k)
        prob, prec, code = rain_hours.get(k, (10, 0.0, 1))
        h_time.append(dt.strftime("%Y-%m-%dT%H:00"))
        h_temp.append(round(18.0 + (k % 12) * 0.6, 1))
        h_prob.append(prob)
        h_prec.append(prec)
        h_code.append(code)
        h_uv.append(5.5 if 10 <= dt.hour <= 15 else 0.5)

    base_d = base.date()
    d_dates = [(base_d + timedelta(days=i)).isoformat() for i in range(5)]
    return {
        "current": {
            "time": base.strftime("%Y-%m-%dT%H:30"),
            "temperature_2m": cur_temp,
            "apparent_temperature": cur_feels,
            "relative_humidity_2m": cur_hum,
            "precipitation": cur_precip,
            "weather_code": cur_code,
            "wind_speed_10m": cur_wind,
            "wind_direction_10m": cur_wdir,
            "surface_pressure": cur_pressure,
            "is_day": 1,
        },
        "hourly": {
            "time": h_time,
            "temperature_2m": h_temp,
            "precipitation_probability": h_prob,
            "precipitation": h_prec,
            "weather_code": h_code,
            "uv_index": h_uv,
        },
        "daily": {
            "time": d_dates,
            "weather_code": [cur_code, 61, 0, 2, 3],
            "temperature_2m_max": [24.0, day1_tmax, 23.0, 25.0, 22.0],
            "temperature_2m_min": [15.0, 12.0, 14.0, 16.0, 13.0],
            "precipitation_probability_max": [75, 60, 10, 20, 30],
            "precipitation_sum": [3.2, 1.5, 0.0, 0.0, 0.2],
            "sunrise": [f"{d}T06:30" for d in d_dates],
            "sunset": [f"{d}T17:30" for d in d_dates],
            "uv_index_max": [6.5, 4.2, 7.1, 6.0, 5.0],
        },
    }


class WeatherFetchCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        sd.clear_weather_cache()

    def tearDown(self) -> None:
        sd.clear_weather_cache()

    def test_categories_and_resolved_field_contract(self):
        self.assertEqual(
            sd.DATA_CATEGORIES,
            (
                ("weather", "天气与降雨预测"),
                ("quota", "各家额度明细"),
                ("tokens", "Token 与模型"),
                ("todo", "待办与目标"),
                ("system", "时间与硬件"),
                ("custom", "自定义与倒数日"),
            ),
        )
        rf = sd.ResolvedField(field_id="wx.temp", label="气温", value="22°C")
        self.assertEqual(rf.sub, "")
        self.assertIsNone(rf.pct)
        self.assertFalse(rf.is_alert)
        self.assertEqual(rf.unit, "")
        self.assertEqual(rf.series, [])

    def test_rich_weather_url_contains_required_params(self):
        url = sd.rich_weather_url(31.2304, 121.4737)
        for token in (
            "latitude=31.2304",
            "longitude=121.4737",
            "precipitation",
            "wind_direction_10m",
            "surface_pressure",
            "uv_index",
            "precipitation_sum",
            "sunrise",
            "sunset",
            "uv_index_max",
            "forecast_days=5",
            "timezone=auto",
        ):
            self.assertIn(token, url)

    def test_fetch_cache_ttl_and_rounding_key(self):
        fake_now = [1000.0]
        payload = json.dumps(_make_open_meteo_payload()).encode("utf-8")
        calls = []

        def fake_fetch(url: str, timeout: float) -> bytes:
            calls.append((url, timeout))
            return payload

        with patch.object(sd, "_CLOCK", side_effect=lambda: fake_now[0]):
            self.assertIsNone(sd.get_cached_rich_weather(31.2304, 121.4737))
            res = sd.fetch_rich_weather(31.23041, 121.47372, place="Shanghai", timeout=4.5, fetch=fake_fetch)
            self.assertIsNotNone(res)
            self.assertEqual(res["place"], "Shanghai")
            self.assertEqual(len(res["hourly"]), 36)
            self.assertEqual(len(res["daily"]), 5)
            self.assertFalse(res["sample"])
            self.assertEqual(len(calls), 1)

            # 3 位小数圆整命中同一缓存键，并允许覆盖 place
            hit = sd.get_cached_rich_weather(31.23044, 121.47369, place="上海")
            self.assertIsNotNone(hit)
            self.assertEqual(hit["place"], "上海")

            # 超过 10 分钟 (600s) 后缓存失效
            fake_now[0] += 601.0
            self.assertIsNone(sd.get_cached_rich_weather(31.2304, 121.4737))

    def test_fetch_error_returns_none_and_invalid_coords_safe(self):
        def boom(_url: str, _timeout: float) -> bytes:
            raise OSError("offline")

        self.assertIsNone(sd.fetch_rich_weather(31.2, 121.4, fetch=boom))
        self.assertIsNone(sd.fetch_rich_weather(999.0, 0.0, fetch=boom))
        self.assertIsNone(sd.get_cached_rich_weather(None, 121.4))

    def test_trigger_background_weather_fetch_dedupes_and_calls_done(self):
        gate = threading.Event()
        done_ev = threading.Event()
        received = []
        fetch_count = [0]

        def slow_fetch(lat: float, lon: float, place: str = "", timeout: float = 6.0):
            fetch_count[0] += 1
            gate.wait(2.0)
            parsed = sd.parse_rich_weather(_make_open_meteo_payload(), place=place)
            with sd._WEATHER_LOCK:
                sd._WEATHER_CACHE[sd._cache_key(lat, lon)] = (sd._CLOCK(), parsed)
            return parsed

        with patch.object(sd, "fetch_rich_weather", side_effect=slow_fetch):
            sd.trigger_background_weather_fetch(
                31.23, 121.47, place="Shanghai",
                on_done=lambda d: (received.append(d), done_ev.set()),
            )
            # 在途期间重复触发应去重，不会重复启动第二次拉取
            sd.trigger_background_weather_fetch(31.2301, 121.4701, place="Shanghai")
            gate.set()
            self.assertTrue(done_ev.wait(2.0))

            self.assertEqual(fetch_count[0], 1)
            self.assertEqual(len(received), 1)
            self.assertIsNotNone(received[0])

            # 已有有效缓存时再触发不会再次拉取
            sd.trigger_background_weather_fetch(31.23, 121.47, place="Shanghai")
            time.sleep(0.05)
            self.assertEqual(fetch_count[0], 1)


class WeatherMetricsTests(unittest.TestCase):
    def test_rain_eta_raining_now_by_precip_and_code(self):
        # 情况 1：当前降水量 > 0.05
        wx = sd.parse_rich_weather(
            _make_open_meteo_payload(cur_precip=1.4, cur_code=2, rain_hours={0: (85, 1.4, 61), 1: (90, 2.0, 63)})
        )
        ctx = {"now": T_NOW, "weather": wx}
        eta = sd.resolve_field(ctx, "wx.rain_eta")
        self.assertEqual(eta.value, "正在降雨")
        self.assertIn("1.4mm", eta.sub)
        self.assertIn("90%", eta.sub)
        self.assertEqual(eta.pct, 90.0)
        self.assertTrue(eta.is_alert)

        # 情况 2：当前 weather_code 为雨雪雷暴（即使 precip=0）
        wx2 = sd.parse_rich_weather(
            _make_open_meteo_payload(cur_precip=0.0, cur_code=61, rain_hours={0: (70, 0.3, 61)})
        )
        eta2 = sd.resolve_field({"now": T_NOW, "weather": wx2}, "wx.rain_eta")
        self.assertEqual(eta2.value, "正在降雨")
        self.assertTrue(eta2.is_alert)

    def test_rain_eta_in_1h_3h_and_10h(self):
        # 1h 内有雨
        wx1 = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={1: (55, 0.4, 61)}))
        eta1 = sd.resolve_field({"now": T_NOW, "weather": wx1}, "wx.rain_eta")
        self.assertEqual(eta1.value, "1h 内有雨")
        self.assertIn("15:00", eta1.sub)
        self.assertIn("55%", eta1.sub)
        self.assertEqual(eta1.pct, 55.0)
        self.assertTrue(eta1.is_alert)

        # 3h 后有雨
        wx3 = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={3: (72, 1.2, 63)}))
        eta3 = sd.resolve_field({"now": T_NOW, "weather": wx3}, "wx.rain_eta")
        self.assertEqual(eta3.value, "3h 后有雨")
        self.assertEqual(eta3.sub, "17:00 概率 72%")
        self.assertEqual(eta3.pct, 72.0)
        self.assertTrue(eta3.is_alert)

        # 10h 后有雨，低概率 45% -> 不告警；高概率 68% -> 告警
        wx10_low = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={10: (45, 0.1, 61)}))
        eta10_low = sd.resolve_field({"now": T_NOW, "weather": wx10_low}, "wx.rain_eta")
        self.assertEqual(eta10_low.value, "10h 后有雨")
        self.assertFalse(eta10_low.is_alert)

        wx10_hi = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={10: (68, 0.8, 61)}))
        eta10_hi = sd.resolve_field({"now": T_NOW, "weather": wx10_hi}, "wx.rain_eta")
        self.assertEqual(eta10_hi.value, "10h 后有雨")
        self.assertTrue(eta10_hi.is_alert)

    def test_rain_eta_dry_24h(self):
        wx_dry = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={2: (20, 0.0, 2), 5: (25, 0.0, 2)}))
        eta = sd.resolve_field({"now": T_NOW, "weather": wx_dry}, "wx.rain_eta")
        self.assertEqual(eta.value, "未来12h无雨")
        self.assertEqual(eta.sub, "最高降水率 25%")
        self.assertEqual(eta.pct, 25.0)
        self.assertFalse(eta.is_alert)

        prob12 = sd.resolve_field({"now": T_NOW, "weather": wx_dry}, "wx.rain_prob_12h")
        self.assertEqual(prob12.value, "25%")
        self.assertEqual(prob12.pct, 25.0)
        self.assertFalse(prob12.is_alert)

    def test_hourly_series_and_derived_weather_fields(self):
        wx = sd.parse_rich_weather(_make_open_meteo_payload(rain_hours={3: (65, 0.9, 61)}, day1_tmax=19.0), place="Shanghai")
        ctx = {"now": T_NOW, "weather": wx}

        hrain = sd.resolve_field(ctx, "wx.hourly_rain_12h")
        self.assertEqual(len(hrain.series), 12)
        self.assertEqual(hrain.value, "3h 后有雨")
        self.assertTrue(all({"label", "value", "sub", "alert"} <= set(pt.keys()) for pt in hrain.series))
        self.assertTrue(any(pt["alert"] for pt in hrain.series))

        htemp = sd.resolve_field(ctx, "wx.hourly_temp_12h")
        self.assertEqual(len(htemp.series), 12)
        self.assertIn("°C", htemp.value)
        htemp_f = sd.resolve_field(ctx, "wx.hourly_temp_12h", {"unit": "F"})
        self.assertIn("°F", htemp_f.value)

        temp = sd.resolve_field(ctx, "wx.temp")
        self.assertEqual(temp.value, "22°C")
        self.assertIn("Shanghai", temp.sub)

        feels = sd.resolve_field(ctx, "wx.feels_like")
        self.assertEqual(feels.value, "20°C")
        self.assertIn("-2", feels.sub)

        hum = sd.resolve_field(ctx, "wx.humidity")
        self.assertEqual(hum.value, "60%")
        self.assertEqual(hum.pct, 60.0)

        wind = sd.resolve_field(ctx, "wx.wind")
        self.assertEqual(wind.value, "15 km/h")
        self.assertIn("东南风", wind.sub)

        uv = sd.resolve_field(ctx, "wx.uv")
        self.assertIn("UV", uv.value)
        self.assertIsNotNone(uv.pct)

        pres = sd.resolve_field(ctx, "wx.pressure")
        self.assertEqual(pres.value, "1013 hPa")

        delta = sd.resolve_field(ctx, "wx.temp_delta")
        self.assertEqual(delta.value, "明日 -5°C")
        self.assertTrue(delta.is_alert)

        daily5 = sd.resolve_field(ctx, "wx.daily_5d")
        self.assertEqual(len(daily5.series), 5)
        self.assertEqual(daily5.series[0]["label"], "今天")
        self.assertEqual(daily5.series[1]["label"], "明天")

    def test_daylight_progress_before_mid_and_after(self):
        wx = sd.parse_rich_weather(_make_open_meteo_payload())  # sunrise 06:30, sunset 17:30 (11h = 660min)
        # 日出前 05:30 -> 0%
        before = sd.resolve_field({"now": datetime(2026, 11, 26, 5, 30, tzinfo=timezone.utc), "weather": wx}, "wx.daylight")
        self.assertEqual(before.value, "06:30 / 17:30")
        self.assertEqual(before.pct, 0.0)
        self.assertIn("距日出", before.sub)

        # 正午 12:00 -> 330/660 = 50.0%
        mid = sd.resolve_field({"now": datetime(2026, 11, 26, 12, 0, tzinfo=timezone.utc), "weather": wx}, "wx.daylight")
        self.assertEqual(mid.pct, 50.0)
        self.assertIn("50%", mid.sub)

        # 日落后 19:00 -> 100%
        after = sd.resolve_field({"now": datetime(2026, 11, 26, 19, 0, tzinfo=timezone.utc), "weather": wx}, "wx.daylight")
        self.assertEqual(after.pct, 100.0)
        self.assertIn("已日落", after.sub)

    def test_weather_alerts(self):
        wx_storm = sd.parse_rich_weather(_make_open_meteo_payload(cur_code=95))
        al = sd.resolve_field({"now": T_NOW, "weather": wx_storm}, "wx.alert")
        self.assertEqual(al.value, "雷暴预警")
        self.assertTrue(al.is_alert)

        wx_heat = sd.parse_rich_weather(_make_open_meteo_payload(cur_temp=37.5))
        al_h = sd.resolve_field({"now": T_NOW, "weather": wx_heat}, "wx.alert")
        self.assertEqual(al_h.value, "高温预警")
        self.assertTrue(al_h.is_alert)

        wx_calm = sd.parse_rich_weather(_make_open_meteo_payload(cur_temp=22.0, day1_tmax=23.0))
        al_c = sd.resolve_field({"now": T_NOW, "weather": wx_calm}, "wx.alert")
        self.assertEqual(al_c.value, "天气平稳")
        self.assertFalse(al_c.is_alert)


class QuotaTokenTodoSystemCustomTests(unittest.TestCase):
    def _sample_ctx(self) -> dict:
        # 指向不存在的 tm_file，确保单元测试不读取本机实时 hub-devices.json，完全确定性
        ctx = sl.build_studio_data_context(
            {"v2": {"tm_file": "__studio_data_test_nonexistent__.json"}},
            last_msgs={},
            now=T_NOW,
        )
        # 注入 Antigravity 子项与一个动态扩展厂商 OpenCode
        ctx["quota"]["p"][2]["txt"] = [{"s": "4 Argon 80%"}, {"s": "C/G 72%/9%", "w": 1}]
        ctx["quota"]["p"].append({
            "n": "OpenCode",
            "plan": "Go",
            "i": [{"l": "5h", "left": 54, "rst": "3h10m"}, {"l": "Month", "left": 88}],
        })
        return sd.enrich_studio_context(ctx)

    def test_enrich_studio_context_offline_and_cached_weather(self):
        sd.clear_weather_cache()
        try:
            # 1) 无配置时自动升级为含 36h 逐时数据的富示例天气
            enriched = sd.enrich_studio_context({"now": T_NOW}, cfg={})
            self.assertTrue(enriched["weather"]["rich"])
            self.assertTrue(enriched["weather"]["sample"])
            self.assertGreaterEqual(len(enriched["weather"]["hourly"]), 24)
            self.assertEqual(sd.resolve_field(enriched, "wx.rain_eta").value, "3h 后有雨")

            # 2) 命中缓存时优先使用缓存富天气，无需联网
            payload = json.dumps(_make_open_meteo_payload(rain_hours={2: (75, 1.0, 61)})).encode("utf-8")
            sd.fetch_rich_weather(31.23, 121.47, place="Shanghai", fetch=lambda _u, _t: payload)
            cfg = {"v2": {"weather": {"on": True, "place": "上海", "lat": 31.23, "lon": 121.47}}}
            enriched2 = sd.enrich_studio_context({"now": T_NOW}, cfg=cfg, allow_network_weather=False)
            self.assertFalse(enriched2["weather"]["sample"])
            self.assertEqual(enriched2["weather"]["place"], "上海")
            self.assertEqual(sd.resolve_field(enriched2, "wx.rain_eta").value, "2h 后有雨")
        finally:
            sd.clear_weather_cache()

    def test_quota_lowest_case_insensitive_and_dynamic_subitems(self):
        ctx = self._sample_ctx()

        # C/G 的 9% 比 Antigravity Gem Week 的 12% 更低，应被 quota.lowest 捕获并告警
        low = sd.resolve_field(ctx, "quota.lowest")
        self.assertEqual(low.value, "9%")
        self.assertEqual(low.pct, 9.0)
        self.assertTrue(low.is_alert)
        self.assertIn("Antigravity", low.sub)

        # 大小写与缩写别名查询
        ag_5h = sd.resolve_field(ctx, "quota.Antigrav.5h_left")
        ag_5h_low = sd.resolve_field(ctx, "quota.antigravity.5h_left")
        self.assertEqual(ag_5h.value, "65%")
        self.assertEqual(ag_5h_low.value, "65%")

        cl_used = sd.resolve_field(ctx, "quota.CLAUDE.5h_used")
        self.assertEqual(cl_used.value, "22%")
        self.assertEqual(cl_used.pct, 22.0)

        cx_wk = sd.resolve_field(ctx, "quota.codex.wk_left")
        self.assertEqual(cx_wk.value, "45%")

        ds_bal = sd.resolve_field(ctx, "quota.DeepSeek.balance")
        self.assertEqual(ds_bal.value, "¥38.60")
        self.assertIn("Today", ds_bal.sub)

        # Antigravity 动态子项: sub.0 = 4 Argon, sub.1 = C/G
        sub0 = sd.resolve_field(ctx, "quota.Antigrav.sub.0")
        self.assertIn("4 Argon", sub0.label)
        self.assertEqual(sub0.value, "80%")
        self.assertEqual(sub0.pct, 80.0)
        self.assertFalse(sub0.is_alert)

        sub1 = sd.resolve_field(ctx, "quota.Antigrav.sub.1")
        self.assertIn("C/G", sub1.label)
        self.assertEqual(sub1.value, "72%/9%")
        self.assertEqual(sub1.pct, 9.0)
        self.assertTrue(sub1.is_alert)

        # 动态扩展厂商 OpenCode
        oc_5h = sd.resolve_field(ctx, "quota.opencode.5h_left")
        self.assertEqual(oc_5h.value, "54%")
        oc_mo = sd.resolve_field(ctx, "quota.OpenCode.sub.0")
        self.assertIn("Month", oc_mo.label)
        self.assertEqual(oc_mo.value, "88%")

    def test_token_metrics(self):
        ctx = self._sample_ctx()
        self.assertEqual(sd.resolve_field(ctx, "tm.today_tokens").value, "149M")
        self.assertEqual(sd.resolve_field(ctx, "tm.today_cost").value, "$12.40")
        self.assertEqual(sd.resolve_field(ctx, "tm.total_tokens").value, "7.13B")
        self.assertNotEqual(sd.resolve_field(ctx, "tm.total_cost").value, "--")

        goal = sd.resolve_field(ctx, "tm.today_goal_pct", {"goal_tokens": 200_000_000})
        self.assertEqual(goal.value, "74%")
        self.assertAlmostEqual(goal.pct, 74.3, places=1)
        self.assertFalse(goal.is_alert)

        self.assertEqual(sd.resolve_field(ctx, "tm.peak_day").value, "820M")
        top1 = sd.resolve_field(ctx, "tm.top1_model")
        self.assertEqual(top1.value, "claude-opus-4-6")
        self.assertEqual(top1.pct, 57.0)

        mseries = sd.resolve_field(ctx, "tm.models_series")
        self.assertEqual(len(mseries.series), 4)
        self.assertEqual(len(sd.resolve_field(ctx, "tm.trend_15d").series), 15)
        self.assertGreaterEqual(len(sd.resolve_field(ctx, "tm.trend_all").series), 60)

    def test_dashboard_period_fields_follow_primary(self):
        ctx = self._sample_ctx()
        dash = ctx["dash"]
        dash["today_tokens_raw"] = 148_620_400
        dash["total_tokens_raw"] = 7_130_000_000

        dash["main"] = {"l": "TOTAL", "tok": "7,130,000,000", "cost": "$2,100.00"}
        dash["alt"] = {"l": "TODAY", "tok": "149M"}
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_label").value, "TOTAL")
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_full").value, "7,130,000,000")
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_cost").value, "$2,100.00")
        self.assertEqual(sd.resolve_field(ctx, "tm.alt_label").value, "TODAY")
        self.assertEqual(sd.resolve_field(ctx, "tm.alt_short").value, "149M")
        # 旧字段名同样跟随主/副槽位，保存下来的旧画布不会写死今日
        self.assertEqual(sd.resolve_field(ctx, "tm.today_full").value, "7,130,000,000")
        self.assertEqual(sd.resolve_field(ctx, "tm.total_short").value, "149M")

        dash["main"] = {"l": "TODAY", "tok": "148,620,400", "cost": "$12.40"}
        dash["alt"] = {"l": "TOTAL", "tok": "7.13B"}
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_label").value, "TODAY")
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_full").value, "148,620,400")
        self.assertEqual(sd.resolve_field(ctx, "tm.primary_cost").value, "$12.40")
        self.assertEqual(sd.resolve_field(ctx, "tm.alt_label").value, "TOTAL")
        self.assertEqual(sd.resolve_field(ctx, "tm.alt_short").value, "7.13B")

    def test_todo_hardware_and_time_metrics(self):
        ctx = self._sample_ctx()
        self.assertEqual(sd.resolve_field(ctx, "todo.done_pct").value, "25%")
        self.assertEqual(sd.resolve_field(ctx, "todo.counts").value, "1/4 完成")
        self.assertEqual(sd.resolve_field(ctx, "todo.pending_count").value, "3 项")
        self.assertEqual(sd.resolve_field(ctx, "todo.important_count").value, "1 项")
        top_imp = sd.resolve_field(ctx, "todo.top_important")
        self.assertEqual(top_imp.value, "评审 Studio 画布引擎与三色抖动")
        self.assertTrue(top_imp.is_alert)
        self.assertEqual(sd.resolve_field(ctx, "todo.next_item").value, "评审 Studio 画布引擎与三色抖动")

        # 鼠标低电量告警
        self.assertEqual(sd.resolve_field(ctx, "hw.mouse_pct").value, "76%")
        self.assertFalse(sd.resolve_field(ctx, "hw.mouse_pct").is_alert)
        low_mouse = sd.resolve_field({"mouse": {"st": "ok", "pct": 12, "chg": False}}, "hw.mouse_pct")
        self.assertEqual(low_mouse.value, "12%")
        self.assertTrue(low_mouse.is_alert)

        # 连接状态与时间进度
        self.assertEqual(sd.resolve_field(ctx, "hw.link_status").value, "预览模式")
        self.assertEqual(sd.resolve_field(ctx, "time.clock").value, "14:30")
        self.assertEqual(sd.resolve_field(ctx, "time.date").value, "2026-11-26")
        self.assertEqual(sd.resolve_field(ctx, "time.weekday").value, "周四")
        day_p = sd.resolve_field(ctx, "time.day_pct")
        self.assertAlmostEqual(day_p.pct, 60.4, places=1)
        self.assertGreater(sd.resolve_field(ctx, "time.week_pct").pct, 40.0)
        self.assertGreater(sd.resolve_field(ctx, "time.month_pct").pct, 80.0)
        self.assertGreater(sd.resolve_field(ctx, "time.year_pct").pct, 85.0)

    def test_custom_text_and_countdown(self):
        ctx = {"now": T_NOW}
        memo = sd.resolve_field(ctx, "custom.text", {"custom_title": "座右铭", "custom_text": "Keep Shipping", "custom_sub": "2026"})
        self.assertEqual(memo.label, "座右铭")
        self.assertEqual(memo.value, "Keep Shipping")
        self.assertEqual(memo.sub, "2026")

        # 未来 35 天 (2026-11-26 -> 2026-12-31)
        cd = sd.resolve_field(ctx, "custom.countdown", {"target_date": "2026-12-31", "target_title": "跨年"})
        self.assertEqual(cd.label, "跨年")
        self.assertEqual(cd.value, "还有 35 天")
        self.assertFalse(cd.is_alert)
        self.assertIsNotNone(cd.pct)

        # 7 天内提醒告警 + 自定义 start_date 精确进度
        cd_soon = sd.resolve_field(
            ctx,
            "custom.countdown",
            {"target_date": "2026-12-01", "start_date": "2026-11-21", "target_title": "上线"},
        )
        self.assertEqual(cd_soon.value, "还有 5 天")
        self.assertTrue(cd_soon.is_alert)
        self.assertEqual(cd_soon.pct, 50.0)

        # 当天与已过日期 + 非法日期兜底
        self.assertEqual(sd.resolve_field(ctx, "custom.countdown", {"target_date": "2026-11-26"}).value, "就是今天!")
        self.assertEqual(sd.resolve_field(ctx, "custom.countdown", {"target_date": "2026-11-20"}).value, "已过 6 天")
        self.assertEqual(sd.resolve_field(ctx, "custom.countdown", {"target_date": "not-a-date"}).value, "--")

    def test_catalog_listing_offline_fallback_and_never_raises(self):
        # 1) 无 ctx 时也能列出完整目录并自带离线示例 preview
        fields_empty = sd.list_data_fields(None)
        ids_empty = {f["id"] for f in fields_empty}
        for must_have in (
            "wx.rain_eta", "wx.hourly_rain_12h", "wx.daylight",
            "quota.lowest", "quota.Claude.5h_left", "quota.Antigravity.sub.0",
            "tm.today_tokens", "todo.top_important", "hw.mouse_pct", "time.day_pct", "custom.countdown",
        ):
            self.assertIn(must_have, ids_empty)
        rain_entry = next(f for f in fields_empty if f["id"] == "wx.rain_eta")
        self.assertEqual(rain_entry["preview"], "3h 后有雨")

        # 2) 动态厂商出现在目录中
        ctx = self._sample_ctx()
        fields_ctx = sd.list_data_fields(ctx)
        ids_ctx = {f["id"] for f in fields_ctx}
        self.assertIn("quota.OpenCode.5h_left", ids_ctx)
        self.assertIn("quota.OpenCode.sub.0", ids_ctx)
        self.assertIn("quota.Antigravity.sub.1", ids_ctx)

        # 3) 畸形输入绝不抛异常
        for bad_ctx in (None, {}, {"weather": "broken", "quota": 123, "todos": "bad", "dash": None}):
            for fid in ("", "unknown.metric", "wx.rain_eta", "quota.lowest", "quota.x.sub.99", "tm.today_goal_pct", "todo.counts", "harness.claude.pace", "pace.worst", "tp.out_tok_s", "cache.hit_pct", "roi.multiplier", "pc.uptime"):
                r = sd.resolve_field(bad_ctx, fid)  # type: ignore[arg-type]
                self.assertIsInstance(r, sd.ResolvedField)


def _make_hub_fixture(now: datetime = T_NOW) -> dict:
    """构造贴合真实多设备 hub-devices.json 的完整 V3 测试样本。"""
    today_d = now.date()
    history_daily = [
        {"date": (today_d - timedelta(days=i)).isoformat(), "tokens": 50_000_000 if i != 5 else 0, "cost": 12.0}
        for i in range(10)
    ]
    return {
        "version": 1,
        "devices": {
            "mechrevo": {
                "hostname": "Mechrevo",
                "deviceKind": "laptop",
                "updatedAt": now.isoformat(),
                "trackedClients": ["claude", "codex", "antigravity", "opencode", "workbuddy", "zcode", "gemini"],
                "clientStatus": {
                    "claude": "active",
                    "codex": "active",
                    "antigravity": "active",
                    "opencode": "active",
                    "workbuddy": "active",
                    "zcode": "active",
                    "gemini": "waiting",
                },
                "periodWindows": {"today": {"endsAt": (now + timedelta(hours=8)).isoformat()}},
                "periods": {
                    "today": {
                        "totalTokens": 60_000_000,
                        "costUsd": 25.50,
                        "cacheReadTokens": 55_800_000,
                        "cacheWriteTokens": 900_000,
                        "outputTokens": 450_000,
                        "unclassifiedTokens": 0,
                        "timedTokens": 50_000_000,
                        "timedOutputTokens": 400_000,
                        "timedDurationMs": 4_000_000,  # 4000s -> 100.0 out tok/s, 12500 total tok/s
                        "modelThroughput": {
                            "claude-sonnet-5-5": {"timedTokens": 30_000_000, "timedOutputTokens": 300_000, "timedDurationMs": 2_000_000},
                            "gemini-4-neon": {"timedTokens": 20_000_000, "timedOutputTokens": 100_000, "timedDurationMs": 2_000_000},
                        },
                        "clients": {"claude": 35_000_000, "antigravity": 25_000_000},
                        "clientCosts": {"claude": 12.0, "antigravity": 13.5},
                        "projects": {"p1": {"label": "Plugin", "tokens": 58_000_000, "costUsd": 24.0}},
                        "sessions": {
                            "claude:s1": {
                                "client": "claude", "messageCount": 40, "reasoningTokens": 1200,
                                "projectLabel": "Plugin", "latestModel": "claude-opus-5-5",
                                "lastUsedAt": (now - timedelta(minutes=2)).isoformat(),
                            },
                            "antigravity:s2": {
                                "client": "antigravity", "messageCount": 18, "reasoningTokens": 3400,
                                "parentSessionId": "root-swarm-1",
                                "projectLabel": "Plugin", "latestModel": "gemini-4-neon",
                                "lastUsedAt": (now - timedelta(minutes=1)).isoformat(),
                            },
                            "antigravity:s3": {
                                "client": "antigravity", "messageCount": 12, "reasoningTokens": 800,
                                "parentSessionId": "root-swarm-1",
                                "projectLabel": "Plugin", "latestModel": "gemini-4-neon",
                                "lastUsedAt": (now - timedelta(minutes=5)).isoformat(),
                            },
                        },
                    },
                    "month": {
                        "totalTokens": 1_000_000_000,
                        "costUsd": 340.0,
                        "cacheReadTokens": 930_000_000,
                        "cacheWriteTokens": 20_000_000,
                        "outputTokens": 10_000_000,
                        "clients": {"claude": 700_000_000, "zcode": 300_000_000},
                        "clientCosts": {"claude": 260.0, "zcode": 80.0},
                    },
                    "allTime": {
                        "totalTokens": 5_000_000_000,
                        "costUsd": 1800.0,
                        "cacheReadTokens": 4_500_000_000,
                        "cacheWriteTokens": 100_000_000,
                        "outputTokens": 50_000_000,
                        "timedTokens": 4_000_000_000,
                        "timedOutputTokens": 30_000_000,
                        "timedDurationMs": 600_000_000,  # 600000s -> 50.0 out tok/s, 6666.7 total tok/s
                    },
                },
                "limits": {
                    "providers": [
                        {
                            "provider": "claude", "status": "ok", "accountLabel": "Pro",
                            "updatedAt": now.isoformat(),
                            "windows": [
                                {"kind": "session", "label": "", "usedPercent": 20, "remainingPercent": 80, "resetsAt": (now + timedelta(hours=2, minutes=30)).isoformat(), "windowMinutes": 300},
                                {"kind": "weekly", "label": "", "usedPercent": 70, "remainingPercent": 30, "resetsAt": (now + timedelta(days=4)).isoformat(), "windowMinutes": 10080},
                            ],
                        },
                        {
                            "provider": "opencode", "status": "ok", "accountLabel": "Go",
                            "updatedAt": now.isoformat(),
                            "windows": [
                                {"kind": "session", "label": "", "usedPercent": 0, "remainingPercent": 100, "resetsAt": (now + timedelta(hours=4)).isoformat(), "windowMinutes": 300},
                                {"kind": "weekly", "label": "", "usedPercent": 10, "remainingPercent": 90, "resetsAt": (now + timedelta(days=2)).isoformat(), "windowMinutes": 10080},
                                {"kind": "billing", "label": "", "usedPercent": 25, "remainingPercent": 75, "resetsAt": (now + timedelta(days=20)).isoformat(), "windowMinutes": 43200},
                            ],
                        },
                        {
                            "provider": "antigravity", "status": "ok", "accountLabel": "Pro",
                            "updatedAt": now.isoformat(),
                            "windows": [
                                {"kind": "session", "label": "Gemini 5-hour", "usedPercent": 10, "remainingPercent": 90, "resetsAt": (now + timedelta(hours=4)).isoformat(), "windowMinutes": 300},
                                {"kind": "weekly", "label": "Gemini weekly", "usedPercent": 40, "remainingPercent": 60, "resetsAt": (now + timedelta(days=5)).isoformat(), "windowMinutes": 10080},
                                {"kind": "session", "label": "Claude/GPT 5-hour", "usedPercent": 0, "remainingPercent": 100, "resetsAt": None, "windowMinutes": 300},
                                {"kind": "weekly", "label": "Claude/GPT weekly", "usedPercent": 50, "remainingPercent": 50, "resetsAt": (now + timedelta(days=5)).isoformat(), "windowMinutes": 10080},
                            ],
                        },
                        {
                            "provider": "deepseek", "status": "ok", "accountLabel": "Pay-as-you-go",
                            "updatedAt": now.isoformat(),
                            "balance": {"amount": 58.68, "currency": "CNY", "todaySpend": 1.25, "monthSpend": 29.03, "allTimeSpend": 37.22},
                            "windows": [{"kind": "billing", "label": "Balance", "remaining": 58.68, "currency": "CNY"}],
                        },
                        {
                            "provider": "zai", "status": "ok", "accountLabel": "",
                            "updatedAt": now.isoformat(),
                            "balance": {"amount": 12.0, "currency": "CNY", "todaySpend": 0, "monthSpend": 4.5, "allTimeSpend": 8.0},
                            "windows": [],
                        },
                    ]
                },
                "history": {"daily": history_daily},
            },
            "y9000x-2022": {
                "hostname": "Y9000X-2022",
                "deviceKind": "laptop",
                "updatedAt": now.isoformat(),
                "clientStatus": {"claude": "active", "codex": "active", "opencode": "missing"},
                "periodWindows": {"today": {"endsAt": (now + timedelta(hours=8)).isoformat()}},
                "periods": {
                    "today": {"totalTokens": 1_000_000, "costUsd": 1.50, "cacheReadTokens": 900_000, "outputTokens": 5_000, "clients": {"claude": 1_000_000}, "clientCosts": {"claude": 1.50}},
                    "month": {"totalTokens": 200_000_000, "costUsd": 46.0},
                    "allTime": {"totalTokens": 800_000_000, "costUsd": 220.0},
                },
                "limits": {"providers": []},
                "history": {"daily": []},
            },
        },
    }


class HubAnalyticsAndCalmEinkTests(unittest.TestCase):
    def setUp(self) -> None:
        sd.clear_hub_cache()
        sd.clear_pc_stats_cache()

    def tearDown(self) -> None:
        sd.clear_hub_cache()
        sd.clear_pc_stats_cache()

    def test_mtime_hub_cache_speed_and_generation_bump(self):
        fixture = _make_hub_fixture(T_NOW)
        with tempfile.TemporaryDirectory() as td:
            hub_path = Path(td) / "hub-devices.json"
            hub_path.write_text(json.dumps(fixture), encoding="utf-8")

            # 冷启动读盘一次
            raw1, snap1, ana1, gen1 = sd.get_cached_hub_data(hub_path, T_NOW)
            self.assertIsNotNone(raw1)
            self.assertIsNotNone(snap1)
            self.assertIsNotNone(ana1)
            self.assertGreater(gen1, 0)

            # 连续 200 次缓存命中：0 次读盘/解析，平均 < 0.1ms，gen 严格不变
            t0 = time.perf_counter()
            for _ in range(200):
                raw2, snap2, ana2, gen2 = sd.get_cached_hub_data(hub_path, T_NOW)
                self.assertIs(raw2, raw1)
                self.assertIs(ana2, ana1)
                self.assertEqual(gen2, gen1)
            avg_ms = (time.perf_counter() - t0) * 1000.0 / 200.0
            self.assertLess(avg_ms, 0.25, f"hub cache hit too slow: {avg_ms:.4f}ms")

            # 修改文件内容（size + mtime 变化）-> 自动失效并递增 gen
            fixture["devices"]["mechrevo"]["periods"]["today"]["totalTokens"] = 65_000_000
            hub_path.write_text(json.dumps(fixture), encoding="utf-8")
            st = hub_path.stat()
            os.utime(hub_path, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))
            _, _, _, gen3 = sd.get_cached_hub_data(hub_path, T_NOW)
            self.assertGreater(gen3, gen1)

    def test_deep_hub_extraction_and_v3_fields(self):
        fixture = _make_hub_fixture(T_NOW)
        speed = {"today": [{"model": "claude-sonnet-5-5", "tps": 150.0, "out": 150.0, "ms": 1000.0},
                           {"model": "claude-opus-5-5", "tps": 50.0, "out": 50.0, "ms": 1000.0}],
                 "week": [], "month": [], "all": []}
        ctx = sd.enrich_studio_context({"now": T_NOW, "_raw_hub": fixture, "model_speed": speed,
                                        "dash_opts": {"models_view": "speed", "speed_window": "today"}})

        # 1) Harnesses + multi-window + pace + static wall-clock reset_at_str
        harnesses = ctx["harnesses"]
        self.assertIn("claude", harnesses)
        self.assertIn("antigravity", harnesses)
        self.assertIn("opencode", harnesses)
        self.assertIn("deepseek", harnesses)
        self.assertEqual(len(harnesses["antigravity"]["windows"]), 4)
        self.assertEqual([w["label"] for w in harnesses["antigravity"]["windows"]], ["Gem 5h", "Gem Wk", "C/G 5h", "C/G Wk"])
        self.assertEqual([w["label"] for w in harnesses["opencode"]["windows"]], ["5h", "Week", "Month"])
        self.assertEqual(harnesses["deepseek"]["balance"], "¥58.68")
        self.assertEqual(harnesses["deepseek"]["month_spend"], "¥29.03")

        # Claude 5h: left=80%, elapsed=50% -> pace_delta = 80 - (100 - 50) = +30.0%
        cl_5h = harnesses["claude"]["windows"][0]
        self.assertAlmostEqual(cl_5h["window_elapsed_pct"], 50.0, places=1)
        self.assertAlmostEqual(cl_5h["pace_delta_pct"], 30.0, places=1)
        self.assertEqual(cl_5h["reset_at_hm"], "17:00")
        self.assertEqual(cl_5h["reset_at_str"], "17:00 重置")
        self.assertIn("充裕", cl_5h["runway_str"])

        # Claude Week: left=30%, rem=4d of 7d -> elapsed=42.9%, pace_delta = 30 - 57.1 = -27.1% (超速预警)
        cl_wk = harnesses["claude"]["windows"][1]
        self.assertLess(cl_wk["pace_delta_pct"], -20.0)
        self.assertIn("超速", cl_wk["runway_str"])
        self.assertIn("14:30", cl_wk["reset_at_str"])

        # 2) Throughput (tokscale 口径：tp.* 字段), Cache, ROI, Multi-Device, Sessions, Streak
        #    tp.* 不再有 throughput 字典 / total_tok_s：速率统一来自 model_speed
        self.assertNotIn("throughput", ctx)
        tot = sd.resolve_field(ctx, "tp.out_tok_s")
        self.assertEqual(tot.value, "100.0 tok/s")          # (150+50) tok / 2 s，加权不是平均 100
        self.assertIn("今日均速", tot.sub)
        top = sd.resolve_field(ctx, "tp.top_model")
        self.assertEqual(top.value, "150.0 tok/s")
        self.assertIn("claude-sonnet-5-5", top.sub)
        series = sd.resolve_field(ctx, "tp.models_series").series
        self.assertEqual([p["label"] for p in series], ["claude-sonnet-5-5", "claude-opus-5-5"])
        self.assertEqual([p["value"] for p in series], [150.0, 50.0])
        self.assertNotIn("tp.total_tok_s", [f["id"] for f in sd.list_data_fields()])
        self.assertEqual(sd.resolve_field(ctx, "tp.total_tok_s").value, "--")   # 已删除的字段没有值
        self.assertGreater(ctx["cache_stats"]["hit_pct"], 92.0)
        self.assertEqual(ctx["cache_stats"]["reasoning_tokens"], 5400)
        self.assertAlmostEqual(ctx["roi"]["month_cost_usd"], 386.0, places=1)
        self.assertAlmostEqual(sd.calc_roi(386.0, 20.0), 19.3, places=1)
        self.assertEqual(len(ctx["devices_split"]), 2)
        self.assertEqual(ctx["devices_split"][0]["hostname"], "Mechrevo")
        self.assertEqual(ctx["sessions_summary"]["session_count"], 3)
        self.assertEqual(ctx["sessions_summary"]["subagent_count"], 2)
        self.assertEqual(ctx["sessions_summary"]["message_count"], 70)
        self.assertEqual(ctx["sessions_summary"]["top_project"], "Plugin")
        self.assertEqual(ctx["streak"]["current_streak_days"], 5)
        self.assertEqual(ctx["streak"]["best_streak_days"], 5)
        self.assertEqual(len(ctx["streak"]["last_14d_flags"]), 14)

        # 3) Atomic V3 field resolvers
        self.assertTrue(sd.resolve_field(ctx, "pace.worst").is_alert)
        self.assertEqual(sd.resolve_field(ctx, "harness.claude.5h_left").value, "80%")
        self.assertIn("17:00 重置", sd.resolve_field(ctx, "harness.claude.5h_left").sub)
        self.assertEqual(sd.resolve_field(ctx, "harness.antigravity.win.3").value, "50%")
        self.assertEqual(sd.resolve_field(ctx, "harness.deepseek.balance").value, "¥58.68")
        self.assertEqual(sd.resolve_field(ctx, "tp.out_tok_s").value, "100.0 tok/s")
        self.assertIn("均速", sd.resolve_field(ctx, "tp.out_tok_s").sub)
        self.assertEqual(sd.resolve_field(ctx, "roi.multiplier", {"sub_fee_usd": 20.0}).value, "19.3×")
        # allTime 周期仍带缓存；tp.* 只跟「速率统计」窗口，不跟主显示口径
        self.assertAlmostEqual(ctx["cache_stats"]["alltime"]["hit_pct"], 77.6, places=1)
        self.assertEqual(sd.resolve_field(ctx, "tp.out_tok_s").value, "100.0 tok/s")
        total_ctx = dict(ctx)
        total_ctx["dash"] = {"main": {"l": "TOTAL"}}
        total_ctx["dash_opts"] = {"models_view": "speed", "speed_window": "month"}
        self.assertEqual(sd.resolve_field(total_ctx, "tp.out_tok_s").value, "--")
        self.assertIn("本月均速", sd.resolve_field(total_ctx, "tp.out_tok_s").sub)
        self.assertEqual(sd.resolve_field(total_ctx, "cache.hit_pct").value, "77.6%")
        self.assertIn("累计命中", sd.resolve_field(total_ctx, "cache.hit_pct").sub)
        self.assertEqual(sd.resolve_field(total_ctx, "roi.multiplier", {"sub_fee_usd": 20.0}).value, "101.0×")
        self.assertEqual(sd.resolve_field(ctx, "dev.count").value, "2 台")
        self.assertEqual(sd.resolve_field(ctx, "sess.subagents").value, "2 子代理")
        self.assertEqual(sd.resolve_field(ctx, "streak.current").value, "5 天")

    def test_calm_eink_time_and_pc_stats_fields(self):
        # 14:30 -> quarter_slot = 14*4 + 2 = 58
        ctx = sd.enrich_studio_context({"now": T_NOW, "dash": {"sample": True}})
        q = sd.resolve_field(ctx, "time.quarter_slot")
        self.assertEqual(q.value, "58/96")
        self.assertIn("14:30", q.sub)
        self.assertAlmostEqual(q.pct, 60.4, places=1)

        dw = sd.resolve_field(ctx, "time.date_week")
        self.assertEqual(dw.value, "11-26 周四")

        # pc_stats 5% step mem_pct + uptime + 5s cache hit speed
        pc = sd.get_pc_stats(force=True)
        self.assertEqual(int(pc["mem_pct"]) % 5, 0)
        self.assertIn("开机", pc["uptime_str"])
        self.assertGreaterEqual(pc["disk_free_gb"], 0.0)
        self.assertEqual(sd.resolve_field(ctx, "pc.uptime").value, pc["uptime_str"])

        # Catalog lists V3 + calm fields & flags time.clock clearly
        cat = sd.list_data_fields(ctx)
        by_id = {f["id"]: f for f in cat}
        for fid in (
            "pace.worst", "tp.out_tok_s", "cache.hit_pct", "roi.multiplier",
            "dev.split_series", "sess.subagents", "streak.current",
            "pc.uptime", "pc.disk_free", "pc.mem_pct",
            "time.date_week", "time.quarter_slot", "time.clock",
            "harness.claude.pace", "harness.antigravity.win.0",
        ):
            self.assertIn(fid, by_id)
        self.assertIn("3分钟", by_id["time.clock"]["label"])

        # data_generation 稳定性：同数据连续 enrich 不变
        g1 = sd.data_generation(ctx)
        ctx2 = sd.enrich_studio_context({"now": T_NOW, "dash": {"sample": True}})
        self.assertEqual(sd.data_generation(ctx2), g1)

    def test_zcode_decode_field(self):
        got = sd.resolve_field(
            {"zcode": {"decode_tok_s": 111.6, "title": "测试会话", "model": "glm-5.3"}},
            "zc.decode_tok_s",
        )
        self.assertEqual(got.value, "111.6")
        self.assertEqual(got.unit, "tok/s")
        self.assertIn("测试会话", got.sub)
        self.assertIn("扣 TTFT", got.sub)

        missing = sd.resolve_field({"zcode": None}, "zc.decode_tok_s")
        self.assertEqual(missing.value, "--")
        self.assertIn("不可用", missing.sub)


if __name__ == "__main__":
    unittest.main()
