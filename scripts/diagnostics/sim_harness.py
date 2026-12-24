"""Controlled simulation harness for gridlock and calibration experiments.

Runs the traffic generator's demand + network-loading loop for a small number
of days with full diagnostics and WITHOUT writing datasets. Used by
``gridlock_experiments.py`` and ``calibration_experiments.py``.

Controlled mode switches off random incidents, rain and demand events so that
runs differ only in the tested parameter. Everything here is synthetic.

Measured quantities (per 5-min interval):
* conservation counters (generated, entered, completed, diverted, unserved,
  waiting at origin, in network) and their residual,
* vehicle-km and vehicle-hours in the network -> network space-mean speed,
* reported (model) flow-weighted edge speed,
* experienced edge travel time by Little's law (mean occupancy / outflow),
* standstill edges (>= 90 % storage, outflow < 10 % of capacity),
  saturated edges (queue present and discharging >= 90 % of capacity),
* path travel times (sum of experienced edge times) weighted by departures,
  giving approximate trip-time quantiles (fluid model: no individual vehicles).
"""

from __future__ import annotations

import copy
import ctypes
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import scipy.sparse as sp

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.generation import demand as dm  # noqa: E402
from scripts.generation.network_model import k_shortest_paths, load_sim_network  # noqa: E402


