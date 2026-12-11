"""Token Monitor 的品牌配色（provider / client / model），纯数据 + 纯函数。

移植自 Token Monitor（下称 TM）的 vendor presentation 表与渲染规则，不依赖
Tk；之后 epaper-sidescreen-next 可以直接复用。

来源（TM 源码根 = tm_asar/src）：
- ``shared/vendorPresentation.js:35-115``  VENDOR_PRESENTATION：品牌色、widgetColor、widgetInk
- ``shared/vendorPresentation.js:119-121`` CLIENT_PRESENTATION：客户端专用色（Gemini CLI）
- ``shared/vendorPresentation.js:123-124`` DEFAULT_VENDOR_COLOR：未知项兜底 #6ab4f0
- ``shared/vendorPresentation.js:166-185`` widgetVendorPalette：深色界面用 widgetColor / widgetInk
- ``electron/renderer/themePresets.js:51,57`` 浅 / 深主题的正文墨色（widgetInk 用）
- ``electron/renderer/dashboard/dashboard.js:780-788`` displayColor：过暗的品牌色向浅灰提升
- ``electron/renderer/dashboard/dashboard.js:790-792`` colorFor：客户端色 + 未知项兜底
- ``electron/renderer/dashboard/dashboard.js:1805,1885`` 额度厂商色 = clientColors[providerId]
- ``electron/renderer/usageCharts.js:446`` fallbackModelColors：未知模型的 6 色哈希表
- ``electron/renderer/usageCharts.js:448-483`` modelVendorFor：模型名 -> 厂商标识
- ``electron/renderer/usageCharts.js:485-492`` modelColor：厂商色，未知模型按名字哈希
- ``electron/renderer/usageCharts.js:146-150`` 图表堆叠顺序：周期总量降序、同值按名字升序

浅色取值：TM dashboard 的 ``displayColor(color)``（低亮度色向 205 灰提升）。
深色取值：TM macOS widget 的调色板（widgetColor 优先；widgetInk 用主题正文墨色）。
两套值都过一遍 displayColor，保证在纸色 / 深色底上都看得见。
"""
from __future__ import annotations

import math
import re
from collections.abc import Mapping

import model_alias

# ---------------------------------------------------------------- 数据

