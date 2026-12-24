"""Routing engine audit (requirement C5, F09) over the V2.1 simulated subnetwork.

Sections (``--sections``, default all; results are merged into the existing JSON):

* ``routing``: all 650 zone OD pairs of ``alternative_paths.parquet``, on free-flow weights
  and on the replayed state at the default replay time: route success, hard-constraint
  violations, alternative counts (Yen, overlap <= 0.8, detour <= 1.6), single-route OD
  pairs, overlap and detour distributions, U-turn usage, the 6 known illegal generator
  paths, and per-request latencies.
* ``restrictions``: every OSM turn-restriction relation and every OSM access rule, classified
  by whether and how it can affect the 517-edge subnetwork (docs/routing_restrictions_audit.md).
* ``legal_paths``: the operational candidate path set without prohibited movements,
  ``datasets/operational/v2_1/candidate_paths_legal.parquet`` (+ per-relation audit table and
  manifest). The canonical ``candidate_paths.parquet`` is never modified.
* ``emergency``: hospital selection on the synthetic ambulance requests
  (``emergency_requests.parquet``): exact one-to-many network search vs the earlier
  12-hospital straight-line shortlist (choice, ETA difference, unreachable cases, latency).

Run from ``backend/``: ``../.venv/Scripts/python.exe scripts/routing_audit.py [--sections ...]``
Writes ``backend/docs/results/routing_audit.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.config import Settings  # noqa: E402
from app.data.context import load_context  # noqa: E402
from app.routing.graph import RoutingGraph  # noqa: E402
from app.services.routing import MAX_DETOUR_RATIO, MAX_OVERLAP, RoutingEngine  # noqa: E402
from app.services.state import TrafficState  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "docs" / "results" / "routing_audit.json"
SECTIONS = ("routing", "restrictions", "legal_paths", "emergency")
#: generator path-set rules (configs, ``routing`` block of V2.1): k_paths 4, max_candidates 15,
#: max_overlap 0.8, max_detour_ratio 1.6 (free-flow time)
GEN_MAX_CANDIDATES, GEN_MAX_OVERLAP, GEN_MAX_DETOUR = 15, 0.8, 1.6
#: replacement search pool: larger than the generator's 15 because near-duplicates of the
#: canonical paths (which the overlap rule rejects) take most of the first 15 slots
REPLACEMENT_POOL = 30
OSMNX_CACHE = ("797b37e5832417fdddfb96ce288b374936b23801.json", "b1d47cc259142dd660157d1e87899a6bc4a4abf6.json")


def q(a, p):
    return None if len(a) == 0 else round(float(np.percentile(a, p)), 3)


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def git_head(root: Path) -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True,
                              timeout=10).stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


# ---- routing ----------------------------------------------------------------------------
def audit_routing(ctx, g: RoutingGraph, st: TrafficState, eng: RoutingEngine) -> dict:
    i = ctx.clock.current_interval()
    alt = ctx.table("datasets/derived/alternative_paths.parquet")
    ods = alt[["origin_node", "destination_node"]].drop_duplicates().astype("int64").to_numpy()
    res: dict = {"od_pairs": int(len(ods)), "coverage": g.coverage()}
    for label, w in (("free_flow", g.tff_s), ("replay_state", st.snapshot(i).tt_route)):
        fails, viol, n_alt, overlaps, detours, uturn_routes, lat_sp, lat_k = 0, 0, [], [], [], 0, [], []
        for o, d in ods:
            o, d = int(o), int(d)
            t = time.perf_counter()
            r = g.shortest(o, d, w)
            lat_sp.append((time.perf_counter() - t) * 1000)
            if r is None:
                fails += 1
                continue
            t = time.perf_counter()
            ks = g.k_shortest(o, d, w, 4, max_candidates=7)
            lat_k.append((time.perf_counter() - t) * 1000)
            kept = []
            for x in ks:
                if x.cost > MAX_DETOUR_RATIO * ks[0].cost:
                    break
                if any(g.overlap(x.edges, y) > MAX_OVERLAP for y in kept):
                    continue
                kept.append(x.edges)
                if len(kept) >= 4:
                    break
            for x in kept:
                viol += bool(g.validate(x, o, d))
                uturn_routes += bool(g.u_turns(x))
            n_alt.append(len(kept))
            base = float(np.sum(w[list(kept[0])]))
            for x in kept[1:]:
                overlaps.append(g.overlap(x, kept[0]))
                detours.append(float(np.sum(w[list(x)])) / base)
        n_alt_a = np.array(n_alt)
        res[label] = {
            "routable_od_pairs": int(len(ods) - fails), "unroutable_od_pairs": fails,
            "routes_with_violations": int(viol), "routes_using_u_turn": int(uturn_routes),
            "alternatives_per_od": {str(k): int((n_alt_a == k).sum()) for k in range(1, 5)},
            "single_route_od_pairs": int((n_alt_a == 1).sum()),
            "mean_routes_per_od": round(float(n_alt_a.mean()), 3),
            "overlap_vs_first": {"median": q(overlaps, 50), "p90": q(overlaps, 90), "max": q(overlaps, 100)},
            "cost_ratio_vs_first": {"median": q(detours, 50), "p90": q(detours, 90), "max": q(detours, 100)},
            "latency_ms": {"dijkstra_p50": q(lat_sp, 50), "dijkstra_p95": q(lat_sp, 95),
                           "yen7_p50": q(lat_k, 50), "yen7_p95": q(lat_k, 95)},
        }

    cp = ctx.table(str((ctx.synthetic_dir / "candidate_paths.parquet").relative_to(ctx.repo_root)))
    bad = []
    for r in cp.itertuples():
        e = [ctx.sim_index[x] for x in r.road_ids.split(";")]
        p = g.validate(e)
        if p:
            bad.append({"path_id": r.path_id, "problems": p})
    res["generator_candidate_paths"] = {"total": len(cp), "with_violations": len(bad), "details": bad}

    lat = []
    for o, d in ods[:200]:
        t = time.perf_counter()
        eng.plan(int(o), int(d), i, "F", 3)
        lat.append((time.perf_counter() - t) * 1000)
    res["engine_plan_strategy_F_ms"] = {"n": len(lat), "p50": q(lat, 50), "p95": q(lat, 95), "max": q(lat, 100),
                                        "note": "cold candidate cache; one process; no prediction service attached"}
    res["replay_interval"] = ctx.timestamp_of(i).isoformat()
    return res


# ---- restrictions -----------------------------------------------------------------------
def _hav(lat1, lon1, lat2, lon2):
    r = np.radians
    dp, dl = r(lat2 - lat1), r(lon2 - lon1)
    h = np.sin(dp / 2) ** 2 + np.cos(r(lat1)) * np.cos(r(lat2)) * np.sin(dl / 2) ** 2
    return 2 * 6371000.0 * np.arcsin(np.sqrt(h))


def restriction_table(ctx, g: RoutingGraph) -> tuple[pd.DataFrame, dict]:
    """One row per OSM turn-restriction relation with the reason it does or does not act on
    the simulated subnetwork. Evidence: the raw Overpass relations, the processed network
    (``osm_way_ids`` of every edge, so merged ways of the simplified graph are found), the
    simulated subnetwork and the OSM node coordinates of the network download cache."""
    root = ctx.repo_root
    raw = json.loads((root / "datasets/raw/supplementary/osm_restrictions.json").read_text(encoding="utf-8"))["elements"]
    tr = ctx.table("datasets/supplementary/turn_restrictions.parquet")
    status = {int(r.osm_relation_id): r.mapping_status for r in tr[tr.record_kind == "turn_relation"].itertuples()}
    E = ctx.read_static("road_edges_full", ctx.processed_dir / "road_edges.parquet",
                        ["road_id", "source_node", "target_node", "osm_way_ids", "in_sim_subnetwork", "oneway"])
    way_edges: dict[int, list[int]] = {}
    for k, ways in enumerate(E["osm_way_ids"].astype(str)):
        for w in ways.split(";"):
            w = w.strip()
            if w.lstrip("-").isdigit():
                way_edges.setdefault(int(w), []).append(k)
    in_sim = E["in_sim_subnetwork"].to_numpy(bool)
    src, tgt, rid = E["source_node"].to_numpy(np.int64), E["target_node"].to_numpy(np.int64), E["road_id"].to_numpy()
    N = ctx.nodes
    full_nodes = set(N["node_id"].astype("int64"))
    sim_nodes = N[N["in_sim_subnetwork"]]
    sim_node_set = set(sim_nodes["node_id"].astype("int64"))
    coords: dict[int, tuple[float, float]] = {}
    way_nodes: dict[int, list[int]] = {}
    for f in OSMNX_CACHE:
        p = root / "datasets/raw/osm/cache" / f
        if not p.is_file():
            continue
        for el in json.loads(p.read_text(encoding="utf-8")).get("elements", []):
            if el["type"] == "node":
                coords[el["id"]] = (el["lat"], el["lon"])
            elif el["type"] == "way":
                way_nodes[el["id"]] = el.get("nodes", [])

    def dist_to_sim(osm_ids_nodes: list[int], osm_ids_ways: list[int]) -> float | None:
        pts = [coords[n] for n in osm_ids_nodes if n in coords]
        for w in osm_ids_ways:
            pts += [coords[n] for n in way_nodes.get(w, []) if n in coords]
        if not pts:
            return None
        return float(min(_hav(la, lo, sim_nodes["lat"].to_numpy(), sim_nodes["lon"].to_numpy()).min() for la, lo in pts))

    rows = []
    for el in raw:
        m, tags = el.get("members", []), el.get("tags", {})
        frm = [x["ref"] for x in m if x["role"] == "from" and x["type"] == "way"]
        to = [x["ref"] for x in m if x["role"] == "to" and x["type"] == "way"]
        via_n = [x["ref"] for x in m if x["role"] == "via" and x["type"] == "node"]
        via_w = [x["ref"] for x in m if x["role"] == "via" and x["type"] == "way"]
        rtype = tags.get("restriction") or next((v for k, v in tags.items() if k.startswith("restriction:")), None)
        ways = frm + to + via_w
        sim_way = {w: any(in_sim[k] for k in way_edges.get(w, [])) for w in ways}
        full_way = {w: w in way_edges for w in ways}
        d_sim = dist_to_sim(via_n, ways)
        row = {"osm_relation_id": int(el["id"]), "restriction_type": rtype, "mapping_status_canonical": status.get(int(el["id"])),
               "from_ways": ";".join(map(str, frm)), "to_ways": ";".join(map(str, to)),
               "via_nodes": ";".join(map(str, via_n)), "via_ways": ";".join(map(str, via_w)),
               "implicit": tags.get("implicit"), "n_members": len(m),
               "ways_in_processed_network": int(sum(full_way.values())), "ways_in_sim_subnetwork": int(sum(sim_way.values())),
               "via_node_in_processed_network": bool(via_n and via_n[0] in full_nodes),
               "via_node_in_sim_subnetwork": bool(via_n and via_n[0] in sim_node_set),
               "min_distance_to_sim_node_m": None if d_sim is None else round(d_sim, 0),
               "sim_from_edge": None, "sim_to_edge": None}
        if len(frm) != 1 or len(to) != 1:
            cls, why = "not_a_simple_turn", (f"relation has {len(frm)} from-way(s) and {len(to)} to-way(s); "
                                             "none of its members is in the processed network")
            if any(full_way.values()):
                why = f"relation has {len(frm)} from-way(s) and {len(to)} to-way(s)"
        elif not sim_way[frm[0]] or not sim_way[to[0]]:
            missing = [r for r, w in (("from", frm[0]), ("to", to[0])) if not sim_way[w]]
            where = "processed network" if not (full_way[frm[0]] and full_way[to[0]]) else "simulated subnetwork"
            cls = "outside_subnetwork"
            why = (f"{' and '.join(missing)}-way not part of any {where} edge"
                   + ("" if d_sim is None else f"; nearest subnetwork node {d_sim:.0f} m away")
                   + ("" if not via_w else "; via-way relation"))
        elif via_w:
            cls, why = "via_way_on_subnetwork", "via-way relation on the subnetwork (not modelled by a single movement)"
        else:
            vn = int(via_n[0]) if via_n else None
            f_end = [k for k in way_edges[frm[0]] if in_sim[k] and tgt[k] == vn]
            t_start = [k for k in way_edges[to[0]] if in_sim[k] and src[k] == vn]
            t_end = [k for k in way_edges[to[0]] if in_sim[k] and tgt[k] == vn]
            row["sim_from_edge"] = rid[f_end[0]] if len(f_end) == 1 else None
            row["sim_to_edge"] = rid[t_start[0]] if len(t_start) == 1 else None
            if len(f_end) == 1 and len(t_start) == 1:
                a, b = ctx.sim_index[rid[f_end[0]]], ctx.sim_index[rid[t_start[0]]]
                prohibitive = str(rtype).startswith("no_")
                if prohibitive and (a, b) in g.prohibited:
                    cls, why = "enforced_on_subnetwork", "movement excluded from the routing graph"
                elif prohibitive:
                    cls, why = "mappable_not_enforced", "unique sim movement exists but is not excluded"
                else:
                    cls, why = "only_restriction_on_subnetwork", "only_* relation: other movements would be prohibited"
            elif len(f_end) == 1 and not t_start and t_end:
                cls = "implied_by_one_way_direction"
                why = (f"the to-way edge {rid[t_end[0]]} is one-way towards the via node, so the movement "
                       "does not exist in the directed network; the restriction is already enforced by direction")
            else:
                cls, why = "no_unique_edge_end", f"{len(f_end)} from-edge(s) end and {len(t_start)} to-edge(s) start at the via node"
        row["classification"], row["reason"] = cls, why
        rows.append(row)
    df = pd.DataFrame(rows)
    acc = tr[(tr.record_kind == "edge_rule") & tr.restriction_type.astype(str).str.startswith("access:")]
    acc_e = E[E["road_id"].isin(set(acc["from_edge"]))]
    touch = int((acc_e["source_node"].isin(sim_node_set) | acc_e["target_node"].isin(sim_node_set)).sum())
    summary = {
        "turn_relations": int(len(df)),
        "by_classification": df["classification"].value_counts().to_dict(),
        "by_canonical_mapping_status": df["mapping_status_canonical"].value_counts().to_dict(),
        "relations_acting_on_subnetwork": int(df["classification"].isin(
            ["enforced_on_subnetwork", "implied_by_one_way_direction", "mappable_not_enforced",
             "only_restriction_on_subnetwork", "via_way_on_subnetwork", "no_unique_edge_end"]).sum()),
        "relations_enforced_or_implied": int(df["classification"].isin(
            ["enforced_on_subnetwork", "implied_by_one_way_direction"]).sum()),
        "prohibited_movements_in_routing_graph": len(g.prohibited),
        "access_rules": {"total": int(len(acc)), "by_type": acc["restriction_type"].value_counts().to_dict(),
                         "on_sim_edges": int(acc["from_edge"].isin(set(ctx.road_ids)).sum()),
                         "touching_a_sim_node": touch,
                         "routing_graph_access_restricted_edges": len(g.access_restricted),
                         "sim_edge_access_tags": ctx.edges["access"].fillna("<missing>").astype(str).value_counts().to_dict()},
        "one_way_rules_on_sim_edges": int(((tr.restriction_type == "oneway") & tr.from_edge.isin(set(ctx.road_ids))).sum()),
    }
    return df, summary


# ---- legal candidate paths --------------------------------------------------------------
def build_legal_paths(ctx, g: RoutingGraph, rel: pd.DataFrame, rel_summary: dict) -> dict:
    root = ctx.repo_root
    out_dir = root / "datasets" / "operational" / "v2_1"
    out_dir.mkdir(parents=True, exist_ok=True)
    cp_path = ctx.synthetic_dir / "candidate_paths.parquet"
    cp = pd.read_parquet(cp_path)
    idx = ctx.sim_index
    tff = g.tff_s
    rows, details = [], []
    for (oz, dz), grp in cp.groupby(["origin_zone", "destination_zone"], sort=False):
        grp = grp.sort_values("rank")
        paths = {int(r.path_id): tuple(idx[x] for x in r.road_ids.split(";")) for r in grp.itertuples()}
        legal = {pid: not g.validate(e) for pid, e in paths.items()}
        first = paths[int(grp.iloc[0]["path_id"])]
        o, d = int(g.source[first[0]]), int(g.target[first[-1]])
        best_tff = float(grp["free_flow_time_sec"].min())
        kept = [e for pid, e in paths.items() if legal[pid]]

        def overlap_ok(e: tuple[int, ...], t: float) -> bool:
            # generator rule: a path may share at most 80 % of ITS length with every path
            # accepted before it (shorter free-flow time)
            for k in kept:
                tk = float(tff[list(k)].sum())
                if (g.overlap(e, k) if tk <= t else g.overlap(k, e)) > GEN_MAX_OVERLAP:
                    return False
            return True
        yen = None
        for r in grp.itertuples():
            pid = int(r.path_id)
            base = {"path_id": pid, "origin_zone": oz, "destination_zone": dz, "canonical_rank": int(r.rank),
                    "canonical_road_ids": r.road_ids}
            if legal[pid]:
                rows.append({**base, "road_ids": r.road_ids, "legality_action": "canonical_legal", "canonical_violation": None,
                             "free_flow_time_sec": float(r.free_flow_time_sec), "n_edges": int(r.n_edges), "u_turns": 0})
                continue
            viol = "; ".join(g.validate(paths[pid]))
            if yen is None:
                yen = g.k_shortest(o, d, tff, REPLACEMENT_POOL, max_candidates=REPLACEMENT_POOL)
            repl, tried = None, 0
            for y in yen:
                tried += 1
                e = y.edges
                t = float(tff[list(e)].sum())
                if g.validate(e, o, d) or e in paths.values() or any(e == k for k in kept):
                    continue
                if t > GEN_MAX_DETOUR * best_tff + 1e-6:
                    continue
                if not overlap_ok(e, t):
                    continue
                repl = (e, t)
                break
            if repl is None:
                details.append({"path_id": pid, "od": f"{oz}->{dz}", "action": "removed_no_legal_alternative",
                                "violation": viol, "candidates_examined": tried})
                continue
            e, t = repl
            kept.append(e)
            rows.append({**base, "road_ids": ";".join(g.road_id[x] for x in e), "legality_action": "replaced_by_legal_k_shortest",
                         "canonical_violation": viol, "free_flow_time_sec": round(t, 2), "n_edges": len(e),
                         "u_turns": len(g.u_turns(e))})
            details.append({"path_id": pid, "od": f"{oz}->{dz}", "action": "replaced_by_legal_k_shortest",
                            "violation": viol, "canonical_free_flow_s": float(r.free_flow_time_sec),
                            "replacement_free_flow_s": round(t, 2),
                            "replacement_detour_vs_best": round(t / best_tff, 3),
                            "replacement_max_overlap_generator_rule": round(max(
                                [g.overlap(e, k) if float(tff[list(k)].sum()) <= t else g.overlap(k, e)
                                 for k in kept if k != e] or [0.0]), 3),
                            "overlap_with_canonical_illegal_path": round(g.overlap(e, paths[pid]), 3),
                            "replacement_u_turns": len(g.u_turns(e))})
    df = pd.DataFrame(rows)
    df["rank"] = df.groupby(["origin_zone", "destination_zone"])["free_flow_time_sec"].rank(method="first").astype(int) - 1
    df = df.sort_values(["origin_zone", "destination_zone", "rank"], kind="stable").reset_index(drop=True)
    cols = ["path_id", "origin_zone", "destination_zone", "rank", "free_flow_time_sec", "n_edges", "road_ids",
            "legality_action", "canonical_rank", "canonical_violation", "canonical_road_ids", "u_turns"]
    df = df[cols]
    # verification of the written set
    viol_after = sum(bool(g.validate([idx[x] for x in s.split(";")])) for s in df["road_ids"])
    p_paths = out_dir / "candidate_paths_legal.parquet"
    df.to_parquet(p_paths, index=False)
    p_rel = out_dir / "turn_relation_audit.parquet"
    rel.to_parquet(p_rel, index=False)
    srcs = [cp_path, root / "datasets/derived/intersection_movements.parquet",
            root / "datasets/processed/road_edges.parquet", root / "datasets/processed/road_nodes.parquet",
            root / "datasets/supplementary/turn_restrictions.parquet",
            root / "datasets/raw/supplementary/osm_restrictions.json",
            *[root / "datasets/raw/osm/cache" / f for f in OSMNX_CACHE]]
    manifest = {
        "artifact_set": "operational/v2_1",
        "dataset_version": ctx.version,
        "classification": "operational derivative of the canonical V2.1 dataset (synthetic network data; no new measurements)",
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "generation_command": "cd backend && ../.venv/Scripts/python.exe scripts/routing_audit.py --sections restrictions legal_paths",
        "code_revision": git_head(root),
        "seed": 42,
        "seed_note": "deterministic computation (no random draws); 42 is the seed of the canonical V2.1 inputs",
        "sources": [{"path": str(p.relative_to(root)).replace("\\", "/"), "sha256": sha256(p)} for p in srcs if p.is_file()],
        "files": {
            "candidate_paths_legal.parquet": {
                "sha256": sha256(p_paths), "rows": int(len(df)),
                "description": ("canonical V2.1 candidate paths with every path that uses a prohibited movement replaced by "
                                "the cheapest legal turn-aware k-shortest path (pool of 30, edge-simple Yen on free-flow time) of the "
                                "same OD pair that satisfies the generator rules (free-flow detour <= 1.6 x the best canonical "
                                "path; a path shares at most 80 % of its own length with every shorter path of the OD pair; "
                                "not already in the set), or removed when none exists"),
                "columns": {"legality_action": "canonical_legal | replaced_by_legal_k_shortest | removed rows are absent",
                            "rank": "re-ranked by free-flow time within the OD pair", "canonical_rank": "rank in the canonical file",
                            "canonical_road_ids": "the canonical path (identical for canonical_legal rows)",
                            "canonical_violation": "constraint the canonical path violates", "u_turns": "U-turn movements used"},
                "paths_with_violations_after": int(viol_after),
            },
            "turn_relation_audit.parquet": {"sha256": sha256(p_rel), "rows": int(len(rel)),
                                            "description": "one row per OSM turn-restriction relation with its effect on the subnetwork"},
        },
        "replacements": details,
        "restriction_summary": rel_summary,
        "limitations": [
            "Only OSM-mapped restrictions are known; OSM has no U-turn data for the subnetwork and is not a complete record of Dhaka traffic rules.",
            "The canonical V2.1 traffic history was generated with the canonical path set, including the paths that use the prohibited movement; this file does not change that history.",
            "Replacement paths come from the turn-aware edge graph (edge-simple Yen on free-flow time); the canonical generator used a node-based, turn-unaware Yen search, so the two methods can rank equal-cost paths differently.",
            "The replacement path was not simulated; its use in an experiment requires a new engine run.",
        ],
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str), encoding="utf-8")
    return {"output": str(p_paths.relative_to(root)).replace("\\", "/"), "rows_canonical": int(len(cp)),
            "rows_legal": int(len(df)), "by_action": df["legality_action"].value_counts().to_dict(),
            "removed": [x for x in details if x["action"] == "removed_no_legal_alternative"],
            "replaced": [x for x in details if x["action"] == "replaced_by_legal_k_shortest"],
            "paths_with_violations_after": int(viol_after)}


# ---- emergency hospital selection -------------------------------------------------------
def _d2(svc, g: RoutingGraph, o: int) -> np.ndarray:
    ox, oy = svc._tf.transform(*g.node_coord(o))
    return (svc._hx - ox) ** 2 + (svc._hy - oy) ** 2


def audit_emergency(ctx, g: RoutingGraph, eng: RoutingEngine, limit: int | None) -> dict:
    from app.services.emergency import MAX_CANDIDATE_HOSPITALS, EmergencyServiceImpl

    svc = EmergencyServiceImpl(ctx, g, eng)
    req = ctx.table("datasets/supplementary/emergency_requests.parquet")
    amb = req[req["destination_selection"].str.startswith("fastest")].copy()
    amb["interval"] = [ctx.interval_of(t) for t in amb["request_timestamp"]]
    amb = amb.sort_values("interval", kind="stable")
    if limit:
        amb = amb.iloc[:: max(1, len(amb) // limit)].iloc[:limit]
    recs = []
    for r in amb.itertuples(index=False):
        o = int(r.origin_node)
        ctx_inc = json.loads(r.incident_context) if isinstance(r.incident_context, str) else {}
        extra = frozenset(ctx.sim_index[x] for x in ctx_inc.get("closed_edges", []) if x in ctx.sim_index)
        banned = svc._banned_for(r.vehicle_type)
        res = {}
        for m in ("straight_line_shortlist", "network"):
            t = time.perf_counter()
            ranked = svc._rank(o, int(r.interval), banned, len(svc.hospitals), method=m, extra_closed=extra)
            res[m] = ((time.perf_counter() - t) * 1000, [x for x in ranked if x["reachable"]])
        (t_old, old), (t_new, new) = res["straight_line_shortlist"], res["network"]
        rec = {"request_id": r.request_id, "scenario": r.traffic_scenario, "n_extra_closed": len(extra),
               "lat_old_ms": t_old, "lat_new_ms": t_new,
               "old_h": old[0]["hospital_id"] if old else None, "old_eta": old[0]["eta_s"] if old else None,
               "new_h": new[0]["hospital_id"] if new else None, "new_eta": new[0]["eta_s"] if new else None,
               "new_rank_of_old_choice": None, "dataset_destination": r.destination_facility_id,
               "reachable_hospitals": len(new)}
        if old and new:
            ids = [x["hospital_id"] for x in new]
            rec["new_rank_of_old_choice"] = ids.index(old[0]["hospital_id"]) if old[0]["hospital_id"] in ids else None
            rec["fastest_in_shortlist"] = new[0]["hospital_id"] in {x["hospital_id"] for x in old}
        if new:
            order = [svc.hospitals.iloc[int(k)]["hospital_id"] for k in np.argsort(
                [x for x in _d2(svc, g, o)], kind="stable")]
            rec["fastest_straight_line_rank"] = order.index(new[0]["hospital_id"]) + 1
        if not new:
            rec["unreachable_reason"] = svc.unreachable_reason(o, int(r.interval), banned, extra)
        recs.append(rec)
    df = pd.DataFrame(recs)
    both = df[df.old_h.notna() & df.new_h.notna()]
    miss = both[(both.old_eta - both.new_eta) > 0.05]
    gap = (miss.old_eta - miss.new_eta).to_numpy()
    only_new = df[df.old_h.isna() & df.new_h.notna()]
    none = df[df.new_h.isna()]
    return {
        "requests_evaluated": int(len(df)),
        "selection": "ambulance requests whose destination is the fastest accessible hospital (dataset rule); "
                     "replayed observed state at the request interval plus the request's scenario closures",
        "shortlist_size_old": MAX_CANDIDATE_HOSPITALS, "accessible_hospitals": int(len(svc.hospitals)),
        "old_shortlist_missed_fastest": int(len(miss)),
        "old_shortlist_missed_fastest_share": round(len(miss) / max(len(both), 1), 4),
        "eta_penalty_of_old_choice_s": {"mean": None if len(gap) == 0 else round(float(gap.mean()), 1),
                                        "median": q(gap, 50), "p90": q(gap, 90), "max": q(gap, 100)},
        "old_unreachable_new_reachable": int(len(only_new)),
        "unreachable_both": int(len(none)),
        "unreachable_reasons": none["unreachable_reason"].value_counts().to_dict() if len(none) else {},
        "fastest_hospital_straight_line_rank": {
            "median": q(df["fastest_straight_line_rank"].dropna(), 50),
            "p90": q(df["fastest_straight_line_rank"].dropna(), 90),
            "max": q(df["fastest_straight_line_rank"].dropna(), 100),
            "beyond_shortlist": int((df["fastest_straight_line_rank"] > MAX_CANDIDATE_HOSPITALS).sum())},
        "latency_ms": {"old_p50": q(df.lat_old_ms, 50), "old_p95": q(df.lat_old_ms, 95),
                       "new_p50": q(df.lat_new_ms, 50), "new_p95": q(df.lat_new_ms, 95)},
        "by_scenario_missed": miss["scenario"].value_counts().to_dict(),
        "examples_missed": miss.head(5)[["request_id", "scenario", "old_h", "old_eta", "new_h", "new_eta"]].to_dict("records"),
        "prediction_service_attached": eng.predictor is not None,
        "notes": ["ETA = time-dependent ETA of the engine; with no prediction service attached it uses the current "
                  "observed (replayed) edge times; synthetic data only",
                  "hospital capacity, bed availability and readiness are not known and not modelled"],
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sections", nargs="*", default=list(SECTIONS), choices=SECTIONS)
    ap.add_argument("--emergency-limit", type=int, default=0, help="evaluate only a sample of this size (0 = all)")
    a = ap.parse_args()
    ctx = load_context(Settings(_env_file=None, replay_speed=0, dataset_cache_days=1))
    t0 = time.perf_counter()
    g = RoutingGraph(ctx)
    build_s = time.perf_counter() - t0
    st = TrafficState(ctx, g.length_m, g.tff_s)
    eng = RoutingEngine(ctx, g, st)
    res = json.loads(OUT.read_text(encoding="utf-8")) if OUT.is_file() else {}
    res["graph_build_s"] = round(build_s, 3)
    if "routing" in a.sections:
        res.update(audit_routing(ctx, g, st, eng))
        print("routing done", flush=True)
    rel = summary = None
    if "restrictions" in a.sections or "legal_paths" in a.sections:
        rel, summary = restriction_table(ctx, g)
        res["restrictions"] = {**summary, "relations": rel[["osm_relation_id", "restriction_type", "mapping_status_canonical",
                                                             "classification", "reason"]].to_dict("records")}
        print(json.dumps(summary, indent=1, default=str), flush=True)
    if "legal_paths" in a.sections:
        res["legal_candidate_paths"] = build_legal_paths(ctx, g, rel, summary)
        print(json.dumps(res["legal_candidate_paths"], indent=1, default=str), flush=True)
    if "emergency" in a.sections:
        res["emergency_hospital_selection"] = audit_emergency(ctx, g, eng, a.emergency_limit or None)
        print(json.dumps(res["emergency_hospital_selection"], indent=1, default=str), flush=True)
    res["audit_run_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1, default=str), encoding="utf-8")


if __name__ == "__main__":
    sys.exit(main())
