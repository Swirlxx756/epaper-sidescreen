# 仪表盘 v2 协议（主机 → 固件）

适用屏幕：4.2 寸三色 400×300。布局：左栏 TOKENS / QUOTA（总量 / 额度），右栏 ACTIVITY 日历热图 + TREND 趋势 + MODELS 模型排行，右上角鼠标电量和在线图标，左下角数据时间。

## 原则

- **沿用 v1 的帧**：一行一个 JSON 对象，`\n` 结尾，单行 ≤ 1024 字节（含 `\n`），115200 8N1，每条合法消息回 `OK`。v1 的 `stats` / `ping` / `full_refresh` 保留不变。
- **与传输无关**：同样的行以后可以走 WiFi（TCP）或 BLE，固件的解析不依赖 `Serial`。
- **主机算好、固件只画**：所有数字由主机格式化成字符串；新鲜度、告警由主机判断后用状态字段告诉固件。固件没有时钟，不自己算时间。
- **v2 消息带 `"v":2`**。固件收到任一 v2 消息后切到 v2 界面；之后再收到 v1 `stats` 就切回 v1 界面（便于回退）。
- **分块、各自完整**：每种消息是该区块的完整快照，后到的覆盖先到的；某块从没收到过就显示占位（`--` / `NO DATA`）。不做多包组帧。
- 主机每 10 秒发一轮 `dash` + `mouse`；`quota`、`models` 每 60 秒或内容变化时发；`heat` 每 10 分钟或内容变化时发。固件按「显示内容是否变化」决定刷新，三色屏仍是上次刷新结束后至少 180 秒、24 小时保底。
- 缺失值一律 `null` 或省略，固件显示 `--`；`0` 是真实的 0。

## 状态字段 `st`

所有区块共用：`"ok"` 正常 / `"stale"` 数据过期但还显示旧值（固件在区块标题右侧画反色小标签 `STALE`）/ `"na"` 取不到（固件显示 `--`，不画旧值）。省略 = `"ok"`。

主机判断规则：Token Monitor 数据的观测时间（设备 `updatedAt`）距今 ≤ 15 分钟为 ok，15 分钟–2 小时为 stale，超过 2 小时或读不到为 na。鼠标：最近一条报告 ≤ 10 分钟为 ok，10–60 分钟 stale，否则 na。

## 消息

### `dash`：TOKENS 块 + 左下角时间

```json
{"v":2,"type":"dash","st":"ok","time":"10-28 20:20",
 "main":{"l":"TODAY","tok":"1,430,736,150","cost":"$363.69"},
 "alt":{"l":"TOTAL","tok":"7.43B"}}
```

- `main`：展开显示的周期（主机配置 `primary`：`today` / `total`），`tok` 是**完整数字带千分位**，固件按宽度自动选字号；`cost` 只显示这一个。
- `alt`：另一个周期，缩写成小字（`TOTAL 7.43B` 或 `TODAY 1.43B`）。
- 今日 = 两台电脑 today 之和；累计 = allTime 之和。
- `time`：数据更新时间（Token Monitor 设备最新的 `updatedAt`，主机本地时间 `MM-DD HH:MM`），画在屏幕左下角。整屏只有这一个时间。

### `quota`：额度（最多 4 家）

```json
{"v":2,"type":"quota","st":"ok","p":[
  {"n":"Claude","plan":"Max 5x","i":[{"l":"5h","left":83,"rst":"4h29m"},{"l":"Wk","left":60,"rst":"5d7h"}]},
  {"n":"Codex","plan":"Plus","i":[{"l":"5h","left":53,"rst":"1h55m"},{"l":"Wk","left":93,"rst":"6d20h"}]},
  {"n":"Antigrav","plan":"Pro","i":[{"l":"5h","left":100,"rst":"4h59m"},{"l":"Wk","left":97,"rst":"1d20h"}],
   "txt":[{"s":"C/G 72%/64%"},{"s":"4 Argon 0%","w":1}]},
  {"n":"DeepSeek","plan":"PAYG","bal":"¥38.66"}]}
```

