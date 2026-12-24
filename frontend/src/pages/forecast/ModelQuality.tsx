/**
 * Recorded evaluation of the forecast model, read from the stored result files
 * (GET /evaluation/artifacts/ml/*.json). Nothing here is computed in the browser except
 * formatting; every figure is a recorded experiment on synthetic V2.1 test days.
 */

import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { api } from "@/api/client";
import { ErrorState, Loading, Notice, ProvenanceTag, cx } from "@/components/ui";
import { fmtNum } from "@/lib/format";

type Metric = { mae?: number; rmse?: number; n?: number };
interface Robustness {
  model_version?: string;
  seed?: number;
  conditions: Record<string, Record<string, Record<string, Metric | number>>>;
}
interface Onset {
  subset?: string;
  n_rows?: number;
  positives?: number;
  scores: Record<string, { precision: number; recall: number; f1: number; false_alarm_rate_fp_over_negatives?: number }>;
}
interface Alerts {
  roads_evaluated?: number;
  variants: Record<string, { onset_recall: number; onsets: number; false_alerts_per_road_day: number; lead_minutes_median?: number; road_days?: number }>;
}
interface Uncertainty {
  nominal?: number;
  horizons: Record<string, { conditions: Record<string, { drift_monitor_flag_rate?: number; ood_share?: number; M1_ratio_group_conformal?: { all?: { coverage: number; mean_width_kph: number } } }> }>;
}

function useArtifact<T>(name: string) {
  return useQuery({
    queryKey: ["evaluation", "artifact", "ml", name],
    queryFn: ({ signal }) => api<T>(`/evaluation/artifacts/ml/${name}.json`, { signal, timeoutMs: 45_000 }),
    staleTime: Infinity,
  });
}

const pct = (v: number | undefined | null, d = 1) => (v == null ? "—" : `${(v * 100).toFixed(d)} %`);

function mae(m: Metric | number | undefined): number | undefined {
  return typeof m === "object" && m ? m.mae : undefined;
}

