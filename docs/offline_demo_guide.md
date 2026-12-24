# Offline demonstration guide

A runbook for showing TransitIQ to judges on one laptop with no internet. The ten-minute talk and its timing are in the presentation script, kept outside the repository in the separate documentation folder.

## 1. What works offline

Everything except the optional OpenStreetMap background tiles:

| Part | Offline source |
|---|---|
| Web application | `frontend/dist`, served by the backend |
| Map streets | `frontend/public/context-roads.geojson` (8,219 OSM streets, bundled) |
| Simulated roads, traffic, forecasts | Local V2.1 tables and `models/` |
| Hospitals, restrictions | Committed OSM-derived data |
| Stored experiment results | `experiments/phase2b/results/`, `experiments/phase2b/hardening/results/`, `backend/docs/results/`, `ml/evaluation/results/` |
| Live computation | Routes, alternatives, hospital ranking, forecasts, what-ifs and twin comparisons all compute locally |

**Recorded versus live.** Pages label stored results *Recorded experiment*. Live runs (what-ifs, twin comparisons) show their run time and status. Never present a recorded result as if it were computed on stage.

## 2. The day before

1. `python scripts/start_demo.py --check` must print "All checks passed."
2. Start the server: `python scripts/start_demo.py`. Open http://127.0.0.1:8900 in Chrome or Edge.
3. **Pre-run the slow operations** (they are saved on disk and survive a restart):
   * Digital Twin, signed in as admin: **S10 Demand surge, Current behaviour vs TransitIQ (fair), 50 % adoption, seed 42** (about 2 minutes). Expected: total travel time about −336 veh·h (−3.9 %); the longest queue is worse (+14). Also run **S02 Morning rush hour** with the same settings.
   * Network Impact Lab, signed in as traffic operator: one what-if on the unnamed primary road in the recorded study (`?road=9993222692_6904724173_0`), 20 %, 08:00, 60 min (about a minute). Expected: diverting helps (about −144 veh·h).
     * Note: what-ifs are kept in memory only, so repeat this after any restart.
4. Turn off Wi-Fi and click through all eight pages. Confirm the map draws streets and that the pill says "Live updates on".
5. Copy the three operator tokens from `backend/var/demo_tokens.txt` somewhere you can paste from. Do not show this file on screen.
6. Set the laptop to performance mode and close other heavy programs: other CPU-heavy processes slow the server down a lot (`backend/docs/performance_investigation.md`).

## 3. Demonstration path (about 4 minutes of the talk)

1. **Command Center.** Read the headline sentence aloud: congested roads now, the trend, roads at risk in 30 minutes. Click a red road to show its speed history and forecast range.
2. **Traffic Forecast.** Choose +15 min. Point at the amber halos and the "Expected to get worse" list. Show the reliability panel: degraded forecasts are flagged, not hidden.
3. **Route Planner.** From *Begum Rokeya Sharani* to *Tejgaon Gulshan Link Road*, preference **Balanced**, then **Find routes**. Explain the time range, "+1 % vs fastest", and "Respects turn rules and closures". Switch to Cooperative to show the 15 % cap wording.
4. **Incidents** (sign in as traffic operator). Report a *Road closure* on a road of that route. Go back to the Route Planner and choose **Recheck with latest traffic**: the route avoids the closed road. Clear the incident afterwards.
5. **Network Impact Lab.** Show the Recorded study bar chart: the more traffic diverted, the worse the typical result. Open the pre-run what-if. End on the "Should TransitIQ always divert?" table: assessing first was never worse.
6. **Digital Twin.** Open the pre-run S10 comparison: the verdict sentence, the results table (one measure got worse), and the playback.
7. **Emergency Response.** Click near the centre of the map: hospitals are ranked by road time. Show the recorded signal-priority result: the vehicle saves time, other traffic pays.
8. **Analytics & Research.** Scroll to *Scalability* and show the negative result honestly, then to *Limits of this evidence*.

## 4. Backup flow

If live computation fails or the server cannot start:

* **Screenshots** of every page, including a computed route, a hospital ranking and a finished comparison, are in `docs/screenshots/` (desktop, tablet, phone).
* The presentation PDF has the same screenshots and charts (kept in the separate documentation folder).
* Stored results stay readable even when simulations fail. The Analytics & Research page needs only the result files.

## 5. Recovery

| Problem | Recovery |
|---|---|
| Backend crashed or closed | Run `python scripts/start_demo.py` again (about 10–20 s to ready). Pre-run comparisons reload from disk. The open page shows "Server unreachable" and recovers by itself; press Retry if needed |
| Browser refresh | Safe. Sign-in is kept in the tab; replay time continues |
| Map does not draw | Check the layers button: switch to the bundled background. If the page itself fails, refresh. If MapLibre cannot start (very old browser), use Chrome or Edge |
| Network disconnected | Nothing to do: only the OSM background tiles need internet |
| Missing dataset | `start_demo.py --check` names the missing file. Copy the three V2.1 tables from the backup drive (checksums in `datasets/manifests/complete_dataset_manifest.json`) or show the screenshots |
| Simulation slow or timed out | The first run after a restart builds the path set (20–40 s). Show the pre-run comparison instead and say so. A what-if can be cancelled by waiting; the queue holds four |
| Sign-in rejected | Check that you pasted the whole token for the right role. If `backend/.env` was regenerated, the old tokens are invalid: read the new ones from `backend/var/demo_tokens.txt` |
| Port 8900 busy | `python scripts/start_demo.py --port 8901` and open that port |

## 6. Claims to qualify while presenting

* "Traffic" always means **synthetic traffic** calibrated to limited real measurements. Flow is about 15 % of the real DhaTraX counts.
* Improvements are **simulation results** with 3–5 seeds (one seed for the diversion study and scenario coverage).
* Signal priority is **simulated**; TransitIQ does not control real signals.
* Throughput falls with 100 simultaneous clients on a laptop; capacity at scale is **not demonstrated**.
* There is **no public deployment**.
