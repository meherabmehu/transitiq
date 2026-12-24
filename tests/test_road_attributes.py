import math

import numpy as np
import pandas as pd

from scripts.preprocessing.build_road_network import estimate_attributes, parse_bool, parse_number, primary_highway


def test_parse_number_handles_lists_units_and_missing():
    assert parse_number("4") == 4.0
    assert parse_number(["2", "3"]) == 3.0
    assert parse_number(["40", "60"], reducer=min) == 40.0
    assert math.isclose(parse_number("30 mph"), 30 * 1.609344)
    assert parse_number(None) is None
    assert parse_number(float("nan")) is None


def test_primary_highway_picks_most_important_class():
    assert primary_highway(["residential", "tertiary"]) == "tertiary"
    assert primary_highway("trunk_link") == "trunk_link"
    assert primary_highway(None) == "road"


def test_parse_bool():
    assert parse_bool("yes") and parse_bool(True) and not parse_bool("no") and not parse_bool(None)


def test_estimate_attributes_units_and_provenance(cfg):
    edges = pd.DataFrame({
        "highway_class": ["primary", "primary", "secondary_link", "residential"],
        "lanes_osm": [4.0, np.nan, np.nan, 1.0],
        "oneway": [False, True, True, False],
        "maxspeed_osm_kph": [np.nan, 20.0, np.nan, np.nan],
        "length_m": [360.0, 100.0, 50.0, 80.0],
    })
    out = estimate_attributes(edges, cfg)
    # two-way road with 4 lanes in total -> 2 lanes per direction
    assert out.loc[0, "lanes"] == 2 and out.loc[0, "lanes_method"] == "osm_lanes_total_div2_ceil"
    assert out.loc[1, "lanes_imputed"] and out.loc[1, "lanes"] == cfg["road_attributes"]["default_lanes_per_direction"]["primary"]
    # posted maxspeed caps the class speed
    assert out.loc[1, "free_flow_speed_kph"] == 20.0 and out.loc[1, "speed_method"] == "osm_maxspeed_cap"
    # link speed factor applied
    assert math.isclose(out.loc[2, "free_flow_speed_kph"], cfg["road_attributes"]["free_flow_speed_kph"]["secondary"] * cfg["road_attributes"]["link_speed_factor"])
    # free-flow time [s] = length [m] / speed [m/s]
    assert np.allclose(out["free_flow_time_sec"], edges["length_m"] / (out["free_flow_speed_kph"] / 3.6), atol=1e-3)
    # capacity = lanes x per-lane capacity (veh/h)
    assert np.allclose(out["capacity_vph"], out["lanes"] * out["capacity_per_lane_vph"], atol=0.1)
    assert (out["storage_capacity_veh"] >= cfg["road_attributes"]["min_storage_vehicles"]).all()
