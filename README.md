# SolarSentinel Backend

The three FastAPI services behind [SolarSentinel](https://solar-senital.vercel.app/), an AI-powered space weather monitoring dashboard. The frontend lives in a separate repo.

| Service | Folder | What it does |
|---|---|---|
| Satellite risk | `satellite-risk-api/` | ~1000 real satellites from CelesTrak, positions with SGP4, explainable risk score from live NOAA X-ray flux and Kp |
| MagStorm Shield | `magstorm-api/` | Live NOAA solar wind, Bz and Kp; storm level, India grid heatmap, aviation alerts, aurora forecast, plain-language briefing |
| Flare AI | `flare-ai-api/` | PyTorch CNN that estimates solar X-ray flux and flare class (B/C/M/X) from the latest NASA SOHO image or an uploaded one |

Full endpoint reference: [docs/API.md](docs/API.md). Every service also has interactive docs at `/docs` and a status page at `/health`.

## Endpoints

| Service | Endpoints |
|---|---|
| Satellite risk | `GET /api/helio-risk`, `GET /api/search?name=`, `GET /health` |
| MagStorm | `GET /api/v1/infrastructure/impact?mode=live\|simulation`, `GET /api/v1/aurora`, `GET /api/v1/briefing`, `GET /health` |
| Flare AI | `POST /api/v1/ai/predict-live`, `POST /api/v1/ai/flare-prediction` (multipart `file`), `GET /health` |

## Data sources

- **NASA/ESA SOHO**: latest EIT 195 Å image of the Sun (flare AI input)
- **NOAA SWPC**: solar wind speed and Bz, planetary Kp, GOES X-ray flux, OVATION aurora forecast
- **CelesTrak**: satellite orbits (TLE). CelesTrak refuses repeat downloads within 2 h, so `satellite-risk-api/tle_snapshot.txt` is used as a fallback after restarts.

## Deploy on Render

`render.yaml` defines all three services.

1. Render dashboard → **New** → **Blueprint** → select this repo.
2. Optionally set `ANTHROPIC_API_KEY` on the magstorm service for AI-written briefings.
3. After the first deploy, check each service's `/health`. The flare API should report `"model_loaded": true`.

The free plan sleeps after ~15 min idle; the first request after that takes 30–60 s. PyTorch is the heaviest dependency: if the flare API runs out of memory on the free plan, move it to a larger instance.

## Run locally

```bash
cd <service-folder>
python -m venv .venv
.venv\Scripts\activate            # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
# open http://localhost:8000/docs
```

## Notes

- The CNN weights (`flare-ai-api/solar_sentinel_cnn.pth`, ~34 MB) are committed as a normal file, not Git LFS.
- The CNN has not been benchmarked yet; no accuracy figure is claimed.
- Grid heatmap and aviation alerts are rule-based on Kp; satellite risk is a transparent heuristic (see `risk_factors` in each satellite).

## Author

Harsh Raj ([@Harsh28-raj](https://github.com/Harsh28-raj))
