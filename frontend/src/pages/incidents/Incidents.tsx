/**
 * Page 7 — Incident Management.
 * Traffic operators record accidents, works and closures on the simulated network. Every change
 * takes effect immediately: routing avoids closed roads and slows reduced-capacity roads.
 * Everyone else sees the same list read-only.
 */

import { useMutation, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Construction, MousePointerClick, Pencil, Plus, TriangleAlert, XCircle } from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { api, describeError } from "@/api/client";
import { invalidateRoadState, useAlerts, useIncidents, useNetwork, useTraffic } from "@/api/queries";
import type { Incident, IncidentSeverity, IncidentType, RoadFeature } from "@/api/types";
import { useAuth } from "@/app/session";
import { Dialog } from "@/components/Dialog";
import { PageHeader } from "@/components/PageHeader";
import { RequireRole } from "@/components/RequireRole";
import { Badge, Button, EmptyState, ErrorState, Field, KeyValue, Loading, Notice, Panel, ProvenanceTag, Segmented, cx, inputClass } from "@/components/ui";
import { ALERT_LEVEL, INCIDENT_TYPES, fmtDateTime, fmtTime, roadName } from "@/lib/format";
import { CongestionLegend, RoadMap, type MapMarker, type RoadMapHandle } from "@/map/RoadMap";
import { roadMidpoint, useRoadIndex, useTrafficStyles } from "@/map/styles";
import { RoadSearch } from "./RoadSearch";

type Tab = "active" | "scheduled" | "cleared";

const CLOSURE_TYPES: IncidentType[] = ["complete_road_closure", "road_closure"];
const SEVERITY_LABEL: Record<IncidentSeverity, string> = { low: "Low", medium: "Medium", high: "High", closure: "Closure" };
const DURATIONS = [15, 30, 45, 60, 90, 120, 180, 240, 360, 720];

function capacityText(cap: number, closed?: boolean) {
  if (closed || cap === 0) return "Closed to traffic";
  return `Road keeps ${Math.round(cap * 100)} % of its capacity`;
}

