/**
 * The TransitIQ map. MapLibre GL with no tile server by default: a paper background, the real
 * OpenStreetMap street context (static asset) and the 517 simulated road segments from the API,
 * styled by congestion level. Colour is never the only signal: unknown roads are dashed,
 * closures are dark and dashed, heavy congestion lines are wider.
 *
 * Pages pass data in; the map owns no fetching except the static context layer.
 */

import maplibregl, { type GeoJSONSource, type LngLatBoundsLike, type Map as MlMap, type MapMouseEvent } from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type * as GJ from "geojson";
import { Layers, LocateFixed, Minus, Plus } from "lucide-react";
import { forwardRef, useEffect, useImperativeHandle, useMemo, useRef, useState, type ReactNode } from "react";
import type { FeatureCollection, LineString, RoadFeature } from "@/api/types";
import { cx } from "@/components/ui";
import { CONGESTION, roadName } from "@/lib/format";

export const STUDY_BOUNDS: LngLatBoundsLike = [
  [90.355, 23.735],
  [90.425, 23.79],
];

export interface RoadStyle {
  /** congestion level -1..4 */
  level?: number | null;
  closed?: boolean;
  incident?: boolean;
  /** optional override colour (e.g. a difference heatmap) */
  color?: string | null;
  /** 0..1 emphasis multiplier for width */
  weight?: number;
  /** text for the hover card */
  detail?: string | null;
}

export type RouteKind = "recommended" | "alternative" | "selected" | "fastest" | "emergency" | "baseline" | "muted";

export interface MapRoute {
  id: string;
  geometry: LineString;
  kind: RouteKind;
  label?: string;
}

export type MarkerKind = "origin" | "destination" | "hospital" | "hospital-muted" | "incident" | "closure" | "alert" | "point";

export interface MapMarker {
  id: string;
  lon: number;
  lat: number;
  kind: MarkerKind;
  label?: string;
}

export interface RoadMapHandle {
  fitTo: (coords: [number, number][], padding?: number) => void;
  reset: () => void;
}

interface Props {
  network: FeatureCollection<RoadFeature> | undefined;
  styles?: Map<string, RoadStyle>;
  selectedRoadId?: string | null;
  highlightRoadIds?: string[];
  routes?: MapRoute[];
  markers?: MapMarker[];
  onRoadClick?: (roadId: string) => void;
  onMapClick?: (lngLat: { lon: number; lat: number }) => void;
  onMarkerClick?: (id: string) => void;
  /** crosshair cursor while the page waits for a point */
  picking?: boolean;
  className?: string;
  legend?: ReactNode;
  overlay?: ReactNode;
  ariaLabel: string;
  /** hide congestion colouring (roads drawn neutral) */
  neutral?: boolean;
  interactiveRoads?: boolean;
}

const ROUTE_COLOR: Record<RouteKind, string> = {
  recommended: "#1f5fd6",
  selected: "#1f5fd6",
  alternative: "#6f8fcf",
  fastest: "#13294b",
  emergency: "#c62828",
  baseline: "#46515b",
  muted: "#9aa3ad",
};

const levelColor = [
  "match",
  ["get", "level"],
  -1, CONGESTION[-1].color,
  0, CONGESTION[0].color,
  1, CONGESTION[1].color,
  2, CONGESTION[2].color,
  3, CONGESTION[3].color,
  4, CONGESTION[4].color,
  "#7c8791",
] as unknown as maplibregl.ExpressionSpecification;

function emptyFc() {
  return { type: "FeatureCollection" as const, features: [] as GJ.Feature[] };
}

function baseStyle(osm: boolean): maplibregl.StyleSpecification {
  return {
    version: 8,
    sources: {
      context: { type: "geojson", data: "/context-roads.geojson", attribution: "© OpenStreetMap contributors" },
      ...(osm
        ? {
            osm: {
              type: "raster",
              tiles: ["https://tile.openstreetmap.org/{z}/{x}/{y}.png"],
              tileSize: 256,
              maxzoom: 19,
              attribution: "© OpenStreetMap contributors",
            },
          }
        : {}),
    },
    layers: [
      { id: "bg", type: "background", paint: { "background-color": "#efeee9" } },
      ...(osm ? [{ id: "osm", type: "raster" as const, source: "osm", paint: { "raster-saturation": -0.85, "raster-opacity": 0.55 } }] : []),
      {
        id: "context-minor",
        type: "line",
        source: "context",
        filter: ["<=", ["get", "c"], 1],
        paint: { "line-color": "#d9d6cd", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.4, 16, 2.2] },
      },
      {
        id: "context-major",
        type: "line",
        source: "context",
        filter: [">=", ["get", "c"], 2],
        paint: { "line-color": "#cbc7bc", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 0.9, 16, 4] },
      },
    ],
  };
}

