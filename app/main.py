"""FastAPI application for StreetScope — the OSMnx web studio."""

from __future__ import annotations

import os
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

import osmnx as ox
import requests
from fastapi import Body, FastAPI, HTTPException, Query
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import networks as nw
from .config import (
    DEFAULT_CENTER,
    DEFAULT_ZOOM,
    DEMO_DIR,
    DEMO_META,
    MAX_AREA_KM2,
    MIRRORS,
    NETWORK_TYPES,
    STATIC_DIR,
    USER_AGENT,
)

# ---------------------------------------------------------------------------
# background jobs (building a network can take a while on a busy mirror)
# ---------------------------------------------------------------------------


class JobBoard:
    def __init__(self, workers: int = 3, ttl_seconds: int = 60 * 60) -> None:
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="build")
        self.ttl = ttl_seconds

    def submit(self, fn: Callable[[Callable[[str, float], None]], Any]) -> str:
        job_id = uuid.uuid4().hex[:12]
        job: dict[str, Any] = {
            "id": job_id,
            "status": "queued",
            "step": "Queued",
            "progress": 0.02,
            "result": None,
            "error": None,
            "created": time.time(),
        }
        with self._lock:
            self._jobs[job_id] = job
            self._prune()

        def progress(step: str, pct: float) -> None:
            job["step"] = step
            job["progress"] = max(0.02, min(0.99, float(pct)))
            if job["status"] == "queued":
                job["status"] = "running"

        def run() -> None:
            job["status"] = "running"
            try:
                job["result"] = fn(progress)
                job["progress"] = 1.0
                job["step"] = "Done"
                job["status"] = "done"
            except BaseException as exc:  # noqa: BLE001
                job["error"] = nw.describe_error(exc)
                job["status"] = "error"
                job["step"] = "Failed"

        self._pool.submit(run)
        return job_id

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._jobs.get(job_id)

    def _prune(self) -> None:
        cutoff = time.time() - self.ttl
        for key in [k for k, v in self._jobs.items() if v["created"] < cutoff]:
            self._jobs.pop(key, None)


jobs = JobBoard()

# ---------------------------------------------------------------------------
# geocoding (Nominatim, throttled to 1 request / second)
# ---------------------------------------------------------------------------
_geo_lock = threading.Lock()
_geo_last = 0.0
_geo_cache: dict[str, list[dict[str, Any]]] = {}


def nominatim_search(query: str, limit: int = 6) -> list[dict[str, Any]]:
    query = query.strip()
    if not query:
        return []
    key = f"{query.lower()}|{limit}"
    if key in _geo_cache:
        return _geo_cache[key]

    global _geo_last
    with _geo_lock:
        wait = 1.05 - (time.time() - _geo_last)
        if wait > 0:
            time.sleep(wait)
        _geo_last = time.time()

    try:
        response = requests.get(
            f"{ox.settings.nominatim_url}/search",
            params={
                "q": query,
                "format": "jsonv2",
                "limit": limit,
                "addressdetails": 1,
                "accept-language": "en",
            },
            headers={"User-Agent": USER_AGENT, "Referer": ox.settings.http_referer},
            timeout=20,
        )
        response.raise_for_status()
        raw = response.json()
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(502, f"Geocoder unavailable: {exc}") from exc

    results: list[dict[str, Any]] = []
    for item in raw:
        bbox = item.get("boundingbox")  # [south, north, west, east]
        results.append(
            {
                "title": item.get("display_name", "").split(",")[0],
                "display_name": item.get("display_name", ""),
                "lat": float(item.get("lat", 0)),
                "lon": float(item.get("lon", 0)),
                "bbox": [float(v) for v in bbox] if bbox else None,
                "type": item.get("type"),
                "category": item.get("category"),
                "importance": item.get("importance"),
            }
        )
    _geo_cache[key] = results
    if len(_geo_cache) > 200:
        _geo_cache.pop(next(iter(_geo_cache)))
    return results


# ---------------------------------------------------------------------------
# app
# ---------------------------------------------------------------------------
app = FastAPI(
    title="StreetScope — OSMnx Studio",
    description="An interactive web workbench for OSMnx street network analysis.",
    version="1.0.0",
)
app.add_middleware(GZipMiddleware, minimum_size=1024)


def require_entry(network_id: str) -> dict[str, Any]:
    try:
        return nw.get_entry(network_id)
    except nw.NetworkError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.get("/api/health")
def health() -> dict[str, Any]:
    bundled = sorted(p.stem for p in DEMO_DIR.glob("*.graphml"))
    return {
        "status": "ok",
        "osmnx_version": ox.__version__,
        "overpass_url": ox.settings.overpass_url,
        "mirrors": MIRRORS,
        "democache": bundled,
        "max_area_km2": MAX_AREA_KM2,
        "network_types": NETWORK_TYPES,
        "default_center": list(DEFAULT_CENTER),
        "default_zoom": DEFAULT_ZOOM,
        "cached_areas": len(nw.list_areas()),
        "time": int(time.time()),
    }


@app.get("/api/demos")
def demos() -> dict[str, Any]:
    available = {p.stem for p in DEMO_DIR.glob("*.graphml")}
    return {
        "demos": [
            {**demo, "available": demo["slug"] in available} for demo in DEMO_META
        ]
    }


# ---------------------------------------------------------------------------
# analysed areas kept on disk (reopen without downloading again)
# ---------------------------------------------------------------------------
@app.get("/api/areas")
def areas() -> dict[str, Any]:
    return {"areas": nw.list_areas()}


@app.get("/api/areas/{signature}")
def area_open(signature: str) -> dict[str, Any]:
    try:
        return nw.load_area(signature)
    except nw.NetworkError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.delete("/api/areas/{signature}")
