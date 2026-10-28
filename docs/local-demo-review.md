# 本机官方示例 4.2 寸三色分支核查（P-12）

> **记录性质**：P-12 当时的核查记录。记录日期：2026-10-28（P-12 提交日，依据 git log `eff9391`；不代表实际核查时刻）。
> 下文的“当时”指 P-12 核查时的代码状态：当时的 firmware 只有黑白驱动。之后 firmware 已加入三色驱动（`epd_tri.h`、`TriPlanes`、`EPD_TRI_PROFILE`），下文关于固件的描述不代表现在的状态。
> 导航（P-36，2026-10-28 补）：下文“下一步”里的型号照片是 P-12 当时的建议，当前三色流程不要求照片或型号证据。当前进度和入口见 [三色屏上手入口](quickstart-42-tricolor.md)。

核查对象：本机只读资料 `C:\Users\27189\Downloads\E-Paper_ESP32_Driver_Board_Code\E-Paper_ESP32_Driver_Board_Code`。对照对象：P-12 核查时仓库中的 `firmware/include/config.h`、`firmware/src/ui.cpp`、`firmware/src/main.cpp`。

本次只写核查报告。没有修改固件，没有烧录，没有连接硬件，没有编译，也不宣称实测通过。型号确认与通用兼容性指南属于 P-7 和 `docs/guide.md` 的范围，本文不重复。

## 结果

1. 官方包有 3 个 4.2 寸三色入口：`epd4in2bc-demo`、`epd4in2b_V2-demo`、`epd4in2b_V2_old-demo`。都是 400×300、双平面（黑白 + 红或黄），但分属两代命令集。
2. 三个三色入口都没有声明控制器型号或商品型号。整个 `examples` 唯一的控制器字符串 `//UC8176C` 在单色分支，不能用于推断三色屏。
3. 三色例程的引脚与当时 `BOARD_WAVESHARE_ESP32` 完全一致，可直接复用。
4. 当时固件是纯黑白：默认 `GDEY042T81`（SSD1683），`GxEPD2_BW`，单平面。不能直接驱动三色屏。
5. 代码不能确定用户手中屏的型号。要看屏背丝印、FPC 或订单。因此本轮不挑分支、不自动轮试、不烧录。

## 下一步

- **用户**：提供屏幕背面、FPC 或包装上的型号照片，或订单上的型号名。
- **型号确认后**：按 §6.2 选一个入口，只打开一个 Demo，先编译确认工具链，再烧录。
- **没有标签时**：停在这里，不要三选一轮试。
- **固件适配**（§4.4 的 7 项）：本轮未做，需要单独派工。

## 1. 路径与版本

- `<官方包根>` = `C:\Users\27189\Downloads\E-Paper_ESP32_Driver_Board_Code\E-Paper_ESP32_Driver_Board_Code`
- `<官方示例根>` = `<官方包根>/examples/esp32-waveshare-epd`
- `<项目根>` = `C:\Lanes\.worktrees\P\P-12`
- 官方包是 Arduino 库布局：`library.properties:1-9` 声明 `waveshare-e-Paper`、`architectures=esp32`。`readme_EN.txt:13-18` 说明例程基于 Arduino，并称已在 E-Paper ESP32 Driver Board 上验证。这是厂商说明，不是本次实测。
- 与 4.2 三色相关的版本记录：`Version_EN.txt:10`（2020-11-27 新增 4.2inch B V2）、`:31`（2024-04-22 更新 4.2inch e-Paper (B) V2）、`:33`（2024-08-08 更新 4.2B）。
- `<官方示例根>/src/EPD.h:43-45` 同时包含 `EPD_4in2bc.h`、`EPD_4in2b_V2.h`、`EPD_4in2b_V2_old.h`，三个三色驱动都在公开头文件集合里。

## 2. 4.2 寸分支清单

