#!/usr/bin/env python3
"""墨水屏副屏 · 上位机小窗口（tkinter）。

把 epaper_host.py 的 v2 推送会话包进一个窗口：选串口、连接 / 断开、改显示设置、看最近
推送的数据和日志。协议逻辑全部复用 epaper_host（Link / V2Pusher / push_v2），这里不重写。

  py -3.14 host/gui.py      # 带控制台
  pyw -3.14 host/gui.py     # 无控制台

只支持 v2 固件；板子是 v1 固件时只显示状态，不推送（v1 统计请用 epaper_host.py）。
文件分三层，前两层不依赖 tkinter，可无界面测试：
  1. 纯函数 / 小类：配置保存、摘要格式化、日志队列
  2. HostWorker：后台线程里跑一个 v2 会话（等价于 main() 的 v2 循环）
  3. App：窗口，只管控件和轮询队列
"""
from __future__ import annotations

import json
import logging
import os
import queue
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dashboard_v2  # noqa: E402
import epaper_host as host  # noqa: E402
import tm_source  # noqa: E402

log = logging.getLogger("epaper_host.gui")

LOG_LOGGERS = ("epaper_host", "mouse_rapoo", "tm_source")
LOG_MAX_LINES = 500
POLL_MS = 200
SPIN_DEBOUNCE_MS = 400
CLOSE_JOIN_S = 8.0

LABELS_CN = {"TODAY": "今日", "TOTAL": "累计"}
PRIMARY_CN = {"today": "今日", "total": "累计"}


# ---------------------------------------------------------------------------
# 1. 配置保存
# ---------------------------------------------------------------------------
def default_config_path() -> Path:
    """与 epaper_host.load_config(None) 同一个位置：脚本（或打包后的 exe）旁的 config.json。"""
    base = Path(sys.executable if getattr(sys, "frozen", False) else host.__file__).resolve()
    return base.with_name("config.json")


def save_v2_config(path: Path, **updates) -> None:
    """只更新 config.json 里 `v2` 下的这几个键，其余内容原样保留。文件不存在就新建；
    已有文件读不懂（JSON 坏了）时抛 ValueError，不去覆盖用户的文件。先写临时文件再替换，
    命令行版同时读配置时不会读到半截。"""
    path = Path(path)
    data: dict = {}
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise ValueError(f"{path.name} 无法解析，未保存：{e}") from e
        if not isinstance(data, dict):
            raise ValueError(f"{path.name} 顶层不是对象，未保存")
    v2 = data.get("v2")
    if not isinstance(v2, dict):
        v2 = {}
    v2.update(updates)
    data["v2"] = v2
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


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


def format_summary(msgs: dict[str, dict]) -> list[str]:
    """把最近发送的几条消息整理成若干行可读文字。缺的消息显示「尚未推送」。"""
    lines: list[str] = []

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
    lines.append("【模型】" + (f"（{PRIMARY_CN.get(str(models.get('scope')).lower(), models.get('scope'))}）"
                              if models and models.get("scope") else ""))
    if models is None:
        lines.append("  （尚未推送）")
    elif not models.get("m"):
        lines.append("  无数据")
    else:
        lines.extend(f"  {name}    {tok}    {pct}%" for name, tok, pct in models["m"])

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
    return lines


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


def detach_log_handler(handler: logging.Handler, names=LOG_LOGGERS) -> None:
    for name in names:
        logging.getLogger(name).removeHandler(handler)


# ---------------------------------------------------------------------------
# 3. 后台会话（不依赖 tkinter）
# ---------------------------------------------------------------------------
class ObservedPusher(host.V2Pusher):
    """V2Pusher + 每条消息真正发出去后回调一次（供界面展示）。不改协议行为。"""

    def __init__(self, *args, on_sent=None, **kwargs):
        self._on_sent = on_sent
        super().__init__(*args, **kwargs)

    def mark_sent(self, kind: str, msg: dict, mono: float) -> None:
        super().mark_sent(kind, msg, mono)
        if self._on_sent is not None:
            self._on_sent(kind, msg)


