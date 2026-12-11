"""离线天气：设置规整、城市搜索（假 HTTP）、wx_cfg 同步（假 link / 假串口）、GUI 工作线程。
不联网、不开串口。"""
import json
import logging
import queue
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))   # 同目录的 test_dashboard_v2 / test_gui
import epaper_host as host
from worker import HostWorker
import weather
from test_dashboard_v2 import NOW, FakeMouse, FakeTm, V2Serial, reading, snapshot
from test_gui import READY_V2, drain_until

GEO_BODY = {"results": [
    {"id": 1796236, "name": "上海", "latitude": 31.22222, "longitude": 121.45806, "country": "中国", "admin1": "上海市"},
    {"name": "Shanghai", "latitude": 31.2, "longitude": 121.5, "country": "China", "admin1": "Shanghai"},
    {"name": "bad", "latitude": 99, "longitude": 0},
    {"name": "bad2", "latitude": "x", "longitude": 0},
]}
SH = {"on": True, "place": "上海", "lat": 31.2222, "lon": 121.4581, "after_min": 10}


class OptionsTests(unittest.TestCase):
    def test_missing_section_is_none(self):
        self.assertIsNone(weather.weather_options({}))
        self.assertIsNone(weather.weather_options({"v2": None}))
        self.assertIsNone(weather.weather_options({"v2": {"weather": "x"}}))
        self.assertIsNone(weather.wx_cfg_msg(None))

    def test_full_config_message(self):
        o = weather.weather_options({"v2": {"weather": {"on": True, "place": "上海", "lat": 31.23, "lon": 121.47,
                                                        "after_min": 10}}})
        self.assertEqual(weather.wx_cfg_msg(o), {"v": 2, "type": "wx_cfg", "on": True, "place": "上海",
                                                 "lat": 31.23, "lon": 121.47, "after_min": 10})

    def test_off_or_no_location_sends_only_off(self):
        off = {"v": 2, "type": "wx_cfg", "on": False}
        self.assertEqual(weather.wx_cfg_msg(weather.weather_options(
            {"v2": {"weather": {"on": False, "place": "x", "lat": 1, "lon": 2}}})), off)
        self.assertEqual(weather.wx_cfg_msg(weather.weather_options({"v2": {"weather": {"on": True}}})), off)
        self.assertEqual(weather.wx_cfg_msg(weather.weather_options(
            {"v2": {"weather": {"on": True, "lat": 95, "lon": 0}}})), off)

    def test_host_source_tells_board_not_to_fetch(self):
        o = weather.weather_options({"v2": {"weather": {"on": True, "source": "host", "after_min": 10,
                                                        "cities": [{"name": "Shanghai", "lat": 31.2, "lon": 121.5}]}}})
        self.assertEqual(o["place"], "Shanghai")
        self.assertEqual(weather.wx_cfg_msg(o), {"v": 2, "type": "wx_cfg", "on": False})
        self.assertTrue(weather.wx_cfg_msg({**o, "source": "board"})["on"])

    def test_after_min_clamped_and_place_truncated(self):
        self.assertEqual(weather.clamp_after(0), 1)
        self.assertEqual(weather.clamp_after(999), 240)
        self.assertEqual(weather.clamp_after("abc"), 10)
        place = weather.truncate_place("乌鲁木齐乌鲁木齐乌鲁木齐")
        self.assertLessEqual(len(place.encode("utf-8")), 23)
        self.assertEqual(place, "乌鲁木齐乌鲁木")        # 7 个字 = 21 字节（第 8 个字会到 24）


