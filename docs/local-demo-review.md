# 本机官方示例 4.2 寸三色分支核查（P-12）

> 核查对象：本机只读资料 `C:\Users\27189\Downloads\E-Paper_ESP32_Driver_Board_Code\E-Paper_ESP32_Driver_Board_Code`
> 对照对象：当前仓库 `firmware/include/config.h`、`firmware/src/ui.cpp`、`firmware/src/main.cpp`
> 本轮只写核查报告；没有修改固件，没有烧录，没有连接硬件，也没有宣称实测通过。型号确认与通用兼容性指南属于 P-7/`docs/guide.md` 的范围，本文不重复。

## 0. 结论摘要

1. 官方包中确有 **3 个 4.2 寸三色入口**：`epd4in2bc-demo`、`epd4in2b_V2-demo`、`epd4in2b_V2_old-demo`；三者都是 **400×300**、双平面（黑/白 + 红或黄），但分属两代命令集。
2. 三个三色分支都 **没有声明控制器型号**，也没有写 `GDEY...` 之类的商品型号。整个 `examples` 目录唯一出现的控制器字符串是单色 4.2 分支里的 `//UC8176C`（`src/utility/EPD_4in2.cpp:474`），不能拿来推断三色屏。
3. 官方三色例程的引脚与当前 `BOARD_WAVESHARE_ESP32` 完全一致（SCK 13 / MOSI 14 / CS 15 / RST 26 / DC 27 / BUSY 25）。这部分可以直接复用。
4. 当前固件是 **纯黑白** 路径：`config.h` 默认 `GDEY042T81`/SSD1683，`ui.cpp` 使用 `GxEPD2_BW`、单平面、黑白两色，`main.cpp` 默认局部刷新。它不能直接驱动三色屏；适配至少需要三色驱动类/双平面、彩色绘制、全刷策略，以及按屏型匹配的复位/BUSY/休眠时序。
5. **官方通用例程不能确定用户手中实物型号。** 代码最多在 V2 分支里用 `0x2F` 读回值区分“新/旧”初始化路径，既不等于商品型号，也不能区分 B（红）与 C（黄）；`epd4in2b_V2_old-demo` 本身也仍会自动检测，不能当作“强制旧屏”开关。因此本轮不默认挑分支、不自动轮试、不烧录。

## 1. 路径与版本上下文

以下路径若无特别说明，均相对于：

- `<官方包根>` = `C:\Users\27189\Downloads\E-Paper_ESP32_Driver_Board_Code\E-Paper_ESP32_Driver_Board_Code`
- `<官方示例根>` = `<官方包根>/examples/esp32-waveshare-epd`
- `<项目根>` = `C:\Lanes\.worktrees\P\P-12`

官方包是 Arduino 库布局：`library.properties:1-9` 声明 `waveshare-e-Paper`、`architectures=esp32`；`readme_EN.txt:13-18` 说明例程基于 Arduino，并声称已在 E-Paper ESP32 Driver Board 上验证（这是厂商说明，不是本次实测）。版本记录里与 4.2 三色相关的条目包括 `Version_EN.txt:10`（2020-11-27 新增 4.2inch B V2）、`:31`（2024-04-22 更新 4.2inch e-Paper (B) V2）、`:33`（2024-08-08 更新 4.2B）。

`<官方示例根>/src/EPD.h:43-45` 同时包含 `EPD_4in2bc.h`、`EPD_4in2b_V2.h`、`EPD_4in2b_V2_old.h`，说明这三个三色驱动都在库的公开头文件集合里。

## 2. 4.2 寸分支清单（含黑白分支的排除依据）

