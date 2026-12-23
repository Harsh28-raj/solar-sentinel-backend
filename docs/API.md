# API Reference

All services are FastAPI, return JSON, and need no authentication. CORS is open (`*`). Interactive OpenAPI docs are served at `<base URL>/docs`.

| Service | Base URL |
|---|---|
| Flare AI | `https://solar-sentinel-backend.onrender.com` |
| MagStorm | `https://solar-sentinel-backend-1.onrender.com` |
| Satellite risk | `https://solar-sentinel-backend-2.onrender.com` |

## Conventions

- **Errors** use FastAPI's shape, `{"detail": "<message>"}`, with real status codes: **400** for bad input, **502** when an upstream source failed, **503** when the service isn't ready (model not loaded, no data yet).
- **Fallbacks are flagged.** When a live value is replaced by a cached or default one, the response says so (`pipeline_status`, `*_live`, `tle_source`).
- **Timestamps** are UTC ISO 8601, except satellite `last_updated` (`YYYY-MM-DD HH:MM:SS` UTC).
- **Root:** `GET /` on every service returns `{"service": "<name>", "status": "running", "docs": "/docs", "health": "/health"}`.
- **Cold starts:** after ~15 min idle the first request can take 30–60 s.
- **Compatibility:** fields are only ever added. Removing or renaming one requires a new versioned path.

## Endpoint summary

| Service | Method | Path | Purpose |
|---|---|---|---|
| Satellite risk | GET | `/api/helio-risk` | All tracked satellites with position and risk |
| | GET | `/api/search?name=` | Find satellites by name |
| | GET | `/health` | Source freshness |
| MagStorm | GET | `/api/v1/infrastructure/impact?mode=live\|simulation` | Storm level, grid heatmap, aviation, actions |
| | GET | `/api/v1/aurora` | NOAA OVATION aurora forecast |
| | GET | `/api/v1/briefing` | Plain-language summary of current conditions |
| | GET | `/api/v1/replay/events` | Storm Replay catalogue with peak stats |
| | GET | `/api/v1/replay/{id}` | Hourly frames of an archived storm with computed impacts |
| | GET | `/health` | Source freshness |
| Flare AI | POST | `/api/v1/ai/predict-live` | CNN estimate on the latest NASA SDO image, plus NOAA's measured value |
| | POST | `/api/v1/ai/flare-prediction` | CNN estimate on an uploaded image (multipart `file`) |
| | GET | `/api/v1/solar/activity` | Active regions on the latest SDO sunspot image, NOAA flare probabilities, recent flares |
| | GET | `/health` | Model status |

---

## Satellite risk (`satellite-risk-api`)

Files: `main.py` (routes, satellite list), `fetcher.py` (NOAA X-ray flux), `processor.py` (risk scoring).

At startup the service serves the bundled `tle_snapshot.txt` immediately, then downloads CelesTrak's `active` group **in a background thread** and swaps it in when it arrives (CelesTrak can take over a minute, so it must never block startup or requests). The download is retried every 2 h. CelesTrak returns **403 if the same IP downloads a group twice within 2 h**, which happens after Render restarts; the service then stays on the snapshot until the next attempt (never sooner: repeated requests after a 403 can get the IP blocked).

From the TLEs it keeps up to 1000 real satellites (all 850 in the bundled snapshot): well-known names first (ISS, HST, GOES, INSAT, GSAT, IRNSS…), then an even sample of each orbit class (up to 200 GEO, 100 MEO, 50 HEO, the rest LEO). The list is deterministic, so search results match the dashboard.

On each `/api/helio-risk` call:

1. NOAA X-ray flux and Kp are refreshed (cached 60 s).
2. Every satellite is propagated with **SGP4** to the current time → lat / lng / alt.
3. Orbit class from mean motion and eccentricity; age from the launch year in the international designator.
4. Risk score (heuristic, 0–100) = orbit base (LEO 20, GEO 35, MEO/HEO 40) + X-ray class (C +8, M +20, X +30) + Kp (≥4 +6, ≥5 +15, ≥7 +25) + LEO over auroral zone |lat| ≥ 60° (+12) or South Atlantic Anomaly (+10) + age × 0.75 (max +15). The terms are returned in `risk_factors`.

In quiet conditions almost nothing is CRITICAL. `curated_top_10` takes up to 4 CRITICAL + 3 WARNING + 3 NOMINAL and fills any gap with the highest remaining scores.

### `GET /api/helio-risk`

```json
{
  "metadata": {
    "timestamp": "Live",
    "flare_class": "C-Class (Small)",
    "x_ray_flux": 2.1e-06,
    "kp_index": 2.3, "kp_live": true,
    "proton_flux": 0.25, "proton_live": true, "radiation_storm_scale": 0,
    "global_alert": "ACTIVE",
    "live": true,
    "tle_source": "celestrak"
  },
  "curated_top_10": [ /* up to 4 CRITICAL + 3 WARNING + 3 NOMINAL */ ],
  "all_satellites": [ /* up to 1000 items; 850 from the snapshot */ ]
}
```

