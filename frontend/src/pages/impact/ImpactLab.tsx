/**
 * Page 6 — Network Impact Lab.
 * Diverting traffic away from an incident can help the road it leaves and hurt the roads it
 * joins. This page shows the 70 matched diversion pairs already simulated, lets a traffic
 * operator queue a new paired what-if on any road, and keeps the diversion study evidence
 * (fixed shares versus the adaptive assess-before-divert policy) next to it.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, CircleAlert, Clock3, MousePointerClick, Play, Scale, TriangleAlert } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { ApiError, api, describeError } from "@/api/client";
import { useNetwork } from "@/api/queries";
import { useAuth } from "@/app/session";
import { PageHeader } from "@/components/PageHeader";
import { RequireRole } from "@/components/RequireRole";
import { Badge, Button, Disclosure, ErrorState, Field, Indeterminate, KeyValue, Loading, Notice, Panel, PanelHeader, ProvenanceTag, Segmented, Stat, cx, inputClass } from "@/components/ui";
import { fmtNum, fmtSigned, fmtTime, plural, roadName } from "@/lib/format";
import { RoadMap, type MapMarker, type RoadMapHandle, type RoadStyle } from "@/map/RoadMap";
import { roadMidpoint, useRoadIndex } from "@/map/styles";
import { RoadSearch } from "../incidents/RoadSearch";

/* ------------------------------------------------------------------ data */

interface PairRow {
  pair_id: string;
  incident_context: string;
  source_road_id: string;
  diversion_pct: number;
  seed: number;
  start_interval: number;
  duration_intervals: number;
  capacity_multiplier: number;
  moved_trips: number;
  delta_TSTT_veh_h: number;
  delta_TSTT_measurement_veh_h: number;
  delta_TSTT_recovery_veh_h: number;
  reference_TSTT_veh_h: number;
  delta_mean_tt_min: number;
  source_delta_tt_s: number;
  alternative_delta_tt_s_mean: number | null;
  n_secondary_congestion_edges: number;
  recovery_minutes_1pct: number | null;
  recovery_minutes_5pct: number | null;
}

interface PairsResponse {
  source: string;
  n_pairs: number;
  seeds: number[];
  share_improving: number;
  by_context: { incident_context: string; count: number; mean: number; median: number; min: number; max: number }[];
  rows: PairRow[];
  limitations: string[];
}

interface ImpactResult extends Omit<PairRow, "pair_id" | "incident_context"> {
  n_od_moves: number;
  secondary_congestion_edges: string[];
  top_delta_tt_edges: { road_id: string; delta_tt_s: number }[];
  runtime_s: number;
}

interface ImpactJob {
  job_id: string;
  status: "queued" | "running" | "completed" | "failed";
  request: { source_road_id: string; diversion_pct: number; start_interval: number; duration_intervals: number; seed: number };
  submitted_at: number;
  started_at?: number | null;
  finished_at: number | null;
  result?: ImpactResult | null;
  error?: { code: string; message: string } | null;
  limitations?: string[];
}

interface CsvArtifact {
  source: string;
  columns: string[];
  rows: Record<string, string | number | null>[];
}

const CONTEXT_LABEL: Record<string, string> = {
  complete_road_closure: "Road closure",
  major_accident: "Major accident",
};

const VARIANT_LABEL: Record<string, { name: string; plain: string }> = {
  fixed_10: { name: "Always divert 10 %", plain: "A fixed share of the affected trips is sent to the alternative route." },
  fixed_20: { name: "Always divert 20 %", plain: "A fixed share of the affected trips is sent to the alternative route." },
  fixed_30: { name: "Always divert 30 %", plain: "A fixed share of the affected trips is sent to the alternative route." },
  fixed_50: { name: "Always divert 50 %", plain: "A fixed share of the affected trips is sent to the alternative route." },
  adaptive_bpr: {
    name: "Assess before diverting (TransitIQ)",
    plain: "Every 15 minutes, divert 0–50 % only if the predicted saving in vehicle-hours is positive.",
  },
  adaptive_q: {
    name: "Assess before diverting, with queue term",
    plain: "The same policy with an extra over-saturation queue term in the cost model. Not recommended.",
  },
};

