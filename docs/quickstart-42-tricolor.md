# 4.2 寸三色墨水屏：最短使用指南

适用：微雪 e-Paper ESP32 Driver Board + 4.2 寸 400×300 三色屏（黑白红或黑白黄）。这台设备已经确认过，**不需要再查型号、交照片、订单截图或型号证据**；普通使用按本文，黑白屏看 [guide.md](guide.md)。

## 当前状态（记录日期 2026-10-28，时间为阿德莱德 UTC+10:30）

- 板上**最后已知**是正式三色固件 **1.1.0**，env `waveshare_esp32_42tri`，参数 `v2_old`、`RY_INVERT=0`、`TEST_PATTERN=0`。
- P-32 在 2026-10-28 得到用户文字反馈：Q1 白底黑字仪表盘、Q2 断线后 `OFFLINE` 且数据保留、Q3 恢复 `ONLINE`。
- 用户只接受 **P-32 报告与异常交接**，**不是整体功能验收通过**。三个证据缺口保留：现场 stats 快照未留存、09:49 左右一次离线刷新无日志、Q3 的时间回答只能推断对应哪次刷新。
- 主机已在 2026-10-28 12:30:38 退出，最后已知刷新是 12:29:30；停止后的离线刷新没有日志，见 [最终交接](tricolor-final-handoff.md)。

## 1. 最短路径

1. 需要重烧时，只构建并上传正式 env `waveshare_esp32_42tri`（§3）。板上已经是 1.1.0 且画面正常时，不用重烧。
2. 在 `host` 目录列出串口，显式选一个 COM（§4）。
3. 启动主机，按正常节奏等待；主机约 10 秒发一次，屏幕从上次刷新**完成**起至少 180 秒才刷（§5）。
4. 停止时按 `Ctrl+C`，不要按 PID 强杀，不要拔 USB（§4.2）。
5. 出现红屏、无图文或其他异常：先停止，记录文字症状和日志，不要复位、重烧或轮试 profile（§6）。

## 2. 接线和开关

- 拔掉 USB 再插 24 针 FPC；排线插到底，压好卡扣。只需要这一根 FPC，不接杜邦线，不给屏另接 5V。
- 2 号开关（USB 转串口供电）拨 **ON**；OFF 时电脑认不到 COM 口，也不能上传。
- 1 号开关（A/B，切换适配不同屏的电阻档）保持当前状态，不要为了试颜色来回拨。
- 驱动板引脚固定：SCK=13、DIN=14、CS=15、DC=27、RST=26、BUSY=25，不需要自己接线。
- 设备管理器里应有一个 `COMx`（CH343 或 CP2102），没有黄色感叹号。看不到时先查 2 号开关、换能传数据的 USB 线，再按串口芯片装驱动。

## 3. 构建和上传：只用正式 env，单目标

