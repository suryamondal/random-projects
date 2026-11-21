#!/usr/bin/env python3
"""Backup 70mai dashcam videos + GPS data from the SD card to the HDD.

- Prune: alongside the copy, replaces the oldest recordings in the backup with
  1 fps timelapses so that existing + incoming files stay under
  PRUNE_LIMIT_BYTES. Event/ clips are pruned over the same time range as
  Normal/, so no full-resolution event survives from a period whose normal
  footage is already a timelapse. Pruned files are listed in pruned.txt
  and never re-copied from the card.
- Videos: rsync -au of Normal/Event/Parking/Lapse/Photo, skipping files
  that already exist in the backup.
- GPS: snapshots the card's GPSData*.txt files verbatim into GPS/, named
  by the timestamp of the first valid fix in the file. The same card's
  growing file replaces its own snapshot; different cards (different
  first fix) get separate snapshots, so backup order never matters.
  Identical content is skipped; diverging content on the same name is
  kept side by side instead of overwritten. (GPSData.txt in the backup
  root is the legacy merged master, no longer updated.)

Cron runs this every 5 minutes; with no card it exits without a word. With
a card in, the prune and the copy start together: the prune turns the
oldest clips into timelapses until the archive plus the card fits under the
limit, while the copy goes straight from the card to the HDD, into the free
space above the limit. The copy starts once the prune has measured the
archive, and only if the HDD has room for the whole card plus HDD_RESERVE
(else it waits for the prune). Keep the card in until the log says "Card can
be removed". (Until 2026-11-03 cards were first staged on the NVMe; that
stager is gone and `--stage` now does nothing.)

Pruning is safe to repeat: every run measures the HDD afresh and frees only
what is still missing, so a crash or power cut can never make it prune twice.
Half-copied files from a killed run (rsync temp files, part timelapses) are
removed at start-up so they don't count towards the limit.

Usage: python3 backup-dashcam.py [source_mount] [dest_dir]
       python3 backup-dashcam.py --verify-all   # probe every clip already backed up
"""

import datetime
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

# udisks mounts the card under /run/media/<user> since the 2026-11-04 OS
# upgrade (kernel 7.0); it used /media/<user> before. Try both.
SRC_CANDIDATES = ["/media/surya/70MAI", "/run/media/surya/70MAI"]
DEFAULT_SRC = SRC_CANDIDATES[0]
DEFAULT_DEST = "/media/surya/Surya_HDD_5/Jazz-Dashcam/70mai"
VIDEO_DIRS = ["Normal", "Event", "Parking", "Lapse", "Photo"]
# Storage cap for the whole backup directory, GPS/ and existing timelapses
# included (those are never pruned, but they count). Before copying, the
# oldest recordings are pruned until the incoming files fit.
PRUNE_LIMIT_BYTES = int(os.environ.get("DASHCAM_PRUNE_LIMIT",
                                       1_250_000_000_000))  # 1.25 TB
# Directories whose recordings are never pruned. Event/ used to be here; it is
# now pruned over the same time range as Normal/ (see prune_events_in_range).
PRUNE_PROTECTED: set[str] = set()
# Files deleted by pruning are recorded here (one filename per line) and
# excluded from future rsyncs, so a pruned file still present on the card
# is never copied back in.
PRUNED_LIST = "pruned.txt"
# Clips that would not open even after being fetched from the card again are
# logged here (timestamp + path, one per line) rather than silently kept.
CORRUPT_LIST = "corrupt.txt"
# After this many failed re-copies a clip is left alone. Without a cap, a clip
# that is bad on the card itself would be re-pulled (~200 MB) on every run.
MAX_RECOPY_ATTEMPTS = 3
# The 70mai camera writes this signature file to every card it records on.
# Requiring it means an automated/cron run only ever backs up a card that
# was actually used in the dashcam — never some other removable device
# that happens to be mounted at the source path.
CAMERA_MARKER = ".used.file.DR2500"

# The copy runs alongside the prune, using the HDD's free space above the limit.
# It starts only when the HDD has room for the whole card plus this reserve;
# otherwise it waits for the prune to free enough.
HDD_RESERVE = int(os.environ.get("DASHCAM_HDD_RESERVE", 10_000_000_000))  # 10 GB
LOG_FILE = Path(os.environ.get("DASHCAM_LOG",
                               Path(__file__).resolve().parent / "backup.log"))
