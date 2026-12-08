"""数据明细的表格式呈现（纯函数，方便测试）。

输入 = GUI 最近的消息 msgs + extras（TmSnapshot、模型速率、天气、待办、ZCode、本机、连接）。
输出 = [{"title": str, "columns": [...], "rows": [[...]], "align": [...], "note": str}, ...]
可选字段：groups（两级表头的分组）、short（组内短列名）、merge（连续相同值只显示第一行的列）、
tones（与 rows 同形的语气：""/"err"/"warn"/"muted"）。
GUI（detail_view）只负责把 sections 画出来；所有格式化/缺省处理都在这里。
"""
from __future__ import annotations

import math
import re
from datetime import datetime
from typing import Any

import dashboard_v2
import model_speed
import tm_source

TOP_N = 10   # 每个列表只保留前 10 行，数据页保持轻量


def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value: Any) -> list:
    return value if isinstance(value, list) else []


def _int(value: Any) -> int:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0
    return int(number) if math.isfinite(number) else 0


def _float(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return number if math.isfinite(number) else 0.0


def _tokens(value: Any) -> str:
    return f"{_int(value):,}" if value not in (None, "") else "—"


def _cost(value: Any) -> str:
    return f"${_float(value):,.2f}" if value not in (None, "") else "—"


def _pct(value: Any) -> str:
    return f"{_float(value):.1f}%" if value not in (None, "") else "—"


def _ms(value: Any) -> str:
    total = max(0, _int(value)) // 1000
    hours, rem = divmod(total, 3600)
    minutes, seconds = divmod(rem, 60)
    if hours >= 24:
        days, hours = divmod(hours, 24)
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes:02d}m"
    return f"{minutes}m {seconds:02d}s" if minutes else f"{seconds}s"


def _dt(value: Any) -> str:
    if isinstance(value, datetime):
        try:
            return value.astimezone().strftime("%m-%d %H:%M:%S")
        except (ValueError, OSError):
            return value.strftime("%m-%d %H:%M:%S")
    return "—" if value in (None, "") else str(value)


def _section(title: str, columns: list[str], rows: list[list[Any]], *, align: list[str] | None = None,
             note: str = "", groups: list[tuple[str, int]] | None = None, short: list[str] | None = None) -> dict:
    """groups（可选）= [(组标题, 跨几列), ...]，依次覆盖全部列；组标题为空 = 这一列不分组（表头跨两行）。
    short（可选）= 组内短列名（与 columns 一一对应）；不给就用 columns。"""
    sec = {
        "title": title,
        "columns": columns,
        "rows": [[("" if cell is None else str(cell)) for cell in row] for row in rows],
        "align": align or (["w"] + ["e"] * (len(columns) - 1)),
        "note": note,
    }
    if groups:
        sec["groups"] = [[str(label), int(span)] for label, span in groups]
    if short:
        sec["short"] = [str(s) for s in short]
    return sec


def _quota_tones(rows: list[list[str]]) -> list[list[str]]:
    """额度表每格的语气：剩余 ≤20% -> err；状态“偏旧” -> warn，“无数据” -> muted。"""
    tones = []
    for row in rows:
        tone = [""] * len(row)
        if len(row) > 3:
            pcts = [float(p) for p in re.findall(r"(\d+(?:\.\d+)?)%", row[3])]
            if pcts and min(pcts) <= 20:
                tone[3] = "err"
        if len(row) > 6 and row[6] != "正常":
            tone[6] = "warn" if row[6] == "偏旧" else "muted"
        tones.append(tone)
    return tones


def _speed(rows: list[dict], name: str, window: str) -> str:
    try:
        value = model_speed.match_speed(rows, name)
    except Exception:  # noqa: BLE001
        value = None
    if value is None:
        return "—"
    return f"{value:.1f}"


def _canon_map(values: dict) -> dict:
    out: dict[str, float] = {}
    for name, value in _dict(values).items():
        key = tm_source.canonical_model_name(name)
        out[key] = out.get(key, 0) + _int(value)
    return out


def _canon_money(values: dict) -> dict:
    out: dict[str, float] = {}
    for name, value in _dict(values).items():
        key = tm_source.canonical_model_name(name)
        out[key] = out.get(key, 0.0) + _float(value)
    return out


