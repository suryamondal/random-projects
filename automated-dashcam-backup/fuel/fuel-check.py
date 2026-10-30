#!/usr/bin/env python3
"""Check the Jazz's petrol fills against what the car should have burned.

Usage:  python3 fuel-check.py [--refresh]

Inputs
  fills.csv        one row per fill: date,cost,ppl,litre,odo (append new fills)
  70mai/GPS/       camera GPS snapshots (speed every 1-2 s, from 29 Jul 2026)
  SRTM tiles       elevation via timelapse/tllib.route_profile (cached on NVMe)

What it does
  1. Locates each fill in the GPS log. Fills only carry a date, so for each
     fill day it picks the stop (engine off, or >= 60 s stationary) that makes
     the GPS distance between consecutive fills best match the odometer
     (dynamic programming over all fill days at once).
  2. Works out tractive power per GPS record: acceleration, rolling, air drag
     (air density from altitude) and climbing; only positive power counts,
     braking/coasting is fuel cut.
  3. Fits  litres = wheel energy / (efficiency x LHV) + base burn x engine hours
     on the tank-to-tank fills (FIT_FROM onwards) and prints each fill against
     the model, plus a leave-one-out check.
  4. Walks the tank level backwards from the first full fill (FULL_FILL) to the
     first fill in fills.csv, using the model for GPS-covered km and CITY_KMPL
     for km without GPS. A level below 0 or above TANK_L means the fills and
     the driving do not agree.

Results of the first run (30 Oct 2026): efficiency 0.314, base burn 1.04 L/h,
leave-one-out error 5% rms; 8 Sep -> 29 Oct averages 12.7 km/L.

Cached intermediates (GPS records, per-day elevation) live in WORK; pass
--refresh after new GPS snapshots arrive.
"""
import collections
import csv
import pickle
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "timelapse"))
import tllib as T  # noqa: E402

WORK = Path("/media/surya/Surya_NVME_1/tmp/claude/fuel")
FILLS = HERE / "fills.csv"

# Honda Jazz 1.2 i-VTEC, loaded
MASS = 1250.0        # kg, kerb ~1100 + driver and things
CDA = 0.70           # m^2, Cd ~0.31 x frontal ~2.25
CRR = 0.011
ROT = 1.05           # rotating-mass factor on acceleration
G = 9.81
LHV = 30.0e6         # J/L, E20 petrol (plain petrol is ~32.2e6)

TANK_L = 40.0
FIT_FROM = "2026-09-19"   # first fill whose previous fill (8 Sep) was full
FULL_FILL = "2026-09-08"
CITY_KMPL = 9.7           # for km with no GPS (GPS-era city stretches: 9.5-10.6)
STOP_S = 60               # a stop worth considering as a fill
MAX_STEP = 10             # s; a longer gap in the log means the engine was off


def load_records(refresh=False):
    """[(epoch, lat, lon, m/s)] for every valid camera fix, de-duplicated."""
    cache = WORK / "recs.pkl"
    if cache.exists() and not refresh:
        return pickle.load(open(cache, "rb"))
    rows = {}
    for p in sorted((T.ARCHIVE / "GPS").glob("GPSData-*.txt")):
        for line in open(p, errors="ignore"):
            f = line.strip().split(",")
            if len(f) < 9 or f[1] != "A" or not f[0].isdigit():
                continue
            e = int(f[0]) + T.GPS_EPOCH_OFFSET
            if e > 1.7e9:                        # drop 1970 rows before a fix
                rows[e] = (e, float(f[2]), float(f[3]), int(f[5]) / 100.0)
    recs = [rows[k] for k in sorted(rows)]
    pickle.dump(recs, open(cache, "wb"))
    return recs


def load_heights(recs, refresh=False):
    """Height (m) per record from SRTM, one route_profile per day."""
    cache = WORK / "heights.pkl"
    if cache.exists() and not refresh:
        h = pickle.load(open(cache, "rb"))
        if len(h) == len(recs):
            return h
    byday = collections.defaultdict(list)
    for i, r in enumerate(recs):
        byday[T.ist(r[0]).strftime("%Y-%m-%d")].append(i)
    h = np.zeros(len(recs))
    for d, idx in sorted(byday.items()):
        rr = [(recs[i][0], recs[i][1], recs[i][2], recs[i][3] * 3.6) for i in idx]
        if len(rr) < 2:
            continue
        prof = T.route_profile(rr, step=10, smooth=60)
        grid = np.arange(len(prof["elev"])) * prof["step"]
        h[idx] = np.interp(prof["rec_dist"], grid, prof["elev"])
        print(f"  elevation {d}: {h[idx].min():.0f}-{h[idx].max():.0f} m", file=sys.stderr)
    pickle.dump(h, open(cache, "wb"))
    return h


