#!/usr/bin/env python3
"""上位机窗口的纯函数、摘要格式化、离线预览渲染、日志与主题辅助（不依赖 tkinter 窗口实例）。"""
from __future__ import annotations

import logging
import queue
import re
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import dashboard_v2
import discovery
import epaper_host as host
import studio_tab
import tm_source
import todo_page
import weather

log = logging.getLogger("epaper_host.gui")

LOG_LOGGERS = ("epaper_host", "mouse_rapoo")     # tm_source / weather / todo 的日志器是 epaper_host 的子日志器
LOG_FILE = Path.home() / "AppData" / "Local" / "epaper-sidescreen" / "gui.log"
LOG_MAX_LINES = 500
PREVIEW_TIMEOUT_S = 10.0    # 渲染一屏通常 < 0.2 秒

LABELS_CN = {"TODAY": "今日", "TOTAL": "累计"}
PRIMARY_CN = {"today": "今日", "total": "累计"}
MODELS_VIEW_CN = {"share": "占比", "speed": "生成速率"}
SPEED_WINDOW_CN = {"today": "今日", "week": "近 7 天", "month": "本月", "all": "全部"}
SPEED_SCOPE_CN = {"TODAY": "今日", "7D": "近 7 天", "MONTH": "本月", "ALL": "全部"}   # models 消息速率视图的 scope
KIND_CN = {"dash": "Token", "mouse": "鼠标", "quota": "额度", "models": "模型", "heat": "活动"}
LOCAL_FIELDS = (("cpu", "CPU", "%"), ("mem", "内存", "%"), ("disk", "磁盘", "%"), ("gpu", "GPU", "%"),
                ("gpu_temp", "GPU 温度", "°C"))
TODO_SHOW = 5          # 数据明细里最多列几条未完成待办

STATE_STYLE = {   # state -> (圆点颜色, 默认文字)
    "idle": ("#888888", "未连接"),
    "connecting": ("#d98c00", "连接中…"),
    "v2": ("#1a9a3c", "已连接 v2"),
    "v1": ("#d98c00", "已连接 v1（不支持）"),
    "error": ("#cc2222", "错误"),
}
BEZEL = "#3c3f44"          # 预览外框（像屏幕的边框；墨水屏本身就是这个纸色，明暗主题下都不变）
PAPER_RGB = (246, 245, 240)  # 与 studio_canvas.PAPER_RGB_DEFAULT 一致：画布工坊的米色纸底
PAPER = "#f6f5f0"          # 墨水屏的纸色（所有页面预览统一用画布的米色）
PAPER_TEXT = "#555555"     # 纸色底上的说明文字
_PAPER_LUTS = tuple(tuple(paper if i == 255 else i for i in range(256)) for paper in PAPER_RGB)
SOURCE_FW_VERSION = "1.9.0"  # 当前源码对应的固件基线版本（1.9.0：auto_img 页，仪表盘由电脑渲染整图；之前：32KB 画布 + 天气页）
FW_OUTDATED_WARN = "板载固件版本落后于当前源码，建议点击「升级固件…」；升级后仪表盘改由电脑渲染，以后改显示不用再刷固件"
WX_PREVIEW_NO_CITY = "没有设置城市\n到「设置」标签的天气一栏搜索并选一个城市，这里就能预览天气页。"


def refresh_label(minutes: int) -> str:
    return f"每 {minutes} 分钟" + ("（最快）" if minutes == dashboard_v2.REFRESH_MINUTES[0] else "")


def refresh_minutes(label: str) -> int | None:
    return next((m for m in dashboard_v2.REFRESH_MINUTES if refresh_label(m) == label), None)


# ---------------------------------------------------------------------------
# 1. 配置保存
# ---------------------------------------------------------------------------
default_config_path = host.default_config_path   # 脚本（或打包后的 exe）旁的 config.json，和 load_config(None) 同一个位置
SECRET_KEYS = host.SECRET_KEYS
save_config = host.save_config


# ---------------------------------------------------------------------------
# 2. 数据摘要（只从消息 dict 推导，不重读文件）
# ---------------------------------------------------------------------------
def _hhmm_ts(ts: datetime | None = None) -> str:
    return (ts or datetime.now()).strftime("%H:%M:%S")


def _provider_line(p: dict) -> str:
    head = p.get("n", "?") + (f" ({p['plan']})" if p.get("plan") else "")
    parts = []
    if p.get("i"):
        bars = " / ".join(
            f"{it.get('l', '?')} " + ("--" if it.get("left") is None else f"{it['left']}%") for it in p["i"])
        parts.append(bars)
    if p.get("bal"):
        parts.append(f"余额 {p['bal']}")
    for t in p.get("txt") or []:
        parts.append(t.get("s", "") + (" !" if t.get("w") else ""))
    st = p.get("st")
    if st in ("stale", "na"):
        parts.append("[数据偏旧]" if st == "stale" else "[无数据]")
    return head + "    " + "    ".join(parts) if parts else head


