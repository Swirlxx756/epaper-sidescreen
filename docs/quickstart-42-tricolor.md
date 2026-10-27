# 4.2 寸三色墨水屏：当前最短上手与排障指南

> 适用：Waveshare e-Paper ESP32 Driver Board + 4.2 寸 400×300 三色屏（黑白红或黑白黄）。本文替代旧版“型号未知”上手指南（P-25）。
>
> **不再要求照片、订单截图或型号证据才能继续**，也不再把“只支持黑白 / 三色尚未适配”当作现状。
>
> **当前实屏状态：三色固件、Windows 主机入口和红屏诊断已交付；截至 2026-10-28（联调记录日期），最近一次用户实屏反馈仍是“整屏红色，没有图文”，生产仪表盘画面尚未验收。** 本文是当前状态的最短操作指南，不是实屏通过证明。证据边界见 [联调记录](hardware-bringup-42tri.md) 和 [诊断文档](tricolor-red-screen-diagnosis.md)。

## 1. 最短路径

1. 断电插好 24 针 FPC，2 号开关拨 ON，1 号开关保持现状。
2. 只构建并上传正式三色 env `waveshare_esp32_42tri`。
3. 在 Windows 的 `host` 目录列出串口，显式选择一个 COM。
4. 启动三色主机，按正常节奏等待；不要用串口 `OK`、`DIAG epd refresh done` 或 BUSY 引脚状态判断画面。
5. 若仍是红屏/无图文：停止主机，保留文字症状和日志，不要轮刷 profile，按 [诊断文档 §4](tricolor-red-screen-diagnosis.md#4-复测方案交给-61te) 交给联调任务。

## 2. 接线和开关

- 拔掉 USB 再插 FPC；24 针排线插到底并压好卡扣。只需要这一根 FPC，不需要 8 根杜邦线，也不要同时接 ESP32-S3 转接板或给屏另接 5V。
- 2 号开关（USB 转串口供电）必须拨到 **ON**；OFF 时电脑认不到 COM 口，也不能上传。
- 1 号开关（A/B 波形档）保持当前状态。不要为了“试 B/C 或 V1/V2”来回拨；档位和排线由硬件联调任务核对。
- 驱动板引脚固定：SCK=13、DIN=14、CS=15、DC=27、RST=26、BUSY=25；不需要自己接线。
- 设备管理器应出现一个 `COMx`（CH343 或 CP2102，按板子版本），且没有黄色感叹号。若看不到 COM 口，先确认 2 号开关、换一根能传数据的 USB 线，再按板上的串口芯片装 CH343/CP2102 驱动。

## 3. 构建和上传：只用正式 env，单目标

在仓库根目录执行（`COM5` 换成设备管理器里的实际端口）：

```bat
python -m platformio run -d firmware -e waveshare_esp32_42tri
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM5
```

- 每次只构建/上传 `waveshare_esp32_42tri` 这一个目标；不要一次列多个 `-e`，也不要用不带 `-e` 的全量上传。
- 上传会自动复位并触发一次开机全刷；必须距上一次刷新**完成**满 180 秒，且不要在上一次刷新进行中上传。日常使用不需要手动复位。**这是普通用户重刷正式 env 的规则；第 6 节表中的 600/300 秒只用于联调任务执行诊断 §4 的受控复测，不适用于这里的日常上传。**
- 上传前关掉主机程序和串口监视器；同一个串口同一时间只能由一个程序打开。
- 如果 `pio` 已在 PATH，`pio run -d firmware -e ...` 与上面的 `python -m platformio ...` 等价。

## 4. Windows 主机：启动、一次诊断、退出、选串口

在 `host` 目录执行：

```bat
python -m pip install -r requirements.txt
python epaper_host.py --list-ports
run_host_tricolor.bat --port COM5
```

- `run_host_tricolor.bat` 只是转发到 `run_host.bat`；`run_host.bat` 在退出码非 0 时会 `pause`，Ctrl+C 时 cmd 还会询问 `Terminate batch job (Y/N)?`（选 `Y`）。**需要可靠读取退出码时，改用 `python epaper_host.py ...`。**
- `--list-ports` 只枚举，不打开、不发送。只有一个候选时程序可以自动选；有多个候选时必须显式 `--port`，不会批量试发。显式指定端口后，如果拔插导致 COM 号变化，需要用新端口重启。
- 常驻模式约每 10 秒采样发送一次，按 **Ctrl+C** 退出（返回 0；批处理确认见上）。
- 一次诊断（发 ping 和一条 stats 后自行退出）：

```bat
run_host_tricolor.bat --port COM5 --once
```

`--once` 退出码：收到 ping 和 stats 的 `OK` 为 0；超时、`ERR` 或断线为 2；等待中被 Ctrl+C 中断为 130。`OK` 只表示消息已收到，不表示屏幕刷新完成。用批处理跑 `--once` 时，非零退出会停在 `Press any key`，Ctrl+C 还会出现 `Terminate batch job (Y/N)?`；要直接拿到 0/2/130，请改用 `python epaper_host.py --port COM5 --once`。

- 不接硬件的采集自检（不打开串口）：

```bat
python epaper_host.py --dry-run --once
```

返回 0 只表示本次采集和输出完成，同样不代表实屏。

- 需要留日志时，从启动起就加：

```bat
run_host_tricolor.bat --port COM5 --verbose --log host.log
```

日志可能包含机器统计和 token 信息，按隐私数据处理。

## 5. 正常要等多久

- **主机采样/发送**：默认 `interval=10` 秒，持续发送最新 stats；这是主机频率。改小 `--interval` 只会让主机发得更勤，不会让屏幕提前刷新。
- **屏幕刷新**：由三色固件控制，正式 env 默认 `EPD_TRI_MIN_REFRESH_MS=180000`，从**上一次刷新完成**起算至少 180 秒，不是从收到消息起算，也不是每 10 秒刷一次。
- 上传/复位后的开机全刷约 20 多秒；开机画面完成后，第一次仪表盘还要等满 180 秒再加一次刷新时间，通常约 3 分钟，慢的时候接近 4 分钟。这是正常等待，不要因为屏幕暂时没变就复位或重刷。
- 串口只有 `READY`/`OK`/`ERR` 和 `DIAG` 行，没有 `BUSY` 回复。`READY` 只表示启动，`OK` 只表示收件，`DIAG epd refresh done` 只表示驱动报告完成；`BUSY` 是驱动等待面板的 BUSY 引脚/忙状态，不是串口输出，也不能证明像素、颜色或图文正确。

## 6. 出现红屏/无图文：停止并留证

如果屏幕整屏红/黄、没有图文：

1. 在主机窗口按 **Ctrl+C** 停止发送（批处理询问 `Terminate batch job (Y/N)?` 时选 `Y`；出现 `Press any key` 时按任意键）；不要继续反复发送。
2. 不要自行复位、重刷、改 profile/极性，也不要逐个试 `v2_new`/`v2_old`/`bc_v1` 或校准 env。当前红屏排查的设备操作由联调任务执行。
3. 用文字记录：屏幕现象（整屏红/黄、有无文字、有无第三色）、发生时间、所用 COM、烧的是正式 env 还是诊断 env、主机窗口或日志里的最后几行。**不需要照片。**
4. 保留 `--verbose --log host.log` 生成的日志；若启动时没加，下次复现时加上即可。日志可能含隐私数据，不要公开上传。
5. 把上述文字和日志交给联调任务，按其流程处理：[诊断文档 §4 复测方案](tricolor-red-screen-diagnosis.md#4-复测方案交给-61te)。

### 6.1 仅联调任务适用：诊断 §4 的 600/300 秒等待

**下面的 600/300 秒只适用于联调任务执行诊断 §4 的受控复测，不是普通用户日常重刷正式 env 的规则；普通用户上传仍按第 3 节的 180 秒。** 这些设备操作由联调任务执行，用户不要自己按这张表复位或重刷。

| 联调复测时的板上状态 | 上传或复位前至少等待 |
|---|---|
| 旧固件或当前正式 env（包括已经收过主机数据的固件） | 停掉所有主机后，从停发时刻起 **600 秒** |
| 已烧新 calib 固件，且确定从未收到主机数据 | 从最近一次上传/复位起 **300 秒** |
| 联调任务分不清是哪种 | 按 **600 秒** 处理 |

这里不使用早期版本的 240 秒。等待期间不要打开串口；中途又发过数据就重新计时。校准 env `waveshare_esp32_42tri_calib` 只用于联调任务的一次受控复测，不是日常固件；用户不需要自己轮刷。

## 7. 正式 env 和诊断 env 的区别

| | 正式 `waveshare_esp32_42tri` | 诊断 `waveshare_esp32_42tri_calib` |
|---|---|---|
| 用途 | 日常构建/上传 | 红屏受控诊断，不是日常固件 |
| 驱动路径 | `auto_v2`（`EPD_TRI_PROFILE=0`） | 固定 `v2_old`（`EPD_TRI_PROFILE=2`） |
| RY 极性 | `ry_invert=1`（默认） | 固定 `ry_invert=0` |
| 开机画面 | 正常开机画面 | 三色块校准图（`EPD_TRI_TEST_PATTERN=1`） |
| 谁操作 | 用户按本文使用 | 联调任务按诊断 §4 执行 |

- 这两套不是同一个配置，也不是让用户轮刷的候选列表。
- 不要用 `EPD_TRI_PROFILE=1/2/3` 自己试；`auto_v2` 只按厂商规则在新/旧 V2 路径间二选一，不能识别型号或红/黄色，`bc_v1` 也不自动。
- 默认值来源：`firmware/include/config.h` 第 4 节（`EPD_TRI_PROFILE=0`、`EPD_TRI_V2_OLD_RY_INVERT=1`、`EPD_TRI_MIN_REFRESH_MS=180000`）；两个 env 定义在 `firmware/platformio.ini`。

## 8. 版本、命令来源与未验证项

- **代码基线**：`f714873`（P-21 合并后）。本任务只改文档，不改固件、主机实现、联调报告或诊断文档。
- **既有交付记录**：P-18 `2e5ea63`、P-19 `f8ab580`、P-20 `54b4da8`（实屏“整屏红色，没有图文”反馈来源）、P-21 `9c4343b`（诊断文档）。P-25 只整理文档，不改变这些交付。
- **固件/命令来源**：`firmware/platformio.ini` 的 `waveshare_esp32_42tri` / `waveshare_esp32_42tri_calib`；`firmware/include/config.h` 第 4 节默认值；`firmware/README.md` §9。P-18/P-21 的构建与模拟记录（P-18 最终 194 checks/0 failures、3 个 env；P-21 250 checks/0 failures、4 个 env）来自既有审核记录，本任务未重跑。
- **主机来源**：`host/epaper_host.py` 的 `--list-ports`、`--port`、`--once`、`--dry-run`、`--verbose`、`--log`；`host/run_host_tricolor.bat` 原样转发参数；`host/README.md`。P-19 的 19 项模拟测试来自既有审核记录，本任务未重跑。
- **当前已交付**：三色驱动、双平面绘制、全刷策略、Windows 主机入口，以及诊断构建和 `docs/tricolor-red-screen-diagnosis.md` 的 §4 复测方案。
- **仍未验证**：截至 2026-10-28（联调记录日期），最近一次实屏仍“整屏红色，没有图文”，生产仪表盘画面未验收；红屏根因、修复效果、实际颜色/第三色、最新快照在实屏上的显示均未证明。P-24 受控复测记录见 [红屏受控校准复测](tricolor-red-screen-retest.md)：P-24 已于 2026-10-28 07:56:54 上传校准 env，随后开始 300 秒无数据等待；截至该时间尚无最终实屏结论，板上可能是校准固件，联调未结束前用户不要上传正式 env，以免与联调冲突。本文不预判，也不把串口 `OK`、`refresh done` 或 BUSY 引脚状态当作画面通过。
- **后续同步点**：如果最终生产版本改了默认 profile/极性、开机画面、刷新间隔、env 名、主机命令/端口/退出码，或诊断 §4 的 600/300 秒等待规则，必须同步更新本文第 3–7 节、`host/README.md` 的 180 秒说明，以及本文的命令和链接。

## 9. 最短检查清单

- [ ] 断电插好 FPC；2 号开关 ON；1 号开关没有为试色改动。
- [ ] 只构建/上传 `waveshare_esp32_42tri`；上传前关掉主机和串口监视器。
- [ ] 普通上传/复位距上次刷新完成满 180 秒；联调任务的 600/300 秒规则另见 6.1。
- [ ] `--list-ports` 后显式指定一个 COM；多个候选不自动试发。
- [ ] 正常等待主机约 10 秒发送、屏幕至少 180 秒刷新的差异；不因暂时没变而复位。
- [ ] 红屏/无图文：Ctrl+C 停止，保留文字症状和日志，不轮刷，按诊断 §4 交联调任务。
