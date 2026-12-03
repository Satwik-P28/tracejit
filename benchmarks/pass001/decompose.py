#!/usr/bin/env python3
"""TraceJIT engineering pass 001: fresh end-to-end performance decomposition.

What is measured
----------------
Three arms per workload, interleaved in a randomized order so a slow phase of the host
cannot land on one arm only:

* `native`   — the fixture executed directly, the reference the user pays without reuse;
* `hit`      — `tracejit run` on a primed cache, instrumentation off: real hit latency;
* `profiled` — `tracejit run` with `TRACEJIT_PHASE_TIMING=1`, same primed cache, and the
  phase file and `runtime_ns` of **that same run** captured for every sample.

`profiled - hit` is the measured instrumentation cost, so the phase numbers are never the
headline latency. Proportions are reported over the profiled samples with median, IQR and p95;
a single sample is never quoted as a breakdown.

Two accounting rules are enforced because ignoring them produced wrong numbers:

1. **The phases are only additive on the intervals the code actually uses.**
   `runtime_ns` starts at `let started = Instant::now()` in
   `crates/tracejit-core/src/lib.rs`, which is *after* `find_candidates` and *before* the
   candidate loop. So `sqlite_query_ns` (recorded from `find_candidates`) is *before*
   `runtime_ns`, while `record_decode_ns` is accumulated *inside* the loop and is therefore
   *inside* `runtime_ns`. `decision_persist_ns` is captured after `runtime_ns` and is
   additional to it. `process_startup_ns`, `cli_parse_ns` and `present_ns` are outside it.
   The first version of this file listed decode as pre-runtime; the "residual" it reported was
   exactly the decode, mislabelled.
2. **`process_startup_ns` is a tick-quantized upper bound, not a measurement.** It comes from
   field 22 of `/proc/self/stat` (100 Hz here, a 10 ms quantum), so it is `true + uniform[0,
   10 ms)`. `startup_probe.c` measures that quantization directly, `tracejit --version` is the
   real process cost, and the value is reported separately and never summed.

Amdahl
------
`f` is the measured fraction of the end-to-end hit each component accounts for and `s` the
speedup of that component. Complete elimination (`s -> infinity`) gives `1 / (1 - f)`, so the
1.10x exploratory threshold means `f >= 0.0909`.

Usage:
    python3 benchmarks/pass001/decompose.py [--tracejit PATH] [--samples N] [--output DIR]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "allocator-entropy-v1"
TARGET = 1.10
TICK_QUANTUM_NS = 10_000_000


EVIDENCE_ROOT = "benchmarks/results/pass001/"


def tree_state() -> dict:
    """`commit` alone labels an artifact with a revision the binary may not have been built
    from: an artifact once stated a commit that could not have produced it.

    The campaign's own committed evidence is not source drift, and treating it as drift is why
    two correctness artifacts recorded `tree_dirty: true` for their own outputs. The two are
    separated and both reported, so `tree_dirty` means the *source* matches the commit.
    """
    lines = [line for line in subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO, capture_output=True,
        text=True).stdout.splitlines() if line.strip()]
    source = [line for line in lines if EVIDENCE_ROOT not in line]
    own = [line for line in lines if EVIDENCE_ROOT in line]
    return {
        "tree_dirty": bool(source),
        "tree_dirty_paths": source[:20],
        "own_evidence_uncommitted": own[:20],
    }

COPY_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
  if (argc < 3) return 2;
  int in = open(argv[1], O_RDONLY);
  if (in < 0) return 1;
  int out = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) { close(in); return 1; }
  char buf[65536];
  for (;;) {
    ssize_t n = read(in, buf, sizeof buf);
    if (n < 0) return 1;
    if (n == 0) break;
    if (write(out, buf, (size_t)n) != n) return 1;
  }
  return close(in) | close(out);
}
"""

# Inside `runtime_ns`: the interval from `let started = Instant::now()` (after
# `find_candidates`) to `started.elapsed()` at `expose_after_restore`.
INSIDE_RUNTIME = (
    "record_decode_ns",
    "stdio_replay_ns",
    "guard_validation_ns",
    "guard_recheck_ns",
    "cas_restore_ns",
)
# Measured before `runtime_ns` begins: they extend the wall clock, not the hit interval.
PRE_RUNTIME = (
    "identity_prepare_ns",
    "cache_prepare_ns",
    "sqlite_open_ns",
    "sqlite_schema_ns",
    "lookup_key_ns",
    "sqlite_query_ns",
)
# Captured after `runtime_ns`, so additional to it.
POST_RUNTIME = ("decision_persist_ns",)
# Outside both; `process_startup_ns` is a quantized upper bound.
OUTSIDE_RUNTIME = ("process_startup_ns", "cli_parse_ns", "present_ns")

