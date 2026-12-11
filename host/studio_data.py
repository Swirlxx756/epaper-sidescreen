#!/usr/bin/env python3
"""可视化布局工作室 V3 — 统一原子数据中心、0ms Hub 缓存与非阻塞富天气引擎（不依赖界面库）。

提供：
1. 6 大数据分类 (`DATA_CATEGORIES`) 与统一解析结果 (`ResolvedField`)
2. 0ms mtime/size 键控 `hub-devices.json` 内存缓存 + 单调数据版本号 (`data_generation`)
3. 深度 `hub-devices.json` 遥测提取：`harnesses`（含多窗口与配速盈亏）、
   `cache_stats`（Prompt Cache 命中率与节省估算）、`roi`（订阅回本倍率）、`devices_split`（多机算力）、
   `sessions_summary`（会话与 Swarm 子代理）、`streak`（连续编码天数）
4. 纯标准库 / ctypes 本机遥测 (`pc_stats`: CPU / RAM / 磁盘，5s 缓存)
5. 非阻塞 Open-Meteo 富天气拉取与 10 分钟线程安全内存缓存（含离线高拟真示例兜底）
6. 全量原子指标解析 (`resolve_field`)、目录列举 (`list_data_fields`) 与上下文增强 (`enrich_studio_context`)
"""
from __future__ import annotations

import calendar
import ctypes
import json
import logging
import math
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import coerce
import dashboard_v2
import model_alias
import tm_source
import todo_page
import weather as weather_mod

log = logging.getLogger("epaper_host.studio_data")

# ---------------------------------------------------------------------------
# 1. 公共分类与解析结构
# ---------------------------------------------------------------------------
DATA_CATEGORIES: tuple[tuple[str, str], ...] = (
    ("weather", "天气与降雨预测"),
    ("quota", "各家额度明细"),
    ("tokens", "Token 与模型"),
    ("todo", "待办与目标"),
    ("system", "时间与硬件"),
    ("custom", "自定义与倒数日"),
)


@dataclass
class ResolvedField:
    field_id: str
    label: str
    value: str
    sub: str = ""
    pct: float | None = None
    is_alert: bool = False
    unit: str = ""
    series: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------
# 2. 通用数值工具与缓存状态
# ---------------------------------------------------------------------------
RICH_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
RICH_WEATHER_CACHE_TTL_S = 600.0
PC_STATS_CACHE_TTL_S = 5.0
USER_AGENT = "epaper-sidescreen-host"

_WEATHER_LOCK = threading.Lock()
_WEATHER_CACHE: dict[tuple[float, float], tuple[float, dict[str, Any]]] = {}
_CLOCK = time.monotonic

# 0ms mtime/size 键控 Hub 缓存 & 单调版本号
_HUB_LOCK = threading.Lock()
_HUB_CACHE: dict[str, dict[str, Any]] = {}
_GEN_LOCK = threading.Lock()
_GEN_COUNTER = 1
_GEN_LAST_SIG: tuple[Any, ...] | None = None
_GEN_LAST_VAL = 1

# 5s 本机遥测缓存
_PC_LOCK = threading.Lock()
_PC_STATS_AT = -1e9
_PC_STATS_VAL: dict[str, Any] | None = None
_PC_PREV_CPU_TIMES: tuple[int, int, int] | None = None

_PRECIP_CODES: frozenset[int] = frozenset({
    51, 53, 55, 56, 57,
    61, 63, 65, 66, 67,
    71, 73, 75, 77,
    80, 81, 82, 85, 86,
    95, 96, 99,
})

_WMO_CN: dict[int, str] = {
    0: "晴朗",
    1: "晴间多云",
    2: "多云",
    3: "阴天",
    45: "有雾",
    48: "冻雾",
    51: "小毛雨",
    53: "毛毛雨",
    55: "浓毛雨",
    56: "冻毛雨",
    57: "强冻雨",
    61: "小雨",
    63: "中雨",
    65: "大雨",
    66: "冻雨",
    67: "强冻雨",
    71: "小雪",
    73: "中雪",
    75: "大雪",
    77: "雪粒",
    80: "小阵雨",
    81: "阵雨",
    82: "暴雨",
    85: "小阵雪",
    86: "大阵雪",
    95: "雷阵雨",
    96: "雷暴冰雹",
    99: "强雷暴",
}

_WEEKDAYS_CN = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
_WEEKDAYS_EN = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")
_WIND_DIRS_CN = ("北风", "东北风", "东风", "东南风", "南风", "西南风", "西风", "西北风")

_PROVIDER_ALIASES: dict[str, str] = {
    "antigrav": "antigravity",
    "agy": "antigravity",
    "ag": "antigravity",
    "ds": "deepseek",
    "glm": "zai",
    "oc": "opencode",
    "wb": "workbuddy",
}

_HARNESS_DISPLAY: dict[str, str] = {
    "claude": "Claude",
    "codex": "Codex",
    "opencode": "OpenCode",
    "antigravity": "Antigravity",
    "deepseek": "DeepSeek",
    "zai": "GLM",
    "workbuddy": "WorkBuddy",
    "zcode": "ZCode",
    "gemini": "Gemini",
    "dsh": "DSH",
    "cursor": "Cursor",
    "copilot": "Copilot",
    "kimi": "Kimi",
    "minimax": "MiniMax",
}

_HARNESS_ORDER: tuple[str, ...] = (
    "claude",
    "codex",
    "antigravity",
    "opencode",
    "deepseek",
    "zai",
    "workbuddy",
    "zcode",
    "gemini",
)

_CURRENCY_SYM: dict[str, str] = {"CNY": "¥", "USD": "$", "EUR": "€"}
_PLAN_ABBR: dict[str, str] = {"pay-as-you-go": "PAYG"}
_STATUS_RANK: dict[str, int] = {"active": 4, "waiting": 3, "ok": 2, "missing": 1}


def _safe_float(v: Any, default: float | None = None) -> float | None:
    return coerce.as_float(v, default, booleans=False, finite=True)   # bool / None / ±inf / nan -> default


def _safe_int(v: Any, default: int | None = None) -> int | None:
    return coerce.as_int(v, default, booleans=False)


def _clamp_pct(v: float | None) -> float | None:
    if v is None or not math.isfinite(v):
        return None
    return round(max(0.0, min(100.0, float(v))), 1)


def _valid_coords(lat: Any, lon: Any) -> tuple[float, float] | None:
    la = _safe_float(lat)
    lo = _safe_float(lon)
    if la is None or lo is None:
        return None
    if not (-90.0 <= la <= 90.0 and -180.0 <= lo <= 180.0):
        return None
    return la, lo


def _cache_key(lat: float, lon: float) -> tuple[float, float]:
    return (round(float(lat), 3), round(float(lon), 3))


def _fmt_money(amount: Any, currency: Any = "CNY") -> str | None:
    val = _safe_float(amount)
    if val is None:
        return None
    cur = str(currency or "").upper()
    sym = _CURRENCY_SYM.get(cur)
    return f"{sym}{val:,.2f}" if sym else f"{val:,.2f} {cur}".strip()


def _next_gen() -> int:
    global _GEN_COUNTER
    with _GEN_LOCK:
        _GEN_COUNTER += 1
        return _GEN_COUNTER


def data_generation(ctx: dict | None) -> int:
    """返回上下文的单调数据版本号；底层数据未变时保持稳定以最大化组件贴片缓存命中。"""
    if isinstance(ctx, dict):
        g = ctx.get("_gen")
        if isinstance(g, int) and not isinstance(g, bool) and g > 0:
            return g
    with _GEN_LOCK:
        return _GEN_LAST_VAL


def clear_weather_cache() -> None:
    """清空内存天气缓存（主要用于测试或手动刷新）。"""
    with _WEATHER_LOCK:
        _WEATHER_CACHE.clear()


def clear_hub_cache() -> None:
    """清空 Hub 文件缓存（主要用于测试）。"""
    with _HUB_LOCK:
        _HUB_CACHE.clear()


def clear_pc_stats_cache() -> None:
    """清空本机硬件遥测缓存（主要用于测试）。"""
    global _PC_STATS_AT, _PC_STATS_VAL, _PC_PREV_CPU_TIMES
    with _PC_LOCK:
        _PC_STATS_AT = -1e9
        _PC_STATS_VAL = None
        _PC_PREV_CPU_TIMES = None


# ---------------------------------------------------------------------------
# 3. 0ms mtime/size 键控 Hub 缓存 & 深度遥测提取
# ---------------------------------------------------------------------------
def _canonical_harness_key(raw: Any) -> str:
    k = str(raw or "").strip().lower()
    return _PROVIDER_ALIASES.get(k, k)


def _harness_display_name(key: str) -> str:
    k = _canonical_harness_key(key)
    if k in _HARNESS_DISPLAY:
        return _HARNESS_DISPLAY[k]
    return tm_source.provider_display_name(k)


def _window_label(provider_key: str, w: dict[str, Any]) -> str:
    kind = str(w.get("kind") or "").strip().lower()
    raw_lbl = str(w.get("label") or "").strip()
    low = raw_lbl.lower()
    if provider_key == "antigravity":
        if "argon" in low:
            return "Argon"
        if "claude" in low or "gpt" in low:
            return "C/G 5h" if kind == "session" else "C/G Wk"
        if "gemini" in low:
            return "Gem 5h" if kind == "session" else "Gem Wk"
    if kind == "session":
        return "5h" if not raw_lbl else raw_lbl
    if kind == "weekly":
        return "Week" if not raw_lbl else re.sub(r"\s*weekly\s*$", "", raw_lbl, flags=re.IGNORECASE).strip() or "Week"
    if kind in ("billing", "monthly"):
        if not raw_lbl or low in ("monthly", "month", "billing"):
            return "Month"
        return raw_lbl
    return raw_lbl or kind or "Window"


def _default_window_minutes(w: dict[str, Any], label: str) -> float:
    wm = _safe_float(w.get("windowMinutes"))
    if wm is not None and wm > 0:
        return wm
    kind = str(w.get("kind") or "").strip().lower()
    low = label.lower()
    if kind == "session" or "5h" in low:
        return 300.0
    if kind == "weekly" or "wk" in low or "week" in low:
        return 10080.0
    return 43200.0


