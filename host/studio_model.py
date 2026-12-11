"""画布工坊 V4 数据模型：元素类型、属性 schema、默认值、归一化、配置迁移。

不导入界面库，也不导入 studio_render。
"""
from __future__ import annotations

import copy
import importlib
from typing import Any

import coerce

CANVAS_W = 400
CANVAS_H = 300
STUDIO_VERSION = 4

ELEMENT_TYPES: tuple[tuple[str, str], ...] = (
    ("text", "文字"),
    ("rect", "矩形"),
    ("line", "线条"),
    ("bar", "进度条"),
    ("ring", "圆环"),
    ("chart", "图表"),
    ("icon", "图标"),
    ("image", "图片"),
    ("list", "列表"),
    ("component", "组件"),
    ("classic", "经典面板"),
)
_TYPE_IDS = tuple(t for t, _ in ELEMENT_TYPES)

DEFAULT_SIZES: dict[str, tuple[int, int]] = {
    "text": (120, 20),
    "rect": (80, 40),
    "line": (120, 1),
    "bar": (120, 8),
    "ring": (64, 64),
    "chart": (180, 60),
    "icon": (24, 24),
    "image": (120, 90),
    "list": (180, 80),
    "component": (190, 90),
    "classic": (199, 72),
}

# 经典面板兜底尺寸（firmware_render 不可用时使用）：panel -> (label, w, h)
_CLASSIC_FALLBACK: dict[str, tuple[str, int, int]] = {
    "tokens": ("Token", 199, 72),
    "quota": ("额度", 199, 208),
    "status": ("状态栏", 199, 18),
    "activity": ("活跃热力", 200, 154),
    "trend": ("趋势", 200, 72),
    "models": ("模型", 200, 70),
    "full": ("整屏", 400, 300),
}


def classic_panels() -> dict[str, dict]:
    """panel -> {"label","w","h",...}。优先取 firmware_render.CLASSIC_PANELS（延迟导入），缺失时用兜底尺寸。"""
    out: dict[str, dict] = {k: {"label": v[0], "w": v[1], "h": v[2]} for k, v in _CLASSIC_FALLBACK.items()}
    try:
        fr = importlib.import_module("firmware_render")
        for k, v in dict(fr.CLASSIC_PANELS).items():
            if k in out and isinstance(v, dict):
                out[k] = {**out[k], "label": str(v.get("label") or out[k]["label"]),
                          "w": max(1, int(v["w"])), "h": max(1, int(v["h"]))}
    except Exception:
        pass
    return out


def classic_panel_options() -> list[tuple[str, str]]:
    """经典面板下拉选项。models 已迁移成可调高度的 component models(dense)，不再作为经典面板出现。"""
    return [(k, v["label"]) for k, v in classic_panels().items() if k != "models"]


def fixed_size(type_: str, props: dict | None = None) -> tuple[int, int] | None:
    """尺寸固定的元素类型（目前只有 classic）返回 (w, h)，其他类型返回 None。"""
    if type_ != "classic":
        return None
    panel = (props or {}).get("panel")
    panels = classic_panels()
    if panel not in panels:
        panel = "tokens"
    return panels[panel]["w"], panels[panel]["h"]

FONT_SIZES = (10, 12, 14, 16, 20, 24, 28, 32, 40, 48, 56, 64)
COORD_LIMIT = 2000
MAX_TEXT_LEN = 500

# ---------------------------------------------------------------------------
# 抖动参数（image）
# ---------------------------------------------------------------------------
try:  # pragma: no cover - 取决于 PIL 是否可用
    import image_dither as _dither

    _DITHER_DEFAULTS: dict[str, Any] = dict(
        getattr(_dither, "DEFAULTS", None) or _dither.DitherParams().to_dict()
    )
    _ALGORITHMS = tuple(_dither.ALGORITHMS)
    _FIT_MODES = tuple(_dither.FIT_MODES)
except Exception:  # pragma: no cover
    _dither = None
    _DITHER_DEFAULTS = {
        "algorithm": "waveshare", "fit": "cover", "black_level": 0, "white_level": 255,
        "gamma": 1.0, "contrast": 1.0, "brightness": 0.0, "red_boost": 1.0,
        "allow_red": True, "invert": False, "rotate": 0, "crop_x": 0.5, "crop_y": 0.5,
    }
    _ALGORITHMS = ("waveshare",)
    _FIT_MODES = ("cover", "contain", "stretch")