| 分支 | Demo 入口/首行标识 | 驱动实现 | 分辨率 | 颜色/平面 | 控制器声明 | 判定 |
|---|---|---|---|---|---|---|
| `epd4in2bc-demo` | `examples/epd4in2bc-demo/epd4in2bc-demo.ino:11`（`EPD_4IN2BC_test Demo`） | `src/utility/EPD_4in2bc.cpp` | `EPD_4IN2BC_WIDTH 400`、`HEIGHT 300`（`EPD_4in2bc.h:90-91`） | `EPD_4IN2BC_Display(blackimage, ryimage)`（`EPD_4in2bc.h:95`）；0x10/0x13 两个平面 | 无 | **三色 B/C 旧命令集** |
| `epd4in2b_V2-demo` | `examples/epd4in2b_V2-demo/epd4in2b_V2-demo.ino:11`（`EPD_4IN2B_V2_test Demo`） | `src/utility/EPD_4in2b_V2.cpp` | `EPD_4IN2B_V2_WIDTH 400`、`HEIGHT 300`（`EPD_4in2b_V2.h:36-37`） | `EPD_4IN2B_V2_Display(blackimage, ryimage)`（`EPD_4in2b_V2.h:41`）；新面板 0x24/0x26，旧面板 0x10/0x13 | 无 | **三色 B V2，运行时新/旧双路径** |
| `epd4in2b_V2_old-demo` | `examples/epd4in2b_V2_old-demo/epd4in2b_V2_old-demo.ino:11`（同上字符串） | `src/utility/EPD_4in2b_V2_old.cpp`（`_1` 后缀 API） | `EPD_4IN2B_V2_WIDTH 400`、`HEIGHT 300`（`EPD_4in2b_V2_old.h:38-39`） | 同上；旧路径发原始 RY，新路径发 `~ryimage` | 无 | **V2 的独立副本**；仍会自动检测，不是强制旧屏 |
| `epd4in2-demo` | `examples/epd4in2-demo/epd4in2-demo.ino:11`（`EPD_4IN2_test Demo`） | `src/utility/EPD_4in2.cpp` | `EPD_4IN2_WIDTH 400`、`HEIGHT 300`（`EPD_4in2.h:118-119`） | `EPD_4IN2_Display(UBYTE *Image)` 单平面（`EPD_4in2.h:124`） | `//UC8176C`（`EPD_4in2.cpp:474`），仅此分支 | **黑白，不是三色** |
| `epd4in2_V2-demo` | `examples/epd4in2_V2-demo/epd4in2_V2-demo.ino:11`（`EPD_4IN2_V2_test Demo`） | `src/utility/EPD_4in2_V2.cpp` | `EPD_4IN2_V2_WIDTH 400`、`HEIGHT 300`（`EPD_4in2_V2.h:37-38`） | `EPD_4IN2_V2_Display(UBYTE *Image)` 单平面（`EPD_4IN2_V2.h:47`） | 无 | **黑白，不是三色** |

结论的排除依据不是目录名，而是函数签名：三色分支的 `Display` 接收 `blackimage` 和 `ryimage` 两个缓冲区；`epd4in2-demo` 与 `epd4in2_V2-demo` 只接收一个 `Image`，并且 V1 单色分支还带有 `//UC8176C` 注释。不能把单色分支的 UC8176C 结论迁移到三色分支。

## 3. 关键证据

### 3.1 分辨率与缓冲区

三个三色头文件都把宽高定义为 400×300：`EPD_4in2bc.h:90-91`、`EPD_4in2b_V2.h:36-37`、`EPD_4in2b_V2_old.h:38-39`。

Demo 里的 `Imagesize` 公式是 `((WIDTH % 8 == 0) ? WIDTH / 8 : WIDTH / 8 + 1) * HEIGHT`，对 400×300 即 `400/8*300 = 15000` 字节。每个三色 Demo 都申请了两个同样大小的缓冲区：

- `epd4in2bc-demo.ino:21-29`（BlackImage 与 RYImage）
- `epd4in2b_V2-demo.ino:21-29`
- `epd4in2b_V2_old-demo.ino:21-29`

图像数组本身也可以交叉验证：`epd4in2b_V2-demo/ImageData.c:34` 的 `gImage_4in2bc_b[]` 与 `gImage_4in2bc_ry[]` 各含 15000 个 payload 字节；数组声明行末尾的 `/* 0X00,0X01,0X90,0X01,0X2C,0X01, */` 只是 400/300 的十六进制注释，不属于数据。三个三色 Demo 的 `ImageData.c` 中两个数组均为 15000 payload 字节（本次用正则去注释后逐字节统计）。

