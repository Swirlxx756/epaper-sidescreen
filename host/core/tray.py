#!/usr/bin/env python3
"""托盘图标、开机自启、单实例互斥量与窗口释放配置（无界面依赖）。

原 gui_tray.py 里与 Tk 无关的部分；托盘实现已随 Tk 界面删除，Qt 用 QSystemTrayIcon。
"""
from __future__ import annotations

import sys
from pathlib import Path

TRAY_TITLE = "墨水屏副屏"
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "EpaperSidescreenHost"
SINGLE_INSTANCE_MUTEX = "Local\\EpaperSidescreenHostGui"
RELEASE_KEY = "tray_release_min"        # config 顶层：关窗回托盘后多久释放窗口界面（分钟；0 立即，-1 不释放）


def autostart_command(python: str | Path | None = None, script: Path | None = None) -> str:
    """登录时运行的命令：用无控制台的 pythonw 跑 gui.py，--tray 直接进托盘。"""
    exe = Path(python or sys.executable)
    if exe.name.lower() == "python.exe" and exe.with_name("pythonw.exe").exists():
        exe = exe.with_name("pythonw.exe")
    target = script or Path(__file__).resolve().parents[1] / "gui.py"
    return f'"{exe}" "{target}" --tray'


class RegistryAutostart:
    """当前用户 Run 键下的一个值：有这个值 = 登录后自动启动。只动当前用户，不要管理员权限。"""

    def __init__(self, reg=None, name: str = AUTOSTART_NAME, command_fn=autostart_command):
        if reg is None:
            import winreg as reg
        self._reg, self.name, self._command_fn = reg, name, command_fn

    def enabled(self) -> bool:
        try:
            with self._reg.OpenKey(self._reg.HKEY_CURRENT_USER, AUTOSTART_KEY) as k:
                self._reg.QueryValueEx(k, self.name)
            return True
        except OSError:
            return False

    def set(self, on: bool) -> None:
        with self._reg.CreateKey(self._reg.HKEY_CURRENT_USER, AUTOSTART_KEY) as k:
            if on:
                self._reg.SetValueEx(k, self.name, 0, self._reg.REG_SZ, self._command_fn())
            else:
                try:
                    self._reg.DeleteValue(k, self.name)
                except FileNotFoundError:
                    pass


def tray_image(size: int = 64):
    """托盘 / 窗口 / 开始菜单统一图标（方案 D · 左红右黑极简屏）。
    使用 4× 超采样抗锯齿绘制，16×16 托盘到 256×256 开始菜单大图标都锐利清晰。"""
    from PIL import Image, ImageDraw
    scale = 4 if size <= 128 else 2
    s = size * scale
    u = s / 64.0
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    ink = (24, 27, 32, 255)
    edge = (76, 82, 94, 255)
    paper = (247, 246, 241, 255)
    red = (220, 38, 38, 255)

    # 深石墨圆角机身 + 细腻高光描边（深浅任务栏下均有清晰轮廓）
    d.rounded_rectangle([4 * u, 8 * u, 60 * u, 56 * u], radius=11 * u, fill=ink,
                        outline=edge, width=max(1, round(1.5 * u)))
    # 暖白三色墨水屏纸底
    d.rounded_rectangle([10 * u, 14 * u, 54 * u, 50 * u], radius=6 * u, fill=paper)
    # 极简三色元素：左一根粗朱红竖块，右上下两条粗黑横块
    d.rounded_rectangle([15 * u, 19 * u, 25 * u, 45 * u], radius=3.5 * u, fill=red)
    d.rounded_rectangle([30 * u, 19 * u, 49 * u, 29 * u], radius=3.5 * u, fill=ink)
    d.rounded_rectangle([30 * u, 34 * u, 44 * u, 45 * u], radius=3.5 * u, fill=ink)

    return img.resize((size, size), Image.Resampling.LANCZOS)


def acquire_single_instance(name: str = SINGLE_INSTANCE_MUTEX):
    """Windows 命名互斥量：第一个实例拿到句柄（要一直留着）；已经有实例在跑时返回 None。非 Windows 不限制。"""
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    except (ImportError, OSError, AttributeError):
        return True
    handle = k32.CreateMutexW(None, False, name)
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        k32.CloseHandle(handle)
        return None
    return handle
