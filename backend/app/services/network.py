"""Road network service (F01, C5): GeoJSON geometry, road details, zones, signals,
restrictions, facilities and dataset metadata, all read from the registry-resolved files."""

from __future__ import annotations

import math
from functools import cached_property
from typing import Any

import numpy as np
import pandas as pd

from app.core.errors import AppError
from app.data.context import DatasetContext
from app.domains.base import ServiceStatus
from app.domains.network import INFO, NetworkFeatureCollection, NetworkScope, RoadSegment
from app.routing.graph import RoutingGraph


def _clean(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, (np.bool_,)):
        return bool(v)
    if isinstance(v, (np.integer,)):
        return int(v)
    if isinstance(v, (np.floating, float)):
        return None if not math.isfinite(float(v)) else round(float(v), 6)
    if v is pd.NA or v is pd.NaT:
        return None
    return v


class RoadNetworkServiceImpl:
    info = INFO
    implementation = "registry-dataset-network"

    def __init__(self, ctx: DatasetContext, graph: RoutingGraph) -> None:
        self.ctx, self.graph = ctx, graph

    def status(self) -> ServiceStatus:
        return ServiceStatus.AVAILABLE

    @cached_property
    def _criticality(self) -> dict[str, dict]:
        try:
            c = self.ctx.table("datasets/derived/road_criticality.parquet")
        except AppError:
            return {}
        cols = [x for x in c.columns if x != "road_id"]
        return {r["road_id"]: {k: _clean(r[k]) for k in cols} for r in c.to_dict("records")}

    @cached_property
    def _sim_features(self) -> list[dict[str, Any]]:
        import shapely

        e = self.ctx.edges
        feats = []
        for i, r in enumerate(e.itertuples(index=False)):
            feats.append({
                "type": "Feature",
                "id": r.road_id,
                "geometry": {"type": "LineString",
                             "coordinates": [[round(x, 6), round(y, 6)] for x, y in shapely.get_coordinates(self.graph.geometry[i]).tolist()]},
                "properties": {
                    "road_id": r.road_id, "sim_edge_index": i, "road_name": _clean(r.road_name),
                    "highway_class": r.highway_class, "lanes": _clean(r.lanes),
                    "length_m": _clean(r.length_m), "free_flow_speed_kph": _clean(r.free_flow_speed_kph),
                    "capacity_vph": _clean(self.graph.capacity_vph[i]), "oneway": _clean(r.oneway),
                    "control_type": r.control_type, "is_junction_connector": bool(r.is_junction_connector),
                    "source_node": int(r.source_node), "target_node": int(r.target_node),
                },
            })
        return feats

    @cached_property
    def _full_features(self) -> list[dict[str, Any]]:
        import shapely

        e = self.ctx.read_static("road_edges", self.ctx.processed_dir / "road_edges.parquet",
                                 ["road_id", "road_name", "highway_class", "lanes", "length_m",
                                  "free_flow_speed_kph", "capacity_vph", "oneway", "routable",
                                  "in_sim_subnetwork", "geometry"])
        geoms = shapely.from_wkb(e["geometry"].to_numpy())
        coords = [shapely.get_coordinates(g).round(6).tolist() for g in geoms]
        out = []
        for r, c in zip(e.drop(columns="geometry").to_dict("records"), coords):
            out.append({"type": "Feature", "id": r["road_id"],
                        "geometry": {"type": "LineString", "coordinates": c},
                        "properties": {k: _clean(v) for k, v in r.items()}})
        return out

    def get_network(self, scope: NetworkScope) -> NetworkFeatureCollection:
        feats = self._sim_features if scope is NetworkScope.SIM else self._full_features
        return NetworkFeatureCollection(features=feats, scope=scope)

    def get_road(self, road_id: str) -> RoadSegment:
        i = self.ctx.sim_index.get(road_id)
        if i is None:
            full = self.ctx.read_static("road_edges", self.ctx.processed_dir / "road_edges.parquet",
                                        ["road_id", "road_name", "highway_class", "lanes", "length_m",
                                         "free_flow_speed_kph", "capacity_vph", "oneway",
                                         "in_sim_subnetwork", "source_node", "target_node"])
            row = full[full["road_id"] == road_id]
            if row.empty:
                raise AppError(404, "UNKNOWN_ROAD", "road_id is not in the road network", {"road_id": road_id})
            r = {k: _clean(v) for k, v in row.iloc[0].to_dict().items()}
            return RoadSegment(**r)
        f = self._sim_features[i]
        p = f["properties"]
        return RoadSegment(
            road_id=road_id, road_name=p["road_name"], highway_class=p["highway_class"], lanes=p["lanes"],
            free_flow_speed_kph=p["free_flow_speed_kph"], capacity_vph=p["capacity_vph"],
            length_m=p["length_m"], oneway=p["oneway"], in_sim_subnetwork=True, sim_edge_index=i,
            control_type=p["control_type"], is_junction_connector=p["is_junction_connector"],
            source_node=p["source_node"], target_node=p["target_node"], geometry=f["geometry"],
            criticality=self._criticality.get(road_id),
        )

    # ---- extra layers (plain dict payloads) ----------------------------------------------
    def metadata(self) -> dict[str, Any]:
        return {**self.ctx.describe(), "graph": self.graph.coverage(),
                "crs": "EPSG:4326 (storage/API), EPSG:32646 (metric work)",
                "timezone": "Asia/Dhaka"}

    def zones(self) -> dict[str, Any]:
        z = self.ctx.table(str((self.ctx.synthetic_dir / "demand_zones.parquet").relative_to(self.ctx.repo_root)))
        feats = [{"type": "Feature", "id": r["zone_id"],
                  "geometry": {"type": "Point", "coordinates": [round(r["lon"], 6), round(r["lat"], 6)]},
                  "properties": {"zone_id": r["zone_id"], "zone_type": r["zone_type"], "node_id": int(r["node_id"]),
                                 "loading_capacity_vph": _clean(r["loading_capacity_vph"])}}
                 for r in z.to_dict("records")]
        return {"type": "FeatureCollection", "features": feats, "synthetic": True,
                "note": "synthetic demand zones (18 internal, 8 gateways) of the simulation, not census zones"}

    def signals(self) -> dict[str, Any]:
        sa = self.ctx.table("datasets/derived/signal_approaches.parquet")
        plans = self.ctx.table(str((self.ctx.synthetic_dir / "signal_parameters.parquet").relative_to(self.ctx.repo_root)))
        items = []
        for r in sa.to_dict("records"):
            i = self.ctx.sim_index.get(r["road_id"])
            lon, lat = self.graph.node_coord(int(self.graph.target[i])) if i is not None else (None, None)
            items.append({**{k: _clean(v) for k, v in r.items()}, "lon": lon, "lat": lat})
        return {"approaches": items, "time_of_day_plans": len(plans),
                "note": "all signal timings are assumptions (time-of-day plan N90), not observed plans; "
                        "signal locations are OSM-tagged or inferred"}

    def restrictions(self) -> dict[str, Any]:
        tr = self.ctx.table("datasets/supplementary/turn_restrictions.parquet")
        cols = ["restriction_id", "record_kind", "restriction_type", "from_edge", "via_node", "to_edge", "mapping_status"]
        return {"records": [{k: _clean(v) for k, v in r.items()} for r in tr[cols].to_dict("records")],
                "enforced": self.graph.coverage(), "source": "OpenStreetMap (ODbL)"}

    def facilities(self, kind: str = "hospitals", accessible_only: bool = False) -> dict[str, Any]:
        name = "hospitals.parquet" if kind == "hospitals" else "emergency_facilities.parquet"
        df = self.ctx.table(f"datasets/supplementary/{name}")
        if accessible_only and "network_accessible" in df.columns:
            df = df[df["network_accessible"]]
        drop = [c for c in df.columns if c == "geometry"]
        feats = []
        for r in df.drop(columns=drop).to_dict("records"):
            props = {k: _clean(v) for k, v in r.items()}
            feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [props.get("longitude"), props.get("latitude")]},
                          "properties": props})
        return {"type": "FeatureCollection", "features": feats, "source": "OpenStreetMap (ODbL)",
                "note": "locations from OSM; bed capacity, emergency readiness and opening hours are NOT known"}