class GeocodeTests(unittest.TestCase):
    def test_url_has_expected_query(self):
        url = weather.geocode_url("上海")
        self.assertTrue(url.startswith("https://geocoding-api.open-meteo.com/v1/search?"))
        for part in ("count=5", "language=zh", "format=json", "name=%E4%B8%8A%E6%B5%B7"):
            self.assertIn(part, url)

    def test_search_parses_and_filters(self):
        seen = []

        def fetch(url, timeout):
            seen.append((url, timeout))
            if "/v1/get?" in url:
                return json.dumps({"id": 1796236, "name": "Shanghai"}).encode()
            return json.dumps(GEO_BODY).encode()
        res = weather.search_city(" 上海 ", fetch=fetch)
        # 中文名换成英文名给板子（板子字库缺字），标签仍是中文
        self.assertEqual([r["place"] for r in res], ["Shanghai", "Shanghai"])
        self.assertEqual((res[0]["lat"], res[0]["lon"]), (31.2222, 121.4581))
        self.assertIn("上海 · 上海市 · 中国", res[0]["label"])
        self.assertEqual(len(seen), 2)

    def test_search_keeps_chinese_name_when_lookup_fails(self):
        def fetch(url, timeout):
            if "/v1/get?" in url:
                raise OSError("offline")
            return json.dumps(GEO_BODY).encode()
        self.assertEqual(weather.search_city("上海", fetch=fetch)[0]["place"], "上海")

    def test_no_results_key_and_blank_name(self):
        self.assertEqual(weather.search_city("zzzz", fetch=lambda u, t: b'{"generationtime_ms":0.3}'), [])
        self.assertEqual(weather.search_city("  ", fetch=lambda u, t: self.fail("no request")), [])

    def test_failures_raise(self):
        with self.assertRaises(ValueError):
            weather.search_city("x", fetch=lambda u, t: b"<html>")
        with self.assertRaises(OSError):
            weather.search_city("x", fetch=lambda u, t: (_ for _ in ()).throw(OSError("offline")))

    def test_default_fetch_is_mockable(self):
        class Resp:
            def __enter__(self): return self
            def __exit__(self, *a): return False
            def read(self): return json.dumps(GEO_BODY).encode()
        with patch("urllib.request.urlopen", return_value=Resp()) as m:
            self.assertEqual(len(weather.search_city("上海")), 2)
        self.assertIn("geocoding-api.open-meteo.com", m.call_args[0][0].full_url)

    def test_results_have_candidate_fields_and_line(self):
        def fetch(url, timeout):
            if "/v1/get?" in url:
                return json.dumps({"id": 1796236, "name": "Shanghai"}).encode()
            return json.dumps(GEO_BODY).encode()
        res = weather.search_city("上海", fetch=fetch)
        self.assertEqual(res[0]["name"], "上海")                    # 搜索语言下的显示名
        self.assertEqual(res[0]["place"], "Shanghai")              # 给板子的英文名
        self.assertEqual(res[0]["admin"], "上海市")
        self.assertEqual(res[0]["country"], "中国")
        self.assertEqual(res[0]["line"], "上海 · 上海市 · 中国")     # 不带坐标的一行
        self.assertIn("上海 · 上海市 · 中国  (31.22, 121.46)", res[0]["label"])
        # name == admin1 时不重复
        self.assertEqual(res[1]["line"], "Shanghai · China")


def city(name, lat=1.0, lon=2.0, **extra):
    return {"name": name, "lat": lat, "lon": lon, **extra}


def city_state(*items, current=0, **extra):
    return weather.normalize_weather({"cities": list(items), "current": current, **extra})


