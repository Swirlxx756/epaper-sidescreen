# ESP32 墨水屏副屏固件

ESP32 墨水屏副屏的固件，用 PlatformIO（Arduino 框架）构建。ESP32 通过 USB 串口一行一行接收 JSON（协议 v1），在墨水屏上显示 token 用量和系统监控。

第一次使用请先看 [`docs/guide.md`](../docs/guide.md)（从接线到运行的完整步骤）。本文是固件的参考手册：改屏幕型号、引脚、协议、三色屏参数时查它。

```
firmware/
├── platformio.ini      四个 env：waveshare_esp32 / waveshare_esp32_42tri / waveshare_esp32_42tri_calib（诊断用）/ esp32s3
├── include/config.h    选屏幕型号、引脚、刷新参数   ← 一般只改这里
├── VENDOR_SOURCES.md   三色驱动的厂商来源和逐项依据
├── src/
│   ├── main.cpp        串口协议 + 刷新调度
│   ├── refresh_policy.h  何时刷新、全刷/局刷（纯逻辑，可在电脑上测试）
│   ├── ui.cpp / ui.h   屏幕驱动初始化 + 布局绘制
│   ├── epd_tri.*       4.2 寸三色屏驱动（厂商时序，无 Arduino 依赖）
│   ├── tri_planes.h    三色双平面帧缓冲
│   └── model.h         显示数据结构
└── test/native/        三色驱动/刷新策略的电脑端测试（模拟屏幕，不需要硬件）
```

## 1. 准备环境

1. 在 VS Code 里安装 **PlatformIO IDE** 扩展。
2. 用 VS Code 打开 `firmware/` 文件夹（不是仓库根目录）。第一次打开会自动下载工具链和库，要等几分钟。
3. 也可以直接用命令行的 `pio`（PlatformIO Core）。下面的命令都在 `firmware/` 目录下执行。

## 2. 选择板子（env）

env 是 `platformio.ini` 里的一套构建配置，每种板子一个。

| env | 板子 | 屏幕连接方式 |
|---|---|---|
| `waveshare_esp32`（默认） | 微雪 e-Paper ESP32 Driver Board | 屏幕排线插到板载 FPC 座，不需要接线 |
| `waveshare_esp32_42tri` | 同上，接 **4.2 寸 400×300 三色屏**（黑/白 + 红或黄）。**正式三色版**，固件 1.1.0，参数按 P-24 实屏校准固定；**正式仪表盘实屏待验证** | 同上，详见第 9 节 |
| `waveshare_esp32_42tri_calib` | 同上，**只用于诊断**：开机显示三色校准图 | 同上，见 9.5a |
| `esp32s3` | 通用 ESP32-S3 DevKitC | 用杜邦线接屏幕转接板，见下表 |

## 3. 切换屏幕型号

打开 `include/config.h`，把 `EPD_PANEL` 改成你的屏：

```c
#define EPD_PANEL PANEL_GDEY042T81   // 默认
```

| 宏 | 屏幕 | 分辨率 | 对应微雪型号 |
|---|---|---|---|
| `PANEL_GDEY042T81` | 4.2 寸黑白（默认） | 400x300 | 4.2inch e-Paper (V2) |
| `PANEL_GDEY029T94` | 2.9 寸黑白 | 296x128（横屏） | 2.9inch e-Paper (V2) |
| `PANEL_GDEY075T7`  | 7.5 寸黑白 | 800x480 | 7.5inch e-Paper (V2) |
| `PANEL_WS42_TRI`（4） | 4.2 寸三色 | 400x300 | 4.2inch e-Paper (B)/(C)，V2 或 V1；用 `waveshare_esp32_42tri`，见第 9 节 |

型号看屏幕背面或排线上的丝印。布局会按分辨率自动选字号和间距。

不改文件也可以临时指定型号：`PLATFORMIO_BUILD_FLAGS="-DEPD_PANEL=2" pio run -e esp32s3`（1 = 4.2 寸，2 = 2.9 寸，3 = 7.5 寸）。PowerShell 写法：`$env:PLATFORMIO_BUILD_FLAGS='-DEPD_PANEL=2'; pio run -e esp32s3`。

