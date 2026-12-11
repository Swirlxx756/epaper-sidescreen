"""Token Monitor 数字格式（与 TM 源码逐项对齐，供数据明细页直接调用）。

对应源文件（只读参考）：
  shared/compactTokens.js   formatCompactTokens / formatCompactValue
  shared/compactMoney.js    formatCompactCurrencyFromUsd
  shared/currency.js        formatCurrencyFromUsd / fractionDigitsFor
  shared/limits/balanceDisplay.js  formatMoney
  electron/renderer/toolDetails.js detailPercentLabel / tokenInputPercentages
  electron/renderer/usageAttributionRows.js usageCostLabel / compactUsageCostLabel
  electron/renderer/dashboard/dashboard.js formatResetShort / formatDurationCompact / shortDate
  electron/renderer/homeOverview.js limitWindowPaceRemainingPercent

所有函数都是纯函数；默认 USD / western 单位（K/M/B），与 TM 默认设置一致。
单位可用 ``unit_system="localized"`` + ``locale="zh-Hans-CN"`` 切成 万/亿。

``toFixed`` 按 JS ``Number.prototype.toFixed`` 的语义实现：用二进制浮点值的精确
十进制表示做舍入（Decimal(float)），.5 远离零。因此 1.005 -> "1.00"、1.25 -> "1.3"，
与 Node 一致。
"""
from __future__ import annotations

import math
import re
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP, localcontext
from typing import Mapping

import coerce

# shared/currency.js:9-24（顺序与符号保持一致）
CURRENCY_RATES: dict[str, tuple[str, float, int]] = {
    "USD": ("$", 1.0, 2),
    "AUD": ("A$", 1.44, 2),
    "BRL": ("R$", 5.51, 2),
    "CAD": ("CA$", 1.41, 2),
    "CHF": ("CHF ", 0.82, 2),
    "CNY": ("¥", 6.8, 2),
    "EUR": ("€", 0.89, 2),
    "GBP": ("£", 0.74, 2),
    "HKD": ("HK$", 7.8, 2),
    "INR": ("₹", 93.62, 2),
    "JPY": ("JP¥", 158.0, 0),
    "KRW": ("₩", 1380.0, 0),
    "SGD": ("S$", 1.28, 2),
    "TWD": ("NT$", 31.5, 2),
}

_WESTERN_UNITS = ((1e3, "K"), (1e6, "M"), (1e9, "B"))


def _js_number_str(value: float) -> str:
    """Number#toString 的常用部分：整数不带 .0。"""
    if float(value).is_integer():
        return str(int(value))
    return repr(float(value))


def _js_to_fixed(value, digits: int) -> str:
    """Number.prototype.toFixed 的十进制舍入（按浮点值的精确二进制表示，.5 远离零）。"""
    number = float(value)
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "Infinity" if number > 0 else "-Infinity"
    if number == 0:
        number = 0.0                      # (-0).toFixed(n) 在 JS 里是 "0.00"，不带负号
    digits = max(0, min(100, int(digits)))
    if abs(number) >= 1e21:
        return repr(number)
    with localcontext() as ctx:
        ctx.prec = 160
        quantum = Decimal(1).scaleb(-digits)
        return format(Decimal(number).quantize(quantum, rounding=ROUND_HALF_UP), "f")


def normalize_currency(value, fallback: str = "USD") -> str:
    code = str(value or "").strip().upper()
    if code in CURRENCY_RATES:
        return code
    fallback_code = str(fallback or "").strip().upper()
    return fallback_code if fallback_code in CURRENCY_RATES else "USD"


def _rates_map(rates: Mapping[str, float] | None) -> dict[str, float]:
    out = {code: data[1] for code, data in CURRENCY_RATES.items()}
    for code, rate in (rates or {}).items():
        key = str(code or "").strip().upper()
        try:
            number = float(rate)
        except (TypeError, ValueError):
            continue
        if key in out and math.isfinite(number) and number > 0:
            out[key] = number
    return out


def convert_usd(value, currency: str = "USD", rates: Mapping[str, float] | None = None) -> float:
    """USD -> currency，保留 6 位（currency.js:69-73）。"""
    code = normalize_currency(currency)
    amount = coerce.as_float(value) * _rates_map(rates)[code]
    return float(_js_to_fixed(amount, 6))


