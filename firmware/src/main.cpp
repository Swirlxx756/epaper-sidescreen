// ESP32 e-paper sidescreen — receives one JSON object per line over USB
// serial or (ENABLE_WIFI) a TCP connection (protocol v1 stats, protocol v2
// dashboard blocks) and renders the v1 Claude-tokens + system screen or the
// v2 dashboard.

#include <Arduino.h>

#include "config.h"
#include "model.h"
#include "protocol.h"
#include "refresh_policy.h"
#include "ui.h"
#if ENABLE_WIFI
#include "net.h"
#include "ota.h"
#include "settings.h"
#endif

static ViewState view;
static uint32_t lastMsgMs = 0;  // 0 = nothing received yet
static RefreshScheduler<ViewState, String> sched;
static bool faultReported = false;
static char readyLine[96];  // "READY <name> <proto> <panel> <w>x<h>", sent on boot and to each TCP client
static char faultLine[160];  // last "DIAG epd fault ..." line, replayed to each new TCP client
static const char STOPPED_LINE[] = "DIAG display stopped (driver fault, see DIAG epd fault); reboot to retry";
static uint32_t rebootAtMs = 0;  // != 0: a new firmware was written, restart at this millis()
static char fwLine[64];          // "DIAG fw version=... test_pattern=N", also sent to each TCP client

// Diagnostic line: USB serial always, and the TCP client if one is connected
// (a board on a charger has no USB host, so faults must reach the WiFi host too).
static void diag(const char* line) {
  Serial.println(line);
  if (strncmp(line, "DIAG epd fault", 14) == 0) strlcpy(faultLine, line, sizeof(faultLine));
#if ENABLE_WIFI
  net::sendLine(line);
#endif
}

// ---------------------------------------------------------------------
// Protocol: parsing lives in protocol.cpp (no Serial there, so every
// transport feeds the same lines). Here: one reply sink per transport, the
// device commands and the serial line reader.
// ---------------------------------------------------------------------
static_assert(MAX_LINE_LEN == PROTO_MAX_LINE_LEN, "serial line buffer and protocol line limit differ");

enum Transport : uint8_t { TR_SERIAL, TR_TCP };

// Replies go back on the transport the line came from.
static Print& sinkFor(Transport t) {
#if ENABLE_WIFI
  if (t == TR_TCP) return net::client();
#endif
  (void)t;
  return Serial;
}

#if ENABLE_WIFI
// Factory reset: WiFi credentials + saved dashboard. `announce`: also print a
// DIAG line (the BOOT button has no reply channel).
static void resetSettings(bool announce) {
  settings::resetAll(millis());
  net::disconnect();
  if (announce) diag("DIAG settings cleared");
}

// A firmware written over WiFi stays "pending verify" until the host can
// reach it again (TCP client) or a valid message arrives; see ota.h.
static void confirmFirmware() {
  static bool done = false;
  if (done) return;
  done = true;
  if (ota::confirm()) diag("DIAG ota confirmed (new firmware kept)");
}

// Same length and every byte equal, without stopping at the first difference.
static bool tokenEquals(const char* a, const char* b) {
  size_t n = strlen(a);
  if (n == 0 || n != strlen(b)) return false;
  uint8_t diff = 0;
  for (size_t i = 0; i < n; i++) diff |= (uint8_t)(a[i] ^ b[i]);
  return diff == 0;
}

// ota_begin: TCP only, pairing code required. On OK the next r.otaSize bytes
// of this connection are the image (net raw mode -> onOtaRaw).
static void runOtaBegin(Transport t, const HandleResult& r, Print& out) {
  if (t != TR_TCP) {
    out.println("ERR tcp_only");
    return;
  }
  char tok[17];
  if (!settings::otaToken(tok, false) || !tokenEquals(tok, r.token)) {
    out.println("ERR ota_token");
    return;
  }
  switch (ota::begin(r.otaSize, r.md5, millis())) {
    case ota::BEGIN_OK: out.println("OK"); break;
    case ota::BEGIN_TOO_BIG: out.println("ERR ota_too_big"); break;
    default: out.println("ERR ota_begin"); break;
  }
}

