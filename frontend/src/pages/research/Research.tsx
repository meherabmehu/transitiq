/**
 * Page 8 — Analytics & Research.
 * The evidence behind TransitIQ, read straight from the stored results: strategy comparison,
 * adoption, value of prediction, scenario coverage, demand and network performance,
 * scalability, and the limits that apply to all of it. Negative results stay on the page.
 */

import { useQuery } from "@tanstack/react-query";
import { CircleAlert, Download, ExternalLink, TriangleAlert } from "lucide-react";
import { useMemo, useRef, useState, type MouseEvent, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { API_BASE, api } from "@/api/client";
import { useNetwork, useScenarios } from "@/api/queries";
import { useRoadIndex } from "@/map/styles";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Disclosure, ErrorState, Loading, Notice, Panel, ProvenanceTag, Segmented, cx } from "@/components/ui";
import { STRATEGY_INFO, fmtNum, fmtPct, fmtSigned, roadName } from "@/lib/format";

/* ------------------------------------------------------------------ data */

interface Cell {
  scenario_id: string;
  strategy: string;
  mean: number;
  sd: number;
  n_seeds: number;
  ci95: [number, number];
}
interface CsvArtifact {
  source: string;
  columns: string[];
  n_rows: number;
  rows: Record<string, string | number | null>[];
}
interface LoadLevel {
  concurrency: number;
  requests: number;
  throughput_rps: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number | null;
  unexpected_status_rate: number;
  timeouts: number;
  illegal_routes: number;
}
interface LoadTest {
  workers: number;
  note: string;
  hardware: { cpu_count: number; platform: string };
  results: LoadLevel[];
  websocket_phase?: { clients: number; connect_errors: number; delivery_delay: { p50_ms: number; p95_ms: number } };
}
interface DemandProfile {
  profiles: Record<string, { hour: number; mean_trips_per_day: number }[]>;
}
interface Bottleneck {
  road_id: string;
  bottleneck_score: number;
  mean_utilization: number;
  p95_utilization: number;
  mean_delay_sec: number;
  standstill_share: number;
}

const stale = { staleTime: Infinity } as const;
const useCompare = (metric: string) =>
  useQuery({
    queryKey: ["evaluation", "compare", metric],
    queryFn: ({ signal }) => api<{ cells: Cell[]; source: string }>("/evaluation/compare", { params: { metric }, signal }),
    ...stale,
  });
const useArtifact = <T,>(folder: string, name: string) =>
  useQuery({ queryKey: ["artifact", folder, name], queryFn: ({ signal }) => api<T>(`/evaluation/artifacts/${folder}/${name}`, { signal }), ...stale });

/* Categorical slots (validated default order): blue, orange, aqua. Three series at most. */
const SERIES = { B: "#257de0", C: "#f47230", F: "#00b894" } as const;

const SECTIONS = [
  ["questions", "The five questions"],
  ["strategies", "Strategy comparison"],
  ["adoption", "Adoption"],
  ["prediction", "Value of prediction"],
  ["coverage", "Scenario coverage"],
  ["demand", "Demand and bottlenecks"],
  ["scale", "Scalability"],
  ["limits", "Limits of this evidence"],
  ["downloads", "Downloads"],
] as const;

/* ------------------------------------------------------------------ page */

export default function Research() {
  const scrollRef = useRef<HTMLDivElement>(null);
  // Scroll only this page's content area. A plain #anchor jump also scrolls the outer
  // layout when the target is near the end (e.g. Downloads), leaving an empty band below.
  const goToSection = (e: MouseEvent<HTMLAnchorElement>, id: string) => {
    const box = scrollRef.current;
    const target = document.getElementById(id);
    if (!box || !target) return;
    e.preventDefault();
    const top = target.getBoundingClientRect().top - box.getBoundingClientRect().top + box.scrollTop - 16;
    box.scrollTo({ top, behavior: "smooth" });
    target.focus({ preventScroll: true });
  };
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Analytics & Research"
        lead="What the simulations show, how sure we are, and where the evidence stops. Every number on this page is read from a stored result file."
        tags={
          <>
            <ProvenanceTag kind="simulation" />
            <ProvenanceTag kind="synthetic" />
            <ProvenanceTag kind="recorded" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                <strong>TSTT</strong> (total system travel time) is the time all vehicles together spend in the network, in vehicle-hours (veh·h). Lower is better.
              </p>
              <p>
                Strategy results come from repeated simulations with different random seeds. The thin whisker on each bar is the 95 % confidence interval of the mean;
                with only 3–5 seeds per cell these intervals are wide, and overlapping intervals mean the difference is not established.
              </p>
              <p>
                All traffic is a calibrated synthetic model of 517 Dhaka road segments run in an aggregate fluid queue model. Results show how strategies compare under
                those assumptions; they are not measurements of Dhaka traffic.
              </p>
            </>
          ),
        }}
      />
      <div ref={scrollRef} className="scroll-thin relative min-h-0 flex-1 overflow-y-auto">
        <div className="mx-auto grid max-w-[1180px] gap-6 px-4 py-5 lg:grid-cols-[180px_1fr] lg:px-6">
          <nav aria-label="Sections" className="hidden lg:block">
            <ol className="sticky top-4 grid gap-0.5 border-l border-line text-[12.5px]">
              {SECTIONS.map(([id, label], i) => (
                <li key={id}>
                  <a href={`#${id}`} onClick={(e) => goToSection(e, id)} className="-ml-px block border-l border-transparent py-1 pl-3 text-ink-3 hover:border-accent hover:text-ink">
                    <span className="num mr-1.5 text-ink-3">{String(i + 1).padStart(2, "0")}</span>
                    {label}
                  </a>
                </li>
              ))}
            </ol>
          </nav>
          <div className="grid min-w-0 gap-8">
            <Questions />
            <Strategies />
            <Adoption />
            <Prediction />
            <Coverage />
            <DemandAndBottlenecks />
            <Scalability />
            <Limits />
            <Downloads />
          </div>
        </div>
      </div>
    </div>
  );
}

