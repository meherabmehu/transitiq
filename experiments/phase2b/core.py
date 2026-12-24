"""Phase 2B experiment core: legal route sets, strategy engine, online predictor, paired runs and metrics.

Simulation results only (synthetic V2.1 network/demand in the aggregate fluid queue engine QueueModelV2); they are not
Dhaka measurements. See experiments/phase2b/README.md for the protocol and commands.
"""

from __future__ import annotations

import copy
import os
import pickle
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))

from app.intelligence import EdgeCostModel, Strategy, assign_many  # noqa: E402
from scripts.common import DATASETS, load_config  # noqa: E402
from scripts.generation import demand as dm  # noqa: E402
from scripts.generation.network_model import PathSet  # noqa: E402
from scripts.generation.queue_model_v2 import QueueModelV2  # noqa: E402

CACHE = Path(os.environ.get("PHASE2B_CACHE", Path(tempfile.gettempdir()) / "transitiq_phase2b_cache"))
RESULTS = Path(__file__).resolve().parent / "results"
CHARTS = Path(__file__).resolve().parent / "charts"
VERSION = "v2.1"
IPD = 288
# protocol (docs/evaluation.md section 3): 00:00-06:00 canonical warm-up (shared snapshot), strategies active from 06:00,
# 06:00-07:00 warm-up excluded from metrics, demand until 12:00, drain-down 12:00-13:00 without new trips.
T_ACTIVE, T_EVAL, T_DEMAND_END, T_END = 72, 84, 144, 156
REPORT_EPS = 0.15  # fairness threshold of H2 / plan.md


# ----------------------------------------------------------------------------------------------------------------------
# setup and legal route sets
# ----------------------------------------------------------------------------------------------------------------------
@dataclass
class Routes:
    paths: PathSet          # extended path set (canonical candidate paths first, then legal penalty alternatives)
    n_canon: int
    canon: np.ndarray       # (P,) bool
    legal: np.ndarray       # (P,) bool: every movement allowed
    legal_idx: np.ndarray   # indices of legal paths
    seg_route: np.ndarray   # flattened legal routes (route = position in legal_idx)
    seg_edge: np.ndarray
    route_od: np.ndarray    # OD of each legal route
    path_len_m: np.ndarray  # (P,)
    path_tff: np.ndarray    # (P,)
    od_ids: list[str]


def _setup_cached(cfg: dict):
    from scripts.diagnostics.sim_harness import Setup
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / "setup_v2_1_seed42.pkl"
    if f.exists():
        with f.open("rb") as fh:
            return pickle.load(fh)
    s = Setup(cfg, 42)
    with f.open("wb") as fh:
        pickle.dump(s, fh)
    return s


def build_pathset(path_edges: list[np.ndarray], path_od, path_rank, tff, n_od) -> PathSet:
    seg_path, seg_edge, seg_next, first = [], [], [], []
    off = 0
    for p, e in enumerate(path_edges):
        n = len(e)
        first.append(off)
        seg_path += [p] * n
        seg_edge += list(map(int, e))
        seg_next += list(range(off + 1, off + n)) + [-1]
        off += n
    return PathSet(np.asarray(path_od, np.int32), np.asarray(path_rank, np.int8), np.asarray(tff, float),
                   [np.asarray(e, np.int32) for e in path_edges], np.asarray(seg_path, np.int32), np.asarray(seg_edge, np.int32),
                   np.asarray(seg_next, np.int64), np.asarray(first, np.int64), int(n_od))


