# Deployment & Operations

## Production

| Service | Render service | URL | Root directory |
|---|---|---|---|
| Flare AI | `solar-sentinel-backend` | https://solar-sentinel-backend.onrender.com | `flare-ai-api` |
| MagStorm | `solar-sentinel-backend-1` | https://solar-sentinel-backend-1.onrender.com | `magstorm-api` |
| Satellite risk | `solar-sentinel-backend-2` | https://solar-sentinel-backend-2.onrender.com | `satellite-risk-api` |

All three deploy automatically on every push to `main`.

## Render configuration

Every service uses the same settings, which are also defined in [`render.yaml`](../render.yaml):

| Setting | Value |
|---|---|
| Runtime | Python 3 (`PYTHON_VERSION=3.12.7`; `.python-version` in each folder) |
| Root Directory | the service folder (see the table above) |
| Build command | `pip install -r requirements.txt` |
| Start command | `uvicorn main:app --host 0.0.0.0 --port $PORT` |
| Health check path | `/health` |
| Environment variables | none required |

### New environment from scratch

1. Render dashboard → **New** → **Blueprint** → select this repository. Render creates all three services from `render.yaml`.
2. Wait for the builds. The flare service takes longest (~3–5 min) because of PyTorch.
3. Check each `/health` (see [Verification](#verification)).
4. Point the frontend at the new URLs (`VITE_FLARE_API_URL`, `VITE_MAGSTORM_API_URL`, `VITE_SATELLITE_API_URL`, plus `MAGSTORM_API_URL` for the voice proxy) and redeploy it.

To create a single service by hand instead: **New → Web Service**, select the repo, and set **Root Directory** plus the commands above. Forgetting Root Directory is the most common failure (see [Troubleshooting](#troubleshooting)).

## Verification

```bash
curl https://solar-sentinel-backend.onrender.com/health      # "model_loaded": true
curl https://solar-sentinel-backend-1.onrender.com/health    # "pipeline_status": "HEALTHY"
curl https://solar-sentinel-backend-2.onrender.com/health    # xray_flux ok, celestrak_tle ok or snapshot

curl -X POST https://solar-sentinel-backend.onrender.com/api/v1/ai/predict-live
curl "https://solar-sentinel-backend-1.onrender.com/api/v1/infrastructure/impact?mode=simulation"
curl "https://solar-sentinel-backend-2.onrender.com/api/search?name=ISS"   # alt ≈ 410–430 km
```

Expect up to 60 s for the first response if a service was asleep.

## Monitoring

`/health` on every service lists each upstream source as `{ id, name, refresh_seconds, last_updated, ok, error }`.

| Signal | Meaning | Action |
|---|---|---|
| flare `status: degraded` | Model weights failed to load | Check the build log. `solar_sentinel_cnn.pth` must be the 34 MB file, not a Git LFS pointer |
| magstorm `pipeline_status: USING_CACHE_FALLBACK` | Last NOAA poll failed, or none has finished yet after a cold start; serving cached or default values | Usually transient. If it persists, check that NOAA URLs still respond |
| satellite `celestrak_tle.ok: false` | Running on the bundled snapshot | Expected on Render (CelesTrak is unreachable from there). Refresh the snapshot regularly |
| `*_live: false` in satellite metadata | NOAA value is a fallback constant | Transient. Check the NOAA endpoint |

## Maintenance: refreshing the TLE snapshot

Satellite positions are propagated from TLEs, and their accuracy degrades by a few km per day. Refresh `satellite-risk-api/tle_snapshot.txt` **at least weekly**:

```bash
cd satellite-risk-api
curl -fsS -o tle_snapshot.txt "https://celestrak.org/NORAD/elements/gp.php?GROUP=active&FORMAT=tle"
# Sanity check: line count must be a multiple of 3 and in the thousands
wc -l tle_snapshot.txt
git commit -am "Refresh TLE snapshot" && git push      # triggers a redeploy
```

> **Note:** the committed snapshot is not a plain `active` download. It is a curated list of 850 satellites (2,550 lines) drawn from several CelesTrak groups (`active`, `visual`, `beidou`). The command above overwrites it with the `active` group only, so the satellite list changes. To keep the list, update the TLEs of the same 850 satellites instead.

CelesTrak allows one download of a group per 2 h per IP. If `active` times out, download smaller groups (`stations`, `gnss`, `geo`, `weather`, `science`, `starlink`…) and concatenate them.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| Build: `Could not open requirements file` | Root Directory not set | Settings → Root Directory = the service folder |
| Build installs Python 3.13/3.14 and wheels fail | Python not pinned | Set `PYTHON_VERSION=3.12.7`, or keep `.python-version` in the folder |
| Flare build downloads ~2 GB of CUDA packages | Torch installed from PyPI | Keep `--extra-index-url https://download.pytorch.org/whl/cpu` on its own line in `requirements.txt` |
| Flare service restarts / out of memory | Free plan RAM (512 MB) | Upgrade that service to a larger instance |
| Deploy stuck "in progress", no port detected | Startup blocked | Startup must not wait on network calls. CelesTrak is loaded in a background thread for this reason |
| 503 from predict endpoints | Model not loaded | See `model_error` in `/health` |
| 502 from `predict-live` | NASA SDO image fetch failed | Retry. SDO occasionally has gaps |
| Frontend shows network errors for ~1 min | Cold start | Wait, or ping `/health` on all three before a demo |

## Optional: Redis cache (faster after restarts)

The flare and satellite APIs cache expensive results (the CNN estimate per NASA image, the computed satellite fleet). By default the cache lives in memory and is lost when a free-plan service sleeps. With Redis it survives restarts and is shared:

1. Render dashboard → **New → Key Value** (free plan) → create it in the same region as the services.
2. Copy its **Internal Key Value URL** (`redis://red-…:6379`).
3. In **solar-sentinel-backend** (flare) and **solar-sentinel-backend-2** (satellite) → Environment → add `REDIS_URL` = that URL → Save (redeploys).
4. Check `/health`: `"cache": "redis"`.

If Redis is missing or unreachable the services keep working from memory (`"cache": "memory"`); a failed Redis is retried at most once a minute.

| Endpoint | Cached for | Notes |
|---|---|---|
| `POST /api/v1/ai/predict-live` | until NASA publishes a new SDO image (checked every 2 min with a HEAD request) | NOAA's measured value is refreshed on every re-check; ~4 s → a few ms |
| `GET /api/helio-risk` | 30 s | plus gzip: ~330 kB → ~25 kB |
| MagStorm endpoints | browser `Cache-Control`: impact 15 s, briefing/aurora 120 s, replay 1 day; `no-store` for fallback or incomplete live data | wind and Kp refresh every 60 s, aurora every 5 min; the briefing is regenerated every 2 min |

## Keeping the services awake

The free plan sleeps a service after ~15 min idle. Two ways to keep them warm:

**Option A, from any computer:**

```bash
python scripts/keep_alive.py --until "2026-11-28 18:00"   # ping every 10 min, stop at that time
python scripts/keep_alive.py --once                      # one round, e.g. from a cron job
```

**Option B, hosted pinger (no computer needed):** create a free monitor on [cron-job.org](https://cron-job.org) or [UptimeRobot](https://uptimerobot.com) for each URL below, every 10 minutes:

```text
https://solar-sentinel-backend.onrender.com/health
https://solar-sentinel-backend-1.onrender.com/health
https://solar-sentinel-backend-2.onrender.com/health
```

> **Free-hours limit:** Render gives **750 instance-hours per account per month**. Three services awake 24/7 need about 2,160 h, and Render suspends free services once the hours run out. Keep them awake only around demos (pause the monitors afterwards), or upgrade the services that must always be on.

## Before a demo

```bash
for u in solar-sentinel-backend solar-sentinel-backend-1 solar-sentinel-backend-2; do
  curl -s -o /dev/null -w "$u %{http_code} %{time_total}s\n" https://$u.onrender.com/health
done
```

Run this about 2 minutes before you start, so all three are awake.