export default function Incidents() {
  const qc = useQueryClient();
  const auth = useAuth();
  const canEdit = auth.can("traffic_operator");
  const [params, setParams] = useSearchParams();
  const [tab, setTab] = useState<Tab>("active");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [draftRoad, setDraftRoad] = useState<string | null>(params.get("road"));
  const [creating, setCreating] = useState<boolean>(Boolean(params.get("road")));
  const [feedback, setFeedback] = useState<{ tone: "good" | "bad"; text: string } | null>(null);
  const [editing, setEditing] = useState<Incident | null>(null);
  const [clearing, setClearing] = useState<Incident | null>(null);
  const mapRef = useRef<RoadMapHandle>(null);

  const network = useNetwork();
  const traffic = useTraffic();
  const alerts = useAlerts();
  const list = useIncidents(tab);
  const roads = useRoadIndex(network.data);
  const styles = useTrafficStyles(traffic.data?.edges);

  const items = useMemo(() => list.data?.items ?? [], [list.data]);
  const selected = items.find((i) => i.incident_id === selectedId) ?? null;
  const focusRoadId = creating ? draftRoad : (selected?.road_id ?? null);

  // honour ?road= from other pages once the network is loaded
  useEffect(() => {
    const r = params.get("road");
    if (r && network.data) {
      const f = roads.get(r);
      if (f) mapRef.current?.fitTo(f.geometry.coordinates, 200);
      params.delete("road");
      setParams(params, { replace: true });
    }
  }, [network.data, roads, params, setParams]);

  const markers: MapMarker[] = useMemo(
    () =>
      items.flatMap((i) => {
        const f = roads.get(i.road_id);
        if (!f) return [];
        const [lon, lat] = roadMidpoint(f);
        return [{ id: i.incident_id, lon, lat, kind: i.closed ? ("closure" as const) : ("incident" as const) }];
      }),
    [items, roads],
  );

  function focusRoad(roadId: string) {
    const f = roads.get(roadId);
    if (f) mapRef.current?.fitTo(f.geometry.coordinates, 200);
  }

  function onRoadClick(roadId: string) {
    if (creating) {
      setDraftRoad(roadId);
      return;
    }
    const inc = items.find((i) => i.road_id === roadId);
    setSelectedId(inc ? inc.incident_id : null);
    if (!inc && canEdit) {
      setDraftRoad(roadId);
      setCreating(true);
    }
  }

  const afterChange = (text: string) => {
    invalidateRoadState(qc);
    setFeedback({ tone: "good", text });
  };

  const clearMut = useMutation({
    mutationFn: (inc: Incident) => api<void>(`/incidents/${encodeURIComponent(inc.incident_id)}`, { method: "DELETE" }),
    onSuccess: (_d, inc) => {
      setClearing(null);
      setSelectedId(null);
      afterChange(`Incident on ${roadName(roads.get(inc.road_id)?.properties)} cleared. The road is back to normal capacity; traffic and routes are refreshed.`);
    },
  });

  const roadAlerts = useMemo(() => (alerts.data ?? []).filter((a) => a.road_id === focusRoadId), [alerts.data, focusRoadId]);
  const focusFeature = focusRoadId ? roads.get(focusRoadId) : undefined;

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <PageHeader
        title="Incidents"
        lead="Accidents, breakdowns, works and closures on the simulated network. Changes take effect immediately in traffic, routing and alerts."
        tags={
          <>
            <ProvenanceTag kind="simulation" />
            <ProvenanceTag kind="geographic" />
          </>
        }
        help={{
          body: (
            <>
              <p>
                An incident reduces how much traffic a road can carry. A closure (0 % capacity) removes the road from routing. TransitIQ applies the change at once:
                routes avoid closed roads, reduced-capacity roads get slower travel times, and the Command Center and alerts update.
              </p>
              <p>
                Incidents here are <strong>operator inputs to the simulation</strong>. They are not reports of real events in Dhaka, and only the 517 simulated road
                segments can carry an incident.
              </p>
              <p>
                To add one, sign in as a traffic operator, choose <strong>Report incident</strong>, then click a road on the map or search for it by name. Every change
                is recorded in the server&apos;s audit log with the operator&apos;s name.
              </p>
            </>
          ),
        }}
        actions={
          canEdit && !creating ? (
            <Button
              variant="primary"
              icon={<Plus className="size-4" aria-hidden />}
              onClick={() => {
                setCreating(true);
                setSelectedId(null);
                setFeedback(null);
              }}
            >
              Report incident
            </Button>
          ) : undefined
        }
      />

      <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
        <div className="relative min-h-[380px] flex-1">
          <RoadMap
            ref={mapRef}
            ariaLabel="Incident map"
            className="absolute inset-0"
            network={network.data}
            styles={styles}
            selectedRoadId={focusRoadId}
            highlightRoadIds={items.map((i) => i.road_id)}
            markers={markers}
            onRoadClick={onRoadClick}
            onMarkerClick={(id) => {
              const inc = items.find((i) => i.incident_id === id);
              if (inc) {
                setCreating(false);
                setSelectedId(inc.incident_id);
                focusRoad(inc.road_id);
              }
            }}
            legend={<CongestionLegend />}
            overlay={
              <>
                {creating && (
                  <div className="absolute top-3 left-3 z-10 flex items-center gap-2 rounded-[var(--radius-md)] border border-accent/40 bg-surface px-3 py-2 text-[12.5px] text-ink shadow-sm">
                    <MousePointerClick className="size-4 text-accent" aria-hidden />
                    {draftRoad ? "Road selected. Click another road to change it." : "Click the road where the incident is."}
                  </div>
                )}
                {(network.isError || traffic.isError) && (
                  <div className="absolute inset-x-3 top-16 z-20 max-w-lg">
                    <ErrorState error={network.error ?? traffic.error} onRetry={() => (network.refetch(), traffic.refetch())} />
                  </div>
                )}
              </>
            }
          />
        </div>

        <aside className="scroll-thin flex w-full shrink-0 flex-col gap-3 overflow-y-auto border-line bg-canvas p-3 lg:w-[400px] lg:border-l">
          {feedback && (
            <Notice tone={feedback.tone} icon={feedback.tone === "good" ? <CheckCircle2 className="size-4" /> : <XCircle className="size-4" />}>
              <div className="flex items-start justify-between gap-2">
                <span>{feedback.text}</span>
                <button type="button" className="text-[12px] underline" onClick={() => setFeedback(null)}>
                  Dismiss
                </button>
              </div>
            </Notice>
          )}

          {creating && (
            <RequireRole role="traffic_operator" action="Reporting an incident">
              <CreateForm
                roads={network.data?.features ?? []}
                road={draftRoad ? roads.get(draftRoad) : undefined}
                onRoad={(id) => {
                  setDraftRoad(id);
                  focusRoad(id);
                }}
                onCancel={() => {
                  setCreating(false);
                  setDraftRoad(null);
                }}
                onCreated={(inc) => {
                  setCreating(false);
                  setDraftRoad(null);
                  setTab(inc.status === "scheduled" ? "scheduled" : "active");
                  setSelectedId(inc.incident_id);
                  afterChange(
                    `${INCIDENT_TYPES[inc.type] ?? inc.type} recorded on ${roadName(roads.get(inc.road_id)?.properties)} until ${fmtTime(inc.end)}. ${
                      inc.closed ? "Routes now avoid this road." : "Routes now use the reduced capacity."
                    }`,
                  );
                }}
              />
            </RequireRole>
          )}

          {!creating && selected && (
            <Panel>
              <IncidentDetail inc={selected} road={roads.get(selected.road_id)} />
              {canEdit && selected.status !== "cleared" && (
                <div className="flex gap-2 border-t border-line px-4 py-2.5">
                  <Button size="sm" icon={<Pencil className="size-3.5" aria-hidden />} onClick={() => setEditing(selected)}>
                    Edit
                  </Button>
                  <Button size="sm" variant="danger" icon={<XCircle className="size-3.5" aria-hidden />} onClick={() => setClearing(selected)}>
                    Clear incident
                  </Button>
                </div>
              )}
            </Panel>
          )}

          {focusFeature && (
            <Panel>
              <div className="border-b border-line px-4 py-2.5">
                <h2 className="text-[13.5px] font-semibold">Alerts on this road</h2>
                <p className="truncate text-[12px] text-ink-3">{roadName(focusFeature.properties)}</p>
              </div>
              {alerts.isError ? (
                <ErrorState error={alerts.error} onRetry={() => alerts.refetch()} compact className="m-3" />
              ) : roadAlerts.length === 0 ? (
                <p className="px-4 py-3 text-[12.5px] text-ink-3">No active alert on this road.</p>
              ) : (
                <ul className="divide-y divide-line">
                  {roadAlerts.map((a) => (
                    <li key={a.alert_id} className="flex items-center justify-between gap-2 px-4 py-2 text-[12.5px]">
                      <span className="text-ink-2">
                        {a.kind === "forecast" ? `May become ${ALERT_LEVEL[a.level].label.toLowerCase()} within ${a.horizon_min} min` : `${ALERT_LEVEL[a.level].label} now`}
                      </span>
                      <Badge tone={ALERT_LEVEL[a.level].tone}>{a.kind === "forecast" ? "Forecast" : ALERT_LEVEL[a.level].label}</Badge>
                    </li>
                  ))}
                </ul>
              )}
            </Panel>
          )}

          <Panel>
            <div className="border-b border-line px-4 py-2.5">
              <div className="flex items-center justify-between">
                <h2 className="text-[13.5px] font-semibold">Incident log</h2>
                <span className="num text-[12px] text-ink-3">{list.data ? `${list.data.pagination.total ?? items.length} ${tab}` : ""}</span>
              </div>
              <Segmented<Tab>
                className="mt-2"
                label="Incident status"
                size="sm"
                value={tab}
                onChange={(t) => {
                  setTab(t);
                  setSelectedId(null);
                }}
                options={[
                  { value: "active", label: "Active" },
                  { value: "scheduled", label: "Scheduled" },
                  { value: "cleared", label: "Cleared" },
                ]}
              />
            </div>
            {list.isLoading ? (
              <Loading label="Loading incidents" />
            ) : list.isError ? (
              <ErrorState error={list.error} onRetry={() => list.refetch()} compact className="m-3" />
            ) : items.length === 0 ? (
              <EmptyState
                icon={<Construction className="size-5" />}
                title={tab === "active" ? "No active incidents" : tab === "scheduled" ? "No scheduled incidents" : "No cleared incidents yet"}
                body={canEdit ? "Use “Report incident” to add one." : "Traffic operators can add accidents, works or closures."}
              />
            ) : (
              <ul className="divide-y divide-line">
                {items.map((i) => (
                  <li key={i.incident_id}>
                    <button
                      type="button"
                      aria-pressed={i.incident_id === selectedId}
                      onClick={() => {
                        setCreating(false);
                        setSelectedId(i.incident_id);
                        focusRoad(i.road_id);
                      }}
                      className={cx("flex w-full items-start gap-2.5 px-4 py-2.5 text-left hover:bg-surface-2", i.incident_id === selectedId && "bg-accent-soft")}
                    >
                      <TriangleAlert className={cx("mt-0.5 size-4 shrink-0", i.closed ? "text-ink" : "text-caution")} aria-hidden />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate text-[13px] font-medium text-ink">{roadName(roads.get(i.road_id)?.properties)}</span>
                        <span className="block text-[12px] text-ink-3">
                          {INCIDENT_TYPES[i.type] ?? i.type} · {capacityText(i.capacity_multiplier, i.closed)}
                        </span>
                        <span className="num block text-[11.5px] text-ink-3">
                          {i.status === "cleared" ? `cleared ${fmtDateTime(i.cleared_at ?? i.end)}` : `${fmtDateTime(i.start)} – ${fmtTime(i.end)}`}
                        </span>
                      </span>
                      {i.severity && <Badge tone={i.closed || i.severity === "high" ? "bad" : i.severity === "medium" ? "caution" : "neutral"}>{SEVERITY_LABEL[i.severity]}</Badge>}
                    </button>
                  </li>
                ))}
              </ul>
            )}
            {!canEdit && (
              <div className="border-t border-line px-4 py-2.5">
                <RequireRole role="traffic_operator" action="Reporting, editing or clearing incidents">
                  <span />
                </RequireRole>
              </div>
            )}
          </Panel>
        </aside>
      </div>

      {editing && (
        <EditDialog
          inc={editing}
          roadLabel={roadName(roads.get(editing.road_id)?.properties)}
          onClose={() => setEditing(null)}
          onSaved={(inc) => {
            setEditing(null);
            afterChange(`Incident on ${roadName(roads.get(inc.road_id)?.properties)} updated: ${capacityText(inc.capacity_multiplier, inc.closed).toLowerCase()} until ${fmtTime(inc.end)}.`);
          }}
        />
      )}

      <Dialog
        open={Boolean(clearing)}
        onClose={() => setClearing(null)}
        title="Clear this incident?"
        description={clearing ? `${INCIDENT_TYPES[clearing.type] ?? clearing.type} on ${roadName(roads.get(clearing.road_id)?.properties)}` : undefined}
        footer={
          <>
            <Button variant="ghost" onClick={() => setClearing(null)}>
              Keep it
            </Button>
            <Button variant="danger" busy={clearMut.isPending} onClick={() => clearing && clearMut.mutate(clearing)}>
              Clear incident
            </Button>
          </>
        }
      >
        <p className="text-[13px] text-ink-2">The road returns to its normal capacity straight away, and routes may use it again. The incident stays in the log as cleared.</p>
        {clearMut.isError && <ErrorState error={clearMut.error} compact className="mt-3" />}
      </Dialog>
    </div>
  );
}

