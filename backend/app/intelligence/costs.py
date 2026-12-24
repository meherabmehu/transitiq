"""Edge cost model for route assignment (pure numpy, no I/O).

Volume-delay function
---------------------
The standard Bureau of Public Roads (BPR, 1964) function is used::

    t(v) = t0 * (1 + alpha * (v / c) ** beta),     alpha = 0.15, beta = 4

with ``t0`` the free-flow time (s), ``c`` the practical capacity (veh/h) and ``v`` the flow (veh/h). The marginal (system)
cost of one more vehicle per hour is ``d(v t)/dv = t + v dt/dv = t0 * (1 + alpha * (1 + beta) * (v / c) ** beta)``.

Pivot form. Online the router does not know the background flow exactly but observes (or predicts) the edge travel time.
:meth:`EdgeCostModel.loaded_time` therefore pivots the BPR curve on that time: the travel time with ``added`` vehicles per
hour on top of the background flow ``base`` is ``base_tt + t0 * alpha * (((base + added) / c) ** beta - (base / c) ** beta)``.
With no added load this returns the observation itself, so a strategy never contradicts its own information; the BPR
shape only determines how fast an alternative degrades when the system itself sends vehicles there.

Parameter justification: alpha = 0.15 / beta = 4 are the textbook BPR values (U.S. Bureau of Public Roads 1964; Sheffi 1985,
ch. 1). No V2.1 re-fit is made here: in the pivot form the curve only shapes the increment above the observed time, and the
capacity input (``capacity_v2_vph`` of the queue engine: saturation flow x lanes x green ratio) already carries the
signal effect. Both values are constructor arguments so a fitted pair can be substituted.

Invalid inputs are rejected, never silently replaced: NaN anywhere, negative times or flows, and infinite flows raise
``ValueError``. Closed edges are represented explicitly (``closed`` mask, an infinite base time or capacity 0) and always get
an infinite time and marginal cost - never a finite penalty.
"""

from __future__ import annotations

import numpy as np

BPR_ALPHA = 0.15
BPR_BETA = 4.0


def _arr(name: str, x, n: int | None = None, allow_inf: bool = False) -> np.ndarray:
    a = np.asarray(x, dtype=float)
    if a.ndim == 0 and n is not None:
        a = np.full(n, float(a))
    if a.ndim != 1 or (n is not None and len(a) != n):
        raise ValueError(f"{name}: expected a 1-D array of length {n}, got shape {a.shape}")
    if np.isnan(a).any():
        raise ValueError(f"{name}: contains NaN")
    if not allow_inf and np.isinf(a).any():
        raise ValueError(f"{name}: contains inf")
    if (a < 0).any():
        raise ValueError(f"{name}: contains negative values")
    return a


