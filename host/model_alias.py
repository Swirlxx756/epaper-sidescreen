"""模型名合并规则（唯一入口）。

规则按顺序叠加，只去掉完整词元，不做模糊匹配：

1. 路径前缀：取最后一个 ``/`` 段（``openrouter/...``、``provider/...``）。
2. ``-free``：与正式版合并（``hy4-flash-free`` -> ``hy4-flash``，``hy4-free`` -> ``hy4``；
   OpenRouter 风格的 ``:free`` 同样处理）。
3. 地区后缀：``-sg`` / ``-us`` / ``-eu`` 等。
4. 日期后缀：``-20250101``、``-2025-01-01``、``@20250101`` 等（整串就是日期时保留）。
5. 思考档位 / 变体后缀：``-high`` / ``-low`` / ``-medium`` / ``-thinking`` /
   ``-minimal`` / ``-xhigh`` / ``-tiered`` / ``-tiered-high`` 等。
   ``-max`` 不作为档位：``qwen3-max`` / ``gpt-5.1-codex-max`` 是独立模型。
6. 固定别名：``deepseek-flash`` -> ``deepseek-v4.1-flash``。

``hy4`` 与 ``hy4-flash`` 是两个不同模型，不合并；``-mini``（如 ``gpt-4o-mini``）
也不是思考档位，不处理。原始文件不改，合并只发生在展示层的数据入口。
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Callable

# 固定别名（大小写 / 路径 / 后缀已经处理完之后的键）
_ALIASES = {
    "deepseek-flash": "deepseek-v4.1-flash",
}

_FREE_SUFFIX = re.compile(r"[-_:]free$", re.I)
_REGION_SUFFIX = re.compile(
    r"[-_](?:sg|us|eu|cn|hk|jp|tw|kr|uk|au|ca|in|de|fr|nl|sea|global)$", re.I)
_DATE_SUFFIX = re.compile(r"[-_@]?(?:20\d{2}-?\d{2}-?\d{2}|\d{8})$")
_TAIL_SUFFIX = re.compile(
    r"[-_](?:thinking|tiered(?:[-_][a-z0-9]+)?|xhigh|high|medium|low|minimal)$", re.I)

_MAX_STRIP_PASSES = 8


def canonical_model(name: str) -> str:
    """模型显示 / 合并名：去路径前缀、地区、日期、思考档位与 -free 后缀，再套固定别名。"""
    n = str(name or "").strip().lower()
    parts = [part for part in n.split("/") if part]
    if parts:
        n = parts[-1].strip()
    if _DATE_SUFFIX.fullmatch(n):        # 整串就是日期：不是模型名后缀，不能剥成空串
        return n
    for _ in range(_MAX_STRIP_PASSES):
        stripped = _FREE_SUFFIX.sub("", n)
        stripped = _REGION_SUFFIX.sub("", stripped)
        stripped = _DATE_SUFFIX.sub("", stripped)
        stripped = _TAIL_SUFFIX.sub("", stripped).strip("-_.@ ")
        if not stripped:
            n = ""
            break
        if stripped == n:
            break
        n = stripped
    return _ALIASES.get(n, n)


def merge_model_values(values: Mapping[str, Any] | None,
                       cast: Callable[[Any], Any] = float) -> dict[str, Any]:
    """{原始模型名: 数值} -> {合并后模型名: 数值}，同名累加。"""
    out: dict[str, Any] = {}
    add_model_values(out, values, cast)
    return out


def add_model_values(dst: dict[str, Any], values: Mapping[str, Any] | None,
                     cast: Callable[[Any], Any] = float) -> dict[str, Any]:
    """把 {原始模型名: 数值} 按合并后名字累加进 dst（返回 dst，方便链式调用）。"""
    for name, value in (values or {}).items():
        key = canonical_model(str(name))
        dst[key] = dst.get(key, 0) + cast(value)
    return dst