function IncidentDetail({ inc, road }: { inc: Incident; road: RoadFeature | undefined }) {
  return (
    <div className="px-4 py-3">
      <div className="eyebrow">Incident</div>
      <h3 className="mt-0.5 truncate text-[15px] font-semibold text-ink">{roadName(road?.properties)}</h3>
      <div className="mt-1 flex flex-wrap items-center gap-1.5">
        <Badge tone={inc.status === "active" ? (inc.closed ? "bad" : "caution") : "neutral"}>{inc.status === "active" ? "Active" : inc.status === "scheduled" ? "Scheduled" : "Cleared"}</Badge>
        <span className="text-[12.5px] text-ink-2">{INCIDENT_TYPES[inc.type] ?? inc.type}</span>
      </div>
      <p className="mt-2 text-[13px] text-ink-2">
        {inc.status === "cleared"
          ? "This incident has been cleared; the road is back to normal capacity."
          : inc.closed
            ? "The road is closed. Routes avoid it until the incident ends or is cleared."
            : `${capacityText(inc.capacity_multiplier)}. Traffic on it is slower and routes take that into account.`}
      </p>
      <KeyValue
        className="mt-3"
        rows={[
          ["Capacity", inc.closed ? "0 % (closed)" : `${Math.round(inc.capacity_multiplier * 100)} %`],
          ["Severity", inc.severity ? SEVERITY_LABEL[inc.severity] : "—"],
          ["Starts", fmtDateTime(inc.start)],
          ["Ends", fmtDateTime(inc.end)],
          ["Duration", `${inc.duration_min} min`],
          ...(inc.created_by ? ([["Recorded by", inc.created_by]] as [string, string][]) : []),
          ...(inc.clear_reason ? ([["Cleared because", inc.clear_reason]] as [string, string][]) : []),
        ]}
      />
      {inc.description && <p className="mt-2 rounded-[var(--radius-sm)] bg-surface-2 px-2.5 py-1.5 text-[12.5px] text-ink-2">{inc.description}</p>}
    </div>
  );
}

