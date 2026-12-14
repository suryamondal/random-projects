/*
 * USB Dashcam Recording Timer
 * ---------------------------
 * Counts down from 3:00:00 while USB power is present. The time survives
 * power loss: elapsed seconds are kept in EEPROM and resumed at power-up.
 *
 * Hardware: Arduino Pro Mini 5V/16MHz (ATmega328P), 0.91" 128x32 SSD1306 I2C OLED.
 * Library:  U8g2 (Library Manager: "U8g2" by oliver)
 *
 * How the time is saved
 *  1. Power-fail save (recommended): D2 senses USB 5V *before* a Schottky diode
 *     that feeds the board; a big capacitor after the diode keeps the MCU alive
 *     for ~50-100 ms after unplug. A falling edge on D2 saves immediately.
 *  2. Periodic save every SAVE_INTERVAL_S as a backup (also works with no
 *     power-fail hardware; then at most SAVE_INTERVAL_S seconds are lost per
 *     power cycle).
 *  Records go into a CRC-protected ring buffer spread across the whole 1 KB
 *  EEPROM, so wear is spread over 146 slots and a write torn by power loss
 *  is simply ignored (the previous record is still valid).
 *
 * Reset (after swapping/formatting the card): hold the button on D3 for 3 s.
 */

#include <Arduino.h>
#include <avr/eeprom.h>
#include <Wire.h>
#include <U8g2lib.h>

// ---------------- Configuration ----------------
const uint32_t LIMIT_SECONDS   = 3UL * 3600UL;  // 3 h = 64 GB card
const uint16_t SAVE_INTERVAL_S = 30;            // backup save period
const uint16_t RESET_HOLD_MS   = 3000;          // hold time to reset timer
const uint8_t  PIN_POWER_SENSE = 2;             // INT0, USB 5V via divider
const uint8_t  PIN_RESET_BTN   = 3;             // button to GND
#define POWER_SENSE_ENABLED 1                   // 0 if D2 circuit not fitted
// ------------------------------------------------

U8G2_SSD1306_128X32_UNIVISION_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);

// ---------------- EEPROM ring buffer ----------------
struct Record {
  uint32_t seq;      // increases with every save; highest valid = newest
  uint16_t elapsed;  // seconds powered since last reset
  uint8_t  crc;
};
const uint8_t  SLOT_SIZE = sizeof(Record);               // 7 bytes
const uint16_t NUM_SLOTS = (E2END + 1) / SLOT_SIZE;      // 146 on ATmega328P

volatile uint32_t gSeq      = 0;
volatile uint16_t gNextSlot = 0;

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

// Writes one record byte by byte. Interrupts are blocked only for the few
// cycles it takes to start each byte, so the power-fail ISR can still run
// between bytes (it will write its own record into the next slot).
static void writeRecordAt(uint16_t slot, uint32_t seq, uint16_t elapsed) {
  Record r;
  r.seq = seq;
  r.elapsed = elapsed;
  r.crc = crc8((const uint8_t *)&r, sizeof(Record) - 1);
  const uint8_t *p = (const uint8_t *)&r;
  uint8_t *addr = (uint8_t *)(slot * SLOT_SIZE);
  for (uint8_t i = 0; i < SLOT_SIZE; i++, addr++) {
    eeprom_busy_wait();
    uint8_t sreg = SREG;
    cli();
    if (eeprom_read_byte(addr) != p[i]) eeprom_write_byte(addr, p[i]);
    SREG = sreg;
  }
}

static void saveElapsed(uint16_t elapsed) {
  uint8_t sreg = SREG;
  cli();
  uint16_t slot = gNextSlot;
  gNextSlot = (slot + 1) % NUM_SLOTS;
  uint32_t seq = ++gSeq;
  SREG = sreg;
  writeRecordAt(slot, seq, elapsed);
}

static uint16_t loadElapsed() {
  bool found = false;
  uint32_t bestSeq = 0;
  uint16_t bestSlot = 0, bestElapsed = 0;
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
  if (!found) return 0;
  gSeq = bestSeq;
  gNextSlot = (bestSlot + 1) % NUM_SLOTS;
  return bestElapsed;
}

// ---------------- Timekeeping ----------------
volatile uint16_t gElapsed = 0;   // whole seconds
volatile uint16_t gMsAccum = 0;   // sub-second remainder
uint32_t lastMs = 0;
uint16_t lastSaved = 0;
volatile bool gPowerFailSaved = false;

static uint16_t elapsedRounded() {  // call with interrupts off or from ISR
  uint16_t e = gElapsed;
  if (gMsAccum >= 500 && e < 0xFFFF) e++;
  return e;
}

#if POWER_SENSE_ENABLED
void onPowerFail() {
  if (gPowerFailSaved) return;
  gPowerFailSaved = true;
  saveElapsed(elapsedRounded());
}
#endif

