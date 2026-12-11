"""上位机非界面逻辑测试：配置保存、预览渲染与后台会话（假串口）。
不打开界面，不打开真实串口，不碰鼠标 HID。"""
import io
import json
import logging
import queue
import re
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))   # 同目录的 test_dashboard_v2 / test_wifi
import dashboard_v2 as dv
import epaper_host as host
import core.helpers as gui
import core.tray as tray
from worker import HostWorker
import weather
from test_dashboard_v2 import NOW, FakeMouse, FakeTm, V2Serial, reading, snapshot
from test_wifi import FAULT_LINES, FW_LINE, OTA_TOKEN, REFRESH_LINE, SECRET, FakeBoard, WifiSerial, fw_image

READY_V2 = b"READY epaper-sidescreen v2 GDEY042T81 400x300\n"
READY_V1 = b"READY epaper-sidescreen v1 WS42TRI 400x300\n"


class SaveConfigTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "config.json"

    def read(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def test_creates_missing_file(self):
        gui.save_config(self.path, v2=dict(primary="total"))
        self.assertEqual(self.read(), {"v2": {"primary": "total"}})

    def test_keeps_other_keys(self):
        self.path.write_text(json.dumps({
            "_comment": "说明 中文", "port": "COM9", "interval": 7,
            "v2": {"enabled": True, "tm_file": "x.json", "mouse": True, "primary": "today", "heat_weeks": 5},
        }, ensure_ascii=False), encoding="utf-8")
        gui.save_config(self.path, v2=dict(primary="total", heat_weeks=8, mouse=False))
        data = self.read()
        self.assertEqual(data["_comment"], "说明 中文")
        self.assertEqual((data["port"], data["interval"]), ("COM9", 7))
        self.assertEqual(data["v2"], {"enabled": True, "tm_file": "x.json", "mouse": False,
                                      "primary": "total", "heat_weeks": 8})
        self.assertIn("说明 中文", self.path.read_text(encoding="utf-8"))   # UTF-8 原样，不转义
        self.assertFalse(self.path.with_name("config.json.tmp").exists())

    def test_null_v2_becomes_object(self):
        self.path.write_text('{"v2": null, "port": null}', encoding="utf-8")
        gui.save_config(self.path, v2=dict(heat_weeks=6))
        self.assertEqual(self.read(), {"v2": {"heat_weeks": 6}, "port": None})

    def test_broken_file_is_not_overwritten(self):
        self.path.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            gui.save_config(self.path, v2=dict(primary="total"))
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ not json")

    def test_top_level_keys_keep_everything_else(self):
        self.path.write_text(json.dumps({
            "_comment": "说明", "port": "COM9", "interval": 7,
            "v2": {"enabled": True, "primary": "today"},
        }, ensure_ascii=False), encoding="utf-8")
        gui.save_config(self.path, {"transport": "wifi", "wifi_addr": "192.168.1.50"})
        data = self.read()
        self.assertEqual((data["transport"], data["wifi_addr"]), ("wifi", "192.168.1.50"))
        self.assertEqual((data["_comment"], data["port"], data["interval"]), ("说明", "COM9", 7))
        self.assertEqual(data["v2"], {"enabled": True, "primary": "today"})     # 没动 v2
        gui.save_config(self.path, {"wifi_addr": "10.0.0.2"}, v2={"mouse": False})
        data = self.read()
        self.assertEqual(data["wifi_addr"], "10.0.0.2")
        self.assertEqual(data["transport"], "wifi")
        self.assertEqual(data["v2"], {"enabled": True, "primary": "today", "mouse": False})

    def test_top_level_only_does_not_create_v2_section(self):
        gui.save_config(self.path, {"transport": "serial"})
        self.assertEqual(self.read(), {"transport": "serial"})

    def test_broken_file_not_overwritten_by_top_level_save_either(self):
        self.path.write_text("[1, 2", encoding="utf-8")
        with self.assertRaises(ValueError):
            gui.save_config(self.path, {"transport": "wifi"})
        self.path.write_text("[1, 2]", encoding="utf-8")     # 合法 JSON 但不是对象
        with self.assertRaises(ValueError):
            gui.save_config(self.path, {"transport": "wifi"})
        self.assertEqual(self.path.read_text(encoding="utf-8"), "[1, 2]")

    def test_ota_token_is_a_normal_top_level_key(self):
        self.assertNotIn("ota_token", gui.SECRET_KEYS)
        gui.save_config(self.path, {"ota_token": OTA_TOKEN})
        self.assertEqual(host.load_config(self.path)["ota_token"], OTA_TOKEN)

    def test_password_keys_are_refused(self):
        for key in gui.SECRET_KEYS:
            with self.subTest(key=key), self.assertRaises(ValueError):
                gui.save_config(self.path, {key: SECRET})
        with self.assertRaises(ValueError):
            gui.save_config(self.path, v2={"pass": SECRET})
        self.assertFalse(self.path.exists())

    def test_new_keys_have_defaults_and_load_back(self):
        self.assertEqual((host.DEFAULT_CONFIG["transport"], host.DEFAULT_CONFIG["wifi_addr"]), ("serial", None))
        gui.save_config(self.path, {"transport": "wifi", "wifi_addr": "192.168.1.50"})
        cfg = host.load_config(self.path)
        self.assertEqual((cfg["transport"], cfg["wifi_addr"], cfg["interval"]), ("wifi", "192.168.1.50", 30))

    def test_saved_values_load_back_through_host(self):
        gui.save_config(self.path, v2=dict(primary="total", heat_weeks=9))
        opts = host.v2_options(host.load_config(self.path))
        self.assertEqual((opts["primary"], opts["heat_weeks"]), ("total", 9))


def drain_until(q, predicate, timeout=6.0):
    """收集 worker 事件直到 predicate(已收集事件列表) 为真；超时返回现有列表。"""
    seen, deadline = [], time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            seen.append(q.get(timeout=0.05))
        except queue.Empty:
            pass
        if predicate(seen):
            break
    return seen


def wait_for(cond, timeout=6.0):
    deadline = time.monotonic() + timeout
    while not cond():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.02)
    return True


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.events = queue.Queue()
        self.cfg = dict(host.DEFAULT_CONFIG, interval=1, baud=115200)
        self.mouse = FakeMouse(reading())

    def start(self, ser, mouse=True, open_error=None):
        def make_serial():
            if open_error:
                raise open_error
            return ser
        p = patch.object(host, "serial", SimpleNamespace(Serial=make_serial, SerialException=OSError))
        p.start()
        self.addCleanup(p.stop)
        opts = host.v2_options(self.cfg)
        opts["mouse"] = mouse
        self.w = HostWorker(self.cfg, "COM_TEST", self.events, tm_factory=lambda _p: FakeTm(snapshot()),
                                mouse_factory=lambda: self.mouse, now_fn=lambda: NOW, options=opts)
        self.addCleanup(self.stop_worker)
        self.w.start()

    def stop_worker(self):
        self.w.stop()
        self.w.join(10)

    def kinds_sent(self, ser, from_index=0):
        return [m["type"] for m in ser.writes[from_index:] if m.get("type") in dv.KINDS]

    def test_v2_session_pushes_all_blocks_and_stops_cleanly(self):
        ser = V2Serial(ready=READY_V2)
        self.start(ser)
        events = drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        self.assertEqual([e[1] for e in events if e[0] == "msg"], list(dv.KINDS))
        self.assertIn(("status", "v2", "已连接 v2"), events)
        self.assertEqual(self.kinds_sent(ser), list(dv.KINDS))
        self.w.stop()
        self.w.join(10)
        self.assertFalse(self.w.is_alive())
        rest = drain_until(self.events, lambda ev: any(e[0] == "done" for e in ev), timeout=2)
        self.assertIn(("done",), rest)
        self.assertGreaterEqual(ser.closed, 1)
        self.assertFalse(ser.is_open)
        self.assertTrue(self.mouse.stopped)

    def test_reset_resends_everything(self):
        ser = V2Serial(ready=READY_V2)
        self.start(ser)
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        n = len(ser.writes)
        self.w.request_reset()
        self.assertTrue(wait_for(lambda: len(self.kinds_sent(ser, n)) >= 5))
        self.assertEqual(self.kinds_sent(ser, n)[:5], list(dv.KINDS))

    def test_set_options_applies_live(self):
        ser = V2Serial(ready=READY_V2)
        self.start(ser)
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        n = len(ser.writes)
        self.w.request_options(primary="total", heat_weeks=8)
        self.assertTrue(wait_for(lambda: {"dash", "models", "heat"} <= set(self.kinds_sent(ser, n))))
        sent = ser.writes[n:]
        dash = next(m for m in sent if m.get("type") == "dash")
        self.assertEqual(dash["main"]["l"], "TOTAL")
        heat = next(m for m in sent if m.get("type") == "heat")
        self.assertEqual(heat["start"], dv.heat_window(NOW.date(), 8)[0].isoformat())
        self.assertNotIn("view", heat)
        n = len(ser.writes)
        self.w.request_options(calendar=True)
        self.assertTrue(wait_for(lambda: "heat" in self.kinds_sent(ser, n)))
        heat = next(m for m in ser.writes[n:] if m.get("type") == "heat")
        self.assertEqual(heat["view"], "cal")

    def test_mouse_disabled_never_touches_mouse_source(self):
        ser = V2Serial(ready=READY_V2)
        self.start(ser, mouse=False)
        events = drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        mouse = next(e[2] for e in events if e[0] == "msg" and e[1] == "mouse")
        self.assertEqual(mouse["st"], "na")

    def test_v1_board_reports_status_and_pushes_nothing(self):
        ser = V2Serial(reject_v2=True, ready=READY_V1)
        self.start(ser)
        events = drain_until(self.events, lambda ev: ("status", "v1", "已连接 v1（不支持）") in ev)
        self.assertIn(("status", "v1", "已连接 v1（不支持）"), events)
        time.sleep(1.3)   # 再过一个 tick，确认仍然不推送
        self.assertEqual(self.kinds_sent(ser), [])
        self.assertFalse([e for e in drain_until(self.events, lambda ev: False, 0.2) if e[0] == "msg"])

    def test_open_failure_reports_error_and_stop_is_clean(self):
        self.start(V2Serial(), open_error=OSError("port busy"))
        events = drain_until(self.events, lambda ev: any(e[:2] == ("status", "error") for e in ev))
        self.assertTrue(any(e[:2] == ("status", "error") for e in events))
        self.w.stop()
        self.w.join(10)
        self.assertFalse(self.w.is_alive())


