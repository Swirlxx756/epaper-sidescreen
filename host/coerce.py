"""跨模块共用的取值 / 类型转换小工具。

以前各模块各抄一份 `_dict` / `_int` / `_float` / `_num`，细节并不完全一致
（bool、字符串、None、非有限数、取整方式、裁剪范围）。这里只保留一份实现，
用关键字参数表达差异；调用方按原来的语义显式传参，行为保持不变。
"""
from __future__ import annotations

import math
from typing import Any

__all__ = [
    "as_bool",
    "as_dict",
    "as_float",
    "as_int",
    "as_list",
    "clamp_float",
    "clamp_int",
    "is_num",
    "parse_bool",
    "round_half_up",
]

_TRUE_TEXT = frozenset(("1", "true", "yes", "on"))
_FALSE_TEXT = frozenset(("0", "false", "no", "off", ""))


def as_dict(value: Any) -> dict:
    """dict 原样返回，其他类型返回空 dict。"""
    return value if isinstance(value, dict) else {}


def as_list(value: Any) -> list:
    """list 原样返回，其他类型返回空 list。"""
    return value if isinstance(value, list) else []


def is_num(value: Any) -> bool:
    """有限数字（bool 不算）。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return True if isinstance(value, int) else math.isfinite(value)


def as_float(value: Any, default: float | None = 0.0, lo: float | None = None, hi: float | None = None,
             *, strings: bool = True, booleans: bool = True, finite: bool = True) -> float | None:
    """float(value)，坏值返回 default，可选裁剪到 [lo, hi]。

    strings=False：字符串不当数字解析（返回 default）。
    booleans=False：bool 视为坏值。
    finite=True：inf / nan 视为坏值。
    """
    if isinstance(value, bool) and not booleans:
        return default
    if isinstance(value, str) and not strings:
        return default
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if finite and not math.isfinite(number):
        return default
    if lo is not None and number < lo:
        return lo
    if hi is not None and number > hi:
        return hi
    return number


def as_int(value: Any, default: int | None = 0, lo: int | None = None, hi: int | None = None,
           *, booleans: bool = True, truncate: bool = False, clamp_default: bool = False) -> int | None:
    """float → int，坏值 / 非有限数返回 default，可选裁剪到 [lo, hi]。

    truncate=True：向零截断（int()）；否则四舍六入五成双（round()）。
    booleans=False：bool 视为坏值。
    clamp_default=True：坏值回落 default 后也参与裁剪（default 必须是数字）。
    """
    if isinstance(value, bool) and not booleans:
        result = None
    else:
        try:
            number = float(value)
        except (TypeError, ValueError, OverflowError):
            result = None
        else:
            result = (int(number) if truncate else int(round(number))) if math.isfinite(number) else None
    if result is None:
        if not clamp_default or not isinstance(default, (int, float)):
            return default
        result = int(default)
    if lo is not None:
        result = max(lo, result)
    if hi is not None:
        result = min(hi, result)
    return result


def clamp_int(value: Any, lo: int, hi: int, default: int, *, booleans: bool = False) -> int:
    """带上下限的 as_int（round 后裁剪）；bool 默认视为坏值。"""
    return as_int(value, default, lo, hi, booleans=booleans)  # type: ignore[return-value]


def clamp_float(value: Any, lo: float, hi: float, default: float, *, booleans: bool = False) -> float:
    """带上下限的 as_float；bool 默认视为坏值。"""
    return as_float(value, default, lo, hi, booleans=booleans)  # type: ignore[return-value]


def as_bool(value: Any, default: bool = False) -> bool:
    """布尔化（宽松）：None 返回 default；字符串只在显式真值时为 True。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() in _TRUE_TEXT
    return bool(value)


def parse_bool(value: Any, default: bool = False) -> bool:
    """布尔化（保守）：无法识别的值一律返回 default。"""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value) if math.isfinite(value) else default
    if isinstance(value, str):
        text = value.strip().lower()
        if text in _TRUE_TEXT:
            return True
        if text in _FALSE_TEXT:
            return False
    return default


def round_half_up(x: float) -> int:
    """四舍五入（.5 向上），不用 Python 的银行家舍入。"""
    return int(math.floor(x + 0.5))
