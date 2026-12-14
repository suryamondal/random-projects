/*
 * USB Dashcam Recording Timer
 * ---------------------------
 * Counts down from 3:00:00 while USB power is present. The time survives
 * power loss: elapsed seconds are kept in EEPROM and resumed at power-up.
 * At zero it rolls over to 3:00:00, a "FULL" count goes up by one and the
 * whole display inverts (it flips between normal and inverted at each rollover).
 *
 * Hardware: Arduino Pro Mini 5V/16MHz (ATmega328P), 0.91" 128x32 SSD1306 I2C OLED.
 * Library:  U8g2 (Library Manager: "U8g2" by oliver)
 *
 * How the time is saved
 *  Elapsed time is saved every SAVE_INTERVAL_S, so 0-30 s are lost per power
 *  cycle. To make up for it, POWER_UP_ADD_S (15 s, the average loss) is added
 *  at every power-up.
 *  Records go into a CRC-protected ring buffer spread across the whole 1 KB
 *  EEPROM, so wear is spread over 113 slots and a write torn by power loss
 *  is simply ignored (the previous record is still valid).
 *
 * Clearing the timer (after swapping the card) uses the Pro Mini's own RESET
 * button: press it once, the screen asks to press again, and a second press
 * between CLEAR_MIN_MS and CLEAR_WINDOW_MS later clears the timer. A single
 * press just restarts the board and carries on with the exact time from RAM.
 *
 * Telling a RESET press from a power-up: SRAM keeps its contents through a
 * reset but not through power loss. The live time is mirrored into a
 * .noinit RAM block with a magic number and a check word; if that block is
 * intact at start-up, the board was reset with power on (the button).
 */

#include <Arduino.h>
#include <avr/eeprom.h>
#include <Wire.h>
#include <U8g2lib.h>
#include "screen.h"

// ---------------- Configuration ----------------
#ifdef TEST_LIMIT_S                             // test builds only, e.g.
const uint32_t LIMIT_SECONDS   = TEST_LIMIT_S;  // -DTEST_LIMIT_S=60
#else
const uint32_t LIMIT_SECONDS   = 3UL * 3600UL;  // 3 h = 64 GB card
#endif
const uint16_t SAVE_INTERVAL_S = 30;            // save period (seconds)
const uint16_t POWER_UP_ADD_S  = 15;            // added at each power-up to make
                                                // up for the unsaved 0-30 s
const uint16_t CLEAR_MIN_MS    = 1000;          // 2nd RESET press accepted from...
const uint16_t CLEAR_WINDOW_MS = 6000;          // ...to this long after the 1st
// ------------------------------------------------

U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);

// ---------------- EEPROM ring buffer ----------------
struct Record {
  uint32_t seq;      // increases with every save; highest valid = newest
  uint32_t elapsed;  // seconds powered since last reset
  uint8_t  crc;
};
const uint8_t  SLOT_SIZE = sizeof(Record);               // 9 bytes
const uint16_t NUM_SLOTS = (E2END + 1) / SLOT_SIZE;      // 113 on ATmega328P

uint32_t gSeq      = 0;
uint16_t gNextSlot = 0;

static uint8_t crc8(const uint8_t *d, uint8_t n) {        // Dallas/Maxim CRC-8
  uint8_t crc = 0x5A;
  while (n--) {
    uint8_t b = *d++;
    for (uint8_t i = 0; i < 8; i++) {
      uint8_t mix = (crc ^ b) & 1;
      crc >>= 1;
      if (mix) crc ^= 0x8C;
      b >>= 1;
    }
  }
  return crc;
}

// Each save goes to the next slot, so a write torn by power loss never
// damages the previous (still valid) record.
static void saveElapsed(uint32_t elapsed) {
  Record r;
  r.seq = ++gSeq;
  r.elapsed = elapsed;
  r.crc = crc8((const uint8_t *)&r, sizeof(Record) - 1);
  eeprom_update_block(&r, (void *)(gNextSlot * SLOT_SIZE), sizeof(Record));
  gNextSlot = (gNextSlot + 1) % NUM_SLOTS;
}

static uint32_t loadElapsed(bool *found_out) {
  bool found = false;
  uint32_t bestSeq = 0;
  uint16_t bestSlot = 0;
  uint32_t bestElapsed = 0;
  for (uint16_t s = 0; s < NUM_SLOTS; s++) {
    Record r;
    eeprom_read_block(&r, (const void *)(s * SLOT_SIZE), sizeof(Record));
    if (r.seq == 0xFFFFFFFFUL) continue;  // erased
    if (crc8((const uint8_t *)&r, sizeof(Record) - 1) != r.crc) continue;  // torn
    if (!found || r.seq > bestSeq) {
      found = true;
      bestSeq = r.seq;
      bestSlot = s;
      bestElapsed = r.elapsed;
    }
  }
  *found_out = found;
  if (!found) return 0;
  gSeq = bestSeq;
  gNextSlot = (bestSlot + 1) % NUM_SLOTS;
  return bestElapsed;
}