class WifiHelperTests(unittest.TestCase):
    def test_format_wifi_status(self):
        f = gui.format_wifi_status
        self.assertEqual(f({"st": "connected", "ssid": "Home-2.4G", "ip": "192.168.1.50"}), "已连接 Home-2.4G · 192.168.1.50")
        self.assertEqual(f({"st": "off"}), "未配置")
        self.assertEqual(f({"st": "connecting", "ssid": "Home-2.4G"}), "连接中 Home-2.4G")
        self.assertIn("连接失败", f({"st": "failed", "ssid": "Home-2.4G"}))
        self.assertEqual(f(None), "未知")

    def test_wifi_url_and_addresses(self):
        self.assertEqual(gui.wifi_url(" 192.168.1.50 "), "tcp://192.168.1.50")
        self.assertEqual(gui.wifi_url("tcp://h:9"), "tcp://h:9")
        self.assertEqual(gui.addr_for_display("tcp://192.168.1.50"), "192.168.1.50")
        board = {"name": "epaper-sidescreen", "id": "a1b2c3", "ip": "192.168.1.50", "port": 7330, "fw": "1.3.0", "busy": False}
        self.assertEqual(gui.board_label(board), "epaper-sidescreen (a1b2c3) 192.168.1.50")
        self.assertEqual(gui.board_addr({**board, "port": 9000}), "192.168.1.50:9000")
        self.assertIn("[占用]", gui.board_label({**board, "busy": True}))

    def test_signal_and_error_text(self):
        self.assertEqual(gui.signal_text(-52), "-52 dBm（强）")
        self.assertEqual(gui.signal_text(-90), "-90 dBm（弱）")
        self.assertEqual(gui.signal_text(None), "--")
        self.assertIn("超时", gui.cmd_error_text("timeout"))
        self.assertIn("bad_field ssid", gui.cmd_error_text("bad_field ssid"))

    def test_format_screen(self):
        f = gui.format_screen
        self.assertEqual(f(False, "DIAG display stopped", None), ("屏幕：—", False))
        text, bad = f(True, "DIAG display stopped", datetime(2026, 10, 29, 23, 48, 5))
        self.assertTrue(bad)
        self.assertIn("EN（RST）复位键", text)
        self.assertEqual(f(True, None, datetime(2026, 10, 29, 23, 48, 5)), ("屏幕：上次刷新完成 23:48:05", False))
        self.assertIn("还没收到刷新记录", f(True, None, None)[0])


