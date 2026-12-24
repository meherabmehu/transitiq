# Dhaka real-time traffic data availability review

Reviewed on 24 December 2026 for the TransitIQ Phase 2B backend. The review looked for machine-readable current speed, travel-time or incident feeds that could support independent validation of the Dhaka city network.

## Findings

| Source | Available material | Suitability for TransitIQ |
|---|---|---|
| Dhaka Bypass Expressway public feeds | Corridor status JSON, traffic-history CSV, monthly traffic CSV and an advisories calendar are listed. The operator says current corridor conditions are not being measured yet, camera pictures are samples, sample rows do not describe real conditions, and reuse terms have not been published. The corridor is the partial Vogra–Purbachal bypass, outside the Dhaka city study network. | Do not ingest as real-time validation data. No current measured traffic is available and reuse terms are unpublished. |
| TomTom Traffic APIs | TomTom documents current traffic flow and incidents, with an evaluation API that has limited geographic coverage. | Potential licensed provider, but Dhaka coverage and account credentials are not established in this workspace. No authenticated data was available for collection. |
| Mapbox Traffic Data | Mapbox describes live and typical speeds as a commercial data service and directs customers to request area-specific coverage information. | Potential licensed provider. Dhaka coverage and access are unverified, and there is no credential in the workspace. |
| Google public traffic layer | A separate research repository describes extracting Google's public map traffic layer. | Not adopted. It is not a documented, licensed machine-readable feed for this project, and another project's extraction does not grant reuse permission. |
| DhaTraX | Existing project provenance covers three signalized approaches and a small April 2026 observation sample. | Real historical measurement used for calibration context, not a live feed or network-wide holdout. |

## Decision for the backend

No live traffic collector was added. The only newly located public feed is explicitly not reporting measured live traffic and has unpublished reuse terms. Vendor APIs require coverage confirmation and credentials that are not configured. The production API therefore continues to label V2.1 traffic as synthetic. No vendor, map-tile or camera data was scraped or stored.

## Reproducible source review

- Dhaka Bypass open-data disclosure: `https://dhakabypass.com/en/disclosures/open-data`
- Dhaka Bypass current traffic report: `https://dhakabypass.com/en/disclosures/reports`
- TomTom Intermediate Traffic API: `https://docs.tomtom.com/intermediate-traffic-service/documentation/introduction`
- Mapbox Traffic Data: `https://www.mapbox.com/traffic-data`
- Existing DhaTraX provenance: `docs/research/dhatrax_provenance.md`
