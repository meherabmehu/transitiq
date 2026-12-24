"""Routing hardening: legal restrictions (requirement C5), endpoints and continuity, the
assignment ledger (C3/Q3), dynamic rerouting and bounded memory.

Engine-level tests on the real V2.1 repository data (no web application is started, so
the prediction models are not loaded). Tests that need the local-only traffic tables skip
when they are absent."""

from __future__ import annotations

import math
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.data.context import load_context
from app.routing.graph import MAX_SNAP_M, NON_THROUGH_ACCESS, U_TURN_PENALTY_S, RoutingGraph
from app.services import routing as R
from app.services.routing import AssignmentLedger, RoutingEngine, RoutingServiceImpl
from app.services.state import TrafficState

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (REPO / "datasets/dataset_registry.json").is_file(),
                                reason="dataset registry not present")


@pytest.fixture(scope="module")
def ctx():
    return load_context(Settings(_env_file=None, environment="test", project_root=REPO, replay_speed=0.0,
                                 dataset_cache_days=1))


@pytest.fixture(scope="module")
def graph(ctx):
    return RoutingGraph(ctx)


@pytest.fixture(scope="module")
def has_traffic(ctx):
    return ctx.has_table("historical_traffic")


class Live:
    """Mutable live-incident effects injected into a TrafficState."""

    def __init__(self):
        self.effects: dict[str, dict] = {}

    def __call__(self, interval: int) -> dict:
        return dict(self.effects)


@pytest.fixture()
def live_engine(ctx, graph, has_traffic):
    if not has_traffic:
        pytest.skip("local-only traffic tables are not present")
    live = Live()
    st = TrafficState(ctx, graph.length_m, graph.tff_s, live)
    eng = RoutingEngine(ctx, graph, st)
    return eng, live


def _ods(ctx, n=None):
    alt = ctx.table("datasets/derived/alternative_paths.parquet")
    ods = alt[["origin_node", "destination_node"]].drop_duplicates().astype("int64").to_numpy()
    return [(int(o), int(d)) for o, d in (ods if n is None else ods[:n])]


# ---- restrictions ----------------------------------------------------------------------
def test_one_way_roads_are_never_driven_against_their_direction(ctx, graph):
    ow = ctx.edges["oneway"].fillna(False).to_numpy(bool)
    pairs = {(int(graph.source[i]), int(graph.target[i])) for i in range(graph.n)}
    checked = 0
    for e in np.flatnonzero(ow):
        u, v = int(graph.source[e]), int(graph.target[e])
        if (v, u) in pairs:
            continue                     # a separate carriageway exists in the other direction
        r = graph.shortest(v, u, graph.tff_s)
        assert r is not None
        assert e not in r.edges
        assert graph.validate(r.edges, v, u) == []
        for a, b in zip(r.edges[:-1], r.edges[1:]):
            assert graph.target[a] == graph.source[b]
        checked += 1
    assert checked > 50
    e = int(np.flatnonzero(ow)[0])
    # driving the edge "backwards" is a discontinuity for validate()
    back = [x for x in graph.in_edges[int(graph.target[e])] if x != e]
    if back:
        assert any("discontinuity" in p for p in graph.validate([e, back[0]]))


def test_prohibited_turn_is_never_used_even_when_it_is_by_far_the_cheapest(graph):
    assert len(graph.prohibited) == 1
    (a, b), = graph.prohibited
    o, d = int(graph.source[a]), int(graph.target[b])
    w = graph.tff_s * 100.0
    w[[a, b]] = 0.001                    # everything else 100x more expensive
    r = graph.shortest(o, d, w)
    assert r is not None
    assert (a, b) not in set(zip(r.edges[:-1], r.edges[1:]))
    for x in graph.k_shortest(o, d, w, 6, max_candidates=8):
        assert (a, b) not in set(zip(x.edges[:-1], x.edges[1:]))
        assert graph.validate(x.edges, o, d) == []
    assert any("prohibited turn" in p for p in graph.validate([a, b]))
    assert graph.one_to_many(o, w)[d].cost == pytest.approx(r.cost)


