# Traffic calibration sources (Phase 1.5)

Access date: 2026-12-24. Each entry states what was actually read and how the value is used. The **class** column follows
`config/data_pipeline_v2.yaml`:

- observed: measured in the field
- research-derived: taken from a published study or standard
- estimated: derived here from other values
- experimental assumption: a modelling choice, tested by sensitivity runs

## 1. Sources used for parameters

| # | source | what was read | values used | class | how it is used |
|---|---|---|---|---|---|
| 1 | **DhaTraX v1.0**, A. P. Roy, A. Enam, Zenodo, [10.5281/zenodo.22157752](https://doi.org/10.5281/zenodo.22157752), CC BY 4.0 | record metadata; `Traffic_Analysis.zip` aggregates (5-min flow, density, spot speed; crossing events) | pooled 07–19 space-mean speed 5.95 km/h (IQR 4.58–8.02), flow 1,776 veh/h (IQR 1,407–2,205), density 325 veh/km; class mix | observed (3 approaches, 3 days) | calibration targets; see `docs/audits/dhatrax_verification.md` |
| 2 | **DHUTS Final Report, ch. 23 "Public Experiment"**, JICA Study Team, 2010 ([PDF](https://openjicareport.jica.go.jp/pdf/11996774_11.pdf)) | full chapter text (extracted with pypdf) | New Market: cycle ≈ 190 s (188 AM / 190 PM), 4,800 / 6,850 pcu/h through the intersection. Gulshan-2: cycle ≈ 285 s (286 / 283), 3,500 / 4,500 pcu/h. "counter clock-wise single phase operation"; the study simulated 180 s alternatives. Survey 1–3 March 2010 | research-derived (old, two intersections) | `cycle_s = 180` (lower end, also the study's proposed value); single approach per phase with phase order by bearing; sensitivity 120–240 s |
| 3 | DHUTS simulated corridor speeds (same chapter) | tables of simulated travel speed | 2.0–7.6 km/h on the simulated intersection corridors | model output, not observed | context only; not a calibration target |
| 4 | Bangladesh Roads and Highways Department, *Geometric Design Standards* (2000 draft), PCU table, as reproduced in a secondary poster on Scribd; original not accessed | PCU values | truck / bus 3.0, car 1.0, auto-rickshaw 0.75, motorcycle 0.75, bicycle 0.5, cycle-rickshaw 2.0 | research-derived (secondary copy) | estimated average PCU of the DhaTraX mix ≈ 0.95 per vehicle (see §3); simulated vehicles are treated as average mixed vehicles ≈ 1 PCU |
| 5 | Highway Capacity Manual-type signal formulas (Webster uniform delay d1 = 0.5 C (1 − g/C)² ÷ (1 − x g/C); saturation flow × lanes × g/C) | standard textbook relations | — | research-derived (method) | V2 capacity of signalized approaches; d1 is used only to split the reported delay, while the dynamics use the explicit cycle |
| 6 | MATSim stuck-time concept (vehicles blocked longer than a stuck time are forced into the next link) | general model description | — | method | V2 stuck forcing after 3 min (aggregated, limited to 30 % of discharge) in place of V1's vehicle deletion |

## 2. Sources consulted for context (no parameter taken)

| source | finding | why not used directly |
|---|---|---|
| DTCA portal (dtca.portal.gov.bd), citing DHUTS 2010 | citywide average speed 15.1 km/h | secondary citation; citywide average over all modes and roads, not comparable with signalized-approach space-mean speeds |
| DHUTS bus survey, as cited on the DTCA portal | bus cruising speed 14.4 km/h peak, 17.7 km/h off-peak | secondary; bus-only |
| ADB technical assistance TOR (project 54451-001) | AM-peak speed of 6.4 km/h quoted | could not be traced to a primary measurement; unverified |
| IATSS Research (2004), PCE estimation method for mixed traffic (DOAJ) | methodology for passenger-car equivalents in heterogeneous traffic | method only; no Dhaka-specific values adopted |
| IUBAT paper on PCU at signalized intersections in Dhaka (iubat.edu PDF) | PCU values vary with approach width and composition | site-specific values; used only to justify the ±25 % capacity uncertainty band |
| Hoque & Imran (2007), modified Webster method, *Journal of Civil Engineering (IEB)* 35(2) | Webster adapted to Dhaka mixed traffic | supports using Webster-type relations; no parameter taken |
| Hadiuzzaman et al., *Canadian Journal of Transportation* (non-lane-based saturation flow) | saturation flow in non-lane-based mixed traffic depends on approach width rather than lane count | flagged as a structural limitation of lane-based saturation flow; approach widths are not available in OSM |
| arXiv 2510.16622; TCI Thai journal 261278 | recent mixed-traffic signal and speed studies | not Dhaka-specific or not peer reviewed; context only |

No commercial map traffic layer was scraped. No Google Maps traffic data are used.

## 3. Derived estimates

**Average PCU of the observed mix** (estimated). The DhaTraX class shares are car 28–36 %, motorcycle 27–34 %, CNG 15–27 %,
bus 3–6 % and rickshaw 0.3–10 %. Applying the RHD values (car 1.0, motorcycle and CNG 0.75, bus 3.0, rickshaw 2.0) to
mid-range shares gives about 0.9–1.0 PCU per vehicle. The DhaTraX vehicle counts and the simulated "vehicles" (≈ 1 PCU) can
therefore be compared, with a unit uncertainty of about ±20 %. A full multi-class model is deferred
(`docs/dataset_limitations.md`).

**Saturation flow** (estimated). The values are 1,800 veh/h/lane for primary, 1,900 for trunk, 1,700 for secondary and 1,500
by default. These are HCM-type base values without local calibration, and their uncertainty band is ±25 %. Lane-based values
understate non-lane-based discharge on wide approaches (Hadiuzzaman et al.). This is the most uncertain parameter, and the
calibration tests it with ±10 % scaling.

## 4. Values deliberately not used

- The Phase 1 comparison value of 11.4 km/h is a median *spot* speed. It excludes stopped vehicles and is not comparable with
  simulated experienced speeds (`docs/audits/dhatrax_verification.md` §3).
- News-reported citywide speeds of 5–7 km/h were not used. They come from secondary reporting with unknown methods.
- Phase 1 already recorded the RSTP 2016 trip totals. They are not re-used for the demand level, because the simulation window
  is a small cut-out and the trips crossing it are not reported.
