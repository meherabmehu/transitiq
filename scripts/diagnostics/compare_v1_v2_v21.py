"""V1 vs V2 vs V2.1 research comparison (Phase 1.6, brief section 22): metric table and the twenty requested charts.

Inputs : datasets/synthetic{,/v2,/v2_1}, DhaTraX aggregates, Phase 1.6 experiment CSVs, derived / scenario datasets
Outputs: datasets/calibration/comparisons/v1_v2_v2_1.json, v1_v2_v2_1.csv, charts_v2_1/cNN_*.png

All dataset values are SIMULATED; DhaTraX values are OBSERVED (3 camera approaches, 3 days); OSM layers are mapped data.
Usage: python scripts/diagnostics/compare_v1_v2_v21.py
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

from scripts.common import DATASETS, dataset_dirs, get_logger, read_json, write_json  # noqa: E402
from scripts.diagnostics.calibration_experiments import dhatrax_reference, score  # noqa: E402

LOG = get_logger("compare3")
OUT = DATASETS / "calibration" / "comparisons"
CH = OUT / "charts_v2_1"
EXP = DATASETS / "calibration" / "experiments"
DER, SCN, SUP = DATASETS / "derived", DATASETS / "scenarios", DATASETS / "supplementary"
VERS = ["v1", "v2", "v2.1"]
COL = {"v1": "#8c8c8c", "v2": "#1f5fa8", "v2.1": "#2a9d4b", "obs": "#d95f02"}
LAB = {"v1": "V1 (simulated)", "v2": "V2 (simulated)", "v2.1": "V2.1 (simulated)", "obs": "DhaTraX (observed)"}
COLS = ["timestamp", "road_id", "hour", "is_weekend", "is_peak_hour", "length_m", "free_flow_speed_kph", "capacity_vph", "avg_speed_kph", "outflow_5min",
        "travel_time_sec", "free_flow_time_sec", "true_queue_vehicles", "road_closed", "data_quality_flag", "incident_active"]
V2_COLS = ["true_speed_kph", "true_travel_time_sec", "true_congestion_class", "true_standstill", "control_type", "is_junction_connector", "effective_capacity_vph"]


def load(v: str) -> pd.DataFrame:
    syn = dataset_dirs(v)["synthetic"]
    have = set(pq.read_schema(syn / "historical_traffic.parquet").names)
    df = pq.read_table(syn / "historical_traffic.parquet", columns=[c for c in COLS + V2_COLS if c in have]).to_pandas()
    for c in df.columns:
        if df[c].dtype == "float64":
            df[c] = df[c].astype("float32")
    if v == "v1":
        df["true_speed_kph"], df["true_travel_time_sec"] = df["avg_speed_kph"], df["travel_time_sec"]
        att = pd.read_parquet(dataset_dirs("v2")["synthetic"] / "road_attributes_v2.parquet", columns=["road_id", "control_type", "is_junction_connector"])
        df = df.merge(att, on="road_id", how="left")
        if "effective_capacity_vph" not in df:
            df["effective_capacity_vph"] = df["capacity_vph"]
    df["conn"] = df["is_junction_connector"].fillna(False).astype(bool)
    df["ratio"] = (df["true_speed_kph"] / df["free_flow_speed_kph"]).astype("float32")
    df["ctrl"] = df["control_type"].isin(["signalized", "potentially_signalized"])
    return df


def net_speed(d: pd.DataFrame) -> float:
    vkt = float((d["outflow_5min"] * d["length_m"]).sum() / 1000)
    vht = float((d["outflow_5min"] * d["true_travel_time_sec"]).sum() / 3600)
    return vkt / vht if vht > 0 else float("nan")


def comparable(df: pd.DataFrame, comp: set) -> pd.DataFrame:
    d = df[df["road_id"].isin(comp) & (df["hour"] >= 7) & (df["hour"] < 19) & ~df["is_weekend"] & (df["outflow_5min"] > 0.5)]
    return pd.DataFrame({"speed": (d["length_m"] / d["true_travel_time_sec"] * 3.6).to_numpy(float), "flow": (d["outflow_5min"] * 12).to_numpy(float),
                         "density": np.nan, "edge": d["road_id"].to_numpy()})


def incident_recovery(df: pd.DataFrame, inc: pd.DataFrame) -> np.ndarray:
    d = df[df["road_id"].isin(set(inc["road_id"]))][["timestamp", "road_id", "ratio"]]
    slot = d["timestamp"].dt.hour * 12 + d["timestamp"].dt.minute // 5
    med = d.groupby([d["road_id"], slot])["ratio"].median()
    by = {r: g.set_index("timestamp")["ratio"] for r, g in d.groupby("road_id")}
    out = []
    for r in inc.itertuples():
        s = by.get(r.road_id)
        if s is None:
            continue
        a = s[(s.index > r.end_time) & (s.index <= r.end_time + pd.Timedelta(hours=3))]
        if a.empty:
            continue
        tgt = np.array([med.get((r.road_id, t.hour * 12 + t.minute // 5), np.nan) for t in a.index]) * 0.9
        ok = np.where(a.to_numpy() >= tgt)[0]
        out.append(float((a.index[ok[0]] - r.end_time).total_seconds() / 60) if len(ok) else 180.0)
    return np.array(out)


def checks_of(v: str) -> dict:
    val = dataset_dirs(v)["validation"]
    if v == "v1":
        p = DATASETS / "validation" / "validation_report.json"
        if p.exists():
            r = read_json(p)
            items = r.get("checks") if isinstance(r.get("checks"), list) else []
            return {"checks": len(items), "failed": int(sum(not c.get("passed", True) for c in items)), "source": "datasets/validation/validation_report.json"}
        return {}
    items = [c for f in ("traffic_validation.json", "feature_validation.json", "target_validation.json", "split_validation.json") if (val / f).exists()
             for c in read_json(val / f).get("checks", [])]
    return {"checks": len(items), "failed": int(sum(not c.get("passed", True) for c in items))}


def metrics(v: str, df: pd.DataFrame, comp: set, ref: pd.DataFrame) -> tuple[dict, dict]:
    syn, val = dataset_dirs(v)["synthetic"], dataset_dirs(v)["validation"]
    meta = read_json(syn / "generation_metadata.json")
    fc = meta["final_counters"]
    nc = df[~df["conn"]]
    wk = nc[~nc["is_weekend"]]
    sim = comparable(df, comp)
    sc = score(sim, ref)
    peak = wk[wk["is_peak_hour"].astype(bool)].groupby("road_id")["ratio"].mean()
    off = wk[~wk["is_peak_hour"].astype(bool) & wk["hour"].between(11, 15)].groupby("road_id")["ratio"].mean()
    rm = nc.groupby("road_id")["ratio"].transform("mean")
    ns = pd.read_parquet(syn / "network_state.parquet")
    inc = pd.read_parquet(syn / "incidents.parquet")
    rec = incident_recovery(nc, inc)
    feat_n = len(pq.read_schema(syn / "traffic_features.parquet").names) - 2 if (syn / "traffic_features.parquet").exists() else None
    tgt_n = len(pq.read_schema(syn / "traffic_targets.parquet").names) - 2 if (syn / "traffic_targets.parquet").exists() else None
    bm = read_json(val / "baseline_metrics.json")["results"]["test"] if (val / "baseline_metrics.json").exists() else None
    tv = read_json(val / "traffic_validation.json") if (val / "traffic_validation.json").exists() else {}
    sev = float(nc["true_congestion_class"].astype(str).eq("severe").mean()) if "true_congestion_class" in nc else float((nc["ratio"] < 0.15).mean())
    m = {
        "road_segments": int(df["road_id"].nunique()), "non_connector_segments": int(nc["road_id"].nunique()), "observation_records": int(len(df)),
        "trips_generated": float(fc["cum_generated"]), "historical_days": int(meta["days"]), "features": feat_n, "targets": tgt_n,
        "mean_speed_kph_true": float(nc["true_speed_kph"].mean()), "median_speed_kph_true": float(nc["true_speed_kph"].median()),
        "network_speed_kph_weekday_am_08_10": net_speed(wk[wk["hour"].between(8, 9)]), "network_speed_kph_weekday_pm_17_19": net_speed(wk[wk["hour"].between(17, 18)]),
        "network_speed_kph_weekday_night_01_04": net_speed(wk[wk["hour"].between(1, 4)]),
        "signalized_approach_speed_kph_median_07_19": sc["sim_speed_median"], "signalized_approach_flow_vph_median_07_19": sc["sim_flow_median"],
        "peak_to_offpeak_speed_ratio_median_road": float((peak / off).median()),
        "ctrl_ratio_median_night_01_04": float(wk.loc[wk["ctrl"] & wk["hour"].between(1, 4), "ratio"].median()),
        "ctrl_ratio_median_am_08_10": float(wk.loc[wk["ctrl"] & wk["hour"].between(8, 9), "ratio"].median()),
        "within_road_std_of_speed_ratio": float(np.sqrt(((nc["ratio"] - rm) ** 2).mean())),
        "throughput_completed_trips": float(fc["cum_completed"]), "throughput_peak_completed_trips_per_h": float(ns["cum_completed"].diff().max() * 12),
        "mean_network_queue_veh": float(df.groupby("timestamp")["true_queue_vehicles"].sum().mean()),
        "origin_waiting_at_end": float(fc["cum_waiting_at_origin"]),
        "trip_completion_rate": float(fc["cum_completed"] / fc["cum_generated"]),
        "unfinished_trips_end": float(fc["cum_in_network"] + fc["cum_waiting_at_origin"]),
        "unserved_trips": float(fc["cum_unserved"]), "diverted_by_closure": float(fc["cum_diverted_closure"]),
        "deleted_by_gridlock_rule": float(fc["cum_diverted_gridlock"]),
        "vehicle_conservation_residual_final": float(fc["cum_generated"] - fc["cum_completed"] - fc["cum_in_network"] - fc["cum_waiting_at_origin"]
                                                     - fc["cum_unserved"] - fc["cum_diverted_closure"] - fc["cum_diverted_gridlock"]),
        "gridlock_release_intervals": int((ns["cum_diverted_gridlock"].diff() > 1e-6).sum()),
        "incident_recovery_min_median": float(np.median(rec)) if len(rec) else None, "incidents": int(len(inc)),
        "severe_congestion_share": sev, "missing_observation_share": float(df["data_quality_flag"].astype(str).ne("ok").mean()),
        "calibration_score": sc["score"], "speed_median_diff_vs_dhatrax": sc["speed_median_diff"], "flow_median_diff_vs_dhatrax": sc["flow_median_diff"],
        "leave_one_site_out_score": {s: score(sim, ref[ref["site"] != s])["score"] for s in sorted(ref["site"].unique())},
        "leave_one_site_out": loso(sim, ref),
        "baseline_test_mae_15min": {k: bm["15min"][k]["all"]["mae"] for k in ("persistence", "same_slot_history_target_time", "road_average_train")} if bm else None,
        "generation_runtime_s": meta.get("runtime_s"), "disk_bytes_synthetic_dir": int(sum(p.stat().st_size for p in syn.glob("*") if p.is_file())),
        "validation": checks_of(v), "reproducibility": tv.get("determinism"),
    }
    series = {
        "speed": nc["true_speed_kph"].clip(upper=60).sample(300000, random_state=1).to_numpy(),
        "hourly_demand": ns.groupby(ns["timestamp"].dt.hour)["trips_generated_interval"].sum() / meta["days"],
        "hourly_speed": pd.Series({h: net_speed(g) for h, g in wk.groupby("hour")}),
        "peak_off": (peak / off).dropna().to_numpy(),
        "classes": nc["true_congestion_class"].astype(str).value_counts(normalize=True) if v != "v1" else None,
        "queue": nc["true_queue_vehicles"].sample(300000, random_state=2).to_numpy(),
        "recovery": rec,
        "util": (nc["outflow_5min"] * 12 / nc["effective_capacity_vph"].clip(lower=1)).groupby(nc["road_id"]).mean().to_numpy(),
        "missing_by_hour": df["data_quality_flag"].astype(str).ne("ok").groupby(df["hour"]).mean(),
        "tti_by_hour": (wk["true_travel_time_sec"] / wk["free_flow_time_sec"]).groupby(wk["hour"]).median(),
        "sim": sim,
    }
    return m, series


def loso(sim: pd.DataFrame, ref: pd.DataFrame) -> dict:
    """Per DhaTraX site: score against the other two sites, score against that site alone, and the site's own medians
    against the pooled simulated comparable approaches. The configuration is not re-fitted (demand was chosen by network
    stability, not by score), so this tests whether the agreement and the flow gap depend on a single site."""
    out = {}
    for s in sorted(ref["site"].unique()):
        one = ref[ref["site"] == s]
        out[s] = {"n_intervals": int(len(one)), "score_without_site": score(sim, ref[ref["site"] != s])["score"],
                  "score_site_only": score(sim, one)["score"],
                  "site_speed_median": float(one["speed"].median()), "site_flow_median": float(one["flow"].median()),
                  "sim_speed_median": float(sim["speed"].median()), "sim_flow_median": float(sim["flow"].median()),
                  "sim_to_site_flow_ratio": float(sim["flow"].median() / one["flow"].median())}
    return out


def save(fig, n: int, name: str, title: str, note: str = "") -> None:
    fig.suptitle(f"C{n:02d}  {title}", fontsize=10)
    fig.text(0.01, 0.005, ("Simulated datasets unless marked observed/mapped. " + note).strip(), fontsize=7, color="#555")
    fig.tight_layout(rect=(0, 0.03, 1, 0.95))
    fig.savefig(CH / f"c{n:02d}_{name}.png", dpi=110)
    plt.close(fig)


def charts(S: dict, ref: pd.DataFrame) -> None:
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        ax.hist(S[v]["speed"], bins=60, density=True, histtype="step", lw=1.4, color=COL[v], label=LAB[v])
    ax.set_xlabel("true speed (km/h), all non-connector road-intervals"), ax.set_ylabel("density"), ax.legend(fontsize=8)
    save(fig, 1, "speed_distributions", "Speed distributions V1 / V2 / V2.1")
    for n, key, xl, clip in ((2, "speed", "space-mean speed (km/h)", 40), (3, "flow", "approach flow (veh/h)", 4000)):
        fig, ax = plt.subplots(figsize=(7, 3.6))
        for v in S:
            ax.hist(S[v]["sim"][key].clip(upper=clip), bins=60, density=True, histtype="step", lw=1.4, color=COL[v], label=LAB[v])
        ax.hist(ref[key].clip(upper=clip), bins=40, density=True, alpha=.35, color=COL["obs"], label=LAB["obs"])
        ax.set_xlabel(xl + ", weekday 07-19, comparable signal-controlled approaches"), ax.legend(fontsize=8)
        save(fig, n, f"comparable_{key}_observed_vs_simulated", f"Comparable observed vs simulated {key}",
             "DhaTraX flow is a whole multi-lane approach (2.3-3.6 lane equivalents)." if key == "flow" else "")
    for n, key, yl, title, note in ((4, "hourly_demand", "trips generated per hour (mean day)", "Hourly traffic demand", "Demand shape is an assumption (config)."),
                                     (5, "hourly_speed", "network space-mean speed (km/h)", "Hourly speed profiles (weekdays)", ""),
                                     (14, "tti_by_hour", "median travel time index", "Travel-time profile (weekdays)", "")):
        fig, ax = plt.subplots(figsize=(7, 3.6))
        for v in S:
            h = S[v][key]
            ax.plot(h.index, h.to_numpy(), "o-", ms=3, color=COL[v], label=LAB[v])
        ax.set_xlabel("hour"), ax.set_ylabel(yl), ax.legend(fontsize=8), ax.grid(alpha=.3)
        save(fig, n, key, title, note)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        ax.hist(np.clip(S[v]["peak_off"], 0.5, 1.2), bins=50, histtype="step", lw=1.4, color=COL[v], label=LAB[v])
    ax.axvline(1, color="k", lw=.6), ax.set_xlabel("per-road peak / midday mean speed ratio (weekdays)"), ax.legend(fontsize=8)
    save(fig, 6, "peak_vs_offpeak", "Peak versus off-peak differences")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    cls = ["free", "light", "moderate", "heavy", "severe", "closed"]
    vv = [v for v in S if S[v]["classes"] is not None]
    for i, v in enumerate(vv):
        ax.bar(np.arange(len(cls)) + (i - 0.5) * 0.4, [100 * S[v]["classes"].get(k, 0) for k in cls], 0.4, color=COL[v], label=LAB[v])
    ax.set_xticks(range(len(cls)), cls), ax.set_ylabel("% of road-intervals (true class)"), ax.legend(fontsize=8)
    save(fig, 7, "congestion_classes", "Congestion class distribution", "V1 has no true class.")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        x = np.sort(S[v]["queue"])
        ax.plot(np.maximum(x, 0.01), np.linspace(0, 1, len(x)), color=COL[v], label=LAB[v])
    ax.set_xscale("log"), ax.set_xlabel("queue (vehicles) per road-interval"), ax.set_ylabel("ECDF"), ax.legend(fontsize=8)
    save(fig, 8, "queue_distribution", "Queue length distribution")
    p = EXP / "phase16_demand.csv"
    d = pd.read_csv(p) if p.exists() else None
    for n, ycol, yl, title in ((9, "completed_trips", "completed trips (1 day)", "Demand versus throughput"),
                               (10, "unfinished_share", "unfinished trips at day end (%)", "Demand versus gridlock")):
        fig, ax = plt.subplots(figsize=(7, 3.6))
        if d is not None:
            for lab, g in d.groupby("label"):
                y = g[ycol] * (100 if ycol == "unfinished_share" else 1)
                ax.plot(g["demand"] * 130000, y, "o-", label={"v2": "V2 signal plan", "candidate": "V2.1 TOD plan"}.get(lab, lab))
            if n == 10:
                ax.axhline(1, color="r", ls="--", lw=.7, label="1 % feasibility limit")
            ax.set_xlabel("daily trips (controlled 1-day runs)"), ax.set_ylabel(yl), ax.legend(fontsize=8)
        save(fig, n, "demand_vs_" + ("throughput" if n == 9 else "gridlock"), title)
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        if len(S[v]["recovery"]):
            ax.hist(S[v]["recovery"], bins=np.arange(0, 190, 10), histtype="step", lw=1.4, color=COL[v], label=f"{LAB[v]} (n={len(S[v]['recovery'])})")
    ax.set_xlabel("minutes after incident end until speed ratio >= 90 % of slot median (cap 180)"), ax.legend(fontsize=8)
    save(fig, 11, "recovery_time", "Incident recovery time")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        ax.hist(np.clip(S[v]["util"], 0, 1.2), bins=50, histtype="step", lw=1.4, color=COL[v], label=LAB[v])
    ax.set_xlabel("mean utilisation per road (outflow / effective capacity)"), ax.legend(fontsize=8)
    save(fig, 12, "road_utilization", "Road utilisation")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    for v in S:
        h = S[v]["missing_by_hour"]
        ax.plot(h.index, 100 * (1 - h.to_numpy()), "o-", ms=3, color=COL[v], label=LAB[v])
    ax.set_xlabel("hour"), ax.set_ylabel("observations available (%)"), ax.legend(fontsize=8)
    save(fig, 13, "sensor_availability", "Sensor availability", "Synthetic observation model (random missing + outages).")
    fig, ax = plt.subplots(figsize=(7, 3.6))
    p = EXP / "phase16_screen.csv"
    if p.exists():
        s = pd.read_csv(p)
        for (sp, sc), g in s.groupby(["split", "sat_scale"]):
            for dm, gg in g.groupby("demand"):
                ax.plot(gg["tod"], gg["score"], "o-" if dm == 0.5 else "s--", label=f"{sp[:5]} sat x{sc} demand {dm}")
        ax.set_ylabel("calibration score (lower = closer to DhaTraX)"), ax.legend(fontsize=6, ncol=2)
    save(fig, 15, "calibration_sensitivity", "Calibration parameter sensitivity (1-day screening)")
    import geopandas as gpd
    g = gpd.read_parquet(DATASETS / "processed" / "road_edges.parquet")
    g = g[g["in_sim_subnetwork"]]
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    g.plot(ax=ax, color="#bbb", lw=.6)
    if (SUP / "hospitals.parquet").exists():
        h = pd.read_parquet(SUP / "hospitals.parquet")
        a, b = h[h["network_accessible"]], h[~h["network_accessible"]]
        ax.scatter(b["longitude"], b["latitude"], s=8, c="#999", marker="x", label=f"not network-accessible ({len(b)})")
        ax.scatter(a["longitude"], a["latitude"], s=14, c="#c0392b", label=f"network-accessible ({len(a)})")
        ax.legend(fontsize=7)
    ax.set_axis_off()
    save(fig, 16, "hospital_accessibility_map", "Hospital accessibility (OSM hospitals, mapped data)", "Accessible = access leg <= 2 km to/from the simulation network.")
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    g.plot(ax=ax, color="#ccc", lw=.6)
    if (SCN / "incident_library.parquet").exists():
        lib = pd.read_parquet(SCN / "incident_library.parquet")
        ids = {e for s in lib["affected_edge_id"] if s != "ALL" for e in s.split(";")}
        g[g["road_id"].isin(ids)].plot(ax=ax, color="#e67e22", lw=2.2)
    hp = dataset_dirs("v2.1")["synthetic"] / "incidents.parquet"
    if hp.exists():
        g[g["road_id"].isin(set(pd.read_parquet(hp)["road_id"]))].plot(ax=ax, color="#8e44ad", lw=1.2)
    ax.set_axis_off(), ax.set_title("orange: incident library templates; purple: V2.1 historical synthetic incidents", fontsize=8)
    save(fig, 17, "incident_coverage_map", "Incident coverage")
    if (DER / "road_criticality.parquet").exists():
        c = pd.read_parquet(DER / "road_criticality.parquet")
        gg = g.merge(c[["road_id", "edge_betweenness"]], on="road_id")
        fig, ax = plt.subplots(figsize=(6.5, 6.5))
        gg.plot(ax=ax, column="edge_betweenness", cmap="viridis", lw=1.6, legend=True, legend_kwds={"shrink": .6, "label": "edge betweenness"})
        ax.set_axis_off()
        save(fig, 18, "road_criticality_map", "Road criticality (edge betweenness, structural)")
    if (DER / "road_dependencies.parquet").exists():
        dep = pd.read_parquet(DER / "road_dependencies.parquet")
        fig, axes = plt.subplots(1, 2, figsize=(8, 3.6))
        for rt, gq in dep[dep["relationship_type"] != "historical_correlation"].groupby("relationship_type"):
            axes[0].hist(gq["shared_path_ratio"], bins=30, histtype="step", label=rt)
        axes[0].set_xlabel("shared candidate-path ratio"), axes[0].legend(fontsize=7)
        hc = dep.loc[dep["relationship_type"] == "historical_correlation", "dependency_score"].dropna().astype(float)
        axes[1].hist(hc, bins=30, color="#555"), axes[1].set_xlabel("adjacent-road correlation (training period, not causal)")
        save(fig, 19, "network_dependency_overview", "Network dependency overview")
    if (SCN / "scenario_catalog.json").exists():
        cat = pd.DataFrame(read_json(SCN / "scenario_catalog.json")["scenarios"])
        cnt = {"incident templates": len(pd.read_parquet(SCN / "incident_library.parquet")), "diversions": len(pd.read_parquet(SCN / "diversion_scenarios.parquet")),
               "impact pairs": len(pd.read_parquet(SCN / "network_impact_pairs.parquet")), "emergency pairs": len(pd.read_parquet(SCN / "emergency_priority_pairs.parquet")),
               "emergency requests / 20": len(pd.read_parquet(SUP / "emergency_requests.parquet")) / 20}
        fig, ax = plt.subplots(figsize=(7, 3.6))
        ax.bar(list(cnt), list(cnt.values()), color=COL["v2.1"])
        ax.set_title("catalog S01-S20 status: " + ", ".join(f"{k} {v}" for k, v in cat["implementation_status"].value_counts().items()), fontsize=8)
        ax.tick_params(axis="x", labelsize=8)
        save(fig, 20, "scenario_coverage", "Scenario coverage summary", "Hypothetical scenario templates (not observed events).")


def main() -> None:
    CH.mkdir(parents=True, exist_ok=True)
    att = pd.read_parquet(dataset_dirs("v2")["synthetic"] / "road_attributes_v2.parquet")
    e = pd.read_parquet(DATASETS / "processed" / "road_edges.parquet", columns=["road_id", "highway_class", "length_m", "in_sim_subnetwork"])
    e = e[e["in_sim_subnetwork"]].set_index("road_id")
    hc = e["highway_class"].astype(str).str.replace("_link", "", regex=False)
    comp = set(att.loc[(att["phases"] > 0) & att["road_id"].map(hc).isin(["trunk", "primary"]) & (att["road_id"].map(e["length_m"]) >= 40), "road_id"])
    ref = dhatrax_reference()
    M, S = {}, {}
    for v in VERS:
        if not (dataset_dirs(v)["synthetic"] / "historical_traffic.parquet").exists():
            continue
        df = load(v)
        M[v], S[v] = metrics(v, df, comp, ref)
        LOG.info("%s: %s", v, {k: M[v][k] for k in ("calibration_score", "network_speed_kph_weekday_night_01_04", "ctrl_ratio_median_night_01_04", "trip_completion_rate")})
        del df
    ts = EXP / "phase16_timestep.csv"
    if ts.exists():
        t = pd.read_csv(ts)
        for lab, v in (("v2", "v2"), ("candidate", "v2.1")):
            if v in M:
                g = t[t["label"] == lab].set_index("dt")
                M[v]["timestep_sensitivity_score_by_dt_s"] = {int(k): round(float(x), 4) for k, x in g["score"].items()}
                M[v]["timestep_sensitivity_speed_by_dt_s"] = {int(k): round(float(x), 3) for k, x in g["sim_speed_median"].items()}
    write_json(OUT / "v1_v2_v2_1.json", {"label": "SIMULATED datasets vs OBSERVED DhaTraX (3 approaches)", "comparable_edges": len(comp),
                                         "definitions": "true speed = length / true travel time (V1: its reported model speed; V1 has no true/observed split); "
                                                        "non-connector edges; weekday = Sunday-Thursday; network speed = sum(veh-km) / sum(veh-h)",
                                         "versions": M})
    flat = {}
    for v, m in M.items():
        for k, x in m.items():
            if isinstance(x, dict):
                for kk, xx in x.items():
                    flat.setdefault(f"{k}.{kk}", {})[v] = xx
            else:
                flat.setdefault(k, {})[v] = x
    pd.DataFrame(flat).T.to_csv(OUT / "v1_v2_v2_1.csv")
    charts(S, ref)
    LOG.info("charts in %s", CH)


if __name__ == "__main__":
    main()
