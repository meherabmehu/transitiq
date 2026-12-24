"""Emergency hospital selection (F09): exact one-to-many network search over all
network-accessible hospitals, vehicle access profile, closures, unreachable cases and the
bounded result store. Engine-level tests on the real V2.1 repository data."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.data.context import load_context
from app.domains.operations import EmergencyRequestCreate
from app.routing.graph import RoutingGraph
from app.services import emergency as EM
from app.services.emergency import ACCESS_CLASSES, EmergencyServiceImpl
from app.services.routing import RoutingEngine
from app.services.state import TrafficState

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (REPO / "datasets/dataset_registry.json").is_file(),
                                reason="dataset registry not present")


class Live:
    def __init__(self):
        self.effects: dict[str, dict] = {}

    def __call__(self, interval: int) -> dict:
        return dict(self.effects)


@pytest.fixture(scope="module")
def ctx():
    c = load_context(Settings(_env_file=None, environment="test", project_root=REPO, replay_speed=0.0,
                              dataset_cache_days=1))
    if not c.has_table("historical_traffic"):
        pytest.skip("local-only traffic tables are not present")
    return c


@pytest.fixture(scope="module")
def graph(ctx):
    return RoutingGraph(ctx)


@pytest.fixture()
def svc(ctx, graph):
    live = Live()
    st = TrafficState(ctx, graph.length_m, graph.tff_s, live)
    s = EmergencyServiceImpl(ctx, graph, RoutingEngine(ctx, graph, st))
    s.live = live
    return s


def _origins(graph, n, seed=3):
    return random.Random(seed).sample(graph.node_ids.tolist(), n)


def _request(graph, node, **kw):
    lon, lat = graph.node_coord(node)
    return EmergencyRequestCreate(origin={"lat": lat, "lon": lon}, **kw)


def test_network_selection_equals_brute_force_over_all_hospitals(ctx, graph, svc):
    i = ctx.clock.current_interval()
    snap = svc.engine.state.snapshot(i)
    closed = frozenset(int(x) for x in np.flatnonzero(snap.closed))
    for o in _origins(graph, 15):
        ranked = svc._rank(o, i, frozenset(), len(svc.hospitals))
        best = [r for r in ranked if r["reachable"]]
        brute = []
        for k in range(len(svc.hospitals)):
            node = int(svc.hospitals.iloc[k]["access_sim_node"])
            if node == o:
                brute.append(0.0)
                continue
            r = graph.shortest(o, node, snap.tt_route, banned_edges=closed)
            if r is not None:
                brute.append(svc.engine.eta(r.edges, i)["eta_s"])
        assert len(best) == len(brute)
        assert best[0]["eta_s"] == pytest.approx(min(brute), abs=0.06)
        etas = [r["eta_s"] for r in best]
        assert etas == sorted(etas)


def test_network_selection_is_never_worse_than_the_straight_line_shortlist(ctx, graph, svc):
    i = ctx.clock.current_interval()
    for o in _origins(graph, 25, seed=9):
        new = [r for r in svc._rank(o, i, frozenset(), 1)]
        old = [r for r in svc._rank(o, i, frozenset(), 1, method="straight_line_shortlist")]
        if old and old[0]["reachable"]:
            assert new[0]["reachable"] and new[0]["eta_s"] <= old[0]["eta_s"] + 1e-6
    with pytest.raises(ValueError):
        svc._rank(_origins(graph, 1)[0], i, frozenset(), 1, method="nearest")


def test_fire_service_profile_and_closures_are_respected(ctx, graph, svc, monkeypatch):
    i = ctx.clock.current_interval()
    # every V2.1 subnetwork edge is trunk / primary / secondary (or a link): the fire_service
    # profile bans no edge of this network
    assert svc._banned_for("fire_service") == frozenset()
    assert set(graph.highway_class) <= ACCESS_CLASSES["fire_service"]
    # the mechanism itself: a stricter profile (no secondary roads) is enforced
    allowed = {"trunk", "primary", "trunk_link", "primary_link"}
    monkeypatch.setitem(ACCESS_CLASSES, "fire_service", allowed)
    banned = svc._banned_for("fire_service")
    assert banned and all(graph.highway_class[e] not in allowed for e in banned)
    served = 0
    for o in _origins(graph, 30, seed=4):
        resp = svc.submit(_request(graph, o, vehicle_class="fire_service", strategies=["E2"]), "test")
        r = resp.results[0]
        if r["status"] != "served" or not r.get("road_ids"):
            continue
        served += 1
        edges = [ctx.sim_index[x] for x in r["road_ids"]]
        assert all(graph.highway_class[e] in allowed for e in edges)
    assert served > 0
    # closing the access approach of the selected hospital changes the selection
    o = _origins(graph, 1, seed=21)[0]
    first = svc._rank(o, i, frozenset(), 1)[0]
    assert first["reachable"]
    node = first["access_node"]
    if node != o:
        svc.live.effects = {graph.road_id[e]: {"closed": True, "capacity_multiplier": 0.0}
                            for e in graph.in_edges[node]}
        second = svc._rank(o, i, frozenset(), 3)
        assert all(r["access_node"] != node for r in second if r["reachable"])
        resp = svc.submit(_request(graph, o, strategies=["E1", "E2"]), "test")
        for r in resp.results:
            if r["status"] == "served" and r.get("road_ids"):
                assert not set(r["road_ids"]) & set(svc.live.effects)
        svc.live.effects = {}


def test_unreachable_is_reported_with_a_reason_and_no_route(ctx, graph, svc):
    o = _origins(graph, 1, seed=5)[0]
    svc.live.effects = {graph.road_id[e]: {"closed": True, "capacity_multiplier": 0.0} for e in graph.out_edges[o]}
    resp = svc.submit(_request(graph, o, strategies=["E1", "E2", "E3"]), "test")
    assert resp.hospital_id is None
    for r in resp.results:
        assert r["status"] == "unreachable" and "closed" in r["reason"]
        assert "road_ids" not in r and "eta_s" not in r
    svc.live.effects = {}
    i = svc.ctx.clock.current_interval()
    assert "closed" in svc.unreachable_reason(o, i, frozenset(), frozenset(graph.out_edges[o]))


def test_responses_never_claim_hospital_capacity_or_readiness(graph, svc):
    resp = svc.submit(_request(graph, _origins(graph, 1, seed=8)[0], strategies=["E2"]), "test")
    keys = set()
    for r in resp.results:
        keys |= set(r) | set(r.get("context", {}))
    assert not [k for k in keys if any(w in k for w in ("bed", "capacity", "ready", "readiness"))]
    assert "not known" in resp.results[0]["context"]["hospital_note"]
    fac = svc.facilities(*reversed(graph.node_coord(int(graph.node_ids[0]))), limit=5)
    assert len(fac["facilities"]) <= 5 and "capacity and readiness unknown" in fac["note"]


def test_requested_unknown_or_inaccessible_hospital_is_rejected(graph, svc):
    o = _origins(graph, 1)[0]
    with pytest.raises(AppError) as e:
        svc.submit(_request(graph, o, hospital_id="H999999"), "test")
    assert e.value.status_code == 422
    inacc = svc.all_hospitals[~svc.all_hospitals["network_accessible"]]["hospital_id"].iloc[0]
    with pytest.raises(AppError) as e:
        svc.submit(_request(graph, o, hospital_id=inacc), "test")
    assert e.value.code == "OUT_OF_COVERAGE"
    with pytest.raises(AppError):
        svc.submit(_request(graph, o, vehicle_class="tank"), "test")


def test_result_store_is_bounded_by_count_and_age(graph, svc):
    t = [100.0]
    svc._clock = lambda: t[0]
    svc.retention_max, svc.retention_s = 10, 60.0
    ids = []
    o = _origins(graph, 1, seed=12)[0]
    for _ in range(25):
        ids.append(svc.submit(_request(graph, o, strategies=["E1"]), "test").request_id)
    assert svc.store_stats()["stored_results"] == 10
    with pytest.raises(AppError) as e:
        svc.get(ids[0])
    assert e.value.status_code == 404
    assert svc.get(ids[-1]).request_id == ids[-1]
    t[0] += 61
    assert svc.store_stats()["stored_results"] == 0
    with pytest.raises(AppError):
        svc.get(ids[-1])
    assert EM.RESULT_RETENTION_MAX == 5000 and EM.RESULT_RETENTION_S == 24 * 3600.0
