#!/usr/bin/env python3
"""Parser for Xiaomi watch-face binaries (Redmi Watch 2 Lite, magic 5A A5 34 12).

Format reverse-engineered from a face cached by Mi Fitness; see ../FORMAT.md.

Usage:
    xwf.py info    FACE.bin            # print the parsed structure as JSON
    xwf.py extract FACE.bin OUTDIR     # dump every image as PNG + layout.json
    xwf.py render  FACE.bin OUT.png [--time 08:16:00] [--date 2024-08-06]
                                       [--battery 80] [--heart 102]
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

# Widget data sources: (category, field) -> name. Inferred from the sample.
SOURCES = {
    (0x11, 0x08): "hour",
    (0x11, 0x10): "minute",
    (0x11, 0x18): "second",
    (0x12, 0x18): "day",
    (0x12, 0x20): "weekday",
    (0x22, 0x08): "heart_rate",
    (0x41, 0x08): "battery",
}

# Widget kinds (byte 3 of a widget record). Inferred; see FORMAT.md.
KIND_NUMBER = 0x12         # number, no padding
KIND_NUMBER_PADDED = 0x15  # number, zero-padded to `digits`
KIND_LIST = 0x11           # pick frame[value] from an image array
KIND_HAND = 0x30           # rotating image (analog hand)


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
    # clock hands only
    max_value: int = 0
    pivot_x: int = 0
    pivot_y: int = 0
    start_angle: float = 0.0   # degrees
    sweep_angle: float = 0.0   # degrees covered over max_value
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
    if size >= 20 and kind != KIND_HAND:
        w.suffix_ref = struct.unpack_from("<I", d, off + 16)[0]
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

def _value(src, now, battery, heart):
    return {
        "hour": now.hour, "minute": now.minute, "second": now.second,
        "day": now.day,
        "weekday": (now.weekday() + 1) % 7,  # face arrays start at Sunday
        "battery": battery, "heart_rate": heart,
    }.get(src)


def render(d, face, now, battery=80, heart=102):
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
        val = _value(w.source, now, battery, heart)
        if val is None:
            print(f"warning: no value for {w.source} ({w.source_raw})",
                  file=sys.stderr)
            continue
        if w.kind == KIND_HAND:
            hands.append((p, w, val))   # draw hands on top of everything
        elif w.kind == KIND_LIST:
            canvas.alpha_composite(decode_frame(d, face.images[w.image_ref], val),
                                   (p.x, p.y))
        else:
            _draw_number(d, face, canvas, p, w, val)
    for p, w, val in hands:
        _draw_hand(d, face, canvas, p, w, val, now)
    return canvas


def _draw_number(d, face, canvas, p, w, val):
    digits = face.images[w.image_ref]
    text = str(val)
    if w.kind == KIND_NUMBER_PADDED:
        text = text.zfill(w.digits)
    x = p.x
    for ch in text:
        canvas.alpha_composite(decode_frame(d, digits, int(ch)), (x, p.y))
        x += digits.width
    if w.suffix_ref in face.images:
        canvas.alpha_composite(decode_frame(d, face.images[w.suffix_ref]), (x, p.y))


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
        for k in ("ref", "image_ref", "suffix_ref"):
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
        render(d, face, now, a.battery, a.heart).save(a.out)
        print(f"wrote {a.out}")


if __name__ == "__main__":
    main()