class CityConfigTests(unittest.TestCase):
    """config.v2.weather 的城市列表：迁移、增删切换、去重、容错。"""

    LEGACY = {"on": True, "place": "Adelaide", "lat": -34.92866, "lon": 138.59863, "after_min": 4}

    def test_legacy_single_city_migrates(self):
        state = weather.normalize_weather(self.LEGACY)
        self.assertEqual(state["cities"], [{"name": "Adelaide", "lat": -34.9287, "lon": 138.5986}])
        self.assertEqual(state["current"], 0)
        self.assertEqual(state["source"], "board")
        self.assertEqual(state["after_min"], 4)
        self.assertTrue(state["on"])

    def test_migration_keeps_board_message_identical(self):
        cfg = {"v2": {"weather": dict(self.LEGACY)}}
        opts = weather.weather_options(cfg)                       # 下游不用改：还是当前城市的 place/lat/lon
        self.assertEqual(opts["place"], "Adelaide")
        self.assertEqual((opts["lat"], opts["lon"]), (-34.9287, 138.5986))
        self.assertEqual(weather.wx_cfg_msg(opts),
                         {"v": 2, "type": "wx_cfg", "on": True, "place": "Adelaide",
                          "lat": -34.9287, "lon": 138.5986, "after_min": 4})

    def test_migration_is_idempotent(self):
        once = weather.normalize_weather(self.LEGACY)
        self.assertEqual(weather.normalize_weather(once), once)
        exported = weather.export_weather(once)
        self.assertNotIn("place", exported)
        self.assertEqual(weather.normalize_weather(exported), once)

    def test_legacy_city_without_name_keeps_coordinates(self):
        """旧配置 place 为空但坐标有效：迁移成坐标名城市，板子仍继续联网取天气。"""
        raw = {"on": True, "place": "", "lat": -34.9, "lon": 138.6, "after_min": 5}
        state = weather.normalize_weather(raw)
        self.assertEqual(state["cities"], [{"name": "-34.9000, 138.6000", "lat": -34.9, "lon": 138.6}])
        self.assertEqual(state["current"], 0)
        opts = weather.weather_options({"v2": {"weather": raw}})
        self.assertTrue(opts["on"])
        self.assertEqual((opts["place"], opts["lat"], opts["lon"]), ("-34.9000, 138.6000", -34.9, 138.6))
        self.assertEqual(weather.wx_cfg_msg(opts),
                         {"v": 2, "type": "wx_cfg", "on": True, "place": "-34.9000, 138.6000",
                          "lat": -34.9, "lon": 138.6, "after_min": 5})

    def test_empty_and_broken_config(self):
        for raw in (None, {}, "x", 1, {"place": "X", "lat": 95, "lon": 0}, {"cities": "nope"}):
            state = weather.normalize_weather(raw)
            self.assertEqual(state["cities"], [], raw)
            self.assertEqual(state["current"], -1, raw)
            self.assertFalse(state["on"], raw)
            self.assertEqual(state["after_min"], weather.AFTER_MIN_DEFAULT, raw)
            self.assertEqual(state["source"], "board", raw)
        self.assertEqual(weather.load_weather({}), weather.normalize_weather({}))
        self.assertIsNone(weather.weather_options({}))
        self.assertIsNone(weather.weather_options({"v2": None}))
        self.assertIsNone(weather.weather_options({"v2": {"weather": "x"}}))

    def test_empty_city_list_is_authoritative(self):
        # 删掉最后一个城市以后，旧字段不能把它复活
        state = weather.normalize_weather({"on": True, "place": "Adelaide", "lat": -34.9, "lon": 138.6,
                                           "cities": []})
        self.assertEqual(state["cities"], [])
        self.assertEqual(state["current"], -1)
        opts = weather.weather_options({"v2": {"weather": {"place": "Adelaide", "lat": -34.9, "lon": 138.6,
                                                          "cities": []}}})
        self.assertEqual(opts["place"], "")                      # 旧 place 不复活
        self.assertIsNone(opts["lat"])

    def test_corrupt_city_list_falls_back_to_legacy(self):
        state = weather.normalize_weather({"place": "Adelaide", "lat": -34.9, "lon": 138.6,
                                           "cities": [{"name": "bad"}]})
        self.assertEqual([c["name"] for c in state["cities"]], ["Adelaide"])

    def test_new_shape_and_strings_tolerated(self):
        state = weather.normalize_weather({
            "on": True, "after_min": 99, "source": "host",
            "cities": [city("A", 1, 2), city("B", 3, 4, admin=" P ", country="C")],
            "current": "1",
        })
        self.assertEqual(state["current"], 1)
        self.assertEqual(state["after_min"], 99)
        self.assertEqual(state["source"], "host")
        self.assertEqual(state["cities"][1]["admin"], "P")
        self.assertEqual(state["cities"][1]["country"], "C")

    def test_current_by_name_and_invalid(self):
        raw = {"cities": [city("A"), city("B", 3, 4), city("C", 5, 6)]}
        self.assertEqual(weather.normalize_weather({**raw, "current": 2})["current"], 2)
        self.assertEqual(weather.normalize_weather({**raw, "current": "B"})["current"], 1)
        self.assertEqual(weather.normalize_weather({**raw, "current": " b "})["current"], 1)
        self.assertEqual(weather.normalize_weather({**raw, "current": "99"})["current"], 0)
        self.assertEqual(weather.normalize_weather({**raw, "current": -1})["current"], 0)
        self.assertEqual(weather.normalize_weather({**raw, "current": True})["current"], 0)
        self.assertEqual(weather.normalize_weather({**raw, "current": None})["current"], 0)

    def test_dedupe_remaps_current(self):
        state = weather.normalize_weather({
            "cities": [city("A"), city("a"), city("B", 3, 4), city("B", 30, 40)],
            "current": 2,
        })
        self.assertEqual([(c["name"], c["lat"]) for c in state["cities"]], [("A", 1.0), ("B", 3.0), ("B", 30.0)])
        self.assertEqual(state["current"], 1)                    # 还是原来的 B

    def test_add_dedupes_name_and_coords(self):
        state = city_state(city("A"))
        state = weather.add_city(state, city("B", 3, 4))
        self.assertEqual([c["name"] for c in state["cities"]], ["A", "B"])
        self.assertEqual(state["current"], 1)                    # 默认切到新城市
        state = weather.add_city(state, city("b", 3, 4), select=False)
        self.assertEqual(len(state["cities"]), 2)
        self.assertEqual(state["current"], 1)
        state = weather.add_city(state, city("B", 3.00004, 4), select=False)   # 四舍五入到同坐标
        self.assertEqual(len(state["cities"]), 2)
        state = weather.add_city(state, city("B", 30, 40))       # 同名不同坐标：保留
        self.assertEqual([(c["name"], c["lat"]) for c in state["cities"]], [("A", 1.0), ("B", 3.0), ("B", 30.0)])
        self.assertEqual(state["current"], 2)
        state = weather.add_city(state, city("A"), select=False)  # 已存在：只切（select=False 不切）
        self.assertEqual(len(state["cities"]), 3)
        self.assertEqual(state["current"], 2)

    def test_add_accepts_search_result_and_fills_admin(self):
        result = {**city("上海", 31.2222, 121.4581, admin="上海市", country="中国"),
                  "place": "Shanghai", "line": "上海 · 上海市 · 中国"}
        state = weather.add_city(weather.normalize_weather({}), result)
        self.assertEqual(state["cities"], [{"name": "Shanghai", "lat": 31.2222, "lon": 121.4581,
                                            "admin": "上海市", "country": "中国"}])
        state = weather.add_city(state, city("Shanghai", 31.2222, 121.4581, admin="上海", country="中国"),
                                 select=False)
        self.assertEqual(len(state["cities"]), 1)                # 已存在：不重复，admin 不覆盖

    def test_add_invalid_is_noop(self):
        base = city_state(city("A"))
        for bad in (None, {}, {"name": ""}, {"name": "X", "lat": 91, "lon": 0}, {"name": "X", "lat": "1", "lon": 2}):
            self.assertEqual(weather.add_city(base, bad), base)

    def test_remove_current_selects_neighbor(self):
        state = city_state(city("A"), city("B", 3, 4), city("C", 5, 6), current=1)
        state = weather.remove_city(state, 1)                    # 删中间的当前城市 -> 后一个
        self.assertEqual([c["name"] for c in state["cities"]], ["A", "C"])
        self.assertEqual(weather.current_city(state)["name"], "C")
        state = weather.remove_city(state, 1)                    # 删最后一个 -> 前一个
        self.assertEqual(weather.current_city(state)["name"], "A")
        state = weather.remove_city(state, 0)                    # 删光
        self.assertEqual(state["cities"], [])
        self.assertEqual(state["current"], -1)
        self.assertIsNone(weather.current_city(state))

    def test_remove_before_after_and_by_name(self):
        state = city_state(city("A"), city("B", 3, 4), city("C", 5, 6), current=2)
        state = weather.remove_city(state, 0)                    # 删当前城市前面的：当前还是 C
        self.assertEqual([c["name"] for c in state["cities"]], ["B", "C"])
        self.assertEqual(weather.current_city(state)["name"], "C")
        state = city_state(city("A"), city("B", 3, 4), city("C", 5, 6), current=0)
        state = weather.remove_city(state, 2)                    # 删当前城市后面的：当前不变
        self.assertEqual(weather.current_city(state)["name"], "A")
        state = city_state(city("A"), city("B", 3, 4), current=0)
        state = weather.remove_city(state, "B")                  # 按名字
        self.assertEqual([c["name"] for c in state["cities"]], ["A"])
        state = city_state(city("A"), city("B", 3, 4), current=1)
        state = weather.remove_city(state, city("A"))            # 按城市对象
        self.assertEqual([c["name"] for c in state["cities"]], ["B"])
        before = dict(state)
        self.assertEqual(weather.remove_city(state, 9), before)  # 找不到：不变
        self.assertEqual(weather.remove_city(state, "nope"), before)

    def test_select_city(self):
        state = city_state(city("A"), city("B", 3, 4), city("C", 5, 6), current=0)
        self.assertEqual(weather.current_city(weather.select_city(state, 2))["name"], "C")
        self.assertEqual(weather.current_city(weather.select_city(state, "B"))["name"], "B")
        self.assertEqual(weather.current_city(weather.select_city(state, city("C", 5, 6)))["name"], "C")
        self.assertEqual(weather.select_city(state, 9)["current"], 0)       # 无效：不变
        self.assertEqual(weather.select_city(state, "nope")["current"], 0)

    def test_current_city_is_a_copy(self):
        state = city_state(city("A"))
        found = weather.current_city(state)
        found["name"] = "changed"
        self.assertEqual(state["cities"][0]["name"], "A")

    def test_update_settings_keeps_cities(self):
        state = city_state(city("A"), city("B", 3, 4), current=1)
        state = weather.update_settings(state, on=True, after_min=0, source="host")
        self.assertTrue(state["on"])
        self.assertEqual(state["after_min"], 1)
        self.assertEqual(state["source"], "host")
        self.assertEqual(len(state["cities"]), 2)
        self.assertEqual(weather.current_city(state)["name"], "B")
        state = weather.update_settings(state, source="nope")
        self.assertEqual(state["source"], "board")
        state = weather.update_settings(state, on=False)
        self.assertFalse(state["on"])

    def test_sources_and_normalize_source(self):
        self.assertEqual([s["id"] for s in weather.WEATHER_SOURCES], ["board", "host"])
        self.assertEqual(weather.normalize_source("host"), "host")
        self.assertEqual(weather.normalize_source(" HOST "), "host")
        self.assertEqual(weather.normalize_source("nope"), "board")
        self.assertEqual(weather.normalize_source(None), "board")

    def test_export_shape(self):
        state = city_state(city("A"), current=0, on=True, after_min=30, source="host")
        exported = weather.export_weather(state)
        self.assertEqual(set(exported), {"on", "after_min", "source", "cities", "current"})
        self.assertNotIn("place", exported)
        self.assertEqual(json.loads(json.dumps(exported, ensure_ascii=False)), exported)

    def test_city_line(self):
        self.assertEqual(weather.format_city_line({"name": "上海", "admin": "上海市", "country": "中国"}),
                         "上海 · 上海市 · 中国")
        self.assertEqual(weather.format_city_line({"name": "Shanghai", "admin": "Shanghai", "country": "China"}),
                         "Shanghai · China")
        self.assertEqual(weather.format_city_line({"line": "上海 · 上海市 · 中国"}), "上海 · 上海市 · 中国")
        self.assertEqual(weather.format_city_line(None), "")
        self.assertEqual(weather.format_city_line({}), "")


