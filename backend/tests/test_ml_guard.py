"""The ml/ write guard refuses canonical dataset locations (no dataset files are read or written)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from ml import guard

REPO = Path(__file__).resolve().parents[2]
D = REPO / "datasets"


@pytest.mark.parametrize("path", [
    D / "synthetic" / "v2_1" / "x.json",
    D / "synthetic" / "v2" / "sub" / "x.parquet",
    D / "synthetic" / "historical_traffic.parquet",           # V1 lives directly in datasets/synthetic
    D / "validation" / "v2" / "traffic_validation.json",
    D / "derived" / "x.parquet",
    D / "scenarios" / "x.json",
    D / "processed" / "road_edges.parquet",
    D / "manifests" / "operational_features.json",
    D / "synthetic" / "v2_1_exp_signal_jitter" / ".." / "v2_1" / "x.json",   # resolved before comparison
])
def test_canonical_locations_refused(path):
    with pytest.raises(guard.CanonicalWriteError):
        guard.check_write_path(path)


@pytest.mark.parametrize("path", [
    D / "synthetic" / "v2_1_exp_signal_jitter" / "validation.json",
    D / "synthetic" / "v2_1_exp_jitter_s101" / "x.parquet",
    REPO / "ml" / "evaluation" / "results" / "x.json",
    REPO / "models" / "prediction" / "v" / "metadata.json",
])
def test_experimental_locations_allowed(path):
    assert guard.check_write_path(path) == path.resolve()


def test_write_helpers_refuse(tmp_path):
    with pytest.raises(guard.CanonicalWriteError):
        guard.write_json(D / "derived" / "never.json", {})
    assert not (D / "derived" / "never.json").exists()
    assert guard.write_json(tmp_path / "ok.json", {"a": 1}).read_text(encoding="utf-8").strip().startswith("{")


def test_every_writing_ml_script_uses_the_guard():
    writes = re.compile(r"\.write_text\(|joblib\.dump\(|save_model\(|to_parquet\(|write_json\(|ParquetWriter\(|savefig\(")
    offenders = []
    for p in (REPO / "ml").rglob("*.py"):
        if p.name == "guard.py":
            continue
        src = p.read_text(encoding="utf-8")
        if writes.search(src) and "guard" not in src:
            offenders.append(str(p.relative_to(REPO)))
    assert offenders == []