排除依据是函数签名，不是目录名。三色分支的 `Display` 接收 `blackimage` 和 `ryimage` 两个缓冲区；`epd4in2-demo` 与 `epd4in2_V2-demo` 只接收一个 `Image`。

| 分支 | Demo 入口（首行标识，`.ino:11`） | 驱动实现 | 显示接口与平面 | 判定 |
|---|---|---|---|---|
| `epd4in2bc-demo`（`.ino:11`） | `EPD_4IN2BC_test Demo` | `src/utility/EPD_4in2bc.cpp` | `EPD_4IN2BC_Display(blackimage, ryimage)`（`EPD_4in2bc.h:95`）；0x10/0x13 | **三色 B/C 旧命令集** |
| `epd4in2b_V2-demo`（`.ino:11`） | `EPD_4IN2B_V2_test Demo` | `src/utility/EPD_4in2b_V2.cpp` | `EPD_4IN2B_V2_Display(blackimage, ryimage)`（`EPD_4in2b_V2.h:41`）；新面板 0x24/0x26，旧面板 0x10/0x13 | **三色 B V2，运行时新/旧双路径** |
| `epd4in2b_V2_old-demo`（`.ino:11`） | 同上字符串 | `src/utility/EPD_4in2b_V2_old.cpp`（`_1` 后缀 API） | 同上；旧路径发原始 RY，新路径发 `~ryimage` | **V2 的独立副本**；仍会自动检测，不是强制旧屏 |
| `epd4in2-demo`（`.ino:11`） | `EPD_4IN2_test Demo` | `src/utility/EPD_4in2.cpp` | 单平面 `EPD_4IN2_Display(UBYTE *Image)`（`EPD_4in2.h:124`）；`//UC8176C`（`EPD_4in2.cpp:474`）仅此分支 | **黑白，不是三色** |
| `epd4in2_V2-demo`（`.ino:11`） | `EPD_4IN2_V2_test Demo` | `src/utility/EPD_4in2_V2.cpp` | 单平面 `EPD_4IN2_V2_Display(UBYTE *Image)`（`EPD_4IN2_V2.h:47`） | **黑白，不是三色** |

三个三色头文件定义 `EPD_4IN2BC_WIDTH 400`、`HEIGHT 300`（`EPD_4in2bc.h:90-91`），`EPD_4IN2B_V2_WIDTH`/`HEIGHT`（`EPD_4in2b_V2.h:36-37`、`EPD_4in2b_V2_old.h:38-39`），均为 400×300。单色分支 `EPD_4IN2_WIDTH 400`（`EPD_4in2.h:118-119`）、`EPD_4IN2_V2_WIDTH 400`（`EPD_4in2_V2.h:37-38`）也是 400×300，但它们是单色。

## 3. 证据

### 3.1 分辨率与缓冲区

- Demo 的 `Imagesize` 公式为 `((WIDTH % 8 == 0) ? WIDTH / 8 : WIDTH / 8 + 1) * HEIGHT`，对 400×300 即 `400/8*300` = 15000 字节。三个三色 Demo 各申请两个同样大小的缓冲区（`epd4in2bc-demo.ino:21-29`、`epd4in2b_V2-demo.ino:21-29`、`epd4in2b_V2_old-demo.ino:21-29`）。
- `epd4in2b_V2-demo/ImageData.c:34` 的 `gImage_4in2bc_b[]` 与 `gImage_4in2bc_ry[]` 各含 15000 个 payload 字节。数组声明行末的 `/* 0X00,0X01,0X90,0X01,0X2C,0X01, */` 只是 400/300 的十六进制注释，不属于数据。三个三色 Demo 的 `ImageData.c` 都经去注释后逐字节统计确认。
- 对当时固件的含义：三色需要两块 15000 字节平面（黑/白 + 红/黄），约 30 KB 帧缓冲；当时黑白驱动只需一块。能否容纳还要看 JSON、String、栈的余量，本文未做堆占用实测。

