#!/usr/bin/env python3
"""Diagnostic only: three quiet cold traces of host-a's `cal-gzip-2m`, in fresh caches.

TJ-ADMIT-002 recorded this row's cold cost as 82.24, 1389.30 and 106.10 ms across its three rounds
(min–max in `REPORT.md` §2). This script repeats the cold invocation three times on the same host
with the same generated input and the same kind of fresh cache, and prints each cold wall time and
each child runtime. It changes no TJ-ADMIT-002 number and produces no label for TJ-COST-001.

Writes research/tj-cost-001/evidence/gzip-cold-diagnostic.json.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import statistics
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
TRACEJIT = ROOT / "target/release/tracejit"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = load("tj2_measure", ROOT / "research/tj-admit-002/measure_host.py")
    workspace = ROOT / ".tj-cost-diagnostic"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir()
    runs = []
    try:
        module.build(workspace)
        for index in range(3):
            directory = workspace / f"cold-{index}"
            directory.mkdir()
            for name in module.FILES:
                shutil.copy2(workspace / name, directory / name)
            cache = workspace / f"cache-{index}"
            started = time.monotonic_ns()
            completed = subprocess.run(
                [str(TRACEJIT), "run", "--admission", "always", "--json", "--"]
                + ["/bin/gzip", "-9", "-n", "-c", "cal-2m.txt"],
                cwd=directory,
                env={**os.environ, "TRACEJIT_CACHE_DIR": str(cache)},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )
            wall_ms = (time.monotonic_ns() - started) / 1e6
            report = json.loads(completed.stdout)
            runs.append(
                {
                    "run": index,
                    "cold_wall_ms": round(wall_ms, 3),
                    "cold_runtime_ns": report.get("runtime_ns"),
                    "decision": report.get("cache_decision"),
                }
            )
            shutil.rmtree(cache, ignore_errors=True)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    walls = [run["cold_wall_ms"] for run in runs]
    payload = {
        "study": "TJ-COST-001 diagnostic",
        "row": "tj2:cal-gzip-2m",
        "command": "/bin/gzip -9 -n -c cal-2m.txt",
        "tracejit_sha256": hashlib.sha256(TRACEJIT.read_bytes()).hexdigest(),
        "kernel": os.uname().release,
        "cpus": os.cpu_count(),
        "tj_admit_002_cold_ms": {"host-a": [82.24, 1389.30, 106.10]},
        "runs": runs,
        "median_cold_wall_ms": round(statistics.median(walls), 3),
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "gzip-cold-diagnostic.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps(payload["runs"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
