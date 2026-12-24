"""Queue model V2: exact-delay spatial queue with junction connectors and signal control.

Corrections relative to V1 (see docs/audits/gridlock_root_cause.md):

1. **One-edge-per-substep artefact removed for junction-internal edges.**
   OSM splits intersections into many very short edges (148 of 517 are < 20 m,
   337 have a free-flow time < 10 s). In V1 every edge cost at least one
   substep, so results depended strongly on the substep length (network
   space-mean speed 2.7 km/h at 60 s, 15.3 km/h at 5 s). V2 treats edges shorter
   than ``connector_max_length_m`` as zero-storage *junction connectors*:
   vehicles pass through them in the same substep. Their time is part of the
   junction delay of the approach edge.
2. **Deterministic running time.** V1 moved running vehicles to the exit queue
   with a first-order lag, so part of a cohort could leave an edge before its
   free-flow time. V2 keeps each entering cohort in a ring buffer until its
   running time (free-flow time / density factor + signal uniform delay) has
   elapsed (fractional delays split between two slots to keep the mean exact).
3. **Reported travel time = experienced travel time.** V1 reported
   ``running + queue/outflow`` while vehicles actually spent much longer on the
   edges. V2 reports the Little's-law travel time (vehicle-seconds on the edge /
   vehicles leaving), shrunk towards the free-flow value with one pseudo-vehicle
   for nearly empty edges.
4. **Physical storage.** No storage multiplier and no 60-s capacity floor; the
   floor is only what one edge needs to accept two substeps of discharge.
5. **Junction control.** Approach edges into junction clusters with an OSM
   ``traffic_signals`` tag (observed) or >= 3 major approaches (inferred,
   possibly police controlled) follow an explicit fixed-time cycle: each
   approach discharges at saturation flow during its own green window and not
   at all during red (counter-clockwise single-phase operation reported by
   DHUTS). Uniform and overflow delay, queues and spillback therefore emerge
   from the queue dynamics; no separate delay term is added (no double counting).
6. **Fair merge with origin entries.** Origin demand competes proportionally
   with upstream transfers for receiving space (V1 served it last).
7. **No vehicle deletion.** V1 removed vehicles from queues blocked for 10 min
   ("gridlock release", counted). V2 instead applies a stuck-vehicle rule as
   used in queue-based simulators (MATSim ``stuckTime``): an edge blocked for
   ``stuck_forcing_minutes`` pushes ``stuck_forcing_share`` of its discharge
   into the full downstream edge. Deadlocks resolve, vehicles are conserved,
   and the forced flow is reported per edge.

Conservation: generated = completed + diverted_closure + diverted_gridlock +
unserved + waiting_at_origin + in_network holds every substep.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import scipy.sparse as sp

from scripts.common import PROCESSED
from scripts.generation.network_model import PathSet, SimNetwork
from scripts.generation.queue_model import Counters, QueueModel

MAJOR_DEFAULT = ["motorway", "trunk", "primary", "secondary", "tertiary"]


@dataclass
class IntervalStatsV2:
    inflow: np.ndarray
    outflow: np.ndarray
    mean_queue: np.ndarray
    mean_occupancy: np.ndarray
    end_queue: np.ndarray
    end_running: np.ndarray
    start_occupancy: np.ndarray
    travel_time_s: np.ndarray
    running_time_s: np.ndarray
    signal_delay_s: np.ndarray
    queue_delay_s: np.ndarray
    standstill: np.ndarray
    capacity_vph: np.ndarray
    counters: dict = field(default_factory=dict)


def _find(parent: dict, a):
    while parent[a] != a:
        parent[a] = parent[parent[a]]
        a = parent[a]
    return a


# Per-edge timing inputs captured by junction_attributes (cluster, phases, phase index, offset as a fraction of the
# cycle) and per-cluster split weights. They let the engine rebuild the same plan for another cycle length
# (time-of-day plans, V2.1) without changing the V2 attribute table.
TIMING_INPUTS: list[tuple[int, int, int, float]] = []
SPLIT_WEIGHTS: dict[int, np.ndarray] = {}


def signal_timing(cfg: dict, cycle_s: float, split: str) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Green ratio, green seconds and green start for every edge for a cycle of ``cycle_s`` seconds.

    Same rules as :func:`junction_attributes` (equal split or saturation-proportional split with a minimum green, single
    approach per phase, lost time per phase, fixed offset fraction). Uses the inputs of the last junction_attributes call.
    """
    jc = cfg["junctions"]
    C, L, min_green = float(cycle_s), float(jc["lost_time_per_phase_s"]), float(jc.get("min_green_s", 10))
    gs, st, gr = [], [], []
    for cl, phases, ph, off in TIMING_INPUTS:
        if not phases:
            gs.append(0.0), st.append(0.0), gr.append(1.0)
            continue
        w = SPLIT_WEIGHTS.get(cl)
        if split == "saturation_proportional" and w is not None and len(w) == phases:
            eff = max(C - phases * L, phases * min_green)
            g = np.maximum(min_green, eff * w / w.sum())
            g = g * eff / g.sum()
            starts = np.concatenate([[0.0], np.cumsum(g + L)[:-1]])
            g_s, st_s = float(g[ph]) * float(jc["green_scale"]), float(starts[ph])
        else:
            g_s, st_s = jc["green_scale"] * (C - phases * L) / phases, ph * C / phases
        gc = float(np.clip(g_s / C, 0.05, 0.9))
        gr.append(gc), gs.append(gc * C), st.append((off * C + st_s) % C)
    return np.array(gr), np.array(gs), np.array(st)


