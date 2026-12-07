#!/usr/bin/env python3
"""P0-F1 §8 measurement: base versus corrected binary, same protocol.

Two workloads:
  filter   /bin/true                      no outputs: isolates hit-path guard cost
  output   p0-driver create_out out.txt   one file output: adds restore and prestate checks

For each binary and workload the script records once, then times 20 warm invocations. It reports
median and p90 wall time, how many warm invocations were actual hits, and the cold time. Nothing is
dropped: a workload that stops being reusable is reported as such.
"""
import argparse
import json
import os
import pathlib
import shutil
import statistics
import subprocess
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
DRIVER_SOURCE = HERE / "p0_driver.c"


def env_for(cache):
    return {
        "PATH": os.environ["PATH"],
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
        "TRACEJIT_CACHE_DIR": str(cache),
    }


def set_umask():
    os.umask(0o022)


def run_once(binary, work, cache, argv):
    started = time.perf_counter()
    completed = subprocess.run(
        [str(binary), "run", "--admission", "always", "--json", "--"] + argv,
        cwd=work,
        env=env_for(cache),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        preexec_fn=set_umask,
    )
    elapsed = time.perf_counter() - started
    try:
        report = json.loads(completed.stdout)
    except Exception:  # noqa: BLE001
        report = {}
    return elapsed, report, completed.returncode


def measure(binary, workload, driver, trials):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"p0-perf-{workload}-"))
    work = root / "work"
    cache = root / "cache"
    work.mkdir()
    cache.mkdir()
    argv = ["/bin/true"] if workload == "filter" else [
        str(driver), "create_out", "out.txt", "payload"
    ]
    cold_once, cold_report, _ = run_once(binary, work, cache, argv)
    times = []
    kinds = []
    for _ in range(trials):
        elapsed, report, _ = run_once(binary, work, cache, argv)
        times.append(elapsed * 1000.0)
        kinds.append(report.get("cache_decision"))
        if workload == "output":
            (work / "out.txt").unlink(missing_ok=True)
    ordered = sorted(times)
    return {
        "workload": workload,
        "cold_ms": round(cold_once * 1000.0, 3),
        "cold_classification": cold_report.get("classification"),
        "warm_median_ms": round(statistics.median(times), 3),
        "warm_p90_ms": round(ordered[min(len(ordered) - 1, int(len(ordered) * 0.9))], 3),
        "hits": sum(1 for kind in kinds if kind == "Reused"),
        "warm_requests": len(kinds),
        "decisions": kinds,
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", required=True)
    parser.add_argument("--corrected", required=True)
    parser.add_argument("--trials", type=int, default=20)
    parser.add_argument("--out")
    arguments = parser.parse_args()

    directory = pathlib.Path(tempfile.mkdtemp(prefix="p0-driver-"))
    driver = directory / "p0-driver"
    subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                    str(DRIVER_SOURCE), "-o", str(driver)], check=True)

    results = {}
    for label, binary in (("base", arguments.base), ("corrected", arguments.corrected)):
        results[label] = {}
        for workload in ("filter", "output"):
            measurement = measure(pathlib.Path(binary), workload, driver, arguments.trials)
            results[label][workload] = measurement
            print(f"{label:9} {workload:6} cold={measurement['cold_ms']:7.3f} ms "
                  f"median={measurement['warm_median_ms']:7.3f} ms "
                  f"p90={measurement['warm_p90_ms']:7.3f} ms "
                  f"hits={measurement['hits']}/{measurement['warm_requests']}")
    if arguments.out:
        pathlib.Path(arguments.out).write_text(json.dumps(results, indent=1, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
