#!/usr/bin/env python3
"""Tri-color (Black / White / Red) e-paper image dithering engine for 400x300 side-screen.

Provides interactive-speed (<80ms on 400x300) tri-color & monochrome dithering across 7
algorithms, tonal level controls (black/white level, gamma, contrast, brightness,
red chromatic boost, invert), fit/crop/rotate preprocessing, 1-bit dual-plane packing,
and canonical PackBits RLE frame encoding compatible with `todo_page` and ESP32 firmware.

Uses NumPy vectorized wavefront acceleration when available, with a zero-dependency
pure Python + Pillow fallback producing identical outputs.
"""
from __future__ import annotations

import math
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

try:
    import numpy as _np

    _HAS_NUMPY = True
except ImportError:  # pragma: no cover - optional fast-path
    _np = None  # type: ignore[assignment]
    _HAS_NUMPY = False

try:
    import todo_page
except ImportError:  # pragma: no cover - package import fallback
    from . import todo_page


# ---------------------------------------------------------------------------
# Public constants & metadata
# ---------------------------------------------------------------------------
ALGORITHMS: tuple[str, ...] = (
    "waveshare",
    "floyd_steinberg",
    "atkinson",
    "sierra_lite",
    "bayer_4x4",
    "bayer_8x8",
    "threshold",
)

ALGORITHM_LABELS_CN: dict[str, str] = {
    "waveshare": "微雪官方三色抖动",
    "floyd_steinberg": "Floyd-Steinberg 误差扩散",
    "atkinson": "Atkinson 高反差",
    "sierra_lite": "Sierra Lite 快速扩散",
    "bayer_4x4": "Bayer 4×4 有序网点",
    "bayer_8x8": "Bayer 8×8 细腻网点",
    "threshold": "三色色阶版画",
}

FIT_MODES: tuple[str, ...] = ("cover", "contain", "stretch")

FIT_LABELS_CN: dict[str, str] = {
    "cover": "填满裁切 (Cover)",
    "contain": "完整留白 (Contain)",
    "stretch": "拉伸铺满 (Stretch)",
}

DEFAULT_PAPER_RGB: tuple[int, int, int] = (246, 245, 240)
DEFAULT_BLACK_RGB: tuple[int, int, int] = (24, 24, 26)
DEFAULT_RED_RGB: tuple[int, int, int] = (196, 40, 36)

# Physical perceptual lightness of e-paper red pigment (~0.30, matching firmware diffuse.h RED_LIGHT=77/256).
_RED_L: float = 0.30
_ONE_MINUS_RED_L: float = 1.0 - _RED_L
# Exact Voronoi linear boundary constants for palette W=(1, 0), K=(0, 0), R=(_RED_L, 1):
#   d(R) < d(K)  <=>  vr + _RED_L * vl > 0.5 * (1 + _RED_L^2)
#   d(R) < d(W)  <=>  vr - (1 - _RED_L) * vl > 0.5 * _RED_L^2
_VOR_R_VS_K: float = 0.5 * (1.0 + _RED_L * _RED_L)
_VOR_R_VS_W: float = 0.5 * (_RED_L * _RED_L)

# Classic 4x4 Bayer matrix (matches firmware/src/dither.h kBayer)
_BAYER_4X4: tuple[tuple[int, ...], ...] = (
    (0, 8, 2, 10),
    (12, 4, 14, 6),
    (3, 11, 1, 9),
    (15, 7, 13, 5),
)

# Standard recursive 8x8 Bayer matrix (0..63)
_BAYER_8X8: tuple[tuple[int, ...], ...] = (
    (0, 32, 8, 40, 2, 34, 10, 42),
    (48, 16, 56, 24, 50, 18, 58, 26),
    (12, 44, 4, 36, 14, 46, 6, 38),
    (60, 28, 52, 20, 62, 30, 54, 22),
    (3, 35, 11, 43, 1, 33, 9, 41),
    (51, 19, 59, 27, 49, 17, 57, 25),
    (15, 47, 7, 39, 13, 45, 5, 37),
    (63, 31, 55, 23, 61, 29, 53, 21),
)

if _HAS_NUMPY:
    _BAYER_4X4_NP = (_np.asarray(_BAYER_4X4, dtype=_np.float32) + 0.5) / 16.0
    _BAYER_8X8_NP = (_np.asarray(_BAYER_8X8, dtype=_np.float32) + 0.5) / 64.0
else:  # pragma: no cover
    _BAYER_4X4_NP = None
    _BAYER_8X8_NP = None

_BAYER_4X4_PY: tuple[tuple[float, ...], ...] = tuple(
    tuple((v + 0.5) / 16.0 for v in row) for row in _BAYER_4X4
)
_BAYER_8X8_PY: tuple[tuple[float, ...], ...] = tuple(
    tuple((v + 0.5) / 64.0 for v in row) for row in _BAYER_8X8
)


# ---------------------------------------------------------------------------
# Parameter dataclass & safe clamping
# ---------------------------------------------------------------------------
def _clamp_int(val: Any, lo: int, hi: int, default: int) -> int:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    i = int(round(f))
    return lo if i < lo else (hi if i > hi else i)


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return lo if f < lo else (hi if f > hi else f)


