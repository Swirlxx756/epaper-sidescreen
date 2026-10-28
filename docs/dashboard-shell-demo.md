# 仪表盘固定示例入口（P-31）

已完成：复用现有 400×300 固件布局，提供独立的固定示例发送器。顶部显示 `DEMO 12:34`，所有数字都是示例。没有网页，没有真实采集，不读 host/config.json，不调用 psutil、nvidia-smi、tokscale、ccusage，也不需要账号。

待确认：固定示例在实屏上的图文、布局和颜色（P-33 进行中，实屏确认未完成）。P-31 没有打开真实串口、复位或烧录。软件测试和 `OK` 都不代表屏幕通过。三色屏整体进度见 [三色屏上手入口](quickstart-42-tricolor.md)。

## Windows 操作

以下命令在项目根目录的 PowerShell 执行。需要 Python 3.10 或更新版本。先做不接板验证，只需 Python 标准库：

```powershell
python -S host/dashboard_demo.py --dry-run
```

命令只向 stdout 输出一条 JSON，然后退出，不打开串口。`-S` 表示不加载第三方 site-packages，证明此模式不依赖采集组件。

后续硬件任务获准操作、且满足下面的固件前提后，才执行发送。发送只额外需要 pyserial；不要为此安装 host/requirements.txt 中的真实采集依赖。若已有 pyserial，可跳过安装：

```powershell
python -m pip install "pyserial>=3.5"
python host/dashboard_demo.py --list-ports
$demoPort = Read-Host '输入本次选择的 COM 口，例如 COM5'
python host/dashboard_demo.py --port $demoPort --log dashboard-demo.log
```

`--list-ports` 只枚举，不打开端口。USB 提示不能证明板卡身份。每次现场选口，不沿用历史端口；同一串口只运行一个程序。发送模式不要加 `-S`，否则无法加载 pyserial。

按 **Ctrl+C** 停止，程序关闭串口并停止接收线程，常驻模式正常退出码为 0。缺少 pyserial 时返回 1。端口打开失败会记录原因，每 10 秒重试同一个指定端口；端口编号改变时先停止、重新枚举，再用新端口启动。

## 数据与预期画面

输出为 UTF-8、单行 JSON v1，以 LF 结尾，共 250 字节（含 LF），小于现有 1024 字节限制：

```json
{"v":1,"type":"stats","time":"DEMO 12:34","cpu":32,"mem":61,"disk":72,"net_up":"120K","net_down":"3.4M","gpu":92,"gpu_temp":52,"tok":{"block_tokens":"1.2M","block_cost":4.56,"burn_tpm":"3.3K","remain_min":135,"today_tokens":"2.4M","today_cost":8.9}}
```

字段选自 `firmware/src/model.h`、`firmware/src/main.cpp` 的转换逻辑、`firmware/src/ui.cpp` 的现有布局，以及 `firmware/README.md` 的协议 v1。无需修改固件 UI。

| 区域 | 预期内容 |
| --- | --- |
| 顶部黑条 | 左侧 `DEMO 12:34`，持续接收时右侧 `ONLINE`；时间固定，不代表当前时刻 |
| 左侧 CLAUDE TOKENS | 5h block `$4.56`，大字 `1.2M` |
| 左侧明细 | Burn /min `3.3K`，Block left `2h15m`，Today `2.4M`，Today cost `$8.90` |
| 右侧 SYSTEM | CPU `32%`、MEM `61%`、DISK `72%`，对应条形图 |
| 网络 | Net up `120K`、Net down `3.4M`（沿用现有界面的缩写） |
| GPU | GPU `92%` 条形图、GPU temp `52°C`；两字段均提供，GPU 区不会因缺值隐藏 |

三色正式固件预期为白底黑字，分区线及达到告警阈值的条形填充使用第三色；示例 GPU 为 92%，达到现有默认 90% 阈值。实际颜色、文字宽度、是否重叠或裁切仍须实屏确认。`DEMO` 会一直保留，避免把示例数字当成真实统计。

## 发送、应答与刷新

