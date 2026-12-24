/**
 * Page 2 — Intelligent Route Planner.
 * A traveller or operator picks two places and compares routes. The recommendation, its trade-off
 * against the fastest option, and how reliable the arrival time is are stated in plain words.
 * No GPS tracking and no turn-by-turn navigation: this is route comparison only.
 */

import { useMutation, useQuery } from "@tanstack/react-query";
import { ArrowDownUp, CheckCircle2, Crosshair, MapPinned, RefreshCw, Route as RouteIcon, ShieldAlert } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { ApiError, api } from "@/api/client";
import { useNetwork, useTraffic } from "@/api/queries";
import type { RouteCompareResponse, RouteMode, RouteOption, RouteResponse, Strategy } from "@/api/types";
import { PageHeader } from "@/components/PageHeader";
import { Badge, Button, Disclosure, EmptyState, ErrorState, KeyValue, Notice, Panel, ProvenanceTag, Segmented, cx } from "@/components/ui";
import { CONGESTION, MODE_INFO, STRATEGY_INFO, fmtDistance, fmtDuration, fmtNum, fmtPct, fmtTime } from "@/lib/format";
import { CongestionLegend, RoadMap, type MapMarker, type MapRoute, type RoadMapHandle } from "@/map/RoadMap";
import { useTrafficStyles } from "@/map/styles";
import { LocationSearch, type Place } from "./LocationSearch";

type Trip = { origin: Place; destination: Place; mode: RouteMode };

function heavyCount(explanation: string): number | null {
  const m = explanation.match(/(\d+) heavily congested segment/);
  return m ? Number(m[1]) : null;
}

function plainExplanation(r: RouteOption, i: number, res: RouteResponse, fastestIdx: number, mode: RouteMode): string {
  const parts: string[] = [];
  const isRec = i === res.recommended_index;
  const extraMin = (r.eta_s - res.routes[fastestIdx].eta_s) / 60;
  if (isRec) {
    if (mode === "cooperative") {
      parts.push(
        i === fastestIdx
          ? "Recommended. It is also your fastest option, and it adds the least expected delay for other drivers."
          : `Recommended because it spreads traffic more evenly: it adds the least expected delay for other drivers while taking ${fmtNum(extraMin, 1)} min longer than your fastest option (within the 15 % limit).`,
      );
    } else if (mode === "balanced") {
      parts.push(i === fastestIdx ? "Recommended. It is also the quickest, and avoids roads that are about to fill up where it can." : "Recommended: nearly as fast, while avoiding roads forecast to fill up.");
    } else {
      parts.push("Recommended: the quickest trip using the traffic forecast for the coming minutes.");
    }
  } else if (i === fastestIdx) {
    parts.push("Your fastest option by forecast travel time.");
  } else {
    parts.push(`${fmtNum(Math.max(0, extraMin), 1)} min slower than the fastest, using different roads.`);
  }
  const heavy = heavyCount(r.explanation);
  if (heavy) parts.push(`Passes ${heavy} heavily congested segment${heavy === 1 ? "" : "s"}.`);
  return parts.join(" ");
}

function reliabilityText(rel: string | null | undefined): { tone: "good" | "caution" | "unknown"; label: string } {
  if (rel === "high") return { tone: "good", label: "Arrival time reliable" };
  if (rel === "medium") return { tone: "caution", label: "Arrival time may vary" };
  if (rel === "low") return { tone: "caution", label: "Arrival time uncertain" };
  return { tone: "unknown", label: "Reliability not rated" };
}

function describeRouteError(err: unknown): { title: string; body: string } | null {
  if (!(err instanceof ApiError)) return null;
  const role = typeof err.details.role === "string" ? (err.details.role === "origin" ? "The start point" : "The destination") : "A point";
  if (err.code === "OUT_OF_COVERAGE") {
    return {
      title: "Outside the area TransitIQ models",
      body: `${role} is too far from a road of the simulated network (more than 400 m) or outside the study area around Farmgate, Karwan Bazar and Tejgaon. Choose a point closer to a coloured road.`,
    };
  }
  if (err.code === "NO_ROUTE" || err.status === 404) {
    return { title: "No legal route found", body: `${err.message} Closures and turn restrictions can disconnect a trip. Try a nearby point or clear an incident.` };
  }
  return null;
}

