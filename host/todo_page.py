#!/usr/bin/env python3
"""待办页的电脑端部分（不依赖 tkinter，GUI 共用）。

板子上的中文字库只有几百个字，所以待办页由电脑用 Pillow 整页画好（400x300，黑 / 红两个位平面，
每像素 1 位、按行、高位在前、1 = 有墨，两个平面都有墨时红色优先），压缩后用 img_begin / img_chunk / img_end
发给板子。协议和 PackBits 压缩的精确格式见 docs/dashboard-v2-protocol.md。

  1. 设置：config.json 的 `v2.todo` = {"items": [{"text", "done", "important"}]}
  2. 渲染：呼应 dashboard_v2 与天气页的三色极简工业美学（顶部标题 + 反白进度徽章 + 日期/红色星期、
     重要项红竖条与加粗红字、普通项微圆角方框、完成项实心勾选 + 轻柔删除线、底部状态与进度条），
     严格二值化无抗锯齿，电子墨水屏上笔画利落清晰。
  3. 压缩 + 分块：PackBits、base64，每行不超过协议的 1024 字节
"""
from __future__ import annotations

import base64
import logging
import zlib
from datetime import datetime
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont
from weather import UNSUPPORTED_MARKS, is_unsupported  # noqa: F401 - one list of "firmware lacks this message" ERRs

log = logging.getLogger("epaper_host.todo")

W, H = 400, 300
PLANE_BYTES = W // 8 * H            # 15000
IMG_ID = "todo"
MAX_COMPRESSED = 12 * 1024          # 固件接受的压缩后最大字节数（超过 ERR too_big）
CHUNK_RAW = 600                     # 每块原始字节数 -> base64 800 字符，整行约 870 字节
TEXT_MAX_CHARS = 120                # 一条待办最多存多少个字
ITEMS_MAX = 60                      # 最多存多少条
MAX_LINES_PER_ITEM = 2              # 超长的待办最多画两行（第二行末尾加省略号）

# 版面（像素）
MARGIN = 12
HEADER_H = 36                       # 顶部标题栏高度（含底部 2px 实线）
FOOTER_H = 24                       # 底部状态栏高度（含顶部点线）
FONT_PX = 15
LINE_H = 19
ROW_PAD = 5                         # 每条待办上下各留的空白
BOX = 13                            # 复选框边长
ACCENT_W = 3                        # 重要项左侧红色强调条宽度
BOX_X = MARGIN + ACCENT_W + 4       # 复选框 X 坐标（所有条目对齐）
TEXT_X = BOX_X + BOX + 8            # 正文起始 X 坐标
RIGHT_BADGE_W = 14                  # 右侧留给重要项星标的空间

WEEKDAYS = ("MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN")

FONT_DIRS = (Path("C:/Windows/Fonts"), Path("/usr/share/fonts"), Path("/System/Library/Fonts"))
# 中文字体按 1-bit 二值化后笔画清晰度排序：
# - 常规正文用微软雅黑（15px m=1 清秀利落，中英混排协调）
# - 重要加粗用等线粗体（15px m=1 笔画饱满且绝不粘连，比 msyhbd 更通透）
TEXT_FONTS = ("msyh.ttc", "Deng.ttf", "simhei.ttf", "NotoSansCJK-Regular.ttc", "PingFang.ttc")
BOLD_FONTS = ("Dengb.ttf", "msyhbd.ttc", "simhei.ttf", "NotoSansCJK-Bold.ttc", "PingFang.ttc")
# 英文标题 / 数字 / 星期 / 状态栏：紧凑工业无衬线
UI_BOLD_FONTS = ("segoeuib.ttf", "NotoSans-Bold.ttf", "bahnschrift.ttf", "arialbd.ttf", "Dengb.ttf", "msyhbd.ttc")
UI_REG_FONTS = ("seguisb.ttf", "segoeui.ttf", "NotoSans-Regular.ttf", "bahnschrift.ttf", "arial.ttf", "msyh.ttc")


