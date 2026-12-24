/**
 * Shared data hooks. One query per resource, shared by every component that needs it, so the
 * single-process backend is never asked for the same thing twice at once.
 *
 * Static data (network geometry, zones, facilities, scenarios) is fetched once per session.
 * Live data (traffic, alerts) refreshes on WebSocket events and falls back to 30 s polling only
 * while the socket is down.
 */

import { useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "./client";
import type {
  CongestionAlert,
  FeatureCollection,
  Horizon,
  Incident,
  Page,
  PointFeature,
  PredictionSet,
  ReplayClock,
  RoadFeature,
  Scenario,
  SessionInfo,
  SimulationStatus,
  TrafficFrame,
  TrafficSummary,
} from "./types";
import { useLiveEvents, useWsStatus } from "./ws";

const STATIC = { staleTime: Infinity, gcTime: Infinity, refetchOnWindowFocus: false } as const;

export const keys = {
  session: ["session"] as const,
  network: ["network", "sim"] as const,
  zones: ["network", "zones"] as const,
  facilities: (accessible: boolean) => ["network", "facilities", accessible] as const,
  signals: ["network", "signals"] as const,
  metadata: ["network", "metadata"] as const,
  traffic: ["traffic"] as const,
  summary: ["traffic", "summary"] as const,
  replay: ["traffic", "replay"] as const,
  alerts: ["alerts"] as const,
  predictions: (h: Horizon) => ["predictions", h] as const,
  incidents: (status: string) => ["incidents", status] as const,
  scenarios: ["scenarios"] as const,
  simulation: ["simulation", "status"] as const,
  health: ["analytics", "network-health"] as const,
  services: ["system", "services"] as const,
};

export function useSession() {
  return useQuery({ queryKey: keys.session, queryFn: ({ signal }) => api<SessionInfo>("/system/session", { signal }), staleTime: 60_000, retry: 0 });
}

export function useNetwork() {
  return useQuery({
    queryKey: keys.network,
    queryFn: ({ signal }) => api<FeatureCollection<RoadFeature>>("/network", { params: { scope: "sim" }, signal, timeoutMs: 60_000 }),
    ...STATIC,
  });
}

export interface ZoneProps {
  zone_id: string;
  name?: string | null;
  [k: string]: unknown;
}
export function useZones() {
  return useQuery({
    queryKey: keys.zones,
    queryFn: ({ signal }) => api<FeatureCollection<PointFeature<ZoneProps>>>("/network/zones", { signal }),
    ...STATIC,
  });
}

export interface FacilityProps {
  facility_id?: string;
  hospital_id?: string;
  name?: string | null;
  name_bn?: string | null;
  facility_type?: string | null;
  network_accessible?: boolean;
  [k: string]: unknown;
}
export function useFacilities(accessibleOnly = true) {
  return useQuery({
    queryKey: keys.facilities(accessibleOnly),
    queryFn: ({ signal }) =>
      api<FeatureCollection<PointFeature<FacilityProps>>>("/network/facilities", { params: { accessible_only: accessibleOnly }, signal }),
    ...STATIC,
  });
}

export function useScenarios() {
  return useQuery({ queryKey: keys.scenarios, queryFn: ({ signal }) => api<Scenario[]>("/scenarios", { signal }), ...STATIC });
}

function useLiveRefresh(qc: QueryClient) {
  const status = useWsStatus();
  useLiveEvents(
    "traffic",
    ["traffic.updated"],
    () => {
      qc.invalidateQueries({ queryKey: keys.traffic });
      qc.invalidateQueries({ queryKey: ["predictions"] });
    },
    () => qc.invalidateQueries({ queryKey: keys.traffic }),
  );
  return status === "open" ? false : 30_000;
}

export function useTraffic() {
  const qc = useQueryClient();
  const poll = useLiveRefresh(qc);
  return useQuery({
    queryKey: keys.traffic,
    queryFn: ({ signal }) => api<TrafficFrame>("/traffic", { signal }),
    staleTime: 15_000,
    refetchInterval: poll,
  });
}

export function useTrafficSummary() {
  const status = useWsStatus();
  return useQuery({
    queryKey: keys.summary,
    queryFn: ({ signal }) => api<TrafficSummary>("/traffic/summary", { signal }),
    staleTime: 15_000,
    refetchInterval: status === "open" ? false : 30_000,
  });
}

export function useReplayClock() {
  return useQuery({
    queryKey: keys.replay,
    queryFn: ({ signal }) => api<ReplayClock>("/traffic/replay", { signal }),
    staleTime: 10_000,
    refetchInterval: 60_000,
  });
}

export function useAlerts() {
  const qc = useQueryClient();
  const status = useWsStatus();
  useLiveEvents("alerts", ["alerts.updated"], () => qc.invalidateQueries({ queryKey: keys.alerts }), () =>
    qc.invalidateQueries({ queryKey: keys.alerts }),
  );
  return useQuery({
    queryKey: keys.alerts,
    queryFn: ({ signal }) => api<CongestionAlert[]>("/alerts", { signal }),
    staleTime: 15_000,
    refetchInterval: status === "open" ? false : 30_000,
  });
}

export function usePredictions(horizon: Horizon, enabled = true) {
  return useQuery({
    queryKey: keys.predictions(horizon),
    queryFn: ({ signal }) => api<PredictionSet>("/predictions", { params: { horizon_min: horizon }, signal, timeoutMs: 45_000 }),
    staleTime: 60_000,
    enabled,
  });
}

export function useIncidents(status: "active" | "scheduled" | "cleared" | "all" = "active") {
  const qc = useQueryClient();
  useLiveEvents("closures", ["closure.updated"], () => qc.invalidateQueries({ queryKey: ["incidents"] }));
  return useQuery({
    queryKey: keys.incidents(status),
    queryFn: ({ signal }) =>
      api<Page<Incident>>("/incidents", { params: { status: status === "all" ? undefined : status, limit: 100 }, signal }),
    staleTime: 10_000,
  });
}

export function useSimulationStatus(poll = false) {
  return useQuery({
    queryKey: keys.simulation,
    queryFn: ({ signal }) => api<SimulationStatus>("/simulation/status", { signal }),
    refetchInterval: poll ? 3000 : 30_000,
  });
}

export interface ServiceRow {
  name: string;
  title: string;
  status: string;
  implementation: string;
  dependency: string | null;
  features: string[];
  challenges: string[];
}
export function useServices() {
  return useQuery({ queryKey: keys.services, queryFn: ({ signal }) => api<ServiceRow[]>("/system/services", { signal }), staleTime: 60_000 });
}

/** After an incident change, everything that depends on road state must be refreshed. */
export function invalidateRoadState(qc: QueryClient) {
  for (const key of [keys.traffic, keys.summary, keys.alerts, ["incidents"], ["predictions"], ["routes"]]) {
    qc.invalidateQueries({ queryKey: key });
  }
}
