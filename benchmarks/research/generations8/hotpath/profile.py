#!/usr/bin/env python3
"""Warm-hit profile: where the time and the obligations actually go.

`perf` and `strace` are absent on this host, so the engine instruments itself. Phases come from
`TRACEJIT_PHASE_TIMING`, obligation counts from `TRACEJIT_GUARD_PROFILE` (stat/open/content/
readlink calls, bytes hashed, guards per kind, distinct paths per kind). Wall time is measured with
`perf_counter_ns` around a plain `run`, never around `--json`, because serialising the child's bytes
would measure serde.

Usage: profile.py --label baseline --observations 15
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TJ = os.environ.get("TRACEJIT_BINARY") or os.path.abspath("target/release/tracejit")
RESULTS = "benchmarks/results/generations8"


def materialize(path, size):
    with open(path, "wb") as handle:
        block = bytes(range(256)) * 4
        written = 0
        index = 0
        while written < size:
            payload = bytes([index % 256]) + block
            handle.write(payload[: min(len(payload), size - written)])
            written += len(payload)
            index += 1


def run_plain(cache, workload):
    """A run with no instrumentation at all: the number a user experiences."""
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    started = time.perf_counter_ns()
    proc = subprocess.run(
        [TJ, "run", "--reuse", "conditional", "--admission", "always", "--", *workload],
        # Piped and discarded: the bytes must be consumed, but `--json` (which would serialise them
        # as an integer array) must not be, because that measures serde instead of the engine.
        capture_output=True,
        env=env,
    )
    return time.perf_counter_ns() - started, proc


def run(cache, workload, phase_path=None, capture=True):
    # The instrumentation variables are part of the *child's* environment, so they are part of the
    # execution identity. Every run in a population must carry the same ones, or the warm-up
    # records a different identity than the runs that are supposed to hit them.
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    env["TRACEJIT_PHASE_TIMING"] = "1"
    env["TRACEJIT_GUARD_PROFILE"] = "1"
    if phase_path:
        env["TRACEJIT_PHASE_TIMING_PATH"] = phase_path
    started = time.perf_counter_ns()
    proc = subprocess.run(
        [TJ, "run", "--reuse", "conditional", "--admission", "always", "--", *workload],
        capture_output=capture,
        env=env,
    )
    elapsed = time.perf_counter_ns() - started
    return elapsed, proc


def measure(name, workload, observations):
    cache = tempfile.mkdtemp(prefix=f"p8-{name}-")
    directory = tempfile.mkdtemp(prefix="p8-phases-")
    # One phase path for every run in the population: the variable's *value* is part of the
    # child's environment, and therefore of the execution identity. A path that changed per run
    # would make each hit a different identity and turn the measurement into a miss study.
    warm_phase = os.path.join(directory, "phase.json")
    # Two warm runs: the first traces and stores, the second proves the record is usable.
    run(cache, workload, warm_phase, capture=False)
    run(cache, workload, warm_phase, capture=False)

    wall = []
    phases = []
    for _ in range(observations):
        phase_path = warm_phase
        elapsed, proc = run(cache, workload, phase_path, capture=False)
        if proc.returncode != 0:
            raise SystemExit(f"{name}: hit failed with {proc.returncode}")
        wall.append(elapsed)
        with open(phase_path) as handle:
            phases.append(json.load(handle))
    shutil.rmtree(cache, ignore_errors=True)
    shutil.rmtree(directory, ignore_errors=True)

    # End-to-end, uninstrumented: separate cache population because every run of this arm must
    # carry the same (empty) instrumentation environment.
    plain_cache = tempfile.mkdtemp(prefix=f"p8-plain-{name}-")
    run_plain(plain_cache, workload)
    run_plain(plain_cache, workload)
    plain = []
    for _ in range(observations):
        elapsed, proc = run_plain(plain_cache, workload)
        if proc.returncode != 0:
            raise SystemExit(f"{name}: plain hit failed with {proc.returncode}")
        plain.append(elapsed)
    shutil.rmtree(plain_cache, ignore_errors=True)

    def median(values):
        return int(statistics.median(values)) if values else 0

    keys = [key for key in phases[0] if key.endswith("_ns")]
    summary = {
        "workload": workload,
        "observations": observations,
        "wall_ns": {"median": median(wall), "min": min(wall), "max": max(wall)},
        "plain_wall_ns": {
            "median": median(plain),
            "p95": sorted(plain)[int(0.95 * (len(plain) - 1))],
            "min": min(plain),
            "max": max(plain),
        },
        "phases_ns": {key: median([phase.get(key, 0) for phase in phases]) for key in keys},
    }
    profiles = [phase["guard_profile"] for phase in phases if phase.get("guard_profile")]
    if profiles:
        passes = profiles[0]["passes"]
        summary["guards"] = {
            "passes": len(passes),
            "guards_interpreted": sum(
                sum(p.get(key, 0) for key in p if key.endswith("_calls")) for p in passes
            ),
            "stat_calls": median([sum(p["stat_calls"] for p in profile["passes"]) for profile in profiles]),
            "open_calls": median([sum(p["open_calls"] for p in profile["passes"]) for profile in profiles]),
            "content_calls": median(
                [sum(p["content_calls"] for p in profile["passes"]) for profile in profiles]
            ),
            "read_syscalls": median(
                [sum(p["read_syscalls"] for p in profile["passes"]) for profile in profiles]
            ),
            "bytes_hashed": median(
                [sum(p["bytes_hashed"] for p in profile["passes"]) for profile in profiles]
            ),
            "guards_by_kind": profiles[0]["guards_by_kind"],
            "unique_paths_by_kind": profiles[0]["unique_paths_by_kind"],
            "pass_ns": median([sum(p["total_ns"] for p in profile["passes"]) for profile in profiles]),
        }
        attributed = sum(
            profiles[0]["passes"][0].get(key, 0)
            for key in ("stat_ns", "open_ns", "content_ns", "readlink_ns", "access_ns")
        )
        summary["guards"]["attributed_ns"] = attributed
        summary["guards"]["other_ns"] = profiles[0]["passes"][0].get("other_ns", 0)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--label", default="baseline")
    parser.add_argument("--observations", type=int, default=15)
    args = parser.parse_args()

    workspace = tempfile.mkdtemp(prefix="p8-corpus-")
    corpus = {}
    for size in (1024 * 1024, 4 * 1024 * 1024):
        path = os.path.join(workspace, f"input-{size}.bin")
        materialize(path, size)
        corpus[size] = path

    results = {"label": args.label, "binary": TJ, "workloads": {}}
    for size, path in corpus.items():
        name = f"gzip-{size // (1024 * 1024)}MiB"
        results["workloads"][name] = measure(
            name, ["/usr/bin/gzip", "-6", "-c", path], args.observations
        )
        workload = results["workloads"][name]
        print(
            f"{name:14s} plain={workload['plain_wall_ns']['median']/1e6:6.3f}ms "
            f"instrumented={workload['wall_ns']['median']/1e6:6.3f}ms "
            f"guards={workload['guards']['pass_ns']/1e6:5.3f}ms "
            f"content={workload['guards']['content_calls']} calls "
            f"{workload['guards']['bytes_hashed']/1024:.0f}KiB hashed"
        )
    shutil.rmtree(workspace, ignore_errors=True)

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, f"hotpath-{args.label}.json"), "w") as handle:
        json.dump(results, handle, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
