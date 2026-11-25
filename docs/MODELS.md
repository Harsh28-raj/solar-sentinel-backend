# Models & Formulas

Every number the backend produces comes from one of the models below. All constants are in the source files named under each heading.

## 1. Flare CNN (`flare-ai-api/main.py`)

### Architecture

```text
Input   1 × 128 × 128 grayscale, scaled to 0–1
Conv    32 ch, 3×3 → LeakyReLU(0.1) → MaxPool 2×2      → 32 × 64 × 64
Conv    64 ch, 3×3 → LeakyReLU(0.1) → MaxPool 2×2      → 64 × 32 × 32
Conv   128 ch, 3×3 → LeakyReLU(0.1) → MaxPool 2×2      → 128 × 16 × 16
Flatten                                                 → 32 768
FC     32 768 → 256 → LeakyReLU → Dropout(0.3) → 1
Output  ŷ = log10(X-ray flux in W/m²)
```

It is a **regressor**: it predicts one number, not class probabilities, so there is no calibrated confidence (`confidence_score` is always `null`).

### From output to labels

```text
flux = 10^ŷ

flux ≥ 1e-4  → X-class → CRITICAL
flux ≥ 1e-5  → M-class → HIGH
flux ≥ 1e-6  → C-class → MEDIUM
otherwise    → B-class or below → LOW
```

### Flare localization

Only for M and X results. The image is blurred (Gaussian), masked to a circle around the centre with radius 0.45 × the image's shorter side (the solar disc), and the brightest pixel (`cv2.minMaxLoc`) is reported as percent coordinates and a quadrant. These are coordinates **on the solar disc**, not on Earth.

### Validation

Checked in November 2026 against NOAA GOES 0.1–0.8 nm measurements taken at the same time as each image.

| Input | Images | Mean error (decades) | Mean abs. error | Correct class | Notes |
|---|---|---|---|---|---|
| SOHO EIT 195 | 22 | ≈ +2.7 (~500× too high) | ≈ 2.7 | poor | Systematically far too high. No longer used |
| **SDO AIA 94 Å** | 22 | ≈ 0 | ≈ 0.6 (~4×) | 14 / 22 | Right on average, but no correlation with rises and falls. An M2.4 flare was estimated as B-class |

**Conclusion:** the model gives a reasonable background level but cannot be trusted to catch a flare. That is why live predictions also return `measured_flare_class`, and the UI shows NOAA's value next to the AI estimate and labels the AI estimate *experimental*.

**Next steps:** retrain on SDO AIA 94/131 Å with time-aligned GOES labels, evaluate on a held-out period with flares, and report class-level precision and recall.

## 2. Satellite risk score (`satellite-risk-api/processor.py`)

A transparent heuristic from 0 to 100. Each term is returned in `risk_factors` so the UI can explain the score.

```text
score = orbit_base + flare_term + kp_term + position_term + age_term     (capped at 100)
```

| Term | Rule | Points |
|---|---|---|
| Orbit base | LEO / GEO / MEO or HEO | 20 / 35 / 40 |
| Flare (live X-ray) | C / M / X class | +8 / +20 / +30 |
| Geomagnetic (live Kp) | Kp ≥ 4 / ≥ 5 / ≥ 7 | +6 / +15 / +25 |
| Position (LEO only) | auroral zone \|lat\| ≥ 60° | +12 |
| | South Atlantic Anomaly (lat −50…0, lon −90…40, alt < 1500 km) | +10 |
| Age | 0.75 × years since launch (counted up to 20 years) | max +15 |

| Score | Status | Recommendation |
|---|---|---|
| > 75 | CRITICAL | `Shielding: ACTIVE \| Mode: SAFE` |
| > 45 | WARNING | `Link: REDUNDANT \| Status: MONITOR` |
| otherwise | NOMINAL | `Systems: OPTIMAL \| Ops: NORMAL` |

**Why these terms:** charged particles and X-rays drive single-event upsets and surface charging. GEO and MEO sit in or near the radiation belts. LEO is mostly shielded except over the poles and the South Atlantic Anomaly. Older hardware is less radiation-tolerant. The weights are engineering judgment, **not** fitted to anomaly records.

### Orbit and position

- **Position:** SGP4 propagates each TLE to the request time, giving a TEME position. Longitude is TEME rotated by GMST. Latitude is `atan2(z, √(x² + y²))`. Altitude is `|r| − 6371 km`.
- **Orbit class** (from TLE mean motion *n* in rev/day and eccentricity *e*):
  - *e* > 0.25 → HEO
  - *n* ≤ 1.1 → GEO
  - *n* < 11.25 (period > 128 min) → MEO
  - otherwise → LEO
- **Age:** launch year from the international designator (e.g. `98067A` → 1998).

## 3. Space-weather scales

### Geomagnetic storms (`magstorm-api/main.py`)

| Kp | `storm_class` | Grid table | Aviation table |
|---|---|---|---|
| < 5 | Nominal | all 14 nodes GREEN | all NOMINAL |
| 5 – < 7 | G1-G2 (Moderate Storm) | northern / north-eastern YELLOW | MONITOR |
| 7 – < 8 | G3 (Strong Storm) | northern / north-eastern RED | 2 polar routes RE-ROUTED |
| ≥ 8 | G4-G5 (Severe Storm) | northern / north-eastern RED | 2 polar routes RE-ROUTED |

NOAA G-scale used in the briefing: `G = clamp(floor(Kp) − 4, 0, 5)`.

The grid and aviation outputs are **fixed tables** selected by Kp, not physical models of induced currents. Higher-latitude regions get higher values because geomagnetic disturbances grow with magnetic latitude.

### Storm arrival time

```text
eta_seconds = 1,500,000 km / solar_wind_speed (km/s)
```

This is the travel time from the L1 monitoring point to Earth, which is about 1 hour at 400 km/s. It is **not** a CME arrival forecast.

### Radio blackouts (briefing)

NOAA R-scale from X-ray flux: R1 ≥ M1, R2 ≥ M5, R3 ≥ X1, R4 ≥ X10, R5 ≥ X20.

### Solar radiation storms (`satellite-risk-api/fetcher.py`)

NOAA S-scale from ≥10 MeV proton flux:

| pfu | ≥ 10 | ≥ 100 | ≥ 1,000 | ≥ 10,000 | ≥ 100,000 |
|---|---|---|---|---|---|
| Scale | S1 | S2 | S3 | S4 | S5 |
