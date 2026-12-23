import asyncio
from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel
from typing import List, Optional
import httpx
from datetime import datetime, timezone

from rules import (
    NOAA_AURORA_URL,
    NOAA_KP_URL,
    NOAA_MAG_FIELD_URL,
    NOAA_SOLAR_WIND_URL,
    NOAA_XRAY_URL,
    briefing_level,
    build_template_briefing,
    compute_impact,
    flare_class_from_flux,
    geomagnetic_scale,
    parse_kp,
    radio_blackout_scale,
    summarize_aurora,
    utc_now_iso,
)

app = FastAPI(
    title="SolarSentinel - MagStorm Shield Backend",
    description="Stage 5.3: 14-Node Advanced Grid Heatmap & Multi-Route Aviation Infrastructure Pipeline",
    version="5.3.0"
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)

# Browser/CDN caching per endpoint (seconds). Live values refresh every 60 s upstream.
CACHE_SECONDS = {
    "/api/v1/infrastructure/impact": 15,
    "/api/v1/aurora": 120,
    "/api/v1/briefing": 120,
    "/api/v1/replay": 86400,  # archived data never changes
}


@app.middleware("http")
async def cache_headers(request, call_next):
    response = await call_next(request)
    if request.method == "GET" and response.status_code == 200 and "cache-control" not in response.headers:
        for prefix, seconds in CACHE_SECONDS.items():
            if request.url.path.startswith(prefix):
                response.headers["Cache-Control"] = f"public, max-age={seconds}"
                break
    return response

class TelemetrySchema(BaseModel):
    speed: str
    kp_index: float

class StormMetadataSchema(BaseModel):
    storm_class: str
    severity_color: str
    eta_seconds: int
    formatted_eta: str

class HeatmapTriggerSchema(BaseModel):
    lat: float
    lng: float
    region: str
    alert_level: str
    value: float

class AviationAlertSchema(BaseModel):
    route_id: str
    status: str
    action: str

class MagStormShieldResponse(BaseModel):
    timestamp: str
    pipeline_status: str
    simulation_active: bool
    live_telemetry: TelemetrySchema
    storm_metadata: StormMetadataSchema
    grid_heatmap_triggers: List[HeatmapTriggerSchema]
    automated_actions: List[str]
    aviation_alerts: List[AviationAlertSchema]

# ==========================================
# STAGE 5 CORE: Global RAM Cache Protection
# ==========================================
cached_space_weather_state = {
    "solar_wind_speed": 450.0,
    "kp_index": 2.5,
    "bz_gsm": None,
    "pipeline_status": "USING_CACHE_FALLBACK",  # defaults above, until the first NOAA fetch
    "last_successful_fetch": None
}

# Set once the first fetch attempt has finished. Render's free plan sleeps idle services,
# so the request that wakes one up arrives before any live value has been loaded.
FIRST_FETCH_WAIT_SECONDS = 15
first_weather_fetch = asyncio.Event()
first_aurora_fetch = asyncio.Event()


async def wait_for_first_fetch(*events):
    try:
        await asyncio.wait_for(asyncio.gather(*(e.wait() for e in events)), FIRST_FETCH_WAIT_SECONDS)
    except asyncio.TimeoutError:
        pass  # NOAA is slow or down: answer with the flagged fallback values


# Per-source freshness, reported by /health for the frontend status bar
source_status = {
    key: {"name": name, "refresh_seconds": refresh, "last_updated": None, "ok": False, "error": None}
    for key, name, refresh in [
        ("solar_wind", "NOAA solar wind", 60),
        ("kp_index", "NOAA Kp index", 60),
        ("aurora", "NOAA aurora forecast", 300),
    ]
}

def mark_source(key, ok, error=None):
    status = source_status[key]
    status["ok"] = ok
    status["error"] = error
    if ok:
        status["last_updated"] = utc_now_iso()


async def fetch_solar_wind(client):
    try:
        speed_response = await client.get(NOAA_SOLAR_WIND_URL)
        speed_response.raise_for_status()
        speed = float(speed_response.json()[0]["proton_speed"])
        if speed <= 0:
            raise ValueError(f"invalid solar wind speed {speed}")
        cached_space_weather_state["solar_wind_speed"] = round(speed, 2)

        mag_response = await client.get(NOAA_MAG_FIELD_URL)
        mag_response.raise_for_status()
        bz = mag_response.json()[0].get("bz_gsm")
        cached_space_weather_state["bz_gsm"] = float(bz) if bz is not None else None
        mark_source("solar_wind", True)
        return True
    except Exception as e:  # any bad NOAA response: the poller must keep running
        mark_source("solar_wind", False, str(e))
        return False