FAKE_RENDER = Path(__file__).resolve().parent / "fixtures" / "fake_render.py"
RENDER_WAIT_S = 10.0     # 等渲染子进程的上限（假渲染器起一个 Python 约 0.1 秒）


def fake_render_cmd(record: Path, mode: str = "ok") -> list[str]:
    return [sys.executable, str(FAKE_RENDER), "--record", str(record), "--mode", mode]


def read_records(record: Path) -> list[dict]:
    if not record.exists():
        return []
    return [json.loads(line) for line in record.read_text(encoding="utf-8").splitlines()]


def ppm_size(ppm: bytes) -> tuple[int, int]:
    _magic, w, h, _max = ppm.split(maxsplit=4)[:4]
    return int(w), int(h)


class PreviewHelperTests(unittest.TestCase):
    """预览的非界面部分：喂给渲染器的字节、调用约定（假渲染器子进程）、后台合并请求。"""

    def setUp(self):
        self.msgs = dv.build_all(snapshot(), reading(pct=68), NOW)
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.record = Path(self.dir.name) / "record.jsonl"

    def test_input_is_the_wire_bytes_in_send_order(self):
        data = gui.preview_input(self.msgs)
        self.assertEqual(data, b"".join(host.encode(self.msgs[k]) for k in dv.KINDS))
        partial = gui.preview_input({"heat": self.msgs["heat"], "dash": self.msgs["dash"]})
        self.assertEqual(partial, host.encode(self.msgs["dash"]) + host.encode(self.msgs["heat"]))
        self.assertEqual(gui.preview_input({}), b"")

    def test_paper_tint_matches_canvas_beige(self):
        from PIL import Image
        img = Image.new("RGB", (3, 1))
        img.putpixel((0, 0), (255, 255, 255))     # 固件预览的纸白
        img.putpixel((1, 0), (0, 0, 0))           # 黑墨
        img.putpixel((2, 0), (200, 20, 20))       # 红墨
        out = gui.tint_preview_paper(img)
        self.assertEqual(out.getpixel((0, 0)), (246, 245, 240))
        self.assertEqual(out.getpixel((1, 0)), (0, 0, 0))
        self.assertEqual(out.getpixel((2, 0)), (200, 20, 20))

    def test_too_long_message_is_skipped_like_the_pusher(self):
        huge = {"v": 2, "type": "models", "m": [["x" * 2000, "1M", 1]]}
        self.assertEqual(gui.preview_input({"models": huge, "dash": self.msgs["dash"]}),
                         host.encode(self.msgs["dash"]))

    def test_render_ok_feeds_stdin_and_returns_ppm(self):
        data = gui.preview_input(self.msgs)
        ppm, note = gui.render_preview(fake_render_cmd(self.record), data, online=True, timeout=RENDER_WAIT_S)
        self.assertEqual(note, "")
        self.assertEqual(ppm_size(ppm), (400, 300))
        rec = read_records(self.record)[0]
        self.assertEqual(rec["stdin"].encode("utf-8"), data)
        self.assertNotIn("--offline", rec["args"])

    def test_offline_flag(self):
        gui.render_preview(fake_render_cmd(self.record), b"", online=False, timeout=RENDER_WAIT_S)
        self.assertIn("--offline", read_records(self.record)[0]["args"])

    def test_rejected_lines_still_give_an_image_with_a_note(self):
        ppm, note = gui.render_preview(fake_render_cmd(self.record, "reject"), b"{}\n", True, RENDER_WAIT_S)
        self.assertIsNotNone(ppm)
        self.assertIn("固件会拒收", note)
        self.assertIn("bad_field p", note)

    def test_failure_timeout_and_missing_exe(self):
        ppm, note = gui.render_preview(fake_render_cmd(self.record, "fail"), b"", True, RENDER_WAIT_S)
        self.assertIsNone(ppm)
        self.assertIn("退出码 2", note)
        t0 = time.monotonic()
        ppm, note = gui.render_preview(fake_render_cmd(self.record, "hang"), b"", True, timeout=1.0)
        self.assertIsNone(ppm)
        self.assertIn("超时", note)
        self.assertLess(time.monotonic() - t0, RENDER_WAIT_S)
        ppm, note = gui.render_preview([str(Path(self.dir.name) / "nope.exe")], b"", True, 1.0)
        self.assertIsNone(ppm)
        self.assertIn("无法运行渲染器", note)

    def test_find_renderer(self):
        d = Path(self.dir.name)
        exe = d / gui.RENDER_EXE
        self.assertIsNone(gui.find_renderer([exe]))
        exe.write_bytes(b"x")
        self.assertEqual(gui.find_renderer([d / "missing.exe", exe]), exe)

    def test_background_renderer_coalesces_and_skips_repeats(self):
        gate, calls, events = __import__("threading").Event(), [], queue.Queue()

        def render(_cmd, data, online):
            calls.append((data, online))
            gate.wait(RENDER_WAIT_S)
            return b"P6 " + data, ""
        r = gui.PreviewRenderer(["x"], events, render_fn=render)
        self.assertTrue(r.submit(b"A", True))
        self.assertTrue(wait_for(lambda: calls))
        r.submit(b"B", True)                 # 第一次还在渲染：B 被 C 顶掉
        r.submit(b"C", False)
        gate.set()
        got = drain_until(events, lambda ev: len(ev) >= 2, RENDER_WAIT_S)
        self.assertEqual([e[1] for e in got], [b"P6 A", b"P6 C"])
        self.assertEqual(calls, [(b"A", True), (b"C", False)])
        self.assertTrue(wait_for(lambda: not r._busy))
        self.assertFalse(r.submit(b"C", False))   # 和上一次一样，不再渲染
        self.assertTrue(r.submit(b"C", True))

    def test_failed_render_can_be_retried(self):
        events = queue.Queue()
        r = gui.PreviewRenderer(["x"], events, render_fn=lambda *_a: (None, "坏了"))
        r.submit(b"A", True)
        self.assertEqual(drain_until(events, lambda ev: ev, RENDER_WAIT_S)[0], ("preview", None, "坏了"))
        self.assertTrue(wait_for(lambda: not r._busy))
        self.assertTrue(r.submit(b"A", True))
        drain_until(events, lambda ev: ev, RENDER_WAIT_S)