`tle_source` is `celestrak`, `snapshot`, or `null` (no orbit data at all).

Satellite object:

```json
{
  "name": "ISS (ZARYA)", "norad_id": 25544, "orbit": "LEO",
  "lat": 12.3456, "lng": -45.6789, "alt": 418,
  "age": 28, "risk_score": 47.0,
  "risk_factors": [
    {"reason": "LEO baseline", "points": 20},
    {"reason": "C-class X-ray flux", "points": 8},
    {"reason": "Age 28 y (older hardware)", "points": 15}
  ],
  "ui_color": "#FFD700", "status": "WARNING",
  "recommendation": "Link: REDUNDANT | Status: MONITOR",
  "last_updated": "2026-11-20 12:00:00"
}
```

Status thresholds: `> 75` CRITICAL, `> 45` WARNING, otherwise NOMINAL. Flare class from flux: `≥1e-4` X, `≥1e-5` M, `≥1e-6` C, else Quiet. `proton_flux` is the live NOAA GOES ≥10 MeV proton flux in pfu (0.1 if NOAA is unreachable, then `proton_live` is false). `radiation_storm_scale` is the NOAA S-scale from it: S1 ≥ 10 pfu, S2 ≥ 100, S3 ≥ 1,000, S4 ≥ 10,000, S5 ≥ 100,000.

### `GET /health`

Two sources, same shape as magstorm's `/health` below: `xray_flux` (live or fallback value) and `celestrak_tle` (`ok: false` with an error when running on the snapshot).

### `GET /api/search?name=<text>`

Case-insensitive substring match on the in-memory list. Returns up to 15 satellite objects, with positions recomputed if they are more than 30 s old.

---

## MagStorm (`magstorm-api`)

File: `main.py`. Background tasks poll NOAA and cache the values in memory:

- Every 60 s: `products/summary/solar-wind-speed.json` → solar wind speed, `products/summary/solar-wind-mag-field.json` → Bz, `products/noaa-planetary-k-index.json` → latest Kp
- Every 5 min: `json/ovation_aurora_latest.json` → aurora forecast

If a poll fails, the last values stay in use and `pipeline_status` becomes `USING_CACHE_FALLBACK`. Right after a cold start, live impact, briefing and aurora requests wait up to 15 s for the first NOAA fetch. If it fails, impact returns the defaults (450 km/s, Kp 2.5) with that status and the briefing is built from them; aurora has no defaults and returns 503 if a retry also fails. Live impact responses with the fallback status, and briefings with a missing source, are sent with `Cache-Control: no-store`.

### `GET /health`

Per-source freshness. The other two services use the same `sources` shape.

```json
{
  "status": "healthy", "service": "magstorm-api", "time": "2026-10-21T13:08:21Z",
  "pipeline_status": "HEALTHY",
  "sources": [
    { "id": "solar_wind", "name": "NOAA solar wind", "refresh_seconds": 60,
      "last_updated": "2026-10-21T13:08:22Z", "ok": true, "error": null }
    /* kp_index, aurora */
  ]
}
```

Source states: `ok: true` means fresh. `ok: false` with `error: null` means no fetch yet. `ok: false` with an error means failing; `last_updated` then holds the last success, if any.

### `GET /api/v1/aurora`

NOAA OVATION forecast, with cells below 10% probability dropped (about 3–10k points, ~10 KB gzipped).

```json
{
  "observation_time": "2026-10-21T12:57:00Z", "forecast_time": "2026-10-21T14:02:00Z",
  "min_probability": 10, "max_probability": 25,
  "north_boundary_lat": 61, "south_boundary_lat": -48,
  "points": [[9, 74, 10], [10, 74, 10]],
  "last_updated": "2026-10-21T13:08:22Z"
}
```

`points` are `[longitude -180..180, latitude, probability %]`. `north_boundary_lat` is the lowest northern latitude where aurora is likely. Returns 503 if NOAA hasn't answered yet.

### `GET /api/v1/briefing`

A plain-language summary of current conditions, cached for 2 minutes, or 15 s when a source was missing (regenerated sooner if the storm level changes).

```json
{
  "generated_at": "2026-10-21T13:08:29Z",
  "source": "template",
  "level": "calm",
  "headline": "Space weather is calm",
  "summary": "Kp is 2.3 and the solar wind is blowing at 466 km/s. The Sun's X-ray output is B6.4.",
  "bullets": ["Satellites: normal operations.", "Power grids: no geomagnetic risk.", "Radio & GPS: normal.", "Aurora: near the poles only (above about 61°N)."],
  "inputs": { "kp_index": 2.3, "geomagnetic_scale": 0, "solar_wind_speed_km_s": 466.0, "bz_gsm_nt": -1.0,
              "xray_flux_w_m2": 6.37e-07, "flare_class": "B6.4", "radio_blackout_scale": 0, "aurora_north_boundary_lat": 61 }
}
```