static void tick() {
  uint32_t now = millis();
  uint32_t delta = now - lastMs;
  lastMs = now;
  uint8_t sreg = SREG;
  cli();
  uint32_t acc = gMsAccum + delta;
  while (acc >= 1000) {
    acc -= 1000;
    if (gElapsed < 0xFFFF) gElapsed++;
  }
  gMsAccum = acc;
  SREG = sreg;
}

static uint16_t readElapsed() {
  uint8_t sreg = SREG;
  cli();
  uint16_t e = gElapsed;
  SREG = sreg;
  return e;
}

static void resetTimer() {
  uint8_t sreg = SREG;
  cli();
  gElapsed = 0;
  gMsAccum = 0;
  SREG = sreg;
  saveElapsed(0);
  lastSaved = 0;
}

// ---------------- Display ----------------
static void fmtHMS(char *buf, uint32_t s, char prefix) {
  uint8_t h = s / 3600;
  uint8_t m = (s / 60) % 60;
  uint8_t sec = s % 60;
  if (prefix) sprintf(buf, "%c%u:%02u:%02u", prefix, h, m, sec);
  else        sprintf(buf, "%u:%02u:%02u", h, m, sec);
}

static void drawCentered(const char *txt, uint8_t baseline) {
  uint8_t w = oled.getStrWidth(txt);
  oled.drawStr((128 - w) / 2, baseline, txt);
}

static void drawScreen(uint16_t elapsed, bool resetPending, uint16_t holdMs) {
  char buf[16];
  oled.clearBuffer();

  if (resetPending) {
    oled.setFont(u8g2_font_helvB10_tr);
    drawCentered("HOLD TO RESET", 13);
    uint8_t w = (uint32_t)holdMs * 124 / RESET_HOLD_MS;
    oled.drawFrame(0, 20, 128, 10);
    oled.drawBox(2, 22, w, 6);
  } else if (elapsed < LIMIT_SECONDS) {
    uint32_t remaining = LIMIT_SECONDS - elapsed;
    fmtHMS(buf, remaining, 0);
    oled.setFont(u8g2_font_logisoso22_tn);
    drawCentered(buf, 23);
    // progress bar = time left
    uint8_t w = (uint32_t)remaining * 124 / LIMIT_SECONDS;
    oled.drawFrame(0, 26, 128, 6);
    oled.drawBox(2, 28, w, 2);
  } else {
    oled.setFont(u8g2_font_helvB14_tr);
    if (elapsed & 1) {
      drawCentered("CARD FULL", 23);
    } else {
      fmtHMS(buf, elapsed - LIMIT_SECONDS, '+');  // overtime
      drawCentered(buf, 23);
    }
  }
  oled.sendBuffer();
}

// ---------------- Main ----------------
void setup() {
  pinMode(PIN_RESET_BTN, INPUT_PULLUP);

  gElapsed = loadElapsed();
  lastSaved = gElapsed;

  oled.begin();
  oled.setBusClock(400000);
  oled.setContrast(255);

#if POWER_SENSE_ENABLED
  pinMode(PIN_POWER_SENSE, INPUT);
  attachInterrupt(digitalPinToInterrupt(PIN_POWER_SENSE), onPowerFail, FALLING);
#endif

  lastMs = millis();
}

void loop() {
#if POWER_SENSE_ENABLED
  if (gPowerFailSaved) {
    // Saved already; we are running on the capacitor. Cut display current
    // and wait. If USB comes back without a brown-out reset, carry on.
    oled.setPowerSave(1);
    while (digitalRead(PIN_POWER_SENSE) == LOW) { }
    oled.setPowerSave(0);
    gPowerFailSaved = false;
  }
#endif

  tick();
  uint16_t elapsed = readElapsed();

  // Backup periodic save
  if ((uint16_t)(elapsed - lastSaved) >= SAVE_INTERVAL_S) {
    saveElapsed(elapsed);
    lastSaved = elapsed;
  }

  // Reset button: hold for RESET_HOLD_MS
  static uint32_t pressStart = 0;
  static bool pressing = false, didReset = false;
  uint16_t holdMs = 0;
  if (digitalRead(PIN_RESET_BTN) == LOW) {
    if (!pressing) { pressing = true; pressStart = millis(); }
    holdMs = millis() - pressStart;
    if (!didReset && holdMs >= RESET_HOLD_MS) {
      resetTimer();
      didReset = true;
      elapsed = 0;
    }
  } else {
    pressing = false;
    didReset = false;
  }
  bool showHold = pressing && !didReset && holdMs > 200;

  // Redraw on change only
  static uint16_t lastDrawn = 0xFFFF;
  static bool lastHold = false;
  if (elapsed != lastDrawn || showHold || showHold != lastHold) {
    drawScreen(elapsed, showHold, holdMs);
    lastDrawn = elapsed;
    lastHold = showHold;
  }
}