class HostWorker(threading.Thread):
    """一次连接会话：循环里连串口 -> 协商 -> v2 则 push_v2（等价于 epaper_host.main() 的 v2 循环）。

    和界面只通过 `events` 队列和 request_* 交流：
      ("status", state, text)   state = connecting | v2 | v1 | error
      ("msg", kind, msg, ts)    一条消息已发出
      ("done",)                 线程结束（串口和鼠标读取都已关闭）
    request_options / request_reset 只记下请求并唤醒循环，真正的修改在工作线程里、两次推送之间做，
    所以不会和正在进行的 push_v2 抢 pusher 状态。
    """

    def __init__(self, cfg: dict, port: str | None, events: queue.Queue, *, link_factory=host.Link,
                 tm_factory=tm_source.TmSource, mouse_factory=host.load_mouse_source, now_fn=None,
                 options: dict | None = None):
        super().__init__(daemon=True, name="host-worker")
        self.cfg = cfg
        self.port = port or None
        self.events = events
        self.opts = options if options is not None else host.v2_options(cfg)
        self._link_factory = link_factory
        self._tm_factory = tm_factory
        self._mouse_factory = mouse_factory
        self._now = now_fn or (lambda: datetime.now().astimezone())
        self._stop_evt = threading.Event()
        self._wake = threading.Event()
        self._lock = threading.Lock()
        self._pending: dict = {}
        self._reset = False
        self._status: tuple[str, str] | None = None

    # -- 界面线程调用 ------------------------------------------------------
    def request_options(self, **opts) -> None:
        with self._lock:
            self._pending.update({k: v for k, v in opts.items() if v is not None})
        self._wake.set()

    def request_reset(self) -> None:
        with self._lock:
            self._reset = True
        self._wake.set()

    def stop(self) -> None:
        self._stop_evt.set()
        self._wake.set()

    # -- 工作线程 ----------------------------------------------------------
    def _emit_status(self, state: str, text: str) -> None:
        if self._status != (state, text):
            self._status = (state, text)
            self.events.put(("status", state, text))

    def _on_sent(self, kind: str, msg: dict) -> None:
        self.events.put(("msg", kind, msg, datetime.now()))

    def _apply_pending(self, pusher: host.V2Pusher) -> None:
        with self._lock:
            opts, reset = self._pending, self._reset
            self._pending, self._reset = {}, False
        if opts:
            pusher.set_options(**opts)
        if reset:
            pusher.reset()
            log.info("已请求重发全部数据块")

    def run(self) -> None:
        pusher = link = None
        try:
            cfg, opts = self.cfg, self.opts
            interval = max(1.0, float(cfg["interval"]))
            pusher = ObservedPusher(
                self._tm_factory(opts["tm_file"]),
                mouse_factory=self._mouse_factory if opts["mouse"] else None,
                primary=opts["primary"], heat_rows=opts["heat_rows"], heat_weeks=opts["heat_weeks"],
                on_sent=self._on_sent)
            link = self._link_factory(self.port, int(cfg["baud"]), float(cfg["handshake_timeout"]),
                                      float(cfg["response_timeout"]))
            retry = max(5.0, float(cfg["reconnect_interval"]))
            next_retry, session = 0.0, None
            self._emit_status("connecting", "连接中…")
            while not self._stop_evt.is_set():
                t0 = time.monotonic()
                self._wake.clear()          # 先清再处理：处理期间新来的请求会让下面的 wait 立刻返回
                self._apply_pending(pusher)
                if not link.connected and t0 >= next_retry:
                    self._emit_status("connecting", "连接中…")
                    link.connect()
                    next_retry = time.monotonic() + retry
                    if link.connected:
                        link.wait_handshake(2.0)   # READY / OK 先到，免得第一轮还不知道 v1 还是 v2
                if not link.connected:
                    self._emit_status("error", f"无法打开串口 {self.port or '(自动检测)'}，稍后重试（详见日志）")
                else:
                    if session != link.opened_at:
                        session = link.opened_at
                        pusher.reset()
                    proto = link.negotiate()
                    if proto == "v2":
                        self._emit_status("v2", "已连接 v2")
                        host.push_v2(link, pusher, t0, self._now())
                    elif proto == "v1":
                        self._emit_status("v1", "已连接 v1（不支持）")
                    else:
                        self._emit_status("connecting", "已打开串口，等待固件响应…")
                    link.diagnose()
                self._wake.wait(max(0.0, interval - (time.monotonic() - t0)))
        except Exception as e:  # noqa: BLE001 - 线程不能悄悄死掉
            log.exception("上位机会话异常退出")
            self._emit_status("error", f"{type(e).__name__}: {e}")
        finally:
            for closer in (pusher and pusher.close, link and link.close):
                if closer is not None:
                    try:
                        closer()
                    except Exception as e:  # noqa: BLE001
                        log.warning("关闭失败: %s", e)
            self.events.put(("done",))


