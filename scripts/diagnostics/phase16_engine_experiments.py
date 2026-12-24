"""Phase 1.6 controlled engine experiments (SIMULATED; nothing here is an observation).

Stages (each writes datasets/calibration/experiments/phase16_<stage>.csv):
  screen    signal-plan / split / saturation-flow / demand screening on one controlled weekday (seed 42)
  demand    demand sweep 0.35-1.0 for the baseline (V2) and the candidate configuration
  seeds     multi-seed (42-44) 3-day uncontrolled confirmation of the shortlisted configurations
  timestep  5 / 10 / 15 / 30 s substeps for V2 and the candidate
  ttcheck   Little's-law edge travel time vs FIFO cumulative-curve traversal time (independent of the formula)

Usage: python scripts/diagnostics/phase16_engine_experiments.py --stage screen|demand|seeds|timestep|ttcheck|all [--workers 4]
Demand multipliers are relative to the V1 reference of 130,000 base trips/day (V2 = 0.5).
"""

from __future__ import annotations

import argparse
import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, get_logger, write_json  # noqa: E402
from scripts.diagnostics.calibration_experiments import (apply, comparable_edges, dhatrax_reference, score,  # noqa: E402
                                                         sim_distribution, v2_config_at_v1_demand)
from scripts.diagnostics.sim_harness import Setup, simulate  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2, junction_attributes  # noqa: E402

LOG = get_logger("phase16_exp")
OUT = DATASETS / "calibration" / "experiments"
# Time-of-day plans (simulation assumptions; Webster's optimum cycle (1.5 L + 5) / (1 - Y) falls to its practical
# minimum at low night-time flow ratios, while the observed DHUTS daytime cycles are about 190-285 s).
TOD = {
    "none": None,
    "N120": [{"from_hour": 0, "to_hour": 6, "cycle_s": 120}, {"from_hour": 22, "to_hour": 24, "cycle_s": 120}],
    "N90": [{"from_hour": 0, "to_hour": 6, "cycle_s": 90}, {"from_hour": 6, "to_hour": 7, "cycle_s": 150},
            {"from_hour": 21, "to_hour": 22, "cycle_s": 150}, {"from_hour": 22, "to_hour": 24, "cycle_s": 90}],
    "N60": [{"from_hour": 0, "to_hour": 6, "cycle_s": 60}, {"from_hour": 6, "to_hour": 7, "cycle_s": 120},
            {"from_hour": 21, "to_hour": 22, "cycle_s": 120}, {"from_hour": 22, "to_hour": 24, "cycle_s": 60}],
    "N90_M180": [{"from_hour": 0, "to_hour": 6, "cycle_s": 90}, {"from_hour": 6, "to_hour": 7, "cycle_s": 150},
                 {"from_hour": 11, "to_hour": 16, "cycle_s": 180}, {"from_hour": 21, "to_hour": 22, "cycle_s": 150},
                 {"from_hour": 22, "to_hour": 24, "cycle_s": 90}],
}


def configure(params: dict) -> dict:
    c = apply(v2_config_at_v1_demand(), params)
    c["junctions"]["time_of_day_plans"] = TOD[params.get("tod", "none")]
    c["junctions"]["green_split"] = params.get("split", c["junctions"]["green_split"])
    if "dt" in params:
        c["simulation"]["substep_seconds"] = params["dt"]
    return c


def temporal_metrics(res: dict, setup: Setup, ctrl_edges: np.ndarray) -> dict:
    c = res["collected"]
    ts = c["timestamps"]
    e = c["edges"]
    ratio = setup.net.tff_s[e][None, :] / c["tt"]
    is_ctrl = np.isin(e, ctrl_edges)
    wk = ~ts.day_of_week.isin([4, 5])
    h = ts.hour
    band = {"night_00_05": (h < 5) & wk, "am_peak_08_10": (h >= 8) & (h < 10) & wk, "midday_11_16": (h >= 11) & (h < 16) & wk,
            "pm_peak_17_19": (h >= 17) & (h < 19) & wk}
    m = {}
    for k, sel in band.items():
        m[f"ctrl_ratio_median_{k}"] = float(np.nanmedian(ratio[np.asarray(sel)][:, is_ctrl])) if sel.any() else np.nan
        m[f"all_ratio_median_{k}"] = float(np.nanmedian(ratio[np.asarray(sel)])) if sel.any() else np.nan
    ts_df = res["timeseries"]
    hh = ts_df["timestamp"].dt.hour
    spd = lambda s: float(ts_df.loc[s, "vkt"].sum() / max(ts_df.loc[s, "vht"].sum(), 1e-9))  # noqa: E731
    m["network_speed_night_00_05"] = spd(hh < 5)
    m["network_speed_am_08_10"] = spd((hh >= 8) & (hh < 10))
    m["network_speed_midday_11_16"] = spd((hh >= 11) & (hh < 16))
    m["network_speed_pm_17_19"] = spd((hh >= 17) & (hh < 19))
    m["ctrl_night_to_am_peak_ratio"] = m["ctrl_ratio_median_night_00_05"] / max(m["ctrl_ratio_median_am_peak_08_10"], 1e-9)
    return m


