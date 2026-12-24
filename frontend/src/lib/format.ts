/** Formatting and plain-language helpers shared by every page. */

import type { AlertLevel, RoadProperties } from "@/api/types";

const DHAKA = "Asia/Dhaka";

export function fmtTime(iso: string | null | undefined, withDate = false): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: DHAKA,
    hour: "2-digit",
    minute: "2-digit",
    ...(withDate ? { day: "numeric", month: "short" } : {}),
  }).format(d);
}

export function fmtDateTime(iso: string | null | undefined): string {
  return fmtTime(iso, true);
}

export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || !Number.isFinite(seconds)) return "—";
  const s = Math.round(Math.abs(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  const rem = s % 60;
  if (m < 60) return rem >= 30 && m < 10 ? `${m} min ${rem} s` : `${Math.round(s / 60)} min`;
  const h = Math.floor(m / 60);
  return `${h} h ${m % 60} min`;
}

export function fmtDistance(m: number | null | undefined): string {
  if (m === null || m === undefined || !Number.isFinite(m)) return "—";
  return m < 1000 ? `${Math.round(m)} m` : `${(m / 1000).toFixed(m < 10_000 ? 1 : 0)} km`;
}

export function fmtNum(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  return v.toLocaleString("en-US", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function fmtPct(v: number | null | undefined, digits = 1, signed = false): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const s = `${v.toFixed(digits)} %`;
  return signed && v > 0 ? `+${s}` : s;
}

export function fmtSigned(v: number | null | undefined, digits = 1, unit = ""): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "—";
  const s = Math.abs(v).toLocaleString("en-US", { maximumFractionDigits: digits });
  const zero = /^[0.,]+$/.test(s); // rounds to zero: no sign, so "−0" never appears
  return `${zero ? "" : v > 0 ? "+" : v < 0 ? "−" : ""}${s}${unit ? ` ${unit}` : ""}`;
}

/** Congestion levels as the backend defines them, with plain words for each. */
export const CONGESTION = {
  [-1]: { label: "Unknown", plain: "No recent reading for this road", color: "#8c9196" },
  0: { label: "Free flowing", plain: "Traffic is moving freely", color: "#2e7d32" },
  1: { label: "Light", plain: "Slightly slower than free flow", color: "#8bbf4f" },
  2: { label: "Moderate", plain: "Traffic is slowing", color: "#e0a91a" },
  3: { label: "Heavy", plain: "Heavy congestion: more traffic than the road comfortably handles", color: "#d0372b" },
  4: { label: "Standstill", plain: "Traffic is close to stopped", color: "#6a1b9a" },
} as const satisfies Record<number, { label: string; plain: string; color: string }>;

export function congestion(level: number | null | undefined) {
  const l = level === null || level === undefined ? -1 : Math.max(-1, Math.min(4, Math.round(level)));
  return CONGESTION[l as keyof typeof CONGESTION];
}

export const ALERT_LEVEL: Record<AlertLevel, { label: string; tone: Tone; rank: number }> = {
  closed: { label: "Closed", tone: "bad", rank: 5 },
  critical: { label: "Critical", tone: "bad", rank: 4 },
  warning: { label: "Warning", tone: "caution", rank: 3 },
  watch: { label: "Watch", tone: "caution", rank: 2 },
  normal: { label: "Normal", tone: "good", rank: 1 },
};

export type Tone = "good" | "caution" | "bad" | "unknown" | "neutral" | "accent" | "route";

const CLASS_WORDS: Record<string, string> = {
  primary: "primary road",
  primary_link: "primary link road",
  secondary: "secondary road",
  secondary_link: "secondary link road",
  tertiary: "local road",
  tertiary_link: "local link road",
  trunk: "trunk road",
  trunk_link: "trunk link road",
  residential: "residential street",
  unclassified: "minor road",
};

/** A human-readable road name. Unnamed OSM segments get a description instead of an id. */
export function roadName(p: Pick<RoadProperties, "road_name" | "highway_class" | "is_junction_connector"> | null | undefined): string {
  if (!p) return "Unknown road";
  if (p.road_name && p.road_name.trim()) return p.road_name.trim();
  if (p.is_junction_connector) return "Junction connector";
  return `Unnamed ${CLASS_WORDS[p.highway_class] ?? p.highway_class.replace(/_/g, " ")}`;
}

export const INCIDENT_TYPES: Record<string, string> = {
  minor_accident: "Minor accident",
  major_accident: "Major accident",
  vehicle_breakdown: "Vehicle breakdown",
  signal_failure: "Signal failure",
  complete_road_closure: "Complete road closure",
  road_closure: "Road closure",
  waterlogging: "Waterlogging",
  road_construction: "Road construction",
  road_works: "Road works",
  public_gathering: "Public gathering",
};

export const STRATEGY_INFO: Record<string, { name: string; plain: string }> = {
  canonical: { name: "Current behaviour", plain: "Drivers choose routes as they do today (the dataset's route-choice model)." },
  A: { name: "Shortest distance", plain: "Always the shortest road distance, ignoring traffic." },
  B: { name: "Fastest now", plain: "Fastest route on current travel times, like a typical navigation app." },
  C: { name: "Fastest predicted", plain: "Fastest route using forecast travel times for the coming minutes." },
  D: { name: "Coordinated", plain: "Spreads drivers across roads using current times, without forecasts." },
  E: { name: "Predicted + coordinated", plain: "Uses forecasts and spreads traffic to avoid overloading one road." },
  F: { name: "TransitIQ (fair)", plain: "Predicted + coordinated, and no driver's trip is made more than 15 % longer than their fastest option." },
};

export const MODE_INFO = {
  fastest: { label: "Fastest", plain: "The quickest trip for you, using the forecast." },
  balanced: { label: "Balanced", plain: "Nearly as fast, while avoiding roads that are about to fill up." },
  cooperative: {
    label: "Cooperative",
    plain: "May take slightly longer, but helps avoid concentrating too many vehicles on the same road. Never more than 15 % longer than the fastest option.",
  },
} as const;

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}
