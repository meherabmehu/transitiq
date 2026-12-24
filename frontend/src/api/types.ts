/**
 * Types for the parts of the TransitIQ API the interface uses. They follow
 * docs/frontend_integration/openapi.json; fields the UI does not read are left as optional.
 */

export type Role = "public" | "traffic_operator" | "emergency_operator" | "admin";

export interface SessionInfo {
  authenticated: boolean;
  name: string;
  role: Role;
  auth_configured: boolean;
}

export interface Provenance {
  synthetic?: boolean;
  dataset_version?: string | null;
  data_source?: string | null;
  time_basis?: "replay" | "simulation" | "wall_clock" | string | null;
}

export interface Coordinate {
  lat: number;
  lon: number;
}

export type LineString = { type: "LineString"; coordinates: [number, number][] };

export interface RoadProperties {
  road_id: string;
  sim_edge_index: number;
  road_name: string | null;
  highway_class: string;
  lanes: number | null;
  length_m: number;
  free_flow_speed_kph: number;
  capacity_vph: number;
  oneway: boolean;
  control_type: string;
  is_junction_connector: boolean;
  criticality?: number | null;
}

export interface RoadFeature {
  type: "Feature";
  id: string;
  geometry: LineString;
  properties: RoadProperties;
}

export interface FeatureCollection<F = RoadFeature> {
  type: "FeatureCollection";
  features: F[];
}

export interface PointFeature<P = Record<string, unknown>> {
  type: "Feature";
  id?: string;
  geometry: { type: "Point"; coordinates: [number, number] };
  properties: P;
}

export interface EdgeState {
  road_id: string;
  speed_kph: number | null;
  flow_vph: number | null;
  queue_veh: number | null;
  congestion_level: number;
  travel_time_s: number | null;
  incident: boolean;
  closed: boolean;
  quality: "ok" | "missing" | "stale" | string;
  estimate_kph?: number | null;
  estimate_source?: string | null;
  observation_age_intervals?: number | null;
  capacity_multiplier?: number | null;
}

export interface TrafficFrame extends Provenance {
  as_of: string;
  data_age_s: number;
  stale: boolean;
  edges: EdgeState[];
}

export interface LegendEntry {
  label: string;
  color: string;
}

export interface TrafficSummary extends Provenance {
  as_of: string;
  interval: number;
  edges: {
    edges: number;
    observed: number;
    missing: number;
    stale: number;
    closed: number;
    congested_edges: number;
    mean_observed_speed_kph: number | null;
  };
  congestion_level_counts: Record<string, number>;
  network_state: Record<string, number | string | null>;
  congestion_legend: Record<string, LegendEntry>;
}

export interface ReplayClock {
  interval: number;
  replay_time: string;
  speed: number;
  history_start: string;
  history_end: string;
  time_basis: string;
  note?: string;
}

export type AlertLevel = "normal" | "watch" | "warning" | "critical" | "closed";

export interface CongestionAlert {
  alert_id: string;
  road_id: string;
  level: AlertLevel;
  horizon_min: number;
  confidence: number;
  issued_at: string;
  kind?: "current" | "forecast" | string | null;
  expires_at?: string | null;
  data_age_s?: number | null;
  stale?: boolean | null;
  acknowledged?: boolean;
  source?: string | null;
}

export type Horizon = 5 | 15 | 30;

export interface EdgePrediction {
  road_id: string;
  horizon_min: Horizon;
  predicted_speed_kph: number | null;
  lower_kph: number | null;
  upper_kph: number | null;
  predicted_congestion_level: number | null;
  model: string;
  reliability: "high" | "medium" | "low";
  degraded?: boolean | null;
  uncertainty_reliable?: boolean | null;
  ood?: boolean | null;
}

export interface PredictionSet extends Provenance {
  as_of: string;
  data_age_s: number;
  stale: boolean;
  horizon_min: Horizon;
  predictions: EdgePrediction[];
  [extra: string]: unknown;
}

export type RouteMode = "fastest" | "balanced" | "cooperative";
export type Strategy = "A" | "B" | "C" | "D" | "E" | "F";

export interface RouteOption {
  road_ids: string[];
  geometry: LineString;
  distance_m: number;
  eta_s: number;
  eta_free_flow_s: number;
  predicted_detour_pct: number;
  marginal_network_cost_s?: number | null;
  max_predicted_congestion?: number | null;
  explanation: string;
  eta_low_s?: number | null;
  eta_high_s?: number | null;
  reliability?: string | null;
  legal?: boolean;
  u_turn_nodes?: number[];
  eta_sources?: string[];
}

