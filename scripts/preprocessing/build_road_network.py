"""Clean the raw OSM drive network and estimate missing road attributes.

Inputs : datasets/raw/osm/dhaka_network.graphml
Outputs: datasets/processed/road_nodes.{parquet,geojson}
         datasets/processed/road_edges.{parquet,geojson}
         datasets/processed/sim_edges.geojson          (simulation subnetwork only)
         datasets/processed/road_capacity.parquet      (attribute provenance)
         datasets/processed/road_network_metadata.json

Stable directed edge identifier: ``road_id = f"{u}_{v}_{key}"`` where ``u``/``v``
are OSM node IDs and ``key`` is the OSMnx parallel-edge key.
Lengths come from OSMnx (great-circle, metres); a projected UTM 46N length is
stored alongside for verification.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
from shapely.geometry import LineString, Point

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import PROCESSED, RAW_OSM, ensure_dirs, get_logger, load_config, write_json  # noqa: E402

LOG = get_logger("build_network")

# Higher rank = more important road. Used to resolve list-valued highway tags.
HIGHWAY_RANK = {
    "motorway": 9, "trunk": 8, "primary": 7, "secondary": 6, "tertiary": 5,
    "motorway_link": 8.5, "trunk_link": 7.5, "primary_link": 6.5, "secondary_link": 5.5, "tertiary_link": 4.5,
    "unclassified": 3, "residential": 2, "living_street": 1, "road": 1.5,
}
RESTRICTED_ACCESS = {"no", "private", "delivery", "agricultural", "forestry", "emergency"}


def _as_list(value: Any) -> list:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return []
    if isinstance(value, list):
        return value
    text = str(value)
    if text.startswith("[") and text.endswith("]"):
        return [t.strip().strip("'\"") for t in text[1:-1].split(",") if t.strip()]
    return [value]


def primary_highway(value: Any) -> str:
    vals = [str(v) for v in _as_list(value)] or ["road"]
    return max(vals, key=lambda h: HIGHWAY_RANK.get(h, 0))


def parse_number(value: Any, reducer=max) -> float | None:
    nums: list[float] = []
    for v in _as_list(value):
        for token in re.split(r"[;|]", str(v)):
            m = re.search(r"\d+(\.\d+)?", token)
            if m:
                num = float(m.group())
                if "mph" in token.lower():
                    num *= 1.609344
                nums.append(num)
    return float(reducer(nums)) if nums else None


def parse_bool(value: Any) -> bool:
    vals = [str(v).lower() for v in _as_list(value)]
    return any(v in {"true", "yes", "1", "viaduct"} for v in vals)


def base_class(highway: str) -> tuple[str, bool]:
    if highway.endswith("_link"):
        return highway[: -len("_link")], True
    return highway, False


def estimate_attributes(edges: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Vectorised-enough attribute estimation with full provenance columns."""
    ra = cfg["road_attributes"]
    out = pd.DataFrame(index=edges.index)
    hw = edges["highway_class"]
    cls_link = hw.map(base_class)
    base = cls_link.map(lambda t: t[0])
    is_link = cls_link.map(lambda t: t[1])

    def lookup(table: dict, keys: pd.Series) -> pd.Series:
        return keys.map(lambda k: table.get(k, table["default"])).astype(float)

    # ---- lanes per direction -------------------------------------------
    osm_lanes = edges["lanes_osm"]
    default_lanes = lookup(ra["default_lanes_per_direction"], base)
    lanes_dir = np.where(
        osm_lanes.notna(),
        np.where(edges["oneway"], osm_lanes, np.ceil(osm_lanes / 2.0)),
        default_lanes,
    )
    lanes_dir = np.clip(np.maximum(lanes_dir, 1), 1, ra["max_lanes_per_direction"]).astype(int)
    out["lanes"] = lanes_dir
    out["lanes_original"] = osm_lanes
    out["lanes_imputed"] = osm_lanes.isna()
    out["lanes_method"] = np.where(osm_lanes.notna(),
                                   np.where(edges["oneway"], "osm_lanes_oneway", "osm_lanes_total_div2_ceil"),
                                   "class_default")

    # ---- free-flow speed ------------------------------------------------
    class_speed = lookup(ra["free_flow_speed_kph"], base) * np.where(is_link, ra["link_speed_factor"], 1.0)
    maxspeed = edges["maxspeed_osm_kph"]
    capped = np.where(maxspeed.notna(), np.minimum(class_speed, maxspeed * ra["maxspeed_cap_factor"]), class_speed)
    out["free_flow_speed_kph"] = np.round(capped, 2)
    out["maxspeed_original_kph"] = maxspeed
    out["speed_imputed"] = True  # no Dhaka-measured free-flow speeds exist in OSM
    out["speed_method"] = np.where(maxspeed.notna() & (maxspeed < class_speed), "osm_maxspeed_cap", "class_default")

    # ---- capacity -------------------------------------------------------
    per_lane = lookup(ra["capacity_per_lane_vph"], base) * np.where(is_link, ra["link_capacity_factor"], 1.0)
    out["capacity_per_lane_vph"] = per_lane
    out["capacity_vph"] = np.round(lanes_dir * per_lane, 1)
    out["capacity_method"] = "lanes_x_class_per_lane_capacity"
    out["capacity_imputed"] = True

    # ---- derived ----------------------------------------------------------
    length = edges["length_m"].clip(lower=1.0)
    out["free_flow_time_sec"] = np.round(length / (out["free_flow_speed_kph"] / 3.6), 3)
    storage = np.maximum(ra["min_storage_vehicles"], length * lanes_dir / ra["jam_spacing_m"])
    out["storage_capacity_veh"] = np.round(storage, 2)

    quality = np.where(osm_lanes.notna() & maxspeed.notna(), "partial_osm",
                       np.where(osm_lanes.notna() | maxspeed.notna(), "partial_osm", "estimated"))
    out["attribute_quality"] = quality
    out["attribute_source"] = "config/data_pipeline.yaml road_attributes (assumption) + OSM tags where present"
    return out


