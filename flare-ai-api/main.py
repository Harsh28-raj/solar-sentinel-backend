import os
import time
import httpx
import cache
import solar_activity
import numpy as np
import cv2
import torch
import torch.nn as nn
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Optional
from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel

app = FastAPI(
    title="SolarSentinel AI Engine",
    description="Solar flare X-ray flux estimation from NASA SDO images with a trained PyTorch CNN, "
                "shown next to NOAA's measured value",
    version="2.1.0"
)

# Last successful Sun image download, reported by /health for the frontend status bar
last_image_fetch = {"time": None}

# SDO AIA 94 A refreshes about every 15 min. In a Nov 2026 comparison against NOAA GOES it
# tracked the measured flux far better than SOHO EIT 195 (which can also be days old).
LIVE_IMAGE_URL = "https://sdo.gsfc.nasa.gov/assets/img/latest/latest_1024_0094.jpg"
LIVE_IMAGE_SOURCE = "NASA SDO AIA 94 A"
NOAA_XRAY_URL = "https://services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json"

# 🌐 CORS Configuration for Frontend Connectivity
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(GZipMiddleware, minimum_size=1000)

LIVE_CACHE_KEY = "predict_live"
LIVE_RECHECK_SECONDS = 120  # how often to ask NASA whether a new image exists

# ─── CNN MODEL (same architecture the weights were trained with) ─────────────
class SolarSentinelCNN(nn.Module):
    def __init__(self):
        super(SolarSentinelCNN, self).__init__()
        self.conv1 = nn.Conv2d(1, 32, kernel_size=3, stride=1, padding=1)
        self.act1 = nn.LeakyReLU(0.1)
        self.pool1 = nn.MaxPool2d(2, 2)

        self.conv2 = nn.Conv2d(32, 64, kernel_size=3, padding=1)
        self.act2 = nn.LeakyReLU(0.1)
        self.pool2 = nn.MaxPool2d(2)

        self.conv3 = nn.Conv2d(64, 128, kernel_size=3, padding=1)
        self.act3 = nn.LeakyReLU(0.1)
        self.pool3 = nn.MaxPool2d(2)

        self.flatten = nn.Flatten()
        self.fc1 = nn.Linear(128 * 16 * 16, 256)
        self.act4 = nn.LeakyReLU(0.1)
        self.dropout = nn.Dropout(0.3)
        self.fc_out = nn.Linear(256, 1)

    def forward(self, x):
        x = self.pool1(self.act1(self.conv1(x)))
        x = self.pool2(self.act2(self.conv2(x)))
        x = self.pool3(self.act3(self.conv3(x)))
        x = self.flatten(x)
        x = self.dropout(self.act4(self.fc1(x)))
        return self.fc_out(x).squeeze(-1)

MODEL_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "solar_sentinel_cnn.pth")
model = SolarSentinelCNN()
model_error = None

# A Git LFS pointer is ~130 bytes; the real weights are ~34 MB
if not os.path.exists(MODEL_PATH):
    model_error = f"{os.path.basename(MODEL_PATH)} not found"
elif os.path.getsize(MODEL_PATH) < 1_000_000:
    model_error = "weights file is a Git LFS pointer, not the real model (run `git lfs pull`)"
else:
    try:
        model.load_state_dict(torch.load(MODEL_PATH, map_location=torch.device("cpu")))
        model.eval()
    except Exception as e:
        model_error = f"could not load weights: {e}"

print("✅ CNN weights loaded" if model_error is None else f"⚠️ CNN not loaded: {model_error}")

# 📑 Pydantic Schemas for Swagger Documentation
class FlarePredictionResponse(BaseModel):
    predicted_log_flux: float
    real_space_flux: float
    flare_class: str
    risk_level: str
    # The CNN is a regressor and has no calibrated confidence, so this stays null
    confidence_score: Optional[float] = None
    anomaly_localization: dict
    # Where the image came from and when it was taken (live predictions only)
    image_source: Optional[str] = None
    image_time: Optional[str] = None
    # NOAA GOES measured X-ray flux at prediction time, to show next to the AI estimate
    measured_flux: Optional[float] = None
    measured_flare_class: Optional[str] = None
    measured_time: Optional[str] = None

