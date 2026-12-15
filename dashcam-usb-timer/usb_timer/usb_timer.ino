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
 *  EEPROM, so wear is spread over 78 slots and a write torn by power loss
 *  is simply ignored (the previous record is still valid).
 *
 * A total driven (powered) time is kept alongside the countdown.
 *
 * The Pro Mini's own RESET button (each press restarts the board, which
 * carries on with the exact times from RAM):
 *   1st press: show the total and "RESET: CLEAR TIMER"
 *   2nd press: clear the countdown, show "RESET: CLEAR TOTAL"
 *   3rd press: clear the total
 * Each next press counts only between CLEAR_MIN_MS and CLEAR_WINDOW_MS after
 * the previous one; an inverted area sweeps across the screen meanwhile.
 *
 * Telling a RESET press from a power-up: the reset-cause register (MCUSR)
 * says whether the chip started from power-on, a brown-out or the RESET pin.
 * (The board has no bootloader, so the flags reach the sketch; if a
 * bootloader is put back it clears them and only the RAM check below is
 * left.) The live times are also mirrored into a .noinit RAM block, which
 * survives a reset but not power loss, with a per-build magic number and a
 * check word. Only a RESET-pin restart with that block intact counts as a
 * press; a brown-out with it intact just resumes the exact times.
 */

#include <Arduino.h>
#include <avr/eeprom.h>
#include <Wire.h>
#include <U8g2lib.h>
#include "screen.h"
#include "build_id.h"

// ---------------- Configuration ----------------
#ifdef TEST_LIMIT_S                             // test builds only, e.g.
const uint32_t LIMIT_SECONDS   = TEST_LIMIT_S;  // -DTEST_LIMIT_S=60
#else
const uint32_t LIMIT_SECONDS   = 3UL * 3600UL;  // 3 h = 64 GB card
#endif
const uint16_t SAVE_INTERVAL_S = 30;            // save period (seconds)
const uint16_t POWER_UP_ADD_S  = 15;            // added at each power-up to make
                                                // up for the unsaved 0-30 s
const uint16_t CLEAR_MIN_MS    = 1000;          // next RESET press accepted from...
const uint16_t CLEAR_WINDOW_MS = 6000;          // ...to this long after the last
const bool     DISPLAY_UPSIDE_DOWN = true;      // rotate the display 180 degrees
// ------------------------------------------------

U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C oled(DISPLAY_UPSIDE_DOWN ? U8G2_R2 : U8G2_R0,
                                            U8X8_PIN_NONE);

// ---------------- EEPROM ring buffer ----------------
struct Record {
  uint32_t seq;      // increases with every save; highest valid = newest
  uint32_t elapsed;  // seconds since the countdown was cleared
  uint32_t total;    // total driven (powered) seconds
  uint8_t  crc;
};
const uint8_t  SLOT_SIZE = sizeof(Record);               // 13 bytes
const uint16_t NUM_SLOTS = (E2END + 1) / SLOT_SIZE;      // 78 on ATmega328P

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

// ---------------- Timekeeping ----------------
uint32_t gElapsed = 0;   // whole seconds since the countdown was cleared
uint32_t gTotal   = 0;   // total driven seconds
uint16_t gMsAccum = 0;   // sub-second remainder
uint32_t lastMs = 0;
uint32_t lastSaved = 0;  // gTotal at the last save

// Each save goes to the next slot, so a write torn by power loss never
// damages the previous (still valid) record.
static void saveState() {
  Record r;
  r.seq = ++gSeq;
  r.elapsed = gElapsed;
  r.total = gTotal;
  r.crc = crc8((const uint8_t *)&r, sizeof(Record) - 1);
  eeprom_update_block(&r, (void *)(gNextSlot * SLOT_SIZE), sizeof(Record));
  gNextSlot = (gNextSlot + 1) % NUM_SLOTS;
  lastSaved = gTotal;
}

// Finds the newest valid record. Sets the next slot to write; loads the
// times into gElapsed/gTotal only if `apply`. Returns true if one was found.
static bool loadState(bool apply) {
  bool found = false;
  uint32_t bestSeq = 0;
  uint16_t bestSlot = 0;
  Record best;
  for (uint16_t s = 0; s < NUM_SLOTS; s++) {
    Record r;
    eeprom_read_block(&r, (const void *)(s * SLOT_SIZE), sizeof(Record));
    if (r.seq == 0xFFFFFFFFUL) continue;  // erased
    if (crc8((const uint8_t *)&r, sizeof(Record) - 1) != r.crc) continue;  // torn
    if (!found || r.seq > bestSeq) {
      found = true;
      bestSeq = r.seq;
      bestSlot = s;
      best = r;
    }
  }
  if (!found) return false;
  gSeq = bestSeq;
  gNextSlot = (bestSlot + 1) % NUM_SLOTS;
  if (apply) {
    gElapsed = best.elapsed;
    gTotal = best.total;
  }
  return true;
}

static void tick() {
  uint32_t now = millis();
  uint32_t acc = gMsAccum + (now - lastMs);
  lastMs = now;
  while (acc >= 1000) {
    acc -= 1000;
    gElapsed++;
    gTotal++;
  }
  gMsAccum = acc;
}