def _is_speed_models(models: dict | None) -> bool:
    """models 消息是速率视图：带 view:"speed"，或行的第三项都是 -1（占比位置的占位值）。"""
    if not models:
        return False
    if models.get("view") == "speed":
        return True
    rows = models.get("m") or []
    return bool(rows) and all(len(r) >= 3 and r[2] == -1 for r in rows)


def _hhmmss(t) -> str:
    return t.strftime("%H:%M:%S") if hasattr(t, "strftime") else str(t)


def _model_lines(models: dict | None) -> list[str]:
    speed = _is_speed_models(models)
    scope = str(models.get("scope") or "") if models else ""
    if speed:
        head = "【模型】（生成速率" + (f" · {SPEED_SCOPE_CN.get(scope, scope)}" if scope else "") + "）"
    else:
        head = "【模型】" + (f"（{PRIMARY_CN.get(scope.lower(), scope)}）" if scope else "")
    lines = [head]
    if models is None:
        lines.append("  （尚未推送）")
    elif not models.get("m"):
        lines.append("  无数据")
    elif speed:
        for name, val, _pct in models["m"]:
            v = "—" if val in (None, "", "--") else f"{val} tok/s"
            lines.append(f"  {name}    {v}")
    else:
        lines.extend(f"  {name}    {tok}    {pct}%" for name, tok, pct in models["m"])
    return lines


def _speed_lines(models: dict | None, speeds: dict | None) -> list[str]:
    """各模型平均速率（今日 / 近 7 天 / 本月 / 全部四列，按占比行的顺序）+ tokscale 统计状态。"""
    if not speeds:
        return []
    rows_by_w = speeds.get("rows") or {}
    status = speeds.get("status") or {}
    try:
        import model_speed
        match = getattr(model_speed, "match_speed", None)
        fmt = getattr(model_speed, "fmt_tps", None)
    except Exception:  # noqa: BLE001
        match = fmt = None

    def one(rows, name):
        if match is not None:
            v = match(rows, name)
        else:
            v = next((r.get("tps") for r in rows if r.get("model") == name), None)
        if v is None:
            return "—"
        return fmt(v) if fmt is not None else f"{v:.0f}"

    names = [m[0] for m in (models or {}).get("m") or []]
    if not names:    # 没有占比行：用速率记录里出现过的模型（今日优先）
        seen: list[str] = []
        for w in SPEED_WINDOW_CN:
            for r in rows_by_w.get(w) or []:
                if r.get("model") not in seen:
                    seen.append(r.get("model"))
        names = seen
    lines = ["【各模型平均速率】（tok/s）"]
    if not names:
        lines.append("  无数据")
    for name in names:
        cols = " · ".join(f"{cn} {one(rows_by_w.get(w) or [], name)}" for w, cn in SPEED_WINDOW_CN.items())
        lines.append(f"  {name}    {cols}")
    if not status.get("available", True):
        lines.append("  tokscale 未安装，没有速率数据")
    elif status.get("error"):
        lines.append(f"  tokscale 统计出错：{status['error']}")
    elif status.get("updated") is not None:
        lines.append(f"  tokscale 上次统计 {_hhmmss(status['updated'])}" + ("（正在统计…）" if status.get("busy") else ""))
    elif status.get("busy"):
        lines.append("  tokscale 正在统计…")
    else:
        lines.append("  tokscale 还没有统计过")
    return lines


def _weather_lines(wx: dict | None) -> list[str]:
    lines = ["【天气】"]
    if not wx:
        lines.append("  （未设置城市或还没有天气数据）")
        return lines
    try:
        import studio_data
        desc = studio_data.weather_desc_cn(int(wx.get("code") or 0))
    except Exception:  # noqa: BLE001
        desc = ""
    temp = wx.get("temp")
    cur = [str(wx.get("place") or "")]
    if desc:
        cur.append(desc)
    if temp is not None:
        t = f"{temp}°C"
        if wx.get("feels_like") is not None:
            t += f"（体感 {wx['feels_like']}°C）"
        cur.append(t)
    lines.append("  当前  " + "  ".join(x for x in cur if x))
    more = []
    if wx.get("humidity") is not None:
        more.append(f"湿度 {wx['humidity']}%")
    if wx.get("wind") is not None:
        more.append(f"风 {wx['wind']} km/h")
    if wx.get("uv_index") is not None:
        more.append(f"紫外线 {wx['uv_index']:.0f}")
    if more:
        lines.append("  " + " · ".join(more))
    day = (wx.get("daily") or [None])[0]
    if day:
        bits = []
        if day.get("tmin") is not None and day.get("tmax") is not None:
            bits.append(f"{day['tmin']}~{day['tmax']}°C")
        if day.get("pop") is not None:
            bits.append(f"降水概率 {day['pop']}%")
        if day.get("sunrise") and day.get("sunset"):
            bits.append(f"日出 {str(day['sunrise'])[-5:]} 日落 {str(day['sunset'])[-5:]}")
        if bits:
            lines.append("  今日  " + " · ".join(bits))
    return lines


