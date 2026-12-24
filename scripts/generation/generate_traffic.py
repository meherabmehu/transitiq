"""Generate the synthetic historical traffic dataset for the Dhaka subnetwork.

Outputs (default directory datasets/synthetic/):
    historical_traffic.parquet  edge x 5-min observations (observation layer applied)
    od_demand.parquet           realised OD trips per interval (non-zero rows)
    incidents.parquet           synthetic incident log
    network_state.parquet       network-level conservation counters per interval
    demand_zones.parquet        synthetic demand zones with OSM-derived weights
    candidate_paths.parquet     K-shortest candidate paths per OD pair
    weather.parquet             synthetic rain intensity per interval
    generation_metadata.json    configuration snapshot, seed, runtime, counts

Everything produced here is SYNTHETIC and must never be presented as observed
Dhaka traffic. Real inputs: OSM road geometry/attributes and OSM POI counts.
"""

from __future__ import annotations

import argparse
import copy
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import dataset_dirs, ensure_dirs, get_logger, load_config, rel, write_json  # noqa: E402
from scripts.generation import demand as dm  # noqa: E402
from scripts.generation.network_model import k_shortest_paths, load_sim_network  # noqa: E402
from scripts.generation.queue_model import QueueModel  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2  # noqa: E402

LOG = get_logger("generate_traffic")
DATA_SOURCE = {"v1": "synthetic_queue_model_v1", "v2": "synthetic_queue_model_v2", "v2.1": "synthetic_queue_model_v2_1"}
CLASS_NAMES = np.array(["free", "light", "moderate", "heavy", "severe"])


def congestion_class_v2(speed: np.ndarray, ffs: np.ndarray, standstill: np.ndarray, closed: np.ndarray, cfg: dict) -> np.ndarray:
    """Five physical levels from the space-mean speed ratio, plus 'closed' and 'unknown' (missing)."""
    lv = cfg["congestion_levels_v2"]
    ratio = speed / ffs
    idx = np.where(ratio >= lv["free"], 0, np.where(ratio >= lv["light"], 1, np.where(ratio >= lv["moderate"], 2,
                   np.where(ratio >= lv["heavy"], 3, 4))))
    idx = np.where(standstill, 4, idx)
    out = CLASS_NAMES[np.clip(idx, 0, 4)].astype(object)
    out = np.where(np.isnan(speed), "unknown", out)
    return np.where(closed, "closed", out)


def congestion_level(speed: np.ndarray, ffs: np.ndarray, cfg: dict) -> np.ndarray:
    lv = cfg["congestion_levels"]
    ratio = speed / ffs
    out = np.where(ratio >= lv["free"], 0, np.where(ratio >= lv["light"], 1, np.where(ratio >= lv["moderate"], 2, 3)))
    return out.astype(float)


def observation_masks(n_t: int, n_e: int, cfg: dict, rng: np.random.Generator) -> np.ndarray:
    """Return an int8 matrix: 0 ok, 1 random missing, 2 sensor outage (one day)."""
    ocfg = cfg["observation"]
    flags = np.where(rng.random((n_t, n_e)) < ocfg["random_missing_rate"], 1, 0).astype(np.int8)
    for e in np.where(rng.random(n_e) < ocfg["outage_prob_per_road_day"])[0]:
        length = int(rng.integers(ocfg["outage_duration_intervals"][0], ocfg["outage_duration_intervals"][1] + 1))
        start = int(rng.integers(0, max(1, n_t - length)))
        flags[start:start + length, e] = 2
    return flags


def _interval_of(hhmm: str, interval_minutes: int) -> int:
    h, m = (int(x) for x in hhmm.split(":"))
    return (h * 60 + m) // interval_minutes


