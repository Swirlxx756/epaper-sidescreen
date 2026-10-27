# 4.2 寸三色屏联调记录

2026-10-28，本工作区 `e412e8d` 已包含 P-18 的 `2e5ea63` 与 P-19 的 `f8ab580`，无需额外合并，无冲突。P-18 的 194 项模拟及三环境构建、P-19 的 19 项模拟测试来自各前置任务的执行与审核记录，本次未重新运行，不能视为实屏验证。

## 本次实测

- Windows 重新枚举仅有 `USB-Enhanced-SERIAL CH343 (COM3)`，状态 OK，VID:PID `1A86:55D3`。串口桥不是芯片型号证据；只操作了这个唯一候选。`python -m serial.tools.list_ports -v` 和 `python host/epaper_host.py --list-ports` 均显示该候选。
- esptool 5.6.0 的有界命令 `python -m esptool --port COM3 --connect-attempts 2 chip-id` 实测为 ESP32-D0WD-V3 revision v3.1；`flash-id` 检测到 4 MiB。结合用户确认的微雪板卡及其固定引脚，使用 `waveshare_esp32_42tri`（`esp32dev`），未使用 S3 环境。
- 烧录前用 `python -m esptool --chip esp32 --port COM3 --baud 921600 --connect-attempts 2 read-flash 0 0x400000 .venv\bringup\flash-backup.bin` 读出 4,194,304 字节，命令成功；该结果来自执行者会话输出，未留存独立备份命令日志，备份文件大小已核对。备份位于 Git 忽略的工作区目录，可能包含凭据，不要提交或公开。先前 115200 备份因速度慢被中断，不能作为完整备份。
- 在工作区内的 PlatformIO Core 6.2.0、espressif32 6.13.0 下运行 `python -m platformio run -d firmware -e waveshare_esp32_42tri` 成功；实际上传命令 `python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM3` 成功，四段写入均报告 hash verified。构建及上传使用工作区内的 PlatformIO core、包和临时目录；上传与校验结果来自执行者会话输出，未留存独立上传日志。
- 上传后等待 45 秒，再通过工作区内临时包装器打开 COM3、复位一次，并调用现有 `host/epaper_host.py` 的常驻主机与串口代码，记录带时间戳的收发。真实 CPU、内存、磁盘及网速约每 10 秒发出；为避免访问工作区外的用户数据，GPU 和 token 采集在此次配置中关闭或指向工作区内不存在的命令，token 字段为 null。原始日志 `.venv/bringup/serial.log` 含机器统计，不入 Git。包装器在复位刚释放时即发送一条 stats，出现一次 `ERR not_object`，随后正常收件；不能据此认定其他原因。
- 06:38:12 收到 `DIAG epd probe cmd=0x2F reads=0xFF,0xFF,0xFF rule=0x01->v2_new,else->v2_old`，以及 `DIAG epd config profile=auto_v2 path=v2_old ry_invert=1 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000`，随后 `READY epaper-sidescreen v1 WS42TRI 400x300`。三次均为 `0xFF`，没有读到用于确认新路径的 `0x01`，因此 `v2_old` 是依照厂商规则进入 else 的兜底默认值，不是板卡或屏幕型号的识别结果；`0xFF` 也可能由 DIN 悬空造成。约 22 秒后 BUSY 释放可作为面板有响应的旁证，不能据此确认型号或实际画面。未轮试 profile 或极性。
- 06:38:35 开机画面全刷报告 `DIAG epd refresh done path=v2_old busy_ms=22140 total_ms=23066`；06:41:58 首次仪表盘全刷报告同样的刷新完成及耗时。按日志秒级时间和后次耗时推算，第二次开始约在第一次完成 180 秒后。期间多次 stats 成功写入及 `OK`，包括刷新期间。第二次刷新走过休眠后的重新初始化路径，但日志没有单独证明初始化每一步；没有进行物理断线恢复试验。
- 执行者会话输出证明上传，串口日志记录协议响应和驱动报告刷新完成；这些均不能证明实际像素、第三色或最终屏幕上显示的快照。JSON v1 没有消息 ID，且没有屏幕观察或快照签名日志，无法从本次记录严格证明显示的是等待期间最新数据；该调度行为仅有 P-18 的模拟证据。执行者无法直接观察屏幕。

## 用户实屏反馈与定位（待解决）

