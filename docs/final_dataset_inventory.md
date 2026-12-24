# Final dataset inventory (Phase 1.6)

Generated from `datasets/manifests/complete_dataset_manifest.json` (built 2026-12-24T09:33:30+00:00). Every dataset file under `datasets/` with its version, size, row and column counts, SHA-256, Git status, source and licence. The registry `datasets/dataset_registry.json` names the version each module loads (recommended: **v2.1**).

## Summary

* Files: **83**, total 1,031.4 MB.
* Committed or to be committed: 74 files, 43.0 MB.
* Local only (Git-ignored, rebuilt with the listed command): 9 files, 988.5 MB.
* Classification: `observed` = real data (OSM mapped geography, DhaTraX camera measurements, Open-Meteo reanalysis); `synthetic` = simulator output; `derived` = computed from the above. No file contains personal data.

| Category | Files | Rows (sum of tables) | Size (MB) | Local only |
|---|---|---|---|---|
| calibration_reference_real | 1 | 0 | 6.45 | 0 |
| derived_network | 12 | 2,940,801 | 6.52 | 0 |
| historical_traffic_v1 | 10 | 15,373,089 | 274.36 | 3 |
| historical_traffic_v2 | 11 | 14,682,211 | 363.83 | 3 |
| historical_traffic_v2_1 | 12 | 14,683,963 | 362.85 | 3 |
| pilot_results | 4 | 186,170 | 4.26 | 0 |
| raw_download | 6 | 0 | 0.48 | 0 |
| road_network | 6 | 36,229 | 11.92 | 0 |
| scenario_synthetic | 14 | 2,400 | 0.21 | 0 |
| supplementary_real | 7 | 5,340 | 0.55 | 0 |

## calibration_reference_real

Source: DhaTraX v1.0, Zenodo 10.5281/zenodo.22157752 · licence: CC BY 4.0 · type: observed · rebuild: `python scripts/download/download_external.py` · used by: calibration

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `raw/external/dhatrax/Traffic_Analysis.zip` | shared |  |  | 6.45 | `0440ebd9a9ae` | tracked |

## derived_network

Source: OpenStreetMap contributors via OSMnx / Overpass · licence: ODbL 1.0 · type: derived · rebuild: `python scripts/prepare_supplementary_data.py` · used by: routing / impact / alerts

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `derived/alternative_paths.parquet` | v2.1 | 1,931 | 18 | 0.27 | `263d4a22d79d` | to_commit |
| `derived/bottlenecks.parquet` | v2.1 | 1,506 | 21 | 0.06 | `fc164599d8d9` | to_commit |
| `derived/congestion_event_targets.parquet` | v2.1 | 2,911,680 | 12 | 5.69 | `8eb34683a3e2` | to_commit |
| `derived/congestion_events.parquet` | v2.1 | 2,909 | 19 | 0.15 | `18881b88ab04` | to_commit |
| `derived/hospital_access_mapping.parquet` | v2.1 | 6,500 | 9 | 0.07 | `0b1f738cdde1` | to_commit |
| `derived/intersection_movements.parquet` | v2.1 | 772 | 13 | 0.04 | `7ee287dce217` | to_commit |
| `derived/od_connectivity.parquet` | v2.1 | 3,569 | 11 | 0.02 | `5f79d42f13b2` | to_commit |
| `derived/road_adjacency.parquet` | v2.1 | 1,544 | 12 | 0.03 | `292746a6667f` | to_commit |
| `derived/road_criticality.parquet` | v2.1 | 517 | 12 | 0.03 | `68086b91a84c` | to_commit |
| `derived/road_dependencies.parquet` | v2.1 | 7,480 | 7 | 0.07 | `21bc124011f4` | to_commit |
| `derived/route_overlap.parquet` | v2.1 | 2,320 | 7 | 0.06 | `86e6962534c6` | to_commit |
| `derived/signal_approaches.parquet` | v2.1 | 73 | 21 | 0.02 | `e42e79f0219a` | to_commit |

## historical_traffic_v1