def load_world():
    """(cfg, setup, routes). Setup is the canonical V2.1 Setup (zones/OD/candidate paths, seed 42)."""
    cfg = load_config(version=VERSION)
    setup = _setup_cached(cfg)
    net, paths = setup.net, setup.paths
    rid = np.asarray(net.road_id, str)
    idx = {r: i for i, r in enumerate(rid)}
    zid = setup.zones["zone_id"].astype(str).tolist()
    od_ids = [f"{zid[o]}>{zid[d]}" for o, d in setup.od.od_pairs]
    od_of = {k: i for i, k in enumerate(od_ids)}
    mv = pd.read_parquet(DATASETS / "derived" / "intersection_movements.parquet")
    bad = {(idx[a], idx[b]) for a, b, ok in zip(mv["from_road_id"], mv["to_road_id"], mv["is_valid_movement"]) if not ok and a in idx and b in idx}
    tr = pd.read_parquet(DATASETS / "supplementary" / "turn_restrictions.parquet")
    tr = tr[(tr["mapping_status"] == "mapped_sim_network") & tr["restriction_type"].astype(str).str.startswith("no_")]
    bad |= {(idx[a], idx[b]) for a, b in zip(tr["from_edge"], tr["to_edge"]) if a in idx and b in idx}

    def is_legal(e: np.ndarray) -> bool:
        if any(net.target[a] != net.source[b] for a, b in zip(e[:-1], e[1:])):
            return False
        return not any((int(a), int(b)) in bad for a, b in zip(e[:-1], e[1:]))

    pe = [np.asarray(e, np.int32) for e in paths.path_edges]
    p_od, p_rank, p_tff = list(paths.path_od), list(paths.path_rank), list(paths.path_tff)
    n_canon = len(pe)
    have = {(int(o), tuple(map(int, e))) for o, e in zip(p_od, pe)}
    alt = pd.read_parquet(DATASETS / "derived" / "alternative_paths.parquet")
    for r in alt[alt["route_source"] != "existing_candidate_path"].itertuples(index=False):
        o = od_of.get(r.od_id)
        ids = r.ordered_edge_ids.split(";")
        if o is None or not all(x in idx for x in ids):
            continue
        e = np.array([idx[x] for x in ids], np.int32)
        if (o, tuple(map(int, e))) in have or net.source[e[0]] != setup.od.od_nodes[o][0] or net.target[e[-1]] != setup.od.od_nodes[o][1]:
            continue
        have.add((o, tuple(map(int, e))))
        pe.append(e), p_od.append(o), p_rank.append(99), p_tff.append(float(net.tff_s[e].sum()))
    ext = build_pathset(pe, p_od, p_rank, p_tff, paths.n_od)
    legal = np.array([is_legal(e) for e in pe])
    canon = np.arange(len(pe)) < n_canon
    li = np.nonzero(legal)[0]
    sr = np.concatenate([np.full(len(pe[p]), k) for k, p in enumerate(li)])
    se = np.concatenate([pe[p] for p in li]).astype(np.int64)
    plen = np.array([net.length_m[e].sum() for e in pe])
    routes = Routes(ext, n_canon, canon, legal, li, sr, se, ext.path_od[li].astype(np.int64), plen, ext.path_tff, od_ids)
    return cfg, setup, routes


# ----------------------------------------------------------------------------------------------------------------------
# online predictor
# ----------------------------------------------------------------------------------------------------------------------
def historical_profile(net) -> np.ndarray:
    """Same-slot mean ground-truth edge travel time (s), weekdays of the V2.1 train split (1-21 Sept 2026): (288, N)."""
    f = CACHE / "hist_profile_weekday_train.npy"
    if f.exists():
        return np.load(f)
    import pyarrow.parquet as pq
    tab = pq.read_table(DATASETS / "synthetic" / "v2_1" / "historical_traffic.parquet",
                        columns=["timestamp", "road_id", "true_travel_time_sec", "is_weekend"],
                        filters=[("timestamp", "<=", pd.Timestamp("2026-09-21 23:25", tz="Asia/Dhaka"))]).to_pandas()
    tab = tab[~tab["is_weekend"].astype(bool)]
    idx = {r: i for i, r in enumerate(np.asarray(net.road_id, str))}
    tab["e"] = tab["road_id"].map(idx)
    tab = tab.dropna(subset=["e"])
    ts = tab["timestamp"].dt.tz_convert("Asia/Dhaka")
    tab["slot"] = ts.dt.hour * 12 + ts.dt.minute // 5
    g = tab.groupby(["slot", "e"])["true_travel_time_sec"].mean()
    prof = np.tile(net.tff_s.astype(float), (IPD, 1))
    prof[g.index.get_level_values(0).to_numpy(int), g.index.get_level_values(1).to_numpy(int)] = g.to_numpy(float)
    CACHE.mkdir(parents=True, exist_ok=True)
    np.save(f, prof)
    return prof


class Predictor:
    """Online forecast available at decision time (documented in the report).

    pred(t) = mean over h = 1, 2 of  hist[s + h] * (1 + (obs / hist[s] - 1) * phi ** h),  s = slot of the latest observation,
    i.e. the historical same-slot profile (train days) corrected by the current/historical ratio decaying with phi = 0.8 per
    5-min step. Floored at free-flow time. Controlled multiplicative error: pred * max(0.1, 1 + sigma z), z ~ N(0, 1)
    i.i.d. per edge and interval, drawn from a stream that depends only on (seed, sigma) (common random numbers).
    """

    def __init__(self, hist: np.ndarray, tff: np.ndarray, phi: float = 0.8):
        self.hist, self.tff, self.phi = hist, tff, phi

    def __call__(self, slot_obs: int, obs: np.ndarray) -> np.ndarray:
        h0 = np.maximum(self.hist[slot_obs % IPD], 1e-6)
        ratio = obs / h0 - 1.0
        out = np.zeros_like(obs)
        for h in (1, 2):
            out += self.hist[(slot_obs + h) % IPD] * (1 + ratio * self.phi ** h)
        return np.maximum(out / 2, self.tff)


