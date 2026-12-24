"""Staged calibration of the V2 generator against comparable DhaTraX measures.

Comparable measures (see docs/audits/dhatrax_verification.md):
* DhaTraX space-mean speed u = q / k in a ~60-90 m camera zone on a
  signal-controlled approach (includes stopped vehicles), 5-min, 07-19.
* Simulated: edge space-mean speed (length / experienced travel time) on
  controlled approach edges (OSM-signalised or inferred >= 3 major approaches),
  trunk/primary, length >= 40 m, weekday 07-19, intervals with outflow.
* Flow: DhaTraX crossings/h per approach vs simulated approach outflow/h.
  DhaTraX counts all vehicle classes unweighted; the simulation counts
  aggregate mixed vehicles. Lane numbers at the camera sites are unknown.

Stages: 1 baseline (V2 defaults x V1 demand), 2 one-parameter sensitivity,
3 small joint grid, 4 shortlist, 5 extra seeds, 6 three-day uncontrolled run.
Feasibility: unfinished trips at day end <= 1 % of generated, overnight
recovery (no standstill edge 03:00-05:00 on day 2 of the 3-day run), exact
conservation. Score (lower is better) = |median speed diff| / DhaTraX speed IQR
+ |median flow diff| / DhaTraX flow IQR + W1(speed) / speed IQR.

Outputs: datasets/calibration/experiments/calibration_runs.csv,
datasets/calibration/selected/selected_configuration.json,
datasets/calibration/comparisons/charts/calibration_*.png
"""

from __future__ import annotations

import argparse
import copy
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from scipy.stats import wasserstein_distance  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, get_logger, load_config, read_json, write_json  # noqa: E402
from scripts.diagnostics.sim_harness import Setup, simulate  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2, junction_attributes  # noqa: E402

LOG = get_logger("calibration")
CAL = DATASETS / "calibration"
SRC = DATASETS / "raw" / "external" / "dhatrax" / "Traffic_Analysis" / "combined_traffic_5min.csv"


def dhatrax_reference() -> pd.DataFrame:
    d = pd.read_csv(SRC)
    d = d[d["is_complete_interval"]].copy()
    h = pd.to_datetime(d["interval_start"]).dt.hour
    d = d[(h >= 7) & (h < 19)]
    d["speed"] = d["flow_rate_veh_per_hour"] / d["density_veh_per_km"]
    d["flow"] = d["flow_rate_veh_per_hour"]
    return d[["site", "speed", "flow", "density_veh_per_km"]]


def comparable_edges(setup: Setup, cfg: dict) -> np.ndarray:
    att = junction_attributes(setup.net, cfg)
    hc = setup.net.edges["highway_class"].astype(str).str.replace("_link", "", regex=False)
    m = (att["phases"] > 0) & hc.isin(["trunk", "primary"]).to_numpy() & (setup.net.length_m >= 40)
    return np.where(m)[0]


def sim_distribution(res: dict, setup: Setup) -> pd.DataFrame:
    c = res["collected"]
    e = c["edges"]
    ts = c["timestamps"]
    sel = (ts.hour >= 7) & (ts.hour < 19) & ~ts.day_of_week.isin([4, 5])
    tt, out, occ = c["tt"][sel], c["outflow"][sel], c["occupancy"][sel]
    L = setup.net.length_m[e]
    speed = (L / tt) * 3.6
    flow = out * 12.0
    dens = occ / (L / 1000.0)
    m = out > 0.5
    edge = np.broadcast_to(np.asarray(e)[None, :], out.shape)
    return pd.DataFrame({"speed": speed[m], "flow": flow[m], "density": dens[m], "edge": edge[m]})


def score(sim: pd.DataFrame, ref: pd.DataFrame) -> dict:
    iqr_s = ref["speed"].quantile(0.75) - ref["speed"].quantile(0.25)
    iqr_f = ref["flow"].quantile(0.75) - ref["flow"].quantile(0.25)
    ds = sim["speed"].median() - ref["speed"].median()
    df = sim["flow"].median() - ref["flow"].median()
    w = wasserstein_distance(sim["speed"].clip(upper=60), ref["speed"])
    return {"sim_speed_median": float(sim["speed"].median()), "sim_speed_p25": float(sim["speed"].quantile(0.25)),
            "sim_speed_p75": float(sim["speed"].quantile(0.75)), "sim_flow_median": float(sim["flow"].median()),
            "sim_flow_p25": float(sim["flow"].quantile(0.25)), "sim_flow_p75": float(sim["flow"].quantile(0.75)),
            "sim_density_median": float(sim["density"].median()),
            # site-selection check: DhaTraX cameras sit on busy approaches, so compare with the busiest simulated approaches too
            "sim_edge_median_flow_p90": float(sim.groupby("edge")["flow"].median().quantile(0.9)) if "edge" in sim else float("nan"),
            "sim_edge_median_flow_max": float(sim.groupby("edge")["flow"].median().max()) if "edge" in sim else float("nan"),
            "speed_median_diff": float(ds), "flow_median_diff": float(df), "speed_wasserstein": float(w),
            "score": float(abs(ds) / iqr_s + abs(df) / iqr_f + w / iqr_s), "n_sim": int(len(sim))}