async def fetch_kp(client):
    try:
        kp_response = await client.get(NOAA_KP_URL)
        kp_response.raise_for_status()
        kp = parse_kp(kp_response.json())
        if kp is None:
            raise ValueError("no Kp value found in NOAA response")
        cached_space_weather_state["kp_index"] = kp
        mark_source("kp_index", True)
        return True
    except Exception as e:  # any bad NOAA response: the poller must keep running
        mark_source("kp_index", False, str(e))
        return False

async def track_space_weather_pipeline():
    while True:
        async with httpx.AsyncClient(timeout=8.0) as client:
            wind_ok = await fetch_solar_wind(client)
            kp_ok = await fetch_kp(client)

        if wind_ok and kp_ok:
            cached_space_weather_state["pipeline_status"] = "HEALTHY"
            cached_space_weather_state["last_successful_fetch"] = utc_now_iso()
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [SYNC SUCCESS] Speed: {cached_space_weather_state['solar_wind_speed']} | Kp: {cached_space_weather_state['kp_index']}")
        else:
            cached_space_weather_state["pipeline_status"] = "USING_CACHE_FALLBACK"
            errors = [s["error"] for s in source_status.values() if s["error"]]
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [NETWORK WARN] Live fetch failed, serving from internal cache: {errors}")

        first_weather_fetch.set()
        await asyncio.sleep(60)

# ==========================================
# AURORA: NOAA OVATION forecast (1° grid, 0-100% probability)
# ==========================================
cached_aurora = None
aurora_lock = asyncio.Lock()


async def refresh_aurora():
    global cached_aurora
    async with aurora_lock:
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(NOAA_AURORA_URL)
                response.raise_for_status()
                cached_aurora = summarize_aurora(response.json())
            mark_source("aurora", True)
        except Exception as e:  # any bad NOAA response: the poller must keep running
            mark_source("aurora", False, str(e))
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [AURORA WARN] fetch failed: {e}")

async def track_aurora_pipeline():
    while True:
        await refresh_aurora()
        first_aurora_fetch.set()
        await asyncio.sleep(300)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(track_space_weather_pipeline())
    asyncio.create_task(track_aurora_pipeline())


@app.get("/api/v1/infrastructure/impact", response_model=MagStormShieldResponse)
async def get_infrastructure_impact(response: Response, mode: str = "live"):
    if mode == "simulation":
        speed = 1200.0
        kp = 9.0
        is_simulated = True
    else:
        await wait_for_first_fetch(first_weather_fetch)
        if cached_space_weather_state["pipeline_status"] != "HEALTHY":
            response.headers["Cache-Control"] = "no-store"  # don't let browsers keep fallback values
        speed = cached_space_weather_state["solar_wind_speed"]
        kp = cached_space_weather_state["kp_index"]
        is_simulated = False

    impact = compute_impact(speed, kp)
    return {
        "timestamp": utc_now_iso(),
        "pipeline_status": cached_space_weather_state["pipeline_status"],
        "simulation_active": is_simulated,
        "live_telemetry": {"speed": f"{speed} km/s", "kp_index": kp},
        **impact,
    }


# ==========================================
# HEALTH: per-source freshness for the frontend status bar
# ==========================================
@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def root():
    return {"service": "magstorm-api", "status": "running", "docs": "/docs", "health": "/health"}


@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "magstorm-api",
        "time": utc_now_iso(),
        "pipeline_status": cached_space_weather_state["pipeline_status"],
        "sources": [{"id": key, **status} for key, status in source_status.items()],
    }


@app.get("/api/v1/aurora")
async def get_aurora():
    if cached_aurora is None:
        await wait_for_first_fetch(first_aurora_fetch)  # first request after a cold start
    if cached_aurora is None:
        await refresh_aurora()
    if cached_aurora is None:
        raise HTTPException(status_code=503, detail="Aurora forecast not available yet from NOAA.")
    return {**cached_aurora, "last_updated": source_status["aurora"]["last_updated"]}


# ==========================================
# DAILY BRIEFING: rule-based status and summary from live NOAA values
# ==========================================
BRIEFING_MAX_AGE_SECONDS = 120  # flare class and Bz change quickly; sooner if the storm level changes
BRIEFING_RETRY_SECONDS = 15  # when a source was missing, so a gap is not kept for the full period

cached_briefing = None
briefing_lock = asyncio.Lock()


