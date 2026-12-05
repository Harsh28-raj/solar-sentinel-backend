"""SolarSentinel space-weather methods, exposed through the Graftcode Gateway.

The Gateway hosts this class in its own Python process, so every public static
method below becomes callable, with no REST endpoint written for it, from:
  - the React frontend (generated npm package, over WebSocket)
  - other backends in any language (generated npm / pip packages)
  - AI agents, as MCP tools at <service-url>/mcp

Standard library only: the Gateway embeds the system Python, which cannot load
the service's compiled packages (FastAPI, pydantic). The rules themselves come
from rules.py, shared with the REST API, so both return identical results.
"""
import json
import os
import sys
import threading
import time
import urllib.request

# rules.py and replay.py live one folder up.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import replay  # noqa: E402
import rules  # noqa: E402

LIVE_TTL_SECONDS = 60
AURORA_TTL_SECONDS = 300

_lock = threading.Lock()
_live = {
    "at": 0.0,
    "solar_wind_speed": 450.0,  # same fallbacks as the REST API
    "kp_index": 2.5,
    "bz_gsm": None,
    "xray_flux": None,
    "pipeline_status": "STARTING",
    "last_successful_fetch": None,
}
_aurora = {"at": 0.0, "data": None}


def _get_json(url, timeout=8.0):
    request = urllib.request.Request(url, headers={"User-Agent": "SolarSentinel/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def _refresh_live():
    """Refresh solar wind, Kp and X-ray flux from NOAA at most once a minute."""
    with _lock:
        if time.time() - _live["at"] < LIVE_TTL_SECONDS:
            return
        ok = True
        try:
            speed = float(_get_json(rules.NOAA_SOLAR_WIND_URL)[0]["proton_speed"])
            if speed > 0:
                _live["solar_wind_speed"] = round(speed, 2)
            bz = _get_json(rules.NOAA_MAG_FIELD_URL)[0].get("bz_gsm")
            _live["bz_gsm"] = float(bz) if bz is not None else None
        except Exception as e:
            ok = False
            print(f"[graft] solar wind fetch failed: {e}", flush=True)
        try:
            kp = rules.parse_kp(_get_json(rules.NOAA_KP_URL))
            if kp is None:
                raise ValueError("no Kp value in NOAA response")
            _live["kp_index"] = kp
        except Exception as e:
            ok = False
            print(f"[graft] Kp fetch failed: {e}", flush=True)
        try:
            readings = [r for r in _get_json(rules.NOAA_XRAY_URL)
                        if r.get("energy") == "0.1-0.8nm" and r.get("flux") is not None]
            _live["xray_flux"] = float(readings[-1]["flux"]) if readings else None
        except Exception as e:
            print(f"[graft] X-ray fetch failed: {e}", flush=True)
        _live["pipeline_status"] = "HEALTHY" if ok else "USING_CACHE_FALLBACK"
        if ok:
            _live["last_successful_fetch"] = rules.utc_now_iso()
        _live["at"] = time.time()


def _refresh_aurora():
    with _lock:
        if _aurora["data"] is not None and time.time() - _aurora["at"] < AURORA_TTL_SECONDS:
            return
        try:
            _aurora["data"] = rules.summarize_aurora(_get_json(rules.NOAA_AURORA_URL, timeout=20.0))
            _aurora["at"] = time.time()
        except Exception as e:
            print(f"[graft] aurora fetch failed: {e}", flush=True)


def _flare(flux):
    return {
        "xray_flux_w_m2": flux,
        "flare_class": rules.flare_class_from_flux(flux) if flux is not None else None,
        "radio_blackout_scale": rules.radio_blackout_scale(flux) if flux is not None else 0,
    }


def _get_live_conditions() -> dict:
    """Current NOAA readings: Kp index, solar wind speed, Bz, X-ray flux and the NOAA G and R scales."""
    _refresh_live()
    return {
        "timestamp": rules.utc_now_iso(),
        "pipeline_status": _live["pipeline_status"],
        "kp_index": _live["kp_index"],
        "geomagnetic_scale": rules.geomagnetic_scale(_live["kp_index"]),
        "solar_wind_speed_km_s": _live["solar_wind_speed"],
        "bz_gsm_nt": _live["bz_gsm"],
        **_flare(_live["xray_flux"]),
        "last_successful_fetch": _live["last_successful_fetch"],
    }


def _get_storm_impact(mode: str) -> dict:
    """Storm class, CME arrival time, India grid heatmap (14 nodes), grid actions and aviation advisories.
    mode is "live" for current NOAA data or "simulation" for a Kp 9 extreme storm."""
    if mode == "simulation":
        speed, kp, simulated = 1200.0, 9.0, True
    else:
        _refresh_live()
        speed, kp, simulated = _live["solar_wind_speed"], _live["kp_index"], False
    return {
        "timestamp": rules.utc_now_iso(),
        "pipeline_status": _live["pipeline_status"],
        "simulation_active": simulated,
        "live_telemetry": {"speed": f"{speed} km/s", "kp_index": kp},
        **rules.compute_impact(speed, kp),
    }


def _assess_custom_storm(solar_wind_speed_km_s: float, kp_index: float) -> dict:
    """What-if analysis: grid, aviation and CME arrival impact for any solar wind speed (km/s) and Kp (0-9)."""
    kp = max(0.0, min(9.0, float(kp_index)))
    return {
        "inputs": {"solar_wind_speed_km_s": solar_wind_speed_km_s, "kp_index": kp},
        "geomagnetic_scale": rules.geomagnetic_scale(kp),
        **rules.compute_impact(float(solar_wind_speed_km_s), kp),
    }


def _get_daily_briefing() -> dict:
    """Plain-language briefing: headline, summary and what it means for satellites, grids, radio/GPS and aurora."""
    _refresh_live()
    _refresh_aurora()
    aurora = _aurora["data"]
    inputs = {
        "kp_index": _live["kp_index"],
        "geomagnetic_scale": rules.geomagnetic_scale(_live["kp_index"]),
        "solar_wind_speed_km_s": _live["solar_wind_speed"],
        "bz_gsm_nt": _live["bz_gsm"],
        **_flare(_live["xray_flux"]),
        "aurora_north_boundary_lat": aurora["north_boundary_lat"] if aurora else None,
    }
    return {
        "generated_at": rules.utc_now_iso(),
        "source": "template",
        **rules.build_template_briefing(inputs),
        "inputs": inputs,
    }


def _get_aurora_outlook() -> dict:
    """NOAA OVATION aurora forecast summary: how far south (north boundary latitude) aurora is visible, and peak probability."""
    _refresh_aurora()
    aurora = _aurora["data"]
    if aurora is None:
        return {"available": False}
    edge = aurora["north_boundary_lat"]
    return {
        "available": True,
        **{k: v for k, v in aurora.items() if k not in ("points", "point_format")},
        "visible_from_ladakh": edge is not None and edge <= 35,
    }


def _list_historic_storms() -> list:
    """Historic storms available for replay (Québec 1989, Halloween 2003, Gannon 2024) with peak statistics."""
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
    return events


def _get_historic_storm_timeline(event_id: str) -> dict:
    """Milestones and peak statistics of one historic storm. event_id comes from list_historic_storms."""
    if event_id not in replay.EVENTS:
        return {"error": f"Unknown event '{event_id}'.", "known_events": list(replay.EVENTS)}
    meta = replay.EVENTS[event_id]
    series = replay.load_series(event_id)
    milestones = sorted(meta["milestones"] + replay.derived_milestones(series["frames"]), key=lambda m: m["t"])
    return {
        "id": event_id,
        "title": meta["title"],
        "summary": meta["summary"],
        "stats": replay.event_stats(series["frames"]),
        "milestones": milestones,
        "sources": series["sources"],
    }


class SpaceWeather:
    """Live space weather and its impact on India's power grid, aviation and satellites.

    Every method returns a JSON string (Graftcode passes strings to every language).
    """

    @staticmethod
    def get_live_conditions() -> str:
        """Current NOAA readings: Kp index, solar wind speed, Bz, X-ray flux and the NOAA G and R scales.
        Returns a JSON string."""
        return json.dumps(_get_live_conditions())

    @staticmethod
    def get_storm_impact(mode: str) -> str:
        """Storm class, CME arrival time, India grid heatmap (14 nodes), grid actions and aviation advisories.
        mode is "live" for current NOAA data or "simulation" for a Kp 9 extreme storm.
        Returns a JSON string."""
        return json.dumps(_get_storm_impact(mode))

    @staticmethod
    def assess_custom_storm(solar_wind_speed_km_s: float, kp_index: float) -> str:
        """What-if analysis: grid, aviation and CME arrival impact for any solar wind speed (km/s) and Kp (0-9).
        Returns a JSON string."""
        return json.dumps(_assess_custom_storm(solar_wind_speed_km_s, kp_index))

    @staticmethod
    def get_daily_briefing() -> str:
        """Plain-language briefing: headline, summary and what it means for satellites, grids, radio/GPS and aurora.
        Returns a JSON string."""
        return json.dumps(_get_daily_briefing())

    @staticmethod
    def get_aurora_outlook() -> str:
        """NOAA OVATION aurora forecast summary: how far south (north boundary latitude) aurora is visible, and peak probability.
        Returns a JSON string."""
        return json.dumps(_get_aurora_outlook())

    @staticmethod
    def list_historic_storms() -> str:
        """Historic storms available for replay (Québec 1989, Halloween 2003, Gannon 2024) with peak statistics.
        Returns a JSON string."""
        return json.dumps(_list_historic_storms())

    @staticmethod
    def get_historic_storm_timeline(event_id: str) -> str:
        """Milestones and peak statistics of one historic storm. event_id comes from list_historic_storms.
        Returns a JSON string."""
        return json.dumps(_get_historic_storm_timeline(event_id))
