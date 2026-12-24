"""Deterministic toy-network regression tests for the V2 queue engine (scripts/generation/queue_model_v2.py)."""

import copy

import networkx as nx
import numpy as np
import pandas as pd
import pytest

from scripts.common import dataset_dirs, load_config
from scripts.generation.network_model import SimNetwork, k_shortest_paths
from scripts.generation.queue_model_v2 import QueueModelV2


@pytest.fixture(scope="module")
def cfg2() -> dict:
    c = copy.deepcopy(load_config(version="v2"))
    c["routing"]["habitual_share"] = 0.0
    return c


def make_net(rows: list[tuple]) -> SimNetwork:
    """rows: (u, v, length_m, lanes). All edges 'primary', 36 km/h free-flow speed."""
    df = pd.DataFrame(rows, columns=["source_node", "target_node", "length_m", "lanes"])
    df["free_flow_speed_kph"] = 36.0
    df["capacity_vph"] = 1800.0 * df["lanes"]
    df["road_id"] = [f"{u}_{v}_0" for u, v in zip(df.source_node, df.target_node)]
    df["edge_key"] = 0
    df["highway_class"] = "primary"
    df["free_flow_time_sec"] = df["length_m"] / 10.0
    G = nx.DiGraph()
    uv = {}
    for i, r in df.iterrows():
        G.add_edge(int(r.source_node), int(r.target_node), tff=float(r.free_flow_time_sec), length=float(r.length_m))
        uv[(int(r.source_node), int(r.target_node))] = i
    return SimNetwork(edges=df, road_id=df["road_id"].to_numpy(str), source=df["source_node"].to_numpy(), target=df["target_node"].to_numpy(),
                      length_m=df["length_m"].to_numpy(float), lanes=df["lanes"].to_numpy(), ffs_kph=df["free_flow_speed_kph"].to_numpy(float),
                      capacity_vph=df["capacity_vph"].to_numpy(float), tff_s=df["free_flow_time_sec"].to_numpy(float),
                      storage_veh=df["length_m"].to_numpy(float) * df["lanes"].to_numpy() / 7.0, graph=G, uv_to_edge=uv)


def build(net: SimNetwork, cfg: dict, ods: list[tuple[int, int]], cap: dict | None = None, k: int = 1) -> QueueModelV2:
    paths = k_shortest_paths(net, ods, k=k, max_detour=3.0)
    m = QueueModelV2(net, paths, cfg)
    for name in ("base_cap", "rate", "is_ctrl", "green", "green_s", "green_start"):  # pandas-backed arrays are read-only
        setattr(m, name, np.array(getattr(m, name), copy=True))
    for e, c in (cap or {}).items():  # override discharge capacity (veh/h) of chosen edges
        m.base_cap[e] = c
        m.rate[e] = c
    return m


def run(m: QueueModelV2, n: int, trips, closed_fn=None) -> list:
    out = []
    for i in range(n):
        closed = np.zeros(m.N, bool) if closed_fn is None else closed_fn(i)
        pt = m.split_demand(np.atleast_1d(np.asarray(trips, float)), m.last_tt, closed)
        out.append(m.run_interval(pt, np.ones(m.N), np.ones(m.N), closed))
    return out


LINE = [(1, 2, 300.0, 1), (2, 3, 300.0, 1), (3, 1, 300.0, 1)]


def test_v2_edge_and_network_conservation(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)])
    stats = run(m, 12, 200.0)  # 2,400 veh/h demand into a ~1,500 veh/h road
    for st in stats:
        assert np.allclose(st.start_occupancy + st.inflow - st.outflow, st.end_queue + st.end_running, atol=1e-6)
    sent = 200.0 * 12
    c = stats[-1].counters
    assert c["diverted_gridlock"] == 0.0
    assert abs(sent - (c["completed"] + c["in_network"] + c["waiting_at_origin"] + c["diverted_closure"])) < 1e-6


def test_v2_no_demand_gives_free_flow(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)])
    st = run(m, 3, 0.0)[-1]
    assert np.all(st.inflow == 0) and np.all(st.outflow == 0) and np.all(st.end_queue == 0)
    assert np.allclose(st.travel_time_s[:2], m.net.tff_s[:2], rtol=0.05)  # pseudo-vehicle shrinkage keeps the free-flow prior


