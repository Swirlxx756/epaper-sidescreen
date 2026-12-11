#!/usr/bin/env python3
"""离线天气页的电脑端部分（不依赖界面库，GUI 和命令行共用）。

板子在电脑离线一段时间后自己联网取 Open-Meteo 天气并显示；电脑端负责：
  1. 城市列表与搜索：Open-Meteo 地理编码（无需 key），后台线程 + 防抖 + 缓存
  2. 天气源 / 当前城市设置（config.json 的 `v2.weather`）
  3. 把设置 `{"v":2,"type":"wx_cfg",...}` 发给板子（每次连接 / 重连都发一次，设置改了也发），
     再问一次 `wx_status` 显示板子那边的状态

设置结构（`v2.weather`）：
  {"on", "after_min", "source", "cities": [{"name", "lat", "lon"[,"admin","country"]}], "current"}
`current` 是 cities 的下标（-1 = 没有城市）；坐标按 0.0001 度保存（和板子 NVS 一致）。
旧的单城市结构 {"on","place","lat","lon","after_min"} 读取时自动迁移成只含一个城市的列表；
wx_cfg 仍拿当前城市的 place/lat/lon，行为不变。旧固件不认识 wx_cfg 会回 `ERR`：
只记一条日志，这次连接里不再重试，不弹窗。协议见 docs/dashboard-v2-protocol.md。
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.parse
import urllib.request
from collections import OrderedDict

import coerce

log = logging.getLogger("epaper_host.weather")

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
GEOCODE_TIMEOUT_S = 8.0
GEOCODE_COUNT = 5
PLACE_MAX_BYTES = 23
AFTER_MIN_RANGE = (1, 240)
AFTER_MIN_DEFAULT = 10
WX_CMD_TIMEOUT_S = 5.0
UNSUPPORTED_MARKS = ("unknown", "bad_type", "unsupported")   # ERR texts of a firmware that lacks a message type
USER_AGENT = "epaper-sidescreen-host"

# 天气源：现在只有 Open-Meteo（无需 key），区别只在于由谁去取。
#   board  板子联网取：wx_cfg 把城市发给板子，板子离线时自己取（天气页）
#   host   上位机取：上位机取 Open-Meteo（画布富天气、天气页预览），随整图推送
DEFAULT_WEATHER_SOURCE = "board"
WEATHER_SOURCES = (
    {"id": "board", "name": "板子联网取",
     "note": "板子按 Wi-Fi 直连 Open-Meteo，电脑离线时也能更新"},
    {"id": "host", "name": "上位机取",
     "note": "上位机取 Open-Meteo，画布和整图里的天气随图片推送"},
)
WEATHER_SOURCE_IDS = tuple(s["id"] for s in WEATHER_SOURCES)
CITY_TEXT_MAX = 80


def is_unsupported(err: str) -> bool:
    """An ERR reason that means "this firmware does not know that message type" (weather, page, image ...)."""
    return any(m in (err or "") for m in UNSUPPORTED_MARKS)


# ---------------------------------------------------------------------------
# 设置
# ---------------------------------------------------------------------------
def _num(x) -> float | None:
    return coerce.as_float(x, None, strings=False, booleans=False, finite=False)


def truncate_place(name: str, limit: int = PLACE_MAX_BYTES) -> str:
    """地名截到 limit 个 UTF-8 字节（不切断字符）。"""
    name = " ".join(str(name).split())
    while len(name.encode("utf-8")) > limit:
        name = name[:-1]
    return name


def clamp_after(x) -> int:
    lo, hi = AFTER_MIN_RANGE
    try:
        v = int(x)
    except (TypeError, ValueError):
        return AFTER_MIN_DEFAULT
    return min(max(v, lo), hi)


# ---------------------------------------------------------------------------
# 城市列表与天气源（config.v2.weather，纯函数，不读写文件）
# ---------------------------------------------------------------------------
def _clean_text(value) -> str:
    """去首尾 / 折叠空白；不是字符串 -> ""。"""
    return " ".join(value.split()) if isinstance(value, str) else ""


def _join_parts(*parts) -> str:
    """「城市 · 省/州 · 国家」：去掉空段和重复段（不区分大小写）。"""
    out: list[str] = []
    seen: set[str] = set()
    for part in parts:
        text = _clean_text(part)
        key = text.casefold()
        if text and key not in seen:
            seen.add(key)
            out.append(text)
    return " · ".join(out)


def normalize_source(value) -> str:
    """未知 / 缺失的天气源 -> 默认「板子联网取」；大小写和空白容错。"""
    if isinstance(value, str) and value.strip().lower() in WEATHER_SOURCE_IDS:
        return value.strip().lower()
    return DEFAULT_WEATHER_SOURCE


def normalize_city(raw) -> dict | None:
    """一条城市 -> {"name","lat","lon"[,"admin","country"]}；坐标 / 名字不合法 -> None。

    `place` 可当 `name` 的别名（城市搜索结果里 place 是给板子的英文名，优先用它），
    名字截到板子字库能显示的 23 字节。坐标按 0.0001 度取整。
    """
    if not isinstance(raw, dict):
        return None
    name = _clean_text(raw.get("place")) or _clean_text(raw.get("name"))
    if not name:
        return None
    lat, lon = _num(raw.get("lat")), _num(raw.get("lon"))
    if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
        return None
    city = {"name": truncate_place(name), "lat": round(lat, 4), "lon": round(lon, 4)}
    for key in ("admin", "country"):
        text = _clean_text(raw.get(key))
        if text:
            city[key] = text[:CITY_TEXT_MAX]
    return city


def _city_key(city: dict) -> tuple[str, float, float]:
    """去重键：同名（不区分大小写）同坐标。"""
    return city["name"].casefold(), city["lat"], city["lon"]


def _resolve_city_index(value, cities: list[dict]) -> int | None:
    """索引 / 数字字符串 / 城市名 / 城市对象 -> 下标；找不到 -> None。"""
    if not cities or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if 0 <= value < len(cities) else None
    if isinstance(value, float):
        return int(value) if value.is_integer() and 0 <= value < len(cities) else None
    if isinstance(value, dict):
        city = normalize_city(value)
        if city is None:
            return None
        key = _city_key(city)
        for i, item in enumerate(cities):
            if _city_key(item) == key:
                return i
        return None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("+-").isdigit():
            try:
                index = int(text)
            except ValueError:
                index = None
            if index is not None:
                return index if 0 <= index < len(cities) else None
        low = text.casefold()
        if low:
            for i, item in enumerate(cities):
                if item["name"].casefold() == low or _join_parts(
                        item["name"], item.get("admin"), item.get("country")).casefold() == low:
                    return i
    return None


def _legacy_city(raw: dict) -> dict | None:
    """旧单城市结构 -> 城市；place 为空但坐标有效时用坐标串当显示名，避免迁移后丢城市。"""
    place = _clean_text(raw.get("place"))
    lat, lon = _num(raw.get("lat")), _num(raw.get("lon"))
    if not place and lat is not None and lon is not None and -90 <= lat <= 90 and -180 <= lon <= 180:
        place = f"{lat:.4f}, {lon:.4f}"
    return normalize_city({"place": place, "lat": raw.get("lat"), "lon": raw.get("lon")})


def normalize_weather(raw) -> dict:
    """`v2.weather`（或已经规整过的设置）-> 规整后的 dict；坏值全部容错。

    没有 cities 列表时把旧的单城市 place/lat/lon 迁移成只含一个城市的列表并设为当前；
    有 cities（哪怕是空列表）就以它为准，保证「删掉最后一个城市」不会被旧字段复活。
    """
    raw = raw if isinstance(raw, dict) else {}
    raw_cities = raw.get("cities")
    cities: list[dict] = []
    seen: dict[tuple[str, float, float], int] = {}
    index_map: dict[int, int] = {}
    if isinstance(raw_cities, list):
        for old_index, item in enumerate(raw_cities):
            city = normalize_city(item)
            if city is None:
                continue
            key = _city_key(city)
            if key in seen:
                index_map[old_index] = seen[key]
                continue
            seen[key] = len(cities)
            index_map[old_index] = len(cities)
            cities.append(city)
    if not cities and not (isinstance(raw_cities, list) and not raw_cities):
        legacy = _legacy_city(raw)
        if legacy is not None:
            cities.append(legacy)

    raw_current = raw.get("current")
    if isinstance(raw_current, int) and not isinstance(raw_current, bool) and raw_current in index_map:
        current = index_map[raw_current]
    else:
        current = _resolve_city_index(raw_current, cities)
    if current is None:
        current = 0 if cities else -1

    return {
        "on": coerce.parse_bool(raw.get("on"), False),
        "after_min": clamp_after(raw.get("after_min", AFTER_MIN_DEFAULT)),
        "source": normalize_source(raw.get("source")),
        "cities": cities,
        "current": current,
    }


def _weather_raw(cfg) -> dict | None:
    """config（有 v2）-> v2.weather；已经是 `v2.weather` 段 -> 它自己；否则 None。"""
    if not isinstance(cfg, dict):
        return None
    if "v2" in cfg:
        v2 = cfg.get("v2")
        raw = v2.get("weather") if isinstance(v2, dict) else None
        return raw if isinstance(raw, dict) else None
    return cfg


def load_weather(cfg) -> dict:
    """config（或 `v2.weather` 段）-> 规整后的设置；没配过 / 坏值 -> 默认（空城市列表）。

    旧的单城市配置在这里自动迁移，调用方不用判断版本。
    """
    return normalize_weather(_weather_raw(cfg))


def export_weather(state) -> dict:
    """规整后的设置 -> 写进 `v2.weather` 的新结构（不含旧的 place/lat/lon 顶层字段）。"""
    state = normalize_weather(state)
    return {"on": state["on"], "after_min": state["after_min"], "source": state["source"],
            "cities": [dict(c) for c in state["cities"]], "current": state["current"]}


def update_settings(state, *, on=None, after_min=None, source=None) -> dict:
    """改开关 / 离线分钟数 / 天气源，城市列表和当前城市保持不变。"""
    state = normalize_weather(state)
    if on is not None:
        state["on"] = coerce.parse_bool(on, state["on"])
    if after_min is not None:
        state["after_min"] = clamp_after(after_min)
    if source is not None:
        state["source"] = normalize_source(source)
    return state


def current_city(state) -> dict | None:
    """当前城市（副本）；没有城市 -> None。"""
    state = normalize_weather(state)
    index = state["current"]
    cities = state["cities"]
    return dict(cities[index]) if 0 <= index < len(cities) else None


def add_city(state, city, *, select: bool = True) -> dict:
    """加一个城市：同名同坐标不重复（只补全 admin/country）；select=True 时设为当前。"""
    state = normalize_weather(state)
    new = normalize_city(city)
    if new is None:
        return state
    key = _city_key(new)
    for i, old in enumerate(state["cities"]):
        if _city_key(old) == key:
            for field in ("admin", "country"):
                if field not in old and field in new:
                    old[field] = new[field]
            if select:
                state["current"] = i
            return state
    state["cities"].append(new)
    if select or state["current"] < 0:
        state["current"] = len(state["cities"]) - 1
    return state


def remove_city(state, city) -> dict:
    """按索引 / 城市名 / 城市对象删一个城市。

    删的是当前城市时自动选相邻：优先后一个，没有就前一个；删光了 current = -1。
    删当前城市前面的城市时 current 跟着前移，保持还是同一个城市。
    """
    state = normalize_weather(state)
    index = _resolve_city_index(city, state["cities"])
    if index is None:
        return state
    del state["cities"][index]
    if not state["cities"]:
        state["current"] = -1
    elif index == state["current"]:
        state["current"] = min(index, len(state["cities"]) - 1)
    elif index < state["current"]:
        state["current"] -= 1
    return state


def select_city(state, city) -> dict:
    """按索引 / 城市名 / 城市对象切换当前城市；找不到时不变。"""
    state = normalize_weather(state)
    index = _resolve_city_index(city, state["cities"])
    if index is not None:
        state["current"] = index
    return state


def format_city_line(city) -> str:
    """城市候选的一行文字：「城市 · 省/州 · 国家」（重复的段只留一次）。

    搜索结果里已经有 `line` 时直接用它（那是搜索时语言下的显示名）；
    保存下来的城市用 name/admin/country 拼。
    """
    if not isinstance(city, dict):
        return ""
    line = _clean_text(city.get("line"))
    if line:
        return line
    return _join_parts(city.get("name"), city.get("admin"), city.get("country"))


def weather_options(cfg: dict) -> dict | None:
    """config 里的 `v2.weather` -> 规整后的 dict（当前城市）；没配过（或不是对象）-> None。
    旧单城市结构自动迁移；位置缺失 / 越界时 lat、lon 为 None（此时只会发 on 开关）。"""
    v2 = cfg.get("v2")
    raw = v2.get("weather") if isinstance(v2, dict) else None
    if not isinstance(raw, dict):
        return None
    state = normalize_weather(raw)
    city = current_city(state)
    legacy_place = "" if isinstance(raw.get("cities"), list) else truncate_place(raw.get("place") or "")
    return {"on": state["on"],
            "place": city["name"] if city else legacy_place,
            "lat": city["lat"] if city else None,
            "lon": city["lon"] if city else None,
            "after_min": state["after_min"],
            "source": state["source"]}


def wx_cfg_msg(opts: dict | None) -> dict | None:
    """规整后的设置 -> wx_cfg 消息；没配过 -> None（不打扰板子上已有的设置）。
    关闭或没选城市时只发 on:false（板子保留原来的位置）。
    天气源是「上位机取」（source == "host"）时也只发 on:false：板子不自己联网取，天气由上位机取后随整图推送。"""
    if opts is None:
        return None
    if opts.get("source") == "host" or not opts["on"] or opts["lat"] is None:
        return {"v": 2, "type": "wx_cfg", "on": False}
    return {"v": 2, "type": "wx_cfg", "on": True, "place": opts["place"], "lat": round(opts["lat"], 4),
            "lon": round(opts["lon"], 4), "after_min": opts["after_min"]}


# ---------------------------------------------------------------------------
# 天气页预览：上位机自己拉一份和板子同样的 Open-Meteo 预报（交给固件的解析 / 绘图代码出图，见 gui.py）
# ---------------------------------------------------------------------------
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
FORECAST_TIMEOUT_S = 10.0
FORECAST_CACHE_S = 600.0


def forecast_url(lat: float, lon: float) -> str:
    """和固件 wxb::requestUrl（firmware/src/weather_parse.cpp）一字不差：同样的字段、同样的 %.4f。"""
    return (f"{FORECAST_URL}?latitude={lat:.4f}&longitude={lon:.4f}&timezone=auto"
            "&forecast_days=4&forecast_hours=12"
            "&current=temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m,is_day"
            "&hourly=temperature_2m,precipitation_probability"
            "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset")


def fetch_forecast(lat: float, lon: float, fetch=None, timeout: float = FORECAST_TIMEOUT_S) -> bytes:
    """同步拉一份预报原文（调用方放到后台线程）。网络失败抛 OSError。"""
    return (fetch or _http_get)(forecast_url(lat, lon), timeout)


class ForecastCache:
    """按 (lat, lon) 缓存预报原文 FORECAST_CACHE_S 秒；换了城市就重新拉。不依赖界面库，线程安全。"""

    def __init__(self, fetch=None, clock=time.monotonic, ttl: float = FORECAST_CACHE_S):
        self._fetch, self._clock, self._ttl = fetch, clock, ttl
        self._lock = threading.Lock()
        self._key: tuple[float, float] | None = None
        self._body = b""
        self._at = 0.0

    def get(self, lat: float, lon: float, force: bool = False) -> bytes:
        key = (round(lat, 4), round(lon, 4))
        with self._lock:
            if not force and key == self._key and self._clock() - self._at < self._ttl:
                return self._body
        body = fetch_forecast(lat, lon, self._fetch)
        with self._lock:
            self._key, self._body, self._at = key, body, self._clock()
        return body


# ---------------------------------------------------------------------------
# 城市搜索（Open-Meteo 地理编码）
# ---------------------------------------------------------------------------
def _http_get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:   # noqa: S310 - 固定的 https 地址
        return r.read()


def geocode_url(name: str, count: int = GEOCODE_COUNT, language: str = "zh") -> str:
    q = urllib.parse.urlencode({"name": name, "count": count, "language": language, "format": "json"})
    return f"{GEOCODE_URL}?{q}"


def geocode_get_url(place_id, language: str = "en") -> str:
    q = urllib.parse.urlencode({"id": place_id, "language": language})
    return f"{GEOCODE_URL.rsplit('/', 1)[0]}/get?{q}"


def parse_geocode(payload: dict) -> list[dict]:
    """地理编码响应 -> [{"id","name","place","lat","lon","admin","country","label","line"}]。

    name 是搜索语言下的显示名；place 是给板子的名字（默认同 name，中文名之后会再查一次英文名）。
    label = 「城市 · 省/州 · 国家  (纬度, 经度)」；line = 不带坐标的同一行，给候选列表用。
    坐标不合法的条目丢掉。没有结果时响应里没有 results。
    """
    out = []
    for r in (payload.get("results") if isinstance(payload, dict) else None) or []:
        if not isinstance(r, dict) or not isinstance(r.get("name"), str):
            continue
        name = _clean_text(r.get("name"))
        if not name:
            continue
        lat, lon = _num(r.get("latitude")), _num(r.get("longitude"))
        if lat is None or lon is None or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        admin = _clean_text(r.get("admin1"))
        country = _clean_text(r.get("country"))
        line = _join_parts(name, admin, country)
        out.append({"id": r.get("id"), "name": name, "place": truncate_place(name),
                    "lat": round(lat, 4), "lon": round(lon, 4),
                    "admin": admin, "country": country,
                    "line": line, "label": f"{line}  ({lat:.2f}, {lon:.2f})"})
    return out


def search_city(name: str, fetch=_http_get, timeout: float = GEOCODE_TIMEOUT_S) -> list[dict]:
    """同步搜索（调用方放到后台线程）。网络 / 解析失败抛 OSError / ValueError。

    结果可以直接交给 add_city()（优先用 place 作为城市名）。
    """
    name = name.strip()
    if not name:
        return []
    found = parse_geocode(json.loads(fetch(geocode_url(name), timeout).decode("utf-8")))
    for r in found:
        # 板子的中文字库只有几百个常用字（「阿德莱德」会缺字），屏幕上的地名用英文名；列表里仍显示中文。
        if not r["place"].isascii() and r.get("id") is not None:
            try:
                en = json.loads(fetch(geocode_get_url(r["id"], "en"), timeout).decode("utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(en, dict) and isinstance(en.get("name"), str) and en["name"].isascii() and en["name"]:
                r["place"] = truncate_place(en["name"])
    return found


class CitySearch:
    """设置面板用的异步城市搜索：防抖、只回调最新一次、LRU 缓存。

    在主线程里随输入调用 request()；callback(query, results, error) 在后台线程里执行
    （GUI 用事件队列 / root.after 转回主线程）。results 为空列表表示没结果，
    error 是 "TypeName: message" 字符串；只有最新一次请求会回调，旧的排队 / 在途结果直接丢掉。
    """

    def __init__(self, fetch=None, *, debounce: float = 0.25, cache_size: int = 32):
        self._fetch = fetch
        self._debounce = max(0.0, float(debounce))
        self._cache_size = max(0, int(cache_size))
        self._cv = threading.Condition()
        self._cache: OrderedDict[str, list[dict]] = OrderedDict()
        self._pending: tuple[int, str, object] | None = None
        self._seq = 0
        self._closed = False
        self._thread: threading.Thread | None = None

    def request(self, query: str, callback=None) -> int:
        """排一次搜索（同一输入会等 debounce 秒再发）；返回请求序号。"""
        text = _clean_text(query)
        with self._cv:
            if self._closed:
                return self._seq
            self._seq += 1
            seq = self._seq
            self._pending = (seq, text, callback)
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="city-search", daemon=True)
                self._thread.start()
            self._cv.notify_all()
        return seq

    def cancel(self) -> None:
        """丢掉排队 / 在途的请求（之后再回来的结果也不回调）。"""
        with self._cv:
            self._seq += 1
            self._pending = None
            self._cv.notify_all()

    def close(self) -> None:
        """窗口关掉时调用：不再回调、后台线程退出。"""
        with self._cv:
            self._closed = True
            self._seq += 1
            self._pending = None
            self._cv.notify_all()

    def cache_clear(self) -> None:
        with self._cv:
            self._cache.clear()

    def _run(self) -> None:
        while True:
            with self._cv:
                while self._pending is None and not self._closed:
                    self._cv.wait()
                if self._closed:
                    return
                seq, text, callback = self._pending
                self._pending = None
                if self._wait_debounce():
                    if self._closed:
                        return
                    continue                      # 有更新的输入：重新排队
                if seq != self._seq:
                    continue                      # 已取消 / 被更新的一次取代
            results, error = self._search(text)
            with self._cv:
                if self._closed or seq != self._seq:
                    continue
            if callback is not None:
                try:
                    callback(text, results, error)
                except Exception as e:            # noqa: BLE001 - 回调不能拖垮搜索线程
                    log.warning("city search callback failed: %s", e)

    def _wait_debounce(self) -> bool:
        """（调用时已持有锁）等待 debounce；被新输入/关闭打断 -> True。"""
        deadline = time.monotonic() + self._debounce
        while not self._closed and self._pending is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._cv.wait(remaining)
        return self._closed or self._pending is not None

    def _search(self, text: str) -> tuple[list[dict] | None, str | None]:
        if not text:
            return [], None
        key = text.casefold()
        with self._cv:
            cached = self._cache.get(key)
            if cached is not None:
                self._cache.move_to_end(key)
                return [dict(r) for r in cached], None
        try:
            results = search_city(text, fetch=self._fetch) if self._fetch is not None else search_city(text)
        except Exception as e:                    # noqa: BLE001 - 网络 / 解析失败交给 UI 提示
            return None, f"{type(e).__name__}: {e}"
        results = [dict(r) for r in results if isinstance(r, dict)]
        with self._cv:
            if self._cache_size > 0:
                self._cache[key] = [dict(r) for r in results]
                self._cache.move_to_end(key)
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
        return results, None


# ---------------------------------------------------------------------------
# 把设置同步给板子
# ---------------------------------------------------------------------------
def parse_wx_status(line: str) -> dict | None:
    """`WX {json}` 的 JSON 部分 -> dict；坏了 -> None。"""
    try:
        data = json.loads(line)
    except ValueError:
        return None
    return data if isinstance(data, dict) and data.get("type") == "status" else None


def format_wx_status(st: dict | None) -> str:
    """板子的 wx_status -> 一句中文。"""
    if not st:
        return "—"
    if st.get("unsupported"):
        return "板子固件还不支持天气页（升级固件后会自动同步）"
    if not st.get("on"):
        return "天气页：关闭"
    bits = ["天气页：开", f"{st.get('place') or '未设城市'}", f"离线 {st.get('after_min', '?')} 分钟后显示"]
    bits.append("当前在天气页" if st.get("mode") == "weather" else "当前在仪表盘")
    bits.append(f"上次更新 {st['last']}" if st.get("last") else "还没取过天气")
    if st.get("err"):
        bits.append(f"错误：{st['err']}")
    return " · ".join(bits)


class WxSync:
    """每次连接（link.opened_at 变了）和设置改变后，向板子发一次 wx_cfg，成功后问一次 wx_status。
    只能在拥有 link 的线程里调用（和 Link.command 一样）。失败不重试：ERR（旧固件不认识）记一条日志，
    超时 / 断线最多再试一次，之后要等下次连接或设置改变。
    on_result(kind, data)：kind = "status"（data = wx_status dict）| "unsupported" | "error"（data = 原因）。"""

    MAX_ATTEMPTS = 2

    def __init__(self, get_opts, on_result=None):
        self._get_opts = get_opts
        self._on_result = on_result
        self._key = None
        self._attempts = 0
        self._logged: set = set()

    def _emit(self, kind: str, data) -> None:
        if self._on_result is not None:
            try:
                self._on_result(kind, data)
            except Exception as e:  # noqa: BLE001 - 回调不能拖垮推送
                log.warning("weather listener failed: %s", e)

    def resync(self) -> None:
        """The board forgot its settings (it rebooted): send them again on the next sync()."""
        self._key = None

    def sync(self, link) -> bool:
        """需要时发一次；返回 True = 这次调用向板子发了命令。"""
        msg = wx_cfg_msg(self._get_opts())
        if msg is None:
            return False
        key = (link.opened_at, json.dumps(msg, sort_keys=True))
        if key != self._key:
            self._key, self._attempts = key, 0
        if self._attempts >= self.MAX_ATTEMPTS or self._attempts < 0:
            return False
        self._attempts += 1
        res = link.command(msg, WX_CMD_TIMEOUT_S)
        if res.ok:
            self._attempts = -1                       # 这个连接 + 这份设置：完成
            self._ask_status(link)
            return True
        err = res.err or "error"
        if err in ("timeout", "disconnected"):
            if self._attempts < self.MAX_ATTEMPTS:
                return True                           # 下一轮再试一次
        else:
            self._attempts = -1                       # ERR：板子明确拒绝，不再试
        if is_unsupported(err):
            self._log_once("unsupported", "board firmware has no weather page yet (wx_cfg: %s); "
                           "it will sync after a firmware upgrade", err)
            self._emit("unsupported", err)
        else:
            self._log_once(("err", err), "board did not accept the weather settings: %s", err)
            self._emit("error", err)
        return True

    def _ask_status(self, link) -> None:
        res = link.command({"v": 2, "type": "wx_status"}, WX_CMD_TIMEOUT_S)
        status = getattr(link, "wx_status", None) if res.ok else None
        deadline = time.monotonic() + 1.0
        while res.ok and status is None and time.monotonic() < deadline:
            time.sleep(0.05)      # OK can be counted off a late earlier reply; the WX line follows closely
            status = getattr(link, "wx_status", None)
        if status:
            self._emit("status", dict(status))

    def _log_once(self, key, fmt: str, *args) -> None:
        if key not in self._logged:
            self._logged.add(key)
            log.info(fmt, *args)
