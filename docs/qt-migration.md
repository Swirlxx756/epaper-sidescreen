# Qt 版上位机迁移报告

> 目标：把 Tk 版上位机的全部功能原样迁到 Qt（PySide6），并保持这次改版的全部改动——
> 数据明细 7 板块 / 周期胶囊 / TM 配色、画布工坊停靠区与组件库、天气多城市与候选浮层、
> 全局悬浮滚动条 / 图标按钮 / tooltip / 菜单、托盘与窗口生命周期等。
> 核心性能约束：界面线程只负责画；整图渲染、数据解析、推送、城市搜索等重活全部放后台。
>
> 迁移完成后 Tk 界面已删除：`gui.py` 就是 Qt 入口，原来的 `pythonw gui.py --tray` 和开机自启命令保持不变。

## 1. 入口与模块

| 文件 | 作用 |
|---|---|
| `host/gui.py` | 唯一入口（`--tray` 直接进托盘） |
| `host/qt/main.py` | 主窗口：左侧栏、连接卡、预览 / 画布工坊 / 数据明细、托盘、关闭释放 |
| `host/qt/controller.py` | 连接控制器 + 线程池：数据刷新、明细解析、整图渲染、待办渲染、图解码、串行写配置 |
| `host/qt/preview.py` | 屏幕预览（深色外框 + 4:3 纸面 + 状态行） |
| `host/qt/detail.py` | 数据明细：周期胶囊 + 7 板块，复用 `detail_layout` 的纯排版 `build_card` + TM 配色 |
| `host/qt/settings.py` | 显示设置、额度厂商、天气多城市与候选浮层、待办、通用、日志 |
| `host/qt/studio.py` | 画布工坊：工具栏 / 画布 / 组件库 / 属性 / 图层 / 独立工作台 |
| `host/qt/widgets.py` | 图标按钮、悬浮滚动条、胶囊分段、侧栏手风琴、卡片、提示条 |
| `host/qt/theme.py` | 设计 token、字体、线性图标、QSS、Win11 标题栏 |
| `host/qt/dialogs.py` | 配网弹窗、固件文件选择 |
| `host/core/session.py` | 与界面无关的连接 / worker 事件状态机（Qt / 测试共用） |
| `host/core/helpers.py` | 预览渲染、日志、状态文案等纯函数（原 `gui_helpers.py`） |
| `host/core/tray.py` | 托盘图标、开机自启、单实例、关窗释放配置（原 `gui_tray.py` 的非 Tk 部分） |
| `host/detail_layout.py` / `host/ui_tokens.py` | 数据明细纯排版 / 设计 token 与线性图标 |

后端模块（`tm_source`、`detail_data`、`weather`、`studio_*`、`todo_page`、`worker`、`epaper_host` …）
一行没改协议与数据口径，Qt 只是新的表现层。`tests/test_core_no_gui.py` 用子进程验证这些模块不会
import `tkinter` / `PySide6` / `pystray`；`qt/` 自身也不会 import `tkinter`。

## 2. 线程模型

- **界面线程**：QWidget 绘制、用户输入、轻量状态更新。
- **HostWorker 线程**：串口 / TCP 连接、v2 推送、OTA、命令队列、Wi-Fi 探测（沿用原 `worker.py`）。
- **QThreadPool（2–4 线程）**：
  - 读 `hub-devices.json` / 构建 `DetailData`（`detail_data.DetailStore` 按 raw 对象缓存）；
  - `dash_image.render_image` 仪表盘整图 + PackBits 分帧；
  - `todo_page.render_todo` 待办页 + 分帧；
  - `studio_render` 画布渲染（拖动中的 `fast=True` 也走后台，90 ms 防抖）；
  - PPM / PIL → `QImage` 解码与缩放；
  - 串口枚举、额度厂商扫描、组件库缩略图。
- **ConfigSaver 线程**：串行写 `config.json`，界面线程不碰磁盘。
- **CitySearch 线程**：城市搜索防抖 + LRU 缓存，结果通过 Qt 信号回界面。
- **生命周期**：`--tray` 启动时不建任何页面；关窗后按 `tray_release_min` 延迟释放整个中央控件树，
  再次打开时重建。释放时会清掉只有界面用的缓存（`QPixmapCache`、主题图标 / 位图、`ui_tokens`
  PIL 图标、`detail_data` 解析结果、`image_dither` 原图缓存），派发 `deleteLater`、`gc.collect()`，
  最后调用一次 Windows `SetProcessWorkingSetSize(-1, -1)` 把空闲页换出去。
