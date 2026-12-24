"""Array representation of the simulation subnetwork and candidate paths.

The simulation subnetwork is a directed multigraph. Routing algorithms that
need a simple ``DiGraph`` collapse parallel edges to the edge with the lowest
free-flow time; the chosen ``road_id`` is retained in ``uv_to_edge`` so every
path is always expressed in true directed edge identities.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import islice

import networkx as nx
import numpy as np
import pandas as pd

from scripts.common import PROCESSED


@dataclass
class SimNetwork:
    edges: pd.DataFrame                    # one row per simulation edge, ordered by sim index
    road_id: np.ndarray
    source: np.ndarray
    target: np.ndarray
    length_m: np.ndarray
    lanes: np.ndarray
    ffs_kph: np.ndarray
    capacity_vph: np.ndarray
    tff_s: np.ndarray
    storage_veh: np.ndarray
    graph: nx.DiGraph
    uv_to_edge: dict[tuple[int, int], int]
    node_lat: dict[int, float] = field(default_factory=dict)
    node_lon: dict[int, float] = field(default_factory=dict)

    @property
    def n_edges(self) -> int:
        return len(self.road_id)


def load_sim_network(cfg: dict) -> SimNetwork:
    """Load the processed simulation subnetwork into contiguous arrays."""
    edges = pd.read_parquet(PROCESSED / "road_edges.parquet")
    nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet", columns=["node_id", "lat", "lon"])
    sim = edges[edges["in_sim_subnetwork"]].sort_values("sim_edge_index").reset_index(drop=True)
    if not np.array_equal(sim["sim_edge_index"].to_numpy(), np.arange(len(sim))):
        raise ValueError("sim_edge_index must be contiguous 0..N-1")

    dt = cfg["simulation"]["substep_seconds"]
    cap = sim["capacity_vph"].to_numpy(float)
    floor = cap * cfg["simulation"].get("storage_floor_seconds_of_capacity", 60) / 3600.0
    storage = np.maximum(sim["storage_capacity_veh"].to_numpy(float) * cfg["simulation"].get("storage_multiplier", 1.0), floor)
    storage = np.maximum(storage, cap * dt / 3600.0 * 1.5)

    G = nx.DiGraph()
    uv_to_edge: dict[tuple[int, int], int] = {}
    for idx, (u, v, t) in enumerate(zip(sim["source_node"], sim["target_node"], sim["free_flow_time_sec"])):
        key = (int(u), int(v))
        if key not in uv_to_edge or t < G.edges[key]["tff"]:
            uv_to_edge[key] = idx
            G.add_edge(*key, tff=float(t), length=float(sim.at[idx, "length_m"]))
    lookup = nodes.set_index("node_id")
    return SimNetwork(
        edges=sim,
        road_id=sim["road_id"].to_numpy(str),
        source=sim["source_node"].to_numpy("int64"),
        target=sim["target_node"].to_numpy("int64"),
        length_m=sim["length_m"].to_numpy(float),
        lanes=sim["lanes"].to_numpy(int),
        ffs_kph=sim["free_flow_speed_kph"].to_numpy(float),
        capacity_vph=cap,
        tff_s=sim["free_flow_time_sec"].to_numpy(float),
        storage_veh=storage,
        graph=G,
        uv_to_edge=uv_to_edge,
        node_lat=lookup["lat"].to_dict(),
        node_lon=lookup["lon"].to_dict(),
    )


@dataclass
class PathSet:
    """Candidate paths for every OD pair, flattened into segment arrays."""
    path_od: np.ndarray        # (P,) OD index of each path
    path_rank: np.ndarray      # (P,) 0 = free-flow shortest
    path_tff: np.ndarray       # (P,) free-flow path time (s)
    path_edges: list[np.ndarray]
    seg_path: np.ndarray       # (S,) path of each segment
    seg_edge: np.ndarray       # (S,) edge of each segment
    seg_next: np.ndarray       # (S,) next segment index or -1
    path_first_seg: np.ndarray # (P,)
    n_od: int


def path_overlap(a: np.ndarray, b: np.ndarray, length_m: np.ndarray) -> float:
    """Share of path ``a``'s length that is also used by path ``b``."""
    shared = np.intersect1d(a, b, assume_unique=True)
    return float(length_m[shared].sum() / max(length_m[a].sum(), 1e-9))


def k_shortest_paths(net: SimNetwork, od_nodes: list[tuple[int, int]], k: int, max_detour: float,
                     max_overlap: float = 1.0, max_candidates: int | None = None) -> PathSet:
    """Diverse K loopless shortest paths by free-flow time.

    Candidates come from Yen's algorithm (networkx.shortest_simple_paths) in
    increasing free-flow time. A candidate is kept only if its length overlap
    with every already accepted path is <= ``max_overlap`` and its time is within
    ``max_detour`` x the shortest path time.
    """
    max_candidates = max_candidates or k
    path_od, path_rank, path_tff, path_edges = [], [], [], []
    for od_idx, (o, d) in enumerate(od_nodes):
        gen = nx.shortest_simple_paths(net.graph, o, d, weight="tff")
        best = None
        accepted: list[np.ndarray] = []
        for nodes in islice(gen, max_candidates):
            eidx = np.array([net.uv_to_edge[(a, b)] for a, b in zip(nodes[:-1], nodes[1:])], dtype=np.int32)
            t = float(net.tff_s[eidx].sum())
            if best is None:
                best = t
            elif t > max_detour * best:
                break
            if any(path_overlap(eidx, acc, net.length_m) > max_overlap for acc in accepted):
                continue
            accepted.append(eidx)
            path_od.append(od_idx)
            path_rank.append(len(accepted) - 1)
            path_tff.append(t)
            path_edges.append(eidx)
            if len(accepted) >= k:
                break
    seg_path, seg_edge, seg_next, first = [], [], [], []
    offset = 0
    for p, eidx in enumerate(path_edges):
        n = len(eidx)
        first.append(offset)
        seg_path.extend([p] * n)
        seg_edge.extend(eidx.tolist())
        seg_next.extend(list(range(offset + 1, offset + n)) + [-1])
        offset += n
    return PathSet(
        path_od=np.array(path_od, dtype=np.int32),
        path_rank=np.array(path_rank, dtype=np.int8),
        path_tff=np.array(path_tff),
        path_edges=path_edges,
        seg_path=np.array(seg_path, dtype=np.int32),
        seg_edge=np.array(seg_edge, dtype=np.int32),
        seg_next=np.array(seg_next, dtype=np.int64),
        path_first_seg=np.array(first, dtype=np.int64),
        n_od=len(od_nodes),
    )
