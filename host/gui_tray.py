#!/usr/bin/env python3
"""托盘图标、开机自启、单实例互斥量与轻量 Tk 适配组件。"""
from __future__ import annotations

import queue
import sys
from pathlib import Path

TRAY_TITLE = "墨水屏副屏"
AUTOSTART_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
AUTOSTART_NAME = "EpaperSidescreenHost"
SINGLE_INSTANCE_MUTEX = "Local\\EpaperSidescreenHostGui"


def autostart_command(python: str | Path | None = None, script: Path | None = None) -> str:
    """登录时运行的命令：用无控制台的 pythonw 跑 gui.py，--tray 直接进托盘。"""
    exe = Path(python or sys.executable)
    if exe.name.lower() == "python.exe" and exe.with_name("pythonw.exe").exists():
        exe = exe.with_name("pythonw.exe")
    target = script or Path(__file__).resolve().with_name("gui.py")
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


class Tray:
    """pystray 托盘图标，跑在自己的线程里。菜单只往窗口的事件队列放 ("tray", "show" / "quit")，
    tkinter 只在窗口线程里动。左键单击 = 显示窗口。"""

    def __init__(self, events: queue.Queue):
        import pystray
        menu = pystray.Menu(
            pystray.MenuItem("显示窗口", lambda icon, item: events.put(("tray", "show")), default=True),
            pystray.MenuItem("退出", lambda icon, item: events.put(("tray", "quit"))))
        self.icon = pystray.Icon("epaper-sidescreen", tray_image(), TRAY_TITLE, menu)
        self.icon.run_detached()

    def set_title(self, text: str) -> None:
        self.icon.title = text[:127]   # Windows 托盘提示最多 128 字符

    def notify(self, text: str) -> None:
        try:
            self.icon.notify(text, TRAY_TITLE)
        except Exception:  # noqa: BLE001 - 通知只是提示，失败不影响运行
            pass

    def stop(self) -> None:
        self.icon.stop()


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


class _MenuEntry:
    """菜单项的按钮替身：保留 configure(state=) / cget / state / invoke，原来按钮的调用方不用改。"""

    def __init__(self, menu, index: int):
        self.menu, self.index = menu, index

    def configure(self, **kw) -> None:
        if "state" in kw:
            self.menu.entryconfigure(self.index, state="normal" if str(kw["state"]) == "normal" else "disabled")

    config = configure

    def cget(self, key: str):
        return self.menu.entrycget(self.index, key)

    def state(self, spec=None):
        if spec is None:
            return (self.cget("state"),) if self.cget("state") == "disabled" else ()
        if "disabled" in spec:
            self.configure(state="disabled")
        elif "!disabled" in spec:
            self.configure(state="normal")
        return ()

    def invoke(self) -> None:
        self.menu.invoke(self.index)


class _TodoTreeCompat:
    """兼容旧 todo_tree（Treeview）接口的轻量适配器，转发到新的待办行列表。"""

    def __init__(self, app):
        self._app = app

    def __str__(self) -> str:
        return str(self._app.todo_canvas)

    def selection(self) -> tuple[str, ...]:
        i = self._app._selected_todo()
        return (str(i),) if i is not None else ()

    def selection_set(self, item) -> None:
        self._app._select_todo(int(item))

    def selection_remove(self, *_items) -> None:
        self._app._select_todo(None)

    def get_children(self) -> tuple[str, ...]:
        return tuple(str(i) for i in range(len(self._app.todo_items)))

    def see(self, item) -> None:
        self._app._see_todo(int(item))

    def cget(self, key: str):
        if key == "height":
            return max(1, len(self._app.todo_items))
        return self._app.todo_canvas.cget(key)

    def bind(self, *args, **kwargs):
        return self._app.todo_canvas.bind(*args, **kwargs)