def _parse_bool(val: Any, default: bool) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)) and math.isfinite(val):
        return bool(val)
    if isinstance(val, str):
        s = val.strip().lower()
        if s in ("true", "1", "yes", "on"):
            return True
        if s in ("false", "0", "no", "off", ""):
            return False
    return default


def _parse_rotate(val: Any, default: int = 0) -> int:
    if isinstance(val, bool):
        return default
    try:
        f = float(val)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(f):
        return default
    return (int(round(f / 90.0)) * 90) % 360


@dataclass
class DitherParams:
    """Validated parameters for tri-color e-paper image preprocessing and dithering."""

    algorithm: str = "waveshare"
    fit: str = "cover"
    black_level: int = 0
    white_level: int = 255
    gamma: float = 1.0
    contrast: float = 1.0
    brightness: float = 0.0
    red_boost: float = 1.0
    allow_red: bool = True
    invert: bool = False
    rotate: int = 0
    crop_x: float = 0.5
    crop_y: float = 0.5

    def __post_init__(self) -> None:
        self.algorithm = self.algorithm if self.algorithm in ALGORITHMS else "waveshare"
        self.fit = self.fit if self.fit in FIT_MODES else "cover"
        self.black_level = _clamp_int(self.black_level, 0, 254, 0)
        self.white_level = _clamp_int(self.white_level, 1, 255, 255)
        if self.white_level <= self.black_level:
            if self.black_level < 255:
                self.white_level = self.black_level + 1
            else:
                self.black_level = 254
                self.white_level = 255
        self.gamma = _clamp_float(self.gamma, 0.2, 3.0, 1.0)
        self.contrast = _clamp_float(self.contrast, 0.2, 3.0, 1.0)
        self.brightness = _clamp_float(self.brightness, -1.0, 1.0, 0.0)
        self.red_boost = _clamp_float(self.red_boost, 0.0, 3.0, 1.0)
        self.allow_red = _parse_bool(self.allow_red, True)
        self.invert = _parse_bool(self.invert, False)
        self.rotate = _parse_rotate(self.rotate, 0)
        self.crop_x = _clamp_float(self.crop_x, 0.0, 1.0, 0.5)
        self.crop_y = _clamp_float(self.crop_y, 0.0, 1.0, 0.5)

    @classmethod
    def from_dict(cls, d: dict[str, Any] | DitherParams | None) -> DitherParams:
        """Construct clamped DitherParams from a dict (silently ignoring unknown keys)."""
        if isinstance(d, cls):
            return cls(**d.to_dict())
        if not isinstance(d, dict):
            return cls()
        return cls(
            algorithm=d.get("algorithm", "waveshare"),
            fit=d.get("fit", "cover"),
            black_level=d.get("black_level", 0),
            white_level=d.get("white_level", 255),
            gamma=d.get("gamma", 1.0),
            contrast=d.get("contrast", 1.0),
            brightness=d.get("brightness", 0.0),
            red_boost=d.get("red_boost", 1.0),
            allow_red=d.get("allow_red", True),
            invert=d.get("invert", False),
            rotate=d.get("rotate", 0),
            crop_x=d.get("crop_x", 0.5),
            crop_y=d.get("crop_y", 0.5),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "fit": self.fit,
            "black_level": self.black_level,
            "white_level": self.white_level,
            "gamma": self.gamma,
            "contrast": self.contrast,
            "brightness": self.brightness,
            "red_boost": self.red_boost,
            "allow_red": self.allow_red,
            "invert": self.invert,
            "rotate": self.rotate,
            "crop_x": self.crop_x,
            "crop_y": self.crop_y,
        }


# ---------------------------------------------------------------------------
# Image preprocessing (load, alpha composite, rotate, fit/crop, tonal LUT)
# ---------------------------------------------------------------------------
def _load_rgb(source: Image.Image | str | Path) -> Image.Image:
    if isinstance(source, (str, Path)):
        with Image.open(source) as raw:
            img = ImageOps.exif_transpose(raw)
            img.load()
    elif isinstance(source, Image.Image):
        img = source
    else:
        raise TypeError(f"unsupported source type: {type(source).__name__}")

    has_alpha = (
        img.mode in ("RGBA", "LA", "PA", "RGBa", "La")
        or (img.mode == "P" and "transparency" in img.info)
    )
    if has_alpha:
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB") if img.mode != "RGB" else img.copy()


