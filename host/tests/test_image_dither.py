"""Unit tests for host/image_dither.py: tri-color dithering, tonal controls,
fit/crop/rotate, NumPy vs pure-Python parity, dual-plane packing, PackBits RLE
roundtrip, and 400x300 interactive performance benchmark.
"""
from __future__ import annotations

import math
import sys
import tempfile
import time
import unittest
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import image_dither as idith
import todo_page as tp


def _make_tricolor_test_image(w: int = 400, h: int = 300) -> Image.Image:
    """Rich synthetic test image: grayscale ramp, red/pink/maroon ramps, green/blue/yellow bars."""
    img = Image.new("RGB", (w, h), (255, 255, 255))
    px = img.load()
    for y in range(h):
        band = (y * 5) // h
        for x in range(w):
            t = int(round(x * 255 / max(1, w - 1)))
            if band == 0:
                # Neutral grayscale ramp 0..255
                px[x, y] = (t, t, t)
            elif band == 1:
                # Black -> Pure Red -> White ramp
                if x < w // 2:
                    r = int(round(x * 255 / max(1, w // 2 - 1)))
                    px[x, y] = (r, 0, 0)
                else:
                    g = int(round((x - w // 2) * 255 / max(1, w - w // 2 - 1)))
                    px[x, y] = (255, g, g)
            elif band == 2:
                # Warm orange / crimson / skin tones
                px[x, y] = (255, t, t // 3)
            elif band == 3:
                # Cool colors: green / cyan / blue
                if x < w // 3:
                    px[x, y] = (0, t, 0)
                elif x < (2 * w) // 3:
                    px[x, y] = (0, 200, t)
                else:
                    px[x, y] = (0, 0, t)
            else:
                # Diagonal frequency texture
                v = int(127.5 + 127.5 * math.sin(x * 0.13) * math.cos(y * 0.17))
                r = min(255, int(v * 1.4)) if (x // 40) % 2 == 0 else v
                px[x, y] = (r, v // 2, v // 2)
    return img


def _count_ink(mask: Image.Image) -> int:
    """Count nonzero (ink) pixels in a mode '1' image."""
    return mask.convert("L").histogram()[255]


def _decode_dual_packbits(payload: bytes, plane_bytes: int = tp.PLANE_BYTES) -> tuple[bytes, bytes]:
    """Decode two concatenated independent PackBits streams (matching firmware img_rx.h)."""
    planes: list[bytes] = []
    i, n = 0, len(payload)
    for _ in range(2):
        out = bytearray()
        while len(out) < plane_bytes:
            if i >= n:
                raise ValueError("truncated PackBits stream")
            c = payload[i]
            i += 1
            if c < 128:
                count = c + 1
                if i + count > n:
                    raise ValueError("truncated literal")
                out.extend(payload[i:i + count])
                i += count
            elif c > 128:
                if i >= n:
                    raise ValueError("truncated repeat")
                out.extend(bytes([payload[i]]) * (257 - c))
                i += 1
        if len(out) != plane_bytes:
            raise ValueError(f"plane overran: {len(out)} != {plane_bytes}")
        planes.append(bytes(out))
    if i != n:
        raise ValueError(f"trailing bytes after two planes: {n - i}")
    return planes[0], planes[1]


class ContractAndParamsTests(unittest.TestCase):
    def test_public_constants_and_labels(self):
        self.assertEqual(
            idith.ALGORITHMS,
            (
                "waveshare",
                "floyd_steinberg",
                "atkinson",
                "sierra_lite",
                "bayer_4x4",
                "bayer_8x8",
                "threshold",
            ),
        )
        for alg in idith.ALGORITHMS:
            self.assertIn(alg, idith.ALGORITHM_LABELS_CN)
            self.assertTrue(idith.ALGORITHM_LABELS_CN[alg].strip())

        self.assertEqual(idith.FIT_MODES, ("cover", "contain", "stretch"))
        for fm in idith.FIT_MODES:
            self.assertIn(fm, idith.FIT_LABELS_CN)
            self.assertTrue(idith.FIT_LABELS_CN[fm].strip())

    def test_dither_params_defaults_and_roundtrip(self):
        p = idith.DitherParams()
        d = p.to_dict()
        self.assertEqual(d["algorithm"], "waveshare")
        self.assertEqual(d["fit"], "cover")
        self.assertEqual(d["black_level"], 0)
        self.assertEqual(d["white_level"], 255)
        self.assertEqual(d["gamma"], 1.0)
        self.assertEqual(d["contrast"], 1.0)
        self.assertEqual(d["brightness"], 0.0)
        self.assertEqual(d["red_boost"], 1.0)
        self.assertIs(d["allow_red"], True)
        self.assertIs(d["invert"], False)
        self.assertEqual(d["rotate"], 0)
        self.assertEqual(d["crop_x"], 0.5)
        self.assertEqual(d["crop_y"], 0.5)
        self.assertEqual(idith.DitherParams.from_dict(d), p)

    def test_dither_params_clamping_and_unknown_keys(self):
        dirty = {
            "algorithm": "nonexistent",
            "fit": "weird",
            "black_level": -50,
            "white_level": 999,
            "gamma": 99.0,
            "contrast": -5.0,
            "brightness": 2.5,
            "red_boost": -1.0,
            "allow_red": "false",
            "invert": "true",
            "rotate": -90,
            "crop_x": 5.0,
            "crop_y": -2.0,
            # Extra widget props must be ignored safely
            "image_path": "photo.png",
            "caption": "hello",
            "show_frame": True,
        }
        p = idith.DitherParams.from_dict(dirty)
        self.assertEqual(p.algorithm, "waveshare")
        self.assertEqual(p.fit, "cover")
        self.assertEqual(p.black_level, 0)
        self.assertEqual(p.white_level, 255)
        self.assertEqual(p.gamma, 3.0)
        self.assertEqual(p.contrast, 0.2)
        self.assertEqual(p.brightness, 1.0)
        self.assertEqual(p.red_boost, 0.0)
        self.assertIs(p.allow_red, False)
        self.assertIs(p.invert, True)
        self.assertEqual(p.rotate, 270)
        self.assertEqual(p.crop_x, 1.0)
        self.assertEqual(p.crop_y, 0.0)

        # black_level >= white_level must never divide by zero
        p2 = idith.DitherParams.from_dict({"black_level": 200, "white_level": 100})
        self.assertLess(p2.black_level, p2.white_level)
        p3 = idith.DitherParams.from_dict({"black_level": 254, "white_level": 0})
        self.assertEqual((p3.black_level, p3.white_level), (254, 255))

        # NaN / Inf / bad types fall back to defaults
        p4 = idith.DitherParams.from_dict({
            "gamma": float("nan"),
            "contrast": float("inf"),
            "brightness": "oops",
            "rotate": "not_a_number",
            "black_level": None,
        })
        self.assertEqual(p4.gamma, 1.0)
        self.assertEqual(p4.contrast, 1.0)
        self.assertEqual(p4.brightness, 0.0)
        self.assertEqual(p4.rotate, 0)
        self.assertEqual(p4.black_level, 0)

        # None / non-dict
        self.assertEqual(idith.DitherParams.from_dict(None), idith.DitherParams())
        self.assertEqual(idith.DitherParams.from_dict("bad"), idith.DitherParams())  # type: ignore[arg-type]


class AlgorithmsAndColorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rich_img = _make_tricolor_test_image(160, 120)

    def test_all_seven_algorithms_validity_exclusivity_and_distinctness(self):
        paper = (246, 245, 240)
        black = (24, 24, 26)
        red = (196, 40, 36)
        allowed_colors = {paper, black, red}
        signatures: dict[str, tuple[bytes, bytes]] = {}

        for alg in idith.ALGORITHMS:
            with self.subTest(algorithm=alg):
                preview, b_mask, r_mask = idith.dither_image(
                    self.rich_img,
                    width=160,
                    height=120,
                    params={"algorithm": alg, "allow_red": True},
                    paper_rgb=paper,
                    black_rgb=black,
                    red_rgb=red,
                )
                self.assertEqual((preview.mode, preview.size), ("RGB", (160, 120)))
                self.assertEqual((b_mask.mode, b_mask.size), ("1", (160, 120)))
                self.assertEqual((r_mask.mode, r_mask.size), ("1", (160, 120)))

                # Preview uses ONLY the 3 palette colors
                used = {c for _, c in preview.getcolors(maxcolors=16)}
                self.assertTrue(used.issubset(allowed_colors))
                self.assertEqual(used, allowed_colors)

                # Black and red masks are strictly mutually exclusive
                overlap = ImageChops.logical_and(b_mask, r_mask)
                self.assertIsNone(overlap.getbbox(), f"{alg} produced overlapping black & red pixels")

                # Both planes have real ink on the rich tri-color image
                self.assertGreater(_count_ink(b_mask), 100)
                self.assertGreater(_count_ink(r_mask), 100)

                signatures[alg] = (b_mask.tobytes(), r_mask.tobytes())

        # All 7 algorithms must produce distinct outputs
        self.assertEqual(len(set(signatures.values())), len(idith.ALGORITHMS))

    def test_solid_primary_colors_all_algorithms(self):
        w, h = 48, 32
        total = w * h
        solids = {
            "white": ((255, 255, 255), 0, 0),
            "black": ((0, 0, 0), total, 0),
            "red": ((255, 0, 0), 0, total),
        }
        for alg in idith.ALGORITHMS:
            for name, (rgb, exp_b, exp_r) in solids.items():
                with self.subTest(algorithm=alg, color=name):
                    src = Image.new("RGB", (w, h), rgb)
                    _, bm, rm = idith.dither_image(src, w, h, {"algorithm": alg})
                    self.assertEqual(_count_ink(bm), exp_b)
                    self.assertEqual(_count_ink(rm), exp_r)

    def test_neutral_grayscale_and_cool_colors_never_produce_red(self):
        # Neutral gray ramp + green + blue + cyan must stay purely B&W even with red_boost=3.0
        img = Image.new("RGB", (128, 64))
        px = img.load()
        for y in range(64):
            for x in range(128):
                v = x * 2
                if y < 32:
                    px[x, y] = (v, v, v)
                elif y < 48:
                    px[x, y] = (0, v, 0)
                else:
                    px[x, y] = (0, v // 2, v)

        for alg in idith.ALGORITHMS:
            with self.subTest(algorithm=alg):
                _, bm, rm = idith.dither_image(
                    img, 128, 64, {"algorithm": alg, "allow_red": True, "red_boost": 3.0}
                )
                self.assertEqual(_count_ink(rm), 0, f"{alg} leaked red ink onto neutral/cool tones")
                self.assertGreater(_count_ink(bm), 500)

    def test_allow_red_false_monochrome_mode(self):
        red_img = Image.new("RGB", (80, 60), (240, 20, 20))
        for alg in idith.ALGORITHMS:
            with self.subTest(algorithm=alg):
                _, bm, rm = idith.dither_image(
                    red_img, 80, 60, {"algorithm": alg, "allow_red": False}
                )
                self.assertEqual(_count_ink(rm), 0)
                # Red has ~0.30 perceptual lightness -> should produce substantial black ink
                self.assertGreater(_count_ink(bm), 2000)

    def test_numpy_and_pure_python_fallback_parity(self):
        if not idith._HAS_NUMPY:  # pragma: no cover
            self.skipTest("NumPy not installed")
        small = _make_tricolor_test_image(64, 48)
        for alg in idith.ALGORITHMS:
            for allow_red in (True, False):
                with self.subTest(algorithm=alg, allow_red=allow_red):
                    p = idith.DitherParams(algorithm=alg, allow_red=allow_red, red_boost=1.3)
                    fitted = idith._apply_rotate_and_fit(small, 64, 48, p)
                    prev_np, b_np, r_np = idith._dither_core_np(
                        fitted, p, idith.DEFAULT_PAPER_RGB, idith.DEFAULT_BLACK_RGB, idith.DEFAULT_RED_RGB
                    )
                    prev_py, b_py, r_py = idith._dither_core_py(
                        fitted, p, idith.DEFAULT_PAPER_RGB, idith.DEFAULT_BLACK_RGB, idith.DEFAULT_RED_RGB
                    )
                    # Exact bit-level match (or at most tiny float32 vs float64 tie-break diff <0.2%)
                    b_diff = _count_ink(ImageChops.logical_xor(b_np, b_py))
                    r_diff = _count_ink(ImageChops.logical_xor(r_np, r_py))
                    self.assertLessEqual(b_diff + r_diff, 10, f"np vs py diverged on {alg}/{allow_red}")
                    self.assertEqual(prev_np.size, prev_py.size)


class TonalControlsTests(unittest.TestCase):
    def test_black_and_white_level_stretching(self):
        mid_gray = Image.new("RGB", (80, 60), (128, 128, 128))
        _, b_base, _ = idith.dither_image(mid_gray, 80, 60, {"algorithm": "floyd_steinberg"})
        _, b_dark, _ = idith.dither_image(
            mid_gray, 80, 60, {"algorithm": "floyd_steinberg", "black_level": 120}
        )
        _, b_bright, _ = idith.dither_image(
            mid_gray, 80, 60, {"algorithm": "floyd_steinberg", "white_level": 140}
        )
        c_base = _count_ink(b_base)
        c_dark = _count_ink(b_dark)
        c_bright = _count_ink(b_bright)
        self.assertGreater(c_dark, c_base + 1000)
        self.assertLess(c_bright, c_base - 1000)

    def test_gamma_contrast_brightness_and_invert(self):
        mid_gray = Image.new("RGB", (80, 60), (128, 128, 128))
        # gamma > 1 lifts midtones (fewer black pixels), gamma < 1 darkens midtones (more black)
        _, b_g_hi, _ = idith.dither_image(mid_gray, 80, 60, {"algorithm": "bayer_8x8", "gamma": 2.2})
        _, b_g_lo, _ = idith.dither_image(mid_gray, 80, 60, {"algorithm": "bayer_8x8", "gamma": 0.45})
        self.assertLess(_count_ink(b_g_hi), _count_ink(b_g_lo) - 1500)

        # Brightness shifts mid-gray to white/black
        _, b_br_hi, _ = idith.dither_image(mid_gray, 80, 60, {"algorithm": "threshold", "brightness": 0.6})
        _, b_br_lo, _ = idith.dither_image(mid_gray, 80, 60, {"algorithm": "threshold", "brightness": -0.6})
        self.assertEqual(_count_ink(b_br_hi), 0)
        self.assertEqual(_count_ink(b_br_lo), 80 * 60)

        # Contrast pushes 140 brighter and 115 darker
        slightly_light = Image.new("RGB", (64, 48), (145, 145, 145))
        _, b_lo_c, _ = idith.dither_image(slightly_light, 64, 48, {"algorithm": "bayer_4x4", "contrast": 0.5})
        _, b_hi_c, _ = idith.dither_image(slightly_light, 64, 48, {"algorithm": "bayer_4x4", "contrast": 2.5})
        self.assertLess(_count_ink(b_hi_c), _count_ink(b_lo_c))

        # Invert swaps pure black <-> pure white
        solid_black = Image.new("RGB", (40, 30), (0, 0, 0))
        _, b_inv, r_inv = idith.dither_image(solid_black, 40, 30, {"invert": True})
        self.assertEqual(_count_ink(b_inv), 0)
        self.assertEqual(_count_ink(r_inv), 0)

    def test_red_boost_monotonicity(self):
        # Soft pink / salmon: (230, 140, 140)
        pink = Image.new("RGB", (80, 60), (230, 140, 140))
        counts = []
        for boost in (0.0, 0.6, 1.2, 2.5):
            _, _, rm = idith.dither_image(
                pink, 80, 60, {"algorithm": "floyd_steinberg", "allow_red": True, "red_boost": boost}
            )
            counts.append(_count_ink(rm))
        self.assertEqual(counts[0], 0)
        self.assertLess(counts[0], counts[1])
        self.assertLess(counts[1], counts[2])
        self.assertLess(counts[2], counts[3])


class GeometryAndIOTests(unittest.TestCase):
    def test_fit_modes_and_crop_anchors(self):
        # Wide 200x50 image: left half black, right half red
        wide = Image.new("RGB", (200, 50), (0, 0, 0))
        draw = ImageDraw.Draw(wide)
        draw.rectangle((100, 0, 199, 49), fill=(255, 0, 0))

        # Cover with crop_x=0.0 shows left (black); crop_x=1.0 shows right (red)
        _, b_left, r_left = idith.dither_image(
            wide, 80, 80, {"algorithm": "threshold", "fit": "cover", "crop_x": 0.0}
        )
        _, b_right, r_right = idith.dither_image(
            wide, 80, 80, {"algorithm": "threshold", "fit": "cover", "crop_x": 1.0}
        )
        self.assertGreater(_count_ink(b_left), 6000)
        self.assertEqual(_count_ink(r_left), 0)
        self.assertEqual(_count_ink(b_right), 0)
        self.assertGreater(_count_ink(r_right), 6000)

        # Contain leaves white top & bottom bars when fitting 200x50 into 80x80 (scaled to 80x20)
        _, b_cont, r_cont = idith.dither_image(
            wide, 80, 80, {"algorithm": "threshold", "fit": "contain", "crop_y": 0.5}
        )
        # Top margin (rows 0..20) should be pure white paper
        self.assertIsNone(b_cont.crop((0, 0, 80, 20)).getbbox())
        self.assertIsNone(r_cont.crop((0, 0, 80, 20)).getbbox())
        # Middle band has both black (left) and red (right)
        self.assertGreater(_count_ink(b_cont), 600)
        self.assertGreater(_count_ink(r_cont), 600)

        # Stretch fills full 80x80 without white borders
        _, b_str, r_str = idith.dither_image(
            wide, 80, 80, {"algorithm": "threshold", "fit": "stretch"}
        )
        self.assertEqual(_count_ink(b_str) + _count_ink(r_str), 80 * 80)

    def test_rotation_clockwise(self):
        # 40x40 image with ONLY top-left quadrant red, rest white
        src = Image.new("RGB", (40, 40), (255, 255, 255))
        ImageDraw.Draw(src).rectangle((0, 0, 19, 19), fill=(255, 0, 0))

        expected_boxes = {
            0: (0, 0, 20, 20),       # top-left
            90: (20, 0, 40, 20),     # top-right
            180: (20, 20, 40, 40),   # bottom-right
            270: (0, 20, 20, 40),    # bottom-left
        }
        for deg, box in expected_boxes.items():
            with self.subTest(rotate=deg):
                _, _, rm = idith.dither_image(
                    src, 40, 40, {"algorithm": "threshold", "rotate": deg}
                )
                self.assertEqual(_count_ink(rm.crop(box)), 20 * 20)
                self.assertEqual(_count_ink(rm), 20 * 20)

    def test_path_source_alpha_and_non_multiple_of_8_width(self):
        # Transparent RGBA PNG with a solid black center box -> transparent becomes white paper
        rgba = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
        ImageDraw.Draw(rgba).rectangle((20, 10, 39, 29), fill=(0, 0, 0, 255))
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "alpha_test.png"
            rgba.save(p)
            preview, bm, rm = idith.dither_image(p, width=137, height=99, params={"algorithm": "waveshare"})
            self.assertEqual(preview.size, (137, 99))
            self.assertEqual(bm.size, (137, 99))
            self.assertEqual(rm.size, (137, 99))
            # Corner must be white paper (transparent composited over white)
            self.assertEqual(bm.getpixel((0, 0)), 0)
            self.assertEqual(bm.getpixel((68, 49)), 255)


class PackingAndRleTests(unittest.TestCase):
    def test_masks_to_plane_bytes_bit_order_and_arbitrary_widths(self):
        # 16x2 mask: row 0 has pixels 0, 7, 8 set; row 1 has pixel 15 set
        bm = Image.new("1", (16, 2), 0)
        rm = Image.new("1", (16, 2), 0)
        for x in (0, 7, 8):
            bm.putpixel((x, 0), 1)
        rm.putpixel((15, 1), 1)

        b_bytes, r_bytes = idith.masks_to_plane_bytes(bm, rm)
        self.assertEqual(b_bytes, bytes([0x81, 0x80, 0x00, 0x00]))
        self.assertEqual(r_bytes, bytes([0x00, 0x00, 0x00, 0x01]))

        # Matches todo_page.pack_plane bit-for-bit on 400x300
        _, bm400, rm400 = idith.dither_image(_make_tricolor_test_image(400, 300), 400, 300)
        b400, r400 = idith.masks_to_plane_bytes(bm400, rm400)
        self.assertEqual(len(b400), 15000)
        self.assertEqual(len(r400), 15000)
        self.assertEqual(b400, tp.pack_plane(bm400))
        self.assertEqual(r400, tp.pack_plane(rm400))

        # Validation errors
        with self.assertRaises(ValueError):
            idith.masks_to_plane_bytes(Image.new("1", (10, 10), 0), Image.new("1", (10, 10), 0))
        with self.assertRaises(ValueError):
            idith.masks_to_plane_bytes(Image.new("1", (16, 8), 0), Image.new("1", (16, 10), 0))

    def test_encode_dithered_frame_rle_roundtrip_and_limits(self):
        # 1. Simple solid image -> tiny RLE payload, fits both 12k and 32k
        simple = Image.new("RGB", (400, 300), (255, 255, 255))
        ImageDraw.Draw(simple).rectangle((50, 50, 350, 250), fill=(220, 20, 20))
        res = idith.encode_dithered_frame(simple, params={"algorithm": "threshold"}, img_id="canvas")
        for key in ("preview", "black", "red", "payload", "size", "crc", "fits_legacy_12k", "fits_32k"):
            self.assertIn(key, res)
        self.assertEqual(res["size"], len(res["payload"]))
        self.assertEqual(res["crc"], tp.crc32(res["payload"]))
        self.assertTrue(res["fits_legacy_12k"])
        self.assertTrue(res["fits_32k"])
        dec_b, dec_r = _decode_dual_packbits(res["payload"])
        self.assertEqual(dec_b, res["black"])
        self.assertEqual(dec_r, res["red"])

        # 2. High-entropy noisy photo -> still fits 32k and roundtrips identically
        noisy = Image.effect_noise((400, 300), 90).convert("RGB")
        res_n = idith.encode_dithered_frame(noisy, params={"algorithm": "floyd_steinberg"})
        self.assertEqual(res_n["size"], len(res_n["payload"]))
        self.assertEqual(res_n["crc"], tp.crc32(res_n["payload"]))
        self.assertTrue(res_n["fits_32k"], f"worst-case RLE exceeded 32KB: {res_n['size']}")
        dec_bn, dec_rn = _decode_dual_packbits(res_n["payload"])
        self.assertEqual(dec_bn, res_n["black"])
        self.assertEqual(dec_rn, res_n["red"])


class PerformanceTests(unittest.TestCase):
    def test_400x300_benchmark_all_algorithms_under_150ms(self):
        img = _make_tricolor_test_image(400, 300)
        # Warm up JIT/caches once
        idith.dither_image(img, 400, 300, {"algorithm": "waveshare"})

        for alg in idith.ALGORITHMS:
            with self.subTest(algorithm=alg):
                t0 = time.perf_counter()
                idith.dither_image(img, 400, 300, {"algorithm": alg, "allow_red": True})
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                self.assertLess(
                    elapsed_ms,
                    150.0,
                    f"{alg} took {elapsed_ms:.1f} ms on 400x300 (limit 150ms)",
                )


if __name__ == "__main__":
    unittest.main()
