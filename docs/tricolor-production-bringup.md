# 4.2 寸三色屏正式固件联调（P-32）

记录日期：2026-10-28。以下时间均为澳大利亚阿德莱德（UTC+10:30）。设备状态记录时 10:37:56；本次按审核意见只改文档，未重烧、未复位、未停止主机、未重跑 Q1–Q3。

## 结论

- **正式仪表盘的图文、断线标记和恢复三项有用户文字实屏证据**：Q1 选 A（白底黑字仪表盘，顶部有时间和 ONLINE，左右标题下有红/黄细线），Q2 选 A（红/黄底白字 OFFLINE，数据保留），Q3 选 A（恢复 ONLINE）。
- **但本次验收证据不完整，不能宣称所有验收项都满足**：
  1. 验收要求“记录发出的 stats 快照”，本次没有留存；host 只记录 `board: OK`，没有记录 JSON。
  2. 09:49 左右有一次没有监听日志的离线刷新；这一次前后的间隔没有日志，不能证明“所有刷新间隔”。
  3. Q3 的时间回答 10:33 是在 10:34:02–10:34:24 的刷新窗口内提交的，只能推断对应这次刷新，不能严格对应到完成帧。
- 正式固件身份由开机日志确认：`profile=v2_old path=v2_old ry_invert=0`、`fw version=1.1.0 test_pattern=0`、`READY epaper-sidescreen v1 WS42TRI 400x300`。
- 只上传正式 env 一次，只按 handoff 做一次规定 RTS 复位；没有轮刷 profile/极性，没有回刷旧默认，没有改 `firmware/`、`host/`、quickstart 或 guide。
- **待负责人确认**：本地重建 bin 与 P-29 审核 bin 的 SHA 不同，是否接受；主机 PID 35148 是否保持运行；merge 是否执行。

### 验收项状态

| 验收项 | 状态 | 依据/缺口 |
|---|---|---|
| 最终源码、版本、env、SHA | 通过（bin 是否接受待确认） | HEAD `5a9bc03`；1.1.0；v2_old/ry_invert=0/test_pattern=0；本地 SHA `ECD7B9C3…C74C1A` |
| 当前单目标与端口依据 | 通过 | 只有 COM3；CH343 1A86:55D3；esptool 识别 ESP32-D0WD-V3 |
| 真实上传及完整时间线 | 通过 | 上传一次；255 秒静默、300 秒等待、一次 RTS 复位均有时间戳 |
| 正式图文/颜色 | 通过 | Q1 选 A |
| 最新数据更新 | 部分通过（Q3 为推断） | Q1 9:45 对 09:46:01 严格；Q3 10:33 回答落在 10:34:02–10:34:24 刷新窗口内 |
| 离线及恢复 | 通过 | Q2 选 A；受控 420 秒日志；Q3 选 A |
| 所有刷新间隔可证 | **未完全证明** | 09:49 左右离线帧无日志；其余间隔只能给秒级范围 |
| 发出的 stats 快照留存 | **未满足** | host 不记录 JSON；只有 OK 时间和用户屏幕时间 |
| 无故障 | 通过 | 所有日志无 fault/display stopped/refresh_fast/ERR |
| 设备最终状态 | 已记录，是否保持运行待确认 | 1.1.0；主机 PID 35148；最后完成 10:37:48 |
| 沙箱限制 | 无 | 本次 danger-full-access；PlatformIO、串口、主机都实际运行 |

## 1. 固件、源码与环境

