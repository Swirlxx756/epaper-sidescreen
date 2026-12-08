#include "dashboard_v2.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#include "dither.h"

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
const uint8_t* const F_B12 = u8g2_font_helvB12_tf;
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
// Bottom-left status row (below SEP_L2): time on the left, mouse battery + connection on the right.
constexpr int QUOTA_TITLE = 85, QUOTA_TOP = 90, QUOTA_BOTTOM = 278, SEP_L2 = 281, TIME_BASE = 297;

// Right: ACTIVITY (+ mouse + connection) -> TREND -> MODELS
constexpr int ACT_ROW = 15;
constexpr int HEAT_Y = 22, HEAT_H = 130, SEP_R1 = 155;
// Calendar view: weekday letters, then one row of 7 cells per week of the month (1 px white gap).
constexpr int CAL_CW = 26, CAL_CH = 23, CAL_X0 = COL_R0 + 3, CAL_HEAD = 30, CAL_Y0 = 34, CAL_Y1 = 152;
constexpr int TREND_TITLE = 167, CHART_X = COL_R0, CHART_W = COL_W, CHART_Y0 = 172, CHART_Y1 = 211, DATES_BASE = 224;
constexpr int SEP_R2 = 229;
// MODELS sits at the bottom (helvetica 8, 11 px rows) so the calendar and TREND get the height.
constexpr int MODELS_TITLE = 241, MODELS_FIRST = 253, MODELS_PITCH = 11;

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
// stale = percent in an inverted box; charging = small lightning bolt right of
// the percent (the rest moves left to make room); off / na = hollow battery and "--".
void drawMouseStatus(Painter& p, const Mouse& m, int xRight, int base) {
  bool off = m.got && m.st == ST_OFF;
  bool na = m.got && m.st == ST_NA;
  int pct = (m.got && !off && !na) ? m.pct : -1;
  bool alert = m.got && m.st == ST_OK && pct >= 0 && pct <= 15;
  bool stale = m.got && m.st == ST_STALE;

  if (m.got && m.st == ST_OK && m.chg) {  // 6 x 9 zigzag bolt, bottom row on the baseline
    static const char* kBolt[9] = {"...###", "..###.", ".###..", "######", "..###.",
                                   ".###..", ".##...", "##....", "#....."};
    int bx = xRight - 6, by = base - 8;
    for (int r = 0; r < 9; r++)
      for (int c = 0; c < 6; c++)
        if (kBolt[r][c] == '#') p.g.drawPixel(bx + c, by + r, BLACK);
    xRight -= 9;
  }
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
}

