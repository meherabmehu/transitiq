"""Phase 2B core: dataset context, turn-aware routing graph, routing strategies, ledger,
traffic replay, demand analytics and emergency routing against the real repository data.

Tests that need the local-only traffic tables skip when they are absent (rebuild with
``python scripts/prepare_data.py --version v2.1 --seed 42``)."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.data.context import SIMULATOR_ONLY_COLUMNS, DatasetUnavailableError, load_context
from app.main import create_app
from app.routing.graph import RoutingGraph
from tests.helpers import token_configs

REPO = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(not (REPO / "datasets/dataset_registry.json").is_file(),
                                reason="dataset registry not present")


def _settings(tmp: Path, **kw) -> Settings:
    return Settings(_env_file=None, environment="test", database_url=f"sqlite:///{(tmp / 'p2b.db').as_posix()}",
                    db_auto_migrate=True, log_level="ERROR", project_root=REPO, auth_tokens=token_configs(),
                    replay_speed=0.0, **kw)


@pytest.fixture(scope="module")
def ctx():
    return load_context(_settings(Path(".")))


@pytest.fixture(scope="module")
def graph(ctx):
    return RoutingGraph(ctx)


@pytest.fixture(scope="module")
def has_traffic(ctx):
    return ctx.has_table("historical_traffic")


@pytest.fixture(scope="module")
def client(tmp_path_factory, has_traffic):
    if not has_traffic:
        pytest.skip("local-only traffic tables are not present")
    app = create_app(_settings(tmp_path_factory.mktemp("p2b")))
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module")
def zone_points(client):
    z = client.get("/api/v1/network/zones").json()["features"]
    return {f["id"]: {"lat": f["geometry"]["coordinates"][1], "lon": f["geometry"]["coordinates"][0]} for f in z}


# ---- dataset context -------------------------------------------------------------------
def test_context_resolves_registry_version(ctx):
    assert ctx.version == ctx.registry["recommended_application_dataset"] == "v2.1"
    assert ctx.n_edges == 517 and len(set(ctx.road_ids)) == 517
    assert ctx.interval_of("2026-09-01T00:00:00+06:00") == 0
    assert ctx.timestamp_of(8639).isoformat() == "2026-09-30T23:55:00+06:00"


def test_context_rejects_naive_and_out_of_range_timestamps(ctx):
    from app.core.errors import AppError

    with pytest.raises(AppError):
        ctx.interval_of("2026-09-10T08:00:00")
    with pytest.raises(AppError):
        ctx.interval_of("2026-10-02T08:00:00+06:00")


def test_missing_traffic_table_raises_dataset_unavailable(tmp_path):
    reg = tmp_path / "datasets"
    reg.mkdir()
    (reg / "dataset_registry.json").write_text((REPO / "datasets/dataset_registry.json").read_text("utf-8"), "utf-8")
    c = load_context(_settings(tmp_path), repo_root=tmp_path)
    assert not c.has_table("historical_traffic")
    with pytest.raises(DatasetUnavailableError) as e:
        c.read_interval("historical_traffic", 0, ["avg_speed_kph"])
    assert e.value.status_code == 503 and e.value.code == "DATASET_UNAVAILABLE"


def test_interval_rows_follow_sim_order(ctx, has_traffic):
    if not has_traffic:
        pytest.skip("local-only traffic tables are not present")
    df = ctx.read_interval("historical_traffic", 7000, ["avg_speed_kph"])
    assert df["road_id"].tolist() == ctx.road_ids
    assert (df["timestamp"] == ctx.timestamp_of(7000)).all()


def test_manifest_verification_passes(ctx):
    from app.data.validation import verify

    rep = verify(ctx, checksums=True, full=False)
    sha = next(c for c in rep["checks"] if c["check"] == "manifest_sha256")
    assert sha["status"] == "pass" and sha["verified"] >= 40 and not sha["mismatched"]


# ---- routing graph ---------------------------------------------------------------------
def test_graph_size_and_restriction_coverage(graph):
    cov = graph.coverage()
    assert cov["edges"] == 517 and cov["nodes"] == 367
    assert cov["movements_prohibited_osm"] == 1


def test_every_od_pair_routable_and_legal(ctx, graph):
    alt = ctx.table("datasets/derived/alternative_paths.parquet")
    ods = alt[["origin_node", "destination_node"]].drop_duplicates().astype("int64").to_numpy()
    for o, d in ods:
        r = graph.shortest(int(o), int(d), graph.tff_s)
        assert r is not None
        assert graph.validate(r.edges, int(o), int(d)) == []


def test_known_illegal_generator_paths_are_detected_and_avoided(ctx, graph):
    cp = ctx.table(str((ctx.synthetic_dir / "candidate_paths.parquet").relative_to(ctx.repo_root)))
    bad = []
    for r in cp.itertuples():
        e = [ctx.sim_index[x] for x in r.road_ids.split(";")]
        if any("prohibited turn" in p for p in graph.validate(e)):
            bad.append(e)
    assert len(bad) == 6
    for e in bad:
        o, d = int(graph.source[e[0]]), int(graph.target[e[-1]])
        for route in graph.k_shortest(o, d, graph.tff_s, 4):
            assert not any((a, b) in graph.prohibited for a, b in zip(route.edges[:-1], route.edges[1:]))


def test_closed_edge_is_excluded_not_penalised(graph):
    o, d = int(graph.source[10]), int(graph.target[40])
    r = graph.shortest(o, d, graph.tff_s)
    if r is None or len(r.edges) < 2:
        pytest.skip("pair not suitable")
    blocked = r.edges[len(r.edges) // 2]
    r2 = graph.shortest(o, d, graph.tff_s, banned_edges=frozenset({blocked}))
    assert r2 is None or blocked not in r2.edges
    w = graph.tff_s.copy()
    w[blocked] = np.inf
    r3 = graph.shortest(o, d, w)
    assert r3 is None or blocked not in r3.edges


def test_dynamic_weights_change_the_route(graph):
    o, d = int(graph.source[10]), int(graph.target[300])
    r = graph.shortest(o, d, graph.tff_s)
    if r is None:
        pytest.skip("pair not connected")
    w = graph.tff_s.copy()
    w[list(r.edges)] *= 50
    r2 = graph.shortest(o, d, w)
    assert r2 is not None and r2.edges != r.edges
    assert graph.validate(r2.edges, o, d) == []


def test_k_shortest_is_loop_free_distinct_and_legal(graph):
    o, d = int(graph.source[5]), int(graph.target[250])
    routes = graph.k_shortest(o, d, graph.tff_s, 4, max_candidates=8)
    keys = [r.edges for r in routes]
    assert len(keys) == len(set(keys))
    costs = [r.cost for r in routes]
    assert costs == sorted(costs)
    for r in routes:
        assert graph.validate(r.edges, o, d) == []


def test_parallel_edges_stay_distinct(ctx, graph):
    pairs = {}
    for i in range(graph.n):
        pairs.setdefault((int(graph.source[i]), int(graph.target[i])), []).append(i)
    multi = [v for v in pairs.values() if len(v) > 1]
    for v in multi:
        assert len({graph.road_id[i] for i in v}) == len(v)


def test_snapping_rejects_points_outside_coverage(graph):
    from app.core.errors import AppError

    with pytest.raises(AppError) as e:
        graph.snap(23.90, 90.50)
    assert e.value.code == "OUT_OF_COVERAGE"
    with pytest.raises(AppError):
        graph.snap(float("nan"), 90.39)


def test_validate_reports_discontinuity_and_loops(graph):
    assert graph.validate([0, 300]) != []
    assert graph.validate([]) == ["empty route"]


# ---- API: traffic, network, routing ----------------------------------------------------
def test_traffic_snapshot_has_provenance_and_no_simulator_columns(client):
    r = client.get("/api/v1/traffic")
    assert r.status_code == 200
    j = r.json()
    assert j["time_basis"] == "replay" and j["synthetic"] is True and j["dataset_version"] == "v2.1"
    assert len(j["edges"]) == 517
    text = r.text
    for col in SIMULATOR_ONLY_COLUMNS:
        assert f'"{col}"' not in text
    missing = [e for e in j["edges"] if e["quality"] == "missing"]
    for e in missing:   # missing data is never reported as a measured speed
        assert e["speed_kph"] is None


def test_network_geojson_and_road_detail(client):
    f = client.get("/api/v1/network").json()["features"]
    assert len(f) == 517 and f[0]["geometry"]["type"] == "LineString"
    rid = f[0]["id"]
    d = client.get(f"/api/v1/network/roads/{rid}").json()
    assert d["road_id"] == rid and d["sim_edge_index"] == 0
    assert client.get("/api/v1/network/roads/1_2_0").status_code == 404


def _body(zone_points, o="Z01", d="Z12", **kw):
    return {"origin": zone_points[o], "destination": zone_points[d], **kw}


@pytest.mark.parametrize("strategy", list("ABCDEF"))
def test_each_strategy_returns_a_legal_route(client, zone_points, strategy):
    r = client.post("/api/v1/routes", json=_body(zone_points, strategy=strategy, session_id=f"s-{strategy}"))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["strategy"] == strategy and j["routes"]
    for opt in j["routes"]:
        v = client.post("/api/v1/routes/validate", json={"road_ids": opt["road_ids"]}).json()
        assert v["legal"], v["problems"]
        assert opt["eta_low_s"] <= opt["eta_s"] <= opt["eta_high_s"]
        assert opt["eta_s"] >= opt["eta_free_flow_s"] * 0.999


def test_strategy_f_respects_fairness_cap(client, zone_points):
    j = client.post("/api/v1/routes", json=_body(zone_points, mode="cooperative", alternatives=3)).json()
    assert j["routes"][0]["predicted_detour_pct"] <= 15.0 + 1e-6 or j["fairness_fallback"]


def test_out_of_coverage_request_is_rejected(client, zone_points):
    r = client.post("/api/v1/routes", json={"origin": {"lat": 23.95, "lon": 90.2}, "destination": zone_points["Z12"]})
    assert r.status_code == 422 and r.json()["error"]["code"] == "OUT_OF_COVERAGE"


def test_alternatives_distinct_and_bounded(client, zone_points):
    j = client.post("/api/v1/routes/alternatives", json={**_body(zone_points), "max_alternatives": 4}).json()
    keys = [tuple(o["road_ids"]) for o in j["routes"]]
    assert len(keys) == len(set(keys)) and 1 <= len(keys) <= 4
    assert all(o["predicted_detour_pct"] <= 60.0 + 1e-6 for o in j["routes"])


def test_ledger_is_idempotent_and_releasable(client, zone_points):
    b = _body(zone_points, "Z02", "Z10", mode="cooperative", session_id="idem-1")
    a1 = client.post("/api/v1/routes", json=b).json()["assignment_id"]
    a2 = client.post("/api/v1/routes", json=b).json()["assignment_id"]
    assert a1 != a2
    assert client.patch(f"/api/v1/routes/assignments/{a1}?status=accepted").status_code == 409
    assert client.patch(f"/api/v1/routes/assignments/{a2}?status=accepted").json()["status"] == "accepted"
    assert client.patch(f"/api/v1/routes/assignments/{a2}?status=released").json()["status"] == "released"


def test_concurrent_recommendations_keep_ledger_consistent(client, zone_points):
    engine = client.app.state.container.runtime.engine
    before = engine.ledger.report()["assignments"].get("recommended", 0)

    def call(i):
        return client.post("/api/v1/routes", json=_body(zone_points, "Z03", "Z11", mode="cooperative",
                                                          session_id=f"conc-{i % 10}"))

    with ThreadPoolExecutor(max_workers=10) as ex:
        res = list(ex.map(call, range(40)))
    assert all(r.status_code == 200 for r in res)
    rep = engine.ledger.report()
    assert rep["assignments"].get("recommended", 0) - before == 10   # one live assignment per key
    assert (engine.ledger.load_vph() >= 0).all()


def test_coordinated_recommendations_spread_load(client, zone_points):
    """Many requests on one OD: strategy D must not send all of them to one route when
    the anticipated load makes another route cheaper (B ignores load by definition)."""
    engine = client.app.state.container.runtime.engine
    o, d, _ = engine.resolve(type("P", (), zone_points["Z05"])(), type("P", (), zone_points["Z14"])())
    i = engine.ctx.clock.current_interval()
    seen_d, seen_b = set(), set()
    for k in range(40):
        rd = engine.plan(o, d, i, "D", 2, record=True, request_key=f"spread-{k}", vehicles=25)
        rb = engine.plan(o, d, i, "B", 2)
        seen_d.add(rd["routes"][0]["edges"])
        seen_b.add(rb["routes"][0]["edges"])
    assert len(seen_b) == 1
    assert len(seen_d) >= 2


def test_reroute_switches_away_from_closure(client, zone_points):
    j = client.post("/api/v1/routes", json=_body(zone_points, strategy="B")).json()
    rids = j["routes"][0]["road_ids"]
    keep = client.post("/api/v1/routes/reroute", json={"road_ids": rids, "position_index": 0, "session_id": "rr"}).json()
    assert keep["decision"] == "keep"
    rt = client.app.state.container.runtime
    blocked = rids[len(rids) // 2]
    orig = rt.state.incident_effects
    rt.state.incident_effects = lambda i: {blocked: {"closed": True, "capacity_multiplier": 0.0, "incident_ids": ["T"]}}
    try:
        sw = client.post("/api/v1/routes/reroute", json={"road_ids": rids, "position_index": 0, "session_id": "rr2"}).json()
        assert sw["decision"] in ("switch", "no_route")
        if sw["decision"] == "switch":
            assert blocked not in sw["new_road_ids"]
    finally:
        rt.state.incident_effects = orig


def test_optimization_requires_operator_and_compares_modes(client, zone_points):
    from tests.helpers import auth

    assert client.post("/api/v1/optimization/plans", json={}).status_code == 401
    r = client.post("/api/v1/optimization/plans", json={"window_min": 15, "max_od_pairs": 5},
                    headers=auth("traffic_operator"))
    assert r.status_code == 200, r.text
    obj = r.json()["objective"]
    assert "independent_vehicle_hours_est" in obj and "coordinated_vehicle_hours_est" in obj


# ---- analytics and emergency -----------------------------------------------------------
def test_demand_endpoints_are_labelled_synthetic(client):
    for p in ("/api/v1/demand?window=hour", "/api/v1/demand/profile", "/api/v1/demand/od-matrix"):
        r = client.get(p)
        assert r.status_code == 200 and r.json()["synthetic"] is True


def test_emergency_unknown_hospital_and_unreachable(client, zone_points):
    from tests.helpers import auth

    h = auth("emergency_operator")
    r = client.post("/api/v1/emergency/requests", json={"origin": zone_points["Z01"], "hospital_id": "H999999"}, headers=h)
    assert r.status_code == 422
    r = client.post("/api/v1/emergency/requests", json={"origin": zone_points["Z01"], "strategies": ["E1", "E2", "E3"]},
                    headers=h)
    assert r.status_code == 201, r.text
    res = {x["strategy"]: x for x in r.json()["results"]}
    assert res["E1"]["status"] in ("served", "unreachable")
    if res["E3"]["status"] == "estimate":
        assert res["E3"]["estimate_type"] == "upper_bound_signal_priority"
        assert res["E3"]["eta_s"] <= res["E2"]["eta_s"] + 1e-6
    rid = r.json()["request_id"]
    assert client.get(f"/api/v1/emergency/requests/{rid}", headers=h).status_code == 200


def test_evaluation_results_never_fabricated(client):
    r = client.get("/api/v1/evaluation/results")
    assert r.status_code in (200, 503)
    if r.status_code == 503:
        assert r.json()["error"]["code"] == "RESULTS_UNAVAILABLE"


def test_concurrent_snapshot_reads_are_thread_safe(ctx, has_traffic):
    if not has_traffic:
        pytest.skip("local-only traffic tables are not present")
    errors = []

    def read(i):
        try:
            df = ctx.read_interval("historical_traffic", 100 + i * 288, ["avg_speed_kph"])
            assert len(df) == 517
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=read, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