# Tests point the source at a plain folder; this skips the mount-point check.
TEST_MODE = os.environ.get("DASHCAM_TEST") == "1"


def card_present(src: Path) -> bool:
    return (TEST_MODE and src.is_dir() or os.path.ismount(src)) \
        and (src / CAMERA_MARKER).exists()


def verify_source_device(src: Path) -> None:
    if not TEST_MODE and not os.path.ismount(src):
        sys.exit(f"ERROR: '{src}' is not a mount point — no card inserted?")
    if not (src / CAMERA_MARKER).exists():
        sys.exit(
            f"ERROR: '{src}' has no '{CAMERA_MARKER}' signature — not a "
            f"70mai dashcam card, refusing to back up an unknown device."
        )
    if not has_recordings(src):
        sys.exit(f"ERROR: '{src}' has no Normal/ or GPSData*.txt — nothing to back up.")


def has_recordings(src: Path) -> bool:
    """A 70mai-marked card can still hold no recordings (e.g. reused to carry
    other files); such a card is skipped, never copied from."""
    return (src / "Normal").is_dir() or bool(list(src.glob("GPSData*.txt")))


def recording_key(f: Path) -> str:
    """Chronological sort key: the YYYYMMDDHHMMSS timestamp embedded in
    70mai filenames (NO20260728-131217-...), falling back to mtime."""
    m = re.search(r"(\d{8})-(\d{6})", f.name)
    if m:
        return m.group(1) + m.group(2)
    return datetime.datetime.fromtimestamp(f.stat().st_mtime).strftime("%Y%m%d%H%M%S")



# Before a recording is pruned it is replaced, in place, by a 1-frame-per-second
# timelapse built from the clip's keyframes (the camera writes one per second).
# Original timestamps and the audio track are kept, so the timelapse still runs
# for the same 60 seconds and second N still shows second N.
TIMELAPSE_PREFIX = "TL-"
TIMELAPSE_CRF = "30"


def is_timelapse(f: Path) -> bool:
    return f.name.startswith(TIMELAPSE_PREFIX)


def make_timelapse(f: Path) -> Path | None:
    """Write TL-<name> beside f. Returns the new file, or None on failure."""
    if f.suffix.upper() != ".MP4":
        return None
    out = f.with_name(TIMELAPSE_PREFIX + f.name)
    if out.exists():
        return out
    tmp = f.with_name(TIMELAPSE_PREFIX + f.stem + ".part" + f.suffix)
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-skip_frame", "nokey",
           "-i", str(f), "-fps_mode", "passthrough", "-c:v", "libx264",
           "-crf", TIMELAPSE_CRF, "-preset", "veryfast", "-c:a", "copy",
           "-movflags", "+faststart", str(tmp)]
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=600)
        if tmp.stat().st_size < 10_000:
            raise RuntimeError("timelapse suspiciously small")
    except Exception:
        tmp.unlink(missing_ok=True)
        return None
    tmp.replace(out)
    return out


def prunable_backup_files(dest: Path) -> list[Path]:
    files = []
    for dirname in VIDEO_DIRS:
        if dirname in PRUNE_PROTECTED:
            continue
        d = dest / dirname
        if d.is_dir():
            files.extend(f for f in d.rglob("*") if f.is_file())
    return files


def total_backup_bytes(dest: Path) -> int:
    """Every byte under the backup root.

    The limit is measured against the whole 70mai directory -- GPS/ and the
    timelapses included -- even though those are never deleted to satisfy it.
    """
    if not dest.is_dir():
        return 0
    return sum(f.stat().st_size for f in dest.rglob("*") if f.is_file())


def incoming_bytes(src: Path, dest: Path, pruned: set[str]) -> int:
    """Size of card files the next copy would add, protected dirs included,
    because they count against the limit even though they cannot be pruned."""
    total = 0
    for dirname in VIDEO_DIRS:
        src_dir = src / dirname
        if not src_dir.is_dir():
            continue
        for f in src_dir.rglob("*"):
            if not f.is_file() or f.name.startswith(".") or f.name in pruned:
                continue
            dest_file = dest / f.relative_to(src)
            if not dest_file.exists():
                total += f.stat().st_size
    return total


