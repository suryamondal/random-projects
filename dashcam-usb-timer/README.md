# USB Dashcam Recording Timer

Counts down from 3:00:00 while the dashcam is powered and resumes after power loss. Instead of a
progress bar, the screen inverts from left to right as the card fills.
At 0 it rolls over to 3:00:00, a "FULL" count goes up by one and the whole display inverts
(it flips between normal and inverted at each rollover). The report (`latex/`) shows every screen.
A total driven time is kept alongside the countdown. The Pro Mini's own RESET button:
1st press shows the total and "RESET: CLEAR TIMER"; a 2nd press clears the countdown and shows
"RESET: CLEAR TOTAL"; a 3rd press clears the total. Each next press must come within 6 s
(an inverted area sweeps across the screen meanwhile); otherwise nothing is cleared.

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
The Pro Mini is programmed with an **Arduino UNO R4 WiFi running ArduinoISP** ("Arduino as ISP").
It writes the chip directly over SPI, so no reset timing is needed.

### Programming connections
| UNO R4 WiFi | Pro Mini | Signal |
|---|---|---|
| D13 | D13 | SCK |
| D12 | D12 | MISO |
| D11 | D11 | MOSI |
| D10 | RST (pin) | reset |
| 5V | VCC | power |
| GND | GND | ground |

- These are SPI pins, not serial: SCK is the clock, MOSI carries data from the R4 to the Pro Mini,
  MISO carries data back. They connect straight through (D11→D11, D12→D12, D13→D13), and
  TX/RX (D1/D0) are not used.
- All of these are edge pins on the Pro Mini.
- Unplug the dashcam USB while programming, so the Pro Mini is not also powered through RAW.
- The OLED can stay connected.
- Optional status LEDs on the R4 (each via 220 Ω to GND): D9 heartbeat, D8 error, D7 programming.

### Steps
1. Load ArduinoISP onto the R4: *File → Examples → 11.ArduinoISP → ArduinoISP*, board
   *Arduino UNO R4 WiFi*, Upload.
2. Install the **U8g2** library (Library Manager).
3. Select board *Arduino Pro or Pro Mini*, processor *ATmega328P (5V, 16 MHz)*, programmer
   *Arduino as ISP*.
4. Open `usb_timer.ino` and use *Sketch → **Upload Using Programmer*** (the normal Upload button
   does not work with this setup).

```
arduino-cli lib install U8g2
arduino-cli compile --fqbn arduino:avr:pro:cpu=16MHzatmega328 usb_timer
arduino-cli upload  --fqbn arduino:avr:pro:cpu=16MHzatmega328 -P arduinoasisp -p /dev/ttyACM0 usb_timer
```

Effects of programming over ISP
- The Pro Mini's bootloader is overwritten. That is fine: the R4 is now the way to program it, and
  the board starts slightly faster after RESET. *Tools → Burn Bootloader* puts it back if needed.
- The EEPROM is erased, so the timer starts from 3:00:00 after each upload.

If it fails
- *"not in sync"* / *"programmer is not responding"*: after step 1, put a 10 µF capacitor between
  the R4's RESET and GND (− to GND) so the R4 does not reset when the upload starts.
- If ArduinoISP does not work on the R4 (it was written for AVR boards), the fallback is a
  serial-passthrough sketch on the R4 with R4 D1 (TX) → Pro Mini RXI, R4 D0 (RX) → Pro Mini TXO,
  5V → VCC, GND → GND, pressing the Pro Mini's RESET by hand as the upload starts (57600 baud).

### Quick test build
To see rollovers without waiting 3 h, build with a short limit (here 60 s), then upload the
normal build again afterwards:
```
arduino-cli compile --fqbn arduino:avr:pro:cpu=16MHzatmega328 \
  --build-property "compiler.cpp.extra_flags=-DTEST_LIMIT_S=60" usb_timer
arduino-cli upload  --fqbn arduino:avr:pro:cpu=16MHzatmega328 -P arduinoasisp -p /dev/ttyACM0 usb_timer
```

## Settings (top of `usb_timer.ino`)
| Constant | Default | Meaning |
|---|---|---|
| `LIMIT_SECONDS` | 10800 (3 h) | Countdown length |
| `SAVE_INTERVAL_S` | 30 | Save period (set 60 for 1 min) |
| `POWER_UP_ADD_S` | 15 | Seconds added to the elapsed time at each power-up |
| `CLEAR_MIN_MS` | 1000 | Next RESET press accepted from (ms after start-up)… |
| `CLEAR_WINDOW_MS` | 6000 | …until this long after start-up |
| `DISPLAY_UPSIDE_DOWN` | true | Rotate the display 180° (to suit how it is mounted) |

## Accuracy and EEPROM life
- Timing comes from the Pro Mini's clock. Boards with a ceramic resonator can drift ±0.5 %,
  which is up to about ±1 minute over 3 h. Boards with a crystal are much closer.
- Saves go into a CRC-checked ring of 78 slots across the EEPROM. At one save every 30 s that is
  about 4.6 writes per slot for each 3-hour card, so the EEPROM will last tens of thousands of cards.
  A save that is cut off by power loss is ignored and the previous save is used.