- Everything is rule-based: NOAA G-scale from Kp, R-scale from X-ray flux, and the aurora boundary. `source` is always `"template"`.
- X-ray comes from `json/goes/primary/xrays-6-hour.json`, long band (`0.1-0.8nm`) only.

### `GET /api/v1/infrastructure/impact?mode=live|simulation`

`simulation` forces speed = 1200 km/s and Kp = 9.0 for demos.

```json
{
  "timestamp": "2026-10-21T11:22:00Z",
  "pipeline_status": "HEALTHY",
  "simulation_active": false,
  "live_telemetry": { "speed": "452.3 km/s", "kp_index": 2.7 },
  "storm_metadata": {
    "storm_class": "Nominal",
    "severity_color": "#00FF00",
    "eta_seconds": 3316,
    "formatted_eta": "55 Min 16 Sec"
  },
  "grid_heatmap_triggers": [
    { "lat": 28.7041, "lng": 77.1025, "region": "Northern Grid (Delhi NCR)", "alert_level": "GREEN", "value": 0.1 }
    /* 14 nodes total */
  ],
  "automated_actions": ["All grids operational. National infrastructure systems nominal."],
  "aviation_alerts": [
    { "route_id": "IN-US-POLAR", "status": "NOMINAL", "action": "Proceed with planned flight path" }
    /* 4 routes */
  ]
}
```

| Kp | `storm_class` | Grid table | Aviation |
|---|---|---|---|
| < 5 | Nominal | all GREEN | all NOMINAL |
| 5 – 7 | G1-G2 (Moderate Storm) | northern/NE YELLOW | MONITOR |
| 7 – 8 | G3 (Strong Storm) | northern/NE RED | 2 routes RE-ROUTED |
| ≥ 8 | G4-G5 (Severe Storm) | northern/NE RED | 2 routes RE-ROUTED |

`eta_seconds = 1,500,000 / speed` (L1 → Earth travel time).

---

### `GET /api/v1/replay/events`

Catalogue of historic storms: `quebec-1989`, `halloween-2003`, `gannon-2024`.

```json
{ "events": [ { "id": "halloween-2003", "title": "Halloween Storms 2003", "subtitle": "...", "summary": "...",
  "india_angle": "...", "stats": { "kp_max": 9.0, "dst_min_nT": -383, "flare_peak": "X17.2", "proton_max_pfu": 9650.0,
  "speed_max_km_s": 1189.0, "bz_min_nT": -27.1, "hours": 96, "start": "2003-10-28T00:00:00Z", "end": "2003-10-31T23:00:00Z" } } ] }
```

### `GET /api/v1/replay/{id}`

Event metadata, `sources`, `notes`, `milestones` (curated facts merged with milestones derived from the data, marked `"derived": true`) and hourly `frames`. Each frame holds the archived measurements and everything `compute_impact()` produces for them, exactly as in live mode:

```json
{
  "t": "2003-10-29T07:00:00Z", "kp": 9.0, "speed_km_s": null, "bz_nT": 1.9, "dst_nT": -105,
  "xray_flux_w_m2": 1.32e-05, "flare_class": "M1.3", "proton_10mev_pfu": 1230.0,
  "g_scale": 5, "r_scale": 1, "s_scale": 3,
  "storm_metadata": { "storm_class": "G4-G5 (Severe Storm)", "severity_color": "#8B0000", "eta_seconds": 0, "formatted_eta": "No L1 measurement" },
  "grid_heatmap_triggers": [ ... ], "automated_actions": [ ... ], "aviation_alerts": [ ... ]
}
```

`null` means the archive has no measurement for that hour (values are never interpolated). Data is built by `scripts/build_replay_data.py` from NASA OMNI2 and NOAA NCEI GOES archives. Returns 404 for an unknown id. Cached by browsers for 1 day.

---

## Flare AI (`flare-ai-api`)

File: `main.py` + `solar_sentinel_cnn.pth` (34 MB, committed as a normal file).