对当前固件的含义：三色需要两块 15000 字节平面（黑/白 + 红/黄），即约 30 KB 帧缓冲；当前黑白驱动只需一块同等大小的缓冲。具体能否容纳还要看 JSON/String/栈的余量，本文不做堆占用实测。

### 3.2 控制器证据：三个三色分支都没有声明

在 `<官方示例根>/src/utility/EPD_4in2*.cpp`、`EPD_4in2*.h`、三个 `epd4in2*` Demo 的 `.ino`、`readme_*.txt` 中检索 `UC8176|UC8151|SSD168|SSD16|IL0398|IL0373|GDEY|GDEW|GDEH|controller`，唯一命中是：

- `src/utility/EPD_4in2.cpp:474`：`//UC8176C`

它位于 `EPD_4IN2_Init_Fast()` 上方，属于 **单色 4.2 V1** 的驱动文件；三个三色文件里没有控制器型号、没有商品型号、也没有 `GDEY...` 标识。

`EPD_4in2b_V2.cpp:191-198` 的 `0x2F` 读回、`:84` 的 `0x71` 状态轮询、以及 OTP LUT（如 `EPD_4in2bc.cpp:165-166` 的 `0x00/0x0F` “LUT from OTP”）只能证明它是一类带 OTP 波形、支持 SPI 命令集的墨水屏控制器，**不能据此命名具体 IC**。因此本文对控制器型号的结论是“未声明”，不做猜测。

### 3.3 SPI 引脚与读写方式

`src/DEV_Config.h:47-52` 定义：

| 信号 | GPIO |
|---|---|
| SCK | 13 |
| MOSI | 14 |
| CS | 15 |
| RST | 26 |
| DC | 27 |
| BUSY | 25 |

`src/DEV_Config.cpp:32-44` 初始化上述引脚；`:80-98` 用软件翻转 SCK/MOSI 实现 `DEV_SPI_WriteByte()`；`:100-117` 的 `DEV_SPI_ReadByte()` 会把 **MOSI 引脚切换为输入** 再逐位读取，代码中没有独立的 MISO 引脚定义。也就是说，官方 V2 的 `0x2F` 探测是在 MOSI 引脚上反向读取，而不是常规的硬件 SPI MISO。

这与当前固件的关系：

- `<项目根>/firmware/include/config.h:19-26` 的 `BOARD_WAVESHARE_ESP32` 引脚与上表逐项一致；`firmware/platformio.ini:24-25` 也注明这组固定引脚。引脚层面可以直接复用。
- `<项目根>/firmware/include/config.h:53` 定义 `EPD_MISO -1`，注释为“e-paper is write-only”；`firmware/src/ui.cpp:233-234` 用 `SPI.begin(EPD_SCK, EPD_MISO, EPD_MOSI, EPD_CS)` 走硬件 SPI。当前代码路径不会执行官方的 `0x2F` 读回，也没有可用的读回线。

### 3.4 复位与 BUSY

| 分支 | 复位低电平 | BUSY 等待方式 | 说明 |
|---|---|---|---|
| `EPD_4in2bc` | 高 200 ms → 低 **200 ms** → 高 200 ms（`EPD_4in2bc.cpp:91-99`） | `while (Read == 0) delay(100)`，**0 = busy，1 = idle**（`EPD_4in2bc.cpp:131-138`） | 旧命令集，复位脉宽明显长于 V2 |
| `EPD_4IN2B_V2` 新面板路径 | 高 200 ms → 低 **2 ms** → 高 200 ms（`EPD_4in2b_V2.cpp:40-48`） | `while (Read == 1) delay(10)`，**1 = busy，0 = idle**（`EPD_4in2b_V2.cpp:91-98`） | 不发送 0x71，直接读 BUSY 引脚 |
| `EPD_4IN2B_V2` 旧面板路径 | 同上（2 ms） | 先发 `0x71`，再 `while (!Read) delay(20)`，**0 = busy，1 = idle**（`EPD_4in2b_V2.cpp:80-89`） | 与新面板路径极性相反 |
| 自动检测/分派 | 复位后发 `0x2F`，延时 50 ms，读回 `i`；`i == 0x01` 走新路径，否则走旧路径（`EPD_4in2b_V2.cpp:185-209`，判断在 `:198-208`） | `flag` 决定后续 `ReadBusy/Clear/Display/Sleep` 走哪套（`:100-106`、`:269-275`、`:332-338`、`:359-365`） | 这是“新/旧面板”分支，不是型号识别 |

