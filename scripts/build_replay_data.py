"""Build the Storm Replay datasets from archived measurements.

Downloads (and caches) public archives, then writes one hourly JSON series per
event to magstorm-api/replay_data/<event>.json.

Sources
- NASA OMNI2 hourly (SPDF): solar wind speed, IMF Bz (GSM), Kp, Dst, >10 MeV protons
  https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/
- NOAA NCEI GOES legacy averages (CSV, 5-min): X-ray long band for 1989 (GOES-7) and 2003 (GOES-12)
  https://www.ncei.noaa.gov/data/goes-space-environment-monitor/access/avg/
- NOAA NCEI GOES-16 L2 science (netCDF): X-ray long band (xrsb, 1-min) and SGPS protons (5-min) for 2024
  https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l2/data/

Missing measurements stay null; nothing is interpolated or invented.
For 2024, OMNI2 has no proton data, so >=10 MeV flux is integrated from the
GOES-16 SGPS differential channels (documented in the output).

Usage:
    pip install -r scripts/requirements-dev.txt
    python scripts/build_replay_data.py
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import urllib.request
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "scripts" / ".replay_cache"
OUT = ROOT / "magstorm-api" / "replay_data"

OMNI = "https://spdf.gsfc.nasa.gov/pub/data/omni/low_res_omni/omni2_{year}.dat"
LEGACY = "https://www.ncei.noaa.gov/data/goes-space-environment-monitor/access/avg/{y}/{m:02d}/{sat}/csv/{file}"
G16 = "https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l2/data"

EVENTS = {
    "quebec-1989": {
        "start": dt.datetime(1989, 3, 12), "hours": 96,
        "xray_legacy": ("goes07", "g07_xrs_1m_19890301_19890331.csv"),
    },
    "halloween-2003": {
        "start": dt.datetime(2003, 10, 28), "hours": 96,
        "xray_legacy": ("goes12", "g12_xrs_1m_20031001_20031031.csv"),
    },
    "gannon-2024": {
        "start": dt.datetime(2024, 5, 10), "hours": 72,
        "goes16_days": ["20240510", "20240511", "20240512"],
    },
}

J2000 = dt.datetime(2000, 1, 1, 12)


def fetch(url: str, name: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / name
    if not path.exists():
        print(f"  downloading {url}")
        req = urllib.request.Request(url, headers={"User-Agent": "solar-sentinel-replay-builder"})
        with urllib.request.urlopen(req, timeout=300) as resp:
            path.write_bytes(resp.read())
    return path


def kp_from_code(code: int):
    if code >= 99:
        return None
    whole, rem = divmod(code, 10)  # 33 = 3+, 37 = 4-, 40 = 4
    return round(whole + {0: 0.0, 3: 1 / 3, 7: 2 / 3}.get(rem, 0.0), 2)


def flare_class(flux):
    if flux is None or flux <= 0:
        return None
    for letter, base in (("X", 1e-4), ("M", 1e-5), ("C", 1e-6), ("B", 1e-7), ("A", 1e-8)):
        if flux >= base:
            return f"{letter}{flux / base:.1f}"
    return "A0.0"


def read_omni(start: dt.datetime, hours: int) -> dict:
    path = fetch(OMNI.format(year=start.year), f"omni2_{start.year}.dat")
    end = start + dt.timedelta(hours=hours)
    rows = {}
    for line in path.read_text().splitlines():
        w = line.split()
        t = dt.datetime(int(w[0]), 1, 1) + dt.timedelta(days=int(w[1]) - 1, hours=int(w[2]))
        if not (start <= t < end):
            continue
        speed, bz, dst, p10 = float(w[24]), float(w[16]), int(w[40]), float(w[45])
        rows[t] = {
            "speed_km_s": None if speed >= 9999 else speed,
            "bz_nT": None if bz >= 999.9 else bz,
            "kp": kp_from_code(int(w[38])),
            "dst_nT": None if dst >= 99999 else dst,
            "proton_10mev_pfu": None if p10 >= 99999 else p10,
        }
    return rows


def hourly_max(samples):
    by_hour = defaultdict(list)
    for t, v in samples:
        if v is not None and v > 0 and not math.isnan(v):
            by_hour[t.replace(minute=0, second=0, microsecond=0)].append(v)
    return {h: max(vs) for h, vs in by_hour.items()}


def read_legacy_xray(start: dt.datetime, sat: str, file: str) -> dict:
    url = LEGACY.format(y=start.year, m=start.month, sat=sat, file=file)
    lines = fetch(url, file).read_text().splitlines()
    begin = next(i for i, l in enumerate(lines) if l.startswith("data:")) + 1
    samples = []
    for row in csv.DictReader(lines[begin:]):
        try:
            t = dt.datetime.strptime(row["time_tag"][:19], "%Y-%m-%d %H:%M:%S")
            v = float(row["xl"])  # long band 0.1-0.8 nm
        except (KeyError, ValueError):
            continue
        samples.append((t, v if v > 0 else None))
    return hourly_max(samples)


def read_goes16(days):
    import h5py  # dev-only dependency
    import numpy as np

    xray, protons = [], []
    for day in days:
        y, m = day[:4], day[4:6]
        xf = fetch(f"{G16}/xrsf-l2-avg1m_science/{y}/{m}/sci_xrsf-l2-avg1m_g16_d{day}_v2-2-2.nc", f"x_{day}.nc")
        pf = fetch(f"{G16}/sgps-l2-avg5m/{y}/{m}/sci_sgps-l2-avg5m_g16_d{day}_v3-0-2.nc", f"p_{day}.nc")
        with h5py.File(xf, "r") as h:
            for sec, v in zip(h["time"][:], h["xrsb_flux"][:]):
                xray.append((J2000 + dt.timedelta(seconds=float(sec)), float(v)))
        with h5py.File(pf, "r") as h:
            lo = h["DiffProtonLowerEnergy"][0] / 1000.0  # keV -> MeV
            hi = h["DiffProtonUpperEnergy"][0] / 1000.0
            diff = np.nanmean(h["AvgDiffProtonFlux"][:], axis=1) * 1000.0  # per keV -> per MeV, mean of both sensors
            integral500 = np.nanmean(h["AvgIntProtonFlux"][:], axis=1)
            for sec, d, i500 in zip(h["time"][:], diff, integral500):
                protons.append((J2000 + dt.timedelta(seconds=float(sec)), integral_above_10mev(lo, hi, d, i500)))
    return hourly_max(xray), hourly_max(protons)


def integral_above_10mev(lo, hi, flux, above500):
    """>=10 MeV integral flux (pfu) from differential channels; gaps between channels use the
    geometric mean of the neighbouring channels."""
    total = 0.0
    for k in range(len(lo)):
        f = flux[k]
        if not math.isfinite(f) or f < 0:
            continue
        a, b = max(lo[k], 10.0), hi[k]
        if b > a:
            total += f * (b - a)
        if k + 1 < len(lo) and lo[k + 1] > hi[k] and hi[k] >= 10.0 and math.isfinite(flux[k + 1]) and flux[k + 1] > 0 and f > 0:
            total += math.sqrt(f * flux[k + 1]) * (lo[k + 1] - hi[k])
    if math.isfinite(above500) and above500 > 0:
        total += above500
    return total


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for event_id, cfg in EVENTS.items():
        print(event_id)
        start, hours = cfg["start"], cfg["hours"]
        omni = read_omni(start, hours)
        proton_source = "NASA OMNI2 (GOES >10 MeV)"
        if "xray_legacy" in cfg:
            xray = read_legacy_xray(start, *cfg["xray_legacy"])
            xray_source = f"NOAA NCEI GOES-{cfg['xray_legacy'][0][-2:].lstrip('0')} XRS long band (1-min, hourly max)"
            protons = {}
        else:
            xray, protons = read_goes16(cfg["goes16_days"])
            xray_source = "NOAA NCEI GOES-16 XRS-B (1-min, hourly max)"
            proton_source = "NOAA NCEI GOES-16 SGPS, integrated above 10 MeV (hourly max)"

        frames = []
        for h in range(hours):
            t = start + dt.timedelta(hours=h)
            o = omni.get(t, {})
            xr = xray.get(t)
            p10 = protons.get(t) if protons else o.get("proton_10mev_pfu")
            frames.append({
                "t": t.strftime("%Y-%m-%dT%H:00:00Z"),
                "kp": o.get("kp"),
                "speed_km_s": o.get("speed_km_s"),
                "bz_nT": o.get("bz_nT"),
                "dst_nT": o.get("dst_nT"),
                "xray_flux_w_m2": float(f"{float(xr):.3e}") if xr else None,
                "flare_class": flare_class(float(xr) if xr else None),
                "proton_10mev_pfu": round(float(p10), 2) if p10 is not None else None,
            })

        out = {
            "event_id": event_id,
            "cadence": "hourly",
            "sources": {
                "solar_wind_bz_kp_dst": "NASA OMNI2 hourly (SPDF)",
                "xray": xray_source,
                "protons": proton_source,
            },
            "notes": "Null means no measurement in the archive for that hour. Values are not interpolated.",
            "frames": frames,
        }
        path = OUT / f"{event_id}.json"
        path.write_text(json.dumps(out, separators=(",", ":")))
        peak = lambda k, f=max: f((x[k] for x in frames if x[k] is not None), default=None)
        print(f"  {len(frames)} frames | Kp max {peak('kp')} | Dst min {peak('dst_nT', min)} | "
              f"X-ray max {flare_class(peak('xray_flux_w_m2'))} | protons max {peak('proton_10mev_pfu')} pfu -> {path.name}")


if __name__ == "__main__":
    main()
