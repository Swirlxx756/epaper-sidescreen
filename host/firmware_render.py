"""经典面板：调用固件预览渲染器（epaper_render.exe）出整屏仪表盘，再裁出其中一块面板（见 docs/studio-v4.md 第二轮 A 节）。

不 import 界面入口；协议行编码和 core.helpers.preview_input 等价，渲染器查找位置和 core.helpers.renderer_candidates 一致。
"""
from __future__ import annotations

import hashlib
import logging
import subprocess
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops

log = logging.getLogger("epaper_host.studio")

RENDER_EXE = "epaper_render.exe" if sys.platform == "win32" else "epaper_render"
FIRMWARE_DIR = Path(__file__).resolve().parents[1] / "firmware"
RENDER_TIMEOUT_S = 5.0
CACHE_MAX = 8
KINDS = ("dash", "mouse", "quota", "models", "heat")  # 和 dashboard_v2.KINDS 相同的发送顺序

# 面板在固件 400x300 画面里的裁剪框。面板之间不重叠，也不包含固件的 50% 网点分隔线
# （竖线 x=199，横线 y=72 / 281（左栏 x 6..193）、y=155 / 229（右栏 x 206..393））。
CLASSIC_PANELS: dict[str, dict[str, Any]] = {
    "tokens": {"label": "用量总览", "x": 6, "y": 0, "w": 188, "h": 72},
    "quota": {"label": "额度", "x": 6, "y": 73, "w": 188, "h": 208},
    "status": {"label": "状态栏", "x": 6, "y": 282, "w": 188, "h": 18},
    "activity": {"label": "活动热力图", "x": 206, "y": 0, "w": 188, "h": 155},
    "trend": {"label": "趋势", "x": 206, "y": 156, "w": 188, "h": 73},
    "models": {"label": "模型占比", "x": 206, "y": 230, "w": 188, "h": 70},
    "full": {"label": "整屏", "x": 0, "y": 0, "w": 400, "h": 300},
}

_cache: "OrderedDict[bytes, Image.Image | None]" = OrderedDict()


def renderer_candidates() -> list[Path]:
    here = Path(sys.executable if getattr(sys, "frozen", False) else __file__).resolve().parent
    return [here / RENDER_EXE, FIRMWARE_DIR / "test" / "preview" / "build" / RENDER_EXE]


def find_renderer() -> Path | None:
    return next((p for p in renderer_candidates() if p.is_file()), None)


def encode_input(ctx: dict) -> bytes:
    """ctx 里的 dash / mouse / quota / models / heat 消息 -> 协议行（和 gui.preview_input 一样：编不出来的跳过）。"""
    import epaper_host as host  # 延迟导入
    out = []
    for kind in KINDS:
        msg = ctx.get(kind) if isinstance(ctx, dict) else None
        if kind == "models" and isinstance(ctx, dict) and isinstance(ctx.get("models_wire"), dict):
            msg = ctx["models_wire"]   # MODELS 面板的速率视图（ctx["models"] 留给 studio 数据字段，仍是占比）
        if isinstance(msg, dict):
            try:
                out.append(host.encode(msg))
            except (TypeError, ValueError):
                pass
    return b"".join(out)


def _parse_ppm(data: bytes) -> Image.Image | None:
    try:
        import io
        return Image.open(io.BytesIO(data)).convert("RGB")
    except Exception:  # noqa: BLE001
        return None


def render_dashboard(ctx: dict) -> Image.Image | None:
    """整屏 400x300 RGB 图；exe 不存在、超时或失败时返回 None。按输入字节缓存（最多 8 份）。"""
    exe = find_renderer()
    if exe is None:
        return None
    data = encode_input(ctx)
    key = hashlib.sha1(data).digest() + str(exe).encode("utf-8", "replace")
    if key in _cache:
        _cache.move_to_end(key)
        img = _cache[key]
        return img.copy() if img is not None else None
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    img = None
    try:
        r = subprocess.run([str(exe)], input=data, capture_output=True, timeout=RENDER_TIMEOUT_S, creationflags=flags)
        if r.returncode in (0, 3) and r.stdout.startswith(b"P6"):
            img = _parse_ppm(r.stdout)
    except (subprocess.TimeoutExpired, OSError) as e:
        log.debug("epaper_render failed: %s", e)
    _cache[key] = img
    while len(_cache) > CACHE_MAX:
        _cache.popitem(last=False)
    return img.copy() if img is not None else None


def panel_masks(ctx: dict, panel: str) -> tuple[Image.Image, Image.Image] | None:
    """裁好的 (黑 mask, 红 mask)，均为 '1' 模式、1 = 有墨。渲染器不可用或面板名未知时返回 None。"""
    box = CLASSIC_PANELS.get(panel)
    if box is None:
        return None
    img = render_dashboard(ctx)
    if img is None:
        return None
    crop = img.crop((box["x"], box["y"], box["x"] + box["w"], box["y"] + box["h"]))
    r, g, _b = crop.split()
    # 渲染器只出三色：白 (255,255,255)、黑 (0,0,0)、红 (200,20,20)
    black = r.point(lambda v: 255 if v < 100 else 0).convert("1")
    red = ImageChops.logical_and(r.point(lambda v: 255 if v > 150 else 0).convert("1"),
                                 g.point(lambda v: 255 if v < 100 else 0).convert("1"))
    return black, red
