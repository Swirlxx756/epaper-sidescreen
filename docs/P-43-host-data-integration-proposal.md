# P-43 上位机与数据接入方案（修订版，仅设计）

结果：推荐读取 Token Monitor 已配置 Hub 的 HTTP 数据，主机统一口径与缓存，固件按字段绘图。TrafficMonitor 仅接鼠标电量。两条链路都有待确认项；未实施。

文档 key：host-data-integration-proposal-v1。修订日期：2026-10-28。本文覆盖同 key 原版本。
审核正文同时保存在 docs/P-43-host-data-integration-proposal.md。两处正文一致。

## 已完成

已阅读 P-41、P-43 和审核意见。前轮已获用户授权，直接查看两张父任务参考图。图一有累计 token、费用、服务额度与重置、模型排行；图二有按日热图、活跃天数、趋势和峰值。参考图里的数字不作为真实数据或默认值。

本轮只修订设计文档。不改业务代码，不运行测试、真实采集、串口、烧录、服务启停或部署。本地读取限当前 cwd；前轮两张附件是用户明确允许的例外。

## 1. 审核意见 A–F 的处理

A. 删除原方案对独立历史读取路由的依赖。本版只按 docs/API.md 的正式文档接口设计：GET /api/stats 提供 historyPreview；POST /api/ingest 的 history 是设备上报内容，不是主机读取端点。本版不声明官方文档提供独立历史读取接口，不请求该接口。

B. 官方文档没有 heatmap 字段。热图是拟新增的显示派生：从已取得、已验证覆盖的每日历史行计算。当前可据以设计的读取来源是 historyPreview.daily；长周期每日数据能否取得待确认，不能把月汇总插值成日热图。

C. API 文档没有给出本机 Node Hub 或 Worker 的 Base URL、端口，也没有说明是否必须让 Token Monitor 小窗运行。数据接入前提是设备先上报，HTTP 场景为 POST /api/ingest；本机是否有上报、是否有留存数据、各进程依赖关系均待确认。读客户端不代设备上报，不启动服务。

D. 当前仓库没有 Bayer 或抖动实现。4×4 Bayer 六档是与前端 P-42 对齐的目标，待实现。现有能力只有像素绘图、三色双平面和刷新策略；本版不再写“保留 Bayer”。

E. 固定源码提交和具体 API 链接见下一节，审核评论也将列出。

F. 最少信息明确为：Hub 类型（Node 或 Worker）、Hub 地址、密钥保存位置或环境变量名（不贴明文）、哪些设备会上报。另需软件/插件版本和鼠标型号以核实兼容性。

## 2. 官方证据与本机可用性

以下“已证实”仅指文档或源码存在，不表示本机接口已连通。未读取本机安装目录、用户配置、密钥或采集日志。

### Token Monitor

项目：Javis603/token-monitor。
本次核对的固定提交：37a1354c253f7790acf499f38df404d473162067。

