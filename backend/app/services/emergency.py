"""Emergency routing service (F09, F19): E1 / E2 / E3 as defined in docs/evaluation.md.

* **E1 normal routing**: the route a normal vehicle takes (strategy B cost: latest observed
  travel time).
* **E2 emergency-aware routing**: time-dependent predicted travel times (current times when
  no forecast is available), restricted to the road access profile of the vehicle class
  (``emergency_vehicle_profiles.json``, simulation assumptions, not Dhaka operating rules),
  plus up to two legal alternatives.
* **E3 simulated signal priority**: needs an ACTIVE simulation because priority changes the
  delay of cross streets. Online, the service returns only an **upper-bound estimate**: the
  E2 route with the free-flow time on its signal-controlled approaches. Measured E3 effects
  (including the delay imposed on other traffic) come from the engine experiments
  (``experiments/phase2b``). No real traffic signal is controlled.

Destinations are only OSM hospitals that are reachable on the simulated network
(``network_accessible``; 90 of 250). Bed capacity and emergency readiness are not known.
Unreachable requests are reported as unreachable; no route is ever invented.
"""

from __future__ import annotations

import math
import threading
import uuid
from typing import Any

import numpy as np

from app.core.errors import AppError
from app.data.context import DatasetContext
from app.domains.base import ServiceStatus
from app.domains.operations import EMERGENCY_INFO, EmergencyRequestCreate, EmergencyResponse
from app.routing.graph import RoutingGraph
from app.services.routing import RoutingEngine

ACCESS_CLASSES = {
    "fire_service": {"trunk", "primary", "secondary", "tertiary",
                     "trunk_link", "primary_link", "secondary_link", "tertiary_link"},
}
SIGNAL_CONTROL = {"signalized", "potentially_signalized"}
MAX_CANDIDATE_HOSPITALS = 12