async def fetch_xray_flux():
    """Latest GOES long-band (0.1-0.8 nm) X-ray flux, the band flare classes are defined on."""
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.get(NOAA_XRAY_URL)
            response.raise_for_status()
        readings = [r for r in response.json() if r.get("energy") == "0.1-0.8nm" and r.get("flux") is not None]
        if not readings:
            return None
        return float(readings[-1]["flux"])
    except (httpx.HTTPError, ValueError, TypeError, AttributeError) as e:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [BRIEFING WARN] X-ray fetch failed: {e}")
        return None


async def generate_briefing():
    flux = await fetch_xray_flux()
    kp = cached_space_weather_state["kp_index"]
    inputs = {
        "kp_index": kp,
        "geomagnetic_scale": geomagnetic_scale(kp),
        "solar_wind_speed_km_s": cached_space_weather_state["solar_wind_speed"],
        "bz_gsm_nt": cached_space_weather_state["bz_gsm"],
        "xray_flux_w_m2": flux,
        "flare_class": flare_class_from_flux(flux) if flux is not None else None,
        "radio_blackout_scale": radio_blackout_scale(flux) if flux is not None else 0,
        "aurora_north_boundary_lat": cached_aurora["north_boundary_lat"] if cached_aurora else None,
    }
    briefing = build_template_briefing(inputs)

    complete = (
        cached_space_weather_state["pipeline_status"] == "HEALTHY"
        and flux is not None
        and cached_aurora is not None
    )

    return {
        "generated_at": utc_now_iso(),
        "generated_ts": datetime.now(timezone.utc).timestamp(),
        "complete": complete,
        "source": "template",
        **briefing,
        "inputs": inputs,
    }


@app.get("/api/v1/briefing")
async def get_briefing(response: Response):
    global cached_briefing
    await wait_for_first_fetch(first_weather_fetch, first_aurora_fetch)
    async with briefing_lock:
        now = datetime.now(timezone.utc).timestamp()
        stale = (
            cached_briefing is None
            or now - cached_briefing["generated_ts"]
            > (BRIEFING_MAX_AGE_SECONDS if cached_briefing["complete"] else BRIEFING_RETRY_SECONDS)
            or cached_briefing["level"] != briefing_level(cached_space_weather_state["kp_index"])
        )
        if stale:
            cached_briefing = await generate_briefing()
        briefing = cached_briefing
    if not briefing["complete"]:
        response.headers["Cache-Control"] = "no-store"
    return {k: v for k, v in briefing.items() if k not in ("generated_ts", "complete")}


# ==========================================
# STORM REPLAY: historic events through the same rules as live mode
# ==========================================
import replay  # noqa: E402  (kept next to the endpoints it serves)


def s_scale(pfu):
    if pfu is None:
        return None
    for threshold, scale in [(1e5, 5), (1e4, 4), (1e3, 3), (1e2, 2), (10, 1)]:
        if pfu >= threshold:
            return scale
    return 0


@app.get("/api/v1/replay/events")
async def list_replay_events():
    events = []
    for event_id, meta in replay.EVENTS.items():
        series = replay.load_series(event_id)
        events.append({
            "id": event_id,
            "title": meta["title"],
            "subtitle": meta["subtitle"],
            "summary": meta["summary"],
            "india_angle": meta["india_angle"],
            "stats": replay.event_stats(series["frames"]),
        })
    return {"events": events}


@app.get("/api/v1/replay/{event_id}")
async def get_replay(event_id: str):
    if event_id not in replay.EVENTS:
        raise HTTPException(status_code=404, detail="Unknown replay event.")
    meta = replay.EVENTS[event_id]
    series = replay.load_series(event_id)
    frames = []
    for f in series["frames"]:
        kp = f.get("kp")
        impact = compute_impact(f.get("speed_km_s"), kp if kp is not None else 0.0)
        frames.append({
            **f,
            "g_scale": geomagnetic_scale(kp) if kp is not None else None,
            "r_scale": radio_blackout_scale(f["xray_flux_w_m2"]) if f.get("xray_flux_w_m2") else None,
            "s_scale": s_scale(f.get("proton_10mev_pfu")),
            **impact,
        })
    milestones = sorted(meta["milestones"] + replay.derived_milestones(series["frames"]), key=lambda m: m["t"])
    return {
        "id": event_id,
        "title": meta["title"],
        "subtitle": meta["subtitle"],
        "summary": meta["summary"],
        "india_angle": meta["india_angle"],
        "stats": replay.event_stats(series["frames"]),
        "sources": series["sources"],
        "notes": series["notes"] + " Impacts are computed by SolarSentinel's live rules from the archived values.",
        "milestones": milestones,
        "frames": frames,
    }