> 屏幕刷不出来或只闪一下：把 `config.h` 里的 `EPD_RESET_MS` 从 2 改成 10 再试。微雪驱动板和 HAT 用 2，裸屏有时要 10。

## 4. 引脚

### 微雪 ESP32 驱动板（`waveshare_esp32`）

引脚是驱动板上固定的，不用接线，也不要改：

| 屏幕信号 | GPIO |
|---|---|
| SCK / CLK | 13 |
| DIN / MOSI | 14 |
| CS | 15 |
| DC | 27 |
| RST | 26 |
| BUSY | 25 |

### ESP32-S3（`esp32s3`）

用杜邦线连屏幕转接板。默认接法如下；要改就改 `include/config.h` 里 `BOARD_ESP32S3` 那一段：

| 转接板引脚 | ESP32-S3 |
|---|---|
| VCC | 3V3（不要接 5V） |
| GND | GND |
| DIN | GPIO 11 |
| CLK | GPIO 12 |
| CS | GPIO 10 |
| DC | GPIO 9 |
| RST | GPIO 8 |
| BUSY | GPIO 7 |

转接板上有 PWR 引脚时，也接 3V3。S3 固件用芯片原生 USB（已开 `ARDUINO_USB_CDC_ON_BOOT=1`），USB 线要插板上标 **USB** 的口，不要插标 **UART/COM** 的口。

## 5. 编译与烧录

```bash
# 编译
pio run -e waveshare_esp32
pio run -e waveshare_esp32_42tri   # 4.2 寸三色
pio run -e esp32s3

# 烧录（自动找串口；指定串口加 --upload-port COM5）
pio run -e waveshare_esp32 -t upload
pio run -e esp32s3 -t upload

# 打开串口监视器（115200）
pio device monitor -e waveshare_esp32
```

VS Code 里：先在底部状态栏选 env，再点 ✓ 编译、→ 烧录、🔌 串口监视器。

烧录失败时手动进入下载模式：按住 **BOOT**，按一下 **RST**（微雪板叫 **EN**），松开 RST，再松开 BOOT，然后重新烧录。烧完按一次 RST / EN。更多排错见 [`docs/guide.md`](../docs/guide.md) 5.4。

## 6. 串口协议 v1（简要）

- 串口参数为 115200 8N1，UTF-8 编码。每条消息是一行 JSON，以 `\n` 结尾，单行最多 1024 字节，超长的行会被丢弃并回复 `ERR too_long`。
- 上电后打印 `READY epaper-sidescreen v1 <panel> <宽>x<高>`，例如 `READY epaper-sidescreen v1 GDEY042T81 400x300`。
  - 注意：S3 走原生 USB，电脑打开串口时板子不会复位，所以可能收不到 READY。电脑端应该发一条 `ping`，以收到 `OK` 作为连接成功的判断。
- 每条合法消息回复 `OK`。出错时回复 `ERR <原因>`，原因有：`bad_json <ArduinoJson 错误码>`、`not_object`、`bad_version`、`missing_type`、`unknown_type`、`too_long`。电脑端应忽略其他非 OK/ERR 的行。
- 消息类型：
  - `{"v":1,"type":"stats", ...}`：仪表盘数据，字段见下面的例子。每条 stats 都是一份完整快照，缺失或为 null 的字段显示 `--`；`gpu` 和 `gpu_temp` 都没有时，GPU 两行会隐藏。
  - `{"v":1,"type":"ping"}`：心跳，用于保持在线状态。
  - `{"v":1,"type":"full_refresh"}`：下一次刷新强制全刷。

```json
{"v":1,"type":"stats","time":"10-28 14:05","cpu":23,"mem":61,"disk":72,
 "net_up":"120K","net_down":"3.4M","gpu":15,"gpu_temp":52,
 "tok":{"block_tokens":"145.9M","block_cost":40.69,"burn_tpm":"3.3K","remain_min":135,
        "today_tokens":"210M","today_cost":58.2}}
```

