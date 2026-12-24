"""Phase 1.6 dataset registry, complete dataset manifest and representative samples.

Outputs
  datasets/dataset_registry.json                     which dataset each future module loads (no guessing), with evidence
  datasets/manifests/complete_dataset_manifest.json  every dataset file: provenance, licence, size, sha256, Git status, validation
  datasets/samples/phase16/*.csv|geojson             small samples of the supplementary, derived and scenario datasets

Usage: python scripts/validation/build_registry.py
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

from scripts.common import DATASETS, REPO_ROOT, dataset_dirs, get_logger, read_json, sha256_file, write_json  # noqa: E402

LOG = get_logger("registry")
GIT_SIZE_LIMIT = 10 * 1024 * 1024
OSM = ("OpenStreetMap contributors via OSMnx / Overpass", "https://www.openstreetmap.org/copyright", "ODbL 1.0", "redistributable with attribution and share-alike")
SYNTH = ("TransitIQ synthetic generator", None, "project output; no project licence file yet (road attributes derive from ODbL data)",
         "redistribution terms to be set by the repository owner; ODbL attribution applies to OSM-derived attributes")
DHX = ("DhaTraX v1.0, Zenodo 10.5281/zenodo.22157752", "https://zenodo.org/records/22157752", "CC BY 4.0", "redistributable with attribution")
METEO = ("Open-Meteo historical weather API", "https://open-meteo.com/en/docs/historical-weather-api", "CC BY 4.0", "redistributable with attribution")

# (glob relative to datasets/, category, source tuple, version, command, module)
GROUPS = [
    ("processed/*.parquet", "road_network", OSM, "shared", "python scripts/preprocessing/build_road_network.py", "network / routing"),
    ("processed/*.geojson", "road_network", OSM, "shared", "python scripts/preprocessing/build_road_network.py", "map layer"),
    ("synthetic/*.parquet", "historical_traffic_v1", SYNTH, "v1", "python scripts/prepare_data.py --version v1 --seed 42", "archive"),
    ("synthetic/v2/*.parquet", "historical_traffic_v2", SYNTH, "v2", "python scripts/prepare_data.py --version v2 --seed 42", "archive / comparison"),
    ("synthetic/v2_1/*.parquet", "historical_traffic_v2_1", SYNTH, "v2.1", "python scripts/prepare_data.py --version v2.1 --seed 42", "application / ML / simulation"),
    ("supplementary/hospitals.*", "supplementary_real", OSM, "shared", "python scripts/prepare_supplementary_data.py", "emergency response"),
    ("supplementary/emergency_facilities.*", "supplementary_real", OSM, "shared", "python scripts/prepare_supplementary_data.py", "emergency response"),
    ("supplementary/turn_restrictions.parquet", "supplementary_real", OSM, "shared", "python scripts/prepare_supplementary_data.py", "routing"),
    ("supplementary/traffic_signals.parquet", "supplementary_real", OSM, "shared", "python scripts/prepare_supplementary_data.py", "signals / emergency priority"),
    ("supplementary/weather_dhaka_hourly.parquet", "supplementary_real", METEO, "shared", "python scripts/prepare_supplementary_data.py", "scenario distributions"),
    ("supplementary/emergency_requests.parquet", "scenario_synthetic", SYNTH, "v2.1", "python scripts/prepare_scenarios.py --seed 42", "emergency response"),
    ("supplementary/emergency_vehicle_profiles.json", "scenario_synthetic", SYNTH, "shared", "python scripts/prepare_scenarios.py --seed 42", "emergency response"),
    ("derived/*.parquet", "derived_network", OSM, "v2.1", "python scripts/prepare_supplementary_data.py", "routing / impact / alerts"),
    ("scenarios/*.parquet", "scenario_synthetic", SYNTH, "v2.1", "python scripts/prepare_scenarios.py --seed 42", "scenario runner"),
    ("scenarios/*.json", "scenario_synthetic", SYNTH, "v2.1", "python scripts/prepare_scenarios.py --seed 42", "scenario runner"),
    ("scenarios/pilots/*", "pilot_results", SYNTH, "v2.1", "python scripts/prepare_scenarios.py", "research analytics"),
    ("raw/external/dhatrax/Traffic_Analysis.zip", "calibration_reference_real", DHX, "shared", "python scripts/download/download_external.py", "calibration"),
    ("raw/supplementary/*.json", "raw_download", OSM, "shared", "python scripts/download/download_supplementary.py", "provenance"),
]


def git_files() -> tuple[set, set]:
    def run(*a):
        try:
            return set(subprocess.run(["git", *a], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout.split("\n")) - {""}
        except (OSError, subprocess.CalledProcessError):
            return set()
    return run("ls-files", "datasets"), run("ls-files", "--others", "--ignored", "--exclude-standard", "datasets")


def file_entry(p: Path, cat, src, version, cmd, module, tracked, ignored, validation) -> dict:
    rel = p.relative_to(REPO_ROOT).as_posix()
    md = pq.ParquetFile(p).metadata if p.suffix == ".parquet" else None
    size = p.stat().st_size
    status = "tracked" if rel in tracked else ("local_only_git_ignored" if rel in ignored else ("to_commit" if size <= GIT_SIZE_LIMIT else "local_only_large"))
    raw, url, lic, red = METEO if "open_meteo" in p.name else src
    cfg = {"v1": "config/data_pipeline.yaml", "v2": "config/data_pipeline_v2.yaml", "v2.1": "config/data_pipeline_v2_1.yaml"}.get(version)
    return {"file_name": p.name, "relative_path": rel, "dataset_version": version, "dataset_category": cat,
            "source_type": "observed" if cat.endswith("_real") or cat in ("road_network", "raw_download") else ("derived" if cat == "derived_network" else "synthetic"),
            "source": raw, "source_url": url, "license": lic, "row_count": md.num_rows if md else None, "column_count": md.num_columns if md else None,
            "size_bytes": size, "sha256": sha256_file(p), "generation_command": cmd,
            "generation_parameters": {"config": cfg} if cfg else None, "random_seed": 42 if cat != "road_network" else None,
            "created_at": datetime.fromtimestamp(p.stat().st_mtime, timezone.utc).isoformat(timespec="seconds"),
            "configuration_hash": hashlib.sha256((REPO_ROOT / cfg).read_bytes().replace(b"\r\n", b"\n")).hexdigest() if cfg else None,
            "git_tracking_status": status, "redistribution_status": red, "validation_status": validation.get(version, "see tests/test_phase16_datasets.py"),
            "intended_application_module": module}


def samples() -> list[str]:
    out = DATASETS / "samples" / "phase16"
    out.mkdir(parents=True, exist_ok=True)
    made = []
    for rel, n in [("supplementary/hospitals.parquet", 20), ("supplementary/emergency_facilities.parquet", 20), ("supplementary/turn_restrictions.parquet", 25),
                   ("supplementary/traffic_signals.parquet", 20), ("supplementary/weather_dhaka_hourly.parquet", 48), ("supplementary/emergency_requests.parquet", 30),
                   ("derived/road_adjacency.parquet", 30), ("derived/road_dependencies.parquet", 30), ("derived/road_criticality.parquet", 30),
                   ("derived/alternative_paths.parquet", 20), ("derived/route_overlap.parquet", 20), ("derived/od_connectivity.parquet", 30),
                   ("derived/bottlenecks.parquet", 30), ("derived/hospital_access_mapping.parquet", 30), ("derived/intersection_movements.parquet", 30),
                   ("derived/signal_approaches.parquet", 30), ("derived/congestion_events.parquet", 30), ("derived/congestion_event_targets.parquet", 50),
                   ("scenarios/incident_library.parquet", 30), ("scenarios/diversion_scenarios.parquet", 16), ("scenarios/network_impact_pairs.parquet", 10),
                   ("scenarios/emergency_priority_pairs.parquet", 10), ("scenarios/pilots/network_impact_pilot_results.parquet", 50),
                   ("scenarios/pilots/emergency_probe_pilot.parquet", 20), ("synthetic/v2_1/signal_parameters.parquet", 48)]:
        p = DATASETS / rel
        if not p.exists():
            continue
        df = pq.ParquetFile(p).read_row_group(0).to_pandas().head(n) if p.stat().st_size > 50e6 else pd.read_parquet(p).head(n)
        dst = out / (p.stem + ".csv")
        df.to_csv(dst, index=False, lineterminator="\n")
        made.append(dst.relative_to(REPO_ROOT).as_posix())
    return made


def registry(validation: dict) -> dict:
    cmp = read_json(DATASETS / "calibration" / "comparisons" / "v1_v2_v2_1.json")["versions"] if (DATASETS / "calibration" / "comparisons" / "v1_v2_v2_1.json").exists() else {}
    def g(v, k):
        return cmp.get(v, {}).get(k)
    paths = {v: {"synthetic": dataset_dirs(v)["synthetic"].relative_to(REPO_ROOT).as_posix(), "validation": dataset_dirs(v)["validation"].relative_to(REPO_ROOT).as_posix(),
                 "samples": dataset_dirs(v)["samples"].relative_to(REPO_ROOT).as_posix()} for v in ("v1", "v2", "v2.1")}
    paths["shared"] = {"road_network": "datasets/processed", "supplementary": "datasets/supplementary", "derived": "datasets/derived", "scenarios": "datasets/scenarios",
                       "calibration": "datasets/calibration"}
    return {
        "registry_version": "1.0", "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "decision": "C. Adopt V2.1 with documented limitations",
        "recommended_application_dataset": "v2.1", "recommended_ml_dataset": "v2.1", "recommended_simulation_dataset": "v2.1",
        "simulation_engine": {"module": "scripts/generation/queue_model_v2.py", "config": "config/data_pipeline_v2_1.yaml"},
        "archival_versions": {"v1": "Phase 1 baseline (gridlock deletion rule, no junction delay); kept byte-identical for comparison",
                              "v2": "Phase 1.5 corrected engine, fixed 240 s signal plan; kept unchanged as the V2.1 reference"},
        "dataset_paths": paths,
        "configuration_paths": {"v1": "config/data_pipeline.yaml", "v2": "config/data_pipeline_v2.yaml", "v2.1": "config/data_pipeline_v2_1.yaml"},
        "manifest_paths": {"v1": "datasets/validation/dataset_manifest.json", "v2": "datasets/synthetic/v2/dataset_manifest.json",
                           "v2.1": "datasets/synthetic/v2_1/dataset_manifest.json", "complete": "datasets/manifests/complete_dataset_manifest.json",
                           "dhatrax": "datasets/manifests/dhatrax_manifest.json", "operational_features": "datasets/manifests/operational_features.json",
                           "simulator_features": "datasets/manifests/simulator_features.json"},
        "schema_versions": {"v1": "historical_traffic v1 (35 columns)", "v2": "historical_traffic v2 (49 columns; data_dictionary.json)",
                            "v2.1": "historical_traffic v2 schema + signal_parameters.parquet; data_source = synthetic_queue_model_v2_1"},
        "known_limitations": [
            "All traffic is simulated; calibration uses 3 DhaTraX approaches on 3 days (no independent holdout; leave-one-site-out sensitivity only).",
            "Approach flow on comparable edges is ~15 % of the DhaTraX whole-approach flow (11-18 % per site). The cause is demand, not capacity: "
            "the approaches have 2-6 lanes (median 3) and the synthetic OD demand routes ~10 % of network inflow through them (docs/audits/traffic_flow_audit.md).",
            "Night time-of-day signal plans and all signal timings are assumptions; 51 of 73 controlled approaches are inferred signals.",
            "Demand shape is assumed; demand level is a calibration parameter (65,000 trips/day), not a trip count.",
            "Daytime peak versus midday variation remains weak on most edges.",
            "Emergency evaluation supports a passive probe only; priority effects on other traffic need an active simulation.",
            "Signal-cycle aliasing: 5-min aggregates contain a periodic red-time component and signal phases repeat daily, so synthetic "
            "short-horizon prediction accuracy is optimistic (docs/ml/ml_dataset_readiness.md section 4).",
            "Edge travel time (Little's law) is within ~1 % of vehicle cohort times in steady state but +14 % / -6 % while queues grow / recover.",
            "Only 1 of 25 OSM turn-restriction relations maps to the simulated network (16 unresolved); 6 generator candidate paths use a prohibited turn (flagged).",
            "Synthetic ML accuracy does not establish real-world prediction accuracy.",
        ],
        "selection_reason": {
            "summary": "V2.1 keeps every V2 correction and the V2 daytime calibration, and fixes the night-time behaviour of signal-controlled approaches "
                       "with time-of-day plans, without new failures in conservation, determinism or validation.",
            "evidence": {"calibration_score": {"v2": g("v2", "calibration_score"), "v2.1": g("v2.1", "calibration_score")},
                         "ctrl_ratio_median_night_01_04": {"v2": g("v2", "ctrl_ratio_median_night_01_04"), "v2.1": g("v2.1", "ctrl_ratio_median_night_01_04")},
                         "network_speed_night_01_04": {"v2": g("v2", "network_speed_kph_weekday_night_01_04"), "v2.1": g("v2.1", "network_speed_kph_weekday_night_01_04")},
                         "trip_completion_rate": {"v2": g("v2", "trip_completion_rate"), "v2.1": g("v2.1", "trip_completion_rate")},
                         "deleted_by_gridlock_rule": {"v1": g("v1", "deleted_by_gridlock_rule"), "v2": g("v2", "deleted_by_gridlock_rule"), "v2.1": g("v2.1", "deleted_by_gridlock_rule")}},
            "not_promoted_for_version_number": "the decision rests on the measured night-time correction and unchanged daytime calibration",
            "full_report": "docs/final_calibration_report.md, docs/dataset_v1_v2_v2_1_comparison.md"},
        "validation_summary": validation,
    }


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    tracked, ignored = git_files()
    validation = {}
    for v in ("v2", "v2.1"):
        val = dataset_dirs(v)["validation"]
        items = [c for f in ("traffic_validation.json", "feature_validation.json", "target_validation.json", "split_validation.json") if (val / f).exists()
                 for c in read_json(val / f).get("checks", [])]
        validation[v] = f"{sum(c['passed'] for c in items)}/{len(items)} checks passed ({val.relative_to(REPO_ROOT).as_posix()})" if items else "not validated"
        lk = val / "leakage_report.json"
        if lk.exists():
            ch = read_json(lk)["checks"]
            validation[v] += (f"; leakage checks {sum(x is True for x in ch.values())}/{len(ch)} passed, "
                              f"{sum(isinstance(x, str) for x in ch.values())} handled by exclusion, {sum(x is False for x in ch.values())} failed")
    validation["v1"] = "Phase 1 validation report: datasets/validation/validation_report.json (unchanged)"
    entries, seen = [], set()
    for pat, cat, src, ver, cmd, mod in GROUPS:
        for p in sorted(DATASETS.glob(pat)):
            if p.is_file() and p not in seen:
                seen.add(p)
                entries.append(file_entry(p, cat, src, ver, cmd, mod, tracked, ignored, validation))
    write_json(DATASETS / "manifests" / "complete_dataset_manifest.json", {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "git_size_limit_bytes": GIT_SIZE_LIMIT, "files": entries,
        "local_only": [e["relative_path"] for e in entries if e["git_tracking_status"].startswith("local_only")],
        "note": "local_only files are reproducible with their generation_command; every other file is committed"})
    made = samples()
    write_json(DATASETS / "dataset_registry.json", registry(validation))
    LOG.info("registry written; manifest %d files (%d local-only); %d samples", len(entries),
             sum(e["git_tracking_status"].startswith("local_only") for e in entries), len(made))


if __name__ == "__main__":
    main()
