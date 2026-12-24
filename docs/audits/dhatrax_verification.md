# DhaTraX verification and comparable measures

- Script: `scripts/diagnostics/dhatrax_analysis.py`.
- Outputs: `datasets/calibration/dhatrax_summary.json`, `dhatrax_hourly.csv` and `dhatrax_site_statistics.csv`.

## 1. Source (checked against the Zenodo record)

| item | value |
|---|---|
| title / version | DhaTraX v1.0 |
| authors | Arnob Protim Roy, Annesha Enam |
| DOI | [10.5281/zenodo.22157752](https://doi.org/10.5281/zenodo.22157752) |
| published | 2026-09 |
| licence | CC BY 4.0 (redistribution with attribution allowed) |
| provenance | CCTV recordings from the Dhaka Traffic Signal Project, per the record's acknowledgement; signal-controlled intersection approaches |
| file used | `Traffic_Analysis.zip` (6,765,847 bytes), giving `combined_traffic_5min.csv` and `vehicle_crossing_events.csv` |
| not downloaded | raw trajectory archives `BM/BS/INT_realXY.zip` (0.44–0.55 GB each) and `DhaTrxOutput_raw.zip` (1.1 GB) |

The repository commits, with attribution under CC BY 4.0:
- the derived aggregates in `datasets/calibration/`
- the downloaded `Traffic_Analysis.zip` (6.8 MB)
- `world_transform_summary.csv`

Only the extracted folder `datasets/raw/external/dhatrax/Traffic_Analysis/` is git-ignored. It is reproducible from the zip.
Correction made in Phase 1.6: an earlier version of this paragraph said the zip was git-ignored. See `docs/research/dhatrax_provenance.md`.

## 2. Coverage

| site | name in the record | date | day | hours | zone length | complete 5-min intervals (07–19) |
|---|---|---|---|---|---|---|
| BM | Bangla Motors | 2026-04-20 | Monday | 06–19 | 62.5 m | 121 (110) |
| BS | not expanded | 2026-04-06 | Monday | 06–19 | 57.6 m | 156 (144) |
| INT | not expanded | 2026-04-19 | Sunday (working day) | 06–18 | 89.2 m | 144 (132) |

- Each site covers one approach in one direction: 98.8–99.1 % of tracks move in the configured direction.
- Exact camera coordinates are not published, so no site can be matched to a specific simulated edge. Bangla Motors lies in
  the study area, but its exact approach is unknown.

## 3. What the measures mean

| field | meaning | comparable simulated quantity |
|---|---|---|
| `median_speed_pts_kmh` | per-interval median of per-vehicle speeds over a 1 s window at the counting line; a time-mean spot speed of crossing vehicles, with stopped vehicles excluded | none: the simulator has no spot-speed concept |
| flow | crossings per hour, all classes, unweighted vehicles | edge outflow (vehicles per hour) |
| density | vehicles in the zone, including stopped ones | edge occupancy ÷ length |
| space-mean speed q/k | derived here as flow ÷ density | edge experienced speed = length ÷ (Little's-law travel time) |

The Phase 1 documentation compared simulated speeds with the 11.4 km/h median spot speed. That value is reproduced
exactly: the pooled 07–19 median of interval median spot speeds over 386 intervals is 11.40 km/h. It is not comparable
with a simulated travel-time speed, because it ignores queued vehicles. At BS the median spot speed is 17.2 km/h while the
space-mean speed is 5.2 km/h: vehicles cross the line fast during green and spend most of their time queued. **Phase 1.5
calibrates against space-mean speed and flow, not spot speed.**

## 4. Daytime (07–19) statistics

| site | median spot speed | median space-mean speed (IQR) | median flow (veh/h) | median density (veh/km) |
|---|---|---|---|---|
| BM | 7.85 | 6.28 (4.61–8.32) | 2,488 | 424 |
| BS | 17.22 | 5.20 (4.45–6.41) | 1,776 | 347 |
| INT | 10.95 | 6.91 (4.84–10.95) | 1,512 | 228 |
| pooled (386 intervals) | 11.40 | **5.95 (4.58–8.02)** | **1,776 (1,407–2,205)** | 325 |

Pooled space-mean speed by period: 08–11 5.7 km/h, 11–16 6.1 km/h, 16–19 5.3 km/h. Hourly values are in `dhatrax_hourly.csv`.

Vehicle classes (share of crossings): car / micro 28–36 %, motorcycle 27–34 %, CNG auto-rickshaw 15–27 %, bus / minibus 3–6 %,
rickshaw 0.3–10.4 %, plus pickups and trucks, vans, bicycles and special vehicles. The median spot speed by class lies between
10.1 km/h (rickshaw, bus) and 13.6 km/h (pickup/truck).

## 5. Limits on use

- The data are three approaches on three single days, all at signalized junctions on major roads. They are a contextual
  reference for what a congested signalized approach in central Dhaka looks like. They are not ground truth for the 517
  simulated roads and say nothing about midblock, secondary or night traffic.
- No other observed data exist in the project, so there is no independent test set. The leave-one-site-out checks in the
  calibration report reuse the same small sample and test robustness only.
- Flows are counts of mixed vehicles. Simulated "vehicles" are average vehicles with a passenger-car-equivalent of about 1;
  see `docs/research/traffic_calibration_sources.md`. Flow comparisons therefore carry a unit uncertainty of about ±20 %.
- The `calibration_validated` flag in the released data is `false`, and the record does not explain it further. The
  aggregates are therefore treated as camera-derived estimates with unquantified measurement error.
