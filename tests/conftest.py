import sys
from pathlib import Path

import networkx as nx
import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.common import load_config  # noqa: E402
from scripts.generation.network_model import SimNetwork  # noqa: E402


@pytest.fixture(scope="session")
def cfg() -> dict:
    return load_config()


@pytest.fixture()
def toy_network() -> SimNetwork:
    """Two parallel routes A->B->D (fast, low capacity) and A->C->D (slow, high capacity)."""
    rows = [  # u, v, length_m, capacity_vph, ffs_kph
        (1, 2, 500.0, 900.0, 36.0),
        (2, 4, 500.0, 900.0, 36.0),
        (1, 3, 800.0, 1800.0, 36.0),
        (3, 4, 800.0, 1800.0, 36.0),
        (4, 1, 300.0, 3600.0, 36.0),  # return edge keeps the graph strongly connected
    ]
    df = pd.DataFrame(rows, columns=["source_node", "target_node", "length_m", "capacity_vph", "free_flow_speed_kph"])
    df["road_id"] = [f"{u}_{v}_0" for u, v in zip(df.source_node, df.target_node)]
    df["edge_key"] = 0
    df["lanes"] = 1
    df["highway_class"] = "primary"
    df["free_flow_time_sec"] = df["length_m"] / (df["free_flow_speed_kph"] / 3.6)
    G = nx.DiGraph()
    uv = {}
    for i, r in df.iterrows():
        G.add_edge(int(r.source_node), int(r.target_node), tff=float(r.free_flow_time_sec), length=float(r.length_m))
        uv[(int(r.source_node), int(r.target_node))] = i
    return SimNetwork(
        edges=df, road_id=df["road_id"].to_numpy(str), source=df["source_node"].to_numpy(), target=df["target_node"].to_numpy(),
        length_m=df["length_m"].to_numpy(), lanes=df["lanes"].to_numpy(), ffs_kph=df["free_flow_speed_kph"].to_numpy(),
        capacity_vph=df["capacity_vph"].to_numpy(), tff_s=df["free_flow_time_sec"].to_numpy(),
        storage_veh=np.maximum(df["length_m"].to_numpy() / 7.0, df["capacity_vph"].to_numpy() / 60.0),
        graph=G, uv_to_edge=uv)
