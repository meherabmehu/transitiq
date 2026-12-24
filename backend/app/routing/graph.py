"""Turn-aware routing graph of the simulated subnetwork (517 directed edges, 367 nodes).

Representation: an **edge-based** (line) graph. A search state is a directed road edge;
a transition ``a -> b`` exists only if ``intersection_movements.parquet`` lists the
movement at the shared node and marks it ``is_valid_movement``. Parallel edges between
the same node pair stay distinct (``road_id`` contains the multigraph key).

Hard constraints (never relaxed by a cost):

* road direction (the OSM graph is directed; one-way rules are already applied),
* OSM-mapped prohibited turn movements (``restriction_status = prohibited_osm``),
* OSM access rules (``access:no`` / ``access:permit`` relations and non-through ``access``
  tags of the processed network) on simulated edges: such a road may only be the first or
  the last edge of a route (0 edges for V2.1: every OSM access rule lies outside the
  subnetwork; docs/routing_restrictions_audit.md),
* closed edges (excluded from the search, not penalised),
* valid endpoints and continuous connectivity (checked by :meth:`RoutingGraph.validate`).

Routes are **edge-simple** (no road is used twice). A junction may be passed twice only when
that is the cheapest legal way, e.g. around a block instead of a penalised U-turn.

Conservative policy for what OSM does not cover: OSM has no U-turn data for the simulated
network, so U-turn movements are allowed but carry a choice penalty
(:data:`U_TURN_PENALTY_S`, not part of the ETA) and are flagged in every route that uses
one. Legal coverage is therefore limited to the restrictions mapped in OSM; it is not a
complete record of Dhaka traffic rules.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.core.errors import AppError
from app.data.context import DatasetContext

U_TURN_PENALTY_S = 120.0
MAX_SNAP_M = 400.0
#: Generous study-area bounding box (lon_min, lat_min, lon_max, lat_max); requests outside
#: it are rejected before snapping.
STUDY_BBOX = (90.33, 23.70, 90.46, 23.83)
#: OSM ``access`` values that forbid through traffic for a motor vehicle. ``destination``
#: allows a road only as the first or last edge of a trip, which is how every value in this
#: set is enforced (never as an intermediate edge).
NON_THROUGH_ACCESS = frozenset({"no", "permit", "private", "destination", "delivery", "customers", "agricultural",
                                "forestry"})


@dataclass(frozen=True)
class Route:
    edges: tuple[int, ...]
    cost: float

    @property
    def key(self) -> tuple[int, ...]:
        return self.edges


@dataclass
class RoutingGraph:
    ctx: DatasetContext
    road_id: np.ndarray = field(init=False)
    source: np.ndarray = field(init=False)
    target: np.ndarray = field(init=False)
    length_m: np.ndarray = field(init=False)
    tff_s: np.ndarray = field(init=False)
    capacity_vph: np.ndarray = field(init=False)
    highway_class: np.ndarray = field(init=False)

    def __post_init__(self) -> None:
        e = self.ctx.edges
        self.road_id = e["road_id"].to_numpy()
        self.source = e["source_node"].to_numpy(np.int64)
        self.target = e["target_node"].to_numpy(np.int64)
        self.length_m = e["length_m"].to_numpy(float)
        self.tff_s = e["free_flow_time_sec"].to_numpy(float)
        cap = e["capacity_v2_vph"].to_numpy(float)
        self.capacity_vph = np.where(np.isfinite(cap) & (cap > 0), cap, e["capacity_vph"].to_numpy(float))
        self.highway_class = e["highway_class"].to_numpy()
        self.is_connector = e["is_junction_connector"].fillna(False).to_numpy(bool)
        self.control_type = e["control_type"].fillna("unknown").to_numpy()
        self.n = len(e)
        idx = self.ctx.sim_index

        mv = self.ctx.table("datasets/derived/intersection_movements.parquet")
        self.successors: list[list[tuple[int, bool]]] = [[] for _ in range(self.n)]
        self.prohibited: set[tuple[int, int]] = set()
        self.movement_type: dict[tuple[int, int], str] = {}
        for r in mv.itertuples(index=False):
            a, b = idx.get(r.from_road_id), idx.get(r.to_road_id)
            if a is None or b is None:
                continue
            self.movement_type[(a, b)] = r.movement_type
            if not r.is_valid_movement:
                self.prohibited.add((a, b))
                continue
            self.successors[a].append((b, r.movement_type == "u_turn"))

        tr = self.ctx.table("datasets/supplementary/turn_restrictions.parquet")
        # Access rules are matched by road id membership in the simulated network, not by the
        # ``mapping_status`` label, so a relabelled or re-generated table cannot silently drop a
        # rule that does fall on the subnetwork. The processed-network ``access`` tag is checked
        # as a second, independent source. For V2.1 both give 0 edges: the 80 OSM access rules
        # (26 access=no, 54 access=permit) all lie on edges outside the 517-edge subnetwork and
        # none touches a subnetwork node (docs/routing_restrictions_audit.md).
        rules = tr[(tr.record_kind == "edge_rule") & tr.restriction_type.astype(str).str.startswith("access:")]
        from_rules = {idx[r] for r in rules["from_edge"].dropna() if r in idx}
        tag = self.ctx.edges["access"].fillna("").astype(str).str.lower()
        from_tags = {int(i) for i in np.flatnonzero(tag.isin(NON_THROUGH_ACCESS).to_numpy(bool))}
        self.access_restricted = from_rules | from_tags
        routable = self.ctx.edges["routable"].fillna(True).to_numpy(bool) if "routable" in self.ctx.edges else np.ones(self.n, bool)
        #: edges the processed network marks as not routable: never used, not even as an endpoint
        self.non_routable = frozenset(int(i) for i in np.flatnonzero(~routable))
        self.access_audit = {
            "osm_access_rules": int(len(rules)),
            "osm_access_rules_on_sim_edges": len(from_rules),
            "osm_access_rules_mapping_status": {str(k): int(v) for k, v in rules["mapping_status"].value_counts().items()},
            "sim_edges_with_non_through_access_tag": len(from_tags),
            "sim_edges_not_routable": len(self.non_routable),
            "non_through_access_values": sorted(NON_THROUGH_ACCESS),
        }
        self.turn_relations_mapped = int(((tr.record_kind == "turn_relation")
                                          & (tr.mapping_status == "mapped_sim_network")).sum())
        self.turn_relations_unresolved = int(((tr.record_kind == "turn_relation")
                                              & tr.mapping_status.str.startswith("unresolved")).sum())

        self._tgt = [int(x) for x in self.target]
        self.out_edges: dict[int, list[int]] = {}
        self.in_edges: dict[int, list[int]] = {}
        for i in range(self.n):
            self.out_edges.setdefault(int(self.source[i]), []).append(i)
            self.in_edges.setdefault(int(self.target[i]), []).append(i)
        self._build_snapping()

    # ---- geometry and snapping -----------------------------------------------------------
    def _build_snapping(self) -> None:
        import shapely
        from pyproj import Transformer
        from scipy.spatial import cKDTree

        self.geometry = shapely.from_wkb(self.ctx.edges["geometry"].to_numpy())
        nodes = self.ctx.nodes.set_index("node_id")
        ids = sorted(set(self.out_edges) | set(self.in_edges))
        self.node_ids = np.array(ids, dtype=np.int64)
        self.node_lon = nodes.loc[ids, "lon"].to_numpy(float)
        self.node_lat = nodes.loc[ids, "lat"].to_numpy(float)
        self._to_utm = Transformer.from_crs(4326, 32646, always_xy=True)
        x, y = self._to_utm.transform(self.node_lon, self.node_lat)
        self._tree = cKDTree(np.column_stack([x, y]))

    def snap(self, lat: float, lon: float, role: str = "origin") -> tuple[int, float]:
        """Nearest simulated-network node within :data:`MAX_SNAP_M`; 422 otherwise."""
        if not (math.isfinite(lat) and math.isfinite(lon)):
            raise AppError(422, "VALIDATION_ERROR", "coordinates must be finite numbers", {"role": role})
        lo0, la0, lo1, la1 = STUDY_BBOX
        if not (lo0 <= lon <= lo1 and la0 <= lat <= la1):
            raise AppError(422, "OUT_OF_COVERAGE", f"{role} is outside the modelled study area",
                           {"role": role, "lat": lat, "lon": lon, "bbox": STUDY_BBOX})
        x, y = self._to_utm.transform(lon, lat)
        dist, k = self._tree.query([x, y])
        if dist > MAX_SNAP_M:
            raise AppError(422, "OUT_OF_COVERAGE",
                           f"{role} is {dist:.0f} m from the nearest simulated road node (max {MAX_SNAP_M:.0f} m)",
                           {"role": role, "distance_m": round(float(dist), 1), "max_snap_m": MAX_SNAP_M})
        return int(self.node_ids[k]), float(dist)

    def node_coord(self, node: int) -> tuple[float, float]:
        k = int(np.searchsorted(self.node_ids, node))
        return float(self.node_lon[k]), float(self.node_lat[k])

    def route_geometry(self, edges: tuple[int, ...] | list[int]) -> list[list[float]]:
        import shapely

        coords: list[list[float]] = []
        for e in edges:
            pts = shapely.get_coordinates(self.geometry[e]).tolist()
            if coords and pts and coords[-1] == pts[0]:
                pts = pts[1:]
            coords.extend([[round(p[0], 6), round(p[1], 6)] for p in pts])
        return coords

    # ---- search --------------------------------------------------------------------------
    def shortest(self, o_node: int, d_node: int, weight: np.ndarray, *,
                 banned_edges: set[int] | frozenset[int] = frozenset(),
                 banned_moves: set[tuple[int, int]] | frozenset = frozenset(),
                 banned_nodes: set[int] | frozenset[int] = frozenset(),
                 start_edges: list[int] | None = None) -> Route | None:
        """Edge-based Dijkstra from node ``o_node`` to node ``d_node`` (edge-simple path)."""
        if o_node == d_node:
            return None
        if self.non_routable:
            banned_edges = frozenset(banned_edges) | self.non_routable
        starts = start_edges if start_edges is not None else self.out_edges.get(o_node, [])
        wl = weight.tolist() if hasattr(weight, "tolist") else list(weight)
        tgt = self._tgt
        isf = math.isfinite
        acc = self.access_restricted
        succ = self.successors
        dist: dict[int, float] = {}
        prev: dict[int, int] = {}
        heap: list[tuple[float, int]] = []
        inf = math.inf
        for e in starts:
            we = wl[e]
            if e in banned_edges or not isf(we) or tgt[e] in banned_nodes:
                continue
            # an access-restricted road may be the FIRST edge (the trip starts on it), as in validate()
            if we < dist.get(e, inf):
                dist[e] = we
                prev[e] = -1
                heapq.heappush(heap, (we, e))
        while heap:
            c, a = heapq.heappop(heap)
            if c > dist.get(a, inf):
                continue
            if tgt[a] == d_node:
                path = [a]
                while prev[path[-1]] != -1:
                    path.append(prev[path[-1]])
                path.reverse()
                return Route(tuple(path), c)
            for b, uturn in succ[a]:
                wb = wl[b]
                if b in banned_edges or not isf(wb) or (banned_moves and (a, b) in banned_moves):
                    continue
                tb = tgt[b]
                if tb in banned_nodes or tb == o_node:
                    continue
                if b in acc and tb != d_node:
                    continue
                nc = c + wb + (U_TURN_PENALTY_S if uturn else 0.0)
                if nc < dist.get(b, inf):
                    dist[b] = nc
                    prev[b] = a
                    heapq.heappush(heap, (nc, b))
        return None

    def one_to_many(self, o_node: int, weight: np.ndarray, *,
                    banned_edges: set[int] | frozenset[int] = frozenset(),
                    targets: set[int] | frozenset[int] | None = None) -> dict[int, Route]:
        """Exact edge-based Dijkstra from ``o_node`` to every node (or every node in ``targets``).

        Same state space, pruning and costs as :meth:`shortest` (turn-legal movements, U-turn
        choice penalty, closures, access-restricted edges only as the first or the final edge,
        no return to the origin node), so ``one_to_many(o, w)[d].cost == shortest(o, d, w).cost`` for every
        reachable ``d``. One search replaces one :meth:`shortest` call per destination.
        """
        if self.non_routable:
            banned_edges = frozenset(banned_edges) | self.non_routable
        wl = weight.tolist() if hasattr(weight, "tolist") else list(weight)
        tgt = self._tgt
        isf = math.isfinite
        acc = self.access_restricted
        succ = self.successors
        dist: dict[int, float] = {}
        prev: dict[int, int] = {}
        heap: list[tuple[float, int]] = []
        inf = math.inf
        for e in self.out_edges.get(o_node, []):
            we = wl[e]
            if e in banned_edges or not isf(we):
                continue
            if we < dist.get(e, inf):
                dist[e] = we
                prev[e] = -1
                heapq.heappush(heap, (we, e))
        best: dict[int, tuple[float, int]] = {}
        remaining = None if targets is None else set(targets) - {o_node}
        while heap:
            c, a = heapq.heappop(heap)
            if c > dist.get(a, inf):
                continue
            ta = tgt[a]
            if ta != o_node and ta not in best:
                best[ta] = (c, a)
                if remaining is not None:
                    remaining.discard(ta)
                    if not remaining:
                        break
            if a in acc and prev[a] != -1:   # restricted road: only as the first or the last edge
                continue
            for b, uturn in succ[a]:
                wb = wl[b]
                if b in banned_edges or not isf(wb):
                    continue
                if tgt[b] == o_node:
                    continue
                nc = c + wb + (U_TURN_PENALTY_S if uturn else 0.0)
                if nc < dist.get(b, inf):
                    dist[b] = nc
                    prev[b] = a
                    heapq.heappush(heap, (nc, b))
        out: dict[int, Route] = {}
        for node, (c, last) in best.items():
            if targets is not None and node not in targets:
                continue
            path = [last]
            while prev[path[-1]] != -1:
                path.append(prev[path[-1]])
            path.reverse()
            out[node] = Route(tuple(path), c)
        return out

    def k_shortest(self, o_node: int, d_node: int, weight: np.ndarray, k: int, *,
                   banned_edges: frozenset[int] = frozenset(), max_candidates: int = 12) -> list[Route]:
        """Yen's algorithm on the edge graph: edge-simple, turn-legal, in increasing cost."""
        first = self.shortest(o_node, d_node, weight, banned_edges=banned_edges)
        if first is None:
            return []
        found: list[Route] = [first]
        cands: list[tuple[float, tuple[int, ...]]] = []
        seen = {first.edges}
        while len(found) < max_candidates:
            last = found[-1].edges
            for i in range(len(last)):
                root = last[:i]
                root_nodes = [int(self.source[last[0]])] + [int(self.target[x]) for x in root]
                spur_node = root_nodes[-1]
                b_edges = set(banned_edges)
                b_moves: set[tuple[int, int]] = set()
                for r in found:
                    if r.edges[:i] == root and len(r.edges) > i:
                        if i == 0:
                            b_edges.add(r.edges[0])
                        else:
                            b_moves.add((r.edges[i - 1], r.edges[i]))
                b_nodes = set(root_nodes[:-1])
                if i == 0:
                    spur = self.shortest(spur_node, d_node, weight, banned_edges=b_edges,
                                         banned_nodes=b_nodes)
                else:
                    starts = [b for b, _ in self.successors[root[-1]]
                              if (root[-1], b) not in b_moves
                              and (b not in self.access_restricted or int(self.target[b]) == d_node)]
                    if not starts:
                        continue
                    spur = self.shortest(spur_node, d_node, weight, banned_edges=b_edges,
                                         banned_nodes=b_nodes, start_edges=starts)
                if spur is None:
                    continue
                edges = root + spur.edges
                if edges in seen or len(edges) != len(set(edges)):
                    continue
                seen.add(edges)
                heapq.heappush(cands, (self.cost(edges, weight), edges))
            if not cands:
                break
            c, edges = heapq.heappop(cands)
            found.append(Route(edges, c))
            if len(found) >= k and len(found) >= max_candidates:
                break
        return found

    def cost(self, edges: tuple[int, ...] | list[int], weight: np.ndarray) -> float:
        c = float(np.sum(weight[list(edges)]))
        for a, b in zip(edges[:-1], edges[1:]):
            if self.movement_type.get((a, b)) == "u_turn":
                c += U_TURN_PENALTY_S
        return c

    # ---- validation ----------------------------------------------------------------------
    def validate(self, edges: tuple[int, ...] | list[int], o_node: int | None = None,
                 d_node: int | None = None, closed: set[int] | frozenset[int] = frozenset()) -> list[str]:
        """Return the list of violated hard constraints (empty = legal)."""
        problems: list[str] = []
        if not edges:
            return ["empty route"]
        if o_node is not None and int(self.source[edges[0]]) != o_node:
            problems.append("route does not start at the origin node")
        if d_node is not None and int(self.target[edges[-1]]) != d_node:
            problems.append("route does not end at the destination node")
        allowed = {(a, b) for a in set(edges[:-1]) for b, _ in self.successors[a]}
        for a, b in zip(edges[:-1], edges[1:]):
            if int(self.target[a]) != int(self.source[b]):
                problems.append(f"discontinuity between {self.road_id[a]} and {self.road_id[b]}")
            elif (a, b) in self.prohibited:
                problems.append(f"prohibited turn {self.road_id[a]} -> {self.road_id[b]}")
            elif (a, b) not in allowed:
                problems.append(f"movement not in the movement table: {self.road_id[a]} -> {self.road_id[b]}")
        for e in edges:
            if e in closed:
                problems.append(f"closed road {self.road_id[e]}")
            if e in self.non_routable:
                problems.append(f"road not routable in the processed network: {self.road_id[e]}")
        for e in edges[1:-1]:
            if e in self.access_restricted:
                problems.append(f"access-restricted road used as a through road: {self.road_id[e]}")
        if len(edges) != len(set(edges)):
            problems.append("route repeats a road (loop)")
        return problems

    def u_turns(self, edges: tuple[int, ...] | list[int]) -> list[int]:
        return [int(self.target[a]) for a, b in zip(edges[:-1], edges[1:])
                if self.movement_type.get((a, b)) == "u_turn"]

    def overlap(self, a: tuple[int, ...], b: tuple[int, ...]) -> float:
        """Share of route ``a``'s length also used by route ``b``."""
        shared = set(a) & set(b)
        return float(self.length_m[list(shared)].sum() / max(self.length_m[list(a)].sum(), 1e-9)) if shared else 0.0

    def coverage(self) -> dict:
        return {
            "edges": self.n, "nodes": len(self.node_ids),
            "movements_allowed": int(sum(len(s) for s in self.successors)),
            "movements_prohibited_osm": len(self.prohibited),
            "u_turn_movements": int(sum(1 for s in self.successors for _, u in s if u)),
            "access_restricted_edges": len(self.access_restricted),
            "access_audit": self.access_audit,
            "turn_relations_mapped_to_sim": self.turn_relations_mapped,
            "turn_relations_unresolved": self.turn_relations_unresolved,
            "u_turn_policy": f"allowed with a {U_TURN_PENALTY_S:.0f} s choice penalty and flagged (no OSM U-turn data)",
            "legal_coverage_note": "only OSM-mapped restrictions are enforced; not a complete record of Dhaka rules",
        }


def edge_frame(graph: RoutingGraph) -> pd.DataFrame:
    return pd.DataFrame({"road_id": graph.road_id, "length_m": graph.length_m, "tff_s": graph.tff_s})
