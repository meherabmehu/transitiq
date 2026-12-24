"""Phase 1.6 supplementary real-data tables from cached OpenStreetMap and Open-Meteo downloads.

Inputs (scripts/download/download_supplementary.py): datasets/raw/supplementary/*.json
Outputs:
  datasets/supplementary/hospitals.{parquet,geojson}            OSM hospitals (no capacity / availability inferred)
  datasets/supplementary/emergency_facilities.{parquet,geojson} OSM fire, police, ambulance stations and emergency-tagged hospitals
  datasets/supplementary/turn_restrictions.parquet              OSM restriction relations mapped to network edges + edge rules
  datasets/supplementary/traffic_signals.parquet                OSM signal nodes (observed tags only)
  datasets/supplementary/weather_dhaka_hourly.parquet           Open-Meteo historical hourly weather (informs scenario distributions only)
  datasets/derived/hospital_access_mapping.parquet              hospital -> network access (snap + access-leg distance) and zone reachability
  datasets/derived/intersection_movements.parquet               legal / restricted turning movements at simulation nodes
  datasets/derived/signal_approaches.parquet                    controlled approaches (observed OSM tag vs inferred) with timing

Usage: python scripts/preprocessing/build_supplementary.py
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, PROCESSED, get_logger, load_config, read_json, write_json  # noqa: E402
from scripts.generation.network_model import load_sim_network  # noqa: E402
from scripts.generation.queue_model_v2 import junction_attributes  # noqa: E402

LOG = get_logger("supplementary")
RAW = DATASETS / "raw" / "supplementary"
SUP = DATASETS / "supplementary"
DER = DATASETS / "derived"
OSM_LICENSE = "ODbL 1.0, (c) OpenStreetMap contributors"
SNAP_ACCESS_MAX_M = 500.0  # a facility further than this from the simulation network is not considered served by it
ACCESS_LEG_CUTOFF_M = 5000.0
ACCESS_LEG_MAX_M = 2000.0  # longest access leg (facility <-> simulation network) counted as served


def haversine_m(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = map(np.radians, (lat1, lon1, lat2, lon2))
    a = np.sin((lat2 - lat1) / 2) ** 2 + np.cos(lat1) * np.cos(lat2) * np.sin((lon2 - lon1) / 2) ** 2
    return 6371008.8 * 2 * np.arcsin(np.sqrt(a))


def bearing_deg(lat1, lon1, lat2, lon2) -> float:
    p1, p2, dl = math.radians(lat1), math.radians(lat2), math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def write_points_geojson(df: pd.DataFrame, path: Path, lat: str = "latitude", lon: str = "longitude") -> None:
    feats = []
    for r in df.to_dict("records"):
        props = {k: (None if (isinstance(v, float) and math.isnan(v)) else (v.item() if hasattr(v, "item") else v)) for k, v in r.items()}
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [r[lon], r[lat]]}, "properties": props})
    path.write_text(json.dumps({"type": "FeatureCollection", "features": feats}, ensure_ascii=False), encoding="utf-8")


class Network:
    """Full processed OSM network (all routable edges) and the 517-edge simulation subnetwork."""

    def __init__(self, cfg: dict):
        import geopandas as gpd
        self.edges = gpd.read_parquet(PROCESSED / "road_edges.parquet")
        self.nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet", columns=["node_id", "lat", "lon", "highway_tag", "street_count", "in_sim_subnetwork"])
        self.sim = load_sim_network(cfg)
        self.att = junction_attributes(self.sim, cfg)
        rt = self.edges[self.edges["routable"]]
        self.g = nx.DiGraph()
        for u, v, length in zip(rt["source_node"].to_numpy(), rt["target_node"].to_numpy(), rt["length_m"].to_numpy(float)):
            if not self.g.has_edge(int(u), int(v)) or self.g[int(u)][int(v)]["length"] > length:
                self.g.add_edge(int(u), int(v), length=float(length))
        self.sim_nodes = np.array(sorted(set(map(int, self.sim.source)) | set(map(int, self.sim.target))))
        self.sim_lat = np.array([self.sim.node_lat[n] for n in self.sim_nodes])
        self.sim_lon = np.array([self.sim.node_lon[n] for n in self.sim_nodes])
        self.full_nodes = self.nodes[self.nodes["node_id"].isin(list(self.g.nodes))].reset_index(drop=True)
        simgeo = self.edges[self.edges["in_sim_subnetwork"]].sort_values("sim_edge_index")
        self.sim_geom = simgeo.to_crs(32646).geometry.to_numpy()
        self.sim_road_id = simgeo["road_id"].to_numpy(str)
        # way id -> full-network edges
        self.way_edges: dict[int, list[int]] = {}
        for i, ways in enumerate(self.edges["osm_way_ids"].astype(str)):
            for w in ways.split(";"):
                if w.strip().lstrip("-").isdigit():
                    self.way_edges.setdefault(int(w), []).append(i)

    def nearest_full_node(self, lat: float, lon: float) -> tuple[int, float]:
        d = haversine_m(lat, lon, self.full_nodes["lat"].to_numpy(), self.full_nodes["lon"].to_numpy())
        i = int(np.argmin(d))
        return int(self.full_nodes.at[i, "node_id"]), float(d[i])

    def nearest_sim_node(self, lat: float, lon: float) -> tuple[int, float]:
        d = haversine_m(lat, lon, self.sim_lat, self.sim_lon)
        i = int(np.argmin(d))
        return int(self.sim_nodes[i]), float(d[i])

    def nearest_sim_edge(self, lat: float, lon: float) -> tuple[str, float]:
        from pyproj import Transformer
        from shapely.geometry import Point
        x, y = Transformer.from_crs(4326, 32646, always_xy=True).transform(lon, lat)
        p = Point(x, y)
        d = np.array([g.distance(p) for g in self.sim_geom])
        i = int(np.argmin(d))
        return str(self.sim_road_id[i]), float(d[i])


def osm_point(el: dict) -> tuple[float, float]:
    if el["type"] == "node":
        return el["lat"], el["lon"]
    return el["center"]["lat"], el["center"]["lon"]


def facilities(net: Network, zones: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    raw = read_json(RAW / "osm_facilities.json")["elements"]
    meta = read_json(RAW / "download_metadata.json")["files"]["osm_facilities.json"]
    rows = []
    for el in raw:
        t = el.get("tags", {})
        lat, lon = osm_point(el)
        amen, hc = t.get("amenity"), t.get("healthcare")
        kind = ("hospital" if "hospital" in (amen, hc) else "clinic" if "clinic" in (amen, hc) else "fire_station" if amen == "fire_station"
                else "police" if amen == "police" else "ambulance_station" if t.get("emergency") == "ambulance_station" else None)
        if kind is None:
            continue
        emerg = t.get("emergency")
        rows.append({"osm_type": el["type"], "osm_id": int(el["id"]), "facility_type": kind, "name": t.get("name"), "name_bn": t.get("name:bn"),
                     "name_en": t.get("name:en"), "latitude": float(lat), "longitude": float(lon),
                     "operator_type": t.get("operator:type"), "healthcare_speciality": t.get("healthcare:speciality"),
                     "emergency_tag": emerg,
                     "emergency_service_status": {"yes": "osm_tagged_yes", "no": "osm_tagged_no"}.get(emerg, "unknown"),
                     "last_verified": t.get("check_date"), "osm_base_timestamp": meta["osm_base_timestamp"]})
    f = pd.DataFrame(rows).sort_values(["facility_type", "osm_type", "osm_id"]).reset_index(drop=True)
    # network access: nearest full-network node, access leg along the full OSM network to / from the simulation network
    sim_set = set(map(int, net.sim_nodes))
    out = []
    for r in f.to_dict("records"):
        fn, fsnap = net.nearest_full_node(r["latitude"], r["longitude"])
        sn, ssnap = net.nearest_sim_node(r["latitude"], r["longitude"])
        se, sedist = net.nearest_sim_edge(r["latitude"], r["longitude"])
        # access leg: shortest network distance from the facility node to any simulation node and back
        dist_to = nx.single_source_dijkstra_path_length(net.g, fn, cutoff=ACCESS_LEG_CUTOFF_M, weight="length") if fn in net.g else {}
        to_sim = min(((d, n) for n, d in dist_to.items() if n in sim_set), default=(None, None))
        rev = net.g.reverse(copy=False)
        dist_from = nx.single_source_dijkstra_path_length(rev, fn, cutoff=ACCESS_LEG_CUTOFF_M, weight="length") if fn in net.g else {}
        from_sim = min(((d, n) for n, d in dist_from.items() if n in sim_set), default=(None, None))
        out.append({**r, "nearest_road_node": fn, "snap_distance_m": round(fsnap, 1), "nearest_sim_node": sn, "sim_node_distance_m": round(ssnap, 1),
                    "nearest_directed_edge": se, "sim_edge_distance_m": round(sedist, 1),
                    "network_distance_m": None if from_sim[0] is None else round(float(from_sim[0]), 1),
                    "access_sim_node": from_sim[1], "egress_distance_m": None if to_sim[0] is None else round(float(to_sim[0]), 1),
                    "egress_sim_node": to_sim[1]})
    f = pd.DataFrame(out)
    for c in ("access_sim_node", "egress_sim_node"):
        f[c] = f[c].astype("Int64")
    f["entrance_latitude"] = np.nan
    f["entrance_longitude"] = np.nan
    f["entrance_access"] = "entrance_not_mapped_in_osm_query"
    # accessible: reachable from and back to the simulation network along mapped OSM roads, with a short access leg
    f["network_accessible"] = f["network_distance_m"].notna() & f["egress_distance_m"].notna() & (f["network_distance_m"] <= ACCESS_LEG_MAX_M) \
        & (f["egress_distance_m"] <= ACCESS_LEG_MAX_M) & (f["sim_edge_distance_m"] <= SNAP_ACCESS_MAX_M)
    f["source"] = "OpenStreetMap via Overpass API"
    f["verification_status"] = "osm_mapped_unverified"
    f["license"] = OSM_LICENSE
    hosp = f[f["facility_type"] == "hospital"].reset_index(drop=True)
    hosp.insert(0, "hospital_id", [f"H{i + 1:03d}" for i in range(len(hosp))])
    emerg = f[f["facility_type"].isin(["fire_station", "police", "ambulance_station"]) | ((f["facility_type"] == "hospital") & (f["emergency_tag"] == "yes"))].reset_index(drop=True)
    emerg.insert(0, "facility_id", [f"E{i + 1:03d}" for i in range(len(emerg))])
    emerg = emerg.merge(hosp[["osm_type", "osm_id", "hospital_id"]], on=["osm_type", "osm_id"], how="left")
    # zone reachability of each accessible hospital on the simulation network (free-flow time, directed)
    sg = nx.DiGraph()
    for i, (u, v) in enumerate(zip(net.sim.source, net.sim.target)):
        if not sg.has_edge(int(u), int(v)) or sg[int(u)][int(v)]["tff"] > float(net.sim.tff_s[i]):
            sg.add_edge(int(u), int(v), tff=float(net.sim.tff_s[i]), length=float(net.sim.length_m[i]))
    acc = []
    zone_from = {z: nx.single_source_dijkstra_path_length(sg, int(n), weight="tff") for z, n in zip(zones["zone_id"], zones["node_id"]) if int(n) in sg}
    zone_from_len = {z: nx.single_source_dijkstra_path_length(sg, int(n), weight="length") for z, n in zip(zones["zone_id"], zones["node_id"]) if int(n) in sg}
    for h in hosp.to_dict("records"):
        node = h["access_sim_node"]
        for z in zones["zone_id"]:
            t = zone_from.get(z, {}).get(int(node)) if pd.notna(node) else None
            dl = zone_from_len.get(z, {}).get(int(node)) if pd.notna(node) else None
            acc.append({"hospital_id": h["hospital_id"], "zone_id": z, "access_sim_node": None if pd.isna(node) else int(node), "network_accessible": bool(h["network_accessible"]),
                        "reachable_on_sim_network": t is not None, "free_flow_time_sec": None if t is None else round(float(t), 1),
                        "sim_network_distance_m": None if dl is None else round(float(dl), 1),
                        "access_leg_m": h["network_distance_m"], "straight_line_m": round(float(haversine_m(
                            zones.set_index("zone_id").at[z, "lat"], zones.set_index("zone_id").at[z, "lon"], h["latitude"], h["longitude"])), 1)})
    return hosp, emerg, pd.DataFrame(acc)


def restrictions(net: Network) -> pd.DataFrame:
    raw = read_json(RAW / "osm_restrictions.json")["elements"]
    e = net.edges
    rows = []
    for el in raw:
        t = el.get("tags", {})
        m = el.get("members", [])
        frm = [x["ref"] for x in m if x["role"] == "from" and x["type"] == "way"]
        to = [x["ref"] for x in m if x["role"] == "to" and x["type"] == "way"]
        via_nodes = [x["ref"] for x in m if x["role"] == "via" and x["type"] == "node"]
        via_ways = [x["ref"] for x in m if x["role"] == "via" and x["type"] == "way"]
        rtype = t.get("restriction") or next((v for k, v in t.items() if k.startswith("restriction:") and not k.endswith(":conditional")), None)
        vehicle = next((k.split(":", 1)[1] for k in t if k.startswith("restriction:") and not k.endswith("conditional")), None)
        status, fe, te, vn, ve = "unresolved", None, None, None, []
        if len(frm) == 1 and len(to) == 1:
            f_idx, t_idx = net.way_edges.get(frm[0], []), net.way_edges.get(to[0], [])
            if via_nodes:
                vn = int(via_nodes[0])
                fc = [i for i in f_idx if int(e.at[i, "target_node"]) == vn]
                tc = [i for i in t_idx if int(e.at[i, "source_node"]) == vn]
            else:
                ve_idx = [i for w in via_ways for i in net.way_edges.get(w, [])]
                vset = set(e.loc[ve_idx, "source_node"].astype(int)) | set(e.loc[ve_idx, "target_node"].astype(int))
                fc = [i for i in f_idx if int(e.at[i, "target_node"]) in vset]
                tc = [i for i in t_idx if int(e.at[i, "source_node"]) in vset]
                ve = [str(e.at[i, "road_id"]) for i in ve_idx]
            if not f_idx or not t_idx:
                status = "unresolved_way_outside_network"
            elif len(fc) == 1 and len(tc) == 1:
                fe, te = str(e.at[fc[0], "road_id"]), str(e.at[tc[0], "road_id"])
                in_sim = bool(e.at[fc[0], "in_sim_subnetwork"]) and bool(e.at[tc[0], "in_sim_subnetwork"])
                status = "mapped_sim_network" if in_sim else "mapped_full_network_only"
            elif fc and tc:
                status = "ambiguous_multiple_edges"
            else:
                status = "unresolved_no_matching_edge_end"
        else:
            status = "unresolved_multiple_members"
        rows.append({"restriction_id": f"osm_relation_{el['id']}", "record_kind": "turn_relation", "osm_relation_id": int(el["id"]),
                     "from_way": frm[0] if frm else None, "to_way": to[0] if to else None, "from_edge": fe, "via_node": vn,
                     "via_edges": ";".join(ve) if ve else None, "to_edge": te, "restriction_type": rtype, "vehicle_type": vehicle or "all",
                     "except": t.get("except"), "condition": t.get("restriction:conditional"), "source": "OpenStreetMap via Overpass API",
                     "mapping_status": status, "license": OSM_LICENSE})
    rel = pd.DataFrame(rows)
    # edge-level rules already carried by the processed network (one-way, access tags)
    sim = e[e["in_sim_subnetwork"]]
    acc = e[e["access"].notna() & ~e["access"].astype(str).isin(["yes", "permissive", "destination"])]
    ow = pd.DataFrame({"restriction_id": "oneway_" + sim.loc[sim["oneway"], "road_id"].astype(str), "record_kind": "edge_rule",
                       "from_edge": sim.loc[sim["oneway"], "road_id"].astype(str), "restriction_type": "oneway", "vehicle_type": "all",
                       "source": "OpenStreetMap (processed network, oneway tag)", "mapping_status": "mapped_sim_network", "license": OSM_LICENSE})
    ac = pd.DataFrame({"restriction_id": "access_" + acc["road_id"].astype(str), "record_kind": "edge_rule", "from_edge": acc["road_id"].astype(str),
                       "restriction_type": "access:" + acc["access"].astype(str), "vehicle_type": "motor_vehicle",
                       "source": "OpenStreetMap (processed network, access tag)",
                       "mapping_status": np.where(acc["in_sim_subnetwork"], "mapped_sim_network", "mapped_full_network_only"), "license": OSM_LICENSE})
    return pd.concat([rel, ow, ac], ignore_index=True)


SIGNAL_SNAP_M = 30.0  # a signal node within this distance of a simulation junction node is matched to it


def snap_signal(net: Network, nid: int, lat: float, lon: float, clusters: pd.Series) -> dict:
    """The simplified network drops many OSM nodes, so signals are also matched to the nearest node by distance."""
    fn, fd = net.nearest_full_node(lat, lon)
    sn, sd = net.nearest_sim_node(lat, lon)
    return {"nearest_processed_node": fn, "nearest_processed_node_m": round(fd, 1), "nearest_sim_node": sn, "nearest_sim_node_m": round(sd, 1),
            "matched_sim_junction": bool(sd <= SIGNAL_SNAP_M),
            "matched_sim_cluster_id": int(clusters[sn]) if sd <= SIGNAL_SNAP_M and sn in clusters.index else None}


def signals(net: Network) -> pd.DataFrame:
    raw = read_json(RAW / "osm_signals.json")["elements"]
    clusters = net.att.assign(target=net.sim.target.astype(int)).groupby("target")["cluster_id"].first()
    all_nodes = set(net.nodes["node_id"].astype(int))
    sim_set = set(map(int, net.sim_nodes))
    rows = []
    for el in raw:
        t = el.get("tags", {})
        nid = int(el["id"])
        kind = "junction_signal" if t.get("highway") == "traffic_signals" and t.get("crossing") is None else \
            "pedestrian_crossing_signal" if t.get("crossing") == "traffic_signals" or t.get("highway") == "crossing" else "signal_other"
        rows.append({"signal_id": f"osm_node_{nid}", "osm_node_id": nid, "latitude": el["lat"], "longitude": el["lon"], "signal_kind": kind,
                     "highway_tag": t.get("highway"), "crossing_tag": t.get("crossing"), "traffic_signals_tag": t.get("traffic_signals"),
                     "direction_tag": t.get("traffic_signals:direction"), "in_processed_network": nid in all_nodes, "in_sim_network": nid in sim_set,
                     "sim_cluster_id": None if nid not in clusters.index else int(clusters[nid]),
                     **snap_signal(net, nid, el["lat"], el["lon"], clusters),
                     "source_type": "osm_observed_tag", "source": "OpenStreetMap via Overpass API", "license": OSM_LICENSE})
    return pd.DataFrame(rows)


def end_bearings(net: Network) -> tuple[np.ndarray, np.ndarray]:
    """Bearing of each simulation edge's first and last segment (from its geometry)."""
    simgeo = net.edges[net.edges["in_sim_subnetwork"]].sort_values("sim_edge_index").geometry.to_numpy()
    first, last = [], []
    for g in simgeo:
        c = list(g.coords)
        first.append(bearing_deg(c[0][1], c[0][0], c[1][1], c[1][0]))
        last.append(bearing_deg(c[-2][1], c[-2][0], c[-1][1], c[-1][0]))
    return np.array(first), np.array(last)