# ----------------------------------------------------------------------------------------------------------------------
# strategy engine
# ----------------------------------------------------------------------------------------------------------------------
class StrategyEngine(QueueModelV2):
    """QueueModelV2 whose split_demand routes the adopted share with a strategy over legal routes.

    Non-adopters keep the canonical logit + habitual choice over the canonical candidate paths (including the 6 paths with
    a prohibited movement), restricted to exactly the parent's arithmetic, so 0 % adoption reproduces canonical behaviour.
    """

    ctx: dict = {}

    def configure(self, routes: Routes, variant: dict | None, predictor: Predictor | None, seed: int) -> None:
        self.routes, self.variant, self.predictor = routes, variant, predictor
        self.t_int = getattr(self, "t_int", 0)
        self.obs_hist: list[np.ndarray] = getattr(self, "obs_hist", [])
        self.flow_hist: list[np.ndarray] = getattr(self, "flow_hist", [])
        self.ad_edge_vph = np.zeros(self.N)
        sigma = float((variant or {}).get("sigma", 0.0))
        self.noise_rng = np.random.default_rng([seed, 2026, int(round(sigma * 1000))])
        self._seed = seed
        self.log = {"adopt_flow": {}, "fast_route": {}, "pred_detour": {}, "fallback_veh": 0.0, "adopt_veh": 0.0, "pred": {}}

    def split_demand(self, od_trips, edge_tt, closed):
        pt = self._split(od_trips, edge_tt, closed)
        self.last_pt = pt
        return pt

    def _split(self, od_trips, edge_tt, closed):
        p = self.paths
        R = self.routes
        n_od = p.n_od
        t = self.t_int
        self.t_int += 1
        self.obs_hist.append(np.asarray(edge_tt, float).copy())
        self.flow_hist.append(self.last_inflow_vph.copy())
        cost_min = np.bincount(p.seg_path, weights=edge_tt[p.seg_edge], minlength=self.P) / 60.0
        path_closed = np.bincount(p.seg_path, weights=closed[p.seg_edge].astype(float), minlength=self.P) > 0
        open_ = ~path_closed
        copen = open_ & R.canon
        best = np.full(n_od, np.inf)
        np.minimum.at(best, p.path_od[copen], cost_min[copen])
        util = np.where(copen, np.exp(-self.theta * np.clip(cost_min - best[p.path_od], 0, 60)), 0.0)
        denom = np.bincount(p.path_od, weights=util, minlength=n_od)
        logit = np.divide(util, denom[p.path_od], out=np.zeros(self.P), where=denom[p.path_od] > 0)
        rank0_open = np.zeros(n_od, bool)
        r0 = (p.path_rank == 0) & R.canon
        rank0_open[p.path_od[r0]] = open_[r0]
        h = np.where(rank0_open[p.path_od], self.habitual, 0.0)
        share = (1 - h) * logit + h * r0
        servable = denom > 0
        stranded = np.bincount(p.path_od, weights=np.where(path_closed, self.W, 0.0), minlength=n_od)
        self.W[path_closed] = 0.0
        demand = od_trips + stranded
        self.counters.generated += float(od_trips.sum())

        # decision-time fastest legal route (current lagged travel times) for the realised-detour metric
        cur_route = np.bincount(R.seg_route, weights=np.where(closed, np.inf, edge_tt)[R.seg_edge], minlength=len(R.legal_idx))
        from app.intelligence.strategies import _group_argmin
        fr = _group_argmin(cur_route, R.route_od, n_od)
        self.log["fast_route"][t] = np.where(fr >= 0, R.legal_idx[np.maximum(fr, 0)], -1)

        v = self.variant
        alpha = float(v["adoption"]) if (v and v.get("strategy") and t >= T_ACTIVE) else 0.0
        if alpha <= 0:
            self.counters.unserved += float(demand[~servable].sum())
            demand = np.where(servable, demand, 0.0)
            self.ad_edge_vph = np.zeros(self.N)
            return demand[p.path_od] * share
        s = Strategy(v["strategy"])
        d = int(v.get("delay", 0))
        obs = self.obs_hist[max(0, len(self.obs_hist) - 1 - d)]
        flow_tot = self.flow_hist[max(0, len(self.flow_hist) - 1 - d)]
        tff = self.net.tff_s
        cm = EdgeCostModel(tff, self.base_cap * self.cap_mult_now, self.net.length_m, closed=closed,
                           alpha=float(v.get("bpr_alpha", 0.15)), beta=float(v.get("bpr_beta", 4.0)))
        pred = None
        z = self.noise_rng.standard_normal(self.N)
        if s.predictive:
            pred = self.predictor(t - 1 - d, obs)
            sig = float(v.get("sigma", 0.0))
            if sig > 0:
                pred = np.maximum(pred * np.maximum(0.1, 1 + sig * z), tff)
            em = v.get("err_model")
            if em:
                pred = apply_error_model(self, pred, obs, z, em)
            self.log["pred"][t] = pred.astype(np.float32)
        bg = np.maximum(0.0, flow_tot - self.ad_edge_vph)
        if s.coordinated:
            # remove the adopters' own last-interval load from the observation (they are re-assigned now)
            def strip(x):
                inc = cm.loaded_time(np.where(closed, np.inf, x), bg, np.maximum(0.0, flow_tot - bg)) - x
                return np.where(closed, np.inf, np.maximum(tff, x - np.where(np.isfinite(inc), inc, 0.0)))
            cur_in, pred_in, load = strip(obs), (None if pred is None else strip(pred)), bg
        else:
            cur_in, pred_in, load = np.where(closed, np.inf, obs), (None if pred is None else np.where(closed, np.inf, pred)), bg
        dem_ad = alpha * demand
        res = assign_many(s, R.seg_route, R.seg_edge, R.route_od, n_od, dem_ad, cur_in, pred_in, load, cm,
                          epsilon=float(v.get("epsilon", REPORT_EPS)), n_chunks=int(v.get("n_chunks", 10)),
                          interval_s=self.interval_s, externality_weight=float(v.get("ext_weight", 1.0)))
        dem_bg = (1 - alpha) * demand
        self.counters.unserved += float(dem_bg[~servable].sum() + dem_ad[~res.served].sum())
        pt = np.where(servable, dem_bg, 0.0)[p.path_od] * share
        af = np.zeros(self.P)
        af[R.legal_idx] = res.flow_veh
        pt = pt + af
        self.ad_edge_vph = res.edge_added_vph
        self.log["adopt_flow"][t] = af.astype(np.float32)
        self.log["pred_detour"][t] = res.pred_detour
        self.log.setdefault("eta", {})[t] = res.eta_s.astype(np.float32)
        self.log["adopt_veh"] += float(dem_ad[res.served].sum())
        self.log["fallback_veh"] += float(dem_ad[res.fallback].sum())
        return pt

    cap_mult_now = 1.0


