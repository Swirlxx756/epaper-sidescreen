# 墨水屏副屏 · 电脑端上位机 (`host/`)

Windows 上运行的 Python 上位机，聚合 AI Token 消耗与各家额度、模型生成速率、ZCode 账本、Rapoo 鼠标电量、本机硬件负载与待办事项，通过 USB 串口（115200）或 Wi-Fi TCP（7330）推送到 ESP32 副屏。

---

## 1. 安装与启动

1. 需要 Python 3.10+（推荐 3.14），安装依赖：

   ```bat
   py -3.14 -m pip install -r host\requirements.txt
   ```

   依赖包含：`pyserial`（串口）、`psutil`（系统负载）、`Pillow`（双平面位图渲染/图片抖动/托盘图标）、`PySide6`（Qt 界面）。

2. 启动图形界面（推荐）：

   ```bat
   pyw -3.14 host\gui.py          :: 无控制台启动
   host\run_gui.bat               :: 双击 / 快捷方式用
   py -3.14 host\gui.py           :: 带控制台（调试日志）
   pyw -3.14 host\gui.py --tray   :: 启动即收入系统托盘（开机自启用这个）
   ```

   - 界面是 Qt（PySide6）版，模块在 `qt/`：连接、屏幕预览、画布工坊、数据明细 7 板块、天气多城市、待办、日志、托盘 / 开机自启。
   - 关闭窗口默认收进托盘后台继续推送；右键托盘图标选「退出」才结束进程。
   - 「通用 → 开机自启」写入 `HKCU\Software\Microsoft\Windows\CurrentVersion\Run\EpaperSidescreenHost`，命令为 `pythonw gui.py --tray`。
   - 性能对比与迁移说明见 [`docs/qt-migration.md`](../docs/qt-migration.md)。

3. 配置文件：复制 [`config.example.json`](config.example.json) 为 `host/config.json`（不入 Git）。

---

## 2. 模块结构

| 模块 | 职责 |
|---|---|
| `gui.py` | 上位机入口（Qt）：`pyw gui.py [--tray]` |
| `qt/` | Qt 界面（PySide6）：`qt/main.py` 主窗口、`qt/controller.py` 后台任务、`qt/preview.py`、`qt/detail.py`、`qt/studio.py`、`qt/settings.py`、`qt/widgets.py`；重活都放后台线程 |
| `core/` | 无界面公共层：`session.py` 连接 / 事件状态机、`helpers.py` 预览渲染 / 日志 / 状态文案（原 `gui_helpers.py`）、`tray.py` 托盘图标 / 自启 / 单实例（原 `gui_tray.py` 的非 Tk 部分）；`__init__.py` 定义后端模块白名单 |
| `studio_*.py` | **画布工坊 V4**（详见 [`docs/studio-v4.md`](../docs/studio-v4.md)）：模型、编辑器、Pillow 双平面渲染、组件库、模板预设与多数据源聚合 |
| `worker.py` | 后台会话线程 `HostWorker` / `V2Session`：连接保活、v2 数据推送、命令队列、OTA、自动重渲染节流（3s 防抖 / ≥30s 最小间隔） |
| `epaper_host.py` | 协议通信核心（`Link`、`V2Pusher`）与命令行入口（USB / Wi-Fi 推送、发现、配对、OTA、Wi-Fi 推送） |
| `tm_source.py` / `model_speed.py` / `zcode_source.py` | 读取 Token Monitor（`%APPDATA%\Token Monitor\hub-devices.json`）、模型生成速率（`tokscale`）与 ZCode 账本 |
| `mouse_rapoo.py` / `weather.py` / `todo_page.py` | Rapoo 鼠标 HID 电量与充电状态、Open-Meteo 城市编码与天气同步、待办渲染与 PackBits 分块 |
| `detail_layout.py` / `ui_tokens.py` / `dash_image.py` | 数据明细纯排版（Qt 用 QPainter 绘制）、设计 token / 线性图标、1.9.0+ 电脑渲染整图仪表盘与 `image_dither.py` 三色抖动引擎 |

---

## 3. 图形界面核心功能

- **连接与固件提示**：支持 USB 串口（自动检测或指定 COM）与 Wi-Fi TCP（支持 UDP 7331 局域网「搜索」）。板子固件低于 `1.9.0` 时顶部自动提示升级；`>= 1.9.0` 时仪表盘由电脑端直接渲染整图推送，后续修改展示样式无需重刷固件。
- **页面预览与推送**：左侧手风琴页选「自动 / 仪表盘 / 天气 / 待办 / 画布」仅切换右侧「屏幕预览」；点「推送」下发并按刷新间隔（3–60 分钟）更新，旁边的刷新图标只重读本机数据与预览，不推送。
- **直接推送新 Wi-Fi**：
  - 点击连接栏 `⋯ → 推送 / 配置 Wi-Fi…` 或「通用 → 板子 Wi-Fi → 推送新 Wi-Fi…」。
  - 弹窗内支持「扫描」2.4 GHz 热点、「填入本机 Wi-Fi」（仅读取本机当前 SSID，绝不读取本机密码）、「刷新状态」，填写密码后点「推送 Wi-Fi」即写入 ESP32 NVS 并切网（密码不落盘、不进日志）。
  - **无线改网前提**：首次用 USB 连接一次上位机，会自动完成 `pair` 配对码同步（存于 `ota_token`）；此后即使处于 Wi-Fi 连接状态，也可直接无线扫描并推送新 Wi-Fi（固件先回 `OK`，约 150 ms 后切到新网络）。
