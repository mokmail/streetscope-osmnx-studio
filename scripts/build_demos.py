"""Pre-download a few small networks and save them as GraphML demo datasets.

Run once (needs network access to an Overpass API mirror):

    .venv/bin/python scripts/build_demos.py
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import osmnx as ox

ROOT = Path(__file__).resolve().parents[1]
DEMO_DIR = ROOT / "data" / "demos"
DEMO_DIR.mkdir(parents=True, exist_ok=True)

ox.settings.use_cache = True
ox.settings.cache_folder = str(ROOT / "cache")
ox.settings.overpass_url = os.environ.get(
    "OVERPASS_URL", "https://maps.mail.ru/osm/tools/overpass/api"
)
ox.settings.http_user_agent = "StreetScope/1.0 (OSMnx demo web app)"
ox.settings.overpass_rate_limit = False
ox.settings.requests_timeout = 180

DEMOS = [
    {
        "slug": "vienna-walk",
        "label": "Vienna — Innere Stadt",
        "blurb": "Ringstrasse and the old town, walk network",
        "point": (48.2084, 16.3721),
        "dist": 700,
        "network_type": "walk",
    },
    {
        "slug": "modena-walk",
        "label": "Modena — historic centre",
        "blurb": "Dense medieval core, walk network",
        "point": (44.6471, 10.9252),
        "dist": 550,
        "network_type": "walk",
    },
    {
        "slug": "modena-drive",
        "label": "Modena — ring roads",
        "blurb": "Arterials around the centre, drive network",
        "point": (44.6471, 10.9252),
        "dist": 1100,
        "network_type": "drive",
    },
    {
        "slug": "venice-walk",
        "label": "Venice — Cannaregio",
        "blurb": "Car-free canals and alleys, walk network",
        "point": (45.4408, 12.3285),
        "dist": 450,
        "network_type": "walk",
    },
    {
        "slug": "barcelona-grid",
        "label": "Barcelona — Eixample",
        "blurb": "Cerdà's famous grid, drive network",
        "point": (41.3918, 2.1650),
        "dist": 1000,
        "network_type": "drive",
    },
]

for demo in DEMOS:
    out = DEMO_DIR / f"{demo['slug']}.graphml"
    if out.exists():
        print(f"skip {out.name} (already built)")
        continue
    t0 = time.time()
    try:
        G = ox.graph_from_point(
            demo["point"],
            dist=demo["dist"],
            network_type=demo["network_type"],
            simplify=True,
        )
        ox.save_graphml(G, out)
        print(
            f"built {out.name}: {G.number_of_nodes()} nodes / "
            f"{G.number_of_edges()} edges in {time.time() - t0:.1f}s"
        )
    except Exception as exc:  # noqa: BLE001
        print(f"FAILED {demo['slug']}: {type(exc).__name__}: {exc}")
