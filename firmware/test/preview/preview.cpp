// Offline preview of the dashboard v2 screen: compiles the REAL drawing code
// (src/dashboard_v2.cpp) with Adafruit_GFX and U8g2_for_Adafruit_GFX from the
// PlatformIO library folder, feeds example protocol lines through the REAL
// handleLine, and writes the result as PPM images (white / black / red).
// Build and run: bash test/preview/run.sh   (from firmware/)
//
// This shows what the drawing code produces; it is not a photo of the panel
// (e-paper contrast, dither looks and red-vs-yellow need the real screen).

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <string>
#include <vector>

#include "dashboard_v2.h"
#include "protocol.h"
#include "tri_planes.h"

static const uint16_t GXEPD_RED = 0xF800;  // GxEPD_RED; any non-black / non-white colour lands on the colour plane

// Same job as TriCanvas in ui.cpp: Adafruit_GFX target backed by the two planes.
class PlaneCanvas : public Adafruit_GFX {
 public:
  PlaneCanvas() : Adafruit_GFX(400, 300) {}
  TriPlanes<400, 300> planes;
  void drawPixel(int16_t x, int16_t y, uint16_t color) override { planes.set(x, y, triFromGfx(color)); }
  void fillScreen(uint16_t color) override { planes.fill(triFromGfx(color)); }
};

static bool writePpm(const PlaneCanvas& c, const std::string& path, int scale) {
  FILE* f = fopen(path.c_str(), "wb");
  if (!f) return false;
  fprintf(f, "P6\n%d %d\n255\n", 400 * scale, 300 * scale);
  for (int y = 0; y < 300 * scale; y++)
    for (int x = 0; x < 400 * scale; x++) {
      TriColor t = c.planes.get(x / scale, y / scale);
      unsigned char px[3] = {255, 255, 255};
      if (t == TRI_BLACK) px[0] = px[1] = px[2] = 0;
      if (t == TRI_COLOR) {
        px[0] = 200;  // an e-paper red, not pure #f00
        px[1] = 20;
        px[2] = 20;
      }
      fwrite(px, 1, 3, f);
    }
  fclose(f);
  return true;
}

// ---------------------------------------------------------------------
// Example data
// ---------------------------------------------------------------------
static std::string heatD() {  // 30 days: 8 unknown, then 22 days with activity
  return "--------0012345431205423551234";
}
static std::string heatT() {
  const char* alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  // heights 0..63 for the 22 known days, with one unknown day inside to show the line break
  int h[22] = {2, 5, 14, 30, 41, 55, 36, 22, 9, 4, 18, 33, 50, 63, 47, 28, 12, 20, 44, 58, 39, 52};
  std::string s(8, '-');
  for (int i = 0; i < 22; i++) s += (i == 8) ? '-' : alpha[h[i]];
  return s;
}
static std::string heatMsg(const char* st = "ok") {
  return std::string("{\"v\":2,\"type\":\"heat\",\"st\":\"") + st +
         "\",\"start\":\"2026-09-29\",\"end\":\"2026-10-28\",\"d\":\"" + heatD() + "\",\"t\":\"" + heatT() +
         "\",\"peak\":\"1.19B\",\"active30\":21}";
}
// 35 days starting on a Sunday: the calendar needs all 6 rows.
static std::string heat35Msg() {
  std::string d, t;
  const char* alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  for (int i = 0; i < 35; i++) {
    d += (char)('1' + i % 5);
    t += alpha[(i * 7 + 5) % 64];
  }
  return "{\"v\":2,\"type\":\"heat\",\"start\":\"2026-09-20\",\"d\":\"" + d + "\",\"t\":\"" + t +
         "\",\"peak\":\"1.30B\",\"active30\":35}";
}

