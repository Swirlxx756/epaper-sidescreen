#!/bin/bash
# Build the offline preview and render the example screens to PPM files.
# Run from firmware/:   bash test/preview/run.sh [scale] [lines-file ...]
# Each lines-file (one protocol message per line) is also rendered, as out/<file name>.ppm. [lines-file]   (lines-file: real protocol lines -> out/live.ppm)
# Needs MSYS2 g++ (C:\msys64\ucrt64\bin) and the libraries PlatformIO fetches
# into .pio/libdeps (run `pio run -e waveshare_esp32_42tri` once).
set -e
export PATH="/c/msys64/ucrt64/bin:$PATH"
LIB=.pio/libdeps/waveshare_esp32_42tri
GFX="$LIB/Adafruit GFX Library"
U8="$LIB/U8g2_for_Adafruit_GFX/src"
OUT=test/preview/out
mkdir -p "$OUT" test/preview/build

FLAGS="-std=c++17 -O1 -Wall -DARDUINO=100 -DARDUINOJSON_ENABLE_ARDUINO_STRING=0 -DARDUINOJSON_ENABLE_ARDUINO_STREAM=0 -DARDUINOJSON_ENABLE_ARDUINO_PRINT=0 -DARDUINOJSON_ENABLE_PROGMEM=0"
INC=(-Itest/host_shim -Isrc "-I$GFX" "-I$U8" "-I$LIB/ArduinoJson/src")

# u8g2 fonts are plain C; compile once.
gcc -O1 -c "$U8/u8g2_fonts.c" -o test/preview/build/u8g2_fonts.o
g++ $FLAGS "${INC[@]}" -o test/preview/build/preview.exe \
  test/preview/preview.cpp src/dashboard_v2.cpp src/protocol.cpp \
  "$GFX/Adafruit_GFX.cpp" "$U8/U8g2_for_Adafruit_GFX.cpp" test/preview/build/u8g2_fonts.o
SCALE="${1:-1}"
shift || true
./test/preview/build/preview.exe "$OUT" "$SCALE" "$@"
