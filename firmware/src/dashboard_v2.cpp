#include "dashboard_v2.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "dither.h"
#include "diffuse.h"

using namespace dash;

namespace dashv2 {
namespace {

constexpr uint16_t BLACK = 0x0000;
constexpr uint16_t WHITE = 0xFFFF;

// ---- Fonts: Helvetica for text and normal numbers, Logisoso for the big number
const uint8_t* const F_R8 = u8g2_font_helvR08_tf;
const uint8_t* const F_B8 = u8g2_font_helvB08_tf;
const uint8_t* const F_R10 = u8g2_font_helvR10_tf;
const uint8_t* const F_B10 = u8g2_font_helvB10_tf;
// Big number candidates, largest first; the first one that fits the column is used.
const uint8_t* const F_BIG[4] = {u8g2_font_logisoso28_tr, u8g2_font_logisoso24_tr, u8g2_font_logisoso20_tr,
                                 u8g2_font_helvB14_tf};

// ---- Layout (pixels, y = text baseline unless noted). No top bar.
constexpr int COL_L0 = 6, COL_L1 = 193;    // left column  (188 wide)
constexpr int COL_R0 = 206, COL_R1 = 393;  // right column (188 wide)
constexpr int COL_W = 188;
constexpr int VSEP_X = 199;

// Left: TOKENS -> QUOTA, time in the bottom-left corner
constexpr int TOK_ROW1 = 15, TOK_BAND_TOP = 20, TOK_BAND_H = 30, TOK_ROW3 = 65, SEP_L1 = 72;
constexpr int QUOTA_TITLE = 85, QUOTA_TOP = 90, QUOTA_BOTTOM = 282, TIME_BASE = 296;

// Right: ACTIVITY (+ mouse + connection) -> TREND -> MODELS
constexpr int ACT_ROW = 15;
constexpr int HEAT_Y = 24, HEAT_H = 84, SEP_R1 = 113;
constexpr int TREND_TITLE = 125, CHART_X = COL_R0, CHART_W = COL_W, CHART_Y0 = 130, CHART_Y1 = 185, DATES_BASE = 197;
constexpr int SEP_R2 = 203;
constexpr int MODELS_TITLE = 215, MODELS_FIRST = 230, MODELS_PITCH = 14;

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
// Top row of the right column: mouse battery + connection icon
// ---------------------------------------------------------------------

// Battery 20x10 outline + 2 px nub; fill follows pct (pct < 0: hollow).
void drawBattery(Painter& p, int x, int y, int pct, uint16_t ink) {
  p.g.drawRect(x, y, 20, 10, ink);
  p.g.fillRect(x + 20, y + 3, 2, 4, ink);
  if (pct <= 0) return;
  int fw = (16 * pct + 50) / 100;
  if (fw < 1) fw = 1;
  p.g.fillRect(x + 2, y + 2, fw, 6, ink);
}

// Mouse: battery icon + percent, ending at xRight. Low battery = accent icon;
// stale = percent in an inverted box; charging = CHG left of the icon;
// off / na = hollow battery and "--".
void drawMouseStatus(Painter& p, const Mouse& m, int xRight, int base) {
  bool off = m.got && m.st == ST_OFF;
  bool na = m.got && m.st == ST_NA;
  int pct = (m.got && !off && !na) ? m.pct : -1;
  bool alert = m.got && m.st == ST_OK && pct >= 0 && pct <= 15;
  bool stale = m.got && m.st == ST_STALE;

  char txt[8];
  if (pct >= 0) snprintf(txt, sizeof(txt), "%d%%", pct);
  else snprintf(txt, sizeof(txt), "--");
  int tw = p.width(F_B8, txt);
  int a = p.asc(F_B8);
  if (stale) {
    p.g.fillRect(xRight - tw - 2, base - a - 1, tw + 5, a + 3, BLACK);
    p.right(F_B8, xRight, base, txt, WHITE);
  } else {
    p.right(F_B8, xRight, base, txt);
  }
  int iconX = xRight - tw - 6 - 22;
  drawBattery(p, iconX, base - 9, pct, alert ? p.style.accent : BLACK);
  if (m.got && m.st == ST_OK && m.chg) p.right(F_B8, iconX - 5, base, "CHG");
}

// Connection icon at the far right: online = solid dot in a ring; offline =
// accent block (black on B/W) with a white cross.
void drawConnection(Painter& p, bool online) {
  const int cx = 387, cy = 11;
  if (online) {
    p.g.fillCircle(cx, cy, 3, BLACK);
    p.g.drawCircle(cx, cy, 6, BLACK);
  } else {
    p.g.fillRect(cx - 8, cy - 8, 16, 16, p.style.tri ? p.style.accent : BLACK);
    for (int d = 0; d < 2; d++) {  // two 1 px diagonals side by side = 2 px strokes
      p.g.drawLine(cx - 3 + d, cy - 4, cx + 3 + d, cy + 4, WHITE);
      p.g.drawLine(cx - 3 + d, cy + 4, cx + 3 + d, cy - 4, WHITE);
    }
  }
}

// ---------------------------------------------------------------------
// Left column
// ---------------------------------------------------------------------
void drawTokens(Painter& p, const Top& t) {
  bool have = t.got && t.st != ST_NA;
  // Row 1: TOKENS [STALE]                 cost
  p.text(F_B8, COL_L0, TOK_ROW1, "TOKENS");
  if (t.got && t.st == ST_STALE) p.staleTag(COL_L0 + p.width(F_B8, "TOKENS") + 5 + p.width(F_B8, "STALE") + 4, TOK_ROW1);
  p.right(F_B10, COL_L1, TOK_ROW1, have ? orDash(t.main.cost) : "--");

  // Row 2: the full number, in the largest font that fits the column.
  const char* tok = have ? orDash(t.main.tok) : "--";
  const uint8_t* font = F_BIG[3];
  for (const uint8_t* f : F_BIG)
    if (p.width(f, tok) <= COL_W) {
      font = f;
      break;
    }
  int base = TOK_BAND_TOP + (TOK_BAND_H + p.asc(font)) / 2;
  p.text(font, COL_L0, base, tok);

  // Row 3: [MAIN] badge on the left, "ALT 7.43B" on the right.
  if (have && t.main.label[0]) {
    int a = p.asc(F_B8);
    int bw = p.width(F_B8, t.main.label) + 6;
    p.g.fillRect(COL_L0, TOK_ROW3 - a - 2, bw, a + 4, BLACK);
    p.text(F_B8, COL_L0 + 3, TOK_ROW3, t.main.label, WHITE);
  }
  char alt[32];
  if (have && (t.alt.label[0] || t.alt.tok[0])) snprintf(alt, sizeof(alt), "%s %s", t.alt.label, t.alt.tok);
  else snprintf(alt, sizeof(alt), "--");
  p.right(F_B8, COL_L1, TOK_ROW3, alt);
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
// header row and at least its first item / text row fit).
void drawQuota(Painter& p, const Quota& q) {
  p.title(COL_L0, COL_L1, QUOTA_TITLE, "QUOTA", nullptr, q.got && q.st == ST_STALE);
  int areaH = QUOTA_BOTTOM - QUOTA_TOP;
  if (!q.got || q.st == ST_NA) {
    p.placeholder(COL_L0, QUOTA_TOP, COL_L1 - COL_L0 + 1, areaH, q.got ? "--" : "NO DATA", false);
    return;
  }
  const int HH = 14, IH = 12;  // header row (helvB10), item / text row (helvR08)
  const int BAR_H = 6;
  const int barX = COL_L0 + 28, barW = 66;
  const int pctR = barX + barW + 30, rstR = COL_L1;

  int y = QUOTA_TOP;
  for (int i = 0; i < q.n; i++) {
    const QProvider& pr = q.p[i];
    bool na = pr.st == ST_NA;
    int items = na ? 0 : pr.nItems;
    int segs = na ? 0 : pr.nSegs;
    // Header row needs room; a provider with body rows needs its first one too.
    if (y + HH + (items + segs > 0 ? IH : 0) > QUOTA_BOTTOM) break;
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
    else if (na || (items + segs == 0)) p.right(F_B10, COL_L1, hb, "--");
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

    // Text line: segments separated by space; a warn segment is inverted.
    if (segs > 0 && y + IH <= QUOTA_BOTTOM) {
      int b = y + IH - 2, a = p.asc(F_R8);
      int sx = COL_L0;
      for (int k = 0; k < segs; k++) {
        const QSeg& sg = pr.segs[k];
        int w = p.width(F_R8, sg.s);
        int pad = sg.warn ? 3 : 0;
        if (sx + w + 2 * pad > COL_L1 + 1) break;  // no room: drop the rest
        if (sg.warn) {
          p.g.fillRect(sx, b - a - 1, w + 2 * pad, a + 3, BLACK);
          p.text(F_R8, sx + pad, b, sg.s, WHITE);
        } else {
          p.text(F_R8, sx, b, sg.s);
        }
        sx += w + 2 * pad + 8;
      }
      y += IH;
    }
    y += 4;  // gap between providers
  }
}

// ---------------------------------------------------------------------
// Right column
// ---------------------------------------------------------------------

// 1 px outline drawn as every other dot (50 % dither): "unknown day".
void dashedRect(Painter& p, int x, int y, int w, int h) {
  dither::hLine(p.g, x, y, w, BLACK);
  dither::hLine(p.g, x, y + h - 1, w, BLACK);
  dither::vLine(p.g, x, y, h, BLACK);
  dither::vLine(p.g, x + w - 1, y, h, BLACK);
}

// Error-diffused fill of a rectangle with colours from diffuse::Px targets.
// Red goes to the accent colour on a three-colour panel; on B/W panels red is
// not available and the helper works on lightness only (greys).
template <class TargetFn>
void diffuseFill(Painter& p, int x, int y, int w, int h, TargetFn target) {
  Adafruit_GFX& g = p.g;
  uint16_t accent = p.style.accent;
  diffuse::rect(x, y, w, h, p.style.tri, target, [&](int px, int py, diffuse::Color c) {
    if (c == diffuse::RED) g.drawPixel(px, py, accent);
    else if (c == diffuse::BLACK) g.drawPixel(px, py, BLACK);
  });
}

// Heat level 1..5 -> a point on the white -> red -> black gradient
// (light red, red, deep red, red-black, black).
diffuse::Px heatTarget(uint8_t level) {
  return diffuse::gradient(level >= 5 ? diffuse::ONE : level * 51);
}

// Heatmap, GitHub style: 7 rows by default (Monday on row 0), a column is filled
// top to bottom, then the next one; oldest at the top left, today in the last
// column. Square cells, as many columns as the data needs. Every cell has a
// solid black outline; level 1..5 is error-diffused inside it; unknown = dashed
// outline; today gets a second outline. The grid spans the full column width,
// so TREND below lines up with it.
void drawHeatGrid(Painter& p, const Heat& h) {
  const int cols = h.cols(), rows = h.rows;
  const HeatGeom geom = heatGeom(cols, rows, COL_W, HEAT_H);
  const int side = geom.side;
  for (int i = 0; i < h.n; i++) {
    int x = COL_R0 + heatCellX(geom, h.col(i), cols, COL_W);
    int y = HEAT_Y + heatCellY(geom, h.row(i));
    uint8_t v = h.days[i];
    if (v == UNKNOWN) {
      dashedRect(p, x, y, side, side);
    } else {
      p.g.drawRect(x, y, side, side, BLACK);
      if (v > 0 && side > 2) {
        diffuse::Px t = heatTarget(v);
        diffuseFill(p, x + 1, y + 1, side - 2, side - 2, [&](int, int) { return t; });
      }
    }
    if (i == h.n - 1) {  // today: bold (2 px) outline
      p.g.drawRect(x, y, side, side, BLACK);
      if (side > 2) p.g.drawRect(x + 1, y + 1, side - 2, side - 2, BLACK);
    }
  }
}

void drawActivityRow(Painter& p, const Heat& h, const Mouse& m, bool online) {
  bool live = h.got && h.st != ST_NA;
  p.text(F_B8, COL_R0, ACT_ROW, "ACTIVITY");
  int x = COL_R0 + p.width(F_B8, "ACTIVITY") + 6;
  if (live) {
    char note[16];
    if (h.active >= 0) snprintf(note, sizeof(note), "%d/%d", h.active, h.n ? h.n : 60);
    else snprintf(note, sizeof(note), "--");
    p.text(F_R8, x, ACT_ROW, note);
    x += p.width(F_R8, note) + 5;
  }
  if (h.got && h.st == ST_STALE) p.staleTag(x + p.width(F_B8, "STALE") + 4, ACT_ROW);
  drawMouseStatus(p, m, 374, ACT_ROW);
  drawConnection(p, online);
}

void drawHeat(Painter& p, const Heat& h) {
  bool live = h.got && h.st != ST_NA;
  if (!live || !h.hasDays || h.n == 0) {
    p.placeholder(COL_R0, HEAT_Y, COL_W, HEAT_H - 6, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }
  drawHeatGrid(p, h);
}

// Trend: the window is cut into buckets of about one per 6 px (the mean of the
// known days in a bucket = one knot), a monotone cubic curve runs through the
// knots (smooth, no overshoot), 2 px in the accent colour and drawn last; under
// it a light vertical gradient (about 35 % red right under the curve, fading to
// white at the bottom), error-diffused. No axes. An empty bucket breaks the curve;
// a knot with breaks on both sides is a 3 px dot without fill.
// Working buffers are static: the stack of the loop task is shared with the
// serial parser (which can run while the panel is busy).
float g_xs[HEAT_MAX], g_ys[HEAT_MAX], g_ms[HEAT_MAX];
int16_t g_curveTop[COL_W], g_curveBottom[COL_W];  // per chart column: first / last row of the line, -1 = no curve

// Fritsch-Carlson monotone cubic tangents for m points.
void monotoneTangents(const float* x, const float* y, float* m, int n) {
  if (n < 2) {
    m[0] = 0;
    return;
  }
  float d[HEAT_MAX];
  for (int k = 0; k + 1 < n; k++) d[k] = (y[k + 1] - y[k]) / (x[k + 1] - x[k]);
  m[0] = d[0];
  m[n - 1] = d[n - 2];
  for (int k = 1; k + 1 < n; k++) m[k] = (d[k - 1] * d[k] <= 0) ? 0 : (d[k - 1] + d[k]) / 2;
  for (int k = 0; k + 1 < n; k++) {
    if (d[k] == 0) {
      m[k] = m[k + 1] = 0;
      continue;
    }
    float a = m[k] / d[k], b = m[k + 1] / d[k];
    float s2 = a * a + b * b;
    if (s2 > 9) {
      float tau = 3 / sqrtf(s2);
      m[k] = tau * a * d[k];
      m[k + 1] = tau * b * d[k];
    }
  }
}

float hermite(const float* x, const float* y, const float* m, int k, float xv) {
  float h = x[k + 1] - x[k];
  float t = (xv - x[k]) / h, t2 = t * t, t3 = t2 * t;
  return (2 * t3 - 3 * t2 + 1) * y[k] + (t3 - 2 * t2 + t) * h * m[k] + (-2 * t3 + 3 * t2) * y[k + 1] +
         (t3 - t2) * h * m[k + 1];
}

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

  const uint16_t curveColor = p.style.tri ? p.style.accent : BLACK;
  // Value 0 sits 3 px above the bottom, 63 (= peak) touches the top; the 2 px line occupies y..y+1.
  auto py = [&](float v) { return (float)(CHART_Y1 - 3) - v * (float)(ch - 5) / 63.0f; };
  auto px = [&](float day) { return n > 1 ? (float)CHART_X + day * (float)(CHART_W - 1) / (float)(n - 1) : (float)(CHART_X + CHART_W / 2); };
  for (int i = 0; i < CHART_W; i++) g_curveTop[i] = g_curveBottom[i] = -1;

  // Knots: one per bucket of `bw` days (about 30 knots over the width).
  const int bw = (n + 29) / 30;
  const int nb = (n + bw - 1) / bw;
  static float kv[HEAT_MAX];  // knot value (mean of the known days), < 0 = empty bucket
  for (int b = 0; b < nb; b++) {
    int d0 = b * bw, d1 = d0 + bw < n ? d0 + bw : n, cnt = 0, sum = 0;
    for (int i = d0; i < d1; i++)
      if (h.trend[i] != UNKNOWN) {
        sum += h.trend[i];
        cnt++;
      }
    kv[b] = cnt ? (float)sum / (float)cnt : -1.0f;
  }

  struct Dot { int16_t x, y; };
  Dot dots[HEAT_MAX];
  int nDots = 0;
  for (int b = 0; b < nb;) {
    if (kv[b] < 0) {
      b++;
      continue;
    }
    int e = b, m = 0;
    while (e < nb && kv[e] >= 0) {
      int d0 = e * bw, d1 = d0 + bw < n ? d0 + bw : n;
      g_xs[m] = px((float)(d0 + d1 - 1) / 2.0f);  // bucket centre
      g_ys[m] = py(kv[e]);
      m++;
      e++;
    }
    if (m == 1) {  // isolated knot: a dot, no fill
      dots[nDots].x = (int16_t)(g_xs[0] + 0.5f);
      dots[nDots].y = (int16_t)(g_ys[0] + 0.5f);
      nDots++;
    } else {
      monotoneTangents(g_xs, g_ys, g_ms, m);
      int xa = (int)(g_xs[0] + 0.5f), xb = (int)(g_xs[m - 1] + 0.5f);
      int k = 0;
      auto yAt = [&](float xv) {
        while (k + 2 < m && xv > g_xs[k + 1]) k++;
        while (k > 0 && xv < g_xs[k]) k--;
        return hermite(g_xs, g_ys, g_ms, k, xv);
      };
      for (int x = xa; x <= xb; x++) {
        float ya = yAt((float)x), yb = x < xb ? yAt((float)x + 1.0f) : ya;
        int lo = (int)(ya < yb ? ya : yb), hi = (int)(ya < yb ? yb : ya);
        if (lo < CHART_Y0) lo = CHART_Y0;
        if (hi + 1 > CHART_Y1) hi = CHART_Y1 - 1;
        if (x - CHART_X >= 0 && x - CHART_X < CHART_W) {
          g_curveTop[x - CHART_X] = (int16_t)lo;
          g_curveBottom[x - CHART_X] = (int16_t)(hi + 1);
        }
      }
    }
    b = e;
  }

  // Under the curve: a light red -> white gradient (about 35 % red right under the line).
  diffuseFill(p, CHART_X, CHART_Y0, CHART_W, ch, [&](int x, int y) {
    int yb = g_curveBottom[x - CHART_X];
    if (yb < 0 || y <= yb) return diffuse::skipPx();
    int span = CHART_Y1 + 1 - yb;  // rows below the line down to the chart bottom
    int s = 90 * (CHART_Y1 + 1 - y) / (span > 0 ? span : 1);
    return diffuse::whiteToRed(s);
  });

  // The curve itself, last, over the fill.
  for (int i = 0; i < CHART_W; i++)
    if (g_curveTop[i] >= 0) p.g.drawFastVLine(CHART_X + i, g_curveTop[i], g_curveBottom[i] - g_curveTop[i] + 1, curveColor);
  for (int i = 0; i < nDots; i++) p.g.fillRect(dots[i].x - 1, dots[i].y - 1, 3, 3, curveColor);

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
  char title[24];
  if (m.got && m.scope[0]) snprintf(title, sizeof(title), "MODELS (%s)", m.scope);
  else snprintf(title, sizeof(title), "MODELS");
  p.title(COL_R0, COL_R1, MODELS_TITLE, title, nullptr, m.got && m.st == ST_STALE);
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

  // Separators between blocks (50 % dither, never under text).
  dither::vLine(g, VSEP_X, 4, HEIGHT - 8, BLACK);
  dither::hLine(g, COL_L0, SEP_L1, COL_W, BLACK);
  dither::hLine(g, COL_R0, SEP_R1, COL_W, BLACK);
  dither::hLine(g, COL_R0, SEP_R2, COL_W, BLACK);

  drawTokens(p, d.top);
  drawQuota(p, d.quota);
  // Corner: the one date + time on the screen.
  p.text(F_R8, COL_L0, TIME_BASE, (d.top.got && d.top.st != ST_NA) ? orDash(d.top.time) : "--");

  drawActivityRow(p, d.heat, d.mouse, online);
  drawHeat(p, d.heat);
  drawTrend(p, d.heat);
  drawModels(p, d.models);
}

}  // namespace dashv2
