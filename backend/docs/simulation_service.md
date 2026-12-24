# Simulation service (digital twin)

Module: `backend/app/services/simulation.py` (`SimulationServiceImpl`, factory
`build_simulation_service(ctx, event_bus, incident_service, settings)`). Tests:
`backend/tests/test_simulation_service.py`.

## What it is

A steppable, deterministic wrapper around the **canonical V2.1 engine**
(`scripts/generation/queue_model_v2.py`, `QueueModelV2`). The per-interval loop reproduces
the demand and network-loading loop of `scripts/diagnostics/sim_harness.py::simulate`
(Poisson demand from the OD model, `split_demand`, `run_interval`, conservation counters).
The network, zones, OD model and candidate paths are the harness's `Setup` built from
`config/data_pipeline_v2_1.yaml` (`scripts.common.load_config(version="v2.1")`). Neither
the engine nor the harness is modified.

Unlike the replay of the stored history (`ctx.clock`), the twin is **counterfactual**:
scenario incidents and the operator's live incidents change capacities and closures at the
next interval and the engine reacts (queues, spillback, diversion). Every output is
simulated and labelled `simulated: true`; `sim_time` is on the synthetic calendar
(2026-09-01, a Tuesday; weekend profile P07 uses Friday 2026-09-04), never wall-clock time.

## Scenarios

`GET /scenarios` returns the 20 entries of `datasets/scenarios/scenario_catalog.json` with
their real content (name, purpose, demand profile, start time, duration, incident
configuration, metrics, implementation status) plus `twin_support`:

* `full`: S01-S10, S19, S20. Demand profile and the scenario's incident(s): one road
  (S05-S07, S09, S20: capacity multiplier from the catalog, speed multiplier from the
  incident library; multiplier 0 = closure), two library incidents from a common start
  (S19), or a network-wide multiplier (S08 heavy rain: capacity 0.86, speed 0.9 on every
  edge in the window).
* `partial`: S11. The diversion's incident context (DIV001 of
  `diversion_scenarios.parquet`: closure of the source road 08:00-10:00) is applied; the
  rerouting itself is evaluated by `/twin/comparisons` (strategy-driven); fixed-percentage
  diversion plans are not imposed.
* `demand_only` (live twin): S12-S18. S12-S15 are evaluated by `/twin/comparisons`
  (observation layer, prediction error, adoption); S16-S18 (emergency probes, simulated
  signal priority) only in `experiments/phase2b/emergency.py`.

The per-scenario audit (live twin vs comparison, gaps, tests, measured results) is
`docs/scenario_capability_matrix.md` and `GET /twin/scenarios/capabilities`.

