# Storage benchmark: traffic history access (Parquet vs SQLite)

Date: 24 Dec 2026. Machine: Windows 11, 8 cores / 16 GB, **shared with other long-running
experiment jobs during the run** (absolute numbers are noisy; the ratios are the point).

## Data and access patterns

`datasets/synthetic/v2_1/historical_traffic.parquet`: 4,466,880 rows (517 edges x 8,640
five-minute intervals = 30 days), 49 columns, 30 row groups (one per day, written by the
generator), zstd, 129 MB. Columns read (7): `timestamp, road_id, avg_speed_kph, flow_vph,
queue_length_vehicles, volume_capacity_ratio, road_closed`.

| Pattern | Backend use | Rows |
|---|---|---|
| one interval (2026-09-28 08:30) | current network state for the replay clock / map | 517 |
| one day (2026-09-28) | day cache of the traffic-state service | 148,896 |
| one road, 30 days | road history chart, per-road analytics | 8,640 |

## Method

* Parquet (pyarrow 27): interval = read the day's row group with column selection, then
  filter on `timestamp`; day = `ParquetFile.read_row_group(day, columns=...)`; road =
  `pyarrow.dataset(...).to_table(columns, filter=road_id == X)` and, for comparison, a
  manual scan of all row groups with a filter. Results stay Arrow tables.
* SQLite (stdlib `sqlite3`, file on the same SSD): table with an integer interval, road id
  and the 5 value columns; indexes on `(interval)` and `(road_id, interval)`; queries via
  `pandas.read_sql_query` (includes DataFrame construction).
* DuckDB: **not installed** in the project environment; not added (no new dependency
  without strong need), so not measured.
* Median of 5 runs (3 for the Parquet road scans), warm OS cache.

## Results

| Pattern | Parquet (pyarrow) | SQLite (indexed) |
|---|---|---|
| one interval | 16.2 ms (min 13.5) | **6.7 ms** (min 4.8) |
| one day | **15.3 ms** (min 11.6) | 1,171 ms (min 1,113) |
| one road, 30 days | 243.6 ms dataset filter (min 212.7); 502.6 ms manual row-group scan | **178.0 ms** (min 164.7) |
| storage | **129 MB** (all 49 columns, zstd) | 440 MB (7 columns + 2 indexes) |
| preparation | none (file as generated) | 24.9 s load + 18.5 s indexing |

## Interpretation and recommendation

* The access pattern the backend serves most (current state and the day cache feeding it)
  is a whole row group: Parquet reads a day in ~15 ms, 75x faster than SQLite, and an
  interval in ~16 ms (SQLite's index makes a single interval ~2.5x faster, but both are far
  below the 10-minute freshness budget and the API latency budget; with the day cached the
  interval is an in-memory slice in either case).
* One road over 30 days is the only pattern where Parquet is slower (it reads the
  `road_id` column of every row group); SQLite with a composite index is ~1.4x faster.
  Both are fine for an on-demand chart; if it becomes hot, a derived per-road file sorted
  by `road_id` (or a row-group-per-road copy) would cut it to a single row-group read.
* SQLite needs a 3.4x larger file and a 43 s import step that duplicates the canonical
  dataset (risk of drift between the copy and the manifest checksums).

**Recommendation: keep Parquet as the storage for the traffic history** (row group per
day, column selection, day-level LRU cache as implemented in `app/data/context.py`); keep
SQLite only for small backend-owned mutable state (audit log, incidents). Re-evaluate
DuckDB only if ad-hoc analytical queries across many days become an API requirement.