DITHER_KEYS: tuple[str, ...] = tuple(_DITHER_DEFAULTS.keys())


def _normalize_dither(merged: dict) -> dict:
    src = {k: merged.get(k, _DITHER_DEFAULTS[k]) for k in DITHER_KEYS}
    if _dither is not None:
        try:
            return _dither.DitherParams.from_dict(src).to_dict()
        except Exception:
            pass
    return dict(_DITHER_DEFAULTS)


# ---------------------------------------------------------------------------
# 属性 schema
# ---------------------------------------------------------------------------
def _colors(auto: bool = False, white: bool = True) -> list[tuple[str, str]]:
    out = []
    if auto:
        out.append(("auto", "自动"))
    out += [("black", "黑"), ("red", "红")]
    if white:
        out.append(("white", "白"))
    return out


_FONT_OPTS = [("system", "系统字体"), ("fw", "固件字体 (按字号自动)"),
              ("helvR08", "固件 Helvetica 8"), ("helvB08", "固件 Helvetica 粗 8"),
              ("helvR10", "固件 Helvetica 10"), ("helvB10", "固件 Helvetica 粗 10"),
              ("helvB12", "固件 Helvetica 粗 12"), ("helvB14", "固件 Helvetica 粗 14"),
              ("helvR18", "固件 Helvetica 18"), ("helvB18", "固件 Helvetica 粗 18"),
              ("helvB24", "固件 Helvetica 粗 24"),
              ("logisoso20", "固件 Logisoso 20"), ("logisoso24", "固件 Logisoso 24"),
              ("logisoso28", "固件 Logisoso 28"), ("logisoso32", "固件 Logisoso 32"),
              ("logisoso38", "固件 Logisoso 38 (纯数字)"), ("logisoso54", "固件 Logisoso 54"),
              ("wqy12", "固件 文泉驿 12"), ("wqy14", "固件 文泉驿 14")]


def _P(key, label, kind, default, group, **kw) -> dict:
    d = {"key": key, "label": label, "kind": kind, "default": default, "group": group}
    d.update(kw)
    return d


_SIZE_OPTS = [(s, str(s)) for s in FONT_SIZES]
_DASH_OPTS = [("solid", "实线"), ("dashed", "虚线"), ("dotted", "点线")]
_LINE_DASH_OPTS = _DASH_OPTS + [("dither", "网点")]
_G_CONTENT, _G_DATA, _G_STYLE = "内容", "数据", "样式"


def _field(default: str, kinds=None, label="数据字段") -> dict:
    d = _P("field", label, "field", default, _G_DATA)
    if kinds:
        d["kinds"] = list(kinds)
    return d


