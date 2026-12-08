"""各模型生成速率（tok/s）：后台调用 Token Monitor 自带的 tokscale.exe 统计。

口径（见 tokscale 的 performance 字段）：
- 生成量 = timedOutputTokens；对「reasoning 与 output 分开记」的客户端再加上 timedReasoningTokens。
- 速率 = 总生成量 ÷ 总耗时。同名模型跨客户端先把分子、分母分别累加再相除，绝不对速率求平均。
- totalDurationMs 为 0 / 缺失的记录不参与（显示 —）。

tokscale 每次运行都要扫本地日志（本机约 18 秒），所以只在后台线程里单实例运行，间隔默认 120 秒。
一次运行用多个 --window 同时取 today / week / month / all。
"""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

log = logging.getLogger("epaper_host.model_speed")

TOKSCALE_BUNDLED = (Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Token Monitor" / "resources"
                    / "app.asar.unpacked" / "node_modules" / "@tokscale" / "cli-win32-x64-msvc"
                    / "bin" / "tokscale.exe")

WINDOWS = ("today", "week", "month", "all")
WINDOW_LABELS = {"today": "今日", "week": "近 7 天", "month": "本月", "all": "全部"}
DEFAULT_INTERVAL_S = 120.0
MIN_INTERVAL_S = 30.0
RUN_TIMEOUT_S = 180.0

# reasoning 与 output 分开记的客户端：真实生成量要把两者相加。
# Antigravity 有三套 tokscale id：桌面端、CLI、IDE 扩展；三个都要算。
DISJOINT_REASONING_CLIENTS = frozenset({
    "antigravity", "antigravity-cli", "antigravity-extension", "codex", "droid", "dsh", "grok",
    "gemini", "zcode", "opencode", "muse", "codebuddy", "workbuddy",
    "cherrystudio", "hermes", "jcode", "junie", "qoder", "qodercn", "reasonix",
})


def _num(x: Any) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return 0.0
    return v if v == v and v not in (float("inf"), float("-inf")) else 0.0


def effective_timed_output(entry: dict) -> tuple[float, float, int]:
    """单条记录 -> (生成量, 耗时 ms, 样本数)。没有耗时返回 (0, 0, 0)。"""
    if not isinstance(entry, dict):
        return 0.0, 0.0, 0
    perf = entry.get("performance")
    if not isinstance(perf, dict):
        return 0.0, 0.0, 0
    ms = _num(perf.get("totalDurationMs"))
    if ms <= 0:
        return 0.0, 0.0, 0
    client = str(entry.get("source") or entry.get("client") or "").lower()
    out = _num(perf.get("timedOutputTokens"))
    if client in DISJOINT_REASONING_CLIENTS:
        out += _num(perf.get("timedReasoningTokens"))
    return out, ms, int(_num(perf.get("sampleCount")))


def aggregate(entries: list) -> dict[str, dict]:
    """按 model 累加 -> {model: {"out", "ms", "samples"}}（没有耗时的模型不出现）。"""
    acc: dict[str, dict] = {}
    for e in entries or []:
        out, ms, n = effective_timed_output(e)
        if ms <= 0:
            continue
        model = str(e.get("model") or "").strip() or "?"
        a = acc.setdefault(model, {"out": 0.0, "ms": 0.0, "samples": 0})
        a["out"] += out
        a["ms"] += ms
        a["samples"] += n
    return acc


def speed_rows(entries: list) -> list[dict]:
    """[{model, tps, out, ms, samples}]，按速率从高到低。"""
    rows = []
    for model, a in aggregate(entries).items():
        tps = a["out"] * 1000.0 / a["ms"] if a["ms"] > 0 else None
        if tps is None:
            continue
        rows.append({"model": model, "tps": tps, "out": a["out"], "ms": a["ms"], "samples": a["samples"]})
    rows.sort(key=lambda r: (-r["tps"], r["model"]))
    return rows


