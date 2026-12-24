"""Create representative CSV samples and the dataset manifest (with SHA-256).

Outputs: datasets/samples/*.csv and datasets/validation/dataset_manifest.json
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, REPO_ROOT, SAMPLES, SYNTHETIC, VALIDATION, ensure_dirs, get_logger, read_json, rel, sha256_file, write_json  # noqa: E402

LOG = get_logger("manifest")
GIT_SIZE_LIMIT = 10 * 1024 * 1024  # files above 10 MB stay local (reproducible via scripts)

OSM = {"source": "OpenStreetMap contributors via Overpass API (OSMnx)", "url": "https://www.openstreetmap.org/copyright",
       "license": "ODbL 1.0", "classification": "real_geographic"}
OSM_DERIVED = {**OSM, "classification": "real_geographic_with_estimated_attributes"}
SYN = {"source": "TransitIQ synthetic queue model (scripts/generation)", "url": None,
       "license": "Project output; derived from ODbL data where road attributes are included", "classification": "synthetic"}
DHATRAX = {"source": "DhaTraX, Protim Roy & Enam (2026), Zenodo", "url": "https://doi.org/10.5281/zenodo.22157752",
           "license": "CC BY 4.0", "classification": "real_observed"}

CMD_NET = "python scripts/preprocessing/build_road_network.py"
CMD_GEN = "python scripts/generation/generate_traffic.py --seed 42"
CMD_FEAT = "python scripts/preprocessing/build_features.py"

FILES: dict[str, dict] = {
    "datasets/raw/osm/dhaka_network.graphml": {**OSM, "type": "GraphML directed multigraph", "command": "python scripts/download/download_osm_network.py"},
    "datasets/raw/osm/dhaka_landuse_pois.geojson": {**OSM, "type": "GeoJSON points", "command": "python scripts/download/download_osm_network.py"},
    "datasets/raw/external/dhatrax/Traffic_Analysis/combined_traffic_5min.csv": {**DHATRAX, "type": "CSV", "command": "python scripts/download/download_external.py"},
    "datasets/raw/external/dhatrax/Traffic_Analysis.zip": {**DHATRAX, "type": "ZIP of CSV/JSON", "command": "python scripts/download/download_external.py"},
    "datasets/processed/road_edges.parquet": {**OSM_DERIVED, "type": "GeoParquet", "command": CMD_NET},
    "datasets/processed/road_nodes.parquet": {**OSM, "type": "GeoParquet", "command": CMD_NET},
    "datasets/processed/road_edges.geojson": {**OSM_DERIVED, "type": "GeoJSON", "command": CMD_NET},
    "datasets/processed/road_nodes.geojson": {**OSM, "type": "GeoJSON", "command": CMD_NET},
    "datasets/processed/sim_edges.geojson": {**OSM_DERIVED, "type": "GeoJSON", "command": CMD_NET},
    "datasets/processed/road_capacity.parquet": {**OSM_DERIVED, "classification": "derived_estimated_attributes", "type": "Parquet", "command": CMD_NET},
    "datasets/processed/road_network_metadata.json": {**OSM_DERIVED, "classification": "derived", "type": "JSON", "command": CMD_NET},
    "datasets/synthetic/historical_traffic.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/od_demand.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/incidents.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/network_state.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/demand_zones.parquet": {**SYN, "classification": "synthetic_from_real_osm_poi_counts", "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/demand_events.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/candidate_paths.parquet": {**SYN, "classification": "derived", "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/weather.parquet": {**SYN, "type": "Parquet", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/generation_metadata.json": {**SYN, "classification": "metadata", "type": "JSON", "command": CMD_GEN, "seed": 42},
    "datasets/synthetic/traffic_features.parquet": {**SYN, "classification": "derived_from_synthetic", "type": "Parquet", "command": CMD_FEAT, "seed": 42},
    "datasets/synthetic/traffic_targets.parquet": {**SYN, "classification": "derived_from_synthetic", "type": "Parquet", "command": CMD_FEAT, "seed": 42},
    "datasets/synthetic/split_manifest.json": {**SYN, "classification": "metadata", "type": "JSON", "command": CMD_FEAT, "seed": 42},
}


def make_samples() -> dict[str, dict]:
    ensure_dirs(SAMPLES)
    out: dict[str, dict] = {}
    pf = pq.ParquetFile(SYNTHETIC / "historical_traffic.parquet")
    day = pf.read_row_group(0).to_pandas()
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet").drop(columns="geometry")
    sim_ids = edges.loc[edges["in_sim_subnetwork"], "road_id"].head(25).tolist()
    sample = day[day["road_id"].isin(sim_ids) & day["hour"].isin([3, 8, 9, 13, 18])]
    samples = {
        "datasets/samples/historical_traffic_sample.csv": sample,
        "datasets/samples/road_edges_sample.csv": edges[edges["in_sim_subnetwork"]].head(200),
        "datasets/samples/demand_sample.csv": pd.read_parquet(SYNTHETIC / "od_demand.parquet").head(3000),
        "datasets/samples/incidents_sample.csv": pd.read_parquet(SYNTHETIC / "incidents.parquet"),
        "datasets/samples/demand_zones.csv": pd.read_parquet(SYNTHETIC / "demand_zones.parquet"),
        "datasets/samples/features_sample.csv": pq.ParquetFile(SYNTHETIC / "traffic_features.parquet").read_row_group(5).to_pandas().query("road_id in @sim_ids").iloc[::6],
        "datasets/samples/targets_sample.csv": pq.ParquetFile(SYNTHETIC / "traffic_targets.parquet").read_row_group(5).to_pandas().query("road_id in @sim_ids").iloc[::6],
    }
    for path, df in samples.items():
        df.to_csv(REPO_ROOT / path, index=False, lineterminator="\n")
        meta = {**SYN, "type": "CSV sample", "command": "python scripts/validation/build_manifest.py", "seed": 42}
        if "road_edges" in path:
            meta = {**OSM_DERIVED, "type": "CSV sample", "command": "python scripts/validation/build_manifest.py"}
        out[path] = meta
    return out


def describe(path: Path, meta: dict) -> dict:
    rows = cols = None
    if path.suffix == ".parquet":
        md = pq.ParquetFile(path).metadata
        rows, cols = md.num_rows, md.num_columns
    elif path.suffix == ".csv":
        df = pd.read_csv(path, nrows=0)
        cols = len(df.columns)
        with path.open("rb") as fh:
            rows = sum(1 for _ in fh) - 1
    size = path.stat().st_size
    committed = size <= GIT_SIZE_LIMIT and not rel(path).startswith("datasets/raw/osm/cache")
    return {
        "file_name": path.name, "relative_path": rel(path), "data_type": meta["type"], "source": meta["source"],
        "original_url": meta.get("url"), "license": meta["license"],
        "retrieved_or_generated_utc": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(timespec="seconds"),
        "record_count": rows, "column_count": cols, "file_size_bytes": size, "sha256": sha256_file(path),
        "data_classification": meta["classification"], "generation_command": meta.get("command"), "random_seed": meta.get("seed"),
        "committed_to_git": committed,
        "exclusion_reason": None if committed else f"larger than {GIT_SIZE_LIMIT // (1024 * 1024)} MB; reproducible with the generation command",
    }


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    files = dict(FILES)
    files.update(make_samples())
    for p in sorted((SAMPLES / "scenarios").glob("*.csv")):
        files[rel(p)] = {**SYN, "type": "CSV scenario smoke-run sample", "command": "python scripts/generation/generate_scenarios.py --smoke-run", "seed": 42}
    entries = []
    for relpath, meta in files.items():
        path = REPO_ROOT / relpath
        if not path.exists():
            LOG.warning("missing %s", relpath)
            continue
        entries.append(describe(path, meta))
    gitignored = [e for e in entries if not e["committed_to_git"]]
    write_json(VALIDATION / "dataset_manifest.json", {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "classification_legend": {
            "real_observed": "measured traffic observations (third-party)",
            "real_geographic": "OpenStreetMap geometry and tags",
            "real_geographic_with_estimated_attributes": "OSM geometry with estimated lanes/speed/capacity",
            "derived*": "computed from other files", "synthetic*": "simulated by TransitIQ - not observations",
        },
        "files": entries,
        "local_only_files": [e["relative_path"] for e in gitignored],
    })
    LOG.info("Manifest: %d files (%d local-only)", len(entries), len(gitignored))


if __name__ == "__main__":
    main()