- [docs/API.md 固定版本](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/docs/API.md)：Hub 的 JSON HTTP API；GET /api/health、GET /api/stats、GET /api/stats/stream、GET /api/devices、POST /api/ingest 等。除 health 外使用配置的 shared secret；新客户端使用 Authorization: Bearer 或 X-Token-Monitor-Secret 请求头。
- [src/shared/history.js 固定版本](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/src/shared/history.js)：historyPreview 默认取最后30个 daily 条目与12个 monthly 条目。日行是 date、tokens、cost 等。这是固定源码的字段佐证，本机版本仍需核对。
- [src/shared/usage.js 固定版本](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/src/shared/usage.js)：聚合含 periods.today/month/allTime、totalTokens、costUsd、models 和设备状态。aggregate.updatedAt 是聚合时间，不能证明采集源刚更新。
- [src/shared/limits/core.js 固定版本](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/src/shared/limits/core.js)：额度窗口归一化、usedPercent/remainingPercent/resetsAt 和过期判断。
- [Antigravity 适配](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/src/shared/providers/antigravity/limits.js)：2026-10-28 补核固定源码，确认 snapshot.windows 的 name→label、remainingFraction→usedPercent、resetTime→resetsAt；另有 pools 分支。图中 Gemini 池名或周期是否在本机存在仍待确认。
- [DeepSeek 适配](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/src/shared/providers/deepseek/limits.js)：2026-10-28 补核固定源码，确认 balance.amount/currency，并生成 windows[] 中 metric='credits'、kind='billing'、label='Balance'、remaining、currency 的余额窗口；余额不推 usedPercent。
- [README 固定版本](https://github.com/Javis603/token-monitor/blob/37a1354c253f7790acf499f38df404d473162067/README.md)：存在本地模式、嵌入式 Hub 和独立 Hub，不能从“桌面软件已安装”推出“HTTP 已可用”。

正式实现只读用户已确认的 Hub，不调用 ingest、删除或设置写接口。POST /api/ingest 由原有生产设备负责。嵌入式进程可有内部接入方式，但不能由此假定本机设备已经接入。

待确认：
1. Node Hub 或 Worker，实际 Base URL、端口/路径及软件版本；本方案不填猜测地址，也不把源码默认端口当作部署地址。
2. 是否需要小窗、后台桌面进程、独立 Node Hub 或 headless agent 运行；API 文档未给出本机运行依赖保证。
3. 哪些设备实际向 Hub 上报；是否留存 history、是否 historyAvailable=true、是否有真实额度。Hub 能返回200不等于已有采集数据。
4. 文档的历史字段不保证完整长期日历史可由已确认读取接口取得。先使用 stats 的预览；长周期来源单列缺口。

当前 host/README.md 和 host/epaper_host.py 使用 Token Monitor 所带 tokscale CLI。它不是本次已确认的 HTTP 调用方式，不能作为接口缺失时的静默回退。若只有 local 模式，需用户批准后另行决定启用受支持 Hub，或增加只读导出；本轮不做。

### TrafficMonitor

核心固定提交：930f17533d6098989ebad62f210aa97d75ef174b。
[include/PluginInterface.h](https://github.com/zhongyang219/TrafficMonitor/blob/930f17533d6098989ebad62f210aa97d75ef174b/include/PluginInterface.h)提供进程内 C++ 插件接口，如 DataRequired、GetItem、GetItemId、GetItemValueText。2026-10-28 补核该固定文件中的 ITrafficMonitor::MonitorItem 枚举：列出网速、CPU、内存、GPU、温度、磁盘、频率与流量项，未见鼠标电量项。未证实通用插件数据导出或 HTTP 服务。不能从 Python 直接调用这些进程内对象当作远程接口。

插件开发指南未读，细节待确认；不能仅凭接口头文件断言所有插件行为。
[作者插件仓库的系统电池实现](https://github.com/zhongyang219/TrafficMonitorPlugins/blob/eb7fc9e56f93fb69c99b185c6b8c395153d78bc6/Plugins/Battery/DataManager.cpp)：2026-10-28 补核固定源码，GetBatteryString 从 m_sysPowerStatus.BatteryLifePercent 生成百分比，IsCharging 使用其 BatteryFlag；处理系统电池状态，不可冒充鼠标电量。

有第三方候选，但本机是否使用它未知：
[PeripheralBatteryPlugin README](https://github.com/Ariazonaa/PeripheralBatteryPlugin/blob/36d1c6cb40ae591551b7a53bd557655273ebd543/README.md)声明支持 Logitech HID++ 接收器鼠标，部分电压型百分比为估算。
[内部 BatteryStatus](https://github.com/Ariazonaa/PeripheralBatteryPlugin/blob/36d1c6cb40ae591551b7a53bd557655273ebd543/src/battery/BatteryStatus.h)有 percentage、state、deviceId、lastUpdate 等，但它不是已存在的跨进程 JSON 契约。其 BatteryProbe 工具直接查询设备，也不是 TrafficMonitor 数据导出。

方案：先确认实际插件及其导出文档。有现成只读出口则适配；没有则另开范围，在鼠标插件内增加原子写入的只读快照，主机只读。此桥接待授权、待实现。插件源码不在本 cwd，不在本轮修改。不同意以电脑电池、OCR、窗口抓图或读进程内存代替鼠标数据。

## 3. 当前代码入口和可复用部分

|文件 / 入口|已证实现状|后续设计|
|---|---|---|
|host/epaper_host.py main、build_stats|创建 SystemCollector 和 token 线程；dry-run 仍真实采集|新版主流程不创建 SystemCollector；现有 dry-run 不能当纯离线检查|
|SystemCollector|读取CPU、内存、磁盘、网速，可调用nvidia-smi|取消新版采集与显示，不只隐藏数值|
|TokenCollector、TokscaleSource|运行usage/models/hourly CLI并缓存|复用后台隔离与缓存思路，新增HTTP适配器；不把CLI当HTTP|
|Link、encode、find_port|115200、明确选口、单行编码上限；host/epaper_host.py:459–460 在打开串口前设置 s.dtr=False、s.rts=False，README也有说明|复用传输与异常处理；补能力协商和整帧提交|
|host/dashboard_demo.py|固定示例入口|只允许未来离线布局验证，不能混入真实生产值|
|firmware/src/main.cpp、model.h|v1只接受stats/ping/full_refresh；没有模型排行、图表、电量模型|新增字段模型与解析；现有session_pct/weekly_pct也未被parseStats消费|
|firmware/src/ui.cpp、tri_planes.h|400×300像素绘图、英文字体、黑与红/黄双平面|由前端改布局；Bayer为新增目标，当前未实现|
|refresh_policy.h、config.h|结束后180秒最短全刷间隔；24小时保底；60秒无合法消息离线|保留这些现有约束和故障停刷|
|firmware/platformio.ini|正式env固定PANEL=4、PROFILE=2、RY_INVERT=0、TEST_PATTERN=0|不改校准参数|

## 4. 字段契约与统计口径

以下路径是拟新增的项目契约，不是上游字段原名。每块带 status、sourceObservedAt、lastSuccessAt；全局带 schemaVersion、snapshotId、generatedAt、scope、timeZone。缺失统一 null，0保留真实含义；不得用模拟值填充。统计使用原始整数与十进制费用，最后显示时才缩写和舍入。

|界面 / 拟定字段|来源及算法|缺失与异常|
|---|---|---|
|header.time、linkState|主机时间；固件合法消息及60秒超时|连接状态与源新鲜度分开；时间不是采样时间|
|summary.totalTokens|stats.periods.allTime.totalTokens|缺失--；默认全部已配置来源留存累计，不宣称账号终身|
|summary.cost、currency、completeness|同period.costUsd，币种USD；unpricedTokens识别未定价部分|有未定价时标“费用部分”；不是订阅实付或实际账单|
|quotas.provider/account/plan|limits.providers；provider+accountKey识别账号，planLabel识别计划，旧accountLabel需按版本验证|多账号无稳定身份时标歧义，不靠名字合并|
|windows.id/label/kind|limitId优先；否则账号+kind+label组合，处理碰撞|不硬编码Gemini名称、Pro或Max 5x|
|windows.usedPct/leftPct|usedPercent/remainingPercent；合法存在时可做100减法|null不取补数；矛盾/越界标invalid；余额不推百分比|
|windows.resetsAt/boundaryKind|resetsAt及reset/expiry/mixed含义；按显示快照算倒计时|过边界标待更新，不自动填100% left；无时间--|
|balance.amount/currency|DeepSeek balance.amount/currency；兼容读取同一账号 windows[].remaining/currency，仅选择 metric='credits' 的 DeepSeek 余额窗口；与balance不重复计|0是余额；CNY显示¥，USD显示US$；余额不推usedPercent、额度或重置|
|models[].id/tokens/sharePct（拟归一化数组）|上游 periods.allTime.models 是“模型名→token数”的对象映射；id取映射键，tokens取映射值，再转为本项目数组并按token降序；占比=该模型token/同period.totalTokens|建议Top5；totalTokens减全部模型映射值之和的非负差额单列未知，已知但未入Top5部分列其他；模型和超过总量时报口径异常；分母0占比--，不让Top5强凑100%|
|activity.days/date/tokens|拟从stats.historyPreview.daily逐日归一化；未取得完整日数据前为partial|官方无heatmap字段；长周期来源待确认；缺日期不自动补0|
|activity.activeDays|显示区间内tokens>0的已知日数；若覆盖不全标“已知活跃日”|不能把historyPreview.summary的累计活跃日直接当展示范围结果|
|trend.days/peakTokens|同一份已知日行；峰值=max已知日tokens|缺日断线；全未知峰值--；真实全0峰值0|
|mouse.id/name/percent/state/estimated|实际鼠标插件的只读出口，具体上游字段待核实|未接入--；已知充电但无百分比显示CHG --；0%不吞掉|
|sourceStates/age/coverage|设备及provider时间、stale/status，historyAvailable，鼠标真实观测时间|HTTP成功不刷新源时间；只读缓存不变fresh|

范围与币种：
- 总量、费用、模型用同一allTime与scope；Hub聚合不能再加devices之和。账号额度按账号去重，不按设备相加。重复采集同一日志的风险需用真实设备配置核查。
- 总token优先用上游totalTokens，不无条件把input/output/cache/reasoning相加，避免推理已包含在output时重复计数。
- 展示费用默认USD，DeepSeek余额保留原币种。统一人民币需另有汇率、日期、来源；本方案不猜汇率、不混加余额与费用。
- 日历沿用源timeZone；日汇总不能强行换算到另一时区。多机不同日历标mixed，未统一前不宣称某一时区完整日统计。午夜、月界和DST后续验证。
- 总累计与有限范围历史不要求相等。模型已知总量小于总量时保留未知归因；大于总量时报口径异常。

热图与趋势的条件方案：
1. 满足完整参考图长周期信息的目标仍是半年级按日历史。前版推荐26周182日；这是待前端/用户确认的显示目标，不是接口已满足。
2. 当前有依据的读取数据仅historyPreview.daily，固定源码默认最多30条。它可生成真实的短期按日热图与趋势，必须标实际起止日期、coverage及PARTIAL，不能标“26周完整”。若没有预览则显示未接入，不画示例。
3. 半年数据需要用户确认可用的历史导出/受支持读取方式，或以后获批后从真实日快照持续留存。POST /api/ingest的history是上报数据，不因此自动成为主机能读取的半年数据。不能修改现有服务来补接口，也不能用monthly推算daily。
4. 密度是显示派生：对同区间已知日值，0单独一档，正数按该区间峰值分为五档；密度码0..5，未知另设掩码。全0时只画零档，未知不当0。确切阈值与前端冻结，图例标“相对强度”，不代表服务额度。
5. 折线优先保留每日真实点，缺点断开；不平滑生成假值。空间压缩需注明聚合方式，不将周峰值冒充日值。

需与前端冻结：总量期间/scope标签、可见额度窗口与溢出标记、Top N、日历/热图列数与实际覆盖、趋势点数、状态标记、币种、充电/估算符号、英文/中文字库。P-42交付评论中的104×58鼠标框、Bayer六档与告警方向是协作目标；本轮未读取其完整文档，不声称契约已被前端接受。

## 5. 鼠标选择与过期

推荐由插件沿用自身采集，新增桥接时输出schemaVersion、sequence、pluginVersion、sourceObservedAt、deviceId/name/type、percent、charging、connected、estimated。这些是拟定字段，当前没有已确认出口。

- 配置固定鼠标ID。仅一只合格鼠标可自动绑定；多只无选择时显示SELECT，不取列表第一只、最低电量、耳机或电脑电池。
- 指定设备消失后不偷换另一只。同名设备/NameContains无法唯一选择时标ambiguous。
- 插件建议每60秒更新，主机每60秒读。文件最大64KiB、读预算1秒；半写、格式错、未知schema、越界值、未来时间不覆盖好缓存。
- 按最后真实观测：≤3分钟fresh；>3至10分钟stale并加~；>10分钟去掉百分比显示--。明确断连立即显示OFF/--。从未成功显示--；0%保持0%。
- 重读旧文件或插件内部旧值不能推进sourceObservedAt。源无法给观测时间则标时间不明，不承诺fresh。
- 充电不推续航；电压估算标EST或~。休眠遵循插件状态，不自行猜测。鼠标缺失不影响token更新。

## 6. 采样、缓存与刷新

均为未来实现参数，未经运行验证：
- GET stats每60秒；historyPreview随stats读取，不增加未证实的历史请求。historyRevision变更时重建派生图。
- HTTP连接2秒、读取5秒、总预算8秒；单源不重入，解压后建议上限4MiB，超限保留缓存并报错。密钥只放请求头，不跨域转发。
- 网络故障按60/120/300秒退避；401/403暂停并提示配置；404版本不支持；429遵守Retry-After；503保留最后好值。一次失败不改0。
- 各源独立缓存观测时间、成功时间、版本与scope。URL、账号、范围变化时不沿用其他配置缓存。重启磁盘缓存标cached，不能变fresh。
- token读取失败>3分钟stale，>15分钟主屏总量/额度--；历史可保留并标CACHED与截止日期。上游stale/status非ok必须保留，不因HTTP200解除。累计不变不等于过期，应看设备/源观测与上报新鲜度。
- Hub stats聚合生成时间不能证明来源新鲜；使用devices的updatedAt/receivedAt/stale和provider.updatedAt/stale等。没有数据时显示未接入，不把空聚合当本机真实0。
- 串口20秒发v1 ping保活，低于60秒离线阈值。心跳不改画面签名。变更快照仅保留最新一份待发。
- 固件控制结束后至少180秒全刷，24小时保底不变。full_refresh不能绕过节流；开机画面后首张数据图也需等待。主机不能用固定180秒强刷替代固件。
- 时间与倒计时按分钟级显示；旧快照标实际时间，不营造秒级实时。OK仅收包，驱动DIAG也不是用户目视验收。

## 7. 主机到固件：字段分包方案

现有v1：MAX_LINE_LEN=1024（固件不含LF），host.encode含LF≤1024；未知type与v2会被拒绝。本设计不扩大单行限制。建议每行UTF-8含LF≤900B。

推荐新增可协商v2，以下全部待实现：
1. 保留v1 stats/ping/full_refresh。主机先用v1 ping附可选caps请求；新板另回CAPS，旧板仅OK。没有明确能力就停止新版发送并报不兼容，不把字段塞进cpu/net。
2. begin、summary、quota、models、heat、trend、mouse、commit分包，带snapshotId/seq/section。接收ACK指收包，不指上屏。
3. begin声明节数、长度和上限；commit验齐、校验值、范围后原子替换pending。缺包/冲突/坏校验不出现半张新图；30秒组帧超时丢弃新帧，保留旧完整视图。
4. 重传同ID/seq同内容幂等；冲突报错。刷新中继续pollSerial，但不改正在绘制的快照。只追踪已提交完整视图签名。
5. 上游不限长数据先在主机裁剪为有界数组：窗口最多12、模型最多5，超出带overflowCount，不能静默漏服务。标签按UTF-8实长限制，不按字符数估包长。
6. 预算：summary≤500B；quota/models分包各≤750B；mouse≤450B；begin/commit各≤300B，均包含封装。182格热图码约182B加未知掩码与元数据目标≤500B；182点16位高度364B，Base64约488B，加元数据/掩码目标≤750B，不够再拆。它们是容量上限示意，数据不足时不能填182天。
7. 全帧线上≤8KiB。活动字段模型与组帧模型目标各≤4KiB，总≤8KiB；不长期保存多份JSON树。静态结构与堆水位以后构建核查。
8. 115200、8N1理论11520B/s，8KiB至少约0.71秒，不含ACK；4096B RX缓冲要求逐包ACK/小窗口，不突发整帧。该值是算术预算，未实测。

抖动目标：当前没有Bayer实现。未来按P-42约定新增固定坐标4×4 Bayer六档，用于热图/条形底纹；文字、细线、小数字纯黑。相同数据用同样纹理，避免随机噪声触发刷新。红/黄只用于告警；三态互斥。阈值建议额度left≤10%、鼠标≤15%，仅有效fresh读数触发，待双方冻结。

位图备选：400×300=120000像素；单1bpp平面15000B，双平面30000B，Base64共40000字符，绝不能一行发送。原始至少约2.60秒、Base64至少约3.47秒，不含头部/ACK。若将来选位图，需384B原始块→512字符，加帧ID、平面、偏移和CRC；双平面约80块。当前帧+待提交帧至少60KB，另计协议/库开销，不能凭现有30KB缓存推定额外内存足够。字段路径更易复用现有GFX/U8g2与双平面，故优先推荐。

## 8. 计划改动文件（当前仅文档有改动）

|负责人|文件|未来改动|
|---|---|---|
|后端|host/epaper_host.py|新版入口不实例化系统采集；HTTP缓存、能力协商、整帧发送|
|后端|拟新增host/token_monitor_api.py、mouse_battery_source.py、dashboard_contract.py|HTTP只读适配、鼠标快照验证、归一化|
|后端|host/config.example.json、README.md、requirements.txt|地址与密钥引用、范围和过期配置、明确CLI区别|
|后端/固件|firmware/src/main.cpp、model.h，拟新增dashboard_protocol.h|兼容v1的能力协商、v2组帧和上限|
|前端|firmware/src/ui.cpp、ui.h|新布局、104×58电量框、图表、Bayer待实现|
|双方|firmware/README.md，拟新增docs/dashboard-data-contract.md|冻结契约、异常、范围和兼容|
|后续验证|host/tests及firmware/test/native/test_tri.cpp|验证真实风险；本轮不写、不运行测试|
|另立范围|实际鼠标插件仓库|无现成出口时新增快照桥接，需另行授权|

不计划改epd_tri.cpp、接线和已校准正式env参数。中文标题需另核字库容量，默认建议英文短标题。

## 9. 最少需用户提供的信息

先供用户审方案，不要求本轮提供明文密钥或实施：
1. Hub类型：Node Hub或Cloudflare Worker；准确Token Monitor/Hub版本。
2. 实际Hub地址，包括部署端口/路径。只在local模式则说明尚无Hub。
3. shared secret现存在哪个配置或环境变量中，仅提供文件/变量名；不贴密钥。未来适配配置建议hubBaseUrl与hubSecretEnv，均未实现。
4. 哪些设备向Hub上报、是否已成功、设备范围；设备是否上报history与limits。需要的是现状，不要求现在启动采集。
5. 小窗关闭后哪些后台组件仍运行；是否依赖桌面进程。当前API文档未给保证。
6. TrafficMonitor和鼠标插件名称/版本/仓库、鼠标型号/连接方式，多只时选哪只；是否已有导出文档。
7. 半年按日历史的可读来源。暂无时请审阅“真实短期预览+长期来源待确认”的限制，不能宣称完整满足原图历史范围。

后续获准联调时再读脱敏health/stats响应，保留字段、空值、时间、币种与设备对应关系即可；密钥和原始账号信息不写评论。

## 10. 后续实现与审核步骤（未执行）

1. 用户批准实施后，锁版本与Hub地址，确认设备已上报和小窗/后台依赖；不代用户启服务或写ingest。
2. 与前端冻结范围、窗口容量、未知标记和图表覆盖；长期历史无法取得则明确缺口，不做假热图。
3. 离线fixture验证0/null、used/left、余额币种、模型分母、未定价费用、日历/DST、缺日。样例明确标SAMPLE，生产禁用。
4. 验证401/403/404/429/503、超时、缓存重启、上游过期但HTTP成功、多源独立降级；鼠标重名、多设备、休眠、充电无百分比和半写文件。
5. 验证旧板无CAPS、新版分包UTF-8长度、1024边界、超大数据、乱序/缺包/重复/冲突/校验与提交原子性。
6. 验证结束后180秒、强刷也节流、24小时保底、心跳与数据新鲜分离、驱动故障停刷；核对静态/堆预算。
7. 另获硬件联调授权后才做明确选口、烧录或运行。记录真实刷新间隔、Bayer和文字清晰度，请用户文字确认画面；OK不当视觉验收。
8. 执行者留言交付并提交审核；指定审核人验收。Leader只汇总方案。

## 已完成 / 待确认

已完成：修订A–F；附固定证据；区分现有能力、派生设计和接口缺口；给出字段、缓存、分包、内存与验证计划；提供可直接读取的Markdown正文。
待确认：本机Hub/密钥引用/设备上报与进程依赖、长周期日历史来源、鼠标插件出口、前端容量。未测试、未实装。