`EPD_4in2b_V2_old.cpp` 是同一套逻辑的独立副本，复位/BUSY 行号分别为 `:39-47`、`:79-105`、`:184-207`。因此“old-demo 会强制旧面板”这个理解不成立：它也会先做 `0x2F` 自动检测（`EPD_4in2b_V2_old.cpp:184-207`），只是公开函数加了 `_1` 后缀。

对当前固件的含义：`config.h:57-59` 只有一个 `EPD_RESET_MS`，默认 2 ms；这能匹配 V2，但不匹配 `EPD_4in2bc` 的 200 ms。BUSY 极性也不能用同一个常量覆盖新/旧面板路径；当前 `ui.cpp:236-237` 把 BUSY 处理交给 GxEPD2 的 busy callback，接入三色驱动时必须确认回调所依赖的极性。

### 3.5 色平面与反相

| 分支 | 黑/白平面命令 | 红/黄平面命令 | RY 数据是否反相 | 清屏值 |
|---|---|---|---|---|
| `EPD_4in2bc` | `0x10`（`EPD_4in2bc.cpp:206`） | `0x13`（`:213`） | 否，直接发 `ryimage`（`:216`） | 0x10 全 `0xFF`、0x13 全 `0xFF`（`:179-191`） |
| `EPD_4IN2B_V2` 新路径 | `0x24`（`EPD_4in2b_V2.cpp:312`） | `0x26`（`:319`） | 是，`~ryimage`（`:322`） | 0x24 全 `0xFF`、0x26 全 `0x00`（`:249-261`） |
| `EPD_4IN2B_V2` 旧路径 | `0x10`（`EPD_4in2b_V2.cpp:287`） | `0x13`（`:294`） | 是，`~ryimage`（`:297`） | 0x10 全 `0xFF`、0x13 全 `0x00`（`:223-235`） |
| `EPD_4in2b_V2_old` 旧路径 | `0x10`（`EPD_4in2b_V2_old.cpp:285`） | `0x13`（`:292`） | 否，直接发 `ryimage`（`:295`） | 0x10 全 `0xFF`、0x13 全 `0xFF`（`:221-233`） |
| `EPD_4in2b_V2_old` 新路径 | `0x24`（`EPD_4in2b_V2_old.cpp:310`） | `0x26`（`:317`） | 是，`~ryimage`（`:320`） | 0x24 全 `0xFF`、0x26 全 `0x00`（`:247-259`） |

这里有一个必须注意的差异：**两份 V2 驱动副本对旧面板路径的 RY 处理不一致**——`EPD_4in2b_V2.cpp:297` 发 `~ryimage`，`EPD_4in2b_V2_old.cpp:295` 发原始 `ryimage`；对应的清屏值也不一致（前者 0x13 发 `0x00`，后者发 `0xFF`）。本文只记录代码事实，不判断哪份“正确”；接入时必须选一份并用实际屏验证，不能凭目录名猜。

另外，代码中的缓冲区叫 `RYImage`，Demo 注释写的是 `// Red or Yellow`（例如 `epd4in2b_V2-demo.ino:20`），说明同一套三色分支同时覆盖 B（红）和 C（黄），代码里没有区分这两者的逻辑。

### 3.6 刷新与休眠

| 分支 | 全屏刷新触发 | 休眠序列 |
|---|---|---|
| `EPD_4in2bc` | `0x12`，延时 100 ms，等 BUSY（`EPD_4in2bc.cpp:144-149`） | `0x02`（POWER_OFF）→ 等 BUSY → `0x07` + `0xA5`（`:227-232`） |
| `EPD_4IN2B_V2` 新路径 | `0x22` + `0xF7`，再 `0x20`，等 BUSY（`EPD_4in2b_V2.cpp:326-329`） | `0x10` + `0x03`（`:353-357`） |
| `EPD_4IN2B_V2` 旧路径 | `0x12`，延时 100 ms，等 BUSY（`EPD_4in2b_V2.cpp:301-303`） | `0x50` + `0xF7` → `0x02` → 等 BUSY → `0x07` + `0xA5`（`:344-352`） |
| `EPD_4in2b_V2_old` | 与新/旧路径相同（`EPD_4in2b_V2_old.cpp:299-301`、`:324-327`） | 同在 `:342-357` |

