"""Vectorised path-based spatial-queue network loading model (data generator).

This is an offline, aggregate (fluid) dynamic network loading model used to
produce internally consistent synthetic traffic states. It is NOT the final
interactive simulator. Per edge it tracks

* running vehicles  R  - travelling along the edge at free-flow speed,
* queued vehicles   Q  - waiting at the downstream end,

per path segment, plus vehicles waiting at their origin to enter (W).

Each substep (default 30 s):
1. running -> queue with a first-order lag  ``alpha = min(1, dt / t_ff_eff)``
   (comparable to Robertson-type platoon dispersion),
2. queues discharge at the effective capacity (incidents, rain),
3. transfers into the next edge are limited by its free storage (spillback),
4. vehicles whose next edge is closed leave the modelled subnetwork
   ("diverted"), and queues blocked longer than a threshold are released
   off-network ("gridlock release") - both are counted explicitly,
5. origin demand enters first edges with the remaining storage.

Vehicle conservation holds exactly per edge:
``occupancy_end - occupancy_start = inflow - outflow`` and network-wide:
``generated = completed + diverted + unserved + in_network + waiting``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from scripts.generation.network_model import PathSet, SimNetwork


@dataclass
class Counters:
    generated: float = 0.0
    entered: float = 0.0
    completed: float = 0.0
    diverted_closure: float = 0.0
    diverted_gridlock: float = 0.0
    unserved: float = 0.0


@dataclass
class IntervalStats:
    inflow: np.ndarray
    outflow: np.ndarray
    mean_queue: np.ndarray
    mean_occupancy: np.ndarray
    end_queue: np.ndarray
    end_running: np.ndarray
    start_occupancy: np.ndarray
    travel_time_s: np.ndarray
    counters: dict = field(default_factory=dict)


class QueueModel:
    def __init__(self, net: SimNetwork, paths: PathSet, cfg: dict) -> None:
        sim = cfg["simulation"]
        rcfg = cfg["routing"]
        self.net = net
        self.paths = paths
        self.dt = float(sim["substep_seconds"])
        self.interval_s = float(sim["interval_minutes"] * 60)
        self.n_sub = int(round(self.interval_s / self.dt))
        self.max_tt = float(sim["max_edge_travel_time_s"])
        self.eps_rate = float(sim["min_outflow_rate_for_delay_vps"])
        self.gridlock_steps = int(sim["gridlock_release_minutes"] * 60 / self.dt)
        self.gridlock_ratio = float(sim.get("gridlock_outflow_ratio", 0.1))
        self.relax = float(sim.get("multilane_relaxation", 1.0))
        self.min_speed_ratio = float(sim.get("min_running_speed_ratio", 0.25))
        self.density_exponent = float(sim.get("density_speed_exponent", 1.0))
        self.theta = float(rcfg["theta_per_min"])
        self.habitual = float(rcfg["habitual_share"])

        self.N = net.n_edges
        self.S = len(paths.seg_edge)
        self.P = len(paths.path_od)
        self.seg_edge = paths.seg_edge
        self.has_next = paths.seg_next >= 0
        self.next_seg = paths.seg_next[self.has_next]
        self.next_edge = paths.seg_edge[self.next_seg]
        self.from_edge_next = paths.seg_edge[self.has_next]
        self.last_edge = paths.seg_edge[~self.has_next]
        self.first_seg = paths.path_first_seg
        self.first_edge = paths.seg_edge[self.first_seg]

        self.R = np.zeros(self.S)
        self.Q = np.zeros(self.S)
        self.W = np.zeros(self.P)
        self.blocked = np.zeros(self.N, dtype=np.int32)
        self.counters = Counters()
        self.last_tt = net.tff_s.copy()
        # Diagnostics only (Phase 1.5): never feed back into the dynamics.
        self.released_by_edge = np.zeros(self.N)
        self.blocked_transfer_by_edge = np.zeros(self.N)

    # ------------------------------------------------------------------
    def edge_sum(self, seg_values: np.ndarray) -> np.ndarray:
        return np.bincount(self.seg_edge, weights=seg_values, minlength=self.N)

    def occupancy(self) -> np.ndarray:
        return self.edge_sum(self.R + self.Q)

    # ------------------------------------------------------------------
    def split_demand(self, od_trips: np.ndarray, edge_tt: np.ndarray, closed: np.ndarray) -> np.ndarray:
        """Logit + habitual route split using (lagged) edge travel times.

        Waiting vehicles assigned to paths that now contain a closed edge are
        re-split over the open paths of their OD pair.
        """
        p = self.paths
        n_od = p.n_od
        cost_min = np.bincount(p.seg_path, weights=edge_tt[p.seg_edge], minlength=self.P) / 60.0
        path_closed = np.bincount(p.seg_path, weights=closed[p.seg_edge].astype(float), minlength=self.P) > 0
        open_ = ~path_closed
        best = np.full(n_od, np.inf)
        np.minimum.at(best, p.path_od[open_], cost_min[open_])
        util = np.where(open_, np.exp(-self.theta * np.clip(cost_min - best[p.path_od], 0, 60)), 0.0)
        denom = np.bincount(p.path_od, weights=util, minlength=n_od)
        logit = np.divide(util, denom[p.path_od], out=np.zeros(self.P), where=denom[p.path_od] > 0)
        rank0_open = np.zeros(n_od, bool)
        r0 = p.path_rank == 0
        rank0_open[p.path_od[r0]] = open_[r0]
        h = np.where(rank0_open[p.path_od], self.habitual, 0.0)
        share = (1 - h) * logit + h * r0
        servable = denom > 0

        # Re-split vehicles waiting on now-closed paths.
        stranded = np.bincount(p.path_od, weights=np.where(path_closed, self.W, 0.0), minlength=n_od)
        self.W[path_closed] = 0.0
        demand = od_trips + stranded
        self.counters.unserved += float(demand[~servable].sum())
        self.counters.generated += float(od_trips.sum())
        demand = np.where(servable, demand, 0.0)
        return demand[p.path_od] * share

    # ------------------------------------------------------------------
    def run_interval(self, path_trips: np.ndarray, cap_mult: np.ndarray, speed_mult: np.ndarray,
                     closed: np.ndarray) -> IntervalStats:
        """Advance one reporting interval. ``closed`` blocks entry; exit stays possible."""
        net = self.net
        dt, n_sub = self.dt, self.n_sub
        tff_eff = net.tff_s / np.maximum(speed_mult, 1e-3)
        alpha = np.minimum(1.0, dt / np.maximum(tff_eff, 1e-3))[self.seg_edge]
        send_cap = net.capacity_vph * cap_mult * dt / 3600.0
        storage = net.storage_veh
        arrivals = path_trips / n_sub
        divert_mask = closed[self.next_edge]
        keep_mask = ~divert_mask

        inflow = np.zeros(self.N)
        outflow = np.zeros(self.N)
        sum_q = np.zeros(self.N)
        sum_occ = np.zeros(self.N)
        start_occ = self.occupancy()
        c = self.counters

        sum_speed_factor = np.zeros(self.N)
        for _ in range(n_sub):
            # 1. running -> queue. Running speed falls linearly with edge density
            # (Greenshields-type), floored at ``min_speed_ratio`` of free-flow.
            occ_now = self.edge_sum(self.R + self.Q)
            rho = np.minimum(1.0, occ_now / storage)
            sfac = 1.0 - (1.0 - self.min_speed_ratio) * rho ** self.density_exponent
            sum_speed_factor += sfac
            mv = self.R * np.minimum(1.0, alpha * sfac[self.seg_edge])
            self.R -= mv
            self.Q += mv
            Qe = self.edge_sum(self.Q)
            Re = self.edge_sum(self.R)
            # 2. discharge demand
            send_e = np.minimum(Qe, send_cap)
            frac = np.divide(send_e, Qe, out=np.zeros(self.N), where=Qe > 1e-12)
            out = self.Q * frac[self.seg_edge]
            # 3. receiving space (freed space of this substep included)
            space = np.maximum(0.0, storage - (Re + Qe) + send_e)
            space[closed] = 0.0
            out_n = out[self.has_next]
            req = np.bincount(self.next_edge[keep_mask], weights=out_n[keep_mask], minlength=self.N)
            g = np.divide(space, req, out=np.ones(self.N), where=req > space)
            self.blocked_transfer_by_edge += np.maximum(0.0, req - space)
            moved = out_n * np.where(keep_mask, g[self.next_edge], 1.0)
            accepted = np.bincount(self.next_edge[keep_mask], weights=moved[keep_mask], minlength=self.N)
            remaining = np.maximum(0.0, space - accepted)
            out_last = out[~self.has_next]
            # 3b. multi-lane relaxation (partial FIFO): discharge capacity left
            # unused because some vehicles' next edge is full is re-offered to
            # vehicles whose next edge still has space.
            used = (np.bincount(self.from_edge_next, weights=moved, minlength=self.N)
                    + np.bincount(self.last_edge, weights=out_last, minlength=self.N))
            unused = np.maximum(0.0, send_e - used) * self.relax
            if unused.sum() > 1e-9:
                left = qn_left = self.Q[self.has_next] - moved
                eligible = keep_mask & (remaining[self.next_edge] > 1e-9) & (left > 1e-12)
                pool = np.bincount(self.from_edge_next[eligible], weights=left[eligible], minlength=self.N)
                f2 = np.divide(unused, pool, out=np.zeros(self.N), where=pool > 1e-12)
                extra = np.where(eligible, qn_left * np.minimum(1.0, f2[self.from_edge_next]), 0.0)
                req2 = np.bincount(self.next_edge[eligible], weights=extra[eligible], minlength=self.N)
                g2 = np.divide(remaining, req2, out=np.ones(self.N), where=req2 > remaining)
                extra = extra * g2[self.next_edge]
                moved = moved + extra
                acc2 = np.bincount(self.next_edge[keep_mask], weights=extra[keep_mask], minlength=self.N)
                accepted += acc2
                remaining = np.maximum(0.0, remaining - acc2)
            diverted = float(moved[divert_mask].sum())
            # 4. apply transfers
            qn = self.Q[self.has_next]
            self.Q[self.has_next] = qn - moved
            self.Q[~self.has_next] -= out_last
            np.add.at(self.R, self.next_seg[keep_mask], moved[keep_mask])
            edge_out = (np.bincount(self.from_edge_next, weights=moved, minlength=self.N)
                        + np.bincount(self.last_edge, weights=out_last, minlength=self.N))
            # 5. origin entries
            self.W += arrivals
            req_o = np.bincount(self.first_edge, weights=self.W, minlength=self.N)
            g_o = np.divide(remaining, req_o, out=np.ones(self.N), where=req_o > remaining)
            g_o[closed] = 0.0
            entry = self.W * g_o[self.first_edge]
            self.W -= entry
            np.add.at(self.R, self.first_seg, entry)
            entry_e = np.bincount(self.first_edge, weights=entry, minlength=self.N)
            # 6. gridlock release: queues on full edges discharging at < 10 % of
            # capacity for longer than the threshold leave the subnetwork
            full = (Re + Qe) >= 0.9 * storage
            starved = edge_out < self.gridlock_ratio * send_cap
            self.blocked = np.where((Qe > 0.5) & full & starved, self.blocked + 1, 0)
            release = self.blocked >= self.gridlock_steps
            released_e = np.zeros(self.N)
            if release.any():
                rel_seg = release[self.seg_edge]
                amount = np.where(rel_seg, self.Q * frac[self.seg_edge], 0.0)
                self.Q -= amount
                released_e = self.edge_sum(amount)
                self.released_by_edge += released_e
                c.diverted_gridlock += float(amount.sum())
                self.blocked[release] = 0
            np.maximum(self.Q, 0.0, out=self.Q)

            c.completed += float(out_last.sum())
            c.diverted_closure += diverted
            c.entered += float(entry.sum())
            inflow += accepted + entry_e
            outflow += edge_out + released_e
            qe_end = self.edge_sum(self.Q)
            sum_q += qe_end
            sum_occ += qe_end + self.edge_sum(self.R)

        mean_q = sum_q / n_sub
        out_rate = outflow / self.interval_s
        delay = mean_q / np.maximum(out_rate, self.eps_rate)
        running_time = np.minimum(tff_eff / (sum_speed_factor / n_sub), tff_eff / self.min_speed_ratio)
        tt = np.minimum(running_time + delay, self.max_tt)
        self.last_tt = tt
        end_q = self.edge_sum(self.Q)
        end_r = self.edge_sum(self.R)
        return IntervalStats(
            inflow=inflow, outflow=outflow, mean_queue=mean_q, mean_occupancy=sum_occ / n_sub,
            end_queue=end_q, end_running=end_r, start_occupancy=start_occ, travel_time_s=tt,
            counters={
                "generated": c.generated, "entered": c.entered, "completed": c.completed,
                "diverted_closure": c.diverted_closure, "diverted_gridlock": c.diverted_gridlock,
                "unserved": c.unserved, "waiting_at_origin": float(self.W.sum()),
                "in_network": float(end_q.sum() + end_r.sum()),
            },
        )