### 3.2 控制器：三个三色分支都没有声明

在 `<官方示例根>/src/utility/EPD_4in2*` 与三个 `epd4in2*` Demo、以及 `readme_*.txt` 中检索 `UC8176|UC8151|SSD168|SSD16|IL0398|IL0373|GDEY...|GDEW|GDEH|controller`，唯一命中是 `src/utility/EPD_4in2.cpp:474` 的 `//UC8176C`，位于 `EPD_4IN2_Init_Fast()` 上方。它属于**单色** 4.2 V1 驱动，不能外推到三色。

`EPD_4in2b_V2.cpp:191-198` 的 `0x2F` 读回、`:84` 的 `0x71` 状态轮询、以及 `EPD_4in2bc.cpp:165-166` 的 `0x00/0x0F` "LUT from OTP"，只能说明它是带 OTP 波形、支持 SPI 命令集的墨水屏控制器，**不能据此命名具体 IC**。结论是"未声明"。

### 3.3 SPI 引脚与读写方式

`src/DEV_Config.h:47-52`：SCK 13、MOSI 14、CS 15、RST 26、DC 27、BUSY 25。

- `src/DEV_Config.cpp:32-44` 初始化上述引脚；`:80-98` 用软件翻转 SCK/MOSI 实现 `DEV_SPI_WriteByte()`。
- `:100-117` 的 `DEV_SPI_ReadByte()` 会把 **MOSI 引脚切换为输入** 再逐位读取。代码中没有独立的 MISO 引脚定义。也就是说，官方 V2 的 `0x2F` 探测是在 MOSI 引脚上反向读取，不是常规硬件 SPI 的 MISO。

与当时固件的关系：

- `<项目根>/firmware/include/config.h:19-26` 的 `BOARD_WAVESHARE_ESP32` 引脚与上表逐项一致；`firmware/platformio.ini:24-25` 也注明这组固定引脚。引脚层面可以直接复用。
- `<项目根>/firmware/include/config.h:53` 定义 `EPD_MISO -1`，注释为 "e-paper is write-only"。`firmware/src/ui.cpp:233-234` 用 `SPI.begin(EPD_SCK, EPD_MISO, EPD_MOSI, EPD_CS)` 走硬件 SPI。所以当时的代码路径不会执行官方的 `0x2F` 读回，也没有可用的读回线。

### 3.4 复位与 BUSY

行号默认指 `EPD_4in2bc.cpp`（B/C 旧命令集）或 `EPD_4in2b_V2.cpp`（V2），表中已写明文件名的除外。

| 分支 | 复位 | BUSY 等待 | 说明 |
|---|---|---|---|
| `EPD_4in2bc` | 高 200 ms → 低 **200 ms** → 高 200 ms（`:91-99`） | `while (Read == 0) delay(100)`，**0 = busy，1 = idle**（`:131-138`） | 旧命令集，复位脉宽明显更长 |
| `EPD_4IN2B_V2` 新面板路径 | 高 200 ms → 低 **2 ms** → 高 200 ms（`:40-48`） | `while (Read == 1) delay(10)`，**1 = busy，0 = idle**（`:91-98`） | 不发 0x71，直接读 BUSY 引脚 |
| `EPD_4IN2B_V2` 旧面板路径 | 同上（2 ms） | 先发 `0x71`，再 `while (!Read) delay(20)`，**0 = busy，1 = idle**（`:80-89`） | 与新面板路径极性相反 |
| 自动检测 | 复位后发 `0x2F`，延时 50 ms，读回 `i`；`i == 0x01` 走新路径，否则走旧路径（`:185-209`，判断在 `:198-208`） | `flag` 决定后续 `ReadBusy/Clear/Display/Sleep` 走哪套（`:100-106`、`:269-275`、`:332-338`、`:359-365`） | 这是"新/旧面板"分支，不是型号识别 |

