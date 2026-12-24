"""Shared helpers for the TransitIQ Phase 1 data pipeline.

All paths are resolved relative to the repository root so that every script
can be executed from the root directory on any platform.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT: Path = Path(__file__).resolve().parents[1]
CONFIG_PATH: Path = REPO_ROOT / "config" / "data_pipeline.yaml"

DATASETS = REPO_ROOT / "datasets"
RAW_OSM = DATASETS / "raw" / "osm"
RAW_EXTERNAL = DATASETS / "raw" / "external"
PROCESSED = DATASETS / "processed"
SYNTHETIC = DATASETS / "synthetic"
SAMPLES = DATASETS / "samples"
VALIDATION = DATASETS / "validation"
SCENARIO_DIR = REPO_ROOT / "simulation" / "scenarios"


CONFIG_V2_PATH: Path = REPO_ROOT / "config" / "data_pipeline_v2.yaml"
CONFIG_V2_1_PATH: Path = REPO_ROOT / "config" / "data_pipeline_v2_1.yaml"
DATASET_VERSIONS = ("v1", "v2", "v2.1")


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in override.items():
        out[k] = _deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def load_config(path: Path | None = None, version: str | None = None) -> dict[str, Any]:
    """Load the YAML pipeline configuration.

    ``version='v1'`` (default) loads config/data_pipeline.yaml unchanged.
    ``version='v2'`` loads config/data_pipeline_v2.yaml, which ``extends`` the V1
    file and overrides only the corrected parameters.
    """
    if version not in (None, *DATASET_VERSIONS):
        raise ValueError(f"unknown dataset version {version!r}; expected one of {DATASET_VERSIONS}")
    cfg_path = path or {"v2": CONFIG_V2_PATH, "v2.1": CONFIG_V2_1_PATH}.get(version, CONFIG_PATH)
    if not cfg_path.exists():
        raise FileNotFoundError(f"Configuration file not found: {cfg_path}")
    with cfg_path.open("r", encoding="utf-8") as fh:
        cfg = yaml.safe_load(fh)
    parent = cfg.pop("extends", None)
    if parent:
        cfg = _deep_merge(load_config(cfg_path.parent / parent), cfg)
    cfg.setdefault("dataset_version", "v1")
    return cfg


def dataset_dirs(version: str = "v1") -> dict[str, Path]:
    """Output directories of a dataset version (V1 keeps the original Phase 1 paths)."""
    if version == "v1":
        return {"synthetic": SYNTHETIC, "validation": VALIDATION, "samples": SAMPLES}
    sub = version.replace(".", "_")  # v2.1 -> v2_1
    return {"synthetic": SYNTHETIC / sub, "validation": VALIDATION / sub, "samples": SAMPLES / sub}


class CanonicalWriteError(RuntimeError):
    """Raised when a write would land in a canonical dataset directory it does not belong to."""


def canonical_roots() -> list[Path]:
    """Directories whose contents belong to the canonical datasets (V1, V2, V2.1 and shared inputs)."""
    data = SYNTHETIC.parent
    return [VALIDATION, SYNTHETIC / "v2", SYNTHETIC / "v2_1", data / "derived", data / "scenarios",
            data / "processed", data / "supplementary", data / "manifests", data / "calibration"]


def is_canonical_path(path: Path) -> bool:
    """True if ``path`` is inside a canonical dataset directory (V1 files sit directly in
    datasets/synthetic/, experimental namespaces such as datasets/synthetic/v2_1_exp_* do not)."""
    p = Path(path).resolve()
    if p.parent == SYNTHETIC.resolve() and p.suffix:  # a V1 file (sibling folders are other namespaces)
        return True
    return any(p == r.resolve() or r.resolve() in p.parents for r in canonical_roots())


def assert_canonical_pairing(synthetic_dir: Path, output_path: Path) -> None:
    """Refuse to write a validation artifact of one dataset into another dataset's canonical
    validation directory (for example an experimental dataset validated with the default output)."""
    out = Path(output_path).resolve()
    syn = Path(synthetic_dir).resolve()
    for version in DATASET_VERSIONS:
        d = dataset_dirs(version)
        vdir = d["validation"].resolve()
        if out == vdir or out.parent == vdir:
            if syn != d["synthetic"].resolve():
                raise CanonicalWriteError(
                    f"refusing to write {out} (canonical {version} validation) for dataset {syn}; "
                    "write experimental validation output inside the experimental dataset directory")
            return
    if is_canonical_path(out) and not is_canonical_path(syn):
        raise CanonicalWriteError(f"refusing to write {out}: canonical directory, experimental dataset {syn}")


def get_logger(name: str) -> logging.Logger:
    """Return a consistently formatted logger."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s [%(name)s] %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


def ensure_dirs(*dirs: Path) -> None:
    """Create directories if they do not exist."""
    for d in dirs:
        d.mkdir(parents=True, exist_ok=True)


def sha256_file(path: Path, chunk_size: int = 1 << 20) -> str:
    """Compute the SHA-256 checksum of a file."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(chunk_size), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _json_safe(value: Any) -> Any:
    """Convert values that JSON cannot represent (NaN, inf, numpy types)."""
    try:
        import numpy as np  # local import keeps this module light
    except ImportError:  # pragma: no cover
        np = None  # type: ignore[assignment]
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if np is not None:
        if isinstance(value, np.generic):
            value = value.item()
        elif isinstance(value, np.ndarray):
            return [_json_safe(v) for v in value.tolist()]
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    if hasattr(value, "isoformat") and not isinstance(value, (str, int, float, bool)):
        return value.isoformat()
    if isinstance(value, Path):
        return value.as_posix()
    return value


def write_json(path: Path, payload: Any) -> None:
    """Write JSON with NaN/inf converted to null (never stores infinity)."""
    ensure_dirs(path.parent)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        json.dump(_json_safe(payload), fh, indent=2, ensure_ascii=False, allow_nan=False)
        fh.write("\n")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def rel(path: Path) -> str:
    """Repository-relative POSIX path for documentation and manifests."""
    try:
        return path.resolve().relative_to(REPO_ROOT).as_posix()
    except ValueError:
        return path.as_posix()