# ---------------------------------------------------------------------------
# 1. 设置
# ---------------------------------------------------------------------------
def clean_text(text) -> str:
    return " ".join(str(text).split())[:TEXT_MAX_CHARS]


def normalize_items(raw) -> list[dict]:
    """任意（可能被手改坏的）配置 -> [{"text","done","important"}]；空文本、非对象的条目丢掉。"""
    out = []
    for it in raw if isinstance(raw, list) else []:
        if isinstance(it, str):
            it = {"text": it}
        if not isinstance(it, dict):
            continue
        text = clean_text(it.get("text") or "")
        if text:
            out.append({"text": text, "done": it.get("done") is True, "important": it.get("important") is True})
    return out[:ITEMS_MAX]


def todo_items(cfg: dict) -> list[dict]:
    v2 = cfg.get("v2")
    todo = v2.get("todo") if isinstance(v2, dict) else None
    return normalize_items(todo.get("items") if isinstance(todo, dict) else None)


def todo_config(items: list[dict]) -> dict:
    """要写进 `v2.todo` 的对象。"""
    return {"items": normalize_items(items)}


# ---------------------------------------------------------------------------
# 2. 渲染
# ---------------------------------------------------------------------------
def _find_font(names) -> Path | None:
    for d in FONT_DIRS:
        for n in names:
            p = d / n
            if p.is_file():
                return p
    return None


def _load_font(names: tuple[str, ...], size: int, warn_cjk: bool = False):
    path = _find_font(names)
    if path is not None:
        try:
            return ImageFont.truetype(str(path), size)
        except OSError:
            pass
    if warn_cjk:
        log.warning("没找到中文字体，待办页里的汉字会显示成方框")
    try:
        return ImageFont.load_default(size)
    except TypeError:       # 旧 Pillow
        return ImageFont.load_default()


@lru_cache(maxsize=32)
def _font(bold: bool, size: int):
    return _load_font(BOLD_FONTS if bold else TEXT_FONTS, size, warn_cjk=True)


@lru_cache(maxsize=32)
def _ui_font(bold: bool, size: int):
    return _load_font(UI_BOLD_FONTS if bold else UI_REG_FONTS, size)


class Canvas:
    """黑、红两个平面（"L" 图，255 = 有墨），严格二值化无抗锯齿。"""

    def __init__(self):
        self.planes = {"black": Image.new("L", (W, H), 0), "red": Image.new("L", (W, H), 0)}
        self._draw = {k: ImageDraw.Draw(v) for k, v in self.planes.items()}
        for d in self._draw.values():
            d.fontmode = "1"

    def text(self, xy, s, font, color="black", gray=False, clear=False):
        """gray = 棋盘格网点灰；clear = 反白镂空（把目标平面对应字形像素擦成 0）。"""
        if clear:
            mask = Image.new("L", (W, H), 0)
            md = ImageDraw.Draw(mask)
            md.fontmode = "1"
            md.text(xy, s, fill=255, font=font)
            self.planes[color].paste(ImageChops.subtract(self.planes[color], mask))
            self._draw[color] = ImageDraw.Draw(self.planes[color])
            self._draw[color].fontmode = "1"
            return
        if not gray:
            self._draw[color].text(xy, s, fill=255, font=font)
            return
        mask = Image.new("L", (W, H), 0)
        md = ImageDraw.Draw(mask)
        md.fontmode = "1"
        md.text(xy, s, fill=255, font=font)
        self.planes[color].paste(ImageChops.lighter(self.planes[color], ImageChops.multiply(mask, _dither_mask())))
        self._draw[color] = ImageDraw.Draw(self.planes[color])
        self._draw[color].fontmode = "1"

    def rect(self, box, color="black", fill=False, width=1, clear=False):
        val = 0 if clear else 255
        if fill:
            self._draw[color].rectangle(box, fill=val)
        else:
            self._draw[color].rectangle(box, outline=val, width=width)

    def chamfer_rect(self, box, color="black", fill=False, width=1):
        """1px 微切角圆角矩形，在 1-bit 墨水屏上比尖角方框更精致利落。"""
        x0, y0, x1, y1 = box
        d = self._draw[color]
        if fill:
            d.rectangle((x0 + 1, y0, x1 - 1, y1), fill=255)
            d.rectangle((x0, y0 + 1, x1, y1 - 1), fill=255)
            return
        for i in range(width):
            ax0, ay0, ax1, ay1 = x0 + i, y0 + i, x1 - i, y1 - i
            d.line([(ax0 + 1, ay0), (ax1 - 1, ay0)], fill=255)
            d.line([(ax0 + 1, ay1), (ax1 - 1, ay1)], fill=255)
            d.line([(ax0, ay0 + 1), (ax0, ay1 - 1)], fill=255)
            d.line([(ax1, ay0 + 1), (ax1, ay1 - 1)], fill=255)
        if width >= 2:
            # 补齐内角 1px，避免 2px 切角线出现斜向断口
            for px, py in ((x0 + 1, y0 + 1), (x1 - 1, y0 + 1), (x0 + 1, y1 - 1), (x1 - 1, y1 - 1)):
                d.point((px, py), fill=255)

    def line(self, xy, color="black", width=1, clear=False):
        self._draw[color].line(xy, fill=0 if clear else 255, width=width)

    def point(self, xy, color="black", clear=False):
        self._draw[color].point(xy, fill=0 if clear else 255)

    def hline_dotted(self, y, x0, x1, color="black", step=2):
        d = self._draw[color]
        for x in range(x0, x1 + 1, step):
            d.point((x, y), fill=255)

    def planes_1bit(self) -> tuple[Image.Image, Image.Image]:
        black = self.planes["black"].point(lambda v: 255 if v >= 128 else 0).convert("1")
        red = self.planes["red"].point(lambda v: 255 if v >= 128 else 0).convert("1")
        return black, red


