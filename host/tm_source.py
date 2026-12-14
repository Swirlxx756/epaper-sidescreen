"""Token Monitor Hub 本地文件 -> TmSnapshot（只读）。

Token Monitor 桌面程序是 Hub，约每分钟把所有设备的数据写进
`%APPDATA%\\Token Monitor\\hub-devices.json`。本模块只读这个文件，不调用任何 CLI。
文件可能正在被写（JSON 不完整）：解析失败就沿用上次的好结果。

TmSnapshot 只放「原始事实」（数字、datetime）；倒计时、新鲜度、格式化都在
dashboard_v2.py 里按「当前时间」算，这样同一份快照可以反复用。
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import threading
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import coerce
import model_alias

log = logging.getLogger("epaper_host.tm")

# 额度默认显示这四家，顺序固定；值 = 屏幕上的名字
PROVIDERS = {"claude": "Claude", "codex": "Codex", "antigravity": "Antigravity", "deepseek": "DeepSeek"}
# 已知厂商的屏幕缩写（含默认 4 家 + Token Monitor 常见扩展厂商）；未收录的按首字母大写显示
KNOWN_PROVIDERS = {
    **PROVIDERS,
    "opencode": "OpenCode",
    "zai": "GLM",
    "workbuddy": "WorkBuddy",
    "kimi": "Kimi",
    "minimax": "MiniMax",
    "glm": "GLM",
    "cursor": "Cursor",
    "copilot": "Copilot",
}
MAX_MODELS = 8  # 快照保留的模型数；固件 models 消息只发前 5（画布组件可以按高度显示更多行）
MAX_ITEMS = 2  # 每家最多 2 个额度条：5h、Wk（未满 2 条时也可放 Mo）


def provider_display_name(key: str) -> str:
    k = str(key or "").strip().lower()
    return KNOWN_PROVIDERS.get(k) or (k[:1].upper() + k[1:] if k else "?")

# Antigravity 的窗口标签是 "<模型组> 5-hour" / "<模型组> weekly"
_WINDOW_SUFFIX = re.compile(r"\s*(?:\d+-hour|weekly|daily|monthly)\s*$", re.IGNORECASE)
_CURRENCY = {"CNY": "¥", "USD": "$"}
_PLAN_ABBR = {"pay-as-you-go": "PAYG"}


def default_tm_file() -> Path:
    return Path(os.environ.get("APPDATA", "")) / "Token Monitor" / "hub-devices.json"


def _actual_file(path: Path) -> Path:
    """新版 Token Monitor 改存同名 .sqlite（json 被改名为 .bak）：json 不在就读 sqlite。"""
    alt = path.with_suffix(".sqlite")
    return alt if not path.exists() and alt.exists() else path


def tm_file_key(path: Path) -> tuple:
    """文件变更键；sqlite 连同 -wal 一起算（新写入先落在 wal 里）。不存在时抛 OSError。"""
    path = _actual_file(path)
    st = path.stat()
    key = (st.st_mtime_ns, st.st_size)
    wal = path.with_name(path.name + "-wal")
    if path.suffix == ".sqlite" and wal.exists():
        w = wal.stat()
        key += (w.st_mtime_ns, w.st_size)
    return key


def read_tm_file(path: Path) -> dict:
    """读 hub-devices（json 或 sqlite）-> 原 hub-devices.json 结构的 dict。

    sqlite 的 hub_records(name, part, value)：name + part 两个 JSON 数组拼起来是
    原 JSON 里的路径（int 为列表下标），value 是该路径上的 JSON 值。
    出错抛 OSError / ValueError。
    """
    path = _actual_file(path)
    if path.suffix != ".sqlite":
        data = json.loads(path.read_bytes().decode("utf-8"))
    else:
        import sqlite3

        try:
            con = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
            try:
                rows = con.execute("SELECT name, part, value FROM hub_records").fetchall()
            finally:
                con.close()
        except sqlite3.Error as e:
            raise OSError(f"sqlite: {e}") from e
        recs = sorted(((json.loads(n) + json.loads(p), json.loads(v)) for n, p, v in rows),
                      key=lambda r: len(r[0]))
        data = {}
        for keys, val in recs:  # 先浅后深，深层合并进浅层
            if not keys:
                data = _deep_merge(data, val)
                continue
            cur = data
            for k, nxt in zip(keys, keys[1:]):
                if isinstance(cur, list):
                    cur.extend([None] * (k + 1 - len(cur)))
                if cur[k] is None if isinstance(cur, list) else k not in cur:
                    cur[k] = [] if isinstance(nxt, int) else {}
                cur = cur[k]
            k = keys[-1]
            if isinstance(cur, list):
                cur.extend([None] * (k + 1 - len(cur)))
                cur[k] = val if cur[k] is None else _deep_merge(cur[k], val)
            else:
                cur[k] = _deep_merge(cur[k], val) if k in cur else val
    if not isinstance(data, dict) or not isinstance(data.get("devices"), dict):
        raise ValueError("no 'devices' object")
    return data


def _deep_merge(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        for k, v in b.items():
            a[k] = _deep_merge(a[k], v) if k in a else v
        return a
    return b


# ---------------------------------------------------------------------------
# 数据类
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class QuotaItem:
    l: str                          # 屏幕标签：5h / Wk / Mo
    left: int | None                # 剩余百分比 0-100，None = 未知
    resets_at: datetime | None      # 重置时刻（aware）；倒计时由 dashboard_v2 按当前时间算


@dataclass(frozen=True)
class QuotaText:
    """不画条、只写一行字的额度项（Antigravity 的 Claude/GPT 组、Argon，Claude 的 Fable，月额度 Mo，DeepSeek 今日花费）。"""
    name: str                       # "C/G" / "4 Argon" / "Fable" / "Mo" / "Today"
    lefts: tuple[int | None, ...]   # 剩余百分比，一个或 5h/周两个
    resets: tuple[datetime | None, ...] = ()   # 与 lefts 对应的重置时刻（过期的读数显示 --）
    value: str | None = None        # 非百分比的值（如 "¥7.42"）；有它就忽略 lefts


@dataclass(frozen=True)
class QuotaProvider:
    key: str                        # claude / codex / antigravity / deepseek
    name: str                       # 显示名
    plan: str                       # accountLabel（DeepSeek 的 Pay-as-you-go 缩成 PAYG）
    items: tuple[QuotaItem, ...] = ()
    txt: tuple[QuotaText, ...] = ()
    bal: str | None = None          # 余额类："¥38.66"
    updated_at: datetime | None = None
    stale: bool = False             # Token Monitor 自己标的 stale
    ok: bool = True                 # False = 这家有记录但没有 status=ok 的读数


@dataclass(frozen=True)
class ModelShare:
    name: str
    tokens: int
    pct: int                        # 占对应范围（累计 / 今日）总量的整数百分比


@dataclass
class TmSnapshot:
    total_tokens: int = 0
    total_cost: float = 0.0
    today_tokens: int = 0
    today_cost: float = 0.0
    models: tuple[ModelShare, ...] = ()        # 累计（allTime）前 8（models 消息只发前 5）
    today_models: tuple[ModelShare, ...] = ()  # 今日前 8（今天已过期的设备不计入）
    quota: tuple[QuotaProvider, ...] = ()
    all_quota: tuple[QuotaProvider, ...] = ()  # 含默认 4 家及 hub-devices.json 中其他已配置厂商
    daily: dict[str, int] = field(default_factory=dict)         # 日期 -> token（各设备相加）
    daily_cost: dict[str, float] = field(default_factory=dict)
    # 各设备都已开始记录的最早日期：这一天起，没有记录 = 真的 0；之前没记录 = 未知
    daily_known_from: str | None = None
    observed_at: datetime | None = None                         # 各设备 updatedAt 里最新的（aware, UTC）
    device_updated_at: dict[str, datetime] = field(default_factory=dict)
    # 数据明细用：today / month / allTime 的完整周期聚合（跨设备）
    periods: dict[str, dict] = field(default_factory=dict)
    # 每台设备一行的汇总
    devices: list[dict] = field(default_factory=list)
    # 每日明细（date -> tokens/cost/active_ms），按日期倒序
    daily_totals: list[dict] = field(default_factory=list)
    # 历史摘要（活跃天数、连续天数、峰值、消息数、活跃时长）
    history: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _num(x) -> float:
    return coerce.as_float(x, 0.0, strings=False, booleans=False, finite=True)   # bool / 非数字 / ±inf / nan -> 0.0


def parse_iso(s) -> datetime | None:
    """ISO 8601（含 Z）-> aware datetime；无时区当 UTC；坏值 -> None。"""
    if not isinstance(s, str) or not s:
        return None
    try:
        t = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


_dict = coerce.as_dict
_list = coerce.as_list


_round_half_up = coerce.round_half_up


def _money(amount, currency) -> str | None:
    if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount):
        return None
    cur = str(currency or "").upper()
    sym = _CURRENCY.get(cur)
    return f"{sym}{amount:,.2f}" if sym else f"{amount:,.2f} {cur}".strip()


# ---------------------------------------------------------------------------
# 额度
# ---------------------------------------------------------------------------
def _left(window: dict) -> int | None:
    used = window.get("usedPercent")
    if isinstance(used, bool) or not isinstance(used, (int, float)) or not math.isfinite(used):
        return None
    return max(0, min(100, _round_half_up(100 - used)))


def _bars(windows: list) -> list[QuotaItem]:
    """条形项：session -> 5h，weekly -> Week（无标签的窗口；带标签的如 Fable 不要）。"""
    items = []
    for w in windows:
        kind = w.get("kind")
        if str(w.get("label") or "").strip() or kind not in ("session", "weekly"):
            continue
        left = _left(w)
        if left is not None:
            items.append(QuotaItem("5h" if kind == "session" else "Week", left, parse_iso(w.get("resetsAt"))))
    return items[:MAX_ITEMS]


def _antigravity(windows: list) -> tuple[list[QuotaItem], list[QuotaText]]:
    """Antigravity 按标签关键词分组：Gemini -> Gem 5h / Gem Wk 两条；Claude/GPT -> `C/G 5h%/周%`；
    Argon -> `4 Argon 周%`。缺哪个就少哪个。"""
    gemini: dict[str, QuotaItem] = {}
    cg: dict[str, tuple[int | None, datetime | None]] = {}
    argon: tuple[str, int | None, datetime | None] | None = None
    for w in windows:
        kind, label = w.get("kind"), str(w.get("label") or "").strip()
        low = label.lower()
        left, rst = _left(w), parse_iso(w.get("resetsAt"))
        which = "5h" if kind == "session" else "Wk" if kind == "weekly" else None
        if which is None:
            continue
        if "argon" in low:
            name = _WINDOW_SUFFIX.sub("", label)
            name = re.sub(r"^gemini\s+", "", name, flags=re.IGNORECASE).strip() or "Argon"
            argon = (name, left, rst)
        elif "claude" in low or "gpt" in low:
            cg[which] = (left, rst)
        elif "gemini" in low and left is not None:
            gemini[which] = QuotaItem(f"Gem {'5h' if which == '5h' else 'Week'}", left, rst)
    items = [gemini[k] for k in ("5h", "Wk") if k in gemini]
    txt = []  # 顺序：Argon 在前（靠左），C/G 在后（固件把最后一段贴右边缘）
    if argon:
        txt.append(QuotaText(argon[0], (argon[1],), (argon[2],)))
    if cg:
        pair = [cg.get("5h", (None, None)), cg.get("Wk", (None, None))]
        txt.append(QuotaText("C/G", tuple(x[0] for x in pair), tuple(x[1] for x in pair)))
    return items, txt


_MONTHLY_LABELS = {"monthly", "month", "billing"}


def _convert_provider(key: str, p: dict) -> QuotaProvider:
    windows = [w for w in _list(p.get("windows")) if isinstance(w, dict)]
    txt: list[QuotaText] = []
    if key == "antigravity":
        items, txt = _antigravity(windows)
    else:
        items = _bars(windows)
        # 带标签的周窗口（Claude 的 Fable）不画条，写成一行字 `Fable 94%`；
        # 月度/账期百分比窗口（如 OpenCode Go 的 billing、Codex Free 的 Monthly）：
        # 未满 2 条进度条时画作 `Mo` 条，否则写成一行字 `Mo 75%`。
        for w in windows:
            kind = w.get("kind")
            label = str(w.get("label") or "").strip()
            if label and kind == "weekly":
                txt.append(QuotaText(_WINDOW_SUFFIX.sub("", label).strip() or label, (_left(w),),
                                     (parse_iso(w.get("resetsAt")),)))
            elif kind in ("billing", "monthly"):
                left = _left(w)
                if left is None:
                    continue
                rst = parse_iso(w.get("resetsAt"))
                generic = not label or label.lower() in _MONTHLY_LABELS
                name = "Month" if generic else (_WINDOW_SUFFIX.sub("", label).strip() or label)
                if generic and len(items) < MAX_ITEMS:
                    items.append(QuotaItem("Month", left, rst))
                else:
                    txt.append(QuotaText(name, (left,), (rst,)))
    bal = None
    b = _dict(p.get("balance"))
    if not items and b:  # 余额类（DeepSeek）：今日花费写成一行字 `Today ¥7.42`
        spend = _money(b.get("todaySpend"), b.get("currency"))
        if spend is not None:
            txt.append(QuotaText("Today", (), value=spend))
    if not items and not any(t.lefts for t in txt):
        bal = _money(b.get("amount"), b.get("currency"))
        if bal is None:  # 退而求其次：billing 窗口的 remaining
            for w in windows:
                if w.get("kind") == "billing":
                    bal = _money(w.get("remaining"), w.get("currency"))
                    if bal:
                        break
    plan = str(p.get("accountLabel") or p.get("planLabel") or "").strip()
    plan = _PLAN_ABBR.get(plan.lower(), plan)
    return QuotaProvider(key=key, name=provider_display_name(key), plan=plan, items=tuple(items), txt=tuple(txt),
                         bal=bal, updated_at=parse_iso(p.get("updatedAt")),
                         stale=bool(p.get("stale")), ok=True)


def _pick_quota_all(devices: list[dict]) -> tuple[QuotaProvider, ...]:
    """提取所有非 notConfigured 厂商：每家选「status=ok 且 updatedAt 最新」的一条（跨设备）。
    顺序：默认 4 家在前（固定顺序），其余发现到的厂商按首次出现顺序排在后面。"""
    epoch = datetime.min.replace(tzinfo=timezone.utc)
    ordered_keys = list(PROVIDERS.keys())
    seen = set(ordered_keys)
    for dev in devices:
        for p in _list(_dict(dev.get("limits")).get("providers")):
            if not isinstance(p, dict):
                continue
            key = str(p.get("provider", "")).strip().lower()
            if key and key not in seen and p.get("status") != "notConfigured":
                seen.add(key)
                ordered_keys.append(key)
    out = []
    for key in ordered_keys:
        ok_best, ok_ts = None, epoch
        other, other_ts = None, epoch
        for dev in devices:
            for p in _list(_dict(dev.get("limits")).get("providers")):
                if not isinstance(p, dict) or str(p.get("provider", "")).strip().lower() != key:
                    continue
                status = p.get("status")
                if status == "ok":
                    ts = parse_iso(p.get("updatedAt")) or epoch
                    if ok_best is None or ts > ok_ts:
                        ok_best, ok_ts = p, ts
                elif status != "notConfigured":
                    ts = parse_iso(p.get("updatedAt")) or epoch
                    if other is None or ts >= other_ts:
                        other, other_ts = p, ts
        if ok_best is not None:
            out.append(_convert_provider(key, ok_best))
        elif other is not None:
            # 应用关了 / 暂时取不到时，Token Monitor 可能把 provider 标成
            # unavailable 但仍带着最后一次的 windows。保留这份旧读数并标
            # STALE，而不是把整家清空。
            if _list(other.get("windows")) or _dict(other.get("balance")):
                out.append(replace(_convert_provider(key, other), ok=True, stale=True))
            else:  # 只有失败记录，没有可显示的读数：占位，屏幕显示 --
                out.append(QuotaProvider(key=key, name=provider_display_name(key), plan="", ok=False,
                                         updated_at=parse_iso(other.get("updatedAt"))))
    return tuple(out)


# ---------------------------------------------------------------------------
# 快照
# ---------------------------------------------------------------------------
def _rank(sums: dict[str, float], total: int) -> tuple[ModelShare, ...]:
    """按 token 降序取前 MAX_MODELS 个，占比的分母是该范围的总量。"""
    merged = model_alias.merge_model_values(sums, float)
    ranked = sorted(((n, int(t)) for n, t in merged.items() if t > 0), key=lambda kv: (-kv[1], kv[0]))
    denom = total or sum(t for _, t in ranked)
    return tuple(ModelShare(n, t, _round_half_up(t * 100 / denom) if denom else 0)
                 for n, t in ranked[:MAX_MODELS])


def _empty_period() -> dict:
    return {
        "tokens": 0, "cost": 0.0,
        "cache_read": 0, "cache_write": 0, "output": 0, "unclassified": 0,
        "models": {}, "model_costs": {}, "model_cache_reads": {}, "model_cache_writes": {}, "model_outputs": {},
        "model_unclassified": {},
        "clients": {}, "client_costs": {}, "client_cache_reads": {}, "client_cache_writes": {}, "client_outputs": {},
        "client_models": {}, "client_model_costs": {},
        "model_throughput": {},
    }


def _add_map(dst: dict, src: dict, cast=float, canonical: bool = False) -> None:
    for key, value in _dict(src).items():
        k = model_alias.canonical_model(str(key)) if canonical else str(key)
        dst[k] = dst.get(k, 0) + cast(_num(value))


def _add_nested(dst: dict, src: dict, cast=float) -> None:
    for key, models in _dict(src).items():
        target = dst.setdefault(str(key), {})
        for model, value in _dict(models).items():
            m = str(model)
            target[m] = target.get(m, 0) + cast(_num(value))


def _merge_period(agg: dict, period: dict) -> None:
    agg["tokens"] += int(_num(period.get("totalTokens")))
    agg["cost"] += _num(period.get("costUsd"))
    agg["cache_read"] += int(_num(period.get("cacheReadTokens")))
    agg["cache_write"] += int(_num(period.get("cacheWriteTokens")))
    agg["output"] += int(_num(period.get("outputTokens")))
    agg["unclassified"] += int(_num(period.get("unclassifiedTokens")))
    _add_map(agg["models"], period.get("models"), int, canonical=True)
    _add_map(agg["model_costs"], period.get("modelCosts"), float, canonical=True)
    _add_map(agg["model_cache_reads"], period.get("modelCacheReads"), int, canonical=True)
    _add_map(agg["model_cache_writes"], period.get("modelCacheWrites"), int, canonical=True)
    _add_map(agg["model_outputs"], period.get("modelOutputs"), int, canonical=True)
    _add_map(agg["model_unclassified"], period.get("modelUnclassifiedTokens"), int, canonical=True)
    _add_map(agg["clients"], period.get("clients"), int)
    _add_map(agg["client_costs"], period.get("clientCosts"), float)
    _add_map(agg["client_cache_reads"], period.get("clientCacheReads"), int)
    _add_map(agg["client_cache_writes"], period.get("clientCacheWrites"), int)
    _add_map(agg["client_outputs"], period.get("clientOutputs"), int)
    _add_nested(agg["client_models"], period.get("clientModels"), int)
    _add_nested(agg["client_model_costs"], period.get("clientModelCosts"), float)
    for m, info in _dict(period.get("modelThroughput")).items():
        if not isinstance(info, dict):
            continue
        out, ms = _num(info.get("timedOutputTokens")), _num(info.get("timedDurationMs"))
        if ms > 0:
            key = model_alias.canonical_model(str(m))
            slot = agg.setdefault("model_throughput", {}).setdefault(key, {"out": 0.0, "ms": 0.0})
            slot["out"] += out
            slot["ms"] += ms


def _daily_row_to_period(row: dict) -> dict:
    """history.daily 的单日记录 -> 与 periods[*] 同构的字典（没有 fixedRanges 时的回退）。"""
    row = _dict(row)
    per_model, per_client = _dict(row.get("perModel")), _dict(row.get("perClient"))
    out = {"totalTokens": row.get("tokens"), "costUsd": row.get("cost"),
           # 行顶层的 cache/output/unclassified 总量（_merge_period 读这些顶层字段）
           "cacheReadTokens": row.get("cacheReadTokens"), "cacheWriteTokens": row.get("cacheWriteTokens"),
           "outputTokens": row.get("outputTokens"), "unclassifiedTokens": row.get("unclassifiedTokens")}
    for src, dst in (("tokens", "models"), ("cost", "modelCosts"), ("cacheReadTokens", "modelCacheReads"),
                     ("cacheWriteTokens", "modelCacheWrites"), ("outputTokens", "modelOutputs"),
                     ("unclassifiedTokens", "modelUnclassifiedTokens")):
        out[dst] = {str(k): _dict(v).get(src, 0) for k, v in per_model.items() if isinstance(v, dict)}
    for src, dst in (("tokens", "clients"), ("cost", "clientCosts"), ("cacheReadTokens", "clientCacheReads"),
                     ("cacheWriteTokens", "clientCacheWrites"), ("outputTokens", "clientOutputs")):
        out[dst] = {str(k): _dict(v).get(src, 0) for k, v in per_client.items() if isinstance(v, dict)}
    # 单日记录没有 client×model 明细：有客户端又只有一个模型时可确定归属，否则留给表格层的「（全部模型）」兜底
    models = out["models"]
    if len(models) == 1:
        only = next(iter(models))
        out["clientModels"] = {c: {only: t} for c, t in out["clients"].items() if _num(t)}
        out["clientModelCosts"] = {c: {only: _num(out["clientCosts"].get(c))} for c in out["clientModels"]}
    return out


def _streaks(dates: list[str]) -> tuple[int, int]:
    """(current, longest) 连续活跃天数；dates 为 YYYY-MM-DD。"""
    from datetime import date as _date, timedelta as _td
    days = []
    for text in dates:
        try:
            days.append(_date.fromisoformat(text))
        except ValueError:
            continue
    days = sorted(set(days))
    if not days:
        return 0, 0
    longest = cur = 1
    for prev, day in zip(days, days[1:]):
        cur = cur + 1 if day - prev == _td(days=1) else 1
        longest = max(longest, cur)
    current = 0
    today = _date.today()
    if days[-1] in (today, today - _td(days=1)):
        current = 1
        for prev, day in zip(reversed(days[:-1]), reversed(days)):
            if day - prev == _td(days=1):
                current += 1
            else:
                break
    return current, longest


def build_snapshot(raw: dict, now: datetime | None = None) -> TmSnapshot:
    """hub-devices.json 的内容 -> TmSnapshot。`now` 用来判断设备的「今天」是否已过期，并（转成本地时区后）取「今天」的日期。"""
    now = now or datetime.now().astimezone()
    if now.tzinfo is None:
        now = now.astimezone()
    snap = TmSnapshot()
    devices = {did: d for did, d in _dict(_dict(raw).get("devices")).items() if isinstance(d, dict)}
    model_sum: dict[str, float] = {}
    today_sum: dict[str, float] = {}
    first_dates: list[str] = []
    periods = {key: _empty_period() for key in ("today", "7d", "30d", "month", "allTime")}
    daily: dict[str, dict] = {}
    messages = 0
    ref_date = now.astimezone().date()   # UTC 的 now 也映射到本地日
    ref_iso = ref_date.isoformat()
    d7_start = (ref_date - timedelta(days=6)).isoformat()
    d30_start = (ref_date - timedelta(days=29)).isoformat()
    fixed_all = _dict(_dict(raw).get("fixedRanges"))

    for did, dev in devices.items():
        dev_periods = _dict(dev.get("periods"))
        all_time, today = _dict(dev_periods.get("allTime")), _dict(dev_periods.get("today"))
        # 设备的「今天」已过（那台没同步、跨天了）就不计入今日
        ends = parse_iso(_dict(_dict(dev.get("periodWindows")).get("today")).get("endsAt"))
        today_valid = ends is None or ends > now
        snap.total_tokens += int(_num(all_time.get("totalTokens")))
        snap.total_cost += _num(all_time.get("costUsd"))
        if today_valid:
            snap.today_tokens += int(_num(today.get("totalTokens")))
            snap.today_cost += _num(today.get("costUsd"))
            for name, tokens in _dict(today.get("models")).items():
                today_sum[str(name)] = today_sum.get(str(name), 0.0) + _num(tokens)
        for name, tokens in _dict(all_time.get("models")).items():
            model_sum[str(name)] = model_sum.get(str(name), 0.0) + _num(tokens)
        for key in ("today", "month", "allTime"):
            if key == "today" and not today_valid:
                continue
            _merge_period(periods[key], _dict(dev_periods.get(key)))

        history = _dict(dev.get("history"))
        rows = [r for r in _list(history.get("daily")) if isinstance(r, dict)]
        fr_ranges = _dict(_dict(fixed_all.get(did)).get("ranges"))
        daily_by_date = {r["date"]: r for r in rows if isinstance(r.get("date"), str)}
        cand_dates = sorted({dt for dt in (*fr_ranges.keys(), *daily_by_date.keys())
                             if isinstance(dt, str) and d30_start <= dt <= ref_iso})
        today_p = _dict(dev_periods.get("today"))
        for dt in cand_dates:
            day_period = _dict(_dict(fr_ranges.get(dt)).get("totals"))
            if not day_period:
                day_period = _daily_row_to_period(daily_by_date.get(dt))
            # 今天：本机最新的 periods.today 比 history 里可能已过期的行更新，优先用它
            if dt == ref_iso and today_valid and (_dict(today_p.get("models")) or _num(today_p.get("totalTokens"))):
                day_period = today_p
            _merge_period(periods["30d"], day_period)
            if dt >= d7_start:
                _merge_period(periods["7d"], day_period)
        if ref_iso not in cand_dates and today_valid and (today_p.get("totalTokens") or today_p.get("models")):
            _merge_period(periods["30d"], today_p)
            _merge_period(periods["7d"], today_p)
        dates = [r["date"] for r in rows if isinstance(r.get("date"), str)]
        if dates:
            first_dates.append(min(dates))
        for r in rows:
            date = r.get("date")
            if not isinstance(date, str):
                continue
            row = daily.setdefault(date, {"date": date, "tokens": 0, "cost": 0.0, "active_ms": 0})
            row["tokens"] += int(_num(r.get("tokens")))
            row["cost"] += _num(r.get("cost"))
            row["active_ms"] += int(_num(r.get("activeTimeMs")))
            snap.daily[date] = snap.daily.get(date, 0) + int(_num(r.get("tokens")))
            snap.daily_cost[date] = snap.daily_cost.get(date, 0.0) + _num(r.get("cost"))
        messages += int(_num(_dict(history.get("summary")).get("messages")))

        upd = parse_iso(dev.get("updatedAt"))
        if upd is not None:
            snap.device_updated_at[did] = upd
            if snap.observed_at is None or upd > snap.observed_at:
                snap.observed_at = upd

        def _period_totals(key: str) -> tuple[int, float]:
            period = _dict(dev_periods.get(key))
            return int(_num(period.get("totalTokens"))), _num(period.get("costUsd"))

        month_tokens, month_cost = _period_totals("month")
        total_tokens, total_cost = _period_totals("allTime")
        today_tokens, today_cost = _period_totals("today") if today_valid else (0, 0.0)
        snap.devices.append({
            "id": did,
            "hostname": str(dev.get("hostname") or did),
            "os": str(dev.get("osName") or ""),
            "platform": str(dev.get("platform") or ""),
            "updated_at": upd,
            "today_valid": today_valid,
            "today_tokens": today_tokens,
            "today_cost": today_cost,
            "month_tokens": month_tokens,
            "month_cost": month_cost,
            "total_tokens": total_tokens,
            "total_cost": total_cost,
        })

    snap.daily_known_from = max(first_dates) if first_dates else None
    snap.models = _rank(model_sum, snap.total_tokens)
    snap.today_models = _rank(today_sum, snap.today_tokens)
    snap.all_quota = _pick_quota_all(list(devices.values()))
    snap.quota = tuple(p for p in snap.all_quota if p.key in PROVIDERS)
    snap.periods = periods
    snap.devices.sort(key=lambda row: (-row["total_tokens"], row["id"]))
    snap.daily_totals = sorted(daily.values(), key=lambda row: row["date"], reverse=True)
    active_dates = sorted(date for date, row in daily.items() if row["tokens"] > 0 or row["active_ms"] > 0)
    current, longest = _streaks(active_dates)
    peak = max((row["tokens"] for row in daily.values()), default=0)
    favorite = max(periods["allTime"]["models"].items(), key=lambda kv: kv[1], default=("", 0))[0]
    snap.history = {
        "active_days": len(active_dates),
        "current_streak": current,
        "longest_streak": longest,
        "peak_day_tokens": peak,
        "favorite_model": favorite,
        "messages": messages,
        "active_time_ms": sum(row["active_ms"] for row in daily.values()),
        "first_date": min(daily) if daily else None,
        "last_date": max(daily) if daily else None,
    }
    return snap


# ---------------------------------------------------------------------------
# 额度「最后一次刷新」缓存：Antigravity 等应用关闭后，Token Monitor 可能把
# provider 标成 unavailable 或丢掉 windows；这里按引用保留上一次能显示的读数。
# ---------------------------------------------------------------------------
_QUOTA_CACHE_LOCK = threading.Lock()


def _quota_cache_path(tm_path: str | os.PathLike | None = None,
                      cache_path: str | os.PathLike | None = None) -> Path:
    if cache_path:
        return Path(cache_path)
    base = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / ".local" / "share")) / "epaper-sidescreen"
    key = hashlib.sha1(str(tm_path or "default").encode("utf-8")).hexdigest()[:12]
    return base / f"quota-cache-{key}.json"


def _provider_json(p: "QuotaProvider") -> dict:
    return {
        "key": p.key, "name": p.name, "plan": p.plan, "bal": p.bal,
        "updated_at": p.updated_at.isoformat() if isinstance(p.updated_at, datetime) else None,
        "stale": bool(p.stale), "ok": bool(p.ok),
        "items": [{"l": i.l, "left": i.left,
                   "resets_at": i.resets_at.isoformat() if isinstance(i.resets_at, datetime) else None}
                  for i in p.items],
        "txt": [{"name": t.name, "lefts": list(t.lefts),
                 "resets": [r.isoformat() if isinstance(r, datetime) else None for r in t.resets],
                 "value": t.value} for t in p.txt],
    }


def _provider_from_json(value: dict) -> "QuotaProvider | None":
    if not isinstance(value, dict) or not value.get("key"):
        return None
    try:
        items = tuple(QuotaItem(str(i.get("l") or "?"), i.get("left"), parse_iso(i.get("resets_at")))
                      for i in value.get("items") or () if isinstance(i, dict))
        txt = tuple(QuotaText(str(t.get("name") or "?"), tuple(t.get("lefts") or ()),
                              tuple(parse_iso(r) for r in (t.get("resets") or ())), t.get("value"))
                    for t in value.get("txt") or () if isinstance(t, dict))
        return QuotaProvider(
            key=str(value["key"]), name=str(value.get("name") or provider_display_name(str(value["key"]))),
            plan=str(value.get("plan") or ""), items=items, txt=txt, bal=value.get("bal"),
            updated_at=parse_iso(value.get("updated_at")), stale=bool(value.get("stale")), ok=bool(value.get("ok", True)),
        )
    except (TypeError, ValueError):
        return None


def _load_quota_cache(path: Path) -> dict[str, dict]:
    try:
        data = json.loads(path.read_text("utf-8"))
        providers = data.get("providers") if isinstance(data, dict) else None
        return providers if isinstance(providers, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def _save_quota_cache(path: Path, providers: dict[str, dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps({"v": 1, "providers": providers}, ensure_ascii=False, separators=(",", ":")), "utf-8")
        os.replace(tmp, path)
    except OSError:
        pass


def apply_last_known_quota(snap: "TmSnapshot", tm_path: str | os.PathLike | None = None,
                           cache_path: str | os.PathLike | None = None,
                           max_age_days: int = 30) -> "TmSnapshot":
    """把 provider 的最后一组可显示读数补回快照；新读数永远优先。

    只处理快照里已经出现的 provider，不复活用户/Token Monitor 已移除的厂商。
    """
    if snap is None:
        return snap
    path = _quota_cache_path(tm_path, cache_path)
    with _QUOTA_CACHE_LOCK:
        cached = _load_quota_cache(path)
        changed = False
        fresh: set[str] = set()
        for p in snap.all_quota:
            if p.ok and (p.items or p.txt or p.bal is not None):
                fresh.add(p.key)
                encoded = _provider_json(p)
                if cached.get(p.key) != encoded:
                    cached[p.key] = encoded
                    changed = True
        merged = []
        now = datetime.now(timezone.utc)
        for p in snap.all_quota:
            if p.key in fresh:
                merged.append(p)
                continue
            old = _provider_from_json(cached.get(p.key)) if cached.get(p.key) else None
            keep = old is not None and (old.updated_at is None or now - old.updated_at <= timedelta(days=max_age_days))
            if keep:
                merged.append(replace(old, ok=True, stale=True))
            else:
                merged.append(p)
        # 默认四家即使用户把 Antigravity 关掉、Token Monitor 暂时不返回，
        # 也从缓存补回来（标 STALE），避免额度格直接消失。
        present = {p.key for p in merged}
        for key in PROVIDERS:
            if key in present or key not in cached:
                continue
            old = _provider_from_json(cached.get(key))
            if old is None:
                continue
            if old.updated_at is not None and now - old.updated_at > timedelta(days=max_age_days):
                continue
            merged.append(replace(old, ok=True, stale=True))
        snap.all_quota = tuple(merged)
        snap.quota = tuple(p for p in merged if p.key in PROVIDERS)
        if changed:
            _save_quota_cache(path, cached)
    return snap


class TmSource:
    """读 hub-devices.json；文件没变就不重读，读坏了就沿用上次的好结果。"""

    def __init__(self, path=None, keep_last: bool = False):
        self.path = Path(os.path.expandvars(str(path))) if path else default_tm_file()
        self.keep_last = keep_last
        self._raw: dict | None = None
        self._key: tuple[int, int] | None = None
        self.last_error: str | None = None

    def refresh(self) -> bool:
        """必要时重读文件；返回当前是否有可用数据。"""
        try:
            key = tm_file_key(self.path)
            if key == self._key and self._raw is not None:
                return True
            data = read_tm_file(self.path)
        except (OSError, ValueError) as e:  # JSONDecodeError / UnicodeDecodeError 都是 ValueError
            msg = f"{type(e).__name__}: {e}"
            if msg != self.last_error:  # 同一个错误只记一次，避免每 10 秒刷屏
                log.warning("Token Monitor file %s unreadable, keeping last good data: %s", self.path, msg)
            self.last_error = msg
            return self._raw is not None
        self._raw, self._key, self.last_error = data, key, None
        return True

    def snapshot(self, now: datetime | None = None) -> TmSnapshot | None:
        """没有任何好结果（从没读成功）时返回 None。"""
        if not self.refresh():
            return None
        snap = build_snapshot(self._raw, now)
        if self.keep_last and snap is not None:
            snap = apply_last_known_quota(snap, self.path)
        return snap

    @property
    def raw(self) -> dict | None:
        """最近一次成功读取的 hub-devices.json 内容（只读；数据明细页用）。"""
        return self._raw

    def detail(self, period: str, now: datetime | None = None):
        """数据明细页入口：detail_data.build_detail 的薄包装；无可用文件时返回 None。"""
        if not self.refresh():
            return None
        import detail_data  # 延迟导入：detail_data 反向依赖本模块的解析工具

        return detail_data.build_detail(self._raw, period, now)