def load_pruned(dest: Path) -> set[str]:
    pruned_file = dest / PRUNED_LIST
    return set(pruned_file.read_text().split()) if pruned_file.exists() else set()


def record_pruned(plog, name: str) -> None:
    """Write the name to pruned.txt and force it to disk BEFORE the file is
    deleted. A power cut in between then leaves a listed file that still
    exists (the next prune finishes the job) instead of a deleted file that
    is not listed (which could be copied back in from the card)."""
    plog.write(name + "\n")
    plog.flush()
    os.fsync(plog.fileno())


def prune_old_files(dest: Path, needed: int, limit: int = PRUNE_LIMIT_BYTES,
                    measured=None) -> None:
    """Replace the oldest recordings with timelapses until `needed` more bytes
    fit under the storage limit.

    Nothing is carried over between runs: usage is measured afresh every time,
    so a run that died half way is simply finished by the next one.
    `measured` (a threading.Event) is set once the archive has been measured,
    which is when a parallel copy may start adding files.
    """
    pruned_file = dest / PRUNED_LIST
    existing = prunable_backup_files(dest)
    used = total_backup_bytes(dest)
    if measured is not None:
        measured.set()
    deletable = sum(f.stat().st_size for f in existing if not is_timelapse(f))
    print(f"  backup uses {used / 1e9:.1f} GB, incoming {needed / 1e9:.1f} GB, "
          f"limit {limit / 1e9:.1f} GB")
    print(f"  deletable: {deletable / 1e9:.1f} GB "
          f"(GPS/ and existing timelapses count but cannot be freed)")
    excess = used + needed - limit
    if excess <= 0:
        print("  nothing to prune")
        prune_events_in_range(dest, pruned_file)
        return
    if excess > deletable:
        print(f"  !! need {excess / 1e9:.1f} GB but only {deletable / 1e9:.1f} GB "
              f"is deletable -- the limit will be exceeded")

    existing.sort(key=recording_key)
    freed = 0
    removed = 0
    with pruned_file.open("a") as plog:
        lapsed = 0
        kept = 0
        for f in existing:
            if freed >= excess:
                break
            if is_timelapse(f):          # never prune the timelapses themselves
                continue
            size = f.stat().st_size
            tl = make_timelapse(f)
            if tl is None and f.suffix.upper() == ".MP4":
                kept += 1                # encode failed - keep the original
                continue
            record_pruned(plog, f.name)
            f.unlink()
            freed += size - (tl.stat().st_size if tl else 0)
            removed += 1
            if tl is not None:
                lapsed += 1
    print(f"  pruned {removed} oldest files, freed {freed / 1e9:.1f} GB "
          f"({lapsed} replaced by 1 fps timelapses)")
    if kept:
        print(f"  !! {kept} files kept because the timelapse could not be made")
    prune_events_in_range(dest, pruned_file)


def prune_events_in_range(dest: Path, pruned_file: Path) -> None:
    """Timelapse every Event/ clip no newer than the newest pruned Normal/ clip.

    The main prune walks Normal/ and Event/ together in time order and stops
    as soon as enough is freed, so it can stop inside a stretch that still
    has full-resolution events. This sweep makes the two ranges match, and it
    also catches up the events kept from before Event/ was prunable. It runs
    on every backup and does nothing once the ranges already agree.
    """
    normal = dest / "Normal"
    lapsed_normal = [f for f in normal.rglob(TIMELAPSE_PREFIX + "*")
                     if f.is_file() and ".part." not in f.name] \
        if normal.is_dir() else []
    event = dest / "Event"
    if not lapsed_normal or not event.is_dir():
        return
    cutoff = max(recording_key(f) for f in lapsed_normal)
    todo = sorted((f for f in event.rglob("*") if f.is_file()
                   and not is_timelapse(f) and ".part." not in f.name
                   and recording_key(f) <= cutoff), key=recording_key)
    if not todo:
        return
    freed = lapsed = kept = 0
    with pruned_file.open("a") as plog:
        for f in todo:
            size = f.stat().st_size
            tl = make_timelapse(f)
            if tl is None and f.suffix.upper() == ".MP4":
                kept += 1
                continue
            record_pruned(plog, f.name)
            f.unlink()
            freed += size - (tl.stat().st_size if tl else 0)
            lapsed += tl is not None
    print(f"  events up to {cutoff[:8]}-{cutoff[8:]}: {lapsed} replaced by 1 fps "
          f"timelapses, freed {freed / 1e9:.1f} GB")
    if kept:
        print(f"  !! {kept} event files kept because the timelapse could not be made")


