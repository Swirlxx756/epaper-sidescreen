"""ZCode 账本 -> 当前会话的解码速度（供 Studio 画布显示）。

ZCode 的 `model_usage` 行口径：
- `input_tokens` 已包含 cache read/write；
- `output_tokens` 已包含 reasoning_tokens（不要再加一遍）；
- `duration_ms` 是整次调用（含首 token 等待）。

解码速度 = SUM(有 TTFT 的 output_tokens) / SUM(duration_ms - time_to_first_token_ms)，
只统计已完成、非会话标题、TTFT>0 且 duration>TTFT 的主调用；分子分母必须来自同一批行。
另给整次速度、最近一次调用速度和 TPM，方便和 Token Monitor 对照。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("epaper_host.zcode")

BASE_WHERE = "status = 'completed' AND query_source != 'session_title'"
TOP_WHERE = ("parent_id IS NULL AND time_deleted IS NULL AND time_archived IS NULL "
             "AND id NOT LIKE 'sess_subagent_%' AND id NOT LIKE 'sess_dwf-%'")
CACHE_TTL_S = 2.0

_cache: dict[tuple[str, str | None], tuple[float, dict[str, Any] | None]] = {}
_cache_lock = threading.Lock()


def zcode_home() -> Path:
    return Path(os.environ.get("ZCODE_HOME") or (Path.home() / ".zcode"))


def default_db_path() -> Path:
    return zcode_home() / "cli" / "db" / "db.sqlite"


def _connect(path: Path) -> sqlite3.Connection:
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3.0)
    con.execute("PRAGMA busy_timeout=3000")
    return con


def _active_session() -> str | None:
    """session-stats hook 的 _active.json 里最近一次顶层会话（可能不存在）。"""
    data = zcode_home() / "cli" / "plugins" / "data"
    try:
        for d in sorted(data.glob("session-stats@*"), reverse=True):
            obj = json.loads((d / "live" / "_active.json").read_text("utf-8"))
            sid = (obj.get("last") or {}).get("sessionId")
            if isinstance(sid, str) and sid.startswith("sess_"):
                return sid
    except (OSError, ValueError, TypeError):
        pass
    return None


def _session_exists(conn: sqlite3.Connection, sid: str) -> bool:
    try:
        row = conn.execute(f"SELECT 1 FROM session WHERE id = ? AND {TOP_WHERE}", (sid,)).fetchone()
        return row is not None
    except sqlite3.Error:
        try:
            row = conn.execute("SELECT 1 FROM session WHERE id = ?", (sid,)).fetchone()
            return row is not None
        except sqlite3.Error:
            return False


def _resolve_session(conn: sqlite3.Connection, preferred: str | None) -> str | None:
    if preferred and _session_exists(conn, preferred):
        return preferred
    active = _active_session()
    if active and _session_exists(conn, active):
        return active
    try:
        row = conn.execute(
            f"""SELECT s.id FROM session s
                WHERE {TOP_WHERE}
                  AND EXISTS (SELECT 1 FROM model_usage m WHERE m.session_id = s.id)
                ORDER BY s.time_updated DESC LIMIT 1"""
        ).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        pass
    try:
        row = conn.execute(
            f"""SELECT session_id FROM model_usage
                WHERE {BASE_WHERE}
                  AND session_id NOT LIKE 'sess_subagent_%'
                  AND session_id NOT LIKE 'sess_dwf-%'
                GROUP BY session_id
                ORDER BY MAX(completed_at) DESC LIMIT 1"""
        ).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def _compute(conn: sqlite3.Connection, sid: str) -> dict[str, Any] | None:
    try:
        agg = conn.execute(
            f"""SELECT COUNT(*) AS calls,
                       COALESCE(SUM(output_tokens), 0) AS out,
                       COALESCE(SUM(CASE WHEN time_to_first_token_ms > 0
                                           AND duration_ms > time_to_first_token_ms
                                         THEN output_tokens END), 0) AS dec_out,
                       COALESCE(SUM(CASE WHEN time_to_first_token_ms > 0
                                           AND duration_ms > time_to_first_token_ms
                                         THEN duration_ms - time_to_first_token_ms END), 0) AS dec_ms,
                       COALESCE(SUM(duration_ms), 0) AS dur_ms
                FROM model_usage WHERE session_id = ? AND {BASE_WHERE}""",
            (sid,),
        ).fetchone()
        if agg is None or not agg[0]:
            return None
        last = conn.execute(
            f"""SELECT model_id, output_tokens, input_tokens, duration_ms, time_to_first_token_ms
                FROM model_usage WHERE session_id = ? AND {BASE_WHERE}
                ORDER BY completed_at DESC, started_at DESC LIMIT 1""",
            (sid,),
        ).fetchone()
        meta = conn.execute("SELECT title, time_updated FROM session WHERE id = ?", (sid,)).fetchone()
    except sqlite3.Error as exc:
        log.debug("zcode query failed: %s", exc)
        return None

    calls = int(agg[0] or 0)
    out = int(agg[1] or 0)
    dec_out = int(agg[2] or 0)
    dec_ms = int(agg[3] or 0)
    dur_ms = int(agg[4] or 0)

    def rate(tok: int, ms: int) -> float | None:
        return round(tok * 1000.0 / ms, 1) if ms > 0 and tok > 0 else None

    last_tok_s = last_tpm = last_decode = None
    if last:
        l_out = int(last[1] or 0)
        l_in = int(last[2] or 0)
        l_dur = int(last[3] or 0)
        l_ttft = int(last[4] or 0)
        last_tok_s = rate(l_out, l_dur)
        last_tpm = round((l_in + l_out) * 60000.0 / l_dur) if l_dur > 0 else None
        last_decode = rate(l_out, l_dur - l_ttft) if l_dur > l_ttft > 0 else None

    return {
        "session_id": sid,
        "title": str(meta[0] or "") if meta else "",
        "model": str(last[0] or "") if last else "",
        "calls": calls,
        "output_tokens": out,
        "decode_tokens": dec_out,
        "decode_ms": dec_ms,
        "decode_tok_s": rate(dec_out, dec_ms),
        "whole_tok_s": rate(out, dur_ms),
        "last_tok_s": last_tok_s,
        "last_tpm": last_tpm,
        "last_decode_tok_s": last_decode,
        "updated_at": int(meta[1] or 0) if meta else 0,
    }


def snapshot(db_path: str | os.PathLike | None = None, session_id: str | None = None,
             ttl: float = CACHE_TTL_S) -> dict[str, Any] | None:
    """读账本 -> 当前会话统计。失败返回 None；短 TTL 缓存避免每帧查库。"""
    path = Path(db_path) if db_path else default_db_path()
    key = (str(path), session_id)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < ttl:
            return hit[1]
    stats = None
    conn = None
    try:
        conn = _connect(path)
        sid = _resolve_session(conn, session_id)
        if sid:
            stats = _compute(conn, sid)
    except (OSError, sqlite3.Error) as exc:
        log.debug("zcode snapshot failed: %s", exc)
    finally:
        if conn is not None:
            conn.close()
    with _cache_lock:
        _cache[key] = (now, stats)
    return stats
