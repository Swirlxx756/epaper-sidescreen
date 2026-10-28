# 4.2 寸三色屏：最新快照与完整刷新窗口补证（P-40）

记录日期：2026-10-28。正文时间均为澳大利亚阿德莱德（UTC+10:30）；原始日志同时记录 UTC 和 `time.monotonic_ns`。本文只记录 P-40 的一次现场窗口。P-32 的三个历史缺口原样保留，见 §9。

修订：2026-10-28 按审核意见只改文字和表格，未重新采集；修正 `0.874 s` 的归因、`t0` 的定义，补充写入开始列和自检实际输出。

## 结论

- 2026-10-28 **16:34:11–16:37:50** 采集到一个连续、有效的完整窗口：前一帧 #1 完成 → 等待期发送 5 条不同 `stats`（p1–p5，均收到 `OK`）→ 目标帧 #2 开始并完成。
- 目标帧使用最后一条不同的 p5：`time=10-28 16:36`，`cpu=77`，`mem=66`。p5 在目标帧 `planes` 前 **30.884 s** 写完，前 **30.871 s** 收到 `OK`；目标帧开始后只发送字节相同的 p5，没有再发不同数值。
- 用户于 **16:57:24** 用文字回答：`10-28 16:36 77 确认显示正常和协议正常就可以停了。我之后会做ui设计`。时间与 CPU 两项和目标快照完全一致。
- 间隔：**前一帧完成 → 目标帧 `EpdTri::display()` 入口 `t0` 约 180.027 s**（用固件 `total_ms` 反推；日志没有 render 开始或 tick 的 `now`）。直接看“前一帧 done 行 → 目标帧 planes 行”是 **180.901 s**，多出的 **0.874 s** 是目标帧 `planes` 行之前的 `initPanel()` + 两次 `sendPlane()`。两次完成 **203.106 s**。≥180 s 由固件规则保证（`tick` 入口的 `now - lastDoneMs >= 180000`，`now` 在 render 之前取），日志只做一致性核对，**不是日志直接测得规则间隔**。
- 16:58:31 正常停止发送者：停止文件触发，`close_ok=true`，进程退出，之后没有 python/pythonw 进程。停发后没有另开监听器，离线刷新未观测。
- 本窗口补的是“最新快照对应”和“一个完整刷新窗口”的现场证据；它不补造 P-32 的旧日志，也不把旧 Q3 推断改成事实。

## 1. 当前目标、主机和端口

| 项 | 记录 |
|---|---|
| 本次核对 | 2026-10-28 16:30:15 左右（本机时区 `Cen. Australia Standard Time`，+10:30） |
| 主机进程 | `Get-CimInstance Win32_Process` 没有 `python.exe`/`pythonw.exe`，也没有 `epaper_host.py`、`host_runner.py`、`run_host*.bat` 或串口监视器；P-37 停止后没有主机在运行 |
| 端口 | `python host\epaper_host.py --list-ports` 只列出 `COM3  VID:PID=1A86:55D3  USB-Enhanced-SERIAL CH343 (COM3)`，唯一候选 `COM3` |
| PnP | P-40 执行时 `Win32_PnPEntity` 返回 `USB\VID_1A86&PID_55D3\5A36025528`，`Status=OK`。2026-10-28 17:11:04 再用 `Win32_PnPEntity` 和 `Get-PnpDevice` 复核：`USB-Enhanced-SERIAL CH343 (COM3)`，`Status=OK`，`Class=Ports`，`InstanceId` 同上。审核时的 PowerShell 查询报错说明该次查询未取得结果；本次复核只说明设备仍在 PnP，不改变现场窗口，也未重新采集 |
| 板卡依据 | 沿用用户已确认的板卡和 P-37 交接，不重新索要照片、型号或审批 |
| 板上固件（最后已知） | 正式 `waveshare_esp32_42tri`，1.1.0，`v2_old`，`RY_INVERT=0`，`TEST_PATTERN=0`；P-37 交接（提交 `19e5398`）记录 |
| 本次是否重烧/复位 | **没有**。P-40 只打开串口，未上传、未复位、未拔 USB、未改固件 |
| 运行期能确认的驱动参数 | 两帧 `planes` 行都是 `path=v2_old ... ry_invert=0`，`ry_color_px=720`、`ry_sent_zero_bits=720`（相等） |
| 运行期不能重复确认的 | 因为不复位，本次没有 `READY`/`DIAG fw`/`DIAG epd config` 行；`version=1.1.0`、`test_pattern=0` 只能引用 P-37 最后已知状态，不能写成本次重新验证 |