`EPD_4in2b_V2_old.cpp` 是同一套逻辑的独立副本，复位/BUSY 行号分别为 `:39-47`、`:79-105`、`:184-207`。因此"old-demo 会强制旧面板"不成立：它同样先做 `0x2F` 自动检测（`:184-207`），只是公开函数加了 `_1` 后缀。

对当时固件：`config.h:57-59` 只有一个 `EPD_RESET_MS`，默认 2 ms。这能匹配 V2，但不匹配 `EPD_4in2bc` 的 200 ms。BUSY 极性也不能用同一个常量覆盖新/旧路径。`ui.cpp:236-237` 把 BUSY 处理交给 GxEPD2 的 busy callback，接入三色驱动时必须确认该回调的极性。

### 3.5 色平面与反相

行号指同一行所示的驱动文件（`EPD_4in2bc.cpp`、`EPD_4in2b_V2.cpp`、`EPD_4in2b_V2_old.cpp`）。

| 分支 | 黑/白平面命令 | 红/黄平面命令 | RY 是否反相 | 清屏值 |
|---|---|---|---|---|
| `EPD_4in2bc` | `0x10`（`:206`） | `0x13`（`:213`） | 否，直接发 `ryimage`（`:216`） | 0x10 全 `0xFF`、0x13 全 `0xFF`（`:179-191`） |
| `EPD_4IN2B_V2` 新路径 | `0x24`（`:312`） | `0x26`（`:319`） | 是，`~ryimage`（`:322`） | 0x24 全 `0xFF`、0x26 全 `0x00`（`:249-261`） |
| `EPD_4IN2B_V2` 旧路径 | `0x10`（`:287`） | `0x13`（`:294`） | 是，`~ryimage`（`:297`） | 0x10 全 `0xFF`、0x13 全 `0x00`（`:223-235`） |
| `EPD_4in2b_V2_old` 旧路径 | `0x10`（`EPD_4in2b_V2_old.cpp:285`） | `0x13`（`:292`） | 否，直接发 `ryimage`（`:295`） | 0x10 全 `0xFF`、0x13 全 `0xFF`（`:221-233`） |
| `EPD_4in2b_V2_old` 新路径 | `0x24`（`:310`） | `0x26`（`:317`） | 是，`~ryimage`（`:320`） | 0x24 全 `0xFF`、0x26 全 `0x00`（`:247-259`） |

**必须注意的差异**：两份 V2 驱动副本对旧面板路径的 RY 处理不一致。`EPD_4in2b_V2.cpp:297` 发 `~ryimage`，`EPD_4in2b_V2_old.cpp:295` 发原始 `ryimage`；清屏值也不一致（前者 0x13 发 `0x00`，后者发 `0xFF`）。本文只记录代码事实，不判断哪份正确。接入时必须选一份并用实物验证，不能凭目录名猜。

另外，代码中的缓冲区叫 `RYImage`，Demo 注释写的是 `// Red or Yellow`（如 `epd4in2b_V2-demo.ino:20`），同一套三色分支同时覆盖 B（红）和 C（黄），代码里没有区分两者的逻辑。

### 3.6 刷新与休眠

行号指同一分支的驱动文件（`EPD_4in2bc.cpp`、`EPD_4in2b_V2.cpp`、`EPD_4in2b_V2_old.cpp`）。

| 分支 | 全屏刷新 | 休眠 |
|---|---|---|
| `EPD_4in2bc` | `0x12`，延时 100 ms，等 BUSY（`:144-149`） | `0x02` → 等 BUSY → `0x07` + `0xA5`（`:227-232`） |
| `EPD_4IN2B_V2` 新路径 | `0x22` + `0xF7`，再 `0x20`，等 BUSY（`:326-329`） | `0x10` + `0x03`（`:353-357`） |
| `EPD_4IN2B_V2` 旧路径 | `0x12`，延时 100 ms，等 BUSY（`:301-303`） | `0x50` + `0xF7` → `0x02` → 等 BUSY → `0x07` + `0xA5`（`:344-352`） |
| `EPD_4in2b_V2_old` | 与新/旧路径相同（`:299-301`、`:324-327`） | 同在 `:342-357` |