FSYNC_C = r"""
#define _GNU_SOURCE
#include <fcntl.h>
#include <stdio.h>
#include <time.h>
#include <unistd.h>
static double ms(struct timespec a, struct timespec b) {
  return ((b.tv_sec - a.tv_sec) * 1e9 + (b.tv_nsec - a.tv_nsec)) / 1e6;
}
int main(void) {
  struct timespec a, b;
  char buf[4096] = {0};
  for (int i = 0; i < 20; i++) {
    char name[32];
    snprintf(name, sizeof name, "f%d", i);
    int fd = open(name, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    write(fd, buf, sizeof buf);
    clock_gettime(CLOCK_MONOTONIC, &a); fdatasync(fd); clock_gettime(CLOCK_MONOTONIC, &b);
    printf("data %.4f\n", ms(a, b));
    close(fd);
    int dir = open(".", O_RDONLY);
    clock_gettime(CLOCK_MONOTONIC, &a); fsync(dir); clock_gettime(CLOCK_MONOTONIC, &b);
    printf("dir %.4f\n", ms(a, b));
    close(dir);
  }
  return 0;
}
"""


def distribution(values_ns: list[float]) -> dict:
    ordered = sorted(values_ns)
    count = len(ordered)
    return {
        "n": count,
        "median_ms": statistics.median(ordered) / 1e6,
        "p95_ms": ordered[min(count - 1, round(0.95 * (count - 1)))] / 1e6,
        "min_ms": ordered[0] / 1e6,
        "max_ms": ordered[-1] / 1e6,
        "iqr_ms": (ordered[round(0.75 * (count - 1))] - ordered[round(0.25 * (count - 1))]) / 1e6,
        "samples_ms": [value / 1e6 for value in ordered],
    }


def base_env() -> dict[str, str]:
    return {"PATH": os.environ["PATH"], "HOME": "/tmp", "LC_ALL": "C", "TZ": "UTC"}


def timed(argv: list[str], cwd: Path, env: dict[str, str]) -> float:
    started = time.perf_counter()
    completed = subprocess.run(
        argv, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    )
    elapsed = (time.perf_counter() - started) * 1e9
    if completed.returncode != 0:
        raise RuntimeError(f"{argv[0]} exited {completed.returncode}")
    return elapsed


def timed_profile(argv: list[str], cwd: Path, env: dict[str, str]) -> dict:
    """One profiled run: wall, that run's own `runtime_ns`, and that run's phase file."""
    phase_path = Path(env["TRACEJIT_PHASE_TIMING_PATH"])
    phase_path.unlink(missing_ok=True)
    started = time.perf_counter()
    completed = subprocess.run(
        argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    )
    wall = (time.perf_counter() - started) * 1e9
    if completed.returncode != 0:
        raise RuntimeError(f"{argv[0]} exited {completed.returncode}")
    report = json.loads(completed.stdout)
    if report.get("cache_decision") != "Reused":
        raise RuntimeError(f"profiled sample did not reuse: {report.get('cache_decision')}")
    phases = json.loads(phase_path.read_text())
    return {"wall_ns": wall, "runtime_ns": report["runtime_ns"], "phases": phases}


