"""Congestion prediction service (F03, F11, F18; C1) over the replayed SYNTHETIC V2.1 history.

Implements ``CongestionPredictionService`` (``app.domains.traffic``) with the versioned artifacts written by
``ml/training/train.py`` under ``models/prediction/<model_version>/``.

* Inputs: only the operational feature set (``feature_order`` of the artifact metadata, which must match
  ``datasets/manifests/operational_features.json`` + two derived same-slot features). Simulator-only columns are
  rejected at load time and never read or returned.
* Features for replay interval t are read from ``traffic_features`` at t; the derived feature
  ``speed_hist_target_slot`` is ``speed_hist_same_slot`` of interval t+h, a mean over strictly earlier days that is
  known at time t (no future observation is read).
* Fallback per road: model -> same-slot history at target time -> persistence (last observation, <= 15 min old) ->
  no value. Fallback rows are flagged in ``model`` and get ``reliability="low"`` or ``"medium"``; if the feature
  table itself is missing a 503 ``DATASET_UNAVAILABLE`` is raised. Values are never invented.
* Intervals: split-conformal 90 % bounds fitted on validation residuals per current speed-ratio group (model rows
  only; fallback rows carry no bounds). They are empirical coverage bounds on SYNTHETIC data, not guarantees.
* Cache: in-memory, keyed by (dataset version, model version, interval, horizon), bounded LRU.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from pathlib import Path
from typing import Any

import numpy as np

from app.core.errors import AppError
from app.core.timeutils import compute_freshness
from app.domains.base import ServiceStatus
from app.domains.traffic import (
    PREDICTION_INFO,
    EdgePrediction,
    PredictionHorizon,
    PredictionSet,
)

DEFAULT_MODEL_VERSION = "pred-v2.1-2026.12.24"
HORIZON_INTERVALS = {5: 1, 15: 3, 30: 6}
DERIVED = ("speed_hist_target_slot", "speed_hist_target_minus_current")
#: never accepted as model inputs (simulator ground truth or privileged simulator state)
SIMULATOR_ONLY = frozenset({
    "queue_vehicles", "capacity_utilization", "downstream_queue_mean", "true_speed_kph", "true_travel_time_sec",
    "true_queue_vehicles", "true_congestion_class", "true_travel_time_index", "true_standstill", "running_time_sec",
    "signal_delay_sec", "queue_delay_sec", "queue_length_vehicles", "volume_capacity_ratio", "occupancy_start_vehicles",
    "running_vehicles", "inflow_5min", "outflow_5min", "target_true_speed_15min",
})
RATIO_BANDS = ((0.75, 9.0), (0.5, 0.75), (0.3, 0.5), (-1.0, 0.3))   # interval groups 0-3, 4 = speed missing at t
DRIFT_WINDOW = 6       # intervals of recent forecasts checked by the drift monitor
DRIFT_FACTOR = 1.5     # recent MAE above 1.5 x validation MAE => measured coverage no longer applies
PERSISTENCE_COLS = ("speed_kph", "speed_lag_5min", "speed_lag_10min", "speed_lag_15min")


class PredictionUnavailableError(AppError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(503, "PREDICTION_UNAVAILABLE", message, details or {})


def congestion_level(speed: np.ndarray, ffs: np.ndarray) -> np.ndarray:
    """V1 four-level class of the dataset's ``congestion_level`` column (0 free ... 3 heavy), -1 where unknown."""
    r = speed / ffs
    lv = np.where(r >= 0.75, 0, np.where(r >= 0.5, 1, np.where(r >= 0.3, 2, 3)))
    return np.where(np.isnan(r), -1, lv)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


class _Ridge:
    def __init__(self, d: dict) -> None:
        self.median, self.mean, self.std, self.coef = (np.asarray(d[k], float) for k in ("median", "mean", "std", "coef"))
        self.intercept = float(d["intercept"])

    def predict(self, X: np.ndarray) -> np.ndarray:
        Z = np.where(np.isnan(X), self.median, X)
        return (Z - self.mean) / self.std @ self.coef + self.intercept


class _Xgb:
    def __init__(self, path: Path) -> None:
        import xgboost as xgb

        self.booster = xgb.Booster()
        self.booster.load_model(str(path))
        self.booster.set_param({"nthread": 1})

    def predict(self, X: np.ndarray) -> np.ndarray:
        import xgboost as xgb

        return self.booster.predict(xgb.DMatrix(X, missing=np.nan))