// ---------------- Timekeeping ----------------
uint32_t gElapsed = 0;   // whole seconds
uint16_t gMsAccum = 0;   // sub-second remainder
uint32_t lastMs = 0;
uint32_t lastSaved = 0;

static void tick() {
  uint32_t now = millis();
  uint32_t acc = gMsAccum + (now - lastMs);
  lastMs = now;
  while (acc >= 1000) {
    acc -= 1000;
    gElapsed++;
  }
  gMsAccum = acc;
}

static void resetTimer() {
  gElapsed = 0;
  gMsAccum = 0;
  saveElapsed(0);
  lastSaved = 0;
}

// ---------------- RESET-button detection (survives reset, not power-off) ----
const uint32_t RAM_MAGIC = 0x55D7C0DEUL;
struct RamState {
  uint32_t magic;
  uint32_t elapsed;
  uint16_t msAccum;
  uint8_t  armed;     // 1 = first press seen, waiting for a second press
  uint32_t check;     // ~(magic ^ elapsed ^ msAccum ^ armed)
};
RamState gRam __attribute__((section(".noinit")));

static uint32_t ramCheck() {
  return ~(gRam.magic ^ gRam.elapsed ^ gRam.msAccum ^ gRam.armed);
}
static bool ramValid() {
  return gRam.magic == RAM_MAGIC && gRam.check == ramCheck();
}
static void ramStore(uint8_t armed) {
  gRam.magic = RAM_MAGIC;
  gRam.elapsed = gElapsed;
  gRam.msAccum = gMsAccum;
  gRam.armed = armed;
  gRam.check = ramCheck();
}

// ---------------- Display ----------------
// Drawing lives in screen.h so the report can render the same screens.
static void drawScreen(uint32_t elapsed, bool prompt, uint16_t promptLeftMs) {
  static bool inverted = false;
  bool inv = scr_draw(oled.getU8g2(), elapsed, LIMIT_SECONDS,
                      prompt, promptLeftMs, CLEAR_WINDOW_MS);
  oled.sendBuffer();
  if (inv != inverted) {                 // SSD1306: A7 = invert, A6 = normal
    oled.sendF("c", inv ? 0xA7 : 0xA6);
    inverted = inv;
  }
}

// ---------------- Main ----------------
bool gPrompt = false;    // showing "press RESET again to clear"

void setup() {
  if (ramValid()) {
    // RESET button (power stayed on): RAM has the exact time.
    gElapsed = gRam.elapsed;
    gMsAccum = gRam.msAccum;
    bool found;
    loadElapsed(&found);                 // only to find the next EEPROM slot
    if (gRam.armed) {
      resetTimer();                      // second press: clear
      ramStore(0);
    } else {
      gPrompt = true;                    // first press: ask for a second
      ramStore(1);
    }
  } else {
    // Power-up: resume from EEPROM.
    bool resumed;
    gElapsed = loadElapsed(&resumed);
    if (resumed) {
      // Up to SAVE_INTERVAL_S was counted but not saved before power went
      // down; add the average (half the interval) and save it at once so the
      // adjustment is kept even if power drops again before the next save.
      gElapsed += POWER_UP_ADD_S;
      saveElapsed(gElapsed);
    }
    ramStore(0);
  }
  lastSaved = gElapsed;

  oled.begin();
  oled.setBusClock(400000);
  oled.setContrast(255);

  lastMs = millis();
}

void loop() {
  tick();
  uint32_t elapsed = gElapsed;

  // Periodic save
  if (elapsed - lastSaved >= SAVE_INTERVAL_S) {
    saveElapsed(elapsed);
    lastSaved = elapsed;
  }

  // Second RESET press is accepted only between CLEAR_MIN_MS and
  // CLEAR_WINDOW_MS after the first, so two quick supply dips (engine
  // cranking) cannot clear the timer.
  uint32_t now = millis();
  bool armed = gPrompt && now >= CLEAR_MIN_MS && now < CLEAR_WINDOW_MS;
  if (gPrompt && now >= CLEAR_WINDOW_MS) gPrompt = false;
  ramStore(armed);

  // Redraw on change only
  static uint32_t lastDrawn = 0xFFFFFFFFUL;
  static uint16_t lastPromptS = 0xFFFF;
  uint16_t promptLeftMs = gPrompt ? CLEAR_WINDOW_MS - now : 0;
  uint16_t promptS = gPrompt ? promptLeftMs / 100 : 0xFFFF;  // bar steps
  if (elapsed != lastDrawn || promptS != lastPromptS) {
    drawScreen(elapsed, gPrompt, promptLeftMs);
    lastDrawn = elapsed;
    lastPromptS = promptS;
  }
}