- **进程级设置**：`gui.py`（以及直接 import 的 `qt/main.py`）在任何第三方 import 之前把
  `OPENBLAS_NUM_THREADS` / `OMP_NUM_THREADS` / `MKL_NUM_THREADS` 设为 1；否则 numpy/OpenBLAS
  会按 CPU 核数建线程池，托盘 Private 从 ~59 MB 涨到 ~800 MB。

## 3. 功能对照

| 功能 | Tk 版 | Qt 版 |
|---|---|---|
| 连接卡 / 串口 / Wi-Fi / 搜索 | ✅ | ✅ |
| 托盘、关闭收进托盘、开机自启、单实例 | ✅ | ✅（自启指向 `gui.py`） |
| 屏幕预览、推送 / 刷新状态 | ✅ | ✅ |
| 数据明细 7 板块、周期胶囊、TM 配色、展开、趋势图控制、每日明细分页 | ✅ | ✅（复用 `detail_layout` 纯排版） |
| 画布工坊：组件库 / 属性 / 图层 / 画布拖拽吸附 / 分组 / 撤销 / 缩放 / 独立窗口 | ✅ | 主要功能已迁，细节未逐项核对（见 `tests/test_qt_studio_parity.py` 记录的缺口），不保证没有遗漏 |
| 天气多城市、天气源、候选浮层、当前城市 | ✅ | ✅ |
| 待办增删改、完成 / 重要 / 排序、固定行高 | ✅ | ✅ |
| 显示设置、额度厂商排序、通用、日志 | ✅ | ✅ |
| 配网弹窗、OTA、Wi-Fi 状态 | ✅ | ✅ |
| 全局悬浮滚动条 / 线性图标 / tooltip / 菜单 | ✅ | ✅ |

## 4. 性能测量（最终）

> 测量脚本不随仓库发布，也不在仓库里保留。改版前的 Tk 快照、测量 harness 和截图都只放在
> 开发机上；仓库只保留这组最终数字和复测方法。

口径：被测进程不连设备、不推送；固定合成数据（`tests/fixtures/hub-devices.synthetic.json` +
`2026-10-28 19:40 +10:30`），配置复制到临时目录；内存由外部 psutil 每 0.2s（Tk 0.25s）采样，
3 次独立进程取中位数。Tk 为改版前快照，Qt 为当前 `gui.py`。

### 4.1 内存（3 次中位数，括号为 3 次范围）

| 时刻 | Tk Private | Tk Working Set | Qt Private | Qt Working Set |
|---|---:|---:|---:|---:|
| `--tray` 稳定 10s（窗口未打开） | 811.4 MB（811.3~812.2） | 99.1 MB（98.8~99.6） | **58.8 MB**（58.8~59.2） | **87.6 MB**（87.6~87.9） |
| 开窗 + 各页切过 + 稳定 10s | 828.6 MB（828.5~832.8） | 116.8 MB（116.8~121.0） | 130.7 MB（130.5~133.2） | 210.9 MB（210.5~213.2） |
| 关窗回托盘 10s | 828.7 MB（828.6~832.9） | 116.8 MB（116.8~121.1） | **115.4 MB**（115.2~120.8） | **59.6 MB**（58.8~61.8） |
| 关窗回托盘 60s | 828.6 MB（828.5~832.8） | 116.8 MB（116.7~121.0） | **115.3 MB**（114.8~117.7） | **64.4 MB**（61.7~65.5） |

- 托盘态 Qt 的 WS 比 Tk 轻 11.5 MB；Private 从旧的 798.4 MB 降到 58.8 MB，靠的是
  `gui.py` 在 import numpy 之前把 OpenBLAS / OpenMP / MKL 线程数限成 1。
- 开窗后 Qt 仍比 Tk 重：WS 210.9 vs 116.8 MB（+94.1 MB）。这是一次性的 Qt 样式 / 字体 / QPixmap /
  平台窗口缓存 + 页面控件，不是后台数据。
- 关窗回托盘会真正释放：中央控件树 1s 内销毁（weakref 验证），界面缓存清空、`gc.collect()` 后
  调用一次 `SetProcessWorkingSetSize(-1, -1)`。10s / 60s 的 WS 是 59.6 / 64.4 MB，比托盘启动的
  87.6 MB 还低；Private 保留 ~57 MB 的 Qt 堆给下次开窗复用，连续 3 次开关实测 118.9 → 119.4 → 119.4 MB，
  不增长，不是泄漏。
- 11:58 的改版前基线与本次 Tk 重测内存吻合（差 3 MB 内），口径稳定；耗时差异见下。

### 4.2 切页 / 交互（3 次中位数）