def movements(net: Network, restr: pd.DataFrame) -> pd.DataFrame:
    sim = net.sim
    first, last = end_bearings(net)
    rid = np.asarray(sim.road_id, str)
    rel = restr[(restr["record_kind"] == "turn_relation") & (restr["mapping_status"] == "mapped_sim_network")]
    prohibited = {(r.from_edge, r.to_edge) for r in rel.itertuples() if str(r.restriction_type).startswith("no_")}
    only = {}
    for r in rel.itertuples():
        if str(r.restriction_type).startswith("only_"):
            only.setdefault(r.from_edge, set()).add(r.to_edge)
    ins: dict[int, list[int]] = {}
    outs: dict[int, list[int]] = {}
    for i, (u, v) in enumerate(zip(sim.source, sim.target)):
        outs.setdefault(int(u), []).append(i)
        ins.setdefault(int(v), []).append(i)
    conn = net.att["is_junction_connector"].to_numpy()
    cl = net.att["cluster_id"].to_numpy()
    ctrl = net.att["control_type"].to_numpy()
    rows = []
    for node, ein in ins.items():
        for a in ein:
            for b in outs.get(node, []):
                ang = (first[b] - last[a] + 540) % 360 - 180  # + = clockwise (right turn)
                uturn = int(sim.target[b]) == int(sim.source[a]) or abs(ang) > 160
                mtype = "u_turn" if uturn else "through" if abs(ang) <= 30 else ("right" if ang > 0 else "left")
                status = "prohibited_osm" if (rid[a], rid[b]) in prohibited else \
                    ("prohibited_by_only_turn" if rid[a] in only and rid[b] not in only[rid[a]] else
                     ("mandatory_only_turn" if rid[a] in only else "no_mapped_restriction"))
                rows.append({"movement_id": f"{rid[a]}>{rid[b]}", "via_node": node, "from_road_id": rid[a], "to_road_id": rid[b],
                             "turn_angle_deg": round(float(ang), 1), "movement_type": mtype,
                             "left_hand_traffic_note": "Bangladesh drives on the left: 'left' is the near-side turn, 'right' crosses opposing traffic",
                             "from_is_connector": bool(conn[a]), "to_is_connector": bool(conn[b]), "junction_cluster_id": int(cl[a]) if cl[a] >= 0 else None,
                             "from_control_type": ctrl[a], "restriction_status": status,
                             "is_valid_movement": not status.startswith("prohibited")})
    return pd.DataFrame(rows)