def run(params: dict) -> dict:
    cfg = configure(params)
    seed = int(params.get("seed", 42))
    setup = Setup(cfg, seed)
    comp = comparable_edges(setup, cfg)
    att = junction_attributes(setup.net, cfg)
    ctrl = np.where(att["phases"].to_numpy() > 0)[0]
    days = int(params.get("days", 1))
    res = simulate(cfg, QueueModelV2, setup, days, params["demand"], seed=seed, controlled=params.get("controlled", True),
                   collect_edges=np.arange(setup.net.n_edges))
    s = res["summary"]
    full = res["collected"]
    sub = {"edges": comp, "timestamps": full["timestamps"], "tt": full["tt"][:, comp], "outflow": full["outflow"][:, comp],
           "occupancy": full["occupancy"][:, comp]}
    sim = sim_distribution({"collected": sub}, setup)
    row = {**{k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in params.items()},
           **score(sim, dhatrax_reference()), **temporal_metrics(res, setup, ctrl),
           **{k: s[k] for k in ["generated_trips", "completed_trips", "unfinished_trips", "network_speed_kph_07_19", "median_trip_time_min",
                                "p95_trip_time_min", "max_standstill_edges", "total_queue_veh_h", "total_origin_wait_veh_h",
                                "throughput_trips_per_h_peak", "max_abs_conservation_residual", "runtime_s", "peak_memory_mb"]}}
    row["unfinished_share"] = row["unfinished_trips"] / max(row["generated_trips"], 1)
    row["feasible"] = bool(row["unfinished_share"] <= 0.01 and row["max_abs_conservation_residual"] < 1e-3)
    row["comparable_max_capacity_vph_median"] = float(np.median(att["capacity_v2_vph"].to_numpy()[comp]))
    LOG.info("%s: speed %.1f flow %.0f score %.2f night/peak ctrl %.2f/%.2f unfinished %.2f%% %.0fs", params, row["sim_speed_median"],
             row["sim_flow_median"], row["score"], row["ctrl_ratio_median_night_00_05"], row["ctrl_ratio_median_am_peak_08_10"],
             100 * row["unfinished_share"], row["runtime_s"])
    return row


def run_many(param_list: list[dict], workers: int, name: str) -> pd.DataFrame:
    with ProcessPoolExecutor(max_workers=workers) as ex:
        rows = list(ex.map(run, param_list))
    df = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    df.to_csv(OUT / f"phase16_{name}.csv", index=False, lineterminator="\n")
    LOG.info("wrote phase16_%s.csv (%d runs)", name, len(df))
    return df