class RealRendererTests(unittest.TestCase):
    """编好的 epaper_render（firmware/test/preview/build.sh）在就测：和 preview.exe 对同样的行画出一样的图。"""

    def setUp(self):
        self.exe = gui.find_renderer()
        if self.exe is None:
            self.skipTest("epaper_render 没编译（firmware 目录运行 bash test/preview/build.sh）")
        self.msgs = dv.build_all(snapshot(), reading(pct=68), NOW)

    def test_renders_a_400x300_tricolour_screen(self):
        ppm, note = gui.render_preview([str(self.exe)], gui.preview_input(self.msgs), True, RENDER_WAIT_S)
        self.assertEqual(note, "")
        self.assertEqual(ppm_size(ppm), (400, 300))
        pixels = ppm[-400 * 300 * 3:]
        colours = {pixels[i:i + 3] for i in range(0, len(pixels), 3)}
        self.assertEqual(colours, {b"\xff\xff\xff", b"\x00\x00\x00", b"\xc8\x14\x14"})
        offline, _ = gui.render_preview([str(self.exe)], gui.preview_input(self.msgs), False, RENDER_WAIT_S)
        self.assertNotEqual(ppm, offline)                  # 离线图标

    def test_weather_page_from_open_meteo_body(self):
        body = adelaide_body()
        ppm, note = gui.render_weather([str(self.exe)], body, "上海", RENDER_WAIT_S)
        if ppm is None and "太旧" in note:
            self.skipTest("epaper_render 还不支持 --weather，请重新编译")
        self.assertEqual(note, "")
        self.assertEqual(ppm_size(ppm), (400, 300))
        pixels = ppm[-400 * 300 * 3:]
        self.assertEqual({pixels[i:i + 3] for i in range(0, len(pixels), 3)}, {b"\xff\xff\xff", b"\x00\x00\x00", b"\xc8\x14\x14"})
        again, _ = gui.render_weather([str(self.exe)], body, "上海", RENDER_WAIT_S)
        self.assertEqual(ppm, again)
        other, _ = gui.render_weather([str(self.exe)], body, "Adelaide", RENDER_WAIT_S)
        self.assertNotEqual(ppm, other)                              # 地名画在左上角
        ppm, note = gui.render_weather([str(self.exe)], b'{"current": {}}', "x", RENDER_WAIT_S)
        self.assertIsNone(ppm)
        self.assertIn("解析失败", note)

    def test_same_image_as_the_offline_preview_tool(self):
        preview_exe = self.exe.with_name("preview.exe")
        if not preview_exe.is_file():
            self.skipTest("preview.exe 没编译")
        import subprocess
        with tempfile.TemporaryDirectory(dir=self.exe.parent) as d:
            lines = Path(d) / "gui_lines.txt"
            lines.write_bytes(gui.preview_input(self.msgs))
            rel_d = Path(d).relative_to(gui.FIRMWARE_DIR).as_posix()
            subprocess.run([str(preview_exe), rel_d, "1", str(lines)], capture_output=True, timeout=60,
                           cwd=str(gui.FIRMWARE_DIR))
            want = (Path(d) / "gui_lines.ppm").read_bytes()
        ppm, _ = gui.render_preview([str(self.exe)], gui.preview_input(self.msgs), True, RENDER_WAIT_S)
        self.assertEqual(ppm, want)


