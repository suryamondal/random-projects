#!/usr/bin/env python3
"""Parser for Xiaomi watch-face binaries (Redmi Watch 2 Lite, magic 5A A5 34 12).

Format reverse-engineered from a face cached by Mi Fitness; see ../FORMAT.md.

Usage:
    xwf.py info    FACE.bin            # print the parsed structure as JSON
    xwf.py extract FACE.bin OUTDIR     # dump every image as PNG + layout.json
    xwf.py render  FACE.bin OUT.png [--time 08:16:00] [--date 2024-08-06]
                                       [--battery 80] [--heart 102]
                                       [--steps 8000] [--calories 600]
                                       [--temp 26] [--weather 1]
                                       # compose the face from its parts

Requires Pillow for extract/render.
"""
import argparse
import datetime as dt
import json
import os
import struct
import sys
from dataclasses import dataclass, field, asdict

MAGIC = 0x1234A55A
SECTION_TABLE = 0xB0
SECTION_COUNT = 10

# Section index == the type byte (top byte) of the resource ids it holds.
SEC_LAYOUT = 0   # element placements: ref, x, y
SEC_IMAGE = 2    # single images
SEC_ARRAY = 3    # image arrays (digit sets, weekday names, ...)
SEC_WIDGET = 7   # data-bound widgets (numbers, lists, clock hands)

# Widget data sources: (category, field) -> name. From the Redmi Watch 2 Lite
# entry of EasyFace's DeviceInfo.db (ID "FFCC" = field FF, category CC, hex),
# confirmed in the samples where marked.
SOURCES = {
    (0x11, 0x08): "hour",                # sample
    (0x11, 0x09): "hour_low",            # low digit
    (0x11, 0x10): "minute",              # sample
    (0x11, 0x11): "minute_low",
    (0x11, 0x12): "minute_high",
    (0x11, 0x18): "second",              # sample
    (0x11, 0x19): "second_low",
    (0x12, 0x08): "year",
    (0x12, 0x10): "month",               # sample
    (0x12, 0x18): "day",                 # sample
    (0x12, 0x19): "day_low",
    (0x12, 0x20): "weekday",             # sample, 0 = Sunday
    (0x13, 0x08): "am_pm",
    (0x21, 0x08): "steps",               # sample
    (0x21, 0x10): "steps_progress",      # sample, % of step goal
    (0x22, 0x08): "heart_rate",          # sample
    (0x22, 0x10): "heart_rate_zone",     # 1-5
    (0x23, 0x08): "calories",            # sample
    (0x23, 0x10): "calories_progress",   # sample, % of calorie goal
    (0x24, 0x08): "stand",
    (0x26, 0x08): "stress",              # 0-100
    (0x28, 0x08): "sleep_score",
    (0x31, 0x20): "temperature",         # sample, degrees C
    (0x31, 0x30): "weather",             # sample, Xiaomi weather code
    (0x31, 0x50): "weather_unknown_50",  # listed, meaning unclear
    (0x41, 0x08): "battery",             # sample
    (0x41, 0x18): "sleep_mode",          # 0/1
    (0x41, 0x20): "bt_connected",        # 0/1
    (0x41, 0x30): "screen_locked",       # 0/1
}

# Widget kinds (byte 3 of a widget record). See FORMAT.md.
# 0x1X are numbers: bit 0 = left-aligned at x, bit 1 = centred on x,
# neither = right-aligned (ends at x); bit 2 = zero-padded to `digits`.
# Seen: 0x10, 0x11, 0x12, 0x15. Frame 10 of an 11-frame digit set is '-'.
KIND_NUMBER_MASK = 0xF0
KIND_NUMBER_BASE = 0x10
NUM_LEFT = 0x01
NUM_CENTRE = 0x02
NUM_PAD = 0x04
KIND_INDEX = 0x20          # draw frame[i] of an array, i = value or its
                           # position in value_map when the widget has one
KIND_HAND = 0x30           # rotating image (analog hand)
KIND_ARC = 0x40            # progress ring: reveal part of an image


def ref_str(ref):
    return f"0x{ref:08x}"


@dataclass
class Image_:
    ref: int
    fmt: int
    count: int        # number of frames (1 for a single image)
    width: int
    height: int
    data_offset: int
    data_size: int


@dataclass
class Placement:
    ref: int
    x: int
    y: int