def wait_for(predicate, timeout=2.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return False


class AsyncCitySearchTests(unittest.TestCase):
    """后台城市搜索：防抖、只回调最新、取消、关闭、LRU 缓存。"""

    @staticmethod
    def payload(name="X", lat=1.0, lon=2.0, admin="", country=""):
        return json.dumps({"results": [{"name": name, "latitude": lat, "longitude": lon,
                                        "admin1": admin, "country": country}]}).encode()

    def search(self, fetch, **kw):
        searcher = weather.CitySearch(fetch=fetch, debounce=kw.pop("debounce", 0), **kw)
        self.addCleanup(searcher.close)
        return searcher

    def test_only_latest_callback(self):
        started, release = threading.Event(), threading.Event()

        def fetch(url, timeout):
            if "name=slow" in url:
                started.set()
                release.wait(2)
            return self.payload("City")

        searcher = self.search(fetch)
        got = []
        searcher.request("slow", lambda q, r, e: got.append(q))
        self.assertTrue(started.wait(2))
        searcher.request("fast", lambda q, r, e: got.append(q))
        release.set()
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got, ["fast"])
        time.sleep(0.1)
        self.assertEqual(got, ["fast"])

    def test_cache_hit_and_copies(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            return self.payload("X", admin="P", country="C")

        searcher = self.search(fetch)
        got = []
        searcher.request("X", lambda q, r, e: got.append((q, r)))
        self.assertTrue(wait_for(lambda: len(got) == 1))
        got[0][1][0]["line"] = "mutated"                          # 缓存不能被调用方改坏
        searcher.request("  x  ", lambda q, r, e: got.append((q, r)))
        self.assertTrue(wait_for(lambda: len(got) == 2))
        self.assertEqual(len(calls), 1)
        self.assertEqual(got[0][0], "X")
        self.assertEqual(got[1][0], "x")
        self.assertEqual(got[1][1][0]["line"], "X · P · C")

    def test_lru_eviction(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            return self.payload("A")

        searcher = self.search(fetch, cache_size=1)
        for query in ("A", "B", "A"):
            got = []
            searcher.request(query, lambda q, r, e: got.append(q))
            self.assertTrue(wait_for(lambda: got), query)
        self.assertEqual(len(calls), 3)                          # 只有 1 条缓存：A 被 B 挤掉了

    def test_cancel_drops_inflight_result(self):
        started, release = threading.Event(), threading.Event()

        def fetch(url, timeout):
            started.set()
            release.wait(2)
            return self.payload("X")

        searcher = self.search(fetch)
        got = []
        searcher.request("slow", lambda q, r, e: got.append(q))
        self.assertTrue(started.wait(2))
        searcher.cancel()
        release.set()
        time.sleep(0.2)
        self.assertEqual(got, [])

    def test_close_drops_inflight_result(self):
        started, release = threading.Event(), threading.Event()

        def fetch(url, timeout):
            started.set()
            release.wait(2)
            return self.payload("X")

        searcher = weather.CitySearch(fetch=fetch, debounce=0)
        got = []
        searcher.request("slow", lambda q, r, e: got.append(q))
        self.assertTrue(started.wait(2))
        searcher.close()
        release.set()
        searcher.request("after-close", lambda q, r, e: got.append(q))
        time.sleep(0.2)
        self.assertEqual(got, [])

    def test_debounce_coalesces_typing(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            return self.payload("B")

        searcher = self.search(fetch, debounce=0.2)
        got = []
        searcher.request("a", lambda q, r, e: got.append(q))
        time.sleep(0.03)
        searcher.request("ab", lambda q, r, e: got.append(q))
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got, ["ab"])
        self.assertEqual(len(calls), 1)
        self.assertIn("name=ab", calls[0])

    def test_blank_query_and_error(self):
        calls = []

        def fetch(url, timeout):
            calls.append(url)
            raise OSError("offline")

        searcher = self.search(fetch)
        got = []
        searcher.request("   ", lambda q, r, e: got.append((q, r, e)))
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got, [("", [], None)])
        self.assertEqual(calls, [])
        searcher.request("boom", lambda q, r, e: got.append((q, r, e)))
        self.assertTrue(wait_for(lambda: len(got) == 2))
        self.assertIsNone(got[1][1])
        self.assertIn("OSError: offline", got[1][2])

    def test_callback_exception_does_not_kill_worker(self):
        searcher = self.search(lambda url, timeout: self.payload("X"))
        raised = []

        def boom(query, results, error):
            raised.append(query)
            raise RuntimeError("ui blew up")

        searcher.request("first", boom)
        self.assertTrue(wait_for(lambda: raised))
        got = []
        searcher.request("second", lambda q, r, e: got.append(q))
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got, ["second"])

    def test_callback_sees_candidate_line(self):
        searcher = self.search(lambda url, timeout: self.payload("上海", 31.2222, 121.4581, "上海市", "中国"))
        got = []
        searcher.request("上海", lambda q, r, e: got.append(r))
        self.assertTrue(wait_for(lambda: got))
        self.assertEqual(got[0][0]["line"], "上海 · 上海市 · 中国")
        self.assertEqual(got[0][0]["place"], "上海")


