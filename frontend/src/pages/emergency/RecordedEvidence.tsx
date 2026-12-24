/**
 * Benefit and cost of simulated signal priority, computed in the browser from the stored
 * experiment rows (experiments/phase2b/results/emergency_results.csv, served by the API).
 * Nothing here is hardcoded: every figure comes from those rows.
 */

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { api } from "@/api/client";
import { Badge, Disclosure, ErrorState, KeyValue, Loading, Panel, ProvenanceTag } from "@/components/ui";
import { fmtDuration, fmtNum, fmtPct } from "@/lib/format";

type Row = Record<string, string | number | null>;
interface CsvArtifact {
  source: string;
  columns: string[];
  n_rows: number;
  truncated: boolean;
  rows: Row[];
}

const num = (v: unknown): number | null => (typeof v === "number" && Number.isFinite(v) ? v : null);

function median(xs: number[]): number | null {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

export function useEmergencyEvidence() {
  const q = useQuery({
    queryKey: ["artifact", "experiments", "emergency_results.csv"],
    queryFn: ({ signal }) => api<CsvArtifact>("/evaluation/artifacts/experiments/emergency_results.csv", { signal }),
    staleTime: Infinity,
  });
  const stats = useMemo(() => {
    const rows = q.data?.rows;
    if (!rows?.length) return null;
    const arrived = (r: Row, s: string) => r[`${s}_status`] === "arrived" && num(r[`${s}_time_s`]) !== null;
    const all3 = rows.filter((r) => arrived(r, "E1") && arrived(r, "E2") && arrived(r, "E3"));
    const t = (r: Row, s: string) => num(r[`${s}_time_s`])!;
    const mean = (s: string) => (all3.length ? all3.reduce((a, r) => a + t(r, s), 0) / all3.length : null);
    const save32 = all3.map((r) => t(r, "E2") - t(r, "E3"));
    const diff21 = all3.map((r) => t(r, "E2") - t(r, "E1"));
    // Same requests as the median saving: those reached by E1, E2 and E3.
    const otherCost = all3.reduce((a, r) => a + (num(r.delta_TSTT_other_veh_h) ?? 0), 0);
    const recov = rows.map((r) => num(r.recovery_min_after_E3_arrival)).filter((v): v is number => v !== null);
    const scenarios = [...new Set(rows.map((r) => String(r.scenario_id)))].sort();
    return {
      n: rows.length,
      scenarios,
      arrived: { E1: rows.filter((r) => arrived(r, "E1")).length, E2: rows.filter((r) => arrived(r, "E2")).length, E3: rows.filter((r) => arrived(r, "E3")).length },
      nAll3: all3.length,
      mean: { E1: mean("E1"), E2: mean("E2"), E3: mean("E3") },
      medianSaving: median(save32),
      e3Faster: save32.filter((v) => v > 1).length,
      e3Slower: save32.filter((v) => v < -1).length,
      e2SlowerThanE1: diff21.filter((v) => v > 1).length,
      e2FasterThanE1: diff21.filter((v) => v < -1).length,
      otherCost,
      maxRecovery: recov.length ? Math.max(...recov) : null,
      source: q.data!.source,
    };
  }, [q.data]);
  return { ...q, stats };
}

export function RecordedEvidence() {
  const ev = useEmergencyEvidence();
  const s = ev.stats;
  return (
    <Panel>
      <div className="flex items-start justify-between gap-2 border-b border-line px-4 py-2.5">
        <div>
          <h2 className="text-[13.5px] font-semibold">What signal priority gained and cost</h2>
          <p className="text-[12px] text-ink-3">Recorded digital-twin experiment: emergency trips simulated with all three strategies on the same traffic.</p>
        </div>
        <ProvenanceTag kind="recorded" />
      </div>
      {ev.isLoading ? (
        <Loading label="Loading recorded results" />
      ) : ev.isError ? (
        <ErrorState error={ev.error} onRetry={() => ev.refetch()} compact className="m-3" />
      ) : !s ? (
        <p className="px-4 py-3 text-[12.5px] text-ink-3">No recorded emergency experiment is stored on this server.</p>
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 px-4 py-3">
            <div className="rounded-[var(--radius-md)] border border-good/25 bg-good-soft/50 px-3 py-2">
              <div className="text-[12px] text-ink-3">Benefit for the emergency vehicle</div>
              <div className="num mt-0.5 text-[20px] font-semibold text-good">{s.medianSaving != null ? `−${fmtDuration(s.medianSaving)}` : "—"}</div>
              <div className="text-[11.5px] text-ink-3">median trip time saved vs emergency-aware routing, {s.nAll3} requests reached by all methods</div>
            </div>
            <div className="rounded-[var(--radius-md)] border border-bad/25 bg-bad-soft/50 px-3 py-2">
              <div className="text-[12px] text-ink-3">Cost for other traffic</div>
              <div className="num mt-0.5 text-[20px] font-semibold text-bad">+{fmtNum(s.otherCost, 1)}</div>
              <div className="text-[11.5px] text-ink-3">extra vehicle-hours in total, same {s.nAll3} requests</div>
            </div>
          </div>
          <p className="px-4 pb-3 text-[12.5px] text-ink-2">
            Signal priority reduced emergency travel time in this simulation (faster in {s.e3Faster} of {s.nAll3} trips, slower in {s.e3Slower}) but increased delay
            for other vehicles. Trips without a signalised junction on the route gain nothing.
          </p>
          <div className="overflow-x-auto border-t border-line">
            <table className="w-full text-[12.5px]">
              <caption className="sr-only">Mean trip time by strategy over requests reached by all three strategies</caption>
              <thead>
                <tr className="text-left text-ink-3">
                  <th scope="col" className="px-4 py-2 font-medium">
                    Strategy
                  </th>
                  <th scope="col" className="px-2 py-2 text-right font-medium">
                    Arrived
                  </th>
                  <th scope="col" className="px-4 py-2 text-right font-medium">
                    Mean time*
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {(["E1", "E2", "E3"] as const).map((k) => (
                  <tr key={k}>
                    <th scope="row" className="px-4 py-2 text-left font-normal">
                      <span className="font-medium text-ink">{k}</span>{" "}
                      <span className="text-ink-3">{k === "E1" ? "normal" : k === "E2" ? "emergency-aware" : "+ simulated priority"}</span>
                    </th>
                    <td className="num px-2 py-2 text-right">
                      {s.arrived[k]} / {s.n}
                    </td>
                    <td className="num px-4 py-2 text-right">{fmtDuration(s.mean[k])}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="px-4 py-2 text-[11.5px] text-ink-3">* Over the {s.nAll3} requests reached by all three strategies. Requests that were not reached stay in the totals.</p>
          </div>
          <Disclosure summary="Negative findings and method">
            <ul className="list-disc space-y-1 pl-4">
              <li>
                Emergency-aware routing (E2) was <strong>slower</strong> than normal routing in {s.e2SlowerThanE1} of {s.nAll3} trips and faster in {s.e2FasterThanE1}:
                re-planning on travel times that are a few minutes old can lead into a queue that formed meanwhile.
              </li>
              <li>
                Not every trip arrived within the simulated window: E1 {s.arrived.E1}, E2 {s.arrived.E2}, E3 {s.arrived.E3} of {s.n} ({fmtPct(((s.n - s.arrived.E3) / s.n) * 100, 0)} not reached even with priority).
              </li>
              {s.maxRecovery != null && <li>Longest queue recovery after a priority window: {fmtNum(s.maxRecovery, 1)} min.</li>}
            </ul>
            <KeyValue
              className="mt-3"
              rows={[
                ["Requests", s.n],
                ["Scenarios", s.scenarios.join(", ")],
                ["Seeds", "1 (one base day)"],
                ["Source", <span className="font-mono text-[11px]">{s.source}</span>],
              ]}
            />
            <p className="mt-2">
              <Badge tone="caution">Simulated</Badge> Signal priority was modelled as a 60-second green window at each signalised approach on the planned route,
              with conflicting approaches held red. Synthetic traffic, assumed signal timings.
            </p>
          </Disclosure>
        </>
      )}
    </Panel>
  );
}
