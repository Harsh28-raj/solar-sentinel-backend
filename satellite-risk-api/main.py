import os
import time
import threading
import requests
from fastapi import FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

import cache
from datetime import datetime, timezone

# Custom Modules
from fetcher import fetch_nasa_solar_data
from processor import parse_tle_text, make_satrec_entry, orbit_class, process_satellite_risk

app = FastAPI(title="HelioStar Professional Engine")

# CORS Setup
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
# The full fleet is ~370 kB of JSON; gzip cuts it to roughly a fifth
app.add_middleware(GZipMiddleware, minimum_size=1000)
HELIO_CACHE_SECONDS = 30  # positions move, so keep this short

CELESTRAK_URL = "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=tle"
SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "tle_snapshot.txt")
# CelesTrak asks clients not to download the same group more than once every 2 hours
TLE_REFRESH_SECONDS = 2 * 3600
SPACE_WEATHER_REFRESH_SECONDS = 60
MAX_SATELLITES = 1000

# Well-known satellites always kept in the list (matched by name prefix in the TLE file)
PRIORITY_PREFIXES = [
    "ISS (ZARYA)", "HST", "CSS (TIANHE)", "GOES", "INSAT", "GSAT", "IRNSS", "NVS",
    "CARTOSAT", "RISAT", "OCEANSAT", "RESOURCESAT", "EOS-", "NOAA", "METOP", "NAVSTAR",
]
# Orbit mix for the rest of the list, so GEO/MEO aren't drowned out by Starlink
ORBIT_QUOTAS = {"GEO": 200, "MEO": 100, "HEO": 50}

# fetched_at = last CelesTrak attempt (success or not); loaded_at = when the current list was loaded
tle_cache = {"sats": [], "fetched_at": 0.0, "loaded_at": 0.0, "source": None, "error": None}
celestrak_lock = threading.Lock()
space_weather_cache = {"data": None, "fetched_at": 0.0}
master_satellites_list = []
last_report = {"time": None, "at": 0.0, "flux_live": False}

def evenly_spaced(items, count):
    if count >= len(items):
        return list(items)
    step = len(items) / count
    return [items[int(i * step)] for i in range(count)]

def select_satellites(entries):
    """Pick up to MAX_SATELLITES real satellites: priority names first, then an even
    sample of each orbit class. Deterministic, so search results stay stable."""
    priority = [e for e in entries if e["name"].startswith(tuple(PRIORITY_PREFIXES))][:150]
    taken = {e["norad_id"] for e in priority}

    buckets = {"LEO": [], "MEO": [], "GEO": [], "HEO": []}
    for e in entries:
        if e["norad_id"] not in taken:
            buckets[orbit_class(e["satrec"])].append(e)

    remaining = MAX_SATELLITES - len(priority)
    chosen = []
    for orbit, quota in ORBIT_QUOTAS.items():
        chosen += evenly_spaced(buckets[orbit], min(quota, remaining - len(chosen)))
    chosen += evenly_spaced(buckets["LEO"], remaining - len(chosen))
    return priority + chosen

def set_satellites(raw, source, error):
    entries = []
    for name, line1, line2 in raw:
        try:
            entries.append(make_satrec_entry(name, line1, line2))
        except Exception:
            continue
    tle_cache.update(sats=select_satellites(entries), loaded_at=time.time(), source=source, error=error)
    print(f"Loaded {len(tle_cache['sats'])} satellites from {source}")

def load_snapshot():
    """Bundled TLE file: instant, so the API can serve right after startup."""
    try:
        with open(SNAPSHOT_PATH, encoding="utf-8") as f:
            set_satellites(parse_tle_text(f.read()), "snapshot", "Live CelesTrak data not loaded yet; using bundled snapshot")
    except OSError:
        tle_cache.update(error="No snapshot file and no CelesTrak data yet")

def refresh_from_celestrak():
    """Runs in a background thread. CelesTrak can be very slow, so it must never block requests."""
    if not celestrak_lock.acquire(blocking=False):
        return  # a refresh is already running
    try:
        r = requests.get(CELESTRAK_URL, timeout=(10, 60))
        # 403 here usually means "already downloaded in the last 2 h" (e.g. after a restart)
        r.raise_for_status()
        raw = parse_tle_text(r.text)
        if len(raw) < 100:
            raise ValueError(f"only {len(raw)} TLEs in CelesTrak response")
        set_satellites(raw, "celestrak", None)
    except Exception as e:
        if tle_cache["source"] != "celestrak":
            tle_cache["error"] = f"CelesTrak unavailable ({e}); using bundled snapshot"
        print(f"CelesTrak refresh failed: {e}")
    finally:
        tle_cache["fetched_at"] = time.time()
        celestrak_lock.release()

