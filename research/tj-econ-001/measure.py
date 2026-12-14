#!/usr/bin/env python3
"""TJ-ECON-001 harness: census and timing of benign local workloads.

Protocol: `research/tj-econ-001/PROTOCOL.md` (with amendment A1). Two arms:

- census: `--json`, one cold and one warm run per workload, fresh cache. Records the engine's
  decision, classification and refusal reasons. Not timed.
- timing: default presentation, 10 native runs, one cold and 10 warm traced runs, fresh cache.
  The child's stdout is the process stdout; a warm run counts as a hit only when stderr carries
  the `cache          HIT` line.

Nothing here modifies product code, and nothing here needs a network target: every input is a
synthetic instance generated locally from a fixed seed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

SEED = 0x243F6A8885A308D3
SIZES = {"64k": 64 * 1024, "1m": 1024 * 1024, "16m": 16 * 1024 * 1024}
NATIVE_REPS = 10
HIT_REPS = 10
HIT_LINE = re.compile(r"^cache\s+HIT$", re.MULTILINE)
CLASS_LINE = re.compile(r"^classified\s+(\S+)$", re.MULTILINE)
REASON_LINE = re.compile(r"^reuse disabled: (.+)$", re.MULTILINE)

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


def census_run(binary: Path, workdir: Path, cache: Path, workload: dict) -> dict:
    environment = base_environment()
    environment["TRACEJIT_CACHE_DIR"] = str(cache)
    clear_outputs(workdir, workload["outputs"])
    process = subprocess.run(
        [str(binary), "run", "--json", "--admission", "always", "--", *workload["argv"]],
        cwd=workdir,
        env=environment,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError:
        return {
            "exit": process.returncode,
            "unparseable": process.stdout[:300].decode(errors="replace"),
            "stderr_tail": process.stderr[-300:].decode(errors="replace"),
        }
    return {
        "exit": process.returncode,
        "decision": report.get("cache_decision"),
        "classification": report.get("classification"),
        "eligible": report.get("eligible_for_reuse"),
        "reasons": report.get("reasons"),
        "runtime_ns": report.get("runtime_ns"),
        "dependency_count": report.get("dependency_count"),
        "output_count": report.get("output_count"),
        "stdout_sha256": digest(bytes(report.get("stdout_bytes") or [])),
        "stdout_bytes": len(report.get("stdout_bytes") or []),
        "output_sha256": output_digests(workdir, workload["outputs"]),
    }


def native_run(workdir: Path, workload: dict, index: int) -> dict:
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


def traced_run(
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
        [str(binary), "run", "--admission", "always", "--", *workload["argv"]],
        cwd=workdir,
        env=environment,
        capture_output=True,
        stdin=subprocess.DEVNULL,
    )
    wall_ns = time.perf_counter_ns() - started
    stderr_text = process.stderr.decode(errors="replace")
    phases = json.loads(phase_path.read_text()) if phase_path.is_file() else None
    classification = CLASS_LINE.search(stderr_text)
    return {
        "workload": workload["name"],
        "arm": "traced",
        "index": index,
        "wall_ns": wall_ns,
        "exit": process.returncode,
        "stdout_sha256": digest(process.stdout),
        "stdout_bytes": len(process.stdout),
        "hit": bool(HIT_LINE.search(stderr_text)),
        "classification": classification.group(1) if classification else None,
        "reasons": REASON_LINE.findall(stderr_text),
        "stderr_tail": stderr_text[-300:],
        "output_sha256": output_digests(workdir, workload["outputs"]),
        "phases": phases,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--scratch", type=Path, default=Path(".scratch-econ"))
    parser.add_argument("--native-reps", type=int, default=NATIVE_REPS)
    parser.add_argument("--hit-reps", type=int, default=HIT_REPS)
    arguments = parser.parse_args()

    binary = arguments.binary.resolve()
    if not binary.is_file():
        raise SystemExit(f"no binary at {binary}")

    root = arguments.scratch.resolve() / f"run-{os.getpid()}"
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    payloads = {name: instance(size) for name, size in SIZES.items()}
    census: list[dict] = []
    rows: list[dict] = []

    for workload in WORKLOADS:
        workdir = root / workload["name"] / "work"
        workdir.mkdir(parents=True)
        for size_name in workload["inputs"]:
            (workdir / f"in-{size_name}.bin").write_bytes(payloads[size_name])

        census_cache = root / workload["name"] / "census-cache"
        census_cache.mkdir()
        cold = census_run(binary, workdir, census_cache, workload)
        warm = census_run(binary, workdir, census_cache, workload)
        census.append({"workload": workload["name"], "cold": cold, "warm": warm})

        timing_cache = root / workload["name"] / "timing-cache"
        timing_cache.mkdir()
        phase_path = root / workload["name"] / "phases.json"
        for index in range(arguments.native_reps):
            rows.append(native_run(workdir, workload, index))
        for index in range(arguments.hit_reps + 1):
            rows.append(traced_run(binary, workdir, timing_cache, phase_path, workload, index))

        print(f"measured {workload['name']}", file=sys.stderr)

    record = {
        "study": "TJ-ECON-001",
        "protocol": "research/tj-econ-001/PROTOCOL.md",
        "amendment": "A1",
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
        "workloads": [
            {
                "name": workload["name"],
                "argv": workload["argv"],
                "inputs": workload["inputs"],
                "outputs": workload["outputs"],
            }
            for workload in WORKLOADS
        ],
        "native_reps": arguments.native_reps,
        "hit_reps": arguments.hit_reps,
        "census": census,
        "rows": rows,
    }
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n")
    shutil.rmtree(root, ignore_errors=True)
    print(f"wrote {arguments.out} ({len(rows)} timing rows, {len(census)} census rows)", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
