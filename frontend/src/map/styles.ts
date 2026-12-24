import { useMemo } from "react";
import type { EdgePrediction, EdgeState, FeatureCollection, RoadFeature } from "@/api/types";
import type { RoadStyle } from "./RoadMap";

/** Map styles from the current traffic frame. Missing or stale readings stay Unknown (grey). */
export function useTrafficStyles(edges: EdgeState[] | undefined) {
  return useMemo(() => {
    const m = new Map<string, RoadStyle>();
    edges?.forEach((e) => {
      const unknown = e.quality !== "ok" || e.speed_kph === null;
      m.set(e.road_id, { level: unknown ? -1 : e.congestion_level, closed: e.closed, incident: e.incident });
    });
    return m;
  }, [edges]);
}

/** Map styles from a forecast set. */
export function usePredictionStyles(preds: EdgePrediction[] | undefined, closed?: Set<string>) {
  return useMemo(() => {
    const m = new Map<string, RoadStyle>();
    preds?.forEach((p) => {
      m.set(p.road_id, {
        level: p.predicted_congestion_level ?? -1,
        closed: closed?.has(p.road_id),
        detail:
          p.predicted_speed_kph != null
            ? `Forecast ${Math.round(p.predicted_speed_kph)} km/h${p.reliability === "low" || p.ood ? " (less reliable)" : ""}`
            : "No forecast",
      });
    });
    return m;
  }, [preds, closed]);
}

export function useRoadIndex(network: FeatureCollection<RoadFeature> | undefined) {
  return useMemo(() => {
    const m = new Map<string, RoadFeature>();
    network?.features.forEach((f) => m.set(f.properties.road_id, f));
    return m;
  }, [network]);
}

export function roadMidpoint(f: RoadFeature): [number, number] {
  const c = f.geometry.coordinates;
  return c[Math.floor(c.length / 2)];
}
