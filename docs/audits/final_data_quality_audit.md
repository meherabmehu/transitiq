# Final data quality audit (Phase 1.6)

Covers junction connectors (Issue 06), signal classification (Issue 07), feature availability (Issue 05), reproducibility (Issue 11), repository consistency (Issue 12), and the quality of the new supplementary and derived datasets. Other issues have their own audits: trip accounting (04) [trip_accounting_reconciliation.md](trip_accounting_reconciliation.md), flow (01) [traffic_flow_audit.md](traffic_flow_audit.md), temporal variation (02) [temporal_variation_audit.md](temporal_variation_audit.md), measurement and holdout (01, 10) [traffic_measurement_verification.md](traffic_measurement_verification.md), demand, timestep and travel time (03, 08, 09) [../final_calibration_report.md](../final_calibration_report.md).

Machine-readable sources: `datasets/validation/{v2,v2_1}/phase16_audits.json`, `datasets/supplementary/supplementary_summary.json`, `datasets/derived/derived_network_summary.json`, `datasets/validation/v2_1/{leakage_report,baseline_metrics}.json`.

## 1. Junction connectors (Issue 06)

| Check | Finding |
|---|---|
| Count and length | 180 of 517 simulated edges are under 25 m inside a junction cluster: 1.9-25.0 m, median 13.9 m |
| Physical interpretation | The internal links of a multi-node junction as mapped in OSM (dual carriageways meeting, slip lanes); not roads in their own right |
| Connectivity | Kept in the graph: removing them would disconnect the junction clusters. 99.5 % of the 1,680 candidate paths use at least one connector, and connectors are 26.4 % of candidate-path edges |
| Transfer timing | Free-flow running time, never zero; crossed within the substep of the upstream discharge |
| Signal delay placement | None on the connector. Signal delay is applied on the approach edge entering the cluster |
| Storage | Zero: a connector cannot hold a queue, so spillback passes through it to the upstream approach |
| Movement constraints | 772 movements at simulated junctions: 337 road → road, 134 road → connector, 135 connector → road, 166 connector → connector. One movement is prohibited by an OSM restriction |
| Zero-cost shortcuts | None: every connector has a positive free-flow time and no connector skips a signal approach |
| Artificial cycles | 48 directed cycles of at most 6 edges consist only of connectors (U-turn loops inside clusters). Candidate and alternative paths are loopless, so the simulation never sends traffic round them; a future router must keep paths loopless and treat U-turns as movements |
| Turn restrictions | Only 1 OSM turn relation maps to the simulated network; connectors carry no restriction of their own |
| Use as prediction roads | Connector rows are present in `historical_traffic` and `traffic_features` with `is_junction_connector = True` for continuity. They are **excluded** from the baselines, the leakage checks, the congestion events and every evaluation subset |

## 2. Traffic signals (Issue 07)

The numbers 22 and 51 are **directed approach edges**, not signal installations.

| Level | OSM-tagged | Inferred | Total |
|---|---|---|---|
| Controlled approach edges | 22 | 51 | 73 |
| Junction clusters (physical intersections) | 9 | 21 | 30 |
| Timing plans | assumed (240 s day, 90 s night in V2.1) | assumed | all assumed |

Cross-check with the 79 signal nodes downloaded from OSM in Phase 1.6 (75 junction signals, 4 pedestrian-crossing signals):

* 16 lie on simulated network nodes; 34 lie within 30 m of a simulated junction, covering 18 clusters.
* All 9 OSM-signalized clusters of the model have such a match (as expected, since they were classified from the same tags).
* 3 of the 21 inferred clusters have an OSM signal within 30 m; **18 inferred clusters have none**. They may be unsignalized in reality (police-controlled or priority junctions are common in Dhaka) or signalized but unmapped. Their inference comes from topology (major-road crossings), not from evidence of a signal.
* 6 clusters with an OSM signal within 30 m are **not** controlled in the model. They are candidates for misclassification, or the signal belongs to a nearby node outside the cluster.

Consequence: treat every inferred signal and every timing as an assumption; the signal priority corridor (E3) must report which approaches are inferred. The classification was not changed in V2.1, so that V2 and V2.1 stay comparable; a revision is listed in [../phase_2_readiness.md](../phase_2_readiness.md) as optional data work.

## 3. Restrictions and movements

* 499 edge-level rules (one-way and access) map to `road_id`s: 419 on simulated edges, 80 only on the full network.
* 25 OSM turn-restriction relations: 1 on the simulated network, 8 on the full network only, 16 unresolved (12 use a way outside the network, 2 have no matching edge end, 2 have multiple via members). The unresolved ones are kept with the reason.
* 6 of 1,931 alternative paths use a movement prohibited by a mapped restriction. All 6 are candidate paths of the traffic generator (the simulated drivers use them); they are flagged in `alternative_paths.parquet` (`restriction_status`) and must be skipped by a router. Added alternatives are searched only among legal paths.
* Correction made during the final test run: the penalty-method search used each zone's representative node instead of the endpoints of the OD's candidate paths, so 22 "alternatives" connected different nodes (for example a 30 m, 1-edge route next to 2 km routes) and 15 used prohibited turns. The search now uses the candidate paths' own endpoints (every OD has exactly one start and one end node) and rejects illegal paths; the routes fell from 2,212 to 1,931 and the single-route ODs rose from 22 to 69. A test now checks that every route connects its OD's endpoints.

## 4. Supplementary data quality

