"""V1 vs V2 benchmark on the generated datasets, plus the twelve comparison charts.

Inputs : datasets/synthetic (V1), datasets/synthetic/v2 (V2), datasets/calibration/{dhatrax_summary.json, experiments/*}
Outputs: datasets/calibration/comparisons/v1_vs_v2.csv, v1_vs_v2.json, charts/cmp_*.png

All dataset values are SIMULATED; DhaTraX values are OBSERVED (3 camera approaches). Every chart says which is which.
Usage: python scripts/diagnostics/compare_versions.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, dataset_dirs, get_logger, load_config, read_json, write_json  # noqa: E402

LOG = get_logger("compare")
OUT = DATASETS / "calibration" / "comparisons"
CH = OUT / "charts"
COL = {"v1": "#7f7f7f", "v2": "#1f5fa8", "obs": "#d95f02"}
SIMTAG = "SIMULATED"
V2_CLASSES = ["free", "light", "moderate", "heavy", "severe", "closed", "unknown"]
COLS = ["timestamp", "road_id", "hour", "is_weekend", "is_peak_hour", "length_m", "free_flow_speed_kph", "avg_speed_kph", "flow_vph",
        "true_queue_vehicles", "travel_time_sec", "free_flow_time_sec", "volume_capacity_ratio", "congestion_level", "data_quality_flag",
        "outflow_5min", "occupancy_start_vehicles", "running_vehicles", "road_closed"]
V2_EXTRA = ["true_speed_kph", "true_travel_time_sec", "congestion_class", "true_congestion_class", "true_standstill", "signal_delay_sec", "queue_delay_sec"]


def load(version: str) -> tuple[pd.DataFrame, dict]:
    syn = dataset_dirs(version)["synthetic"]
    pf = pq.ParquetFile(syn / "historical_traffic.parquet")
    cols = COLS + (V2_EXTRA if version == "v2" else [])
    parts = []
    for rg in range(pf.num_row_groups):
        d = pf.read_row_group(rg, columns=cols).to_pandas()
        for c in d.columns:
            if d[c].dtype == "float64":
                d[c] = d[c].astype("float32")
        parts.append(d)
    df = pd.concat(parts, ignore_index=True)
    if version == "v1":  # V1 has no separate ground truth: its model speed is the noise-free basis of avg_speed_kph
        df["true_travel_time_sec"] = np.nan
    meta = read_json(syn / "generation_metadata.json")
    return df, meta


def network_speed(df: pd.DataFrame, by: pd.Series | None = None) -> pd.Series | float:
    """Space-mean speed = VKT / VHT from edge outflow x length and mean occupancy x interval."""
    occ = (df["occupancy_start_vehicles"].astype(float) + df["running_vehicles"].astype(float) + df["true_queue_vehicles"].astype(float)) / 2.0
    vkt = df["outflow_5min"].astype(float) * df["length_m"].astype(float) / 1000.0
    vht = occ * (5 / 60)
    if by is None:
        return float(vkt.sum() / vht.sum())
    return vkt.groupby(by).sum() / vht.groupby(by).sum()


def comparable_mask(df: pd.DataFrame, att: pd.DataFrame) -> np.ndarray:
    hc = att["highway_class"].astype(str).str.replace("_link", "", regex=False)
    ok = att.loc[(att["phases"] > 0) & hc.isin(["trunk", "primary"]) & (att["length_m"] >= 40), "road_id"]
    ts = df["timestamp"]
    return (df["road_id"].isin(set(ok)) & (ts.dt.hour >= 7) & (ts.dt.hour < 19) & ~df["is_weekend"] & (df["outflow_5min"] > 0.5)).to_numpy()


def metrics(v: str, df: pd.DataFrame, meta: dict, cfg: dict) -> dict:
    syn = dataset_dirs(v)["synthetic"]
    ns = pd.read_parquet(syn / "network_state.parquet")
    od = pq.read_table(syn / "od_demand.parquet", columns=["realized_trips"]).to_pandas()
    spd = df["avg_speed_kph"].astype(float)
    h = df["hour"]
    day = (h >= 7) & (h < 19)
    am = (h >= 8) & (h < 10) & ~df["is_weekend"]
    pm = (h >= 17) & (h < 19) & ~df["is_weekend"]
    off = (h >= 11) & (h < 16) & ~df["is_weekend"]
    ratio = spd / df["free_flow_speed_kph"]
    lv = cfg["congestion_levels"]
    v1_level_severe = (ratio < lv["moderate"]).mean() * 100  # V1 four-level 'severe' (< moderate threshold) on observed rows
    last = ns.iloc[-1]
    ns = ns.assign(day=ns["timestamp"].dt.date)
    completed_day = ns.groupby("day")["cum_completed"].last().diff().fillna(ns.groupby("day")["cum_completed"].last().iloc[0])
    load_ = ns["cum_in_network"] + ns["cum_waiting_at_origin"]
    daily_trips = cfg["demand"]["base_daily_trips"]
    rec = []
    for _, g in ns.assign(load=load_).groupby("day"):
        after = g[g["timestamp"].dt.hour >= 19]
        ok = after[after["load"] < 0.01 * daily_trips]
        rec.append((ok["timestamp"].iloc[0] - after["timestamp"].iloc[0]).total_seconds() / 60 if len(ok) and len(after) else np.nan)
    tti = (df["travel_time_sec"] / df["free_flow_time_sec"]).astype(float)
    files = {p.name: p.stat().st_size for p in syn.glob("*.parquet")}
    m = {
        "dataset_version": v, "road_count": int(df["road_id"].nunique()), "simulated_days": int(meta["days"]),
        "observation_rows": int(len(df)), "observed_speed_rows": int(spd.notna().sum()), "trip_count": int(od["realized_trips"].sum()),
        "observed_speed_mean_kph": float(spd.mean()), "observed_speed_median_kph": float(spd.median()),
        "observed_speed_q1_kph": float(spd.quantile(0.25)), "observed_speed_q3_kph": float(spd.quantile(0.75)),
        "observed_speed_median_07_19_kph": float(spd[day].median()),
        "morning_peak_08_10_weekday_median_kph": float(spd[am].median()), "evening_peak_17_19_weekday_median_kph": float(spd[pm].median()),
        "offpeak_11_16_weekday_median_kph": float(spd[off].median()),
        "network_space_mean_speed_07_19_kph": network_speed(df[day.to_numpy()]),
        "network_space_mean_speed_weekday_am_peak_kph": network_speed(df[am.to_numpy()]),
        "speed_ratio_median": float(ratio.median()),
        "severe_share_v1_definition_pct": float(v1_level_severe),
        "mean_queue_vehicles_per_road": float(df["true_queue_vehicles"].mean()), "max_queue_vehicles": float(df["true_queue_vehicles"].max()),
        "edge_travel_time_index_median": float(tti.median()), "edge_travel_time_index_p95": float(tti.quantile(0.95)),
        "completed_trips": float(last["cum_completed"]), "unfinished_trips_at_end": float(last["cum_in_network"] + last["cum_waiting_at_origin"]),
        "throughput_completed_per_day_mean": float(completed_day.mean()),
        "origin_backlog_max_vehicles": float(ns["cum_waiting_at_origin"].max()),
        "origin_backlog_vehicle_hours": float(ns["cum_waiting_at_origin"].sum() * 5 / 60),
        "vehicles_deleted_by_gridlock_rule": float(last["cum_diverted_gridlock"]),
        "intervals_with_gridlock_deletion": int((ns["cum_diverted_gridlock"].diff().fillna(0) > 0.5).sum()),
        "recovery_minutes_after_19h_median": float(np.nanmedian(rec)) if np.isfinite(rec).any() else None,
        "days_not_recovered_by_midnight": int(np.isnan(rec).sum()),
        "missing_speed_pct": float(spd.isna().mean() * 100),
        "network_conservation_residual_max": float((ns["cum_generated"] - (ns["cum_completed"] + ns["cum_diverted_closure"] + ns["cum_diverted_gridlock"]
                                                    + ns["cum_unserved"] + ns["cum_in_network"] + ns["cum_waiting_at_origin"])).abs().max()),
        "generation_runtime_s": float(meta.get("runtime_s", np.nan)), "parquet_bytes_total": int(sum(files.values())), "parquet_files": files,
    }
    if v == "v2":
        cls = df["congestion_class"].value_counts(normalize=True) * 100
        m["congestion_class_share_pct"] = {k: float(cls.get(k, 0.0)) for k in V2_CLASSES}
        nc = df.loc[~df["road_id"].isin(set(pd.read_parquet(dataset_dirs("v2")["synthetic"] / "road_attributes_v2.parquet")
                                             .query("is_junction_connector")["road_id"])), "congestion_class"]
        m["congestion_class_share_excl_connectors_pct"] = {k: float(x) for k, x in (nc.value_counts(normalize=True) * 100).items()}
        m["severe_share_v2_definition_pct"] = float(cls.get("severe", 0.0))
        m["standstill_road_intervals"] = int(df["true_standstill"].sum())
        m["true_speed_median_07_19_kph"] = float(df.loc[day, "true_speed_kph"].median())
        m["signal_delay_share_of_travel_time_07_19"] = float(df.loc[day, "signal_delay_sec"].sum() / df.loc[day, "true_travel_time_sec"].sum())
        m["queue_delay_share_of_travel_time_07_19"] = float(df.loc[day, "queue_delay_sec"].sum() / df.loc[day, "true_travel_time_sec"].sum())
    else:
        lvl = df["congestion_level"].value_counts(normalize=True) * 100
        m["congestion_level_share_pct"] = {str(int(k)): float(x) for k, x in lvl.sort_index().items()}
    return m


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    CH.mkdir(parents=True, exist_ok=True)
    cfg1, cfg2 = load_config(), load_config(version="v2")
    att = pd.read_parquet(dataset_dirs("v2")["synthetic"] / "road_attributes_v2.parquet")
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["road_id", "highway_class", "length_m"])
    att = att.merge(edges, on="road_id")
    data, M = {}, {}
    for v, c in (("v1", cfg1), ("v2", cfg2)):
        df, meta = load(v)
        data[v] = df
        M[v] = metrics(v, df, meta, c)
        LOG.info("%s metrics computed", v)
    ref = read_json(DATASETS / "calibration" / "dhatrax_summary.json")["daytime_07_19"]
    dh = pd.read_csv(DATASETS / "raw" / "external" / "dhatrax" / "Traffic_Analysis" / "combined_traffic_5min.csv")
    dh = dh[dh["is_complete_interval"]]
    hh = pd.to_datetime(dh["interval_start"]).dt.hour
    dh = dh[(hh >= 7) & (hh < 19)]
    dh_speed = dh["flow_rate_veh_per_hour"] / dh["density_veh_per_km"]
    comp = {}
    for v in ("v1", "v2"):
        df = data[v]
        mk = comparable_mask(df, att)
        sp = (df.loc[mk, "length_m"] / df.loc[mk, "travel_time_sec"] * 3.6).dropna()
        comp[v] = sp
        M[v]["comparable_approach_speed_median_kph"] = float(sp.median())
        M[v]["comparable_approach_flow_median_vph"] = float(df.loc[mk, "flow_vph"].median())
        M[v]["comparable_rows"] = int(mk.sum())
    M["dhatrax_observed"] = {"space_mean_speed_median_kph": ref["space_mean_speed_kmh"]["median"], "flow_median_vph": ref["flow_veh_h"]["median"],
                             "n_intervals": ref["space_mean_speed_kmh"]["n"], "note": "OBSERVED, 3 signalized approaches, 3 single days"}
    flat = []
    for k in M["v1"]:
        if isinstance(M["v1"][k], dict):
            continue
        flat.append({"metric": k, "v1": M["v1"].get(k), "v2": M["v2"].get(k)})
    for k in M["v2"]:
        if k not in M["v1"] and not isinstance(M["v2"][k], dict):
            flat.append({"metric": k, "v1": None, "v2": M["v2"][k]})
    pd.DataFrame(flat).to_csv(OUT / "v1_vs_v2.csv", index=False, lineterminator="\n")
    abl = DATASETS / "calibration" / "experiments" / "ablation.csv"
    M["ablation_controlled_weekday"] = pd.read_csv(abl).to_dict("records") if abl.exists() else None
    M["notes"] = ["V1 and V2 use the same network, seed, incident schedule, rain and demand events; V2 demand level differs (calibrated).",
                  "Speeds are SIMULATED. 'observed_*' means the simulated sensor layer (with noise and missingness), not real observations.",
                  "Network space-mean speed = sum(outflow x length) / sum(mean occupancy x interval)."]
    write_json(OUT / "v1_vs_v2.json", M)

    # ---------------- charts ----------------
    src = f"Source: TransitIQ {SIMTAG} datasets V1 / V2 (seed 42, 30 days)"
    def save(fig, name, extra=""):
        fig.text(0.01, 0.005, src + extra, fontsize=7, color="#555")
        fig.tight_layout(rect=(0, 0.03, 1, 1))
        fig.savefig(CH / name, dpi=120)
        plt.close(fig)

    # 1 hourly speed
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for v in ("v1", "v2"):
        df = data[v][~data[v]["is_weekend"]]
        ax.plot(df.groupby("hour")["avg_speed_kph"].median(), "-", color=COL[v], label=f"{v.upper()} median edge speed (simulated sensor)")
        ax.plot(network_speed(df, df["hour"]), "--", color=COL[v], label=f"{v.upper()} network space-mean speed (VKT/VHT)")
    ax.axhline(ref["space_mean_speed_kmh"]["median"], color=COL["obs"], ls=":", label="DhaTraX OBSERVED space-mean speed, 07-19 median")
    ax.set(xlabel="hour of day (weekdays)", ylabel="speed (km/h)", title="1. Hourly speed, V1 vs V2")
    ax.legend(fontsize=7); ax.grid(alpha=0.3)
    save(fig, "cmp_01_hourly_speed.png")
    # 2 DhaTraX vs comparable
    fig, ax = plt.subplots(figsize=(8, 4.5))
    bins = np.linspace(0, 45, 46)
    ax.hist(dh_speed.clip(upper=45), bins, density=True, histtype="stepfilled", alpha=0.35, color=COL["obs"], label=f"DhaTraX OBSERVED q/k (n={len(dh_speed)})")
    for v in ("v1", "v2"):
        ax.hist(comp[v].clip(upper=45), bins, density=True, histtype="step", lw=2, color=COL[v], label=f"{v.upper()} SIMULATED comparable approaches (n={len(comp[v]):,})")
    ax.set(xlabel="space-mean speed (km/h), weekday 07-19, signalized trunk/primary approaches >= 40 m", ylabel="density",
           title="2. Observed vs simulated approach speed distributions")
    ax.legend(fontsize=7)
    save(fig, "cmp_02_dhatrax_vs_simulated_speed.png", "; DhaTraX v1.0 (Roy & Enam 2026, CC BY 4.0)")
    # 3 congestion classes
    fig, axes = plt.subplots(1, 2, figsize=(11, 4))
    l1 = M["v1"]["congestion_level_share_pct"]
    axes[0].bar(["free", "light", "moderate", "severe"], [l1.get(str(i), 0) for i in range(4)], color=COL["v1"])
    axes[0].set(title="V1 four-level label (share of rows with speed)", ylabel="%")
    c2 = M["v2"]["congestion_class_share_pct"]
    axes[1].bar(V2_CLASSES, [c2[k] for k in V2_CLASSES], color=COL["v2"])
    axes[1].set(title="V2 five-class label + closed / unknown (all rows)", ylabel="%")
    for ax in axes:
        ax.set_yscale("log"); ax.grid(alpha=0.3, axis="y")
    fig.suptitle("3. Congestion class distribution (SIMULATED)")
    save(fig, "cmp_03_congestion_classes.png")
    # 4 queues
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for v in ("v1", "v2"):
        df = data[v][~data[v]["is_weekend"]]
        q = df.groupby(["timestamp"])["true_queue_vehicles"].sum()
        ax.plot(q.groupby(q.index.hour).mean(), color=COL[v], label=f"{v.upper()} total queued vehicles (mean over weekdays)")
    ax.set(xlabel="hour", ylabel="vehicles queued in network", title="4. Queue length comparison (SIMULATED)")
    ax.legend(fontsize=8); ax.grid(alpha=0.3)
    save(fig, "cmp_04_queue_length.png")
    # 5 throughput
    fig, ax = plt.subplots(figsize=(9, 4.5))
    for v in ("v1", "v2"):
        ns = pd.read_parquet(dataset_dirs(v)["synthetic"] / "network_state.parquet")
        wk = ~ns["timestamp"].dt.day_name().isin(cfg1["demand"]["weekend_days"])
        comp_h = ns["cum_completed"].diff().fillna(0)[wk] * 12
        gen_h = ns["trips_generated_interval"][wk] * 12
        ax.plot(comp_h.groupby(ns["timestamp"][wk].dt.hour).mean(), color=COL[v], label=f"{v.upper()} completed trips / h")
        ax.plot(gen_h.groupby(ns["timestamp"][wk].dt.hour).mean(), ":", color=COL[v], label=f"{v.upper()} generated trips / h")
    ax.set(xlabel="hour (weekdays)", ylabel="trips per hour", title="5. Network throughput (SIMULATED)")
    ax.legend(fontsize=8); ax.grid(alpha=0.3)
    save(fig, "cmp_05_throughput.png")
    # 6 heatmap
    busiest = data["v2"].groupby("road_id")["flow_vph"].mean().nlargest(40).index
    fig, axes = plt.subplots(1, 2, figsize=(12, 6), sharey=True)
    for ax, v in zip(axes, ("v1", "v2")):
        df = data[v][(~data[v]["is_weekend"]) & data[v]["road_id"].isin(busiest)]
        piv = (df["avg_speed_kph"] / df["free_flow_speed_kph"]).groupby([df["road_id"], df["hour"]]).median().unstack().reindex(busiest)
        im = ax.imshow(piv.to_numpy(), aspect="auto", cmap="RdYlGn", vmin=0, vmax=1.1)
        ax.set(title=f"{v.upper()}: speed / free-flow speed", xlabel="hour (weekdays)")
    axes[0].set_ylabel("40 busiest roads (by V2 flow)")
    fig.colorbar(im, ax=axes, shrink=0.7)
    fig.suptitle("6. Peak-hour traffic heatmap (SIMULATED)")
    fig.text(0.01, 0.005, src, fontsize=7, color="#555")
    fig.savefig(CH / "cmp_06_peak_heatmap.png", dpi=120); plt.close(fig)
    # 7-9 from controlled sweeps
    gb = pd.read_csv(DATASETS / "calibration" / "experiments" / "gridlock_baseline.csv")
    sw = gb[gb["experiment"] == "demand_sweep"]
    for k, (col, ylab, title, name) in enumerate([("network_speed_kph_07_19", "network space-mean speed 07-19 (km/h)", "7. Demand vs speed", "cmp_07_demand_vs_speed.png"),
                                                  ("completed_trips", "completed trips per day", "8. Demand vs throughput", "cmp_08_demand_vs_throughput.png")]):
        fig, ax = plt.subplots(figsize=(8, 4.5))
        for v in ("v1", "v2"):
            g = sw[sw["engine"] == v].sort_values("demand_multiplier")
            ax.plot(g["demand_multiplier"], g[col], "o-", color=COL[v], label=f"{v.upper()} engine")
            if col == "completed_trips":
                ax.plot(g["demand_multiplier"], g["generated_trips"], ":", color=COL[v], label=f"{v.upper()} generated")
        if col == "network_speed_kph_07_19":
            ax.axhspan(ref["space_mean_speed_kmh"]["p25"], ref["space_mean_speed_kmh"]["p75"], color=COL["obs"], alpha=0.15,
                       label="DhaTraX OBSERVED approach q/k IQR (not network-wide)")
        ax.set(xlabel="demand multiplier (x 130,000 trips/day)", ylabel=ylab, title=f"{title} (SIMULATED controlled weekday)")
        ax.legend(fontsize=7); ax.grid(alpha=0.3)
        save(fig, name, "; controlled weekday experiments")
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    for v in ("v1", "v2"):
        ns = pd.read_parquet(dataset_dirs(v)["synthetic"] / "network_state.parquet")
        days = (ns["timestamp"] - ns["timestamp"].iloc[0]).dt.total_seconds() / 86400
        axes[0].plot(days, ns["cum_in_network"] + ns["cum_waiting_at_origin"], color=COL[v], lw=0.8, label=f"{v.upper()} in network + waiting")
        dd = ns.groupby(ns["timestamp"].dt.date)["cum_diverted_gridlock"].last().diff().fillna(0)
        axes[1].bar(np.arange(len(dd)) + (0.2 if v == "v2" else -0.2), dd.to_numpy(), 0.4, color=COL[v], label=f"{v.upper()} vehicles deleted by gridlock rule")
    sd = data["v2"].groupby(data["v2"]["timestamp"].dt.date)["true_standstill"].sum()
    ax2 = axes[1].twinx()
    ax2.plot(np.arange(len(sd)), sd.to_numpy(), "s-", color="#e7298a", ms=3, label="V2 standstill road-intervals")
    axes[0].set(title="Network load over 30 days", xlabel="day", ylabel="vehicles"); axes[0].legend(fontsize=7)
    axes[1].set(title="Gridlock events per day", xlabel="day", ylabel="vehicles deleted"); ax2.set_ylabel("standstill road-intervals")
    axes[1].legend(fontsize=7, loc="upper left"); ax2.legend(fontsize=7, loc="upper right")
    fig.suptitle("9. Gridlock and recovery (SIMULATED)")
    save(fig, "cmp_09_gridlock_recovery.png")
    # 10 travel time distribution
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for v in ("v1", "v2"):
        df = data[v]
        tti = (df["travel_time_sec"] / df["free_flow_time_sec"]).dropna().clip(upper=30).to_numpy()
        x = np.sort(tti)
        ax.plot(x, np.linspace(0, 1, len(x)), color=COL[v], label=f"{v.upper()} edge travel-time index")
    ax.set_xscale("log")
    ax.set(xlabel="travel time / free-flow time (log)", ylabel="cumulative share of road-intervals", title="10. Travel time distribution (SIMULATED)")
    ax.legend(fontsize=8); ax.grid(alpha=0.3)
    save(fig, "cmp_10_travel_time_distribution.png")
    # 11 utilisation
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for v in ("v1", "v2"):
        df = data[v]
        u = df[(df["hour"] >= 7) & (df["hour"] < 19)].groupby("road_id")["volume_capacity_ratio"].mean()
        ax.hist(u.clip(upper=1.5), np.linspace(0, 1.5, 31), histtype="step", lw=2, color=COL[v], label=f"{v.upper()} (capacity = {v.upper()} capacity)")
    ax.set(xlabel="mean flow / capacity per road, 07-19", ylabel="roads", title="11. Road utilisation distribution (SIMULATED)")
    ax.legend(fontsize=8); ax.grid(alpha=0.3)
    save(fig, "cmp_11_road_utilisation.png")
    # 12 missing
    fig, ax = plt.subplots(figsize=(8, 4.5))
    for v in ("v1", "v2"):
        df = data[v]
        ax.plot(df["avg_speed_kph"].isna().groupby(df["hour"]).mean() * 100, "o-" if v == "v2" else "s--", ms=4 if v == "v2" else 9, mfc="none" if v == "v1" else None,
                color=COL[v], label=f"{v.upper()} missing speed (incl. closures)")
    ax.text(0.01, 0.02, "V1 and V2 share the observation seed, so their missing-data masks coincide.", transform=ax.transAxes, fontsize=7)
    ax.set(xlabel="hour", ylabel="% of road-intervals", title="12. Missing observation distribution (SIMULATED sensor layer)")
    ax.legend(fontsize=8); ax.grid(alpha=0.3)
    save(fig, "cmp_12_missing_observations.png")
    LOG.info("Wrote %s and %d charts", OUT / "v1_vs_v2.json", len(list(CH.glob("cmp_*.png"))))


if __name__ == "__main__":
    main()