单一串口拥有者：PID 22712，`pythonw.exe`，WMI 脱离启动；打开前 `DTR=False`、`RTS=False`，打开后没有 `READY`、没有启动乱码、没有第二次打开。打开事件见原始日志第 2 行。

## 2. 工具、日志和自检

| 项 | 内容 |
|---|---|
| 采集/发送工具 | `tools/refresh_window_capture.py`（本次新增，42806 B，SHA-256 `C22DCCF051170E5A2E2C7A751FB278FE705553A4AE106E3385977C03AC771E67`）。同一进程、同一串口对象同时收发和记日志；不另开监听器 |
| 日志 | JSONL，一行一个事件；每个事件都有 `utc` 和 `mono_ns`；TX 保留完整 `frame`、SHA-256、字节数、写入开始/结束、写入结果；RX 保留原行、接收时间、解析字段；`OK` 按协议顺序 FIFO 对应到最早未确认的 TX |
| 字段日志 | `.venv/p40-window-20261028T163410.jsonl`，146450 B，SHA-256 `B7B9B41DEA68B5F7D286A92AB6E8093539C7DA293A418B82316F0019679D656C`；可读副本 `.venv/p40-window-20261028T163410.jsonl.log`，131300 B，SHA-256 `624FEA2B3CCF47C65BFEDD3B4F846D4AC31231F0CD8E4BBAEECDB3D9E3D2C82C` |
| 本次事件计数 | 134 TX、138 RX、2 个 `planes`、2 个 `refresh done`、1 个 `window_complete`；全部 134 条 TX 都有 `OK`（`unacked_tx_ids=[]`） |
| 工具自检 | `.venv/p40-tool-selftest.jsonl`，19213 B，SHA-256 `DF22092B7EB80EA65F0EC3F5A4997B3AA3C5B93BB5B92F58385DEB3C2C69D7D5`；stdout `.venv/p40-tool-selftest.stdout.txt`，420 B，SHA-256 `225F6E2AF72F0BEA998C0DEC978068C91AA8FDF67390930C213F5B6DDAB150C0`；transcript `.venv/p40-tool-selftest.log`，17285 B，SHA-256 `DEC04E197B8F13113062E34AD386D135A46A7AE12CB1A3C225D41D619DAA7A2D`。内存假板模拟 180.05 s 窗口、5 条不同载荷、2 帧；**不是现场证据** |
| 发送者身份 | 它是项目协议的受控发送器，不是 `host/epaper_host.py`；本次 `bye` 不适用 |

自检的实际 stdout（`.venv/p40-tool-selftest.stdout.txt`）：

```text
SELF-TEST PASS
  log: .venv\p40-tool-selftest.jsonl
  simulated interval prev done -> target planes: 180.050000 s
  target: tx 8 time='01-02 13:36' cpu=77 mem=66
  distinct payloads in wait: 5  frames: 2
```

自检的限制（不是现场结论）：JSONL 的 `summary.unacked_tx_ids=[12]` 是 B 帧完成后 hold 阶段、自检固定的 `max_hold_seconds=5` 到点停止时最后一条 `hold` 帧（13:37:57.256）没等到 `OK`；它发生在 `window_complete` 之后。自检的 `window_valid=true` 只判窗口顺序和目标快照，**不检查所有 TX 是否都有 OK**；自检日志显示 p1–p5（tx4–tx8）都有 `OK`，唯一未回复的是停机时的 tx12。因此不能拿自检当“所有 TX 都有回复”的证据；现场日志 134 TX / 134 OK / `unacked_tx_ids=[]` 是分开的。核对记录见 `.venv/p40-tool-selftest.check.txt`（747 B，SHA-256 `D6E6CC909D9106C62D3B63722F34DCF11286D95140BD2B5D409250B901C3DAB3`）。

