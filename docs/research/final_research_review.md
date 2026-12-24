# Final research review (Phase 1.6)

Consolidated research behind the TransitIQ datasets and the Phase 2+ design. It extends
`docs/research/traffic_calibration_sources.md` (Phase 1.5 calibration sources), which stays authoritative for the
parameters it lists. Nothing here contradicts it.

**Verification rules.**
- Every entry was checked on 2026-12-24, either by fetching the page or by finding its bibliographic record (DOI, journal, volume and pages) in at least one independent index (publisher, RePEc/IDEAS, TRID, doi.org).
- "Record verified" means the bibliographic facts were confirmed but the full text was not read. In that case only the widely documented core result is stated.
- Sources that could not be retrieved are listed as such and are not used for any parameter.
- No result, statistic or parameter is attributed to a source unless that source shows it.

## 1. Sources from the Phase 1.6 brief

| # | URL | Retrieval (2026-12-24) | Verified content | Used for |
|---|---|---|---|---|
| B1 | https://sumo.dlr.de/docs/ | read | "SUMO User Documentation", DLR Institute of Transportation Systems et al., EPL 2.0. Open-source microscopic, continuous, intermodal simulator. Citation: Alvarez Lopez et al., "Microscopic Traffic Simulation using SUMO", IEEE ITSC 2018 | context: possible Phase 3+ microsimulation cross-check; not used for parameters |
| B2 | https://sumo.dlr.de/docs/Demand/Dynamic_User_Assignment.html | read | duaIterate. Gawron update with default beta 0.3 and a default 900 s aggregation interval. Logit route choice. Default 50 iterations. Convergence by relative std of mean travel time. Up to 5 alternatives per vehicle. System-optimum option via marginal cost (`--marginal-cost`). DOIs 10.52825/scp.v3i.119 and 10.1080/23249935.2023.2257805 | coordinated strategies D–F (marginal-cost option); 5 alternatives per OD in `alternative_paths` matches the SUMO default |
| B3 | https://www.sciencedirect.com/science/article/pii/S037722172100552X | **HTTP 403**; not identified by search | — | not used |
| B4 | https://ops.fhwa.dot.gov/publications/fhwahop18036/fhwahop18036.pdf | **HTTP 500**. Search results show HTML chapters under `/fhwahop18036/` next to the 2019 update of Traffic Analysis Toolbox Vol. III | title not confirmed from the document itself | not used for parameters |
| B5 | https://ops.fhwa.dot.gov/trafficanalysistools/tat_vol4/app_n.htm | **HTTP 500**. The FHWA table of contents (search result) shows Vol. IV Appendix N = "Emergency Vehicle Operation" (CORSIM guidelines) | appendix content not read | context only |
| B6 | https://www.fhwa.dot.gov/publications/research/operations/its/06095/06095.pdf | **HTTP 500**; report number not confirmed by search | — | not used |
| B7 | https://zenodo.org/records/22157752 | read | "DhaTraX" v1.0, Protim Roy, Arnob and Enam, Annesha. Zenodo, Sept 2026, CC BY 4.0, DOI 10.5281/zenodo.22157752. Processed CCTV trajectories at 3 Dhaka sites (BM, BS, INT); includes `Traffic_Analysis.zip` | calibration reference (see `docs/research/dhatrax_provenance.md`) |
| B8 | https://www.sciencedirect.com/science/article/pii/S0965856499000506 | **HTTP 403**; the PII maps to DOI 10.1016/S0965-8564(99)00050-6 (Transportation Research Part A) but the title was not found | — | not used |
| B9 | https://osmnx.readthedocs.io/en/stable/user-reference.html | read (partly) | OSMnx 2.2.0 user reference: nearest-node search (k-d tree when projected, ball tree when unprojected), great-circle lengths | network build (Phase 1) and the haversine snapping in `build_supplementary.py` |
| B10 | https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.TimeSeriesSplit.html | read (partly) | Time-series CV with growing training sets and a `gap` parameter that drops samples between train and test | supports the chronological split with a 6-interval gap (`split_manifest.json`) |
| B11 | https://www.openstreetmap.org/copyright | read | ODbL. Credit "OpenStreetMap contributors". Share-alike for distributed adapted databases | licence of all OSM-derived tables |
| B12 | https://open-meteo.com/en/docs/historical-weather-api and /en/licence | read and searched | Historical API sources: ECMWF IFS 9 km, ERA5 0.25°, ERA5-Land 0.1°; default "best match". Data licence CC BY 4.0, attribution required ("Weather data by Open-Meteo.com"). Citation Zippenfenig (2023), DOI 10.5281/zenodo.7970649 | `weather_dhaka_hourly.parquet` (a model grid, not a rain gauge) |