# shared/vendorPresentation.js:35-115（按 TM 的展示顺序；只保留配色字段）
VENDOR_PRESENTATION: dict[str, dict] = {
    "claude": {"color": "#cc7c5e"},
    "codex": {"color": "#49a3b0"},
    "opencode": {"color": "#000000", "widgetInk": True},
    "hermes": {"color": "#d4af37"},
    "openclaw": {"color": "#ff4d4d"},
    "cursor": {"color": "#000000", "widgetInk": True},
    "antigravity": {"color": "#4285f4"},
    "gemini": {"color": "#4285f4"},
    "cline": {"color": "#9D4EDD", "widgetColor": "#53616D"},
    "amp": {"color": "#F34E3F"},
    "droid": {"color": "#000000", "widgetInk": True},
    "kimi": {"color": "#16191e", "widgetInk": True},
    "qwen": {"color": "#615ced", "widgetColor": "#7771F4"},
    "grok": {"color": "#000000", "widgetInk": True},
    "copilot": {"color": "#000000", "widgetInk": True},
    "pi": {"color": "#000000", "widgetInk": True},
    "omp": {"color": "#ED4ABF"},
    "senpi": {"color": "#00D4FF"},
    "goose": {"color": "#FFFFFF"},
    "zed": {"color": "#4173e7", "widgetColor": "#5C8BFF"},
    "kilo": {"color": "#F8F676"},
    "commandcode": {"color": "#8C4EDD", "widgetColor": "#9D66E7"},
    "mimo": {"color": "#000000", "widgetInk": True},
    "muse": {"color": "#0866FF"},
    "zcode": {"color": "#000000", "widgetInk": True},
    "kiro": {"color": "#9046FF", "widgetColor": "#A66AFF"},
    "codebuddy": {"color": "#6C4DFF", "widgetColor": "#8064FF"},
    "workbuddy": {"color": "#0DC8A5"},
    "proma": {"color": "#000000", "widgetInk": True},
    "catpaw": {"color": "#00FFA2"},
    "qoder": {"color": "#2ADB5C"},
    "qodercn": {"color": "#2ADB5C"},
    "reasonix": {"color": "#4d6bfe"},
    "dsh": {"color": "#4d6bfe"},
    "cherrystudio": {"color": "#EA5E5D"},
    "lmstudio": {"color": "#6C5CE7", "widgetColor": "#8074E8"},
    "unsloth": {"color": "#40B85A"},
    "devin": {"color": "#000000", "widgetInk": True},
    "fx": {"color": "#000000", "widgetInk": True},
    "mcode": {"color": "#f23f5d"},
    "mistral": {"color": "#fa520f"},
    "prime-agent": {"color": "#000000", "widgetInk": True},
    "jcode": {"color": "#000000", "widgetInk": True},
    "junie": {"color": "#47E054"},
    "opencodereview": {"color": "#2BDE5E"},
    # 非客户端：模型厂商与额度厂商（同一色表，见 vendorPresentation.js:81-111）
    "openrouter": {"color": "#6566F1"},
    "deepseek": {"color": "#4d6bfe"},
    "ernie": {"color": "#167ADF"},
    "xai": {"color": "#000000", "widgetInk": True},
    "meta": {"color": "#1d65c1", "widgetColor": "#4385DB"},
    "moonshot": {"color": "#16191e", "widgetInk": True},
    "zai": {"color": "#000000", "widgetInk": True},
    "zaiteam": {"color": "#000000", "widgetInk": True},
    "cohere": {"color": "#39594d", "widgetColor": "#66937D"},
    "xiaomi": {"color": "#000000", "widgetInk": True},
    "minimax": {"color": "#f23f5d"},
    "doubao": {"color": "#1E37FC", "widgetColor": "#5064FF"},
    "hunyuan": {"color": "#0053E0", "widgetColor": "#277DE3"},
    "volcengine": {"color": "#006EFF", "widgetColor": "#2A88FF"},
    "ollama": {"color": "#888888", "widgetInk": True},
    "trae": {"color": "#32F08C"},
    "alibaba": {"color": "#615CED", "widgetColor": "#7771F4"},
    "stepfun": {"color": "#000000", "widgetInk": True},
    "nvidia": {"color": "#74B71B"},
    "thinkingmachines": {"color": "#000000", "widgetInk": True},
    "typesafe": {"color": "#000000", "widgetInk": True},
    "notion": {"color": "#FFFFFF"},
    "manus": {"color": "#FFFFFF"},
    "hark": {"color": "#1C1C1C", "widgetInk": True},
    "opendesign": {"color": "#FFFFFF"},
    "thirdparty": {"color": "#8090A6"},
}

# shared/vendorPresentation.js:119-121：客户端与同名模型厂商可以不同色。
CLIENT_PRESENTATION: dict[str, dict] = {
    "gemini": {"color": "#1E1E2E", "widgetInk": True, "fullColor": True},
}

# shared/vendorPresentation.js:124
DEFAULT_VENDOR_COLOR = "#6ab4f0"