按审核意见，这里采用“补上自检实际输出、注明它不是现场证据”的方案；没有改工具，现场窗口仍由 SHA-256 `C22DCCF0…AC771E67` 的同一工具产生，现场结论不依赖自检。

协议 v1 没有消息 ID。日志里的 `ack_tx_id` 是按“每收到一条合法行回一个 `OK`”的顺序做 FIFO 关联，不是固件回显的 ID；这一点在报告和日志里都按实际能力写明。

## 3. 实际发送载荷

时间字段 `time` 取发送时的本机分钟；`cpu`/`mem`/`disk`/`net_*`/`tok` 是**固定受控测试值，不是真实系统测量**。这些值只用于让屏幕上的时间、CPU 和内存行可区分。tx1/tx2 warmup 和 p1–p5 的完整实际载荷如下（也是日志 `frame` 字段的原文）：

协议和显示格式：`time` 是字符串，固件原样显示（`firmware/src/ui.cpp` 的 `drawHeader` 直接用 `v.s.time`）；`cpu`/`mem`/`disk` 是 0–100 的整数，固件 `toPct` 做 `lround` 后由 `barRow` 显示 `String(pct) + "%"`。本次 CPU 22/33/44/55/77、内存 12/23/34/45/66，相邻至少差 10，四舍五入不会混；最后一条 p5 的 77/66 与 p4 的 55/45 明确不同。没有发送 `full_refresh`，没有复位促刷；目标帧由固件在上一帧完成满 180 s 后自行开始。

```json
tx1 warmup  {"v":1,"type":"stats","time":"10-28 16:34","cpu":11,"mem":10,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx2 warmup  {"v":1,"type":"stats","time":"10-28 16:34","cpu":11,"mem":10,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx3 p1      {"v":1,"type":"stats","time":"10-28 16:34","cpu":22,"mem":12,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx4 p2      {"v":1,"type":"stats","time":"10-28 16:35","cpu":33,"mem":23,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx5 p3      {"v":1,"type":"stats","time":"10-28 16:35","cpu":44,"mem":34,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx6 p4      {"v":1,"type":"stats","time":"10-28 16:36","cpu":55,"mem":45,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
tx7 p5      {"v":1,"type":"stats","time":"10-28 16:36","cpu":77,"mem":66,"disk":55,"net_up":"1.1K","net_down":"2.2K","tok":{"block_tokens":"12.3K","block_cost":1.23,"burn_tpm":"4.5K","remain_min":42,"today_tokens":"56.7K","today_cost":2.34}}
```

p5 的 SHA-256 是 `6dd14f41e6222e6f47a3274f7304b66b8cd0f09116343044d7f02c6a795e3758`，230 B。tx8–tx10 是 `target_hold`，字节与 p5 **完全相同**（同 SHA），只用于保持在线；不是新数值。

实际写入和回复：

| tx | 角色 | 本机开始写入 | 本机写完时刻 | `time` | CPU | 写入结果 | 收到 OK | OK 延迟 |
|---:|---|---|---|---|---:|---|---|---:|
| 1 | warmup | 16:34:11.379620 | 16:34:11.396250 | 10-28 16:34 | 11 | `ok:230` | 16:34:11.408212 | 11.963 ms |
| 2 | warmup | 16:34:21.380648 | 16:34:21.397267 | 10-28 16:34 | 11 | `ok:230` | 16:34:21.406462 | 9.195 ms |
| 3 | p1 | 16:34:32.755119 | 16:34:32.771748 | 10-28 16:34 | 22 | `ok:230` | 16:34:32.782516 | 10.767 ms |
| 4 | p2 | 16:35:12.756440 | 16:35:12.773039 | 10-28 16:35 | 33 | `ok:230` | 16:35:12.783979 | 10.940 ms |
| 5 | p3 | 16:35:52.756198 | 16:35:52.772825 | 10-28 16:35 | 44 | `ok:230` | 16:35:52.783602 | 10.777 ms |
| 6 | p4 | 16:36:32.756705 | 16:36:32.773317 | 10-28 16:36 | 55 | `ok:230` | 16:36:32.786226 | 12.909 ms |
| 7 | p5 | 16:36:57.755025 | 16:36:57.771642 | 10-28 16:36 | 77 | `ok:230` | 16:36:57.784961 | 13.320 ms |
| 8 | target_hold | 16:37:12.755757 | 16:37:12.772367 | 10-28 16:36 | 77 | `ok:230` | 16:37:12.782315 | 9.949 ms |
| 9 | target_hold | 16:37:27.756971 | 16:37:27.773587 | 10-28 16:36 | 77 | `ok:230` | 16:37:27.783593 | 10.007 ms |
| 10 | target_hold | 16:37:42.757734 | 16:37:42.774361 | 10-28 16:36 | 77 | `ok:230` | 16:37:42.783324 | 8.964 ms |