def apply(cfg: dict, params: dict) -> dict:
    c = copy.deepcopy(cfg)
    c["junctions"]["green_scale"] = params.get("green_scale", c["junctions"]["green_scale"])
    c["junctions"]["cycle_s"] = params.get("cycle_s", c["junctions"]["cycle_s"])
    sc = params.get("sat_scale", 1.0)
    c["capacity_v2"]["saturation_flow_vphpl"] = {k: v * sc for k, v in c["capacity_v2"]["saturation_flow_vphpl"].items()}
    return c


def run_one(cfg: dict, params: dict, ref: pd.DataFrame, seed: int = 42, days: int = 1, controlled: bool = True) -> tuple[dict, dict, Setup]:
    c = apply(cfg, params)
    setup = Setup(c, seed)
    edges = comparable_edges(setup, c)
    res = simulate(c, QueueModelV2, setup, days, params["demand"], seed=seed, controlled=controlled, collect_edges=edges)
    s = res["summary"]
    sim = sim_distribution(res, setup)
    row = {**params, "seed": seed, "days": days, "controlled": controlled, "n_comparable_edges": int(len(edges)),
           **score(sim, ref),
           **{k: s[k] for k in ["generated_trips", "completed_trips", "unfinished_trips", "network_speed_kph_07_19",
                                "median_trip_time_min", "p95_trip_time_min", "max_standstill_edges", "total_queue_veh_h",
                                "total_origin_wait_veh_h", "max_abs_conservation_residual", "runtime_s"]}}
    row["unfinished_share"] = row["unfinished_trips"] / max(row["generated_trips"], 1)
    row["feasible"] = bool(row["unfinished_share"] <= 0.01 and row["max_abs_conservation_residual"] < 1e-3)
    LOG.info("%s seed=%d: speed %.1f (ref %.1f), flow %.0f (ref %.0f), unfinished %.2f%%, score %.2f, %.0fs",
             params, seed, row["sim_speed_median"], ref["speed"].median(), row["sim_flow_median"], ref["flow"].median(),
             100 * row["unfinished_share"], row["score"], row["runtime_s"])
    return row, res, setup


