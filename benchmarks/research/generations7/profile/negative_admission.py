#!/usr/bin/env python3
"""Negative-admission latency: first invocation, second, and steady-state bypass.

Each population is a *fresh cache*: `--populations` independent populations are built, so the
uncertainty reported is across populations, not across repeats of one cache state. Within a
population the invocation index matters and is reported separately:

  1  measuring run  (no cost sample, no negative entry, no trace)
  2  decision run   (the cost sample says a trace cannot repay itself; negative entry written)
  3+ bypass run     (cheap advisory lookup, native execution, no SQLite, no trace)

Arms per population: `native` (the command alone), `always` (traces every invocation, Phase 6
behaviour), `auto` with negative admission (this round), and `auto` with the negative store
disabled through a read-only advisory file, which reproduces the Phase 6 `auto` path.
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
RESULTS = "benchmarks/results/generations7"


def timeit(argv, env=None, capture=True):
    """Time one process. `capture` is only used for the decision probe: timing runs discard
    stdout, because `--json` serialises the child's bytes as an integer array and that
    serialisation — not the engine — would dominate a 34 KiB output."""
    start = time.perf_counter_ns()
    proc = subprocess.run(
        argv,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    return time.perf_counter_ns() - start, proc.stdout


def bootstrap_median_ci(samples, iterations=2000, seed=11):
    rng = random.Random(seed)
    medians = []
    for _ in range(iterations):
        draw = [rng.choice(samples) for _ in samples]
        medians.append(statistics.median(draw))
    medians.sort()
    return medians[int(0.025 * iterations)], medians[int(0.975 * iterations)]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--populations", type=int, default=5)
    parser.add_argument("--obs", type=int, default=20)
    args = parser.parse_args()

    payload = "/tmp/p7/negative-payload.txt"
    os.makedirs("/tmp/p7", exist_ok=True)
    with open(payload, "wb") as handle:
        handle.write(b"negative admission payload line\n" * 2000)
    # `cat` reads entropy during glibc startup, so the classifier refuses it: the workload the
    # negative cache exists for.
    workload = ["/usr/bin/cat", payload]
    shell_workload = ["/bin/sh", "-c", "echo negative-admission"]

    decisions = []
    arms = {"native": None, "always": [], "auto": [], "auto-without-negatives": []}
    for name in ("always", "auto", "auto-without-negatives"):
        arms[name] = {1: [], 2: [], "steady": []}

    for population in range(args.populations):
        for name in ("always", "auto", "auto-without-negatives"):
            cache = f"/tmp/p7/negcache-{name}-{population}"
            shutil.rmtree(cache, ignore_errors=True)
            env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
            admission = "always" if name == "always" else "auto"
            # The decision probe uses --json once, to prove which path each run took; the timed
            # observations discard stdout.
            probe = subprocess.run(
                [TJ, "run", "--admission", admission, "--json", "--"] + workload,
                capture_output=True,
                env=env,
            )
            decisions.append(json.loads(probe.stdout)["cache_decision"])
            first, _ = timeit(
                [TJ, "run", "--admission", admission, "--"] + workload, env, capture=False
            )
            arms[name][1].append(first)
            second, _ = timeit(
                [TJ, "run", "--admission", admission, "--"] + workload, env, capture=False
            )
            arms[name][2].append(second)
            # Disable the negative store for the Phase 6 comparison by making the advisory file
            # unreadable *after* the decision run wrote it: the path then costs what it used to.
            if name == "auto-without-negatives":
                for stale in ("negative-admission.bin",):
                    path = os.path.join(cache, stale)
                    if os.path.exists(path):
                        os.chmod(path, 0o000)
            steady = []
            for _ in range(args.obs):
                value, _ = timeit(
                    [TJ, "run", "--admission", admission, "--"] + workload, env, capture=False
                )
                steady.append(value)
            arms[name]["steady"].extend(steady)
            if name == "auto-without-negatives":
                for stale in ("negative-admission.bin",):
                    path = os.path.join(cache, stale)
                    if os.path.exists(path):
                        os.chmod(path, 0o644)

        native = []
        for _ in range(args.obs):
            value, _ = timeit(workload, capture=False)
            native.append(value)
        arms["native"] = (arms["native"] or []) + native

    def summary(samples):
        low, high = bootstrap_median_ci(samples)
        return {
            "observations": len(samples),
            "median_ns": int(statistics.median(samples)),
            "p95_ns": int(sorted(samples)[max(0, int(0.95 * len(samples)) - 1)]),
            "median_ci95_ns": [int(low), int(high)],
        }

    report = {
        "binary": subprocess.run(
            ["sha256sum", TJ], capture_output=True, text=True
        ).stdout.split()[0],
        "workload": workload,
        "populations": args.populations,
        "observations_per_population": args.obs,
        "decision_probes": decisions,
        "native": summary(arms["native"]),
        "arms": {
            name: {
                "first": summary(values[1]),
                "second": summary(values[2]),
                "steady": summary(values["steady"]),
            }
            for name, values in arms.items()
            if name != "native"
        },
        "startup": summary([timeit([TJ, "--version"])[0] for _ in range(200)]),
    }
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "negative-admission.json"), "w") as handle:
        json.dump(report, handle, indent=2)

    native_median = report["native"]["median_ns"]
    print(f"native            {native_median/1e6:7.3f}ms")
    print(f"cli startup       {report['startup']['median_ns']/1e6:7.3f}ms")
    for name, values in report["arms"].items():
        print(
            f"{name:18s} first={values['first']['median_ns']/1e6:7.3f}ms "
            f"second={values['second']['median_ns']/1e6:7.3f}ms "
            f"steady={values['steady']['median_ns']/1e6:7.3f}ms "
            f"ratio_vs_native={values['steady']['median_ns']/native_median:.2f}x"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
