# 4.2 寸三色墨水屏：上手入口

适用：微雪 e-Paper ESP32 Driver Board + 4.2 寸 400×300 三色屏（黑白红或黑白黄）。黑白屏请看 [guide.md](guide.md)。

这台设备已经确认，不需要重新查型号、交照片、订单截图或型号证据。

## 当前状态（记录日期 2026-10-28，时间为阿德莱德 UTC+10:30）

**结果：正式三色固件已在本项目这块屏上显示出正式仪表盘，但整体功能还没验收。**

| 层次 | 状态 | 依据 |
|---|---|---|
| 软件 | 通过审核。正式固件 1.1.0，env `waveshare_esp32_42tri`，`v2_old` / `RY_INVERT=0` / `TEST_PATTERN=0` | P-29（已审核） |
| 校准图实屏 | 用户文字反馈“黑红黄，显示正常” | P-24，[复测记录](tricolor-red-screen-retest.md) |
| 正式仪表盘实屏 | 用户文字反馈：Q1 白底黑字仪表盘；Q2 断线后右上角 `OFFLINE`、数据保留；Q3 恢复 `ONLINE` | P-32 |
| P-32 报告 | 审核通过（用户 2026-10-28 05:23 UTC 决定仅通过报告与异常交接） | P-32 用户决定和报告审核评论 |
| P-32 验收范围 | 未整体验收。2026-10-28 05:23（UTC）用户决定：仅通过报告与异常交接，不是整体功能验收通过 | P-32 用户决定和验收评论 |
| 固定示例实屏 | P-33 进行中，实屏确认未完成。图文、布局和颜色待确认 | P-33 |
| 合并 | P-32 已合并到 main（`1d007fe`，2026-10-28），见 [报告](tricolor-production-bringup.md)。P-37 已审核通过，尚未合入 main；本修复待审核、合并 | git 记录 |

**仍是缺口（P-32 接受为缺口，不是已证实）：**

- 现场发出的 stats 快照没有留存。
- 部分刷新间隔没有被日志完全证明：09:49 左右有一次离线刷新没有串口日志。
- Q3 用户报的时间与哪一次刷新完成对应，只是推断。

**已决定的事项（2026-10-28 05:23 UTC，用户在 P-32 决定）：**

