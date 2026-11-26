"""Storm Replay: historic events, replayed hour by hour through the live rules.

Measurements come from replay_data/<event>.json (built by scripts/build_replay_data.py
from NASA OMNI2 and NOAA NCEI GOES archives). Curated milestones below are
well-documented public facts; times are approximate where marked "~".
Milestones derived from the data (peaks, first Kp 9...) are computed, not typed in.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "replay_data"

EVENTS = {
    "gannon-2024": {
        "title": "May 2024 \"Gannon\" Storm",
        "subtitle": "First G5 (extreme) storm in over 20 years",
        "summary": (
            "A cluster of CMEs from sunspot region AR3664 hit Earth on 10 May 2024, driving Kp to 9. "
            "Aurora was photographed from Hanle in Ladakh, India, and reported far south in many countries. "
            "GPS-guided farm machinery lost accuracy and Starlink reported degraded service."
        ),
        "india_angle": "Aurora captured by the Indian Astronomical Observatory at Hanle, Ladakh (about 32.8° N), a rare sight for India.",
        "milestones": [
            {"t": "2024-05-10T17:00:00Z", "label": "CME shock reaches Earth (~16:40 UTC); solar wind and Bz jump", "kind": "arrival"},
            {"t": "2024-05-10T19:00:00Z", "label": "NOAA reports G5 (extreme) conditions (~18:54 UTC)", "kind": "storm"},
            {"t": "2024-05-10T21:00:00Z", "label": "Aurora seen at unusually low latitudes, including Ladakh, India", "kind": "impact"},
        ],
    },
    "halloween-2003": {
        "title": "Halloween Storms 2003",
        "subtitle": "X17 flare, 19-hour CME transit, blackout in Sweden",
        "summary": (
            "On 28 October 2003 an X17.2 flare launched a CME that reached Earth in about 19 hours. "
            "Kp hit 9, a radiation storm reached S4, polar flights were rerouted, dozens of satellites "
            "reported anomalies, and a transformer problem caused a blackout in Malmö, Sweden."
        ),
        "india_angle": "High-latitude air routes from India to North America and Europe are the ones rerouted in storms like this.",
        "milestones": [
            {"t": "2003-10-28T11:00:00Z", "label": "X17.2 flare erupts (~11:10 UTC); radio blackout on the sunlit side", "kind": "flare"},
            {"t": "2003-10-29T06:00:00Z", "label": "CME arrives after ~19 hours (~06:11 UTC)", "kind": "arrival"},
            {"t": "2003-10-29T20:00:00Z", "label": "Second major flare, X10 (~20:49 UTC)", "kind": "flare"},
            {"t": "2003-10-30T20:00:00Z", "label": "Blackout in Malmö, Sweden (~50,000 customers, under an hour)", "kind": "impact"},
        ],
    },
    "quebec-1989": {
        "title": "March 1989 Québec Blackout",
        "subtitle": "The storm that collapsed a national power grid",
        "summary": (
            "A great geomagnetic storm on 13-14 March 1989 induced currents that tripped Hydro-Québec's grid "
            "in about 90 seconds, leaving around 6 million people without power for roughly 9 hours. "
            "Dst fell to -589 nT, the strongest of the space age. Aurora was seen as far south as Texas and Florida."
        ),
        "india_angle": "The textbook case for why grid operators, including India's, watch geomagnetic storms.",
        "milestones": [
            {"t": "1989-03-13T01:00:00Z", "label": "Storm sudden commencement: CME impact (~01:27 UTC)", "kind": "arrival"},
            {"t": "1989-03-13T07:00:00Z", "label": "Hydro-Québec grid collapses (~07:45 UTC); ~6 million without power", "kind": "impact"},
            {"t": "1989-03-13T08:00:00Z", "label": "Transformer damaged at the Salem nuclear plant, New Jersey (USA)", "kind": "impact"},
        ],
    },
}


@lru_cache(maxsize=None)
def load_series(event_id: str) -> dict:
    return json.loads((DATA_DIR / f"{event_id}.json").read_text())


def derived_milestones(frames: list) -> list:
    """Milestones computed from the measurements themselves."""
    out = []

    def first(pred, label, kind):
        for f in frames:
            if pred(f):
                out.append({"t": f["t"], "label": label(f), "kind": kind, "derived": True})
                return

    def peak(key, label, kind, lowest=False):
        vals = [f for f in frames if f.get(key) is not None]
        if not vals:
            return
        f = min(vals, key=lambda x: x[key]) if lowest else max(vals, key=lambda x: x[key])
        out.append({"t": f["t"], "label": label(f), "kind": kind, "derived": True})

    first(lambda f: (f.get("kp") or 0) >= 5, lambda f: f"Storm threshold crossed: Kp {f['kp']:.1f} (G1+)", "storm")
    first(lambda f: (f.get("kp") or 0) >= 9, lambda f: "Kp reaches 9 (G5, extreme)", "storm")
    peak("dst_nT", lambda f: f"Ring-current peak: Dst {f['dst_nT']} nT", "storm", lowest=True)
    peak("xray_flux_w_m2", lambda f: f"Strongest X-ray hour in window: {f['flare_class']}", "flare")
    peak("proton_10mev_pfu", lambda f: f"Proton peak: {f['proton_10mev_pfu']:.0f} pfu (≥10 MeV)", "radiation")
    return out


def event_stats(frames: list) -> dict:
    def vals(k):
        return [f[k] for f in frames if f.get(k) is not None]

    xr = vals("xray_flux_w_m2")
    peak_x = max(frames, key=lambda f: f.get("xray_flux_w_m2") or 0) if xr else None
    return {
        "kp_max": max(vals("kp"), default=None),
        "speed_max_km_s": max(vals("speed_km_s"), default=None),
        "bz_min_nT": min(vals("bz_nT"), default=None),
        "dst_min_nT": min(vals("dst_nT"), default=None),
        "flare_peak": peak_x["flare_class"] if peak_x else None,
        "proton_max_pfu": max(vals("proton_10mev_pfu"), default=None),
        "hours": len(frames),
        "start": frames[0]["t"],
        "end": frames[-1]["t"],
    }
