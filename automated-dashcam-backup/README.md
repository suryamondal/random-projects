# Automated dashcam backup

Backs up a 70mai A500S dashcam SD card to an HDD whenever the card is plugged
in, keeps the archive under a size limit, and verifies what it copied.

## Two processes: stage the card, then back up

The card is read once, at full speed, into a staging folder on the NVMe; the
slow work (pruning, writing to the SMR HDD) happens from there. The card can
come out as soon as the log says `[A] ... card can be removed` — about 10 min
for 50 GB, instead of waiting through a 40-minute prune first.

* **Stager (`--stage`, lines tagged `[A]` in the log).** Lists the card's clips
  that are not in the archive, not in `pruned.txt` and not already staged.
  Refuses (status "nospace") unless the NVMe has **1.5x** that much free.
  Otherwise copies them plus `GPSData*.txt` into
  `/media/surya/Surya_NVME_1/dashcam-staging/<YYYYMMDD-HHMMSS>-<card id>/`,
  checks sizes against the card, `ffprobe`s every clip (re-reading bad ones
  while the card is still in) and marks the batch complete in `.batch.json`.
  It holds `.stage.lock`, so only one stager ever runs. If the card is pulled
  mid-copy, the batch stays "copying" and the same card resumes it later
  (matched by FAT volume id).
  It also has **its own cron entry** (`--stage --cron`), outside the backup's
  lock. Without it, a card inserted while a long backup was pruning or copying
  waited for that whole run (83 min on 2026-10-27), since cron skips while
  the lock is held. Now it is staged within 5 minutes and can come out while
  the backup is still busy. That run is silent with no card, with a card that
  holds no recordings, and when its result repeats the last one for the same
  card (e.g. "nothing new" every 5 minutes for a card left in).
* **Backup (default).** Runs from cron every 5 minutes, card or no card, and
  launches the stager each time (a no-op if one is running). Then:
  1. A **complete batch** is moved to the HDD with the steps below, and deleted.
     Batches staged during the run (a second card) follow, one after another.
  2. If the stager is **still copying**, the backup prunes for that card
     straight away, then waits for it.
  3. If the stager **could not stage** (no NVMe space, failed with the card
     still in), it copies straight from the card, as before the split.
  4. A **card swapped in during the run** gets a stager launched for it, rather
     than the old slow copy straight from the card.
  5. A half-staged batch whose card has been gone 30 minutes is moved anyway,
     readable clips only; the rest are staged when the card returns.
  With no card and nothing staged it exits without touching the HDD.

**Why a crash can't prune twice.** The prune keeps no running total: every
run measures the HDD afresh and frees only what is still missing for the
clips that have not arrived yet (recomputed from the batches and the archive,
each clip counted once). Only the backup prunes, under one lock. A pruned
name is written to `pruned.txt` and fsync'd *before* the file is deleted, and
half-made `TL-*.part.MP4` files from a killed run are removed at start-up
(the original is only deleted after its timelapse is complete). So are rsync
temp files (`.NAME.XXXXXX`) from a copy cut off mid-file: left in place, a
half-copied clip counted towards the limit and made the next prune delete one
clip too many (found in a power-cut test, 2026-10-28).

## What the backup does, in order

1. **Checks the card is the dashcam's.** It looks for the camera's marker file
   `.used.file.DR2500` at the card root and refuses to run without it.
2. **Prunes, if needed.** If `70mai/` plus the incoming files would exceed
   `PRUNE_LIMIT_BYTES` (1.25 TB), the oldest recordings are converted to 1 fps
   timelapses (`TL-<name>.MP4`, about 10x smaller) and the originals deleted,
   oldest first, until it fits.
   * The limit is measured against the **whole** `70mai/` directory, Event/ and
     GPS/ included.
   * `Event/` clips are pruned over the **same time range** as `Normal/`:
     after every prune, any event clip no newer than the newest timelapsed
     normal clip is converted too, so a period is either all full resolution
     or all timelapse.
   * Existing `TL-` files are never deleted. They count against the limit,
     so the script warns if it is asked to free more than is deletable.
   * Pruned names go to `pruned.txt`, so a file still on the card is never
     copied back in.
3. **Copies the videos.** `rsync -au` of `Normal/ Event/ Parking/ Lapse/ Photo/`.
4. **Verifies every copied clip** with `ffprobe`. A clip that will not open is
   re-fetched from the card (up to 3 attempts) into a `.refetch` file and only
   renamed into place once it verifies. Clips that still fail are logged in
   `corrupt.txt`.
