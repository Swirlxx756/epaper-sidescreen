#include "todo_store.h"

#if ENABLE_WIFI

#include <esp_partition.h>
#include <stdlib.h>
#include <string.h>

#include "img_rx.h"

namespace todostore {

static const uint32_t MAGIC = 0x31444F54;  // "TOD1"
static const uint32_t HDR = 16, SECTOR = 4096;
static const uint32_t REGION = ((HDR + IMG_MAX_COMPRESSED + SECTOR - 1) / SECTOR) * SECTOR;
static_assert(REGION == 36864UL, "todo_store region must be 9 x 4096-byte sectors (36864 bytes)");
static_assert(REGION % SECTOR == 0 && REGION >= HDR + IMG_MAX_COMPRESSED, "invalid todo_store region");
static uint32_t curSize = 0, curCrc = 0;
static bool valid = false;

static const esp_partition_t* part() {
  static const esp_partition_t* p = esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_SPIFFS, nullptr);
  return (p && p->size >= REGION) ? p : nullptr;
}

static bool readVerified(uint8_t* out, uint32_t cap, uint32_t& n, uint32_t& c) {
  const esp_partition_t* p = part();
  uint32_t h[4];
  if (!p || esp_partition_read(p, 0, h, sizeof(h)) != ESP_OK) return false;
  if (h[0] != MAGIC || h[1] == 0 || h[1] > IMG_MAX_COMPRESSED || h[1] > cap) return false;
  if (esp_partition_read(p, HDR, out, h[1]) != ESP_OK) return false;
  if (imgrx::crc32(out, h[1]) != h[2]) return false;
  n = h[1];
  c = h[2];
  return true;
}

void begin() {
  valid = false;
  curSize = curCrc = 0;
  const esp_partition_t* p = part();
  uint32_t h[4];
  if (!p || esp_partition_read(p, 0, h, sizeof(h)) != ESP_OK) return;
  if (h[0] != MAGIC || h[1] == 0 || h[1] > IMG_MAX_COMPRESSED) return;
  // Verify stored payload incrementally so boot never needs a 32 KB scratch heap allocation.
  uint8_t chunk[512];
  uint32_t crc = 0, off = 0;
  while (off < h[1]) {
    uint32_t take = h[1] - off;
    if (take > sizeof(chunk)) take = sizeof(chunk);
    if (esp_partition_read(p, HDR + off, chunk, take) != ESP_OK) return;
    crc = imgrx::crc32(chunk, take, crc);
    off += take;
  }
  if (crc != h[2]) return;
  valid = true;
  curSize = h[1];
  curCrc = h[2];
}

bool has() { return valid; }
uint32_t crc() { return valid ? curCrc : 0; }
uint32_t size() { return valid ? curSize : 0; }

bool save(const uint8_t* d, uint32_t n, uint32_t c) {
  const esp_partition_t* p = part();
  valid = false;
  curSize = curCrc = 0;
  if (!p || n == 0 || n > IMG_MAX_COMPRESSED) return false;
  if (esp_partition_erase_range(p, 0, REGION) != ESP_OK) return false;
  if (esp_partition_write(p, HDR, d, n) != ESP_OK) return false;
  uint32_t h[4] = {MAGIC, n, c, 0};
  if (esp_partition_write(p, 0, h, sizeof(h)) != ESP_OK) return false;
  valid = true;
  curSize = n;
  curCrc = c;
  return true;
}

bool load(uint8_t* out, uint32_t cap) {
  if (!valid) return false;
  uint32_t n, c;
  if (!readVerified(out, cap, n, c)) return false;
  return n == curSize && c == curCrc;
}

void clear() {
  valid = false;
  curSize = curCrc = 0;
  const esp_partition_t* p = part();
  if (p) esp_partition_erase_range(p, 0, SECTOR);
}

}  // namespace todostore
#endif