PROP_SCHEMA: dict[str, list[dict]] = {
    "text": [
        _P("text", "文字", "text", "文字", _G_CONTENT, multiline=True, template=True),
        _P("size", "字号", "choice", 14, _G_STYLE, options=_SIZE_OPTS),
        _P("bold", "加粗", "bool", False, _G_STYLE),
        _P("color", "颜色", "color", "black", _G_STYLE, options=_colors(auto=True, white=True)),
        _P("align", "水平对齐", "choice", "left", _G_STYLE,
           options=[("left", "左"), ("center", "中"), ("right", "右")]),
        _P("valign", "垂直对齐", "choice", "top", _G_STYLE,
           options=[("top", "上"), ("middle", "中"), ("bottom", "下")]),
        _P("fit", "放不下时", "choice", "shrink", _G_STYLE,
           options=[("shrink", "缩小字号"), ("clip", "直接截断")]),
        _P("wrap", "自动换行", "bool", False, _G_STYLE),
        _P("upper", "大写", "bool", False, _G_STYLE),
        _P("font", "字体", "choice", "system", _G_STYLE, options=_FONT_OPTS),
    ],
    "rect": [
        _P("fill", "填充", "choice", "none", _G_STYLE,
           options=[("none", "无"), ("black", "黑"), ("red", "红"), ("white", "白"),
                    ("dither", "网点"), ("dither_red", "红网点")]),
        _P("stroke", "描边", "choice", "black", _G_STYLE,
           options=[("none", "无"), ("black", "黑"), ("red", "红"), ("white", "白")]),
        _P("stroke_w", "描边粗细", "int", 1, _G_STYLE, min=1, max=4, step=1),
        _P("radius", "圆角", "int", 0, _G_STYLE, min=0, max=12, step=1),
        _P("dash", "线型", "choice", "solid", _G_STYLE, options=_DASH_OPTS),
    ],
    "line": [
        _P("color", "颜色", "color", "black", _G_STYLE, options=_colors()),
        _P("width", "粗细", "int", 1, _G_STYLE, min=1, max=4, step=1),
        _P("dash", "线型", "choice", "solid", _G_STYLE, options=_LINE_DASH_OPTS),
    ],
    "bar": [
        _field("quota.Claude.5h_left", ["pct"]),
        _P("value", "静态值", "int", None, _G_DATA, min=0, max=100, step=1, nullable=True),
        _P("invert", "反向 (100-值)", "bool", False, _G_DATA),
        _P("color", "颜色", "color", "auto", _G_STYLE, options=_colors(auto=True)),
        _P("track", "底轨", "choice", "outline", _G_STYLE,
           options=[("outline", "描边"), ("dither", "网点"), ("none", "无"), ("line", "底线")]),
        _P("style", "样式", "choice", "solid", _G_STYLE,
           options=[("solid", "实心"), ("segments", "分段")]),
        _P("segments", "分段数", "int", 10, _G_STYLE, min=2, max=40, step=1,
           when={"key": "style", "in": ["segments"]}),
        _P("direction", "方向", "choice", "h", _G_STYLE, options=[("h", "横向"), ("v", "纵向")]),
    ],
    "ring": [
        _field("quota.Claude.5h_left", ["pct"]),
        _P("value", "静态值", "int", None, _G_DATA, min=0, max=100, step=1, nullable=True),
        _P("center", "中心文字", "text", "{quota.Claude.5h_left|pct}%", _G_CONTENT, template=True),
        _P("center_size", "中心字号", "choice", 16, _G_STYLE, options=_SIZE_OPTS),
        _P("center_bold", "中心加粗", "bool", True, _G_STYLE),
        _P("thickness", "环宽", "int", 6, _G_STYLE, min=1, max=20, step=1),
        _P("color", "颜色", "color", "auto", _G_STYLE, options=_colors(auto=True)),
        _P("track", "底轨", "choice", "dither", _G_STYLE,
           options=[("dither", "网点"), ("outline", "描边"), ("none", "无"), ("solid_black", "实心黑")]),
        _P("sweep", "扫过角度", "choice", 360, _G_STYLE, options=[(360, "圆环"), (270, "仪表")]),
    ],
    "chart": [
        _field("tm.trend_15d", ["series"]),
        _P("field2", "叠加柱状字段（叠加图用）", "field", "", _G_DATA,
           when={"key": "kind", "in": ["overlay"]}),
        _P("kind", "图表类型", "choice", "line", _G_STYLE,
           options=[("line", "折线"), ("area", "面积"), ("bars", "柱状"), ("dots", "点"), ("heat", "热力图"),
                    ("overlay", "折线 + 柱状叠加")]),
        _P("color", "颜色", "color", "black", _G_STYLE, options=_colors()),
        _P("alert_color", "强调色", "choice", "red", _G_STYLE,
           options=[("red", "红"), ("black", "黑"), ("none", "不强调")]),
        _P("labels", "x 轴标签", "choice", "ends", _G_STYLE,
           options=[("none", "无"), ("ends", "两端"), ("all", "全部")],
           when={"key": "kind", "in": ["line", "area", "bars", "dots", "overlay"]}),
        _P("label_size", "标签字号", "choice", 10, _G_STYLE, options=_SIZE_OPTS),
        _P("baseline", "底部基线", "bool", True, _G_STYLE),
        _P("max_marker", "标出最大值", "bool", True, _G_STYLE),
        _P("font", "标签字体", "choice", "system", _G_STYLE,
           options=[("system", "系统字体"), ("fw", "固件字体")]),
        _P("last_marker", "标出最新(今天)", "bool", False, _G_STYLE),
    ],
    "icon": [
        _P("name", "图标", "choice", "weather", _G_CONTENT, options=[
            ("weather", "天气(实时)"), ("sun", "太阳"), ("partly", "局部多云"), ("cloud", "云"), ("rain", "雨"),
            ("snow", "雪"), ("storm", "雷暴"), ("fog", "雾"), ("battery", "电池"),
            ("bolt", "闪电"), ("check", "对勾"), ("box", "方框"), ("star", "星"),
            ("dot", "圆点"), ("drop", "雨滴"), ("tri_down", "下三角"),
            ("arrow_up", "上箭头"), ("arrow_down", "下箭头"),
            ("clock", "时钟"), ("calendar", "日历"), ("flame", "火焰")]),
        _field("", None, "绑定字段(可选)"),
        _P("color", "颜色", "color", "black", _G_STYLE, options=_colors()),
        _P("accent", "强调色", "color", "red", _G_STYLE, options=_colors()),
    ],
    "image": [
        _P("path", "图片文件", "image", "", _G_CONTENT),
        _P("dither", "抖动参数", "dither", None, _G_STYLE, keys=list(DITHER_KEYS)),
    ],
    "list": [
        _P("source", "数据源", "text", "todo", _G_DATA),
        _P("max_items", "最多行数", "int", 5, _G_DATA, min=1, max=30, step=1),
        _P("show_value", "显示数值", "bool", True, _G_DATA),
        _P("size", "字号", "choice", 12, _G_STYLE, options=_SIZE_OPTS),
        _P("row_h", "行高", "int", 18, _G_STYLE, min=8, max=64, step=1),
        _P("marker", "标记", "choice", "auto", _G_STYLE,
           options=[("auto", "自动"), ("check", "复选框"), ("dot", "圆点"), ("num", "序号"), ("none", "无")]),
        _P("color", "颜色", "color", "black", _G_STYLE, options=_colors()),
        _P("alert_color", "强调色", "choice", "red", _G_STYLE,
           options=[("red", "红"), ("black", "黑"), ("none", "不强调")]),
        _P("divider", "行间分隔线", "bool", False, _G_STYLE),
    ],
    # component 的属性由 studio_components 动态给出（EditorController.prop_schema）。
    "component": [],
    # 经典面板：尺寸固定（见 fixed_size）；选项文字在 EditorController.prop_schema 里按 firmware_render 刷新。
    "classic": [
        _P("panel", "面板", "choice", "tokens", _G_CONTENT,
           options=[(k, v[0]) for k, v in _CLASSIC_FALLBACK.items() if k != "models"]),
        _P("hide_badge", "隐藏内置 TODAY/TOTAL 角标", "bool", False, _G_CONTENT),
    ],
}

