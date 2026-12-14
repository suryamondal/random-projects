# USB Dashcam Recording Timer

Counts down from 3:00:00 while the dashcam is powered and resumes after power loss.
At 0 it rolls over to 3:00:00, a "FULL" count goes up by one and the whole display inverts
(it flips between normal and inverted at each rollover). The report (`latex/`) shows every screen.
To clear after a card swap, press the Pro Mini's own RESET button, then press it again
while the screen says PRESS RESET AGAIN. One press on its own changes nothing.

## Parts
- Arduino Pro Mini 5V/16 MHz
- 0.91" 128x32 SSD1306 I2C OLED
- USB male-to-female cable (cut in the middle)

## Wiring

```
USB cable (cut)                          Pro Mini
 RED   (+5V) ──┬── RED   (to dashcam) ── RAW
 BLACK (GND) ──┬── BLACK (to dashcam) ── GND
 GREEN / WHITE (data) ── rejoin straight through (not used)

OLED:   VCC → VCC,  GND → GND,  SDA → A4,  SCL → A5
```

Notes
- Feed **RAW**. It goes through the on-board 5 V regulator, which drops only about 0.05–0.1 V at
  this circuit's 25–40 mA, so VCC is about 4.8–4.95 V. That is ample for the OLED (3.3–5 V) and the
  ATmega at 16 MHz (needs ≈3.8 V).
- Some clones use an AMS1117-5.0 (≈1 V drop, VCC ≈ 4.0 V): works, but with little margin. Measure
  VCC with the board powered through RAW; 4.7 V or more is fine.
- A4/A5 are the two pins on the inner edge of the Pro Mini (on some clones they sit near the corner).
- The time is saved every 30 s, so 0–30 s can go uncounted per power cycle. To make up for it,
  15 s (the average loss) is taken off the time left at every power-up (`POWER_UP_ADD_S`).

## Build / upload
- Library: **U8g2** (Library Manager)
- Board: *Arduino Pro or Pro Mini*, Processor: *ATmega328P (5V, 16 MHz)*
- Upload with a USB-serial (FTDI/CH340) adapter. The adapter feeds VCC and USB feeds RAW, so they are
  not tied together, but unplugging the dashcam USB while programming is still the simplest habit.

```
arduino-cli compile --fqbn arduino:avr:pro:cpu=16MHzatmega328 usb_timer
arduino-cli upload  --fqbn arduino:avr:pro:cpu=16MHzatmega328 -p /dev/ttyUSB0 usb_timer
```

## Settings (top of `usb_timer.ino`)
| Constant | Default | Meaning |
|---|---|---|
| `LIMIT_SECONDS` | 10800 (3 h) | Countdown length |
| `SAVE_INTERVAL_S` | 30 | Save period (set 60 for 1 min) |
| `POWER_UP_ADD_S` | 15 | Seconds added to the elapsed time at each power-up |
| `CLEAR_MIN_MS` | 1000 | Second RESET press accepted from (ms after start-up)… |
| `CLEAR_WINDOW_MS` | 6000 | …until this long after start-up |

## Accuracy and EEPROM life
- Timing comes from the Pro Mini's clock. Boards with a ceramic resonator can drift ±0.5 %,
  which is up to about ±1 minute over 3 h. Boards with a crystal are much closer.
- Saves go into a CRC-checked ring of 113 slots across the EEPROM. At one save every 30 s that is
  about 3.2 writes per slot for each 3-hour card, so the EEPROM will last tens of thousands of cards.
  A save that is cut off by power loss is ignored and the previous save is used.
