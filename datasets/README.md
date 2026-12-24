# TransitIQ Datasets

**Real vs synthetic:** road geometry, POIs, hospitals, emergency facilities, restrictions and signal nodes are real
OpenStreetMap data. DhaTraX is real third-party traffic data, used only as a calibration reference. Open-Meteo weather is
real reanalysis-based data, used only for scenario rain profiles. **Every traffic flow, speed, queue, incident, demand and
emergency-request value under `synthetic/` and `scenarios/` is simulated.** None of it is a real traffic measurement.

Three dataset versions exist. The recommended one is named in [dataset_registry.json](dataset_registry.json):

- **V1** (Phase 1) is in `synthetic/`. It is unchanged and reproducible.
- **V2** (Phase 1.5) is in `synthetic/v2/`. Corrected and calibrated queue model. Unchanged in Phase 1.6.
- **V2.1** (Phase 1.6) is in `synthetic/v2_1/` and is the **recommended** version: the V2 engine and calibration plus
  assumed time-of-day signal plans.

The differences are in [docs/dataset_v1_vs_v2.md](../docs/dataset_v1_vs_v2.md) and [docs/dataset_v1_v2_v2_1_comparison.md](../docs/dataset_v1_v2_v2_1_comparison.md); every file is listed in [docs/final_dataset_inventory.md](../docs/final_dataset_inventory.md). Full schemas are in
[docs/data_dictionary.md](../docs/data_dictionary.md), and sources and licences in
[docs/dataset_sources.md](../docs/dataset_sources.md). Checksums are in
[validation/dataset_manifest.json](validation/dataset_manifest.json) (V1),
[manifests/v1_baseline_manifest.json](manifests/v1_baseline_manifest.json) (the V1 record taken at the start of Phase
1.5) and [synthetic/v2/dataset_manifest.json](synthetic/v2/dataset_manifest.json) (V2), [synthetic/v2_1/dataset_manifest.json](synthetic/v2_1/dataset_manifest.json) (V2.1) and
[manifests/complete_dataset_manifest.json](manifests/complete_dataset_manifest.json) (every dataset file, Phase 1.6).

## Layout

