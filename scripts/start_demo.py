"""Start TransitIQ for a local or offline demonstration: one command, one process, one URL.

    python scripts/start_demo.py               # checks, then serves API + web app on http://127.0.0.1:8900
    python scripts/start_demo.py --port 8901   # another port
    python scripts/start_demo.py --build       # rebuild the web app first (needs Node.js and npm)
    python scripts/start_demo.py --check       # run the checks only, do not start the server

What it does:
  1. checks Python packages, the built web app (frontend/dist) and the local-only traffic tables;
  2. creates the demonstration access tokens if backend/.env does not exist (scripts/demo_setup.py);
  3. starts uvicorn from backend/ with the web app served by the same process.

No internet connection is needed once the repository, its Python packages and the local traffic
tables are in place. The optional OpenStreetMap background tiles are the only network use, and the
map falls back to the bundled street layer without them.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
DIST = FRONTEND / "dist" / "index.html"
TOKENS = BACKEND / "var" / "demo_tokens.txt"
REQUIRED_PACKAGES = ("fastapi", "uvicorn", "pandas", "numpy", "pyarrow", "networkx", "xgboost", "sqlalchemy")


def ok(msg: str) -> None:
    print(f"  [ok]   {msg}")


def warn(msg: str) -> None:
    print(f"  [warn] {msg}")


def fail(msg: str) -> None:
    print(f"  [fail] {msg}")


def port_free(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) != 0


def local_tables_missing() -> list[str]:
    """Large V2.1 tables that are rebuilt locally and not stored in Git (see README)."""
    registry = ROOT / "datasets" / "dataset_registry.json"
    expected = ["historical_traffic.parquet", "traffic_features.parquet", "traffic_targets.parquet"]
    base = ROOT / "datasets" / "synthetic" / "v2_1"
    try:
        json.loads(registry.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ["datasets/dataset_registry.json"]
    return [f"datasets/synthetic/v2_1/{n}" for n in expected if not (base / n).is_file()]


def checks(args: argparse.Namespace) -> bool:
    print("TransitIQ demo checks")
    good = True
    if sys.version_info[:2] != (3, 12):
        warn(f"Python {sys.version.split()[0]}; the project is tested with 3.12")
    else:
        ok(f"Python {sys.version.split()[0]}")
    missing = [p for p in REQUIRED_PACKAGES if importlib.util.find_spec(p) is None]
    if missing:
        fail(f"missing Python packages: {', '.join(missing)}. Run: pip install -r requirements.txt -r backend/requirements.txt")
        good = False
    else:
        ok("Python packages")

    if args.build:
        npm = shutil.which("npm")
        if not npm:
            fail("--build needs Node.js and npm on PATH")
            return False
        print("  building the web app (npm ci && npm run build) ...")
        for cmd in ([npm, "ci", "--no-audit", "--no-fund"], [npm, "run", "build"]):
            if subprocess.call(cmd, cwd=FRONTEND) != 0:
                fail("web app build failed")
                return False
    if DIST.is_file():
        ok("web app built (frontend/dist)")
    else:
        fail("web app not built. Run: python scripts/start_demo.py --build   (or: cd frontend && npm ci && npm run build)")
        good = False

    gone = local_tables_missing()
    if gone:
        fail("local traffic tables missing: " + ", ".join(gone)
             + ". Rebuild them with: python scripts/prepare_data.py --version v2.1 --seed 42 (about 45-55 min)")
        good = False
    else:
        ok("V2.1 traffic tables present")

    if not (BACKEND / ".env").is_file():
        print("  creating demonstration access tokens (scripts/demo_setup.py) ...")
        subprocess.check_call([sys.executable, str(ROOT / "scripts" / "demo_setup.py")])
    ok(f"demonstration settings in backend/.env; operator tokens in {TOKENS.relative_to(ROOT)}")

    if not port_free(args.host, args.port):
        fail(f"port {args.port} is in use. Choose another with --port")
        good = False
    else:
        ok(f"port {args.port} is free")
    return good


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--host", default="127.0.0.1", help="interface to listen on (default 127.0.0.1: this computer only)")
    ap.add_argument("--port", type=int, default=8900)
    ap.add_argument("--build", action="store_true", help="build the web app before starting")
    ap.add_argument("--check", action="store_true", help="run the checks and exit")
    args = ap.parse_args()

    if not checks(args):
        sys.exit(1)
    if args.check:
        print("All checks passed.")
        return

    url = f"http://{args.host}:{args.port}/"
    print(f"\nStarting TransitIQ on {url}  (Ctrl+C to stop)")
    print(f"Operator sign-in tokens: {TOKENS}  (keep them private; they are not needed for read-only pages)\n")
    env = {**os.environ, "PYTHONIOENCODING": "utf-8", "OPENBLAS_NUM_THREADS": os.environ.get("OPENBLAS_NUM_THREADS", "1")}
    cmd = [sys.executable, "-m", "uvicorn", "app.main:create_app", "--factory", "--host", args.host, "--port", str(args.port),
           "--workers", "1", "--no-access-log"]
    try:
        sys.exit(subprocess.call(cmd, cwd=BACKEND, env=env))
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