表中“本机开始写入/写完”是 `write_start_utc`/`write_end_utc` 换算到 UTC+10:30 的显示值；JSONL 还保留原始 UTC 和单调时钟字段 `write_start_mono_ns`、`write_end_mono_ns`。每条 TX 的完整 `frame`、SHA-256 和这两个字段都在 `.venv/p40-window-20261028T163410.jsonl`。

- 230 B 的写入耗时实测 **16.588–16.691 ms**；OK 延迟 **8.964–15.080 ms**（中位数 11.491 ms）。
- p1–p5 每一条都收到 `OK`；p5 的 `OK` 早于目标帧 `planes`，不是“写完就算”。
- 目标帧开始后没有任何**不同**载荷；tx8–tx10 与 p5 同 SHA，随后 124 条 `hold` 也都是这份 p5（见 §8）。

## 4. 连续窗口和刷新帧

| 本机时间 | 事件 | 证据/值 |
|---|---|---|
| 16:34:11.379 | 打开 COM3，DTR/RTS 均 False | `open`，`in_waiting=0`；无复位 |
| 16:34:11.396 | 发送 tx1 warmup | `ok:230`；16:34:11.408 `OK` |
| 16:34:12.311 | **帧 #1 `planes`** | `path=v2_old`、`ry_invert=0`、`black_ink_px=16409`、`ry_color_px=720`、`ry_sent_zero_bits=720` |
| 16:34:27.755 | **帧 #1 `refresh done`** | `busy_ms=15380`、`total_ms=16318` |
| 16:34:32.772 | p1 | `ok:230`；16:34:32.783 `OK` |
| 16:35:12.773 | p2 | `ok:230`；16:35:12.784 `OK` |
| 16:35:52.773 | p3 | `ok:230`；16:35:52.784 `OK` |
| 16:36:32.773 | p4 | `ok:230`；16:36:32.786 `OK` |
| 16:36:57.772 | **p5（目标快照）** | `ok:230`；16:36:57.785 `OK` |
| 16:37:12.772 | target_hold（同 p5） | 保持在线，不改值 |
| 16:37:27.774 | target_hold（同 p5） | 目标帧开始前最后一条；同 SHA |
| 16:37:28.656 | **帧 #2 `planes`** | `path=v2_old`、`ry_invert=0`、`black_ink_px=17312`、`ry_color_px=720`、`ry_sent_zero_bits=720`；`display()` 入口 `t0` 反推约 16:37:27.781910 |
| 16:37:50.861 | **帧 #2 `refresh done`（目标帧完成）** | `busy_ms=22141`、`total_ms=23079` |
| 16:37:55–16:58:26 | 124 条 `hold`，均与 p5 同 SHA | 画面不再变化；无新帧 |
| 16:58:31 | 停止文件触发，关闭串口 | `close_ok=true`，见 §8 |

补充：

- 帧 #1 的 `busy_ms=15380` 比帧 #2 的 `22141` 短；固件的快速刷新告警阈值是 `busy_ms < 1000`，本次没有 `warn refresh_fast`、没有 `DIAG epd fault`、没有 `DIAG display stopped`、没有 `ERR`。不把 15380 解释成故障，也不拿它推断驱动问题。
- 帧 #1 的 `black_ink_px=16409` 与帧 #2 的 `17312` 不同，和两帧发送的 CPU/内存值不同一致；这只是辅助迹象，不能替代用户文字和完成帧对应。
- 帧 #2 的 `ry_color_px=720` 等于 `ry_sent_zero_bits=720`；与正式 v2_old/ry_invert=0 路径一致。
- 帧 #2 的 `EpdTri::display()` 入口 `t0` 反推约 16:37:27.781910；`ui::render()` 的开始时间日志没有记录，不能用 `t0` 代替 render 开始。

