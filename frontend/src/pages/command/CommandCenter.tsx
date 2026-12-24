/**
 * Page 1 — Traffic Command Center.
 * One screen for an operations officer: what is happening, where, what needs attention first,
 * and how fresh and reliable the information is.
 */

import { useQuery } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Construction, Gauge, Radio, TriangleAlert } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "@/api/client";
import { useAlerts, useIncidents, useNetwork, useReplayClock, useTraffic, useTrafficSummary } from "@/api/queries";
import type { CongestionAlert } from "@/api/types";
import { PageHeader } from "@/components/PageHeader";
import { RoadDetail } from "@/components/RoadDetail";
import { ReplayControls } from "@/components/ReplayControls";
import { Badge, EmptyState, ErrorState, LevelMark, Loading, Panel, ProvenanceTag, Stat, cx } from "@/components/ui";
import { ALERT_LEVEL, CONGESTION, fmtDateTime, fmtNum, fmtTime, plural, roadName } from "@/lib/format";
import { CongestionLegend, RoadMap, type MapMarker, type RoadMapHandle } from "@/map/RoadMap";
import { roadMidpoint, useRoadIndex, useTrafficStyles } from "@/map/styles";

interface HealthTrend {
  current: { congested_edges: number; observed: number; missing: number; stale: number; closed: number; mean_observed_speed_kph: number | null };
  trend_last_hour: { timestamp: string; congested_edges: number; mean_speed_kph: number | null }[];
}

