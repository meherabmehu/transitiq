/**
 * A small, dependency-free speed chart: observed history as a solid line, an optional forecast
 * point with its uncertainty band (hatched) after the "now" marker. Observed and predicted values
 * are never drawn the same way.
 */

import { useId } from "react";
import { fmtTime } from "@/lib/format";

export interface SpeedPoint {
  t: string;
  v: number | null;
}

export function SpeedChart({
  history,
  forecast,
  freeFlow,
  height = 120,
  label,
}: {
  history: SpeedPoint[];
  forecast?: { t: string; v: number | null; lo: number | null; hi: number | null; minutes: number } | null;
  freeFlow?: number | null;
  height?: number;
  label: string;
}) {
  const id = useId();
  const W = 320;
  const H = height;
  const pad = { l: 30, r: 10, t: 8, b: 18 };
  const pts = history.filter((p) => p.v !== null) as { t: string; v: number }[];
  if (pts.length < 2) {
    return <div className="py-4 text-center text-[12px] text-ink-3">Not enough recent readings to draw a history.</div>;
  }
  const times = pts.map((p) => new Date(p.t).getTime());
  const t0 = times[0];
  const tNow = times[times.length - 1];
  const tEnd = forecast ? tNow + forecast.minutes * 60_000 : tNow;
  const values = [...pts.map((p) => p.v), forecast?.hi ?? 0, forecast?.lo ?? 0, freeFlow ?? 0].filter((v) => Number.isFinite(v));
  const vMax = Math.max(10, Math.ceil(Math.max(...values) / 10) * 10);
  const x = (t: number) => pad.l + ((t - t0) / Math.max(1, tEnd - t0)) * (W - pad.l - pad.r);
  const y = (v: number) => pad.t + (1 - v / vMax) * (H - pad.t - pad.b);
  const path = pts.map((p, i) => `${i ? "L" : "M"}${x(times[i]).toFixed(1)},${y(p.v).toFixed(1)}`).join("");
  const last = pts[pts.length - 1];
  const fx = forecast ? x(tEnd) : 0;

  const summary =
    `${label}: speed ${last.v.toFixed(0)} km/h at ${fmtTime(last.t)}` +
    (forecast?.v != null ? `, forecast ${forecast.v.toFixed(0)} km/h in ${forecast.minutes} minutes (range ${forecast.lo?.toFixed(0)}–${forecast.hi?.toFixed(0)})` : "");

  return (
    <figure className="m-0">
      <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={summary}>
        <defs>
          <pattern id={`${id}-hatch`} width="5" height="5" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="5" stroke="#1f5fd6" strokeWidth="1.4" strokeOpacity="0.35" />
          </pattern>
        </defs>
        {[0, vMax / 2, vMax].map((v) => (
          <g key={v}>
            <line x1={pad.l} x2={W - pad.r} y1={y(v)} y2={y(v)} stroke="#e4e1d9" strokeWidth="1" />
            <text x={pad.l - 6} y={y(v) + 3.5} textAnchor="end" fontSize="9.5" fill="#6b7680" className="num">
              {v}
            </text>
          </g>
        ))}
        {freeFlow ? (
          <g>
            <line x1={pad.l} x2={W - pad.r} y1={y(freeFlow)} y2={y(freeFlow)} stroke="#2e7d32" strokeDasharray="2 3" strokeWidth="1" />
            <text x={W - pad.r} y={y(freeFlow) - 3} textAnchor="end" fontSize="9" fill="#2e7d32">
              free flow
            </text>
          </g>
        ) : null}
        <path d={path} fill="none" stroke="#1a2126" strokeWidth="1.8" strokeLinejoin="round" />
        <line x1={x(tNow)} x2={x(tNow)} y1={pad.t} y2={H - pad.b} stroke="#46515b" strokeDasharray="3 3" strokeWidth="1" />
        <text x={x(tNow)} y={H - 5} textAnchor="middle" fontSize="9.5" fill="#46515b">
          now
        </text>
        <text x={pad.l} y={H - 5} fontSize="9.5" fill="#6b7680" className="num">
          {fmtTime(pts[0].t)}
        </text>
        {forecast && forecast.v != null && (
          <g>
            {forecast.lo != null && forecast.hi != null && (
              <rect x={fx - 7} width="14" y={y(forecast.hi)} height={Math.max(2, y(forecast.lo) - y(forecast.hi))} fill={`url(#${id}-hatch)`} stroke="#1f5fd6" strokeOpacity="0.5" />
            )}
            <line x1={x(tNow)} y1={y(last.v)} x2={fx} y2={y(forecast.v)} stroke="#1f5fd6" strokeDasharray="4 3" strokeWidth="1.6" />
            <circle cx={fx} cy={y(forecast.v)} r="3.5" fill="#fff" stroke="#1f5fd6" strokeWidth="1.8" />
            <text x={fx} y={H - 5} textAnchor="end" fontSize="9.5" fill="#1f5fd6">
              +{forecast.minutes} min
            </text>
          </g>
        )}
      </svg>
      <figcaption className="sr-only">{summary}</figcaption>
    </figure>
  );
}
