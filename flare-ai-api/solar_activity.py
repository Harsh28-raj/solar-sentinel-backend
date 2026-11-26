"""Where on the Sun is activity happening right now?

Combines:
- NOAA SWPC active regions (solar_regions.json): position, size, magnetic class,
  flares counted per region and NOAA's official C/M/X flare probabilities.
- NOAA GOES X-ray flare list (last 7 days): class and timing of each flare.
- NASA SDO HMI white-light image (latest_1024_HMIIC.jpg), on which sunspots are visible.

Positions are rotated to the image's timestamp so markers sit on the sunspots in the
picture. Empirically (checked 2026-11-26 against HMI), NOAA's region positions for
observed_date D line up with SDO imagery at about D+1 00:00 UTC, so that is used as
the epoch; the Sun rotates ~13.2 deg/day as seen from Earth.
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

import cache

REGIONS_URL = "https://services.swpc.noaa.gov/json/solar_regions.json"
FLARES_URL = "https://services.swpc.noaa.gov/json/goes/primary/xray-flares-7-day.json"
HMI_IMAGE_URL = "https://sdo.gsfc.nasa.gov/assets/img/latest/latest_1024_HMIIC.jpg"

# Solar disk in the 1024 px HMI quick-look image (measured from the image itself)
DISK_CENTER = (0.4995, 0.4995)
DISK_RADIUS = 0.4702
ROTATION_DEG_PER_DAY = 13.2


def _parse_location(loc: str):
    """'S07W62' -> (lat -7, lon +62) with west positive (right on the disk as seen from Earth)."""
    lat = int(loc[1:3]) * (1 if loc[0] == "N" else -1)
    lon = int(loc[4:6]) * (1 if loc[3] == "W" else -1)
    return lat, lon


def _disk_xy(lat_deg: float, lon_deg: float):
    """Orthographic projection onto the image (0..1), north up, west right (B0 tilt ignored)."""
    la, lo = math.radians(lat_deg), math.radians(lon_deg)
    x = DISK_CENTER[0] + DISK_RADIUS * math.cos(la) * math.sin(lo)
    y = DISK_CENTER[1] - DISK_RADIUS * math.sin(la)
    return round(x, 4), round(y, 4)


async def _get_json(client: httpx.AsyncClient, url: str, key: str, ttl: int):
    hit = cache.get(key)
    if hit is not None:
        return hit
    res = await client.get(url, timeout=15.0)
    res.raise_for_status()
    data = res.json()
    cache.set(key, data, ttl)
    return data


async def _image_time(client: httpx.AsyncClient) -> datetime:
    hit = cache.get("hmi_image_time")
    if hit:
        return datetime.fromisoformat(hit)
    try:
        head = await client.head(HMI_IMAGE_URL, timeout=8.0)
        t = parsedate_to_datetime(head.headers["last-modified"]).astimezone(timezone.utc)
    except Exception:  # noqa: BLE001 - fall back to "now" if NASA doesn't answer
        t = datetime.now(timezone.utc)
    cache.set("hmi_image_time", t.isoformat(), 10 * 60)
    return t


def _flare_class_value(cls: str | None) -> float:
    if not cls:
        return 0.0
    scale = {"A": 1e-8, "B": 1e-7, "C": 1e-6, "M": 1e-5, "X": 1e-4}.get(cls[0].upper(), 0)
    try:
        return scale * float(cls[1:])
    except ValueError:
        return scale


async def solar_activity() -> dict:
    async with httpx.AsyncClient() as client:
        regions_raw = await _get_json(client, REGIONS_URL, "noaa_regions", 30 * 60)
        try:
            flares_raw = await _get_json(client, FLARES_URL, "noaa_flares7d", 10 * 60)
        except httpx.HTTPError:
            flares_raw = []
        image_time = await _image_time(client)

    now = datetime.now(timezone.utc)
    latest = max(r["observed_date"] for r in regions_raw)
    epoch = datetime.fromisoformat(latest).replace(tzinfo=timezone.utc) + timedelta(days=1)

    regions = []
    for r in (r for r in regions_raw if r["observed_date"] == latest):
        if not r.get("location"):
            continue
        lat, lon = _parse_location(r["location"])
        lon_image = lon + ROTATION_DEG_PER_DAY * (image_time - epoch).total_seconds() / 86400
        lon_now = lon + ROTATION_DEG_PER_DAY * (now - epoch).total_seconds() / 86400
        x, y = _disk_xy(lat, lon_image)
        regions.append({
            "region": r["region"],
            "location_reported": r["location"],
            "lat": lat,
            "lon_image": round(lon_image, 1),
            "lon_now": round(lon_now, 1),
            "on_disk_in_image": abs(lon_image) < 90,
            "on_disk_now": abs(lon_now) < 90,
            "image_x": x,
            "image_y": y,
            "area_millionths": r.get("area"),
            "spot_class": r.get("spot_class"),
            "mag_class": r.get("mag_class"),
            "number_spots": r.get("number_spots"),
            "flares_today": {"C": r.get("c_xray_events") or 0, "M": r.get("m_xray_events") or 0, "X": r.get("x_xray_events") or 0},
            "probability": {"C": r.get("c_flare_probability") or 0, "M": r.get("m_flare_probability") or 0, "X": r.get("x_flare_probability") or 0},
            "first_seen": r.get("first_date"),
        })
    regions.sort(key=lambda g: (g["probability"]["X"], g["probability"]["M"], g["probability"]["C"], g["area_millionths"] or 0), reverse=True)

    flares = [
        {"class": f.get("max_class"), "peak_time": f.get("max_time"), "begin_time": f.get("begin_time"), "end_time": f.get("end_time")}
        for f in flares_raw
        if f.get("max_class")
    ]
    flares.sort(key=lambda f: f["peak_time"] or "", reverse=True)
    strongest = max(flares, key=lambda f: _flare_class_value(f["class"]), default=None)

    return {
        "image": {
            "url": HMI_IMAGE_URL,
            "source": "NASA SDO/HMI white-light (sunspots)",
            "time": image_time.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "disk_center": DISK_CENTER,
            "disk_radius": DISK_RADIUS,
        },
        "regions_observed_date": latest,
        "regions": regions,
        "flares_24h": [f for f in flares if f["peak_time"] and datetime.fromisoformat(f["peak_time"].replace("Z", "+00:00")) > now - timedelta(hours=24)],
        "strongest_flare_7d": strongest,
        "notes": (
            "Region positions from NOAA SWPC, rotated to the image time at 13.2 deg/day. "
            "NOAA's flare list gives class and time but not location; flares are attributed "
            "to regions only through NOAA's per-region daily counts."
        ),
    }