class EmergencyServiceImpl:
    info = EMERGENCY_INFO
    implementation = "E1/E2 routing + E3 upper-bound estimate (active-engine E3 in experiments)"

    def __init__(self, ctx: DatasetContext, graph: RoutingGraph, engine: RoutingEngine) -> None:
        self.ctx, self.graph, self.engine = ctx, graph, engine
        h = ctx.table("datasets/supplementary/hospitals.parquet")
        self.hospitals = h[h["network_accessible"]].reset_index(drop=True)
        self.all_hospitals = h
        prof = ctx.json("datasets/supplementary/emergency_vehicle_profiles.json")
        self.profiles = {p["vehicle_class"]: p for p in prof["profiles"]}
        self._results: dict[str, EmergencyResponse] = {}
        self._lock = threading.Lock()
        from pyproj import Transformer

        tf = Transformer.from_crs(4326, 32646, always_xy=True)
        self._hx, self._hy = tf.transform(self.hospitals["longitude"].to_numpy(), self.hospitals["latitude"].to_numpy())
        self._tf = tf

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    def _banned_for(self, vehicle_class: str) -> frozenset[int]:
        allowed = ACCESS_CLASSES.get(vehicle_class)
        if not allowed:
            return frozenset()
        return frozenset(int(i) for i in np.flatnonzero(~np.isin(self.graph.highway_class, list(allowed))))

    def facilities(self, origin_lat: float, origin_lon: float, limit: int = 10) -> dict[str, Any]:
        o, snap_m = self.graph.snap(origin_lat, origin_lon, "origin")
        interval = self.ctx.clock.current_interval()
        rows = self._rank(o, interval, frozenset(), limit)
        return {"origin_node": o, "snap_distance_m": round(snap_m, 1), "facilities": rows,
                "accessible_hospitals": len(self.hospitals), "osm_hospitals": len(self.all_hospitals),
                "note": "network-accessible OSM hospitals only; capacity and readiness unknown"}

    def _rank(self, o: int, interval: int, banned: frozenset[int], limit: int) -> list[dict[str, Any]]:
        ox, oy = self._tf.transform(*self.graph.node_coord(o))
        d2 = (self._hx - ox) ** 2 + (self._hy - oy) ** 2
        order = np.argsort(d2)[:MAX_CANDIDATE_HOSPITALS]
        snap = self.engine.state.snapshot(interval)
        w = snap.tt_route.copy()
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed)) | banned
        out = []
        for k in order:
            h = self.hospitals.iloc[int(k)]
            node = int(h["access_sim_node"])
            r = self.graph.shortest(o, node, w, banned_edges=closed) if node != o else None
            out.append({"hospital_id": h["hospital_id"], "name": h["name_en"] if isinstance(h["name_en"], str) else h["name"],
                        "access_node": node, "straight_line_m": round(float(math.sqrt(d2[k])), 0),
                        "reachable": r is not None or node == o,
                        "eta_s": round(float(self.engine.eta(r.edges, interval)["eta_s"]), 1) if r else (0.0 if node == o else None),
                        "emergency_service_status": h["emergency_service_status"]})
        out.sort(key=lambda x: (x["eta_s"] is None, x["eta_s"] or 0))
        return out[:limit]

    def submit(self, request: EmergencyRequestCreate, actor: str) -> EmergencyResponse:
        vclass = request.vehicle_class
        if vclass not in self.profiles:
            raise AppError(422, "VALIDATION_ERROR", "unknown vehicle_class",
                           {"vehicle_class": vclass, "known": sorted(self.profiles)})
        o, snap_m = self.graph.snap(request.origin.lat, request.origin.lon, "origin")
        interval = self.ctx.clock.current_interval()
        banned = self._banned_for(vclass)
        if request.hospital_id:
            sel = self.hospitals[self.hospitals["hospital_id"] == request.hospital_id]
            if sel.empty:
                known = request.hospital_id in set(self.all_hospitals["hospital_id"])
                raise AppError(422, "OUT_OF_COVERAGE",
                               "hospital is not reachable on the simulated network" if known else "unknown hospital",
                               {"hospital_id": request.hospital_id})
            target = {"hospital_id": request.hospital_id, "access_node": int(sel.iloc[0]["access_sim_node"]),
                      "name": sel.iloc[0]["name"]}
            selection = "requested hospital"
        else:
            ranked = [r for r in self._rank(o, interval, banned, MAX_CANDIDATE_HOSPITALS) if r["reachable"]]
            if not ranked:
                resp = EmergencyResponse(request_id=f"EMR-{uuid.uuid4().hex[:10]}", hospital_id=None, results=[{
                    "strategy": s.value, "status": "unreachable",
                    "reason": "no network-accessible hospital reachable under current closures and access profile"}
                    for s in request.strategies])
                self._store(resp)
                return resp
            target, selection = ranked[0], "fastest reachable network-accessible hospital (current times)"
        d = int(target["access_node"])
        results = []
        for s in request.strategies:
            results.append(self._strategy(s.value, o, d, interval, vclass, banned))
        resp = EmergencyResponse(request_id=f"EMR-{uuid.uuid4().hex[:10]}", hospital_id=target["hospital_id"],
                                 results=results)
        resp_meta = {"origin_node": o, "snap_distance_m": round(snap_m, 1), "hospital_name": target.get("name"),
                     "selection": selection, "vehicle_class": vclass, "requested_by": actor,
                     "replay_time": self.ctx.timestamp_of(interval).isoformat(), "time_basis": "replay",
                     "profile_note": self.profiles[vclass]["road_access_profile"] + " (simulation assumption)"}
        for r in resp.results:
            r.setdefault("context", resp_meta)
        self._store(resp)
        return resp

    def _strategy(self, s: str, o: int, d: int, interval: int, vclass: str, banned: frozenset[int]) -> dict[str, Any]:
        eng = self.engine
        snap = eng.state.snapshot(interval)
        closed = frozenset(int(i) for i in np.flatnonzero(snap.closed))
        if o == d:
            return {"strategy": s, "status": "served", "eta_s": 0.0, "road_ids": [], "note": "origin at hospital access node"}
        if s == "E1":
            w = snap.tt_route
            ban = closed  # a normal vehicle ignores the emergency access profile
        else:
            w, _, _, _ = eng.predicted_tt(interval, 15, snap.tt_route)
            ban = closed | banned
        r = self.graph.shortest(o, d, w, banned_edges=ban)
        if r is None:
            return {"strategy": s, "status": "unreachable",
                    "reason": "no legal route under current closures" + (" and the vehicle access profile" if s != "E1" else "")}
        problems = self.graph.validate(r.edges, o, d, closed)
        if problems:
            return {"strategy": s, "status": "rejected", "reason": "; ".join(problems)}
        info = eng.eta(r.edges, interval)
        out: dict[str, Any] = {
            "strategy": s, "status": "served", "road_ids": [self.graph.road_id[e] for e in r.edges],
            "geometry": {"type": "LineString", "coordinates": self.graph.route_geometry(r.edges)},
            "distance_m": round(float(self.graph.length_m[list(r.edges)].sum()), 1),
            "eta_s": round(info["eta_s"], 1), "eta_low_s": round(info["eta_low_s"], 1),
            "eta_high_s": round(info["eta_high_s"], 1), "eta_free_flow_s": round(info["eta_free_flow_s"], 1),
            "reliability": info["reliability"],
            "u_turn_nodes": self.graph.u_turns(r.edges),
        }
        if s == "E2":
            alts = eng.candidates(o, d, interval, 3, ban)
            out["alternatives"] = [{"road_ids": [self.graph.road_id[e] for e in a],
                                    "eta_s": round(eng.eta(a, interval)["eta_s"], 1)}
                                   for a in alts if a != r.edges][:2]
        if s == "E3":
            ctrl = [e for e in r.edges if self.graph.control_type[e] in SIGNAL_CONTROL]
            saved = float(sum(max(0.0, snap.tt_route[e] - self.graph.tff_s[e]) for e in ctrl))
            out.update({
                "status": "estimate",
                "eta_s": round(max(info["eta_s"] - saved, info["eta_free_flow_s"]), 1),
                "estimate_type": "upper_bound_signal_priority",
                "signal_approaches_on_route": len(ctrl),
                "estimated_saving_s": round(saved, 1),
                "note": "upper bound: free-flow time on signal-controlled approaches; the delay imposed on "
                        "cross traffic is measured only in active-engine experiments; no real signal is controlled",
            })
        return out

    def _store(self, resp: EmergencyResponse) -> None:
        with self._lock:
            self._results[resp.request_id] = resp
            if len(self._results) > 5000:
                self._results.pop(next(iter(self._results)))

    def get(self, request_id: str) -> EmergencyResponse:
        with self._lock:
            r = self._results.get(request_id)
        if r is None:
            raise AppError(404, "NOT_FOUND", "unknown emergency request", {"request_id": request_id})
        return r

    def dataset_summary(self) -> dict[str, Any]:
        r = self.ctx.table("datasets/supplementary/emergency_requests.parquet")
        return {"requests": len(r), "by_reachability": r["network_reachability"].value_counts().to_dict(),
                "by_vehicle": r["vehicle_type"].value_counts().to_dict(),
                "note": "synthetic requests on test days 26-30; unreachable requests stay in every denominator"}


def build_emergency_service(ctx: DatasetContext, graph: RoutingGraph, engine: RoutingEngine) -> EmergencyServiceImpl:
    return EmergencyServiceImpl(ctx, graph, engine)