def tt_check() -> dict:
    """Compare the reported (Little's-law) edge travel time with FIFO traversal times from cumulative curves."""
    out = {}
    for label, params in {"v2": {"demand": 0.5}, "candidate": json.loads((OUT / "phase16_candidate.json").read_text())["params"]
                          if (OUT / "phase16_candidate.json").exists() else {"demand": 0.5}}.items():
        cfg = configure(params)
        dt = float(cfg["simulation"]["substep_seconds"])
        rec_holder = {}

        class Rec(QueueModelV2):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self.recorder = []
                rec_holder["m"] = self

        setup = Setup(cfg, 42)
        res = simulate(cfg, Rec, setup, 1, params["demand"], seed=42, controlled=True, collect_edges=np.arange(setup.net.n_edges))
        m = rec_holder["m"]
        inflow = np.array([r[0] for r in m.recorder])
        outflow = np.array([r[1] for r in m.recorder])
        A = np.vstack([np.zeros(m.N), np.cumsum(inflow, axis=0)])
        D = np.vstack([np.zeros(m.N), np.cumsum(outflow, axis=0)])
        t = np.arange(len(A)) * dt
        n_sub = m.n_sub
        tt_rep = res["collected"]["tt"]  # reported per interval
        rows = []
        for e in np.where(~m.is_conn)[0]:
            a, d = A[:, e], D[:, e]
            for k in range(tt_rep.shape[0]):
                lo, hi = a[k * n_sub], a[(k + 1) * n_sub]
                if hi - lo < 1.0:
                    continue
                ns = np.linspace(lo, hi, 21)[1:-1]
                t_in = np.interp(ns, a, t)
                if ns.max() > d[-1]:
                    continue
                t_out = np.interp(ns, d, t)
                fifo = float(np.mean(t_out - t_in))
                rows.append((e, k, fifo, float(tt_rep[k, e]), hi - lo, float(m.net.tff_s[e]), bool(m.is_ctrl[e])))
        df = pd.DataFrame(rows, columns=["edge", "interval", "fifo_tt_s", "reported_tt_s", "entering_veh", "tff_s", "signalized"])
        df["rel_diff"] = (df["reported_tt_s"] - df["fifo_tt_s"]) / df["fifo_tt_s"]
        # regime from the change of in-edge vehicles over the interval
        occ = A - D
        grow = np.array([occ[(k + 1) * n_sub, e] - occ[k * n_sub, e] for e, k in zip(df["edge"], df["interval"])])
        df["regime"] = np.select([grow > 2, grow < -2], ["queue_growing", "queue_recovering"], "steady")
        df.to_parquet(OUT / f"phase16_ttcheck_{label}.parquet", index=False)
        summ = {"rows": int(len(df)), "median_abs_rel_diff": float(df["rel_diff"].abs().median()),
                "p90_abs_rel_diff": float(df["rel_diff"].abs().quantile(0.9)),
                "median_rel_diff_signed": float(df["rel_diff"].median()),
                "vehicle_weighted_mean_reported_s": float(np.average(df["reported_tt_s"], weights=df["entering_veh"])),
                "vehicle_weighted_mean_fifo_s": float(np.average(df["fifo_tt_s"], weights=df["entering_veh"])),
                "by_regime": {r: {"n": int(len(g)), "median_abs_rel_diff": float(g["rel_diff"].abs().median()),
                                  "median_rel_diff": float(g["rel_diff"].median())} for r, g in df.groupby("regime")},
                "by_control": {("signalized" if k else "other"): {"n": int(len(g)), "median_abs_rel_diff": float(g["rel_diff"].abs().median()),
                                                                 "median_rel_diff": float(g["rel_diff"].median())} for k, g in df.groupby("signalized")},
                "low_volume_lt3_veh": {"n": int((df["entering_veh"] < 3).sum()),
                                       "median_abs_rel_diff": float(df.loc[df["entering_veh"] < 3, "rel_diff"].abs().median())}}
        out[label] = summ
        LOG.info("ttcheck %s: %s", label, summ)
    write_json(OUT / "phase16_ttcheck_summary.json", out)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--stage", required=True, choices=["screen", "demand", "seeds", "timestep", "ttcheck"])
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--candidate", default=None, help="JSON params of the candidate (default: phase16_candidate.json)")
    a = p.parse_args()
    cand_path = OUT / "phase16_candidate.json"
    cand = json.loads(a.candidate) if a.candidate else (json.loads(cand_path.read_text())["params"] if cand_path.exists() else None)
    base = {"demand": 0.5, "tod": "none", "split": "equal", "sat_scale": 1.0}
    if a.stage == "screen":
        grid = [dict(base, tod=t, split=s, sat_scale=sc, demand=d)
                for t in ["none", "N120", "N90", "N60", "N90_M180"] for s in ["equal", "saturation_proportional"]
                for sc in [1.0, 1.25] for d in [0.5, 0.6]]
        run_many(grid, a.workers, "screen")
    elif a.stage == "demand":
        grid = [dict(cfg_, demand=d, label=lab) for lab, cfg_ in [("v2", base), ("candidate", cand)]
                for d in [0.35, 0.40, 0.45, 0.50, 0.55, 0.60, 0.70, 0.80, 1.00]]
        run_many(grid, a.workers, "demand")
    elif a.stage == "seeds":
        short = json.loads(cand_path.read_text())["shortlist"]
        grid = [dict(cfg_, seed=s, days=3, controlled=False) for cfg_ in [base] + short for s in [42, 43, 44]]
        run_many(grid, a.workers, "seeds")
    elif a.stage == "timestep":
        grid = [dict(cfg_, dt=dt, label=lab) for lab, cfg_ in [("v2", base), ("candidate", cand)] for dt in [5, 10, 15, 30]]
        run_many(grid, a.workers, "timestep")
    elif a.stage == "ttcheck":
        tt_check()


if __name__ == "__main__":
    main()