export interface RouteResponse extends Provenance {
  as_of: string;
  stale: boolean;
  recommended_index: number | null;
  fairness_fallback: boolean;
  routes: RouteOption[];
  reason?: string | null;
  strategy?: string | null;
  assignment_id?: string | null;
  snapping?: Record<string, unknown> | null;
  cost_basis?: string | null;
  prediction_model?: string | null;
  limitations?: string[];
}

export interface RouteCompareResponse {
  strategies: Partial<Record<Strategy, RouteResponse>>;
  [extra: string]: unknown;
}

export type IncidentType =
  | "minor_accident"
  | "major_accident"
  | "vehicle_breakdown"
  | "signal_failure"
  | "complete_road_closure"
  | "waterlogging"
  | "road_construction"
  | "public_gathering"
  | "road_works"
  | "road_closure";
export type IncidentSeverity = "low" | "medium" | "high" | "closure";

export interface Incident {
  incident_id: string;
  road_id: string;
  sim_edge_index?: number | null;
  type: IncidentType;
  severity?: IncidentSeverity | null;
  capacity_multiplier: number;
  speed_multiplier?: number;
  closed?: boolean;
  start: string;
  end?: string | null;
  duration_min: number;
  status: "scheduled" | "active" | "cleared";
  clear_reason?: string | null;
  template_id?: string | null;
  description?: string | null;
  created_by?: string | null;
  created_at?: string | null;
  cleared_at?: string | null;
}

export interface Page<T> {
  items: T[];
  pagination: { total?: number; limit?: number; offset?: number; [k: string]: unknown };
}

export interface ImpactJob {
  job_id: string;
  status: "queued" | "running" | "completed" | "failed";
  request: Record<string, unknown>;
  requested_by?: string;
  submitted_at?: number;
  started_at?: number | null;
  finished_at?: number | null;
  result: Record<string, unknown> | null;
  error: string | null;
  synthetic?: boolean;
  result_type?: string;
  limitations?: string[];
  poll?: string;
}

export interface Scenario {
  scenario_id: string;
  title: string;
  purpose: string;
  strategies: string[];
  description: string;
  demand_profile?: string;
  start_time?: string;
  duration_minutes?: number;
  recovery_duration_minutes?: number;
  random_seed?: number;
  affected_roads?: string[];
  incident_configuration?: unknown;
  evaluation_metrics?: string[];
  implementation_status?: string;
  twin_support?: string;
  twin_notes?: string;
}

export type ComparisonState = "queued" | "running" | "completed" | "failed" | "cancelled";

export interface TwinComparison {
  comparison_id: string;
  state: ComparisonState;
  kind?: string;
  request?: Record<string, unknown>;
  progress?: Record<string, unknown> | number | null;
  kpis?: {
    baseline?: Record<string, number | null>;
    treatment?: Record<string, number | null>;
    delta?: Record<string, number | null>;
    relative_delta?: Record<string, number | null>;
    [k: string]: unknown;
  } | null;
  error?: string | null;
  synthetic?: boolean;
  result_type?: string;
  limitations?: string[];
  [extra: string]: unknown;
}

export interface EmergencyResult {
  strategy: "E1" | "E2" | "E3";
  status: string;
  road_ids?: string[];
  geometry?: LineString | null;
  distance_m?: number | null;
  eta_s?: number | null;
  eta_low_s?: number | null;
  eta_high_s?: number | null;
  eta_free_flow_s?: number | null;
  reliability?: string | null;
  reason?: string | null;
  context?: Record<string, unknown>;
  [extra: string]: unknown;
}

export interface EmergencyResponse {
  request_id: string;
  hospital_id: string | null;
  results: EmergencyResult[];
  [extra: string]: unknown;
}

export interface SimulationStatus {
  run_id: string | null;
  sim_time: string | null;
  state: "idle" | "initializing" | "running" | "paused" | "completed" | "failed";
  simulated?: boolean;
  scenario_id?: string | null;
  seed?: number | null;
  strategy?: string | null;
  interval?: number | null;
  total_intervals?: number | null;
  progress?: number | null;
  kpis?: Record<string, number | null> | null;
  error?: string | null;
}