static void runCommand(Transport t, const HandleResult& r, Print& out) {
  if (r.cmd == CMD_OTA_BEGIN) {
    runOtaBegin(t, r, out);
    return;
  }
  if (t != TR_SERIAL) {  // provisioning is USB-only: nobody on the network may change WiFi settings
    out.println("ERR usb_only");
    return;
  }
  switch (r.cmd) {
    case CMD_WIFI_SCAN:
      if (net::printScan(out))
        out.println("OK");
      else
        out.println("ERR scan_failed");
      break;
    case CMD_WIFI_SET:
      if (!settings::saveWifi(r.ssid, r.pass)) {
        out.println("ERR nvs_write");
        break;
      }
      net::connect(r.ssid, r.pass);  // the result arrives as an unsolicited WIFI status line
      out.println("OK");
      break;
    case CMD_WIFI_STATUS:
      net::printStatus(out);
      out.println("OK");
      break;
    case CMD_WIFI_CLEAR:
      settings::clearWifi();
      net::disconnect();
      out.println("OK");
      break;
    case CMD_RESET_SETTINGS:
      resetSettings(false);
      out.println("OK");
      break;
    case CMD_PAIR: {
      char tok[17];
      if (!settings::otaToken(tok, true)) {
        out.println("ERR nvs_write");
        break;
      }
      net::printPair(out, tok);
      out.println("OK");
      break;
    }
    default:
      out.println("ERR unknown_type");
      break;
  }
}
#endif

// One complete line from `t`. Valid messages (not commands) count as "online".
static void handleInput(Transport t, const char* line, size_t len, bool tooLong) {
  HandleResult r = tooLong ? tooLongResult() : handleLine(view, line, len);
  if (r.blank) return;
  Print& out = sinkFor(t);
  if (!r.ok) {
    out.print("ERR ");
    out.println(r.err);
    return;
  }
  if (r.cmd != CMD_NONE) {
#if ENABLE_WIFI
    runCommand(t, r, out);
    memset(r.pass, 0, sizeof(r.pass));  // do not leave the password / pairing code on the stack longer than needed
    memset(r.token, 0, sizeof(r.token));
#else
    out.println("ERR unsupported");  // this build has no WiFi / NVS
#endif
    return;
  }
#if ENABLE_WIFI
  if (r.kind != KIND_NONE) settings::snapPut(r.kind, line, len);  // goes to NVS later, rate limited
  confirmFirmware();
#endif
  if (r.forceFull) sched.forceFull = true;
  lastMsgMs = millis();
  if (lastMsgMs == 0) lastMsgMs = 1;
  out.println("OK");
}

