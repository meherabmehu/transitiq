"""Ablation: separate the effect of generator fixes, capacity correction, intersection delay and demand change.

Controlled weekday (seed 42, no incidents / rain / events), identical demand schedule in every run:

  A  v1                       V1 engine, V1 configuration
  B  v2_engine_v1_capacity    V2 engine (connectors, ring-buffer running time, physical storage, no deletion),
                              signals off, capacities forced equal to V1 capacities
  C  v2_capacity_no_signals   V2 engine and V2 saturation-flow capacities, signals off
  D  v2_full                  V2 engine, V2 capacities, explicit signal cycles (the V2 configuration)

each at demand multiplier 1.0 (V1 demand) and at the calibrated multiplier (demand change).
Vehicle heterogeneity and topology are identical in both versions (not modelled / unchanged).

Writes datasets/calibration/experiments/ablation.csv
Usage: python scripts/diagnostics/ablation_experiments.py
"""

from __future__ import annotations

import copy
import logging
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, get_logger, load_config, read_json  # noqa: E402
from scripts.diagnostics.sim_harness import Setup, simulate  # noqa: E402
from scripts.generation.queue_model import QueueModel  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2  # noqa: E402

LOG = get_logger("ablation")
EXP = DATASETS / "calibration" / "experiments"
KEEP = ["generated_trips", "completed_trips", "unfinished_trips", "diverted_gridlock", "network_speed_kph_07_19", "reported_speed_kph_07_19",
        "median_trip_time_min", "p95_trip_time_min", "total_queue_veh_h", "total_origin_wait_veh_h", "max_standstill_edges",
        "max_abs_conservation_residual", "runtime_s", "peak_memory_mb"]


def v1_capacity_in_v2(cfg2: dict, cfg1: dict) -> dict:
    """Configure V2 so that every edge gets exactly its V1 capacity (signals off, one factor for all approaches)."""
    c = copy.deepcopy(cfg2)
    c["junctions"]["signal_control"] = False
    f = c["capacity_v2"]["midblock_factor"]
    c["capacity_v2"]["unsignalized_approach_factor"] = f
    c["capacity_v2"]["saturation_flow_vphpl"] = {k: v / f for k, v in cfg1["road_attributes"]["capacity_per_lane_vph"].items()}
    return c


def v2_config_at_v1_demand() -> dict:
    """V2 configuration with the demand level reset to the V1 reference (130,000 trips/day), so that the
    experiment multipliers keep their meaning after the calibrated V2 demand was written to the config."""
    c = load_config(version="v2")
    c["demand"]["base_daily_trips"] = load_config()["demand"]["base_daily_trips"]
    return c


def main() -> None:
    cfg1, cfg2 = load_config(), v2_config_at_v1_demand()
    sel = read_json(DATASETS / "calibration" / "selected" / "selected_configuration.json")
    d_sel = float(sel["selected_parameters"]["demand"])
    cal = copy.deepcopy(cfg2)
    cal["junctions"]["green_scale"] = float(sel["selected_parameters"].get("green_scale", 1.0))
    cal["junctions"]["cycle_s"] = float(sel["selected_parameters"].get("cycle_s", cal["junctions"]["cycle_s"]))
    variants = {
        "A_v1": (cfg1, QueueModel),
        "B_v2_engine_v1_capacity": (v1_capacity_in_v2(cfg2, cfg1), QueueModelV2),
        "C_v2_capacity_no_signals": (dict(copy.deepcopy(cfg2), junctions={**cfg2["junctions"], "signal_control": False}), QueueModelV2),
        "D_v2_full": (cal, QueueModelV2),
    }
    rows = []
    logging.getLogger("harness").setLevel(logging.WARNING)
    for name, (c, eng) in variants.items():
        setup = Setup(c, 42)
        if eng is QueueModelV2:  # verify the capacity override really reproduces V1 capacities
            m = QueueModelV2(setup.net, setup.paths, c)
            if name.startswith("B"):
                diff = float(abs(m.base_cap - setup.net.capacity_vph).max())
                LOG.info("B: max |V2 capacity - V1 capacity| = %.3f veh/h", diff)
        for d in sorted({1.0, d_sel}):
            s = simulate(c, eng, setup, 1, d, seed=42, controlled=True)["summary"]
            rows.append({"variant": name, "demand_multiplier": d, **{k: s.get(k) for k in KEEP}})
            LOG.info("%s x%.2f: network %.1f km/h, reported %.1f km/h, unfinished %d, deleted %d", name, d, s["network_speed_kph_07_19"],
                     s["reported_speed_kph_07_19"], s["unfinished_trips"], s["diverted_gridlock"])
    df = pd.DataFrame(rows)
    df.to_csv(EXP / "ablation.csv", index=False, lineterminator="\n")
    LOG.info("Wrote %s\n%s", EXP / "ablation.csv", df[["variant", "demand_multiplier", "network_speed_kph_07_19", "unfinished_trips"]])


if __name__ == "__main__":
    main()