def _normalized_locale(locale: str | None) -> str:
    return str(locale or "").replace("_", "-").lower()


def supports_localized_compact_token_units(locale: str | None) -> bool:
    return re.match(r"^(zh|ja|ko)(?:-|$)", _normalized_locale(locale)) is not None


def effective_compact_token_units(unit_system: str | None, locale: str | None) -> str:
    return "localized" if unit_system == "localized" and supports_localized_compact_token_units(locale) else "western"


def _localized_suffixes(locale: str | None) -> tuple[str, str]:
    language = _normalized_locale(locale)
    if language.startswith("ko"):
        return ("만", "억")
    simplified = language.startswith("zh-hans") or re.match(
        r"^(?:zh)(?:-[a-z0-9]+)*-(?:cn|sg|my)(?:-|$)", language) is not None
    if simplified:
        return ("万", "亿")
    if language.startswith("ja"):
        return ("万", "億")
    return ("萬", "億")


def _units_for(unit_system: str, locale: str | None) -> tuple[tuple[float, str], ...]:
    if effective_compact_token_units(unit_system, locale) != "localized":
        return _WESTERN_UNITS
    ten_thousand, hundred_million = _localized_suffixes(locale)
    return ((1e4, ten_thousand), (1e8, hundred_million))


def compact_token_unit_threshold(unit_system: str = "western", locale: str = "en") -> float:
    return 1e4 if effective_compact_token_units(unit_system, locale) == "localized" else 1e3


def _decimals_for(effective: str, unit_index: int, scaled: float, style: str | None) -> int:
    if effective == "localized":
        return 2 if abs(scaled) < 10 else 1
    if style == "tray":
        return 2 if unit_index == 2 else 1
    return 1


def format_compact_value(value, unit_system: str = "western", locale: str = "en", *,
                         fraction_digits: int | None = None,
                         style: str | None = None,
                         keep_trailing_zeros: bool = False) -> str:
    """compactTokens.js:62-101。"""
    requested = "localized" if unit_system == "localized" else "western"
    effective = effective_compact_token_units(requested, locale)
    num = coerce.as_float(value)
    absolute = abs(num)
    units = _units_for(effective, locale)
    unit_index = -1
    for index in range(len(units) - 1, -1, -1):
        if absolute >= units[index][0]:
            unit_index = index
            break
    if unit_index < 0:
        if fraction_digits is not None:
            return _js_to_fixed(num, max(0, min(4, int(fraction_digits))))
        return _js_number_str(num)

    def scaled_text(index: int) -> str:
        scaled = num / units[index][0]
        digits = _decimals_for(effective, index, scaled, style)
        return _js_to_fixed(scaled, digits)

    display = scaled_text(unit_index)
    promotion_boundary = 10000 if effective == "localized" else 1000
    if abs(float(display)) >= promotion_boundary and unit_index < len(units) - 1:
        unit_index += 1
        display = scaled_text(unit_index)
    if not (keep_trailing_zeros or (style == "tray" and effective == "western")):
        display = re.sub(r"\.?0+$", "", display)
    return f"{display}{units[unit_index][1]}"


def format_compact_tokens(value, unit_system: str = "western", locale: str = "en", **options) -> str:
    """compactTokens.js:103-105：先 Math.round 再走通用格式。"""
    return format_compact_value(coerce.round_half_up(coerce.as_float(value)), unit_system, locale, **options)


def format_exact_tokens(value) -> str:
    """dashboard.js:572-574：整数 + 千分位（非负）。"""
    return f"{max(0, coerce.round_half_up(coerce.as_float(value))):,}"


def _fraction_digits_for(amount: float, code: str) -> int:
    """currency.js:79-84。"""
    if CURRENCY_RATES[code][2] == 0:
        return 0
    if code == "USD":
        return 2 if abs(amount) >= 10 else 4
    return 2 if abs(amount) >= 1 else 4