export const RoadMap = forwardRef<RoadMapHandle, Props>(function RoadMap(
  {
    network,
    styles,
    selectedRoadId,
    highlightRoadIds,
    routes,
    markers,
    onRoadClick,
    onMapClick,
    onMarkerClick,
    picking,
    className,
    legend,
    overlay,
    ariaLabel,
    neutral,
    interactiveRoads = true,
  },
  ref,
) {
  const container = useRef<HTMLDivElement>(null);
  const mapRef = useRef<MlMap | null>(null);
  const [ready, setReady] = useState(false);
  const [styleVersion, setStyleVersion] = useState(0);
  const [osm, setOsm] = useState(false);
  const [tilesFailed, setTilesFailed] = useState(false);
  const [layersOpen, setLayersOpen] = useState(false);
  const [showContext, setShowContext] = useState(true);
  const [hover, setHover] = useState<{ x: number; y: number; id: string } | null>(null);
  const handlers = useRef({ onRoadClick, onMapClick, onMarkerClick, picking });
  handlers.current = { onRoadClick, onMapClick, onMarkerClick, picking };

  const byId = useMemo(() => {
    const m = new Map<string, RoadFeature>();
    network?.features.forEach((f) => m.set(f.properties.road_id, f));
    return m;
  }, [network]);

  // ---- create the map once
  useEffect(() => {
    if (!container.current) return;
    const map = new maplibregl.Map({
      container: container.current,
      style: baseStyle(false),
      bounds: STUDY_BOUNDS,
      fitBoundsOptions: { padding: 24 },
      attributionControl: { compact: true },
      dragRotate: false,
      pitchWithRotate: false,
      maxBounds: [
        [90.25, 23.62],
        [90.55, 23.9],
      ],
    });
    map.touchZoomRotate.disableRotation();
    map.keyboard.enable();
    mapRef.current = map;

    const addOverlays = () => {
      if (!map.getSource("roads")) {
        map.addSource("roads", { type: "geojson", data: emptyFc(), promoteId: "road_id" });
        map.addSource("routes", { type: "geojson", data: emptyFc() });
        map.addSource("markers", { type: "geojson", data: emptyFc() });
      }
      if (map.getLayer("roads-casing")) return false;
      map.addLayer({
        id: "roads-casing",
        type: "line",
        source: "roads",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#ffffff",
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 2.4, 16, 9],
          "line-opacity": 0.9,
        },
      });
      map.addLayer({
        id: "roads-line",
        type: "line",
        source: "roads",
        filter: ["all", ["!=", ["get", "level"], -1], ["!", ["get", "closed"]]],
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["case", ["has", "color"], ["get", "color"], ["get", "neutral"], "#7c8791", levelColor],
          "line-width": [
            "interpolate",
            ["linear"],
            ["zoom"],
            12,
            ["*", ["case", [">=", ["get", "level"], 3], 1.9, 1.3], ["get", "weight"]],
            16,
            ["*", ["case", [">=", ["get", "level"], 3], 7, 5], ["get", "weight"]],
          ],
        },
      });
      map.addLayer({
        id: "roads-unknown",
        type: "line",
        source: "roads",
        filter: ["all", ["==", ["get", "level"], -1], ["!", ["get", "closed"]]],
        paint: {
          "line-color": CONGESTION[-1].color,
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 1.2, 16, 4],
          "line-dasharray": [1.4, 1.4],
        },
      });
      map.addLayer({
        id: "roads-closed",
        type: "line",
        source: "roads",
        filter: ["get", "closed"],
        paint: {
          "line-color": "#1a2126",
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 2.2, 16, 7],
          "line-dasharray": [1, 0.8],
        },
      });
      map.addLayer({
        id: "roads-highlight",
        type: "line",
        source: "roads",
        filter: ["any", ["get", "highlight"], ["get", "selected"]],
        layout: { "line-cap": "round" },
        paint: {
          "line-color": ["case", ["get", "selected"], "#0e5e6f", "#b7790a"],
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, 5, 16, 14],
          "line-opacity": 0.35,
        },
      });
      map.addLayer({
        id: "routes-casing",
        type: "line",
        source: "routes",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: { "line-color": "#ffffff", "line-width": ["interpolate", ["linear"], ["zoom"], 12, 6, 16, 14] },
      });
      map.addLayer({
        id: "routes-line",
        type: "line",
        source: "routes",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": ["get", "color"],
          "line-width": ["interpolate", ["linear"], ["zoom"], 12, ["get", "w12"], 16, ["get", "w16"]],
          "line-dasharray": ["case", ["get", "dashed"], ["literal", [1.5, 1.2]], ["literal", [1, 0]]],
        },
      });
      map.addLayer({
        id: "markers-halo",
        type: "circle",
        source: "markers",
        paint: { "circle-radius": ["get", "r"], "circle-color": "#ffffff", "circle-stroke-color": ["get", "color"], "circle-stroke-width": 2.5 },
      });
      map.addLayer({
        id: "markers-dot",
        type: "circle",
        source: "markers",
        paint: { "circle-radius": ["*", ["get", "r"], 0.45], "circle-color": ["get", "color"] },
      });
      return true;
    };

    map.on("load", () => {
      addOverlays();
      map.resize();
      map.fitBounds(STUDY_BOUNDS, { padding: 24, duration: 0 });
      setReady(true);
    });
    // after a basemap switch the style is replaced: put the overlays back and re-apply their data
    map.on("style.load", () => {
      if (addOverlays()) setStyleVersion((v) => v + 1);
    });
    map.on("error", (e) => {
      const msg = String((e as { error?: Error }).error?.message ?? "");
      if (import.meta.env.DEV) console.warn("map:", msg);
      if (msg.includes("tile.openstreetmap") || (e as { sourceId?: string }).sourceId === "osm") setTilesFailed(true);
    });

    const roadLayers = ["roads-line", "roads-unknown", "roads-closed"];
    map.on("mousemove", (e) => {
      const feats = map.queryRenderedFeatures(e.point, { layers: [...roadLayers, "markers-halo"].filter((l) => map.getLayer(l)) });
      const road = feats.find((f) => f.layer.id !== "markers-halo");
      const marker = feats.find((f) => f.layer.id === "markers-halo");
      map.getCanvas().style.cursor = handlers.current.picking ? "crosshair" : road || marker ? "pointer" : "";
      setHover(road ? { x: e.point.x, y: e.point.y, id: String(road.properties?.road_id) } : null);
    });
    map.on("mouseleave", () => setHover(null));
    map.on("click", (e: MapMouseEvent) => {
      const h = handlers.current;
      const layers = [...roadLayers, "markers-halo"].filter((l) => map.getLayer(l));
      const feats = map.queryRenderedFeatures([
        [e.point.x - 4, e.point.y - 4],
        [e.point.x + 4, e.point.y + 4],
      ], { layers });
      if (h.picking && h.onMapClick) {
        h.onMapClick({ lon: e.lngLat.lng, lat: e.lngLat.lat });
        return;
      }
      const marker = feats.find((f) => f.layer.id === "markers-halo");
      if (marker && h.onMarkerClick) {
        h.onMarkerClick(String(marker.properties?.id));
        return;
      }
      const road = feats.find((f) => f.layer.id !== "markers-halo");
      if (road && h.onRoadClick) h.onRoadClick(String(road.properties?.road_id));
      else h.onMapClick?.({ lon: e.lngLat.lng, lat: e.lngLat.lat });
    });

    return () => {
      map.remove();
      mapRef.current = null;
    };
  }, []);

  // ---- basemap toggle (keeps overlays: they are re-added on styledata)
  const osmApplied = useRef(false);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || osmApplied.current === osm) return;
    osmApplied.current = osm;
    setTilesFailed(false);
    map.setStyle(baseStyle(osm), { diff: false });
  }, [osm, ready]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    for (const id of ["context-minor", "context-major"]) {
      if (map.getLayer(id)) map.setLayoutProperty(id, "visibility", showContext ? "visible" : "none");
    }
  }, [showContext, ready, styleVersion]);

  // ---- fit the view to the simulated network the first time it arrives
  const fitted = useRef(false);
  const networkBounds = useMemo(() => {
    if (!network?.features.length) return null;
    const b = new maplibregl.LngLatBounds();
    network.features.forEach((f) => f.geometry.coordinates.forEach((c) => b.extend(c)));
    return b;
  }, [network]);
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !networkBounds || fitted.current) return;
    fitted.current = true;
    map.fitBounds(networkBounds, { padding: 32, duration: 0 });
  }, [ready, networkBounds]);

  // ---- roads data
  const highlightKey = (highlightRoadIds ?? []).join("|");
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready || !network) return;
    const hl = new Set(highlightRoadIds ?? []);
    const fc = {
      type: "FeatureCollection" as const,
      features: network.features.map((f) => {
        const s = styles?.get(f.properties.road_id);
        return {
          type: "Feature" as const,
          geometry: f.geometry,
          properties: {
            road_id: f.properties.road_id,
            level: neutral ? 0 : (s?.level ?? -1),
            closed: Boolean(s?.closed),
            neutral: Boolean(neutral && !s?.color),
            weight: s?.weight ?? 1,
            selected: f.properties.road_id === selectedRoadId,
            highlight: hl.has(f.properties.road_id),
            ...(s?.color ? { color: s.color } : {}),
          },
        };
      }),
    };
    const apply = () => (map.getSource("roads") as GeoJSONSource | undefined)?.setData(fc as GJ.FeatureCollection);
    if (map.getSource("roads")) apply();
    else map.once("idle", apply);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [network, styles, selectedRoadId, highlightKey, ready, neutral, styleVersion]);

  // ---- routes
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const order: RouteKind[] = ["muted", "alternative", "baseline", "fastest", "recommended", "emergency", "selected"];
    const sorted = [...(routes ?? [])].sort((a, b) => order.indexOf(a.kind) - order.indexOf(b.kind));
    const fc = {
      type: "FeatureCollection" as const,
      features: sorted.map((r) => {
        const strong = r.kind === "selected" || r.kind === "recommended" || r.kind === "emergency";
        return {
          type: "Feature" as const,
          geometry: r.geometry,
          properties: {
            id: r.id,
            color: ROUTE_COLOR[r.kind],
            w12: strong ? 3.6 : 2.4,
            w16: strong ? 9 : 6,
            dashed: r.kind === "alternative" || r.kind === "baseline" || r.kind === "muted",
          },
        };
      }),
    };
    (map.getSource("routes") as GeoJSONSource | undefined)?.setData(fc as GJ.FeatureCollection);
  }, [routes, ready, styleVersion]);

  // ---- markers
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !ready) return;
    const colors: Record<MarkerKind, string> = {
      origin: "#0e5e6f",
      destination: "#1a2126",
      hospital: "#c62828",
      "hospital-muted": "#b9a8a8",
      incident: "#b7790a",
      closure: "#1a2126",
      alert: "#c62828",
      point: "#1f5fd6",
    };
    const radius: Record<MarkerKind, number> = { origin: 9, destination: 9, hospital: 7, "hospital-muted": 4.5, incident: 7, closure: 7, alert: 6, point: 7 };
    const fc = {
      type: "FeatureCollection" as const,
      features: (markers ?? []).map((m) => ({
        type: "Feature" as const,
        geometry: { type: "Point" as const, coordinates: [m.lon, m.lat] },
        properties: { id: m.id, color: colors[m.kind], r: radius[m.kind], label: m.label ?? "" },
      })),
    };
    (map.getSource("markers") as GeoJSONSource | undefined)?.setData(fc as GJ.FeatureCollection);
  }, [markers, ready, styleVersion]);

  useEffect(() => {
    const map = mapRef.current;
    if (map) map.getCanvas().style.cursor = picking ? "crosshair" : "";
  }, [picking]);

  useImperativeHandle(ref, () => ({
    fitTo(coords, padding = 60) {
      const map = mapRef.current;
      if (!map || coords.length === 0) return;
      const b = coords.reduce((acc, c) => acc.extend(c), new maplibregl.LngLatBounds(coords[0], coords[0]));
      map.fitBounds(b, { padding, maxZoom: 16, duration: 450 });
    },
    reset() {
      mapRef.current?.fitBounds(networkBounds ?? STUDY_BOUNDS, { padding: 32, duration: 450 });
    },
  }));

  const hovered = hover ? byId.get(hover.id) : null;
  const hoverStyle = hover ? styles?.get(hover.id) : null;

  return (
    <div className={cx("isolate overflow-hidden bg-[#efeee9]", /\b(absolute|fixed)\b/.test(className ?? "") ? null : "relative", className)}>
      <div ref={container} style={{ position: "absolute", inset: 0 }} role="region" aria-label={ariaLabel} />

      {!network && (
        <div className="pointer-events-none absolute inset-x-0 top-3 z-10 mx-auto w-fit rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-1.5 text-[12.5px] text-ink-2">
          Loading road network…
        </div>
      )}

      {hovered && interactiveRoads && (
        <div
          className="pointer-events-none absolute z-20 max-w-[260px] rounded-[var(--radius-md)] border border-line bg-surface px-2.5 py-1.5 text-[12px] shadow-[var(--shadow-pop)]"
          style={{ left: Math.min(hover!.x + 14, (container.current?.clientWidth ?? 400) - 270), top: hover!.y + 14 }}
        >
          <div className="font-medium text-ink">{roadName(hovered.properties)}</div>
          <div className="text-ink-3">
            {hoverStyle?.closed
              ? "Closed to traffic"
              : hoverStyle?.detail ?? (neutral ? "" : (CONGESTION[(hoverStyle?.level ?? -1) as keyof typeof CONGESTION] ?? CONGESTION[-1]).label)}
          </div>
        </div>
      )}

      {/* controls */}
      <div className="absolute top-3 right-3 z-10 flex flex-col gap-1.5">
        <div className="flex flex-col overflow-hidden rounded-[var(--radius-md)] border border-line bg-surface shadow-sm">
          <MapBtn label="Zoom in" onClick={() => mapRef.current?.zoomIn()}>
            <Plus className="size-4" />
          </MapBtn>
          <MapBtn label="Zoom out" onClick={() => mapRef.current?.zoomOut()} border>
            <Minus className="size-4" />
          </MapBtn>
          <MapBtn label="Show the whole study area" onClick={() => mapRef.current?.fitBounds(networkBounds ?? STUDY_BOUNDS, { padding: 32, duration: 450 })} border>
            <LocateFixed className="size-4" />
          </MapBtn>
        </div>
        <div className="relative">
          <div className="overflow-hidden rounded-[var(--radius-md)] border border-line bg-surface shadow-sm">
            <MapBtn label="Map layers" onClick={() => setLayersOpen((o) => !o)} expanded={layersOpen}>
              <Layers className="size-4" />
            </MapBtn>
          </div>
          {layersOpen && (
            <div className="absolute top-0 right-10 w-56 rounded-[var(--radius-md)] border border-line bg-surface p-3 text-[12.5px] shadow-[var(--shadow-pop)]">
              <div className="eyebrow mb-2">Base map</div>
              <label className="flex items-center gap-2 py-1">
                <input type="checkbox" checked={showContext} onChange={(e) => setShowContext(e.target.checked)} />
                Street context (offline)
              </label>
              <label className="flex items-center gap-2 py-1">
                <input type="checkbox" checked={osm} onChange={(e) => setOsm(e.target.checked)} />
                OpenStreetMap tiles (needs internet)
              </label>
              {osm && tilesFailed && <div className="mt-1 text-[12px] text-bad">Tiles could not be loaded. The offline map still works.</div>}
            </div>
          )}
        </div>
      </div>

      {legend && <div className="absolute bottom-3 left-3 z-10">{legend}</div>}
      {overlay}
    </div>
  );
});