export default function CommandCenter() {
  const network = useNetwork();
  const traffic = useTraffic();
  const summary = useTrafficSummary();
  const alerts = useAlerts();
  const incidents = useIncidents("active");
  const replay = useReplayClock();
  const health = useQuery({
    queryKey: ["analytics", "network-health"],
    queryFn: ({ signal }) => api<HealthTrend>("/analytics/network-health", { signal }),
    staleTime: 30_000,
  });
  const [selected, setSelected] = useState<string | null>(null);
  const mapRef = useRef<RoadMapHandle>(null);

  const roads = useRoadIndex(network.data);
  const styles = useTrafficStyles(traffic.data?.edges);
  const stateById = useMemo(() => new Map((traffic.data?.edges ?? []).map((e) => [e.road_id, e])), [traffic.data]);

  const sortedAlerts = useMemo(
    () =>
      [...(alerts.data ?? [])].sort(
        (a, b) => ALERT_LEVEL[b.level].rank - ALERT_LEVEL[a.level].rank || (a.kind === "current" ? -1 : 1) || a.horizon_min - b.horizon_min,
      ),
    [alerts.data],
  );

  const markers: MapMarker[] = useMemo(() => {
    const out: MapMarker[] = [];
    incidents.data?.items.forEach((i) => {
      const f = roads.get(i.road_id);
      if (f) {
        const [lon, lat] = roadMidpoint(f);
        out.push({ id: `inc:${i.incident_id}`, lon, lat, kind: i.closed ? "closure" : "incident" });
      }
    });
    return out;
  }, [incidents.data, roads]);

  const s = summary.data?.edges;
  const counts = summary.data?.congestion_level_counts;
  const heavy = (counts?.["heavy/severe"] ?? 0) + (counts?.standstill ?? 0);
  const trend = health.data?.trend_last_hour ?? [];
  const hourAgo = trend.length ? trend[0].congested_edges : null;
  const change = hourAgo != null && s ? s.congested_edges - hourAgo : null;
  const forecastAlerts = sortedAlerts.filter((a) => a.kind === "forecast").length;

  const headline = (() => {
    if (!s) return null;
    const parts: string[] = [];
    if (heavy > 0) parts.push(`${plural(heavy, "road segment")} ${heavy === 1 ? "is" : "are"} heavily congested or close to standstill`);
    else parts.push("No road segment is heavily congested");
    if (change != null && Math.abs(change) >= 3) parts.push(`congestion has ${change > 0 ? "grown" : "eased"} over the last hour`);
    let text = parts.join(", and ") + ".";
    if (forecastAlerts > 0) text += ` ${plural(forecastAlerts, "road")} may become congested within the next 30 minutes.`;
    if (s.closed > 0) text += ` ${plural(s.closed, "road")} ${s.closed === 1 ? "is" : "are"} closed and routes avoid ${s.closed === 1 ? "it" : "them"}.`;
    return text;
  })();

  function focusRoad(roadId: string) {
    setSelected(roadId);
    const f = roads.get(roadId);
    if (f) mapRef.current?.fitTo(f.geometry.coordinates, 160);
  }

  const selectedRoad = selected ? roads.get(selected) : undefined;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Command Center"
        lead="The condition of the simulated Dhaka road network at the current replay time, and what needs attention first."
        tags={
          <>
            <ProvenanceTag kind="replay" />
            <ProvenanceTag kind="geographic" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                The map shows the 517 road segments of the TransitIQ study area around Farmgate, Karwan Bazar and Tejgaon. Each segment is coloured by how its
                speed compares with free flow. A dashed grey line means there is no recent reading, which is not the same as free-flowing traffic.
              </p>
              <p>
                Traffic values replay the calibrated <strong>synthetic</strong> V2.1 history on a replay clock (shown at the top). They are not live
                measurements from Dhaka. Road geometry, names and facilities are real OpenStreetMap data.
              </p>
              <p>
                <strong>Needs attention</strong> lists current problems first, then forecast problems. Select one to see the road on the map with its recent
                history and a 15-minute forecast.
              </p>
            </>
          ),
        }}
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel="Traffic map of the study area"
            className="absolute inset-0"
            network={network.data}
            styles={styles}
            selectedRoadId={selected}
            markers={markers}
            onRoadClick={setSelected}
            onMarkerClick={(id) => {
              const inc = incidents.data?.items.find((i) => `inc:${i.incident_id}` === id);
              if (inc) focusRoad(inc.road_id);
            }}
            legend={<CongestionLegend />}
            overlay={
              (traffic.isError || network.isError) && (
                <div className="absolute inset-x-3 top-3 z-20 max-w-lg">
                  <ErrorState error={traffic.error ?? network.error} onRetry={() => (traffic.refetch(), network.refetch())} />
                </div>
              )
            }
          />
          {traffic.data?.stale && (
            <div className="absolute top-3 left-3 z-10 rounded-[var(--radius-md)] border border-caution/40 bg-caution-soft px-2.5 py-1.5 text-[12px] text-ink">
              Showing the last frame received ({fmtTime(traffic.data.as_of)}). It is {Math.round(traffic.data.data_age_s / 60)} min old.
            </div>
          )}
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[380px] lg:border-l">
          {/* network now */}
          <Panel>
            <div className="px-4 pt-3">
              <div className="flex items-center justify-between">
                <span className="eyebrow">Network now</span>
                <span className="num text-[11.5px] text-ink-3" title="Replay time of the synthetic history">
                  {replay.data ? fmtDateTime(replay.data.replay_time) : ""}
                </span>
              </div>
              {summary.isLoading ? (
                <Loading label="Reading the network" className="px-0 py-4" />
              ) : summary.isError ? (
                <ErrorState error={summary.error} onRetry={() => summary.refetch()} compact className="my-2" />
              ) : (
                <p className="mt-1.5 text-[13.5px] leading-snug text-ink">{headline}</p>
              )}
            </div>
            <div className="grid grid-cols-2 gap-x-4 gap-y-3 px-4 py-3">
              <Stat
                label="Congested segments"
                value={s ? fmtNum(s.congested_edges, 0) : "—"}
                unit={s ? `of ${s.edges}` : undefined}
                tone={heavy > 40 ? "bad" : heavy > 10 ? "caution" : "neutral"}
                hint={change != null ? `${change > 0 ? "+" : change < 0 ? "−" : "±"}${Math.abs(change)} vs an hour ago` : undefined}
              />
              <Stat
                label="Average speed"
                value={s?.mean_observed_speed_kph != null ? fmtNum(s.mean_observed_speed_kph, 0) : "—"}
                unit="km/h"
                hint="over roads with a reading"
              />
              <Stat label="Active incidents" value={incidents.data ? incidents.data.items.length : "—"} hint={s ? `${s.closed} closed segment${s.closed === 1 ? "" : "s"}` : undefined} />
              <Stat
                label="Roads without a reading"
                value={s ? s.missing + s.stale : "—"}
                hint="drawn dashed grey"
                tone={s && s.missing + s.stale > 25 ? "caution" : "neutral"}
              />
            </div>
            {counts && <LevelBar counts={counts} />}
          </Panel>

          {/* selected road */}
          {selectedRoad && (
            <Panel>
              <RoadDetail road={selectedRoad} state={stateById.get(selectedRoad.properties.road_id)} onClose={() => setSelected(null)} />
              <div className="flex flex-wrap gap-2 border-t border-line px-4 py-2.5 text-[12.5px]">
                <Link className="inline-flex items-center gap-1 text-accent hover:underline" to={`/impact?road=${encodeURIComponent(selectedRoad.properties.road_id)}`}>
                  Test a diversion from this road <ArrowRight className="size-3.5" />
                </Link>
                <Link className="inline-flex items-center gap-1 text-accent hover:underline" to={`/incidents?road=${encodeURIComponent(selectedRoad.properties.road_id)}`}>
                  Report an incident here <ArrowRight className="size-3.5" />
                </Link>
              </div>
            </Panel>
          )}

          {/* needs attention */}
          <Panel>
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <h2 className="text-[13.5px] font-semibold">Needs attention</h2>
              <Link to="/forecast#alerts" className="text-[12px] text-accent hover:underline">
                All alerts
              </Link>
            </div>
            {alerts.isLoading ? (
              <Loading label="Loading alerts" />
            ) : alerts.isError ? (
              <ErrorState error={alerts.error} onRetry={() => alerts.refetch()} compact className="m-3" />
            ) : sortedAlerts.length === 0 ? (
              <EmptyState title="No active alerts" body="No road is congested now or forecast to become congested in the next 30 minutes." />
            ) : (
              <ul className="divide-y divide-line">
                {sortedAlerts.slice(0, 8).map((a) => (
                  <AlertRow key={a.alert_id} alert={a} name={roadName(roads.get(a.road_id)?.properties)} active={a.road_id === selected} onSelect={() => focusRoad(a.road_id)} />
                ))}
                {sortedAlerts.length > 8 && <li className="px-4 py-2 text-[12px] text-ink-3">and {sortedAlerts.length - 8} more on the Traffic Forecast page</li>}
              </ul>
            )}
          </Panel>

          {/* incidents */}
          <Panel>
            <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
              <h2 className="text-[13.5px] font-semibold">Incidents and closures</h2>
              <Link to="/incidents" className="text-[12px] text-accent hover:underline">
                Manage
              </Link>
            </div>
            {incidents.isError ? (
              <ErrorState error={incidents.error} onRetry={() => incidents.refetch()} compact className="m-3" />
            ) : !incidents.data ? (
              <Loading label="Loading incidents" />
            ) : incidents.data.items.length === 0 ? (
              <EmptyState icon={<Construction className="size-5" />} title="No active incidents" body="Operators can add accidents, works or closures on the Incidents page." />
            ) : (
              <ul className="divide-y divide-line">
                {incidents.data.items.slice(0, 5).map((i) => (
                  <li key={i.incident_id}>
                    <button type="button" onClick={() => focusRoad(i.road_id)} className="flex w-full items-start gap-2.5 px-4 py-2.5 text-left hover:bg-surface-2">
                      <TriangleAlert className={cx("mt-0.5 size-4 shrink-0", i.closed ? "text-ink" : "text-caution")} aria-hidden />
                      <span className="min-w-0">
                        <span className="block truncate text-[13px] font-medium text-ink">{roadName(roads.get(i.road_id)?.properties)}</span>
                        <span className="block text-[12px] text-ink-3">
                          {i.closed ? "Closed" : `${Math.round((1 - i.capacity_multiplier) * 100)} % less capacity`} · until {fmtTime(i.end)}
                        </span>
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <ReplayControls />

          <p className="px-1 pb-2 text-[11.5px] leading-snug text-ink-3">
            <Radio className="mr-1 inline size-3.5 align-[-2px]" aria-hidden />
            Data as of replay time {fmtTime(traffic.data?.as_of)}. Readings come from the synthetic model, not road sensors in Dhaka.
          </p>
        </aside>
      </div>
    </div>
  );
}

function LevelBar({ counts }: { counts: Record<string, number> }) {
  const order: [string, number][] = [
    ["free", 0],
    ["light", 1],
    ["moderate", 2],
    ["heavy/severe", 3],
    ["standstill", 4],
    ["unknown", -1],
  ];
  const total = order.reduce((acc, [k]) => acc + (counts[k] ?? 0), 0) || 1;
  return (
    <div className="border-t border-line px-4 py-3">
      <div className="flex h-2.5 overflow-hidden rounded-[3px]" role="img" aria-label={order.map(([k]) => `${k}: ${counts[k] ?? 0}`).join(", ")}>
        {order.map(([k, l]) => (
          <span key={k} style={{ width: `${((counts[k] ?? 0) / total) * 100}%`, background: CONGESTION[l as 0].color }} />
        ))}
      </div>
      <ul className="mt-2 grid grid-cols-3 gap-x-2 gap-y-1 text-[11.5px] text-ink-2">
        {order.map(([k, l]) => (
          <li key={k} className="flex items-center gap-1.5">
            <LevelMark level={l} color={CONGESTION[l as 0].color} />
            <span className="truncate">{l === 0 ? "Free" : CONGESTION[l as 0].label}</span>
            <span className="num ml-auto text-ink-3">{counts[k] ?? 0}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function AlertRow({ alert, name, active, onSelect }: { alert: CongestionAlert; name: string; active: boolean; onSelect: () => void }) {
  const lvl = ALERT_LEVEL[alert.level];
  const forecast = alert.kind === "forecast";
  return (
    <li>
      <button type="button" onClick={onSelect} aria-pressed={active} className={cx("flex w-full items-start gap-2.5 px-4 py-2.5 text-left hover:bg-surface-2", active && "bg-accent-soft")}>
        {forecast ? <Gauge className="mt-0.5 size-4 shrink-0 text-caution" aria-hidden /> : <AlertTriangle className={cx("mt-0.5 size-4 shrink-0", lvl.tone === "bad" ? "text-bad" : "text-caution")} aria-hidden />}
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[13px] font-medium text-ink">{name}</span>
          <span className="block text-[12px] text-ink-3">
            {forecast ? `May become ${lvl.label.toLowerCase()} within ${alert.horizon_min} min` : alert.level === "closed" ? "Closed now" : `${lvl.label} congestion now`}
          </span>
        </span>
        <Badge tone={lvl.tone}>{forecast ? "Forecast" : lvl.label}</Badge>
      </button>
    </li>
  );
}
