"""画布工坊 V5 无界面编辑控制器 EditorController（不导入界面库）。"""
from __future__ import annotations

import copy
import importlib
from typing import Any

import studio_data
from coerce import round_half_up as _rint
import studio_model as sm
from studio_model import CANVAS_H, CANVAS_W

MAX_UNDO = 100
SNAP_THRESHOLD = 4
HANDLES = ("nw", "n", "ne", "e", "se", "s", "sw", "w")


class EditorController:
    def __init__(self, studio_cfg: dict | None = None, *, app_cfg: dict | None = None,
                 last_msgs: dict | None = None) -> None:
        self.version = 0
        self.selection: list[str] = []
        self.snap_enabled = True
        self.grid_step = 2
        self.handle_tol = 5
        self.drag_guides: list[tuple[str, int]] = []
        self.marquee: tuple[int, int, int, int] | None = None
        self._app_cfg = app_cfg if isinstance(app_cfg, dict) else {}
        self._last_msgs = last_msgs if isinstance(last_msgs, dict) else {}
        self._ctx: dict | None = None
        self._clipboard: list[dict] = []
        self._paste_n = 0
        self._drag: dict | None = None
        self._builtin_cache: list[dict] | None = None
        self._derived: tuple[list[dict], dict[str, dict]] | None = None
        self._isolated: str | None = None
        self._sample = False
        self._ctx_gen = 0
        self._render_cache = None
        self._last_full: dict | None = None
        self._preview_cache: dict = {}
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._last_key: str | None = None
        self.load_config(studio_cfg)

    # ------------------------------------------------------------------ 配置
    def load_config(self, cfg: dict | None) -> None:
        n = sm.normalize_studio_config(cfg)
        self._legacy = n.pop("legacy", None)
        self._refresh_min = n["refresh_min"]
        self._layouts = n["layouts"]
        self._library = n["library"]
        self._groups = n["library_groups"]
        self._active = n["active"]
        self._push_layout = n["push_layout"]
        self._ui = n["ui"]
        if not self._ui.get("collapsed_set"):
            # 从没存过展开状态：内置分组（预设 / 组件类型 / 示例）默认收起，只展开用户分组
            try:
                self._ui["collapsed"] = [g["id"] for g in self.library_groups() if g.get("builtin")]
            except Exception:  # noqa: BLE001
                pass
        self._isolated = None
        self._last_full = None
        self._comp: dict | None = None
        self._comp_els: list[dict] = []
        self._comp_saved: dict | None = None
        self.selection = []
        self._undo.clear()
        self._redo.clear()
        self._last_key = None
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        self.version += 1

    def to_config(self) -> dict:
        cfg = {
            "version": sm.STUDIO_VERSION,
            "refresh_min": self._refresh_min,
            "active": self._active,
            "push_layout": self._push_layout,
            "layouts": copy.deepcopy(self._layouts),
            "library": copy.deepcopy(self._library),
            "library_groups": copy.deepcopy(self._groups),
            "ui": copy.deepcopy(self._ui),
        }
        if self._legacy:
            cfg["legacy"] = copy.deepcopy(self._legacy)
        return cfg

    # ------------------------------------------------------------------ 撤销基础
    def _snapshot(self) -> dict:
        return {"layouts": copy.deepcopy(self._layouts), "library": copy.deepcopy(self._library),
                "groups": copy.deepcopy(self._groups), "active": self._active, "push": self._push_layout, "selection": list(self.selection),
                "comp": (copy.deepcopy(self._comp), copy.deepcopy(self._comp_els)) if self._comp else None}

    def _restore(self, snap: dict) -> None:
        self._layouts = copy.deepcopy(snap["layouts"])
        self._library = copy.deepcopy(snap["library"])
        self._groups = copy.deepcopy(snap["groups"])
        self._active = snap["active"]
        self._push_layout = snap.get("push") if snap.get("push") in self._layouts else self._active
        if snap.get("comp") is not None and self._comp is not None:
            self._comp = copy.deepcopy(snap["comp"][0])
            self._comp_els = copy.deepcopy(snap["comp"][1])
        self.selection = [i for i in snap["selection"] if i in {e["id"] for e in self._els()}]

    def _push_undo(self, snap: dict, key: str | None = None) -> None:
        if key is not None and key == self._last_key:
            return
        self._undo.append(snap)
        if len(self._undo) > MAX_UNDO:
            del self._undo[0:len(self._undo) - MAX_UNDO]
        self._redo.clear()
        self._last_key = key

    def _mutate(self, fn, key: str | None = None) -> Any:
        """执行 fn()；fn 返回真值（或非 None/False 的结果）表示有改动，则记撤销并 version+1。"""
        snap = self._snapshot()
        res = fn()
        if res:
            self._push_undo(snap, key)
            self.version += 1
        return res

    def undo(self) -> bool:
        if not self._undo:
            return False
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        self._last_key = None
        self.version += 1
        return True

    def redo(self) -> bool:
        if not self._redo:
            return False
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        self._last_key = None
        self.version += 1
        return True

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    # ------------------------------------------------------------------ 布局
    def _els(self) -> list[dict]:
        if self._comp is not None:
            return self._comp_els
        return self._layouts[self._active]["elements"]

    def _set_els(self, els: list[dict]) -> None:
        if self._comp is not None:
            self._comp_els = els
        else:
            self._layouts[self._active]["elements"] = els

    @property
    def canvas_size(self) -> tuple[int, int]:
        if self._comp is not None:
            return self._comp["w"], self._comp["h"]
        return CANVAS_W, CANVAS_H

    @property
    def active_layout_id(self) -> str:
        return self._active

    def layout_choices(self) -> list[tuple[str, str]]:
        return [(k, v["name"]) for k, v in self._layouts.items()]

    def set_active_layout(self, lid: str) -> bool:
        if lid not in self._layouts or lid == self._active or self._comp is not None:
            return False
        self._active = lid
        self.selection = []
        self._isolated = None
        self._last_key = None
        self.version += 1
        return True

    def new_layout(self, name: str, preset_id: str | None = None) -> str:
        """新建布局（不自动切换）。preset_id 为 None 时是空白布局。"""
        def run():
            lid = sm.new_id("layout", set(self._layouts))
            if preset_id is None:
                elements = []
            else:
                import studio_presets
                p = studio_presets.PRESETS.get(preset_id)
                elements = sm.instantiate_elements(p["elements"]) if p else []
            self._layouts[lid] = {"name": self._clean_name(name, "新布局"), "elements": elements}
            out.append(lid)
            return True
        out: list[str] = []
        self._mutate(run)
        return out[0]

    @staticmethod
    def _clean_name(name: Any, default: str) -> str:
        return name.strip()[:40] if isinstance(name, str) and name.strip() else default

    def rename_layout(self, lid: str, name: str) -> bool:
        if lid not in self._layouts:
            return False
        new = self._clean_name(name, self._layouts[lid]["name"])

        def run():
            if self._layouts[lid]["name"] == new:
                return False
            self._layouts[lid]["name"] = new
            return True
        return bool(self._mutate(run))

    def delete_layout(self, lid: str) -> bool:
        if lid not in self._layouts or len(self._layouts) <= 1:
            return False

        def run():
            del self._layouts[lid]
            if self._push_layout == lid:
                self._push_layout = next(iter(self._layouts))      # 推送中的布局被删：回落到剩下的第一个
            if self._active == lid:
                self._active = next(iter(self._layouts))
                self.selection = []
                self._isolated = None
            return True
        return bool(self._mutate(run))

    def duplicate_layout(self, lid: str) -> str | None:
        if lid not in self._layouts:
            return None
        out: list[str] = []

        def run():
            nid = sm.new_id("layout", set(self._layouts))
            lay = copy.deepcopy(self._layouts[lid])
            lay["name"] = (lay["name"] + " 副本")[:40]
            self._layouts[nid] = lay
            out.append(nid)
            return True
        self._mutate(run)
        return out[0]

    def preset_choices(self) -> list[tuple[str, str]]:
        import studio_presets
        return [(k, v.get("name", k)) for k, v in studio_presets.PRESETS.items()]

    def apply_preset(self, preset_id: str) -> bool:
        import studio_presets
        p = studio_presets.PRESETS.get(preset_id)
        if p is None or self._comp is not None:
            return False

        def run():
            self._layouts[self._active]["elements"] = sm.instantiate_elements(p.get("elements", []))
            self.selection = []
            self._isolated = None
            return True
        return bool(self._mutate(run))

    # ------------------------------------------------------------------ 元素访问
    def elements(self) -> list[dict]:
        return copy.deepcopy(self._els())

    def _find(self, eid: str) -> dict | None:
        for e in self._els():
            if e["id"] == eid:
                return e
        return None

    def get(self, eid: str) -> dict | None:
        e = self._find(eid)
        return copy.deepcopy(e) if e else None

    def _used(self) -> set[str]:
        used = set()
        for e in self._els():
            used.add(e["id"])
            if e["group"]:
                used.add(e["group"])
        return used

    def _select_ids(self, ids) -> list[str]:
        """选择扩展到整组，并按 z 序返回。隔离编辑时只在组内、且按单个元素选（不扩成整组）。"""
        ids = set(ids)
        iso = self._iso_ids()
        if iso is not None:
            return [e["id"] for e in self._els() if e["id"] in ids and e["id"] in iso]
        groups = {e["group"] for e in self._els() if e["id"] in ids and e["group"]}
        return [e["id"] for e in self._els() if e["id"] in ids or (e["group"] and e["group"] in groups)]

    def _sel_elements(self) -> list[dict]:
        s = set(self.selection)
        return [e for e in self._els() if e["id"] in s]

    # ------------------------------------------------------------------ 增删改
    def add_element(self, type: str, x=None, y=None, w=None, h=None, props=None) -> dict:
        if type not in dict(sm.ELEMENT_TYPES):
            raise ValueError(f"unknown element type: {type}")
        base_props = sm.default_props(type)
        if props:
            base_props.update(props)
        return self._add(type, x, y, w, h, base_props)

    def _add(self, type_: str, x, y, w, h, props: dict) -> dict:
        dw, dh = sm.default_size(type_)
        w = dw if w is None else w
        h = dh if h is None else h
        fs = sm.fixed_size(type_, props)
        if fs is not None:
            w, h = fs
        cw, ch = self.canvas_size
        x = (cw - w) // 2 if x is None else x
        y = (ch - h) // 2 if y is None else y
        out: list[dict] = []

        def run():
            used = self._used()
            e = sm.normalize_element(
                {"id": sm.new_id("e", used), "type": type_, "x": x, "y": y, "w": w, "h": h, "props": props},
                set(),
            )
            self._els().append(e)
            self.selection = [e["id"]]
            out.append(e)
            return True
        self._mutate(run)
        return copy.deepcopy(out[0])

    def insert_card(self, card_id: str, x=None, y=None) -> list[str]:
        card = self._card(card_id)
        if card is None:
            return []
        cw, ch = self.canvas_size
        x = (cw - card["w"]) // 2 if x is None else int(x)
        y = (ch - card["h"]) // 2 if y is None else int(y)
        x = max(0, min(x, cw - card["w"]))      # 卡片左上角夹到画布内（卡片比画布大时贴左上）
        y = max(0, min(y, ch - card["h"]))
        out: list[str] = []

        def run():
            used = self._used()
            gid = sm.new_id("g", used) if len(card["elements"]) > 1 else None
            new = sm.instantiate_elements(card["elements"], x, y, used, group=gid)
            if not new:
                return False
            self._els().extend(new)
            self.selection = [e["id"] for e in new]
            out.extend(self.selection)
            return True
        self._mutate(run)
        return out

    def delete_selected(self) -> int:
        n = len(self.selection)
        if not n:
            return 0

        def run():
            s = set(self.selection)
            self._set_els([e for e in self._els() if e["id"] not in s])
            self.selection = []
            return True
        self._mutate(run)
        return n

    def _clone(self, elements: list[dict], dx: int, dy: int) -> list[dict]:
        return sm.instantiate_elements(elements, dx, dy, self._used())

    def duplicate_selected(self) -> list[str]:
        sel = copy.deepcopy(self._sel_elements())
        if not sel:
            return []
        out: list[str] = []

        def run():
            new = self._clone(sel, 8, 8)
            self._els().extend(new)
            self.selection = [e["id"] for e in new]
            out.extend(self.selection)
            return True
        self._mutate(run)
        return out

    def copy_selected(self) -> bool:
        sel = self._sel_elements()
        if not sel:
            return False
        self._clipboard = copy.deepcopy(sel)
        self._paste_n = 0
        return True

    def paste(self) -> list[str]:
        if not self._clipboard:
            return []
        self._paste_n += 1
        off = 8 * self._paste_n
        out: list[str] = []

        def run():
            new = self._clone(self._clipboard, off, off)
            self._els().extend(new)
            self.selection = [e["id"] for e in new]
            out.extend(self.selection)
            return True
        self._mutate(run)
        return out

    def update_props(self, eid: str, updates: dict, *, coalesce_key: str | None = None) -> bool:
        e = self._find(eid)
        if e is None or not isinstance(updates, dict):
            return False
        schema_keys = self._schema_keys(e)
        filtered = {k: v for k, v in updates.items() if schema_keys is None or k in schema_keys}
        if not filtered:
            return False
        merged = sm.normalize_props(e["type"], {**e["props"], **filtered})
        if merged == e["props"]:
            return False
        key = f"{coalesce_key}:{eid}" if coalesce_key else None

        def run():
            e["props"] = merged
            fs = sm.fixed_size(e["type"], merged)
            if fs is not None:
                e["w"], e["h"] = fs
            return True
        return bool(self._mutate(run, key))

    def _schema_keys(self, e: dict) -> set[str] | None:
        if e["type"] == "component":
            return None
        keys: set[str] = set()
        for item in sm.PROP_SCHEMA[e["type"]]:
            if item["kind"] == "dither":
                keys.update(item["keys"])
            else:
                keys.add(item["key"])
        return keys

    def set_geometry(self, eid: str, x=None, y=None, w=None, h=None, *,
                     coalesce_key: str | None = None) -> bool:
        e = self._find(eid)
        if e is None or e["locked"]:
            return False
        mw, mh = sm.min_size(e["type"], e["props"])
        if sm.fixed_size(e["type"], e["props"]) is not None:
            w = h = None
        new = {
            "x": e["x"] if x is None else max(-sm.COORD_LIMIT, min(sm.COORD_LIMIT, int(x))),
            "y": e["y"] if y is None else max(-sm.COORD_LIMIT, min(sm.COORD_LIMIT, int(y))),
            "w": e["w"] if w is None else max(mw, min(sm.COORD_LIMIT, int(w))),
            "h": e["h"] if h is None else max(mh, min(sm.COORD_LIMIT, int(h))),
        }
        if all(e[k] == v for k, v in new.items()):
            return False
        key = f"{coalesce_key}:{eid}" if coalesce_key else None

        def run():
            e.update(new)
            return True
        return bool(self._mutate(run, key))

    def set_meta(self, eid: str, name=None, hidden=None, locked=None) -> bool:
        e = self._find(eid)
        if e is None:
            return False
        new = {}
        if name is not None:
            new["name"] = str(name)[:40]
        if hidden is not None:
            new["hidden"] = bool(hidden)
        if locked is not None:
            new["locked"] = bool(locked)
        if all(e[k] == v for k, v in new.items()):
            return False

        def run():
            e.update(new)
            return True
        return bool(self._mutate(run))

    # ------------------------------------------------------------------ 选择
    # ------------------------------------------------------------------ 隔离编辑（就地编辑组）
    @property
    def isolated_group(self) -> str | None:
        g = self._isolated
        if g is not None and not any(e["group"] == g for e in self._els()):
            self._isolated = None      # 组已不存在（撤销 / 删除 / 切布局）：自动退出
        return self._isolated

    def _iso_ids(self) -> set[str] | None:
        g = self.isolated_group
        if g is None:
            return None
        return {e["id"] for e in self._els() if e["group"] == g}

    def _iso_elements(self) -> list[dict]:
        iso = self._iso_ids()
        els = self._els()
        return els if iso is None else [e for e in els if e["id"] in iso]

    def enter_group(self, gid_or_element_id: str) -> bool:
        """进入某个编组的隔离编辑。参数是组 id 或组内任一元素 id。"""
        key = gid_or_element_id
        els = self._els()
        gid = None
        if any(e["group"] == key for e in els):
            gid = key
        else:
            e = self._find(key) if isinstance(key, str) else None
            if e is not None and e["group"]:
                gid = e["group"]
        if gid is None:
            return False
        picked = [key] if self._find(key) is not None and self._find(key)["group"] == gid else []
        self._isolated = gid
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        self.selection = picked
        self.version += 1
        return True

    def exit_group(self) -> None:
        g = self.isolated_group
        if g is None:
            return
        self._isolated = None
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        self.selection = self._select_ids(self.selection)     # 退出后选中扩回整组
        self.version += 1

    def dimmed_ids(self) -> list[str]:
        """隔离编辑时返回组外元素 id（界面画淡化遮罩用），否则空。"""
        iso = self._iso_ids()
        if iso is None:
            return []
        return [e["id"] for e in self._els() if e["id"] not in iso]

    def select(self, ids, additive: bool = False) -> None:
        if isinstance(ids, str):
            ids = [ids]
        valid = {e["id"] for e in self._iso_elements()}
        expanded = self._select_ids([i for i in ids if i in valid])
        if additive:
            cur = set(self.selection)
            if expanded and all(i in cur for i in expanded):
                cur -= set(expanded)
            else:
                cur |= set(expanded)
            self.selection = [e["id"] for e in self._els() if e["id"] in cur]
        else:
            self.selection = expanded

    def clear_selection(self) -> None:
        self.selection = []

    def select_all(self) -> None:
        self.selection = [e["id"] for e in self._iso_elements()]

    def selection_bbox(self) -> tuple[int, int, int, int] | None:
        sel = self._sel_elements()
        if not sel:
            return None
        return sm.elements_bbox(sel)

    def _units(self, elements: list[dict]) -> list[list[dict]]:
        units: list[list[dict]] = []
        gidx: dict[str, int] = {}
        for e in elements:
            g = e["group"]
            if g:
                if g in gidx:
                    units[gidx[g]].append(e)
                    continue
                gidx[g] = len(units)
            units.append([e])
        return units

    def _handles_allowed(self) -> bool:
        sel = self._sel_elements()
        if not sel:
            return False
        if any(e["locked"] for e in sel):
            return False
        if all(sm.fixed_size(e["type"], e["props"]) is not None for e in sel):
            return False
        return len(self._units(sel)) == 1

    @staticmethod
    def _handle_points(b: tuple[int, int, int, int]) -> dict[str, tuple[float, float]]:
        x, y, w, h = b
        cx, cy = x + w / 2, y + h / 2
        return {"nw": (x, y), "n": (cx, y), "ne": (x + w, y), "e": (x + w, cy),
                "se": (x + w, y + h), "s": (cx, y + h), "sw": (x, y + h), "w": (x, cy)}

    def hit_test(self, x: float, y: float) -> tuple[str | None, str | None]:
        if self._handles_allowed():
            bb = self.selection_bbox()
            tol = self.handle_tol
            best = None
            for name, (hx, hy) in self._handle_points(bb).items():
                d = max(abs(x - hx), abs(y - hy))
                if d <= tol and (best is None or d < best[0]):
                    best = (d, name)
            if best:
                return self.selection[0], best[1]
        for e in reversed(self._iso_elements()):
            if e["hidden"]:
                continue
            ex, ey, ew, eh = e["x"], e["y"], e["w"], e["h"]
            padx = max(0, (6 - ew + 1) // 2)
            pady = max(0, (6 - eh + 1) // 2)
            if ex - padx <= x < ex + ew + padx and ey - pady <= y < ey + eh + pady:
                return e["id"], ("move" if e["id"] in self.selection else None)
        return None, None

    # ------------------------------------------------------------------ 拖拽
    def _targets(self, exclude: set[str]) -> tuple[list[float], list[float]]:
        cw, ch = self.canvas_size
        xs: list[float] = [0, cw / 2, cw]
        ys: list[float] = [0, ch / 2, ch]
        for e in self._els():
            if e["id"] in exclude or e["hidden"]:
                continue
            xs += [e["x"], e["x"] + e["w"] / 2, e["x"] + e["w"]]
            ys += [e["y"], e["y"] + e["h"] / 2, e["y"] + e["h"]]
        return xs, ys

    def _snap_delta(self, cands: list[float], targets: list[float], grid_ref: float | None) -> float:
        """返回应加到 cands 上的修正量：优先参考线，其次网格（对 grid_ref）。"""
        best = None
        for c in cands:
            for t in targets:
                d = t - c
                if abs(d) <= SNAP_THRESHOLD and (best is None or abs(d) < abs(best)):
                    best = d
        if best is not None:
            return best
        if grid_ref is not None and self.grid_step > 1:
            g = self.grid_step
            return round(grid_ref / g) * g - grid_ref
        return 0.0

    @staticmethod
    def _guides(cands: list[float], targets: list[float], axis: str) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        for c in cands:
            for t in targets:
                if abs(t - c) < 0.51 and (axis, _rint(t)) not in out:
                    out.append((axis, _rint(t)))
        return out

    def begin_drag(self, x: float, y: float, *, additive: bool = False) -> str | None:
        self.drag_guides = []
        self.marquee = None
        eid, handle = self.hit_test(x, y)
        if eid is not None and handle not in (None, "move"):
            sel = self._sel_elements()
            self._start_drag("resize", x, y, handle=handle, sel=sel)
            return f"resize:{handle}"
        if eid is not None:
            if additive:
                was = eid in self.selection
                self.select([eid], additive=True)
                if was:
                    self._drag = None
                    return None
            elif eid not in self.selection:
                self.select([eid])
            self._start_drag("move", x, y, sel=self._sel_elements())
            return "move"
        base = list(self.selection) if additive else []
        if not additive:
            self.selection = []
        self._drag = {"kind": "marquee", "x0": x, "y0": y, "base": base}
        self.marquee = (_rint(x), _rint(y), _rint(x), _rint(y))
        return "marquee"

    def _start_drag(self, kind: str, x: float, y: float, *, handle: str | None = None, sel=None) -> None:
        sel = sel or []
        self._drag = {
            "kind": kind, "x0": x, "y0": y, "handle": handle, "snap": self._snapshot(),
            "orig": {e["id"]: (e["x"], e["y"], e["w"], e["h"]) for e in sel},
            "bbox": sm.elements_bbox(sel), "changed": False,
            "ids": [e["id"] for e in sel],
        }

    def update_drag(self, x: float, y: float, *, shift: bool = False, alt: bool = False) -> bool:
        d = self._drag
        if d is None:
            return False
        kind = d["kind"]
        if kind == "marquee":
            return self._update_marquee(d, x, y)
        snap_on = self.snap_enabled and not alt
        if kind == "move":
            changed = self._update_move(d, x, y, shift, snap_on)
        else:
            changed = self._update_resize(d, x, y, shift, snap_on)
        if changed:
            d["changed"] = True
            self.version += 1
        return changed

    def _update_marquee(self, d: dict, x: float, y: float) -> bool:
        x0, y0 = d["x0"], d["y0"]
        rx0, rx1 = sorted((x0, x))
        ry0, ry1 = sorted((y0, y))
        self.marquee = (_rint(rx0), _rint(ry0), _rint(rx1), _rint(ry1))
        # 相交（含边相切）即选中：框和元素矩形有公共点
        inside = [e["id"] for e in self._iso_elements()
                  if not e["hidden"] and e["x"] <= rx1 and e["x"] + e["w"] >= rx0
                  and e["y"] <= ry1 and e["y"] + e["h"] >= ry0]
        want = set(self._select_ids(inside)) | set(d["base"])
        new = [e["id"] for e in self._els() if e["id"] in want]
        if new == self.selection:
            return False
        self.selection = new
        return True

    def _update_move(self, d: dict, x: float, y: float, shift: bool, snap_on: bool) -> bool:
        movers = [i for i in d["ids"] if not self._find(i)["locked"]]
        if not movers:
            return False
        dx, dy = x - d["x0"], y - d["y0"]
        if shift:
            if abs(dx) >= abs(dy):
                dy = 0
            else:
                dx = 0
        mb = sm.elements_bbox([self._find(i) | {"x": d["orig"][i][0], "y": d["orig"][i][1],
                                                 "w": d["orig"][i][2], "h": d["orig"][i][3]} for i in movers])
        bx, by, bw, bh = mb
        guides: list[tuple[str, int]] = []
        if snap_on:
            xs, ys = self._targets(set(movers))
            cx = [bx + dx, bx + dx + bw / 2, bx + dx + bw]
            cy = [by + dy, by + dy + bh / 2, by + dy + bh]
            if not (shift and dx == 0):
                dx += self._snap_delta(cx, xs, bx + dx)
            if not (shift and dy == 0):
                dy += self._snap_delta(cy, ys, by + dy)
            dxi = _rint(bx + dx) - bx
            dyi = _rint(by + dy) - by
            guides = (self._guides([bx + dxi, bx + dxi + bw / 2, bx + dxi + bw], xs, "v")
                      + self._guides([by + dyi, by + dyi + bh / 2, by + dyi + bh], ys, "h"))
        else:
            dxi, dyi = _rint(dx), _rint(dy)
        self.drag_guides = guides
        changed = False
        for i in movers:
            e = self._find(i)
            ox, oy = d["orig"][i][0], d["orig"][i][1]
            if e["x"] != ox + dxi or e["y"] != oy + dyi:
                e["x"], e["y"] = ox + dxi, oy + dyi
                changed = True
        return changed

    def _unit_min(self, ids: list[str]) -> tuple[int, int]:
        if len(ids) == 1:
            e = self._find(ids[0])
            return sm.min_size(e["type"], e["props"])
        return 4, 4

    def _update_resize(self, d: dict, x: float, y: float, shift: bool, snap_on: bool) -> bool:
        h = d["handle"]
        bx, by, bw, bh = d["bbox"]
        dx, dy = x - d["x0"], y - d["y0"]
        left, top, right, bottom = float(bx), float(by), float(bx + bw), float(by + bh)
        if "w" in h:
            left += dx
        if "e" in h:
            right += dx
        if "n" in h:
            top += dy
        if "s" in h:
            bottom += dy
        guides: list[tuple[str, int]] = []
        if snap_on:
            xs, ys = self._targets(set(d["ids"]))
            if "w" in h:
                left += self._snap_delta([left], xs, left)
                guides += self._guides([left], xs, "v")
            if "e" in h:
                right += self._snap_delta([right], xs, right)
                guides += self._guides([right], xs, "v")
            if "n" in h:
                top += self._snap_delta([top], ys, top)
                guides += self._guides([top], ys, "h")
            if "s" in h:
                bottom += self._snap_delta([bottom], ys, bottom)
                guides += self._guides([bottom], ys, "h")
        left, right, top, bottom = _rint(left), _rint(right), _rint(top), _rint(bottom)
        mw, mh = self._unit_min(d["ids"])
        if right - left < mw:
            if "w" in h:
                left = right - mw
            else:
                right = left + mw
        if bottom - top < mh:
            if "n" in h:
                top = bottom - mh
            else:
                bottom = top + mh
        if shift:
            nw, nh = right - left, bottom - top
            horiz = "w" in h or "e" in h
            vert = "n" in h or "s" in h
            if horiz and vert:
                s = max(nw / bw, nh / bh)
            elif horiz:
                s = nw / bw
            else:
                s = nh / bh
            s = max(s, mw / bw, mh / bh)
            nw, nh = max(mw, _rint(bw * s)), max(mh, _rint(bh * s))
            if "w" in h:
                left = right - nw
            elif "e" in h:
                right = left + nw
            else:
                left = _rint(bx + (bw - nw) / 2)
                right = left + nw
            if "n" in h:
                top = bottom - nh
            elif "s" in h:
                bottom = top + nh
            else:
                top = _rint(by + (bh - nh) / 2)
                bottom = top + nh
        self.drag_guides = guides
        nw, nh = right - left, bottom - top
        sx, sy = nw / bw, nh / bh
        changed = False
        single = len(d["ids"]) == 1
        for i in d["ids"]:
            e = self._find(i)
            ox, oy, ow, oh = d["orig"][i]
            if sm.fixed_size(e["type"], e["props"]) is not None:
                new = (left + _rint((ox - bx) * sx), top + _rint((oy - by) * sy), ow, oh) if not single                     else (ox, oy, ow, oh)
            elif single:
                new = (left, top, nw, nh)
            else:
                emw, emh = sm.min_size(e["type"], e["props"])
                new = (left + _rint((ox - bx) * sx), top + _rint((oy - by) * sy),
                       max(emw, _rint(ow * sx)), max(emh, _rint(oh * sy)))
            if (e["x"], e["y"], e["w"], e["h"]) != new:
                e["x"], e["y"], e["w"], e["h"] = new
                changed = True
        return changed

    def end_drag(self) -> bool:
        d = self._drag
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        if d is None or d["kind"] == "marquee":
            return False
        if d["changed"]:
            self._push_undo(d["snap"])
            return True
        return False

    def nudge(self, dx: int, dy: int) -> bool:
        movers = [e for e in self._sel_elements() if not e["locked"]]
        if not movers or (not dx and not dy):
            return False
        key = "nudge:" + ",".join(self.selection)

        def run():
            for e in movers:
                e["x"] += int(dx)
                e["y"] += int(dy)
            return True
        return bool(self._mutate(run, key))

    # ------------------------------------------------------------------ 排列
    def align(self, edge: str) -> bool:
        units = self._units(self._sel_elements())
        if not units or edge not in ("left", "hcenter", "right", "top", "vmiddle", "bottom"):
            return False
        if len(units) == 1:
            ref = (0, 0, *self.canvas_size)
        else:
            ref = sm.elements_bbox([e for u in units for e in u])
        rx, ry, rw, rh = ref

        def run():
            changed = False
            for u in units:
                if any(e["locked"] for e in u):
                    continue
                bx, by, bw, bh = sm.elements_bbox(u)
                dx = dy = 0
                if edge == "left":
                    dx = rx - bx
                elif edge == "right":
                    dx = rx + rw - (bx + bw)
                elif edge == "hcenter":
                    dx = _rint(rx + rw / 2 - (bx + bw / 2))
                elif edge == "top":
                    dy = ry - by
                elif edge == "bottom":
                    dy = ry + rh - (by + bh)
                else:
                    dy = _rint(ry + rh / 2 - (by + bh / 2))
                if dx or dy:
                    changed = True
                    for e in u:
                        e["x"] += dx
                        e["y"] += dy
            return changed
        return bool(self._mutate(run))

    def distribute(self, axis: str) -> bool:
        units = self._units(self._sel_elements())
        if len(units) < 3 or axis not in ("h", "v"):
            return False
        i0 = 0 if axis == "h" else 1
        boxes = [(u, sm.elements_bbox(u)) for u in units]
        boxes.sort(key=lambda t: t[1][i0] + t[1][i0 + 2] / 2)
        total_span = boxes[-1][1][i0] + boxes[-1][1][i0 + 2] - boxes[0][1][i0]
        total_size = sum(b[i0 + 2] for _, b in boxes)
        gap = (total_span - total_size) / (len(boxes) - 1)

        def run():
            changed = False
            pos = boxes[0][1][i0] + boxes[0][1][i0 + 2] + gap
            for u, b in boxes[1:-1]:
                d = _rint(pos) - b[i0]
                pos += b[i0 + 2] + gap
                if d and not any(e["locked"] for e in u):
                    changed = True
                    for e in u:
                        e["x" if axis == "h" else "y"] += d
            return changed
        return bool(self._mutate(run))

    def _reorder(self, fn) -> bool:
        def run():
            els = self._els()
            new = fn(els, set(self.selection))
            if [e["id"] for e in new] == [e["id"] for e in els]:
                return False
            self._set_els(new)
            return True
        return bool(self._mutate(run))

    def bring_to_front(self) -> bool:
        return self._reorder(lambda els, s: [e for e in els if e["id"] not in s] + [e for e in els if e["id"] in s])

    def send_to_back(self) -> bool:
        return self._reorder(lambda els, s: [e for e in els if e["id"] in s] + [e for e in els if e["id"] not in s])

    def bring_forward(self) -> bool:
        def f(els, s):
            els = list(els)
            for i in range(len(els) - 2, -1, -1):
                if els[i]["id"] in s and els[i + 1]["id"] not in s:
                    els[i], els[i + 1] = els[i + 1], els[i]
            return els
        return self._reorder(f)

    def send_backward(self) -> bool:
        def f(els, s):
            els = list(els)
            for i in range(1, len(els)):
                if els[i]["id"] in s and els[i - 1]["id"] not in s:
                    els[i], els[i - 1] = els[i - 1], els[i]
            return els
        return self._reorder(f)

    def group_selected(self) -> str | None:
        sel = self._sel_elements()
        if len(sel) < 2:
            return None
        out: list[str] = []

        def run():
            gid = sm.new_id("g", self._used())
            for e in sel:
                e["group"] = gid
            out.append(gid)
            return True
        self._mutate(run)
        return out[0]

    def ungroup_selected(self) -> bool:
        sel = [e for e in self._sel_elements() if e["group"]]
        if not sel:
            return False

        def run():
            for e in sel:
                e["group"] = None
            return True
        return bool(self._mutate(run))

    # ------------------------------------------------------------------ 吸附
    def set_snap(self, enabled: bool, step: int | None = None) -> None:
        self.snap_enabled = bool(enabled)
        if step is not None:
            self.grid_step = max(1, min(50, int(step)))

    # ------------------------------------------------------------------ 卡片库
    def _builtin_cards(self) -> list[dict]:
        if self._builtin_cache is None:
            import studio_presets
            used: set[str] = set()
            cards = []
            for c in studio_presets.LIBRARY_CARDS:
                n = sm.normalize_card(c, used)
                if n is not None:
                    cards.append(n)
            self._builtin_cache = cards
        return self._builtin_cache

    # ---- 内置派生卡片：预设里的每个组件 / 经典面板，以及组件类型目录
    def _derived_cards(self) -> tuple[list[dict], dict[str, dict]]:
        """返回 (内置分组骨架列表, {card_id: 完整卡片})。预设与组件目录是静态数据，只算一次。"""
        if self._derived is not None:
            return self._derived
        import studio_presets
        mod = self._components()
        comps = getattr(mod, "COMPONENTS", {}) if mod is not None else {}
        groups: list[dict] = []
        full: dict[str, dict] = {}

        def comp_label(el: dict) -> str:
            p = el.get("props") or {}
            if el.get("type") == "classic":
                return str(sm.classic_panels().get(p.get("panel"), {}).get("label") or "经典面板")
            spec = comps.get(p.get("kind"))
            return str(spec["label"]) if spec else str(p.get("kind") or "组件")

        def variant_label(el: dict) -> str:
            p = el.get("props") or {}
            spec = comps.get(p.get("kind"))
            if not spec:
                return ""
            return next((n for v, n in spec["variants"] if v == p.get("variant")), "")

        # 4 个顶层分组：仪表盘 / 天气与时间 / 其他（用户分组在最前，示例卡片并入「其他」）
        section_of_kind = {
            "token_total": "用量", "pace": "用量", "quota_list": "额度",
            "activity": "活动", "models": "模型", "status_bar": "状态",
            "clock_date": "时间",
            "weather_now": "天气", "weather_hourly": "天气", "weather_daily": "天气",
            "weather_metrics": "天气", "weather_range": "天气", "weather_header": "天气",
            "weather_updated": "天气", "weather_cond_tag": "天气", "weather_alert": "天气",
        }
        section_of_panel = {"tokens": "用量", "quota": "额度", "activity": "活动", "trend": "活动",
                            "models": "模型", "status": "状态"}
        section_order = ("用量", "额度", "活动", "模型", "状态")
        dash_cats, wt_cats = ("用量", "状态"), ("天气", "时间")

        def classify(el: dict) -> tuple[str, str | None]:
            """元素 -> (分组 id, section)。经典面板一律进仪表盘。"""
            p = el.get("props") or {}
            if el.get("type") == "classic":
                return "dashboard", section_of_panel.get(p.get("panel"), "用量")
            kind = p.get("kind")
            cat = str(comps.get(kind, {}).get("category") or "")
            if cat in dash_cats:
                return "dashboard", section_of_kind.get(kind, "用量" if cat == "用量" else "状态")
            if cat in wt_cats:
                return "weather_time", None
            return "other", None

        raw: dict[str, list[dict]] = {"dashboard": [], "weather_time": [], "other": []}
        seen: set[tuple] = set()
        for pid, preset in studio_presets.PRESETS.items():
            if pid == "blank":
                continue
            for e in preset.get("elements", []):
                if e.get("type") not in ("component", "classic"):
                    continue
                p = e.get("props") or {}
                key = ("classic", p.get("panel")) if e.get("type") == "classic" else (p.get("kind"), p.get("variant"))
                if key in seen:
                    continue
                seen.add(key)
                gid, sec = classify(e)
                raw[gid].append({"id": f"preset:{pid}:{e['id']}", "el": e, "label": comp_label(e),
                                 "variant": variant_label(e), "section": sec})
        for kind, label, cat in self.component_choices():
            spec = comps[kind]
            w, h = spec["default_size"]
            cid = f"kind:{kind}"
            props = mod.component_default_props(kind)
            card = sm.normalize_card({"id": cid, "name": label, "w": int(w), "h": int(h), "elements": [
                {"id": "e1", "type": "component", "x": 0, "y": 0, "w": int(w), "h": int(h), "props": props}]}, set())
            if card is None:
                continue
            card["id"] = cid
            card["w"], card["h"] = int(w), int(h)
            full[cid] = card
            gid, sec = classify({"type": "component", "props": {"kind": kind}})
            raw[gid].append({"id": cid, "card": card, "name": label, "section": sec})
        gnames = {"dashboard": "仪表盘", "weather_time": "天气与时间", "other": "其他"}
        for gid in ("dashboard", "weather_time", "other"):
            items = raw[gid]
            counts: dict[str, int] = {}
            for it in items:
                if "el" in it:
                    counts[it["label"]] = counts.get(it["label"], 0) + 1
                else:
                    counts[it["name"]] = counts.get(it["name"], 0) + 1
            cards = []
            for it in items:
                if "el" in it:
                    e = it["el"]
                    name = it["label"] if counts[it["label"]] == 1 else f"{it['label']}·{it['variant'] or e.get('id')}"
                    card = sm.normalize_card({"id": it["id"], "name": name, "w": e["w"], "h": e["h"],
                                              "elements": [{**copy.deepcopy(e), "x": 0, "y": 0, "group": None}]}, set())
                    if card is None:
                        continue
                    card["id"] = it["id"]
                    card["w"], card["h"] = max(1, int(e["w"])), max(1, int(e["h"]))
                    full[it["id"]] = card
                else:
                    card = it["card"]
                    name = it["name"]
                info = {"id": it["id"], "name": name, "w": card["w"], "h": card["h"], "builtin": True}
                if it["section"]:
                    info["section"] = it["section"]
                cards.append(info)
            if gid == "dashboard":
                cards.sort(key=lambda c: section_order.index(c["section"]) if c.get("section") in section_order else 99)
            groups.append({"id": gid, "name": gnames[gid], "builtin": True, "editable": False, "cards": cards})
        self._derived = (groups, full)
        return self._derived

    @staticmethod
    def _card_info(c: dict, builtin: bool) -> dict:
        return {"id": c["id"], "name": c["name"], "w": c["w"], "h": c["h"], "builtin": builtin}

    def library_groups(self) -> list[dict]:
        """组件库分组（显示顺序）：用户分组 → 仪表盘 → 天气与时间 → 其他（含示例卡片）。

        仪表盘分组的卡片带 section（用量 / 额度 / 活动 / 模型 / 状态），分组内按 section 排序。"""
        out: list[dict] = []
        for g in self._groups:
            out.append({"id": g["id"], "name": g["name"], "builtin": False, "editable": True,
                        "cards": [self._card_info(c, False) for c in self._library if c["folder"] == g["id"]]})
        derived, _ = self._derived_cards()
        for g in derived:
            g = dict(g, cards=list(g["cards"]))
            if g["id"] == "other":
                g["cards"] += [self._card_info(c, True) for c in self._builtin_cards()]
            out.append(g)
        return out

    def library_cards(self) -> list[dict]:
        """兼容旧调用：所有分组的卡片拍平。"""
        return [c for g in self.library_groups() for c in g["cards"]]

    def _group_ids(self) -> set[str]:
        return {g["id"] for g in self._groups}

    def _clean_group(self, gid: Any) -> str:
        return gid if isinstance(gid, str) and gid in self._group_ids() else sm.DEFAULT_GROUP_ID

    def create_group(self, name: str) -> str:
        out: list[str] = []

        def run():
            gid = sm.new_id("grp", self._group_ids())
            self._groups.append({"id": gid, "name": self._clean_name(name, "新分组")})
            out.append(gid)
            return True
        self._mutate(run)
        return out[0]

    def rename_group(self, gid: str, name: str) -> bool:
        g = next((g for g in self._groups if g["id"] == gid), None)
        if g is None:
            return False
        new = self._clean_name(name, g["name"])

        def run():
            if g["name"] == new:
                return False
            g["name"] = new
            return True
        return bool(self._mutate(run))

    def delete_group(self, gid: str) -> bool:
        if gid == sm.DEFAULT_GROUP_ID or gid not in self._group_ids():
            return False

        def run():
            self._groups = [g for g in self._groups if g["id"] != gid]
            for c in self._library:
                if c["folder"] == gid:
                    c["folder"] = sm.DEFAULT_GROUP_ID
            return True
        return bool(self._mutate(run))

    def move_card(self, card_id: str, gid: str) -> bool:
        card = next((c for c in self._library if c["id"] == card_id), None)
        if card is None or gid not in self._group_ids():
            return False
        if card["folder"] == gid:
            return True

        def run():
            card["folder"] = gid
            return True
        return bool(self._mutate(run))

    def _card(self, card_id: str) -> dict | None:
        for c in self._builtin_cards() + self._library:
            if c["id"] == card_id:
                return c
        if isinstance(card_id, str) and (card_id.startswith("preset:") or card_id.startswith("kind:")):
            return self._derived_cards()[1].get(card_id)
        return None

    def save_selection_as_card(self, name: str, group: str = "mine") -> dict | None:
        sel = copy.deepcopy(self._sel_elements())
        if not sel:
            return None
        bx, by, bw, bh = sm.elements_bbox(sel)
        for e in sel:
            e["x"] -= bx
            e["y"] -= by
        out: list[dict] = []
        folder = self._clean_group(group)

        def run():
            used = {c["id"] for c in self._builtin_cards() + self._library}
            card = sm.normalize_card({
                "id": sm.new_id("card_", used), "name": self._clean_name(name, "未命名卡片"),
                "w": bw, "h": bh, "folder": folder, "elements": sel}, set())
            self._library.append(card)
            out.append(card)
            return True
        self._mutate(run)
        c = out[0]
        return dict(self._card_info(c, False), folder=c["folder"])

    def copy_card_to_mine(self, card_id: str, group: str = "mine") -> str | None:
        """把任意卡片（内置预设组件 / 类型目录 / 示例 / 用户卡片）复制成用户卡片，之后可编辑。"""
        src = self._card(card_id)
        if src is None:
            return None
        out: list[str] = []
        folder = self._clean_group(group)

        def run():
            used = {c["id"] for c in self._builtin_cards() + self._library}
            card = sm.normalize_card({"id": sm.new_id("card_", used), "name": src["name"], "w": src["w"],
                                      "h": src["h"], "folder": folder,
                                      "elements": copy.deepcopy(src["elements"])}, set())
            if card is None:
                return False
            card["w"], card["h"] = src["w"], src["h"]
            self._library.append(card)
            out.append(card["id"])
            return True
        self._mutate(run)
        return out[0] if out else None

    def delete_card(self, card_id: str) -> bool:
        if not any(c["id"] == card_id for c in self._library):
            return False

        def run():
            self._library = [c for c in self._library if c["id"] != card_id]
            return True
        return bool(self._mutate(run))

    def card_preview(self, card_id: str, scale: int = 2):
        """任意卡片 id 的预览图；按 (卡片内容, 缩放, 数据上下文代数) 缓存，数据上下文换了才重画。"""
        from PIL import Image
        card = self._card(card_id)
        if card is None:
            return None
        w, h = max(1, card["w"]), max(1, card["h"])
        try:
            import studio_render
            ctx = self._get_ctx()
            key = (card_id, int(scale), self._ctx_gen, w, h,
                   "".join(studio_render.element_signature(e) for e in card["elements"]))
            hit = self._preview_cache.get(key)
            if hit is None:
                if len(self._preview_cache) > 200:
                    self._preview_cache.clear()
                hit = studio_render.render_elements_preview(
                    copy.deepcopy(card["elements"]), ctx, w, h, scale=scale)
                self._preview_cache[key] = hit
            return hit.copy()
        except Exception:
            return Image.new("RGB", (w * scale, h * scale), "white")

    # ------------------------------------------------------------------ 组件编辑模式
    COMP_MIN = (24, 24)
    COMP_MAX = (400, 300)

    @property
    def editing_component(self) -> dict | None:
        if self._comp is None:
            return None
        return dict(self._comp)

    def _clamp_comp(self, w, h) -> tuple[int, int]:
        return (sm._clamp_int(w, self.COMP_MIN[0], self.COMP_MAX[0], 190),
                sm._clamp_int(h, self.COMP_MIN[1], self.COMP_MAX[1], 90))

    def begin_component_edit(self, card_id: str | None = None, w: int = 190, h: int = 90,
                             name: str = "新组件") -> None:
        """进入组件编辑：画布换成独立的 w×h 画布。已在编辑中时忽略（先 end_component_edit）。"""
        if self._comp is not None:
            return
        elements: list[dict] = []
        if card_id is not None:
            card = self._card(card_id)
            if card is None:
                return
            w, h, name = card["w"], card["h"], card["name"]
            elements = sm.instantiate_elements(card["elements"], 0, 0, set())
        w, h = self._clamp_comp(w, h)
        self._comp_saved = {"undo": self._undo, "redo": self._redo, "selection": list(self.selection),
                            "last_key": self._last_key}
        self._undo, self._redo = [], []
        self._last_key = None
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        self._comp = {"card_id": card_id, "name": self._clean_name(name, "新组件"), "w": w, "h": h}
        self._comp_els = elements
        self.selection = []
        self._isolated = None
        self.version += 1

    def set_component_canvas_size(self, w: int, h: int) -> bool:
        if self._comp is None:
            return False
        nw, nh = self._clamp_comp(w, h)
        if (nw, nh) == (self._comp["w"], self._comp["h"]):
            return False

        def run():
            self._comp["w"], self._comp["h"] = nw, nh
            return True
        return bool(self._mutate(run))

    def snapshot_component_edit(self) -> dict | None:
        """组件编辑中的画布快照（供后台渲染 / 推送在另一个控制器里复现同一画面）。"""
        if self._comp is None:
            return None
        return {"comp": copy.deepcopy(self._comp), "elements": copy.deepcopy(self._comp_els)}

    def resume_component_edit(self, snap: dict | None) -> bool:
        """把 snapshot_component_edit() 的快照装进新控制器（只用于渲染，不进撤销栈）。"""
        if not isinstance(snap, dict) or not isinstance(snap.get("comp"), dict):
            return False
        comp = copy.deepcopy(snap["comp"])
        w, h = self._clamp_comp(comp.get("w"), comp.get("h"))
        comp["w"], comp["h"] = w, h
        self._comp = comp
        self._comp_els = copy.deepcopy(snap.get("elements") or [])
        self._undo, self._redo = [], []
        self.selection = []
        self._isolated = None
        self.version += 1
        return True

    def end_component_edit(self, save: bool, name: str | None = None) -> dict | None:
        """退出组件编辑并恢复整屏撤销栈。save=True 时存入 library（覆盖原用户卡片；内置卡片另存为新卡片）。"""
        if self._comp is None:
            return None
        comp, els, saved = self._comp, self._comp_els, self._comp_saved
        self._comp, self._comp_els, self._comp_saved = None, [], None
        self._isolated = None
        self._undo, self._redo = saved["undo"], saved["redo"]
        self._last_key = saved["last_key"]
        self._drag = None
        self.drag_guides = []
        self.marquee = None
        valid = {e["id"] for e in self._els()}
        self.selection = [i for i in saved["selection"] if i in valid]
        self.version += 1
        if not save or not els:
            return None
        card_name = self._clean_name(name, comp["name"]) if name is not None else comp["name"]
        out: list[dict] = []

        def run():
            existing = next((i for i, c in enumerate(self._library) if c["id"] == comp["card_id"]), None)
            used = {c["id"] for c in self._builtin_cards() + self._library}
            cid = self._library[existing]["id"] if existing is not None else sm.new_id("card_", used)
            folder = self._library[existing]["folder"] if existing is not None else sm.DEFAULT_GROUP_ID
            card = sm.normalize_card({"id": cid, "name": card_name, "w": comp["w"], "h": comp["h"],
                                      "folder": folder, "elements": copy.deepcopy(els)}, set())
            if card is None:
                return False
            card["w"], card["h"] = comp["w"], comp["h"]
            if existing is not None:
                self._library[existing] = card
            else:
                self._library.append(card)
            out.append(card)
            return True
        self._mutate(run)
        if not out:
            return None
        c = out[0]
        return dict(self._card_info(c, False), folder=c["folder"])

    # ------------------------------------------------------------------ 界面偏好
    def ui_prefs(self) -> dict:
        return copy.deepcopy(self._ui)

    def set_ui_prefs(self, left_w=None, right_w=None, tab=None, collapsed=None, sidebar_split=None,
                     dock_collapsed=None, dock_folded=None, dock_tab=None) -> dict:
        """left_w / right_w / tab 为兼容保留；V5 界面用 left_w（侧栏宽）、collapsed（收起的分组 id）、
        sidebar_split、dock_collapsed / dock_folded（右侧停靠区收起与单独折叠的面板）、dock_tab（当前面板）。"""
        cur = dict(self._ui)
        if collapsed is not None:
            cur["collapsed"] = list(collapsed)
            cur["collapsed_set"] = True
        if sidebar_split is not None:
            cur["sidebar_split"] = sidebar_split
        if left_w is not None:
            cur["left_w"] = left_w
        if right_w is not None:
            cur["right_w"] = right_w
        if tab is not None:
            cur["tab"] = tab
        if dock_collapsed is not None:
            cur["dock_collapsed"] = dock_collapsed
        if dock_folded is not None:
            cur["dock_folded"] = list(dock_folded)
        if dock_tab is not None:
            cur["dock_tab"] = dock_tab
        new = sm.normalize_ui(cur)
        if new != self._ui:
            # 只是界面偏好（侧栏宽 / 分隔 / 收起分组）：不改画面，不加 version，免得触发整图重渲染 / 推送
            self._ui = new
        return copy.deepcopy(self._ui)

    # ------------------------------------------------------------------ 组件
    @staticmethod
    def _components():
        try:
            return importlib.import_module("studio_components")
        except Exception:
            return None

    def component_choices(self) -> list[tuple[str, str, str]]:
        mod = self._components()
        if mod is None:
            return []
        try:
            return list(mod.component_choices())
        except Exception:
            return []

    def add_component(self, kind: str, variant: str | None = None, x=None, y=None) -> dict:
        mod = self._components()
        if mod is None or kind not in getattr(mod, "COMPONENTS", {}):
            raise ValueError(f"unknown component kind: {kind}")
        props = mod.component_default_props(kind, variant)
        w, h = mod.COMPONENTS[kind]["default_size"]
        return self._add("component", x, y, int(w), int(h), props)

    def explode_selected(self) -> list[str]:
        mod = self._components()
        comps = [e for e in self._sel_elements() if e["type"] == "component"]
        if mod is None or not comps:
            return []
        try:
            ctx = self._get_ctx()
        except Exception:
            ctx = {}
        results: dict[str, list[dict]] = {}
        for c in comps:
            try:
                results[c["id"]] = list(mod.expand_component(copy.deepcopy(c), ctx))
            except Exception:
                results[c["id"]] = []
        out: list[str] = []

        def run():
            used = self._used()
            new_els: list[dict] = []
            new_sel: list[str] = []
            replaced = False
            for e in self._els():
                if e["id"] in results and results[e["id"]]:
                    gid = sm.new_id("g", used)
                    kids = sm.instantiate_elements(results[e["id"]], 0, 0, used, group=gid)
                    for k in kids:
                        k["hidden"] = e["hidden"]
                        k["locked"] = e["locked"]
                    new_els.extend(kids)
                    new_sel.extend(k["id"] for k in kids)
                    out.extend(k["id"] for k in kids)
                    replaced = True
                else:
                    new_els.append(e)
                    if e["id"] in self.selection:
                        new_sel.append(e["id"])
            if not replaced:
                return False
            self._set_els(new_els)
            self.selection = new_sel
            return True
        self._mutate(run)
        return out

    # ------------------------------------------------------------------ 数据
    def set_data_context(self, last_msgs: dict | None = None, app_cfg: dict | None = None) -> None:
        if last_msgs is not None:
            self._last_msgs = last_msgs if isinstance(last_msgs, dict) else {}
        if app_cfg is not None:
            self._app_cfg = app_cfg if isinstance(app_cfg, dict) else {}
        self._ctx = None

    @property
    def sample_data(self) -> bool:
        return self._sample

    def set_sample_data(self, on: bool) -> None:
        """打开后数据上下文换成「满数据」样例（每个字段都有值、列表填满）；关闭回到实时数据。"""
        on = bool(on)
        if on == self._sample:
            return
        self._sample = on
        self._ctx = None
        self.version += 1

    def _get_ctx(self, refresh: bool = False, allow_network: bool = False) -> dict:
        if self._ctx is None or refresh:
            import studio_canvas
            if self._sample:
                self._ctx = studio_canvas.build_sample_context(cfg=self._app_cfg)
            else:
                self._ctx = studio_canvas.build_studio_data_context(
                    self._app_cfg, self._last_msgs, allow_network)
            self._ctx_gen += 1          # 数据上下文代数：贴片 / 预览缓存据此失效
        return self._ctx

    def data_categories(self) -> list[tuple[str, str]]:
        return list(studio_data.DATA_CATEGORIES)

    def data_fields(self, query: str = "", category: str | None = None, kinds=None) -> list[dict]:
        try:
            ctx = self._get_ctx()
        except Exception:
            ctx = {}
        q = (query or "").strip().lower()
        want = set(kinds) if kinds else None
        out = []
        for f in studio_data.list_data_fields(ctx):
            if category and f.get("category") != category:
                continue
            if want is not None:
                ok = (f.get("kind") in want or ("pct" in want and f.get("has_pct"))
                      or ("series" in want and f.get("has_series")))
                if not ok:
                    continue
            if q and q not in f["id"].lower() and q not in str(f.get("label", "")).lower():
                continue
            out.append({"id": f["id"], "label": f["label"], "category": f["category"],
                        "kind": f["kind"], "preview": f.get("preview", "")})
        return out

    def field_preview(self, field_id: str) -> str:
        try:
            ctx = self._get_ctx()
        except Exception:
            ctx = {}
        try:
            return studio_data.resolve_field(ctx, field_id).value
        except Exception:
            return "--"

    # ------------------------------------------------------------------ 渲染
    def render(self, *, refresh_data: bool = False, allow_network_weather: bool = False,
               fast: bool = False) -> dict:
        """渲染当前画布。fast=True（拖动中用）跳过 pack_canvas 压缩，size_bytes / 状态沿用上次完整结果，
        payload / crc 为 None；两种模式都走逐元素贴片缓存（像素和无缓存渲染一致）。"""
        from PIL import Image
        res = {"preview": None, "canvas": None, "payload": None, "crc": None, "size_bytes": 0,
               "max_bytes": 32768, "fits_32k": False, "status_text": "", "status_level": "ok",
               "error": "", "fresh": True, "fast": bool(fast)}
        try:
            import studio_render
            import studio_canvas
            res["max_bytes"] = int(getattr(studio_canvas, "MAX_COMPRESSED", 32768))
            ctx = self._get_ctx(refresh_data, allow_network_weather)
            cw, ch = self.canvas_size
            if self._render_cache is None:
                self._render_cache = studio_render.RenderCache()
            els = [{**e, "props": dict(e["props"])} for e in self._els()]
            canvas = studio_render.render_layout(els, ctx, width=cw, height=ch,
                                                 cache=self._render_cache, ctx_key=self._ctx_gen)
            res["canvas"] = canvas
            res["preview"] = canvas.to_preview_image()
            if self._comp is not None:
                res["status_text"] = f"组件 {cw}×{ch}"
                res["fits_32k"] = True
                return res
            if fast:
                last = self._last_full
                if last is not None:
                    for k in ("size_bytes", "max_bytes", "fits_32k", "status_text", "status_level"):
                        res[k] = last[k]
                return res
            payload, crc = studio_canvas.pack_canvas(canvas, None)
            size = len(payload)
            res["size_bytes"] = size
            res["fits_32k"] = size <= res["max_bytes"]
            res["status_text"] = f"{size / 1024:.1f} KB / {res['max_bytes'] / 1024:.0f} KB"
            if res["fits_32k"]:
                res["payload"], res["crc"] = payload, crc
                res["status_level"] = "warn" if size > res["max_bytes"] * 0.9 else "ok"
            else:
                res["status_level"] = "error"
            self._last_full = {k: res[k] for k in
                               ("size_bytes", "max_bytes", "fits_32k", "status_text", "status_level")}
        except Exception as exc:  # 渲染出错不抛
            res["error"] = f"{type(exc).__name__}: {exc}"
            res["status_level"] = "error"
            res["status_text"] = "渲染失败"
            res["fits_32k"] = False
            if res["preview"] is None:
                res["preview"] = Image.new("RGB", self.canvas_size, "white")
        return res

    # ------------------------------------------------------------------ 杂项
    def element_types(self) -> list[tuple[str, str]]:
        return list(sm.ELEMENT_TYPES)

    def prop_schema(self, type: str, element: dict | str | None = None) -> list[dict]:
        if type == "component":
            if isinstance(element, str):
                element = self._find(element)
            kind = ((element or {}).get("props") or {}).get("kind")
            mod = self._components()
            if mod is None or not kind:
                return []
            try:
                return copy.deepcopy(list(mod.component_prop_schema(kind)))
            except Exception:
                return []
        schema = copy.deepcopy(sm.PROP_SCHEMA.get(type, []))
        if type == "classic":
            for it in schema:
                if it["key"] == "panel":
                    it["options"] = sm.classic_panel_options()
        return schema

    def get_refresh_min(self) -> int | None:
        return self._refresh_min

    def set_refresh_min(self, v) -> None:
        self._refresh_min = sm._normalize_refresh(v)
        self.version += 1
