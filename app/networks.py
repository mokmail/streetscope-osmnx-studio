"""Network building, analytics and export helpers built on top of OSMnx."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import threading
import time
import traceback
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
from shapely.geometry import MultiPoint, mapping

from .config import (
    AREA_DIR,
    DEMO_DIR,
    DEMO_META,
    EXPORT_DIR,
    MAX_EDGES_FOR_MAP,
    MAX_EDGES_TO_PERSIST,
    NETWORK_TYPES,
)

Progress = Callable[[str, float], None]

DEFAULT_SPEEDS = {"drive": 40.0, "drive_service": 40.0, "bike": 15.0, "walk": 4.8}


class NetworkError(RuntimeError):
    """Raised for user-facing problems (bad area, upstream failure, ...)."""


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def _noop(step: str, pct: float) -> None:  # pragma: no cover - trivial
    return None


def round_bbox(bbox: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    return tuple(round(v, 6) for v in bbox)  # type: ignore[return-value]


def coords(geom) -> list[list[float]]:
    """Round a shapely geometry's coordinates for compact JSON."""
    if geom is None:
        return []
    try:
        return [[round(x, 6), round(y, 6)] for x, y in geom.coords]
    except NotImplementedError:  # multi-part geometry
        parts: list[list[float]] = []
        for part in geom.geoms:
            parts.extend(coords(part))
        return parts


def geojson_edges(
    gdf,
    *,
    properties: dict[str, str] | None = None,
    simplify_tolerance: float | None = 0.00008,
) -> dict[str, Any]:
    """Serialize an edges GeoDataFrame as compact GeoJSON."""
    properties = properties or {}
    features = []
    geoms = gdf.geometry
    if simplify_tolerance and len(gdf) > 4000:
        geoms = geoms.simplify(simplify_tolerance, preserve_topology=False)
    columns = {alias: name for name, alias in properties.items() if name in gdf.columns}
    arrays = {alias: gdf[name].to_numpy() for alias, name in columns.items()}
    for idx, geom in enumerate(geoms):
        if geom is None or geom.is_empty:
            continue
        props: dict[str, Any] = {}
        for alias in columns:
            value = arrays[alias][idx]
            if isinstance(value, (np.floating, float)):
                props[alias] = None if math.isnan(value) else round(float(value), 1)
            elif isinstance(value, (np.integer, int)):
                props[alias] = int(value)
            elif isinstance(value, (list, tuple, np.ndarray)):
                props[alias] = list(value)
            else:
                props[alias] = value if not pd.isna(value) else None
            if isinstance(props.get(alias), float):
                props[alias] = round(props[alias], 4)
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords(geom)},
                "properties": props,
            }
        )
    return {"type": "FeatureCollection", "features": features}


def geojson_nodes(gdf) -> dict[str, Any]:
    features = []
    xs = gdf.geometry.x.to_numpy()
    ys = gdf.geometry.y.to_numpy()
    street_counts = (
        gdf["street_count"].to_numpy() if "street_count" in gdf.columns else None
    )
    for i in range(len(gdf)):
        features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [round(float(xs[i]), 6), round(float(ys[i]), 6)],
                },
                "properties": {
                    "sc": int(street_counts[i]) if street_counts is not None else None
                },
            }
        )
    return {"type": "FeatureCollection", "features": features}


def bearing_histogram(gdf, bins: int = 36, weight: str = "length") -> dict[str, Any]:
    """Area- (length-) weighted street orientation histogram, as OSMnx does it."""
    bearings = gdf["bearing"].to_numpy(dtype=float) % 180
    weights = (
        gdf[weight].to_numpy(dtype=float)
        if weight in gdf.columns
        else np.ones(len(gdf))
    )
    edges = np.linspace(0, 180, bins + 1)
    counts, _ = np.histogram(bearings, bins=edges, weights=weights)
    total = counts.sum() or 1.0
    values = counts / total
    return {
        "bins": bins,
        "step": 180 / bins,
        "values": [round(float(v), 5) for v in values],
        "entropy": None,
    }


def _histogram_counts(values: np.ndarray, bins: list[float]) -> list[int]:
    counts, _ = np.histogram(values, bins=bins)
    return [int(c) for c in counts]