def _options_values(item: dict) -> list:
    return [o[0] for o in item.get("options", [])]


_is_num = coerce.is_num
_clamp_int = coerce.clamp_int   # bool 视为坏值，default 原样返回（不裁剪）


def _norm_value(item: dict, raw: Any) -> Any:
    kind = item["kind"]
    default = item.get("default")
    if kind == "text" or kind == "field" or kind == "image":
        if isinstance(raw, str):
            return raw[:MAX_TEXT_LEN] if kind != "field" else raw.strip()[:MAX_TEXT_LEN]
        if _is_num(raw) and kind == "text":
            return str(raw)
        return default
    if kind == "int":
        if raw is None and item.get("nullable"):
            return None
        return _clamp_int(raw, item["min"], item["max"], default)
    if kind == "choice":
        for o in _options_values(item):
            if raw == o and type(raw) is type(o):
                return o
        if isinstance(raw, (str, float)) and not isinstance(raw, bool):
            for o in _options_values(item):
                if isinstance(o, int):
                    try:
                        if int(float(raw)) == o and float(raw) == o:
                            return o
                    except ValueError:
                        pass
        return default
    if kind == "bool":
        return raw if isinstance(raw, bool) else default
    if kind == "color":
        return raw if raw in _options_values(item) else default
    return default


def default_props(type_: str) -> dict:
    """某类型元素的默认 props（深拷贝，可随意修改）。"""
    if type_ == "component":
        return {"kind": "", "variant": ""}
    out: dict[str, Any] = {}
    for item in PROP_SCHEMA.get(type_, []):
        if item["kind"] == "dither":
            out.update(_DITHER_DEFAULTS)
        else:
            out[item["key"]] = copy.deepcopy(item["default"])
    return out


def default_size(type_: str) -> tuple[int, int]:
    return DEFAULT_SIZES.get(type_, (80, 40))


def _components_module():
    try:
        return importlib.import_module("studio_components")
    except Exception:
        return None