## 5. 最新快照对应表

| 阶段 | 记录 | 与目标帧的关系 |
|---|---|---|
| 等待期多条 stats | p1 tx3 16:34:32.772（22/12）、p2 tx4 16:35:12.773（33/23）、p3 tx5 16:35:52.773（44/34）、p4 tx6 16:36:32.773（55/45） | 都在帧 #1 完成后、帧 #2 开始前；每条都有 `OK` |
| 最新快照 | **p5 tx7**，16:36:57.771642 写完，16:36:57.784961 `OK`；`time=10-28 16:36`，`cpu=77`，`mem=66` | 目标帧 `planes` 前 **30.884 s** 写完、**30.871 s** 已 `OK`；距反推的 `display()` 入口 `t0` 分别 **30.010 s** / **29.997 s** |
| 目标完成帧 | **帧 #2**，16:37:28.656056 开始，16:37:50.860910 完成；`busy_ms=22141`，`total_ms=23079` | 使用 p5 作为最新快照渲染；完成后画面稳定，保持同一 p5 |
| 完成后用户文字 | 16:57:24.134：`10-28 16:36 77 确认显示正常和协议正常就可以停了。我之后会做ui设计` | 时间 `10-28 16:36`、CPU `77` 与 p5 完全一致 |

| 可核对项 | p5 发出 | 目标帧使用 | 用户所见 | 结论 |
|---|---|---|---|---|
| 左上角时间 | `10-28 16:36` | 同一 p5 快照 | `10-28 16:36` | 一致 |
| CPU | `77`（屏幕 `77%`） | 同一 p5 快照 | `77` | 一致 |
| 内存 | `66` | 同一 p5 快照 | 用户未报，不作判据 | 仅作辅助 |

**为什么是最新而不是旧快照：**

1. p5 是目标帧开始前最后一条**不同**载荷；p1–p4 都在它之前。
2. p5 的 `OK` 在目标帧 `planes` 之前 30.871 s 到达，证明固件已经解析并接受这条 stats，而不是只在主机发送缓冲区里。
3. 目标帧开始后只发送 tx10 和后续 124 条 `hold`，它们与 p5 的 SHA-256 完全相同；tx8/tx9 在目标帧开始前，也同 SHA。没有不同数值在目标帧开始后进入；`window_complete.valid=true`、`reasons=[]`。
4. `window_complete.latest_payload_before_start_tx_id=9`，tx9 与 p5 同 SHA；p5 是最新不同值，tx9 只是同一值的保持帧。
5. 固件在每次 `tick` 开始时复制 `ViewState` 快照；`pollSerial()` 在 `refreshIfNeeded()` 之前运行。p5 早已在串口接收并回 `OK`，所以帧 #2 取到的是 p5。

时间锚点：p5 写完距 `planes` **30.884 s**，距反推的 `display()` 入口 `t0` **30.010 s**（ACK 距 `planes` 30.871 s、距 `t0` 29.997 s）；`planes` 是保守的日志锚点，实际取快照更早。日志没有 `ui::render()` 开始或 `tick` 入口 `now` 的直接时间。

`OK` 只证明协议接收/解析，不证明像素；像素证据是用户 16:57:24 的文字回答。两者分开写。

## 6. 间隔和精度

### 6.1 固件里的时间含义

`firmware/src/epd_tri.cpp` 的 `display()`：

- `t0 = hal_.ms()`（第 276 行，`EpdTri::display()` 入口；不是 `ui::render()` 入口）；
- 然后 `initPanel()`（复位/配置），再 `sendPlane(0x10, black)`、`sendPlane(0x13, ry)`（第 277–288 行）；
- `planes` 日志在两次 `sendPlane()` 之后（第 292 行）；
- `t1 = hal_.ms()`（第 297 行），`busy_ms = done - t1`（第 306 行）；
- `total_ms = done - t0`（第 310 行），`refresh done` 日志在第 311 行；
- `ui::render()` 返回后，`RefreshScheduler::tick()` 才调用 `noteRefresh()`，把 `lastDoneMs` 设为当前的 `millis()`（`refresh_policy.h` 第 39–48、77–86 行）。

