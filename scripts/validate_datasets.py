"""Validate a dataset version (dispatcher) and, for v2.1, the Phase 1.6 supplementary / derived / scenario datasets.

  python scripts/validate_datasets.py --version v1      # scripts/validation/validate_datasets.py (Phase 1, unchanged)
  python scripts/validate_datasets.py --version v2      # scripts/validation/validate_v2.py --version v2
  python scripts/validate_datasets.py --version v2.1    # validate_v2.py --version v2.1 + Phase 1.6 tests
  add --skip-determinism to skip the two 1-day regeneration runs; --no-tests to skip pytest

Validation never modifies reference outputs: it reads stored files and regenerates day 1 in memory only.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(args: list[str]) -> int:
    print("$ python", " ".join(args), flush=True)
    return subprocess.run([sys.executable, *args], cwd=ROOT).returncode


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", default="v2.1", choices=["v1", "v2", "v2.1"])
    p.add_argument("--skip-determinism", action="store_true")
    p.add_argument("--no-tests", action="store_true")
    a = p.parse_args()
    if a.version == "v1":
        rc = run(["scripts/validation/validate_datasets.py"])
    else:
        rc = run(["scripts/validation/validate_v2.py", "--version", a.version] + (["--skip-determinism"] if a.skip_determinism else []))
    if not a.no_tests:
        tests = {"v1": ["tests/test_datasets_integration.py"], "v2": ["tests/test_datasets_v2.py", "tests/test_queue_model_v2.py"],
                 "v2.1": ["tests/test_phase16_datasets.py", "tests/test_queue_model_v2.py"]}[a.version]
        rc = rc or run(["-m", "pytest", "-q", *tests])
    sys.exit(rc)


if __name__ == "__main__":
    main()