def _todo_lines(items: list[dict] | None) -> list[str]:
    lines = ["【待办】"]
    if not items:
        lines.append("  （没有待办）")
        return lines
    open_items = [i for i in items if not i.get("done")]
    lines.append(f"  共 {len(items)} 条，未完成 {len(open_items)} 条")
    for it in open_items[:TODO_SHOW]:
        lines.append("  ○ " + ("！" if it.get("important") else "") + str(it.get("text", "")))
    if len(open_items) > TODO_SHOW:
        lines.append(f"  … 还有 {len(open_items) - TODO_SHOW} 条未完成")
    return lines


def _local_lines(local: dict | None) -> list[str]:
    if not local:
        return []
    bits = []
    for key, label, unit in LOCAL_FIELDS:
        if local.get(key) is not None:
            bits.append(f"{label} {local[key]}{unit}")
    if local.get("net_up") is not None or local.get("net_down") is not None:
        bits.append(f"网络 ↑{local.get('net_up', '--')} ↓{local.get('net_down', '--')}")
    lines = ["【本机状态】"]
    lines.append("  " + (" · ".join(bits) if bits else "无读数"))
    if local.get("time"):
        lines.append(f"  读数时间 {local['time']}")
    return lines


def _push_lines(msgs: dict, times: dict | None) -> list[str]:
    lines = ["【推送记录】"]
    for kind in dashboard_v2.KINDS:
        t = (times or {}).get(kind)
        lines.append(f"  {KIND_CN.get(kind, kind)}    " + (f"上次推送 {_hhmmss(t)}" if t else "尚未推送"))
    return lines


def _board_lines(b: dict | None) -> list[str]:
    if not b:
        return []
    lines = ["【板子】"]
    fw = b.get("fw")
    src = b.get("fw_source")
    if fw:
        lines.append(f"  固件 {fw}" + (f"（当前源码 {src}" + ("，板上的偏旧）" if b.get("fw_outdated") else "）") if src else ""))
    else:
        lines.append("  固件 —" + (f"（当前源码 {src}）" if src else ""))
    link = b.get("link")
    if link and link[0]:
        kind = {"tcp": "Wi-Fi", "serial": "USB 串口"}.get(link[0], str(link[0]))
        lines.append(f"  连接 {kind}" + (f" · {b['addr']}" if b.get("addr") else "") + (f" · 协议 {link[1]}" if link[1] else ""))
    else:
        lines.append("  连接 未连接")
    if b.get("wifi"):
        lines.append(f"  Wi-Fi {b['wifi']}")
    if b.get("screen"):
        lines.append("  " + str(b["screen"]))
    if b.get("refresh_count") is not None:
        lines.append(f"  本次连接屏幕已刷新 {b['refresh_count']} 次")
    return lines


def format_summary(msgs: dict[str, dict], extras: dict | None = None) -> list[str]:
    """把最近发送的几条消息整理成若干行可读文字。缺的消息显示「尚未推送」。

    extras（可选，gui 传入，全部来自 gui 已有的状态，不联网）补全其余分区：
      speeds {rows: {窗口: [速率行]}, status: model_speed 状态}、weather（富天气字典）、todos、local（本机状态，
      也可以放在 msgs["local"]）、msg_times {消息类型: 上次推送时间}、board（板子信息）。没给就不显示对应分区。"""
    lines: list[str] = []
    extras = extras or {}

    dash = msgs.get("dash")
    lines.append("【Token】")
    if dash is None:
        lines.append("  （尚未推送）")
    elif "main" not in dash:
        lines.append("  无数据（Token Monitor 文件不可读或已过期）")
    else:
        main, alt = dash["main"], dash.get("alt") or {}
        lines.append(f"  {LABELS_CN.get(main.get('l'), main.get('l'))}（主）  "
                     f"{main.get('tok', '--')} tokens  {main.get('cost', '')}".rstrip())
        if alt:
            lines.append(f"  {LABELS_CN.get(alt.get('l'), alt.get('l'))}（副）  {alt.get('tok', '--')} tokens")
        note = "（数据偏旧）" if dash.get("st") == "stale" else ""
        if dash.get("time"):
            lines.append(f"  数据更新于 {dash['time']}{note}")

    mouse = msgs.get("mouse")
    lines.append("【鼠标】")
    if mouse is None:
        lines.append("  （尚未推送）")
    elif mouse.get("st") == "off":
        lines.append("  鼠标已关机或休眠")
    elif mouse.get("st") == "na":
        lines.append("  无读数")
    else:
        pct = mouse.get("pct")
        bits = ["电量 " + ("--" if pct is None else f"{pct}%")]
        if mouse.get("chg"):
            bits.append("充电中")
        if mouse.get("at"):
            bits.append(f"读数 {mouse['at']}")
        if mouse.get("st") == "stale":
            bits.append("偏旧")
        lines.append("  " + " · ".join(bits))

    quota = msgs.get("quota")
    lines.append("【额度】")
    if quota is None:
        lines.append("  （尚未推送）")
    elif not quota.get("p"):
        lines.append("  无数据")
    else:
        lines.extend("  " + _provider_line(p) for p in quota["p"])

    models = msgs.get("models")
    lines.extend(_model_lines(models))
    lines.extend(_speed_lines(models, extras.get("speeds")))

    heat = msgs.get("heat")
    lines.append("【活动】")
    if heat is None:
        lines.append("  （尚未推送）")
    elif "active" not in heat:
        lines.append(f"  {heat.get('start', '?')} ~ {heat.get('end', '?')}  无数据")
    else:
        bits = [f"{heat.get('start')} ~ {heat.get('end')}", f"活跃 {heat['active']} 天"]
        if heat.get("peak"):
            bits.append(f"峰值 {heat['peak']}")
        lines.append("  " + " · ".join(bits))

    if "weather" in extras:
        lines.extend(_weather_lines(extras["weather"]))
    if "todos" in extras:
        lines.extend(_todo_lines(extras["todos"]))
    lines.extend(_local_lines(extras.get("local") or msgs.get("local") or msgs.get("pc")))
    if "msg_times" in extras:
        lines.extend(_push_lines(msgs, extras["msg_times"]))
    lines.extend(_board_lines(extras.get("board")))
    return lines