# ─── INFERENCE HELPERS ───────────────────────────────────────────────────────
def flare_class_label(flux):
    """Short NOAA-style class, e.g. 1.5e-7 -> 'B1.5'."""
    for threshold, letter in [(1e-4, "X"), (1e-5, "M"), (1e-6, "C"), (1e-7, "B")]:
        if flux >= threshold:
            return f"{letter}{flux / threshold:.1f}"
    return f"A{flux / 1e-8:.1f}"

async def fetch_measured_flux(client):
    """Latest NOAA GOES long-band (0.1-0.8 nm) flux, or Nones if NOAA is unreachable."""
    try:
        response = await client.get(NOAA_XRAY_URL, timeout=8.0)
        response.raise_for_status()
        readings = [r for r in response.json() if r.get("energy") == "0.1-0.8nm" and r.get("flux")]
        latest = readings[-1]
        flux = float(latest["flux"])
        return {"measured_flux": flux, "measured_flare_class": flare_class_label(flux),
                "measured_time": latest["time_tag"]}
    except Exception:
        return {"measured_flux": None, "measured_flare_class": None, "measured_time": None}

def image_time_from_headers(headers):
    try:
        return parsedate_to_datetime(headers["last-modified"]).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None

def classify_solar_flux(flux_val):
    if flux_val >= 1e-4:
        return "X-Class (Severe/Catastrophic Storm)", "CRITICAL"
    elif flux_val >= 1e-5:
        return "M-Class (Moderate/Grid Injections)", "HIGH"
    elif flux_val >= 1e-6:
        return "C-Class (Minor Fluctuations)", "MEDIUM"
    return "B-Class or Below (Background/Safe)", "LOW"

