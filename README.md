# USB Dashcam Recording Timer

Counts down from 3:00:00 while the dashcam is powered and resumes after power loss.
At 0 the screen alternates between "CARD FULL" and the overtime (+H:MM:SS).
To reset after a card swap, hold the button for 3 s.

## Parts
- Arduino Pro Mini 5V/16 MHz
- 0.91" 128x32 SSD1306 I2C OLED
- USB male-to-female cable (cut in the middle)
- Tactile push button (for reset)
- **For power-fail save (recommended):** 1N5817 Schottky diode, 1000–2200 µF 10 V electrolytic capacitor, 10 kΩ and 47 kΩ resistors

## Wiring

```
USB cable (cut)                         Pro Mini
 RED  (+5V) ──┬─────────────── RED  (to dashcam, rejoin)
              │
              ├──|>|── 1N5817 ──┬──── VCC   (NOT RAW)
              │   (stripe → VCC)│
              │               ═══ 1000–2200 µF (+ to VCC, − to GND)
              │                 │
              └── 10k ──┬────── D2
                        47k
                        │
 BLACK (GND) ───────────┴───────┴──── GND ── BLACK (to dashcam, rejoin)
 GREEN / WHITE (data) ─────────────── rejoin straight through (not used)

OLED:  VCC → VCC,  GND → GND,  SDA → A4,  SCL → A5
Button: D3 ── button ── GND
```

Notes
- Feed **VCC**, not RAW. RAW goes through the on-board regulator, which needs more than 5 V.
- The diode stops the capacitor from feeding the dashcam, so the cap powers only the Arduino
  for the ~50–100 ms the save needs. With the diode in place VCC is about 4.6 V, which is fine.
- A4/A5 are the two pins on the inner edge of the Pro Mini (on some clones they sit near the corner).
- Optional: remove the Pro Mini's power LED so it draws less current and the capacitor lasts longer.

## Without the diode/capacitor/divider
Set `#define POWER_SENSE_ENABLED 0` in the sketch and power VCC straight from the USB red wire.
The timer then saves every 30 s and can lose up to 30 s per power cycle. In that case the
timer shows *more* time left than is true, so allow some margin.

## Build / upload
- Library: **U8g2** (Library Manager)
- Board: *Arduino Pro or Pro Mini*, Processor: *ATmega328P (5V, 16 MHz)*
- Upload with a USB-serial (FTDI/CH340) adapter. Unplug the dashcam USB while programming.

```
arduino-cli compile --fqbn arduino:avr:pro:cpu=16MHzatmega328 usb_timer
arduino-cli upload  --fqbn arduino:avr:pro:cpu=16MHzatmega328 -p /dev/ttyUSB0 usb_timer
```

## Settings (top of `usb_timer.ino`)
| Constant | Default | Meaning |
|---|---|---|
| `LIMIT_SECONDS` | 10800 (3 h) | Countdown length |
| `SAVE_INTERVAL_S` | 30 | Backup save period |
| `RESET_HOLD_MS` | 3000 | Button hold time to reset |

## Accuracy and EEPROM life
- Timing comes from the Pro Mini's clock. Boards with a ceramic resonator can drift ±0.5 %,
  which is up to about ±1 minute over 3 h. Boards with a crystal are much closer.
- Saves go into a CRC-checked ring of 146 slots across the EEPROM. That works out to about
  2–3 writes per slot for each 3-hour card, so the EEPROM will last tens of thousands of cards.
  A save that is cut off by power loss is ignored and the previous save is used.