def _apply_rotate_and_fit(
    img: Image.Image,
    width: int,
    height: int,
    params: DitherParams,
) -> Image.Image:
    # Clockwise rotation: 90° CW == Pillow ROTATE_270 (Pillow rotates CCW).
    if params.rotate == 90:
        img = img.transpose(Image.Transpose.ROTATE_270)
    elif params.rotate == 180:
        img = img.transpose(Image.Transpose.ROTATE_180)
    elif params.rotate == 270:
        img = img.transpose(Image.Transpose.ROTATE_90)

    sw, sh = img.size
    if (sw, sh) == (width, height):
        return img

    resample = Image.Resampling.LANCZOS
    if params.fit == "stretch":
        return img.resize((width, height), resample)

    if params.fit == "contain":
        scale = min(width / sw, height / sh)
        nw = max(1, min(width, int(round(sw * scale))))
        nh = max(1, min(height, int(round(sh * scale))))
        resized = img.resize((nw, nh), resample)
        canvas = Image.new("RGB", (width, height), (255, 255, 255))
        ox = int(round((width - nw) * params.crop_x))
        oy = int(round((height - nh) * params.crop_y))
        canvas.paste(resized, (ox, oy))
        return canvas

    # Default: "cover"
    scale = max(width / sw, height / sh)
    nw = max(width, int(round(sw * scale)))
    nh = max(height, int(round(sh * scale)))
    resized = img.resize((nw, nh), resample)
    ox = int(round((nw - width) * params.crop_x))
    oy = int(round((nh - height) * params.crop_y))
    return resized.crop((ox, oy, ox + width, oy + height))


def _build_tonal_lut(params: DitherParams) -> list[float]:
    """Build 256-entry tonal transfer LUT mapping uint8 0..255 -> float in [0.0, 1.0].

    Order: black/white levels -> midtone gamma (t ** (1/gamma), >1 brightens midtones)
           -> contrast around 0.5 -> brightness offset -> clamp -> optional invert.
    """
    blk = params.black_level
    inv_span = 1.0 / (params.white_level - blk)
    inv_gamma = 1.0 / params.gamma
    contrast = params.contrast
    brightness = params.brightness
    invert = params.invert

    lut: list[float] = [0.0] * 256
    for v in range(256):
        if v <= blk:
            t = 0.0
        elif v >= params.white_level:
            t = 1.0
        else:
            t = (v - blk) * inv_span
        if inv_gamma != 1.0 and 0.0 < t < 1.0:
            t = t ** inv_gamma
        if contrast != 1.0:
            t = (t - 0.5) * contrast + 0.5
        if brightness != 0.0:
            t = t + brightness
        if t <= 0.0:
            t = 0.0
        elif t >= 1.0:
            t = 1.0
        if invert:
            t = 1.0 - t
        lut[v] = t
    return lut