# ---------------------------------------------------------------------------
# building
# ---------------------------------------------------------------------------
def _graph_from_spec(spec: dict[str, Any], progress: Progress) -> tuple[nx.MultiDiGraph, dict[str, Any]]:
    kind = spec.get("kind")
    network_type = spec.get("network_type", "walk")
    simplify = bool(spec.get("simplify", True))
    retain_all = bool(spec.get("retain_all", False))
    custom_filter = spec.get("custom_filter") or None
    if network_type not in NETWORK_TYPES:
        raise NetworkError(f"Unknown network type: {network_type}")

    if kind == "demo":
        slug = str(spec.get("slug", ""))
        meta = next((d for d in DEMO_META if d["slug"] == slug), None)
        path = DEMO_DIR / f"{slug}.graphml"
        if meta is None or not path.exists():
            raise NetworkError(
                "That demo dataset is not bundled with this installation. "
                "Run scripts/build_demos.py to download it."
            )
        progress("Loading bundled demo network", 0.15)
        G = ox.load_graphml(path)
        info = {
            "title": str(meta["label"]),
            "subtitle": str(meta["blurb"]),
            "source": "Bundled demo",
            "network_type": str(meta["network_type"]),
            "spec": {"kind": "demo", "slug": slug, "network_type": meta["network_type"]},
        }
        return G, info

    if kind == "place":
        bbox = spec.get("bbox")
        if bbox and len(bbox) == 4:
            left, bottom, right, top = (float(v) for v in bbox)
            progress("Querying Overpass for the selected boundary", 0.2)
            G = ox.graph_from_bbox(
                (left, bottom, right, top),
                network_type=network_type,
                simplify=simplify,
                retain_all=retain_all,
                custom_filter=custom_filter,
            )
            title = str(spec.get("title") or "Selected place")
        else:
            query = str(spec.get("query") or "").strip()
            if not query:
                raise NetworkError("Type a place name or pick one from the suggestions.")
            progress(f"Geocoding “{query}”", 0.1)
            progress("Querying Overpass for the place boundary", 0.25)
            G = ox.graph_from_place(
                query,
                network_type=network_type,
                simplify=simplify,
                retain_all=retain_all,
                custom_filter=custom_filter,
            )
            title = query
        info = {
            "title": title,
            "subtitle": f"{NETWORK_TYPES[network_type]['label']} network",
            "source": "OpenStreetMap · Overpass",
            "network_type": network_type,
            "spec": {k: v for k, v in spec.items() if k != "client"},
        }
        return G, info

    if kind == "bbox":
        left, bottom, right, top = (float(v) for v in spec.get("bbox", []))
        lat_mid = (bottom + top) / 2
        width_km = (right - left) * 111.32 * math.cos(math.radians(lat_mid))
        height_km = (top - bottom) * 110.57
        if width_km < 0.05 or height_km < 0.05:
            raise NetworkError("That selection is too small — drag a larger box on the map.")
        progress(
            f"Querying Overpass for a {width_km:.1f} × {height_km:.1f} km box", 0.25
        )
        G = ox.graph_from_bbox(
            (left, bottom, right, top),
            network_type=network_type,
            simplify=simplify,
            retain_all=retain_all,
            custom_filter=custom_filter,
        )
        info = {
            "title": str(spec.get("title") or "Custom area"),
            "subtitle": f"{width_km:.1f} × {height_km:.1f} km · {NETWORK_TYPES[network_type]['label'].lower()}",
            "source": "OpenStreetMap · Overpass",
            "network_type": network_type,
            "spec": {k: v for k, v in spec.items() if k != "client"},
        }
        return G, info

    if kind == "point":
        lat = float(spec.get("center", [0, 0])[0])
        lng = float(spec.get("center", [0, 0])[1])
        dist = float(spec.get("dist", 750))
        if not (-90 <= lat <= 90 and -180 <= lng <= 180):
            raise NetworkError("Pick a point on the map first.")
        radius_km = dist / 1000
        progress(f"Querying Overpass within {dist:.0f} m of the pin", 0.25)
        G = ox.graph_from_point(
            (lat, lng),
            dist=dist,
            network_type=network_type,
            simplify=simplify,
            retain_all=retain_all,
            custom_filter=custom_filter,
        )
        info = {
            "title": str(spec.get("title") or "Custom radius"),
            "subtitle": f"{radius_km:.2f} km radius · {NETWORK_TYPES[network_type]['label'].lower()}",
            "source": "OpenStreetMap · Overpass",
            "network_type": network_type,
            "spec": {k: v for k, v in spec.items() if k != "client"},
            "center": [lat, lng],
            "radius_m": dist,
        }
        return G, info

    raise NetworkError("Unknown area mode.")


