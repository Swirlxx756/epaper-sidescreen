# ESP32 墨水屏副屏：接线与使用指南

> **手上是 4.2 寸三色屏？** 看 [4.2 寸三色屏当前最短指南](quickstart-42-tricolor.md)。三色软件与诊断已交付，但最近实屏仍是“整屏红色，没有图文”，生产画面未验收；不要用本指南的黑白 env 代替三色 env。

> 面向第一次接触 ESP32 和墨水屏的人。照着从第 0 节做到第 8 节，就能让屏幕显示电脑的 CPU / 内存 / 网速和 Claude token 用量。
>
> 这套东西有两条硬件路线，**任选一条**：
> - **路线 A：微雪 e-Paper ESP32 驱动板**（推荐新手，只插一根 FPC 排线，不接线）
> - **路线 B：ESP32-S3 + 屏幕转接板**（要接 8 根杜邦线，适合想用 S3 的人）
>
> 预计时间：路线 A 约 40～60 分钟，路线 B 约 60～90 分钟。第一次装 PlatformIO 工具链要下载几百 MB，时间主要花在等下载上。
>
> 下文命令里的 `C:\Lanes\P` 是仓库所在目录，换成你自己的实际路径即可。

---

## 目录

- [0. 开始之前](#0-开始之前)
- [1. 整体架构](#1-整体架构)
- [2. 第一步：确认屏幕型号（最重要）](#2-第一步确认屏幕型号最重要)
- [3. 路线 A：微雪 e-Paper ESP32 驱动板](#3-路线-a微雪-e-paper-esp32-驱动板)
- [4. 路线 B：ESP32-S3 + 转接板](#4-路线-besp32-s3--转接板)
- [5. 安装 VS Code + PlatformIO](#5-安装-vs-code--platformio)
- [6. 编译和烧录固件](#6-编译和烧录固件)
- [7. 电脑端程序](#7-电脑端程序)
- [8. 屏幕上看什么、怎么刷新](#8-屏幕上看什么怎么刷新)
- [9. 故障排查表](#9-故障排查表)
- [10. 附录](#10-附录)

---

## 0. 开始之前

### 0.1 你会做出来什么

电脑上运行一个 Python 小程序，每 10 秒收集一次：

- CPU、内存、系统盘占用；
- 网速上传 / 下载；
- 有 NVIDIA 显卡时的 GPU 占用和温度；
- Claude 的 token 用量（来自本机的 `ccusage`）。

这些数据被组装成一行 JSON，通过 USB 串口发给 ESP32。ESP32 解析后，用 SPI 驱动墨水屏，画出一个仪表盘：

```
┌──────────────────────────────────────────────┐
│ 10-28 14:05                          ONLINE  │
├───────────────────────┬──────────────────────┤
│ CLAUDE TOKENS         │ SYSTEM               │
│ $40.69                │ CPU  ███████░░░  23% │
│ 145.9M                │ MEM  ██████░░░░  61% │
│ Burn/min      3.3K    │ DISK ███████░░░  72% │
│ Block left    2h15m   │ Net ↑ 120K ↓ 3.4M    │
│ Today         210M    │ GPU  ██░░░░░░░░  15% │
│ Today cost    $58.20  │ GPU temp          52°C│
└───────────────────────┴──────────────────────┘
```

墨水屏不是液晶屏，刷新一次要一两秒，局部刷新还会有残影，所以它适合“偶尔看一眼”的仪表盘，不适合看视频或打游戏。

### 0.2 需要准备的东西

**硬件（二选一）**

- **路线 A**：微雪 e-Paper ESP32 驱动板一块（板载 ESP32-WROOM，带 24 针 FPC 座）、USB 数据线一根（Rev3 是 Type-C，旧版是 micro-USB）、你的墨水屏。
- **路线 B**：ESP32-S3 开发板一块（常见是 ESP32-S3-DevKitC-1）、墨水屏转接板一块（24 针 FPC 座转 8 个排针）、杜邦线 8 根（母对母或公对母，看你的板子）、面包板一块（可选）。

**屏幕**

- 墨水屏一块，排线是 24 针 FPC。
- 确认屏幕是 **黑白** 还是 **三色**（黑白红 / 黑白黄）。这一步决定固件能不能直接用，见第 2 节。

**电脑**

- Windows 10 或 Windows 11。
- 一个可用的 USB-A 或 USB-C 口。第一次连接尽量直接插电脑，不要经过 USB 扩展坞。
- 能上网（下载 VS Code、PlatformIO 工具链、Python 包）。

**软件**

- VS Code（免费）。
- PlatformIO IDE 扩展（在 VS Code 里装）。
- Python 3.10 或更高版本。
- Node.js 20 或更高版本 + `ccusage`（只有想显示 token 用量才需要）。

**可选但很有用**

- 万用表（路线 B 强烈建议，用来确认 3.3V 和通断）。
- 镊子（拔 FPC 卡扣时方便）。
- 标签纸或不同颜色的杜邦线（接线不容易错）。

### 0.3 五条“保命”规则

1. **插拔 FPC 排线和杜邦线之前，先拔掉 USB 电源。** 带电插拔可能打火或损坏屏幕。
2. **屏幕的 VCC / PWR 只能接 3.3V，绝对不能接 5V。** 接 5V 可能直接烧坏屏幕的驱动 IC。路线 A 的驱动板虽然用 USB 5V 供电，但板上有稳压电路，屏幕座输出的是屏幕需要的电压，**不要再用杜邦线给屏幕另接 5V**。
3. **一块屏幕一次只接一块板子。** 不要同时把 FPC 接到微雪板和 S3 转接板。
4. **先确认屏幕型号，再烧录。** 型号选错会出现花屏、残影、一直 BUSY，甚至看起来像“屏幕坏了”。
5. **同一个 COM 口同时只能被一个程序打开。** 烧录时要关掉电脑端程序；用串口监视器时也要关掉电脑端程序。

### 0.4 两条路线怎么选

| | 路线 A：微雪驱动板 | 路线 B：ESP32-S3 + 转接板 |
|---|---|---|
| 接线 | 只插 FPC 排线，0 根杜邦线 | 8 根杜邦线 |
| 适合谁 | 第一次玩，想少出错 | 手上有 S3，或想用 S3 |
| 供电 | USB 5V 进板，板载稳压 | S3 的 3V3 给转接板 |
| 固件 env | `waveshare_esp32` | `esp32s3` |
| 烧录 | 一般自动下载 | 有时要手动进下载模式 |
| 串口 | 板载 USB 转串口（CH343/CP2102） | S3 原生 USB（标 `USB` 的口） |

同一块屏幕可以在两条路线之间换，只要重新烧对应 env 的固件、重新接好线即可。

---

## 1. 整体架构

```
┌───────────────────────────── Windows 电脑 ─────────────────────────────┐
│                                                                        │
│   psutil：CPU / 内存 / 磁盘 / 网速 / GPU      ccusage：Claude token    │
│        │                                            │                  │
│        └──────────────────┬─────────────────────────┘                  │
│                           ▼                                            │
│                 host/epaper_host.py                                    │
│        每 10 秒组装一行 JSON（单行 ≤ 1024 字节）                        │
│                                                                        │
└───────────────────────────┬────────────────────────────────────────────┘
                            │
                            │ USB 串口，115200 8N1
                            │ 电脑 → 板子：{"v":1,"type":"stats",...}
                            │ 板子 → 电脑：READY / OK / ERR
                            ▼
                 ┌─────────────────────────┐
                 │ ESP32                   │
                 │ 路线 A：微雪驱动板       │
                 │ 路线 B：ESP32-S3        │
                 └────────────┬────────────┘
                              │
                              │ SPI：SCK / DIN(MOSI) / CS / DC / RST / BUSY
                              ▼
                 ┌─────────────────────────┐
                 │ 墨水屏                   │
                 │ 4.2" 400×300（默认）     │
                 │ 2.9" 296×128 / 7.5" ... │
                 └─────────────────────────┘
```

数据流用一句话说清楚：

1. 电脑端采集数据，组装成一行 JSON，从 USB 串口发出去。
2. ESP32 每收到一行，就解析一次，回复 `OK`；格式错就回复 `ERR 原因`。
3. 内容有变化时，ESP32 通过 SPI 让墨水屏刷新；没变化就不刷，省电也省屏。
4. 电脑端超过 60 秒没发消息，屏幕上角会变成 `OFFLINE`，但最后一次的数据还留在屏幕上。

---

## 2. 第一步：确认屏幕型号（最重要）

**先不要急着接线和烧录。** 先花 5 分钟确认型号，后面能少走很多弯路。

### 2.1 在哪里看丝印

按可靠性从高到低找：

1. **屏幕背面的标签**：最常见，写着 `GDEY042T81`、`4.2inch e-Paper (V2)`、`400×300` 之类的字样。
2. **FPC 排线金手指那一端的白色补强板**：很多屏会把型号印在排线上，例如 `GDEY042T81`。
3. **包装袋 / 防静电袋上的标签**：有商品名、尺寸、颜色。
4. **购买订单 / 商品页面**：看商品名里是 `e-Paper`、`e-Paper (B)` 还是 `e-Paper (C)`。

如果标签只写了尺寸，没有型号：

- 量屏幕可视区域的对角线：4.2 寸约 10.7 cm，2.9 寸约 7.4 cm，7.5 寸约 19.1 cm。
- 再看颜色：包装或商品名里带 `(B)` 通常是黑白红三色，带 `(C)` 通常是黑白黄三色；只写 `e-Paper` / `B/W` 的是黑白。

> **注意一个很容易混的地方**：`B/W` 是“黑白”的意思；商品名后面的 `(B)` 是“三色（黑/白/红）”的意思。`4.2inch e-Paper (V2)` 是黑白，`4.2inch e-Paper (B)` 是三色，别搞反。

### 2.2 型号对照表

当前固件（协议 v1）只内置了 **三种黑白屏** 的驱动：

| 屏幕丝印 / 商品名 | 尺寸 | 分辨率 | 颜色 | `config.h` 里的宏 | 微雪 1 号开关（按中文文档） |
|---|---|---|---|---|---|
| `GDEY042T81` / `4.2inch e-Paper (V2)` | 4.2 寸 | 400×300 | 黑白 | `PANEL_GDEY042T81`（默认） | **B 档（3Ω）** |
| `GDEY029T94` / `2.9inch e-Paper (V2)` | 2.9 寸 | 296×128 | 黑白 | `PANEL_GDEY029T94` | **B 档（3Ω）** |
| `GDEY075T7` / `7.5inch e-Paper (V2)` | 7.5 寸 | 800×480 | 黑白 | `PANEL_GDEY075T7` | **A 档（0.47Ω）** |

三色屏中目前只有 **4.2 寸 400×300** 有独立的三色目标，不属于本指南的黑白步骤；2.9 寸、7.5 寸三色仍不在本项目范围内：

- 4.2 寸三色：构建/上传用 `waveshare_esp32_42tri`，主机用 `run_host_tricolor.bat`。完整命令、等待规则和红屏停止方式见 [4.2 寸三色屏当前最短指南](quickstart-42-tricolor.md)。
- 4.2 寸三色的软件与诊断已交付，但最近实屏反馈仍是“整屏红色，没有图文”，生产画面尚未验收；不能把本指南的黑白流程或 `waveshare_esp32` 当作三色已通过。
- 2.9 寸 / 7.5 寸三色：本仓库没有对应三色 env，不要套用 4.2 寸目标；先停在选型/驱动确认阶段。
- 不要为了试型号/颜色在 B/C、V1/V2 或不同 profile 之间轮刷；设备侧诊断由联调任务按 [诊断文档 §5](tricolor-red-screen-diagnosis.md) 执行。

### 2.3 微雪驱动板的 1 号 / 2 号拨码开关

微雪 e-Paper ESP32 Driver Board 侧面（靠近 FPC 座）有两个小拨码开关，板上印着 `1`、`2`，以及 `A`、`B`、`ON`、`OFF`：

| 开关 | 作用 | 怎么设 |
|---|---|---|
| **1 号（A/B）** | Display Config，切换屏幕的驱动波形 / 匹配电阻，适配不同型号的屏 | 按 2.2 的表拨：4.2 寸黑白和 2.9 寸黑白用 **3Ω 档**，7.5 寸黑白用 **0.47Ω 档** |
| **2 号（ON/OFF）** | 给板载 USB 转串口芯片供电 | **必须拨到 ON**。OFF 时电脑找不到 COM 口，也无法烧录 |

关于 A/B 和阻值，微雪的中文文档和英文 wiki 标注是 **相反** 的：

- 中文文档：`A = 0.47Ω`，`B = 3Ω`；
- 英文 wiki：`A = 3Ω`，`B = 0.47Ω`。

所以不要只记字母，**记阻值档**：

- 4.2 寸黑白、2.9 寸黑白 → **3Ω 档**（中文文档标 B）；
- 7.5 寸黑白 → **0.47Ω 档**（中文文档标 A）。

按上表拨好后如果屏幕不亮、花屏或颜色异常，**先拔 USB，把 1 号开关拨到另一档再试**。拨错档位一般不会烧屏，只是显示效果不对。微雪官方也说“未列出的型号优先用 A 试，显示差或驱动不了再换另一档”。

> **关于 BS 开关**：有些微雪板子或教程会提到 `BS`、`BS1`、`BS2` 开关，通常是 SPI 总线 / 接口模式（3 线 / 4 线）的选择。本项目用的是 **4 线 SPI**；如果它标的是 `3-wire` / `4-wire`，拨到 **4-wire（4 线）**。你手上的 Rev3 驱动板通常只有 1 号（A/B）和 2 号（ON/OFF）两个开关；如果你的板子上确实还有 BS 开关，**保持 4 线模式，不要拨到 3 线**（本固件不支持 3 线 SPI）。

### 2.4 在 `firmware/include/config.h` 里选屏

用 VS Code 或记事本打开：

```
firmware/include/config.h
```

找到大约第 12 行：

```c
#define EPD_PANEL PANEL_GDEY042T81
```

按你的屏改成对应宏：

```c
// 4.2 寸黑白（默认）
#define EPD_PANEL PANEL_GDEY042T81

// 2.9 寸黑白
#define EPD_PANEL PANEL_GDEY029T94

// 7.5 寸黑白
#define EPD_PANEL PANEL_GDEY075T7
```

改完保存，**重新编译 + 重新烧录**（只点编译不点上传，屏幕上的还是旧固件）。

另外两个常见改动也在 `config.h`：

```c
// 屏幕刷不出来、只闪一下时，把复位脉冲从 2 改成 10 再试
#define EPD_RESET_MS 2
```

```c
// 串口波特率，必须和电脑端一致（默认 115200，一般不用改）
#define SERIAL_BAUD 115200
```

> 不想改文件也可以临时指定型号：在 `firmware/` 目录下执行
> `PLATFORMIO_BUILD_FLAGS="-DEPD_PANEL=2" pio run -e esp32s3`（1=4.2 寸，2=2.9 寸，3=7.5 寸）。改文件更直观，推荐改文件。
> 上面是 bash 写法；如果终端是 PowerShell，用 `$env:PLATFORMIO_BUILD_FLAGS='-DEPD_PANEL=2'; pio run -e esp32s3`。

### 2.5 检查点

- [ ] 我知道屏幕型号、尺寸、分辨率、是黑白还是三色。
- [ ] 如果是三色，我已经停下来，没有直接烧黑白固件。
- [ ] 我知道 `config.h` 里该用哪个 `PANEL_...` 宏。
- [ ] 我知道微雪 1 号开关该拨哪一档（3Ω 还是 0.47Ω）。
- [ ] 我知道 2 号开关必须拨到 ON。

---

## 3. 路线 A：微雪 e-Paper ESP32 驱动板

这条路线最简单：屏幕排线直接插到驱动板上的 24 针 FPC 座，不需要杜邦线。

### 3.1 认识板子

把驱动板拿在手里，找到这些部件：

```
        ┌──────────────────────────────────────┐
        │  BOOT   [USB-C / micro-USB]    EN     │
        │   │                                 │  │
        │   │       ┌──────────────┐          │  │
        │   │       │ ESP32-WROOM  │   [1][2] │  │  ← 1 号 A/B，2 号 ON/OFF
        │   │       │  模块        │   开关    │  │
        │   │       └──────────────┘          │  │
        │   │                                 │  │
        │  ┌┴─────────────┐                   │  │
        │  │ 24 针 FPC 座  │   J3 / J4 排针     │  │
        │  │（插屏幕排线）  │   （接转接板用）    │  │
        │  └──────────────┘                   │  │
        └──────────────────────────────────────┘
```

- **24 针 FPC 座**：屏幕排线插这里。旁边有一个黑色小卡扣。
- **BOOT / EN 按钮**：EN 就是复位（RST）。烧录失败时用它们进下载模式。
- **USB 口**：Rev3 是 Type-C，2022 年之前的旧版是 micro-USB。
- **1 号 / 2 号开关**：见 2.3。
- **J3 / J4 排针**：如果你用套件里的“转接板 + FFC 延长线”，屏幕排线先插转接板，再把转接板插到这两个排针上。**新手建议直接插 24 针 FPC 座，少一个接触点。**

### 3.2 设置拨码开关

1. 板子断电（USB 不插）。
2. **2 号开关拨到 ON**（给 USB 转串口芯片供电，否则电脑认不到板子）。
3. **1 号开关按 2.2 的表拨**：
   - 4.2 寸黑白 / 2.9 寸黑白 → 3Ω 档（中文文档标 B）；
   - 7.5 寸黑白 → 0.47Ω 档（中文文档标 A）。

### 3.3 插 FPC 排线（重点）

1. **拔掉 USB，确保板子完全断电。**
2. 找到 24 针 FPC 座上的黑色卡扣。用指甲或镊子 **轻轻向上抬起卡扣**（大约 45°～90°），不要用力掰，也不要把它拔下来。
3. 拿起屏幕排线，看金手指那一面（一排金色的细线）。**金手指朝上**，也就是朝向板子有元器件、有黑色卡扣的那一面。
4. 把排线 **平直地** 插进座子，插到底。排线要正，不能歪，不能只插进去一半。金手指应该正好落在卡扣下面的触点区域。
5. 确认插到底后，**把黑色卡扣压下去**，直到和座子齐平、听到/感觉到“咔”的一下。压好后轻轻拉一下排线，应该拉不出来。
6. 如果插上后完全没反应，断电 → 抬起卡扣 → 拔出排线 → **翻面** → 重新插到底 → 压卡扣 → 再上电试。排线插反一般不会烧，但一定要断电操作。

> 排线的金手指不要用手摸，不要沾油污和灰尘。排线不要折死弯，折痕处容易断线。接触不良是“屏幕不刷新 / 一直 BUSY”的最常见原因之一。

如果你用微雪套件里的 **转接板 + FFC 延长线**：

- 屏幕排线先插转接板的 FPC 座（同样先抬卡扣、金手指对准触点、插到底、压卡扣）；
- 再把转接板的 8 针排针插到驱动板的 J3 / J4 上；
- 多一个转接点就多一个接触不良的机会，能直插就直插。

### 3.4 用 USB 线连电脑

1. 用一根 **能传数据** 的 USB 线（不是只能充电的线）把驱动板连到电脑。
2. Rev3 用 Type-C 线，旧版用 micro-USB 线。
3. 第一次尽量直接插电脑的 USB 口，不要经过扩展坞、集线器或前置面板。
4. 板子上的电源 LED 应该亮；电脑会“叮”一声识别到新设备。
5. 如果没反应：换一根线、换一个 USB 口，确认 2 号开关在 ON。

### 3.5 装串口驱动

Windows 10/11 通常会自动装好，但淘宝买的板子不一定。打开 **设备管理器**（右键“开始” → 设备管理器），展开 **端口 (COM 和 LPT)**：

- 看到 `USB-SERIAL CH343 (COM5)`：Rev3 板，CH343 驱动已装好。
- 看到 `Silicon Labs CP210x USB to UART Bridge (COM5)`：旧版板，CP2102 驱动已装好。
- 看到 `USB-SERIAL CH340 (COM5)`：CH340 驱动已装好（有些兼容板用 CH340）。
- 看到黄色感叹号 / `未知设备`：驱动没装好。

对应驱动：

| 芯片 | 什么时候用 | 去哪里装 |
|---|---|---|
| **CH343** | 微雪 Rev3（2022 年 7 月后） | WCH 官网搜 `CH343SER`，或微雪资料页的 CH343 驱动包 |
| **CP210x** | 微雪旧版（2022 年 7 月前） | Silicon Labs 官网搜 `CP210x VCP Driver` |
| **CH340 / CH341** | 很多第三方 ESP32 板、S3 的 UART 口 | WCH 官网搜 `CH341SER` |

装完驱动后重新插拔 USB，设备管理器里应该出现 `COMx`。记住这个编号（例如 `COM5`），第 7 节要用。

> S3 的原生 USB 口不需要 CH340/CP210x 驱动，Windows 会把它识别成“USB 串行设备”。只有 S3 的 `UART` 口才需要串口芯片驱动。

### 3.6 检查点

- [ ] 2 号开关在 ON。
- [ ] 1 号开关按屏幕型号拨好。
- [ ] FPC 排线插到底、卡扣压紧、金手指朝向正确。
- [ ] USB 线能传数据，板子电源灯亮。
- [ ] 设备管理器里能看到 `COMx`，没有黄色感叹号。

---

## 4. 路线 B：ESP32-S3 + 转接板

这条路线要接 8 根线。**慢一点，接完检查两遍再上电。**

### 4.1 认识板子和转接板

**ESP32-S3 开发板**（以常见的 ESP32-S3-DevKitC-1 为例）：

- 板子上有一排排针，标着 `3V3`、`GND`、`GPIO` 编号。
- 很多 S3 板有 **两个 USB 口**：
  - 标 **`USB`** 的口：芯片原生 USB（USB CDC / JTAG），**本项目用这个口**；
  - 标 **`UART`** 或 **`COM`** 的口：板载 USB 转串口芯片（CH340/CP210x），用来烧录或看启动日志，但看不到固件里的 `READY/OK`。
- 如果只有一个口，就用那个口。

**屏幕转接板**：

- 一边是 24 针 FPC 座，插屏幕排线；
- 另一边是 8 个排针，丝印通常是：

```
VCC  GND  DIN  CLK  CS  DC  RST  BUSY
（有的板标 PWR / SDA / SCL）
```

对应关系：

| 转接板丝印 | 也叫 | 作用 |
|---|---|---|
| `VCC` / `PWR` | 3V3 | 屏幕电源，**只能 3.3V** |
| `GND` | GND | 地 |
| `DIN` | `SDA` / `MOSI` | SPI 数据（电脑 → 屏幕） |
| `CLK` | `SCL` / `SCK` | SPI 时钟 |
| `CS` | `CS#` | 片选 |
| `DC` | `D/C` | 数据 / 命令选择 |
| `RST` | `RES` | 复位 |
| `BUSY` | `BUSY` | 屏幕忙状态 |

> 不同厂家的转接板丝印可能略有不同，但 8 个信号就是这 8 个。**以丝印为准，不要按线的颜色猜。**

### 4.2 8 根杜邦线接线表

| 转接板引脚 | 作用 | 接到 ESP32-S3 | 建议线色 | 备注 |
|---|---|---|---|---|
| `VCC` / `PWR` | 3.3V 电源 | **`3V3`** | 红 | **绝对不能接 5V / VIN** |
| `GND` | 地 | **`GND`** | 黑 | 必须共地 |
| `DIN` | SPI 数据（MOSI） | **`GPIO 11`** | 蓝 | 有的板标 `SDA` |
| `CLK` | SPI 时钟 | **`GPIO 12`** | 绿 | 有的板标 `SCL` |
| `CS` | 片选 | **`GPIO 10`** | 黄 | 低电平有效 |
| `DC` | 数据 / 命令 | **`GPIO 9`** | 橙 |  |
| `RST` | 复位 | **`GPIO 8`** | 白 |  |
| `BUSY` | 忙状态 | **`GPIO 7`** | 紫 / 灰 |  |

接线示意图：

```
        屏幕转接板                         ESP32-S3
     ┌──────────────┐                  ┌──────────────┐
     │ VCC/PWR  ●───┼─── 红 ──────────┤ 3V3          │
     │ GND      ●───┼─── 黑 ──────────┤ GND          │
     │ DIN      ●───┼─── 蓝 ──────────┤ GPIO 11      │
     │ CLK      ●───┼─── 绿 ──────────┤ GPIO 12      │
     │ CS       ●───┼─── 黄 ──────────┤ GPIO 10      │
     │ DC       ●───┼─── 橙 ──────────┤ GPIO 9       │
     │ RST      ●───┼─── 白 ──────────┤ GPIO 8       │
     │ BUSY     ●───┼─── 紫 ──────────┤ GPIO 7       │
     └──────────────┘                  └──────────────┘
```

这些引脚号是 `firmware/include/config.h` 里 `BOARD_ESP32S3` 那一段的默认值：

```c
#define EPD_SCK  12  // CLK
#define EPD_MOSI 11  // DIN
#define EPD_CS   10
#define EPD_DC   9
#define EPD_RST  8
#define EPD_BUSY 7
```

如果你把线接到了别的 GPIO，就要同时改 `config.h` 里对应的数字，否则屏幕不会动。

### 4.3 接线步骤

1. **拔掉 S3 的 USB，断电。**
2. 把屏幕 FPC 排线插到转接板的 24 针座：先抬黑色卡扣，金手指对准触点，平直插到底，再压下卡扣。转接板的座子方向和微雪板可能不同，**以能看见金手指对准座子里的金属触点为准**，插不到底不要硬推。
3. 按 4.2 的表接 8 根杜邦线。建议顺序：先接 `GND` 和 `VCC`，再接信号线。
4. **先只接 VCC 和 GND，不要接信号线**，插上 USB，用万用表测转接板 `VCC` 和 `GND` 之间是不是 **3.3V 左右**。如果测到 5V，立刻拔电，检查是不是接到了 S3 的 `5V` / `VIN` 脚。
5. 确认 3.3V 后，拔掉 USB，再接 `DIN / CLK / CS / DC / RST / BUSY` 六根信号线。
6. 再检查一遍 8 根线，确认没有接错、没有松动、没有相邻两根短路。
7. 把 USB 线插到 S3 标 **`USB`** 的口（不是 `UART`）。
8. 上电后 S3 的电源灯亮，电脑识别串口。

### 4.4 面包板注意事项

- **S3 开发板可能比面包板中间槽宽**，插不进去不要硬掰针脚。可以直接用母对母杜邦线连接，或者用两块面包板拼一下，或者用杜邦线直接插排针。
- 面包板只用来“分线”，**不要从面包板的 5V 红轨给屏幕供电**。屏幕 VCC 必须来自 S3 的 `3V3`。
- 面包板中间的电源轨有些是分段的（中间有断口），用之前用万用表确认导通。
- 杜邦线要插到底，轻轻拉一下确认不松。SPI 线尽量短（10～15 cm 以内），太长容易花屏。
- 线不要绕成一团，尽量远离 USB 线和电源线。
- **不要带电插拔杜邦线。** 改线前先拔 USB。
- 接完用万用表通断档逐根确认：转接板 `DIN` 到 S3 `GPIO11` 通，`CLK` 到 `GPIO12` 通，……，`GND` 到 `GND` 通。
- 特别注意不要接到 S3 的 `5V` / `VIN`、`3V3` 旁边的 `EN`、`BOOT` 等引脚。

### 4.5 屏幕只能接 3.3V，不能接 5V

再强调一次：

- 转接板的 `VCC` / `PWR` **只能接 S3 的 `3V3`**。
- 不要接 `5V`、`VIN`、`VBUS`，也不要把 USB 的 5V 直接引到转接板。
- 5V 可能瞬间烧坏屏幕的驱动 IC，屏幕会彻底不亮，这种损坏不可逆。
- 上电前用万用表量一下 `VCC` 对 `GND` 的电压，确认是 3.3V 再插屏幕信号线。
- 微雪驱动板是另一回事：它用 USB 5V 供电，但板上有稳压电路，屏幕座输出的是屏幕需要的电压。**不要因为微雪板用 5V，就给 S3 的转接板也接 5V。**

### 4.6 S3 有两个 USB 口时插哪个

- 插标 **`USB`** 的口（原生 USB / USB CDC）。本项目的固件开了 `ARDUINO_USB_CDC_ON_BOOT=1`，`Serial` 走的就是这个口。
- 不要插标 **`UART`** / **`COM`** 的口。那个口是板载 USB 转串口芯片，能烧录、能看启动日志，但**看不到固件里的 `READY` / `OK` / `ERR`**。
- 烧录也可以用 `USB` 口；如果电脑只认 `UART` 口，也可以先用 `UART` 口烧录，但运行电脑端程序时要换回 `USB` 口。
- 一根线只插一个口，不要两个口同时插。

### 4.7 检查点

- [ ] 转接板 `VCC` 对 `GND` 测到 3.3V，不是 5V。
- [ ] 8 根线按表接好，逐根通断确认过。
- [ ] 没有相邻短路，没有松动。
- [ ] FPC 排线插到底、卡扣压紧。
- [ ] USB 插在 S3 标 `USB` 的口。
- [ ] 我知道路线 B 要用 `esp32s3` 这个 env。

---

## 5. 安装 VS Code + PlatformIO

### 5.1 安装 VS Code

1. 打开 <https://code.visualstudio.com/>，下载 Windows 版，双击安装。
2. 安装时建议勾选“添加到 PATH”（可选，不影响 PlatformIO）。
3. 安装完成后打开 VS Code。

### 5.2 安装 PlatformIO IDE 扩展

1. 在 VS Code 左侧点扩展图标（四个方块），或按 `Ctrl + Shift + X`。
2. 搜索 **`PlatformIO IDE`**（发布者是 PlatformIO）。
3. 点 **Install**，等待安装完成。安装过程中右下角可能会提示 reload，点重新加载。
4. 装好后左侧活动栏会出现一个“外星人 / 蚂蚁”图标，那就是 PlatformIO。

> 如果扩展商店打不开，检查网络或代理。国内网络下载 PlatformIO 工具链可能比较慢，耐心等，或者给 VS Code 配代理。

### 5.3 打开 `firmware/` 文件夹

1. VS Code 菜单：**File → Open Folder…**
2. 选择仓库里的 **`firmware`** 文件夹（里面直接有 `platformio.ini`、`include/`、`src/`）。
3. **不要打开仓库根目录**，也不要打开 `host/`。PlatformIO 需要以 `platformio.ini` 所在目录为工程根目录。
4. 打开后，VS Code 底部状态栏会出现 PlatformIO 的图标（✓、→、插头等）。如果弹出“是否信任此文件夹的作者”，选“是，我信任”，否则扩展可能不能正常工作。

### 5.4 第一次打开要等

第一次打开 `firmware/` 时，PlatformIO 会自动：

- 下载 `espressif32` 平台包；
- 下载 ESP32 工具链（编译器等）；
- 根据 `platformio.ini` 的 `lib_deps` 下载库：GxEPD2、Adafruit GFX、Adafruit BusIO、U8g2_for_Adafruit_GFX、ArduinoJson。

这个过程可能要几分钟到十几分钟，取决于网速。**不要急着点编译**，等底部进度条走完、状态栏不再显示 “PlatformIO: Installing…” 再操作。

### 5.5 在底部状态栏选 env

`firmware/platformio.ini` 里有两个环境：

| env | 对应板子 |
|---|---|
| `waveshare_esp32` | 路线 A：微雪驱动板（默认） |
| `esp32s3` | 路线 B：ESP32-S3 |

切换方法：

- 看 VS Code **最底部蓝色状态栏**，会显示当前 env，例如 `Default (waveshare_esp32)` 或 `waveshare_esp32`。
- 点它，在弹出的列表里选 `waveshare_esp32` 或 `esp32s3`。
- 也可以点左侧 PlatformIO 图标 → **Project Tasks** → 展开对应 env。

选错 env 的后果：编译出来的固件引脚不对，屏幕不会亮，或者串口没反应。**路线 A 选 `waveshare_esp32`，路线 B 选 `esp32s3`。**

### 5.6 检查点

- [ ] VS Code 里打开了 `firmware` 文件夹。
- [ ] 左侧有 PlatformIO 图标，底部状态栏有 ✓ / → / 插头图标。
- [ ] 第一次的库和工具链下载完成，没有红色报错。
- [ ] 底部 env 选的是 `waveshare_esp32` 或 `esp32s3`。

---

## 6. 编译和烧录固件

### 6.1 烧录前

1. **关掉电脑端程序**（如果已经运行了 `epaper_host.py` 或 `run_host.bat`）。
2. **关掉串口监视器**（PlatformIO 的插头图标、Arduino IDE 的串口监视器、PuTTY 等）。
3. 板子用 USB 连好电脑，设备管理器里能看到 `COMx`。
4. 微雪板确认 2 号开关在 ON；S3 确认 USB 插在 `USB` 口。
5. 确认底部 env 选对了。

### 6.2 选串口

PlatformIO 一般能自动找到板子的串口。如果电脑上只有一个 ESP32，通常不用管。

如果电脑上有多个串口（比如同时接了 Arduino、ESP32、USB 转串口），需要指定：

- 命令行查看串口：

  ```bash
  pio device list
  ```

- 烧录时临时指定：

  ```bash
  pio run -e waveshare_esp32 -t upload --upload-port COM5
  ```

- 或者在 `firmware/platformio.ini` 里加一行（把 COM5 换成你的口）：

  ```ini
  upload_port = COM5
  monitor_port = COM5
  ```

> 也可以直接看设备管理器里的 `COMx`，或者第 7 节的 `python epaper_host.py --list-ports` 输出。

### 6.3 点 ✓ 编译

> 下面的 `pio` 命令都在 `firmware/` 目录下执行；如果终端已经在 `firmware` 里，就不要重复 `cd`。

在 VS Code 底部状态栏点 **✓（Build）**，或者打开终端，在仓库根目录执行：

```bash
cd firmware
pio run -e waveshare_esp32
```

路线 B 把 env 换成 `esp32s3`：

```bash
pio run -e esp32s3
```

第一次编译会比较慢。看到类似下面的输出就是成功：

```
========================= [SUCCESS] Took 45.67 seconds =========================
```

如果报错：

- 红色错误里找第一个 `error:`，不要只看最后一行。
- 常见原因：网络没下载完库、`config.h` 里 `EPD_PANEL` 宏拼错、选错 env。
- 改完再点一次 ✓。

### 6.4 点 → 上传

板子连好，点底部状态栏的 **→（Upload）**，或者：

```bash
pio run -e waveshare_esp32 -t upload
```

路线 B：

```bash
pio run -e esp32s3 -t upload
```

看到类似下面的输出就是成功：

```
Writing at 0x00010000... (100 %)
Wrote 1234567 bytes ...
========================= [SUCCESS] Took 12.34 seconds =========================
```

烧录过程中 **不要拔 USB、不要按复位**。烧完板子会自动复位。

### 6.5 烧录失败：进下载模式

如果卡在 `Connecting...`、`Failed to connect to ESP32`、`Timed out waiting for packet header`，按下面的步骤让板子进下载模式：

**微雪驱动板 / 经典 ESP32：**

1. 按住 **BOOT** 不松。
2. 按一下 **EN**（就是 RST/复位），松开 EN。
3. 再松开 BOOT。
4. 回到 VS Code，重新点 → 上传。
5. 烧完后按一下 EN 复位。

**ESP32-S3：**

1. 按住 **BOOT** 不松。
2. 按一下 **RST**（有的板标 `EN`），松开 RST。
3. 再松开 BOOT。
4. 重新点 → 上传。
5. 烧完后按一下 RST。

其他排查：

- 换一根 **能传数据** 的 USB 线（很多“充电线”没有数据线芯）。
- 换一个 USB 口，直接插电脑，不要经过 Hub。
- 关掉电脑端程序、串口监视器、Arduino IDE。
- 确认选的是正确的 `COMx`，不是蓝牙串口或别的设备。
- 降低上传波特率：在 `platformio.ini` 的 env 里加 `upload_speed = 115200`，再试。
- Windows 设备管理器里如果有黄色感叹号，先装驱动（见 3.5）。

### 6.6 打开串口监视器

烧录成功后，点底部状态栏的 **插头图标（Monitor）**，或者：

```bash
pio device monitor -e waveshare_esp32
```

路线 B：

```bash
pio device monitor -e esp32s3
```

串口参数是 **115200 8N1**，`platformio.ini` 里已经配好 `monitor_speed = 115200`。

**路线 A（微雪板）**：打开监视器时板子会复位，应该看到：

```
READY epaper-sidescreen v1 GDEY042T81 400x300
```

最后两个数字是你的屏幕分辨率。如果型号/分辨率和实际不符，回第 2 节改 `config.h`。

**路线 B（S3 原生 USB）**：打开串口时板子 **不会复位**，所以可能看不到 `READY`。这时在监视器输入框里粘贴：

```json
{"v":1,"type":"ping"}
```

按回车，应该收到：

```
OK
```

收到 `OK` 就说明串口和固件都正常。也可以按一下板子上的 RST，再看 `READY`。

**手动发一条测试数据**（可选）：把下面这行**单行** JSON 粘贴到监视器，回车：

```json
{"v":1,"type":"stats","time":"10-28 14:05","cpu":23,"mem":61,"disk":72,"net_up":"120K","net_down":"3.4M","gpu":15,"gpu_temp":52,"tok":{"block_tokens":"145.9M","block_cost":40.69,"burn_tpm":"3.3K","remain_min":135,"today_tokens":"210M","today_cost":58.2}}
```

应该先收到 `OK`，几秒后屏幕从 “Waiting for host...” 变成仪表盘。

> 如果粘贴后没反应，检查是不是多行、有没有换行、引号是不是英文引号。固件要求一行一个 JSON，单行不超过 1024 字节。

### 6.7 检查点

- [ ] 编译输出 `SUCCESS`。
- [ ] 上传输出 `SUCCESS`。
- [ ] 串口监视器里能看到 `READY ...`，或者发 `ping` 能收到 `OK`。
- [ ] 屏幕显示 “Waiting for host...”（还没跑电脑端程序时这是正常的）。
- [ ] 如果手动发了测试 JSON，屏幕能显示仪表盘。

---

## 7. 电脑端程序

固件烧好后，屏幕会显示 “Waiting for host...”。接下来让电脑端程序把数据发过去。

### 7.1 安装 Python

1. 打开 <https://www.python.org/downloads/windows/>，下载 Python 3.10 或更高版本（64 位）。
2. 安装时 **务必勾选 “Add python.exe to PATH”**。
3. 安装完成后打开新的 PowerShell 或命令提示符（旧窗口不会自动更新 PATH），执行：

   ```bat
   python --version
   ```

   应该显示 `Python 3.10.x` 或更高。如果显示 `Python was not found`，说明 PATH 没配好，重新安装并勾选 Add to PATH；或者用 `py --version` 试试。

> 如果输入 `python` 弹出 Microsoft Store，说明系统里的“应用执行别名”抢占了。可以在“设置 → 应用 → 应用执行别名”里关掉 `python.exe` 和 `python3.exe`，或者直接用 `py` 命令。

### 7.2 安装依赖

打开 PowerShell，进入仓库的 `host` 目录（把路径换成你自己的）。小技巧：在文件资源管理器里打开 `host` 文件夹，在地址栏输入 `powershell` 回车，就会直接在这个目录打开 PowerShell。

```bat
cd C:\Lanes\P\host
python -m pip install -r requirements.txt
```

也可以在仓库根目录执行 `python -m pip install -r host/requirements.txt`，效果一样。`requirements.txt` 里只有两个包：

```
psutil>=5.9
pyserial>=3.5
```

装完验证：

```bat
python -c "import serial, psutil; print('ok')"
```

应该输出 `ok`。如果提示 `No module named serial`，说明装到了别的 Python 环境，用 `python -m pip install -r requirements.txt` 再试；如果 pip 下载慢，可以加国内镜像：

```bat
python -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple
```

### 7.3 安装 ccusage（显示 token 用量才需要）

Claude 的 token 数据来自本机的 `ccusage`。它需要 Node.js 20 或更高版本：

1. 安装 Node.js：<https://nodejs.org/>（选 LTS 20 或更高）。
2. 打开新的 PowerShell，执行：

   ```bat
   npm i -g ccusage
   ccusage --version
   ```

3. 试一下能不能拿到数据：

   ```bat
   ccusage blocks --active --json
   ccusage daily --json --since 20261028
   ```

   （`--since` 的日期换成今天，格式 `YYYYMMDD`。）

如果 `ccusage` 命令找不到：

- 确认 Node.js 和 npm 装好：`node --version`、`npm --version`。
- 重新打开一个终端（PATH 要新窗口才生效）。
- 用 `where ccusage` 看它在哪；如果只有 `ccusage.cmd`，电脑端程序会自动找 `.cmd`。
- 确实找不到时，在第 7.7 节的 `config.json` 里把 `ccusage_cmd` 写成完整路径，例如：

  ```json
  "ccusage_cmd": "C:\\Users\\你的用户名\\AppData\\Roaming\\npm\\ccusage.cmd"
  ```

  注意 JSON 里的反斜杠要写两个 `\\`，或者直接写正斜杠 `C:/Users/.../ccusage.cmd`。

> 没装 ccusage 也能跑，只是 token 相关的字段会是 `null`，屏幕上显示 `--`，CPU/内存/网速照常。见第 9 节。

### 7.4 先 `--list-ports` 找 COM 口

**先不要直接正式运行。** 第一步先列串口：

```bat
cd C:\Lanes\P\host
python epaper_host.py --list-ports
```

正常输出类似：

```
COM5     VID:PID=1A86:55D3  USB-SERIAL CH343 (COM5)
Auto-detect would pick: COM5
```

- `COM5` 就是你的板子。
- 最后一行是程序自动探测会选的口。它优先选 ESP32-S3 原生 USB（VID `303A`），其次是 CH340/CH343/CH9102（VID `1A86`）和 CP210x（VID `10C4`）。
- 如果输出 `No serial ports found.`，说明电脑没认到板子，先看第 9 节“找不到 COM 口”。

### 7.5 用 `--dry-run` 自测

不接板子也能测采集逻辑：

```bat
python epaper_host.py --dry-run --once
```

它会打印一行 JSON 然后退出，例如：

```json
{"v":1,"type":"stats","time":"10-28 00:36","cpu":37,"mem":60,"disk":83,"net_up":"11.7K","net_down":"24.4K","gpu":24,"gpu_temp":51,"tok":{"block_tokens":"213.3M","block_cost":56.75,"burn_tpm":"5.0K","remain_min":113,"today_tokens":"76.3M","today_cost":16.45}}
```

检查：

- `cpu` / `mem` / `disk` 是 0～100 的数字；
- `net_up` / `net_down` 是 `120K`、`3.4M` 这样的字符串；
- 有 NVIDIA 显卡时才有 `gpu` / `gpu_temp`；
- `tok` 里有 6 个字段，数字或 `null`。

> `--once` 会等后台的 ccusage 第一次结果，最多约 1.5 分钟（`ccusage_timeout × 2 + 5` 秒）。如果 ccusage 没装或很慢，可能等一会儿才输出；不想等可以按 `Ctrl + C`。

### 7.6 正式运行

**自动探测串口：**

```bat
python epaper_host.py
```

**指定串口（推荐，尤其是电脑上有多个串口时）：**

```bat
python epaper_host.py --port COM5
```

**其他常用参数**（每条单独执行，不要带行尾注释）：

```bat
python epaper_host.py --interval 5
python epaper_host.py --once
python epaper_host.py -v
python epaper_host.py --log host.log
```

- `--interval 5`：每 5 秒发一次（固件最快 5 秒刷一次）；
- `--once`：只发一条就退出；
- `-v`：输出调试日志；
- `--log host.log`：日志同时写入文件。

也可以直接 **双击 `host\run_host.bat`**。它等价于在 `host` 目录运行 `python epaper_host.py`，额外参数可以加在后面，例如 `run_host.bat --port COM5`。程序出错退出时窗口会停住，方便看错误。

运行成功后，日志里应该看到：

```
connected to COM5 @ 115200
board: OK
```

屏幕几秒内从 “Waiting for host...” 变成仪表盘，右上角显示 `ONLINE`。

**停止程序**：在窗口里按 `Ctrl + C`。

### 7.7 配置文件（可选）

把 `host\config.example.json` 复制成 `host\config.json`，按需修改：

```json
{
  "port": "COM5",
  "baud": 115200,
  "interval": 10,
  "ccusage_interval": 60,
  "ccusage_timeout": 45,
  "ccusage_cmd": null,
  "disk": null,
  "gpu": true
}
```

| 键 | 默认 | 说明 |
|---|---|---|
| `port` | `null` | 串口，如 `"COM5"`；`null` 表示自动探测 |
| `baud` | `115200` | 必须和固件一致 |
| `interval` | `10` | 发送间隔（秒），固件最快 5 秒刷一次 |
| `ccusage_interval` | `60` | ccusage 刷新间隔（秒） |
| `ccusage_timeout` | `45` | 单次 ccusage 超时（秒） |
| `ccusage_cmd` | `null` | ccusage 的可执行文件路径；`null` 表示在 PATH 里找 |
| `disk` | `null` | 统计哪个盘，如 `"D:\\"`；`null` 表示系统盘 |
| `gpu` | `true` | 是否调用 `nvidia-smi` |

命令行参数的优先级高于配置文件。例如 `--port COM6` 会覆盖 `config.json` 里的 `"port": "COM5"`。也可以用 `--config 路径` 指定另一个配置文件。

### 7.8 开机自启（可选）

**方法 A：启动文件夹（最简单）**

1. 按 `Win + R`，输入 `shell:startup`，回车，打开“启动”文件夹。
2. 在这个文件夹里新建 `host\run_host.bat` 的 **快捷方式**（右键 `run_host.bat` → 发送到 → 桌面快捷方式，再把快捷方式拖进启动文件夹）。
3. 如果需要指定串口，右键快捷方式 → 属性 → “目标”末尾加上 ` --port COM5`（注意前面有空格）。
4. 下次登录 Windows 就会自动运行。`run_host.bat` 里已经 `cd /d "%~dp0"`，所以工作目录是对的。

**方法 B：任务计划程序（不显示黑窗口）**

用 `pythonw.exe` 在后台运行，并把日志写到文件（下面这条命令在 **cmd** 里执行，PowerShell 的引号规则不同）：

```bat
schtasks /Create /TN "EpaperHost" /SC ONLOGON /RL LIMITED ^
  /TR "\"C:\Users\你的用户名\AppData\Local\Programs\Python\Python312\pythonw.exe\" \"C:\Lanes\P\host\epaper_host.py\" --port COM5 --log C:\Lanes\P\host\host.log"
```

- 把 `pythonw.exe` 的路径换成你自己的（`where pythonw` 可以查）。
- 把 `C:\Lanes\P\host\epaper_host.py` 换成你的实际路径。
- 删除任务：

  ```bat
  schtasks /Delete /TN "EpaperHost" /F
  ```

> 用 `pythonw` 时没有控制台，**一定要加 `--log`**，否则出问题看不到原因。日志默认输出到 stderr；`--log host.log` 会同时写文件。

### 7.9 检查点

- [ ] `python --version` 正常，`python -c "import serial, psutil"` 不报错。
- [ ] `--list-ports` 能看到 `COMx`，且自动探测选的是板子。
- [ ] `--dry-run --once` 能输出一行完整 JSON。
- [ ] 正式运行后日志出现 `connected to COM5 @ 115200` 和 `board: OK`。
- [ ] 屏幕右上角是 `ONLINE`，数据在变化。
- [ ] 拔掉 USB 约 60 秒后屏幕变成 `OFFLINE`；插回去后程序能在 5 秒内重连。

---

## 8. 屏幕上看什么、怎么刷新

### 8.1 屏幕布局

- **顶部黑条**：左边是电脑时间（`MM-DD HH:MM`），右边是 `ONLINE`；超过 60 秒没收到消息会变成反色的 `OFFLINE`。
- **左块 CLAUDE TOKENS**：
  - 当前 5 小时块的费用（`$40.69`）和 tokens（`145.9M`，大号数字）；
  - `Burn /min`：每分钟 token 消耗速度；
  - `Block left`：当前 5 小时块还剩多少时间（`2h15m`）；
  - `Today`：今日 tokens 合计；
  - `Today cost`：今日费用。
- **右块 SYSTEM**：
  - `CPU`、`MEM`、`DISK` 三条百分比条形图；
  - `Net up` / `Net down`：上传 / 下载速度；
  - `GPU` / `GPU temp`：有 NVIDIA 显卡且 `nvidia-smi` 可用时才显示，否则这两行隐藏。

> 屏幕上的标签是英文（CLAUDE TOKENS、SYSTEM 等），这是固件的设计，不是没刷中文。数值和单位是通用的，不影响使用。

### 8.2 刷新规则

- **只在内容变化时刷新**。数据没变就不刷，省电、省屏。
- 默认用 **局部刷新**；每 20 次局部刷新，或每 30 分钟，会自动做一次 **全刷** 清除残影。
- 两次刷新至少间隔 **5 秒**。电脑端默认 10 秒发一次，所以正常是 10 秒左右更新。
- 收到 `{"v":1,"type":"full_refresh"}` 会在下一次刷新时全刷一次。
- 60 秒没收到任何合法消息（包括 `ping`）就显示 `OFFLINE`，最后的数据保留。
- 开机画面是 “Waiting for host...”；收到第一条 `stats` 后切换成仪表盘，并做一次全刷。

### 8.3 手动全刷

如果残影比较明显，可以手动触发一次全刷。**先关掉电脑端程序**（COM 口只能一个程序用），用 PlatformIO 串口监视器发送：

```json
{"v":1,"type":"full_refresh"}
```

收到 `OK` 后，下一次刷新时屏幕会全刷一次。刷完关掉监视器，再重新运行电脑端程序。

---

## 9. 故障排查表

### 9.1 先做三个判断

1. **电脑端日志里有没有 `board: OK`？**
   - 没有 → 问题在 USB / COM / 驱动 / 接线，看“找不到 COM 口”和“上传失败”。
   - 有 → 串口通了，问题在屏幕侧（型号、FPC、开关、供电），看“屏幕不刷新 / 一直 BUSY / 花屏”。
2. **串口监视器里发 `ping` 有没有 `OK`？**
   - 有 → 固件活着，串口正常。
   - 没有 → 固件没跑起来、串口选错、或板子没进正常模式。
3. **`--list-ports` 能不能看到 `COMx`？**
   - 看不到 → 先解决电脑认板子的问题，不要继续折腾屏幕。

### 9.2 故障排查表

| 现象 | 最可能的原因 | 处理 |
|---|---|---|
| **屏幕完全不刷新**，但串口有 `OK` | 屏幕型号选错、FPC 没插好/插反、1 号开关档位不对、`EPD_RESET_MS` 太小、没按复位 | 对照第 2 节改 `config.h` 并重烧；断电重插 FPC；换 1 号开关另一档；`EPD_RESET_MS` 2→10；按 RST；发 `full_refresh` |
| **一直 BUSY**，屏幕卡住不动 | FPC 接触不良/插反、屏幕没供电、型号不对、S3 的 BUSY 接错脚 | 断电重插 FPC；测转接板 VCC=3.3V；确认 `EPD_PANEL`；确认 BUSY=GPIO7；`EPD_RESET_MS` 2→10 |
| **花屏 / 残影 / 只显示一半 / 颜色不对** | 型号或分辨率选错、局部刷新残影、三色屏用了黑白固件、SPI 线太长/接触不良 | 改对 `EPD_PANEL` 重烧；发 `full_refresh`；三色屏换三色固件；缩短杜邦线、重插 FPC |
| **找不到 COM 口** | USB 线只能充电、微雪 2 号开关在 OFF、驱动没装、S3 插了 `UART` 口、USB 口/Hub 问题 | 换数据线；2 号开关拨 ON；装 CH343/CP210x/CH340 驱动；S3 换 `USB` 口；直接插电脑 |
| **上传失败**：`Connecting...` / `Failed to connect` / `Timed out` | 没进下载模式、COM 被占用、选错口、线/驱动问题 | 按住 BOOT → 按 RST → 松开 RST → 松开 BOOT；关掉 host/监视器；选对 COM；换线；`upload_speed = 115200` |
| **token 显示 `--`** | `ccusage` 没装、不在 PATH、路径不对、ccusage 还没跑完、当前没有活跃块 | `npm i -g ccusage`；`ccusage --version`；`where ccusage`；在 `config.json` 设 `ccusage_cmd` 绝对路径；等第一次刷新；没有活跃块时 `block_tokens=0`、`remain_min=null` 是正常的 |
| **显示 OFFLINE** | 电脑端没运行/崩了、COM 选错、波特率不对、板子复位/拔线、串口被别的程序占用 | 看 host 日志有没有 `board: OK`；确认 `--port`；确认 115200；重新插 USB；关掉监视器/其他串口程序；重启 host |
| 屏幕全白或全黑，完全没反应 | FPC 插反/没插到底、屏没供电、型号不匹配、屏损坏 | 断电重插 FPC（翻面再试）；测 VCC=3.3V；确认型号；换一块屏对比 |
| `pyserial is not installed` | 依赖没装到当前 Python | `python -m pip install -r requirements.txt`；确认用的是同一个 Python |
| 打开串口失败 / `拒绝访问` / `port is busy` | 另一个程序占着 COM | 关掉 PlatformIO 监视器、Arduino IDE、其他串口工具；拔插 USB；再运行 |

### 9.3 几个高频问题的详细处理

#### 屏幕不刷新 / 一直 BUSY

按这个顺序排查，基本能定位：

1. **看电脑端日志**：有没有 `board: OK`？没有就先解决串口，不要怀疑屏幕。
2. **看串口监视器**：发 `ping` 有没有 `OK`？有 `OK` 说明固件在跑。
3. **断电，重插 FPC**：抬卡扣 → 拔出 → 看金手指有没有氧化/脏污 → 插到底 → 压卡扣。插反了就翻面重插。
4. **确认 1 号开关**：4.2/2.9 寸黑白用 3Ω 档，7.5 寸用 0.47Ω 档；不确定就换另一档试。
5. **确认 `config.h` 的 `EPD_PANEL`**：4.2 寸用 `PANEL_GDEY042T81`，2.9 寸用 `PANEL_GDEY029T94`，7.5 寸用 `PANEL_GDEY075T7`。改完要重新上传，不是只编译。
6. **改 `EPD_RESET_MS`**：把 `#define EPD_RESET_MS 2` 改成 `10`，重烧。有些裸屏/转接板需要更长的复位脉冲。
7. **按一下 RST**：有些板子上电后需要手动复位一次。
8. **测电压**：路线 B 测转接板 VCC 对 GND 必须是 3.3V；路线 A 的 FPC 座由板载电路供电，不要额外接 5V。
9. **换一块屏/换一块板**：如果手头有第二块屏，交叉测试能快速判断是屏还是板的问题。

“一直 BUSY” 很多时候不是固件 bug，而是 **FPC 没接触好** 或 **屏幕根本没供电**。BUSY 脚一直高电平，固件就会等下去。

#### token 显示 `--`

先分清是“全部 `--`”还是“只有某一项 `--`”：

- **全部 token 字段都是 `--`**：`ccusage` 没装、不在 PATH、路径不对，或者调用失败。电脑端日志里会有 `ccusage blocks failed:` / `ccusage daily failed:` 的 warning。
- **只有 `Block left` 是 `--`**：当前没有活跃的 5 小时块，`remain_min` 是 `null`，正常。
- **`Block tokens` / `Block cost` 是 0**：当前没有活跃块，程序按 0 发送，正常。
- **今天的数据是 0**：今天还没有产生 token，正常。

处理：

```bat
npm i -g ccusage
ccusage --version
ccusage blocks --active --json
ccusage daily --json --since 20261028
where ccusage
```

如果 `where ccusage` 找不到，但你在某个目录能看到 `ccusage.cmd`，就在 `host\config.json` 里写：

```json
"ccusage_cmd": "C:/Users/你的用户名/AppData/Roaming/npm/ccusage.cmd"
```

改完重启 host。ccusage 第一次跑可能比较慢（要读本地 Claude 数据），等 1 分钟左右；host 每 60 秒刷新一次。

#### 显示 OFFLINE

`OFFLINE` 只说明 **ESP32 超过 60 秒没收到合法消息**，不代表屏幕坏了。按顺序查：

1. 电脑端程序还在运行吗？窗口是不是被关了/崩了？
2. host 日志有没有 `connected to ...` 和 `board: OK`？
3. `--port` 是不是当前板子的 COM？拔插 USB 后 COM 号可能会变。
4. 是不是同时开了 PlatformIO 串口监视器/Arduino 串口监视器？同一个 COM 只能一个程序用。
5. 板子是不是被按了 RST 或重新上电？重新上电后 host 会在 5 秒内重连。
6. USB 线是不是松了？换口/换线。

host 每 5 秒重试一次连接；屏幕在 60 秒后才会显示 `OFFLINE`。所以拔插后等几秒到几十秒是正常的。

#### 上传失败

先试“手动下载模式”：

- 微雪板：按住 **BOOT** → 按一下 **EN** → 松开 EN → 松开 BOOT → 点上传。
- S3：按住 **BOOT** → 按一下 **RST** → 松开 RST → 松开 BOOT → 点上传。

再检查：

- 是不是选错了 env（路线 A 用 `waveshare_esp32`，路线 B 用 `esp32s3`）。
- 是不是选错了 COM（设备管理器里确认）。
- 是不是 host/监视器占着串口。
- 换一根数据线、换一个 USB 口。
- 在 `platformio.ini` 里加 `upload_speed = 115200` 降速。
- 还不行就点 PlatformIO 的 **Erase Flash**（或 `pio run -e waveshare_esp32 -t erase`，路线 B 换成 `esp32s3`）再烧。

---

## 10. 附录

### 10.1 引脚总表

**路线 A：微雪 e-Paper ESP32 驱动板（板载固定，不需要接线）**

| 屏幕信号 | ESP32 GPIO |
|---|---|
| SCK / CLK | 13 |
| DIN / MOSI | 14 |
| CS | 15 |
| DC | 27 |
| RST | 26 |
| BUSY | 25 |

**路线 B：ESP32-S3（`config.h` 默认值）**

| 屏幕信号 | ESP32-S3 GPIO |
|---|---|
| SCK / CLK | 12 |
| DIN / MOSI | 11 |
| CS | 10 |
| DC | 9 |
| RST | 8 |
| BUSY | 7 |
| VCC / PWR | 3V3（**不是 5V**） |
| GND | GND |

> `DIN` = `MOSI` = `SDA`，`SCK` = `CLK` = `SCL`，只是不同厂家的叫法。

### 10.2 `config.h` 常用参数

| 宏 | 默认 | 说明 |
|---|---|---|
| `EPD_PANEL` | `PANEL_GDEY042T81` | 屏幕型号，见第 2 节 |
| `EPD_RESET_MS` | `2` | 复位脉冲毫秒数；屏幕不亮可试 `10` |
| `SERIAL_BAUD` | `115200` | 串口波特率，必须和 host 一致 |
| `SERIAL_RX_BUFFER` | `4096` | 刷新期间串口缓冲区大小 |
| `MAX_LINE_LEN` | `1024` | 单行 JSON 最大字节数 |
| `MIN_REFRESH_MS` | `5000` | 两次刷新最小间隔（5 秒） |
| `FULL_REFRESH_EVERY` | `20` | 每 20 次局部刷新做一次全刷 |
| `FULL_REFRESH_MS` | 30 分钟 | 每 30 分钟做一次全刷 |
| `OFFLINE_TIMEOUT_MS` | `60000` | 60 秒没消息就显示 OFFLINE |

### 10.3 串口协议速查

电脑 → ESP32（UTF-8，一行一个 JSON，`\n` 结尾，≤1024 字节）：

```json
{"v":1,"type":"stats","time":"10-28 14:05","cpu":23,"mem":61,"disk":72,"net_up":"120K","net_down":"3.4M","gpu":15,"gpu_temp":52,"tok":{"block_tokens":"145.9M","block_cost":40.69,"burn_tpm":"3.3K","remain_min":135,"today_tokens":"210M","today_cost":58.2}}
```

```json
{"v":1,"type":"ping"}
```

```json
{"v":1,"type":"full_refresh"}
```

ESP32 → 电脑：

- 上电：`READY epaper-sidescreen v1 <型号> <宽>x<高>`，例如 `READY epaper-sidescreen v1 GDEY042T81 400x300`
- 收到合法消息：`OK`
- 出错：`ERR <原因>`，原因有 `bad_json ...`、`not_object`、`bad_version`、`missing_type`、`unknown_type`、`too_long`

所有字段都可以缺省或为 `null`，固件会显示 `--`。数字字段可以传数字，也可以传已经格式化好的字符串（如 `"145.9M"`）。

### 10.4 从零检查清单

打印出来或照着勾：

**屏幕与开关**

- [ ] 看过屏幕背面/FPC 丝印，确认型号、尺寸、分辨率、黑白/三色。
- [ ] 三色屏：没有直接烧黑白固件。
- [ ] `config.h` 的 `EPD_PANEL` 和屏幕一致。
- [ ] 微雪 1 号开关档位正确（3Ω 或 0.47Ω）。
- [ ] 微雪 2 号开关在 ON。

**接线**

- [ ] FPC 卡扣抬起 → 金手指朝向正确 → 插到底 → 卡扣压紧。
- [ ] 路线 B：8 根线按表接好，逐根通断确认。
- [ ] 路线 B：转接板 VCC 对 GND 测到 3.3V，没有接 5V。
- [ ] S3 的 USB 插在标 `USB` 的口。
- [ ] 没有带电插拔。

**烧录**

- [ ] VS Code 打开的是 `firmware` 文件夹。
- [ ] env 选对（`waveshare_esp32` / `esp32s3`）。
- [ ] 编译 `SUCCESS`。
- [ ] 上传 `SUCCESS`；失败时 BOOT + RST 进下载模式。
- [ ] 串口监视器 115200，能看到 `READY` 或发 `ping` 收到 `OK`。

**电脑端**

- [ ] Python 3.10+，`python -c "import serial, psutil"` 正常。
- [ ] 在 `host` 目录执行 `python -m pip install -r requirements.txt` 成功。
- [ ] 需要 token 时，`ccusage --version` 正常。
- [ ] `--list-ports` 能看到 `COMx`。
- [ ] `--dry-run --once` 输出一行 JSON。
- [ ] 正式运行后日志有 `board: OK`，屏幕显示 `ONLINE`。
- [ ] 知道怎么让程序开机自启（可选）。

### 10.5 已知限制

- **黑白路线支持三款屏**：4.2 寸 400×300、2.9 寸 296×128（横屏）、7.5 寸 800×480。4.2 寸三色屏走独立 env `waveshare_esp32_42tri`，见 [三色最短指南](quickstart-42-tricolor.md)；其实屏仍待验收。
- **屏幕标签是英文**：固件没有引入中文字库，显示的是英文标签 + 数字。
- **不是高刷屏**：最快 5 秒刷新一次，局部刷新会有残影，每 20 次/30 分钟自动全刷。
- **token 依赖 ccusage**：没装 ccusage 或 ccusage 调用失败时，token 区域显示 `--`，其他数据正常。
- **GPU 依赖 nvidia-smi**：没有 NVIDIA 显卡或没装驱动时，GPU 两行隐藏。
- **COM 口独占**：烧录、串口监视器、电脑端程序不能同时打开同一个口。
- **2.9 寸是横屏显示**：固件把原生 128×296 旋转成 296×128，这是正常现象。

### 10.6 出问题时需要提供什么

如果自己排查不出来，把下面这些信息一起发出来，别人能更快帮你：

1. 屏幕背面/FPC 的清晰照片（能看到型号丝印）。
2. 板子型号照片（微雪驱动板 / S3 开发板）。
3. 接线照片（路线 B 要能看到 8 根线两端）。
4. `python epaper_host.py --list-ports` 的输出。
5. `python epaper_host.py --dry-run --once` 的输出（tok 可以打码）。
6. host 的完整日志（`python epaper_host.py -v` 或 `--log host.log`）。
7. PlatformIO 编译/上传的完整报错（从第一个 `error:` 开始）。
8. 串口监视器里发 `ping` 后看到的内容（`OK` / `ERR ...` / 没反应）。

---

## 参考资料

- 微雪 e-Paper ESP32 Driver Board 使用说明（中文）：<https://docs.waveshare.net/E-Paper_ESP32_Driver_Board/Instructions-For-Use/>
- 微雪 e-Paper ESP32 Driver Board Wiki（英文）：<https://www.waveshare.com/wiki/E-Paper_ESP32_Driver_Board>
- PlatformIO 文档：<https://docs.platformio.org/>
- GxEPD2 库：<https://github.com/ZinggJM/GxEPD2>
- ccusage：<https://github.com/ryoppippi/ccusage>

> 本指南的引脚、命令和协议与仓库里的 `firmware/README.md`、`host/README.md` 对齐。如果代码后续更新，以那两个 README 为准。