function Section({ id, n, title, lead, children, tag }: { id: string; n: number; title: string; lead?: ReactNode; children: ReactNode; tag?: ReactNode }) {
  return (
    <section id={id} aria-labelledby={`${id}-h`} tabIndex={-1} className="scroll-mt-4 outline-none">
      <div className="mb-2 flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-line pb-2">
        <span className="num text-[12px] text-ink-3">{String(n).padStart(2, "0")}</span>
        <h2 id={`${id}-h`} className="text-[17px] font-semibold text-ink">
          {title}
        </h2>
        {tag}
      </div>
      {lead && <p className="mb-3 max-w-[72ch] text-[13.5px] text-ink-2">{lead}</p>}
      {children}
    </section>
  );
}

function Source({ path }: { path: string | undefined }) {
  if (!path) return null;
  return (
    <div className="mt-2 text-[11.5px] text-ink-3">
      Source: <code>{path}</code>
    </div>
  );
}

/* ------------------------------------------------------------------ 1. questions */

const QUESTIONS: { q: string; status: "yes" | "partial" | "flat"; answer: string }[] = [
  {
    q: "Can individually shortest routes worsen network performance?",
    status: "yes",
    answer:
      "Yes, in simulation. On the morning-peak scenario, shortest-distance routing raised total travel time against today's routing by 5.9 % with half of drivers following it and by 15 % with all of them — 21 % worse than fastest-time routing at full adoption. Fastest-time routing with half of drivers improved it by 4.3 %.",
  },
  {
    q: "How does the system respond to unusual traffic patterns?",
    status: "partial",
    answer:
      "Accidents, closures, 1.1–1.2× demand, stale information and forecast errors are quantified with several seeds. Rain, waterlogging, surges, the evening peak, weekends and multiple incidents have one-seed comparisons only: TransitIQ beat today's routing in all 10, and was slightly worse (+3 veh·h) than fastest-now routing on one, the evening rush hour.",
  },
  {
    q: "What happens when many drivers choose the same alternative?",
    status: "yes",
    answer:
      "Gains flatten above 75 % adoption. Diverting a fixed share around an incident made total delay worse in 48 of 70 simulated cases, increasingly so as the share grew — which is why TransitIQ assesses before diverting.",
  },
  {
    q: "Can multi-objective optimisation improve distribution while staying fair?",
    status: "flat",
    answer:
      "The trade-off is flat: the congestion-cost weight and the fairness cap move total travel time by at most 3.6 veh·h. The predicted detour cap holds; about 1.8 % of drivers still see a larger realised detour. The data contain no equity attributes, so fairness covers detour length only.",
  },
  {
    q: "How do prediction errors affect routing quality?",
    status: "yes",
    answer:
      "Accurate forecasts save about 55 veh·h; with large errors (σ = 0.3) predictive routing becomes worse than not predicting (−39 veh·h). Jittery forecasts cost 3.3 % travel time; a conservative fallback recovers it.",
  },
];

