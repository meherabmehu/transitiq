"""Synthetic demand zones, time-dependent OD demand, incidents and weather.

All outputs are SYNTHETIC. Zone weights are derived from counts of OSM land-use
and point-of-interest features (a proxy, not observed trip data). Temporal
profiles are assumptions listed in config/data_pipeline.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from pyproj import Transformer
from sklearn.cluster import KMeans

from scripts.common import RAW_OSM, get_logger
from scripts.generation.network_model import SimNetwork

LOG = get_logger("demand")

DAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


# --------------------------------------------------------------------------
# Zones
# --------------------------------------------------------------------------
def build_zones(net: SimNetwork, cfg: dict, seed: int) -> pd.DataFrame:
    """Cluster simulation nodes into internal zones and pick boundary gateway zones."""
    dcfg = cfg["demand"]
    proj = Transformer.from_crs(cfg["network"]["web_crs"], cfg["network"]["projected_crs"], always_xy=True)
    node_ids = np.array(sorted(set(net.source) | set(net.target)), dtype=np.int64)
    lon = np.array([net.node_lon[n] for n in node_ids])
    lat = np.array([net.node_lat[n] for n in node_ids])
    x, y = proj.transform(lon, lat)
    xy = np.column_stack([x, y])

    # Node loading capacity = min(total outgoing, total incoming capacity) in the subnetwork.
    pos = {int(nid): i for i, nid in enumerate(node_ids)}
    out_cap = np.zeros(len(node_ids))
    in_cap = np.zeros(len(node_ids))
    np.add.at(out_cap, [pos[int(u)] for u in net.source], net.capacity_vph)
    np.add.at(in_cap, [pos[int(v)] for v in net.target], net.capacity_vph)
    load_cap = np.minimum(out_cap, in_cap)
    n_load = int(dcfg.get("loading_nodes_per_zone", 3))
    sep = float(dcfg.get("loading_node_separation_m", 150))

    def pick_loading(cands: np.ndarray, taken: set[int]) -> list[int]:
        chosen: list[int] = []
        for idx in cands[np.argsort(-load_cap[cands])]:
            if idx in taken:
                continue
            if all(np.hypot(*(xy[idx] - xy[c])) >= sep for c in chosen):
                chosen.append(int(idx))
            if len(chosen) >= n_load:
                break
        return chosen

    # Gateways: near-boundary nodes in each angular sector (external / through traffic).
    s, n, w, e = cfg["subnetwork"]["bbox"]
    bx0, by0 = proj.transform(w, s)
    bx1, by1 = proj.transform(e, n)
    border_dist = np.minimum.reduce([x - bx0, bx1 - x, y - by0, by1 - y])
    cx, cy = xy.mean(axis=0)
    bearing = (np.degrees(np.arctan2(y - cy, x - cx)) + 360) % 360
    n_gw = dcfg["n_gateway_zones"]
    taken: set[int] = set()
    zone_specs: list[tuple[str, str, list[int]]] = []
    for sector in range(n_gw):
        lo, hi = sector * 360 / n_gw, (sector + 1) * 360 / n_gw
        sector_idx = np.where((bearing >= lo) & (bearing < hi))[0]
        if not len(sector_idx):
            continue
        near = sector_idx[border_dist[sector_idx] <= np.sort(border_dist[sector_idx])[0] + 400]
        chosen = pick_loading(near, taken)
        if chosen:
            taken.update(chosen)
            zone_specs.append((f"G{len([z for z in zone_specs if z[1] == 'gateway']):02d}", "gateway", chosen))

    # Internal zones: k-means clusters of the remaining nodes.
    internal_mask = np.ones(len(node_ids), bool)
    internal_mask[list(taken)] = False
    cand_idx = np.where(internal_mask)[0]
    km = KMeans(n_clusters=dcfg["n_internal_zones"], n_init=10, random_state=seed).fit(xy[cand_idx])
    for zi in range(dcfg["n_internal_zones"]):
        members = cand_idx[km.labels_ == zi]
        chosen = pick_loading(members, taken)
        if chosen:
            taken.update(chosen)
            zone_specs.append((f"Z{zi:02d}", "internal", chosen))

    rows = []
    for zone_id, ztype, idxs in sorted(zone_specs, key=lambda z: (z[1] != "internal", z[0])):
        c = np.mean(xy[idxs], axis=0)
        lon_c, lat_c = Transformer.from_crs(cfg["network"]["projected_crs"], cfg["network"]["web_crs"], always_xy=True).transform(*c)
        rows.append({"zone_id": zone_id, "zone_type": ztype, "node_id": int(node_ids[idxs[0]]),
                     "loading_nodes": ";".join(str(int(node_ids[i])) for i in idxs),
                     "n_loading_nodes": len(idxs), "loading_capacity_vph": float(load_cap[idxs].sum()),
                     "lat": float(lat_c), "lon": float(lon_c), "x": float(c[0]), "y": float(c[1])})
    zones = pd.DataFrame(rows)
    return _attach_poi_weights(zones, cfg, proj)


def _attach_poi_weights(zones: pd.DataFrame, cfg: dict, proj: Transformer) -> pd.DataFrame:
    """Score internal zones by nearest-zone counts of OSM land-use / POI features."""
    poi_path = RAW_OSM / "dhaka_landuse_pois.geojson"
    for col in ["residential_score", "commercial_score", "education_score", "health_score", "hub_score"]:
        zones[col] = 0.0
    internal = zones["zone_type"] == "internal"
    source = "uniform_fallback"
    if poi_path.exists():
        import geopandas as gpd

        pois = gpd.read_file(poi_path)
        px, py = proj.transform(pois.geometry.x.to_numpy(), pois.geometry.y.to_numpy())
        zxy = zones.loc[internal, ["x", "y"]].to_numpy()
        nearest = np.argmin((px[:, None] - zxy[:, 0]) ** 2 + (py[:, None] - zxy[:, 1]) ** 2, axis=1)

        def col(name: str) -> pd.Series:
            return pois[name].astype("string") if name in pois.columns else pd.Series(pd.NA, index=pois.index, dtype="string")

        landuse, amenity, office = col("landuse"), col("amenity"), col("office")
        pt, rail, shop = col("public_transport"), col("railway"), col("shop")
        cats = {
            "residential_score": landuse.eq("residential"),
            "commercial_score": landuse.isin(["commercial", "retail", "industrial"]) | office.notna() | shop.notna(),
            "education_score": amenity.isin(["university", "college", "school"]),
            "health_score": amenity.eq("hospital"),
            "hub_score": amenity.isin(["bus_station", "marketplace"]) | pt.eq("station") | rail.eq("station"),
        }
        zone_index = zones.index[internal].to_numpy()
        for name, mask in cats.items():
            counts = np.bincount(nearest[mask.fillna(False).to_numpy()], minlength=len(zone_index))
            zones.loc[zone_index, name] = counts.astype(float)
        source = "osm_poi_nearest_zone_counts"
    # Production (home-based origins) and attraction (work/education destinations).
    # Square-root dampening keeps POI-dense zones from dominating (POI counts are
    # a proxy for activity, not trip counts).
    zones["production_weight"] = np.where(internal, np.sqrt(1.0 + zones["residential_score"] + 0.3 * zones["hub_score"]), 0.0)
    zones["attraction_weight"] = np.where(
        internal, np.sqrt(1.0 + zones["commercial_score"] + 1.5 * zones["education_score"]
                          + 1.0 * zones["health_score"] + 0.5 * zones["hub_score"]), 0.0)
    for col in ["production_weight", "attraction_weight"]:
        tot = zones.loc[internal, col].sum()
        zones.loc[internal, col] = zones.loc[internal, col] / tot
    zones.loc[~internal, ["production_weight", "attraction_weight"]] = 1.0 / max(1, (~internal).sum())
    zones["weight_source"] = np.where(internal, source, "gateway_uniform")
    return zones


# --------------------------------------------------------------------------
# OD matrices
# --------------------------------------------------------------------------
@dataclass
class ODModel:
    od_pairs: list[tuple[int, int]]   # (origin zone row, destination zone row)
    od_nodes: list[tuple[int, int]]
    m_am: np.ndarray                  # (n_od,) probabilities, sum 1
    m_pm: np.ndarray
    m_off: np.ndarray
    origin_of: np.ndarray             # (n_od,) origin zone row
    dest_of: np.ndarray


def build_od_model(zones: pd.DataFrame, cfg: dict) -> ODModel:
    dcfg = cfg["demand"]
    nz = len(zones)
    internal = (zones["zone_type"] == "internal").to_numpy()
    prod = zones["production_weight"].to_numpy()
    attr = zones["attraction_weight"].to_numpy()
    gw_share, bg_share = dcfg["gateway_share"], dcfg["background_share"]

    pairs = [(o, d) for o in range(nz) for d in range(nz) if o != d]
    o_idx = np.array([p[0] for p in pairs])
    d_idx = np.array([p[1] for p in pairs])
    both_int = internal[o_idx] & internal[d_idx]
    any_gw = ~both_int

    def norm(v: np.ndarray) -> np.ndarray:
        s = v.sum()
        return v / s if s > 0 else v

    total = prod + attr
    # Internal-internal components.
    am_int = norm(np.where(both_int, prod[o_idx] * attr[d_idx], 0.0))
    pm_int = norm(np.where(both_int, attr[o_idx] * prod[d_idx], 0.0))
    sym_int = norm(np.where(both_int, total[o_idx] * total[d_idx], 0.0))
    # Gateway components (external / through traffic). Inbound in AM, outbound in PM.
    gw_w = np.where(any_gw, np.where(internal[o_idx], total[o_idx], 1.0) * np.where(internal[d_idx], total[d_idx], 1.0), 0.0)
    gw_in = norm(np.where(any_gw & ~internal[o_idx], gw_w * np.where(internal[d_idx], 2.0, 1.0), 0.0) + 0.3 * gw_w)
    gw_out = norm(np.where(any_gw & ~internal[d_idx], gw_w * np.where(internal[o_idx], 2.0, 1.0), 0.0) + 0.3 * gw_w)
    gw_sym = norm(gw_w)

    bias = dcfg["directional_peak_bias"]
    m_am = (1 - gw_share) * ((1 - bg_share) * (bias * am_int + (1 - bias) * sym_int) + bg_share * sym_int) + gw_share * gw_in
    m_pm = (1 - gw_share) * ((1 - bg_share) * (bias * pm_int + (1 - bias) * sym_int) + bg_share * sym_int) + gw_share * gw_out
    m_off = (1 - gw_share) * sym_int + gw_share * gw_sym
    # Each OD pair loads through one origin and one destination loading node,
    # rotated over the zone's loading nodes so that a zone's trips are spread
    # across several network entry points without multiplying path counts.
    loading = [[int(v) for v in str(s).split(";")] for s in zones["loading_nodes"]]
    od_nodes = []
    for o, d in pairs:
        lo, ld = loading[o], loading[d]
        on, dn = lo[d % len(lo)], ld[o % len(ld)]
        if on == dn:  # cannot happen across zones, kept as a guard
            dn = ld[(o + 1) % len(ld)]
        od_nodes.append((on, dn))
    return ODModel(pairs, od_nodes, norm(m_am), norm(m_pm), norm(m_off), o_idx, d_idx)


def hourly_mix(hour: int, cfg: dict) -> tuple[float, float]:
    """Weights of the AM-directional and PM-directional matrices for an hour."""
    am0, am1 = cfg["demand"]["morning_peak_hours"]
    pm0, pm1 = cfg["demand"]["evening_peak_hours"]
    a = 1.0 if am0 <= hour < am1 else (0.5 if hour in (am0 - 1, am0 - 2) else 0.0)
    b = 1.0 if pm0 <= hour < pm1 else (0.5 if hour in (pm0 - 1, pm1) else 0.0)
    return a, b


# --------------------------------------------------------------------------
# Day-level stochastic events
# --------------------------------------------------------------------------
def daily_multipliers(days: int, cfg: dict, rng: np.random.Generator) -> np.ndarray:
    dcfg = cfg["demand"]
    z = np.zeros(days)
    eps = rng.normal(0, 1, days)
    rho = dcfg["day_to_day_ar1"]
    for d in range(days):
        z[d] = (rho * z[d - 1] if d else 0.0) + np.sqrt(1 - rho ** 2) * eps[d]
    return np.exp(dcfg["day_to_day_sigma"] * z - 0.5 * dcfg["day_to_day_sigma"] ** 2)


def demand_events(days: int, zones: pd.DataFrame, cfg: dict, rng: np.random.Generator, intervals_per_day: int) -> pd.DataFrame:
    """Special events (extra attraction) and demand surges (extra production)."""
    dcfg = cfg["demand"]
    internal_rows = np.where(zones["zone_type"].to_numpy() == "internal")[0]
    rows = []
    ipm = intervals_per_day // 24
    for d in range(days):
        for kind, prob, mult, dur in [("special_event", dcfg["special_event_prob_per_day"], dcfg["special_event_multiplier"], dcfg["special_event_duration_h"]),
                                      ("demand_surge", dcfg["surge_prob_per_day"], dcfg["surge_multiplier"], dcfg["surge_duration_h"])]:
            if rng.random() < prob:
                hours = rng.uniform(*dur)
                start_h = rng.uniform(10, 21 - hours)
                rows.append({"day": d, "event_type": kind, "zone_row": int(rng.choice(internal_rows)),
                             "start_interval": int(start_h * ipm), "end_interval": int((start_h + hours) * ipm),
                             "multiplier": float(mult)})
    return pd.DataFrame(rows, columns=["day", "event_type", "zone_row", "start_interval", "end_interval", "multiplier"])


def rain_series(days: int, cfg: dict, rng: np.random.Generator, intervals_per_day: int) -> np.ndarray:
    """Network-wide rain intensity (mm/h) per interval. Synthetic weather."""
    wcfg = cfg["weather"]
    rain = np.zeros(days * intervals_per_day, dtype=np.float32)
    ipm = intervals_per_day // 24
    for d in range(days):
        if rng.random() < wcfg["rain_day_prob"]:
            dur_h = rng.uniform(*wcfg["rain_episode_duration_h"])
            start = int(rng.uniform(0, 24 - dur_h) * ipm)
            band = wcfg["heavy_rain"] if rng.random() < wcfg["heavy_share"] else wcfg["light_rain"]
            peak = rng.uniform(*band["intensity_mm_h"])
            n = max(1, int(dur_h * ipm))
            shape = np.sin(np.linspace(0, np.pi, n + 2)[1:-1])  # rises and falls smoothly
            seg = slice(d * intervals_per_day + start, d * intervals_per_day + start + n)
            rain[seg] = np.maximum(rain[seg], (peak * shape).astype(np.float32))
    return rain


def rain_multipliers(rain_mm_h: np.ndarray, cfg: dict) -> tuple[np.ndarray, np.ndarray]:
    """Capacity and speed multipliers as a function of rain intensity."""
    w = cfg["weather"]
    light_lo = w["light_rain"]["intensity_mm_h"][0]
    heavy_lo = w["heavy_rain"]["intensity_mm_h"][0]
    cap = np.where(rain_mm_h >= heavy_lo, w["heavy_rain"]["capacity_multiplier"],
                   np.where(rain_mm_h >= light_lo, w["light_rain"]["capacity_multiplier"], 1.0))
    spd = np.where(rain_mm_h >= heavy_lo, w["heavy_rain"]["speed_multiplier"],
                   np.where(rain_mm_h >= light_lo, w["light_rain"]["speed_multiplier"], 1.0))
    return cap.astype(np.float32), spd.astype(np.float32)


def generate_incidents(days: int, net: SimNetwork, cfg: dict, rng: np.random.Generator,
                       start_ts: pd.Timestamp, interval_minutes: int) -> pd.DataFrame:
    """Poisson incident process on simulation edges (synthetic)."""
    icfg = cfg["incidents"]
    types = list(icfg["types"].keys())
    probs = np.array([icfg["types"][t]["prob"] for t in types], dtype=float)
    probs /= probs.sum()
    eligible = np.where(net.length_m >= 30)[0]
    weights = net.length_m[eligible] * net.capacity_vph[eligible]
    weights = weights / weights.sum()
    rows = []
    ipd = 24 * 60 // interval_minutes
    for d in range(days):
        for _ in range(rng.poisson(icfg["rate_per_day"])):
            t = types[rng.choice(len(types), p=probs)]
            spec = icfg["types"][t]
            dur_min = float(np.clip(rng.lognormal(np.log(spec["median_duration_min"]), icfg["duration_sigma"]), 10, 480))
            start_min = rng.uniform(6 * 60, 23 * 60)
            s_int = d * ipd + int(start_min // interval_minutes)
            e_int = min(days * ipd, s_int + max(1, int(round(dur_min / interval_minutes))))
            edge = int(rng.choice(eligible, p=weights))
            rows.append({
                "incident_type": t, "sim_edge_index": edge, "road_id": str(net.road_id[edge]),
                "start_interval": s_int, "end_interval": e_int,
                "start_time": start_ts + pd.Timedelta(minutes=s_int * interval_minutes),
                "end_time": start_ts + pd.Timedelta(minutes=e_int * interval_minutes),
                "duration_min": (e_int - s_int) * interval_minutes,
                "capacity_multiplier": float(spec["capacity_multiplier"]),
                "road_closed": spec["capacity_multiplier"] == 0.0,
                "known_in_advance": t == "road_works",
            })
    df = pd.DataFrame(rows)
    if len(df):
        df = df.sort_values("start_interval").reset_index(drop=True)
        df.insert(0, "incident_id", [f"INC{i:05d}" for i in range(len(df))])
    return df