@lru_cache(maxsize=1)
def _dither_mask() -> Image.Image:
    m = Image.new("L", (W, H), 0)
    px = m.load()
    for y in range(H):
        for x in range(W):
            if (x + y) % 2 == 0:
                px[x, y] = 255
    return m


def _text_width(font, s: str) -> int:
    return int(round(font.getlength(s)))


def _text_bbox_size(font, s: str) -> tuple[int, int, int, int]:
    """返回 (left, top, width, height) 精确像素边界，用于视觉居中对齐。"""
    l, t, r, b = font.getbbox(s)
    return l, t, r - l, b - t


@lru_cache(maxsize=32)
def _line_y_offset(font, line_h: int) -> int:
    """计算给定字体在 line_h 像素行高内实现视觉垂直居中的 top 偏移。"""
    _, t, _, b = font.getbbox("中文Ag")
    return (line_h - (b - t)) // 2 - t


def wrap_text(text: str, font, max_w: int, max_lines: int = MAX_LINES_PER_ITEM) -> list[str]:
    """按像素宽度折行：能在空格处断就在空格处断，否则逐字断；超过 max_lines 行时最后一行以「…」结尾。"""
    lines: list[str] = []
    cur = ""
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if _text_width(font, cur + ch) <= max_w or not cur:
            cur += ch
            i += 1
            continue
        cut = cur.rfind(" ") if ch != " " and ord(ch) < 0x2E80 else -1     # 西文单词尽量不拆开
        if cut > 0:
            lines.append(cur[:cut])
            cur = cur[cut + 1:]
        else:
            lines.append(cur)
            cur = ""
        if ch == " " and not cur:
            i += 1                                               # 行首不留空格
    if cur or not lines:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and _text_width(font, last + "…") > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _draw_checkbox(cv: Canvas, x: int, y: int, done: bool, important: bool) -> None:
    box = (x, y, x + BOX - 1, y + BOX - 1)
    if done:
        # 实心黑微圆角框 + 利落白色勾选，状态一眼可辨
        cv.chamfer_rect(box, "black", fill=True)
        # 手绘像素级白色对勾（避免小尺寸抗锯齿斜线粗细不均）
        for dx, dy in (
            (3, 6), (4, 7), (5, 8), (6, 7), (7, 6), (8, 5), (9, 4),
            (3, 7), (4, 8), (5, 9), (6, 8), (7, 7), (8, 6), (9, 5),
        ):
            cv.point((x + dx, y + dy), "black", clear=True)
    elif important:
        cv.chamfer_rect(box, "red", width=2)
    else:
        cv.chamfer_rect(box, "black", width=1)


