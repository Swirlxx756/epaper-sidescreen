# ESP32 墨水屏副屏固件 (`firmware/`)

PlatformIO（Arduino 框架）构建的 ESP32 固件。接收上位机按行发送的 JSON v1/v2 与 32 KB 双平面整图协议，支持 USB 串口与 Wi-Fi TCP（7330）双通道、UDP（7331）发现、无线配网/OTA 升级以及断电后 Open-Meteo 离线天气。

接线与首次上手请先看 [`docs/guide.md`](../docs/guide.md)，完整协议契约见 [`docs/dashboard-v2-protocol.md`](../docs/dashboard-v2-protocol.md)。

---

## 1. 目录与构建环境 (`platformio.ini`)

| env | 适用硬件 | 说明 |
|---|---|---|
| `waveshare_esp32_42tri` | 微雪 ESP32 Driver Board + 4.2" 400×300 三色屏 | **正式主力版本（当前基线 1.9.0）**：含 Wi-Fi、OTA、离线天气、32 KB 整图槽 `auto_img` |
| `waveshare_esp32_42tri_calib` | 同上（诊断用） | 开机显示黑/红/白三色校准条（`EPD_TRI_TEST_PATTERN=1`），日常勿用 |
| `waveshare_esp32` | 微雪 ESP32 Driver Board + 黑白屏 | 4.2"/2.9"/7.5" 黑白屏（无 Wi-Fi，`ENABLE_WIFI=0`） |
| `esp32s3` | ESP32-S3 DevKitC + 转接板 | 原生 USB CDC，杜邦线 8 线连接（无 Wi-Fi） |

### 引脚定义 (`include/config.h`)

* **微雪 ESP32 驱动板（固定）**：`SCK=13`, `MOSI=14`, `CS=15`, `DC=27`, `RST=26`, `BUSY=25`（FPC 座旁 2 号开关拨 `ON`，1 号拨对应阻值档）。
* **ESP32-S3（默认）**：`CLK=12`, `DIN=11`, `CS=10`, `DC=9`, `RST=8`, `BUSY=7`, `VCC/PWR=3V3`（线插原生 `USB` 口）。

### 编译与烧录

```bash
cd firmware
pio run -e waveshare_esp32_42tri               # 仅编译
pio run -e waveshare_esp32_42tri -t upload     # 烧录（可用 --upload-port COMx 指定端口；先退出上位机）
pio device monitor -e waveshare_esp32_42tri    # 串口监视器 115200
```

> 烧录失败进入下载模式：按住 **BOOT** → 按一下 **EN/RST** → 松开 EN → 松开 BOOT。

---

## 2. 核心源码分布 (`src/`)

| 文件 | 作用 |
|---|---|
| `main.cpp` | 串口 / TCP 行输入、命令分发（配网/OTA/切页/传图）、刷新调度与故障自恢复 |
| `protocol.*` | 纯逻辑 JSON v1/v2 解析与命令校验（串口与 TCP 共用，单行上限 1024 字节） |
| `net.*` | Wi-Fi Station 状态机、TCP 7330 单客户端服务（带 keepalive）、UDP 7331 发现、延迟切网调度 |
| `ota.*` / `settings.*` | 双 OTA 分区升级（MD5 + 回滚确认 `confirm()`）；NVS 持久化（`wifi`/`snap`/`ota`/`wx`/`page`） |
| `img_rx.h` / `todo_store.*` | 32 KB 双平面 PackBits RLE 整图接收组装、CRC32 校验与 SPIFFS 分区持久化（同 CRC 不重擦写） |
| `epd_tri.*` / `tri_planes.h` | 4.2" 三色屏驱动（`auto_v2` / `v2_new` / `v2_old` / `bc_v1`）、软件 SPI（刷屏间隙每 ≤51 字节轮询一次通信） |
| `ui.cpp` / `dashboard_v2.*` | 屏驱初始化、v1 布局、v2 仪表盘绘制（4×4 规则点阵 + 二维误差扩散 `diffuse.h`） |
| `weather_*` / `page_policy.h` | 离线 Open-Meteo HTTPS 获取（独立 16 KB 任务 + 90s 看门狗 + ISRG Root X1）、天气页绘制与切页策略 |
| `refresh_policy.h` / `fault_recovery.h` | 刷新冷却与 24 小时保底策略、RTC 计数驱动故障自动重启（最多连续 3 次） |

---

## 3. 4.2 寸三色屏硬件约束与校准参数

`waveshare_esp32_42tri` 已按实屏校准固定在 `platformio.ini`：

* `EPD_TRI_PROFILE=2`（固定 `v2_old`：`0x10`/`0x13` 双平面，`0x12` 刷新，不发 `0x2F` 探测）
* `EPD_TRI_V2_OLD_RY_INVERT=0`（原始 `ry` 极性；若他块屏出现整屏红底，先用 `_calib` env 检查）
* **最小刷新间隔 `EPD_TRI_MIN_REFRESH_MS=180000`（180 秒）**：三色屏只支持全屏刷新（约 15–25 秒），从上次刷新**结束**起算至少冷却 180 秒，24 小时保底刷新一次；仅手动 `refresh_now` 或强制天气占位后数据到达可单次绕过。
* **驱动故障保护 (`fault_recovery.h`)**：BUSY 超时等驱动故障发生时，立刻发断电/深睡命令防止高压驻留，约 3 分钟后自动软件重启重试（RTC 记忆最多连续 3 次，刷新成功即清零）。

