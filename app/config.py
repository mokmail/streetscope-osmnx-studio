"""Runtime configuration for StreetScope.

Everything that touches the outside world (Overpass mirror, Nominatim, cache
folders) is configured here so the rest of the app stays declarative.
"""

from __future__ import annotations

import os
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # must happen before anything imports pyplot

import osmnx as ox  # noqa: E402

BASE_DIR = Path(__file__).resolve().parents[1]
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
DEMO_DIR = DATA_DIR / "demos"
EXPORT_DIR = DATA_DIR / "exports"
CACHE_DIR = BASE_DIR / "cache"
# Analysed areas kept across restarts: payload.json + graph.graphml per build
# signature, plus an index so the UI can list them.
AREA_DIR = DATA_DIR / "areas"

for folder in (DEMO_DIR, EXPORT_DIR, CACHE_DIR, AREA_DIR):
    folder.mkdir(parents=True, exist_ok=True)

# Local overrides live in `.env` next to the repository root (see
# `.env.example`). python-dotenv is optional: exported variables work too.
try:  # pragma: no cover - trivial glue
    from dotenv import load_dotenv

    load_dotenv(BASE_DIR / ".env")
except ImportError:  # pragma: no cover
    pass

# Overpass mirrors. Several public instances ban datacenter / shared IPs, so a
# comma separated list can be supplied via the OVERPASS_URL environment
# variable; the first entry is the one OSMnx talks to for the process lifetime.
DEFAULT_MIRRORS = [
    "https://overpass-api.de/api",
    "https://overpass.kumi.systems/api",
    "https://maps.mail.ru/osm/tools/overpass/api",
]
MIRRORS = [
    url.strip().rstrip("/")
    for url in os.environ.get("OVERPASS_URL", ",".join(DEFAULT_MIRRORS)).split(",")
    if url.strip()
]

USER_AGENT = os.environ.get(
    "OSMNX_USER_AGENT",
    "StreetScope/1.0 (OSMnx web studio; https://github.com/gboeing/osmnx)",
)

ox.settings.use_cache = True
ox.settings.cache_folder = str(CACHE_DIR)
ox.settings.overpass_url = MIRRORS[0]
ox.settings.http_user_agent = USER_AGENT
ox.settings.http_referer = "https://github.com/gboeing/osmnx"
ox.settings.overpass_rate_limit = False
ox.settings.requests_timeout = int(os.environ.get("OSMNX_TIMEOUT", "180"))
ox.settings.log_console = False
ox.settings.nominatim_url = os.environ.get(
    "NOMINATIM_URL", "https://nominatim.openstreetmap.org"
)

# Guard rails so a stray drag on the map cannot ask for a continent.
MAX_AREA_KM2 = float(os.environ.get("MAX_AREA_KM2", "60"))
MAX_EDGES_FOR_MAP = 60_000
# Graphs above this size are not written to the area cache (payload only).
MAX_EDGES_TO_PERSIST = 80_000

# Vienna is the home city of the studio, so the app opens there.
DEFAULT_CENTER = (48.2084, 16.3721)  # Stephansplatz
DEFAULT_ZOOM = 15

NETWORK_TYPES: dict[str, dict[str, str]] = {
    "walk": {
        "label": "Walk",
        "hint": "Pedestrian paths, footways, plazas — one-way rules ignored.",
    },
    "drive": {
        "label": "Drive",
        "hint": "Routable roads only; service roads and parking aisles excluded.",
    },
    "bike": {
        "label": "Bike",
        "hint": "Cycleways plus streets that tolerate bicycles.",
    },
    "drive_service": {
        "label": "Service",
        "hint": "Drive network including alleys, driveways and service roads.",
    },
    "all_private": {
        "label": "All + private",
        "hint": "Everything routable, including private access ways.",
    },
    "all": {
        "label": "All",
        "hint": "Every OSM way, including paths that are not really routable.",
    },
}

DEMO_META: list[dict[str, object]] = [
    {
        "slug": "vienna-walk",
        "label": "Vienna — Innere Stadt",
        "blurb": "Ringstrasse and the old town · walk · default",
        "network_type": "walk",
        "center": [48.2084, 16.3721],
        "default": True,
    },
    {
        "slug": "modena-walk",
        "label": "Modena — historic centre",
        "blurb": "Dense medieval core · walk",
        "network_type": "walk",
        "center": [44.6471, 10.9252],
    },
    {
        "slug": "modena-drive",
        "label": "Modena — ring roads",
        "blurb": "Arterials around the centre · drive",
        "network_type": "drive",
        "center": [44.6471, 10.9252],
    },
    {
        "slug": "venice-walk",
        "label": "Venice — Cannaregio",
        "blurb": "Car-free canals and alleys · walk",
        "network_type": "walk",
        "center": [45.4408, 12.3285],
    },
    {
        "slug": "barcelona-grid",
        "label": "Barcelona — Eixample",
        "blurb": "Cerdà's famous grid · drive",
        "network_type": "drive",
        "center": [41.3918, 2.1650],
    },
]
