/**
 * What an operator needs to know about one road: its name, how traffic compares with free flow,
 * the last hours of readings, and the +15 min forecast with its range and reliability.
 */

import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { api } from "@/api/client";
import { usePredictions } from "@/api/queries";
import type { EdgeState, RoadFeature } from "@/api/types";
import { CONGESTION, congestion, fmtDistance, fmtNum, fmtTime, roadName } from "@/lib/format";
import { SpeedChart } from "./SpeedChart";
import { Badge, ErrorState, KeyValue, LevelMark, Loading, ProvenanceTag } from "./ui";

interface HistoryPoint {
  timestamp: string;
  speed_kph: number | null;
  congestion_level: number;
  quality: string;
}

export function useRoadHistory(roadId: string | null, hours = 3) {
  return useQuery({
    queryKey: ["traffic", "history", roadId, hours],
    queryFn: ({ signal }) => api<{ points: HistoryPoint[] }>(`/traffic/roads/${encodeURIComponent(roadId!)}/history`, { params: { hours }, signal }),
    enabled: Boolean(roadId),
    staleTime: 60_000,
  });
}

export function RoadDetail({ road, state, onClose }: { road: RoadFeature; state: EdgeState | undefined; onClose?: () => void }) {
  const history = useRoadHistory(road.properties.road_id);
  const pred = usePredictions(15);
  const p = pred.data?.predictions.find((x) => x.road_id === road.properties.road_id);
  const level = state?.closed ? 4 : (state?.congestion_level ?? -1);
  const c = congestion(level);
  const ff = road.properties.free_flow_speed_kph;
  const ratio = state?.speed_kph != null && ff ? state.speed_kph / ff : null;

  let sentence: string;
  if (state?.closed) sentence = "This road is closed. Routes avoid it.";
  else if (state?.quality && state.quality !== "ok") sentence = "There is no recent reading for this road, so its condition is unknown. Routing uses its typical travel time.";
  else if (ratio != null && ratio < 0.4) sentence = `Traffic is moving at ${Math.round(ratio * 100)} % of free-flow speed. This road is receiving more traffic than it can comfortably handle.`;
  else if (ratio != null && ratio < 0.75) sentence = `Traffic is slower than usual for this road (${Math.round(ratio * 100)} % of free-flow speed).`;
  else sentence = "Traffic is moving close to free-flow speed.";

  const fcLevel = p?.predicted_congestion_level;
  const worsening = fcLevel != null && level >= 0 && fcLevel > level;

  return (
    <div className="flex flex-col">
      <div className="flex items-start justify-between gap-2 px-4 pt-3">
        <div className="min-w-0">
          <div className="eyebrow">Selected road</div>
          <h3 className="mt-0.5 truncate text-[15px] font-semibold text-ink" title={roadName(road.properties)}>
            {roadName(road.properties)}
          </h3>
          <div className="mt-1 flex flex-wrap items-center gap-1.5">
            <Badge tone={level >= 3 ? "bad" : level === 2 ? "caution" : level === -1 ? "unknown" : "good"} icon={<LevelMark level={level} color={c.color} />}>
              {state?.closed ? "Closed" : c.label}
            </Badge>
            {state?.incident && <Badge tone="caution">Incident on road</Badge>}
            <span className="text-[11.5px] text-ink-3 capitalize">{road.properties.highway_class.replace(/_/g, " ")}</span>
          </div>
        </div>
        {onClose && (
          <button type="button" onClick={onClose} aria-label="Close road details" className="rounded p-1 text-ink-3 hover:bg-sunken hover:text-ink">
            <X className="size-4" />
          </button>
        )}
      </div>
      <p className="px-4 pt-2 text-[13px] text-ink-2">{sentence}</p>

      <div className="px-4 pt-3">
        <KeyValue
          rows={[
            ["Speed now", state?.speed_kph != null ? `${fmtNum(state.speed_kph, 0)} km/h` : "no reading"],
            ["Free-flow speed", `${fmtNum(ff, 0)} km/h`],
            ["Vehicles per hour", state?.flow_vph != null ? fmtNum(state.flow_vph, 0) : "—"],
            ["Queued vehicles", state?.queue_veh != null ? fmtNum(state.queue_veh, 0) : "—"],
            ["Segment length", fmtDistance(road.properties.length_m)],
          ]}
        />
      </div>

      <div className="mt-3 border-t border-line px-4 pt-3 pb-1">
        <div className="mb-1 flex items-center justify-between">
          <span className="text-[12.5px] font-medium text-ink-2">Last 3 hours and next 15 minutes</span>
          <ProvenanceTag kind="synthetic" />
        </div>
        {history.isLoading ? (
          <Loading label="Loading readings" className="py-3" />
        ) : history.isError ? (
          <ErrorState error={history.error} onRetry={() => history.refetch()} compact />
        ) : (
          <SpeedChart
            label={roadName(road.properties)}
            history={(history.data?.points ?? []).map((pt) => ({ t: pt.timestamp, v: pt.speed_kph }))}
            freeFlow={ff}
            forecast={p ? { t: pred.data!.as_of, v: p.predicted_speed_kph, lo: p.lower_kph, hi: p.upper_kph, minutes: 15 } : null}
          />
        )}
        {p && (
          <p className="pb-2 text-[12.5px] text-ink-2">
            {p.predicted_speed_kph != null ? (
              <>
                In 15 minutes: about <strong className="num font-semibold text-ink">{fmtNum(p.predicted_speed_kph, 0)} km/h</strong>
                {p.lower_kph != null && p.upper_kph != null && (
                  <span className="num">
                    {" "}
                    (likely {fmtNum(p.lower_kph, 0)}–{fmtNum(p.upper_kph, 0)})
                  </span>
                )}
                {fcLevel != null && <> — {CONGESTION[fcLevel as keyof typeof CONGESTION]?.label.toLowerCase()}</>}.{" "}
                {worsening && <span className="font-medium text-caution">Expected to get worse. </span>}
              </>
            ) : (
              "No forecast for this road. "
            )}
            {(p.reliability === "low" || p.ood || p.degraded) && (
              <span className="text-caution">
                {p.ood ? "Traffic conditions are unusual, so this forecast may be less reliable." : "This forecast is less reliable for this road (simpler fallback model)."}
              </span>
            )}
            <span className="block text-[11.5px] text-ink-3">Forecast issued for replay time {fmtTime(pred.data?.as_of)}.</span>
          </p>
        )}
      </div>
    </div>
  );
}