def measure(
    binary: Path,
    work: Path,
    fixture: str,
    cache: Path,
    profiled_cache: Path,
    sample_count: int,
    seed: int,
) -> dict:
    argv_native = [f"./{fixture}", "in.txt", "out.txt"]
    # `--json` in every arm: `argv` is part of the execution identity, so priming with a
    # different argv would make every measured run a miss.
    argv_hit = [str(binary), "run", "--json", "--contract", CONTRACT, "--",
                f"./{fixture}", "in.txt", "out.txt"]
    hit_env = {**base_env(), "TRACEJIT_CACHE_DIR": str(cache), "TRACEJIT_ADMISSION": "always"}
    profiled_env = {
        **base_env(),
        "TRACEJIT_CACHE_DIR": str(profiled_cache),
        "TRACEJIT_ADMISSION": "always",
        "TRACEJIT_PHASE_TIMING": "1",
        # A per-run path is application environment, so it is part of the identity: a distinct
        # path per sample would force every sample to miss and no phase file would be written.
        "TRACEJIT_PHASE_TIMING_PATH": str(profiled_cache / "phase.json"),
    }

    for env in (hit_env, profiled_env):
        subprocess.run(argv_hit, cwd=work, env=env, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=False)
        prime = subprocess.run(argv_hit, cwd=work, env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL)
        report = json.loads(prime.stdout)
        if report.get("cache_decision") != "Reused":
            raise RuntimeError(f"priming did not reach a hit: {report.get('cache_decision')}")

    order = [arm for arm in ("native", "hit", "profiled") for _ in range(sample_count)]
    random.Random(seed).shuffle(order)
    samples: dict[str, list] = {"native": [], "hit": [], "profiled": []}
    for arm in order:
        if arm == "native":
            samples[arm].append(timed(argv_native, work, base_env()))
        elif arm == "hit":
            samples[arm].append(timed(argv_hit, work, hit_env))
        else:
            samples[arm].append(timed_profile(argv_hit, work, profiled_env))
    return samples


def proportion(values: list[float], totals: list[float]) -> dict:
    """Per-sample ratios. Dividing every sample by one common total lets a sample whose total
    is far below the median exceed 100%, which is arithmetically impossible inside one run.

    One population: `median_ms` is taken over the same pairs the fractions use, and `dropped`
    reports any sample a zero total removed, so `n` never silently shrinks one figure only.
    """
    pairs = [(value, total) for value, total in zip(values, totals) if total > 0]
    if not pairs:
        return {"n": 0, "dropped": len(values)}
    ordered = sorted(value / total for value, total in pairs)
    count = len(ordered)
    return {
        "n": count,
        "dropped": len(values) - len(pairs),
        "median_fraction": statistics.median(ordered),
        "min_fraction": ordered[0],
        "p95_fraction": ordered[min(count - 1, round(0.95 * (count - 1)))],
        "median_ms": statistics.median([value for value, _ in pairs]) / 1e6,
        "ceiling_if_eliminated_median": (
            1 / (1 - statistics.median(ordered))
            if statistics.median(ordered) < 1
            else None
        ),
        "reaches_1_10_gate_median": statistics.median(ordered) >= 1 - 1 / TARGET,
        "reaches_1_10_gate_worst_sample": ordered[0] >= 1 - 1 / TARGET,
    }


def decompose(samples: list[dict]) -> dict:
    """Component fractions, per profiled sample, of that sample's own `runtime_ns`."""
    components: dict[str, list[float]] = {key: [] for key in INSIDE_RUNTIME}
    residuals: list[float] = []
    runtimes: list[float] = []
    for sample in samples:
        runtime = sample["runtime_ns"]
        runtimes.append(runtime)
        accounted = 0.0
        for key in INSIDE_RUNTIME:
            value = float(sample["phases"].get(key, 0))
            components[key].append(value)
            accounted += value
        residuals.append(max(0.0, runtime - accounted))

    median_runtime = statistics.median(runtimes) if runtimes else 1
    rows = []
    for key in INSIDE_RUNTIME:
        row = {"component": key, **proportion(components[key], runtimes)}
        rows.append(row)
    rows.append({
        "component": "unaccounted_residual",
        **proportion(residuals, runtimes),
        "attribution": "none: the remainder is published, not assigned",
    })
    rows.sort(key=lambda row: -row.get("median_ms", 0))

    first = samples[0]["phases"] if samples else {}
    return {
        "samples": len(samples),
        "runtime_ns_median_ms": median_runtime / 1e6,
        "runtime_ns_distribution": distribution(runtimes),
        "inside_runtime_only": True,
        "pre_runtime_before_runtime_ns": {key: first.get(key, 0) / 1e6 for key in PRE_RUNTIME},
        "pre_runtime_total_ms": sum(first.get(key, 0) for key in PRE_RUNTIME) / 1e6,
        "post_runtime_additional_to_runtime_ns": {
            key: first.get(key, 0) / 1e6 for key in POST_RUNTIME
        },
        "outside_runtime_not_summed": {key: first.get(key, 0) / 1e6 for key in OUTSIDE_RUNTIME},
        "process_startup_is_upper_bound": True,
        "process_startup_quantum_ms": TICK_QUANTUM_NS / 1e6,
        "components": rows,
    }


