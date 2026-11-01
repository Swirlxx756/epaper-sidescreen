#include "weather_net.h"

#if ENABLE_WIFI

#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <time.h>

#include <atomic>

#include "weather_parse.h"

namespace wxnet {

// TLS: the server certificate chain is verified against ISRG Root X1 (Let's Encrypt's root, valid until
// 2035-06-04; api.open-meteo.com chains to it, checked with `openssl s_client -CAfile` on 2026-11-02).
// If Let's Encrypt or the host change roots, fetches fail with err "tls" and this PEM must be replaced.
// Certificate validity needs the clock, hence the SNTP wait in the task.
static const char ISRG_ROOT_X1[] =
    "-----BEGIN CERTIFICATE-----\n"
    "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\n"
    "-----END CERTIFICATE-----\n"
    "\n"
    "# ISRG Root X2\n";

static const uint32_t SNTP_WAIT_MS = 15000;
static const size_t BODY_MAX = 12 * 1024;  // a real answer is ~1.7 KB
static const size_t MIN_HEAP = 70 * 1024;  // TLS handshake needs ~40 KB contiguous-ish

enum : uint8_t { IDLE = 0, RUNNING, DONE };
static std::atomic<uint8_t> state{IDLE};
static bool resOk;
static wxb::WeatherB resData;
static char resErr[24];
static double argLat, argLon;
static char argPlace[WX_PLACE_MAX + 1];

static void finish(bool ok, const char* err) {
  resOk = ok;
  strlcpy(resErr, err, sizeof(resErr));
  state.store(DONE);
}

static bool clockSet() { return time(nullptr) > 1700000000L; }  // 2023-11

static void task(void*) {
  if (WiFi.status() != WL_CONNECTED) {
    finish(false, "no_wifi");
    vTaskDelete(nullptr);
    return;
  }
  if (!clockSet()) {
    configTime(0, 0, "pool.ntp.org", "time.cloudflare.com", "ntp.aliyun.com");
    uint32_t t0 = millis();
    while (!clockSet() && millis() - t0 < SNTP_WAIT_MS) vTaskDelay(pdMS_TO_TICKS(200));
  }
  if (!clockSet()) {
    finish(false, "sntp");
    vTaskDelete(nullptr);
    return;
  }
  if (ESP.getMaxAllocHeap() < MIN_HEAP / 2 || ESP.getFreeHeap() < MIN_HEAP) {
    finish(false, "low_mem");
    vTaskDelete(nullptr);
    return;
  }

  static char url[640];
  if (!wxb::requestUrl(argLat, argLon, url, sizeof(url))) {
    finish(false, "url");
    vTaskDelete(nullptr);
    return;
  }

  String body;
  char err[24] = "";
  {
    WiFiClientSecure client;
    client.setCACert(ISRG_ROOT_X1);
    client.setTimeout(10);  // seconds
    HTTPClient http;
    http.setConnectTimeout(10000);
    http.setTimeout(10000);
    http.useHTTP10(true);  // no chunked encoding: the body is plain JSON
    if (!http.begin(client, url)) {
      strlcpy(err, "tls", sizeof(err));
    } else {
      int code = http.GET();
      if (code == HTTP_CODE_OK) {
        int n = http.getSize();
        if (n > (int)BODY_MAX) {
          strlcpy(err, "too_big", sizeof(err));
        } else {
          body = http.getString();
        }
      } else if (code < 0) {
        strlcpy(err, "tls", sizeof(err));  // connect / handshake / certificate / timeout
      } else {
        snprintf(err, sizeof(err), "http_%d", code);
      }
      http.end();
    }
  }
  if (err[0] || body.length() == 0 || body.length() > BODY_MAX) {
    finish(false, err[0] ? err : "empty");
    vTaskDelete(nullptr);
    return;
  }
  if (!wxb::parseOpenMeteo(body.c_str(), body.length(), argPlace, resData)) {
    finish(false, "parse");
    vTaskDelete(nullptr);
    return;
  }
  finish(true, "");
  vTaskDelete(nullptr);
}

bool start(double lat, double lon, const char* place) {
  uint8_t expected = IDLE;
  if (!state.compare_exchange_strong(expected, RUNNING)) return false;  // running, or a result not taken yet
  argLat = lat;
  argLon = lon;
  strlcpy(argPlace, place, sizeof(argPlace));
  if (xTaskCreate(task, "wxfetch", 16384, nullptr, 1, nullptr) != pdPASS) {
    finish(false, "task");
  }
  return true;
}

bool busy() { return state.load() == RUNNING; }

bool take(bool& ok, wxb::WeatherB& out, char* err, size_t errN) {
  if (state.load() != DONE) return false;
  ok = resOk;
  if (ok) out = resData;
  strlcpy(err, resErr, errN);
  state.store(IDLE);
  return true;
}

}  // namespace wxnet
#endif