5. **Snapshots the GPS log.** `GPSData*.txt` is copied verbatim into `GPS/`,
   named by the timestamp of its first valid fix, so cards backed up in any
   order never overwrite each other.
6. **Draws a disk map** after any run that copied clips, by running
   `disk-map/disk-map.py` (see below). The idle 5-minute runs skip it, and a
   failed map never fails the backup.

## Usage

```bash
python3 backup-dashcam.py [source_mount] [dest_dir]
python3 backup-dashcam.py --stage [source_mount] [dest_dir]   # the stager on its own
python3 backup-dashcam.py --stage --cron                      # the stager's quiet cron run
python3 backup-dashcam.py --verify-all     # probe every clip already in the archive
```

Defaults are set at the top of the script:

| | |
|---|---|
| `DEFAULT_SRC` | `/media/surya/70MAI` |
| `DEFAULT_DEST` | `/media/surya/Surya_HDD_5/Jazz-Dashcam/70mai` |
| `PRUNE_LIMIT_BYTES` | `1_250_000_000_000` (1.25 TB) |
| `STAGING_ROOT` | `/media/surya/Surya_NVME_1/dashcam-staging` |
| `STAGE_SPACE_FACTOR` | `1.5` |

Needs `python3` (3.10+), `rsync` and `ffmpeg`/`ffprobe`.

## Running it automatically

Two cron entries fire every 5 minutes, card or no card (staged batches must
move on after the card is out). `flock -n` makes sure two backups never
overlap: a long prune holds the lock and later firings exit immediately. The
stager's entry is deliberately outside that lock (it has its own,
`.stage.lock`), so cards keep being staged while a backup is busy. Both
timestamp the log themselves, only on runs that have work.

```cron
*/5 * * * * flock -n /tmp/jazz-dashcam-backup.lock python3 -u "/media/surya/Surya_HDD_5/Jazz-Dashcam/scripts/backup-dashcam.py" >> "/media/surya/Surya_HDD_5/Jazz-Dashcam/scripts/backup.log" 2>&1
*/5 * * * * python3 -u "/media/surya/Surya_HDD_5/Jazz-Dashcam/scripts/backup-dashcam.py" --stage --cron >> "/media/surya/Surya_HDD_5/Jazz-Dashcam/scripts/backup.log" 2>&1
```

Run it by hand under the same lock, or the two copies could prune at once:
`setsid flock -n /tmp/jazz-dashcam-backup.lock python3 -u backup-dashcam.py >> backup.log`.

## Sizing the limit

On a 1.5 TB drive the usable space is about 1,400 GB: ext4 metadata takes
~25 GB and the default 5% root reserve another ~75 GB. The limit is 1.25 TB
(since 2026-10-22), which leaves ~150 GB free; 1.2, 1.275 and 1.35 TB were used
before. Runs at 1.2 TB copied 55-108 GB at a steady ~80 MB/s. The 1.275 TB
test failed on 2026-10-22: after ~35 GB of writing that night (prune plus
copy) the copy fell from ~86 MB/s to 7-20 MB/s with the drive 99% busy and the
card reader idle, at only ~1,210 GB of archive. So the slowdown depends on how
much is written in one go as well as on how full the drive is.

Keep the 5% reserve. The archive drive is a Seagate Expansion Portable, which
is SMR: as it nears full its writes collapse to a few MB/s (seen at 90% full,
2026-10-16). Cutting the reserve to 1% to raise the limit to 1.4 TB was tried
and reverted. After a rest the drive takes roughly 25 GB at full speed (~85
MB/s), then drops to 3-20 MB/s. (Earlier slow runs were partly the card
reader and USB ports, not the drive.) Its USB bridge does not pass TRIM, so the
drive never learns that pruned files were freed.

## Disk map

`disk-map/disk-map.py` draws where every file physically sits on the archive
drive, as a static SVG named `disk-map-YYYYMMDD-HHMM.svg` (scan time) in
`Jazz-Dashcam/disk-maps/` (created if missing; `-o` picks another folder), so
maps from different days can be compared:

```
python3 disk-map/disk-map.py [mount] [-o out-dir]
```