def format_cost(value, currency: str = "USD", rates: Mapping[str, float] | None = None,
                unpriced_tokens: int = 0) -> str:
    """dashboard.js:589-592 + currency.js:86-91。

    unpriced_tokens > 0 且费用为 0 时显示 “—”（TM 不把未知价格写成 $0）。
    """
    if unpriced_tokens and not (coerce.as_float(value) > 0):
        return "—"
    code = normalize_currency(currency)
    amount = convert_usd(value, code, rates)
    digits = _fraction_digits_for(amount, code)
    return f"{CURRENCY_RATES[code][0]}{_js_to_fixed(amount, digits)}"


def format_cost_compact(value, currency: str = "USD", rates: Mapping[str, float] | None = None,
                        unpriced_tokens: int = 0, unit_system: str = "western",
                        locale: str = "en") -> str:
    """compactMoney.js:17-49 + dashboard.js:594-602。"""
    if unpriced_tokens and not (coerce.as_float(value) > 0):
        return "—"
    code = normalize_currency(currency)
    symbol = CURRENCY_RATES[code][0]
    amount = convert_usd(value, code, rates)
    threshold = compact_token_unit_threshold(unit_system, locale)
    if not math.isfinite(amount) or abs(amount) < threshold:
        digits = _fraction_digits_for(amount, code)
        return f"{symbol}{_js_to_fixed(amount, digits)}"
    return f"{symbol}{format_compact_value(amount, unit_system, locale, keep_trailing_zeros=False)}"


def format_money(value, currency: str = "USD") -> str:
    """balanceDisplay.js:83-94：余额固定 2 位小数。"""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return ""
    if not math.isfinite(number):
        return ""
    code = str(currency or "").strip().upper()
    if not re.match(r"^[A-Z]{3,8}$", code):
        code = "USD"
    if code == "CREDITS":
        return _js_to_fixed(number, 2)
    symbol = {"CNY": "¥", "USD": "$"}.get(code)
    return f"{symbol}{_js_to_fixed(number, 2)}" if symbol else f"{code} {_js_to_fixed(number, 2)}"


def _parse_moment(value) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.astimezone()
    if isinstance(value, (int, float)) and math.isfinite(value):
        return datetime.fromtimestamp(float(value) / 1000.0, tz=timezone.utc)
    if isinstance(value, str) and value:
        try:
            moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return None


def format_reset_short(resets_at, now: datetime | None = None) -> str:
    """dashboard.js:604-617：'2d 3h' / '3h 10m' / '42m' / '<1m'。"""
    moment = _parse_moment(resets_at)
    if moment is None:
        return ""
    current = _parse_moment(now) or datetime.now().astimezone()
    diff_ms = (moment - current).total_seconds() * 1000
    if diff_ms <= 0:
        return "<1m" if diff_ms >= -60_000 else ""
    total_minutes = max(0, coerce.round_half_up(diff_ms / 60_000))
    days, rest = divmod(total_minutes, 1440)
    hours, minutes = divmod(rest, 60)
    if days > 0:
        return f"{days}d {hours}h" if hours > 0 else f"{days}d"
    if hours > 0:
        return f"{hours}h {minutes}m" if minutes > 0 else f"{hours}h"
    return f"{minutes}m" if minutes > 0 else "<1m"


def format_duration_compact(milliseconds) -> str:
    """dashboard.js:580-587：向下取整到分钟（Math.round）。"""
    total_minutes = max(0, coerce.round_half_up(coerce.as_float(milliseconds) / 60_000))
    hours, minutes = divmod(total_minutes, 60)
    if hours > 0:
        return f"{hours}h {minutes}m"
    if minutes > 0:
        return f"{minutes}m"
    return "0m"


def format_share(share) -> str:
    """dashboard.js:2002-2005：share（0-1）-> '42%' / '<1%'。"""
    percent = coerce.as_float(share) * 100
    if 0 < percent < 1:
        return "<1%"
    return f"{coerce.round_half_up(percent)}%"


def detail_percent_label(value) -> str:
    """toolDetails.js:54-58。"""
    percent = max(0.0, coerce.as_float(value))
    if 0 < percent < 1:
        return "<1%"
    return f"{coerce.round_half_up(min(100.0, percent))}%"


