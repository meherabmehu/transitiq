"""Generate the experimental signal-jitter dataset (Issue 13 robustness check).

Output: datasets/synthetic/v2_1_exp_signal_jitter/  (SYNTHETIC, experimental, never canonical)

Identical to the canonical V2.1 run (same config file, same seed 42, same 30 days, same demand / incident / rain /
sensor-mask random streams) except that the fixed-time signal timing of every controlled junction is perturbed once
per synthetic day:

* cycle length: every time-of-day plan cycle is multiplied by a per-day factor f ~ U(1 - c, 1 + c) (c = 0.10 by
  default). Green times are scaled by the same factor, so green ratios and therefore approach capacities are
  unchanged; only the cycle phase relative to the 5-minute aggregation grid changes.
* phase offset: every junction cluster receives a per-day random offset ~ U(0, cycle) that is added to the green
  start of all its approaches (the intra-junction phase sequence is preserved).

The perturbation draws come from a separate generator (``--jitter-seed``), so all other random streams of
``scripts/generation/generate_traffic.py`` are consumed exactly as in the canonical run. The engine is a subclass of
``QueueModelV2``; ``queue_model_v2.py`` and ``generate_traffic.py`` are not modified (the subclass is injected by
rebinding the engine name in the generator module for this process only).

Usage (from the repository root):
    python ml/data/generate_signal_jitter.py            # ~45 min single core, then:
    python scripts/preprocessing/build_features.py --version v2.1 --data-dir datasets/synthetic/v2_1_exp_signal_jitter
    python ml/data/finalize_signal_jitter.py            # manifest, conservation check, schema
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from ml import guard as G  # noqa: E402

from scripts.common import load_config, write_json  # noqa: E402
from scripts.generation import generate_traffic as gt  # noqa: E402
from scripts.generation import queue_model_v2 as qm2  # noqa: E402

OUT_DIR = REPO / "datasets" / "synthetic" / "v2_1_exp_signal_jitter"
DATASET_VERSION = "v2.1-exp-signal-jitter"


class SignalJitterQueueModel(qm2.QueueModelV2):
    """QueueModelV2 with per-day random cycle scaling and per-junction phase offsets."""

    def __init__(self, net, paths, cfg: dict) -> None:
        super().__init__(net, paths, cfg)
        jc = cfg["signal_jitter"]
        self._jit_rng = np.random.default_rng(int(jc["seed"]))
        self._cycle_frac = float(jc["cycle_perturbation_fraction"])
        self._cluster = self.attributes["cluster_id"].to_numpy()
        if self.plans is None:
            self.plans = [(self.cycle, self.green.copy(), self.green_s.copy(), self.green_start.copy(), self.base_cap.copy())] * 24
        self._base_plans = list(self.plans)
        self._day = -1
        self.jitter_log: list[dict] = []

    def _apply_day(self, day: int) -> None:
        f = float(self._jit_rng.uniform(1 - self._cycle_frac, 1 + self._cycle_frac))
        clusters = np.unique(self._cluster[self.is_ctrl])
        frac = dict(zip(clusters.tolist(), self._jit_rng.uniform(0.0, 1.0, len(clusters)).tolist()))
        off_frac = np.array([frac.get(c, 0.0) for c in self._cluster])
        plans = []
        for cyc, green, green_s, green_start, cap in self._base_plans:
            c2 = cyc * f
            gs2 = np.where(self.is_ctrl, green_s * f, green_s)
            st2 = np.where(self.is_ctrl, (green_start * f + off_frac * c2) % c2, green_start)
            plans.append((c2, green, gs2, st2, cap))
        self.plans = plans
        self._day = day
        self.jitter_log.append({"day_index": day, "cycle_factor": round(f, 6),
                                "cycles_s": sorted({round(p[0], 3) for p in plans}),
                                "n_controlled_clusters": int(len(clusters)),
                                "mean_offset_fraction": round(float(np.mean(list(frac.values()))), 6) if frac else None})

    def run_interval(self, path_trips, cap_mult, speed_mult, closed):
        day = int(self.t_sim // 86400)
        if day != self._day:
            self._apply_day(day)
        return super().run_interval(path_trips, cap_mult, speed_mult, closed)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seed", type=int, default=42, help="simulation seed (same as canonical V2.1)")
    p.add_argument("--jitter-seed", type=int, default=1313, help="seed of the separate signal-perturbation stream")
    p.add_argument("--cycle-fraction", type=float, default=0.10, help="max relative cycle-length perturbation")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--output-dir", type=Path, default=OUT_DIR)
    a = p.parse_args()
    cfg = load_config(version="v2.1")
    cfg["signal_jitter"] = {"seed": a.jitter_seed, "cycle_perturbation_fraction": a.cycle_fraction,
                            "offset_distribution": "uniform(0, cycle) per junction cluster per day",
                            "green_times": "scaled with the cycle (green ratios and capacities unchanged)",
                            "engine": "ml/data/generate_signal_jitter.py::SignalJitterQueueModel(QueueModelV2)"}
    holder: dict = {}

    class _Capture(SignalJitterQueueModel):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            holder["model"] = self

    gt.QueueModelV2 = _Capture  # process-local rebinding; generate_traffic.py itself is unchanged
    out = G.check_write_path(a.output_dir)
    t0 = time.time()
    summary = gt.run(a.seed, a.days, 5, out, cfg, scenario_id="exp_signal_jitter")
    meta_path = out / "generation_metadata.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    meta["command"] = (f"python ml/data/generate_signal_jitter.py --seed {a.seed} --jitter-seed {a.jitter_seed} "
                       f"--cycle-fraction {a.cycle_fraction} --days {a.days}")
    meta["experimental_dataset_version"] = DATASET_VERSION
    meta["base_dataset_version"] = "v2.1"
    meta["signal_jitter"] = cfg["signal_jitter"]
    meta["disclaimer"] = ("Synthetic EXPERIMENTAL data (Issue 13 signal-timing robustness check). Not observed Dhaka "
                          "traffic and not a canonical dataset.")
    write_json(meta_path, meta)
    write_json(out / "signal_jitter_log.json", {"days": holder["model"].jitter_log, "runtime_s": round(time.time() - t0, 1),
                                                "rows": summary["rows"]})
    print(json.dumps({"runtime_s": round(time.time() - t0, 1), "rows": summary["rows"]}))


if __name__ == "__main__":
    main()
