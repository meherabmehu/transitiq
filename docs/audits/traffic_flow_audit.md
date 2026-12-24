# Traffic flow audit (Issue 01)

**Reported gap.** DhaTraX approach flow median 1,776 veh/h against 264 veh/h on the comparable simulated edges in V2, about 85 % lower.

**Conclusion.** The comparison is valid as a comparison of **whole-approach, one-direction, all-class vehicle flow**, and the gap is real: the comparable simulated approaches carry about 15 % of the observed flow. Part of the gap is definitional (mixed-class vehicles against average vehicles, and three of Dhaka's busiest approaches against every comparable approach of the study area). The rest is caused by **low simulated demand on those approaches**, not by too little capacity. The simulated approaches are as slow as the observed ones (median 7.5 against 5.95 km/h) because of fixed-time red time, not because of queues of comparable size. Simulated traffic was **not** changed to force agreement: adding the demand needed to close the gap gridlocks the network elsewhere ([final_calibration_report.md §4](../final_calibration_report.md)).

Sources: `datasets/validation/v2/phase16_audits.json` and `datasets/validation/v2_1/phase16_audits.json` (field `flow_audit`), `datasets/calibration/dhatrax_measurement_verification.json`, `scripts/diagnostics/phase16_data_audits.py`. Measurement definitions: [traffic_measurement_verification.md](traffic_measurement_verification.md).

## Matched comparison

| Measure | DhaTraX (07-19 h, 386 intervals) | V2 (comparable edges, weekday 07-19 h) | V2.1 |
|---|---|---|---|
| Comparable units | 3 approaches, 1 day each | 41 directed edges, 22 weekdays | same |
| Space-mean speed, median | 5.95 km/h | 7.5 km/h | 7.5 km/h |
| Approach flow, median | 1,776 veh/h (IQR 1,407-2,205) | 267 veh/h | 267 veh/h |
| Approach flow, P90 | - | 596 veh/h | 596 veh/h |
| Busiest approach, median flow | 2,488 veh/h (BM) | 672 veh/h | 672 veh/h |
| Flow per lane (equivalent) | 448-808 veh/h per lane equivalent | 88 veh/h per lane | 88 veh/h per lane |
| Approach capacity | not measured | median 1,680 veh/h, max 3,673 | same |
| Volume / capacity | not measured (approaches near saturation at green) | about 0.16 at the median | same |

The flow of the comparable edges is the same in V2 and V2.1 to within 0.1 %, because V2.1 changes only the night signal plan.

## Checklist

| Check (brief) | Finding |
|---|---|
| Per-lane against whole-approach counts | DhaTraX counts the whole approach (all lanes, one direction). The simulation flow is also per directed edge, i.e. per approach. Per lane: 88 veh/h simulated against 448-808 observed per lane equivalent |
| Direction-specific against combined flow | Both are one direction |
| Camera measurement boundaries | Counting line inside the camera zone, upstream of the stop line. The simulated flow is the outflow of the approach edge, i.e. the stop-line discharge. In 5-minute aggregates the two are equal up to the queue change within the zone |
| Vehicle classes | DhaTraX counts all classes; 27-34 % are motorcycles. 1,776 veh/h equals 1,914 pcu/h. The simulation's average vehicle is closer to 1 PCU, so in PCU terms the gap is about 7 % larger |
| 5-minute against hourly conversion | Both use count × 12 per 5-minute interval; incomplete DhaTraX intervals are excluded |
| Unique vehicle counting | No DhaTraX track crosses the counting line twice. 20 % of crossings follow the previous one within 0.2 s, which is consistent with side-by-side lanes and signal platoons; a tracker identity switch cannot be ruled out from the published aggregates |
| Multiple detections of the same vehicle | As above |
| Flow across parallel edges | The comparable set is directed edges; none of the 41 has a parallel edge between the same nodes (OSM edge key 0) |
| Approach geometry | The observed zones are 8.0-10.8 m wide (2.3-3.6 lane equivalents). The comparable simulated edges have 2-6 lanes (median 3) from OSM `lanes` or the class default |
| Signalized location selection | DhaTraX sites are three major signalized approaches chosen by the data authors. The simulated set is every controlled trunk/primary approach of at least 40 m, of which 22 approaches (9 junctions) are at OSM-tagged signals and the others inferred ([final_data_quality_audit.md](final_data_quality_audit.md)) |
| Road classification | Trunk and primary (and their links) on both sides |
| Observation weighting | DhaTraX: median over intervals, pooled over sites. Simulation: median over edge-intervals with outflow above 0.5 veh per 5 min |
| Demand concentration | 10.4 % of all edge inflow passes the comparable edges. The synthetic OD model spreads demand over 26 zones by POI weights, so it does not concentrate traffic on the few corridors that DhaTraX observed |
| Road capacity estimates | Median 1,680 veh/h; 73 % of comparable edges have a capacity below 1,776 veh/h. Capacity would limit some approaches, but at 16 % utilisation it is not the binding limit |
| Network boundary behaviour | Gateway zones load at most their loading capacity; at demand 0.5 the origin waiting stays near zero (`network_state.parquet`), so the boundary does not throttle the flow |

## Why the speed matches while the flow does not

With a 240 s cycle and a green share of 0.23, an approach vehicle waits on average (1 − 0.23)² × 240 / 2 ≈ 71 s even with no queue. On a typical 100-200 m approach this alone brings the space-mean speed down to 6-9 km/h. So the V2 approach speed matches DhaTraX at low volume. In DhaTraX the same speed occurs at about six times the volume, probably with longer major-road green shares and queues that discharge over several cycles. Neither the real signal plans nor turning counts are available to model this.

## Consequences

* Absolute flows are not calibrated and must not be presented as Dhaka flows. The UI and reports show flows relative to capacity.
* The calibration score is dominated by the flow term, so a higher score difference between versions mostly reflects flow, not speed.
* The forecasting and routing experiments test relative effects (strategy against strategy on the same synthetic network), which do not require the absolute flow level.
* What would close the gap: observed signal plans for the major junctions, turning counts or more count sites, and an OD matrix. All are listed as data requirements in [../phase_2_readiness.md](../phase_2_readiness.md).