# 上表每一项在 shared/vendorPresentation.js 的行号（id -> 行），便于对照原表。
VENDOR_SOURCE_LINES: dict[str, int] = {
    "claude": 36, "codex": 37, "opencode": 38, "hermes": 39, "openclaw": 40,
    "cursor": 41, "antigravity": 42, "gemini": 43, "cline": 44, "amp": 45,
    "droid": 46, "kimi": 47, "qwen": 48, "grok": 49, "copilot": 50,
    "pi": 51, "omp": 52, "senpi": 53, "goose": 54, "zed": 55,
    "kilo": 56, "commandcode": 57, "mimo": 58, "muse": 59, "zcode": 60,
    "kiro": 61, "codebuddy": 62, "workbuddy": 63, "proma": 64, "catpaw": 65,
    "qoder": 66, "qodercn": 67, "reasonix": 68, "dsh": 69, "cherrystudio": 70,
    "lmstudio": 71, "unsloth": 72, "devin": 73, "fx": 74, "mcode": 75,
    "mistral": 76, "prime-agent": 77, "jcode": 78, "junie": 79, "opencodereview": 80,
    "openrouter": 83, "deepseek": 84, "ernie": 85, "xai": 86, "meta": 87,
    "moonshot": 88, "zai": 89, "zaiteam": 90, "cohere": 91, "xiaomi": 92,
    "minimax": 93, "doubao": 94, "hunyuan": 95, "volcengine": 96, "ollama": 97,
    "trae": 98, "alibaba": 99, "stepfun": 100, "nvidia": 101,
    "thinkingmachines": 102, "typesafe": 103, "notion": 104, "manus": 105,
    "hark": 106, "opendesign": 107, "thirdparty": 108,
    "factory": 112, "newapi": 113, "sub2api": 114,
}

# electron/renderer/themePresets.js:51,57：widgetInk 在浅 / 深主题下用的正文墨色。
INK_LIGHT = "#1f1e1c"
INK_DARK = "#ecebe8"

# electron/renderer/usageCharts.js:446
FALLBACK_MODEL_COLORS: tuple[str, ...] = (
    "#6ab4f0", "#5fbf8a", "#a57df0", "#d97bc4", "#f0d66a", "#f06a7b",
)

# 宿主数据里偶尔出现的旧 id（detail_data 的 client 归一化之外的兜底）。
_ID_ALIASES = {
    "antigravity-cli": "antigravity",
    "gemini-cli": "gemini",
    "anthropic": "claude",
    "openai": "codex",
    "google": "gemini",
    "glm": "zai",
    "z.ai": "zai",
    "zhipu": "zai",
    "grok-build": "grok",
}

_HEX6 = re.compile(r"^#([0-9a-fA-F]{6})$")

# ---------------------------------------------------------------- 颜色规则


def display_color(color: str) -> str:
    """TM dashboard.js:780-788 的 displayColor。

    TM 会返回 ``rgb(r, g, b)``；Tk / 测试都用 ``#rrggbb``，这里输出等价的十六进制。
    亮度 >= 42 时原样返回；更暗的颜色按 0.62 向 205 灰提升（Math.round 语义）。
    """
    text = str(color or "")
    match = _HEX6.match(text)
    if not match:
        return text or DEFAULT_VENDOR_COLOR
    digits = match.group(1)
    r, g, b = int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    if 0.2126 * r + 0.7152 * g + 0.0722 * b >= 42:
        return text
    lift = lambda c: math.floor(c + (205 - c) * 0.62 + 0.5)
    return "#%02x%02x%02x" % (lift(r), lift(g), lift(b))


def _normalize_id(value: object) -> str:
    key = str(value or "").strip().lower()
    return _ID_ALIASES.get(key, key)


def _vendor_color(vendor_id: str, dark: bool, *, client: bool) -> str:
    entry = VENDOR_PRESENTATION.get(vendor_id)
    presentation = CLIENT_PRESENTATION.get(vendor_id) if client else None
    base = (presentation or {}).get("color") or (entry or {}).get("color") or (entry or {}).get("widgetColor")
    if not base:
        # TM vendorColors() 只收有颜色的条目（vendorPresentation.js:130）：
        # factory / newapi / sub2api 这类无颜色的 mark 走 default。
        return DEFAULT_VENDOR_COLOR
    if dark:
        # shared/vendorPresentation.js:166-185：深色 surface 用 widgetColor；
        # widgetInk 表示这块色太深，改用主题正文墨色（themePresets.js:57）。
        if presentation and presentation.get("widgetInk"):
            return INK_DARK
        if entry and entry.get("widgetInk"):
            return INK_DARK
        return display_color((entry or {}).get("widgetColor") or base)
    return display_color(base)


def client_color(client_id: str, dark: bool = False) -> str:
    """工具（client）色：TM charts.clientColors（dashboard.js:790-792）。"""
    return _vendor_color(_normalize_id(client_id), bool(dark), client=True)