# ---------------------------------------------------------------------------
# analytics
# ---------------------------------------------------------------------------
def analyse(G: nx.MultiDiGraph, info: dict[str, Any], progress: Progress) -> dict[str, Any]:
    progress("Preparing graph dataframes", 0.55)

    nodes, edges = ox.graph_to_gdfs(G)

    # Bearings power orientation entropy and the bearing-coloured map layer.
    try:
        ox.add_edge_bearings(G)
        nodes, edges = ox.graph_to_gdfs(G)
    except Exception:  # pragma: no cover - defensive
        pass

    progress("Computing network statistics", 0.7)

    # Area estimate: convex hull of the node locations, in a metric projection.
    area_m2 = 0.0
    try:
        Gp = ox.project_graph(G)
        pts = [data["x"] for _, data in Gp.nodes(data=True)]
        ys = [data["y"] for _, data in Gp.nodes(data=True)]
        if pts and ys:
            hull = MultiPoint(list(zip(pts, ys))).convex_hull
            area_m2 = float(hull.area)
    except Exception:  # pragma: no cover - defensive
        area_m2 = 0.0

    try:
        stats = ox.stats.basic_stats(G, area=area_m2 or None)
    except Exception:  # pragma: no cover - defensive
        stats = {}

    def num(key: str, default: float = 0.0) -> float:
        value = stats.get(key, default)
        try:
            if value is None or (isinstance(value, float) and math.isnan(value)):
                return default
            return float(value)
        except (TypeError, ValueError):
            return default

    progress("Measuring orientation entropy", 0.82)

    entropy = None
    entropy_norm = None
    try:
        # Entropy is bidirectional by nature: use the undirected view so each
        # street contributes one bearing instead of two reciprocal ones.
        G_undirected = ox.convert.to_undirected(G)
        entropy = float(ox.bearing.orientation_entropy(G_undirected, num_bins=36))
        entropy_norm = entropy / math.log(36)
    except Exception:  # pragma: no cover - defensive
        entropy = None

    bearings = bearing_histogram(edges, bins=36)
    bearings["entropy"] = None if entropy is None else round(entropy, 4)
    bearings["entropy_norm"] = None if entropy_norm is None else round(entropy_norm, 4)

    # Degree mix (how many streets meet at each node).
    street_counts = (
        nodes["street_count"].dropna().to_numpy()
        if "street_count" in nodes.columns
        else np.array([])
    )
    degree_bins = [0, 1, 2, 3, 4, 5, 6, 100]
    degree_labels = ["0", "1", "2", "3", "4", "5", "6+"]
    degree_values = _histogram_counts(street_counts, degree_bins) if street_counts.size else []

    # Segment length distribution.
    length_bins = [0, 25, 50, 100, 200, 400, 800, 1600, 100000]
    length_labels = ["<25 m", "25–50", "50–100", "100–200", "200–400", "400–800", "800–1600", "1.6 km+"]
    lengths = edges["length"].to_numpy(dtype=float) if "length" in edges.columns else np.array([])
    length_values = _histogram_counts(lengths, length_bins) if lengths.size else []

    weak_components = nx.number_weakly_connected_components(G)
    largest_share = 0.0
    if G.number_of_nodes():
        largest = max(nx.weakly_connected_components(G), key=len)
        largest_share = len(largest) / G.number_of_nodes()

    highway_types: dict[str, int] = {}
    if "highway" in edges.columns:
        def flatten(value: Any) -> list[str]:
            if isinstance(value, (list, tuple, np.ndarray)):
                out: list[str] = []
                for item in value:
                    out.extend(flatten(item))
                return out
            return [str(value)]

        for value in edges["highway"].tolist():
            for item in flatten(value):
                if item and item != "nan":
                    highway_types[item] = highway_types.get(item, 0) + 1
    top_highways = sorted(highway_types.items(), key=lambda kv: kv[1], reverse=True)[:6]

    payload_stats = {
        "n_nodes": int(G.number_of_nodes()),
        "n_edges": int(G.number_of_edges()),
        "total_length_km": round(num("street_length_total") / 1000, 2),
        "edge_length_km": round(num("edge_length_total") / 1000, 2),
        "street_length_km": round(num("street_length_total") / 1000, 2),
        "avg_segment_m": round(num("edge_length_avg"), 1),
        "avg_street_m": round(num("street_length_avg"), 1),
        "n_intersections": int(num("intersection_count")),
        "avg_degree": round(num("streets_per_node_avg"), 2),
        "intersection_density_km2": round(num("intersection_density_km"), 2),
        "street_density_km2": (
            round(num("street_length_total") / 1000 / (area_m2 / 1e6), 2)
            if area_m2
            else 0.0
        ),
        "node_density_km2": round(num("node_density_km"), 2),
        "circuity_avg": round(num("circuity_avg"), 3),
        "self_loop_pct": round(num("self_loop_proportion") * 100, 2),
        "area_km2": round(area_m2 / 1e6, 3),
        "orientation_entropy": None if entropy is None else round(entropy, 3),
        "orientation_entropy_norm": None if entropy_norm is None else round(entropy_norm, 3),
        "n_components": int(weak_components),
        "largest_component_pct": round(largest_share * 100, 1),
    }

    progress("Rendering map layers", 0.92)

    edges_gdf = edges
    truncated = len(edges_gdf) > MAX_EDGES_FOR_MAP
    if truncated:
        edges_gdf = edges_gdf.iloc[:MAX_EDGES_FOR_MAP]

    edge_props = {
        "length": "l",
        "bearing": "b",
        "highway": "hw",
        "name": "n",
        "speed_kph": "s",
    }
    edges_json = geojson_edges(edges_gdf, properties=edge_props)

    # Simplify the string/array attributes for transport.
    for feature in edges_json["features"]:
        props = feature["properties"]
        hw = props.get("hw")
        if isinstance(hw, list):
            props["hw"] = hw[0] if hw else None
        name = props.get("n")
        if isinstance(name, list):
            props["n"] = ", ".join(str(item) for item in name[:2])
        if isinstance(props.get("b"), (int, float)):
            props["b"] = round(float(props["b"]) % 360, 1)

    nodes_json = geojson_nodes(nodes) if len(nodes) <= 30_000 else None

    bounds = [
        [round(float(nodes.geometry.y.min()), 6), round(float(nodes.geometry.x.min()), 6)],
        [round(float(nodes.geometry.y.max()), 6), round(float(nodes.geometry.x.max()), 6)],
    ]

    charts = {
        "bearings": bearings,
        "degrees": {"labels": degree_labels, "values": degree_values},
        "segments": {"labels": length_labels, "values": length_values},
        "highways": {
            "labels": [item[0] if item[0] != "nan" else "unclassified" for item in top_highways],
            "values": [item[1] for item in top_highways],
        },
    }

    progress("Done", 1.0)

    return {
        "stats": payload_stats,
        "charts": charts,
        "edges": edges_json,
        "nodes": nodes_json,
        "bounds": bounds,
        "truncated": truncated,
        "info": info,
        "network_type": info.get("network_type"),
        "elapsed": None,
    }


