"""Write guard for every ml/ script: canonical dataset locations are read-only.

Refused (after ``Path.resolve()``): anything under datasets/validation, datasets/derived, datasets/scenarios,
datasets/processed, datasets/raw, datasets/supplementary, datasets/manifests, datasets/calibration,
datasets/synthetic/v2, datasets/synthetic/v2_1, and files directly in datasets/synthetic/ (the V1 dataset).
Experimental namespaces such as datasets/synthetic/v2_1_exp_*/ are allowed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[1]
DATASETS = REPO / "datasets"
PROTECTED_TREES = tuple(DATASETS / d for d in ("validation", "derived", "scenarios", "processed", "raw", "supplementary",
                                               "manifests", "calibration")) + \
    (DATASETS / "synthetic" / "v2", DATASETS / "synthetic" / "v2_1")
V1_DIR = DATASETS / "synthetic"


class CanonicalWriteError(PermissionError):
    pass


def _under(p: Path, root: Path) -> bool:
    try:
        p.relative_to(root.resolve())
        return True
    except ValueError:
        return False


def check_write_path(path: Path | str) -> Path:
    """Return the resolved path, or raise CanonicalWriteError for a canonical location."""
    p = Path(path).resolve()
    for root in PROTECTED_TREES:
        if _under(p, root):
            raise CanonicalWriteError(f"refusing to write into canonical dataset location {root}: {p}")
    if p.parent == V1_DIR.resolve() or p == V1_DIR.resolve():
        raise CanonicalWriteError(f"refusing to write into the canonical V1 dataset directory: {p}")
    return p


def write_text(path: Path | str, text: str) -> Path:
    p = check_write_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def write_json(path: Path | str, obj: Any) -> Path:
    return write_text(path, json.dumps(obj, indent=2, default=str))
