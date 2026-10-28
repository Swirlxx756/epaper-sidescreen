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
// 15 weeks: start 2026-07-20 (a Monday) .. 2026-10-28 = 101 days. First 60 unknown, then 41 days with activity.
static std::string heatD() {
  std::string s(60, '-');
  const char* tail = "00123454312054235512340123245335421101234";  // 41 chars
  s += tail;
  return s;
}
static std::string heatT() {
  const char* alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  // heights 0..63 for the 41 known days, with one unknown day inside to show the break
  int h[41] = {2, 5, 14, 30, 41, 55, 36, 22, 9, 4, 18, 33, 50, 63, 47, 28, 12, 20, 44, 58, 39,
               52, 31, 6, 3, 27, 45, 60, 49, 35, 17, 8, 24, 40, 56, 62, 46, 29, 38, 51, 57};
  std::string s(60, '-');
  for (int i = 0; i < 41; i++) s += (i == 12) ? '-' : alpha[h[i]];
  return s;
}
static std::string heatMsg(const char* st = "ok", int rows = 7) {
  std::string d = heatD();  // with rows=5 the same window is just laid out in 5-row columns
  return std::string("{\"v\":2,\"type\":\"heat\",\"st\":\"") + st +
         "\",\"start\":\"2026-07-20\",\"end\":\"2026-10-28\",\"rows\":" + std::to_string(rows) + ",\"d\":\"" + d +
         "\",\"t\":\"" + heatT() + "\",\"peak\":\"1.41B\",\"active\":41}";
}
// 101 days, all known, every level used.
static std::string heatFullMsg(int rows, int days = 101) {
  std::string d, t;
  const char* alpha = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
  for (int i = 0; i < days; i++) {
    d += (char)('0' + (i * 7 + i / 5) % 6);
    t += alpha[(i * 11 + 3) % 64];
  }
  return "{\"v\":2,\"type\":\"heat\",\"start\":\"2026-07-20\",\"rows\":" + std::to_string(rows) + ",\"d\":\"" + d + "\",\"t\":\"" +
         t + "\",\"peak\":\"1.30B\",\"active\":" + std::to_string(days) + "}";
}