def area_forget(signature: str) -> dict[str, Any]:
    return {"removed": nw.forget_area(signature), "signature": signature}


@app.get("/api/geocode")
def geocode(q: str = Query(..., min_length=2), limit: int = 6) -> dict[str, Any]:
    return {"query": q, "results": nominatim_search(q, min(limit, 10))}


@app.post("/api/build")
def build(spec: dict[str, Any] = Body(...)) -> dict[str, Any]:
    kind = spec.get("kind")
    if kind not in {"point", "bbox", "place", "demo"}:
        raise HTTPException(400, "kind must be one of point, bbox, place, demo")

    # Cheap input validation so obvious mistakes fail instantly.
    if kind == "bbox":
        bbox = spec.get("bbox") or []
        if len(bbox) != 4:
            raise HTTPException(400, "bbox must be [left, bottom, right, top]")
        left, bottom, right, top = (float(v) for v in bbox)
        if not (-180 <= left < right <= 180 and -90 <= bottom < top <= 90):
            raise HTTPException(400, "That bounding box is invalid.")
        lat_mid = (bottom + top) / 2
        area_km2 = (
            (right - left) * 111.32 * abs(cos(lat_mid)) * (top - bottom) * 110.57
        )
        if area_km2 > MAX_AREA_KM2:
            raise HTTPException(
                400,
                f"That area is {area_km2:,.0f} km². The limit for interactive use is "
                f"{MAX_AREA_KM2:,.0f} km² — drag a smaller box.",
            )
    if kind == "point":
        dist = float(spec.get("dist", 750))
        if not (60 <= dist <= 5000):
            raise HTTPException(400, "Radius must be between 60 m and 5000 m.")
        lat, lng = spec.get("center", [None, None])
        if lat is None or lng is None:
            raise HTTPException(400, "center must be [lat, lng]")

    job_id = jobs.submit(lambda progress: nw.build_network(spec, progress))
    return {"job_id": job_id}


def cos(value: float) -> float:
    import math

    return math.cos(math.radians(value))


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str) -> dict[str, Any]:
    job = jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "Unknown job")
    return {
        "id": job["id"],
        "status": job["status"],
        "step": job["step"],
        "progress": round(job["progress"], 3),
        "error": job["error"],
        "result": job["result"] if job["status"] == "done" else None,
    }


@app.get("/api/networks/{network_id}")
def network_payload(network_id: str) -> dict[str, Any]:
    entry = require_entry(network_id)
    return entry["payload"]


@app.delete("/api/networks/{network_id}")
def network_delete(network_id: str) -> dict[str, Any]:
    nw.registry.drop(network_id)
    return {"deleted": network_id}


@app.post("/api/networks/{network_id}/route")
def network_route(network_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    entry = require_entry(network_id)
    try:
        return nw.route(
            entry["G"],
            body.get("start"),
            body.get("end"),
            str(entry["payload"].get("network_type") or "drive"),
        )
    except nw.NetworkError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/networks/{network_id}/isochrone")
def network_isochrone(network_id: str, body: dict[str, Any] = Body(...)) -> dict[str, Any]:
    entry = require_entry(network_id)
    try:
        return nw.isochrone(
            entry["G"],
            body.get("origin"),
            mode=str(body.get("mode", "distance")),
            distance_m=float(body.get("distance_m", 500)),
            minutes=float(body.get("minutes", 10)),
            network_type=str(entry["payload"].get("network_type") or "walk"),
        )
    except nw.NetworkError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/networks/{network_id}/centrality")
def network_centrality(network_id: str, body: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    entry = require_entry(network_id)
    try:
        return nw.centrality(entry["G"], int(body.get("k", 80)))
    except nw.NetworkError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/networks/{network_id}/export/{fmt}")
def network_export(network_id: str, fmt: str) -> FileResponse:
    entry = require_entry(network_id)
    G = entry["G"]
    payload = entry["payload"]
    name = f"{network_id}-{(payload.get('info') or {}).get('title', 'network')}"
    name = "".join(ch if ch.isalnum() or ch in "-_ " else "-" for ch in name).replace(" ", "-")[:60]

    try:
        if fmt == "graphml":
            path = nw.export_graphml(G, name)
            media, filename = "application/graphml+xml", f"{name}.graphml"
        elif fmt == "geojson":
            path = nw.export_geojson(G, name)
            media, filename = "application/geo+json", f"{name}.geojson"
        elif fmt in {"csv", "stats"}:
            path = nw.export_stats_csv(payload, name)
            media, filename = "text/csv", f"{name}-stats.csv"
        elif fmt in {"png", "figure"}:
            path = nw.export_png(G, name, color_by_bearing=True, dark=True)
            media, filename = "image/png", f"{name}.png"
        else:
            raise HTTPException(400, "fmt must be graphml, geojson, csv or png")
    except nw.NetworkError as exc:
        raise HTTPException(400, str(exc)) from exc

    return FileResponse(path, media_type=media, filename=filename)


# ---------------------------------------------------------------------------
# static front-end
# ---------------------------------------------------------------------------
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/favicon.svg")
def favicon() -> FileResponse:
    return FileResponse(STATIC_DIR / "favicon.svg", media_type="image/svg+xml")


@app.exception_handler(nw.NetworkError)
def network_error_handler(_, exc: nw.NetworkError) -> JSONResponse:  # noqa: ANN001
    return JSONResponse({"detail": str(exc)}, status_code=400)


def main() -> None:  # pragma: no cover - convenience entry point
    import uvicorn

    uvicorn.run(
        "app.main:app",
        host=os.environ.get("HOST", "127.0.0.1"),
        port=int(os.environ.get("PORT", "8000")),
        reload=bool(os.environ.get("RELOAD")),
    )


if __name__ == "__main__":  # pragma: no cover
    main()