- **Wi-Fi OTA 升级**：已配对且通过 Wi-Fi 连接时，`⋯ → 升级固件…` 可直接选择 `firmware.bin` 无线刷写固件（带 MD5 校验与启动回滚保护）。
- **画布工坊 V4 & 数据明细**：右侧可切换「屏幕预览 / 画布工坊 / 数据明细」，画布支持独立弹窗工作台、元素级自由排版与 32 KB PackBits 无损双平面推屏。

---

## 4. 命令行用法 (`epaper_host.py`)

```bat
py -3.14 host\epaper_host.py --list-ports                     :: 列出串口与自动检测候选
py -3.14 host\epaper_host.py --discover                       :: 局域网 UDP 7331 搜索 Wi-Fi 板子
py -3.14 host\epaper_host.py --port COM5                      :: USB 串口常驻推送（v2 自动协商）
py -3.14 host\epaper_host.py --port tcp://192.168.1.50        :: Wi-Fi 常驻推送（默认端口 7330）
py -3.14 host\epaper_host.py --port COM5 --pair               :: USB 获取配对码写入 config.json
py -3.14 host\epaper_host.py --wifi-set MySSID --wifi-pass PW :: 向板子直接推送新 Wi-Fi（USB 或已配对 TCP；开放网络用 --open-wifi）
py -3.14 host\epaper_host.py --ota firmware/.pio/build/waveshare_esp32_42tri/firmware.bin
py -3.14 host\epaper_host.py --dry-run-v2                     :: 不开串口，打印五条 v2 JSON
```

> **v1 旧固件兼容**：若板子运行 v1 固件，命令行版会回退读取 `psutil`、`nvidia-smi` 及 `tokscale`/`ccusage` 按每 30 秒发送一条 `stats` JSON（`--dry-run --once` 可无串口自测）；固定示例演示脚本为 `dashboard_demo.py`。

---

## 5. `config.json` 常用配置项

| 键 | 默认值 | 说明 |
|---|---|---|
| `port` / `transport` / `wifi_addr` | `null` / `"serial"` / `null` | 串口号或 `tcp://IP`；GUI 连接方式与上次 Wi-Fi 地址 |
| `ota_token` | `null` | USB 配对获得的 16 位令牌，用于无线修改 Wi-Fi 与 OTA 升级 |
| `interval` / `reconnect_interval` | `30` / `10` | 采样推送间隔（秒）与断线重连间隔（秒） |
| `zcode_db` / `zcode_session` | `null` / `null` | 可选覆盖 ZCode 账本数据库路径或指定会话 ID（主屏 `TOK/S` 来源） |
| `v2.primary` / `v2.calendar` | `"today"` / `false` | TOKENS 主周期（`today`/`total`）；是否以挂历视图显示 ACTIVITY |
| `v2.models_view` / `v2.speed_window` | `"share"` / `"today"` | MODELS 视图（`share` 占比 / `speed` 速率）与速率窗口（`today`/`week`/`month`/`all`） |
| `v2.refresh_min` / `v2.quota_providers` | `3` / `null` | 屏幕刷新间隔（3–60 分钟）；自定义显示与排序的额度厂商列表 |
| `v2.detail_period` / `v2.detail_order` / `v2.detail_hidden` / `v2.detail_trend` | `"today"` / `null` / `null` / `null` | 数据明细的周期、板块顺序、隐藏板块与趋势图选项（GUI 自动维护） |
| `v2.weather` / `v2.todo` / `v2.studio` | `null` | 离线天气配置（多城市）、待办列表及画布工坊 V4 布局（均由 GUI 自动维护） |
| `tray_release_min` | `0` | 关窗回托盘后释放窗口界面的分钟数：`0` 立即、`1`/`5`/`15` 延迟、`-1` 不释放 |
| `tray_note_off` | `false` | 收进托盘时不再显示气泡提示 |
| `window_w` / `window_h` / `window_x` / `window_y` | `0` | 上次窗口大小与位置（GUI 自动维护；全 0 时居中） |

---

## 6. 离线预览渲染器与单元测试

- **编译预览渲染器**（仅旧固件 `< 1.9.0` 仪表盘与天气页预览需要；需 MSYS2 `C:\msys64\ucrt64\bin` 且已跑过一次 `pio run -e waveshare_esp32_42tri`）：

  ```bash
  cd firmware
  bash test/preview/build.sh
  ```

  生成 `firmware/test/preview/build/epaper_render.exe`（已在 `.gitignore`）。

- **全量单元测试**（仓库根目录运行，纯 mock 串口与本地回环，不操作真机）：

  ```bat
  py -3.14 -m unittest discover -s host/tests -v
  ```