function CreateForm({
  roads,
  road,
  onRoad,
  onCancel,
  onCreated,
}: {
  roads: RoadFeature[];
  road: RoadFeature | undefined;
  onRoad: (roadId: string) => void;
  onCancel: () => void;
  onCreated: (inc: Incident) => void;
}) {
  const [type, setType] = useState<IncidentType>("major_accident");
  const [keep, setKeep] = useState(30); // % of capacity kept
  const [severity, setSeverity] = useState<IncidentSeverity | "auto">("auto");
  const [duration, setDuration] = useState(60);
  const [description, setDescription] = useState("");
  const [roadError, setRoadError] = useState<string | null>(null);
  const isClosure = CLOSURE_TYPES.includes(type) || keep === 0;

  const create = useMutation({
    mutationFn: () =>
      api<Incident>("/incidents", {
        method: "POST",
        body: {
          road_id: road!.properties.road_id,
          type,
          capacity_multiplier: isClosure ? 0 : keep / 100,
          duration_min: duration,
          ...(severity !== "auto" ? { severity } : {}),
          ...(description.trim() ? { description: description.trim() } : {}),
        },
      }),
    onSuccess: onCreated,
  });

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!road) {
      setRoadError("Choose the road first: click it on the map or search for it.");
      return;
    }
    setRoadError(null);
    create.mutate();
  }

  return (
    <Panel>
      <div className="border-b border-line px-4 py-2.5">
        <h2 className="text-[13.5px] font-semibold">Report an incident</h2>
        <p className="text-[12px] text-ink-3">It applies to the simulation straight away.</p>
      </div>
      <form onSubmit={submit} className="space-y-3 px-4 py-3">
        <div className="space-y-1.5">
          <div className="text-[12.5px] font-medium text-ink-2">Road</div>
          {road ? (
            <div className="rounded-[var(--radius-md)] border border-accent/40 bg-accent-soft px-3 py-2">
              <div className="truncate text-[13px] font-medium text-ink">{roadName(road.properties)}</div>
              <div className="text-[11.5px] text-ink-3 capitalize">{road.properties.highway_class.replace(/_/g, " ")} · click another road to change</div>
            </div>
          ) : (
            <div className="rounded-[var(--radius-md)] border border-dashed border-line-strong px-3 py-2 text-[12.5px] text-ink-3">Click a road on the map, or search:</div>
          )}
          <RoadSearch roads={roads} onPick={onRoad} />
          {roadError && (
            <div className="text-[12px] text-bad" role="alert">
              {roadError}
            </div>
          )}
        </div>

        <Field label="What happened" htmlFor="inc-type">
          <select
            id="inc-type"
            className={inputClass}
            value={type}
            onChange={(e) => {
              const t = e.target.value as IncidentType;
              setType(t);
              if (CLOSURE_TYPES.includes(t)) setKeep(0);
              else if (keep === 0) setKeep(30);
            }}
          >
            {Object.entries(INCIDENT_TYPES).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </select>
        </Field>

        <Field label="How much traffic can still pass" htmlFor="inc-cap" hint={isClosure ? "The road will be closed and removed from routing." : undefined}>
          <input
            id="inc-cap"
            type="range"
            min={0}
            max={90}
            step={10}
            value={isClosure ? 0 : keep}
            disabled={CLOSURE_TYPES.includes(type)}
            onChange={(e) => setKeep(Number(e.target.value))}
            aria-valuetext={capacityText(isClosure ? 0 : keep / 100)}
            className="w-full accent-[var(--color-accent)]"
          />
          <div className={cx("text-[12.5px] font-medium", isClosure ? "text-bad" : "text-ink")}>{capacityText(isClosure ? 0 : keep / 100)}</div>
        </Field>

        <div className="grid grid-cols-2 gap-3">
          <Field label="Expected duration" htmlFor="inc-dur">
            <select id="inc-dur" className={inputClass} value={duration} onChange={(e) => setDuration(Number(e.target.value))}>
              {DURATIONS.map((d) => (
                <option key={d} value={d}>
                  {d < 60 ? `${d} min` : `${d / 60} h`}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Severity" htmlFor="inc-sev">
            <select id="inc-sev" className={inputClass} value={severity} onChange={(e) => setSeverity(e.target.value as IncidentSeverity | "auto")}>
              <option value="auto">Automatic (from type)</option>
              {(Object.keys(SEVERITY_LABEL) as IncidentSeverity[]).map((s) => (
                <option key={s} value={s}>
                  {SEVERITY_LABEL[s]}
                </option>
              ))}
            </select>
          </Field>
        </div>

        <Field label="Note (optional)" htmlFor="inc-note" hint="Visible to other operators. Do not enter personal information.">
          <textarea id="inc-note" maxLength={280} rows={2} className={cx(inputClass, "h-auto py-1.5")} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>

        <p className="text-[12px] text-ink-3">Starts now, at the current time on the server.</p>

        {create.isError && <ErrorState error={create.error} compact />}

        <div className="flex justify-end gap-2 pt-1">
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
          <Button variant="primary" type="submit" busy={create.isPending}>
            {isClosure ? "Close road" : "Record incident"}
          </Button>
        </div>
      </form>
    </Panel>
  );
}

function EditDialog({ inc, roadLabel, onClose, onSaved }: { inc: Incident; roadLabel: string; onClose: () => void; onSaved: (inc: Incident) => void }) {
  const wasClosed = Boolean(inc.closed);
  const [keep, setKeep] = useState(Math.round(inc.capacity_multiplier * 100));
  const [severity, setSeverity] = useState<IncidentSeverity | "">(inc.severity ?? "");
  const [duration, setDuration] = useState(inc.duration_min);
  const [description, setDescription] = useState(inc.description ?? "");

  const save = useMutation({
    mutationFn: () =>
      api<Incident>(`/incidents/${encodeURIComponent(inc.incident_id)}`, {
        method: "PATCH",
        body: {
          ...(wasClosed ? {} : { capacity_multiplier: keep / 100 }),
          duration_min: duration,
          ...(severity ? { severity } : {}),
          description: description.trim() || null,
        },
      }),
    onSuccess: onSaved,
  });

  const durationOptions = DURATIONS.includes(inc.duration_min) ? DURATIONS : [...DURATIONS, inc.duration_min].sort((a, b) => a - b);

  return (
    <Dialog
      open
      onClose={onClose}
      title="Edit incident"
      description={`${INCIDENT_TYPES[inc.type] ?? inc.type} on ${roadLabel}`}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="primary" busy={save.isPending} onClick={() => save.mutate()}>
            Save changes
          </Button>
        </>
      }
    >
      <div className="space-y-3">
        {wasClosed ? (
          <Notice tone="neutral">This is a closure. To reopen the road, clear the incident instead.</Notice>
        ) : (
          <Field label="How much traffic can still pass" htmlFor="edit-cap">
            <input
              id="edit-cap"
              type="range"
              min={10}
              max={90}
              step={10}
              value={keep}
              onChange={(e) => setKeep(Number(e.target.value))}
              aria-valuetext={capacityText(keep / 100)}
              className="w-full accent-[var(--color-accent)]"
            />
            <div className="text-[12.5px] font-medium text-ink">{capacityText(keep / 100)}</div>
          </Field>
        )}
        <div className="grid grid-cols-2 gap-3">
          <Field label="Total duration" htmlFor="edit-dur" hint="Counted from the original start">
            <select id="edit-dur" className={inputClass} value={duration} onChange={(e) => setDuration(Number(e.target.value))}>
              {durationOptions.map((d) => (
                <option key={d} value={d}>
                  {d < 60 ? `${d} min` : `${+(d / 60).toFixed(2)} h`}
                </option>
              ))}
            </select>
          </Field>
          <Field label="Severity" htmlFor="edit-sev">
            <select id="edit-sev" className={inputClass} value={severity} onChange={(e) => setSeverity(e.target.value as IncidentSeverity)}>
              {(Object.keys(SEVERITY_LABEL) as IncidentSeverity[]).map((s) => (
                <option key={s} value={s}>
                  {SEVERITY_LABEL[s]}
                </option>
              ))}
            </select>
          </Field>
        </div>
        <Field label="Note" htmlFor="edit-note">
          <textarea id="edit-note" maxLength={280} rows={2} className={cx(inputClass, "h-auto py-1.5")} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        {save.isError && <ErrorState error={save.error} compact />}
        {save.isError && describeError(save.error).title === "Request not accepted" && (
          <p className="text-[12px] text-ink-3">The server refused the change; nothing was modified.</p>
        )}
      </div>
    </Dialog>
  );
}
