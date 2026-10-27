// ESP32 e-paper sidescreen — receives one JSON object per line over USB
// serial (protocol v1) and renders a Claude-tokens + system dashboard.

#include <Arduino.h>
#include <ArduinoJson.h>

#include "config.h"
#include "model.h"
#include "refresh_policy.h"
#include "ui.h"

static ViewState view;
static bool forceFull = false;
static uint32_t lastMsgMs = 0;  // 0 = nothing received yet
static RefreshPolicy policy;
static RefreshState refreshState;
static String shownSig;
static bool faultReported = false;

// ---------------------------------------------------------------------
// Field conversion: anything missing / null / unparsable -> "--" or -1
// ---------------------------------------------------------------------
static String compact(double n) {
  const char* units[] = {"", "K", "M", "B", "T"};
  int u = 0;
  while (fabs(n) >= 1000 && u < 4) {
    n /= 1000;
    u++;
  }
  return String(n, (u == 0 || n >= 100) ? 0 : 1) + units[u];
}

// Pre-formatted string as-is, numbers compacted (145900000 -> 145.9M).
static String fmtText(JsonVariantConst v) {
  if (v.is<const char*>()) {
    String s = v.as<const char*>();
    s.trim();
    return s.length() ? s : String("--");
  }
  if (v.is<double>()) return compact(v.as<double>());
  return "--";
}

static String fmtCost(JsonVariantConst v) {
  if (v.is<double>()) return "$" + String(v.as<double>(), 2);
  String s = fmtText(v);
  return (s == "--" || s.startsWith("$")) ? s : "$" + s;
}

static String fmtMinutes(JsonVariantConst v) {
  if (!v.is<double>()) return fmtText(v);
  long m = lround(v.as<double>());
  if (m < 0) return "--";
  if (m < 60) return String(m) + "m";
  char buf[16];
  snprintf(buf, sizeof(buf), "%ldh%02ldm", m / 60, m % 60);
  return buf;
}

static String fmtTemp(JsonVariantConst v) {
  if (v.is<double>()) return String(lround(v.as<double>())) + "\xC2\xB0" "C";  // °C
  return fmtText(v);
}

static int toPct(JsonVariantConst v) {
  double d;
  if (v.is<double>()) {
    d = v.as<double>();
  } else if (v.is<const char*>()) {
    const char* s = v.as<const char*>();
    char* end;
    d = strtod(s, &end);
    if (end == s) return -1;
  } else {
    return -1;
  }
  return constrain((int)lround(d), 0, 100);
}

static void parseStats(JsonObjectConst o, Stats& s) {
  s.time = fmtText(o["time"]);
  s.cpu = toPct(o["cpu"]);
  s.mem = toPct(o["mem"]);
  s.disk = toPct(o["disk"]);
  s.netUp = fmtText(o["net_up"]);
  s.netDown = fmtText(o["net_down"]);
  s.hasGpu = !o["gpu"].isNull() || !o["gpu_temp"].isNull();
  s.gpu = toPct(o["gpu"]);
  s.gpuTemp = fmtTemp(o["gpu_temp"]);

  JsonObjectConst tok = o["tok"];  // null object if missing -> all "--"
  s.blockTokens = fmtText(tok["block_tokens"]);
  s.blockCost = fmtCost(tok["block_cost"]);
  s.burn = fmtText(tok["burn_tpm"]);
  s.remain = fmtMinutes(tok["remain_min"]);
  s.todayTokens = fmtText(tok["today_tokens"]);
  s.todayCost = fmtCost(tok["today_cost"]);
}

// ---------------------------------------------------------------------
// Protocol
// ---------------------------------------------------------------------
static void reply(const char* msg) { Serial.println(msg); }

static void replyErr(const String& reason) {
  Serial.print("ERR ");
  Serial.println(reason);
}