def component_min_size(props: dict | None) -> tuple[int, int]:
    """component 的最小尺寸（来自 studio_components.COMPONENTS[kind]["min_size"]，
    个别样式有自己的下限，如 token_total 的经典面板）。"""
    mod = _components_module()
    kind = (props or {}).get("kind")
    try:
        spec = mod.COMPONENTS[kind]
        variant = (props or {}).get("variant")
        ms = (spec.get("min_by_variant") or {}).get(variant) or spec["min_size"]
        return max(4, int(ms[0])), max(4, int(ms[1]))
    except Exception:
        return 4, 4


def min_size(type_: str, props: dict | None = None) -> tuple[int, int]:
    fs = fixed_size(type_, props)
    if fs is not None:
        return fs
    if type_ == "line":
        return 1, 1
    if type_ == "component":
        return component_min_size(props)
    return 4, 4


def normalize_props(type_: str, raw: Any) -> dict:
    """按 schema 校验 props：非法值回落默认，越界夹到范围，丢掉未知键。"""
    src = raw if isinstance(raw, dict) else {}
    if type_ == "component":
        out = dict(src)
        mod = _components_module()
        if mod is not None and hasattr(mod, "normalize_component_props"):
            try:
                res = mod.normalize_component_props(copy.deepcopy(out))
                if isinstance(res, dict):
                    out = res
            except Exception:
                pass
        if not isinstance(out.get("kind"), str):
            out["kind"] = ""
        return out
    out = {}
    for item in PROP_SCHEMA.get(type_, []):
        if item["kind"] == "dither":
            out.update(_normalize_dither(src))
        else:
            key = item["key"]
            out[key] = _norm_value(item, src[key]) if key in src else copy.deepcopy(item["default"])
    return out


# ---------------------------------------------------------------------------
# ids
# ---------------------------------------------------------------------------
def new_id(prefix: str, used: set[str]) -> str:
    """生成不在 used 中的 id（prefix + 递增数字），并登记进 used。"""
    n = len(used) + 1
    while f"{prefix}{n}" in used:
        n += 1
    nid = f"{prefix}{n}"
    used.add(nid)
    return nid


MODELS_DENSE_PROPS = {"kind": "models", "variant": "dense", "rule": False, "max_rows": 0}


# ---------------------------------------------------------------------------
# 旧组件 ID -> 合并后的组件 + 等价选项（加载时自动迁移，幂等）
# ---------------------------------------------------------------------------
def _migrate_component_ids(raw: dict) -> dict:
    """token_panel→token_total(panel)、quota_single→quota_list(provider)、
    countdown→clock_date、weather_12h / weather_now(rain)→weather_hourly。旧配置只换 ID 与选项，坐标尺寸原样保留。"""
    if raw.get("type") != "component":
        return raw
    pr = raw.get("props")
    if not isinstance(pr, dict):
        return raw
    kind, variant = pr.get("kind"), pr.get("variant")
    rule = pr.get("rule") if isinstance(pr.get("rule"), bool) else True
    new: dict[str, Any] | None = None
    if kind == "token_panel":
        new = {"kind": "token_total", "variant": "panel", "show_badge": variant != "no_badge",
               "show_total": True, "rule": rule}
    elif kind == "quota_single":
        new = {"kind": "quota_list", "variant": variant if variant in ("rings", "bars") else "bars",
               "provider": pr.get("provider") if isinstance(pr.get("provider"), str) else "claude",
               "max_rows": 4, "rule": rule}
    elif kind == "countdown":
        new = {"kind": "clock_date", "variant": variant if variant in ("days", "slogan", "both") else "days",
               "title": pr.get("title") if isinstance(pr.get("title"), str) else "",
               "text": pr.get("text") if isinstance(pr.get("text"), str) else "", "rule": rule}
    elif kind == "weather_12h":
        new = {"kind": "weather_hourly",
               "variant": variant if variant in ("curve", "rain", "area") else "curve", "rule": rule}
    elif kind == "weather_now" and variant == "rain":
        new = {"kind": "weather_hourly", "variant": "overlay", "rule": rule}
    if new is None:
        return raw
    out = dict(raw)
    out["props"] = new
    return out


def _migrate_classic_models(raw: dict) -> dict:
    """旧版经典面板 models（固定尺寸、从固件图裁出）→ component models(dense, max_rows=0)，坐标尺寸保持，这样能拉高。"""
    if raw.get("type") != "classic":
        return raw
    pr = raw.get("props")
    if not isinstance(pr, dict) or pr.get("panel") != "models":
        return raw
    fw, fh = _CLASSIC_FALLBACK["models"][1:]
    out = dict(raw)
    out["type"] = "component"
    out["props"] = dict(MODELS_DENSE_PROPS)
    if out.get("w") is None:
        out["w"] = fw
    if out.get("h") is None:
        out["h"] = fh
    return out