# ----------------------------------------------------------------------------------------------------------------------
# scenarios
# ----------------------------------------------------------------------------------------------------------------------
def _iv(hhmm: str) -> int:
    h, m = map(int, hhmm.split(":"))
    return int(round((h * 60 + m) / 5))


def scenario_spec(sid: str, rid_index: dict) -> dict:
    """Incident schedule of a catalog scenario (intervals of the 5-min day grid)."""
    import json
    cat = {s["scenario_id"]: s for s in json.loads((DATASETS / "scenarios" / "scenario_catalog.json").read_text(encoding="utf-8"))["scenarios"]}
    s = cat[sid]
    inc = s.get("incident_configuration") or {}
    spec = {"scenario_id": sid, "name": s["name"], "capacity": [], "closure": []}
    if inc.get("affected_edge_id") and inc["affected_edge_id"] != "ALL":
        e = rid_index[inc["affected_edge_id"]]
        a = _iv(inc["start_time"])
        b = int(round((int(inc["start_time"][:2]) * 60 + int(inc["start_time"][3:]) + inc["duration_minutes"]) / 5))
        if float(inc["capacity_multiplier"]) <= 0:
            spec["closure"].append((e, a, b))
        else:
            spec["capacity"].append((e, a, b, float(inc["capacity_multiplier"])))
        spec["incident_edge"], spec["incident_window"] = e, (a, b)
    return spec


def interval_conditions(spec: dict, t: int, N: int) -> tuple[np.ndarray, np.ndarray]:
    cap = np.ones(N)
    closed = np.zeros(N, bool)
    for e, a, b, m in spec["capacity"]:
        if a <= t < b:
            cap[e] *= m
    for e, a, b in spec["closure"]:
        if a <= t < b:
            closed[e] = True
    return cap, closed