**Model** (details in [MODELS.md](MODELS.md#1-flare-cnn-flare-ai-apimainpy)): 3 conv blocks (32 → 64 → 128 channels, LeakyReLU 0.1, max-pool), then FC 32768 → 256 → 1 with dropout 0.3. Input is a **128×128 grayscale** image scaled to 0–1. The output is **log10 of X-ray flux**.

**Accuracy (experimental):** checked in Nov 2026 against NOAA GOES on 22 SDO images over one week. On AIA 94 Å: mean error ≈ 0, mean absolute error ≈ 0.6 decades (~4×), correct flare letter 14/22, but no correlation with rises and falls, and an M2.4 flare was estimated as B-class. On SOHO EIT 195 the estimate was ~500× too high. Show NOAA's measured class next to the AI estimate.

If the weights are missing or are an LFS pointer, the service still starts, `/health` reports `"status": "degraded"` with `model_error`, and the predict endpoints return **503** (never made-up results).

### `POST /api/v1/ai/flare-prediction`

Multipart form, field `file`, must be an image (400 otherwise, or if it can't be decoded). Runs the CNN, computes `real_space_flux = 10 ** prediction`, then classifies it: X ≥ 1e-4 → CRITICAL, M ≥ 1e-5 → HIGH, C ≥ 1e-6 → MEDIUM, else LOW.

```json
{
  "predicted_log_flux": -5.1493,
  "real_space_flux": 7.09e-06,
  "flare_class": "C-Class (Minor Fluctuations)",
  "risk_level": "MEDIUM",
  "confidence_score": null,
  "anomaly_localization": {
    "quadrant": "None", "x_coordinate_percent": 0, "y_coordinate_percent": 0, "region_name": "Stable Matrix"
  }
}
```

- `confidence_score` is always `null`: the CNN is a regressor with no calibrated confidence. The frontend hides the confidence bar.
- For HIGH / CRITICAL, `anomaly_localization` is the brightest spot on the solar disc (OpenCV, blurred, masked to the disc), e.g. `{"quadrant": "Top-Right", "x_coordinate_percent": 86, "y_coordinate_percent": 43, "region_name": "Brightest active region"}`. Otherwise it's the "None / Stable Matrix" placeholder above.
- The frontend shows CRITICAL with the HIGH style; `flare_class` still says X-class.

The upload endpoint returns the extra live-only fields below as `null`.

### `POST /api/v1/ai/predict-live`

No body. The CNN runs only when NASA has published a new image (checked at most every 2 min); otherwise the cached estimate is returned with NOAA's measured value refreshed. Fetches `sdo.gsfc.nasa.gov/assets/img/latest/latest_1024_0094.jpg` (NASA SDO AIA 94 Å, refreshed about every 15 min; 502 if that fails), runs the same pipeline, and adds the image info and NOAA's measured value:

```json
{
  "predicted_log_flux": -6.2115, "real_space_flux": 6.15e-07,
  "flare_class": "B-Class or Below (Background/Safe)", "risk_level": "LOW",
  "confidence_score": null,
  "anomaly_localization": { "quadrant": "None", "x_coordinate_percent": 0, "y_coordinate_percent": 0, "region_name": "Stable Matrix" },
  "image_source": "NASA SDO AIA 94 A",
  "image_time": "2026-11-25T15:00:06Z",
  "measured_flux": 1.72e-07,
  "measured_flare_class": "B1.7",
  "measured_time": "2026-11-25T15:02:00Z"
}
```

- `image_time` is when NASA published the image (from its `Last-Modified` header).
- `measured_*` is the latest NOAA GOES 0.1–0.8 nm reading; all three are `null` if NOAA is unreachable.
- Suggested UI: *"NOAA measured: B1.7 · AI estimate (experimental): B6.1"*.

### `GET /health`

`{"status": "healthy" | "degraded", "service": "flare-ai-api", "model_loaded": true, "model_error": null, "cache": "memory" | "redis", "time": "...", "sources": [ … ]}`. The single source, `sdo_aia094`, shows when the SDO image was last downloaded, which only happens on a live prediction.

---

## External data sources

| Source | URL | Used by |
|---|---|---|
| NOAA GOES X-ray flux (6 h, use `0.1-0.8nm` band) | `services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json` | satellite-risk, magstorm (briefing), flare-ai (measured value) |
| NOAA solar wind speed (latest) | `services.swpc.noaa.gov/products/summary/solar-wind-speed.json` | magstorm |
| NOAA solar wind magnetic field / Bz (latest) | `services.swpc.noaa.gov/products/summary/solar-wind-mag-field.json` | magstorm |
| NOAA OVATION aurora forecast | `services.swpc.noaa.gov/json/ovation_aurora_latest.json` | magstorm |
| NOAA planetary Kp | `services.swpc.noaa.gov/products/noaa-planetary-k-index.json` | magstorm |
| CelesTrak active satellites (TLE) | `celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=tle` | satellite-risk |
| NOAA planetary Kp | (same as above) | satellite-risk (risk score) |
| NASA SDO AIA 94 Å latest image | `sdo.gsfc.nasa.gov/assets/img/latest/latest_1024_0094.jpg` | flare-ai |
| NOAA GOES ≥10 MeV protons | `services.swpc.noaa.gov/json/goes/primary/integral-protons-6-hour.json` | satellite-risk |
