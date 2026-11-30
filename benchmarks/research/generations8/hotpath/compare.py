#!/usr/bin/env python3
"""Paired A/B comparison of two binaries on warm hits.

The host is a shared 2-vCPU VM, so an absolute median moves by tens of percent between runs. Both
arms are therefore measured in the *same* loop, alternating, on separate cache populations, and the
report gives the paired median ratio as well as each arm's min/median/p95. The `min` is quoted too
because scheduling noise only ever adds time.

Correctness is part of the measurement: every pair must produce identical stdout bytes, so an arm
cannot look faster by doing less.

Usage: compare.py --a /tmp/p8-baseline --b /tmp/p8-optimized --label buffer+startup
"""
import argparse
import hashlib
import json
import os
import statistics
import subprocess
import tempfile
import time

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


def warm(binary, cache, workload):
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    args = [binary, "run", "--reuse", "conditional", "--admission", "always", "--", *workload]
    subprocess.run(args, capture_output=True, env=env, check=True)
    subprocess.run(args, capture_output=True, env=env, check=True)


def timed(binary, cache, workload):
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    started = time.perf_counter_ns()
    proc = subprocess.run(
        [binary, "run", "--reuse", "conditional", "--admission", "always", "--", *workload],
        capture_output=True,
        env=env,
    )
    elapsed = time.perf_counter_ns() - started
    if proc.returncode != 0:
        raise SystemExit(f"{binary} failed: {proc.stderr.decode(errors='replace')[:400]}")
    return elapsed, hashlib.sha256(proc.stdout).hexdigest()


def summarize(samples):
    ordered = sorted(samples)
    return {
        "min_ns": ordered[0],
        "median_ns": int(statistics.median(ordered)),
        "p95_ns": ordered[int(0.95 * (len(ordered) - 1))],
        "max_ns": ordered[-1],
        "n": len(ordered),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--a", required=True)
    parser.add_argument("--b", required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--observations", type=int, default=41)
    args = parser.parse_args()

    workspace = tempfile.mkdtemp(prefix="p8-ab-")
    report = {"label": args.label, "a": args.a, "b": args.b, "workloads": {}}
    for size in (1024 * 1024, 4 * 1024 * 1024):
        path = os.path.join(workspace, f"input-{size}.bin")
        materialize(path, size)
        workload = ["/usr/bin/gzip", "-6", "-c", path]
        cache_a = tempfile.mkdtemp(prefix="p8-a-")
        cache_b = tempfile.mkdtemp(prefix="p8-b-")
        warm(args.a, cache_a, workload)
        warm(args.b, cache_b, workload)
        samples = {"a": [], "b": []}
        ratios = []
        digests = set()
        for index in range(args.observations):
            # Alternate which arm goes first so a slow phase of the machine does not favour one.
            order = [("a", args.a, cache_a), ("b", args.b, cache_b)]
            if index % 2:
                order.reverse()
            pair = {}
            for key, binary, cache in order:
                elapsed, digest = timed(binary, cache, workload)
                samples[key].append(elapsed)
                pair[key] = elapsed
                digests.add(digest)
            ratios.append(pair["a"] / pair["b"])
        name = f"gzip-{size // (1024 * 1024)}MiB"
        report["workloads"][name] = {
            "a": summarize(samples["a"]),
            "b": summarize(samples["b"]),
            "paired_median_ratio_a_over_b": round(statistics.median(ratios), 4),
            "paired_ratio_p10_p90": [
                round(sorted(ratios)[int(0.10 * (len(ratios) - 1))], 4),
                round(sorted(ratios)[int(0.90 * (len(ratios) - 1))], 4),
            ],
            "outputs_identical": len(digests) == 1,
        }
        entry = report["workloads"][name]
        print(
            f"{name:12s} a(min)={entry['a']['min_ns']/1e6:6.3f} b(min)={entry['b']['min_ns']/1e6:6.3f} "
            f"a(med)={entry['a']['median_ns']/1e6:6.3f} b(med)={entry['b']['median_ns']/1e6:6.3f} "
            f"ratio={entry['paired_median_ratio_a_over_b']:.3f} "
            f"identical={entry['outputs_identical']}"
        )
        for cache in (cache_a, cache_b):
            subprocess.run(["rm", "-rf", cache])

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, f"ab-{args.label}.json"), "w") as handle:
        json.dump(report, handle, indent=2)
    subprocess.run(["rm", "-rf", workspace])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
