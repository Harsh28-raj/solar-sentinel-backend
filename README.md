# SolarSentinel Backend

Backend services for **SolarSentinel**, a real-time space-weather monitoring dashboard. Three independent FastAPI microservices turn public NASA, NOAA and CelesTrak data into risk information for satellites, power grids and aviation.

> Frontend: [solar-sentinel-frontend](https://github.com/Harsh28-raj/solar-sentinel-frontend)

## Services

| Service | Folder | Production URL | Responsibility |
|---|---|---|---|
| **Flare AI** | [`flare-ai-api/`](flare-ai-api) | https://solar-sentinel-backend.onrender.com | PyTorch CNN that estimates solar X-ray flux and flare class from the latest NASA SDO image or an uploaded image, returned next to NOAA's measured value |
| **MagStorm Shield** | [`magstorm-api/`](magstorm-api) | https://solar-sentinel-backend-1.onrender.com | Live solar wind, Bz and Kp from NOAA → geomagnetic storm level, Indian grid heatmap, aviation advisories, aurora forecast, plain-language briefing |
| **Satellite Risk** | [`satellite-risk-api/`](satellite-risk-api) | https://solar-sentinel-backend-2.onrender.com | Live positions of ~875 real satellites from CelesTrak TLEs + SGP4, with an explainable 0–100 risk score from live X-ray flux, Kp and position |

Every service exposes interactive OpenAPI docs at `/docs` and a health report at `/health`.

## Architecture

```mermaid
flowchart LR
    FE["Frontend<br/>React + Vite (Vercel)"]

    subgraph Render["Render (this repo)"]
        FL["flare-ai-api"]
        MS["magstorm-api"]
        SR["satellite-risk-api"]
    end

    SDO["NASA SDO<br/>AIA 94 Å image"]
    NOAA["NOAA SWPC<br/>wind · Bz · Kp · X-ray · protons · aurora"]
    CT["CelesTrak<br/>TLE orbits"]

    FE --> FL & MS & SR
    FL --> SDO
    FL --> NOAA
    MS --> NOAA
    SR --> NOAA
    SR --> CT
```

Details: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Quick start

Requires **Python 3.12** (pinned to 3.12.7 in `.python-version`).

```bash
git clone https://github.com/Harsh28-raj/solar-sentinel-backend.git
cd solar-sentinel-backend/magstorm-api      # or flare-ai-api / satellite-risk-api
python -m venv .venv
source .venv/bin/activate                   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000
```

Open http://localhost:8000/docs. No API keys or environment variables are required: every data source is public.

## Repository layout

```text
solar-sentinel-backend/
├── flare-ai-api/
│   ├── main.py                  # FastAPI app: CNN inference, SDO fetch, NOAA measured value
│   ├── solar_sentinel_cnn.pth   # trained CNN weights (34 MB)
│   └── requirements.txt         # CPU-only PyTorch
├── magstorm-api/
│   ├── main.py                  # NOAA pollers, storm rules, grid/aviation tables, briefing, aurora
│   └── requirements.txt
├── satellite-risk-api/
│   ├── main.py                  # FastAPI app, TLE loading (snapshot + background CelesTrak refresh)
│   ├── fetcher.py               # NOAA X-ray flux, Kp, proton flux
│   ├── processor.py             # SGP4 propagation, orbit class, risk score
│   ├── tle_snapshot.txt         # bundled TLE fallback
│   └── requirements.txt
├── docs/                        # architecture, API, models, deployment
├── render.yaml                  # Render Blueprint for all three services
├── CONTRIBUTING.md
└── .python-version
```

## Documentation

| Document | Contents |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Components, data flow, caching, failure handling |
| [API reference](docs/API.md) | Every endpoint with request and response examples |
| [Models & formulas](docs/MODELS.md) | CNN design and validation, satellite risk score, storm scales |
| [Deployment & operations](docs/DEPLOYMENT.md) | Render setup, monitoring, troubleshooting, TLE refresh |
| [Contributing](CONTRIBUTING.md) | Workflow, code conventions, pull request checklist |

## Data honesty

- **Live:** solar wind, Bz, Kp, X-ray flux, proton flux and aurora forecast (NOAA); satellite positions (SGP4 on real TLEs); solar images (NASA SDO).
- **Rule-based:** the grid heatmap and aviation advisories are fixed tables selected by Kp. The satellite risk score is a transparent heuristic, explained per satellite in `risk_factors`.
- **Experimental:** the flare CNN. It is roughly right on average but does not reliably track flare rises (see [MODELS.md](docs/MODELS.md#validation)), so live predictions always include NOAA's measured class for comparison.

## Team

- **Harsh Raj** ([@Harsh28-raj](https://github.com/Harsh28-raj)): backend, ML
- **Akshat Sharma** ([@akshat23yash15-creator](https://github.com/akshat23yash15-creator)): frontend
