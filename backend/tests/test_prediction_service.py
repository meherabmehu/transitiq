"""Prediction service tests.

Unit tests use a small in-memory fake of ``app.data.context.DatasetContext`` and a tiny ridge artifact written to a
temporary directory, so they need no dataset files. The two integration tests at the end use the local-only V2.1
traffic tables and the trained artifacts under ``models/prediction/``; they are SKIPPED when those files are absent.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from app.core.errors import AppError
from app.domains.base import ServiceStatus
from app.domains.traffic import PredictionHorizon
from app.services.prediction import (
    DEFAULT_MODEL_VERSION,
    DERIVED,
    SIMULATOR_ONLY,
    PredictionUnavailableError,
    build_prediction_service,
)

REPO = Path(__file__).resolve().parents[2]
MANIFESTS = REPO / "datasets" / "manifests"
OPERATIONAL = json.loads((MANIFESTS / "operational_features.json").read_text(encoding="utf-8"))["features"]
FEATURES = OPERATIONAL + list(DERIVED)
IPD = 288


class FakeClock:
    def __init__(self, interval: int = 100) -> None:
        self.interval = interval

    def current_interval(self) -> int:
        return self.interval


class FakeContext:
    """Minimal stand-in for DatasetContext: 4 roads (road 3 is a junction connector), 2 days."""

    version = "v2.1"

    def __init__(self, tmp: Path, speed_fn=None, drop: tuple[str, ...] = (), has_features: bool = True) -> None:
        self.repo_root = tmp
        self.manifests_dir = MANIFESTS
        self.road_ids = ["1_2_0", "2_3_0", "3_4_0", "4_5_0"]
        self.sim_index = {r: i for i, r in enumerate(self.road_ids)}
        self.n_edges = 4
        self.n_intervals = 2 * IPD
        self.clock = FakeClock()
        self.start = pd.Timestamp("2026-09-01T00:00:00", tz="Asia/Dhaka")
        self.speed_fn = speed_fn or (lambda t, e: 20.0 + e + 5 * np.sin(t / 20))
        self.drop = set(drop)
        self.has_features = has_features
        self.reads: list[tuple[str, int, tuple]] = []

    def has_table(self, name: str) -> bool:
        return self.has_features or name != "traffic_features"

    def table_path(self, name: str) -> Path:
        return self.repo_root / f"{name}.parquet"

    def timestamp_of(self, interval: int) -> pd.Timestamp:
        return self.start + pd.Timedelta(minutes=5 * interval)

    def interval_of(self, ts) -> int:
        return int((pd.Timestamp(ts) - self.start) // pd.Timedelta(minutes=5))

    def _speed(self, t: int, e: int) -> float:
        return float(self.speed_fn(t, e)) if t >= 0 else np.nan

    def read_interval(self, name: str, interval: int, columns: list[str]) -> pd.DataFrame:
        self.reads.append((name, interval, tuple(columns)))
        if not self.has_table(name):
            from app.data.context import DatasetUnavailableError

            raise DatasetUnavailableError(name)
        rows = []
        for e in range(self.n_edges):
            sp = self._speed(interval, e)
            v = {"speed_kph": sp, "speed_ratio": sp / 30.0, "flow_vph": 500.0,
                 "speed_lag_5min": self._speed(interval - 1, e), "speed_lag_10min": self._speed(interval - 2, e),
                 "speed_lag_15min": self._speed(interval - 3, e), "flow_lag_5min": 480.0,
                 "speed_roll_mean_15min": sp, "speed_roll_mean_60min": sp,
                 "speed_hist_same_slot": 22.0 + e if interval >= IPD else np.nan,
                 "upstream_speed_ratio_mean": 0.7, "downstream_speed_ratio_mean": 0.7, "incident_active": 0.0,
                 "road_closed": 0.0, "rain_intensity": 0.0, "is_observation_missing": float(np.isnan(sp)),
                 "observation_age_intervals": 0.0 if not np.isnan(sp) else 3.0, "hour_sin": 0.0, "hour_cos": 1.0,
                 "day_of_week": 1, "is_weekend": False, "is_peak_hour": False, "road_type_code": 1,
                 "free_flow_speed_kph": 30.0, "capacity_vph": 1800.0, "lanes": 2, "length_m": 200.0,
                 "control_type_code": 4 if e < 3 else 0, "is_junction_connector": e == 3,
                 "queue_vehicles": 99.0, "true_speed_kph": 99.0}
            rows.append({"timestamp": self.timestamp_of(interval), "road_id": self.road_ids[e],
                         **{c: v[c] for c in columns if c not in self.drop}})
        return pd.DataFrame(rows)


def write_ridge_artifact(path: Path, features: list[str] = FEATURES, version: str = "v2.1", intercept: float = 25.0,
                         coef_speed: float = 0.0) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    n = len(features)
    coef = [0.0] * n
    if "speed_kph" in features:
        coef[features.index("speed_kph")] = coef_speed
    (path / "ridge_15min.json").write_text(json.dumps({"median": [0.0] * n, "mean": [0.0] * n, "std": [1.0] * n,
                                                        "coef": coef, "intercept": intercept}), encoding="utf-8")
    q = {"80pct": {str(g): 1.0 for g in range(5)}, "90pct": {str(g): 2.0 for g in range(5)}}
    horizons = {"15": {"selected": "ridge", "model_type": "ridge_json", "file": "ridge_15min.json", "intervals": q},
                "5": {"selected": "same_slot_history_target_time", "model_type": "baseline", "intervals": q},
                "30": {"selected": "ridge", "model_type": "ridge_json", "file": "missing_30min.json", "intervals": q}}
    (path / "metadata.json").write_text(json.dumps({"model_version": "test-model", "dataset_version": version,
                                                    "feature_order": features, "horizons": horizons}), encoding="utf-8")
    return path


@pytest.fixture
def ctx(tmp_path: Path) -> FakeContext:
    return FakeContext(tmp_path)


@pytest.fixture
def artifact(tmp_path: Path) -> Path:
    return write_ridge_artifact(tmp_path / "art")


def test_feature_order_is_operational_manifest_plus_derived(ctx, artifact):
    svc = build_prediction_service(ctx, artifact)
    assert svc.features == FEATURES
    assert not set(svc.features) & SIMULATOR_ONLY
    X, _ = svc.build_features(IPD + 10, 15)
    assert X.shape == (4, len(FEATURES))
    j = FEATURES.index("speed_hist_target_slot")
    assert X[0, j] == pytest.approx(22.0)


def test_leakage_guard_refuses_simulator_only_inputs(ctx, tmp_path):
    art = write_ridge_artifact(tmp_path / "bad", features=FEATURES + ["queue_vehicles"])
    svc = build_prediction_service(ctx, art)
    assert svc.models == {} and any("simulator-only" in e for e in svc.load_errors)
    assert svc.status() == ServiceStatus.DEGRADED
    # inference never reads simulator-only columns
    svc.predict_at(IPD + 10, 15, None)
    assert all(not set(cols) & SIMULATOR_ONLY for _, _, cols in ctx.reads)


def test_feature_order_mismatch_is_refused(ctx, tmp_path):
    art = write_ridge_artifact(tmp_path / "swap", features=list(reversed(FEATURES)))
    svc = build_prediction_service(ctx, art)
    assert svc.models == {} and any("feature_order" in e for e in svc.load_errors)


def test_dataset_version_mismatch_is_refused(ctx, tmp_path):
    svc = build_prediction_service(ctx, write_ridge_artifact(tmp_path / "v2", version="v2"))
    assert svc.models == {} and svc.load_errors


def test_model_loading_and_horizons(ctx, artifact):
    svc = build_prediction_service(ctx, artifact)
    assert 15 in svc.models and 30 not in svc.models          # 30-min file missing -> recorded load error
    assert any("horizon 30" in e for e in svc.load_errors)
    assert svc.status() == ServiceStatus.DEGRADED
    s15 = svc.predict_at(IPD + 10, PredictionHorizon.MIN_15, None)
    assert [p.model.split("@")[0] for p in s15.predictions[:3]] == ["ridge"] * 3
    assert s15.predictions[0].predicted_speed_kph == pytest.approx(25.0)
    assert s15.predictions[3].reliability == "low"             # junction connector: not modelled
    s5 = svc.predict_at(IPD + 10, 5, None)                      # baseline selected for 5 min: not a fallback
    assert s5.predictions[0].model.startswith("same_slot_history_target_time@")
    s30 = svc.predict_at(IPD + 10, 30, None)                    # model missing -> flagged fallback
    assert s30.predictions[0].model.startswith("fallback:same_slot_history_target_time")
    batch = svc.predict_batch(interval=IPD + 10)
    assert set(batch) == {5, 15, 30}


def test_invalid_input(ctx, artifact):
    svc = build_prediction_service(ctx, artifact)
    with pytest.raises(AppError) as e:
        svc.predict_at(10, 10, None)
    assert e.value.status_code == 422
    with pytest.raises(AppError) as e:
        svc.predict_at(10, 15, ["9_9_9"])
    assert e.value.status_code == 404 and e.value.code == "UNKNOWN_ROAD"
    with pytest.raises(AppError) as e:
        svc.predict_at(10**6, 15, None)
    assert e.value.status_code == 422


def test_missing_feature_column_is_a_503(tmp_path, artifact):
    svc = build_prediction_service(FakeContext(tmp_path, drop=("speed_ratio",)), artifact)
    with pytest.raises(PredictionUnavailableError) as e:
        svc.predict_at(IPD + 10, 15, None)
    assert e.value.status_code == 503 and "speed_ratio" in e.value.details["missing_columns"]


def test_missing_table_is_a_503(tmp_path, artifact):
    svc = build_prediction_service(FakeContext(tmp_path, has_features=False), artifact)
    assert svc.status() == ServiceStatus.ERROR
    with pytest.raises(AppError) as e:
        svc.predict_at(IPD + 10, 15, None)
    assert e.value.status_code == 503 and e.value.code == "DATASET_UNAVAILABLE"


def test_fallback_without_artifacts_and_no_fabrication(tmp_path):
    # day 0: no same-slot history; road 1 never observed -> no value at all
    ctx = FakeContext(tmp_path, speed_fn=lambda t, e: np.nan if e == 1 else 20.0)
    svc = build_prediction_service(ctx, tmp_path / "does_not_exist")
    assert svc.status() == ServiceStatus.DEGRADED and svc.implementation == "baseline-fallback"
    ps = svc.predict_at(50, 15, None)
    p0, p1 = ps.predictions[0], ps.predictions[1]
    assert p0.model.startswith("fallback:persistence") and p0.predicted_speed_kph == 20.0 and p0.reliability == "low"
    assert p0.lower_kph is None and p0.upper_kph is None
    assert p1.predicted_speed_kph is None and p1.model == "unavailable" and p1.predicted_congestion_level is None


def test_reproducible_inference_and_cache(ctx, artifact):
    svc = build_prediction_service(ctx, artifact)
    a = svc.predict_at(IPD + 20, 15, ["1_2_0", "2_3_0"]).model_dump()
    n_reads = len(ctx.reads)
    b = svc.predict_at(IPD + 20, 15, ["1_2_0", "2_3_0"]).model_dump()
    assert a == b and len(ctx.reads) == n_reads                 # second call served from the cache
    other = build_prediction_service(ctx, artifact).predict_at(IPD + 20, 15, ["1_2_0", "2_3_0"]).model_dump()
    assert other == a


def test_interval_validity(ctx, tmp_path):
    svc = build_prediction_service(ctx, write_ridge_artifact(tmp_path / "a", intercept=1.0))
    for p in svc.predict_at(IPD + 30, 15, None).predictions[:3]:
        assert p.lower_kph is not None and 0 <= p.lower_kph <= p.predicted_speed_kph <= p.upper_kph
        assert p.predicted_speed_kph >= 0.5                     # clipped to the observable range


def test_predict_uses_replay_clock(ctx, artifact):
    svc = build_prediction_service(ctx, artifact)
    ctx.clock.interval = IPD + 40
    ps = svc.predict(PredictionHorizon.MIN_15, None)
    assert ps.as_of == ctx.timestamp_of(IPD + 40).to_pydatetime() and ps.stale is False


# ---------------------------------------------------------------------------------- integration (local-only data)
REAL_ART = REPO / "models" / "prediction" / DEFAULT_MODEL_VERSION
REAL_FEATS = REPO / "datasets" / "synthetic" / "v2_1" / "traffic_features.parquet"
needs_real = pytest.mark.skipif(not (REAL_ART / "metadata.json").is_file() or not REAL_FEATS.is_file(),
                                reason="local-only V2.1 traffic tables or trained artifacts absent")


@pytest.fixture(scope="module")
def real_service():
    from app.data.context import DatasetContext

    ctx = DatasetContext(REPO, REPO / "datasets" / "dataset_registry.json")
    return build_prediction_service(ctx)


@needs_real
def test_real_artifacts_load_and_predict(real_service):
    svc = real_service
    assert svc.load_errors == [] and svc.status() == ServiceStatus.AVAILABLE
    iv = 27 * IPD + 100
    for h in (5, 15, 30):
        arr = svc.predict_interval(iv, h)
        modelled = ~svc.ctx.edges["is_junction_connector"].to_numpy(bool)
        assert np.isfinite(arr["speed"][modelled]).mean() > 0.95
        assert (arr["speed"][np.isfinite(arr["speed"])] >= 0.5).all()


@needs_real
def test_real_inference_matches_offline_feature_rows(real_service):
    """Service features for one interval equal the stored feature rows (no recomputation drift)."""
    import pyarrow.parquet as pq

    svc = real_service
    day, k = 27, 100
    X, _ = svc.build_features(day * IPD + k, 15)
    t = pq.ParquetFile(REAL_FEATS).read_row_group(day, columns=OPERATIONAL).to_pandas()
    block = t.iloc[k * svc.ctx.n_edges:(k + 1) * svc.ctx.n_edges].to_numpy(np.float32)
    np.testing.assert_array_equal(X[:, :len(OPERATIONAL)], block)


def test_predict_arrays_interface(ctx, artifact, tmp_path):
    import time as _time

    svc = build_prediction_service(ctx, artifact)
    sp, lo, hi, label = svc.predict_arrays(IPD + 10, 15)
    assert sp.shape == lo.shape == hi.shape == (ctx.n_edges,) and sp.dtype == np.float64
    assert label.startswith("ridge@test-model") and not sp.flags.writeable
    assert np.isnan(lo[3])                                     # connector: fallback, no bounds
    t0 = _time.perf_counter()
    for _ in range(100):
        svc.predict_arrays(IPD + 10, 15)
    assert (_time.perf_counter() - t0) / 100 < 0.005           # warm calls served from the cache
    empty = build_prediction_service(FakeContext(tmp_path, speed_fn=lambda t, e: np.nan), tmp_path / "none")
    assert empty.predict_arrays(10, 5) is None                 # nothing available -> None, never invented values


def _patch_meta(art: Path, **extra) -> Path:
    meta = json.loads((art / "metadata.json").read_text(encoding="utf-8"))
    for k, v in extra.items():
        if k == "val_mae":
            meta["horizons"]["15"]["validation_mae_common_rows"] = v
        else:
            meta[k] = v
    (art / "metadata.json").write_text(json.dumps(meta), encoding="utf-8")
    return art


def test_degraded_and_uncertainty_flags(tmp_path):
    ctx = FakeContext(tmp_path, speed_fn=lambda t, e: np.nan if (e == 1 and t == IPD + 30) else 25.0)
    svc = build_prediction_service(ctx, _patch_meta(write_ridge_artifact(tmp_path / "a"), val_mae=100.0))
    svc.drift_min_errors = 10
    ps = {p.road_id: p for p in svc.predict_at(IPD + 30, 15, None).predictions}
    ok, stale, conn = ps["1_2_0"], ps["2_3_0"], ps["4_5_0"]
    assert ok.degraded is False and ok.uncertainty_reliable is True and ok.ood is False
    assert stale.degraded is True                               # observation missing at t (age > 0)
    assert conn.degraded is True and conn.uncertainty_reliable is False
    drift = svc.predict_interval(IPD + 30, 15)["drift"]
    assert drift["drift_detected"] is False and drift["recent_mae_kph"] == pytest.approx(0.0)


def test_drift_monitor_marks_uncertainty_unreliable(tmp_path):
    # ridge predicts 25 km/h everywhere; observed speeds oscillate -> recent MAE far above a 0.1 km/h reference
    svc = build_prediction_service(FakeContext(tmp_path), _patch_meta(write_ridge_artifact(tmp_path / "a"), val_mae=0.1))
    svc.drift_min_errors = 10
    arr = svc.predict_interval(IPD + 40, 15)
    assert arr["drift"]["drift_detected"] is True
    assert not arr["uncertainty_reliable"].any()
    assert all(p.uncertainty_reliable is False for p in svc.predict_at(IPD + 40, 15, None).predictions)
    early = svc.predict_interval(2, 15)["drift"]               # not enough history -> unknown, not invented
    assert early["drift_detected"] is None


def test_ood_flag_from_training_ranges(tmp_path):
    ranges = {f: [-1e9, 1e9] for f in FEATURES}
    ranges["speed_kph"] = [0.0, 10.0]                          # observed ~20-26 km/h is outside
    svc = build_prediction_service(FakeContext(tmp_path), _patch_meta(write_ridge_artifact(tmp_path / "a"), feature_ranges=ranges))
    p = svc.predict_at(IPD + 10, 15, ["1_2_0"]).predictions[0]
    assert p.ood is True and p.uncertainty_reliable is False and p.predicted_speed_kph is not None
