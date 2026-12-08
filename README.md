# StreetScope — an OSMnx web studio

![License: MIT](https://img.shields.io/badge/license-MIT-4fe3c6.svg)![Python 3.12](https://img.shields.io/badge/python-3.12-3776ab.svg)![Powered by OSMnx](https://img.shields.io/badge/powered%20by-OSMnx-7c8cff.svg)

StreetScope is a small, self-contained web application built directly on [OSMnx](https://github.com/gboeing/osmnx). It turns the library's download → model → analyse → plot workflow into a guided, map-first interface: pick an area, choose what counts as a street, and the app fetches the network from OpenStreetMap, measures it, draws it, and lets you route, measure reach and export the result.

The backend is a FastAPI wrapper around OSMnx (no re-implementation of any geospatial logic — every metric, bearing, route and plot comes from OSMnx). The frontend is dependency-light vanilla JS with Leaflet for the map.

* * *

## Screenshots

|     |     |
| --- | --- |
| ![Welcome](docs/screenshots/01-welcome.jpg) | ![Metrics and insights](docs/screenshots/02-metrics-insights.jpg) |
| Map-first start screen — search, pin, box or demo | Metrics strip, orientation rose, degree mix, segment and way-type breakdown |
| ![Route](docs/screenshots/03-route.jpg) | ![Reach](docs/screenshots/04-reach.jpg) |
| Shortest path with distance, travel time and circuity | Reachable area from a distance or time budget |
| ![Centrality](docs/screenshots/05-centrality.jpg) | ![Light theme](docs/screenshots/06-light-theme.jpg) |
| Sampled edge betweenness with the busiest named segments | Light theme, with the basemap switching to OSM Streets |
| ![Mobile](docs/screenshots/07-mobile.jpg) |     |
| Phone layout: the sidebar becomes a bottom sheet |     |

All screenshots are the bundled demo networks, captured from the running app.

* * *

## What you can do

**Choose an area four ways**

*   **Search** — type a place, pick a Nominatim suggestion, use its OSM boundary (oversized places automatically fall back to a radius around the centre; a single address or POI, whose boundary is a few metres wide, is treated as a point and downloaded as a radius around it).
    
*   **Pin** — drop a point and set a radius with a slider.
    
*   **Box** — drag a bounding box straight onto the map, with a live size readout.
    
*   **Demos** — five pre-downloaded networks ship with the repo, so the app is fully explorable offline (Vienna Innere Stadt, Modena centre, Modena ring roads, Venice Cannaregio, Barcelona Eixample).
    

**Choose the network type**

`walk`, `drive`, `bike`, `drive_service`, `all_private`, `all`, plus OSMnx's advanced switches (topology simplification, retaining disconnected components) and a raw `custom_filter` box for arbitrary Overpass way filters.

**Read the network**

A floating metrics strip shows nodes, edges, total street length, intersections, average circuity and normalised orientation entropy. The insights card adds area, segment length, intersection and node density, street density and component structure, plus:

*   a **street-orientation rose** (36 bins, length-weighted) with entropy vs. the theoretical maximum,
    
*   an **intersection degree mix** chart,
    
*   a **segment length distribution**,
    
*   a **way-type breakdown**.
    

Edges on the map are coloured by bearing by default (the hue wheel doubles as a compass), and can be switched to a highway-class palette.

**Analyse**

*   **Route** — click a start and a destination; get the shortest path, distance, travel time, straight-line distance and circuity.
    
*   **Reach** — click an origin and choose a distance or a walking-time budget; OSMnx truncates the graph and StreetScope draws the reachable area with its area, street length and node count.
    
*   **Centrality** — sampled edge betweenness centrality (Brandes with k pivots) rendered as a heat layer, with the busiest named segments listed.
    

**Export**

GraphML (full node/edge attributes and geometry), GeoJSON edges, a stats CSV (including the orientation histogram) and a bearing-coloured PNG figure rendered by `ox.plot_graph`.

Keyboard shortcuts: `/` search, `B` build, `P` pin, `D` draw box, `R` route, `I` isochrone, `F` fit, `Esc` cancel, `?` shortcut sheet. Dark and light themes, and a responsive layout that becomes a bottom sheet on phones.

* * *

## Quick start

```bash
cd osmnx-studio
./run.sh                 # creates .venv, installs deps, serves on :8000
```

or manually:

```bash
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt
MPLBACKEND=Agg ./.venv/bin/python -m uvicorn app.main:app --port 8000
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). Try **Demos → Vienna — Innere Stadt → Build network** first: it needs no network access.

Requirements: Python 3.12+, roughly 400 MB of disk for the geospatial stack, and an internet connection only when you build an area that is not one of the bundled demos.

### Configuration

Copy `.env.example` to `.env` for local overrides — the server reads it on start, and exported environment variables take precedence:

```bash
cp .env.example .env
$EDITOR .env
```

### Overpass mirrors

Overpass instances rate-limit and ban shared IP ranges, so the mirror is configurable:

```bash
OVERPASS_URL="https://overpass.kumi.systems/api,https://overpass-api.de/api" ./run.sh
```

`OVERPASS_URL` takes a comma-separated list; the first entry is used. OSMnx expects the mirror **without** the trailing `/interpreter`. The demo datasets are bundled as GraphML, so the app still works when every mirror is down.

Other environment variables:

| Variable | Default | Purpose |
| --- | --- | --- |
| `HOST` / `PORT` | `127.0.0.1` / `8000` | bind address |
| `OVERPASS_URL` | `https://overpass-api.de/api` | mirror list (comma separated, first entry wins) |
| `NOMINATIM_URL` | `https://nominatim.openstreetmap.org` | geocoder |
| `OSMNX_TIMEOUT` | `180` | upstream request timeout (s) |
| `MAX_AREA_KM2` | `60` | largest interactive selection |
| `OSMNX_USER_AGENT` | `StreetScope/1.0 …` | polite identification |

Requests are cached on disk by OSMnx under `cache/`, so re-building the same area is instant and offline.

* * *

## How it is put together

```
osmnx-studio/
├── app/
│   ├── config.py      # OSMnx settings, mirrors, limits, demo catalogue
│   ├── networks.py    # build / analyse / route / isochrone / centrality / exports
│   └── main.py        # FastAPI routes, background jobs, Nominatim proxy
├── static/
│   ├── index.html     # markup + sprite icons
│   ├── styles.css     # design tokens, dark/light themes, responsive layout
│   ├── vendor/leaflet # pinned Leaflet 1.9.4 (css, js, marker images)
│   └── js/
│       ├── app.js     # state, map interactions, API calls, rendering
│       └── charts.js  # canvas orientation rose + bar lists
├── data/demos/        # bundled GraphML demo networks
├── scripts/
│   ├── build_demos.py # regenerate the bundled graphs
│   └── smoke_test.py  # end-to-end API check against a running server
├── docs/
│   └── screenshots/   # README images, captured from the running app
├── .github/workflows/ci.yml  # install → boot → smoke test on every push
├── .env.example       # every runtime switch, documented
├── requirements.txt
├── LICENSE
└── run.sh
```

Leaflet is vendored under `static/vendor/leaflet` (pinned at 1.9.4) instead of being pulled from a CDN, so the interface itself loads with no network access — only the base-map tiles need the internet.

### API

| Method | Route | Description |
| --- | --- | --- |
| `GET` | `/api/health` | OSMnx version, mirror, limits, available demos |
| `GET` | `/api/demos` | bundled datasets |
| `GET` | `/api/geocode?q=` | throttled Nominatim suggestions |
| `POST` | `/api/build` | queue a build job → `{job_id}` |
| `GET` | `/api/jobs/{id}` | job status, progress message, payload |
| `POST` | `/api/networks/{id}/route` | shortest path between two lat/lng points |
| `POST` | `/api/networks/{id}/isochrone` | distance- or time-truncated reach area |
| `POST` | `/api/networks/{id}/centrality` | sampled edge betweenness |
| `GET` | `/api/networks/{id}/export/{graphml,geojson,csv,png}` | downloads |

Building is asynchronous: a build can take seconds (cached/demo) to a minute (depending on the Overpass mirror), so the UI polls a job and streams progress messages ("Querying Overpass…", "Computing orientation entropy", …).

Upstream failures are translated into advice instead of raw OSMnx tracebacks: an empty Overpass answer, an unreachable or rate-limited mirror, a timeout and an oversized selection each get their own message with the next step to try. Only one analysis overlay is drawn at a time — running a route, a reach area or centrality clears the previous one — so the active result stays legible against the dimmed street layer.

Built networks live in an in-process LRU registry (8 graphs) with a signature-keyed payload cache; exports are written to `data/exports/`.

### Notes on the OSMnx usage

*   `ox.graph_from_place / _bbox / _point`, `ox.load_graphml` for demos.
    
*   `ox.stats.basic_stats` for the metric block; the area passed in is the convex hull of projected nodes, so densities are per covered area.
    
*   `ox.bearing.add_edge_bearings` + `ox.bearing.orientation_entropy` on the **undirected** view (bidirectional bearings, as OSMnx recommends).
    
*   `ox.truncate.truncate_graph_dist` for isochrones, with a concave hull (`shapely` 2.x) around reachable nodes; travel times use `ox.add_edge_speeds` / `add_edge_travel_times` for driving and fixed speeds for walking/cycling.
    
*   `nx.edge_betweenness_centrality(k=…)` on the simplified directed graph.
    
*   `ox.plot_graph` for the PNG export; `ox.save_graphml`, `ox.graph_to_gdfs` for the data exports.
    

* * *

## Regenerating the demo networks

```bash
./.venv/bin/python scripts/build_demos.py
```

## Checking a running instance

```bash
./.venv/bin/python scripts/smoke_test.py                                   # :8000
./.venv/bin/python scripts/smoke_test.py --url http://127.0.0.1:9000 --demo venice-walk
```

It exercises health, demos, an async demo build, the network payload, route, isochrone, centrality, all four exports and two validation paths, then exits non-zero if anything regressed. It only uses bundled demos, so it needs no Overpass access.

Edit the `DEMOS` list in that script to bundle different cities. Each demo is a GraphML file under `data/demos/`; delete one to have the script rebuild it.

* * *

## Limitations

*   Designed for exploration: single-process in-memory state, no auth, no database, no queue durability. Restart the server and loaded networks are gone (the exports and the OSMnx disk cache survive).
    
*   Areas are capped (`MAX_AREA_KM2`, radius ≤ 5 km) to keep the browser and the Overpass mirror happy; very large graphs are drawn with the first 60 000 edges.
    
*   Centrality is sampled (`k` pivots), so values are approximate by design.
    
*   Route travel times for driving rely on OSM `maxspeed` and OSMnx's fallbacks.
    

## Credits

*   [OSMnx](https://github.com/gboeing/osmnx) by Geoff Boeing — all of the geospatial heavy lifting, MIT licensed.
    
*   Street network data © OpenStreetMap contributors (ODbL).
    
*   Basemaps: Esri World Dark Gray Canvas / World Imagery, OpenStreetMap tiles.
    
*   Geocoding: Nominatim.
    
*   Map rendering: [Leaflet](https://leafletjs.com).
    

## License

[MIT](LICENSE) © 2026 Mohammed Kmail. Street-network data derived from OpenStreetMap stays under the ODbL — attribution is kept in the app footer, the exports and the [NOTICE](NOTICE) file.

## Contributing

Issues and pull requests are welcome — see [CONTRIBUTING.md](CONTRIBUTING.md) for the local loop (`./run.sh`, then `scripts/smoke_test.py` before you push). Everything CI runs can be run on your machine in one command.
