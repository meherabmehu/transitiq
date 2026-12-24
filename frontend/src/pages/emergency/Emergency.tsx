/**
 * Page 6 — Emergency Response.
 * Find the hospitals that can be reached fastest over the road network from an emergency
 * location, and compare normal routing, emergency-aware routing and a simulated signal-priority
 * corridor — with the cost to other traffic shown next to the benefit.
 * TransitIQ does not dispatch vehicles, control signals or know hospital readiness.
 */

import { useMutation, useQuery } from "@tanstack/react-query";
import { Ambulance, Building2, Crosshair, Info, Siren } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/api/client";
import { useFacilities, useNetwork, useTraffic } from "@/api/queries";
import type { EmergencyResponse, EmergencyResult } from "@/api/types";
import { PageHeader } from "@/components/PageHeader";
import { RequireRole } from "@/components/RequireRole";
import { Badge, Button, Disclosure, EmptyState, ErrorState, KeyValue, Loading, Notice, Panel, ProvenanceTag, Segmented, cx } from "@/components/ui";
import { fmtDistance, fmtDuration, fmtNum, fmtPct, fmtTime } from "@/lib/format";
import { CongestionLegend, RoadMap, type MapMarker, type MapRoute, type RoadMapHandle } from "@/map/RoadMap";
import { useTrafficStyles } from "@/map/styles";
import { LocationSearch, type Place } from "../routes/LocationSearch";
import { RecordedEvidence } from "./RecordedEvidence";

interface FacilityRank {
  hospital_id: string;
  name: string | null;
  straight_line_m: number | null;
  reachable: boolean;
  eta_s: number | null;
  network_cost_s?: number | null;
  emergency_service_status?: string | null;
  selection_method?: string;
  reason?: string | null;
}
interface FacilitiesResponse {
  origin_node?: number;
  snap_distance_m?: number;
  facilities: FacilityRank[];
  accessible_hospitals?: number;
  osm_hospitals?: number;
  selection_method?: string;
  [k: string]: unknown;
}
interface DatasetCounts {
  requests: number;
  by_reachability: Record<string, number>;
  by_vehicle?: Record<string, number>;
  note?: string;
}

const VEHICLES = [
  { value: "ambulance", label: "Ambulance" },
  { value: "fire_service", label: "Fire service" },
  { value: "rescue_vehicle", label: "Rescue" },
] as const;
type Vehicle = (typeof VEHICLES)[number]["value"];

export const STRATEGY_LABEL: Record<string, { name: string; plain: string }> = {
  E1: { name: "Normal routing", plain: "The route an ordinary driver would take on current travel times." },
  E2: { name: "Emergency-aware routing", plain: "Fastest path for the emergency vehicle on current times, avoiding closures; re-planned as traffic changes." },
  E3: {
    name: "Simulated signal priority",
    plain: "Emergency-aware routing plus a simulated green corridor at signalised junctions. No real signal is controlled.",
  },
};

