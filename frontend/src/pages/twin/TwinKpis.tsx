import { Badge, cx } from "@/components/ui";
import { STRATEGY_INFO, fmtNum, fmtPct } from "@/lib/format";
import type { TwinSummary } from "./twinApi";

/** KPI rows: which direction is better, and how to say it in plain words. */
const ROWS: { key: string; label: string; unit: string; better: "lower" | "higher" | "none"; digits: number; plain: string }[] = [
  { key: "TSTT_veh_h", label: "Total travel time, all vehicles", unit: "veh·h", better: "lower", digits: 0, plain: "Hours spent travelling by every vehicle in the evaluation window, including trips not yet finished." },
  { key: "mean_tt_min", label: "Average trip time", unit: "min", better: "lower", digits: 2, plain: "Mean door-to-door time of trips that departed in the window." },
  { key: "p95_tt_min", label: "Slowest 5 % of trips", unit: "min", better: "lower", digits: 1, plain: "95th percentile trip time: how bad it gets for unlucky drivers." },
  { key: "completed_trips", label: "Trips completed", unit: "trips", better: "higher", digits: 0, plain: "Trips that reached their destination before the end." },
  { key: "unfinished_trips", label: "Trips still on the road at the end", unit: "trips", better: "lower", digits: 0, plain: "Vehicles still in the network or waiting to enter when the run stopped." },
  { key: "mean_total_queue_veh", label: "Average vehicles queued", unit: "veh", better: "lower", digits: 0, plain: "Vehicles waiting in queues across the network, averaged over the window." },
  { key: "max_queue_veh", label: "Longest queue on one road", unit: "veh", better: "lower", digits: 0, plain: "The largest queue seen on any single road." },
  { key: "overloaded_road_h", label: "Road-hours over capacity", unit: "h", better: "lower", digits: 1, plain: "Summed time that roads carried more traffic than their capacity." },
  { key: "total_distance_veh_km", label: "Distance driven", unit: "veh·km", better: "none", digits: 0, plain: "Total distance; coordinated routes can be longer while being faster overall." },
  { key: "fairness_fallback_trips", label: "Trips kept on their fastest route by the fairness rule", unit: "trips", better: "none", digits: 0, plain: "Vehicles whose coordinated route would have been more than 15 % slower than their fastest, so they were given the fastest instead." },
];

export function TwinKpis({ cmp }: { cmp: TwinSummary }) {
  const k = cmp.kpis;
  if (!k) return null;
  const b = STRATEGY_INFO[cmp.request.baseline_strategy]?.name ?? cmp.request.baseline_strategy;
  const t = STRATEGY_INFO[cmp.request.treatment_strategy]?.name ?? cmp.request.treatment_strategy;
  return (
    <div className="overflow-x-auto">
      <table className="w-full min-w-[560px] text-[12.5px]">
        <caption className="sr-only">
          Paired results: {b} against {t}. Change is {t} minus {b}.
        </caption>
        <thead>
          <tr className="border-b border-line text-left text-[11.5px] text-ink-3">
            <th scope="col" className="py-2 pr-3 font-medium">Measure</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{b}</th>
            <th scope="col" className="px-3 py-2 text-right font-medium">{t}</th>
            <th scope="col" className="py-2 pl-3 text-right font-medium">Change</th>
          </tr>
        </thead>
        <tbody>
          {ROWS.filter((r) => typeof k.baseline[r.key] === "number").map((r) => {
            const bv = k.baseline[r.key] as number;
            const tv = k.treatment[r.key] as number;
            const d = k.delta[r.key];
            const rel = k.relative_delta[r.key];
            const good = r.better === "none" || Math.abs(d) < 1e-9 ? null : r.better === "lower" ? d < 0 : d > 0;
            return (
              <tr key={r.key} className="border-b border-line/70 align-top">
                <th scope="row" className="py-2 pr-3 text-left font-normal">
                  <span className="text-ink">{r.label}</span>
                  <span className="block text-[11.5px] text-ink-3">{r.plain}</span>
                </th>
                <td className="num px-3 py-2 text-right text-ink-2">
                  {fmtNum(bv, r.digits)} <span className="text-ink-3">{r.unit}</span>
                </td>
                <td className="num px-3 py-2 text-right text-ink-2">
                  {fmtNum(tv, r.digits)} <span className="text-ink-3">{r.unit}</span>
                </td>
                <td className="num py-2 pl-3 text-right whitespace-nowrap">
                  <span className={cx("font-semibold", good === true && "text-good", good === false && "text-bad", good === null && "text-ink-2")}>
                    {d > 0 ? "+" : d < 0 ? "−" : ""}
                    {fmtNum(Math.abs(d), r.digits)}
                  </span>
                  {rel != null && Number.isFinite(rel) && <span className="block text-[11.5px] text-ink-3">{fmtPct(rel * 100, 1, true)}</span>}
                  {good !== null && <span className="sr-only">{good ? "better" : "worse"}</span>}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function verdict(cmp: TwinSummary): { tone: "good" | "bad" | "neutral"; text: string } | null {
  const k = cmp.kpis;
  if (!k || typeof k.delta.TSTT_veh_h !== "number") return null;
  const d = k.delta.TSTT_veh_h;
  const rel = k.relative_delta.TSTT_veh_h;
  const t = STRATEGY_INFO[cmp.request.treatment_strategy]?.name ?? cmp.request.treatment_strategy;
  const b = STRATEGY_INFO[cmp.request.baseline_strategy]?.name ?? cmp.request.baseline_strategy;
  const pct = rel != null ? ` (${fmtPct(Math.abs(rel) * 100, 1)})` : "";
  if (Math.abs(rel ?? 0) < 0.002) return { tone: "neutral", text: `${t} and ${b} gave practically the same total travel time in this simulation.` };
  return d < 0
    ? { tone: "good", text: `With ${t}, total travel time across the network decreased by ${fmtNum(Math.abs(d), 0)} vehicle-hours${pct} compared with ${b} in this simulation.` }
    : { tone: "bad", text: `With ${t}, total travel time across the network increased by ${fmtNum(d, 0)} vehicle-hours${pct} compared with ${b} in this simulation.` };
}

export function StateBadge({ state }: { state: string }) {
  const map: Record<string, ["good" | "caution" | "bad" | "neutral" | "accent", string]> = {
    queued: ["neutral", "Queued"],
    running: ["accent", "Running"],
    completed: ["good", "Completed"],
    failed: ["bad", "Failed"],
    cancelled: ["neutral", "Cancelled"],
  };
  const [tone, label] = map[state] ?? ["neutral", state];
  return <Badge tone={tone}>{label}</Badge>;
}