static std::string dashMsg(const char* st = "ok", const char* tok = "1,430,736,150") {
  return std::string("{\"v\":2,\"type\":\"dash\",\"st\":\"") + st + "\",\"time\":\"10-28 20:20\",\"main\":{\"l\":\"TODAY\",\"tok\":\"" +
         tok + "\",\"cost\":\"$363.69\"},\"alt\":{\"l\":\"TOTAL\",\"tok\":\"7.43B\"}}";
}
static std::string quotaMsg(int claudeWk = 60, int codex5h = 53, const char* st = "ok", int argon = 0) {
  char b[1200];
  snprintf(b, sizeof(b),
           "{\"v\":2,\"type\":\"quota\",\"st\":\"%s\",\"p\":["
           "{\"n\":\"Claude\",\"plan\":\"Max 5x\",\"st\":\"ok\",\"i\":[{\"l\":\"5h\",\"left\":83,\"rst\":\"4h29m\"},"
           "{\"l\":\"Wk\",\"left\":%d,\"rst\":\"5d7h\"}]},"
           "{\"n\":\"Codex\",\"plan\":\"Plus\",\"i\":[{\"l\":\"5h\",\"left\":%d,\"rst\":\"1h55m\"},"
           "{\"l\":\"Wk\",\"left\":93,\"rst\":\"6d20h\"}]},"
           "{\"n\":\"Antigrav\",\"plan\":\"Pro\",\"i\":[{\"l\":\"5h\",\"left\":100,\"rst\":\"4h59m\"},"
           "{\"l\":\"Wk\",\"left\":97,\"rst\":\"1d20h\"}],\"txt\":[{\"s\":\"C/G 72%%/64%%\"},{\"s\":\"4 Argon %d%%\",\"w\":%d}]},"
           "{\"n\":\"DeepSeek\",\"plan\":\"PAYG\",\"bal\":\"\xC2\xA5"
           "38.66\"}]}",
           st, claudeWk, codex5h, argon, argon <= 10 ? 1 : 0);
  return b;
}
static std::string modelsMsg(const char* st = "ok", const char* scope = "TODAY") {
  return std::string("{\"v\":2,\"type\":\"models\",\"st\":\"") + st + "\",\"scope\":\"" + scope +
         "\",\"m\":[[\"claude-opus-5-5\",\"750M\",52],[\"claude-sonnet-5-5\",\"403M\",28],[\"gpt-6.1-sol\",\"153M\",10],"
         "[\"deepseek-flash\",\"62M\",4],[\"anthropic/claude-haiku-5-5-20260301\",\"31M\",2]]}";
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
  // preview.exe [outDir] [scale] [lines-file ...]
  // Every lines-file (one protocol message per line, e.g. `epaper_host.py --dry-run-v2` output; lines that
  // are not JSON objects are skipped) is rendered as <outDir>/<file name without extension>.ppm.
  std::string outDir = argc > 1 ? argv[1] : "test/preview/out";
  int scale = argc > 2 ? atoi(argv[2]) : 1;
  if (scale < 1) scale = 1;

  std::vector<Scenario> sc;
  const char* okMouse = "\"st\":\"ok\",\"pct\":68,\"chg\":false,\"at\":\"19:39\"";
  sc.push_back({"normal", {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(), mouseMsg(okMouse)}, true, true});
  sc.push_back({"normal_bw", sc.back().lines, true, false});
  sc.push_back({"rows5", {dashMsg(), quotaMsg(), modelsMsg("ok", "TOTAL"), heatMsg("ok", 5), mouseMsg(okMouse)}, true, true});
  sc.push_back({"short_window", {dashMsg(), quotaMsg(), modelsMsg(), heatFullMsg(7, 30), mouseMsg(okMouse)}, true, true});
  sc.push_back({"full_r7", {dashMsg(), quotaMsg(), modelsMsg(), heatFullMsg(7), mouseMsg(okMouse)}, true, true});
  sc.push_back({"full_r5", {dashMsg(), quotaMsg(), modelsMsg(), heatFullMsg(5), mouseMsg(okMouse)}, true, true});
  sc.push_back({"alert",
                {dashMsg(), quotaMsg(8, 3, "ok", 0), modelsMsg(), heatMsg(), mouseMsg("\"st\":\"ok\",\"pct\":12,\"chg\":false,\"at\":\"19:39\"")},
                false,  // offline icon too
                true});
  sc.push_back({"stale_off",
                {dashMsg("stale"), quotaMsg(60, 53, "stale", 5), modelsMsg("stale"), heatMsg("stale"),
                 mouseMsg("\"st\":\"off\",\"pct\":null")},
                true, true});
  sc.push_back({"stale_mouse",
                {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(), mouseMsg("\"st\":\"stale\",\"pct\":41,\"at\":\"13:40\"")},
                true, true});
  sc.push_back({"charging",
                {dashMsg(), quotaMsg(), modelsMsg(), heatMsg(), mouseMsg("\"st\":\"ok\",\"pct\":100,\"chg\":true,\"at\":\"19:39\"")},
                true, true});
  sc.push_back({"na_all",
                {dashMsg("na"), "{\"v\":2,\"type\":\"quota\",\"st\":\"na\"}", "{\"v\":2,\"type\":\"models\",\"st\":\"na\"}",
                 "{\"v\":2,\"type\":\"heat\",\"st\":\"na\"}", mouseMsg("\"st\":\"na\"")},
                true, true});
  sc.push_back({"partial", {dashMsg()}, false, true});  // only dash received, the rest NO DATA
  // Font fallback for the big number: 10 / 13 / 15 digits.
  sc.push_back({"bignum_short", {dashMsg("ok", "86,420"), quotaMsg(), modelsMsg(), heatMsg(), mouseMsg(okMouse)}, true, true});
  sc.push_back({"bignum_long", {dashMsg("ok", "12,430,736,150,999"), quotaMsg(), modelsMsg(), heatMsg(), mouseMsg(okMouse)}, true, true});
  // Old-format dash (no main / alt): must not crash, shows "--".
  sc.push_back({"old_dash",
                {"{\"v\":2,\"type\":\"dash\",\"time\":\"10-28 19:40\",\"total\":{\"tok\":\"7.13B\",\"cost\":\"$2,292.70\"},"
                 "\"today\":{\"tok\":\"1.19B\",\"cost\":\"$311.23\"},\"tm\":\"TM 19:39\"}",
                 quotaMsg(), modelsMsg(), heatMsg(), mouseMsg(okMouse)},
                true, true});
  // Worst case for the quota block: 4 providers, 3 items each, long text lines.
  sc.push_back({"stress",
                {dashMsg(),
                 "{\"v\":2,\"type\":\"quota\",\"p\":["
                 "{\"n\":\"Claude\",\"plan\":\"Max 20x\",\"i\":[{\"l\":\"5h\",\"left\":100,\"rst\":\"4h59m\"},"
                 "{\"l\":\"Wk\",\"left\":0,\"rst\":\"6d23h\"},{\"l\":\"Opus\",\"left\":10,\"rst\":\"6d23h\"}]},"
                 "{\"n\":\"Codex\",\"plan\":\"Pro\",\"st\":\"stale\",\"i\":[{\"l\":\"5h\",\"left\":9,\"rst\":\"2h46m\"},"
                 "{\"l\":\"Wk\",\"left\":null},{\"l\":\"Spk\",\"left\":55,\"rst\":\"1d1h\"}]},"
                 "{\"n\":\"Antigrav\",\"plan\":\"Ultra\",\"i\":[{\"l\":\"5h\",\"left\":100,\"rst\":\"4h59m\"},"
                 "{\"l\":\"Wk\",\"left\":72,\"rst\":\"4h44m\"}],\"txt\":[{\"s\":\"C/G 72%/64%\"},{\"s\":\"4 Argon 0%\",\"w\":1},{\"s\":\"x\"}]},"
                 "{\"n\":\"DeepSeek\",\"plan\":\"PAYG\",\"bal\":\"\xC2\xA5"
                 "1,038.66\"}]}",
                 modelsMsg(), heatFullMsg(7), mouseMsg("\"st\":\"ok\",\"pct\":100,\"at\":\"19:39\"")},
                true, true});

  for (int i = 3; i < argc; i++) {
    FILE* in = fopen(argv[i], "rb");
    if (!in) {
      fprintf(stderr, "cannot read %s\n", argv[i]);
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
    std::string name = argv[i];  // keep the string alive: Scenario stores a pointer
    size_t slash = name.find_last_of("/\\");
    if (slash != std::string::npos) name = name.substr(slash + 1);
    size_t dot = name.find_last_of('.');
    if (dot != std::string::npos) name = name.substr(0, dot);
    static std::vector<std::string> names;
    names.reserve(argc);
    names.push_back(name);
    sc.push_back({names.back().c_str(), lines, true, true});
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