static std::string dashMsg(const char* st = "ok") {
  return std::string("{\"v\":2,\"type\":\"dash\",\"time\":\"10-28 19:40\",\"st\":\"") + st +
         "\",\"total\":{\"tok\":\"7.13B\",\"cost\":\"$2,292.70\"},\"today\":{\"tok\":\"1.19B\",\"cost\":\"$311.23\"},"
         "\"tm\":\"TM 19:39\"}";
}
static std::string quotaMsg(int claudeWk = 64, int codex5h = 53, const char* st = "ok") {
  char b[1024];
  snprintf(b, sizeof(b),
           "{\"v\":2,\"type\":\"quota\",\"st\":\"%s\",\"p\":["
           "{\"n\":\"Claude\",\"plan\":\"Max 5x\",\"st\":\"ok\",\"i\":[{\"l\":\"5h\",\"left\":63,\"rst\":\"1h57m\"},"
           "{\"l\":\"Wk\",\"left\":%d,\"rst\":\"5d8h\"}]},"
           "{\"n\":\"Codex\",\"plan\":\"Plus\",\"i\":[{\"l\":\"5h\",\"left\":%d,\"rst\":\"2h46m\"},"
           "{\"l\":\"Wk\",\"left\":93,\"rst\":\"6d21h\"}]},"
           "{\"n\":\"Antigrav\",\"plan\":\"Pro\",\"i\":[{\"l\":\"Gem\",\"left\":100,\"rst\":\"4h59m\"},"
           "{\"l\":\"G/C\",\"left\":72,\"rst\":\"4h44m\"}]},"
           "{\"n\":\"DeepSeek\",\"plan\":\"PAYG\",\"bal\":\"\xC2\xA5"
           "38.66\"}]}",
           st, claudeWk, codex5h);
  return b;
}
static std::string modelsMsg(const char* st = "ok") {
  return std::string("{\"v\":2,\"type\":\"models\",\"st\":\"") + st +
         "\",\"m\":[[\"claude-opus-5-5\",\"4.30B\",60],[\"claude-sonnet-5-5\",\"969M\",14],[\"gpt-6.1-sol\",\"753M\",11],"
         "[\"deepseek-flash\",\"312M\",4],[\"anthropic/claude-haiku-5-5-20260301\",\"171M\",2]]}";
}
static std::string mouseMsg(const char* body) { return std::string("{\"v\":2,\"type\":\"mouse\",") + body + "}"; }

struct Scenario {
  const char* name;
  std::vector<std::string> lines;
  bool online;
  bool tri;  // false: B/W panel (accent = black)
};

static void feed(ViewState& v, const std::string& line) {
  HandleResult r = handleLine(v, line.c_str(), line.size());
  if (!r.ok) {
    fprintf(stderr, "preview: handleLine failed (%s) for %s\n", r.err, line.c_str());
    exit(2);
  }
}

static bool render(const ViewState& v, bool tri, const std::string& path, int scale) {
  PlaneCanvas canvas;
  U8G2_FOR_ADAFRUIT_GFX u8g2;
  canvas.fillScreen(0xFFFF);
  u8g2.begin(canvas);
  u8g2.setFontMode(1);  // transparent background, like ui.cpp
  u8g2.setFontDirection(0);
  dashv2::draw(canvas, u8g2, v.d, v.online, dashv2::Style{tri ? GXEPD_RED : (uint16_t)0x0000, tri});
  if (!writePpm(canvas, path, scale)) {
    fprintf(stderr, "cannot write %s\n", path.c_str());
    return false;
  }
  printf("wrote %s\n", path.c_str());
  return true;
}

