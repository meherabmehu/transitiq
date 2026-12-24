# TransitIQ: judge questions and answers

Short answers to give in about 30 seconds, each with the evidence behind it. Traffic in every answer is **synthetic**. If you do not know, say so and name the file where the answer would be.

## Product and approach

**1. How is this different from Google Maps?**
Google Maps optimises one trip for one driver from live probe data. TransitIQ is for the traffic manager: it looks at the whole network. It spreads recommendations so drivers are not all sent to the same detour, checks a diversion on every road before it is used, and compares strategies in a digital twin. We do not have Google's live data, and we do not use it. Our traffic is synthetic.

**2. Why is the shortest route not enough?**
Because everyone gets the same answer. In our morning-peak simulation, shortest-distance routing for every driver raises total travel time by 15 % against today's behaviour, and by 5.9 % with half the drivers; none of five seeds was better (`docs/research/research_questions_q1_q5.md`, Q1).

**3. What if everyone chooses the same recommended route?**
That is exactly what coordinated routing prevents. Strategy E adds the expected load of earlier recommendations to each road before the next request, so the second and third driver see a rising cost on the shared alternative (`docs/algorithms.md`, marginal travel cost). Strategy F adds a fairness cap on top.

**4. What do you mean by marginal cost?**
The extra delay one more car causes everyone on a road, not only its own travel time. With the standard volume-delay curve t(v) = t0 (1 + 0.15 (v/c)^4), the marginal cost is t0 (1 + 0.75 (v/c)^4). Routing on marginal cost is the textbook way to move from selfish routing towards the system optimum.

**5. How do you make it fair?**
No driver is recommended a route more than 15 % longer than their own fastest option. The fairness cap and the congestion weight change total travel time by at most 3.6 veh·h. The predicted cap always holds, but about 1.8 % of drivers still experience a longer detour than predicted.

**6. Why doesn't F beat C everywhere?**
Because most of the gain comes from routing on predicted time; coordination adds little on top in our network. At full adoption C saves 289 veh·h and F 287, well inside each other's confidence intervals. F's value is the fairness guarantee at almost no cost, not a larger saving. On the evening peak F was 3 veh·h worse than fastest-now routing (one seed). We report that instead of hiding it.

## Data

**7. Why synthetic data?**
There is no open live traffic feed for Dhaka, and we will not scrape protected services or use Google traffic data without permission. So we built a calibrated simulation on the real OpenStreetMap network and say clearly which data is real (roads, hospitals, turn rules) and which is synthetic (all traffic).

**8. How did you calibrate it?**
Against DhaTraX, the only real counts we found: speed and flow at three signalised approaches, 07:00–19:00, 386 complete five-minute intervals. We compared distributions on 41 comparable simulated approaches. The rules were fixed before running. Honest result: simulated speeds are 0.6–2.3 km/h faster than the sites, and simulated flow is only 11–18 % of real flow, about 15 % overall. We chose a demand level of 0.5 because higher demand looks closer to DhaTraX but pushes the network to gridlock (`docs/final_calibration_report.md`).

**9. What happens with missing data?**
In the forecast stress test, 20 % missing observations raised the error by 1.5–3.8 %, and 10-minute delays on 30 % of roads by 2.3–5.2 %. The model stays ahead of persistence. Roads without a reading are drawn dashed grey on the map, and degraded forecasts are labelled, not hidden (`docs/ml/issue13_robustness_report.md`).

## Prediction

**10. Why XGBoost?**
We compared ridge regression, histogram gradient boosting and XGBoost against four simple baselines, one model per horizon, and picked by validation error. XGBoost won at every horizon. There was no hyper-parameter search, so it could probably be tuned further.

**11. How accurate is it?**
On held-out synthetic days, 15 minutes ahead: 0.81 km/h mean absolute error, against 0.86 for "same time on previous days" and 1.67 for "speed stays as now". The 90 % range covered 90.4 %. These numbers are optimistic. When signal timing varies between days the error rises to 1.39 km/h and coverage falls to 74 %. Predicting when congestion starts is harder: the onset classifier reaches F1 0.661, against 0.063 for persistence, and forecast-driven alerts catch 97.1 % of onsets at 0.108 false alerts per road-day (synthetic).

**12. What is signal-cycle aliasing?**
In our simulation every signal repeats the same plan every day, so five-minute averages contain a repeating red-time pattern. A model can learn that pattern, and real signals with police overrides would not repeat it. We tested it by varying signal timing: the "same time yesterday" baseline doubles its error, and XGBoost degrades by about 1.7× but stays best. So the issue is mitigated and measured, not solved.

