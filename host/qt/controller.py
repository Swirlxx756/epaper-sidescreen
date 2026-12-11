"""Qt 后台任务与连接控制器：界面线程只收信号 / 贴图，重活都在线程池或工作线程。"""
from __future__ import annotations

import copy
import logging
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, QRunnable, QThread, QThreadPool, QTimer, Signal

import dashboard_v2
import dash_image
import detail_data
import epaper_host as host
import core.helpers as helpers
import tm_source
import todo_page
import weather
from core.session import HostSession

log = logging.getLogger("epaper_host.qt")


class _Signals(QObject):
    finished = Signal(str, object)
    failed = Signal(str, str)


class Task(QRunnable):
    """在线程池里跑一个函数；结果通过 signals.finished(token, result) 回到界面线程。"""

    def __init__(self, token: str, fn: Callable[[], object]) -> None:
        super().__init__()
        self.token = token
        self.fn = fn
        self.signals = _Signals()
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            result = self.fn()
        except Exception as exc:  # noqa: BLE001 - 任务失败只回报，不拖垮线程池
            log.exception("后台任务 %s 失败", self.token)
            self.signals.failed.emit(self.token, f"{type(exc).__name__}: {exc}")
            return
        self.signals.finished.emit(self.token, result)


class ConfigSaver(QThread):
    """串行写 config.json 的后台线程（写盘不占界面线程，也避免并发写乱序）。"""

    saved = Signal()
    failed = Signal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = Path(path)
        self._q: queue.Queue = queue.Queue()
        self._stop = threading.Event()

    def save(self, updates: dict | None = None, *, v2: dict | None = None, wait: bool = False) -> None:
        done = threading.Event() if wait else None
        self._q.put((dict(updates) if updates else None, copy.deepcopy(v2) if v2 else None, done))
        if done is not None:
            done.wait(3.0)

    def stop(self) -> None:
        self._q.put(None)

    def run(self) -> None:
        while True:
            item = self._q.get()
            if item is None:
                break
            updates, v2, done = item
            try:
                err = host.save_config_checked(self.path, updates, v2=v2)
                if err:
                    self.failed.emit(err)
                else:
                    self.saved.emit()
            finally:
                if done is not None:
                    done.set()