# ---------------------------------------------------------------------------
# 屏幕预览：把最近的消息喂给固件绘图代码编出的 epaper_render，拿回一张 400×300 的 PPM
# ---------------------------------------------------------------------------
RENDER_EXE = "epaper_render.exe" if sys.platform == "win32" else "epaper_render"
FIRMWARE_DIR = Path(__file__).resolve().parents[1] / "firmware"
RENDER_BUILD_CMD = "bash test/preview/build.sh"
RENDER_MISSING_TEXT = ("预览渲染器还没编译。\n在 firmware 目录运行：\n" + RENDER_BUILD_CMD +
                       "\n（需要 MSYS2 g++ 和 PlatformIO 下载的库，见 host/README.md）")
# 渲染器编进去的固件源码：这些文件比 exe 新，说明预览可能和真屏不一样了
RENDER_SOURCES = ("*.h", "dashboard_v2.cpp", "protocol.cpp", "weather_parse.cpp", "weather_page_b.cpp")


def renderer_candidates() -> list[Path]:
    """先找脚本（或打包后的 exe）旁边，再找 firmware/test/preview/build/。"""
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    return [here / RENDER_EXE, FIRMWARE_DIR / "test" / "preview" / "build" / RENDER_EXE]


def find_renderer(candidates: list[Path] | None = None) -> Path | None:
    return next((p for p in (candidates or renderer_candidates()) if p.is_file()), None)


def renderer_stale(exe: Path, src_dir: Path = FIRMWARE_DIR / "src") -> bool:
    """firmware/src 里渲染器用到的源码有比 exe 新的 -> True（该重新编译了）。读不到时当作不旧。"""
    try:
        built = exe.stat().st_mtime
        return any(p.stat().st_mtime > built for pat in RENDER_SOURCES for p in src_dir.glob(pat))
    except OSError:
        return False


def preview_input(msgs: dict[str, dict]) -> bytes:
    """按发送顺序把最近的消息编成协议行，和发给板子的字节完全一样；编不出来的（超长）跳过，pusher 也不会发它。"""
    out = []
    for kind in dashboard_v2.KINDS:
        if kind in msgs:
            try:
                out.append(host.encode(msgs[kind]))
            except (TypeError, ValueError):
                pass
    return b"".join(out)


def render_preview(cmd: list[str], data: bytes, online: bool,
                   timeout: float = PREVIEW_TIMEOUT_S) -> tuple[bytes | None, str]:
    """跑一次渲染器 -> (PPM 字节或 None, 提示)。约定见 firmware/test/preview/render.cpp：协议行从 stdin 进，
    PPM 从 stdout 出；--offline 画离线图标；退出码 3 = 图照出，但有行被固件拒收（stderr 写原因）。"""
    args = [*cmd, *([] if online else ["--offline"])]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)     # pyw 下不闪黑窗口
    try:
        r = subprocess.run(args, input=data, capture_output=True, timeout=timeout, creationflags=flags)
    except subprocess.TimeoutExpired:
        return None, f"渲染超时（超过 {timeout:g} 秒）"
    except OSError as e:
        return None, f"无法运行渲染器：{e}"
    err = r.stderr.decode("utf-8", "replace").strip()
    if r.returncode in (0, 3) and r.stdout.startswith(b"P6"):
        if r.returncode == 3:
            return r.stdout, "固件会拒收其中的消息：" + (err.splitlines()[0] if err else "原因不明")
        return r.stdout, ""
    return None, f"渲染失败（退出码 {r.returncode}）" + (f"：{err.splitlines()[0]}" if err else "")


