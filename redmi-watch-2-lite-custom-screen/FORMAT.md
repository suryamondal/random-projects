# Redmi Watch 2 Lite watch-face binary format

Reverse-engineered from four faces in `samples/`:
`maya-65130015.bin` ("Maya", analog + digital), `mitu-65130030.bin` ("Mitu",
digital), `full-function-65130040.bin` ("Full Function", progress rings) and
`arc-of-black-65130085.bin` ("Arc Of Black", weather). Mi Fitness 3.60.0i cached it on the phone at:

```
/sdcard/Android/data/com.xiaomi.wearable/files/WatchFace/<device id>/<face id>/<md5 of file>
```

`tools/xwf.py` implements everything below. Re-rendering the face from its
parts reproduces the preview image embedded in the file.

All integers are little-endian unless noted. A *ref* is a `u32` resource id:
the top byte is the section/type and the low bytes are the index, e.g.
`0x03000004` = section 3, item 4.

**Confidence:** ✅ = verified by rendering; ❓ = inferred from one sample only.

## File header

| Offset | Size | Field |
|-------:|-----:|-------|
| 0x00 | 4 | magic `5A A5 34 12` ✅ |
| 0x04 | 12 | zero |
| 0x10 | 16 | unknown: `01 07 00 00 00 00 01 00 00 00 00 00 01 00 00 00` ❓ (version / device type?) |
| 0x20 | 4 | offset of preview image ✅ |
| 0x24 | 4 | zero |
| 0x28 | 64 | face id, NUL-terminated ASCII ✅ |
| 0x68 | 64 | face name, NUL-terminated ✅ |
| 0xA8 | 4 | zero |
| 0xAC | 4 | same as 0x20 (end of resource data / preview offset) ❓ |
| 0xB0 | 10 × 8 | section table: `u32 count, u32 table_offset` per section ✅ |

## Sections

Each section table holds `count` 16-byte entries:
`u32 ref, u32 0, u32 data_offset, u32 data_size`. Section *k* holds only
refs with type byte *k*.

| Section | Contents | Data record |
|--------:|----------|-------------|
| 0 | layout: what to draw, where, in draw order ✅ | `u32 ref, u16 x, u16 y, 8 × 0` |
| 2 | single images ✅ | image header + pixels |
| 3 | image arrays (digits 0–9, weekday names) ✅ | image header + frames |
| 7 | data-bound widgets ✅ | 20 bytes (number/list) or 32 bytes (hand) |
| 1, 4–6, 8, 9 | unused in this sample | ? |

## Images (sections 2, 3 and the preview)

12-byte header, then pixels:

| Offset | Size | Field |
|-------:|-----:|-------|
| 0 | 1 | pixel format, `7` ✅ (the only one seen) |
| 1 | 1 | frame count (0 = single image) ✅ |
| 2 | 2 | zero |
| 4 | 2 | width ✅ |
| 6 | 2 | height ✅ |
| 8 | 4 | data size = w × h × 3 × frames ✅ |

**Format 7:** each frame is a **big-endian RGB565 plane** (w·h·2 bytes)
followed by an **8-bit alpha plane** (w·h bytes). Frames of an array are
stored one after another. ✅

The screen is 320 × 360; the preview is 178 × 200.

## Widgets (section 7)

| Offset | Size | Field |
|-------:|-----:|-------|
| 0 | 1 | data field ✅ |
| 1 | 1 | data category ✅ |
| 2 | 1 | digit count ✅ |
| 3 | 1 | kind ✅ (see below) |
| 4 | 4 | zero |
| 8 | 4 | ref to the image/array to draw ✅ |
| 12 | 1 | zero |
| 13 | 1 | (numbers) px between digits ✅ (0 in Maya/Mitu; 2 and 4 in Full Function) |
| 14 | 2 | zero |
| 16 | 4 | (numbers) suffix image ref, 0 if none, e.g. `%` ✅ |

Numbers are 20 bytes. Kind `0x20` (frame index) is 16 bytes, or 16 + 4·n
with a value table: `n` u32 values, one per frame; frame *i* is shown when the
value equals entry *i* ✅ (Arc Of Black weather icons).

Clock hands (kind `0x30`) are 32 bytes:

| Offset | Size | Field |
|-------:|-----:|-------|
| 16 | 1 | zero |
| 17 | 1 | max value: 24 for hours, 60 for min/sec ✅ |
| 18 | 2 | zero |
| 20 | 2 | pivot x within the hand image ✅ |
| 22 | 2 | pivot y within the hand image ✅ |
| 24 | 2 | start angle, 0.1° ❓ (0 in sample) |
| 26 | 2 | sweep over max value, 0.1° ✅ (7200 for hours, 3600 for min/sec) |
| 28 | 4 | zero |

The hand image points straight up. It is placed at the layout x/y and rotated
clockwise around the pivot.

