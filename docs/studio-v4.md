# 画布工坊 V4：元素级自由排版（开发契约）

旧的画布工坊（V3）是「17 种固定组件 × 64 个变体」，再通过一个「数据 × 展现方式」查表把用户的选择映射过去。不自由，还会悄悄改写选择。V4 整个换掉：

- 画布上摆的是**基础元素**（文字、矩形、线、进度条、圆环、图表、图标、图片、列表），每个元素都能自由放置、改大小，并单独绑定数据字段。
- 「卡片」= 一组元素。内置卡片库和用户保存的卡片插进画布后，就是普通的元素组，可以拆开改。
- 存什么就渲染什么，没有中间映射。

屏幕：400×300，三色（黑 / 白 / 红）。打包后 ≤ 32KB（固件 1.8.0）。

## 文件划分

| 文件 | 内容 |
|---|---|
| `host/studio_canvas.py` | 绘图底层：`DualPlaneCanvas`、字体 `get_font` / `text_width` / `truncate_text` / `has_cjk`、`pack_canvas`、`MAX_COMPRESSED = 32768`、`build_studio_data_context(cfg, last_msgs, allow_network_weather=False, now=None)`。从旧 `studio_layout.py` 原样搬过来，去掉组件外框（chrome）、预设、旧配置归一化。 |
| `host/studio_data.py` | 不动。数据字段注册表：`resolve_field(ctx, field_id, props) -> ResolvedField`、`list_data_fields(ctx)`、`DATA_CATEGORIES`。 |
| `host/image_dither.py` | 不动。图片三色抖动。 |
| `host/studio_render.py` | 元素渲染：`render_layout`、模板解析、各元素绘制。 |
| `host/studio_model.py` | 元素类型、属性 schema、默认值、归一化、配置迁移。 |
| `host/studio_presets.py` | 内置整屏布局 `PRESETS` 和内置卡片 `LIBRARY_CARDS`（纯数据）。 |
| `host/studio_editor.py` | 无界面编辑控制器 `EditorController`（不导入界面库）。 |
| `host/qt/studio.py` | Qt 画布工坊界面，只调用 `EditorController` / `studio_render`。 |

删除：`studio_layout.py`、`studio_widgets.py`，以及旧测试 `tests/test_studio.py`、`tests/test_studio_data.py` 里依赖 V3 组件的部分。Tk 版 `studio_tab.py` / `studio_sidebar.py` 与对应测试已随 Tk 界面删除。

## 配置格式（`config.json` 的 `v2.studio`）

```json
{
  "version": 4,
  "refresh_min": null,
  "active": "main",
  "layouts": {
    "main": {"name": "我的布局", "elements": [ /* 元素，按 z 序从下到上 */ ]}
  },
  "library": [
    {"id": "card_ab12", "name": "我的额度卡", "w": 190, "h": 80, "elements": [ /* 坐标相对卡片左上角 */ ]}
  ],
  "legacy": { /* 旧 V3 配置原样保留，不读 */ }
}
```

`refresh_min`：`null` 表示跟随全局；`0` 表示仅手动推送；其他值为分钟数。

`active` 是画布工坊当前编辑的布局；真正推送到屏幕的布局由 `push_layout`（布局 id，可选）决定，缺省或失效时回落到 `active`。

### 推送入口和推送哪个画布

- **画布工坊只负责设计画布，没有任何推送入口。**
- 推送只在左侧栏的「画布」页进行：在「推送的画布」里选一个布局（写入 `v2.studio.push_layout`），点「推送」，或点「立即推送」（推送后屏幕立刻整屏刷新，快捷键 Ctrl+Shift+P）。屏幕预览显示的也是所选的推送画布。
- 新版本靠新建画布来做，没有「草稿 / 发布」两份配置：在工坊里编辑别的画布不影响正在推的画布，在侧栏选中新画布后才会推新的。
- 工坊正在编辑的画布正是推送画布时，后台自动重推会暂停，离开工坊后恢复，内容变了就照常推一次。
- 侧栏「画布」页只显示推送画布里的组件实际用到的全局数据设置（主显示 / 模型面板 / 速率窗口 / 额度厂商 / 活动日历），与「仪表」页共用同一份设置；一项都不用到则整块不显示。组件独有的设置留在工坊属性面板。

### 元素