三个三色 Demo 的 `setup()` 都只做 **整屏** 初始化和整屏刷新，没有局部窗口（文件头注释里只列出被移除的 `0x90/0x91/0x92` 宏名，代码中没有实际 partial window 调用），也没有“快速刷新”入口。这里的“全刷”是代码层面的事实，不代表该面板绝对不能局部刷新；但至少官方这三份三色例程没有实现，当前固件的局部刷新路径不能直接套用。

Demo 的调用顺序也一致：`Init()` → `Clear()` → `Display()` → 绘图 → `Display()` → `Clear()` → `Sleep()`，见 `epd4in2b_V2-demo.ino:15-16,42,77,82,85`、`epd4in2bc-demo.ino:15-16,42,77,82,85`、`epd4in2b_V2_old-demo.ino:15-16,42,77,82,85`（`_old` 版调用的是 `_1` 后缀）。

## 4. 对照当前固件

### 4.1 现状

- **选屏**：`firmware/include/config.h:7` 默认 `PANEL_GDEY042T81`，注释为 4.2" 400×300 B/W（Waveshare 4.2" V2，SSD1683）；`:8-9` 另两个也是 B/W；`:11-13` 在编译期选择。当前没有任何三色宏。
- **驱动**：`firmware/src/ui.cpp:3` 只包含 `GxEPD2_BW.h`；`:29` 实例化 `GxEPD2_BW<EPD_DRIVER, EPD_DRIVER::HEIGHT>`；`:12-26` 的面板映射全是单色类。
- **绘制**：`ui.cpp:74-78` 的 `text()` 只在 `GxEPD_BLACK` / `GxEPD_WHITE` 之间切换；`:133-146` 的页眉/反色徽章也只使用黑白；`:257` 每次 `fillScreen(GxEPD_WHITE)` 后绘制。没有红/黄前景色，也没有第二个平面。
- **刷新**：`firmware/src/main.cpp:185-211` 的 `refreshIfNeeded()` 默认走局部刷新；`:193` 只在强制全刷、首次仪表盘、达到 `FULL_REFRESH_EVERY` 或 `FULL_REFRESH_MS` 时才 `full=true`；`:201` 调 `ui::render(snap, full)`。`config.h:67-69` 是 5 s 最小间隔、20 次局部刷新、30 min 全刷。
- **渲染窗口**：`ui.cpp:249-265` 在 `full=false` 时 `setPartialWindow(0,0,w,h)`，即“整屏大小的局部刷新”；`full=true` 时 `setFullWindow()`；两种情况最后都 `display.powerOff()`（`:264`）。
- **数据模型**：`firmware/src/model.h:20-39` 的 `ViewState`/`Stats` 只有文本、百分比和在线状态，没有颜色字段。

### 4.2 差距表