def peak_memory_mb() -> float | None:
    """Peak working set of this process (Windows); None elsewhere."""
    try:
        class PMC(ctypes.Structure):
            _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                        ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                        ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t)]
        pmc = PMC()
        pmc.cb = ctypes.sizeof(PMC)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = ctypes.c_void_p
        fn = ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [ctypes.c_void_p, ctypes.POINTER(PMC), ctypes.c_ulong]
        if not fn(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
            return None
        return pmc.PeakWorkingSetSize / 2**20
    except Exception:  # noqa: BLE001 - non-Windows platforms
        try:
            import resource
            return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
        except Exception:  # noqa: BLE001
            return None


def weighted_quantile(values: np.ndarray, weights: np.ndarray, qs: list[float]) -> list[float]:
    m = (weights > 0) & np.isfinite(values)
    if not m.any():
        return [float("nan")] * len(qs)
    v, w = values[m], weights[m]
    order = np.argsort(v)
    cw = np.cumsum(w[order]) / w.sum()
    return [float(v[order][np.searchsorted(cw, q)]) for q in qs]


class Setup:
    """Network, zones, OD model and candidate paths (cached per configuration)."""

    def __init__(self, cfg: dict, seed: int) -> None:
        self.net = load_sim_network(cfg)
        self.zones = dm.build_zones(self.net, cfg, seed)
        self.od = dm.build_od_model(self.zones, cfg)
        rc = cfg["routing"]
        self.paths = k_shortest_paths(self.net, self.od.od_nodes, rc["k_paths"], rc["max_detour_ratio"],
                                      rc.get("max_overlap", 1.0), rc.get("max_candidates"))
        P, N = len(self.paths.path_od), self.net.n_edges
        self.path_edge = sp.csr_matrix((np.ones(len(self.paths.seg_edge)), (self.paths.seg_path, self.paths.seg_edge)), shape=(P, N))
        self.path_len_m = self.path_edge @ self.net.length_m


def simulate(cfg: dict, engine_cls, setup: Setup | None = None, days: int = 1, demand_mult: float = 1.0,
             seed: int = 42, controlled: bool = True, start_date: str | None = None,
             forced_closure: tuple[int, int, int] | None = None, collect_edges: np.ndarray | None = None,
             forced_capacity: list[tuple[int, int, int, float]] | None = None) -> dict:
    """Run ``days`` days and return {'summary', 'timeseries', 'edges'}.

    forced_closure = (edge_index, start_interval, end_interval) closes one edge
    (used by the closure/reopen experiments). forced_capacity = [(edge_index, start, end, multiplier), ...]
    applies capacity incidents in controlled mode (Phase 1.6 pilots).
    """
    t0 = time.time()
    cfg = copy.deepcopy(cfg)
    setup = setup or Setup(cfg, seed)
    net, zones, od, paths = setup.net, setup.zones, setup.od, setup.paths
    interval_minutes = cfg["simulation"]["interval_minutes"]
    ipd = 24 * 60 // interval_minutes
    dt_int = interval_minutes * 60.0
    tz = cfg["project"]["timezone"]
    start_ts = pd.Timestamp(start_date or cfg["simulation"]["start_date"], tz=tz)
    N = net.n_edges

    ss = np.random.SeedSequence(seed)
    rng_day, rng_evt, rng_rain, rng_inc, _rng_obs, rng_poi = [np.random.default_rng(s) for s in ss.spawn(6)]
    day_mult = dm.daily_multipliers(days, cfg, rng_day) * demand_mult
    if controlled:
        day_mult = np.full(days, demand_mult)
        events = pd.DataFrame(columns=["day", "event_type", "zone_row", "start_interval", "end_interval", "multiplier"])
        rain = np.zeros(days * ipd, np.float32)
        incidents = []
    else:
        events = dm.demand_events(days, zones, cfg, rng_evt, ipd)
        rain = dm.rain_series(days, cfg, rng_rain, ipd)
        incidents = list(dm.generate_incidents(days, net, cfg, rng_inc, start_ts, interval_minutes).itertuples(index=False))
    rain_cap, rain_spd = dm.rain_multipliers(rain, cfg)

    dcfg = cfg["demand"]
    wk, we = np.array(dcfg["weekday_hourly_profile"]), np.array(dcfg["weekend_hourly_profile"])
    weekend_days = {dm.DAY_NAMES.index(d) for d in dcfg["weekend_days"]}
    model = engine_cls(net, paths, cfg)
    storage = getattr(model, "storage_eff", net.storage_veh)
    cap_int = getattr(model, "base_cap", net.capacity_vph) * dt_int / 3600.0

    rows = []
    path_times, path_w = [], []
    edge_standstill = np.zeros(N)
    edge_max_queue = np.zeros(N)
    edge_occ_sum = np.zeros(N)
    edge_out_sum = np.zeros(N)
    prev_completed = 0.0
    col_tt, col_out, col_occ, col_ts, col_q = [], [], [], [], []
    for d in range(days):
        ts_day = start_ts + pd.Timedelta(days=d)
        is_we = ts_day.day_of_week in weekend_days
        prof = we if is_we else wk
        vol = dcfg["base_daily_trips"] * day_mult[d] * (dcfg["weekend_volume_factor"] if is_we else 1.0)
        scale = vol / prof.sum() / (60 / interval_minutes)
        day_events = events[events["day"] == d] if len(events) else events
        for i in range(ipd):
            t = d * ipd + i
            hour = (i * interval_minutes) // 60
            cap_mult = np.full(N, float(rain_cap[t]))
            closed = np.zeros(N, bool)
            for r in incidents:
                if r.start_interval <= t < r.end_interval:
                    if r.road_closed:
                        closed[r.sim_edge_index] = True
                    else:
                        cap_mult[r.sim_edge_index] *= r.capacity_multiplier
            if forced_closure and forced_closure[1] <= t < forced_closure[2]:
                closed[forced_closure[0]] = True
            for fe, fs, fend, fm in forced_capacity or []:
                if fs <= t < fend:
                    cap_mult[fe] *= fm
            a, b = dm.hourly_mix(hour, cfg)
            expected = (od.m_off * (1 - min(1.0, a + b)) + od.m_am * a + od.m_pm * b) * (scale * prof[hour])
            for ev in day_events.itertuples(index=False):
                if ev.start_interval <= i < ev.end_interval:
                    sel = (od.dest_of == ev.zone_row) if ev.event_type == "special_event" else (od.origin_of == ev.zone_row)
                    expected = np.where(sel, expected * ev.multiplier, expected)
            realised = rng_poi.poisson(expected).astype(float)
            path_trips = model.split_demand(realised, model.last_tt, closed)
            st = model.run_interval(path_trips, cap_mult, np.full(N, float(rain_spd[t])), closed)

            occ = st.mean_occupancy
            out = st.outflow
            exp_tt = np.where(out > 1e-6, occ * dt_int / np.maximum(out, 1e-6), np.nan)
            exp_tt = np.maximum(np.nan_to_num(exp_tt, nan=np.inf), net.tff_s)
            exp_tt_cap = np.minimum(exp_tt, 3600.0)
            ptime = setup.path_edge @ exp_tt_cap
            path_times.append(ptime.astype(np.float32))
            path_w.append(path_trips.astype(np.float32))
            reported_speed = net.length_m / st.travel_time_s * 3.6
            standstill = (storage > 0) & (occ >= 0.9 * storage) & (out < 0.1 * cap_int)
            saturated = (st.mean_queue > 1.0) & (out >= 0.9 * cap_int * cap_mult)
            edge_standstill += standstill
            edge_max_queue = np.maximum(edge_max_queue, st.end_queue)
            edge_occ_sum += occ
            edge_out_sum += out
            c = st.counters
            vkt = float((out * net.length_m).sum() / 1000.0)
            vht = float(occ.sum() * dt_int / 3600.0)
            resid = c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"]
                                      + c["unserved"] + c["waiting_at_origin"] + c["in_network"])
            rows.append({
                "timestamp": ts_day + pd.Timedelta(minutes=i * interval_minutes), "interval": t,
                "trips_generated": float(realised.sum()), **c,
                "completed_interval": c["completed"] - prev_completed,
                "vkt": vkt, "vht": vht, "network_speed_kph": vkt / vht if vht > 0 else np.nan,
                "reported_flow_weighted_speed_kph": float((out * reported_speed).sum() / max(out.sum(), 1e-9)),
                "total_queue": float(st.mean_queue.sum()), "max_edge_queue": float(st.end_queue.max()),
                "standstill_edges": int(standstill.sum()), "saturated_edges": int(saturated.sum()),
                "mean_storage_utilisation": float(np.mean(occ[storage > 0] / storage[storage > 0])),
                "conservation_residual": resid,
                "origin_waiting_veh_h": c["waiting_at_origin"] * dt_int / 3600.0,
            })
            prev_completed = c["completed"]
            if collect_edges is not None:
                col_tt.append(st.travel_time_s[collect_edges].astype(np.float32))
                col_out.append(out[collect_edges].astype(np.float32))
                col_occ.append(occ[collect_edges].astype(np.float32))
                col_q.append(st.mean_queue[collect_edges].astype(np.float32))
                col_ts.append(ts_day + pd.Timedelta(minutes=i * interval_minutes))
    ts = pd.DataFrame(rows)
    pt, pw = np.concatenate(path_times), np.concatenate(path_w)
    q50, q95 = weighted_quantile(pt, pw, [0.5, 0.95])
    mean_tt = float((pt * pw).sum() / max(pw.sum(), 1e-9))
    last = ts.iloc[-1]
    released = getattr(model, "released_by_edge", np.zeros(N))
    first_rel = ts.index[ts["diverted_gridlock"] > 1e-6]
    first_gridlock = str(ts.at[first_rel[0], "timestamp"]) if len(first_rel) else None
    # recovery: from the peak of standstill edges to the first later interval with none
    recovery_min = None
    if ts["standstill_edges"].max() > 0:
        k = int(ts["standstill_edges"].idxmax())
        later = ts.index[(ts.index > k) & (ts["standstill_edges"] == 0)]
        recovery_min = float((later[0] - k) * interval_minutes) if len(later) else None
    day_mask = (ts["timestamp"].dt.hour >= 7) & (ts["timestamp"].dt.hour < 19)
    summary = {
        "demand_multiplier": demand_mult, "days": days,
        "generated_trips": float(last["generated"]), "admitted_trips": float(last["entered"]),
        "completed_trips": float(last["completed"]),
        "unfinished_trips": float(last["in_network"] + last["waiting_at_origin"]),
        "diverted_gridlock": float(last["diverted_gridlock"]), "diverted_closure": float(last["diverted_closure"]),
        "unserved": float(last["unserved"]),
        "gridlock_share_of_generated": float(last["diverted_gridlock"] / max(last["generated"], 1)),
        "mean_trip_time_min": mean_tt / 60, "median_trip_time_min": q50 / 60, "p95_trip_time_min": q95 / 60,
        "network_speed_kph_day": float(ts["vkt"].sum() / max(ts["vht"].sum(), 1e-9)),
        "network_speed_kph_07_19": float(ts.loc[day_mask, "vkt"].sum() / max(ts.loc[day_mask, "vht"].sum(), 1e-9)),
        "reported_speed_kph_07_19": float(ts.loc[day_mask, "reported_flow_weighted_speed_kph"].mean()),
        "max_edge_queue": float(ts["max_edge_queue"].max()),
        "total_queue_veh_h": float(ts["total_queue"].sum() * dt_int / 3600.0),
        "total_origin_wait_veh_h": float(ts["origin_waiting_veh_h"].sum()),
        "peak_active_vehicles": float(ts["in_network"].max()),
        "throughput_trips_per_h_peak": float(ts["completed_interval"].max() * 60 / interval_minutes),
        "max_saturated_edge_share": float(ts["saturated_edges"].max() / N),
        "max_standstill_edges": int(ts["standstill_edges"].max()),
        "first_gridlock_release": first_gridlock, "recovery_minutes_after_peak_standstill": recovery_min,
        "max_abs_conservation_residual": float(ts["conservation_residual"].abs().max()),
        "runtime_s": round(time.time() - t0, 1), "peak_memory_mb": peak_memory_mb(),
    }
    edges = pd.DataFrame({
        "sim_edge_index": np.arange(N), "road_id": net.road_id, "road_name": net.edges["road_name"].to_numpy(),
        "highway_class": net.edges["highway_class"].to_numpy(), "length_m": net.length_m,
        "capacity_vph": net.capacity_vph, "storage_veh": storage, "released_veh": released,
        "blocked_transfer_veh": getattr(model, "blocked_transfer_by_edge", np.zeros(N)) * 1.0,
        "standstill_intervals": edge_standstill, "max_queue_veh": edge_max_queue,
        "experienced_tt_s": np.where(edge_out_sum > 0, edge_occ_sum * dt_int / np.maximum(edge_out_sum, 1e-9), np.nan),
        "tff_s": net.tff_s,
    })
    result = {"summary": summary, "timeseries": ts, "edges": edges}
    if collect_edges is not None:
        result["collected"] = {"edges": collect_edges, "timestamps": pd.DatetimeIndex(col_ts), "tt": np.vstack(col_tt),
                               "outflow": np.vstack(col_out), "occupancy": np.vstack(col_occ), "queue": np.vstack(col_q)}
    return result
