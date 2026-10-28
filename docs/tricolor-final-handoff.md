# 4.2 寸三色屏：最终交接（P-37）

记录日期：2026-10-28。时间均为澳大利亚阿德莱德（UTC+10:30）。本文保留 P-37 在该日期的定稿交接；停机和进程状态均为当时核对结果，P-39 仅合并文档，没有重新查询进程或操作设备。P-32 原报告 [tricolor-production-bringup.md](tricolor-production-bringup.md) 保留历史，不抹掉其中的缺口。

P-40 在 2026-10-28 16:34–16:58 补采了一个有效刷新窗口并正常停止受控发送者；最新状态、停止记录和新证据索引见 §1、§2.1、§3.1、§4.1、§6、§7。P-40 没有重烧、复位或上传，也没有改 P-37 的停机历史。

## 1. 结论

- **P-37 停机时主机已退出，没有再次触发停止。** 本任务开始时 PID 35148 已不存在，全机没有 `python`/`pythonw` 主机进程；P-32 的 host3 日志最后一行是 12:30:38 的 `INFO bye`。没有强杀、没有拔 USB、没有复位、没有打开串口、没有补造 `bye`。
- **P-37 没有重烧、没有重跑 Q1–Q3、没有追加硬件实验。**
- **用户只接受 P-32 报告与异常交接，不是整体功能验收通过。** 三个证据缺口仍在，见 §4。
- **用户已接受 P-32 实际上传的 bin**，SHA-256 为 `ecd7b9c3…c74c1a`；它和 P-29 的 `96e2dadc…bc511` 不是逐字节相同的产物。
- 板上最后已知固件：正式三色 `waveshare_esp32_42tri`，版本 1.1.0，`v2_old`，`RY_INVERT=0`，`TEST_PATTERN=0`。
- **P-40 新窗口（2026-10-28 16:34–16:37）有效。** 前一帧 #1 完成 → p1–p5 五条不同 stats 均 `OK` → 目标帧 #2 完成；p5 为 `time=10-28 16:36`、`cpu=77`、`mem=66`。用户 16:57:24 文字回答 `10-28 16:36`、CPU `77`，两项一致。详见 [新报告](tricolor-update-evidence.md)。
- **P-40 已正常停止。** 16:58:31 停止文件触发，`close_ok=true`，PID 22712 退出，之后没有 python/pythonw 进程；没有留下后台发送者。`bye` 不适用，因为这是受控发送器，不是 `epaper_host.py`。
- P-40 的 stats CPU/内存等是受控测试值，不是真实系统测量；P-40 没有重烧、复位、上传或改固件/主机实现。

## 2. 停机记录

| 项 | 记录 |
|---|---|
| 目标 | P-32 的 host3：PID 35148，WMI 启动，COM3，日志 `.venv/prod-host3.log`（P-32 工作区） |
| 身份依据 | 进程已不存在，**无法读取实际命令行**，也没有 runner stderr。PID 35148 与 `.venv/host3.stop.pid` 的内容一致；日志是 P-32 host3 的 `prod-host3.log`，首行 10:30:38 与 P-32 记录的启动时间一致；COM3 与 P-32 记录一致。按这些证据认定目标是 P-32 `host_runner.py` 启动的主机，但没有命令行原件 |
| 本任务核对时间 | 2026-10-28 15:57 左右 |
| 核对时进程 | `Get-CimInstance Win32_Process` 查不到 PID 35148；全机 `python.exe`/`pythonw.exe` 数为 0；命令行搜索没有 `epaper_host.py`、`host_runner.py`、`run_host*.bat` |
| 日志退出证据 | `prod-host3.log` 最后一行 `12:30:38 INFO bye`；文件 66481 B，mtime `2026-10-28 12:30:38.310`，SHA-256 `81707d719730b384ac2475c346d35be6cb6d9a353d2029779dab148324e3ba97`；之后无写入。没有 runner stderr 或退出码 |
| 停止标记 | `.venv/host3.stop` 不存在；`.venv/host3.stop.pid` 存在，内容 `35148`。本次**没有创建**停止文件 |
| 停止原因 | 从 10:30:38 启动到 12:30:38 恰好 7200 秒，与 `host_runner.py` 默认 `--max-seconds=7200` 吻合。runner 的 stderr 未留存，日志里没有 `stop requested`，因此“到最长运行时间后正常中断”是**推断**，不是直接记录 |
| `bye` 与串口关闭 | `host/epaper_host.py` 在 `KeyboardInterrupt` 分支先打印 `bye`，`link.close()` 在随后的 `finally` 里执行（714–720 行）。所以 `bye` 本身不证明串口 close 已完成；进程已不存在，按代码顺序 close 应已执行，但没有退出码或独立 close 日志，证明程度到此为止 |
| 串口 | `COM3` 仍在系统里，CH343 `1A86:55D3` PnP `Status=OK`；没有主机进程。**没有打开 COM3 验证占用**（本任务只做正常停机，不打开新串口），因此“串口已释放”只按进程证据判断 |
| 结论 | 主机已退出；没有本任务产生的停止标记；退出原因和串口 close 均无独立日志。不得把这次停机写成“本任务执行了 stop 文件”或“观测到退出码 0” |

