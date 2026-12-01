#!/usr/bin/env bash
# Phase 15 clean reproduction. Requires Rust and Python 3, no network.
set -euo pipefail
cd "$(dirname "$0")/.."

export PATH="$HOME/.cargo/bin:$PATH"

echo "== research crate tests =="
cargo test -p tracejit-reuse --offline

echo "== campaign =="
cargo run -p tracejit-reuse --release --offline --bin campaign -- all --out research/evidence15

echo "== tables =="
python3 research/prototypes/phase15_tables.py

echo "== Phase 14 economic audit =="
python3 research/prototypes/economics_audit.py