function MapBtn({ label, onClick, children, border, expanded }: { label: string; onClick: () => void; children: ReactNode; border?: boolean; expanded?: boolean }) {
  return (
    <button
      type="button"
      aria-label={label}
      title={label}
      aria-expanded={expanded}
      onClick={onClick}
      className={cx("grid size-8 place-items-center text-ink-2 hover:bg-surface-2 hover:text-ink", border && "border-t border-line")}
    >
      {children}
    </button>
  );
}

/** Congestion legend with shapes as well as colours. */
export function CongestionLegend({ title = "Traffic now", compact }: { title?: string; compact?: boolean }) {
  const items: [number, string][] = [
    [0, CONGESTION[0].label],
    [1, CONGESTION[1].label],
    [2, CONGESTION[2].label],
    [3, CONGESTION[3].label],
    [4, CONGESTION[4].label],
  ];
  return (
    <div className="rounded-[var(--radius-md)] border border-line bg-surface/95 px-3 py-2 text-[11.5px] shadow-sm">
      <div className="eyebrow mb-1.5">{title}</div>
      <ul className={cx("grid gap-x-3 gap-y-1", compact ? "grid-cols-2" : "grid-cols-1")}>
        {items.map(([l, label]) => (
          <li key={l} className="flex items-center gap-2 text-ink-2">
            <span className="inline-block h-[3px] w-5 rounded-full" style={{ background: CONGESTION[l as 0].color, height: l >= 3 ? 5 : 3 }} />
            {label}
          </li>
        ))}
        <li className="flex items-center gap-2 text-ink-2">
          <span className="inline-block w-5 border-t-[3px] border-dashed" style={{ borderColor: CONGESTION[-1].color }} />
          No reading
        </li>
        <li className="flex items-center gap-2 text-ink-2">
          <span className="inline-block w-5 border-t-[4px] border-dotted border-ink" />
          Closed
        </li>
      </ul>
    </div>
  );
}
