import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FastForward, Pause, Play } from "lucide-react";
import { useState } from "react";
import { api } from "@/api/client";
import { invalidateRoadState, keys, useReplayClock } from "@/api/queries";
import type { ReplayClock } from "@/api/types";
import { RequireRole } from "./RequireRole";
import { Button, ErrorState, Field, Panel, inputClass } from "./ui";

const PRESETS: { label: string; time: string }[] = [
  { label: "Weekday 08:00 (morning peak)", time: "2026-09-28T08:00:00+06:00" },
  { label: "Weekday 13:00 (midday)", time: "2026-09-28T13:00:00+06:00" },
  { label: "Weekday 18:00 (evening peak)", time: "2026-09-28T18:00:00+06:00" },
  { label: "Night 02:00", time: "2026-09-29T02:00:00+06:00" },
];

/** Administrators move the replay clock of the synthetic history; everyone else sees it only. */
export function ReplayControls() {
  const qc = useQueryClient();
  const clock = useReplayClock();
  const [time, setTime] = useState(PRESETS[0].time);
  const move = useMutation({
    mutationFn: (p: { timestamp: string; speed: number }) => api<ReplayClock>("/traffic/replay", { method: "POST", params: p }),
    onSuccess: (data) => {
      qc.setQueryData(keys.replay, data);
      invalidateRoadState(qc);
    },
  });
  const speed = clock.data?.speed ?? 1;

  return (
    <Panel>
      <div className="border-b border-line px-4 py-2.5">
        <h2 className="text-[13.5px] font-semibold">Replay clock</h2>
        <p className="text-[12px] text-ink-3">The synthetic history replays one 5-minute interval at a time.</p>
      </div>
      <div className="px-4 py-3">
        <RequireRole role="admin" action="Moving the replay clock">
          <div className="space-y-2.5">
            <Field label="Jump to" htmlFor="replay-preset">
              <select id="replay-preset" className={inputClass} value={time} onChange={(e) => setTime(e.target.value)}>
                {PRESETS.map((p) => (
                  <option key={p.time} value={p.time}>
                    {p.label}
                  </option>
                ))}
              </select>
            </Field>
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="primary" busy={move.isPending} onClick={() => move.mutate({ timestamp: time, speed })}>
                Go to this time
              </Button>
              <Button size="sm" icon={speed > 1 ? <Pause className="size-3.5" /> : <Play className="size-3.5" />} onClick={() => clock.data && move.mutate({ timestamp: clock.data.replay_time, speed: speed > 1 ? 1 : 12 })} disabled={move.isPending || !clock.data}>
                {speed > 1 ? "Normal speed" : "Fast replay (×12)"}
              </Button>
              <Button size="sm" variant="ghost" icon={<FastForward className="size-3.5" />} onClick={() => clock.data && move.mutate({ timestamp: clock.data.replay_time, speed: 60 })} disabled={move.isPending || !clock.data}>
                ×60
              </Button>
            </div>
            {move.isError && <ErrorState error={move.error} compact />}
          </div>
        </RequireRole>
      </div>
    </Panel>
  );
}