function Questions() {
  return (
    <Section id="questions" n={1} title="The five research questions" lead="Short answers first. The sections below show the numbers behind them.">
      <ol className="grid gap-2">
        {QUESTIONS.map((x, i) => (
          <li key={i} className="grid grid-cols-[32px_1fr] gap-3 rounded-[var(--radius-md)] border border-line bg-surface px-4 py-3">
            <span className="num pt-0.5 text-[13px] font-semibold text-accent">Q{i + 1}</span>
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-[14px] font-medium text-ink">{x.q}</span>
                <Badge tone={x.status === "yes" ? "accent" : x.status === "partial" ? "caution" : "neutral"}>
                  {x.status === "yes" ? "Answered in simulation" : x.status === "partial" ? "Partly answered" : "Flat trade-off"}
                </Badge>
              </div>
              <p className="mt-1 text-[13px] text-ink-2">{x.answer}</p>
            </div>
          </li>
        ))}
      </ol>
      <div className="mt-2 text-[11.5px] text-ink-3">
        Full write-up: <code>docs/research/research_questions_q1_q5.md</code>
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ 2. strategies */

const STRAT_ORDER = ["baseline", "A", "B", "C", "D", "E", "F"];
const METRICS = [
  { value: "tstt_veh_h", label: "Total travel time", unit: "veh·h" },
  { value: "mean_tt_min", label: "Average trip", unit: "min" },
  { value: "p95_tt_min", label: "Slowest 5 % of trips", unit: "min" },
] as const;

function stratKey(s: string) {
  return s.split("@")[0];
}

function Strategies() {
  const [metric, setMetric] = useState<(typeof METRICS)[number]["value"]>("tstt_veh_h");
  const [scenario, setScenario] = useState("S02");
  const cmp = useCompare(metric);
  const scenarios = useScenarios();
  const m = METRICS.find((x) => x.value === metric)!;

  const rows = useMemo(() => {
    const cells = (cmp.data?.cells ?? []).filter(
      (c) => c.scenario_id === scenario && (c.strategy === "baseline@adoption=0" || /^[A-F]@adoption=1\.0$/.test(c.strategy)),
    );
    return STRAT_ORDER.map((k) => cells.find((c) => stratKey(c.strategy) === k)).filter((c): c is Cell => Boolean(c));
  }, [cmp.data, scenario]);

  const base = rows.find((r) => stratKey(r.strategy) === "baseline");
  const max = Math.max(...rows.map((r) => r.ci95[1]), 1);
  const min = Math.min(...rows.map((r) => r.ci95[0]), max);
  const lo = Math.max(0, min - (max - min) * 0.6);
  const x = (v: number) => ((v - lo) / (max - lo)) * 100;
  const title = (id: string) => scenarios.data?.find((s) => s.scenario_id === id)?.title ?? id;

  return (
    <Section
      id="strategies"
      n={2}
      title="Strategy comparison"
      tag={<ProvenanceTag kind="simulation" />}
      lead="Every routing strategy run on the same scenarios with the same seeds, with all drivers following it. Shorter bars are better."
    >
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Segmented label="Metric" size="sm" value={metric} onChange={setMetric} options={METRICS.map((x) => ({ value: x.value, label: x.label }))} />
        <Segmented
          label="Scenario"
          size="sm"
          value={scenario}
          onChange={setScenario}
          options={["S02", "S06", "S07"].map((s) => ({ value: s, label: title(s), title: s }))}
        />
      </div>
      <Panel>
        {cmp.isPending ? (
          <Loading label="Loading strategy results" />
        ) : cmp.error ? (
          <ErrorState error={cmp.error} onRetry={() => cmp.refetch()} />
        ) : (
          <div className="px-4 py-3">
            <table className="w-full text-[12.5px]">
              <caption className="sr-only">
                {m.label} by strategy, scenario {scenario}, mean with 95 % confidence interval
              </caption>
              <thead className="sr-only">
                <tr>
                  <th scope="col">Strategy</th>
                  <th scope="col">Mean and interval</th>
                  <th scope="col">Change against today</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const k = stratKey(r.strategy);
                  const info = k === "baseline" ? { name: "Today's routing", plain: "Current driver behaviour (no TransitIQ)" } : STRATEGY_INFO[k];
                  const d = base && k !== "baseline" ? (r.mean - base.mean) / base.mean : null;
                  return (
                    <tr key={r.strategy} className="group" title={`${info?.name}: ${fmtNum(r.mean, 1)} ${m.unit} (95 % CI ${fmtNum(r.ci95[0], 1)}–${fmtNum(r.ci95[1], 1)}, ${r.n_seeds} seeds)`}>
                      <th scope="row" className="w-[34%] py-1.5 pr-3 text-left font-normal">
                        <div className={cx("truncate text-ink", k === "F" && "font-semibold")}>
                          {k !== "baseline" && <span className="num mr-1.5 text-ink-3">{k}</span>}
                          {info?.name ?? k}
                        </div>
                      </th>
                      <td className="py-1.5">
                        <div className="relative h-5">
                          <div
                            className={cx("absolute top-1 bottom-1 left-0 rounded-r-[4px] group-hover:opacity-90", k === "F" ? "bg-accent" : k === "baseline" ? "bg-ink-3" : "bg-line-strong")}
                            style={{ width: `${x(r.mean)}%` }}
                          />
                          <div className="absolute top-1/2 h-px bg-ink" style={{ left: `${x(r.ci95[0])}%`, width: `${Math.max(0.3, x(r.ci95[1]) - x(r.ci95[0]))}%` }} />
                          <div className="absolute top-[5px] bottom-[5px] w-px bg-ink" style={{ left: `${x(r.ci95[0])}%` }} />
                          <div className="absolute top-[5px] bottom-[5px] w-px bg-ink" style={{ left: `${x(r.ci95[1])}%` }} />
                        </div>
                      </td>
                      <td className="num w-[92px] py-1.5 pl-3 text-right text-ink">{fmtNum(r.mean, metric === "tstt_veh_h" ? 0 : 1)}</td>
                      <td className="num w-[72px] py-1.5 pl-2 text-right text-ink-2">{d == null ? "—" : fmtPct(d * 100, 1, true)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="mt-2 text-[11.5px] text-ink-3">
              {m.unit}; bar axis starts at {fmtNum(lo, 0)}, not zero, so differences are visible. Whiskers: 95 % confidence interval ({rows[0]?.n_seeds ?? "—"}–
              {Math.max(...rows.map((r) => r.n_seeds), 0)} seeds). Right column: change against today&apos;s routing.
            </div>
            <Disclosure className="mt-3" summary="What the letters mean">
              <ul className="grid gap-1 text-[12.5px] text-ink-2">
                {"ABCDEF".split("").map((k) => (
                  <li key={k}>
                    <span className="num mr-1.5 font-semibold text-ink">{k}</span>
                    <strong className="font-medium text-ink">{STRATEGY_INFO[k]?.name}</strong> — {STRATEGY_INFO[k]?.plain}
                  </li>
                ))}
              </ul>
            </Disclosure>
          </div>
        )}
      </Panel>
      <Notice className="mt-3" tone="caution" icon={<TriangleAlert className="size-4" />}>
        Coordinating routes without forecasts (D against B) is not a significant improvement, and the differences between B, C, E and F at full adoption are inside each
        other&apos;s confidence intervals. The clear result is that shortest-distance routing (A) is worse than all time-based strategies.
      </Notice>
      <Source path={cmp.data?.source} />
    </Section>
  );
}

/* ------------------------------------------------------------------ 3. adoption */

function Adoption() {
  const cmp = useCompare("tstt_veh_h");
  const data = useMemo(() => {
    const cells = (cmp.data?.cells ?? []).filter((c) => c.scenario_id === "S02");
    const base = cells.find((c) => c.strategy === "baseline@adoption=0");
    return [0.25, 0.5, 0.75, 1].map((a) => {
      const row: Record<string, number | null> = { adoption: a * 100 };
      for (const k of ["B", "C", "F"] as const) {
        const c = cells.find((x) => x.strategy === `${k}@adoption=${a === 1 ? "1.0" : a}`);
        row[k] = c && base ? c.mean - base.mean : null;
      }
      return row;
    });
  }, [cmp.data]);

  return (
    <Section
      id="adoption"
      n={3}
      title="How many drivers need to follow it?"
      tag={<ProvenanceTag kind="simulation" />}
      lead="Change in total travel time against today's routing as more drivers follow each strategy (morning peak, S02). Below zero is better. Most of the gain arrives by half adoption; beyond 75 % it flattens. C (dashed) and F lie almost on top of each other."
    >
      <Panel>
        {cmp.isPending ? (
          <Loading label="Loading adoption results" />
        ) : cmp.error ? (
          <ErrorState error={cmp.error} onRetry={() => cmp.refetch()} />
        ) : (
          <div className="px-2 pt-3 pb-2">
            <div className="flex flex-wrap gap-4 px-3 pb-1 text-[12px] text-ink-2" aria-hidden>
              {(Object.keys(SERIES) as (keyof typeof SERIES)[]).map((k) => (
                <span key={k} className="flex items-center gap-1.5">
                  <span className="inline-block h-[2px] w-4" style={{ background: SERIES[k] }} />
                  {k} · {STRATEGY_INFO[k]?.name}
                </span>
              ))}
            </div>
            <div className="h-[240px]" role="img" aria-label="Line chart: change in total travel time by adoption share for strategies B, C and F. Values are in the table below.">
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={data} margin={{ top: 10, right: 24, bottom: 4, left: 4 }}>
                  <CartesianGrid stroke="#e4e2dc" vertical={false} />
                  <XAxis dataKey="adoption" tickFormatter={(v) => `${v} %`} tick={{ fontSize: 12, fill: "#5d666d" }} stroke="#cfccc4" />
                  <YAxis tick={{ fontSize: 12, fill: "#5d666d" }} stroke="#cfccc4" width={52} tickFormatter={(v) => fmtNum(Number(v), 0)} />
                  <ReferenceLine y={0} stroke="#8a9299" />
                  <Tooltip formatter={(v, name) => [`${fmtSigned(Number(v), 0)} veh·h`, `${name} · ${STRATEGY_INFO[String(name)]?.name ?? ""}`]} labelFormatter={(l) => `${l} % of drivers follow`} />
                  {(Object.keys(SERIES) as (keyof typeof SERIES)[]).map((k) => (
                    <Line key={k} dataKey={k} stroke={SERIES[k]} strokeWidth={2} strokeDasharray={k === "C" ? "6 4" : undefined} dot={{ r: 4, strokeWidth: 2, stroke: "#fff", fill: SERIES[k] }} isAnimationActive={false} />
                  ))}
                </LineChart>
              </ResponsiveContainer>
            </div>
            <Disclosure className="mx-3 mt-1 mb-1" summary="Table view">
              <table className="w-full text-[12.5px]">
                <thead>
                  <tr className="text-left text-ink-3">
                    <th scope="col" className="py-1 font-medium">Drivers following</th>
                    {Object.keys(SERIES).map((k) => (
                      <th key={k} scope="col" className="py-1 text-right font-medium">
                        {k}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="num">
                  {data.map((r) => (
                    <tr key={r.adoption}>
                      <th scope="row" className="py-0.5 text-left font-normal">
                        {r.adoption} %
                      </th>
                      {Object.keys(SERIES).map((k) => (
                        <td key={k} className="py-0.5 text-right">
                          {fmtSigned(r[k], 0)}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </Disclosure>
          </div>
        )}
      </Panel>
      <Source path={cmp.data?.source} />
    </Section>
  );
}

/* ------------------------------------------------------------------ 4. prediction */

function Prediction() {
  const q5 = useArtifact<CsvArtifact>("experiments", "q5_prediction_error.csv");
  const [scenario, setScenario] = useState("S02");
  const rows = (q5.data?.rows ?? []).filter((r) => r.scenario_id === scenario && r.strategy === "C");
  const max = Math.max(...rows.map((r) => Math.abs(Number(r.value_of_prediction_veh_h))), 1);

  return (
    <Section
      id="prediction"
      n={4}
      title="Value of prediction, and what errors cost"
      tag={<ProvenanceTag kind="simulation" />}
      lead={
        <>
          How much total travel time predictive routing (C) saves compared with routing on current speeds only (B), as forecast error grows. σ is the size of the
          random forecast error (0.3 ≈ 30 %). The served model&apos;s own accuracy is on the <Link to="/forecast" className="text-accent underline">Traffic Forecast</Link> page.
        </>
      }
    >
      <div className="mb-3">
        <Segmented label="Scenario" size="sm" value={scenario} onChange={setScenario} options={["S02", "S06", "S07"].map((s) => ({ value: s, label: s }))} />
      </div>
      <Panel>
        {q5.isPending ? (
          <Loading label="Loading prediction results" />
        ) : q5.error ? (
          <ErrorState error={q5.error} onRetry={() => q5.refetch()} />
        ) : rows.length === 0 ? (
          <div className="px-4 py-4 text-[13px] text-ink-3">No prediction-error runs were stored for this scenario.</div>
        ) : (
          <div className="grid gap-1.5 px-4 py-3" role="table" aria-label="Value of prediction by forecast error">
            {rows.map((r) => {
              const v = Number(r.value_of_prediction_veh_h);
              return (
                <div key={String(r.sigma)} role="row" className="grid grid-cols-[72px_1fr_1fr_80px] items-center gap-0 text-[12.5px]" title={`95 % CI ${r.vop_ci95}, ${r.n_seeds} seeds`}>
                  <span role="rowheader" className="num text-ink-2">
                    σ = {String(r.sigma)}
                  </span>
                  <div className="flex h-4 justify-end border-r border-ink-3" role="cell">
                    {v < 0 && <div className="h-full rounded-l-[4px] bg-bad" style={{ width: `${(Math.abs(v) / max) * 100}%` }} />}
                  </div>
                  <div className="flex h-4" role="cell">
                    {v >= 0 && <div className="h-full rounded-r-[4px] bg-accent" style={{ width: `${(v / max) * 100}%` }} />}
                  </div>
                  <span role="cell" className={cx("num text-right", v < 0 ? "font-semibold text-bad" : "text-ink")}>
                    {fmtSigned(v, 1)}
                  </span>
                </div>
              );
            })}
            <div className="grid grid-cols-[72px_1fr_1fr_80px] text-[11.5px] text-ink-3">
              <span />
              <span className="pr-2 text-right">prediction hurts</span>
              <span className="pl-2">prediction helps</span>
              <span className="text-right">veh·h saved</span>
            </div>
          </div>
        )}
      </Panel>
      <Notice className="mt-3" tone="caution" icon={<TriangleAlert className="size-4" />}>
        With large forecast errors (σ = 0.3) predictive routing does worse than not predicting. These runs use an online same-slot predictor with injected error, not the
        served machine-learning model, and 3 seeds per cell.
      </Notice>
      <Source path={q5.data?.source} />
    </Section>
  );
}

/* ------------------------------------------------------------------ 5. coverage */

function Coverage() {
  const cov = useArtifact<CsvArtifact>("hardening", "scenario_coverage.csv");
  const scenarios = useScenarios();
  const title = (id: string) => scenarios.data?.find((s) => s.scenario_id === id)?.title ?? id;
  const ids = [...new Set((cov.data?.rows ?? []).map((r) => String(r.scenario_id)))];
  const get = (id: string, pair: string) => cov.data?.rows.find((r) => r.scenario_id === id && r.pair === pair);

  return (
    <Section
      id="coverage"
      n={5}
      title="Unusual conditions"
      tag={<ProvenanceTag kind="simulation" />}
      lead="Paired digital-twin runs on scenarios beyond the main study: TransitIQ (F) against today's routing, and against fastest-now routing (B). Negative means TransitIQ saved time. One seed each, half of drivers following."
    >
      <Panel>
        {cov.isPending ? (
          <Loading label="Loading scenario coverage" />
        ) : cov.error ? (
          <ErrorState error={cov.error} onRetry={() => cov.refetch()} />
        ) : (
          <div className="overflow-x-auto px-4 py-3">
            <table className="w-full min-w-[520px] text-[12.5px]">
              <caption className="sr-only">Change in total travel time with TransitIQ, by scenario</caption>
              <thead>
                <tr className="border-b border-line text-left text-ink-3">
                  <th scope="col" className="py-1.5 font-medium">Scenario</th>
                  <th scope="col" className="py-1.5 text-right font-medium">vs today&apos;s routing</th>
                  <th scope="col" className="py-1.5 text-right font-medium">vs fastest now (B)</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {ids.map((id) => {
                  const a = get(id, "canonical_vs_F");
                  const b = get(id, "B_vs_F");
                  const cell = (r: typeof a) => {
                    if (!r || r.state !== "completed") return <span className="text-ink-3">{r ? String(r.state) : "—"}</span>;
                    const d = Number(r.delta_TSTT_veh_h);
                    return (
                      <span className={cx("num", d > 0 ? "font-semibold text-bad" : "text-ink")}>
                        {fmtSigned(d, 0)} <span className="text-ink-3">({fmtPct(Number(r.relative_delta_TSTT) * 100, 1, true)})</span>
                      </span>
                    );
                  };
                  return (
                    <tr key={id}>
                      <th scope="row" className="py-1.5 text-left font-normal">
                        <span className="num mr-2 text-ink-3">{id}</span>
                        <span className="text-ink">{title(id)}</span>
                      </th>
                      <td className="py-1.5 text-right">{cell(a)}</td>
                      <td className="py-1.5 text-right">{cell(b)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="mt-2 text-[11.5px] text-ink-3">veh·h, evaluation window 08:00–11:00. Red: TransitIQ was worse.</div>
          </div>
        )}
      </Panel>
      <Source path={cov.data?.source} />
    </Section>
  );
}

/* ------------------------------------------------------------------ 6. demand */

function DemandAndBottlenecks() {
  const profile = useQuery({ queryKey: ["demand", "profile"], queryFn: ({ signal }) => api<DemandProfile>("/demand/profile", { signal }), ...stale });
  const bn = useQuery({
    queryKey: ["analytics", "bottlenecks", 8],
    queryFn: ({ signal }) => api<{ bottlenecks: Bottleneck[] }>("/analytics/bottlenecks", { params: { limit: 8 }, signal }),
    ...stale,
  });
  const roads = useRoadIndex(useNetwork().data);
  const days = Object.keys(profile.data?.profiles ?? {});
  const data = useMemo(() => {
    const p = profile.data?.profiles ?? {};
    return Array.from({ length: 24 }, (_, h) => {
      const row: Record<string, number> = { hour: h };
      for (const d of Object.keys(p)) row[d] = p[d].find((x) => x.hour === h)?.mean_trips_per_day ?? 0;
      return row;
    });
  }, [profile.data]);
  const dayColor = (i: number) => [SERIES.B, SERIES.C, SERIES.F][i] ?? "#7c8791";

  return (
    <Section
      id="demand"
      n={6}
      title="Demand and bottlenecks"
      tag={<ProvenanceTag kind="synthetic" />}
      lead="Trips started per hour in the synthetic demand model, and the roads that carry most of the delay. The demand model has a weak daytime peak compared with real Dhaka traffic."
    >
      <div className="grid gap-3 xl:grid-cols-2">
        <Panel>
          <div className="px-4 pt-3 text-[13px] font-medium text-ink">Trips started per hour</div>
          {profile.isPending ? (
            <Loading label="Loading demand" />
          ) : profile.error ? (
            <ErrorState error={profile.error} onRetry={() => profile.refetch()} compact />
          ) : (
            <div className="px-2 pb-2">
              <div className="flex flex-wrap gap-4 px-3 pt-1 text-[12px] text-ink-2" aria-hidden>
                {days.slice(0, 3).map((d, i) => (
                  <span key={d} className="flex items-center gap-1.5">
                    <span className="inline-block h-[2px] w-4" style={{ background: dayColor(i) }} />
                    {d}
                  </span>
                ))}
              </div>
              <div className="h-[200px]" role="img" aria-label="Trips started per hour by day type">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={data} margin={{ top: 8, right: 16, bottom: 0, left: 0 }}>
                    <CartesianGrid stroke="#e4e2dc" vertical={false} />
                    <XAxis dataKey="hour" tickFormatter={(h) => `${h}:00`} interval={3} tick={{ fontSize: 11, fill: "#5d666d" }} stroke="#cfccc4" />
                    <YAxis tick={{ fontSize: 11, fill: "#5d666d" }} stroke="#cfccc4" width={44} tickFormatter={(v) => fmtNum(Number(v), 0)} />
                    <Tooltip formatter={(v, n) => [`${fmtNum(Number(v), 0)} trips`, String(n)]} labelFormatter={(h) => `${h}:00–${Number(h) + 1}:00`} />
                    {days.slice(0, 3).map((d, i) => (
                      <Line key={d} dataKey={d} stroke={dayColor(i)} strokeWidth={2} dot={false} isAnimationActive={false} />
                    ))}
                  </LineChart>
                </ResponsiveContainer>
              </div>
            </div>
          )}
        </Panel>
        <Panel>
          <div className="px-4 pt-3 text-[13px] font-medium text-ink">Persistent bottlenecks</div>
          <div className="px-4 text-[12px] text-ink-3">Training days 1–21 only, so the forecast model can use them without leaking test data.</div>
          {bn.isPending ? (
            <Loading label="Loading bottlenecks" />
          ) : bn.error ? (
            <ErrorState error={bn.error} onRetry={() => bn.refetch()} compact />
          ) : (
            <table className="mx-4 my-2 w-[calc(100%-2rem)] text-[12.5px]">
              <thead>
                <tr className="text-left text-ink-3">
                  <th scope="col" className="py-1 font-medium">Road</th>
                  <th scope="col" className="py-1 text-right font-medium">Busiest 5 % load</th>
                  <th scope="col" className="py-1 text-right font-medium">Mean delay</th>
                  <th scope="col" className="py-1 text-right font-medium">Standstill</th>
                </tr>
              </thead>
              <tbody className="num divide-y divide-line">
                {bn.data!.bottlenecks.map((b) => (
                  <tr key={b.road_id}>
                    <th scope="row" className="max-w-[160px] truncate py-1 text-left font-normal text-ink" title={b.road_id}>
                      {roads.get(b.road_id) ? roadName(roads.get(b.road_id)!.properties) : b.road_id}
                    </th>
                    <td className="py-1 text-right">{fmtPct(b.p95_utilization * 100, 0)}</td>
                    <td className="py-1 text-right">{fmtNum(b.mean_delay_sec, 0)} s</td>
                    <td className="py-1 text-right">{fmtPct(b.standstill_share * 100, 0)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </Panel>
      </div>
      <div className="mt-2 text-[11.5px] text-ink-3">
        Load = observed flow ÷ effective capacity. The simulated flow is about 15 % of the DhaTraX reference counts (11–18 % per site).
      </div>
    </Section>
  );
}

/* ------------------------------------------------------------------ 7. scalability */

function Scalability() {
  const lt = useArtifact<LoadTest>("engineering", "load_test.json");
  const r = lt.data?.results ?? [];
  const peak = r.reduce<LoadLevel | null>((a, b) => (!a || b.throughput_rps > a.throughput_rps ? b : a), null);
  const maxP95 = Math.max(...r.map((x) => x.p95_ms), 1);

  return (
    <Section
      id="scale"
      n={7}
      title="Scalability"
      tag={<ProvenanceTag kind="recorded" />}
      lead="Measured with a mixed request load (routes, traffic, forecasts, alerts) against one server process on a shared developer laptop."
    >
      <Panel>
        {lt.isPending ? (
          <Loading label="Loading load-test results" />
        ) : lt.error ? (
          <ErrorState error={lt.error} onRetry={() => lt.refetch()} />
        ) : (
          <div className="px-4 py-3">
            <table className="w-full text-[12.5px]">
              <caption className="sr-only">Load test results by number of simultaneous clients</caption>
              <thead>
                <tr className="border-b border-line text-left text-ink-3">
                  <th scope="col" className="py-1.5 font-medium">Simultaneous clients</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Requests / s</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Typical wait</th>
                  <th scope="col" className="py-1.5 pl-4 font-medium">Slowest 5 % wait</th>
                  <th scope="col" className="py-1.5 text-right font-medium">Errors</th>
                </tr>
              </thead>
              <tbody className="num divide-y divide-line">
                {r.map((x) => {
                  const degraded = peak && x.concurrency > peak.concurrency;
                  return (
                    <tr key={x.concurrency} className={cx(degraded && "bg-bad/5")}>
                      <th scope="row" className="py-1.5 text-left font-normal">
                        {x.concurrency}
                      </th>
                      <td className={cx("py-1.5 text-right", degraded && "font-semibold text-bad")}>{fmtNum(x.throughput_rps, 1)}</td>
                      <td className="py-1.5 text-right">{fmtNum(x.p50_ms / 1000, 2)} s</td>
                      <td className="py-1.5 pl-4">
                        <div className="flex items-center gap-2">
                          <div className="h-2 flex-1 rounded-sm bg-sunken">
                            <div className={cx("h-full rounded-r-[4px]", x.p95_ms > 5000 ? "bg-bad" : "bg-ink-3")} style={{ width: `${(x.p95_ms / maxP95) * 100}%` }} />
                          </div>
                          <span className="w-12 text-right">{fmtNum(x.p95_ms / 1000, 1)} s</span>
                        </div>
                      </td>
                      <td className="py-1.5 text-right">{fmtPct(x.unexpected_status_rate * 100, 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            {lt.data?.websocket_phase && (
              <p className="mt-3 text-[12.5px] text-ink-2">
                Live updates: {lt.data.websocket_phase.clients} connected clients, {lt.data.websocket_phase.connect_errors} connection errors, typical delivery delay{" "}
                {fmtNum(lt.data.websocket_phase.delivery_delay.p50_ms, 0)} ms (slowest 5 %: {fmtNum(lt.data.websocket_phase.delivery_delay.p95_ms, 0)} ms).
              </p>
            )}
            <div className="mt-2 text-[11.5px] text-ink-3">
              {lt.data?.workers} server process · {lt.data?.hardware.cpu_count} CPU threads · {lt.data?.note}
            </div>
          </div>
        )}
      </Panel>
      {peak && (
        <Notice className="mt-3" tone="bad" icon={<TriangleAlert className="size-4" />} title="Throughput falls under heavy load">
          Throughput peaks at about {fmtNum(peak.throughput_rps, 0)} requests per second with {peak.concurrency} clients, then drops: with 100 clients it halves and the
          slowest 5 % of requests wait over 16 seconds. Running several server processes was not tested. An earlier run crashed before its cause was captured, and
          repeated runs at one client differed by about 7×, so treat these figures as indicative.
        </Notice>
      )}
      <Source path="backend/docs/results/load_test.json" />
    </Section>
  );
}

/* ------------------------------------------------------------------ 8. limits */

const LIMITS: [string, string][] = [
  ["Synthetic traffic", "All traffic is a calibrated synthetic model of 517 Dhaka road segments. Road geometry and facilities are real OpenStreetMap data; speeds and flows are not measurements."],
  ["Low flow volume", "Simulated flow is about 15 % of the DhaTraX reference counts (11–18 % per site), with a weak daytime peak."],
  ["Demand range", "The model is stable at 0.5–0.55 of capacity, degrades at 0.6 and gridlocks at 0.7 or more."],
  ["Travel-time bias", "Estimated arrival times were biased by +14 % / −6 % under the earlier formula."],
  ["Assumed signals", "Signal timings are assumed, not surveyed."],
  ["No independent holdout", "There is no independent real-world holdout; validation uses held-out synthetic days."],
  ["Routing restrictions", "Six generator routes in the dataset are illegal under the turn restrictions; the router never produces them."],
  ["Emergency reachability", "1,463 emergency origins are reachable, 151 only with a detour, 386 not at all on the simulated network."],
  ["Aliasing (Issue 13)", "Time-aliasing in the replay was mitigated, not solved."],
  ["Aggregate model", "The simulator is an aggregate fluid queue model: it does not model individual vehicles, lanes or driver behaviour."],
  ["Few seeds", "Most strategy cells have 3–5 seeds; the diversion and scenario-coverage studies have one. Volume-delay sensitivity and mixed-data ML retraining were not run."],
];

function Limits() {
  return (
    <Section id="limits" n={8} title="Limits of this evidence" lead="These apply to every result in TransitIQ. They are the reason results are labelled simulation or synthetic throughout the app.">
      <dl className="grid gap-px overflow-hidden rounded-[var(--radius-md)] border border-line bg-line sm:grid-cols-2">
        {LIMITS.map(([t, d]) => (
          <div key={t} className="bg-surface px-4 py-3">
            <dt className="flex items-center gap-1.5 text-[13px] font-medium text-ink">
              <CircleAlert className="size-3.5 text-caution" aria-hidden />
              {t}
            </dt>
            <dd className="mt-0.5 text-[12.5px] text-ink-2">{d}</dd>
          </div>
        ))}
      </dl>
    </Section>
  );
}

/* ------------------------------------------------------------------ 9. downloads */

const EXPORTS: [string, string][] = [
  ["evaluation_summary", "Strategy results: every scenario × strategy × metric with mean, SD and 95 % CI"],
  ["demand_profile", "Trips started per hour by day type"],
  ["demand_corridors", "Top 200 demand corridors (synthetic origin–destination pairs)"],
  ["demand_directional", "Inbound and outbound demand per zone"],
  ["bottlenecks", "Bottleneck score for every road (training period)"],
  ["utilization", "Demand against capacity for every road"],
  ["incident_impact", "Speed impact of the dataset's synthetic incidents"],
];

function Downloads() {
  return (
    <Section id="downloads" n={9} title="Downloads" lead="The tables behind this page as CSV, generated by the server from the same files.">
      <ul className="grid gap-px overflow-hidden rounded-[var(--radius-md)] border border-line bg-line">
        {EXPORTS.map(([name, desc]) => (
          <li key={name} className="flex items-center justify-between gap-3 bg-surface px-4 py-2.5">
            <div className="min-w-0">
              <div className="font-mono text-[12.5px] text-ink">{name}.csv</div>
              <div className="text-[12px] text-ink-3">{desc}</div>
            </div>
            <a
              href={`${API_BASE}/analytics/export/${name}.csv`}
              download
              className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-[var(--radius-md)] border border-line-strong px-2.5 text-[12.5px] font-medium text-ink hover:bg-sunken"
            >
              <Download className="size-3.5" aria-hidden />
              CSV
            </a>
          </li>
        ))}
      </ul>
      <p className="mt-2 flex items-center gap-1 text-[12px] text-ink-3">
        <ExternalLink className="size-3" aria-hidden />
        Full API reference at <a className="text-accent underline" href={`${API_BASE}/docs`}>{API_BASE}/docs</a> when the server runs with documentation enabled.
      </p>
    </Section>
  );
}
