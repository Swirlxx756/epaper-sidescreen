"""入口模块的线程数环境变量：OPENBLAS / OMP / MKL 必须在 numpy 之前限成 1。

Tk 版 gui.py 最早处设过这三行，删 Tk 改 Qt 入口时丢了，托盘 Private 从 ~90MB 回到
~800MB（numpy/OpenBLAS 按 32 核建线程池）。这里用子进程验证：import 入口模块后变量
是 "1"，而且 numpy 第一次被 import 时看到的已经是 "1"。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
VARS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")

try:
    import PySide6  # noqa: F401
    HAS_QT = True
except Exception:  # noqa: BLE001
    HAS_QT = False

PROBE = r"""
import importlib, json, os, sys
sys.path.insert(0, sys.argv[1])
module = sys.argv[2]
names = sys.argv[3:]
seen = {}


class Watch:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] == "numpy" and "numpy" not in seen:
            seen["numpy"] = [os.environ.get(k) for k in names]
        return None


sys.meta_path.insert(0, Watch())
importlib.import_module(module)
print(json.dumps({"env": [os.environ.get(k) for k in names],
                  "numpy": seen.get("numpy")}, ensure_ascii=True))
"""


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class EntryThreadLimitTests(unittest.TestCase):
    def probe(self, module: str) -> dict:
        env = os.environ.copy()
        for name in VARS:
            env.pop(name, None)          # 不能在父进程 / 用户环境里碰巧已经是 1
        env.pop("PYTHONPATH", None)
        proc = subprocess.run(
            [sys.executable, "-c", PROBE, str(HOST), module, *VARS],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=env, timeout=120,
        )
        self.assertEqual(proc.returncode, 0, f"子进程失败：\n{proc.stdout}\n{proc.stderr}")
        lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
        self.assertTrue(lines, f"子进程没有输出结果：\n{proc.stdout}\n{proc.stderr}")
        return json.loads(lines[-1])

    def test_gui_sets_threads_before_numpy(self):
        result = self.probe("gui")
        self.assertEqual(result["env"], ["1", "1", "1"])
        self.assertEqual(result["numpy"], ["1", "1", "1"],
                         "numpy 第一次 import 时线程数还没设置")

    def test_qt_main_sets_threads_before_numpy(self):
        """直接 import qt.main（不走 gui.py）也不能漏。"""
        result = self.probe("qt.main")
        self.assertEqual(result["env"], ["1", "1", "1"])
        self.assertEqual(result["numpy"], ["1", "1", "1"])


if __name__ == "__main__":
    unittest.main()
