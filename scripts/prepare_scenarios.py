"""Phase 1.6 scenario datasets and offline feasibility pilots (restartable).

Stages
  1. scenarios  scripts/generation/build_scenarios.py   -> datasets/scenarios/*, emergency requests / profiles
  2. pilots     scripts/diagnostics/phase16_pilots.py    -> datasets/scenarios/pilots/* (network-impact: 9 one-day runs, ~10 min;
                emergency-probe: passive probe on stored V2.1 traffic, ~1 min)
  3. refresh    re-run stage 1 so network_impact_pairs records which pairs have pilot results

Examples
  python scripts/prepare_scenarios.py --seed 42
  python scripts/prepare_scenarios.py --quick          # scenario files only, no pilots
  python scripts/prepare_scenarios.py --resume
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.common import DATASETS, get_logger  # noqa: E402

LOG = get_logger("prepare_scenarios")


def step(args: list[str]) -> None:
    LOG.info("$ python %s", " ".join(args))
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"])
    p.add_argument("--quick", action="store_true", help="scenario files only (no simulation pilots)")
    p.add_argument("--resume", action="store_true", help="skip stages whose outputs exist")
    p.add_argument("--workers", type=int, default=3)
    a = p.parse_args()
    scn, pil = DATASETS / "scenarios", DATASETS / "scenarios" / "pilots"
    if not (a.resume and (scn / "scenario_catalog.json").exists()):
        step(["scripts/generation/build_scenarios.py", "--seed", str(a.seed), "--version", a.version])
    if a.quick:
        return
    if not (a.resume and (pil / "network_impact_pilot_summary.json").exists()):
        step(["scripts/diagnostics/phase16_pilots.py", "--pilot", "network-impact", "--version", a.version, "--workers", str(a.workers)])
    if not (a.resume and (pil / "emergency_probe_pilot_summary.json").exists()):
        step(["scripts/diagnostics/phase16_pilots.py", "--pilot", "emergency-probe", "--version", a.version])
    step(["scripts/generation/build_scenarios.py", "--seed", str(a.seed), "--version", a.version])
    LOG.info("scenarios and pilots ready")


if __name__ == "__main__":
    main()