def normalize_element(raw: Any, used_ids: set[str]) -> dict | None:
    """校验单个元素。类型未知或不是 dict → None。id 缺失 / 重复时自动分配（并登记进 used_ids）。"""
    if not isinstance(raw, dict):
        return None
    type_ = raw.get("type")
    if type_ not in _TYPE_IDS:
        return None
    raw = _migrate_classic_models(raw)
    raw = _migrate_component_ids(raw)
    type_ = raw.get("type")
    props = normalize_props(type_, raw.get("props"))
    dw, dh = default_size(type_)
    mw, mh = min_size(type_, props)
    fixed = fixed_size(type_, props)
    eid = raw.get("id")
    if isinstance(eid, str) and eid.strip() and eid.strip() not in used_ids:
        eid = eid.strip()
        used_ids.add(eid)
    else:
        eid = new_id("e", used_ids)
    name = raw.get("name")
    group = raw.get("group")
    return {
        "id": eid,
        "type": type_,
        "x": _clamp_int(raw.get("x"), -COORD_LIMIT, COORD_LIMIT, 0),
        "y": _clamp_int(raw.get("y"), -COORD_LIMIT, COORD_LIMIT, 0),
        "w": fixed[0] if fixed else _clamp_int(raw.get("w"), mw, COORD_LIMIT, max(mw, dw)),
        "h": fixed[1] if fixed else _clamp_int(raw.get("h"), mh, COORD_LIMIT, max(mh, dh)),
        "name": name[:40] if isinstance(name, str) else "",
        "group": group.strip() if isinstance(group, str) and group.strip() else None,
        "hidden": raw.get("hidden") is True,
        "locked": raw.get("locked") is True,
        "props": props,
    }


def normalize_elements(raw: Any) -> list[dict]:
    used: set[str] = set()
    out = []
    if isinstance(raw, list):
        for r in raw:
            e = normalize_element(r, used)
            if e is not None:
                out.append(e)
    return out


def elements_bbox(elements: list[dict]) -> tuple[int, int, int, int]:
    if not elements:
        return 0, 0, 0, 0
    x0 = min(e["x"] for e in elements)
    y0 = min(e["y"] for e in elements)
    x1 = max(e["x"] + e["w"] for e in elements)
    y1 = max(e["y"] + e["h"] for e in elements)
    return x0, y0, x1 - x0, y1 - y0


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------
def _presets():
    import studio_presets
    return studio_presets


def instantiate_elements(raw_elements: list[dict], dx: int = 0, dy: int = 0,
                         used_ids: set[str] | None = None, group: str | None = None) -> list[dict]:
    """把预设 / 卡片的元素深拷贝成可放进布局的新元素：重新分配 id，group 统一重映射。"""
    used = used_ids if used_ids is not None else set()
    tmp: set[str] = set()
    out = []
    gmap: dict[str, str] = {}
    for r in raw_elements:
        e = normalize_element(copy.deepcopy(r), tmp)
        if e is None:
            continue
        e["id"] = new_id("e", used)
        e["x"] += dx
        e["y"] += dy
        if group is not None:
            e["group"] = group
        elif e["group"] is not None:
            if e["group"] not in gmap:
                gmap[e["group"]] = new_id("g", used)
            e["group"] = gmap[e["group"]]
        out.append(e)
    return out


def default_layout(preset_id: str | None = None) -> dict:
    p = _presets()
    pid = preset_id if preset_id in p.PRESETS else p.DEFAULT_PRESET_ID
    preset = p.PRESETS[pid]
    return {"name": preset.get("name", "布局"),
            "elements": instantiate_elements(preset.get("elements", []))}


def _normalize_refresh(v: Any) -> int | None:
    if v is None or isinstance(v, bool) or not _is_num(v):
        return None
    i = int(round(v))
    return i if i >= 0 else None


DEFAULT_GROUP_ID = "mine"
DEFAULT_GROUP_NAME = "我的组件"


