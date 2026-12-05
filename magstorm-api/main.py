import asyncio
import math
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel
from typing import List, Optional
import httpx
from datetime import datetime, timezone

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
    "pipeline_status": "HEALTHY",
    "last_successful_fetch": None
}

NOAA_SOLAR_WIND_URL = "https://services.swpc.noaa.gov/products/summary/solar-wind-speed.json"
NOAA_MAG_FIELD_URL = "https://services.swpc.noaa.gov/products/summary/solar-wind-mag-field.json"
NOAA_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
NOAA_XRAY_URL = "https://services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json"
NOAA_AURORA_URL = "https://services.swpc.noaa.gov/json/ovation_aurora_latest.json"

def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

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

def parse_kp(kp_data):
    """Latest Kp from NOAA. Handles the current list-of-dicts format ({"Kp": 2.33})
    and the older list-of-lists format (header row + ["time", "2.33", ...])."""
    for entry in reversed(kp_data):
        if isinstance(entry, dict):
            for key in ["Kp", "kp", "kp_index", "observed_kp"]:
                if entry.get(key) is not None:
                    return round(float(entry[key]), 1)
        elif isinstance(entry, list):
            for item in entry:
                try:
                    val = float(item)
                except (ValueError, TypeError):
                    continue
                if 0.0 <= val <= 9.0:
                    return round(val, 1)
    return None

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
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as e:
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
    except (httpx.HTTPError, ValueError, TypeError) as e:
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

        await asyncio.sleep(60)

# ==========================================
# AURORA: NOAA OVATION forecast (1° grid, 0-100% probability)
# ==========================================
AURORA_MIN_PROBABILITY = 10  # drop faint cells; keeps the payload to a few thousand points
cached_aurora = None
aurora_lock = asyncio.Lock()

def summarize_aurora(raw):
    points = []
    north_edge = None  # lowest northern latitude with visible aurora
    south_edge = None  # highest southern latitude with visible aurora
    max_probability = 0
    for lon, lat, probability in raw["coordinates"]:
        max_probability = max(max_probability, probability)
        if probability < AURORA_MIN_PROBABILITY:
            continue
        lon = lon - 360 if lon > 180 else lon
        points.append([lon, lat, probability])
        if lat > 0:
            north_edge = lat if north_edge is None else min(north_edge, lat)
        elif lat < 0:
            south_edge = lat if south_edge is None else max(south_edge, lat)
    return {
        "observation_time": raw.get("Observation Time"),
        "forecast_time": raw.get("Forecast Time"),
        "min_probability": AURORA_MIN_PROBABILITY,
        "max_probability": max_probability,
        "north_boundary_lat": north_edge,
        "south_boundary_lat": south_edge,
        "point_format": "[longitude (-180..180), latitude, probability %]",
        "points": points,
    }

async def refresh_aurora():
    global cached_aurora
    async with aurora_lock:
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                response = await client.get(NOAA_AURORA_URL)
                response.raise_for_status()
                cached_aurora = summarize_aurora(response.json())
            mark_source("aurora", True)
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            mark_source("aurora", False, str(e))
            print(f"[{datetime.now().strftime('%H:%M:%S')}] [AURORA WARN] fetch failed: {e}")

async def track_aurora_pipeline():
    while True:
        await refresh_aurora()
        await asyncio.sleep(300)

@app.on_event("startup")
async def startup_event():
    asyncio.create_task(track_space_weather_pipeline())
    asyncio.create_task(track_aurora_pipeline())

L1_DISTANCE_KM = 1_500_000  # Sun-Earth L1 to Earth