@dataclass
class Widget:
    ref: int
    source: str
    source_raw: str
    kind: int
    digits: int
    image_ref: int
    suffix_ref: int = 0
    spacing: int = 0           # numbers: px between digits
    # clock hands and arcs
    max_value: int = 0
    pivot_x: int = 0           # hands: pivot in the image; arcs: ring centre
    pivot_y: int = 0
    start_angle: float = 0.0   # degrees, 0 = 12 o'clock, clockwise
    sweep_angle: float = 0.0   # degrees covered over max_value
    # arcs only
    bg_ref: int = 0            # unlit ring image
    radius: int = 0            # ring radius / stroke width (not needed to draw)
    stroke: int = 0
    # frame index only: frame i is shown when value == value_map[i]
    value_map: list = field(default_factory=list)
    raw: str = ""


@dataclass
class Face:
    face_id: str
    name: str
    header_unknown: str
    preview: Image_
    sections: list
    images: dict = field(default_factory=dict)      # ref -> Image_
    placements: list = field(default_factory=list)
    widgets: dict = field(default_factory=dict)     # ref -> Widget


def _cstr(b):
    return b.split(b"\0", 1)[0].decode("utf-8", "replace")


def _image_header(d, ref, off):
    fmt, count, _, w, h, size = struct.unpack_from("<BBHHHI", d, off)
    if fmt != 7:
        raise ValueError(f"{ref_str(ref)}: unsupported pixel format {fmt}")
    count = count or 1
    if size != w * h * 3 * count:
        raise ValueError(f"{ref_str(ref)}: size {size} != {w}x{h}x3x{count}")
    return Image_(ref, fmt, count, w, h, off + 12, size)


def parse(d):
    if len(d) < SECTION_TABLE + 8 * SECTION_COUNT:
        raise ValueError("file too short")
    if struct.unpack_from("<I", d, 0)[0] != MAGIC:
        raise ValueError("bad magic (expected 5A A5 34 12)")

    preview_off = struct.unpack_from("<I", d, 0x20)[0]
    face = Face(
        face_id=_cstr(d[0x28:0x68]),
        name=_cstr(d[0x68:0xA8]),
        header_unknown=d[0x10:0x20].hex(" "),
        preview=_image_header(d, -1, preview_off),
        sections=[struct.unpack_from("<II", d, SECTION_TABLE + 8 * i)
                  for i in range(SECTION_COUNT)],
    )

    for sec, (n, table) in enumerate(face.sections):
        for i in range(n):
            ref, _, off, size = struct.unpack_from("<IIII", d, table + 16 * i)
            if ref >> 24 != sec:
                raise ValueError(f"{ref_str(ref)} found in section {sec}")
            if off + size > len(d):
                raise ValueError(f"{ref_str(ref)} runs past end of file")
            if sec == SEC_LAYOUT:
                tref, x, y = struct.unpack_from("<IHH", d, off)
                face.placements.append(Placement(tref, x, y))
            elif sec in (SEC_IMAGE, SEC_ARRAY):
                face.images[ref] = _image_header(d, ref, off)
            elif sec == SEC_WIDGET:
                face.widgets[ref] = _widget(d, ref, off, size)
            else:
                print(f"warning: {ref_str(ref)} in unknown section {sec}, "
                      f"{size} bytes skipped", file=sys.stderr)
    return face


def _widget(d, ref, off, size):
    field_, cat, digits, kind = d[off:off + 4]
    img = struct.unpack_from("<I", d, off + 8)[0]
    w = Widget(ref=ref, source=SOURCES.get((cat, field_), "unknown"),
               source_raw=f"{cat:02x}:{field_:02x}", kind=kind, digits=digits,
               image_ref=img, raw=d[off:off + size].hex(" "))
    if kind & KIND_NUMBER_MASK == KIND_NUMBER_BASE and size >= 20:
        w.spacing = d[off + 13]
        w.suffix_ref = struct.unpack_from("<I", d, off + 16)[0]
    if kind == KIND_INDEX and size > 16:
        w.value_map = list(struct.unpack_from(f"<{(size - 16) // 4}I", d, off + 16))
    if kind == KIND_ARC and size >= 40:
        w.bg_ref = struct.unpack_from("<I", d, off + 12)[0]
        w.max_value = d[off + 25]
        (w.pivot_x, w.pivot_y, start, sweep,
         w.radius, w.stroke) = struct.unpack_from("<HHHHHH", d, off + 28)
        w.start_angle, w.sweep_angle = start / 10, sweep / 10
    if kind == KIND_HAND and size >= 32:
        w.max_value = d[off + 17]
        w.pivot_x, w.pivot_y, start, sweep = struct.unpack_from(
            "<HHHH", d, off + 20)
        w.start_angle, w.sweep_angle = start / 10, sweep / 10
    return w


