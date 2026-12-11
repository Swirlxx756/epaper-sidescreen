"""仪表盘整图：用画布布局在电脑上渲染 400x300 整图（固件 >= 1.9.0 的「自动 / 仪表盘 / 画布」页都显示它）。

不 import 界面库，GUI 和后台线程（worker.py）共用：
  layout_elements()   布局来源：dash_layout = None -> 内置经典仪表盘（每次从 studio_presets 取，跟随代码更新）；
                      或用户画布里的某个布局 id（不存在 -> 回落内置）；
  effective_cfg()     数据上下文用的配置：实时的 v2 选项（primary / calendar / models_view / speed_window / heat_* …）、
                      天气设置和画布配置合进 cfg["v2"]，和画布后台推送一直以来的做法一致；
  render_image()      -> Rendered(canvas, payload, crc, elements, layout)，payload 是 32KB 以内的 RLE，可直接 build_frames；
  settings_key()      会改变整图内容的设置的指纹：变了就该立即重渲染（后台线程用它判断「设置变化」）。
"""
from __future__ import annotations

import re

import copy
import json
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any

log = logging.getLogger("epaper_host.dash_image")

BUILTIN_LABEL = "内置经典仪表盘"
LIVE_OPT_KEYS = ("primary", "calendar", "models_view", "speed_window", "heat_rows", "heat_weeks", "quota_providers")


IMAGE_MODE_FW = (1, 9, 0)    # 固件 >= 1.9.0：线上有 "auto_img" 页，仪表盘由电脑渲染成整图推送
IMAGE_MODE_FW_STR = "1.9.0"


def parse_fw(ver) -> tuple[int, ...] | None:
    """'1.9.0' / 'v1.9.0-rc1' -> (1, 9, 0)；空 / 解析不了 -> None。"""
    if not ver:
        return None
    parts = []
    for seg in str(ver).strip().lstrip("vV").split(".")[:3]:
        digits = re.match(r"\d*", seg).group()      # 只取开头的数字："0-rc1" -> 0
        if not digits:
            break
        parts.append(int(digits))
    return tuple(parts) if parts else None


def fw_supports_image_mode(ver) -> bool:
    """固件版本已知且 >= 1.9.0（版本未知按旧固件处理）。"""
    cur = parse_fw(ver)
    return cur is not None and cur >= IMAGE_MODE_FW


def image_source(page: str, fw_version=None) -> str | None:
    """当前页需要上位机后台推整图时，整图的来源："studio"（画布推送布局）/ "dash"（仪表盘整图）；不需要 = None。
    画布页任何固件都推画布图；自动 / 仪表盘只有固件 >= 1.9.0 才由电脑渲染（旧固件让固件自己画）。"""
    if page == "studio":
        return "studio"
    if page in ("auto", "dash") and fw_supports_image_mode(fw_version):
        return "dash"
    return None


def wire_page(page: str, fw_version=None) -> str:
    """界面上的页 -> 线上 page 值。固件 >= 1.9.0：自动 / 画布 = auto_img（在线显示整图，离线按设置切天气），
    仪表盘 = todo（强制图片页，不切天气）；旧固件：画布 = todo，自动 / 仪表盘让固件自己画。"""
    if fw_supports_image_mode(fw_version):
        return {"auto": "auto_img", "studio": "auto_img", "dash": "todo"}.get(page, page)
    return "todo" if page == "studio" else page


class RenderUnavailable(RuntimeError):
    """渲染不出可信的整图（例如内置经典仪表盘需要固件预览渲染器 epaper_render.exe 而它不在）：不要推送。"""


@dataclass
class Rendered:
    canvas: Any            # studio_canvas.DualPlaneCanvas
    payload: bytes
    crc: int
    elements: list
    layout: str | None     # 实际用到的布局 id；None = 内置经典仪表盘


