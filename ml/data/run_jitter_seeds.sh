#!/usr/bin/env sh
# Generate, featurise, label and validate the multi-seed jitter datasets (Issue 13 augmentation / held-out test).
# Usage (repository root, Git Bash): sh ml/data/run_jitter_seeds.sh [seed ...]   default seeds: 2101 2102 2199
# Waits until at least 2,500 MB of memory are available before each generation (shared machine).
set -e
PY=".venv/Scripts/python.exe -X utf8"
export PYTHONIOENCODING=utf-8 OMP_NUM_THREADS=2
SEEDS=${*:-"2101 2102 2199"}
for S in $SEEDS; do
  D="datasets/synthetic/v2_1_exp_jitter_s$S"
  if [ -f "$D/dataset_manifest.json" ]; then echo "seed $S done"; continue; fi
  while :; do
    A=$(powershell -NoProfile -Command "[int](Get-Counter '\Memory\Available MBytes').CounterSamples.CookedValue")
    [ "$A" -ge 2500 ] && break
    echo "$(date +%H:%M) waiting for memory ($A MB available)"; sleep 120
  done
  $PY ml/data/generate_signal_jitter.py --jitter-seed "$S" --output-dir "$D"
  $PY scripts/preprocessing/build_features.py --version v2.1 --data-dir "$D"
  $PY ml/data/build_jitter_event_targets.py --data-dir "$D"
  $PY ml/data/finalize_signal_jitter.py --data-dir "$D"
done
