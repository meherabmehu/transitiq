# Dataset Sources and Suitability

Access date: 2026-12-24. Classification legend: **Directly usable**, **Usable after preprocessing**, **Contextual research**, **Calibration**, **Unsuitable for prediction**, **Unavailable / restricted**.

## 1. Data actually used

| Dataset | Provider / licence | What we use | Local path | In Git | Classification |
|---|---|---|---|---|---|
| OpenStreetMap drive network, 6 km x 6 km box centred at 23.7772 N, 90.3800 E | © OpenStreetMap contributors, **ODbL 1.0**, via Overpass API / OSMnx 2.2.0 | Geometry, topology, highway class, oneway, lanes, maxspeed, access, surface, bridge | `datasets/raw/osm/dhaka_network.graphml` | Yes (6.8 MB) | Directly usable (real geographic) |
| OSM land-use and POI features (residential/commercial/retail/industrial land use, offices, schools, universities, hospitals, bus/rail stations, malls) | ODbL 1.0 | Counts per synthetic demand zone (proxy for trip production and attraction) | `datasets/raw/osm/dhaka_landuse_pois.geojson` | Yes | Usable after preprocessing |
| **DhaTraX** v1.0, Zenodo [10.5281/zenodo.22157752](https://doi.org/10.5281/zenodo.22157752) | A. Protim Roy, A. Enam, **CC BY 4.0** | Aggregated 5-min speed/flow/density at sites BM (Bangla Motors), BS, INT (April 2026) for free-flow speed plausibility and demand-level calibration | `datasets/raw/external/dhatrax/` | Zip (6.8 MB) and QC summary yes; extracted CSVs local only | Calibration (real observed) |

**Required attribution (displayed in README and UI footer):**
"Map data © OpenStreetMap contributors (ODbL). Traffic calibration data: DhaTraX, Protim Roy & Enam (2026), Zenodo, CC BY 4.0."

## 2. Candidate datasets investigated

| Candidate | Verified facts | Suitability | Downloaded? | Reason |
|---|---|---|---|---|
| Bangladeshi Traffic Flow Dataset, Mendeley Data [h8bfgtdp2r v4](https://data.mendeley.com/datasets/h8bfgtdp2r/4) (DOI 10.17632/h8bfgtdp2r.4; v6 is the latest) | Authors Islam, Rashid, Das, Hasan; issued 2024-09-12 (v4); CC BY 4.0; **23,678 annotated images** from footbridge video at Shapla Chattar, Arambag, Bashabo, Abul Hotel; five time intervals on one weekday; Roboflow annotations; companion paper TFP-BD, *Data in Brief* 59 (2025) 111398 | **Unsuitable for prediction**; contextual research | No | Images contain no road-level travel-time histories; sites (Motijheel/Basabo area) lie outside the study area; large image download would not contribute to the core implementation |
| DhaTraX raw trajectories (`BM/BS/INT_realXY.zip`, 0.44-0.55 GB each; `DhaTrxOutput_raw.zip` 1.1 GB) | Same record as above | Calibration (future) | No | Aggregates are sufficient for Phase 1; raw trajectories could support link-speed calibration later (P2) |
| Google Maps / commercial traffic layers (used in arXiv 2011.02359 for Dhaka) | Proprietary | **Unavailable / restricted** | No | Terms of service prohibit scraping; explicitly excluded by competition rules and project policy |
| JICA / DTCA Revised Strategic Transport Plan (2016 final report) | Public PDF reports | Contextual research; possible OD calibration | No (linked) | No machine-readable OD tables extracted within Phase 1 |
| Geofabrik Bangladesh extract ([page](https://download.geofabrik.de/asia/bangladesh.html)) | Daily OSM extracts, ODbL | Fallback for network download | No | Overpass succeeded; Geofabrik is the documented fallback when Overpass is unavailable |
| World Bank / Bangladesh open data portals, Kaggle, Figshare | Searched; no openly licensed road-segment speed or volume time series for the study area were found | Unavailable | No | - |
| GPS taxi data used in Dhaka studies (arXiv 2308.08501) | Data availability not confirmed / on request | Unavailable | No | - |

## 3. Retrieval methods and reproducibility

| Step | Command | Notes |
|---|---|---|
| OSM network + POIs | `python scripts/download/download_osm_network.py` | Uses the OSMnx cache (`datasets/raw/osm/cache/`, gitignored), retries with exponential backoff, skips if the GraphML exists (`--force` to refresh). Overpass usage stays within fair-use guidance (two queries). |
| DhaTraX aggregates | `python scripts/download/download_external.py` | Downloads only the 6.8 MB aggregate archive plus the QC CSV, verifies SHA-256 (recorded in `datasets/validation/dataset_manifest.json`), extracts safely. |
| Everything | `python scripts/prepare_data.py --seed 42` | Restartable; `--offline` uses cached files only. |

**Fallback if Overpass is unavailable:** download `bangladesh-latest.osm.pbf` from Geofabrik, clip to the bounding box with `osmium extract -b 90.349,23.746,90.413,23.809`, and load with `osmnx.graph_from_xml`. This path is documented but was not needed, so it is untested.

## 4. Real versus synthetic

| Class | Files |
|---|---|
| Real observed traffic | DhaTraX aggregates (calibration only) |
| Real geographic | OSM network, nodes, edge geometries, POIs |
| Derived / estimated | lanes (22 % imputed in the simulation subnetwork), free-flow speed, capacity, storage, demand-zone weights |
| Synthetic | historical traffic, OD demand, incidents, weather, network state, features and targets, scenario smoke runs |

No synthetic value is presented anywhere as an observed Dhaka measurement.

## 5. Phase 1.5 additions

| Source | Use | In Git | Classification |
|---|---|---|---|
| DhaTraX v1.0 aggregates (same record as §1) | Re-analysed as space-mean speed q/k, flow and density at comparable approaches; site, hourly and period statistics | derived aggregates only: `datasets/calibration/dhatrax_*.{json,csv}` (CC BY 4.0, attribution kept) | Calibration (real observed, 3 approaches) |
| DHUTS Final Report ch. 23 (JICA 2010), [PDF](https://openjicareport.jica.go.jp/pdf/11996774_11.pdf) | Signal cycle range (~190 s and ~285 s), single-phase operation | No (linked) | Research-derived parameter |
| RHD Geometric Design Standards PCU table (secondary copy) | Average PCU of the DhaTraX mix | No | Research-derived (secondary) |
| OSM `highway=traffic_signals` node tags (same OSM extract) | Signalized approaches | via `road_nodes.parquet` | Real geographic |

Full source assessment: `docs/research/traffic_calibration_sources.md`. No new raw dataset was downloaded in Phase 1.5. No
commercial traffic layer was used.

## 6. Phase 1.6 additions

All files were retrieved on 24 December 2026 with `python scripts/download/download_supplementary.py`. Queries, endpoints,
retrieval times, OSM base timestamps and SHA-256 checksums are in `datasets/raw/supplementary/download_metadata.json`.

| Source | Query / window | Use | In Git | Classification |
|---|---|---|---|---|
| OSM via Overpass API, `amenity`/`healthcare` = hospital, clinic; `amenity` = fire_station, police; `emergency=ambulance_station` (472 elements) | bounding box 23.74-23.815 N, 90.345-90.425 E | `datasets/supplementary/hospitals.*` (250 hospitals, 234 named, 90 network accessible), `emergency_facilities.*` (66 police, 19 hospital-type, 10 fire stations) | yes (ODbL, attribution kept) | Real geographic data, volunteer-mapped, not verified on the ground |
| OSM via Overpass API, `type=restriction*` relations (25 elements) plus edge-level rules from the cached graph | same box | `turn_restrictions.parquet`: 499 edge-level rules (419 on simulated edges), 25 turn relations (1 mapped to the simulated network, 8 to the full network only, 16 unresolved) | yes | Real geographic data |
| OSM via Overpass API, `highway=traffic_signals` and `crossing=traffic_signals` nodes (79 elements) | same box | `traffic_signals.parquet`; 34 match a simulated junction within 30 m (18 clusters) | yes | Real geographic data (signal location only, no timing) |
| Open-Meteo Historical Weather API (ERA5-based reanalysis), point 23.77 N 90.38 E, hourly precipitation, rain, weather code, temperature | September 2026 and 1 June-31 October 2025 | `weather_dhaka_hourly.parquet` (4,392 rows; September 2026 total 214.4 mm) and `datasets/scenarios/weather_profiles.json` | yes (CC BY 4.0, "Weather data by Open-Meteo.com") | Real reanalysis (modelled, not a rain gauge) |

Not found or not used: open Dhaka signal timing plans, ambulance operating rules, segment-level speed histories, incident
logs and OD matrices. Emergency vehicle profiles (`emergency_vehicle_profiles.json`) and `emergency_requests.parquet` are
simulation assumptions and synthetic requests, labelled as such in the files.