def compute_impact(speed, kp):
    """Storm class, grid heatmap, actions and aviation advisories for a given solar wind speed and Kp.
    Shared by live mode, simulation mode and Storm Replay so all three use identical rules."""
    if speed and speed > 0:
        eta_seconds = int(L1_DISTANCE_KM / speed)
        formatted_eta = f"{eta_seconds // 60} Min {eta_seconds % 60} Sec"
    else:
        eta_seconds, formatted_eta = 0, "No L1 measurement"

    if kp < 5.0:
        s_class = "Nominal"
        s_color = "#00FF00"
        
        # 14 Full Active Grids Mapping (All Green in Nominal Mode)
        grid_triggers = [
            {"lat": 28.7041, "lng": 77.1025, "region": "Northern Grid (Delhi NCR)", "alert_level": "GREEN", "value": 0.1},
            {"lat": 26.1445, "lng": 91.7362, "region": "Northeastern Grid (Guwahati)", "alert_level": "GREEN", "value": 0.1},
            {"lat": 19.0760, "lng": 72.8777, "region": "Western Grid (Mumbai)", "alert_level": "GREEN", "value": 0.12},
            {"lat": 12.9716, "lng": 77.5946, "region": "Southern Grid (Bengaluru)", "alert_level": "GREEN", "value": 0.08},
            {"lat": 22.5726, "lng": 88.3639, "region": "Eastern Grid (Kolkata)", "alert_level": "GREEN", "value": 0.15},
            {"lat": 17.3850, "lng": 78.4867, "region": "Central Grid (Hyderabad)", "alert_level": "GREEN", "value": 0.11},
            {"lat": 34.0837, "lng": 74.7973, "region": "Kashmir Sub-Grid (Srinagar)", "alert_level": "GREEN", "value": 0.05},
            {"lat": 13.0827, "lng": 80.2707, "region": "Tamil Nadu Link (Chennai)", "alert_level": "GREEN", "value": 0.07},
            {"lat": 23.0225, "lng": 72.5714, "region": "Gujarat Corridor (Ahmedabad)", "alert_level": "GREEN", "value": 0.1},
            {"lat": 20.2961, "lng": 85.8245, "region": "Odisha Coastal Node (Bhubaneswar)", "alert_level": "GREEN", "value": 0.12},
            {"lat": 26.1158, "lng": 91.7086, "region": "Assam Hub Grid (Dispur)", "alert_level": "GREEN", "value": 0.09},
            {"lat": 32.7266, "lng": 74.8570, "region": "Duggar Sector Grid (Jammu)", "alert_level": "GREEN", "value": 0.06},
            {"lat": 11.6234, "lng": 92.7265, "region": "Bay of Bengal Telemetry (Port Blair)", "alert_level": "GREEN", "value": 0.04},
            {"lat": 9.9312,  "lng": 76.2673, "region": "Kerala Coastal Grid (Kochi)", "alert_level": "GREEN", "value": 0.05}
        ]
        actions = ["All grids operational. National infrastructure systems nominal."]
        
        aviation = [
            { "route_id": "IN-US-POLAR", "status": "NOMINAL", "action": "Proceed with planned flight path" },
            { "route_id": "IN-EU-NORTH", "status": "NOMINAL", "action": "Optimal signal strength. Normal operations." },
            { "route_id": "DEL-LON-TRANS", "status": "NOMINAL", "action": "HF Radio communication stable." },
            { "route_id": "MUM-NYC-POLAR", "status": "NOMINAL", "action": "No solar radiation risk detected." }
        ]
    else:
        if 5.0 <= kp < 7.0:
            s_class = "G1-G2 (Moderate Storm)"
            s_color = "#FFA500"
            action_text = "Monitor transformer temperatures closely across high-latitude nodes."
            
            # Moderate State Distribution
            grid_triggers = [
                {"lat": 28.7041, "lng": 77.1025, "region": "Northern Grid (Delhi NCR)", "alert_level": "YELLOW", "value": 0.5},
                {"lat": 26.1445, "lng": 91.7362, "region": "Northeastern Grid (Guwahati)", "alert_level": "YELLOW", "value": 0.5},
                {"lat": 22.5726, "lng": 88.3639, "region": "Eastern Grid (Kolkata)", "alert_level": "YELLOW", "value": 0.4},
                {"lat": 34.0837, "lng": 74.7973, "region": "Kashmir Sub-Grid (Srinagar)", "alert_level": "YELLOW", "value": 0.6},
                {"lat": 32.7266, "lng": 74.8570, "region": "Duggar Sector Grid (Jammu)", "alert_level": "YELLOW", "value": 0.6},
                {"lat": 26.1158, "lng": 91.7086, "region": "Assam Hub Grid (Dispur)", "alert_level": "YELLOW", "value": 0.5},
                {"lat": 23.0225, "lng": 72.5714, "region": "Gujarat Corridor (Ahmedabad)", "alert_level": "GREEN", "value": 0.2},
                {"lat": 19.0760, "lng": 72.8777, "region": "Western Grid (Mumbai)", "alert_level": "GREEN", "value": 0.18},
                {"lat": 17.3850, "lng": 78.4867, "region": "Central Grid (Hyderabad)", "alert_level": "GREEN", "value": 0.15},
                {"lat": 20.2961, "lng": 85.8245, "region": "Odisha Coastal Node (Bhubaneswar)", "alert_level": "GREEN", "value": 0.2},
                {"lat": 12.9716, "lng": 77.5946, "region": "Southern Grid (Bengaluru)", "alert_level": "GREEN", "value": 0.1},
                {"lat": 13.0827, "lng": 80.2707, "region": "Tamil Nadu Link (Chennai)", "alert_level": "GREEN", "value": 0.1},
                {"lat": 11.6234, "lng": 92.7265, "region": "Bay of Bengal Telemetry (Port Blair)", "alert_level": "GREEN", "value": 0.08},
                {"lat": 9.9312,  "lng": 76.2673, "region": "Kerala Coastal Grid (Kochi)", "alert_level": "GREEN", "value": 0.07}
            ]
        else:
            # NOAA G-scale: Kp 7 = G3 (strong), Kp 8 = G4 (severe), Kp 9 = G5 (extreme)
            s_class = "G3 (Strong Storm)" if kp < 8.0 else "G4-G5 (Severe Storm)"
            s_color = "#8B0000"
            action_text = "CRITICAL RISK: Isolate vulnerable Northern & High-Latitude lines and prepare for load shedding."
            
            # Catastrophic State Distribution (Realistic physics mapping based on latitude)
            grid_triggers = [
                {"lat": 28.7041, "lng": 77.1025, "region": "Northern Grid (Delhi NCR)", "alert_level": "RED", "value": 1.0},
                {"lat": 26.1445, "lng": 91.7362, "region": "Northeastern Grid (Guwahati)", "alert_level": "RED", "value": 1.0},
                {"lat": 34.0837, "lng": 74.7973, "region": "Kashmir Sub-Grid (Srinagar)", "alert_level": "RED", "value": 1.0},
                {"lat": 32.7266, "lng": 74.8570, "region": "Duggar Sector Grid (Jammu)", "alert_level": "RED", "value": 1.0},
                {"lat": 26.1158, "lng": 91.7086, "region": "Assam Hub Grid (Dispur)", "alert_level": "RED", "value": 0.98},
                {"lat": 22.5726, "lng": 88.3639, "region": "Eastern Grid (Kolkata)", "alert_level": "YELLOW", "value": 0.65},
                {"lat": 23.0225, "lng": 72.5714, "region": "Gujarat Corridor (Ahmedabad)", "alert_level": "YELLOW", "value": 0.55},
                {"lat": 19.0760, "lng": 72.8777, "region": "Western Grid (Mumbai)", "alert_level": "YELLOW", "value": 0.5},
                {"lat": 20.2961, "lng": 85.8245, "region": "Odisha Coastal Node (Bhubaneswar)", "alert_level": "YELLOW", "value": 0.45},
                {"lat": 17.3850, "lng": 78.4867, "region": "Central Grid (Hyderabad)", "alert_level": "GREEN", "value": 0.25},
                {"lat": 12.9716, "lng": 77.5946, "region": "Southern Grid (Bengaluru)", "alert_level": "GREEN", "value": 0.18},
                {"lat": 13.0827, "lng": 80.2707, "region": "Tamil Nadu Link (Chennai)", "alert_level": "GREEN", "value": 0.15},
                {"lat": 11.6234, "lng": 92.7265, "region": "Bay of Bengal Telemetry (Port Blair)", "alert_level": "GREEN", "value": 0.1},
                {"lat": 9.9312,  "lng": 76.2673, "region": "Kerala Coastal Grid (Kochi)", "alert_level": "GREEN", "value": 0.1}
            ]

        actions = [
            f"[GRID ALERT] {action_text}",
            "[INDUCED CURRENT] Geomagnetically Induced Currents (GIC) spiking drastically on ground assets."
        ]
        
        if kp >= 7.0:
            aviation = [
                { "route_id": "IN-US-POLAR", "status": "RE-ROUTED", "action": "CRITICAL: High radiation risk over North Pole. Divert to Sub-Polar Route B." },
                { "route_id": "IN-EU-NORTH", "status": "WARNING", "action": "HF Radio Blackout expected. Monitor backup satellite comms." },
                { "route_id": "DEL-LON-TRANS", "status": "RE-ROUTED", "action": "ALERT: Cosmic ray influx spiking. Divert 5 degrees South." },
                { "route_id": "MUM-NYC-POLAR", "status": "NOMINAL", "action": "Safe route altitude maintained. Proceed with caution." }
            ]
        else:
            aviation = [
                { "route_id": "IN-US-POLAR", "status": "MONITOR", "action": "Expect minor HF propagation delay." },
                { "route_id": "IN-EU-NORTH", "status": "NOMINAL", "action": "Proceed with caution. Solar wind velocity elevated." },
                { "route_id": "DEL-LON-TRANS", "status": "MONITOR", "action": "Watch for intermittent signal fading." },
                { "route_id": "MUM-NYC-POLAR", "status": "NOMINAL", "action": "Route clear. Solar particle flux within bounds." }
            ]

    return {
        "storm_metadata": {
            "storm_class": s_class,
            "severity_color": s_color,
            "eta_seconds": eta_seconds,
            "formatted_eta": formatted_eta,
        },
        "grid_heatmap_triggers": grid_triggers,
        "automated_actions": actions,
        "aviation_alerts": aviation,
    }


