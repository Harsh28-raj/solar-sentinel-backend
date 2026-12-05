"""SolarSentinel space-weather rules: pure functions, standard library only.

Shared by the FastAPI app (main.py) and the Graftcode module (graft_module/),
so REST and Graftcode give identical answers. Keep this file free of
third-party imports: the Graftcode Gateway runs it on the system Python,
which cannot load packages compiled for the service's Python.
"""
import math
from datetime import datetime, timezone

NOAA_SOLAR_WIND_URL = "https://services.swpc.noaa.gov/products/summary/solar-wind-speed.json"
NOAA_MAG_FIELD_URL = "https://services.swpc.noaa.gov/products/summary/solar-wind-mag-field.json"
NOAA_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
NOAA_XRAY_URL = "https://services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json"
NOAA_AURORA_URL = "https://services.swpc.noaa.gov/json/ovation_aurora_latest.json"
AURORA_MIN_PROBABILITY = 10  # drop faint cells; keeps the payload to a few thousand points
L1_DISTANCE_KM = 1_500_000  # Sun-Earth L1 to Earth


def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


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
