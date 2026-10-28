// ESP32 e-paper sidescreen — receives one JSON object per line over USB
// serial (protocol v1 stats, protocol v2 dashboard blocks) and renders the
// v1 Claude-tokens + system screen or the v2 dashboard.

#include <Arduino.h>

#include "config.h"
#include "model.h"
#include "protocol.h"
#include "refresh_policy.h"
#include "ui.h"

static ViewState view;
static uint32_t lastMsgMs = 0;  // 0 = nothing received yet
static RefreshScheduler<ViewState, String> sched;
static bool faultReported = false;

// ---------------------------------------------------------------------
// Protocol: parsing lives in protocol.cpp (no Serial there, so WiFi / BLE
// can feed the same lines). This is only the serial side.
// ---------------------------------------------------------------------
static_assert(MAX_LINE_LEN == PROTO_MAX_LINE_LEN, "serial line buffer and protocol line limit differ");

static void replyResult(const HandleResult& r) {
  if (r.blank) return;
  if (!r.ok) {
    Serial.print("ERR ");
    Serial.println(r.err);
    return;
  }
  if (r.forceFull) sched.forceFull = true;
  lastMsgMs = millis();
  if (lastMsgMs == 0) lastMsgMs = 1;
  Serial.println("OK");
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
        replyResult(tooLongResult());
      } else {
        buf[len] = '\0';
        replyResult(handleLine(view, buf, len));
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
static void renderSnapshot(const ViewState& snap, RefreshKind kind) { ui::render(snap, kind == REFRESH_FULL); }
static uint32_t clockMs() { return millis(); }

static void refreshIfNeeded() {
  uint32_t now = millis();
  view.online = isOnline(lastMsgMs, now, OFFLINE_TIMEOUT_MS);

  bool faulted = ui::faulted();
  if (faulted && !faultReported) {
    // Serial keeps working (OK/ERR unchanged); only the display stops.
    Serial.println("DIAG display stopped (driver fault, see DIAG epd fault); reboot to retry");
    faultReported = true;
  }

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

  if (ui::fullRefreshOnly()) {
    sched.policy = {true, EPD_TRI_MIN_REFRESH_MS, 0, 0, EPD_TRI_MAX_IDLE_MS};
  } else {
    sched.policy = {false, MIN_REFRESH_MS, FULL_REFRESH_EVERY, FULL_REFRESH_MS, 0};
  }
  ui::begin(pollSerial);
#if EPD_PANEL == PANEL_WS42_TRI
  // Tells the production build (test_pattern=0) from the calibration build.
  Serial.printf("DIAG fw version=%s test_pattern=%d\n", FW_VERSION, EPD_TRI_TEST_PATTERN);
#endif
  Serial.printf("READY %s %s %s %dx%d\n", FW_NAME, FW_PROTO, ui::panelName(), ui::width(), ui::height());

  // Boot screen (full refresh). Stats received while it is on the panel are
  // not marked as shown, so they appear at the next allowed refresh.
  sched.boot(view, ui::faulted(), renderSnapshot, clockMs);
}

void loop() {
  pollSerial();
  refreshIfNeeded();
  delay(5);
}