```json
{
  "id": "e12", "type": "text",
  "x": 10, "y": 8, "w": 180, "h": 24,
  "name": "", "group": null, "hidden": false, "locked": false,
  "props": { }
}
```

- 坐标为整数像素，允许部分超出画布（渲染时裁掉）。最小 w / h 为 4（`line` 可以是 1）。
- `group`：同一字符串的元素属于同一组。点选组内任一元素会选中整组，移动 / 缩放作用于整组外接框。
- 列表顺序就是 z 序。

## 元素类型和属性

颜色取值 `"black" | "red" | "white"`。`"auto"` 表示平时黑色，绑定的字段 `is_alert` 时变红。

字号取值：`10 12 14 16 20 24 28 32 40 48 56 64`。`get_font` 内部会对小号做像素对齐：中文 ≤14 用宋体点阵，英文 ≤17 用 Tahoma，≥18 用 Bahnschrift。

### 模板语法（用于 `text.text`、`ring.center`）

- `{字段ID}` → `value`
- `{字段ID|sub}` / `{字段ID|label}` / `{字段ID|pct}`（四舍五入的整数，不带 %）/ `{字段ID|unit}`
- 未知字段 → `--`
- `{{` / `}}` 为转义的花括号

示例：`"今日 {tm.today_tokens}"`、`"{quota.Claude.5h_left|pct}%"`

跟随仪表盘「今日 / 累计」主口径切换的字段：`tm.primary_full`（完整位数）、`tm.primary_cost`、`tm.primary_label`（TODAY / TOTAL），副口径 `tm.alt_short`、`tm.alt_label`。`tm.today_full` / `tm.total_short` 是前两者的兼容别名，同样跟随主 / 副槽位。`tp.*`、`cache.*` 和 `roi.multiplier` 也跟随主口径：今日用今日（无数据时回退本月），累计用全周期 allTime；累计 ROI 按历史跨度折算成平均每月回本倍率。

| type | 默认尺寸 | props（默认值） |
|---|---|---|
| `text` | 120×20 | `text:"文字"`, `size:14`, `bold:false`, `color:"black"`, `align:"left"`(left/center/right), `valign:"top"`(top/middle/bottom), `fit:"shrink"`(shrink=放不下时逐级缩小字号，最小 10，再放不下截断加…；clip=直接截断), `wrap:false`(true 时按宽度换行，行高 = 字号 × 1.25), `upper:false` |
| `rect` | 80×40 | `fill:"none"`(none/black/red/white/dither=25% 黑网点/dither_red), `stroke:"black"`(none/black/red/white), `stroke_w:1`(1–4), `radius:0`(0–12), `dash:"solid"`(solid/dashed/dotted) |
| `line` | 120×1 | `color:"black"`, `width:1`(1–4), `dash:"solid"`。w≥h 时画水平线（垂直居中），否则画竖线 |
| `bar` | 120×8 | `field:"quota.Claude.5h_left"`, `value:null`(没有 field 时的 0–100 静态值), `color:"auto"`, `track:"outline"`(outline/dither/none/line=底部 1px 线), `style:"solid"`(solid/segments), `segments:10`, `invert:false`(显示 100-pct), `direction:"h"`(h/v，v 从下往上) |
| `ring` | 64×64 | `field:"quota.Claude.5h_left"`, `value:null`, `thickness:6`(1–20), `color:"auto"`, `track:"dither"`(dither/outline/none/solid_black), `sweep:360`(360 圆环 / 270 仪表), `center:"{quota.Claude.5h_left|pct}%"`(空串=不写字), `center_size:16`, `center_bold:true` |
| `chart` | 180×60 | `field:"tm.trend_15d"`(series 字段，或特殊值 `tm.heat`), `kind:"line"`(line/area/bars/dots/heat), `color:"black"`, `alert_color:"red"`(alert 数据点 / 最大值的颜色，none=不强调), `labels:"ends"`(none/ends/all，x 轴标签), `label_size:10`, `baseline:true`(底部 1px 基线), `max_marker:true`(标出最大值) |
| `icon` | 24×24 | `name:"weather"`(weather/sun/cloud/rain/snow/storm/fog/battery/bolt/check/box/star/dot/arrow_up/arrow_down/clock/calendar/flame), `field:""`(battery 默认 `hw.mouse_pct`；weather 用 ctx 天气代码), `color:"black"`, `accent:"red"`(图标里的强调色，比如太阳、低电量) |
| `image` | 120×90 | `path:""`, 加上 `image_dither.DEFAULTS` 的全部键（algorithm/fit/levels/…）。没有图时画占位（细框 + 对角线） |
| `list` | 180×80 | `source:"todo"`(todo / quota / `series:<字段ID>`), `max_items:5`, `size:12`, `row_h:18`, `marker:"auto"`(auto/check/dot/num/none；todo 的 auto=复选框，其他=none), `show_value:true`(右对齐显示 value/sub), `color:"black"`, `alert_color:"red"`, `divider:false`(行间 1px 点线) |