def clip_readable(path: Path) -> bool:
    """True if ffmpeg can actually open this file.

    rsync only compares size and mtime, so a bad read off the card is copied
    faithfully and then never re-copied, because the sizes still match. The
    file is the right length and plays in tolerant players; ffmpeg refuses it.
    One such file reached the archive this way
    (NO20260926-123211-000043F.MP4: 9 of 1800 entries in the third track's
    sample-size table were garbage). Only a decoder-level probe catches it.
    """
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "csv=p=0", str(path)], capture_output=True)
    return probe.returncode == 0 and probe.stdout.strip() not in (b"", b"N/A")


def recopy(src_file: Path, dest_file: Path) -> bool:
    """Fetch a bad copy again from the card. True if the new copy verifies.

    The old copy is only removed once the fresh one is in place, so a failure
    here never turns a bad file into a missing one.
    """
    if not src_file.exists():
        return False
    fresh = dest_file.with_suffix(dest_file.suffix + ".refetch")
    try:
        result = subprocess.run(
            ["rsync", "-a", "--modify-window=2", str(src_file), str(fresh)])
        if result.returncode != 0 or not clip_readable(fresh):
            fresh.unlink(missing_ok=True)
            return False
        fresh.replace(dest_file)
        return True
    except OSError:
        fresh.unlink(missing_ok=True)
        return False


def quarantine_count(quarantine: Path, rel: str) -> int:
    """How many times this clip has already failed a re-copy."""
    if not quarantine.exists():
        return 0
    return sum(1 for line in quarantine.read_text(errors="replace").splitlines()
               if line.partition("\t")[2].strip() == rel)


def verify_copied(src_dir: Path, dest_dir: Path, names: list[str],
                  quarantine: Path) -> list[str]:
    """Probe every clip just copied; re-fetch any that will not open.

    This runs while the card is still mounted, which is the only moment a bad
    copy can be repaired from its source. It also runs after a copy that
    failed part way (card pulled, reader dropped): a bad copy whose card is
    gone is deleted, so the next run copies it again rather than keeping it.
    """
    unresolved = []
    checked = repaired = 0
    for rel in names:
        dest_file = dest_dir / rel
        if dest_file.suffix.upper() != ".MP4" or not dest_file.exists():
            continue
        checked += 1
        if clip_readable(dest_file):
            continue
        try:
            on_card = (src_dir / rel).is_file()
        except OSError:
            on_card = False
        if not on_card:
            dest_file.unlink()
            unresolved.append(rel)
            print(f"  !! {rel} did not verify and the card is gone — removed; "
                  f"the next run copies it again")
            continue
        tried = quarantine_count(quarantine, rel)
        if tried >= MAX_RECOPY_ATTEMPTS:
            # Give up rather than re-pull 200 MB on every 5-minute cron run.
            unresolved.append(rel)
            print(f"  !! {rel} unreadable, {tried} re-copies already failed "
                  f"— leaving it alone")
            continue
        print(f"  !! {rel} did not verify — re-copying from the card")
        if recopy(src_dir / rel, dest_file):
            repaired += 1
            print(f"     re-copied and verified: {rel}")
        else:
            unresolved.append(rel)
            print(f"     STILL BAD after re-copy: {rel}")
            with open(quarantine, "a") as fh:
                fh.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M}\t{rel}\n")
    if checked:
        note = f", {repaired} repaired" if repaired else ""
        print(f"  verified {checked} new clip(s){note}")
    return unresolved


# Clips copied in this run, across all video folders; a disk map is drawn only
# when this is non-zero, so the idle 5-minute runs leave nothing behind.
copied_clips = 0