用户在任务评论中先反馈“现在屏幕是红色”，随后在“整屏红色，没有图文”选项下选择 A。该文字反馈表明当前实屏未显示预期图文，画面及颜色正确性尚未通过，异常未解决；执行者没有直接观察屏幕。此前已记录的上传、串口响应与两次驱动报告刷新完成仍然成立，但不代表屏幕显示成功。

根据 `firmware/src/ui.cpp`，开机画面和仪表盘均先填白底，分别绘制文字或数据；因此整屏红且无图文与预期不符，且开机画面的绘制不依赖主机 stats。结合两次刷新完成、BUSY 约 22 秒及持续 OK，单纯主机未发送数据不足以解释这一反馈，但这些日志也不能排除数据传输或屏幕驱动问题。

依据 `firmware/VENDOR_SOURCES.md` 第 2、3 节及 `docs/local-demo-review.md` 第 3.5 节，当前 `auto_v2` 在三次 `0xFF` 后按厂商规则进入 `v2_old` 兜底；这个读值可能是 DIN 读回异常，不能证实路径正确。当前 `ry_invert=1` 在旧路径向 `0x13` 发送反相 RY；厂商另一份旧路径实现发送未反相 RY，白底与红平面显示颠倒是需要核查的一种可能。旧 B/C 路径的初始化、复位和色平面也有差异。屏幕控制器路径、RY 极性、DIN/排线及板卡连接均尚未实测排除；整屏红且无图文不足以将原因唯一归到某个配置或实现缺陷。BUSY 释放只提供面板响应旁证，不能验证写入的像素。

下一步请固件负责人依据上述日志、厂商来源和用户反馈复核 0x2F 读回链路、两平面发送和实际屏幕驱动路径，提出可验证的单一诊断方案及其依据；若需硬件协助，可先断电检查排线是否插牢，以及板卡型号开关位置。板卡手册将列出的 4.2 (B)/(C) 放在 B 档，但现有证据不能只凭三色断定这块未知版本屏的正确档位，不能据此盲目切换。保留当前配置，不自动轮试 profile 或色平面极性；任何后续刷新仍从上次刷新完成起至少间隔 180 秒。完成有依据的修复或诊断后，再采集阶段日志并请用户文字确认有无图文、黑白及第三色表现。当前没有足够证据指定固件代码的具体缺陷或要求修改主机实现。

## 后续使用与边界

指南交接：现有屏幕反馈为整屏红色、没有图文，问题未解决，不应把下面的日常命令描述为已完成实屏显示。用户在仓库 `host` 目录运行 `python epaper_host.py --list-ports`，确认当前端口后可运行 `run_host_tricolor.bat --port <当前COM>`；需要记录主机收到的诊断可用 `run_host_tricolor.bat --port <当前COM> --verbose --log host.log`。日志可能含用户数据，应妥善保管。这个普通入口不会主动复位，因此可能错过此前的启动诊断；本次从启动抓取所用的 `capture.py` 和 `capture-config.json` 是 `.venv/bringup/` 中的临时包装器及配置，均不入库，不是指南所需的日常入口。端口号可能变化，多个候选时需明确指定，不批量试发。主机约 10 秒采样；三色默认从上次刷新完成起至少等 180 秒才再刷新，开机画面完成后首次仪表盘也可能需等待约 3 分钟，再加刷新本身时间。`OK` 仅代表收件，`DIAG refresh done` 仅代表驱动报告完成。不需要照片。

本次主机 README 仍有早期 60 秒文字，实际固件默认值及本记录为 180 秒，后续指南应更新其表述。未修改 `firmware/`、`host/` 或最终指南的受控文件。临时工具及备份放在被忽略的 `.venv/bringup/`；构建输出在 `firmware/.pio/`。第一次 PlatformIO 工具包安装时，其 pip 子进程意外读取了工作区外的系统 pip 缓存，违反了 cwd 边界；发现后中断并设置 `PIP_NO_CACHE_DIR=1` 重启，后续禁用该缓存。核查会话命令：Python 解释器从工作区外的系统安装位置运行，初次串口枚举也调用了系统 Python 的 pyserial；这些是其他工作区外程序或模块读取。未做文件访问跟踪，无法确认 esptool、pip 或 PlatformIO 是否还读取了工作区外的全局配置或其他文件，不能断言只有 pip 缓存一项。用户已明确接受这次已发生的边界偏差作为验收例外，违规记录保留。没有安装或卸载设备驱动。
