"""Compare a regenerated dataset directory with the stored one (Issue 11: full 30-day reproducibility).

For every Parquet / JSON file produced by generate_traffic.py the script reports, separately:
  byte_identical       SHA-256 of the two files is equal
  matches_manifest_sha256  SHA-256 of the regenerated file equals the one recorded in the stored dataset_manifest.json
  schema_equal         same column names, order and Arrow types
  numerically_equal    same row count and every column equal (floats compared exactly; NaN == NaN)
  max_abs_difference   largest absolute difference over numeric columns (0 when numerically equal)
  statistically_close  means of numeric columns within 1e-9 relative (reported only when not numerically equal)
JSON metadata files that record wall-clock times or timestamps are compared without those keys.

Usage: python scripts/diagnostics/compare_regeneration.py --version v2 --regenerated <dir>
Output: datasets/validation/<version>/reproducibility_30day.json
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import dataset_dirs, get_logger, sha256_file, write_json  # noqa: E402

LOG = get_logger("compare_regeneration")
# keys that record when, how long or where a run happened; "command" differs only by --output-dir
VOLATILE = {"command", "generated_utc", "runtime_s", "elapsed_s", "generation_seconds", "wall_time_s", "output_dir", "finished_utc", "started_utc",
            "runtime_seconds", "timings"}


def strip(o):
    if isinstance(o, dict):
        return {k: strip(v) for k, v in o.items() if k not in VOLATILE and "time_s" not in k and "seconds" not in k}
    if isinstance(o, list):
        return [strip(v) for v in o]
    return o


def diff_keys(x, y, path: str = "") -> list[str]:
    if isinstance(x, dict) and isinstance(y, dict):
        return [k for key in sorted(set(x) | set(y)) for k in diff_keys(x.get(key), y.get(key), f"{path}/{key}")]
    return [] if x == y else [path]


def compare_parquet(a: Path, b: Path) -> dict:
    fa, fb = pq.ParquetFile(a), pq.ParquetFile(b)
    out = {"schema_equal": fa.schema_arrow.equals(fb.schema_arrow), "rows": [fa.metadata.num_rows, fb.metadata.num_rows]}
    if out["rows"][0] != out["rows"][1] or fa.schema_arrow.names != fb.schema_arrow.names:
        out.update(numerically_equal=False, note="row count or columns differ")
        return out
    equal, max_diff, means_close = True, 0.0, True
    for rg in range(fa.metadata.num_row_groups):
        ta, tb = fa.read_row_group(rg), fb.read_row_group(rg)
        for name in ta.schema.names:
            ca, cb = ta.column(name), tb.column(name)
            if ca.equals(cb):
                continue
            equal = False
            try:
                xa, xb = ca.to_numpy(zero_copy_only=False), cb.to_numpy(zero_copy_only=False)
                if np.issubdtype(np.asarray(xa).dtype, np.number):
                    d = np.abs(xa.astype(float) - xb.astype(float))
                    max_diff = max(max_diff, float(np.nanmax(d)) if d.size else 0.0)
                    ma, mb = np.nanmean(xa.astype(float)), np.nanmean(xb.astype(float))
                    means_close &= bool(abs(ma - mb) <= 1e-9 * max(1.0, abs(ma)))
                else:
                    means_close = False
            except Exception:  # noqa: BLE001
                means_close = False
    out.update(numerically_equal=equal, max_abs_difference=max_diff)
    if not equal:
        out["statistically_close"] = means_close
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--version", default="v2", choices=["v1", "v2", "v2.1"])
    p.add_argument("--regenerated", type=Path, required=True)
    a = p.parse_args()
    ref = dataset_dirs(a.version)["synthetic"]
    files = sorted(x.name for x in a.regenerated.iterdir() if x.suffix in (".parquet", ".json"))
    man = json.loads((ref / "dataset_manifest.json").read_text(encoding="utf-8"))
    man_sha = {f["relative_path"].rsplit("/", 1)[-1]: f["sha256"] for f in man["files"] + man.get("local_only_files", [])
               if isinstance(f, dict) and "relative_path" in f}
    res = {}
    for name in files:
        fa, fb = ref / name, a.regenerated / name
        if not fa.exists():
            res[name] = {"note": "not in the stored dataset"}
            continue
        h = sha256_file(fb)
        r = {"byte_identical": sha256_file(fa) == h, "matches_manifest_sha256": man_sha.get(name) == h if name in man_sha else None}
        if not r["byte_identical"]:
            if fa.suffix == ".parquet":
                r.update(compare_parquet(fa, fb))
            else:
                ja, jb = json.loads(fa.read_text(encoding="utf-8")), json.loads(fb.read_text(encoding="utf-8"))
                r["content_equal_ignoring_volatile_keys"] = strip(ja) == strip(jb)
                r["differing_keys"] = diff_keys(ja, jb)
        res[name] = r
        LOG.info("%s: %s", name, r)
    summary = {
        "files": len(res),
        "byte_identical": sorted(k for k, v in res.items() if v.get("byte_identical")),
        "numerically_equal_not_bytes": sorted(k for k, v in res.items() if not v.get("byte_identical") and v.get("numerically_equal")),
        "json_equal_except_volatile": sorted(k for k, v in res.items() if v.get("content_equal_ignoring_volatile_keys")),
        "match_manifest_sha256": sorted(k for k, v in res.items() if v.get("matches_manifest_sha256")),
        "different": sorted(k for k, v in res.items() if "note" not in v and not v.get("byte_identical") and not v.get("numerically_equal")
                            and not v.get("content_equal_ignoring_volatile_keys")),
    }
    write_json(dataset_dirs(a.version)["validation"] / "reproducibility_30day.json",
               {"dataset_version": a.version, "regenerated_dir": "scratch directory outside the repository (not committed)",
                "commands": [f"python scripts/generation/generate_traffic.py --version {a.version} --seed 42 --days 30 --output-dir <scratch>",
                             f"python scripts/preprocessing/build_features.py --version {a.version} --data-dir <scratch>",
                             f"python scripts/diagnostics/compare_regeneration.py --version {a.version} --regenerated <scratch>"],
                "not_regenerated": "data_dictionary.json and dataset_manifest.json (documentation built from the files above)",
                "summary": summary, "files": res})
    LOG.info("summary: %s", summary)


if __name__ == "__main__":
    main()