def render_weather(cmd: list[str], body: bytes, place: str,
                   timeout: float = PREVIEW_TIMEOUT_S) -> tuple[bytes | None, str]:
    """天气页预览：Open-Meteo 响应原文从 stdin 进，渲染器用固件的解析 / 绘图代码出一张 PPM（--weather <地名>）。
    -> (PPM 字节或 None, 失败原因)。旧版渲染器不认 --weather（打印 usage、退出码 1）：提示重新编译。"""
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        r = subprocess.run([*cmd, "--weather", place], input=body, capture_output=True, timeout=timeout,
                           creationflags=flags)
    except subprocess.TimeoutExpired:
        return None, f"渲染超时（超过 {timeout:g} 秒）"
    except OSError as e:
        return None, f"无法运行渲染器：{e}"
    err = r.stderr.decode("utf-8", "replace").strip()
    if r.returncode == 0 and r.stdout.startswith(b"P6"):
        return r.stdout, ""
    if r.returncode == 1 and "usage" in err:
        return None, "渲染器太旧，不支持天气预览；请重新编译（" + RENDER_BUILD_CMD + "）"
    if r.returncode == 4:
        return None, "天气数据解析失败（Open-Meteo 的回复不完整）"
    return None, f"渲染失败（退出码 {r.returncode}）" + (f"：{err.splitlines()[0]}" if err else "")


class WeatherPreviewer:
    """后台拉 Open-Meteo（缓存约 10 分钟）+ 渲染天气页，不依赖 tkinter。request() 立刻返回，同一时间最多一个
    线程；结果以 ("wxpreview", ppm 字节或 None, 提示) 放进 events。ppm 为 None 时提示就是要显示的文字。"""

    def __init__(self, cmd: list[str] | None, events: queue.Queue, fetch=None, render_fn=render_weather,
                 clock=time.monotonic):
        self.cmd = list(cmd) if cmd else None
        self.events = events
        self._render = render_fn
        self._cache = weather.ForecastCache(fetch, clock)
        self._lock = threading.Lock()
        self._want: tuple | None = None
        self._busy = False

    def request(self, opts: dict | None, force: bool = False) -> None:
        if opts is None or opts.get("lat") is None:
            self.events.put(("wxpreview", None, WX_PREVIEW_NO_CITY))
            return
        if self.cmd is None:
            self.events.put(("wxpreview", None, RENDER_MISSING_TEXT))
            return
        with self._lock:
            self._want = (opts["lat"], opts["lon"], opts["place"], force)
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._run, daemon=True, name="wxpreview").start()

    def _run(self) -> None:
        while True:
            with self._lock:
                req, self._want = self._want, None
                if req is None:
                    self._busy = False
                    return
            lat, lon, place, force = req
            try:
                body = self._cache.get(lat, lon, force)
            except Exception as e:  # noqa: BLE001 - 网络 / 超时 / 坏地址：只显示一句话
                self.events.put(("wxpreview", None, f"拉取天气失败：{e}"))
                continue
            try:
                ppm, note = self._render(self.cmd, body, place)
            except Exception as e:  # noqa: BLE001
                ppm, note = None, f"{type(e).__name__}: {e}"
            self.events.put(("wxpreview", ppm, note))


class PreviewRenderer:
    """后台渲染，不依赖 tkinter。submit() 只记下最新一份输入；同一时间最多一个渲染进程，跑完发现又有
    新输入就再跑一次（中间的旧输入直接丢掉）。和上一次相同的输入不重复渲染。
    结果以 ("preview", ppm 字节或 None, 提示) 放进 events。"""

    def __init__(self, cmd: list[str], events: queue.Queue, render_fn=render_preview):
        self.cmd = list(cmd)
        self.events = events
        self._render = render_fn
        self._lock = threading.Lock()
        self._want: tuple | None = None
        self._last: tuple | None = None
        self._busy = False

    def submit(self, data: bytes, online: bool) -> bool:
        """返回 False = 和上一次一样，没有安排渲染。"""
        req = (data, online)
        with self._lock:
            if req == self._last and self._want is None:
                return False
            self._want = req
            if self._busy:
                return True
            self._busy = True
        threading.Thread(target=self._run, daemon=True, name="preview").start()
        return True

    def _run(self) -> None:
        while True:
            with self._lock:
                req, self._want = self._want, None
                if req is None:
                    self._busy = False
                    return
                self._last = req
            try:
                ppm, note = self._render(self.cmd, *req)
            except Exception as e:  # noqa: BLE001 - 预览坏了不能拖垮窗口
                ppm, note = None, f"{type(e).__name__}: {e}"
            if ppm is None:
                with self._lock:
                    self._last = None          # 失败了，同样的输入下次还可以再试
            self.events.put(("preview", ppm, note))


# ---------------------------------------------------------------------------
# WiFi 辅助（纯函数）
# ---------------------------------------------------------------------------
WIFI_ST_CN = {"off": "未配置", "connecting": "连接中", "failed": "连接失败（密码错或找不到网络）"}
CMD_ERR_CN = {
    "timeout": "板子没有回应（超时）",
    "usb_only": "板子当前固件仅支持 USB 串口配网（升级到新版固件后支持无线配网）",
    "ota_token": "配对码不对：用 USB 线连一次上位机，会自动重新配对",
    "disconnected": "连接已断开",
    "not_connected": "没有连接到板子",
    "stopped": "已断开连接",
}
PASS_MAX_BYTES, SSID_MAX_BYTES = 63, 32