def test_access_restricted_set_matches_an_independent_dataset_check(ctx, graph):
    """0 access-restricted edges is correct for V2.1: verified from both sources."""
    tr = pd.read_parquet(REPO / "datasets/supplementary/turn_restrictions.parquet")
    acc = tr[(tr.record_kind == "edge_rule") & tr.restriction_type.astype(str).str.startswith("access:")]
    assert len(acc) == 80
    sim = set(ctx.road_ids)
    assert not set(acc["from_edge"]) & sim
    e = pd.read_parquet(REPO / "datasets/processed/road_edges.parquet",
                        columns=["road_id", "source_node", "target_node", "access", "in_sim_subnetwork"])
    sim_nodes = set(e.loc[e.in_sim_subnetwork, "source_node"]) | set(e.loc[e.in_sim_subnetwork, "target_node"])
    ae = e[e.road_id.isin(set(acc["from_edge"]))]
    assert not (ae.source_node.isin(sim_nodes) | ae.target_node.isin(sim_nodes)).any()
    tags = set(e.loc[e.in_sim_subnetwork, "access"].dropna().astype(str).str.lower())
    assert not tags & NON_THROUGH_ACCESS
    assert graph.access_restricted == set()
    assert graph.coverage()["access_audit"]["osm_access_rules"] == 80