固件对字段格式比较宽容：
- 文本字段可以传字符串，也可以传数字。数字会自动缩写，例如 145900000 显示为 `145.9M`。
- 费用传数字时显示成 `$40.69`。
- `remain_min` 传数字时显示成 `2h15m`。
- `gpu_temp` 传数字时显示成 `52°C`。
- 百分比可以是整数、小数或数字字符串，会取整并限制在 0–100。

不接电脑端程序也能手动测试：在串口监视器里粘贴上面那行 JSON（必须是单行），回车后应看到 `OK`，几秒后屏幕刷新。

## 7. 显示与刷新策略

- **开机画面**：显示 "Waiting for host..."、串口参数、屏幕型号和分辨率，收到第一条 stats 后切换到仪表盘。
- **仪表盘**：
  - 顶部黑条：左边是时间（电脑端发来的 `time`），右边是 `ONLINE`，离线时变成反色的 `OFFLINE`。
  - 左块 **CLAUDE TOKENS**：5h block 的费用、tokens（大号数字）、Burn /min、Block left、Today、Today cost。
  - 右块 **SYSTEM**：CPU、MEM、DISK 条形图，Net up 和 Net down，GPU 条形图和 GPU temp（没有 GPU 数据时隐藏）。
- **刷新**：
  - 只有显示内容变化时才刷新。默认用局部刷新，每 20 次局部刷新或每 30 分钟做一次全刷，以清除残影。
  - 两次刷新至少间隔 5 秒。
  - 收到 `full_refresh` 或从开机画面切到仪表盘时，做一次全刷。
- **离线**：60 秒内没有收到任何合法消息（包括 ping）时显示 `OFFLINE`，其余数据保留最后一次的值。
- **串口不阻塞**：
  - 串口接收缓冲区为 4 KB，墨水屏刷新时收到的数据先存在缓冲区里。
  - 等待屏幕 BUSY 的过程中，固件会通过 GxEPD2 的 busy 回调继续读取串口并回复 OK。
  - 刷新期间收到的新数据，在下一轮刷新时只显示最新的一条。

上面这些参数都可以在 `config.h` 的「Behaviour」一节修改。三色屏的刷新规则不同，见第 9 节。

## 8. 字体

标签都是英文，只用 U8g2 自带的 Helvetica（标签和数值）和 Logisoso（大号数字），没有中文字库。原因：显示内容只有数字和简短英文；`wqy` 中文字库每个字号占 100–200 KB Flash，英文字体每个字号只有几 KB。

以后要中文，可在 `ui.cpp` 的 Theme 里把 `label` 换成 `u8g2_font_wqy12_t_gb2312` 等字体（先确认 Flash 够用）。

## 9. 4.2 寸三色屏（`waveshare_esp32_42tri`）

适用：微雪 e-Paper ESP32 Driver Board + 4.2 寸 400×300 三色屏（黑/白 + 红或黄）。驱动是 `src/epd_tri.cpp`，按微雪官方驱动 `EPD_4in2b_V2` / `EPD_4in2bc` 的命令时序重新实现，逐项依据见 [`VENDOR_SOURCES.md`](VENDOR_SOURCES.md)。串口协议、JSON v1 字段、`OK`/`ERR` 和布局都和黑白版一样。

> **状态（2026-10-28，P-29）**：正式 env 改为 P-24 实屏校准用过的参数（固定 `v2_old`、`EPD_TRI_V2_OLD_RY_INVERT=0`），开机显示正常画面和仪表盘，不显示校准图。编译和电脑端模拟测试通过。**正式仪表盘还没有实屏验证**，由后续硬件任务按 [`docs/tricolor-production-handoff.md`](../docs/tricolor-production-handoff.md) 联调。
>
> 历史：P-20（2026-10-28）用旧默认 `auto_v2`/`ry_invert=1` 实测整屏红色、没有图文；P-24 同日用校准构建（`v2_old`/`ry_invert=0`）实测，用户选 A“黑红黄，显示正常”。这支持假设 H1（旧路径 RY 极性），但只在一块屏、一张校准图上验证过，不算已证实的唯一根因。详见 [`docs/tricolor-red-screen-diagnosis.md`](../docs/tricolor-red-screen-diagnosis.md) 和 [`docs/tricolor-red-screen-retest.md`](../docs/tricolor-red-screen-retest.md)。
>
> `OK` 和 `DIAG ... refresh done` 只说明串口收到、驱动报告刷新完成，不说明屏幕画面正确。型号不明时先看 [`docs/quickstart-42-tricolor.md`](../docs/quickstart-42-tricolor.md)。