// ---------------- RESET-button detection (survives reset, not power-off) ----
// Different for every build, so RAM left by the previous firmware is not
// taken as valid after an upload (ISP programming resets with power on).
const uint32_t RAM_MAGIC = BUILD_ID;
struct RamState {
  uint32_t magic;
  uint32_t elapsed;
  uint32_t total;
  uint16_t msAccum;
  uint8_t  armed;     // what a RESET press now does: 0 = show the prompt,
                      // SCR_STAGE_CLEAR_TIMER / _TOTAL = clear that
  uint32_t check;     // ~(magic ^ elapsed ^ total ^ msAccum ^ armed)
};
RamState gRam __attribute__((section(".noinit")));

static uint32_t ramCheck() {
  return ~(gRam.magic ^ gRam.elapsed ^ gRam.total ^ gRam.msAccum ^ gRam.armed);
}
static bool ramValid() {
  return gRam.magic == RAM_MAGIC && gRam.check == ramCheck();
}
static void ramStore(uint8_t armed) {
  gRam.magic = RAM_MAGIC;
  gRam.elapsed = gElapsed;
  gRam.total = gTotal;
  gRam.msAccum = gMsAccum;
  gRam.armed = armed;
  gRam.check = ramCheck();
}

// ---------------- Display ----------------
// Drawing lives in screen.h so the report can render the same screens.
static void drawScreen(uint8_t stage, uint16_t windowMs) {
  static bool inverted = false;
  bool inv = scr_draw(oled.getU8g2(), gElapsed, gTotal, LIMIT_SECONDS,
                      stage, windowMs, CLEAR_WINDOW_MS);
  oled.sendBuffer();
  if (inv != inverted) {                 // SSD1306: A7 = invert, A6 = normal
    oled.sendF("c", inv ? 0xA7 : 0xA6);
    inverted = inv;
  }
}

// ---------------- Main ----------------
uint8_t gStage = 0;      // prompt shown after a RESET press (0 = none)

void setup() {
  // Why did we start? Read and clear the reset flags.
  uint8_t cause = MCUSR;
  MCUSR = 0;
  bool powerOn  = cause & _BV(PORF);
  bool brownOut = (cause & _BV(BORF)) && !powerOn;
  // No flags at all: a bootloader cleared them; fall back to the RAM check.
  bool resetPin = (cause & _BV(EXTRF)) || cause == 0;
  bool ramOk = !powerOn && ramValid();

  if (ramOk && brownOut) {
    // Supply dip (e.g. engine cranking) that left RAM intact: carry on with
    // the exact times. Not a button press: no prompt, nothing cleared.
    gElapsed = gRam.elapsed;
    gTotal = gRam.total;
    gMsAccum = gRam.msAccum;
    loadState(false);                    // only to find the next EEPROM slot
  } else if (ramOk && resetPin) {
    // RESET button (power stayed on): RAM has the exact times.
    gElapsed = gRam.elapsed;
    gTotal = gRam.total;
    gMsAccum = gRam.msAccum;
    loadState(false);                    // only to find the next EEPROM slot
    switch (gRam.armed) {
      case SCR_STAGE_CLEAR_TIMER:        // 2nd press: clear the countdown
        gElapsed = 0;
        saveState();
        gStage = SCR_STAGE_CLEAR_TOTAL;
        break;
      case SCR_STAGE_CLEAR_TOTAL:        // 3rd press: clear the total
        gTotal = 0;
        saveState();
        gStage = 0;
        break;
      default:                           // 1st press: show the total
        gStage = SCR_STAGE_CLEAR_TIMER;
        break;
    }
  } else {
    // Power-up: resume from EEPROM.
    if (loadState(true)) {
      // Up to SAVE_INTERVAL_S was counted but not saved before power went
      // down; add the average (half the interval) and save it at once so the
      // adjustment is kept even if power drops again before the next save.
      gElapsed += POWER_UP_ADD_S;
      gTotal += POWER_UP_ADD_S;
      saveState();
    }
  }
  lastSaved = gTotal;
  ramStore(0);

  // If the display or its wiring glitches, an I2C transfer could otherwise
  // hang forever and stop the timer; time out after 25 ms and reset the bus.
  Wire.begin();
  Wire.setWireTimeout(25000, true);
  oled.begin();
  oled.setBusClock(400000);
  oled.setContrast(255);

  lastMs = millis();
}

void loop() {
  tick();

  // Periodic save (gTotal never goes back, so it measures time since a save)
  if (gTotal - lastSaved >= SAVE_INTERVAL_S) saveState();

  // The next RESET press acts only between CLEAR_MIN_MS and CLEAR_WINDOW_MS
  // after start-up (a fast double bounce does nothing).
  uint32_t now = millis();
  if (gStage && now >= CLEAR_WINDOW_MS) gStage = 0;
  ramStore(gStage && now >= CLEAR_MIN_MS ? gStage : 0);

  // Redraw when the time changes, and while a prompt sweep is running
  static uint32_t lastDrawn = 0xFFFFFFFFUL;
  static uint8_t lastSweep = 0xFF;
  uint16_t windowMs = gStage ? now : 0;
  uint8_t sweep = gStage ? (uint32_t)now * 128 / CLEAR_WINDOW_MS : 0xFF;
  if (gTotal != lastDrawn || sweep != lastSweep) {
    drawScreen(gStage, windowMs);
    lastDrawn = gTotal;
    lastSweep = sweep;
  }
}