@app.get("/api/v1/infrastructure/impact", response_model=MagStormShieldResponse)
async def get_infrastructure_impact(mode: str = "live"):
    if mode == "simulation":
        speed = 1200.0
        kp = 9.0
        is_simulated = True
    else:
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
        await refresh_aurora()  # first request after a cold start
    if cached_aurora is None:
        raise HTTPException(status_code=503, detail="Aurora forecast not available yet from NOAA.")
    return {**cached_aurora, "last_updated": source_status["aurora"]["last_updated"]}


# ==========================================
# DAILY BRIEFING: rule-based status and summary from live NOAA values
# ==========================================
BRIEFING_MAX_AGE_SECONDS = 3600  # regenerated at most once an hour unless the storm level changes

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
    except (httpx.HTTPError, ValueError, TypeError) as e:
        print(f"[{datetime.now().strftime('%H:%M:%S')}] [BRIEFING WARN] X-ray fetch failed: {e}")
        return None


def flare_class_from_flux(flux):
    for threshold, letter in [(1e-4, "X"), (1e-5, "M"), (1e-6, "C"), (1e-7, "B")]:
        if flux >= threshold:
            return f"{letter}{flux / threshold:.1f}"
    return f"A{flux / 1e-8:.1f}"


def radio_blackout_scale(flux):
    for threshold, scale in [(2e-3, 5), (1e-3, 4), (1e-4, 3), (5e-5, 2), (1e-5, 1)]:
        if flux >= threshold:
            return scale
    return 0