# ---------------------------------------------------------------------------
# NumPy fast-path core (all 7 algorithms, <40ms on 400x300)
# ---------------------------------------------------------------------------
def _wavefront_diffuse_np(
    L: Any,
    R: Any | None,
    algorithm: str,
) -> Any:
    """Vectorized skewed-wavefront error diffusion in Fortran column-major layout.

    Uses coordinate skew `c = x + 2*y + 2` so every pixel on the same column `c`
    has zero mutual dependencies across all four kernels (`waveshare`,
    `floyd_steinberg`, `atkinson`, `sierra_lite`), letting NumPy process each
    anti-diagonal in one contiguous SIMD slice.
    """
    h, w = L.shape
    sw = w + 2 * h + 6
    sL = _np.zeros((h + 2, sw), dtype=_np.float32, order="F")
    yy = _np.arange(h, dtype=_np.intp)[:, None]
    xx = _np.arange(w, dtype=_np.intp)[None, :] + 2 * yy + 2
    sL[:h, :][yy, xx] = L

    use_red = R is not None
    if use_red:
        sR = _np.zeros((h + 2, sw), dtype=_np.float32, order="F")
        sR[:h, :][yy, xx] = R
    else:
        sR = None

    sOut = _np.zeros((h, sw), dtype=_np.uint8, order="F")

    is_waveshare = algorithm == "waveshare"
    is_fs = algorithm == "floyd_steinberg"
    is_atkinson = algorithm == "atkinson"
    # else sierra_lite

    c_end = w + 2 * h
    red_l = _RED_L
    one_m_red = _ONE_MINUS_RED_L
    vor_rk = _VOR_R_VS_K
    vor_rw = _VOR_R_VS_W

    if use_red:
        for c in range(2, c_end):
            y0 = (c - w) // 2
            if y0 < 0:
                y0 = 0
            y1 = (c - 2) // 2 + 1
            if y1 > h:
                y1 = h

            vl = _np.clip(sL[y0:y1, c], 0.0, 1.0)
            vr = _np.clip(sR[y0:y1, c], 0.0, 1.0)

            is_r = (vr + red_l * vl > vor_rk) & (vr - one_m_red * vl > vor_rw)
            is_k = (~is_r) & (vl < 0.5)

            # Encode: 0=white, 1=black, 2=red
            code = is_k.view(_np.uint8) + (is_r.view(_np.uint8) << 1)
            sOut[y0:y1, c] = code

            # Palette values & quantization errors
            el = vl - _np.where(is_r, red_l, _np.where(is_k, 0.0, 1.0))
            er = vr - is_r.astype(_np.float32)

            if is_waveshare:
                # Waveshare scripts.h half-damped /32 kernel:
                # interior: (0,+1)=7/32, (+1,-1)=3/32, (+1,0)=5/32, (+1,+1)=1/32
                sL[y0:y1, c + 1] += el * 0.21875
                sL[y0 + 1:y1 + 1, c + 1] += el * 0.09375
                sL[y0 + 1:y1 + 1, c + 2] += el * 0.15625
                sL[y0 + 1:y1 + 1, c + 3] += el * 0.03125

                sR[y0:y1, c + 1] += er * 0.21875
                sR[y0 + 1:y1 + 1, c + 1] += er * 0.09375
                sR[y0 + 1:y1 + 1, c + 2] += er * 0.15625
                sR[y0 + 1:y1 + 1, c + 3] += er * 0.03125

                # Exact edge adjustments from scripts.h lines 316-322:
                # x == 0 occurs at last element (y1 - 1) when c == 2 + 2*(y1 - 1)
                if c == 2 * y1:
                    sL[y1, c + 2] += el[-1] * 0.0625   # +2/32 -> 7/32
                    sL[y1, c + 3] += el[-1] * 0.03125  # +1/32 -> 2/32
                    sR[y1, c + 2] += er[-1] * 0.0625
                    sR[y1, c + 3] += er[-1] * 0.03125
                # x == w - 1 occurs at first element (y0) when c == w + 1 + 2*y0
                if w > 1 and c == w + 1 + 2 * y0:
                    sL[y0 + 1, c + 1] += el[0] * 0.125  # +4/32 -> 7/32
                    sL[y0 + 1, c + 2] += el[0] * 0.125  # +4/32 -> 9/32
                    sR[y0 + 1, c + 1] += er[0] * 0.125
                    sR[y0 + 1, c + 2] += er[0] * 0.125
            elif is_fs:
                sL[y0:y1, c + 1] += el * 0.4375
                sL[y0 + 1:y1 + 1, c + 1] += el * 0.1875
                sL[y0 + 1:y1 + 1, c + 2] += el * 0.3125
                sL[y0 + 1:y1 + 1, c + 3] += el * 0.0625

                sR[y0:y1, c + 1] += er * 0.4375
                sR[y0 + 1:y1 + 1, c + 1] += er * 0.1875
                sR[y0 + 1:y1 + 1, c + 2] += er * 0.3125
                sR[y0 + 1:y1 + 1, c + 3] += er * 0.0625
            elif is_atkinson:
                e8l = el * 0.125
                sL[y0:y1, c + 1] += e8l
                sL[y0:y1, c + 2] += e8l
                sL[y0 + 1:y1 + 1, c + 1] += e8l
                sL[y0 + 1:y1 + 1, c + 2] += e8l
                sL[y0 + 1:y1 + 1, c + 3] += e8l
                sL[y0 + 2:y1 + 2, c + 4] += e8l

                e8r = er * 0.125
                sR[y0:y1, c + 1] += e8r
                sR[y0:y1, c + 2] += e8r
                sR[y0 + 1:y1 + 1, c + 1] += e8r
                sR[y0 + 1:y1 + 1, c + 2] += e8r
                sR[y0 + 1:y1 + 1, c + 3] += e8r
                sR[y0 + 2:y1 + 2, c + 4] += e8r
            else:  # sierra_lite
                sL[y0:y1, c + 1] += el * 0.5
                e4l = el * 0.25
                sL[y0 + 1:y1 + 1, c + 1] += e4l
                sL[y0 + 1:y1 + 1, c + 2] += e4l

                sR[y0:y1, c + 1] += er * 0.5
                e4r = er * 0.25
                sR[y0 + 1:y1 + 1, c + 1] += e4r
                sR[y0 + 1:y1 + 1, c + 2] += e4r
    else:
        # Monochrome fast-path (single luminance channel -> ~2x faster)
        for c in range(2, c_end):
            y0 = (c - w) // 2
            if y0 < 0:
                y0 = 0
            y1 = (c - 2) // 2 + 1
            if y1 > h:
                y1 = h

            vl = _np.clip(sL[y0:y1, c], 0.0, 1.0)
            is_k = vl < 0.5
            sOut[y0:y1, c] = is_k.view(_np.uint8)
            el = vl - _np.where(is_k, 0.0, 1.0)

            if is_waveshare:
                sL[y0:y1, c + 1] += el * 0.21875
                sL[y0 + 1:y1 + 1, c + 1] += el * 0.09375
                sL[y0 + 1:y1 + 1, c + 2] += el * 0.15625
                sL[y0 + 1:y1 + 1, c + 3] += el * 0.03125
                if c == 2 * y1:
                    sL[y1, c + 2] += el[-1] * 0.0625
                    sL[y1, c + 3] += el[-1] * 0.03125
                if w > 1 and c == w + 1 + 2 * y0:
                    sL[y0 + 1, c + 1] += el[0] * 0.125
                    sL[y0 + 1, c + 2] += el[0] * 0.125
            elif is_fs:
                sL[y0:y1, c + 1] += el * 0.4375
                sL[y0 + 1:y1 + 1, c + 1] += el * 0.1875
                sL[y0 + 1:y1 + 1, c + 2] += el * 0.3125
                sL[y0 + 1:y1 + 1, c + 3] += el * 0.0625
            elif is_atkinson:
                e8l = el * 0.125
                sL[y0:y1, c + 1] += e8l
                sL[y0:y1, c + 2] += e8l
                sL[y0 + 1:y1 + 1, c + 1] += e8l
                sL[y0 + 1:y1 + 1, c + 2] += e8l
                sL[y0 + 1:y1 + 1, c + 3] += e8l
                sL[y0 + 2:y1 + 2, c + 4] += e8l
            else:  # sierra_lite
                sL[y0:y1, c + 1] += el * 0.5
                e4l = el * 0.25
                sL[y0 + 1:y1 + 1, c + 1] += e4l
                sL[y0 + 1:y1 + 1, c + 2] += e4l

    return sOut[yy, xx]


