import math
from datetime import datetime, timezone
from sgp4.api import Satrec, jday

EARTH_RADIUS_KM = 6371.0

def parse_tle_text(text):
    """CelesTrak 3-line TLE text -> list of (name, line1, line2)."""
    lines = [l.rstrip() for l in text.splitlines() if l.strip()]
    entries = []
    for i in range(len(lines) - 2):
        if lines[i + 1].startswith("1 ") and lines[i + 2].startswith("2 ") and not lines[i].startswith(("1 ", "2 ")):
            entries.append((lines[i].strip(), lines[i + 1], lines[i + 2]))
    return entries

def orbit_class(satrec):
    """Orbit regime from mean motion (rev/day) and eccentricity."""
    rev_per_day = satrec.no_kozai * 1440 / (2 * math.pi)
    if satrec.ecco > 0.25:
        return "HEO"
    if rev_per_day <= 1.1:
        return "GEO"
    if rev_per_day < 11.25:  # period > 128 min
        return "MEO"
    return "LEO"

def launch_year(line1):
    """Launch year from the international designator (TLE line 1, cols 10-11)."""
    yy = line1[9:11].strip()
    if not yy.isdigit():
        return None
    yy = int(yy)
    return 1900 + yy if yy >= 57 else 2000 + yy

def gmst_radians(jd_ut1):
    """Greenwich mean sidereal time (IAU 1982), used to rotate TEME into Earth-fixed coordinates."""
    t = (jd_ut1 - 2451545.0) / 36525.0
    seconds = 67310.54841 + (876600 * 3600 + 8640184.812866) * t + 0.093104 * t ** 2 - 6.2e-6 * t ** 3
    return math.radians((seconds % 86400) / 240.0)

def propagate(satrec, when):
    """Sub-satellite point (lat, lng, alt km) at `when`, or None if SGP4 fails (e.g. decayed)."""
    jd, fr = jday(when.year, when.month, when.day, when.hour, when.minute,
                  when.second + when.microsecond / 1e6)
    err, r, _ = satrec.sgp4(jd, fr)
    if err != 0:
        return None
    x, y, z = r
    lng = math.degrees(math.atan2(y, x) - gmst_radians(jd + fr))
    lng = (lng + 180) % 360 - 180
    lat = math.degrees(math.atan2(z, math.hypot(x, y)))
    alt = math.sqrt(x * x + y * y + z * z) - EARTH_RADIUS_KM
    return lat, lng, alt

# Heuristic weights. Not a validated model: each term is a known space-weather
# exposure, scored so the numbers can be explained one by one in risk_factors.
ORBIT_BASE = {"LEO": 20, "MEO": 40, "GEO": 35, "HEO": 40}
ORBIT_REASON = {
    "LEO": "LEO baseline",
    "MEO": "MEO: inside outer radiation belt",
    "GEO": "GEO: surface-charging exposure",
    "HEO": "HEO: crosses radiation belts",
}

def process_satellite_risk(sat, solar_data, when=None):
    """
    Real position + risk score for one satellite.
    sat: dict with name, norad_id, satrec, line1 (from the TLE cache).
    solar_data: metadata with live x_ray_flux and kp_index.
    """
    when = when or datetime.now(timezone.utc)
    position = propagate(sat["satrec"], when)
    if position is None:
        return None
    lat, lng, alt = position

    orbit = orbit_class(sat["satrec"])
    year = launch_year(sat["line1"])
    age = max(0, when.year - year) if year else 0

    meta = solar_data.get("metadata", {})
    flux = meta.get("x_ray_flux", 1e-7)
    kp = meta.get("kp_index", 2.0)

    factors = [(ORBIT_REASON[orbit], ORBIT_BASE[orbit])]

    if flux >= 1e-4:
        factors.append(("X-class X-ray flux", 30))
    elif flux >= 1e-5:
        factors.append(("M-class X-ray flux", 20))
    elif flux >= 1e-6:
        factors.append(("C-class X-ray flux", 8))

    if kp >= 7:
        factors.append((f"Severe geomagnetic storm (Kp {kp})", 25))
    elif kp >= 5:
        factors.append((f"Geomagnetic storm (Kp {kp})", 15))
    elif kp >= 4:
        factors.append((f"Active geomagnetic field (Kp {kp})", 6))

    if orbit == "LEO":
        if abs(lat) >= 60:
            factors.append(("Over auroral/polar zone now", 12))
        if -50 <= lat <= 0 and -90 <= lng <= 40 and alt < 1500:
            factors.append(("Over South Atlantic Anomaly now", 10))

    if age >= 1:
        factors.append((f"Age {age} y (older hardware)", round(min(age, 20) * 0.75, 1)))

    total_risk = round(min(100, max(0, sum(points for _, points in factors))), 1)

    # UI Color and Status Assignment
    if total_risk > 75:
        color, status = "#FF4D4D", "CRITICAL"
        rec = "Shielding: ACTIVE | Mode: SAFE"
    elif total_risk > 45:
        color, status = "#FFD700", "WARNING"
        rec = "Link: REDUNDANT | Status: MONITOR"
    else:
        color, status = "#00FA9A", "NOMINAL"
        rec = "Systems: OPTIMAL | Ops: NORMAL"

    return {
        "name": sat["name"],
        "norad_id": sat["norad_id"],
        "orbit": orbit,
        "lat": round(lat, 4),
        "lng": round(lng, 4),
        "alt": round(alt),
        "age": age,
        "risk_score": total_risk,
        "risk_factors": [{"reason": reason, "points": points} for reason, points in factors],
        "ui_color": color,
        "status": status,
        "recommendation": rec,
        "last_updated": when.strftime("%Y-%m-%d %H:%M:%S")
    }

def make_satrec_entry(name, line1, line2):
    return {
        "name": name,
        "norad_id": int(line1[2:7]),
        "satrec": Satrec.twoline2rv(line1, line2),
        "line1": line1,
        "line2": line2,
    }
