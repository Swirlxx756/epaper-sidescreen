"""后端模块不允许 import tkinter / PySide6 / pystray（Qt 版能安心复用）。"""
from __future__ import annotations

import os
import subprocess
import sys
import textwrap
import unittest
from pathlib import Path

HOST = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HOST))

from core import BACKEND_MODULES, GUI_LIBRARIES  # noqa: E402


class CoreNoGuiTest(unittest.TestCase):
    def test_backend_modules_import_without_ui_libraries(self):
        code = textwrap.dedent(
            f"""
            import importlib, sys
            sys.path.insert(0, {str(HOST)!r})
            bad = []
            for name in {BACKEND_MODULES!r}:
                before = set(sys.modules)
                try:
                    importlib.import_module(name)
                except Exception as exc:
                    print("IMPORTFAIL", name, type(exc).__name__, exc)
                    raise
                leaked = [g for g in {GUI_LIBRARIES!r} if g in sys.modules]
                if leaked:
                    bad.append((name, leaked))
            print("BAD", bad)
            raise SystemExit(1 if bad else 0)
            """
        )
        env = dict(os.environ)
        env.pop("EPAPER_QT", None)
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(HOST), capture_output=True,
                              text=True, timeout=180, env=env, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stdout + "\n" + proc.stderr)
        self.assertIn("BAD []", proc.stdout)

    def test_qt_backend_does_not_import_tkinter(self):
        code = textwrap.dedent(
            f"""
            import sys
            sys.path.insert(0, {str(HOST)!r})
            import qt.controller, qt.theme, qt.detail, qt.widgets
            print("tkinter" in sys.modules, "pystray" in sys.modules)
            """
        )
        env = dict(os.environ)
        env["EPAPER_QT"] = "1"
        proc = subprocess.run([sys.executable, "-c", code], cwd=str(HOST), capture_output=True,
                              text=True, timeout=120, env=env, encoding="utf-8", errors="replace")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("False False", proc.stdout)


if __name__ == "__main__":
    unittest.main()
