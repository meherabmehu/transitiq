# TransitIQ user and operator guide

TransitIQ helps traffic managers see congestion coming, recommend routes that don't simply move the jam to the next road, check a diversion before using it, and test strategies in a digital twin. This guide explains every page in plain words. Screenshots are in [screenshots/](screenshots/).

## Before you start: what the data is

* **Roads, hospitals and facilities are real** OpenStreetMap data for central Dhaka.
* **Traffic is synthetic.** It comes from a model of 517 road segments, calibrated against the few real Dhaka measurements available. It is a replay of simulated days, not live traffic.
* The **replay time** in the top bar (for example "28 Sept, 08:00") is the time inside that simulated history. It is not the real time in Dhaka.
* Every page shows dashed tags such as *Synthetic data*, *Simulation*, *Forecast*, *Real map data (OSM)* or *Recorded experiment*, so you always know what you are looking at.
* Every page has a **How to read this page** button with a plain-language explanation.

## The map

Road colours run from **dark green** (free flowing) through light green, amber and red (heavy) to **purple** (standstill). **Grey dashes** mean no reading; **black dots** mean closed. Hover over a road to see its name and condition; click it for details. The buttons on the right zoom, return to the whole network, and switch the background between the bundled street layer (always available, also offline) and OpenStreetMap tiles (needs internet).

## Pages

### Command Center (`/`)

The network now. A one-sentence summary at the top says how many roads are congested, whether it is getting worse, and how many may congest in the next 30 minutes. Below it: the main numbers, the share of roads at each level, the alerts that need attention, and active incidents. Click a road to see its speed history and forecast, with links to test a diversion on it (Network Impact Lab) or report an incident there.

### Traffic Forecast (`/forecast`)

Where congestion is expected 5, 15 or 30 minutes ahead. Switch between **Forecast** and **Now**. An amber halo marks roads expected to get worse. The side panel lists those roads with their expected speed and **likely range**.

"How reliable is this forecast?" splits the roads into those with a full-model forecast, those using a simpler fallback, and those whose inputs look unusual. Degraded forecasts are shown with a warning rather than hidden. The alerts list is at the bottom of the page.

### Incidents (`/incidents`)

Accidents, breakdowns, works and closures entered by operators. They take effect immediately: routes avoid closed roads, and reduced-capacity roads get slower. Everyone can see the log (Active, Scheduled, Cleared); only traffic operators can change it. Incidents are inputs to the simulation, not reports of real events.

### Route Planner (`/routes`)

Compare routes for one trip. Search for a named road or hospital, or click the map, for both ends. Then choose a preference:

* **Fastest:** shortest predicted travel time for you.
* **Balanced:** nearly as fast, while avoiding roads about to fill up.
* **Cooperative:** spreads traffic with other drivers' recommended routes, while never making your trip more than 15 % longer than your fastest option.

Each route shows the likely time range, distance, extra time against the fastest option, the worst congestion on the way, and confirmation that it respects turn rules and closures. **Recheck with latest traffic** recomputes the routes.

### Emergency Response (`/emergency`)

Click the map, or search, to set an emergency location; pick ambulance, fire service or rescue. TransitIQ ranks the hospitals reachable fastest **by road**, not by straight-line distance. Operators can compare three ways of routing the vehicle:

* normal routing;
* emergency-aware routing;
* routing with a simulated signal-priority corridor.

The recorded experiment on the page shows what signal priority gained for the vehicle and what it cost other traffic. Signal priority is simulated only; TransitIQ does not control real signals.

### Network Impact Lab (`/impact`)

Diverting traffic away from an incident helps the blocked road but loads the roads the traffic moves onto.

* **Recorded study** shows 70 simulated diversions (10 roads × 7 shares). Diverting reduced total delay in 22 of them; the larger the share, the worse the typical result.
* **Run a what-if** (traffic operator) simulates a new case on any road: choose the road, the share to divert, the start time and duration. Two simulations run, identical except for the diversion. The result says in plain words whether diverting helps the network. The map shows which roads got slower and by how much. A run takes about a minute.
* **"Should TransitIQ always divert?"** compares fixed diversion with TransitIQ's assess-before-diverting policy, which never made a road worse in that study.

### Digital Twin (`/twin`)

Run the same simulated morning twice: once with today's route choices, once with a TransitIQ strategy. Same scenario, demand, random seed, incidents and evaluation window. The result gives a plain verdict, a table of measures (green better, red worse, with the word in the table for screen readers), a chart over time, and a side-by-side map playback. Stored multi-seed results at the bottom show how much runs vary. Starting a comparison needs the admin role; anyone can view finished ones.

### Analytics & Research (`/research`)

The evidence behind TransitIQ, read from the stored result files:

* answers to the five research questions;
* strategy comparison with confidence intervals;
* adoption;
* the value of prediction and what forecast errors cost;
* unusual conditions;
* demand and bottlenecks;
* scalability, including the result where throughput falls under heavy load;
* the limits of the evidence;
* CSV downloads.

## Operator guide

### Signing in

Choose **Operator sign-in** (top right) and paste the access token you were given. The token stays in that browser tab only and is cleared when the tab closes. **Sign out** removes it. If a token expires or is revoked, the page tells you and returns to read-only mode.

| Role | Adds |
|---|---|
| Traffic operator | Report, edit and clear incidents; run diversion what-ifs |
| Emergency operator | Emergency route requests and E1–E3 comparisons |
| Administrator | All of the above, plus digital-twin comparisons and replay control |

### Reporting an incident

1. On **Incidents**, choose **Report incident**.
2. Click the road on the map or search for it by name.
3. Choose the type, severity and duration. The incident starts now, at the server's current time. The form shows how much capacity the road keeps; a closure removes the road from routing.
4. Save. The map, routes, forecasts and alerts update at once. Every change is written to the audit log with your operator name.
5. To end it early, select it and choose **Clear**.

### Running a diversion what-if

On **Network Impact Lab → Run a what-if**, pick the road, the share to divert (5–100 %), the start time and the duration, then choose **Simulate both cases**. Up to four what-ifs can wait in the queue; if it is full, the page asks you to wait. Recent what-ifs stay listed until the server restarts.

### Running a digital-twin comparison

On **Digital Twin**, choose the scenario, the two strategies, the share of drivers following the recommendation, and the random seed. Then choose **Run comparison**. The scenario note says whether it is fully applied in the twin. The first run after a restart also prepares the network (30 s to 2 min). Use **Run again (same inputs)** to repeat a comparison, and **Cancel** to stop one.

### Controlling the replay (administrator)

The replay controls on the Command Center jump to a preset time in the synthetic history (morning peak, midday, evening peak, night) and set the replay speed (normal, ×12, ×60). All pages follow the replay clock.

### When something goes wrong

| What you see | What to do |
|---|---|
| "Server unreachable" | The backend stopped. Restart it (see the [deployment guide](deployment_guide.md)); the page reconnects by itself |
| "Live updates off" | Pages still refresh every 30 seconds |
| "Sign-in needed" / "Not permitted for your role" | Sign in, or use a token with the right role |
| "Server is busy" | Wait the seconds shown, then retry |
| A what-if failed with "no legal alternative" | Some roads have no legal alternative route for their trips; choose another road |