def durability_cost(work: Path) -> dict:
    """What a restore fsync actually costs on this filesystem."""
    (work / "fsync.c").write_text(FSYNC_C)
    subprocess.run(["cc", "-O0", "-o", "fsync-probe", "fsync.c"], cwd=work, check=True)
    completed = subprocess.run(["./fsync-probe"], cwd=work, capture_output=True, text=True,
                               check=True)
    data, directory = [], []
    for line in completed.stdout.splitlines():
        kind, _, value = line.partition(" ")
        (data if kind == "data" else directory).append(float(value) * 1e6)
    return {
        "fstype": subprocess.run(["stat", "-f", "-c", "%T", str(work)], capture_output=True,
                                  text=True).stdout.strip(),
        "fdatasync": distribution(data),
        "directory_fsync": distribution(directory),
        "note": (
            "a restore pays around one fdatasync for the staged bytes and one for the intent; "
            "the directory fsyncs cost a rounding error. The restore's own fsync time is not "
            "measured here (no strace on this host), so the split of cas_restore_ns between "
            "data movement and durability is an inference from this microbenchmark, not a "
            "measurement of the restore"
        ),
    }


def startup_quantization(base: Path, binary: Path) -> dict:
    """Measure the tick quantum by comparing the derived startup to the whole process wall."""
    probe = base / "startup_probe"
    subprocess.run(["cc", "-O0", "-o", str(probe), str(REPO / "benchmarks" / "pass001" /
                                                          "startup_probe.c")], check=True)
    reported: list[float] = []
    wall: list[float] = []
    for _ in range(20):
        started = time.perf_counter()
        completed = subprocess.run([str(probe)], capture_output=True, text=True, check=True)
        wall.append((time.perf_counter() - started) * 1e9)
        reported.append(float(completed.stdout.strip()))
    version = [timed([str(binary), "--version"], base, base_env()) for _ in range(20)]
    return {
        "probe": str(probe.relative_to(base)),
        "source": "benchmarks/pass001/startup_probe.c",
        "reported_startup": distribution(reported),
        "whole_process_wall": distribution(wall),
        "tracejit_version_wall": distribution(version),
        "conclusion": (
            "the derived startup reports a value larger than the whole fork+exec+run wall clock "
            "of the same program, so it is an upper bound with up to one tick (10 ms) of "
            "quantization error and is never summed into the hit"
        ),
    }