各数据源的列表行：
- `todo`：复选框 + 文字，已完成的划掉，重要的打红星或红字。
- `quota`：厂商名 + 最紧窗口剩余百分比。
- `series:X`：label 在左，sub 或 value 在右。

`chart kind=heat`：读 `ctx["heat"]`，GitHub 式 7 行 × N 周格子，4 档浓度（白 / 网点 / 黑 / 红=峰值）。

### 成品组件 `component`（所见即所存）

除了上面九种基础元素，还有第十种元素 `component`：一个整体的成品组件，比如 Token 总量、额度列表、天气、待办、热力图、状态栏。

- 在属性面板里直接选 `kind` / `variant` 和参数。存的就是这些值，没有任何映射。
- 改尺寸后，内部按新尺寸重新排版。
- 「拆成元素」后，它会变成一组普通基础元素（同一个 group），可以逐个改。

```json
{"id": "e3", "type": "component", "x": 8, "y": 8, "w": 190, "h": 90,
 "props": {"kind": "token_total", "variant": "hero", "...": "该 kind 自己的参数"}}
```

默认尺寸 190×90（实际以 kind 自己的 default_size 为准）。

组件由 `host/studio_components.py` 定义（第二阶段由设计 agent 编写）。每个组件就是一个函数：把 (w, h, props, ctx) 展开成基础元素列表。渲染和「拆成元素」用的是同一个展开结果，所以两者的样子一定一致。

```python
COMPONENTS: dict[str, dict]
    # kind -> {"label": 中文名, "category": 分类, "variants": [(id, 中文名)],
    #          "default_size": (w, h), "min_size": (w, h), "props": [属性描述，格式同 PROP_SCHEMA]}
component_choices() -> list[(kind, label, category)]
component_prop_schema(kind) -> list[dict]          # 含 variant 选择 + 该组件参数
component_default_props(kind, variant=None) -> dict  # 含 kind、variant
normalize_component_props(props) -> dict
expand_component(el: dict, ctx: dict) -> list[dict]
    # 返回绝对坐标的基础元素（不含 component），全部落在 el 的框内；可依赖 ctx 决定行数（比如额度厂商数）
```

各模块分工：
- `studio_render`：遇到 `component` 时延迟 `import studio_components`，调用 `expand_component`，再按普通元素渲染并裁剪到框内。模块不存在时画一个灰色占位框，中间写组件名。
- `studio_model`：`component` 属于 `ELEMENT_TYPES`。它的 props 交给 `studio_components.normalize_component_props`；模块不存在时原样保留 dict。
- `EditorController` 新增：
  - `add_component(kind, variant=None, x=None, y=None) -> dict`
  - `component_choices()`
  - `explode_selected() -> list[str]`：把选中的 component 换成展开后的元素组，可撤销
  - `prop_schema(type, element=None)`：type 为 component 时，返回 `component_prop_schema(element.props.kind)`
- `StudioTab`：
  - 左栏「添加」分两组：「组件」（按分类列出，点击插入）和「元素」（九种基础元素）。
  - 选中 component 时，检查器显示组件类型（只读）、样式（variant 下拉）、组件参数，以及「拆成元素」按钮。

## studio_render 接口

```python
render_layout(elements: list[dict], ctx: dict, *, width=400, height=300) -> DualPlaneCanvas
render_elements_preview(elements, ctx, w, h, *, scale=1) -> PIL.Image RGB   # 卡片库缩略图用
resolve_template(text: str, ctx: dict) -> tuple[str, bool]   # (文字, 是否含 alert 字段)
```

- 隐藏的元素跳过。每个元素裁剪在自己的框内（`canvas.clip`）。单个元素抛异常时记 debug 日志，在框里画一个小 ×，不影响其他元素。
- 渲染结果必须是确定的（同样的输入 → 同样的字节），worker 靠 CRC 去重。