# ---------------------------------------------------------------------------
# routing / isochrones / centrality
# ---------------------------------------------------------------------------
def _travel_time_setup(G: nx.MultiDiGraph, network_type: str) -> bool:
    """Make sure edges carry a ``travel_time`` (seconds) attribute."""
    try:
        probe = next(iter(G.edges(keys=True, data=True)))[3]
    except StopIteration:  # pragma: no cover - empty graph
        return False
    if "travel_time" in probe:
        return True

    # Slow modes should not inherit car-oriented maxspeed tags from OSM.
    if network_type in {"walk", "bike", "all", "all_private"}:
        speed = DEFAULT_SPEEDS.get(network_type, 4.8)
        for _u, _v, _k, data in G.edges(keys=True, data=True):
            data["speed_kph"] = speed
            data["travel_time"] = float(data.get("length", 0) or 0) / (
                speed * 1000 / 3600
            )
        return True

    try:
        ox.add_edge_speeds(G, fallback=DEFAULT_SPEEDS.get(network_type, 40.0))
        ox.add_edge_travel_times(G)
        return "travel_time" in next(iter(G.edges(keys=True, data=True)))[3]
    except Exception:  # pragma: no cover - defensive
        return False


def route(G: nx.MultiDiGraph, start: list[float], end: list[float], network_type: str) -> dict[str, Any]:
    if not start or not end:
        raise NetworkError("Pick a start and an end point on the map.")
    o = ox.nearest_nodes(G, X=float(start[1]), Y=float(start[0]))
    d = ox.nearest_nodes(G, X=float(end[1]), Y=float(end[0]))
    path = ox.routing.shortest_path(G, o, d, weight="length")
    if not path:
        raise NetworkError("No route exists between those two points on this network.")

    gdf = ox.routing.route_to_gdf(G, path, weight="length")
    distance = float(gdf["length"].sum())

    seconds = None
    has_time = _travel_time_setup(G, network_type)
    if has_time:
        try:
            seconds = float(
                sum(
                    G.get_edge_data(u, v, 0).get("travel_time", 0.0)
                    for u, v in zip(path[:-1], path[1:])
                )
            )
        except Exception:  # pragma: no cover - defensive
            seconds = None
    if seconds is None:
        speed = DEFAULT_SPEEDS.get(network_type, 30.0)
        seconds = distance / (speed * 1000 / 3600)

    straight = ox.distance.great_circle(
        float(start[0]), float(start[1]), float(end[0]), float(end[1])
    )
    return {
        "distance_m": round(distance, 1),
        "duration_s": round(seconds, 1),
        "straight_m": round(float(straight), 1),
        "circuity": round(distance / float(straight), 3) if straight else None,
        "n_nodes": len(path),
        "geojson": geojson_edges(
            gdf.assign(_route=1), properties={"length": "l", "_route": "r"}, simplify_tolerance=None
        ),
        "start": [float(start[0]), float(start[1])],
        "end": [float(end[0]), float(end[1])],
    }


