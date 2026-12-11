#!/usr/bin/env python3
"""上位机入口（Qt / PySide6）：py -3.14 host/gui.py / pyw -3.14 host/gui.py --tray。

保持原有启动方式和开机自启命令不变；Tk 界面已删除。
"""
# OpenBLAS / OpenMP / MKL 默认按 CPU 核数建线程池，import numpy 时会提交约 740MB
# 私有内存（本机 32 核）。托盘常驻只需要单线程，必须赶在任何第三方 import 之前设置；
# 删掉 Tk 入口时这三行丢了，导致托盘 Private 从 ~90MB 回到 ~800MB。
import os

for _name in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_name, "1")

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from qt.main import run  # noqa: E402

if __name__ == "__main__":
    sys.exit(run())
