<p align="center">
  <img src="docs/media/banner.svg" alt="SolarSentinel: real-time space-weather intelligence" width="100%">
</p>

<p align="center">
  <a href="https://solar-sentinel-frontend.vercel.app"><img alt="Live demo" src="https://img.shields.io/badge/Live_demo-solar--sentinel-3b82f6?style=for-the-badge&logo=vercel&logoColor=white"></a>
  <a href="https://github.com/Harsh28-raj/solar-sentinel-frontend"><img alt="Frontend repo" src="https://img.shields.io/badge/Frontend_repo-→-1c1c25?style=for-the-badge&logo=github"></a>
</p>

<p align="center">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-61dafb?logo=react&logoColor=white">
  <img alt="Vite 8" src="https://img.shields.io/badge/Vite-8-646cff?logo=vite&logoColor=white">
  <img alt="Three.js" src="https://img.shields.io/badge/Three.js-3D-000000?logo=three.js&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-3_services-009688?logo=fastapi&logoColor=white">
  <img alt="PyTorch" src="https://img.shields.io/badge/PyTorch-CNN-ee4c2c?logo=pytorch&logoColor=white">
  <img alt="Graftcode" src="https://img.shields.io/badge/Built_with-Graftcode-e11d74">
  <img alt="Groq" src="https://img.shields.io/badge/LLM-Groq-f55036">
  <img alt="ElevenLabs" src="https://img.shields.io/badge/Voice-ElevenLabs-000000">
  <img alt="Data" src="https://img.shields.io/badge/Data-NASA_·_NOAA_·_CelesTrak-22c55e">
</p>

<p align="center">
  <b>Space weather, translated.</b> SolarSentinel watches the Sun with live NASA and NOAA data and tells satellite operators, India's grid operators, airlines and everyday people what it means for them, right now.
</p>

<p align="center">
  <a href="https://solar-sentinel-frontend.vercel.app">Live demo</a> ·
  <a href="#-see-it-in-action">Demo</a> ·
  <a href="#-built-with-graftcode">Graftcode</a> ·
  <a href="#-architecture">Architecture</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-the-science">The science</a> ·
  <a href="#-documentation">Docs</a>
</p>

---

## 🌞 Why SolarSentinel

A strong solar storm can knock out GPS, black out HF radio on polar flights, damage satellites and overload power-grid transformers. In March 1989 one collapsed Québec's grid in 90 seconds. The data that warns about it is public, but it's scattered across dozens of feeds in units like W/m², nT and pfu.

SolarSentinel pulls those feeds together, computes the impact with transparent rules, and presents it two ways:

| 👩‍🔬 **Operator view** | 🙋 **Public view** |
|---|---|
| Raw telemetry, grid heatmap, aviation routes, satellite fleet risk, AI vs NOAA, every formula with live numbers | "Calm / Storm" status, what it means for flights, GPS, power and aurora, alerts and plain-language answers |

## ✨ Highlights

| | Feature | What it does |
|---|---|---|
| 🛰️ | **Satellite risk** | ~875 real satellites from CelesTrak, live positions with SGP4, an explainable 0–100 risk score |
| ⚡ | **MagStorm Shield** | Storm level from live Kp, 14-node India grid heatmap, polar aviation advisories, L1 → Earth ETA |
| ☀️ | **Live flare regions** | NOAA active regions placed on NASA's latest sunspot image, with official C/M/X flare probabilities |
| 🧠 | **AI flare estimate** | PyTorch CNN on NASA SDO AIA 94 Å images, always shown next to NOAA's measured class |
| ⏪ | **Storm Replay** | Replays the 1989 Québec, 2003 Halloween and 2024 "Gannon" storms hour by hour from archived data |
| 🔬 | **Mission Science** | Animated Sun → L1 → Earth scene and every calculation with live values and charts |
| 🔌 | **Graftcode, no API layer** | React, the Node.js chatbot and AI agents (MCP) call the Python storm methods directly |
| 💬 | **Ask Sentinel** | Groq-powered assistant that answers only from live data, with six layers of prompt-injection guardrails |
| 🔔 | **Alerts + voice** | Storm, flare and radiation alerts as toasts and browser notifications; ElevenLabs spoken briefings |

## 🔌 Built with Graftcode