class WorkerWifiTests(unittest.TestCase):
    """HostWorker 的 WiFi 部分：USB 串口上的命令流、WIFI 行事件、tcp 会话。"""

    def setUp(self):
        self.events = queue.Queue()
        self.cfg = dict(host.DEFAULT_CONFIG, interval=1, baud=115200)
        self.ser = WifiSerial()

    def start(self, port="COM_TEST", ser=None, open_error=None, real_serial=False):
        ser = ser or self.ser
        if not real_serial:
            def make_serial():
                if open_error:
                    raise open_error
                return ser
            p = patch.object(host, "serial", SimpleNamespace(Serial=make_serial, SerialException=OSError))
            p.start()
            self.addCleanup(p.stop)
        opts = host.v2_options(self.cfg)
        opts["mouse"] = False
        self.w = HostWorker(self.cfg, port, self.events, tm_factory=lambda _p: FakeTm(snapshot()),
                                now_fn=lambda: NOW, options=opts)
        self.addCleanup(self.stop_worker)
        self.w.start()

    def stop_worker(self):
        self.w.stop()
        self.w.join(10)

    def cmd_event(self, tag, timeout=8):
        seen = drain_until(self.events, lambda ev: any(e[:2] == ("cmd", tag) for e in ev), timeout)
        return next((e[2] for e in seen if e[:2] == ("cmd", tag)), None), seen

    def test_serial_v2_reports_link_and_probes_wifi_status_once(self):
        self.start()
        res, seen = self.cmd_event("auto_status")
        self.assertTrue(res["ok"])
        self.assertEqual(res["status"]["ip"], "192.168.1.50")
        self.assertIn(("link", "serial", "v2"), seen)
        self.assertTrue(any(e[:3] == ("wifi", "status", WifiSerial.STATUS) for e in seen))
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        time.sleep(1.2)     # another tick: no second probe
        self.assertEqual(sum(m.get("type") == "wifi_status" for m in self.ser.writes), 1)

    def test_scan_result_event_and_pushes_continue(self):
        self.start()
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        n = len(self.ser.writes)
        self.w.request_command("scan", {"v": 2, "type": "wifi_scan"}, 10)
        res, _ = self.cmd_event("scan")
        self.assertTrue(res["ok"])
        self.assertEqual([x["ssid"] for x in res["scan"]], ["Home-2.4G", "Cafe"])
        scans = [m for m in self.ser.writes[n:] if m.get("type") == "wifi_scan"]
        self.assertEqual(len(scans), 1)          # 后台自动整图推送可能插在中间，但扫描命令只发一次
        self.w.request_reset()
        self.assertTrue(wait_for(lambda: len([m for m in self.ser.writes[n:] if m.get("type") in dv.KINDS]) >= 5))

    def test_set_and_clear_commands(self):
        self.start()
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        self.w.request_command("set", {"v": 2, "type": "wifi_set", "ssid": "Home-2.4G", "pass": SECRET}, 5)
        res, _ = self.cmd_event("set")
        self.assertTrue(res["ok"])
        sent = next(m for m in self.ser.writes if m.get("type") == "wifi_set")
        self.assertEqual((sent["ssid"], sent["pass"]), ("Home-2.4G", SECRET))
        self.w.request_command("clear", {"v": 2, "type": "wifi_clear"}, 5)
        res, _ = self.cmd_event("clear")
        self.assertTrue(res["ok"])
        self.ser.mode["reset_settings"] = "err:bad_field x"
        self.w.request_command("reset", {"v": 2, "type": "reset_settings"}, 5)
        res, _ = self.cmd_event("reset")
        self.assertEqual((res["ok"], res["err"]), (False, "bad_field x"))

    def test_unanswered_command_times_out_without_stalling_pushes(self):
        self.start()
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        n = len(self.ser.writes)
        self.ser.mode["wifi_scan"] = "silent"
        t0 = time.monotonic()
        self.w.request_command("scan", {"v": 2, "type": "wifi_scan"}, 0.5)
        res, _ = self.cmd_event("scan", timeout=4)
        self.assertEqual((res["ok"], res["err"]), (False, "timeout"))
        self.assertLess(time.monotonic() - t0, 3)
        self.w.request_reset()
        self.assertTrue(wait_for(lambda: len([m for m in self.ser.writes[n:] if m.get("type") in dv.KINDS]) >= 5))

    def test_command_without_connection_reports_not_connected(self):
        self.start(open_error=OSError("port busy"))
        drain_until(self.events, lambda ev: any(e[:2] == ("status", "error") for e in ev))
        self.w.request_command("scan", {"v": 2, "type": "wifi_scan"}, 2)
        res, _ = self.cmd_event("scan")
        self.assertEqual((res["ok"], res["err"]), (False, "not_connected"))

    def test_password_never_logged_by_the_worker(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.DEBUG)
        root = logging.getLogger()
        old = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old)
        self.start()
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        self.w.request_command("set", {"v": 2, "type": "wifi_set", "ssid": "Home-2.4G", "pass": SECRET}, 5)
        self.cmd_event("set")
        self.ser.mode["wifi_set"] = "err:bad_field pass"
        self.w.request_command("set", {"v": 2, "type": "wifi_set", "ssid": "Home-2.4G", "pass": SECRET}, 5)
        self.cmd_event("set")
        self.assertNotIn(SECRET, stream.getvalue())
        self.assertIn("wifi_set", stream.getvalue())      # 记了命令类型，没记内容

    def test_tcp_session_has_no_wifi_probe_and_reports_tcp_link(self):
        board = FakeBoard()
        self.addCleanup(board.close)
        self.start(port=board.url, real_serial=True)
        events = drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5, timeout=10)
        self.assertIn(("status", "v2", "已连接 v2"), events)
        self.assertIn(("link", "tcp", "v2"), events)
        # "msg" 在发出时就报，假板子读到最后一行可能稍晚一点
        self.assertTrue(wait_for(lambda: len([m for m in board.received if m["type"] in dv.KINDS]) >= 5, 3))
        self.assertEqual([m["type"] for m in board.received if m["type"] in dv.KINDS], list(dv.KINDS))
        self.assertFalse(any(m["type"] == "wifi_status" for m in board.received))

    def test_serial_v2_auto_pairs_once_without_logging_the_token(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.setLevel(logging.DEBUG)
        root = logging.getLogger()
        old = root.level
        root.addHandler(handler)
        root.setLevel(logging.DEBUG)
        self.addCleanup(root.removeHandler, handler)
        self.addCleanup(root.setLevel, old)
        self.start()
        res, seen = self.cmd_event("auto_pair")
        self.assertTrue(res["ok"])
        self.assertEqual(res["pair"], {"type": "pair", "token": OTA_TOKEN, "id": "a1b2c3"})
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5)
        time.sleep(1.2)     # another tick: no second pair
        self.assertEqual(sum(m.get("type") == "pair" for m in self.ser.writes), 1)
        self.assertNotIn(OTA_TOKEN, stream.getvalue())

    def test_tcp_ota_reports_progress_and_nothing_else_is_sent_during_transfer(self):
        board = FakeBoard(ready=READY_V2 + FW_LINE)
        self.addCleanup(board.close)
        self.start(port=board.url, real_serial=True)
        events = drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5 and ("fw", "1.3.1") in ev,
                             timeout=10)
        self.assertIn(("fw", "1.3.1"), events)
        image = fw_image(200000)
        self.w.request_ota(image, OTA_TOKEN)
        events = drain_until(self.events, lambda ev: any(e[:2] == ("ota", "done") for e in ev), timeout=15)
        done = next(e[2] for e in events if e[:2] == ("ota", "done"))
        self.assertTrue(done["ok"], done)
        self.assertEqual(board.image, image)
        self.assertEqual(board.junk, 0)
        types = [m["type"] for m in board.received]
        self.assertEqual(types[-1], "ota_begin")          # 传输期间没有推送、ping 或命令
        progress = [e[2:] for e in events if e[:2] == ("ota", "progress")]
        self.assertEqual(progress[-1], (200000, 200000))
        self.assertLessEqual(len(progress), 22)            # 约每 5% 一次
        self.assertGreaterEqual(len(progress), 10)
        rest = drain_until(self.events, lambda ev: ("status", "connecting", "板子重启中，稍后自动重连…") in ev, timeout=5)
        self.assertIn(("fw", None), rest)
        self.assertIn(("status", "connecting", "板子重启中，稍后自动重连…"), rest)

    def test_ota_with_bad_file_or_no_connection(self):
        board = FakeBoard()
        self.addCleanup(board.close)
        self.start(port=board.url, real_serial=True)
        drain_until(self.events, lambda ev: sum(e[0] == "msg" for e in ev) >= 5, timeout=10)
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        junk = Path(d.name) / "notes.bin"
        junk.write_bytes(b"not firmware")
        self.w.request_ota(str(junk), OTA_TOKEN)
        events = drain_until(self.events, lambda ev: any(e[:2] == ("ota", "done") for e in ev))
        self.assertEqual(next(e[2] for e in events if e[:2] == ("ota", "done"))["err"], "bad_image")
        self.assertFalse(any(m["type"] == "ota_begin" for m in board.received))

    def test_ota_on_usb_serial_is_refused(self):
        self.start()
        self.cmd_event("auto_pair")
        self.w.request_ota(fw_image(), OTA_TOKEN)
        events = drain_until(self.events, lambda ev: any(e[:2] == ("ota", "done") for e in ev))
        self.assertEqual(next(e[2] for e in events if e[:2] == ("ota", "done"))["err"], "tcp_only")
        self.assertFalse(any(m.get("type") == "ota_begin" for m in self.ser.writes))

    def test_tcp_unreachable_reports_connect_error(self):
        import socket
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        self.start(port=f"tcp://127.0.0.1:{port}", real_serial=True)
        events = drain_until(self.events, lambda ev: any(e[:2] == ("status", "error") for e in ev), timeout=10)
        err = next(e for e in events if e[:2] == ("status", "error"))
        self.assertIn("无法连接 tcp://127.0.0.1", err[2])

    def test_tcp_fault_and_refresh_lines_become_events(self):
        board = FakeBoard(ready=READY_V2 + FAULT_LINES + REFRESH_LINE.encode() + b"\n")
        self.addCleanup(board.close)
        self.start(port=board.url, real_serial=True)
        events = drain_until(self.events, lambda ev: any(e[0] == "fault" and "display stopped" in e[1] for e in ev)
                             and any(e[0] == "refreshed" for e in ev), timeout=10)   # 先到的是 "DIAG epd fault ..." 那一行
        fault = next(e for e in events if e[0] == "fault" and "display stopped" in e[1])
        self.assertIn("display stopped", fault[1])
        self.assertIsInstance(next(e for e in events if e[0] == "refreshed")[1], datetime)
        board.drop_clients()        # 板子重启：连接断开，故障随连接清掉
        events = drain_until(self.events, lambda ev: ("fault", None) in ev, timeout=10)
        self.assertIn(("fault", None), events)


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ADELAIDE = {"on": True, "place": "Adelaide", "lat": -34.9287, "lon": 138.5986, "after_min": 10}


