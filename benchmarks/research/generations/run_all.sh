#!/bin/sh
# Reproduce every result in docs/research/GENERATION_*.md.
#
#   sh benchmarks/research/generations/run_all.sh [path-to-tracejit]
#
# The default binary is the published v0.3.0-beta.1 artifact, so the baseline arm is the
# released implementation rather than a working tree.  Point it at another binary to compare.
set -eu

HERE=$(cd "$(dirname "$0")" && pwd)
REPO=$(cd "$HERE/../../.." && pwd)
TRACEJIT=${1:-/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit}
SCRATCH=${TRACEJIT_GENERATION_SCRATCH:-/tmp/generations-research}

if [ ! -x "$TRACEJIT" ]; then
    echo "tracejit binary not found: $TRACEJIT" >&2
    echo "download the published artifact first:" >&2
    echo "  curl -fsSL -O https://github.com/Satwik-P28/tracejit/releases/download/v0.3.0-beta.1/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu.tar.gz" >&2
    exit 2
fi

mkdir -p "$SCRATCH" "$REPO/benchmarks/results/generations"

echo "== compile the research workload =="
cc -O2 -o "$HERE/genwalk" "$HERE/workload.c"

echo "== host capability and isolation probes =="
python3 "$HERE/capabilities.py" "$SCRATCH/capabilities" \
    "$REPO/benchmarks/results/generations/capabilities.json"

echo "== published baseline: reproduce the post-validation stale hit =="
python3 "$REPO/benchmarks/phase_ae/toctou_race.py" \
    --tracejit "$TRACEJIT" --scratch "$SCRATCH/toctou" \
    --output "$REPO/benchmarks/results/generations/baseline_toctou.json"

echo "== adversarial interleavings (live vs generation-bound) =="
python3 "$HERE/adversarial_suite.py" --tracejit "$TRACEJIT" \
    --scratch "$SCRATCH/adversarial" --reps 5 \
    --output "$REPO/benchmarks/results/generations/adversarial.json"

echo "== economics (1/10/100/1000 MiB) =="
python3 "$HERE/economics.py" --tracejit "$TRACEJIT" \
    --scratch "$SCRATCH/economics" \
    --output "$REPO/benchmarks/results/generations/economics.json"

echo "== regenerate every table from the raw JSON =="
python3 "$HERE/build_tables.py"

echo "done: benchmarks/results/generations/ and docs/research/generated/"
