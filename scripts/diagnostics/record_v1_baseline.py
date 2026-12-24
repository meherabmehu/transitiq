"""Record a frozen baseline manifest of the Phase 1 (V1) dataset.

Writes datasets/manifests/v1_baseline_manifest.json with, for every file under
datasets/raw, datasets/processed, datasets/synthetic (top level = V1) and
datasets/samples: path, size, SHA-256, record/column counts and the Parquet
schema. Also records the generating Git commit, the configuration hash,
the seed and installed dependency versions, and compares checksums with the
Phase 1 manifest (datasets/validation/dataset_manifest.json).

Usage: python scripts/diagnostics/record_v1_baseline.py [--commit <hash>]
"""

from __future__ import annotations

import argparse
import hashlib
import subprocess
import sys
from datetime import datetime, timezone
from importlib import metadata
from pathlib import Path

import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import CONFIG_PATH, DATASETS, REPO_ROOT, read_json, rel, sha256_file, write_json  # noqa: E402

PACKAGES = ["osmnx", "geopandas", "shapely", "pyproj", "networkx", "pandas", "numpy", "pyarrow", "scipy",
            "scikit-learn", "PyYAML", "requests", "matplotlib", "pytest", "xgboost"]
SKIP_DIRS = {"cache", "Traffic_Analysis", "v2"}  # V2 samples are not part of the V1 record


def file_record(path: Path) -> dict:
    rec = {"relative_path": rel(path), "file_size_bytes": path.stat().st_size, "sha256": sha256_file(path)}
    if path.suffix == ".parquet":
        pf = pq.ParquetFile(path)
        rec["record_count"] = pf.metadata.num_rows
        rec["column_count"] = pf.metadata.num_columns
        rec["schema"] = {f.name: str(f.type) for f in pf.schema_arrow}
    elif path.suffix == ".csv":
        with path.open("r", encoding="utf-8") as fh:
            header = fh.readline().rstrip("\n").split(",")
            rec["record_count"] = sum(1 for _ in fh)
        rec["column_count"] = len(header)
    return rec


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--commit", default=None, help="baseline commit (default: current HEAD)")
    p.add_argument("--check", action="store_true", help="only verify the current V1 files against the recorded manifest")
    a = p.parse_args()
    if a.check:
        man = read_json(DATASETS / "manifests" / "v1_baseline_manifest.json")
        bad = [r["relative_path"] for r in man["files"]
               if not (REPO_ROOT / r["relative_path"]).exists() or sha256_file(REPO_ROOT / r["relative_path"]) != r["sha256"]]
        print(f"{len(man['files'])} V1 files checked; {len(bad)} missing or changed: {bad}")
        raise SystemExit(1 if bad else 0)
    commit = a.commit or subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True,
                                        text=True, check=True).stdout.strip()
    roots = [DATASETS / "raw", DATASETS / "processed", DATASETS / "samples"]
    files: list[Path] = []
    for root in roots:
        files += [f for f in root.rglob("*") if f.is_file() and not (set(f.relative_to(root).parts) & SKIP_DIRS)]
    files += [f for f in (DATASETS / "synthetic").glob("*") if f.is_file()]  # V1 lives at the top level
    records = [file_record(f) for f in sorted(files)]

    old = {r["relative_path"]: r for r in read_json(DATASETS / "validation" / "dataset_manifest.json")["files"]}
    mismatches = [r["relative_path"] for r in records if r["relative_path"] in old and old[r["relative_path"]]["sha256"] != r["sha256"]]
    versions = {}
    for pkg in PACKAGES:
        try:
            versions[pkg] = metadata.version(pkg)
        except metadata.PackageNotFoundError:
            versions[pkg] = None
    write_json(DATASETS / "manifests" / "v1_baseline_manifest.json", {
        "dataset_version": "v1",
        "description": "Phase 1 dataset, frozen before Phase 1.5 changes. Synthetic traffic from queue model v1.",
        "recorded_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "baseline_git_commit": commit,
        "config_file": rel(CONFIG_PATH),
        "config_sha256": hashlib.sha256(CONFIG_PATH.read_bytes()).hexdigest(),
        "seed": 42,
        "reproduction_command": "python scripts/prepare_data.py --version v1 --seed 42",
        "python": sys.version.split()[0],
        "dependency_versions": versions,
        "n_files": len(records),
        "checksum_comparison_with_phase1_manifest": {
            "compared": sum(r["relative_path"] in old for r in records),
            "mismatches": mismatches,
        },
        "files": records,
    })
    print(f"{len(records)} files recorded; {len(mismatches)} checksum mismatches vs Phase 1 manifest: {mismatches}")


if __name__ == "__main__":
    main()
