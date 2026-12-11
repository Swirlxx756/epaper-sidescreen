# epaper-sidescreen

ESP32 4.2 寸三色墨水屏（400×300 黑 / 白 / 红）桌面副屏。上位机聚合 AI Token 消耗、各家额度、模型排行与速率、Rapoo 鼠标电量、待办和自定义画布，通过 USB 串口或 Wi-Fi 推送到 ESP32；电脑离线后板子可自主联网切换天气页。

```text
电脑 (host/) --USB 串口 115200 / Wi-Fi TCP 7330 (JSON v2)--> ESP32 (firmware/) --SPI--> 4.2" 三色墨水屏
```

## 目录结构

```text
firmware/   ESP32 固件（PlatformIO，当前基线 1.9.0），含离线预览与主机端单测
host/       Python 上位机（gui.py Qt 图形界面 / qt/ 界面模块 / core/ 无界面公共层 / epaper_host.py 命令行 / 画布工坊 V4 / 单测）
tools/      串口调试与抓窗辅助脚本
docs/       接线排错指南、v2 串口协议、画布工坊 V4 开发契约
```

## 核心功能

* **显示模式**：支持自动（在线显示整图仪表盘 / 离线切天气）、仪表盘、离线天气、待办页、以及**画布工坊 V4**（元素级自由排版 + 可拆解组件，上位机 Pillow 渲染双平面位图后 PackBits 压缩 ≤32 KB 下发，免板端中文字库）。
* **刷新保护**：三色屏仅全屏刷新（约 15～25 秒），硬件冷却下限 180 秒；上位机可设 3–60 分钟刷新间隔，按间隔自动全屏刷新。
* **Wi-Fi 配网、直接改网与 OTA（免重编固件）**：
  * 首次通过 USB 连接上位机后，可在 `⋯ → 推送 / 配置 Wi-Fi…` 或「通用 → 板子 Wi-Fi → 推送新 Wi-Fi…」中扫描网络或一键「填入本机 Wi-Fi」写入 2.4 GHz 网络（存进 ESP32 NVS，密码不落盘不进日志），并自动完成配对码同步。
  * 已配对且刷入新版固件后，在 **Wi-Fi 连接下也可直接推送新 Wi-Fi 切换网络**，或通过命令行 `py -3.14 host\epaper_host.py --wifi-set <SSID> --wifi-pass <密码>` 下发，并支持 `⋯ → 升级固件…` 进行 Wi-Fi OTA 升级（带回滚保护）。
* **离线天气页**：在上位机左侧栏「天气」中开启并选择城市，电脑断开超过设定分钟数后板子通过 Wi-Fi 拉取 Open-Meteo 天气，电脑恢复推送即切回。

## 快速开始

### 1. 安装依赖并启动上位机

```bat
py -3.14 -m pip install -r host\requirements.txt
pyw -3.14 host\gui.py
```

* 关闭窗口默认收进系统托盘，右键托盘图标「退出」才完全结束；左侧栏「通用」里可勾选开机自启。
* 命令行模式：`py -3.14 host\epaper_host.py --port COM3`（或 `--port tcp://<板子IP>`）。
* 配置文件：复制 `host/config.example.json` 为 `host/config.json`（不入 Git）。

### 2. 编译与烧录固件

烧录前先退出上位机（串口独占），在 `firmware/` 目录执行：

```bash
pio run -e waveshare_esp32_42tri -t upload --upload-port COM3
```

* COM 口可用 `py -3.14 host\epaper_host.py --list-ports` 查看。
* 生产环境 `waveshare_esp32_42tri` 固定使用 `v2_old` 驱动路径与 `EPD_TRI_V2_OLD_RY_INVERT=0`；旧黑白屏 env（`waveshare_esp32`、`esp32s3`）用法见 `docs/guide.md`。

## 测试与预览

```bat
:: 上位机全量单元测试（仓库根目录）
py -3.14 -m unittest discover -s host/tests

:: 固件离线屏幕预览（firmware/ 目录，数字为放大倍数）
bash test/preview/run.sh 3
```

## 进阶文档

* `docs/guide.md`：接线、环境安装、烧录与排错指南
* `docs/dashboard-v2-protocol.md`：v2 串口 / Wi-Fi 协议规范
* `docs/studio-v4.md`：画布工坊 V4 元素排版与组件契约
* `firmware/README.md` / `host/README.md`：固件与上位机详细参考