| 维度 | 官方 4.2 三色 | 当前固件 | 差距/适配方向 |
|---|---|---|---|
| 面板与驱动 | 未声明型号/控制器；`EPD_4in2bc`、`EPD_4in2b_V2` 两代命令集 | `GDEY042T81`/SSD1683 单色，`GxEPD2_BW` | 需要三色驱动类或按官方序列实现的驱动；不能沿用 `GxEPD2_BW` |
| 分辨率 | 400×300 | 400×300（`config.h:7`） | 布局/字号可复用 |
| 引脚 | 13/14/15/26/27/25（`DEV_Config.h:47-52`） | 完全一致（`config.h:19-26`） | 可直接复用 |
| 读回线 | `0x2F` 通过 MOSI 反向读取（`DEV_Config.cpp:100-117`、`EPD_4in2b_V2.cpp:191-198`） | `EPD_MISO -1`（`config.h:53`），硬件 SPI（`ui.cpp:233-234`） | 自动检测无法直接移植；要么提供可读数据线，要么跳过自动检测、先确认型号 |
| 复位 | 旧 B/C 200 ms，V2 2 ms | 单一 `EPD_RESET_MS` 默认 2 ms（`config.h:57-59`） | 需要按屏型配置，不能一个常量覆盖 |
| BUSY | 新面板 1=busy，旧面板 0=busy（`EPD_4in2b_V2.cpp:80-98`） | 由 GxEPD2 busy callback 处理（`ui.cpp:236-237`） | 接入三色驱动时必须匹配所选路径的极性 |
| 色平面 | 黑/白 + RY 两个 15000 字节平面 | 单平面、黑白两色（`ui.cpp:29,74-78,257`） | 需要第二平面、红/黄绘制 API、彩色高亮 |
| 刷新 | 只有整屏刷新（0x12 或 0x22/0x20） | 默认局部刷新，周期性全刷（`main.cpp:193,201`） | 三色路径应强制整屏刷新；刷新节流和残影策略要重估 |
| 休眠 | 旧 B/C/旧 V2：0x02+0x07 0xA5（旧 V2 先发 0x50 0xF7）；新 V2：0x10 0x03 | 每次 render 后 `display.powerOff()`（`ui.cpp:264`） | 需要按所选面板确认 `powerOff` 是否等价，不能默认沿用 |
| 数据/UI | 双平面 | 无颜色字段（`model.h:20-39`） | 颜色可由在线/离线、阈值等本地派生，协议 v1 不必改也能先做 |

### 4.3 可复用点

1. **引脚映射**：`config.h:19-26` 与官方 `DEV_Config.h:47-52` 完全一致，`waveshare_esp32` 环境不用改线。
2. **400×300 布局**：`ui.cpp:54-58` 按宽度选择 `THEME_MEDIUM`（宽度 ≥360），4.2 寸正好落在该档；现有仪表盘排版可继续用。
3. **串口协议/离线逻辑**：`main.cpp:110-148`、`:185-211` 与面板无关；三色化不需要改协议。
4. **非阻塞 BUSY 回调**：`ui.cpp:224-243` 在等 BUSY 时继续 `pollSerial()`，比官方 Demo 的阻塞 `while` 更适合当前“串口不能停”的需求；接三色驱动时应保留这个设计。
5. **刷新策略骨架**：`main.cpp:185-211` 的最小间隔、全刷计数、内容签名可以复用；但三色路径要把 `full` 恒置为真，或至少禁用 partial window。
6. **官方初始化/刷新/休眠序列**：可作为自写三色驱动的参考，尤其是新/旧 V2 两套 `0x22/0x20` 与 `0x12` 的差异；不建议把整份第三方源码搬进仓库。

### 4.4 适配所需修改（本轮不做）

1. **选屏层**：在 `config.h` 增加“三色 + 已确认型号”的编译期选项；默认仍是当前黑白 `GDEY042T81`，不要在型号不明时改默认值。
2. **驱动层**：用支持三色的驱动类（例如 GxEPD2 的 3C 家族，具体类要等型号/控制器确认）或按官方命令集实现的最小驱动替换 `GxEPD2_BW`；需要两个 15000 字节平面。
3. **绘制层**：在 `ui.cpp` 的 `text()`/`barRow()`/页眉等位置增加红/黄前景色；`fillScreen` 和清屏要同时处理两个平面；`display.width()/height()` 仍可复用。
4. **刷新层**：三色路径禁用 `setPartialWindow`，每次更新走全屏；重新评估 `MIN_REFRESH_MS`、`FULL_REFRESH_EVERY`、`FULL_REFRESH_MS`，避免把黑白屏的局部刷新节奏直接套到三色屏。
5. **时序层**：把复位脉宽、BUSY 极性、休眠序列做成按面板/分支选择的常量；不能靠一个 `EPD_RESET_MS` 覆盖旧 B/C 的 200 ms 和 V2 的 2 ms。
6. **自动检测层**：当前 `EPD_MISO -1` 的硬件 SPI 路径读不到 `0x2F` 的返回。若坚持复用官方新/旧自动分支，需要硬件上提供可读回的数据线并改 SPI 初始化；否则只能先由标签/订单确认型号，再选一条固定路径。
7. **内存层**：新增第二平面约 +15 KB（相对当前单平面）；还要叠加 JSON 文档、String、栈。需要在上板时看 Free Heap/最大连续块，本文未做运行时测量。