SolarSentinel's space-weather logic is written once, in Python, as plain typed methods on a `SpaceWeather` class. [Graftcode](https://graftcode.com) makes those methods callable from everywhere else **without writing a REST endpoint, DTO or client for them**:

| Caller | Language | How it calls the Python methods |
|---|---|---|
| **React app** (browser) | JavaScript | `SpaceWeather.getDailyBriefing()` from the generated npm package, over one WebSocket. Shown as *"Live from the Python backend via Graftcode"* on the Today page |
| **Ask Sentinel** (`/api/chat` on Vercel) | Node.js | `getStormImpact('live')` and `getDailyBriefing()` ground every answer. This is **cross-language, backend to backend**: Node.js calls Python |
| **AI agents** (Claude, Cursor, any MCP client) | MCP | All 7 methods are MCP tools at `https://solar-sentinel-backend-1.onrender.com/mcp` |

```mermaid
flowchart LR
    subgraph Vercel["🖥️ Vercel"]
        SPA["React app<br/>@graft/pypi-space-weather"]
        CHAT["/api/chat (Node.js)<br/>@graft/pypi-space-weather"]
    end
    AGENT["🤖 AI agent<br/>Claude · Cursor"]
    subgraph Render["⚙️ magstorm-api · one Render service, one URL"]
        FA["FastAPI<br/>REST + forwards /ws, /mcp"]
        GG["Graftcode Gateway (gg)<br/>internal port"]
        SW["SpaceWeather (Python)<br/>graft_module/space_weather.py"]
        RU["rules.py<br/>shared storm rules"]
    end
    SPA -- "wss /ws" --> FA
    CHAT -- "wss /ws" --> FA
    AGENT -- "https /mcp" --> FA
    FA --> GG --> SW --> RU
    FA -- "REST endpoints" --> RU
```

**The exposed methods** (`magstorm-api/graft_module/space_weather.py`): `get_live_conditions`, `get_storm_impact(mode)`, `assess_custom_storm(solar_wind_speed_km_s, kp_index)` (what-if analysis), `get_daily_briefing`, `get_aurora_outlook`, `list_historic_storms`, `get_historic_storm_timeline(event_id)`. Each returns a JSON string.

**How it runs with no extra deployment.** Render gives a web service one public port, and FastAPI owns it. On startup, `graft_gateway.py` downloads the pinned Gateway (`gg` v1.5.2), starts it on an internal port and forwards `/ws` (Graft calls) and `/mcp` (MCP) to it. REST keeps working on the same URL, and a push to `main` redeploys both. The Gateway embeds the system Python rather than the service's virtualenv, so the exposed module uses the standard library only and shares its rules with the REST API through `rules.py`.

**Fail-safe.** Every Graftcode call in the frontend and the chatbot falls back to the REST API, so a page never breaks if the Gateway is restarting. `GET /graftcode` on the backend reports the Gateway's state and recent log, with secrets redacted.

**Secrets.** The Graftcode project key is set only as the `GC_PROJECT_KEY` environment variable on Render. It is never in either repository. The frontend's `.npmrc` contains only the project's package-registry address, which identifies the project but grants nothing.

<details>
<summary>Try it yourself</summary>

**From Node.js** (Node 18+):

```bash
npm install --registry https://grft.dev/01a2448a-562a-7d4f-a96f-e955717086d5__graftcode @graft/pypi-space-weather@1.0.0
```

```js
import { GraftConfig, SpaceWeather } from '@graft/pypi-space-weather'
GraftConfig.host = 'wss://solar-sentinel-backend-1.onrender.com/ws'
const impact = JSON.parse(await SpaceWeather.assessCustomStorm(900, 7.3))
console.log(impact.storm_metadata) // G3 (Strong Storm), CME arrival in ~28 min
```

**From an AI agent:** add `https://solar-sentinel-backend-1.onrender.com/mcp` as an MCP server. Cursor: `{"mcpServers": {"solar-sentinel": {"url": "https://solar-sentinel-backend-1.onrender.com/mcp"}}}`. Claude Desktop: `npx -y mcp-remote https://solar-sentinel-backend-1.onrender.com/mcp`. Then ask *"What would a Kp 8 storm do to India's grid?"*

The free Render plan sleeps after 15 minutes idle, so the first call can take about a minute.
</details>

## 🎬 See it in action

