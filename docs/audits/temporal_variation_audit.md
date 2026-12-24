# Temporal variation audit (Issue 02)

**Question.** Phase 1.5 reported that the signal-controlled approaches in V2 were as slow at night (speed ratio 0.17) as at the peak (0.15-0.16), and that hour features had a global correlation near zero with the speed target. Does the 240 s fixed signal cycle dominate the dynamics, and how much time-of-day variation does each road actually have?

**Answer.** Yes: in V2 the fixed cycle dominates the controlled approaches, which have almost no within-road variation by hour (2.4 % of variance). V2.1 adds time-of-day signal plans. On the same roads the hour-within-road share becomes 18.6 %, night speeds are about twice the peak speeds, and 85 % of controlled roads are at least 10 % slower at the peak than at night. **Daytime variation stays weak**: in both versions the peak and midday speeds of a road are almost equal (median ratio 1.00 on controlled and 0.998 on other roads), because the daytime plan is fixed and most uncontrolled edges run near free flow at demand 0.5.

Source: `datasets/validation/{v2,v2_1}/phase16_audits.json`, field `temporal_audit`, computed by `scripts/diagnostics/phase16_data_audits.py` on the **true** (simulator) speed ratio, true speed / free-flow speed, so that observation noise and missing values do not blur the result. Junction connectors are excluded (337 roads remain: 73 signal-controlled approaches, 264 uncontrolled and midblock edges). 30 days × 288 intervals.

## Variance decomposition

Total variance of the speed ratio split into: between roads (road means), hour-of-day within road (road × hour × day-type means minus road means), and residual (interval-to-interval variation). This controls for road identity, so it answers the question that a global correlation cannot.

| Group | Version | Between roads | Hour within road | Residual |
|---|---|---|---|---|
| All non-connector roads (337) | V2 | 95.4 % | 1.5 % | 3.1 % |
| | V2.1 | 93.7 % | **3.5 %** | 2.8 % |
| Signal-controlled approaches (73) | V2 | 84.8 % | 2.4 % | 12.8 % |
| | V2.1 | 72.9 % | **18.6 %** | 8.5 % |
| Uncontrolled and midblock (264) | V2 | 92.2 % | 3.1 % | 4.8 % |
| | V2.1 | 92.7 % | 3.2 % | 4.1 % |

Most of the variance is between roads (a road's class, length and control type). This is why a global correlation of hour features with speed is near zero: hour effects are small relative to road differences, not absent.

## Conditional profiles and ratios

Weekday mean speed ratio by hour (all non-connector roads):

| Hour | 0 | 3 | 6 | 7 | 8 | 9 | 12 | 15 | 17 | 18 | 19 | 21 | 22 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V2 | 0.680 | 0.677 | 0.675 | 0.669 | 0.661 | 0.660 | 0.669 | 0.672 | 0.664 | 0.661 | 0.658 | 0.670 | 0.678 |
| V2.1 | 0.715 | 0.711 | 0.700 | 0.668 | 0.661 | 0.660 | 0.669 | 0.672 | 0.664 | 0.661 | 0.658 | 0.697 | 0.715 |

Signal-controlled approaches only:

| Hour | 0 | 3 | 6 | 7 | 8 | 9 | 12 | 15 | 17 | 18 | 19 | 21 | 22 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| V2 | 0.225 | 0.218 | 0.229 | 0.229 | 0.229 | 0.228 | 0.231 | 0.232 | 0.230 | 0.229 | 0.229 | 0.233 | 0.232 |
| V2.1 | 0.380 | 0.371 | 0.307 | 0.228 | 0.229 | 0.228 | 0.231 | 0.232 | 0.230 | 0.229 | 0.229 | 0.309 | 0.384 |

The morning (08-09 h) and evening (18-19 h) dips are visible on all roads in both versions: the network-wide mean ratio falls from 0.672 at 15 h to 0.658 at 19 h. They are small (about 2 % of the ratio), and the morning and evening dips are of similar size.

Per-road ratios (weekdays; peak = 08, 09, 17, 18 h; midday = 12-15 h; night = 01-04 h):

| Group | Version | Median peak / midday | Median peak / night | Roads ≥ 10 % slower at peak than at night |
|---|---|---|---|---|
| All non-connector | V2 | 0.998 | 0.997 | 8.6 % |
| | V2.1 | 0.998 | 0.995 | 22.6 % |
| Signal-controlled | V2 | 1.000 | 0.984 | 21.9 % |
| | V2.1 | 1.000 | **0.496** | **84.9 %** |
| Uncontrolled and midblock | V2 | 0.998 | 0.997 | 4.9 % |
| | V2.1 | 0.998 | 0.997 | 5.3 % |

## Autocorrelation of within-road deviations

Deviation = speed ratio minus the road's 30-day mean; correlation of the deviation with itself at a lag, pooled over roads:

| Group | Version | 5 min | 1 h | 1 day | 1 week |
|---|---|---|---|---|---|
| All non-connector | V2 | 0.37 | 0.76 | 0.65 | 0.71 |
| | V2.1 | 0.58 | 0.75 | 0.75 | 0.79 |
| Signal-controlled | V2 | 0.02 | 0.79 | 0.78 | 0.79 |
| | V2.1 | 0.62 | 0.78 | 0.91 | 0.91 |
| Uncontrolled and midblock | V2 | 0.49 | 0.75 | 0.61 | 0.69 |
| | V2.1 | 0.56 | 0.72 | 0.61 | 0.69 |

In V2 the 5-minute autocorrelation on controlled approaches is 0.02: consecutive intervals are almost independent because the interval does not align with the 240 s cycle (5 min = 1.25 cycles), so the share of red time in each interval jumps. The 1-hour value is high because one hour is exactly 15 cycles. V2.1 raises the daily and weekly autocorrelation to 0.91: the hour of the day now matters, and it repeats every day. This is the signal a same-slot historical baseline can use.

## Demand response

Spearman rank correlation over the 24 weekday hours between the network inflow and the mean speed ratio, and between the inflow and the mean true queue:

| Group | Version | Inflow vs speed ratio | Inflow vs queue |
|---|---|---|---|
| All non-connector | V2 / V2.1 | −0.91 / −0.91 | 0.91 / 0.93 |
| Signal-controlled | V2 / V2.1 | **+0.31** / −0.89 | 0.97 / 0.97 |
| Uncontrolled and midblock | V2 / V2.1 | −0.93 / −0.89 | 0.83 / 0.84 |

In V2, controlled approaches got (slightly) **faster** in busier hours: speed did not respond to demand, because fixed red time dominated. In V2.1 speed falls with demand on all groups, as expected. Queues grow with demand in both versions. Queue growth by demand level across days is in the demand sensitivity table of [final_calibration_report.md §4](../final_calibration_report.md).

## Consequences

* The V2.1 plan fixes the night-versus-day problem of Issue 02, through a documented signal-timing assumption, not by tuning to a target.
* Daytime peaks remain weak. At demand 0.5 most uncontrolled edges run near free flow, and higher demand gridlocks the network. Forecasting experiments must report results on the congested subset and on incident windows, where the variation is, and not only overall.
* The variance decomposition, not the global correlation, should be used to judge time-of-day predictability. Hour features matter within roads (18.6 % on controlled roads in V2.1), even though their global correlation is small.
