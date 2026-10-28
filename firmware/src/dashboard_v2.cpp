#include "dashboard_v2.h"

#include <stdio.h>
#include <string.h>

#include "dither.h"

using namespace dash;

namespace dashv2 {
namespace {

constexpr uint16_t BLACK = 0x0000;
constexpr uint16_t WHITE = 0xFFFF;

// ---- Fonts (P-42 §2: two Helvetica families, Logisoso only for 2 numbers)
const uint8_t* const F_R8 = u8g2_font_helvR08_tf;
const uint8_t* const F_B8 = u8g2_font_helvB08_tf;
const uint8_t* const F_R10 = u8g2_font_helvR10_tf;
const uint8_t* const F_B10 = u8g2_font_helvB10_tf;
const uint8_t* const F_B12 = u8g2_font_helvB12_tf;
const uint8_t* const F_BIG28 = u8g2_font_logisoso28_tr;
const uint8_t* const F_BIG20 = u8g2_font_logisoso20_tr;

// ---- Layout (pixels, y = text baseline unless noted)
constexpr int HDR_H = 24;
constexpr int COL_L0 = 6, COL_L1 = 193;    // left column  (188 wide)
constexpr int COL_R0 = 206, COL_R1 = 393;  // right column (188 wide)
constexpr int VSEP_X = 199;

constexpr int TOTAL_TITLE = 36, TOTAL_BIG = 66, SEP1 = 71;
constexpr int QUOTA_TITLE = 82, QUOTA_TOP = 88, QUOTA_BOTTOM = 206, SEP2 = 208;
constexpr int MODELS_TITLE = 221, MODELS_FIRST = 235, MODELS_PITCH = 14;

constexpr int ACT_TITLE = 36, HEAT_X = COL_R0, HEAT_Y = 40, CELL = 6, CELL_PITCH = 7, MONTHS_BASE = 98;
constexpr int TREND_TITLE = 112, CHART_X = COL_R0, CHART_W = 188, CHART_Y0 = 118, CHART_Y1 = 187, DATES_BASE = 199;
constexpr int SEP3 = 204;
constexpr int TODAY_TITLE = 216, TODAY_TOK = 232, TODAY_COST = 248, TODAY_TM = 292, TODAY_RIGHT = 282;

constexpr int MOUSE_X = 290, MOUSE_Y = 236, MOUSE_W = 104, MOUSE_H = 58;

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
// Header
// ---------------------------------------------------------------------
void drawHeader(Painter& p, const Top& t, bool online) {
  p.g.fillRect(0, 0, WIDTH, HDR_H, BLACK);
  int base = (HDR_H + p.asc(F_B12)) / 2;
  const char* time = (t.got && t.st != ST_NA) ? orDash(t.time) : "--";
  p.text(F_B12, 6, base, time, WHITE);
  if (online) {
    p.right(F_B12, WIDTH - 6, base, "ONLINE", WHITE);
  } else {
    // Badge so OFFLINE stands out: accent on a three-colour panel, inverted on B/W.
    const char* s = "OFFLINE";
    int pad = 6;
    int bw = p.width(F_B12, s) + pad * 2;
    int bx = WIDTH - 3 - bw;
    p.g.fillRect(bx, 2, bw, HDR_H - 4, p.style.tri ? p.style.accent : WHITE);
    p.text(F_B12, bx + pad, base, s, p.style.tri ? WHITE : BLACK);
  }
}

// ---------------------------------------------------------------------
// Left column
// ---------------------------------------------------------------------
void drawTotal(Painter& p, const Top& t) {
  bool stale = t.got && t.st == ST_STALE;
  p.title(COL_L0, COL_L1, TOTAL_TITLE, "TOTAL TOKENS", nullptr, stale);
  bool have = t.got && t.st != ST_NA;
  p.text(F_BIG28, COL_L0, TOTAL_BIG, have ? orDash(t.totalTok) : "--");
  p.right(F_B12, COL_L1, TOTAL_BIG, have ? orDash(t.totalCost) : "--");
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
  const int HH = 12, IH = 10;  // header row (helvB10), item row (helvR08)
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
  }
}

void drawModels(Painter& p, const Models& m) {
  p.title(COL_L0, COL_L1, MODELS_TITLE, "MODELS", nullptr, m.got && m.st == ST_STALE);
  if (!m.got || m.st == ST_NA) {
    p.placeholder(COL_L0, MODELS_TITLE + 6, COL_L1 - COL_L0 + 1, 80, m.got ? "--" : "NO DATA", false);
    return;
  }
  for (int i = 0; i < m.n; i++) {
    const ModelRow& r = m.m[i];
    int b = MODELS_FIRST + i * MODELS_PITCH;
    p.text(F_R10, COL_L0, b, orDash(r.name));
    p.right(F_B10, 168, b, orDash(r.tok));
    char pct[8];
    if (r.pct >= 0) snprintf(pct, sizeof(pct), "%d%%", r.pct);
    else snprintf(pct, sizeof(pct), "--");
    p.right(F_R8, COL_L1, b, pct);
  }
}

// ---------------------------------------------------------------------
// Right column
// ---------------------------------------------------------------------
const char* const MONTHS[12] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};

