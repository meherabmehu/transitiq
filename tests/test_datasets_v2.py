"""Integration tests on the V2 dataset and on dataset versioning (skipped when the files are absent)."""

import hashlib
import json

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from scripts.common import DATASETS, REPO_ROOT, dataset_dirs, load_config, read_json, sha256_file

V2 = dataset_dirs("v2")


def need(path):
    if not path.exists():
        pytest.skip(f"{path} not generated")
    return path


def test_v1_files_unchanged_against_baseline_manifest():
    man = read_json(need(DATASETS / "manifests" / "v1_baseline_manifest.json"))
    checked = 0
    for r in man["files"]:
        p = REPO_ROOT / r["relative_path"]
        if not p.exists():
            continue  # large local-only files may be absent on a fresh clone
        assert sha256_file(p) == r["sha256"], r["relative_path"]
        checked += 1
    assert checked > 0


def test_v2_generation_config_is_versioned_and_hashed():
    gc = read_json(need(V2["synthetic"] / "generation_config.json"))
    assert gc["dataset_version"] == "v2"
    canon = json.dumps(gc["config"], sort_keys=True, default=str).encode()
    assert hashlib.sha256(canon).hexdigest() == gc["config_sha256"]
    cur = load_config(version="v2")
    assert gc["config"]["demand"]["base_daily_trips"] == cur["demand"]["base_daily_trips"]
    assert gc["config"]["junctions"]["cycle_s"] == cur["junctions"]["cycle_s"]


def test_v2_manifest_checksums_match_files():
    man = read_json(need(V2["synthetic"] / "dataset_manifest.json"))
    for e in man["files"]:
        p = REPO_ROOT / e["relative_path"]
        if p.exists() and p.stat().st_size < 50_000_000:
            assert sha256_file(p) == e["sha256"], e["relative_path"]


def test_v2_validation_reports_have_no_failed_checks():
    for name in ["traffic_validation.json", "feature_validation.json", "target_validation.json", "split_validation.json"]:
        rep = read_json(need(V2["validation"] / name))
        failed = [c["check"] for c in rep["checks"] if not c["passed"]]
        assert not failed, (name, failed)


def test_v2_traffic_structure_and_physics_first_day():
    pf = pq.ParquetFile(need(V2["synthetic"] / "historical_traffic.parquet"))
    df = pf.read_row_group(0).to_pandas()
    n_roads = df["road_id"].nunique()
    assert len(df) == n_roads * 288
    assert not df.duplicated(["timestamp", "road_id"]).any()
    assert (df["data_source"] == "synthetic_queue_model_v2").all()
    assert set(df["congestion_class"].unique()) <= {"free", "light", "moderate", "heavy", "severe", "closed", "unknown"}
    assert set(df["data_quality_flag"].unique()) <= {"ok", "missing_random", "sensor_outage", "road_closed"}
    assert (df["true_travel_time_sec"] >= df["free_flow_time_sec"] * 0.999).all()
    for c in ["inflow_5min", "outflow_5min", "true_queue_vehicles", "running_vehicles"]:
        assert (df[c] >= -1e-6).all(), c
    end = df["running_vehicles"].astype(float) + df["true_queue_vehicles"].astype(float)
    err = (df["occupancy_start_vehicles"].astype(float) + df["inflow_5min"].astype(float) - df["outflow_5min"].astype(float) - end).abs()
    assert err.max() < 1e-2
    obs = df["vehicle_count_5min"].notna()
    assert np.allclose(df.loc[obs, "flow_vph"], df.loc[obs, "vehicle_count_5min"].astype(float) * 12)
    conn = df["is_junction_connector"]
    assert (df.loc[conn, "true_queue_vehicles"] == 0).all()


def test_v2_no_vehicle_deletion_and_conservation():
    ns = pd.read_parquet(need(V2["synthetic"] / "network_state.parquet"))
    assert float(ns["cum_diverted_gridlock"].max()) == 0.0
    bal = ns["cum_generated"] - (ns["cum_completed"] + ns["cum_diverted_closure"] + ns["cum_diverted_gridlock"]
                                 + ns["cum_unserved"] + ns["cum_in_network"] + ns["cum_waiting_at_origin"])
    assert bal.abs().max() < 1.0


def test_v2_ground_truth_columns_are_not_features():
    m = read_json(need(V2["synthetic"] / "split_manifest.json"))
    truth = {"true_speed_kph", "true_travel_time_sec", "true_queue_vehicles", "signal_delay_sec", "queue_delay_sec",
             "running_time_sec", "true_standstill", "true_congestion_class", "inflow_5min", "outflow_5min"}
    assert not truth & set(m["feature_columns"])
    assert not set(m["target_columns"]) & set(m["feature_columns"])