int main(int argc, char** argv) {
  std::string outDir = argc > 1 ? argv[1] : "test/preview/out";
  int scale = argc > 2 ? atoi(argv[2]) : 1;
  if (scale < 1) scale = 1;

  std::vector<Scenario> sc;
  sc.push_back({"normal",
                {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(),
                 mouseMsg("\"st\":\"ok\",\"pct\":68,\"chg\":false,\"at\":\"19:39\"")},
                true, true});
  sc.push_back({"normal_bw", sc.back().lines, true, false});
  sc.push_back({"alert",
                {dashMsg(), quotaMsg(8, 3), modelsMsg(), heatMsg(),
                 mouseMsg("\"st\":\"ok\",\"pct\":12,\"chg\":false,\"at\":\"19:39\"")},
                false,  // OFFLINE badge too
                true});
  sc.push_back({"stale_off",
                {dashMsg("stale"), quotaMsg(64, 53, "stale"), modelsMsg("stale"), heatMsg("stale"),
                 mouseMsg("\"st\":\"off\",\"pct\":null")},
                true, true});
  sc.push_back({"stale_mouse",
                {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(),
                 mouseMsg("\"st\":\"stale\",\"pct\":41,\"at\":\"13:40\"")},
                true, true});
  sc.push_back({"charging",
                {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(),
                 mouseMsg("\"st\":\"ok\",\"pct\":100,\"chg\":true,\"at\":\"19:39\"")},
                true, true});
  sc.push_back({"na_all",
                {dashMsg("na"), "{\"v\":2,\"type\":\"quota\",\"st\":\"na\"}", "{\"v\":2,\"type\":\"models\",\"st\":\"na\"}",
                 "{\"v\":2,\"type\":\"heat\",\"st\":\"na\"}", mouseMsg("\"st\":\"na\"")},
                true, true});
  sc.push_back({"partial", {dashMsg()}, false, true});  // only dash received, the rest NO DATA
  // Worst case for the quota block: 4 providers x 3 items.
  sc.push_back({"stress",
                {dashMsg(),
                 "{\"v\":2,\"type\":\"quota\",\"p\":["
                 "{\"n\":\"Claude\",\"plan\":\"Max 20x\",\"i\":[{\"l\":\"5h\",\"left\":100,\"rst\":\"4h59m\"},"
                 "{\"l\":\"Wk\",\"left\":0,\"rst\":\"6d23h\"},{\"l\":\"Opus\",\"left\":10,\"rst\":\"6d23h\"}]},"
                 "{\"n\":\"Codex\",\"plan\":\"Pro\",\"st\":\"stale\",\"i\":[{\"l\":\"5h\",\"left\":9,\"rst\":\"2h46m\"},"
                 "{\"l\":\"Wk\",\"left\":null},{\"l\":\"Spk\",\"left\":55,\"rst\":\"1d1h\"}]},"
                 "{\"n\":\"Antigrav\",\"plan\":\"Ultra\",\"i\":[{\"l\":\"Gem\",\"left\":100,\"rst\":\"4h59m\"},"
                 "{\"l\":\"G/C\",\"left\":72,\"rst\":\"4h44m\"},{\"l\":\"Fl\",\"left\":1,\"rst\":\"1m\"}]},"
                 "{\"n\":\"DeepSeek\",\"plan\":\"PAYG\",\"bal\":\"\xC2\xA5"
                 "1,038.66\"}]}",
                 modelsMsg(), heat35Msg(), mouseMsg("\"st\":\"ok\",\"pct\":100,\"at\":\"19:39\"")},
                true, true});

  // Optional 3rd argument: a file of real protocol lines (e.g. `epaper_host.py --dry-run-v2` output);
  // lines that are not JSON objects are skipped. Rendered as live.ppm.
  if (argc > 3) {
    FILE* in = fopen(argv[3], "rb");
    if (!in) {
      fprintf(stderr, "cannot read %s\n", argv[3]);
      return 1;
    }
    std::vector<std::string> lines;
    char buf[2048];
    while (fgets(buf, sizeof buf, in)) {
      std::string l(buf);
      while (!l.empty() && (l.back() == '\n' || l.back() == '\r')) l.pop_back();
      if (!l.empty() && l[0] == '{') lines.push_back(l);
    }
    fclose(in);
    sc.push_back({"live", lines, true, true});
  }

  int fail = 0;
  for (const Scenario& s : sc) {
    ViewState v;
    for (const std::string& l : s.lines) feed(v, l);
    v.online = s.online;
    if (!render(v, s.tri, outDir + "/" + s.name + ".ppm", scale)) fail++;
  }

  // Everything missing: v2 screen with no block received at all.
  ViewState empty;
  empty.hasData = true;
  empty.v2 = true;
  empty.online = false;
  if (!render(empty, true, outDir + "/missing.ppm", scale)) fail++;
  return fail ? 1 : 0;
}