def junction_attributes(net: SimNetwork, cfg: dict) -> pd.DataFrame:
    """Per simulation edge: connector flag, junction cluster, control type, green ratio, capacity."""
    jc, cc = cfg["junctions"], cfg["capacity_v2"]
    conn = net.length_m < float(jc["connector_max_length_m"])
    parent = {int(n): int(n) for n in np.concatenate([net.source, net.target])}
    for u, v, c in zip(net.source, net.target, conn):
        if c:
            ru, rv = _find(parent, int(u)), _find(parent, int(v))
            if ru != rv:
                parent[ru] = rv
    cluster = {n: _find(parent, n) for n in parent}
    members: dict[int, set[int]] = {}
    for n, c in cluster.items():
        members.setdefault(c, set()).add(n)

    nodes = pd.read_parquet(PROCESSED / "road_nodes.parquet", columns=["node_id", "highway_tag"])
    signal_nodes = set(nodes.loc[nodes["highway_tag"].astype("string").eq("traffic_signals").fillna(False), "node_id"].astype(int))
    full = pd.read_parquet(PROCESSED / "road_edges.parquet", columns=["source_node", "target_node", "highway_class", "length_m", "routable", "lanes"])
    major = set(jc.get("major_approach_classes", MAJOR_DEFAULT))
    full = full[full["routable"] & full["highway_class"].astype(str).str.replace("_link", "", regex=False).isin(major)
                & (full["length_m"] >= float(jc["connector_max_length_m"]))]
    node_cluster = pd.Series(cluster)
    tgt_c = full["target_node"].map(node_cluster)
    src_c = full["source_node"].map(node_cluster)
    appr = full[tgt_c.notna() & (tgt_c != src_c)]
    n_app = appr.groupby(appr["target_node"].map(node_cluster)).size()
    # A junction is a cluster where >= 3 distinct major road directions meet (in or out);
    # degree-2 nodes (pass-through geometry vertices, simple one-way splits) are midblock.
    leave = full[src_c.notna() & (tgt_c != src_c)]
    n_leg = (appr.groupby(appr["target_node"].map(node_cluster)).size()
             .add(leave.groupby(leave["source_node"].map(node_cluster)).size(), fill_value=0))

    C = float(jc["cycle_s"])
    L = float(jc["lost_time_per_phase_s"])
    # Phase order: approaches of a junction sorted by bearing (counter-clockwise single-phase operation).
    coords = pd.read_parquet(PROCESSED / "road_nodes.parquet", columns=["node_id", "lat", "lon"]).set_index("node_id")
    appr = appr.assign(cluster=appr["target_node"].map(node_cluster))
    sy, sx = coords.loc[appr["source_node"], "lat"].to_numpy(), coords.loc[appr["source_node"], "lon"].to_numpy()
    ty, tx = coords.loc[appr["target_node"], "lat"].to_numpy(), coords.loc[appr["target_node"], "lon"].to_numpy()
    appr = appr.assign(bearing=np.degrees(np.arctan2(sy - ty, (sx - tx) * np.cos(np.radians(ty)))) % 360)
    appr = appr.sort_values(["cluster", "bearing"])
    appr["rank"] = appr.groupby("cluster").cumcount()
    sflow = cc["saturation_flow_vphpl"]
    appr["sat_w"] = [sflow.get(str(h).replace("_link", ""), sflow["default"]) * max(1, int(l))
                     for h, l in zip(appr["highway_class"], appr["lanes"])]
    rank_of = {(int(a), int(b)): int(r) for a, b, r in zip(appr["source_node"], appr["target_node"], appr["rank"])}
    rng = np.random.default_rng(int(jc.get("offset_seed", 7)))
    offsets = {cl: float(rng.uniform(0, C)) for cl in sorted(members)}
    # Green split: effective green (C - phases x lost time) shared in proportion to the
    # largest approach saturation flow of each phase (Webster-type allocation using
    # capacity as a static proxy for the critical flow ratio), with a minimum green.
    min_green = float(jc.get("min_green_s", 10))
    phase_plan: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for cl, grp in appr.groupby("cluster"):
        ph_n = min(max(len(grp), 2), int(jc["max_phases"]))
        w = np.zeros(ph_n)
        for r_, sw in zip(grp["rank"], grp["sat_w"]):
            w[r_ % ph_n] = max(w[r_ % ph_n], sw)
        w = np.where(w > 0, w, w[w > 0].min() if (w > 0).any() else 1.0)
        eff = max(C - ph_n * L, ph_n * min_green)
        gr = np.maximum(min_green, eff * w / w.sum())
        gr = gr * eff / gr.sum()
        starts = np.concatenate([[0.0], np.cumsum(gr + L)[:-1]])
        phase_plan[cl] = (gr * float(jc["green_scale"]), starts)
    rows = []
    TIMING_INPUTS.clear()
    SPLIT_WEIGHTS.clear()
    for cl, grp in appr.groupby("cluster"):
        ph_n = min(max(len(grp), 2), int(jc["max_phases"]))
        w = np.zeros(ph_n)
        for r_, sw in zip(grp["rank"], grp["sat_w"]):
            w[r_ % ph_n] = max(w[r_ % ph_n], sw)
        SPLIT_WEIGHTS[cl] = np.where(w > 0, w, w[w > 0].min() if (w > 0).any() else 1.0)
    for e in range(net.n_edges):
        u, v = int(net.source[e]), int(net.target[e])
        cu, cv = cluster[u], cluster[v]
        n_a = int(n_app.get(cv, 0))
        is_junction = int(n_leg.get(cv, 0)) >= 3 or n_a >= 2
        approach = (not conn[e]) and cu != cv and is_junction
        has_sig = bool(members[cv] & signal_nodes)
        sig_on = bool(jc.get("signal_control", True))  # False only in ablation experiments
        if approach and has_sig and sig_on:
            ctrl, src = "signalized", "osm_traffic_signals_tag"
        elif approach and sig_on and n_a >= int(jc["controlled_min_major_approaches"]):
            ctrl, src = "potentially_signalized", "inferred_from_topology"
        elif approach:
            ctrl, src = "unsignalized", "inferred_from_topology"
        else:
            ctrl, src = ("junction_connector" if conn[e] else "midblock"), "geometry"
        phases = min(max(n_a, 2), int(jc["max_phases"])) if ctrl in ("signalized", "potentially_signalized") else 0
        ph = rank_of.get((u, v), 0) % phases if phases else 0
        if phases and jc.get("green_split", "equal") == "saturation_proportional" and cv in phase_plan and len(phase_plan[cv][0]) == phases:
            g_s, st_s = float(phase_plan[cv][0][ph]), float(phase_plan[cv][1][ph])
        elif phases:
            g_s, st_s = jc["green_scale"] * (C - phases * L) / phases, ph * C / phases
        gc = float(np.clip(g_s / C, 0.05, 0.9)) if phases else 1.0
        TIMING_INPUTS.append((cv, phases, ph, offsets[cv] / C if phases else 0.0))
        rows.append({"cluster_id": cv, "is_junction_connector": bool(conn[e]), "control_type": ctrl, "control_source": src,
                     "n_major_approaches": n_a, "phases": phases, "phase_index": ph, "green_ratio": gc,
                     "cycle_s": C if phases else 0.0, "green_s": gc * C if phases else 0.0,
                     "green_start_s": ((offsets[cv] + st_s) % C) if phases else 0.0})
    att = pd.DataFrame(rows)
    hc = net.edges["highway_class"].astype(str).to_numpy()
    base = np.array([cc["saturation_flow_vphpl"].get(h.replace("_link", ""), cc["saturation_flow_vphpl"]["default"]) for h in hc], float)
    base = base * np.where(np.char.endswith(hc.astype(str), "_link"), cfg["road_attributes"]["link_capacity_factor"], 1.0)
    sat = base * net.lanes
    controlled = att["phases"].to_numpy() > 0
    cap = np.where(controlled, sat * att["green_ratio"].to_numpy(),
                   np.where(att["control_type"].eq("unsignalized").to_numpy(), sat * cc["unsignalized_approach_factor"], sat * cc["midblock_factor"]))
    att["saturation_flow_vph"] = sat
    att["discharge_rate_vph"] = np.where(controlled, sat, cap)   # rate while discharging (green for signals)
    att["capacity_v2_vph"] = cap                                 # average capacity (green ratio applied)
    att["capacity_v1_vph"] = net.capacity_vph
    att["capacity_uncertainty_low_vph"] = cap * (1 - cc["uncertainty_fraction"])
    att["capacity_uncertainty_high_vph"] = cap * (1 + cc["uncertainty_fraction"])
    att["capacity_method"] = np.where(controlled, "saturation_flow x lanes x green_ratio",
                                      np.where(att["control_type"].eq("unsignalized"), "saturation_flow x lanes x unsignalized_factor",
                                               "saturation_flow x lanes x midblock_factor"))
    att.insert(0, "road_id", net.road_id)
    att.insert(1, "sim_edge_index", np.arange(net.n_edges))
    return att


