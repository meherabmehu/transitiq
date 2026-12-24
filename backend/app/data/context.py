"""Dataset context: the single entry point from the backend to the TransitIQ datasets.

The context resolves every path through ``datasets/dataset_registry.json`` (never a
hard-coded ``v2_1``), loads the small static tables on demand, reads the large traffic
tables one row group (one day) at a time with explicit column selection, and keeps a
replay clock.

Time semantics (exposed in every payload that carries traffic data):

* **replay time**: a timestamp of the stored SYNTHETIC V2.1 history (September 2026,
  Asia/Dhaka). The replay clock maps wall-clock seconds to replay intervals. It is not
  live Dhaka traffic.
* **simulation time**: the clock of an interactive engine run (simulation service).
* **wall-clock time**: the server's real time (request timestamps, logs).

Missing data is never replaced with invented values: reading a missing table raises
:class:`DatasetUnavailableError` (HTTP 503 ``DATASET_UNAVAILABLE``).
"""

from __future__ import annotations

import json
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from app.core.errors import AppError

TRAFFIC_TABLES = ("historical_traffic", "traffic_features", "traffic_targets")
INTERVAL_MINUTES = 5
INTERVALS_PER_DAY = 24 * 60 // INTERVAL_MINUTES
TIMEZONE = "Asia/Dhaka"
#: Columns that are simulator ground truth or privileged simulator state. They are used for
#: evaluation only and must never appear in a public response or as a prediction input.
SIMULATOR_ONLY_COLUMNS = frozenset({
    "true_speed_kph", "true_travel_time_sec", "true_queue_vehicles", "true_congestion_class",
    "true_travel_time_index", "true_standstill", "running_time_sec", "signal_delay_sec",
    "queue_delay_sec", "queue_length_vehicles", "volume_capacity_ratio",
    "occupancy_start_vehicles", "running_vehicles", "target_true_speed_15min",
})


class DatasetUnavailableError(AppError):
    def __init__(self, what: str, path: Path | str | None = None, hint: str | None = None) -> None:
        details: dict[str, Any] = {"dataset": what}
        if path is not None:
            details["path"] = str(path)
        details["hint"] = hint or (
            "rebuild local-only files with: python scripts/prepare_data.py --version v2.1 --seed 42 "
            "(see docs/reproducibility.md)"
        )
        super().__init__(503, "DATASET_UNAVAILABLE", f"Dataset '{what}' is not available.", details)