// Connection icon centred on (cx, cy): online = solid dot in a ring; offline =
// accent cross (black on B/W) on white, 2 px strokes.
void drawConnection(Painter& p, bool online, int cx, int cy) {
  if (online) {
    p.g.fillCircle(cx, cy, 3, BLACK);
    p.g.drawCircle(cx, cy, 6, BLACK);
  } else {
    for (int d = 0; d < 2; d++) {  // two 1 px diagonals side by side = 2 px strokes
      p.g.drawLine(cx - 5 + d, cy - 5, cx + 4 + d, cy + 4, p.style.accent);
      p.g.drawLine(cx - 5 + d, cy + 4, cx + 4 + d, cy - 5, p.style.accent);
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

// 2 px crisp micro progress line over a dotted track; on alert (<=10%) the whole
// track and remaining bar are accent (red on tri-colour, black on B/W).
void drawMicroBar(Painter& p, int x, int y, int bw, int left, bool alert) {
  uint16_t ink = alert ? p.style.accent : BLACK;
  if (alert && left <= 0) {
    p.g.drawFastHLine(x, y + 1, bw, ink);
    return;
  }
  for (int i = 0; i < bw; i += 2) p.g.drawPixel(x + i, y + 1, ink);
  if (left <= 0) return;
  int fw = (bw * left + 50) / 100;
  if (fw < 2) fw = 2;
  if (fw > bw) fw = bw;
  p.g.fillRect(x, y, fw, 2, ink);
}

// Short fallback label used only when the full label + pct + reset would collide inside a cell.
const char* shortCellLabel(const char* s) {
  if (!s || !*s) return "--";
  if (strcmp(s, "Week") == 0) return "Wk";
  if (strcmp(s, "Month") == 0) return "Mo";
  const char* sp = strchr(s, ' ');
  if (sp && sp[1]) {
    const char* tail = sp + 1;
    if (strcmp(tail, "Week") == 0) return "Wk";
    if (strcmp(tail, "Month") == 0) return "Mo";
    return tail;
  }
  return s;
}

// Single quota cell: label (left), pct% (bold), reset countdown (right, no "Reset"),
// and optional 2 px micro progress line directly underneath.
// Normal non-colliding cells keep pixel-identical spacing; if tight, falls back cleanly without overlap.
void drawQuotaCell(Painter& p, int x0, int x1, int yTop, const char* lbl, int left, const char* rst, bool alert,
                   bool withBar) {
  int base = yTop + 9;
  const char* showLbl = orDash(lbl);
  char pct[8];
  if (left >= 0) snprintf(pct, sizeof(pct), "%d%%", left);
  else snprintf(pct, sizeof(pct), "--");
  uint16_t pctCol = alert ? p.style.accent : BLACK;
  int pw = p.width(F_B8, pct);
  if (!rst || !*rst) {
    int lw = p.width(F_R8, showLbl);
    if (x0 + lw + 2 + pw > x1) showLbl = shortCellLabel(showLbl);
    p.text(F_R8, x0, base, showLbl);
    p.right(F_B8, x1, base, pct, pctCol);
  } else {
    int rw = p.width(F_R8, rst);
    int rx = x1 - rw;
    int lw = p.width(F_R8, showLbl);
    int gap = 4;
    if (x0 + lw + gap + pw + 2 > rx) {
      const char* altLbl = shortCellLabel(showLbl);
      int alw = p.width(F_R8, altLbl);
      if (alw < lw) {
        showLbl = altLbl;
        lw = alw;
      }
      if (x0 + lw + gap + pw + 2 > rx && x0 + lw + 2 + pw + 2 <= rx) gap = 2;
    }
    p.text(F_R8, x0, base, showLbl);
    if (x0 + lw + gap + pw + 2 <= rx) {
      p.text(F_B8, x0 + lw + gap, base, pct, pctCol);
      p.right(F_R8, x1, base, rst);
    } else {
      // Extreme width fallback: keep label + pct legible, never overlap with reset.
      p.right(F_B8, x1, base, pct, pctCol);
    }
  }
  if (withBar) drawMicroBar(p, x0, yTop + 11, x1 - x0 + 1, left, alert);
}

// Extract group prefix before space (e.g. "Gem 5h" -> "Gem", "5h"); returns false if no space.
bool splitGroupLabel(const char* label, char* grp, size_t gcap, const char*& sub) {
  const char* sp = label ? strchr(label, ' ') : nullptr;
  if (!sp || sp == label || !sp[1]) return false;
  size_t len = (size_t)(sp - label);
  if (len >= gcap) len = gcap - 1;
  memcpy(grp, label, len);
  grp[len] = '\0';
  sub = sp + 1;
  return true;
}

const char* expandGroupTitle(const char* grp) {
  if (strcmp(grp, "Gem") == 0) return "Gemini";
  if (strcmp(grp, "C/G") == 0) return "Claude/GPT";
  return grp;
}

// Parsed two-group layout (e.g. Gem 5h/Week + C/G 5h/Week, or 3-item Gem 5h/Week + C/G Week).
struct DualGroupInfo {
  char g1[16] = "";
  char g2[16] = "";
  int idx1[2] = {-1, -1};
  int idx2[2] = {-1, -1};
  const char* sub1[2] = {nullptr, nullptr};
  const char* sub2[2] = {nullptr, nullptr};
  int n1 = 0, n2 = 0;
  int rows() const { return n1 > n2 ? n1 : n2; }
};

// Match 2..4 items that split cleanly into two distinct group prefixes (1..2 items per group).
bool parseDualGroup(const QProvider& pr, DualGroupInfo& out) {
  if (pr.nItems < 2 || pr.nItems > MAX_ITEMS) return false;
  char p1[12] = "", p2[12] = "";
  out = DualGroupInfo();
  for (int i = 0; i < pr.nItems; i++) {
    char grp[12];
    const char* sub = nullptr;
    if (!splitGroupLabel(pr.items[i].label, grp, sizeof(grp), sub)) return false;
    if (!p1[0] || strcmp(grp, p1) == 0) {
      if (!p1[0]) snprintf(p1, sizeof(p1), "%s", grp);
      if (out.n1 >= 2) return false;
      out.idx1[out.n1] = i;
      out.sub1[out.n1] = sub;
      out.n1++;
    } else if (!p2[0] || strcmp(grp, p2) == 0) {
      if (!p2[0]) snprintf(p2, sizeof(p2), "%s", grp);
      if (out.n2 >= 2) return false;
      out.idx2[out.n2] = i;
      out.sub2[out.n2] = sub;
      out.n2++;
    } else {
      return false;
    }
  }
  if (out.n1 == 0 || out.n2 == 0) return false;
  snprintf(out.g1, sizeof(out.g1), "%s", expandGroupTitle(p1));
  snprintf(out.g2, sizeof(out.g2), "%s", expandGroupTitle(p2));
  return true;
}

int providerHeight(const QProvider& pr, int rowH, int barRowH, bool secondBar) {
  bool na = pr.st == ST_NA;
  int items = na ? 0 : pr.nItems;
  int segs = na ? 0 : pr.nSegs;
  int h = 13;  // header row
  DualGroupInfo dg;
  if (!na && parseDualGroup(pr, dg)) {
    h += 12 + barRowH + (dg.rows() >= 2 ? (secondBar ? barRowH : 11) : 0);
  } else if (items == 1) {
    h += barRowH;
  } else if (items == 2) {
    h += barRowH;  // side by side: 5h | Week
  } else if (items >= 3) {
    h += barRowH + (secondBar ? barRowH : 11);  // 5h | Week, then 3rd item (e.g. Month / Fable)
  }
  if (segs > 0) h += rowH;
  return h;
}

// Token Monitor inspired dual-column micro-bar layout: adapts spacing automatically
// (airy for 3 providers, compact for 4+). Any provider that does not fit completely
// inside QUOTA_BOTTOM is skipped cleanly (never half-clipped).
void drawQuota(Painter& p, const Quota& q) {
  p.title(COL_L0, COL_L1, QUOTA_TITLE, "QUOTA", nullptr, q.got && q.st == ST_STALE);
  int areaH = QUOTA_BOTTOM - QUOTA_TOP;
  if (!q.got || q.st == ST_NA) {
    p.placeholder(COL_L0, QUOTA_TOP, COL_L1 - COL_L0 + 1, areaH, q.got ? "--" : "NO DATA", false);
    return;
  }

  // Pick airy vs compact vertical rhythm based on how many providers are shown.
  auto totalH = [&](int rowH, int barRowH, int gap, bool secondBar) {
    int sum = 0;
    for (int i = 0; i < q.n; i++) {
      sum += providerHeight(q.p[i], rowH, barRowH, secondBar);
      if (i + 1 < q.n) sum += gap;
    }
    return sum;
  };
  int rowH = 12, barRowH = 17, sepGap = 8;
  bool secondBar = true;
  if (totalH(rowH, barRowH, sepGap, secondBar) > areaH) {
    rowH = 11; barRowH = 15; sepGap = 5;
  }
  if (totalH(rowH, barRowH, sepGap, secondBar) > areaH) {
    sepGap = 4; secondBar = false;
  }

  const int C1_0 = COL_L0, C1_1 = COL_L0 + 89;      // left sub-column (90 px)
  const int C2_0 = COL_L0 + 98, C2_1 = COL_L1;      // right sub-column (90 px)
  const int MID  = COL_L0 + 94;

  int y = QUOTA_TOP;
  for (int i = 0; i < q.n; i++) {
    const QProvider& pr = q.p[i];
    int needH = providerHeight(pr, rowH, barRowH, secondBar);
    // Strict whole-provider fit check: if it cannot fit completely, stop (never draw a clipped provider).
    if (y + needH > QUOTA_BOTTOM) break;

    bool na = pr.st == ST_NA;
    int items = na ? 0 : pr.nItems;
    int segs = na ? 0 : pr.nSegs;
    St eff = worse(q.st, pr.st);

    // Header row: NAME plan [STALE] (plan sits right next to name, not far right)     balance / --
    int hb = y + 11;
    const char* rightText = (pr.bal[0] && !na) ? pr.bal : (na || (items + segs == 0)) ? "--" : nullptr;
    const uint8_t* rightFont = (pr.bal[0] && !na && items > 0) ? F_B8 : F_B10;
    int rightEdge = COL_L1;
    if (rightText) {
      p.right(rightFont, COL_L1, hb, rightText);
      rightEdge = COL_L1 - p.width(rightFont, rightText) - 4;
    }
    const char* name = orDash(pr.name);
    p.text(F_B10, COL_L0, hb, name);
    int x = COL_L0 + p.width(F_B10, name) + 5;
    bool wantStale = (pr.st == ST_STALE && q.st == ST_OK);
    int staleW = wantStale ? p.width(F_B8, "STALE") + 5 : 0;
    if (pr.plan[0]) {
      int pw = p.width(F_R8, pr.plan);
      int need = pw + (wantStale ? 4 + staleW : 0);
      if (x + need - 1 <= rightEdge) {
        p.text(F_R8, x, hb, pr.plan);
        x += pw + (wantStale && x + pw + 5 + staleW - 1 > rightEdge ? 4 : 5);
      }
    }
    if (wantStale) {
      int sx = x + staleW - 1;
      if (sx <= rightEdge) {
        p.staleTag(sx, hb);
      } else if (rightEdge - staleW + 1 >= x - 2) {
        p.staleTag(rightEdge, hb);
      }
    }
    y += 13;

    auto isAlert = [&](const QItem& it) { return it.left >= 0 && it.left <= 10 && eff == ST_OK; };

    DualGroupInfo dg;
    if (!na && parseDualGroup(pr, dg)) {
      y += 2;  // extra breathing room below descenders (e.g. "Antigravity")
      int yGrp = y + 8;
      p.text(F_B8, C1_0, yGrp, dg.g1);
      p.text(F_B8, C2_0, yGrp, dg.g2);
      y += 10;
      int divTop = yGrp - 6;
      // Row 1
      if (dg.idx1[0] >= 0) {
        const QItem& it = pr.items[dg.idx1[0]];
        drawQuotaCell(p, C1_0, C1_1, y, dg.sub1[0], it.left, it.reset, isAlert(it), true);
      }
      if (dg.idx2[0] >= 0) {
        const QItem& it = pr.items[dg.idx2[0]];
        drawQuotaCell(p, C2_0, C2_1, y, dg.sub2[0], it.left, it.reset, isAlert(it), true);
      }
      int divEnd = y + 12;
      y += barRowH;
      // Row 2 (when at least one group has 2 items)
      if (dg.rows() >= 2) {
        int wkH = secondBar ? barRowH : 11;
        if (dg.idx1[1] >= 0) {
          const QItem& it = pr.items[dg.idx1[1]];
          drawQuotaCell(p, C1_0, C1_1, y, dg.sub1[1], it.left, it.reset, isAlert(it), secondBar);
        }
        if (dg.idx2[1] >= 0) {
          const QItem& it = pr.items[dg.idx2[1]];
          drawQuotaCell(p, C2_0, C2_1, y, dg.sub2[1], it.left, it.reset, isAlert(it), secondBar);
        }
        divEnd = y + (secondBar ? 12 : 9);
        y += wkH;
      }
      for (int dy = divTop; dy <= divEnd; dy += 3) p.g.drawPixel(MID, dy, BLACK);
    } else if (items == 1) {
      const QItem& it = pr.items[0];
      drawQuotaCell(p, COL_L0, COL_L1, y, it.label, it.left, it.reset, isAlert(it), true);
      y += barRowH;
    } else if (items == 2) {
      const QItem& a = pr.items[0];
      const QItem& b = pr.items[1];
      drawQuotaCell(p, C1_0, C1_1, y, a.label, a.left, a.reset, isAlert(a), true);
      drawQuotaCell(p, C2_0, C2_1, y, b.label, b.left, b.reset, isAlert(b), true);
      for (int dy = y + 2; dy <= y + 12; dy += 3) p.g.drawPixel(MID, dy, BLACK);
      y += barRowH;
    } else if (items >= 3) {
      // 3-item layout (e.g. OpenCode Go: 5h + Week on the left, Month on the right;
      // or Claude Max: 5h + Week on the left, Fable on the right).
      // Right column spans both rows cleanly: row 1 = label + bold pct + micro-bar, row 2 = reset time.
      const QItem& a = pr.items[0];
      const QItem& b = pr.items[1];
      const QItem& c = pr.items[2];
      int divTop = y + 2;
      drawQuotaCell(p, C1_0, C1_1, y, a.label, a.left, a.reset, isAlert(a), true);
      drawQuotaCell(p, C2_0, C2_1, y, c.label, c.left, "", isAlert(c), true);
      y += barRowH;
      int row2H = secondBar ? barRowH : 11;
      drawQuotaCell(p, C1_0, C1_1, y, b.label, b.left, b.reset, isAlert(b), secondBar);
      if (c.reset[0]) p.right(F_R8, C2_1, y + 9, c.reset);
      int divEnd = y + (secondBar ? 12 : 9);
      for (int dy = divTop; dy <= divEnd; dy += 3) p.g.drawPixel(MID, dy, BLACK);
      y += row2H;
    }

    // Text line (Claude Max Fable, Antigravity 4 Argon, DeepSeek Today spend, folded items, etc.)
    if (segs > 0) {
      int b = y + rowH - 2, a = p.asc(F_R8);
      const bool invert = !p.style.tri;
      auto drawSeg = [&](const QSeg& sg, int sx) {
        int w = p.width(F_R8, sg.s), pad = (sg.warn && invert) ? 3 : 0;
        if (sg.warn && invert) {
          p.g.fillRect(sx, b - a - 1, w + 2 * pad, a + 3, BLACK);
          p.text(F_R8, sx + pad, b, sg.s, WHITE);
        } else {
          p.text(F_R8, sx, b, sg.s, sg.warn ? p.style.accent : BLACK);
        }
        return sx + w + 2 * pad;
      };
      auto segW = [&](const QSeg& sg) { return p.width(F_R8, sg.s) + ((sg.warn && invert) ? 6 : 0); };
      int leftEnd = drawSeg(pr.segs[0], COL_L0);
      if (segs >= 2) {
        const QSeg& last = pr.segs[segs - 1];
        int lx = COL_L1 + 1 - segW(last);
        for (int k = 1; k + 1 < segs; k++) {
          int w = segW(pr.segs[k]);
          if (leftEnd + 8 + w + 8 > lx) break;
          leftEnd = drawSeg(pr.segs[k], leftEnd + 8);
        }
        if (lx >= leftEnd + 6) drawSeg(last, lx);
      }
      y += rowH;
    }

    // Only draw separator if the next provider will actually fit on screen
    if (i + 1 < q.n) {
      int nextNeed = providerHeight(q.p[i + 1], rowH, barRowH, secondBar);
      if (y + sepGap + nextNeed <= QUOTA_BOTTOM) {
        dither::hLine(p.g, COL_L0, y + sepGap / 2, COL_W, BLACK);
        y += sepGap;
      } else {
        break;
      }
    }
  }
}

// ---------------------------------------------------------------------
// Right column
// ---------------------------------------------------------------------

// Heat calendar: 7 rows (Sunday..Saturday, no labels), one column per week, the
// oldest week on the left, today in the last column; the last 10 weeks are
// shown. 18 px square cells without outline or gap (180 x 126 in total). Each
// day is filled by heatInk (white -> red -> red + black); unknown and 0 stay
// white; today is marked by a small triangle to the
// right of the grid, pointing at its row.
void drawHeatGrid(Painter& p, const Heat& h) {
  const int firstRow = h.firstRow();
  const int x0 = COL_R0 + 1, y0 = HEAT_Y + 2;
  for (int i = 0; i < h.n; i++) {
    int week = h.row(i) - firstRow;
    if (week < 0) continue;  // older than the shown weeks
    int x = x0 + week * HEAT_CELL, y = y0 + h.col(i) * HEAT_CELL;
    uint8_t v = h.days[i];
    if (v != UNKNOWN && v > 0)  // unknown (no record yet) and 0 tokens both stay white
      for (int j = y; j < y + HEAT_CELL; j++)
        for (int k = x; k < x + HEAT_CELL; k++) {
          uint8_t c = heatInk(v, k, j);
          if (c) p.g.drawPixel(k, j, c == 1 ? p.style.accent : BLACK);
        }
    if (i == h.n - 1) {  // today: small black triangle right of the grid, pointing left
      int tx = x0 + HEAT_CAL_WEEKS * HEAT_CELL + 1, ty = y + HEAT_CELL / 2;
      p.g.fillTriangle(tx, ty, tx + 3, ty - 3, tx + 3, ty + 3, BLACK);
    }
  }
}

// "MM-DD HH:MM" -> the date part ("MM-DD") or the time part ("HH:MM"); no space: all of it is the time.
void splitTime(const char* s, char* date, char* time, size_t cap) {
  const char* sp = strchr(s, ' ');
  if (!sp) {
    date[0] = 0;
    snprintf(time, cap, "%s", s);
    return;
  }
  snprintf(date, cap, "%.*s", (int)(sp - s), s);
  snprintf(time, cap, "%s", sp + 1);
}

// ACTIVITY / CALENDAR [STALE] on the left; at the right edge, in the title's font,
// today's date (MM-DD), in both the heat and the calendar style.
void drawActivityRow(Painter& p, const Heat& h, const Top& t) {
  const char* label = h.calendar ? "CALENDAR" : "ACTIVITY";
  p.text(F_B8, COL_R0, ACT_ROW, label);
  if (h.got && h.st == ST_STALE)
    p.staleTag(COL_R0 + p.width(F_B8, label) + 5 + p.width(F_B8, "STALE") + 4, ACT_ROW);
  char date[12], time[12];
  splitTime((t.got && t.st != ST_NA) ? t.time : "", date, time, sizeof(date));
  if (date[0]) p.right(F_B8, COL_R1, ACT_ROW, date);
}

// Bottom-left corner, below SEP_L2: time (HH:MM) on the left; mouse battery and
// the connection icon at the right edge of the left column.
void drawStatusRow(Painter& p, const Top& t, const Mouse& m, bool online) {
  char date[12], time[12];
  splitTime((t.got && t.st != ST_NA) ? t.time : "", date, time, sizeof(time));
  p.text(F_B12, COL_L0, TIME_BASE, orDash(time));
  const int cx = COL_L1 - 6, cy = TIME_BASE - 5;
  drawConnection(p, online, cx, cy);
  drawMouseStatus(p, m, cx - 12, TIME_BASE - 1);
}

// Calendar view: the month of today (the last heat day) as a wall calendar,
// weekday letters on top (Sunday first, in the accent colour), one row per
// week, 4..6 rows; the rows share the block height (at most CAL_CH each).
// Cells use the heat grid's ramp (heatInk). Every day of the month gets its
// number (white halo, so it stays crisp on a dithered cell), Sundays in the
// accent colour, the rest black. The days of the previous month in the first
// row get their heat background but no number; days after today stay white.
// No mark for today (the date is in the title).
void drawCalendar(Painter& p, const Heat& h) {
  static const char* const kWd[7] = {"S", "M", "T", "W", "T", "F", "S"};
  for (int c = 0; c < 7; c++)
    p.center(F_R8, CAL_X0 + c * CAL_CW + CAL_CW / 2, CAL_HEAD, kWd[c], c == 0 ? p.style.accent : BLACK);
  const Ymd today = addDays(h.start, h.n - 1);
  if (!today.valid()) return;
  const Ymd first = addDays(today, 1 - today.d);
  int days = 28;
  while (days < 31 && addDays(first, days).d != 1) days++;
  const int lead = weekdaySun0(first), rows = (lead + days + 6) / 7;
  const int ch = (CAL_Y1 - CAL_Y0) / rows < CAL_CH ? (CAL_Y1 - CAL_Y0) / rows : CAL_CH;
  const int firstIdx = h.n - today.d;  // day index of the 1st of this month (may be < 0)
  for (int slot = 0; slot < lead + days; slot++) {
    int dm = slot - lead + 1, i = firstIdx + dm - 1;  // dm <= 0: previous month
    int x = CAL_X0 + (slot % 7) * CAL_CW, y = CAL_Y0 + (slot / 7) * ch, w = CAL_CW - 1, hh = ch - 1;
    uint8_t v = (i >= 0 && i < h.n) ? h.days[i] : UNKNOWN;
    if (v != UNKNOWN && v > 0)
      for (int j = y; j < y + hh; j++)
        for (int k = x; k < x + w; k++) {
          uint8_t c = heatInk(v, k, j);
          if (c) p.g.drawPixel(k, j, c == 1 ? p.style.accent : BLACK);
        }
    if (dm <= 0) continue;
    char num[4];
    snprintf(num, sizeof(num), "%d", dm);
    int nx = x + w / 2 - p.width(F_B8, num) / 2, ny = y + (hh + p.asc(F_B8)) / 2;
    for (int dy = -1; dy <= 1; dy++)
      for (int dx = -1; dx <= 1; dx++)
        if (dx || dy) p.text(F_B8, nx + dx, ny + dy, num, WHITE);
    p.text(F_B8, nx, ny, num, slot % 7 == 0 ? p.style.accent : BLACK);
  }
}

void drawHeat(Painter& p, const Heat& h) {
  bool live = h.got && h.st != ST_NA;
  if (!live || !h.hasDays || h.n == 0) {
    p.placeholder(COL_R0, HEAT_Y, COL_W, HEAT_H - 4, h.got && h.st == ST_NA ? "--" : "NO DATA", true);
    return;
  }
  if (h.calendar) drawCalendar(p, h);
  else drawHeatGrid(p, h);
}

// Trend: the days the calendar shows (unknown = 0) on a split time axis (the
// last 15 days take the right half, the earlier days the left half, see
// trendX), a Catmull-Rom curve through each day's real value, one knot per day:
// the slope at a day is the chord between its two neighbours, so the curve
// keeps flowing through a day instead of flattening at every one (a monotone
// spline levels off at each up/down day, which looks wavy on daily data). The
// small overshoot this allows is clipped to the chart (0 .. peak). The curve
// is sampled densely and stroked with a round brush of TREND_STROKE px, so a
// steep part is as thick as a flat one. Only the curve in the accent colour
// (black on B/W): no fill, no axes. Static buffers: the stack of the loop task
// is shared with the serial parser.
#ifndef TREND_STROKE
#define TREND_STROKE 1
#endif
float g_xs[HEAT_MAX], g_ys[HEAT_MAX], g_ms[HEAT_MAX];

// Catmull-Rom tangents for knots with uneven x: the slope of the chord through
// both neighbours; the two ends use their single segment.
void curveTangents(const float* x, const float* y, float* m, int n) {
  if (n < 2) {
    m[0] = 0;
    return;
  }
  m[0] = (y[1] - y[0]) / (x[1] - x[0]);
  m[n - 1] = (y[n - 1] - y[n - 2]) / (x[n - 1] - x[n - 2]);
  for (int k = 1; k + 1 < n; k++) m[k] = (y[k + 1] - y[k - 1]) / (x[k + 1] - x[k - 1]);
}

float hermite(const float* x, const float* y, const float* m, int k, float xv) {
  float h = x[k + 1] - x[k];
  float t = (xv - x[k]) / h, t2 = t * t, t3 = t2 * t;
  return (2 * t3 - 3 * t2 + 1) * y[k] + (t3 - 2 * t2 + t) * h * m[k] + (-2 * t3 + 3 * t2) * y[k + 1] +
         (t3 - t2) * h * m[k + 1];
}

// Round brush of TREND_STROKE px centred on (x, y): 1 = one pixel, 2 = 2 x 2,
// 3 = a plus (3 x 3 without the corners).
void stamp(Adafruit_GFX& g, int x, int y, uint16_t c) {
#if TREND_STROKE <= 1
  g.drawPixel(x, y, c);
#elif TREND_STROKE == 2
  g.fillRect(x, y, 2, 2, c);
#else
  g.drawFastHLine(x - 1, y, 3, c);
  g.drawFastVLine(x, y - 1, 3, c);
#endif
}

// Brush along the pixel line from (x0, y0) to (x1, y1) (Bresenham), the first point excluded.
void strokeTo(Adafruit_GFX& g, int x0, int y0, int x1, int y1, uint16_t c) {
  int dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1, dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1, err = dx + dy;
  while (x0 != x1 || y0 != y1) {
    int e2 = 2 * err;
    if (e2 >= dy) {
      err += dy;
      x0 += sx;
    }
    if (e2 <= dx) {
      err += dx;
      y0 += sy;
    }
    stamp(g, x0, y0, c);
  }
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
  // Value 0 sits 3 px above the bottom, 63 (= peak) 2 px below the top, so the brush stays inside.
  const float yTop = (float)(CHART_Y0 + 2), yBottom = (float)(CHART_Y1 - 3);
  auto py = [&](float v) { return yBottom - v * (yBottom - yTop) / 63.0f; };

  const int from = h.firstDay();
  const int m = trendValues(h.trend, from, n, g_ys);  // one value per shown day
  for (int k = 0; k < m; k++) {
    g_xs[k] = (float)CHART_X + trendX(k, m, CHART_W);
    g_ys[k] = py(g_ys[k]);
  }
  if (m >= 2) {
    curveTangents(g_xs, g_ys, g_ms, m);
    // Sample each segment at about 4 points per pixel of its length, round, and stroke from point to point.
    int px = (int)lroundf(g_xs[0]), pyi = (int)lroundf(g_ys[0]);
    stamp(p.g, px, pyi, curveColor);
    for (int k = 0; k + 1 < m; k++) {
      float dx = g_xs[k + 1] - g_xs[k], dy = fabsf(g_ys[k + 1] - g_ys[k]);
      int steps = 1 + (int)(4.0f * (dx > dy ? dx : dy));
      for (int i = 1; i <= steps; i++) {
        float xv = g_xs[k] + dx * (float)i / (float)steps;
        float yv = i == steps ? g_ys[k + 1] : hermite(g_xs, g_ys, g_ms, k, xv);
        if (yv < yTop) yv = yTop;  // overshoot past the peak or below 0 is clipped
        if (yv > yBottom) yv = yBottom;
        int nx = (int)lroundf(xv), ny = (int)lroundf(yv);
        if (nx != px || ny != pyi) strokeTo(p.g, px, pyi, nx, ny, curveColor);
        px = nx;
        pyi = ny;
      }
    }
  } else if (m == 1) {
    p.g.fillRect((int)(g_xs[0] + 0.5f) - 1, (int)(g_ys[0] + 0.5f) - 1, 3, 3, curveColor);
  }

  // Dates under the chart: first shown day, the middle (with a split axis: the
  // day where the right half starts, 15 days before today), last day.
  if (h.start.valid() && m > 0) {
    const int split = trendSplit(m);
    Ymd first = addDays(h.start, from), mid = addDays(h.start, from + (split ? split : (m - 1) / 2)),
        last = addDays(h.start, n - 1);
    char a[8], b[8], c[8];
    snprintf(a, sizeof(a), "%02d-%02d", first.m, first.d);
    snprintf(b, sizeof(b), "%02d-%02d", mid.m, mid.d);
    snprintf(c, sizeof(c), "%02d-%02d", last.m, last.d);
    p.text(F_R8, COL_R0, DATES_BASE, a);
    if (m > 2) p.center(F_R8, CHART_X + CHART_W / 2, DATES_BASE, b);
    p.right(F_R8, COL_R1, DATES_BASE, c);
  }
}

void drawModels(Painter& p, const Models& m) {
  // Share view: no scope in the title. Speed view: SPEED + the window (TODAY / 7D / ...).
  const bool speed = m.got && m.speed;
  p.title(COL_R0, COL_R1, MODELS_TITLE, speed ? "SPEED" : "MODELS", speed && m.st != ST_NA && m.scope[0] ? m.scope : nullptr,
          m.got && m.st == ST_STALE);
  if (!m.got || m.st == ST_NA) {
    p.placeholder(COL_R0, MODELS_TITLE + 6, COL_R1 - COL_R0 + 1, 50, m.got ? "--" : "NO DATA", false);
    return;
  }
  // Token column ends where the widest share ("100%") begins, plus a gap, so
  // a single model at 100% does not run into its token count.
  const int tokR = COL_R1 - p.width(F_R8, speed ? "tok/s" : "100%") - 5;
  for (int i = 0; i < m.n; i++) {
    const ModelRow& r = m.m[i];
    int b = MODELS_FIRST + i * MODELS_PITCH;
    const char* tokStr = orDash(r.tok);
    const char* rawName = orDash(r.name);
    int maxNameW = tokR - p.width(F_B8, tokStr) - 4 - COL_R0;
    if (p.width(F_R8, rawName) <= maxNameW) {
      p.text(F_R8, COL_R0, b, rawName);
    } else {
      char fitName[32];
      snprintf(fitName, sizeof(fitName), "%s", rawName);
      size_t len = strlen(fitName);
      while (len > 1) {
        size_t j = len - 1;
        while (j > 0 && ((unsigned char)fitName[j] & 0xC0) == 0x80) j--;
        fitName[j] = '~';
        fitName[j + 1] = '\0';
        if (p.width(F_R8, fitName) <= maxNameW) break;
        len = j;
      }
      p.text(F_R8, COL_R0, b, fitName);
    }
    p.right(F_B8, tokR, b, tokStr);
    if (speed) {
      p.right(F_R8, COL_R1, b, "tok/s");
      continue;
    }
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
  dither::hLine(g, COL_L0, SEP_L2, COL_W, BLACK);
  dither::hLine(g, COL_R0, SEP_R1, COL_W, BLACK);
  dither::hLine(g, COL_R0, SEP_R2, COL_W, BLACK);

  drawTokens(p, d.top);
  drawQuota(p, d.quota);
  drawStatusRow(p, d.top, d.mouse, online);

  drawActivityRow(p, d.heat, d.top);
  drawHeat(p, d.heat);
  drawTrend(p, d.heat);
  drawModels(p, d.models);
}

}  // namespace dashv2