def isochrone(
    G: nx.MultiDiGraph,
    origin: list[float],
    *,
    mode: str = "distance",
    distance_m: float = 500,
    minutes: float = 10,
    network_type: str = "walk",
) -> dict[str, Any]:
    node = ox.nearest_nodes(G, X=float(origin[1]), Y=float(origin[0]))
    weight = "length"
    limit = float(distance_m)
    if mode == "time":
        if not _travel_time_setup(G, network_type):
            raise NetworkError("Travel times are unavailable for this network.")
        weight = "travel_time"
        limit = float(minutes) * 60

    sub = ox.truncate.truncate_graph_dist(G, node, limit, weight=weight)
    if sub.number_of_nodes() == 0:
        raise NetworkError("Nothing is reachable within that budget.")

    sub_nodes, sub_edges = ox.graph_to_gdfs(sub)
    points = MultiPoint([(g.x, g.y) for g in sub_nodes.geometry])
    try:
        hull = points.concave_hull(ratio=0.25, allow_holes=False)
    except Exception:  # pragma: no cover - older shapely
        hull = points.convex_hull
    if hull.is_empty:
        raise NetworkError("Could not build a reachable area for that budget.")

    try:
        hull_metric, _ = ox.projection.project_geometry(hull, crs=sub_nodes.crs)
    except Exception:  # pragma: no cover - defensive
        hull_metric = hull
    area_km2 = float(hull_metric.area) / 1e6

    return {
        "mode": mode,
        "limit": round(limit, 1),
        "n_nodes": int(sub.number_of_nodes()),
        "n_edges": int(sub.number_of_edges()),
        "length_km": round(float(sub_edges["length"].sum()) / 1000, 2),
        "area_km2": round(area_km2, 3),
        "origin": [float(origin[0]), float(origin[1])],
        "polygon": mapping(hull),
        "geojson": geojson_edges(
            sub_edges, properties={"length": "l"}, simplify_tolerance=None
        ),
    }


def centrality(G: nx.MultiDiGraph, k: int = 80) -> dict[str, Any]:
    """Sampled edge betweenness centrality (Brandes with k pivots)."""
    simple = nx.DiGraph()
    for u, v, data in G.edges(data=True):
        length = float(data.get("length", 1.0) or 1.0)
        if simple.has_edge(u, v):
            if length < simple[u][v]["length"]:
                simple[u][v]["length"] = length
        else:
            simple.add_edge(u, v, length=length)

    n = simple.number_of_nodes()
    if n < 3:
        raise NetworkError("This network is too small for a centrality analysis.")
    k = max(5, min(int(k), n))
    values = nx.edge_betweenness_centrality(simple, k=k, weight="length", seed=42)
    peak = max(values.values()) or 1.0

    features = []
    for u, v, key, data in G.edges(keys=True, data=True):
        geom = data.get("geometry")
        value = values.get((u, v), 0.0) / peak
        name = data.get("name")
        if isinstance(name, (list, tuple)):
            name = name[0] if name else None
        features.append(
            {
                "type": "Feature",
                "geometry": (
                    {"type": "LineString", "coordinates": coords(geom)}
                    if geom is not None
                    else {
                        "type": "LineString",
                        "coordinates": [
                            [round(float(G.nodes[u]["x"]), 6), round(float(G.nodes[u]["y"]), 6)],
                            [round(float(G.nodes[v]["x"]), 6), round(float(G.nodes[v]["y"]), 6)],
                        ],
                    }
                ),
                "properties": {
                    "bc": round(float(value), 4),
                    "l": round(float(data.get("length", 0) or 0), 1),
                    "n": name,
                },
            }
        )
    ranked = sorted(features, key=lambda f: f["properties"]["bc"], reverse=True)[:5]
    return {
        "k": k,
        "n_nodes": n,
        "n_edges": len(features),
        "mean": round(float(np.mean(list(values.values()))), 5),
        "max": round(float(peak), 5),
        "geojson": {"type": "FeatureCollection", "features": features},
        "top_streets": [
            {
                "name": f["properties"].get("n") or "unnamed segment",
                "bc": f["properties"]["bc"],
                "length_m": f["properties"]["l"],
            }
            for f in ranked
        ],
    }


# ---------------------------------------------------------------------------
# exports
# ---------------------------------------------------------------------------
def export_graphml(G: nx.MultiDiGraph, name: str) -> Path:
    path = EXPORT_DIR / f"{name}.graphml"
    ox.save_graphml(G, path)
    return path


