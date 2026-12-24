"""Download the Dhaka study-area drive network from OpenStreetMap via OSMnx.

Data: (c) OpenStreetMap contributors, available under the Open Database
License (ODbL). See docs/dataset_sources.md.

The script caches Overpass responses (OSMnx cache) and skips the download when
the GraphML file already exists, unless --force is given. Requests are retried
with exponential backoff to respect the public Overpass service.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import RAW_OSM, ensure_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("download_osm")

GRAPHML_PATH = RAW_OSM / "dhaka_network.graphml"
POI_PATH = RAW_OSM / "dhaka_landuse_pois.geojson"
META_PATH = RAW_OSM / "download_metadata.json"

# Features used only to weight synthetic demand zones (never as traffic data).
POI_TAGS = {
    "landuse": ["residential", "commercial", "retail", "industrial"],
    "amenity": ["university", "college", "school", "hospital", "bus_station", "marketplace"],
    "office": True,
    "public_transport": ["station"],
    "railway": ["station"],
    "shop": ["mall", "department_store"],
}


def _configure_osmnx(ox) -> None:
    ox.settings.use_cache = True
    ox.settings.cache_folder = str(RAW_OSM / "cache")
    ox.settings.log_console = False
    ox.settings.requests_timeout = 180
    # Retain tags needed for road attribute estimation.
    extra = ["lanes", "maxspeed", "oneway", "access", "surface", "bridge", "tunnel", "junction",
             "name", "ref", "highway", "service", "motor_vehicle", "lanes:forward", "lanes:backward"]
    ox.settings.useful_tags_way = sorted(set(list(ox.settings.useful_tags_way) + extra))


def _with_retries(fn, retries: int, backoff_s: float, label: str):
    last_exc: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as exc:  # network failures are environment dependent
            last_exc = exc
            wait = backoff_s * (2 ** (attempt - 1))
            LOG.warning("%s failed (attempt %d/%d): %s; retrying in %.0f s", label, attempt, retries, exc, wait)
            time.sleep(wait)
    raise RuntimeError(f"{label} failed after {retries} attempts") from last_exc


def download(force: bool = False, offline: bool = False) -> Path:
    cfg = load_config()["network"]
    ensure_dirs(RAW_OSM)
    if GRAPHML_PATH.exists() and not force:
        LOG.info("GraphML already present at %s; skipping download (use --force to refresh)", GRAPHML_PATH)
        return GRAPHML_PATH
    if offline:
        raise FileNotFoundError(f"--offline given but {GRAPHML_PATH} does not exist")

    import osmnx as ox

    _configure_osmnx(ox)
    center = (cfg["center_lat"], cfg["center_lon"])
    LOG.info("Downloading drive network around %s with dist=%d m", center, cfg["dist_m"])
    graph = _with_retries(
        lambda: ox.graph_from_point(
            center,
            dist=cfg["dist_m"],
            dist_type="bbox",
            network_type=cfg["network_type"],
            simplify=cfg["simplify"],
            retain_all=cfg["retain_all"],
            truncate_by_edge=True,
        ),
        cfg["overpass_max_retries"],
        cfg["overpass_backoff_s"],
        "graph_from_point",
    )
    ox.save_graphml(graph, GRAPHML_PATH)
    LOG.info("Saved %d nodes / %d edges to %s", graph.number_of_nodes(), graph.number_of_edges(), GRAPHML_PATH)

    poi_count = None
    try:
        pois = _with_retries(
            lambda: ox.features_from_point(center, tags=POI_TAGS, dist=cfg["dist_m"]),
            cfg["overpass_max_retries"],
            cfg["overpass_backoff_s"],
            "features_from_point",
        )
        keep = [c for c in ["geometry", "landuse", "amenity", "office", "public_transport", "railway", "shop", "name"] if c in pois.columns]
        pois = pois[keep].reset_index()
        pois["geometry"] = pois.geometry.representative_point()
        for col in pois.columns:
            if col != "geometry" and pois[col].dtype == object:
                pois[col] = pois[col].astype("string")
        pois.to_file(POI_PATH, driver="GeoJSON")
        poi_count = len(pois)
        LOG.info("Saved %d land-use / POI features to %s", poi_count, POI_PATH)
    except Exception as exc:  # demand zones fall back to uniform weights
        LOG.warning("POI download failed; demand zones will use uniform weights: %s", exc)

    write_json(META_PATH, {
        "source": "OpenStreetMap via Overpass API (OSMnx)",
        "license": "ODbL 1.0 - (c) OpenStreetMap contributors",
        "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "osmnx_version": ox.__version__,
        "center_lat_lon": list(center),
        "dist_m": cfg["dist_m"],
        "dist_type": "bbox",
        "network_type": cfg["network_type"],
        "simplify": cfg["simplify"],
        "retain_all": cfg["retain_all"],
        "nodes": graph.number_of_nodes(),
        "edges": graph.number_of_edges(),
        "poi_features": poi_count,
    })
    return GRAPHML_PATH


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="re-download even if the GraphML exists")
    parser.add_argument("--offline", action="store_true", help="fail instead of downloading")
    args = parser.parse_args()
    download(force=args.force, offline=args.offline)


if __name__ == "__main__":
    main()