class Drive:
    """Per-record arrays: time, speed, height, step length, positive power."""

    def __init__(self, recs, h):
        self.t = np.array([r[0] for r in recs], float)
        v = np.array([r[3] for r in recs])
        dt = np.diff(self.t, prepend=self.t[0])
        self.run = dt <= MAX_STEP
        self.dt = np.where(self.run, dt, 0)
        self.v = np.convolve(v, np.ones(3) / 3, mode="same")
        self.h = h
        a = np.clip(np.gradient(self.v, self.t), -4, 3)
        dhdt = np.clip(np.gradient(h, self.t), -3, 3)
        rho = 1.225 * np.exp(-h / 8500)
        moving = self.v > 0.3
        force = MASS * ROT * a + MASS * G * CRR * moving + 0.5 * rho * CDA * self.v ** 2
        power = force * self.v + MASS * G * dhdt * moving
        self.ppos = np.maximum(power, 0)
        self.dist = np.cumsum(self.v * self.dt)
        self.day = np.array([T.ist(x).strftime("%Y-%m-%d") for x in self.t])

    def stats(self, t0, t1):
        s = (self.t > t0) & (self.t <= t1)
        dt = self.dt[s]
        on = dt.sum() / 3600
        idle = dt[self.v[s] < 0.5].sum() / 3600
        km = (self.v[s] * dt).sum() / 1000
        return {"E": (self.ppos[s] * dt).sum(), "on": on, "idle": idle, "km": km,
                "vmov": km / max(on - idle, 1e-9),
                "fast": dt[self.v[s] > 70 / 3.6].sum() / 3600}

    def stops(self):
        """{day: [record index]} where a fill could have happened."""
        out = collections.defaultdict(list)
        t, v = self.t, self.v
        i = 0
        while i < len(t):
            if i and t[i] - t[i - 1] > STOP_S:
                out[self.day[i]].append(i)
            if v[i] < 0.3:
                j = i
                while j + 1 < len(t) and v[j + 1] < 0.3 and t[j + 1] - t[j] <= MAX_STEP:
                    j += 1
                if t[j] - t[i] >= STOP_S:
                    out[self.day[i]].append(j)
                i = j + 1
            else:
                i += 1
        for d in set(self.day):
            idx = np.flatnonzero(self.day == d)
            out[d] += [idx[0], idx[-1]]
        return out


def locate_fills(drive, fills):
    """Pick one stop per fill day (DP); returns ({date: epoch}, gps km per odo km)."""
    stops = drive.stops()
    use = [f for f in fills if f["date"] in stops]
    k = 0.98
    for _ in range(5):
        cand = [stops[f["date"]] for f in use]
        cost = np.zeros(len(cand[0]))
        back = []
        for n in range(1, len(use)):
            want = (use[n]["odo"] - use[n - 1]["odo"]) * 1000 * k
            prev = drive.dist[cand[n - 1]]
            r = ((drive.dist[cand[n]][:, None] - prev[None, :] - want) / 1000) ** 2 + cost[None, :]
            back.append(r.argmin(axis=1))
            cost = r.min(axis=1)
        sel = [int(cost.argmin())]
        for b in reversed(back):
            sel.append(int(b[sel[-1]]))
        sel.reverse()
        pick = [cand[n][s] for n, s in enumerate(sel)]
        gps = drive.dist[pick[-1]] - drive.dist[pick[0]]
        k = gps / 1000 / (use[-1]["odo"] - use[0]["odo"])
    return {f["date"]: drive.t[i] for f, i in zip(use, pick)}, k


