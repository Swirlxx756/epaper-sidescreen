#!/usr/bin/env python3
"""上位机后端纯函数：预览渲染、日志、连接状态与系统辅助（无界面依赖）。

原 gui_helpers.py；Tk 界面删除后移到 core，Qt 与测试共用。"""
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
import todo_page
import ui_tokens
import weather

log = logging.getLogger("epaper_host.gui")

LOG_LOGGERS = ("epaper_host", "mouse_rapoo")     # tm_source / weather / todo 的日志器是 epaper_host 的子日志器
LOG_FILE = Path.home() / "AppData" / "Local" / "epaper-sidescreen" / "gui.log"
PREVIEW_TIMEOUT_S = 10.0    # 渲染一屏通常 < 0.2 秒
SCAN_TIMEOUT_S = 10.0       # 板子扫描 Wi-Fi 约 2–4 秒

PRIMARY_CN = {"today": "今日", "total": "累计"}
MODELS_VIEW_CN = {"share": "占比", "speed": "生成速率"}

STATE_STYLE = {   # state -> (圆点颜色（浅色 token；界面按主题用 state_color()）, 默认文字)
    "idle": ("#8a847a", "未连接"),            # ink-3
    "connecting": ("#8a540b", "连接中…"),     # ochre
    "v2": ("#346b40", "已连接 v2"),           # moss
    "v1": ("#8a540b", "已连接 v1（不支持）"),  # ochre
    "error": ("#b8321f", "错误"),             # vermilion
}
STATE_TOKEN = {"idle": "ink_3", "connecting": "ochre", "v2": "moss", "v1": "ochre", "error": "vermilion"}
_PAPER_RGB = tuple(int(ui_tokens.TOKENS["paper"][0][i:i + 2], 16) for i in (1, 3, 5))
_PAPER_LUTS = tuple(tuple(paper if i == 255 else i for i in range(256)) for paper in _PAPER_RGB)
SOURCE_FW_VERSION = "1.9.0"  # 当前源码对应的固件基线版本（1.9.0：auto_img 页，仪表盘由电脑渲染整图；之前：32KB 画布 + 天气页）
FW_OUTDATED_WARN = "板载固件版本落后于当前源码，建议点击「升级固件…」；升级后仪表盘改由电脑渲染，以后改显示不用再刷固件"
WX_PREVIEW_NO_CITY = "没有设置城市 · 在天气里选一个城市"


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


def _hhmm_ts(ts: datetime | None = None) -> str:
    return (ts or datetime.now()).strftime("%H:%M:%S")


# ---------------------------------------------------------------------------
# 屏幕预览：把最近的消息喂给固件绘图代码编出的 epaper_render，拿回一张 400×300 的 PPM
# ---------------------------------------------------------------------------
RENDER_EXE = "epaper_render.exe" if sys.platform == "win32" else "epaper_render"
FIRMWARE_DIR = Path(__file__).resolve().parents[2] / "firmware"
RENDER_BUILD_CMD = "bash test/preview/build.sh"
RENDER_MISSING_TEXT = ("预览渲染器还没编译。\n在 firmware 目录运行：\n" + RENDER_BUILD_CMD +
                       "\n（需要 MSYS2 g++ 和 PlatformIO 下载的库，见 host/README.md）")


def renderer_candidates() -> list[Path]:
    """先找脚本（或打包后的 exe）旁边，再找 firmware/test/preview/build/。"""
    base = (Path(sys.executable).resolve().parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[1])
    return [base / RENDER_EXE, FIRMWARE_DIR / "test" / "preview" / "build" / RENDER_EXE]


def find_renderer(candidates: list[Path] | None = None) -> Path | None:
    return next((p for p in (candidates or renderer_candidates()) if p.is_file()), None)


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
    """后台拉 Open-Meteo（缓存约 10 分钟）+ 渲染天气页，不依赖界面库。request() 立刻返回，同一时间最多一个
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
        self._stop = threading.Event()

    def stop(self) -> None:
        """退出时让后台线程尽快结束（正在取网络 / 渲染的那一次会跑完）。"""
        self._stop.set()
        with self._lock:
            self._want = None

    def request(self, opts: dict | None, force: bool = False) -> None:
        if self._stop.is_set():
            return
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
            if self._stop.is_set():
                with self._lock:
                    self._want = None
                    self._busy = False
                return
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
    """后台渲染，不依赖界面库。submit() 只记下最新一份输入；同一时间最多一个渲染进程，跑完发现又有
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
        self._stop = threading.Event()

    def stop(self) -> None:
        """退出时让后台线程尽快结束（正在跑渲染进程的那一次会跑完）。"""
        self._stop.set()
        with self._lock:
            self._want = None

    def submit(self, data: bytes, online: bool) -> bool:
        """返回 False = 和上一次一样，没有安排渲染。"""
        if self._stop.is_set():
            return False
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
            if self._stop.is_set():
                with self._lock:
                    self._want = None
                    self._busy = False
                return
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


OLD_FW_TEXT = "板子固件太旧，还不支持这个功能（升级到 1.6.0 以上）"


def page_error_text(err: str, *, studio_size: int | None = None) -> str:
    """推送页面 / 待办 / 画布失败时的一句话。旧固件回 unknown_type：只提示，不重试。"""
    if todo_page.is_unsupported(err):
        return OLD_FW_TEXT
    if "too_big" in err:
        if studio_size is not None:
            import studio_canvas
            if studio_size > studio_canvas.MAX_COMPRESSED:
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
# 系统 / 主题工具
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


def state_color(state: str, colors: dict | None = None) -> str:
    """连接状态 -> 圆点 / 文字颜色：按当前主题取 token（没有 colors 时用浅色值）。"""
    key = STATE_TOKEN.get(state, "ink_3")
    if colors and colors.get(key):
        return colors[key]
    return STATE_STYLE.get(state, STATE_STYLE["idle"])[0]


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
