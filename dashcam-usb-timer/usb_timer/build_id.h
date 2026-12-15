// A number unique to each build (hash of the compile date and time).
// Kept in a header: the Arduino builder's prototype generator does not
// handle constexpr functions in the .ino.
#pragma once
#include <stdint.h>

constexpr uint32_t fnv1a(const char *s, uint32_t h = 2166136261UL) {
  return *s ? fnv1a(s + 1, (h ^ (uint8_t)*s) * 16777619UL) : h;
}

constexpr uint32_t BUILD_ID = fnv1a(__DATE__ " " __TIME__);
