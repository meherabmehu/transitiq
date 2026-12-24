# TransitIQ Datasets

**Real vs synthetic:** road geometry and POIs are real OpenStreetMap data, and DhaTraX is real third-party traffic data used only for calibration. **Every traffic flow, speed, queue, incident and demand value under `synthetic/` is simulated.** None of it is a real traffic measurement.

Full schemas are in [docs/data_dictionary.md](../docs/data_dictionary.md), sources and licences in [docs/dataset_sources.md](../docs/dataset_sources.md), and checksums in [validation/dataset_manifest.json](validation/dataset_manifest.json).

## Layout

| Folder | Content | Classification | In Git |
|---|---|---|---|
| `raw/osm/` | `dhaka_network.graphml` (6,267 nodes, 14,981 directed edges), `dhaka_landuse_pois.geojson` (1,346 POIs), `download_metadata.json` | Real (OSM, ODbL) | Yes (the Overpass `cache/` is not) |
| `raw/external/dhatrax/` | `Traffic_Analysis.zip` (DhaTraX v1.0, CC BY 4.0) and `world_transform_summary.csv` | Real third-party observations | Zip: yes. Extracted `Traffic_Analysis/`: no (rebuilt from the zip) |
| `processed/` | `road_edges` / `road_nodes` (parquet + geojson), `sim_edges.geojson`, `road_capacity.parquet`, `road_network_metadata.json` | Real geometry + estimated attributes | Yes |
| `synthetic/` | `historical_traffic` (4,466,880 rows x 37), `od_demand`, `network_state`, `incidents`, `weather`, `demand_zones`, `demand_events`, `candidate_paths`, `traffic_features` (x 31), `traffic_targets` (x 7), `split_manifest.json`, `generation_metadata.json` | Synthetic / derived | Yes, except `historical_traffic`, `traffic_features` and `traffic_targets` (92-145 MB each, rebuilt from seed 42) |
| `samples/` | Small CSV samples of every main table and 8 scenario samples | Synthetic / derived | Yes |
| `validation/` | `quality_report.md`, check JSONs, hourly and road-type profiles, figures, `demand_calibration.json`, `dataset_manifest.json` | Reports | Yes |

Scenario definitions (S01-S12) live in [`../simulation/scenarios/`](../simulation/scenarios/).

## Rebuild

From the repository root, with the virtual environment active:

```bash
python scripts/prepare_data.py --seed 42                 # full pipeline: download (cached) -> process -> generate -> features -> scenarios -> manifest -> validate
python scripts/prepare_data.py --seed 42 --offline       # reuse the downloaded raw files, no network access
python scripts/prepare_data.py --validate-only           # re-run the 49 validation checks only
```

The 30-day traffic generation takes about 5 minutes on a laptop; the whole pipeline (features, scenario smoke runs, validation) takes longer. The same seed reproduces identical data; checksums for the local-only files are in the manifest, so a rebuild can be verified.

## Attribution

* Road data © OpenStreetMap contributors, available under the Open Database License (ODbL 1.0), https://www.openstreetmap.org/copyright. The processed files are a derived database under the same licence.
* DhaTraX: A. Protim Roy and A. Enam (2026), Zenodo, https://doi.org/10.5281/zenodo.22157752, CC BY 4.0.