Demand profiles (`peak_hour_profiles.json`): the `hourly_multipliers` are absolute shapes
relative to the configured weekday profile (`scripts/generation/build_scenarios.py`), so
trips per interval = `base_daily_trips x demand_multiplier x hourly[h] / sum(weekday
profile) / 12`; P10's x1.3 peaks are in its shape, so `demand_scale_vs_base` is not applied
a second time. The weekend profile P07 is normalised as in the V2.1 generator (weekend
profile sum x weekend volume factor) on Friday 2026-09-04. The profile's
`directional_peak_bias` is applied by rebuilding the OD matrices for that bias (P03, P04,
P06, P07 use 0.5; the configuration's 0.65 otherwise). `focus_zones` (P08, P09) are not
applied; no S01-S20 scenario uses those profiles. Random incidents, rain and demand events
of the generator are off (controlled mode, like the harness).

Correction (24 Dec 2026, evening): the first version normalised each profile by its own sum
and multiplied `demand_scale_vs_base` and, for P07, the weekend volume factor on top, which
double-counted P07 (x0.75 twice) and P10 (peaks about x1.45 instead of x1.3). Runs made
before the fix with S04 or S10 are not comparable with later ones.

Run horizon: from 00:00 (empty network, warm-up) to scenario start + duration + recovery,
capped at 24 h (S01: 156 intervals).

## Lifecycle

| Operation | Method | From state | Result | Verified by |
|---|---|---|---|---|
| initialise | `initialize(req)` | idle, paused, completed, failed | `initializing` -> `paused` at interval 0 | lifecycle test |
| start | `start(req)` (existing `POST /simulation/start`) | as above | initialise, then `running` | start/pause/resume test, route test |
| pause | `pause()` | running | `paused` after the interval in progress | interval does not advance while paused |
| resume | `resume()` | paused | `running` | interval advances again |
| step | `step(n)` (`n` <= 288) | paused | advances `n` intervals unpaced; waits up to `TRANSITIQ_SIM_STEP_WAIT_S` (10 s), then continues in the background (`running`) | lifecycle test |
| reset | `reset()` | any initialised | new run with the same parameters at interval 0 | same seed -> identical counters after reset |
| stop | `stop()` | any initialised | persists the result, `idle` | result JSON read back |
| completion | automatic | running | `completed`, result persisted, `simulation.completed` event | completion test |
| failure | automatic | any | `failed`, `error` text, `simulation.failed` event, service status `degraded` | failure test |

Only one run exists at a time (`409 CONFLICT` for a second start while running or
initialising, for `step` while running, etc.).

Speed: `speed` = simulated seconds per wall second (1-600, contract bound). At 600 one
5-min interval is produced every 0.5 s; the worker never runs faster than requested, and
pause/stop wake it immediately.

## State, frames and results

* `current()` (`GET /simulation/status`): state, run id, scenario, seed, strategy, demand
  multiplier, `interval`, `total_intervals`, `progress`, simulated `sim_time`,
  `step_time_ms` (last/mean/p95/max/n), network KPIs of the last interval (network speed,
  VKT, VHT, total queue, max edge queue, closed edges, live incidents), conservation
  counters and the maximum absolute conservation residual, `result_path`, `error`.
* `state()`: per-edge arrays for the last interval in `road_ids` order (517 simulation
  edges): `speed_kph`, `flow_vph`, `queue_veh`, `congestion` (mean occupancy / storage),
  `capacity_multiplier`, `closed` (edge indices).
* WebSocket `simulation` channel (operators and admin; see
  `app/realtime/permissions.py`): `simulation.initialized`, one `simulation.frame` per
  interval (speed, queue, congestion arrays, closed indices, KPIs; about 15 KB JSON),
  `simulation.completed`, `simulation.failed`. Frames are **not** published on `traffic`:
  that channel carries the replayed (observed-style) state, and mixing counterfactual
  frames into it would mislead clients.
* Results: `backend/var/runs/run_<run_id>.json` (gitignored through `backend/.gitignore`
  `var/`): parameters, actor, engine, scenario effects applied, per-interval KPI
  timeseries, step-time summary, residual, error. Written atomically (temp file + rename)
  on stop, completion and when a new run replaces a paused one. `list_runs()` and
  `run_result(run_id)` read them back.

## Determinism and conservation

* Demand: `np.random.default_rng(np.random.SeedSequence(seed).spawn(6)[5])`, the harness's
  Poisson stream. Same seed and parameters => identical per-edge arrays and counters
  (tested over 20 intervals and across `reset`); a different seed gives different counters.
* The network setup is built once with the configuration seed (42, the V2.1 dataset seed)
  and shared by every run; the run seed varies demand only.
* Conservation residual `generated - (completed + diverted_closure + diverted_gridlock +
  unserved + waiting_at_origin + in_network)` is checked every interval; tests assert
  `max |residual| < 1e-6`, including with a live closure.
* Live operator incidents depend on wall-clock time, so a run with
  `apply_live_incidents=true` is reproducible only if no live incident changed during the
  run; each frame reports `live_incidents`.

## Live incidents (counterfactual input)

At every interval the twin calls `IncidentService.active_effects()` (incidents active at
wall-clock "now") and applies them on top of the scenario: closed roads close, capacity
multipliers combine by minimum with scenario incidents (rule of the V2.1 generator), speed
multipliers multiply. Tested: a live closure on edge 100 gives zero flow on that edge and
different network counters than the same seed without it.

## Strategy hook

`build_simulation_service(..., strategies={"name": factory})`, `factory(base_cls) -> cls`
where `base_cls` is `QueueModelV2`; the returned class is instantiated with the same
arguments, and `engine.adoption = request.adoption` is set after construction. The
request's `strategy` selects the factory (`baseline` = unmodified engine, always present;
unknown names give 422 `UNKNOWN_STRATEGY`).

`app.services.twin_compare.policy_factories()` provides factories `A`-`F` built on
`app.intelligence.assign_many` (adopting share `adoption` of every OD's demand routed by the
strategy over the legal canonical candidate paths; the rest keeps the canonical choice).
Passing them to `build_simulation_service(strategies=...)` lets `/simulation/start` run a
strategy live (tested with `D`). C/E/F need the local historical traffic table for the
predictor.