def _period_map(periods: dict, key: str) -> dict:
    return _dict(_dict(periods.get(key)).get("client_models"))


def _model_summary_rows(snap, speeds: dict | None) -> list[list[Any]]:
    periods = _dict(getattr(snap, "periods", {}))
    all_models = _canon_map(_dict(_dict(periods.get("allTime")).get("models")))
    if not all_models:
        return []
    rows_by_w = _dict(_dict(speeds).get("rows"))
    today_models = _canon_map(_dict(_dict(periods.get("today")).get("models")))
    month_models = _canon_map(_dict(_dict(periods.get("month")).get("models")))
    today_rows = _list(rows_by_w.get("today"))
    all_rows = _list(rows_by_w.get("all"))
    total = sum(_int(v) for v in all_models.values())
    today_total = sum(_int(v) for v in today_models.values())
    costs_today = _canon_money(_dict(_dict(periods.get("today")).get("model_costs")))
    costs_month = _canon_money(_dict(_dict(periods.get("month")).get("model_costs")))
    costs_all = _canon_money(_dict(_dict(periods.get("allTime")).get("model_costs")))
    rows = []
    for name, tokens in sorted(all_models.items(), key=lambda kv: (-_int(kv[1]), kv[0])):
        today = _int(today_models.get(name))
        month = _int(month_models.get(name))
        rows.append([
            name, _tokens(today), _tokens(month), _tokens(tokens),
            _pct(_int(today) * 100.0 / today_total) if _int(today) and today_total else "—",
            _pct(_int(tokens) * 100.0 / total) if total else "—",
            _cost(costs_today.get(name)), _cost(costs_month.get(name)), _cost(costs_all.get(name)),
            _speed(today_rows, name, "today"), _speed(all_rows, name, "all"),
        ])
    return rows[:TOP_N]


def _client_model_rows(snap) -> list[list[Any]]:
    periods = _dict(getattr(snap, "periods", {}))
    today = _period_map(periods, "today")
    month = _period_map(periods, "month")
    all_time = _period_map(periods, "allTime")
    costs_all = _dict(_dict(periods.get("allTime")).get("client_model_costs"))
    costs_today = _dict(_dict(periods.get("today")).get("client_model_costs"))
    costs_month = _dict(_dict(periods.get("month")).get("client_model_costs"))
    keys = set()
    for period in (today, month, all_time):
        for client, models in period.items():
            for name in _dict(models):
                keys.add((str(client), str(name)))
    rows = []
    for client, name in keys:
        a = _int(_dict(all_time.get(client)).get(name))
        t = _int(_dict(today.get(client)).get(name))
        m = _int(_dict(month.get(client)).get(name))
        rows.append([client, name, t, m, a,
                     _float(_dict(costs_today.get(client)).get(name)),
                     _float(_dict(costs_month.get(client)).get(name)),
                     _float(_dict(costs_all.get(client)).get(name))])
    rows.sort(key=lambda row: (-row[4], row[0], row[1]))
    return [[client, name, _tokens(t), _tokens(m), _tokens(a), _cost(ct), _cost(cm), _cost(ca)]
            for client, name, t, m, a, ct, cm, ca in rows[:TOP_N]]


def _speed_rows(speeds: dict | None) -> tuple[list[list[Any]], str]:
    rows_by_w = _dict(_dict(speeds).get("rows"))
    status = _dict(_dict(speeds).get("status"))
    groups: dict[str, str] = {}
    for window in ("all", "today", "week", "month"):
        for row in _list(rows_by_w.get(window)):
            raw = str(_dict(row).get("model") or "")
            key = model_speed.normalize_model(raw)
            if key and key not in groups:
                groups[key] = tm_source.canonical_model_name(raw) or raw
    if not groups:
        return [], "tokscale 还没有数据"
    out = []
    for key, name in groups.items():
        cells = [_speed(_list(rows_by_w.get(w)), name, w) for w in ("today", "week", "month", "all")]
        all_rows = [_dict(row) for row in _list(rows_by_w.get("all"))
                    if model_speed.normalize_model(str(_dict(row).get("model") or "")) == key]
        tokens = sum(_int(row.get("out")) for row in all_rows)
        duration = sum(_int(row.get("ms")) for row in all_rows)
        samples = sum(_int(row.get("samples")) for row in all_rows)
        out.append([name, *cells, _tokens(tokens), _ms(duration), str(samples) if samples else "—"])
    out.sort(key=lambda row: (-_float(str(row[4]).replace("—", "0")), row[0]))
    out = out[:TOP_N]
    note = ""
    if status.get("error"):
        note = f"tokscale 统计出错：{status['error']}"
    elif status.get("updated") is not None:
        note = f"tokscale 上次统计 {status['updated']:%m-%d %H:%M:%S}" + ("（正在统计…）" if status.get("busy") else "")
    elif status.get("busy"):
        note = "tokscale 正在统计…"
    elif status.get("available", True):
        note = "tokscale 还没有统计过"
    return out, note