- `i`：条形图项，每家最多 2 项（5h、Wk）。`l` ≤ 4 个字符；`left` 0–100（剩余百分比），`null` = 未知；`rst` 重置倒计时，可省略。
- `txt`：不画条、只写一行字的项，各段之间留空；`w:1` 表示该段告警（剩余 ≤ 10），固件把这一段画成反色。Antigravity 的 Claude/GPT 组写 `C/G 5h%/周%`，Argon 写 `4 Argon 周%`；Claude 带标签的周窗口写 `Fable 94%`；余额类（DeepSeek）写今日花费 `Today ¥7.42`（与 `bal` 同时出现）。
- `bal`：余额类，写在该家标题行右侧。
- 告警：条形项 `left` ≤ 10 且该家 `st` 为 ok 时，额度条外框和剩余部分用强调色。

### `models`：模型排行（最多 5 项）

```json
{"v":2,"type":"models","st":"ok","scope":"TODAY","m":[["claude-opus-5-5","750M",52],["claude-sonnet-5-5","403M",28]]}
```

每项 `[名称, token 字符串, 占比整数%]`，按 token 降序，占比的分母是该范围的总量。`scope` 跟着 `primary` 走：`TODAY` = 两台电脑今天的模型之和，`TOTAL` = allTime；标题画成 `MODELS (TODAY)`。名称太长由固件截断加 `~`。

### `heat`：活动热图 + 趋势（同源同区间）

```json
{"v":2,"type":"heat","st":"ok","start":"2026-07-20","end":"2026-10-28","rows":7,
 "d":"-------…0012345…","t":"------…AZz09…","peak":"1.41B","active":46}
```

- 区间按**整周**取：最近 `heat_weeks` 周（主机配置，默认 5），`start` 是最早那周的**周一**，`end` 是今天；长度 = (heat_weeks−1)×7 + 今天是周几(周一=1…周日=7)。`d` / `t` 的第 i 个字符是 `start` 之后第 i 天。固件按字符串长度画（不写死）。
- 热图排成**日历**：7 列（周一…周日，不标星期），每周一行，从左往右、从上往下填，最旧一周在最上面，今天在最后一行；默认 5 周 = 5 行 × 7 列的大方格。`rows` 字段保留但固件不再使用。
- 每格是方格、描边为黑。
- `d`：每天的密度档 `'0'`–`'8'`，或 `'-'` = 未知（Token Monitor 还没开始记录的日子）。档位：该日 token ÷ 区间内已知日最大值 r；`0` = 0 token，`k`（1–8）= (k−1)/8<r≤k/8，即 ceil(r×8)，每档步长 1/8。
- `t`：每天的趋势点，Base64 字母表（`A–Z a–z 0–9 + /`）里的一个字符，表示 0–63 的高度（相对 `peak`），`'-'` = 未知（断线）。
- `peak`：区间内已知日最大 token（已格式化）；`active`：区间里 token>0 的天数。
- 固件画法：
  - 热图：档 0 只描边；档 1–8 用 **4×4 规则点阵**（白 / 红）填进格子，每档多 2/16 红点，档 8 纯红；未知格用虚线描边（四角为黑）；今天在格子下方画小三角。
  - 趋势：与热图同一时间轴（线性，不分段），平滑曲线，**只画曲线、不填充、不画坐标轴**；未知日按 0。保留标题右侧 `peak` 和下方 3 个日期。
  - 文字、描边永远实心黑；黑白屏上红退化为黑灰度。

### `mouse`：鼠标电量

```json
{"v":2,"type":"mouse","st":"ok","pct":68,"chg":false,"at":"19:39"}
```

