#pragma once

// =====================================================================
//  1. Panel selection — change EPD_PANEL to match the label on the back
//     of your display (or pass -DEPD_PANEL=... in platformio.ini).
// =====================================================================
#define PANEL_GDEY042T81 1  // 4.2"  400x300  B/W  (Waveshare 4.2" V2, SSD1683)  [default]
#define PANEL_GDEY029T94 2  // 2.9"  296x128  B/W  (Waveshare 2.9" V2, SSD1680)
#define PANEL_GDEY075T7  3  // 7.5"  800x480  B/W  (Waveshare 7.5" V2, UC8179)

#ifndef EPD_PANEL
#define EPD_PANEL PANEL_GDEY042T81
#endif

// =====================================================================
//  2. Pins — set by board (env in platformio.ini). Edit the ESP32-S3
//     block if you wired the display differently.
// =====================================================================
#if defined(BOARD_WAVESHARE_ESP32)
// Waveshare e-Paper ESP32 Driver Board: fixed wiring, do not change.
#define EPD_SCK  13
#define EPD_MOSI 14
#define EPD_CS   15
#define EPD_DC   27
#define EPD_RST  26
#define EPD_BUSY 25

#elif defined(BOARD_ESP32S3)
// ESP32-S3 DevKitC + jumper cables (adapter: VCC->3V3, GND->GND, then below).
#ifndef EPD_SCK
#define EPD_SCK  12  // CLK
#endif
#ifndef EPD_MOSI
#define EPD_MOSI 11  // DIN
#endif
#ifndef EPD_CS
#define EPD_CS   10
#endif
#ifndef EPD_DC
#define EPD_DC   9
#endif
#ifndef EPD_RST
#define EPD_RST  8
#endif
#ifndef EPD_BUSY
#define EPD_BUSY 7
#endif

#else
#error "Unknown board: build with -DBOARD_WAVESHARE_ESP32 or -DBOARD_ESP32S3 (use a platformio.ini env)"
#endif

#define EPD_MISO -1  // e-paper is write-only

// Reset pulse in ms. Waveshare boards/HATs with the "clever" reset circuit
// need a short pulse (2). Try 10 if a bare panel does not wake up.
#ifndef EPD_RESET_MS
#define EPD_RESET_MS 2
#endif

// =====================================================================
//  3. Behaviour
// =====================================================================
#define SERIAL_BAUD          115200
#define SERIAL_RX_BUFFER     4096       // bytes buffered while the panel refreshes
#define MAX_LINE_LEN         1024       // protocol v1 line limit
#define MIN_REFRESH_MS       5000UL     // min gap between two refreshes
#define FULL_REFRESH_EVERY   20         // full refresh after N partial ones
#define FULL_REFRESH_MS      (30UL * 60UL * 1000UL)
#define OFFLINE_TIMEOUT_MS   60000UL    // no valid message for this long -> OFFLINE

#define FW_NAME    "epaper-sidescreen"
#define FW_PROTO   "v1"
