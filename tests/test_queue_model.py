import copy

import numpy as np

from scripts.generation.network_model import k_shortest_paths
from scripts.generation.queue_model import QueueModel


def _model(toy_network, cfg):
    c = copy.deepcopy(cfg)
    c["routing"]["habitual_share"] = 0.0
    paths = k_shortest_paths(toy_network, [(1, 4)], k=2, max_detour=3.0)
    return QueueModel(toy_network, paths, c), paths


def _run(model, n_intervals, trips, closed=None):
    N = model.N
    closed = np.zeros(N, bool) if closed is None else closed
    stats = []
    for _ in range(n_intervals):
        pt = model.split_demand(np.array([trips]), model.last_tt, closed)
        stats.append(model.run_interval(pt, np.ones(N), np.ones(N), closed))
    return stats


def test_two_alternative_paths_found(toy_network, cfg):
    _, paths = _model(toy_network, cfg)
    assert len(paths.path_od) == 2
    assert paths.path_rank.tolist() == [0, 1]


def test_vehicle_conservation_edge_and_network(toy_network, cfg):
    model, _ = _model(toy_network, cfg)
    stats = _run(model, 12, trips=150.0)
    for st in stats:
        end = st.end_queue + st.end_running
        assert np.allclose(st.start_occupancy + st.inflow - st.outflow, end, atol=1e-6)
    c = stats[-1].counters
    balance = c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"] + c["unserved"]
                                + c["in_network"] + c["waiting_at_origin"])
    assert abs(balance) < 1e-6


def test_discharge_never_exceeds_capacity(toy_network, cfg):
    model, _ = _model(toy_network, cfg)
    stats = _run(model, 12, trips=400.0)  # 4800 veh/h demand >> capacity
    cap_per_interval = toy_network.capacity_vph * model.interval_s / 3600.0
    for st in stats:
        assert (st.outflow <= cap_per_interval + 1e-6).all()
    assert stats[-1].end_queue.sum() > 0  # oversaturation builds queues


def test_congestion_shifts_route_choice(toy_network, cfg):
    model, paths = _model(toy_network, cfg)
    low = model.split_demand(np.array([10.0]), toy_network.tff_s, np.zeros(model.N, bool))
    tt = toy_network.tff_s.copy()
    tt[0] += 600  # 10 minutes of delay on the fast route
    high = model.split_demand(np.array([10.0]), tt, np.zeros(model.N, bool))
    assert high[1] / high.sum() > low[1] / low.sum()


def test_closed_edge_receives_no_inflow(toy_network, cfg):
    model, _ = _model(toy_network, cfg)
    closed = np.zeros(model.N, bool)
    closed[1] = True  # edge 2->4
    stats = _run(model, 6, trips=100.0, closed=closed)
    assert sum(st.inflow[1] for st in stats) == 0.0
    # with the fast path closed, all demand uses the alternative
    assert sum(st.inflow[2] for st in stats) > 0


def test_deterministic_for_same_inputs(toy_network, cfg):
    a, _ = _model(toy_network, cfg)
    b, _ = _model(toy_network, cfg)
    sa, sb = _run(a, 5, 120.0), _run(b, 5, 120.0)
    assert all(np.array_equal(x.outflow, y.outflow) for x, y in zip(sa, sb))