def demand_draws(cfg: dict, setup, seed: int, demand_mult: float, t_end: int = T_DEMAND_END) -> np.ndarray:
    """Poisson OD draws identical to sim_harness.simulate (controlled mode, first day 2026-09-01, weekday)."""
    od = setup.od
    dcfg = cfg["demand"]
    ss = np.random.SeedSequence(seed)
    rng_poi = [np.random.default_rng(s) for s in ss.spawn(6)][5]
    prof = np.array(dcfg["weekday_hourly_profile"])
    vol = dcfg["base_daily_trips"] * demand_mult
    scale = vol / prof.sum() / 12
    out = np.zeros((IPD, len(od.od_nodes)))
    for i in range(IPD):
        hour = i // 12
        a, b = dm.hourly_mix(hour, cfg)
        expected = (od.m_off * (1 - min(1.0, a + b)) + od.m_am * a + od.m_pm * b) * (scale * prof[hour])
        out[i] = rng_poi.poisson(expected).astype(float)
    out[t_end:] = 0.0
    return out


# ----------------------------------------------------------------------------------------------------------------------
# runs and metrics
# ----------------------------------------------------------------------------------------------------------------------
def wq(v: np.ndarray, w: np.ndarray, q: float) -> float:
    m = (w > 0) & np.isfinite(v)
    if not m.any():
        return float("nan")
    o = np.argsort(v[m])
    cw = np.cumsum(w[m][o]) / w[m].sum()
    return float(v[m][o][min(np.searchsorted(cw, q), len(o) - 1)])


def gini(x: np.ndarray, w: np.ndarray) -> float:
    m = (w > 0) & np.isfinite(x)
    if not m.any() or x[m].sum() == 0:
        return float("nan")
    o = np.argsort(x[m])
    x, w = x[m][o], w[m][o]
    cw = np.cumsum(w)
    cxw = np.cumsum(x * w)
    # weighted Gini via Lorenz curve area
    L = np.concatenate([[0], cxw / cxw[-1]])
    F = np.concatenate([[0], cw / cw[-1]])
    return float(1 - np.sum((F[1:] - F[:-1]) * (L[1:] + L[:-1])))