### 9.0 正式 env 的参数和优先级

| 宏 | `config.h` 通用默认 | 正式 env `waveshare_esp32_42tri` | 诊断 env `..._calib` |
|---|---|---|---|
| `EPD_TRI_PROFILE` | `0`（`auto_v2`） | `2`（`v2_old`，不做 0x2F 读回） | `2` |
| `EPD_TRI_V2_OLD_RY_INVERT` | `1` | `0`（`0x13` 发原始 ry） | `0` |
| `EPD_TRI_TEST_PATTERN` | `0` | `0`（正常开机画面） | `1`（校准图） |
| 其他（180 s 间隔、超时、24 h 保底等） | 见 9.3 | 用通用默认，未改 | 同左 |

- **为什么改**：P-24 在本项目这块屏上实测，`v2_old` + 原始 ry 显示正确；旧默认 `auto_v2`/invert1 在 P-20 显示整屏红色。正式 env 直接用有实屏依据的这组参数。固定 `v2_old` 也去掉了“读回 `0xFF` 只是兜底”的不确定性，与 P-24 实测的路径完全一致。
- **为什么只改 env，不改 `config.h` 默认**：这只是单块屏的结果。别的三色屏（例如真正的 `v2_new` 屏）可能需要 `auto_v2`，所以通用默认保持不变。
- **优先级**：`platformio.ini` 里 env 的 `-D` 参数 > `config.h` 里的 `#ifndef` 默认值。要改正式 env 的某个值，直接改 env 里那一行，不要再追加同名 `-D`（重复定义只会出编译警告，取值不可靠）。`test/native` 会检查正式 env 每个宏只定义一次。
- **其他 env 不受影响**：`waveshare_esp32`、`esp32s3` 没有任何 `EPD_TRI_*` 参数，仍用 4.2 寸黑白默认屏；诊断 env `waveshare_esp32_42tri_calib` 保持原样。

### 9.1 构建与烧录

```bash
pio run -e waveshare_esp32_42tri               # 编译
pio run -e waveshare_esp32_42tri -t upload     # 烧录
pio device monitor -e waveshare_esp32_42tri    # 串口 115200
```

烧录时用 `--upload-port COMx` 指定唯一的目标端口；端口号每次以 `python host/epaper_host.py --list-ports` 当场列出的为准，不要沿用旧记录里的 COM 号。

上电后先打印 `DIAG epd config ...` 和 `DIAG fw version=1.1.0 test_pattern=0`，然后是 `READY epaper-sidescreen v1 WS42TRI 400x300`（READY 格式没有变）。`test_pattern=0` 表示正式构建，`1` 表示诊断构建。驱动板上的 1 号开关按板卡手册拨到 4.2 (B)/(C) 那一档（手册第 7 页列在 B 档）。注意中英文文档对 A/B 的标注相反，见 `docs/guide.md` 1.3；型号不明时不要盲目切换。

### 9.2 驱动路径（`EPD_TRI_PROFILE`）

| 值 | 名称 | 行为 | 厂商来源 |
|---|---|---|---|
| `0`（`config.h` 默认；正式 env 不用） | `auto_v2` | 复位后发 `0x2F`，把 DIN（GPIO14）切成输入读回 1 字节；`0x01` 走 `v2_new`，其他值走 `v2_old` | `EPD_4in2b_V2` 的 `Init()` |
| `1` | `v2_new` | `0x24`/`0x26` 写两平面，`0x22 F7`+`0x20` 刷新，BUSY 高电平=忙，休眠 `0x10 03` | `*_new` 函数 |
| `2`（正式 env、诊断 env） | `v2_old` | `0x04` 上电，`0x10`/`0x13` 写两平面，`0x12` 刷新，查 BUSY 前先发 `0x71`，低电平=忙，休眠 `0x50 F7`→`0x02`→`0x07 A5` | `*_old` 函数 |
| `3` | `bc_v1` | 4.2 寸 B/C 第一代：`0x06` 升压、`0x04`、`0x10`/`0x13`、`0x12`，复位低电平 200 ms，休眠 `0x02`→`0x07 A5` | `EPD_4in2bc` |

