# 4.2 寸三色屏正式固件：联调交接（P-29）

本文是三色屏受控联调的**完整设备流程**：上传前后等待、抓日志、主机启停、断线恢复、停止条件。其他文档只链接这里，不另写一份。当前进度和日常使用见 [三色屏上手入口](quickstart-42-tricolor.md)。

修订记录（都在 2026-10-28）：

- P-29：写成本文。正文 §3.0、§7 写的是 P-29 提交时的状态。
- P-35：只改人工等待规则。改了文件头、§3.1 开头的规则段和第 2 步“与 200 s 规则的关系”一条、§3.2 第 1、2、4 步、§6“等待条件无法确认”一条。固件、主机和其他步骤没有改。
- P-36：只加本段、“当前状态”、§3.0 和 §3.1 的适用范围说明、§3.2 第 4 步的历史说明、§7 的时间标注。步骤、命令和数字没有改。

## 结果

- 正式 env `waveshare_esp32_42tri` 改用 P-24 实屏校准过的参数：固定 `v2_old`，`EPD_TRI_V2_OLD_RY_INVERT=0`，关闭校准图。开机显示正常画面，收到数据后显示仪表盘。
- 固件版本 **1.1.0**。版本、提交和构建记录见 §1。
- P-29 只做软件，已审核通过。

### 当前状态（2026-10-28，P-32 之后）