所以：

- `total_ms` 从 **`EpdTri::display()` 入口 `t0`** 算，不是从 `ui::render()` 开始算，也不是从 `planes` 行算；
- `planes` 行在 `initPanel()` + 两次 `sendPlane()` 之后，比 `t0` 晚约 0.874 s；这 0.874 s 是 **`planes` 前段**，至少包括 `initPanel()` 和两次 `sendPlane()`，还可能含少量打印/循环开销；不是 `initPanel()` 单独耗时；
- 直接拿“前一帧 done 行 → 下一帧 planes 行”会把这 0.874 s 的 `planes` 前段算进去，不能当作“前一帧完成到下一帧开始”，更不能当作 `tick` 的规则间隔。

### 6.2 本窗口的数值

| 量 | 值 |
|---|---|
| 帧 #1 `planes` / `refresh done` | 16:34:12.311415 / 16:34:27.754873 |
| 帧 #1 `busy_ms` / `total_ms` | 15380 / 16318 |
| 帧 #1 反推 `t0` | 16:34:11.436873（done − 16.318 s；`display()` 入口） |
| 帧 #1 `planes − t0`（`initPanel` + 两次 `sendPlane`） | **0.874542 s** |
| 帧 #2 `planes` / `refresh done` | 16:37:28.656056 / 16:37:50.860910 |
| 帧 #2 `busy_ms` / `total_ms` | 22141 / 23079 |
| 帧 #2 反推 `t0` | 16:37:27.781910（done − 23.079 s；`display()` 入口） |
| 帧 #2 `planes − t0`（`initPanel` + 两次 `sendPlane`） | **0.874146 s** |
| **前一帧完成 → 目标帧 `display()` 入口 `t0`** | **180.027037 s** |
| 前一帧完成 → 目标帧 `planes` | 180.901183 s |
| **两次完成（#1 done → #2 done）** | **203.106037 s** |
| 目标帧 `planes` → done | 22.204854 s |
| `planes → done` 减 `total_ms` | **−0.874146 s**（正好是目标帧 `initPanel` + 两次 `sendPlane`） |

- `180.027037 s` 是“前一帧完成 → 目标帧 `EpdTri::display()` 入口 `t0`”的估计；它用两次 done 的接收时刻和帧 #2 的 `total_ms` 反推，绝对 USB 接收延迟在差值中基本抵消。日志没有 `ui::render()` 开始时间，也没有 `tick` 入口的 `now`；不能把它写成“render 开始”的测量。
- `180.901183 s` 不是规则间隔，也不是 `display()` 入口；它把目标帧的 `planes` 前段（`initPanel` + 两次 `sendPlane`，0.874146 s）也算进去了。把两者混写会多报约 0.87 s；本报告分开写。
- 两次完成的 203.106037 s = 180.027037 s + 23.079 s（目标帧 `total_ms`），与 `total_ms` 一致；两次完成是日志直接可算的。
- **≥180 s 的依据是规则，不是日志直接测得：** `RefreshScheduler::tick` 入口的 `now - lastDoneMs >= 180000`；这个 `now` 在 `ui::render()` 之前取，`display()` 入口 `t0` 在 `render` 内部、比 `now` 晚。日志的 180.027 s 是 `t0` 侧的估计，和规则一致；规则间隔本身没有被日志直接记录。

### 6.3 USB/接收误差和能证明到什么程度

