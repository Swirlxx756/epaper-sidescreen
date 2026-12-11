"""数据明细页数据层：hub-devices.json -> 七个周期 × 七个板块。

对外只暴露一个入口::

    build_detail(raw, "today") -> DetailData

周期：``today`` / ``yesterday`` / ``week`` / ``7d`` / ``30d`` / ``month`` / ``all``。
口径、排序、字段全部对照 Token Monitor 源码（见 ``detail_data_contract.md``）；
纯只读，不写任何文件。

缓存：``DetailStore`` 按 raw 对象身份缓存解析结果。读文件->json.loads 之后把同一个
dict 反复交给 ``build_detail``，切周期只重算聚合，不重新解析。
"""
from __future__ import annotations

import math
import re
import socket
import threading
from dataclasses import dataclass, field
from datetime import date as _date, datetime, timedelta, timezone
from typing import Any, Mapping

try:  # Windows 上通常由 tzdata 提供；没有就退回本机时区。
    from zoneinfo import ZoneInfo
except Exception:  # pragma: no cover - Python 3.9+ 一定有 zoneinfo
    ZoneInfo = None  # type: ignore[assignment]

import model_alias
import tm_format
import tm_source
from tm_source import provider_display_name

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
PERIODS: tuple[str, ...] = ("today", "yesterday", "week", "7d", "30d", "month", "all")
PERIOD_LABELS = {
    "today": "今日",
    "yesterday": "昨日",
    "week": "本周",
    "7d": "7天",
    "30d": "30天",
    "month": "本月",
    "all": "累计",
}
_PERIOD_ALIASES = {"last7": "7d", "last30": "30d", "alltime": "all", "day": "today"}

# Token Monitor 的周起始日：locale 决定，默认 ISO 周一。
# 数据页是中文界面，固定周一；如需跟随 TM 的 syncWeekStartsOn，调用方可在
# build_detail 之后自行换算，或改这个常量。
WEEK_START = 1  # 0=周日, 1=周一 ... 6=周六

# 状态：能否画 + 是否完整。零与“数据源没有”必须分开。
STATUS_READY = "ready"
STATUS_ZERO = "zero"
STATUS_UNSUPPORTED = "unsupported"
STATUS_UNAVAILABLE = "unavailable"

# shared/clientCatalog.js:48-104 + vendorPresentation 的显示名
CLIENT_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "opencode": "OpenCode",
    "hermes": "Hermes Agent",
    "openclaw": "OpenClaw",
    "cursor": "Cursor",
    "antigravity": "Antigravity",
    "gemini": "Gemini CLI",
    "cline": "Cline",
    "amp": "Amp",
    "droid": "Factory Droid",
    "kimi": "Kimi",
    "qwen": "Qwen",
    "grok": "Grok Build",
    "copilot": "GitHub Copilot",
    "pi": "Pi",
    "omp": "Oh My Pi",
    "senpi": "OmO Native",
    "goose": "Goose",
    "zed": "Zed",
    "kilo": "Kilo",
    "commandcode": "Command Code",
    "mimo": "Xiaomi MiMo",
    "muse": "Muse Code",
    "zcode": "ZCode",
    "kiro": "Kiro",
    "codebuddy": "CodeBuddy",
    "workbuddy": "WorkBuddy",
    "proma": "Proma",
    "catpaw": "CatPaw",
    "qoder": "Qoder",
    "qodercn": "Qoder CN",
    "reasonix": "Reasonix",
    "dsh": "DeepSeek Harness",
    "cherrystudio": "Cherry Studio",
    "lmstudio": "LM Studio",
    "unsloth": "Unsloth",
    "devin": "Devin",
    "fx": "fx",
    "mcode": "MiniMax Code",
    "mistral": "Mistral Vibe",
    "prime-agent": "Prime Agent",
    "jcode": "Jcode",
    "junie": "Junie",
    "opencodereview": "OpenCodeReview",
}

_KIND_LABELS = {
    "session": "Session",
    "daily": "Daily",
    "weekly": "Weekly",
    "billing": "Billing",
    "monthly": "Monthly",
}
_WINDOW_RANK = {"session": 0, "daily": 1, "weekly": 2, "billing": 3, "monthly": 4}
_DEVICE_KINDS = {"computer", "server", "cloud", "linux", "desktop", "laptop", "mini", "workstation"}
_LOCAL_HOSTNAME = socket.gethostname().strip().lower()


# ---------------------------------------------------------------------------
# 格式化 / 小工具
# ---------------------------------------------------------------------------
_dict = tm_source._dict
_list = tm_source._list
_num = tm_source._num
parse_iso = tm_source.parse_iso


def _opt_num(value) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _clamp_percent(value: float | None) -> float | None:
    return None if value is None else max(0.0, min(100.0, value))


def _canon_client(value) -> str:
    """dashboardModel.js:113-116：只有 antigravity-cli 折叠成 antigravity。"""
    client = str(value or "").strip()
    return "antigravity" if client == "antigravity-cli" else client


def client_label(value) -> str:
    client = _canon_client(value)
    return CLIENT_LABELS.get(client) or client


def _canon_model(value) -> str:
    return model_alias.canonical_model(str(value or ""))