def export_geojson(G: nx.MultiDiGraph, name: str) -> Path:
    edges = ox.graph_to_gdfs(G, nodes=False)
    props = {
        "length": "length",
        "bearing": "bearing",
        "highway": "highway",
        "name": "name",
        "speed_kph": "speed_kph",
    }
    data = geojson_edges(edges, properties=props, simplify_tolerance=None)
    path = EXPORT_DIR / f"{name}.geojson"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def export_stats_csv(payload: dict[str, Any], name: str) -> Path:
    path = EXPORT_DIR / f"{name}-stats.csv"
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["metric", "value"])
    for key, value in payload["stats"].items():
        writer.writerow([key, value])
    writer.writerow([])
    writer.writerow(["street_orientation_deg", "share_of_length"])
    bins = payload["charts"]["bearings"]["values"]
    step = payload["charts"]["bearings"]["step"]
    for i, value in enumerate(bins):
        writer.writerow([round(i * step + step / 2, 1), value])
    path.write_text(buffer.getvalue(), encoding="utf-8")
    return path


def export_png(
    G: nx.MultiDiGraph,
    name: str,
    *,
    color_by_bearing: bool = True,
    dark: bool = True,
) -> Path:
    import matplotlib.pyplot as plt

    path = EXPORT_DIR / f"{name}.png"
    bg = "#0b0d12" if dark else "#ffffff"
    ink = "#8f9bb3" if dark else "#5b6577"
    edges = ox.graph_to_gdfs(G, nodes=False)
    if color_by_bearing and "bearing" in edges.columns:
        hues = (edges["bearing"].to_numpy(dtype=float) % 180) / 180.0
        # Self-loops and a few degenerate geometries carry no bearing at all.
        colors = [matplotlib_hue(h) if np.isfinite(h) else GREY for h in hues]
    else:
        colors = "#8b93a7"

    fig, ax = plt.subplots(figsize=(11, 11), dpi=200)
    fig.patch.set_facecolor(bg)
    ox.plot_graph(
        G,
        ax=ax,
        node_size=0,
        edge_color=colors,
        edge_linewidth=0.8,
        edge_alpha=0.9,
        bgcolor=bg,
        show=False,
        close=False,
    )

    # Brand the figure: the kmail ring sits next to the credit, so exported
    # plates carry the same co-branding as the app header.
    from matplotlib.patches import Arc, Circle

    ring_x, ring_y, ring_r = 0.938, 0.031, 0.0105
    fig.add_artist(
        Circle((ring_x, ring_y), ring_r, transform=fig.transFigure, fill=False,
               edgecolor="#e2001a", linewidth=1.9, clip_on=False)
    )
    fig.add_artist(
        Arc((ring_x, ring_y), ring_r * 2, ring_r * 2, angle=0, theta1=118, theta2=302,
            transform=fig.transFigure, edgecolor="#009245", linewidth=1.7, clip_on=False)
    )
    fig.text(
        0.923, 0.024, "StreetScope · a kmail studio",
        color=ink, fontsize=11, ha="right", va="bottom", family="DejaVu Sans",
    )
    fig.text(
        0.923, 0.049, f"OSMnx {ox.__version__} · © OpenStreetMap contributors",
        color=ink, fontsize=8, alpha=0.75, ha="right", va="bottom", family="DejaVu Sans",
    )

    fig.savefig(path, facecolor=bg, bbox_inches="tight", pad_inches=0.25)
    plt.close(fig)
    return path


GREY = (0.545, 0.576, 0.655)  # fallback colour for edges without a bearing


def matplotlib_hue(hue: float) -> tuple[float, float, float]:
    """HSV (h in 0..1, s=0.72, v=0.98) to RGB without importing colorsys twice."""
    import colorsys

    return colorsys.hsv_to_rgb(float(hue), 0.72, 0.98)


