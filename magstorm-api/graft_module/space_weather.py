"""SolarSentinel space-weather methods, exposed through the Graftcode Gateway.

The Gateway hosts this class in its own Python process, so every public static
method below becomes callable, with no REST endpoint written for it, from:
  - the React frontend (generated npm package, over WebSocket)
  - other backends in any language (generated npm / pip packages)
  - AI agents, as MCP tools at <service-url>/mcp

The Gateway process does not share memory with the FastAPI app, so this module
keeps its own short-lived cache. The space-weather rules come straight from
main.py, so REST and Graftcode return identical results.
"""
import asyncio
import os
import sys
import threading
import time

import httpx

# main.py and replay.py live one folder up.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main  # noqa: E402
import replay  # noqa: E402

LIVE_TTL_SECONDS = 60
AURORA_TTL_SECONDS = 300

_lock = threading.Lock()
_live = {"at": 0.0, "xray_flux": None}
_aurora = {"at": 0.0, "data": None}


def _refresh_live() -> None:
    """Refresh solar wind, Kp and X-ray flux from NOAA at most once a minute."""
    with _lock:
        if time.time() - _live["at"] < LIVE_TTL_SECONDS:
            return

        async def fetch():
            async with httpx.AsyncClient(timeout=8.0) as client:
                wind_ok = await main.fetch_solar_wind(client)
                kp_ok = await main.fetch_kp(client)
            state = main.cached_space_weather_state
            state["pipeline_status"] = "HEALTHY" if wind_ok and kp_ok else "USING_CACHE_FALLBACK"
            if wind_ok and kp_ok:
                state["last_successful_fetch"] = main.utc_now_iso()
            _live["xray_flux"] = await main.fetch_xray_flux()

        asyncio.run(fetch())
        _live["at"] = time.time()


def _refresh_aurora() -> None:
    with _lock:
        if _aurora["data"] is not None and time.time() - _aurora["at"] < AURORA_TTL_SECONDS:
            return
        try:
            response = httpx.get(main.NOAA_AURORA_URL, timeout=20.0)
            response.raise_for_status()
            _aurora["data"] = main.summarize_aurora(response.json())
            _aurora["at"] = time.time()
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
            print(f"[graft] aurora fetch failed: {e}", flush=True)


class SpaceWeather:
    """Live space weather and its impact on India's power grid, aviation and satellites."""

    @staticmethod
    def get_live_conditions() -> dict:
        """Current NOAA readings: Kp index, solar wind speed, Bz, X-ray flux and the NOAA G and R scales."""
        _refresh_live()
        state = main.cached_space_weather_state
        flux = _live["xray_flux"]
        return {
            "timestamp": main.utc_now_iso(),
            "pipeline_status": state["pipeline_status"],
            "kp_index": state["kp_index"],
            "geomagnetic_scale": main.geomagnetic_scale(state["kp_index"]),
            "solar_wind_speed_km_s": state["solar_wind_speed"],
            "bz_gsm_nt": state["bz_gsm"],
            "xray_flux_w_m2": flux,
            "flare_class": main.flare_class_from_flux(flux) if flux is not None else None,
            "radio_blackout_scale": main.radio_blackout_scale(flux) if flux is not None else 0,
            "last_successful_fetch": state["last_successful_fetch"],
        }

    @staticmethod
    def get_storm_impact(mode: str) -> dict:
        """Storm class, CME arrival time, India grid heatmap (14 nodes), grid actions and aviation advisories.
        mode is "live" for current NOAA data or "simulation" for a Kp 9 extreme storm."""
        if mode == "simulation":
            speed, kp, simulated = 1200.0, 9.0, True
        else:
            _refresh_live()
            speed = main.cached_space_weather_state["solar_wind_speed"]
            kp = main.cached_space_weather_state["kp_index"]
            simulated = False
        return {
            "timestamp": main.utc_now_iso(),
            "pipeline_status": main.cached_space_weather_state["pipeline_status"],
            "simulation_active": simulated,
            "live_telemetry": {"speed": f"{speed} km/s", "kp_index": kp},
            **main.compute_impact(speed, kp),
        }

    @staticmethod
    def assess_custom_storm(solar_wind_speed_km_s: float, kp_index: float) -> dict:
        """What-if analysis: grid, aviation and CME arrival impact for any solar wind speed (km/s) and Kp (0-9)."""
        kp = max(0.0, min(9.0, kp_index))
        return {
            "inputs": {"solar_wind_speed_km_s": solar_wind_speed_km_s, "kp_index": kp},
            "geomagnetic_scale": main.geomagnetic_scale(kp),
            **main.compute_impact(solar_wind_speed_km_s, kp),
        }

    @staticmethod
    def get_daily_briefing() -> dict:
        """Plain-language briefing: headline, summary and what it means for satellites, grids, radio/GPS and aurora."""
        _refresh_live()
        _refresh_aurora()
        state = main.cached_space_weather_state
        flux = _live["xray_flux"]
        aurora = _aurora["data"]
        inputs = {
            "kp_index": state["kp_index"],
            "geomagnetic_scale": main.geomagnetic_scale(state["kp_index"]),
            "solar_wind_speed_km_s": state["solar_wind_speed"],
            "bz_gsm_nt": state["bz_gsm"],
            "xray_flux_w_m2": flux,
            "flare_class": main.flare_class_from_flux(flux) if flux is not None else None,
            "radio_blackout_scale": main.radio_blackout_scale(flux) if flux is not None else 0,
            "aurora_north_boundary_lat": aurora["north_boundary_lat"] if aurora else None,
        }
        return {
            "generated_at": main.utc_now_iso(),
            "source": "template",
            **main.build_template_briefing(inputs),
            "inputs": inputs,
        }

    @staticmethod
    def get_aurora_outlook() -> dict:
        """NOAA OVATION aurora forecast summary: how far south (north boundary latitude) aurora is visible, and peak probability."""
        _refresh_aurora()
        aurora = _aurora["data"]
        if aurora is None:
            return {"available": False}
        return {
            "available": True,
            **{k: v for k, v in aurora.items() if k not in ("points", "point_format")},
            "visible_from_ladakh": aurora["north_boundary_lat"] is not None and aurora["north_boundary_lat"] <= 35,
        }

    @staticmethod
    def list_historic_storms() -> list:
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

    @staticmethod
    def get_historic_storm_timeline(event_id: str) -> dict:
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
