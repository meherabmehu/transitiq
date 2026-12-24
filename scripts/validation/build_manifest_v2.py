"""V2 samples, machine-readable data dictionary and dataset manifest (SHA-256).

Outputs: datasets/samples/v2/*.csv
         datasets/synthetic/v2/data_dictionary.json
         datasets/synthetic/v2/dataset_manifest.json
Usage: python scripts/validation/build_manifest_v2.py [--version v2|v2.1]
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import REPO_ROOT, dataset_dirs, get_logger, read_json, rel, sha256_file, write_json  # noqa: E402
from scripts.validation.build_manifest import DHATRAX, GIT_SIZE_LIMIT, OSM_DERIVED, SYN  # noqa: E402

LOG = get_logger("manifest_v2")
VERSION = "v2"
D = dataset_dirs(VERSION)
SYN_DIR, SAMPLES = D["synthetic"], D["samples"]
GEN = "python scripts/generation/generate_traffic.py --version v2 --seed 42"
FEAT = "python scripts/preprocessing/build_features.py --version v2"
SYN2 = {**SYN, "source": "TransitIQ synthetic queue model V2 (scripts/generation/queue_model_v2.py)"}

# column -> (kind, unit, description); kinds: key, static, observable, ground_truth (simulator-internal), context, calendar, quality, provenance
TRAFFIC_COLUMNS = {
    "timestamp": ("key", "Asia/Dhaka", "interval start (5 min)"),
    "road_id": ("key", None, "directed edge id source_target_key"),
    "source_node": ("key", None, "OSM node id"), "target_node": ("key", None, "OSM node id"), "edge_key": ("key", None, "OSMnx parallel-edge key"),
    "road_type": ("static", None, "OSM highway class"), "length_m": ("static", "m", "edge length"), "lanes": ("static", "lanes", "directional lanes (OSM or class default)"),
    "free_flow_speed_kph": ("static", "km/h", "estimated free-flow speed"),
    "capacity_vph": ("static", "veh/h", "V2 average capacity: saturation flow x lanes x green ratio (signals) or x factor (unsignalized / midblock)"),
    "free_flow_time_sec": ("static", "s", "length / free-flow speed"),
    "effective_capacity_vph": ("context", "veh/h", "capacity x incident multiplier x rain multiplier; 0 when closed"),
    "vehicle_count_5min": ("observable", "vehicles", "counted outflow with 5 % noise; null when missing"),
    "flow_vph": ("observable", "veh/h", "vehicle_count_5min x 12"),
    "avg_speed_kph": ("observable", "km/h", "true_speed_kph with 3 % noise, capped at 1.1 x free-flow; null when missing or closed"),
    "travel_time_sec": ("observable", "s", "length / avg_speed_kph x 3.6"),
    "volume_capacity_ratio": ("observable", "-", "flow_vph / effective_capacity_vph"),
    "queue_length_vehicles": ("observable", "vehicles", "queued vehicles at interval end (no noise: privileged, see feature_leakage_audit.md)"),
    "congestion_level": ("observable", "0-3", "V1 four-level label of the observed speed ratio (kept for comparability)"),
    "inflow_5min": ("ground_truth", "vehicles", "vehicles entering the edge"), "outflow_5min": ("ground_truth", "vehicles", "vehicles leaving the edge"),
    "occupancy_start_vehicles": ("ground_truth", "vehicles", "stock at interval start"), "running_vehicles": ("ground_truth", "vehicles", "running stock at interval end"),
    "true_queue_vehicles": ("ground_truth", "vehicles", "queued stock at interval end"),
    "hour": ("calendar", "h", ""), "minute": ("calendar", "min", ""), "day_of_week": ("calendar", "0=Monday", ""), "is_weekend": ("calendar", None, "Friday / Saturday"),
    "is_peak_hour": ("calendar", None, "08-11 and 16-20"),
    "rain_intensity": ("context", "mm/h", "synthetic network-wide rain"), "incident_active": ("context", None, "synthetic incident on this edge"),
    "incident_type": ("context", None, ""), "road_closed": ("context", None, "edge closed by an incident"),
    "data_quality_flag": ("quality", None, "ok | missing_random | sensor_outage | road_closed"),
    "data_source": ("provenance", None, "synthetic_queue_model_v2"), "simulation_seed": ("provenance", None, ""), "scenario_id": ("provenance", None, ""),
    "observation_age_intervals": ("observable", "intervals", "intervals since the last valid observation (0 = observed now); carried across days"),
    "true_speed_kph": ("ground_truth", "km/h", "length / true_travel_time_sec x 3.6 (experienced space-mean speed)"),
    "true_travel_time_sec": ("ground_truth", "s", "Little's-law travel time: (mean occupancy x interval + prior) / (outflow + 1)"),
    "running_time_sec": ("ground_truth", "s", "density-dependent running time component"),
    "signal_delay_sec": ("ground_truth", "s", "uniform signal delay component (Webster d1, capped); reporting decomposition"),
    "queue_delay_sec": ("ground_truth", "s", "remaining queue / spillback delay; running + signal + queue = true travel time"),
    "true_travel_time_index": ("ground_truth", "-", "true_travel_time_sec / free_flow_time_sec"),
    "true_standstill": ("ground_truth", None, "edge >= 90 % full and discharging < 10 % of capacity during the interval"),
    "true_congestion_class": ("ground_truth", None, "five-class label of the true speed ratio, or closed"),
    "congestion_class": ("observable", None, "free >= 0.75 > light >= 0.50 > moderate >= 0.30 > heavy >= 0.15 > severe (or standstill); closed; unknown (missing)"),
    "is_junction_connector": ("static", None, "edge < 25 m: junction-internal, zero storage"),
    "control_type": ("static", None, "signalized (OSM tag) | potentially_signalized (inferred) | unsignalized | midblock | junction_connector"),
}


def samples() -> dict[str, dict]:
    SAMPLES.mkdir(parents=True, exist_ok=True)
    day = pq.ParquetFile(SYN_DIR / "historical_traffic.parquet").read_row_group(1).to_pandas()
    ids = sorted(day["road_id"].unique())[:25]
    out = {}
    tables = {
        "historical_traffic_sample.csv": day[day["road_id"].isin(ids) & day["hour"].isin([3, 8, 9, 13, 18])],
        "road_attributes_v2.csv": pd.read_parquet(SYN_DIR / "road_attributes_v2.parquet"),
        "features_sample.csv": pq.ParquetFile(SYN_DIR / "traffic_features.parquet").read_row_group(5).to_pandas().query("road_id in @ids").iloc[::6],
        "targets_sample.csv": pq.ParquetFile(SYN_DIR / "traffic_targets.parquet").read_row_group(5).to_pandas().query("road_id in @ids").iloc[::6],
        "incidents_sample.csv": pd.read_parquet(SYN_DIR / "incidents.parquet"),
    }
    for name, df in tables.items():
        p = SAMPLES / name
        df.to_csv(p, index=False, lineterminator="\n")
        out[rel(p)] = {**(OSM_DERIVED if name.startswith("road_") else SYN2), "type": "CSV sample", "command": "python scripts/validation/build_manifest_v2.py", "seed": 42}
    return out


def data_dictionary() -> dict:
    split = read_json(SYN_DIR / "split_manifest.json")
    fs = pq.read_schema(SYN_DIR / "traffic_features.parquet")
    ts = pq.read_schema(SYN_DIR / "traffic_targets.parquet")
    hs = pq.read_schema(SYN_DIR / "historical_traffic.parquet")
    missing = [c for c in hs.names if c not in TRAFFIC_COLUMNS]
    if missing:
        raise ValueError(f"undocumented columns: {missing}")
    return {
        "dataset_version": VERSION, "label": f"SYNTHETIC - simulated by the TransitIQ {VERSION.upper()} queue model; not observed Dhaka traffic",
        "units": {"length": "m", "speed": "km/h", "time": "s", "flow": "veh/h", "counts": "vehicles per 5-min interval", "rain": "mm/h"},
        "historical_traffic": {c: {"type": str(hs.field(c).type), "kind": k, "unit": u, "description": d} for c, (k, u, d) in TRAFFIC_COLUMNS.items() if c in hs.names},
        "traffic_features": {c: str(fs.field(c).type) for c in fs.names},
        "traffic_targets": {c: str(ts.field(c).type) for c in ts.names},
        "derived_targets": split.get("derived_targets", {}),
        "excluded_from_features": split["excluded_simulator_internal_columns"],
        "human_readable": "docs/data_dictionary.md (section V2)",
    }


PIPELINE_SOURCES = ["scripts/common.py", "scripts/generation/generate_traffic.py", "scripts/generation/queue_model_v2.py",
                    "scripts/generation/network_model.py", "scripts/generation/demand.py", "scripts/generation/queue_model.py", "scripts/preprocessing/build_features.py",
                    "scripts/validation/build_manifest_v2.py", "config/data_pipeline.yaml", "config/data_pipeline_v2.yaml", "config/data_pipeline_v2_1.yaml"]


def code_provenance() -> dict:
    """Git revision of the code and SHA-256 of the pipeline sources (line endings normalised to LF, as stored in Git)."""
    def git(*args: str) -> str | None:
        try:
            return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            return None
    srcs = [s for s in PIPELINE_SOURCES if (REPO_ROOT / s).exists()]
    dirty = git("status", "--porcelain", "--", *srcs)
    return {"code_revision": git("rev-parse", "HEAD"), "pipeline_sources_match_revision": dirty == "" if dirty is not None else None,
            "pipeline_source_sha256_lf": {s: hashlib.sha256((REPO_ROOT / s).read_bytes().replace(b"\r\n", b"\n")).hexdigest() for s in srcs}}


def set_version(version: str) -> None:
    global VERSION, D, SYN_DIR, SAMPLES, GEN, FEAT, SYN2
    VERSION, D = version, dataset_dirs(version)
    SYN_DIR, SAMPLES = D["synthetic"], D["samples"]
    GEN = f"python scripts/generation/generate_traffic.py --version {version} --seed 42"
    FEAT = f"python scripts/preprocessing/build_features.py --version {version}"
    SYN2 = {**SYN, "source": f"TransitIQ synthetic queue model {version.upper()} (scripts/generation/queue_model_v2.py)"}
    TRAFFIC_COLUMNS["data_source"] = ("provenance", None, "synthetic_queue_model_" + version.replace(".", "_"))


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2", choices=["v2", "v2.1"])
    set_version(p.parse_args().version)
    write_json(SYN_DIR / "data_dictionary.json", data_dictionary())
    files = {rel(p): {**SYN2, "type": p.suffix.lstrip(".").upper(), "command": FEAT if p.stem.startswith(("traffic_", "split_")) else GEN, "seed": 42}
             for p in sorted(SYN_DIR.iterdir()) if p.is_file() and p.name != "dataset_manifest.json"}
    files.update(samples())
    files["datasets/calibration/dhatrax_summary.json"] = {**DHATRAX, "classification": "derived_from_real_observed", "type": "JSON", "command": "python scripts/diagnostics/dhatrax_analysis.py"}
    files["datasets/calibration/selected/selected_configuration.json"] = {**SYN2, "classification": "calibration_result", "type": "JSON", "command": "python scripts/diagnostics/calibration_experiments.py"}
    entries = []
    for r, meta in files.items():
        p = REPO_ROOT / r
        if not p.exists():
            LOG.warning("missing %s", r)
            continue
        md = pq.ParquetFile(p).metadata if p.suffix == ".parquet" else None
        size = p.stat().st_size
        ignored = r in {f"{SYN_DIR.relative_to(REPO_ROOT).as_posix()}/{n}" for n in ("historical_traffic.parquet", "traffic_features.parquet", "traffic_targets.parquet", "operational_features.parquet")}
        entries.append({"relative_path": r, "data_type": meta["type"], "source": meta["source"], "license": meta["license"], "original_url": meta.get("url"),
                        "data_classification": meta["classification"], "record_count": md.num_rows if md else None, "column_count": md.num_columns if md else None,
                        "file_size_bytes": size, "sha256": sha256_file(p), "generation_command": meta.get("command"), "random_seed": meta.get("seed"),
                        "committed_to_git": not ignored and size <= GIT_SIZE_LIMIT,
                        "exclusion_reason": "large; reproducible with the generation command" if (ignored or size > GIT_SIZE_LIMIT) else None})
    gc = read_json(SYN_DIR / "generation_config.json")
    write_json(SYN_DIR / "dataset_manifest.json", {
        "dataset_version": VERSION, "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "config_sha256": gc["config_sha256"], "reproduce": f"python scripts/prepare_data.py --version {VERSION} --seed 42",
        "data_generated_utc": read_json(SYN_DIR / "generation_metadata.json").get("generated_utc"), **code_provenance(),
        "files": entries, "local_only_files": [e["relative_path"] for e in entries if not e["committed_to_git"]],
    })
    LOG.info("%s manifest: %d files", VERSION, len(entries))


if __name__ == "__main__":
    main()