# Disk-map generator (sibling folder); writes disk-map-YYYYMMDD-HHMM.svg into
# Jazz-Dashcam/disk-maps/ after every run that copied clips.
DISK_MAP = Path(__file__).resolve().parent / "disk-map" / "disk-map.py"


def draw_disk_map() -> None:
    """Snapshot where the data sits on the HDD. Never fails the backup."""
    if TEST_MODE or not DISK_MAP.exists():
        return
    print("== Drawing disk map")
    try:
        r = subprocess.run([sys.executable, str(DISK_MAP)], capture_output=True,
                           text=True, timeout=600)
        out = (r.stdout.strip().splitlines() or ["(no output)"])[-1]
        print(f"  {out}" if r.returncode == 0 else
              f"  disk map failed (exit {r.returncode}): {r.stderr.strip()[-300:]}")
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"  disk map failed: {e}")


def backup_videos(src: Path, dest: Path) -> list[str]:
    global copied_clips
    failed = []
    pruned_file = dest / PRUNED_LIST
    for dirname in VIDEO_DIRS:
        src_dir = src / dirname
        if not src_dir.is_dir():
            continue
        print(f"-- {dirname}/")
        # -a: archive, -u: skip files that already exist in the backup
        # (unless the card's copy is newer). --modify-window=2 absorbs the
        # FAT filesystem's 2-second mtime granularity so unchanged files
        # aren't re-copied. rsync copies via a temp file and renames on
        # success, so an interrupted run never leaves a partial .MP4 behind.
        cmd = ["rsync", "-au", "--modify-window=2", "--info=name1,stats1"]
        # rsync temp files (.NAME.XXXXXX) left by a killed run or another
        # copier must never reach the archive; the camera writes no dotfiles
        cmd += ["--exclude", ".*"]
        if pruned_file.exists() and dirname not in PRUNE_PROTECTED:
            cmd += ["--exclude-from", str(pruned_file)]
        if TEST_MODE and "DASHCAM_TEST_HDD_BWLIMIT" in os.environ:   # slow "HDD" for tests
            cmd += [f"--bwlimit={os.environ['DASHCAM_TEST_HDD_BWLIMIT']}"]
        cmd += [f"{src_dir}/", f"{dest / dirname}/"]
        # Stream rsync's output rather than capturing it: a first-time backup
        # runs for hours and the cron log has to show progress as it happens.
        # --info=name1 names each transferred file, so collect those on the way
        # past and probe them below, while the card is still mounted.
        names = []
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in proc.stdout:
            sys.stdout.write(line)
            stripped = line.strip()
            if stripped.upper().endswith(".MP4"):
                names.append(stripped)
        proc.stdout.close()
        copied_clips += len(names)
        if proc.wait() != 0:
            failed.append(f"{dirname}/ — not everything was copied (rsync exit code {proc.returncode})")
        # verify even after a failed copy: the clips that did arrive are kept
        for rel in verify_copied(src_dir, dest / dirname, names,
                                 dest / CORRUPT_LIST):
            failed.append(f"{dirname}/{rel} — copied, but would not open (details above; repeats go to {CORRUPT_LIST})")
    return failed


def verify_archive(dest: Path) -> list[str]:
    """Probe every clip already in the backup. For --verify-all."""
    bad = []
    for dirname in VIDEO_DIRS:
        d = dest / dirname
        if not d.is_dir():
            continue
        clips = sorted(p for p in d.rglob("*") if p.suffix.upper() == ".MP4")
        print(f"-- {dirname}/ ({len(clips)} clips)")
        for i, clip in enumerate(clips, 1):
            if not clip_readable(clip):
                rel = clip.relative_to(dest)
                bad.append(str(rel))
                print(f"  !! unreadable: {rel}")
            if i % 500 == 0:
                print(f"  ... {i}/{len(clips)}")
    return bad


def gps_timestamp(line: str) -> int:
    """Unix timestamp of a GPS record, 0 if invalid/no-fix/header."""
    try:
        return int(line.split(",", 1)[0])
    except ValueError:
        return 0


def first_fix_timestamp(data: bytes) -> int:
    """Timestamp of the first valid fix in a GPS file, 0 if none."""
    for line in data.decode(errors="replace").splitlines():
        ts = gps_timestamp(line)
        if ts > 0:
            return ts
    return 0


