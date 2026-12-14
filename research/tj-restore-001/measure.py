#!/usr/bin/env python3
"""TJ-RESTORE-001: measure the opt-in restore elision on one live session.

Two arms on the same host, the same release binary, the same workload and the same fixed
environment:

  off  `tracejit run --admission always -- <workload> input.bin output.bin`
  on   the same command with `--elide-identical-restore`

Every arm gets a fresh cache and a fresh workspace. Each arm runs one cold invocation and then
`HITS` hits with the destination left exactly where the previous invocation published it, which is
the benign repeated-run regime TJ-EXP-002 measured. Four sessions are run in the order
off, on, on, off so a drift in the host shows up as a sign change between the two orderings.

The elision's own work (the comparison read, the digest, the timestamp re-application) happens
inside `Cache::restore_outputs`, which is the region `cas_restore_ns` times. No phase boundary
moved: the numbers below are the same two quantities TJ-EXP-002 reported.

Usage: python3 research/tj-restore-001/measure.py [--hits N] [--output FILE]
Writes research/tj-restore-001/session.json and prints a summary.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SOURCE = Path(__file__).resolve().parent / "workload.c"
BINARY = ROOT / "target" / "release" / "tracejit"
SESSION_ROOT = ROOT / ".tjrestore001"
BLOCKS = 256
BUFFER = 65536
OUTPUT_SIZE = BLOCKS * BUFFER


def build_workload(destination: Path) -> None:
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(SOURCE), "-o", str(destination)],
        check=True,
    )


def session_environment(cache: Path, phase: Path) -> dict[str, str]:
    """The same six-entry environment TJ-EXP-002 used, plus the tcache knob: seven in total."""
    return {
        "HOME": os.environ.get("HOME", "/root"),
        "LC_ALL": "C",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TRACEJIT_CACHE_DIR": str(cache),
        "TRACEJIT_PHASE_TIMING": "1",
        "TRACEJIT_PHASE_TIMING_PATH": str(phase),
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
    }


def invoke(work: Path, workload: Path, extra: list[str], env: dict[str, str]) -> dict:
    command = [str(BINARY), "run", "--admission", "always", "--json", *extra, "--",
               str(workload), "input.bin", "output.bin"]
    started = time.monotonic()
    completed = subprocess.run(
        command,
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    wall_ns = int((time.monotonic() - started) * 1e9)
    if completed.returncode != 0:
        raise RuntimeError(
            f"{' '.join(command)} exited {completed.returncode}: "
            f"{completed.stderr.decode(errors='replace')}"
        )
    report = json.loads(completed.stdout)
    return {"report": report, "wall_ns": wall_ns}


def inode_of(path: Path) -> int:
    return path.stat().st_ino


def run_session(name: str, elide: bool, hits: int, workload: Path, input_bytes: bytes) -> dict:
    root = SESSION_ROOT / name
    if root.exists():
        shutil.rmtree(root)
    work = root / "work"
    cache = root / "cache"
    work.mkdir(parents=True)
    cache.mkdir(parents=True)
    (work / "input.bin").write_bytes(input_bytes)
    output = work / "output.bin"
    phase = root / "phases.json"
    env = session_environment(cache, phase)
    extra = ["--elide-identical-restore"] if elide else []

    cold = invoke(work, workload, extra, env)
    if cold["report"]["kind"] != "Executed":
        raise RuntimeError(f"{name}: the cold run was not executed: {cold['report']}")
    expected = hashlib.sha256(input_bytes * BLOCKS).hexdigest()
    if hashlib.sha256(output.read_bytes()).hexdigest() != expected:
        raise RuntimeError(f"{name}: the cold output is not the expected bytes")

    samples = []
    for index in range(hits):
        before_inode = inode_of(output)
        result = invoke(work, workload, extra, env)
        if result["report"]["kind"] != "Reused":
            raise RuntimeError(f"{name}: hit {index} was not reused: {result['report']}")
        phases = json.loads(phase.read_text())
        if hashlib.sha256(output.read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"{name}: hit {index} left the wrong output bytes")
        samples.append(
            {
                "runtime_ns": result["report"]["runtime_ns"],
                "wall_ns": result["wall_ns"],
                "cas_restore_ns": phases["cas_restore_ns"],
                "guard_validation_ns": phases["guard_validation_ns"],
                "elided_outputs": phases.get("elided_outputs", 0),
                "inode_preserved": inode_of(output) == before_inode,
            }
        )
    return {
        "name": name,
        "elide": elide,
        "cold_runtime_ns": cold["report"]["runtime_ns"],
        "expected_output_sha256": expected,
        "samples": samples,
    }


def summarise(samples: list[dict]) -> dict:
    runtimes = [s["runtime_ns"] for s in samples]
    restores = [s["cas_restore_ns"] for s in samples]
    shares = [s["cas_restore_ns"] / s["runtime_ns"] for s in samples]
    walls = [s["wall_ns"] for s in samples]

    def block(values: list[float]) -> dict:
        return {
            "n": len(values),
            "median": statistics.median(values),
            "min": min(values),
            "max": max(values),
            "cv": statistics.stdev(values) / statistics.mean(values) if len(values) > 1 else 0.0,
        }

    return {
        "runtime_ns": block(runtimes),
        "cas_restore_ns": block(restores),
        "restore_share": block(shares),
        "wall_ns": block(walls),
        "elided_outputs": sorted({s["elided_outputs"] for s in samples}),
        "inodes_preserved": sum(1 for s in samples if s["inode_preserved"]),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--hits", type=int, default=25)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "session.json")
    args = parser.parse_args()

    if not BINARY.is_file():
        print(f"missing release binary {BINARY}; run `cargo build --release --workspace`", file=sys.stderr)
        return 2
    SESSION_ROOT.mkdir(exist_ok=True)
    workload = SESSION_ROOT / "workload"
    build_workload(workload)
    input_bytes = bytes((index * 7 + 11) % 251 for index in range(BUFFER))

    order = [("off-1", False), ("on-1", True), ("on-2", True), ("off-2", False)]
    sessions = []
    started = time.time()
    for name, elide in order:
        session = run_session(name, elide, args.hits, workload, input_bytes)
        session["summary"] = summarise(session["samples"])
        sessions.append(session)
        summary = session["summary"]
        print(
            f"{name:6s} elide={elide!s:5s} hits={summary['runtime_ns']['n']:3d} "
            f"median={summary['runtime_ns']['median'] / 1e6:8.3f} ms "
            f"restore={summary['cas_restore_ns']['median'] / 1e6:8.3f} ms "
            f"share={summary['restore_share']['median']:.4f} "
            f"elided={summary['elided_outputs']} "
            f"inode-preserved={summary['inodes_preserved']}/{summary['runtime_ns']['n']}",
            flush=True,
        )
    elapsed = time.time() - started

    arms = {}
    for arm, expected_elide in (("off", False), ("on", True)):
        members = [s for s in sessions if s["elide"] is expected_elide]
        pooled = [sample for s in members for sample in s["samples"]]
        arms[arm] = {
            "sessions": [s["name"] for s in members],
            "pooled": summarise(pooled),
            "session_medians": {
                "runtime_ns": [s["summary"]["runtime_ns"]["median"] for s in members],
                "cas_restore_ns": [s["summary"]["cas_restore_ns"]["median"] for s in members],
                "restore_share": [s["summary"]["restore_share"]["median"] for s in members],
            },
        }

    pairs = []
    for first, second in (("off-1", "on-1"), ("on-2", "off-2")):
        left = next(s for s in sessions if s["name"] == first)["summary"]
        right = next(s for s in sessions if s["name"] == second)["summary"]
        pairs.append(
            {
                "earlier": first,
                "later": second,
                "runtime_median_ms": [left["runtime_ns"]["median"] / 1e6, right["runtime_ns"]["median"] / 1e6],
                "restore_share": [left["restore_share"]["median"], right["restore_share"]["median"]],
            }
        )

    payload = {
        "generated_unix_s": int(time.time()),
        "session_wall_s": elapsed,
        "host": platform.node(),
        "kernel": platform.release(),
        "python": platform.python_version(),
        "binary": str(BINARY),
        "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
        "hits_per_session": args.hits,
        "order": [name for name, _ in order],
        "output_bytes": OUTPUT_SIZE,
        "sessions": sessions,
        "arms": arms,
        "pairs": pairs,
    }
    args.output.write_text(json.dumps(payload, indent=2) + "\n")
    print(f"wrote {args.output} in {elapsed:.1f} s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
