# Redmi Watch 2 Lite custom watch face

Tools for taking apart (and eventually building) watch faces for the Redmi
Watch 2 Lite.

- `FORMAT.md`: the reverse-engineered `.bin` format.
- `tools/xwf.py`: parser, image extractor and renderer (Python 3 + Pillow).
- `design/`: mockup of the planned face (`mockup.png`, drawn by `mockup.py`).
- `samples/maya-65130015.bin`: a stock Xiaomi face ("Maya"), pulled from the
  Mi Fitness cache on the phone. It is Xiaomi's artwork and is kept here only
  as a format reference.

## Usage

```sh
python3 tools/xwf.py info    samples/maya-65130015.bin            # structure as JSON
python3 tools/xwf.py extract samples/maya-65130015.bin out/       # every image as PNG + layout.json
python3 tools/xwf.py render  samples/maya-65130015.bin face.png \
        --time 10:09:30 --date 2024-08-06 --battery 55 --heart 72  # compose the face
```

## Getting more samples

With USB debugging on, download a face in Mi Fitness, then:

```sh
adb pull /sdcard/Android/data/com.xiaomi.wearable/files/WatchFace
```

## Planned face

`design/mockup.png`: the built-in "Utility" layout (time, date, weather,
calories, heart rate), with the steps card replaced by sunrise/sunset times
(left half; right half free for now) and the workout button replaced by a
battery ring.

```sh
sh design/fetch_fonts.sh        # MiSans, the font Utility uses
python3 design/mockup.py        # writes design/mockup.png
```

Open question: whether the watch firmware exposes sunrise/sunset as a data
source at all (see FORMAT.md).