Progress rings (kind `0x40`) are 40 bytes ✅ (Full Function):

| Offset | Size | Field |
|-------:|-----:|-------|
| 8 | 4 | lit ring image (full ring in the accent colour) |
| 12 | 4 | unlit ring image (dim ring + icon), drawn underneath |
| 16 | 4 | `1` ❓ |
| 20 | 4 | zero |
| 24 | 1 | zero |
| 25 | 1 | max value: 100 |
| 26 | 2 | zero |
| 28 | 2 | ring centre x within the image |
| 30 | 2 | ring centre y within the image |
| 32 | 2 | start angle, 0.1° (0 = 12 o'clock) |
| 34 | 2 | sweep at max value, 0.1° (3600 = full circle) |
| 36 | 2 | ring radius ❓ (26–27 for a 76 px image) |
| 38 | 2 | stroke width ❓ (7) |

The watch shows the lit ring only over `sweep × value / max`, clockwise from
the start angle. Rendering it that way reproduces the preview.

### Data sources (category : field)

**Reference:** EasyFace v4.51 (github.com/m0tral/EasyFace) ships
`DeviceInfo.db`, an XML list of every data source per watch model. Its IDs
are these two bytes as hex, field first: `0811` = `11:08` (hour). The
**Redmi Watch 2 Lite** entry (type 10) lists 39 sources: time and date
parts (incl. year, AM/PM, separate high/low digits), weather icon and
temperature, battery, heart rate and zone, steps and step %, calories and
calorie %, stand, stress, sleep score, and sleep-mode / Bluetooth /
screen-lock status. It has **no sunrise/sunset** (those exist only on Redmi
Watch 4/5/6, Mi Watch S3–S5 and Mi Band 8–10 Pro) and no model has moon
data. `tools/xwf.py` carries the full list in `SOURCES`.

The table below is what the samples confirm.

| Code | Meaning | Seen as |
|------|---------|---------|
| `11:08` | hour | digits, hour hand ✅ |
| `11:10` | minute | digits, minute hand ✅ |
| `11:18` | second | second hand ✅ |
| `12:10` | month | digits ✅ (Mitu) |
| `12:18` | day of month | digits ✅ |
| `12:20` | weekday, 0 = Sunday | frame index ✅ |
| `21:08` | steps | digits, 5 ✅ |
| `21:10` | steps, % of goal | ring ✅ |
| `22:08` | heart rate | digits ✅ |
| `23:08` | calories | digits, 5 ✅ |
| `23:10` | calories, % of goal | ring ✅ |
| `31:20` | temperature, °C (can be negative) | digits ✅ |
| `31:30` | weather condition code | frame index with value table ✅ |
| `41:08` | battery % | digits, ring ✅ |

The field byte reads like a sub-index: `08` is the main value of a category
and `10` the next one (minute, month, goal %).

Weather codes and icons seen (Arc Of Black): 0 sunny, 1 partly cloudy,
2 cloudy, 4 thunderstorm, 5–9 and 14–18 rain/snow/sleet levels, fog, 20 wind,
33 haze/smog, 53 haze, 99 unknown ("?"), 301 rain. The exact meaning of each
middle code is read off its icon only.

Sunrise/sunset, year, AM/PM etc. are not in any sample yet.
Collect more faces to map them.

### Kinds

| Kind | Meaning |
|------|---------|
| `0x1X` | number. Bit 0: left-aligned at x. Bit 1: centred on x. Neither: right-aligned, ending at x. Bit 2: zero-padded to digit count ✅ |
| `0x10` | number, right-aligned (Arc Of Black steps, ends at its icon) ✅ |
| `0x11` | number, left-aligned (Full Function battery; Maya's weekday, a 1-digit number picking a frame) ✅ |
| `0x12` | number, centred on x ✅ |
| `0x15` | number, zero-padded, left-aligned ✅ |
| `0x20` | draw frame[value] of an array (Full Function weekday) ✅ |
| `0x30` | rotating hand ✅ |
| `0x40` | progress ring ✅ |

Digits sit in fixed slots of the digit image width plus the spacing byte.
A digit set with 11 frames has `-` as frame 10, used for negative values.
With `0x12` the whole string (digits + suffix) is centred on x; whether the suffix counts is ±7 px
uncertain (the two previews disagree). Mitu's preview draws its minute "16"
tighter than its fixed slots allow; Maya's preview matches fixed slots, so
Mitu's preview is taken to be hand-made.

## Open questions

- Header bytes 0x10–0x1F.
- Whether the watch checks the face id, or any checksum, before accepting an
  upload. No checksum field has been found; the phone names the file by its
  MD5, but that MD5 is not stored inside the file.
- Other pixel formats (palette / compressed) that other faces may use.
- Sections 1, 4–6, 8, 9.
- (Answered) Sunrise/sunset is not a data source on this watch; see the
  reference above.