## studio_model 接口

```python
ELEMENT_TYPES: tuple[tuple[str, str], ...]        # (type, 中文名)
PROP_SCHEMA: dict[str, list[dict]]                # type -> 属性描述列表，界面据此自动生成表单
default_props(type) -> dict
default_size(type) -> tuple[int, int]
normalize_element(raw, used_ids: set[str]) -> dict | None
normalize_studio_config(raw) -> dict              # 永远返回合法的 v4 配置；旧版 → legacy + 默认预设
active_elements(cfg) -> list[dict]                # 当前布局的元素
new_id(prefix, used: set[str]) -> str
```

属性描述 `PROP_SCHEMA[type]` 的每一项：

```python
{"key": "size", "label": "字号", "kind": "choice", "options": [(10, "10"), ...]}
```

`kind` 取值：
- `text`：单行；`multiline` 时多行，配合 `template: true` 表示可插字段
- `int`：带 `min` / `max` / `step`
- `choice`：带 `options`
- `bool`
- `color`：选项为 black/red/white，可选带 auto
- `field`：数据字段选择，带 `kinds` 过滤，比如 `["pct"]`、`["series"]`
- `image`：选择图片文件
- `dither`：一组抖动参数，界面用专门的子面板

可选键：`group`（表单分组标题，如「数据」「样式」）、`when`（`{"key": "kind", "in": ["heat"]}`，条件显示）。

## EditorController 接口（studio_editor.py）

```python
EditorController(studio_cfg=None, *, app_cfg=None, last_msgs=None)

# 配置
load_config(cfg); to_config() -> dict（深拷贝的 v4 配置）
version: int  # 每次有改动 +1，界面据此判断要不要重渲染

# 布局
layout_choices() -> list[(id, name)]; active_layout_id: str
set_active_layout(id); new_layout(name, preset_id=None) -> id
rename_layout(id, name); delete_layout(id) -> bool（至少留一个）; duplicate_layout(id) -> id
preset_choices() -> list[(preset_id, name)]
apply_preset(preset_id)   # 用预设替换当前布局的元素，可撤销

# 元素
elements() -> list[dict]（当前布局，z 序；返回内部对象的只读视图或拷贝）
get(eid) -> dict | None
add_element(type, x=None, y=None, w=None, h=None, props=None) -> dict   # 默认放在画布中央；新元素自动选中
insert_card(card_id, x=None, y=None) -> list[str]                       # 插入为一组，自动选中
delete_selected() -> int; duplicate_selected() -> list[str]（偏移 +8,+8）
copy_selected(); paste() -> list[str]
update_props(eid, updates: dict, *, coalesce_key: str | None = None) -> bool
    # 同一 coalesce_key 连续调用只记一次撤销（拖滑块用）
set_geometry(eid, x=None, y=None, w=None, h=None) -> bool
set_meta(eid, name=None, hidden=None, locked=None) -> bool

# 选择
selection: list[str]
select(ids, additive=False); clear_selection(); select_all()
hit_test(x, y) -> tuple[str | None, str | None]   # (元素id, 手柄: "nw".."w" | "move" | None)；手柄只对单选 / 整组的外接框生效
selection_bbox() -> tuple[x, y, w, h] | None

# 拖拽（逻辑像素坐标，0..400 / 0..300）
begin_drag(x, y, *, additive=False) -> str | None
    # "move" | "resize:<手柄>" | "marquee" | None；点到空白开始框选，点到已选元素不改选择
update_drag(x, y, *, shift=False, alt=False) -> bool
    # shift=等比 / 锁轴；alt=临时关闭吸附
end_drag() -> bool                        # 有改动时记一次撤销
drag_guides: list[tuple[str, int]]        # ("v", x) / ("h", y)，智能对齐参考线（画布边缘、中线、其他元素的边和中线）
marquee: tuple[x0, y0, x1, y1] | None
nudge(dx, dy) -> bool                     # 连续 nudge 合并成一次撤销

# 排列
align(edge)   # left/hcenter/right/top/vmiddle/bottom；多选时对齐到选区外接框，单选时对齐到画布
distribute(axis)                          # "h"/"v"，至少 3 个
bring_to_front(); send_to_back(); bring_forward(); send_backward()
group_selected() -> str | None; ungroup_selected() -> bool

# 吸附
snap_enabled: bool; grid_step: int（默认 2）; set_snap(enabled, step=None)

# 撤销
undo() -> bool; redo() -> bool; can_undo(); can_redo()   # 上限 100 步

# 卡片库
library_cards() -> list[dict]   # {"id","name","w","h","builtin": bool}，内置在前
save_selection_as_card(name) -> dict | None
delete_card(card_id) -> bool（内置卡片不能删）
card_preview(card_id, scale=2) -> PIL.Image

# 数据
set_data_context(last_msgs=None, app_cfg=None)
data_categories() -> list[(id, name)]
data_fields(query="", category=None, kinds=None) -> list[dict]   # {"id","label","category","kind","preview"}
field_preview(field_id) -> str

# 渲染
render(*, refresh_data=False, allow_network_weather=False) -> dict
    # {"preview": PIL RGB 400x300, "canvas", "payload": bytes | None, "crc": int | None,
    #  "size_bytes": int, "max_bytes": 32768, "fits_32k": bool, "status_text": str,
    #  "status_level": "ok"|"warn"|"error", "error": str, "fresh": True}

# 杂项
element_types() -> list[(type, name)]; prop_schema(type) -> list[dict]
get_refresh_min() -> int | None; set_refresh_min(v)
```

