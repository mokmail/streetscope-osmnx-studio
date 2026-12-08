# Contributing to StreetScope

Thanks for taking a look. StreetScope is deliberately small: one FastAPI
process, one vanilla-JS frontend, no build step, no database.

## Local loop

```bash
./run.sh                        # first run creates .venv and installs deps
./.venv/bin/python scripts/smoke_test.py
```

`./run.sh` serves <http://127.0.0.1:8000>. The smoke test talks to a *running*
server and only uses the bundled demo graphs, so it never needs Overpass.

## What to touch

| You want to… | Start in |
| --- | --- |
| change a metric, an export, a graph operation | `app/networks.py` |
| add or change an API route, a job, the geocoder proxy | `app/main.py` |
| change defaults, mirrors, limits, demo catalogue | `app/config.py` |
| change the interface | `static/index.html`, `static/styles.css`, `static/js/app.js` |
| redraw the demo graphs | `scripts/build_demos.py` |

The frontend has no bundler: it is ES modules loaded directly by the browser,
with Leaflet pinned under `static/vendor/leaflet`. Keep it that way — "open the
file and read it" is a feature.

## House rules

- **No re-implementation of geospatial logic.** Every metric, bearing, route,
  hull and plot comes from OSMnx or its dependencies. If a computation is
  missing, prefer a new `ox.*` call over hand-rolled maths.
- **Translate failures into advice.** Upstream problems (empty Overpass answer,
  banned IP, timeout, oversized selection) reach the user as a sentence that
  says what to try next, not as a traceback.
- **Keep the guard rails.** `MAX_AREA_KM2`, the radius cap and the 60 000-edge
  draw limit exist so one stray drag cannot melt a public mirror or a browser.
- **Respect the data sources.** Set `OSMNX_USER_AGENT` with a contact address if
  you run a public instance; public Overpass and Nominatim instances ask for it.
  OpenStreetMap data stays under the ODbL.

## Before you push

```bash
./.venv/bin/python -m compileall -q app scripts
./.venv/bin/python scripts/smoke_test.py      # against your running server
```

That is exactly what `.github/workflows/ci.yml` runs.

## Reporting a bug

Include the area (or demo slug), the network type, the action, and — for build
failures — the message shown in the UI plus the mirror in use (the pill in the
top bar shows the OSMnx version; `GET /api/health` shows the mirror list).
