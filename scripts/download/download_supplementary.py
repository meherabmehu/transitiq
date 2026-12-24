"""Download the Phase 1.6 supplementary real data (cached; re-runs are offline).

* OpenStreetMap via the Overpass API (ODbL 1.0, (c) OpenStreetMap contributors):
  - health and emergency facilities (hospital, clinic, ambulance station, fire station, police),
  - turn-restriction relations with their member ways and via nodes,
  - traffic-signal nodes.
* Open-Meteo Historical Weather API (CC BY 4.0; ERA5-based reanalysis, i.e. modelled, not a rain gauge):
  hourly precipitation, weather code and temperature for central Dhaka.

Outputs: datasets/raw/supplementary/{osm_facilities,osm_restrictions,osm_signals}.json, open_meteo_dhaka_*.json,
download_metadata.json. Usage: python scripts/download/download_supplementary.py [--force] [--offline]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, get_logger, sha256_file, write_json  # noqa: E402

LOG = get_logger("download_supplementary")
OUT = DATASETS / "raw" / "supplementary"
OVERPASS = "https://overpass-api.de/api/interpreter"
# Simulation box [23.752, 23.786, 90.360, 90.410] plus about 1.3 km, covering the full downloaded road graph.
BBOX = (23.740, 90.345, 23.815, 90.425)  # south, west, north, east
WEATHER_WINDOWS = {"open_meteo_dhaka_2026_09.json": ("2026-09-01", "2026-09-30"),
                   "open_meteo_dhaka_2025_monsoon.json": ("2025-06-01", "2025-10-31")}
QUERIES = {
    "osm_facilities.json": """
        [out:json][timeout:120];
        (
          nwr["amenity"~"^(hospital|clinic|fire_station|police)$"]({b});
          nwr["healthcare"~"^(hospital|clinic)$"]({b});
          nwr["emergency"="ambulance_station"]({b});
        );
        out center tags;""",
    "osm_restrictions.json": """
        [out:json][timeout:120];
        relation["type"~"^restriction"]({b});
        out body;""",
    "osm_signals.json": """
        [out:json][timeout:120];
        (
          node["highway"="traffic_signals"]({b});
          node["crossing"="traffic_signals"]({b});
        );
        out body;""",
}


def overpass(query: str, retries: int = 4, backoff_s: float = 20.0) -> dict:
    for k in range(retries):
        try:
            r = requests.post(OVERPASS, data={"data": query}, timeout=180, headers={"User-Agent": "transitiq-research/1.0"})
            if r.status_code == 200:
                return r.json()
            LOG.warning("Overpass HTTP %s (attempt %d)", r.status_code, k + 1)
        except requests.RequestException as exc:
            LOG.warning("Overpass error %s (attempt %d)", exc, k + 1)
        time.sleep(backoff_s * (k + 1))
    raise RuntimeError("Overpass request failed")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--force", action="store_true")
    p.add_argument("--offline", action="store_true", help="never download; fail if a file is missing")
    a = p.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    meta_path = OUT / "download_metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {"files": {}}
    b = ",".join(str(x) for x in BBOX)
    for name, q in QUERIES.items():
        path = OUT / name
        if path.exists() and not a.force:
            LOG.info("cached %s", name)
            continue
        if a.offline:
            raise SystemExit(f"{name} missing and --offline given")
        data = overpass(q.format(b=b))
        write_json(path, data)
        meta["files"][name] = {"source": "OpenStreetMap via Overpass API", "endpoint": OVERPASS, "query": " ".join(q.format(b=b).split()),
                               "license": "ODbL 1.0, (c) OpenStreetMap contributors", "elements": len(data.get("elements", [])),
                               "osm_base_timestamp": data.get("osm3s", {}).get("timestamp_osm_base"),
                               "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        LOG.info("%s: %d elements", name, len(data.get("elements", [])))
        time.sleep(5)
    for name, (d0, d1) in WEATHER_WINDOWS.items():
        path = OUT / name
        if path.exists() and not a.force:
            LOG.info("cached %s", name)
            continue
        if a.offline:
            raise SystemExit(f"{name} missing and --offline given")
        url = ("https://archive-api.open-meteo.com/v1/archive?latitude=23.77&longitude=90.38"
               f"&start_date={d0}&end_date={d1}&hourly=precipitation,rain,weather_code,temperature_2m&timezone=Asia%2FDhaka")
        r = requests.get(url, timeout=120, headers={"User-Agent": "transitiq-research/1.0"})
        r.raise_for_status()
        write_json(path, r.json())
        meta["files"][name] = {"source": "Open-Meteo Historical Weather API (ERA5-based reanalysis; modelled, not a gauge)",
                               "url": url, "license": "CC BY 4.0 (Open-Meteo)", "point": [23.77, 90.38], "window": [d0, d1],
                               "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        LOG.info("%s downloaded", name)
    for name in meta["files"]:
        if (OUT / name).exists():
            meta["files"][name]["sha256"] = sha256_file(OUT / name)
    meta["bbox_south_west_north_east"] = list(BBOX)
    write_json(meta_path, meta)


if __name__ == "__main__":
    main()