Source: TransitIQ synthetic generator · licence: project output; no project licence file yet (road attributes derive from ODbL data) · type: synthetic · rebuild: `python scripts/prepare_data.py --version v1 --seed 42` · used by: archive

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `synthetic/candidate_paths.parquet` | v1 | 1,680 | 7 | 0.18 | `ec17af0729dd` | tracked |
| `synthetic/demand_events.parquet` | v1 | 6 | 7 | 4.6 KB | `f423e7aa9bf7` | tracked |
| `synthetic/demand_zones.parquet` | v1 | 26 | 18 | 0.01 | `88be8eb51dca` | tracked |
| `synthetic/historical_traffic.parquet` | v1 | 4,466,880 | 37 | 87.87 | `a725b8c653c4` | local_only_git_ignored |
| `synthetic/incidents.parquet` | v1 | 88 | 12 | 0.01 | `bf1c5b98ea9b` | tracked |
| `synthetic/network_state.parquet` | v1 | 8,640 | 12 | 0.41 | `86fc9a25bf1d` | tracked |
| `synthetic/od_demand.parquet` | v1 | 1,953,369 | 5 | 4.18 | `6f6024f3318d` | tracked |
| `synthetic/traffic_features.parquet` | v1 | 4,466,880 | 31 | 138.48 | `dbeaf9b04493` | local_only_git_ignored |
| `synthetic/traffic_targets.parquet` | v1 | 4,466,880 | 7 | 43.13 | `1e0f3c30f20e` | local_only_git_ignored |
| `synthetic/weather.parquet` | v1 | 8,640 | 2 | 0.07 | `2eaa4ba2df0f` | tracked |

## historical_traffic_v2

Source: TransitIQ synthetic generator · licence: project output; no project licence file yet (road attributes derive from ODbL data) · type: synthetic · rebuild: `python scripts/prepare_data.py --version v2 --seed 42` · used by: archive / comparison

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `synthetic/v2/candidate_paths.parquet` | v2 | 1,680 | 7 | 0.18 | `ec17af0729dd` | tracked |
| `synthetic/v2/demand_events.parquet` | v2 | 6 | 7 | 4.6 KB | `f423e7aa9bf7` | tracked |
| `synthetic/v2/demand_zones.parquet` | v2 | 26 | 18 | 0.01 | `88be8eb51dca` | tracked |
| `synthetic/v2/historical_traffic.parquet` | v2 | 4,466,880 | 49 | 129.39 | `2c0700a1d771` | local_only_git_ignored |
| `synthetic/v2/incidents.parquet` | v2 | 88 | 12 | 0.01 | `bf1c5b98ea9b` | tracked |
| `synthetic/v2/network_state.parquet` | v2 | 8,640 | 12 | 0.37 | `dd6fddcf9e1b` | tracked |
| `synthetic/v2/od_demand.parquet` | v2 | 1,261,974 | 5 | 3.16 | `302fb0dcbe22` | tracked |
| `synthetic/v2/road_attributes_v2.parquet` | v2 | 517 | 23 | 0.04 | `d6bb57ec3cd2` | tracked |
| `synthetic/v2/traffic_features.parquet` | v2 | 4,466,880 | 34 | 169.65 | `426b2b8f2d9c` | local_only_git_ignored |
| `synthetic/v2/traffic_targets.parquet` | v2 | 4,466,880 | 9 | 60.95 | `42ee645e80a0` | local_only_git_ignored |
| `synthetic/v2/weather.parquet` | v2 | 8,640 | 2 | 0.07 | `2eaa4ba2df0f` | tracked |

## historical_traffic_v2_1

Source: TransitIQ synthetic generator · licence: project output; no project licence file yet (road attributes derive from ODbL data) · type: synthetic · rebuild: `python scripts/prepare_data.py --version v2.1 --seed 42` · used by: application / ML / simulation

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `synthetic/v2_1/candidate_paths.parquet` | v2.1 | 1,680 | 7 | 0.18 | `ec17af0729dd` | to_commit |
| `synthetic/v2_1/demand_events.parquet` | v2.1 | 6 | 7 | 4.6 KB | `f423e7aa9bf7` | to_commit |
| `synthetic/v2_1/demand_zones.parquet` | v2.1 | 26 | 18 | 0.01 | `88be8eb51dca` | to_commit |
| `synthetic/v2_1/historical_traffic.parquet` | v2.1 | 4,466,880 | 49 | 128.96 | `c44de92e6a7e` | local_only_git_ignored |
| `synthetic/v2_1/incidents.parquet` | v2.1 | 88 | 12 | 0.01 | `bf1c5b98ea9b` | to_commit |
| `synthetic/v2_1/network_state.parquet` | v2.1 | 8,640 | 12 | 0.37 | `80b6df87e365` | to_commit |
| `synthetic/v2_1/od_demand.parquet` | v2.1 | 1,261,974 | 5 | 3.16 | `302fb0dcbe22` | to_commit |
| `synthetic/v2_1/road_attributes_v2.parquet` | v2.1 | 517 | 23 | 0.04 | `e12b593927b0` | to_commit |
| `synthetic/v2_1/signal_parameters.parquet` | v2.1 | 1,752 | 9 | 0.01 | `c6a4534eeae8` | to_commit |
| `synthetic/v2_1/traffic_features.parquet` | v2.1 | 4,466,880 | 34 | 169.15 | `d9fa265ba738` | local_only_git_ignored |
| `synthetic/v2_1/traffic_targets.parquet` | v2.1 | 4,466,880 | 9 | 60.89 | `e3c780b8839e` | local_only_git_ignored |
| `synthetic/v2_1/weather.parquet` | v2.1 | 8,640 | 2 | 0.07 | `2eaa4ba2df0f` | to_commit |

