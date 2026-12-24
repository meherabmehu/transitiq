"""Single entry point that reproduces all Phase 1 data outputs.

Stages (restartable; completed stages are skipped unless --force):
  1. download   OSM network + POIs, DhaTraX aggregates
  2. network    clean network, estimate attributes, build simulation subnetwork
  3. calibrate  (optional, --calibrate) demand level vs DhaTraX speeds
  4. traffic    synthetic historical traffic, demand, incidents
  5. features   ML features, targets, chronological split
  6. scenarios  twelve scenario configurations (+ smoke runs)
  7. manifest   samples, manifest, checksums
  8. validate   automated validation report

Versions:
  --version v1 (default)  Phase 1 dataset in datasets/synthetic (unchanged behaviour)
  --version v2.1          Phase 1.6 dataset in datasets/synthetic/v2_1 (config/data_pipeline_v2_1.yaml)
  --version v2            Phase 1.5 dataset in datasets/synthetic/v2 (config/data_pipeline_v2.yaml):
                          traffic (V2 engine) -> features -> manifest -> validation; needs the processed network of the V1 pipeline
                          (--calibrate re-runs scripts/diagnostics/calibration_experiments.py first)

Examples:
  python scripts/prepare_data.py --version v1 --seed 42
  python scripts/prepare_data.py --version v2 --seed 42
  python scripts/prepare_data.py --seed 42
  python scripts/prepare_data.py --validate-only
  python scripts/prepare_data.py --offline --days 7 --output-dir datasets/synthetic_7d
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.common import PROCESSED, RAW_EXTERNAL, RAW_OSM, SYNTHETIC, dataset_dirs, get_logger, load_config  # noqa: E402

LOG = get_logger("prepare_data")


def step(args: list[str]) -> None:
    cmd = [sys.executable, *args]
    LOG.info("$ %s", " ".join(args))
    subprocess.run(cmd, cwd=ROOT, check=True)


def run_v2(a: argparse.Namespace) -> None:
    """V2 / V2.1 pipeline; V1 (and, for V2.1, V2) outputs are never touched."""
    v = a.version
    out = dataset_dirs(v)["synthetic"]
    if a.calibrate and v == "v2":
        step(["scripts/diagnostics/calibration_experiments.py"])
    if a.force or not (out / "historical_traffic.parquet").exists():
        step(["scripts/generation/generate_traffic.py", "--version", v, "--seed", str(a.seed), "--days", str(a.days),
              "--interval-minutes", str(a.interval_minutes), "--output-dir", str(out)])
    if a.force or not (out / "traffic_features.parquet").exists():
        step(["scripts/preprocessing/build_features.py", "--version", v])
    step(["scripts/validation/build_manifest_v2.py", "--version", v])
    step(["scripts/validation/validate_v2.py", "--version", v])


def main() -> None:
    cfg = load_config()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", choices=["v1", "v2", "v2.1"], default="v1", help="dataset version (default v1)")
    p.add_argument("--seed", type=int, default=cfg["project"]["default_seed"])
    p.add_argument("--days", type=int, default=cfg["simulation"]["days"])
    p.add_argument("--interval-minutes", type=int, default=cfg["simulation"]["interval_minutes"])
    p.add_argument("--road-count", type=int, default=None,
                   help="informational check: fail if the simulation subnetwork has fewer edges")
    p.add_argument("--output-dir", type=Path, default=SYNTHETIC, help="synthetic output directory")
    p.add_argument("--offline", action="store_true", help="never download; use cached raw files")
    p.add_argument("--validate-only", action="store_true")
    p.add_argument("--calibrate", action="store_true", help="re-run the demand calibration (informative)")
    p.add_argument("--skip-smoke-runs", action="store_true")
    p.add_argument("--force", action="store_true", help="re-run stages even if outputs exist")
    a = p.parse_args()

    if a.validate_only:
        step(["scripts/validation/validate_v2.py", "--version", a.version] if a.version != "v1" else ["scripts/validation/validate_datasets.py"])
        return
    off = ["--offline"] if a.offline else []
    if a.force or not (RAW_OSM / "dhaka_network.graphml").exists():
        step(["scripts/download/download_osm_network.py", *off] + (["--force"] if a.force and not a.offline else []))
    if a.force or not (RAW_EXTERNAL / "dhatrax" / "Traffic_Analysis" / "combined_traffic_5min.csv").exists():
        step(["scripts/download/download_external.py", *off])
    if a.force or not (PROCESSED / "road_edges.parquet").exists():
        step(["scripts/preprocessing/build_road_network.py"])
    if a.road_count is not None:
        import pandas as pd
        n = int(pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["in_sim_subnetwork"])["in_sim_subnetwork"].sum())
        if n < a.road_count:
            raise SystemExit(f"simulation subnetwork has {n} edges < requested {a.road_count}")
    if a.version in ("v2", "v2.1"):
        run_v2(a)
        return
    if a.calibrate:
        step(["scripts/generation/calibrate_demand.py", "--seed", str(a.seed)])
    out = a.output_dir.resolve()
    if a.force or not (out / "historical_traffic.parquet").exists():
        step(["scripts/generation/generate_traffic.py", "--seed", str(a.seed), "--days", str(a.days),
              "--interval-minutes", str(a.interval_minutes), "--output-dir", str(out)])
    if out != SYNTHETIC.resolve():
        LOG.info("Custom output directory: features/scenarios/manifest/validation operate on datasets/synthetic only; stopping here.")
        return
    if a.force or not (SYNTHETIC / "traffic_features.parquet").exists():
        step(["scripts/preprocessing/build_features.py"])
    step(["scripts/generation/generate_scenarios.py", "--seed", str(a.seed)] + ([] if a.skip_smoke_runs else ["--smoke-run"]))
    step(["scripts/validation/build_manifest.py"])
    step(["scripts/validation/validate_datasets.py"])


if __name__ == "__main__":
    main()