## StudioTab 构造和对外方法（历史记录：Tk 版已删除，Qt 见 `host/qt/studio.py`）

```python
StudioTab(parent, *, studio_cfg, app_cfg, last_msgs, colors, ui_scale,
          on_change, on_apply, on_push, on_toggle_sidebar=None, on_popout=None,
          sidebar_collapsed=False, file_dialog=None)
.frame; .pack(**kw); .grid(**kw); .controller (EditorController)
.push_btn; .action_status_var (tk.StringVar)
set_push_enabled(bool); set_sidebar_collapsed_label(bool); set_status(text)
sync_external_config(cfg); update_data_context(last_msgs=None, app_cfg=None) -> render dict
cancel_jobs(); on_push_clicked(refresh=False)
```

回调：
- `on_change(cfg, render_res)`：每次有改动后防抖调用。
- `on_apply(cfg, render_res)`：设为当前页。
- `on_push(render_res, refresh)`：推送（Tk 版遗留；Qt 版工坊已无推送入口，见上文「推送入口和推送哪个画布」）。

## 视觉方向

瑞士 / 编辑部风格：
- **层级靠字号拉开**：大号 Bahnschrift 数字，配小号大写标签。
- **用 1px 实线分区**，少用点线和网点。
- **红色只用于告警和一个强调点**。
- **留白充足**，四周边距统一 8px，栅格 4px。

不要每个卡片都套框加标题栏。

---

# 第二轮修改（用户反馈）

用户反馈的五个问题：
1. 仪表盘要能复用一直在用的固件仪表盘样式。
2. 没法从空白开始做组件，也没法自己选数据和样式。
3. 侧栏太窄，而且宽度调不了。
4. 一些按钮应该用图标。
5. 界面太复杂。

## A. 经典面板 `classic`（复用固件样式，像素级一致）

新增第十一种元素 `classic`。它直接用固件绘图代码（`firmware/test/preview/build/epaper_render.exe`，Qt 屏幕预览也用它）渲染整屏仪表盘，再裁出其中一块面板贴到画布上，所以和真屏一模一样。

- `props: {"panel": "tokens" | "quota" | "status" | "activity" | "trend" | "models" | "full"}`
- **尺寸固定**：等于面板原始尺寸，不能改尺寸，只能移动。
- `host/firmware_render.py` 负责：
  - `CLASSIC_PANELS: dict[panel, {"label", "x", "y", "w", "h"}]`：面板在固件 400×300 画面里的裁剪框。`full` 是整屏。
  - `find_renderer() -> Path | None`：查找 `epaper_render.exe`，查找位置和 gui.renderer_candidates 一致。
  - `render_dashboard(ctx) -> PIL.Image | None`：用 ctx 里的 dash/quota/models/heat/mouse 消息编成协议行（等价于 gui.preview_input），调用 exe 拿到 PPM。
    - 按输入字节缓存，同样的数据只跑一次。
    - 超时 5 秒。
    - Windows 下用 CREATE_NO_WINDOW。
  - `panel_masks(ctx, panel) -> (black_mask, red_mask) | None`：裁好的两张 1-bit mask。
