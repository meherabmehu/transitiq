"""Canonical dataset protection.

* The write guard refuses validation output of one dataset in another dataset's canonical
  validation directory (the failure mode that once overwrote
  datasets/validation/v2/traffic_validation.json during an experimental run).
* Every git-tracked file listed in a canonical manifest still has its recorded SHA-256.
* Canonical directories have no uncommitted modifications or stray untracked files.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.common import (
    REPO_ROOT,
    CanonicalWriteError,
    assert_canonical_pairing,
    dataset_dirs,
    is_canonical_path,
)

SYN = REPO_ROOT / "datasets" / "synthetic"
VAL = REPO_ROOT / "datasets" / "validation"
EXP = SYN / "v2_1_exp_signal_jitter"
MANIFESTS = [
    REPO_ROOT / "datasets/manifests/v1_baseline_manifest.json",
    REPO_ROOT / "datasets/manifests/complete_dataset_manifest.json",
    REPO_ROOT / "datasets/synthetic/v2/dataset_manifest.json",
    REPO_ROOT / "datasets/synthetic/v2_1/dataset_manifest.json",
    REPO_ROOT / "datasets/validation/dataset_manifest.json",
]
CANONICAL_DIRS = ["datasets/validation", "datasets/synthetic/v2", "datasets/synthetic/v2_1", "datasets/derived",
                  "datasets/scenarios", "datasets/processed", "datasets/supplementary", "datasets/manifests"]


# ---- write guard ----------------------------------------------------------------------------
@pytest.mark.parametrize("version", ["v1", "v2", "v2.1"])
def test_canonical_pairing_is_allowed(version):
    d = dataset_dirs(version)
    assert_canonical_pairing(d["synthetic"], d["validation"] / "traffic_validation.json")


@pytest.mark.parametrize("version", ["v1", "v2", "v2.1"])
def test_experimental_dataset_cannot_write_canonical_validation(version):
    with pytest.raises(CanonicalWriteError):
        assert_canonical_pairing(EXP, dataset_dirs(version)["validation"] / "traffic_validation.json")


def test_cross_version_write_is_refused():
    with pytest.raises(CanonicalWriteError):
        assert_canonical_pairing(dataset_dirs("v2.1")["synthetic"], dataset_dirs("v2")["validation"] / "x.json")


def test_experimental_output_inside_its_namespace_is_allowed():
    assert_canonical_pairing(EXP, EXP / "validator_output" / "traffic_validation.json")
    assert not is_canonical_path(EXP / "validation.json")


def test_experimental_dataset_cannot_write_other_canonical_dirs():
    for target in (REPO_ROOT / "datasets/derived/x.parquet", SYN / "v2_1" / "x.parquet", SYN / "historical_traffic.parquet"):
        assert is_canonical_path(target)
        with pytest.raises(CanonicalWriteError):
            assert_canonical_pairing(EXP, target)


def test_validator_uses_the_guarded_writer():
    import scripts.validation.validate_v2 as v

    old = (v.SYN, v.OUT)
    try:
        v.SYN, v.OUT = EXP, dataset_dirs("v2")["validation"]
        with pytest.raises(CanonicalWriteError):
            v.write_json(v.OUT / "traffic_validation.json", {"dataset_version": "x"})
    finally:
        v.SYN, v.OUT = old
    assert json.loads((dataset_dirs("v2")["validation"] / "traffic_validation.json").read_text(encoding="utf-8"))[
        "dataset_version"] == "v2"


# ---- checksums and git state ----------------------------------------------------------------
def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, capture_output=True, text=True, check=True).stdout


git_available = shutil.which("git") is not None and (REPO_ROOT / ".git").exists()


@pytest.mark.skipif(not git_available, reason="not a git checkout")
def test_tracked_manifest_files_match_their_checksums():
    tracked = set(_git("ls-files", "datasets").splitlines())
    checked, bad = 0, []
    for m in MANIFESTS:
        files = json.loads(m.read_text(encoding="utf-8")).get("files", [])
        for f in files:
            rel, sha = f.get("relative_path"), f.get("sha256")
            if not rel or not sha or rel not in tracked:
                continue
            path = REPO_ROOT / rel
            raw = path.read_bytes()
            # manifests hash the LF form of text files (.gitattributes eol=lf)
            digests = {hashlib.sha256(raw).hexdigest(), hashlib.sha256(raw.replace(b"\r\n", b"\n")).hexdigest()}
            checked += 1
            if sha not in digests:
                bad.append(rel)
    assert checked > 20
    assert bad == []


@pytest.mark.skipif(not git_available, reason="not a git checkout")
def test_canonical_directories_have_no_uncommitted_changes():
    changed = _git("status", "--porcelain", "--", *CANONICAL_DIRS).splitlines()
    assert changed == [], "canonical dataset files changed or added outside a deliberate regeneration: " + "; ".join(changed)