核对时读取的是 P-32 工作区的 host3 日志（`.venv/prod-host3.log`）、pid/stop 标记（`.venv/host3.stop.pid`、`host3.stop` 是否存在）和 host_runner 工具代码，只作为本次停机目标的证据；没有读该工作区的文档，也没有读或复制凭据配置。其余资料和交付都在本任务 cwd。

### 2.1 P-40 本次停止（2026-10-28）

| 项 | 记录 |
|---|---|
| 目标 | P-40 受控发送器：PID 22712，`pythonw.exe`，WMI 脱离启动，COM3，日志 `.venv/p40-window-20261028T163410.jsonl` |
| 身份依据 | 本次启动返回的 PID 与日志 `start.pid` 一致；命令行含 `tools/refresh_window_capture.py`、`COM3` 和同一日志路径；进程在 16:34:10 创建 |
| 停止方式 | 写 `.venv/p40-window-20261028T163410.stop`；内容为 `P-40 verification complete; user answered 10-28 16:36 / CPU 77; stop requested at 2026-10-28 16:58:31.128 +10:30`（文件带 UTF-8 BOM，日志里该值首字符显示为 BOM 字符，`reason` 仍是 `stop_file`） |
| 停止请求 | 16:58:31.143594 `stop_requested reason=stop_file exit_code=0` |
| 串口关闭 | 16:58:31.168931 `close_ok=true close_error=null` |
| 最终状态 | 16:58:31.169069 `stop`：`tx_count=134`、`rx_count=138`、`window_complete=true`、`window_valid=true`、`final_target_tx_id=7`、`frames_after_target_done=[]` |
| 进程 | 停止后 PID 22712 不存在；16:59 再查 `python.exe`/`pythonw.exe` 数为 0；COM3 仍在 PnP，`Status=OK` |
| `bye` 与退出码 | `bye` 不适用：这是 P-40 受控发送器，不是 `epaper_host.py`。本次能证明的是 `stop_file`、`close_ok=true`、工具退出码 0 和进程消失；不能证明 host 的 `bye` 或系统级句柄审计 |
| 停发后离线刷新 | 最后一条发送 16:58:26.015；按 60 s 离线规则约 16:59:26 转 OFFLINE，B 完成 16:37:50 已超过 180 s，屏幕可能在 16:59:26 后刷新为 OFFLINE，约 16:59:49 完成。**本次没有另开监听器，未观测这一帧** |
| 后台进程 | 没有留下采集器、host 或监听器；stop 文件留在忽略目录 |

## 3. 板上最后已知状态和静置规则（P-37 当时）

| 项 | 值 |
|---|---|
| 板上固件 | 正式 `waveshare_esp32_42tri`，1.1.0，`test_pattern=0`，`v2_old`，`ry_invert=0` |
| 上传 bin | SHA-256 `ecd7b9c3aff76e611d6c79bbaa6f063306e9f5d533d409969b5b1fd332c74c1a`（351168 B，用户已接受） |
| 最后已知刷新 | 12:29:30 `DIAG epd refresh done`，`busy_ms=22144`；12:29:08 的 `planes` 行 `ry_color_px=720`，说明这一帧是在线仪表盘 |
| 最后一条 stats/OK | 12:30:28 `board: OK`（只表示收件） |
| 主机退出 | 12:30:38 `INFO bye`；没有之后的串口或屏幕日志 |
| 屏幕之后会怎样 | 停发满 60 秒后固件应转 `OFFLINE`；下一次刷新最早在最后完成 +180 秒，即约 12:32:30。**这一帧没有日志，属于未观测**；不能把串口关闭等同于“屏幕刚好完成刷新”，也不能写“已全部安全完成” |