- 自动模式只做厂商自己的“新/旧”二选一，**不能**识别商品型号，**不能**区分红色和黄色，也**不能**识别 `bc_v1`（第一代屏要手动设成 `3`）。
- 固件不会自动换另一套波形重试，也不会根据 `_old` 文件名选择旧路径。
- 自动模式默认连读 3 次（`EPD_TRI_PROBE_READS`），3 次结果必须相同。结果不一致时报故障并停止刷新，这时请手动指定路径。

### 9.3 其他配置（`include/config.h` 第 4 节，或在 env 的 `build_flags` 里加 `-D...`）

| 宏 | 默认 | 说明 |
|---|---|---|
| `EPD_TRI_V2_OLD_RY_INVERT` | `1`（正式 env 为 `0`） | 只影响 `v2_old`。两份厂商 V2 代码的旧路径极性相反（见 VENDOR_SOURCES §3）；红/黄和白底颠倒时设为 `0` |
| `EPD_TRI_RESET_LOW_MS` | `0` | 复位低电平时长；`0` 表示用厂商值（V2 2 ms，B/C V1 200 ms） |
| `EPD_TRI_PROBE_READS` | `3` | 自动模式要求结果一致的读回次数（厂商只读 1 次） |
| `EPD_TRI_BUSY_TIMEOUT_MS` | `5000` | 复位、上电、断电时等待 BUSY 的上限 |
| `EPD_TRI_REFRESH_TIMEOUT_MS` | `45000` | 一次刷新等待 BUSY 的上限（厂商规格约 15 s，取 3 倍） |
| `EPD_TRI_MIN_REFRESH_MS` | `180000` | 上一次刷新**结束**到下一次开始的最小间隔。厂商建议至少 180 s；编译时检查不能小于 60 s |
| `EPD_TRI_MAX_IDLE_MS` | 24 h | 内容一直不变时，也至少隔这么久刷新一次（厂商建议三色屏至少每 24 h 刷新一次） |
| `EPD_TRI_ALERT_PCT` | `90` | CPU/MEM/DISK/GPU 条达到这个百分比时用红/黄色填充 |

正式 env 现在的写法如下。要改某个值（例如换一块需要 `v2_new` 的屏），就地改对应那一行，不要追加第二个同名 `-D`；改了就不再是 P-24 校准过的配置，需要重新实测：

```ini
[env:waveshare_esp32_42tri]
build_flags =
    ${env.build_flags}
    -DBOARD_WAVESHARE_ESP32
    -DEPD_PANEL=4
    -DEPD_TRI_PROFILE=2
    -DEPD_TRI_V2_OLD_RY_INVERT=0
    -DEPD_TRI_TEST_PATTERN=0
```

### 9.4 刷新、复位、BUSY 和休眠

- **只做全屏刷新**，不使用黑白屏的局部刷新。每次刷新的步骤：硬件复位 → 按路径初始化 → 写黑白平面和红/黄平面（各 15000 字节）→ 全刷 → 深度休眠。下一次刷新再从复位开始。
- **节流**：只有内容变化、收到 `full_refresh`、或者超过 24 h 没刷新时才刷新。即便如此，也必须等上一次刷新**结束**满 `EPD_TRI_MIN_REFRESH_MS`（默认 180 s）。`full_refresh` 同样要遵守这个间隔，所以开机画面之后，第一次显示仪表盘最多要等 3 分钟左右。
- **只显示最新数据**：等待期间收到的 stats 会直接覆盖旧数据，下一次刷新只显示最新的一份。
- **串口不中断**：复位延时、写平面（每 50 字节一次）和等待 BUSY 时都会继续读串口并回复 `OK`。`OK` 只表示消息已收到，不表示已经显示到屏幕上。
- **离线判断**和刷新无关：60 秒没收到合法消息就算离线，到下一次刷新时显示红/黄色的 `OFFLINE` 标记。
- **BUSY 和初始化都有超时**。超时或自动读回无法判定时，固件输出故障诊断行，此后不再刷新屏幕，但串口协议照常工作。要重试，请检查接线或修改配置后**重新上电/复位**，固件不会自动反复重试。

