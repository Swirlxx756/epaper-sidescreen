// epaper_render: the host GUI's live e-paper preview (host/gui.py). Reads protocol lines on stdin, feeds them
// through the REAL handleLine and dashv2::draw (same code and canvas as preview.cpp) and writes one 400x300
// screen as a binary PPM to stdout.
// Build: bash test/preview/build.sh   (from firmware/; output test/preview/build/epaper_render.exe)
//
//   epaper_render.exe [--offline] [--bw] [--scale N]  < lines  > screen.ppm
//
// Lines that do not start with '{' are skipped. A line the firmware would answer with ERR is reported on
// stderr ("line N: ERR <err>") and leaves the screen as it was, like on the board.
// Exit code: 0 = image written; 3 = image written but some lines were rejected; 1 = usage / output error.

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <string>

#ifdef _WIN32
#include <fcntl.h>
#include <io.h>
#endif

#include "preview_canvas.h"

int main(int argc, char** argv) {
  bool online = true, tri = true;
  int scale = 1;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--offline")) {
      online = false;
    } else if (!strcmp(argv[i], "--bw")) {
      tri = false;
    } else if (!strcmp(argv[i], "--scale") && i + 1 < argc) {
      scale = atoi(argv[++i]);
      if (scale < 1 || scale > 8) scale = 1;
    } else {
      fprintf(stderr, "usage: epaper_render [--offline] [--bw] [--scale N] < lines > screen.ppm\n");
      return 1;
    }
  }
#ifdef _WIN32
  _setmode(_fileno(stdin), _O_BINARY);  // keep the bytes as sent; "\r\n" is stripped below
  _setmode(_fileno(stdout), _O_BINARY);
#endif

  ViewState v;
  int lineNo = 0, rejected = 0;
  std::string line;
  for (int ch = getchar();; ch = getchar()) {
    if (ch != EOF && ch != '\n') {
      line += (char)ch;
      continue;
    }
    if (!line.empty() || ch != EOF) lineNo++;
    while (!line.empty() && line.back() == '\r') line.pop_back();
    if (!line.empty() && line[0] == '{') {
      HandleResult r = handleLine(v, line.c_str(), line.size());
      if (!r.ok) {
        fprintf(stderr, "line %d: ERR %s\n", lineNo, r.err);
        rejected++;
      }
    }
    line.clear();
    if (ch == EOF) break;
  }

  // The v2 screen even when nothing was accepted (every block then shows NO DATA), like preview.cpp's "missing".
  v.hasData = true;
  v.v2 = true;
  v.online = online;
  PlaneCanvas canvas;
  drawView(canvas, v, tri);
  if (!writePpm(canvas, stdout, scale) || fflush(stdout) != 0) {
    fprintf(stderr, "cannot write the image\n");
    return 1;
  }
  return rejected ? 3 : 0;
}