def normalize_groups(raw: Any) -> list[dict]:
    """用户分组 [{"id","name"}]：id 唯一，永远包含排在最前的 "mine"。"""
    out: list[dict] = [{"id": DEFAULT_GROUP_ID, "name": DEFAULT_GROUP_NAME}]
    seen = {DEFAULT_GROUP_ID}
    if isinstance(raw, list):
        for g in raw:
            if not isinstance(g, dict):
                continue
            gid, name = g.get("id"), g.get("name")
            if not isinstance(gid, str) or not gid.strip():
                continue
            gid = gid.strip()[:40]
            nm = name.strip()[:40] if isinstance(name, str) and name.strip() else "未命名分组"
            if gid == DEFAULT_GROUP_ID:
                out[0]["name"] = nm
            elif gid not in seen:
                seen.add(gid)
                out.append({"id": gid, "name": nm})
    return out


def normalize_card(raw: Any, used_card_ids: set[str]) -> dict | None:
    if not isinstance(raw, dict):
        return None
    elements = normalize_elements(raw.get("elements"))
    if not elements:
        return None
    _, _, bw, bh = elements_bbox(elements)
    cid = raw.get("id")
    if isinstance(cid, str) and cid.strip() and cid.strip() not in used_card_ids:
        cid = cid.strip()
        used_card_ids.add(cid)
    else:
        cid = new_id("card_", used_card_ids)
    name = raw.get("name")
    name = name.strip()[:40] if isinstance(name, str) and name.strip() else "未命名卡片"
    folder = raw.get("folder")
    return {
        "id": cid,
        "name": name,
        "folder": folder.strip()[:40] if isinstance(folder, str) and folder.strip() else DEFAULT_GROUP_ID,
        "w": _clamp_int(raw.get("w"), 1, COORD_LIMIT, max(1, bw)),
        "h": _clamp_int(raw.get("h"), 1, COORD_LIMIT, max(1, bh)),
        "elements": elements,
    }


UI_LEFT_RANGE = (180, 480)
UI_RIGHT_RANGE = (240, 520)
UI_SPLIT_RANGE = (0.2, 0.8)
UI_DEFAULT = {"left_w": 240, "right_w": 260, "tab": "add", "collapsed": [], "sidebar_split": 0.62,
              "dock_collapsed": False, "dock_folded": []}
DOCK_PANELS = ("layers", "props")


def normalize_ui(raw: Any) -> dict:
    """界面偏好：left_w 180-480、right_w 240-520（越界夹住，非法回落默认），tab 为非空字符串；
    collapsed 是收起的组件库分组 id 列表，sidebar_split 是侧栏上下分隔比例（0.2-0.8）；
    dock_collapsed / dock_folded 是右侧停靠区的收起状态与单独折叠的面板（layers / props，去重）。"""
    src = raw if isinstance(raw, dict) else {}
    tab = src.get("tab")
    col_raw = src.get("collapsed")
    collapsed: list[str] = []
    if isinstance(col_raw, (list, tuple)):
        for g in col_raw:
            if isinstance(g, str) and g.strip() and g.strip()[:60] not in collapsed and len(collapsed) < 200:
                collapsed.append(g.strip()[:60])
    sp = src.get("sidebar_split")
    sp = float(sp) if _is_num(sp) else UI_DEFAULT["sidebar_split"]
    sp = round(max(UI_SPLIT_RANGE[0], min(UI_SPLIT_RANGE[1], sp)), 4)
    fold_raw = src.get("dock_folded")
    folded_seen = {p for p in fold_raw if isinstance(p, str)} if isinstance(fold_raw, (list, tuple)) else set()
    folded = [p for p in DOCK_PANELS if p in folded_seen]
    out = {
        "left_w": _clamp_int(src.get("left_w"), *UI_LEFT_RANGE, UI_DEFAULT["left_w"]),
        "right_w": _clamp_int(src.get("right_w"), *UI_RIGHT_RANGE, UI_DEFAULT["right_w"]),
        "tab": tab.strip()[:20] if isinstance(tab, str) and tab.strip() else UI_DEFAULT["tab"],
        "collapsed": collapsed,
        "sidebar_split": sp,
        "dock_collapsed": src.get("dock_collapsed") is True,
        "dock_folded": folded,
        # 用户是否动过分组展开状态：没动过时内置分组默认收起（normalize 会把缺失的 collapsed 补成 []，不能靠它判断）
        "collapsed_set": src.get("collapsed_set") is True or isinstance(col_raw, (list, tuple)) and "collapsed_set" not in src and bool(col_raw),
    }
    dock_tab = src.get("dock_tab")
    if isinstance(dock_tab, str) and dock_tab.strip():
        out["dock_tab"] = dock_tab.strip()[:20]
    return out


