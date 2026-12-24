"""Independent verification and statistics of the DhaTraX traffic summary.

Inputs : datasets/raw/external/dhatrax/Traffic_Analysis/*.csv (extracted from
         Traffic_Analysis.zip, DhaTraX v1.0, doi:10.5281/zenodo.22157752, CC BY 4.0)
Outputs: datasets/calibration/dhatrax_summary.json
         datasets/calibration/dhatrax_hourly.csv
         datasets/calibration/dhatrax_site_statistics.csv

Measurement definitions (from the files themselves):
* ``median_speed_pts_kmh``: median over vehicles that CROSS the counting line in
  the interval of each vehicle's speed estimated over a 1 s window
  (``velocity_window_sec``) -> a time-mean of spot speeds of MOVING vehicles.
  Vehicles stopped in the zone that do not cross are not included.
* ``density_veh_per_km``: mean number of tracked vehicles inside the active
  area divided by its length (~62 m) -> includes stopped vehicles.
* ``flow_rate_veh_per_hour``: crossings per hour (all classes, unweighted).
* space-mean speed is derived here with the fundamental identity u_s = q / k.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import DATASETS, RAW_EXTERNAL, write_json  # noqa: E402

SRC = RAW_EXTERNAL / "dhatrax" / "Traffic_Analysis"
OUT = DATASETS / "calibration"
SITE_INFO = {
    "BM": {"name": "Bangla Motors", "date": "2026-04-20", "weekday": "Monday",
           "location_note": "Bangla Motors area, central Dhaka; exact camera coordinates not published"},
    "BS": {"name": "BS (name not expanded in the record)", "date": "2026-04-06", "weekday": "Monday",
           "location_note": "not published"},
    "INT": {"name": "INT (name not expanded in the record)", "date": "2026-04-19", "weekday": "Sunday (working day in Bangladesh)",
            "location_note": "not published"},
}


def q(s: pd.Series, p: float) -> float:
    s = s.dropna()
    return float(s.quantile(p)) if len(s) else float("nan")


def stats(s: pd.Series) -> dict:
    s = s.dropna()
    return {"n": int(len(s)), "mean": float(s.mean()), "median": float(s.median()), "p25": q(s, 0.25), "p75": q(s, 0.75),
            "p05": q(s, 0.05), "p95": q(s, 0.95), "min": float(s.min()), "max": float(s.max())}


def main() -> None:
    if not SRC.exists():
        raise FileNotFoundError(f"{SRC} missing: run scripts/download/download_external.py")
    d = pd.read_csv(SRC / "combined_traffic_5min.csv")
    d["start"] = pd.to_datetime(d["interval_start"])
    d["hour"] = d["start"].dt.hour
    d["space_mean_speed_kmh"] = d["flow_rate_veh_per_hour"] / d["density_veh_per_km"]
    comp = d[d["is_complete_interval"]].copy()
    day = comp[(comp["hour"] >= 7) & (comp["hour"] < 19)]
    ev = pd.read_csv(SRC / "vehicle_crossing_events.csv", usecols=["site", "class_name", "crossing_time_pts_abs_sec", "vehicle_speed_pts_kmh"])
    ev["hour"] = pd.to_datetime(ev["crossing_time_pts_abs_sec"], unit="s", utc=True).dt.tz_convert("Asia/Dhaka").dt.hour

    site_rows = []
    for site, g in comp.groupby("site"):
        gd = g[(g["hour"] >= 7) & (g["hour"] < 19)]
        e = ev[(ev["site"] == site) & (ev["hour"] >= 7) & (ev["hour"] < 19)]
        site_rows.append({
            "site": site, **SITE_INFO[site], "active_length_m": float(g["active_length_m"].iloc[0]),
            "complete_5min_intervals": int(len(g)), "daytime_07_19_intervals": int(len(gd)),
            "hours_covered": f"{int(g['hour'].min()):02d}:00-{int(g['hour'].max()) + 1:02d}:00",
            "median_of_interval_median_spot_speed_kmh": float(gd["median_speed_pts_kmh"].median()),
            "p25_interval_median_spot_speed_kmh": q(gd["median_speed_pts_kmh"], 0.25),
            "p75_interval_median_spot_speed_kmh": q(gd["median_speed_pts_kmh"], 0.75),
            "median_vehicle_spot_speed_kmh": float(e["vehicle_speed_pts_kmh"].median()),
            "mean_vehicle_spot_speed_kmh": float(e["vehicle_speed_pts_kmh"].mean()),
            "median_space_mean_speed_q_over_k_kmh": float(gd["space_mean_speed_kmh"].median()),
            "p25_space_mean_speed_kmh": q(gd["space_mean_speed_kmh"], 0.25),
            "p75_space_mean_speed_kmh": q(gd["space_mean_speed_kmh"], 0.75),
            "median_flow_veh_h": float(gd["flow_rate_veh_per_hour"].median()),
            "p90_flow_veh_h": q(gd["flow_rate_veh_per_hour"], 0.90),
            "median_density_veh_km": float(gd["density_veh_per_km"].median()),
            "crossing_events_07_19": int(len(e)),
        })
    sites = pd.DataFrame(site_rows)
    sites.to_csv(OUT / "dhatrax_site_statistics.csv", index=False, lineterminator="\n")

    hourly = (comp.groupby(["site", "hour"]).agg(
        intervals=("flow_count", "size"), median_spot_speed_kmh=("median_speed_pts_kmh", "median"),
        median_space_mean_speed_kmh=("space_mean_speed_kmh", "median"), median_flow_veh_h=("flow_rate_veh_per_hour", "median"),
        median_density_veh_km=("density_veh_per_km", "median")).reset_index())
    hourly.to_csv(OUT / "dhatrax_hourly.csv", index=False, lineterminator="\n")

    cls = ev[(ev["hour"] >= 7) & (ev["hour"] < 19)].groupby("class_name")["vehicle_speed_pts_kmh"].agg(["size", "median", "mean"])
    am = day[(day["hour"] >= 8) & (day["hour"] < 11)]
    pm = day[(day["hour"] >= 16) & (day["hour"] < 19)]
    mid = day[(day["hour"] >= 11) & (day["hour"] < 16)]
    write_json(OUT / "dhatrax_summary.json", {
        "source": {"title": "DhaTraX", "authors": ["Arnob Protim Roy", "Annesha Enam"], "publication_date": "2026-09",
                   "version": "1.0", "doi": "10.5281/zenodo.22157752", "license": "CC BY 4.0",
                   "file_used": "Traffic_Analysis.zip (6,765,847 bytes) -> combined_traffic_5min.csv, vehicle_crossing_events.csv",
                   "not_downloaded": {"BM_realXY.zip": 552576468, "BS_realXY.zip": 455990539, "INT_realXY.zip": 438255797,
                                      "DhaTrxOutput_raw.zip": 1099194631, "Homography.zip": 4976332},
                   "provenance_note": "CCTV recordings from the Dhaka Traffic Signal Project (per the record's acknowledgement): signal-controlled intersection approaches.",
                   "calibration_validated_flag_in_data": bool(d["calibration_validated"].any())},
        "sites": SITE_INFO,
        "measurement_definitions": {
            "median_speed_pts_kmh": "per-interval median of per-vehicle speeds over a 1 s window at the counting line (time-mean spot speed of crossing vehicles; stopped vehicles excluded)",
            "space_mean_speed_kmh": "derived here: flow_rate_veh_per_hour / density_veh_per_km (includes stopped vehicles in the ~62 m zone)",
            "flow": "crossings per hour, all vehicle classes, unweighted (vehicles, not PCU)",
            "direction": "one approach per site (98.8-99.1 % of tracks in the configured direction)",
        },
        "rows": {"all_5min": int(len(d)), "complete_5min": int(len(comp)), "complete_07_19": int(len(day))},
        "phase1_reported_daytime_median_spot_kmh_reproduced": float(day["median_speed_pts_kmh"].median()),
        "daytime_07_19": {
            "interval_median_spot_speed_kmh": stats(day["median_speed_pts_kmh"]),
            "space_mean_speed_kmh": stats(day["space_mean_speed_kmh"]),
            "flow_veh_h": stats(day["flow_rate_veh_per_hour"]),
            "density_veh_km": stats(day["density_veh_per_km"]),
        },
        "periods": {
            name: {"interval_median_spot_speed_kmh": float(p["median_speed_pts_kmh"].median()),
                   "space_mean_speed_kmh": float(p["space_mean_speed_kmh"].median()),
                   "flow_veh_h": float(p["flow_rate_veh_per_hour"].median()), "n": int(len(p))}
            for name, p in [("morning_08_11", am), ("midday_11_16", mid), ("evening_16_19", pm)]
        },
        "vehicle_class_spot_speed_07_19": {k: {"n": int(v["size"]), "median_kmh": float(v["median"]), "mean_kmh": float(v["mean"])}
                                           for k, v in cls.iterrows()},
        "sites_table": "datasets/calibration/dhatrax_site_statistics.csv",
    })
    print(sites.T.to_string())
    print("reproduced daytime median spot speed:", round(float(day["median_speed_pts_kmh"].median()), 2))


if __name__ == "__main__":
    main()
