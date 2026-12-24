import { CartesianGrid, Legend, Line, LineChart, ReferenceArea, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { ErrorState, Loading } from "@/components/ui";
import { STRATEGY_INFO, fmtNum } from "@/lib/format";
import { useTimeseries, type TwinSummary } from "./twinApi";

export default function TwinChart({ cmp }: { cmp: TwinSummary }) {
  const ts = useTimeseries(cmp.comparison_id, cmp.state === "completed");
  if (ts.isLoading) return <Loading label="Loading time series" />;
  if (ts.isError) return <ErrorState error={ts.error} onRetry={() => ts.refetch()} compact className="m-4" />;
  const rows = (ts.data?.timeseries ?? []).map((r) => ({
    t: r.sim_time,
    baseline: r.baseline.veh_h,
    treatment: r.treatment.veh_h,
    evalWindow: r.in_evaluation,
  }));
  if (!rows.length) return <div className="p-4 text-[12.5px] text-ink-3">No time series stored.</div>;
  const b = STRATEGY_INFO[cmp.request.baseline_strategy]?.name ?? cmp.request.baseline_strategy;
  const t = STRATEGY_INFO[cmp.request.treatment_strategy]?.name ?? cmp.request.treatment_strategy;
  const evalRows = rows.filter((r) => r.evalWindow);
  const totalB = evalRows.reduce((a, r) => a + r.baseline, 0);
  const totalT = evalRows.reduce((a, r) => a + r.treatment, 0);
  return (
    <figure className="m-0 px-2 py-3">
      <div className="h-[260px]" aria-hidden>
        <ResponsiveContainer>
          <LineChart data={rows} margin={{ top: 8, right: 16, bottom: 4, left: 4 }}>
            <CartesianGrid stroke="#e4e1d9" vertical={false} />
            {evalRows.length > 0 && <ReferenceArea x1={evalRows[0].t} x2={evalRows[evalRows.length - 1].t} fill="#0e5e6f" fillOpacity={0.05} />}
            <XAxis dataKey="t" tick={{ fontSize: 11, fill: "#6b7680" }} minTickGap={28} />
            <YAxis tick={{ fontSize: 11, fill: "#6b7680" }} width={44} label={{ value: "veh·h per interval", angle: -90, position: "insideLeft", fontSize: 11, fill: "#6b7680" }} />
            <Tooltip formatter={(v) => fmtNum(Number(v), 1)} contentStyle={{ fontSize: 12, borderRadius: 6, borderColor: "#dedbd3" }} />
            <Legend wrapperStyle={{ fontSize: 12 }} />
            <Line type="monotone" dataKey="baseline" name={b} stroke="#46515b" strokeWidth={2} strokeDasharray="5 4" dot={false} isAnimationActive={false} />
            <Line type="monotone" dataKey="treatment" name={t} stroke="#1f5fd6" strokeWidth={2.2} dot={false} isAnimationActive={false} />
          </LineChart>
        </ResponsiveContainer>
      </div>
      <figcaption className="px-2 pt-1 text-[12px] text-ink-3">
        Shaded: the evaluation window. Within it, {b} spent {fmtNum(totalB, 0)} veh·h in the network and {t} {fmtNum(totalT, 0)} veh·h (excluding the penalty for
        unfinished trips, which the table includes).
      </figcaption>
    </figure>
  );
}