def _dither_core_np(
    img: Image.Image,
    params: DitherParams,
    paper_rgb: tuple[int, int, int],
    black_rgb: tuple[int, int, int],
    red_rgb: tuple[int, int, int],
) -> tuple[Image.Image, Image.Image, Image.Image]:
    w, h = img.size
    lut = _np.asarray(_build_tonal_lut(params), dtype=_np.float32)
    arr = _np.asarray(img, dtype=_np.uint8)
    rgb = lut[arr]

    r = rgb[:, :, 0]
    g = rgb[:, :, 1]
    b = rgb[:, :, 2]

    L = 0.299 * r + 0.587 * g + 0.114 * b
    use_red = params.allow_red and params.red_boost > 0.0

    if use_red:
        gb_ref = _np.maximum(g, 0.65 * b)
        red = _np.clip(_np.maximum(0.0, r - gb_ref) * params.red_boost, 0.0, 1.0)
        # Keep (L, red) strictly inside the physically representable BWR gamut triangle.
        L = _np.clip(L, red * _RED_L, 1.0 - red * _ONE_MINUS_RED_L)
    else:
        red = None

    alg = params.algorithm
    if alg == "threshold":
        if use_red:
            is_r = (red + _RED_L * L > _VOR_R_VS_K) & (red - _ONE_MINUS_RED_L * L > _VOR_R_VS_W)
            is_k = (~is_r) & (L < 0.5)
            code = is_k.view(_np.uint8) + (is_r.view(_np.uint8) << 1)
        else:
            code = (L < 0.5).view(_np.uint8)
    elif alg in ("bayer_4x4", "bayer_8x8"):
        mat = _BAYER_4X4_NP if alg == "bayer_4x4" else _BAYER_8X8_NP
        n = mat.shape[0]
        thresh = _np.tile(mat, ((h + n - 1) // n, (w + n - 1) // n))[:h, :w]
        if use_red:
            fr = red
            fw = _np.maximum(0.0, L - fr * _RED_L)
            fk = _np.maximum(0.0, 1.0 - fw - fr)
            is_k = thresh < fk
            is_r = (~is_k) & (thresh < fk + fr)
            code = is_k.view(_np.uint8) + (is_r.view(_np.uint8) << 1)
        else:
            code = (L < thresh).view(_np.uint8)
    else:
        code = _wavefront_diffuse_np(L, red, alg)

    black_bytes = _np.packbits(code == 1, axis=1, bitorder="big").tobytes()
    red_bytes = _np.packbits(code == 2, axis=1, bitorder="big").tobytes()
    black_mask = Image.frombytes("1", (w, h), black_bytes)
    red_mask = Image.frombytes("1", (w, h), red_bytes)

    pal = _np.asarray((paper_rgb, black_rgb, red_rgb), dtype=_np.uint8)
    preview_rgb = Image.fromarray(pal[code], mode="RGB")
    return preview_rgb, black_mask, red_mask


# ---------------------------------------------------------------------------
# Pure Python + Pillow fallback core (zero non-PIL dependencies)
# ---------------------------------------------------------------------------
def _pack_codes_to_masks_py(
    codes: bytearray,
    w: int,
    h: int,
) -> tuple[Image.Image, Image.Image]:
    row_bytes = (w + 7) // 8
    b_buf = bytearray(row_bytes * h)
    r_buf = bytearray(row_bytes * h)
    for y in range(h):
        src_off = y * w
        dst_off = y * row_bytes
        for bx in range(row_bytes):
            x0 = bx * 8
            bb = 0
            rb = 0
            lim = 8 if x0 + 8 <= w else w - x0
            for bit in range(lim):
                c = codes[src_off + x0 + bit]
                if c == 1:
                    bb |= 0x80 >> bit
                elif c == 2:
                    rb |= 0x80 >> bit
            b_buf[dst_off + bx] = bb
            r_buf[dst_off + bx] = rb
    return (
        Image.frombytes("1", (w, h), bytes(b_buf)),
        Image.frombytes("1", (w, h), bytes(r_buf)),
    )


def _dither_core_py(
    img: Image.Image,
    params: DitherParams,
    paper_rgb: tuple[int, int, int],
    black_rgb: tuple[int, int, int],
    red_rgb: tuple[int, int, int],
) -> tuple[Image.Image, Image.Image, Image.Image]:
    w, h = img.size
    lut = _build_tonal_lut(params)
    raw = img.tobytes()
    n_px = w * h

    use_red = params.allow_red and params.red_boost > 0.0
    red_boost = params.red_boost
    red_l = _RED_L
    one_m_red = _ONE_MINUS_RED_L

    L = [0.0] * n_px
    R = [0.0] * n_px if use_red else None

    if use_red:
        assert R is not None
        for i in range(n_px):
            o = i * 3
            rv = lut[raw[o]]
            gv = lut[raw[o + 1]]
            bv = lut[raw[o + 2]]
            lv = 0.299 * rv + 0.587 * gv + 0.114 * bv
            gb_ref = gv if gv >= 0.65 * bv else 0.65 * bv
            rr = (rv - gb_ref) * red_boost if rv > gb_ref else 0.0
            if rr > 1.0:
                rr = 1.0
            lo_l = rr * red_l
            hi_l = 1.0 - rr * one_m_red
            if lv < lo_l:
                lv = lo_l
            elif lv > hi_l:
                lv = hi_l
            L[i] = lv
            R[i] = rr
    else:
        for i in range(n_px):
            o = i * 3
            L[i] = 0.299 * lut[raw[o]] + 0.587 * lut[raw[o + 1]] + 0.114 * lut[raw[o + 2]]

    alg = params.algorithm
    codes = bytearray(n_px)
    vor_rk = _VOR_R_VS_K
    vor_rw = _VOR_R_VS_W

    if alg == "threshold":
        if use_red:
            assert R is not None
            for i in range(n_px):
                vl = L[i]
                vr = R[i]
                if vr + red_l * vl > vor_rk and vr - one_m_red * vl > vor_rw:
                    codes[i] = 2
                elif vl < 0.5:
                    codes[i] = 1
        else:
            for i in range(n_px):
                if L[i] < 0.5:
                    codes[i] = 1
    elif alg in ("bayer_4x4", "bayer_8x8"):
        mat = _BAYER_4X4_PY if alg == "bayer_4x4" else _BAYER_8X8_PY
        mask = 3 if alg == "bayer_4x4" else 7
        if use_red:
            assert R is not None
            for y in range(h):
                row_m = mat[y & mask]
                base = y * w
                for x in range(w):
                    i = base + x
                    t = row_m[x & mask]
                    fr = R[i]
                    fw = L[i] - fr * red_l
                    if fw < 0.0:
                        fw = 0.0
                    fk = 1.0 - fw - fr
                    if fk < 0.0:
                        fk = 0.0
                    if t < fk:
                        codes[i] = 1
                    elif t < fk + fr:
                        codes[i] = 2
        else:
            for y in range(h):
                row_m = mat[y & mask]
                base = y * w
                for x in range(w):
                    i = base + x
                    if L[i] < row_m[x & mask]:
                        codes[i] = 1
    else:
        # Error diffusion (waveshare / floyd_steinberg / atkinson / sierra_lite)
        pad = w + 4
        eL0 = [0.0] * pad
        eL1 = [0.0] * pad
        eL2 = [0.0] * pad
        eR0 = [0.0] * pad if use_red else None
        eR1 = [0.0] * pad if use_red else None
        eR2 = [0.0] * pad if use_red else None

        is_waveshare = alg == "waveshare"
        is_fs = alg == "floyd_steinberg"
        is_atkinson = alg == "atkinson"

        for y in range(h):
            base = y * w
            for x in range(w):
                i = base + x
                xi = x + 1
                vl = L[i] + eL0[xi]
                if vl < 0.0:
                    vl = 0.0
                elif vl > 1.0:
                    vl = 1.0

                if use_red:
                    assert R is not None and eR0 is not None and eR1 is not None and eR2 is not None
                    vr = R[i] + eR0[xi]
                    if vr < 0.0:
                        vr = 0.0
                    elif vr > 1.0:
                        vr = 1.0
                    if vr + red_l * vl > vor_rk and vr - one_m_red * vl > vor_rw:
                        codes[i] = 2
                        el = vl - red_l
                        er = vr - 1.0
                    elif vl < 0.5:
                        codes[i] = 1
                        el = vl
                        er = vr
                    else:
                        el = vl - 1.0
                        er = vr

                    if is_waveshare:
                        if x == 0:
                            eL0[xi + 1] += el * 0.21875
                            eL1[xi] += el * 0.21875
                            eL1[xi + 1] += el * 0.0625
                            eR0[xi + 1] += er * 0.21875
                            eR1[xi] += er * 0.21875
                            eR1[xi + 1] += er * 0.0625
                        elif x == w - 1:
                            eL1[xi - 1] += el * 0.21875
                            eL1[xi] += el * 0.28125
                            eR1[xi - 1] += er * 0.21875
                            eR1[xi] += er * 0.28125
                        else:
                            eL0[xi + 1] += el * 0.21875
                            eL1[xi - 1] += el * 0.09375
                            eL1[xi] += el * 0.15625
                            eL1[xi + 1] += el * 0.03125
                            eR0[xi + 1] += er * 0.21875
                            eR1[xi - 1] += er * 0.09375
                            eR1[xi] += er * 0.15625
                            eR1[xi + 1] += er * 0.03125
                    elif is_fs:
                        eL0[xi + 1] += el * 0.4375
                        eL1[xi - 1] += el * 0.1875
                        eL1[xi] += el * 0.3125
                        eL1[xi + 1] += el * 0.0625
                        eR0[xi + 1] += er * 0.4375
                        eR1[xi - 1] += er * 0.1875
                        eR1[xi] += er * 0.3125
                        eR1[xi + 1] += er * 0.0625
                    elif is_atkinson:
                        e8l = el * 0.125
                        eL0[xi + 1] += e8l
                        eL0[xi + 2] += e8l
                        eL1[xi - 1] += e8l
                        eL1[xi] += e8l
                        eL1[xi + 1] += e8l
                        eL2[xi] += e8l
                        e8r = er * 0.125
                        eR0[xi + 1] += e8r
                        eR0[xi + 2] += e8r
                        eR1[xi - 1] += e8r
                        eR1[xi] += e8r
                        eR1[xi + 1] += e8r
                        eR2[xi] += e8r
                    else:  # sierra_lite
                        eL0[xi + 1] += el * 0.5
                        e4l = el * 0.25
                        eL1[xi - 1] += e4l
                        eL1[xi] += e4l
                        eR0[xi + 1] += er * 0.5
                        e4r = er * 0.25
                        eR1[xi - 1] += e4r
                        eR1[xi] += e4r
                else:
                    if vl < 0.5:
                        codes[i] = 1
                        el = vl
                    else:
                        el = vl - 1.0

                    if is_waveshare:
                        if x == 0:
                            eL0[xi + 1] += el * 0.21875
                            eL1[xi] += el * 0.21875
                            eL1[xi + 1] += el * 0.0625
                        elif x == w - 1:
                            eL1[xi - 1] += el * 0.21875
                            eL1[xi] += el * 0.28125
                        else:
                            eL0[xi + 1] += el * 0.21875
                            eL1[xi - 1] += el * 0.09375
                            eL1[xi] += el * 0.15625
                            eL1[xi + 1] += el * 0.03125
                    elif is_fs:
                        eL0[xi + 1] += el * 0.4375
                        eL1[xi - 1] += el * 0.1875
                        eL1[xi] += el * 0.3125
                        eL1[xi + 1] += el * 0.0625
                    elif is_atkinson:
                        e8l = el * 0.125
                        eL0[xi + 1] += e8l
                        eL0[xi + 2] += e8l
                        eL1[xi - 1] += e8l
                        eL1[xi] += e8l
                        eL1[xi + 1] += e8l
                        eL2[xi] += e8l
                    else:  # sierra_lite
                        eL0[xi + 1] += el * 0.5
                        e4l = el * 0.25
                        eL1[xi - 1] += e4l
                        eL1[xi] += e4l

            eL0, eL1, eL2 = eL1, eL2, [0.0] * pad
            if use_red:
                eR0, eR1, eR2 = eR1, eR2, [0.0] * pad

    black_mask, red_mask = _pack_codes_to_masks_py(codes, w, h)
    preview_rgb = Image.new("RGB", (w, h), paper_rgb)
    preview_rgb.paste(black_rgb, mask=black_mask)
    preview_rgb.paste(red_rgb, mask=red_mask)
    return preview_rgb, black_mask, red_mask


# ---------------------------------------------------------------------------
# Bounded LRU caches for decoded & fitted RGB images (avoids disk I/O + resize
# on every tonal/dither slider drag)
# ---------------------------------------------------------------------------
_SOURCE_RGB_CACHE_MAX = 8
_SOURCE_RGB_CACHE: OrderedDict[tuple[Any, ...], Image.Image] = OrderedDict()
_FITTED_RGB_CACHE_MAX = 32
_FITTED_RGB_CACHE: OrderedDict[tuple[Any, ...], Image.Image] = OrderedDict()


def clear_image_cache() -> None:
    """Clear decoded source and resized RGB caches."""
    _SOURCE_RGB_CACHE.clear()
    _FITTED_RGB_CACHE.clear()


def _file_stat_key(source: str | Path) -> tuple[str, int, int] | None:
    try:
        p = Path(source)
        st = p.stat()
        return (str(p.resolve()), int(st.st_mtime_ns), int(st.st_size))
    except OSError:
        return None


def _get_fitted_rgb(
    source: Image.Image | str | Path,
    width: int,
    height: int,
    params: DitherParams,
) -> Image.Image:
    if isinstance(source, (str, Path)):
        fstat = _file_stat_key(source)
        if fstat is not None:
            fit_key = (
                fstat[0],
                fstat[1],
                fstat[2],
                params.rotate,
                params.fit,
                round(params.crop_x, 4),
                round(params.crop_y, 4),
                int(width),
                int(height),
            )
            cached_fit = _FITTED_RGB_CACHE.get(fit_key)
            if cached_fit is not None:
                _FITTED_RGB_CACHE.move_to_end(fit_key)
                return cached_fit

            rgb = _SOURCE_RGB_CACHE.get(fstat)
            if rgb is not None:
                _SOURCE_RGB_CACHE.move_to_end(fstat)
            else:
                rgb = _load_rgb(source)
                _SOURCE_RGB_CACHE[fstat] = rgb
                while len(_SOURCE_RGB_CACHE) > _SOURCE_RGB_CACHE_MAX:
                    _SOURCE_RGB_CACHE.popitem(last=False)

            fitted = _apply_rotate_and_fit(rgb, width, height, params)
            _FITTED_RGB_CACHE[fit_key] = fitted
            while len(_FITTED_RGB_CACHE) > _FITTED_RGB_CACHE_MAX:
                _FITTED_RGB_CACHE.popitem(last=False)
            return fitted

    rgb = _load_rgb(source)
    return _apply_rotate_and_fit(rgb, width, height, params)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def dither_image(
    source: Image.Image | str | Path,
    width: int = 400,
    height: int = 300,
    params: DitherParams | dict[str, Any] | None = None,
    paper_rgb: tuple[int, int, int] = DEFAULT_PAPER_RGB,
    black_rgb: tuple[int, int, int] = DEFAULT_BLACK_RGB,
    red_rgb: tuple[int, int, int] = DEFAULT_RED_RGB,
) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Dither `source` into `(preview_rgb, black_mask, red_mask)` of size `(width, height)`.

    - `preview_rgb`: mode `"RGB"`, containing only `paper_rgb`, `black_rgb`, `red_rgb`.
    - `black_mask`, `red_mask`: mode `"1"`, nonzero = ink, strictly mutually exclusive.
    """
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid target dimensions: {width}x{height}")

    p = DitherParams.from_dict(params)
    fitted = _get_fitted_rgb(source, width, height, p)

    if _HAS_NUMPY:
        return _dither_core_np(fitted, p, paper_rgb, black_rgb, red_rgb)
    return _dither_core_py(fitted, p, paper_rgb, black_rgb, red_rgb)


def _ensure_1bit(mask: Image.Image) -> Image.Image:
    if mask.mode == "1":
        return mask
    return mask.convert("L").point(lambda v: 255 if v >= 128 else 0, mode="1")


def masks_to_plane_bytes(
    black_mask: Image.Image,
    red_mask: Image.Image,
) -> tuple[bytes, bytes]:
    """Pack `(black_mask, red_mask)` into MSB-first bit-plane byte buffers (`1` = ink).

    Supports arbitrary byte-aligned widths (`width % 8 == 0`, including 400x300 -> 15000 bytes
    each), matching `todo_page.pack_plane` bit layout.
    """
    if black_mask.size != red_mask.size:
        raise ValueError(
            f"mask size mismatch: black={black_mask.size}, red={red_mask.size}"
        )
    w, h = black_mask.size
    if w <= 0 or h <= 0 or (w % 8) != 0:
        raise ValueError(
            f"width must be positive and a multiple of 8, got {w}x{h}"
        )
    b1 = _ensure_1bit(black_mask)
    r1 = _ensure_1bit(red_mask)
    expected = (w // 8) * h
    b_bytes = b1.tobytes()
    r_bytes = r1.tobytes()
    if len(b_bytes) != expected or len(r_bytes) != expected:  # pragma: no cover
        raise ValueError(
            f"unexpected packed plane length: ({len(b_bytes)}, {len(r_bytes)}) != {expected}"
        )
    return b_bytes, r_bytes


def encode_dithered_frame(
    source: Image.Image | str | Path,
    params: DitherParams | dict[str, Any] | None = None,
    img_id: str = "todo",
    max_compressed: int = 32768,
) -> dict[str, Any]:
    """Dither `source` to 400x300 and PackBits-encode both bit planes using `todo_page`.

    Returns a dictionary containing preview image, raw 15000-byte planes, canonical PackBits
    payload, size, crc32, capacity flags (`fits_legacy_12k`, `fits_32k`, `fits_max`), and
    protocol frames (`img_begin` / `img_chunk`... / `img_end`).
    """
    preview_rgb, black_mask, red_mask = dither_image(
        source, width=todo_page.W, height=todo_page.H, params=params
    )
    b_bytes, r_bytes = masks_to_plane_bytes(black_mask, red_mask)
    payload_bytes = todo_page.packbits_encode(b_bytes) + todo_page.packbits_encode(r_bytes)
    size = len(payload_bytes)
    crc = todo_page.crc32(payload_bytes)
    return {
        "preview": preview_rgb,
        "black": b_bytes,
        "red": r_bytes,
        "payload": payload_bytes,
        "size": size,
        "crc": crc,
        "fits_legacy_12k": size <= 12288,
        "fits_32k": size <= 32768,
        "fits_max": size <= max_compressed,
        "img_id": img_id,
        "frames": todo_page.build_frames(payload_bytes, img_id=img_id),
    }
