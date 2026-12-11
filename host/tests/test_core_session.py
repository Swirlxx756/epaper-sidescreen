"""core.session 无界面会话状态机：worker 事件派发 / 配置记忆 / 推送请求。"""
from __future__ import annotations

import queue
import sys
import tempfile
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
if str(HOST) not in sys.path:
    sys.path.insert(0, str(HOST))

import epaper_host as host  # noqa: E402
from core.session import HostSession  # noqa: E402


class _FakeWorker:
    def __init__(self, cfg, port, events, **kwargs):
        self.cfg = cfg
        self.port = port
        self.events = events
        self.options = kwargs.get("options") or {}
        self.started = False
        self.stopped = False
        self.commands = []
        self.joined = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def join(self, timeout=None):
        self.joined = True

    def request_command(self, tag, msg, timeout=5.0):
        self.commands.append((tag, msg, timeout))

    def request_options(self, **opts):
        self.options.update(opts)

    def request_reset(self):
        self.reset = True

    def request_weather(self, opts):
        self.weather = opts

    def request_studio(self, **kw):
        self.studio = kw

    def request_ota(self, image, token):
        self.ota = (image, token)


class HostSessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "config.json"
        cfg = dict(host.DEFAULT_CONFIG)
        cfg["transport"] = "serial"
        cfg["port"] = None
        cfg["wifi_addr"] = None
        self.cfg = cfg

    def make(self, **kw):
        holder = {}

        def factory(cfg, port, events, **kwargs):
            holder["worker"] = _FakeWorker(cfg, port, events, **kwargs)
            return holder["worker"]

        session = HostSession(self.cfg, self.tmp, worker_factory=factory, ports_fn=lambda: [], **kw)
        return session, holder

    def test_start_stop_and_join(self):
        session, holder = self.make()
        self.assertTrue(session.start_worker(None))
        worker = holder["worker"]
        self.assertTrue(worker.started)
        self.assertEqual(session.status[0], "connecting")
        self.assertTrue(session.stop_worker())
        self.assertTrue(worker.stopped)
        self.assertEqual(session.status[0], "connecting")
        session.join_worker(0.1)
        self.assertTrue(worker.joined)

    def test_poll_dispatches_events(self):
        session, holder = self.make()
        session.start_worker(None)
        seen = {"status": [], "msgs": [], "links": [], "done": 0}
        session.on_status = lambda s, t: seen["status"].append((s, t))
        session.on_msg = lambda k, m, t: seen["msgs"].append((k, m))
        session.on_link = lambda a, b: seen["links"].append((a, b))
        session.on_done = lambda: seen.__setitem__("done", seen["done"] + 1)

        session.events.put(("status", "v2", "已连接 v2"))
        session.events.put(("link", "tcp", "v2"))
        session.events.put(("msg", "dash", {"main": {"tok": "1.0B"}}, None))
        changed = session.poll()
        self.assertTrue(changed["status"] and changed["link"] and changed["data"])
        self.assertEqual(session.status, ("v2", "已连接 v2"))
        self.assertEqual(session.link_info, ("tcp", "v2"))
        self.assertIn("dash", session.msgs)
        self.assertIn("dash", session.msg_times)
        self.assertTrue(session.can_send_page)
        self.assertEqual(len(seen["status"]), 1)
        self.assertEqual(len(seen["msgs"]), 1)

        session.events.put(("cmd", "page", {"ok": True}))
        session.events.put(("refreshed", None))
        session.poll()
        self.assertTrue(session.msg_times)
        session.events.put(("done",))
        session.poll()
        self.assertIsNone(session.worker)
        self.assertEqual(seen["done"], 1)
        self.assertFalse(session.can_send_page)

    def test_requests_are_forwarded(self):
        session, holder = self.make()
        session.start_worker(None)
        worker = holder["worker"]
        self.assertTrue(session.send_command("page", {"v": 2, "type": "page", "p": "auto"}, 7))
        self.assertEqual(worker.commands[0][0], "page")
        session.request_options(primary="total")
        self.assertEqual(worker.options["primary"], "total")
        session.request_reset()
        self.assertTrue(worker.reset)
        session.request_weather({"on": True})
        self.assertEqual(worker.weather, {"on": True})
        session.request_studio(page="studio")
        self.assertEqual(worker.studio, {"page": "studio"})
        session.request_ota(b"fw", "tok")
        self.assertEqual(worker.ota, (b"fw", "tok"))

    def test_missing_explicit_config_does_not_fall_back_to_default_file(self):
        missing = self.tmp.parent / "new-config.json"
        self.assertFalse(missing.exists())
        session = HostSession(None, missing, worker_factory=lambda *a, **k: _FakeWorker(*a, **k),
                              ports_fn=lambda: [])
        self.assertEqual(session.config_path, missing)
        self.assertIsNone(session.cfg.get("port"))
        self.assertEqual(session.cfg.get("transport"), host.DEFAULT_CONFIG["transport"])

    def test_broken_config_logs_load_error(self):
        self.tmp.write_text("{ not json", encoding="utf-8")
        with self.assertLogs("epaper_host.session", level="ERROR") as logs:
            session = HostSession(None, self.tmp, worker_factory=lambda *a, **k: _FakeWorker(*a, **k),
                                  ports_fn=lambda: [])
        self.assertTrue(session.load_error)
        self.assertTrue(any("使用默认值" in line for line in logs.output))

    def test_image_mode_by_firmware(self):
        session, _ = self.make()
        self.assertFalse(session.image_mode())
        session.fw_version = "1.9.0"
        self.assertTrue(session.image_mode())
        session.fw_version = "1.8.2"
        self.assertFalse(session.image_mode(probe=False))
        session.img_mode_probe = True
        session.fw_version = None
        self.assertTrue(session.image_mode())
        self.assertFalse(session.image_mode(probe=False))


if __name__ == "__main__":
    unittest.main()