- **渲染**：`studio_render` 遇到 `classic` 时用 `panel_masks` 贴图。exe 不存在或失败时，画浅网点占位框，并写明「需要编译固件预览渲染器」。
- **数据模型**：`studio_model` 中 `classic` 的默认尺寸、最小尺寸、最大尺寸都从 `firmware_render.CLASSIC_PANELS` 取（延迟导入）。新增 `fixed_size(type, props) -> (w, h) | None`，classic 返回面板尺寸，其他类型返回 None。
- **编辑器**：fixed_size 不为 None 的元素不显示缩放手柄，`set_geometry` 忽略 w/h 的修改。它所在的组整体缩放时，该元素只移动位置、不改尺寸。
- **预设**：新增「经典仪表盘」（id `classic`），排在第一个，并设为 `DEFAULT_PRESET_ID`。
  - 由 tokens / quota / status / activity / trend / models 六块面板放在原位置组成，再加上固件里的网点分隔线（line 元素，dash=dotted）。
  - 渲染结果应与 epaper_render 的整屏输出逐像素一致，或只差分隔线。
- 不能「拆成元素」，界面里这个按钮不显示。

## B. 通用指标组件 `metric`（自选数据和样式）

在 `studio_components` 中新增 kind `metric`，类别为「通用」，排在组件列表最前面。

props：
- `field`：任意字段
- `label`：留空时用字段名
- `variant`：
  - `number`：大数字 + 标签 + 副文字
  - `ring`：圆环 + 中心数字
  - `bar`：标签 / 数值 + 进度条
  - `spark`：series 字段的迷你图 + 当前值
  - `list`：series 字段的列表
  - `inline`：一行「标签 …… 值」
- `accent`：auto / black / red
- `show_sub`
- `value_size`：auto / 具体字号

字段类型和样式不匹配时，比如对没有 pct 的字段选了 ring，用 0 渲染并在副文字处写「无百分比」。不要偷偷换样式。

## C. 从空白做组件（组件编辑模式）

界面上统一叫法：卡片库改名「我的组件」，用户卡片就是自己做的组件。

EditorController 新增：

```python
canvas_size -> (w, h)                                # 当前编辑画布尺寸：整屏 400×300；组件编辑模式下为组件尺寸
begin_component_edit(card_id=None, w=190, h=90, name="新组件") -> None
    # 进入组件编辑：画布换成 w×h 的独立画布。card_id 为 None 表示从空白开始；否则载入该卡片的元素（内置卡片载入的是副本）
editing_component -> dict | None                     # {"card_id", "name", "w", "h"}，不在编辑模式时为 None
set_component_canvas_size(w, h)                      # 范围 24..400 × 24..300，可撤销
end_component_edit(save: bool, name=None) -> dict | None
    # save=True 时存入 library：新建，或覆盖原来的用户卡片；编辑内置卡片时另存为新卡片。返回卡片
```

- 组件编辑模式下，吸附、参考线、对齐、居中都以组件画布为边界，`render()` 按组件尺寸出图。这时不打包也不推送，`payload=None`，`status_text` 为「组件 190×90」。
- 撤销栈：进入时保存整屏的撤销栈，退出时恢复。组件编辑过程中的撤销是独立的。

## D. 界面偏好

`studio_cfg["ui"] = {"left_w": int, "right_w": int, "tab": str, "collapsed": [str], "sidebar_split": int, "dock_collapsed": bool, "dock_folded": [str], "dock_tab": "props" | "layers"}` 原样保存，normalize 只做范围校验：left 180–480，right 240–520。界面拖动分栏、隐藏停靠区或折叠属性 / 图层面板后写回这里；`collapsed` / `dock_folded` 是折叠的组件组 / 面板 id 列表。

## E. 界面简化原则

- 顶栏只留一行，常用操作用图标按钮，悬停有提示。
- 对齐、分布、层级不常驻：多选时出现在右栏顶部，单选时放进右键菜单。
- 左栏（组件库 / 属性）与右侧停靠区（属性 / 图层）各用一个胶囊切换，同一时间只看一个；
  Qt 版把「添加」与「我的组件」合在组件库里，用分组展开，不再单独占一个标签页。
- 画布与停靠区之间用可拖动分隔条调宽度，并记住宽度。默认右栏约 260。
