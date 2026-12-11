"""coerce：跨模块共用取值小工具的语义（原先散在各模块的实现必须保持不变）。"""
from __future__ import annotations

import math
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import coerce  # noqa: E402


class DictListTests(unittest.TestCase):
    def test_passthrough_and_fallbacks(self):
        d = {"a": 1}
        self.assertIs(coerce.as_dict(d), d)
        self.assertEqual(coerce.as_dict(None), {})
        self.assertEqual(coerce.as_dict([]), {})
        lst = [1]
        self.assertIs(coerce.as_list(lst), lst)
        self.assertEqual(coerce.as_list(None), [])
        self.assertEqual(coerce.as_list({}), [])


class FloatTests(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        self.assertEqual(coerce.as_float("3.5"), 3.5)
        self.assertEqual(coerce.as_float(None), 0.0)
        self.assertEqual(coerce.as_float("abc"), 0.0)
        self.assertEqual(coerce.as_float(True), 1.0)
        self.assertIsNone(coerce.as_float(None, None))

    def test_bool_string_and_finite_switches(self):
        self.assertIsNone(coerce.as_float(True, None, booleans=False))
        self.assertIsNone(coerce.as_float("3", None, strings=False))
        self.assertIsNone(coerce.as_float(float("inf"), None, finite=True))
        self.assertTrue(math.isinf(coerce.as_float(float("inf"), 0.0, finite=False)))
        self.assertIsNone(coerce.as_float(float("nan"), None, finite=True))

    def test_clamp(self):
        self.assertEqual(coerce.as_float(5.0, 0.0, 0.0, 3.0), 3.0)
        self.assertEqual(coerce.as_float(-5.0, 0.0, 0.0, 3.0), 0.0)
        self.assertEqual(coerce.clamp_float(5.0, 0.0, 3.0, 1.0), 3.0)
        self.assertEqual(coerce.clamp_float(True, 0.0, 3.0, 1.0), 1.0)   # bool -> default（不裁剪）
        self.assertEqual(coerce.clamp_float(True, 0.0, 3.0, 9.0), 9.0)


class IntTests(unittest.TestCase):
    def test_truncate_vs_round(self):
        self.assertEqual(coerce.as_int(3.9, truncate=True), 3)
        self.assertEqual(coerce.as_int(-3.9, truncate=True), -3)
        self.assertEqual(coerce.as_int(3.9), 4)
        self.assertEqual(coerce.as_int(2.5), 2)          # 四舍六入五成双
        self.assertEqual(coerce.as_int(3.5), 4)

    def test_bad_values_and_bool(self):
        self.assertEqual(coerce.as_int(None, 7), 7)
        self.assertEqual(coerce.as_int("abc", 7), 7)
        self.assertEqual(coerce.as_int(float("inf"), 7), 7)
        self.assertEqual(coerce.as_int(True), 1)
        self.assertEqual(coerce.as_int(True, 7, booleans=False), 7)
        self.assertIsNone(coerce.as_int(None, None))

    def test_clamp_and_clamp_default(self):
        self.assertEqual(coerce.clamp_int(9, 0, 5, 1), 5)
        self.assertEqual(coerce.clamp_int(-1, 0, 5, 1), 0)
        self.assertEqual(coerce.clamp_int("x", 0, 5, 9), 9)            # default 不裁剪
        self.assertEqual(coerce.as_int("x", 9, 0, 5, clamp_default=True), 5)
        self.assertEqual(coerce.clamp_int(True, 0, 5, 1), 1)           # bool -> default


class BoolTests(unittest.TestCase):
    def test_as_bool_is_lenient(self):
        for v in (True, "1", "true", " YES ", "on", 2, 1.5):
            self.assertTrue(coerce.as_bool(v), v)
        for v in (False, "0", "false", "no", "off", "", "abc", 0):
            self.assertFalse(coerce.as_bool(v), v)
        self.assertTrue(coerce.as_bool(None, True))
        self.assertIs(coerce.as_bool([1]), True)

    def test_parse_bool_falls_back_to_default(self):
        self.assertTrue(coerce.parse_bool("yes"))
        self.assertFalse(coerce.parse_bool("no"))
        self.assertTrue(coerce.parse_bool("other", True))
        self.assertFalse(coerce.parse_bool("other", False))
        self.assertTrue(coerce.parse_bool(float("nan"), True))
        self.assertFalse(coerce.parse_bool(float("inf"), False))


class IsNumTests(unittest.TestCase):
    def test_values(self):
        self.assertTrue(coerce.is_num(0))
        self.assertTrue(coerce.is_num(2.5))
        self.assertFalse(coerce.is_num(True))
        self.assertFalse(coerce.is_num("3"))
        self.assertFalse(coerce.is_num(float("nan")))
        self.assertFalse(coerce.is_num(float("inf")))
        self.assertTrue(coerce.is_num(10 ** 400))   # 大整数也是有限数字


if __name__ == "__main__":
    unittest.main()