def apply_scenario(scen: dict, events: pd.DataFrame, rain: np.ndarray, incidents: pd.DataFrame, zones: pd.DataFrame,
                   net, cfg: dict, start_ts: pd.Timestamp, days: int, ipd: int, interval_minutes: int):
    """Apply deterministic scenario overrides (forced incidents, rain, demand events)."""
    if scen.get("disable_random_incidents"):
        incidents = incidents.iloc[0:0].copy()
    if scen.get("disable_random_rain"):
        rain = np.zeros_like(rain)
    if scen.get("disable_random_demand_events"):
        events = events.iloc[0:0].copy()
    rid_to_idx = {r: i for i, r in enumerate(net.road_id)}
    zone_row = {z: i for i, z in enumerate(zones["zone_id"])}
    new_inc = []
    for d in range(days):
        for k, fi in enumerate(scen.get("forced_incidents", [])):
            s_int = d * ipd + _interval_of(fi["start"], interval_minutes)
            e_int = d * ipd + _interval_of(fi["end"], interval_minutes)
            for rid in fi["road_ids"]:
                if rid not in rid_to_idx:
                    raise KeyError(f"scenario road_id {rid} is not in the simulation subnetwork")
                cm = float(fi["capacity_multiplier"])
                new_inc.append({"incident_id": f"SCN{d:02d}{k:02d}_{rid_to_idx[rid]}", "incident_type": fi["type"],
                                "sim_edge_index": rid_to_idx[rid], "road_id": rid, "start_interval": s_int, "end_interval": e_int,
                                "start_time": start_ts + pd.Timedelta(minutes=s_int * interval_minutes),
                                "end_time": start_ts + pd.Timedelta(minutes=e_int * interval_minutes),
                                "duration_min": (e_int - s_int) * interval_minutes, "capacity_multiplier": cm,
                                "road_closed": cm == 0.0, "known_in_advance": bool(fi.get("known_in_advance", False))})
        for fr in scen.get("forced_rain", []):
            s_int = d * ipd + _interval_of(fr["start"], interval_minutes)
            e_int = d * ipd + _interval_of(fr["end"], interval_minutes)
            rain[s_int:e_int] = np.float32(fr["intensity_mm_h"])
        for ze in scen.get("zone_events", []):
            events = pd.concat([events, pd.DataFrame([{
                "day": d, "event_type": ze["type"], "zone_row": zone_row[ze["zone_id"]],
                "start_interval": _interval_of(ze["start"], interval_minutes),
                "end_interval": _interval_of(ze["end"], interval_minutes), "multiplier": float(ze["multiplier"])}])],
                ignore_index=True)
    if new_inc:
        incidents = pd.concat([incidents, pd.DataFrame(new_inc)], ignore_index=True).sort_values("start_interval").reset_index(drop=True)
    return events, rain, incidents