def build(cfg: dict) -> dict:
    import osmnx as ox

    graph_path = RAW_OSM / "dhaka_network.graphml"
    if not graph_path.exists():
        raise FileNotFoundError(f"{graph_path} missing - run scripts/download/download_osm_network.py first")
    G = ox.load_graphml(graph_path)
    LOG.info("Loaded raw graph: %d nodes, %d edges", G.number_of_nodes(), G.number_of_edges())

    nodes_gdf, edges_gdf = ox.graph_to_gdfs(G)
    edges_gdf = edges_gdf.reset_index()  # u, v, key columns
    nodes_gdf = nodes_gdf.reset_index().rename(columns={"osmid": "node_id"})

    # ---------------- edge cleaning --------------------------------------
    e = pd.DataFrame({
        "road_id": edges_gdf["u"].astype(str) + "_" + edges_gdf["v"].astype(str) + "_" + edges_gdf["key"].astype(str),
        "source_node": edges_gdf["u"].astype("int64"),
        "target_node": edges_gdf["v"].astype("int64"),
        "edge_key": edges_gdf["key"].astype("int32"),
    })
    e["osm_way_id"] = edges_gdf["osmid"].map(lambda v: int(_as_list(v)[0]) if _as_list(v) else -1).astype("int64")
    e["osm_way_ids"] = edges_gdf["osmid"].map(lambda v: ";".join(str(x) for x in _as_list(v)))
    e["road_name"] = edges_gdf.get("name", pd.Series(index=edges_gdf.index, dtype=object)).map(
        lambda v: " / ".join(dict.fromkeys(str(x) for x in _as_list(v))) if _as_list(v) else None)
    e["highway_raw"] = edges_gdf["highway"].map(lambda v: ";".join(str(x) for x in _as_list(v)))
    e["highway_class"] = edges_gdf["highway"].map(primary_highway)
    e["road_type"] = e["highway_class"]
    e["length_m"] = edges_gdf["length"].astype(float).round(3)
    e["oneway"] = edges_gdf["oneway"].map(parse_bool).astype(bool)
    e["reversed"] = edges_gdf.get("reversed", pd.Series(False, index=edges_gdf.index)).map(parse_bool)
    e["lanes_osm"] = edges_gdf.get("lanes", pd.Series(index=edges_gdf.index, dtype=object)).map(parse_number)
    e["maxspeed_osm_kph"] = edges_gdf.get("maxspeed", pd.Series(index=edges_gdf.index, dtype=object)).map(
        lambda v: parse_number(v, reducer=min))
    e["access"] = edges_gdf.get("access", pd.Series(index=edges_gdf.index, dtype=object)).map(
        lambda v: ";".join(str(x) for x in _as_list(v)) if _as_list(v) else None)
    e["surface"] = edges_gdf.get("surface", pd.Series(index=edges_gdf.index, dtype=object)).map(
        lambda v: ";".join(str(x) for x in _as_list(v)) if _as_list(v) else None)
    e["is_bridge"] = edges_gdf.get("bridge", pd.Series(index=edges_gdf.index, dtype=object)).map(parse_bool)
    e["is_tunnel"] = edges_gdf["tunnel"].map(parse_bool) if "tunnel" in edges_gdf.columns else False
    e["junction"] = edges_gdf.get("junction", pd.Series(index=edges_gdf.index, dtype=object)).map(
        lambda v: ";".join(str(x) for x in _as_list(v)) if _as_list(v) else None)
    e["is_restricted"] = e["access"].fillna("").map(lambda a: any(x in RESTRICTED_ACCESS for x in a.split(";")))
    e["routable"] = ~e["is_restricted"]

    # Geometry: OSMnx omits geometry for straight edges -> build from nodes.
    node_xy = nodes_gdf.set_index("node_id")[["x", "y"]]
    geoms = []
    for geom, u, v in zip(edges_gdf.geometry, e["source_node"], e["target_node"]):
        if geom is None or geom.is_empty:
            geom = LineString([tuple(node_xy.loc[u]), tuple(node_xy.loc[v])])
        geoms.append(geom)
    edges = gpd.GeoDataFrame(e, geometry=geoms, crs=cfg["network"]["web_crs"])
    edges["length_projected_m"] = edges.to_crs(cfg["network"]["projected_crs"]).length.round(3)

    attrs = estimate_attributes(edges, cfg)
    edges = pd.concat([edges, attrs], axis=1)
    edges = gpd.GeoDataFrame(edges, geometry="geometry", crs=cfg["network"]["web_crs"])

    # ---------------- simulation subnetwork -------------------------------
    sub_cfg = cfg["subnetwork"]
    s, n, w, east = sub_cfg["bbox"]
    xy = nodes_gdf.set_index("node_id")
    in_box = lambda nid: (s <= xy.at[nid, "y"] <= n) and (w <= xy.at[nid, "x"] <= east)  # noqa: E731
    classes = set(sub_cfg["highway_classes"])
    cand = edges[edges["highway_class"].isin(classes) & edges["routable"]
                 & edges["source_node"].map(in_box) & edges["target_node"].map(in_box)]
    H = nx.MultiDiGraph()
    H.add_edges_from(zip(cand["source_node"], cand["target_node"], cand["edge_key"]))
    comp = max(nx.strongly_connected_components(H), key=len) if sub_cfg["connectivity"] == "strong" \
        else max(nx.weakly_connected_components(H), key=len)
    sim_mask = edges["source_node"].isin(comp) & edges["target_node"].isin(comp) & edges.index.isin(cand.index)
    n_sim = int(sim_mask.sum())
    if not (sub_cfg["min_edges"] <= n_sim <= sub_cfg["max_edges"]):
        raise ValueError(f"Simulation subnetwork has {n_sim} edges, outside [{sub_cfg['min_edges']}, {sub_cfg['max_edges']}]")
    edges["in_sim_subnetwork"] = sim_mask
    edges = edges.sort_values(["in_sim_subnetwork", "road_id"], ascending=[False, True]).reset_index(drop=True)
    edges["sim_edge_index"] = np.where(edges["in_sim_subnetwork"], np.arange(len(edges)), -1).astype("int32")
    LOG.info("Simulation subnetwork: %d directed edges, %d nodes", n_sim, len(comp))

    # ---------------- nodes ------------------------------------------------
    nodes = gpd.GeoDataFrame({
        "node_id": nodes_gdf["node_id"].astype("int64"),
        "lat": nodes_gdf["y"].astype(float),
        "lon": nodes_gdf["x"].astype(float),
        "street_count": nodes_gdf.get("street_count", pd.Series(np.nan, index=nodes_gdf.index)).astype("float"),
        "highway_tag": nodes_gdf.get("highway", pd.Series(index=nodes_gdf.index, dtype=object)).map(
            lambda v: str(v) if v is not None and not (isinstance(v, float) and math.isnan(v)) else None),
    }, geometry=[Point(x, y) for x, y in zip(nodes_gdf["x"], nodes_gdf["y"])], crs=cfg["network"]["web_crs"])
    nodes["in_sim_subnetwork"] = nodes["node_id"].isin(comp)
    nodes["is_junction"] = nodes["street_count"].fillna(0) >= 3

    # ---------------- write outputs ---------------------------------------
    ensure_dirs(PROCESSED)
    for col in ["road_name", "highway_raw", "osm_way_ids", "access", "surface", "junction", "lanes_method",
                "speed_method", "capacity_method", "attribute_quality", "attribute_source", "road_id", "road_type",
                "highway_class"]:
        edges[col] = edges[col].astype("string")
    edges.to_parquet(PROCESSED / "road_edges.parquet", index=False)
    nodes.to_parquet(PROCESSED / "road_nodes.parquet", index=False)

    web_cols = ["road_id", "source_node", "target_node", "edge_key", "road_name", "highway_class", "length_m",
                "lanes", "free_flow_speed_kph", "capacity_vph", "free_flow_time_sec", "oneway", "routable",
                "in_sim_subnetwork", "sim_edge_index", "geometry"]
    edges[web_cols].to_file(PROCESSED / "road_edges.geojson", driver="GeoJSON")
    edges.loc[edges["in_sim_subnetwork"], web_cols].to_file(PROCESSED / "sim_edges.geojson", driver="GeoJSON")
    nodes.to_file(PROCESSED / "road_nodes.geojson", driver="GeoJSON")

    cap_cols = ["road_id", "highway_class", "length_m", "lanes", "lanes_original", "lanes_imputed", "lanes_method",
                "free_flow_speed_kph", "maxspeed_original_kph", "speed_imputed", "speed_method",
                "capacity_per_lane_vph", "capacity_vph", "capacity_method", "capacity_imputed",
                "free_flow_time_sec", "storage_capacity_veh", "attribute_quality", "attribute_source",
                "in_sim_subnetwork", "sim_edge_index"]
    pd.DataFrame(edges[cap_cols]).to_parquet(PROCESSED / "road_capacity.parquet", index=False)

    meta = {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_graphml": "datasets/raw/osm/dhaka_network.graphml",
        "edge_id_scheme": "road_id = '{u}_{v}_{key}' (OSM source node, OSM target node, OSMnx parallel-edge key)",
        "crs_storage": cfg["network"]["web_crs"],
        "crs_metric": cfg["network"]["projected_crs"],
        "length_definition": "length_m = OSMnx great-circle length; length_projected_m = UTM 46N planar length",
        "n_nodes": int(len(nodes)),
        "n_edges": int(len(edges)),
        "n_sim_edges": n_sim,
        "n_sim_nodes": int(len(comp)),
        "sim_bbox_s_n_w_e": sub_cfg["bbox"],
        "sim_highway_classes": sorted(classes),
        "filters": [
            "OSMnx network_type='drive' (excludes service roads, footways, private-access ways per OSMnx filter)",
            "retain_all=False: largest weakly connected component only",
            "Edges with access in {no, private, delivery, agricultural, forestry, emergency} flagged routable=False",
            "Simulation subnetwork: listed highway classes, both endpoints inside bbox, largest strongly connected component",
        ],
        "turn_restrictions": "NOT processed. OSM turn-restriction relations are not modelled in Phase 1.",
    }
    write_json(PROCESSED / "road_network_metadata.json", meta)
    LOG.info("Wrote processed network files to %s", PROCESSED)
    return meta


def main() -> None:
    argparse.ArgumentParser(description=__doc__).parse_args()
    build(load_config())


if __name__ == "__main__":
    main()
