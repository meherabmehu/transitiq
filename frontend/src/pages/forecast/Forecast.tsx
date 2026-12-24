/**
 * Page 3 — Traffic Forecast (predictive traffic intelligence).
 * Where congestion is expected in the next 5, 15 or 30 minutes, how sure the forecast is, and
 * which alerts are active. Forecast and observed values are always drawn and labelled differently.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCheck, Gauge, TrendingDown } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { api } from "@/api/client";
import { keys, useAlerts, useNetwork, usePredictions, useTraffic } from "@/api/queries";
import type { AlertLevel, CongestionAlert, EdgePrediction, EdgeState, Horizon, RoadFeature } from "@/api/types";
import { useAuth } from "@/app/session";
import { PageHeader } from "@/components/PageHeader";
import { RequireRole } from "@/components/RequireRole";
import { RoadDetail } from "@/components/RoadDetail";
import { Badge, Button, Disclosure, EmptyState, ErrorState, LevelMark, Loading, Notice, Panel, ProvenanceTag, Segmented, Stat, cx } from "@/components/ui";
import { ALERT_LEVEL, CONGESTION, congestion, fmtNum, fmtTime, plural, roadName } from "@/lib/format";
import { CongestionLegend, RoadMap, type RoadMapHandle } from "@/map/RoadMap";
import { usePredictionStyles, useRoadIndex, useTrafficStyles } from "@/map/styles";
import { ModelQuality } from "./ModelQuality";

type View = "forecast" | "now";

interface Worsening {
  road: RoadFeature;
  now: number;
  next: number;
  pred: EdgePrediction;
  state: EdgeState;
}

export default function Forecast() {
  const [horizon, setHorizon] = useState<Horizon>(15);
  const [view, setView] = useState<View>("forecast");
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<RoadMapHandle>(null);
  const location = useLocation();

  const network = useNetwork();
  const traffic = useTraffic();
  const preds = usePredictions(horizon);
  const alerts = useAlerts();

  const roads = useRoadIndex(network.data);
  const stateById = useMemo(() => new Map((traffic.data?.edges ?? []).map((e) => [e.road_id, e])), [traffic.data]);
  const closed = useMemo(() => new Set((traffic.data?.edges ?? []).filter((e) => e.closed).map((e) => e.road_id)), [traffic.data]);
  const nowStyles = useTrafficStyles(traffic.data?.edges);
  const fcStyles = usePredictionStyles(preds.data?.predictions, closed);

  const flags = useMemo(() => {
    const p = preds.data?.predictions ?? [];
    return {
      total: p.length,
      low: p.filter((x) => x.reliability === "low").length,
      ood: p.filter((x) => x.ood).length,
      degraded: p.filter((x) => x.degraded).length,
      intervalUnreliable: p.filter((x) => x.uncertainty_reliable === false).length,
      missing: p.filter((x) => x.predicted_speed_kph == null).length,
      heavyNext: p.filter((x) => (x.predicted_congestion_level ?? -1) >= 3).length,
    };
  }, [preds.data]);

  const heavyNow = useMemo(
    () => (traffic.data?.edges ?? []).filter((e) => e.quality === "ok" && e.congestion_level >= 3 && !e.closed).length,
    [traffic.data],
  );

  const worsening: Worsening[] = useMemo(() => {
    const out: Worsening[] = [];
    preds.data?.predictions.forEach((p) => {
      const s = stateById.get(p.road_id);
      const road = roads.get(p.road_id);
      if (!s || !road || s.closed || s.quality !== "ok" || p.predicted_congestion_level == null) return;
      if (p.predicted_congestion_level > s.congestion_level) out.push({ road, now: s.congestion_level, next: p.predicted_congestion_level, pred: p, state: s });
    });
    const drop = (w: Worsening) => (w.state.speed_kph ?? 0) - (w.pred.predicted_speed_kph ?? 0);
    return out.sort((a, b) => b.next - b.now - (a.next - a.now) || b.next - a.next || drop(b) - drop(a));
  }, [preds.data, stateById, roads]);

  useEffect(() => {
    if (location.hash === "#alerts" && alerts.data) {
      document.getElementById("alerts")?.scrollIntoView({ behavior: "smooth", block: "start" });
    }
  }, [location.hash, alerts.data]);

  function focusRoad(roadId: string) {
    setSelected(roadId);
    const f = roads.get(roadId);
    if (f) mapRef.current?.fitTo(f.geometry.coordinates, 160);
  }

  const selectedRoad = selected ? roads.get(selected) : undefined;
  const fullModel = (preds.data?.predictions ?? []).filter((x) => x.reliability !== "low" && !x.ood && x.predicted_speed_kph != null).length;

  const headline = (() => {
    if (!preds.data) return null;
    let t =
      worsening.length === 0
        ? `No road is expected to get worse in the next ${horizon} minutes.`
        : `${plural(worsening.length, "road segment")} ${worsening.length === 1 ? "is" : "are"} expected to get worse within ${horizon} minutes.`;
    t += ` ${plural(flags.heavyNext, "segment")} may be heavily congested then, against ${heavyNow} now.`;
    return t;
  })();

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Traffic Forecast"
        lead="Where congestion is expected in the next 5, 15 or 30 minutes, how sure each forecast is, and the alerts that need a response."
        tags={
          <>
            <ProvenanceTag kind="forecast" />
            <ProvenanceTag kind="synthetic" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                Forecasts come from a gradient-boosted tree model (XGBoost) trained on the <strong>synthetic</strong> V2.1 traffic history. It predicts the speed on
                each road segment 5, 15 or 30 minutes after the current replay time. It has not been checked against real Dhaka traffic.
              </p>
              <p>
                Each forecast has a <strong>likely range</strong>. In recorded tests on normal synthetic days, the true speed fell inside this range about 9 times out
                of 10. The range is less trustworthy when traffic behaves unusually, so those roads are flagged instead of hidden.
              </p>
              <p>
                Switch the map between <strong>Forecast</strong> and <strong>Now</strong> to compare. On the forecast map, a road&apos;s colour is its predicted level.
                Junction connectors use a simpler fallback model and are marked “less reliable”.
              </p>
              <p>
                <strong>Alerts</strong> combine what is happening now with what the forecast expects. Forecast alerts give earlier warning but also more false alarms;
                the recorded figures are under “Model quality and known limits”.
              </p>
            </>
          ),
        }}
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel={view === "forecast" ? `Forecast congestion map, ${horizon} minutes ahead` : "Current traffic map"}
            className="absolute inset-0"
            network={network.data}
            styles={view === "forecast" ? fcStyles : nowStyles}
            selectedRoadId={selected}
            highlightRoadIds={view === "forecast" ? worsening.slice(0, 15).map((w) => w.road.properties.road_id) : undefined}
            onRoadClick={setSelected}
            legend={<CongestionLegend title={view === "forecast" ? `Forecast, +${horizon} min` : "Traffic now"} />}
            overlay={
              <>
                <div className="absolute top-3 left-3 z-10 flex flex-wrap items-center gap-2 rounded-[var(--radius-md)] border border-line bg-surface/95 p-1.5 shadow-sm">
                  <Segmented<View>
                    label="Map shows"
                    value={view}
                    onChange={setView}
                    size="sm"
                    options={[
                      { value: "forecast", label: "Forecast" },
                      { value: "now", label: "Now" },
                    ]}
                  />
                  <Segmented<Horizon>
                    label="Forecast horizon"
                    value={horizon}
                    onChange={setHorizon}
                    size="sm"
                    options={[
                      { value: 5, label: "+5 min" },
                      { value: 15, label: "+15 min" },
                      { value: 30, label: "+30 min" },
                    ]}
                  />
                </div>
                {(preds.isError || network.isError) && (
                  <div className="absolute inset-x-3 top-16 z-20 max-w-lg">
                    <ErrorState error={preds.error ?? network.error} onRetry={() => (preds.refetch(), network.refetch())} />
                  </div>
                )}
                {preds.isFetching && !preds.isError && (
                  <div className="absolute top-16 left-3 z-10 rounded-[var(--radius-md)] border border-line bg-surface px-2.5 py-1 text-[12px] text-ink-2" role="status">
                    Updating forecast…
                  </div>
                )}
                {view === "forecast" && worsening.length > 0 && (
                  <div className="absolute right-14 bottom-3 z-10 hidden items-center gap-2 rounded-[var(--radius-md)] border border-line bg-surface/95 px-2.5 py-1.5 text-[11.5px] text-ink-2 md:flex">
                    <span className="inline-block h-2 w-5 rounded-full bg-caution/40" aria-hidden />
                    Amber halo: expected to get worse
                  </div>
                )}
              </>
            }
          />
          {preds.data?.stale && (
            <div className="absolute bottom-3 left-1/2 z-10 -translate-x-1/2 rounded-[var(--radius-md)] border border-caution/40 bg-caution-soft px-2.5 py-1.5 text-[12px] text-ink">
              Forecast based on readings {Math.round(preds.data.data_age_s / 60)} min old. It may not reflect the latest traffic.
            </div>
          )}
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[400px] lg:border-l">
          <Panel>
            <div className="px-4 pt-3">
              <div className="flex items-center justify-between">
                <span className="eyebrow">Next {horizon} minutes</span>
                <span className="num text-[11.5px] text-ink-3">from replay time {fmtTime(preds.data?.as_of)}</span>
              </div>
              {preds.isLoading ? (
                <Loading label="Computing forecast" className="px-0 py-4" />
              ) : preds.isError ? (
                <ErrorState error={preds.error} onRetry={() => preds.refetch()} compact className="my-2" />
              ) : (
                <p className="mt-1.5 text-[13.5px] leading-snug text-ink">{headline}</p>
              )}
            </div>
            <div className="grid grid-cols-3 gap-x-3 gap-y-3 px-4 py-3">
              <Stat label="Getting worse" value={preds.data ? worsening.length : "—"} tone={worsening.length > 10 ? "caution" : "neutral"} />
              <Stat label={`Heavy at +${horizon}`} value={preds.data ? flags.heavyNext : "—"} tone={flags.heavyNext > heavyNow ? "bad" : "neutral"} />
              <Stat label="Heavy now" value={traffic.data ? heavyNow : "—"} />
            </div>
            {preds.data && (
              <div className="border-t border-line px-4 py-3 text-[12.5px] text-ink-2">
                <div className="mb-1.5 font-medium text-ink">How reliable is this forecast?</div>
                <ul className="space-y-1">
                  <FlagRow n={fullModel} warn={false}>
                    roads with a full-model forecast. On normal synthetic test days its likely range held about 9 times in 10.
                  </FlagRow>
                  <FlagRow n={flags.low} warn={flags.low > 0}>
                    less reliable: junction connectors and other short links use a simpler fallback forecast.
                  </FlagRow>
                  <FlagRow n={flags.ood} warn={flags.ood > 0}>
                    unusual conditions: inputs outside what the model was trained on, so the forecast may be less reliable.
                  </FlagRow>
                  <FlagRow n={flags.intervalUnreliable} warn={flags.intervalUnreliable > 0}>
                    roads whose likely range should not be trusted (fallback model or degraded input).
                  </FlagRow>
                  {flags.missing > 0 && (
                    <FlagRow n={flags.missing} warn>
                      roads without a forecast (drawn dashed grey).
                    </FlagRow>
                  )}
                </ul>
                {flags.degraded > 0 && (
                  <p className="mt-2 text-[12px] text-ink-3">
                    {plural(flags.degraded, "road")} {flags.degraded === 1 ? "is" : "are"} in degraded mode (missing or simplified inputs). These forecasts are shown with
                    a warning rather than hidden.
                  </p>
                )}
              </div>
            )}
          </Panel>

          {selectedRoad && (
            <Panel>
              <RoadDetail road={selectedRoad} state={stateById.get(selectedRoad.properties.road_id)} onClose={() => setSelected(null)} />
              <SelectedForecast pred={preds.data?.predictions.find((p) => p.road_id === selectedRoad.properties.road_id)} horizon={horizon} />
            </Panel>
          )}

          <Panel>
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <h2 className="text-[13.5px] font-semibold">Expected to get worse</h2>
              <span className="text-[12px] text-ink-3">within {horizon} min</span>
            </div>
            {preds.isLoading || traffic.isLoading ? (
              <Loading label="Comparing forecast with now" />
            ) : preds.isError ? (
              <ErrorState error={preds.error} onRetry={() => preds.refetch()} compact className="m-3" />
            ) : worsening.length === 0 ? (
              <EmptyState icon={<TrendingDown className="size-5" />} title="Nothing expected to worsen" body={`No road's congestion level is forecast to rise in the next ${horizon} minutes.`} />
            ) : (
              <ul className="divide-y divide-line">
                {worsening.slice(0, 10).map((w) => (
                  <WorseningRow key={w.road.properties.road_id} w={w} horizon={horizon} active={selected === w.road.properties.road_id} onSelect={() => focusRoad(w.road.properties.road_id)} />
                ))}
                {worsening.length > 10 && <li className="px-4 py-2 text-[12px] text-ink-3">and {worsening.length - 10} more (the top 15 have an amber halo on the map)</li>}
              </ul>
            )}
          </Panel>

          <AlertsPanel alerts={alerts} roads={roads} selected={selected} onSelect={focusRoad} />

          <Panel>
            <Disclosure summary="Model quality and known limits" className="border-t-0">
              <ModelQuality />
            </Disclosure>
          </Panel>
        </aside>
      </div>
    </div>
  );
}

function FlagRow({ n, warn, children }: { n: number; warn: boolean; children: ReactNode }) {
  return (
    <li className="flex items-start gap-2">
      <span className={cx("num w-10 shrink-0 text-right font-semibold", warn ? "text-caution" : "text-ink")}>{n}</span>
      <span>{children}</span>
    </li>
  );
}

function LevelText({ level }: { level: number }) {
  const c = congestion(level);
  return (
    <span className="inline-flex items-center gap-1 align-[-1px]">
      <LevelMark level={level} color={c.color} />
      {c.label.toLowerCase()}
    </span>
  );
}

function WorseningRow({ w, horizon, active, onSelect }: { w: Worsening; horizon: Horizon; active: boolean; onSelect: () => void }) {
  const p = w.pred;
  const lessReliable = p.reliability === "low" || p.ood || p.uncertainty_reliable === false;
  return (
    <li>
      <button type="button" onClick={onSelect} aria-pressed={active} className={cx("flex w-full items-start gap-2.5 px-4 py-2.5 text-left hover:bg-surface-2", active && "bg-accent-soft")}>
        <Gauge className={cx("mt-0.5 size-4 shrink-0", w.next >= 3 ? "text-bad" : "text-caution")} aria-hidden />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-medium text-ink">{roadName(w.road.properties)}</span>
          <span className="block text-[12px] text-ink-2">
            From <LevelText level={w.now} /> to <LevelText level={w.next} /> in {horizon} min
          </span>
          <span className="num block text-[11.5px] text-ink-3">
            {fmtNum(w.state.speed_kph, 0)} → about {fmtNum(p.predicted_speed_kph, 0)} km/h
            {p.lower_kph != null && p.upper_kph != null && ` (likely ${fmtNum(p.lower_kph, 0)}–${fmtNum(p.upper_kph, 0)})`}
          </span>
        </span>
        {lessReliable && (
          <Badge tone="unknown" title="Fallback model, unusual inputs or an untrusted range">
            Less reliable
          </Badge>
        )}
      </button>
    </li>
  );
}

function SelectedForecast({ pred, horizon }: { pred: EdgePrediction | undefined; horizon: Horizon }) {
  if (horizon === 15) return null; // RoadDetail already shows the +15 min forecast
  return (
    <div className="border-t border-line px-4 py-2.5 text-[12.5px] text-ink-2">
      <span className="font-medium text-ink">At +{horizon} min: </span>
      {pred?.predicted_speed_kph != null ? (
        <>
          about <span className="num font-semibold text-ink">{fmtNum(pred.predicted_speed_kph, 0)} km/h</span>
          {pred.lower_kph != null && pred.upper_kph != null && (
            <span className="num">
              {" "}
              (likely {fmtNum(pred.lower_kph, 0)}–{fmtNum(pred.upper_kph, 0)})
            </span>
          )}
          , {CONGESTION[(pred.predicted_congestion_level ?? -1) as keyof typeof CONGESTION]?.label.toLowerCase()}.
          {pred.ood && <span className="text-caution"> Traffic conditions are unusual. This forecast may be less reliable.</span>}
          {!pred.ood && pred.reliability === "low" && <span className="text-caution"> Less reliable (simpler fallback model).</span>}
        </>
      ) : (
        "no forecast for this road."
      )}
    </div>
  );
}

type LevelFilter = "all" | AlertLevel;
type KindFilter = "all" | "current" | "forecast";

function AlertsPanel({
  alerts,
  roads,
  selected,
  onSelect,
}: {
  alerts: ReturnType<typeof useAlerts>;
  roads: Map<string, RoadFeature>;
  selected: string | null;
  onSelect: (roadId: string) => void;
}) {
  const qc = useQueryClient();
  const auth = useAuth();
  const canAck = auth.can(["traffic_operator", "emergency_operator"]);
  const [level, setLevel] = useState<LevelFilter>("all");
  const [kind, setKind] = useState<KindFilter>("all");
  const [showAll, setShowAll] = useState(false);
  const ack = useMutation({
    mutationFn: (id: string) => api<CongestionAlert>(`/alerts/${encodeURIComponent(id)}/acknowledge`, { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: keys.alerts }),
  });

  const list = useMemo(
    () =>
      [...(alerts.data ?? [])]
        .filter((a) => (level === "all" || a.level === level) && (kind === "all" || (kind === "forecast" ? a.kind === "forecast" : a.kind !== "forecast")))
        .sort((a, b) => ALERT_LEVEL[b.level].rank - ALERT_LEVEL[a.level].rank || Number(Boolean(a.acknowledged)) - Number(Boolean(b.acknowledged)) || a.horizon_min - b.horizon_min),
    [alerts.data, level, kind],
  );
  const counts = useMemo(() => {
    const c: Record<string, number> = {};
    (alerts.data ?? []).forEach((a) => (c[a.level] = (c[a.level] ?? 0) + 1));
    return c;
  }, [alerts.data]);

  const shown = showAll ? list : list.slice(0, 12);
  const levelOptions: { value: LevelFilter; label: string }[] = [
    { value: "all", label: "All" },
    ...(["closed", "critical", "warning", "watch"] as AlertLevel[]).filter((l) => counts[l]).map((l) => ({ value: l, label: `${ALERT_LEVEL[l].label} ${counts[l]}` })),
  ];

  return (
    <Panel id="alerts" className="scroll-mt-3">
      <div className="border-b border-line px-4 py-2.5">
        <div className="flex items-center justify-between">
          <h2 className="text-[13.5px] font-semibold">Alerts</h2>
          <span className="num text-[12px] text-ink-3">{alerts.data ? `${alerts.data.length} active` : ""}</span>
        </div>
        <div className="mt-2 flex flex-wrap gap-2">
          <Segmented<LevelFilter> label="Alert level" size="sm" value={level} onChange={setLevel} options={levelOptions} />
          <Segmented<KindFilter>
            label="Alert source"
            size="sm"
            value={kind}
            onChange={setKind}
            options={[
              { value: "all", label: "All" },
              { value: "current", label: "Now" },
              { value: "forecast", label: "Forecast" },
            ]}
          />
        </div>
      </div>
      {alerts.isLoading ? (
        <Loading label="Loading alerts" />
      ) : alerts.isError ? (
        <ErrorState error={alerts.error} onRetry={() => alerts.refetch()} compact className="m-3" />
      ) : list.length === 0 ? (
        <EmptyState title={alerts.data?.length ? "No alerts match these filters" : "No active alerts"} body="Alerts appear when a road is congested now or is forecast to become congested." />
      ) : (
        <>
          <ul className="divide-y divide-line">
            {shown.map((a) => {
              const lvl = ALERT_LEVEL[a.level];
              const forecast = a.kind === "forecast";
              return (
                <li key={a.alert_id} className={cx("flex items-start gap-2.5 px-4 py-2.5", selected === a.road_id && "bg-accent-soft")}>
                  {forecast ? (
                    <Gauge className="mt-0.5 size-4 shrink-0 text-caution" aria-hidden />
                  ) : (
                    <AlertTriangle className={cx("mt-0.5 size-4 shrink-0", lvl.tone === "bad" ? "text-bad" : "text-caution")} aria-hidden />
                  )}
                  <button type="button" onClick={() => onSelect(a.road_id)} className="min-w-0 flex-1 text-left">
                    <span className="block truncate text-[13px] font-medium text-ink hover:underline">{roadName(roads.get(a.road_id)?.properties)}</span>
                    <span className="block text-[12px] text-ink-3">
                      {forecast ? `May become ${lvl.label.toLowerCase()} within ${a.horizon_min} min` : a.level === "closed" ? "Closed now" : `${lvl.label} congestion now`}
                      {" · "}issued {fmtTime(a.issued_at)}
                      {a.stale ? " · based on old readings" : ""}
                    </span>
                  </button>
                  <div className="flex shrink-0 flex-col items-end gap-1">
                    <Badge tone={lvl.tone}>{forecast ? `Forecast · ${lvl.label}` : lvl.label}</Badge>
                    {a.acknowledged ? (
                      <span className="inline-flex items-center gap-1 text-[11.5px] text-ink-3">
                        <CheckCheck className="size-3.5" aria-hidden /> Acknowledged
                      </span>
                    ) : (
                      canAck && (
                        <Button size="sm" variant="ghost" busy={ack.isPending && ack.variables === a.alert_id} onClick={() => ack.mutate(a.alert_id)}>
                          Acknowledge
                        </Button>
                      )
                    )}
                  </div>
                </li>
              );
            })}
          </ul>
          {list.length > 12 && (
            <div className="border-t border-line px-4 py-2">
              <Button size="sm" variant="ghost" onClick={() => setShowAll((s) => !s)}>
                {showAll ? "Show fewer" : `Show all ${list.length}`}
              </Button>
            </div>
          )}
        </>
      )}
      {ack.isError && <ErrorState error={ack.error} compact className="m-3" />}
      <div className="space-y-2 border-t border-line px-4 py-2.5">
        <RequireRole role={["traffic_operator", "emergency_operator"]} action="Acknowledging an alert">
          <p className="text-[12px] text-ink-3">Acknowledging records that an operator has seen the alert. It does not change traffic or routing.</p>
        </RequireRole>
        <Notice tone="neutral">
          In recorded tests, forecast alerts warned of more congestion onsets than alerts from current readings alone, but they also raised more false alarms.
          Figures are under “Model quality and known limits”.
        </Notice>
      </div>
    </Panel>
  );
}