def update_gps(src: Path, gps_dir: Path) -> None:
    gps_dir.mkdir(parents=True, exist_ok=True)
    for gps_file in sorted(src.glob("GPSData*.txt")):
        data = gps_file.read_bytes()
        ts = first_fix_timestamp(data)
        if ts == 0:
            print(f"  {gps_file.name}: no valid fix yet, skipped")
            continue
        stamp = datetime.datetime.fromtimestamp(ts).strftime("%Y%m%d-%H%M%S")
        target = gps_dir / f"GPSData-{stamp}.txt"

        # Same card re-inserted: its file only ever grows, so the new copy
        # starts with the old snapshot's bytes and replaces it. Anything
        # else on the same name (e.g. the camera wrapped its log) is kept
        # as a separate file rather than overwritten.
        if target.exists():
            old = target.read_bytes()
            if old == data:
                print(f"  {gps_file.name}: unchanged ({target.name})")
                continue
            if not data.startswith(old):
                n = 1
                while (alt := gps_dir / f"GPSData-{stamp}.{n}.txt").exists() \
                        and alt.read_bytes() != data:
                    n += 1
                target = alt
                if target.exists():
                    print(f"  {gps_file.name}: unchanged ({target.name})")
                    continue

        tmp = target.with_suffix(".tmp")
        tmp.write_bytes(data)
        tmp.replace(target)
        print(f"  {gps_file.name}: saved as {target.name} "
              f"({len(data.splitlines()) - 1} records)")


def gps_pending(src: Path, gps_dir: Path) -> bool:
    """True if any GPS file on the card is not yet saved byte for byte."""
    saved: dict[int, list[Path]] = {}
    if gps_dir.is_dir():
        for f in gps_dir.glob("GPSData-*.txt"):
            saved.setdefault(f.stat().st_size, []).append(f)
    for g in src.glob("GPSData*.txt"):
        data = g.read_bytes()
        if first_fix_timestamp(data) == 0:
            continue
        if not any(f.read_bytes() == data for f in saved.get(len(data), [])):
            return True
    return False


# ----------------------------------------------------------------- backup ---

announced = False


def announce() -> None:
    """Timestamp the log, once per run, only when the run has work to do."""
    global announced
    if not announced:
        print(f"{datetime.datetime.now().astimezone():%A %d %B %Y %I:%M:%S %p %Z}")
        announced = True


# rsync writes each file as ".NAME.XXXXXX" and renames it when complete
RSYNC_TEMP = re.compile(r"^\..+\.[A-Za-z0-9]{6}$")


def clean_stale_parts(dest: Path) -> None:
    """Half-made timelapses, re-fetches and rsync temp files left by a run
    that died (power cut mid-copy).

    Only the backup creates these and only one backup runs at a time, so any
    found at start-up are leftovers. The originals are untouched by then.
    Left in place, a half-copied clip would count towards the size limit and
    make the next prune delete more than it needs to."""
    stale = [f for d in VIDEO_DIRS if (dest / d).is_dir()
             for f in (dest / d).rglob("*")
             if f.is_file() and (".part." in f.name and is_timelapse(f)
                                 or f.name.endswith(".refetch")
                                 or RSYNC_TEMP.match(f.name))]
    if stale:
        announce()
        for f in stale:
            f.unlink()
        print(f"== Removed {len(stale)} leftover part file(s) from an interrupted run")


class ThreadTagged:
    """Keep the prune's and the copy's log lines whole while both run.

    Each thread's output is buffered up to its newline and written as one
    line; lines from the prune thread are tagged so they stand out among
    the copy's file names."""

    def __init__(self, stream):
        self.stream, self.lock = stream, threading.Lock()
        self.tags: dict[int, str] = {}
        self.parts: dict[int, str] = {}

    def write(self, s: str) -> int:
        me = threading.get_ident()
        buf = self.parts.get(me, "") + s
        *lines, self.parts[me] = buf.split("\n")
        if lines:
            tag = self.tags.get(me, "")
            with self.lock:
                self.stream.write("".join(tag + line + "\n" for line in lines))
                self.stream.flush()
        return len(s)

    def flush(self) -> None:
        with self.lock:
            self.stream.flush()