def main():
    refresh = "--refresh" in sys.argv
    WORK.mkdir(parents=True, exist_ok=True)
    fills = [dict(r, litre=float(r["litre"]), odo=int(r["odo"]))
             for r in csv.DictReader(open(FILLS))]
    recs = load_records(refresh)
    drive = Drive(recs, load_heights(recs, refresh))
    at, k = locate_fills(drive, fills)
    gps_end = drive.t[-1]
    print(f"GPS {T.ist(drive.t[0]):%d %b %Y} -> {T.ist(gps_end):%d %b %Y %H:%M}; "
          f"GPS km per odometer km {k:.3f}\n")

    rows = []
    for p, f in zip(fills, fills[1:]):
        if p["date"] not in at:
            continue
        t1 = at.get(f["date"], gps_end)
        r = drive.stats(at[p["date"]], t1)
        r.update(date=f["date"], L=f["litre"], odo=f["odo"] - p["odo"],
                 open=f["date"] not in at)
        r["nogps"] = max(r["odo"] - r["km"] / k, 0) if r["open"] else 0.0
        rows.append(r)

    fit = [r for r in rows if r["date"] >= FIT_FROM and not r["open"]]
    A = np.array([[r["E"] / LHV, r["on"]] for r in fit])
    y = np.array([r["L"] for r in fit])
    (c, b), *_ = np.linalg.lstsq(A, y, rcond=None)
    print(f"Fit on {len(fit)} tank-to-tank fills: wheel efficiency {1 / c:.3f}, "
          f"base burn {b:.2f} L per engine-hour")

    def model(r):
        return c * r["E"] / LHV + b * r["on"] + r["nogps"] / CITY_KMPL

    print(f"\n{'fill':10} {'odo km':>6} {'litres':>6} {'km/L':>5} {'model L':>7} {'diff':>5} "
          f"{'eng h':>5} {'idle h':>6} {'mov km/h':>8} {'>70 h':>5} {'Wh/km':>5}")
    for r in rows:
        m = model(r)
        note = "  (not tank-to-tank)" if r["date"] < FIT_FROM else ""
        if r["open"]:
            note += f"  (GPS ends early; {r['nogps']:.0f} km at {CITY_KMPL} km/L)"
        print(f"{r['date']:10} {r['odo']:6d} {r['L']:6.2f} {r['odo'] / r['L']:5.2f} {m:7.2f} "
              f"{(r['L'] - m) / m * 100:+4.0f}% {r['on']:5.2f} {r['idle']:6.2f} {r['vmov']:8.1f} "
              f"{r['fast']:5.2f} {r['E'] / 3.6e3 / max(r['km'], 1e-9):5.0f}{note}")

    errs = []
    for i in range(len(fit)):
        m = [j for j in range(len(fit)) if j != i]
        coef, *_ = np.linalg.lstsq(A[m], y[m], rcond=None)
        errs.append((y[i] - A[i] @ coef) / (A[i] @ coef))
    print("\nLeave-one-out error: " + " ".join(f"{e * 100:+.0f}%" for e in errs)
          + f"  (rms {np.sqrt(np.mean(np.square(errs))) * 100:.1f}%)")

    # Tank level, walking back from the first full fill.
    early = [f for f in fills if f["date"] <= FULL_FILL]
    level, sigma = TANK_L, 0.0
    print(f"\nTank level walking back from the full fill on {FULL_FILL} ({TANK_L:.0f} L tank):")
    print(f"{'fill':10} {'km':>4} {'GPS km':>6} {'model L':>7} {'before':>6} {'filled':>6} {'after':>6} {'+-':>4}")
    for p, f in reversed(list(zip(early, early[1:]))):
        odo = f["odo"] - p["odo"]
        if p["date"] in at:
            r = drive.stats(at[p["date"]], at[f["date"]])
        else:
            t1 = at.get(f["date"], drive.t[0] - 1)
            r = drive.stats(drive.t[0] - 1, t1) if t1 >= drive.t[0] else drive.stats(0, 0)
        used = c * r["E"] / LHV + b * r["on"] + max(odo - r["km"] / k, 0) / CITY_KMPL
        sigma = float(np.hypot(sigma, 0.05 * used))
        before = level - f["litre"]
        flag = "  <- below empty" if before < 0 else ""
        print(f"{f['date']:10} {odo:4d} {r['km']:6.1f} {used:7.2f} {before:6.1f} {f['litre']:6.2f} "
              f"{level:6.1f} {sigma:4.1f}{flag}")
        level = before + used
    first = early[0]
    before = level - first["litre"]
    print(f"{first['date']:10} {'':4} {'':6} {'':7} {before:6.1f} {first['litre']:6.2f} {level:6.1f} "
          f"{sigma:4.1f}{'  <- below empty' if before < 0 else ''}")

    tank = [f for f in fills if f["date"] > FULL_FILL]
    if tank:
        full = next(f for f in fills if f["date"] == FULL_FILL)
        km = tank[-1]["odo"] - full["odo"]
        litres = sum(f["litre"] for f in tank)
        print(f"\n{FULL_FILL} -> {tank[-1]['date']}: {km} km on {litres:.1f} L = {km / litres:.2f} km/L")


if __name__ == "__main__":
    main()