export default function RoutePlanner() {
  const network = useNetwork();
  const traffic = useTraffic();
  const styles = useTrafficStyles(traffic.data?.edges);
  const mapRef = useRef<RoadMapHandle>(null);

  const [origin, setOrigin] = useState<Place | null>(null);
  const [destination, setDestination] = useState<Place | null>(null);
  const [mode, setMode] = useState<RouteMode>("balanced");
  const [picking, setPicking] = useState<"origin" | "destination" | null>(null);
  const [selected, setSelected] = useState(0);
  const [trip, setTrip] = useState<Trip | null>(null);

  const routes = useMutation({
    mutationFn: (t: Trip) =>
      api<RouteResponse>("/routes", {
        method: "POST",
        body: { origin: { lat: t.origin.lat, lon: t.origin.lon }, destination: { lat: t.destination.lat, lon: t.destination.lon }, mode: t.mode, alternatives: 3 },
        timeoutMs: 45_000,
      }),
    onSuccess: (res) => {
      const idx = res.recommended_index ?? 0;
      setSelected(idx);
      const all = res.routes.flatMap((r) => r.geometry.coordinates);
      if (all.length) window.setTimeout(() => mapRef.current?.fitTo(all, 70), 50);
    },
  });

  const compare = useMutation({
    mutationFn: (t: Trip) =>
      api<RouteCompareResponse>("/routes/compare", {
        method: "POST",
        body: { origin: { lat: t.origin.lat, lon: t.origin.lon }, destination: { lat: t.destination.lat, lon: t.destination.lon } },
        timeoutMs: 60_000,
      }),
  });

  const eta = useQuery({
    queryKey: ["artifact", "engineering", "eta_evaluation.json"],
    queryFn: ({ signal }) => api<{ with_prediction_service?: EtaEvaluation }>("/evaluation/artifacts/engineering/eta_evaluation.json", { signal }),
    staleTime: Infinity,
    enabled: routes.isSuccess,
  });

  function placeFromMap(p: { lon: number; lat: number }): Place {
    return { ...p, kind: "map", label: `Point on map (${p.lat.toFixed(4)}, ${p.lon.toFixed(4)})` };
  }

  function onMapClick(p: { lon: number; lat: number }) {
    const target = picking ?? (!origin ? "origin" : !destination ? "destination" : null);
    if (!target) return;
    if (target === "origin") setOrigin(placeFromMap(p));
    else setDestination(placeFromMap(p));
    setPicking(null);
  }

  function run(m = mode) {
    if (!origin || !destination) return;
    const t = { origin, destination, mode: m };
    setTrip(t);
    compare.reset();
    routes.mutate(t);
  }

  const res = routes.data;
  const fastestIdx = useMemo(() => {
    if (!res?.routes.length) return 0;
    return res.routes.reduce((best, r, i) => (r.eta_s < res.routes[best].eta_s ? i : best), 0);
  }, [res]);

  const mapRoutes: MapRoute[] = useMemo(() => {
    if (!res) return [];
    return res.routes.map((r, i) => ({ id: `r${i}`, geometry: r.geometry, kind: i === selected ? "selected" : "alternative" }));
  }, [res, selected]);

  const markers: MapMarker[] = useMemo(() => {
    const out: MapMarker[] = [];
    if (origin) out.push({ id: "origin", lon: origin.lon, lat: origin.lat, kind: "origin", label: "Start" });
    if (destination) out.push({ id: "destination", lon: destination.lon, lat: destination.lat, kind: "destination", label: "Destination" });
    const r = res?.routes[selected];
    if (r && r.geometry.coordinates.length > 1) {
      const a = r.geometry.coordinates[0];
      const b = r.geometry.coordinates[r.geometry.coordinates.length - 1];
      out.push({ id: "snap-o", lon: a[0], lat: a[1], kind: "point", label: "Route starts here" });
      out.push({ id: "snap-d", lon: b[0], lat: b[1], kind: "point", label: "Route ends here" });
    }
    return out;
  }, [origin, destination, res, selected]);

  const snapping = res?.snapping as { origin_snap_m?: number; destination_snap_m?: number } | null | undefined;
  const routeError = routes.isError ? describeRouteError(routes.error) : null;
  const tripChanged = trip && (trip.origin !== origin || trip.destination !== destination || trip.mode !== mode);

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Route Planner"
        lead="Compare routes for one trip. TransitIQ recommends a route using the traffic forecast, and can balance your trip time against congestion for everyone."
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
                Choose a start and a destination by searching a named road or hospital, or by clicking the map. Then choose a preference and press{" "}
                <strong>Find routes</strong>. Points are moved to the nearest road of the simulated network (up to 400 m away).
              </p>
              <p>
                <strong>Fastest</strong> gives the quickest trip for you. <strong>Balanced</strong> stays nearly as fast while avoiding roads forecast to fill
                up. <strong>Cooperative</strong> may take slightly longer, but helps avoid concentrating too many vehicles on the same road. It never
                recommends a route more than 15 % longer than your fastest option.
              </p>
              <p>
                Travel times use the replayed <strong>synthetic</strong> traffic and the 15-minute forecast. The range shown with each arrival time includes the
                known error of the travel-time model. This page compares routes. It does not track your position or give turn-by-turn directions.
              </p>
            </>
          ),
        }}
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel="Route map"
            className="absolute inset-0"
            network={network.data}
            styles={styles}
            routes={mapRoutes}
            markers={markers}
            picking={Boolean(picking) || !origin || !destination}
            onMapClick={onMapClick}
            onRoadClick={(id) => {
              const f = network.data?.features.find((x) => x.properties.road_id === id);
              if (!f) return;
              const c = f.geometry.coordinates[Math.floor(f.geometry.coordinates.length / 2)];
              onMapClick({ lon: c[0], lat: c[1] });
            }}
            legend={<CongestionLegend compact />}
            overlay={
              picking || !origin || !destination ? (
                <div className="pointer-events-none absolute top-3 left-3 z-10 rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-1.5 text-[12.5px] text-ink-2 shadow-sm">
                  <Crosshair className="mr-1.5 inline size-3.5 align-[-2px] text-accent" aria-hidden />
                  Click the map to set the {(picking ?? (!origin ? "origin" : "destination")) === "origin" ? "start point" : "destination"}
                </div>
              ) : null
            }
          />
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[400px] lg:border-l">
          <Panel>
            <div className="space-y-3 px-4 py-3">
              <div className="space-y-2">
                <LocationSearch id="origin" label="From" value={origin} onSelect={setOrigin} onClear={() => setOrigin(null)} />
                <div className="flex items-center justify-between">
                  <Button size="sm" variant="ghost" icon={<MapPinned className="size-3.5" />} onClick={() => setPicking(picking === "origin" ? null : "origin")} aria-pressed={picking === "origin"}>
                    {picking === "origin" ? "Click the map…" : "Pick start on map"}
                  </Button>
                  <Button
                    size="sm"
                    variant="ghost"
                    icon={<ArrowDownUp className="size-3.5" />}
                    disabled={!origin && !destination}
                    onClick={() => {
                      setOrigin(destination);
                      setDestination(origin);
                    }}
                  >
                    Swap
                  </Button>
                </div>
                <LocationSearch id="destination" label="To" value={destination} onSelect={setDestination} onClear={() => setDestination(null)} />
                <Button size="sm" variant="ghost" icon={<MapPinned className="size-3.5" />} onClick={() => setPicking(picking === "destination" ? null : "destination")} aria-pressed={picking === "destination"}>
                  {picking === "destination" ? "Click the map…" : "Pick destination on map"}
                </Button>
              </div>

              <div>
                <div className="mb-1 text-[12.5px] font-medium text-ink-2">Preference</div>
                <Segmented<RouteMode>
                  label="Route preference"
                  value={mode}
                  onChange={setMode}
                  options={(Object.keys(MODE_INFO) as RouteMode[]).map((m) => ({ value: m, label: MODE_INFO[m].label, title: MODE_INFO[m].plain }))}
                />
                <p className="mt-1.5 text-[12px] text-ink-3">{MODE_INFO[mode].plain}</p>
              </div>

              <div className="flex items-center gap-2">
                <Button variant="primary" icon={<RouteIcon className="size-4" />} disabled={!origin || !destination} busy={routes.isPending} onClick={() => run()}>
                  Find routes
                </Button>
                {res && !tripChanged && (
                  <Button variant="ghost" size="sm" icon={<RefreshCw className="size-3.5" />} onClick={() => run()} disabled={routes.isPending} title="Ask again with the latest traffic, incidents and closures">
                    Recheck with latest traffic
                  </Button>
                )}
              </div>
              {tripChanged && res && <p className="text-[12px] text-caution">The trip or preference changed. Press Find routes to update.</p>}
            </div>
          </Panel>

          {routes.isError &&
            (routeError ? (
              <Notice tone="bad" title={routeError.title} icon={<ShieldAlert className="size-4" />}>
                {routeError.body}
              </Notice>
            ) : (
              <ErrorState error={routes.error} onRetry={() => run()} />
            ))}

          {!res && !routes.isPending && !routes.isError && (
            <Panel>
              <EmptyState
                icon={<RouteIcon className="size-5" />}
                title="Choose a start and a destination"
                body="Search for a named road or hospital, or click the map. Routes are compared only when you press Find routes."
              />
            </Panel>
          )}

          {res && (
            <>
              {res.reason && res.routes.length === 0 && (
                <Notice tone="bad" title="No route available">
                  {res.reason}
                </Notice>
              )}
              {res.stale && (
                <Notice tone="caution" title="Traffic data is not current">
                  The traffic state used for these routes is older than usual ({fmtTime(res.as_of)}). Arrival times may be less accurate.
                </Notice>
              )}
              {res.fairness_fallback && (
                <Notice tone="caution" title="Fairness limit could not be applied">
                  No cooperative route stayed within 15 % of your fastest option, so the recommendation falls back to the fastest route.
                </Notice>
              )}

              <Panel>
                <div className="flex items-center justify-between border-b border-line px-4 py-2.5">
                  <h2 className="text-[13.5px] font-semibold">
                    {res.routes.length} route{res.routes.length === 1 ? "" : "s"} found
                  </h2>
                  <span className="text-[11.5px] text-ink-3">replay time {fmtTime(res.as_of)}</span>
                </div>
                <ul className="divide-y divide-line" role="listbox" aria-label="Routes">
                  {res.routes.map((r, i) => (
                    <RouteCard
                      key={i}
                      r={r}
                      selected={i === selected}
                      recommended={i === res.recommended_index}
                      fastest={i === fastestIdx}
                      explanation={plainExplanation(r, i, res, fastestIdx, trip?.mode ?? mode)}
                      onSelect={() => {
                        setSelected(i);
                        mapRef.current?.fitTo(r.geometry.coordinates, 70);
                      }}
                    />
                  ))}
                </ul>
                {snapping && (snapping.origin_snap_m != null || snapping.destination_snap_m != null) && (
                  <p className="border-t border-line px-4 py-2 text-[12px] text-ink-3">
                    Points were moved to the nearest road of the simulated network: start {fmtDistance(snapping.origin_snap_m)}, destination{" "}
                    {fmtDistance(snapping.destination_snap_m)}. Blue dots mark where the route begins and ends.
                  </p>
                )}
                <Disclosure summary="Technical detail and limitations">
                  <KeyValue
                    className="mb-3"
                    rows={[
                      ["Strategy used", res.strategy ? `${res.strategy} — ${STRATEGY_INFO[res.strategy]?.name ?? ""}` : "—"],
                      ["Cost basis", res.cost_basis ?? "—"],
                      ["Forecast model", res.prediction_model ?? "—"],
                      ["Time basis", res.time_basis ?? "—"],
                      ["Dataset", res.dataset_version ?? "—"],
                    ]}
                  />
                  {res.routes[selected] && (
                    <p className="mb-2 text-[12px] text-ink-3">
                      <span className="font-medium text-ink-2">Server explanation for the selected route:</span> {res.routes[selected].explanation}
                    </p>
                  )}
                  <EtaEvidence data={eta.data?.with_prediction_service} loading={eta.isLoading} />
                  {res.limitations && res.limitations.length > 0 && (
                    <ul className="mt-2 list-disc space-y-1 pl-4 text-[12px]">
                      {res.limitations.map((l) => (
                        <li key={l}>{l}</li>
                      ))}
                    </ul>
                  )}
                </Disclosure>
              </Panel>

              <Panel>
                <div className="px-4 py-3">
                  <h2 className="text-[13.5px] font-semibold">Advanced: compare strategies A–F</h2>
                  <p className="mt-0.5 text-[12px] text-ink-3">
                    The six routing strategies studied in TransitIQ, for this one trip. For a single trip several strategies often choose the same road;
                    their differences appear when many drivers follow the same advice (see the Digital Twin).
                  </p>
                  <Button size="sm" className="mt-2" busy={compare.isPending} onClick={() => trip && compare.mutate(trip)} disabled={!trip}>
                    Compare all six
                  </Button>
                </div>
                {compare.isError && <ErrorState error={compare.error} onRetry={() => trip && compare.mutate(trip)} compact className="mx-4 mb-3" />}
                {compare.data && <CompareTable data={compare.data} />}
              </Panel>
            </>
          )}
        </aside>
      </div>
    </div>
  );
}

