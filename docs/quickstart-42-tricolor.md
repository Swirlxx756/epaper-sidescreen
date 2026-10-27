# 4.2 寸三色墨水屏：型号未知时的上手指南

> 适用：Waveshare e-Paper ESP32 Driver Board + 4.2 寸三色屏（黑白红或黑白黄），但不知道具体型号。
>
> 先说结论：**当前项目固件只支持黑白屏，三色屏尚未适配，不能直接烧。** 这篇指南不要求你认芯片；先断电拍照、准备电脑环境，等标签或订单证据齐了，再决定 1 号开关和驱动板 ESP32 例程。
>
> **本文没有识别你的具体型号。** 仅凭“4.2 寸三色”分不出 (B) 黑白红还是 (C) 黑白黄，下面的分支都要等证据。

## 0. 现在能做 vs 必须等

| 事项 | 型号未知时 |
|---|---|
| 断电拍屏背 / 排线 / 包装 / 订单 | **现在就做** |
| 准备 USB 数据线、串口驱动、确认电脑认出 COM 口 | **可以做** |
| 2 号开关拨到 ON | **可以做**（先拔 USB） |
| 确认开发板类型 | **可以做** |
| 断电插好 24 针 FPC 排线 | 可以做，不依赖型号；没把握就等照片确认 |
| 1 号开关拨 0.47Ω 还是 3Ω | **必须等证据** |
| 选驱动板 ESP32 示例包里的 4.2 (B) 还是 (C) 例程 | **必须等证据** |
| 烧录驱动板 ESP32 例程或项目固件 | **必须等证据；尤其不要先烧黑白固件** |

不要用“两个例程都烧一遍”或“两个档位轮流试”来代替确认。B/C 的驱动波形和颜色映射不同，烧错可能一直 BUSY、花屏或颜色异常，而且没法从现象倒推出型号。

## 1. 断电，先拍四张照片（约 5 分钟）

拍照前**拔掉 USB**。不要拔 FPC 排线，不要用手指摸金手指。

1. **屏背标签**：先拍整块背面，再拍一张标签特写，要能看清型号、版本（V1 / V2）、颜色、分辨率。
2. **FPC 排线白色补强板**：排线插进座子的那一端，型号有时印在这里。
3. **包装袋 / 防静电袋标签**：商品名、尺寸、颜色。
4. **购买订单或商品页截图**：要能看到商品名里的 `(B)` / `(C)`、黑白红 / 黑白黄、SKU。

标签被外壳挡住时换个角度拍，**不要撕标签、不要拆屏**。你不需要认驱动 IC，也不需要看芯片丝印；把照片发给我们，我们可以帮你读标签。但**在你提供证据之前，我们不会说已经识别了你的屏**。

如果照片实在看不清，也可以直接问卖家两个问题：**是 (B) 还是 (C)？颜色是黑白红还是黑白黄？** 把聊天记录截图一起留下。

> 两个容易误判的地方：
> - 4.2 (B) 和 4.2 (C) 都是 4.2 寸、400×300，量尺寸分不出来；
> - 断电时三色屏正面通常都是灰白，靠正面颜色判断不可靠。
>
> 所以只认标签、包装和订单，不靠猜。

## 2. 型号未知也能做的电脑准备

### 2.1 USB 数据线

- 2024-12-30 起的新版是 **Type-C**；更早的板子是 **micro-USB**。按你板子上的口选，不要按购买时间猜。
- 必须是**能传数据**的线，不是只能充电的线。
- 第一次尽量直接插电脑的 USB 口，不要经过扩展坞或前置面板。

### 2.2 串口驱动，确认电脑认出 COM 口

打开**设备管理器 → 端口 (COM 和 LPT)**：

| 板子改版时间 | 串口芯片 | USB 口 | 驱动 |
|---|---|---|---|
| 2022-07-28 之前 | CP2102 | micro-USB | Silicon Labs `CP210x VCP Driver` |
| 2022-07-28 至 2024-12-30 | CH343 | micro-USB | WCH 官网 `CH343SER` |
| 2024-12-30 起 | CH343 | Type-C | WCH 官网 `CH343SER` |