三个三色 Demo 的 `setup()` 都只做整屏初始化和整屏刷新，没有局部窗口调用，也没有快速刷新入口。文件头注释只列出被移除的 `0x90/0x91/0x92` 宏名。这只是这三份例程的事实，不代表该面板绝对不能局部刷新。

Demo 调用顺序一致：`Init()` → `Clear()` → `Display()` → 绘图 → `Display()` → `Clear()` → `Sleep()`（`epd4in2b_V2-demo.ino:15-16,42,77,82,85`、`epd4in2bc-demo.ino:15-16,42,77,82,85`、`epd4in2b_V2_old-demo.ino:15-16,42,77,82,85`，`_old` 版调用 `_1` 后缀）。

## 4. 对照当时固件（P-12 核查时）

### 4.1 当时的状态

- **选屏**：`firmware/include/config.h:7` 默认 `PANEL_GDEY042T81`（4.2" 400×300 黑白，Waveshare 4.2" V2，SSD1683）；`:8-9` 另两个也是黑白；`:11-13` 编译期选择。当时没有任何三色宏。
- **驱动**：`firmware/src/ui.cpp:3` 只包含 `GxEPD2_BW.h`；`:29` 实例化 `GxEPD2_BW<EPD_DRIVER, EPD_DRIVER::HEIGHT>`；`:12-26` 的面板映射全是单色类。
- **绘制**：`ui.cpp:74-78` 的 `text()` 只在 `GxEPD_BLACK`/`GxEPD_WHITE` 间切换；`:133-146` 的页眉和反色徽章也只用黑白；`:257` 每次 `fillScreen(GxEPD_WHITE)` 后绘制。没有红/黄前景色，也没有第二个平面。
- **刷新**：`firmware/src/main.cpp:185-211` 的 `refreshIfNeeded()` 默认局部刷新；`:193` 只在强制全刷、首次仪表盘、达到 `FULL_REFRESH_EVERY` 或 `FULL_REFRESH_MS` 时才 `full=true`；`:201` 调 `ui::render(snap, full)`。`config.h:67-69` 为 5 秒最小间隔、20 次局部刷新、30 分钟全刷。
- **渲染窗口**：`ui.cpp:249-265`，`full=false` 时 `setPartialWindow(0,0,w,h)`（整屏大小的局部刷新），`full=true` 时 `setFullWindow()`；最后都 `display.powerOff()`（`:264`）。
- **数据模型**：`firmware/src/model.h:20-39` 的 `ViewState`/`Stats` 只有文本、百分比和在线状态，没有颜色字段。

### 4.2 差距表