def _quota_rows(snap, now: datetime) -> list[list[Any]]:
    rows = []
    for provider in getattr(snap, "all_quota", ()) or ():
        name = str(getattr(provider, "name", "") or getattr(provider, "key", "?"))
        plan = str(getattr(provider, "plan", "") or "")
        status = "无数据" if not getattr(provider, "ok", True) else ("偏旧" if getattr(provider, "stale", False) else "正常")
        emitted = False
        for item in getattr(provider, "items", ()) or ():
            resets = getattr(item, "resets_at", None)
            reset = "—"
            if isinstance(resets, datetime):
                remain = (resets - now).total_seconds()
                reset = dashboard_v2.fmt_countdown(remain) if remain > 0 else "已到"
            left = getattr(item, "left", None)
            rows.append([name, plan, getattr(item, "l", "?"), "—" if left is None else f"{left}%", reset, _dt(getattr(provider, "updated_at", None)), status])
            emitted = True
        for item in getattr(provider, "txt", ()) or ():
            lefts = getattr(item, "lefts", ()) or ()
            if getattr(item, "value", None) is not None:
                value = str(item.value)
            else:
                value = "/".join("—" if left is None else f"{left}%" for left in lefts) or "—"
            rows.append([name, plan, getattr(item, "name", "?"), value, "—", _dt(getattr(provider, "updated_at", None)), status])
            emitted = True
        bal = getattr(provider, "bal", None)
        if bal:
            rows.append([name, plan, "余额", str(bal), "—", _dt(getattr(provider, "updated_at", None)), status])
            emitted = True
        if not emitted:
            rows.append([name, plan, "—", "—", "—", _dt(getattr(provider, "updated_at", None)), status])
    return rows


def _daily_rows(snap) -> list[list[Any]]:
    rows = []
    total_t = total_c = total_ms = 0
    for item in getattr(snap, "daily_totals", ()) or ():
        d = _dict(item)
        tokens, cost, active = _int(d.get("tokens")), _float(d.get("cost")), _int(d.get("active_ms"))
        total_t += tokens
        total_c += cost
        total_ms += active
        rows.append([str(d.get("date") or "?"), _tokens(tokens), _cost(cost), _ms(active)])
    if rows:
        rows.insert(0, ["合计", _tokens(total_t), _cost(total_c), _ms(total_ms)])
    return rows[:TOP_N]


def _device_rows(snap) -> list[list[Any]]:
    rows = []
    for item in getattr(snap, "devices", ()) or ():
        d = _dict(item)
        today = _tokens(d.get("today_tokens")) + ("" if d.get("today_valid", True) else "（跨天）")
        rows.append([
            str(d.get("id") or "?"), str(d.get("hostname") or ""),
            today, _tokens(d.get("month_tokens")), _tokens(d.get("total_tokens")),
            _cost(d.get("today_cost")), _cost(d.get("month_cost")), _cost(d.get("total_cost")),
            _dt(d.get("updated_at")), str(d.get("os") or d.get("platform") or ""),
        ])
    return rows[:TOP_N]


