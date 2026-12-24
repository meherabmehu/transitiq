# Performance investigation (Phase 3)

Date: 25 December 2026. Machine: the development laptop used for the Phase 2B load test (Intel Core i5-1135G7, 4 cores / 8 threads, Windows 11, Python 3.12, about 1.2–2 GB RAM free during the runs).

The question: the Phase 2B load test (`backend/docs/results/load_test.json`) showed throughput peaking at 16.3 requests/s with 50 clients and falling to 8.4 requests/s with 100 clients (p95 16.5 s). Runs at one client differed by about 7×. What limits throughput, and can it be improved without adding server processes?

## 1. Method

All measurements below ran the load test's request mix (traffic 18 %, routes 22 %, alternatives 10 %, predictions 10 %, alerts 10 %, traffic summary 8 %, simulation status 7 %, network health 5 %, utilization 5 %) in-process through the FastAPI test client: no network and no client threads competing for the server. Profiles used `cProfile`. Scripts were run from a scratch folder and are not part of the repository. The figures are single runs on one laptop.

## 2. Findings

### 2.1 Steady-state cost per request

With nothing else running, a single thread served the mix at **15–21 requests/s** (five runs: 15.2, 16.7, 18.5, 18.8, 21.1), median latency 29–38 ms. Per endpoint, the medians were: routes 66–146 ms, alternatives 62–191 ms, traffic 25–50 ms, everything else under 40 ms.

Where the CPU goes (cProfile, 150 requests, migrated database):

| Share of CPU | What |
|---|---|
| ~60 % | Route search: `routes` and `routes/alternatives`. The Dijkstra in `app/routing/graph.py` (`shortest`, `k_shortest`) is pure Python over the turn-aware edge graph. |
| ~12 % | `traffic`: assembling and serialising 517 road states (about 140 KB of JSON). |
| ~2 % | Live incident effects (`IncidentServiceImpl.active_effects`). |
| rest | Predictions, alerts, analytics, middleware. |

### 2.2 A one-off build inside the measurement window

The first profile served only 3.7 requests/s. About 41 s of its 86 s of CPU went to networkx `shortest_simple_paths` (Yen's algorithm): 2,794 calls, one for each origin–destination pair of the simulator's path set. That is the one-off build of the simulation harness (`app.services.simulation.get_setup`; the server logs about 22 s for it). It runs lazily when the first simulation-backed job starts: a diversion what-if, a twin comparison or a scenario run.

The load-test mix includes `impact_submit` (2 % of requests), which starts diversion what-ifs. These background simulations, and the first-time harness build, may or may not overlap a given measurement level. This is a plausible cause of the 7× difference between runs at one client, but it was not proven for those runs.

### 2.3 Background simulations and machine contention

| Condition (same mix, 120 requests) | Requests/s | Median | p95 |
|---|---|---|---|
| Nothing else running | 16.7–21.1 | 29–38 ms | 112–192 ms |
| One diversion what-if running **in the API process** | 3.4 | 230 ms | 835 ms |
| One diversion what-if running **in a separate worker process** (trial change, reverted) | 2.0–2.1 | 408–447 ms | 815–893 ms |
| **Control:** two unrelated busy-loop Python processes, no simulation | 1.9 | 461 ms | 929 ms |

While the job or the busy loops ran, every endpoint slowed by about the same factor, even trivial ones (`simulation/status` went from 14–18 ms to about 330 ms).

Interpretation:

* On this laptop, **any** concurrent CPU-heavy process slows the API about 10×. The trial worker process and the control busy loops show this. It is a property of the machine under load (scheduling and power management of a 4-core laptop), not of TransitIQ's code, and the evidence does not support a code-level cause such as lock contention.
* The Phase 2B load test ran the client driver (up to 100 threads in a second process), the server and the background what-if simulations on this same laptop. Its high-concurrency figures therefore measure machine contention as much as server capacity. The load-test file already says so: "not a capacity claim beyond the tested workload". This investigation adds the size of the effect.
* The 230 ms median with an in-process job matches the load test's 229 ms route median at one client. This supports the explanation in section 2.2 but does not prove it.

## 3. Changes

| Change | Status | Effect measured |
|---|---|---|
| Incident-effects cache keeps up to 256 (store version, minute) entries instead of one (`app/services/incidents.py`). One request asks for several intervals (now plus forecast horizons), so the single entry thrashed. | **Kept**; regression test `test_effects_cache_keeps_several_intervals`. | Database queries for incident effects fell from 96 to 12 per 150 requests. This path is about 2 % of CPU, so there was no measurable throughput change. |
| Run diversion what-ifs in a separate worker process (`ProcessPoolExecutor`, spawn). | **Tried and reverted.** | The job itself ran about 2× faster (≈50 s against 105 s in-process), but API throughput during the job did not improve on this machine (2.0 against 3.4 requests/s). The worker also costs about 400 MB extra RAM on a demo laptop with 1–2 GB free. |

**The full load test was not re-run.** No retained change affects throughput beyond the noise, so a re-run would measure the same machine-contention effect. The Phase 2B load-test figures remain the recorded result, with the caveats above.

## 4. What would raise capacity (not implemented)

In order of expected effect per unit of work:

1. **Separate simulation workers from the API host.** Run what-ifs, twin comparisons and scenario runs on another machine or container through a job queue. Section 2.3 shows that co-locating CPU-heavy jobs with the API is the dominant slowdown on small machines. Building the simulation harness at startup or at image build time removes the one-off build from serving time.
2. **Compiled route search.** About 60 % of steady-state CPU is pure-Python Dijkstra. A compiled shortest-path routine over the edge-based (turn-aware) graph, for example `scipy.sparse.csgraph` on the line graph or a small C/Rust extension, or contraction hierarchies, would cut per-route cost substantially. Route legality checks must be preserved and re-verified (`backend/docs/results/routing_audit.json`).
3. **Per-interval response caching.** `traffic`, `traffic/summary`, `predictions` and `alerts` change only when the replay advances (every 5 simulated minutes). Caching their serialised JSON per interval would remove most of their cost.
4. **Several API processes**, only after moving process-local state to shared services: the rate limiter, metrics, event bus, WebSocket registry and job tables (for example to Redis), as `backend/docs/security_reliability_report.md` section 6 requires. More workers without this would give inconsistent rate limits and live updates.
5. **Measure on a dedicated host.** Run the load driver on a separate machine; record CPU, memory and power settings for every run; repeat each level at least three times.