## pilot_results

Source: TransitIQ synthetic generator · licence: project output; no project licence file yet (road attributes derive from ODbL data) · type: synthetic · rebuild: `python scripts/prepare_scenarios.py` · used by: research analytics

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `scenarios/pilots/emergency_probe_pilot.parquet` | v2.1 | 50 | 22 | 0.02 | `ecab0712b210` | to_commit |
| `scenarios/pilots/emergency_probe_pilot_summary.json` | v2.1 |  |  | 0.7 KB | `b929006e40bc` | to_commit |
| `scenarios/pilots/network_impact_pilot_results.parquet` | v2.1 | 186,120 | 19 | 4.24 | `352b25e8633d` | to_commit |
| `scenarios/pilots/network_impact_pilot_summary.json` | v2.1 |  |  | 5.9 KB | `026feee739f7` | to_commit |

## raw_download

Source: OpenStreetMap contributors via OSMnx / Overpass · licence: ODbL 1.0 · type: observed · rebuild: `python scripts/download/download_supplementary.py` · used by: provenance

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `raw/supplementary/download_metadata.json` | shared |  |  | 3.2 KB | `feae4193eed3` | to_commit |
| `raw/supplementary/open_meteo_dhaka_2025_monsoon.json` | shared |  |  | 0.24 | `6004b9b5b0d1` | to_commit |
| `raw/supplementary/open_meteo_dhaka_2026_09.json` | shared |  |  | 0.05 | `2a1c5ea963cc` | to_commit |
| `raw/supplementary/osm_facilities.json` | shared |  |  | 0.16 | `1a07c695ac5d` | to_commit |
| `raw/supplementary/osm_restrictions.json` | shared |  |  | 0.01 | `9f65efa69ee2` | to_commit |
| `raw/supplementary/osm_signals.json` | shared |  |  | 0.01 | `c74b07fd9e21` | to_commit |

## road_network

Source: OpenStreetMap contributors via OSMnx / Overpass · licence: ODbL 1.0 · type: observed · rebuild: `python scripts/preprocessing/build_road_network.py` · used by: network / routing

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `processed/road_capacity.parquet` | shared | 14,981 | 21 | 0.38 | `00ed51f14d6d` | tracked |
| `processed/road_edges.parquet` | shared | 14,981 | 42 | 1.30 | `360f07ebdbdb` | tracked |
| `processed/road_nodes.parquet` | shared | 6,267 | 8 | 0.27 | `bd4797fd6425` | tracked |
| `processed/road_edges.geojson` | shared |  |  | 8.07 | `810f656c617c` | tracked |
| `processed/road_nodes.geojson` | shared |  |  | 1.61 | `4565d0c362c5` | tracked |
| `processed/sim_edges.geojson` | shared |  |  | 0.29 | `62aa0c8f2b45` | tracked |

## scenario_synthetic

Source: TransitIQ synthetic generator · licence: project output; no project licence file yet (road attributes derive from ODbL data) · type: synthetic · rebuild: `python scripts/prepare_scenarios.py --seed 42` · used by: emergency response

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `supplementary/emergency_requests.parquet` | v2.1 | 2,000 | 18 | 0.07 | `b7c10bfdb334` | to_commit |
| `supplementary/emergency_vehicle_profiles.json` | shared |  |  | 1.6 KB | `ba360dacc207` | to_commit |
| `scenarios/diversion_scenarios.parquet` | v2.1 | 80 | 18 | 0.02 | `71458f704069` | to_commit |
| `scenarios/emergency_priority_pairs.parquet` | v2.1 | 100 | 13 | 0.01 | `fab6d6279e16` | to_commit |
| `scenarios/incident_library.parquet` | v2.1 | 150 | 18 | 0.02 | `ba3fe92d0973` | to_commit |
| `scenarios/network_impact_pairs.parquet` | v2.1 | 70 | 17 | 0.02 | `22b4ea6cce27` | to_commit |
| `scenarios/adoption_profiles.json` | v2.1 |  |  | 0.9 KB | `70ba21c79748` | to_commit |
| `scenarios/peak_hour_profiles.json` | v2.1 |  |  | 7.4 KB | `7dd40322b654` | to_commit |
| `scenarios/result_schemas.json` | v2.1 |  |  | 1.1 KB | `32fb0b808131` | to_commit |
| `scenarios/scenario_catalog.json` | v2.1 |  |  | 0.03 | `a66decd6fee4` | to_commit |
| `scenarios/sensor_failure_profiles.json` | v2.1 |  |  | 8.0 KB | `c998e1400540` | to_commit |
| `scenarios/signal_plans.json` | v2.1 |  |  | 7.1 KB | `4a6748f479ff` | to_commit |
| `scenarios/special_events.json` | v2.1 |  |  | 2.7 KB | `c2a65208d077` | to_commit |
| `scenarios/weather_profiles.json` | v2.1 |  |  | 2.7 KB | `42c72728ba90` | to_commit |