<p align="center">
  <img src="docs/media/storm-replay.gif" alt="Storm Replay playing the Halloween 2003 storm: Kp bars turn red, grid regions go red, alerts pop up" width="100%">
  <br><sub><b>Storm Replay</b>: the Halloween 2003 storm, replayed through the same rules as live data. Kp climbs to 9, the grid turns red and alerts fire.</sub>
</p>

<table>
  <tr>
    <td width="62%"><img src="docs/media/l1-scene.gif" alt="Animated solar wind flowing from the Sun past the L1 monitor to Earth"><br><sub><b>Sun → L1 → Earth</b>: particle speed follows the live solar wind.</sub></td>
    <td width="38%"><img src="docs/media/solar-system.gif" alt="3D Sun with active regions and Earth orbiting"><br><sub><b>3D solar system</b> with live active regions on the Earth-facing side.</sub></td>
  </tr>
</table>

## 🖥️ Screenshots

<table>
  <tr>
    <td><img src="docs/media/home.jpg" alt="Home page with 3D Earth and live telemetry"><br><sub><b>Home</b>: 3D Earth and live telemetry</sub></td>
    <td><img src="docs/media/dashboard.jpg" alt="Operator dashboard"><br><sub><b>Operator dashboard</b>: wind, Kp, flare class, briefing</sub></td>
  </tr>
  <tr>
    <td><img src="docs/media/today.png" alt="Public Space Weather Today page"><br><sub><b>Space Weather Today</b> (public): what it means for you</sub></td>
    <td><img src="docs/media/flare-disk.jpg" alt="Live sunspot image with NOAA active regions"><br><sub><b>Live Sun</b>: NOAA active regions on NASA's sunspot image</sub></td>
  </tr>
  <tr>
    <td><img src="docs/media/replay-theater.png" alt="Storm Replay theater with charts"><br><sub><b>Storm Replay</b>: Kp, Dst, solar wind, Bz, X-ray, protons</sub></td>
    <td><img src="docs/media/science-formulas.png" alt="Mission Science formulas with live values"><br><sub><b>Mission Science</b>: equations with live values plugged in</sub></td>
  </tr>
  <tr>
    <td><img src="docs/media/globe.jpg" alt="3D globe with risk-coloured satellites"><br><sub><b>Globe Risk</b>: real satellites coloured by risk</sub></td>
    <td><img src="docs/media/chat.jpg" alt="Ask Sentinel chatbot answering a flight question"><br><sub><b>Ask Sentinel</b>: answers from live data, guarded</sub></td>
  </tr>
</table>

### 📱 On your phone

The web app is fully responsive, so it works in any mobile browser with no install. These are real captures at 390 × 844 px (there is no separate native app).

<p align="center">
  <img src="docs/media/mobile.png" alt="Three phone screenshots: Space Weather Today, Home, live Sun with active regions" width="88%">
</p>

## 🏗️ Architecture

```mermaid
flowchart TB
    subgraph Vercel["🖥️ Frontend · Vercel"]
        SPA["React SPA<br/>3D · maps · charts"]
        CHAT["/api/chat<br/>guarded Groq LLM"]
        VOICE["/api/voice<br/>ElevenLabs TTS"]
    end

    subgraph Render["⚙️ Backend · Render"]
        FL["flare-ai-api<br/>CNN · solar activity"]
        MS["magstorm-api<br/>storm rules · replay"]
        SR["satellite-risk-api<br/>SGP4 · risk score"]
    end

    subgraph Sources["🌐 Public data"]
        SDO["NASA SDO<br/>AIA 94 Å · HMI"]
        NOAA["NOAA SWPC<br/>wind · Bz · Kp · X-ray<br/>protons · aurora · regions"]
        CT["CelesTrak<br/>TLE orbits"]
        ARCH["NASA OMNI2 ·<br/>NOAA NCEI archives"]
    end

    RD[("Redis<br/>optional cache")]

    SPA --> FL & MS & SR
    CHAT --> MS & SR
    VOICE --> MS
    FL --> SDO & NOAA
    MS --> NOAA
    SR --> NOAA & CT
    MS -. replay build .-> ARCH
    FL & SR -.- RD
```

### How a question gets answered

