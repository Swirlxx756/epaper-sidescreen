#pragma once
// Serial / WiFi / BLE independent protocol layer: one JSON line in, the view
// model updated, a reply decided. Nothing here touches Serial, so the same
// function can be fed by any transport and tested on the host.
//
// Protocol v1: stats / ping / full_refresh.            (README §6)
// Protocol v2: dash / quota / models / heat / mouse    (docs/dashboard-v2-protocol.md)
//              plus v2 ping / full_refresh.

#include <stddef.h>

#include "model.h"

// One line (without the trailing '\n') may be at most this long. Keep in
// step with MAX_LINE_LEN in config.h (the serial buffer).
#define PROTO_MAX_LINE_LEN 1024

struct HandleResult {
  bool ok = false;         // reply "OK"; otherwise reply "ERR <err>"
  bool blank = false;      // empty line: ignore, no reply at all
  bool forceFull = false;  // full_refresh: the next refresh must be a full one
  char err[48] = "";       // error text without the "ERR " prefix, e.g. "bad_version"
};

// Parse `line` and, if valid, update `view` (hasData / v2 / stats / blocks).
// On error `view` is left unchanged. Error texts:
//   bad_json <ArduinoJson error>, not_object, bad_version, missing_type,
//   unknown_type, too_long, missing_field <name>, bad_field <name>
HandleResult handleLine(ViewState& view, const char* line, size_t len);

// The transport dropped an oversized line before it got here.
HandleResult tooLongResult();
