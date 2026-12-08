"""仪表盘 v2 消息构造（纯函数）。契约见 docs/dashboard-v2-protocol.md。

输入 = TmSnapshot（tm_source.py）+ 鼠标读数 + 当前时间，输出 = dash / quota / models /
heat / mouse 五个 dict。所有数字在这里格式化成字符串，新鲜度、告警判断也在这里；固件只画。
每条消息编码后（含 `\\n`）保证 ≤ 1024 字节，超了就裁剪。
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta

from tm_source import TmSnapshot

MAX_LINE = 1024
HEAT_WEEKS = (4, 26)  # 热图整周数的允许范围（默认 10 周 = 7 行 × 10 列，见 DEFAULT_V2）
PRIMARIES = ("today", "total")
HEAT_ROWS = (5, 7)  # 热图每列几格；7 = 按星期对齐（默认），5 = 不按星期
REFRESH_MINUTES = (3, 5, 10, 15, 30, 60)  # 屏幕刷新间隔可选值；3 = 三色屏最短间隔（默认，不发 every）
HEAT_LEVELS = 12  # 热图密度档数（'1'–'9'、'A'–'C'；固件 1–8 档白→红，9–12 档红上加黑点）
HEAT_FULL = 1_000_000_000  # 热图固定刻度：一天用到这么多 token（1B）就是最深的第 12 档，每档 1/12
HEAT_DIGITS = "0123456789ABC"
B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
MODELS_VIEWS = ("share", "speed")  # MODELS 面板：token 占比（默认）/ 各模型生成速率 tok/s
SPEED_WINDOWS = ("today", "week", "month", "all")  # 速率统计窗口
SPEED_SCOPES = {"today": "TODAY", "week": "7D", "month": "MONTH", "all": "ALL"}  # 标题右侧的窗口标签
MODEL_NAME_MAX = 24  # 固件显示上限；超过的部分固件也会截断，主机先截可省字节
MODELS_WIRE_MAX = 5  # models 消息最多 5 项（固件 MODELS 面板行数上限；画布组件另用快照里的前 8 项）

# 墨水屏 QUOTA 区域像素高度预算（与 firmware/src/dashboard_v2.cpp 保持一致）
QUOTA_BUDGET_PX = 188   # QUOTA_BOTTOM(278) - QUOTA_TOP(90)
QUOTA_HH = 14           # 厂商标题行高
QUOTA_IH = 12           # 单条进度条或文本行高
QUOTA_GAP = 4           # 厂商之间间距
QUOTA_MAX_BARS = 4      # 单家最多展开的进度条数（对应固件 dash_model.h MAX_ITEMS）

# 新鲜度阈值（秒），见契约「状态字段 st」
TM_OK_S, TM_STALE_S = 15 * 60, 2 * 3600
MOUSE_OK_S, MOUSE_STALE_S = 10 * 60, 60 * 60

KINDS = ("dash", "mouse", "quota", "models", "heat")  # 发送顺序


# ---------------------------------------------------------------------------
# 格式化
# ---------------------------------------------------------------------------
def fmt_tokens(n) -> str:
    """3 位有效数字 + K/M/B/T：7_130_000_000 -> '7.13B'，969e6 -> '969M'，45_200 -> '45.2K'。"""
    n = float(n)
    if n < 1000:
        return str(int(n))
    units = "KMBT"
    v, i = n / 1000, 0
    while float(f"{v:.3g}") >= 1000 and i < len(units) - 1:  # 999.6K 先进位成 1000，再换单位
        v /= 1000
        i += 1
    v = float(f"{v:.3g}")
    return f"{v:.2f}{units[i]}" if v < 10 else f"{v:.1f}{units[i]}" if v < 100 else f"{v:.0f}{units[i]}"


def fmt_cost(x) -> str:
    return f"${float(x):,.2f}"


def fmt_countdown(seconds: float) -> str:
    """1h57m / 5d8h / 42m（向下取整到分钟）。"""
    minutes = max(0, int(seconds // 60))
    hours, mins = divmod(minutes, 60)
    if hours >= 24:
        return f"{hours // 24}d{hours % 24}h"
    return f"{hours}h{mins:02d}m" if hours else f"{mins}m"


def _aware(now: datetime) -> datetime:
    return now if now.tzinfo else now.astimezone()


def _hhmm(ts: datetime, now: datetime) -> str:
    return ts.astimezone(now.tzinfo).strftime("%H:%M")


def wire_size(msg: dict) -> int:
    """与 epaper_host.encode 同口径：紧凑 JSON + `\\n`，UTF-8 字节数。"""
    return len((json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8"))


# ---------------------------------------------------------------------------
# 新鲜度
# ---------------------------------------------------------------------------
def _bucket(age_s: float, ok_s: float, stale_s: float) -> str:
    return "ok" if age_s <= ok_s else "stale" if age_s <= stale_s else "na"


def tm_state(snap: TmSnapshot | None, now: datetime) -> str:
    if snap is None or snap.observed_at is None:
        return "na"
    return _bucket((now - snap.observed_at).total_seconds(), TM_OK_S, TM_STALE_S)


def mouse_state(reading, now: datetime) -> str:
    if reading is None:
        return "na"
    status = getattr(reading, "status", "na")
    if status == "off":
        return "off"
    if status != "ok":
        return "na"
    at = getattr(reading, "observed_at", None)
    if at is None:
        return "na"
    return _bucket(now.timestamp() - at, MOUSE_OK_S, MOUSE_STALE_S)


# ---------------------------------------------------------------------------
# 超长裁剪
# ---------------------------------------------------------------------------
def _shrink_models(msg: dict) -> bool:
    m = msg.get("m") or []
    long = [x for x in m if len(x[0]) > MODEL_NAME_MAX]
    if long:
        for x in long:
            x[0] = x[0][:MODEL_NAME_MAX - 1] + "~"
        return True
    if m:
        m.pop()
        return True
    return False


def _shrink_quota(msg: dict) -> bool:
    ps = msg.get("p") or []
    if any(len(p.get("plan", "")) > 8 for p in ps):
        for p in ps:
            if len(p.get("plan", "")) > 8:
                p["plan"] = p["plan"][:7] + "~"
        return True
    if any("rst" in it for p in ps for it in p.get("i", [])):
        for p in ps:
            for it in p.get("i", []):
                it.pop("rst", None)
        return True
    for p in reversed(ps):
        if p.get("txt"):
            p["txt"].pop()
            if not p["txt"]:
                del p["txt"]
            return True
    for p in reversed(ps):  # 先从最后一家删额度项，空了再删整家
        if p.get("i"):
            p["i"].pop()
            return True
    if ps:
        ps.pop()
        return True
    return False


_SHRINKERS = {"models": _shrink_models, "quota": _shrink_quota}


def fit(msg: dict, limit: int = MAX_LINE) -> dict:
    """裁剪到编码后 ≤ limit 字节。能裁的只有 models / quota；其余消息结构固定，不会超。"""
    shrink = _SHRINKERS.get(msg.get("type"))
    while wire_size(msg) > limit:
        if shrink is None or not shrink(msg):
            raise ValueError(f"{msg.get('type')} message cannot fit in {limit} bytes")
    return msg


# ---------------------------------------------------------------------------
# 五种消息
# ---------------------------------------------------------------------------
def build_dash(snap: TmSnapshot | None, now: datetime, primary: str = "today", refresh_min: int = 3) -> dict:
    """main = 展开的周期（带千分位全数字 + 费用），alt = 另一个周期（缩写小字）。
    time = Token Monitor 设备最新的 updatedAt（本地时间），不是当前时间。
    refresh_min 比最短间隔长时带 every（秒）：板子显示过数据画面后，最多这么久刷新一次。"""
    now = _aware(now)
    st = tm_state(snap, now)
    msg: dict = {"v": 2, "type": "dash", "st": st}
    if refresh_min in REFRESH_MINUTES and refresh_min > REFRESH_MINUTES[0]:
        msg["every"] = refresh_min * 60
    if snap is not None and snap.observed_at is not None:
        msg["time"] = snap.observed_at.astimezone(now.tzinfo).strftime("%m-%d %H:%M")
    if snap is not None and st != "na":
        today = ("TODAY", snap.today_tokens, snap.today_cost)
        total = ("TOTAL", snap.total_tokens, snap.total_cost)
        first, other = (total, today) if primary == "total" else (today, total)
        msg["main"] = {"l": first[0], "tok": f"{int(first[1]):,}", "cost": fmt_cost(first[2])}
        msg["alt"] = {"l": other[0], "tok": fmt_tokens(other[1])}
    return fit(msg)


def _provider_state(p, now: datetime) -> str:
    if not p.ok:
        return "na"
    if p.updated_at is None:
        # 没时间戳但还有读数：当作上次刷新的旧值，保留并标 STALE。
        return "stale" if (p.items or p.txt or p.bal is not None) else "na"
    st = _bucket((now - p.updated_at).total_seconds(), TM_OK_S, TM_STALE_S)
    if p.stale or st == "stale":
        return "stale"
    if st == "na":
        # 额度是「最后一次刷新」的快照：应用关了也继续显示旧值，只打 STALE。
        return "stale"
    return st


def _text_segment(t, now: datetime) -> dict:
    """`C/G 72%/64%`：缺的或重置时刻已过的读数写 `--`；任一读数 ≤10 就告警 w:1。
    非百分比的项（DeepSeek 今日花费）原样写 `Today ¥7.42`，不告警。"""
    if t.value is not None:
        return {"s": f"{t.name} {t.value}"}
    shown = []
    for i, left in enumerate(t.lefts):
        rst = t.resets[i] if i < len(t.resets) else None
        if left is not None and rst is not None and (rst - now).total_seconds() <= 0:
            left = None
        shown.append(left)
    seg: dict = {"s": f"{t.name} " + "/".join("--" if v is None else f"{v}%" for v in shown)}
    if any(v is not None and v <= 10 for v in shown):
        seg["w"] = 1
    return seg


def _quota_item_dict(label: str, left: int | None, resets_at: datetime | None, now: datetime) -> dict:
    rst = None
    if resets_at is not None:
        remain = (resets_at - now).total_seconds()
        if remain > 0:
            rst = fmt_countdown(remain)
        else:  # 重置时刻已过，但还没取得新读数：不假定变回 100
            left = None
    item: dict = {"l": label, "left": left}
    if rst is not None:
        item["rst"] = rst
    return item


def _expand_secondary_bars(t, now: datetime) -> list[dict] | None:
    """能展开为完整进度条的二级额度（如 Antigravity 的 C/G 5h/Wk、OpenCode 的 Month 月额度）。
    返回进度条 dict 列表；不适合画条（如金额文字或过长标签）返回 None。"""
    if t.value is not None or not t.lefts:
        return None
    if t.name == "C/G" and len(t.lefts) == 2:
        bars = []
        for idx, lbl in enumerate(("C/G 5h", "C/G Week")):
            left = t.lefts[idx]
            rst = t.resets[idx] if idx < len(t.resets) else None
            if left is not None or rst is not None:
                bars.append(_quota_item_dict(lbl, left, rst, now))
        return bars or None
    if len(t.lefts) == 1 and len(t.name) <= 6:
        rst = t.resets[0] if t.resets else None
        return [_quota_item_dict(t.name, t.lefts[0], rst, now)]
    return None


def _dual_group_rows(items) -> int:
    """与固件 parseDualGroup() 同步：若 2..4 项按空格分成 2 个前缀组（每组 1..2 项），返回组内最大行数（1 或 2），否则 0。"""
    n = len(items)
    if n < 2 or n > QUOTA_MAX_BARS:
        return 0
    counts: dict[str, int] = {}
    for it in items:
        lbl = str(it.get("l", ""))
        sp = lbl.find(" ")
        if sp <= 0 or sp >= len(lbl) - 1:
            return 0
        grp = lbl[:sp]
        counts[grp] = counts.get(grp, 0) + 1
        if len(counts) > 2 or counts[grp] > 2:
            return 0
    return max(counts.values()) if len(counts) == 2 else 0


def _quota_entry_height(e: dict, row_h: int = 11, bar_row_h: int = 15, second_bar: bool = True) -> int:
    """与固件 dashboard_v2.cpp 的 providerHeight() 完全同步的单家像素高度。"""
    na = e.get("st") == "na"
    items = () if na else (e.get("i") or ())
    has_txt = False if na else bool(e.get("txt"))
    h = 13
    n = len(items)
    dg_rows = _dual_group_rows(items)
    # 嵌套双组（如 Gem 5h / Gem Week / C/G 5h / C/G Week，或 3 项 Gem 5h / Gem Week / C/G Week）
    if dg_rows:
        h += 12 + bar_row_h + ((bar_row_h if second_bar else 11) if dg_rows >= 2 else 0)
    elif n in (1, 2):
        h += bar_row_h
    elif n >= 3:
        h += bar_row_h + (bar_row_h if second_bar else 11)
    if has_txt:
        h += row_h
    return h


def _quota_entries_height(entries: list[dict], gap: int = 5, second_bar: bool = True) -> int:
    """按固件 drawQuota() 紧凑档位公式估算总像素高度。"""
    if not entries:
        return 0
    return sum(_quota_entry_height(e, 11, 15, second_bar) for e in entries) + max(0, len(entries) - 1) * gap


def _trim_quota_to_budget(entries: list[dict]) -> list[dict]:
    """严格按屏幕 188px 高度裁剪：超出屏幕的整家不发（与固件 drawQuota 保持一致，绝不显示半截）。"""
    out: list[dict] = []
    for e in entries:
        cand = [*out, e]
        if _quota_entries_height(cand, gap=4, second_bar=False) <= QUOTA_BUDGET_PX:
            out.append(e)
        else:
            break
    return out


def _build_quota_entries(selected, now: datetime, mode: str) -> list[dict]:
    """按分级策略构造 quota 的 p 列表（优先折叠而非丢弃信息）：
    - 'expand':   空间足够时，二级可画条额度（如 C/G、Mo）展开成完整进度条
    - 'fold_sec': 先折叠二级额度为紧凑文字行（默认 4 家经典形态）
    - 'fold_wk':  仍放不下时，再把周额度 Wk 也折叠（有二级文字行则同行左右并排，无文字行则折叠到标题行右侧，不丢数字）
    - 'compact':  极端多厂商兜底：省略二级文字行，保留核心 5h + 折叠在标题右侧的 Wk
    """
    out = []
    for p in selected:
        entry: dict = {"n": p.name}
        if p.plan:
            entry["plan"] = p.plan
        pst = _provider_state(p, now)
        if pst != "ok":
            entry["st"] = pst
        if pst != "na":
            if p.bal is not None:
                entry["bal"] = p.bal
                if mode != "compact":
                    txt = [_text_segment(t, now) for t in p.txt]  # 余额类二级行（如 DeepSeek 今日花费）
                    if txt:
                        entry["txt"] = txt
            else:
                items = [_quota_item_dict(it.l, it.left, it.resets_at, now) for it in p.items]
                txt = []
                if mode == "expand":
                    for t in p.txt:
                        expanded = _expand_secondary_bars(t, now)
                        if expanded and len(items) + len(expanded) <= QUOTA_MAX_BARS:
                            items.extend(expanded)
                        else:
                            txt.append(_text_segment(t, now))
                elif mode == "fold_sec":
                    txt = [_text_segment(t, now) for t in p.txt]
                elif mode in ("fold_wk", "compact"):
                    if mode == "fold_wk":
                        txt = [_text_segment(t, now) for t in p.txt]
                    wk_items = [it for it in items if it.get("l") in ("Wk", "Week", "Gem Wk", "Gem Week")]
                    non_wk = [it for it in items if it.get("l") not in ("Wk", "Week", "Gem Wk", "Gem Week")]
                    if wk_items and non_wk:
                        items = non_wk
                        wk = wk_items[0]
                        left = wk.get("left")
                        wk_text = f"Week {'--' if left is None else f'{left}%'}"
                        if txt:
                            seg: dict = {"s": wk_text}
                            if left is not None and left <= 10:
                                seg["w"] = 1
                            txt.insert(0, seg)
                        else:
                            entry["bal"] = wk_text  # 折叠到标题行右侧，省出 12px 且保留周额度数字
                if items:
                    entry["i"] = items
                if txt:
                    entry["txt"] = txt
        out.append(entry)
    return out


def build_quota(snap: TmSnapshot | None, now: datetime,
                providers: list[str] | tuple[str, ...] | None = None) -> dict:
    now = _aware(now)
    st = tm_state(snap, now)
    msg: dict = {"v": 2, "type": "quota", "st": st}
    if snap is None:
        return msg
    if st == "na":
        # 设备数据整体过期（比如 Token Monitor 关了）时，额度仍然显示
        # 最后一次刷新到的值，只把 QUOTA 标题标成 STALE；没有额度数据才空。
        if not (getattr(snap, "all_quota", ()) or snap.quota):
            return msg
        msg["st"] = st = "stale"
    if providers is None:
        selected = snap.quota
    else:
        pool = getattr(snap, "all_quota", ()) or snap.quota
        by_key = {p.key: p for p in pool}
        seen: set[str] = set()
        selected = []
        for raw_key in providers:
            key = str(raw_key).strip().lower()
            if key and key not in seen and key in by_key:
                seen.add(key)
                selected.append(by_key[key])
    # 自适应像素高度分级：能放下就展开 -> 先折叠二级 -> 再折叠周额度 -> 极端情况精简二级；
    # 如果用户勾选太多导致最终依然超出 188px，严格截断超出屏幕的整家（不显示半截）。
    chosen = []
    for mode in ("expand", "fold_sec", "fold_wk", "compact"):
        chosen = _build_quota_entries(selected, now, mode)
        if _quota_entries_height(chosen, gap=4, second_bar=(mode == "expand")) <= QUOTA_BUDGET_PX:
            break
    msg["p"] = _trim_quota_to_budget(chosen)
    return fit(msg)


def speed_rows(window: str = "today", cfg: dict | None = None) -> list[tuple[str, float]]:
    """[(模型, tok/s)]，按速率从高到低。数据来自 model_speed 的后台缓存（不阻塞，刚启动可能为空）。"""
    import model_speed  # 延迟导入：占比视图不需要它
    rows = []
    for r in model_speed.shared_source(cfg).rows(window):
        try:
            v = float(r.get("tps"))
        except (TypeError, ValueError):
            continue
        if v > 0 and math.isfinite(v):
            rows.append((str(r.get("model") or "") or "?", v))
    rows.sort(key=lambda r: (-r[1], r[0]))
    return rows


def speed_msg(names: list[str], st: str, window: str = "today", cfg: dict | None = None) -> dict:
    """速率视图 models 消息：names（占比视图的模型名，已按占比排序）-> 每行 [名, 平均速率或 "--", -1]。"""
    window = window if window in SPEED_WINDOWS else "today"
    msg: dict = {"v": 2, "type": "models", "st": st, "view": "speed"}
    if st == "na":
        return fit(msg)
    msg["scope"] = SPEED_SCOPES[window]
    try:
        import model_speed
        srows = model_speed.shared_source(cfg).rows(window)
        out = []
        for n in names[:MODELS_WIRE_MAX]:
            v = model_speed.match_speed(srows, n)
            out.append([n, "--" if v is None else model_speed.fmt_tps(v), -1])
    except Exception:  # noqa: BLE001 - tokscale 缺失 / 读失败：全部显示 --
        out = [[n, "--", -1] for n in names[:MODELS_WIRE_MAX]]
    msg["m"] = out
    return fit(msg)


def build_models_speed(snap: TmSnapshot | None, now: datetime, primary: str = "today",
                       window: str = "today", cfg: dict | None = None) -> dict:
    """view:"speed"：行 = 占比视图的那几行（同模型、同顺序），右侧数字换成该模型的平均速率（没有记录 "--"）。
    scope = 窗口标签；Token Monitor 快照不可用 st:"na"（固件显示占位）。"""
    st = tm_state(snap, _aware(now))
    if snap is None or st == "na":
        return speed_msg([], "na", window, cfg)
    rows = snap.models if primary == "total" else snap.today_models
    return speed_msg([m.name for m in rows], st, window, cfg)


def build_models(snap: TmSnapshot | None, now: datetime, primary: str = "today",
                 models_view: str = "share", speed_window: str = "today", cfg: dict | None = None) -> dict:
    if models_view == "speed":
        return build_models_speed(snap, now, primary, speed_window, cfg)
    now = _aware(now)
    st = tm_state(snap, now)
    total = primary == "total"
    msg: dict = {"v": 2, "type": "models", "st": st, "scope": "TOTAL" if total else "TODAY"}
    if snap is not None and st != "na":
        rows = snap.models if total else snap.today_models
        msg["m"] = [[m.name, fmt_tokens(m.tokens), m.pct] for m in rows[:MODELS_WIRE_MAX]]
    return fit(msg)


def heat_window(today, weeks: int):
    """整周窗口（一周从周日开始）：最近 `weeks` 周，起点是最早那周的周日，终点是今天。返回 (start, 天数)。"""
    start = today - timedelta(days=(today.weekday() + 1) % 7 + 7 * (weeks - 1))   # weekday(): 周一 = 0，周日 = 6
    return start, (today - start).days + 1


def build_heat(snap: TmSnapshot | None, now: datetime, rows: int = 7, weeks: int = 15, calendar: bool = False) -> dict:
    """calendar=True：加 view:"cal"，板子把 ACTIVITY 块画成当月日历（标题 CALENDAR）。"""
    now = _aware(now)
    end = now.date()
    start, days = heat_window(end, weeks)
    st = tm_state(snap, now)
    msg: dict = {"v": 2, "type": "heat", "st": st, "start": start.isoformat(), "end": end.isoformat(),
                 "rows": rows if rows in HEAT_ROWS else 7}
    if calendar:
        msg["view"] = "cal"
    if snap is None or st == "na":
        return msg
    vals: list[int | None] = []
    for i in range(days):
        day = (start + timedelta(days=i)).isoformat()
        if day in snap.daily:
            vals.append(snap.daily[day])
        elif snap.daily_known_from is not None and day >= snap.daily_known_from:
            vals.append(0)  # 所有设备都已在记录，那天没有记录 = 没用
        else:
            vals.append(None)
    known = [v for v in vals if v is not None]
    peak = max(known, default=0)
    d, t = [], []
    for v in vals:
        if v is None:
            d.append("-")
            t.append("-")
        elif v <= 0:
            d.append("0")
            t.append(B64[0])
        else:
            d.append(HEAT_DIGITS[min(HEAT_LEVELS, -(-v * HEAT_LEVELS // HEAT_FULL))])  # ceil(v/1B*12)，封顶 12；整数运算避免浮点边界
            t.append(B64[min(63, math.floor(v * 63 / peak + 0.5))])
    msg.update(d="".join(d), t="".join(t))
    if known:
        msg["peak"] = fmt_tokens(peak)
    msg["active"] = sum(1 for v in vals if v)
    return fit(msg)


def build_mouse(reading, now: datetime) -> dict:
    """reading 为 None（鼠标模块不可用）-> st:"na"。字段见 mouse_rapoo.MouseReading。"""
    now = _aware(now)
    msg: dict = {"v": 2, "type": "mouse", "st": mouse_state(reading, now)}
    if reading is None:
        return msg
    pct = getattr(reading, "pct", None)
    if msg["st"] != "na":
        msg["pct"] = None if pct is None else max(0, min(100, int(pct)))
        chg = getattr(reading, "charging", None)
        if chg is not None:
            msg["chg"] = bool(chg)
        at = getattr(reading, "observed_at", None)
        if at is not None:
            msg["at"] = _hhmm(datetime.fromtimestamp(at, now.tzinfo), now)
    return fit(msg)


def build(kind: str, snap: TmSnapshot | None, reading, now: datetime,
          primary: str = "today", heat_rows: int = 7, heat_weeks: int = 10, calendar: bool = False,
          refresh_min: int = 3, quota_providers: list[str] | tuple[str, ...] | None = None,
          models_view: str = "share", speed_window: str = "today", cfg: dict | None = None) -> dict:
    if kind == "mouse":
        return build_mouse(reading, now)
    if kind == "heat":
        return build_heat(snap, now, heat_rows, heat_weeks, calendar)
    if kind == "quota":
        return build_quota(snap, now, quota_providers)
    if kind == "dash":
        return build_dash(snap, now, primary, refresh_min)
    return build_models(snap, now, primary, models_view, speed_window, cfg)


def build_all(snap: TmSnapshot | None, reading, now: datetime,
              primary: str = "today", heat_rows: int = 7, heat_weeks: int = 10,
              calendar: bool = False, refresh_min: int = 3,
              quota_providers: list[str] | tuple[str, ...] | None = None,
              models_view: str = "share", speed_window: str = "today", cfg: dict | None = None) -> dict[str, dict]:
    """五条消息，顺序 dash / mouse / quota / models / heat。models_view="speed" 时 models 是各模型生成速率（cfg 供 tokscale 设置）。"""
    return {kind: build(kind, snap, reading, now, primary, heat_rows, heat_weeks, calendar, refresh_min,
                        quota_providers, models_view, speed_window, cfg)
            for kind in KINDS}