def _zcode_rows(zcode: dict | None) -> list[list[Any]]:
    z = _dict(zcode)
    if not z or z.get("decode_tok_s") is None:
        return [["状态", "ZCode 账本不可用"]]
    def rate(key: str) -> str:
        value = z.get(key)
        return "—" if value is None else f"{_float(value):.1f} tok/s"
    return [
        ["会话", str(z.get("title") or z.get("session_id") or "—")],
        ["会话 ID", str(z.get("session_id") or "—")],
        ["模型", str(z.get("model") or "—")],
        ["已完成调用", _tokens(z.get("calls"))],
        ["解码速度（扣 TTFT）", rate("decode_tok_s")],
        ["整次速度（含 TTFT）", rate("whole_tok_s")],
        ["最近一次调用", rate("last_tok_s")],
        ["最近一次解码", rate("last_decode_tok_s")],
        ["最近一次 TPM", _tokens(z.get("last_tpm")) + " TPM" if z.get("last_tpm") is not None else "—"],
    ]


def _pc_rows(pc: dict | None, local: dict | None) -> list[list[Any]]:
    rows = []
    p, loc = _dict(pc), _dict(local)
    if p:
        rows.append(["PC 缓存", "CPU", f"{_float(p.get('cpu_pct')):.1f}%"])
        rows.append(["PC 缓存", "内存", f"{_int(p.get('mem_pct'))}%"
                     + (f"（{_float(p.get('mem_used_gb')):.1f}/{_float(p.get('mem_total_gb')):.1f} GB）" if p.get("mem_total_gb") else "")])
        rows.append(["PC 缓存", "磁盘", f"剩余 {_float(p.get('disk_free_gb')):.1f} GB / {_float(p.get('disk_total_gb')):.1f} GB（{_float(p.get('disk_used_pct')):.1f}% 已用）"])
        rows.append(["PC 缓存", "开机", str(p.get("uptime_str") or "—")])
    for key, label, unit in (("cpu", "CPU", "%"), ("mem", "内存", "%"), ("disk", "磁盘", "%"),
                             ("gpu", "GPU", "%"), ("gpu_temp", "GPU 温度", "°C")):
        if loc.get(key) is not None:
            rows.append(["推送快照", label, f"{loc[key]}{unit}"])
    if loc.get("net_up") is not None or loc.get("net_down") is not None:
        rows.append(["推送快照", "网络", f"↑{loc.get('net_up', '—')} ↓{loc.get('net_down', '—')}"])
    if loc.get("time"):
        rows.append(["推送快照", "读数时间", str(loc["time"])])
    return rows or [["—", "—", "无本机读数"]]


def _weather_sections(weather: dict | None) -> list[dict]:
    wx = _dict(weather)
    if not wx:
        return [_section("天气（未设置城市或还没有数据）", ["项目", "值"], [["—", "—"]], align=["w", "w"])]
    try:
        import studio_data
        desc = studio_data.weather_desc_cn(int(wx.get("code") or 0))
    except Exception:  # noqa: BLE001
        desc = ""
    day = _dict((_list(wx.get("daily")) or [{}])[0])
    current = [
        ["城市", str(wx.get("place") or "—")],
        ["天气", desc or "—"],
        ["温度", "—" if wx.get("temp") is None else f"{wx['temp']}°C"],
        ["体感", "—" if wx.get("feels_like") is None else f"{wx['feels_like']}°C"],
        ["湿度", "—" if wx.get("humidity") is None else f"{wx['humidity']}%"],
        ["风", "—" if wx.get("wind") is None else f"{wx['wind']} km/h"],
        ["风向", "—" if wx.get("wind_dir") is None else f"{_float(wx['wind_dir']):.0f}°"],
        ["气压", "—" if wx.get("pressure") is None else f"{_float(wx['pressure']):.1f} hPa"],
        ["降水", "—" if wx.get("precipitation") is None else f"{_float(wx['precipitation']):.1f} mm"],
        ["紫外线", "—" if wx.get("uv_index") is None else f"{_float(wx['uv_index']):.1f}"],
        ["日出/日落", f"{str(wx.get('sunrise') or '—')[-5:]} / {str(wx.get('sunset') or '—')[-5:]}"],
        ["告警", str(wx.get("alert") or "—")],
        ["数据时间", str(wx.get("time") or "—")],
        ["今日最高/最低", f"{day.get('tmax', '—')} / {day.get('tmin', '—')} °C"],
    ]
    return [_section("天气 · 当前", ["项目", "值"], current[:TOP_N], align=["w", "w"])]
    hourly = _list(wx.get("hourly"))[:TOP_N]
    if hourly:
        try:
            import studio_data
            code_name = studio_data.weather_desc_cn
        except Exception:  # noqa: BLE001
            code_name = lambda _c: ""
        sections.append(_section("天气 · 逐时（未来 24 小时）", ["时间", "温度", "天气", "降水概率", "降水", "UV"], [
            [str(h.get("time") or ""), "—" if h.get("temp") is None else f"{h['temp']}°C",
             code_name(int(h.get("code") or 0)), f"{_int(h.get('prob'))}%", f"{_float(h.get('precip')):.1f} mm",
             "—" if h.get("uv") is None else f"{_float(h['uv']):.1f}"]
            for h in hourly if isinstance(h, dict)
        ], align=["w", "e", "w", "e", "e", "e"]))
    daily = _list(wx.get("daily"))[:5]
    if daily:
        try:
            import studio_data
            code_name = studio_data.weather_desc_cn
        except Exception:  # noqa: BLE001
            code_name = lambda _c: ""
        sections.append(_section("天气 · 逐日", ["日期", "最低", "最高", "天气", "降水概率"], [
            [str(d.get("date") or ""), "—" if d.get("tmin") is None else f"{d['tmin']}°",
             "—" if d.get("tmax") is None else f"{d['tmax']}°", code_name(int(d.get("code") or 0)), f"{_int(d.get('pop'))}%"]
            for d in daily if isinstance(d, dict)
        ], align=["w", "e", "e", "w", "e"]))
    return sections


