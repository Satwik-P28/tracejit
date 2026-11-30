#!/usr/bin/env python3
"""Sequence-level admission: median is not the question, the tail is.

A mixed sequence of `--invocations` commands: mostly an ineligible `cat` (glibc reads entropy at
startup, so the classifier refuses it) plus a periodic eligible `gzip`, which is what a real shell
session looks like. Three arms:

  always          trace every invocation (the historical default)
  auto-fixed16    economic admission with the Phase 7 fixed 1-in-16 retrace
  auto-backoff    economic admission with the doubling retrace interval

Every invocation is timed end to end. The report keeps p50/p95/p99/max and the total sequence cost,
because a policy that is fast at the median can still lose the sequence on its retrace spikes.
"""
import argparse
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time

TJ = os.environ.get("TRACEJIT_BINARY") or os.path.abspath("target/release/tracejit")
RESULTS = "benchmarks/results/generations8"


def materialize(path, size):
    with open(path, "wb") as handle:
        handle.write(bytes(range(256)) * (size // 256 + 1))


def percentile(values, fraction):
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(fraction * (len(ordered) - 1)))]


def run_sequence(arm, invocations, work):
    cache = tempfile.mkdtemp(prefix=f"p8-tail-{arm}-")
    extra = []
    if arm == "auto-fixed16":
        extra = ["--admission", "auto"]
    elif arm == "auto-backoff":
        extra = ["--admission", "auto"]
    elif arm == "always":
        extra = ["--admission", "always"]
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    if arm == "auto-fixed16":
        env["TRACEJIT_NEGATIVE_EXPLORE"] = "16"

    samples = []
    spikes = 0
    for index in range(invocations):
        # Four ineligible invocations to one eligible one.
        if index % 5 == 4:
            command = ["/usr/bin/gzip", "-6", "-c", os.path.join(work, "payload.bin")]
        else:
            command = ["/usr/bin/cat", os.path.join(work, "small.txt")]
        started = time.perf_counter_ns()
        proc = subprocess.run(
            [TJ, "run", "--reuse", "conditional", *extra, "--", *command],
            capture_output=True,
            env=env,
        )
        elapsed = time.perf_counter_ns() - started
        if proc.returncode != 0:
            raise SystemExit(f"{arm}: command failed: {proc.stderr.decode(errors='replace')[:300]}")
        samples.append(elapsed)
        if elapsed > 8_000_000:
            spikes += 1
    shutil.rmtree(cache, ignore_errors=True)
    total = sum(samples)
    return {
        "invocations": invocations,
        "p50_ns": percentile(samples, 0.50),
        "p90_ns": percentile(samples, 0.90),
        "p95_ns": percentile(samples, 0.95),
        "p99_ns": percentile(samples, 0.99),
        "max_ns": max(samples),
        "total_ns": total,
        "mean_ns": int(total / len(samples)),
        "spikes_over_8ms": spikes,
        "retrace_rate": round(spikes / invocations, 4),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--invocations", type=int, default=400)
    parser.add_argument("--repeats", type=int, default=3)
    args = parser.parse_args()

    work = tempfile.mkdtemp(prefix="p8-tail-work-")
    materialize(os.path.join(work, "payload.bin"), 256 * 1024)
    with open(os.path.join(work, "small.txt"), "wb") as handle:
        handle.write(b"sequence workload\n")

    report = {"invocations": args.invocations, "repeats": args.repeats, "arms": {}}
    for arm in ("always", "auto-fixed16", "auto-backoff"):
        runs = [run_sequence(arm, args.invocations, work) for _ in range(args.repeats)]
        report["arms"][arm] = {
            key: int(statistics.median([run[key] for run in runs]))
            for key in ("p50_ns", "p90_ns", "p95_ns", "p99_ns", "max_ns", "total_ns", "mean_ns")
        }
        report["arms"][arm]["spikes_over_8ms"] = int(statistics.median([run["spikes_over_8ms"] for run in runs]))
        report["arms"][arm]["retrace_rate"] = max(run["retrace_rate"] for run in runs)
        entry = report["arms"][arm]
        print(
            f"{arm:14s} p50={entry['p50_ns']/1e6:6.3f} p95={entry['p95_ns']/1e6:6.3f} "
            f"p99={entry['p99_ns']/1e6:6.3f} max={entry['max_ns']/1e6:7.2f} "
            f"total={entry['total_ns']/1e9:6.2f}s"
        )
    shutil.rmtree(work, ignore_errors=True)
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "admission-tail.json"), "w") as handle:
        json.dump(report, handle, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