class RepoConfigMigrationTests(unittest.TestCase):
    """用当前 host/config.json 只读验证迁移（绝不写文件）。"""

    CONFIG = Path(__file__).resolve().parents[1] / "config.json"

    @unittest.skipUnless(CONFIG.exists(), "host/config.json 不存在")
    def test_current_config_migrates_readonly(self):
        before = self.CONFIG.read_bytes()
        cfg = json.loads(before.decode("utf-8"))
        raw = (cfg.get("v2") or {}).get("weather")
        if not isinstance(raw, dict):
            self.skipTest("当前配置没有 v2.weather")
        state = weather.load_weather(cfg)
        self.assertEqual(weather.export_weather(state), weather.export_weather(weather.normalize_weather(state)))
        place, lat, lon = raw.get("place"), raw.get("lat"), raw.get("lon")
        if not isinstance(raw.get("cities"), list) and isinstance(place, str) and \
                isinstance(lat, (int, float)) and isinstance(lon, (int, float)):
            city_now = weather.current_city(state)
            self.assertIsNotNone(city_now)
            self.assertEqual(city_now["name"], weather.truncate_place(place))
            self.assertEqual(city_now["lat"], round(float(lat), 4))
            self.assertEqual(city_now["lon"], round(float(lon), 4))
            options = weather.weather_options(cfg)                # 下游行为不变
            self.assertEqual(options["place"], city_now["name"])
            self.assertEqual(weather.wx_cfg_msg(options)["lat"], city_now["lat"])
        # 只读：这个测试不调用任何保存函数。


