"""Reproduce every Phase 1.6 output in order (restartable; completed stages are skipped with --resume).

  1. v2.1       python scripts/prepare_data.py --version v2.1 --seed 42   (traffic, features, manifest, validation)
  2. audits     scripts/diagnostics/phase16_data_audits.py --version v2 and v2.1 (DhaTraX provenance, accounting, flow, temporal)
  3. supp       scripts/prepare_supplementary_data.py                     (OSM / weather + derived network + congestion events)
  4. scenarios  scripts/prepare_scenarios.py                              (scenario files + pilots; --quick skips pilots)
  5. ml         scripts/diagnostics/ml_readiness.py --version v2.1 (and v2) (feature sets, leakage report, baselines)
  6. compare    scripts/diagnostics/compare_v1_v2_v21.py                  (metric table + 20 charts)
  7. registry   scripts/validation/build_registry.py                      (dataset registry + complete manifest + samples)
  8. validate   scripts/validate_datasets.py --version v2.1

Calibration experiments (scripts/diagnostics/phase16_engine_experiments.py, ~1-2 h) are only re-run with --full.
Examples
  python scripts/prepare_phase_1_6.py --seed 42 --resume
  python scripts/prepare_phase_1_6.py --offline --quick
  python scripts/prepare_phase_1_6.py --validate-only
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.common import DATASETS, dataset_dirs, get_logger  # noqa: E402

LOG = get_logger("prepare_phase_1_6")


def step(args: list[str]) -> None:
    LOG.info("$ python %s", " ".join(args))
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--offline", action="store_true")
    p.add_argument("--skip-download", action="store_true")
    p.add_argument("--resume", action="store_true", help="skip stages whose outputs exist")
    p.add_argument("--quick", action="store_true", help="skip simulation pilots and the determinism re-runs")
    p.add_argument("--full", action="store_true", help="also re-run the calibration experiments (screen, demand, seeds, timestep, ttcheck)")
    p.add_argument("--validate-only", action="store_true")
    a = p.parse_args()
    if a.validate_only:
        step(["scripts/validate_datasets.py", "--version", "v2.1"] + (["--skip-determinism"] if a.quick else []))
        return
    v21 = dataset_dirs("v2.1")
    if a.full:
        for s in ("screen", "demand", "seeds", "timestep", "ttcheck"):
            step(["scripts/diagnostics/phase16_engine_experiments.py", "--stage", s])
    if not (a.resume and (v21["synthetic"] / "dataset_manifest.json").exists()):
        step(["scripts/prepare_data.py", "--version", "v2.1", "--seed", str(a.seed), "--offline"] if a.offline else
             ["scripts/prepare_data.py", "--version", "v2.1", "--seed", str(a.seed)])
    for v in ("v2", "v2.1"):
        if not (a.resume and (dataset_dirs(v)["validation"] / "phase16_audits.json").exists()):
            step(["scripts/diagnostics/phase16_data_audits.py", "--version", v] + (["--skip-dhatrax"] if v == "v2.1" or a.offline else []))
    step(["scripts/prepare_supplementary_data.py", "--seed", str(a.seed)] + (["--offline"] if a.offline else []) + (["--skip-download"] if a.skip_download else [])
         + (["--resume"] if a.resume else []))
    step(["scripts/prepare_scenarios.py", "--seed", str(a.seed)] + (["--quick"] if a.quick else []) + (["--resume"] if a.resume else []))
    for v in ("v2", "v2.1"):
        if not (a.resume and (dataset_dirs(v)["validation"] / "baseline_metrics.json").exists()):
            step(["scripts/diagnostics/ml_readiness.py", "--version", v])
    if not (a.resume and (DATASETS / "calibration" / "comparisons" / "v1_v2_v2_1.json").exists()):
        step(["scripts/diagnostics/compare_v1_v2_v21.py"])
    step(["scripts/validation/build_registry.py"])
    step(["scripts/validate_datasets.py", "--version", "v2.1"] + (["--skip-determinism"] if a.quick else []))
    LOG.info("Phase 1.6 outputs reproduced")


if __name__ == "__main__":
    main()