export default function Emergency() {
  const network = useNetwork();
  const traffic = useTraffic();
  const styles = useTrafficStyles(traffic.data?.edges);
  const facilities = useFacilities(true);
  const mapRef = useRef<RoadMapHandle>(null);

  const [origin, setOrigin] = useState<Place | null>(null);
  const [vehicle, setVehicle] = useState<Vehicle>("ambulance");
  const [hospitalId, setHospitalId] = useState<string | null>(null);
  const [shown, setShown] = useState<"E1" | "E2" | "E3">("E3");

  const dataset = useQuery({
    queryKey: ["emergency", "dataset"],
    queryFn: ({ signal }) => api<DatasetCounts>("/emergency/dataset", { signal }),
    staleTime: Infinity,
  });

  const ranking = useQuery({
    queryKey: ["emergency", "facilities", origin?.lat, origin?.lon],
    queryFn: ({ signal }) => api<FacilitiesResponse>("/emergency/facilities", { params: { lat: origin!.lat, lon: origin!.lon, limit: 5 }, signal, timeoutMs: 45_000 }),
    enabled: Boolean(origin),
    staleTime: 30_000,
  });

  const request = useMutation({
    mutationFn: (body: { origin: { lat: number; lon: number }; hospital_id?: string; vehicle_class: Vehicle; strategies: string[] }) =>
      api<EmergencyResponse>("/emergency/requests", { method: "POST", body, timeoutMs: 60_000 }),
    onSuccess: (res) => {
      const coords = res.results.flatMap((r) => r.geometry?.coordinates ?? []);
      if (coords.length) window.setTimeout(() => mapRef.current?.fitTo(coords, 80), 50);
    },
  });

  // default to the fastest reachable hospital once the ranking arrives
  useEffect(() => {
    const first = ranking.data?.facilities.find((f) => f.reachable);
    setHospitalId(first ? first.hospital_id : null);
    request.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ranking.data]);

  const facilityName = useMemo(() => {
    const m = new Map<string, string>();
    facilities.data?.features.forEach((f) => {
      const id = f.properties.hospital_id as string | undefined;
      const name = (f.properties.name ?? f.properties.name_en ?? f.properties.name_bn) as string | null | undefined;
      if (id) m.set(id, name || `Hospital ${id} (unnamed in OpenStreetMap)`);
    });
    return m;
  }, [facilities.data]);

  const nameOf = (id: string | null | undefined, fallback?: string | null) => (id ? fallback || facilityName.get(id) || `Hospital ${id}` : "—");

  const markers: MapMarker[] = useMemo(() => {
    const ranked = new Set(ranking.data?.facilities.map((f) => f.hospital_id) ?? []);
    const out: MapMarker[] = [];
    facilities.data?.features.forEach((f) => {
      const id = f.properties.hospital_id as string | undefined;
      if (!id) return;
      const strong = id === hospitalId || ranked.has(id) || !origin;
      out.push({ id: `h:${id}`, lon: f.geometry.coordinates[0], lat: f.geometry.coordinates[1], kind: strong ? "hospital" : "hospital-muted", label: facilityName.get(id) });
    });
    if (origin) out.push({ id: "origin", lon: origin.lon, lat: origin.lat, kind: "origin", label: "Emergency location" });
    return out;
  }, [facilities.data, ranking.data, hospitalId, origin, facilityName]);

  const res = request.data;
  const mapRoutes: MapRoute[] = useMemo(() => {
    if (!res) return [];
    const out: MapRoute[] = [];
    res.results.forEach((r) => {
      if (!r.geometry || r.strategy === shown) return;
      out.push({ id: r.strategy, geometry: r.geometry, kind: "muted" });
    });
    const main = res.results.find((r) => r.strategy === shown);
    if (main?.geometry) out.push({ id: main.strategy, geometry: main.geometry, kind: "emergency" });
    return out;
  }, [res, shown]);

  const ranked = ranking.data?.facilities ?? [];
  const reachableCount = ranked.filter((f) => f.reachable).length;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Emergency Response"
        lead="Find the hospitals reachable fastest over the road network, and compare emergency routing with and without a simulated signal-priority corridor."
        tags={
          <>
            <ProvenanceTag kind="geographic" />
            <ProvenanceTag kind="simulation" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                Click the map (or search a road) to set an emergency location. TransitIQ searches the road network exactly and lists the hospitals that can be
                reached fastest, using current travel times. Hospital locations are real OpenStreetMap data; only the {facilities.data?.features.length ?? 90}{" "}
                hospitals with a usable road access are used.
              </p>
              <p>
                An emergency operator can then compare three ways of routing the vehicle: <strong>normal routing</strong> (what an ordinary driver would
                do), <strong>emergency-aware routing</strong>, and <strong>simulated signal priority</strong> — a modelled green corridor at signalised
                junctions. Signal priority saves time for the emergency vehicle but delays other traffic; both are shown.
              </p>
              <p>
                TransitIQ does not dispatch ambulances, does not control real traffic signals, and does not know hospital bed availability or readiness.
                Travel times come from the replayed <strong>synthetic</strong> traffic and are not guarantees.
              </p>
            </>
          ),
        }}
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel="Emergency map with hospitals"
            className="absolute inset-0"
            network={network.data}
            styles={styles}
            routes={mapRoutes}
            markers={markers}
            picking
            interactiveRoads={false}
            onMapClick={(p) => setOrigin({ ...p, kind: "map", label: `Point on map (${p.lat.toFixed(4)}, ${p.lon.toFixed(4)})` })}
            legend={
              <div className="space-y-2">
                <div className="rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-2 text-[11.5px] text-ink-2 shadow-sm">
                  <div className="flex items-center gap-2">
                    <span className="inline-block size-3 rounded-full border-[2.5px] border-[#c62828] bg-white" aria-hidden /> Hospital with road access
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <span className="inline-block h-[4px] w-5 rounded-full bg-[#c62828]" aria-hidden /> Emergency route shown
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    <span className="inline-block w-5 border-t-[3px] border-dashed border-[#9aa3ad]" aria-hidden /> Other strategies
                  </div>
                </div>
                <CongestionLegend compact />
              </div>
            }
            overlay={
              !origin ? (
                <div className="pointer-events-none absolute top-3 left-3 z-10 rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-1.5 text-[12.5px] text-ink-2 shadow-sm">
                  <Crosshair className="mr-1.5 inline size-3.5 align-[-2px] text-accent" aria-hidden />
                  Click the map to set the emergency location
                </div>
              ) : null
            }
          />
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[400px] lg:border-l">
          <Panel>
            <div className="space-y-3 px-4 py-3">
              <LocationSearch id="emergency-origin" label="Emergency location" value={origin} onSelect={setOrigin} onClear={() => setOrigin(null)} placeholder="Search a road, or click the map" />
              <div>
                <div className="mb-1 text-[12.5px] font-medium text-ink-2">Vehicle</div>
                <Segmented<Vehicle> label="Emergency vehicle type" value={vehicle} onChange={setVehicle} options={VEHICLES.map((v) => ({ value: v.value, label: v.label }))} />
                {vehicle === "fire_service" && <p className="mt-1 text-[12px] text-ink-3">Fire engines use larger roads only (trunk to tertiary).</p>}
              </div>
            </div>
          </Panel>

          {/* hospital ranking */}
          <Panel>
            <div className="border-b border-line px-4 py-2.5">
              <h2 className="text-[13.5px] font-semibold">Nearest reachable hospitals</h2>
              <p className="text-[12px] text-ink-3">By network travel time now (exact search over the road network), not straight-line distance.</p>
            </div>
            {!origin ? (
              <EmptyState icon={<Building2 className="size-5" />} title="Set an emergency location" body="Click the map or search for a road to rank the hospitals that can be reached." />
            ) : ranking.isLoading ? (
              <Loading label="Searching the road network" />
            ) : ranking.isError ? (
              <ErrorState error={ranking.error} onRetry={() => ranking.refetch()} compact className="m-3" />
            ) : ranked.length === 0 || reachableCount === 0 ? (
              <EmptyState
                title="No hospital can be reached"
                body="Closures or the road network leave no open route from this point to a hospital with road access. Try a nearby point, or check the Incidents page."
              />
            ) : (
              <>
                <ul className="divide-y divide-line" role="radiogroup" aria-label="Destination hospital">
                  {ranked.map((f, i) => (
                    <li key={f.hospital_id}>
                      <button
                        type="button"
                        role="radio"
                        aria-checked={f.hospital_id === hospitalId}
                        disabled={!f.reachable}
                        onClick={() => {
                          setHospitalId(f.hospital_id);
                          request.reset();
                        }}
                        className={cx("flex w-full items-start gap-3 px-4 py-2.5 text-left hover:bg-surface-2 disabled:opacity-60", f.hospital_id === hospitalId && "bg-accent-soft")}
                      >
                        <span className="num mt-0.5 w-4 text-[12px] text-ink-3">{i + 1}</span>
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-[13px] font-medium text-ink">{nameOf(f.hospital_id, f.name)}</span>
                          <span className="block text-[12px] text-ink-3">
                            {f.reachable ? `${fmtDuration(f.eta_s)} by road` : f.reason ?? "Not reachable on open roads"}
                            {f.straight_line_m != null && ` · ${fmtDistance(f.straight_line_m)} straight line`}
                          </span>
                        </span>
                        {f.reachable ? <Badge tone="good">Reachable</Badge> : <Badge tone="bad">Unreachable</Badge>}
                      </button>
                    </li>
                  ))}
                </ul>
                <p className="border-t border-line px-4 py-2 text-[11.5px] text-ink-3">
                  Emergency service status in OpenStreetMap is {ranked[0]?.emergency_service_status ?? "unknown"} for most hospitals. Bed availability and
                  readiness are not known to TransitIQ.
                  {ranking.data?.snap_distance_m != null && ` The location was moved ${fmtDistance(ranking.data.snap_distance_m)} to the nearest road.`}
                </p>
              </>
            )}
          </Panel>

          {/* E1/E2/E3 */}
          {origin && reachableCount > 0 && (
            <Panel>
              <div className="border-b border-line px-4 py-2.5">
                <h2 className="text-[13.5px] font-semibold">Compare emergency routing</h2>
                <p className="text-[12px] text-ink-3">Normal routing, emergency-aware routing and a simulated signal-priority corridor to {nameOf(hospitalId)}.</p>
              </div>
              <div className="px-4 py-3">
                <RequireRole role="emergency_operator" action="Requesting emergency routes">
                  <Button
                    variant="primary"
                    icon={<Siren className="size-4" />}
                    busy={request.isPending}
                    onClick={() =>
                      request.mutate({
                        origin: { lat: origin.lat, lon: origin.lon },
                        hospital_id: hospitalId ?? undefined,
                        vehicle_class: vehicle,
                        strategies: ["E1", "E2", "E3"],
                      })
                    }
                  >
                    Compare E1, E2 and E3
                  </Button>
                </RequireRole>
                {request.isError && <ErrorState error={request.error} compact className="mt-3" />}
              </div>
              {res && (
                <>
                  <div className="px-4 pb-2">
                    <Segmented<"E1" | "E2" | "E3">
                      size="sm"
                      label="Route shown on the map"
                      value={shown}
                      onChange={setShown}
                      options={(["E1", "E2", "E3"] as const).map((s) => ({ value: s, label: `${s} on map` }))}
                    />
                  </div>
                  <ul className="divide-y divide-line border-t border-line">
                    {(["E1", "E2", "E3"] as const).map((s) => {
                      const r = res.results.find((x) => x.strategy === s);
                      return r ? <StrategyRow key={s} r={r} e2={res.results.find((x) => x.strategy === "E2")} active={shown === s} onShow={() => setShown(s)} /> : null;
                    })}
                  </ul>
                  <Disclosure summary="Request details">
                    <KeyValue
                      rows={[
                        ["Request", res.request_id],
                        ["Hospital", nameOf(res.hospital_id, (res.results[0]?.context?.hospital_name as string | null) ?? null)],
                        ["Replay time", fmtTime((res.results[0]?.context?.replay_time as string) ?? null)],
                        ["Vehicle", String(res.results[0]?.context?.vehicle_class ?? vehicle).replace(/_/g, " ")],
                      ]}
                    />
                    <ul className="mt-2 list-disc space-y-1 pl-4 text-[12px]">
                      {["selection", "profile_note", "hospital_note"].map((k) => {
                        const v = res.results[0]?.context?.[k];
                        return typeof v === "string" ? <li key={k}>{v}</li> : null;
                      })}
                    </ul>
                  </Disclosure>
                </>
              )}
            </Panel>
          )}

          <RecordedEvidence />

          {/* dataset reachability */}
          <Panel>
            <div className="border-b border-line px-4 py-2.5">
              <h2 className="text-[13.5px] font-semibold">Coverage of the emergency request set</h2>
              <p className="text-[12px] text-ink-3">How many of the synthetic emergency requests the simulated network can serve.</p>
            </div>
            {dataset.isLoading ? (
              <Loading />
            ) : dataset.isError ? (
              <ErrorState error={dataset.error} onRetry={() => dataset.refetch()} compact className="m-3" />
            ) : dataset.data ? (
              <div className="px-4 py-3">
                <ReachBar counts={dataset.data.by_reachability} total={dataset.data.requests} />
                <p className="mt-2 text-[12px] text-ink-3">
                  {dataset.data.note ? `${dataset.data.note[0].toUpperCase()}${dataset.data.note.slice(1)}.` : ""} Unreachable requests are kept and reported,
                  not removed.
                </p>
              </div>
            ) : null}
          </Panel>

          <p className="flex gap-1.5 px-1 pb-2 text-[11.5px] leading-snug text-ink-3">
            <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden />
            Simulation on synthetic traffic. TransitIQ does not dispatch vehicles, control traffic signals, or confirm hospital capacity, and its times are not
            guaranteed response times.
          </p>
        </aside>
      </div>
    </div>
  );
}