- 用户已接受重建 bin。P-32 实际烧录的是本地重建的 bin，SHA-256 `ecd7b9c3aff76e611d6c79bbaa6f063306e9f5d533d409969b5b1fd332c74c1a`（351168 B），与 P-29 的 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511` 不同，不是逐字节相同的产物。依赖未锁定，最可能是重建时解析到了较新的库；新构建不保证复现该 SHA。
- 用户决定正常停止主机。P-37 在 2026-10-28 15:57 左右核对时，主机已退出，未另建 stop 文件；日志末行为 12:30:38 `bye`，最后已知刷新为 12:29:30。退出原因和串口关闭没有独立日志，停止后的离线刷新未观测。这是当时的记录，本任务没有重新核对进程或设备，见 [最终交接](tricolor-final-handoff.md)。

整屏红色是 P-20（2026-10-28）的历史结果，原因和复测见 [诊断文档](tricolor-red-screen-diagnosis.md)，不是当前状态。

## 先读哪份

| 你要做什么 | 读哪份 |
|---|---|
| 日常使用：烧录、运行、停止 | 本文 |
| 停机记录、已接受产物和未验收范围 | [最终交接](tricolor-final-handoff.md) |
| P-32 正式仪表盘联调报告（历史） | [tricolor-production-bringup.md](tricolor-production-bringup.md) |
| 不接真实数据，先看仪表盘壳子 | 本文 §3.1，详细见 [dashboard-shell-demo.md](dashboard-shell-demo.md) |
| 受控联调：上传前后等待、抓日志、断线恢复、停止条件 | [tricolor-production-handoff.md](tricolor-production-handoff.md)（唯一的完整设备流程） |
| 固件参数、协议、诊断行 | [firmware/README.md](../firmware/README.md) §9 |
| 主机参数、配置、退出码 | [host/README.md](../host/README.md) |
| 历史记录（当时状态，不改） | [hardware-bringup-42tri.md](hardware-bringup-42tri.md)、[tricolor-red-screen-diagnosis.md](tricolor-red-screen-diagnosis.md)、[tricolor-red-screen-retest.md](tricolor-red-screen-retest.md)、[local-board-manual-review.md](local-board-manual-review.md)、[local-demo-review.md](local-demo-review.md) |

## 1. 准备

### 1.1 接线和开关

- 拔掉 USB 再插 FPC。24 针排线插到底，压好卡扣。只要这一根 FPC，不接杜邦线，不给屏另接 5V。
- 2 号开关拨 **ON**。OFF 时电脑认不到 COM 口。
- 1 号开关（A/B，切换适配不同屏的电阻档）保持当前位置，不要为试颜色来回拨。
- 设备管理器里应有一个 `COMx`（CH343 或 CP2102），没有黄色感叹号。看不到时：查 2 号开关，换能传数据的 USB 线，再装 CH343/CP2102 驱动。

### 1.2 构建和上传（只用正式 env）

板上最后已知是正式固件 1.1.0；已经是正式固件且画面正常时，不需要重新上传。

在仓库根目录执行（`COMx` 换成 §2 选出的端口）：

```bat
pio run -d firmware -e waveshare_esp32_42tri
pio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COMx
```

- PlatformIO 装在工作区 `.venv\` 时，先按 [联调交接 §1.1](tricolor-production-handoff.md#11-构建与上传命令仓库根目录windows-powershell) 设置环境变量，再用 `python -m platformio ...`。
- 每次只上传 `waveshare_esp32_42tri` 一个目标。不要列多个 `-e`，不要轮试 profile 或极性。
- 上传前关掉主机和串口监视器。
- **人工上传/复位规则**：采用 [交接 §3.1](tricolor-production-handoff.md#31-上传前的等待) 的 200/280/600 秒计时规则，详见 §5.2。只有确定从未收过主机数据时，才按完成日志等 200 秒，或无日志从上传结束/复位起等 280 秒；发过数据、可能有待刷新或状态不明时，停发起等 600 秒。180 秒只是固件最小刷新间隔，不是人工等待值。日常不需要手动复位。
- 开机日志应有 `DIAG fw version=1.1.0 test_pattern=0`。`test_pattern=1` 是校准构建。

## 2. 选串口

在 `host` 目录执行：

```bat
python -m pip install -r requirements.txt
python epaper_host.py --list-ports
```

- `--list-ports` 只列出端口，不打开、不发送、不复位。
- 只有一个候选：用它。
- 有多个候选，或 COM 号和上次不同：拔下板子 USB 再列一次，插回再列一次，新出现的就是板子。拔插会让板子重启并刷新一次，之后按 §4 等待。
- 认不出唯一目标就停下，不要猜。COM3 只是历史记录，不要直接沿用。
- 同一个串口同一时间只能一个程序打开。真实采集主机和固定示例不能同时运行。

## 3. 运行

两条路二选一。

### 3.1 固定示例（不采集真实数据）

用固定数值显示仪表盘壳子，顶部显示 `DEMO 12:34`。只需要 pyserial。

```powershell
python -S host/dashboard_demo.py --dry-run          # 不接板，只打印一条 JSON
python host/dashboard_demo.py --list-ports
python host/dashboard_demo.py --port COMx --log dashboard-demo.log
```

在仓库根目录执行。按 **Ctrl+C** 停止。示例数值和预期区域见 [dashboard-shell-demo.md](dashboard-shell-demo.md)。实屏效果还没确认（P-33 进行中）。

### 3.2 真实采集

采集 CPU、内存、磁盘、网速、GPU 和 token 用量。在 `host` 目录执行：

```bat
run_host_tricolor.bat --port COMx
```

- 等价命令：`python epaper_host.py --port COMx`。要可靠读取退出码时用这条。
- 留日志：加 `--verbose --log host.log`。日志含本机统计和 token 信息，不要公开。
- 一次诊断：`python epaper_host.py --port COMx --once`。退出码 0 = 收到 ping 和 stats 的 `OK`；2 = 超时、`ERR` 或断线；130 = 等待中被 Ctrl+C。
- 不接板自检：`python epaper_host.py --dry-run --once`（不打开串口）。
- 更多参数见 [host/README.md](../host/README.md)。

## 4. 等待

- 主机约每 10 秒发一次数据。这是发送频率，不是刷新频率。
- 屏幕由固件控制：内容变了，并且距上一次刷新**完成**满 180 秒，才全刷一次，只画最新数据。
- 上传或复位后，开机画面约 20 多秒刷完。第一次仪表盘还要再等约 3 分钟，慢时接近 4 分钟。这是正常的，不要复位或重刷。
- 主机停发 60 秒后，固件判为离线。下一次允许刷新时，右上角显示红/黄底白字 `OFFLINE`，数据保留。主机恢复后，下一次刷新变回 `ONLINE`。
- `OK` 只表示收到消息。`DIAG epd refresh done` 只表示驱动报告刷新完成。都不能证明画面正确，画面要用眼睛看。

## 5. 停止和排障

### 5.1 停止

- 在运行窗口按 **Ctrl+C**。批处理问 `Terminate batch job (Y/N)?` 时选 `Y`；出现 `Press any key` 时按任意键。
- 不要拔 USB 来停止。拔 USB 会让板子重启并刷新一次。
- 受控 runner 用 `tools/host_runner.py --stop-file` 正常停止；停止标记必须对应正在运行的 runner 和实际 stop 路径，不按历史 PID 强杀，也不在新工作区随手建同名文件。
- `bye` 在 `finally` 关闭串口之前打印。停止只表示不再发送，屏幕可能还有一次离线刷新；串口关闭不等于刷新完成，没有日志就写未观测。

### 5.2 画面异常时

出现整屏红/黄、没有图文、缺区、裁切、颜色不对，或日志出现 `DIAG epd fault`、`DIAG display stopped`：

1. Ctrl+C 停止主机，不要继续发送。
2. 不要复位、重刷、改 profile/极性，不要烧校准 env。
3. 用文字记下：屏幕现象、时间、COM 口、板上固件（看 `DIAG fw` 行）、主机最后几行日志。**不需要照片。**
4. 交给负责人，按 [最终交接](tricolor-final-handoff.md) 保留未验收范围；需要补验证时由 Leader 另行协调。本任务不追加实测。联调任务按 [联调交接 §6 停止条件](tricolor-production-handoff.md#6-停止条件) 处理。

**人工上传/复位的等待（普通使用也适用）**：完整计时依据见 [联调交接 §3.1](tricolor-production-handoff.md#31-上传前的等待)。摘要：

| 板上状态 | 下一次上传/复位前至少等待 |
|---|---|
| 确定从未收过主机数据，有**最后一次上传/复位之后**的 `DIAG epd refresh done` 日志 | 从该行时刻起 **200 秒** |
| 确定从未收过主机数据，没有这行日志 | 从上传结束或复位时刻起 **280 秒**（1 + 75 + 200，取 280）。75 秒中的平面发送耗时是估计值，没有实测上限 |
| 收过主机数据、可能还有待刷新，或分不清状态 | 停掉所有主机后，从停发起 **600 秒**，受控联调再做 255 秒静默检查 |

交接 §3.1 的适用范围段仍保留 P-36 的“日常 180 秒”说法；本页按 P-37 已审核的修正统一采用上表人工等待值。等待期间不打开串口、不启动主机；中途又发过数据或复位过，重新计时。诊断脚本和静默检查只由联调任务执行。

固件自己的规则不变：刷新完成后至少 180 秒才刷新下一次。P-35（2026-10-28）前联调按 300 秒执行，P-24 和 P-32 的历史记录保留当时的 300 秒。

## 6. 正式 env、通用默认和校准 env

| | 正式 `waveshare_esp32_42tri` | 校准 `waveshare_esp32_42tri_calib` | 通用默认（`config.h`） |
|---|---|---|---|
| 用途 | 日常构建/上传 | 红屏受控诊断，不是日常固件 | 其他三色屏的编译默认值 |
| 版本 | `1.1.0` | `1.1.0` | `1.1.0` |
| 驱动路径 | 固定 `v2_old`（`EPD_TRI_PROFILE=2`） | 固定 `v2_old`（`EPD_TRI_PROFILE=2`） | `auto_v2`（`EPD_TRI_PROFILE=0`） |
| RY 极性 | `RY_INVERT=0` | `RY_INVERT=0` | `RY_INVERT=1` |
| 开机画面 | 正常开机画面（`TEST_PATTERN=0`） | 三色块校准图（`TEST_PATTERN=1`） | 正常开机画面（`TEST_PATTERN=0`） |
| 谁操作 | 用户按本文使用 | 联调任务按诊断文档执行 | 不作为本设备的日常入口 |

- **正式 env 不是 `auto_v2`，也不是 `invert=1`。** 它在 `firmware/platformio.ini` 里用 `-D` 覆盖了 `config.h` 第 4 节的通用默认值；通用默认仍保留给其他三色屏。
- 这两套不是让用户轮刷的候选列表。不要用 `EPD_TRI_PROFILE=1/2/3` 自己试，也不要改极性试色。
- 来源：`firmware/platformio.ini` 的 `waveshare_esp32_42tri` / `waveshare_esp32_42tri_calib`；`firmware/include/config.h` 第 4 节；`firmware/README.md` §9。


## 7. 来源

- 固件：`firmware/platformio.ini` 两个三色 env；`firmware/include/config.h` 第 4 节；P-29 提交 `1280acd`，交接修订 `9a00612`，合并 `5a9bc03`。P-29 bin SHA-256 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511`。
- 主机：`host/epaper_host.py`、`host/run_host_tricolor.bat`、`host/dashboard_demo.py`（P-31，`72450d0`）。
- 等待规则：P-35 提交 `180b2e6`，P-34 验收通过。
- 实屏反馈：P-24（校准图）、P-32（正式仪表盘 Q1–Q3）。P-32 的 [报告](tricolor-production-bringup.md) 和采集脚本已合并到 main（`1d007fe`）。P-37 的 [最终交接](tricolor-final-handoff.md) 保留停机记录和证据边界。