def backup_card(src: Path, dest: Path) -> list[str]:
    """Prune and copy at the same time, straight from the card to the HDD.

    The prune frees space under the limit while the copy uses the HDD's free
    space above it, so the archive can sit above the limit for the length of
    one run. The copy starts as soon as the prune has measured the archive
    (so new clips are not counted twice) and the HDD has room for the whole
    card plus HDD_RESERVE; otherwise it waits for the prune to free enough.
    The card has to stay in until the log says "card can be removed".
    """
    need = incoming_bytes(src, dest, load_pruned(dest))
    if need == 0 and not gps_pending(src, dest / "GPS"):
        return []                         # card already backed up: stay quiet
    announce()
    print(f"== Card: {need / 1e9:.1f} GB new")
    if need == 0:
        print(f"== Snapshotting GPS data into {dest / 'GPS'}/")
        update_gps(src, dest / "GPS")
        print("== Nothing new to copy — card can be removed")
        return []

    out = sys.stdout = ThreadTagged(sys.stdout)
    measured = threading.Event()
    errors: list[str] = []

    def prune() -> None:
        out.tags[threading.get_ident()] = "[prune] "
        try:
            print(f"== Pruning old backups to fit {PRUNE_LIMIT_BYTES / 1e12:.3f} TB limit")
            prune_old_files(dest, need, measured=measured)
            print("== Prune finished")
        except Exception as e:            # never leave the copy waiting
            errors.append(f"prune failed: {e!r}")
            print(f"!! prune failed: {e!r}")
        finally:
            measured.set()

    pruner = threading.Thread(target=prune, name="prune")
    pruner.start()
    measured.wait()

    free = shutil.disk_usage(dest).free
    if free < need + HDD_RESERVE and pruner.is_alive():
        print(f"== HDD has {free / 1e9:.1f} GB free, card needs {need / 1e9:.1f} GB "
              f"+ {HDD_RESERVE / 1e9:.0f} GB reserve — copy waits for the prune")
        while pruner.is_alive() and shutil.disk_usage(dest).free < need + HDD_RESERVE:
            time.sleep(10)

    print(f"== Backing up videos: {src} -> {dest} "
          f"(HDD {shutil.disk_usage(dest).free / 1e9:.1f} GB free)")
    t0 = time.time()
    failed = backup_videos(src, dest)
    took = max(time.time() - t0, 1)
    print(f"== Copy finished in {took / 60:.1f} min")
    print(f"== Snapshotting GPS data into {dest / 'GPS'}/")
    update_gps(src, dest / "GPS")
    if any("rsync exit" in f for f in failed):
        print("!! Copy incomplete — leave the card in (or put it back); the next run copies the rest")
    elif pruner.is_alive():
        print("== Card can be removed — waiting for the prune to finish")
    else:
        print("== Card can be removed")
    pruner.join()
    return failed + errors


def run_backup(src: Path, dest: Path) -> list[str]:
    if not card_present(src):
        return []                         # idle: leave the HDD alone
    if not has_recordings(src):
        return []                         # marker-only card: nothing to do
    clean_stale_parts(dest)
    return backup_card(src, dest)


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a for a in sys.argv[1:] if a.startswith("--")}
    if args:
        src = Path(args[0])
    else:   # the first mount point that holds the camera's card
        src = next((Path(c) for c in SRC_CANDIDATES
                    if (Path(c) / CAMERA_MARKER).exists()), Path(DEFAULT_SRC))
    dest = Path(args[1] if len(args) > 1 else DEFAULT_DEST)

    if "--verify-all" in flags:
        print(f"== Verifying every clip in {dest}")
        bad = verify_archive(dest)
        if bad:
            print(f"\n{len(bad)} unreadable clip(s):")
            for b in bad:
                print(f"  {b}")
            sys.exit(1)
        print("All clips readable.")
        return

    if "--stage" in flags:
        return                            # the NVMe stager is gone; old cron lines do nothing

    dest.mkdir(parents=True, exist_ok=True)
    failed = run_backup(src, dest)
    if copied_clips:
        draw_disk_map()
    if failed:
        print("Backup finished WITH ERRORS:")
        for f in failed:
            print(f"  {f}")
        sys.exit(1)
    if announced:
        print("Backup complete.")


if __name__ == "__main__":
    main()
