#!/usr/bin/env python3
"""Warm-hit latency of the real Rust engine, measured against native execution.

Design: for each workload, build one cache and confirm a `Reused` decision. Then take
`--obs` paired observations in randomized order, alternating native and TraceJIT in the same
process, so drift affects both arms. Reports median, p95, and a bootstrap CI on the ratio.

Nothing here is a claim about work equality beyond what the workloads do: the reuse arm
restores recorded outputs instead of recomputing them.
"""
import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import time

TJ = os.path.abspath("target/release/tracejit")


def prepare(workload, cache):
    shutil.rmtree(cache, ignore_errors=True)
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    subprocess.run([TJ, "run", "--json", "--"] + workload, capture_output=True, env=env)
    proc = subprocess.run([TJ, "run", "--json", "--"] + workload, capture_output=True, env=env)
    report = json.loads(proc.stdout.decode())
    return report.get("cache_decision"), report.get("classification")


def timeit(argv, env=None):
    start = time.perf_counter_ns()
    subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    return time.perf_counter_ns() - start


def bootstrap_ratio(native, warm, samples=2000, seed=7):
    rng = random.Random(seed)
    ratios = []
    for _ in range(samples):
        a = [rng.choice(native) for _ in native]
        b = [rng.choice(warm) for _ in warm]
        ratios.append(statistics.median(b) / statistics.median(a))
    ratios.sort()
    return ratios[int(0.025 * samples)], ratios[int(0.975 * samples)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--obs", type=int, default=30)
    args = parser.parse_args()
    with open("/tmp/p6/big.txt", "wb") as handle:
        handle.write(b"tracejit phase six payload\n" * 3000)
    workloads = {
        "denied-create": [os.path.abspath(".tmp6/probe"), "/tmp/fac/a/ro/f.bin"],
        "gzip-64k": ["/usr/bin/gzip", "-6", "-c", "/tmp/p6/big.txt"],
        "cat-64k": ["/usr/bin/cat", "/tmp/p6/big.txt"],
    }
    results = {}
    for name, argv in workloads.items():
        cache = f"/tmp/p6/cache-{name}"
        decision, classification = prepare(argv, cache)
        env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
        native, warm, order = [], [], []
        for i in range(args.obs):
            if random.random() < 0.5:
                native.append(timeit(argv))
                warm.append(timeit([TJ, "run", "--"] + argv, env))
                order.append("NW")
            else:
                warm.append(timeit([TJ, "run", "--"] + argv, env))
                native.append(timeit(argv))
                order.append("WN")
        low, high = bootstrap_ratio(native, warm)
        results[name] = {
            "warm_decision": decision,
            "classification": classification,
            "observations": args.obs,
            "native_ns": {
                "median": int(statistics.median(native)),
                "p95": int(sorted(native)[int(0.95 * len(native)) - 1]),
            },
            "warm_ns": {
                "median": int(statistics.median(warm)),
                "p95": int(sorted(warm)[int(0.95 * len(warm)) - 1]),
            },
            "ratio_warm_over_native": round(statistics.median(warm) / statistics.median(native), 3),
            "ratio_ci95": [round(low, 3), round(high, 3)],
            "order": "".join(order),
        }
        print(
            f"{name:14s} {decision:10s} native={results[name]['native_ns']['median']/1e6:.2f}ms "
            f"warm={results[name]['warm_ns']['median']/1e6:.2f}ms "
            f"ratio={results[name]['ratio_warm_over_native']} CI={results[name]['ratio_ci95']}"
        )
    startup = [timeit([TJ, "--version"]) for _ in range(200)]
    results["cli_startup_ns"] = {
        "median": int(statistics.median(startup)),
        "observations": len(startup),
    }
    print(f"cli startup median={statistics.median(startup)/1e6:.2f}ms")
    os.makedirs("benchmarks/results/generations6", exist_ok=True)
    with open("benchmarks/results/generations6/warm-hit-latency.json", "w") as handle:
        json.dump(
            {
                "binary": subprocess.run(
                    ["sha256sum", TJ], capture_output=True, text=True
                ).stdout.split()[0],
                "timer": "time.perf_counter_ns around subprocess.run",
                "results": results,
            },
            handle,
            indent=2,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
