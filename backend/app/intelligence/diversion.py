"""Assess-before-divert policy (pure numpy, no I/O).

Given the OD pairs whose routes use a disrupted source edge, :func:`plan_diversion` predicts the network cost of moving a
share s in ``shares`` (default 0, 10, 20, 30, 50 %) of their current flow off the source routes, spread over each OD's
alternatives by incremental marginal-cost assignment (coordinated across all affected OD pairs), and returns the share
with the lowest predicted cost. ``s = 0`` ("no diversion") is always a candidate and is chosen whenever no share is
predicted to save at least ``min_gain_veh_h``.

Predicted network cost of a flow vector v (veh/h) over a horizon of T seconds::

    C(v) = sum_e v_e * t_e(v_e) * T / 3600**2      [veh.h]
    t_e(v) = t_obs_e + t0_e * alpha * ((v_e / c_e)**beta - (v_obs_e / c_e)**beta) + q_e(v)

i.e. the pivot BPR of :class:`EdgeCostModel` on the observed time, plus (optionally, ``queue_horizon_s`` > 0) the mean
deterministic over-saturation delay of a queue growing for ``queue_horizon_s``: ``q_e = max(0, v/c - 1) * H / 2`` minus the
same term at the observed flow. c_e is the current (incident) capacity. The estimate is a model; its accuracy is what the
Phase 2B evaluation measures.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .costs import EdgeCostModel
from .strategies import _group_argmin, flatten_routes

DEFAULT_SHARES = (0.0, 0.1, 0.2, 0.3, 0.5)


@dataclass
class DiversionPlan:
    share: float                                  # chosen share (0 = no diversion)
    decision: str                                 # "no_diversion" | "divert"
    predicted_cost_veh_h: dict = field(default_factory=dict)   # share -> predicted network cost over the horizon
    predicted_saving_veh_h: float = 0.0           # cost(0) - cost(share)
    alt_flow_veh: np.ndarray | None = None        # (n_alt,) diverted veh per interval assigned to each alternative route
    reason: str = ""


def _edge_time(cm: EdgeCostModel, base_tt, v_obs, v, queue_h):
    x0 = np.where(cm.closed, 0.0, v_obs / np.where(cm.closed, 1.0, np.maximum(cm.capacity, 1e-9)))
    x1 = np.where(cm.closed, 0.0, v / np.where(cm.closed, 1.0, np.maximum(cm.capacity, 1e-9)))
    tt = base_tt + cm.t0 * cm.alpha * (x1 ** cm.beta - x0 ** cm.beta)
    if queue_h > 0:
        tt = tt + (np.maximum(0.0, x1 - 1.0) - np.maximum(0.0, x0 - 1.0)) * queue_h / 2.0
    return np.maximum(tt, np.minimum(base_tt, cm.t0))  # never below free flow (or the observation, if lower)


def network_cost(cm: EdgeCostModel, base_tt, v_obs, v, horizon_s: float, queue_h: float = 0.0) -> float:
    """Predicted veh.h over ``horizon_s`` of the edge flows ``v`` (veh/h); closed edges must carry no flow."""
    if (v[cm.closed] > 1e-9).any():
        return float("inf")
    m = ~cm.closed
    t = _edge_time(cm, np.where(m, base_tt, 0.0), v_obs, v, queue_h)
    return float((v[m] * t[m]).sum() * horizon_s / 3600.0 ** 2)


def plan_diversion(source_routes: list[np.ndarray], source_od: np.ndarray, source_flow_veh: np.ndarray,
                   alt_routes: list[np.ndarray], alt_od: np.ndarray, current_tt: np.ndarray, observed_flow_vph: np.ndarray,
                   cost_model: EdgeCostModel, shares=DEFAULT_SHARES, n_chunks: int = 10, interval_s: float = 300.0,
                   horizon_s: float = 1800.0, queue_horizon_s: float = 0.0, min_gain_veh_h: float = 0.0) -> DiversionPlan:
    """Choose the diversion share with the lowest predicted network cost (see module docstring).

    source_routes / source_od / source_flow_veh: routes through the disrupted edge, their OD id and current flow
    (veh per interval). alt_routes / alt_od: candidate alternatives (avoiding the source edge) per OD id.
    """
    N = cost_model.n_edges
    cur = np.asarray(current_tt, float)
    vob = np.asarray(observed_flow_vph, float)
    if cur.shape != (N,) or vob.shape != (N,) or np.isnan(cur).any() or np.isnan(vob).any() or (vob < 0).any() or (cur < 0).any():
        raise ValueError("current_tt / observed_flow_vph must be finite-or-inf, non-negative arrays of length N")
    sf = np.asarray(source_flow_veh, float)
    if sf.shape != (len(source_routes),) or (sf < 0).any() or not np.isfinite(sf).all():
        raise ValueError("source_flow_veh must be finite, >= 0, one value per source route")
    if not shares or 0.0 not in [float(s) for s in shares]:
        shares = (0.0, *shares)
    if any(not (0 <= float(s) <= 1) for s in shares):
        raise ValueError("shares must lie in [0, 1]")
    to_vph = 3600.0 / interval_s
    base = np.where(np.isinf(cur), 0.0, cur)
    cm = cost_model.with_closed(np.isinf(cur))
    sod = np.asarray(source_od)
    aod = np.asarray(alt_od)
    ods = np.unique(sod)
    g_of = {int(o): i for i, o in enumerate(ods)}
    n_g = len(ods)
    if alt_routes:
        asr, ase = flatten_routes(alt_routes, N)
        keep = np.array([int(o) in g_of for o in aod])
        agrp = np.array([g_of.get(int(o), -1) for o in aod])
    else:
        asr = ase = np.zeros(0, np.int64)
        keep = np.zeros(0, bool)
        agrp = np.zeros(0, np.int64)
    alt_closed = np.bincount(asr, weights=cm.closed[ase].astype(float), minlength=len(alt_routes)) > 0 if len(alt_routes) else keep
    usable = keep & ~alt_closed
    s_sr, s_se = flatten_routes(source_routes, N)
    od_flow = np.bincount([g_of[int(o)] for o in sod], weights=sf, minlength=n_g)
    has_alt = np.bincount(agrp[usable], minlength=n_g) > 0 if usable.any() else np.zeros(n_g, bool)
    costs, flows = {}, {}
    for s in sorted(float(x) for x in shares):
        v = vob.copy()
        # remove the diverted share from the source routes (only OD pairs that have a usable alternative)
        src_keep = has_alt[[g_of[int(o)] for o in sod]]
        rm = np.where(src_keep, sf * s * to_vph, 0.0)
        v = np.maximum(0.0, v - np.bincount(s_se, weights=rm[s_sr], minlength=N))
        af = np.zeros(len(alt_routes))
        if s > 0 and usable.any():
            chunk = np.where(has_alt, od_flow * s / n_chunks, 0.0)
            for _ in range(n_chunks):
                t = _edge_time(cm, base, vob, v, queue_horizon_s)
                tp = t + cm.t0 * cm.alpha * cm.beta * np.where(cm.closed, 0.0, v / np.maximum(cm.capacity, 1e-9)) ** cm.beta  # marginal
                rc = np.bincount(asr, weights=np.where(cm.closed, np.inf, tp)[ase], minlength=len(alt_routes))
                rc = np.where(usable, rc, np.inf)
                pick = _group_argmin(rc, np.where(agrp >= 0, agrp, 0), n_g)
                ok = (pick >= 0) & (chunk > 0)
                af[pick[ok]] += chunk[ok]
                add = np.zeros(len(alt_routes))
                add[pick[ok]] = chunk[ok] * to_vph
                v = v + np.bincount(ase, weights=add[asr], minlength=N)
        costs[s] = network_cost(cm, base, vob, v, horizon_s, queue_horizon_s)
        flows[s] = af
    best = min(costs, key=lambda k: (costs[k], k))
    gain = costs[0.0] - costs[best]
    if best == 0.0 or gain < min_gain_veh_h:
        why = "no share predicted to reduce network cost" if best == 0.0 else f"predicted saving {gain:.2f} veh.h below threshold"
        return DiversionPlan(0.0, "no_diversion", costs, 0.0, flows[0.0], why)
    return DiversionPlan(best, "divert", costs, gain, flows[best], f"share {best:.0%} minimises predicted network cost")