def format_wifi_status(st: dict | None) -> str:
    """`WIFI status` 的 dict -> 一句中文：已连接 Home-2.4G · 192.168.1.50 / 未配置 / 连接中 / 连接失败。"""
    if not st:
        return "未知"
    state = st.get("st")
    ssid = st.get("ssid") or ""
    if state == "connected":
        return " · ".join(["已连接" + (f" {ssid}" if ssid else ""), *([st["ip"]] if st.get("ip") else [])])
    if state == "connecting":
        return "连接中" + (f" {ssid}" if ssid else "")
    if state == "failed":
        return "连接失败" + (f" {ssid}" if ssid else "") + "（密码错或找不到网络）"
    return WIFI_ST_CN.get(state, str(state))


def format_screen(connected: bool, fault: str | None, last_refresh: datetime | None) -> tuple[str, bool]:
    """屏幕状态那一行 -> (文字, 是否故障)。刷新记录来自板子的 DIAG 行（固件 1.3.1 起 WiFi 上也有）。"""
    if not connected:
        return "屏幕：—", False
    if fault:
        return "屏幕：驱动故障，已停止刷新 —— 请按板子上的 EN（RST）复位键", True
    if last_refresh is not None:
        return "屏幕：上次刷新完成 " + _hhmm_ts(last_refresh), False
    return "屏幕：还没收到刷新记录（每次刷新至少间隔 3 分钟）", False


def cmd_error_text(err: str) -> str:
    return CMD_ERR_CN.get(err, f"板子返回错误：{err}")


OTA_ERR_CN = {
    "ota_token": "配对码不对：用 USB 线连一次上位机，会自动重新配对",
    "no_token": "还没和板子配对：用 USB 线连一次上位机，会自动配对",
    "ota_too_big": "固件太大",
    "too_big": "固件太大",
    "ota_md5": "校验失败，没有写入，板子仍是旧固件",
    "ota_timeout": "传输中断，板子仍是旧固件",
    "disconnected": "传输中断，板子仍是旧固件",
    "timeout": "板子没有回应（超时），重连后看日志里的固件版本",
    "bad_image": "这不是 ESP32 固件文件",
    "unreadable": "读不了这个文件",
    "tcp_only": "只能在 Wi-Fi 连接下升级",
    "not_connected": "没有连接到板子",
    "stopped": "已断开连接，升级没有进行",
}


def ota_error_text(err: str) -> str:
    return "升级失败：" + OTA_ERR_CN.get(err, f"板子返回错误 {err}，板子仍是旧固件")


PAGE_CN = dict(todo_page.PAGES)
OLD_FW_TEXT = "板子固件太旧，还不支持这个功能（升级到 1.6.0 以上）"


def page_error_text(err: str, *, studio_size: int | None = None) -> str:
    """推送页面 / 待办 / 画布失败时的一句话。旧固件回 unknown_type：只提示，不重试。"""
    if todo_page.is_unsupported(err):
        return OLD_FW_TEXT
    if "too_big" in err:
        if studio_size is not None:
            if studio_size > studio_tab.MAX_COMPRESSED:
                return "画布内容压缩后超出固件 32 KB 上限：请精简画面或提高对比度"
            return "画布压缩体积超过 12 KB（旧固件上限）：请通过 Wi-Fi「升级固件…」刷入新版 32 KB 固件后再推送"
        return "待办内容太多，压缩后板子装不下：删掉几条或缩短文字"
    return cmd_error_text(err)