def _todo_rows(items: list | None) -> list[list[Any]]:
    rows = []
    for item in _list(items):
        d = _dict(item)
        rows.append(["✓" if d.get("done") else "○", "！" if d.get("important") else "", str(d.get("text") or "")])
    return rows[:TOP_N]


def _connection_sections(board: dict | None, mouse: dict | None, msg_times: dict | None) -> list[dict]:
    b = _dict(board)
    conn = []
    fw = b.get("fw")
    src = b.get("fw_source")
    conn.append(["固件", (str(fw) if fw else "—") + (f"（源码 {src}" + ("，板上偏旧）" if b.get("fw_outdated") else "）") if src else "")])
    link = b.get("link")
    conn.append(["连接", (f"{link[0]} · {link[1]}" if link else "未连接")])
    if b.get("addr"):
        conn.append(["地址", str(b["addr"])])
    if b.get("wifi"):
        conn.append(["Wi-Fi", str(b["wifi"])])
    if b.get("screen"):
        conn.append(["屏幕", str(b["screen"])])
    if b.get("refresh_count") is not None:
        conn.append(["本次连接刷新", f"{b['refresh_count']} 次"])
    m = _dict(mouse)
    if m:
        if m.get("st") == "off":
            conn.append(["鼠标", "已关机或休眠"])
        elif m.get("st") == "na":
            conn.append(["鼠标", "无读数"])
        else:
            bits = [f"电量 {m.get('pct', '—')}%"]
            if m.get("chg"):
                bits.append("充电中")
            if m.get("at"):
                bits.append(f"读数 {m['at']}")
            if m.get("st") == "stale":
                bits.append("偏旧")
            conn.append(["鼠标", " · ".join(bits)])
    return [_section("连接与板子", ["项目", "值"], conn or [["—", "—"]], align=["w", "w"])]