def _draw_star(cv: Canvas, cx: int, cy: int, color: str = "red") -> None:
    """7x7 精致像素星标，用于重要待办右侧点缀。"""
    pattern = (
        "...#...",
        "...#...",
        "#.###.#",
        ".#####.",
        "..###..",
        ".##.##.",
        ".#...#.",
    )
    for dy, row in enumerate(pattern):
        for dx, ch in enumerate(row):
            if ch == "#":
                cv.point((cx - 3 + dx, cy - 3 + dy), color)


def _draw_badge(cv: Canvas, x: int, y: int, text: str, font, color: str = "black",
                pad_x: int = 5, pad_y: int = 2) -> int:
    """绘制反白微切角小徽章，返回徽章右边界 X。"""
    l, t, tw, th = _text_bbox_size(font, text)
    bw = tw + pad_x * 2
    bh = th + pad_y * 2
    cv.chamfer_rect((x, y, x + bw - 1, y + bh - 1), color, fill=True)
    cv.text((x + pad_x - l, y + pad_y - t), text, font, color=color, clear=True)
    return x + bw


def _draw_empty_state(cv: Canvas, body_top: int, body_bot: int) -> None:
    """精致留白的居中空状态。"""
    f_head = _ui_font(True, 16)
    f_sub = _font(False, 13)
    cy = (body_top + body_bot) // 2

    # 居中 28x28 微切角复选框 + 红色大对勾
    sz = 28
    bx = (W - sz) // 2
    by = cy - 46
    cv.chamfer_rect((bx, by, bx + sz - 1, by + sz - 1), "black", width=2)
    cv.line([(bx + 7, by + 14), (bx + 12, by + 19), (bx + 21, by + 9)], "red", width=3)

    # 主文案
    msg = "ALL CLEAR"
    l, t, mw, mh = _text_bbox_size(f_head, msg)
    cv.text(((W - mw) // 2 - l, by + sz + 14 - t), msg, f_head, "black")

    # 极简红色居中短横线
    bar_y = by + sz + 14 + mh + 9
    cv.rect(((W - 24) // 2, bar_y, (W + 24) // 2 - 1, bar_y + 1), "red", fill=True)

    # 副文案
    sub = "暂无待办 · 可在电脑端上位机添加"
    sl, st, sw, _ = _text_bbox_size(f_sub, sub)
    cv.text(((W - sw) // 2 - sl, bar_y + 10 - st), sub, f_sub, "black")


def layout_items(items: list[dict], font, avail_h: int) -> tuple[list[tuple[dict, list[str]]], int]:
    """从上往下放，放不下的留给「+N more」。返回 ([(item, 行列表)], 没放下的条数)。
    没放下时要给「+N more」那一行留位置。"""
    max_w = W - MARGIN - TEXT_X - RIGHT_BADGE_W
    placed: list[tuple[dict, list[str]]] = []
    used = 0
    more_h = LINE_H + ROW_PAD
    f_bold = _font(True, FONT_PX)
    for idx, it in enumerate(items):
        it_font = f_bold if it["important"] and not it["done"] else font
        lines = wrap_text(it["text"], it_font, max_w)
        h = len(lines) * LINE_H + 2 * ROW_PAD
        remaining_after = len(items) - idx - 1
        reserve = more_h if remaining_after else 0
        if used + h + reserve > avail_h:
            # 这条放不下；若连同「+N more」的位置都不够，再把最后放下的那条也让出去
            while placed and used + more_h > avail_h:
                _, ls = placed.pop()
                used -= len(ls) * LINE_H + 2 * ROW_PAD
            return placed, len(items) - len(placed)
        placed.append((it, lines))
        used += h
    return placed, 0


def render_todo(items: list[dict], now: datetime | None = None) -> tuple[Image.Image, Image.Image]:
    """-> (黑平面, 红平面)，都是 400x300 的 "1" 图，1 = 有墨（红色优先）。"""
    now = now or datetime.now()
    items = normalize_items(items)
    cv = Canvas()

    f_title = _ui_font(True, 19)
    f_badge = _ui_font(True, 12)
    f_date = _ui_font(True, 14)
    f_text = _font(False, FONT_PX)
    f_imp = _font(True, FONT_PX)
    f_status = _ui_font(True, 12)
    f_more = _ui_font(True, 12)

    total_n = len(items)
    done_n = sum(it["done"] for it in items)
    left_n = total_n - done_n
    urgent_n = sum(1 for it in items if it["important"] and not it["done"])

    # ---- 顶部标题栏：红色左饰条 + TODO + 反白进度徽章 | 日期 + 红色星期 ----
    cv.rect((MARGIN, 8, MARGIN + 2, 24), "red", fill=True)
    tl, tt, tw, th = _text_bbox_size(f_title, "TODO")
    title_x = MARGIN + 8
    title_y = 16 - th // 2 - tt
    cv.text((title_x, title_y), "TODO", f_title, "black")

    if total_n:
        badge_txt = f"{done_n}/{total_n}"
        _, _, _, bh_inner = _text_bbox_size(f_badge, badge_txt)
        badge_h = bh_inner + 4
        badge_color = "red" if done_n == total_n else "black"
        _draw_badge(cv, title_x + tw + 9, 16 - badge_h // 2, badge_txt, f_badge, color=badge_color, pad_x=6, pad_y=2)

    # 右侧：11-26 THU（星期三色红高亮）
    wk = WEEKDAYS[now.weekday()]
    date_s = now.strftime("%m-%d")
    wl, wt, ww, wh = _text_bbox_size(f_date, wk)
    dl, dt, dw, dh = _text_bbox_size(f_date, date_s)
    wk_x = W - MARGIN - ww
    date_x = wk_x - 8 - dw
    cv.text((date_x - dl, 16 - dh // 2 - dt), date_s, f_date, "black")
    cv.text((wk_x - wl, 16 - wh // 2 - wt), wk, f_date, "red")

    # 标题底部分隔线（2px 实线）
    cv.line([(MARGIN, HEADER_H - 3), (W - MARGIN - 1, HEADER_H - 3)], "black", width=2)

    # ---- 列表主体区域 ----
    body_top, body_bot = HEADER_H, H - FOOTER_H - 2
    if not items:
        _draw_empty_state(cv, body_top, body_bot)
    else:
        placed, hidden = layout_items(items, f_text, body_bot - body_top)
        y = body_top
        for n, (it, lines) in enumerate(placed):
            if n:
                cv.hline_dotted(y, TEXT_X, W - MARGIN - 1, "black", step=3)
            y += ROW_PAD
            done, imp = it["done"], it["important"]
            row_h = len(lines) * LINE_H
            if imp and not done:
                # 左侧 3px 红色强调竖条（覆盖整条待办文字高度）
                cv.rect((MARGIN, y + 3, MARGIN + ACCENT_W - 1, y + row_h - 3), "red", fill=True)
            _draw_checkbox(cv, BOX_X, y + (LINE_H - BOX) // 2, done, imp)
            color = "red" if imp and not done else "black"
            cur_font = f_imp if imp and not done else f_text
            y_off = _line_y_offset(cur_font, LINE_H)
            for k, ln in enumerate(lines):
                ty = y + k * LINE_H
                cv.text((TEXT_X, ty + y_off), ln, cur_font, color)
                if done:
                    sy = ty + LINE_H // 2
                    cv.hline_dotted(sy, TEXT_X - 1, TEXT_X + _text_width(cur_font, ln) + 1, "black", step=2)
            if imp and not done:
                _draw_star(cv, W - MARGIN - 5, y + LINE_H // 2, "red")
            y += row_h + ROW_PAD
        if hidden:
            cv.hline_dotted(y, TEXT_X, W - MARGIN - 1, "black", step=3)
            ml, mt, _, mh = _text_bbox_size(f_more, f"+{hidden} MORE")
            cv.text((TEXT_X - ml, y + ROW_PAD + (LINE_H - mh) // 2 - mt), f"+{hidden} MORE", f_more, "black")

    # ---- 底部状态栏：极细点线 + 剩余/重要统计 + 极简进度条 ----
    fy = H - FOOTER_H
    cv.hline_dotted(fy, MARGIN, W - MARGIN - 1, "black", step=2)

    mid_y = fy + (FOOTER_H + 1) // 2
    if not items:
        s = "READY · 0 ITEMS"
        sl, st, _, sh = _text_bbox_size(f_status, s)
        cv.text((MARGIN - sl, mid_y - sh // 2 - st), s, f_status, "black")
    elif left_n == 0:
        s1 = "ALL DONE"
        s2 = f" · {total_n} COMPLETED"
        l1, t1, w1, h1 = _text_bbox_size(f_status, s1)
        l2, t2, _, h2 = _text_bbox_size(f_status, s2)
        cv.text((MARGIN - l1, mid_y - h1 // 2 - t1), s1, f_status, "red")
        cv.text((MARGIN + w1 + 2 - l2, mid_y - h2 // 2 - t2), s2, f_status, "black")
    else:
        s1 = f"{left_n} LEFT"
        l1, t1, w1, h1 = _text_bbox_size(f_status, s1)
        cv.text((MARGIN - l1, mid_y - h1 // 2 - t1), s1, f_status, "black")
        if urgent_n:
            sep = " · "
            s2 = f"{urgent_n} URGENT"
            ls, ts, ws, hs = _text_bbox_size(f_status, sep)
            l2, t2, _, h2 = _text_bbox_size(f_status, s2)
            sx = MARGIN + w1 + 3
            cv.text((sx - ls, mid_y - hs // 2 - ts), sep, f_status, "black")
            cv.text((sx + ws + 3 - l2, mid_y - h2 // 2 - t2), s2, f_status, "red")

    # 右侧极简进度条 + 百分比
    if total_n:
        bar_w, bar_h = 74, 7
        bx1 = W - MARGIN - 1
        bx0 = bx1 - bar_w + 1
        by0 = mid_y - bar_h // 2
        by1 = by0 + bar_h - 1
        cv.rect((bx0, by0, bx1, by1), "black", width=1)
        fill_w = round((bar_w - 2) * done_n / total_n)
        if fill_w > 0:
            bar_color = "red" if done_n == total_n else "black"
            cv.rect((bx0 + 1, by0 + 1, bx0 + fill_w, by1 - 1), bar_color, fill=True)
        pct = f"{round(done_n * 100 / total_n)}%"
        pl, pt, pw, ph = _text_bbox_size(f_status, pct)
        cv.text((bx0 - 6 - pw - pl, mid_y - ph // 2 - pt), pct, f_status, "black")

    return cv.planes_1bit()


def to_rgb(black: Image.Image, red: Image.Image) -> Image.Image:
    """两个平面 -> 预览用的 RGB 图（白底、黑、红；红色优先）。"""
    img = Image.new("RGB", (W, H), (255, 255, 255))
    img.paste((0, 0, 0), mask=black)
    img.paste((200, 20, 20), mask=red)
    return img


def to_ppm(img: Image.Image) -> bytes:
    rgb = img.convert("RGB")
    return b"P6\n%d %d\n255\n" % rgb.size + rgb.tobytes()


def pack_plane(img: Image.Image) -> bytes:
    """"1" 图 -> 每像素 1 位、按行、高位在前、1 = 有墨（Pillow 的 "1" 模式里白 = 1，正好是有墨）。"""
    data = img.tobytes()
    if len(data) != PLANE_BYTES:
        raise ValueError(f"plane is {len(data)} bytes, expected {PLANE_BYTES}")
    return data


# ---------------------------------------------------------------------------
# 3. PackBits 压缩 + 分块
# ---------------------------------------------------------------------------
def packbits_encode(data: bytes) -> bytes:
    """标准 PackBits：控制字节 n；0..127 = 后面 n+1 个原样字节；129..255 = 把后面 1 个字节重复 257-n 次（2..128 次）；
    128 不用。3 个及以上相同字节才编成重复，较短的相同字节混在原样字节里（和大多数实现一样）。"""
    out = bytearray()
    i, n = 0, len(data)
    lit_start = 0

    def flush(end: int) -> None:
        s = lit_start
        while s < end:
            k = min(128, end - s)
            out.append(k - 1)
            out.extend(data[s:s + k])
            s += k

    while i < n:
        j = i + 1
        while j < n and data[j] == data[i] and j - i < 128:
            j += 1
        run = j - i
        if run >= 3:
            flush(i)
            out.append(257 - run)
            out.append(data[i])
            i = lit_start = j
        else:
            i = j
    flush(n)
    return bytes(out)


def packbits_decode(data: bytes, expected: int | None = None) -> bytes:
    """packbits_encode 的逆运算（测试和自检用；格式不对抛 ValueError）。"""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        c = data[i]
        i += 1
        if c < 128:
            if i + c + 1 > n:
                raise ValueError("truncated literal run")
            out += data[i:i + c + 1]
            i += c + 1
        elif c > 128:
            if i >= n:
                raise ValueError("truncated repeat run")
            out += bytes([data[i]]) * (257 - c)
            i += 1
    if expected is not None and len(out) != expected:
        raise ValueError(f"decoded {len(out)} bytes, expected {expected}")
    return bytes(out)


def compress_planes(black: Image.Image, red: Image.Image) -> bytes:
    """黑平面的 PackBits 流紧接着红平面的 PackBits 流（各自独立，各自解出 15000 字节）。"""
    comp = packbits_encode(pack_plane(black)) + packbits_encode(pack_plane(red))
    if len(comp) > MAX_COMPRESSED:
        raise ValueError(f"compressed image too big ({len(comp)} > {MAX_COMPRESSED})")
    return comp


def crc32(data: bytes) -> int:
    return zlib.crc32(data) & 0xFFFFFFFF


def build_frames(comp: bytes, img_id: str = IMG_ID, chunk: int = CHUNK_RAW) -> list[dict]:
    """压缩后的字节 -> [img_begin, img_chunk..., img_end]。"""
    frames = [{"v": 2, "type": "img_begin", "id": img_id, "size": len(comp), "crc": crc32(comp)}]
    for off in range(0, len(comp), chunk):
        frames.append({"v": 2, "type": "img_chunk", "id": img_id, "off": off,
                       "d": base64.b64encode(comp[off:off + chunk]).decode("ascii")})
    frames.append({"v": 2, "type": "img_end", "id": img_id})
    return frames


def push_frames(items: list[dict], now: datetime | None = None, refresh: bool = True) -> tuple[list[dict], Image.Image]:
    """待办 -> (要依次发给板子的消息，refresh 时含最后的 refresh_now；预览图)。"""
    black, red = render_todo(items, now)
    frames = build_frames(compress_planes(black, red))
    return (frames + [refresh_now_msg()] if refresh else frames), to_rgb(black, red)


# ---------------------------------------------------------------------------
# 页面切换 / 立即刷新
# ---------------------------------------------------------------------------
PAGES = (("auto", "自动"), ("dash", "仪表盘"), ("weather", "天气"), ("todo", "待办"), ("studio", "画布"))
PAGE_KEYS = tuple(k for k, _ in PAGES)


from dash_image import IMAGE_MODE_FW, fw_supports_image_mode, image_source, parse_fw, wire_page  # noqa: E402,F401


def page_msg(page: str, fw_version=None) -> dict:
    """page 消息；fw_version 已知且 >= 1.9.0 时按整图模式映射（见 dash_image.wire_page）。"""
    if page not in PAGE_KEYS:
        raise ValueError(f"unknown page {page!r}")
    return {"v": 2, "type": "page", "p": wire_page(page, fw_version)}


def refresh_now_msg() -> dict:
    return {"v": 2, "type": "refresh_now"}
