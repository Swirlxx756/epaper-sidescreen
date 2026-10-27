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
- 执行者会话输出证明上传，串口日志记录协议响应和驱动报告刷新完成；这些均不能证明实际像素、第三色或最终屏幕上显示的快照。JSON v1 没有消息 ID，且没有屏幕观察或快照签名日志，无法从本次记录严格证明显示的是等待期间最新数据；该调度行为仅有 P-18 的模拟证据。本次无法直接观察屏幕。

## 后续使用与边界

用户日常使用在仓库 `host` 目录运行 `python epaper_host.py --list-ports`，确认当前端口后运行 `run_host_tricolor.bat --port <当前COM>`；需要记录主机收到的诊断可用 `run_host_tricolor.bat --port <当前COM> --verbose --log host.log`。日志可能含用户数据，应妥善保管。这个普通入口不会主动复位，因此可能错过此前的启动诊断；本次从启动抓取所用的 `capture.py` 和 `capture-config.json` 是 `.venv/bringup/` 中的临时包装器及配置，均不入库，不是指南所需的日常入口。端口号可能变化，多个候选时需明确指定，不批量试发。主机约 10 秒采样；三色默认从上次刷新完成起至少等 180 秒才再刷新，开机画面完成后首次仪表盘也可能需等待约 3 分钟，再加刷新本身时间。`OK` 仅代表收件，`DIAG refresh done` 仅代表驱动报告完成。可以文字确认屏幕有没有图像、第三色是否正常，不需要照片。

本次主机 README 仍有早期 60 秒文字，实际固件默认值及本记录为 180 秒，后续指南应更新其表述。未修改 `firmware/`、`host/` 或最终指南的受控文件。临时工具及备份放在被忽略的 `.venv/bringup/`；构建输出在 `firmware/.pio/`。第一次 PlatformIO 工具包安装时，其 pip 子进程意外读取了工作区外的系统 pip 缓存，违反了 cwd 边界；发现后中断并设置 `PIP_NO_CACHE_DIR=1` 重启，后续禁用该缓存。核查会话命令：Python 解释器从工作区外的系统安装位置运行，初次串口枚举也调用了系统 Python 的 pyserial；这些是其他工作区外程序或模块读取。未做文件访问跟踪，无法确认 esptool、pip 或 PlatformIO 是否还读取了工作区外的全局配置或其他文件，不能断言只有 pip 缓存一项。没有安装或卸载设备驱动。
