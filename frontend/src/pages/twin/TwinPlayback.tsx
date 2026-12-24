/**
 * Synchronized side-by-side playback of a paired comparison: both maps use the same network,
 * legend, scale and interval. Colours come from each side's simulated speeds with the backend's
 * own thresholds, so neither side is styled more favourably.
 */

import { useQuery } from "@tanstack/react-query";
import { Pause, Play, SkipBack, SkipForward } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "@/api/client";
import { useNetwork } from "@/api/queries";
import { Button, ErrorState, Loading, ProvenanceTag } from "@/components/ui";
import { STRATEGY_INFO, fmtNum, fmtSigned } from "@/lib/format";
import { CongestionLegend, RoadMap, type RoadStyle } from "@/map/RoadMap";
import { levelFromSpeed, type TwinFrames, type TwinSummary } from "./twinApi";

const CHUNK = 48;

export function TwinPlayback({ cmp }: { cmp: TwinSummary }) {
  const network = useNetwork();
  const head = useQuery({
    queryKey: ["twin", "frames", cmp.comparison_id, "head"],
    queryFn: ({ signal }) => api<TwinFrames>(`/twin/comparisons/${cmp.comparison_id}/frames`, { params: { limit: 1 }, signal }),
    staleTime: Infinity,
  });
  const first = head.data?.first_interval ?? 0;
  const count = head.data?.available_intervals ?? 0;
  const [idx, setIdx] = useState(0);
  const [playing, setPlaying] = useState(false);
  const chunkStart = first + Math.floor(idx / CHUNK) * CHUNK;
  const chunk = useQuery({
    queryKey: ["twin", "frames", cmp.comparison_id, chunkStart],
    queryFn: ({ signal }) =>
      api<TwinFrames>(`/twin/comparisons/${cmp.comparison_id}/frames`, { params: { from_interval: chunkStart, limit: CHUNK }, signal, timeoutMs: 45_000 }),
    enabled: count > 0,
    staleTime: Infinity,
    placeholderData: (prev) => prev,
  });

  useEffect(() => {
    if (!playing) return;
    const t = window.setInterval(() => setIdx((i) => (i + 1 < count ? i + 1 : (setPlaying(false), i))), 650);
    return () => window.clearInterval(t);
  }, [playing, count]);

  const frame = chunk.data?.frames.find((f) => f.interval === first + idx) ?? null;
  const ffs = useMemo(() => {
    const m = new Map<string, number>();
    network.data?.features.forEach((f) => m.set(f.properties.road_id, f.properties.free_flow_speed_kph));
    return m;
  }, [network.data]);

  const [bStyles, tStyles] = useMemo(() => {
    const ids = chunk.data?.road_ids ?? [];
    const mk = (side: "baseline" | "treatment") => {
      const m = new Map<string, RoadStyle>();
      if (!frame) return m;
      ids.forEach((id, i) => {
        const sp = frame[side].speed_kph[i];
        const q = frame[side].queue_veh[i];
        m.set(id, { level: levelFromSpeed(sp, ffs.get(id) ?? 0), detail: `${fmtNum(sp, 0)} km/h, ${fmtNum(q, 0)} queued` });
      });
      return m;
    };
    return [mk("baseline"), mk("treatment")];
  }, [frame, chunk.data, ffs]);

  if (head.isLoading) return <Loading label="Loading playback frames" />;
  if (head.isError) return <ErrorState error={head.error} onRetry={() => head.refetch()} compact className="m-4" />;
  if (!count) return <div className="p-4 text-[12.5px] text-ink-3">No frames were stored for this comparison.</div>;

  const bName = STRATEGY_INFO[cmp.request.baseline_strategy]?.name ?? cmp.request.baseline_strategy;
  const tName = STRATEGY_INFO[cmp.request.treatment_strategy]?.name ?? cmp.request.treatment_strategy;
  const congested = (s: Map<string, RoadStyle>) => [...s.values()].filter((x) => (x.level ?? -1) >= 2).length;

  return (
    <div>
      <div className="grid gap-px bg-line md:grid-cols-2">
        {(
          [
            ["baseline", bName, bStyles],
            ["treatment", tName, tStyles],
          ] as const
        ).map(([side, name, styles]) => (
          <div key={side} className="bg-surface">
            <div className="flex items-baseline justify-between gap-2 px-3 py-2">
              <span className="text-[13px] font-semibold text-ink">{name}</span>
              {frame && (
                <span className="num text-[12px] text-ink-3">
                  {fmtNum(frame[side].veh_h, 0)} veh·h this interval · {congested(styles)} slow roads
                </span>
              )}
            </div>
            <RoadMap
              ariaLabel={`${name}: simulated traffic at the selected interval`}
              className="h-[340px]"
              network={network.data}
              styles={styles}
              legend={side === "baseline" ? <CongestionLegend title="Simulated speed" /> : undefined}
            />
          </div>
        ))}
      </div>
      <div className="flex flex-wrap items-center gap-3 border-t border-line px-4 py-3">
        <Button size="sm" variant="ghost" aria-label="First interval" icon={<SkipBack className="size-3.5" />} onClick={() => setIdx(0)} />
        <Button size="sm" variant="primary" icon={playing ? <Pause className="size-3.5" /> : <Play className="size-3.5" />} onClick={() => setPlaying((p) => !p)}>
          {playing ? "Pause" : "Play"}
        </Button>
        <Button size="sm" variant="ghost" aria-label="Next interval" icon={<SkipForward className="size-3.5" />} onClick={() => setIdx((i) => Math.min(count - 1, i + 1))} />
        <label className="flex min-w-[200px] flex-1 items-center gap-3 text-[12px] text-ink-3">
          <span className="sr-only">Simulation interval</span>
          <input type="range" min={0} max={count - 1} value={idx} onChange={(e) => setIdx(Number(e.target.value))} className="w-full accent-[var(--color-accent)]" />
        </label>
        <span className="num text-[12.5px] text-ink">
          {frame ? new Date(frame.sim_time).toLocaleTimeString("en-GB", { timeZone: "Asia/Dhaka", hour: "2-digit", minute: "2-digit" }) : "…"}
          <span className="text-ink-3"> simulated · interval {idx + 1}/{count}</span>
        </span>
        {frame && (
          <span className="num text-[12.5px]">
            Difference this interval:{" "}
            <strong className={frame.delta.veh_h < 0 ? "text-good" : frame.delta.veh_h > 0 ? "text-bad" : "text-ink"}>{fmtSigned(frame.delta.veh_h, 0, "veh·h")}</strong>
          </span>
        )}
        <ProvenanceTag kind="simulation" />
      </div>
      {chunk.isError && <ErrorState error={chunk.error} onRetry={() => chunk.refetch()} compact className="mx-4 mb-3" />}
    </div>
  );
}