# ---------------------------------------------------------------------------
# registry of built networks (in-process LRU cache)
# ---------------------------------------------------------------------------
class NetworkRegistry:
    """Two-tier cache: live graphs in memory, analysed areas on disk.

    Every build gets a signature derived from its request spec. The signature
    addresses a folder under ``data/areas`` holding the analysis payload and the
    GraphML of the graph, so an area that was analysed yesterday opens instantly
    today — no Overpass round-trip, and routing/centrality keep working across
    restarts.
    """

    INDEX_NAME = "index.json"

    def __init__(self, max_items: int = 8) -> None:
        self._items: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._lock = threading.Lock()
        self._index_lock = threading.Lock()
        self.max_items = max_items
        self._build_cache: dict[str, dict[str, Any]] = {}

    # -- payload cache keyed by request signature -------------------------
    def signature(self, spec: dict[str, Any]) -> str:
        clean = {k: v for k, v in spec.items() if k not in {"client", "request_id"}}
        blob = json.dumps(clean, sort_keys=True, default=str)
        return hashlib.sha1(blob.encode()).hexdigest()[:16]

    # -- disk layout ------------------------------------------------------
    def area_dir(self, signature: str) -> Path:
        return AREA_DIR / signature

    def payload_path(self, signature: str) -> Path:
        return self.area_dir(signature) / "payload.json"

    def graph_path(self, signature: str) -> Path:
        return self.area_dir(signature) / "graph.graphml"

    def cached_payload(self, signature: str) -> dict[str, Any] | None:
        """Return the analysed payload for a signature, memory first, then disk."""
        cached = self._build_cache.get(signature)
        if cached is not None:
            entry = self.get(cached["id"])
            if entry is not None:
                payload = json.loads(json.dumps(cached["payload"]))
                payload["cached"] = True
                payload["cache_source"] = "memory"
                return payload
            self._build_cache.pop(signature, None)

        path = self.payload_path(signature)
        if not path.exists():
            return None
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None

        network_id = payload.get("id")
        if not network_id:
            return None
        if self.get(network_id) is None:
            graph_file = self.graph_path(signature)
            if not graph_file.exists():
                return None
            try:
                G = ox.load_graphml(graph_file)
            except Exception:  # noqa: BLE001 - a stale file should only cost a rebuild
                return None
            self.add(
                network_id,
                {
                    "G": G,
                    "payload": payload,
                    "created": time.time(),
                    "title": (payload.get("info") or {}).get("title"),
                },
            )
        payload = json.loads(json.dumps(payload))
        payload["cached"] = True
        payload["cache_source"] = "disk"
        return payload

    def remember(
        self,
        signature: str,
        network_id: str,
        payload: dict[str, Any],
        graph: nx.MultiDiGraph | None = None,
        spec: dict[str, Any] | None = None,
    ) -> None:
        self._build_cache[signature] = {"id": network_id, "payload": payload}
        if len(self._build_cache) > 32:
            self._build_cache.pop(next(iter(self._build_cache)))
        try:
            self._persist(signature, payload, graph, spec)
        except Exception:  # noqa: BLE001 - caching must never break a build
            traceback.print_exc()

    def _persist(
        self,
        signature: str,
        payload: dict[str, Any],
        graph: nx.MultiDiGraph | None,
        spec: dict[str, Any] | None,
    ) -> None:
        folder = self.area_dir(signature)
        folder.mkdir(parents=True, exist_ok=True)
        stored = {k: v for k, v in payload.items() if k not in {"cached", "cache_source"}}
        tmp = folder / "payload.json.tmp"
        tmp.write_text(json.dumps(stored, default=str), encoding="utf-8")
        tmp.replace(self.payload_path(signature))

        if graph is not None and graph.number_of_edges() <= MAX_EDGES_TO_PERSIST:
            ox.save_graphml(graph, self.graph_path(signature))

        info = payload.get("info") or {}
        stats = payload.get("stats") or {}
        entry = {
            "signature": signature,
            "id": payload.get("id"),
            "title": info.get("title"),
            "subtitle": info.get("subtitle"),
            "source": info.get("source"),
            "network_type": payload.get("network_type"),
            "spec": spec or info.get("spec"),
            "nodes": stats.get("n_nodes"),
            "edges": stats.get("n_edges"),
            "length_km": stats.get("street_length_km"),
            "area_km2": stats.get("area_km2"),
            "built_at": payload.get("built_at"),
            "has_graph": self.graph_path(signature).exists(),
        }
        with self._index_lock:
            index = self._read_index()
            index[signature] = entry
            index_path = AREA_DIR / self.INDEX_NAME
            tmp_index = index_path.with_suffix(".json.tmp")
            tmp_index.write_text(json.dumps(index, indent=1, default=str), encoding="utf-8")
            tmp_index.replace(index_path)

    def _read_index(self) -> dict[str, Any]:
        index_path = AREA_DIR / self.INDEX_NAME
        if not index_path.exists():
            return {}
        try:
            return json.loads(index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    def list_areas(self) -> list[dict[str, Any]]:
        """Analysed areas that are still loadable, newest first."""
        areas = []
        for entry in self._read_index().values():
            signature = entry.get("signature")
            if not signature or not self.payload_path(signature).exists():
                continue
            entry = dict(entry)
            entry["has_graph"] = self.graph_path(signature).exists()
            areas.append(entry)
        areas.sort(key=lambda item: item.get("built_at") or 0, reverse=True)
        return areas

    def forget_area(self, signature: str) -> bool:
        folder = self.area_dir(signature)
        removed = False
        for name in ("payload.json", "graph.graphml"):
            path = folder / name
            if path.exists():
                path.unlink()
                removed = True
        with self._index_lock:
            index = self._read_index()
            if index.pop(signature, None) is not None:
                index_path = AREA_DIR / self.INDEX_NAME
                index_path.write_text(json.dumps(index, indent=1, default=str), encoding="utf-8")
        return removed

    # -- graphs -----------------------------------------------------------
    def add(self, network_id: str, entry: dict[str, Any]) -> None:
        with self._lock:
            self._items[network_id] = entry
            self._items.move_to_end(network_id)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def get(self, network_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._items.get(network_id)
            if entry is not None:
                self._items.move_to_end(network_id)
            return entry

    def drop(self, network_id: str) -> None:
        with self._lock:
            self._items.pop(network_id, None)


registry = NetworkRegistry()


# ---------------------------------------------------------------------------
# orchestration
# ---------------------------------------------------------------------------
def build_network(spec: dict[str, Any], progress: Progress = _noop) -> dict[str, Any]:
    started = time.time()
    signature = registry.signature(spec)

    cached = registry.cached_payload(signature)
    if cached is not None:
        source = cached.get("cache_source", "memory")
        progress(
            "Loaded from the area cache" if source == "disk" else "Loaded from memory cache",
            1.0,
        )
        return cached

    try:
        G, info = _graph_from_spec(spec, progress)
    except NetworkError:
        raise
    except Exception as exc:  # noqa: BLE001 - surface a readable message
        raise NetworkError(describe_error(exc)) from exc

    if G.number_of_nodes() == 0:
        raise NetworkError(
            "That area returned an empty street network. Try a larger area or a different network type."
        )

    payload = analyse(G, info, progress)
    payload["built_at"] = int(time.time())
    payload["elapsed"] = round(time.time() - started, 1)
    payload["id"] = hashlib.sha1(f"{signature}-{time.time()}".encode()).hexdigest()[:12]
    payload["cached"] = False

    registry.add(
        payload["id"],
        {
            "G": G,
            "payload": payload,
            "created": time.time(),
            "title": info.get("title"),
        },
    )
    registry.remember(signature, payload["id"], payload, graph=G, spec=spec)
    return payload


def get_entry(network_id: str) -> dict[str, Any]:
    entry = registry.get(network_id)
    if entry is None:
        raise NetworkError("That network is no longer loaded — build it again to keep exploring.")
    return entry


def list_areas() -> list[dict[str, Any]]:
    """Previously analysed areas that can be reopened without a download."""
    return registry.list_areas()


def load_area(signature: str) -> dict[str, Any]:
    """Reopen a cached area by signature (memory or disk)."""
    payload = registry.cached_payload(signature)
    if payload is None:
        raise NetworkError(
            "That area is not in the cache any more — run the build again to re-download it."
        )
    return payload


def forget_area(signature: str) -> bool:
    return registry.forget_area(signature)


def describe_error(exc: BaseException) -> str:
    """Turn upstream OSMnx / Overpass failures into something a user can act on."""
    if isinstance(exc, NetworkError):
        return str(exc)

    text = f"{type(exc).__name__}: {exc}"
    lowered = text.lower()

    if "no data elements" in lowered or "no elements" in lowered:
        return (
            "Overpass returned no streets for that area. Widen the radius or box, "
            "pick a different network type, or try one of the bundled demos."
        )
    if any(
        token in lowered
        for token in (
            "maxretryerror",
            "connectionrefused",
            "connectionpool",
            "nameresolution",
            "newconnectionerror",
            "failed to establish",
        )
    ):
        return (
            "Could not reach the Overpass API. Check your connection, then retry — "
            "or load a demo network, which needs no download."
        )
    if any(
        token in lowered
        for token in ("timeout", "timedout", "readtimeout", "504", "gateway")
    ):
        return (
            "The Overpass mirror took too long to answer. Retry in a moment, or "
            "point OVERPASS_URL at a different mirror."
        )
    if any(
        token in lowered
        for token in ("429", "too many requests", "rate limit", "rate-limit")
    ):
        return (
            "The Overpass mirror is rate-limiting this machine. Wait a minute, or "
            "set OVERPASS_URL to a different mirror."
        )
    if "nominatim" in lowered or "geocode" in lowered:
        return "The place search service is unavailable right now. Try again shortly."
    if any(token in lowered for token in ("memoryerror", "too large", "recursion")):
        return (
            "That area is too big to model in the browser. Select a smaller box or "
            "radius."
        )
    if "403" in lowered or "forbidden" in lowered or "banned" in lowered:
        return (
            "The Overpass mirror refused the request (403 / banned). It may be "
            "blocking shared IP ranges — point OVERPASS_URL at another mirror."
        )
    if "not found" in lowered:
        return (
            "No data came back for that area — try a different place, a larger box "
            "or a bundled demo."
        )
    if "status code 5" in lowered or "overpassstatus" in lowered:
        return "The Overpass mirror failed on its side. Retry, or try another mirror."

    traceback.print_exc()
    return f"Unexpected error: {exc}"
