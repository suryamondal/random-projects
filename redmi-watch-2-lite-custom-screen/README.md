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

## Installing a modified face (tested)

Works with the official Mi Fitness app (3.60.0i), by reusing a store face's slot:

1. In Mi Fitness, **remove** the store face (e.g. Arc Of Black, 65130085) from
   the watch. This also deletes its cached file.
2. Put the modified file where the app keeps that face, under the original
   file name (the original's MD5):

   ```sh
   adb push my.bin /data/local/tmp/my.bin
   adb shell 'cat /data/local/tmp/my.bin > /sdcard/Android/data/com.xiaomi.wearable/files/WatchFace/<device id>/65130085/deb4b7860d400c2449e94be4a4f83b6a; rm /data/local/tmp/my.bin'
   ```

   (`adb exec-in` truncates at 64 KB, so don't use it.)
3. Install that face from the store again. The app keeps the existing file,
   uploads it (~70 s) and reports success.

Re-applying a face that is already on the watch does not upload anything.
Only tested with a file of the original size so far.

## Sunrise/sunset test

The watch's data-source list (see FORMAT.md) has no sunrise/sunset. A live
test confirmed it: Arc Of Black with four number widgets switched to the
newer watches' sunrise source (`90:31`, four ways of adding the rise/set
variant) installed fine, and all four showed 0.
