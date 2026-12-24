"""Build the offline street-context layer for the web map.

Reads the OpenStreetMap-derived study network (datasets/processed/road_edges.geojson), keeps one
geometry per undirected street, rounds coordinates to ~1 m and keeps only a class rank. The result
is a static asset (frontend/public/context-roads.geojson) so the map shows real streets without a
tile server and without asking the API for 8 MB of geometry.

Data: (c) OpenStreetMap contributors, ODbL 1.0. Display only; routing uses the API.

    python scripts/build_context_layer.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "datasets" / "processed" / "road_edges.geojson"
OUT = ROOT / "frontend" / "public" / "context-roads.geojson"

# 3 = arterial, 2 = collector, 1 = local, 0 = minor
RANK = {
    "motorway": 3, "motorway_link": 3, "trunk": 3, "trunk_link": 3, "primary": 3, "primary_link": 3,
    "secondary": 2, "secondary_link": 2, "tertiary": 2, "tertiary_link": 2,
    "unclassified": 1, "residential": 1, "road": 1,
    "living_street": 0,
}


def main() -> None:
    data = json.loads(SRC.read_text(encoding="utf-8"))
    seen: set[tuple[int, int, int]] = set()
    features = []
    for f in data["features"]:
        p = f["properties"]
        u, v, k = int(p["source_node"]), int(p["target_node"]), int(p.get("edge_key") or 0)
        key = (min(u, v), max(u, v), k)
        if key in seen:
            continue
        seen.add(key)
        coords = [[round(x, 5), round(y, 5)] for x, y in f["geometry"]["coordinates"]]
        dedup = [c for i, c in enumerate(coords) if i == 0 or c != coords[i - 1]]
        if len(dedup) < 2:
            continue
        features.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": dedup},
                         "properties": {"c": RANK.get(p.get("highway_class"), 1)}})
    out = {"type": "FeatureCollection",
           "attribution": "(c) OpenStreetMap contributors, ODbL 1.0 (display only)",
           "features": features}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"{len(features)} streets -> {OUT.relative_to(ROOT)} ({OUT.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
