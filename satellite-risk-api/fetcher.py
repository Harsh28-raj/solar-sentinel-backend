import requests
from datetime import datetime

NOAA_KP_URL = "https://services.swpc.noaa.gov/products/noaa-planetary-k-index.json"
DEFAULT_KP = 2.0

def fetch_kp_index():
    """Latest planetary Kp from NOAA SWPC. Returns (kp, is_live)."""
    try:
        response = requests.get(NOAA_KP_URL, timeout=5)
        response.raise_for_status()
        # Current format is a list of dicts ({"Kp": 2.33}); older one was header row + lists
        for entry in reversed(response.json()):
            if isinstance(entry, dict):
                for key in ["Kp", "kp", "kp_index"]:
                    if entry.get(key) is not None:
                        return round(float(entry[key]), 1), True
            elif isinstance(entry, list) and len(entry) > 1:
                try:
                    return round(float(entry[1]), 1), True
                except (ValueError, TypeError):
                    continue
    except Exception:
        pass
    return DEFAULT_KP, False

NOAA_PROTON_URL = "https://services.swpc.noaa.gov/json/goes/primary/integral-protons-6-hour.json"
DEFAULT_PROTON_FLUX = 0.1  # typical quiet-time background, used only if NOAA is unreachable

def fetch_proton_flux():
    """Latest GOES >=10 MeV integral proton flux (pfu) from NOAA SWPC. Returns (flux, is_live)."""
    try:
        response = requests.get(NOAA_PROTON_URL, timeout=5)
        response.raise_for_status()
        data = [r for r in response.json() if r.get('energy') == '>=10 MeV' and r.get('flux') is not None]
        if data:
            return float(f"{data[-1]['flux']:.3g}"), True
    except Exception:
        pass
    return DEFAULT_PROTON_FLUX, False

def radiation_storm_scale(proton_flux):
    """NOAA S-scale: S1 at 10 pfu, each level 10x higher, up to S5 at 100,000 pfu."""
    for threshold, scale in [(1e5, 5), (1e4, 4), (1e3, 3), (1e2, 2), (10, 1)]:
        if proton_flux >= threshold:
            return scale
    return 0

def fetch_nasa_solar_data():
    """
    NASA/NOAA SWPC se live solar flux data fetch karta hai.
    Format wahi hai jo tune pehle finalize kiya tha.
    """
    try:
        # NOAA/SWPC real-time GOES x-ray flux (the old xrays-5-minute.json URL now returns 404)
        url = "https://services.swpc.noaa.gov/json/goes/primary/xrays-6-hour.json"
        response = requests.get(url, timeout=5)

        # Default values agar API thoda ajeeb behave kare
        flux_value = 3.90817120887732e-07
        flare_class = "Quiet/Baseline"
        alert_status = "Nominal"
        is_live = False

        if response.status_code == 200:
            # Feed mein do energy bands hain; flare class sirf 0.1-0.8nm (long band) pe define hoti hai
            data = [r for r in response.json() if r.get('energy') == '0.1-0.8nm' and r.get('flux') is not None]
            if data:
                # Latest observation flux uthao
                latest_entry = data[-1]
                flux_value = latest_entry['flux']
                is_live = True

                # Flare classification based on flux
                if flux_value >= 1e-4:
                    flare_class = "X-Class (Extreme)"
                    alert_status = "CRITICAL"
                elif flux_value >= 1e-5:
                    flare_class = "M-Class (Moderate)"
                    alert_status = "WARNING"
                elif flux_value >= 1e-6:
                    flare_class = "C-Class (Small)"
                    alert_status = "ACTIVE"
                else:
                    flare_class = "Quiet/Baseline"
                    alert_status = "Nominal"

        kp, kp_live = fetch_kp_index()
        protons, protons_live = fetch_proton_flux()
        return {
            "metadata": {
                "timestamp": "Live",
                "flare_class": flare_class,
                "x_ray_flux": flux_value,
                "kp_index": kp,
                "kp_live": kp_live,
                "proton_flux": protons,
                "proton_live": protons_live,
                "radiation_storm_scale": radiation_storm_scale(protons),
                "global_alert": alert_status,
                "live": is_live
            }
        }

    except Exception as e:
        # Agar Internet ya API down ho, toh ye wala data jayega
        kp, kp_live = fetch_kp_index()
        protons, protons_live = fetch_proton_flux()
        return {
            "metadata": {
                "timestamp": "Live",
                "flare_class": "Quiet/Baseline",
                "x_ray_flux": 3.90817120887732e-07,
                "kp_index": kp,
                "kp_live": kp_live,
                "proton_flux": protons,
                "proton_live": protons_live,
                "radiation_storm_scale": radiation_storm_scale(protons),
                "global_alert": "Nominal",
                "live": False
            }
        }

# Testing ke liye (optional)
if __name__ == "__main__":
    print(fetch_nasa_solar_data())