// Non-blocking: consumes whatever is in the RX buffer.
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
        handleInput(TR_SERIAL, "", 0, true);
      } else {
        buf[len] = '\0';
        handleInput(TR_SERIAL, buf, len, false);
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

#if ENABLE_WIFI
static void onNetStatus() { net::printStatus(Serial); }  // unsolicited, USB only
static void onTcpLine(const char* line, size_t len, bool tooLong) { handleInput(TR_TCP, line, len, tooLong); }

// After READY: the firmware version (so the host can check an upgrade), and a
// standing fault (a host that connects after it still has to learn about it).
static void onTcpClient() {
  confirmFirmware();
  net::client().println(fwLine);
  if (!ui::faulted()) return;
  if (faultLine[0]) net::client().println(faultLine);
  net::client().println(STOPPED_LINE);
}

static void onTcpClientGone() { ota::abort(); }  // half an image is useless; the running firmware is untouched
static size_t otaWant() { return ota::want(); }

static void onOtaRaw(const uint8_t* data, size_t len) {
  Print& out = net::client();
  switch (ota::write(data, len, millis())) {
    case ota::FEED_MORE: return;
    case ota::FEED_OK:
      out.println("OK");
      diag("DIAG ota done, rebooting");
      rebootAtMs = millis() + OTA_REBOOT_DELAY_MS;
      if (rebootAtMs == 0) rebootAtMs = 1;
      return;
    case ota::FEED_MD5: out.println("ERR ota_md5"); break;
    case ota::FEED_WRITE: out.println("ERR ota_write"); break;
    default: out.println("ERR ota_end"); break;
  }
}

// No image bytes for OTA_IDLE_MS: give up, back to lines.
static void pollOtaTimeout() {
  if (!ota::idle(millis(), OTA_IDLE_MS)) return;
  ota::abort();
  net::sendLine("ERR ota_timeout");
}

// BOOT button (GPIO0) held RESET_HOLD_MS at runtime = factory reset. Only read
// after boot, so flashing (BOOT held while resetting) is not affected.
static void pollResetButton() {
  static uint32_t downSince = 0;  // 0 = not pressed
  static bool fired = false;
  if (digitalRead(BOOT_BUTTON_PIN) != LOW) {
    downSince = 0;
    fired = false;
    return;
  }
  uint32_t now = millis();
  if (downSince == 0) downSince = now ? now : 1;
  if (!fired && now - downSince >= RESET_HOLD_MS) {
    fired = true;  // once per press
    resetSettings(true);
  }
}
#endif

// Everything that must keep running while the panel refreshes (~23 s): serial
// replies, WiFi / TCP / UDP service, the reset button. Also the display busy
// callback. NVS writes are NOT done here (loop only); the one blocking call
// that can arrive here is a USB wifi_scan (2-4 s).
static void pollAll() {
  pollSerial();
#if ENABLE_WIFI
  net::poll();
  pollOtaTimeout();
  pollResetButton();
#endif
}

// ---------------------------------------------------------------------
// Refresh policy
// ---------------------------------------------------------------------
static void renderSnapshot(const ViewState& snap, RefreshKind kind) { ui::render(snap, kind == REFRESH_FULL); }
static uint32_t clockMs() { return millis(); }

static void refreshIfNeeded() {
  uint32_t now = millis();
  view.online = isOnline(lastMsgMs, now, OFFLINE_TIMEOUT_MS);

  bool faulted = ui::faulted();
  if (faulted && !faultReported) {
    // Serial / TCP keep working (OK/ERR unchanged); only the display stops.
    diag(STOPPED_LINE);
    faultReported = true;
  }
#if ENABLE_WIFI
  if (ota::active() || rebootAtMs) return;  // no 23 s refresh in the middle of an upgrade
#endif

  sched.policy.dataIntervalMs = (uint32_t)view.d.top.everyS * 1000UL;  // the host's refresh interval
  // Renders a snapshot of `view`; data arriving during the refresh (busy
  // callback) stays pending and only the newest is shown on the next pass.
  sched.tick(view, now, faulted, renderSnapshot, clockMs);
}

// ---------------------------------------------------------------------
void setup() {
  Serial.setRxBufferSize(SERIAL_RX_BUFFER);  // must precede begin()
  Serial.begin(SERIAL_BAUD);
#if ARDUINO_USB_CDC_ON_BOOT
  Serial.setTxTimeoutMs(0);  // don't stall when no host has the port open
#endif

#if ENABLE_WIFI
  // Saved dashboard: replay the stored lines through the normal parser so the
  // boot screen is the last dashboard. lastMsgMs stays 0, so it shows OFFLINE
  // until the host sends something.
  settings::begin(millis());
  for (int k = KIND_DASH; k < KIND_COUNT; k++) {
    const char* saved = settings::snapLine((Kind)k);
    if (saved[0]) handleLine(view, saved, strlen(saved));
  }
  pinMode(BOOT_BUTTON_PIN, INPUT_PULLUP);
#endif

  if (ui::fullRefreshOnly()) {
    sched.policy = {true, EPD_TRI_MIN_REFRESH_MS, 0, 0, EPD_TRI_MAX_IDLE_MS};
  } else {
    sched.policy = {false, MIN_REFRESH_MS, FULL_REFRESH_EVERY, FULL_REFRESH_MS, 0};
  }
  ui::begin(pollAll, diag);
#if EPD_PANEL == PANEL_WS42_TRI
  // Tells the production build (test_pattern=0) from the calibration build.
  snprintf(fwLine, sizeof(fwLine), "DIAG fw version=%s test_pattern=%d", FW_VERSION, EPD_TRI_TEST_PATTERN);
  Serial.println(fwLine);
#else
  snprintf(fwLine, sizeof(fwLine), "DIAG fw version=%s test_pattern=0", FW_VERSION);
#endif
  snprintf(readyLine, sizeof(readyLine), "READY %s %s %s %dx%d", FW_NAME, FW_PROTO, ui::panelName(), ui::width(),
           ui::height());
  Serial.println(readyLine);

#if ENABLE_WIFI
  // WiFi starts after READY (the host waits for it). The first status line is
  // printed here; later changes are reported by net::poll().
  net::Handlers h{};
  h.onStatus = onNetStatus;
  h.onLine = onTcpLine;
  h.ready = readyLine;
  h.onClient = onTcpClient;
  h.onClientGone = onTcpClientGone;
  h.rawWant = otaWant;
  h.onRaw = onOtaRaw;
  net::begin(h);
  char ssid[PROTO_SSID_MAX + 1], pass[PROTO_PASS_MAX + 1];
  if (settings::loadWifi(ssid, pass)) net::connect(ssid, pass);
  memset(pass, 0, sizeof(pass));
  net::printStatus(Serial);
  net::markReported();
#endif

  // Boot screen (full refresh). Stats received while it is on the panel are
  // not marked as shown, so they appear at the next allowed refresh.
  sched.boot(view, ui::faulted(), renderSnapshot, clockMs);
}

void loop() {
  pollAll();
#if ENABLE_WIFI
  settings::service(millis());
  if (rebootAtMs && (int32_t)(millis() - rebootAtMs) >= 0) {  // after the OK / DIAG lines went out
    net::dropClient();
    delay(100);
    ESP.restart();
  }
#endif
  refreshIfNeeded();
  delay(5);
}