## Paired comparisons (baseline vs TransitIQ)

`app/services/twin_compare.py` (`TwinComparisonService`, routes in
`app/api/routes/twin.py`, tests in `tests/test_twin_compare.py`):

* two engines share one canonical warm-up snapshot (00:00 to the strategy start), the same
  Poisson draws (same stream as the live twin), incident schedule, rain, signal plans,
  timestamps, evaluation window, drain-down and unfinished-trip accounting; only the route
  choice of the adopting share differs (`baseline_strategy`, `treatment_strategy`:
  `canonical` or A-F; `adoption`, `epsilon`);
* `execution: "lockstep_paired"`: both engines advanced alternately per interval in one
  worker thread (deterministic, not parallel), so playback frames are aligned by interval;
* window defaults: strategies active 60 min before the scenario start, evaluation from the
  start for the scenario duration (at least 60 min), demand then stops, 60 min drain-down;
  all overridable (`eval_start`, `eval_minutes`, `drain_minutes`, `strategy_warmup_minutes`);
* KPIs per side and `delta = treatment - baseline` (plus relative delta): TSTT (veh.h, in
  window + remaining free-flow time of unfinished trips), mean and P95 trip time
  (time-dependent traversal of the departing cohorts), completed / unfinished / unserved /
  closure-diverted trips, max queue, overloaded road-hours (non-connector edges with
  v/c > 0.9 or queue > 50 % of storage), max v/c, adopted trips, conservation residual;
* observation layer (true state unchanged): `delay_intervals`, `sensor_missing_rate`
  (fixed seeded set of failed sensors filled with the historical same-slot profile),
  `prediction_sigma`; S12 / S13 apply SF03 / SF14 automatically;
* live incidents (`include_live_incidents`) are frozen at creation for reproducibility;
* bounded: at most `max_queue` (4) queued or running jobs (429 `QUEUE_FULL`), one worker;
  the newest 20 results kept on disk (`backend/var/runs/comparisons/cmp_*.json` +
  `.npz` frames, compressed, no pickle) and in memory; frames of the newest 3 in memory,
  older ones re-read from disk;
* deterministic reset: `POST /twin/comparisons/{id}/rerun` (same request, new id, identical
  results: tested).

Endpoints (prefix `/api/v1`): `GET /twin/scenarios/capabilities` (public);
`POST /twin/comparisons`, `POST /twin/comparisons/{id}/rerun`,
`POST /twin/comparisons/{id}/cancel` (admin); `GET /twin/comparisons`,
`GET /twin/comparisons/{id}`, `.../timeseries`, `.../frames?from_interval=&limit=`
(traffic / emergency operator, admin). Events `comparison.progress`,
`comparison.completed`, `comparison.failed` on the `simulation` channel.

Difference from `experiments/phase2b`: adopters use the legal canonical candidate paths
only (the experiments add 251 penalty alternatives from `alternative_paths.parquet`), so the
twin's comparison values are comparable in method, not identical in value.

## Measured performance

See `backend/docs/security_reliability_report.md` section 7 for the numbers measured on
this machine (setup build time, per-interval step time).

## Settings

| Variable | Default | Meaning |
|---|---|---|
| `TRANSITIQ_SIM_RUNS_DIR` | `backend/var/runs` | result JSON directory |
| `TRANSITIQ_SIM_PREWARM` | `true` | build the network setup in a background thread when the service is created (first `initialize` is then fast) |
| `TRANSITIQ_SIM_STEP_WAIT_S` | `10` | how long `step` blocks before returning `running` |
| `TRANSITIQ_SIM_PUBLISH_FRAMES` | `true` | publish `simulation.frame` events |
| `TRANSITIQ_SIM_KEEP_RUNS` | `20` | newest run JSON files kept in the runs directory |

In-memory bounds: one run at a time; per-run KPI rows and step times are bounded by the
horizon (at most 288 intervals; step times in a 288-entry deque); one network setup and one
alternative OD model per process.

## Limitations

* Fluid (aggregate) queue model: no individual vehicles; trip times are not tracked per
  vehicle.
* One run per process; the worker is a daemon thread. Call `service.close()` at shutdown
  (see the wiring notes in the report).
* Building the setup takes about 25 s on an idle machine (k-shortest candidate paths)
  and well over a minute when the CPU is shared; until it is ready, `initialize` stays in
  `initializing`.
* No resume after a process restart (results are persisted, engine state is not).
