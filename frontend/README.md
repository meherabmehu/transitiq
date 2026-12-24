# TransitIQ web application

React 19 + TypeScript (strict) + Vite 7 + Tailwind CSS 4 + MapLibre GL JS 5 + TanStack Query 5 + React Router 7 + Recharts 3. Eight pages over the real TransitIQ API; there is no mock data in the application.

## Commands

```bash
npm ci
npm run dev        # http://127.0.0.1:5173; proxies /api and the WebSocket to the backend on 127.0.0.1:8900
npm run build      # type-check (tsc -b) and production build into dist/ (served by the backend)
npm run lint       # ESLint (typescript-eslint, react-hooks)
npm test           # Vitest unit tests (jsdom)
npm run e2e        # Playwright end-to-end tests against a running app
```

End-to-end tests need a running backend. Either run the dev server plus the backend, or use the backend serving `dist/`:

```bash
E2E_BASE_URL=http://127.0.0.1:8900 E2E_BROWSER_CHANNEL=msedge npm run e2e   # use an installed Edge or Chrome
```

The suite has two projects, desktop 1440×900 and Pixel 7. It checks:

* every page loads its heading, provenance tag and data without script errors;
* operator actions show a sign-in prompt to public visitors;
* the skip link works;
* the help dialog opens.

## Structure

```text
src/api/         HTTP client (timeouts, bearer token in sessionStorage, error envelope), types, WebSocket, shared queries
src/app/         shell (navigation, replay clock, live-updates pill, alerts, sign-in), session and roles, routes
src/components/  design-system primitives (ui.tsx), dialog, page header with help, road detail, charts
src/map/         RoadMap (MapLibre; bundled street layer, optional OSM tiles), styling helpers
src/pages/       command, forecast, incidents, routes, emergency, impact, twin, research
src/lib/         formatting and plain-language helpers
public/          favicon and context-roads.geojson (8,219 OSM streets, ODbL), built by scripts/build_context_layer.py
e2e/             Playwright tests
```

## Design rules

* **Plain words first, detail on request.** Each page opens with a sentence built from live data. Technical detail sits behind "How to read this page" and disclosure sections.
* **Provenance on every page.** Dashed tags say whether something is synthetic, simulated, a forecast, real map data or a recorded experiment.
* **Honest states.** Loading, empty, error, "server unreachable", "sign-in needed" and "server is busy" each have their own message. Degraded forecasts are flagged, not hidden. Negative results are shown.
* **Colour is never the only signal.** Congestion levels have labels in legends and hover cards; better or worse in tables is also given in words; charts have table views.
* **Accessibility.** Skip link, landmarks, keyboard-operable controls, radio-group semantics for segmented controls, native dialogs, reduced-motion support.
* **Responsive.** The map and side panel stack on narrow screens; navigation becomes a drawer.

Visual tokens (paper canvas, ink, petrol accent, congestion scale) are in `src/styles/index.css`.

## Security notes

* The bearer token is kept in `sessionStorage` for the tab only. It is never put in URLs or logs.
* The backend serves the app with a Content Security Policy that allows scripts only from its own origin and images and tiles only from `tile.openstreetmap.org`.