static void handleLine(const char* line, size_t len) {
  if (len == 0) return;  // ignore blank lines

  JsonDocument doc;
  DeserializationError err = deserializeJson(doc, line, len);
  if (err) {
    replyErr(String("bad_json ") + err.c_str());
    return;
  }
  if (!doc.is<JsonObject>()) {
    replyErr("not_object");
    return;
  }
  JsonVariantConst ver = doc["v"];
  if (!ver.isNull() && !(ver.is<int>() && ver.as<int>() == 1)) {
    replyErr("bad_version");
    return;
  }
  const char* type = doc["type"];
  if (!type) {
    replyErr("missing_type");
    return;
  }

  if (strcmp(type, "stats") == 0) {
    parseStats(doc.as<JsonObjectConst>(), view.s);
    view.hasData = true;
  } else if (strcmp(type, "ping") == 0) {
    // heartbeat only
  } else if (strcmp(type, "full_refresh") == 0) {
    forceFull = true;
  } else {
    replyErr("unknown_type");
    return;
  }
  lastMsgMs = millis();
  if (lastMsgMs == 0) lastMsgMs = 1;
  reply("OK");
}

// Non-blocking: consumes whatever is in the RX buffer. Also called from the
// display busy callback, so it keeps answering while the panel refreshes.
static void pollSerial() {
  static char buf[MAX_LINE_LEN + 1];
  static size_t len = 0;
  static bool tooLong = false;

  while (Serial.available() > 0) {
    int c = Serial.read();
    if (c < 0) break;
    if (c == '\r') continue;
    if (c == '\n') {
      if (tooLong) {
        replyErr("too_long");
      } else {
        buf[len] = '\0';
        handleLine(buf, len);
      }
      len = 0;
      tooLong = false;
      continue;
    }
    if (tooLong) continue;  // drop the rest of an oversized line
    if (len >= MAX_LINE_LEN) {
      tooLong = true;
      len = 0;
      continue;
    }
    buf[len++] = (char)c;
  }
}

// ---------------------------------------------------------------------
// Refresh policy
// ---------------------------------------------------------------------
static void refreshIfNeeded() {
  uint32_t now = millis();
  // Offline is judged from message arrival only, independent of refreshes.
  view.online = lastMsgMs != 0 && now - lastMsgMs < OFFLINE_TIMEOUT_MS;

  bool faulted = ui::faulted();
  if (faulted && !faultReported) {
    // Serial keeps working (OK/ERR unchanged); only the display stops.
    Serial.println("DIAG display stopped (driver fault, see DIAG epd fault); reboot to retry");
    faultReported = true;
  }

  String sig = view.signature();
  RefreshKind kind = decideRefresh(policy, refreshState, now, sig != shownSig, forceFull, view.hasData, faulted);
  if (kind == REFRESH_NONE) return;

  // Render a snapshot: the busy callback may update `view` meanwhile; only
  // the newest data survives and is picked up on the next pass.
  ViewState snap = view;
  forceFull = false;
  shownSig = sig;
  ui::render(snap, kind == REFRESH_FULL);
  noteRefresh(refreshState, kind, millis(), snap.hasData);
}

// ---------------------------------------------------------------------
void setup() {
  Serial.setRxBufferSize(SERIAL_RX_BUFFER);  // must precede begin()
  Serial.begin(SERIAL_BAUD);
#if ARDUINO_USB_CDC_ON_BOOT
  Serial.setTxTimeoutMs(0);  // don't stall when no host has the port open
#endif

  if (ui::fullRefreshOnly()) {
    policy = {true, EPD_TRI_MIN_REFRESH_MS, 0, 0, EPD_TRI_MAX_IDLE_MS};
  } else {
    policy = {false, MIN_REFRESH_MS, FULL_REFRESH_EVERY, FULL_REFRESH_MS, 0};
  }
  ui::begin(pollSerial);
  Serial.printf("READY %s %s %s %dx%d\n", FW_NAME, FW_PROTO, ui::panelName(), ui::width(), ui::height());

  // Boot screen (full refresh).
  if (!ui::faulted()) ui::render(view, true);
  shownSig = view.signature();
  noteRefresh(refreshState, REFRESH_FULL, millis(), false);
}

void loop() {
  pollSerial();
  refreshIfNeeded();
  delay(5);
}