**13. What if a prediction is wrong?**
Three safeguards. Every forecast carries a likely range and a reliability label. When inputs are missing or stale, the forecast is marked degraded. And we measured what wrong forecasts cost: with large errors, predictive routing is 39 veh·h worse than not predicting, while accurate forecasts save about 55. That is why the system should fall back to current speeds when reliability is low.

## Diversion and the digital twin

**14. Can a diversion make traffic worse?**
Yes, usually. In 70 simulated diversions only 22 helped, and the median gets worse as the diverted share grows: +10 veh·h at 10 %, +329 at 100 %. Diversion helps where the incident creates a real bottleneck and hurts where it costs little, because the moved trips take longer routes for nothing.

**15. What is adaptive diversion?**
Every 15 minutes TransitIQ re-assesses whether diverting 0–50 % saves predicted vehicle-hours, and diverts only if it does. Over 10 roads it was never worse (4 better, 6 unchanged, 0 worse), while always diverting 20 % made 7 of 10 worse. A variant that adds a queue term was worse: 3 / 4 / 3. One seed, so indicative.

**16. What is the digital twin?**
The same simulation engine run twice on the same day, demand, incidents and random seed: once with today's routing and once with a TransitIQ strategy. Differences are then caused by the strategy alone. Example: demand surge S10, F with 50 % adoption, −336 veh·h (−3.9 %). The longest queue got 14 vehicles longer, and the page shows that too.

## Emergency

**17. How does emergency signal priority work, and what does it cost?**
In simulation, the signals on the ambulance's route give it green when it arrives. Against emergency-aware routing without priority, the median trip was 55.5 s faster and never slower. Other traffic paid 65.3 veh·h in total over the 42 requests that all methods could reach. Hospitals are ranked by road travel time, not straight-line distance.

**18. Can TransitIQ control real signals?**
No. Signal priority is simulated only. Real control would need the traffic authority's signal controllers, a safety case and a standard interface. We do not claim it.

## Scale and security

**19. Why does it slow down with 100 clients?**
On the laptop, throughput peaked at 16.3 requests per second with 50 clients and fell to 8.4 with 100 (p95 16.5 s). We profiled it: about 60 % of CPU goes to route search. The laptop was also running the simulator and the load generator. Two busy Python processes alone cut throughput from about 17 to 2 requests per second, so most of the fall is machine contention. Capacity at scale is not demonstrated (`backend/docs/performance_investigation.md`).

**20. How would you scale it?**
Run simulations as separate worker processes on their own machines, run several API processes behind a load balancer with shared Redis for rate limits and sessions, cache route searches per forecast interval, and compile the route search. We have not tested any of this.

**21. Is it secure?**
Operator actions need a bearer token. Tokens are stored only as SHA-256 digests, compared in constant time, with three roles (traffic operator, emergency operator, admin). There are no default tokens: without configuration it refuses. The live-update WebSocket takes the token in its first message, never in the URL. Requests and WebSocket messages are rate-limited, and the page is served with a content security policy. Tokens do not expire yet: that is a known gap.

## Honesty and process

**22. What is implemented and what is simulated?**
Implemented and working: the eight pages, forecasting, turn-aware routing with closures, incidents, hospital ranking, the digital twin, diversion what-ifs, sign-in, live updates and the Docker image. Simulated: all traffic, signal priority, and every "improvement" figure. Deferred: mixed vehicle types, emissions, public transport, mixed-data retraining and volume-delay sensitivity runs. The full table is in `docs/competition_compliance.md`.

**23. What are the major limitations?**
Synthetic traffic with no independent real-world test; simulated flow is 15 % of real counts; small seed counts; an aggregate queue model that is stable only up to about 0.55 of capacity; assumed signal timings; scale not demonstrated; no public deployment.

**24. Did you use AI assistance?**
Yes, an AI coding assistant helped with code, tests and documentation throughout. We describe that in `docs/competition_compliance.md`. Design decisions, the choice of experiments and every number were checked against the recorded result files, and negative results are kept.

**25. What would you do with more time?**
Connect a real sensor or probe feed and validate forecasts on it. Run more seeds and the planned sensitivity studies. Separate simulation workers for scale. Add token expiry. Then pilot on one corridor with the traffic authority.