function intervalToClock(k: number): string {
  const m = k * 5;
  return `${String(Math.floor(m / 60)).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
}

/** Tone for a change in total network delay (veh·h): lower is better; |Δ| < 1 veh·h counts as no change. */
function deltaTone(d: number | null | undefined): "good" | "bad" | "neutral" {
  if (d == null || Math.abs(d) < 1) return "neutral";
  return d < 0 ? "good" : "bad";
}

function verdictSentence(r: Pick<PairRow, "delta_TSTT_veh_h" | "delta_TSTT_measurement_veh_h" | "delta_TSTT_recovery_veh_h" | "diversion_pct">): string {
  const d = r.delta_TSTT_veh_h;
  if (Math.abs(d) < 1) return `Diverting ${fmtNum(r.diversion_pct, 0)} % made no meaningful difference to total delay on the network.`;
  const during = r.delta_TSTT_measurement_veh_h;
  const after = r.delta_TSTT_recovery_veh_h;
  const split =
    during < 0 && after > 0
      ? ` It helped while the incident lasted (${fmtSigned(during, 0)} veh·h) but cost more afterwards (${fmtSigned(after, 0)} veh·h).`
      : during > 0 && after < 0
        ? ` It cost more while the incident lasted (${fmtSigned(during, 0)} veh·h) and recovered some of that afterwards (${fmtSigned(after, 0)} veh·h).`
        : "";
  return d < 0
    ? `Diverting ${fmtNum(r.diversion_pct, 0)} % saved ${fmtNum(-d, 0)} vehicle-hours across the network.${split}`
    : `Diverting ${fmtNum(r.diversion_pct, 0)} % added ${fmtNum(d, 0)} vehicle-hours of delay across the network — better not to divert here.${split}`;
}

const HEAT = ["#f2c48d", "#e8964a", "#d0612a", "#a83a1c"];
function heatColor(dtt: number): string {
  if (dtt < 10) return HEAT[0];
  if (dtt < 30) return HEAT[1];
  if (dtt < 90) return HEAT[2];
  return HEAT[3];
}

function usePairs() {
  return useQuery({ queryKey: ["impact", "pairs"], queryFn: ({ signal }) => api<PairsResponse>("/impact/pairs", { signal }), staleTime: Infinity });
}

function useDiversionStudy() {
  return useQuery({
    queryKey: ["artifact", "hardening", "diversion_study_summary.csv"],
    queryFn: ({ signal }) => api<CsvArtifact>("/evaluation/artifacts/hardening/diversion_study_summary.csv", { signal }),
    staleTime: Infinity,
  });
}

function useJobs(enabled: boolean) {
  return useQuery({
    queryKey: ["impact", "jobs"],
    queryFn: ({ signal }) => api<ImpactJob[]>("/impact/diversions", { signal }),
    enabled,
    refetchInterval: (q) => ((q.state.data ?? []).some((j) => j.status === "queued" || j.status === "running") ? 4000 : false),
  });
}

function useJob(id: string | null) {
  return useQuery({
    queryKey: ["impact", "job", id],
    queryFn: ({ signal }) => api<ImpactJob>(`/impact/diversions/${id}`, { signal }),
    enabled: Boolean(id),
    refetchInterval: (q) => (q.state.data && (q.state.data.status === "completed" || q.state.data.status === "failed") ? false : 4000),
  });
}

/* ------------------------------------------------------------------ page */

type Mode = "recorded" | "whatif";

export default function ImpactLab() {
  const auth = useAuth();
  const canRun = auth.can("traffic_operator");
  const [params] = useSearchParams();
  const roadParam = params.get("road");
  const [mode, setMode] = useState<Mode>(roadParam ? "whatif" : "recorded");
  const [focusRoad, setFocusRoad] = useState<string | null>(roadParam);
  const [selectedPair, setSelectedPair] = useState<string | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const mapRef = useRef<RoadMapHandle>(null);

  const network = useNetwork();
  const roads = useRoadIndex(network.data);
  const pairs = usePairs();
  const job = useJob(mode === "whatif" ? jobId : null);

  const rows = useMemo(() => pairs.data?.rows ?? [], [pairs.data]);
  const pair = rows.find((r) => r.pair_id === selectedPair) ?? null;

  // Per source road: the best and worst outcome over the shares tried.
  const bySource = useMemo(() => {
    const m = new Map<string, PairRow[]>();
    for (const r of rows) m.set(r.source_road_id, [...(m.get(r.source_road_id) ?? []), r]);
    for (const list of m.values()) list.sort((a, b) => a.diversion_pct - b.diversion_pct);
    return m;
  }, [rows]);

  const zoomTo = (roadId: string | null) => {
    const f = roadId ? roads.get(roadId) : undefined;
    if (f) mapRef.current?.fitTo(f.geometry.coordinates as [number, number][], 160);
  };

  useEffect(() => {
    if (roadParam && roads.size) zoomTo(roadParam);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [roads.size]);

  const result = mode === "whatif" && job.data?.status === "completed" ? job.data.result : null;

  const styles = useMemo(() => {
    const s = new Map<string, RoadStyle>();
    if (mode === "recorded") {
      for (const [rid, list] of bySource) {
        const shown = pair && pair.source_road_id === rid ? pair : list.reduce((a, b) => (b.delta_TSTT_veh_h < a.delta_TSTT_veh_h ? b : a));
        const tone = deltaTone(pair && pair.source_road_id === rid ? pair.delta_TSTT_veh_h : median(list.map((x) => x.delta_TSTT_veh_h)));
        s.set(rid, {
          color: tone === "good" ? "#2e7d32" : tone === "bad" ? "#c62828" : "#5b6670",
          weight: 1.8,
          detail: `Studied source road · median ${fmtSigned(median(list.map((x) => x.delta_TSTT_veh_h)), 0)} veh·h over ${list.length} shares · best ${fmtSigned(shown.delta_TSTT_veh_h, 0)} at ${fmtNum(shown.diversion_pct, 0)} %`,
        });
      }
    } else if (result) {
      for (const e of result.top_delta_tt_edges) {
        s.set(e.road_id, { color: heatColor(e.delta_tt_s), weight: 1.6, detail: `${fmtSigned(e.delta_tt_s, 0)} s slower with the diversion` });
      }
      s.set(result.source_road_id, {
        color: "#1f5fd6",
        weight: 2,
        detail: `Incident road: ${fmtSigned(result.source_delta_tt_s, 0)} s travel time with the diversion`,
      });
    }
    return s;
  }, [mode, bySource, pair, result]);

  const markerRoad = mode === "recorded" ? (pair?.source_road_id ?? null) : (result?.source_road_id ?? focusRoad);
  const markers: MapMarker[] = useMemo(() => {
    const f = markerRoad ? roads.get(markerRoad) : undefined;
    if (!f) return [];
    const [lon, lat] = roadMidpoint(f);
    return [{ id: "incident", lon, lat, kind: "incident", label: "Incident road" }];
  }, [markerRoad, roads]);

  const onRoadClick = (rid: string) => {
    if (mode === "whatif") {
      setFocusRoad(rid);
      return;
    }
    const list = bySource.get(rid);
    if (list?.length) setSelectedPair(list.reduce((a, b) => (b.delta_TSTT_veh_h < a.delta_TSTT_veh_h ? b : a)).pair_id);
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Network Impact Lab"
        lead="Before sending traffic around an incident, check what it does to the rest of the network. Diverting helps the blocked road but loads the roads the traffic moves onto."
        tags={
          <>
            <ProvenanceTag kind="simulation" />
            <ProvenanceTag kind="synthetic" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                Every result here is a <strong>pair of simulations</strong> that share everything — the same incident, demand, random seed and starting traffic — except
                that in one of them a share of the affected trips is moved to an alternative route. The difference between the two is the effect of the diversion.
              </p>
              <p>
                <strong>Total network delay</strong> is the total time all vehicles spend travelling (vehicle-hours, veh·h). A negative change means the diversion
                saved time overall; a positive change means it cost time overall, even if the blocked road itself got faster.
              </p>
              <p>
                <strong>Recorded study</strong> shows the 70 pairs already simulated (10 roads × 7 diversion shares, one random seed). <strong>Run a what-if</strong>{" "}
                lets a traffic operator simulate a new pair on any road; it takes about a minute.
              </p>
              <p>
                These are results of a fluid queue model on the synthetic V2.1 network with assumed signal timings. They show direction and size under model
                assumptions, not measured Dhaka traffic.
              </p>
            </>
          ),
        }}
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel="Network impact map"
            className="absolute inset-0"
            network={network.data}
            styles={styles}
            neutral
            selectedRoadId={mode === "whatif" ? focusRoad : (pair?.source_road_id ?? null)}
            markers={markers}
            onRoadClick={onRoadClick}
            legend={<ImpactLegend mode={mode} />}
            overlay={
              <>
                {mode === "whatif" && !result && (
                  <div className="absolute top-3 left-3 z-10 flex items-center gap-2 rounded-[var(--radius-md)] border border-accent/40 bg-surface px-3 py-2 text-[12.5px] text-ink shadow-sm">
                    <MousePointerClick className="size-4 text-accent" aria-hidden />
                    {focusRoad ? "Road selected. Click another road to change it." : "Click the road where the incident is."}
                  </div>
                )}
                {network.isError && (
                  <div className="absolute inset-x-3 top-16 z-20 max-w-lg">
                    <ErrorState error={network.error} onRetry={() => network.refetch()} />
                  </div>
                )}
              </>
            }
          />
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[420px] lg:border-l">
          <Segmented<Mode>
            label="View"
            value={mode}
            onChange={setMode}
            options={[
              { value: "recorded", label: "Recorded study" },
              { value: "whatif", label: "Run a what-if" },
            ]}
          />

          {mode === "recorded" ? (
            <RecordedPairs
              data={pairs.data}
              loading={pairs.isPending}
              error={pairs.error}
              onRetry={() => pairs.refetch()}
              bySource={bySource}
              roads={roads}
              selected={pair}
              onSelect={(p) => {
                setSelectedPair(p.pair_id);
                zoomTo(p.source_road_id);
              }}
            />
          ) : (
            <RequireRole role="traffic_operator" action="Running a diversion what-if">
              <WhatIf
                roads={network.data?.features ?? []}
                roadIndex={roads}
                focusRoad={focusRoad}
                onRoad={(id) => {
                  setFocusRoad(id);
                  zoomTo(id);
                }}
                jobId={jobId}
                job={job.data}
                jobError={job.error}
                onJob={(id) => setJobId(id)}
                enabled={canRun}
              />
            </RequireRole>
          )}

          <DiversionEvidence />
        </aside>
      </div>
    </div>
  );
}

function median(xs: number[]): number {
  if (!xs.length) return 0;
  const s = [...xs].sort((a, b) => a - b);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2;
}

function ImpactLegend({ mode }: { mode: Mode }) {
  const item = (color: string, label: string, dashed = false) => (
    <div className="flex items-center gap-2">
      <span className={cx("inline-block h-[3px] w-5 rounded-full", dashed && "opacity-60")} style={{ background: color }} />
      <span>{label}</span>
    </div>
  );
  return (
    <div className="rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-2 text-[12px] text-ink-2 shadow-sm">
      <div className="eyebrow mb-1">{mode === "recorded" ? "Studied roads" : "Effect of the diversion"}</div>
      {mode === "recorded" ? (
        <div className="grid gap-1">
          {item("#2e7d32", "Diverting usually saves time")}
          {item("#c62828", "Diverting usually costs time")}
          {item("#7c8791", "Not studied")}
        </div>
      ) : (
        <div className="grid gap-1">
          {item("#1f5fd6", "Incident road")}
          {item(HEAT[0], "Under 10 s slower")}
          {item(HEAT[1], "10–30 s slower")}
          {item(HEAT[2], "30–90 s slower")}
          {item(HEAT[3], "More than 90 s slower")}
        </div>
      )}
    </div>
  );
}

/* ------------------------------------------------------------------ recorded pairs */

function RecordedPairs({
  data,
  loading,
  error,
  onRetry,
  bySource,
  roads,
  selected,
  onSelect,
}: {
  data: PairsResponse | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
  bySource: Map<string, PairRow[]>;
  roads: ReturnType<typeof useRoadIndex>;
  selected: PairRow | null;
  onSelect: (p: PairRow) => void;
}) {
  if (loading) return <Loading label="Loading recorded diversion pairs" />;
  if (error || !data) return <ErrorState error={error} onRetry={onRetry} />;

  const n = data.rows.length;
  const improved = data.rows.filter((r) => r.delta_TSTT_veh_h < 0).length;
  const shares = [...new Set(data.rows.map((r) => r.diversion_pct))].sort((a, b) => a - b);
  const medByShare = shares.map((s) => ({ s, m: median(data.rows.filter((r) => r.diversion_pct === s).map((r) => r.delta_TSTT_veh_h)) }));
  const maxAbs = Math.max(...medByShare.map((x) => Math.abs(x.m)), 1);

  return (
    <>
      <Panel>
        <div className="px-4 py-3">
          <div className="eyebrow">Recorded study · {plural(bySource.size, "road")} · seed {data.seeds.join(", ")}</div>
          <p className="mt-1 text-[14px] leading-snug text-ink">
            Diverting traffic reduced total network delay in <strong className="num">{improved}</strong> of <span className="num">{n}</span> simulated cases (
            {fmtNum((improved / n) * 100, 0)} %). In the other {n - improved} it added delay, and the larger the share diverted, the worse the typical result.
          </p>
          <div className="mt-3" role="img" aria-label="Median change in total network delay by share of traffic diverted">
            <div className="mb-1 text-[12px] text-ink-3">Typical (median) change in total delay, by share diverted</div>
            <div className="grid gap-1">
              {medByShare.map(({ s, m }) => (
                <div key={s} className="grid grid-cols-[44px_1fr_64px] items-center gap-2 text-[12px]">
                  <span className="num text-ink-2">{fmtNum(s, 0)} %</span>
                  <div className="relative h-3 rounded-sm bg-sunken">
                    <div
                      className={cx("absolute inset-y-0 left-0 rounded-sm", m < 0 ? "bg-good" : "bg-bad")}
                      style={{ width: `${Math.max(2, (Math.abs(m) / maxAbs) * 100)}%` }}
                    />
                  </div>
                  <span className={cx("num text-right", m < 0 ? "text-good" : "text-bad")}>{fmtSigned(m, 0)}</span>
                </div>
              ))}
            </div>
            <div className="mt-1 text-[11.5px] text-ink-3">veh·h; positive = more delay than not diverting</div>
          </div>
        </div>
      </Panel>

      {selected && <PairDetail pair={selected} name={roadName(roads.get(selected.source_road_id)?.properties)} />}

      <Panel>
        <PanelHeader title="Studied roads" subtitle="Click a share to see that case on the map." />
        <ul className="divide-y divide-line">
          {[...bySource.entries()].map(([rid, list]) => {
            const best = list.reduce((a, b) => (b.delta_TSTT_veh_h < a.delta_TSTT_veh_h ? b : a));
            return (
              <li key={rid} className="px-4 py-2.5">
                <div className="flex items-baseline justify-between gap-2">
                  <span className="truncate text-[13px] font-medium text-ink">{roadName(roads.get(rid)?.properties)}</span>
                  <span className="shrink-0 text-[11.5px] text-ink-3">{CONTEXT_LABEL[list[0].incident_context] ?? list[0].incident_context}</span>
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1" role="group" aria-label="Diversion shares">
                  {list.map((p) => {
                    const t = deltaTone(p.delta_TSTT_veh_h);
                    const on = selected?.pair_id === p.pair_id;
                    return (
                      <button
                        key={p.pair_id}
                        type="button"
                        onClick={() => onSelect(p)}
                        aria-pressed={on}
                        title={`${fmtNum(p.diversion_pct, 0)} % diverted: ${fmtSigned(p.delta_TSTT_veh_h, 0)} veh·h`}
                        className={cx(
                          "num rounded-[3px] border px-1.5 py-0.5 text-[11.5px] focus-visible:outline-2 focus-visible:outline-accent",
                          t === "good" && "border-good/40 bg-good/10 text-good",
                          t === "bad" && "border-bad/30 bg-bad/5 text-bad",
                          t === "neutral" && "border-line text-ink-2",
                          on && "ring-2 ring-accent",
                        )}
                      >
                        {fmtNum(p.diversion_pct, 0)} %
                      </button>
                    );
                  })}
                </div>
                <div className="mt-1 text-[11.5px] text-ink-3">
                  {best.delta_TSTT_veh_h < 0 ? "Best" : "Least extra delay"}: {fmtSigned(best.delta_TSTT_veh_h, 0)} veh·h at {fmtNum(best.diversion_pct, 0)} %
                </div>
              </li>
            );
          })}
        </ul>
      </Panel>

      <Notice tone="neutral" icon={<CircleAlert className="size-4" />}>
        {data.limitations[0]} One random seed only. Source: <code className="text-[11.5px]">{data.source}</code>
      </Notice>
    </>
  );
}

function PairDetail({ pair, name }: { pair: PairRow; name: string }) {
  const tone = deltaTone(pair.delta_TSTT_veh_h);
  return (
    <Panel>
      <div className="px-4 py-3">
        <div className="eyebrow">
          {CONTEXT_LABEL[pair.incident_context] ?? pair.incident_context} · {intervalToClock(pair.start_interval)}–
          {intervalToClock(pair.start_interval + pair.duration_intervals)}
        </div>
        <h3 className="mt-0.5 truncate text-[15px] font-semibold text-ink">{name}</h3>
        <div className="mt-1 flex items-center gap-1.5">
          <Badge tone={tone === "good" ? "good" : tone === "bad" ? "bad" : "neutral"}>
            {tone === "good" ? "Diversion helped" : tone === "bad" ? "Diversion hurt" : "No meaningful change"}
          </Badge>
          <span className="text-[12px] text-ink-3">{fmtNum(pair.diversion_pct, 0)} % of affected trips diverted</span>
        </div>
        <p className="mt-2 text-[13px] text-ink-2">{verdictSentence(pair)}</p>
        <div className="mt-3 grid grid-cols-2 gap-3">
          <Stat label="Total network delay" value={fmtSigned(pair.delta_TSTT_veh_h, 0)} unit="veh·h" tone={tone} />
          <Stat
            label="Incident road travel time"
            value={fmtSigned(pair.source_delta_tt_s, 0)}
            unit="s"
            tone={deltaTone(pair.source_delta_tt_s)}
          />
        </div>
        <Disclosure className="mt-3" summary="Where the time went">
          <KeyValue
            rows={[
              ["During the incident", `${fmtSigned(pair.delta_TSTT_measurement_veh_h, 1)} veh·h`],
              ["After it (recovery)", `${fmtSigned(pair.delta_TSTT_recovery_veh_h, 1)} veh·h`],
              ["Alternative roads, mean", pair.alternative_delta_tt_s_mean == null ? "—" : `${fmtSigned(pair.alternative_delta_tt_s_mean, 1)} s`],
              ["Newly congested roads", String(pair.n_secondary_congestion_edges)],
              ["Trips moved", fmtNum(pair.moved_trips, 0)],
              ["Back to normal (within 1 %)", pair.recovery_minutes_1pct == null ? "Not within the run" : `${fmtNum(pair.recovery_minutes_1pct, 0)} min after the incident`],
              ["Reference total delay", `${fmtNum(pair.reference_TSTT_veh_h, 0)} veh·h`],
            ]}
          />
        </Disclosure>
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ what-if */

function WhatIf({
  roads,
  roadIndex,
  focusRoad,
  onRoad,
  jobId,
  job,
  jobError,
  onJob,
  enabled,
}: {
  roads: Parameters<typeof RoadSearch>[0]["roads"];
  roadIndex: ReturnType<typeof useRoadIndex>;
  focusRoad: string | null;
  onRoad: (id: string) => void;
  jobId: string | null;
  job: ImpactJob | undefined;
  jobError: unknown;
  onJob: (id: string) => void;
  enabled: boolean;
}) {
  const qc = useQueryClient();
  const [pct, setPct] = useState(20);
  const [start, setStart] = useState("08:00");
  const [duration, setDuration] = useState(60);
  const jobs = useJobs(enabled);

  const submit = useMutation({
    mutationFn: () =>
      api<ImpactJob>("/impact/diversions", {
        method: "POST",
        body: {
          source_road_id: focusRoad,
          diversion_pct: pct,
          start: `2026-09-28T${start}:00+06:00`,
          duration_min: duration,
          seed: 42,
        },
      }),
    onSuccess: (j) => {
      onJob(j.job_id);
      qc.invalidateQueries({ queryKey: ["impact", "jobs"] });
    },
  });

  useEffect(() => {
    if (job && (job.status === "completed" || job.status === "failed")) qc.invalidateQueries({ queryKey: ["impact", "jobs"] });
  }, [job?.status, job, qc]);

  const busy = job && (job.status === "queued" || job.status === "running");
  const queueFull = submit.error instanceof ApiError && submit.error.status === 429;
  const road = focusRoad ? roadIndex.get(focusRoad) : undefined;

  return (
    <>
      <Panel>
        <PanelHeader title="Set up a diversion" subtitle="Both simulations get the same incident (the road keeps 30 % of its capacity), demand and seed." />
        <form
          className="grid gap-3 px-4 pb-4"
          onSubmit={(e) => {
            e.preventDefault();
            if (focusRoad) submit.mutate();
          }}
        >
          <Field label="Incident road" hint={road ? undefined : "Click a road on the map, or search by name."}>
            {road ? (
              <div className="flex items-center justify-between gap-2 rounded-[var(--radius-sm)] border border-line bg-surface px-3 py-2 text-[13px]">
                <span className="truncate font-medium text-ink">{roadName(road.properties)}</span>
                <span className="shrink-0 text-[11.5px] text-ink-3">{fmtNum(road.properties.length_m, 0)} m</span>
              </div>
            ) : null}
          </Field>
          <RoadSearch roads={roads} onPick={onRoad} label={road ? "Choose a different road" : "Find a road by name"} />
          <Field label={`Share of affected trips to divert: ${pct} %`} htmlFor="div-pct">
            <input id="div-pct" type="range" min={5} max={100} step={5} value={pct} onChange={(e) => setPct(Number(e.target.value))} className="w-full accent-[var(--color-accent)]" />
          </Field>
          <div className="grid grid-cols-2 gap-3">
            <Field label="Incident starts" htmlFor="div-start">
              <input id="div-start" type="time" min="00:05" max="20:45" step={300} value={start} onChange={(e) => setStart(e.target.value)} className={inputClass} />
            </Field>
            <Field label="Lasts" htmlFor="div-dur">
              <select id="div-dur" value={duration} onChange={(e) => setDuration(Number(e.target.value))} className={inputClass}>
                {[30, 60, 90, 120, 180].map((d) => (
                  <option key={d} value={d}>
                    {d} min
                  </option>
                ))}
              </select>
            </Field>
          </div>
          <Button type="submit" variant="primary" icon={<Play className="size-4" aria-hidden />} disabled={!focusRoad || submit.isPending || Boolean(busy)}>
            {submit.isPending ? "Queuing…" : "Simulate both cases"}
          </Button>
          {queueFull && (
            <Notice tone="caution" icon={<Clock3 className="size-4" />}>
              Four what-ifs are already waiting. Try again in about a minute.
            </Notice>
          )}
          {submit.error && !queueFull && <Notice tone="bad" title={describeError(submit.error).title}>{describeError(submit.error).body}</Notice>}
        </form>
      </Panel>

      {jobId && <JobResult job={job} error={jobError} roadIndex={roadIndex} />}

      {(jobs.data?.length ?? 0) > 0 && (
        <Panel>
          <PanelHeader title="Recent what-ifs" subtitle="Kept on the server until it restarts." />
          <ul className="divide-y divide-line">
            {jobs.data!.slice(0, 8).map((j) => (
              <li key={j.job_id}>
                <button
                  type="button"
                  onClick={() => onJob(j.job_id)}
                  className={cx("flex w-full items-center justify-between gap-2 px-4 py-2 text-left text-[12.5px] hover:bg-sunken", j.job_id === jobId && "bg-sunken")}
                >
                  <span className="truncate text-ink">
                    {roadName(roadIndex.get(j.request.source_road_id)?.properties)} · {fmtNum(j.request.diversion_pct, 0)} %
                  </span>
                  <JobBadge status={j.status} />
                </button>
              </li>
            ))}
          </ul>
        </Panel>
      )}
    </>
  );
}

function JobBadge({ status }: { status: ImpactJob["status"] }) {
  const map = { queued: ["neutral", "Waiting"], running: ["accent", "Running"], completed: ["good", "Done"], failed: ["bad", "Failed"] } as const;
  const [tone, label] = map[status];
  return <Badge tone={tone}>{label}</Badge>;
}

function JobResult({ job, error, roadIndex }: { job: ImpactJob | undefined; error: unknown; roadIndex: ReturnType<typeof useRoadIndex> }) {
  if (error) return <ErrorState error={error} />;
  if (!job) return <Loading label="Loading the what-if" />;
  const name = roadName(roadIndex.get(job.request.source_road_id)?.properties);
  if (job.status === "queued" || job.status === "running") {
    const elapsed = job.started_at ? Math.max(0, Date.now() / 1000 - job.started_at) : 0;
    return (
      <Panel>
        <div className="px-4 py-3">
          <div className="eyebrow">{job.status === "queued" ? "Waiting for the simulator" : "Simulating"}</div>
          <div className="mt-0.5 text-[13.5px] font-medium text-ink">
            {name} · {fmtNum(job.request.diversion_pct, 0)} % diverted
          </div>
          <Indeterminate
            className="mt-3"
            label={
              job.status === "queued"
                ? "Queued behind other what-ifs."
                : `Running the reference and the diversion case${elapsed > 5 ? ` (${Math.round(elapsed)} s so far)` : ""}. A run usually takes about a minute.`
            }
          />
        </div>
      </Panel>
    );
  }
  if (job.status === "failed") {
    return (
      <Notice tone="bad" icon={<TriangleAlert className="size-4" />} title="The what-if could not be completed">
        {job.error?.code === "INVALID_DIVERSION"
          ? `${job.error.message}. Usually this means no legal alternative route exists for the trips on this road.`
          : job.error?.message ?? "The simulation failed."}
      </Notice>
    );
  }
  const r = job.result!;
  const tone = deltaTone(r.delta_TSTT_veh_h);
  return (
    <Panel>
      <div className="px-4 py-3">
        <div className="eyebrow">
          What-if result · {intervalToClock(r.start_interval)}–{intervalToClock(r.start_interval + r.duration_intervals)} · finished {fmtTime(new Date((job.finished_at ?? 0) * 1000).toISOString())}
        </div>
        <h3 className="mt-0.5 truncate text-[15px] font-semibold text-ink">{name}</h3>
        <div className="mt-1">
          <Badge tone={tone === "good" ? "good" : tone === "bad" ? "bad" : "neutral"} icon={tone === "good" ? <CheckCircle2 className="size-3.5" /> : <Scale className="size-3.5" />}>
            {tone === "good" ? "Diverting helps the network" : tone === "bad" ? "Diverting costs the network time" : "No meaningful change"}
          </Badge>
        </div>
        <p className="mt-2 text-[13px] text-ink-2">{r.n_od_moves === 0 ? "No trips could be moved: there is no legal alternative for the trips on this road, so both runs are identical." : verdictSentence(r)}</p>
        <div className="mt-3 grid grid-cols-2 gap-3">
          <Stat label="Total network delay" value={fmtSigned(r.delta_TSTT_veh_h, 0)} unit="veh·h" tone={tone} />
          <Stat label="Incident road travel time" value={fmtSigned(r.source_delta_tt_s, 0)} unit="s" tone={deltaTone(r.source_delta_tt_s)} />
          <Stat label="Roads that got slower" value={String(r.top_delta_tt_edges.length)} hint="by more than 0.5 s" />
          <Stat label="Newly congested roads" value={String(r.n_secondary_congestion_edges)} tone={r.n_secondary_congestion_edges > 0 ? "bad" : "neutral"} />
        </div>
        <Disclosure className="mt-3" summary="Details">
          <KeyValue
            rows={[
              ["During the incident", `${fmtSigned(r.delta_TSTT_measurement_veh_h, 1)} veh·h`],
              ["After it (recovery)", `${fmtSigned(r.delta_TSTT_recovery_veh_h, 1)} veh·h`],
              ["Alternative roads, mean", r.alternative_delta_tt_s_mean == null ? "—" : `${fmtSigned(r.alternative_delta_tt_s_mean, 1)} s`],
              ["Trips moved", fmtNum(r.moved_trips, 0)],
              ["Back to normal (within 1 %)", r.recovery_minutes_1pct == null ? "Not within the run" : `${fmtNum(r.recovery_minutes_1pct, 0)} min after the incident`],
              ["Reference total delay", `${fmtNum(r.reference_TSTT_veh_h, 0)} veh·h`],
              ["Seed · run time", `${r.seed} · ${fmtNum(r.runtime_s, 0)} s`],
            ]}
          />
        </Disclosure>
        <p className="mt-3 text-[11.5px] text-ink-3">{job.limitations?.[0]}</p>
      </div>
    </Panel>
  );
}

/* ------------------------------------------------------------------ evidence */

function DiversionEvidence() {
  const study = useDiversionStudy();
  return (
    <Panel>
      <PanelHeader title="Should TransitIQ always divert?" subtitle="Diversion study: 10 source roads, one seed, the same incident on each." />
      <div className="px-4 pb-4">
        {study.isPending ? (
          <Loading label="Loading the diversion study" />
        ) : study.error || !study.data ? (
          <ErrorState error={study.error} onRetry={() => study.refetch()} compact />
        ) : (
          <>
            <p className="text-[13px] text-ink-2">
              Always diverting a fixed share made total delay worse on most roads. Assessing first — and diverting only when the predicted saving is positive — never
              made a road worse in this study, though on most roads it chose not to divert at all.
            </p>
            <table className="mt-3 w-full text-[12px]">
              <caption className="sr-only">Outcome of each diversion policy over 10 roads</caption>
              <thead>
                <tr className="text-left text-ink-3">
                  <th scope="col" className="py-1 pr-2 font-medium">Policy</th>
                  <th scope="col" className="py-1 text-right font-medium" title="Improved / unchanged / worse">
                    Better · same · worse
                  </th>
                  <th scope="col" className="py-1 pl-2 text-right font-medium">Median</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-line">
                {study.data.rows.map((r) => {
                  const v = String(r.variant);
                  const info = VARIANT_LABEL[v] ?? { name: v, plain: "" };
                  const worse = Number(r.n_worse);
                  return (
                    <tr key={v} className={cx(v === "adaptive_bpr" && "bg-accent/5")}>
                      <th scope="row" className="py-1.5 pr-2 text-left font-normal">
                        <div className="text-ink">{info.name}</div>
                      </th>
                      <td className="num py-1.5 text-right whitespace-nowrap">
                        <span className="text-good">{r.n_improved}</span> · <span className="text-ink-2">{r.n_unchanged}</span> ·{" "}
                        <span className={worse > 0 ? "font-semibold text-bad" : "text-ink-2"}>{worse}</span>
                      </td>
                      <td className="num py-1.5 pl-2 text-right">{fmtSigned(Number(r.median_delta_TSTT_veh_h), 1)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="mt-1 text-[11.5px] text-ink-3">Median change in total delay, veh·h. “Same” means no diversion was applied in any of the 8 decisions.</div>
            <Disclosure className="mt-3" summary="Why fixed diversion backfires, and the limits of this study">
              <div className="grid gap-2 text-[12.5px] text-ink-2">
                <p>
                  A fixed share helps on the 3–4 roads where the incident creates a real bottleneck. On the others the incident costs little, so moved trips take
                  longer routes for no queue saving, and the extra load lands on roads used only by the alternative.
                </p>
                <p>{VARIANT_LABEL.adaptive_bpr.plain} {VARIANT_LABEL.adaptive_q.plain}</p>
                <p>
                  Limits: one random seed and 10 roads; the volume-delay sensitivity runs were defined but not run. Source:{" "}
                  <code className="text-[11px]">{study.data.source}</code>
                </p>
              </div>
            </Disclosure>
          </>
        )}
      </div>
    </Panel>
  );
}