@dataclass
class ReplayClock:
    """Maps wall-clock time to an interval of the stored synthetic history.

    ``speed`` = replay seconds per wall second (1.0 = one 5-min interval every 300 s;
    0 = frozen). The replay loops over the history so a demo never runs out of data.
    """

    start_interval: int
    n_intervals: int
    speed: float = 1.0
    _anchor_wall: float = field(default_factory=time.monotonic)
    _anchor_interval: float = field(init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def __post_init__(self) -> None:
        self._anchor_interval = float(self.start_interval)

    def current_interval(self) -> int:
        with self._lock:
            elapsed = (time.monotonic() - self._anchor_wall) * self.speed / (INTERVAL_MINUTES * 60)
            return int(self._anchor_interval + elapsed) % self.n_intervals

    def set(self, interval: int, speed: float | None = None) -> None:
        if not 0 <= interval < self.n_intervals:
            raise AppError(422, "VALIDATION_ERROR", "interval outside the stored history.",
                           {"interval": interval, "n_intervals": self.n_intervals})
        with self._lock:
            self._anchor_wall = time.monotonic()
            self._anchor_interval = float(interval)
            if speed is not None:
                if speed < 0 or speed > 3600:
                    raise AppError(422, "VALIDATION_ERROR", "speed must be in [0, 3600].",
                                   {"speed": speed})
                self.speed = float(speed)


class DatasetContext:
    """Resolved dataset paths, static tables and row-group access to the traffic tables."""

    def __init__(self, repo_root: Path, registry_path: Path, version: str | None = None,
                 replay_start: str | None = None, replay_speed: float = 1.0,
                 cache_days: int = 4) -> None:
        self.repo_root = Path(repo_root).resolve()
        self.registry_path = registry_path if registry_path.is_absolute() else self.repo_root / registry_path
        if not self.registry_path.is_file():
            raise DatasetUnavailableError("dataset_registry", self.registry_path,
                                          "the registry is committed; check TRANSITIQ_PROJECT_ROOT")
        self.registry: dict[str, Any] = json.loads(self.registry_path.read_text(encoding="utf-8"))
        self.version = version or self.registry["recommended_application_dataset"]
        paths = self.registry["dataset_paths"]
        if self.version not in paths:
            raise AppError(500, "CONFIGURATION_ERROR", "unknown dataset version",
                           {"version": self.version, "known": [k for k in paths if k != "shared"]})
        shared = paths["shared"]
        p = lambda rel: self.repo_root / rel  # noqa: E731
        self.synthetic_dir = p(paths[self.version]["synthetic"])
        self.validation_dir = p(paths[self.version]["validation"])
        self.processed_dir = p(shared["road_network"])
        self.supplementary_dir = p(shared["supplementary"])
        self.derived_dir = p(shared["derived"])
        self.scenarios_dir = p(shared["scenarios"])
        self.manifests_dir = self.repo_root / "datasets" / "manifests"
        self._cache: OrderedDict[tuple, pd.DataFrame] = OrderedDict()
        self.cache_stats: dict[str, int] = {"hits": 0, "misses": 0}
        self._cache_days = max(1, cache_days)
        self._cache_lock = threading.Lock()
        self._pf_lock = threading.Lock()
        self._pf: dict[str, Any] = {}
        self.start = pd.Timestamp("2026-09-01T00:00:00", tz=TIMEZONE)
        self.n_intervals = 30 * INTERVALS_PER_DAY
        start_i = self.interval_of(pd.Timestamp(replay_start)) if replay_start else 27 * INTERVALS_PER_DAY + 96
        self.clock = ReplayClock(start_i, self.n_intervals, replay_speed)

    # ---- identifiers ---------------------------------------------------------------------
    @cached_property
    def edges(self) -> pd.DataFrame:
        """Simulated subnetwork edges in ``sim_edge_index`` order (517 rows)."""
        cols = ["road_id", "source_node", "target_node", "edge_key", "road_name", "highway_class",
                "road_type", "length_m", "lanes", "free_flow_speed_kph", "free_flow_time_sec",
                "capacity_vph", "storage_capacity_veh", "oneway", "access", "is_restricted",
                "routable", "geometry", "in_sim_subnetwork", "sim_edge_index"]
        e = self.read_static("road_edges", self.processed_dir / "road_edges.parquet", cols)
        e = e[e["in_sim_subnetwork"]].sort_values("sim_edge_index").reset_index(drop=True)
        if not (e["sim_edge_index"].to_numpy() == np.arange(len(e))).all():
            raise AppError(500, "DATASET_INTEGRITY", "sim_edge_index is not dense 0..n-1")
        att = self.read_static("road_attributes_v2", self.synthetic_dir / "road_attributes_v2.parquet",
                               ["road_id", "cluster_id", "is_junction_connector", "control_type",
                                "phases", "capacity_v2_vph", "storage_v2_veh"])
        e = e.merge(att, on="road_id", how="left", validate="one_to_one")
        return e

    @cached_property
    def road_ids(self) -> list[str]:
        return self.edges["road_id"].tolist()

    @cached_property
    def sim_index(self) -> dict[str, int]:
        return {r: i for i, r in enumerate(self.road_ids)}

    @property
    def n_edges(self) -> int:
        return len(self.road_ids)

    @cached_property
    def nodes(self) -> pd.DataFrame:
        return self.read_static("road_nodes", self.processed_dir / "road_nodes.parquet",
                                ["node_id", "lat", "lon", "street_count", "highway_tag",
                                 "in_sim_subnetwork", "is_junction"])

    # ---- time ----------------------------------------------------------------------------
    def interval_of(self, ts: pd.Timestamp | str) -> int:
        ts = pd.Timestamp(ts)
        if ts.tzinfo is None:
            raise AppError(422, "VALIDATION_ERROR", "timestamps must carry a UTC offset",
                           {"timestamp": str(ts)})
        i = int((ts.tz_convert(TIMEZONE) - self.start) // pd.Timedelta(minutes=INTERVAL_MINUTES))
        if not 0 <= i < self.n_intervals:
            raise AppError(422, "OUT_OF_RANGE", "timestamp outside the stored synthetic history "
                           "(2026-09-01 00:00 to 2026-09-30 23:55, Asia/Dhaka)",
                           {"timestamp": ts.isoformat()})
        return i

    def timestamp_of(self, interval: int) -> pd.Timestamp:
        return self.start + pd.Timedelta(minutes=INTERVAL_MINUTES * int(interval))

    # ---- static tables -------------------------------------------------------------------
    def read_static(self, name: str, path: Path, columns: list[str] | None = None) -> pd.DataFrame:
        if not path.is_file():
            raise DatasetUnavailableError(name, path)
        key = ("static", str(path), tuple(columns or ()))
        with self._cache_lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        df = pd.read_parquet(path, columns=columns)
        with self._cache_lock:
            self._cache[key] = df  # static entries are small; they are never evicted
        return df

    def table(self, relative: str, columns: list[str] | None = None) -> pd.DataFrame:
        """Read a committed table by repository-relative path (static, cached)."""
        path = self.repo_root / relative
        return self.read_static(Path(relative).stem, path, columns)

    def json(self, relative: str) -> Any:
        path = self.repo_root / relative
        if not path.is_file():
            raise DatasetUnavailableError(Path(relative).stem, path)
        return json.loads(path.read_text(encoding="utf-8"))

    # ---- traffic tables ------------------------------------------------------------------
    def table_path(self, name: str) -> Path:
        if name not in TRAFFIC_TABLES:
            raise ValueError(f"unknown traffic table {name!r}")
        return self.synthetic_dir / f"{name}.parquet"

    def has_table(self, name: str) -> bool:
        return self.table_path(name).is_file()

    def _parquet(self, name: str):
        import pyarrow.parquet as pq

        with self._pf_lock:
            pf = self._pf.get(name)
            if pf is None:
                path = self.table_path(name)
                if not path.is_file():
                    raise DatasetUnavailableError(name, path)
                pf = pq.ParquetFile(path)
                self._pf[name] = pf
            return pf

    def read_day(self, name: str, day: int, columns: list[str]) -> pd.DataFrame:
        """One row group (one day, 288 × 517 rows, sim order within each interval)."""
        cols = list(dict.fromkeys(["timestamp", "road_id", *columns]))
        return self._ensure_day(name, day, cols)[cols]

    def _ensure_day(self, name: str, day: int, cols: list[str]) -> pd.DataFrame:
        """The cached day frame of ``name`` containing at least ``cols`` (not a copy: do not mutate)."""
        if not 0 <= day < self.n_intervals // INTERVALS_PER_DAY:
            raise AppError(422, "OUT_OF_RANGE", "day outside the stored history", {"day": day})
        # One cached frame per (table, day) holding the union of the columns asked for so far:
        # a request for new columns reads only those (callers with different column sets used
        # to evict each other and re-read whole days).
        key = (name, day)
        with self._cache_lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                missing = [c for c in cols if c not in hit.columns]
                if not missing:
                    self.cache_stats["hits"] += 1
                    return hit
            else:
                missing = cols
        pf = self._parquet(name)
        with self._pf_lock:  # ParquetFile is not documented as thread-safe
            part = pf.read_row_group(day, columns=missing).to_pandas()
        if len(part) != INTERVALS_PER_DAY * self.n_edges:
            raise AppError(500, "DATASET_INTEGRITY", "unexpected row-group size",
                           {"table": name, "day": day, "rows": len(part)})
        with self._cache_lock:
            self.cache_stats["misses"] += 1
            cur = self._cache.get(key)
            if cur is None:
                merged = part
            else:
                merged = cur.copy()
                for c in part.columns:
                    if c not in merged.columns:
                        merged[c] = part[c].to_numpy()
            self._cache[key] = merged
            self._cache.move_to_end(key)
            dynamic = [k for k in self._cache if k[0] != "static"]
            while len(dynamic) > self._cache_days * 3:
                self._cache.pop(dynamic.pop(0), None)
        return merged

    def read_interval(self, name: str, interval: int, columns: list[str]) -> pd.DataFrame:
        """The 517 rows of one 5-min interval, in ``sim_edge_index`` order."""
        if not 0 <= interval < self.n_intervals:
            raise AppError(422, "OUT_OF_RANGE", "interval outside the stored history",
                           {"interval": interval})
        day, k = divmod(int(interval), INTERVALS_PER_DAY)
        cols = list(dict.fromkeys(["timestamp", "road_id", *columns]))
        df = self._ensure_day(name, day, cols)
        n = self.n_edges
        return df.iloc[k * n:(k + 1) * n][cols].reset_index(drop=True)

    def read_range(self, name: str, start: int, end: int, columns: list[str],
                   sim_indices: list[int] | None = None) -> pd.DataFrame:
        """Rows of intervals ``[start, end)`` (optionally for a subset of roads)."""
        if not 0 <= start < end <= self.n_intervals:
            raise AppError(422, "OUT_OF_RANGE", "interval range outside the stored history",
                           {"start": start, "end": end})
        if end - start > 7 * INTERVALS_PER_DAY:
            raise AppError(422, "VALIDATION_ERROR", "at most 7 days per request", {})
        n = self.n_edges
        parts = []
        for day in range(start // INTERVALS_PER_DAY, (end - 1) // INTERVALS_PER_DAY + 1):
            cols = list(dict.fromkeys(["timestamp", "road_id", *columns]))
            df = self._ensure_day(name, day, cols)
            lo = max(start, day * INTERVALS_PER_DAY) - day * INTERVALS_PER_DAY
            hi = min(end, (day + 1) * INTERVALS_PER_DAY) - day * INTERVALS_PER_DAY
            block = df.iloc[lo * n:hi * n]
            if sim_indices is not None:
                pos = (np.arange(hi - lo)[:, None] * n + np.asarray(sim_indices)[None, :]).ravel()
                block = block.iloc[pos]
            parts.append(block[cols])
        return pd.concat(parts, ignore_index=True)

    # ---- metadata ------------------------------------------------------------------------
    def describe(self) -> dict[str, Any]:
        return {
            "dataset_version": self.version,
            "data_source": "synthetic_queue_model_v2_1" if self.version == "v2.1" else f"synthetic_{self.version}",
            "synthetic": True,
            "validation_summary": self.registry.get("validation_summary", {}).get(self.version),
            "known_limitations": self.registry.get("known_limitations", []),
            "history_start": self.timestamp_of(0).isoformat(),
            "history_end": self.timestamp_of(self.n_intervals - 1).isoformat(),
            "interval_minutes": INTERVAL_MINUTES,
            "n_edges": self.n_edges,
            "traffic_tables": {t: self.has_table(t) for t in TRAFFIC_TABLES},
        }


def load_context(settings: Any | None = None, repo_root: Path | None = None) -> DatasetContext:
    """Build the context from backend settings (or defaults for scripts and tests)."""
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    root = repo_root or settings.project_root
    return DatasetContext(
        Path(root), Path(settings.dataset_registry_path),
        version=getattr(settings, "dataset_version", None),
        replay_start=getattr(settings, "replay_start", None),
        replay_speed=getattr(settings, "replay_speed", 1.0),
        cache_days=getattr(settings, "dataset_cache_days", 4),
    )
