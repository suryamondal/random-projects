// Screen drawing for the 128x32 OLED.
// Written against the U8g2 C API so the same code runs on the Arduino and
// on a PC (latex/screens/render.c draws the report's screen images with it).
#pragma once
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include "clib/u8g2.h"

#define SCREEN_FLASH_S 30   // full-screen flash for this long after a rollover

static void scr_fmtHMS(char *buf, uint32_t s) {
  sprintf(buf, "%u:%02u:%02u", (unsigned)(s / 3600), (unsigned)((s / 60) % 60),
          (unsigned)(s % 60));
}

static void scr_center(u8g2_t *u, const char *txt, int x0, int x1, int baseline) {
  int w = u8g2_GetStrWidth(u, txt);
  u8g2_DrawStr(u, x0 + (x1 - x0 - w) / 2, baseline, txt);
}

// elapsed: seconds since reset; every `limit` seconds is one rollover.
// Returns true when the whole display should be shown inverted (flash).
static bool scr_draw(u8g2_t *u, uint32_t elapsed, uint32_t limit,
                     bool resetPending, uint16_t holdMs, uint16_t holdTotalMs) {
  char buf[16];
  u8g2_ClearBuffer(u);
  u8g2_SetDrawColor(u, 1);

  if (resetPending) {
    u8g2_SetFont(u, u8g2_font_helvB10_tr);
    scr_center(u, "HOLD TO RESET", 0, 128, 13);
    int w = (uint32_t)holdMs * 124 / holdTotalMs;
    u8g2_DrawFrame(u, 0, 20, 128, 10);
    u8g2_DrawBox(u, 2, 22, w, 6);
    return false;
  }

  uint32_t count = elapsed / limit;          // number of rollovers
  uint32_t inCycle = elapsed % limit;
  uint32_t remaining = limit - inCycle;
  bool odd = elapsed & 1;
  scr_fmtHMS(buf, remaining);

  if (count == 0) {
    // Normal: big time, full-width bar of time left
    u8g2_SetFont(u, u8g2_font_logisoso22_tn);
    scr_center(u, buf, 0, 128, 23);
    int w = remaining * 124 / limit;
    u8g2_DrawFrame(u, 0, 26, 128, 6);
    u8g2_DrawBox(u, 2, 28, w, 2);
    return false;
  }

  // Rolled over: the whole screen flashes for SCREEN_FLASH_S seconds
  bool flash = inCycle < SCREEN_FLASH_S;

  // Count badge on the left, blinking (filled <-> outline) every second
  char cnt[6];
  if (count > 99) sprintf(cnt, "99");
  else            sprintf(cnt, "%u", (unsigned)count);
  bool badgeFilled = flash ? true : odd;
  if (badgeFilled) {
    if (flash) u8g2_DrawBox(u, 0, 0, 34, 32);   // square: clean when inverted
    else       u8g2_DrawRBox(u, 0, 0, 34, 32, 3);
    u8g2_SetDrawColor(u, 0);
  } else {
    u8g2_DrawRFrame(u, 0, 0, 34, 32, 3);
    u8g2_DrawRFrame(u, 1, 1, 32, 30, 3);
  }
  u8g2_SetFont(u, u8g2_font_helvB08_tr);
  scr_center(u, "FULL", 0, 34, 9);
  u8g2_SetFont(u, count > 9 ? u8g2_font_helvB14_tn : u8g2_font_logisoso18_tn);
  scr_center(u, cnt, 0, 34, 29);
  u8g2_SetDrawColor(u, 1);

  // Time of the current cycle on the right, with its own bar
  u8g2_SetFont(u, u8g2_font_logisoso18_tn);
  scr_center(u, buf, 36, 128, 21);
  int w = remaining * 88 / limit;
  u8g2_DrawFrame(u, 37, 26, 91, 6);
  u8g2_DrawBox(u, 39, 28, w, 2);
  return flash && odd;
}
