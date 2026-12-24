"""Aggregate the diversion root-cause / adaptive-policy study (diversion_study.py).

Reads ``results/runs/div_*_s*.csv`` (one row per source road x seed x variant, delta vs the
no-diversion reference of the same incident) and writes:

* ``results/diversion_study_summary.csv``: per variant, mean / median delta TSTT, number of
  (road, seed) cases that improve, and the mean decomposition of the extra vehicle-hours by
  period (measurement 08-10, early recovery 10-10:30, late recovery 10:30-13) and road category
  (source, affected-route-only, shared, alternative-only, other);
* ``results/diversion_study_summary.json``: the same plus the adaptive policies' share of
  15-minute decisions that chose "no diversion".

Simulation results on synthetic V2.1 data only. Usage (repository root):
    .venv/Scripts/python.exe -X utf8 experiments/phase2b/hardening/analyze_diversion.py
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

RES = Path(__file__).resolve().parent / "results"
PERIODS = ("measurement_08_10", "recovery_10_1030", "recovery_1030_13")
CATS = ("source", "affected_route_only", "shared_affected_alternative", "alternative_only", "other")


UNCHANGED_TOL = 1e-6  # veh·h


def main() -> None:
    files = sorted(p for p in (RES / "runs").glob("div_*_s*.csv") if not p.stem.endswith("_series"))
    if not files:
        raise SystemExit("no diversion runs found")
    df = pd.concat([pd.read_csv(f) for f in files], ignore_index=True)
    rows = []
    for variant, g in df.groupby("variant", sort=False):
        row = {"variant": variant, "n_cases": len(g), "n_roads": g["source_road"].nunique(),
               "seeds": ",".join(str(s) for s in sorted(g["seed"].unique())),
               "mean_delta_TSTT_veh_h": g["delta_TSTT_veh_h"].mean(),
               "median_delta_TSTT_veh_h": g["delta_TSTT_veh_h"].median(),
               "n_improved": int((g["delta_TSTT_veh_h"] < -UNCHANGED_TOL).sum()),
               # a delta of exactly 0 means the policy applied no diversion on that road
               "n_unchanged": int((g["delta_TSTT_veh_h"].abs() <= UNCHANGED_TOL).sum()),
               "n_worse": int((g["delta_TSTT_veh_h"] > UNCHANGED_TOL).sum()),
               "max_conservation_residual": g["max_conservation_residual"].abs().max()}
        for p in PERIODS:
            row[f"dvh_{p}"] = g[f"dvh_{p}"].mean()
            for c in CATS:
                row[f"dvh_{p}_{c}"] = g[f"dvh_{p}_{c}"].mean()
        for c in ("spillback_edge_intervals_delta", "spillback_alt_edge_intervals_delta",
                  "alt_max_vc_ref", "alt_max_vc", "adaptive_no_diversion_share"):
            if c in g:
                row[c] = g[c].mean()
        rows.append(row)
    out = pd.DataFrame(rows)
    out.to_csv(RES / "diversion_study_summary.csv", index=False, float_format="%.4f")
    by_ctx = (df.groupby(["incident_context", "variant"])["delta_TSTT_veh_h"]
              .agg(["count", "mean", "median", lambda x: int((x < 0).sum())])
              .rename(columns={"<lambda_0>": "n_improved"}).reset_index())
    summary = {"synthetic": True, "engine": "scripts/generation/queue_model_v2.py (V2.1)",
               "n_run_files": len(files), "variants": out.to_dict("records"),
               "by_incident_context": by_ctx.to_dict("records"),
               "delta_definition": "variant - no-diversion reference (same incident, seed, snapshot)"}
    (RES / "diversion_study_summary.json").write_text(json.dumps(summary, indent=1, default=float),
                                                      encoding="utf-8")
    print(out[["variant", "n_cases", "mean_delta_TSTT_veh_h", "median_delta_TSTT_veh_h",
               "n_improved"]].round(2).to_string(index=False))


if __name__ == "__main__":
    main()