class FakeLink:
    """只实现 WxSync 用到的：opened_at / command / wx_status。replies 里按顺序给每条命令的结果。"""

    def __init__(self, replies):
        self.opened_at = 1.0
        self.wx_status = None
        self.sent = []
        self.replies = list(replies)

    def command(self, msg, timeout=5.0):
        self.sent.append(msg)
        res = self.replies.pop(0) if self.replies else host.CommandResult(True, "")
        if msg["type"] == "wx_status" and res.ok:
            self.wx_status = {"type": "status", "on": True, "place": "上海", "mode": "dash", "last": None,
                              "err": None, "after_min": 10}
        return res


OK = host.CommandResult(True, "")


def err(reason):
    return host.CommandResult(False, reason)


class SyncTests(unittest.TestCase):
    def make(self, opts=SH):
        self.opts = dict(opts) if opts else None
        self.events = []
        self.sync = weather.WxSync(lambda: self.opts, lambda k, d: self.events.append((k, d)))

    def test_sends_once_then_status_and_not_again(self):
        self.make()
        link = FakeLink([OK, OK])
        self.assertTrue(self.sync.sync(link))
        self.assertEqual([m["type"] for m in link.sent], ["wx_cfg", "wx_status"])
        self.assertEqual(link.sent[0], {"v": 2, "type": "wx_cfg", "on": True, "place": "上海", "lat": 31.2222,
                                        "lon": 121.4581, "after_min": 10})
        self.assertEqual(self.events[0][0], "status")
        for _ in range(3):
            self.assertFalse(self.sync.sync(link))
        self.assertEqual(len(link.sent), 2)

    def test_resends_on_reconnect_and_on_change(self):
        self.make()
        link = FakeLink([])
        self.sync.sync(link)
        link.opened_at = 2.0                                  # 重连
        self.assertTrue(self.sync.sync(link))
        self.opts["after_min"] = 20                           # 设置改了
        self.assertTrue(self.sync.sync(link))
        self.assertEqual([m["type"] for m in link.sent].count("wx_cfg"), 3)
        self.assertEqual(link.sent[-2]["after_min"], 20)

    def test_unconfigured_sends_nothing(self):
        self.make(None)
        link = FakeLink([])
        self.assertFalse(self.sync.sync(link))
        self.assertEqual(link.sent, [])

    def test_old_firmware_err_logged_once_no_retry(self):
        self.make()
        link = FakeLink([err("unknown_type")])
        with self.assertLogs("epaper_host.weather", level="INFO") as cm:
            for _ in range(4):
                self.sync.sync(link)
            link.opened_at = 2.0                              # 重连后再试一次，日志不再重复
            link.replies.append(err("unknown_type"))
            self.sync.sync(link)
        self.assertEqual([m["type"] for m in link.sent], ["wx_cfg", "wx_cfg"])
        self.assertEqual(len(cm.records), 1)
        self.assertEqual(cm.records[0].levelno, logging.INFO)
        self.assertEqual(self.events[0][0], "unsupported")

    def test_other_err_reported_without_retry(self):
        self.make()
        link = FakeLink([err("bad_lat")])
        self.sync.sync(link)
        self.sync.sync(link)
        self.assertEqual(len(link.sent), 1)
        self.assertEqual(self.events, [("error", "bad_lat")])

    def test_timeout_retries_once_then_gives_up(self):
        self.make()
        link = FakeLink([err("timeout"), err("timeout")])
        for _ in range(5):
            self.sync.sync(link)
        self.assertEqual(len(link.sent), 2)

    def test_listener_exception_is_swallowed(self):
        self.opts = dict(SH)
        sync = weather.WxSync(lambda: self.opts, lambda k, d: 1 / 0)
        with self.assertLogs("epaper_host.weather", level="WARNING"):
            sync.sync(FakeLink([OK, OK]))