function StrategyRow({
  r,
  e2,
  active,
  onShow,
}: {
  r: EmergencyResult;
  e2?: EmergencyResult;
  active: boolean;
  onShow: () => void;
}) {
  const label = STRATEGY_LABEL[r.strategy];
  const estimate = r.status === "estimate";
  const served = r.status === "served" || r.status === "arrived" || estimate;
  const saving = typeof r.estimated_saving_s === "number" ? (r.estimated_saving_s as number) : null;
  const alternatives = Array.isArray(r.alternatives) ? (r.alternatives as { road_ids: string[]; eta_s: number }[]) : [];
  const sameAsE2 = r.strategy === "E1" && e2 && e2.eta_s != null && r.eta_s != null && Math.abs(e2.eta_s - r.eta_s) < 1 && e2.distance_m === r.distance_m;
  return (
    <li className={cx("px-4 py-3", active && "bg-bad-soft/40")}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[12px] font-semibold text-ink-3">{r.strategy}</span>
            <span className="text-[13px] font-medium text-ink">{label.name}</span>
            {estimate && <Badge tone="caution">Simulated estimate</Badge>}
          </div>
          <p className="mt-0.5 text-[12px] text-ink-3">{label.plain}</p>
        </div>
        <button type="button" onClick={onShow} aria-pressed={active} className="shrink-0 text-[12px] text-accent hover:underline">
          {active ? "Shown" : "Show"}
        </button>
      </div>
      {served ? (
        <>
          <div className="mt-1.5 flex items-baseline gap-2">
            <span className="num text-[18px] font-semibold text-ink">{fmtDuration(r.eta_s)}</span>
            {r.eta_low_s != null && r.eta_high_s != null && !estimate && (
              <span className="num text-[12px] text-ink-3">
                likely {fmtDuration(r.eta_low_s)}–{fmtDuration(r.eta_high_s)}
              </span>
            )}
            <span className="num ml-auto text-[12.5px] text-ink-2">{fmtDistance(r.distance_m)}</span>
          </div>
          {sameAsE2 && <p className="mt-1 text-[12px] text-ink-3">Same route and time as emergency-aware routing in current traffic.</p>}
          {estimate && (
            <p className="mt-1 text-[12px] text-ink-2">
              {saving != null && saving > 0.5
                ? `Up to ${fmtDuration(saving)} faster than emergency-aware routing`
                : "No time saved on this route"}
              {typeof r.signal_approaches_on_route === "number" && ` (${r.signal_approaches_on_route} signalised approach${r.signal_approaches_on_route === 1 ? "" : "es"} on the route)`}.
              {" "}This is an upper bound: it assumes free flow at those approaches. The delay it would cause to cross traffic is measured only in the recorded
              experiments below. No real signal is controlled.
            </p>
          )}
          {alternatives.length > 0 && (
            <p className="mt-1 text-[12px] text-ink-3">
              {alternatives.length} alternative route{alternatives.length === 1 ? "" : "s"} considered
              {alternatives[0]?.eta_s != null && ` (next best ${fmtDuration(alternatives[0].eta_s)})`}
              .
            </p>
          )}
        </>
      ) : (
        <Notice tone="bad" className="mt-2" title="Not reachable">
          {r.reason ?? "No open route to the hospital with this strategy."}
        </Notice>
      )}
    </li>
  );
}