def geomagnetic_scale(kp):
    # NOAA G-scale: Kp 5 = G1 ... Kp 9 = G5
    return max(0, min(5, math.floor(kp) - 4))


def briefing_level(kp):
    g = geomagnetic_scale(kp)
    if g >= 3:
        return "severe"
    if g >= 1:
        return "storm"
    if kp >= 4:
        return "active"
    return "calm"


def build_template_briefing(inputs):
    kp, g, r = inputs["kp_index"], inputs["geomagnetic_scale"], inputs["radio_blackout_scale"]
    level = briefing_level(kp)

    headline = {
        "calm": "Space weather is calm",
        "active": "Unsettled conditions with minor geomagnetic activity",
        "storm": f"Geomagnetic storm in progress (G{g})",
        "severe": f"Severe geomagnetic storm (G{g})",
    }[level]
    if r >= 1:
        headline += f" · {inputs['flare_class']} flare causing an R{r} radio blackout"

    if g >= 3:
        satellites = "Satellites: strong drag on low-orbit satellites and charging risk for GEO satellites. Operators should consider safe mode."
        grids = "Power grids: high-latitude grids are at risk. India's risk stays lower, but northern grid operators should watch transformer readings."
    elif g >= 1:
        satellites = "Satellites: slightly higher drag in low orbit; GEO satellites may see surface charging."
        grids = "Power grids: weak fluctuations possible at high latitudes; no impact expected in India."
    elif kp >= 4:
        satellites = "Satellites: minor effects only."
        grids = "Power grids: no geomagnetic risk."
    else:
        satellites = "Satellites: normal operations."
        grids = "Power grids: no geomagnetic risk."

    if r >= 3:
        radio = "Radio & GPS: strong HF radio blackout on the sunlit side of Earth; GPS errors possible."
    elif r >= 1:
        radio = "Radio & GPS: brief HF radio fadeouts possible on the sunlit side of Earth."
    else:
        radio = "Radio & GPS: normal."

    edge = inputs["aurora_north_boundary_lat"]
    if edge is None:
        aurora = "Aurora: no significant aurora right now."
    elif edge <= 35:
        aurora = f"Aurora: may be visible as far south as {edge}°N, possibly even from Ladakh."
    elif edge <= 50:
        aurora = f"Aurora: visible as far south as about {edge}°N."
    else:
        aurora = f"Aurora: near the poles only (above about {edge}°N)."

    summary = f"Kp is {kp} and the solar wind is blowing at {inputs['solar_wind_speed_km_s']:.0f} km/s."
    if inputs["flare_class"]:
        summary += f" The Sun's X-ray output is {inputs['flare_class']}."
    bz = inputs["bz_gsm_nt"]
    if bz is not None and bz <= -10:
        summary += f" The solar wind's magnetic field points strongly south (Bz {bz:g} nT), which can make storms stronger."

    return {
        "level": level,
        "headline": headline,
        "summary": summary,
        "bullets": [satellites, grids, radio, aurora],
    }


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

    return {
        "generated_at": utc_now_iso(),
        "generated_ts": datetime.now(timezone.utc).timestamp(),
        "source": "template",
        **briefing,
        "inputs": inputs,
    }


@app.get("/api/v1/briefing")
async def get_briefing():
    global cached_briefing
    async with briefing_lock:
        now = datetime.now(timezone.utc).timestamp()
        stale = (
            cached_briefing is None
            or now - cached_briefing["generated_ts"] > BRIEFING_MAX_AGE_SECONDS
            or cached_briefing["level"] != briefing_level(cached_space_weather_state["kp_index"])
        )
        if stale:
            cached_briefing = await generate_briefing()
    return {k: v for k, v in cached_briefing.items() if k != "generated_ts"}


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


# ==========================================
# GRAFTCODE: same methods over Graft (WebSocket), MCP and Vision, on this URL
# ==========================================
import graft_gateway  # noqa: E402

graft_gateway.attach(app)