- P-32 已按本文执行，取得用户文字反馈：Q1 正式仪表盘、Q2 `OFFLINE`、Q3 恢复 `ONLINE`。**未整体验收**：2026-10-28 05:23（UTC）用户决定，P-32 仅通过报告与异常交接，不是整体功能验收通过。P-32 已合并到 main（`1d007fe`）。
- 仍是缺口（接受为缺口，不是已证实）：现场 stats 快照未留存；部分刷新间隔没有被日志完全证明；Q3 时间与完成帧的对应只是推断。
- 用户已接受重建 bin（2026-10-28 05:23 UTC）：实际烧录的 bin 与 §1 的 SHA-256 不同，依赖未锁定。
- 用户决定正常停止主机（P-37 处理中），停止结果未观测。最后一条带时间的记录是 P-32 交接：截至 10:37:56，板上是正式固件 1.1.0，主机在运行。
- 详见 [三色屏上手入口](quickstart-42-tricolor.md#当前状态记录日期-2026-10-28时间为阿德莱德-utc1030)。

## 下一步谁做什么（P-29 交接时）

| 谁 | 做什么 |
|---|---|
| 后续硬件任务的执行者 | 按 §3 从板上的校准固件切换到正式固件，按 §4 联调，抓日志 |
| 用户 | 在 §5 的三个时间点，用文字回答屏幕上看到什么。不需要照片、型号或再次授权 |
| 负责人 | 按 §5 判读。全部符合才算正式仪表盘通过 |

不需要重做校准，不需要再要照片或型号。

## 1. 正式固件

| 项 | 值 |
|---|---|
| env | `waveshare_esp32_42tri`（`firmware/platformio.ini`） |
| 固件版本 | `1.1.0`（`firmware/include/config.h` 的 `FW_VERSION`） |
| 驱动参数 | `EPD_TRI_PROFILE=2`（`v2_old`，不做 0x2F 读回）、`EPD_TRI_V2_OLD_RY_INVERT=0`、`EPD_TRI_TEST_PATTERN=0` |
| 刷新规则 | 未改：上一次刷新**完成**后至少 180 s；只显示最新快照；24 h 保底刷新；离线 60 s |
| 提交 | 见 P-29 交付评论（本文件所在的提交） |
| P-29 构建的 `firmware.bin` | SHA-256 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511`（PlatformIO Core 6.1.18，espressif32 6.13.0） |

开机日志能区分正式和诊断构建：正式构建打印 `DIAG fw version=1.1.0 test_pattern=0`，诊断构建是 `test_pattern=1`。旧版固件（P-20 默认、P-24 校准）没有这一行。

自己重新构建时，SHA-256 可能因工具链版本不同而不同。以开机日志的 `fw` 行和 `config` 行为准，并记下实际上传的 SHA-256。

### 1.1 构建与上传命令（仓库根目录，Windows PowerShell）

PlatformIO 装在工作区的忽略目录 `.venv\` 里，不用全局安装，也不用 pip 缓存。P-29 就是这样构建的（Python 3.14，PlatformIO Core 6.1.18）。

第一次在新工作区使用时，先安装一次（只需一次）：

```powershell
$env:PIP_NO_CACHE_DIR = "1"; $env:PIP_CONFIG_FILE = "NUL"
python -m pip install --no-cache-dir --target .venv\tools platformio==6.1.18
```

每打开一个新的 PowerShell 窗口，都要先设置下面的环境变量（在仓库根目录执行）。不设置时，`python -m platformio` 会报 `No module named platformio`：

```powershell
$env:PYTHONPATH = "$PWD\.venv\tools"           # 让 python 找到装在 .venv\tools 的 platformio
$env:PLATFORMIO_CORE_DIR = "$PWD\.venv\pio"     # 工具链和平台包放在 .venv\pio
$env:PIP_NO_CACHE_DIR = "1"; $env:PIP_CONFIG_FILE = "NUL"
python -m platformio --version                  # 应显示 PlatformIO Core, version 6.1.18
```

第一次编译会把 espressif32 平台和工具链下载到 `.venv\pio`，要几分钟。然后在同一个窗口执行：

```powershell
python -m platformio run -d firmware -e waveshare_esp32_42tri                              # 编译
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COMx  # 上传，只上传到一个目标
```

`COMx` 换成 §2 当场选出的端口。只上传这个 env，不上传其他 env，不轮试 profile 或极性。

### 1.2 预期画面

- **开机画面**：白底，四周一圈黑色细框。标题 `E-Paper Sidescreen` 是红色（或黄色）。下面是黑字：`Waiting for host...`、`USB serial 115200  protocol v1`、`WS42TRI  400x300`、`3-colour, path v2_old, full refresh >= 180s`。
- **仪表盘（在线）**：白底黑字。
  - 顶部一条黑色横条，里面是白字：左边时间（`月-日 时:分`，来自电脑），右边 `ONLINE`。
  - 中间一条黑色竖线分成左右两栏。
  - 左栏标题 `CLAUDE TOKENS`，右栏标题 `SYSTEM`。两个标题下面各有一条**红/黄色细线**（2 像素）。
  - 左栏：`5h block`、一个大号数字、`Burn /min`、`Block left`、`Today`、`Today cost`。没有 token 数据时显示 `--`。
  - 右栏：`CPU`、`MEM`、`DISK` 三个黑色条形图和百分比，`Net up`、`Net down`。有 GPU 数据时多两行。条形图达到 90% 时填成红/黄色。
- **仪表盘（离线）**：和在线一样，只是右上角 `ONLINE` 换成**红/黄底白字的 `OFFLINE` 标记**。数字保持停发前最后的值。

第三色出现的位置：开机标题、两条标题下划线、≥90% 的条形图、`OFFLINE` 标记。其余都是黑或白。

## 2. 选端口

COM3 只是 P-20/P-24 当时的记录，不能直接沿用。

1. 在 `host` 目录运行 `python epaper_host.py --list-ports`。它只列出端口和 VID:PID，不打开端口，不会复位板子。
2. 只有一个候选（P-24 时是 CH343，VID:PID `1A86:55D3`）时，用它的 COM 号。
3. 有多个候选，或 COM 号和上次不同：拔下板子的 USB 再列一次，插回再列一次，新出现的那个就是板子。拔插会让板子断电重启，重启会做一次开机刷新，所以拔插后要按 §3.1 的规则重新等待。
4. 认不出唯一目标时停止，不要猜。

CH343 和 COM 号只说明是哪个 USB 串口，不证明芯片或屏幕型号。板子 1 号开关保持 P-24 时的位置，不要动。

## 3. 从校准固件切换到正式固件

### 3.0 出发状态

> P-36 注（2026-10-28）：下面是 P-29 交接时的出发状态，P-32 已从这里切换完成。P-32 交接后（截至 10:37:56）板上是正式固件 1.1.0，主机发过数据。之后的任务：板上已是正式固件时，不为切换重复上传；确需上传或复位时，按 §3.1“发过主机数据”一条等 600 s，再做静默检查。

- 板上最后已知是诊断固件 `waveshare_esp32_42tri_calib`（P-24 上传）。
- P-24 的最后一次刷新是 #2，2026-10-28 08:48:37.777（阿德莱德时间，UTC+10:30）完成。
- P-24 没有启动主机，没有发过 stats。所以板上的固件从未收到数据。

按代码（`firmware/src/main.cpp`、`refresh_policy.h`，正式和诊断构建相同），没收到过数据的固件只会在两种情况下刷新：

1. 开机（上电、复位、上传后自动复位）。
2. 24 h 保底：距上一次刷新完成满 24 h（`EPD_TRI_MAX_IDLE_MS`）。如果板子从 P-24 起一直通电，校准图会大约在每天 08:48–08:52（阿德莱德时间）重刷一次，每天往后推约 23 s。

单次刷新的上限是 75 s（依据 `docs/tricolor-red-screen-diagnosis.md` §5，P-24 实测 23 s）。

### 3.1 上传前的等待

目的：上传会复位板子，不能打断正在进行的刷新，也不能在一次刷新完成后 180 s 内开始新刷新。

适用范围：本节的 200/280/600 s 只用于受控联调。用户日常上传按 [三色屏上手入口 §1.2](quickstart-42-tricolor.md#12-构建和上传只用正式-env)：距上一次刷新完成满 180 s，且不在刷新进行中上传。

**等待规则（P-35，2026-10-28 起）**：人工的上传/复位，从上一次刷新**完成**起等满 **200 s**。200 s 比固件的 180 s（`EPD_TRI_MIN_REFRESH_MS=180000`，未改）多 20 s 余量。三个计时点：

| 计时点 | 含义 | 从哪里读 |
|---|---|---|
| U | 上传结束，或脚本复位的时刻 | 上传：esptool 输出没有时间戳，用 §3.2 第 1 步的命令在上传命令返回时记下系统时间（`U=` 行）。复位：附录脚本 `single RTS reset` 行的时间戳 |
| D | 这次刷新完成 | 串口日志 `DIAG epd refresh done` 行的时间戳 |
| N | 下一次会触发刷新的上传或复位 | 要求 N ≥ D + 200 s |

- **有 D 的日志**：从 D 起等 200 s。D 必须是**最后一次上传/复位之后**的那次刷新。每次上传或复位都会有一次开机刷新；如果手里的 D 早于最后一次上传/复位，它不算数，按下一条从那次 U 起等 280 s。
- **没有 D 的日志**（例如上传后的 #P1 没有串口日志）：不能从 U 起只等 200 s，因为开机和刷新本身也要时间。用上界 D ≤ U + 1 s（启动）+ 75 s（单次刷新上限，按固件超时逐段累加，出处见 `docs/tricolor-red-screen-diagnosis.md` §5 第一条），所以从 U 起等 **280 s**（1 + 75 + 200 = 276，取 280）。
- **发过主机数据、可能还有待刷新、或分不清状态**：上面两条都不适用。按第 1 步停发后等 600 s，再做第 2 步静默检查。600 s 已满足 200 s：停发后最后一次刷新最晚 390 s 完成，390 + 200 = 590 ≤ 600。
- 等待期间不打开串口、不启动主机。中途发过数据或计划外复位，重新计时。

1. **确认没有发送者**。在任务管理器和命令行确认没有运行 `epaper_host.py`、`run_host*.bat`、串口监视器或其他打开这个 COM 口的程序。
   - 如果发现有，或无法确定 P-24 之后有没有程序发过数据：停掉它，记下时刻 t=0，**不打开串口等 600 s**（依据 diagnosis §5：停发后最后一次刷新最晚 390 s 完成，加 180 s，取 600 s）。然后再做第 2 步。
   - 如果确认没有：直接做第 2 步。
2. **静默检查 255 s**。用附录脚本的 `quiet` 模式打开端口。脚本先设 DTR、RTS 不动作再打开，不复位，不发任何数据。要求连续 255 s 没有任何输出。
   - 依据：75 s（进行中的刷新最晚在这么久内打印 `refresh done` 或 `fault`）+ 180 s（上一次完成后的间隔）。新开始的刷新在约 12 s 内（复位 + 两次初始化等待上限 + 发平面）就会打印 `planes` 或 `fault`。所以连续 255 s 无输出，说明此刻没有刷新在进行，最近一次刷新也已完成超过 180 s。
   - 与 200 s 规则的关系（P-35）：窗口内如果有刷新完成，会打印 `refresh done` 并重新计时，所以 PASS 时最近一次完成至少在 255 s 前，已满足 200 s。255 s 不改。
   - 中途出现任何一行，脚本会从这一行起重新计 255 s。出现 `fault` 或 `display stopped` 就停止，按 §6 回报。出现 `READY` 或启动乱码，说明有人复位或断电过，记录下来，继续等满 255 s。
   - 不要在每天 08:30–09:15（阿德莱德时间）做这一步和上传，避开 24 h 保底刷新。
3. 脚本打印 `PASS` 后，**30 s 内**执行 §1.1 的上传命令。超过 30 s 就重做第 2 步。

### 3.2 上传和第一次开机刷新

1. 执行上传命令，保存输出到忽略目录，并在命令返回时记下系统时间作为 U（esptool 输出本身没有时间戳）。在同一行执行：

   ```powershell
   python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COMx | Tee-Object .venv\prod-upload.log; "U=" + (Get-Date -Format "yyyy-MM-dd HH:mm:ss.fff") | Tee-Object -Append .venv\prod-upload.log
   ```

   `U=` 行在上传命令返回后才写，比实际复位稍晚，从它起算只会多等，偏保守。P-24 的上传结束时刻 07:56:54.284 也是这样在命令返回时记录的。
2. 检查输出：esptool 识别到 ESP32（P-20/P-24 为 ESP32-D0WD-V3）、各段 `Hash of data verified`、最后 `Hard resetting via RTS pin`。U 取日志最后的 `U=` 行；同时记下上传的 `firmware.bin` 的 SHA-256。
3. `Hard resetting` 会让正式固件开机，做**刷新 #P1**（开机画面，约 23 s）。这次没有串口日志。
4. **从 U 起等 280 s**：不打开串口、不启动主机。依据：#P1 没有串口日志，D 未知，按 §3.1 开头“没有 D 的日志”处理。新固件没收到数据，只会做 #P1；#P1 最晚在 U + 1 s + 75 s 完成，再加 200 s 是 276 s，取 280 s。（P-29 原写 300 s，按 180 s 推算；P-35 改为本条。P-32 在 P-35 之前上传，2026-10-28 按当时的 300 s 执行，上传后约 308 s 才打开串口，记录不改。）

### 3.3 抓开机日志（刷新 #P2）

用附录脚本的 `reset` 模式：先设 DTR、RTS 不动作再打开端口，只拉一次 RTS 复位，记录 90 s，不发数据。这次复位产生**刷新 #P2**，用来确认板上跑的是正式固件。

预期（顺序一致，90 s 内只有一组 `planes` 和 `refresh done`，没有 `probe` 行）：

```
DIAG epd config profile=v2_old path=v2_old ry_invert=0 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000
DIAG fw version=1.1.0 test_pattern=0
READY epaper-sidescreen v1 WS42TRI 400x300
DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=<N> ry_cmd=0x13 ry_invert=0 ry_color_px=<M> ry_sent_zero_bits=<M> ry_sent_one_bits=<120000-M>
DIAG epd refresh done path=v2_old busy_ms=<约 22000> total_ms=<约 23000>
```

- `ry_color_px` 和 `ry_sent_zero_bits` 必须相等（`0x13` 不取反）。`M` 只是开机标题的像素，应远小于 120000（具体数值没有实测，不作判据）。
- 以上任一项不符，按 §6 停止。

## 4. 正式联调

主机发送和屏幕刷新是两回事：

- 主机每 10 s 采样并发送一条 stats。板子回 `OK` 只表示收到。
- 屏幕由固件决定何时刷新：内容变了，并且距上一次刷新**完成**满 180 s，才全刷一次，只画当时最新的一条。所以屏幕最多落后约 180 + 23 s。
- 主机打开端口时 DTR、RTS 不动作（`host/epaper_host.py` 的 `connect()`），不会复位板子。

### 4.1 启动主机，看第一次仪表盘

#P2 的 90 s 抓取结束后，在 `host` 目录启动主机（第一次运行先 `python -m pip install -r requirements.txt`）：

```powershell
python epaper_host.py --port COMx --log ..\.venv\prod-host.log
```

也可以用 `run_host_tricolor.bat --port COMx --log ..\.venv\prod-host.log`，参数相同。不要改刷新间隔，不要发 `full_refresh` 来加速。

预期：

- 日志出现 `protocol response received`，之后每 10 s 一次收发。
- 第一次仪表盘刷新在 #P2 完成后约 180 s 开始。日志出现 `firmware display diagnostic ... DIAG epd planes path=v2_old ... ry_invert=0 ...` 和 `... refresh done ...`。
- 之后数据一直在变，大约每 203 s（180 s + 刷新时长）刷新一次。

第一次仪表盘的 `refresh done` 出现后，问用户 **Q1**（§5）。

### 4.2 断线

1. 在主机窗口按 Ctrl+C（批处理会问 `Terminate batch job (Y/N)?`，选 `Y`）。记下停止时刻 S。**不要拔 USB**：拔 USB 会断电重启，那是另一种测试。
2. 立即用附录脚本的 `listen` 模式打开端口 420 s（不复位，不发数据），看停发后的刷新日志。
3. 预期：停发后满 60 s 变为离线。之后最多再刷新两次，最后一次显示 `OFFLINE`：
   - 停发时如果还有没显示的新数据，并且“上一次刷新完成 + 180 s”早于“最后一条消息 + 60 s”，会先刷一次在线画面，再刷一次离线画面。其他情况只刷一次离线画面。
   - 依据 diagnosis §5 的同一推导（刷新上限 75 s）：最后一次刷新最晚在 S + 390 s 完成。所以 420 s 结束时，停发后的刷新都已完成。
   - 离线那一帧多了红/黄底的 `OFFLINE` 标记，它的 `planes` 行 `ry_color_px` 应比之前的帧大（增加多少没有实测，只作参考，不作判据；判据是 Q2）。
   - 之后内容不变，不再刷新。
4. 监听结束后，问用户 **Q2**。

### 4.3 恢复

1. 关掉监听脚本，按 §4.1 的命令重新启动主机。记下时刻 R。
2. 预期：主机收到 `OK` 后，板子变回在线。刷新在 R 和“离线刷新完成 + 180 s”两者中较晚的时刻开始，显示 `ONLINE` 和最新数据。
3. 主机日志出现 `refresh done` 后，问用户 **Q3**。
4. 之后可以让主机一直运行。固件会自己保证 180 s 间隔。

## 5. 要确认的项目和要问用户的问题

后续硬件任务要确认：

| 项目 | 怎么确认 |
|---|---|
| 正式固件在跑 | §3.3 日志：`config ... ry_invert=0`、`fw version=1.1.0 test_pattern=0` |
| 仪表盘图文和黑/白/第三色 | Q1 |
| 数据是最新值 | Q1、Q3 中用户报的时间，与主机日志里对应那次 `planes` 行的时刻比较：分钟数相同，或早 1 分钟（主机每 10 s 采样一次） |
| 断线显示 OFFLINE，数据保留 | Q2 |
| 恢复后变回 ONLINE 并更新 | Q3 |
| 刷新间隔 | 日志中每次 `planes` 开始距上一次 `refresh done` 至少 180 s |
| 无故障 | 全程没有 `fault`、`display stopped`、`warn refresh_fast` |

问用户（只用文字，不要照片）：

- **Q1**（第一次仪表盘刷新后）：现在屏幕是哪一种？
  - A. 白底黑字的仪表盘：顶部黑条里有白色时间和 `ONLINE`，左右两栏标题下面各有一条红/黄细线
  - B. 整屏红色或黄色
  - C. 还是黑 / 红黄 / 白三个色块（校准图）
  - D. 还是开机画面（`Waiting for host...`）
  - E. 其他（请描述）

  另外请写下左上角显示的时间。
- **Q2**（断线后的刷新完成后）：右上角是否变成红/黄底白字的 `OFFLINE`，其他内容还在？（是 / 否，请描述）
- **Q3**（恢复后的刷新完成后）：右上角是否变回 `ONLINE`？左上角时间现在显示几点几分？

Q1 选 A、Q2 答是、Q3 答是且时间是新的，才算正式仪表盘通过。

## 6. 停止条件

出现任何一条就停止：停掉主机，不复位，不上传其他固件，不轮试 profile 或极性。把日志和用户回答交回负责人。

- 出现 `DIAG epd fault ...`、`DIAG display stopped` 或 `warn refresh_fast`。
- `config` 行不是 `profile=v2_old path=v2_old ry_invert=0`，或 `fw` 行不是 `version=1.1.0 test_pattern=0`，或没有 `fw` 行（说明不是正式固件）。
- `planes` 行的 `ry_color_px` 和 `ry_sent_zero_bits` 不相等。
- §3.3 的 90 s 内没有 `refresh done`，或有不止一组 `planes`/`refresh done`。
- 计划外出现 `READY` 或启动乱码（板子意外重启）。
- 两次刷新之间（`refresh done` 到下一个 `planes`）不足 180 s。
- 等待条件无法确认时，不要提前操作，按 §3.1 第 1 步的 600 s 规则处理，再做静默检查。不要把 600 s 换成 200 s。
- 用户回答不是预期答案。B 表示正式 env 和校准结果不一致，要先回报，不要自行改回 `auto_v2` 或 invert1。

## 7. P-29 没有做的（P-29 提交时的状态）

- 没有打开串口、复位、上传或轮刷。当时板上是 P-24 的校准固件（最后已知状态）。
- 没有实测正式仪表盘、数据更新、断线与恢复。这些后来由 P-32 执行，结果见“当前状态”。
- `docs/guide.md`、`docs/quickstart-42-tricolor.md`、`host/` 没有改。P-36 已按 P-32 结果整理这些文档。

## 附录：串口脚本

放在工作区的忽略目录运行，例如 `.venv\serial_watch.py`。需要 pyserial（`python -m pip install -r host\requirements.txt` 已包含）。脚本从不写数据。

```python
# serial_watch.py PORT SECONDS MODE   MODE = quiet | reset | listen
#   quiet : no reset; exits with PASS after SECONDS with no output (restarts on every line)
#   reset : one RTS reset, then log SECONDS
#   listen: no reset, log SECONDS
import sys, time, serial

port, secs, mode = sys.argv[1], float(sys.argv[2]), sys.argv[3]
def ts():
    t = time.time()
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) + ".%03d" % (t % 1 * 1000)

