"""Unit tests of the shared assignment core (backend/app/intelligence)."""

import numpy as np
import pytest

from app.intelligence import EdgeCostModel, Strategy, assign, assign_many, best_route_for_increment, flatten_routes, route_cost

# 4 edges: route 0 = [0] (short, low capacity), route 1 = [1, 2] (longer, high capacity), route 2 = [3] (slow)
T0 = np.array([60.0, 40.0, 40.0, 200.0])
CAP = np.array([600.0, 3000.0, 3000.0, 3000.0])
LEN = np.array([800.0, 600.0, 600.0, 3000.0])
ROUTES = [np.array([0]), np.array([1, 2]), np.array([3])]


def model(**kw):
    return EdgeCostModel(T0, CAP, LEN, **kw)


def test_bpr_time_and_marginal():
    m = model()
    t = m.time(np.array([600.0, 0, 0, 0]))
    assert t[0] == pytest.approx(60 * 1.15)
    mc = m.marginal(np.array([600.0, 0, 0, 0]))
    assert mc[0] == pytest.approx(60 * (1 + 0.15 * 5))
    assert (mc >= t).all()


@pytest.mark.parametrize("bad", [np.nan, -1.0, np.inf])
def test_invalid_flow_rejected(bad):
    with pytest.raises(ValueError):
        model().time(np.array([bad, 0, 0, 0]))


@pytest.mark.parametrize("field", ["t0", "cap"])
def test_invalid_model_inputs(field):
    t0, cap = T0.copy(), CAP.copy()
    (t0 if field == "t0" else cap)[0] = np.nan
    with pytest.raises(ValueError):
        EdgeCostModel(t0, cap)
    with pytest.raises(ValueError):
        EdgeCostModel(np.array([0.0, 1, 1, 1]), CAP)


def test_invalid_travel_times_rejected():
    for bad in (np.nan, -5.0):
        cur = T0.copy()
        cur[1] = bad
        with pytest.raises(ValueError):
            assign("B", ROUTES, 10, cur, None, np.zeros(4), model())


def test_closed_edges_infinite_not_penalised():
    m = model(closed=np.array([True, False, False, False]))
    assert np.isinf(m.time(np.zeros(4))[0]) and np.isinf(m.marginal(np.zeros(4))[0])
    assert np.isinf(EdgeCostModel(T0, np.array([0.0, 1, 1, 1])).time(np.zeros(4))[0])  # capacity 0 = closed
    for s in Strategy:
        r = assign(s, ROUTES, 50, T0, T0, np.zeros(4), m)
        assert r.shares[0] == 0
        assert r.shares.sum() == pytest.approx(1.0)
    cur = T0.copy()
    cur[0] = np.inf  # infinite observed time = closed
    assert assign("B", ROUTES, 5, cur, None, np.zeros(4), model()).shares[0] == 0
    assert route_cost("D", ROUTES[0], cur, None, np.zeros(4), model()) == np.inf


def test_all_routes_closed_returns_zero_shares():
    m = model(closed=np.array([True, True, False, True]))
    r = assign("F", ROUTES, 10, T0, T0, np.zeros(4), m)
    assert r.shares.sum() == 0 and r.fastest_index == -1 and not r.feasible_mask.any()
    assert best_route_for_increment("E", ROUTES, T0, T0, np.zeros(4), m) == -1


def test_all_or_nothing_strategies():
    m = model()
    assert assign("A", ROUTES, 30, T0, None, np.zeros(4), m).shares.tolist() == [1, 0, 0]  # 800 m < 1200 m < 3000 m
    cur = np.array([100.0, 40, 40, 200])
    assert assign("B", ROUTES, 30, cur, None, np.zeros(4), m).shares.tolist() == [0, 1, 0]
    pred = np.array([50.0, 40, 40, 200])
    assert assign("C", ROUTES, 30, cur, pred, np.zeros(4), m).shares.tolist() == [1, 0, 0]
    with pytest.raises(ValueError):
        assign("C", ROUTES, 30, cur, None, np.zeros(4), m)


@pytest.mark.parametrize("s", ["D", "E", "F"])
@pytest.mark.parametrize("n_chunks", [1, 7, 20])
def test_chunk_conservation(s, n_chunks):
    r = assign(s, ROUTES, 123.4, T0, T0, np.full(4, 300.0), model(), epsilon=0.5, n_chunks=n_chunks)
    assert r.shares.sum() == pytest.approx(1.0)
    assert (r.shares >= 0).all()


def test_coordination_spreads_load_over_alternatives():
    m = model()
    # 100 veh / 5 min = 1200 veh/h on a 600 veh/h edge: B sends all to route 0, D splits
    b = assign("B", ROUTES, 100, T0, None, np.zeros(4), m)
    d = assign("D", ROUTES, 100, T0, None, np.zeros(4), m, n_chunks=20)
    assert b.shares[0] == 1.0
    assert 0 < d.shares[0] < 1 and d.shares[1] > 0
    assert d.route_eta_s[0] < b.route_eta_s[0]


