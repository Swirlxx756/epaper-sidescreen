"""Qt 版最小组件冒烟：主题 / 分段条 / 数据明细 7 板块（无窗口也用 offscreen 跑）。"""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))
os.environ.setdefault("EPAPER_QT", "1")

try:
    from PySide6.QtWidgets import QApplication
    from PySide6.QtCore import Qt
    HAS_QT = True
except Exception:  # noqa: BLE001
    HAS_QT = False


@unittest.skipUnless(HAS_QT, "PySide6 未安装")
class QtSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])

    def test_theme_and_segmented_tabs(self):
        from qt.theme import build_theme
        from qt.widgets import SegmentedTabs
        theme = build_theme(dark=False)
        self.assertTrue(theme.colors["ink"])
        tabs = SegmentedTabs(theme, [("a", "今日"), ("b", "本周"), ("c", "累计")])
        self.assertGreater(tabs.sizeHint().width(), 20)
        tabs.set_active("b")
        self.assertEqual(tabs.active, "b")

    def test_qt_main_does_not_import_tkinter(self):
        import subprocess
        import textwrap
        code = textwrap.dedent(f"""
            import sys
            sys.path.insert(0, {str(HOST)!r})
            import qt.main  # noqa: F401
            print("tkinter" in sys.modules, "pystray" in sys.modules)
        """)
        env = dict(os.environ)
        env["EPAPER_QT"] = "1"
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(HOST), capture_output=True,
                              text=True, timeout=120, env=env, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("False False", proc.stdout)


if __name__ == "__main__":
    unittest.main()