| 指标 | 改版前 Tk | 现在 Qt | 变化 |
|---|---:|---:|---:|
| 开窗到首帧（调用显示→首帧） | 278.6 ms | 290.0 ms | +4% |
| Qt 冷启动（QApplication 创建→首帧） | — | 694.2 ms | — |
| 首次画布工坊 · 切换 | 206.1 ms | 361.2 ms | +75%（含 StudioPage 构建） |
| 首次画布工坊 · 完整 | 1129.5 ms | **363.4 ms** | **-68%** |
| 首次数据明细 · 切换 | 96.7 ms | 18.6 ms | -81% |
| 首次数据明细 · 完整 | 530.2 ms | **25.4 ms** | **-95%** |
| 第二次画布工坊 · 切换 | 115.0 ms | 14.7 ms | -87% |
| 第二次画布工坊 · 完整 | 1115.3 ms | 不再重渲染（用缓存） | — |
| 第二次数据明细 · 切换 | 101.2 ms | 19.4 ms | -81% |
| 第二次数据明细 · 完整 | 821.2 ms | **25.3 ms** | **-97%** |
| 数据明细切周期 | — | 11.5 ms 立即 / 17.2 ms 完整 | — |
| 画布拖动单帧 | — | 4.1 ms 叠加层 / 115.1 ms 渲染贴回（含 90 ms 防抖） | — |

- 首次画布工坊切换比 Tk 慢，是因为 Qt 第一次切过去才创建整个 `StudioPage`；Tk 在 App 初始化时就建好了。
  真正可用的时间 Qt 是 363.4 ms，Tk 是 1129.5 ms；第二次切回只要 14.7 ms。
- 数据明细 Qt 先切页（18.6 ms），后台线程算完再贴（25.4 ms）；Tk 的 96.7 ms 只是 `update_idletasks`，
  完整要 530.2 / 821.2 ms。
- 画布拖动时选择框 / 吸附线 4.1 ms 立即重绘；画布图走后台 fast 渲染，约 8~9 帧/秒，界面线程不卡。

### 4.3 与迁移期数字的差异

迁移期曾用另一套脚本量到「Tk 托盘 66 MB / Qt 89 MB、开窗 1641→329 ms、画布 926→30 ms」。
那组数字的口径不同：Tk 只量 RSS、切页只量 `update_idletasks`（不含异步渲染），且当时机器负载与现在不同。
本节的最终数字统一为「外部采样 Private/WS + 3 次中位数 + 同口径切页」，以本节为准。

复测脚本不随仓库发布（测量 harness 已移出仓库）；需要复测时向维护者索取脚本和固定 fixture。

## 5. 已知差异 / 后续

1. 画布工坊的组件编辑模式、图片元素抖动参数编辑器、停靠区宽度 / 收起成竖条 / 各面板折叠状态
   与配置持久化已实现（`ui.dock_collapsed` / `ui.dock_folded` / `ui.right_w`），但与 Tk 版的逐项对照
   没有做完，仍可能有遗漏。推送入口也已调整：工坊不再推送，只在侧栏「画布」页推送（见 `studio-v4.md`）。
2. Qt 托盘态比 Tk 轻（WS 87.6 vs 99.1 MB，Private 58.8 vs 811.4 MB）；开窗后仍更重
   （210.9 vs 116.8 MB WS），这是一次性的 Qt 样式 / 字体 / 页面控件。关窗回托盘已经能把 WS
   降到 59.6 MB（比托盘启动还低），Private 保留 ~57 MB Qt 堆给下次开窗复用（连续开关不增长）。
3. 未在真实 ESP32 上做完整 OTA / 配网回归；协议与命令复用原后端，Qt 只换了弹窗和事件转发。

## 6. 验证

```bat
py -3.14 -m unittest discover -s tests -p "test_core_*.py" -v
py -3.14 -m unittest discover -s tests -p "test_qt_*.py" -q
py -3.14 -m unittest discover -s tests -q
```

全量测试：`py -3.14 -m unittest discover -s tests -q` → **1162 项通过，0 失败，1 跳过**
（跳过的是需要外部截图目录的可选对比，设置 `EPAPER_WIP_SHOTS` 后才执行，仓库里没有这份截图；Tk 界面与 283 个 Tk 测试、
以及 `test_todo` 里 13 个 Tk 窗口用例随界面删除；日志里的 `board: OK` 是 mock 串口回包，不是真机）。
新增的 4 项：入口环境变量 2 项（`test_gui_entry.py`）、关窗清缓存 / WS 回收 2 项
（`test_qt_tray_lifecycle.py`）。
迁移前的基线由于测试文件更新曾出现过 1 项 `tm_colors` 蓝色误判，现测试已把它作为 TM 品牌色例外排除。