## supplementary_real

Source: OpenStreetMap contributors via OSMnx / Overpass · licence: ODbL 1.0 · type: observed · rebuild: `python scripts/prepare_supplementary_data.py` · used by: emergency response

| File | Version | Rows | Cols | Size | SHA-256 (first 12) | Git |
|---|---|---|---|---|---|---|
| `supplementary/hospitals.geojson` | shared |  |  | 0.27 | `80ed6e9dca3b` | to_commit |
| `supplementary/hospitals.parquet` | shared | 250 | 32 | 0.04 | `1d3948600d74` | to_commit |
| `supplementary/emergency_facilities.geojson` | shared |  |  | 0.10 | `3132e8a7ed74` | to_commit |
| `supplementary/emergency_facilities.parquet` | shared | 95 | 33 | 0.03 | `3cbb476e8b75` | to_commit |
| `supplementary/turn_restrictions.parquet` | shared | 524 | 16 | 0.03 | `6b2e9789327e` | to_commit |
| `supplementary/traffic_signals.parquet` | shared | 79 | 21 | 0.02 | `a1ae563c1973` | to_commit |
| `supplementary/weather_dhaka_hourly.parquet` | shared | 4,392 | 11 | 0.06 | `dbffc97eea91` | to_commit |

## Memory and loading performance

Measured with `python scripts/diagnostics/measure_loading.py --version v2.1` on Python 3.12.10, Windows-11-10.0.26300-SP0. best of repeated warm reads (the 30-day read once); memory = pandas deep memory_usage of the loaded frame. Measured on an 8-core, 16 GB laptop after the simulation jobs had finished; an earlier run during simulation jobs took about twice as long.

| Load | Best time (s) | Memory (MB) | Rows |
|---|---|---|---|
| road_edges.parquet (all columns) | 0.009 | 8.3 | 14,981 |
| road_nodes.parquet | 0.004 | 0.6 | 6,267 |
| road_attributes_v2.parquet | 0.003 | 0.1 | 517 |
| candidate_paths.parquet | 0.004 | 1.4 | 1,680 |
| alternative_paths.parquet | 0.005 | 1.9 | 1,931 |
| hospitals.parquet | 0.005 | 0.1 | 250 |
| road_dependencies.parquet | 0.003 | 1.5 | 7,480 |
| historical_traffic, one day (row group), 10 columns | 0.015 | 10.2 | 148,896 |
| historical_traffic, 30 days, 10 columns | 0.181 | 306.3 | 4,466,880 |
| traffic_features, one day (row group), all columns | 0.020 | 20.8 | 148,896 |

Consequence for Phase 2: load the network, attributes, paths and derived tables at start-up; read traffic history by row group (one day = one row group) and only the columns needed, rather than the full 30-day table.

## Local-only files

These files exceed the 10 MB Git limit or are listed in `.gitignore`; rebuild them with the command in their row:

* `datasets/synthetic/historical_traffic.parquet` (87.9 MB): `python scripts/prepare_data.py --version v1 --seed 42`
* `datasets/synthetic/traffic_features.parquet` (138.5 MB): `python scripts/prepare_data.py --version v1 --seed 42`
* `datasets/synthetic/traffic_targets.parquet` (43.1 MB): `python scripts/prepare_data.py --version v1 --seed 42`
* `datasets/synthetic/v2/historical_traffic.parquet` (129.4 MB): `python scripts/prepare_data.py --version v2 --seed 42`
* `datasets/synthetic/v2/traffic_features.parquet` (169.7 MB): `python scripts/prepare_data.py --version v2 --seed 42`
* `datasets/synthetic/v2/traffic_targets.parquet` (60.9 MB): `python scripts/prepare_data.py --version v2 --seed 42`
* `datasets/synthetic/v2_1/historical_traffic.parquet` (129.0 MB): `python scripts/prepare_data.py --version v2.1 --seed 42`
* `datasets/synthetic/v2_1/traffic_features.parquet` (169.2 MB): `python scripts/prepare_data.py --version v2.1 --seed 42`
* `datasets/synthetic/v2_1/traffic_targets.parquet` (60.9 MB): `python scripts/prepare_data.py --version v2.1 --seed 42`
