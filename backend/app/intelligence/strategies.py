"""Routing strategies A-F (docs/evaluation.md section 2) and route assignment (pure numpy, no I/O).

| Id | Route cost                                   | Assignment                              |
|----|----------------------------------------------|-----------------------------------------|
| A  | length                                       | all-or-nothing to the cheapest route    |
| B  | latest observed travel time                  | all-or-nothing                          |
| C  | predicted travel time                        | all-or-nothing                          |
| D  | current marginal cost with anticipated load  | incremental, ``n_chunks`` equal chunks  |
| E  | predicted marginal cost with anticipated load| incremental                             |
| F  | as E, only routes with ETA <= (1+eps) ETA_fastest | incremental, fairness-capped       |

Incremental assignment: the demand is cut into ``n_chunks`` equal chunks; each chunk goes to the open route with the lowest
marginal cost given the load already assigned (anticipated background load + earlier chunks, in veh/h). Edge costs use the
pivot BPR form of :class:`EdgeCostModel` on the current (D) or predicted (E/F) travel time. This is a heuristic
(method of successive averages without iterations), not a proof of system optimality.

Fairness (F): at every chunk the feasible set is re-evaluated with the loaded predicted ETAs; the fastest route is always
feasible, so the predicted detour of every chunk is <= eps by construction. ``fairness_fallback`` is True when, at decision
time (before own load), no route except the fastest satisfies the cap.

Closed routes (any closed edge / infinite time) are never assigned. If no route is open the shares are all zero and the
caller must count the demand as unserved.

``assign_many`` is the vectorised multi-OD version used by the experiments (coordination across all OD pairs in one
interval: chunks of every OD load the same edges). ``assign`` and ``best_route_for_increment`` wrap it for one OD.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

import numpy as np

from .costs import EdgeCostModel


class Strategy(str, Enum):
    A = "A"  # shortest distance
    B = "B"  # current fastest travel time
    C = "C"  # predicted fastest travel time
    D = "D"  # coordinated, current marginal cost with anticipated load
    E = "E"  # predictive coordinated
    F = "F"  # predictive coordinated with fairness cap (TransitIQ)

    @property
    def predictive(self) -> bool:
        return self in (Strategy.C, Strategy.E, Strategy.F)

    @property
    def coordinated(self) -> bool:
        return self in (Strategy.D, Strategy.E, Strategy.F)

    @property
    def label(self) -> str:
        return {"A": "Shortest distance", "B": "Current fastest travel time", "C": "Predicted fastest travel time",
                "D": "Coordinated routing without prediction", "E": "Predictive coordinated routing",
                "F": "Predictive coordinated routing with fairness constraints"}[self.value]


@dataclass
class AssignmentResult:
    shares: np.ndarray            # (R,) share of the demand per route, sums to 1 (or 0 if no open route)
    route_eta_s: np.ndarray       # (R,) ETA under the strategy's information at the final load (inf if closed)
    route_marginal_s: np.ndarray  # (R,) marginal route cost at the final load (A: length m; B/C: ETA)
    fastest_index: int            # route with the lowest ETA at decision time (-1 if none open)
    feasible_mask: np.ndarray     # (R,) open and (for F) within the fairness cap at decision time
    fairness_fallback: bool       # F only: no route except the fastest satisfied the cap at decision time
    predicted_detour: np.ndarray  # (R,) demand-weighted predicted detour at assignment time (nan if unused)


@dataclass
class ManyResult:
    flow_veh: np.ndarray          # (R,) assigned demand per route
    eta_s: np.ndarray             # (R,) ETA at final load
    marginal_s: np.ndarray        # (R,)
    fastest: np.ndarray           # (G,) route index of the decision-time fastest route (-1 none open)
    feasible0: np.ndarray         # (R,) feasible at decision time
    fallback: np.ndarray          # (G,) F fairness fallback
    pred_detour: np.ndarray       # (R,) demand-weighted predicted detour at assignment (nan unused)
    served: np.ndarray            # (G,) group has an open route
    edge_added_vph: np.ndarray    # (N,) load added by this assignment


def _validate_tt(name, x, n):
    a = np.asarray(x, float)
    if a.shape != (n,):
        raise ValueError(f"{name}: expected shape ({n},), got {a.shape}")
    if np.isnan(a).any():
        raise ValueError(f"{name}: contains NaN")
    if (a < 0).any():
        raise ValueError(f"{name}: contains negative values")
    return a


def _group_argmin(cost: np.ndarray, group: np.ndarray, n_groups: int) -> np.ndarray:
    """Per group, the index of the lowest finite cost (ties -> lowest index); -1 if none finite."""
    out = np.full(n_groups, -1, dtype=np.int64)
    fin = np.isfinite(cost)
    if not fin.any():
        return out
    idx = np.nonzero(fin)[0]
    order = idx[np.lexsort((idx, cost[idx], group[idx]))]
    g = group[order]
    first = np.ones(len(order), bool)
    first[1:] = g[1:] != g[:-1]
    out[g[first]] = order[first]
    return out


def flatten_routes(routes: list[np.ndarray], n_edges: int) -> tuple[np.ndarray, np.ndarray]:
    """(seg_route, seg_edge) arrays of a list of edge-index routes; validates indices."""
    sr, se = [], []
    for r, e in enumerate(routes):
        e = np.asarray(e, dtype=np.int64).ravel()
        if len(e) == 0:
            raise ValueError(f"route {r} is empty")
        if (e < 0).any() or (e >= n_edges).any():
            raise ValueError(f"route {r} has edge indices outside 0..{n_edges - 1}")
        sr.append(np.full(len(e), r, np.int64))
        se.append(e)
    return np.concatenate(sr), np.concatenate(se)


def assign_many(strategy: Strategy | str, seg_route: np.ndarray, seg_edge: np.ndarray, route_group: np.ndarray,
                n_groups: int, demand_veh: np.ndarray, current_tt: np.ndarray, predicted_tt: np.ndarray | None,
                anticipated_load_vph: np.ndarray, cost_model: EdgeCostModel, epsilon: float = 0.15, n_chunks: int = 10,
                interval_s: float = 300.0, externality_weight: float = 1.0) -> ManyResult:
    """Assign the demand of ``n_groups`` OD groups over their routes (see module docstring)."""
    s = Strategy(strategy)
    N = cost_model.n_edges
    R = len(route_group)
    cur = _validate_tt("current_tt", current_tt, N)
    pred = cur if predicted_tt is None else _validate_tt("predicted_tt", predicted_tt, N)
    if s.predictive and predicted_tt is None:
        raise ValueError(f"strategy {s.value} needs predicted_tt")
    bg = _validate_tt("anticipated_load_vph", anticipated_load_vph, N)
    if np.isinf(bg).any():
        raise ValueError("anticipated_load_vph: contains inf")
    dem = np.asarray(demand_veh, float)
    if dem.shape != (n_groups,) or np.isnan(dem).any() or (dem < 0).any() or np.isinf(dem).any():
        raise ValueError("demand_veh: must be finite, >= 0, one value per group")
    if not (np.isfinite(epsilon) or epsilon == np.inf) or epsilon < 0:
        raise ValueError("epsilon must be >= 0")
    if int(n_chunks) < 1:
        raise ValueError("n_chunks must be >= 1")
    if interval_s <= 0:
        raise ValueError("interval_s must be > 0")
    n_chunks = int(n_chunks)
    rg = np.asarray(route_group, np.int64)
    base = pred if s.predictive else cur
    closed_e = cost_model.closed | np.isinf(cur) | (np.isinf(pred) if s.predictive else False)
    route_closed = np.bincount(seg_route, weights=closed_e[seg_edge].astype(float), minlength=R) > 0
    rsum = lambda e: np.bincount(seg_route, weights=np.where(closed_e, 0.0, e)[seg_edge], minlength=R)  # noqa: E731
    inf_if_closed = lambda v: np.where(route_closed, np.inf, v)  # noqa: E731
    added = np.zeros(N)
    flow = np.zeros(R)
    det_w = np.zeros(R)

    def eta_now(add):
        return inf_if_closed(rsum(np.where(closed_e, 0.0, cost_model.loaded_time(np.where(closed_e, np.inf, base), bg, add))))

    eta0 = eta_now(added)
    fastest = _group_argmin(eta0, rg, n_groups)
    served = fastest >= 0
    fmin0 = np.where(served, eta0[np.maximum(fastest, 0)], np.inf)
    with np.errstate(invalid="ignore"):
        det0 = eta0 / fmin0[rg] - 1.0
    feasible0 = ~route_closed
    if s is Strategy.F:
        feasible0 = feasible0 & (det0 <= epsilon + 1e-12)
    nfeas = np.bincount(rg, weights=feasible0.astype(float), minlength=n_groups)
    fallback = (s is Strategy.F) & served & (nfeas <= 1)

    if not s.coordinated:
        if s is Strategy.A:
            if cost_model.length_m is None:
                raise ValueError("strategy A needs cost_model.length_m")
            cost = inf_if_closed(rsum(cost_model.length_m))
        else:
            cost = eta0  # B: current, C: predicted (no load)
        pick = _group_argmin(cost, rg, n_groups)
        ok = pick >= 0
        flow[pick[ok]] = dem[ok]
        det_w[pick[ok]] = det0[pick[ok]] * dem[ok]
        added = np.bincount(seg_edge, weights=(flow * 3600.0 / interval_s)[seg_route], minlength=N)
        marg = cost
        eta = eta_now(added) if s is not Strategy.A else eta0
    else:
        chunk = dem / n_chunks
        chunk_vph = chunk * 3600.0 / interval_s
        for _ in range(n_chunks):
            t_e = cost_model.loaded_time(np.where(closed_e, np.inf, base), bg, added)
            m_e = cost_model.loaded_marginal(np.where(closed_e, np.inf, base), bg, added, externality_weight)
            eta = inf_if_closed(rsum(np.where(closed_e, 0.0, t_e)))
            marg = inf_if_closed(rsum(np.where(closed_e, 0.0, m_e)))
            fmin = np.full(n_groups, np.inf)
            np.minimum.at(fmin, rg, eta)
            with np.errstate(invalid="ignore"):
                det = eta / fmin[rg] - 1.0
            c = marg if s is not Strategy.F else np.where(det <= epsilon + 1e-12, marg, np.inf)
            pick = _group_argmin(c, rg, n_groups)
            ok = (pick >= 0) & (chunk > 0)
            p = pick[ok]
            flow[p] += chunk[ok]
            det_w[p] += det[p] * chunk[ok]
            add_r = np.zeros(R)
            add_r[p] = chunk_vph[ok]
            added = added + np.bincount(seg_edge, weights=add_r[seg_route], minlength=N)
        t_e = cost_model.loaded_time(np.where(closed_e, np.inf, base), bg, added)
        m_e = cost_model.loaded_marginal(np.where(closed_e, np.inf, base), bg, added, externality_weight)
        eta = inf_if_closed(rsum(np.where(closed_e, 0.0, t_e)))
        marg = inf_if_closed(rsum(np.where(closed_e, 0.0, m_e)))
    with np.errstate(invalid="ignore", divide="ignore"):
        pdet = np.where(flow > 0, det_w / np.where(flow > 0, flow, 1.0), np.nan)
    return ManyResult(flow, eta, marg, fastest, feasible0, fallback, pdet, served, added)


def route_cost(strategy: Strategy | str, route_edges: np.ndarray, current_tt: np.ndarray, predicted_tt: np.ndarray | None,
               anticipated_load_vph: np.ndarray, cost_model: EdgeCostModel, externality_weight: float = 1.0) -> float:
    """Cost of one route under a strategy at the anticipated load (A: m; B/C: s of travel time; D/E/F: s marginal)."""
    s = Strategy(strategy)
    e = np.asarray(route_edges, np.int64)
    flatten_routes([e], cost_model.n_edges)
    cur = _validate_tt("current_tt", current_tt, cost_model.n_edges)
    pred = cur if predicted_tt is None else _validate_tt("predicted_tt", predicted_tt, cost_model.n_edges)
    if s.predictive and predicted_tt is None:
        raise ValueError(f"strategy {s.value} needs predicted_tt")
    base = pred if s.predictive else cur
    if (cost_model.closed[e] | np.isinf(base[e])).any():
        return float("inf")
    if s is Strategy.A:
        if cost_model.length_m is None:
            raise ValueError("strategy A needs cost_model.length_m")
        return float(cost_model.length_m[e].sum())
    if not s.coordinated:
        return float(base[e].sum())
    bg = _validate_tt("anticipated_load_vph", anticipated_load_vph, cost_model.n_edges)
    m = cost_model.loaded_marginal(base, bg, np.zeros(cost_model.n_edges), externality_weight)
    return float(m[e].sum())


def assign(strategy: Strategy | str, routes: list[np.ndarray], demand_veh: float, current_tt: np.ndarray,
           predicted_tt: np.ndarray | None, anticipated_load_vph: np.ndarray, cost_model: EdgeCostModel,
           epsilon: float = 0.15, n_chunks: int = 10, interval_s: float = 300.0,
           externality_weight: float = 1.0) -> AssignmentResult:
    """Assign ``demand_veh`` vehicles (per ``interval_s``) of one OD pair over ``routes`` (lists of edge indices)."""
    if not routes:
        raise ValueError("routes must not be empty")
    sr, se = flatten_routes(routes, cost_model.n_edges)
    R = len(routes)
    res = assign_many(strategy, sr, se, np.zeros(R, np.int64), 1, np.array([float(demand_veh)]), current_tt, predicted_tt,
                      anticipated_load_vph, cost_model, epsilon, n_chunks, interval_s, externality_weight)
    tot = res.flow_veh.sum()
    if tot > 0:
        shares = res.flow_veh / tot
    elif res.served[0]:
        # zero demand: report the route a unit of demand would take
        shares = np.zeros(R)
        b = best_route_for_increment(strategy, routes, current_tt, predicted_tt, anticipated_load_vph, cost_model, epsilon,
                                     externality_weight=externality_weight)
        shares[b] = 1.0
    else:
        shares = np.zeros(R)
    return AssignmentResult(shares, res.eta_s, res.marginal_s, int(res.fastest[0]), res.feasible0, bool(res.fallback[0]),
                            res.pred_detour)


def best_route_for_increment(strategy: Strategy | str, routes: list[np.ndarray], current_tt: np.ndarray,
                             predicted_tt: np.ndarray | None, anticipated_load_vph: np.ndarray, cost_model: EdgeCostModel,
                             epsilon: float = 0.15, increment_vph: float = 1.0, externality_weight: float = 1.0) -> int:
    """Route index the next unit of demand should take (single online request); -1 if no route is open.

    ``anticipated_load_vph`` should include the load of requests already routed by the coordinator.
    """
    if not routes:
        raise ValueError("routes must not be empty")
    sr, se = flatten_routes(routes, cost_model.n_edges)
    R = len(routes)
    res = assign_many(strategy, sr, se, np.zeros(R, np.int64), 1, np.array([increment_vph * 300.0 / 3600.0]), current_tt,
                      predicted_tt, anticipated_load_vph, cost_model, epsilon, 1, 300.0, externality_weight)
    used = np.nonzero(res.flow_veh > 0)[0]
    if len(used):
        return int(used[0])
    return int(res.fastest[0])