### 3.1 P-40 之后（当前，2026-10-28 16:58）

| 项 | 值 |
|---|---|
| 板上固件 | 未重烧、未复位；沿用正式 `waveshare_esp32_42tri`，1.1.0，`test_pattern=0`，`v2_old`，`ry_invert=0`（版本依据 P-37 最后已知；本次运行期 `planes` 只重新确认 `path=v2_old`、`ry_invert=0`） |
| 最后观测到的完成帧 | P-40 目标帧 #2：16:37:50.860910 完成，`busy_ms=22141`，`total_ms=23079`；屏幕内容为 p5 快照 `time=10-28 16:36`、`cpu=77`、`mem=66` |
| 最后一条 stats/OK | 16:58:26.015 的 `hold` stats，16:58:26.025 收到 `OK`；之后停止发送 |
| 发送者 | P-40 受控发送器 PID 22712，16:58:31 正常停止并关闭 COM3；没有 host 在运行 |
| 串口 | COM3，CH343 `1A86:55D3`，PnP `Status=OK`；停止后没有 python/pythonw 进程 |
| 屏幕之后会怎样 | 停发 60 s 后应转 `OFFLINE`（约 16:59:26）；B 完成已超过 180 s，下一次刷新条件已满足，屏幕可能在 16:59:26–16:59:49 刷新为 OFFLINE。**本次未监听，未观测**；不能把停止写成“已看到离线帧” |
| 静置规则 | 如以后还要上传或复位，按 [联调交接 §3.1](tricolor-production-handoff.md#31-上传前的等待) 从最后一条发送 16:58:26 起等 600 s，再做 255 s 静默检查；不要因为发送者已停止就立即复位或上传 |

**静置规则**：如果以后还要上传或复位，按 [联调交接 §3.1](tricolor-production-handoff.md#31-上传前的等待) 处理。状态不明时，从停发时刻起等 600 秒（这里即 12:30:38 之后），再做 255 秒静默检查；不要因为主机已退出就立即复位或上传。核对时（15:57）早已超过这个窗口，但没有新的设备日志，仍不据此宣称屏幕最后一次刷新成功。

## 4. P-32 历史结果（2026-10-28）

用户文字依据（不是本次新测）：

- Q1（09:48 左右）：选 A，白底黑字仪表盘，顶部有时间和 `ONLINE`，左右标题下有红/黄细线。
- Q2（10:30）：选 A，断线后右上角红/黄底白字 `OFFLINE`，时间和数据保留。
- Q3（10:31）：选 A，恢复 `ONLINE`；10:34:15 补答左上角时间 10:33。

证据缺口（保留，不能靠改文档消除）：

1. **现场 stats 快照未留存**：`host/epaper_host.py` 只记录 `board: OK`，不打印发出的 stats JSON；`.venv/prod-stats-sample.json` 是 `--dry-run --once` 样本，不是刷新帧对应的现场发出内容。
2. **所有刷新间隔未完全证明**：09:49 左右有一次离线刷新没有监听日志，前后间隔不能由日志证明；其他间隔也只能按 host 秒级时间戳给范围（例如约 179.8–180.8 秒、180–182 秒），不能写成单点值。
3. **Q3 时间对应是推断**：用户补答 10:33 的评论时间是 10:34:15，落在 10:34:02–10:34:24 的刷新窗口内；`ONLINE` 严格对应 10:31:01 已完成的第一帧，但“10:33 对应 10:34:02 这次刷新”只能推断，不能严格对应到完成帧。

因此，P-32 的结论是“正式图文/颜色、OFFLINE 保留数据、恢复 ONLINE 有用户文字依据；整体验收不完整”。不能写成“最新数据已全部验证”“所有刷新间隔已证明”或“整体功能已验收”。

### 4.1 P-40 新窗口（2026-10-28）

- 16:34:11 打开 COM3（DTR/RTS 均 False）；帧 #1 16:34:27.755 完成；等待期 p1–p5 五条不同 stats 均 `OK`；p5 在 16:36:57.772 写完、16:36:57.785 `OK`；目标帧 #2 在 16:37:28.656 开始、16:37:50.861 完成，`busy_ms=22141`、`total_ms=23079`。
- 用户 16:57:24 文字回答 `10-28 16:36`、CPU `77`，与 p5 及目标帧一致；回答时发送者仍在运行，目标帧后没有新刷新。
- 间隔：前一帧完成 → 目标帧 `EpdTri::display()` 入口 `t0` 约 **180.027 s**（用 `total_ms` 反推；日志没有 render 开始或 tick 的 `now`）；直接看 done→planes 是 180.901 s（多出的 0.874 s 是 planes 前的 `initPanel()` + 两次 `sendPlane()`）；两次完成 **203.106 s**。≥180 s 由固件规则保证，日志未直接测得，只做一致性核对。
- 16:58:31 停止发送者，`close_ok=true`，进程退出，没有后台进程；停发后的离线帧未监听。
- 完整的载荷、TX/OK 表、精度推导、用户回答时间和停止记录见 [P-40 新报告](tricolor-update-evidence.md)。本窗口不改变上面三项 P-32 历史缺口。

## 5. 产物和证据边界

| 项 | 值 |
|---|---|
| 本次实际接受的上传物 | `firmware.bin`，351168 B，SHA-256 `ecd7b9c3aff76e611d6c79bbaa6f063306e9f5d533d409969b5b1fd332c74c1a` |
| P-29 记录的 bin | SHA-256 `96e2dadc255a6d9f2faea902f55745ecc172fbea6d16a98ff318f07bed7bc511`；P-32 记录其 Flash 占用同为 350797 B，未记录文件大小 |
| 两者关系 | 源码 HEAD、env 和三个关键 flags 相同；Flash 占用同为 350797 B；SHA 不同，**不是逐字节相同**。最可能是 PlatformIO 依赖未锁定，重建时解析到了较新的库（GxEPD2 1.6.9、Adafruit GFX 1.13.0 等） |
| 身份判据 | 开机 `DIAG fw version=1.1.0 test_pattern=0` 和 `DIAG epd config ... profile=v2_old path=v2_old ry_invert=0`；实际 SHA 单独记录 |
| 用户决定 | 2026-10-28 05:23 UTC（见 P-32）：接受 `ECD7B9C3…C74C1A`；仅通过报告与异常交接；交执行者正常停止主机；不是整体验收通过 |

不要声称这个 bin 和 P-29 审核的 bin 相同；也不要为了“让 SHA 一致”重新构建或重烧。

## 6. 已完成、未验收、下一步

### 已完成

- P-32 主机已退出；核对到 `bye` 和进程不存在，记录了真实目标、时间和证明边界（§2）。
- P-32 报告和用户决定保留；正式 env 参数、已接受 bin 的完整 SHA、三个证据缺口和日期写入本交接与 [最短指南](quickstart-42-tricolor.md)。
- 主入口删除了“先交照片/型号才能继续”的门槛；异常时改为用文字描述症状。
- P-40 在 2026-10-28 16:34–16:37 采集到一个有效窗口：等待期 p1–p5 五条不同 stats 均 `OK`，p5 最新快照在目标帧开始前 30.871 s 已 `OK`，目标帧 #2 完成；用户 16:57:24 回答 `10-28 16:36`、CPU `77` 与 p5 一致；16:58:31 正常停止发送者，`close_ok=true`，没有后台进程。详见 [P-40 新报告](tricolor-update-evidence.md)。

### 未验收（不能写成通过）

- 整体功能验收（等审核人按本文与 P-40 报告判断）。
- **P-32 旧现场 stats 快照**仍未留存；P-40 只留存了 2026-10-28 16:34–16:37 的新窗口，不能回填 P-32 09:48/10:30 的旧事件。
- **P-32 所有刷新间隔**仍未完全证明（09:49 无日志）；P-40 的新窗口与 ≥180 s 规则一致（`display()` 入口 t0 反推约 180.027 s；规则由固件保证，日志未直接测得），不能推广成“所有间隔”。
- Q3 时间与完成帧的严格对应仍是推断；P-40 与 Q3 无关。
- 停止后的离线刷新：P-37 的 12:32:30 未观测；P-40 停发后的 16:59 左右也未监听、未观测。
- P-40 运行期没有重新打印 `fw version`/`test_pattern`（因为不复位）；版本依据是 P-37 最后已知状态，运行期只确认了 `path=v2_old`、`ry_invert=0`。

### 下一步

- 本任务不再追加实测，不重烧、不复位、不重跑 Q1–Q3；P-40 发送者已停止，没有后台进程。
- 整体验收由审核人按 P-40 新证据和保留缺口判断；不把新窗口写成所有间隔、旧事件都已通过，也不改 P-32 报告。
- 日常使用按 [最短指南](quickstart-42-tricolor.md)；安装设置和受控联调步骤按 [P-29 联调交接](tricolor-production-handoff.md)（其中 P-29 的“板上仍是校准固件/未实屏验证”是 2026-10-28 当时的状态，已由 P-32 的结果更新，见本文 §3、§4）。

## 7. 文档和命令索引

| 内容 | 位置 |
|---|---|
| **P-40 新窗口报告（载荷、精度、用户文字、停止）** | [tricolor-update-evidence.md](tricolor-update-evidence.md) |
| **P-40 采集/发送工具** | [tools/refresh_window_capture.py](../tools/refresh_window_capture.py)，SHA-256 `C22DCCF051170E5A2E2C7A751FB278FE705553A4AE106E3385977C03AC771E67` |
| **P-40 现场原始日志（忽略目录）** | `.venv/p40-window-20261028T163410.jsonl`，SHA-256 `B7B9B41DEA68B5F7D286A92AB6E8093539C7DA293A418B82316F0019679D656C` |
| **P-40 可读日志** | `.venv/p40-window-20261028T163410.jsonl.log`，SHA-256 `624FEA2B3CCF47C65BFEDD3B4F846D4AC31231F0CD8E4BBAEECDB3D9E3D2C82C` |
| **P-40 工具自检（非现场）** | `.venv/p40-tool-selftest.jsonl`，SHA-256 `DF22092B7EB80EA65F0EC3F5A4997B3AA3C5B93BB5B92F58385DEB3C2C69D7D5`；PASS 在 `.venv/p40-tool-selftest.stdout.txt`；限制核对见 `.venv/p40-tool-selftest.check.txt` |
| 最短日常使用、构建上传、主机启停、等待和异常 | [quickstart-42-tricolor.md](quickstart-42-tricolor.md) |
| P-32 联调报告（历史，保留缺口） | [tricolor-production-bringup.md](tricolor-production-bringup.md) |
| P-29 安装设置、选端口、受控联调、停止条件 | [tricolor-production-handoff.md](tricolor-production-handoff.md) |
| 主机参数、退出码、日志和正常停止 | [host/README.md](../host/README.md) |
| 固件参数、协议和诊断行 | [firmware/README.md](../firmware/README.md) §9 |
| 黑白屏通用指南和三色入口 | [guide.md](guide.md) |

`firmware/README.md` §9 的参数表和诊断行仍有效，但其中“正式仪表盘实屏待验证”是 P-29 当时的状态；本任务按范围没有改 `firmware/`，当前状态以本交接为准。

## 8. 本任务没有做

- 没有重烧、复位、拔 USB、上传或打开串口。
- 没有按历史 PID 强杀进程，也没有在新工作区创建同名 stop 文件。
- 没有重跑 Q1–Q3，没有追加软件测试或硬件实验。
- 没有改 `firmware/`、`host` 代码或设备采集脚本。
- 没有读取或复制凭据配置，没有把令牌写入文档或评论。

P-40 追加（2026-10-28）：

- 新增 `tools/refresh_window_capture.py`、`docs/tricolor-update-evidence.md`，并更新本文。
- 只打开 COM3 做受控收发；没有重烧、复位、上传或拔 USB；停止时关闭串口；没有留下后台进程。
- 没有改 `firmware/`、`host/`、P-32 旧报告或历史缺口。
- Lanes 通过当前 run 的 MCP 配置调用；只读当前 run 的配置，没有读其他工作树日志、Downloads 或独立凭据文件，也没有把令牌写入文档或评论。
- 修订（2026-10-28）：按审核意见只改文字/表格，未重新采集；修正 `0.874 s` 的归因、`t0` 的定义，补充写入开始列和自检实际输出。