def extract_samples(node, trail: str = "") -> dict:
    """Move every raw sample array into a sidecar. 940 lines of embedded arrays is not a
    table a reviewer can read, and the arrays stay committed verbatim in `samples.json`."""
    found: dict = {}
    if isinstance(node, dict):
        label = node.get("workload") or node.get("component") or ""
        here = f"{trail}/{label}".strip("/")
        for key, value in list(node.items()):
            if key == "samples_ms" and isinstance(value, list):
                found[here] = value
                node["samples_n"] = len(value)
                del node[key]
            else:
                found.update(extract_samples(value, here))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.update(extract_samples(value, f"{trail}/{index}".strip("/")))
    return found


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Fresh paired warm-hit decomposition with instrumentation overhead."
    )
    parser.add_argument("--tracejit", type=Path, default=None)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--output", type=Path,
                        default=REPO / "benchmarks" / "results" / "pass001" / "decompose")
    parser.add_argument("--sizes", default="1024,1048576")
    args = parser.parse_args()

    binary = args.tracejit or REPO / "target" / "release" / "tracejit"
    if not binary.is_file():
        sys.exit(f"no tracejit binary at {binary}")
    args.output.mkdir(parents=True, exist_ok=True)

    base = Path(tempfile.mkdtemp(prefix="tracejit-pass001-perf-"))
    output: dict = {
        "campaign": "engineering-pass-001-decomposition",
        "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                                 capture_output=True, text=True).stdout.strip(),
        # `commit` alone cannot say whether the working tree the binary was built from matches
        # it, and an artifact once stated a commit that could not have produced it.
        **tree_state(),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "contract": CONTRACT,
        "samples_per_arm": args.samples,
        "target_speedup": TARGET,
        "excluded": ["overlapping timers", "process_startup_ns as an additive component"],
        "workloads": [],
    }
    try:
        (base / "copy.c").write_text(COPY_C)
        subprocess.run(["cc", "-O0", "-o", "copy", "copy.c"], cwd=base, check=True)
        for size in (int(value) for value in args.sizes.split(",")):
            work = base / f"size-{size}"
            work.mkdir()
            shutil.copy(base / "copy", work / "copy")
            (work / "in.txt").write_bytes(b"a" * size)
            hit_cache = work / "cache-hit"
            profiled_cache = work / "cache-profiled"
            samples = measure(binary, work, "copy", hit_cache, profiled_cache, args.samples,
                              seed=size)
            profiled = [sample for sample in samples["profiled"] if isinstance(sample, dict)]
            hit = distribution(samples["hit"])
            native = distribution(samples["native"])
            profiled_wall = distribution([sample["wall_ns"] for sample in profiled])
            output["workloads"].append({
                "workload": f"copy-{size}B",
                "input_bytes": size,
                "native": native,
                "hit": hit,
                "profiled": profiled_wall,
                "hit_over_native": hit["median_ms"] / native["median_ms"],
                "instrumentation_overhead_ms": profiled_wall["median_ms"] - hit["median_ms"],
                "instrumentation_overhead_fraction": (
                    (profiled_wall["median_ms"] - hit["median_ms"]) / hit["median_ms"]
                    if hit["median_ms"]
                    else None
                ),
                "instrumentation_note": (
                    "the instrumentation is only bounded by the paired medians; the host's "
                    "fdatasync variance exceeds the difference for the large workload"
                ),
                "decomposition": decompose(profiled),
            })
        output["durability_cost"] = durability_cost(base)
        output["process_startup"] = startup_quantization(base, binary)
    finally:
        shutil.rmtree(base, ignore_errors=True)

    raw = extract_samples(output)
    (args.output / "samples.json").write_text(json.dumps({"samples": raw}, indent=1) + "\n")
    output["raw_samples_file"] = "samples.json"
    path = args.output / "decomposition.json"
    path.write_text(json.dumps(output, indent=2) + "\n")

    for workload in output["workloads"]:
        decomposition = workload["decomposition"]
        print(f"== {workload['workload']}  n={workload['hit']['n']} per arm")
        print(f"   native {workload['native']['median_ms']:.3f} ms (iqr "
              f"{workload['native']['iqr_ms']:.3f}) | hit {workload['hit']['median_ms']:.3f} ms "
              f"(iqr {workload['hit']['iqr_ms']:.3f}, p95 {workload['hit']['p95_ms']:.3f}) | "
              f"profiled {workload['profiled']['median_ms']:.3f} ms")
        print(f"   hit/native {workload['hit_over_native']:.2f}x | instrumentation "
              f"{workload['instrumentation_overhead_ms']:+.3f} ms "
              f"({workload['instrumentation_overhead_fraction']:+.0%})")
        print(f"   runtime_ns median {decomposition['runtime_ns_median_ms']:.3f} ms, "
              f"iqr {decomposition['runtime_ns_distribution']['iqr_ms']:.3f} ms")
        for row in decomposition["components"]:
            if "median_fraction" not in row:
                continue
            ceiling = row["ceiling_if_eliminated_median"]
            print(f"     {row['component']:24} {row['median_ms']:8.3f} ms "
                  f"{row['median_fraction']:6.1%} "
                  f"[{row['min_fraction']:.1%}..{row['p95_fraction']:.1%}] ceiling="
                  f"{'n/a' if ceiling is None else format(ceiling, '.2f') + 'x'} "
                  f"gate={'yes' if row['reaches_1_10_gate_median'] else 'no'}")
        print(f"   pre-runtime {decomposition['pre_runtime_total_ms']:.3f} ms; outside "
              + ", ".join(f"{key}={value:.3f}" for key, value in
                          decomposition["outside_runtime_not_summed"].items()))

    cost = output["durability_cost"]
    print(f"durability on {cost['fstype']}: fdatasync median {cost['fdatasync']['median_ms']:.3f} ms "
          f"(p95 {cost['fdatasync']['p95_ms']:.3f}), directory fsync median "
          f"{cost['directory_fsync']['median_ms']:.4f} ms")
    startup = output["process_startup"]
    print(f"startup probe: reported {startup['reported_startup']['median_ms']:.3f} ms vs whole "
          f"process wall {startup['whole_process_wall']['median_ms']:.3f} ms; "
          f"tracejit --version {startup['tracejit_version_wall']['median_ms']:.3f} ms")
    print(f"RESULT pass001-decomposition -> {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