| Folder | Content | Classification | In Git |
|---|---|---|---|
| `raw/osm/` | `dhaka_network.graphml` (6,267 nodes, 14,981 directed edges), `dhaka_landuse_pois.geojson` (1,346 POIs), `download_metadata.json` | Real (OSM, ODbL) | Yes (the Overpass `cache/` is not) |
| `raw/external/dhatrax/` | `Traffic_Analysis.zip` (DhaTraX v1.0, CC BY 4.0) and `world_transform_summary.csv` | Real third-party observations | Zip: yes. Extracted `Traffic_Analysis/`: no (rebuilt from the zip) |
| `processed/` | `road_edges` / `road_nodes` (parquet + geojson), `sim_edges.geojson`, `road_capacity.parquet`, `road_network_metadata.json` | Real geometry + estimated attributes | Yes |
| `synthetic/` | **V1**: `historical_traffic` (4,466,880 rows × 37), `od_demand`, `network_state`, `incidents`, `weather`, `demand_zones`, `demand_events`, `candidate_paths`, `traffic_features` (× 31), `traffic_targets` (× 7), `split_manifest.json`, `generation_metadata.json` | Synthetic / derived | Yes, except `historical_traffic`, `traffic_features` and `traffic_targets` (92–145 MB each) |
| `synthetic/v2/` | **V2**: the same tables, with `historical_traffic` at 4,466,880 × 49 (adds ground-truth and delay columns), `traffic_features` (× 34), `traffic_targets` (× 9), plus `road_attributes_v2.parquet` (control type, V2 capacity, connector flag), `generation_config.json` (config + SHA-256), `data_dictionary.json`, `dataset_manifest.json` | Synthetic / derived | Yes, except `historical_traffic` (130 MB), `traffic_features` (170 MB) and `traffic_targets` (61 MB) |
| `synthetic/v2_1/` | **V2.1**: the V2 tables plus `signal_parameters.parquet` (timing per approach and hour) | Synthetic / derived | Yes, except `historical_traffic`, `traffic_features` and `traffic_targets` |
| `raw/supplementary/` | Cached Overpass and Open-Meteo responses with `download_metadata.json` | Real (OSM ODbL; Open-Meteo CC BY 4.0) | Yes |
| `supplementary/` | `hospitals`, `emergency_facilities` (parquet + geojson), `turn_restrictions`, `traffic_signals`, `weather_dhaka_hourly`, `emergency_requests`, `emergency_vehicle_profiles.json`, `supplementary_summary.json` | Real (mapped) / synthetic (requests, profiles) | Yes |
| `derived/` | `road_adjacency`, `road_dependencies`, `road_criticality`, `alternative_paths`, `route_overlap`, `od_connectivity`, `bottlenecks`, `intersection_movements`, `signal_approaches`, `hospital_access_mapping`, `congestion_events`, `congestion_event_targets`, summaries | Derived | Yes, except files over 10 MB (listed in `.gitignore`) |
| `scenarios/` | `scenario_catalog.json` (S01-S20), `incident_library`, `diversion_scenarios`, `network_impact_pairs`, `emergency_priority_pairs`, profile JSONs, `result_schemas.json`, `pilots/` | Synthetic | Yes |
| `samples/`, `samples/v2/`, `samples/phase16/` | Small CSV samples of the main tables (V1 also has 8 scenario samples) | Synthetic / derived | Yes |
| `validation/` | V1: `quality_report.md`, check JSONs, profiles, figures, `demand_calibration.json`, `dataset_manifest.json` | Reports | Yes |
| `validation/v1/` | Phase 1.5 independent audit of V1: integrity, schema, statistics, leakage, network and demand audits | Reports | Yes |
| `validation/v2/` | V2: `quality_report.md` (47 checks); traffic, feature, target and split validation; integrity, schema and statistics; leakage audit; `test_results.txt`; Phase 1.6 audits and baselines | Reports | Yes |
| `validation/v2_1/` | V2.1: `quality_report.md` (47 checks), validation JSONs, `phase16_audits.json`, `leakage_report.json`, `baseline_metrics.json`, `test_results.txt` | Reports | Yes |
| `calibration/` | `dhatrax_{summary.json,hourly.csv,site_statistics.csv}` (OBSERVED reference statistics), `experiments/` (gridlock, calibration and ablation runs), `selected/selected_configuration.json`, `comparisons/` (V1 vs V2 metrics and charts) | Derived from real observations / simulated experiments | Yes |
| `manifests/` | `v1_baseline_manifest.json` (V1 record), `dhatrax_manifest.json`, `complete_dataset_manifest.json`, `feature_inventory.json`, `operational_features.json`, `simulator_features.json` | Reports | Yes |
| `dataset_registry.json` | Recommended version, paths, configurations, manifests, schema versions, limitations, validation summary | Report | Yes |

Phase 1 scenario definitions (S01–S12) are in [`../simulation/scenarios/`](../simulation/scenarios/); the Phase 1.6 catalog S01–S20 is in [`scenarios/scenario_catalog.json`](scenarios/scenario_catalog.json) ([docs/scenario_catalog.md](../docs/scenario_catalog.md)).

## Rebuild

From the repository root, with the virtual environment active:

```bash
python scripts/prepare_phase_1_6.py --seed 42 --offline        # all Phase 1.6 outputs (V2.1, supplementary, derived, scenarios, ML readiness, registry)
python scripts/prepare_data.py --version v2.1 --seed 42            # V2.1 only (about 45-55 min)
python scripts/prepare_data.py --version v2 --seed 42              # V2: generate -> features -> manifest -> validate (about 20 min)
python scripts/prepare_data.py --version v1 --seed 42              # V1 (default): download (cached) -> process -> generate -> features -> scenarios -> manifest -> validate
python scripts/prepare_data.py --version v1 --seed 42 --offline    # V1 reusing the downloaded raw files, no network access
python scripts/prepare_data.py --version v2 --validate-only        # re-run the 47 V2 checks only (v1: the 49 V1 checks)
python scripts/diagnostics/record_v1_baseline.py --check           # verify the V1 files against their recorded checksums
```

- Stages whose outputs already exist are skipped. Use `--force` to regenerate them.
- Traffic generation takes 905 s for V2 and 289 s for V1 (recorded on a laptop).
- The same seed reproduces identical data. The V2 validator regenerates day 1 and compares it with the stored table.
- The checksums of the local-only files are in the manifests, so a rebuild can be verified.

## Attribution

* Road data © OpenStreetMap contributors, available under the Open Database License (ODbL 1.0), https://www.openstreetmap.org/copyright. The processed files are a derived database under the same licence.
* DhaTraX: A. Protim Roy and A. Enam (2026), Zenodo, https://doi.org/10.5281/zenodo.22157752, CC BY 4.0.
* Weather data by Open-Meteo.com, CC BY 4.0.