def v2_config_at_v1_demand() -> dict:
    """V2 configuration with the demand level reset to the V1 reference (130,000 trips/day), so that the
    experiment multipliers keep their meaning after the calibrated V2 demand was written to the config."""
    c = load_config(version="v2")
    c["demand"]["base_daily_trips"] = load_config()["demand"]["base_daily_trips"]
    return c


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quick", action="store_true")
    a = p.parse_args()
    cfg = v2_config_at_v1_demand()
    ref = dhatrax_reference()
    base = {"demand": 1.0, "green_scale": 1.0, "sat_scale": 1.0, "cycle_s": 180}
    rows = []

    def add(params: dict, stage: str, **kw):
        row, res, setup = run_one(cfg, {**base, **params}, ref, **kw)
        row["stage"] = stage
        rows.append(row)
        return row, res, setup

    add({}, "1_baseline_v1_demand")
    demands = [0.45, 0.55, 0.65] if a.quick else [0.4, 0.45, 0.5, 0.55, 0.6, 0.65]
    for m in demands:
        add({"demand": m}, "2_sensitivity_demand")
    if not a.quick:
        for gs in [0.9, 1.1, 1.25]:
            add({"demand": 0.5, "green_scale": gs}, "2_sensitivity_green_scale")
        for ss in [0.9, 1.1]:
            add({"demand": 0.5, "sat_scale": ss}, "2_sensitivity_saturation_flow")
        for cy in [120, 240]:
            add({"demand": 0.5, "cycle_s": cy}, "2_sensitivity_cycle")
        for m in [0.5, 0.55, 0.6, 0.65]:
            for gs in [1.1, 1.25]:
                add({"demand": m, "green_scale": gs}, "3_joint_grid")
    df = pd.DataFrame(rows)
    feas = df[df["feasible"]].sort_values("score")
    short = feas.head(2)
    LOG.info("Shortlist:\n%s", short[["demand", "green_scale", "sat_scale", "cycle_s", "score", "sim_speed_median", "sim_flow_median"]])
    for _, r in short.iterrows():
        params = {k: r[k] for k in ["demand", "green_scale", "sat_scale", "cycle_s"]}
        for sd in ([43] if a.quick else [43, 44]):
            add(params, "5_multi_seed", seed=sd)
    df = pd.DataFrame(rows)
    # select: best mean score over seeds among shortlisted, all seeds feasible
    grp = df[df["stage"].isin(["5_multi_seed"]) | df.index.isin(short.index)]
    agg = grp.groupby(["demand", "green_scale", "sat_scale", "cycle_s"]).agg(score=("score", "mean"), score_sd=("score", "std"),
                                                                          feasible=("feasible", "all"), n=("score", "size")).reset_index()
    agg = agg[agg["feasible"]].sort_values("score")
    sel = agg.iloc[0].to_dict() if len(agg) else short.iloc[0].to_dict()
    params = {k: float(sel[k]) for k in ["demand", "green_scale", "sat_scale", "cycle_s"]}
    row3, res3, setup3 = add(params, "6_three_day_uncontrolled", days=3 if not a.quick else 2, controlled=False)
    ts3 = res3["timeseries"]
    night = ts3[(ts3["timestamp"].dt.hour >= 3) & (ts3["timestamp"].dt.hour < 5) & (ts3["timestamp"].dt.day > ts3["timestamp"].dt.day.min())]
    overnight_ok = bool((night["standstill_edges"] == 0).all()) if len(night) else None
    df = pd.DataFrame(rows)
    (CAL / "experiments").mkdir(parents=True, exist_ok=True)
    df.to_csv(CAL / "experiments" / "calibration_runs.csv", index=False, lineterminator="\n")

    # leave-one-site-out: score of the selected config against each site and the others
    sim_sel = sim_distribution(res3, setup3)
    loso = {}
    for site in ref["site"].unique():
        loso[site] = {"held_out_site": score(sim_sel, ref[ref["site"] == site]),
                      "other_sites": score(sim_sel, ref[ref["site"] != site])}
    sel_cfg = apply(cfg, params)
    write_json(CAL / "selected" / "selected_configuration.json", {
        "selected_parameters": params,
        "base_daily_trips": float(cfg["demand"]["base_daily_trips"] * params["demand"]),
        "selection_rule": "lowest mean score over seeds 42-44 among feasible shortlisted configurations",
        "shortlist": agg.to_dict("records"),
        "three_day_check": {k: row3[k] for k in ["unfinished_share", "max_standstill_edges", "network_speed_kph_07_19", "score",
                                                   "sim_speed_median", "sim_flow_median"]} | {"overnight_recovery_no_standstill_03_05": overnight_ok},
        "leave_one_site_out": loso,
        "dhatrax_reference": {"speed_median": float(ref["speed"].median()), "speed_p25": float(ref["speed"].quantile(0.25)),
                              "speed_p75": float(ref["speed"].quantile(0.75)), "flow_median": float(ref["flow"].median()),
                              "flow_p25": float(ref["flow"].quantile(0.25)), "flow_p75": float(ref["flow"].quantile(0.75)), "n": int(len(ref))},
        "caveat": "DhaTraX covers three camera approaches on three single days; it is a contextual calibration reference, not ground truth for the 517 simulated roads. No independent holdout data exist; the leave-one-site-out scores reuse the same small sample.",
        "junctions": sel_cfg["junctions"], "capacity_v2": sel_cfg["capacity_v2"],
    })
    # charts
    charts = CAL / "comparisons" / "charts"
    charts.mkdir(parents=True, exist_ok=True)
    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2))
    bins = np.linspace(0, 40, 41)
    axes[0].hist(ref["speed"], bins=bins, density=True, alpha=0.6, label="DhaTraX OBSERVED (q/k, 3 approaches)")
    axes[0].hist(sim_sel["speed"].clip(upper=40), bins=bins, density=True, alpha=0.6, label="V2 SIMULATED (controlled approaches)")
    axes[0].set_xlabel("space-mean speed (km/h), 07-19")
    axes[1].hist(ref["flow"], bins=30, density=True, alpha=0.6, label="DhaTraX OBSERVED")
    axes[1].hist(sim_sel["flow"], bins=30, density=True, alpha=0.6, label="V2 SIMULATED")
    axes[1].set_xlabel("approach flow (veh/h), 5-min intervals, 07-19")
    for ax in axes:
        ax.legend(fontsize=7)
        ax.grid(alpha=0.3)
    fig.suptitle(f"Calibration: selected V2 configuration {params}", fontsize=9)
    fig.tight_layout()
    fig.savefig(charts / "calibration_selected_vs_dhatrax.png", dpi=120)
    plt.close(fig)
    sens = df[df["stage"] == "2_sensitivity_demand"].sort_values("demand")
    fig, ax = plt.subplots(figsize=(6.5, 4))
    ax.plot(sens["demand"], sens["sim_speed_median"], "o-", label="V2 approach speed median (SIMULATED)")
    ax.axhline(ref["speed"].median(), color="k", ls="--", label="DhaTraX q/k median (OBSERVED)")
    ax.axhspan(ref["speed"].quantile(0.25), ref["speed"].quantile(0.75), color="grey", alpha=0.2, label="DhaTraX IQR")
    ax2 = ax.twinx()
    ax2.plot(sens["demand"], 100 * sens["unfinished_share"], "s:", color="tab:red", label="unfinished trips (%)")
    ax.set_xlabel("demand multiplier (x 130,000 trips/day)")
    ax.set_ylabel("km/h")
    ax2.set_ylabel("unfinished at day end (%)", color="tab:red")
    ax.legend(fontsize=7, loc="upper right")
    ax.grid(alpha=0.3)
    fig.tight_layout()
    fig.savefig(charts / "calibration_demand_sensitivity.png", dpi=120)
    plt.close(fig)
    print(read_json(CAL / "selected" / "selected_configuration.json")["selected_parameters"])


if __name__ == "__main__":
    main()