function Table({ caption, head, rows, note }: { caption: string; head: string[]; rows: ReactNode[][]; note?: ReactNode }) {
  return (
    <figure className="m-0">
      <table className="w-full border-collapse text-[12px]">
        <caption className="pb-1.5 text-left text-[12.5px] font-medium text-ink">{caption}</caption>
        <thead>
          <tr className="border-b border-line-strong text-ink-3">
            {head.map((h, i) => (
              <th key={h} scope="col" className={cx("py-1 font-medium", i === 0 ? "text-left" : "text-right")}>
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={i} className="border-b border-line last:border-0">
              {r.map((c, j) =>
                j === 0 ? (
                  <th key={j} scope="row" className="py-1 pr-2 text-left font-normal text-ink-2">
                    {c}
                  </th>
                ) : (
                  <td key={j} className="num py-1 text-right text-ink">
                    {c}
                  </td>
                ),
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {note && <figcaption className="mt-1 text-[11.5px] text-ink-3">{note}</figcaption>}
    </figure>
  );
}

function Section({ title, children, loading, error, retry }: { title: string; children: ReactNode; loading: boolean; error: unknown; retry: () => void }) {
  return (
    <section className="space-y-2">
      <div className="flex items-center justify-between gap-2">
        <h3 className="text-[13px] font-semibold text-ink">{title}</h3>
        <ProvenanceTag kind="recorded" />
      </div>
      {loading ? <Loading label="Loading recorded result" className="py-2" /> : error ? <ErrorState error={error} onRetry={retry} compact /> : children}
    </section>
  );
}

const CONDITION_LABEL: Record<string, string> = {
  canonical_test: "Normal test days",
  canonical_rain_rows: "Rain",
  canonical_incident_rows: "Roads with an incident",
  missing_sensor_20pct: "20 % of readings missing",
  delayed_sensor_10min_30pct_roads: "Readings 10 min late on 30 % of roads",
  jitter_test: "Signal timing shifted (jitter)",
  jitter_incident_rows: "Jitter and an incident",
};

export function ModelQuality() {
  const rob = useArtifact<Robustness>("robustness_results");
  const onset = useArtifact<Onset>("classification_onset");
  const alerts = useArtifact<Alerts>("alert_results");
  const unc = useArtifact<Uncertainty>("uncertainty_results");

  const canon = rob.data?.conditions?.canonical_test;
  const drift = (cond: string) => unc.data?.horizons?.["15min"]?.conditions?.[cond]?.drift_monitor_flag_rate;

  const onsetRows: [string, string][] = [
    ["hgb_classifier_score", "Dedicated onset classifier (used)"],
    ["selected_regression_15min_ratio", "Speed forecast with a threshold"],
    ["same_slot_target_time_ratio", "Same time on earlier days"],
    ["persistence_ratio", "Assume nothing changes"],
  ];
  const variant = alerts.data?.variants;
  const obs = variant?.current_state_only_observed_hysteresis;
  const fc = variant?.current_plus_forecast_5_15_30;

  return (
    <div className="space-y-5 pt-1">
      <p className="text-[12.5px] text-ink-2">
        These figures come from stored test runs on held-out days of the <strong>synthetic</strong> V2.1 history (model {rob.data?.model_version ?? "…"}). Lower error is
        better. They show how the model behaves on simulated data, not how accurate it would be on real Dhaka traffic.
      </p>

      <Section title="Forecast error by horizon" loading={rob.isLoading} error={rob.error} retry={() => rob.refetch()}>
        {canon && (
          <Table
            caption="Average speed error (km/h), normal test days"
            head={["Horizon", "Assume no change", "Same time earlier days", "TransitIQ model", "Range held"]}
            rows={["5min", "15min", "30min"].map((h) => {
              const r = canon[h] ?? {};
              return [
                h.replace("min", " min"),
                fmtNum(mae(r.persistence), 3),
                fmtNum(mae(r.same_slot_history_target_time), 3),
                <strong key="x" className="font-semibold">
                  {fmtNum(mae(r["served:xgboost"]), 3)}
                </strong>,
                pct(typeof r.served_90pct_interval_coverage === "number" ? r.served_90pct_interval_coverage : undefined),
              ];
            })}
            note="“Range held”: share of test readings inside the 90 % likely range (target 90 %). Junction connectors are excluded from these rows."
          />
        )}
      </Section>

      <Section title="When conditions change (15 min ahead)" loading={rob.isLoading || unc.isLoading} error={rob.error ?? unc.error} retry={() => (rob.refetch(), unc.refetch())}>
        {rob.data && (
          <Table
            caption="Error and range coverage under stress conditions"
            head={["Condition", "Error (km/h)", "Range held", "Flagged unusual"]}
            rows={Object.keys(CONDITION_LABEL)
              .filter((c) => rob.data!.conditions[c]?.["15min"])
              .map((c) => {
                const r = rob.data!.conditions[c]["15min"];
                const d = c === "canonical_test" ? drift("canonical_test") : c === "jitter_test" ? drift("jitter_test") : c === "missing_sensor_20pct" ? drift("missing_20pct") : c === "delayed_sensor_10min_30pct_roads" ? drift("delayed_10min_30pct_roads") : undefined;
                return [
                  CONDITION_LABEL[c],
                  fmtNum(mae(r["served:xgboost"]), 3),
                  pct(typeof r.served_90pct_interval_coverage === "number" ? r.served_90pct_interval_coverage : undefined),
                  d == null ? "—" : pct(d),
                ];
              })}
            note="“Flagged unusual”: share of readings the drift monitor marks as unreliable. When signal timing shifts, the range holds much less often than 90 %, so the page flags those roads instead of trusting the range."
          />
        )}
      </Section>

      <Section title="Spotting congestion before it starts" loading={onset.isLoading} error={onset.error} retry={() => onset.refetch()}>
        {onset.data && (
          <Table
            caption={`Congestion onset within 15 min (${fmtNum(onset.data.positives ?? null, 0)} onsets in ${fmtNum(onset.data.n_rows ?? null, 0)} test readings)`}
            head={["Method", "Precision", "Recall", "F1"]}
            rows={onsetRows
              .filter(([k]) => onset.data!.scores[k])
              .map(([k, label]) => {
                const s = onset.data!.scores[k];
                return [label, fmtNum(s.precision, 3), fmtNum(s.recall, 3), <strong key="f">{fmtNum(s.f1, 3)}</strong>];
              })}
            note="Recall: share of real onsets caught. Precision: share of warnings that were right. F1 balances the two (1 is perfect)."
          />
        )}
      </Section>

      <Section title="Alerts: earlier warning, more false alarms" loading={alerts.isLoading} error={alerts.error} retry={() => alerts.refetch()}>
        {obs && fc && (
          <Table
            caption={`Alert policies on ${fmtNum(alerts.data?.roads_evaluated ?? null, 0)} roads (${fmtNum(obs.onsets, 0)} congestion onsets)`}
            head={["Alerts based on", "Onsets warned", "False alerts per road-day", "Median warning"]}
            rows={[
              ["Current readings only", pct(obs.onset_recall), fmtNum(obs.false_alerts_per_road_day, 3), obs.lead_minutes_median != null ? `${obs.lead_minutes_median} min` : "—"],
              ["Current readings + forecasts (used)", pct(fc.onset_recall), fmtNum(fc.false_alerts_per_road_day, 3), fc.lead_minutes_median != null ? `${fc.lead_minutes_median} min` : "—"],
            ]}
            note={
              obs.false_alerts_per_road_day > 0
                ? `Adding forecasts warns of more onsets, at the cost of ${(fc.false_alerts_per_road_day / obs.false_alerts_per_road_day).toFixed(1)}× as many false alerts.`
                : "Adding forecasts warns of more onsets, at the cost of more false alerts."
            }
          />
        )}
      </Section>

      <Notice tone="caution" title="Known limits">
        <ul className="list-disc space-y-1 pl-4">
          <li>Trained and tested on synthetic traffic only. There is no independent real-world test set.</li>
          <li>
            Signal-cycle aliasing (Issue 13): when signal timings differ from the assumed plans, errors grow and the likely range holds far less often. This is
            mitigated by drift flags and fallbacks, not solved.
          </li>
          <li>Signal timings in the model are assumed, not measured.</li>
          <li>Retraining on mixed normal and jittered data was not part of the served model; the served model is unchanged.</li>
        </ul>
      </Notice>
    </div>
  );
}