- 所有 TX/RX 时间用同一进程的 `time.monotonic_ns`；日志同时保留 UTC 和原始行。230 B 的写入实测 16.588–16.691 ms；OK 延迟 8.964–15.080 ms（中位数 11.491 ms）。这些数值说明 USB/OS 调度不是零延迟，报告没有把毫秒级小数位当成“消除误差”。
- 主机收到 `DIAG` 行的时刻一定晚于固件打印时刻；绝对延迟没有独立标定。`180.027037 s` 的估算是两个 done 行接收时刻之差再减 `total_ms`，主要剩下两次接收延迟之差，不是绝对延迟。
- 固件规则是 `now - lastDoneMs >= 180000`；`now` 在 `refreshIfNeeded()` 里、`ui::render()` 之前取，`lastDoneMs` 在 `render()` 返回后设置，比 `refresh done` 行的打印稍晚。`display()` 入口 `t0` 比 `now` 晚，因此 `t0 - 前一帧 done 行` 会比规则间隔略大；`180.027 s` 是偏大的日志侧估计，规则间隔本身在 `[180.000, ~180.027] s` 内（受接收延迟差和行打印到 `noteRefresh` 的间隔影响）。这段“行打印到 noteRefresh”没有单独日志（该行约 60 B，115200 下约 5 ms 量级），所以不能把 180.027 s 说成微秒级精确，也不能说“已消除误差”。
- **结论的写法：** ≥180 s 由固件规则保证；日志的 180.027 s 只是 `display()` 入口 `t0` 的一致性核对，不是规则间隔的直接测量。本窗口可以支持“这个窗口符合 ≥180 s 规则”，但不能推广成“所有刷新间隔都已证明”。

## 7. 从完成到提问、回答

| 项 | 时间/记录 |
|---|---|
| 目标帧完成 | 16:37:50.860910 |
| 提问 | 16:38:51.501（Lanes 问题评论时间） |
| 完成 → 提问 | 60.640 s；期间无新 `planes`，保持同 p5 |
| 用户回答 | 16:57:24.134（Lanes 回答时间） |
| 完成 → 回答 | 1173.273 s（19 分 33.273 秒） |
| 提问 → 回答 | 1112.633 s |
| 运行方式/时限 | WMI 脱离启动，`pythonw` PID 22712；`--max-total-seconds=2400`、`--max-hold-seconds=1800`；16:34:10 创建，16:58:31 停止，约 24 分 21 秒；目标帧后 hold 1240.308 s，未到 1800 s 上限，由停止文件正常停止 |
| 回答时采集进程 | PID 22712 在 16:57:56 核对时仍在运行；124 条 `hold` 均与 p5 同 SHA；`frame_planes` 仍只有 2 条，目标帧后无新刷新 |
| 回答时其他主机/脚本 | 回答前后（16:57:56 核对）没有 `epaper_host.py`、`host_runner.py`、其他串口程序；唯一串口拥有者是 PID 22712 |

用户回答原文：`10-28 16:36 77 确认显示正常和协议正常就可以停了。我之后会做ui设计`。严格用于对应的是前两项（时间、CPU）；“确认显示正常和协议正常”是用户的总体确认，但不拿它替代字段对应。

## 8. 本次停止和停发后

| 项 | 记录 |
|---|---|
| 停止方式 | 写停止文件 `.venv/p40-window-20261028T163410.stop`，内容 `P-40 verification complete; user answered 10-28 16:36 / CPU 77; stop requested at 2026-10-28 16:58:31.128 +10:30`（文件带 UTF-8 BOM；日志里该值首字符是 BOM，`reason` 仍是 `stop_file`） |
| 停止请求 | 16:58:31.143594，`reason=stop_file`，`exit_code=0` |
| 串口关闭 | 16:58:31.168931，`close_ok=true`，`close_error=null` |
| 最终状态 | 16:58:31.169069 `stop`：`tx_count=134`、`rx_count=138`、`window_complete=true`、`window_valid=true`、`final_target_tx_id=7`、`frames_after_target_done=[]` |
| 进程 | PID 22712 已不存在；16:59 再查 `python.exe`/`pythonw.exe` 数为 0；COM3 仍在 PnP 里，`Status=OK` |
| 停止原因的可证明范围 | 停止文件存在、`stop_file` 事件、`close_ok=true`、进程消失，这几项能证明本次发送者自己停止并关闭了串口。没有独立句柄计数或系统级 close 审计；`close_ok` 是工具调用 `close()` 的直接结果 |
| `bye` | **不适用**：本次是 P-40 受控发送器，不是 `epaper_host.py`；没有 `bye` 行。不能用本次日志证明 host 的 `bye` 或退出码 |
| 停发后可能的离线刷新 | 最后一条发送是 16:58:26.015；按 `OFFLINE_TIMEOUT_MS=60000`，约 16:59:26 转离线；B 完成 16:37:50 早已超过 180 s，所以下一次刷新条件已满足，屏幕可能在 16:59:26 后刷新为 `OFFLINE`，约 16:59:49 完成。**本次没有另开监听器，未观测这一帧**，不作为证据 |
| 后台进程 | 没有留下采集器、host 或监听器；stop 文件保留在忽略目录 |