class CongestionPredictionModelService:
    """Model-backed implementation of ``CongestionPredictionService``."""

    info = PREDICTION_INFO
    drift_min_errors = 100   # minimum recent model errors before the drift monitor decides

    def __init__(self, ctx: Any, artifact_dir: Path | None = None, cache_size: int = 64) -> None:
        self.ctx = ctx
        self.artifact_dir = Path(artifact_dir) if artifact_dir else Path(ctx.repo_root) / "models" / "prediction" / DEFAULT_MODEL_VERSION
        self.metadata: dict[str, Any] | None = None
        self.models: dict[int, Any] = {}
        self.load_errors: list[str] = []
        self._cache: OrderedDict[tuple, dict[str, np.ndarray]] = OrderedDict()
        self._cache_size = cache_size
        self._lock = threading.Lock()
        # default inputs for the baseline fallback (no artifact): the operational manifest, never simulator columns
        man = Path(ctx.manifests_dir) / "operational_features.json"
        oper = json.loads(man.read_text(encoding="utf-8"))["features"] if man.is_file() else []
        self.features = [f for f in oper if f not in SIMULATOR_ONLY] + list(DERIVED)
        self.base_features = [f for f in self.features if f not in DERIVED]
        for req in ("speed_hist_same_slot", "free_flow_speed_kph", "length_m", "lanes", "speed_ratio",
                    "observation_age_intervals", "incident_active", "road_closed", *PERSISTENCE_COLS):
            if req not in self.base_features:
                self.base_features.append(req)
                self.features.insert(len(self.base_features) - 1, req)
        self._load()

    # ---- loading -----------------------------------------------------------------------------------------------
    def _load(self) -> None:
        meta_path = self.artifact_dir / "metadata.json"
        if not meta_path.is_file():
            self.load_errors.append(f"model metadata missing: {meta_path}")
            return
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        feats = list(meta.get("feature_order", []))
        bad = sorted(set(feats) & SIMULATOR_ONLY)
        if bad:
            self.load_errors.append(f"artifact uses simulator-only inputs {bad}; refused")
            return
        if meta.get("dataset_version") != getattr(self.ctx, "version", None):
            self.load_errors.append(f"artifact dataset {meta.get('dataset_version')} != context {self.ctx.version}")
            return
        man = Path(self.ctx.manifests_dir) / "operational_features.json"
        if man.is_file():
            oper = json.loads(man.read_text(encoding="utf-8"))["features"]
            if feats != list(oper) + list(DERIVED):
                self.load_errors.append("artifact feature_order does not match operational_features.json + derived features")
                return
        self.metadata, self.features = meta, feats
        self.base_features = [f for f in feats if f not in DERIVED]
        for h_str, hm in meta.get("horizons", {}).items():
            h = int(h_str)
            if hm.get("model_type") == "baseline":
                continue
            path = self.artifact_dir / hm["file"]
            try:
                if not path.is_file():
                    raise FileNotFoundError(path)
                if hm.get("file_sha256") and _sha256(path) != hm["file_sha256"]:
                    raise ValueError(f"checksum mismatch for {path.name}")
                if hm["model_type"] == "ridge_json":
                    self.models[h] = _Ridge(json.loads(path.read_text(encoding="utf-8")))
                elif hm["model_type"] == "xgboost_ubj":
                    self.models[h] = _Xgb(path)
                elif hm["model_type"] == "sklearn_joblib":
                    import joblib

                    self.models[h] = joblib.load(path)
                else:
                    raise ValueError(f"unknown model_type {hm['model_type']}")
            except Exception as exc:  # noqa: BLE001 - recorded, served by fallback
                self.load_errors.append(f"horizon {h}: {exc}")

    @property
    def model_version(self) -> str:
        return self.metadata["model_version"] if self.metadata else "none"

    @property
    def implementation(self) -> str:
        return f"ml-artifact:{self.model_version}" if self.models else "baseline-fallback"

    def selected(self, horizon: int) -> str:
        if not self.metadata:
            return "none"
        return self.metadata["horizons"].get(str(horizon), {}).get("selected", "none")

    def status(self) -> ServiceStatus:
        if not self.ctx.has_table("traffic_features"):
            return ServiceStatus.ERROR
        served = [h for h in HORIZON_INTERVALS if h in self.models or self.selected(h) != "none"]
        return ServiceStatus.AVAILABLE if len(served) == len(HORIZON_INTERVALS) and not self.load_errors else ServiceStatus.DEGRADED

    def describe(self) -> dict[str, Any]:
        return {"implementation": self.implementation, "model_version": self.model_version,
                "dataset_version": self.ctx.version, "synthetic": True, "status": self.status().value,
                "selected_by_horizon": {h: self.selected(h) for h in HORIZON_INTERVALS},
                "load_errors": list(self.load_errors)}

    # ---- features ----------------------------------------------------------------------------------------------
    def build_features(self, interval: int, horizon: int) -> tuple[np.ndarray, dict[str, np.ndarray]]:
        """Design matrix [n_edges, n_features] for replay interval ``interval`` (validated schema)."""
        if not self.ctx.has_table("traffic_features"):
            from app.data.context import DatasetUnavailableError

            raise DatasetUnavailableError("traffic_features", self.ctx.table_path("traffic_features"))
        cols = list(dict.fromkeys(self.base_features + ["is_junction_connector", *PERSISTENCE_COLS]))
        df = self.ctx.read_interval("traffic_features", interval, cols)
        missing = [c for c in cols if c not in df.columns]
        if missing:
            raise PredictionUnavailableError("feature schema mismatch", {"missing_columns": missing})
        if len(df) != self.ctx.n_edges or df["road_id"].tolist() != list(self.ctx.road_ids):
            raise PredictionUnavailableError("feature rows are not in sim_edge_index order", {"rows": len(df)})
        k = HORIZON_INTERVALS[horizon]
        tgt = interval + k
        if tgt < self.ctx.n_intervals:
            slot = self.ctx.read_interval("traffic_features", tgt, ["speed_hist_same_slot"])["speed_hist_same_slot"]
            slot = slot.to_numpy(np.float64)
        else:
            slot = np.full(self.ctx.n_edges, np.nan)
        cur = df["speed_hist_same_slot"].to_numpy(np.float64)
        derived = {"speed_hist_target_slot": slot, "speed_hist_target_minus_current": slot - cur}
        X = np.empty((len(df), len(self.features)), dtype=np.float32)
        for j, f in enumerate(self.features):
            col = derived[f] if f in derived else df[f].to_numpy()
            try:
                X[:, j] = np.asarray(col, dtype=np.float32)
            except (TypeError, ValueError) as exc:
                raise PredictionUnavailableError("non-numeric feature", {"feature": f}) from exc
        aux = {c: df[c].to_numpy(np.float64) for c in ("free_flow_speed_kph", "speed_ratio", "observation_age_intervals",
                                                     "incident_active", "road_closed", *PERSISTENCE_COLS)}
        aux["is_junction_connector"] = df["is_junction_connector"].to_numpy(bool)
        aux["slot_target"] = slot
        return X, aux

    # ---- inference ---------------------------------------------------------------------------------------------
    def predict_interval(self, interval: int, horizon: int) -> dict[str, np.ndarray]:
        """Arrays (length n_edges, sim order): speed, lower, upper, source, reliability, degraded, ood,
        uncertainty_reliable (row flags combined with the drift monitor), plus ``label`` and ``drift``."""
        base = self._base(interval, horizon)
        drift = self.drift_status(int(interval), int(horizon))
        out = dict(base)
        ur = base["uncertainty_reliable_row"] & (drift["drift_detected"] is not True)
        ur.setflags(write=False)
        out["uncertainty_reliable"] = ur
        out["drift"] = drift
        return out

    def drift_status(self, interval: int, horizon: int, window: int = DRIFT_WINDOW) -> dict[str, Any]:
        """Online check of recent skill: MAE of the forecasts issued ``horizon`` minutes before each of the last
        ``window`` intervals (model rows only) against the observed speed, versus ``DRIFT_FACTOR`` x the validation MAE
        of the artifact. Detects conditions where the measured coverage does not apply (e.g. jitter-like signal
        timing, Issue 13). ``drift_detected`` is None when there is not enough history or no model."""
        k = HORIZON_INTERVALS[int(horizon)]
        key = ("drift", self.ctx.version, self.model_version, int(interval), int(horizon))
        with self._lock:
            hit = self._cache.get(key)
        if hit is not None:
            return hit
        ref = None
        if self.metadata and int(horizon) in self.models:
            ref = self.metadata["horizons"][str(horizon)].get("validation_mae_common_rows")
        res: dict[str, Any] = {"drift_detected": None, "recent_mae_kph": None, "reference_mae_kph": ref,
                               "factor": DRIFT_FACTOR, "window_intervals": window}
        if ref and interval - k - window + 1 >= 0:
            errs = []
            for j in range(window):
                t = interval - j
                b = self._base(t - k, horizon)
                obs = self.ctx.read_interval("traffic_features", t, ["speed_kph"])["speed_kph"].to_numpy(np.float64)
                m = b["is_model"] & np.isfinite(obs) & np.isfinite(b["speed"])
                errs.append(np.abs(b["speed"][m] - obs[m]))
            e = np.concatenate(errs) if errs else np.array([])
            if len(e) >= self.drift_min_errors:
                res["recent_mae_kph"] = round(float(e.mean()), 4)
                res["drift_detected"] = bool(e.mean() > DRIFT_FACTOR * float(ref))
        with self._lock:
            self._cache[key] = res
        return res

    def _base(self, interval: int, horizon: int) -> dict[str, np.ndarray]:
        """Cached per-row predictions and flags that do not depend on the drift monitor."""
        if horizon not in HORIZON_INTERVALS:
            raise AppError(422, "VALIDATION_ERROR", "horizon must be 5, 15 or 30 minutes", {"horizon": horizon})
        if not 0 <= int(interval) < self.ctx.n_intervals:
            raise AppError(422, "OUT_OF_RANGE", "interval outside the stored history", {"interval": interval})
        key = (self.ctx.version, self.model_version, int(interval), int(horizon))
        with self._lock:
            hit = self._cache.get(key)
            if hit is not None:
                self._cache.move_to_end(key)
                return hit
        X, aux = self.build_features(int(interval), horizon)
        n = len(X)
        ffs = aux["free_flow_speed_kph"]
        speed = np.full(n, np.nan)
        source = np.full(n, "none", dtype=object)
        lower, upper = np.full(n, np.nan), np.full(n, np.nan)
        static_ok = ~np.isnan(X[:, [self.features.index(c) for c in ("free_flow_speed_kph", "length_m", "lanes")]]).any(axis=1)
        modelled = static_ok & ~aux["is_junction_connector"]
        model = self.models.get(horizon)
        if model is not None and modelled.any():
            try:
                p = np.asarray(model.predict(X[modelled]), dtype=np.float64)
                p = np.clip(p, 0.5, ffs[modelled] * 1.1)
                good = np.isfinite(p)
                idx = np.where(modelled)[0][good]
                speed[idx] = p[good]
                source[idx] = self.selected(horizon)
                hw = self._half_widths(horizon, aux["speed_ratio"][idx])
                lower[idx], upper[idx] = np.maximum(speed[idx] - hw, 0.0), speed[idx] + hw
            except Exception as exc:  # noqa: BLE001 - per-call fallback, recorded
                self.load_errors.append(f"inference horizon {horizon}: {exc}")
        # fallbacks (flagged): same-slot history of the target slot, then persistence
        slot = aux["slot_target"]
        f1 = np.isnan(speed) & ~np.isnan(slot)
        speed[f1], source[f1] = slot[f1], "fallback:same_slot_history_target_time"
        if self.selected(horizon) in ("same_slot_history_target_time",) and model is None:
            source[f1] = "same_slot_history_target_time"
        pers = aux["speed_kph"].copy()
        for c in PERSISTENCE_COLS[1:]:
            pers = np.where(np.isnan(pers), aux[c], pers)
        f2 = np.isnan(speed) & ~np.isnan(pers)
        speed[f2], source[f2] = pers[f2], "fallback:persistence"
        closed = aux["road_closed"] > 0
        age = aux["observation_age_intervals"]
        rel = np.where(source == "none", "low", "medium")
        is_model = np.array([not s.startswith(("fallback", "none")) for s in source])
        rel = np.where(is_model & (age == 0) & ~(aux["incident_active"] > 0), "high", rel)
        rel = np.where(is_model & (age > 2), "low", rel)
        rel = np.where(source == "fallback:persistence", "low", rel)
        rel = np.where(aux["is_junction_connector"] | closed, "low", rel)
        ood = np.zeros(n, bool)
        rng_ = (self.metadata or {}).get("feature_ranges")
        if rng_:
            lo_r = np.array([rng_.get(f, [-np.inf, np.inf])[0] for f in self.features], dtype=np.float32)
            hi_r = np.array([rng_.get(f, [-np.inf, np.inf])[1] for f in self.features], dtype=np.float32)
            with np.errstate(invalid="ignore"):
                ood = ((X < lo_r) | (X > hi_r)).any(axis=1)
        incident = aux["incident_active"] > 0
        degraded = ~is_model | (age > 0) | incident | closed | aux["is_junction_connector"]
        # bounds are supported by measured coverage only for model rows without incident, closure, OOD input or an
        # observation older than 10 min (missing / delayed sensors up to 10 min kept ~0.89-0.90 coverage)
        ur_row = is_model & ~np.isnan(lower) & ~incident & ~closed & ~ood & (age <= 2) & ~aux["is_junction_connector"]
        n_fb = int(sum(str(s).startswith("fallback") for s in source))
        label = f"{self.selected(horizon)}@{self.model_version}" + (f"+fallback({n_fb} roads)" if n_fb else "")
        out = {"speed": speed, "lower": lower, "upper": upper, "source": source, "reliability": rel,
               "level": congestion_level(speed, ffs), "label": label, "is_model": is_model, "degraded": degraded,
               "ood": ood, "uncertainty_reliable_row": ur_row}
        for k in ("speed", "lower", "upper", "is_model", "degraded", "ood", "uncertainty_reliable_row"):
            out[k].setflags(write=False)   # cached arrays are shared with callers
        with self._lock:
            self._cache[key] = out
            while len(self._cache) > self._cache_size:
                self._cache.popitem(last=False)
        return out

    def _half_widths(self, horizon: int, ratio: np.ndarray) -> np.ndarray:
        q = self.metadata["horizons"][str(horizon)]["intervals"]["90pct"]
        g = np.full(len(ratio), 4)
        for i, (lo, hi) in enumerate(RATIO_BANDS):
            g[(ratio >= lo) & (ratio < hi)] = i
        return np.array([q[str(i)] for i in range(5)], dtype=np.float64)[g]

    def _select(self, road_ids: list[str] | None) -> list[int]:
        if road_ids is None:
            return list(range(self.ctx.n_edges))
        unknown = [r for r in road_ids if r not in self.ctx.sim_index][:10]
        if unknown:
            raise AppError(404, "UNKNOWN_ROAD", "road_ids not in the simulated subnetwork", {"unknown": unknown})
        return [self.ctx.sim_index[r] for r in road_ids]

    def predict_at(self, interval: int, horizon: PredictionHorizon | int, road_ids: list[str] | None = None) -> PredictionSet:
        h = int(horizon)
        sel = self._select(road_ids)
        arr = self.predict_interval(interval, h)
        preds = []
        for i in sel:
            s = arr["speed"][i]
            lvl = int(arr["level"][i])
            preds.append(EdgePrediction(
                road_id=self.ctx.road_ids[i], horizon_min=PredictionHorizon(h),
                predicted_speed_kph=None if np.isnan(s) else round(float(s), 3),
                lower_kph=None if np.isnan(arr["lower"][i]) else round(float(arr["lower"][i]), 3),
                upper_kph=None if np.isnan(arr["upper"][i]) else round(float(arr["upper"][i]), 3),
                predicted_congestion_level=None if lvl < 0 else lvl,
                model=f"{arr['source'][i]}@{self.model_version}" if not str(arr["source"][i]).startswith("none") else "unavailable",
                reliability=str(arr["reliability"][i]), degraded=bool(arr["degraded"][i]),
                uncertainty_reliable=bool(arr["uncertainty_reliable"][i]), ood=bool(arr["ood"][i])))
        as_of = self.ctx.timestamp_of(interval).to_pydatetime()
        return PredictionSet(**compute_freshness(as_of, now=as_of), horizon_min=PredictionHorizon(h), predictions=preds)

    def predict(self, horizon: PredictionHorizon, road_ids: list[str] | None) -> PredictionSet:
        """Forecast from the current replay interval (``ctx.clock``); ``as_of`` is replayed synthetic time."""
        return self.predict_at(self.ctx.clock.current_interval(), horizon, road_ids)

    def predict_arrays(self, interval: int, horizon_min: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, str] | None:
        """(speed, lower, upper, model_label) as float arrays of length n_edges in sim_edge_index order, forecast made
        at replay ``interval`` for ``horizon_min`` in {5, 15, 30}. NaN where no prediction (no bounds on fallback rows).
        Cached per (dataset version, model version, interval, horizon); None when no road has a value. A missing
        feature table raises ``DatasetUnavailableError`` (503). The arrays are shared: callers must not modify them."""
        arr = self.predict_interval(int(interval), int(horizon_min))
        if not np.isfinite(arr["speed"]).any():
            return None
        return arr["speed"], arr["lower"], arr["upper"], arr["label"]

    def predict_batch(self, horizons: list[int] | None = None, road_ids: list[str] | None = None,
                      interval: int | None = None) -> dict[int, PredictionSet]:
        iv = self.ctx.clock.current_interval() if interval is None else int(interval)
        return {int(h): self.predict_at(iv, h, road_ids) for h in (horizons or list(HORIZON_INTERVALS))}


def build_prediction_service(ctx: Any, artifact_dir: Path | None = None) -> CongestionPredictionModelService:
    """Factory used by the app wiring (registry name ``congestion_predictions``)."""
    return CongestionPredictionModelService(ctx, artifact_dir)
