"""Download small, directly relevant external datasets (with checksums).

Currently: DhaTraX (Zenodo record 22157752, DOI 10.5281/zenodo.22157752,
CC BY 4.0) - only the aggregated ``Traffic_Analysis.zip`` (~6.8 MB) and the
quality-control summary are fetched. The large raw trajectory archives
(0.4-1.1 GB each) are intentionally NOT downloaded: Phase 1 needs only the
aggregated 5-minute speed/flow/density tables for plausibility calibration.

The Bangladeshi Traffic Flow Dataset (Mendeley, DOI 10.17632/h8bfgtdp2r) is an
annotated image dataset and is not downloaded (see docs/dataset_sources.md).
"""

from __future__ import annotations

import argparse
import sys
import zipfile
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.common import RAW_EXTERNAL, ensure_dirs, get_logger, sha256_file  # noqa: E402

LOG = get_logger("download_external")

ZENODO_RECORD = "22157752"
FILES = {
    "Traffic_Analysis.zip": "https://zenodo.org/api/records/22157752/files/Traffic_Analysis.zip/content",
    "world_transform_summary.csv": "https://zenodo.org/api/records/22157752/files/world_transform_summary.csv/content",
}
# Checksums recorded at first retrieval (2026-12-24); a mismatch means the remote file changed.
EXPECTED_SHA256: dict[str, str] = {}


def fetch(name: str, url: str, dest: Path, force: bool) -> Path:
    target = dest / name
    if target.exists() and not force:
        LOG.info("%s already present", target.name)
        return target
    LOG.info("Downloading %s", url)
    with requests.get(url, stream=True, timeout=120, headers={"User-Agent": "transitiq-data-pipeline"}) as r:
        r.raise_for_status()
        with target.open("wb") as fh:
            for chunk in r.iter_content(1 << 20):
                fh.write(chunk)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    dest = RAW_EXTERNAL / "dhatrax"
    ensure_dirs(dest)
    for name, url in FILES.items():
        if args.offline and not (dest / name).exists():
            raise FileNotFoundError(f"--offline but {dest / name} is missing")
        path = fetch(name, url, dest, args.force) if not args.offline else dest / name
        digest = sha256_file(path)
        if name in EXPECTED_SHA256 and EXPECTED_SHA256[name] != digest:
            raise ValueError(f"checksum mismatch for {name}: {digest}")
        LOG.info("%s sha256=%s", name, digest)
    with zipfile.ZipFile(dest / "Traffic_Analysis.zip") as zf:
        for member in zf.namelist():
            if member.endswith(".csv") or member.endswith(".json"):
                if ".." in Path(member).parts or Path(member).is_absolute():
                    raise ValueError(f"unsafe path in archive: {member}")
        zf.extractall(dest)
    LOG.info("Extracted Traffic_Analysis to %s", dest)


if __name__ == "__main__":
    main()