def _normalize_date(value) -> str:
    key = str(value or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", key):
        return ""
    try:
        _date.fromisoformat(key)
    except ValueError:
        return ""
    return key


def _date_add(key: str, delta: int) -> str:
    return (_date.fromisoformat(key) + timedelta(days=delta)).isoformat()


def _date_range(start: str, end: str) -> list[str]:
    if not start or not end or start > end:
        return []
    days = (_date.fromisoformat(end) - _date.fromisoformat(start)).days
    return [_date_add(start, offset) for offset in range(days + 1)]


def _js_weekday(key: str) -> int:
    """0=周日 ... 6=周六（js getUTCDay，与 rangeForSelection 一致）。"""
    return (_date.fromisoformat(key).weekday() + 1) % 7


def _range_for(period: str, day_key: str) -> tuple[str, str]:
    """fixedPeriodRanges.js:111-127。"""
    if period == "yesterday":
        yesterday = _date_add(day_key, -1)
        return yesterday, yesterday
    if period == "week":
        offset = (_js_weekday(day_key) - WEEK_START) % 7
        return _date_add(day_key, -offset), day_key
    if period == "7d":
        return _date_add(day_key, -6), day_key
    if period == "30d":
        return _date_add(day_key, -29), day_key
    return day_key, day_key


def _aware(now: datetime | None) -> datetime:
    if now is None:
        return datetime.now().astimezone()
    return now if now.tzinfo else now.astimezone()


def _utc_day(moment: datetime) -> _date:
    return moment.astimezone(timezone.utc).date()


def _local_day_in_zone(now: datetime, zone_name: str | None) -> _date:
    if zone_name and ZoneInfo is not None:
        try:
            return now.astimezone(ZoneInfo(zone_name)).date()
        except Exception:  # 未知时区 / 缺 tzdata
            pass
    return now.astimezone().date()


def _project_label(left: str, right: str) -> str:
    """projectKey.js:13-19：两个候选 label 取字典序较小者。"""
    a, b = (str(left or "").strip(), str(right or "").strip())
    if not a:
        return b
    if not b:
        return a
    return a if a < b else b


def _project_key(label: str) -> str:
    return str(label or "").strip().lower()


# ---------------------------------------------------------------------------
# 周期聚合（内部可变）
# ---------------------------------------------------------------------------
@dataclass
class _Agg:
    tokens: int = 0
    cost: float = 0.0
    unpriced: int = 0
    cache_read: int = 0
    cache_write: int = 0
    output: int = 0
    unclassified: int = 0
    components_available: bool = False
    has_components: bool = False
    models: dict[str, int] = field(default_factory=dict)
    model_costs: dict[str, float] = field(default_factory=dict)
    model_cache_reads: dict[str, int] = field(default_factory=dict)
    model_cache_writes: dict[str, int] = field(default_factory=dict)
    model_outputs: dict[str, int] = field(default_factory=dict)
    model_unclassified: dict[str, int] = field(default_factory=dict)
    model_unpriced: dict[str, int] = field(default_factory=dict)
    clients: dict[str, int] = field(default_factory=dict)
    client_costs: dict[str, float] = field(default_factory=dict)
    client_cache_reads: dict[str, int] = field(default_factory=dict)
    client_cache_writes: dict[str, int] = field(default_factory=dict)
    client_outputs: dict[str, int] = field(default_factory=dict)
    client_unclassified: dict[str, int] = field(default_factory=dict)
    client_unpriced: dict[str, int] = field(default_factory=dict)
    client_models: dict[str, dict[str, int]] = field(default_factory=dict)
    client_model_costs: dict[str, dict[str, float]] = field(default_factory=dict)


def _unclassified_for_value(value: Mapping[str, Any] | None) -> int:
    """fixedPeriodRanges.js:153-159：缺细分字段时整行归入 unclassified，绝不编造。"""
    item = _dict(value)
    if "unclassifiedTokens" in item:
        return max(0, int(_num(item.get("unclassifiedTokens"))))
    if item.get("tokenComponentsAvailable") is True:
        return 0
    return max(0, int(_num(item.get("tokens"))))


def _period_unclassified(period: Mapping[str, Any]) -> int:
    """period 级未分类：缺字段时失败关闭（宁可算未分类，不算缓存未命中）。"""
    if "unclassifiedTokens" in period and period.get("unclassifiedTokens") is not None:
        return max(0, int(_num(period.get("unclassifiedTokens"))))
    total = max(0, int(_num(period.get("totalTokens") or period.get("tokens"))))
    read = max(0, int(_num(period.get("cacheReadTokens"))))
    write = max(0, int(_num(period.get("cacheWriteTokens"))))
    output = max(0, int(_num(period.get("outputTokens"))))
    return max(0, total - read - write - output)


def _add_map(dst: dict, src: Mapping[str, Any] | None, cast, canonical_model: bool = False) -> None:
    for key, value in _dict(src).items():
        name = _canon_model(key) if canonical_model else _canon_client(key)
        if not name:
            continue
        dst[name] = dst.get(name, 0) + cast(value)


def _add_nested(dst: dict, src: Mapping[str, Any] | None, cast, canonical_model: bool = True) -> None:
    for client, models in _dict(src).items():
        key = _canon_client(client)
        if not key:
            continue
        target = dst.setdefault(key, {})
        for model, value in _dict(models).items():
            name = _canon_model(model) if canonical_model else str(model)
            if not name:
                continue
            target[name] = target.get(name, 0) + cast(value)


def _agg_from_period(period: Mapping[str, Any] | None) -> _Agg:
    p = _dict(period)
    agg = _Agg()
    agg.tokens = max(0, int(_num(p.get("totalTokens") or p.get("tokens"))))
    agg.cost = _num(p.get("costUsd") if p.get("costUsd") is not None else p.get("totalCost"))
    agg.unpriced = max(0, int(_num(p.get("unpricedTokens"))))
    agg.cache_read = max(0, int(_num(p.get("cacheReadTokens"))))
    agg.cache_write = max(0, int(_num(p.get("cacheWriteTokens"))))
    agg.output = max(0, int(_num(p.get("outputTokens"))))
    agg.unclassified = _period_unclassified(p)
    caps = _dict(p.get("capabilities"))
    agg.components_available = caps.get("tokenComponents") is True
    agg.has_components = any(k in p for k in ("cacheReadTokens", "cacheWriteTokens", "outputTokens"))
    _add_map(agg.models, p.get("models"), int, canonical_model=True)
    _add_map(agg.model_costs, p.get("modelCosts"), float, canonical_model=True)
    _add_map(agg.model_cache_reads, p.get("modelCacheReads"), int, canonical_model=True)
    _add_map(agg.model_cache_writes, p.get("modelCacheWrites"), int, canonical_model=True)
    _add_map(agg.model_outputs, p.get("modelOutputs"), int, canonical_model=True)
    _add_map(agg.model_unclassified, p.get("modelUnclassifiedTokens"), int, canonical_model=True)
    _add_map(agg.model_unpriced, p.get("modelUnpricedTokens"), int, canonical_model=True)
    _add_map(agg.clients, p.get("clients"), int)
    _add_map(agg.client_costs, p.get("clientCosts"), float)
    _add_map(agg.client_cache_reads, p.get("clientCacheReads"), int)
    _add_map(agg.client_cache_writes, p.get("clientCacheWrites"), int)
    _add_map(agg.client_outputs, p.get("clientOutputs"), int)
    _add_map(agg.client_unclassified, p.get("clientUnclassifiedTokens"), int)
    _add_map(agg.client_unpriced, p.get("clientUnpricedTokens"), int)
    _add_nested(agg.client_models, p.get("clientModels"), int)
    _add_nested(agg.client_model_costs, p.get("clientModelCosts"), float)
    return agg


def _agg_from_row(row: Mapping[str, Any] | None) -> _Agg:
    """history.daily 单行 -> 与 periods 同构（fixedPeriodRanges.js:624-712 口径）。"""
    r = _dict(row)
    agg = _Agg()
    agg.tokens = max(0, int(_num(r.get("tokens"))))
    agg.cost = _num(r.get("cost"))
    agg.unpriced = max(0, int(_num(r.get("unpricedTokens"))))
    agg.cache_read = max(0, int(_num(r.get("cacheReadTokens"))))
    agg.cache_write = max(0, int(_num(r.get("cacheWriteTokens"))))
    agg.output = max(0, int(_num(r.get("outputTokens"))))
    agg.unclassified = _unclassified_for_value(r)
    agg.components_available = r.get("tokenComponentsAvailable") is True
    agg.has_components = any(k in r for k in ("cacheReadTokens", "cacheWriteTokens", "outputTokens"))
    for raw_client, value in _dict(r.get("perClient")).items():
        entry = _dict(value)
        client = _canon_client(raw_client)
        if not client:
            continue
        tokens = max(0, int(_num(entry.get("tokens"))))
        agg.clients[client] = agg.clients.get(client, 0) + tokens
        agg.client_costs[client] = agg.client_costs.get(client, 0.0) + _num(entry.get("cost"))
        agg.client_cache_reads[client] = agg.client_cache_reads.get(client, 0) + max(0, int(_num(entry.get("cacheReadTokens"))))
        agg.client_cache_writes[client] = agg.client_cache_writes.get(client, 0) + max(0, int(_num(entry.get("cacheWriteTokens"))))
        agg.client_outputs[client] = agg.client_outputs.get(client, 0) + max(0, int(_num(entry.get("outputTokens"))))
        agg.client_unclassified[client] = agg.client_unclassified.get(client, 0) + _unclassified_for_value(entry)
        agg.client_unpriced[client] = agg.client_unpriced.get(client, 0) + max(0, int(_num(entry.get("unpricedTokens"))))
    for raw_model, value in _dict(r.get("perModel")).items():
        entry = _dict(value)
        model = _canon_model(raw_model)
        if not model:
            continue
        tokens = max(0, int(_num(entry.get("tokens"))))
        agg.models[model] = agg.models.get(model, 0) + tokens
        agg.model_costs[model] = agg.model_costs.get(model, 0.0) + _num(entry.get("cost"))
        agg.model_cache_reads[model] = agg.model_cache_reads.get(model, 0) + max(0, int(_num(entry.get("cacheReadTokens"))))
        agg.model_cache_writes[model] = agg.model_cache_writes.get(model, 0) + max(0, int(_num(entry.get("cacheWriteTokens"))))
        agg.model_outputs[model] = agg.model_outputs.get(model, 0) + max(0, int(_num(entry.get("outputTokens"))))
        agg.model_unclassified[model] = agg.model_unclassified.get(model, 0) + _unclassified_for_value(entry)
        agg.model_unpriced[model] = agg.model_unpriced.get(model, 0) + max(0, int(_num(entry.get("unpricedTokens"))))
    # 单日行没有 client×model 明细；只有一个模型时可确定归属（tm_source._daily_row_to_period 同口径），
    # 否则工具抽屉没有模型子行。
    if len(agg.models) == 1:
        only = next(iter(agg.models))
        for client, tokens in agg.clients.items():
            if tokens <= 0:
                continue
            agg.client_models.setdefault(client, {})[only] = tokens
            agg.client_model_costs.setdefault(client, {})[only] = agg.client_costs.get(client, 0.0)
    return agg


def _add_agg(dst: _Agg, src: _Agg) -> _Agg:
    dst.tokens += src.tokens
    dst.cost += src.cost
    dst.unpriced += src.unpriced
    dst.cache_read += src.cache_read
    dst.cache_write += src.cache_write
    dst.output += src.output
    dst.unclassified += src.unclassified
    dst.components_available = dst.components_available and src.components_available
    dst.has_components = dst.has_components or src.has_components
    for target, source, cast in (
        (dst.models, src.models, int),
        (dst.model_costs, src.model_costs, float),
        (dst.model_cache_reads, src.model_cache_reads, int),
        (dst.model_cache_writes, src.model_cache_writes, int),
        (dst.model_outputs, src.model_outputs, int),
        (dst.model_unclassified, src.model_unclassified, int),
        (dst.model_unpriced, src.model_unpriced, int),
        (dst.clients, src.clients, int),
        (dst.client_costs, src.client_costs, float),
        (dst.client_cache_reads, src.client_cache_reads, int),
        (dst.client_cache_writes, src.client_cache_writes, int),
        (dst.client_outputs, src.client_outputs, int),
        (dst.client_unclassified, src.client_unclassified, int),
        (dst.client_unpriced, src.client_unpriced, int),
    ):
        for key, value in source.items():
            target[key] = target.get(key, 0) + cast(value)
    for target, source in ((dst.client_models, src.client_models), (dst.client_model_costs, src.client_model_costs)):
        for client, models in source.items():
            bucket = target.setdefault(client, {})
            for model, value in models.items():
                bucket[model] = bucket.get(model, 0) + value
    return dst


# ---------------------------------------------------------------------------
# 解析一次（DetailStore 缓存）
# ---------------------------------------------------------------------------
@dataclass
class _Device:
    id: str
    raw: dict
    name: str
    hostname: str
    platform: str
    os_name: str
    os_version: str
    kind: str
    updated_at: datetime | None
    stale: bool
    timezone: str
    today_window: dict
    month_window: dict
    periods: dict[str, _Agg] = field(default_factory=dict)
    today_present: bool = False
    month_present: bool = False
    all_time_present: bool = False
    native_sessions: dict[str, dict] = field(default_factory=dict)
    native_projects: dict[str, dict] = field(default_factory=dict)
    projects_omitted: dict[str, int] = field(default_factory=dict)
    session_details_omitted: dict[str, int] = field(default_factory=dict)
    projects_enabled: bool = True
    all_time_projects_incomplete: bool = False
    day_aggs: dict[str, _Agg] = field(default_factory=dict)
    day_messages: dict[str, int] = field(default_factory=dict)
    day_active_ms: dict[str, int] = field(default_factory=dict)
    day_recorded: set[str] = field(default_factory=set)
    pages: dict[str, dict[str, list[tuple[str, dict]]]] = field(default_factory=dict)
    providers: list[dict] = field(default_factory=list)
    first_date: str | None = None
    last_date: str | None = None
    history_summary: dict = field(default_factory=dict)

    @property
    def has_history(self) -> bool:
        return bool(self.day_aggs)

    def day_state(self, now: datetime) -> tuple[str, str]:
        """(current day key, snapshot day key)，fixedPeriodRanges.js:437-450。"""
        window = _dict(self.today_window)
        key = _normalize_date(window.get("key"))
        ends = parse_iso(window.get("endsAt"))
        if key and ends is not None:
            if now < ends:
                return key, key
            return _local_day_in_zone(now, self.timezone).isoformat(), key
        # 老文件没有 periodWindows：退回本机日期（tm_source 的宽容做法）。
        today = now.astimezone().date().isoformat()
        return today, today

    def period_expired(self, key: str, now: datetime) -> bool:
        """dashboardModel.js:59-69。endsAt 优先，否则用户更新日期跨天/跨月即过期。"""
        window = _dict(self.today_window if key == "today" else self.month_window)
        ends = parse_iso(window.get("endsAt"))
        if ends is not None:
            return now >= ends
        if self.updated_at is not None:
            updated = _utc_day(self.updated_at)
            current = _utc_day(now)
            if key == "today":
                return updated != current
            return (updated.year, updated.month) != (current.year, current.month)
        return False


@dataclass
class _ParsedHub:
    raw: dict | None
    version: int
    saved_at: datetime | None
    devices: list[_Device]
    providers_seen: list[str]
    observed_at: datetime | None


def _parse_hub(raw: Mapping[str, Any] | None) -> _ParsedHub:
    data = _dict(raw)
    devices: list[_Device] = []
    providers_seen: list[str] = []
    observed_at: datetime | None = None
    fixed_all = _dict(data.get("fixedRanges"))
    for device_id, device_raw in _dict(data.get("devices")).items():
        if not isinstance(device_raw, dict):
            continue
        dev = _parse_device(str(device_id), device_raw, _dict(fixed_all.get(device_id)))
        devices.append(dev)
        for provider in dev.providers:
            key = str(provider.get("provider") or "").strip().lower()
            if key and key not in providers_seen:
                providers_seen.append(key)
        if dev.updated_at is not None and (observed_at is None or dev.updated_at > observed_at):
            observed_at = dev.updated_at
    return _ParsedHub(
        raw=dict(raw) if isinstance(raw, Mapping) else None,
        version=int(_num(data.get("version"))),
        saved_at=parse_iso(data.get("savedAt")),
        devices=devices,
        providers_seen=providers_seen,
        observed_at=observed_at,
    )


def _parse_device(device_id: str, raw: dict, fixed: Mapping[str, Any] | None = None) -> _Device:
    windows = _dict(raw.get("periodWindows"))
    dev = _Device(
        id=device_id,
        raw=raw,
        name=str(raw.get("displayName") or device_id or raw.get("hostname") or "device"),
        hostname=str(raw.get("hostname") or ""),
        platform=str(raw.get("platform") or ""),
        os_name=str(raw.get("osName") or ""),
        os_version=str(raw.get("osVersion") or ""),
        kind=(str(raw.get("deviceKind") or "computer")
              if str(raw.get("deviceKind") or "computer") in _DEVICE_KINDS else "computer"),
        updated_at=parse_iso(raw.get("updatedAt")),
        stale=raw.get("stale") is True,
        timezone=str(windows.get("timeZone") or ""),
        today_window=_dict(windows.get("today")),
        month_window=_dict(windows.get("month")),
        projects_enabled=raw.get("projectsEnabled") is not False,
        all_time_projects_incomplete=bool(raw.get("allTimeProjectsIncomplete")),
        projects_omitted={str(k): int(_num(v)) for k, v in _dict(raw.get("periodProjectsOmitted")).items()},
        session_details_omitted={str(k): int(_num(v)) for k, v in _dict(raw.get("sessionDetailsOmitted")).items()},
        history_summary=_dict(_dict(raw.get("history")).get("summary")),
    )
    periods_raw = _dict(raw.get("periods"))
    for key, present_attr in (("today", "today_present"), ("month", "month_present"), ("allTime", "all_time_present")):
        period = periods_raw.get(key)
        if isinstance(period, dict):
            setattr(dev, present_attr, True)
            dev.periods[key] = _agg_from_period(period)
            if isinstance(period.get("sessions"), dict):
                dev.native_sessions[key] = period["sessions"]
            if isinstance(period.get("projects"), dict):
                dev.native_projects[key] = period["projects"]

    # history.daily：单日行
    history = _dict(raw.get("history"))
    for row in _list(history.get("daily")):
        if not isinstance(row, dict):
            continue
        day_key = _normalize_date(row.get("date"))
        if not day_key:
            continue
        day = _agg_from_row(row)
        if day_key in dev.day_aggs:
            _add_agg(dev.day_aggs[day_key], day)
        else:
            dev.day_aggs[day_key] = day
        dev.day_messages[day_key] = dev.day_messages.get(day_key, 0) + int(_num(row.get("messages")))
        dev.day_active_ms[day_key] = dev.day_active_ms.get(day_key, 0) + int(_num(row.get("activeTimeMs")))
        dev.day_recorded.add(day_key)

    # fixedRanges：逐日 totals 优先于 history.daily（tm_source.build_snapshot 同口径）
    fixed = _dict(fixed)
    if fixed:
        ranges = _dict(fixed.get("ranges"))
        for day_key, entry in ranges.items():
            key = _normalize_date(day_key)
            if not key or not isinstance(entry, dict):
                continue
            totals = entry.get("totals")
            if isinstance(totals, dict):
                dev.day_aggs[key] = _agg_from_period(totals)
                dev.day_recorded.add(key)
        pages = _list(fixed.get("pages"))
        for page in pages:
            for row in _list(page):
                if not isinstance(row, list) or len(row) < 4:
                    continue
                key = _normalize_date(row[0])
                kind = str(row[1] or "")
                row_key = str(row[2] or "")
                payload = row[3] if isinstance(row[3], dict) else None
                if not key or kind not in ("sessions", "projects") or payload is None:
                    continue
                dev.pages.setdefault(key, {}).setdefault(kind, []).append((row_key, payload))

    dev.providers = [p for p in _list(_dict(raw.get("limits")).get("providers")) if isinstance(p, dict)]
    dates = sorted(dev.day_aggs)
    dev.first_date = dates[0] if dates else None
    dev.last_date = dates[-1] if dates else None
    return dev


# ---------------------------------------------------------------------------
# 会话 / 项目内部聚合
# ---------------------------------------------------------------------------
@dataclass
class _SessionAgg:
    key: str
    client: str
    session_id: str
    tokens: int = 0
    cost: float = 0.0
    unpriced: int = 0
    messages: int = 0
    first_seen: datetime | None = None
    last_used: datetime | None = None
    started_at: datetime | None = None
    title: str = ""
    project: str = ""
    latest_model: str = ""
    models: dict[str, int] = field(default_factory=dict)
    device_id: str = ""


def _add_session_payload(dst: _SessionAgg, payload: Mapping[str, Any], *, device_id: str) -> None:
    p = _dict(payload)
    dst.tokens += max(0, int(_num(p.get("totalTokens"))))
    dst.cost += _num(p.get("costUsd"))
    dst.unpriced += max(0, int(_num(p.get("unpricedTokens"))))
    dst.messages += max(0, int(_num(p.get("messageCount"))))
    for model, tokens in _dict(p.get("models")).items():
        name = _canon_model(model)
        if name:
            dst.models[name] = dst.models.get(name, 0) + max(0, int(_num(tokens)))
    used = parse_iso(p.get("lastUsedAt"))
    started = parse_iso(p.get("startedAt"))
    if used is not None and (dst.last_used is None or used >= dst.last_used):
        dst.last_used = used
        dst.title = str(p.get("title") or "").strip()
        dst.project = str(p.get("projectLabel") or "").strip()
        dst.latest_model = _canon_model(p.get("latestModel") or "")
    if started is not None and (dst.started_at is None or started < dst.started_at):
        dst.started_at = started
    if dst.client == "":
        dst.client = _canon_client(p.get("client"))
    if dst.session_id == "":
        dst.session_id = str(p.get("sessionId") or "").strip()
    dst.device_id = device_id


def _session_from_payload(key: str, payload: Mapping[str, Any], device_id: str) -> _SessionAgg:
    raw_client = str(_dict(payload).get("client") or key.split(":", 1)[0])
    client = _canon_client(raw_client)
    session_id = str(_dict(payload).get("sessionId") or "").strip()
    if not session_id and ":" in key:
        session_id = key.split(":", 1)[1]
    agg = _SessionAgg(key=key, client=client, session_id=session_id, device_id=device_id)
    _add_session_payload(agg, payload, device_id=device_id)
    return agg


def _merge_session_agg(target: _SessionAgg, source: _SessionAgg) -> _SessionAgg:
    """同名 session 合并（TM mergeSession 口径）：计数相加，起止取最早 / 最近。"""
    target.tokens += source.tokens
    target.cost += source.cost
    target.unpriced += source.unpriced
    target.messages += source.messages
    for model, tokens in source.models.items():
        target.models[model] = target.models.get(model, 0) + tokens
    if source.started_at is not None and (
            target.started_at is None or source.started_at < target.started_at):
        target.started_at = source.started_at
    newer = source.last_used is not None and (
        target.last_used is None or source.last_used > target.last_used)
    if newer:
        target.last_used = source.last_used
        target.title = source.title
        target.project = source.project
        target.latest_model = source.latest_model
        if source.device_id:
            target.device_id = source.device_id
    else:
        if not target.title and source.title:
            target.title = source.title
        if not target.project and source.project:
            target.project = source.project
        if not target.latest_model and source.latest_model:
            target.latest_model = source.latest_model
        if not target.device_id and source.device_id:
            target.device_id = source.device_id
    if not target.client and source.client:
        target.client = source.client
    if not target.session_id and source.session_id:
        target.session_id = source.session_id
    return target


@dataclass
class _ProjectAgg:
    key: str
    name: str
    tokens: int = 0
    cost: float = 0.0
    unpriced: int = 0
    clients: dict[str, int] = field(default_factory=dict)
    models: dict[str, int] = field(default_factory=dict)

    def add(self, payload: Mapping[str, Any]) -> None:
        p = _dict(payload)
        label = str(p.get("label") or "").strip()
        if label:
            self.name = _project_label(self.name, label)
        self.tokens += max(0, int(_num(p.get("tokens"))))
        self.cost += _num(p.get("costUsd"))
        self.unpriced += max(0, int(_num(p.get("unpricedTokens"))))
        for client, tokens in _dict(p.get("clients")).items():
            name = _canon_client(client)
            if name:
                self.clients[name] = self.clients.get(name, 0) + max(0, int(_num(tokens)))
        for model, tokens in _dict(p.get("models")).items():
            name = _canon_model(model)
            if name:
                self.models[name] = self.models.get(name, 0) + max(0, int(_num(tokens)))


def _project_from_payload(key: str, payload: Mapping[str, Any]) -> _ProjectAgg:
    label = str(_dict(payload).get("label") or key or "").strip()
    agg = _ProjectAgg(key=_project_key(label or key), name=label or key)
    agg.add(payload)
    return agg


# ---------------------------------------------------------------------------
# 对外数据类
# ---------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class TokenParts:
    """Token Anatomy（dashboardModel.js:749-804）与归因展开卡（toolDetails.js:60-68）。"""

    total: int = 0
    cache_read: int = 0          # 输入（缓存命中）
    cache_write: int = 0         # 缓存写入（Anatomy 单独一段）
    cache_miss: int = 0          # 输入（缓存未命中），不含 cache_write / unclassified
    output: int = 0
    unclassified: int = 0
    input_cache_hit: int = 0     # 展开卡“输入（缓存命中）”，= min(classified, cache_read)
    input_cache_miss: int = 0    # 展开卡“输入（缓存未命中）”，cache_write 并入这里
    input_hit_pct: float = 0.0
    input_miss_pct: float = 0.0
    cache_hit_rate: float | None = None   # cache_read / (cache_read + cache_write + cache_miss)


def _token_parts(total: int, read: int, write: int, output: int, unclassified: int) -> TokenParts:
    total = max(0, int(total))
    read, write = max(0, int(read)), max(0, int(write))
    output, unclassified = max(0, int(output)), max(0, int(unclassified))
    classified = max(0, total - unclassified)
    row_read = min(classified, read)
    row_output = min(max(0, classified - row_read), output)
    row_miss = max(0, classified - row_read - row_output)   # tokenComponentBreakdown 把 cacheWrite 并入
    hit_pct, miss_pct = tm_format.token_input_percentages(row_read, row_miss)
    miss = max(0, total - unclassified - read - write - output)
    denominator = read + write + miss
    return TokenParts(
        total=total,
        cache_read=read,
        cache_write=write,
        cache_miss=miss,
        output=output,
        unclassified=unclassified,
        input_cache_hit=row_read,
        input_cache_miss=row_miss,
        input_hit_pct=hit_pct,
        input_miss_pct=miss_pct,
        cache_hit_rate=(max(0.0, min(1.0, read / denominator)) if denominator > 0 else None),
    )


def _parts_from_agg(agg: _Agg) -> TokenParts:
    return _token_parts(agg.tokens, agg.cache_read, agg.cache_write, agg.output, agg.unclassified)


@dataclass(frozen=True, slots=True)
class PeriodInfo:
    key: str
    label: str
    start: str | None
    end: str | None
    days: int
    native: bool
    source: str                  # periods | history | mixed | none
    accounting: str              # ready | partial | unavailable
    notes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ModelRow:
    name: str
    tokens: int
    cost: float
    share: float
    rel_width: float
    unpriced_tokens: int
    parts: TokenParts


@dataclass(frozen=True, slots=True)
class ModelSection:
    status: str
    complete: bool
    reason: str
    rows: tuple[ModelRow, ...]
    total_tokens: int
    total_cost: float
    total_unpriced_tokens: int
    parts: TokenParts
    unattributed_tokens: int
    unattributed_cost: float
    max_tokens: int


@dataclass(frozen=True, slots=True)
class ToolModelRow:
    name: str
    tokens: int
    cost: float
    share: float


@dataclass(frozen=True, slots=True)
class ToolRow:
    key: str
    name: str
    tokens: int
    cost: float
    share: float
    rel_width: float
    unpriced_tokens: int
    parts: TokenParts
    models: tuple[ToolModelRow, ...]


@dataclass(frozen=True, slots=True)
class ToolSection:
    status: str
    complete: bool
    reason: str
    rows: tuple[ToolRow, ...]
    total_tokens: int
    total_cost: float
    total_unpriced_tokens: int
    parts: TokenParts
    unattributed_tokens: int
    unattributed_cost: float
    max_tokens: int


@dataclass(frozen=True, slots=True)
class ProjectRow:
    key: str
    name: str
    tokens: int
    cost: float
    share: float
    rel_width: float
    unpriced_tokens: int
    clients: tuple[tuple[str, str, int, float], ...]   # (key, label, tokens, share)
    models: tuple[tuple[str, int, float], ...]          # (model, tokens, share)


@dataclass(frozen=True, slots=True)
class ProjectSection:
    status: str
    complete: bool
    reason: str
    rows: tuple[ProjectRow, ...]
    total_tokens: int
    total_cost: float
    total_unpriced_tokens: int
    max_tokens: int
    unattributed_tokens: int
    unattributed_cost: float


@dataclass(frozen=True, slots=True)
class SessionRow:
    key: str
    session_id: str
    client: str
    client_label: str
    name: str
    title: str
    project: str
    model: str
    model_label: str
    models: tuple[tuple[str, int], ...]
    tokens: int
    cost: float
    unpriced_tokens: int
    messages: int
    last_used_at: datetime | None
    started_at: datetime | None
    device_id: str
    device_name: str


@dataclass(frozen=True, slots=True)
class SessionSection:
    status: str
    complete: bool
    reason: str
    rows: tuple[SessionRow, ...]
    total_tokens: int
    total_cost: float
    session_count: int


@dataclass(frozen=True, slots=True)
class DeviceTool:
    key: str
    label: str
    tokens: int
    share: float          # 占该设备本周期 tokens


@dataclass(frozen=True, slots=True)
class DeviceRow:
    id: str
    name: str
    hostname: str
    kind: str
    platform: str
    os_name: str
    os_version: str
    platform_label: str
    updated_at: datetime | None
    stale: bool
    online: bool
    is_local: bool
    tokens: int | None
    cost: float | None
    unpriced_tokens: int
    share: float | None
    session_count: int | None
    status: str                 # ready | zero | expired | missing | partial
    top_tools: tuple[DeviceTool, ...]


@dataclass(frozen=True, slots=True)
class DeviceSection:
    status: str
    complete: bool
    reason: str
    rows: tuple[DeviceRow, ...]
    total_tokens: int
    total_cost: float
    shares_valid: bool


@dataclass(frozen=True, slots=True)
class QuotaWindow:
    kind: str
    label: str                    # 原始 label
    display_label: str            # TM formatQuotaWindowLabel 的结果
    metric: str
    is_credits: bool
    show_meter: bool
    remaining_percent: float | None
    used_percent: float | None
    fill_percent: float
    pace_remaining_percent: float | None
    elapsed_percent: float | None
    remaining: float | None
    currency: str
    credits_text: str
    resets_at: datetime | None
    window_minutes: float | None
    reset_description: str
    detail: str
    value: str
    plan_status: str
    low: bool
    exhausted: bool
    untouched: bool


@dataclass(frozen=True, slots=True)
class BalanceInfo:
    amount: float | None
    currency: str
    display: str
    today_spend: float | None
    week_spend: float | None
    month_spend: float | None
    all_time_spend: float | None
    tracking_since: datetime | None


@dataclass(frozen=True, slots=True)
class QuotaAccount:
    key: str
    provider_id: str
    name: str
    plan: str
    account_name: str
    ok: bool
    stale: bool
    updated_at: datetime | None
    lowest_remaining: float
    windows: tuple[QuotaWindow, ...]
    reset_credits_count: int
    reset_credits_next_expiry: datetime | None
    reset_credits_expirations: tuple[datetime, ...]
    balance: BalanceInfo | None


@dataclass(frozen=True, slots=True)
class QuotaSection:
    status: str
    complete: bool
    reason: str
    accounts: tuple[QuotaAccount, ...]
    updated_at: datetime | None


@dataclass(frozen=True, slots=True)
class SeriesValue:
    id: str
    label: str
    tokens: int
    cost: float


@dataclass(frozen=True, slots=True)
class TrendPoint:
    date: str
    has_record: bool
    known: bool
    tokens: int
    cost: float
    unpriced_tokens: int
    messages: int
    active_ms: int
    clients: tuple[SeriesValue, ...]
    models: tuple[SeriesValue, ...]
    top_client_id: str
    top_client_label: str


@dataclass(frozen=True, slots=True)
class LedgerRow:
    date: str
    top_client_id: str
    top_client_label: str
    tokens: int
    cost: float
    unpriced_tokens: int
    messages: int
    active_ms: int
    delta_percent: float | None


@dataclass(frozen=True, slots=True)
class TrendSection:
    status: str
    complete: bool
    reason: str
    points: tuple[TrendPoint, ...]
    ledger: tuple[LedgerRow, ...]
    total_tokens: int
    total_cost: float
    known_from: str | None
    known_through: str | None


@dataclass(frozen=True, slots=True)
class AccountingSummary:
    status: str
    devices_total: int
    devices_used: int
    devices_expired: int
    devices_missing: int


@dataclass(frozen=True, slots=True)
class DetailData:
    period: str
    period_info: PeriodInfo
    models: ModelSection
    quota: QuotaSection
    tools: ToolSection
    projects: ProjectSection
    sessions: SessionSection
    devices: DeviceSection
    trend: TrendSection
    generated_at: datetime
    observed_at: datetime | None
    accounting: AccountingSummary
    notes: tuple[str, ...] = ()


# ---------------------------------------------------------------------------
# 单设备切片
# ---------------------------------------------------------------------------
@dataclass
class _DeviceSlice:
    device: _Device
    agg: _Agg | None
    start: str | None
    end: str | None
    source: str                       # periods | history | mixed | none
    expired: bool = False
    partial: bool = False
    sessions: dict[str, _SessionAgg] | None = None
    projects: dict[str, _ProjectAgg] | None = None
    sessions_partial: bool = False
    projects_partial: bool = False
    notes: list[str] = field(default_factory=list)


def _native_sessions(dev: _Device, key: str, tokens: int) -> tuple[dict[str, _SessionAgg] | None, bool]:
    raw = dev.native_sessions.get(key)
    if raw is None:
        return ({} if tokens == 0 else None), tokens > 0
    rows = {str(session_key): _session_from_payload(str(session_key), payload, dev.id)
            for session_key, payload in raw.items() if isinstance(payload, dict)}
    partial = tokens > 0 and not rows
    if dev.session_details_omitted.get(key, 0) > 0:
        partial = True
    return rows, partial


def _native_projects(dev: _Device, key: str, tokens: int) -> tuple[dict[str, _ProjectAgg] | None, bool]:
    if not dev.projects_enabled:
        return None, False
    if dev.projects_omitted.get(key, 0) > 0:
        return None, False
    if key == "allTime" and (dev.all_time_projects_incomplete or dev.raw.get("allTimeProjectsOmitted") is True):
        return None, False
    raw = dev.native_projects.get(key)
    if raw is None:
        return ({} if tokens == 0 else None), tokens > 0
    rows: dict[str, _ProjectAgg] = {}
    for project_key, payload in raw.items():
        if not isinstance(payload, dict):
            continue
        project = _project_from_payload(str(project_key), payload)
        if not project.key:
            continue
        if project.key in rows:
            rows[project.key].add(payload)
        else:
            rows[project.key] = project
    partial = tokens > 0 and not rows
    return rows, partial


def _slice_native(dev: _Device, period: str, now: datetime) -> _DeviceSlice:
    native_key = {"today": "today", "month": "month", "all": "allTime"}[period]
    expired = period in ("today", "month") and dev.period_expired(period, now)
    if expired:
        note = "today-window-expired" if period == "today" else "month-window-expired"
        return _DeviceSlice(dev, None, None, None, "none", expired=True,
                            notes=[f"{note}:{dev.id}"])
    agg = dev.periods.get(native_key)
    source = "periods"
    if agg is None and period == "month":
        # resolvePeriodData 的 month 回退：用 history 里本月的逐日行。
        day_key, _snapshot = dev.day_state(now)
        start = f"{day_key[:7]}-01"
        days = [d for d in dev.day_aggs if start <= d <= day_key]
        if days:
            agg = _Agg()
            for day in sorted(days):
                _add_agg(agg, dev.day_aggs[day])
            source = "history"
    if agg is None and period == "today":
        day_key, snapshot_key = dev.day_state(now)
        day = dev.day_aggs.get(day_key) or dev.day_aggs.get(snapshot_key)
        if day is not None:
            agg, source = day, "history"
    if agg is None:
        note = "no-period-data"
        return _DeviceSlice(dev, None, None, None, "none", notes=[f"{note}:{dev.id}:{period}"])
    if period == "today":
        start = end = dev.day_state(now)[1]
    elif period == "month":
        start = f"{dev.day_state(now)[0][:7]}-01"
        end = dev.day_state(now)[0]
    else:
        start, end = dev.first_date, dev.last_date
    sessions, sessions_partial = _native_sessions(dev, native_key, agg.tokens)
    projects, projects_partial = _native_projects(dev, native_key, agg.tokens)
    return _DeviceSlice(dev, agg, start, end, source,
                        sessions=sessions, projects=projects,
                        sessions_partial=sessions_partial, projects_partial=projects_partial)


def _slice_derived(dev: _Device, period: str, now: datetime) -> _DeviceSlice:
    current_key, snapshot_key = dev.day_state(now)
    start, end = _range_for(period, current_key)
    today_valid = not dev.period_expired("today", now) and snapshot_key == current_key
    live_today = dev.periods.get("today") if today_valid and dev.today_present else None

    dates = _date_range(start, end)
    agg = _Agg()
    used_any = False
    sessions: dict[str, _SessionAgg] = {}
    projects: dict[str, _ProjectAgg] = {}
    sessions_partial = False
    projects_partial = False

    for day_key in dates:
        day = dev.day_aggs.get(day_key)
        is_live = live_today is not None and day_key == snapshot_key
        if is_live and (day is None or live_today.tokens >= day.tokens):
            day = live_today
        if day is None:
            if dev.first_date and dev.first_date <= day_key and (dev.last_date is None or day_key <= dev.last_date):
                day = _Agg()   # 已知区间内的缺口按 0 计（TM dailyForRange 同口径）
            else:
                continue
        used_any = True
        _add_agg(agg, day)
        if day.tokens <= 0:
            continue

        if is_live:
            rows, partial = _native_sessions(dev, "today", day.tokens)
            for key, session in (rows or {}).items():
                if key in sessions:
                    _merge_session_agg(sessions[key], session)
                else:
                    sessions[key] = session
            sessions_partial = sessions_partial or partial
            prows, ppartial = _native_projects(dev, "today", day.tokens)
            for key, project in (prows or {}).items():
                if key in projects:
                    projects[key].tokens += project.tokens
                    projects[key].cost += project.cost
                    projects[key].unpriced += project.unpriced
                    for client, value in project.clients.items():
                        projects[key].clients[client] = projects[key].clients.get(client, 0) + value
                    for model, value in project.models.items():
                        projects[key].models[model] = projects[key].models.get(model, 0) + value
                    projects[key].name = _project_label(projects[key].name, project.name)
                else:
                    projects[key] = project
            projects_partial = projects_partial or ppartial
            continue

        day_pages = dev.pages.get(day_key, {})
        session_rows = day_pages.get("sessions") or []
        if not session_rows:
            sessions_partial = True
        for key, payload in session_rows:
            if key in sessions:
                _add_session_payload(sessions[key], payload, device_id=dev.id)
            else:
                sessions[key] = _session_from_payload(key, payload, dev.id)
        project_rows = day_pages.get("projects") or []
        if not project_rows:
            projects_partial = True
        for key, payload in project_rows:
            project = _project_from_payload(key, payload)
            if not project.key:
                continue
            if project.key in projects:
                projects[project.key].tokens += project.tokens
                projects[project.key].cost += project.cost
                projects[project.key].unpriced += project.unpriced
                for client, value in project.clients.items():
                    projects[project.key].clients[client] = projects[project.key].clients.get(client, 0) + value
                for model, value in project.models.items():
                    projects[project.key].models[model] = projects[project.key].models.get(model, 0) + value
                projects[project.key].name = _project_label(projects[project.key].name, project.name)
            else:
                projects[project.key] = project

    if not used_any:
        # 整个范围没有任何已知的逐日来源（例如设备没有历史、周期又在今天之前）。
        return _DeviceSlice(dev, None, start, end, "none", notes=[f"no-history:{dev.id}"])

    covered_through = dev.last_date or ""
    if live_today is not None and snapshot_key > covered_through:
        covered_through = snapshot_key
    partial = False
    notes: list[str] = []
    if not dev.has_history:
        partial = True
        notes.append(f"no-history:{dev.id}")
    else:
        if dev.first_date and start < dev.first_date:
            partial = True
            notes.append(f"history-starts-after-range:{dev.id}")
        if covered_through and end > covered_through:
            partial = True
            notes.append(f"history-ends-before-range:{dev.id}")
    sessions_missing = not sessions and agg.tokens > 0 and not sessions_partial
    projects_missing = not projects and agg.tokens > 0 and not projects_partial
    source = "mixed" if live_today is not None and dev.has_history else ("periods" if live_today is not None else "history")
    return _DeviceSlice(dev, agg, start, end, source, partial=partial,
                        sessions=(sessions if sessions or not sessions_missing else None),
                        projects=(projects if projects or not projects_missing else None),
                        sessions_partial=sessions_partial, projects_partial=projects_partial,
                        notes=notes)


def _device_slice(dev: _Device, period: str, now: datetime) -> _DeviceSlice:
    if period in ("today", "month", "all"):
        return _slice_native(dev, period, now)
    return _slice_derived(dev, period, now)


# ---------------------------------------------------------------------------
# 板块构造
# ---------------------------------------------------------------------------
def _models_section(agg: _Agg | None, slices: list[_DeviceSlice]) -> ModelSection:
    parts = _parts_from_agg(agg) if agg is not None else TokenParts()
    total = agg.tokens if agg is not None else 0
    total_cost = agg.cost if agg is not None else 0.0
    if agg is None:
        return ModelSection(STATUS_UNAVAILABLE, False, "no-period-data", (), 0, 0.0, 0, parts, 0, 0.0, 0)
    rows: list[ModelRow] = []
    max_tokens = max(agg.models.values(), default=0)
    for name, tokens in agg.models.items():
        if tokens <= 0:
            continue
        cost = agg.model_costs.get(name, 0.0)
        rows.append(ModelRow(
            name=name,
            tokens=tokens,
            cost=cost,
            share=(tokens / total) if total > 0 else 0.0,
            rel_width=(tokens / max_tokens) if max_tokens > 0 else 0.0,
            unpriced_tokens=agg.model_unpriced.get(name, 0),
            parts=_token_parts(tokens, agg.model_cache_reads.get(name, 0), agg.model_cache_writes.get(name, 0),
                               agg.model_outputs.get(name, 0), agg.model_unclassified.get(name, 0)),
        ))
    rows.sort(key=lambda row: (-row.tokens, row.name))
    attributed = sum(row.tokens for row in rows)
    attributed_cost = sum(row.cost for row in rows)
    unattributed = max(0, total - attributed)
    unattributed_cost = max(0.0, round(total_cost - attributed_cost, 6))
    if not rows:
        if total > 0:
            return ModelSection(STATUS_UNSUPPORTED, False, "model-detail-missing", (), total, total_cost,
                                agg.unpriced, parts, total, total_cost, 0)
        return ModelSection(STATUS_ZERO, True, "", (), 0, 0.0, 0, parts, 0, 0.0, 0)
    complete = unattributed == 0
    return ModelSection(STATUS_READY, complete, "" if complete else "model-remainder", tuple(rows),
                        total, total_cost, agg.unpriced, parts, unattributed, unattributed_cost, max_tokens)


def _tools_section(agg: _Agg | None) -> ToolSection:
    parts = _parts_from_agg(agg) if agg is not None else TokenParts()
    total = agg.tokens if agg is not None else 0
    total_cost = agg.cost if agg is not None else 0.0
    if agg is None:
        return ToolSection(STATUS_UNAVAILABLE, False, "no-period-data", (), 0, 0.0, 0, parts, 0, 0.0, 0)
    rows: list[ToolRow] = []
    max_tokens = max(agg.clients.values(), default=0)
    for key, tokens in agg.clients.items():
        if tokens <= 0:
            continue
        models_raw = agg.client_models.get(key, {})
        model_rows = [
            ToolModelRow(name=name, tokens=value,
                         cost=agg.client_model_costs.get(key, {}).get(name, 0.0),
                         share=(value / tokens) if tokens > 0 else 0.0)
            for name, value in models_raw.items() if value > 0
        ]
        model_rows.sort(key=lambda row: (-row.tokens, row.name))
        rows.append(ToolRow(
            key=key,
            name=client_label(key),
            tokens=tokens,
            cost=agg.client_costs.get(key, 0.0),
            share=(tokens / total) if total > 0 else 0.0,
            rel_width=(tokens / max_tokens) if max_tokens > 0 else 0.0,
            unpriced_tokens=agg.client_unpriced.get(key, 0),
            parts=_token_parts(tokens, agg.client_cache_reads.get(key, 0), agg.client_cache_writes.get(key, 0),
                               agg.client_outputs.get(key, 0), agg.client_unclassified.get(key, 0)),
            models=tuple(model_rows),
        ))
    rows.sort(key=lambda row: (-row.tokens, row.name))
    attributed = sum(row.tokens for row in rows)
    attributed_cost = sum(row.cost for row in rows)
    unattributed = max(0, total - attributed)
    unattributed_cost = max(0.0, round(total_cost - attributed_cost, 6))
    if not rows:
        if total > 0:
            return ToolSection(STATUS_UNSUPPORTED, False, "tool-detail-missing", (), total, total_cost,
                               agg.unpriced, parts, total, total_cost, 0)
        return ToolSection(STATUS_ZERO, True, "", (), 0, 0.0, 0, parts, 0, 0.0, 0)
    complete = unattributed == 0
    return ToolSection(STATUS_READY, complete, "" if complete else "tool-remainder", tuple(rows),
                       total, total_cost, agg.unpriced, parts, unattributed, unattributed_cost, max_tokens)


def _merge_projects(slices: list[_DeviceSlice]) -> tuple[dict[str, _ProjectAgg] | None, bool]:
    available = False
    partial = False
    out: dict[str, _ProjectAgg] = {}
    for slice_ in slices:
        if slice_.projects is None:
            if slice_.agg is not None and slice_.agg.tokens > 0:
                partial = True
            continue
        available = True
        partial = partial or slice_.projects_partial
        for key, project in slice_.projects.items():
            if key in out:
                target = out[key]
                target.tokens += project.tokens
                target.cost += project.cost
                target.unpriced += project.unpriced
                target.name = _project_label(target.name, project.name)
                for client, value in project.clients.items():
                    target.clients[client] = target.clients.get(client, 0) + value
                for model, value in project.models.items():
                    target.models[model] = target.models.get(model, 0) + value
            else:
                out[key] = _ProjectAgg(key=project.key, name=project.name, tokens=project.tokens,
                                       cost=project.cost, unpriced=project.unpriced,
                                       clients=dict(project.clients), models=dict(project.models))
    return (out if available else None), partial


def _projects_section(slices: list[_DeviceSlice], agg: _Agg | None) -> ProjectSection:
    if agg is None:
        return ProjectSection(STATUS_UNAVAILABLE, False, "no-period-data", (), 0, 0.0, 0, 0, 0, 0.0)
    projects, partial = _merge_projects(slices)
    if projects is None:
        if agg.tokens > 0:
            return ProjectSection(STATUS_UNSUPPORTED, False, "project-detail-missing", (), agg.tokens,
                                  agg.cost, agg.unpriced, 0, agg.tokens, agg.cost)
        return ProjectSection(STATUS_ZERO, True, "", (), 0, 0.0, 0, 0, 0, 0.0)
    rows: list[ProjectRow] = []
    max_tokens = max((project.tokens for project in projects.values()), default=0)
    attributed_total = sum(max(0, project.tokens) for project in projects.values())
    denominator = attributed_total if attributed_total > 0 else 1
    for project in projects.values():
        if project.tokens <= 0 and project.cost <= 0:
            continue
        clients = sorted(project.clients.items(), key=lambda item: (-item[1], client_label(item[0])))
        models = sorted(project.models.items(), key=lambda item: (-item[1], item[0]))
        rows.append(ProjectRow(
            key=project.key,
            name=project.name,
            tokens=project.tokens,
            cost=project.cost,
            share=project.tokens / denominator,   # dashboardModel.js:1613-1614：项目行之间分摊
            rel_width=(project.tokens / max_tokens) if max_tokens > 0 else 0.0,
            unpriced_tokens=project.unpriced,
            clients=tuple((key, client_label(key), value,
                           (value / project.tokens) if project.tokens > 0 else 0.0)
                          for key, value in clients),
            models=tuple((name, value, (value / project.tokens) if project.tokens > 0 else 0.0)
                         for name, value in models),
        ))
    rows.sort(key=lambda row: (-row.tokens, -row.cost, row.name))
    attributed = sum(row.tokens for row in rows)
    attributed_cost = sum(row.cost for row in rows)
    unattributed = max(0, agg.tokens - attributed)
    unattributed_cost = max(0.0, round(agg.cost - attributed_cost, 6))
    if not rows:
        if agg.tokens > 0:
            return ProjectSection(STATUS_UNSUPPORTED, False, "project-detail-missing", (), agg.tokens,
                                  agg.cost, agg.unpriced, 0, agg.tokens, agg.cost)
        return ProjectSection(STATUS_ZERO, True, "", (), 0, 0.0, 0, 0, 0, 0.0)
    complete = not partial
    return ProjectSection(STATUS_READY, complete, "" if complete else "project-detail-partial",
                          tuple(rows), agg.tokens, agg.cost, agg.unpriced, max_tokens,
                          unattributed, unattributed_cost)


def _merge_sessions(slices: list[_DeviceSlice]) -> tuple[dict[str, _SessionAgg] | None, bool]:
    available = False
    partial = False
    out: dict[str, _SessionAgg] = {}
    for slice_ in slices:
        if slice_.sessions is None:
            if slice_.agg is not None and slice_.agg.tokens > 0:
                partial = True
            continue
        available = True
        partial = partial or slice_.sessions_partial
        for key, session in slice_.sessions.items():
            existing = out.get(key)
            if existing is None:
                out[key] = session
            else:
                _merge_session_agg(existing, session)
    return (out if available else None), partial


def _session_model_label(latest_model: str, models: Mapping[str, int]) -> str:
    names = sorted(name for name, value in models.items() if value > 0)
    if latest_model:
        others = sum(1 for name in names if name != latest_model)
        return f"{latest_model} +{others}" if others else latest_model
    if not names:
        return ""
    return names[0] if len(names) == 1 else f"{len(names)} models"


def _session_display_title(title: str, client: str, project: str, session_id: str) -> str:
    clean = str(title or "").strip()
    if client == "omp":
        clean = re.sub(r"^[\uE000-\uF8FF\U000F0000-\U000FFFFD\U00100000-\U0010FFFD] (?=[A-Z0-9]{1,6}: \S)",
                       "", clean)
    return clean or project or session_id


def _sessions_section(slices: list[_DeviceSlice], agg: _Agg | None, period: str) -> SessionSection:
    if agg is None:
        return SessionSection(STATUS_UNAVAILABLE, False, "no-period-data", (), 0, 0.0, 0)
    sessions, partial = _merge_sessions(slices)
    if sessions is None:
        if agg.tokens > 0:
            return SessionSection(STATUS_UNSUPPORTED, False, "session-detail-missing", (), agg.tokens, agg.cost, 0)
        return SessionSection(STATUS_ZERO, True, "", (), 0, 0.0, 0)
    rows: list[SessionRow] = []
    for session in sessions.values():
        if session.tokens <= 0 and session.cost <= 0:
            continue
        models = dict(session.models)
        if not models and session.latest_model:
            models[session.latest_model] = session.tokens
        model_label = _session_model_label(session.latest_model, models)
        display_title = _session_display_title(session.title, session.client, session.project, session.session_id)
        rows.append(SessionRow(
            key=session.key,
            session_id=session.session_id,
            client=session.client,
            client_label=client_label(session.client),
            name=display_title,
            title=str(session.title or ""),
            project=session.project,
            model=session.latest_model,
            model_label=model_label,
            models=tuple(sorted(models.items(), key=lambda item: (-item[1], item[0]))),
            tokens=session.tokens,
            cost=session.cost,
            unpriced_tokens=session.unpriced,
            messages=session.messages,
            last_used_at=session.last_used,
            started_at=session.started_at,
            device_id=session.device_id,
            device_name=next((s.device.name for s in slices if s.device.id == session.device_id), session.device_id),
        ))
    rows.sort(key=lambda row: (
        0 if row.last_used_at is not None else 1,
        -(row.last_used_at.timestamp() if row.last_used_at is not None else 0.0),
        -row.tokens,
        row.name,
    ))
    if not rows:
        if agg.tokens > 0:
            reason = "all-time-sessions-unavailable" if period == "all" else "session-detail-missing"
            return SessionSection(STATUS_UNSUPPORTED, False, reason, (), agg.tokens, agg.cost, 0)
        return SessionSection(STATUS_ZERO, True, "", (), 0, 0.0, 0)
    complete = not partial
    return SessionSection(STATUS_READY, complete, "" if complete else "session-detail-partial",
                          tuple(rows), agg.tokens, agg.cost, len(rows))


def _platform_label(dev: _Device) -> str:
    """deviceBreakdown.js:59-68。"""
    platform = dev.platform.lower().split("-")[0]
    label = dev.platform
    if platform == "darwin":
        label = "macOS"
    elif platform == "win32":
        label = "Windows"
    elif platform == "linux":
        label = "Linux"
    name = dev.os_name.strip() or label
    return " ".join(part for part in (name, dev.os_version.strip()) if part)


def _devices_section(slices: list[_DeviceSlice], agg: _Agg | None) -> DeviceSection:
    if not slices:
        return DeviceSection(STATUS_UNSUPPORTED, False, "no-devices", (), 0, 0.0, False)
    total = agg.tokens if agg is not None else 0
    shares_valid = all(slice_.agg is not None and not slice_.partial and not slice_.expired for slice_ in slices)
    rows: list[DeviceRow] = []
    any_tokens = False
    any_known = False
    for slice_ in slices:
        dev = slice_.device
        tokens = slice_.agg.tokens if slice_.agg is not None and not slice_.expired else None
        cost = slice_.agg.cost if slice_.agg is not None and not slice_.expired else None
        if tokens is not None:
            any_tokens = any_tokens or tokens > 0
            any_known = True
        status = "ready"
        if slice_.expired:
            status = "expired"
        elif slice_.agg is None:
            status = "missing"
        elif slice_.partial:
            status = "partial"
        elif tokens == 0:
            status = "zero"
        session_count = len(slice_.sessions) if slice_.sessions is not None else None
        top = []
        if slice_.agg is not None and slice_.agg.tokens > 0:
            ranked = sorted(slice_.agg.clients.items(), key=lambda item: (-item[1], client_label(item[0])))[:3]
            top = [DeviceTool(key=key, label=client_label(key), tokens=value,
                              share=(value / slice_.agg.tokens) if slice_.agg.tokens > 0 else 0.0)
                   for key, value in ranked if value > 0]
        rows.append(DeviceRow(
            id=dev.id,
            name=dev.name,
            hostname=dev.hostname,
            kind=dev.kind,
            platform=dev.platform,
            os_name=dev.os_name,
            os_version=dev.os_version,
            platform_label=_platform_label(dev),
            updated_at=dev.updated_at,
            stale=dev.stale,
            online=not dev.stale,
            is_local=(dev.raw.get("isLocal") is True or
                      (bool(_LOCAL_HOSTNAME) and _LOCAL_HOSTNAME in (dev.hostname.lower(), dev.id.lower()))),
            tokens=tokens,
            cost=cost,
            unpriced_tokens=(slice_.agg.unpriced if slice_.agg is not None and not slice_.expired else 0),
            share=((tokens / total) if (shares_valid and total > 0 and tokens is not None) else None),
            session_count=session_count,
            status=status,
            top_tools=tuple(top),
        ))
    rows.sort(key=lambda row: (-(row.tokens if row.tokens is not None else -1), row.name))
    if not any_known:
        return DeviceSection(STATUS_UNAVAILABLE, False, "no-device-period-data", tuple(rows), 0, 0.0, False)
    if not any_tokens:
        if all(row.tokens == 0 for row in rows):
            return DeviceSection(STATUS_ZERO, shares_valid, "", tuple(rows), 0, 0.0, shares_valid)
        return DeviceSection(STATUS_READY, False, "device-detail-partial", tuple(rows), 0, 0.0, shares_valid)
    complete = all(row.status in ("ready", "zero") for row in rows) and shares_valid
    return DeviceSection(STATUS_READY, complete, "" if complete else "device-detail-partial",
                         tuple(rows), total, agg.cost if agg is not None else 0.0, shares_valid)


# ---------------------------------------------------------------------------
# 额度
# ---------------------------------------------------------------------------
def _window_remaining_percent(provider: Mapping[str, Any], window: Mapping[str, Any]) -> float | None:
    if window.get("metric") == "credits":
        used = _opt_num(window.get("usedPercent"))
        if used is not None:
            return _clamp_percent(100 - used)
        remaining = _opt_num(window.get("remainingPercent"))
        if remaining is not None:
            return _clamp_percent(remaining)
        amount = _opt_num(window.get("remaining"))
        if amount is None:
            amount = _opt_num(_dict(provider.get("balance")).get("amount"))
        if amount is None or amount <= 0:
            return 0.0 if amount is not None else None
        spend = _opt_num(_dict(provider.get("balance")).get("monthSpend")) or 0.0
        return _clamp_percent(amount / (amount + max(0.0, spend)) * 100)
    if window.get("showMeter") is False:
        return None
    remaining = _opt_num(window.get("remainingPercent"))
    if remaining is not None:
        return _clamp_percent(remaining)
    used = _opt_num(window.get("usedPercent"))
    return None if used is None else _clamp_percent(100 - used)


def _quota_display_label(provider_id: str, window: Mapping[str, Any], windows: list[Mapping[str, Any]]) -> str:
    """dashboard.js:1732-1755。"""
    label = str(window.get("label") or "").strip()
    kind = str(window.get("kind") or "").strip().lower()
    if provider_id == "antigravity":
        return re.sub(r"\bweekly$", "Weekly", label, flags=re.IGNORECASE)
    if provider_id == "zai" and kind == "daily" and label:
        return label
    if kind == "billing":
        if provider_id == "cursor" and label == "Included usage":
            return "Monthly"
        if label:
            return label
    period = _KIND_LABELS.get(kind)
    if not period:
        return label
    generic = {"", "session", "5-hour", "5h", "daily", "weekly", "monthly", "billing", period.lower()}
    named = label.lower() not in generic
    shares_period = any(other is not window and str(other.get("kind") or "").strip().lower() == kind
                        for other in windows)
    return f"{label} {period}" if named and shares_period else period


def _quota_window(provider: Mapping[str, Any], window: Mapping[str, Any], windows: list[Mapping[str, Any]],
                  now: datetime) -> QuotaWindow:
    kind = str(window.get("kind") or "").strip().lower()
    metric = str(window.get("metric") or "")
    credits = metric == "credits"
    remaining = _window_remaining_percent(provider, window)
    show_meter = window.get("showMeter") is not False and remaining is not None
    used = None if remaining is None else 100 - remaining
    amount = _opt_num(window.get("remaining"))
    if credits and amount is None:
        amount = _opt_num(_dict(provider.get("balance")).get("amount"))
    currency = str(window.get("currency") or _dict(provider.get("balance")).get("currency") or "").strip().upper()
    minutes = _opt_num(window.get("windowMinutes"))
    resets_at = parse_iso(window.get("resetsAt"))
    pace = None
    if show_meter and not credits and str(window.get("boundaryKind") or "reset") == "reset":
        pace = tm_format.window_pace_remaining_percent(minutes, resets_at, now)
    fill = (remaining if remaining is not None else 0.0)
    return QuotaWindow(
        kind=kind,
        label=str(window.get("label") or "").strip(),
        display_label=_quota_display_label(str(provider.get("provider") or "").strip().lower(), window, windows),
        metric=metric,
        is_credits=credits,
        show_meter=show_meter,
        remaining_percent=remaining,
        used_percent=used,
        fill_percent=max(0.0, min(100.0, fill)),
        pace_remaining_percent=pace,
        elapsed_percent=(None if pace is None else max(0.0, min(100.0, 100 - pace))),
        remaining=amount,
        currency=currency,
        credits_text=(tm_format.format_money(amount, currency) if credits else ""),
        resets_at=resets_at,
        window_minutes=minutes,
        reset_description=str(window.get("resetDescription") or ""),
        detail=str(window.get("detail") or ""),
        value=str(window.get("value") or ""),
        plan_status=str(window.get("planStatus") or ""),
        low=(remaining is not None and 0 < remaining < 20),
        exhausted=(remaining is not None and remaining <= 0),
        untouched=(remaining is not None and remaining >= 99.5 and not credits),
    )


def _balance_info(provider: Mapping[str, Any]) -> BalanceInfo | None:
    balance = _dict(provider.get("balance"))
    if not balance:
        return None
    amount = _opt_num(balance.get("amount"))
    currency = str(balance.get("currency") or "").strip().upper()
    return BalanceInfo(
        amount=amount,
        currency=currency,
        display=tm_format.format_money(amount, currency) if amount is not None else "",
        today_spend=_opt_num(balance.get("todaySpend")),
        week_spend=_opt_num(balance.get("weekSpend")),
        month_spend=_opt_num(balance.get("monthSpend")),
        all_time_spend=_opt_num(balance.get("allTimeSpend")),
        tracking_since=parse_iso(balance.get("trackingSince")),
    )


def _pick_provider_record(devices: list[_Device], provider_id: str) -> tuple[dict | None, bool]:
    """跨设备选读数：status=ok 最新；否则非 notConfigured 最新且有可显示内容。"""
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    ok_best, ok_ts = None, epoch
    other_best, other_ts = None, epoch
    for dev in devices:
        for provider in dev.providers:
            if str(provider.get("provider") or "").strip().lower() != provider_id:
                continue
            status = provider.get("status")
            timestamp = parse_iso(provider.get("updatedAt")) or epoch
            if status == "ok":
                if ok_best is None or timestamp > ok_ts:
                    ok_best, ok_ts = provider, timestamp
            elif status != "notConfigured":
                # 不可用但保留最后读数的记录才值得显示；纯失败记录不能遮住更旧的可读记录。
                if not (_list(provider.get("windows")) or _dict(provider.get("balance"))):
                    continue
                if other_best is None or timestamp >= other_ts:
                    other_best, other_ts = provider, timestamp
    if ok_best is not None:
        return ok_best, True
    if other_best is not None:
        return other_best, False
    return None, False


def _quota_section(devices: list[_Device], providers_seen: list[str], now: datetime) -> QuotaSection:
    if not devices or not any(dev.providers for dev in devices):
        return QuotaSection(STATUS_UNSUPPORTED, False, "no-limit-providers", (), None)
    order = list(tm_source.PROVIDERS.keys())
    for key in providers_seen:
        if key not in order:
            order.append(key)
    accounts: list[QuotaAccount] = []
    updated_at: datetime | None = None
    for provider_id in order:
        provider, is_ok = _pick_provider_record(devices, provider_id)
        if provider is None:
            if provider_id in tm_source.PROVIDERS:
                accounts.append(QuotaAccount(
                    key=provider_id, provider_id=provider_id, name=provider_display_name(provider_id),
                    plan="", account_name="", ok=False, stale=False, updated_at=None,
                    lowest_remaining=100.0, windows=(), reset_credits_count=0,
                    reset_credits_next_expiry=None, reset_credits_expirations=(), balance=None,
                ))
            continue
        windows_raw = [window for window in _list(provider.get("windows")) if isinstance(window, dict)]
        windows = [_quota_window(provider, window, windows_raw, now) for window in windows_raw]
        windows = [window for window in windows
                   if window.remaining_percent is not None or window.value or window.detail
                   or window.plan_status == "expired"
                   or (window.is_credits and (window.remaining is not None or window.detail))]
        windows.sort(key=lambda window: (0 if provider_id == "antigravity" else _WINDOW_RANK.get(window.kind, 10)))
        balance_info = _balance_info(provider)
        if not windows and balance_info is None:
            # 有记录但没有可显示读数：默认四家保留占位（屏幕显示 --），其余跳过。
            if provider_id in tm_source.PROVIDERS:
                accounts.append(QuotaAccount(
                    key=provider_id, provider_id=provider_id, name=provider_display_name(provider_id),
                    plan="", account_name="", ok=False, stale=bool(provider.get("stale")),
                    updated_at=parse_iso(provider.get("updatedAt")), lowest_remaining=100.0,
                    windows=(), reset_credits_count=0, reset_credits_next_expiry=None,
                    reset_credits_expirations=(), balance=None,
                ))
            continue
        lowest = min((window.remaining_percent for window in windows if window.remaining_percent is not None), default=100.0)
        plan = str(provider.get("planLabel") or provider.get("plan") or "").strip()
        if not plan:
            legacy = str(provider.get("accountLabel") or "").strip()
            plan = "" if "@" in legacy else legacy
        credits_raw = _dict(provider.get("resetCredits"))
        expirations = tuple(moment for moment in (parse_iso(value) for value in _list(credits_raw.get("expirations"))) if moment)
        account = QuotaAccount(
            key=provider_id,
            provider_id=provider_id,
            name=provider_display_name(provider_id),
            plan=plan,
            account_name=str(provider.get("accountName") or "").strip(),
            ok=bool(windows) or balance_info is not None,
            stale=bool(provider.get("stale")) or not is_ok,
            updated_at=parse_iso(provider.get("updatedAt")),
            lowest_remaining=lowest,
            windows=tuple(windows),
            reset_credits_count=max(0, int(_num(credits_raw.get("availableCount")))),
            reset_credits_next_expiry=parse_iso(credits_raw.get("nextExpiresAt")),
            reset_credits_expirations=expirations,
            balance=balance_info,
        )
        accounts.append(account)
        if account.updated_at is not None and (updated_at is None or account.updated_at > updated_at):
            updated_at = account.updated_at
    if not accounts:
        return QuotaSection(STATUS_UNSUPPORTED, False, "no-limit-providers", (), None)
    accounts.sort(key=lambda account: (account.lowest_remaining, order.index(account.provider_id)))
    complete = all(account.ok or account.stale for account in accounts) and all(
        account.windows or account.balance is not None for account in accounts)
    return QuotaSection(STATUS_READY, complete, "" if complete else "quota-incomplete",
                        tuple(accounts), updated_at)


# ---------------------------------------------------------------------------
# 趋势
# ---------------------------------------------------------------------------
def _trend_section(slices: list[_DeviceSlice], agg: _Agg | None, period: str, now: datetime,
                   start: str | None, end: str | None) -> TrendSection:
    dated = [slice_ for slice_ in slices if slice_.agg is not None and slice_.start and slice_.end]
    if period == "all":
        starts = [slice_.start for slice_ in dated if slice_.start]
        ends = [slice_.end for slice_ in dated if slice_.end]
        start = min(starts) if starts else start
        end = max(ends) if ends else end
    if not start or not end:
        if agg is not None and agg.tokens == 0:
            return TrendSection(STATUS_ZERO, True, "", (), (), 0, 0.0, None, None)
        return TrendSection(STATUS_UNSUPPORTED, False, "no-history", (), (), 0, 0.0, None, None)
    dates = _date_range(start, end)
    if not dates:
        return TrendSection(STATUS_UNSUPPORTED, False, "no-history", (), (), 0, 0.0, None, None)

    history_slices = [slice_ for slice_ in dated if slice_.device.has_history]
    known_from = min((slice_.device.first_date for slice_ in history_slices if slice_.device.first_date), default=None)
    covered = []
    for slice_ in history_slices:
        through = slice_.device.last_date or ""
        today_valid = not slice_.device.period_expired("today", now)
        snapshot_key = slice_.device.day_state(now)[1]
        if today_valid and snapshot_key > through:
            through = snapshot_key
        if through:
            covered.append(through)
    known_through = max(covered) if covered else None

    points: list[TrendPoint] = []
    any_record = False
    for day_key in dates:
        day_agg = _Agg()
        recorded = False
        clients: dict[str, tuple[int, float]] = {}
        models: dict[str, tuple[int, float]] = {}
        for slice_ in dated:
            if not slice_.start or not slice_.end or not (slice_.start <= day_key <= slice_.end):
                continue
            dev = slice_.device
            today_valid = not dev.period_expired("today", now)
            snapshot_key = dev.day_state(now)[1]
            is_live = today_valid and day_key == snapshot_key and dev.today_present
            day = dev.day_aggs.get(day_key)
            if is_live and (day is None or (dev.periods.get("today").tokens if dev.periods.get("today") else 0) >= day.tokens):
                day = dev.periods.get("today")
            if day is None:
                continue
            if day.tokens > 0 or dev.day_aggs.get(day_key) is not None:
                recorded = True
            _add_agg(day_agg, day)
            for client, tokens in day.clients.items():
                old_tokens, old_cost = clients.get(client, (0, 0.0))
                clients[client] = (old_tokens + tokens, old_cost + day.client_costs.get(client, 0.0))
            for model, tokens in day.models.items():
                old_tokens, old_cost = models.get(model, (0, 0.0))
                models[model] = (old_tokens + tokens, old_cost + day.model_costs.get(model, 0.0))
        any_record = any_record or recorded
        if history_slices:
            known = bool(known_from and known_through and known_from <= day_key <= known_through)
        else:
            known = recorded
        client_rows = tuple(SeriesValue(key, client_label(key), tokens, cost)
                            for key, (tokens, cost) in sorted(clients.items(),
                                                              key=lambda item: (-item[1][0], client_label(item[0])))
                            if tokens > 0 or cost > 0)
        model_rows = tuple(SeriesValue(key, key, tokens, cost)
                           for key, (tokens, cost) in sorted(models.items(), key=lambda item: (-item[1][0], item[0]))
                           if tokens > 0 or cost > 0)
        top = client_rows[0] if client_rows else None
        points.append(TrendPoint(
            date=day_key,
            has_record=recorded,
            known=bool(known),
            tokens=day_agg.tokens,
            cost=day_agg.cost,
            unpriced_tokens=day_agg.unpriced,
            messages=sum(slice_.device.day_messages.get(day_key, 0) for slice_ in dated
                         if slice_.start and slice_.end and slice_.start <= day_key <= slice_.end),
            active_ms=sum(slice_.device.day_active_ms.get(day_key, 0) for slice_ in dated
                          if slice_.start and slice_.end and slice_.start <= day_key <= slice_.end),
            clients=client_rows,
            models=model_rows,
            top_client_id=top.id if top else "",
            top_client_label=top.label if top else "",
        ))

    recorded_points = [point for point in points if point.has_record]
    if not any_record:
        if agg is not None and agg.tokens == 0:
            return TrendSection(STATUS_ZERO, True, "", tuple(points), (), 0, 0.0, known_from, known_through)
        return TrendSection(STATUS_UNSUPPORTED, False, "no-history", (), (), 0, 0.0, known_from, known_through)

    ledger: list[LedgerRow] = []
    descending = list(reversed(recorded_points))
    for index, point in enumerate(descending):
        older = descending[index + 1] if index + 1 < len(descending) else None
        delta = None
        if older is not None and _date_add(point.date, -1) == older.date and older.tokens > 0:
            delta = (point.tokens - older.tokens) / older.tokens * 100
        ledger.append(LedgerRow(
            date=point.date,
            top_client_id=point.top_client_id,
            top_client_label=point.top_client_label,
            tokens=point.tokens,
            cost=point.cost,
            unpriced_tokens=point.unpriced_tokens,
            messages=point.messages,
            active_ms=point.active_ms,
            delta_percent=delta,
        ))
    total = sum(point.tokens for point in points)
    total_cost = sum(point.cost for point in points)
    accounted = agg is not None and total >= agg.tokens
    complete = (accounted and all(slice_.agg is not None and not slice_.partial for slice_ in slices)
                and all(point.known for point in points) and bool(points))
    if agg is not None and total == 0 and agg.tokens == 0:
        return TrendSection(STATUS_ZERO, complete, "", tuple(points), tuple(ledger),
                            0, 0.0, known_from, known_through)
    return TrendSection(STATUS_READY, complete, "" if complete else "trend-partial",
                        tuple(points), tuple(ledger), total, total_cost, known_from, known_through)


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def _normalize_period(period: str) -> str:
    key = str(period or "").strip()
    key = _PERIOD_ALIASES.get(key.lower(), key)
    if key not in PERIODS:
        raise ValueError(f"unknown period: {period!r}")
    return key


def _build_detail(parsed: _ParsedHub, period: str, now: datetime | None = None) -> DetailData:
    period = _normalize_period(period)
    current = _aware(now)
    slices = [_device_slice(dev, period, current) for dev in parsed.devices]

    merged = _Agg()
    for slice_ in slices:
        if slice_.agg is not None:
            _add_agg(merged, slice_.agg)
    has_any = any(slice_.agg is not None for slice_ in slices)

    starts = [slice_.start for slice_ in slices if slice_.agg is not None and slice_.start]
    ends = [slice_.end for slice_ in slices if slice_.agg is not None and slice_.end]
    start = min(starts) if starts else None
    end = max(ends) if ends else None
    days = len(_date_range(start, end)) if start and end else 0

    notes: list[str] = []
    for slice_ in slices:
        notes.extend(slice_.notes)
    used = sum(1 for slice_ in slices if slice_.agg is not None)
    expired = sum(1 for slice_ in slices if slice_.expired)
    missing = len(slices) - used - expired
    partial = any(slice_.partial for slice_ in slices)
    if used == 0:
        accounting_status = STATUS_UNAVAILABLE
    elif partial or expired or missing or not has_any:
        accounting_status = "partial"
    else:
        accounting_status = STATUS_READY
    native_periods = period in ("today", "month", "all")
    native_used = all(slice_.source == "periods" for slice_ in slices if slice_.agg is not None) and native_periods
    source = "none"
    if used:
        sources = {slice_.source for slice_ in slices if slice_.agg is not None}
        source = "periods" if sources == {"periods"} else ("history" if sources == {"history"} else "mixed")

    period_info = PeriodInfo(
        key=period,
        label=PERIOD_LABELS[period],
        start=start,
        end=end,
        days=days,
        native=native_used,
        source=source,
        accounting=accounting_status,
        notes=tuple(notes),
    )

    models = _models_section(merged if has_any else None, slices)
    tools = _tools_section(merged if has_any else None)
    projects = _projects_section(slices, merged if has_any else None)
    sessions = _sessions_section(slices, merged if has_any else None, period)
    devices = _devices_section(slices, merged if has_any else None)
    trend = _trend_section(slices, merged if has_any else None, period, current, start, end)
    quota = _quota_section(parsed.devices, parsed.providers_seen, current)

    for section in (models, tools, projects, sessions, devices, trend):
        if section.reason:
            notes.append(section.reason)
    if source == "none":
        notes.append(f"no-period-data:{period}")

    deduped_notes = tuple(dict.fromkeys(notes))
    return DetailData(
        period=period,
        period_info=period_info,
        models=models,
        quota=quota,
        tools=tools,
        projects=projects,
        sessions=sessions,
        devices=devices,
        trend=trend,
        generated_at=current,
        observed_at=parsed.observed_at,
        accounting=AccountingSummary(
            status=accounting_status,
            devices_total=len(slices),
            devices_used=used,
            devices_expired=expired,
            devices_missing=missing,
        ),
        notes=deduped_notes,
    )


class DetailStore:
    """按 raw 对象身份缓存解析结果；切周期不重新解析文件。"""

    __slots__ = ("_lock", "_raw", "_parsed")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._raw: dict | None = None
        self._parsed: _ParsedHub | None = None

    def parse(self, raw: Mapping[str, Any] | None) -> _ParsedHub:
        with self._lock:
            if raw is not self._raw or self._parsed is None:
                self._parsed = _parse_hub(raw)
                self._raw = raw if isinstance(raw, dict) else None
            return self._parsed

    def build(self, raw: Mapping[str, Any] | None, period: str, now: datetime | None = None) -> DetailData:
        return _build_detail(self.parse(raw), period, now)

    def clear(self) -> None:
        with self._lock:
            self._raw = None
            self._parsed = None


_DEFAULT_STORE = DetailStore()


def build_detail(raw: Mapping[str, Any] | None, period: str, now: datetime | None = None) -> DetailData:
    """入口：hub-devices.json 内容 + 周期 -> DetailData（不可变）。"""
    return _DEFAULT_STORE.build(raw, period, now)


def clear_cache() -> None:
    _DEFAULT_STORE.clear()


__all__ = [
    "PERIODS",
    "PERIOD_LABELS",
    "STATUS_READY",
    "STATUS_ZERO",
    "STATUS_UNSUPPORTED",
    "STATUS_UNAVAILABLE",
    "TokenParts",
    "PeriodInfo",
    "ModelRow",
    "ModelSection",
    "ToolModelRow",
    "ToolRow",
    "ToolSection",
    "ProjectRow",
    "ProjectSection",
    "SessionRow",
    "SessionSection",
    "DeviceTool",
    "DeviceRow",
    "DeviceSection",
    "QuotaWindow",
    "BalanceInfo",
    "QuotaAccount",
    "QuotaSection",
    "SeriesValue",
    "TrendPoint",
    "LedgerRow",
    "TrendSection",
    "AccountingSummary",
    "DetailData",
    "DetailStore",
    "build_detail",
    "clear_cache",
]