s = serial.Serial()
s.port, s.baudrate, s.timeout = port, 115200, 0.5
s.dtr = False; s.rts = False       # set before open: opening does not reset
s.open()
print(ts(), "opened", port, "DTR=False RTS=False, no data sent", flush=True)
if mode == "reset":
    s.rts = True; time.sleep(0.1); s.rts = False
    print(ts(), "single RTS reset", flush=True)
start = last = time.time()
try:
    while True:
        now = time.time()
        if mode == "quiet" and now - last >= secs:
            print(ts(), "quiet %.0fs: PASS" % secs, flush=True)
            break
        if mode != "quiet" and now - start >= secs:
            break
        line = s.readline().decode("utf-8", "replace").rstrip()
        if line:
            last = time.time()
            print(ts(), line, flush=True)
finally:
    s.close()
    print(ts(), "closed", flush=True)
```

用法（仓库根目录，PowerShell）：

```powershell
python .venv\serial_watch.py COMx 255 quiet  | Tee-Object .venv\prod-quiet.log    # §3.1 第 2 步
python .venv\serial_watch.py COMx 90 reset   | Tee-Object .venv\prod-boot.log     # §3.3
python .venv\serial_watch.py COMx 420 listen | Tee-Object .venv\prod-offline.log  # §4.2
```

日志里有本机统计，放在忽略目录，不入 Git。