It reads file extents with the FIEMAP ioctl (read-only, no root, ~10 s) and
draws a 1920x1080 (16:9) dark page with two panels side by side: what is
stored where, and when it was recorded (taken from dashcam filenames). The date
panel uses one viridis band (dark = old, bright = new) split 50/50: 1 fps
timelapses take the dark half and raw clips the bright half, each stretched
over its own date range (from where that kind's oldest 1% of data ends), so
recent raw clips are not squeezed by the long timelapse span. Other files are
one neutral. Legend swatches are the mean colour of each date slice; compare
maps by the legend dates, not by colour. The notes give free-space gap
sizes, fragmentation (pieces per GB) and the per-5 GB copy speed of the latest
backup run, reconstructed from the copied clips' change times. Earlier runs
slowed when clips landed in pieces under ~20 MB (over ~50 pieces per GB). Run
it when no backup is copying, since it makes the drive seek.

## Fuel check

`fuel/fuel-check.py` checks the petrol fills in `fuel/fills.csv` (append a row
per fill: date, cost, price per litre, litres, odometer) against the driving:

```
python3 fuel/fuel-check.py [--refresh]
```

Driving comes from the dashcam GPS log (from 29 Jul) plus the phone's GPS
Logger tracks (the app's full database backup in the traffic-prediction repo,
from 29 Jun). The phone database has no vehicle tag: a track counts as the
Jazz when the traffic-prediction repo tagged it so, when it matches the dashcam
GPS (90% of fixes within 60 m), or when listed in `EXTRA_JAZZ`. The 8/16 Jul
airport runs are left out because the odometer only fits without them (they
were cabs). After 29 Jul only moving phone fixes just before or between
dashcam fixes are added, which covers the dashcam's cold-start minutes and
lifts GPS coverage from 97.9% to 99% of the odometer. The phone stops logging
while the car stands still, so its pauses (up to 10 min) count as idling.

It finds each fill in the log (the stop on that day that makes the GPS
distance between fills match the odometer), computes the power at the wheels
every second from speed, acceleration, air drag, rolling resistance and the
SRTM climb, and fits `litres = wheel energy / (efficiency x 30 MJ/L) + base
burn x engine hours` on the tank-to-tank fills (19 Sep onwards; km the logs
missed count at 9.7 km/L). It then prints each fill against the model, and
walks the tank level back from the first full fill (8 Sep) to 1 Jul, flagging
any level below empty. Elevation comes from `timelapse/tllib.py` (in
`Jazz-Dashcam/scripts/`, not in this repo); the cached GPS records and heights
sit in `Surya_NVME_1/tmp/claude/fuel/`. Pass `--refresh` after new GPS
snapshots.

Results (30 Oct 2026): wheel efficiency 0.31, base burn 0.94 L per engine-hour,
tank-to-tank fills within +-8% of the model (5% rms leave-one-out), 12.7 km/L
from 8 Sep to 29 Oct. Walking back, every fill from 16 Jul to 8 Sep was made
with 1-4 L left; 7 Aug and 24 Aug filled to only ~25-27 L, so 8 Sep (36.9 L)
paid back ~15 L. Only 1 Jul comes out under empty (-7 +- 2.3 L): 1-26 Jul
burned about 7 L more than the model explains (8 instead of 10 km/L).

## Things learned the hard way

* **A missing day shows up as GPS fixes with zero clips.** If the card sits
  out of the PC for days, nothing in the log says so: cron logs nothing when
  the card is absent. Cross-check the GPS log against the clip count per date.
* **The camera moves clips into `Event/`, it does not copy them.** Anything
  that reads footage must look in both `Normal/` and `Event/`.
* **`rsync` read errors are not card death.** Transient I/O errors on a couple
  of files cleared on the next run; rsync's own checksum discarded the bad
  copies rather than writing them.
* **A corrupt clip can make ffmpeg exit 0** while silently dropping frames,
  hence the `ffprobe` verification after every copy.
* **`TL-` files keep the source clip's mtime.** Use `ctime` to see when the
  prune actually wrote them.
* **The prune is sequential**, one ffmpeg at a time. x264's own threading is
  why a single encode shows ~200% CPU.
* **A `dd` stuck on a dying card ignores Ctrl-C and `kill -9`.** It sits in
  uninterruptible sleep; offline the device instead:
  `echo offline | sudo tee /sys/block/sdX/device/state`.
* **Don't use `pgrep -f`/`pkill -f backup-dashcam`** from a shell whose own
  command line contains that string: it matches itself.
