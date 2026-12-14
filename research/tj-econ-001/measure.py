#!/usr/bin/env python3
"""TJ-ECON-001 harness: measure native, cold and hit costs of benign local workloads.

Protocol: `research/tj-econ-001/PROTOCOL.md`. This script only measures and records; the
decomposition and the hypothesis verdicts are computed by `analyze.py` from the raw record.

Nothing here modifies product code, and nothing here needs a network target: every input is a
synthetic instance generated locally from a fixed seed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SEED = 0x243F6A8885A308D3
SIZES = {"64k": 64 * 1024, "1m": 1024 * 1024, "16m": 16 * 1024 * 1024}
NATIVE_REPS = 10
HIT_REPS = 10

WORKLOADS = [
    {"name": "true", "argv": ["/bin/true"], "inputs": [], "outputs": []},
    {"name": "gzip-c-64k", "argv": ["gzip", "-c", "in-64k.bin"], "inputs": ["64k"], "outputs": []},
    {"name": "gzip-c-1m", "argv": ["gzip", "-c", "in-1m.bin"], "inputs": ["1m"], "outputs": []},
    {"name": "gzip-c-16m", "argv": ["gzip", "-c", "in-16m.bin"], "inputs": ["16m"], "outputs": []},
    {
        "name": "gzip-k-1m",
        "argv": ["gzip", "-kf", "in-1m.bin"],
        "inputs": ["1m"],
        "outputs": ["in-1m.bin.gz"],
    },
    {"name": "wc-1m", "argv": ["wc", "-c", "in-1m.bin"], "inputs": ["1m"], "outputs": []},
    {"name": "cat-1m", "argv": ["cat", "in-1m.bin"], "inputs": ["1m"], "outputs": []},
    {
        "name": "sed-1m",
        "argv": ["sed", "-e", "s/[0-9]/#/g", "in-1m.bin"],
        "inputs": ["1m"],
        "outputs": [],
    },
]


def instance(size: int) -> bytes:
    """The synthetic instance: a fixed LCG stream, the seed the Phase 11 census uses."""
    state = SEED
    out = bytearray()
    while len(out) < size:
        state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        out += state.to_bytes(8, "little")
    return bytes(out[:size])


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def base_environment() -> dict[str, str]:
    environment = {key: value for key, value in os.environ.items() if not key.startswith("TRACEJIT_")}
    environment["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"
    return environment


def clear_outputs(workdir: Path, outputs: list[str]) -> None:
    for name in outputs:
        path = workdir / name
        if path.exists():
            path.unlink()


def output_digests(workdir: Path, outputs: list[str]) -> dict[str, str | None]:
    result: dict[str, str | None] = {}
    for name in outputs:
        path = workdir / name
        result[name] = digest(path.read_bytes()) if path.is_file() else None
    return result


def run_native(workdir: Path, workload: dict, index: int) -> dict:
    clear_outputs(workdir, workload["outputs"])
    started = time.perf_counter_ns()
    process = subprocess.run(
        workload["argv"],
        cwd=workdir,
        env=base_environment(),
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    wall_ns = time.perf_counter_ns() - started
    return {
        "workload": workload["name"],
        "arm": "native",
        "index": index,
        "wall_ns": wall_ns,
        "exit": process.returncode,
        "stdout_sha256": digest(process.stdout),
        "stdout_bytes": len(process.stdout),
        "stderr_tail": process.stderr[-300:].decode(errors="replace"),
        "output_sha256": output_digests(workdir, workload["outputs"]),
    }


def run_traced(
    binary: Path, workdir: Path, cache: Path, phase_path: Path, workload: dict, index: int
) -> dict:
    clear_outputs(workdir, workload["outputs"])
    if phase_path.exists():
        phase_path.unlink()
    environment = base_environment()
    environment["TRACEJIT_CACHE_DIR"] = str(cache)
    environment["TRACEJIT_PHASE_TIMING"] = "1"
    environment["TRACEJIT_PHASE_TIMING_PATH"] = str(phase_path)
    started = time.perf_counter_ns()
    process = subprocess.run(
        [str(binary), "run", "--json", "--admission", "always", "--", *workload["argv"]],
        cwd=workdir,
        env=environment,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    wall_ns = time.perf_counter_ns() - started
    try:
        report = json.loads(process.stdout)
        unparseable = None
    except json.JSONDecodeError:
        report = {}
        unparseable = process.stdout[:300].decode(errors="replace")
    phases = None
    if phase_path.is_file():
        phases = json.loads(phase_path.read_text())
    return {
        "workload": workload["name"],
        "arm": "traced",
        "index": index,
        "wall_ns": wall_ns,
        "exit": process.returncode,
        "stdout_sha256": digest(process.stdout),
        "stdout_bytes": len(process.stdout),
        "stderr_tail": process.stderr[-300:].decode(errors="replace"),
        "output_sha256": output_digests(workdir, workload["outputs"]),
        "decision": report.get("cache_decision"),
        "classification": report.get("classification"),
        "eligible": report.get("eligible_for_reuse"),
        "reasons": report.get("reasons"),
        "runtime_ns": report.get("runtime_ns"),
        "dependency_count": report.get("dependency_count"),
        "output_count": report.get("output_count"),
        "phases": phases,
        "unparseable": unparseable,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--native-reps", type=int, default=NATIVE_REPS)
    parser.add_argument("--hit-reps", type=int, default=HIT_REPS)
    arguments = parser.parse_args()

    binary = arguments.binary.resolve()
    if not binary.is_file():
        raise SystemExit(f"no binary at {binary}")

    root = Path(tempfile.mkdtemp(prefix="tj-econ-001-"))
    payloads = {name: instance(size) for name, size in SIZES.items()}
    rows: list[dict] = []
    workloads: list[dict] = []

    for workload in WORKLOADS:
        workdir = root / workload["name"] / "work"
        cache = root / workload["name"] / "cache"
        workdir.mkdir(parents=True)
        cache.mkdir(parents=True)
        for size_name in workload["inputs"]:
            (workdir / f"in-{size_name}.bin").write_bytes(payloads[size_name])
        phase_path = root / workload["name"] / "phases.json"

        for index in range(arguments.native_reps):
            rows.append(run_native(workdir, workload, index))
        for index in range(arguments.hit_reps + 1):
            rows.append(run_traced(binary, workdir, cache, phase_path, workload, index))

        workloads.append(
            {
                "name": workload["name"],
                "argv": workload["argv"],
                "inputs": workload["inputs"],
                "outputs": workload["outputs"],
                "native_reps": arguments.native_reps,
                "hit_reps": arguments.hit_reps,
            }
        )
        print(f"measured {workload['name']}", file=sys.stderr)

    record = {
        "study": "TJ-ECON-001",
        "protocol": "research/tj-econ-001/PROTOCOL.md",
        "measured_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "uname": platform.uname()._asdict(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "glibc": platform.libc_ver(),
        },
        "binary": {"path": str(binary), "sha256": digest(binary.read_bytes())},
        "seed": SEED,
        "sizes": SIZES,
        "workloads": workloads,
        "rows": rows,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(root, ignore_errors=True)
    print(f"wrote {arguments.out} ({len(rows)} rows)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