def adelaide_body() -> bytes:
    return (FIXTURES / "open_meteo_adelaide.json").read_bytes()


class WeatherPreviewHelperTests(unittest.TestCase):
    """天气页预览的非界面部分：请求地址、10 分钟缓存、假渲染器、后台线程（不联网）。"""

    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.record = Path(self.dir.name) / "record.jsonl"

    def test_forecast_url_is_the_one_the_firmware_builds(self):
        src = gui.FIRMWARE_DIR / "src" / "weather_parse.cpp"
        if not src.is_file():
            self.skipTest("没有固件源码")
        text = src.read_text(encoding="utf-8")
        body = text[text.index("bool requestUrl"):]
        fmt = "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', body[:body.index("lat, lon")]))
        self.assertEqual(weather.forecast_url(-34.9287, 138.5986), fmt.replace("%.4f", "{}").format("-34.9287", "138.5986"))

    def test_forecast_cache_is_per_city_and_expires(self):
        urls, now = [], [100.0]

        def fetch(url, timeout):
            urls.append(url)
            return b"{}"

        cache = weather.ForecastCache(fetch, clock=lambda: now[0], ttl=600)
        cache.get(-34.9287, 138.5986)
        cache.get(-34.9287, 138.5986)
        self.assertEqual(len(urls), 1)
        cache.get(31.23, 121.47)                                    # 换城市：重新拉
        self.assertEqual(len(urls), 2)
        cache.get(31.23, 121.47)
        now[0] += 599
        cache.get(31.23, 121.47)
        self.assertEqual(len(urls), 2)
        now[0] += 2                                                 # 超过 10 分钟
        cache.get(31.23, 121.47)
        self.assertEqual(len(urls), 3)
        cache.get(31.23, 121.47, force=True)
        self.assertEqual(len(urls), 4)

    def test_render_weather_feeds_body_and_place(self):
        ppm, note = gui.render_weather(fake_render_cmd(self.record), b'{"a":1}', "上海", RENDER_WAIT_S)
        self.assertEqual((note, ppm_size(ppm)), ("", (400, 300)))
        rec = read_records(self.record)[0]
        self.assertEqual(rec["args"][-2:], ["--weather", "上海"])
        self.assertEqual(rec["stdin"], '{"a":1}')

    def test_render_weather_failures(self):
        ppm, note = gui.render_weather(fake_render_cmd(self.record, "usage"), b"{}", "x", RENDER_WAIT_S)
        self.assertIsNone(ppm)
        self.assertIn("太旧", note)
        self.assertIn("build.sh", note)
        ppm, note = gui.render_weather(fake_render_cmd(self.record, "parse"), b"{}", "x", RENDER_WAIT_S)
        self.assertIsNone(ppm)
        self.assertIn("解析失败", note)
        ppm, note = gui.render_weather(fake_render_cmd(self.record, "fail"), b"{}", "x", RENDER_WAIT_S)
        self.assertIn("退出码 2", note)

    def wait_event(self, q, timeout=RENDER_WAIT_S):
        return q.get(timeout=timeout)

    def test_previewer_fetches_once_per_city_and_reports(self):
        q, urls = queue.Queue(), []

        def fetch(url, timeout):
            urls.append(url)
            return b"{}"

        pv = gui.WeatherPreviewer(fake_render_cmd(self.record), q, fetch=fetch)
        pv.request(ADELAIDE)
        ev = self.wait_event(q)
        self.assertEqual((ev[0], ppm_size(ev[1]), ev[2]), ("wxpreview", (400, 300), ""))
        pv.request(ADELAIDE)
        self.assertIsNotNone(self.wait_event(q)[1])
        self.assertEqual(len(urls), 1)                              # 第二次用缓存
        self.assertIn("latitude=-34.9287&longitude=138.5986", urls[0])
        self.assertEqual(len(read_records(self.record)), 2)

    def test_previewer_no_city_failure_and_missing_renderer(self):
        q = queue.Queue()
        pv = gui.WeatherPreviewer(fake_render_cmd(self.record), q, fetch=lambda u, t: b"{}")
        pv.request(None)
        self.assertEqual(q.get_nowait(), ("wxpreview", None, gui.WX_PREVIEW_NO_CITY))
        pv.request({**ADELAIDE, "lat": None, "lon": None})
        self.assertIn("没有设置城市", q.get_nowait()[2])

        def boom(url, timeout):
            raise OSError("timed out")

        pv = gui.WeatherPreviewer(fake_render_cmd(self.record), q, fetch=boom)
        pv.request(ADELAIDE)
        ev = self.wait_event(q)
        self.assertIsNone(ev[1])
        self.assertIn("拉取天气失败", ev[2])
        self.assertIn("timed out", ev[2])
        self.assertEqual(read_records(self.record), [])             # 没拿到数据就不跑渲染器
        gui.WeatherPreviewer(None, q).request(ADELAIDE)
        self.assertIn("build.sh", q.get_nowait()[2])