// Unknown day: an empty little square (1 px outline only).
void drawUnknownCell(Adafruit_GFX& g, int x, int y) { g.drawRect(x, y, CELL, CELL, BLACK); }

void drawHeatGrid(Painter& p, const Heat& h) {
  for (int i = 0; i < HEAT_DAYS; i++) {
    int col = i / HEAT_ROWS, row = i % HEAT_ROWS;
    int x = HEAT_X + col * CELL_PITCH, y = HEAT_Y + row * CELL_PITCH;
    uint8_t v = h.days[i];
    if (v == UNKNOWN) drawUnknownCell(p.g, x, y);
    else dither::fillRect(p.g, x, y, CELL, CELL, v, BLACK);
  }
  // Month labels at the first column of each new month.
  if (!h.start.valid()) return;
  int lastLabel = -100;
  int prevMonth = -1;
  int firstChange = -1;
  for (int c = 0; c < HEAT_COLS; c++) {
    int m = addDays(h.start, c * HEAT_ROWS).m;
    if (prevMonth >= 0 && m != prevMonth && firstChange < 0) firstChange = c;
    prevMonth = m;
  }
  prevMonth = -1;
  for (int c = 0; c < HEAT_COLS; c++) {
    int m = addDays(h.start, c * HEAT_ROWS).m;
    bool label = (c == 0) ? (firstChange >= 3 || firstChange < 0) : (m != prevMonth);
    prevMonth = m;
    if (!label || c - lastLabel < 3) continue;
    const char* name = MONTHS[(m - 1) % 12];
    int x = HEAT_X + c * CELL_PITCH;
    if (x + p.width(F_R8, name) > COL_R1 + 1) x = COL_R1 + 1 - p.width(F_R8, name);
    p.text(F_R8, x, MONTHS_BASE, name);
    lastLabel = c;
  }
}