def fit_preview_size(avail_w: int, avail_h: int, min_w: int = 400, min_h: int = 300) -> tuple[int, int]:
    """在可用宽高内计算最大的 4:3 预览尺寸（不小于 min_w×min_h）。"""
    w = max(min_w, int(avail_w))
    h = max(min_h, int(avail_h))
    if w * 3 <= h * 4:
        tw = w
        th = max(min_h, (tw * 3) // 4)
    else:
        th = h
        tw = max(min_w, (th * 4) // 3)
    return tw, th


def tint_preview_paper(pil_img):
    """把固件预览里的纯白纸色换成画布工坊同款米色；白字/白块本来就是露出的纸色，一起换。"""
    from PIL import Image
    if pil_img.mode != "RGB":
        pil_img = pil_img.convert("RGB")
    r, g, b = pil_img.split()
    return Image.merge("RGB", (r.point(_PAPER_LUTS[0]), g.point(_PAPER_LUTS[1]), b.point(_PAPER_LUTS[2])))


def scale_preview_image(pil_img, tw: int, th: int):
    """整数倍走 NEAREST 保持像素锐利；非整数倍先整数倍 NEAREST 放大再用 BOX 均匀降采样，杜绝 1px 字距扭曲。"""
    from PIL import Image
    tw, th = max(1, int(tw)), max(1, int(th))
    pw, ph = pil_img.size
    if (pw, ph) == (tw, th):
        return pil_img
    if tw >= pw and th >= ph and (tw % pw == 0) and (th % ph == 0):
        return pil_img.resize((tw, th), Image.Resampling.NEAREST)
    up = max(2, int((max(tw / float(pw), th / float(ph)) + 0.999999)))
    hi = pil_img.resize((pw * up, ph * up), Image.Resampling.NEAREST)
    return hi.resize((tw, th), Image.Resampling.BOX)


def todo_row(it: dict) -> tuple[str, str, str]:
    return ("☑" if it["done"] else "☐", "★" if it["important"] else "", it["text"])


def quota_provider_brief(p: tm_source.QuotaProvider) -> str:
    """QuotaProvider -> 一小段摘要，供「额度」标签页列表辨认。"""
    if not p.ok:
        return "无读数"
    parts: list[str] = []
    if p.plan:
        parts.append(p.plan)
    if p.items:
        parts.append(" / ".join(f"{it.l} {'--' if it.left is None else f'{it.left}%'}" for it in p.items))
    elif p.bal:
        parts.append(p.bal)
    if p.txt:
        parts.append(" ".join(f"{t.name} {t.value}" if t.value is not None else t.name for t in p.txt))
    return " · ".join(parts) if parts else "已配置"


def signal_text(rssi) -> str:
    if not isinstance(rssi, (int, float)) or isinstance(rssi, bool):
        return "--"
    return f"{int(rssi)} dBm（{'强' if rssi >= -60 else '中' if rssi >= -75 else '弱'}）"


def wifi_url(addr: str) -> str:
    """'192.168.1.50' -> 'tcp://192.168.1.50'（已带 tcp:// 的原样返回）。"""
    addr = addr.strip()
    return addr if host.is_tcp_port(addr) else f"tcp://{addr}"


def board_addr(board: dict) -> str:
    """发现到的板子 -> 地址串：默认端口只写 IP，其他端口写 ip:port。"""
    return board["ip"] if board["port"] == discovery.DEFAULT_TCP_PORT else f"{board['ip']}:{board['port']}"


def board_label(board: dict) -> str:
    """下拉框里显示的文字：name (id) ip，占用中的加后缀。"""
    return f"{board['name']} ({board['id']}) {board_addr(board)}" + ("  [占用]" if board.get("busy") else "")


def addr_for_display(addr: str) -> str:
    """配置里存的地址去掉 tcp:// 前缀，下拉框里好看。"""
    addr = (addr or "").strip()
    return addr.split("://", 1)[1] if host.is_tcp_port(addr) else addr


def parse_fw_version(ver: str | None) -> tuple[int, ...] | None:
    """解析 '1.7.1' / 'v1.8.0-rc1' 为可比较的整数元组；解析失败返回 None。"""
    if not ver:
        return None
    s = str(ver).strip().lstrip("vV")
    parts = []
    for seg in s.split(".")[:3]:
        digits = "".join(ch for ch in seg if ch.isdigit())
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def fw_outdated(ver: str | None, source_ver: str = SOURCE_FW_VERSION) -> bool:
    cur = parse_fw_version(ver)
    ref = parse_fw_version(source_ver)
    return cur is not None and ref is not None and cur < ref


# ---------------------------------------------------------------------------
# 日志：logging.Handler -> 队列（线程安全），由窗口 after() 轮询取走
# ---------------------------------------------------------------------------
class QueueLogHandler(logging.Handler):
    """把日志记录格式化成 (levelno, 文本) 放进队列；任意线程都可以调用。"""

    def __init__(self, q: queue.Queue | None = None):
        super().__init__(logging.INFO)
        self.queue: queue.Queue = q or queue.Queue()
        self.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.queue.put_nowait((record.levelno, self.format(record)))
        except Exception:  # noqa: BLE001 - 日志不能拖垮程序
            self.handleError(record)

    def drain(self, limit: int = 200) -> list[tuple[int, str]]:
        out = []
        while len(out) < limit:
            try:
                out.append(self.queue.get_nowait())
            except queue.Empty:
                break
        return out


def attach_log_handler(handler: logging.Handler, names=LOG_LOGGERS) -> None:
    for name in names:
        lg = logging.getLogger(name)
        lg.addHandler(handler)
        if lg.level == logging.NOTSET or lg.level > logging.INFO:
            lg.setLevel(logging.INFO)


def setup_file_log(path: Path = LOG_FILE) -> None:
    """pythonw 没有控制台：日志、没接住的异常和硬崩溃都写进一个小文件（满 256 KB 轮换一次），出问题时能查。"""
    import faulthandler
    import logging.handlers
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(path, maxBytes=256 * 1024, backupCount=1, encoding="utf-8")
    except OSError:
        return
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    attach_log_handler(handler)
    sys.excepthook = lambda t, e, tb: log.critical("未处理的异常", exc_info=(t, e, tb))
    threading.excepthook = lambda a: log.critical("线程 %s 未处理的异常", a.thread and a.thread.name,
                                                  exc_info=(a.exc_type, a.exc_value, a.exc_traceback))
    try:
        faulthandler.enable(handler.stream)
    except (AttributeError, ValueError, OSError):
        pass


def detach_log_handler(handler: logging.Handler, names=LOG_LOGGERS) -> None:
    for name in names:
        logging.getLogger(name).removeHandler(handler)


# ---------------------------------------------------------------------------
# 主题 / 窗口工具
# ---------------------------------------------------------------------------
def system_dark() -> bool:
    """Windows 的「应用」明暗模式（AppsUseLightTheme = 0 为深色）；读不到当浅色。"""
    if sys.platform != "win32":
        return False
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as k:
            return winreg.QueryValueEx(k, "AppsUseLightTheme")[0] == 0
    except OSError:
        return False


def enable_dpi_awareness() -> None:
    """每显示器 DPI 感知（2）。必须在创建 Tk 之前调用；失败（非 Windows / 旧系统）就算了。"""
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:  # noqa: BLE001
        pass


def apply_tk_scaling(root) -> None:
    """Tk 的缩放（像素 / 磅）跟着系统 DPI 走。"""
    try:
        root.tk.call("tk", "scaling", root.winfo_fpixels("1i") / 72.0)
    except Exception:  # noqa: BLE001
        pass


def mix_color(root, c1: str, c2: str, t: float) -> str:
    """c1 和 c2 按 t（0..1，越大越接近 c2）混色 -> #rrggbb。"""
    r1, g1, b1 = root.winfo_rgb(c1)
    r2, g2, b2 = root.winfo_rgb(c2)
    return "#%02x%02x%02x" % tuple(int((a * (1 - t) + b * t) / 257) for a, b in ((r1, r2), (g1, g2), (b1, b2)))


def _sv_color(root, theme: str, key: str) -> str:
    """sv-ttk 的主题色表里取一项（它的 TFrame 底色画在位图里，style.lookup 查不到）。"""
    try:
        return str(root.tk.call("set", f"ttk::theme::sv_{theme}::colors({key})"))
    except Exception:  # noqa: BLE001
        return ""


def theme_colors(root, style, theme: str) -> dict:
    """从当前主题里取底色 / 字色 / 输入框底色，再派生次要文字和边框色；告警 / 错误色按明暗各一套。
    theme = "light" / "dark"（sv-ttk）或 ""（原生主题）。"""
    dark = theme == "dark"
    bg = (_sv_color(root, theme, "-bg") if theme else "") or style.lookup("TFrame", "background") \
        or root.cget("background")
    fg = (_sv_color(root, theme, "-fg") if theme else "") or style.lookup("TLabel", "foreground") \
        or ("white" if dark else "black")
    try:
        root.winfo_rgb(bg), root.winfo_rgb(fg)
    except Exception:  # noqa: BLE001 - 主题给了认不出的颜色名
        bg, fg = ("#1c1c1c", "#fafafa") if dark else ("#f0f0f0", "#000000")
    field = bg if theme else (style.lookup("TEntry", "fieldbackground") or "white")
    return {"bg": bg, "fg": fg, "field": field,
            "sel": mix_color(root, "#4cc2ff" if dark else "#0078d4", field, 0.80 if dark else 0.85),
            "muted": mix_color(root, fg, bg, 0.4), "border": mix_color(root, fg, bg, 0.75),
            "warn": "#e0a040" if dark else "#b36b00", "err": "#ff6b6b" if dark else "#cc2222"}


def center_over(top, parent) -> None:
    """把 top 摆在 parent 正中（parent 藏起来或没有位置时摆在屏幕中央）。"""
    top.update_idletasks()
    w, h = top.winfo_reqwidth(), top.winfo_reqheight()
    if parent.winfo_viewable():
        x = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    else:
        x, y = (top.winfo_screenwidth() - w) // 2, (top.winfo_screenheight() - h) // 3
    top.geometry(f"+{max(0, x)}+{max(0, y)}")


def list_serial_ports() -> list:
    """pyserial 的端口对象列表（device / description / vid / pid ...）；只枚举，不打开任何串口。"""
    if host.list_ports is None:
        return []
    return list(host.list_ports.comports())


def current_pc_wifi_ssid(run_fn=subprocess.run) -> str:
    """读取本机当前已连接的 Wi-Fi 名称（SSID）；绝不读取或接触任何密码。非 Windows 或未连 Wi-Fi 返回空串。"""
    if sys.platform != "win32" and run_fn is subprocess.run:
        return ""
    kwargs = {"capture_output": True, "timeout": 2.0}
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        res = run_fn(["netsh", "wlan", "show", "interfaces"], **kwargs)
    except (OSError, subprocess.SubprocessError):
        return ""
    if getattr(res, "returncode", 1) != 0:
        return ""
    raw = getattr(res, "stdout", b"") or b""
    if isinstance(raw, str):
        text = raw
    else:
        for enc in ("utf-8", "gbk", "mbcs"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        else:
            text = raw.decode("utf-8", errors="replace")
    state_ok = False
    ssid = ""
    for line in text.splitlines():
        s = line.strip()
        m_state = re.match(r"^(?:State|状态)\s*[:：]\s*(.+)$", s, re.IGNORECASE)
        if m_state:
            val = m_state.group(1).strip().lower()
            state_ok = ("connected" in val and "disconnected" not in val) or ("已连接" in val)
            continue
        m_ssid = re.match(r"^SSID\s*[:：]\s*(.*)$", s)
        if m_ssid and not s.upper().startswith("BSSID"):
            cand = m_ssid.group(1).strip()
            if cand:
                ssid = cand
    return ssid if (state_ok or ssid) else ""