def run(seed: int, days: int, interval_minutes: int, output_dir: Path, cfg: dict,
        scenario_id: str = "historical_baseline", write_outputs: bool = True) -> dict:
    t0 = time.time()
    cfg = copy.deepcopy(cfg)
    cfg["simulation"]["days"] = days
    cfg["simulation"]["interval_minutes"] = interval_minutes
    sim_cfg = cfg["simulation"]
    ipd = 24 * 60 // interval_minutes
    n_t = days * ipd
    tz = cfg["project"]["timezone"]
    start_ts = pd.Timestamp(sim_cfg["start_date"], tz=tz)

    version = cfg.get("dataset_version", "v1")
    engine_cls = QueueModelV2 if sim_cfg.get("engine") == "v2" else QueueModel
    net = load_sim_network(cfg)
    zones = dm.build_zones(net, cfg, seed)
    od = dm.build_od_model(zones, cfg)
    LOG.info("Zones: %d (%d internal), OD pairs: %d", len(zones), int((zones.zone_type == "internal").sum()), len(od.od_pairs))
    rc = cfg["routing"]
    paths = k_shortest_paths(net, od.od_nodes, rc["k_paths"], rc["max_detour_ratio"],
                             rc.get("max_overlap", 1.0), rc.get("max_candidates"))
    LOG.info("Candidate paths: %d, path segments: %d (%.1f s)", len(paths.path_od), len(paths.seg_edge), time.time() - t0)

    ss = np.random.SeedSequence(seed)
    rng_day, rng_evt, rng_rain, rng_inc, rng_obs, rng_poi = [np.random.default_rng(s) for s in ss.spawn(6)]
    scen = cfg.get("scenario") or {}
    day_mult = dm.daily_multipliers(days, cfg, rng_day) * float(scen.get("demand_multiplier", 1.0))
    events = dm.demand_events(days, zones, cfg, rng_evt, ipd)
    rain = dm.rain_series(days, cfg, rng_rain, ipd)
    incidents = dm.generate_incidents(days, net, cfg, rng_inc, start_ts, interval_minutes)
    if scen:
        events, rain, incidents = apply_scenario(scen, events, rain, incidents, zones, net, cfg, start_ts, days, ipd, interval_minutes)
    rain_cap, rain_spd = dm.rain_multipliers(rain, cfg)
    LOG.info("Incidents: %d, demand events: %d, rainy intervals: %d", len(incidents), len(events), int((rain > 0).sum()))

    # Incident lookup per interval: capacity multipliers (non-closure) and closures.
    inc_by_start: dict[int, list] = {}
    for rec in incidents.itertuples(index=False):
        inc_by_start.setdefault(rec.start_interval, []).append(rec)
    active: list = []

    dcfg = cfg["demand"]
    wk_prof = np.array(dcfg["weekday_hourly_profile"], float)
    we_prof = np.array(dcfg["weekend_hourly_profile"], float)
    weekend_days = {dm.DAY_NAMES.index(d) for d in dcfg["weekend_days"]}
    am0, am1 = dcfg["morning_peak_hours"]
    pm0, pm1 = dcfg["evening_peak_hours"]

    model = engine_cls(net, paths, cfg)
    is_v2 = isinstance(model, QueueModelV2)
    N = net.n_edges
    obs_age = np.zeros(N, dtype=np.int32)
    base_capacity = model.base_cap if is_v2 else net.capacity_vph
    ffs = net.ffs_kph
    edges = net.edges
    lanes = net.lanes.astype(np.int8)

    writers: dict[str, pq.ParquetWriter] = {}
    rows_written = {"historical_traffic": 0, "od_demand": 0}
    net_rows: list[dict] = []
    ensure_dirs(output_dir)

    def write(name: str, df: pd.DataFrame) -> None:
        table = pa.Table.from_pandas(df, preserve_index=False)
        if name not in writers:
            writers[name] = pq.ParquetWriter(output_dir / f"{name}.parquet", table.schema, compression="zstd")
        writers[name].write_table(table)
        rows_written[name] += len(df)

    od_origin = od.origin_of
    od_dest = od.dest_of
    zone_ids = zones["zone_id"].to_numpy()

    for d in range(days):
        day_ts = start_ts + pd.Timedelta(days=d)
        dow = day_ts.day_of_week
        is_weekend = dow in weekend_days
        prof = we_prof if is_weekend else wk_prof
        vol = dcfg["base_daily_trips"] * day_mult[d] * (dcfg["weekend_volume_factor"] if is_weekend else 1.0)
        per_interval_scale = vol / prof.sum() / (60 / interval_minutes)
        day_events = events[events["day"] == d]

        buf = {k: np.zeros((ipd, N), dtype=np.float64) for k in
               ["inflow", "outflow", "mean_queue", "end_queue", "end_running", "start_occ", "tt", "eff_cap",
                "run_t", "sig_d", "q_d", "stand"]}
        closed_buf = np.zeros((ipd, N), bool)
        inc_mult_buf = np.ones((ipd, N), np.float32)
        inc_type_buf = np.full((ipd, N), None, dtype=object)
        od_frames = []

        for i in range(ipd):
            t = d * ipd + i
            hour = (i * interval_minutes) // 60
            # incidents active this interval
            active = [r for r in active if r.end_interval > t] + inc_by_start.get(t, [])
            inc_mult = np.ones(N)
            closed = np.zeros(N, bool)
            for r in active:
                if r.road_closed:
                    closed[r.sim_edge_index] = True
                else:
                    inc_mult[r.sim_edge_index] = min(inc_mult[r.sim_edge_index], r.capacity_multiplier)
                inc_type_buf[i, r.sim_edge_index] = r.incident_type
            cap_mult = inc_mult * rain_cap[t]
            spd_mult = np.full(N, rain_spd[t])

            # demand
            a, b = dm.hourly_mix(hour, cfg)
            base_mix = od.m_off * (1 - min(1.0, a + b)) + od.m_am * a + od.m_pm * b
            expected = base_mix * (per_interval_scale * prof[hour])
            for ev in day_events.itertuples(index=False):
                if ev.start_interval <= i < ev.end_interval:
                    sel = (od_dest == ev.zone_row) if ev.event_type == "special_event" else (od_origin == ev.zone_row)
                    expected = np.where(sel, expected * ev.multiplier, expected)
            realised = rng_poi.poisson(expected).astype(float)

            path_trips = model.split_demand(realised, model.last_tt, closed)
            st = model.run_interval(path_trips, cap_mult, spd_mult, closed)

            buf["inflow"][i] = st.inflow
            buf["outflow"][i] = st.outflow
            buf["mean_queue"][i] = st.mean_queue
            buf["end_queue"][i] = st.end_queue
            buf["end_running"][i] = st.end_running
            buf["start_occ"][i] = st.start_occupancy
            buf["tt"][i] = st.travel_time_s
            buf["eff_cap"][i] = np.where(closed, 0.0, base_capacity * cap_mult)
            if is_v2:
                buf["run_t"][i] = st.running_time_s
                buf["sig_d"][i] = st.signal_delay_s
                buf["q_d"][i] = st.queue_delay_s
                buf["stand"][i] = st.standstill
            closed_buf[i] = closed
            inc_mult_buf[i] = inc_mult

            ts = day_ts + pd.Timedelta(minutes=i * interval_minutes)
            nz = np.nonzero(realised)[0]
            if len(nz):
                od_frames.append(pd.DataFrame({
                    "timestamp": ts, "origin_zone": zone_ids[od_origin[nz]], "destination_zone": zone_ids[od_dest[nz]],
                    "expected_trips": expected[nz].astype(np.float32), "realized_trips": realised[nz].astype(np.int32)}))
            net_rows.append({"timestamp": ts, "trips_generated_interval": float(realised.sum()),
                             **{f"cum_{k}": v for k, v in st.counters.items()},
                             "rain_intensity": float(rain[t]), "active_incidents": len(active)})

        # ---------------- observation layer + table assembly ----------------
        timestamps = pd.date_range(day_ts, periods=ipd, freq=f"{interval_minutes}min")
        flags = observation_masks(ipd, N, cfg, rng_obs)
        ocfg = cfg["observation"]
        true_speed = net.length_m / buf["tt"] * 3.6
        obs_speed = np.clip(true_speed * (1 + rng_obs.normal(0, ocfg["speed_noise_cv"], true_speed.shape)), 0.5, ffs * 1.1)
        counts = np.maximum(0, np.round(buf["outflow"] * (1 + rng_obs.normal(0, ocfg["flow_noise_cv"], true_speed.shape))))
        missing = flags > 0
        obs_speed = np.where(missing | closed_buf, np.nan, obs_speed)
        obs_tt = net.length_m / obs_speed * 3.6
        obs_counts = np.where(missing, np.nan, counts)
        flow_vph = obs_counts * (60 / interval_minutes)
        vc = np.divide(flow_vph, buf["eff_cap"], out=np.full_like(flow_vph, np.nan), where=buf["eff_cap"] > 0)
        obs_queue = np.where(missing, np.nan, np.round(buf["end_queue"], 2))
        cong = np.where(np.isnan(obs_speed), np.nan, congestion_level(np.nan_to_num(obs_speed, nan=1.0), ffs, cfg))
        dq = np.where(closed_buf, "road_closed", np.where(flags == 1, "missing_random", np.where(flags == 2, "sensor_outage", "ok")))

        hours = timestamps.hour.to_numpy()
        is_peak = ((hours >= am0) & (hours < am1)) | ((hours >= pm0) & (hours < pm1))
        rain_day = rain[d * ipd:(d + 1) * ipd]
        rep = lambda arr: np.repeat(arr, N)  # noqa: E731
        til = lambda arr: np.tile(arr, ipd)  # noqa: E731
        age = np.zeros((ipd, N), dtype=np.int32)
        for k in range(ipd):  # intervals since the last valid observation (0 = observed now)
            obs_age = np.where(missing[k], obs_age + 1, 0)
            age[k] = obs_age
        df = pd.DataFrame({
            "timestamp": rep(timestamps),
            "road_id": til(net.road_id),
            "source_node": til(net.source),
            "target_node": til(net.target),
            "edge_key": til(edges["edge_key"].to_numpy(np.int16)),
            "road_type": til(edges["highway_class"].astype(str).to_numpy()),
            "length_m": til(net.length_m.astype(np.float32)),
            "lanes": til(lanes),
            "free_flow_speed_kph": til(ffs.astype(np.float32)),
            "capacity_vph": til(base_capacity.astype(np.float32)),
            "effective_capacity_vph": buf["eff_cap"].ravel().astype(np.float32),
            "vehicle_count_5min": pd.array(obs_counts.ravel(), dtype="Int32"),
            "flow_vph": flow_vph.ravel().astype(np.float32),
            "inflow_5min": np.round(buf["inflow"].ravel(), 3).astype(np.float32),
            "outflow_5min": np.round(buf["outflow"].ravel(), 3).astype(np.float32),
            "occupancy_start_vehicles": np.round(buf["start_occ"].ravel(), 3).astype(np.float32),
            "running_vehicles": np.round(buf["end_running"].ravel(), 3).astype(np.float32),
            "avg_speed_kph": np.round(obs_speed.ravel(), 3).astype(np.float32),
            "free_flow_time_sec": til(net.tff_s.astype(np.float32)),
            "travel_time_sec": np.round(obs_tt.ravel(), 3).astype(np.float32),
            "volume_capacity_ratio": np.round(vc.ravel(), 4).astype(np.float32),
            "queue_length_vehicles": obs_queue.ravel().astype(np.float32),
            "true_queue_vehicles": np.round(buf["end_queue"].ravel(), 3).astype(np.float32),
            "congestion_level": pd.array(cong.ravel(), dtype="Int8"),
            "hour": rep(hours.astype(np.int8)),
            "minute": rep(timestamps.minute.to_numpy().astype(np.int8)),
            "day_of_week": np.int8(dow),
            "is_weekend": bool(is_weekend),
            "is_peak_hour": rep(is_peak),
            "rain_intensity": rep(rain_day.astype(np.float32)),
            "incident_active": (inc_mult_buf < 1.0).ravel() | closed_buf.ravel(),
            "incident_type": pd.array(inc_type_buf.ravel(), dtype="string"),
            "road_closed": closed_buf.ravel(),
            "data_quality_flag": dq.ravel(),
            "data_source": DATA_SOURCE[version],
            "simulation_seed": np.int32(seed),
            "scenario_id": scenario_id,
        })
        if is_v2:
            att = model.attributes
            stand = buf["stand"] > 0
            extra = {
                "observation_age_intervals": age.ravel().astype(np.int16),
                "true_speed_kph": np.round(true_speed.ravel(), 3).astype(np.float32),
                "true_travel_time_sec": np.round(buf["tt"].ravel(), 3).astype(np.float32),
                "running_time_sec": np.round(buf["run_t"].ravel(), 3).astype(np.float32),
                "signal_delay_sec": np.round(buf["sig_d"].ravel(), 3).astype(np.float32),
                "queue_delay_sec": np.round(buf["q_d"].ravel(), 3).astype(np.float32),
                "true_travel_time_index": np.round((buf["tt"] / net.tff_s).ravel(), 4).astype(np.float32),
                "true_standstill": stand.ravel(),
                "true_congestion_class": congestion_class_v2(true_speed, ffs, stand, closed_buf, cfg).ravel(),
                "congestion_class": congestion_class_v2(obs_speed, ffs, stand & ~missing, closed_buf, cfg).ravel(),
                "is_junction_connector": til(att["is_junction_connector"].to_numpy()),
                "control_type": til(att["control_type"].to_numpy()),
            }
            df = pd.concat([df, pd.DataFrame(extra)], axis=1)
        if write_outputs:
            write("historical_traffic", df)
            if od_frames:
                write("od_demand", pd.concat(od_frames, ignore_index=True))
        speeds_peak = true_speed[is_peak]
        LOG.info("Day %02d (%s%s): trips=%d, mean speed %.1f km/h (peak %.1f), completed=%.0f, diverted=%.0f, waiting=%.0f",
                 d + 1, dm.DAY_NAMES[dow][:3], ", weekend" if is_weekend else "",
                 int(sum(r["trips_generated_interval"] for r in net_rows[-ipd:])), np.nanmean(true_speed), np.nanmean(speeds_peak),
                 net_rows[-1]["cum_completed"], net_rows[-1]["cum_diverted_closure"] + net_rows[-1]["cum_diverted_gridlock"],
                 net_rows[-1]["cum_waiting_at_origin"])
        if not write_outputs and d == days - 1:
            last_df = df

    for w in writers.values():
        w.close()

    runtime = time.time() - t0
    net_state = pd.DataFrame(net_rows)
    summary = {"runtime_s": round(runtime, 1), "rows": rows_written, "n_paths": int(len(paths.path_od)),
               "n_segments": int(len(paths.seg_edge)), "n_od_pairs": int(len(od.od_pairs)),
               "n_incidents": int(len(incidents)), "final_counters": net_rows[-1]}
    if not write_outputs:
        summary["net_state"] = net_state
        summary["last_day"] = last_df
        return summary

    net_state.to_parquet(output_dir / "network_state.parquet", index=False)
    if len(incidents):
        inc_out = incidents.drop(columns=["start_interval", "end_interval"]).copy()
        inc_out["scenario_id"] = scenario_id
        inc_out["simulation_seed"] = seed
        inc_out.to_parquet(output_dir / "incidents.parquet", index=False)
    zones.to_parquet(output_dir / "demand_zones.parquet", index=False)
    if is_v2:
        model.attributes.assign(storage_v2_veh=model.storage_eff, storage_v1_veh=net.storage_veh,
                                configuration_version=version).to_parquet(output_dir / "road_attributes_v2.parquet", index=False)
        if getattr(model, "plans", None) is not None:  # V2.1 time-of-day signal plans, one row per controlled edge and hour
            ctrl = np.where(model.is_ctrl)[0]
            pd.DataFrame([{"road_id": net.road_id[e], "sim_edge_index": int(e), "hour": h, "cycle_s": model.plans[h][0],
                           "green_ratio": float(model.plans[h][1][e]), "green_s": float(model.plans[h][2][e]),
                           "green_start_s": float(model.plans[h][3][e]), "capacity_vph": float(model.plans[h][4][e]),
                           "source_type": "simulation assumption (time-of-day plan; not an observed Dhaka timing)"}
                          for h in range(24) for e in ctrl]).to_parquet(output_dir / "signal_parameters.parquet", index=False)
    events_out = events.copy()
    if len(events_out):
        events_out["zone_id"] = zone_ids[events_out["zone_row"].to_numpy()]
    events_out.to_parquet(output_dir / "demand_events.parquet", index=False)
    pd.DataFrame({
        "path_id": np.arange(len(paths.path_od)),
        "origin_zone": zone_ids[od.origin_of[paths.path_od]],
        "destination_zone": zone_ids[od.dest_of[paths.path_od]],
        "rank": paths.path_rank,
        "free_flow_time_sec": paths.path_tff.round(2),
        "n_edges": [len(p) for p in paths.path_edges],
        "road_ids": [";".join(net.road_id[p]) for p in paths.path_edges],
    }).to_parquet(output_dir / "candidate_paths.parquet", index=False)
    pd.DataFrame({"timestamp": pd.date_range(start_ts, periods=n_t, freq=f"{interval_minutes}min"),
                  "rain_intensity_mm_h": rain}).to_parquet(output_dir / "weather.parquet", index=False)
    if is_v2:
        import hashlib
        import json as _json
        canon = _json.dumps(cfg, sort_keys=True, default=str).encode()
        write_json(output_dir / "generation_config.json", {
            "dataset_version": version, "seed": seed, "config_sha256": hashlib.sha256(canon).hexdigest(),
            "engine": "scripts/generation/queue_model_v2.py", "config": cfg})
    write_json(output_dir / "generation_metadata.json", {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "command": f"python scripts/generation/generate_traffic.py --version {version} --seed {seed} --days {days} --interval-minutes {interval_minutes} --output-dir {rel(output_dir)}",
        "seed": seed, "days": days, "interval_minutes": interval_minutes, "timezone": tz,
        "synthetic_date_range": [str(start_ts), str(start_ts + pd.Timedelta(days=days) - pd.Timedelta(minutes=interval_minutes))],
        "scenario_id": scenario_id, "data_source": DATA_SOURCE[version], "dataset_version": version,
        "n_sim_edges": N, **{k: v for k, v in summary.items() if k != "final_counters"},
        "final_counters": summary["final_counters"],
        "config_snapshot": cfg,
        "disclaimer": "Synthetic data generated by a simplified queue model. Not observed Dhaka traffic.",
    })
    LOG.info("Finished in %.1f s: %s", runtime, rows_written)
    return summary


def main() -> None:
    cfg = load_config()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=cfg["project"]["default_seed"])
    parser.add_argument("--days", type=int, default=cfg["simulation"]["days"])
    parser.add_argument("--interval-minutes", type=int, default=cfg["simulation"]["interval_minutes"])
    parser.add_argument("--version", choices=["v1", "v2", "v2.1"], default="v1")
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    cfg = load_config(version=args.version)
    args.output_dir = args.output_dir or dataset_dirs(args.version)["synthetic"]
    if 1440 % args.interval_minutes or (args.interval_minutes * 60) % cfg["simulation"]["substep_seconds"]:
        raise ValueError("interval-minutes must divide a day and be a multiple of the substep")
    run(args.seed, args.days, args.interval_minutes, args.output_dir.resolve(), cfg)


if __name__ == "__main__":
    main()