def window_args(today: date) -> list[str]:
    week0 = today - timedelta(days=6)
    month0 = today.replace(day=1)
    spans = {"today": (today, today), "week": (week0, today), "month": (month0, today)}
    args: list[str] = []
    for name in WINDOWS:
        if name == "all":
            args += ["--window", "all::"]
        else:
            a, b = spans[name]
            args += ["--window", f"{name}:{a.isoformat()}:{b.isoformat()}"]
    return args


def parse_windows(data: Any) -> dict[str, list]:
    """tokscale JSON -> {window: entries}。没有 windows 结构时整份当作 today。"""
    if not isinstance(data, dict):
        return {}
    w = data.get("windows")
    if isinstance(w, dict):
        return {k: list((v or {}).get("entries") or []) for k, v in w.items() if isinstance(v, dict)}
    return {"today": list(data.get("entries") or [])}


def find_tokscale(cmd: str | None = None) -> str | None:
    if cmd:
        return cmd
    found = shutil.which("tokscale") or shutil.which("tokscale.exe")
    if found:
        return found
    return str(TOKSCALE_BUNDLED) if TOKSCALE_BUNDLED.is_file() else None


class ModelSpeedSource:
    """后台线程定时运行 tokscale；snapshot() 只读缓存，永远不阻塞。"""

    def __init__(self, cmd: str | None = None, interval: float = DEFAULT_INTERVAL_S,
                 clients: str | None = None, runner=None, clock=time.monotonic):
        self.cmd = find_tokscale(cmd)
        self.interval = max(MIN_INTERVAL_S, float(interval or DEFAULT_INTERVAL_S))
        self.clients = clients or None
        self._runner = runner or self._run
        self._clock = clock
        self._lock = threading.Lock()
        self._busy = False
        self._last_start = float("-inf")
        self._data: dict[str, list[dict]] = {}
        self._updated: datetime | None = None
        self._error = ""
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    # -- 运行 ---------------------------------------------------------------
    def _run(self, args: list[str]) -> Any:
        if not self.cmd:
            raise FileNotFoundError("找不到 tokscale（Token Monitor 未安装？）")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        r = subprocess.run([self.cmd, *args], capture_output=True, timeout=RUN_TIMEOUT_S, creationflags=flags)
        if r.returncode != 0:
            raise RuntimeError(f"tokscale 退出码 {r.returncode}: {r.stderr[:200]!r}")
        return json.loads(r.stdout.decode("utf-8", "replace"))

    def refresh_now(self) -> bool:
        """同步跑一轮（单实例：已有一轮在跑就直接返回 False）。"""
        with self._lock:
            if self._busy:
                return False
            self._busy = True
            self._last_start = self._clock()
        try:
            args = ["--offline", "--json", "--no-spinner", *window_args(date.today())]
            if self.clients:
                args += ["--client", self.clients]
            wins = parse_windows(self._runner(args))
            self._apply(wins)
            return True
        except Exception as exc:  # noqa: BLE001
            self._error = str(exc)
            log.debug("tokscale speed failed: %s", exc)
            return False
        finally:
            with self._lock:
                self._busy = False

    def _apply(self, wins: dict[str, list]) -> None:
        data = {k: speed_rows(v) for k, v in wins.items()}
        with self._lock:
            self._data = data
            self._updated = datetime.now().astimezone()
            self._error = ""

    def maybe_refresh_async(self) -> None:
        """到点了就开一个后台线程跑（不会并发）。"""
        with self._lock:
            due = not self._busy and self._clock() - self._last_start >= self.interval
        if due and self.cmd:
            threading.Thread(target=self.refresh_now, name="tokscale-speed", daemon=True).start()

    # -- 读 -----------------------------------------------------------------
    def rows(self, window: str = "today") -> list[dict]:
        self.maybe_refresh_async()
        with self._lock:
            return [dict(r) for r in self._data.get(window, [])]

    def status(self) -> dict:
        with self._lock:
            return {"updated": self._updated, "error": self._error, "busy": self._busy, "available": bool(self.cmd)}