class FakeReg:
    """winreg 的替身：一个 dict 当 Run 键。"""
    HKEY_CURRENT_USER = "HKCU"
    REG_SZ = 1

    def __init__(self, fail=False):
        self.values: dict[str, str] = {}
        self.fail = fail

    class _Key:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, root, path):
        return self._Key()

    def CreateKey(self, root, path):
        if self.fail:
            raise PermissionError("denied")
        return self._Key()

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name], self.REG_SZ

    def SetValueEx(self, key, name, _r, _t, value):
        self.values[name] = value

    def DeleteValue(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        del self.values[name]


class AutostartTests(unittest.TestCase):
    def test_command_uses_pythonw_and_tray_flag(self):
        with tempfile.TemporaryDirectory() as d:
            py = Path(d) / "python.exe"
            py.write_bytes(b"")
            (Path(d) / "pythonw.exe").write_bytes(b"")
            cmd = tray.autostart_command(py, Path(r"C:\x\host\gui.py"))
        self.assertEqual(cmd, f'"{Path(d) / "pythonw.exe"}" "C:\\x\\host\\gui.py" --tray')
        # 没有 pythonw.exe 时照用原来的解释器
        self.assertTrue(tray.autostart_command(Path(r"C:\nope\python.exe"), Path("g.py")).startswith('"C:\\nope\\python.exe"'))

    def test_registry_value_on_and_off(self):
        reg = FakeReg()
        a = tray.RegistryAutostart(reg, command_fn=lambda: "CMD")
        self.assertFalse(a.enabled())
        a.set(True)
        self.assertEqual(reg.values, {tray.AUTOSTART_NAME: "CMD"})
        self.assertTrue(a.enabled())
        a.set(False)
        a.set(False)          # 已经没有了也不报错
        self.assertFalse(a.enabled())


if __name__ == "__main__":
    unittest.main()
