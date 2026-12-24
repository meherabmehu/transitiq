"""Aggregate Phase 2B runs: tables (CSV/JSON), paired bootstrap CIs, evaluation_summary.json and charts.

Usage: python experiments/phase2b/analyze.py
Reads results/runs/*.csv, results/network_impact_pairs_results.csv, results/emergency_results.csv.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

HERE = Path(__file__).resolve().parent
RES, CH = HERE / "results", HERE / "charts"
SLOTS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TXT, TXT2 = "#191919", "#666666"
RNG = np.random.default_rng(12345)
plt.rcParams.update({"font.size": 9, "axes.edgecolor": TXT2, "axes.labelcolor": TXT, "xtick.color": TXT2, "ytick.color": TXT2,
                     "axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#e6e6e6",
                     "grid.linewidth": 0.6, "legend.frameon": False})


def boot_ci(x, n=10000):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) == 0:
        return [np.nan, np.nan]
    if len(x) == 1:
        return [float(x[0]), float(x[0])]
    m = RNG.choice(x, (n, len(x)), replace=True).mean(axis=1)
    return [float(np.percentile(m, 2.5)), float(np.percentile(m, 97.5))]


def load_runs() -> pd.DataFrame:
    fs = [f for f in (RES / "runs").glob("*.csv") if not f.name.endswith("_series.csv")]
    df = pd.concat([pd.read_csv(f) for f in fs], ignore_index=True)
    df["throughput_veh_h"] = df["completed_trips"] / 6.0  # completed trips per hour, 07:00-13:00
    df["p95_detour_pct"] = df["detour_p95_all"] * 100
    return df


METRICS = ["TSTT_veh_h", "mean_tt_min", "p95_tt_min", "unfinished_trips", "completed_trips", "overloaded_edge_h", "max_vc",
           "detour_p95_all", "detour_max_all", "realised_violation_share_all", "mean_extra_min_all", "gini_extra_all",
           "detour_p95_adopt", "detour_max_adopt", "realised_violation_share_adopt", "predicted_violation_share_adopt",
           "fairness_fallback_share", "total_distance_veh_km", "secondary_overloaded_edges", "relieved_overloaded_edges",
           "alt_max_vc_incident", "alt_overloaded_edge_h", "alt_inflow_veh_incident", "incident_edge_inflow_veh",
           "pred_mae_s", "persistence_mae_s", "diverted_closure_trips", "unserved_trips", "max_conservation_residual", "runtime_s"]


def summarise(df: pd.DataFrame, keys=("family", "scenario_id", "demand_mult", "name")) -> pd.DataFrame:
    rows = []
    for k, g in df.groupby(list(keys), dropna=False):
        r = dict(zip(keys, k))
        r["n_seeds"] = g["seed"].nunique()
        for m in METRICS:
            if m in g:
                v = g[m].astype(float)
                r[f"{m}_mean"], r[f"{m}_sd"] = float(v.mean()), float(v.std(ddof=1)) if v.notna().sum() > 1 else np.nan
        rows.append(r)
    return pd.DataFrame(rows)


def paired(df, scen, a_name, b_name, fam_a="main", fam_b="main", metric="TSTT_veh_h", dmul=1.0):
    """Paired difference a - b over common seeds (same scenario, demand)."""
    A = df[(df.family == fam_a) & (df.scenario_id == scen) & (df.name == a_name) & (df.demand_mult == dmul)].set_index("seed")[metric]
    B = df[(df.family == fam_b) & (df.scenario_id == scen) & (df.name == b_name) & (df.demand_mult == dmul)].set_index("seed")[metric]
    s = A.index.intersection(B.index)
    d = (A.loc[s] - B.loc[s]).to_numpy(float)
    base = B.loc[s].to_numpy(float)
    ci = boot_ci(d)
    return {"scenario_id": scen, "a": a_name, "b": b_name, "metric": metric, "n_seeds": len(s), "mean_diff": float(d.mean()) if len(d) else np.nan,
            "sd_diff": float(d.std(ddof=1)) if len(d) > 1 else np.nan, "ci95_lo": ci[0], "ci95_hi": ci[1],
            "improvement_pct": float(-(d / base).mean() * 100) if len(d) else np.nan, "n_a_better": int((d < 0).sum())}


def sel(df, fam, scen, name, dmul=1.0):
    return df[(df.family == fam) & (df.scenario_id == scen) & (df.name == name) & (df.demand_mult == dmul)]


def main():
    df = load_runs()
    df.to_csv(RES / "all_runs.csv", index=False, float_format="%.5g")
    fails = df[df.get("failed", pd.Series(index=df.index, dtype=object)).notna()] if "failed" in df else df.iloc[:0]
    df = df[df["TSTT_veh_h"].notna()]
    S = summarise(df)
    S.to_csv(RES / "summary_by_variant.csv", index=False, float_format="%.5g")

    # ---- paired comparisons (main family, adoption 50 %) ----
    comps = [("A", "base"), ("B", "base"), ("C", "base"), ("D", "base"), ("E", "base"), ("F", "base"),
             ("C", "B"), ("E", "D"), ("D", "B"), ("E", "C"), ("F", "E"), ("F", "B"), ("F", "C"), ("A", "B")]
    P = []
    for sc in sorted(df[df.family == "main"].scenario_id.unique()):
        for a, b in comps:
            for m in ("TSTT_veh_h", "mean_tt_min", "p95_tt_min", "detour_p95_all", "overloaded_edge_h"):
                P.append({**paired(df, sc, a, b, metric=m), "family": "main", "adoption": 0.5})
    # adoption 100 % comparisons
    for sc in sorted(df[df.family == "adoption"].scenario_id.unique()):
        for a, b in [("C@1.0", "B@1.0"), ("E@1.0", "D@1.0"), ("D@1.0", "B@1.0"), ("F@1.0", "E@1.0"), ("F@1.0", "B@1.0"), ("A@1.0", "B@1.0"),
                     ("D@1.0", "C@1.0"), ("E@1.0", "C@1.0")]:
            P.append({**paired(df, sc, a, b, "adoption", "adoption"), "family": "adoption", "adoption": 1.0})
        for s_ in "BCDEF":
            for a in ("0.25", "0.75", "1.0"):
                P.append({**paired(df, sc, f"{s_}@{a}", "base", "adoption", "main"), "family": "adoption_vs_base", "adoption": float(a)})
            if s_ != "C":
                pass
            P.append({**paired(df, sc, s_, "base", "main", "main"), "family": "adoption_vs_base", "adoption": 0.5})
    # stress
    for dmul in (1.1, 1.2):
        for s_ in "BDEF":
            P.append({**paired(df, "S02", s_, "base", "stress", "stress", dmul=dmul), "family": f"stress_dm{dmul}", "adoption": 0.5})
        P.append({**paired(df, "S02", "F", "B", "stress", "stress", dmul=dmul), "family": f"stress_dm{dmul}", "adoption": 0.5})
    # delayed observations (S06) vs the same strategy without delay (main family, common seeds)
    for s_ in "BEF":
        for dl in (1, 3, 6):
            P.append({**paired(df, "S06", f"{s_}@0.5,delay={dl}", s_, "delay", "main"), "family": "delay", "adoption": 0.5})
    # VDF sensitivity vs standard BPR
    for sc in ("S02", "S06"):
        for s_ in "DEF":
            for ab in ("1.0/4.0", "2.0/2.0"):
                P.append({**paired(df, sc, f"{s_}@1.0,bpr={ab}", f"{s_}@1.0", "vdf", "adoption"), "family": "vdf", "adoption": 1.0})
            P.append({**paired(df, sc, f"{s_}@1.0,bpr=1.0/4.0", "B@1.0", "vdf", "adoption"), "family": "vdf_vs_B", "adoption": 1.0})
        for s_ in "BDEF":
            P.append({**paired(df, sc, f"{s_}@0.1", "base", "adopt10", "main"), "family": "adoption_vs_base", "adoption": 0.1})
    for dmul in (0.8, 1.2):
        for s_ in "BDEF":
            for a in ("0.5", "1.0"):
                P.append({**paired(df, "S02", f"{s_}@{a}", "base", "demand", "demand", dmul=dmul), "family": f"demand_dm{dmul}", "adoption": float(a)})
        for a in ("0.5", "1.0"):
            for x, y in (("E", "D"), ("F", "E"), ("D", "B"), ("F", "B")):
                P.append({**paired(df, "S02", f"{x}@{a}", f"{y}@{a}", "demand", "demand", dmul=dmul), "family": f"demand_dm{dmul}", "adoption": float(a)})
    PP = pd.DataFrame(P)
    PP.to_csv(RES / "paired_differences.csv", index=False, float_format="%.5g")

    # ---- Q5: value of prediction vs error ----
    q5 = []
    for sc in sorted(df[df.family == "q5"].scenario_id.unique()):
        for sig in (0.0, 0.1, 0.2, 0.3):
            for s_ in "CEF":
                nm = f"{s_}@1.0" if sig == 0 else f"{s_}@1.0,sigma={sig}"
                fam = "adoption" if sig == 0 else "q5"
                ref = "B@1.0" if s_ == "C" else "D@1.0"
                r = paired(df, sc, nm, ref, fam, "adoption")
                r2 = paired(df, sc, nm, f"{s_}@1.0", fam, "adoption")
                q5.append({"scenario_id": sc, "strategy": s_, "sigma": sig, "reference": ref, "value_of_prediction_veh_h": -r["mean_diff"],
                           "vop_ci95": [-r["ci95_hi"], -r["ci95_lo"]], "n_seeds": r["n_seeds"],
                           "regret_vs_sigma0_veh_h": r2["mean_diff"], "regret_ci95": [r2["ci95_lo"], r2["ci95_hi"]],
                           "pred_mae_s": float(sel(df, fam, sc, nm)["pred_mae_s"].mean()) if len(sel(df, fam, sc, nm)) else np.nan})
    Q5 = pd.DataFrame(q5)
    Q5.to_csv(RES / "q5_prediction_error.csv", index=False, float_format="%.5g")

    # ---- Q4: epsilon and weight sweep, Pareto ----
    q4 = []
    for sc in sorted(df[df.family == "q4"].scenario_id.unique()):
        cand = [(f"F@1.0,eps={e}", "q4", "F", e, 1.0) for e in (0.0, 0.05, 0.1, 0.25, 0.5)] + [("F@1.0", "adoption", "F", 0.15, 1.0),
                ("E@1.0", "adoption", "E", np.inf, 1.0)] + [(f"E@1.0,w={w}", "q4", "E", np.inf, w) for w in (0.0, 0.25, 0.5, 0.75)] + \
               [("B@1.0", "adoption", "B", np.inf, np.nan), ("C@1.0", "adoption", "C", np.inf, np.nan), ("D@1.0", "adoption", "D", np.inf, 1.0)]
        for nm, fam, s_, e, w in cand:
            g = sel(df, fam, sc, nm)
            if not len(g):
                continue
            q4.append({"scenario_id": sc, "variant": nm, "strategy": s_, "epsilon": e, "ext_weight": w, "n_seeds": g.seed.nunique(),
                       "TSTT_mean": g.TSTT_veh_h.mean(), "TSTT_sd": g.TSTT_veh_h.std(ddof=1),
                       "p95_detour_adopt_pct": 100 * g.detour_p95_adopt.mean(), "max_detour_adopt_pct": 100 * g.detour_max_adopt.mean(),
                       "p95_detour_all_pct": 100 * g.detour_p95_all.mean(), "violation_share_adopt_pct": 100 * g.realised_violation_share_adopt.mean(),
                       "predicted_violation_adopt_pct": 100 * g.predicted_violation_share_adopt.mean(), "gini_extra_all": g.gini_extra_all.mean(),
                       "fairness_fallback_share": g.fairness_fallback_share.mean()})
    Q4 = pd.DataFrame(q4)
    if len(Q4):
        Q4["pareto"] = False
        for sc, g in Q4.groupby("scenario_id"):
            for i, r in g.iterrows():
                dom = ((g.TSTT_mean <= r.TSTT_mean) & (g.p95_detour_adopt_pct <= r.p95_detour_adopt_pct)
                       & ((g.TSTT_mean < r.TSTT_mean) | (g.p95_detour_adopt_pct < r.p95_detour_adopt_pct))).any()
                Q4.at[i, "pareto"] = not dom
    Q4.to_csv(RES / "q4_pareto.csv", index=False, float_format="%.5g")

    # ---- evaluation_summary.json (lead's API contract) ----
    ev = []
    metric_map = {"TSTT_veh_h": "tstt_veh_h", "mean_tt_min": "mean_tt_min", "p95_tt_min": "p95_tt_min", "unfinished_trips": "unfinished_trips",
                  "p95_detour_pct": "p95_detour_pct", "throughput_veh_h": "throughput_veh_h", "overloaded_edge_h": "overloaded_edge_h",
                  "realised_violation_share_all": "realised_violation_share_frac"}

    def lab(row):
        if row["name"] == "base":
            return "baseline@adoption=0"
        if row["family"] in ("main", "stress"):
            return f"{row['name']}@adoption=0.5"
        return row["name"].replace("@", "@adoption=").replace(",", ",")

    for (fam, sc, dmul, nm), g in df.groupby(["family", "scenario_id", "demand_mult", "name"]):
        if fam != "main" and nm == "base" and fam != "stress":
            continue
        sid = sc if dmul == 1.0 else f"{sc}@demand_x{dmul}(stress)"
        if fam == "delay":
            sid = f"{sc}(delayed_obs)"
        for m, key in metric_map.items():
            v = g[m].astype(float).to_numpy()
            v = v[np.isfinite(v)]
            if not len(v):
                continue
            ev.append({"scenario_id": sid, "strategy": lab({"name": nm, "family": fam}), "metric": key, "mean": float(v.mean()),
                       "sd": float(v.std(ddof=1)) if len(v) > 1 else 0.0, "n_seeds": int(len(v)), "ci95": boot_ci(v)})
    em = RES / "emergency_results.csv"
    if em.exists():
        E = pd.read_csv(em)
        for sc, g in E.groupby("scenario_id"):
            for s_ in ("E1", "E2", "E3"):
                v = g[f"{s_}_time_s"].astype(float).to_numpy()
                ok = np.isfinite(v)
                if ok.any():
                    ev.append({"scenario_id": sc, "strategy": s_, "metric": "trip_time_s_arrived", "mean": float(v[ok].mean()),
                               "sd": float(v[ok].std(ddof=1)) if ok.sum() > 1 else 0.0, "n_seeds": 1, "ci95": boot_ci(v[ok]),
                               "n_requests": int(len(v)), "n_arrived": int(ok.sum())})
                ev.append({"scenario_id": sc, "strategy": s_, "metric": "success_share_frac", "mean": float(ok.mean()), "sd": 0.0, "n_seeds": 1,
                           "ci95": boot_ci(ok.astype(float)), "n_requests": int(len(v))})
    (RES / "evaluation_summary.json").write_text(json.dumps(ev, indent=1, allow_nan=False, default=float).replace("NaN", "null"), encoding="utf-8")

    charts(df, S, PP, Q4, Q5)
    print(f"runs {len(df)} failed {len(fails)}; summary rows {len(S)}; paired {len(PP)}; eval entries {len(ev)}")


def _save(fig, name):
    fig.tight_layout()
    fig.savefig(CH / name, dpi=110)
    plt.close(fig)
    kb = (CH / name).stat().st_size / 1024
    assert kb < 300, f"{name} {kb:.0f} KB"


def charts(df, S, PP, Q4, Q5):
    CH.mkdir(parents=True, exist_ok=True)
    # 1. main: paired TSTT difference vs 0 % adoption baseline, per scenario
    m = PP[(PP.family == "main") & (PP.b == "base") & (PP.metric == "TSTT_veh_h")]
    if len(m):
        scs = sorted(m.scenario_id.unique())
        fig, axes = plt.subplots(1, len(scs), figsize=(3.1 * len(scs), 3.0), sharey=False)
        for ax, sc in zip(np.atleast_1d(axes), scs):
            g = m[m.scenario_id == sc].set_index("a").loc[list("ABCDEF")]
            y = g.mean_diff.to_numpy()
            err = np.vstack([y - g.ci95_lo.to_numpy(), g.ci95_hi.to_numpy() - y])
            ax.bar(range(6), y, color=SLOTS[0], width=0.6)
            ax.errorbar(range(6), y, yerr=err, fmt="none", ecolor=TXT, lw=1, capsize=3)
            ax.axhline(0, color=TXT2, lw=0.8)
            ax.set_xticks(range(6), list("ABCDEF"))
            ax.set_title(f"{sc}", color=TXT)
            ax.set_ylabel("ΔTSTT vs 0 % adoption (veh·h)")
        fig.suptitle("Strategies at 50 % adoption: paired ΔTSTT, mean and bootstrap 95 % CI over seeds (simulation)", fontsize=8.5, color=TXT)
        _save(fig, "main_delta_tstt.png")
    # 2. adoption sweep
    ad = PP[PP.family == "adoption_vs_base"]
    if len(ad):
        scs = sorted(ad.scenario_id.unique())
        fig, axes = plt.subplots(1, len(scs), figsize=(3.6 * len(scs), 3.0))
        for ax, sc in zip(np.atleast_1d(axes), scs):
            for i, s_ in enumerate("BCDEF"):
                g = ad[(ad.scenario_id == sc) & (ad.a.str[0] == s_)].sort_values("adoption")
                x = np.concatenate([[0], g.adoption.to_numpy() * 100])
                y = np.concatenate([[0], g.mean_diff.to_numpy()])
                ax.plot(x, y, color=SLOTS[i], lw=2, marker="o", ms=4, label=s_)
                ax.annotate(s_, (x[-1], y[-1]), xytext=(4, 0), textcoords="offset points", color=TXT, fontsize=8, va="center")
            ax.axhline(0, color=TXT2, lw=0.8)
            ax.set_xlabel("adoption (%)")
            ax.set_ylabel("ΔTSTT vs 0 % (veh·h)")
            ax.set_title(sc, color=TXT)
            ax.legend(ncol=5, fontsize=7, loc="best")
        fig.suptitle("Adoption sweep (mean over seeds, simulation)", fontsize=8.5, color=TXT)
        _save(fig, "adoption_sweep.png")
    # 3. Pareto
    if len(Q4):
        scs = sorted(Q4.scenario_id.unique())
        fig, axes = plt.subplots(1, len(scs), figsize=(3.8 * len(scs), 3.2))
        for ax, sc in zip(np.atleast_1d(axes), scs):
            g = Q4[Q4.scenario_id == sc]
            for i, (grp, gg) in enumerate([("F (ε sweep)", g[g.strategy == "F"]), ("E (weight sweep)", g[g.strategy == "E"]),
                                           ("B/C/D", g[g.strategy.isin(["B", "C", "D"])])]):
                ax.scatter(gg.p95_detour_adopt_pct, gg.TSTT_mean, s=36, color=SLOTS[i], edgecolor="white", linewidth=1.5, label=grp, zorder=3)
                for _, r in gg.iterrows():
                    t = r.variant.replace("@1.0", "").replace(",", " ")
                    ax.annotate(t, (r.p95_detour_adopt_pct, r.TSTT_mean), xytext=(3, 3), textcoords="offset points", fontsize=6, color=TXT2)
            ax.set_xlabel("P95 realised detour of adopters (%)")
            ax.set_ylabel("TSTT (veh·h)")
            ax.set_title(sc, color=TXT)
            ax.legend(fontsize=7)
        fig.suptitle("Q4 trade-off at 100 % adoption (mean over seeds, simulation)", fontsize=8.5, color=TXT)
        _save(fig, "q4_pareto.png")
    # 4. Q5
    if len(Q5):
        scs = sorted(Q5.scenario_id.unique())
        fig, axes = plt.subplots(1, len(scs), figsize=(3.6 * len(scs), 3.0))
        for ax, sc in zip(np.atleast_1d(axes), scs):
            for i, s_ in enumerate("CEF"):
                g = Q5[(Q5.scenario_id == sc) & (Q5.strategy == s_)].sort_values("sigma")
                ax.plot(g.sigma * 100, g.value_of_prediction_veh_h, color=SLOTS[i], lw=2, marker="o", ms=4,
                        label=f"{s_} vs {'B' if s_ == 'C' else 'D'}")
            ax.axhline(0, color=TXT2, lw=0.8)
            ax.set_xlabel("injected prediction error σ (%)")
            ax.set_ylabel("value of prediction (veh·h saved)")
            ax.set_title(sc, color=TXT)
            ax.legend(fontsize=7)
        fig.suptitle("Q5 value of prediction vs error, 100 % adoption (simulation)", fontsize=8.5, color=TXT)
        _save(fig, "q5_prediction_error.png")
    # 5. per-interval series S06 seed 42
    f = RES / "runs" / "main_S06_s42_dm1.0_series.csv"
    if f.exists():
        s = pd.read_csv(f)
        fig, ax = plt.subplots(figsize=(6.4, 3.0))
        base = s[s.variant == "base"].set_index("interval")["veh_h"]
        for i, v in enumerate(["B", "C", "D", "E", "F"]):
            g = s[s.variant == v].set_index("interval")["veh_h"]
            ax.plot(g.index / 12, (g - base).to_numpy(), color=SLOTS[i], lw=1.6, label=v)
        ax.axhline(0, color=TXT2, lw=0.8)
        ax.axvspan(124 / 12, 144 / 12, color="#efefef", zorder=0)
        ax.set_xlabel("hour of day")
        ax.set_ylabel("Δ veh·h per 5 min vs 0 %")
        ax.legend(ncol=5, fontsize=7)
        ax.set_title("S06 major accident (shaded), seed 42, adoption 50 %: per-interval difference (simulation)", fontsize=8.5, color=TXT)
        _save(fig, "s06_interval_delta.png")
    # 6. network impact
    f = RES / "network_impact_pairs_results.csv"
    if f.exists():
        n = pd.read_csv(f)
        n = n[n.seed == 42]
        fig, ax = plt.subplots(figsize=(6.4, 3.2))
        for i, (road, g) in enumerate(n.groupby("source_road_id")):
            g = g.sort_values("diversion_pct")
            ax.plot(g.diversion_pct, g.delta_TSTT_veh_h, color=SLOTS[i % 8], lw=1.4, marker="o", ms=3, alpha=0.9,
                    ls="-" if i < 8 else "--")
        ax.axhline(0, color=TXT2, lw=0.8)
        ax.set_xlabel("diversion share of affected trips (%)")
        ax.set_ylabel("ΔTSTT vs no diversion (veh·h)")
        ax.set_title("Network impact pairs: 10 source roads, seed 42 (simulation); one line per road", fontsize=8.5, color=TXT)
        _save(fig, "network_impact_pairs.png")
    # 7. emergency
    f = RES / "emergency_results.csv"
    if f.exists():
        E = pd.read_csv(f)
        ok = E[E.E1_time_s.notna() & E.E2_time_s.notna() & E.E3_time_s.notna()]
        if len(ok):
            fig, ax = plt.subplots(figsize=(4.6, 3.0))
            data = [ok.E1_time_s / 60, ok.E2_time_s / 60, ok.E3_time_s / 60]
            bp = ax.boxplot(data, widths=0.5, patch_artist=True, medianprops={"color": TXT})
            for b in bp["boxes"]:
                b.set_facecolor("#cce3fd")
                b.set_edgecolor(SLOTS[0])
            ax.set_xticks([1, 2, 3], ["E1 normal", "E2 aware", "E3 aware+priority"])
            ax.set_ylabel("probe trip time (min)")
            ax.set_title(f"Emergency probes, {len(ok)} requests reached by all three (simulation)", fontsize=8.5, color=TXT)
            _save(fig, "emergency_e1_e3.png")


if __name__ == "__main__":
    main()
