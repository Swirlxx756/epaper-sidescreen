"""无界面会话状态机（Qt / 测试共用）。

只负责「配置 + 连接 + worker 事件 + 推送请求」这些与界面无关的部分：
  - 读取 / 保存 config.json（写盘可以放在调用方自己的后台线程）；
  - 启动 / 停止 HostWorker，收拢它发回的事件（status / link / msg / cmd / wifi / ota ...）；
  - 维护连接状态、固件版本、最近推送的消息与时间；
  - 把推送页 / 整图模式这些派生状态算好，界面只订阅回调。

不 import 任何界面库。界面层通过 `on_status` / `on_msg` 等回调订阅事件，
在自己的事件循环里调用 `poll()` 把队列里的 worker 事件派发出去。
"""
from __future__ import annotations

import logging
import queue
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

import discovery
import epaper_host as host
import studio_model
import todo_page
from worker import HostWorker

log = logging.getLogger("epaper_host.session")


def default_now() -> datetime:
    return datetime.now().astimezone()


class HostSession:
    """界面之外的全部连接 / 数据状态。线程模型：poll() 与 request_* 在界面线程调用，
    HostWorker 在自己的线程里跑；两者只通过 queue 和 worker 的线程安全 request_* 交流。"""

    def __init__(self, cfg: dict | None = None, config_path: Path | None = None, *,
                 worker_factory=HostWorker, ports_fn=None, discover_fn=discovery.discover,
                 now_fn: Callable[[], datetime] | None = None) -> None:
        from .helpers import default_config_path, list_serial_ports

        self.config_path = Path(config_path) if config_path else default_config_path()
        self.load_error = ""
        if cfg is None:
            if not self.config_path.exists():
                cfg = dict(host.DEFAULT_CONFIG)      # 显式 --config 不存在时不要偷偷读默认路径（L9）
            else:
                try:
                    cfg = host.load_config(self.config_path)
                except (OSError, ValueError) as exc:
                    self.load_error = f"读取 {self.config_path.name} 失败，使用默认值：{exc}"
                    cfg = dict(host.DEFAULT_CONFIG)
            if self.load_error:
                log.error("%s", self.load_error)
        self.cfg: dict = cfg if isinstance(cfg, dict) else dict(host.DEFAULT_CONFIG)
        self.opts = host.v2_options(self.cfg)

        self._worker_factory = worker_factory
        self._ports_fn = ports_fn or list_serial_ports
        self._discover_fn = discover_fn
        self._now = now_fn or default_now
        self.events: queue.Queue = queue.Queue()

        self.worker: Any | None = None
        self.link_info: tuple[str | None, str | None] = (None, None)
        self.status: tuple[str, str] = ("idle", "未连接")
        self.fw_version: str | None = None
        self.fw_seen: str | None = None
        self.msgs: dict[str, dict] = {}
        self.msg_times: dict[str, datetime] = {}
        self.wifi_status: dict | None = None
        self.wifi_note = ""
        self.display_fault: str | None = None
        self.last_refresh: datetime | None = None
        self.refresh_count = 0
        self.silent = False
        self.silent_age: float | None = None
        self.ota_running = False
        self.user_stop = False
        self.conn_error = False
        self.img_mode_probe: bool | None = None
        self.studio_editing: frozenset = frozenset()   # 画布工坊正在编辑的布局 id（新 worker 起来后补发）
        self.searching = False
        self.found: list[dict] = []
        self.page: str = self.opts.get("page") if self.opts.get("page") in todo_page.PAGE_KEYS else "auto"

        # 界面回调：全部可选，参数与 worker 事件一一对应
        self.on_status: Callable[[str, str], None] | None = None
        self.on_link: Callable[[str | None, str | None], None] | None = None
        self.on_msg: Callable[[str, dict, datetime], None] | None = None
        self.on_wifi: Callable[[str, dict], None] | None = None
        self.on_cmd: Callable[[str, dict], None] | None = None
        self.on_fault: Callable[[str | None], None] | None = None
        self.on_refreshed: Callable[[datetime], None] | None = None
        self.on_silent: Callable[[bool, float | None], None] | None = None
        self.on_fw: Callable[[str | None], None] | None = None
        self.on_done: Callable[[], None] | None = None
        self.on_other: Callable[[tuple], None] | None = None

    # ---------------------------------------------------------------- 配置
    def remember_v2(self, **values) -> None:
        v2 = self.cfg.get("v2")
        self.cfg["v2"] = v2 = dict(v2) if isinstance(v2, dict) else {}
        v2.update(values)

    def remember_top(self, **values) -> None:
        self.cfg.update(values)

    # ---------------------------------------------------------------- 连接
    @property
    def can_send_page(self) -> bool:
        return self.worker is not None and self.link_info[1] == "v2"

    def image_mode(self, *, probe: bool = True) -> bool:
        """板子固件 >= 1.9.0 时，自动 / 仪表盘由电脑渲染整图。"""
        known = self.fw_version or self.fw_seen
        if todo_page.fw_supports_image_mode(known):
            return True
        return not known and probe and bool(self.img_mode_probe)

    def start_worker(self, port: str | None, *, transport: str = "serial") -> bool:
        if self.worker is not None:
            return False
        self.user_stop = False
        self.conn_error = False
        options = {**self.opts, "primary": self.opts.get("primary", "today")}
        try:
            worker = self._worker_factory(self.cfg, port, self.events,
                                          ports_fn=self._ports_fn, options=options)
        except Exception as exc:  # noqa: BLE001 - 构造失败也要能提示
            log.exception("创建连接线程失败")
            self.set_status("error", f"连接失败：{type(exc).__name__}: {exc}")
            return False
        self.worker = worker
        if self.studio_editing and hasattr(worker, "request_studio_editing"):
            worker.request_studio_editing(self.studio_editing)
        worker.start()
        self.set_status("connecting", "连接中…")
        return True

    def stop_worker(self) -> bool:
        if self.worker is None:
            return False
        self.user_stop = True
        try:
            self.worker.stop()
        except Exception:  # noqa: BLE001
            log.debug("worker.stop failed", exc_info=True)
        self.set_status("connecting", "正在断开…")
        return True

    def join_worker(self, timeout: float = 8.0) -> None:
        worker = self.worker
        if worker is not None:
            try:
                worker.join(timeout)
            except Exception:  # noqa: BLE001
                pass
        self.worker = None

    # ---------------------------------------------------------------- worker 请求
    def send_command(self, tag: str, msg: dict | list, timeout: float = 5.0) -> bool:
        if self.worker is None:
            return False
        self.worker.request_command(tag, msg, timeout)
        return True

    def request_options(self, **values) -> None:
        if self.worker is not None:
            self.worker.request_options(**values)

    def request_reset(self) -> None:
        if self.worker is not None:
            self.worker.request_reset()

    def request_weather(self, opts: dict | None) -> None:
        if self.worker is not None:
            self.worker.request_weather(opts)

    def request_studio(self, **values) -> None:
        if self.worker is not None and hasattr(self.worker, "request_studio"):
            self.worker.request_studio(**values)

    def request_studio_editing(self, layout_ids) -> None:
        """工坊正在编辑的布局变了：正在编辑推送布局时 worker 暂停后台自动重推。"""
        self.studio_editing = frozenset(layout_ids or ())
        if self.worker is not None and hasattr(self.worker, "request_studio_editing"):
            self.worker.request_studio_editing(self.studio_editing)

    def request_ota(self, image, token: str) -> None:
        if self.worker is not None:
            self.worker.request_ota(image, token)

    def search_boards(self) -> None:
        """局域网搜索：后台线程跑，结果放队列（("found", ...)），由 poll() 派发。"""
        if self.searching or self.worker is not None or self._discover_fn is None:
            return
        self.searching = True
        self.set_status("connecting", "正在局域网里搜索板子…")

        def run() -> None:
            try:
                self.events.put(("found", self._discover_fn()))
            except Exception as exc:  # noqa: BLE001
                self.events.put(("found_error", f"{type(exc).__name__}: {exc}"))

        import threading
        threading.Thread(target=run, daemon=True, name="discover").start()

    # ---------------------------------------------------------------- 状态
    def set_status(self, state: str, text: str | None = None) -> None:
        from .helpers import STATE_STYLE
        self.status = (state, text or STATE_STYLE.get(state, STATE_STYLE["idle"])[1])
        if self.on_status is not None:
            self.on_status(*self.status)

    def page_pushed(self, page: str) -> None:
        self.page = page
        self.remember_v2(page=page)
        self.request_studio(page=page)

    # ---------------------------------------------------------------- 轮询
    def poll(self) -> dict[str, bool]:
        """把 worker 队列里的事件全部派发出去。返回本轮受影响的面（界面用来决定重画什么）。"""
        changed = {"data": False, "status": False, "link": False, "log": False,
                   "wifi": False, "ota": False, "page": False, "other": False}
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                self._dispatch(ev, changed)
            except Exception:  # noqa: BLE001 - 一个事件处理失败不能拖垮轮询
                log.exception("处理界面事件失败：%s", ev[0] if ev else "?")
        return changed

    def _dispatch(self, ev: tuple, changed: dict[str, bool]) -> None:
        kind = ev[0] if ev else ""
        if kind == "status":
            self.set_status(ev[1], ev[2])
            self.conn_error = ev[1] == "error"
            changed["status"] = True
        elif kind == "msg":
            self.msgs[ev[1]] = ev[2]
            self.msg_times[ev[1]] = ev[3] if isinstance(ev[3], datetime) else self._now()
            changed["data"] = True
            if self.on_msg is not None:
                self.on_msg(ev[1], ev[2], self.msg_times[ev[1]])
        elif kind == "link":
            self.link_info = (ev[1], ev[2])
            changed["link"] = True
            if ev[1] is None:
                self.wifi_status, self.wifi_note = None, ""
            if self.on_link is not None:
                self.on_link(ev[1], ev[2])
        elif kind == "wifi":
            if ev[1] == "status":
                self.wifi_status, self.wifi_note = ev[2], ""
            changed["wifi"] = True
            if self.on_wifi is not None:
                self.on_wifi(ev[1], ev[2])
        elif kind == "cmd":
            changed["page"] = changed["data"] = True
            if self.on_cmd is not None:
                self.on_cmd(ev[1], ev[2])
        elif kind == "fault":
            self.display_fault = ev[1]
            changed["data"] = True
            if self.on_fault is not None:
                self.on_fault(ev[1])
        elif kind == "refreshed":
            self.last_refresh = ev[1]
            self.refresh_count += 1
            changed["data"] = True
            if self.on_refreshed is not None:
                self.on_refreshed(ev[1])
        elif kind == "reboot":
            log.info("板子刚重启过")
            self.last_refresh = None
            self.refresh_count = 0
            changed["data"] = changed["other"] = True
            if self.on_other is not None:
                self.on_other(ev)
        elif kind == "port":
            changed["other"] = True
            if self.on_other is not None:
                self.on_other(ev)
        elif kind == "silent":
            self.silent, self.silent_age = bool(ev[1]), ev[2]
            changed["status"] = True
            if self.on_silent is not None:
                self.on_silent(self.silent, self.silent_age)
        elif kind == "fw":
            self.fw_version = ev[1]
            if ev[1]:
                self.fw_seen = ev[1]
            changed["data"] = True
            if self.on_fw is not None:
                self.on_fw(ev[1])
        elif kind == "ota":
            if ev[1] != "progress" and isinstance(ev[2], dict):
                self.ota_running = False
            changed["ota"] = True
            if self.on_other is not None:
                self.on_other(ev)
        elif kind == "done":
            self.worker = None
            self.link_info = (None, None)
            self.wifi_status = None
            self.wifi_note = ""
            self.display_fault = self.last_refresh = self.fw_version = None
            self.refresh_count = 0
            self.silent, self.silent_age, self.conn_error = False, None, False
            self.ota_running = False
            changed["status"] = changed["link"] = changed["data"] = True
            if self.on_done is not None:
                self.on_done()
        elif kind in ("found", "found_error"):
            self.searching = False
            if kind == "found":
                self.found = list(ev[1] or [])
                self.set_status("idle", f"找到 {len(self.found)} 块板子" if self.found else "没找到板子，可以手动填 IP")
            else:
                log.warning("搜索板子失败：%s", ev[1])
                self.set_status("idle", "搜索失败（见日志），可以手动填 IP")
            changed["status"] = True
            if self.on_other is not None:
                self.on_other(ev)
        else:
            changed["other"] = True
            if self.on_other is not None:
                self.on_other(ev)

    # ---------------------------------------------------------------- 数据
    @property
    def studio_cfg(self) -> dict | None:
        v2 = self.cfg.get("v2")
        raw = v2.get("studio") if isinstance(v2, dict) else None
        return studio_model.normalize_studio_config(raw) if isinstance(raw, dict) else None

    # ---------------------------------------------------------------- 便利
    def wifi_url(self, addr: str) -> str:
        from .helpers import wifi_url
        return wifi_url(addr)
