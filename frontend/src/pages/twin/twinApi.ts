import { useQuery } from "@tanstack/react-query";
import { api } from "@/api/client";

export type TwinState = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface TwinSummary {
  comparison_id: string;
  state: TwinState;
  kind: "comparison" | "emergency_probe" | string;
  scenario_id: string;
  created_at: string;
  actor?: string;
  progress: number;
  interval: number | null;
  request: {
    scenario_id: string;
    seed: number;
    demand_multiplier: number;
    baseline_strategy: string;
    treatment_strategy: string;
    adoption: number;
    epsilon: number;
  };
  window?: { evaluation_start_time: string; demand_end_time: string; end_time: string } | null;
  error?: string | null;
  runtime_s?: number | null;
  rerun_of?: string | null;
  kpis?: {
    baseline: Record<string, number | string | null>;
    treatment: Record<string, number | string | null>;
    delta: Record<string, number>;
    relative_delta: Record<string, number | null>;
  };
}

export interface TwinSeriesRow {
  interval: number;
  sim_time: string;
  in_evaluation: boolean;
  baseline: Record<string, number>;
  treatment: Record<string, number>;
  delta_veh_h: number;
  delta_total_queue_veh: number;
}

export interface TwinFrame {
  interval: number;
  sim_time: string;
  baseline: { speed_kph: number[]; queue_veh: number[]; flow_vph: number[]; veh_h: number };
  treatment: { speed_kph: number[]; queue_veh: number[]; flow_vph: number[]; veh_h: number };
  delta: { veh_h: number };
}

export interface TwinFrames {
  road_ids: string[];
  first_interval: number;
  available_intervals: number;
  from_interval: number;
  frames: TwinFrame[];
  next_interval: number | null;
  state: TwinState;
}

export interface Capability {
  scenario_id: string;
  level: "full" | "partial" | "experimental_only" | "unsupported";
  live_twin: string;
  comparison: string;
  gap: string | null;
}

export interface StoredResult {
  scenario_id: string;
  strategy: string;
  metric: string;
  mean: number;
  sd: number | null;
  n_seeds: number;
  ci95: [number, number] | null;
}

export const ACTIVE: TwinState[] = ["queued", "running"];

export function useComparisons() {
  return useQuery({
    queryKey: ["twin", "comparisons"],
    queryFn: ({ signal }) => api<TwinSummary[]>("/twin/comparisons", { params: { limit: 20 }, signal }),
    refetchInterval: (q) => ((q.state.data ?? []).some((c) => ACTIVE.includes(c.state)) ? 4000 : 30_000),
    retry: 0,
  });
}

export function useComparison(id: string | null) {
  return useQuery({
    queryKey: ["twin", "comparison", id],
    queryFn: ({ signal }) => api<TwinSummary>(`/twin/comparisons/${id}`, { signal }),
    enabled: Boolean(id),
    refetchInterval: (q) => (q.state.data && ACTIVE.includes(q.state.data.state) ? 4000 : false),
  });
}

export function useTimeseries(id: string | null, completed: boolean) {
  return useQuery({
    queryKey: ["twin", "timeseries", id],
    queryFn: ({ signal }) => api<{ timeseries: TwinSeriesRow[] }>(`/twin/comparisons/${id}/timeseries`, { signal }),
    enabled: Boolean(id) && completed,
    staleTime: Infinity,
  });
}

export function useCapabilities() {
  return useQuery({
    queryKey: ["twin", "capabilities"],
    queryFn: ({ signal }) => api<{ scenarios: Capability[] }>("/twin/scenarios/capabilities", { signal }),
    staleTime: Infinity,
  });
}

export function useStoredResults(scenarioId: string) {
  return useQuery({
    queryKey: ["evaluation", "results", scenarioId],
    queryFn: ({ signal }) => api<StoredResult[]>("/evaluation/results", { params: { scenario_id: scenarioId }, signal }),
    staleTime: Infinity,
    retry: 0,
  });
}

/** Same thresholds as the backend (speed / free-flow speed): 0.75, 0.5, 0.3. */
export function levelFromSpeed(speed: number | null | undefined, freeFlow: number): number {
  if (speed === null || speed === undefined || !Number.isFinite(speed) || !freeFlow) return -1;
  const r = speed / freeFlow;
  return r >= 0.75 ? 0 : r >= 0.5 ? 1 : r >= 0.3 ? 2 : 3;
}