def test_fairness_cap_respected():
    m = model()
    for eps in (0.0, 0.1, 0.3, 1.0):
        r = assign("F", ROUTES, 100, T0, T0, np.zeros(4), m, epsilon=eps, n_chunks=20)
        used = r.shares > 0
        assert np.nanmax(r.predicted_detour[used]) <= eps + 1e-9
    r0 = assign("F", ROUTES, 100, T0, T0, np.zeros(4), m, epsilon=0.0, n_chunks=20)
    assert r0.fairness_fallback  # at decision time only the fastest route is within eps = 0
    assert r0.shares[2] == 0 and np.nanmax(r0.predicted_detour) <= 1e-9  # later chunks follow the loaded fastest route
    r1 = assign("F", ROUTES, 100, T0, T0, np.zeros(4), m, epsilon=0.5)
    assert not r1.fairness_fallback and r1.feasible_mask.tolist() == [True, True, False]
    e = assign("E", ROUTES, 100, T0, T0, np.zeros(4), m, n_chunks=20)
    assert e.shares[2] >= r1.shares[2]


def test_determinism_and_ties():
    m = EdgeCostModel(np.array([10.0, 10.0]), np.array([100.0, 100.0]), np.array([5.0, 5.0]))
    routes = [np.array([0]), np.array([1])]
    for s in Strategy:
        a = assign(s, routes, 40, np.array([10.0, 10.0]), np.array([10.0, 10.0]), np.zeros(2), m)
        b = assign(s, routes, 40, np.array([10.0, 10.0]), np.array([10.0, 10.0]), np.zeros(2), m)
        assert np.array_equal(a.shares, b.shares)
    assert assign("B", routes, 1, np.array([10.0, 10.0]), None, np.zeros(2), m).shares.tolist() == [1, 0]


def test_best_route_for_increment_respects_load():
    m = model()
    assert best_route_for_increment("D", ROUTES, T0, None, np.zeros(4), m) == 0
    heavy = np.array([900.0, 0, 0, 0])  # anticipated load already above capacity on route 0
    assert best_route_for_increment("D", ROUTES, T0, None, heavy, m) == 1
    assert best_route_for_increment("B", ROUTES, T0, None, heavy, m) == 0  # B ignores load


def test_assign_many_matches_single_and_validates():
    m = model()
    sr, se = flatten_routes(ROUTES + ROUTES, 4)
    grp = np.array([0, 0, 0, 1, 1, 1])
    res = assign_many("E", sr, se, grp, 2, np.array([50.0, 0.0]), T0, T0, np.zeros(4), m)
    assert res.flow_veh[:3].sum() == pytest.approx(50) and res.flow_veh[3:].sum() == 0
    with pytest.raises(ValueError):
        flatten_routes([np.array([0, 9])], 4)
    with pytest.raises(ValueError):
        assign_many("E", sr, se, grp, 2, np.array([-1.0, 0.0]), T0, T0, np.zeros(4), m)


def test_factor_api_and_alias():
    m = EdgeCostModel(tff_s=T0, capacity_vph=CAP)
    v = np.array([600.0, 1500, 0, 3000])
    assert np.allclose(m.factor(v) * T0, m.time(v))
    assert np.allclose(m.marginal_factor(v) * T0, m.marginal(v))
    assert m.factor(v).shape == (4,)
    with pytest.raises(ValueError):
        EdgeCostModel(T0, CAP, tff_s=T0)


def test_plan_diversion_no_diversion_and_divert():
    from app.intelligence.diversion import plan_diversion
    # source route [0] (cap 600) loaded at 1200 veh/h; alternative [1, 2] has spare capacity
    cur = np.array([200.0, 40, 40, 200])
    vob = np.array([1200.0, 100, 100, 0])
    m = model()
    p = plan_diversion([np.array([0])], np.array([7]), np.array([100.0]), [np.array([1, 2])], np.array([7]), cur, vob, m)
    assert p.decision == "divert" and p.share > 0 and p.predicted_saving_veh_h > 0
    assert set(p.predicted_cost_veh_h) == {0.0, 0.1, 0.2, 0.3, 0.5}
    # uncongested source, slow alternative: no diversion
    p0 = plan_diversion([np.array([0])], np.array([7]), np.array([5.0]), [np.array([3])], np.array([7]), T0, np.array([60.0, 0, 0, 0]), m)
    assert p0.decision == "no_diversion" and p0.share == 0.0
    # closed alternative is never used
    pc = plan_diversion([np.array([0])], np.array([7]), np.array([100.0]), [np.array([1, 2])], np.array([7]),
                        np.array([200.0, np.inf, 40, 200]), vob, m)
    assert pc.share == 0.0
    with pytest.raises(ValueError):
        plan_diversion([np.array([0])], np.array([7]), np.array([-1.0]), [np.array([1, 2])], np.array([7]), cur, vob, m)