def test_access_restricted_road_only_as_first_or_last_edge(ctx):
    g = RoutingGraph(ctx)                # private copy: the set is modified
    o, d = _ods(ctx, 40)[17]
    r = g.shortest(o, d, g.tff_s)
    assert r is not None and len(r.edges) >= 3
    mid = r.edges[len(r.edges) // 2]
    g.access_restricted = {mid}
    r2 = g.shortest(o, d, g.tff_s)
    assert r2 is None or mid not in r2.edges[1:-1]
    assert any("access-restricted" in p for p in g.validate(r.edges, o, d))
    # as the last edge (destination on that road) and as the first edge it is allowed
    to_mid = g.shortest(int(g.source[r.edges[0]]), int(g.target[mid]), g.tff_s)
    assert to_mid is not None and mid not in to_mid.edges[1:-1]
    from_mid = g.shortest(int(g.source[mid]), d, g.tff_s, start_edges=[mid])
    assert from_mid is not None and from_mid.edges[0] == mid
    tree = g.one_to_many(o, g.tff_s)
    for node, route in tree.items():
        assert mid not in route.edges[1:-1]


def test_one_to_many_equals_one_search_per_destination(graph):
    rng = random.Random(7)
    nodes = graph.node_ids.tolist()
    w = graph.tff_s * np.random.default_rng(3).uniform(0.8, 3.0, graph.n)
    for o in rng.sample(nodes, 6):
        tree = graph.one_to_many(o, w)
        for d in rng.sample(nodes, 60):
            if d == o:
                continue
            r = graph.shortest(o, d, w)
            assert (r is None) == (d not in tree)
            if r is not None:
                assert tree[d].cost == pytest.approx(r.cost, abs=1e-6)
                assert graph.validate(tree[d].edges, o, d) == []


# ---- endpoints, coordinates, connectivity -----------------------------------------------
def test_invalid_and_out_of_area_coordinates_are_rejected(graph):
    for lat, lon in ((float("nan"), 90.39), (23.77, float("inf")), (91.0, 90.39), (23.77, 200.0)):
        with pytest.raises(AppError) as e:
            graph.snap(lat, lon)
        assert e.value.status_code == 422
    with pytest.raises(AppError) as e:
        graph.snap(23.90, 90.50)              # outside the study box
    assert e.value.code == "OUT_OF_COVERAGE"
    with pytest.raises(AppError) as e:
        graph.snap(23.701, 90.331)            # inside the box, far from every simulated node
    assert e.value.code == "OUT_OF_COVERAGE" and e.value.details["distance_m"] > MAX_SNAP_M


def test_snapping_returns_the_nearest_node_and_routes_start_and_end_there(ctx, graph, live_engine):
    eng, _ = live_engine
    i = ctx.clock.current_interval()
    rng = random.Random(11)
    nodes = graph.node_ids.tolist()
    for _ in range(40):
        o, d = rng.sample(nodes, 2)
        lon_o, lat_o = graph.node_coord(o)
        lon_d, lat_d = graph.node_coord(d)
        so, dist = graph.snap(lat_o, lon_o, "origin")
        assert dist < 1.0 and (so == o or graph.node_coord(so) == graph.node_coord(o))
        for s in ("A", "B", "D", "F"):
            res = eng.plan(o, d, i, s, 2)
            assert res["routes"], (o, d, s)
            for route in res["routes"]:
                e = route["edges"]
                assert int(graph.source[e[0]]) == o and int(graph.target[e[-1]]) == d
                assert all(graph.target[a] == graph.source[b] for a, b in zip(e[:-1], e[1:]))
                assert graph.validate(e, o, d, frozenset(np.flatnonzero(eng.state.snapshot(i).closed))) == []


def test_same_snapped_node_is_rejected(graph, live_engine):
    eng, _ = live_engine
    lon, lat = graph.node_coord(int(graph.node_ids[10]))
    p = type("P", (), {"lat": lat, "lon": lon})()
    with pytest.raises(AppError) as e:
        eng.resolve(p, p)
    assert e.value.code == "VALIDATION_ERROR"


def test_closed_origin_and_destination_edges(ctx, graph, live_engine):
    eng, live = live_engine
    i = ctx.clock.current_interval()
    o, d = _ods(ctx, 60)[33]
    assert eng.plan(o, d, i, "B", 2)["routes"]
    live.effects = {graph.road_id[e]: {"closed": True, "capacity_multiplier": 0.0} for e in graph.out_edges[o]}
    res = eng.plan(o, d, i, "B", 2)
    assert res["routes"] == [] and res["reason"].startswith("no legal route")
    live.effects = {graph.road_id[e]: {"closed": True, "capacity_multiplier": 0.0} for e in graph.in_edges[d]}
    res = eng.plan(o, d, i, "E", 2)
    assert res["routes"] == [] and res["reason"]
    # one closed approach of the destination: the route uses another one
    if len(graph.in_edges[d]) > 1:
        live.effects = {}
        first = eng.plan(o, d, i, "B", 1)["routes"][0]["edges"]
        live.effects = {graph.road_id[first[-1]]: {"closed": True, "capacity_multiplier": 0.0}}
        res = eng.plan(o, d, i, "B", 2)
        assert res["routes"] and all(first[-1] not in r["edges"] for r in res["routes"])
    live.effects = {}


def test_disconnected_od_returns_no_route_and_no_invented_alternative(ctx, graph):
    o, d = _ods(ctx, 10)[3]
    cut = frozenset(graph.in_edges[d])
    assert graph.shortest(o, d, graph.tff_s, banned_edges=cut) is None
    assert graph.k_shortest(o, d, graph.tff_s, 4, banned_edges=cut) == []
    assert d not in graph.one_to_many(o, graph.tff_s, banned_edges=cut)


def test_single_route_od_pairs_get_no_artificial_alternative(ctx, graph, live_engine):
    eng, _ = live_engine
    i = ctx.clock.current_interval()
    closed = frozenset(int(x) for x in np.flatnonzero(eng.state.snapshot(i).closed))
    single = None
    for o, d in _ods(ctx, 200):
        c = eng.candidates(o, d, i, 4, closed)
        if len(c) == 1:
            single = (o, d)
            break
    assert single is not None
    res = eng.plan(*single, i, "B", 3)
    keys = [r["edges"] for r in res["routes"]]
    assert len(keys) == len(set(keys)) >= 1
    for k in keys:
        assert graph.validate(k, *single) == []


def test_u_turns_are_flagged_and_penalised(graph):
    ut = [(a, b) for a in range(graph.n) for b, u in graph.successors[a] if u]
    assert len(ut) == 101
    a, b = ut[0]
    assert graph.u_turns([a, b]) == [int(graph.target[a])]
    assert graph.cost((a, b), graph.tff_s) == pytest.approx(graph.tff_s[a] + graph.tff_s[b] + U_TURN_PENALTY_S)
    assert graph.validate([a, b]) == []        # legal (no OSM U-turn data), but flagged


def test_alternatives_are_distinct_bounded_and_diverse(ctx, graph, live_engine):
    eng, _ = live_engine
    i = ctx.clock.current_interval()
    closed = frozenset(int(x) for x in np.flatnonzero(eng.state.snapshot(i).closed))
    w, _ = eng.weights("B", i)
    for o, d in _ods(ctx, 60)[::3]:
        c = eng.candidates(o, d, i, 4, closed)
        assert len(c) == len(set(c)) >= 1
        best = graph.cost(c[0], w)
        for k, x in enumerate(c):
            assert graph.validate(x, o, d, closed) == []
            assert graph.cost(x, w) <= R.MAX_DETOUR_RATIO * best + 1e-6
            for y in c[:k]:
                assert graph.overlap(x, y) <= R.MAX_OVERLAP + 1e-9


def test_candidate_cache_is_lru_bounded(ctx, graph, live_engine, monkeypatch):
    eng, _ = live_engine
    monkeypatch.setattr(R, "CAND_CACHE_MAX", 5)
    i = ctx.clock.current_interval()
    ods = _ods(ctx, 8)
    for o, d in ods:
        eng.candidates(o, d, i, 2, frozenset())
    assert len(eng._cand_cache) == 5
    assert [k[:2] for k in eng._cand_cache] == ods[3:]
    eng.candidates(*ods[3], i, 2, frozenset())        # a hit moves to the end (LRU)
    assert list(eng._cand_cache)[-1][:2] == ods[3]
    eng.candidates(*ods[0], i, 2, frozenset())        # evicts the least recently used (ods[4])
    assert [k[:2] for k in eng._cand_cache] == [ods[5], ods[6], ods[7], ods[3], ods[0]]


# ---- assignment ledger -----------------------------------------------------------------
class Clock:
    def __init__(self, t=1_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


RATE = 3600.0 / R.LEDGER_WINDOW_S


def test_recommended_counts_by_adoption_probability_accepted_fully(graph):
    clk = Clock()
    L = AssignmentLedger(graph.n, clock=clk)
    assert L.adoption_probability == R.DEFAULT_ADOPTION_PROBABILITY == 0.5
    a = L.add("k1", "E", (1, 2, 3), 10.0, 900)
    np.testing.assert_allclose(L.load_vph()[[1, 2, 3]], 10 * RATE * 0.5)
    L.set_status(a.assignment_id, "accepted")
    np.testing.assert_allclose(L.load_vph()[[1, 2, 3]], 10 * RATE * 1.0)
    st = L.stats()
    assert st["accepted_vehicles"] == 10 and st["effective_vehicles"] == 10
    L.set_status(a.assignment_id, "released")
    assert L.load_vph().sum() == 0.0
    assert L.set_status(a.assignment_id, "released").status == "released"      # idempotent release
    with pytest.raises(AppError) as e:
        L.set_status(a.assignment_id, "accepted")
    assert e.value.status_code == 409
    L0 = AssignmentLedger(graph.n, adoption_probability=0.0, clock=clk)
    L0.add("k", "D", (5,), 3.0, 900)
    assert L0.load_vph().sum() == 0.0
    with pytest.raises(ValueError):
        AssignmentLedger(graph.n, adoption_probability=1.5)


def test_expired_assignments_drop_immediately(graph):
    clk = Clock()
    L = AssignmentLedger(graph.n, clock=clk)
    a = L.add("k", "E", (7, 8), 2.0, 120)
    assert L.load_vph()[7] > 0
    clk.t += 119.9
    assert L.load_vph()[7] > 0
    clk.t += 0.2
    assert L.load_vph().sum() == 0.0
    assert L.get(a.assignment_id).status == "expired"
    with pytest.raises(AppError) as e:
        L.set_status(a.assignment_id, "accepted")
    assert e.value.status_code == 409
    assert L.find("k") is None


def test_passed_edges_stop_carrying_anticipated_load(graph):
    clk = Clock()
    L = AssignmentLedger(graph.n, clock=clk)
    L.add("k", "E", (1, 2, 3), 4.0, 3600, exit_offsets_s=(60.0, 600.0, 1200.0))
    assert (L.load_vph()[[1, 2, 3]] > 0).all()
    clk.t += 60 + R.LEDGER_PASSED_SLACK_S + 1     # edge 1 left more than the slack ago
    load = L.load_vph()
    assert load[1] == 0 and load[2] > 0 and load[3] > 0
    clk.t += 1200
    assert L.load_vph()[3] == 0


def test_repeated_requests_are_idempotent_and_do_not_accumulate_load(graph):
    clk = Clock()
    L = AssignmentLedger(graph.n, clock=clk)
    ids = [L.add("same", "F", (4, 5), 1.0, 900).assignment_id for _ in range(10)]
    assert len(set(ids)) == 10
    np.testing.assert_allclose(L.load_vph()[[4, 5]], 1.0 * RATE * 0.5)
    st = L.stats()
    assert st["live"] == 1 and st["counters"]["superseded"] == 9
    assert L.get(ids[0]).release_reason == "superseded"
    with pytest.raises(AppError):
        L.set_status(ids[0], "accepted")
    with pytest.raises(AppError) as e:
        L.set_status("nope", "accepted")
    assert e.value.status_code == 404
    with pytest.raises(AppError) as e:
        L.set_status(ids[-1], "expired")
    assert e.value.status_code == 422
    with pytest.raises(AppError):
        L.add("bad", "F", (1,), float("nan"), 900)


def test_ledger_under_200_concurrent_threads(graph):
    L = AssignmentLedger(graph.n)
    rng = np.random.default_rng(5)
    routes = [tuple(int(x) for x in rng.choice(graph.n, 6, replace=False)) for _ in range(200)]
    barrier = threading.Barrier(200)
    out: dict[int, str] = {}

    def work(k):
        barrier.wait()
        a = L.add(f"key-{k % 50}", "E", routes[k], 1.0, 900)
        if k % 3 == 0:
            try:
                L.set_status(a.assignment_id, "accepted")
            except AppError:
                pass                      # already superseded by a concurrent request: correct 409
        if k % 7 == 0:
            L.set_status(a.assignment_id, "released")
        out[k] = a.assignment_id
        return L.load_vph().min()

    with ThreadPoolExecutor(max_workers=200) as ex:
        mins = list(ex.map(work, range(200)))
    assert min(mins) >= 0
    st = L.stats()
    assert st["counters"]["added"] == 200
    assert st["live"] <= 50
    live = [a for a in L._items.values() if a.status in ("recommended", "accepted")]
    assert len({a.request_key for a in live}) == len(live) == st["live"]
    expect = np.zeros(graph.n)
    for a in live:
        np.add.at(expect, list(a.edges), a.vehicles * RATE * L.weight_of(a))
    np.testing.assert_allclose(L.load_vph(), expect)
    assert st["counters"]["superseded"] + st["counters"]["released"] + st["live"] == 200 - st["counters"]["expired"]


def test_ledger_memory_is_bounded(graph):
    clk = Clock()
    L = AssignmentLedger(graph.n, max_items=1000, history_s=600, clock=clk)
    for k in range(5000):
        L.add(f"k{k}", "E", (k % graph.n,), 1.0, 900)
        assert len(L._items) <= 1000
    st = L.stats()
    assert st["stored"] <= 1000 and st["counters"]["evicted"] >= 4000
    # history purge: released entries disappear after history_s
    L2 = AssignmentLedger(graph.n, history_s=600, clock=clk)
    for k in range(300):
        a = L2.add(f"r{k}", "E", (1,), 1.0, 900)
        L2.set_status(a.assignment_id, "released")
    assert L2.stats()["stored"] == 300
    clk.t += 601 + R.LEDGER_PURGE_EVERY_S
    assert L2.stats()["stored"] == 0 and L2.stats()["counters"]["purged"] == 300


def test_coordinated_plan_records_unconfirmed_load_at_adoption_weight(ctx, live_engine):
    eng, _ = live_engine
    i = ctx.clock.current_interval()
    o, d = _ods(ctx, 30)[12]
    before = eng.ledger.load_vph()
    res = eng.plan(o, d, i, "E", 2, record=True, request_key="coord-1", vehicles=20)
    a = res["assignment"]
    assert a.status == "recommended" and a.exit_offsets_s is not None
    added = eng.ledger.load_vph() - before
    e0 = a.edges[-1]                     # the last edge is still ahead of the vehicle
    assert added[e0] == pytest.approx(20 * RATE * 0.5)
    eng.ledger.set_status(a.assignment_id, "accepted")
    assert (eng.ledger.load_vph() - before)[e0] == pytest.approx(20 * RATE)
    eng.plan(o, d, i, "B", 2, record=True, request_key="indep")       # B records nothing
    assert eng.ledger.find("indep") is None
    rep = eng.ledger.report()
    assert rep["adoption_probability"] == 0.5 and rep["load_weights"]["accepted"] == 1.0


# ---- rerouting -------------------------------------------------------------------------
def _route(eng, ctx, k=20):
    i = ctx.clock.current_interval()
    for o, d in _ods(ctx, 120)[k:]:
        res = eng.plan(o, d, i, "B", 3)
        if res["routes"] and len(res["routes"][0]["edges"]) >= 6:
            return [eng.graph.road_id[e] for e in res["routes"][0]["edges"]], res
    raise AssertionError("no suitable route")


def test_reroute_keeps_the_current_edge_and_switches_away_from_a_closure(ctx, live_engine):
    eng, live = live_engine
    svc = RoutingServiceImpl(eng)
    rids, _ = _route(eng, ctx)
    assert svc.reroute(rids, 0, "rr-a")["decision"] == "keep"
    pos = 2
    blocked = rids[pos + 2]
    live.effects = {blocked: {"closed": True, "capacity_multiplier": 0.0}}
    out = svc.reroute(rids, pos, "rr-a")
    assert out["decision"] in ("switch", "no_route")
    if out["decision"] == "switch":
        assert out["new_road_ids"][0] == rids[pos]                  # cannot leave the current edge
        assert blocked not in out["new_road_ids"]
        edges = [ctx.sim_index[r] for r in out["new_road_ids"]]
        assert eng.graph.validate(edges, None, int(eng.graph.target[ctx.sim_index[rids[-1]]])) == []
    # the vehicle is ON a closed edge: it is not "blocked" by it and still gets a plan
    live.effects = {rids[pos]: {"closed": True, "capacity_multiplier": 0.0}}
    out = svc.reroute(rids, pos, "rr-b")
    assert out["decision"] == "keep" and out["current_edge"] == rids[pos]
    live.effects = {}
    with pytest.raises(AppError):
        svc.reroute(rids[:2] + rids[3:], 0, "rr-c")                   # discontinuous route
    with pytest.raises(AppError):
        svc.reroute(rids, len(rids), "rr-c")
    assert svc.reroute(rids, len(rids) - 1, "rr-c")["decision"] == "keep"


def test_reroute_cooldown_and_no_flip_flop(ctx, live_engine):
    eng, live = live_engine
    svc = RoutingServiceImpl(eng)
    rids, _ = _route(eng, ctx, 40)
    slow = {r: {"closed": False, "capacity_multiplier": 0.2} for r in rids[2:-1]}   # 5x slower
    live.effects = slow
    t0 = 5_000_000.0
    first = svc.reroute(rids, 0, "cool", now=t0)
    if first["decision"] != "switch":
        live.effects = {}
        pytest.skip("no faster alternative for this OD under the slowdown")
    assert first["gain_s"] >= max(R.REROUTE_MIN_GAIN * first["current_eta_s"], R.REROUTE_MIN_GAIN_S) - 0.1
    new = first["new_road_ids"]
    # immediately afterwards: same session, original route still slow, but cooldown holds
    again = svc.reroute(rids, 0, "cool", now=t0 + 10)
    assert again["decision"] == "keep" and again["reason"].startswith("cooldown")
    # the new route under unchanged conditions: no switch back (hysteresis)
    stay = svc.reroute(new, 0, "cool", now=t0 + R.REROUTE_COOLDOWN_S + 1)
    assert stay["decision"] == "keep"
    # after the cooldown the original slow route would switch again
    later = svc.reroute(rids, 0, "cool", now=t0 + R.REROUTE_COOLDOWN_S + 1)
    assert later["decision"] == "switch"
    live.effects = {}


def test_reroute_memory_is_bounded(ctx, live_engine, monkeypatch):
    eng, _ = live_engine
    monkeypatch.setattr(R, "REROUTE_MEMORY_MAX", 100)
    for k in range(1000):
        eng._remember_switch(f"s{k}", 1000.0 + k * 0.001)
    assert len(eng._reroute_last) == 100
    assert eng.last_switch("s999", 1001.0) is not None
    assert eng.last_switch("s999", 1000.0 + R.REROUTE_COOLDOWN_S + 10) is None    # older than the cooldown
    assert len(eng._reroute_last) == 0


def test_eta_progresses_through_future_intervals(ctx, graph, live_engine):
    """Edges entered later use the forecast for the time they are entered (+5/+15/+30)."""
    eng, _ = live_engine
    i = ctx.clock.current_interval()
    speeds = {5: 30.0, 15: 20.0, 30: 10.0}

    def predictor(interval, horizon):
        v = np.full(graph.n, speeds[horizon])
        return v, v * 1.2, v * 0.8, f"stub{horizon}"

    eng.predictor = predictor
    try:
        o, d = _ods(ctx, 400)[-1]
        r = graph.shortest(o, d, graph.tff_s)
        base = eng.state.snapshot(i).tt_route
        info = eng.eta(r.edges, i)
        t = 0.0
        for e in r.edges:
            if t < 150:
                p = base[e]
            else:
                h = 5 if t < 600 else (15 if t < 1350 else 30)
                p = max(graph.length_m[e] / speeds[h] * 3.6, graph.tff_s[e])
            t += p
        assert info["eta_s"] == pytest.approx(t, rel=1e-9)
        assert info["edge_exit_s"][-1] == pytest.approx(info["eta_s"])
        assert any(s.startswith("+5min") for s in info["sources"])
        assert info["eta_low_s"] <= info["eta_s"] <= info["eta_high_s"]
    finally:
        eng.predictor = None