## 9. P-32 三项历史缺口（原样保留）

1. **P-32 现场 stats 快照未留存**：本报告 §3 的快照是 2026-10-28 16:34–16:37 这次新窗口的，不是 P-32 09:48/10:30 当时发出的快照；不能拿它回填旧事件。
2. **09:49 左右无日志的离线刷新**：本次没有补造该日志，也不推断它的前后间隔。
3. **Q3 的 10:33 与完成帧对应是推断**：本次用户回答的是 16:36/77，和 Q3 无关；不把旧推断改成确定事实。

本窗口只补“最新快照对应”和“一个完整刷新窗口”的新现场证据；P-32 报告 `docs/tricolor-production-bringup.md` 不改。

## 10. 没有做、限制和未满足项

- 没有重烧、复位、上传、拔 USB；没有重做校准、颜色布局或整套 Q1–Q3。
- 没有改 `firmware/`、`host/` 实现；没有改 P-32 旧报告。
- 没有驱动时序缺陷结论；本窗口不证明也不否定驱动问题。
- 只有 **一个** 有效窗口；不声称“所有刷新间隔”都已证明。
- 固件 `version=1.1.0`/`test_pattern=0` 因为不复位而没有在本次重新打印；运行期只重新确认了 `path=v2_old`、`ry_invert=0`。版本依据是 P-37 最后已知状态和“本次没有上传/复位”。
- 帧 #1 的 `busy_ms=15380` 与帧 #2 的 `22141` 不同；没有 `warn refresh_fast`/fault，不能据此推断异常，也没有为此改驱动。
- stats 的 CPU/内存等是受控测试值，不是真实系统测量；屏幕时间来自发送时的本机分钟，是快照时间，不是用户回答时的墙钟。
- 停发后的离线帧未监听；只记录规则上的可能性。
- 没有独立验证串口 close 的系统句柄；证明到 `close()` 返回成功和进程退出为止。

## 11. 证据索引

| 内容 | 位置 |
|---|---|
| 采集/发送工具 | [tools/refresh_window_capture.py](../tools/refresh_window_capture.py) |
| 本次字段日志（JSONL） | `.venv/p40-window-20261028T163410.jsonl`（忽略目录，SHA-256 `B7B9B41D…9D656C`） |
| 本次可读日志 | `.venv/p40-window-20261028T163410.jsonl.log`（SHA-256 `624FEA2B…D2C82C`） |
| 工具自检 JSONL | `.venv/p40-tool-selftest.jsonl`（SHA-256 `DF22092B…C69D7D5`；不是现场证据） |
| 工具自检 stdout（有 PASS） | `.venv/p40-tool-selftest.stdout.txt`（420 B，SHA-256 `225F6E2A…AB150C0`） |
| 工具自检 transcript / 核对 | `.venv/p40-tool-selftest.log`（SHA-256 `DEC04E19…9DAA7A2D`）、`.venv/p40-tool-selftest.check.txt`（SHA-256 `D6E6CC90…C3DAB3`） |
| 本次停止文件 | `.venv/p40-window-20261028T163410.stop` |
| P-32 历史报告（不改） | [tricolor-production-bringup.md](tricolor-production-bringup.md) |
| P-32 前的联调交接 | [tricolor-production-handoff.md](tricolor-production-handoff.md) |
| 最终交接 | [tricolor-final-handoff.md](tricolor-final-handoff.md) |
| 日常使用 | [quickstart-42-tricolor.md](quickstart-42-tricolor.md) |