def get_tles():
    if not tle_cache["sats"]:
        load_snapshot()
    # Retry no sooner than every 2 h even after a failure: CelesTrak may block IPs that keep asking
    if time.time() - tle_cache["fetched_at"] > TLE_REFRESH_SECONDS and not celestrak_lock.locked():
        tle_cache["fetched_at"] = time.time()
        threading.Thread(target=refresh_from_celestrak, daemon=True).start()
    return tle_cache["sats"]

def get_space_weather():
    if space_weather_cache["data"] is None or time.time() - space_weather_cache["fetched_at"] > SPACE_WEATHER_REFRESH_SECONDS:
        space_weather_cache.update(data=fetch_nasa_solar_data(), fetched_at=time.time())
    return space_weather_cache["data"]

def generate_full_report():
    global master_satellites_list
    solar_data = get_space_weather()
    now = datetime.now(timezone.utc)

    temp = []
    for sat in get_tles():
        sat_data = process_satellite_risk(sat, solar_data, now)
        if sat_data is not None:
            temp.append(sat_data)

    master_satellites_list = temp
    last_report["time"] = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    last_report["at"] = time.time()
    last_report["flux_live"] = solar_data["metadata"].get("live", False)
    return solar_data

@app.on_event("startup")
async def startup_event():
    generate_full_report()
    print(f"Engine Ready: {len(master_satellites_list)} Satellites Loaded")

@app.get("/api/helio-risk")
def get_risk_dashboard(response: Response):
    """Up to 4 Red, 3 Yellow, 3 Green for the dashboard, topped up with the highest-risk rest"""
    response.headers["Cache-Control"] = f"public, max-age={HELIO_CACHE_SECONDS}"
    cached = cache.get("helio_risk")
    if cached is not None:
        return cached

    solar_data = generate_full_report()

    by_risk = sorted(master_satellites_list, key=lambda s: s['risk_score'], reverse=True)
    high_risk = [s for s in by_risk if s['risk_score'] > 75]
    med_risk = [s for s in by_risk if 45 < s['risk_score'] <= 75]
    low_risk = [s for s in by_risk if s['risk_score'] <= 45]

    curated = high_risk[:4] + med_risk[:3] + low_risk[:3]
    if len(curated) < 10:
        picked = {s['norad_id'] for s in curated}
        curated += [s for s in by_risk if s['norad_id'] not in picked][:10 - len(curated)]
        curated.sort(key=lambda s: s['risk_score'], reverse=True)

    result = {
        "metadata": {**solar_data["metadata"], "tle_source": tle_cache["source"]},
        "curated_top_10": curated,
        "all_satellites": master_satellites_list
    }
    cache.set("helio_risk", result, HELIO_CACHE_SECONDS)
    return result

@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
def root():
    return {"service": "satellite-risk-api", "status": "running", "docs": "/docs", "health": "/health"}


@app.get("/health")
def health_check():
    """Per-source freshness for the frontend status bar"""
    tle_time = datetime.fromtimestamp(tle_cache["loaded_at"], timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") \
        if tle_cache["source"] == "celestrak" else None
    return {
        "status": "healthy",
        "cache": cache.backend(),
        "service": "satellite-risk-api",
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": [
            {
                "id": "xray_flux",
                "name": "NOAA GOES X-ray",
                "refresh_seconds": SPACE_WEATHER_REFRESH_SECONDS,
                "last_updated": last_report["time"] if last_report["flux_live"] else None,
                "ok": last_report["flux_live"],
                "error": None if last_report["flux_live"] else "Using fallback flux value",
            },
            {
                "id": "celestrak_tle",
                "name": "CelesTrak satellite orbits",
                "refresh_seconds": TLE_REFRESH_SECONDS,
                "last_updated": tle_time,
                "ok": tle_cache["source"] == "celestrak",
                "error": tle_cache["error"],
            },
        ],
    }

@app.get("/api/search")
def search_satellite(name: str):
    # Satellites move, so don't search positions from an old report
    if not master_satellites_list or time.time() - last_report["at"] > HELIO_CACHE_SECONDS:
        generate_full_report()
    query = name.upper().strip()
    results = [s for s in master_satellites_list if query in s['name'].upper()]
    return results[:15]

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
