"""Print the markdown tables of docs/ml/*.md from the results JSON files (no number is typed by hand).

    python ml/evaluation/report_tables.py prediction   > tables for prediction_model_report.md
    python ml/evaluation/report_tables.py robustness   > tables for issue13_robustness_report.md
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

R = Path(__file__).resolve().parent / "results"


def f(x, d=3):
    return "-" if x is None else (f"{x:.{d}f}" if isinstance(x, float) else str(x))


def prediction() -> None:
    r = json.loads((R / "prediction_results.json").read_text(encoding="utf-8"))
    print("### Overall (test, common rows)\n")
    print("| horizon | predictor | MAE | RMSE | median AE | bias | n |\n|---|---|---|---|---|---|---|")
    for h, v in r["horizons"].items():
        for n, m in v["test"]["metrics_common_rows"].items():
            a = m["all"]
            sel = " **(selected)**" if n == v["selected_by_validation_mae"] else ""
            print(f"| {h} | {n}{sel} | {f(a['mae'])} | {f(a['rmse'])} | {f(a['median_ae'])} | {f(a['bias'])} | {a['n']} |")
    print("\n### Validation MAE used for selection (common validation rows)\n")
    names = list(r["horizons"]["15min"]["validation"]["mae_common_rows"])
    print("| predictor | " + " | ".join(r["horizons"]) + " |\n|---|" + "---|" * len(r["horizons"]))
    for n in names:
        print(f"| {n} | " + " | ".join(f(v["validation"]["mae_common_rows"].get(n)) for v in r["horizons"].values()) + " |")
    print("\nrows: " + ", ".join(f"{h}: validation {v['validation']['evaluated_rows_common']}, test {v['test']['evaluated_rows_common']} "
                                 f"(of {v['test']['rows_with_target']} with a target)" for h, v in r["horizons"].items()))
    for h in ("15min", "30min", "5min"):
        v = r["horizons"][h]["test"]["metrics_common_rows"]
        sel = r["horizons"][h]["selected_by_validation_mae"]
        cols = [sel, "same_slot_history_target_time", "persistence", "time_of_day_train_hourly"]
        print(f"\n### Breakdown, {h} (test MAE, n)\n")
        print("| group | " + " | ".join(cols) + " | n |\n|---|" + "---|" * (len(cols) + 1))
        for key in ("by_road_type", "by_target_congestion_level", "by_time_of_day", "signal_controlled", "incident"):
            for g, m in v[sel][key].items():
                if m is None:
                    continue
                print(f"| {key}: {g} | " + " | ".join(f(v[c][key][g]["mae"]) if v[c][key][g] else "-" for c in cols) + f" | {m['n']} |")
        c = v[sel]["congested_subset_target_ratio_lt_0.5"]
        print("| congested subset (target ratio < 0.5) | " + " | ".join(f(v[x]["congested_subset_target_ratio_lt_0.5"]["mae"]) for x in cols) + f" | {c['n']} |")
    print("\n### Conformal intervals of the selected model (test)\n")
    print("| horizon | nominal | coverage | mean width km/h | n |\n|---|---|---|---|---|")
    for h, v in r["horizons"].items():
        for k, i in v["intervals_selected_model"].items():
            if isinstance(i, dict):
                print(f"| {h} | {i['nominal']} | {f(i['test_coverage_overall'], 4)} | {f(i['mean_width_kph'])} | {i['n_test']} |")
    print("\n| horizon | group | 90 % half width | test coverage | n test | n validation |\n|---|---|---|---|---|---|")
    for h, v in r["horizons"].items():
        for g, b in v["intervals_selected_model"]["90pct"]["by_current_ratio_group"].items():
            print(f"| {h} | {g} | {f(b['half_width_kph'])} | {f(b['test_coverage'], 4)} | {b['n_test']} | {b['n_validation']} |")
    c = r["classification_15min"]
    print(f"\n### Classification: congestion within 15 min (test, positive rate {c['positive_rate_test']})\n")
    print("| score | threshold (val) | precision | recall | F1 | PR-AUC | false alarm rate | missed rate | TP | FP | FN | TN | onsets | detected by onset | mean lead min |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for n, m in c["test"].items():
        cm, lt = m["confusion_matrix"], m["lead_time"]
        print(f"| {n} | {f(m['threshold'])} | {f(m['precision'], 4)} | {f(m['recall'], 4)} | {f(m['f1'], 4)} | {f(m['pr_auc_average_precision'], 4)} | "
              f"{f(m['false_alarm_rate_fp_over_negatives'], 5)} | {f(m['missed_event_rate_fn_over_positives'], 4)} | {cm['tp']} | {cm['fp']} | {cm['fn']} | {cm['tn']} | "
              f"{lt['onsets']} | {lt['detected_by_onset']} | {f(lt['lead_minutes_mean'], 2)} |")
    p = R / "classification_onset.json"
    if p.exists():
        o = json.loads(p.read_text(encoding="utf-8"))
        print(f"\nNot-yet-congested rows only (true event state 0 at t): n = {o['n_rows']}, positives = {o['positives']}\n")
        print("| score | precision | recall | F1 | PR-AUC | false alarm rate | TP | FP | FN |\n|---|---|---|---|---|---|---|---|---|")
        for n, m in o["scores"].items():
            cm = m["confusion_matrix"]
            print(f"| {n} | {f(m['precision'], 4)} | {f(m['recall'], 4)} | {f(m['f1'], 4)} | {f(m['pr_auc_average_precision'], 4)} | "
                  f"{f(m['false_alarm_rate_fp_over_negatives'], 5)} | {cm['tp']} | {cm['fp']} | {cm['fn']} |")
    print("\n### Four-level congestion class at +15 min (test)\n\n| predictor | accuracy | macro F1 | n |\n|---|---|---|---|")
    for n, m in c["four_level_target_congestion_15min_test"].items():
        print(f"| {n} | {f(m['accuracy'], 4)} | {f(m['macro_f1'], 4)} | {m['n']} |")
    a = R / "alert_results.json"
    if a.exists():
        al = json.loads(a.read_text(encoding="utf-8"))
        print(f"\n### Alerts (test days, {al['roads_evaluated']} roads)\n")
        print("| variant | precision | recall | onsets | alerted by onset | onset recall | mean lead min | false alerts / road-day | switches / road-day |")
        print("|---|---|---|---|---|---|---|---|---|")
        for n, v in al["variants"].items():
            i = v["interval_level"]
            print(f"| {n} | {f(i['precision'], 4)} | {f(i['recall'], 4)} | {v['onsets']} | {v['onsets_alerted_by_onset']} | {f(v['onset_recall'], 4)} | "
                  f"{f(v['lead_minutes_mean'], 2)} | {f(v['false_alerts_per_road_day'], 4)} | {f(v['alert_switches_per_road_day'], 4)} |")


def robustness() -> None:
    r = json.loads((R / "robustness_results.json").read_text(encoding="utf-8"))
    for h in ("5min", "15min", "30min"):
        print(f"\n### {h}: test MAE by condition (n = rows, identical for all predictors within a condition)\n")
        first = next(iter(r["conditions"].values()))[h]
        names = [n for n in first if isinstance(first[n], dict)]
        print("| condition | " + " | ".join(names) + " | served 90 % coverage | n |\n|---|" + "---|" * (len(names) + 2))
        for c, v in r["conditions"].items():
            m = v[h]
            n = next(m[x]["n"] for x in names if m.get(x))
            print(f"| {c} | " + " | ".join(f(m[x]["mae"]) if m.get(x) else "-" for x in names) + f" | {f(m['served_90pct_interval_coverage'], 4)} | {n} |")
        print("\nMAE ratio vs canonical test:\n\n| condition | " + " | ".join(names) + " |\n|---|" + "---|" * len(names))
        for c, v in r["mae_ratio_vs_canonical_test"].items():
            print(f"| {c} | " + " | ".join(f(v[h].get(x)) for x in names) + " |")
    print("\n### Aliasing profile (daytime 08-20, test days): mean |speed(t+k) - speed(t)| km/h\n")
    print("| dataset | " + " | ".join(f"k={k}" for k in range(1, 7)) + " |\n|---|" + "---|" * 6)
    for k in ("aliasing_canonical_test_daytime", "aliasing_jitter_test_daytime"):
        if k in r:
            print(f"| {k} | " + " | ".join(f(r[k][f'lag_{i}']) for i in range(1, 7)) + " |")
    print(f"\nhighest-demand test day: {r['highest_demand_test_day']['date']} ({r['highest_demand_test_day']['trips']:.0f} trips)")
    p = R / "robustness_retrain.json"
    if p.exists():
        rr = json.loads(p.read_text(encoding="utf-8"))
        print("\n### Experimental: XGBoost retrained on jitter days 1-21 (never served), test MAE\n")
        print("| test set | horizon | retrained XGBoost | same_slot_history_target_time | persistence | n |\n|---|---|---|---|---|---|")
        for c in ("jitter_test", "canonical_test"):
            for h, m in rr[c].items():
                k = next(x for x in m if x.startswith("xgboost_trained"))
                print(f"| {c} | {h} | {f(m[k]['mae'])} | {f(m['same_slot_history_target_time']['mae'])} | {f(m['persistence']['mae'])} | {m[k]['n']} |")


if __name__ == "__main__":
    {"prediction": prediction, "robustness": robustness}[sys.argv[1]]()