void drawHeat(Painter& p, const Heat& h) {
  bool stale = h.got && h.st == ST_STALE;
  bool live = h.got && h.st != ST_NA;
  char note[24];
  const char* noteP = nullptr;
  if (live) {
    if (h.active30 >= 0) snprintf(note, sizeof(note), "30d active %d", h.active30);
    else snprintf(note, sizeof(note), "30d active --");
    noteP = note;
  }
  p.title(COL_R0, COL_R1, ACT_TITLE, "ACTIVITY", noteP, stale);
  const int gw = HEAT_COLS * CELL_PITCH - 1, gh = HEAT_ROWS * CELL_PITCH - 1;
  if (!live || !h.hasDays) {
    p.placeholder(HEAT_X, HEAT_Y, gw, gh, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }
  drawHeatGrid(p, h);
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

  int known = 0;
  if (live && h.hasTrend)
    for (int i = 0; i < HEAT_DAYS; i++)
      if (h.trend[i] != UNKNOWN) known++;
  const int ch = CHART_Y1 - CHART_Y0 + 1;
  if (known == 0) {
    p.placeholder(CHART_X, CHART_Y0, CHART_W, ch, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }

  // Point i -> pixel. The 2 px line occupies y..y+1; value 0 sits just above
  // the baseline, 63 touches the top of the chart.
  auto px = [](int i) { return CHART_X + i * (CHART_W - 1) / (HEAT_DAYS - 1); };
  auto py = [](int v) { return (CHART_Y1 - 2) - v * (ch - 3) / 63; };
  auto column = [&](int x, int lo, int hi) {  // line from lo..hi (+1 px thick), fill below
    p.g.drawFastVLine(x, lo, hi - lo + 2, BLACK);
    if (hi + 2 < CHART_Y1) dither::fillRect(p.g, x, hi + 2, 1, CHART_Y1 - (hi + 2), 1, BLACK);
  };

  for (int i = 0; i < HEAT_DAYS; i++) {
    if (h.trend[i] == UNKNOWN) continue;
    bool nextKnown = i + 1 < HEAT_DAYS && h.trend[i + 1] != UNKNOWN;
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

  // Dates under the chart: start, middle, end.
  if (h.start.valid()) {
    Ymd mid = addDays(h.start, (HEAT_DAYS - 1) / 2);
    char a[8], b[8], c[8];
    snprintf(a, sizeof(a), "%02d-%02d", h.start.m, h.start.d);
    snprintf(b, sizeof(b), "%02d-%02d", mid.m, mid.d);
    snprintf(c, sizeof(c), "%02d-%02d", h.end.m, h.end.d);
    p.text(F_R8, COL_R0, DATES_BASE, a);
    p.center(F_R8, CHART_X + CHART_W / 2, DATES_BASE, b);
    p.right(F_R8, COL_R1, DATES_BASE, c);
  }
}

void drawToday(Painter& p, const Top& t) {
  p.title(COL_R0, TODAY_RIGHT, TODAY_TITLE, "TODAY", nullptr, t.got && t.st == ST_STALE);
  bool have = t.got && t.st != ST_NA;
  p.text(F_B12, COL_R0, TODAY_TOK, have ? orDash(t.todayTok) : "--");
  p.text(F_B12, COL_R0, TODAY_COST, have ? orDash(t.todayCost) : "--");
  p.text(F_R8, COL_R0, TODAY_TM, have ? orDash(t.tm) : "--");
}

// Battery outline 32x16 + 3 px nub; inner fill (28 px) follows pct.
void drawBattery(Painter& p, int x, int y, int pct, bool alert) {
  uint16_t line = alert ? p.style.accent : BLACK;  // low battery: outline in accent too
  p.g.drawRect(x, y, 32, 16, line);
  p.g.fillRect(x + 32, y + 4, 3, 8, line);
  if (pct <= 0) return;
  int fw = (28 * pct + 50) / 100;
  if (fw < 1) fw = 1;
  p.g.fillRect(x + 2, y + 2, fw, 12, alert ? p.style.accent : BLACK);
}

void drawMouse(Painter& p, const Mouse& m) {
  p.g.drawRect(MOUSE_X, MOUSE_Y, MOUSE_W, MOUSE_H, BLACK);
  const int ix = MOUSE_X + 6, ir = MOUSE_X + MOUSE_W - 6;
  p.text(F_B8, ix, MOUSE_Y + 12, "MOUSE");
  if (m.got && m.st == ST_STALE) p.staleTag(ir, MOUSE_Y + 12);

  bool off = m.got && m.st == ST_OFF;
  bool na = m.got && m.st == ST_NA;
  int pct = (m.got && !off && !na) ? m.pct : -1;
  bool alert = m.got && m.st == ST_OK && pct >= 0 && pct <= 15;

  drawBattery(p, ix, MOUSE_Y + 18, pct, alert);

  // Big number right of the battery: "78" + small "%"
  const int by = MOUSE_Y + 36;  // baseline
  char num[8];
  if (pct >= 0) snprintf(num, sizeof(num), "%d", pct);
  else snprintf(num, sizeof(num), "--");
  int pw = p.width(F_B10, "%");
  p.right(F_B10, ir, by, "%");
  p.right(F_BIG20, ir - pw - 1, by, num);

  // Status line: OFF / N/A / CHG / last report time.
  const char* status;
  if (!m.got) status = "NO DATA";
  else if (off) status = "OFF";
  else if (na) status = "N/A";
  else if (m.chg && m.st == ST_OK) status = "CHG";
  else status = orDash(m.at);
  p.text(F_R8, ix, MOUSE_Y + MOUSE_H - 6, status);
}

}  // namespace

void draw(Adafruit_GFX& g, U8G2_FOR_ADAFRUIT_GFX& u, const Dash& d, bool online, const Style& style) {
  Painter p{g, u, style};
  drawHeader(p, d.top, online);

  // Separators between blocks (50 % dither, never under text).
  dither::vLine(g, VSEP_X, HDR_H + 2, HEIGHT - HDR_H - 4, BLACK);
  dither::hLine(g, COL_L0, SEP1, COL_L1 - COL_L0 + 1, BLACK);
  dither::hLine(g, COL_L0, SEP2, COL_L1 - COL_L0 + 1, BLACK);
  dither::hLine(g, COL_R0, SEP3, COL_R1 - COL_R0 + 1, BLACK);

  drawTotal(p, d.top);
  drawQuota(p, d.quota);
  drawModels(p, d.models);
  drawHeat(p, d.heat);
  drawTrend(p, d.heat);
  drawToday(p, d.top);
  drawMouse(p, d.mouse);
}

}  // namespace dashv2