---

## 4. 关键能力（基线 1.9.0）

- **1.9.0 电脑整图模式 (`auto_img`)**：上位机端渲染好 400×300 黑/红双平面后 PackBits 压缩（≤ 32 KB）经 `img_begin` / `img_chunk` / `img_end` 下发。`auto_img` 下在线显示最新整图（画布工坊 V4 或新版经典仪表盘），离线规则与 `auto` 一致（超时自动切换离线天气）；收到的 `dash`/`quota` 等数据仍作为在线心跳但不再触发板端重绘。
- **Wi-Fi 配网与无线改网 (`net.cpp` / `main.cpp`)**：
  - USB 串口上电后发送 `READY` 与 `WIFI status`，支持 `wifi_scan`、`wifi_set`、`wifi_status`、`wifi_clear`、`reset_settings`、`pair`。
  - 通过 USB `pair` 生成并同步 16 位 `ota_token` 后，TCP 7330 携带 `"token"` 同样可执行 `wifi_scan` / `wifi_set` / `wifi_status` / `wifi_clear` / `reset_settings`（无 token 回 `ERR usb_only`，错 token 回 `ERR ota_token`）。TCP 执行切网或断网命令时会先写回 `OK`，延迟 150 ms 再切换连接。
  - 恢复出厂：发送 `reset_settings` 或开机后长按 **BOOT (GPIO0)** 5 秒，清空 Wi-Fi、配对码、天气配置与已存整图。
- **Wi-Fi OTA 升级 (`ota.cpp`)**：TCP 携带配对码发 `ota_begin` 后直传镜像字节并校验 MD5；新固件需在收到 TCP 连接或合法消息后调用 `confirm()` 取消回滚标记，否则异常重启会自动回滚旧版本。
- **离线天气 (`weather_*`)**：电脑停止推送超过 `after_min`（默认 10 分钟且不少于 120 秒）且连着 Wi-Fi 时，由独立任务通过 SNTP 对时与 HTTPS（校验证书 ISRG Root X1）请求 Open-Meteo，每 30 分钟更新一次；堆空闲低于 70 KB 或 OTA/传图期间跳过抓取。

---

## 5. 电脑端单元测试与离线预览

在 `firmware/` 目录执行（需 MSYS2 `g++`，且提前运行过一次 `pio run -e waveshare_esp32_42tri` 拉取 `ArduinoJson` 等依赖库）：

```bash
# 1. 三色驱动时序、串口服务间隙与刷新调度
g++ -std=c++17 -Wall -Wextra -Isrc test/native/test_tri.cpp src/epd_tri.cpp -o test_tri && ./test_tri

# 2. v1/v2 协议解析、抖动点阵、误差扩散与签名
g++ -std=c++17 -Wall -Wextra -DARDUINO=100 -DARDUINOJSON_ENABLE_ARDUINO_STRING=0 -DARDUINOJSON_ENABLE_ARDUINO_STREAM=0 -DARDUINOJSON_ENABLE_ARDUINO_PRINT=0 -DARDUINOJSON_ENABLE_PROGMEM=0 -Itest/host_shim -Isrc -I.pio/libdeps/waveshare_esp32_42tri/ArduinoJson/src test/native/test_dash.cpp src/protocol.cpp -o test_dash && ./test_dash

# 3. 离线天气 Open-Meteo 解析、告警推导与策略
g++ -std=c++17 -Wall -Wextra -DARDUINO=100 -DARDUINOJSON_ENABLE_ARDUINO_STRING=0 -DARDUINOJSON_ENABLE_ARDUINO_STREAM=0 -DARDUINOJSON_ENABLE_PROGMEM=0 -DARDUINOJSON_ENABLE_ARDUINO_PRINT=0 -Itest/host_shim -Isrc -I.pio/libdeps/waveshare_esp32_42tri/ArduinoJson/src test/native/test_weather.cpp src/weather_parse.cpp src/protocol.cpp -o test_weather && ./test_weather

# 4. PackBits 整图分块组装、CRC 去重与切页策略
g++ -std=c++17 -Wall -Wextra -DARDUINO=100 -DARDUINOJSON_ENABLE_ARDUINO_STRING=0 -DARDUINOJSON_ENABLE_ARDUINO_STREAM=0 -DARDUINOJSON_ENABLE_ARDUINO_PRINT=0 -DARDUINOJSON_ENABLE_PROGMEM=0 -Itest/host_shim -Isrc -I.pio/libdeps/waveshare_esp32_42tri/ArduinoJson/src test/native/test_img.cpp src/protocol.cpp -o test_img && ./test_img

# 5. 编译上位机所需的 epaper_render.exe 并输出离线预览图
bash test/preview/build.sh
bash test/preview/run.sh 3
```