class WxLineTests(unittest.TestCase):
    def test_parse_and_format(self):
        st = weather.parse_wx_status('{"type":"status","on":true,"place":"上海","lat":31.2,"lon":121.5,'
                                     '"after_min":10,"mode":"weather","last":"11-02 09:30","err":null}')
        text = weather.format_wx_status(st)
        for bit in ("上海", "10", "天气页", "11-02 09:30"):
            self.assertIn(bit, text)
        self.assertIsNone(weather.parse_wx_status("{nope"))
        self.assertIn("不支持", weather.format_wx_status({"unsupported": True}))
        self.assertIn("关闭", weather.format_wx_status({"on": False}))


class WxSerial(V2Serial):
    """V2Serial + 认识 wx_cfg / wx_status（known=False 时像旧固件：ERR unknown_type）。"""

    def __init__(self, known=True, **kw):
        super().__init__(**kw)
        self.known = known

    def write(self, data):
        msg = json.loads(data)
        if msg.get("type") in ("wx_cfg", "wx_status"):
            self.writes.append(msg)
            if not self.known:
                self.rx.put(b"ERR unknown_type\n")
            else:
                if msg["type"] == "wx_status":
                    self.rx.put(b'WX {"type":"status","on":true,"place":"\xe4\xb8\x8a\xe6\xb5\xb7","lat":31.2,'
                                b'"lon":121.5,"after_min":10,"mode":"dash","last":null,"err":null}\n')
                self.rx.put(b"OK\n")
            return len(data)
        return super().write(data)