def traverse(TT: np.ndarray, path_edges: list[np.ndarray], t_dep: np.ndarray, t0: int) -> np.ndarray:
    """Time-dependent traversal time (s) of every path for departures at the start of intervals ``t_dep``.

    TT[k] holds the edge travel times of interval t0 + k (clamped to the last available interval)."""
    P = len(path_edges)
    L = max(len(e) for e in path_edges)
    E = np.full((P, L), -1, np.int64)
    for p, e in enumerate(path_edges):
        E[p, :len(e)] = e
    out = np.zeros((len(t_dep), P))
    for j, td in enumerate(t_dep):
        clock = np.full(P, (td - t0) * 300.0)
        for k in range(L):
            e = E[:, k]
            m = e >= 0
            ki = np.clip((clock // 300).astype(int), 0, len(TT) - 1)
            clock = np.where(m, clock + TT[ki, np.maximum(e, 0)], clock)
        out[j] = clock - (td - t0) * 300.0
    return out


def _choice_metrics(m, routes, tau, W_ad, dep) -> dict:
    """Adopters only: ETA error of the strategy's own forecast, ex-post route regret, route switching between intervals."""
    if W_ad.sum() <= 0 or "eta" not in m.log:
        return {}
    li, rod = routes.legal_idx, routes.route_od
    n_od = routes.paths.n_od
    err_w = err_abs = reg = 0.0
    sw_w = sw_tot = 0.0
    prev = None
    for j, t in enumerate(dep):
        f = W_ad[j][li]
        if f.sum() <= 0 or t not in m.log["eta"]:
            prev = None
            continue
        eta = m.log["eta"][t].astype(float)
        tl = tau[j][li]
        ok = (f > 0) & np.isfinite(eta)
        err_w += float((f[ok] * (eta[ok] - tl[ok])).sum())
        err_abs += float((f[ok] * np.abs(eta[ok] - tl[ok])).sum())
        best = np.full(n_od, np.inf)
        np.minimum.at(best, rod, tl)
        reg += float((f * (tl - best[rod])).sum())
        main = np.full(n_od, -1)
        order = np.lexsort((-f, rod))
        first = np.ones(len(order), bool)
        first[1:] = rod[order][1:] != rod[order][:-1]
        main[rod[order][first]] = order[first]
        dem = np.bincount(rod, weights=f, minlength=n_od)
        if prev is not None:
            both = (main >= 0) & (prev >= 0) & (dem > 0)
            sw_w += float(dem[both & (main != prev)].sum())
            sw_tot += float(dem[both].sum())
        prev = np.where(dem > 0, main, -1)
    tot = float(W_ad.sum())
    return {"eta_bias_s_adopt": err_w / tot, "eta_mae_s_adopt": err_abs / tot, "route_regret_s_adopt": reg / tot,
            "route_regret_veh_h_adopt": reg / 3600.0, "route_switch_share_adopt": sw_w / sw_tot if sw_tot > 0 else float("nan")}


_RESID: dict = {}


def apply_error_model(m, pred: np.ndarray, obs: np.ndarray, z: np.ndarray, em: dict) -> np.ndarray:
    """Realistic forecast error from the ML residual profiles (ml/evaluation/results/residual_profiles.json).

    Residual r = predicted - observed speed (km/h) is drawn per edge by inverse-CDF interpolation of the condition's
    15-min quantiles (q01..q99) at u = Phi(z'), z' = sqrt(rho) z_cluster + sqrt(1 - rho) z_edge (junction clusters; rho = 0
    independent). The predicted speed becomes v + r (floored at 1 km/h, capped at free-flow speed). ``incident_aware``:
    edges with an active capacity incident use the 'incident' quantiles. ``bias_mult`` scales the resulting time
    (systematic over/under-prediction). ``fallback_rel_width`` > 0: where the condition's 90 % interval width
    (q95 - q05) exceeds that share of the predicted speed, the current observation is used instead (confidence-aware).
    """
    from scipy.stats import norm
    if not _RESID:
        import json
        _RESID.update(json.loads((ROOT / "ml" / "evaluation" / "results" / "residual_profiles.json").read_text(encoding="utf-8")))
    H = _RESID["horizons"][em.get("horizon", "15min")]
    qs = np.array(_RESID["quantiles"], float) / 100.0

    def qvals(cond):
        q = H[cond]["quantiles"]
        return np.array([q[f"q{int(round(x * 100)):02d}"] for x in qs])
    L = m.net.length_m
    vmax = m.net.ffs_kph
    v = np.clip(L / np.maximum(pred, 1e-6) * 3.6, 1.0, vmax)
    rho = float(em.get("rho", 0.0))
    if rho > 0:
        if not hasattr(m, "_clu"):
            cl = m.attributes["cluster_id"].to_numpy()
            _, m._clu = np.unique(cl, return_inverse=True)
            m._clu_rng = np.random.default_rng([int(m.__dict__.get("_seed", 0)), 2027])
        zc = m._clu_rng.standard_normal(int(m._clu.max()) + 1)
        z = np.sqrt(rho) * zc[m._clu] + np.sqrt(1 - rho) * z
    u = np.clip(norm.cdf(z), qs[0], qs[-1])
    qv = qvals(em.get("cond", "canonical"))
    r = np.interp(u, qs, qv)
    inc = np.asarray(m.cap_mult_now) < 1.0 if not np.isscalar(m.cap_mult_now) else np.zeros(len(v), bool)
    if em.get("incident_aware") and inc.any():
        r = np.where(inc, np.interp(u, qs, qvals("incident")), r)
    v2 = np.clip(v + r, 1.0, vmax)
    out = np.maximum(L / (v2 / 3.6) * float(em.get("bias_mult", 1.0)), m.net.tff_s)
    fw = float(em.get("fallback_rel_width", 0.0))
    if fw > 0:
        width = np.full(len(v), qv[qs.tolist().index(0.95)] - qv[qs.tolist().index(0.05)])
        if em.get("incident_aware") and inc.any():
            qi = qvals("incident")
            width = np.where(inc, qi[qs.tolist().index(0.95)] - qi[qs.tolist().index(0.05)], width)
        wide = width > fw * v
        out = np.where(wide, obs, out)
        m.log["fallback_edges"] = m.log.get("fallback_edges", 0) + int(wide.sum())
        m.log["fallback_checks"] = m.log.get("fallback_checks", 0) + len(v)
    return out


def make_engine(cfg, setup, routes) -> StrategyEngine:
    return StrategyEngine(setup.net, routes.paths, cfg)


def warmup(cfg, setup, routes, D: np.ndarray, seed: int, until: int = T_ACTIVE) -> StrategyEngine:
    m = make_engine(cfg, setup, routes)
    m.configure(routes, None, None, seed)
    N = setup.net.n_edges
    rc, rs = dm.rain_multipliers(np.zeros(1, np.float32), cfg)
    for t in range(until):
        m.cap_mult_now = np.full(N, float(rc[0]))
        pt = m.split_demand(D[t], m.last_tt, np.zeros(N, bool))
        m.run_interval(pt, np.full(N, float(rc[0])), np.full(N, float(rs[0])), np.zeros(N, bool))
    return m


def run_variant(snapshot: StrategyEngine, cfg, setup, routes, D, spec, variant: dict, seed: int, predictor,
                t_start: int = T_ACTIVE, t_eval: int = T_EVAL, t_end: int = T_END, keep_edges: bool = False,
                t_dep_end: int | None = None) -> dict:
    t0 = time.time()
    m = copy.deepcopy(snapshot)
    m.configure(routes, variant if variant.get("strategy") else None, predictor, seed)
    net = setup.net
    N = net.n_edges
    P = routes.paths.path_od.shape[0]
    n = t_end - t_start
    TT = np.zeros((n, N), np.float32)
    PT = np.zeros((n, P), np.float32)
    VH = np.zeros(n)
    over = np.zeros((n, N), bool)
    q_mean = np.zeros((n, N), np.float32)
    occ_k = np.zeros((n, N), np.float32) if keep_edges else None
    vc = np.zeros((n, N), np.float32)
    resid = 0.0
    c_start = None
    storage = m.storage_eff
    for k, t in enumerate(range(t_start, t_end)):
        cap, closed = interval_conditions(spec, t, N)
        if t == t_eval:
            c_start = dict(m.counters.__dict__)
        m.cap_mult_now = cap
        pt = m.split_demand(D[t], m.last_tt, closed)
        st = m.run_interval(pt, cap, np.ones(N), closed)
        c = st.counters
        resid = max(resid, abs(c["generated"] - (c["completed"] + c["diverted_closure"] + c["diverted_gridlock"] + c["unserved"]
                                                + c["waiting_at_origin"] + c["in_network"])))
        TT[k] = st.travel_time_s
        PT[k] = pt
        VH[k] = st.mean_occupancy.sum() * 300 / 3600 + c["waiting_at_origin"] * 300 / 3600
        cap_e = np.maximum(st.capacity_vph, 1e-6)
        vc[k] = np.where(st.capacity_vph > 0, st.inflow * 12 / cap_e, 0)
        q_mean[k] = st.mean_queue
        if keep_edges:
            occ_k[k] = st.mean_occupancy
        over[k] = ((vc[k] > 0.9) | (st.mean_queue > 0.5 * np.maximum(storage, 1e-9))) & ~m.is_conn
    c_end = dict(m.counters.__dict__)
    # unfinished penalty at the end of drain-down: remaining free-flow time of vehicles on segments + at origins
    seg_tff = net.tff_s[m.seg_edge]
    # segments of a path are contiguous and ordered in V2's construction: suffix sums give the remaining free-flow time
    seg_ids = np.arange(m.S)
    path_of = m.seg_path
    csum = np.zeros(m.S)
    order = np.lexsort((-seg_ids, path_of))
    acc, prev = 0.0, -1
    for s in order:
        if path_of[s] != prev:
            acc, prev = 0.0, path_of[s]
        acc += seg_tff[s]
        csum[s] = acc
    in_net = m.R + m.Q
    pen_s = float((in_net * csum).sum() + (m.W * routes.path_tff).sum())
    unfinished = float(in_net.sum() + m.W.sum())
    ev = slice(t_eval - t_start, n)
    tstt = float(VH[ev].sum() + pen_s / 3600.0)
    # trip-level (fluid cohorts) metrics for departures in the evaluation window
    dep = np.arange(t_eval, t_dep_end or T_DEMAND_END)
    tau = traverse(TT, routes.paths.path_edges, dep, t_start)  # (len(dep), P) seconds
    W_all = PT[dep - t_start].astype(float)
    W_ad = np.zeros_like(W_all)
    fast = np.zeros((len(dep), P), np.int64)
    pdet_w, pdet_n = 0.0, 0.0
    for j, t in enumerate(dep):
        if t in m.log["adopt_flow"]:
            W_ad[j] = m.log["adopt_flow"][t]
            pd_ = m.log["pred_detour"][t]
            f = m.log["adopt_flow"][t][routes.legal_idx]
            ok = f > 0
            pdet_w += float((f[ok] * (pd_[ok] > variant.get("epsilon", REPORT_EPS) + 1e-9)).sum()) if variant.get("strategy") == "F" else float((f[ok] * (pd_[ok] > REPORT_EPS + 1e-9)).sum())
            pdet_n += float(f[ok].sum())
        fr = m.log["fast_route"][t]
        fast[j] = fr[routes.paths.path_od]
    tau_fast = np.take_along_axis(tau, np.maximum(fast, 0), axis=1)
    with np.errstate(divide="ignore", invalid="ignore"):
        det = np.where(fast >= 0, tau / tau_fast - 1.0, np.nan)
    extra = np.where(fast >= 0, np.maximum(0.0, tau - tau_fast), np.nan) / 60.0
    out = {
        **{k: variant.get(k) for k in ("name", "strategy", "adoption", "epsilon", "sigma", "ext_weight", "delay", "n_chunks", "bpr_alpha", "bpr_beta")},
        "scenario_id": spec["scenario_id"], "seed": seed,
        "TSTT_veh_h": tstt, "TSTT_in_window_veh_h": float(VH[ev].sum()), "unfinished_penalty_veh_h": pen_s / 3600.0,
        "unfinished_trips": unfinished,
        "completed_trips": c_end["completed"] - c_start["completed"],
        "generated_trips": c_end["generated"] - c_start["generated"],
        "diverted_closure_trips": c_end["diverted_closure"] - c_start["diverted_closure"],
        "unserved_trips": c_end["unserved"] - c_start["unserved"],
        "mean_tt_min": float((tau * W_all).sum() / max(W_all.sum(), 1e-9) / 60),
        "p50_tt_min": wq(tau.ravel() / 60, W_all.ravel(), 0.5), "p95_tt_min": wq(tau.ravel() / 60, W_all.ravel(), 0.95),
        "total_distance_veh_km": float((W_all * routes.path_len_m[None, :]).sum() / 1000),
        "max_queue_veh": float(q_mean[ev].max()), "mean_total_queue_veh": float(q_mean[ev].sum(axis=1).mean()),
        "overloaded_edge_h": float(over[ev].sum() * 5 / 60),
        "max_vc": float(vc[ev].max()),
        "detour_p50_all": wq(det.ravel(), W_all.ravel(), 0.5), "detour_p95_all": wq(det.ravel(), W_all.ravel(), 0.95),
        "detour_max_all": float(np.nanmax(np.where(W_all > 0.01, det, np.nan))) if (W_all > 0.01).any() else float("nan"),
        "realised_violation_share_all": float((W_all * (det > REPORT_EPS)).sum() / max(W_all.sum(), 1e-9)),
        "mean_extra_min_all": float(np.nansum(extra * W_all) / max(W_all.sum(), 1e-9)),
        "gini_extra_all": gini(extra.ravel(), W_all.ravel()),
        "adopted_trips": float(W_ad.sum()),
        "detour_p95_adopt": wq(det.ravel(), W_ad.ravel(), 0.95) if W_ad.sum() > 0 else float("nan"),
        "detour_max_adopt": float(np.nanmax(np.where(W_ad > 0.01, det, np.nan))) if (W_ad > 0.01).any() else float("nan"),
        "realised_violation_share_adopt": float((W_ad * (det > REPORT_EPS)).sum() / W_ad.sum()) if W_ad.sum() > 0 else float("nan"),
        "mean_tt_min_adopt": float((tau * W_ad).sum() / W_ad.sum() / 60) if W_ad.sum() > 0 else float("nan"),
        "predicted_violation_share_adopt": pdet_w / pdet_n if pdet_n > 0 else float("nan"),
        "fairness_fallback_share": m.log["fallback_veh"] / m.log["adopt_veh"] if m.log["adopt_veh"] > 0 else float("nan"),
        "confidence_fallback_edge_share": m.log["fallback_edges"] / m.log["fallback_checks"] if m.log.get("fallback_checks") else float("nan"),
        **_choice_metrics(m, routes, tau, W_ad, dep),
        "max_conservation_residual": resid, "runtime_s": round(time.time() - t0, 2),
    }
    # in-run prediction accuracy (forecast made at t for interval t, vs realised; persistence = lagged observation)
    if m.log["pred"]:
        ks = [t for t in m.log["pred"] if t_start + 1 <= t < t_end]
        pe = np.array([np.abs(m.log["pred"][t] - TT[t - t_start]).mean() for t in ks])
        pp = np.array([np.abs(TT[t - t_start - 1] - TT[t - t_start]).mean() for t in ks])
        out["pred_mae_s"], out["persistence_mae_s"] = float(pe.mean()), float(pp.mean())
    am = spec.get("alt_mask")
    if am is not None and am.any():
        a, b = spec["incident_window"]
        w = slice(max(a, t_start) - t_start, min(b, t_end) - t_start)
        out["alt_max_vc_incident"] = float(vc[w][:, am].max())
        out["alt_overloaded_edge_h"] = float(over[w][:, am].sum() * 5 / 60)
        out["alt_max_queue_veh"] = float(q_mean[w][:, am].max())
        out["alt_inflow_veh_incident"] = float((vc[w][:, am] * np.asarray(spec["alt_cap"])[None, :]).sum() / 12)
        ie = spec["incident_edge"]
        out["incident_edge_inflow_veh"] = float((vc[w][:, ie] * spec["inc_cap"]).sum() / 12)
    series = pd.DataFrame({"interval": np.arange(t_start, t_end), "veh_h": VH})
    extra_out = {"over_any": over[ev].any(axis=0), "vc": vc, "queue": q_mean, "TT": TT, "PT": PT, "occ": occ_k,
                 "storage": storage, "over": over} if keep_edges else {"over_any": over[ev].any(axis=0)}
    return {"row": out, "series": series, **extra_out}
