"""Routing engine audit over all 650 zone OD pairs of ``alternative_paths.parquet``.

Measures, on free-flow weights and on the replayed state at the default replay time:
route success, hard-constraint violations, alternative counts (Yen, overlap <= 0.8,
detour <= 1.6), single-route OD pairs, overlap and detour distributions, U-turn usage,
the 6 known illegal generator paths, and per-request latencies.

Run from ``backend/``: ``../.venv/Scripts/python.exe scripts/routing_audit.py``
Writes ``backend/docs/results/routing_audit.json``.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from app.core.config import Settings
from app.data.context import load_context
from app.routing.graph import RoutingGraph
from app.services.routing import MAX_DETOUR_RATIO, MAX_OVERLAP, RoutingEngine
from app.services.state import TrafficState

OUT = Path(__file__).resolve().parents[1] / "docs" / "results" / "routing_audit.json"


def q(a, p):
    return None if len(a) == 0 else round(float(np.percentile(a, p)), 3)


def main() -> None:
    ctx = load_context(Settings(_env_file=None, replay_speed=0))
    t0 = time.perf_counter()
    g = RoutingGraph(ctx)
    build_s = time.perf_counter() - t0
    st = TrafficState(ctx, g.length_m, g.tff_s)
    eng = RoutingEngine(ctx, g, st)
    i = ctx.clock.current_interval()
    alt = ctx.table("datasets/derived/alternative_paths.parquet")
    ods = alt[["origin_node", "destination_node"]].drop_duplicates().astype("int64").to_numpy()

    res = {"od_pairs": int(len(ods)), "graph_build_s": round(build_s, 3), "coverage": g.coverage()}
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
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "generator_candidate_paths"}, indent=1))
    print("generator paths with violations:", len(bad))


if __name__ == "__main__":
    main()