### 9.5 串口诊断行

诊断行都以 `DIAG ` 开头，和 `OK`/`ERR`/`READY` 互不干扰（电脑端会忽略不认识的行），已有消息的字段和含义都没有改。

```
DIAG fw version=1.1.0 test_pattern=0
DIAG epd probe cmd=0x2F reads=0x01,0x01,0x01 rule=0x01->v2_new,else->v2_old basis=read_0x01
DIAG epd probe cmd=0x2F reads=0xFF,0xFF,0xFF rule=0x01->v2_new,else->v2_old basis=else_fallback note=0xFF_same_as_undriven_DIN
DIAG epd config profile=auto_v2 path=v2_new ry_invert=1 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000
DIAG epd planes path=v2_new black_cmd=0x24 black_ink_px=21530 ry_cmd=0x26 ry_invert=1 ry_color_px=812 ry_sent_zero_bits=119188 ry_sent_one_bits=812
DIAG epd refresh done path=v2_new busy_ms=15210 total_ms=16480
DIAG epd warn refresh_fast busy_ms=3 (expected ~15000)
DIAG epd fault busy_timeout stage=refresh waited_ms=45000 path=v2_new; refresh stopped until reboot
DIAG epd fault probe_unstable reads=0x01,0xFF,0x01 path=none; refresh stopped until reboot
DIAG display stopped (driver fault, see DIAG epd fault); reboot to retry
```

- `probe` 的 `basis`：`read_0x01` 表示读到 `0x01`，按厂商规则走新路径；`else_fallback` 表示没读到 `0x01`，旧路径只是厂商规则的 else 兜底，**不是型号识别**。`0xFF` 和 DIN 没有被驱动时读到的值相同，所以额外标注 `note=`。
- `planes`：每次刷新前实际送出的位数。`black_ink_px` 是黑平面的 0 位数，`ry_color_px` 是画面要求的红/黄像素数，`ry_sent_zero_bits`/`ry_sent_one_bits` 是红/黄平面实际发出的 0/1 位数（反相后）。它只说明发出了什么，不说明屏幕显示了什么。
- `refresh_fast`：BUSY 很快就释放了，通常说明 BUSY 引脚没有跟着屏幕变化，或者选错了路径。这只是警告，不算故障。
- `busy_timeout` 的 `stage` 可能是 `init`、`swreset`、`power_on`、`refresh`、`power_off`。
- 开机时的 `probe`/`config`/`fw` 行会出现在 `READY` 之前。正式 env 固定路径，所以没有 `probe` 行，`config` 行是 `profile=v2_old path=v2_old ry_invert=0`。
- `fw`：固件版本和是否为诊断构建（`test_pattern=1`）。只有三色构建打印这一行，黑白构建的输出不变。

### 9.5a 诊断构建 `waveshare_esp32_42tri_calib`

这是为“整屏红色、没有图文”准备的单次复测目标，**不是默认配置，不要日常使用**。P-24 已用它完成校准（用户选 A）；日常请烧正式 env `waveshare_esp32_42tri`，驱动参数相同，只是不显示校准图。它固定走 `v2_old`，`0x13` 发原始 `ry`（`EPD_TRI_V2_OLD_RY_INVERT=0`），开机画面换成三条竖色块（黑 | 红/黄 | 白）和黑字标签（`EPD_TRI_TEST_PATTERN=1`，见 `src/tri_calib.h`），仪表盘不变。期望的字节、日志、判读和停止条件见 [`docs/tricolor-red-screen-diagnosis.md`](../docs/tricolor-red-screen-diagnosis.md)。

