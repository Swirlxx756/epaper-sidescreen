#include "dashboard_v2.h"

#include <stdio.h>
#include <string.h>

#include "dither.h"

using namespace dash;

namespace dashv2 {
namespace {

constexpr uint16_t BLACK = 0x0000;
constexpr uint16_t WHITE = 0xFFFF;

// ---- Fonts: Helvetica for text and normal numbers, Logisoso for the total only
const uint8_t* const F_R8 = u8g2_font_helvR08_tf;
const uint8_t* const F_B8 = u8g2_font_helvB08_tf;
const uint8_t* const F_R10 = u8g2_font_helvR10_tf;
const uint8_t* const F_B10 = u8g2_font_helvB10_tf;
const uint8_t* const F_BIG28 = u8g2_font_logisoso28_tr;

// ---- Layout (pixels, y = text baseline unless noted)
constexpr int HDR_H = 20;
constexpr int COL_L0 = 6, COL_L1 = 193;    // left column  (188 wide)
constexpr int COL_R0 = 206, COL_R1 = 393;  // right column (188 wide)
constexpr int VSEP_X = 199;

// Left: USAGE (total + today) -> QUOTA
constexpr int USAGE_TITLE = 34, USAGE_BIG = 65, USAGE_TODAY = 82, SEP_L1 = 88;
constexpr int QUOTA_TITLE = 101, QUOTA_TOP = 105, QUOTA_BOTTOM = 298;

// Right: ACTIVITY (30-day calendar) -> TREND -> MODELS
constexpr int ACT_TITLE = 34, WEEKDAY_BASE = 47;
constexpr int CAL_Y = 51, CAL_COL_PITCH = 27, CAL_ROW_PITCH = 14, CELL_W = 24, CELL_H = 11, CAL_ROWS = 6;
constexpr int SEP_R1 = 138;
constexpr int TREND_TITLE = 150, CHART_X = COL_R0, CHART_W = 188, CHART_Y0 = 155, CHART_Y1 = 194, DATES_BASE = 206;
constexpr int SEP_R2 = 211;
constexpr int MODELS_TITLE = 223, MODELS_FIRST = 238, MODELS_PITCH = 14;

const char* orDash(const char* s) { return (s && *s) ? s : "--"; }

// ---- Painter: text helpers bound to one canvas
struct Painter {
  Adafruit_GFX& g;
  U8G2_FOR_ADAFRUIT_GFX& u;
  Style style;

  int asc(const uint8_t* f) {
    u.setFont(f);
    return u.getFontAscent();
  }
  int width(const uint8_t* f, const char* s) {
    u.setFont(f);
    return u.getUTF8Width(s);
  }
  void text(const uint8_t* f, int x, int y, const char* s, uint16_t fg = BLACK) {
    u.setFont(f);
    u.setFontMode(1);  // transparent; u8g2 resets the mode on every setFont(), so set it here
    u.setForegroundColor(fg);
    u.drawUTF8(x, y, s);
  }
  void right(const uint8_t* f, int xr, int y, const char* s, uint16_t fg = BLACK) {
    text(f, xr - width(f, s), y, s, fg);
  }
  void center(const uint8_t* f, int xm, int y, const char* s, uint16_t fg = BLACK) {
    text(f, xm - width(f, s) / 2, y, s, fg);
  }

  // Small inverted label that ends at xRight; returns its left edge.
  int staleTag(int xRight, int base) {
    const char* s = "STALE";
    int a = asc(F_B8);
    int bw = width(F_B8, s) + 5;
    int bx = xRight - bw + 1;
    g.fillRect(bx, base - a - 1, bw, a + 3, BLACK);
    text(F_B8, bx + 2, base, s, WHITE);
    return bx;
  }

  // Block title: LABEL on the left; optional small note at the right edge;
  // STALE tag just left of the note (or at the right edge without a note).
  void title(int x, int xRight, int base, const char* label, const char* note, bool stale) {
    text(F_B8, x, base, label);
    int edge = xRight;
    if (note) {
      right(F_R8, xRight, base, note);
      edge = xRight - width(F_R8, note) - 5;
    }
    if (stale) staleTag(edge, base);
  }