function ReachBar({ counts, total }: { counts: Record<string, number>; total: number }) {
  const parts: { key: string; label: string; color: string; tone: "good" | "caution" | "bad" }[] = [
    { key: "reachable", label: "Reachable", color: "#2e7d32", tone: "good" },
    { key: "reachable_with_detour", label: "Reachable with detour", color: "#b7790a", tone: "caution" },
    { key: "unreachable", label: "Unreachable", color: "#c62828", tone: "bad" },
  ];
  return (
    <div>
      <div className="flex h-2.5 overflow-hidden rounded-[3px]" role="img" aria-label={parts.map((p) => `${p.label}: ${counts[p.key] ?? 0}`).join(", ")}>
        {parts.map((p) => (
          <span key={p.key} style={{ width: `${((counts[p.key] ?? 0) / Math.max(1, total)) * 100}%`, background: p.color }} />
        ))}
      </div>
      <ul className="mt-2 space-y-1 text-[12.5px]">
        {parts.map((p) => (
          <li key={p.key} className="flex items-center gap-2">
            <Badge tone={p.tone}>{p.label}</Badge>
            <span className="num ml-auto text-ink">{fmtNum(counts[p.key] ?? 0, 0)}</span>
            <span className="num w-14 text-right text-ink-3">{fmtPct(((counts[p.key] ?? 0) / Math.max(1, total)) * 100, 1)}</span>
          </li>
        ))}
      </ul>
      <p className="mt-1 text-[12px] text-ink-3">
        <Ambulance className="mr-1 inline size-3.5 align-[-2px]" aria-hidden />
        {fmtNum(total, 0)} synthetic requests in total.
      </p>
    </div>
  );
}
