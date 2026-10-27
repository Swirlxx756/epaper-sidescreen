# 4.2 寸三色屏联调记录

记录日期：2026-10-28。下面写的是当天的状态，不代表现在的状态。

## 结果

- **已完成**：固件已上传到 COM3 上的驱动板（ESP32-D0WD-V3，4 MiB flash），四段写入均校验通过。烧录前已备份整片 flash。串口有协议回应，驱动报告两次刷新完成。
- **未解决**：用户反馈屏幕**整屏红色，没有图文**。执行者看不到屏幕，这个问题没有解决。
- **注意**：上传、串口回应和"刷新完成"只说明这些步骤发生过，不证明屏幕上显示了正确画面。不能说屏幕已正常显示。

## 下一步

| 谁 | 做什么 |
|---|---|
| 固件负责人 | 依据下方日志、厂商来源和用户反馈，复核 0x2F 读回链路、两个色平面的发送，以及实际屏幕驱动路径。提出一个可验证的诊断方案，并写明依据。详细推理见 `docs/tricolor-red-screen-diagnosis.md`。 |
| 硬件（需要时） | 先断电，检查排线是否插牢；记录板卡型号开关位置。 |
| 诊断完成后 | 采集阶段日志，再请用户用文字确认有无图文、黑白及第三色表现。负责人未指定。 |

等待期间的规则：

- 保留当前配置。不要自动轮试 profile 或色平面极性。
- 任何后续刷新，都要离上次刷新**完成**至少 180 秒。
- 板卡型号未确认。手册把 4.2 (B)/(C) 放在 B 档，但不能只凭"三色"断定这块未知版本屏的档位，不要盲目切换。

## 尚缺什么

- 用户看到的屏幕表现，目前只有文字反馈。
- 尚未实测排除：屏幕控制器路径、RY 极性、DIN 与排线、板卡连接。
- 板卡开关的正确档位。
- 独立的烧录、上传和备份日志。目前只有执行者的会话输出，备份命令也没有留存日志。
- 主机 README 仍写着早期的 60 秒。实际默认值和本记录都是 180 秒，后续指南要更新。

## 基线

- 本工作区 `e412e8d` 已包含 P-18 的 `2e5ea63` 和 P-19 的 `f8ab580`，无需额外合并，无冲突。
- P-18 的 194 项模拟、三环境构建，以及 P-19 的 19 项模拟测试，来自前置任务的执行与审核记录。本次没有重新运行，不能视为实屏验证。

## 2026-10-28 的过程

1. **确认端口**：Windows 只有 `USB-Enhanced-SERIAL CH343 (COM3)`，状态 OK，VID:PID `1A86:55D3`。CH343 只是串口桥，不能证明芯片型号。只操作了这一个候选。`python -m serial.tools.list_ports -v` 和 `python host/epaper_host.py --list-ports` 都显示它。
2. **识别芯片**：`python -m esptool --port COM3 --connect-attempts 2 chip-id`（esptool 5.6.0）显示 ESP32-D0WD-V3 revision v3.1。`flash-id` 检测到 4 MiB。结合用户确认的微雪板卡和固定引脚，选用 `waveshare_esp32_42tri`（`esp32dev`），未使用 S3 环境。
3. **备份**：烧录前执行 `python -m esptool --chip esp32 --port COM3 --baud 921600 --connect-attempts 2 read-flash 0 0x400000 .venv\bringup\flash-backup.bin`，读出 4,194,304 字节，大小已核对。结果来自会话输出，没有独立命令日志。
   - 备份在 Git 忽略的目录，可能含凭据。不要提交或公开。
   - 之前用 115200 备份，因速度慢被中断，不能作为完整备份。
4. **编译与上传**（工具为工作区内的 PlatformIO Core 6.2.0、espressif32 6.13.0，包和临时目录也在工作区内）：
   - `python -m platformio run -d firmware -e waveshare_esp32_42tri`：成功。
   - `python -m platformio run -d firmware -e waveshare_esp32_42tri -t upload --upload-port COM3`：成功，四段写入均报告 hash verified。结果来自会话输出，没有独立上传日志。
5. **串口观察**：上传后等 45 秒，用工作区内的临时包装器打开 COM3、复位一次，调用现有 `host/epaper_host.py` 的主机与串口代码，记录带时间戳的收发。
   - 主机约每 10 秒发一次 CPU、内存、磁盘、网速统计。GPU 和 token 采集在此次配置中关闭或指向不存在的命令，token 字段为 null。
   - 原始日志 `.venv/bringup/serial.log` 含机器统计，不入 Git。
   - 包装器在复位刚释放时发了一条 stats，出现一次 `ERR not_object`，随后正常收件。不能据此判断其他原因。