function RouteCard({
  r,
  selected,
  recommended,
  fastest,
  explanation,
  onSelect,
}: {
  r: RouteOption;
  selected: boolean;
  recommended: boolean;
  fastest: boolean;
  explanation: string;
  onSelect: () => void;
}) {
  const rel = reliabilityText(r.reliability);
  const worst = r.max_predicted_congestion;
  const worstInfo = worst != null ? CONGESTION[worst as keyof typeof CONGESTION] : null;
  return (
    <li role="option" aria-selected={selected}>
      <button type="button" onClick={onSelect} className={cx("block w-full px-4 py-3 text-left hover:bg-surface-2", selected && "bg-route-soft/60")}>
        <div className="flex flex-wrap items-center gap-1.5">
          <span className={cx("inline-block h-[3px] w-5 rounded-full", selected ? "bg-route" : "border-t-2 border-dashed border-[#6f8fcf] bg-transparent")} aria-hidden />
          {recommended && <Badge tone="route">Recommended</Badge>}
          {fastest && <Badge tone="neutral">Fastest</Badge>}
          {r.legal === false && <Badge tone="bad">Breaks a turn rule</Badge>}
        </div>
        <div className="mt-1.5 flex items-baseline gap-2">
          <span className="num text-[20px] font-semibold text-ink">{fmtDuration(r.eta_s)}</span>
          {r.eta_low_s != null && r.eta_high_s != null && (
            <span className="num text-[12px] text-ink-3">
              likely {fmtDuration(r.eta_low_s)}–{fmtDuration(r.eta_high_s)}
            </span>
          )}
          <span className="num ml-auto text-[12.5px] text-ink-2">{fmtDistance(r.distance_m)}</span>
        </div>
        <p className="mt-1 text-[12.5px] text-ink-2">{explanation}</p>
        <div className="mt-1.5 flex flex-wrap gap-1.5">
          <Badge tone={rel.tone}>{rel.label}</Badge>
          {r.predicted_detour_pct > 0.5 && <Badge tone="neutral">{fmtPct(r.predicted_detour_pct, 0, true)} vs fastest</Badge>}
          {worstInfo && worst! >= 2 && <Badge tone={worst! >= 3 ? "bad" : "caution"}>Worst: {worstInfo.label.toLowerCase()}</Badge>}
          {r.legal !== false && (
            <span className="inline-flex items-center gap-1 text-[11.5px] text-ink-3">
              <CheckCircle2 className="size-3.5 text-good" aria-hidden /> Respects turn rules and closures
            </span>
          )}
        </div>
      </button>
    </li>
  );
}