```mermaid
sequenceDiagram
    autonumber
    actor U as User
    participant UI as Ask Sentinel (browser)
    participant API as /api/chat (Vercel)
    participant G as Prompt Guard
    participant D as MagStorm + Satellite APIs
    participant L as Groq LLM
    U->>UI: "Is it safe to fly Delhi → New York?"
    UI->>API: message + short history
    API->>API: validate, strip hidden characters, rate-limit
    API->>G: injection score
    G-->>API: 0.0004 (safe)
    API->>D: live Kp, protons, aviation routes (cached 60 s)
    D-->>API: numbers
    API->>L: strict prompt + data block + wrapped question
    L-->>API: answer citing the live values
    API->>API: check for leaked instructions or keys
    API-->>UI: answer + data timestamp
```

### Storm Replay pipeline

```mermaid
flowchart LR
    A["NASA OMNI2<br/>wind · Bz · Kp · Dst"] --> B
    C["NOAA NCEI GOES<br/>X-ray · protons"] --> B
    B["build_replay_data.py<br/>hourly frames, gaps stay null"] --> D["replay_data/*.json"]
    D --> E["compute_impact()<br/>same rules as live"]
    E --> F["/api/v1/replay/{id}"]
    F --> G["ReplayContext<br/>drives every page"]
```

## 🔬 The science

Every number on screen comes from a documented formula. The **Mission Science** page shows each one with live values substituted.

| Quantity | Formula | Used for |
|---|---|---|
| L1 distance | r ≈ R · (m / 3M)^(1/3) ≈ 1.5 million km | Where the early-warning spacecraft sit |
| Warning time | t = 1,500,000 km ÷ v<sub>solar wind</sub> | Storm ETA (~1 h at 400 km/s) |
| Flare class | letter from 10^⌊log₁₀ F⌋ (B, C, M, X) | Measured (NOAA) and AI-estimated flares |
| Storm level | G = clamp(⌊Kp⌋ − 4, 0, 5) | NOAA G-scale, grid and aviation tables |
| Coupling | E<sub>y</sub> = −v·B<sub>z</sub>; Newell dΦ/dt = v^(4/3) B<sub>T</sub>^(2/3) sin^(8/3)(θ/2) | How hard the solar wind drives Earth's field |
| Radiation | S1 ≥ 10 pfu … S5 ≥ 10⁵ pfu (≥10 MeV protons) | Polar flights and satellites |
| Satellite risk | orbit + X-ray + Kp + polar/SAA position + age (0–100) | Per-satellite score with a factor breakdown |

### Honest by design

| ✅ Live | 📐 Rule-based | 🧪 Experimental |
|---|---|---|
| Solar wind, Bz, Kp, X-ray, protons, aurora (NOAA) · satellite positions (SGP4) · solar images (NASA SDO) · active regions and flare probabilities (NOAA) | Grid heatmap and aviation advisories (tables selected by Kp) · satellite risk weights | AI flare CNN: right on average (~4× error) but unreliable for individual flares, so NOAA's measured class is always shown next to it |

SolarSentinel shows **current conditions**, plus NOAA's official 3-day Kp forecast. It doesn't invent forecasts.

## 🧰 Tech stack

| Layer | Technology |
|---|---|
| Frontend | React 19 · Vite 8 · React Router 7 · Three.js / React Three Fiber · Leaflet · Chart.js · Framer Motion |
| Backend | Python 3.12 · FastAPI · PyTorch (CPU) · OpenCV · SGP4 · httpx · Redis (optional) |
| AI | PyTorch CNN (flare estimate) · Groq `gpt-oss-120b` + Llama Prompt Guard 2 (assistant) · ElevenLabs (voice) |
| Hosting | Vercel (frontend + serverless functions) · Render (3 APIs) |
| Data | NASA SDO · NOAA SWPC · NOAA NCEI · NASA OMNI2 · CelesTrak |

## 📦 This repository: backend