### 9.6 颜色

- 黑白平面和红/黄平面同时绘制，每个像素只能是白、黑、红/黄三者之一，所以两个平面的背景始终一致。
- 红/黄色用在：离线时的 `OFFLINE` 标记（红/黄底白字）、各区标题下的分隔线、达到 `EPD_TRI_ALERT_PCT` 的条形图、开机画面的标题。其余部分和黑白版一样。
- 没有 GPU 数据时 GPU 行会隐藏；没有 token 数据时显示 `--`，和黑白版相同。

### 9.7 测试

```bash
# 在 firmware/ 下执行，需要电脑上的 g++（例如 MSYS2）
g++ -std=c++17 -Wall -Wextra -Isrc test/native/test_tri.cpp src/epd_tri.cpp -o test_tri && ./test_tri
```

测试用一块模拟屏幕：解码软件 SPI、回应 `0x2F`、驱动 BUSY。这只是软件模拟，**不是实屏证据**。覆盖内容：

- **驱动**：三条路径各自的命令序列、平面寄存器和红/黄极性；指定路径时不读回；读回结果不一致时报故障且不发送数据；BUSY 卡住时在超时内报故障，之后不再尝试；读回 `0xFF` 时日志标为兜底而不是识别。
- **串口不中断**：整个刷新过程中串口服务间隔不超过 1 ms，两次服务之间最多发 51 个 SPI 字节。
- **刷新策略**：三色永远全刷；间隔从刷新结束算起；24 h 保底；故障后停止；黑白版行为不变；模拟 1 小时的数据合并和节流。
- **诊断**：`planes` 行的计数与线上解码出的位数一致；校准图在两种极性下送出的 `0x10`/`0x13` 与手写期望逐字节相符。在“`0x13` 中 0 = 着色”的假设模型下，`ry_invert=1` 会把白底黑字变成整屏着色（只是模型）。
- **开机交接**：用与 `main.cpp` 相同的 `RefreshScheduler`，开机画面刷新期间收到的多条 stats 只保留最后一条；主机随后断开时，开机画面刷新完成满 180 s 就全刷显示这条 stats 并标记 OFFLINE，不会拖到 24 h 保底刷新。
- **正式 env（P-29）**：
  - `test_env_flags` 读 `platformio.ini`：正式 env 是 `PROFILE=2`、`RY_INVERT=0`、`TEST_PATTERN=0`，每个只定义一次，没有改 180 s 间隔；诊断 env 不变；两个黑白 env 没有任何三色参数。所以测试必须在 `firmware/` 下运行。
  - `test_production_dashboard`：用正式 env 的驱动配置连发两帧仪表盘样图（在线、带 OFFLINE 标记）。不发 `0x2F`；`0x10`/`0x13` 与绘制的平面逐字节相同（`0x13` 不取反）；每帧都从复位、上电开始，以休眠结束。在 H1 模型下画面与绘制一致、以白底为主（只是模型）。
  - `test_offline_recovery`：主机停发后，超时满 60 s 后的第一次允许刷新显示 OFFLINE 和停发前最后的值；主机不在期间不再刷新；主机恢复后第一次刷新显示 ONLINE 和最新值；所有间隔从刷新完成算都不少于 180 s。

### 9.8 限制

- 正式 env 的参数只在一块屏、一张校准图上实测过（P-24）。正式仪表盘的图文和颜色、数据更新、断线与恢复、休眠后多次再初始化，都要后续硬件任务实测确认，步骤见 [`docs/tricolor-production-handoff.md`](../docs/tricolor-production-handoff.md)。
- 软件 SPI 每次刷新要传约 30 KB，传输时间预计不到 1 秒（未实测），远小于约 15 秒的刷新时间。
- 帧缓冲是两块 15000 字节的静态内存。
- 只实现了 ESP32 驱动板的 env。S3 理论上可以通过 `-DEPD_PANEL=4` 使用，但没有提供 env，也没有测试过。