## 5. 这些例程能否确定用户手中实物型号？

**不能。** 依据如下：

1. 三个三色分支都没有商品型号或控制器型号字符串；唯一命名的控制器 `UC8176C` 在单色 `EPD_4in2.cpp:474`，不能外推。
2. 所有三色分支都是 400×300、同一组引脚、同一套 B/C 命名；代码没有“这是 GDEY042Z98 还是别的型号”的判断。
3. `0x2F` 自动检测（`EPD_4in2b_V2.cpp:191-198`）只在“新/旧初始化路径”之间二选一；它不返回商品型号，也不能区分 B（红）和 C（黄）。而且 `epd4in2b_V2_old-demo` 也会执行同样的自动检测（`EPD_4in2b_V2_old.cpp:184-207`），目录名不能当作型号线索。
4. 两份 V2 副本在旧路径的 RY 反相/清屏值上互相不一致（见 3.5），说明连“旧面板该发什么”都不能只靠代码推断，必须由实物验证。

因此：用户只知道“4.2 寸三色”时，正确做法是看屏幕背面/FPC/包装上的丝印或订单型号，而不是让代码自动轮试。型号识别流程已在 `docs/guide.md:156-196`（P-7 的指南）里，本文不重复。

## 6. 官方例程验证入口（按步骤，但不默认挑选、不自动轮试）

> 本轮不烧录。下面把“现在可做的只读步骤”和“以后硬件验证的前置条件”分开。

### 6.1 现在可做的只读步骤

1. 按 `readme_EN.txt:16-18` 了解官方安装方式：把整个 `esp32-waveshare-epd` 放到 Arduino 的 `hardware/espressif/esp32/libraries` 下，或用 Arduino IDE 的库方式引入；本项目是 PlatformIO，不能直接把 `.ino` 当 PlatformIO 源文件编译。
2. 只读打开三个入口，确认首行打印和调用序列：
   - `examples/epd4in2bc-demo/epd4in2bc-demo.ino:11-16`
   - `examples/epd4in2b_V2-demo/epd4in2b_V2-demo.ino:11-16`
   - `examples/epd4in2b_V2_old-demo/epd4in2b_V2_old-demo.ino:11-16`
3. 对照 `src/utility/EPD_4in2bc.h:90-95`、`EPD_4in2b_V2.h:36-41`、`EPD_4in2b_V2_old.h:38-44`，确认分辨率与双平面签名；不要把 `epd4in2-demo`/`epd4in2_V2-demo` 当三色例程。
4. 阅读 `src/DEV_Config.cpp:100-117`，确认 `0x2F` 读回依赖 MOSI 反向读取；这与当前 `EPD_MISO -1` 的硬件 SPI 路径不同。

### 6.2 硬件验证入口（仅在型号已确认且用户同意烧录后）

先看标签，再选入口；**没有标签就停在这里，不要三选一轮试**：

| 标签/订单能确认的信息 | 才可考虑的入口 | 备注 |
|---|---|---|
| `4.2inch e-Paper (B)` 或 `(C)`，非 V2 | `epd4in2bc-demo` | 候选映射，不是型号判定；旧命令集；复位 200 ms；0x10/0x13 |
| `4.2inch e-Paper (B) V2` | `epd4in2b_V2-demo` | 运行时再分新/旧；需要 `0x2F` 读回能力 |
| 只写“4.2 寸三色”，没有 B/C、没有 V2 | **不选** | 先查丝印/订单；不要用 `epd4in2b_V2_old-demo` 猜“旧屏” |

操作步骤（未来执行时）：

