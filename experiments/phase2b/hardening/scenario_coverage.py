"""Paired digital-twin comparisons for catalog scenarios without Phase 2B evaluation evidence.

For every scenario in SCENARIOS and every seed, two comparisons run in the backend twin
(``backend/app/services/twin_compare.py``, lockstep paired, V2.1 engine unmodified):

  canonical_vs_F  canonical route choice for everybody vs strategy F for 50 % of every OD's demand
  B_vs_F          strategy B (current fastest) vs strategy F, both at 50 % adoption

Both sides share warm-up, demand draws, incident schedule, signal plans and evaluation window.
The evaluation window is the scenario's own window (catalog start time, duration at least
60 min) plus 60 min drain-down. All results are simulation results on synthetic V2.1 data.

Usage (repository root):
    .venv/Scripts/python.exe -X utf8 experiments/phase2b/hardening/scenario_coverage.py [--seeds 42]

Writes ``experiments/phase2b/hardening/results/scenario_coverage.csv`` (one row per comparison;
rows already present are skipped, so the run can be resumed).
"""

from __future__ import annotations

import argparse
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

REPO = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(REPO / "backend"), str(REPO)]

from app.services import simulation as sim  # noqa: E402
from app.services import twin_compare as tc  # noqa: E402

SCENARIOS = ("S01", "S03", "S04", "S05", "S08", "S09", "S10", "S12", "S19", "S20")
PAIRS = {"canonical_vs_F": ("canonical", "F"), "B_vs_F": ("B", "F")}
KPIS = ("TSTT_veh_h", "mean_tt_min", "p95_tt_min", "overloaded_road_h", "max_vc",
        "unfinished_trips", "max_queue_veh")
OUT = Path(__file__).resolve().parent / "results" / "scenario_coverage.csv"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", default="42")
    ap.add_argument("--scenarios", default=",".join(SCENARIOS))
    a = ap.parse_args()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    done = pd.read_csv(OUT) if OUT.is_file() else pd.DataFrame(columns=["scenario_id", "seed", "pair"])
    have = {(r.scenario_id, int(r.seed), r.pair) for r in done.itertuples()}
    cfg = sim.load_engine_config("v2.1")
    setup = sim.get_setup(cfg)
    ctx = SimpleNamespace(scenarios_dir=REPO / "datasets" / "scenarios", version="v2.1")
    with tempfile.TemporaryDirectory() as tmp:
        svc = tc.TwinComparisonService(ctx, None, None, runs_dir=Path(tmp), cfg=cfg,
                                       setup_provider=lambda _c: setup, max_queue=1)
        rows = done.to_dict("records")
        for sid in a.scenarios.split(","):
            for seed in (int(s) for s in a.seeds.split(",")):
                for pair, (base, treat) in PAIRS.items():
                    if (sid, seed, pair) in have:
                        continue
                    t0 = time.time()
                    req = tc.ComparisonRequest(scenario_id=sid, seed=seed, baseline_strategy=base,
                                               treatment_strategy=treat, adoption=0.5)
                    cid = svc.create(req, "scenario_coverage")["comparison_id"]
                    while (data := svc.get(cid))["state"] in ("queued", "running"):
                        time.sleep(1.0)
                    row = {"scenario_id": sid, "seed": seed, "pair": pair, "baseline": base,
                           "treatment": treat, "adoption": 0.5, "state": data["state"],
                           "error": data.get("error"), "runtime_s": round(time.time() - t0, 1)}
                    window = (data.get("result") or {}).get("window") or data.get("window") or {}
                    row["window"] = str(window) if window else None
                    kpis = (data.get("result") or {}).get("kpis") or data.get("kpis") or {}
                    for k in KPIS:
                        for side in ("baseline", "treatment", "delta"):
                            row[f"{side}_{k}"] = (kpis.get(side) or {}).get(k)
                    rel = (kpis.get("relative_delta") or {}).get("TSTT_veh_h")
                    row["relative_delta_TSTT"] = rel
                    rows.append(row)
                    pd.DataFrame(rows).to_csv(OUT, index=False)
                    print(time.strftime("%H:%M:%S"), sid, seed, pair, data["state"],
                          f"dTSTT={row['delta_TSTT_veh_h']}", f"{row['runtime_s']}s", flush=True)
        svc.close()


if __name__ == "__main__":
    main()
