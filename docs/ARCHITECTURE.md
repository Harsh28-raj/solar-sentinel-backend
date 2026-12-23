# Architecture

## Overview

SolarSentinel's backend is three stateless, independently deployable FastAPI services. Each service owns one domain, pulls its own public data, and keeps a small in-memory cache. There is no database, no message queue and no authentication. Every endpoint is public and read-only, except the image upload, which is not stored.

```mermaid
flowchart TB
    subgraph Client
        FE["Frontend (Vercel)"]
    end

    subgraph flare["flare-ai-api"]
        F1["/api/v1/ai/predict-live"]
        F2["/api/v1/ai/flare-prediction"]
        CNN["CNN (PyTorch, CPU)"]
        F1 --> CNN
        F2 --> CNN
    end

    subgraph mag["magstorm-api"]
        P1["Poller: wind / Bz / Kp (60 s)"]
        P2["Poller: aurora (5 min)"]
        C1[("in-memory cache")]
        M1["/infrastructure/impact"]
        M2["/aurora"]
        M3["/briefing (2 min cache)"]
        P1 --> C1
        P2 --> C1
        C1 --> M1 & M2 & M3
    end

    subgraph sat["satellite-risk-api"]
        T1["TLE store<br/>snapshot → CelesTrak (background, 2 h)"]
        N1["NOAA X-ray / Kp / protons (60 s cache)"]
        S1["/api/helio-risk"]
        S2["/api/search"]
        T1 --> S1
        N1 --> S1
        S1 --> S2
    end

    FE --> flare & mag & sat
```

## Services

### flare-ai-api

| | |
|---|---|
| Input | Latest NASA SDO AIA 94 Å image (live) or an uploaded image |
| Processing | Grayscale → 128×128 → CNN → log10 X-ray flux → flare class → risk level. For M and X results, OpenCV finds the brightest region on the solar disc |
| Context | Latest NOAA GOES X-ray reading, returned as `measured_flare_class` |
| State | Model weights loaded once at startup. The live estimate is cached (memory or Redis) and the image is downloaded again only when NASA publishes a new one, checked at most every 2 min |
| Failure modes | Model missing → `/health` reports `degraded` and predictions return **503**. SDO unreachable → **502**. Bad upload → **400**. The service never invents a result |

### magstorm-api

| | |
|---|---|
| Input | NOAA SWPC solar wind speed, magnetic field Bz, planetary Kp (every 60 s); OVATION aurora (every 5 min); GOES X-ray (on briefing) |
| Processing | Kp → NOAA G-scale storm class; storm class → grid heatmap table (14 Indian grid nodes) and aviation table (4 routes); L1 → Earth travel time from wind speed |
| State | Background `asyncio` pollers write to an in-memory cache that requests read from. Only right after a cold start do live impact, briefing and aurora requests wait, up to 15 s, for the first NOAA fetch. The briefing also fetches X-ray flux when it is regenerated (every 2 min, or 15 s if a source was missing) |
| Failure modes | A failed poll keeps the last good values and sets `pipeline_status: USING_CACHE_FALLBACK`. Defaults before the first successful poll: 450 km/s, Kp 2.5. Live impact responses in this state, and incomplete briefings, are sent with `Cache-Control: no-store`. Aurora has no defaults and returns **503** |
| Demo mode | `?mode=simulation` forces 1200 km/s and Kp 9.0 |

### satellite-risk-api

| | |
|---|---|
| Input | CelesTrak TLEs; NOAA X-ray flux, Kp and ≥10 MeV proton flux |
| Processing | For each satellite: SGP4 propagation to "now" → lat/lon/alt, orbit class from mean motion and eccentricity, age from the international designator, then the risk score (see [MODELS.md](MODELS.md)) |
| State | Satellite list in memory. NOAA values cached for 60 s, computed positions for 30 s (`/api/search` recomputes older ones) |
| Startup | Loads the bundled `tle_snapshot.txt` immediately, then tries CelesTrak in a **background thread** (connect 10 s / read 60 s timeout) and swaps the list in when it arrives. Retries no more than once every 2 h |
| Failure modes | CelesTrak returns **403** for repeat downloads within 2 h, and it is not reachable from Render's network at all. In both cases the service keeps serving the snapshot (`tle_source: "snapshot"`). NOAA down → fallback values with `*_live: false` |

## Cross-cutting decisions

| Decision | Reason |
|---|---|
| One service per domain | Independent deploys. PyTorch (≈ 700 MB installed) stays out of the lightweight services |
| No database | All data is either live (re-fetched) or derived per request. A restart costs one fetch cycle |
| Public data only | No secrets to manage. Anyone can reproduce the numbers |
| CORS `*` | The frontend and any reviewer can call the APIs directly from a browser |
| Fail with honest status codes | A wrong-but-plausible number is worse than an error in a monitoring tool |
| Snapshot fallback for TLEs | Keeps the satellite view working when CelesTrak rate-limits or is unreachable |
| Same flare thresholds everywhere | X ≥ 1e-4, M ≥ 1e-5, C ≥ 1e-6, B ≥ 1e-7 W/m² (NOAA standard) |

## External dependencies

| Source | Endpoint | Refresh at source | Used by |
|---|---|---|---|
| NASA SDO AIA 94 Å | `sdo.gsfc.nasa.gov/assets/img/latest/latest_1024_0094.jpg` | ~15 min | flare-ai |
| NOAA GOES X-ray (0.1–0.8 nm) | `services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json` | 1 min | all three |
| NOAA GOES protons ≥10 MeV | `services.swpc.noaa.gov/json/goes/primary/integral-protons-6-hour.json` | 5 min | satellite-risk |
| NOAA solar wind speed | `services.swpc.noaa.gov/products/summary/solar-wind-speed.json` | 1 min | magstorm |
| NOAA solar wind Bz | `services.swpc.noaa.gov/products/summary/solar-wind-mag-field.json` | 1 min | magstorm |
| NOAA planetary Kp | `services.swpc.noaa.gov/products/noaa-planetary-k-index.json` | 3 h | magstorm, satellite-risk |
| NOAA OVATION aurora | `services.swpc.noaa.gov/json/ovation_aurora_latest.json` | 5 min | magstorm |
| CelesTrak active satellites | `celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=tle` | ~daily | satellite-risk |

## Known constraints

- **Cold starts:** on Render's free plan a service sleeps after ~15 min idle, and the first request then takes 30–60 s.
- **Single instance:** caches are per process. Scaling out would need a shared cache (e.g. Redis).
- **No forecasting:** the system reports current conditions. The storm "ETA" is the L1 → Earth travel time of the solar wind already measured, not a CME forecast.