def clean_layout_id(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def layout_choices(studio_cfg) -> list[tuple[str, str]]:
    """用户画布里的布局 [(id, 名字)]（下拉框用）；studio_cfg 没有 / 不合法 = []。"""
    layouts = studio_cfg.get("layouts") if isinstance(studio_cfg, dict) else None
    out: list[tuple[str, str]] = []
    if isinstance(layouts, dict):
        for lid, lay in layouts.items():
            if isinstance(lid, str) and isinstance(lay, dict):
                name = lay.get("name")
                out.append((lid, name.strip() if isinstance(name, str) and name.strip() else lid))
    return out


def layout_elements(studio_cfg, layout_id) -> tuple[list, str | None]:
    """-> (元素列表, 实际用到的布局 id)。layout_id 为空或在 studio_cfg 里找不到 -> 内置经典仪表盘（id = None）。"""
    lid = clean_layout_id(layout_id)
    layouts = studio_cfg.get("layouts") if isinstance(studio_cfg, dict) else None
    if lid is not None and isinstance(layouts, dict) and isinstance(layouts.get(lid), dict):
        import studio_model
        norm = studio_model.normalize_studio_config(studio_cfg)
        lay = norm["layouts"].get(lid)
        if lay is not None:
            return lay["elements"], lid
    import studio_presets
    return copy.deepcopy(studio_presets.PRESETS["classic"]["elements"]), None


def effective_cfg(cfg: dict, live_opts: dict | None, wx_opts: dict | None, studio_cfg: dict | None) -> dict:
    """数据上下文用的配置：cfg["v2"] 之上叠实时选项 / 天气设置 / 画布配置（live_opts 里 None 的项不覆盖）。"""
    base_v2 = cfg.get("v2") if isinstance(cfg.get("v2"), dict) else {}
    eff_v2 = {**base_v2, **{k: v for k, v in (live_opts or {}).items() if v is not None or k == "quota_providers"}}
    if wx_opts is not None:
        eff_v2["weather"] = wx_opts
    if studio_cfg is not None:
        eff_v2["studio"] = studio_cfg
    return {**cfg, "v2": eff_v2}


def settings_key(source: str, studio_cfg, dash_layout, live_opts: dict | None) -> str:
    """会改变整图内容的设置的指纹（不含数据本身）：来源 + 实时仪表盘选项 + 用到的布局内容。"""
    live = live_opts or {}
    parts: dict[str, Any] = {"source": source, **{k: live.get(k) for k in LIVE_OPT_KEYS}}
    if source == "studio":
        # 只看推送布局的内容：工坊里改别的画布不该触发重推
        import studio_model
        lid = studio_model.push_layout_id(studio_cfg)
        layouts = studio_cfg.get("layouts") if isinstance(studio_cfg, dict) else None
        parts["layout"] = lid
        parts["layout_body"] = layouts.get(lid) if isinstance(layouts, dict) and lid else None
    else:
        lid = clean_layout_id(dash_layout)
        parts["layout"] = lid
        if lid is not None:
            lay = studio_cfg.get("layouts", {}).get(lid) if isinstance(studio_cfg, dict) and isinstance(
                studio_cfg.get("layouts"), dict) else None
            parts["layout_body"] = lay
    return json.dumps(parts, sort_keys=True, ensure_ascii=False, default=str)


def render_image(cfg: dict, source: str, *, last_msgs: dict | None = None, now: datetime | None = None,
                 live_opts: dict | None = None, wx_opts: dict | None = None, studio_cfg: dict | None = None,
                 dash_layout=None, allow_network_weather: bool = False) -> Rendered:
    """渲染整图。source = "studio"（画布的推送布局 v2.studio.push_layout）或 "dash"（dash_layout 指定的布局，None = 内置经典）。
    渲染失败 / 压缩后超过 32KB 抛异常（ValueError）；内置经典但渲染器不在抛 RenderUnavailable。"""
    import studio_canvas
    import studio_model
    import studio_render
    if source == "studio":
        elements, layout = studio_model.push_elements(studio_cfg)      # 推送布局，与工坊正在编辑的无关
    else:
        elements, layout = layout_elements(studio_cfg, dash_layout)
        if any(isinstance(e, dict) and e.get("type") == "classic" for e in elements):
            import firmware_render
            if firmware_render.find_renderer() is None:
                raise RenderUnavailable("epaper_render.exe 不在，内置经典仪表盘画不出来")
    eff = effective_cfg(cfg, live_opts, wx_opts, studio_cfg)
    ctx = studio_canvas.build_studio_data_context(
        eff, last_msgs or None, allow_network_weather=allow_network_weather, now=now)
    canvas = studio_render.render_layout(elements, ctx)
    payload, crc = studio_canvas.pack_canvas(canvas, max_compressed=studio_canvas.MAX_COMPRESSED)
    return Rendered(canvas, payload, crc, elements, layout)