def test_v2_discharge_respects_capacity_with_fractional_rates(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)], cap={0: 750.0})  # 750 veh/h x 10 s = 2.083 veh per substep
    stats = run(m, 12, 200.0)
    cap_int = 750.0 * m.interval_s / 3600.0
    outs = np.array([s.outflow[0] for s in stats])
    assert (outs <= cap_int + 1e-6).all()
    assert outs[-6:].mean() == pytest.approx(cap_int, rel=0.02)  # saturated: discharges at capacity without rounding loss


def test_v2_junction_connector_has_zero_storage_and_passes_flow(cfg2):
    net = make_net([(1, 2, 300.0, 1), (2, 3, 10.0, 1), (3, 4, 300.0, 1), (4, 1, 300.0, 1)])
    m = build(net, cfg2, [(1, 4)])
    assert bool(m.is_conn[1]) and m.storage_eff[1] == 0.0
    assert m.attributes.loc[1, "control_type"] == "junction_connector"
    stats = run(m, 6, 50.0)
    for st in stats:
        assert st.inflow[1] == pytest.approx(st.outflow[1])
        assert st.end_queue[1] == 0.0 and st.end_running[1] == 0.0
    assert stats[-1].counters["completed"] > 0


def test_v2_closed_edge_receives_no_inflow_and_reopens(cfg2):
    net = make_net([(1, 2, 300.0, 1), (2, 4, 300.0, 1), (1, 3, 500.0, 1), (3, 4, 500.0, 1), (4, 1, 300.0, 1)])
    m = build(net, cfg2, [(1, 4)], k=2)
    def closed(i):
        c = np.zeros(m.N, bool)
        c[1] = i < 6  # edge 2->4 closed for 30 minutes, then reopened
        return c
    stats = run(m, 12, 60.0, closed)
    assert sum(s.inflow[1] for s in stats[:6]) == 0.0
    assert sum(s.inflow[3] for s in stats[:6]) > 0          # demand uses the alternative while closed
    assert sum(s.inflow[1] for s in stats[7:]) > 0          # flow returns after reopening
    for st in stats:
        assert np.allclose(st.start_occupancy + st.inflow - st.outflow, st.end_queue + st.end_running, atol=1e-6)


def test_v2_merge_shares_downstream_capacity_proportionally(cfg2):
    net = make_net([(1, 3, 300.0, 1), (2, 3, 300.0, 1), (3, 4, 300.0, 1), (4, 1, 300.0, 1), (4, 2, 300.0, 1)])
    m = build(net, cfg2, [(1, 4), (2, 4)], cap={2: 600.0})  # bottleneck 3->4
    stats = run(m, 18, [100.0, 100.0])
    a = sum(s.outflow[0] for s in stats[-6:])
    b = sum(s.outflow[1] for s in stats[-6:])
    assert a == pytest.approx(b, rel=0.05)
    assert sum(s.outflow[2] for s in stats[-6:]) == pytest.approx(6 * 600.0 * m.interval_s / 3600.0, rel=0.03)


def test_v2_spillback_fills_upstream_without_exceeding_storage(cfg2):
    net = make_net([(1, 2, 300.0, 1), (2, 3, 70.0, 1), (3, 4, 300.0, 1), (4, 1, 300.0, 1)])
    m = build(net, cfg2, [(1, 4)], cap={2: 300.0})  # severe bottleneck on 3->4
    stats = run(m, 12, 150.0)
    st = stats[-1]
    occ = st.end_queue + st.end_running
    assert occ[1] >= 0.85 * m.storage_eff[1]      # the short middle edge is full ...
    assert occ[0] > 1.0                           # ... and the queue has spilled back upstream
    assert st.counters["waiting_at_origin"] > 0   # entry is blocked, vehicles wait at the origin, none deleted
    assert st.counters["diverted_gridlock"] == 0.0


def test_v2_signal_discharges_only_during_green(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)])
    m.is_ctrl[0] = True
    m.green_s[0], m.green_start[0], m.green[0] = 60.0, 0.0, 60.0 / m.cycle
    m.rate[0] = 1800.0
    m.base_cap[0] = 1800.0 * 60.0 / m.cycle
    stats = run(m, 24, 200.0)
    per_h = np.array([s.outflow[0] for s in stats[-12:]]).sum()
    assert per_h == pytest.approx(1800.0 * 60.0 / m.cycle, rel=0.05)  # saturated approach: s x g/C


