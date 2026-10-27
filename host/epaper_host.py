#!/usr/bin/env python3
"""ESP32 e-paper side screen - PC host.

Collects system stats + AI token usage (via tokscale or ccusage) and pushes one
protocol-v1 JSON line over USB serial every N seconds.

  python epaper_host.py                 # auto-detect port, run forever
  python epaper_host.py --port COM5     # fixed port
  python epaper_host.py --dry-run --once
  python epaper_host.py --list-ports
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

import psutil

try:
    import serial
    from serial.tools import list_ports
except ImportError:  # only needed when actually talking to the board
    serial = None
    list_ports = None

log = logging.getLogger("epaper_host")

MAX_LINE = 1024
BAUD = 115200

DEFAULT_CONFIG = {
    "port": None,              # null = auto-detect
    "baud": BAUD,
    "interval": 10,            # seconds between stats messages
    "token_source": "tokscale",  # "tokscale" (all tools + Claude limits) or "ccusage"
    "token_interval": 60,      # seconds between token refreshes
    "token_timeout": 45,       # seconds before a CLI call is abandoned
    "tokscale_cmd": None,      # null = tokscale on PATH, else Token Monitor's bundled exe
    "tokscale_clients": None,  # null = all tools; e.g. "claude" or "claude,codex"
    "limits_interval": 180,    # seconds between `tokscale usage` (network) calls
    "ccusage_cmd": None,       # null = find ccusage(.cmd) on PATH
    "disk": None,              # null = system drive
    "gpu": True,               # query nvidia-smi if available
}

# USB vendor IDs used for auto-detection, in priority order.
VID_ESP32_NATIVE = 0x303A  # Espressif native USB (ESP32-S3)
VID_WCH = 0x1A86           # CH340 / CH343 / CH9102
VID_SILABS = 0x10C4        # CP210x
VID_PRIORITY = {VID_ESP32_NATIVE: 0, VID_WCH: 1, VID_SILABS: 1}

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------
def compact(n: float, units=("", "K", "M", "B", "T"), always_decimal=True) -> str:
    """145_900_000 -> '145.9M', 3300 -> '3.3K', 512 -> '512'."""
    u = 0
    while abs(n) >= 1000 and u < len(units) - 1:
        n /= 1000
        u += 1
    decimals = 0 if u == 0 or (not always_decimal and round(abs(n), 1) >= 100) else 1
    if round(abs(n), decimals) >= 1000 and u < len(units) - 1:  # 999.96K -> 1.0M
        n /= 1000
        u += 1
        decimals = 0 if not always_decimal and abs(n) >= 100 else 1
    return f"{n:.{decimals}f}{units[u]}"


def fmt_rate(bytes_per_sec: float) -> str:
    """Network speed in B/s -> '120K', '3.4M', '0'."""
    return compact(max(0.0, bytes_per_sec), ("", "K", "M", "G", "T"), always_decimal=False)


def r2(x) -> float | None:
    return round(float(x), 2) if isinstance(x, (int, float)) else None


# ---------------------------------------------------------------------------
# System stats
# ---------------------------------------------------------------------------
class SystemCollector:
    def __init__(self, disk: str | None, gpu: bool):
        self.disk = disk or (os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/")
        self.nvidia_smi = shutil.which("nvidia-smi") if gpu else None
        psutil.cpu_percent(None)  # prime: first call always returns 0
        self._net_prev = self._net_sample()

    @staticmethod
    def _net_sample():
        c = psutil.net_io_counters()
        return time.monotonic(), c.bytes_sent, c.bytes_recv

    def _net(self) -> tuple[str, str]:
        now = self._net_sample()
        t0, s0, r0 = self._net_prev
        self._net_prev = now
        dt = now[0] - t0
        if dt <= 0:
            return "0", "0"
        return fmt_rate((now[1] - s0) / dt), fmt_rate((now[2] - r0) / dt)

    def _gpu(self) -> dict:
        if not self.nvidia_smi:
            return {}
        try:
            out = subprocess.run(
                [self.nvidia_smi, "--query-gpu=utilization.gpu,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, creationflags=NO_WINDOW,
            ).stdout
            util, temp = (p.strip() for p in out.splitlines()[0].split(","))
            return {"gpu": int(float(util)), "gpu_temp": int(float(temp))}
        except Exception as e:  # noqa: BLE001
            log.debug("nvidia-smi failed: %s", e)
            return {}

    def collect(self) -> dict:
        up, down = self._net()
        try:
            disk = round(psutil.disk_usage(self.disk).percent)
        except OSError:
            disk = None
        d = {
            "time": datetime.now().strftime("%m-%d %H:%M"),
            "cpu": round(psutil.cpu_percent(None)),
            "mem": round(psutil.virtual_memory().percent),
            "disk": disk,
            "net_up": up,
            "net_down": down,
        }
        d.update(self._gpu())
        return d


# ---------------------------------------------------------------------------
# Token usage (slow CLIs) - refreshed in a background thread, cached
# ---------------------------------------------------------------------------
def _decode_err(b: bytes) -> str:
    # cmd.exe error messages use the console code page (e.g. GBK), node uses UTF-8.
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        import locale
        return b.decode(locale.getpreferredencoding(False), "replace")


EMPTY_TOK = {
    "block_tokens": None, "block_cost": None, "burn_tpm": None, "remain_min": None,
    "today_tokens": None, "today_cost": None,
}

# tokscale.exe bundled with the Token Monitor desktop app (Javis603/token-monitor).
TOKSCALE_BUNDLED = (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Token Monitor" / "resources"
                    / "app.asar.unpacked" / "node_modules" / "@tokscale" / "cli-win32-x64-msvc"
                    / "bin" / "tokscale.exe")
SESSION_HOURS = 5  # Claude session window


def _num(x) -> float:
    return float(x) if isinstance(x, (int, float)) else 0.0


def _minutes_until(iso: str | None) -> int | None:
    if not iso:
        return None
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is None:
        t = t.astimezone()
    return max(0, round((t - datetime.now(t.tzinfo)).total_seconds() / 60))


class TokenCollector(threading.Thread):
    """Runs a slow usage CLI in the background and caches the `tok` object.

    Subclasses implement fetches() -> [(name, fn)]; each fn returns a partial
    `tok` dict. A failing fn leaves its fields null; nothing propagates."""

    source = "tokens"

    def __init__(self, cmd: str, interval: float, timeout: float):
        super().__init__(daemon=True, name=self.source)
        self.cmd = cmd
        self.interval = interval
        self.timeout = timeout
        self._lock = threading.Lock()
        self._data = dict(EMPTY_TOK)
        self._first = threading.Event()
        self._stop = threading.Event()

    def _run_json(self, *args: str):
        # .cmd/.bat shims must go through cmd.exe on Windows.
        use_shell = os.name == "nt" and self.cmd.lower().endswith((".cmd", ".bat"))
        argv = [self.cmd, *args]
        p = subprocess.run(
            subprocess.list2cmdline(argv) if use_shell else argv,
            shell=use_shell, capture_output=True, timeout=self.timeout,
            creationflags=NO_WINDOW,
        )
        out = p.stdout.decode("utf-8", errors="replace")
        if p.returncode != 0:
            raise RuntimeError(f"{self.source} {' '.join(args)} exit {p.returncode}: "
                               f"{_decode_err(p.stderr).strip()[:200]}")
        # Tolerate log noise before the JSON body.
        starts = [i for i in (out.find("{"), out.find("[")) if i >= 0]
        return json.loads(out[min(starts):] if starts else out)

    def fetches(self):
        raise NotImplementedError

    def refresh(self) -> None:
        new = dict(EMPTY_TOK)
        for name, fn in self.fetches():
            try:
                new.update(fn())
            except Exception as e:  # noqa: BLE001 - never crash the main loop
                log.warning("%s %s failed: %s", self.source, name, e)
        new = {k: v for k, v in new.items() if not k.startswith("_")}
        with self._lock:
            self._data = new
        self._first.set()

    def run(self) -> None:
        while not self._stop.is_set():
            t0 = time.monotonic()
            self.refresh()
            self._stop.wait(max(1.0, self.interval - (time.monotonic() - t0)))

    def stop(self) -> None:
        self._stop.set()

    def wait_first(self, timeout: float) -> bool:
        return self._first.wait(timeout)

    def get(self) -> dict:
        with self._lock:
            return dict(self._data)


class CcusageSource(TokenCollector):
    """Claude Code only, via `ccusage` (5h block estimated from local logs)."""

    source = "ccusage"

    def __init__(self, cmd: str | None, interval: float, timeout: float):
        super().__init__(cmd or shutil.which("ccusage.cmd") or shutil.which("ccusage") or "ccusage",
                         interval, timeout)

    def fetches(self):
        return [("blocks", self._block), ("daily", self._today)]

    def _block(self) -> dict:
        data = self._run_json("blocks", "--active", "--json")
        blocks = [b for b in data.get("blocks", []) if b.get("isActive") and not b.get("isGap")]
        if not blocks:  # no active 5h block right now
            return {"block_tokens": "0", "block_cost": 0.0, "burn_tpm": "0", "remain_min": None}
        b = blocks[-1]
        burn = (b.get("burnRate") or {}).get("tokensPerMinuteForIndicator")
        remain = (b.get("projection") or {}).get("remainingMinutes")
        tokens = b.get("totalTokens")
        return {
            "block_tokens": compact(tokens) if isinstance(tokens, (int, float)) else None,
            "block_cost": r2(b.get("costUSD")),
            "burn_tpm": compact(burn) if isinstance(burn, (int, float)) else None,
            "remain_min": int(remain) if isinstance(remain, (int, float)) else None,
        }

    def _today(self) -> dict:
        today = datetime.now()
        data = self._run_json("daily", "--json", "--since", today.strftime("%Y%m%d"))
        rows = [r for r in data.get("daily", [])
                if (r.get("period") or r.get("date")) == today.strftime("%Y-%m-%d")]
        # Newer ccusage may emit per-agent rows plus an "all" row; prefer "all".
        row = next((r for r in rows if r.get("agent") in (None, "all")), rows[0] if rows else None)
        if row is None:
            return {"today_tokens": "0", "today_cost": 0.0}
        tokens = row.get("totalTokens")
        return {
            "today_tokens": compact(tokens) if isinstance(tokens, (int, float)) else None,
            "today_cost": r2(row.get("totalCost", row.get("costUSD"))),
        }


class TokscaleSource(TokenCollector):
    """All AI tools via `tokscale` (the engine inside Token Monitor), plus the
    official Claude subscription limits from `tokscale usage`.

    Field mapping:
      today_tokens/today_cost  models --today (input+output+cache+reasoning)
      session_pct/weekly_pct   usage: Claude "Session" / "Weekly" used_percent
      remain_min               minutes until the Claude Session window resets
      block_tokens/block_cost  hourly buckets inside the current Session window
                               (reset - 5h .. now, hour granularity)
      burn_tpm                 (input+output) per minute over that window,
                               cache excluded like ccusage's indicator
    """

    source = "tokscale"

    def __init__(self, cmd: str | None, interval: float, timeout: float,
                 clients: str | None, limits_interval: float):
        if not cmd:
            cmd = shutil.which("tokscale") or shutil.which("tokscale.cmd")
            if not cmd and TOKSCALE_BUNDLED.exists():
                cmd = str(TOKSCALE_BUNDLED)
        super().__init__(cmd or "tokscale", interval, timeout)
        self.client_args = ("-c", clients) if clients else ()
        self.limits_interval = limits_interval
        self._limits: dict | None = None
        self._limits_at = float("-inf")

    def fetches(self):
        # Limits first: the block window depends on the session reset time.
        return [("usage", self._usage), ("models", self._today), ("hourly", self._block)]

    def _usage(self) -> dict:
        now = time.monotonic()
        if self._limits is None or now - self._limits_at >= self.limits_interval:
            self._limits_at = now  # also throttles retries after a failure
            data = self._run_json("usage", "--json")  # network call -> cached longer
            claude = next((p for p in data if str(p.get("provider", "")).lower() == "claude"), None)
            if claude is None:
                raise RuntimeError("no Claude provider in `tokscale usage` (not logged in?)")
            m = {str(x.get("label", "")).lower(): x for x in claude.get("metrics", [])}
            sess, week = m.get("session", {}), m.get("weekly", {})
            self._limits = {
                "session_pct": round(sess["used_percent"]) if "used_percent" in sess else None,
                "weekly_pct": round(week["used_percent"]) if "used_percent" in week else None,
                "_session_reset": sess.get("resets_at"),
            }
        if self._limits is None:
            return {}
        lim = dict(self._limits)
        lim["remain_min"] = _minutes_until(lim["_session_reset"])
        return lim

    def _today(self) -> dict:
        data = self._run_json("models", "--today", "--json", "--no-spinner", *self.client_args)
        tokens = sum(_num(e.get(k)) for e in data.get("entries", [])
                     for k in ("input", "output", "cacheRead", "cacheWrite", "reasoning"))
        return {"today_tokens": compact(tokens), "today_cost": r2(data.get("totalCost", 0.0))}

    def _block(self) -> dict:
        remain = _minutes_until((self._limits or {}).get("_session_reset"))
        if remain is None:
            return {}
        if remain == 0:  # window already reset, nothing used in the new one yet
            return {"block_tokens": "0", "block_cost": 0.0, "burn_tpm": "0"}
        now = datetime.now()
        start = now + timedelta(minutes=remain) - timedelta(hours=SESSION_HOURS)
        data = self._run_json("hourly", "--json", "--no-spinner",
                              "--since", start.strftime("%Y-%m-%d"), *self.client_args)
        first_hour = start.strftime("%Y-%m-%d %H:00")
        rows = [e for e in data.get("entries", []) if str(e.get("hour", "")) >= first_hour]
        tokens = sum(_num(e.get(k)) for e in rows for k in ("input", "output", "cacheRead", "cacheWrite"))
        io = sum(_num(e.get(k)) for e in rows for k in ("input", "output"))
        elapsed = max(1.0, (now - start.replace(minute=0, second=0, microsecond=0)).total_seconds() / 60)
        return {
            "block_tokens": compact(tokens),
            "block_cost": r2(sum(_num(e.get("cost")) for e in rows)),
            "burn_tpm": compact(io / elapsed),
        }


# ---------------------------------------------------------------------------
# Message building
# ---------------------------------------------------------------------------
def encode(msg: dict) -> bytes:
    line = json.dumps(msg, ensure_ascii=False, separators=(",", ":"))
    data = (line + "\n").encode("utf-8")
    if len(data) > MAX_LINE:
        raise ValueError(f"message too long ({len(data)} > {MAX_LINE} bytes)")
    return data


def build_stats(sysc: SystemCollector, tokc: TokenCollector) -> dict:
    msg = {"v": 1, "type": "stats"}
    msg.update(sysc.collect())
    msg["tok"] = tokc.get()
    return msg


# ---------------------------------------------------------------------------
# Serial
# ---------------------------------------------------------------------------
def describe_port(p) -> str:
    vid = f"{p.vid:04X}" if p.vid is not None else "----"
    pid = f"{p.pid:04X}" if p.pid is not None else "----"
    return f"{p.device:8} VID:PID={vid}:{pid}  {p.description}"


def find_port() -> str | None:
    if list_ports is None:
        return None
    best = None
    for p in list_ports.comports():
        prio = VID_PRIORITY.get(p.vid)
        if prio is None:
            desc = f"{p.description} {p.manufacturer or ''}".upper()
            if any(k in desc for k in ("CH340", "CH343", "CH910", "CP210", "ESP32")):
                prio = 2
        if prio is not None and (best is None or prio < best[0]):
            best = (prio, p.device)
    return best[1] if best else None


class Link:
    """Serial connection with auto (re)connect and a reader thread."""

    def __init__(self, port: str | None, baud: int):
        self.fixed_port = port
        self.baud = baud
        self.ser = None
        self._reader = None

    @property
    def connected(self) -> bool:
        return self.ser is not None and self.ser.is_open

    def connect(self) -> bool:
        port = self.fixed_port or find_port()
        if not port:
            log.info("no ESP32 serial port found (use --list-ports / --port)")
            return False
        try:
            # dsrdtr/rtscts off and DTR/RTS low so opening the port doesn't
            # reset the classic-ESP32 board via the auto-reset circuit.
            s = serial.Serial()
            s.port, s.baudrate, s.timeout, s.write_timeout = port, self.baud, 0.5, 2
            s.dtr = False
            s.rts = False
            s.open()
        except (serial.SerialException, OSError) as e:
            log.warning("open %s failed: %s", port, e)
            return False
        self.ser = s
        log.info("connected to %s @ %d", port, self.baud)
        self._reader = threading.Thread(target=self._read_loop, args=(s,), daemon=True, name="serial-rx")
        self._reader.start()
        # S3 native USB doesn't reset on open, so READY may never come: ping.
        self.send({"v": 1, "type": "ping"})
        return True

    def _read_loop(self, s) -> None:
        buf = b""
        while s.is_open:
            try:
                chunk = s.read(256)
            except (serial.SerialException, OSError, TypeError, AttributeError):
                break
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                raw, buf = buf.split(b"\n", 1)
                line = raw.decode("utf-8", "replace").strip()
                if line.startswith("ERR"):
                    log.warning("board: %s", line)
                elif line.startswith(("READY", "OK")):
                    log.info("board: %s", line)
                elif line:
                    log.debug("board: %s", line)

    def send(self, msg: dict) -> bool:
        if not self.connected:
            return False
        try:
            self.ser.write(encode(msg))
            self.ser.flush()
            return True
        except (serial.SerialException, OSError) as e:
            log.warning("serial write failed, will reconnect: %s", e)
            self.close()
            return False

    def close(self) -> None:
        if self.ser is not None:
            try:
                self.ser.close()
            except Exception:  # noqa: BLE001
                pass
        self.ser = None


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def load_config(path: Path | None) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if path is None:
        # PyInstaller --onefile unpacks to a temp dir; look next to the exe instead.
        base = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve()
        path = base.with_name("config.json")
        if not path.exists():
            return cfg
    with open(path, encoding="utf-8") as f:
        cfg.update({k: v for k, v in json.load(f).items() if not k.startswith("_")})
    log.debug("loaded config %s", path)
    return cfg


def cmd_list_ports() -> int:
    if list_ports is None:
        print("pyserial is not installed: pip install -r requirements.txt")
        return 1
    ports = list(list_ports.comports())
    if not ports:
        print("No serial ports found.")
    for p in ports:
        print(describe_port(p))
    print(f"Auto-detect would pick: {find_port() or '(none)'}")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="ESP32 e-paper side screen host")
    ap.add_argument("--port", help="serial port, e.g. COM5 (default: auto-detect)")
    ap.add_argument("--interval", type=float, help="seconds between updates (default 10)")
    ap.add_argument("--config", type=Path, help="config JSON (default: config.json next to this script)")
    ap.add_argument("--dry-run", action="store_true", help="don't open serial, print JSON to stdout")
    ap.add_argument("--once", action="store_true", help="send a single update and exit")
    ap.add_argument("--list-ports", action="store_true", help="list serial ports and exit")
    ap.add_argument("--log", type=Path, help="also write the log to this file")
    ap.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    args = ap.parse_args(argv)

    handlers: list[logging.Handler] = []
    if sys.stderr is not None:  # None under pythonw / --noconsole builds
        handlers.append(logging.StreamHandler(sys.stderr))
    if args.log:
        handlers.append(logging.FileHandler(args.log, encoding="utf-8"))
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s", datefmt="%H:%M:%S",
        handlers=handlers or [logging.NullHandler()],
    )
    if args.list_ports:
        return cmd_list_ports()

    try:
        cfg = load_config(args.config)
    except (OSError, ValueError) as e:
        log.error("bad config file: %s", e)
        return 1
    port = args.port or cfg["port"]
    interval = max(1.0, float(args.interval or cfg["interval"]))

    if not args.dry_run and serial is None:
        log.error("pyserial is not installed: pip install -r requirements.txt")
        return 1

    sysc = SystemCollector(cfg["disk"], cfg["gpu"])
    tok_interval, tok_timeout = float(cfg["token_interval"]), float(cfg["token_timeout"])
    source = str(cfg["token_source"]).lower()
    if source == "ccusage":
        tokc: TokenCollector = CcusageSource(cfg["ccusage_cmd"], tok_interval, tok_timeout)
    elif source == "tokscale":
        tokc = TokscaleSource(cfg["tokscale_cmd"], tok_interval, tok_timeout,
                              cfg["tokscale_clients"], float(cfg["limits_interval"]))
    else:
        log.error('token_source must be "tokscale" or "ccusage", got %r', cfg["token_source"])
        return 1
    tokc.start()
    log.info("token source: %s (%s)", tokc.source, tokc.cmd)
    if args.once:
        # Make the single snapshot useful: wait for the first token result
        # and give the net/cpu counters a sampling window.
        tokc.wait_first(tok_timeout * 3 + 5)
        time.sleep(1.0)

    link = None if args.dry_run else Link(port, int(cfg["baud"]))
    next_retry = 0.0
    try:
        while True:
            t0 = time.monotonic()
            msg = build_stats(sysc, tokc)
            if link is None:
                print(encode(msg).decode("utf-8"), end="", flush=True)
            else:
                if not link.connected and t0 >= next_retry:
                    if not link.connect():
                        next_retry = t0 + 5
                    elif args.once:
                        time.sleep(0.5)
                if link.send(msg):
                    log.debug("sent %d bytes", len(encode(msg)))
            if args.once:
                if link is not None:
                    time.sleep(1.0)  # let the reader print OK / ERR
                    if not link.connected:
                        return 2
                return 0
            time.sleep(max(0.0, interval - (time.monotonic() - t0)))
    except KeyboardInterrupt:
        log.info("bye")
        return 0
    finally:
        tokc.stop()
        if link is not None:
            link.close()


if __name__ == "__main__":
    sys.exit(main())