| 维度 | 官方 4.2 三色 | 当时固件 | 差距/适配方向 |
|---|---|---|---|
| 面板与驱动 | 未声明型号/控制器；`EPD_4in2bc`、`EPD_4in2b_V2` 两代命令集 | `GDEY042T81`/SSD1683 黑白，`GxEPD2_BW` | 需要三色驱动类，或按官方命令集实现的最小驱动；不能沿用 `GxEPD2_BW` |
| 分辨率 | 400×300 | 400×300（`config.h:7`） | 布局、字号可复用 |
| 引脚 | 13/14/15/26/27/25（`DEV_Config.h:47-52`） | 完全一致（`config.h:19-26`） | 可直接复用 |
| 读回线 | `0x2F` 经 MOSI 反向读取（`DEV_Config.cpp:100-117`、`EPD_4in2b_V2.cpp:191-198`） | `EPD_MISO -1`（`config.h:53`），硬件 SPI（`ui.cpp:233-234`） | 自动检测不能直接移植：要么提供可读数据线，要么跳过自动检测、先确认型号 |
| 复位 | 旧 B/C 200 ms，V2 2 ms | 单一 `EPD_RESET_MS` 默认 2 ms（`config.h:57-59`） | 需按屏型配置 |
| BUSY | 新面板 1=busy，旧面板 0=busy（`EPD_4in2b_V2.cpp:80-98`） | GxEPD2 busy callback（`ui.cpp:236-237`） | 接三色驱动时必须匹配所选路径的极性 |
| 色平面 | 黑/白 + RY 两个 15000 字节平面 | 单平面黑白（`ui.cpp:29,74-78,257`） | 需要第二平面、红/黄绘制 API、彩色高亮 |
| 刷新 | 只有整屏刷新 | 默认局部刷新，周期性全刷（`main.cpp:193,201`） | 三色路径应强制整屏；刷新节流和残影策略要重新评估 |
| 休眠 | 见 §3.6 | 每次 render 后 `display.powerOff()`（`ui.cpp:264`） | 按所选面板确认 `powerOff` 是否等价，不能默认沿用 |
| 数据/UI | 双平面 | 无颜色字段（`model.h:20-39`） | 颜色可由在线/离线、阈值等本地派生；协议 v1 不必改也能先做 |

### 4.3 可复用点

1. **引脚映射**：`config.h:19-26` 与官方 `DEV_Config.h:47-52` 完全一致，`waveshare_esp32` 环境不用改线。
2. **400×300 布局**：`ui.cpp:54-58` 按宽度选 `THEME_MEDIUM`（宽度 ≥360），4.2 寸正好落在该档，仪表盘排版可继续用。
3. **串口协议、离线逻辑**：`main.cpp:110-148`、`:185-211` 与面板无关，三色化不需要改协议。
4. **非阻塞 BUSY 回调**：`ui.cpp:224-243` 在等 BUSY 时继续 `pollSerial()`，比官方 Demo 的阻塞 `while` 更适合"串口不能停"的需求。接三色驱动时应保留。
5. **刷新策略骨架**：`main.cpp:185-211` 的最小间隔、全刷计数、内容签名可复用；但三色路径要把 `full` 恒置为真，或至少禁用 partial window。
6. **官方初始化/刷新/休眠序列**：可作为自写三色驱动的参考，尤其是新/旧 V2 两套 `0x22/0x20` 与 `0x12` 的差异。不建议把整份第三方源码搬进仓库。

### 4.4 适配所需修改（本轮不做）

1. **选屏层**：`config.h` 增加"三色 + 已确认型号"的编译期选项。当时默认是黑白 `GDEY042T81`，型号不明时不改默认值。
2. **驱动层**：用支持三色的驱动类（如 GxEPD2 的三色家族，具体类要等型号确认）或最小自写驱动替换 `GxEPD2_BW`，需要两个 15000 字节平面。
3. **绘制层**：`ui.cpp` 的 `text()`、`barRow()`、页眉等处增加红/黄前景色；`fillScreen` 和清屏同时处理两个平面。`display.width()/height()` 仍可复用。
4. **刷新层**：三色路径禁用 `setPartialWindow`，每次全屏更新；重新评估 `MIN_REFRESH_MS`、`FULL_REFRESH_EVERY`、`FULL_REFRESH_MS`。
5. **时序层**：复位脉宽、BUSY 极性、休眠序列做成按面板选择的常量。不能靠一个 `EPD_RESET_MS` 覆盖旧 B/C 的 200 ms 和 V2 的 2 ms。
6. **自动检测层**：当时 `EPD_MISO -1` 读不到 `0x2F` 的返回。若要复用官方新/旧自动分支，需要硬件提供可读回的数据线，并改 SPI 初始化；否则只能先由标签或订单确认型号，再选一条固定路径。
7. **内存层**：第二平面约 +15 KB；还要叠加 JSON 文档、String、栈。上板时看 Free Heap 和最大连续块。本文未做运行时测量。