class LinkWxTests(unittest.TestCase):
    def test_wx_line_is_parsed_not_flagged_unrecognized(self):
        ser = WxSerial(ready=READY_V2)
        with patch.object(host, "serial", SimpleNamespace(Serial=lambda: ser, SerialException=OSError)):
            link = host.Link("COM_TEST", 115200, 120, 180)
            self.addCleanup(link.close)
            link.connect()
            link.wait_handshake(1)
            deadline = time.monotonic() + 2
            while link.ok_count < 2 and time.monotonic() < deadline:   # 握手 ping 的 OK 先到齐，免得被当成回复
                time.sleep(0.01)
            res = link.command({"v": 2, "type": "wx_status"}, 2)
        self.assertTrue(res.ok)
        self.assertEqual(link.wx_status["place"], "上海")


class WorkerWeatherTests(unittest.TestCase):
    def setUp(self):
        self.events = queue.Queue()
        self.cfg = dict(host.DEFAULT_CONFIG, interval=1, baud=115200,
                        v2={"weather": dict(SH)})

    def start(self, ser):
        p = patch.object(host, "serial", SimpleNamespace(Serial=lambda: ser, SerialException=OSError))
        p.start()
        self.addCleanup(p.stop)
        opts = host.v2_options(self.cfg)
        opts["mouse"] = False
        self.w = HostWorker(self.cfg, "COM_TEST", self.events, tm_factory=lambda _p: FakeTm(snapshot()),
                                mouse_factory=lambda: FakeMouse(reading()), now_fn=lambda: NOW, options=opts)
        self.addCleanup(lambda: (self.w.stop(), self.w.join(10)))
        self.w.start()

    def test_cfg_sent_on_connect_with_status_event(self):
        ser = WxSerial(ready=READY_V2)
        self.start(ser)
        evs = drain_until(self.events, lambda ev: any(e[0] == "wx" for e in ev))
        wx = [e for e in evs if e[0] == "wx"]
        self.assertEqual(wx[0][1], "status")
        self.assertEqual(wx[0][2]["place"], "上海")
        cfgs = [m for m in ser.writes if m.get("type") == "wx_cfg"]
        self.assertEqual(len(cfgs), 1)
        self.assertEqual(cfgs[0]["lat"], 31.2222)

    def test_old_firmware_is_quiet_and_not_retried(self):
        ser = WxSerial(known=False, ready=READY_V2)
        self.start(ser)
        evs = drain_until(self.events, lambda ev: any(e[0] == "wx" for e in ev))
        self.assertEqual([e[1] for e in evs if e[0] == "wx"], ["unsupported"])
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)   # 数据照常推送
        time.sleep(1.5)                                                            # 再过一个周期
        self.assertEqual(len([m for m in ser.writes if m.get("type") == "wx_cfg"]), 1)

    def test_request_weather_resends(self):
        ser = WxSerial(ready=READY_V2)
        self.start(ser)
        drain_until(self.events, lambda ev: any(e[0] == "wx" for e in ev))
        self.w.request_weather(weather.weather_options({"v2": {"weather": {**SH, "after_min": 30}}}))
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and len([m for m in ser.writes if m.get("type") == "wx_cfg"]) < 2:
            time.sleep(0.05)
        cfgs = [m for m in ser.writes if m.get("type") == "wx_cfg"]
        self.assertEqual([c["after_min"] for c in cfgs], [10, 30])


if __name__ == "__main__":
    unittest.main()
