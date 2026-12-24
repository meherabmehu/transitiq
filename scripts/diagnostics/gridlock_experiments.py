"""Controlled gridlock experiments: demand sweeps and timestep sensitivity, V1 vs V2 engine.

One controlled weekday (no random incidents, rain or demand events), seed 42,
demand = base_daily_trips (130,000, the V1 calibrated level) x multiplier.

Outputs
  datasets/calibration/experiments/gridlock_baseline.csv     one row per run
  datasets/calibration/experiments/gridlock_diagnostics.json first-failure analysis
  datasets/calibration/experiments/gridlock_timeseries.parquet
  datasets/calibration/comparisons/charts/gridlock_*.png

Usage: python scripts/diagnostics/gridlock_experiments.py [--quick]
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, get_logger, load_config, write_json  # noqa: E402
from scripts.diagnostics.sim_harness import Setup, simulate  # noqa: E402
from scripts.generation.queue_model import QueueModel  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2  # noqa: E402

LOG = get_logger("gridlock")
EXP = DATASETS / "calibration" / "experiments"
CHARTS = DATASETS / "calibration" / "comparisons" / "charts"
SIM_LABEL = "SIMULATED (synthetic, controlled weekday, seed 42)"


def run_set(label: str, cfg: dict, engine, setup: Setup, mults: list[float], dts: list[int] | None = None,
            keep_ts: set[float] | None = None, sim_overrides: dict | None = None) -> tuple[list[dict], list[pd.DataFrame], dict]:
    rows, tss, edges = [], [], {}
    for m in mults:
        for dt in (dts or [cfg["simulation"]["substep_seconds"]]):
            c = copy.deepcopy(cfg)
            c["simulation"]["substep_seconds"] = dt
            c["simulation"].update(sim_overrides or {})
            r = simulate(c, engine, setup, 1, m)
            s = r["summary"]
            s.update({"engine": label, "substep_s": dt, "storage_floor_substeps": c["simulation"].get("storage_floor_substeps")})
            rows.append(s)
            LOG.info("%s m=%.2f dt=%ds: completed %.0f, unfinished %.0f, released %.0f, speed %.1f km/h, %.1fs",
                     label, m, dt, s["completed_trips"], s["unfinished_trips"], s["diverted_gridlock"], s["network_speed_kph_07_19"], s["runtime_s"])
            if keep_ts and m in keep_ts and dt == cfg["simulation"]["substep_seconds"]:
                tss.append(r["timeseries"].assign(engine=label, demand_multiplier=m, substep_s=dt))
                edges[(label, m)] = r["edges"]
    return rows, tss, edges


def plot_sweeps(df: pd.DataFrame) -> None:
    sw = df[df["experiment"] == "demand_sweep"]
    fig, axes = plt.subplots(2, 2, figsize=(11, 8))
    for eng, g in sw.groupby("engine"):
        g = g.sort_values("demand_multiplier")
        axes[0, 0].plot(g["demand_multiplier"], g["completed_trips"] / 1000, "o-", label=eng)
        axes[0, 1].plot(g["demand_multiplier"], g["network_speed_kph_07_19"], "o-", label=f"{eng}: network space-mean")
        axes[0, 1].plot(g["demand_multiplier"], g["reported_speed_kph_07_19"], "x--", label=f"{eng}: reported edge speed")
        axes[1, 0].plot(g["demand_multiplier"], g["total_queue_veh_h"] / 1000, "o-", label=eng)
        axes[1, 1].plot(g["demand_multiplier"], 100 * g["completed_trips"] / g["generated_trips"], "o-", label=eng)
    for ax, (t, y) in zip(axes.ravel(), [("Completed trips vs demand", "completed trips (thousand / day)"),
                                         ("Speed vs demand (07-19)", "km/h"),
                                         ("Queue vs demand", "queued vehicle-hours (thousand)"),
                                         ("Trip completion vs demand", "completed / generated (%)")]):
        ax.set_title(t)
        ax.set_xlabel("demand multiplier (x 130,000 trips/day)")
        ax.set_ylabel(y)
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7)
    fig.suptitle(f"Gridlock experiments - {SIM_LABEL}", fontsize=10)
    fig.tight_layout()
    fig.savefig(CHARTS / "gridlock_demand_sweeps.png", dpi=120)
    plt.close(fig)

    dts = df[df["experiment"] == "timestep_sensitivity"]
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for eng, g in dts.groupby("engine"):
        g = g.sort_values("substep_s")
        ax.plot(g["substep_s"], g["network_speed_kph_07_19"], "o-", label=f"{eng} network space-mean (m={g['demand_multiplier'].iloc[0]})")
        ax.plot(g["substep_s"], g["reported_speed_kph_07_19"], "x--", label=f"{eng} reported edge speed")
    ax.set_xlabel("internal substep (s)")
    ax.set_ylabel("speed 07-19 (km/h)")
    ax.set_title(f"Timestep sensitivity - {SIM_LABEL}", fontsize=9)
    ax.grid(alpha=0.3)
    ax.legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(CHARTS / "gridlock_timestep_sensitivity.png", dpi=120)
    plt.close(fig)


def plot_timeseries(ts: pd.DataFrame) -> None:
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for (eng, m), g in ts.groupby(["engine", "demand_multiplier"]):
        h = g["timestamp"].dt.hour + g["timestamp"].dt.minute / 60
        axes[0].plot(h, g["in_network"] + g["waiting_at_origin"], label=f"{eng} x{m}")
        axes[1].plot(h, g["total_queue"], label=f"{eng} x{m}")
    axes[0].set_title("Vehicles in network + waiting at origin")
    axes[1].set_title("Total queued vehicles (mean per interval)")
    for ax in axes:
        ax.set_xlabel("hour of day")
        ax.grid(alpha=0.3)
        ax.legend(fontsize=7)
    fig.suptitle(f"Network occupancy and queue growth - {SIM_LABEL}", fontsize=10)
    fig.tight_layout()
    fig.savefig(CHARTS / "gridlock_occupancy_timeseries.png", dpi=120)
    plt.close(fig)


def plot_blocked_map(edges: pd.DataFrame, value: str, title: str, fname: str) -> None:
    import geopandas as gpd

    g = gpd.read_file(PROCESSED / "sim_edges.geojson")
    g = g.merge(edges[["road_id", value]], on="road_id", how="left")
    fig, ax = plt.subplots(figsize=(7, 7))
    g.plot(ax=ax, color="lightgrey", linewidth=0.8)
    hot = g[g[value] > 0]
    if len(hot):
        hot.plot(ax=ax, column=value, cmap="viridis_r", linewidth=2.5, legend=True, legend_kwds={"shrink": 0.6, "label": value})
    ax.set_title(title, fontsize=9)
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(CHARTS / fname, dpi=120)
    plt.close(fig)


def v2_config_at_v1_demand() -> dict:
    """V2 configuration with the demand level reset to the V1 reference (130,000 trips/day), so that the
    experiment multipliers keep their meaning after the calibrated V2 demand was written to the config."""
    c = load_config(version="v2")
    c["demand"]["base_daily_trips"] = load_config()["demand"]["base_daily_trips"]
    return c


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--quick", action="store_true", help="fewer runs (smoke test)")
    a = p.parse_args()
    EXP.mkdir(parents=True, exist_ok=True)
    CHARTS.mkdir(parents=True, exist_ok=True)
    cfg1, cfg2 = load_config(), v2_config_at_v1_demand()
    cfg2["junctions"]["cycle_s"] = 180  # engine diagnosis uses the pre-calibration signal cycle (see calibration_report.md)
    s1, s2 = Setup(cfg1, 42), Setup(cfg2, 42)

    m1 = [0.5, 1.0, 1.5] if a.quick else [0.5, 0.75, 1.0, 1.1, 1.2, 1.3, 1.5, 1.75, 2.0]
    m2 = [0.5, 0.7, 0.9] if a.quick else [0.4, 0.45, 0.5, 0.55, 0.6, 0.7, 0.8, 1.0]
    rows, tss = [], []
    r, t, e1 = run_set("v1", cfg1, QueueModel, s1, m1, keep_ts={1.0, 1.5, 2.0})
    rows += [dict(x, experiment="demand_sweep") for x in r]
    tss += t
    r, _, _ = run_set("v1", cfg1, QueueModel, s1, [1.0], dts=[60, 30, 15] if a.quick else [60, 30, 15, 10, 5])
    rows += [dict(x, experiment="timestep_sensitivity") for x in r]
    r, t, e2 = run_set("v2", cfg2, QueueModelV2, s2, m2, keep_ts={0.5, 0.6, 0.8, 1.0})
    rows += [dict(x, experiment="demand_sweep") for x in r]
    tss += t
    r, _, _ = run_set("v2", cfg2, QueueModelV2, s2, [0.5], dts=[30, 10] if a.quick else [30, 20, 10, 5])
    rows += [dict(x, experiment="timestep_sensitivity") for x in r]
    # storage-floor diagnosis: a floor expressed in substeps of discharge makes storage depend on the timestep
    for fl in ([1, 2] if a.quick else [1, 2, 4]):
        r, _, _ = run_set("v2", cfg2, QueueModelV2, s2, [0.6], dts=[10, 5] if a.quick else [20, 10, 5], sim_overrides={"storage_floor_substeps": fl})
        rows += [dict(x, experiment="storage_floor_sensitivity") for x in r]

    df = pd.DataFrame(rows)
    cols = ["experiment", "engine", "demand_multiplier", "substep_s"] + [c for c in df.columns if c not in ("experiment", "engine", "demand_multiplier", "substep_s")]
    df[cols].to_csv(EXP / "gridlock_baseline.csv", index=False, lineterminator="\n")
    ts = pd.concat(tss, ignore_index=True)
    ts.to_parquet(EXP / "gridlock_timeseries.parquet", index=False)
    plot_sweeps(df)
    plot_timeseries(ts)

    diag: dict = {"note": "Synthetic controlled experiments. 'diverted_gridlock' = vehicles deleted by the V1 gridlock release.",
                  "first_failure": {}}
    for (eng, m), ed in {**e1, **e2}.items():
        key = f"{eng}_x{m}"
        col = "released_veh" if eng == "v1" else "standstill_intervals"
        top = ed.sort_values(col, ascending=False).head(10)
        diag["first_failure"][key] = {
            "metric": col,
            "edges_affected": int((ed[col] > 0).sum()),
            "top_edges": top[["road_id", "road_name", "highway_class", "length_m", "storage_veh", "capacity_vph", col, "max_queue_veh"]].to_dict("records"),
            "short_edges_share_of_affected": float((ed.loc[ed[col] > 0, "length_m"] < 25).mean()) if (ed[col] > 0).any() else None,
        }
    v1 = df[(df["engine"] == "v1") & (df["experiment"] == "demand_sweep")].sort_values("demand_multiplier")
    first = v1[v1["diverted_gridlock"] > 1]
    diag["v1_first_multiplier_with_vehicle_deletion"] = float(first["demand_multiplier"].iloc[0]) if len(first) else None
    v2 = df[(df["engine"] == "v2") & (df["experiment"] == "demand_sweep")].sort_values("demand_multiplier")
    coll = v2[v2["unfinished_trips"] > 0.05 * v2["generated_trips"]]
    diag["v2_first_multiplier_with_over_5pct_unfinished"] = float(coll["demand_multiplier"].iloc[0]) if len(coll) else None
    write_json(EXP / "gridlock_diagnostics.json", diag)
    if (("v1", 1.5) in e1):
        plot_blocked_map(e1[("v1", 1.5)], "released_veh", f"V1 x1.5: vehicles deleted by gridlock release - {SIM_LABEL}", "gridlock_v1_released_map.png")
    if (("v2", 0.8) in e2):
        plot_blocked_map(e2[("v2", 0.8)], "standstill_intervals", f"V2 x0.8: standstill intervals per edge - {SIM_LABEL}", "gridlock_v2_standstill_map.png")
    fl = df[df["experiment"] == "storage_floor_sensitivity"]
    diag["v2_storage_floor_sensitivity_x0.6"] = fl[["storage_floor_substeps", "substep_s", "network_speed_kph_07_19", "unfinished_trips",
                                                     "max_standstill_edges"]].to_dict("records")
    write_json(EXP / "gridlock_diagnostics.json", diag)
    LOG.info("Wrote %s", EXP / "gridlock_baseline.csv")
    print(json.dumps({k: v for k, v in diag.items() if k != "first_failure"}, indent=1))


if __name__ == "__main__":
    main()
