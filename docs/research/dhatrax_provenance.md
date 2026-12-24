# DhaTraX provenance (Phase 1.6, brief §9)

Machine-readable record: `datasets/manifests/dhatrax_manifest.json`.
Measurement recomputation: `datasets/calibration/dhatrax_measurement_verification.json`, produced by
`scripts/diagnostics/phase16_data_audits.py`.
The Zenodo API response was cached on 2026-12-24 at `datasets/raw/external/dhatrax/zenodo_record_22157752.json`.

## 1. Identity: one dataset, one record

| field | value (from the Zenodo record) |
|---|---|
| title | DhaTraX |
| version | 1.0 |
| DOI | 10.5281/zenodo.22157752 (concept DOI 10.5281/zenodo.22157751) |
| creators | Protim Roy, Arnob; Enam, Annesha |
| published | 2026-09 (Zenodo; created 16 Sep 2026, metadata modified 3 Dec 2026) |
| licence | CC BY 4.0 (access: open) |
| content | processed vehicle trajectories from fixed CCTV cameras at three Dhaka approaches (site codes BM, BS, INT): ByteTrack track IDs, predicted classes, normalised image coordinates, site-specific metric ground-plane coordinates from homographies, frame-timing files with PTS repair flags. CSV only; no videos or images of people |
| acknowledgement | "The original CCTV recordings used to develop DhakaTrax were obtained from the Dhaka Traffic Signal Project." |

**Naming.** The record title is "DhaTraX". The acknowledgement spells it "DhakaTrax", and the raw archive is named "DhaTrxOutput".
These are spellings used inside the same record, not separate datasets.

**Authors.** Earlier TransitIQ documents wrote "A. P. Roy, A. Enam". The record lists the family name "Protim Roy" with the given
name "Arnob", and "Enam, Annesha". Phase 1.6 documents use the record's form.

**`Traffic_Analysis.zip`** is a file of the same record (6,765,847 bytes, MD5 f4615022…). It is not a separate publication.
The 5-minute aggregates inside it were produced by the dataset authors' aggregation pipeline v1.1.0 (`aggregation_run_summary.json`).
Its paths point to the authors' own machine.
- The pipeline is not published as code, so TransitIQ recomputed the published measures from the crossing events and intervals (section 3).
- The pipeline's `calibration_validated` flag is `false`.

## 2. Files and integrity

| file in the record | size | Zenodo MD5 | local status |
|---|---|---|---|
| Traffic_Analysis.zip | 6.8 MB | f4615022d818376794545cfde571fbb3 | downloaded, **byte-identical**, committed (CC BY 4.0, with attribution) |
| world_transform_summary.csv | 26 kB | 9cae9ad2eef86f76c0a1db8f993b1274 | committed. Git stores it with LF; after restoring CRLF its MD5 equals Zenodo's |
| BM_realXY.zip / BS_realXY.zip / INT_realXY.zip | 0.44–0.55 GB each | listed in the manifest | not downloaded (not needed for aggregates; too large for Git) |
| DhaTrxOutput_raw.zip | 1.1 GB | listed | not downloaded |
| Homography.zip | 5 MB | listed | not downloaded (contains sample image frames) |

Local transformation scripts:
- `scripts/download/download_external.py`: download and checksum
- `scripts/diagnostics/dhatrax_analysis.py`: Phase 1.5 reference statistics
- `scripts/diagnostics/phase16_data_audits.py`: Phase 1.6 verification

## 3. What is observed and what is derived

| quantity | status | definition |
|---|---|---|
| vehicle crossings of the counting line, class, time | observed (CV detection + tracking) | 69,083 crossings. No track crosses more than once. 13,841 crossings fall within 0.2 s of the previous crossing at the same site: either side-by-side vehicles or possible duplicates, which cannot be told apart without the videos |
| flow | derived by the authors, **re-verified** | vehicles of all classes crossing one approach (one direction, all lanes) per hour = count × 3600 / observed seconds. Recomputation matches exactly |
| density | derived by the authors | mean number of tracked vehicles inside the measurement zone (moving and stopped) / zone length |
| space-mean speed | derived (q / k), **re-verified** | median over 386 complete 07–19 intervals = 5.95 km/h. Pooled Σq/Σk = 6.01 km/h |
| spot speed | derived by the authors | per-vehicle speed over a 1 s window at the line (time-mean, excludes queued vehicles). Median of interval medians = 11.40 km/h |
| PCU flow | derived by TransitIQ (comparison only) | RHD PCU values (secondary copy). Median 1,914 PCU/h |
| approach width, lane equivalents | derived by TransitIQ | measurement-zone width from the ground-plane coordinates: BM 10.8 m, BS 8.0 m, INT 10.1 m. That is about 2.3–3.6 lane equivalents at 3.0–3.5 m per lane |

## 4. Observation context

| site | date (from the record's files) | expansion of the code |
|---|---|---|
| BM | 2026-04-20 | Bangla Motors (per the record) |
| BS | 2026-04-06 | not expanded in the record |
| INT | 2026-04-19 | not expanded in the record |

- Camera coordinates are not published, so the three approaches cannot be matched to specific TransitIQ road IDs. Comparisons therefore use a set of *comparable* simulated approaches: signal-controlled trunk or primary edges of at least 40 m (Phase 1.5 definition).
- All three sites are signal-controlled intersection approaches recorded in the daytime on three single days. There is no night coverage, no weekend coverage and no repeated days.

## 5. Implications for TransitIQ

1. DhaTraX is a legitimate, openly licensed observation of Dhaka approach traffic, with a clear chain from record to file to recomputed measure. It is the only calibration reference.
2. Its flow describes an entire multi-lane approach of 2.3–3.6 lane equivalents, not one lane. Its speed is a zone space-mean speed that includes stopped vehicles. TransitIQ compares like with like: q/k space-mean speed against the simulated travel-time speed, and approach flow against the outflow of comparable approach edges (see `docs/audits/traffic_measurement_verification.md`).
3. All targets come from 3 approaches on 3 days, so **no independent holdout exists** (Issue 10). Phase 1.6 uses a leave-one-site-out sensitivity analysis instead (`docs/final_calibration_report.md`).
