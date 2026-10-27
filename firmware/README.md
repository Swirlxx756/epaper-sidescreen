# ESP32 墨水屏副屏固件

PlatformIO（Arduino 框架）工程。ESP32 通过 USB 串口按行接收 JSON（协议 v1），在墨水屏上显示 Claude token 用量和系统监控。

```
firmware/
├── platformio.ini      两个 env：waveshare_esp32 / esp32s3
├── include/config.h    选屏幕型号、引脚、刷新参数   ← 一般只改这里
└── src/
    ├── main.cpp        串口协议 + 刷新策略
    ├── ui.cpp / ui.h   屏幕驱动初始化 + 布局绘制
    └── model.h         显示数据结构
```

## 1. 准备环境

1. 安装 VS Code，在扩展里搜索安装 **PlatformIO IDE**。
2. 用 VS Code 打开 `firmware/` 这个文件夹（不是仓库根目录）。第一次打开时会自动下载 ESP32 工具链和库，需要等几分钟。
3. 命令行用户可以直接用 `pio` 命令（PlatformIO Core）。下面的命令都在 `firmware/` 目录下执行。

## 2. 选择板子（env）

| env | 板子 | 屏幕连接方式 |
|---|---|---|
| `waveshare_esp32`（默认） | 微雪 e-Paper ESP32 Driver Board | 屏幕排线插到板载 FPC 座，不需要接线 |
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

型号看屏幕背面或排线上的丝印。三种分辨率各有一套字号和间距，布局会根据分辨率自动选用。

不改文件也可以临时指定型号：`PLATFORMIO_BUILD_FLAGS="-DEPD_PANEL=2" pio run -e esp32s3`（1 = 4.2 寸，2 = 2.9 寸，3 = 7.5 寸）。

> 屏幕刷不出来或者只闪一下时，把 `config.h` 里的 `EPD_RESET_MS` 从 2 改成 10 再试。微雪的驱动板和 HAT 需要 2，裸屏有时需要 10。

## 4. 引脚

### 微雪 ESP32 驱动板（`waveshare_esp32`）

引脚是驱动板上固定的，不要改：

| 屏幕信号 | GPIO |
|---|---|
| SCK / CLK | 13 |
| DIN / MOSI | 14 |
| CS | 15 |
| DC | 27 |
| RST | 26 |
| BUSY | 25 |

### ESP32-S3（`esp32s3`）

用杜邦线连接屏幕转接板。默认接法如下，如果要改，就改 `include/config.h` 里 `BOARD_ESP32S3` 那一段：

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

转接板上如果有 PWR 引脚，接 3V3。S3 固件使用芯片原生 USB（已开启 `ARDUINO_USB_CDC_ON_BOOT=1`），所以 USB 线要插在板子上标 **USB** 的口，不要插标 **UART/COM** 的口。

## 5. 编译与烧录

```bash
# 编译
pio run -e waveshare_esp32
pio run -e esp32s3

# 烧录（会自动找串口；指定串口加 --upload-port COM5）
pio run -e waveshare_esp32 -t upload
pio run -e esp32s3 -t upload

# 打开串口监视器（115200）
pio device monitor -e waveshare_esp32
```

VS Code 里也可以操作：先在底部状态栏选择 env，再点 ✓ 编译、→ 烧录、🔌 打开串口监视器。

ESP32-S3 烧录失败时，按住 **BOOT** 键，按一下 **RST** 键，然后松开 BOOT，让板子进入下载模式后再烧录。烧完后按一次 RST。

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

上面这些参数都可以在 `config.h` 的「Behaviour」一节修改。

## 8. 字体选择说明

所有标签都用英文，字体只用 U8g2 自带的 Helvetica（标签和数值）和 Logisoso（大号数字），没有引入中文字库。原因：
- 显示的内容都是数字和简短的英文单词，不需要中文。
- U8g2 自带的 `wqy` 中文字库（gb2312）每个字号要占 100–200 KB Flash。如果只想要少量字，就得自己用 bdfconv 生成子集，以后每改一个字都要重新生成，维护成本高。
- 英文 Latin 字体每个字号只有几 KB，换屏或改字号都很轻松。

如果以后需要中文，可以在 `ui.cpp` 的 Theme 里把 `label` 换成 `u8g2_font_wqy12_t_gb2312` 等字体（需要确认 Flash 空间够用）。