发送器复用 `epaper_host.Link` 和 `encode`：115200、8N1，打开前 DTR/RTS 为 False，不主动复位。连接后先发一次 JSON v1 ping，再每 10 秒发完整的固定 stats。应答读取、READY/OK/ERR 记录、超时告警和 I/O 失败重连沿用原逻辑。静默只告警，不因没收到 READY 而复位或反复开关串口。

10 秒发送周期短于固件 60 秒离线超时，在串口正常接收的前提下保持 ONLINE。它不是屏幕刷新周期；正式三色固件从上一次刷新完成起至少等 180 秒，发送器不发 full_refresh，也不缩短固件等待。固定内容显示后保持不变是正常现象。

`serial port opened` 只代表打开句柄；READY/OK/ERR 代表协议有响应；`OK` 只代表消息收到。遇到 ERR 应检查协议和固件；画面异常或驱动故障时按硬件交接的停止条件处理，不用反复启动、复位来催刷新。

原采集入口 `host/epaper_host.py` 和批处理保持原有采集行为。本轮只把 psutil 导入推迟到 `SystemCollector` 初始化，让演示复用发送逻辑时不要求安装 psutil。

## 固件依赖与后续交接

**正式固件**：P-29 已审核通过。固件 1.1.0，env `waveshare_esp32_42tri`，`v2_old / RY_INVERT=0 / TEST_PATTERN=0`；代码提交 `1280acd`，交接修订 `9a00612`。不要用 `config.h` 的通用默认代替这组 env 参数。

**板上状态**：只能引用带时间的交接，本文没有实时核对。P-32 交接记录：截至 2026-10-28 10:37:56（阿德莱德时间），板上是正式固件 1.1.0，真实采集主机在运行并占用串口。之后用户决定正常停止该主机（P-37 处理中），停止结果未观测。运行本示例前，先确认这个主机已停止、串口已释放，再按本文命令发送。

**设备流程**：需要上传、等待、抓日志或判断停止条件时，按 [联调交接](tricolor-production-handoff.md) 执行。本示例只替换其中真实采集主机的启动命令。不要重复校准，不要缩短等待。有 `OK` 不代表画面正确。

历史：P-31 交付时（2026-10-28）查询 P-29 状态为 in_review，板上最后已知为校准固件。这是当时记录，已被上面两段替代。

实屏仍需确认（P-33 完成前保持待确认）：

- 是否出现完整顶部、Token、系统、网络和 GPU 区，`DEMO` 是否清晰。
- 数字与上表是否一致，有无重叠、裁切，黑/白/第三色是否符合预期。
- 正常持续发送时是否显示 ONLINE。离线和恢复已在 P-32 用真实采集主机取得用户文字反馈（P-32 整体未验收），本示例不重复。

请后续执行者记录所用提交、实际端口、日志，以及用户文字确认的结果。当前软件交付不宣称“屏幕已正常”。

## 软件验证记录

2026-10-28，在本任务 cwd、Windows / Python 3.14 执行：

```powershell
python -m unittest discover -s host/tests -v
python -S host/dashboard_demo.py --dry-run
python -S -c "import sys; sys.path.insert(0, 'host'); import dashboard_demo as d; print('encoded_bytes_including_LF=', len(d.host.encode(d.sample_stats())))"
git diff --check
```

结果：24 项测试全部通过（原有 19 项、新增 5 项）；dry-run 输出上面的单条 JSON；字节数为 250；diff 检查通过。

新增测试核对 v1 完整快照的字段、类型、范围、GPU 可见条件、行长度与换行；禁用采集器、配置读取和 Link 后 dry-run 仍成功；新 Python `-S` 进程中禁止导入 psutil 和执行外部工具仍成功。模拟串口验证 ping 后连续发送 stats、有 OK 和无响应两种情况、115200、DTR/RTS、发送间隔、Ctrl+C 释放句柄及接收线程。原有 host 测试覆盖 OK/ERR、乱码、超时、重连、单次发送和原采集入口回归。

这些是按现有协议和源码做的软件契约检查及模拟测试，没有运行板上解析器，没有打开真实串口，也没有验证屏幕。

改动文件：`host/dashboard_demo.py`、`host/epaper_host.py`、`host/tests/test_dashboard_demo.py`、`docs/dashboard-shell-demo.md`。最终 Git 提交号见本任务交付评论。