def _migrate_models_follow(elements: list[dict]) -> None:
    """旧配置里模型组件的 metric="share" 是「跟随仪表盘设置」出现之前的默认值：一次性改成 follow，
    这样仪表盘设置里切占比 / 速率时画布跟着变。迁移过的配置带 models_follow=True，之后用户再手选占比不会被改回。"""
    for el in elements:
        pr = el.get("props") if isinstance(el, dict) else None
        if el.get("type") == "component" and isinstance(pr, dict) and pr.get("kind") == "models"                 and pr.get("metric") == "share":
            pr["metric"] = "follow"


def normalize_studio_config(raw: Any) -> dict:
    """永远返回合法的 v4 配置。旧版 / 垃圾数据 → legacy（若非空 dict）+ 默认预设布局。"""
    src = raw if isinstance(raw, dict) else {}
    is_v4 = src.get("version") == STUDIO_VERSION
    legacy: dict | None = None
    if is_v4:
        lg = src.get("legacy")
        if isinstance(lg, dict) and lg:
            legacy = copy.deepcopy(lg)
    elif src:
        legacy = copy.deepcopy(src)

    layouts: dict[str, dict] = {}
    if is_v4 and isinstance(src.get("layouts"), dict):
        for lid, lraw in src["layouts"].items():
            if not isinstance(lid, str) or not lid.strip() or not isinstance(lraw, dict):
                continue
            name = lraw.get("name")
            name = name.strip()[:40] if isinstance(name, str) and name.strip() else "布局"
            layouts[lid.strip()] = {"name": name, "elements": normalize_elements(lraw.get("elements"))}
    if not layouts:
        layouts = {"main": default_layout()}

    active = src.get("active") if is_v4 else None
    if active not in layouts:
        active = next(iter(layouts))

    library: list[dict] = []
    used_cards: set[str] = set()
    if is_v4 and isinstance(src.get("library"), list):
        for c in src["library"]:
            card = normalize_card(c, used_cards)
            if card is not None:
                library.append(card)

    groups = normalize_groups(src.get("library_groups") if is_v4 else None)
    gids = {g["id"] for g in groups}
    for c in library:
        if c["folder"] not in gids:
            c["folder"] = DEFAULT_GROUP_ID

    if is_v4 and src.get("models_follow") is not True:
        for lay in layouts.values():
            _migrate_models_follow(lay["elements"])
        for c in library:
            _migrate_models_follow(c["elements"])

    cfg = {
        "version": STUDIO_VERSION,
        "models_follow": True,
        "refresh_min": _normalize_refresh(src.get("refresh_min")),
        "active": active,
        "push_layout": push_layout_id({"push_layout": src.get("push_layout") if is_v4 else None,
                                       "active": active, "layouts": layouts}),
        "layouts": layouts,
        "library": library,
        "library_groups": groups,
        "ui": normalize_ui(src.get("ui") if is_v4 else None),
    }
    if legacy:
        cfg["legacy"] = legacy
    return cfg


def push_layout_id(cfg: Any) -> str | None:
    """推送到屏幕的布局 id（与工坊里正在编辑哪个布局无关）。
    取 cfg["push_layout"]；缺省 / 失效（布局已删）回落到 cfg["active"]，再不行取第一个布局；没有布局 = None。
    cfg 可以是原始配置也可以是归一化后的，不归一化元素，调用很便宜。"""
    if not isinstance(cfg, dict):
        return None
    layouts = cfg.get("layouts")
    if not isinstance(layouts, dict):
        return None
    for key in ("push_layout", "active"):
        lid = cfg.get(key)
        if isinstance(lid, str) and isinstance(layouts.get(lid), dict):
            return lid
    return next((k for k, v in layouts.items() if isinstance(v, dict)), None)


def push_elements(cfg: Any) -> tuple[list[dict], str | None]:
    """-> (推送布局的元素列表, 布局 id)，元素已归一化；没有布局 -> ([], None)。侧栏 / 渲染共用。"""
    norm = normalize_studio_config(cfg)
    lid = push_layout_id(norm)
    lay = norm["layouts"].get(lid) if lid else None
    return (lay["elements"] if lay else []), lid


def active_elements(cfg: dict) -> list[dict]:
    layouts = cfg.get("layouts") or {}
    lay = layouts.get(cfg.get("active")) or next(iter(layouts.values()), None)
    return lay["elements"] if lay else []