1. 按官方 readme 安装库，Arduino IDE 选择 ESP32 开发板（与 E-Paper ESP32 Driver Board 对应）和串口。
2. 只打开上表对应 **一个** Demo；先编译，确认工具链通过。
3. 烧录后打开 115200 串口，记录首行（如 `EPD_4IN2BC_test Demo` 或 `EPD_4IN2B_V2_test Demo`）。
4. 观察 `Init/Clear`、示例图、绘图、再次 `Display`、`Clear`、`Sleep` 各阶段；重点记录：颜色是否正确、BUSY 是否释放、休眠后是否能重新初始化。
5. 若显示异常，停止并记录现象/照片/串口，不要自动改烧另一个分支；把结果交回再决定。
6. 只有拿到串口日志和实物照片，才可写“该分支在实物上验证通过”；本次没有做这些，不能宣称实测通过。

`epd4in2b_V2_old-demo` 不适合作为“旧屏专用入口”：它同样会自动检测（`EPD_4in2b_V2_old.cpp:184-207`），且与 `epd4in2b_V2-demo` 在旧路径的 RY 处理上不一致（3.5 节）。把它当成型号选择器只会增加变量。

## 7. 静态验证记录（与编译/硬件验证的区别）

本次做的是静态核查，**没有** 执行 Arduino/PlatformIO 编译，**没有** 连接开发板，**没有** 烧录；核查期间也没有写入下载目录。具体检查：

1. **行号与文件存在性**：逐文件读取上述 `.h/.cpp/.ino`，确认引用的行号与内容一致；另对 26 个关键行（分辨率宏、`0x2F` 判断、BUSY 极性、RY 反相、引脚、固件现状）做内容断言，全部通过。三个 Demo 各 96 行，`EPD_4in2bc.cpp` 233 行、`EPD_4in2b_V2.cpp` 365 行、`EPD_4in2b_V2_old.cpp` 363 行。
2. **符号闭环**：用正则提取三个 Demo 中所有 `EPD_4IN2BC_*` / `EPD_4IN2B_V2_*` 调用，并与三个驱动文件的函数定义对照：
   - `epd4in2bc-demo` 的 `Init/Clear/Display/Sleep` 均定义在 `EPD_4in2bc.cpp`；
   - `epd4in2b_V2-demo` 的四个调用均定义在 `EPD_4in2b_V2.cpp`；
   - `epd4in2b_V2_old-demo` 的四个 `_1` 调用均定义在 `EPD_4in2b_V2_old.cpp`。
   没有发现 Demo 调用了不存在的符号。
3. **图像平面大小**：对三个三色 Demo 的 `ImageData.c` 去注释后统计 `0x..` 字节，`gImage_4in2bc_b` 与 `gImage_4in2bc_ry` 均为 **15000** payload 字节；与 `400/8*300` 一致。若把数组声明行末尾的 6 字节分辨率注释也算进去会得到 15006，已排除该注释。
4. **控制器检索**：上述检索只命中 `EPD_4in2.cpp:474` 的 `//UC8176C`；三色文件无命中。这是“未声明”的负证据，不是控制器结论。
5. **引脚对照**：`DEV_Config.h:47-52` 与 `config.h:19-26` 逐项相同；`platformio.ini:24-25` 的注释也一致。
6. **文档变更检查**：用脚本检查本文件的尾随空白/换行，结果为无尾随空白、LF、末尾有换行；`git status --short` 显示只新增 `docs/local-demo-review.md`，固件与现有指南未改。

这些检查能证明“代码里写了什么、引用是否对得上”，不能证明“编译能过”或“实物能显示”。编译与硬件验证需要另做，且不能在型号不明时自动轮试。

## 8. 遗留与边界

- 用户手中实物的商品型号、控制器型号、B/C 颜色、V2/非 V2 批次仍未知；本文不能也不应替用户选定分支。
- 官方两份 V2 副本在旧路径的 RY 反相/清屏值上不一致，哪份适用于实物需要硬件验证；本文只记录差异。
- `0x2F` 自动检测在当前 `EPD_MISO -1` 的硬件 SPI 路径下不可用；若后续要复用，需要硬件/驱动层改造，不能只改一个宏。
- 本轮没有改固件，没有新增第三方源码，没有重复 `docs/guide.md` 的接线/型号指南；P-7 继续负责通用兼容性与操作指南。
- 下一步需要用户提供屏幕背面/FPC/包装的型号照片或订单名；确认后才谈“选哪个官方入口”和“是否烧录验证”。
