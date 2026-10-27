# 墨水屏副屏 · 电脑端程序

Windows 上运行的 Python 程序。它每 10 秒采集一次系统状态（CPU、内存、磁盘、网速、NVIDIA GPU）和 AI token 用量（默认通过 tokscale 获取，也可以改用 ccusage），然后按协议 v1 通过 USB 串口发送给 ESP32。协议说明见 `firmware/README.md` 第 6 节。

## 1. 安装

1. 安装 Python 3.10 或更高版本。安装时勾选 “Add python.exe to PATH”。
2. 安装依赖：

   ```bat
   cd host
   pip install -r requirements.txt
   ```

3. token 数据默认来自 [tokscale](https://github.com/junhoyeo/tokscale)，也就是 Token Monitor 桌面程序内置的统计引擎：
   - 装了 Token Monitor 就不需要再装别的。程序会自动使用它自带的 `tokscale.exe`，位置是 `%LOCALAPPDATA%\Programs\Token Monitor\resources\app.asar.unpacked\node_modules\@tokscale\cli-win32-x64-msvc\bin\`。Token Monitor 不需要处于运行状态，它的设置也不用改。
   - 没装 Token Monitor 时，可以单独安装：`npm i -g tokscale`。程序会优先使用 PATH 里的 `tokscale`。
   - Claude 官方额度（Session/Weekly %）由 `tokscale usage` 读取本机的 Claude Code 登录状态获得，需要联网。
   - 也可以在 config 里设置 `"token_source": "ccusage"`，改用 [ccusage](https://github.com/ryoppippi/ccusage)（`npm i -g ccusage`）。ccusage 只统计 Claude Code，也没有官方额度。
   - 工具没有安装，或者调用失败时，`tok` 里对应的字段为 `null`，屏幕上显示 `--`，程序照常运行。
4. GPU 数据需要能在命令行运行 `nvidia-smi`。没有这个命令时不发送 `gpu` 和 `gpu_temp`，屏幕上的 GPU 两行会隐藏。

## 2. 运行

```bat
python epaper_host.py --dry-run --once   不开串口，只打印一条 JSON，用来自测
python epaper_host.py --list-ports       列出串口，并显示自动探测会选哪一个
python epaper_host.py                    自动探测串口，一直运行
python epaper_host.py --port COM5        指定串口
python epaper_host.py --interval 5       每 5 秒发送一次
python epaper_host.py --once             发送一条后退出（会打印板子回复的 OK/ERR）
python epaper_host.py -v                 输出调试日志
python epaper_host.py --log host.log     日志同时写入文件
```

也可以直接双击 `run_host.bat`。程序出错退出时，窗口会停住，方便查看错误信息。命令行参数可以直接加在后面，例如 `run_host.bat --port COM5`。

- **自动探测串口**：优先选择 Espressif 原生 USB（VID `303A`，即 ESP32-S3 的 USB 口），其次是 CH340/CH343/CH9102（VID `1A86`）和 CP210x（VID `10C4`）。如果电脑上同时接着多块这样的板子，请用 `--port` 指定。
- **断线重连**：拔掉 USB 或写串口失败后，程序每 5 秒重新探测并连接一次。
- **日志**：日志输出到 stderr。连接成功后程序会先发一条 `ping`，板子回复的 `READY`、`OK` 和 `ERR ...` 都会打印出来。
- **token 数据**：tokscale 或 ccusage 在后台线程里运行，每 60 秒刷新一次（需要联网的额度查询每 180 秒一次）。主循环使用缓存的结果，所以这些工具运行慢或者卡住都不会影响发送。

## 3. 配置文件（可选）

把 `config.example.json` 复制为同目录下的 `config.json`，然后修改。命令行参数的优先级高于配置文件。也可以用 `--config 路径` 指定其他配置文件。

| 键 | 默认值 | 说明 |
|---|---|---|
| `port` | `null` | 串口号，例如 `"COM5"`。`null` 表示自动探测 |
| `baud` | `115200` | 波特率，必须和固件一致 |
| `interval` | `10` | 发送间隔（秒） |
| `token_source` | `"tokscale"` | token 数据源：`"tokscale"` 或 `"ccusage"` |
| `token_interval` | `60` | token 数据的刷新间隔（秒） |
| `token_timeout` | `45` | 单次命令行调用的超时时间（秒） |
| `tokscale_cmd` | `null` | tokscale 的路径。`null` 表示先在 PATH 里找，找不到再用 Token Monitor 自带的 exe |
| `tokscale_clients` | `null` | 统计哪些工具。`null` 表示全部（和 Token Monitor 的默认视图一致）；只统计 Claude Code 填 `"claude"`，多个用逗号分隔，例如 `"claude,codex"` |
| `limits_interval` | `180` | `tokscale usage`（官方额度，需要联网）的刷新间隔（秒） |
| `ccusage_cmd` | `null` | ccusage 的路径。`null` 表示在 PATH 里查找 `ccusage.cmd` |
| `disk` | `null` | 统计哪个盘的占用率，例如 `"D:\\"`。`null` 表示系统盘 |
| `gpu` | `true` | 是否调用 `nvidia-smi` |

## 4. 发送的数据

示例（单行，最长 1024 字节）：

```json
{"v":1,"type":"stats","time":"10-28 01:07","cpu":23,"mem":62,"disk":83,"net_up":"38.5K","net_down":"13.0K","gpu":7,"gpu_temp":47,"tok":{"block_tokens":"345.2M","block_cost":89.47,"burn_tpm":"14.5K","remain_min":92,"today_tokens":"152.3M","today_cost":37.09,"session_pct":50,"weekly_pct":17}}
```

| 字段 | 来源 |
|---|---|
| `time` | 本地时间，格式 `MM-DD HH:MM` |
| `cpu` / `mem` / `disk` | psutil 读取的百分比，取整 |
| `net_up` / `net_down` | 两次采样之间的平均网速，单位 B/s，格式如 `120K`、`3.4M` |
| `gpu` / `gpu_temp` | `nvidia-smi` 读取的利用率（%）和温度（°C） |
`tok` 的来源取决于 `token_source`。

**tokscale（默认）**。统计范围由 `tokscale_clients` 决定：

| 字段 | 来源 |
|---|---|
| `tok.today_tokens` / `today_cost` | `tokscale models --today --json`：今日 input+output+cache+reasoning 的合计，以及 `totalCost` |
| `tok.session_pct` / `weekly_pct` | `tokscale usage --json`：Claude 官方额度中 `Session`（5 小时窗口）和 `Weekly` 的 `used_percent` |
| `tok.remain_min` | 距离 Claude Session 窗口重置的分钟数（`resets_at`） |
| `tok.block_tokens` / `block_cost` | `tokscale hourly --json`：当前 Session 窗口内（重置时间往前 5 小时到现在）的 tokens 和费用。按小时汇总，窗口开始的那个小时整段计入 |
| `tok.burn_tpm` | 窗口内平均每分钟的 input+output tokens，不含 cache，口径和 ccusage 的 burn rate 指示一致 |

`session_pct` 和 `weekly_pct` 是协议 v1 之外新增的字段。当前固件会忽略它们，屏幕上显示什么以后再定。

**ccusage**（只统计 Claude Code）：

| 字段 | 来源 |
|---|---|
| `tok.block_tokens` / `block_cost` | `ccusage blocks --active --json`：当前 5 小时块的 `totalTokens` 和 `costUSD` |
| `tok.burn_tpm` | 同上：`burnRate.tokensPerMinuteForIndicator` |
| `tok.remain_min` | 同上：`projection.remainingMinutes` |
| `tok.today_tokens` / `today_cost` | `ccusage daily --json --since <今天>`：今日的 `totalTokens` 和 `totalCost` |

当前没有活跃的块时，`block_tokens`、`block_cost` 和 `burn_tpm` 发送 0，`remain_min` 发送 `null`。

## 5. 打包成 exe（可选）

```bat
pip install pyinstaller
cd host
pyinstaller --onefile --name epaper_host epaper_host.py
```

生成的文件是 `dist\epaper_host.exe`。如果需要配置文件，把 `config.json` 放到 exe 所在的目录。

如果想在后台运行、不显示控制台窗口，打包时加上 `--noconsole`，运行时加 `--log host.log` 把日志写到文件。也可以不打包，直接用 `pythonw epaper_host.py --log host.log`。

## 6. 开机启动（可选）

**方法 A：放到启动文件夹（最简单）**

1. 按 `Win + R`，输入 `shell:startup`，回车，会打开启动文件夹。
2. 在这个文件夹里新建 `run_host.bat` 的快捷方式（或者 exe 的快捷方式）。如果需要指定串口，在快捷方式属性的“目标”后面加上 ` --port COM5`。

**方法 B：任务计划程序（不显示窗口，登录后自动启动）**

```bat
schtasks /Create /TN "EpaperHost" /SC ONLOGON /RL LIMITED ^
  /TR "\"C:\path\to\pythonw.exe\" \"C:\path\to\host\epaper_host.py\" --log C:\path\to\host\host.log"
```

删除这个任务：`schtasks /Delete /TN "EpaperHost" /F`。

注意：同一个串口同时只能被一个程序打开。用 PlatformIO 烧录固件或者打开串口监视器之前，要先关掉本程序。