## 5. 这些例程能否确定实物型号

**不能。** 依据：

1. 三个三色分支都没有商品型号或控制器型号字符串。唯一命名的控制器 `UC8176C` 在单色 `EPD_4in2.cpp:474`，不能外推。
2. 三个三色分支都是 400×300、同一组引脚、同一套 B/C 命名。代码没有"这是 GDEY042Z98 还是别的型号"的判断。
3. `0x2F` 自动检测（`EPD_4in2b_V2.cpp:191-198`）只在"新/旧初始化路径"间二选一，不返回商品型号，也不能区分 B（红）和 C（黄）。`epd4in2b_V2_old-demo` 也执行同样的检测（`EPD_4in2b_V2_old.cpp:184-207`），目录名不能当作型号线索。
4. 两份 V2 副本在旧路径的 RY 反相和清屏值上互不一致（见 §3.5）。连"旧面板该发什么"都不能只靠代码推断，必须由实物验证。

所以用户只知道"4.2 寸三色"时，正确做法是看屏背面、FPC 或包装上的丝印或订单型号，而不是让代码自动轮试。型号识别流程见 `docs/guide.md:156-196`（P-7），本文不重复。

## 6. 官方例程验证入口

本轮不烧录。下面把"现在可做的只读步骤"和"以后硬件验证的前置条件"分开。

### 6.1 现在可做的只读步骤

1. 按 `readme_EN.txt:16-18` 了解官方安装方式：把整个 `esp32-waveshare-epd` 放到 Arduino 的 `hardware/espressif/esp32/libraries` 下，或用 Arduino IDE 的库方式引入。本项目是 PlatformIO，不能直接把 `.ino` 当 PlatformIO 源文件编译。
2. 只读打开三个入口，确认首行打印和调用序列：`examples/epd4in2bc-demo/epd4in2bc-demo.ino:11-16`、`examples/epd4in2b_V2-demo/epd4in2b_V2-demo.ino:11-16`、`examples/epd4in2b_V2_old-demo/epd4in2b_V2_old-demo.ino:11-16`。
3. 对照 `src/utility/EPD_4in2bc.h:90-95`、`EPD_4in2b_V2.h:36-41`、`EPD_4in2b_V2_old.h:38-44`，确认分辨率与双平面签名。不要把 `epd4in2-demo`、`epd4in2_V2-demo` 当三色例程。
4. 阅读 `src/DEV_Config.cpp:100-117`，确认 `0x2F` 读回依赖 MOSI 反向读取，这与当时 `EPD_MISO -1` 的硬件 SPI 路径不同。

### 6.2 硬件验证入口（仅在型号已确认且用户同意烧录后）

先看标签，再选入口。**没有标签就停在这里，不要三选一轮试。**

| 标签/订单能确认的信息 | 可考虑的入口 | 备注 |
|---|---|---|
| `4.2inch e-Paper (B)` 或 `(C)`，非 V2 | `epd4in2bc-demo` | 候选映射，不是型号判定；旧命令集；复位 200 ms；0x10/0x13 |
| `4.2inch e-Paper (B) V2` | `epd4in2b_V2-demo` | 运行时再分新/旧；需要 `0x2F` 读回能力 |
| 只写"4.2 寸三色"，没有 B/C、没有 V2 | **不选** | 先查丝印或订单；不要用 `epd4in2b_V2_old-demo` 猜"旧屏" |

未来执行时的步骤：