| Dataset | Rows | Quality notes |
|---|---|---|
| Hospitals and clinics | 250 | OSM features; 90 network-accessible (snap ≤ 500 m to a routable node and an access leg ≤ 2 km to the simulated network). No capacity, bed or service data is invented; `emergency_service_status` comes from the OSM `emergency` tag and is unverified |
| Emergency facilities | 95 | 66 police, 19 hospitals tagged `emergency=yes`, 10 fire stations |
| Traffic signals | 79 | see §2 |
| Weather | 4,392 hourly rows | Open-Meteo archive (September 2026, and June-October 2025 as a monsoon reference), 214.4 mm in September 2026. Context only: never used as a traffic observation |

## 5. Derived network data quality

| Dataset | Rows | Checks |
|---|---|---|
| Road adjacency | 1,544 | every pair shares a node; connectors flagged |
| Road dependencies | 7,480 | 6,710 structural (within 3 hops, up- and downstream), 770 historical correlations of slot-adjusted deviations, training period only (median 0.33 for adjacent roads). Correlation is labelled as **non-causal** |
| Alternative paths | 1,931 over 650 OD pairs (1,680 generator candidates + 251 penalty-method alternatives) | contiguous (0 broken), same endpoints per OD, detour 1.0-1.6, Jaccard overlap ≤ 0.8; 69 OD pairs have a single route |
| Route overlap | 2,320 | overlap in [0, 1] (length ratio from unrounded route lengths) |
| OD connectivity | 3,569 | zone → zone 650, zone → hospital 2,339, fire station → zone 130, fire station → hospital 450; none unreachable at baseline; 3,146 pairs can be cut by some single closure |
| Road criticality | 517 | 130 edges disconnect at least one OD pair when closed |
| Bottlenecks | 1,506 | road and junction-cluster level, training-period-only rows flagged `ml_safe` |
| Congestion events | 2,909 | hysteresis reduces level switching by 97.4 %; median duration 50 min; 0.55 % associated with incidents |

## 6. Feature availability (Issue 05)

`python scripts/diagnostics/ml_readiness.py --version v2.1` (and `v2`) documents all 34 feature columns (0 undocumented) and
freezes two sets: **operational** (28 features, `datasets/manifests/operational_features.json`) and the **simulator upper
bound** (31 features: plus `queue_vehicles`, `capacity_utilization`, `downstream_queue_mean`). Details:
[ml/feature_inventory.md](../ml/feature_inventory.md), [ml/ml_dataset_readiness.md](../ml/ml_dataset_readiness.md).

| Check | Result |
|---|---|
| Leakage checks (12, measured on data) | V2 and V2.1: 11 pass, 1 handled by exclusion (ground-truth columns kept out of the operational set) |
| Rolling-window check | first run failed because of the check (float64 recomputation at a tolerance below float32 resolution); corrected, 100 % trailing, 0.05 % centred; pass rule unchanged |
| Instant incident knowledge | optimistic: no detection delay is modelled |
| Baselines (V2.1 test, 15 min MAE) | persistence 1.671, same-slot history at the target time 0.858, road average 1.716 km/h |
| Same-slot baseline definition | corrected: the earlier version used the slot of t for t + h (renamed `same_slot_history_current_time`, kept for comparison) |
| New finding: signal-cycle aliasing | 5-min means contain a periodic share of red time (dip at 1,200 s for the 240 s cycle and 900 s for 90 s); signal phases repeat daily, which inflates historical baselines. Logged as Issue 13 |

Conclusion: the ML tables are structurally ready and leakage-checked; synthetic accuracy must not be presented as
real-world accuracy.

## 7. Reproducibility (Issue 11)

The complete 30-day V2 dataset was regenerated on 24 December 2026 into a scratch folder outside the repository and compared
file by file with the stored dataset (`python scripts/diagnostics/compare_regeneration.py`, result
`datasets/validation/v2/reproducibility_30day.json`):

```
python scripts/generation/generate_traffic.py --version v2 --seed 42 --days 30 --output-dir <scratch>   # 2,205.9 s
python scripts/preprocessing/build_features.py --version v2 --data-dir <scratch>
python scripts/diagnostics/compare_regeneration.py --version v2 --regenerated <scratch>
```

| Check | Result |
|---|---|
| Byte-identical (SHA-256) to the stored file | **13 of 14 files**: `historical_traffic` (4,466,880 rows), `od_demand`, `network_state`, `candidate_paths`, `demand_zones`, `demand_events`, `incidents`, `weather`, `road_attributes_v2`, `traffic_features`, `traffic_targets`, `split_manifest.json`, `generation_config.json` |
| SHA-256 equal to the committed `dataset_manifest.json` | the same 13 files |
| Schema, numerical and statistical comparison | not needed: byte identity implies all three (the script falls back to them only when bytes differ) |
| `generation_metadata.json` | differs only in `command` (the `--output-dir` argument), `generated_utc` and `runtime_s`; equal otherwise |
| Not regenerated | `data_dictionary.json`, `dataset_manifest.json` (documentation of the files above) |

Conclusion: V2 is fully reproducible from the seed and the configuration on this machine; Issue 11 is resolved. The check does
not prove identity across numpy or pyarrow builds or operating systems (see [reproducibility.md](../reproducibility.md)); the
environment is pinned in `requirements-lock.txt`. The run took 2,205.9 s because other jobs ran at the same time.

## 8. Repository consistency (Issue 12)

Checked on 24 December 2026 after `git fetch`: local `HEAD` = `origin/main` = `7b648b4` ("adding the phase 1.5 completion report"), the commit reported at the end of Phase 1.5. No later commits exist on the remote, so no work had to be preserved or merged. Phase 1.6 work is committed on top of `7b648b4` in new commits; no history was rewritten.