class QueueModelV2(QueueModel):
    """Drop-in replacement of :class:`QueueModel` (same split_demand / run_interval interface)."""

    def __init__(self, net: SimNetwork, paths: PathSet, cfg: dict) -> None:
        sim, rcfg, jc = cfg["simulation"], cfg["routing"], cfg["junctions"]
        self.net, self.paths = net, paths
        self.dt = float(sim["substep_seconds"])
        self.interval_s = float(sim["interval_minutes"] * 60)
        self.n_sub = int(round(self.interval_s / self.dt))
        self.max_tt = float(sim["max_edge_travel_time_s"])
        rel = sim.get("gridlock_release_minutes")
        self.gridlock_steps = int(rel * 60 / self.dt) if rel else 10**9   # disabled in V2 (no vehicle deletion)
        self.stuck_steps = max(1, int(float(sim["stuck_forcing_minutes"]) * 60 / self.dt))
        self.forcing_share = float(sim["stuck_forcing_share"])
        self.gridlock_ratio = float(sim.get("gridlock_outflow_ratio", 0.1))
        self.relax = float(sim.get("multilane_relaxation", 1.0))
        self.min_speed_ratio = float(sim.get("min_running_speed_ratio", 0.5))
        self.density_exponent = float(sim.get("density_speed_exponent", 2.0))
        self.theta = float(rcfg["theta_per_min"])
        self.habitual = float(rcfg["habitual_share"])
        self.N = N = net.n_edges
        self.P = P = len(paths.path_od)

        self.attributes = junction_attributes(net, cfg)
        att = self.attributes
        self.is_conn = att["is_junction_connector"].to_numpy()
        self.is_ctrl = att["phases"].to_numpy() > 0
        self.green = att["green_ratio"].to_numpy(float)
        self.cycle = float(jc["cycle_s"])
        self.green_s = att["green_s"].to_numpy(float)
        self.green_start = att["green_start_s"].to_numpy(float)
        self.base_cap = att["capacity_v2_vph"].to_numpy(float)
        self.rate = att["discharge_rate_vph"].to_numpy(float)
        # optional time-of-day signal plans (V2.1). Each plan: {from_hour, to_hour, cycle_s[, split]}; hours not covered
        # by a plan use the base plan. A plan change takes effect at the first interval of its hour.
        self.plans = None
        self.recorder: list | None = None  # diagnostics only: per-substep (accepted inflow, outflow) by edge
        tod = jc.get("time_of_day_plans")
        if tod:
            sat = att["saturation_flow_vph"].to_numpy(float)
            base = (self.cycle, self.green.copy(), self.green_s.copy(), self.green_start.copy(), self.base_cap.copy())
            self.plans = [base] * 24
            for pl in tod:
                gr, gs, st = signal_timing(cfg, float(pl["cycle_s"]), pl.get("split", jc.get("green_split", "equal")))
                cap = np.where(self.is_ctrl, sat * gr, self.base_cap)
                for h in range(int(pl["from_hour"]), int(pl["to_hour"])):
                    self.plans[h % 24] = (float(pl["cycle_s"]), np.where(self.is_ctrl, gr, self.green), np.where(self.is_ctrl, gs, self.green_s),
                                          np.where(self.is_ctrl, st, self.green_start), cap)
        self.t_sim = 0.0
        phys = net.length_m * net.lanes / float(cfg["road_attributes"]["jam_spacing_m"]) * float(sim.get("storage_multiplier", 1.0))
        floor = self.rate * self.dt / 3600.0 * float(sim.get("storage_floor_substeps", 2))
        self.storage_eff = np.where(self.is_conn, 0.0, np.maximum(np.maximum(phys, floor), 1.0))

        # ---- reduced paths (connectors removed) + connector attribution matrices
        seg_path, seg_edge, first, lead_r, lead_c, btw_r, btw_c, trl_r, trl_c = [], [], [], [], [], [], [], [], []
        seg_next: list[int] = []
        for p, eidx in enumerate(paths.path_edges):
            red_pos = [k for k, e in enumerate(eidx) if not self.is_conn[e]]
            if not red_pos:
                first.append(-1)
                lead_r += [p] * len(eidx)
                lead_c += list(map(int, eidx))
                continue
            start = len(seg_edge)
            first.append(start)
            for k in range(red_pos[0]):
                lead_r.append(p)
                lead_c.append(int(eidx[k]))
            for j, k in enumerate(red_pos):
                s = start + j
                seg_path.append(p)
                seg_edge.append(int(eidx[k]))
                nxt = red_pos[j + 1] if j + 1 < len(red_pos) else None
                seg_next.append(s + 1 if nxt is not None else -1)
                for kk in range(k + 1, nxt if nxt is not None else len(eidx)):
                    (btw_r if nxt is not None else trl_r).append(s)
                    (btw_c if nxt is not None else trl_c).append(int(eidx[kk]))
        S = len(seg_edge)
        self.S = S
        self.seg_edge = np.array(seg_edge, dtype=np.int64)
        self.seg_path = np.array(seg_path, dtype=np.int64)
        sn = np.array(seg_next, dtype=np.int64)
        self.has_next = sn >= 0
        self.next_seg = sn[self.has_next]
        self.next_edge = self.seg_edge[self.next_seg]
        self.from_edge_next = self.seg_edge[self.has_next]
        self.last_edge = self.seg_edge[~self.has_next]
        self.first_seg = np.array(first, dtype=np.int64)
        self.valid_path = self.first_seg >= 0
        self.first_edge = self.seg_edge[self.first_seg[self.valid_path]]
        ones = lambda r: np.ones(len(r))  # noqa: E731
        self.M_lead = sp.csr_matrix((ones(lead_r), (lead_r, lead_c)), shape=(P, N))
        self.M_btw = sp.csr_matrix((ones(btw_r), (btw_r, btw_c)), shape=(S, N))
        self.M_trl = sp.csr_matrix((ones(trl_r), (trl_r, trl_c)), shape=(S, N))

        max_run = net.tff_s.max() / (self.min_speed_ratio * 0.85)
        self.L = int(np.ceil(max_run / self.dt)) + 3
        self.B = np.zeros((S, self.L))
        self.ptr = 0
        self.R = np.zeros(S)
        self.Q = np.zeros(S)
        self.W = np.zeros(P)
        self.blocked = np.zeros(N, dtype=np.int32)
        self.counters = Counters()
        self.last_tt = net.tff_s.copy()
        self.last_inflow_vph = np.zeros(N)
        self.released_by_edge = np.zeros(N)
        self.blocked_transfer_by_edge = np.zeros(N)
        self.stuck = np.zeros(N, dtype=np.int64)
        self.forced_by_edge = np.zeros(N)

    # ------------------------------------------------------------------
    def edge_sum(self, seg_values: np.ndarray) -> np.ndarray:
        return np.bincount(self.seg_edge, weights=seg_values, minlength=self.N)

    def occupancy(self) -> np.ndarray:
        return self.edge_sum(self.R + self.Q)

    def _place(self, segs: np.ndarray, amount: np.ndarray, delay_s_edge: np.ndarray) -> None:
        """Add ``amount`` to running vehicles of ``segs`` maturing after the edge delay."""
        m = amount > 0
        if not m.any():
            return
        segs, amount = segs[m], amount[m]
        n_real = np.clip(delay_s_edge[self.seg_edge[segs]] / self.dt, 1.0, self.L - 2)
        n0 = np.floor(n_real).astype(np.int64)
        f = n_real - n0
        flat = self.B.reshape(-1)
        np.add.at(flat, segs * self.L + (self.ptr + n0) % self.L, amount * (1 - f))
        np.add.at(flat, segs * self.L + (self.ptr + n0 + 1) % self.L, amount * f)
        np.add.at(self.R, segs, amount)

    # ------------------------------------------------------------------
    def run_interval(self, path_trips: np.ndarray, cap_mult: np.ndarray, speed_mult: np.ndarray,
                     closed: np.ndarray) -> IntervalStatsV2:
        net, dt, n_sub, N = self.net, self.dt, self.n_sub, self.N
        if self.plans is not None:
            self.cycle, self.green, self.green_s, self.green_start, self.base_cap = self.plans[int(self.t_sim % 86400 // 3600)]
        cap_eff = np.where(closed, 0.0, self.base_cap * cap_mult)
        rate_cap = np.where(closed, 0.0, self.rate * cap_mult) * dt / 3600.0
        # analytic HCM/Webster uniform delay (reporting only; the dynamics use the explicit cycle)
        x = np.minimum(1.0, self.last_inflow_vph / np.maximum(cap_eff, 1e-6))
        gsafe = np.where(self.is_ctrl, self.green, 0.0)
        d1 = np.where(self.is_ctrl, 0.5 * self.cycle * (1 - gsafe) ** 2 / (1 - x * gsafe), 0.0)
        C = self.cycle
        t_run_ff = net.tff_s / np.maximum(speed_mult, 1e-3)
        storage = self.storage_eff
        arrivals = path_trips / n_sub
        conn_closed_btw = (self.M_btw @ closed.astype(float)) > 0
        next_closed = closed[self.next_edge] | conn_closed_btw[self.has_next]
        keep = ~next_closed
        trail_closed = ((self.M_trl @ closed.astype(float)) > 0)[~self.has_next]
        lead_closed = (self.M_lead @ closed.astype(float)) > 0
        c = self.counters

        acc = {k: np.zeros(N) for k in ["inflow", "outflow", "sum_q", "sum_occ", "sum_tr"]}
        moved_sum = np.zeros(int(self.has_next.sum()))
        out_last_sum = np.zeros(int((~self.has_next).sum()))
        entry_sum = np.zeros(self.P)
        start_occ = self.occupancy()
        valid = self.valid_path
        nored = ~valid
        standstill_any = np.zeros(N, bool)

        for _ in range(n_sub):
            # a) cohorts whose running time has elapsed join the exit queue
            mat = self.B[:, self.ptr].copy()
            self.B[:, self.ptr] = 0.0
            self.R -= mat
            np.maximum(self.R, 0.0, out=self.R)
            self.Q += mat
            Qe, Re = self.edge_sum(self.Q), self.edge_sum(self.R)
            occ_now = Qe + Re
            rho = np.minimum(1.0, occ_now / np.maximum(storage, 1e-9))
            sfac = 1.0 - (1.0 - self.min_speed_ratio) * rho ** self.density_exponent
            delay_edge = t_run_ff / sfac
            # b) discharge (signal approaches only during their green window)
            a0 = (self.t_sim - self.green_start) % C
            gfrac = (np.maximum(0.0, np.minimum(a0 + dt, self.green_s) - a0)
                     + np.maximum(0.0, np.minimum(a0 + dt, C + self.green_s) - np.maximum(a0, C))) / dt
            send_cap = rate_cap * np.where(self.is_ctrl, gfrac, 1.0)
            send_e = np.minimum(Qe, send_cap)
            frac = np.divide(send_e, Qe, out=np.zeros(N), where=Qe > 1e-12)
            out = self.Q * frac[self.seg_edge]
            space = np.maximum(0.0, storage - occ_now + send_e)
            space[closed | self.is_conn] = 0.0
            out_n = out[self.has_next]
            req_tr = np.bincount(self.next_edge[keep], weights=out_n[keep], minlength=N)
            # origin demand competes proportionally for the same receiving space
            self.W += arrivals
            w_valid = np.where(lead_closed[valid], 0.0, self.W[valid])
            req_o = np.bincount(self.first_edge, weights=w_valid, minlength=N)
            req = req_tr + req_o
            g = np.divide(space, req, out=np.ones(N), where=req > space)
            self.blocked_transfer_by_edge += np.maximum(0.0, req_tr - space)
            moved = out_n * np.where(keep, g[self.next_edge], 1.0)
            entry = w_valid * g[self.first_edge]
            accepted = (np.bincount(self.next_edge[keep], weights=moved[keep], minlength=N)
                        + np.bincount(self.first_edge, weights=entry, minlength=N))
            remaining = np.maximum(0.0, space - accepted)
            out_last = out[~self.has_next]
            # b2) multi-lane relaxation (partial FIFO), as in V1
            used = (np.bincount(self.from_edge_next, weights=moved, minlength=N)
                    + np.bincount(self.last_edge, weights=out_last, minlength=N))
            unused = np.maximum(0.0, send_e - used) * self.relax
            if unused.sum() > 1e-9:
                left = self.Q[self.has_next] - moved
                eligible = keep & (remaining[self.next_edge] > 1e-9) & (left > 1e-12)
                pool = np.bincount(self.from_edge_next[eligible], weights=left[eligible], minlength=N)
                f2 = np.divide(unused, pool, out=np.zeros(N), where=pool > 1e-12)
                extra = np.where(eligible, left * np.minimum(1.0, f2[self.from_edge_next]), 0.0)
                req2 = np.bincount(self.next_edge[eligible], weights=extra[eligible], minlength=N)
                g2 = np.divide(remaining, req2, out=np.ones(N), where=req2 > remaining)
                extra = extra * g2[self.next_edge]
                moved = moved + extra
                acc2 = np.bincount(self.next_edge[keep], weights=extra[keep], minlength=N)
                accepted += acc2
            # b3) stuck-vehicle forcing (MATSim-type stuck time): an edge blocked for longer than
            # ``stuck_forcing_minutes`` pushes a limited flow into its (full) next edges, ignoring
            # storage. No vehicle is deleted; storage may be exceeded temporarily (box blocking).
            force_e = self.stuck >= self.stuck_steps
            if force_e.any():
                left = self.Q[self.has_next] - moved
                elig = keep & force_e[self.from_edge_next] & (left > 1e-12)
                pool = np.bincount(self.from_edge_next[elig], weights=left[elig], minlength=N)
                budget = self.forcing_share * send_cap
                ff = np.divide(budget, pool, out=np.zeros(N), where=pool > 1e-12)
                forced = np.where(elig, left * np.minimum(1.0, ff[self.from_edge_next]), 0.0)
                moved = moved + forced
                self.forced_by_edge += np.bincount(self.from_edge_next, weights=forced, minlength=N)
                accepted += np.bincount(self.next_edge[keep], weights=forced[keep], minlength=N)
            # c) apply transfers, completions and entries
            self.Q[self.has_next] -= moved
            self.Q[~self.has_next] -= out_last
            self._place(self.next_seg[keep], moved[keep], delay_edge)
            self.W[valid] -= entry
            self._place(self.first_seg[valid], entry, delay_edge)
            done_nored = self.W[nored].sum()
            self.W[nored] = 0.0
            diverted = float(moved[~keep].sum() + out_last[trail_closed].sum())
            completed = float(out_last[~trail_closed].sum() + done_nored)
            edge_out = (np.bincount(self.from_edge_next, weights=moved, minlength=N)
                        + np.bincount(self.last_edge, weights=out_last, minlength=N))
            moved_sum += moved
            out_last_sum += out_last
            entry_sum[valid] += entry
            # d) gridlock release (explicit, counted): full edges discharging < ratio x capacity
            full = occ_now >= 0.9 * storage
            starved = edge_out < self.gridlock_ratio * cap_eff * dt / 3600.0
            stand = (Qe > 0.5) & full & starved & ~self.is_conn
            standstill_any |= stand
            self.stuck = np.where(stand, self.stuck + 1, 0)
            self.blocked = np.where(stand, self.blocked + 1, 0)
            release = self.blocked >= self.gridlock_steps
            released_e = np.zeros(N)
            if release.any():
                amount = np.where(release[self.seg_edge], self.Q * frac[self.seg_edge], 0.0)
                self.Q -= amount
                released_e = self.edge_sum(amount)
                self.released_by_edge += released_e
                c.diverted_gridlock += float(amount.sum())
                self.blocked[release] = 0
            np.maximum(self.Q, 0.0, out=self.Q)
            c.completed += completed
            c.diverted_closure += diverted
            c.entered += float(entry.sum() + done_nored)
            if self.recorder is not None:
                self.recorder.append((accepted.copy(), (edge_out + released_e).copy()))
            acc["inflow"] += accepted
            acc["outflow"] += edge_out + released_e
            qe_end = self.edge_sum(self.Q)
            acc["sum_q"] += qe_end
            acc["sum_occ"] += qe_end + self.edge_sum(self.R)
            acc["sum_tr"] += delay_edge
            self.ptr = (self.ptr + 1) % self.L
            self.t_sim += dt

        # connector through-flows (pass-through within the substep)
        btw_flow = np.zeros(self.S)
        btw_flow[self.has_next] = moved_sum
        trl_flow = np.zeros(self.S)
        trl_flow[~self.has_next] = out_last_sum
        conn_flow = self.M_btw.T @ btw_flow + self.M_trl.T @ trl_flow + self.M_lead.T @ entry_sum
        inflow = np.where(self.is_conn, conn_flow, acc["inflow"])
        outflow = np.where(self.is_conn, conn_flow, acc["outflow"])
        mean_q = acc["sum_q"] / n_sub
        mean_occ = acc["sum_occ"] / n_sub
        run_time = acc["sum_tr"] / n_sub
        prior = np.maximum(dt, run_time) + np.where(self.is_ctrl, d1, 0.0)
        tt = (mean_occ * self.interval_s + prior) / (outflow + 1.0)
        tt = np.where(self.is_conn, t_run_ff, np.minimum(np.maximum(tt, t_run_ff), self.max_tt))
        runc = np.where(self.is_conn, t_run_ff, np.minimum(np.maximum(run_time, t_run_ff), tt))
        # decomposition: analytic uniform signal delay (capped) + remaining queue/overflow delay
        sig = np.where(self.is_ctrl, np.minimum(d1, tt - runc), 0.0)
        qd = np.maximum(0.0, tt - runc - sig)
        self.last_tt = tt
        self.last_inflow_vph = inflow * 3600.0 / self.interval_s
        end_q, end_r = self.edge_sum(self.Q), self.edge_sum(self.R)
        return IntervalStatsV2(
            inflow=inflow, outflow=outflow, mean_queue=mean_q, mean_occupancy=mean_occ, end_queue=end_q,
            end_running=end_r, start_occupancy=start_occ, travel_time_s=tt, running_time_s=runc, signal_delay_s=sig,
            queue_delay_s=qd, standstill=standstill_any, capacity_vph=cap_eff,
            counters={
                "generated": c.generated, "entered": c.entered, "completed": c.completed,
                "diverted_closure": c.diverted_closure, "diverted_gridlock": c.diverted_gridlock,
                "unserved": c.unserved, "waiting_at_origin": float(self.W.sum()),
                "in_network": float(end_q.sum() + end_r.sum()),
            },
        )
