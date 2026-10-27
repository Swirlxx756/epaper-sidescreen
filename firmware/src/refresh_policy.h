#pragma once
// When to refresh the panel. Pure logic (no Arduino) so it can be tested on
// the host, see test/native.

#include <stdint.h>

enum RefreshKind : uint8_t { REFRESH_NONE = 0, REFRESH_PARTIAL, REFRESH_FULL };

struct RefreshPolicy {
  bool fullOnly;           // three-colour: every refresh is a full refresh
  uint32_t minIntervalMs;  // measured from the end of the previous refresh
  int fullEvery;           // B/W: full refresh after N partial ones
  uint32_t fullMs;         // B/W: full refresh at least this often
  uint32_t maxIdleMs;      // refresh even if unchanged after this long (0 = never)
};

struct RefreshState {
  uint32_t lastDoneMs = 0;  // millis() when the previous refresh finished
  uint32_t lastFullMs = 0;
  int partialCount = 0;
  bool dashboardShown = false;
};

// changed: what should be shown differs from what is shown.
// forceFull: host sent full_refresh. faulted: driver gave up.
inline RefreshKind decideRefresh(const RefreshPolicy& p, const RefreshState& s, uint32_t now, bool changed,
                                 bool forceFull, bool hasData, bool faulted) {
  if (faulted) return REFRESH_NONE;
  bool stale = p.maxIdleMs && now - s.lastDoneMs >= p.maxIdleMs;
  if (!changed && !forceFull && !stale) return REFRESH_NONE;
  if (now - s.lastDoneMs < p.minIntervalMs) return REFRESH_NONE;
  if (p.fullOnly) return REFRESH_FULL;
  bool full = forceFull || stale || (hasData && !s.dashboardShown) || s.partialCount >= p.fullEvery ||
              now - s.lastFullMs >= p.fullMs;
  return full ? REFRESH_FULL : REFRESH_PARTIAL;
}

// Call after the refresh returned; `doneMs` is millis() at that point.
inline void noteRefresh(RefreshState& s, RefreshKind k, uint32_t doneMs, bool hasData) {
  s.lastDoneMs = doneMs;
  if (k == REFRESH_FULL) {
    s.partialCount = 0;
    s.lastFullMs = doneMs;
  } else {
    s.partialCount++;
  }
  if (hasData) s.dashboardShown = true;
}