Three independent FastAPI services, each deployed as its own Render web service. The web app lives in [solar-sentinel-frontend](https://github.com/Harsh28-raj/solar-sentinel-frontend).

| Service | Production URL | Key endpoints |
|---|---|---|
| **flare-ai-api** | `solar-sentinel-backend.onrender.com` | `POST /api/v1/ai/predict-live` · `POST /api/v1/ai/flare-prediction` · `GET /api/v1/solar/activity` |
| **magstorm-api** | `solar-sentinel-backend-1.onrender.com` | `GET /api/v1/infrastructure/impact` · `/briefing` · `/aurora` · `/replay/events` · `/replay/{id}` |
| **satellite-risk-api** | `solar-sentinel-backend-2.onrender.com` | `GET /api/helio-risk` · `GET /api/search?name=` |

Every service also serves OpenAPI docs at `/docs` and a per-source health report at `/health`. **magstorm-api** also serves Graftcode on the same URL: `wss://…/ws` for Graft calls, `/mcp` for AI agents, `/graftcode` for Gateway status.

```text
├── flare-ai-api/        # CNN inference, SDO fetch, NOAA measured value, active regions on the Sun
├── magstorm-api/        # NOAA pollers, storm rules (rules.py), briefing, aurora, Storm Replay
│   ├── graft_module/    # SpaceWeather class exposed through Graftcode (frontend, Node.js, MCP)
│   ├── graft_gateway.py # starts the Graftcode Gateway and forwards /ws and /mcp to it
│   └── replay_data/     # archived storms (1989, 2003, 2024), built from NASA OMNI2 + NOAA NCEI
├── satellite-risk-api/  # CelesTrak TLEs + SGP4, NOAA X-ray/Kp/protons, risk score
├── scripts/             # build_replay_data.py, keep_alive.py
├── docs/                # architecture, API, models, deployment
└── render.yaml          # Render Blueprint for all three services
```

## 🚀 Quick start

Requires **Python 3.12**. No API keys needed: every data source is public.

```bash
git clone https://github.com/Harsh28-raj/solar-sentinel-backend.git
cd solar-sentinel-backend/magstorm-api     # or flare-ai-api / satellite-risk-api
python -m venv .venv
source .venv/bin/activate                  # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload --port 8000      # then open http://localhost:8000/docs
```

| Optional variable | Service | Purpose |
|---|---|---|
| `REDIS_URL` | flare, satellite | Shared cache that survives restarts (falls back to memory) |
| `GC_PROJECT_KEY` | magstorm | Graftcode project key from [portal.graftcode.com](https://portal.graftcode.com). Turns the Gateway on. **Secret:** set it in Render → Environment, never in the repo |
| `GRAFT_ENABLED` | magstorm | `0` turns the Gateway off and leaves REST only |

**Deploy:** Render → New → Blueprint → this repo. Every push to `main` redeploys. Run `python scripts/keep_alive.py --until "YYYY-MM-DD HH:MM"` around demos (the free plan sleeps after 15 min idle).

## 📚 Documentation

| Guide | Contents |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Services, caching, failure handling, data sources |
| [API reference](docs/API.md) | Every endpoint with examples |
| [Models & formulas](docs/MODELS.md) | CNN design and validation, risk score, NOAA scales |
| [Deployment & operations](docs/DEPLOYMENT.md) | Render, Redis, monitoring, keep-alive, TLE refresh |
| [Contributing](CONTRIBUTING.md) | Workflow and pull request checklist |

Frontend docs: [Architecture](https://github.com/Harsh28-raj/solar-sentinel-frontend/blob/main/docs/02-architecture.md) · [Assistant guardrails](https://github.com/Harsh28-raj/solar-sentinel-frontend/blob/main/docs/08-chatbot.md)

## 🗺️ Roadmap

- [x] Live NOAA + NASA data across three APIs, real satellite orbits
- [x] Storm Replay of three historic storms
- [x] Live active regions on the Sun with NOAA flare probabilities
- [x] Guarded chatbot, voice briefings, alerts, Public / Operator views
- [ ] Push notifications when the site is closed
- [ ] Retrain the CNN on SDO 94/131 Å with time-aligned GOES labels and publish per-class accuracy
- [ ] AI track record: store each estimate next to NOAA's measurement
- [ ] Offline mesh messaging for blackout scenarios (native app; vision)

## 👥 Team

| | Role |
|---|---|
| **Harsh Raj** · [@Harsh28-raj](https://github.com/Harsh28-raj) | Backend, ML, data pipelines, integration |
| **Akshat Sharma** · [@akshat23yash15-creator](https://github.com/akshat23yash15-creator) | Frontend, voice |

## 🙏 Acknowledgements

Data courtesy of **NASA SDO** (AIA, HMI), **NOAA Space Weather Prediction Center**, **NOAA NCEI** (GOES archives), **NASA SPDF OMNIWeb** and **CelesTrak**. Coupling functions from Burton et al. (1975) and Newell et al. (2007). Space-weather scales from NOAA.

<p align="center"><sub>Built for HackIndia · If this project helped you, ⭐ the repo.</sub></p>