def token_input_percentages(cache_read, cache_miss) -> tuple[float, float]:
    """toolDetails.js:60-68 -> (hit, miss)，0-100。"""
    read = max(0.0, coerce.as_float(cache_read))
    miss = max(0.0, coerce.as_float(cache_miss))
    total = read + miss
    return ((read / total * 100) if total > 0 else 0.0,
            (miss / total * 100) if total > 0 else 0.0)


def format_usage_cost(value, unpriced_tokens, currency: str = "USD",
                      rates: Mapping[str, float] | None = None,
                      unpriced_label: str = "unclassified") -> str:
    """usageAttributionRows.js:15-19：'$1.20 + 34K unclassified' / '— (34K unclassified)'。"""
    missing = max(0, int(coerce.as_float(unpriced_tokens)))
    if missing <= 0:
        return format_cost(value, currency, rates)
    text = f"{format_compact_tokens(missing)} {unpriced_label}"
    if coerce.as_float(value) > 0:
        return f"{format_cost(value, currency, rates)} + {text}"
    return f"— ({text})"


def format_usage_cost_compact(value, unpriced_tokens, currency: str = "USD",
                              rates: Mapping[str, float] | None = None,
                              unit_system: str = "western", locale: str = "en") -> str:
    """usageAttributionRows.js:21-24。"""
    if not (coerce.as_float(unpriced_tokens) > 0):
        return format_cost_compact(value, currency, rates, unit_system=unit_system, locale=locale)
    if coerce.as_float(value) > 0:
        return f"{format_cost_compact(value, currency, rates, unit_system=unit_system, locale=locale)} + ?"
    return "—"


def short_date(key) -> str:
    """dashboard.js:619-622：'2026-03-09' -> '3/9'。"""
    match = re.match(r"^(\d{4})-(\d{2})-(\d{2})", str(key or ""))
    return f"{int(match.group(2))}/{int(match.group(3))}" if match else str(key or "")


def window_pace_remaining_percent(window_minutes, resets_at, now: datetime | None = None) -> float | None:
    """homeOverview.js:143-154：按时间匀速消耗时此刻“应剩”的百分比（0-100）。"""
    try:
        minutes = float(window_minutes)
    except (TypeError, ValueError):
        return None
    moment = _parse_moment(resets_at)
    current = _parse_moment(now) or datetime.now().astimezone()
    if not math.isfinite(minutes) or minutes <= 0 or moment is None:
        return None
    left_ms = (moment - current).total_seconds() * 1000
    duration_ms = minutes * 60_000
    if left_ms < 0 or left_ms > duration_ms:
        return None
    return max(0.0, min(100.0, left_ms / duration_ms * 100))


def window_elapsed_percent(window_minutes, resets_at, now: datetime | None = None) -> float | None:
    """已过时间 / 窗口时长（0-100）；用于额度条的时间刻度。"""
    pace = window_pace_remaining_percent(window_minutes, resets_at, now)
    return None if pace is None else max(0.0, min(100.0, 100.0 - pace))


def format_elapsed(minutes: int) -> str:
    """短时长（如界面上的 '3h 12m'）。"""
    return format_duration_compact(max(0, int(minutes)) * 60_000)


# 与 TM 源文件名同名的别名，便于前端按 TM 叫法查找。
compact_value = format_compact_value
compact_tokens = format_compact_tokens
compact_money = format_cost_compact
js_to_fixed = _js_to_fixed


__all__ = [
    "CURRENCY_RATES",
    "normalize_currency",
    "convert_usd",
    "effective_compact_token_units",
    "supports_localized_compact_token_units",
    "compact_token_unit_threshold",
    "format_compact_value",
    "format_compact_tokens",
    "format_exact_tokens",
    "format_cost",
    "format_cost_compact",
    "format_money",
    "format_reset_short",
    "format_duration_compact",
    "format_share",
    "detail_percent_label",
    "token_input_percentages",
    "format_usage_cost",
    "format_usage_cost_compact",
    "short_date",
    "window_pace_remaining_percent",
    "window_elapsed_percent",
    "format_elapsed",
    "compact_value",
    "compact_tokens",
    "compact_money",
    "js_to_fixed",
]