## 2. Topic review (20 topics)

Each topic gives:
- the verified source or sources
- method and main finding
- relevance to Dhaka and to TransitIQ
- limitations
- the corresponding implementation decision

### 1. System-optimal traffic assignment
- **Wardrop, J. G. (1952).** "Some theoretical aspects of road traffic research." *Proc. ICE* 1(3), 325–362. DOI [10.1680/ipeds.1952.11259](https://doi.org/10.1680/ipeds.1952.11259). Record verified; a full-text copy is hosted by IRISA.
  - Defines the user-equilibrium and system-optimum principles.
  - The TRID abstract also notes his treatment of signal delay and capacity.
- **Decision.**
  - The coordinated strategies (D, E and F) target total system travel time (TSTT).
  - A (shortest distance) and B (current fastest time) are the uncoordinated, user-optimal-type references.
  - `network_impact_pairs` measures ΔTSTT so that they can be compared.

### 2. Dynamic traffic assignment (DTA)
- **Peeta, S., Ziliaskopoulos, A. K. (2001).** "Foundations of dynamic traffic assignment: the past, the present and the future." *Networks and Spatial Economics* 1(3), 233–265. DOI [10.1023/A:1012827724856](https://doi.org/10.1023/A:1012827724856). Record verified.
  - Review of analytical and simulation-based DTA.
- **SUMO duaIterate (B2).** An iterative simulation-based equilibrium with a logit route choice.
- **TransitIQ today.** The V2 engine uses an en-route logit split on lagged travel times (`queue_model.split_demand`). This is a one-shot, information-lagged DTA, not an equilibrium.
- **Decision.** Document V2 / V2.1 as "dynamic network loading with lagged-information route choice", not as a DUE. Equilibrium iteration is a Phase 3+ option.

### 3. Marginal congestion cost
- **Vickrey, W. S. (1969).** "Congestion theory and transport investment." *American Economic Review* 59(2).
  - Journal, year and issue were confirmed in secondary sources.
  - The page range was not verified, and JSTOR was not opened.
  - Introduces the bottleneck model of peak congestion and the case for efficiency (marginal-cost) pricing.
- **Decision.**
  - The coordinated strategies (D–F) estimate the marginal cost of adding a cohort to a route as the change in TSTT.
  - The pilot in `datasets/scenarios/pilots/` measures exactly this difference for fixed diversion shares.
- No pricing is modelled.

### 4. Coordinated route recommendations
- **Roughgarden, T., Tardos, É. (2002).** "How bad is selfish routing?" *J. ACM* 49(2), 236–259. DOI [10.1145/506147.506153](https://doi.org/10.1145/506147.506153). Record verified.
  - With affine latencies, selfish routing costs at most 4/3 of the optimum.
  - With general latencies it is bounded by the optimum cost of routing twice the demand.
- **Decision.**
  - The value of coordinated recommendations (strategies D–F) is measured against the uncoordinated references (A/B) with identical demand, at adoption levels of 0–100 % (`adoption_profiles.json`).
  - The pilot shows that diverting 100 % of an affected path set can raise TSTT. This is the overshoot that coordination must avoid.

### 5. Fairness-aware routing
- **Jahn, O., Möhring, R. H., Schulz, A. S., Stier-Moses, N. E. (2005).** "System-optimal routing of traffic flows with user constraints in networks with congestion." *Operations Research* 53(4), 600–616. DOI [10.1287/opre.1040.0197](https://doi.org/10.1287/opre.1040.0197). Record verified.
  - Constrained system optimum: no user is assigned a route much longer than the shortest. This bounds unfairness.
- **Decision.**
  - Every alternative in `alternative_paths` is bounded at 1.5 × the free-flow shortest time (`detour_ratio`).
  - Strategy F (predictive coordinated routing with fairness constraints) reports the P95 and maximum detour next to TSTT.

### 6. Traffic diversion and secondary congestion
- **Daganzo, C. F. (1995).** "The cell transmission model, part II: network traffic." *Transportation Research Part B* 29(2), 79–93.
  - The working-paper version, "The Cell Transmission Model: Network Traffic" (UC Berkeley ITS, UCB-ITS-PWP-94-12, August 1994), was verified.
  - The journal volume and pages were not re-verified in this phase.
  - Merges, diverges and queue spillback across junctions.
- **Decision.** `road_dependencies` separates structural upstream / downstream dependencies from historical correlation. `network_impact_pairs` measures the indirect impact class: hop distance ≤ 3, shared bottlenecks, spillback.

### 7. Incident impact propagation
- **Daganzo, C. F. (1994).** "The cell transmission model: a dynamic representation of highway traffic consistent with the hydrodynamic theory." *Transportation Research Part B* 28(4), 269–287. DOI [10.1016/0191-2615(94)90002-7](https://doi.org/10.1016/0191-2615(94)90002-7). Record verified.
  - Queues form, propagate upstream and dissipate in a discretised kinematic-wave model.
- **Decision.**
  - The V2 spatial-queue engine propagates queues by storage spillback (no backward wave speed).
  - Incident recovery is measured in `bottlenecks.incident_recovery_min_mean` and in the pilots' `recovery_minutes_after_incident_end`.

### 8. Emergency vehicle priority
- **FHWA Traffic Signal Timing Manual (FHWA-HOP-08-024),** P. Koonce et al., June 2008, ch. 9 ([chapter page](https://ops.fhwa.dot.gov/publications/fhwahop08024/chapter9.htm)). Record and chapter structure verified. The manual is archived and superseded by the Signal Timing Manual, 2nd ed.
  - Distinguishes **preemption** (normal operation is transferred to a special control mode; MUTCD definition) from **priority** (existing phases are shortened or extended).
- **Decision.**
  - `signal_plans.json` SP14 is a hypothetical preemption; SP15 is a hypothetical green wave.
  - `docs/research/emergency_priority_methodology.md` uses the same preemption / priority distinction.
  - Simulation only; no real infrastructure.

### 9. Emergency route selection
- **No peer-reviewed Dhaka-specific source was verified in this phase.**
- **Decision.** Destinations are selected by the fastest free-flow network time among network-accessible OSM hospitals, never by straight-line distance alone (brief §11.1). This is a routing rule, not a statement about hospital availability or suitability.

### 10. Simulated traffic signal priority
- **FHWA Traffic Analysis Toolbox Vol. IV,** Appendix N "Emergency Vehicle Operation" (CORSIM). Only the title was verified (B5).
- **Decision.**
  - The fluid model cannot represent a single vehicle's interaction with a signal.
  - Phase 1.6 therefore runs only a passive probe.
  - The "hypothetical signal priority bound" removes signal delay on the probe's approaches and is labelled an upper bound. It is not an evaluated policy.

### 11. Traffic signal delay modelling
- **Webster, F. V. (1958).** Road Research Technical Paper No. 39, HMSO. The paper number and its role are verified (Webster & Cobbe 1966, TP 56; Allsop 1971). The exact title and imprint were not confirmed from a catalogue.
  - Uniform delay d1 = 0.5 C (1 − g/C)² / (1 − x g/C).
  - Optimum cycle (1.5 L + 5) / (1 − Y).
- **Little, J. D. C. (1961).** "A proof for the queuing formula L = λW." *Operations Research* 9(3), 383–387. DOI [10.1287/opre.9.3.383](https://doi.org/10.1287/opre.9.3.383). Record verified.
- **Decision.**
  - V2 uses Webster d1 as the prior delay and Little's law for the reported travel time.
  - The night TOD plans in V2.1 follow the Webster optimum-cycle logic: at low flow ratios the optimum is short.
  - The Little's-law travel time is checked against FIFO traversal times (`phase16_ttcheck_summary.json`).

### 12. Dhaka traffic calibration
- **DhaTraX (B7).**
- **DHUTS Final Report (JICA 2010), ch. 23.** Already verified in Phase 1.5: cycles ≈ 190 s (New Market) and ≈ 285 s (Gulshan-2), counter-clockwise single-phase operation.
- No newer accessible signal-timing or journey-speed dataset was found.
  - BUET, DTCA and RHD publications were searched for in Phase 1.5 (see `traffic_calibration_sources.md` §2).
  - Their usable content was the RHD PCU table (secondary copy) and DHUTS.
- **Decision.**
  - Calibration targets are unchanged.
  - No independent Dhaka holdout exists. This is documented as Issue 10.

### 13. Mixed vehicle effects
- **Chandra, S., Kumar, U. (2003).** "Effect of lane width on capacity under mixed traffic conditions in India." *J. Transp. Eng.* 129(2), 155–160. DOI [10.1061/(ASCE)0733-947X(2003)129:2(155)](https://doi.org/10.1061/(ASCE)0733-947X(2003)129:2(155)). Record verified.
  - PCU estimated from vehicle area and speed relative to a car, using 10 two-lane road sections in India.
- **Decision.**
  - Saturation flow stays in mixed vehicles per hour per lane: about 1 PCU per average DhaTraX vehicle.
  - Lane equivalents are computed from approach width (3.0–3.5 m per lane), because Dhaka traffic does not keep to lanes (`dhatrax_measurement_verification.json`).

### 14. Traffic saturation flow
- **Webster (1958), as above.** The Highway Capacity Manual base saturation flow of about 1,800–1,900 pc/h/ln is already cited in Phase 1.5.
- **Decision.**
  - Unchanged: 1,500–2,000 veh/h/ln by class.
  - The flow-gap audit shows that the comparable-approach capacity, not the saturation flow, caps the simulated flow.

### 15. Passenger car equivalents
- **Chandra & Kumar (2003)** and the **RHD Geometric Design Standards** PCU values (secondary copy, Phase 1.5).
- **Decision.** The DhaTraX flow is also expressed in PCU, for comparison only (`dhatrax_measurement_verification.json`). The model remains vehicle-based.

### 16. Time-dependent demand patterns
- **No observed Dhaka hourly OD profile was found.**
- **Decision.**
  - The demand profile remains an assumed shape (config `demand.weekday_hourly_profile`).
  - Peak-hour profiles P01–P10 are relative variants of it and are labelled assumptions.

### 17. Traffic forecast evaluation
- **Hyndman, R. J., Koehler, A. B. (2006).** "Another look at measures of forecast accuracy." *International Journal of Forecasting* 22(4), 679–688. DOI [10.1016/j.ijforecast.2006.03.001](https://doi.org/10.1016/j.ijforecast.2006.03.001). Record verified.
  - Many accuracy measures can be infinite, undefined or misleading. MASE is proposed as the standard for comparing across series.
- **scikit-learn TimeSeriesSplit (B10).**
- **Decision.**
  - Baselines report MAE and RMSE in km/h (no MAPE, because speeds near zero make it unstable).
  - Persistence is the scaling reference for a MASE-type comparison in Phase 4.
  - The split is chronological with gaps.

### 18. Predictive congestion warnings
- **No single standard definition was verified.**
- **Decision.**
  - Event definition with hysteresis: enter after 2 intervals at Warning or worse; exit after 2 intervals with a speed ratio ≥ 0.35.
  - The measured switch reduction is in `congestion_events_summary.json`.
  - Alert metrics: precision, recall, false alarm and missed-event rates, lead time and duplicates (`congestion_alert_methodology.md`).

### 19. Missing sensor observations
- **FHWA Traffic Detector Handbook, 3rd ed., Vol. I (FHWA-HRT-06-108),** May 2006. Record verified (search result for the chapter on sensor applications).
- **Decision.**
  - Missingness is kept explicit: NaN, `is_observation_missing` and `observation_age_intervals`. Values are not imputed with future data.
  - Failure templates SF01–SF24 degrade only the observable columns.

### 20. Scenario-based simulation validation
- **Dowling, R., Skabardonis, A., Alexiadis, V. (2004).** *Traffic Analysis Toolbox Vol. III: Guidelines for Applying Traffic Microsimulation Modeling Software*, FHWA-HRT-04-040. Record verified (TRID). An FHWA 2019 update exists.
  - Seven-step process, including calibration and hypothesis testing of alternatives.
  - The GEH acceptance thresholds are reported by TxDOT's summary (GEH < 5 for at least 85 % of links); this was not read in the FHWA original.
- **Decision.**
  - Scenario pairs use identical seeds, demand, incidents and initial state, so that differences come from the intervention.
  - Multiple seeds (42–44) are used for confirmation.
  - GEH is not applied, because DhaTraX gives only 3 approaches with no link-count set.

## 3. Searched, nothing usable found
- Observed signal timing for Dhaka at night, and real-time adaptive timing.
- Dhaka hourly origin–destination demand.
- Emergency vehicle travel times or dispatch records for Dhaka. None are public, and patient or operational data must not be collected.
- An independent second Dhaka trajectory or count dataset that could serve as a calibration holdout.
