"""上位机 GUI 的非界面逻辑测试：配置保存、摘要格式化、日志队列、后台会话（假串口）。
不导入 tkinter，不打开真实串口，不碰鼠标 HID。"""
import json
import logging
import queue
import sys
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dashboard_v2 as dv
import epaper_host as host
import gui
from test_dashboard_v2 import NOW, FakeMouse, FakeTm, V2Serial, reading, snapshot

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
        gui.save_v2_config(self.path, primary="total")
        self.assertEqual(self.read(), {"v2": {"primary": "total"}})

    def test_keeps_other_keys(self):
        self.path.write_text(json.dumps({
            "_comment": "说明 中文", "port": "COM9", "interval": 7,
            "v2": {"enabled": True, "tm_file": "x.json", "mouse": True, "primary": "today", "heat_weeks": 5},
        }, ensure_ascii=False), encoding="utf-8")
        gui.save_v2_config(self.path, primary="total", heat_weeks=8, mouse=False)
        data = self.read()
        self.assertEqual(data["_comment"], "说明 中文")
        self.assertEqual((data["port"], data["interval"]), ("COM9", 7))
        self.assertEqual(data["v2"], {"enabled": True, "tm_file": "x.json", "mouse": False,
                                      "primary": "total", "heat_weeks": 8})
        self.assertIn("说明 中文", self.path.read_text(encoding="utf-8"))   # UTF-8 原样，不转义
        self.assertFalse(self.path.with_name("config.json.tmp").exists())

    def test_null_v2_becomes_object(self):
        self.path.write_text('{"v2": null, "port": null}', encoding="utf-8")
        gui.save_v2_config(self.path, heat_weeks=6)
        self.assertEqual(self.read(), {"v2": {"heat_weeks": 6}, "port": None})

    def test_broken_file_is_not_overwritten(self):
        self.path.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ValueError):
            gui.save_v2_config(self.path, primary="total")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{ not json")

    def test_saved_values_load_back_through_host(self):
        gui.save_v2_config(self.path, primary="total", heat_weeks=9)
        opts = host.v2_options(host.load_config(self.path))
        self.assertEqual((opts["primary"], opts["heat_weeks"]), ("total", 9))


class SummaryTests(unittest.TestCase):
    def setUp(self):
        self.msgs = dv.build_all(snapshot(), reading(pct=68, charging=True), NOW)
        self.text = "\n".join(gui.format_summary(self.msgs))

    def test_empty_says_not_pushed(self):
        text = "\n".join(gui.format_summary({}))
        self.assertEqual(text.count("尚未推送"), 5)

    def test_token_lines(self):
        dash = self.msgs["dash"]
        self.assertIn(f"今日（主）  {dash['main']['tok']} tokens  {dash['main']['cost']}", self.text)
        self.assertIn(f"累计（副）  {dash['alt']['tok']} tokens", self.text)
        self.assertIn(dash["time"], self.text)

    def test_primary_total_swaps_roles(self):
        msgs = dv.build_all(snapshot(), reading(), NOW, primary="total")
        text = "\n".join(gui.format_summary(msgs))
        self.assertIn("累计（主）", text)
        self.assertIn("今日（副）", text)
        self.assertIn("（累计）", text)   # 模型段标题

    def test_mouse_line(self):
        self.assertIn("电量 68% · 充电中", self.text)
        off = {"dash": {}, "mouse": {"v": 2, "type": "mouse", "st": "off"}}
        self.assertIn("鼠标已关机", "\n".join(gui.format_summary(off)))

    def test_quota_line_per_provider(self):
        for p in self.msgs["quota"]["p"]:
            line = next(ln for ln in self.text.splitlines() if ln.strip().startswith(p["n"]))
            for it in p.get("i", []):
                self.assertIn(f"{it['l']} {it['left']}%", line)
            if p.get("bal"):
                self.assertIn(f"余额 {p['bal']}", line)
            for t in p.get("txt", []):
                self.assertIn(t["s"], line)

    def test_quota_format_example(self):
        quota = {"p": [{"n": "Claude", "plan": "Max", "i": [{"l": "5h", "left": 62}, {"l": "Wk", "left": None}],
                        "txt": [{"s": "C/G 5%/64%", "w": 1}]},
                       {"n": "DeepSeek", "plan": "PAYG", "bal": "¥38.66", "st": "stale"}]}
        lines = gui.format_summary({"quota": quota})
        joined = "\n".join(lines)
        self.assertIn("Claude (Max)    5h 62% / Wk --    C/G 5%/64% !", joined)
        self.assertIn("DeepSeek (PAYG)    余额 ¥38.66    [数据偏旧]", joined)

    def test_models_and_heat(self):
        for name, tok, pct in self.msgs["models"]["m"]:
            self.assertIn(f"{name}    {tok}    {pct}%", self.text)
        heat = self.msgs["heat"]
        self.assertIn(f"{heat['start']} ~ {heat['end']} · 活跃 {heat['active']} 天", self.text)

    def test_no_data_state(self):
        msgs = dv.build_all(None, None, NOW)
        text = "\n".join(gui.format_summary(msgs))
        self.assertIn("无数据", text)


class LogHandlerTests(unittest.TestCase):
    def test_collects_records_from_other_threads_and_detaches(self):
        h = gui.QueueLogHandler()
        gui.attach_log_handler(h)
        self.addCleanup(gui.detach_log_handler, h)
        import threading
        t = threading.Thread(target=lambda: logging.getLogger("epaper_host").info("hello 你好"))
        t.start()
        t.join()
        logging.getLogger("mouse_rapoo").warning("mouse warn")
        logging.getLogger("tm_source").error("tm err")
        logging.getLogger("unrelated").error("ignored")
        items = h.drain()
        self.assertEqual([lv for lv, _ in items], [logging.INFO, logging.WARNING, logging.ERROR])
        self.assertIn("hello 你好", items[0][1])
        self.assertEqual(h.drain(), [])
        gui.detach_log_handler(h)
        logging.getLogger("epaper_host").warning("after detach")
        self.assertEqual(h.drain(), [])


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
        self.w = gui.HostWorker(self.cfg, "COM_TEST", self.events, tm_factory=lambda _p: FakeTm(snapshot()),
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


if __name__ == "__main__":
    unittest.main()
