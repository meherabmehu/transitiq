"""Phase 1.6 supplementary real data + derived network datasets (restartable).

Stages
  1. download  OSM facilities / restrictions / signals (Overpass) and Open-Meteo weather -> datasets/raw/supplementary (cached)
  2. build     datasets/supplementary/* and datasets/derived/{hospital_access_mapping, intersection_movements, signal_approaches}
  3. derived   datasets/derived/{road_adjacency, road_dependencies, road_criticality, alternative_paths, route_overlap,
               od_connectivity, bottlenecks}  (traffic statistics from --version)
  4. events    datasets/derived/congestion_events{,_targets}.parquet

Examples (PowerShell or bash, from the repository root)
  python scripts/prepare_supplementary_data.py --seed 42
  python scripts/prepare_supplementary_data.py --offline            # cached downloads only
  python scripts/prepare_supplementary_data.py --skip-download --resume
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.common import DATASETS, get_logger  # noqa: E402

LOG = get_logger("prepare_supplementary")


def step(args: list[str]) -> None:
    LOG.info("$ python %s", " ".join(args))
    subprocess.run([sys.executable, *args], cwd=ROOT, check=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=42, help="kept for a uniform interface (these stages are deterministic)")
    p.add_argument("--version", default="v2.1", choices=["v2", "v2.1"], help="traffic dataset used for derived statistics")
    p.add_argument("--offline", action="store_true", help="never download; fail if a cached file is missing")
    p.add_argument("--skip-download", action="store_true", help="skip stage 1 entirely")
    p.add_argument("--resume", action="store_true", help="skip stages whose outputs exist")
    p.add_argument("--force", action="store_true", help="re-download and rebuild everything")
    a = p.parse_args()
    sup, der = DATASETS / "supplementary", DATASETS / "derived"
    done = lambda *ps: a.resume and all(x.exists() for x in ps)  # noqa: E731
    if not a.skip_download:
        step(["scripts/download/download_supplementary.py"] + (["--offline"] if a.offline else []) + (["--force"] if a.force and not a.offline else []))
    if not done(sup / "hospitals.parquet", sup / "turn_restrictions.parquet", der / "signal_approaches.parquet"):
        step(["scripts/preprocessing/build_supplementary.py"])
    if not done(der / "alternative_paths.parquet", der / "bottlenecks.parquet", der / "road_criticality.parquet"):
        step(["scripts/preprocessing/build_derived_network.py", "--version", a.version])
    if not done(der / "congestion_events.parquet", der / "congestion_event_targets.parquet"):
        step(["scripts/preprocessing/build_congestion_events.py", "--version", a.version])
    LOG.info("supplementary and derived datasets ready")


if __name__ == "__main__":
    main()
