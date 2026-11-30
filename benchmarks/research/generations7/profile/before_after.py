#!/usr/bin/env python3
"""Phase 6 vs Phase 7, same workload, same host, independent cache populations.

Arms:
  native          the command alone
  p6-always       b866c64 binary, `--admission always` (trace every invocation)
  p6-auto         b866c64 binary, `--admission auto`
  p7-always       current binary, `--admission always`
  p7-auto         current binary, `--admission auto` (negative admission enabled)

Timed runs discard stdout: `--json` serialises a child's output as an integer array, which would
measure serde rather than the engine. Decisions are probed separately with `--json` so every arm
proves which path it took.
"""
import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import time

P7 = os.path.abspath("target/release/tracejit")
P6 = os.path.abspath("/tmp/p7/base/target/release/tracejit")
RESULTS = "benchmarks/results/generations7"


def timeit(argv, env=None):
    start = time.perf_counter_ns()
    subprocess.run(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    return time.perf_counter_ns() - start


def bootstrap(samples, iterations=2000, seed=13):
    rng = random.Random(seed)
    medians = sorted(
        statistics.median([rng.choice(samples) for _ in samples]) for _ in range(iterations)
    )
    return medians[int(0.025 * iterations)], medians[int(0.975 * iterations)]


def summary(samples):
    low, high = bootstrap(samples)
    return {
        "observations": len(samples),
        "median_ns": int(statistics.median(samples)),
        "p95_ns": int(sorted(samples)[max(0, int(0.95 * len(samples)) - 1)]),
        "median_ci95_ns": [int(low), int(high)],
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--populations", type=int, default=5)
    parser.add_argument("--obs", type=int, default=12)
    args = parser.parse_args()

    os.makedirs("/tmp/p7", exist_ok=True)
    payload = "/tmp/p7/before-after-payload.txt"
    with open(payload, "wb") as handle:
        handle.write(b"before after payload line\n" * 2000)
    workload = ["/usr/bin/cat", payload]

    arms = {
        "native": None,
        "p6-always": (P6, "always"),
        "p6-auto": (P6, "auto"),
        "p7-always": (P7, "always"),
        "p7-auto": (P7, "auto"),
    }
    measured = {name: {"first": [], "second": [], "steady": []} for name in arms if name != "native"}
    decisions = []
    native = []

    for population in range(args.populations):
        for name, spec in arms.items():
            if name == "native":
                continue
            binary, admission = spec
            cache = f"/tmp/p7/ba-{name}-{population}"
            shutil.rmtree(cache, ignore_errors=True)
            env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
            argv = [binary, "run", "--admission", admission, "--"] + workload
            probe = subprocess.run(
                [binary, "run", "--admission", admission, "--json", "--"] + workload,
                capture_output=True,
                env=env,
            )
            decisions.append(
                {
                    "arm": name,
                    "population": population,
                    "decision": json.loads(probe.stdout)["cache_decision"]
                    if probe.stdout
                    else None,
                }
            )
            measured[name]["first"].append(timeit(argv, env))
            measured[name]["second"].append(timeit(argv, env))
            for _ in range(args.obs):
                measured[name]["steady"].append(timeit(argv, env))
        for _ in range(args.obs):
            native.append(timeit(workload))

    report = {
        "binaries": {
            "p7": subprocess.run(["sha256sum", P7], capture_output=True, text=True).stdout.split()[0],
            "p6": subprocess.run(["sha256sum", P6], capture_output=True, text=True).stdout.split()[0],
        },
        "workload": workload,
        "populations": args.populations,
        "observations_per_population": args.obs,
        "native": summary(native),
        "arms": {},
        "decisions": decisions,
    }
    for name in measured:
        report["arms"][name] = {
            "first": summary(measured[name]["first"]),
            "second": summary(measured[name]["second"]),
            "steady": summary(measured[name]["steady"]),
        }
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "before-after.json"), "w") as handle:
        json.dump(report, handle, indent=2)

    base = report["native"]["median_ns"]
    print(f"native    {base/1e6:7.3f}ms")
    for name, values in report["arms"].items():
        print(
            f"{name:10s} first={values['first']['median_ns']/1e6:7.3f}ms "
            f"second={values['second']['median_ns']/1e6:7.3f}ms "
            f"steady={values['steady']['median_ns']/1e6:7.3f}ms "
            f"({values['steady']['median_ns']/base:.2f}x native) "
            f"CI={[round(v/1e6,3) for v in values['steady']['median_ci95_ns']]}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
