#pragma once
#include "model.h"

namespace ui {

// Set up SPI + panel. `pollFn` is called repeatedly while the panel is busy
// refreshing so serial input keeps being consumed (must not draw).
void begin(void (*pollFn)());

const char* panelName();
int width();
int height();

// Draw `view`. full=true: full refresh (slow, clears ghosting), else partial.
void render(const ViewState& view, bool full);

}  // namespace ui