def _build_window_info(provider_key: str, w: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    used_f = _safe_float(w.get("usedPercent"))
    rem_f = _safe_float(w.get("remainingPercent"))
    if used_f is None and rem_f is None:
        return None
    if used_f is None and rem_f is not None:
        used_f = 100.0 - rem_f
    if rem_f is None and used_f is not None:
        rem_f = 100.0 - used_f
    used_pct = max(0, min(100, int(round(used_f or 0.0))))
    left_pct = max(0, min(100, int(round(rem_f if rem_f is not None else (100 - used_pct)))))

    label = _window_label(provider_key, w)
    win_min = _default_window_minutes(w, label)
    resets_at = tm_source.parse_iso(w.get("resetsAt"))
    reset_str = ""
    reset_at_hm = ""
    reset_at_str = ""
    elapsed_min = 0.0
    if resets_at is not None:
        resets_local = resets_at.astimezone(now.tzinfo)
        reset_at_hm = resets_local.strftime("%H:%M")
        rem_s = (resets_at - now).total_seconds()
        if rem_s > 0:
            reset_str = dashboard_v2.fmt_countdown(rem_s)
            if win_min <= 1440.0 or rem_s <= 24 * 3600:
                reset_at_str = f"{reset_at_hm} 重置"
            elif rem_s <= 7 * 86400:
                reset_at_str = f"{_WEEKDAYS_CN[resets_local.weekday()]} {reset_at_hm}"
            else:
                reset_at_str = f"{resets_local.strftime('%m-%d')} 重置"
            elapsed_min = max(0.0, win_min - rem_s / 60.0)
            elapsed_pct = round(max(0.0, min(100.0, elapsed_min * 100.0 / win_min)), 1)
        else:
            reset_at_str = f"{reset_at_hm} 重置"
            elapsed_pct = 100.0
            elapsed_min = win_min
    else:
        elapsed_pct = 0.0 if used_pct == 0 else min(100.0, float(used_pct))
        elapsed_min = win_min * elapsed_pct / 100.0

    pace_delta = round(float(left_pct) - (100.0 - elapsed_pct), 1)
    if pace_delta >= 5.0:
        runway_str = f"充裕 +{int(round(pace_delta))}%"
    elif pace_delta > -5.0:
        runway_str = f"均衡 {pace_delta:+.0f}%"
    else:
        if used_pct > 0 and elapsed_min >= 1.0:
            burn_per_min = used_pct / elapsed_min
            eta_min = left_pct / burn_per_min if burn_per_min > 0 else 0.0
            runway_str = f"超速 · 约 {dashboard_v2.fmt_countdown(eta_min * 60.0)} 耗尽"
        else:
            runway_str = f"超速 {int(round(pace_delta))}%"

    return {
        "label": label,
        "left_pct": left_pct,
        "used_pct": used_pct,
        "reset_str": reset_str,
        "reset_at_hm": reset_at_hm,
        "reset_at_str": reset_at_str,
        "window_elapsed_pct": elapsed_pct,
        "pace_delta_pct": pace_delta,
        "runway_str": runway_str,
    }


def _iter_sessions(period_obj: dict[str, Any]) -> list[dict[str, Any]]:
    raw = period_obj.get("sessions")
    if isinstance(raw, dict):
        return [v for v in raw.values() if isinstance(v, dict)]
    if isinstance(raw, list):
        return [v for v in raw if isinstance(v, dict)]
    return []


def calc_roi(month_cost_usd: float, sub_fee_usd: float = 20.0) -> float:
    """计算等效 API 费用相对订阅费的回本倍率（如 19.3x）。"""
    fee = _safe_float(sub_fee_usd, 20.0)
    if fee is None or fee <= 0:
        fee = 20.0
    cost = _safe_float(month_cost_usd, 0.0) or 0.0
    return round(max(0.0, cost / fee), 1)


def extract_hub_analytics(raw_hub: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """从原始 `hub-devices.json` 字典一次性提取全部 V3 深度遥测结构。"""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.astimezone()
    epoch = datetime.min.replace(tzinfo=timezone.utc)

    raw_devices = raw_hub.get("devices") if isinstance(raw_hub, dict) and isinstance(raw_hub.get("devices"), dict) else {}
    devices: list[tuple[str, dict[str, Any]]] = [
        (str(did), dev) for did, dev in raw_devices.items() if isinstance(dev, dict)
    ]

    # 1) 收集全平台 clientStatus、limits.providers、以及 today/month 消耗
    client_status_merged: dict[str, str] = {}
    best_limits: dict[str, tuple[datetime, dict[str, Any], bool]] = {}  # key -> (ts, provider_dict, is_ok)
    today_client_tok: dict[str, int] = {}
    today_client_cost: dict[str, float] = {}
    month_client_tok: dict[str, int] = {}
    month_client_cost: dict[str, float] = {}
    discovered_keys: list[str] = []
    seen_disc: set[str] = set()

    def _register_key(raw_k: Any) -> str:
        k = _canonical_harness_key(raw_k)
        if k and k not in seen_disc:
            seen_disc.add(k)
            discovered_keys.append(k)
        return k

    # 汇总吞吐、缓存、ROI、多机、会话、历史连续活跃
    cache_today = {"total": 0, "read": 0, "write": 0, "output": 0, "unclass": 0, "input": 0, "reasoning": 0}
    cache_month = {"total": 0, "read": 0, "write": 0, "output": 0, "unclass": 0, "input": 0, "reasoning": 0}
    cache_all = {"total": 0, "read": 0, "write": 0, "output": 0, "unclass": 0, "input": 0, "reasoning": 0}

    roi_today_cost = 0.0
    roi_month_cost = 0.0
    roi_alltime_cost = 0.0

    devices_split: list[dict[str, Any]] = []
    daily_tokens_all: dict[str, int] = {}

    today_sessions_all: list[dict[str, Any]] = []
    month_sessions_all: list[dict[str, Any]] = []
    today_projects_tok: dict[str, tuple[str, int]] = {}  # pid -> (label, tokens)
    month_projects_tok: dict[str, tuple[str, int]] = {}

    for did, dev in devices:
        # trackedClients / clientStatus
        cstatus = dev.get("clientStatus") if isinstance(dev.get("clientStatus"), dict) else {}
        active_cnt = 0
        for ck, st in cstatus.items():
            k = _canonical_harness_key(ck)
            st_s = str(st or "missing").strip().lower()
            if st_s == "active":
                active_cnt += 1
            if st_s in ("active", "waiting") or k in _HARNESS_ORDER:
                _register_key(k)
            prev_st = client_status_merged.get(k)
            if prev_st is None or _STATUS_RANK.get(st_s, 0) > _STATUS_RANK.get(prev_st, 0):
                client_status_merged[k] = st_s

        # limits.providers
        lim_providers = (dev.get("limits") or {}).get("providers") if isinstance(dev.get("limits"), dict) else None
        for p in (lim_providers if isinstance(lim_providers, list) else []):
            if not isinstance(p, dict):
                continue
            k = _canonical_harness_key(p.get("provider"))
            if not k:
                continue
            status = str(p.get("status") or "")
            if status != "notConfigured":
                _register_key(k)
            ts = tm_source.parse_iso(p.get("updatedAt")) or epoch
            is_ok = status == "ok"
            prev = best_limits.get(k)
            if prev is None or (is_ok and not prev[2]) or (is_ok == prev[2] and ts > prev[0]):
                best_limits[k] = (ts, p, is_ok)

        # periods
        periods = dev.get("periods") if isinstance(dev.get("periods"), dict) else {}
        p_today = periods.get("today") if isinstance(periods.get("today"), dict) else {}
        p_month = periods.get("month") if isinstance(periods.get("month"), dict) else {}
        p_all = periods.get("allTime") if isinstance(periods.get("allTime"), dict) else {}

        pw = dev.get("periodWindows") if isinstance(dev.get("periodWindows"), dict) else {}
        today_ends = tm_source.parse_iso((pw.get("today") or {}).get("endsAt") if isinstance(pw.get("today"), dict) else None)
        today_valid = (today_ends is None or today_ends > now)

        dev_today_tok = int(_safe_float(p_today.get("totalTokens"), 0.0) or 0.0) if today_valid else 0
        dev_today_cost = (_safe_float(p_today.get("costUsd"), 0.0) or 0.0) if today_valid else 0.0
        dev_month_tok = int(_safe_float(p_month.get("totalTokens"), 0.0) or 0.0)
        dev_month_cost = _safe_float(p_month.get("costUsd"), 0.0) or 0.0
        dev_all_cost = _safe_float(p_all.get("costUsd"), 0.0) or 0.0

        roi_today_cost += dev_today_cost
        roi_month_cost += dev_month_cost
        roi_alltime_cost += dev_all_cost

        upd = tm_source.parse_iso(dev.get("updatedAt"))
        upd_hm = upd.astimezone(now.tzinfo).strftime("%H:%M") if upd is not None else "--"
        devices_split.append({
            "device_id": did,
            "hostname": str(dev.get("hostname") or did),
            "kind": str(dev.get("deviceKind") or dev.get("kind") or "pc"),
            "today_tokens": dev_today_tok,
            "today_cost_usd": round(dev_today_cost, 2),
            "month_tokens": dev_month_tok,
            "month_cost_usd": round(dev_month_cost, 2),
            "active_clients_count": active_cnt,
            "updated_hm": upd_hm,
        })

        # 每客户 today / month 消耗
        if today_valid:
            for ck, tok in (p_today.get("clients") if isinstance(p_today.get("clients"), dict) else {}).items():
                k = _register_key(ck)
                today_client_tok[k] = today_client_tok.get(k, 0) + int(_safe_float(tok, 0.0) or 0.0)
            for ck, cost in (p_today.get("clientCosts") if isinstance(p_today.get("clientCosts"), dict) else {}).items():
                k = _register_key(ck)
                today_client_cost[k] = today_client_cost.get(k, 0.0) + (_safe_float(cost, 0.0) or 0.0)

        for ck, tok in (p_month.get("clients") if isinstance(p_month.get("clients"), dict) else {}).items():
            k = _register_key(ck)
            month_client_tok[k] = month_client_tok.get(k, 0) + int(_safe_float(tok, 0.0) or 0.0)
        for ck, cost in (p_month.get("clientCosts") if isinstance(p_month.get("clientCosts"), dict) else {}).items():
            k = _register_key(ck)
            month_client_cost[k] = month_client_cost.get(k, 0.0) + (_safe_float(cost, 0.0) or 0.0)

        # 缓存与 Token 构成累加
        def _acc_cache(per: dict[str, Any], dst: dict[str, int], sess_list: list[dict[str, Any]]) -> None:
            tot = int(_safe_float(per.get("totalTokens"), 0.0) or 0.0)
            cr = int(_safe_float(per.get("cacheReadTokens"), 0.0) or 0.0)
            cw = int(_safe_float(per.get("cacheWriteTokens"), 0.0) or 0.0)
            out_t = int(_safe_float(per.get("outputTokens"), 0.0) or 0.0)
            unc = int(_safe_float(per.get("unclassifiedTokens"), 0.0) or 0.0)
            inp_raw = _safe_int(per.get("inputTokens"))
            inp = inp_raw if inp_raw is not None else max(0, tot - cr - cw - out_t - unc)
            reas = _safe_int(per.get("reasoningTokens"))
            if reas is None:
                reas = sum(int(_safe_float(s.get("reasoningTokens"), 0.0) or 0.0) for s in sess_list)
            dst["total"] += tot
            dst["read"] += cr
            dst["write"] += cw
            dst["output"] += out_t
            dst["unclass"] += unc
            dst["input"] += max(0, inp)
            dst["reasoning"] += max(0, reas)

        t_sess = _iter_sessions(p_today) if today_valid else []
        m_sess = _iter_sessions(p_month)
        a_sess = _iter_sessions(p_all)
        if today_valid:
            _acc_cache(p_today, cache_today, t_sess)
            today_sessions_all.extend(t_sess)
            for pid, pinfo in (p_today.get("projects") if isinstance(p_today.get("projects"), dict) else {}).items():
                if isinstance(pinfo, dict):
                    lbl = str(pinfo.get("label") or pid)
                    tk_v = int(_safe_float(pinfo.get("tokens"), 0.0) or 0.0)
                    prev_lbl, prev_tk = today_projects_tok.get(str(pid), (lbl, 0))
                    today_projects_tok[str(pid)] = (prev_lbl or lbl, prev_tk + tk_v)
        _acc_cache(p_month, cache_month, m_sess)
        _acc_cache(p_all, cache_all, a_sess)
        month_sessions_all.extend(m_sess)
        for pid, pinfo in (p_month.get("projects") if isinstance(p_month.get("projects"), dict) else {}).items():
            if isinstance(pinfo, dict):
                lbl = str(pinfo.get("label") or pid)
                tk_v = int(_safe_float(pinfo.get("tokens"), 0.0) or 0.0)
                prev_lbl, prev_tk = month_projects_tok.get(str(pid), (lbl, 0))
                month_projects_tok[str(pid)] = (prev_lbl or lbl, prev_tk + tk_v)

        # history.daily
        hist = dev.get("history") if isinstance(dev.get("history"), dict) else {}
        for row in (hist.get("daily") if isinstance(hist.get("daily"), list) else []):
            if isinstance(row, dict) and isinstance(row.get("date"), str):
                daily_tokens_all[row["date"]] = daily_tokens_all.get(row["date"], 0) + int(_safe_float(row.get("tokens"), 0.0) or 0.0)

    # 2) 构建结构化 harnesses 字典（核心顺序在前，其余动态键按发现顺序在后）
    ordered_hkeys: list[str] = []
    for k in _HARNESS_ORDER:
        if k in seen_disc or k in best_limits:
            ordered_hkeys.append(k)
    for k in discovered_keys:
        if k not in ordered_hkeys:
            ordered_hkeys.append(k)

    harnesses: dict[str, dict[str, Any]] = {}
    for k in ordered_hkeys:
        lim_entry = best_limits.get(k)
        p_raw = lim_entry[1] if lim_entry is not None else None
        lim_ok = lim_entry[2] if lim_entry is not None else False
        windows_out: list[dict[str, Any]] = []
        bal_str: str | None = None
        today_spend_str: str | None = None
        month_spend_str: str | None = None
        alltime_spend_str: str | None = None
        plan = ""

        if isinstance(p_raw, dict):
            plan = str(p_raw.get("accountLabel") or p_raw.get("planLabel") or "").strip()
            plan = _PLAN_ABBR.get(plan.lower(), plan)
            if lim_ok:
                for w in (p_raw.get("windows") if isinstance(p_raw.get("windows"), list) else []):
                    if isinstance(w, dict):
                        wi = _build_window_info(k, w, now)
                        if wi is not None:
                            windows_out.append(wi)
                b_obj = p_raw.get("balance") if isinstance(p_raw.get("balance"), dict) else None
                if b_obj is not None:
                    cur = b_obj.get("currency") or "CNY"
                    bal_str = _fmt_money(b_obj.get("amount"), cur)
                    today_spend_str = _fmt_money(b_obj.get("todaySpend"), cur)
                    month_spend_str = _fmt_money(b_obj.get("monthSpend"), cur)
                    alltime_spend_str = _fmt_money(b_obj.get("allTimeSpend"), cur)
                if bal_str is None:
                    for w in (p_raw.get("windows") if isinstance(p_raw.get("windows"), list) else []):
                        if isinstance(w, dict) and w.get("kind") == "billing" and w.get("remaining") is not None:
                            bal_str = _fmt_money(w.get("remaining"), w.get("currency") or "CNY")
                            break

        st = client_status_merged.get(k)
        if not st or st == "missing":
            if lim_ok:
                st = "ok"
            elif not st:
                st = "missing"

        harnesses[k] = {
            "key": k,
            "name": _harness_display_name(k),
            "plan": plan,
            "status": st,
            "windows": windows_out,
            "balance": bal_str,
            "today_spend": today_spend_str,
            "month_spend": month_spend_str,
            "alltime_spend": alltime_spend_str,
            "today_tokens": today_client_tok.get(k, 0),
            "today_cost_usd": round(today_client_cost.get(k, 0.0), 2),
            "month_tokens": month_client_tok.get(k, 0),
            "month_cost_usd": round(month_client_cost.get(k, 0.0), 2),
        }

    # 4) Cache stats
    def _cache_block(src: dict[str, int]) -> dict[str, Any]:
        c_tot = src["total"]
        hit = round(src["read"] * 100.0 / c_tot, 1) if c_tot > 0 else 0.0
        return {
            "hit_pct": hit,
            "total_tokens": c_tot,
            "input_tokens": src["input"],
            "output_tokens": src["output"],
            "cache_read_tokens": src["read"],
            "cache_write_tokens": src["write"],
            "reasoning_tokens": src["reasoning"],
            # 估算 Prompt Cache 节省费用：按 ~90% 输入折扣（均价 ~$2.70 / 1M cache_read tokens）
            "saved_usd_est": round(src["read"] * 2.70 / 1_000_000.0, 2),
        }

    use_today_c = cache_today["total"] > 0
    cs = cache_today if use_today_c else cache_month
    cache_stats = {
        "scope": "today" if use_today_c else "month",
        **_cache_block(cs),
        "alltime": _cache_block(cache_all),
    }

    # 5) ROI
    first_days: list[date] = []
    for day_s in daily_tokens_all:
        try:
            first_days.append(date.fromisoformat(day_s))
        except ValueError:
            continue
    span_days = max(0, (now.date() - min(first_days)).days) if first_days else 0
    months_span = max(1.0, round(span_days / 30.44, 1)) if span_days > 0 else 1.0
    roi = {
        "today_cost_usd": round(roi_today_cost, 2),
        "month_cost_usd": round(roi_month_cost, 2),
        "alltime_cost_usd": round(roi_alltime_cost, 2),
        "default_sub_fee_usd": 20.0,
        "months_span": months_span,
        "roi_x": calc_roi(roi_month_cost, 20.0),
    }

    # 6) Devices split
    devices_split.sort(key=lambda d: (-d["today_tokens"], -d["month_tokens"], d["hostname"]))

    # 7) Sessions & Swarm
    use_today_s = len(today_sessions_all) > 0
    s_list = today_sessions_all if use_today_s else month_sessions_all
    p_map = today_projects_tok if use_today_s else month_projects_tok
    subagent_count = sum(1 for s in s_list if s.get("parentSessionId"))
    msg_count = sum(int(_safe_float(s.get("messageCount"), 0.0) or 0.0) for s in s_list)

    top_project = ""
    if p_map:
        top_project = max(p_map.values(), key=lambda kv: kv[1])[0]
    if not top_project and s_list:
        proj_counts: dict[str, int] = {}
        for s in s_list:
            pl = str(s.get("projectLabel") or "").strip()
            if pl:
                proj_counts[pl] = proj_counts.get(pl, 0) + int(_safe_float(s.get("totalTokens"), 1.0) or 1)
        if proj_counts:
            top_project = max(proj_counts.items(), key=lambda kv: kv[1])[0]

    latest_model = ""
    latest_ts = epoch
    for s in s_list:
        ts = tm_source.parse_iso(s.get("lastUsedAt")) or tm_source.parse_iso(s.get("startedAt")) or epoch
        lm = str(s.get("latestModel") or "").strip()
        if not lm and isinstance(s.get("models"), dict) and s["models"]:
            lm = max(s["models"].items(), key=lambda kv: _safe_float(kv[1], 0.0) or 0.0)[0]
        if lm and (not latest_model or ts >= latest_ts):
            latest_model = model_alias.canonical_model(lm)
            latest_ts = ts

    sessions_summary = {
        "scope": "today" if use_today_s else "month",
        "session_count": len(s_list),
        "subagent_count": subagent_count,
        "message_count": msg_count,
        "top_project": top_project or "Workspace",
        "latest_model": latest_model or "--",
    }

    # 8) Coding streak
    today_d = now.date()
    active_dates = sorted(
        date.fromisoformat(ds)
        for ds, tk in daily_tokens_all.items()
        if tk > 0 and len(ds) == 10
    )
    active_set = set(active_dates)
    last_14d_flags = [(today_d - timedelta(days=13 - i)) in active_set for i in range(14)]

    # 当前连续天数：若今天尚无记录但昨天有记录，从昨天起算不断档
    cur_streak = 0
    cursor = today_d if today_d in active_set else (today_d - timedelta(days=1))
    while cursor in active_set:
        cur_streak += 1
        cursor -= timedelta(days=1)

    best_streak = 0
    run = 0
    prev_d: date | None = None
    for d in active_dates:
        if prev_d is not None and (d - prev_d).days == 1:
            run += 1
        else:
            run = 1
        if run > best_streak:
            best_streak = run
        prev_d = d

    streak = {
        "current_streak_days": cur_streak,
        "best_streak_days": best_streak,
        "active_days_total": len(active_set),
        "last_14d_flags": last_14d_flags,
    }

    return {
        "harnesses": harnesses,
        "cache_stats": cache_stats,
        "roi": roi,
        "devices_split": devices_split,
        "sessions_summary": sessions_summary,
        "streak": streak,
    }


def sample_hub_analytics(now: datetime | None = None) -> dict[str, Any]:
    """当 `hub-devices.json` 不可用时，提供与真实多 Harness 生态一致的高拟真示例遥测。"""
    now = now or datetime.now().astimezone()
    hm = now.strftime("%H:%M")
    harnesses = {
        "claude": {
            "key": "claude",
            "name": "Claude",
            "plan": "Pro",
            "status": "active",
            "windows": [
                {"label": "5h", "left_pct": 78, "used_pct": 22, "reset_str": "2h14m", "reset_at_hm": "18:40", "reset_at_str": "18:40 重置", "window_elapsed_pct": 55.3, "pace_delta_pct": 33.3, "runway_str": "充裕 +33%"},
                {"label": "Week", "left_pct": 38, "used_pct": 62, "reset_str": "3d8h", "reset_at_hm": "17:00", "reset_at_str": "周一 17:00", "window_elapsed_pct": 52.4, "pace_delta_pct": -9.6, "runway_str": "超速 · 约 2d1h 耗尽"},
            ],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 84_200_000,
            "today_cost_usd": 11.67,
            "month_tokens": 7_360_000_000,
            "month_cost_usd": 2727.70,
        },
        "codex": {
            "key": "codex",
            "name": "Codex",
            "plan": "Plus",
            "status": "active",
            "windows": [
                {"label": "5h", "left_pct": 92, "used_pct": 8, "reset_str": "4h05m", "reset_at_hm": "20:30", "reset_at_str": "20:30 重置", "window_elapsed_pct": 18.3, "pace_delta_pct": 10.3, "runway_str": "充裕 +10%"},
                {"label": "Week", "left_pct": 45, "used_pct": 55, "reset_str": "5d2h", "reset_at_hm": "12:00", "reset_at_str": "周三 12:00", "window_elapsed_pct": 27.4, "pace_delta_pct": -27.6, "runway_str": "超速 · 约 1d13h 耗尽"},
            ],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 36_100_000,
            "today_cost_usd": 4.20,
            "month_tokens": 420_000_000,
            "month_cost_usd": 98.40,
        },
        "antigravity": {
            "key": "antigravity",
            "name": "Antigravity",
            "plan": "Pro",
            "status": "active",
            "windows": [
                {"label": "Gem 5h", "left_pct": 90, "used_pct": 10, "reset_str": "4h56m", "reset_at_hm": "19:55", "reset_at_str": "19:55 重置", "window_elapsed_pct": 1.3, "pace_delta_pct": -8.7, "runway_str": "超速 · 约 36m 耗尽"},
                {"label": "Gem Wk", "left_pct": 60, "used_pct": 40, "reset_str": "5d21h", "reset_at_hm": "08:40", "reset_at_str": "周四 08:40", "window_elapsed_pct": 16.1, "pace_delta_pct": -23.9, "runway_str": "超速 · 约 1d16h 耗尽"},
                {"label": "C/G 5h", "left_pct": 100, "used_pct": 0, "reset_str": "", "reset_at_hm": "", "reset_at_str": "", "window_elapsed_pct": 0.0, "pace_delta_pct": 0.0, "runway_str": "均衡 +0%"},
                {"label": "C/G Wk", "left_pct": 52, "used_pct": 48, "reset_str": "5d23h", "reset_at_hm": "10:38", "reset_at_str": "周四 10:38", "window_elapsed_pct": 14.9, "pace_delta_pct": -33.1, "runway_str": "超速 · 约 1d3h 耗尽"},
            ],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 27_400_000,
            "today_cost_usd": 14.77,
            "month_tokens": 680_000_000,
            "month_cost_usd": 212.50,
        },
        "opencode": {
            "key": "opencode",
            "name": "OpenCode",
            "plan": "Go",
            "status": "active",
            "windows": [
                {"label": "5h", "left_pct": 100, "used_pct": 0, "reset_str": "4h58m", "reset_at_hm": "19:58", "reset_at_str": "19:58 重置", "window_elapsed_pct": 0.7, "pace_delta_pct": 0.7, "runway_str": "均衡 +1%"},
                {"label": "Week", "left_pct": 96, "used_pct": 4, "reset_str": "2d13h", "reset_at_hm": "00:00", "reset_at_str": "周一 00:00", "window_elapsed_pct": 63.7, "pace_delta_pct": 59.7, "runway_str": "充裕 +60%"},
                {"label": "Month", "left_pct": 75, "used_pct": 25, "reset_str": "22d9h", "reset_at_hm": "20:12", "reset_at_str": "12-19 重置", "window_elapsed_pct": 25.4, "pace_delta_pct": 0.4, "runway_str": "均衡 +0%"},
            ],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 4_200_000,
            "today_cost_usd": 0.85,
            "month_tokens": 185_000_000,
            "month_cost_usd": 36.20,
        },
        "deepseek": {
            "key": "deepseek",
            "name": "DeepSeek",
            "plan": "PAYG",
            "status": "ok",
            "windows": [],
            "balance": "¥58.68",
            "today_spend": "¥4.20",
            "month_spend": "¥29.03",
            "alltime_spend": "¥37.22",
            "today_tokens": 8_500_000,
            "today_cost_usd": 0.58,
            "month_tokens": 210_000_000,
            "month_cost_usd": 4.02,
        },
        "zai": {
            "key": "zai",
            "name": "GLM",
            "plan": "API",
            "status": "ok",
            "windows": [],
            "balance": "¥12.40",
            "today_spend": "¥0.00",
            "month_spend": "¥8.60",
            "alltime_spend": "¥16.00",
            "today_tokens": 0,
            "today_cost_usd": 0.0,
            "month_tokens": 95_000_000,
            "month_cost_usd": 1.20,
        },
        "workbuddy": {
            "key": "workbuddy",
            "name": "WorkBuddy",
            "plan": "",
            "status": "active",
            "windows": [],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 0,
            "today_cost_usd": 0.0,
            "month_tokens": 45_000_000,
            "month_cost_usd": 6.40,
        },
        "zcode": {
            "key": "zcode",
            "name": "ZCode",
            "plan": "",
            "status": "active",
            "windows": [],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 0,
            "today_cost_usd": 0.0,
            "month_tokens": 1_018_000_000,
            "month_cost_usd": 124.59,
        },
        "gemini": {
            "key": "gemini",
            "name": "Gemini",
            "plan": "",
            "status": "waiting",
            "windows": [],
            "balance": None,
            "today_spend": None,
            "month_spend": None,
            "alltime_spend": None,
            "today_tokens": 0,
            "today_cost_usd": 0.0,
            "month_tokens": 28_000_000,
            "month_cost_usd": 2.10,
        },
    }
    return {
        "harnesses": harnesses,
        "cache_stats": {
            "scope": "today",
            "hit_pct": 93.4,
            "total_tokens": 61_023_160,
            "input_tokens": 3_442_661,
            "output_tokens": 454_466,
            "cache_read_tokens": 56_304_740,
            "cache_write_tokens": 821_293,
            "reasoning_tokens": 18_400,
            "saved_usd_est": 152.02,
            "alltime": {
                "hit_pct": 96.1,
                "total_tokens": 7_130_000_000,
                "input_tokens": 120_000_000,
                "output_tokens": 33_000_000,
                "cache_read_tokens": 6_850_000_000,
                "cache_write_tokens": 127_000_000,
                "reasoning_tokens": 2_100_000,
                "saved_usd_est": 18_495.0,
            },
        },
        "roi": {
            "today_cost_usd": 27.49,
            "month_cost_usd": 386.40,
            "alltime_cost_usd": 6227.02,
            "default_sub_fee_usd": 20.0,
            "months_span": 8.1,
            "roi_x": 19.3,
        },
        "devices_split": [
            {"device_id": "mechrevo", "hostname": "Mechrevo", "kind": "laptop", "today_tokens": 61_023_160, "today_cost_usd": 26.43, "month_tokens": 10_708_959_281, "month_cost_usd": 3412.59, "active_clients_count": 7, "updated_hm": hm},
            {"device_id": "y9000x-2022", "hostname": "Y9000X-2022", "kind": "laptop", "today_tokens": 897_152, "today_cost_usd": 1.06, "month_tokens": 287_304_610, "month_cost_usd": 147.00, "active_clients_count": 4, "updated_hm": hm},
        ],
        "sessions_summary": {
            "scope": "today",
            "session_count": 9,
            "subagent_count": 5,
            "message_count": 214,
            "top_project": "Plugin",
            "latest_model": "claude-opus-5-5",
        },
        "streak": {
            "current_streak_days": 14,
            "best_streak_days": 28,
            "active_days_total": 46,
            "last_14d_flags": [True, True, True, True, True, True, True, True, True, True, True, True, True, True],
        },
    }


def get_cached_hub_data(
    tm_file: str | Path | None = None,
    now: datetime | None = None,
    keep_last: bool = False,
) -> tuple[dict[str, Any] | None, tm_source.TmSnapshot | None, dict[str, Any] | None, int]:
    """0ms mtime/size 键控 Hub 文件缓存。

    返回 `(raw_hub, TmSnapshot, analytics, gen)`；文件不存在或损坏时返回 `(None, None, None, 0)`。
    文件未变更时直接命中内存缓存（零打开文件、零 JSON 解析、零 deepcopy），耗时 < 0.05ms。
    """
    path = Path(os.path.expandvars(str(tm_file))) if tm_file else tm_source.default_tm_file()
    path_str = str(path)
    try:
        st = path.stat()
    except OSError:
        return None, None, None, 0

    file_key = (st.st_mtime_ns, st.st_size)
    now_dt = now or datetime.now(timezone.utc)
    if now_dt.tzinfo is None:
        now_dt = now_dt.astimezone()
    now_min = int(now_dt.timestamp() // 60)

    with _HUB_LOCK:
        entry = _HUB_CACHE.get(path_str)
        if entry is not None and entry["key"] == file_key:
            # 文件未变：若分钟桶也没变，0 拷贝直接返回！
            if entry["analytics_min"] == now_min:
                return entry["raw"], entry["snap"], entry["analytics"], entry["gen"]
            # 分钟切换时仅重算倒计时/配速，无需重新读盘解析 JSON
            raw = entry["raw"]
            snap = tm_source.build_snapshot(raw, now_dt)
            if keep_last:
                snap = tm_source.apply_last_known_quota(snap, path)
            analytics = extract_hub_analytics(raw, now_dt)
            entry["snap"] = snap
            entry["analytics"] = analytics
            entry["analytics_min"] = now_min
            entry["gen"] = _next_gen()
            return raw, snap, analytics, entry["gen"]

    # 缓存未命中或文件已更新：单次读盘 + JSON 解析
    try:
        raw = json.loads(path.read_bytes().decode("utf-8"))
        if not isinstance(raw, dict) or not isinstance(raw.get("devices"), dict):
            raise ValueError("hub file missing 'devices' object")
    except (OSError, ValueError) as exc:
        log.debug("hub file %s unreadable: %s", path_str, exc)
        with _HUB_LOCK:
            prev = _HUB_CACHE.get(path_str)
            if prev is not None:
                return prev["raw"], prev["snap"], prev["analytics"], prev["gen"]
        return None, None, None, 0

    snap = tm_source.build_snapshot(raw, now_dt)
    if keep_last:
        snap = tm_source.apply_last_known_quota(snap, path)
    analytics = extract_hub_analytics(raw, now_dt)
    gen = _next_gen()
    with _HUB_LOCK:
        _HUB_CACHE[path_str] = {
            "key": file_key,
            "raw": raw,
            "snap": snap,
            "analytics": analytics,
            "analytics_min": now_min,
            "gen": gen,
        }
    return raw, snap, analytics, gen


# ---------------------------------------------------------------------------
# 4. 本机 PC 遥测（纯 stdlib/ctypes，5s 缓存，< 0.2ms）
# ---------------------------------------------------------------------------
def _read_windows_memory() -> tuple[float, float, float]:
    class _MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    ms = _MEMORYSTATUSEX()
    ms.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        return 0.0, 0.0, 0.0
    total_gb = ms.ullTotalPhys / (1024.0 ** 3)
    used_gb = (ms.ullTotalPhys - ms.ullAvailPhys) / (1024.0 ** 3)
    pct = float(ms.dwMemoryLoad)
    return round(pct, 1), round(used_gb, 1), round(total_gb, 1)


def _read_windows_cpu_pct() -> float:
    global _PC_PREV_CPU_TIMES

    class _FILETIME(ctypes.Structure):
        _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]

    def _ft_int(ft: _FILETIME) -> int:
        return (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)

    idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
    if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)):
        return 0.0
    cur = (_ft_int(idle), _ft_int(kernel), _ft_int(user))
    prev = _PC_PREV_CPU_TIMES
    _PC_PREV_CPU_TIMES = cur
    if prev is None:
        return 0.0
    d_idle = cur[0] - prev[0]
    d_total = (cur[1] - prev[1]) + (cur[2] - prev[2])
    if d_total <= 0:
        return 0.0
    busy = max(0.0, min(100.0, (d_total - d_idle) * 100.0 / float(d_total)))
    return round(busy, 1)


