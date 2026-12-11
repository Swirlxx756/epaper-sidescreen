"""无界面后端（不依赖 tkinter / PySide6 / pystray）。

后端模块仍放在 host/ 根目录（保持 `import epaper_host` 之类的旧导入路径不变，Qt 版和测试照常运行），
core/ 里放无界面的公共部分：
  - BACKEND_MODULES：不允许 import 界面库的模块清单，tests/test_core_no_gui.py 用子进程逐个验证；
  - session.HostSession：连接 / 事件 / 推送 / 预览的状态机，Qt 直接用它；
  - helpers：配置、预览渲染、日志与状态文案等纯函数（原 gui_helpers.py）；
  - tray：托盘图标、开机自启、单实例互斥量（原 gui_tray.py 的非 Tk 部分）。
"""
from __future__ import annotations

BACKEND_MODULES = (
    "coerce", "model_alias", "tm_format", "tm_colors", "tm_source", "detail_data", "detail_layout", "weather",
    "studio_components", "studio_model", "studio_presets", "studio_data", "studio_render", "studio_canvas",
    "studio_editor", "epaper_host", "worker", "dash_image", "todo_page", "discovery", "image_dither",
    "firmware_render", "dashboard_v2", "mouse_rapoo", "zcode_source", "model_speed", "u8g2_font",
    "ui_tokens", "core.helpers", "core.tray", "core.session",
)
# 界面库：这些名字出现在 sys.modules 里就算后端被污染
GUI_LIBRARIES = ("tkinter", "pystray", "PySide6", "sv_ttk")