def test_v2_never_deletes_vehicles_under_overload(cfg2):
    net = make_net([(1, 2, 60.0, 1), (2, 3, 60.0, 1), (3, 1, 60.0, 1)])
    m = build(net, cfg2, [(1, 3)], cap={1: 200.0})
    stats = run(m, 24, 300.0)
    c = stats[-1].counters
    assert c["diverted_gridlock"] == 0.0
    assert abs(300.0 * 24 - (c["completed"] + c["in_network"] + c["waiting_at_origin"] + c["diverted_closure"])) < 1e-6


def test_v2_deterministic_for_same_inputs(cfg2):
    a = build(make_net(LINE), cfg2, [(1, 3)])
    b = build(make_net(LINE), cfg2, [(1, 3)])
    sa, sb = run(a, 6, 180.0), run(b, 6, 180.0)
    assert all(np.array_equal(x.outflow, y.outflow) and np.array_equal(x.travel_time_s, y.travel_time_s) for x, y in zip(sa, sb))


def test_v2_timestep_consistency_on_toy(cfg2):
    res = {}
    for dt in (5, 10):
        c = copy.deepcopy(cfg2)
        c["simulation"]["substep_seconds"] = dt
        m = build(make_net(LINE), c, [(1, 3)], cap={0: 900.0})
        res[dt] = sum(s.counters["completed"] for s in run(m, 12, 100.0)[-1:])
    assert res[5] == pytest.approx(res[10], rel=0.03)


def test_version_config_and_paths():
    v1, v2 = load_config(), load_config(version="v2")
    assert v1.get("dataset_version", "v1") == "v1" and v1["simulation"].get("engine", "v1") != "v2"
    assert v2["dataset_version"] == "v2" and v2["simulation"]["engine"] == "v2"
    assert v2["demand"]["weekend_days"] == v1["demand"]["weekend_days"]  # inherited, not copied
    assert dataset_dirs("v1")["synthetic"].name == "synthetic"
    assert dataset_dirs("v2")["synthetic"].name == "v2"


def test_v2_below_capacity_has_no_persistent_queue(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)])  # ~1,530 veh/h midblock capacity
    stats = run(m, 12, 60.0)                   # 720 veh/h
    q = [s.end_queue[:2].sum() + s.counters["waiting_at_origin"] for s in stats]
    assert max(q[4:]) < 2.0 and abs(q[-1] - q[6]) < 1.0


def test_v2_queue_grows_at_demand_minus_capacity(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)], cap={0: 900.0})
    stats = run(m, 12, 150.0)  # 1,800 veh/h into 900 veh/h -> +75 vehicles per 5 min
    backlog = [s.counters["waiting_at_origin"] + s.end_queue[0] + s.end_running[0] for s in stats]
    growth = np.diff(backlog[4:])
    assert growth.mean() == pytest.approx(150.0 - 900.0 * m.interval_s / 3600.0, rel=0.05)


def test_v2_disconnected_destination_is_counted_unserved(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)])
    def closed(i):
        c = np.zeros(m.N, bool)
        c[1] = True  # the only path to node 3 is cut
        return c
    stats = run(m, 6, 40.0, closed)
    c = stats[-1].counters
    assert c["unserved"] == pytest.approx(240.0)
    assert sum(s.inflow[1] for s in stats) == 0.0
    assert abs(c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"] + c["unserved"]
                                 + c["in_network"] + c["waiting_at_origin"])) < 1e-6


def test_v2_overnight_low_demand_drains_queues(cfg2):
    m = build(make_net(LINE), cfg2, [(1, 3)], cap={0: 900.0})
    run(m, 12, 150.0)                 # one oversaturated hour builds a backlog
    stats = run(m, 24, 0.0)           # two hours without demand
    c = stats[-1].counters
    assert c["in_network"] + c["waiting_at_origin"] < 1e-3
    assert c["completed"] == pytest.approx(150.0 * 12, abs=1e-3)