_shared: ModelSpeedSource | None = None
_shared_key: tuple | None = None
_shared_lock = threading.Lock()


def shared_source(cfg: dict | None = None) -> ModelSpeedSource:
    """进程内共享一个数据源（按 tokscale_cmd / tokscale_clients / 间隔区分）。"""
    global _shared, _shared_key
    cfg = cfg if isinstance(cfg, dict) else {}
    key = (cfg.get("tokscale_cmd") or None, cfg.get("tokscale_clients") or None,
           float(cfg.get("model_speed_interval") or DEFAULT_INTERVAL_S))
    with _shared_lock:
        if _shared is None or _shared_key != key:
            _shared = ModelSpeedSource(key[0], key[2], key[1])
            _shared_key = key
        return _shared


def fmt_tps(v: float | None) -> str:
    if v is None:
        return "—"
    if v >= 100:
        return f"{v:.0f}"
    if v >= 10:
        return f"{v:.1f}".rstrip("0").rstrip(".")
    return f"{v:.2f}".rstrip("0").rstrip(".")


_DATE_SUFFIX = re.compile(r"[-_@]?(?:20\d{2}-?\d{2}-?\d{2}|\d{8})$")
_TAIL_NOISE = re.compile(r"[-_](?:thinking|tiered(?:[-_][a-z0-9]+)?|xhigh|high|medium|low|minimal|max)$")


# 已知的同一模型别名（规范化后的键）。DSH 的 deepseek-flash 实际是 V4.1 Flash；
# 屏幕/汇总按一个模型显示，原始行仍保留各自客户端和费用。
_MODEL_ALIASES = {
    "deepseek-flash": "deepseek-v4-1-flash",
    "deepseek-v4-1-flash-sg": "deepseek-v4-1-flash",
}
_ALIAS_TARGETS = frozenset(_MODEL_ALIASES.values())


def normalize_model(name: str) -> str:
    """模型名规范化：小写、去 provider/ 前缀、去 claude- 前缀、去日期后缀与 -thinking / -tiered-high / -high 等变体尾巴、. / _ 统一成 -。"""
    n = str(name or "").strip().lower()
    n = n.split("/")[-1]
    for _ in range(6):
        m = _DATE_SUFFIX.sub("", n)
        m = _TAIL_NOISE.sub("", m)
        if m == n:
            break
        n = m
    n = re.sub(r"[._\s]+", "-", n)
    if n.startswith("claude-"):
        n = n[len("claude-"):]
    n = n.strip("-")
    return _MODEL_ALIASES.get(n, n)


def match_speed(rows: list[dict], model_name: str) -> float | None:
    """按模型名在速率行里找 tok/s：先精确，再忽略大小写 / 前缀 / 日期后缀 / -thinking 的规范化匹配。

    规范化后多行同名（例如 thinking 与非 thinking 变体）时，按各自生成量、耗时累加再相除。"""
    if not model_name or not rows:
        return None
    key = normalize_model(model_name)
    if not key:
        return None
    # 别名模型（如 deepseek-flash -> deepseek-v4.1-flash）不能走精确匹配，
    # 否则只拿到其中一行的速率；下面按规范化后的全部行加权合并。
    if key not in _ALIAS_TARGETS:
        for r in rows:
            if r.get("model") == model_name and r.get("tps") is not None:
                return float(r["tps"])
    out = ms = 0.0
    hit = False
    for r in rows:
        if normalize_model(r.get("model") or "") != key:
            continue
        hit = True
        o, m = _num(r.get("out")), _num(r.get("ms"))
        if m > 0:
            out += o
            ms += m
        elif ms <= 0 and r.get("tps") is not None and not out:
            out = _num(r["tps"])
            ms = 1000.0
    if not hit or ms <= 0:
        return None
    return out * 1000.0 / ms
