#include "settings.h"

#if ENABLE_WIFI

#include <Preferences.h>
#include <string.h>

#include "snap_flush_policy.h"

namespace settings {

static const char* NS_WIFI = "wifi";
static const char* NS_SNAP = "snap";
static const char* NS_OTA = "ota";
// Index = Kind (KIND_NONE unused).
static const char* const SNAP_KEY[KIND_COUNT] = {nullptr, "dash", "quota", "models", "heat", "mouse"};

static char lines[KIND_COUNT][PROTO_MAX_LINE_LEN + 1];  // RAM copy, "" = none
static bool lineDirty[KIND_COUNT];
static SnapFlushPolicy policy(SNAP_FLUSH_MIN_MS);

void begin(uint32_t now) {
  bool any = false;
  Preferences p;
  if (p.begin(NS_SNAP, true)) {  // read-only; fails on a never-written namespace
    for (int k = 1; k < KIND_COUNT; k++) {
      if (!p.isKey(SNAP_KEY[k])) continue;
      size_t n = p.getString(SNAP_KEY[k], lines[k], sizeof(lines[k]));
      lines[k][n < sizeof(lines[k]) ? n : sizeof(lines[k]) - 1] = '\0';
      if (n > 0) any = true;
    }
    p.end();
  }
  policy.begin(now, !any);
}

bool loadWifi(char* ssid, char* pass) {
  ssid[0] = pass[0] = '\0';
  Preferences p;
  if (!p.begin(NS_WIFI, true)) return false;
  size_t n = p.isKey("ssid") ? p.getString("ssid", ssid, PROTO_SSID_MAX + 1) : 0;
  if (n > 0 && p.isKey("pass")) p.getString("pass", pass, PROTO_PASS_MAX + 1);
  p.end();
  if (n == 0) ssid[0] = pass[0] = '\0';
  return n > 0;
}

bool saveWifi(const char* ssid, const char* pass) {
  Preferences p;
  if (!p.begin(NS_WIFI, false)) return false;
  bool ok = p.putString("ssid", ssid) == strlen(ssid);
  // Open network: no "pass" key (putString returns 0 for "" too, so it cannot signal an error).
  if (strlen(pass) == 0)
    p.remove("pass");
  else
    ok = ok && p.putString("pass", pass) == strlen(pass);
  p.end();
  return ok;
}

void clearWifi() {
  Preferences p;
  if (p.begin(NS_WIFI, false)) {
    p.clear();
    p.end();
  }
}

bool otaToken(char* out, bool create) {
  out[0] = '\0';
  Preferences p;
  if (p.begin(NS_OTA, true)) {  // read-only; fails on a never-written namespace
    size_t n = p.isKey("token") ? p.getString("token", out, 17) : 0;
    p.end();
    if (n == 17 && out[0]) return true;  // getString counts the terminator
    out[0] = '\0';
  }
  if (!create) return false;
  char tok[17];
  for (int i = 0; i < 2; i++) snprintf(tok + i * 8, 9, "%08lx", (unsigned long)esp_random());
  if (!p.begin(NS_OTA, false)) return false;
  bool ok = p.putString("token", tok) == 16;
  p.end();
  if (ok) memcpy(out, tok, sizeof(tok));
  return ok;
}

const char* snapLine(Kind k) { return (k > KIND_NONE && k < KIND_COUNT) ? lines[k] : ""; }

void snapPut(Kind k, const char* line, size_t len) {
  if (k <= KIND_NONE || k >= KIND_COUNT || len == 0 || len > PROTO_MAX_LINE_LEN) return;
  if (strlen(lines[k]) == len && memcmp(lines[k], line, len) == 0) return;  // unchanged
  memcpy(lines[k], line, len);
  lines[k][len] = '\0';
  lineDirty[k] = true;
  policy.markDirty();
}

void service(uint32_t now) {
  if (!policy.due(now)) return;
  bool failed = false;
  Preferences p;
  if (!p.begin(NS_SNAP, false)) {
    failed = true;
  } else {
    for (int k = 1; k < KIND_COUNT; k++) {
      if (!lineDirty[k]) continue;
      size_t n = strlen(lines[k]);
      if (p.putString(SNAP_KEY[k], lines[k]) == n)
        lineDirty[k] = false;
      else
        failed = true;
    }
    p.end();
  }
  policy.noteFlushed(now, failed);  // failed: retried after the next gap
}

void resetAll(uint32_t now) {
  clearWifi();
  Preferences p;
  for (const char* ns : {NS_SNAP, NS_OTA}) {
    if (p.begin(ns, false)) {
      p.clear();
      p.end();
    }
  }
  memset(lines, 0, sizeof(lines));
  memset(lineDirty, 0, sizeof(lineDirty));
  policy.restart(now);
}

}  // namespace settings
#endif