| 项 | 值 |
|---|---|
| 源码 HEAD | `5a9bc03d0026a2e21a43199af3ee247aa06f6302`（合并 P-29；包含 `1280acd`、`9a00612`） |
| env | `waveshare_esp32_42tri` |
| 固件版本 | `1.1.0`（`FW_VERSION`） |
| 驱动参数 | `EPD_TRI_PROFILE=2`（v2_old）、`EPD_TRI_V2_OLD_RY_INVERT=0`、`EPD_TRI_TEST_PATTERN=0`、`EPD_PANEL=4`、`BOARD_WAVESHARE_ESP32` |
| 构建 | PlatformIO Core 6.1.18；espressif32 6.13.0；framework-arduinoespressif32 3.20017.241212+sha.dcc1105b；toolchain-xtensa-esp32 8.4.0+2021r2-patch5；esptool 4.11.0 |
| 依赖 | GxEPD2 1.6.9；Adafruit GFX 1.13.0；Adafruit BusIO 1.17.4；U8g2_for_Adafruit_GFX 1.8.0；ArduinoJson 7.4.3 |
| 本地 `firmware.bin` | 351168 B，SHA-256 `ECD7B9C3AFF76E611D6C79BBAA6F063306E9F5D533D409969B5B1FD332C74C1A`，mtime 09:31:01 |
| P-29 记录 | bin SHA-256 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511` |
| 构建产物 | `firmware/.pio/build/waveshare_esp32_42tri/firmware.bin`（`.pio/` 忽略，不入库） |

构建命令（仓库根目录，PowerShell）：

```powershell
$env:PYTHONPATH = "$PWD\.venv\tools"
$env:PLATFORMIO_CORE_DIR = "$PWD\.venv\pio"
python -m platformio run -d firmware -e waveshare_esp32_42tri
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM3
```

`platformio project envdump` 核对到实际编译 flags 为 `-DEPD_TRI_PROFILE=2`、`-DEPD_TRI_V2_OLD_RY_INVERT=0`、`-DEPD_TRI_TEST_PATTERN=0`，各只出现一次。bin 内含 `DIAG fw`、`Waiting for host...`、`1.1.0`，不含 `CALIBRATION`。

**SHA 差异（待负责人确认是否接受）**：本地构建的 Flash 占用也是 350797 B，和 P-29 记录相同；但 bin 的 SHA-256 不同。原因未逐字节定位，最可能是 PlatformIO 解析到较新的库版本（本次 Adafruit GFX 1.13.0 等），依赖没有锁定到 P-29 的版本。按 handoff，固件身份以开机 `fw`/`config` 行为准，并记录实际上传的 SHA；但上传物**不是** P-29 审核过的逐字节产物。是否接受本次上传物由负责人决定；按审核要求不重烧（重烧会违反“只上传一次”）。

## 2. 端口、出发状态与工具限制

- 09:24 `python epaper_host.py --list-ports` 只列出 `COM3  VID:PID=1A86:55D3  USB-Enhanced-SERIAL CH343 (COM3)`，并给出唯一候选 COM3。PnP 实例 `USB\VID_1A86&PID_55D3\5A36025528`。
- 选择 COM3 的依据是“当前只有一个候选”，不是仅凭历史 COM3 或 CH343 猜板型。上传时 esptool 识别 `ESP32-D0WD-V3 (revision v3.1)`，MAC `14:33:5c:24:89:14`，与单目标一致。
- 出发状态沿用 P-24：板上最后已知是 `waveshare_esp32_42tri_calib`；#2 在 08:48:37.777 完成；P-24 没有启动主机、没有发过 stats。用户已答复设备“没有动过”，本任务没有重新索要照片、型号或批准。
- 因板上是校准固件且确定从未收到数据，按 handoff 走“确认无发送者 → 255 秒被动静默 → 30 秒内上传”的流程；没有把 P-24 到现在的墙钟时间当作静默证据。
- 09:32 前检查进程，未发现 `epaper_host.py`、`run_host*.bat`、串口监视器或其他占用 COM3 的程序。

### 2.1 沙箱与工具限制

- 本次 DSH 文件策略为 **danger-full-access**，审批提示关闭；**没有** P-29 审核者遇到的只读沙箱限制。
- PlatformIO 6.1.18 的安装、`--version`、构建和上传都实际运行成功；没有出现 `No module named platformio`，也不需要为版本命令绕到其他工作树。
- 串口 COM3 的打开、复位、255/90/420 秒采集和主机运行都实际执行；没有 sandbox 拒绝记录。
- 只使用本任务 cwd 和本次 run 的 Lanes 运行目录；没有读其他工作树或 Downloads。Lanes CLI 的 `LANES_API_KEY` 没有出现在 shell 环境里，使用本次 run 的 `mcp.json` bearer 令牌调用 `lanes task`；这只用于评论/提问/提交，不涉及设备。
- 本次没有因为权限限制而改变固件、端口或采集方式。

## 3. 实际时间线

以下是设备侧时间线。host 日志只有秒级，涉及 host 日志的间隔在 §3.1 给出范围。

| 时间 | 事件 | 证据/间隔 |
|---|---|---|
| 09:32:34.714 | 打开 COM3，DTR=False、RTS=False，不发送数据，开始 255 秒静默检查 | `.venv/prod-quiet.log` |
| 09:36:49.939 | 连续 255.2 秒无任何串口输出，PASS | 无中途行；脚本从最后一行起计时 |
| 09:36:49.972 | 关闭 COM3 | 静默检查结束 |
| 09:36:55.972 | 开始上传正式 env；距 PASS 6.0 秒（<30 秒） | `.venv/prod-upload.log` |
| 09:37:28.956 | 上传结束，退出 0；四段 `Hash of data verified`，`Hard resetting via RTS pin`；触发刷新 #P1 | 上传耗时 33.0 秒 |
| 09:37:28.956–09:42:28.956 | 上传后 300 秒等待；未打开串口、未启动主机 | 300 秒规则 |
| 09:42:37.115 | 300 秒后首次打开串口；距上传结束 308.2 秒 | 满足 ≥300 秒 |
| 09:42:37.225 | 仅一次 RTS 复位（100 ms），触发刷新 #P2 | `.venv/prod-boot.log` |
| 09:43:00.540 | #P2 完成；复位到完成 23.315 秒 | `busy_ms=22140 total_ms=23078` |
| 09:44:07.6 | 90 秒抓取结束；期间单组 `planes`/`done`，无 `probe`、无 fault | 09:43:00.540 后满 180 秒为 09:46:00.540 |
| 09:44:17.207 | 启动正式主机（host1） | `.venv/prod-host.log` |
| 09:46:01 | 第一次仪表盘 `planes`；距 #P2 完成约 180.5–181.5 秒（秒级） | 日志秒级时间戳；下限 180.46 秒 |
| 09:46:24 | 第一次仪表盘 `refresh done`；`busy_ms=22140` | 主机日志 |
| 09:47:07 | host1 最后一条 `OK`；本次运行结束时进程被终止，不是计划停止 | 主机日志停止在 09:47:07 |
| 09:48 | 用户 Q1：选 A；左上角时间 9:45 | 评论 23:18 UTC；此时距 09:46:24 未满 180 秒，屏幕仍是在线帧 |
| 约 09:49:24 / 09:49:47 | 推断：屏幕转 OFFLINE 后的一次刷新 | **无监听日志**；前后间隔不能用日志证明，不计作实测 |
| 09:51:39.129 | 重启主机（host2）；10 秒内收到 OK | `.venv/prod-host2.log` |
| 09:52:48 | host2 `planes`；09:53:10 `refresh done`，`busy_ms=22147` | 距推断的离线完成约 180–182 秒（推断） |
| 09:53:25.926 | 用 stop 文件正常停止 host2（S） | `.venv/host2.stop` |
| 09:53:29.455 | host2 退出，`bye`，退出码 0；最后 stats 09:53:19 | 停止后不再发数据 |
| 09:53:36.113 | 打开 COM3，`listen` 420 秒；不复位、不发数据 | `.venv/prod-offline.log` |
| 09:56:10.759 | 离线帧 `planes`；距 host2 完成约 179.8–180.8 秒；距 S 164.833 秒 | host2 完成只有秒级，见 §3.1 |
| 09:56:32.961 | 离线帧 `refresh done`；`busy_ms=22140` | 420 秒窗口内唯一一组 |
| 10:00:36.379 | 监听结束，共 420.2 秒；无额外刷新、无 fault | 关闭 COM3 |
| 10:30 | 用户 Q2：选 A（OFFLINE，数据还在） | 评论 00:00 UTC |
| 10:30:37/38 | 通过 WMI 启动 host3（脱离本次运行，父进程 WmiPrvSE） | 进程 35148；`.venv/prod-host3.log` |
| 10:30:39 | 恢复 `planes`；10:31:01 `refresh done`，`busy_ms=22140`；`ry_color_px=720` | 距上次离线帧完成约 2046–2047 秒（秒级） |
| 10:31 | 用户 Q3：选 A（恢复 ONLINE） | 评论 00:01 UTC |
| 10:34:02 | 恢复后第二帧 `planes`；10:34:24 `refresh done`，`busy_ms=22142` | 距上一帧完成约 180–182 秒（秒级） |
| 10:34:15 | 用户补答左上角时间 10:33 | 评论 00:04:15 UTC；**落在 10:34:02–10:34:24 刷新窗口内** |
| 10:37:25 | host3 第三帧 `planes`；10:37:48 `refresh done`，`busy_ms=22140` | 距上一帧完成约 180–182 秒（秒级） |
| 10:37:56 | 记录时主机仍在运行，最后完成 10:37:48，屏幕 ONLINE | 进程 35148 |

### 3.1 间隔精度

host 日志的刷新时间只到秒（`09:46:01`、`09:53:10` 等），`refresh done` 记的是 host 收到该行的时间，不是固件内部的毫秒完成时刻。因此：

- #P2 完成 09:43:00.540 到 host1 `planes` 09:46:01：约 **180.5–181.5 秒**（下限 180.46 秒）。
- host1 完成 09:46:24 到 host2 `planes` 09:52:48：约 **383–385 秒**；中间还有一次无日志的离线帧，不能用这一段证明单次间隔。
- host2 完成 09:53:10 到离线 `planes` 09:56:10.759：按 09:53:10.000–09:53:10.999 计算，表观范围 **179.760–180.759 秒**，即约 **179.8–180.8 秒**（审核意见按截断写 179.8–180.7 秒）。**不能写成单点“约 180.7 秒”**。下限低于 180 只反映秒级时间戳/接收延迟的量化误差；固件规则是 `EPD_TRI_MIN_REFRESH_MS=180000`，秒级日志不能精确到 0.1 秒。
- 离线完成 09:56:32.961 到 host3 `planes` 10:30:39：约 **2046–2047 秒**。
- host3 完成 10:31:01 到 `planes` 10:34:02：约 **180–182 秒**；10:34:24 到 10:37:25 同样约 **180–182 秒**。

## 4. 关键日志

### 4.1 静默与上传

```
2026-10-28 09:32:34.714 opened COM3 115200 DTR=False RTS=False, no data sent (mode=quiet)
2026-10-28 09:36:49.939 quiet 255s: PASS (continuous silence since 2026-10-28 09:32:34.718)
2026-10-28 09:36:49.972 closed COM3
```

上传日志关键行：`Using manually specified: COM3`、`Chip is ESP32-D0WD-V3 (revision v3.1)`、四次 `Hash of data verified.`、`Hard resetting via RTS pin...`。

### 4.2 开机刷新 #P2（`.venv/prod-boot.log`）

```
09:42:37.225 single RTS reset (100 ms pulse)
09:42:37.446 DIAG epd config profile=v2_old path=v2_old ry_invert=0 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000
09:42:37.451 DIAG fw version=1.1.0 test_pattern=0
09:42:37.452 READY epaper-sidescreen v1 WS42TRI 400x300
09:42:38.336 DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=3398 ry_cmd=0x13 ry_invert=0 ry_color_px=1034 ry_sent_zero_bits=1034 ry_sent_one_bits=118966
09:43:00.540 DIAG epd refresh done path=v2_old busy_ms=22140 total_ms=23078
09:44:07.577 capture end: lines=14 planes=1 refresh_done=1 faults=0
09:44:07.609 closed COM3
```

`ry_color_px` 与 `ry_sent_zero_bits` 相等；90 秒内只有一组 `planes`/`done`，没有 `probe`（固定 v2_old 路径的预期），没有 fault。

### 4.3 第一次仪表盘与 Q1（`.venv/prod-host.log`）

```
09:46:01 WARNING unrecognized serial line ... DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=16910 ... ry_invert=0 ry_color_px=720 ry_sent_zero_bits=720 ry_sent_one_bits=119280
09:46:24 WARNING unrecognized serial line ... DIAG epd refresh done path=v2_old busy_ms=22140 total_ms=23078
```

- 第一次仪表盘距 #P2 完成约 180.5–181.5 秒（秒级），下限仍大于 180 秒。
- Q1 用户文字：选 A；左上角时间 9:45。对应刷新 `planes` 09:46:01，分钟数早 1 分钟，在 handoff 允许范围内。这是已完成帧之后的回答，对应关系严格。
- host1 在 09:47:07 后被运行结束终止；最后完成刷新是 09:46:24，按 180 秒规则屏幕在 09:49:24 前不会刷新，所以 09:48 的 Q1 仍是对在线仪表盘的回答。此次终止不是计划停止；之后 09:49 左右的离线帧没有日志，见 §4.4 和 §6.1。

### 4.4 受控断线与 Q2（`.venv/prod-offline.log`）

```
09:53:36.113 opened COM3 ... (mode=listen)
09:56:10.759 DIAG epd planes path=v2_old black_cmd=0x10 black_ink_px=15455 ... ry_invert=0 ry_color_px=2206 ry_sent_zero_bits=2206 ry_sent_one_bits=117794
09:56:32.961 DIAG epd refresh done path=v2_old busy_ms=22140 total_ms=23078
10:00:36.348 capture end: lines=2 planes=1 refresh_done=1 faults=0 elapsed=420.2s
10:00:36.379 closed COM3
```

- 停发时刻 S=09:53:25.926；最后 stats 09:53:19。停发后满 60 秒转离线，下一帧在“上一次完成 +180 秒”的 09:56:10 开始。
- host2 完成只有秒级，host2 完成到离线 `planes` 只能算作约 **179.8–180.8 秒**，不是精确的 180.7 秒；依据和边界见 §3.1。
- 离线帧的 `ry_color_px=2206`，等于 `ry_sent_zero_bits`，比在线帧的 720 多 1486；420 秒窗口内没有第二次刷新、没有 fault。
- Q2 用户文字：选 A，右上角红/黄底白字 OFFLINE，时间和各项数据还在。Q2 回答时屏幕仍是这一帧（从 09:56:33 到 10:30 没有主机或监听程序改动画面）。

### 4.5 恢复与 Q3（`.venv/prod-host3.log`）

```
10:30:39 WARNING unrecognized serial line ... DIAG epd planes ... ry_color_px=720 ry_sent_zero_bits=720 ...
10:31:01 WARNING unrecognized serial line ... DIAG epd refresh done ... busy_ms=22140 ...
10:34:02 WARNING unrecognized serial line ... DIAG epd planes ... ry_color_px=720 ...
10:34:24 WARNING unrecognized serial line ... DIAG epd refresh done ... busy_ms=22142 ...
10:37:25 WARNING unrecognized serial line ... DIAG epd planes ... ry_color_px=720 ...
10:37:48 WARNING unrecognized serial line ... DIAG epd refresh done ... busy_ms=22140 ...
```

- 恢复主机在 10:30:38 打开串口；10:30:39 开始刷新，10:31:01 完成，OFFLINE 标记撤掉，`ry_color_px` 回到 720。
- 离线帧完成 09:56:32.961 到恢复帧开始 10:30:39 相隔约 2046–2047 秒（秒级），远大于 180 秒。
- 第二帧在 10:34:02 开始、10:34:24 完成；第三帧在 10:37:25 开始、10:37:48 完成。两段间隔都只能按秒级算作约 180–182 秒；`ry_color_px=720`。
- Q3 用户文字：选 A（恢复 ONLINE）；补答左上角时间 **10:33**。补答评论时间是 **00:04:15 UTC = 本地 10:34:15**，落在 **10:34:02–10:34:24** 的刷新窗口内。10:33 与这次刷新所用的 10:33 stats 一致（主机在 10:33:58 仍有 `OK`），但回答时第二次刷新还没有完成，因此：
  - “ONLINE”是严格对应的（10:31:01 已完成第一帧）；
  - “10:33 对应 10:34:02 这次刷新”只能是**推断**，不能像 Q1 那样用已完成帧严格对应；也不能排除用户看到的是刷新中的画面。
  - 恢复第一帧 stats 时间 10:30，第三帧 10:37:48 继续前进到 10:37；数据在变化的趋势成立，但 Q3 这一刻的严格对应不足。

## 5. 验证表

| 项目 | 结果 | 证据 |
|---|---|---|
| 板上是正式固件 | 通过 | `config ... profile=v2_old path=v2_old ry_invert=0`、`fw version=1.1.0 test_pattern=0`、READY WS42TRI 400x300 |
| 正式仪表盘图文和黑/白/第三色 | 通过 | Q1 选 A：白底黑字、顶部黑条时间和 ONLINE、两栏标题下红/黄细线 |
| 数据是最新值 | 部分通过（Q3 为推断） | Q1 9:45 对 09:46:01（早 1 分钟，严格）；Q3 10:33 的回答在 10:34:02–10:34:24 刷新窗口内，10:33 与 stats 一致但只能推断；Q3 比恢复首帧前进 3 分钟 |
| 断线显示 OFFLINE、数据保留 | 通过 | Q2 选 A；离线帧 `ry_color_px=2206` 对在线 720，`busy_ms=22140`，420 秒内唯一一组 |
| 恢复 ONLINE 并更新 | 通过 | Q3 选 A；`ry_color_px` 回到 720；10:30:39→10:31:01、10:34:02→10:34:24、10:37:25→10:37:48 三帧 |
| 所有刷新间隔 ≥180 秒 | **未完全证明** | 可测的间隔只能给秒级范围（见 §3.1）；09:49 左右离线帧无日志，其前后间隔不能用日志证明。不能据此宣称“所有刷新间隔”都已证明 |
| 发出的 stats 快照留存 | **未满足** | host 只打印 `board: OK`，没有记录 JSON；`.venv/prod-stats-sample.json` 是 10:35 的 `--dry-run --once` 样本，不是现场发出帧。替代依据是 host 每 10 秒 OK 的时间戳、`planes`/`done` 时间和用户屏幕时间；不能还原现场全字段 |
| 无故障 | 通过 | 所有日志无 `DIAG epd fault`、`DIAG display stopped`、`warn refresh_fast`、`ERR` |
| 像素数估计作判据 | 未使用 | 未实测的像素数只作参考；判据是 Q1/Q2/Q3 的用户文字和实际日志 |
| 沙箱限制 | 无 | danger-full-access；PlatformIO、串口、主机都实际运行；未绕到其他工作树 |
| 上传 bin 是否就是 P-29 审核 bin | 待负责人确认 | 本地 SHA `ECD7B9C3…C74C1A`，P-29 为 `96e2dadc…bc511`；源码/env 相同，依赖未锁定 |

## 6. 验收缺口、限制与待确认

### 6.1 验收缺口

1. **现场 stats 快照未留存（未满足）**：`host/epaper_host.py` 只记录收到的 `OK`，不打印发出的 stats JSON；本次也没有串口 TX 抓包或代理。`.venv/prod-stats-sample.json` 是 10:35 的 dry-run 样本，只说明字段和当时采集值，不是刷新帧对应的现场发出内容。替代依据是 host 每 10 秒的 `OK` 时间、`planes`/`done` 时间和用户报的屏幕时间；它能支持“数据在更新”，但不能还原现场 stats 的完整字段。
2. **所有刷新间隔未完全证明**：09:49 左右那次离线刷新没有监听日志，时间只能由 host2 的下一帧反推；它前后的间隔没有日志。可测的其它间隔也只能按 host 秒级时间戳给范围（§3.1）。因此不能把“所有刷新间隔 ≥180 秒”写成已证明；只能说已测的间隔符合固件规则，未测的一次没有被日志覆盖。
3. **Q3 时间对应为推断**：用户补答 10:33 的时间是 10:34:15，落在 10:34:02–10:34:24 的刷新窗口内；10:33 与这次刷新所用的 stats 一致，但回答时刷新未完成。因此“10:33 对应 10:34:02 这次刷新”只能是推断，不能严格对应到完成的 10:34:24 帧。

### 6.2 其他限制与待确认

4. **间隔精度**：host 日志只有秒级；host2 完成到离线帧的表观范围是 179.8–180.8 秒，不能写成单点 180.7 秒；下限低于 180 是秒级量化和接收延迟造成的，不能据此判定固件违反 180 秒规则。固件规则是 `EPD_TRI_MIN_REFRESH_MS=180000`。
5. **bin SHA 与 P-29 不同（待负责人确认）**：本地重建 `ECD7B9C3…C74C1A`，P-29 记录 `96e2dadc…bc511`。源码 HEAD、env 和三个关键 flags 相同，Flash 占用也同为 350797 B；差异最可能来自依赖版本，本次没有锁定。上传物不是 P-29 的逐字节产物。是否接受由负责人决定；按审核要求不重烧。
6. **host 不识别 `DIAG` 行**：主机把它打印为 `unrecognized serial line (check port/baud/firmware)`，但原样保留了 `DIAG` 内容；这是主机日志分类和 handoff 预期不一致，不是屏幕故障。因此主机日志的刷新时间只有秒级；离线监听日志有毫秒。没有改 `host/`。
7. **沙箱限制**：本次没有只读沙箱限制，见 §2.1；PlatformIO 版本/构建/上传、串口和主机都实际运行。
8. **主机 PID 35148 仍在运行（待负责人确认）**：它用 WMI 脱离本次运行启动，仍占用 COM3。是否保持运行由负责人定；本次按审核要求没有停止或重启。停止方法：写 `.venv/host3.stop`，`host_runner.py` 会触发主机 `bye` 并关闭串口；不要拔 USB。
9. **merge 未执行**：用户说“可以了，先merge吧”。合并不在本执行任务权限内，交负责人处理；本任务没有合并、没有改固件默认值。
10. **没有做的**：没有重复校准实验；没有上传其他 env；没有轮刷 profile/极性；没有回刷旧默认；没有额外复位；本次修改只动本文档，没有重烧、复位、停止主机或重跑 Q1–Q3。原始日志和备份都在 `.venv/`（git 忽略），不入库。

## 7. 最终状态

| 项 | 值 |
|---|---|
| 板上固件 | 正式 `waveshare_esp32_42tri`，版本 1.1.0，test_pattern=0，v2_old，ry_invert=0 |
| 上传 bin | SHA-256 `ECD7B9C3AFF76E611D6C79BBAA6F063306E9F5D533D409969B5B1FD332C74C1A`（是否接受待负责人确认） |
| 主机 | 截至 10:37:56 运行中，PID 35148（WMI 创建，pythonw）；日志 `.venv/prod-host3.log`；是否保持运行待负责人确认 |
| 最后刷新 | 10:37:48 完成，ONLINE；记录时 10:37:56，下一次最早约 10:40:48 |
| 串口 | COM3，仅主机占用；没有第二个采集程序 |
| 安全停止 | 主机未停止，仍在正常运行；没有 fault。停止方法：写 `.venv/host3.stop`，runner 会走 `bye` 并关闭串口；不要拔 USB |
| 本次修改 | 只改本报告；没有重烧、复位、停止主机或重跑 Q1–Q3 |

## 8. 文件与复现

新增（本次修改未改这些文件）：

- `docs/tricolor-production-bringup.md`（本报告）
- `tools/bringup_serial.py`：`quiet`/`reset`/`listen` 三种被动串口采集；先设 DTR/RTS 再打开，不写数据；`reset` 只发一次 100 ms RTS 脉冲。
- `tools/host_runner.py`：运行官方 `host/epaper_host.py`，用 stop 文件触发 KeyboardInterrupt，走主机自己的 `bye`/`close`；不修改 host 源码。

忽略目录日志：

- `.venv/prod-quiet.log`、`.venv/prod-upload.log`、`.venv/prod-boot.log`
- `.venv/prod-host.log`、`.venv/prod-host2.log`、`.venv/prod-host3.log`
- `.venv/prod-offline.log`
- `.venv/build-prod.log`、`.venv/pip-platformio.log`
- `.venv/prod-stats-sample.json`（10:35 的 dry-run 样本，仅说明 stats 字段，不代表刷新帧）

复现命令（仓库根目录，PowerShell）：

```powershell
python tools\bringup_serial.py COM3 255 quiet --log .venv\prod-quiet.log
# PASS 后 30 秒内：
python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM3
# 上传结束起满 300 秒后：
python tools\bringup_serial.py COM3 90 reset --log .venv\prod-boot.log
# 然后启动主机（或由 host_runner 控制停止）：
python host\epaper_host.py --port COM3 --log .venv\prod-host.log
```

## 9. 审核意见处理对照

| 审核意见 | 本次处理 |
|---|---|
| 1. 现场 stats 快照未留存 | §5 明确写“未满足”；§6.1 第 1 条写清替代依据和不能还原的内容 |
| 2. 180 秒间隔精度 | §3.1 改为范围；§4.4 和 §5 不再写单点 180.7 秒；说明秒级时间戳和接收延迟 |
| 3. 09:49 无日志离线帧 | §3 标“无监听日志”；§5 改为“所有刷新间隔未完全证明”；§6.1 第 2 条展开 |
| 4. Q3 时间回答在刷新窗口内 | §3 写 10:34:15；§4.5 和 §6.1 第 3 条标为推断，不再说严格对应 10:34:02 |
| 5. 沙箱限制 | §2.1 写“无只读沙箱限制”；§5/§6.2 再列 |
| 6. bin 与 P-29 不同 | §1、§5、§6.2 标“待负责人确认是否接受”；不重烧 |
| 7. 主机 PID 35148 仍运行 | §7 写停止方法；§6.2 第 8 条写“是否保持运行由负责人定”；本次未停止 |
