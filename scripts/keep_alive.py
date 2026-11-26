"""Keep the SolarSentinel Render services awake by pinging /health on a schedule.

Render's free plan sleeps a service after ~15 min without traffic, and the next
request then takes 30-60 s. Pinging every 10 min keeps all three warm.

IMPORTANT: Render gives 750 free instance-hours per account per month. Three
services awake 24/7 need ~2,160 h, so run this only around demos/judging
(use --until), or upgrade the services you need always-on.

Usage:
    python scripts/keep_alive.py                       # ping every 10 min, forever
    python scripts/keep_alive.py --once                # single round (for cron jobs)
    python scripts/keep_alive.py --until "2026-11-28 18:00"   # stop at local time
    python scripts/keep_alive.py --interval 5          # minutes between rounds

Standard library only.
"""
from __future__ import annotations

import argparse
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

SERVICES = {
    "flare": "https://solar-sentinel-backend.onrender.com/health",
    "magstorm": "https://solar-sentinel-backend-1.onrender.com/health",
    "satellite": "https://solar-sentinel-backend-2.onrender.com/health",
}
TIMEOUT_S = 90  # a cold start can take ~60 s


def ping(name: str, url: str) -> str:
    started = time.monotonic()
    request = urllib.request.Request(url, headers={"User-Agent": "solar-sentinel-keep-alive"})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
            status = response.status
    except urllib.error.HTTPError as err:
        status = err.code
    except (urllib.error.URLError, TimeoutError) as err:
        return f"{name:<10} FAIL  {err}"
    elapsed = time.monotonic() - started
    flag = "OK  " if status == 200 else "WARN"
    return f"{name:<10} {flag}  HTTP {status}  {elapsed:5.1f}s"


def run_round() -> bool:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    results = [ping(name, url) for name, url in SERVICES.items()]
    print(f"[{stamp}]")
    for line in results:
        print("   " + line)
    sys.stdout.flush()
    return all(" OK " in line for line in results)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--interval", type=float, default=10, help="minutes between rounds (default 10)")
    parser.add_argument("--until", help='stop after this local time, e.g. "2026-11-28 18:00"')
    parser.add_argument("--once", action="store_true", help="run a single round and exit")
    args = parser.parse_args()

    if args.once:
        return 0 if run_round() else 1

    deadline = datetime.strptime(args.until, "%Y-%m-%d %H:%M") if args.until else None
    print(f"Pinging {len(SERVICES)} services every {args.interval:g} min"
          + (f" until {deadline:%Y-%m-%d %H:%M}" if deadline else "") + ". Ctrl+C to stop.")
    try:
        while deadline is None or datetime.now() < deadline:
            run_round()
            time.sleep(args.interval * 60)
    except KeyboardInterrupt:
        print("Stopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