以设备管理器里显示的芯片名为准；有些兼容板是 CH340，按卖家资料装对应驱动。微雪英文 wiki 的 [Serial Driver](https://www.waveshare.com/wiki/E-Paper_ESP32_Driver_Board#Serial_Driver) 一节有 CP2102 / CH343 的 Windows 驱动下载，也可以去 WCH、Silicon Labs 官网下载。

装好后重新插拔 USB，应该出现 `COMx`（例如 `COM5`），并且**没有黄色感叹号**。记住这个编号，后面驱动板 ESP32 例程要用。如果一直看不到 COM 口，先检查 2 号开关是不是在 ON。

### 2.3 2 号开关拨到 ON

微雪板侧面有两个拨码开关，**2 号开关控制板载 USB 转串口芯片的供电**。官方说明：2 号拨到 **ON**；如果在 **OFF**，电脑认不到串口，也**无法上传程序**。

先拔 USB，再把 2 号拨到 ON。1 号开关现在**保持原样，不要动**。

### 2.4 确认开发板类型

- 官方 Arduino 例程：**Tools → Board → ESP32 Dev Module**，再选对 `COMx`。
- 本项目固件：路线 A 用 `waveshare_esp32` 这个 env。
- 不要选成 ESP32-S3；S3 是另一条接线路线，不适用于这块驱动板。

现在不用急着装 Arduino 或 PlatformIO，等型号有证据、准备跑驱动板 ESP32 例程时再装也来得及。第一次跑例程前，先按官方 Arduino 开发页装好 ESP32 开发板包。

### 2.5 不需要杜邦线，也不需要自己接引脚

官方驱动板引脚是固定连接的：

| 屏幕信号 | ESP32 |
|---|---|
| DIN / MOSI | GPIO 14 |
| SCLK / CLK | GPIO 13 |
| CS | GPIO 15 |
| DC | GPIO 27 |
| RST | GPIO 26 |
| BUSY | GPIO 25 |

官方原文：**“以上为板子固定连接，无需额外操作”**。所以：

- 只需要把 24 针 FPC 排线插到板载座子里，**不需要 8 根杜邦线**；
- 直接插 FPC 时，不要自己给 FPC 座另接 5V 或 3.3V；
- 不要同时接微雪板和 S3 转接板。

插 FPC 时先断电：抬起黑色卡扣 → 金手指朝向板子有元器件 / 卡扣的一面（通常朝上）→ 平直插到底 → 压下卡扣。插好后轻轻拉一下，应该拉不出来。

## 3. 有证据时，才按 B / C 分支

只有标签、包装或订单**明确写出**下面某一行的内容，才按对应行做；否则停在准备阶段。

| 证据 | 1 号开关 | 驱动板 ESP32 示例包里的例程 |
|---|---|---|
| 商品名带 `(B)` / 黑白红（屏背可能是 `GDEY042Z98` 等 B 屏型号） | **3Ω 档**（微雪中文文档标 B） | `epd4in2b_V2-demo`（屏背标签为 V2）；`epd4in2b_V2_old-demo` 是包内 `_old` 例程，官方未明确它与 V1 的对应关系，只有 B 屏标签明确为 V1 时才考虑，分不清就停，不要两个都烧 |
| 商品名带 `(C)` / 黑白黄 | **0.47Ω 档**（微雪中文文档标 A） | `epd4in2bc-demo` |
| 只写“4.2 寸三色”，型号或颜色仍不明 | **不动，保持原样** | **不选、不烧**，继续补证据 |

> 当前驱动板 ESP32 示例包里没有明确标注为 V1 的 4.2 B 例程；`_old` 与 V1 的对应关系官方未说明。标签写 V1 时只能把它当候选，先补证据，不要拿 V2 例程硬套。

注意事项：

- 微雪中文页和英文 wiki 对 A / B 字母的标注历史上出现过相反情况。**记阻值档，不要只记字母**（本项目 `docs/guide.md` 2.3 也写了这一点）。
- 4.2 (B) 有 V1 / V2 两代，外观兼容但芯片和驱动可能不同。包里同时有 V2 和 `_old` 两类 B 例程；选择依据是屏背 V1 / V2 标签，不靠外观或批次猜。分不清就停下来，拍版本标签。
- 不要在 3Ω 和 0.47Ω 之间来回拨着“试”，也不要把 B / C 或 B V2 / old 两个例程都烧一遍。

官方标称参数（供核对，不用来猜型号）：

| | 4.2inch e-Paper (B) | 4.2inch e-Paper (C) |
|---|---|---|
| 显示颜色 | 黑 / 白 / 红 | 黑 / 白 / 黄 |
| 分辨率 | 400 × 300 | 400 × 300 |
| 刷新时间（官方实验值） | 约 15 秒 | 约 25 秒 |

### 3.1 先用驱动板官方 ESP32 示例验证，再谈项目适配

只有上表某一行已经对得上，才做这一步：

1. 从微雪驱动板“相关资料”页下载 **`E-Paper_ESP32_Driver_Board_Code.7z`**（驱动板专用 ESP32 示例包，不是通用 `E-Paper_code.zip`）。Windows 用 7-Zip 解压。
2. 解压后进入 `E-Paper_ESP32_Driver_Board_Code/examples`，按官方 Arduino 开发页，把整个 `esp32-waveshare-epd` 文件夹放到 Arduino 的 `libraries` 目录（项目文件夹或 Arduino 安装目录下的 `libraries` 均可）。
3. 关掉所有 Arduino IDE 窗口再重新打开，从解压目录（或复制后的 `libraries/esp32-waveshare-epd`）打开对应例程，也可以从 **File → Examples → waveshare-e-Paper** 打开（Arduino 菜单显示库名 `waveshare-e-Paper`，文件夹名是 `esp32-waveshare-epd`；以下路径相对解压包根目录）：
   - B（黑白红，屏背标签为 V2）：`examples/esp32-waveshare-epd/examples/epd4in2b_V2-demo/epd4in2b_V2-demo.ino`；
   - B（黑白红，屏背标签为 V1；包内 `_old` 例程，官方未明确它与 V1 的对应关系，只能作为候选）：`examples/esp32-waveshare-epd/examples/epd4in2b_V2_old-demo/epd4in2b_V2_old-demo.ino`；分不清就停，不要两个都烧；
   - C（黑白黄）：`examples/esp32-waveshare-epd/examples/epd4in2bc-demo/epd4in2bc-demo.ino`。
4. 开发板选 **ESP32 Dev Module**，端口选设备管理器里的 `COMx`。
5. 确认已断电插好 FPC、2 号开关 ON、1 号开关按上表拨好，再插 USB。
6. 点上传，观察屏幕是否按驱动板 ESP32 例程正常刷新。
7. 正常就记录“例程名 + 屏幕照片”；不正常就停下来查 FPC、开关、供电，**不要改项目代码**，也不要换另一个例程硬试。

> **不要用通用 `E-Paper_code.zip` 里的 `Arduino/epd4in2b_V2/` 或 `Arduino/epd4in2bc/`**：它们的 `epdif.h` 是 Arduino UNO 引脚（RST 8 / DC 9 / CS 10 / BUSY 7 / PWR 6），和这块驱动板的固定 GPIO 14/13/15/27/26/25 冲突，不能用来验证驱动板。那个包根目录下就是 `Arduino/`，没有 `E-Paper_code/` 顶层目录，也没有 ESP32 驱动板目录。

> **包内容已核对（本文下载解压时；包内 `Version_EN.txt` 最新记录为 2025-12-05）**：官方 Arduino 页没有逐型号列出 B/C，但包内 `examples/esp32-waveshare-epd/examples/` 下确实有 `epd4in2b_V2-demo`、`epd4in2b_V2_old-demo`、`epd4in2bc-demo`；`src/DEV_Config.h` 定义 SCK=13、MOSI=14、CS=15、RST=26、DC=27、BUSY=25，与驱动板固定接线一致。包内 `readme_CN.txt` 也说明例程均在 E-Paper ESP32 Driver Board 上验证过。这些只是包内文件名，仍要按上表证据选择；包更新后以包内文件为准。

> 这一步只证明“这块屏 + 这块驱动板”能按驱动板 ESP32 例程工作，**不等于**本项目的三色固件已经适配。

### 3.2 驱动板 ESP32 例程通过之后（项目适配，另开任务）

1. **留证据**：屏背型号 / 版本、B 还是 C、1 号开关档位、驱动板 ESP32 例程名、能正常显示的照片。
2. **单独做适配**：B 屏基于 `GxEPD2_3C` 增加三色驱动分支；C 屏先评估是否有可用驱动。不要改坏当前黑白路径。
3. **改 UI 和刷新策略**：三色绘制、颜色映射、全屏刷新和刷新间隔都要按三色屏特性重做。
4. **真机验证前不下结论**：在硬件上验证通过之前，只能说“尚未支持”，不承诺完成时间或显示效果。

## 4. 为什么不能直接烧项目固件

- `firmware/include/config.h` 里只有三种**黑白**屏的宏（`PANEL_GDEY042T81`、`PANEL_GDEY029T94`、`PANEL_GDEY075T7`），没有三色屏选项。
- 项目 UI 用的是 `GxEPD2_BW` 单色绘图；三色屏需要 `GxEPD2_3C`、两块显存和颜色映射，不是改一个宏就能完成。
- 固件最小刷新间隔 5 秒（`MIN_REFRESH_MS=5000`），内容变化时才刷新；host 默认每 10 秒发一次统计（`interval`），这不是屏幕刷新间隔。三色屏官方标称刷新要 15～25 秒，常见做法是全屏刷新，官方还建议三色屏至少每 24 小时刷新一次。即使个别三色型号支持黑白快刷，也不等于彩色局部刷新，本项目没有做。
- GxEPD2 里有 4.2 寸黑白红的候选类（`GxEPD2_420c`、`GxEPD2_420c_Z21`、`GxEPD2_420c_GDEY042Z98`），但用哪个取决于你屏背标签上的具体型号和 V1 / V2，**不能按外观猜**。
- 截至本文查到的 GxEPD2 README，3 色列表里没有 4.2 寸黑白黄的驱动类；如果确定是 (C)，项目适配需要单独评估驱动，不能承诺“改一下就能用”。

所以：**不要烧当前黑白固件，也不要把“能显示黑白”当成三色已经支持。** 项目适配是另一项改动，需要单独改代码、单独在硬件上验证。

## 5. 把证据发给我们之后

你可以提供：

- 屏背标签、FPC 补强板、包装袋的清晰照片；
- 订单或商品页截图（能看到 `(B)` / `(C)` 和黑白红 / 黑白黄）；
- 板子版本（Type-C 还是 micro-USB，设备管理器里是 CH343 还是 CP2102）；
- 电脑识别到的 `COMx`；
- 如果已经跑过驱动板 ESP32 例程，附上例程名和结果。

我们会先帮你读标签，确认是 B 还是 C、1 号开关该拨哪档；然后你按对应驱动板 ESP32 例程验证。**驱动板 ESP32 例程通过之后**，才讨论项目适配的范围和验证方式。

在你提供证据之前，我们不会声称已经识别你的屏，也不会保证三色一定显示成什么样。

## 6. 检查清单

- [ ] 拍照和拨开关之前已经拔掉 USB。
- [ ] 拍了屏背标签、FPC 补强板、包装袋、订单截图。
- [ ] 准备了能传数据的 USB 线，直接插电脑。
- [ ] 装了对应串口驱动，设备管理器有 `COMx`，没有黄色感叹号。
- [ ] 2 号开关在 ON。
- [ ] 知道驱动板 ESP32 例程选 ESP32 Dev Module，项目用 `waveshare_esp32`。
- [ ] 下载的是驱动板专用 `E-Paper_ESP32_Driver_Board_Code.7z`，不是通用 `E-Paper_code.zip`。
- [ ] 知道只用 24 针 FPC，不需要杜邦线，也不给屏幕另接 5V。
- [ ] 没有把当前黑白固件烧到三色屏上。
- [ ] 型号仍未知时，1 号开关没动、没有烧录，正在补标签或订单证据。

## 官方来源

- 微雪 e-Paper ESP32 Driver Board 产品页（固定引脚、改版说明）：<https://docs.waveshare.net/E-Paper_ESP32_Driver_Board/>
- 微雪 e-Paper ESP32 Driver Board 使用说明（1 号 / 2 号开关、接线）：<https://docs.waveshare.net/E-Paper_ESP32_Driver_Board/Instructions-For-Use/>
- 微雪 e-Paper ESP32 Driver Board Arduino 开发（ESP32 Dev Module、例程）：<https://docs.waveshare.net/E-Paper_ESP32_Driver_Board/Arduino>
- 微雪 e-Paper ESP32 Driver Board 英文 wiki（串口驱动下载、A/B 字母差异）：<https://www.waveshare.com/wiki/E-Paper_ESP32_Driver_Board>
- 微雪 4.2inch e-Paper (B) 手册（黑白红、400×300、15 秒、V1/V2）：<https://www.waveshare.com/wiki/4.2inch_e-Paper_Module_%28B%29_Manual>
- 微雪 4.2inch e-Paper (C) 手册（黑白黄、400×300、25 秒）：<https://www.waveshare.com/wiki/4.2inch_e-Paper_Module_%28C%29_Manual>
- 微雪驱动板相关资料页（官方 ESP32 示例包入口）：<https://docs.waveshare.net/E-Paper_ESP32_Driver_Board/Resources-And-Documents/>
- 微雪驱动板官方 ESP32 示例包 `E-Paper_ESP32_Driver_Board_Code.7z`（内含 `esp32-waveshare-epd` 库和 B/C 示例）：<https://www.waveshare.net/w/upload/5/50/E-Paper_ESP32_Driver_Board_Code.7z>（镜像：<https://files.waveshare.com/upload/5/50/E-Paper_ESP32_Driver_Board_Code.7z>）
- GxEPD2 库与支持型号列表：<https://github.com/ZinggJM/GxEPD2>
- GxEPD2 三色驱动头文件：<https://github.com/ZinggJM/GxEPD2/blob/master/src/GxEPD2_3C.h>
- [本项目黑白屏指南](guide.md)

> 本指南只覆盖“型号未知时先做什么”。黑白屏的完整接线、烧录和电脑端步骤仍看 [docs/guide.md](guide.md)。
