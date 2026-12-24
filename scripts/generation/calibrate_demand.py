"""Calibrate the synthetic demand level against real DhaTraX speed observations.

The single calibrated parameter is ``demand.base_daily_trips``. For each
candidate value the generator simulates one weekday (no files written) and the
flow-weighted distribution of daytime (07:00-19:00) edge speeds is compared with
the distribution of 5-minute median speeds observed at the three DhaTraX sites
(Zenodo 10.5281/zenodo.22157752, CC BY 4.0). The candidate minimising the
absolute difference of medians (with an IQR penalty) is reported; diversion and
gridlock-release shares are reported so that unrealistic gridlock is visible.

This is a coarse plausibility calibration of an aggregate level, NOT a
calibration of link-level Dhaka traffic.
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import RAW_EXTERNAL, VALIDATION, get_logger, load_config, write_json  # noqa: E402
from scripts.generation.generate_traffic import run  # noqa: E402

LOG = get_logger("calibrate")
DHATRAX_5MIN = RAW_EXTERNAL / "dhatrax" / "Traffic_Analysis" / "combined_traffic_5min.csv"
MIN_EDGE_M = 100.0     # comparable to a camera approach section
MAX_DIVERTED = 0.03    # plausibility constraint: <= 3 % of trips diverted off-network
MAX_WAITING = 0.01     # <= 1 % of daily trips still waiting to enter at midnight


def reference_stats() -> dict:
    if not DHATRAX_5MIN.exists():
        raise FileNotFoundError(f"{DHATRAX_5MIN} missing - run scripts/download/download_external.py")
    d = pd.read_csv(DHATRAX_5MIN)
    d = d[d["is_complete_interval"]]
    hour = pd.to_datetime(d["interval_start"]).dt.hour
    day = d[(hour >= 7) & (hour < 19)]["median_speed_pts_kmh"].dropna()
    return {"n_intervals": int(len(day)), "median_kph": float(day.median()),
            "p25_kph": float(day.quantile(0.25)), "p75_kph": float(day.quantile(0.75))}


def weighted_quantile(values: np.ndarray, weights: np.ndarray, q: float) -> float:
    order = np.argsort(values)
    v, w = values[order], weights[order]
    cw = np.cumsum(w)
    return float(np.interp(q * cw[-1], cw, v))


def simulate_level(trips: float, cfg: dict, seed: int) -> dict:
    c = copy.deepcopy(cfg)
    c["demand"]["base_daily_trips"] = float(trips)
    c["simulation"]["start_date"] = "2026-08-31"  # a Monday (weekday)
    c["incidents"]["rate_per_day"] = 0.0
    c["weather"]["rain_day_prob"] = 0.0
    out = run(seed, 1, c["simulation"]["interval_minutes"], Path("."), c, scenario_id="calibration", write_outputs=False)
    df = out["last_day"]
    day = df[(df["hour"] >= 7) & (df["hour"] < 19) & df["avg_speed_kph"].notna()]
    # Comparable to an approach camera: speeds of passing vehicles (flow-weighted)
    # on edges at least MIN_EDGE_M long (short junction stubs are excluded).
    sec = day[day["length_m"] >= MIN_EDGE_M]
    w = sec["outflow_5min"].to_numpy(float) + 1e-6
    s = sec["avg_speed_kph"].to_numpy(float)
    occ = day["running_vehicles"].to_numpy(float) + day["true_queue_vehicles"].to_numpy(float)
    fc = out["final_counters"]
    gen = max(fc["cum_generated"], 1.0)
    return {"base_daily_trips": trips,
            "median_kph": weighted_quantile(s, w, 0.5), "p25_kph": weighted_quantile(s, w, 0.25),
            "p75_kph": weighted_quantile(s, w, 0.75),
            "night_median_kph": float(df[df["hour"] < 5]["avg_speed_kph"].median()),
            "queued_vehicle_time_share": float(day["true_queue_vehicles"].sum() / max(occ.sum(), 1e-9)),
            "diverted_share": (fc["cum_diverted_closure"] + fc["cum_diverted_gridlock"]) / gen,
            "unserved_share": fc["cum_unserved"] / gen,
            "waiting_end_of_day_share": fc["cum_waiting_at_origin"] / gen}


def main() -> None:
    cfg = load_config()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--levels", type=float, nargs="+", default=[200000, 300000, 400000, 500000, 650000])
    parser.add_argument("--seed", type=int, default=cfg["project"]["default_seed"])
    args = parser.parse_args()
    ref = reference_stats()
    LOG.info("DhaTraX daytime reference: %s", ref)
    results = []
    for lvl in args.levels:
        r = simulate_level(lvl, cfg, args.seed)
        r["score"] = abs(r["median_kph"] - ref["median_kph"]) + 0.5 * abs((r["p75_kph"] - r["p25_kph"]) - (ref["p75_kph"] - ref["p25_kph"]))
        r["feasible"] = r["diverted_share"] <= MAX_DIVERTED and r["waiting_end_of_day_share"] <= MAX_WAITING
        LOG.info("level=%.0f -> %s", lvl, {k: (round(v, 3) if isinstance(v, float) else v) for k, v in r.items()})
        results.append(r)
    feasible = [r for r in results if r["feasible"]]
    if not feasible:
        raise RuntimeError("No candidate satisfies the gridlock constraints; lower the levels")
    best = min(feasible, key=lambda r: r["score"])
    write_json(VALIDATION / "demand_calibration.json", {
        "method": __doc__.strip().splitlines()[0],
        "reference_source": "DhaTraX (Zenodo 10.5281/zenodo.22157752), sites BM/BS/INT, April 2026, CC BY 4.0",
        "reference_daytime_speed": ref, "candidates": results, "selected_base_daily_trips": best["base_daily_trips"],
        "note": "Plausibility calibration of the aggregate demand level only. Simulated speeds are flow-weighted over all "
                "simulation edges, the reference covers three camera approaches; distributions are not directly comparable link by link.",
    })
    LOG.info("Selected base_daily_trips=%.0f (score %.3f)", best["base_daily_trips"], best["score"])


if __name__ == "__main__":
    main()