class EdgeCostModel:
    """BPR volume-delay costs for N directed edges.

    Args:
        free_flow_s: free-flow travel time per edge (s), > 0.
        capacity_vph: practical capacity per edge (veh/h), >= 0. Capacity 0 marks the edge closed.
        length_m: optional edge length (m), used by strategy A.
        alpha, beta: BPR parameters.
        closed: optional boolean mask of closed edges.
    """

    def __init__(self, free_flow_s=None, capacity_vph=None, length_m=None, alpha: float = BPR_ALPHA, beta: float = BPR_BETA,
                 closed=None, *, tff_s=None) -> None:
        if (free_flow_s is None) == (tff_s is None):
            raise ValueError("give exactly one of free_flow_s / tff_s (aliases)")
        if capacity_vph is None:
            raise ValueError("capacity_vph is required")
        self.t0 = _arr("free_flow_s", free_flow_s if tff_s is None else tff_s)
        n = len(self.t0)
        if (self.t0 <= 0).any():
            raise ValueError("free_flow_s: must be > 0")
        self.capacity = _arr("capacity_vph", capacity_vph, n, allow_inf=True)
        self.length_m = None if length_m is None else _arr("length_m", length_m, n)
        if not (np.isfinite(alpha) and alpha >= 0 and np.isfinite(beta) and beta >= 1):
            raise ValueError("alpha must be >= 0 and beta >= 1")
        self.alpha, self.beta = float(alpha), float(beta)
        cl = np.zeros(n, bool) if closed is None else np.asarray(closed, bool)
        if cl.shape != (n,):
            raise ValueError("closed: wrong shape")
        self.closed = cl | (self.capacity <= 0)

    @property
    def n_edges(self) -> int:
        return len(self.t0)

    def with_closed(self, closed) -> "EdgeCostModel":
        """Copy with additional closed edges."""
        m = EdgeCostModel.__new__(EdgeCostModel)
        m.__dict__.update(self.__dict__)
        m.closed = self.closed | np.asarray(closed, bool)
        return m

    def with_capacity(self, capacity_vph) -> "EdgeCostModel":
        """Copy with another capacity vector (e.g. incident capacity)."""
        return EdgeCostModel(self.t0, capacity_vph, self.length_m, self.alpha, self.beta, self.closed & (np.asarray(capacity_vph, float) > 0) | self.closed)

    # --- plain BPR ---------------------------------------------------------------------------------------------
    def _x(self, flow_vph) -> np.ndarray:
        v = _arr("flow_vph", flow_vph, self.n_edges)
        with np.errstate(divide="ignore", invalid="ignore"):
            x = np.where(self.closed, 0.0, v / np.where(self.closed, 1.0, self.capacity))
        return x

    def time(self, flow_vph) -> np.ndarray:
        """BPR travel time (s) at ``flow_vph``; inf on closed edges."""
        x = self._x(flow_vph)
        return np.where(self.closed, np.inf, self.t0 * (1 + self.alpha * x ** self.beta))

    def marginal(self, flow_vph) -> np.ndarray:
        """Marginal (system) cost tt + v * dtt/dv (s); inf on closed edges."""
        x = self._x(flow_vph)
        return np.where(self.closed, np.inf, self.t0 * (1 + self.alpha * (1 + self.beta) * x ** self.beta))

    def factor(self, flow_vph) -> np.ndarray:
        """BPR multiplier of the base travel time: 1 + alpha (v/c)^beta (inf on closed edges)."""
        x = self._x(flow_vph)
        return np.where(self.closed, np.inf, 1 + self.alpha * x ** self.beta)

    def marginal_factor(self, flow_vph) -> np.ndarray:
        """Marginal-cost multiplier of the base travel time: 1 + alpha (1 + beta) (v/c)^beta (inf on closed edges)."""
        x = self._x(flow_vph)
        return np.where(self.closed, np.inf, 1 + self.alpha * (1 + self.beta) * x ** self.beta)

    # --- pivot form on an observed / predicted time -----------------------------------------------------------
    def _base(self, base_tt_s) -> tuple[np.ndarray, np.ndarray]:
        b = _arr("base_tt_s", base_tt_s, self.n_edges, allow_inf=True)
        closed = self.closed | np.isinf(b)
        return np.where(closed, 0.0, b), closed

    def loaded_time(self, base_tt_s, base_flow_vph, added_vph) -> np.ndarray:
        """Observed/predicted time pivoted by the BPR increase from ``base_flow_vph`` to ``base_flow_vph + added_vph``."""
        b, closed = self._base(base_tt_s)
        x0, x1 = self._x(base_flow_vph), self._x(np.asarray(base_flow_vph, float) + _arr("added_vph", added_vph, self.n_edges))
        t = b + self.t0 * self.alpha * (x1 ** self.beta - x0 ** self.beta)
        return np.where(closed, np.inf, np.maximum(t, 0.0))

    def loaded_marginal(self, base_tt_s, base_flow_vph, added_vph, externality_weight: float = 1.0) -> np.ndarray:
        """Pivot time plus ``externality_weight`` x total flow x dtt/dv (s).

        externality_weight = 1 is the full marginal (system) cost; 0 is the loaded user time (user-equilibrium increments).
        """
        if not (np.isfinite(externality_weight) and externality_weight >= 0):
            raise ValueError("externality_weight must be finite and >= 0")
        t = self.loaded_time(base_tt_s, base_flow_vph, added_vph)
        x1 = self._x(np.asarray(base_flow_vph, float) + np.asarray(added_vph, float))
        ext = self.t0 * self.alpha * self.beta * x1 ** self.beta  # = v * dtt/dv
        return np.where(np.isinf(t), np.inf, t + externality_weight * ext)