def signal_approaches(net: Network, sig: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    att = net.att
    first, last = end_bearings(net)
    tgt = net.sim.target.astype(int)
    tagged = set(sig.loc[sig["in_sim_network"], "osm_node_id"].astype(int))
    c = att[att["phases"] > 0].copy()
    idx = c["sim_edge_index"].to_numpy(int)
    c["approach_target_node"] = tgt[idx]
    c["approach_bearing_deg"] = last[idx].round(1)
    c["target_node_has_osm_signal_tag"] = [int(n) in tagged for n in tgt[idx]]
    c["source_type"] = np.where(c["control_type"] == "signalized", "osm_observed_signal_in_cluster", "inferred_from_major_approach_count")
    c["timing_source"] = "assumed fixed-time plan (config junctions.*); no observed timing data"
    c["latitude"] = [net.sim.node_lat[int(n)] for n in tgt[idx]]
    c["longitude"] = [net.sim.node_lon[int(n)] for n in tgt[idx]]
    cols = ["road_id", "sim_edge_index", "cluster_id", "control_type", "control_source", "source_type", "n_major_approaches", "phases", "phase_index",
            "cycle_s", "green_s", "green_start_s", "green_ratio", "saturation_flow_vph", "capacity_v2_vph", "approach_target_node",
            "approach_bearing_deg", "target_node_has_osm_signal_tag", "latitude", "longitude", "timing_source"]
    return c[cols].reset_index(drop=True)


def weather() -> pd.DataFrame:
    meta = read_json(RAW / "download_metadata.json")["files"]
    frames = []
    for name in ("open_meteo_dhaka_2026_09.json", "open_meteo_dhaka_2025_monsoon.json"):
        p = RAW / name
        if not p.exists():
            continue
        d = read_json(p)
        h = d["hourly"]
        frames.append(pd.DataFrame({
            "timestamp": pd.to_datetime(h["time"]).tz_localize("Asia/Dhaka"), "precipitation_mm": h["precipitation"], "rain_mm": h["rain"],
            "weather_code_wmo": h["weather_code"], "temperature_2m_c": h["temperature_2m"],
            "grid_latitude": d["latitude"], "grid_longitude": d["longitude"], "source_file": name,
            "source": "Open-Meteo historical weather API (reanalysis-based model grid, not a rain gauge)",
            "license": meta.get(name, {}).get("license", "CC BY 4.0 (Open-Meteo)"), "use": "informs scenario distributions only; not aligned causally with synthetic traffic"}))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    cfg = load_config(version="v2")
    SUP.mkdir(parents=True, exist_ok=True)
    DER.mkdir(parents=True, exist_ok=True)
    net = Network(cfg)
    zones = pd.read_parquet(DATASETS / "synthetic" / "v2" / "demand_zones.parquet")
    hosp, emerg, acc = facilities(net, zones)
    hosp.to_parquet(SUP / "hospitals.parquet", index=False)
    write_points_geojson(hosp, SUP / "hospitals.geojson")
    emerg.to_parquet(SUP / "emergency_facilities.parquet", index=False)
    write_points_geojson(emerg, SUP / "emergency_facilities.geojson")
    acc.to_parquet(DER / "hospital_access_mapping.parquet", index=False)
    LOG.info("hospitals %d (network accessible %d), emergency facilities %d, access rows %d", len(hosp), int(hosp["network_accessible"].sum()), len(emerg), len(acc))
    restr = restrictions(net)
    restr = restr.astype({"except": "string", "condition": "string"})
    restr.to_parquet(SUP / "turn_restrictions.parquet", index=False)
    LOG.info("restrictions: %s", restr.groupby(["record_kind", "mapping_status"]).size().to_dict())
    sig = signals(net)
    sig.to_parquet(SUP / "traffic_signals.parquet", index=False)
    LOG.info("signals %d (in processed network %d, in sim network %d)", len(sig), int(sig["in_processed_network"].sum()), int(sig["in_sim_network"].sum()))
    mv = movements(net, restr)
    mv.to_parquet(DER / "intersection_movements.parquet", index=False)
    sa = signal_approaches(net, sig, cfg)
    sa.to_parquet(DER / "signal_approaches.parquet", index=False)
    w = weather()
    if len(w):
        w.to_parquet(SUP / "weather_dhaka_hourly.parquet", index=False)
    summary = {
        "hospitals": {"rows": len(hosp), "network_accessible": int(hosp["network_accessible"].sum()),
                      "unreachable_or_far": hosp.loc[~hosp["network_accessible"], ["hospital_id", "name", "sim_edge_distance_m", "network_distance_m"]].to_dict("records"),
                      "emergency_service_status": hosp["emergency_service_status"].value_counts().to_dict(),
                      "named": int(hosp["name"].notna().sum())},
        "emergency_facilities": emerg["facility_type"].value_counts().to_dict(),
        "turn_restrictions": {f"{k[0]}:{k[1]}": int(v) for k, v in restr.groupby(["record_kind", "mapping_status"]).size().items()},
        "traffic_signals": {"rows": len(sig), "kinds": sig["signal_kind"].value_counts().to_dict(), "in_processed_network": int(sig["in_processed_network"].sum()),
                            "in_sim_network": int(sig["in_sim_network"].sum()), "matched_sim_junction_within_m": SIGNAL_SNAP_M,
                            "matched_sim_junction": int(sig["matched_sim_junction"].sum()),
                            "matched_sim_clusters": int(sig["matched_sim_cluster_id"].nunique()),
                            "sim_clusters_controlled": int(net.att.loc[net.att["phases"] > 0, "cluster_id"].nunique()),
                            "controlled_clusters_with_matched_osm_signal": int(len(set(sig["matched_sim_cluster_id"].dropna().astype(int))
                                                                                   & set(net.att.loc[net.att["phases"] > 0, "cluster_id"].astype(int)))),
                            "inferred_clusters_with_matched_osm_signal": int(len(set(sig["matched_sim_cluster_id"].dropna().astype(int))
                                                                                 & set(net.att.loc[net.att["control_type"] == "potentially_signalized", "cluster_id"].astype(int))))},
        "intersection_movements": {"rows": len(mv), "types": mv["movement_type"].value_counts().to_dict(), "restriction_status": mv["restriction_status"].value_counts().to_dict()},
        "signal_approaches": {"rows": len(sa), "source_type": sa["source_type"].value_counts().to_dict(),
                              "approaches_whose_target_node_has_osm_signal_tag": int(sa["target_node_has_osm_signal_tag"].sum())},
        "weather": {"rows": len(w), "files": w["source_file"].value_counts().to_dict() if len(w) else {},
                    "sept_2026_total_precip_mm": float(w.loc[w["source_file"] == "open_meteo_dhaka_2026_09.json", "precipitation_mm"].sum()) if len(w) else None},
        "parameters": {"snap_access_max_m": SNAP_ACCESS_MAX_M, "access_leg_max_m": ACCESS_LEG_MAX_M, "access_leg_cutoff_m": ACCESS_LEG_CUTOFF_M},
    }
    write_json(SUP / "supplementary_summary.json", summary)
    LOG.info("summary: %s", {k: v for k, v in summary.items() if k != "hospitals"})


if __name__ == "__main__":
    main()