function CompareTable({ data }: { data: RouteCompareResponse }) {
  const rows = (["A", "B", "C", "D", "E", "F"] as Strategy[])
    .map((s) => {
      const res = data.strategies[s];
      const r = res && res.routes.length ? res.routes[res.recommended_index ?? 0] : null;
      return { s, res, r };
    })
    .filter((x) => x.res);
  const fastest = Math.min(...rows.map((x) => x.r?.eta_s ?? Infinity));
  return (
    <div className="overflow-x-auto border-t border-line">
      <table className="w-full text-[12.5px]">
        <caption className="sr-only">Route chosen by each strategy for this trip</caption>
        <thead>
          <tr className="text-left text-ink-3">
            <th scope="col" className="px-4 py-2 font-medium">
              Strategy
            </th>
            <th scope="col" className="px-2 py-2 text-right font-medium">
              Time
            </th>
            <th scope="col" className="px-2 py-2 text-right font-medium">
              Distance
            </th>
            <th scope="col" className="px-4 py-2 text-right font-medium" title="Expected extra delay this trip adds for everyone, including other drivers">
              Network cost
            </th>
          </tr>
        </thead>
        <tbody className="divide-y divide-line">
          {rows.map(({ s, res, r }) => (
            <tr key={s} className={s === "F" ? "bg-accent-soft/40" : undefined}>
              <th scope="row" className="px-4 py-2 text-left font-normal">
                <span className="font-medium text-ink">
                  {s} · {STRATEGY_INFO[s].name}
                </span>
                <span className="block text-[11.5px] text-ink-3">{STRATEGY_INFO[s].plain}</span>
              </th>
              {r ? (
                <>
                  <td className="num px-2 py-2 text-right">
                    {fmtDuration(r.eta_s)}
                    {r.eta_s > fastest + 1 && <span className="block text-[11px] text-ink-3">+{fmtDuration(r.eta_s - fastest)}</span>}
                  </td>
                  <td className="num px-2 py-2 text-right">{fmtDistance(r.distance_m)}</td>
                  <td className="num px-4 py-2 text-right">{r.marginal_network_cost_s != null ? fmtDuration(r.marginal_network_cost_s) : "—"}</td>
                </>
              ) : (
                <td colSpan={3} className="px-4 py-2 text-right text-ink-3">
                  {res?.reason ?? "No route"}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="px-4 py-2 text-[11.5px] text-ink-3">
        In the network experiments (many drivers, synthetic data), shortest-distance routing (A) increased total travel time compared with today’s behaviour,
        while forecast-based strategies reduced it. Details are on the Analytics &amp; Research page.
      </p>
    </div>
  );
}

interface EtaStats {
  n: number;
  bias_pct: number;
  mae_s: number;
  band_coverage: number;
}
interface EtaEvaluation {
  sample?: { trips?: number; od_pairs?: number; test_days?: number[] };
  test?: { overall?: EtaStats; by_queue_trend_sim?: Record<string, EtaStats> };
}

function EtaEvidence({ data, loading }: { data: EtaEvaluation | undefined; loading: boolean }) {
  if (loading) return <p className="text-[12px] text-ink-3">Loading arrival-time accuracy…</p>;
  const o = data?.test?.overall;
  if (!o) return null;
  const growing = data?.test?.by_queue_trend_sim?.queue_growing;
  return (
    <div className="rounded-[var(--radius-md)] border border-line bg-surface-2 px-3 py-2 text-[12px]">
      <div className="mb-1 flex items-center justify-between">
        <span className="font-medium text-ink-2">How accurate are these arrival times?</span>
        <ProvenanceTag kind="recorded" />
      </div>
      <p>
        Checked against the simulator on {fmtNum(o.n, 0)} test trips ({data?.sample?.od_pairs ?? "—"} origin–destination pairs, held-out days): average error{" "}
        {fmtDuration(o.mae_s)}, overall bias {fmtPct(o.bias_pct, 1, true)}, and the shown range contained the simulated arrival time in{" "}
        {fmtPct(o.band_coverage * 100, 1)} of trips.
        {growing && (
          <>
            {" "}
            While queues are growing the range is met less often ({fmtPct(growing.band_coverage * 100, 1)}) and estimates run{" "}
            {fmtPct(Math.abs(growing.bias_pct), 1)} too {growing.bias_pct < 0 ? "low" : "high"}.
          </>
        )}{" "}
        Synthetic data only; no real-world arrival-time accuracy is claimed.
      </p>
    </div>
  );
}
