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

// Total driven time: H:MM:SS up to 99 h, then H:MM (e.g. 1234:56).
static void scr_fmtTotal(char *buf, uint32_t s) {
  uint32_t h = s / 3600;
  if (h < 100) scr_fmtHMS(buf, s);
  else sprintf(buf, "%lu:%02u", (unsigned long)h, (unsigned)((s / 60) % 60));
}

static void scr_center(u8g2_t *u, const char *txt, int x0, int x1, int baseline) {
  int w = u8g2_GetStrWidth(u, txt);
  u8g2_DrawStr(u, x0 + (x1 - x0 - w) / 2, baseline, txt);
}

// Prompt stages after a RESET press (stage 0 = normal screen)
#define SCR_STAGE_CLEAR_TIMER 1   // next press clears the countdown
#define SCR_STAGE_CLEAR_TOTAL 2   // next press clears the total

// elapsed:  seconds since the countdown was cleared; every `limit` seconds
//           is one rollover.
// total:    total driven (powered) time, seconds.
// stage:    0, or a prompt stage: shows the total and what the next RESET
//           press does. windowMs of windowTotalMs has passed since the press;
//           an inverted area sweeps the whole screen from left to right, and
//           when it reaches the right edge the chance to press is over.
// Returns true when the whole display should be shown inverted: the display
// inverts at every rollover (odd counts inverted, even counts normal).
static bool scr_draw(u8g2_t *u, uint32_t elapsed, uint32_t total, uint32_t limit,
                     uint8_t stage, uint16_t windowMs, uint16_t windowTotalMs) {
  char buf[16];
  u8g2_ClearBuffer(u);
  u8g2_SetDrawColor(u, 1);

  if (stage) {
    u8g2_SetFont(u, u8g2_font_helvB08_tr);
    scr_center(u, stage == SCR_STAGE_CLEAR_TIMER ? "RESET: CLEAR TIMER"
                                                 : "RESET: CLEAR TOTAL",
               0, 128, 9);
    u8g2_DrawStr(u, 0, 29, "TOTAL");
    scr_fmtTotal(buf, total);
    u8g2_SetFont(u, u8g2_font_logisoso16_tn);
    u8g2_DrawStr(u, 128 - u8g2_GetStrWidth(u, buf), 31, buf);
    // Sweep: invert everything left of x
    uint32_t x = (uint32_t)windowMs * 128 / windowTotalMs;
    if (x > 128) x = 128;
    u8g2_SetDrawColor(u, 2);              // XOR
    u8g2_DrawBox(u, 0, 0, x, 32);
    u8g2_SetDrawColor(u, 1);
    return false;
  }

  uint32_t count = elapsed / limit;          // number of rollovers
  uint32_t inCycle = elapsed % limit;
  uint32_t remaining = limit - inCycle;
  scr_fmtHMS(buf, remaining);

  // Card fill: an inverted area sweeps from left to right as the current
  // cycle runs, the same way the RESET prompt shows its time window.
  int x0, x1;

  if (count == 0) {
    // Normal: big time across the whole screen
    u8g2_SetFont(u, u8g2_font_logisoso28_tn);
    scr_center(u, buf, 0, 128, 30);
    x0 = 0;
    x1 = 128;
  } else {
    // Rolled over: count badge on the left, time on the right
    char cnt[6];
    if (count > 99) sprintf(cnt, "99");
    else            sprintf(cnt, "%u", (unsigned)count);
    u8g2_DrawBox(u, 0, 0, 34, 32);      // square corners: clean when inverted
    u8g2_SetDrawColor(u, 0);
    u8g2_SetFont(u, u8g2_font_helvB08_tr);
    scr_center(u, "FULL", 0, 34, 9);
    u8g2_SetFont(u, count > 9 ? u8g2_font_helvB14_tn : u8g2_font_logisoso18_tn);
    scr_center(u, cnt, 0, 34, 29);
    u8g2_SetDrawColor(u, 1);

    u8g2_SetFont(u, u8g2_font_logisoso22_tn);
    scr_center(u, buf, 35, 128, 27);
    x0 = 35;                             // sweep the time area only, so the
    x1 = 128;                            // badge always looks the same
  }

  u8g2_SetDrawColor(u, 2);                // XOR
  u8g2_DrawBox(u, x0, 0, (uint32_t)inCycle * (x1 - x0) / limit, 32);
  u8g2_SetDrawColor(u, 1);
  return count & 1;
}
