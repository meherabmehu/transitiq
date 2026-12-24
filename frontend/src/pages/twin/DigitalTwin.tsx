/**
 * Page 5 — Digital Twin Simulator.
 * Today's routing against TransitIQ under identical conditions: the same scenario, demand,
 * seed, incidents and evaluation window, run interval by interval in one worker (lockstep).
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Play, RotateCcw, Square } from "lucide-react";
import { Suspense, lazy, useEffect, useMemo, useState } from "react";
import { api } from "@/api/client";
import { useScenarios } from "@/api/queries";
import { PageHeader } from "@/components/PageHeader";
import { RequireRole } from "@/components/RequireRole";
import { Badge, Button, Disclosure, EmptyState, ErrorState, Field, Indeterminate, Loading, Notice, Panel, PanelHeader, ProvenanceTag, cx, inputClass } from "@/components/ui";
import { useAuth } from "@/app/session";
import { STRATEGY_INFO, fmtDateTime, fmtNum, fmtPct } from "@/lib/format";
import { TwinKpis, StateBadge, verdict } from "./TwinKpis";
import { TwinPlayback } from "./TwinPlayback";
import { ACTIVE, useCapabilities, useComparison, useComparisons, useStoredResults, type TwinSummary } from "./twinApi";

const TwinChart = lazy(() => import("./TwinChart"));
const STRATS = ["canonical", "A", "B", "C", "D", "E", "F"];

export default function DigitalTwin() {
  const qc = useQueryClient();
  const auth = useAuth();
  const scenarios = useScenarios();
  const caps = useCapabilities();
  const list = useComparisons();
  const [scenario, setScenario] = useState("S02");
  const [baseline, setBaseline] = useState("canonical");
  const [treatment, setTreatment] = useState("F");
  const [seed, setSeed] = useState(42);
  const [adoption, setAdoption] = useState(0.5);
  const [selected, setSelected] = useState<string | null>(null);

  const comparisons = useMemo(() => (list.data ?? []).filter((c) => c.kind === "comparison"), [list.data]);
  useEffect(() => {
    if (!selected && comparisons.length) setSelected((comparisons.find((c) => c.state === "completed") ?? comparisons[0]).comparison_id);
  }, [comparisons, selected]);

  const cmp = useComparison(selected);
  const start = useMutation({
    mutationFn: () =>
      api<TwinSummary>("/twin/comparisons", {
        method: "POST",
        body: { scenario_id: scenario, seed, baseline_strategy: baseline, treatment_strategy: treatment, adoption },
      }),
    onSuccess: (c) => {
      setSelected(c.comparison_id);
      qc.invalidateQueries({ queryKey: ["twin", "comparisons"] });
    },
  });
  const act = useMutation({
    mutationFn: ({ id, action }: { id: string; action: "cancel" | "rerun" }) => api<TwinSummary>(`/twin/comparisons/${id}/${action}`, { method: "POST" }),
    onSuccess: (c, v) => {
      if (v.action === "rerun") setSelected(c.comparison_id);
      qc.invalidateQueries({ queryKey: ["twin"] });
    },
  });

  const scen = scenarios.data?.find((s) => s.scenario_id === scenario);
  const cap = caps.data?.scenarios.find((c) => c.scenario_id === scenario);
  const c = cmp.data;
  const v = c ? verdict(c) : null;
  const titleOf = (id: string) => scenarios.data?.find((s) => s.scenario_id === id)?.title ?? id;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Digital Twin"
        lead="Run the same simulated hour twice — once with today's route choices, once with TransitIQ — and compare the outcome under identical conditions."
        tags={<ProvenanceTag kind="simulation" />}
        help={{
          body: (
            <>
              <p>
                A comparison runs two copies of the traffic model side by side, one 5-minute interval at a time. Both get the same scenario, the same travel
                demand drawn with the same random seed, the same incidents and the same evaluation window. Only the routing strategy differs.
              </p>
              <p>
                <strong>Adoption</strong> is the share of drivers who follow the strategy; the rest keep today's behaviour. <strong>Total travel time</strong>{" "}
                adds up the hours spent by every vehicle, including a penalty for trips that have not finished.
              </p>
              <p>
                These are simulations on the synthetic V2.1 network (an aggregate queue model with assumed signal timings). They show what the model predicts,
                not what would happen on Dhaka's streets. If TransitIQ does worse in a run, the page shows it as worse.
              </p>
            </>
          ),
        }}
      />

      <div className="scroll-thin flex-1 overflow-y-auto">
        <div className="mx-auto grid max-w-[1400px] gap-4 p-4 xl:grid-cols-[340px_1fr]">
          {/* setup + history */}
          <div className="flex flex-col gap-4">
            <Panel>
              <PanelHeader title="Set up a comparison" subtitle="Both sides share everything except the strategy." />
              <div className="space-y-3 px-4 py-3">
                <Field label="Scenario" htmlFor="tw-scen" hint={scen?.purpose}>
                  <select id="tw-scen" className={inputClass} value={scenario} onChange={(e) => setScenario(e.target.value)} disabled={!scenarios.data}>
                    {(scenarios.data ?? []).map((s) => (
                      <option key={s.scenario_id} value={s.scenario_id}>
                        {s.title} ({s.scenario_id})
                      </option>
                    ))}
                  </select>
                </Field>
                {cap && (
                  <div className="text-[12px] text-ink-3">
                    <Badge tone={cap.level === "full" ? "good" : cap.level === "partial" ? "caution" : "unknown"}>
                      {cap.level === "full" ? "Fully applied in the twin" : cap.level === "partial" ? "Partly applied" : cap.level === "experimental_only" ? "Experiments only" : "Not supported"}
                    </Badge>{" "}
                    {cap.live_twin}
                    {cap.gap && <span className="block pt-1 text-caution">Gap: {cap.gap}</span>}
                  </div>
                )}
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Compare" htmlFor="tw-b">
                    <select id="tw-b" className={inputClass} value={baseline} onChange={(e) => setBaseline(e.target.value)}>
                      {STRATS.map((s) => (
                        <option key={s} value={s}>
                          {STRATEGY_INFO[s].name}
                        </option>
                      ))}
                    </select>
                  </Field>
                  <Field label="Against" htmlFor="tw-t">
                    <select id="tw-t" className={inputClass} value={treatment} onChange={(e) => setTreatment(e.target.value)}>
                      {STRATS.map((s) => (
                        <option key={s} value={s}>
                          {STRATEGY_INFO[s].name}
                        </option>
                      ))}
                    </select>
                  </Field>
                </div>
                <p className="text-[12px] text-ink-3">{STRATEGY_INFO[treatment]?.plain}</p>
                <div className="grid grid-cols-2 gap-3">
                  <Field label="Drivers following it" htmlFor="tw-ad" hint={`${Math.round(adoption * 100)} % adoption`}>
                    <input id="tw-ad" type="range" min={0.1} max={1} step={0.1} value={adoption} onChange={(e) => setAdoption(Number(e.target.value))} className="accent-[var(--color-accent)]" />
                  </Field>
                  <Field label="Random seed" htmlFor="tw-seed" hint="Same seed = same demand">
                    <input id="tw-seed" type="number" min={0} max={100000} className={inputClass} value={seed} onChange={(e) => setSeed(Number(e.target.value) || 0)} />
                  </Field>
                </div>
                {baseline === treatment && <Notice tone="caution">Choose two different strategies.</Notice>}
                <RequireRole role="admin" action="Starting a simulation run">
                  <Button variant="primary" className="w-full" icon={<Play className="size-4" />} busy={start.isPending} disabled={baseline === treatment} onClick={() => start.mutate()}>
                    Run comparison
                  </Button>
                  <p className="mt-1.5 text-[11.5px] text-ink-3">Takes a few minutes. The first run after a restart also prepares the network (about 30 s to 2 min).</p>
                </RequireRole>
                {start.isError && <ErrorState error={start.error} compact />}
              </div>
            </Panel>

            <Panel>
              <PanelHeader title="Comparisons on this server" subtitle="Open a completed one to replay it." />
              {list.isLoading ? (
                <Loading />
              ) : list.isError ? (
                <div className="p-3">
                  {auth.authenticated ? <ErrorState error={list.error} onRetry={() => list.refetch()} compact /> : <RequireRole role={["traffic_operator", "emergency_operator"]} action="Viewing comparison runs" />}
                </div>
              ) : comparisons.length === 0 ? (
                <EmptyState icon={<FlaskConical className="size-5" />} title="No comparisons yet" body="An administrator can start one above. Stored multi-seed results for each scenario are shown on the right." />
              ) : (
                <ul className="divide-y divide-line">
                  {comparisons.map((x) => (
                    <li key={x.comparison_id}>
                      <button
                        type="button"
                        onClick={() => setSelected(x.comparison_id)}
                        aria-pressed={x.comparison_id === selected}
                        className={cx("flex w-full items-start justify-between gap-2 px-4 py-2.5 text-left hover:bg-surface-2", x.comparison_id === selected && "bg-accent-soft")}
                      >
                        <span className="min-w-0">
                          <span className="block truncate text-[13px] font-medium text-ink">{titleOf(x.scenario_id)}</span>
                          <span className="block text-[11.5px] text-ink-3">
                            {STRATEGY_INFO[x.request.baseline_strategy]?.name} vs {STRATEGY_INFO[x.request.treatment_strategy]?.name} · seed {x.request.seed} · {fmtDateTime(x.created_at)}
                          </span>
                        </span>
                        <StateBadge state={x.state} />
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          </div>

          {/* result */}
          <div className="flex min-w-0 flex-col gap-4">
            {!selected ? (
              <Panel>
                <EmptyState title="Choose a scenario and run a comparison" body="Or open a completed comparison from the list. Stored results from the experiment runs are shown below." />
              </Panel>
            ) : cmp.isLoading ? (
              <Panel>
                <Loading label="Loading comparison" />
              </Panel>
            ) : cmp.isError ? (
              <ErrorState error={cmp.error} onRetry={() => cmp.refetch()} />
            ) : c ? (
              <>
                <Panel>
                  <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
                    <div className="min-w-0">
                      <div className="flex flex-wrap items-center gap-2">
                        <h2 className="text-[15px] font-semibold text-ink">{titleOf(c.scenario_id)}</h2>
                        <StateBadge state={c.state} />
                        <ProvenanceTag kind={ACTIVE.includes(c.state) ? "simulation" : "recorded"} />
                      </div>
                      <p className="mt-0.5 text-[12.5px] text-ink-3">
                        {STRATEGY_INFO[c.request.baseline_strategy]?.name} vs {STRATEGY_INFO[c.request.treatment_strategy]?.name} · {Math.round(c.request.adoption * 100)} % adoption · seed{" "}
                        {c.request.seed}
                        {c.window && ` · evaluated ${c.window.evaluation_start_time}–${c.window.end_time} simulated time`}
                        {c.runtime_s != null && ` · ran in ${fmtNum(c.runtime_s / 60, 1)} min`}
                      </p>
                    </div>
                    <RequireRole role="admin" action="Controlling runs" className="hidden">
                      <div className="flex gap-2">
                        {ACTIVE.includes(c.state) ? (
                          <Button size="sm" variant="danger" icon={<Square className="size-3.5" />} busy={act.isPending} onClick={() => act.mutate({ id: c.comparison_id, action: "cancel" })}>
                            Stop
                          </Button>
                        ) : (
                          <Button size="sm" icon={<RotateCcw className="size-3.5" />} busy={act.isPending} onClick={() => act.mutate({ id: c.comparison_id, action: "rerun" })}>
                            Run again (same inputs)
                          </Button>
                        )}
                      </div>
                    </RequireRole>
                  </div>
                  {ACTIVE.includes(c.state) && (
                    <div className="border-t border-line px-4 py-3">
                      {c.state === "queued" ? (
                        <Indeterminate label="Waiting for the simulation worker (one comparison runs at a time)." />
                      ) : c.progress > 0 ? (
                        <div>
                          <div className="h-1.5 overflow-hidden rounded-full bg-sunken" role="progressbar" aria-valuenow={Math.round(c.progress * 100)} aria-valuemin={0} aria-valuemax={100}>
                            <div className="h-full bg-accent transition-[width]" style={{ width: `${c.progress * 100}%` }} />
                          </div>
                          <div className="mt-1.5 text-[12px] text-ink-3">{Math.round(c.progress * 100)} % of simulated intervals done</div>
                        </div>
                      ) : (
                        <Indeterminate label="Preparing the network and the shared starting state…" />
                      )}
                    </div>
                  )}
                  {c.state === "failed" && <ErrorState className="mx-4 mb-3" error={new Error(c.error ?? "failed")} />}
                  {c.state === "failed" && c.error && <p className="px-4 pb-3 text-[12.5px] text-ink-2">Reason reported by the server: {c.error}</p>}
                  {v && (
                    <div className={cx("border-t border-line px-4 py-3 text-[14px]", v.tone === "good" ? "bg-good-soft/60" : v.tone === "bad" ? "bg-bad-soft/60" : "bg-surface-2")}>
                      <span className="font-medium text-ink">{v.text}</span>
                      <span className="block pt-1 text-[12px] text-ink-3">One run with one seed. Stored multi-seed results below show how much runs vary.</span>
                    </div>
                  )}
                </Panel>

                {c.state === "completed" && c.kpis && (
                  <>
                    <Panel>
                      <PanelHeader title="Results side by side" subtitle="Change = TransitIQ side minus comparison side. Green is better, red is worse; the word is in the table for screen readers." />
                      <div className="px-4 py-2">
                        <TwinKpis cmp={c} />
                      </div>
                    </Panel>
                    <Panel>
                      <PanelHeader title="Over time" subtitle="Vehicle-hours spent in each 5-minute interval on both sides." />
                      <Suspense fallback={<Loading label="Loading chart" />}>
                        <TwinChart cmp={c} />
                      </Suspense>
                    </Panel>
                    <Panel>
                      <PanelHeader title="Watch both runs" subtitle="Same network, legend and interval on both maps. Use play or the slider." />
                      <TwinPlayback cmp={c} />
                    </Panel>
                  </>
                )}
              </>
            ) : null}

            <StoredResults scenario={c?.scenario_id ?? scenario} title={titleOf(c?.scenario_id ?? scenario)} />
          </div>
        </div>
      </div>
    </div>
  );
}

const METRICS: [string, string, "lower" | "higher"][] = [
  ["tstt_veh_h", "Total travel time (veh·h)", "lower"],
  ["mean_tt_min", "Average trip (min)", "lower"],
  ["p95_detour_pct", "95th percentile detour (%)", "lower"],
  ["unfinished_trips", "Unfinished trips", "lower"],
];

function StoredResults({ scenario, title }: { scenario: string; title: string }) {
  const res = useStoredResults(scenario);
  const rows = res.data ?? [];
  const strategies = [...new Set(rows.map((r) => r.strategy))].sort();
  const cell = (s: string, m: string) => rows.find((r) => r.strategy === s && r.metric === m);
  return (
    <Panel>
      <PanelHeader title={`Stored experiment results — ${title}`} subtitle="Mean over seeds with the 95 % interval, from the Phase 2B experiment runs." actions={<ProvenanceTag kind="recorded" />} />
      {res.isLoading ? (
        <Loading />
      ) : res.isError || rows.length === 0 ? (
        <EmptyState title="No stored multi-seed results for this scenario" body="Only some scenarios were run with several seeds. Run a live comparison above to evaluate this one." />
      ) : (
        <>
          <div className="overflow-x-auto px-4 py-2">
            <table className="w-full min-w-[620px] text-[12.5px]">
              <thead>
                <tr className="border-b border-line text-left text-[11.5px] text-ink-3">
                  <th className="py-2 pr-3 font-medium" scope="col">Strategy</th>
                  {METRICS.map(([m, label]) => (
                    <th key={m} className="px-2 py-2 text-right font-medium" scope="col">
                      {label}
                    </th>
                  ))}
                  <th className="py-2 pl-2 text-right font-medium" scope="col">Seeds</th>
                </tr>
              </thead>
              <tbody>
                {strategies.map((s) => {
                  const [code, adopt] = s.split("@adoption=");
                  return (
                    <tr key={s} className="border-b border-line/70">
                      <th scope="row" className="py-1.5 pr-3 text-left font-normal text-ink">
                        {STRATEGY_INFO[code]?.name ?? code}
                        {adopt && <span className="text-ink-3"> · {fmtPct(Number(adopt) * 100, 0)} adoption</span>}
                      </th>
                      {METRICS.map(([m]) => {
                        const r = cell(s, m);
                        return (
                          <td key={m} className="num px-2 py-1.5 text-right text-ink-2">
                            {r ? fmtNum(r.mean, m === "mean_tt_min" ? 2 : 0) : "—"}
                            {r?.ci95 && (
                              <span className="block text-[11px] text-ink-3">
                                {fmtNum(r.ci95[0], m === "mean_tt_min" ? 2 : 0)}–{fmtNum(r.ci95[1], m === "mean_tt_min" ? 2 : 0)}
                              </span>
                            )}
                          </td>
                        );
                      })}
                      <td className="num py-1.5 pl-2 text-right text-ink-3">{cell(s, "tstt_veh_h")?.n_seeds ?? "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          <Disclosure summary="What these numbers can and cannot show">
            Each row is a mean over a small number of seeds (shown), with a 95 % interval. Overlapping intervals mean the difference is not established. In the Phase 2B runs
            (scenarios S02, S06 and S07), coordinated routing without forecasts was not significantly better than Fastest now, and Shortest distance was worse than
            today&apos;s behaviour.
            All runs use the synthetic V2.1 network.
          </Disclosure>
        </>
      )}
    </Panel>
  );
}