# ---------------------------------------------------------------------------
# 4. 窗口
# ---------------------------------------------------------------------------
STATE_STYLE = {   # state -> (圆点颜色, 默认文字)
    "idle": ("#888888", "未连接"),
    "connecting": ("#d98c00", "连接中…"),
    "v2": ("#1a9a3c", "已连接 v2"),
    "v1": ("#d98c00", "已连接 v1（不支持）"),
    "error": ("#cc2222", "错误"),
}


def list_serial_ports() -> list:
    """pyserial 的端口对象列表（device / description / vid / pid ...）；只枚举，不打开任何串口。"""
    if host.list_ports is None:
        return []
    return list(host.list_ports.comports())


class App:
    def __init__(self, root, cfg: dict | None = None, config_path: Path | None = None,
                 ports_fn=list_serial_ports, worker_factory=HostWorker):
        import tkinter as tk
        from tkinter import ttk
        self.tk, self.ttk = tk, ttk
        self.root = root
        self.config_path = Path(config_path) if config_path else default_config_path()
        self._ports_fn = ports_fn
        self._worker_factory = worker_factory
        self.worker: HostWorker | None = None
        self.events: queue.Queue = queue.Queue()
        self.msgs: dict[str, dict] = {}
        self._closing = False
        self._user_stop = False
        self._spin_job = None
        self._port_map: dict[str, str] = {}

        self.load_error = ""
        if cfg is None:
            try:
                cfg = host.load_config(self.config_path if self.config_path.exists() else None)
            except (OSError, ValueError) as e:
                self.load_error = f"读取 {self.config_path.name} 失败，使用默认值：{e}"
                cfg = dict(host.DEFAULT_CONFIG)
        self.cfg = cfg
        self.opts = host.v2_options(cfg)

        self.log_handler = QueueLogHandler()
        attach_log_handler(self.log_handler)

        root.title("墨水屏副屏 · 上位机")
        root.minsize(620, 640)
        self._build()
        root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.refresh_ports(initial=True)
        self._render_summary()
        if self.load_error:
            log.warning("%s", self.load_error)
        if host.serial is None:
            log.error("未安装 pyserial：pip install -r requirements.txt")
        root.after(POLL_MS, self._poll)

    # -- 构建界面 ----------------------------------------------------------
    def _build(self) -> None:
        tk, ttk = self.tk, self.ttk
        root = self.root
        outer = ttk.Frame(root, padding=10)
        outer.pack(fill="both", expand=True)

        conn = ttk.LabelFrame(outer, text="连接", padding=8)
        conn.pack(fill="x")
        ttk.Label(conn, text="串口").grid(row=0, column=0, sticky="w")
        self.port_var = tk.StringVar()
        self.port_box = ttk.Combobox(conn, textvariable=self.port_var, width=44)
        self.port_box.grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(conn, text="刷新", width=6, command=self.refresh_ports).grid(row=0, column=2)
        self.conn_btn = ttk.Button(conn, text="连接", width=8, command=self.toggle_connection)
        self.conn_btn.grid(row=0, column=3, padx=(8, 0))
        self.dot = tk.Label(conn, text="●", fg=STATE_STYLE["idle"][0], font=("TkDefaultFont", 12))
        self.dot.grid(row=1, column=0, sticky="e")
        self.status_var = tk.StringVar(value=STATE_STYLE["idle"][1])
        ttk.Label(conn, textvariable=self.status_var).grid(row=1, column=1, sticky="w", padx=6)
        self.push_var = tk.StringVar(value="上次推送 --:--:--")
        ttk.Label(conn, textvariable=self.push_var).grid(row=1, column=2, columnspan=2, sticky="e")
        conn.columnconfigure(1, weight=1)

        sets = ttk.LabelFrame(outer, text="显示设置", padding=8)
        sets.pack(fill="x", pady=(8, 0))
        ttk.Label(sets, text="主显示").grid(row=0, column=0, sticky="w")
        self.primary_var = tk.StringVar(value=self.opts["primary"])
        for i, key in enumerate(dashboard_v2.PRIMARIES):
            ttk.Radiobutton(sets, text=PRIMARY_CN.get(key, key), value=key, variable=self.primary_var,
                            command=self.on_primary).grid(row=0, column=1 + i, padx=6)
        ttk.Label(sets, text="活动周数").grid(row=0, column=3, padx=(20, 0))
        lo, hi = dashboard_v2.HEAT_WEEKS
        self.weeks_var = tk.StringVar(value=str(self.opts["heat_weeks"]))
        self.weeks_spin = ttk.Spinbox(sets, from_=lo, to=hi, width=5, textvariable=self.weeks_var,
                                      command=self._schedule_weeks)
        self.weeks_spin.grid(row=0, column=4, padx=6)
        self.weeks_var.trace_add("write", lambda *_: self._schedule_weeks())
        self.mouse_var = tk.BooleanVar(value=bool(self.opts["mouse"]))
        ttk.Checkbutton(sets, text="读取鼠标电量（下次连接生效）", variable=self.mouse_var,
                        command=self.on_mouse).grid(row=1, column=0, columnspan=5, sticky="w", pady=(6, 0))

        data = ttk.LabelFrame(outer, text="数据（最近推送）", padding=8)
        data.pack(fill="x", pady=(8, 0))
        self.summary = tk.Text(data, height=22, wrap="word", relief="flat", state="disabled",
                               font="TkFixedFont", background=root.cget("background"))
        self.summary.pack(fill="x")
        bar = ttk.Frame(data)
        bar.pack(fill="x", pady=(6, 0))
        self.resend_btn = ttk.Button(bar, text="立即重发", command=self.resend)
        self.resend_btn.pack(side="left")
        ttk.Label(bar, foreground="#666666",
                  text="  下一轮重发全部 5 个数据块；固件自身仍限制整屏刷新至少间隔 180 秒"
                  ).pack(side="left")

        logf = ttk.LabelFrame(outer, text="日志", padding=8)
        logf.pack(fill="both", expand=True, pady=(8, 0))
        self.log_text = tk.Text(logf, height=8, wrap="none", state="disabled", font="TkFixedFont")
        sb = ttk.Scrollbar(logf, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.log_text.pack(side="left", fill="both", expand=True)
        self.log_text.tag_configure("warn", foreground="#b36b00")
        self.log_text.tag_configure("err", foreground="#cc2222")

    # -- 串口 --------------------------------------------------------------
    def refresh_ports(self, initial: bool = False) -> None:
        try:
            ports = self._ports_fn()
        except Exception as e:  # noqa: BLE001
            ports = []
            log.warning("枚举串口失败: %s", e)
        self._port_map = {host.describe_port(p): p.device for p in ports}
        self.port_box["values"] = list(self._port_map)
        if initial or not self.port_var.get():
            want = self.cfg.get("port") or (host.find_port(ports) if ports else None)
            for text, dev in self._port_map.items():
                if dev == want:
                    self.port_var.set(text)
                    break
            else:
                if want:
                    self.port_var.set(want)

    def selected_port(self) -> str | None:
        text = self.port_var.get().strip()
        if not text:
            return None
        return self._port_map.get(text) or text.split()[0]

    # -- 连接 / 断开 -------------------------------------------------------
    def toggle_connection(self) -> None:
        if self.worker is not None:
            self._user_stop = True
            self.worker.stop()
            self.conn_btn.configure(state="disabled", text="断开中…")
            self._set_status("connecting", "正在断开…")
            return
        if host.serial is None:
            self._set_status("error", "未安装 pyserial")
            return
        port = self.selected_port()
        self._user_stop = False
        self.worker = self._worker_factory(
            self.cfg, port, self.events,
            options={**self.opts, "primary": self.primary_var.get(), "mouse": self.mouse_var.get(),
                     "heat_weeks": self._weeks() or self.opts["heat_weeks"]})
        self.worker.start()
        self.conn_btn.configure(text="断开")
        self.port_box.configure(state="disabled")
        self._set_status("connecting", "连接中…")

    def _set_status(self, state: str, text: str | None = None) -> None:
        color, default = STATE_STYLE[state]
        self.dot.configure(fg=color)
        self.status_var.set(text or default)

    # -- 显示设置 ----------------------------------------------------------
    def _weeks(self) -> int | None:
        try:
            v = int(self.weeks_var.get())
        except ValueError:
            return None
        lo, hi = dashboard_v2.HEAT_WEEKS
        return v if lo <= v <= hi else None

    def _save(self, **updates) -> None:
        try:
            save_v2_config(self.config_path, **updates)
        except (OSError, ValueError) as e:
            log.error("保存设置失败: %s", e)

    def on_primary(self) -> None:
        primary = self.primary_var.get()
        self.opts["primary"] = primary
        if self.worker is not None:
            self.worker.request_options(primary=primary)
        self._save(primary=primary)

    def _schedule_weeks(self) -> None:
        if self._spin_job is not None:
            self.root.after_cancel(self._spin_job)
        self._spin_job = self.root.after(SPIN_DEBOUNCE_MS, self.on_weeks)

    def on_weeks(self) -> None:
        self._spin_job = None
        weeks = self._weeks()
        if weeks is None or weeks == self.opts["heat_weeks"]:
            return
        self.opts["heat_weeks"] = weeks
        if self.worker is not None:
            self.worker.request_options(heat_weeks=weeks)
        self._save(heat_weeks=weeks)

    def on_mouse(self) -> None:
        self.opts["mouse"] = bool(self.mouse_var.get())
        self._save(mouse=self.opts["mouse"])
        if self.worker is not None:
            log.info("鼠标读取设置已保存，下次连接生效")

    def resend(self) -> None:
        if self.worker is None:
            log.info("未连接，无可重发的内容")
            return
        self.worker.request_reset()

    # -- 轮询 --------------------------------------------------------------
    def _poll(self) -> None:
        if self._closing:
            return
        try:
            self._drain_events()
            self._drain_log()
        finally:
            self.root.after(POLL_MS, self._poll)

    def _drain_events(self) -> None:
        changed = False
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev[0] == "status":
                self._set_status(ev[1], ev[2])
            elif ev[0] == "msg":
                self.msgs[ev[1]] = ev[2]
                self.push_var.set("上次推送 " + _hhmm_ts(ev[3]))
                changed = True
            elif ev[0] == "done":
                self.worker = None
                self.conn_btn.configure(state="normal", text="连接")
                self.port_box.configure(state="normal")
                if self._user_stop:   # 非用户主动断开 = 会话异常退出，保留错误状态
                    self._set_status("idle")
        if changed:
            self._render_summary()

    def _drain_log(self) -> None:
        items = self.log_handler.drain()
        if not items:
            return
        t = self.log_text
        at_end = t.yview()[1] >= 0.999
        t.configure(state="normal")
        for level, text in items:
            tag = "err" if level >= logging.ERROR else "warn" if level >= logging.WARNING else ()
            t.insert("end", text + "\n", tag)
        extra = int(t.index("end-1c").split(".")[0]) - LOG_MAX_LINES
        if extra > 0:
            t.delete("1.0", f"{extra + 1}.0")
        t.configure(state="disabled")
        if at_end:
            t.see("end")

    def _render_summary(self) -> None:
        t = self.summary
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", "\n".join(format_summary(self.msgs)))
        t.configure(state="disabled")

    # -- 关闭 --------------------------------------------------------------
    def on_close(self) -> None:
        self._closing = True
        if self._spin_job is not None:
            self.root.after_cancel(self._spin_job)
            self._spin_job = None
        if self.worker is not None:
            self.worker.stop()
            self.worker.join(CLOSE_JOIN_S)
        detach_log_handler(self.log_handler)
        self.root.destroy()


def main() -> int:
    import tkinter as tk
    try:  # 高分屏下不糊
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001 - 非 Windows 或旧系统
        pass
    root = tk.Tk()
    app = App(root)
    root.after(300, lambda: app.worker is None and app.toggle_connection())  # 打开即自动连接
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