def _read_windows_uptime_hours() -> tuple[int, str]:
    try:
        fn = ctypes.windll.kernel32.GetTickCount64
        fn.restype = ctypes.c_uint64
        ms = int(fn())
    except Exception:  # noqa: BLE001
        return 0, "开机 --"
    total_h = max(0, ms // 3_600_000)
    days, rem_h = divmod(total_h, 24)
    if days > 0:
        return total_h, f"开机 {days}d {rem_h}h"
    return total_h, f"开机 {rem_h}h"


def get_pc_stats(force: bool = False) -> dict[str, Any]:
    """获取墨水屏友好型本机平稳遥测（5%步进内存、磁盘余量、开机时长，5s 缓存，< 0.2ms）。"""
    global _PC_STATS_AT, _PC_STATS_VAL
    now_t = _CLOCK()
    with _PC_LOCK:
        if not force and _PC_STATS_VAL is not None and (now_t - _PC_STATS_AT) < PC_STATS_CACHE_TTL_S:
            return _PC_STATS_VAL

        cpu_pct = 0.0
        mem_pct_raw = 0.0
        mem_used_gb = 0.0
        mem_total_gb = 0.0
        uptime_hours = 0
        uptime_str = "开机 --"
        if sys.platform == "win32":
            try:
                mem_pct_raw, mem_used_gb, mem_total_gb = _read_windows_memory()
            except Exception:  # noqa: BLE001
                pass
            try:
                cpu_pct = _read_windows_cpu_pct()
            except Exception:  # noqa: BLE001
                pass
            uptime_hours, uptime_str = _read_windows_uptime_hours()

        # 5% 步进平滑内存百分比，防止墨水屏因 1% 抖动触发无意义 20 秒全刷
        mem_pct_step = float(max(0, min(100, int(round(mem_pct_raw / 5.0)) * 5)))

        disk_free_gb = 0.0
        disk_total_gb = 0.0
        disk_used_pct = 0.0
        try:
            root = (os.environ.get("SystemDrive", "C:") + "\\") if sys.platform == "win32" else "/"
            du = shutil.disk_usage(root)
            disk_free_gb = round(du.free / (1024.0 ** 3), 1)
            disk_total_gb = round(du.total / (1024.0 ** 3), 1)
            disk_used_pct = round((du.used * 100.0 / du.total), 1) if du.total > 0 else 0.0
        except Exception:  # noqa: BLE001
            pass

        stats = {
            "cpu_pct": cpu_pct,
            "mem_pct": mem_pct_step,
            "mem_pct_raw": mem_pct_raw,
            "mem_used_gb": mem_used_gb,
            "mem_total_gb": mem_total_gb,
            "disk_free_gb": disk_free_gb,
            "disk_total_gb": disk_total_gb,
            "disk_used_pct": disk_used_pct,
            "uptime_hours": uptime_hours,
            "uptime_str": uptime_str,
        }
        _PC_STATS_VAL = stats
        _PC_STATS_AT = now_t
        return stats


# ---------------------------------------------------------------------------
# 5. 非阻塞富 Open-Meteo 天气拉取与线程安全缓存
# ---------------------------------------------------------------------------
def _http_get(url: str, timeout: float) -> bytes:
    req = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - 固定 https Open-Meteo 地址
        return resp.read()


def rich_weather_url(lat: float, lon: float) -> str:
    """构造 Open-Meteo 富天气预报请求 URL（含逐时降水/温度/UV 与 5 日日出日落）。"""
    return (
        f"{RICH_FORECAST_URL}?latitude={lat:.4f}&longitude={lon:.4f}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,"
        "weather_code,wind_speed_10m,wind_direction_10m,surface_pressure,is_day"
        "&hourly=temperature_2m,precipitation_probability,precipitation,weather_code,uv_index"
        "&daily=weather_code,temperature_2m_max,temperature_2m_min,"
        "precipitation_probability_max,precipitation_sum,sunrise,sunset,uv_index_max"
        "&forecast_days=5&timezone=auto"
    )


def weather_desc_cn(code: int) -> str:
    if code in _WMO_CN:
        return _WMO_CN[code]
    if code >= 95:
        return "雷暴"
    if code >= 80:
        return "阵雨"
    if code >= 70:
        return "降雪"
    if code >= 50:
        return "有雨"
    if code >= 40:
        return "有雾"
    return "多云"


def weather_desc_en(code: int) -> str:
    """和固件天气页 condText() 同一套英文名。"""
    c = int(code or 0)
    table = {0: "CLEAR", 1: "MOSTLY CLEAR", 2: "PARTLY CLOUDY", 3: "OVERCAST", 45: "FOG", 48: "FOG",
             51: "DRIZZLE", 53: "DRIZZLE", 55: "DRIZZLE", 56: "FREEZING RAIN", 57: "FREEZING RAIN",
             66: "FREEZING RAIN", 67: "FREEZING RAIN", 61: "LIGHT RAIN", 63: "RAIN", 65: "HEAVY RAIN",
             71: "SNOW", 73: "SNOW", 75: "SNOW", 77: "SNOW", 80: "SHOWERS", 81: "SHOWERS",
             82: "HEAVY SHOWERS", 85: "SNOW SHOWERS", 86: "SNOW SHOWERS", 95: "THUNDERSTORM",
             96: "STORM + HAIL", 99: "STORM + HAIL"}
    return table.get(c, "CLOUDY")


def wind_dir_cn(deg: float | None) -> str:
    if deg is None:
        return "微风"
    idx = int(((float(deg) % 360.0) + 22.5) // 45.0) % 8
    return _WIND_DIRS_CN[idx]


def _wind_scale_cn(kmh: float | None) -> str:
    if kmh is None:
        return "微风"
    if kmh < 6:
        return "1级软风"
    if kmh < 12:
        return "2级轻风"
    if kmh < 20:
        return "3级微风"
    if kmh < 29:
        return "4级和风"
    if kmh < 39:
        return "5级清风"
    if kmh < 50:
        return "6级强风"
    if kmh < 62:
        return "7级疾风"
    return "大风"


def _uv_level_cn(uv: float) -> str:
    if uv < 3.0:
        return "较弱 · 无需防护"
    if uv < 6.0:
        return "中等 · 适当防晒"
    if uv < 8.0:
        return "较高 · 建议遮阳"
    if uv < 11.0:
        return "很强 · 避免暴晒"
    return "极强 · 严格防晒"


def short_alert_tag(code: int, temp_c: float | None, pop: int, wind_kmh: float | None = None) -> str:
    if code >= 95:
        return "STORM"
    if code in (65, 67, 82):
        return "HEAVY RAIN"
    if code in (75, 86):
        return "SNOW"
    if temp_c is not None and temp_c >= 35.0:
        return "HEAT"
    if temp_c is not None and temp_c <= 0.0:
        return "FREEZE"
    if wind_kmh is not None and wind_kmh >= 45.0:
        return "GALE"
    if pop >= 70:
        return f"RAIN {pop}%"
    return ""


def parse_rich_weather(raw_json: bytes | str | dict, place: str = "") -> dict[str, Any]:
    """解析 Open-Meteo 富预报响应为兼容旧版且含逐时/5日/天文数据的天气字典。"""
    if isinstance(raw_json, (bytes, bytearray)):
        data = json.loads(raw_json.decode("utf-8"))
    elif isinstance(raw_json, str):
        data = json.loads(raw_json)
    elif isinstance(raw_json, dict):
        data = raw_json
    else:
        raise ValueError("unsupported weather payload")
    if not isinstance(data, dict):
        raise ValueError("weather payload is not a JSON object")

    cur = data.get("current") if isinstance(data.get("current"), dict) else {}
    hourly_raw = data.get("hourly") if isinstance(data.get("hourly"), dict) else {}
    daily_raw = data.get("daily") if isinstance(data.get("daily"), dict) else {}

    temp_c = _safe_float(cur.get("temperature_2m"))
    feels_c = _safe_float(cur.get("apparent_temperature"))
    hum = _safe_int(cur.get("relative_humidity_2m"))
    precip = _safe_float(cur.get("precipitation"), 0.0) or 0.0
    wind_kmh = _safe_float(cur.get("wind_speed_10m"))
    wind_deg = _safe_float(cur.get("wind_direction_10m"))
    pressure = _safe_float(cur.get("surface_pressure"))
    code = _safe_int(cur.get("weather_code"), 0) or 0
    is_day = bool(cur.get("is_day", 1) if cur.get("is_day") is not None else 1)
    cur_time = str(cur.get("time") or "")

    h_times = hourly_raw.get("time") or []
    h_temps = hourly_raw.get("temperature_2m") or []
    h_probs = hourly_raw.get("precipitation_probability") or []
    h_precs = hourly_raw.get("precipitation") or []
    h_codes = hourly_raw.get("weather_code") or []
    h_uvs = hourly_raw.get("uv_index") or []
    hourly: list[dict[str, Any]] = []
    for i in range(len(h_times)):
        t_val = _safe_float(h_temps[i]) if i < len(h_temps) else None
        p_val = _safe_int(h_probs[i], 0) if i < len(h_probs) else 0
        pr_val = _safe_float(h_precs[i], 0.0) if i < len(h_precs) else 0.0
        c_val = _safe_int(h_codes[i], code) if i < len(h_codes) else code
        uv_val = _safe_float(h_uvs[i]) if i < len(h_uvs) else None
        hourly.append({
            "time": str(h_times[i]),
            "temp": t_val,
            "prob": max(0, min(100, int(p_val or 0))),
            "precip": max(0.0, float(pr_val or 0.0)),
            "code": int(c_val if c_val is not None else code),
            "uv": uv_val,
        })

    d_dates = daily_raw.get("time") or []
    d_codes = daily_raw.get("weather_code") or []
    d_tmax = daily_raw.get("temperature_2m_max") or []
    d_tmin = daily_raw.get("temperature_2m_min") or []
    d_pops = daily_raw.get("precipitation_probability_max") or []
    d_psum = daily_raw.get("precipitation_sum") or []
    d_sr = daily_raw.get("sunrise") or []
    d_ss = daily_raw.get("sunset") or []
    d_uv = daily_raw.get("uv_index_max") or []

    daily: list[dict[str, Any]] = []
    for i in range(min(len(d_dates), 5)):
        tx = _safe_float(d_tmax[i]) if i < len(d_tmax) else None
        tn = _safe_float(d_tmin[i]) if i < len(d_tmin) else None
        pop = _safe_int(d_pops[i], 0) if i < len(d_pops) else 0
        psum = _safe_float(d_psum[i], 0.0) if i < len(d_psum) else 0.0
        dc = _safe_int(d_codes[i], code) if i < len(d_codes) else code
        uv_m = _safe_float(d_uv[i]) if i < len(d_uv) else None
        daily.append({
            "date": str(d_dates[i]),
            "code": int(dc if dc is not None else code),
            "tmax": int(round(tx)) if tx is not None else None,
            "tmin": int(round(tn)) if tn is not None else None,
            "tmax_c": tx,
            "tmin_c": tn,
            "pop": max(0, min(100, int(pop or 0))),
            "precip_sum": max(0.0, float(psum or 0.0)),
            "sunrise": str(d_sr[i]) if i < len(d_sr) and d_sr[i] else "",
            "sunset": str(d_ss[i]) if i < len(d_ss) and d_ss[i] else "",
            "uv_max": uv_m,
        })

    cur_uv: float | None = None
    if cur_time and hourly:
        cur_hour_prefix = cur_time[:13]
        for slot in hourly:
            if slot["time"][:13] == cur_hour_prefix and slot["uv"] is not None:
                cur_uv = slot["uv"]
                break
    if cur_uv is None and daily and daily[0].get("uv_max") is not None:
        cur_uv = daily[0]["uv_max"]

    pop0 = daily[0]["pop"] if daily else 0
    return {
        "ok": True,
        "rich": True,
        "place": place or "Local",
        "time": cur_time,
        "temp": int(round(temp_c)) if temp_c is not None else None,
        "temp_c": temp_c,
        "feels_like": int(round(feels_c)) if feels_c is not None else None,
        "feels_like_c": feels_c,
        "humidity": hum,
        "precipitation": precip,
        "wind": int(round(wind_kmh)) if wind_kmh is not None else None,
        "wind_speed": wind_kmh,
        "wind_dir": wind_deg,
        "pressure": pressure,
        "uv_index": cur_uv,
        "code": code,
        "is_day": is_day,
        "sunrise": daily[0]["sunrise"] if daily else "",
        "sunset": daily[0]["sunset"] if daily else "",
        "hourly": hourly,
        "daily": daily,
        "alert": short_alert_tag(code, temp_c, pop0, wind_kmh),
        "sample": False,
    }


def fetch_rich_weather(
    lat: float,
    lon: float,
    place: str = "",
    timeout: float = 6.0,
    *,
    fetch=None,
) -> dict[str, Any] | None:
    """同步拉取 Open-Meteo 富天气并写入 10 分钟缓存；失败返回 None（绝不抛异常）。"""
    coords = _valid_coords(lat, lon)
    if coords is None:
        return None
    la, lo = coords
    key = _cache_key(la, lo)
    try:
        raw = (fetch or _http_get)(rich_weather_url(la, lo), float(timeout))
        parsed = parse_rich_weather(raw, place=place)
    except Exception as exc:  # noqa: BLE001
        log.debug("rich weather fetch failed for (%.3f, %.3f): %s", la, lo, exc)
        return None
    with _WEATHER_LOCK:
        _WEATHER_CACHE[key] = (_CLOCK(), parsed)
    return dict(parsed)


def get_cached_rich_weather(
    lat: float | None,
    lon: float | None,
    place: str = "",
) -> dict[str, Any] | None:
    """读取 10 分钟线程安全内存缓存（按 `(round(lat, 3), round(lon, 3))` 索引）；未命中返回 None。"""
    coords = _valid_coords(lat, lon)
    if coords is None:
        return None
    key = _cache_key(coords[0], coords[1])
    with _WEATHER_LOCK:
        hit = _WEATHER_CACHE.get(key)
        if hit is None:
            return None
        ts, data = hit
        if _CLOCK() - ts >= RICH_WEATHER_CACHE_TTL_S:
            return None
        out = dict(data)
    if place:
        out["place"] = place
    return out


def sample_rich_weather(place: str = "Shanghai", now: datetime | None = None) -> dict[str, Any]:
    """离线 / 未配置城市时的高拟真富天气示例，包含 3h 后降雨预报、12h 逐时曲线与 5 日预报。"""
    now = now or datetime.now().astimezone()
    base_local = now.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    base_d = base_local.date()

    rain_profile = {
        0: (15, 0.0, 2),
        1: (22, 0.0, 2),
        2: (32, 0.0, 3),
        3: (65, 0.8, 61),
        4: (82, 2.2, 63),
        5: (58, 0.6, 61),
        6: (35, 0.1, 3),
        7: (20, 0.0, 2),
        8: (15, 0.0, 1),
        9: (10, 0.0, 1),
        10: (10, 0.0, 0),
        11: (12, 0.0, 1),
        12: (15, 0.0, 2),
    }
    hourly: list[dict[str, Any]] = []
    for k in range(36):
        slot_dt = base_local + timedelta(hours=k)
        hr = slot_dt.hour
        prob, precip, hcode = rain_profile.get(k, (12 + (k % 3) * 5, 0.0, 1 if 6 <= hr <= 18 else 0))
        temp_val = round(20.5 + 4.5 * math.cos((hr - 14) * math.pi / 12.0), 1)
        uv_val = round(max(0.0, 6.2 * math.sin((hr - 6) * math.pi / 12.0)), 1) if 6 <= hr <= 18 else 0.0
        hourly.append({
            "time": slot_dt.strftime("%Y-%m-%dT%H:00"),
            "temp": temp_val,
            "prob": prob,
            "precip": precip,
            "code": hcode,
            "uv": uv_val,
        })

    daily = [
        {
            "date": (base_d + timedelta(days=0)).isoformat(),
            "code": 61, "tmax": 25, "tmin": 16, "tmax_c": 25.0, "tmin_c": 16.0,
            "pop": 82, "precip_sum": 3.7,
            "sunrise": f"{(base_d + timedelta(days=0)).isoformat()}T06:28",
            "sunset": f"{(base_d + timedelta(days=0)).isoformat()}T17:14",
            "uv_max": 6.2,
        },
        {
            "date": (base_d + timedelta(days=1)).isoformat(),
            "code": 2, "tmax": 20, "tmin": 13, "tmax_c": 20.0, "tmin_c": 13.0,
            "pop": 30, "precip_sum": 0.2,
            "sunrise": f"{(base_d + timedelta(days=1)).isoformat()}T06:29",
            "sunset": f"{(base_d + timedelta(days=1)).isoformat()}T17:13",
            "uv_max": 5.4,
        },
        {
            "date": (base_d + timedelta(days=2)).isoformat(),
            "code": 0, "tmax": 23, "tmin": 14, "tmax_c": 23.0, "tmin_c": 14.0,
            "pop": 10, "precip_sum": 0.0,
            "sunrise": f"{(base_d + timedelta(days=2)).isoformat()}T06:30",
            "sunset": f"{(base_d + timedelta(days=2)).isoformat()}T17:13",
            "uv_max": 6.8,
        },
        {
            "date": (base_d + timedelta(days=3)).isoformat(),
            "code": 2, "tmax": 24, "tmin": 15, "tmax_c": 24.0, "tmin_c": 15.0,
            "pop": 20, "precip_sum": 0.0,
            "sunrise": f"{(base_d + timedelta(days=3)).isoformat()}T06:31",
            "sunset": f"{(base_d + timedelta(days=3)).isoformat()}T17:12",
            "uv_max": 5.8,
        },
        {
            "date": (base_d + timedelta(days=4)).isoformat(),
            "code": 80, "tmax": 21, "tmin": 14, "tmax_c": 21.0, "tmin_c": 14.0,
            "pop": 55, "precip_sum": 2.4,
            "sunrise": f"{(base_d + timedelta(days=4)).isoformat()}T06:32",
            "sunset": f"{(base_d + timedelta(days=4)).isoformat()}T17:12",
            "uv_max": 4.6,
        },
    ]

    cur_temp = hourly[0]["temp"]
    cur_uv = hourly[0]["uv"]
    is_day = 6 <= base_local.hour < 18
    return {
        "ok": True,
        "rich": True,
        "place": place or "Shanghai",
        "time": base_local.strftime("%Y-%m-%dT%H:%M"),
        "temp": int(round(cur_temp)),
        "temp_c": cur_temp,
        "feels_like": int(round(cur_temp - 1.2)),
        "feels_like_c": round(cur_temp - 1.2, 1),
        "humidity": 62,
        "precipitation": 0.0,
        "wind": 14,
        "wind_speed": 14.0,
        "wind_dir": 135.0,
        "pressure": 1014.0,
        "uv_index": cur_uv,
        "code": 2,
        "is_day": is_day,
        "sunrise": daily[0]["sunrise"],
        "sunset": daily[0]["sunset"],
        "hourly": hourly,
        "daily": daily,
        "alert": "",
        "sample": True,
    }


# ---------------------------------------------------------------------------
# 6. 天气智能派生解析
# ---------------------------------------------------------------------------
def _parse_local_dt(s: Any) -> datetime | None:
    if not isinstance(s, str) or not s.strip():
        return None
    text = s.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    return dt.replace(tzinfo=None)


def _ctx_now(ctx: dict) -> datetime:
    n = ctx.get("now") if isinstance(ctx, dict) else None
    if isinstance(n, datetime):
        return n if n.tzinfo is not None else n.astimezone()
    return datetime.now().astimezone()


def _ctx_weather(ctx: dict) -> dict[str, Any]:
    wx = ctx.get("weather") if isinstance(ctx, dict) else None
    if isinstance(wx, dict) and wx:
        return wx
    return sample_rich_weather(now=_ctx_now(ctx))


def _indexed_hourly(wx: dict[str, Any], now: datetime) -> list[tuple[int, dict[str, Any], datetime | None]]:
    hourly = wx.get("hourly")
    if not isinstance(hourly, list) or not hourly:
        return []
    ref_local = now.replace(tzinfo=None, minute=0, second=0, microsecond=0)
    parsed_slots: list[tuple[dict[str, Any], datetime | None]] = [
        (s, _parse_local_dt(s.get("time")))
        for s in hourly
        if isinstance(s, dict)
    ]
    if not parsed_slots:
        return []

    dated = [(s, dt) for s, dt in parsed_slots if dt is not None]
    if dated:
        future = []
        for s, dt in dated:
            diff_h = int(round((dt - ref_local).total_seconds() / 3600.0))
            if diff_h >= 0:
                future.append((diff_h, s, dt))
        if future:
            return future
    return [(idx, s, dt) for idx, (s, dt) in enumerate(parsed_slots)]


def _compute_rain_eta(wx: dict[str, Any], now: datetime) -> tuple[str, str, float, bool, int]:
    cur_precip = _safe_float(wx.get("precipitation"), 0.0) or 0.0
    cur_code = _safe_int(wx.get("code"), 0) or 0
    indexed = _indexed_hourly(wx, now)
    daily = wx.get("daily") if isinstance(wx.get("daily"), list) else []
    daily_pop = int(_safe_int(daily[0].get("pop"), 0) or 0) if daily and isinstance(daily[0], dict) else 0

    next_12 = [s for k, s, _ in indexed if 1 <= k <= 12]
    if not next_12:
        next_12 = [s for _, s, _ in indexed[:12]]
    probs_0_12 = [int(_safe_int(s.get("prob"), 0) or 0) for k, s, _ in indexed if 0 <= k <= 12]
    probs_1_12 = [int(_safe_int(s.get("prob"), 0) or 0) for s in next_12]
    max12 = max(probs_1_12) if probs_1_12 else (max(probs_0_12) if probs_0_12 else daily_pop)

    if cur_precip > 0.05 or cur_code in _PRECIP_CODES:
        peak_p = max(probs_0_12) if probs_0_12 else max(max12, daily_pop)
        mm = cur_precip
        if mm <= 0.0 and indexed:
            s0 = indexed[0][1]
            mm = _safe_float(s0.get("precip"), 0.0) or 0.0
        return (
            "正在降雨",
            f"当前 {mm:.1f}mm · 峰值 {peak_p}%",
            float(peak_p),
            True,
            max(max12, peak_p),
        )

    next_24 = [(k, s, dt) for k, s, dt in indexed if 1 <= k <= 24]
    for k, s, dt in next_24:
        prob = int(_safe_int(s.get("prob"), 0) or 0)
        prec = _safe_float(s.get("precip"), 0.0) or 0.0
        if prob >= 40 or prec >= 0.2:
            val = "1h 内有雨" if k == 1 else f"{k}h 后有雨"
            hh = f"{dt.hour:02d}" if dt is not None else str(s.get("time", ""))[11:13] or f"{(now.hour + k) % 24:02d}"
            sub = f"{hh}:00 概率 {prob}%"
            is_alert = (k <= 6 or prob >= 60)
            return val, sub, float(prob), is_alert, max12

    if not indexed and daily_pop >= 40:
        return "今日有雨", f"降水概率 {daily_pop}%", float(daily_pop), (daily_pop >= 60), daily_pop

    return "未来12h无雨", f"最高降水率 {max12}%", float(max12), False, max12


def _hourly_12_slots(wx: dict[str, Any], now: datetime) -> list[tuple[int, dict[str, Any], datetime | None]]:
    indexed = _indexed_hourly(wx, now)
    from_1 = [(k, s, dt) for k, s, dt in indexed if k >= 1]
    if len(from_1) >= 12:
        return from_1[:12]
    if len(indexed) >= 12:
        return indexed[:12]
    return from_1 if from_1 else indexed


def _temp_convert(temp_c: float, unit: str) -> tuple[int, str]:
    if str(unit or "C").upper() == "F":
        return int(round(temp_c * 9.0 / 5.0 + 32.0)), "°F"
    return int(round(temp_c)), "°C"


def _fmt_hm_duration(minutes: int) -> str:
    m = max(0, int(minutes))
    h, r = divmod(m, 60)
    return f"{h}h{r:02d}m" if h else f"{r}m"


def _resolve_weather_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    now = _ctx_now(ctx)
    wx = _ctx_weather(ctx)
    place = str(wx.get("place") or "Local")
    code = _safe_int(wx.get("code"), 0) or 0
    desc = weather_desc_cn(code)
    temp_c = _safe_float(wx.get("temp_c"))
    if temp_c is None:
        temp_c = _safe_float(wx.get("temp"))
    feels_c = _safe_float(wx.get("feels_like_c"))
    if feels_c is None:
        feels_c = _safe_float(wx.get("feels_like"))
    hum = _safe_int(wx.get("humidity"))
    wind_f = _safe_float(wx.get("wind_speed"))
    if wind_f is None:
        wind_f = _safe_float(wx.get("wind"))
    wind_deg = _safe_float(wx.get("wind_dir"))
    pressure = _safe_float(wx.get("pressure"))
    uv = _safe_float(wx.get("uv_index"))
    daily = wx.get("daily") if isinstance(wx.get("daily"), list) else []
    unit_pref = str(props.get("unit") or "C").upper()

    if field_id == "wx.rain_eta":
        val, sub, pct, alert, _ = _compute_rain_eta(wx, now)
        return ResolvedField(
            field_id=field_id, label="降雨预测", value=val, sub=sub,
            pct=_clamp_pct(pct), is_alert=alert, unit="%",
        )

    if field_id == "wx.rain_prob_12h":
        eta_val, _, _, _, max12 = _compute_rain_eta(wx, now)
        return ResolvedField(
            field_id=field_id, label="12h降雨率", value=f"{max12}%", sub=eta_val,
            pct=_clamp_pct(float(max12)), is_alert=(max12 >= 50), unit="%",
        )

    if field_id == "wx.hourly_rain_12h":
        eta_val, eta_sub, eta_pct, eta_alert, _ = _compute_rain_eta(wx, now)
        slots = _hourly_12_slots(wx, now)
        series = []
        for _, (k, s, dt) in enumerate(slots):
            hh = f"{dt.hour:02d}" if dt is not None else f"{(now.hour + k) % 24:02d}"
            prob = int(_safe_int(s.get("prob"), 0) or 0)
            mm = _safe_float(s.get("precip"), 0.0) or 0.0
            series.append({
                "label": f"{hh}h", "value": float(prob),
                "sub": f"{mm:.1f}mm", "alert": bool(prob >= 40 or mm >= 0.2),
            })
        return ResolvedField(
            field_id=field_id, label="12h逐时降雨", value=eta_val, sub=eta_sub,
            pct=_clamp_pct(eta_pct), is_alert=eta_alert, unit="%", series=series,
        )

    if field_id == "wx.hourly_temp_12h":
        slots = _hourly_12_slots(wx, now)
        series = []
        vals: list[float] = []
        for _, (k, s, dt) in enumerate(slots):
            hh = f"{dt.hour:02d}" if dt is not None else f"{(now.hour + k) % 24:02d}"
            tc = _safe_float(s.get("temp"))
            if tc is None:
                tc = temp_c if temp_c is not None else 20.0
            disp, u_sym = _temp_convert(tc, unit_pref)
            vals.append(tc)
            series.append({
                "label": f"{hh}h",
                "value": float(tc if unit_pref != "F" else round(tc * 9.0 / 5.0 + 32.0, 1)),
                "sub": f"{disp}°",
                "alert": bool(tc >= 35.0 or tc <= 0.0),
            })
        if vals:
            lo_d, u_sym = _temp_convert(min(vals), unit_pref)
            hi_d, _ = _temp_convert(max(vals), unit_pref)
            val_s = f"{lo_d}~{hi_d}{u_sym}"
            cur_d = _temp_convert(temp_c, unit_pref)[0] if temp_c is not None else hi_d
            sub_s = f"当前 {cur_d}{u_sym} · {desc}"
        else:
            val_s, u_sym, sub_s = "--", f"°{unit_pref}", place
        return ResolvedField(
            field_id=field_id, label="12h逐时气温", value=val_s, sub=sub_s,
            is_alert=bool(vals and (max(vals) >= 35.0 or min(vals) <= 0.0)),
            unit=u_sym, series=series,
        )

    if field_id == "wx.temp":
        if temp_c is None:
            return ResolvedField(field_id=field_id, label="实时气温", value="--", sub=place)
        disp, u_sym = _temp_convert(temp_c, unit_pref)
        return ResolvedField(
            field_id=field_id, label="实时气温", value=f"{disp}{u_sym}", sub=f"{desc} · {place}",
            is_alert=(temp_c >= 35.0 or temp_c <= 0.0), unit=u_sym,
        )

    if field_id == "wx.feels_like":
        if feels_c is None:
            return ResolvedField(field_id=field_id, label="体感温度", value="--", sub=place)
        disp, u_sym = _temp_convert(feels_c, unit_pref)
        if temp_c is not None:
            diff = int(round(feels_c - temp_c))
            if diff >= 2:
                diff_s = f"比实温高 +{diff}°"
            elif diff <= -2:
                diff_s = f"比实温低 {diff}°"
            else:
                diff_s = f"实温 {int(round(temp_c))}° · 体感舒适"
        else:
            diff_s = desc
        return ResolvedField(
            field_id=field_id, label="体感温度", value=f"{disp}{u_sym}", sub=diff_s,
            is_alert=(feels_c >= 36.0 or feels_c <= -2.0), unit=u_sym,
        )

    if field_id == "wx.humidity":
        if hum is None:
            return ResolvedField(field_id=field_id, label="空气湿度", value="--", sub=place)
        mood = "干燥" if hum < 35 else "偏潮" if hum >= 75 else "舒适"
        return ResolvedField(
            field_id=field_id, label="空气湿度", value=f"{hum}%", sub=f"{mood} · {place}",
            pct=_clamp_pct(float(hum)), is_alert=(hum >= 85 or hum <= 20), unit="%",
        )

    if field_id == "wx.wind":
        if wind_f is None:
            return ResolvedField(field_id=field_id, label="风向风速", value="--", sub=place)
        w_int = int(round(wind_f))
        d_cn = wind_dir_cn(wind_deg)
        return ResolvedField(
            field_id=field_id, label="风向风速", value=f"{w_int} km/h",
            sub=f"{d_cn} · {_wind_scale_cn(wind_f)}",
            pct=_clamp_pct(wind_f * 100.0 / 60.0), is_alert=(wind_f >= 40.0), unit="km/h",
        )

    if field_id == "wx.uv":
        if uv is None and daily and isinstance(daily[0], dict):
            uv = _safe_float(daily[0].get("uv_max"))
        if uv is None:
            return ResolvedField(field_id=field_id, label="紫外线", value="--", sub=place)
        val_s = f"UV {uv:.1f}" if abs(uv - round(uv)) >= 0.05 else f"UV {int(round(uv))}"
        return ResolvedField(
            field_id=field_id, label="紫外线", value=val_s, sub=_uv_level_cn(uv),
            pct=_clamp_pct(uv * 100.0 / 11.0), is_alert=(uv >= 6.0),
        )

    if field_id == "wx.pressure":
        if pressure is None:
            return ResolvedField(field_id=field_id, label="大气压", value="--", sub=place)
        p_int = int(round(pressure))
        p_sub = "高压晴好" if p_int >= 1020 else "低压易变" if p_int <= 1005 else "气压平稳"
        pct = _clamp_pct((pressure - 970.0) * 100.0 / 70.0)
        return ResolvedField(field_id=field_id, label="大气压", value=f"{p_int} hPa", sub=p_sub, pct=pct, unit="hPa")

    if field_id == "wx.daylight":
        sr_str = str(wx.get("sunrise") or (daily[0].get("sunrise") if daily and isinstance(daily[0], dict) else "") or "")
        ss_str = str(wx.get("sunset") or (daily[0].get("sunset") if daily and isinstance(daily[0], dict) else "") or "")
        sr_dt = _parse_local_dt(sr_str)
        ss_dt = _parse_local_dt(ss_str)
        if sr_dt is None or ss_dt is None or ss_dt <= sr_dt:
            return ResolvedField(field_id=field_id, label="日出日落", value="-- / --", sub=place)
        sr_hm = sr_dt.strftime("%H:%M")
        ss_hm = ss_dt.strftime("%H:%M")
        cur_min = now.hour * 60 + now.minute
        sr_min = sr_dt.hour * 60 + sr_dt.minute
        ss_min = ss_dt.hour * 60 + ss_dt.minute
        span = max(1, ss_min - sr_min)
        if cur_min < sr_min:
            pct = 0.0
            sub_s = f"距日出 {_fmt_hm_duration(sr_min - cur_min)}"
        elif cur_min >= ss_min:
            pct = 100.0
            sub_s = f"已日落 · 白昼 {_fmt_hm_duration(span)}"
        else:
            pct = round((cur_min - sr_min) * 100.0 / span, 1)
            sub_s = f"白昼 {round(pct)}% · 余 {_fmt_hm_duration(ss_min - cur_min)}"
        return ResolvedField(
            field_id=field_id, label="日出日落", value=f"{sr_hm} / {ss_hm}",
            sub=sub_s, pct=_clamp_pct(pct), unit="%",
        )

    if field_id == "wx.temp_delta":
        if len(daily) >= 2 and isinstance(daily[0], dict) and isinstance(daily[1], dict):
            t0 = _safe_float(daily[0].get("tmax_c"))
            if t0 is None:
                t0 = _safe_float(daily[0].get("tmax"))
            t1 = _safe_float(daily[1].get("tmax_c"))
            if t1 is None:
                t1 = _safe_float(daily[1].get("tmax"))
            t1_min = _safe_int(daily[1].get("tmin"))
            t1_max = _safe_int(daily[1].get("tmax"))
            if t0 is not None and t1 is not None:
                delta = int(round(t1 - t0))
                rng = f"明 {t1_min}~{t1_max}°" if (t1_min is not None and t1_max is not None) else "明日气温"
                if delta > 0:
                    return ResolvedField(
                        field_id=field_id, label="明日升降温", value=f"明日 +{delta}°C",
                        sub=f"{rng} · 明显升温" if delta >= 4 else f"{rng} · 小幅回暖",
                        is_alert=(delta >= 5), unit="°C",
                    )
                if delta < 0:
                    return ResolvedField(
                        field_id=field_id, label="明日升降温", value=f"明日 {delta}°C",
                        sub=f"{rng} · 降温添衣" if delta <= -4 else f"{rng} · 略有降温",
                        is_alert=(delta <= -4), unit="°C",
                    )
                return ResolvedField(field_id=field_id, label="明日升降温", value="明日温差平稳", sub=rng, is_alert=False, unit="°C")
        return ResolvedField(field_id=field_id, label="明日升降温", value="--", sub="暂无明日预报")

    if field_id == "wx.alert":
        eta_val, eta_sub, _, _, max12 = _compute_rain_eta(wx, now)
        cur_precip = _safe_float(wx.get("precipitation"), 0.0) or 0.0
        delta_val = 0
        if len(daily) >= 2 and isinstance(daily[0], dict) and isinstance(daily[1], dict):
            t0 = _safe_float(daily[0].get("tmax"))
            t1 = _safe_float(daily[1].get("tmax"))
            if t0 is not None and t1 is not None:
                delta_val = int(round(t1 - t0))

        if code >= 95:
            return ResolvedField(field_id=field_id, label="天气预警", value="雷暴预警", sub=f"{desc} · 注意避雷", is_alert=True)
        if code in (65, 67, 82) or cur_precip >= 5.0:
            return ResolvedField(field_id=field_id, label="天气预警", value="暴雨预警", sub=f"降雨 {cur_precip:.1f}mm", is_alert=True)
        if code in (75, 86):
            return ResolvedField(field_id=field_id, label="天气预警", value="大雪预警", sub=f"{desc} · 出行小心", is_alert=True)
        if temp_c is not None and temp_c >= 35.0:
            return ResolvedField(field_id=field_id, label="天气预警", value="高温预警", sub=f"当前 {int(round(temp_c))}°C · 防暑降温", is_alert=True)
        if (temp_c is not None and temp_c <= 0.0) or delta_val <= -6:
            sub_s = f"当前 {int(round(temp_c))}°C" if temp_c is not None and temp_c <= 0.0 else f"明日骤降 {delta_val}°C"
            return ResolvedField(field_id=field_id, label="天气预警", value="寒潮预警", sub=sub_s, is_alert=True)
        if wind_f is not None and wind_f >= 45.0:
            return ResolvedField(field_id=field_id, label="天气预警", value="大风预警", sub=f"{wind_dir_cn(wind_deg)} {int(round(wind_f))}km/h", is_alert=True)
        if max12 >= 70:
            return ResolvedField(field_id=field_id, label="天气预警", value=f"降雨提醒 {max12}%", sub=f"{eta_val} · {eta_sub}", is_alert=True)
        return ResolvedField(field_id=field_id, label="天气预警", value="天气平稳", sub=f"{desc} · {place}", is_alert=False)

    if field_id == "wx.daily_5d":
        series = []
        max_pop = 0
        for idx, d in enumerate(daily[:5]):
            if not isinstance(d, dict):
                continue
            d_str = str(d.get("date") or "")
            lbl = "今天" if idx == 0 else "明天" if idx == 1 else d_str[5:]
            try:
                dt = date.fromisoformat(d_str)
                if idx >= 2:
                    lbl = _WEEKDAYS_CN[dt.weekday()]
            except ValueError:
                pass
            tx = _safe_int(d.get("tmax"))
            tn = _safe_int(d.get("tmin"))
            pop = int(_safe_int(d.get("pop"), 0) or 0)
            dc = int(_safe_int(d.get("code"), 0) or 0)
            max_pop = max(max_pop, pop)
            series.append({
                "label": lbl, "value": float(tx if tx is not None else 0),
                "sub": f"{tn if tn is not None else '-'}~{tx if tx is not None else '-'}° {pop}%",
                "alert": bool(pop >= 60 or dc >= 65),
            })
        val_s = f"{daily[0].get('tmin', '-')}~{daily[0].get('tmax', '-')}°C" if daily and isinstance(daily[0], dict) else "--"
        return ResolvedField(
            field_id=field_id, label="5日天气预报", value=val_s,
            sub=f"未来{len(series)}日 · 最高降水 {max_pop}%",
            is_alert=(max_pop >= 70), unit="°C", series=series,
        )

    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知天气指标")


# ---------------------------------------------------------------------------
# 7. 各家额度、Harness 与配速解析
# ---------------------------------------------------------------------------
_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _extract_quota_providers(ctx: dict) -> list[dict[str, Any]]:
    providers: list[dict[str, Any]] = []
    seen_low: set[str] = set()

    quota = ctx.get("quota") if isinstance(ctx, dict) else None
    p_list = quota.get("p") if isinstance(quota, dict) and isinstance(quota.get("p"), list) else []
    for p in p_list:
        if not isinstance(p, dict):
            continue
        name = str(p.get("n") or p.get("name") or "").strip()
        if not name:
            continue
        seen_low.add(name.lower())
        providers.append(p)

    snap = ctx.get("tm_snapshot") if isinstance(ctx, dict) else None
    if snap is not None and hasattr(snap, "all_quota"):
        now = _ctx_now(ctx)
        for qp in getattr(snap, "all_quota", ()) or ():
            qname = str(getattr(qp, "name", "") or "").strip()
            if not qname or qname.lower() in seen_low:
                continue
            entries = dashboard_v2._build_quota_entries([qp], now, "fold_sec")
            if entries:
                seen_low.add(qname.lower())
                providers.append(entries[0])

    return providers


def _find_provider(providers: list[dict[str, Any]], query: str) -> dict[str, Any] | None:
    q = str(query or "").strip().lower()
    if not q:
        return None
    target = _PROVIDER_ALIASES.get(q, q)
    for p in providers:
        n = str(p.get("n") or p.get("name") or "").strip().lower()
        if n == q or n == target:
            return p
    if len(q) >= 3:
        for p in providers:
            n = str(p.get("n") or p.get("name") or "").strip().lower()
            if n.startswith(q) or n.startswith(target) or q.startswith(n):
                return p
    return None


def _provider_bars(p: dict[str, Any]) -> tuple[dict | None, dict | None, list[dict]]:
    items = p.get("i") if isinstance(p.get("i"), list) else []
    bar_5h: dict | None = None
    bar_wk: dict | None = None
    extras: list[dict] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        lbl = str(it.get("l") or "").strip().lower()
        if bar_5h is None and ("5h" in lbl or lbl == "session"):
            bar_5h = it
        elif bar_wk is None and ("wk" in lbl or "week" in lbl):
            bar_wk = it
        else:
            extras.append(it)

    if bar_wk is None and isinstance(p.get("bal"), str):
        bal_s = p["bal"].strip()
        if bal_s.lower().startswith("week ") or bal_s.lower().startswith("wk "):
            m = _PCT_RE.search(bal_s)
            if m:
                bar_wk = {"l": "Week", "left": int(round(float(m.group(1))))}
    return bar_5h, bar_wk, extras


def _parse_txt_sub(seg: dict[str, Any]) -> dict[str, Any]:
    raw = str(seg.get("s") or "").strip()
    warn_flag = bool(seg.get("w"))
    pcts = [float(m.group(1)) for m in _PCT_RE.finditer(raw)]
    min_pct = min(pcts) if pcts else None
    parts = raw.rsplit(" ", 1)
    if len(parts) == 2:
        name, val = parts[0].strip(), parts[1].strip()
    else:
        name, val = raw, raw
    return {
        "name": name or "Sub", "value": val or "--", "raw": raw,
        "pct": _clamp_pct(min_pct), "warn": warn_flag, "rst": "",
    }


def _provider_sub_items(p: dict[str, Any]) -> list[dict[str, Any]]:
    _, _, extras = _provider_bars(p)
    subs: list[dict[str, Any]] = []
    txt_list = p.get("txt") if isinstance(p.get("txt"), list) else []
    for seg in txt_list:
        if isinstance(seg, dict) and seg.get("s"):
            subs.append(_parse_txt_sub(seg))
    for it in extras:
        lbl = str(it.get("l") or "Item").strip()
        left = _safe_int(it.get("left"))
        subs.append({
            "name": lbl,
            "value": f"{left}%" if left is not None else "--",
            "raw": f"{lbl} {left}%" if left is not None else f"{lbl} --",
            "pct": _clamp_pct(float(left)) if left is not None else None,
            "warn": (left is not None and left <= 10),
            "rst": str(it.get("rst") or ""),
        })
    return subs


def _provider_balance(p: dict[str, Any]) -> str | None:
    bal = p.get("bal")
    if isinstance(bal, str) and bal.strip():
        low = bal.strip().lower()
        if not (low.startswith("week ") or low.startswith("wk ")):
            return bal.strip()
    return None


def _resolve_quota_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    providers = _extract_quota_providers(ctx)
    warn_pct = _safe_int(props.get("warn_pct"), 15)
    warn_pct = 15 if warn_pct is None else max(0, min(100, warn_pct))

    if field_id == "quota.lowest":
        best: tuple[float, str, str, str] | None = None
        for p in providers:
            if p.get("st") == "na":
                continue
            pname = str(p.get("n") or p.get("name") or "")
            for it in (p.get("i") or []):
                if not isinstance(it, dict):
                    continue
                left = _safe_float(it.get("left"))
                if left is None:
                    continue
                cand = (left, pname, str(it.get("l") or ""), str(it.get("rst") or ""))
                if best is None or cand[0] < best[0]:
                    best = cand
            for sub in _provider_sub_items(p):
                if sub["pct"] is None:
                    continue
                cand = (float(sub["pct"]), pname, str(sub["name"]), str(sub.get("rst") or ""))
                if best is None or cand[0] < best[0]:
                    best = cand
        if best is None:
            return ResolvedField(field_id=field_id, label="最低剩余额度", value="--", sub="暂无额度数据")
        low_pct, pname, ilbl, rst = best
        sub_s = f"{pname} {ilbl}".strip()
        if rst:
            sub_s += f" · {rst}"
        return ResolvedField(
            field_id=field_id, label="最低剩余额度", value=f"{int(round(low_pct))}%",
            sub=sub_s, pct=_clamp_pct(low_pct), is_alert=(low_pct <= warn_pct), unit="%",
        )

    parts = field_id.split(".")
    if len(parts) < 3:
        return ResolvedField(field_id=field_id, label=field_id, value="--", sub="格式无效")
    prov_query = parts[1]
    metric = parts[2].lower()
    p = _find_provider(providers, prov_query)
    if p is None:
        return ResolvedField(field_id=field_id, label=f"{prov_query} 额度", value="--", sub="未配置该厂商")

    pname = str(p.get("n") or p.get("name") or prov_query)
    plan = str(p.get("plan") or "")
    bar_5h, bar_wk, _ = _provider_bars(p)

    if metric in ("5h_left", "5h_used"):
        left = _safe_int(bar_5h.get("left")) if isinstance(bar_5h, dict) else None
        rst = str(bar_5h.get("rst") or "") if isinstance(bar_5h, dict) else ""
        if left is None:
            return ResolvedField(field_id=field_id, label=f"{pname} 5h", value="--", sub=plan or "无 5h 窗口")
        if metric == "5h_left":
            return ResolvedField(
                field_id=field_id, label=f"{pname} 5h剩余", value=f"{left}%",
                sub=(f"重置 {rst}" if rst else plan or "5h 窗口"),
                pct=_clamp_pct(float(left)), is_alert=(left <= warn_pct), unit="%",
            )
        used = max(0, min(100, 100 - left))
        return ResolvedField(
            field_id=field_id, label=f"{pname} 5h已用", value=f"{used}%",
            sub=(f"余 {left}% · {rst}" if rst else f"余 {left}%"),
            pct=_clamp_pct(float(used)), is_alert=(left <= warn_pct), unit="%",
        )

    if metric in ("wk_left", "wk_used"):
        left = _safe_int(bar_wk.get("left")) if isinstance(bar_wk, dict) else None
        rst = str(bar_wk.get("rst") or "") if isinstance(bar_wk, dict) else ""
        if left is None:
            return ResolvedField(field_id=field_id, label=f"{pname} 周额度", value="--", sub=plan or "无周窗口")
        if metric == "wk_left":
            return ResolvedField(
                field_id=field_id, label=f"{pname} 周剩余", value=f"{left}%",
                sub=(f"重置 {rst}" if rst else plan or "周窗口"),
                pct=_clamp_pct(float(left)), is_alert=(left <= warn_pct), unit="%",
            )
        used = max(0, min(100, 100 - left))
        return ResolvedField(
            field_id=field_id, label=f"{pname} 周已用", value=f"{used}%",
            sub=(f"余 {left}% · {rst}" if rst else f"余 {left}%"),
            pct=_clamp_pct(float(used)), is_alert=(left <= warn_pct), unit="%",
        )

    if metric == "balance":
        bal = _provider_balance(p)
        subs = _provider_sub_items(p)
        sub_note = subs[0]["raw"] if subs else plan
        if bal is None:
            return ResolvedField(field_id=field_id, label=f"{pname} 余额", value="--", sub=sub_note or "非余额账户")
        num_m = re.search(r"(\d+(?:\.\d+)?)", bal.replace(",", ""))
        low_bal = bool(num_m and float(num_m.group(1)) <= 5.0)
        return ResolvedField(field_id=field_id, label=f"{pname} 余额", value=bal, sub=sub_note or plan, is_alert=low_bal)

    if metric == "sub" and len(parts) >= 4:
        idx = _safe_int(parts[3])
        subs = _provider_sub_items(p)
        if idx is None or idx < 0 or idx >= len(subs):
            return ResolvedField(field_id=field_id, label=f"{pname} 子项", value="--", sub="子项不存在")
        sub = subs[idx]
        pct = sub["pct"]
        is_alert = bool(sub["warn"]) or (pct is not None and pct <= warn_pct)
        sub_hint = f"重置 {sub['rst']}" if sub.get("rst") else (plan or pname)
        return ResolvedField(
            field_id=field_id, label=f"{pname} {sub['name']}", value=str(sub["value"]),
            sub=sub_hint, pct=pct, is_alert=is_alert, unit="%" if pct is not None else "",
        )

    return ResolvedField(field_id=field_id, label=f"{pname} 额度", value="--", sub=f"未知字段 {metric}")


def _ctx_harnesses(ctx: dict) -> dict[str, dict[str, Any]]:
    h = ctx.get("harnesses") if isinstance(ctx, dict) else None
    if isinstance(h, dict) and h:
        return h
    return sample_hub_analytics(_ctx_now(ctx))["harnesses"]


def _find_harness(harnesses: dict[str, dict[str, Any]], query: str) -> dict[str, Any] | None:
    k = _canonical_harness_key(query)
    if k in harnesses:
        return harnesses[k]
    for hk, hv in harnesses.items():
        if hk.startswith(k) or str(hv.get("name", "")).lower() == k:
            return hv
    return None


def _resolve_harness_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    harnesses = _ctx_harnesses(ctx)
    warn_pct = _safe_int(props.get("warn_pct"), 15)
    warn_pct = 15 if warn_pct is None else max(0, min(100, warn_pct))
    parts = field_id.split(".")
    if len(parts) < 3:
        return ResolvedField(field_id=field_id, label=field_id, value="--", sub="格式无效")
    h = _find_harness(harnesses, parts[1])
    if h is None:
        return ResolvedField(field_id=field_id, label=f"{parts[1]}", value="--", sub="未找到该 Harness")
    hname = str(h.get("name") or parts[1])
    metric = parts[2].lower()
    wins = h.get("windows") if isinstance(h.get("windows"), list) else []

    if metric == "status":
        st = str(h.get("status") or "missing")
        st_cn = {"active": "运行中", "waiting": "待机", "ok": "在线", "missing": "未运行"}.get(st, st)
        tok_s = dashboard_v2.fmt_tokens(h.get("today_tokens", 0))
        plan = str(h.get("plan") or "")
        sub_s = f"{plan} · 今日 {tok_s}".strip(" ·")
        return ResolvedField(field_id=field_id, label=f"{hname} 状态", value=st_cn, sub=sub_s, is_alert=(st == "missing"))

    if metric == "pace":
        if not wins:
            return ResolvedField(field_id=field_id, label=f"{hname} 配速", value="--", sub="无周期窗口")
        worst = min(wins, key=lambda w: float(w.get("pace_delta_pct", 0.0)))
        delta = float(worst.get("pace_delta_pct", 0.0))
        return ResolvedField(
            field_id=field_id,
            label=f"{hname} 配速",
            value=f"{delta:+.0f}%",
            sub=f"{worst['label']} · {worst.get('runway_str', '')}",
            pct=_clamp_pct(50.0 + delta / 2.0),
            is_alert=(delta <= -10.0),
            unit="%",
        )

    if metric in ("5h_left", "wk_left", "mo_left"):
        matcher = {"5h_left": ("5h",), "wk_left": ("wk", "week"), "mo_left": ("mo", "month")}[metric]
        hit = next((w for w in wins if any(m in str(w.get("label", "")).lower() for m in matcher)), None)
        if hit is None:
            return ResolvedField(field_id=field_id, label=f"{hname} {metric}", value="--", sub="无该窗口")
        left = int(hit["left_pct"])
        rst_calm = str(hit.get("reset_at_str") or hit.get("reset_str") or "")
        sub_s = f"{rst_calm} · {hit.get('runway_str', '')}".strip(" ·") if rst_calm else str(hit.get("runway_str", ""))
        return ResolvedField(
            field_id=field_id,
            label=f"{hname} {hit['label']}",
            value=f"{left}%",
            sub=sub_s,
            pct=_clamp_pct(float(left)),
            is_alert=(left <= warn_pct),
            unit="%",
        )

    if metric == "win" and len(parts) >= 4:
        idx = _safe_int(parts[3])
        if idx is None or idx < 0 or idx >= len(wins):
            return ResolvedField(field_id=field_id, label=f"{hname} 窗口", value="--", sub="窗口不存在")
        w = wins[idx]
        left = int(w["left_pct"])
        rst_calm = str(w.get("reset_at_str") or w.get("reset_str") or "")
        sub_s = f"{rst_calm} · {w.get('runway_str', '')}".strip(" ·")
        return ResolvedField(
            field_id=field_id,
            label=f"{hname} {w['label']}",
            value=f"{left}%",
            sub=sub_s,
            pct=_clamp_pct(float(left)),
            is_alert=(left <= warn_pct or float(w.get("pace_delta_pct", 0.0)) <= -15.0),
            unit="%",
        )

    if metric == "today_tokens":
        return ResolvedField(
            field_id=field_id, label=f"{hname} 今日Token",
            value=dashboard_v2.fmt_tokens(h.get("today_tokens", 0)),
            sub=f"费用 ${float(h.get('today_cost_usd', 0.0)):.2f}",
        )
    if metric == "today_cost":
        return ResolvedField(
            field_id=field_id, label=f"{hname} 今日费用",
            value=f"${float(h.get('today_cost_usd', 0.0)):.2f}",
            sub=f"今日 {dashboard_v2.fmt_tokens(h.get('today_tokens', 0))}",
        )
    if metric == "month_tokens":
        return ResolvedField(
            field_id=field_id, label=f"{hname} 本月Token",
            value=dashboard_v2.fmt_tokens(h.get("month_tokens", 0)),
            sub=f"本月 ${float(h.get('month_cost_usd', 0.0)):,.2f}",
        )
    if metric == "month_cost":
        return ResolvedField(
            field_id=field_id, label=f"{hname} 本月费用",
            value=f"${float(h.get('month_cost_usd', 0.0)):,.2f}",
            sub=f"本月 {dashboard_v2.fmt_tokens(h.get('month_tokens', 0))}",
        )
    if metric == "balance":
        bal = h.get("balance")
        ms = h.get("month_spend")
        return ResolvedField(
            field_id=field_id, label=f"{hname} 余额",
            value=str(bal or "--"),
            sub=(f"本月已用 {ms}" if ms else str(h.get("plan") or "")),
        )
    if metric == "month_spend":
        ms = h.get("month_spend")
        return ResolvedField(
            field_id=field_id, label=f"{hname} 本月账单",
            value=str(ms or f"${float(h.get('month_cost_usd', 0.0)):,.2f}"),
            sub=(f"余额 {h['balance']}" if h.get("balance") else f"累计 {h.get('alltime_spend') or '--'}"),
        )

    return ResolvedField(field_id=field_id, label=f"{hname}", value="--", sub=f"未知字段 {metric}")


def _resolve_pace_field(ctx: dict, field_id: str) -> ResolvedField:
    harnesses = _ctx_harnesses(ctx)
    parts = field_id.split(".")
    target = parts[1].lower() if len(parts) >= 2 else "worst"

    if target == "worst":
        best: tuple[float, str, dict[str, Any]] | None = None
        for h in harnesses.values():
            for w in (h.get("windows") or []):
                delta = float(w.get("pace_delta_pct", 0.0))
                if best is None or delta < best[0]:
                    best = (delta, str(h.get("name") or h.get("key") or ""), w)
        if best is None:
            return ResolvedField(field_id=field_id, label="最紧配速预警", value="--", sub="无周期窗口")
        delta, hname, w = best
        return ResolvedField(
            field_id=field_id,
            label="最紧配速预警",
            value=f"{delta:+.0f}%",
            sub=f"{hname} {w['label']} · {w.get('runway_str', '')}",
            pct=_clamp_pct(50.0 + delta / 2.0),
            is_alert=(delta <= -10.0),
            unit="%",
        )

    return _resolve_harness_field(ctx, f"harness.{target}.pace", {})


# ---------------------------------------------------------------------------
# 8. Token、吞吐、缓存、ROI、多机、会话、连续编码解析
# ---------------------------------------------------------------------------
def _parse_token_number(raw: Any) -> int:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return max(0, int(raw))
    s = str(raw or "").strip().replace(",", "")
    if not s:
        return 0
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([KMBTkmbt]?)$", s)
    if not m:
        return 0
    val = float(m.group(1))
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000, "T": 1_000_000_000_000}[m.group(2).upper()]
    return int(round(val * mult))


def _token_numbers(ctx: dict) -> dict[str, Any]:
    dash = ctx.get("dash") if isinstance(ctx.get("dash"), dict) else {}
    main = dash.get("main") if isinstance(dash.get("main"), dict) else {}
    alt = dash.get("alt") if isinstance(dash.get("alt"), dict) else {}
    snap = ctx.get("tm_snapshot")

    today_tok = _safe_int(dash.get("today_tokens_raw"))
    total_tok = _safe_int(dash.get("total_tokens_raw"))
    if today_tok is None and snap is not None and hasattr(snap, "today_tokens"):
        today_tok = int(snap.today_tokens)
    if total_tok is None and snap is not None and hasattr(snap, "total_tokens"):
        total_tok = int(snap.total_tokens)

    main_label = str(main.get("l") or "").upper() or "TODAY"
    alt_label = str(alt.get("l") or "").upper() or ("TOTAL" if main_label == "TODAY" else "TODAY")
    main_l, alt_l = main_label, alt_label
    if today_tok is None:
        if main_l == "TODAY":
            today_tok = _parse_token_number(main.get("tok"))
        elif alt_l == "TODAY":
            today_tok = _parse_token_number(alt.get("tok"))
        else:
            today_tok = _parse_token_number(main.get("tok"))
    if total_tok is None:
        if main_l == "TOTAL":
            total_tok = _parse_token_number(main.get("tok"))
        elif alt_l == "TOTAL":
            total_tok = _parse_token_number(alt.get("tok"))
        else:
            total_tok = _parse_token_number(alt.get("tok"))

    today_cost_raw = _safe_float(dash.get("today_cost_raw"))
    total_cost_raw = _safe_float(dash.get("total_cost_raw"))
    if today_cost_raw is None and snap is not None and hasattr(snap, "today_cost"):
        today_cost_raw = float(snap.today_cost)
    if total_cost_raw is None and snap is not None and hasattr(snap, "total_cost"):
        total_cost_raw = float(snap.total_cost)

    if today_cost_raw is not None:
        today_cost = dashboard_v2.fmt_cost(today_cost_raw)
    elif main_l == "TODAY" and main.get("cost"):
        today_cost = str(main["cost"])
    elif alt_l == "TODAY" and alt.get("cost"):
        today_cost = str(alt["cost"])
    else:
        today_cost = "--"

    if total_cost_raw is not None:
        total_cost = dashboard_v2.fmt_cost(total_cost_raw)
    elif main_l == "TOTAL" and main.get("cost"):
        total_cost = str(main["cost"])
    elif alt_l == "TOTAL" and alt.get("cost"):
        total_cost = str(alt["cost"])
    elif dash.get("sample"):
        total_cost = "$584.20"
    else:
        roi = ctx.get("roi") if isinstance(ctx.get("roi"), dict) else None
        if roi and roi.get("alltime_cost_usd"):
            total_cost = dashboard_v2.fmt_cost(roi["alltime_cost_usd"])
        else:
            total_cost = "--"

    main_cost = str(main.get("cost") or "").strip()
    if not main_cost:
        main_cost = today_cost if main_label == "TODAY" else (total_cost if main_label == "TOTAL" else "--")
    alt_cost = str(alt.get("cost") or "").strip()
    if not alt_cost:
        alt_cost = today_cost if alt_label == "TODAY" else (total_cost if alt_label == "TOTAL" else "--")

    main_tok = max(0, int(today_tok or 0)) if main_label == "TODAY" else max(0, int(total_tok or 0))
    alt_tok = max(0, int(today_tok or 0)) if alt_label == "TODAY" else max(0, int(total_tok or 0))
    main_tokens = str(main.get("tok") or "").strip() or f"{main_tok:,}"
    alt_tokens = str(alt.get("tok") or "").strip() or dashboard_v2.fmt_tokens(alt_tok)

    return {
        "today_tokens": max(0, int(today_tok or 0)),
        "total_tokens": max(0, int(total_tok or 0)),
        "today_cost": today_cost,
        "total_cost": total_cost,
        "main_label": main_label,
        "alt_label": alt_label,
        "main_tokens": main_tokens,
        "alt_tokens": alt_tokens,
        "main_cost": main_cost,
        "alt_cost": alt_cost,
    }


def _decode_heat_trend(heat: dict, limit: int | None = None) -> list[dict[str, Any]]:
    t_str = str(heat.get("t") or "")
    if not t_str:
        return []
    b64 = dashboard_v2.B64
    start_s = str(heat.get("start") or "")
    start_d: date | None = None
    try:
        if start_s:
            start_d = date.fromisoformat(start_s)
    except ValueError:
        start_d = None

    all_pts: list[dict[str, Any]] = []
    for idx, ch in enumerate(t_str):
        val = 0 if ch == "-" else b64.find(ch)
        if val < 0:
            val = 0
        d_lbl = (start_d + timedelta(days=idx)).strftime("%m-%d") if start_d is not None else f"D{idx + 1}"
        pct_peak = int(round(val * 100.0 / 63.0))
        all_pts.append({"label": d_lbl, "value": float(val), "sub": f"{pct_peak}%", "alert": bool(val >= 54)})
    return all_pts[-limit:] if (limit is not None and limit > 0) else all_pts


def _resolve_token_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    tk = _token_numbers(ctx)
    models = ctx.get("models") if isinstance(ctx.get("models"), dict) else {}
    m_rows = models.get("m") if isinstance(models.get("m"), list) else []
    heat = ctx.get("heat") if isinstance(ctx.get("heat"), dict) else {}

    if field_id in ("tm.today_full", "tm.primary_full"):
        return ResolvedField(field_id=field_id, label="主显示周期 Token (完整位数)", value=tk["main_tokens"],
                             sub=f"{tk['main_label']} · 费用 {tk['main_cost']}")
    if field_id == "tm.primary_cost":
        return ResolvedField(field_id=field_id, label="主显示周期费用", value=tk["main_cost"],
                             sub=f"{tk['main_label']} {tk['main_tokens']}")
    if field_id == "tm.primary_label":
        return ResolvedField(field_id=field_id, label="主显示周期标签", value=tk["main_label"], sub="TODAY / TOTAL")
    if field_id in ("tm.total_short", "tm.alt_short"):
        return ResolvedField(field_id=field_id, label="副显示周期 Token (缩写)", value=tk["alt_tokens"],
                             sub=f"{tk['alt_label']}" + (f" · 费用 {tk['alt_cost']}" if tk["alt_cost"] != "--" else ""))
    if field_id == "tm.alt_label":
        return ResolvedField(field_id=field_id, label="副显示周期标签", value=tk["alt_label"], sub="TODAY / TOTAL")
    if field_id == "tm.today_tokens":
        return ResolvedField(field_id=field_id, label="今日 Token", value=dashboard_v2.fmt_tokens(tk["today_tokens"]), sub=f"费用 {tk['today_cost']}")
    if field_id == "tm.today_cost":
        return ResolvedField(field_id=field_id, label="今日费用", value=tk["today_cost"], sub=f"今日 {dashboard_v2.fmt_tokens(tk['today_tokens'])}")
    if field_id == "tm.total_tokens":
        return ResolvedField(field_id=field_id, label="累计 Token", value=dashboard_v2.fmt_tokens(tk["total_tokens"]), sub=(f"累计 {tk['total_cost']}" if tk["total_cost"] != "--" else "ALL TIME"))
    if field_id == "tm.total_cost":
        return ResolvedField(field_id=field_id, label="累计费用", value=tk["total_cost"], sub=f"累计 {dashboard_v2.fmt_tokens(tk['total_tokens'])}")
    if field_id == "tm.today_goal_pct":
        goal = _safe_int(props.get("goal_tokens"), 1_000_000_000)
        goal = max(1, goal if goal is not None else 1_000_000_000)
        raw_pct = tk["today_tokens"] * 100.0 / float(goal)
        return ResolvedField(
            field_id=field_id, label="今日目标进度", value=f"{int(round(raw_pct))}%",
            sub=f"{dashboard_v2.fmt_tokens(tk['today_tokens'])} / {dashboard_v2.fmt_tokens(goal)}",
            pct=_clamp_pct(raw_pct), is_alert=(raw_pct >= 100.0), unit="%",
        )
    if field_id == "tm.peak_day":
        peak = str(heat.get("peak") or "--")
        active = _safe_int(heat.get("active"))
        return ResolvedField(field_id=field_id, label="单日峰值", value=peak, sub=(f"活跃 {active} 天" if active is not None else "历史峰值"))
    if field_id == "tm.top1_model":
        if m_rows and isinstance(m_rows[0], (list, tuple)) and len(m_rows[0]) >= 3:
            name, tok_s, mpct = str(m_rows[0][0]), str(m_rows[0][1]), _safe_float(m_rows[0][2], 0.0) or 0.0
            return ResolvedField(field_id=field_id, label="主力模型", value=name, sub=f"{tok_s} · {int(round(mpct))}%", pct=_clamp_pct(mpct), unit="%")
        return ResolvedField(field_id=field_id, label="主力模型", value="--", sub="暂无模型统计")
    if field_id == "tm.models_series":
        series = []
        for idx, row in enumerate(m_rows[:tm_source.MAX_MODELS]):
            if not isinstance(row, (list, tuple)) or len(row) < 3:
                continue
            name, tok_s, mpct = str(row[0]), str(row[1]), _safe_float(row[2], 0.0) or 0.0
            series.append({"label": name, "value": float(mpct), "sub": f"{tok_s} ({int(round(mpct))}%)", "alert": bool(idx == 0 and mpct >= 70.0)})
        top_val = series[0]["label"] if series else "--"
        top_pct = _clamp_pct(series[0]["value"]) if series else None
        return ResolvedField(field_id=field_id, label="模型占比排行", value=top_val, sub=f"Top {len(series)} · {models.get('scope', 'TODAY')}", pct=top_pct, unit="%", series=series)
    if field_id == "tm.trend_15d":
        series = _decode_heat_trend(heat, limit=15)
        peak = str(heat.get("peak") or "--")
        act15 = sum(1 for pt in series if pt["value"] > 0)
        return ResolvedField(field_id=field_id, label="近15日趋势", value=f"峰值 {peak}", sub=f"近15日活跃 {act15} 天", series=series)
    if field_id == "tm.trend_all":
        series = _decode_heat_trend(heat, limit=None)
        peak = str(heat.get("peak") or "--")
        active = _safe_int(heat.get("active"))
        if active is None:
            active = sum(1 for pt in series if pt["value"] > 0)
        return ResolvedField(field_id=field_id, label="全周期趋势", value=f"峰值 {peak}", sub=f"共 {len(series)} 天 · 活跃 {active} 天", series=series)
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知 Token 指标")


def _ctx_section(ctx: dict, key: str) -> Any:
    val = ctx.get(key) if isinstance(ctx, dict) else None
    if val:
        return val
    return sample_hub_analytics(_ctx_now(ctx))[key]


def _ctx_primary(ctx: dict) -> str:
    """当前主显示口径（today / total）：优先看 dash.main 的标签，其次看 ctx["primary"]。"""
    dash = ctx.get("dash") if isinstance(ctx, dict) and isinstance(ctx.get("dash"), dict) else {}
    main = dash.get("main") if isinstance(dash.get("main"), dict) else {}
    label = str(main.get("l") or "").strip().upper()
    if label == "TOTAL":
        return "total"
    if label == "TODAY":
        return "today"
    p = str((ctx or {}).get("primary") or "").strip().lower()
    return "total" if p == "total" else "today"


def _scoped_block(section: dict, primary: str) -> dict:
    """取 section["alltime"]（total 口径）或 section 本身（today/month 口径）。"""
    if primary == "total":
        all_block = section.get("alltime") if isinstance(section, dict) else None
        if isinstance(all_block, dict) and all_block:
            return all_block
    return section if isinstance(section, dict) else {}


_TP_WINDOW_CN = {"today": "今日", "week": "近 7 天", "month": "本月", "all": "全部"}


def sample_model_speed() -> dict[str, list[dict]]:
    """示例用的 tokscale 速率行（今日 / 近 7 天 / 本月 / 全部），带 out / ms 以便汇总。"""
    base = [("claude-haiku-5-5", 241.0), ("claude-sonnet-5-5", 153.2), ("gemini-3.8-flash-tiered", 106.4),
            ("claude-opus-5-5", 98.7), ("gemini-4-hydrogen-tiered-high", 95.4),
            ("deepseek-v4.1-flash", 70.3), ("glm-5.3-flash", 48.6), ("gpt-6-luna", 31.9),
            # 下面是示例占比行里的模型名（让示例画布里速率视图也有数）
            ("claude-opus-4-6", 87.4), ("gpt-5.4-codex", 68.4), ("gemini-3.1-pro", 91.2), ("deepseek-v3.2", 55.1),
            ("claude-sonnet-4-5", 118.6), ("gpt-5.4-codex-high", 52.7), ("gemini-3.1-pro-preview", 90.3),
            ("deepseek-v3.2-exp", 49.8), ("qwen3-coder-plus", 63.5), ("kimi-k2", 44.0), ("glm-4.6", 58.2)]
    rows = [{"model": m, "tps": t, "out": t * 600.0, "ms": 600_000.0, "samples": 10} for m, t in base]
    return {w: [dict(r) for r in rows] for w in _TP_WINDOW_CN}


def dash_opts_of(ctx: dict) -> dict:
    """ctx["dash_opts"]（来自 cfg["v2"]）补全默认值：primary / calendar / models_view / speed_window。"""
    o = ctx.get("dash_opts") if isinstance(ctx, dict) and isinstance(ctx.get("dash_opts"), dict) else {}
    sw = str(o.get("speed_window") or "today")
    return {"primary": "total" if o.get("primary") == "total" else "today",
            "calendar": bool(o.get("calendar")),
            "models_view": "speed" if o.get("models_view") == "speed" else "share",
            "speed_window": sw if sw in _TP_WINDOW_CN else "today"}


def tp_window_rows(ctx: dict, window: str | None = None) -> tuple[str, list[dict]]:
    """(窗口, 该窗口的 tokscale 速率行)。ctx 里没有 model_speed 键（单独调用 / 测试）时用示例行。"""
    win = window if window in _TP_WINDOW_CN else dash_opts_of(ctx)["speed_window"]
    src = ctx.get("model_speed") if isinstance(ctx, dict) else None
    if not isinstance(src, dict):
        src = sample_model_speed()
    rows = [r for r in (src.get(win) or []) if isinstance(r, dict)]
    return win, rows


def _tp_sum_speed(rows: list[dict]) -> float | None:
    """Σ生成量 ÷ Σ耗时（tok/s）；没有耗时记录 None。"""
    out = sum(float(r.get("out") or 0.0) for r in rows)
    ms = sum(float(r.get("ms") or 0.0) for r in rows)
    if ms > 0:
        return out * 1000.0 / ms
    tps = [float(r["tps"]) for r in rows if r.get("tps") is not None]
    return (sum(tps) / len(tps)) if tps else None


def _resolve_tp_field(ctx: dict, field_id: str) -> ResolvedField:
    """tp.*：tokscale（model_speed）口径，窗口跟随仪表盘设置 speed_window。"""
    win, rows = tp_window_rows(ctx)
    scope_cn = _TP_WINDOW_CN[win] + "均速"
    rows = sorted(rows, key=lambda r: -float(r.get("tps") or 0.0))
    total = _tp_sum_speed(rows)
    if field_id == "tp.out_tok_s":
        if total is None:
            return ResolvedField(field_id=field_id, label="平均生成速率", value="--", sub=f"{scope_cn} · 暂无速率记录", unit="tok/s")
        return ResolvedField(
            field_id=field_id, label="平均生成速率", value=f"{total:.1f} tok/s",
            sub=f"{scope_cn} · {len(rows)} 个模型", pct=_clamp_pct(total * 100.0 / 160.0), unit="tok/s",
        )
    if field_id == "tp.top_model":
        if rows:
            top = rows[0]
            tps = float(top.get("tps") or 0.0)
            return ResolvedField(
                field_id=field_id, label="最快模型均速", value=f"{tps:.1f} tok/s",
                sub=f"{top.get('model')} · {scope_cn}", pct=_clamp_pct(tps * 100.0 / 160.0), unit="tok/s",
            )
        return ResolvedField(field_id=field_id, label="最快模型均速", value="--", sub="暂无速率记录")
    if field_id == "tp.models_series":
        series = [
            {"label": str(r.get("model") or "?"), "value": float(r.get("tps") or 0.0),
             "sub": f"{float(r.get('tps') or 0.0):.1f} tok/s", "alert": bool(float(r.get("tps") or 0.0) >= 120.0)}
            for r in rows[:6]
        ]
        return ResolvedField(
            field_id=field_id, label="模型平均速率", value=(f"{total:.1f} tok/s" if total is not None else "--"),
            sub=f"{scope_cn} · Top {len(series)}", pct=_clamp_pct((total or 0.0) * 100.0 / 160.0),
            unit="tok/s", series=series,
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知速率指标")


def _resolve_zc_field(ctx: dict, field_id: str) -> ResolvedField:
    """zc.*：ZCode 账本口径。output_tokens 已含 reasoning，解码速度只除一次。"""
    src = ctx.get("zcode") if isinstance(ctx, dict) else None
    z = src if isinstance(src, dict) else {}
    if field_id == "zc.decode_tok_s":
        raw = z.get("decode_tok_s")
        if raw is None:
            return ResolvedField(field_id=field_id, label="ZCode 解码速度", value="--",
                                 sub="ZCode 账本不可用")
        value = float(raw)
        title = str(z.get("title") or z.get("session_id") or "").strip()
        model = str(z.get("model") or "").strip()
        sub = " · ".join(part for part in (title, model, "扣 TTFT") if part)
        return ResolvedField(field_id=field_id, label="ZCode 解码速度", value=f"{value:.1f}",
                             sub=sub, pct=_clamp_pct(value * 100.0 / 160.0), unit="tok/s")
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知 ZCode 指标")


def _resolve_cache_field(ctx: dict, field_id: str) -> ResolvedField:
    cs_all = _ctx_section(ctx, "cache_stats")
    primary = _ctx_primary(ctx)
    cs = _scoped_block(cs_all, primary)
    scope_cn = "累计" if primary == "total" else ("今日" if cs_all.get("scope", "today") == "today" else "本月")
    hit = float(cs.get("hit_pct", 0.0))
    saved = float(cs.get("saved_usd_est", 0.0))
    read_t = int(cs.get("cache_read_tokens", 0))
    if field_id == "cache.hit_pct":
        return ResolvedField(
            field_id=field_id, label="缓存命中率", value=f"{hit:.1f}%",
            sub=f"{scope_cn}命中 {dashboard_v2.fmt_tokens(read_t)} · 省 ${saved:.1f}",
            pct=_clamp_pct(hit), unit="%",
        )
    if field_id == "cache.saved_usd":
        return ResolvedField(
            field_id=field_id, label="缓存估算节省", value=f"${saved:,.2f}",
            sub=f"{scope_cn}命中率 {hit:.1f}%", pct=_clamp_pct(hit),
        )
    if field_id == "cache.anatomy_series":
        tot = max(1, int(cs.get("total_tokens", 0)))
        parts = [
            ("Cache Read", int(cs.get("cache_read_tokens", 0))),
            ("Input", int(cs.get("input_tokens", 0))),
            ("Cache Write", int(cs.get("cache_write_tokens", 0))),
            ("Output", int(cs.get("output_tokens", 0))),
        ]
        if int(cs.get("reasoning_tokens", 0)) > 0:
            parts.append(("Reasoning", int(cs.get("reasoning_tokens", 0))))
        series = [
            {
                "label": lbl,
                "value": round(cnt * 100.0 / tot, 1),
                "sub": dashboard_v2.fmt_tokens(cnt),
                "alert": False,
            }
            for lbl, cnt in parts
        ]
        return ResolvedField(
            field_id=field_id, label="Token 构成解剖", value=f"{hit:.1f}% Cache",
            sub=f"总计 {dashboard_v2.fmt_tokens(tot)}", pct=_clamp_pct(hit), series=series,
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知缓存指标")


def _resolve_roi_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    roi = _ctx_section(ctx, "roi")
    total_scope = _ctx_primary(ctx) == "total"
    m_cost = float(roi.get("month_cost_usd", 0.0))
    all_cost = float(roi.get("alltime_cost_usd", 0.0))
    fee = _safe_float(props.get("sub_fee_usd"), float(roi.get("default_sub_fee_usd", 20.0))) or 20.0
    months = max(1.0, float(roi.get("months_span", 1.0) or 1.0))
    mult = calc_roi(all_cost, fee * months) if total_scope else calc_roi(m_cost, fee)
    scope_cn = "累计" if total_scope else "本月"

    if field_id == "roi.multiplier":
        base = all_cost if total_scope else m_cost
        if total_scope:
            sub = f"{scope_cn}等效 ${base:,.0f} / {months:g}个月×${fee:.0f}"
        else:
            sub = f"{scope_cn}等效 ${base:,.0f} / ${fee:.0f}"
        return ResolvedField(
            field_id=field_id, label="订阅回本倍率", value=f"{mult:.1f}×",
            sub=sub,
            pct=_clamp_pct(mult * 10.0), is_alert=(mult < 1.0), unit="×",
        )
    if field_id == "roi.month_cost":
        return ResolvedField(
            field_id=field_id, label="本月等效费用", value=f"${m_cost:,.2f}",
            sub=f"{calc_roi(m_cost, fee):.1f}× 回本 · 累计 ${all_cost:,.0f}",
        )
    if field_id == "roi.alltime_cost":
        return ResolvedField(
            field_id=field_id, label="累计等效费用", value=f"${all_cost:,.2f}",
            sub=f"本月 ${m_cost:,.0f}",
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知 ROI 指标")


def _resolve_dev_field(ctx: dict, field_id: str) -> ResolvedField:
    devs = _ctx_section(ctx, "devices_split")
    if not isinstance(devs, list) or not devs:
        return ResolvedField(field_id=field_id, label="多机算力", value="--", sub="暂无设备数据")

    if field_id == "dev.count":
        names = " / ".join(str(d["hostname"]) for d in devs[:3])
        return ResolvedField(field_id=field_id, label="同步设备数", value=f"{len(devs)} 台", sub=names)
    if field_id == "dev.primary":
        p = devs[0]
        return ResolvedField(
            field_id=field_id, label="主力算力设备", value=str(p["hostname"]),
            sub=f"今日 {dashboard_v2.fmt_tokens(p['today_tokens'])} · {p['active_clients_count']} 客户端",
        )
    if field_id == "dev.split_series":
        tot_m = max(1, sum(int(d.get("month_tokens", 0)) for d in devs))
        series = [
            {
                "label": str(d["hostname"]),
                "value": round(int(d.get("month_tokens", 0)) * 100.0 / tot_m, 1),
                "sub": f"今 {dashboard_v2.fmt_tokens(d.get('today_tokens', 0))} · 月 {dashboard_v2.fmt_tokens(d.get('month_tokens', 0))}",
                "alert": False,
            }
            for d in devs[:5]
        ]
        return ResolvedField(
            field_id=field_id, label="多机算力分布", value=str(devs[0]["hostname"]),
            sub=f"共 {len(devs)} 台设备", series=series,
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知设备指标")


def _resolve_sess_field(ctx: dict, field_id: str) -> ResolvedField:
    ss = _ctx_section(ctx, "sessions_summary")
    sc = int(ss.get("session_count", 0))
    sub_n = int(ss.get("subagent_count", 0))
    msgs = int(ss.get("message_count", 0))
    proj = str(ss.get("top_project") or "Workspace")
    lmod = str(ss.get("latest_model") or "--")

    if field_id == "sess.count":
        return ResolvedField(field_id=field_id, label="活跃会话数", value=f"{sc} 会话", sub=f"{msgs} 条消息 · {proj}")
    if field_id == "sess.subagents":
        return ResolvedField(
            field_id=field_id, label="Swarm 子代理", value=f"{sub_n} 子代理",
            sub=f"共 {sc} 会话 · {proj}", is_alert=(sub_n >= 4),
        )
    if field_id == "sess.top_project":
        return ResolvedField(field_id=field_id, label="主力项目", value=proj, sub=f"{sc} 会话 · {lmod}")
    if field_id == "sess.latest_model":
        return ResolvedField(field_id=field_id, label="最近使用模型", value=lmod, sub=f"项目 {proj}")
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知会话指标")


def _resolve_streak_field(ctx: dict, field_id: str) -> ResolvedField:
    st = _ctx_section(ctx, "streak")
    cur = int(st.get("current_streak_days", 0))
    best = int(st.get("best_streak_days", 0))
    total = int(st.get("active_days_total", 0))
    if field_id == "streak.current":
        return ResolvedField(
            field_id=field_id, label="连续编码天数", value=f"{cur} 天",
            sub=f"最长 {best} 天 · 累计 {total} 天",
            pct=_clamp_pct(cur * 100.0 / float(max(14, best))), unit="天",
        )
    if field_id == "streak.best":
        return ResolvedField(
            field_id=field_id, label="最长连续记录", value=f"{best} 天",
            sub=f"当前连续 {cur} 天", unit="天",
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知连续指标")


# ---------------------------------------------------------------------------
# 9. 待办、硬件/PC 遥测、时间、自定义与倒数日解析
# ---------------------------------------------------------------------------
def _resolve_todo_field(ctx: dict, field_id: str) -> ResolvedField:
    raw_todos = ctx.get("todos") if isinstance(ctx, dict) else None
    items = todo_page.normalize_items(raw_todos) if isinstance(raw_todos, list) else []
    total = len(items)
    done = sum(1 for it in items if it["done"])
    pending_items = [it for it in items if not it["done"]]
    imp_items = [it for it in pending_items if it["important"]]
    pending = len(pending_items)
    imp_n = len(imp_items)
    pct = round(done * 100.0 / total, 1) if total > 0 else 0.0

    if field_id == "todo.done_pct":
        sub_s = "暂无待办" if total == 0 else ("全部完成" if done == total else f"{done}/{total} 已完成")
        return ResolvedField(field_id=field_id, label="待办完成率", value=f"{int(round(pct))}%", sub=sub_s, pct=_clamp_pct(pct), unit="%")
    if field_id == "todo.counts":
        sub_s = f"余 {pending} 项 · {imp_n} 重要" if imp_n else f"余 {pending} 项"
        return ResolvedField(field_id=field_id, label="待办计数", value=f"{done}/{total} 完成", sub=sub_s, pct=_clamp_pct(pct) if total > 0 else 0.0, is_alert=(imp_n > 0))
    if field_id == "todo.pending_count":
        return ResolvedField(field_id=field_id, label="待办剩余", value=f"{pending} 项", sub=(f"含 {imp_n} 项重要" if imp_n else ("全部清零" if total > 0 else "暂无待办")), is_alert=(imp_n > 0 or pending >= 5))
    if field_id == "todo.important_count":
        return ResolvedField(field_id=field_id, label="重要待办", value=f"{imp_n} 项", sub=(imp_items[0]["text"] if imp_items else "暂无紧急待办"), is_alert=(imp_n > 0))
    if field_id == "todo.top_important":
        if imp_items:
            return ResolvedField(field_id=field_id, label="首要重要待办", value=imp_items[0]["text"], sub=f"重要待办 · 共 {imp_n} 项", is_alert=True)
        return ResolvedField(field_id=field_id, label="首要重要待办", value="暂无重要待办", sub=f"未完成 {pending} 项", is_alert=False)
    if field_id == "todo.next_item":
        if pending_items:
            nxt = pending_items[0]
            return ResolvedField(field_id=field_id, label="下一条待办", value=nxt["text"], sub=("重要待办" if nxt["important"] else f"待办 · 余 {pending} 项"), is_alert=bool(nxt["important"]))
        return ResolvedField(field_id=field_id, label="下一条待办", value="全部已完成" if total > 0 else "暂无待办", sub=f"{done}/{total} 完成", is_alert=False)
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知待办指标")


def _resolve_pc_field(ctx: dict, field_id: str) -> ResolvedField:
    pc = ctx.get("pc_stats") if isinstance(ctx, dict) and isinstance(ctx.get("pc_stats"), dict) else get_pc_stats()
    cpu = float(pc.get("cpu_pct", 0.0))
    mem = float(pc.get("mem_pct", 0.0))
    mem_used = float(pc.get("mem_used_gb", 0.0))
    mem_tot = float(pc.get("mem_total_gb", 0.0))
    disk_free = float(pc.get("disk_free_gb", 0.0))
    disk_pct = float(pc.get("disk_used_pct", 0.0))
    uptime_str = str(pc.get("uptime_str") or "开机 --")

    if field_id == "pc.uptime":
        return ResolvedField(
            field_id=field_id, label="运行时长", value=uptime_str,
            sub=f"内存 {int(round(mem))}% · 磁盘余 {disk_free:.0f}G",
        )
    if field_id == "pc.mem_pct":
        sub_s = f"{mem_used:.0f} / {mem_tot:.0f} GB (5%档)" if mem_tot > 0 else f"已用 {mem_used:.1f} GB"
        return ResolvedField(
            field_id=field_id, label="内存档位", value=f"{int(round(mem))}%",
            sub=sub_s, pct=_clamp_pct(mem), is_alert=(mem >= 85.0), unit="%",
        )
    if field_id == "pc.disk_free":
        return ResolvedField(
            field_id=field_id, label="系统盘可用", value=f"{disk_free:.0f} GB",
            sub=f"已用 {int(round(disk_pct))}%", pct=_clamp_pct(disk_pct),
            is_alert=(0 < disk_free <= 20.0), unit="GB",
        )
    if field_id == "pc.cpu_pct":
        return ResolvedField(
            field_id=field_id, label="CPU 占用", value=f"{int(round(cpu))}%",
            sub="瞬时负载 (易波动)", pct=_clamp_pct(cpu), is_alert=(cpu >= 85.0), unit="%",
        )
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知主机指标")


def _resolve_system_field(ctx: dict, field_id: str) -> ResolvedField:
    now = _ctx_now(ctx)

    if field_id == "hw.mouse_pct":
        mouse = ctx.get("mouse") if isinstance(ctx.get("mouse"), dict) else {}
        st = str(mouse.get("st") or "na")
        pct = _safe_int(mouse.get("pct"))
        chg = bool(mouse.get("chg"))
        at = str(mouse.get("at") or "")
        if st == "na" or pct is None:
            return ResolvedField(field_id=field_id, label="鼠标电量", value="--", sub=("已休眠" if st == "off" else "未连接"), pct=None, is_alert=False, unit="%")
        pct = max(0, min(100, pct))
        sub_s = "充电中" if chg else ("电量偏低" if pct <= 15 else (f"更新 {at}" if at else "电量正常"))
        return ResolvedField(field_id=field_id, label="鼠标电量", value=f"{pct}%", sub=sub_s, pct=float(pct), is_alert=(pct <= 15), unit="%")

    if field_id == "hw.link_status":
        link = ctx.get("link_status") if isinstance(ctx.get("link_status"), dict) else None
        if link is None and isinstance(ctx.get("link"), dict):
            link = ctx["link"]
        if link is not None:
            connected = bool(link.get("connected"))
            val = str(link.get("label") or ("已连接" if connected else "未连接"))
            sub_s = str(link.get("detail") or link.get("transport") or "")
            return ResolvedField(field_id=field_id, label="设备连接", value=val, sub=sub_s, is_alert=(not connected))
        dash = ctx.get("dash") if isinstance(ctx.get("dash"), dict) else {}
        if dash.get("sample"):
            return ResolvedField(field_id=field_id, label="设备连接", value="预览模式", sub="本地示例数据", is_alert=False)
        ok = dash.get("st") == "ok"
        return ResolvedField(field_id=field_id, label="设备连接", value="数据在线" if ok else "等待同步", sub=f"更新 {dash.get('time', '--')}", is_alert=(not ok))

    if field_id == "time.clock":
        return ResolvedField(field_id=field_id, label="当前时间", value=now.strftime("%H:%M"), sub=f"{now.strftime('%m-%d')} {_WEEKDAYS_CN[now.weekday()]}")
    if field_id == "time.date_week":
        wk_no = now.isocalendar().week
        return ResolvedField(
            field_id=field_id, label="日期与星期",
            value=f"{now.strftime('%m-%d')} {_WEEKDAYS_CN[now.weekday()]}",
            sub=f"{now.year} · 第{wk_no}周",
        )
    if field_id == "time.quarter_slot":
        q_idx = now.hour * 4 + (now.minute // 15)
        q_min = (now.minute // 15) * 15
        pct = round(q_idx * 100.0 / 96.0, 1)
        return ResolvedField(
            field_id=field_id, label="15分刻钟点阵",
            value=f"{q_idx}/96",
            sub=f"{now.hour:02d}:{q_min:02d} 刻 · 每15分钟更新",
            pct=_clamp_pct(pct), unit="刻",
        )
    if field_id == "time.date":
        return ResolvedField(field_id=field_id, label="今日日期", value=now.strftime("%Y-%m-%d"), sub=_WEEKDAYS_CN[now.weekday()])
    if field_id == "time.weekday":
        wk_no = now.isocalendar().week
        return ResolvedField(field_id=field_id, label="星期", value=_WEEKDAYS_CN[now.weekday()], sub=f"{_WEEKDAYS_EN[now.weekday()]} · 第{wk_no}周")

    sec_in_day = now.hour * 3600 + now.minute * 60 + now.second
    if field_id == "time.day_pct":
        pct = round(sec_in_day * 100.0 / 86400.0, 1)
        return ResolvedField(field_id=field_id, label="今日已过", value=f"{int(round(pct))}%", sub=f"{now.strftime('%H:%M')} / 24:00", pct=_clamp_pct(pct), unit="%")
    if field_id == "time.week_pct":
        sec_in_week = now.weekday() * 86400 + sec_in_day
        pct = round(sec_in_week * 100.0 / (7 * 86400.0), 1)
        return ResolvedField(field_id=field_id, label="本周已过", value=f"{int(round(pct))}%", sub=f"{_WEEKDAYS_CN[now.weekday()]} · {now.weekday() + 1}/7天", pct=_clamp_pct(pct), unit="%")
    if field_id == "time.month_pct":
        dim = calendar.monthrange(now.year, now.month)[1]
        sec_in_month = (now.day - 1) * 86400 + sec_in_day
        pct = round(sec_in_month * 100.0 / (dim * 86400.0), 1)
        return ResolvedField(field_id=field_id, label="本月已过", value=f"{int(round(pct))}%", sub=f"{now.day}/{dim} 日", pct=_clamp_pct(pct), unit="%")
    if field_id == "time.year_pct":
        diy = 366 if calendar.isleap(now.year) else 365
        yday = now.timetuple().tm_yday
        sec_in_year = (yday - 1) * 86400 + sec_in_day
        pct = round(sec_in_year * 100.0 / (diy * 86400.0), 1)
        return ResolvedField(field_id=field_id, label="今年已过", value=f"{int(round(pct))}%", sub=f"第 {yday}/{diy} 天", pct=_clamp_pct(pct), unit="%")
    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知系统指标")


def _resolve_custom_field(ctx: dict, field_id: str, props: dict) -> ResolvedField:
    if field_id == "custom.text":
        title = str(props.get("custom_title") or "MEMO")
        text = str(props.get("custom_text") if props.get("custom_text") is not None else "Stay Focused")
        sub = str(props.get("custom_sub") or "")
        return ResolvedField(field_id=field_id, label=title, value=text, sub=sub)

    if field_id == "custom.countdown":
        now = _ctx_now(ctx)
        today = now.date()
        target_str = str(props.get("target_date") or "2026-12-31").strip()
        title = str(props.get("target_title") or "跨年").strip() or "倒数日"
        try:
            target_d = date.fromisoformat(target_str)
        except ValueError:
            return ResolvedField(field_id=field_id, label=title, value="--", sub=f"无效日期 {target_str}", pct=0.0, unit="天")

        diff = (target_d - today).days
        start_str = str(props.get("start_date") or "").strip()
        start_d: date | None = None
        if start_str:
            try:
                start_d = date.fromisoformat(start_str)
            except ValueError:
                start_d = None

        if diff > 0:
            if start_d is not None and start_d < target_d:
                span = (target_d - start_d).days
                pct = _clamp_pct((today - start_d).days * 100.0 / float(span))
            else:
                pct = _clamp_pct((365.0 - diff) * 100.0 / 365.0)
            return ResolvedField(field_id=field_id, label=title, value=f"还有 {diff} 天", sub=f"目标 {target_d.isoformat()}", pct=pct, is_alert=(diff <= 7), unit="天")
        if diff == 0:
            return ResolvedField(field_id=field_id, label=title, value="就是今天!", sub=f"目标 {target_d.isoformat()}", pct=100.0, is_alert=True, unit="天")
        return ResolvedField(field_id=field_id, label=title, value=f"已过 {-diff} 天", sub=f"目标 {target_d.isoformat()}", pct=100.0, is_alert=False, unit="天")

    return ResolvedField(field_id=field_id, label=field_id, value="--", sub="未知自定义指标")


# ---------------------------------------------------------------------------
# 10. 公共入口：enrich_studio_context / resolve_field / list_data_fields
# ---------------------------------------------------------------------------
def _stable_generation(sig: tuple[Any, ...]) -> int:
    global _GEN_COUNTER, _GEN_LAST_SIG, _GEN_LAST_VAL
    with _GEN_LOCK:
        if _GEN_LAST_SIG == sig:
            return _GEN_LAST_VAL
        _GEN_COUNTER += 1
        _GEN_LAST_SIG = sig
        _GEN_LAST_VAL = _GEN_COUNTER
        return _GEN_LAST_VAL


def _tp_sig(ctx: dict) -> tuple:
    """速率数据 + 仪表盘设置的签名：变了画布组件缓存要失效。"""
    o = dash_opts_of(ctx)
    ms = ctx.get("model_speed") if isinstance(ctx.get("model_speed"), dict) else {}
    rows = ms.get(o["speed_window"]) or []
    return (o["models_view"], o["speed_window"], o["primary"], o["calendar"],
            tuple((r.get("model"), round(float(r.get("tps") or 0.0), 1)) for r in rows[:12] if isinstance(r, dict)))


def enrich_studio_context(
    ctx: dict,
    cfg: dict | None = None,
    allow_network_weather: bool = False,
) -> dict:
    """增强 Studio 渲染上下文：0ms Hub 缓存、全量遥测、富天气与稳定数据版本号 `_gen`。"""
    out = dict(ctx) if isinstance(ctx, dict) else {}
    now = _ctx_now(out)
    out["now"] = now

    # 1) 天气富化
    wx_opts = weather_mod.weather_options(cfg) if isinstance(cfg, dict) else None
    place = (wx_opts or {}).get("place") or (
        str(out["weather"].get("place") or "") if isinstance(out.get("weather"), dict) else ""
    ) or "Shanghai"

    cur_wx = out.get("weather") if isinstance(out.get("weather"), dict) else None
    has_rich = bool(cur_wx and isinstance(cur_wx.get("hourly"), list) and cur_wx.get("hourly"))

    if not has_rich:
        rich_wx = None
        if wx_opts and wx_opts.get("lat") is not None and wx_opts.get("lon") is not None:
            lat, lon = float(wx_opts["lat"]), float(wx_opts["lon"])
            rich_wx = get_cached_rich_weather(lat, lon, place=place)
            if rich_wx is None and allow_network_weather:
                rich_wx = fetch_rich_weather(lat, lon, place=place)
        if rich_wx is not None:
            out["weather"] = rich_wx
        elif cur_wx is None or cur_wx.get("sample"):
            out["weather"] = sample_rich_weather(place=place, now=now)
        else:
            merged = dict(cur_wx)
            merged.setdefault("hourly", [])
            merged.setdefault("precipitation", 0.0)
            out["weather"] = merged

    # 2) Hub 0ms 缓存 & 深度遥测挂载
    v2 = cfg.get("v2") if isinstance(cfg, dict) and isinstance(cfg.get("v2"), dict) else {}
    tm_file = v2.get("tm_file")
    dash_is_sample = bool(isinstance(out.get("dash"), dict) and out["dash"].get("sample"))
    hub_gen = 0
    analytics: dict[str, Any] | None = None

    if isinstance(out.get("_raw_hub"), dict):
        analytics = extract_hub_analytics(out["_raw_hub"], now)
    elif tm_file or (isinstance(cfg, dict) and not dash_is_sample):
        _, snap, cached_analytics, hub_gen = get_cached_hub_data(tm_file, now, keep_last=True)
        if snap is not None and "tm_snapshot" not in out:
            out["tm_snapshot"] = snap
        analytics = cached_analytics
    elif cfg is None and not dash_is_sample and "harnesses" not in out:
        _, snap, cached_analytics, hub_gen = get_cached_hub_data(None, now, keep_last=True)
        if snap is not None and "tm_snapshot" not in out:
            out["tm_snapshot"] = snap
        analytics = cached_analytics

    if analytics is None:
        analytics = sample_hub_analytics(now)

    for sec_key in ("harnesses", "cache_stats", "roi", "devices_split", "sessions_summary", "streak"):
        if sec_key not in out or not out[sec_key]:
            out[sec_key] = analytics[sec_key]

    # 3) 本机硬件遥测（5s 缓存）
    if "pc_stats" not in out or not isinstance(out.get("pc_stats"), dict):
        out["pc_stats"] = get_pc_stats()

    if isinstance(out.get("todos"), list):
        out["todos"] = todo_page.normalize_items(out["todos"])

    out["quota_providers"] = [
        str(p.get("n") or p.get("name") or "")
        for p in _extract_quota_providers(out)
        if p.get("n") or p.get("name")
    ]

    # 4) 稳定单调数据版本号（仅当核心数据源变化时递增，拖动期间保持不变）
    wx = out.get("weather") if isinstance(out.get("weather"), dict) else {}
    mouse = out.get("mouse") if isinstance(out.get("mouse"), dict) else {}
    dash = out.get("dash") if isinstance(out.get("dash"), dict) else {}
    todos = out.get("todos") if isinstance(out.get("todos"), list) else []
    pc = out.get("pc_stats") if isinstance(out.get("pc_stats"), dict) else {}
    todo_sig = tuple((it.get("text", ""), bool(it.get("done")), bool(it.get("important"))) for it in todos[:12])
    sig = (
        hub_gen,
        now.strftime("%Y-%m-%d %H:%M"),
        wx.get("place"),
        wx.get("time"),
        wx.get("temp"),
        wx.get("sample"),
        dash.get("time"),
        dash.get("today_tokens_raw"),
        mouse.get("st"),
        mouse.get("pct"),
        mouse.get("chg"),
        todo_sig,
        int(round(float(pc.get("mem_pct", 0.0)))),
        int(round(float(pc.get("disk_free_gb", 0.0)))),
        int(pc.get("uptime_hours", 0)),
        _tp_sig(out),
    )
    out["_gen"] = _stable_generation(sig)
    return out



# ---------------------------------------------------------------------------
# 原样窗口字段（和固件仪表盘同一份 quota 消息）：qw.<厂商>.<i> / plan / name / bal / txt.<i>
#   以及 tm.model.<i>（今日模型排行逐行）与 wx.cond / wx.hi / wx.lo
# ---------------------------------------------------------------------------
QUOTA_ALERT_PCT = 10   # 和固件 drawMicroBar 一致：剩余 <=10% 标红


def _norm_win_key(raw) -> str:
    return re.sub(r"[^0-9a-z]", "", str(raw or "").lower())


def _resolve_qw_field(ctx: dict, field_id: str) -> ResolvedField:
    parts = field_id.split(".")
    if len(parts) < 3:
        return ResolvedField(field_id=field_id, label=field_id, value="--", sub="格式无效")
    prov = _find_provider(_extract_quota_providers(ctx), parts[1])
    if prov is None:
        return ResolvedField(field_id=field_id, label=parts[1], value="--", sub="未找到该厂商")
    name = str(prov.get("n") or prov.get("name") or parts[1])
    key = parts[2]
    if key == "plan":
        return ResolvedField(field_id=field_id, label=f"{name} 套餐", value=str(prov.get("plan") or ""), sub=name)
    if key == "name":
        return ResolvedField(field_id=field_id, label=f"{name} 名称", value=name, sub=str(prov.get("plan") or ""))
    if key == "bal":
        bal = str(prov.get("bal") or "--")
        return ResolvedField(field_id=field_id, label=f"{name} 余额", value=bal, sub=str(prov.get("plan") or ""))
    if key == "txt":
        txts = prov.get("txt") if isinstance(prov.get("txt"), list) else []
        idx = _safe_int(parts[3] if len(parts) > 3 else 0, 0) or 0
        t = txts[idx] if 0 <= idx < len(txts) and isinstance(txts[idx], dict) else {}
        return ResolvedField(field_id=field_id, label=f"{name} 附注", value=str(t.get("s") or ""), sub="")
    items = prov.get("i") if isinstance(prov.get("i"), list) else []
    if key.startswith("@"):
        # 按窗口名取：@5h / @week / @month / @gem5h / @gemweek / @cg5h / @cgweek（忽略大小写、空格、斜杠）
        want = _norm_win_key(key[1:])
        it = next((x for x in items if isinstance(x, dict) and _norm_win_key(x.get("l")) == want), None)
        if it is None:
            return ResolvedField(field_id=field_id, label=key[1:], value="--", sub="", pct=None)
    else:
        idx = _safe_int(key, -1)
        if idx is None or not (0 <= idx < len(items)) or not isinstance(items[idx], dict):
            return ResolvedField(field_id=field_id, label=f"{name} 窗口", value="--", sub="")
        it = items[idx]
    left = _safe_int(it.get("left"))
    return ResolvedField(
        field_id=field_id, label=str(it.get("l") or ""), value=f"{left}%" if left is not None else "--",
        sub=str(it.get("rst") or ""), pct=float(left) if left is not None else None,
        is_alert=left is not None and left <= QUOTA_ALERT_PCT,
    )


def _resolve_model_row(ctx: dict, field_id: str) -> ResolvedField:
    parts = field_id.split(".")
    idx = _safe_int(parts[2] if len(parts) > 2 else 0, 0) or 0
    models = ctx.get("models") if isinstance(ctx.get("models"), dict) else {}
    rows = models.get("m") if isinstance(models.get("m"), list) else []
    if not (0 <= idx < len(rows)) or not isinstance(rows[idx], (list, tuple)) or len(rows[idx]) < 3:
        return ResolvedField(field_id=field_id, label="", value="", sub="")
    name, tok, pct = rows[idx][0], rows[idx][1], rows[idx][2]
    pct_i = _safe_int(pct, 0) or 0
    return ResolvedField(field_id=field_id, label=str(name), value=str(tok), sub=f"{pct_i}%", pct=float(pct_i))


def _resolve_wx_extra(ctx: dict, field_id: str) -> ResolvedField:
    wx = _ctx_weather(ctx)
    code = _safe_int(wx.get("code"), 0) or 0
    daily = wx.get("daily") if isinstance(wx.get("daily"), list) else []
    d0 = daily[0] if daily and isinstance(daily[0], dict) else {}
    if field_id in ("wx.updated", "wx.updated_date", "wx.updated_time", "wx.weekday"):
        dt = _parse_local_dt(str(wx.get("time") or ""))
        if dt is None:
            return ResolvedField(field_id=field_id, label="天气更新时间", value="--", sub="")
        if field_id == "wx.updated_date":
            return ResolvedField(field_id=field_id, label="天气数据日期", value=dt.strftime("%m-%d"), sub="")
        if field_id == "wx.updated_time":
            return ResolvedField(field_id=field_id, label="天气更新时间", value=dt.strftime("%H:%M"), sub="")
        if field_id == "wx.weekday":
            return ResolvedField(field_id=field_id, label="天气日期星期", value=_WEEKDAYS_EN[dt.weekday()], sub="")
        return ResolvedField(field_id=field_id, label="天气更新时间", value=dt.strftime("%m-%d %H:%M"), sub="")
    if field_id == "wx.daily_3d":
        series = []
        max_pop = 0
        for idx, d in enumerate(daily[:3]):
            if not isinstance(d, dict):
                continue
            dt = _parse_local_dt(str(d.get("date") or "") + "T00:00")
            lbl = _WEEKDAYS_EN[dt.weekday()] if dt is not None else "--"
            tx = _safe_int(d.get("tmax"))
            tn = _safe_int(d.get("tmin"))
            pop = int(_safe_int(d.get("pop"), 0) or 0)
            dc = int(_safe_int(d.get("code"), 0) or 0)
            max_pop = max(max_pop, pop)
            series.append({
                "label": lbl,
                "value": float(tx if tx is not None else 0),
                "sub": f"{tn if tn is not None else '-'}~{tx if tx is not None else '-'}° {pop}%",
                "alert": bool(pop >= 60 or dc >= 65),
            })
        val_s = f"{d0.get('tmin', '-')}~{d0.get('tmax', '-')}°C" if d0 else "--"
        return ResolvedField(
            field_id=field_id, label="3日天气预报", value=val_s,
            sub=f"未来{len(series)}日 · 最高降水 {max_pop}%",
            is_alert=(max_pop >= 70), unit="°C", series=series,
        )
    if field_id == "wx.range_pct":
        # 现在气温在今日最低~最高之间的位置（0~100），给「今日温度区间」条用
        lo, hi = _safe_float(d0.get("tmin_c", d0.get("tmin"))), _safe_float(d0.get("tmax_c", d0.get("tmax")))
        now_t = _safe_float(wx.get("temp_c", wx.get("temp")))
        if lo is None or hi is None or now_t is None or hi <= lo:
            return ResolvedField(field_id=field_id, label="今日温度位置", value="--", sub="")
        pct = max(0.0, min(100.0, (now_t - lo) / (hi - lo) * 100.0))
        return ResolvedField(field_id=field_id, label="今日温度位置", value=f"{int(round(pct))}%",
                             sub=f"{int(round(lo))}~{int(round(hi))}°", pct=pct)
    if field_id == "wx.rain_prob_3h":
        # 未来 3 小时内（含当前小时）最高降雨概率
        slots = [h for off, h, _dt in _indexed_hourly(wx, _ctx_now(ctx)) if 0 <= off <= 3]
        probs = [_safe_int(h.get("prob"), 0) or 0 for h in slots]
        if not probs:
            return ResolvedField(field_id=field_id, label="3h 降雨率", value="--", sub="")
        mx = max(probs)
        return ResolvedField(field_id=field_id, label="3h 降雨率", value=f"{mx}%", sub="未来 3 小时",
                             pct=float(mx), is_alert=mx >= 50)
    if field_id == "wx.place":
        return ResolvedField(field_id=field_id, label="城市", value=str(wx.get("place") or ""), sub="")
    if field_id == "wx.cond_en":
        return ResolvedField(field_id=field_id, label="天气现象 (英文)", value=weather_desc_en(code),
                             sub=str(wx.get("place") or ""))
    if field_id == "wx.cond":
        return ResolvedField(field_id=field_id, label="天气现象", value=weather_desc_cn(code), sub=str(wx.get("place") or ""))
    key = "tmax" if field_id == "wx.hi" else "tmin"
    v = _safe_int(d0.get(key))
    if v is None:
        hourly = [h for h in (wx.get("hourly") or []) if isinstance(h, dict) and h.get("temp") is not None]
        temps = [float(h["temp"]) for h in hourly[:24]]
        if temps:
            v = int(round(max(temps) if key == "tmax" else min(temps)))
    return ResolvedField(field_id=field_id, label="今日最高" if key == "tmax" else "今日最低",
                         value=f"{v}°" if v is not None else "--", sub="")


def resolve_field(ctx: dict, field_id: str, props: dict | None = None) -> ResolvedField:
    """将任意原子 field_id 解析为 ResolvedField；安全快速，绝不抛出异常。"""
    fid = str(field_id or "").strip()
    p = props if isinstance(props, dict) else {}
    safe_ctx = ctx if isinstance(ctx, dict) else {}
    if not fid:
        return ResolvedField(field_id="", label="未选择", value="--", sub="请选择数据源")
    try:
        if fid.startswith("qw."):
            return _resolve_qw_field(safe_ctx, fid)
        if fid.startswith("tm.model."):
            return _resolve_model_row(safe_ctx, fid)
        if fid == "time.md_en":
            nw = _ctx_now(safe_ctx)
            return ResolvedField(field_id=fid, label="日期 (11-28 SAT)",
                                 value=f"{nw:%m-%d} {_WEEKDAYS_EN[nw.weekday()]}", sub=f"{nw:%H:%M}")
        if fid in ("wx.cond", "wx.cond_en", "wx.hi", "wx.lo", "wx.range_pct", "wx.place", "wx.rain_prob_3h",
                   "wx.updated", "wx.updated_date", "wx.updated_time", "wx.weekday", "wx.daily_3d"):
            return _resolve_wx_extra(safe_ctx, fid)
        if fid.startswith("wx."):
            return _resolve_weather_field(safe_ctx, fid, p)
        if fid.startswith("quota."):
            return _resolve_quota_field(safe_ctx, fid, p)
        if fid.startswith("harness."):
            return _resolve_harness_field(safe_ctx, fid, p)
        if fid.startswith("pace."):
            return _resolve_pace_field(safe_ctx, fid)
        if fid.startswith("tm."):
            return _resolve_token_field(safe_ctx, fid, p)
        if fid.startswith("tp."):
            return _resolve_tp_field(safe_ctx, fid)
        if fid.startswith("zc."):
            return _resolve_zc_field(safe_ctx, fid)
        if fid.startswith("cache."):
            return _resolve_cache_field(safe_ctx, fid)
        if fid.startswith("roi."):
            return _resolve_roi_field(safe_ctx, fid, p)
        if fid.startswith("dev."):
            return _resolve_dev_field(safe_ctx, fid)
        if fid.startswith("sess."):
            return _resolve_sess_field(safe_ctx, fid)
        if fid.startswith("streak."):
            return _resolve_streak_field(safe_ctx, fid)
        if fid.startswith("todo."):
            return _resolve_todo_field(safe_ctx, fid)
        if fid.startswith("pc."):
            return _resolve_pc_field(safe_ctx, fid)
        if fid.startswith("hw.") or fid.startswith("time."):
            return _resolve_system_field(safe_ctx, fid)
        if fid.startswith("custom."):
            return _resolve_custom_field(safe_ctx, fid, p)
        return ResolvedField(field_id=fid, label=fid, value="--", sub="未知指标")
    except Exception as exc:  # noqa: BLE001
        log.debug("resolve_field(%r) failed safely: %s", fid, exc)
        return ResolvedField(field_id=fid, label=fid, value="--", sub="解析异常")


_STATIC_FIELDS: tuple[tuple[str, str, str, str, bool, bool], ...] = (
    # weather
    ("wx.rain_eta", "weather", "几小时后有雨 (降雨预测)", "alert", True, False),
    ("wx.rain_prob_12h", "weather", "未来12h最高降雨率", "pct", True, False),
    ("wx.hourly_rain_12h", "weather", "12h 逐时降雨预测曲线", "series", True, True),
    ("wx.hourly_temp_12h", "weather", "12h 逐时气温变化曲线", "series", False, True),
    ("wx.temp", "weather", "实时气温与天气现象", "metric", False, False),
    ("wx.feels_like", "weather", "体感温度与温差", "metric", False, False),
    ("wx.humidity", "weather", "空气湿度", "pct", True, False),
    ("wx.wind", "weather", "风向与风速", "metric", True, False),
    ("wx.uv", "weather", "紫外线指数与防护", "pct", True, False),
    ("wx.pressure", "weather", "大气压强", "metric", True, False),
    ("wx.daylight", "weather", "日出日落与白昼进度", "pct", True, False),
    ("wx.temp_delta", "weather", "明日升降温提醒", "alert", False, False),
    ("wx.alert", "weather", "天气灾害与强降雨预警", "alert", False, False),
    ("wx.daily_5d", "weather", "未来5日天气预报", "series", False, True),
    ("wx.daily_3d", "weather", "未来3日天气预报 (英文星期)", "series", False, True),
    ("wx.updated", "weather", "天气更新时间 (MM-DD HH:MM)", "metric", False, False),
    ("wx.updated_date", "weather", "天气数据日期 (MM-DD)", "text", False, False),
    ("wx.updated_time", "weather", "天气更新时间 (HH:MM)", "text", False, False),
    ("wx.weekday", "weather", "天气日期星期 (WED)", "text", False, False),
    # quota + pace
    ("quota.lowest", "quota", "全平台最低剩余额度", "pct", True, False),
    ("pace.worst", "quota", "全平台最紧额度配速预警", "alert", True, False),
    # tokens + throughput + cache + roi + dev + sess + streak
    ("tm.today_tokens", "tokens", "今日 Token 消耗", "metric", False, False),
    ("tm.today_cost", "tokens", "今日费用", "metric", False, False),
    ("tm.total_tokens", "tokens", "累计 Token 消耗", "metric", False, False),
    ("tm.total_cost", "tokens", "累计总费用", "metric", False, False),
    ("tm.primary_full", "tokens", "主显示周期 Token (完整位数，随今日/累计切换)", "metric", False, False),
    ("tm.primary_cost", "tokens", "主显示周期费用 (随今日/累计切换)", "metric", False, False),
    ("tm.primary_label", "tokens", "主显示周期标签 (TODAY / TOTAL)", "text", False, False),
    ("tm.alt_short", "tokens", "副显示周期 Token (缩写，随今日/累计切换)", "metric", False, False),
    ("tm.alt_label", "tokens", "副显示周期标签 (TODAY / TOTAL)", "text", False, False),
    ("tm.today_goal_pct", "tokens", "今日 Token 目标进度", "pct", True, False),
    ("tm.peak_day", "tokens", "历史单日峰值", "metric", False, False),
    ("tm.top1_model", "tokens", "主力模型 (Top 1)", "pct", True, False),
    ("tm.models_series", "tokens", "模型占比排行序列", "series", True, True),
    ("tm.trend_15d", "tokens", "近15日活跃趋势序列", "series", False, True),
    ("tm.trend_all", "tokens", "全周期活跃趋势序列", "series", False, True),
    ("tp.out_tok_s", "tokens", "平均生成速率 (tokscale，随仪表盘速率统计窗口)", "pct", True, False),
    ("zc.decode_tok_s", "tokens", "ZCode 当前会话解码速度 (output ÷ (duration − TTFT)，不重复加 reasoning)", "pct", True, False),
    ("tp.top_model", "tokens", "最快模型平均速率 (tokscale)", "metric", True, False),
    ("tp.models_series", "tokens", "各模型平均速率排行 (tokscale)", "series", True, True),
    ("cache.hit_pct", "tokens", "Prompt Cache 命中率 (随今日/累计)", "pct", True, False),
    ("cache.saved_usd", "tokens", "缓存估算节省费用", "metric", True, False),
    ("cache.anatomy_series", "tokens", "Token 构成解剖序列", "series", True, True),
    ("roi.multiplier", "tokens", "订阅回本倍率 (ROI，随今日/累计)", "pct", True, False),
    ("roi.month_cost", "tokens", "本月等效 API 费用", "metric", False, False),
    ("roi.alltime_cost", "tokens", "累计等效 API 费用", "metric", False, False),
    ("dev.count", "tokens", "多机同步设备数", "metric", False, False),
    ("dev.primary", "tokens", "主力算力设备", "metric", False, False),
    ("dev.split_series", "tokens", "多机算力分布序列", "series", False, True),
    ("sess.count", "tokens", "今日活跃会话数", "metric", False, False),
    ("sess.subagents", "tokens", "Swarm 并发子代理数", "alert", False, False),
    ("sess.top_project", "tokens", "主力活跃项目", "metric", False, False),
    ("sess.latest_model", "tokens", "最近活跃模型", "metric", False, False),
    ("streak.current", "tokens", "连续编码天数 (Streak)", "pct", True, False),
    ("streak.best", "tokens", "历史最长连续天数", "metric", False, False),
    # todo
    ("todo.done_pct", "todo", "待办完成率", "pct", True, False),
    ("todo.counts", "todo", "待办完成计数", "metric", True, False),
    ("todo.pending_count", "todo", "未完成待办数", "metric", False, False),
    ("todo.important_count", "todo", "重要待办数", "alert", False, False),
    ("todo.top_important", "todo", "首要未完成重要待办", "text", False, False),
    ("todo.next_item", "todo", "下一条未完成待办", "text", False, False),
    # system + pc (墨水屏静默友好优先)
    ("hw.mouse_pct", "system", "鼠标剩余电量", "pct", True, False),
    ("hw.link_status", "system", "设备连接状态", "alert", False, False),
    ("pc.uptime", "system", "本机运行时长 (小时级)", "metric", False, False),
    ("pc.disk_free", "system", "系统盘可用空间", "metric", True, False),
    ("pc.mem_pct", "system", "本机内存档位 (5%步进)", "pct", True, False),
    ("time.date_week", "system", "日期与星期 (每日一更)", "metric", False, False),
    ("time.quarter_slot", "system", "15分刻钟点阵 (0..95)", "pct", True, False),
    ("time.clock", "system", "分钟时钟 (每3分钟触发刷屏)", "metric", False, False),
    ("time.date", "system", "当前日期 (YYYY-MM-DD)", "metric", False, False),
    ("time.weekday", "system", "星期与周次", "metric", False, False),
    ("time.day_pct", "system", "今日时间进度", "pct", True, False),
    ("time.week_pct", "system", "本周时间进度", "pct", True, False),
    ("time.month_pct", "system", "本月时间进度", "pct", True, False),
    ("time.year_pct", "system", "今年时间进度", "pct", True, False),
    # custom
    ("custom.text", "custom", "自定义标语 / 便签", "text", False, False),
    ("custom.countdown", "custom", "目标倒数日 / 纪念日", "countdown", True, False),
)

_DEFAULT_CATALOG_PROVIDERS: tuple[dict[str, Any], ...] = (
    {"n": "Claude", "plan": "Max", "i": [{"l": "5h", "left": 78}, {"l": "Week", "left": 62}]},
    {"n": "Codex", "plan": "Plus", "i": [{"l": "5h", "left": 92}, {"l": "Week", "left": 45}]},
    {"n": "Antigravity", "plan": "Pro", "i": [{"l": "Gem 5h", "left": 65}, {"l": "Gem Week", "left": 12}], "txt": [{"s": "4 Argon 80%"}, {"s": "C/G 72%/64%"}]},
    {"n": "DeepSeek", "plan": "PAYG", "bal": "¥38.60", "txt": [{"s": "Today ¥4.20"}]},
)


def list_data_fields(ctx: dict | None = None) -> list[dict[str, Any]]:
    """返回完整可用数据目录（含动态额度厂商、Harness 窗口/配速与全部 V3 遥测），每项附实时 preview。"""
    eff_ctx = dict(ctx) if isinstance(ctx, dict) else {}
    if "weather" not in eff_ctx:
        eff_ctx["weather"] = sample_rich_weather(now=_ctx_now(eff_ctx))

    providers = _extract_quota_providers(eff_ctx)
    if not providers:
        providers = [dict(p) for p in _DEFAULT_CATALOG_PROVIDERS]
        eff_ctx = dict(eff_ctx)
        eff_ctx["quota"] = {"v": 2, "type": "quota", "st": "ok", "p": providers}

    harnesses = _ctx_harnesses(eff_ctx)
    if "harnesses" not in eff_ctx:
        eff_ctx["harnesses"] = harnesses

    catalog: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    def _append(fid: str, cat: str, lbl: str, kind: str, has_pct: bool, has_series: bool) -> None:
        if fid in seen_ids:
            return
        seen_ids.add(fid)
        res = resolve_field(eff_ctx, fid)
        catalog.append({
            "id": fid,
            "category": cat,
            "label": lbl,
            "kind": kind,
            "has_pct": has_pct,
            "has_series": has_series,
            "preview": res.value,
        })

    for fid, cat, lbl, kind, has_pct, has_series in _STATIC_FIELDS:
        _append(fid, cat, lbl, kind, has_pct, has_series)
        if fid == "wx.temp":
            _append("wx.cond", "weather", "天气现象 (局部多云…)", "text", False, False)
            _append("wx.place", "weather", "城市名", "text", False, False)
            _append("wx.rain_prob_3h", "weather", "未来 3 小时最高降雨率", "pct", True, False)
            _append("wx.range_pct", "weather", "今日温度区间位置", "pct", True, False)
            _append("time.md_en", "system", "日期 (11-28 SAT)", "metric", False, False)
            _append("wx.cond_en", "weather", "天气现象英文 (PARTLY CLOUDY…)", "text", False, False)
            _append("wx.hi", "weather", "今日最高气温", "metric", False, False)
            _append("wx.lo", "weather", "今日最低气温", "metric", False, False)
        if fid == "tm.today_tokens":
            _append("tm.today_full", "tokens", "主显示周期 Token (完整位数，兼容旧布局)", "metric", False, False)
            _append("tm.total_short", "tokens", "副显示周期 Token (缩写，兼容旧布局)", "metric", False, False)
        if fid == "tm.models_series":
            for mi in range(5):
                _append(f"tm.model.{mi}", "tokens", f"今日模型第 {mi + 1} 名", "pct", True, False)
        if fid == "quota.lowest":
            for p in providers:
                pname = str(p.get("n") or p.get("name") or "").strip()
                if not pname:
                    continue
                bar_5h, bar_wk, _ = _provider_bars(p)
                bal = _provider_balance(p)
                subs = _provider_sub_items(p)
                _append(f"qw.{pname}.plan", "quota", f"{pname} 套餐", "metric", False, False)
                for wi, it in enumerate(p.get("i") if isinstance(p.get("i"), list) else []):
                    if isinstance(it, dict):
                        _append(f"qw.{pname}.{wi}", "quota", f"{pname} {it.get('l') or wi} 剩余(含重置)", "pct", True, False)
                if p.get("bal"):
                    _append(f"qw.{pname}.bal", "quota", f"{pname} 余额", "metric", False, False)
                for ti, _t in enumerate(p.get("txt") if isinstance(p.get("txt"), list) else []):
                    _append(f"qw.{pname}.txt.{ti}", "quota", f"{pname} 附注 {ti + 1}", "text", False, False)
                if bar_5h is not None:
                    _append(f"quota.{pname}.5h_left", "quota", f"{pname} 5h 剩余", "pct", True, False)
                    _append(f"quota.{pname}.5h_used", "quota", f"{pname} 5h 已用", "pct", True, False)
                if bar_wk is not None:
                    _append(f"quota.{pname}.wk_left", "quota", f"{pname} 周剩余", "pct", True, False)
                    _append(f"quota.{pname}.wk_used", "quota", f"{pname} 周已用", "pct", True, False)
                if bal is not None:
                    _append(f"quota.{pname}.balance", "quota", f"{pname} 账户余额", "metric", False, False)
                for idx, sub in enumerate(subs):
                    sub_has_pct = sub["pct"] is not None
                    _append(
                        f"quota.{pname}.sub.{idx}", "quota", f"{pname} · {sub['name']}",
                        "pct" if sub_has_pct else "metric", sub_has_pct, False,
                    )
        elif fid == "pace.worst":
            for hk, h in harnesses.items():
                hname = str(h.get("name") or hk)
                wins = h.get("windows") if isinstance(h.get("windows"), list) else []
                _append(f"harness.{hk}.status", "quota", f"{hname} 守护状态", "alert", False, False)
                if wins:
                    _append(f"harness.{hk}.pace", "quota", f"{hname} 配速盈亏", "alert", True, False)
                    for idx, w in enumerate(wins):
                        _append(f"harness.{hk}.win.{idx}", "quota", f"{hname} · {w['label']} 剩余", "pct", True, False)
                if h.get("balance"):
                    _append(f"harness.{hk}.balance", "quota", f"{hname} 余额", "metric", False, False)
                if h.get("month_spend"):
                    _append(f"harness.{hk}.month_spend", "quota", f"{hname} 本月账单", "metric", False, False)
                if h.get("today_tokens", 0) > 0:
                    _append(f"harness.{hk}.today_tokens", "quota", f"{hname} 今日 Token", "metric", False, False)
                if h.get("month_tokens", 0) > 0:
                    _append(f"harness.{hk}.month_tokens", "quota", f"{hname} 本月 Token", "metric", False, False)

    return catalog
