# 4.2 寸三色屏"整屏红色、没有图文"：定位与复测方案（P-21）

本文是 P-21 的记录。P-21 没有接触硬件，下面的结论只来自代码、厂商源码记录和 P-20 已审核的日志。**红屏是否解决，只能由复测和用户的文字反馈决定。**

> 导航（P-36，2026-10-28 补）：正文是 P-21 当时的状态，不改。之后 P-24 按 §4 复测，校准图正常（见 [复测记录](tricolor-red-screen-retest.md)）；P-29 已把正式 env 改为 `v2_old` / `RY_INVERT=0`，下文“默认值仍是 auto_v2 / invert1”只指当时。当前进度和入口见 [三色屏上手入口](quickstart-42-tricolor.md)；受控联调的等待以 [联调交接 §3.1](tricolor-production-handoff.md#31-上传前的等待) 为准，§5 的推导仍是依据。

## 结果（P-21 完成时的状态）

记录日期：2026-10-28（P-21 提交日）。

- **原因：未证实。** 最可能的是假设 H1（见 §2）：面板用旧命令集，`0x13` 中 0 表示着色，`ry_invert=1` 让白底变成全红。H1 还没有实屏验证。
- **已完成（代码与测试层面）**：加入诊断输出；做了诊断构建 `waveshare_esp32_42tri_calib`，用于复测 H1。
- **没有改**：默认值仍是 `EPD_TRI_V2_OLD_RY_INVERT=1`、`EPD_TRI_PROFILE=auto_v2`。
- **仍需**：复测一次，并拿到用户的文字回答。

## 下一步谁做什么

| 谁 | 做什么 |
|---|---|
| 员工 61Te | 按 §4 做一次复测。整个实验只做两次刷新。 |
| 用户 | 第二次刷新后，用文字回答屏幕现在是哪一种（选项见 §4.5）。不要照片。 |
| 负责人 | 按 §4.6 判读结果。只有结果 A 才能另开修复任务。其他结果都要停止，把日志和用户回答交回。 |

## 1. 输入证据

来自 `docs/hardware-bringup-42tri.md`（P-20，提交 `54b4da8`）：

| 编号 | 事实 |
|---|---|
| L1 | `DIAG epd probe cmd=0x2F reads=0xFF,0xFF,0xFF`，随后 `config profile=auto_v2 path=v2_old ry_invert=1` |
| L2 | 两次 `refresh done path=v2_old busy_ms=22140 total_ms=23066`（开机画面、仪表盘），间隔约 180 秒；期间 `OK` 正常 |
| L3 | 用户文字反馈：整屏红色，没有图文 |

厂商来源（`firmware/VENDOR_SOURCES.md` §1、`docs/local-demo-review.md` §3.5，均为既有记录，本任务没有重新下载厂商包）：

| 来源 | 0x13 发送 | 0x13 清屏（全白）值 |
|---|---|---|
| ESP32-PKG `EPD_4in2b_V2.cpp` 旧路径、GH-C、GH-PY | `~ry` | `0x00` |
| ESP32-PKG `EPD_4in2b_V2_old.cpp` 旧路径、GH-ARD | 原始 `ry` | `0xFF` |
| ESP32-PKG `EPD_4in2bc.cpp`、GH-BC（同一套命令） | 原始 `ry` | `0xFF` |

## 2. 逐层审查

| 层 | 结论 |
|---|---|
| 软件 SPI 写（`writeByte`） | 与厂商 `EPD_SendData` 一致。命令能到达面板；L2 的 22 秒 BUSY 是 `0x12` 生效的旁证。 |
| 读回与方向恢复（`readByte`、`probe`） | 与厂商一致，读完后方向已恢复。三次 `0xFF` 不能区分"面板回 0xFF"和"DIN 无人驱动、读到高电平"，**只是厂商 else 兜底**。 |
| 失效策略 | 读值不一致时报 `probe_unstable`，不发送任何数据。未改。L1 三次一致，未触发。 |
| 平面编码（`TriPlanes`） | 正确。1 = 白，0 = 着色；白底时两个平面都是 `0xFF`；每个像素只占一个平面。黑字只写黑平面，红/黄只写 RY 平面。 |
| UI 到发送字节（`ui::render`） | `ui::render` 先填白，再画开机画面或仪表盘，然后把 `planes.black` 送 `0x10`、`planes.ry` 送 `0x13`。黑白图文确实到达 `0x10`。`0x13` 在 `ry_invert=1` 时逐字节取反后发送。 |
| 旧路径初始化、刷新、休眠 | `0x04`→等 BUSY→`0x00 0F`；`0x10`/`0x13`；`0x12`+100 ms；`0x71` 轮询；`0x50 F7`→`0x02`→`0x07 A5`。与 GH-C 旧路径逐条一致。 |

### 关键推断（推断，不是实证）

1. **当时实际发送的 `0x13` 几乎全是 `0x00`。** 这是代码事实：白底的 RY 平面为 `0xFF`，`ry_invert=1` 取反后成为 `0x00`。只有画成红/黄的少量像素（开机标题、区段下划线）发出 `1`。测试 `test_planes_diag`、`test_red_screen_model` 对生产代码的发送序列核对了这一点。
2. **按厂商 B/C 与 V2_old 的约定（`0x13` 清屏值 `0xFF`，0 表示着色），这组字节的预期画面是"整屏红/黄、没有黑色图文"**（假设着色优先于黑色；若黑色优先，会是红底黑字）。只有画成红色的少量像素会变白：开机画面是白色标题字，仪表盘只有两条 2 px 白色下划线。与 L3 一致。
3. 若面板按另一种约定（ESP32-PKG `EPD_4in2b_V2.cpp`，清屏值 `0x00`），同样的字节应显示白底黑字、红色标题，与 L3 不符。
4. L2 的 22 秒 BUSY 在旧路径 `0x71` 轮询下出现了两次，说明面板执行了旧命令集的整屏刷新。若面板实为新路径控制器（DIN 读回失败导致误判），它会在第一个平面命令处收到 `0x10`。厂商新路径正是用 `0x10` 进入深度休眠（`Sleep_new`），与两次 22 秒刷新及红屏很难对上。所以"新屏被误判成旧屏"被削弱，但**没有被排除**（我们不知道这种状态下 BUSY 的具体行为）。

### 假设表

| 假设 | 内容 | 现有依据 | 状态 |
|---|---|---|---|
| **H1（首要）** | 面板用旧命令集，`0x13` 中 0 表示着色；`ry_invert=1` 把白底变成了全红 | 推断 1–3；三份旧命令集来源里有两份是原始 `ry` | 待复测 |
| H2 | 面板其实是新路径控制器，`0xFF` 是 DIN 读回失败 | 只有 `0xFF`，不能确认旧路径；推断 4 削弱了它 | 待复测排除 |
| H3 | 黑平面数据没有正确送到（数据阶段损坏或接触不良） | 没有正面证据；命令能执行 | 由校准图判断 |
| H4 | 板卡开关档位或排线问题 | 没有证据；P-20 已提示可以检查 | 只在 H1–H3 都不成立时再考虑 |

## 3. 改动与未改动

- **没有修改默认值**。H1 没有经过实屏验证，所以默认构建不换极性。
- 交付的是**修复候选兼诊断目标**：env `waveshare_esp32_42tri_calib`（见 §4）。相对 P-20 的运行，唯一改变的驱动参数是 `ry_invert`（`0x13` 改发原始 `ry`）。路径固定为 `v2_old`，开机画面换成校准图。
- 新增诊断（只在 `DIAG` 行和诊断构建中出现）：
  1. `probe` 行末尾新增 `basis=`：
     - `basis=read_0x01`：读到 `0x01`，按厂商规则走新路径。
     - `basis=else_fallback`：没有读到 `0x01`，旧路径只是厂商 else 兜底，**不是识别结果**。读值为 `0xFF` 时再加 `note=0xFF_same_as_undriven_DIN`。

     例：`DIAG epd probe cmd=0x2F reads=0xFF,0xFF,0xFF rule=0x01->v2_new,else->v2_old basis=else_fallback note=0xFF_same_as_undriven_DIN`
  2. 每次刷新输出一行，统计实际送出的位：

     `DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=N ry_cmd=0x13 ry_invert=0 ry_color_px=M ry_sent_zero_bits=Z ry_sent_one_bits=O`

     - `black_ink_px`：黑平面实际发出的 0 位数（黑色像素）。
     - `ry_color_px`：画面要求的红/黄像素数。
     - `ry_sent_zero_bits`、`ry_sent_one_bits`：`0x13`/`0x26` 实际发出的 0 位和 1 位数。`ry_invert=1` 时 `zero = 120000 − ry_color_px`。

     这一行只说明发出了哪些字节，**不说明屏幕显示了什么**。
  3. 校准图（`EPD_TRI_TEST_PATTERN=1`，只在诊断构建中启用）：开机画面换成三条按字节对齐的竖条，仪表盘不变。

  | 区域 | x | y | 黑平面字节 | RY 平面（帧内） | `ry_invert=0` 时送出的 `0x13` |
  |---|---|---|---|---|---|
  | 条 1 黑 | 8–135（第 1–16 列字节） | 40–219 | `0x00` | `0xFF` | `0xFF` |
  | 条 2 红/黄 | 136–263（第 17–32 列字节） | 40–219 | `0xFF` | `0x00` | `0x00` |
  | 条 3 白（2 px 黑框） | 264–391（第 33–48 列字节） | 40–219 | 框内 `0xFF`，边列 `0x3F`/`0xFC` | `0xFF` | `0xFF` |
  | 其余（白底、文字） | — | — | 白 `0xFF`，文字为黑 | `0xFF` | `0xFF` |

  顶部是一行黑字 `CALIBRATION  path v2_old  ry_invert 0`，条下方是黑字标签 `1 BLACK`、`2 RED/YEL`、`3 WHITE` 和 `expected: black | red/yellow | white`。色块的预期计数：`ry_color_px=23040`、`ry_sent_zero_bits=23040`。`black_ink_px` 为 24256 加文字像素，因此会略大于 24256。

## 4. 复测方案（交给 61Te）

### 4.1 实验内容

- **验证假设**：H1。同时用校准图区分 H2、H3。
- **唯一改变的驱动参数是 `ry_invert`**：`0x13` 改发原始 `ry`（`EPD_TRI_V2_OLD_RY_INVERT=0`）。厂商依据：ESP32-PKG `EPD_4in2b_V2_old.cpp:295`、GH-ARD `Display_old()` 发原始 `ry`；同命令集的 `EPD_4in2bc.cpp:216` 也是原始 `ry`，清屏值为 `0xFF`。
- 还有两处不涉及驱动参数的差异，需要知道：
  - 开机画面换成校准图（`EPD_TRI_TEST_PATTERN=1`），送出的平面内容与 P-20 不同，这是故意的。
  - 路径固定为 P-20 实际走的 `v2_old`（`EPD_TRI_PROFILE=2`），所以开机时不做 `0x2F` 读回，日志里也没有 `probe` 行。这样做是为了防止读回结果变化后换走另一条路径。
- 每次刷新的初始化、写平面、刷新、休眠命令序列与 P-20 相同。
- **不做**：不试 `v2_new`/`bc_v1`，不改复位时长，不缩短 180 秒间隔，不轮刷，不要照片。

### 4.2 命令（在本仓库工作区内；端口以现场枚举结果为准）

```bash
python -m platformio run -d firmware -e waveshare_esp32_42tri_calib                     # 编译
python -m platformio run -d firmware -e waveshare_esp32_42tri_calib -t upload --upload-port COM3
```

### 4.3 步骤（整个实验一共只做两次刷新）

刷新间隔规则：每两次刷新之间，必须从上一次刷新**完成**起至少间隔 180 秒。上传和复位都会让固件重新启动并做一次开机全刷，所以都算一次刷新。不在任何一次刷新进行中复位或上传。

人工等待规则（P-35，2026-10-28 起，与 [正式固件联调交接](tricolor-production-handoff.md) §3.1 相同）：上传/复位要在上一次刷新完成 D（串口日志 `DIAG epd refresh done` 的时刻）后满 **200 秒**。D 必须是最后一次上传/复位之后的那次刷新。没有这样的 D 时，从上传结束或复位时刻起等 **280 秒**（1 秒启动 + 75 秒刷新上限 + 200 秒，见 §5）。发过主机数据或分不清状态时仍按 600 秒。固件的 180 秒不变。P-24 当时按本节旧版的 300 秒执行，记录见 [红屏受控校准复测](tricolor-red-screen-retest.md)，不改写。

1. **上传前**（板上仍是 P-20 的旧固件）：关闭**所有**主机程序，确认没有进程在向该端口发送数据，记下关闭时刻为 t=0。至少等 **600 秒**再上传。等待期间不打开串口。如果中途又启动了主机或发过数据，就重新记 t=0。
2. **上传**：执行 §4.2 的 upload 命令。上传完成时 esptool 会自动复位一次，固件开机后用校准图做**刷新 #1**（约 23 秒）。这次没有抓日志，屏幕上的内容与 #2 相同。
3. **等待**（板上已是新的 calib 固件，且从未收到数据）：刷新 #1 没有日志，所以从上传命令结束起至少等 **280 秒**（P-35 前为 300 秒）。esptool 输出没有时间戳：上传命令返回时立即记下系统时间作为起点（PowerShell 可在同一行接 `; Get-Date -Format "yyyy-MM-dd HH:mm:ss.fff"`，写法见联调交接 §3.2 第 1 步）。等待期间不启动主机，也不打开串口。
4. **复位并抓日志**：运行下面的脚本。它先在 DTR/RTS 都不动作的状态下打开串口，再拉一次 RTS 复位，带时间戳记录 90 秒，不发送任何数据。这次复位产生**刷新 #2**，§4.4 的日志都属于 #2。脚本放在被忽略的 `.venv/` 下运行。如果用 P-20 的包装器，同样必须满足第 3 步的等待，而且只复位一次。

```python
import serial, time
s = serial.Serial()                       # 先设置好线路再打开，打开时不复位
s.port, s.baudrate, s.timeout = "COM3", 115200, 0.5
s.dtr = False; s.rts = False
s.open()
s.rts = True; time.sleep(0.1); s.rts = False   # 唯一一次复位 -> 刷新 #2
end = time.time() + 90
while time.time() < end:
    line = s.readline().decode("utf-8", "replace").rstrip()
    if line: print(time.strftime("%H:%M:%S"), line, flush=True)
```

### 4.4 刷新 #2 的期望日志

以下各行必须全部出现，并且 90 秒内只能出现一组 `planes` 行和 `refresh done` 行：

```
DIAG epd config profile=v2_old path=v2_old ry_invert=0 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000
READY epaper-sidescreen v1 WS42TRI 400x300
DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=<略大于24256> ry_cmd=0x13 ry_invert=0 ry_color_px=23040 ry_sent_zero_bits=23040 ry_sent_one_bits=96960
DIAG epd refresh done path=v2_old busy_ms=<约22000，P-20 为 22140> total_ms=<约23000>
```

没有 `probe` 行是正常的，因为路径是固定的。

### 4.5 请用户回答（只用文字，不要照片）

`refresh done` 出现后（复位后约 25 秒）问用户：

> 屏幕现在是哪一种？
> A. 从左到右：黑色块、红（或黄）色块、带黑框的白色块，下面能看到黑色文字
> B. 仍然整屏红色（或黄色），看不到色块和文字
> C. 从左到右：红、白、红，看不到文字
> D. 和本次烧录之前的画面一样，看不出刷新过
> E. 其他（请用文字描述）

### 4.6 结果判读与后续

| 结果 | 含义 | 下一步 |
|---|---|---|
| A | H1 成立：旧命令集面板，`0x13` 用原始 `ry`；黑平面和图文都能送到 | 可选：同一次烧录中启动主机，等开机画面刷新完成满 180 秒后出现仪表盘，再请用户确认"白底黑字，标题下有红/黄线"。然后另开修复任务，把默认值改为 `EPD_TRI_V2_OLD_RY_INVERT=0`（或把该 env 作为正式三色 env），并重跑模拟测试和构建。 |
| B | H1 不成立；发送的字节已按色块变化（看 `planes` 行），屏幕却没变，指向 H2 或 H3/H4 | **停止**，回报日志和用户回答。下一项候选实验是固定 `v2_new`（`EPD_TRI_PROFILE=2` 改成 `1`），但要单独派工和批准。 |
| C | 和 H1 的预测相反，而且原始红屏也无法由极性解释 | **停止**。先核对 `config` 行的 `ry_invert=0`，排除烧错固件；然后回报。 |
| D | 面板没有执行刷新，或执行的不是这次的数据 | **停止**。回报 BUSY 时长；考虑 H2/H4。 |
| E 或部分符合（例如色块对、文字缺失） | 部分成立 | **停止**，原样回报。 |

### 4.7 停止条件（任何一条出现都立即停止，不再烧录其他配置）

- 出现 `DIAG epd fault ...`、`DIAG display stopped` 或 `warn refresh_fast`。
- `config` 行不是 `profile=v2_old path=v2_old ry_invert=0`。
- `planes` 行的 `ry_color_px` 或 `ry_sent_zero_bits` 不是 23040。
- 90 秒内没有 `refresh done`，或者出现了不止一组 `planes`/`refresh done`。
- 等待条件无法确认时，不要提前复位或上传，按板上固件区分：
  - 旧固件，或任何收到过主机数据的固件：确认所有主机都已停止，重新记 t=0，等满 600 秒。
  - 新 calib 固件，并且确定从未收到数据：有最近一次刷新的 `refresh done` 日志时，从该行时刻起等满 200 秒；没有日志时，从最近一次上传或复位起等满 280 秒。
  - 如果不能确定是哪一种，按 600 秒处理。
- 用户回答不是 A。

### 4.8 回退

重新烧录现有默认构建，即 P-20 使用的同一配置：

```bash
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM3
```

回退上传同样会自动复位并做一次开机刷新，所以必须在上一次刷新完成满 180 秒之后才执行：

- 只做了 #2，没有启动主机：从 #2 的 `refresh done` 时刻起等满 200 秒；如果没有抓到这一行，从第 4 步复位起等满 280 秒。
- 做了 §4.6 A 行的仪表盘步骤，主机发过数据：停掉主机，从停止时刻起等满 600 秒。P-20 的整片 flash 备份按该任务记录保管，本实验不需要用它。

## 5. 等待时间的依据（依据生产调度代码）

- **单次刷新耗时上界 T = 75 秒**。按 `epd_tri.cpp` 中 `v2_old` 路径逐段累加：复位约 0.4 秒；初始化两次等 BUSY 各 5 秒（`EPD_TRI_BUSY_TIMEOUT_MS`）；传输两个平面：P-20 实测 total − busy = 926 ms，其中还包含复位、初始化和休眠，按 10 秒计；`0x12` 后等待 0.1 秒加刷新 BUSY 45 秒（`EPD_TRI_REFRESH_TIMEOUT_MS`）；休眠 5 秒；每次 `0x71` 轮询超出量合计小于 1 秒。合计约 71.5 秒，取 75 秒。P-20 实测 total_ms=23066，远小于这个上界。超时常量出处：`firmware/include/config.h` 的 `EPD_TRI_BUSY_TIMEOUT_MS=5000`、`EPD_TRI_REFRESH_TIMEOUT_MS=45000`；平面发送的 10 秒是按实测 926 ms 放大的估计，没有单独实测上限。P-35 的 280 秒（1 + 75 + 200）沿用这个 75 秒。
- **旧固件停主机后，最晚的一次刷新最晚 390 秒完成。** 依据 `main.cpp` 的 `refreshIfNeeded` 和 `refresh_policy.h`：停主机后，画面内容（`ViewState::signature()`，含 `online`）只可能再变化一次（最后一条消息之后满 `OFFLINE_TIMEOUT_MS` = 60 秒变为离线）。停主机时若还有未显示的数据或 `forceFull` 标志，会在下一次允许刷新时一并显示，不产生额外刷新。24 小时保底刷新（`EPD_TRI_MAX_IDLE_MS`，默认 24 小时）只在 24 小时没刷新时触发，不增加次数。
  - 最坏情况一：t=0 时没有刷新在进行，待显示的数据在 t<60 时开始刷新，最晚 60+T 完成；离线变化随后在 +180 秒开始刷新，最晚 60+2T+180 = 390 秒完成。之后内容不再变化。
  - 最坏情况二：t=0 时有刷新在进行，最晚 T 完成；下一次刷新最早在 T+180>60 时开始，已包含离线变化，最晚 2T+180 = 330 秒完成。
  - 两种情况取较晚的 390 秒。加上 180 秒间隔得 570 秒，取 **600 秒**。按 P-35 的 200 秒人工规则是 590 秒，600 秒仍满足，不改。
- **新固件上传后**：`lastMsgMs=0`，没有数据，`online` 和 `hasData` 一直是 false，画面内容不变。`forceFull` 只能由主机消息设置，`EPD_TRI_MAX_IDLE_MS` 的 24 小时保底在本实验时间内不会触发。所以除开机的刷新 #1 外不会再刷新。#1 最晚在上传结束后约 1 秒（启动）加 T 完成；加 180 秒间隔得 256 秒，原取 **300 秒**。P-35（2026-10-28）起，人工等待改为从完成起 200 秒：有 `refresh done` 日志就从该行起等 200 秒；没有日志就用上界，1 + 75 + 200 = 276 秒，取 **280 秒**。不能只从上传结束等 200 秒，因为那时 #1 可能还没完成或刚完成。抓取脚本不发送数据，#2 之后同样不会再刷新。

## 6. 验证（电脑端，未接硬件）

- 电脑端测试：`g++ -std=c++17 -Wall -Wextra -Isrc test/native/test_tri.cpp src/epd_tri.cpp -o test_tri && ./test_tri` → `250 checks, 0 failures`（P-18/P-19 原有用例全部保留）。
- 新增用例：
  - `test_probe_ff_fallback`：三次 `0xFF` 的日志必须标为 `else_fallback` 并带 `0xFF` 提示；读到 `0x01` 时不能出现 fallback。
  - `test_planes_diag`：`planes` 行的计数等于测试从线上解码出的实际 0 位数（v2_old 两种极性，以及 v2_new）。
  - `test_calibration`（两种极性）：按 §3 的表，逐字节核对送出的 `0x10`/`0x13`，期望值在测试里手写，不由实现推导。
  - `test_red_screen_model`：H1 的模型复现，只说明"在该假设下，这组字节会是整屏着色、没有黑色"，**不是**实屏证据。
- 构建（PlatformIO，espressif32 平台）：`waveshare_esp32_42tri`、`waveshare_esp32_42tri_calib`、`waveshare_esp32`、`esp32s3` 全部 SUCCESS。
- JSON v1、`OK`/`ERR`、刷新期间的串口服务、有界故障、180 秒全刷间隔和"只显示最新快照"的调度都没有改动，相关用例仍然通过。

## 7. 小结

- **已证明（代码与测试层面）**：P-20 运行中 `0x13` 几乎全部送出 `0x00`；UI 的黑白图文确实写进了 `0x10`；读回和方向恢复与厂商一致；`0xFF` 只是兜底。
- **已完成的代码改动**：读回依据和发送字节统计写入日志；补了校准诊断构建。这些是诊断，不是修复，显示问题本身尚未修复，默认值没有改。
- **仍待实屏验证**：H1，即红屏的实际原因。要等 61Te 按 §4 复测，并拿到用户的文字回答。