- `pct` 0–100 或 `null`；`chg` 充电中（不确定就省略）；`at` 最近一次读到的时间。
- `st`：`ok` / `stale` / `na`，另外 `"off"` = 接收器在但鼠标没上报（休眠 / 关机）。
- 告警：`pct` ≤ 15 且 `st` 为 ok 时，电池填充画成强调色。

## 固件回复

v2 消息与 v1 一样回 `OK` / `ERR <原因>`。`READY` 行改为 `READY epaper-sidescreen v2 <panel> <宽>x<高>`，主机据此知道固件支持 v2；收到 `v1` 的 READY 或握手 ping 后发现不支持（对 v2 消息回 `ERR bad_version`）时，主机退回 v1 `stats`。

## WiFi 传输（固件 1.3.0 起）

消息内容和回复规则与串口完全相同，只是多一种传输方式。USB 串口和 WiFi 可以同时在线，回复发回给发这一行的那条连接。

### 连接

- 板子连上 WiFi 后，在 **TCP 7330** 端口等上位机连接。同一时间只服务一个 TCP 客户端；新客户端连上时，旧的被断开。
- 客户端连上后，板子先发一行 `READY epaper-sidescreen v2 <panel> <宽>x<高>`，之后一行 JSON 进、一行 `OK` / `ERR <原因>` 出，和串口一样。
- 上位机的端口写法：`tcp://<IP 或主机名>[:端口]`（端口默认 7330）。串口仍写 `COM3`。
- 任何传输上收到的有效消息都算"在线"（`OFFLINE_TIMEOUT_MS` 不变）。
- 固件 1.3.1 起，`DIAG ...` 诊断行除了 USB 串口，也发给当前 TCP 客户端（刷新完成 `DIAG epd refresh done ...`、驱动故障 `DIAG epd fault ...` / `DIAG display stopped ...` 等）。屏幕已故障时，新连上的客户端在 `READY` 之后马上收到这两行。故障后板子照常回 `OK`，只是不再刷新，要按 EN 复位键重启。

### 发现（UDP 7331）

- 上位机向 `255.255.255.255:7331`（以及各网卡的子网广播地址）发一个 UDP 包，内容是 `{"v":2,"type":"discover"}`。
- 板子单播回给发送方一行 JSON：

```json
{"v":2,"type":"here","name":"epaper-sidescreen","id":"a1b2c3","ip":"192.168.1.50","port":7330,"fw":"1.3.0","busy":false}
```

- `id`：MAC 后 6 位十六进制，用来区分多块屏；`busy`：当前是否已有 TCP 客户端。
- 广播被路由器拦住时（少数 Mesh 路由器会拦 2.4G 和 5G 之间的广播），上位机改用手动填的 IP 或上次连过的地址。

### 配网命令（只接受 USB 串口）

从 TCP 发来这些命令时回 `ERR usb_only`。

| 命令 | 作用 | 回复 |
|---|---|---|
| `{"v":2,"type":"wifi_scan"}` | 扫描附近 WiFi（约 2–4 秒） | 先一行 `WIFI {"type":"scan","nets":[{"ssid":"Home-2.4G","rssi":-52,"sec":true}, ...]}`（按信号强弱排序，最多 20 个，同名去重），再 `OK` |
| `{"v":2,"type":"wifi_set","ssid":"...","pass":"..."}` | 保存到 NVS 并马上去连 | `OK`（只表示已保存；连接结果看后面的 `WIFI status` 行） |
| `{"v":2,"type":"wifi_status"}` | 查询 | 先一行 `WIFI status`，再 `OK` |
| `{"v":2,"type":"wifi_clear"}` | 清掉保存的 WiFi 并断开 | `OK` |
| `{"v":2,"type":"reset_settings"}` | 清掉 WiFi 和保存的最后一屏（恢复出厂） | `OK` |

- `ssid` 1–32 字节，`pass` 0–63 字节（0 = 开放网络）；超出回 `ERR bad_field ssid` / `ERR bad_field pass`。
- 板子的 WiFi 状态变化时（连上、断开、失败），会主动在 **USB 串口**上发一行：