class AppController(QObject):
    """把 HostSession、线程池、预览渲染、数据刷新粘在一起。"""

    status_changed = Signal(str, str)
    link_changed = Signal(object, object)
    msg_added = Signal(str, object, object)
    wifi_event = Signal(str, object)
    cmd_event = Signal(str, object)
    fault_changed = Signal(object)
    refreshed = Signal(object)
    silent_changed = Signal(bool, object)
    fw_changed = Signal(object)
    worker_done = Signal()
    other_event = Signal(object)

    data_ready = Signal(object, object)        # (snapshot, msgs)
    detail_ready = Signal(object, str)         # (DetailData, period)
    preview_image = Signal(object, str, str)   # (QImage, note, token)
    dash_ready = Signal(object, str, str)      # (QImage, note, token)
    studio_preview = Signal(object, str)       # (QImage, note)
    weather_preview = Signal(object, str, str)
    todo_preview = Signal(object, str)
    dash_push_ready = Signal(object, str)      # (dict, token)
    todo_push_ready = Signal(object, str)
    studio_push_ready = Signal(object, bool)   # (结果 dict, 是否立即刷新)；结果 = 推送布局的整图或 {"error": ...}
    save_error = Signal(str)
    options_changed = Signal()

    def __init__(self, cfg: dict | None, config_path: Path | None, parent=None) -> None:
        super().__init__(parent)
        self.session = HostSession(cfg, config_path)
        self.session.on_status = lambda s, t: self.status_changed.emit(s, t)
        self.session.on_link = lambda a, b: self.link_changed.emit(a, b)
        self.session.on_msg = self._on_msg
        self.session.on_wifi = lambda k, d: self.wifi_event.emit(k, d)
        self.session.on_cmd = lambda t, r: self.cmd_event.emit(t, r)
        self.session.on_fault = lambda f: self.fault_changed.emit(f)
        self.session.on_refreshed = lambda t: self.refreshed.emit(t)
        self.session.on_silent = lambda s, a: self.silent_changed.emit(s, a)
        self.session.on_fw = self._on_fw
        self.session.on_done = self.worker_done.emit
        self.session.on_other = self._on_other

        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(max(2, min(4, QThreadPool.globalInstance().maxThreadCount())))
        self._tasks: set = set()
        self.saver = ConfigSaver(self.session.config_path)
        self.saver.failed.connect(self.save_error)
        self.saver.start()

        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(120)
        self._poll_timer.timeout.connect(self.poll)
        self._poll_timer.start()

        self._preview_renderer = None
        self._preview_queue: queue.Queue | None = None
        self._wx_renderer = None
        self._wx_queue: queue.Queue | None = None
        self._detail_gen = 0
        self._data_gen = 0
        self._dash_gen = 0
        self._img_gens: dict[str, int] = {}
        self._preview_token = ""
        self._closed = False
        self._tm_source = tm_source.TmSource((self.session.opts or {}).get("tm_file"), keep_last=True)
        self._tm_path = (self.session.opts or {}).get("tm_file")
        self._tm_lock = threading.Lock()
        self._detail_src = tm_source.TmSource(self._tm_path, keep_last=True)
        self.setup_preview_renderers()

    # ---------------------------------------------------------------- 生命周期
    def start_task(self, task: Task) -> None:
        """提交到线程池，并一直持有 QRunnable 引用，直到结果回到界面线程（否则 Python 侧会被 GC）。"""
        self._tasks.add(task)
        task.signals.finished.connect(lambda *_a, t=task: self._tasks.discard(t))
        task.signals.failed.connect(lambda *_a, t=task: self._tasks.discard(t))
        self.pool.start(task)

    def setup_preview_renderers(self) -> None:
        exe = helpers.find_renderer()
        self._preview_queue = queue.Queue()
        self._preview_renderer = helpers.PreviewRenderer([str(exe)], self._preview_queue) if exe else None
        self._wx_queue = queue.Queue()
        try:
            self._wx_renderer = helpers.WeatherPreviewer([str(exe)] if exe else None, self._wx_queue)
        except Exception:  # noqa: BLE001
            self._wx_renderer = None

    def close(self) -> None:
        self._closed = True
        if self.session.worker is not None:
            try:
                self.session.stop_worker()
                self.session.join_worker(6.0)
            except Exception:  # noqa: BLE001
                pass
        self.pool.clear()
        for renderer in (self._preview_renderer, self._wx_renderer):
            if renderer is not None:
                try:
                    renderer.stop()
                except Exception:  # noqa: BLE001
                    pass
        if not self.pool.waitForDone(8000):
            log.warning("关闭时仍有后台渲染任务未结束，退出可能变慢")
        self.saver.stop()
        self.saver.wait(3000)
        self._poll_timer.stop()

    # ---------------------------------------------------------------- 会话
    @property
    def cfg(self) -> dict:
        return self.session.cfg

    @property
    def opts(self) -> dict:
        return self.session.opts

    def poll(self) -> None:
        if self._closed:
            return
        self.session.poll()
        self._drain_preview()
        self._drain_weather()

    def _on_msg(self, kind: str, msg: dict, when: datetime) -> None:
        self.msg_added.emit(kind, msg, when)
        self.schedule_preview()

    def _on_fw(self, ver: str | None) -> None:
        self.fw_changed.emit(ver)
        self.schedule_preview()

    def _on_other(self, ev: tuple) -> None:
        kind = ev[0] if ev else ""
        if kind == "studio_auto" and isinstance(ev[1], dict) and ev[1].get("ppm"):
            self._decode_ppm(ev[1]["ppm"], None, "studio_auto", "已后台更新画布")
        elif kind == "dash_auto" and isinstance(ev[1], dict) and ev[1].get("ppm"):
            self._decode_ppm(ev[1]["ppm"], None, "dash_auto", "已后台推送仪表盘整图")
        elif kind == "img_mode":
            self.session.img_mode_probe = bool(ev[1])
            self.schedule_preview()
        self.other_event.emit(ev)

    # ---------------------------------------------------------------- 数据
    def _tm(self) -> tm_source.TmSource:
        path = (self.opts or {}).get("tm_file")
        if path != self._tm_path:
            self._tm_source = tm_source.TmSource(path, keep_last=True)
            self._detail_src = tm_source.TmSource(path, keep_last=True)
            self._tm_path = path
        return self._tm_source

    def refresh_data(self, *, detail_period: str | None = None, force: bool = False) -> None:
        """后台重读 Token Monitor / ZCode / 速率，重算本机消息。"""
        opts = dict(self.opts)
        cfg = copy.deepcopy(self.session.cfg)
        now = datetime.now().astimezone()
        zcode_db, zcode_sid = cfg.get("zcode_db"), cfg.get("zcode_session")
        gen = self._data_gen = self._data_gen + 1

        def work():
            with self._tm_lock:
                src = self._tm()
                snap = src.snapshot(now)
            msgs = dashboard_v2.build_all(
                snap, None, now, opts["primary"], opts["heat_rows"], opts["heat_weeks"],
                bool(opts["calendar"]), opts["refresh_min"], opts.get("quota_providers"),
                opts.get("models_view", "share"), opts.get("speed_window", "today"), cfg)
            zcode = None
            try:
                import zcode_source
                zcode = zcode_source.snapshot(zcode_db, zcode_sid)
            except Exception:  # noqa: BLE001
                pass
            return snap, msgs, zcode

        task = Task("refresh", work)
        task.signals.finished.connect(lambda t, r: self._on_data(t, r, gen))
        task.signals.failed.connect(lambda t, e: log.warning("刷新数据失败：%s", e))
        self.start_task(task)

    def _on_data(self, _token: str, result, gen: int) -> None:
        if gen != self._data_gen or self._closed:
            return
        snap, msgs, _zcode = result
        # 鼠标沿用最近一次推送的那条
        msgs.pop("mouse", None)
        self.session.msgs.update(msgs)
        now = datetime.now()
        for k in msgs:
            self.session.msg_times.setdefault(k, now)
        self.data_ready.emit(snap, msgs)
        self.schedule_preview()

    def refresh_detail(self, period: str) -> None:
        gen = self._detail_gen = self._detail_gen + 1
        now = datetime.now().astimezone().replace(second=0, microsecond=0)

        def work():
            with self._tm_lock:
                src = self._detail_src
                src.refresh()
                raw = src.raw
            return detail_data.build_detail(raw, period, now)

        task = Task("detail", work)
        task.signals.finished.connect(lambda _t, r: self._on_detail(r, period, gen))
        task.signals.failed.connect(lambda _t, e: log.warning("明细读取失败：%s", e))
        self.start_task(task)

    def _on_detail(self, data, period: str, gen: int) -> None:
        if gen != self._detail_gen or self._closed:
            return
        self.detail_ready.emit(data, period)

    # ---------------------------------------------------------------- 预览
    def schedule_preview(self) -> None:
        self._preview_token = str(datetime.now().timestamp())
        # 由预览页接管的防抖：这里只发一个通知（预览页决定重绘什么）
        self.other_event.emit(("preview_stale", self._preview_token))

    @staticmethod
    def _ppm_channel(token: str) -> str:
        """预览解码通道：互不相关的图不能互相作废（M4）。"""
        if token.startswith("dash"):
            return "dash"
        if token.startswith("studio"):
            return "studio"
        if token.startswith("weather"):
            return "weather"
        if token.startswith("todo"):
            return "todo"
        return "firmware"

    def _next_img_gen(self, channel: str) -> int:
        gen = self._img_gens.get(channel, 0) + 1
        self._img_gens[channel] = gen
        return gen

    def _decode_ppm(self, ppm: bytes, size: tuple[int, int] | None, token: str, note: str = "") -> None:
        channel = self._ppm_channel(token)
        gen = self._next_img_gen(channel)

        def work():
            import io
            from PIL import Image
            img = Image.open(io.BytesIO(ppm))
            img.load()
            if size:
                img = helpers.scale_preview_image(img, size[0], size[1])
            img = img.convert("RGB")
            try:
                img = helpers.tint_preview_paper(img)
            except Exception:  # noqa: BLE001
                pass
            from .theme import pil_to_qimage
            return pil_to_qimage(img)

        task = Task(token, work)
        task.signals.finished.connect(lambda t, img: self._on_decoded(img, channel, token, gen, note))
        task.signals.failed.connect(lambda _t, e: log.warning("预览解码失败：%s", e))
        self.start_task(task)

    def _on_decoded(self, img, channel: str, token: str, gen: int, note: str = "") -> None:
        if gen != self._img_gens.get(channel) or self._closed:
            return
        if token.startswith("dash"):
            self.dash_ready.emit(img, note, token)
        elif token.startswith("studio"):
            self.studio_preview.emit(img, note)
        elif token.startswith("weather"):
            self.weather_preview.emit(img, note, token)
        elif token.startswith("todo"):
            self.todo_preview.emit(img, note)
        else:
            self.preview_image.emit(img, note, token)

    def render_dash(self, token: str = "dash") -> None:
        """后台渲染仪表盘整图（Pillow），返回 QImage。"""
        gen = self._dash_gen = self._dash_gen + 1
        cfg = copy.deepcopy(self.session.cfg)
        msgs = copy.deepcopy(self.session.msgs)
        opts = dict(self.opts)
        wx = weather.weather_options(self.session.cfg)
        studio = self.session.studio_cfg
        now = datetime.now().astimezone()

        def work():
            res = dash_image.render_image(cfg, "dash", last_msgs=msgs, now=now, live_opts=opts,
                                          wx_opts=wx, studio_cfg=studio)
            pil = res.canvas.to_preview_image()
            from .theme import pil_to_qimage
            return pil_to_qimage(pil), f"{helpers._hhmm_ts()} 电脑渲染"

        task = Task(token, work)
        task.signals.finished.connect(lambda t, r: self._on_dash(r, token, gen))
        task.signals.failed.connect(lambda t, e: self.dash_ready.emit(None, f"仪表盘整图渲染失败：{e}", token))
        self.start_task(task)

    def _on_dash(self, result, token: str, gen: int) -> None:
        if gen != self._dash_gen or self._closed:
            return
        img, note = result
        self.dash_ready.emit(img, note, token)

    def render_studio(self, token: str = "studio-preview") -> None:
        """后台渲染画布的推送布局（侧栏屏幕预览用，与工坊里正在编辑哪个布局无关）。"""
        gen = self._next_img_gen("studio")
        cfg = copy.deepcopy(self.session.cfg)
        msgs = copy.deepcopy(self.session.msgs)
        opts = dict(self.opts)
        wx = weather.weather_options(self.session.cfg)
        studio = self.session.studio_cfg
        now = datetime.now().astimezone()

        def work():
            res = dash_image.render_image(cfg, "studio", last_msgs=msgs, now=now, live_opts=opts,
                                          wx_opts=wx, studio_cfg=studio)
            from .theme import pil_to_qimage
            return pil_to_qimage(res.canvas.to_preview_image()), f"{helpers._hhmm_ts()} 电脑渲染 · 推送的画布"

        def done(_t, r):
            if gen == self._img_gens.get("studio") and not self._closed:
                self.studio_preview.emit(r[0], r[1])

        task = Task(token, work)
        task.signals.finished.connect(done)
        task.signals.failed.connect(lambda _t, e: log.warning("画布预览渲染失败：%s", e))
        self.start_task(task)

    def render_todo(self, items: list[dict], token: str = "todo") -> None:
        items = copy.deepcopy(items)
        gen = self._next_img_gen("todo")

        def work():
            black, red = todo_page.render_todo(items)
            rgb = todo_page.to_rgb(black, red)
            try:
                rgb = helpers.tint_preview_paper(rgb)
            except Exception:  # noqa: BLE001
                pass
            from .theme import pil_to_qimage
            return pil_to_qimage(rgb)

        task = Task(token, work)
        task.signals.finished.connect(lambda t, img: self._on_todo(img, token, gen))
        task.signals.failed.connect(lambda t, e: self.todo_preview.emit(None, f"待办渲染失败：{e}"))
        self.start_task(task)

    def _on_todo(self, img, token: str, gen: int) -> None:
        if gen != self._img_gens.get("todo") or self._closed:
            return
        self.todo_preview.emit(img, "")

    def request_weather_preview(self, force: bool = False) -> None:
        if self._wx_renderer is None:
            self.weather_preview.emit(None, "预览渲染器还没编译，见 README", "weather")
            return
        opts = weather.weather_options(self.session.cfg)
        self._wx_renderer.request(opts, force=force)

    # ---------------------------------------------------------------- 推送准备
    def prepare_dash_push(self, page: str, token: str = "dash_push", gen: int = 0) -> None:
        """后台渲染整图并切帧（Pillow + 压缩），完成后发 dash_push_ready。"""
        cfg = copy.deepcopy(self.session.cfg)
        msgs = copy.deepcopy(self.session.msgs)
        opts = dict(self.opts)
        wx = weather.weather_options(self.session.cfg)
        studio = self.session.studio_cfg
        now = datetime.now().astimezone()

        def work():
            res = dash_image.render_image(cfg, "dash", last_msgs=msgs, now=now, live_opts=opts,
                                          wx_opts=wx, studio_cfg=studio)
            frames = todo_page.build_frames(res.payload, img_id=todo_page.IMG_ID)
            pil = res.canvas.to_preview_image()
            from .theme import pil_to_qimage
            return {"ok": True, "frames": frames, "image": pil_to_qimage(pil), "_gen": gen,
                    "size": len(res.payload), "note": f"{helpers._hhmm_ts()} 电脑渲染的仪表盘整图"}

        task = Task(token, work)
        task.signals.finished.connect(lambda t, r: self.dash_push_ready.emit(r, token))
        task.signals.failed.connect(lambda t, e: self.dash_push_ready.emit(
            {"ok": False, "err": f"仪表盘整图渲染失败：{e}", "_gen": gen}, token))
        self.start_task(task)

    def prepare_studio_push(self, refresh: bool, token: str = "studio_push", gen: int = 0) -> None:
        """后台渲染画布的推送布局（读已存配置）并切帧，完成后发 studio_push_ready。"""
        cfg = copy.deepcopy(self.session.cfg)
        msgs = copy.deepcopy(self.session.msgs)
        opts = dict(self.opts)
        wx = weather.weather_options(self.session.cfg)
        studio = self.session.studio_cfg
        now = datetime.now().astimezone()

        def work():
            res = dash_image.render_image(cfg, "studio", last_msgs=msgs, now=now, live_opts=opts,
                                          wx_opts=wx, studio_cfg=studio)
            size = len(res.payload)
            from .theme import pil_to_qimage
            out = {"payload": res.payload, "size_bytes": size, "fits_32k": True, "_gen": gen,
                   "image": pil_to_qimage(res.canvas.to_preview_image()), "status_text": ""}
            out["frames"] = todo_page.build_frames(res.payload, img_id=todo_page.IMG_ID)
            return out

        task = Task(token, work)
        task.signals.finished.connect(lambda t, r: self.studio_push_ready.emit(r, bool(refresh)))
        task.signals.failed.connect(lambda t, e: self.studio_push_ready.emit(
            {"error": f"渲染失败：{e}", "_gen": gen}, bool(refresh)))
        self.start_task(task)

    def prepare_todo_push(self, items: list[dict], token: str = "todo_push", gen: int = 0) -> None:
        items = copy.deepcopy(items)

        def work():
            frames, img = todo_page.push_frames(items, refresh=False)
            try:
                img = helpers.tint_preview_paper(img)
            except Exception:  # noqa: BLE001
                pass
            from .theme import pil_to_qimage
            return {"ok": True, "frames": frames, "image": pil_to_qimage(img), "_gen": gen}

        task = Task(token, work)
        task.signals.finished.connect(lambda t, r: self.todo_push_ready.emit(r, token))
        task.signals.failed.connect(lambda t, e: self.todo_push_ready.emit(
            {"ok": False, "err": f"待办渲染失败：{e}", "_gen": gen}, token))
        self.start_task(task)

    def _drain_weather(self) -> None:
        q = self._wx_queue
        if q is None:
            return
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev and ev[0] == "wxpreview":
                ppm, note = ev[1], ev[2]
                if ppm:
                    self._decode_ppm(ppm, None, "weather", note or "")
                else:
                    self.weather_preview.emit(None, note or "", "weather")

    def submit_firmware_preview(self, online: bool) -> None:
        if self._preview_renderer is None:
            self.preview_image.emit(None, helpers.RENDER_MISSING_TEXT, "firmware")
            return
        data = helpers.preview_input(self.session.msgs)
        self._preview_renderer.submit(data, online)

    def _drain_preview(self) -> None:
        q = self._preview_queue
        if q is None:
            return
        while True:
            try:
                ev = q.get_nowait()
            except queue.Empty:
                break
            if ev and ev[0] == "preview":
                ppm, note = ev[1], ev[2]
                if ppm:
                    self._decode_ppm(ppm, None, "firmware", note or "")
                else:
                    self.preview_image.emit(None, note, "firmware")

    # ---------------------------------------------------------------- 设置
    def save_v2(self, **values) -> None:
        self.session.remember_v2(**values)
        self.saver.save(v2=values)

    def save_top(self, **values) -> None:
        self.session.remember_top(**values)
        self.saver.save(updates=values)

    def set_option(self, **values) -> None:
        """改显示设置：写 opts / cfg，通知推送线程并保存；调用方负责重画。"""
        for key, value in values.items():
            self.opts[key] = value
            self.session.remember_v2(**{key: value})
        self.session.request_options(**values)
        self.saver.save(v2=values)
        self.options_changed.emit()

    def set_weather(self, state: dict, *, save: bool = True) -> None:
        state = weather.normalize_weather(state)
        self.session.remember_v2(weather=weather.export_weather(state))
        opts = weather.weather_options(self.session.cfg)
        self.session.request_weather(opts)
        if save:
            self.saver.save(v2={"weather": weather.export_weather(state)})

    def set_todo(self, items: list[dict]) -> None:
        cfg = todo_page.todo_config(items)
        self.session.remember_v2(todo=cfg)
        self.saver.save(v2={"todo": cfg})

    def set_studio_cfg(self, cfg: dict) -> None:
        self.session.remember_v2(studio=cfg)
        self.session.request_studio(studio_cfg=cfg)
        self.saver.save(v2={"studio": cfg})

    # ---------------------------------------------------------------- 连接
    def connect_serial(self, port: str | None) -> None:
        self.session.start_worker(port, transport="serial")

    def connect_wifi(self, addr: str) -> None:
        url = helpers.wifi_url(addr)
        self.session.remember_top(wifi_addr=helpers.addr_for_display(addr))
        self.saver.save(updates={"wifi_addr": helpers.addr_for_display(addr)})
        self.session.start_worker(url, transport="tcp")

    def disconnect(self) -> None:
        self.session.stop_worker()

    def send_command(self, tag: str, msg, timeout: float = 5.0) -> bool:
        return self.session.send_command(tag, msg, timeout)
