// Screen drawing for the 128x32 OLED.
// Written against the U8g2 C API so the same code runs on the Arduino and
// on a PC (latex/screens/render.c draws the report's screen images with it).
#pragma once
#include <stdio.h>
#include <stdint.h>
#include <stdbool.h>
#include "clib/u8g2.h"

static void scr_fmtHMS(char *buf, uint32_t s) {
  sprintf(buf, "%u:%02u:%02u", (unsigned)(s / 3600), (unsigned)((s / 60) % 60),
          (unsigned)(s % 60));
}

static void scr_center(u8g2_t *u, const char *txt, int x0, int x1, int baseline) {
  int w = u8g2_GetStrWidth(u, txt);
  u8g2_DrawStr(u, x0 + (x1 - x0 - w) / 2, baseline, txt);
}

// elapsed: seconds since reset; every `limit` seconds is one rollover.
// prompt:  after a RESET press, ask for a second press; the bar shows the
//          time left (promptLeftMs of promptTotalMs) to make it.
// Returns true when the whole display should be shown inverted: the display
// inverts at every rollover (odd counts inverted, even counts normal).
static bool scr_draw(u8g2_t *u, uint32_t elapsed, uint32_t limit,
                     bool prompt, uint16_t promptLeftMs, uint16_t promptTotalMs) {
  char buf[16];
  u8g2_ClearBuffer(u);
  u8g2_SetDrawColor(u, 1);

  if (prompt) {
    u8g2_SetFont(u, u8g2_font_helvB08_tr);
    scr_center(u, "PRESS RESET AGAIN", 0, 128, 9);
    scr_center(u, "TO CLEAR THE TIMER", 0, 128, 20);
    int w = (uint32_t)promptLeftMs * 124 / promptTotalMs;
    u8g2_DrawFrame(u, 0, 25, 128, 7);
    u8g2_DrawBox(u, 2, 27, w, 3);
    return false;
  }

  uint32_t count = elapsed / limit;          // number of rollovers
  uint32_t inCycle = elapsed % limit;
  uint32_t remaining = limit - inCycle;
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

  // Rolled over: count badge on the left
  char cnt[6];
  if (count > 99) sprintf(cnt, "99");
  else            sprintf(cnt, "%u", (unsigned)count);
  u8g2_DrawBox(u, 0, 0, 34, 32);        // square corners: clean when inverted
  u8g2_SetDrawColor(u, 0);
  u8g2_SetFont(u, u8g2_font_helvB08_tr);
  scr_center(u, "FULL", 0, 34, 9);
  u8g2_SetFont(u, count > 9 ? u8g2_font_helvB14_tn : u8g2_font_logisoso18_tn);
  scr_center(u, cnt, 0, 34, 29);
  u8g2_SetDrawColor(u, 1);

  // Time of the current cycle on the right, with its own bar
  u8g2_SetFont(u, u8g2_font_logisoso18_tn);
  scr_center(u, buf, 36, 128, 21);
  int w = remaining * 88 / limit;
  bool inv = count & 1;
  if (inv) {
    // Inverted: put the bar in a strip that shows dark, so at least 2 dark
    // rows (24-25) separate its frame from the lit countdown area above.
    u8g2_DrawBox(u, 36, 24, 92, 8);
    u8g2_SetDrawColor(u, 0);
  }
  u8g2_DrawFrame(u, 37, 26, 91, 6);
  u8g2_DrawBox(u, 39, 28, w, 2);
  u8g2_SetDrawColor(u, 1);
  return inv;
}