6. **串口与刷新日志**（原文，`DIAG` 为驱动诊断行）：

   ```
   06:38:12 收到  DIAG epd probe cmd=0x2F reads=0xFF,0xFF,0xFF rule=0x01->v2_new,else->v2_old
   随后           DIAG epd config profile=auto_v2 path=v2_old ry_invert=1 reset_low_ms=2 busy_timeout_ms=5000 refresh_timeout_ms=45000
   随后           READY epaper-sidescreen v1 WS42TRI 400x300
   06:38:35       DIAG epd refresh done path=v2_old busy_ms=22140 total_ms=23066   （开机画面全刷）
   06:41:58       首次仪表盘全刷，同样报告刷新完成
   ```

   这些日志说明的事：
   - 读到三次 `0xFF`，没有读到用于确认新路径的 `0x01`。所以 `v2_old` 只是厂商规则里 else 的兜底默认值，**不是**识别出的板卡或屏型号。`0xFF` 也可能是 DIN 悬空造成的。
   - BUSY 约 22 秒后释放，只说明面板有响应，不能确认型号或画面。
   - 两次刷新间隔约 180 秒（由时间戳推算）。期间的 stats 写入和 `OK` 正常。
   - 第二次刷新走的是休眠后的重新初始化路径，但日志没有单独证明每一步。没有做物理断线恢复试验。
   - 没有试其他 profile 或极性。

**证据边界**：

- 日志能证明的是：上传成功、协议有响应、驱动报告刷新完成。这些不证明实际像素、第三色或屏幕上的画面。
- JSON v1 没有消息 ID，也没有屏幕观察或快照签名日志。所以无法严格证明屏幕显示的是等待期间最新的数据。这个调度行为只有 P-18 的模拟证据。
- 执行者无法直接观察屏幕。

## 用户反馈与可能原因

- 用户先在任务评论中说"现在屏幕是红色"，随后在"整屏红色，没有图文"的选项下选了 A。
- 按 `firmware/src/ui.cpp`，开机画面和仪表盘都先填白底，再画文字或数据。开机画面不依赖主机 stats。所以"整屏红、没有图文"与预期不符。
- 单纯的主机未发数据，不足以解释这个现象。日志也不能排除数据传输或屏幕驱动问题。

可能原因（均未证实）：

- `auto_v2` 读回 `0xFF` 后按厂商 else 规则走 `v2_old`。这个读值可能是 DIN 读回异常，不能证明路径正确。（依据：`firmware/VENDOR_SOURCES.md` 第 2、3 节，`docs/local-demo-review.md` 第 3.5 节。）
- 当前 `ry_invert=1`，旧路径向 `0x13` 发反相的 RY。厂商另一份旧路径实现发的是未反相的 RY。白底与红平面颠倒，是需要核查的一种可能。
- 旧 B/C 路径的初始化、复位和色平面也与 V2 有差异。

## 日常使用（指南交接）

- 用户在仓库 `host` 目录运行 `python epaper_host.py --list-ports`，确认当前端口。
- 运行 `run_host_tricolor.bat --port <当前COM>`。
- 要记录主机收到的诊断，运行 `run_host_tricolor.bat --port <当前COM> --verbose --log host.log`。日志可能含用户数据，要妥善保管。
- 普通入口不主动复位，可能错过开机时的启动诊断。本次抓启动日志用的 `capture.py` 和 `capture-config.json` 是 `.venv/bringup/` 中的临时文件，不入库，不是日常入口。
- 端口可能变化。有多个候选时要明确指定，不批量试发。
- 主机约每 10 秒采样一次。三色屏默认从上次刷新完成起至少等 180 秒才再刷新。开机画面完成后，首次仪表盘可能也要等约 3 分钟，再加刷新本身的时间。
- `OK` 只代表收到数据。`DIAG refresh done` 只代表驱动报告刷新完成。
- 不需要照片。

## 边界偏差（用户已接受）

- PlatformIO 工具包首次安装时，其 pip 子进程读取了工作区外的系统 pip 缓存，违反 cwd 边界。发现后中断，设置 `PIP_NO_CACHE_DIR=1` 重启，之后禁用该缓存。
- 本次会话中，Python 解释器从工作区外的系统安装位置运行。初次串口枚举还调用了系统 Python 的 pyserial。
- 没有做文件访问跟踪，无法确认 esptool、pip 或 PlatformIO 是否还读取了工作区外的全局配置或其他文件。不能断言只有 pip 缓存一项。
- 用户已明确接受这次偏差作为验收例外，违规记录保留。
- 没有安装或卸载设备驱动。
- 未修改 `firmware/`、`host/` 或最终指南的受控文件。临时工具和备份放在被忽略的 `.venv/bringup/`，构建输出在 `firmware/.pio/`。