# ---------------------------------------------------------------- pixels

def decode_frame(d, img, index=0):
    """Return frame `index` of an image as a Pillow RGBA image.

    Each frame is a big-endian RGB565 plane (w*h*2) followed by an alpha
    plane (w*h). Frames of an array follow each other.
    """
    from PIL import Image
    n = img.width * img.height
    base = img.data_offset + index * 3 * n
    rgb = d[base:base + 2 * n]
    alpha = d[base + 2 * n:base + 3 * n]
    out = bytearray(4 * n)
    for i in range(n):
        v = rgb[2 * i] << 8 | rgb[2 * i + 1]
        r, g, b = v >> 11, (v >> 5) & 63, v & 31
        out[4 * i:4 * i + 4] = bytes(
            ((r << 3) | (r >> 2), (g << 2) | (g >> 4), (b << 3) | (b >> 2),
             alpha[i]))
    return Image.frombytes("RGBA", (img.width, img.height), bytes(out))


# ---------------------------------------------------------------- render

def _value(src, now, battery, heart, steps=8000, calories=600,
           steps_goal=10000, calories_goal=1000, temperature=26, weather=1):
    return {
        "temperature": temperature, "weather": weather,
        "month": now.month, "steps": steps, "calories": calories,
        "steps_progress": min(100, steps * 100 // steps_goal),
        "calories_progress": min(100, calories * 100 // calories_goal),
        "hour": now.hour, "minute": now.minute, "second": now.second,
        "day": now.day,
        "weekday": (now.weekday() + 1) % 7,  # face arrays start at Sunday
        "battery": battery, "heart_rate": heart,
    }.get(src)


def render(d, face, now, battery=80, heart=102, **values):
    """values: steps, calories, steps_goal, calories_goal, temperature, weather."""
    from PIL import Image
    canvas = Image.new("RGBA", (320, 360), (0, 0, 0, 255))
    hands = []
    for p in face.placements:
        kind = p.ref >> 24
        if kind in (SEC_IMAGE, SEC_ARRAY):
            canvas.alpha_composite(decode_frame(d, face.images[p.ref]), (p.x, p.y))
            continue
        w = face.widgets.get(p.ref)
        if w is None:
            continue
        val = _value(w.source, now, battery, heart, **values)
        if val is None:
            print(f"warning: no value for {w.source} ({w.source_raw})",
                  file=sys.stderr)
            continue
        if w.kind == KIND_HAND:
            hands.append((p, w, val))   # draw hands on top of everything
        elif w.kind == KIND_INDEX:
            if w.value_map:
                if val not in w.value_map:
                    print(f"warning: {w.source} value {val} not in its table",
                          file=sys.stderr)
                    continue
                val = w.value_map.index(val)
            canvas.alpha_composite(decode_frame(d, face.images[w.image_ref], val),
                                   (p.x, p.y))
        elif w.kind == KIND_ARC:
            _draw_arc(d, face, canvas, p, w, val)
        elif w.kind & KIND_NUMBER_MASK == KIND_NUMBER_BASE:
            _draw_number(d, face, canvas, p, w, val)
        else:
            print(f"warning: {ref_str(w.ref)} has unknown kind 0x{w.kind:02x}",
                  file=sys.stderr)
    for p, w, val in hands:
        _draw_hand(d, face, canvas, p, w, val, now)
    return canvas


def _draw_number(d, face, canvas, p, w, val):
    digits = face.images[w.image_ref]
    text = str(abs(val))
    if w.kind & NUM_PAD:
        text = text.zfill(w.digits)
    frames = [int(ch) for ch in text]
    if val < 0:
        if digits.count < 11:
            print(f"warning: {w.source} is negative but has no '-' frame",
                  file=sys.stderr)
        else:
            frames.insert(0, 10)
    suffix = face.images.get(w.suffix_ref)
    width = len(frames) * (digits.width + w.spacing) - w.spacing
    width += suffix.width + w.spacing if suffix else 0
    x = p.x
    if w.kind & NUM_CENTRE:
        x -= width // 2
    elif not w.kind & NUM_LEFT:
        x -= width            # right-aligned: ends at x
    for f in frames:
        canvas.alpha_composite(decode_frame(d, digits, f), (x, p.y))
        x += digits.width + w.spacing
    if suffix:
        canvas.alpha_composite(decode_frame(d, suffix), (x, p.y))


def _draw_arc(d, face, canvas, p, w, val):
    """Draw the unlit ring, then reveal the lit ring over value/max of the sweep."""
    from PIL import Image, ImageDraw
    if w.bg_ref in face.images:
        canvas.alpha_composite(decode_frame(d, face.images[w.bg_ref]), (p.x, p.y))
    lit = decode_frame(d, face.images[w.image_ref])
    angle = w.sweep_angle * min(val, w.max_value) / w.max_value
    mask = Image.new("L", lit.size, 0)
    r = max(lit.size)  # pie bigger than the image, centred on the ring centre
    start = w.start_angle - 90  # Pillow measures from 3 o'clock
    ImageDraw.Draw(mask).pieslice((w.pivot_x - r, w.pivot_y - r, w.pivot_x + r,
                                   w.pivot_y + r), start, start + angle, fill=255)
    a = lit.getchannel("A")
    from PIL import ImageChops
    lit.putalpha(ImageChops.multiply(a, mask))
    canvas.alpha_composite(lit, (p.x, p.y))


def _draw_hand(d, face, canvas, p, w, val, now):
    from PIL import Image
    # Smooth hands: hour includes minutes, minute includes seconds.
    frac = {"hour": now.minute / 60, "minute": now.second / 60}.get(w.source, 0)
    angle = w.start_angle + w.sweep_angle * (val + frac) / w.max_value
    hand = decode_frame(d, face.images[w.image_ref])
    cx, cy = p.x + w.pivot_x, p.y + w.pivot_y
    layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    layer.alpha_composite(hand, (p.x, p.y))
    canvas.alpha_composite(layer.rotate(-angle, Image.BICUBIC, center=(cx, cy)))


# ---------------------------------------------------------------- CLI

def _to_json(face):
    def conv(o):
        if isinstance(o, dict):
            return {ref_str(k) if isinstance(k, int) else k: conv(v)
                    for k, v in o.items()}
        if isinstance(o, list):
            return [conv(v) for v in o]
        if isinstance(o, tuple):
            return [conv(v) for v in o]
        return o
    j = conv(asdict(face))
    for p in j["placements"]:
        p["ref"] = ref_str(p["ref"])
    for w in j["widgets"].values():
        for k in ("ref", "image_ref", "suffix_ref", "bg_ref"):
            w[k] = ref_str(w[k])
    for im in list(j["images"].values()) + [j["preview"]]:
        im["ref"] = ref_str(im["ref"]) if im["ref"] >= 0 else "preview"
    return j


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("info"); p.add_argument("face")
    p = sub.add_parser("extract"); p.add_argument("face"); p.add_argument("outdir")
    p = sub.add_parser("render"); p.add_argument("face"); p.add_argument("out")
    p.add_argument("--time", default="08:16:00")
    p.add_argument("--date", default="2024-08-06")
    p.add_argument("--battery", type=int, default=80)
    p.add_argument("--heart", type=int, default=102)
    p.add_argument("--steps", type=int, default=8000)
    p.add_argument("--calories", type=int, default=600)
    p.add_argument("--temp", type=int, default=26)
    p.add_argument("--weather", type=int, default=1,
                   help="Xiaomi weather code (0 sunny, 1 partly cloudy, ...)")
    a = ap.parse_args(argv)

    d = open(a.face, "rb").read()
    face = parse(d)

    if a.cmd == "info":
        json.dump(_to_json(face), sys.stdout, indent=2)
        print()
    elif a.cmd == "extract":
        os.makedirs(a.outdir, exist_ok=True)
        decode_frame(d, face.preview).save(os.path.join(a.outdir, "preview.png"))
        for ref, img in face.images.items():
            for i in range(img.count):
                name = ref_str(ref) + (f"_{i}" if img.count > 1 else "") + ".png"
                decode_frame(d, img, i).save(os.path.join(a.outdir, name))
        with open(os.path.join(a.outdir, "layout.json"), "w") as f:
            json.dump(_to_json(face), f, indent=2)
        print(f"wrote {sum(i.count for i in face.images.values()) + 1} images "
              f"and layout.json to {a.outdir}")
    elif a.cmd == "render":
        now = dt.datetime.combine(dt.date.fromisoformat(a.date),
                                  dt.time.fromisoformat(a.time))
        render(d, face, now, a.battery, a.heart, steps=a.steps, calories=a.calories,
               temperature=a.temp, weather=a.weather).save(a.out)
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