def locate_brightest_region(gray):
    """Brightest spot on the solar disc (smoothed so single hot pixels don't win).
    The circular mask keeps out the text labels in the image corners."""
    h, w = gray.shape
    mask = np.zeros_like(gray)
    cv2.circle(mask, (w // 2, h // 2), int(min(h, w) * 0.45), 255, -1)
    blurred = cv2.GaussianBlur(gray, (0, 0), sigmaX=max(1.0, min(h, w) / 100))
    _, _, _, (x, y) = cv2.minMaxLoc(blurred, mask=mask)

    x_pct, y_pct = round(100 * x / w), round(100 * y / h)
    vertical = "Top" if y_pct < 50 else "Bottom"
    horizontal = "Left" if x_pct < 50 else "Right"
    return {
        "quadrant": f"{vertical}-{horizontal}",
        "x_coordinate_percent": x_pct,
        "y_coordinate_percent": y_pct,
        "region_name": "Brightest active region",
    }

NO_LOCALIZATION = {
    "quadrant": "None",
    "x_coordinate_percent": 0,
    "y_coordinate_percent": 0,
    "region_name": "Stable Matrix",
}

def run_prediction(image_bytes: bytes):
    if model_error is not None:
        raise HTTPException(status_code=503, detail=f"AI model unavailable: {model_error}")

    img = cv2.imdecode(np.frombuffer(image_bytes, np.uint8), cv2.IMREAD_GRAYSCALE)
    if img is None:
        raise HTTPException(status_code=400, detail="Could not decode the image.")

    # Same preprocessing as training: 128x128 grayscale scaled to 0-1
    img_resized = cv2.resize(img, (128, 128)).astype(np.float32) / 255.0
    input_tensor = torch.from_numpy(img_resized).unsqueeze(0).unsqueeze(0)

    with torch.no_grad():
        log_flux = model(input_tensor).item()

    real_flux = 10 ** log_flux
    flare_class, risk_level = classify_solar_flux(real_flux)
    localization = locate_brightest_region(img) if risk_level in ["HIGH", "CRITICAL"] else NO_LOCALIZATION

    return {
        "predicted_log_flux": round(log_flux, 4),
        "real_space_flux": real_flux,
        "flare_class": flare_class,
        "risk_level": risk_level,
        "confidence_score": None,
        "anomaly_localization": localization,
    }

# ─── 1. POST: PREDICT FLARE (MANUAL UPLOAD) ──────────────────────────────────
@app.post("/api/v1/ai/flare-prediction", response_model=FlarePredictionResponse)
async def predict_flare(file: UploadFile = File(...)):
    if not file.content_type or not file.content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Uploaded file must be an image.")
    return run_prediction(await file.read())

# ─── 2. POST: PREDICT LIVE (NASA SDO LATEST IMAGE) ───────────────────────────
@app.post("/api/v1/ai/predict-live", response_model=FlarePredictionResponse)
async def predict_live():
    """Runs the CNN only when NASA has published a new image (SDO updates ~every 15 min).
    In between, the cached estimate is returned with NOAA's measured value refreshed."""
    cached = cache.get(LIVE_CACHE_KEY)
    if cached and time.time() - cached.get("_checked_at", 0) < LIVE_RECHECK_SECONDS:
        return {k: v for k, v in cached.items() if not k.startswith("_")}

    async with httpx.AsyncClient() as client:
        if cached:
            try:
                head = await client.head(LIVE_IMAGE_URL, timeout=5.0)
                if head.status_code == 200 and image_time_from_headers(head.headers) == cached.get("image_time"):
                    measured = await fetch_measured_flux(client)
                    fresh = {**cached, **measured, "_checked_at": time.time()}
                    cache.set(LIVE_CACHE_KEY, fresh, 30 * 60)
                    return {k: v for k, v in fresh.items() if not k.startswith("_")}
            except httpx.HTTPError:
                pass  # fall through to a full download

        try:
            response = await client.get(LIVE_IMAGE_URL, timeout=10.0)
            response.raise_for_status()
        except Exception:
            if cached:  # NASA briefly unreachable: serve the last estimate rather than fail
                return {k: v for k, v in cached.items() if not k.startswith("_")}
            raise HTTPException(
                status_code=502,
                detail="Network issue: Cannot fetch the latest NASA SDO image."
            )
        measured = await fetch_measured_flux(client)
    last_image_fetch["time"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    result = {
        **run_prediction(response.content),
        "image_source": LIVE_IMAGE_SOURCE,
        "image_time": image_time_from_headers(response.headers),
        **measured,
    }
    cache.set(LIVE_CACHE_KEY, {**result, "_checked_at": time.time()}, 30 * 60)
    return result

# ─── 3. GET: HEALTH CHECK ────────────────────────────────────────────────────
@app.get("/api/v1/solar/activity")
async def get_solar_activity():
    """Active regions placed on the latest NASA SDO sunspot image, with NOAA flare counts,
    official flare probabilities, and the recent GOES flare list."""
    try:
        return await solar_activity.solar_activity()
    except httpx.HTTPError as err:
        raise HTTPException(status_code=502, detail=f"NOAA data unavailable: {err}") from err


@app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
async def root():
    return {"service": "flare-ai-api", "status": "running", "docs": "/docs", "health": "/health"}


@app.get("/health")
async def health_check():
    return {
        "status": "healthy" if model_error is None else "degraded",
        "service": "flare-ai-api",
        "model_loaded": model_error is None,
        "model_error": model_error,
        "cache": cache.backend(),
        "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sources": [{
            "id": "sdo_aia094",
            "name": "NASA SDO Sun image",
            "refresh_seconds": None,  # fetched on each live prediction
            "last_updated": last_image_fetch["time"],
            "ok": last_image_fetch["time"] is not None,
            "error": None,  # null time + null error = no live prediction run yet
        }],
    }

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