def build_sections(msgs: dict | None, extras: dict | None = None, now: datetime | None = None) -> list[dict]:
    msgs = _dict(msgs)
    extras = _dict(extras)
    now = now or datetime.now().astimezone()
    snap = extras.get("snap")
    speeds = _dict(extras.get("speeds"))
    periods = _dict(getattr(snap, "periods", {})) if snap is not None else {}
    sections: list[dict] = []

    if snap is not None and periods:
        p_today, p_month, p_all = (_dict(periods.get(k)) for k in ("today", "month", "allTime"))
        overview = [
            ["Tokens", _tokens(p_today.get("tokens")), _tokens(p_month.get("tokens")), _tokens(p_all.get("tokens"))],
            ["费用", _cost(p_today.get("cost")), _cost(p_month.get("cost")), _cost(p_all.get("cost"))],
            ["Cache 读取", _tokens(p_today.get("cache_read")), _tokens(p_month.get("cache_read")), _tokens(p_all.get("cache_read"))],
            ["Cache 写入", _tokens(p_today.get("cache_write")), _tokens(p_month.get("cache_write")), _tokens(p_all.get("cache_write"))],
            ["输出 tokens", _tokens(p_today.get("output")), _tokens(p_month.get("output")), _tokens(p_all.get("output"))],
            ["未分类 tokens", _tokens(p_today.get("unclassified")), _tokens(p_month.get("unclassified")), _tokens(p_all.get("unclassified"))],
            ["模型数", str(len(_dict(p_today.get("models")))), str(len(_dict(p_month.get("models")))), str(len(_dict(p_all.get("models"))))],
            ["客户端数", str(len(_dict(p_today.get("client_models")))), str(len(_dict(p_month.get("client_models")))), str(len(_dict(p_all.get("client_models"))))],
        ]
        sections.append(_section("概览（跨设备）", ["指标", "今日", "本月", "累计（全部时间）"], overview,
                                 note="今日/本月按 Token Monitor 的本地日/月；累计 = allTime。",
                                 short=["指标", "今日", "本月", "累计"]))
        client_rows = _client_model_rows(snap)
        sections.append(_section(
            "模型 · 按客户端", ["客户端", "模型", "今日", "本月", "累计（全部时间）", "今日费用", "本月费用", "累计费用"], client_rows,
            align=["w", "w", "e", "e", "e", "e", "e", "e"],
            groups=[("", 1), ("", 1), ("Tokens", 3), ("费用", 3)],
            short=["客户端", "模型", "今日", "本月", "累计", "今日", "本月", "累计"],
            note="Token Monitor 把 antigravity-cli / antigravity-extension 都归到 antigravity 客户端，antigravity 一行的 token/费用已包含 CLI 和 IDE 扩展。DSH 的 deepseek-flash 和 workbuddy-global 的 deepseek-v4.1-flash-sg 都归到 V4.1 Flash（DSH 实际计费约 $0.054/M，和 V4.1 一致），下面的「模型汇总 / Token 构成 / 速率」已合并为 deepseek-v4.1-flash；本表保留原始 id 以便看各自来源和费用。",
        ))
        model_rows = _model_summary_rows(snap, speeds)
        sections.append(_section(
            "模型 · 汇总", ["模型", "今日", "本月", "累计（全部时间）", "今日占比", "累计占比", "今日费用", "本月费用", "累计费用", "今日速度", "全部速度"], model_rows,
            align=["w", "e", "e", "e", "e", "e", "e", "e", "e", "e", "e"],
            groups=[("", 1), ("Tokens", 3), ("占比", 2), ("费用", 3), ("速度 tok/s", 2)],
            short=["模型", "今日", "本月", "累计", "今日", "累计", "今日", "本月", "累计", "今日", "全部"],
            note="累计 = allTime；同名模型会跨客户端合并，来源/费用拆分见上一张「模型 · 按客户端」。",
        ))

    if snap is not None:
        quota = _section("额度", ["厂商", "计划", "项目", "剩余", "重置", "更新时间", "状态"],
                         _quota_rows(snap, now), align=["w", "w", "w", "e", "w", "w", "w"])
        quota["merge"] = [0, 1]                     # 连续相同的厂商 / 计划只在第一行显示
        quota["tones"] = _quota_tones(quota["rows"])
        sections.append(quota)
        sections.append(_section("每日活动", ["日期", "Tokens", "费用", "活跃时长"], _daily_rows(snap)))
        sections.append(_section("设备", ["设备", "主机名", "今日", "本月", "累计（全部时间）", "今日费用", "本月费用", "累计费用", "更新时间", "平台"],
                                 _device_rows(snap), align=["w", "w", "e", "e", "e", "e", "e", "e", "w", "w"],
                                 groups=[("", 1), ("", 1), ("Tokens", 3), ("费用", 3), ("", 1), ("", 1)],
                                 short=["设备", "主机名", "今日", "本月", "累计", "今日", "本月", "累计", "更新时间", "平台"]))

    return sections