def provider_color(provider_id: str, dark: bool = False) -> str:
    """额度厂商色：TM 用 charts.clientColors[acc.providerId]（dashboard.js:1805,1885）。
    factory 借 droid 的工具色（app.js:138-143）。"""
    key = _normalize_id(provider_id)
    if key == "factory":
        return _vendor_color("droid", bool(dark), client=True)
    return _vendor_color(key, bool(dark), client=True)


# ---------------------------------------------------------------- 模型


# electron/renderer/usageCharts.js:448-483，顺序与正则逐条照搬（先到先得）。
_MODEL_VENDOR_RULES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^(cursor-)?auto$"), "cursor"),
    (re.compile(r"(?:^\s*|/)ernie(?:[-_.:\s][^/]*)?$"), "ernie"),
    (re.compile(r"claude|anthropic|sonnet|opus|haiku"), "claude"),
    (re.compile(r"gpt|openai|codex|^o[134](?:-|$)|o[134]-(mini|pro|preview)|chatgpt"), "codex"),
    (re.compile(r"gemini|gemma|google"), "gemini"),
    (re.compile(r"grok|xai"), "xai"),
    (re.compile(r"deepseek"), "deepseek"),
    (re.compile(r"nemotron|nvidia"), "nvidia"),
    (re.compile(r"llama|meta|(?:^|[^a-z0-9])muse-(?:spark|wonder|glimmer|image|voice)(?:-|$)"), "meta"),
    (re.compile(r"mistral|mixtral|codestral"), "mistral"),
    (re.compile(r"qwen|qwq|qvq|qmodel"), "qwen"),
    (re.compile(r"kimi|moonshot|k2d6-agent|k3-agent|(?:^|[^a-z0-9])k[23](?:[^a-z0-9]|$)"), "kimi"),
    (re.compile(r"chatglm|\bglm-|\bzai\b|z\.ai|zhipu"), "zai"),
    (re.compile(r"cohere|command-r"), "cohere"),
    (re.compile(r"mimo|xiaomi"), "xiaomi"),
    (re.compile(r"minimax|\babab"), "minimax"),
    (re.compile(r"doubao|\bseed(?:-|$)"), "doubao"),
    (re.compile(r"stepfun|step-"), "stepfun"),
    (re.compile(r"hy\d|hunyuan"), "hunyuan"),
    (re.compile(r"^swe[-_]|devin|cognition"), "devin"),
    (re.compile(r"inkling|thinking[ -]?machines"), "thinkingmachines"),
    (re.compile(r"^big-pickle$"), "opencode"),
)


def model_vendor_for(name: str) -> str | None:
    """TM modelVendorFor：模型名 -> 厂商标识；认不出返回 None。"""
    text = str(name or "").lower()
    for pattern, vendor in _MODEL_VENDOR_RULES:
        if pattern.search(text):
            return vendor
    return None


def _name_hash(name: str) -> int:
    """TM modelColor 的 32 位有符号哈希（``| 0`` 溢出语义）。"""
    value = 0
    for char in name:
        value = (value * 31 + ord(char)) & 0xFFFFFFFF
    return value - 0x100000000 if value & 0x80000000 else value


def model_color(name: str, dark: bool = False) -> str:
    """模型色：先按 model_alias 合并，再走厂商色，未知模型按名字哈希。"""
    canonical = model_alias.canonical_model(str(name or ""))
    vendor = model_vendor_for(canonical)
    if vendor is not None and vendor in VENDOR_PRESENTATION:
        return _vendor_color(vendor, bool(dark), client=False)
    return display_color(FALLBACK_MODEL_COLORS[abs(_name_hash(canonical)) % len(FALLBACK_MODEL_COLORS)])


def series_order(totals: Mapping[str, float]) -> list[str]:
    """TM dailyBarsChart 的堆叠顺序：周期总量降序、同值按名字升序。"""
    return sorted(totals, key=lambda key: (-float(totals[key]), key))