```
WIFI {"type":"status","st":"connected","ssid":"Home-2.4G","ip":"192.168.1.50","rssi":-52,"port":7330,"id":"a1b2c3"}
```

  `st`：`off`（没配过）/ `connecting` / `connected` / `failed`（密码错或找不到网络，之后每 30 秒重试）。开机在 `READY` 之后也发一次。
- 密码不会出现在任何回复和日志里。
- 恢复出厂也可以在板子上做：开机后长按 BOOT 键（GPIO0）5 秒，效果同 `reset_settings`，串口打印 `DIAG settings cleared`。

### 断电保存（NVS）

- 命名空间 `wifi`：`ssid`、`pass`。
- 命名空间 `snap`：最近一次收到的 5 条 v2 消息原文（`dash` / `quota` / `models` / `heat` / `mouse` 各一条）。
  - 内容有变化、且距上次写入至少 10 分钟时才写，减少闪存磨损；断电最多丢最近 10 分钟的变化。
  - 开机时如果有保存的消息，先把它们重放进界面，开机画面直接画这份仪表盘（右上角显示离线），不再先画 waiting for host。之后按正常的 180 秒规则刷新。

## WiFi 升级固件（固件 1.3.1 起）

只在 TCP 连接上做；USB 串口照旧用 esptool 刷。

### 配对码

- `{"v":2,"type":"pair"}`（**只接受 USB 串口**，TCP 上回 `ERR usb_only`）：回一行 `WIFI {"type":"pair","token":"<16 位十六进制>","id":"a1b2c3"}`，再回 `OK`。
- 配对码第一次被要的时候由板子随机生成，存在 NVS 命名空间 `ota`（键 `token`），之后不变；`reset_settings` / 长按 BOOT 恢复出厂会清掉它，下次再要时换一个新的。
- 上位机把它存在 `host/config.json` 顶层的 `ota_token`。配对码不进日志。

### 升级流程

1. 上位机发 `{"v":2,"type":"ota_begin","size":<字节数>,"md5":"<32 位小写十六进制>","token":"<配对码>"}`。
   - 解析错误：`ERR missing_field size|md5|token`、`ERR bad_field size|md5|token`（`size` 是 1–16777215 的整数，`md5` 32 位十六进制，`token` 1–32 字节）。
   - 从 USB 串口发来：`ERR tcp_only`。
   - 配对码不对或板子还没生成过：`ERR ota_token`；比 OTA 分区大：`ERR ota_too_big`；闪存准备失败：`ERR ota_begin`。
2. 板子回 `OK` 之后，这条 TCP 连接上紧接着的 `size` 个字节都是固件原文（`.pio/build/<env>/firmware.bin`），不再按行解析。上位机在这期间不能发别的消息。
3. 收满 `size` 字节后，板子校验 MD5 并写好启动分区，回一行：
   - `OK`：已写入；板子接着发 `DIAG ota done, rebooting`，约 0.5 秒后断开并重启。
   - `ERR ota_md5`（校验不对）/ `ERR ota_write`（写闪存失败）/ `ERR ota_end`（其他）：板子不切换固件，回到按行收消息。
4. 中途断开、新客户端连上、或者 10 秒收不到数据：放弃本次升级（超时时先回 `ERR ota_timeout`），旧固件不受影响。
5. 升级期间不刷新屏幕；数据照常在升级完成后的下一轮推送。

### 自动回滚

- 通过 WiFi 刷入的新固件第一次启动后处于"待确认"状态。有 TCP 客户端连上，或者收到第一条有效消息，它才被确认。
- 确认之前如果板子重启（新固件起不来、死机重启、按复位、断电），引导程序自动回到上一个固件。
- 用 USB 刷的固件不需要确认。

### 版本

- 每个新 TCP 客户端在 `READY` 之后都会收到 `DIAG fw version=<版本> test_pattern=<0|1>`，上位机可以据此确认升级后的版本。
