#pragma once
// Serial / WiFi / BLE independent protocol layer: one JSON line in, the view
// model updated, a reply decided. Nothing here touches Serial, so the same
// function can be fed by any transport and tested on the host.
//
// Protocol v1: stats / ping / full_refresh.            (README §6)
// Protocol v2: dash / quota / models / heat / mouse    (docs/dashboard-v2-protocol.md)
//              plus v2 ping / full_refresh.

#include <stddef.h>
#include <stdint.h>

#include "model.h"

// One line (without the trailing '\n') may be at most this long. Keep in
// step with MAX_LINE_LEN in config.h (the serial buffer).
#define PROTO_MAX_LINE_LEN 1024

// Which v2 data block a line carried (set only when the line was accepted).
enum Kind : uint8_t { KIND_NONE = 0, KIND_DASH, KIND_QUOTA, KIND_MODELS, KIND_HEAT, KIND_MOUSE, KIND_COUNT };

// Device commands (v2 only). They never touch `view`; the transport layer
// executes them (and refuses them on WiFi: they are USB-only, except
// ota_begin which is TCP-only).
enum Cmd : uint8_t {
  CMD_NONE = 0,
  CMD_WIFI_SCAN,
  CMD_WIFI_SET,
  CMD_WIFI_STATUS,
  CMD_WIFI_CLEAR,
  CMD_RESET_SETTINGS,
  CMD_PAIR,
  CMD_OTA_BEGIN
};

#define PROTO_SSID_MAX 32         // bytes
#define PROTO_PASS_MAX 63         // bytes
#define PROTO_TOKEN_MAX 32        // bytes
#define PROTO_OTA_SIZE_MAX 16777215UL

struct HandleResult {
  bool ok = false;         // reply "OK"; otherwise reply "ERR <err>"
  bool blank = false;      // empty line: ignore, no reply at all
  bool forceFull = false;  // full_refresh: the next refresh must be a full one
  char err[48] = "";       // error text without the "ERR " prefix, e.g. "bad_version"
  Kind kind = KIND_NONE;   // v2 data block accepted (so the caller can store the raw line)
  Cmd cmd = CMD_NONE;      // device command accepted (ok is true; the caller executes it)
  char ssid[PROTO_SSID_MAX + 1] = "";  // CMD_WIFI_SET only
  char pass[PROTO_PASS_MAX + 1] = "";  // CMD_WIFI_SET only; may be empty (open network)
  uint32_t otaSize = 0;                    // CMD_OTA_BEGIN only: image bytes that follow the OK
  char md5[33] = "";                       // CMD_OTA_BEGIN only: lowercase hex
  char token[PROTO_TOKEN_MAX + 1] = "";    // CMD_OTA_BEGIN only: pairing code
};

// Parse `line` and, if valid, update `view` (hasData / v2 / stats / blocks).
// On error `view` is left unchanged. Error texts:
//   bad_json <ArduinoJson error>, not_object, bad_version, missing_type,
//   unknown_type, too_long, missing_field <name>, bad_field <name>
// The device commands wifi_scan / wifi_set / wifi_status / wifi_clear /
// reset_settings need "v":2 (else bad_version); wifi_set validates ssid
// (1..32 bytes, required) and pass (0..63 bytes, missing = empty). pair
// takes no fields; ota_begin needs size (1..16777215), md5 (32 hex digits,
// returned lowercase) and token (1..32 bytes).
HandleResult handleLine(ViewState& view, const char* line, size_t len);

// The transport dropped an oversized line before it got here.
HandleResult tooLongResult();
