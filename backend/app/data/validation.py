"""Dataset verification against the registry and the complete manifest.

Checks (each reported with a status; nothing is silently repaired):

* every manifest file of the active version and the shared folders exists;
* SHA-256 of committed (tracked) files matches the manifest (fast: ~43 MB in total);
* local-only traffic tables exist, have the manifest row count, 30 row groups and the
  required columns; their SHA-256 is checked only on request (``full=True``, ~1 GB);
* road identifiers of the traffic tables equal the network's ``sim_edge_index`` order
  (first interval) and every road of the simulated subnetwork is routable;
* timestamps are timezone-aware Asia/Dhaka and start at 2026-09-01 00:00.

Run from ``backend/``: ``../.venv/Scripts/python.exe -m app.data.validation [--full]``.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from pathlib import Path
from typing import Any

from app.data.context import TRAFFIC_TABLES, DatasetContext, load_context

REQUIRED_COLUMNS = {
    "historical_traffic": ["timestamp", "road_id", "avg_speed_kph", "flow_vph", "travel_time_sec",
                           "congestion_level", "congestion_class", "data_quality_flag",
                           "observation_age_intervals", "incident_active", "road_closed",
                           "free_flow_speed_kph", "capacity_vph", "effective_capacity_vph"],
    "traffic_features": ["timestamp", "road_id", "speed_kph", "speed_lag_5min", "speed_hist_same_slot"],
    "traffic_targets": ["timestamp", "road_id", "target_speed_5min", "target_speed_15min",
                        "target_speed_30min"],
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def _manifest_entries(ctx: DatasetContext) -> list[dict[str, Any]]:
    manifest = ctx.manifests_dir / "complete_dataset_manifest.json"
    entries = json.loads(manifest.read_text(encoding="utf-8"))["files"]
    syn = ctx.synthetic_dir.relative_to(ctx.repo_root).as_posix()
    shared = [ctx.processed_dir, ctx.supplementary_dir, ctx.derived_dir, ctx.scenarios_dir]
    shared_rel = [p.relative_to(ctx.repo_root).as_posix() for p in shared]
    keep = []
    for e in entries:
        rel = e["relative_path"]
        parent = rel.rsplit("/", 1)[0]
        if parent == syn or any(rel.startswith(s + "/") for s in shared_rel):
            keep.append(e)
    return keep


def verify(ctx: DatasetContext, *, checksums: bool = True, full: bool = False) -> dict[str, Any]:
    t0 = time.perf_counter()
    report: dict[str, Any] = {"dataset_version": ctx.version, "checks": []}

    def add(name: str, ok: bool | None, **details: Any) -> None:
        status = "pass" if ok else ("skipped" if ok is None else "fail")
        report["checks"].append({"check": name, "status": status, **details})

    entries = _manifest_entries(ctx)
    missing, bad, verified, local_only = [], [], 0, []
    for e in entries:
        path = ctx.repo_root / e["relative_path"]
        tracked = e.get("git_tracking_status") != "local_only_git_ignored"
        if not tracked:
            local_only.append(e)
        if not path.is_file():
            missing.append(e["relative_path"])
            continue
        if checksums and (tracked or full):
            if _sha256(path) != e["sha256"]:
                bad.append(e["relative_path"])
            else:
                verified += 1
    add("manifest_files_present", not missing, files=len(entries), missing=missing)
    add("manifest_sha256", (not bad) if checksums else None, verified=verified, mismatched=bad,
        scope="all files" if full else "committed files only")

    import pyarrow.parquet as pq

    for name in TRAFFIC_TABLES:
        path = ctx.table_path(name)
        if not path.is_file():
            add(f"{name}_available", False, path=str(path),
                hint="local-only file; rebuild with scripts/prepare_data.py --version v2.1 --seed 42")
            continue
        pf = pq.ParquetFile(path)
        cols = pf.schema_arrow.names
        expect_rows = next((e["row_count"] for e in local_only if e["relative_path"].endswith(f"/{name}.parquet")), None)
        miss = [c for c in REQUIRED_COLUMNS[name] if c not in cols]
        ok = (not miss and pf.metadata.num_row_groups == 30
              and (expect_rows is None or pf.metadata.num_rows == expect_rows))
        add(f"{name}_schema", ok, rows=pf.metadata.num_rows, expected_rows=expect_rows,
            row_groups=pf.metadata.num_row_groups, missing_columns=miss)

    if ctx.has_table("historical_traffic"):
        first = ctx.read_interval("historical_traffic", 0, ["road_id"])
        same = first["road_id"].tolist() == ctx.road_ids
        add("road_ids_match_sim_order", same, n_edges=ctx.n_edges)
        ts = first["timestamp"].iloc[0]
        add("timezone_asia_dhaka", str(ts.tz) == "Asia/Dhaka" and ts == ctx.start, first_timestamp=ts.isoformat())
    e = ctx.edges
    add("sim_edges_routable", bool(e["routable"].all()), n_edges=len(e))
    add("sim_edge_count", len(e) == 517, n_edges=len(e))
    report["status"] = "fail" if any(c["status"] == "fail" for c in report["checks"]) else "pass"
    report["duration_s"] = round(time.perf_counter() - t0, 3)
    return report


def main() -> None:
    full = "--full" in sys.argv
    report = verify(load_context(), checksums=True, full=full)
    print(json.dumps(report, indent=1))
    sys.exit(0 if report["status"] == "pass" else 1)


if __name__ == "__main__":
    main()
