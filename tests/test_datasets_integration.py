"""Integration tests on generated artifacts (skipped when datasets are absent)."""

import pandas as pd
import pytest
import yaml

from scripts.common import PROCESSED, SAMPLES, SCENARIO_DIR, SYNTHETIC, VALIDATION, read_json
from scripts.validation.validate_datasets import REQUIRED_TRAFFIC_COLUMNS


def need(path):
    if not path.exists():
        pytest.skip(f"{path} not generated")
    return path


def test_traffic_sample_schema():
    df = pd.read_csv(need(SAMPLES / "historical_traffic_sample.csv"))
    assert set(REQUIRED_TRAFFIC_COLUMNS) <= set(df.columns)
    assert (df["data_source"] == "synthetic_queue_model_v1").all()


def test_road_edge_ids_unique_and_well_formed():
    e = pd.read_parquet(need(PROCESSED / "road_edges.parquet"), columns=["road_id", "source_node", "target_node", "edge_key"])
    assert e["road_id"].is_unique
    rebuilt = e["source_node"].astype(str) + "_" + e["target_node"].astype(str) + "_" + e["edge_key"].astype(str)
    assert (rebuilt == e["road_id"]).all()


def test_scenarios_reference_simulation_edges():
    files = sorted(SCENARIO_DIR.glob("S*.yaml"))
    if not files:
        pytest.skip("scenarios not generated")
    sim = set(pd.read_parquet(need(PROCESSED / "road_edges.parquet"), columns=["road_id", "in_sim_subnetwork"]).query("in_sim_subnetwork")["road_id"])
    for f in files:
        s = yaml.safe_load(f.read_text(encoding="utf-8"))
        assert set(s["incident"].get("road_ids", [])) <= sim, f.name


def test_split_manifest_is_chronological():
    m = read_json(need(SYNTHETIC / "split_manifest.json"))
    assert pd.Timestamp(m["train"]["end"]) < pd.Timestamp(m["validation"]["start"]) < pd.Timestamp(m["test"]["start"])


def test_manifest_has_checksums():
    m = read_json(need(VALIDATION / "dataset_manifest.json"))
    assert all(len(f["sha256"]) == 64 for f in m["files"])