在仓库根目录执行。PlatformIO 装在仓库的忽略目录 `.venv` 时，先按 [联调交接 §1.1](tricolor-production-handoff.md#11-构建与上传命令仓库根目录windows-powershell) 设置 `PYTHONPATH` 和 `PLATFORMIO_CORE_DIR`；没有 `.venv` 时按同一节安装一次。不要借用其他工作树的 `.venv` 或日志。

```powershell
$env:PYTHONPATH = "$PWD\.venv\tools"
$env:PLATFORMIO_CORE_DIR = "$PWD\.venv\pio"
python -m platformio run -d firmware -e waveshare_esp32_42tri
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COMx
```

- `COMx` 换成 §4 当场选出的端口。每次只构建/上传 `waveshare_esp32_42tri` 这一个目标；不要列多个 `-e`，不要上传其他 env，不要轮试 profile 或极性。
- 上传前关掉主机和串口监视器；同一个串口同一时间只能由一个程序打开。
- 上传会自动复位并触发一次开机全刷。人工上传/复位按 [交接 §3.1](tricolor-production-handoff.md#31-上传前的等待)：有最后一次上传/复位之后的 `refresh done` 日志时，从该完成时刻起等 **200 秒**；没有这条日志时，从那次上传结束或复位时刻起等 **280 秒**；状态不明或可能还有待刷新时，停发后等 **600 秒**。固件的 180 秒只是最小刷新间隔，不是人工等待值。日常不需要手动复位；§6.1 只是把同一规则放到诊断场景说明。
- 开机日志应出现 `DIAG epd config profile=v2_old path=v2_old ry_invert=0`、`DIAG fw version=1.1.0 test_pattern=0`。出现 `test_pattern=1` 说明是校准构建，不是正式固件。

**已接受的产物**：P-32 实际上传的 `firmware.bin` 是 351168 B，完整 SHA-256：

```text
ecd7b9c3aff76e611d6c79bbaa6f063306e9f5d533d409969b5b1fd332c74c1a
```

用户已接受这个产物。它和 P-29 记录的 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511` **不同**；两者不是逐字节相同的文件。原因是依赖版本没有锁定，最可能是重建时解析到了较新的库。以开机 `fw`/`config` 行和实际上传的 SHA 为准，不要声称两者相同。

## 4. Windows 主机：选串口、启动、停止、诊断

在 `host` 目录执行：

```bat
python -m pip install -r requirements.txt
python epaper_host.py --list-ports
python epaper_host.py --port COMx --log host.log
```

也可以把最后一条换成 `run_host_tricolor.bat --port COMx --log host.log`。`--list-ports` 只枚举，不打开、不发送；只有一个候选时可以自动选，有多个候选时必须显式 `--port`，不会批量试发。显式指定后如果拔插导致 COM 号变化，要用新端口重启。

### 4.1 诊断

```bat
run_host_tricolor.bat --port COMx --once      :: 发 ping 和一条 stats 后退出
python epaper_host.py --dry-run --once         :: 不打开串口，只检查采集和 JSON
```

`--once` 退出码：收到 ping 和 stats 的 `OK` 为 0；超时、`ERR` 或断线为 2；等待中被 `Ctrl+C` 中断为 130。批处理在非零退出时会 `pause`，`Ctrl+C` 时还会问 `Terminate batch job (Y/N)?`（选 `Y`）；要直接拿退出码，改用 `python epaper_host.py ...`。`OK` 只表示消息已收到，不表示屏幕刷新完成。

### 4.2 正常停止

- 常驻模式在主机窗口按 **Ctrl+C**；批处理询问时选 `Y`。主机会打印 `bye`，随后在 `finally` 里关闭串口。
- **不要按历史 PID 强杀进程。** 需要受控停止时，`tools/host_runner.py` 用 `--stop-file` 触发 `KeyboardInterrupt`；停止标记必须对应**正在运行的 runner** 及其实际 stop 路径，不能在新工作区随手建一个同名文件就宣称停了。
- 不要拔 USB。拔 USB 会断电重启，是另一种设备操作。
- 停止只表示不再发送 stats；屏幕可能还有一次离线刷新。串口关闭不等于屏幕刚好完成刷新；没有日志就是未观测。

## 5. 正常要等多久

- **主机发送**：默认 `interval=10` 秒，每 10 秒采样并发送一条 stats。这是主机频率，不是屏幕刷新频率。
- **屏幕刷新**：由三色固件控制，`EPD_TRI_MIN_REFRESH_MS=180000`，从**上一次刷新完成**起算至少 180 秒，不是从收到消息起算，也不是每 10 秒刷一次。
- 上传/复位后的开机全刷约 20 多秒；开机画面完成后，第一次仪表盘还要等满 180 秒再加一次刷新时间，通常约 3 分钟，慢的时候接近 4 分钟。这是正常等待，不要因为屏幕暂时没变就复位或重刷。
- 串口只有 `READY`/`OK`/`ERR` 和 `DIAG` 行，没有 `BUSY` 回复。`READY` 只表示启动，`OK` 只表示收件，`DIAG epd refresh done` 只表示驱动报告完成；都不能证明像素、颜色或图文正确。

## 6. 出现异常：先停止，再留文字和日志

如果屏幕整屏红/黄、没有图文，或显示与预期不符：

1. 按 §4.2 停止主机，不要继续反复发送。
2. 不要自行复位、重刷、改 profile/极性，也不要逐个试 `v2_new`/`v2_old`/`bc_v1` 或校准 env。本任务不追加实测；需要补验证时由 Leader 另行协调。
3. 用文字记录：屏幕现象（整屏颜色、有无文字、第三色在哪里、是否闪一下后停住）、发生时间、所用 COM、板上是正式还是校准 env、主机窗口或日志的最后几行。**不需要照片，也不需要重新检查型号。**
4. 保留 `--verbose --log host.log` 生成的日志；日志可能含机器统计和 token 信息，按隐私数据对待，不要公开上传。
5. 把文字和日志交回负责人，按 [最终交接](tricolor-final-handoff.md) 和 [P-32 报告](tricolor-production-bringup.md) 的边界处理。

### 6.1 仅联调任务适用：诊断等待

**下面只适用于联调/诊断任务；普通用户上传按 §3 的 200/280/600 秒，不按这里的 P-32 历史 300 秒。** 联调任务不要在普通使用中套用这些数字，也不要在本任务之外擅自追加设备操作。

- 停发后状态不明，或不确定有没有程序发过数据：停发起等 **600 秒**，再做 255 秒静默检查（规则和脚本见 [联调交接 §3.1](tricolor-production-handoff.md#31-上传前的等待)）。
- 上传后没有 `refresh done` 日志：P-32 当时从上传结束起等 **300 秒**。P-35 起交接改为 **280 秒**；有完成日志时从完成起 **200 秒**。以 [交接 §3.1](tricolor-production-handoff.md#31-上传前的等待) 为准。
- 等待期间不打开串口、不启动主机；中途又发过数据或复位过，重新计时。校准 env `waveshare_esp32_42tri_calib` 只用于联调诊断，不是日常固件。

## 7. 正式 env、通用默认和校准 env 的区别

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

## 8. 证据边界和交付

- P-32 记录日期 2026-10-28，所有时间均为阿德莱德 UTC+10:30。
- **通过的部分**：正式固件身份（1.1.0、v2_old、ry_invert=0、test_pattern=0）；Q1 正式仪表盘图文和颜色；Q2 断线 `OFFLINE` 且数据保留；Q3 恢复 `ONLINE`。这些都有用户文字依据。
- **未满足/未证明**：
  1. 现场发出的 stats 快照没有留存；主机只记录 `board: OK`，没有记录 JSON。
  2. 09:49 左右有一次离线刷新没有监听日志，前后间隔不能用日志证明；其他间隔也只能按秒级时间戳给范围。
  3. Q3 的时间回答在 10:34:02–10:34:24 的刷新窗口内，只能推断对应这次刷新，不能严格对应到完成帧。
- 因此不能写成“最新数据已全部验证”“所有刷新间隔已证明”或“整体功能已验收”。P-32 原报告 [tricolor-production-bringup.md](tricolor-production-bringup.md) 保留历史，不抹掉这些缺口。
- 主机已在 12:30:38 退出；最后已知刷新 12:29:30。之后的离线刷新没有日志，见 [最终交接](tricolor-final-handoff.md)。
- 安装设置、受控联调步骤和停止条件见 [P-29 联调交接](tricolor-production-handoff.md)；本页只保留最短日常用法。P-29 里“板上仍是校准固件/正式仪表盘未验证”是 2026-10-28 当时的状态，已被 P-32 更新；以本页和 [最终交接](tricolor-final-handoff.md) 为准。

## 9. 最短检查清单

- [ ] 只构建/上传 `waveshare_esp32_42tri`；上传前关掉主机和串口监视器。
- [ ] 普通上传/复位按 §3 的 200/280/600 秒，不用固件 180 秒当人工等待；联调诊断另见 §6.1。
- [ ] `--list-ports` 后显式指定一个 COM；多个候选不自动试发。
- [ ] 正常等待主机约 10 秒发送、屏幕从完成起至少 180 秒刷新的差异；不因暂时没变而复位。
- [ ] 停止用 `Ctrl+C` 或对应的 runner stop 文件；不按 PID 强杀，不拔 USB。
- [ ] 异常时只留文字症状和日志；不重烧、不复位、不轮刷，不需要照片或型号。