  // Centered message in a frame, e.g. NO DATA.
  void placeholder(int x, int y, int w, int h, const char* msg, bool frame) {
    if (frame) g.drawRect(x, y, w, h, BLACK);
    center(F_B8, x + w / 2, y + h / 2 + asc(F_B8) / 2, msg);
  }
};

// Worst of two states for alert / stale decisions (na > stale > ok).
St worse(St a, St b) {
  auto rank = [](St s) { return s == ST_OK ? 0 : s == ST_STALE ? 1 : 2; };
  return rank(a) >= rank(b) ? a : b;
}

// ---------------------------------------------------------------------
// Top bar (20 px): time | data time | mouse battery | connection icon
// ---------------------------------------------------------------------

// Small battery on the black bar: 20x10 outline + 2 px nub, fill follows pct
// (pct < 0: hollow). `ink` is the line / fill colour.
void drawBarBattery(Painter& p, int x, int y, int pct, uint16_t ink) {
  p.g.drawRect(x, y, 20, 10, ink);
  p.g.fillRect(x + 20, y + 3, 2, 4, ink);
  if (pct <= 0) return;
  int fw = (16 * pct + 50) / 100;
  if (fw < 1) fw = 1;
  p.g.fillRect(x + 2, y + 2, fw, 6, ink);
}

void drawMouseStatus(Painter& p, const Mouse& m, int xRight, int base) {
  bool off = m.got && m.st == ST_OFF;
  bool na = m.got && m.st == ST_NA;
  int pct = (m.got && !off && !na) ? m.pct : -1;
  bool alert = m.got && m.st == ST_OK && pct >= 0 && pct <= 15;

  char txt[8];
  if (pct >= 0) snprintf(txt, sizeof(txt), "%d%%", pct);
  else snprintf(txt, sizeof(txt), "--");
  int tw = p.width(F_B8, txt);
  int iconX = xRight - tw - 4 - 22;  // battery incl. nub is 22 px wide
  int left = iconX;

  // Low battery: a badge behind icon and number (accent on a three-colour
  // panel, white on B/W), content in the opposite colour.
  uint16_t ink = WHITE;
  if (alert) {
    left = iconX - 4;
    p.g.fillRect(left, 2, xRight - left + 4, HDR_H - 4, p.style.tri ? p.style.accent : WHITE);
    if (!p.style.tri) ink = BLACK;
  }
  drawBarBattery(p, iconX, 5, pct, ink);
  p.right(F_B8, xRight, 14, txt, ink);

  // Extra state to the left: STALE tag, or CHG while charging.
  int xr = left - 6;
  if (m.got && m.st == ST_STALE) {
    const char* s = "STALE";
    int bw = p.width(F_B8, s) + 5;
    p.g.fillRect(xr - bw + 1, 4, bw, 12, WHITE);
    p.text(F_B8, xr - bw + 3, 14, s, BLACK);
  } else if (m.got && m.st == ST_OK && m.chg) {
    p.right(F_B8, xr, 14, "CHG", WHITE);
  }
}

// Connection icon at the far right: online = solid dot in a ring (white);
// offline = accent block (white on B/W) with a cross.
void drawConnection(Painter& p, bool online) {
  const int cx = 386, cy = HDR_H / 2;
  if (online) {
    p.g.fillCircle(cx, cy, 3, WHITE);
    p.g.drawCircle(cx, cy, 6, WHITE);
  } else {
    p.g.fillRect(cx - 11, 1, 24, HDR_H - 2, p.style.tri ? p.style.accent : WHITE);
    uint16_t ink = p.style.tri ? WHITE : BLACK;
    for (int d = 0; d < 2; d++) {  // two 1 px diagonals side by side = 2 px strokes
      p.g.drawLine(cx - 4 + d, cy - 4, cx + 4 + d, cy + 4, ink);
      p.g.drawLine(cx - 4 + d, cy + 4, cx + 4 + d, cy - 4, ink);
    }
  }
}

void drawHeader(Painter& p, const Top& t, bool online, const Mouse& m) {
  p.g.fillRect(0, 0, WIDTH, HDR_H, BLACK);
  bool have = t.got && t.st != ST_NA;
  p.text(F_B10, 6, 15, have ? orDash(t.time) : "--", WHITE);
  if (have && t.tm[0]) p.center(F_R8, 160, 14, t.tm, WHITE);
  drawMouseStatus(p, m, 366, 14);
  drawConnection(p, online);
}

// ---------------------------------------------------------------------
// Left column
// ---------------------------------------------------------------------
void drawUsage(Painter& p, const Top& t) {
  bool stale = t.got && t.st == ST_STALE;
  p.title(COL_L0, COL_L1, USAGE_TITLE, "USAGE", nullptr, stale);
  bool have = t.got && t.st != ST_NA;
  p.text(F_BIG28, COL_L0, USAGE_BIG, have ? orDash(t.totalTok) : "--");
  p.right(F_B10, COL_L1, USAGE_BIG, have ? orDash(t.totalCost) : "--");
  // Today: label, tokens, cost on one row.
  p.text(F_B8, COL_L0, USAGE_TODAY, "TODAY");
  p.text(F_B10, COL_L0 + 42, USAGE_TODAY, have ? orDash(t.todayTok) : "--");
  p.right(F_B10, COL_L1, USAGE_TODAY, have ? orDash(t.todayCost) : "--");
}

// One quota bar: frame, remaining part solid (or accent when alerting), used
// part 12.5 % dither. left < 0 -> frame only.
void drawBar(Painter& p, int x, int y, int w, int h, int left, bool alert) {
  // On alert the outline is accent too, so the bar is still visible at 0 %.
  p.g.drawRect(x, y, w, h, alert ? p.style.accent : BLACK);
  if (left < 0) return;
  int iw = w - 2, ih = h - 2;
  int rem = (iw * left + 50) / 100;  // rounded
  if (left > 0 && rem == 0) rem = 1;
  if (rem > 0) p.g.fillRect(x + 1, y + 1, rem, ih, alert ? p.style.accent : BLACK);
  if (rem < iw) dither::fillRect(p.g, x + 1 + rem, y + 1, iw - rem, ih, 1, BLACK);
}

// Quota rows have fixed heights that fit the fonts; whatever does not fit in
// the block is dropped, never squeezed (a provider is shown only if its
// header row and at least its first item row fit).
void drawQuota(Painter& p, const Quota& q) {
  p.title(COL_L0, COL_L1, QUOTA_TITLE, "QUOTA", nullptr, q.got && q.st == ST_STALE);
  int areaH = QUOTA_BOTTOM - QUOTA_TOP;
  if (!q.got || q.st == ST_NA) {
    p.placeholder(COL_L0, QUOTA_TOP, COL_L1 - COL_L0 + 1, areaH, q.got ? "--" : "NO DATA", false);
    return;
  }
  const int HH = 14, IH = 12;  // header row (helvB10), item row (helvR08)
  const int BAR_H = 6;
  const int barX = COL_L0 + 28, barW = 66;
  const int pctR = barX + barW + 30, rstR = COL_L1;

  int y = QUOTA_TOP;
  for (int i = 0; i < q.n; i++) {
    const QProvider& pr = q.p[i];
    bool na = pr.st == ST_NA;
    int items = na ? 0 : pr.nItems;
    // Header row needs room; a provider with items needs its first item row too.
    if (y + HH + (items > 0 ? IH : 0) > QUOTA_BOTTOM) break;
    St eff = worse(q.st, pr.st);

    // Header row: NAME plan [STALE]            balance
    int hb = y + HH - 2;
    p.text(F_B10, COL_L0, hb, orDash(pr.name));
    int x = COL_L0 + p.width(F_B10, orDash(pr.name)) + 5;
    if (pr.plan[0]) {
      p.text(F_R8, x, hb, pr.plan);
      x += p.width(F_R8, pr.plan) + 5;
    }
    if (pr.st == ST_STALE && q.st == ST_OK) p.staleTag(x + p.width(F_B8, "STALE") + 4, hb);
    if (pr.bal[0] && !na) p.right(F_B10, COL_L1, hb, pr.bal);
    else if (na || (items == 0)) p.right(F_B10, COL_L1, hb, "--");
    y += HH;

    for (int r = 0; r < items; r++) {
      if (y + IH > QUOTA_BOTTOM) break;
      int b = y + IH - 2;
      const QItem& it = pr.items[r];
      p.text(F_R8, COL_L0, b, orDash(it.label));
      bool alert = it.left >= 0 && it.left <= 10 && eff == ST_OK;
      drawBar(p, barX, b - BAR_H + 1, barW, BAR_H, it.left, alert);
      char pct[8];
      if (it.left >= 0) snprintf(pct, sizeof(pct), "%d%%", it.left);
      else snprintf(pct, sizeof(pct), "--");
      p.right(F_B8, pctR, b, pct);
      if (it.reset[0]) p.right(F_R8, rstR, b, it.reset);
      y += IH;
    }
    y += 4;  // gap between providers
  }
}

// ---------------------------------------------------------------------
// Right column
// ---------------------------------------------------------------------

// Calendar: 7 columns Monday..Sunday, one row per week, day 0 placed by its
// weekday. Cell = dither level of the day (0 blank, 1..5 dither), unknown =
// 1 px outline. Today (the last day) gets an extra outline around its cell.
void drawCalendar(Painter& p, const Heat& h) {
  static const char* const WD[7] = {"M", "T", "W", "T", "F", "S", "S"};
  if (h.start.valid())
    for (int c = 0; c < 7; c++) p.center(F_R8, COL_R0 + c * CAL_COL_PITCH + CELL_W / 2, WEEKDAY_BASE, WD[c]);
  for (int i = 0; i < h.n; i++) {
    int slot = h.slot(i);
    int col = slot % 7, row = slot / 7;
    if (row >= CAL_ROWS) break;
    int x = COL_R0 + col * CAL_COL_PITCH, y = CAL_Y + row * CAL_ROW_PITCH;
    uint8_t v = h.days[i];
    if (v == UNKNOWN) p.g.drawRect(x, y, CELL_W, CELL_H, BLACK);
    else dither::fillRect(p.g, x, y, CELL_W, CELL_H, v, BLACK);
    if (i == h.n - 1) p.g.drawRect(x - 2, y - 2, CELL_W + 4, CELL_H + 4, BLACK);
  }
}

void drawHeat(Painter& p, const Heat& h) {
  bool stale = h.got && h.st == ST_STALE;
  bool live = h.got && h.st != ST_NA;
  char note[24];
  const char* noteP = nullptr;
  if (live) {
    if (h.active30 >= 0) snprintf(note, sizeof(note), "%d/%d", h.active30, h.n ? h.n : 30);
    else snprintf(note, sizeof(note), "--");
    noteP = note;
  }
  p.title(COL_R0, COL_R1, ACT_TITLE, "ACTIVITY", noteP, stale);
  if (!live || !h.hasDays || h.n == 0) {
    p.placeholder(COL_R0, CAL_Y, COL_R1 - COL_R0 + 1, CAL_ROWS * CAL_ROW_PITCH - 3, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }
  drawCalendar(p, h);
}

// Trend line: 2 px line, 12.5 % dither below it, breaks at unknown days.
void drawTrend(Painter& p, const Heat& h) {
  bool stale = h.got && h.st == ST_STALE;
  bool live = h.got && h.st != ST_NA;
  char note[20];
  const char* noteP = nullptr;
  if (live) {
    snprintf(note, sizeof(note), "peak %s", orDash(h.peak));
    noteP = note;
  }
  p.title(COL_R0, COL_R1, TREND_TITLE, "TREND", noteP, stale);

  const int n = h.n;
  int known = 0;
  if (live && h.hasTrend)
    for (int i = 0; i < n; i++)
      if (h.trend[i] != UNKNOWN) known++;
  const int ch = CHART_Y1 - CHART_Y0 + 1;
  if (known == 0) {
    p.placeholder(CHART_X, CHART_Y0, CHART_W, ch, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }

  // Point i -> pixel. The 2 px line occupies y..y+1; value 0 sits just above
  // the baseline, 63 touches the top of the chart. Points are spread over the
  // whole width (n = 1: centred).
  auto px = [&](int i) { return n > 1 ? CHART_X + i * (CHART_W - 1) / (n - 1) : CHART_X + CHART_W / 2; };
  auto py = [&](int v) { return (CHART_Y1 - 2) - v * (ch - 3) / 63; };
  auto column = [&](int x, int lo, int hi) {  // line from lo..hi (+1 px thick), fill below
    p.g.drawFastVLine(x, lo, hi - lo + 2, BLACK);
    if (hi + 2 < CHART_Y1) dither::fillRect(p.g, x, hi + 2, 1, CHART_Y1 - (hi + 2), 1, BLACK);
  };

  for (int i = 0; i < n; i++) {
    if (h.trend[i] == UNKNOWN) continue;
    bool nextKnown = i + 1 < n && h.trend[i + 1] != UNKNOWN;
    int x0 = px(i), y0 = py(h.trend[i]);
    if (nextKnown) {
      int x1 = px(i + 1), y1 = py(h.trend[i + 1]);
      for (int x = x0; x < x1; x++) {
        int ya = y0 + (y1 - y0) * (x - x0) / (x1 - x0);
        int yb = y0 + (y1 - y0) * (x + 1 - x0) / (x1 - x0);
        column(x, ya < yb ? ya : yb, ya < yb ? yb : ya);
      }
    } else {
      bool prevKnown = i > 0 && h.trend[i - 1] != UNKNOWN;
      column(x0, y0, y0);
      if (!prevKnown) column(x0 + 1, y0, y0);  // isolated day: 2x2 dot
    }
  }
  p.g.drawFastHLine(CHART_X, CHART_Y1, CHART_W, BLACK);  // baseline

  // Dates under the chart: first day, middle, last day.
  if (h.start.valid()) {
    Ymd first = h.start, mid = addDays(h.start, (n - 1) / 2), last = addDays(h.start, n - 1);
    char a[8], b[8], c[8];
    snprintf(a, sizeof(a), "%02d-%02d", first.m, first.d);
    snprintf(b, sizeof(b), "%02d-%02d", mid.m, mid.d);
    snprintf(c, sizeof(c), "%02d-%02d", last.m, last.d);
    p.text(F_R8, COL_R0, DATES_BASE, a);
    if (n > 2) p.center(F_R8, CHART_X + CHART_W / 2, DATES_BASE, b);
    p.right(F_R8, COL_R1, DATES_BASE, c);
  }
}

void drawModels(Painter& p, const Models& m) {
  p.title(COL_R0, COL_R1, MODELS_TITLE, "MODELS", nullptr, m.got && m.st == ST_STALE);
  if (!m.got || m.st == ST_NA) {
    p.placeholder(COL_R0, MODELS_TITLE + 6, COL_R1 - COL_R0 + 1, 70, m.got ? "--" : "NO DATA", false);
    return;
  }
  for (int i = 0; i < m.n; i++) {
    const ModelRow& r = m.m[i];
    int b = MODELS_FIRST + i * MODELS_PITCH;
    p.text(F_R10, COL_R0, b, orDash(r.name));
    p.right(F_B10, COL_R1 - 26, b, orDash(r.tok));
    char pct[8];
    if (r.pct >= 0) snprintf(pct, sizeof(pct), "%d%%", r.pct);
    else snprintf(pct, sizeof(pct), "--");
    p.right(F_R8, COL_R1, b, pct);
  }
}

}  // namespace

void draw(Adafruit_GFX& g, U8G2_FOR_ADAFRUIT_GFX& u, const Dash& d, bool online, const Style& style) {
  Painter p{g, u, style};
  drawHeader(p, d.top, online, d.mouse);

  // Separators between blocks (50 % dither, never under text).
  dither::vLine(g, VSEP_X, HDR_H + 3, HEIGHT - HDR_H - 6, BLACK);
  dither::hLine(g, COL_L0, SEP_L1, COL_L1 - COL_L0 + 1, BLACK);
  dither::hLine(g, COL_R0, SEP_R1, COL_R1 - COL_R0 + 1, BLACK);
  dither::hLine(g, COL_R0, SEP_R2, COL_R1 - COL_R0 + 1, BLACK);

  drawUsage(p, d.top);
  drawQuota(p, d.quota);
  drawHeat(p, d.heat);
  drawTrend(p, d.heat);
  drawModels(p, d.models);
}

}  // namespace dashv2