1. 按官方 readme 安装库，Arduino IDE 选择与 E-Paper ESP32 Driver Board 对应的 ESP32 开发板和串口。
2. 只打开上表对应的**一个** Demo，先编译，确认工具链通过。
3. 烧录后打开 115200 串口，记录首行（如 `EPD_4IN2BC_test Demo` 或 `EPD_4IN2B_V2_test Demo`）。
4. 观察 `Init/Clear`、示例图、绘图、再次 `Display`、`Clear`、`Sleep` 各阶段，重点记录：颜色是否正确、BUSY 是否释放、休眠后能否重新初始化。
5. 若显示异常，停止并记录现象、照片、串口日志，不要自动改烧另一个分支，把结果交回再决定。
6. 只有拿到串口日志和实物照片，才可以写"该分支在实物上验证通过"。本次没有做这些，不能宣称实测通过。

`epd4in2b_V2_old-demo` 不适合作为"旧屏专用入口"：它同样会自动检测（`EPD_4in2b_V2_old.cpp:184-207`），且与 `epd4in2b_V2-demo` 在旧路径的 RY 处理上不一致（§3.5）。把它当型号选择器只会增加变量。

## 7. 静态验证记录

本次做的是静态核查，**没有**执行 Arduino/PlatformIO 编译，**没有**连接开发板，**没有**烧录，也没有写入下载目录。

1. **行号与文件存在性**：逐文件读取上述 `.h/.cpp/.ino`，确认引用的行号与内容一致。另对 26 个关键行（分辨率宏、`0x2F` 判断、BUSY 极性、RY 反相、引脚、固件现状）做内容断言，全部通过。三个 Demo 各 96 行，`EPD_4in2bc.cpp` 233 行，`EPD_4in2b_V2.cpp` 365 行，`EPD_4in2b_V2_old.cpp` 363 行。
2. **符号闭环**：用正则提取三个 Demo 中所有 `EPD_4IN2BC_*`、`EPD_4IN2B_V2_*` 调用，与驱动文件的函数定义对照。`epd4in2bc-demo` 的 `Init/Clear/Display/Sleep` 定义在 `EPD_4in2bc.cpp`；`epd4in2b_V2-demo` 的四个调用定义在 `EPD_4in2b_V2.cpp`；`epd4in2b_V2_old-demo` 的四个 `_1` 调用定义在 `EPD_4in2b_V2_old.cpp`。没有发现 Demo 调用了不存在的符号。
3. **图像平面大小**：对三个三色 Demo 的 `ImageData.c` 去注释后统计 `0x..` 字节，`gImage_4in2bc_b` 与 `gImage_4in2bc_ry` 均为 **15000** 字节，与 `400/8*300` 一致。若把声明行末 6 字节的分辨率注释也算进去会得到 15006，已排除。
4. **控制器检索**：只命中 `EPD_4in2.cpp:474`，三色文件无命中。这是"未声明"的负证据，不是控制器结论。
5. **引脚对照**：`DEV_Config.h:47-52` 与 `config.h:19-26` 逐项相同；`platformio.ini:24-25` 的注释也一致。
6. **文档检查**：本文件无尾随空白，LF 换行，末尾有换行。`git status --short` 显示只新增 `docs/local-demo-review.md`，固件与现有指南未改。

这些检查能证明"代码里写了什么、引用是否对得上"，不能证明"编译能过"或"实物能显示"。编译与硬件验证需另做，且不能在型号不明时自动轮试。

## 8. 遗留与边界

- 用户实物的商品型号、控制器型号、B/C 颜色、V2/非 V2 批次仍未知。本文不能也不应替用户选定分支。
- 官方两份 V2 副本在旧路径的 RY 反相与清屏值上不一致，哪份适用于实物需要硬件验证。本文只记录差异。
- `0x2F` 自动检测在当时 `EPD_MISO -1` 的硬件 SPI 路径下不可用。若后续要复用，需要改硬件和驱动层，不能只改一个宏。
- 本轮没有改固件，没有新增第三方源码，没有重复 `docs/guide.md` 的接线和型号指南。P-7 继续负责通用兼容性与操作指南。
- 下一步需要用户提供屏幕背面、FPC 或包装的型号照片或订单名。确认后才谈"选哪个官方入口"和"是否烧录验证"。
