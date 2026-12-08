#!/usr/bin/env python3
"""End-to-end smoke test for StreetScope.

Runs against a *live* server (default http://127.0.0.1:8000) and walks the whole
API surface with bundled demo data, so it needs no Overpass access:

    ./run.sh &                       # or: ./.venv/bin/python -m uvicorn app.main:app
    ./.venv/bin/python scripts/smoke_test.py

Exit code 0 means every check passed.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request

PASS = "\033[92m✔\033[0m"
FAIL = "\033[91m✘\033[0m"
failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    if condition:
        print(f"  {PASS} {label}" + (f" — {detail}" if detail else ""))
    else:
        print(f"  {FAIL} {label}" + (f" — {detail}" if detail else ""))
        failures.append(label)


def request(base: str, method: str, path: str, body: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base + path, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            raw = resp.read()
            ctype = resp.headers.get("content-type", "")
            payload = json.loads(raw) if "json" in ctype else raw
            return payload, resp.headers
    except urllib.error.HTTPError as exc:  # surface the API's message, not a traceback
        raise SystemExit(f"{method} {path} → HTTP {exc.code}: {exc.read()[:300]!r}")


def wait_for_job(base: str, job_id: str, limit: float = 240.0) -> dict:
    deadline = time.time() + limit
    while time.time() < deadline:
        job, _ = request(base, "GET", f"/api/jobs/{job_id}")
        if job["status"] in {"done", "error"}:
            return job
        time.sleep(0.3)
    raise SystemExit("build job did not finish in time")


def download(base: str, path: str) -> tuple[bytes, dict]:
    """Fetch an export as raw bytes (exports are not always JSON)."""
    req = urllib.request.Request(base + path)
    with urllib.request.urlopen(req, timeout=300) as resp:
        return resp.read(), dict(resp.headers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--demo", default="modena-walk")
    args = parser.parse_args()
    base = args.url.rstrip("/")

    print(f"StreetScope smoke test → {base}\n")

    print("health")
    health, _ = request(base, "GET", "/api/health")
    check("OSMnx is reported", bool(health.get("osmnx_version")), health.get("osmnx_version", ""))
    check("demo cache is not empty", bool(health.get("democache")), ", ".join(health.get("democache", [])))

    print("\ndemos")
    demos, _ = request(base, "GET", "/api/demos")
    available = [d["slug"] for d in demos["demos"] if d.get("available")]
    check("bundled demos listed", bool(available), ", ".join(available))
    if args.demo not in available:
        raise SystemExit(f"demo {args.demo!r} is not available — run scripts/build_demos.py")

    print("\nbuild")
    started, _ = request(base, "POST", "/api/build", {"kind": "demo", "slug": args.demo, "network_type": "walk"})
    job = wait_for_job(base, started["job_id"])
    check("job succeeds", job["status"] == "done", job.get("error") or job["step"])
    if job["status"] != "done":
        return 1
    payload = job["result"]
    network_id = payload["id"]
    stats = payload["stats"]
    check("payload has an id", bool(network_id), network_id)
    check("graph has nodes and edges", stats["n_nodes"] > 0 and stats["n_edges"] > 0,
          f"{stats['n_nodes']} nodes / {stats['n_edges']} edges")
    check("street length is measured", stats["street_length_km"] > 0, f"{stats['street_length_km']} km")
    check("orientation entropy computed", 0 < stats["orientation_entropy"] <= 3.6,
          f"{stats['orientation_entropy']} bits")
    check("charts are present", set(payload["charts"]) >= {"bearings", "degrees", "segments", "highways"})

    print("\nnetwork payload")
    full, _ = request(base, "GET", f"/api/networks/{network_id}")
    features = full["edges"]["features"]
    check("edges are GeoJSON LineStrings", features[0]["geometry"]["type"] == "LineString")
    node = features[0]["geometry"]["coordinates"][0]
    far = features[len(features) // 2]["geometry"]["coordinates"][-1]
    check("edges carry styling properties", "b" in features[0]["properties"])

    print("\nroute")
    route, _ = request(base, "POST", f"/api/networks/{network_id}/route",
                       {"start": [node[1], node[0]], "end": [far[1], far[0]]})
    check("route has geometry", route["geojson"]["features"][0]["geometry"]["type"] == "LineString")
    check("route distance is sane", route["distance_m"] > 0, f"{route['distance_m'] / 1000:.2f} km")
    check("circuity >= 1", route["circuity"] >= 1.0, f"{route['circuity']:.2f}")
    check("travel time is derived", route["duration_s"] > 0, f"{route['duration_s'] / 60:.1f} min")

    print("\nisochrone")
    iso, _ = request(base, "POST", f"/api/networks/{network_id}/isochrone",
                     {"origin": [node[1], node[0]], "mode": "distance", "distance_m": 500})
    check("reach polygon returned", iso["polygon"]["type"] in {"Polygon", "MultiPolygon"})
    check("reachable nodes counted", iso["n_nodes"] > 0, f"{iso['n_nodes']} nodes")
    check("reach area measured", iso["area_km2"] > 0, f"{iso['area_km2']} km²")

    print("\ncentrality")
    cen, _ = request(base, "POST", f"/api/networks/{network_id}/centrality", {"k": 40})
    check("every edge scored", len(cen["geojson"]["features"]) == stats["n_edges"],
          f"{len(cen['geojson']['features'])} features")
    check("scores are normalised", 0 <= cen["max"] <= 1.001, f"max {cen['max']:.4f}")

    print("\nexports")
    for fmt, magic in (("graphml", b"<"), ("geojson", b"{"), ("csv", None), ("png", b"\x89PNG")):
        path = f"/api/networks/{network_id}/export/{fmt}"
        data, headers = download(base, path)
        ok = len(data) > 200 and (magic is None or data[: len(magic)] == magic)
        check(f"{fmt} download", ok, f"{len(data) / 1024:.0f} KB · {headers.get('content-disposition', '')}")

    print("\nvalidation")
    req = urllib.request.Request(base + "/api/build", data=b'{"kind":"nope"}', method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        urllib.request.urlopen(req, timeout=30).close()
        check("bad build kind is rejected", False, "HTTP 200")
    except urllib.error.HTTPError as exc:
        check("bad build kind is rejected", exc.code == 400, f"HTTP {exc.code}")
    try:
        broken = urllib.request.Request(
            base + "/api/networks/does-not-exist/route",
            data=b'{"start":[0,0],"end":[0,0]}',
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(broken, timeout=30).close()
        check("unknown network is rejected", False, "HTTP 200")
    except urllib.error.HTTPError as exc:
        check("unknown network is rejected", exc.code == 404, f"HTTP {exc.code}")

    print()
    if failures:
        print(f"{len(failures)} check(s) failed: " + ", ".join(failures))
        return 1
    print("All checks passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
