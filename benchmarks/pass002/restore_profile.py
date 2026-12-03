#!/usr/bin/env python3
"""Pass 002: does the single-output restoration path actually make a hit cheaper?

Pass 001 measured restoration at 79–89% of a hit's internal runtime for a 1 KiB–1 MiB
copy, and found the restore dominated by two `fdatasync` calls: the staged bytes and the
durable restore intent. Pass 002 skips the intent (and the private backup namespace) when
a record has exactly one output, because one `rename(2)`/`unlink(2)` is already atomic.

This experiment measures that claim on two binaries built under matching conditions:

* `baseline` is the Pass 001 head (`59d65a8`);
* `candidate` is the Pass 002 head.

Every workload runs both arms, in balanced paired order, with an independent cache root
and an independent workspace per arm, and an equivalent pre-state (the recorded output is
absent and the input is the same bytes before every measured hit). A measured sample is
the `runtime_ns` of a warm run that the engine actually served as `Reused`; a refusal is
recorded as a refusal, never as a zero.

Workloads:

* `single-copy-1k` / `single-copy-1m` — one output file (the atomic path);
* `single-negative` — one output, chosen by the *absence* of another path;
* `multi-copy` — two output files (negative control: the journalled path is unchanged);
* `stdout-filter-1m` — no workspace output (negative control: no restoration).

Usage:
    python3 benchmarks/pass002/restore_profile.py \
        --baseline /tmp/pass001-baseline/target/release/tracejit \
        --candidate target/release/tracejit \
        --samples 30 --output benchmarks/results/pass002/restore
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CONTRACT = "allocator-entropy-v1"

COPY_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
  if (argc < 3) return 2;
  int in = open(argv[1], O_RDONLY);
  if (in < 0) return 1;
  int out = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) { close(in); return 1; }
  char buf[4096];
  for (;;) {
    ssize_t n = read(in, buf, sizeof buf);
    if (n < 0) return 1;
    if (n == 0) break;
    if (write(out, buf, (size_t)n) != n) return 1;
  }
  return close(in) | close(out);
}
"""

COPY_TWO_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
  if (argc < 4) return 2;
  int in = open(argv[1], O_RDONLY);
  if (in < 0) return 1;
  char buf[4096];
  for (int which = 2; which <= 3; which++) {
    if (lseek(in, 0, SEEK_SET) != 0) return 1;
    int out = open(argv[which], O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (out < 0) { close(in); return 1; }
    for (;;) {
      ssize_t n = read(in, buf, sizeof buf);
      if (n < 0) return 1;
      if (n == 0) break;
      if (write(out, buf, (size_t)n) != n) return 1;
    }
    if (close(out) != 0) return 1;
  }
  return close(in);
}
"""

NEGATIVE_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(void) {
  int probe = open("absent.txt", O_RDONLY);
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) return 1;
  if (probe < 0) {
    if (write(out, "absent\n", 7) != 7) return 1;
    return close(out);
  }
  char buf[256];
  ssize_t n;
  int rc = 0;
  while ((n = read(probe, buf, sizeof buf)) > 0) {
    if (write(out, buf, (size_t)n) != n) { rc = 1; break; }
  }
  close(probe);
  return close(out) | rc;
}
"""

STDOUT_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
  if (argc < 2) return 2;
  int in = open(argv[1], O_RDONLY);
  if (in < 0) return 1;
  char buf[4096];
  for (;;) {
    ssize_t n = read(in, buf, sizeof buf);
    if (n < 0) return 1;
    if (n == 0) break;
    if (write(1, buf, (size_t)n) != n) return 1;
  }
  return close(in);
}
"""

FIXTURES = {
    "copy": COPY_C,
    "copy-two": COPY_TWO_C,
    "negative": NEGATIVE_C,
    "filter": STDOUT_C,
}

# name, fixture, argv, outputs, expectation
WORKLOADS = [
    ("single-copy-1k", "copy", ["./copy", "in.txt", "out.txt"], 1024, "faster"),
    ("single-copy-1m", "copy", ["./copy", "in.txt", "out.txt"], 1 << 20, "faster"),
    ("single-negative", "negative", ["./negative"], 1024, "faster"),
    ("multi-copy", "copy-two", ["./copy-two", "in.txt", "a.txt", "b.txt"], 1024,
     "unchanged-or-slower"),
    ("stdout-filter-1m", "filter", ["./filter", "in.txt"], 1 << 20, "unchanged"),
]


def run(binary: Path, workspace: Path, cache: Path, argv, timing: Path | None = None):
    env = {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/tmp"),
        "LC_ALL": "C",
        "TZ": "UTC",
        "TRACEJIT_CACHE_DIR": str(cache),
        "TRACEJIT_ADMISSION": "always",
    }
    if timing is not None:
        env["TRACEJIT_PHASE_TIMING"] = "1"
        env["TRACEJIT_PHASE_TIMING_PATH"] = str(timing)
        env["TRACEJIT_RESTORE_PROFILE"] = "1"
    return subprocess.run(
        [str(binary), "run", "--json", "--contract", CONTRACT, "--", *argv],
        cwd=workspace,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def parse(completed) -> dict:
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {}
    report["_status"] = completed.returncode
    report["_stderr"] = completed.stderr.decode("utf-8", "replace")[:400]
    return report


def reset_prestate(workspace: Path, workload_outputs: list[str]) -> None:
    for name in workload_outputs:
        path = workspace / name
        if path.is_file() or path.is_symlink():
            path.unlink()


def measured_hit(binary: Path, workspace: Path, cache: Path, argv, outputs, phase_file: Path):
    """One cold run to establish the record, then one measured hit."""
    reset_prestate(workspace, outputs)
    cold = parse(run(binary, workspace, cache, argv))
    if not cold:
        return {"hit": False, "why": "cold run produced no report", "stderr": ""}
    cold_outputs = cold.get("output_count")
    reset_prestate(workspace, outputs)
    if phase_file.is_file():
        phase_file.unlink()
    started = time.monotonic_ns()
    warm = parse(run(binary, workspace, cache, argv, phase_file))
    wall_ns = time.monotonic_ns() - started
    if not warm:
        return {"hit": False, "why": "warm run produced no report"}
    entry = {
        "decision": warm.get("cache_decision"),
        "hit": warm.get("cache_decision") == "Reused",
        "decision_reason": warm.get("decision_reason"),
        "reasons": warm.get("reasons"),
        "cold_decision": cold.get("cache_decision"),
        "cold_runtime_ns": cold.get("runtime_ns"),
        "native_runtime_ns": cold.get("baseline_runtime_ns"),
        "cold_outputs": cold_outputs,
        "output_count": warm.get("output_count"),
        "runtime_ns": warm.get("runtime_ns"),
        "baseline_runtime_ns": warm.get("baseline_runtime_ns"),
        "wall_ns": wall_ns,
        "timing": warm.get("timing") or {},
        "classification": warm.get("classification"),
    }
    if phase_file.is_file():
        try:
            phases = json.loads(phase_file.read_text())
        except json.JSONDecodeError:
            phases = {}
        entry["phases"] = {
            "schema": phases.get("schema"),
            "cas_restore_ns": phases.get("cas_restore_ns"),
            "guard_validation_ns": phases.get("guard_validation_ns"),
            "record_decode_ns": phases.get("record_decode_ns"),
            "stdio_replay_ns": phases.get("stdio_replay_ns"),
            "restore": phases.get("restore"),
        }
    return entry


def quantiles(values: list[float]) -> dict:
    if not values:
        return {}
    ordered = sorted(values)
    n = len(ordered)

    def at(q: float) -> float:
        index = min(n - 1, max(0, int(round(q * (n - 1)))))
        return ordered[index]

    return {
        "n": n,
        "median": statistics.median(ordered),
        "min": ordered[0],
        "p25": at(0.25),
        "p75": at(0.75),
        "p95": at(0.95),
        "max": ordered[-1],
        "mean": statistics.fmean(ordered),
    }


def bootstrap_ci(values: list[float], rounds: int = 4000) -> list[float]:
    """A deterministic percentile bootstrap CI for the median of paired differences."""
    if len(values) < 5:
        return []
    ordered = sorted(values)
    n = len(ordered)
    state = 0x50535332
    medians = []
    for _ in range(rounds):
        sample = []
        for _ in range(n):
            state = (1103515245 * state + 12345) & 0x7FFFFFFF
            sample.append(ordered[state % n])
        medians.append(statistics.median(sample))
    medians.sort()
    return [medians[int(0.025 * len(medians))], medians[int(0.975 * len(medians))]]


def build_fixtures(root: Path) -> None:
    for name, source in FIXTURES.items():
        src = root / f"{name}.c"
        src.write_text(source)
        completed = subprocess.run(
            ["cc", "-O0", "-Wall", "-Wextra", "-o", str(root / name), str(src)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"could not build {name}: {completed.stderr.decode('utf-8', 'replace')}"
            )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--samples", type=int, default=30)
    parser.add_argument("--output", default="benchmarks/results/pass002/restore")
    args = parser.parse_args()
    baseline = Path(args.baseline).resolve()
    candidate = Path(args.candidate).resolve()
    for binary in (baseline, candidate):
        if not binary.is_file():
            sys.exit(f"missing binary: {binary}")
    output_dir = Path(__file__).resolve().parents[2] / args.output
    output_dir.mkdir(parents=True, exist_ok=True)

    root = Path(tempfile.mkdtemp(prefix="tracejit-pass002-"))
    fixtures = root / "fixtures"
    fixtures.mkdir()
    build_fixtures(fixtures)

    arms = {
        "baseline": binary_facts(baseline),
        "candidate": binary_facts(candidate),
    }
    results = {
        "contract": CONTRACT,
        "samples": args.samples,
        "binaries": arms,
        "workloads": {},
        "note": (
            "every measured sample is a warm run the engine served as Reused; a refusal is "
            "recorded as a refusal and never as a zero"
        ),
    }

    for name, fixture, argv, input_bytes, expectation in WORKLOADS:
        outputs = [
            argument
            for argument in argv[1:]
            if argument.endswith(".txt") and argument != "in.txt"
        ]
        output_files = outputs if fixture != "negative" else ["out.txt"]
        per_arm = {"baseline": [], "candidate": []}
        refusals = {"baseline": 0, "candidate": 0}
        warmup = {}

        def run_one(arm: str):
            binary = baseline if arm == "baseline" else candidate
            workspace = root / f"{name}-{arm}"
            cache = root / f"{name}-{arm}-cache"
            if not workspace.is_dir():
                workspace.mkdir()
                for fixture_name in FIXTURES:
                    shutil.copy(fixtures / fixture_name, workspace / fixture_name)
                payload = "alpha beta gamma delta\n" * (input_bytes // 21 + 1)
                (workspace / "in.txt").write_text(payload[:input_bytes])
            phase_file = workspace / "phases.json"
            return measured_hit(binary, workspace, cache, argv, output_files, phase_file)

        # The first lookup in a fresh cache root is refused once here, for both arms (the
        # pilot observed it before any measurement). It is discarded as a warm-up and
        # recorded, so every reported sample is a steady-state hit.
        for arm in ("baseline", "candidate"):
            warmup[arm] = run_one(arm).get("decision")

        for sample in range(args.samples):
            order = ["baseline", "candidate"] if sample % 2 == 0 else ["candidate", "baseline"]
            for arm in order:
                entry = run_one(arm)
                if not entry.get("hit"):
                    refusals[arm] += 1
                per_arm[arm].append(entry)
        # Invalidation and retracing: change a dependency of the record and measure the run
        # that has to notice it, once per arm. The input is restored afterwards.
        # Invalidation: mutate a dependency of the existing record and run *once*, with no
        # cold run in between, so the number is what the engine pays to notice the change.
        invalidation = {}
        for arm in ("baseline", "candidate"):
            binary = baseline if arm == "baseline" else candidate
            workspace = root / f"{name}-{arm}"
            cache = root / f"{name}-{arm}-cache"
            input_path = workspace / "in.txt"
            if not input_path.is_file():
                invalidation[arm] = None
                continue
            original = input_path.read_text()
            reset_prestate(workspace, output_files)
            input_path.write_text(original + "invalidated dependency\n")
            report = parse(run(binary, workspace, cache, argv, workspace / "phases.json"))
            invalidation[arm] = {
                "decision": report.get("cache_decision"),
                "runtime_ns": report.get("runtime_ns"),
            }
            input_path.write_text(original)
            reset_prestate(workspace, output_files)
            # Retrace once under the restored input, so the record and the pre-state are back
            # to the state the measurement above started from.
            parse(run(binary, workspace, cache, argv))

        workloads = results["workloads"]
        workloads[name] = summarize(
            name, expectation, per_arm["baseline"], per_arm["candidate"], refusals
        )
        workloads[name]["warmup_decisions"] = warmup
        workloads[name]["invalidation"] = invalidation
        workloads[name]["economics"] = economics(
            per_arm["baseline"], per_arm["candidate"], invalidation
        )
        print_workload(workloads[name])

    results["environment"] = environment_facts()
    (output_dir / "restore-profiled.json").write_text(
        json.dumps(results, indent=2) + "\n"
    )
    shutil.rmtree(root, ignore_errors=True)
    return 0


def economics(baseline_runs, candidate_runs, invalidation) -> dict:
    """Cold discovery, first reuse, steady state, invalidation and cumulative cost.

    The cumulative figures are arithmetic projections of *measured* components (one cold run
    plus `n - 1` steady-state hits), not a separately measured sequence; the components are
    recorded next to them so a reader can recompute each one.
    """
    def median_of(entries, key):
        values = [entry.get(key) for entry in entries if entry.get(key) is not None]
        return statistics.median(values) if values else None

    result = {}
    for arm, runs in (("baseline", baseline_runs), ("candidate", candidate_runs)):
        hits = [entry["runtime_ns"] for entry in runs if entry.get("hit")]
        cold = median_of(runs, "cold_runtime_ns")
        native = median_of(runs, "native_runtime_ns")
        steady = statistics.median(hits) if hits else None
        first_reuse = next(
            (entry["runtime_ns"] for entry in runs if entry.get("hit")), None
        )
        invalid = (invalidation.get(arm) or {}).get("runtime_ns")
        cumulative = {}
        if cold is not None and steady is not None:
            for count in (5, 10, 25, 50):
                cumulative[str(count)] = {
                    "tracejit_ns": cold + (count - 1) * steady,
                    "native_ns": (native * count) if native is not None else None,
                    "projection": "measured cold + (n - 1) * measured steady-state hit",
                }
        result[arm] = {
            "native_execution_ns": native,
            "cold_discovery_ns": cold,
            "first_reuse_ns": first_reuse,
            "steady_state_reuse_ns": steady,
            "invalidation_and_retrace_ns": invalid,
            "cumulative": cumulative,
        }
    return result


def binary_facts(binary: Path) -> dict:
    return {
        "path": str(binary),
        "bytes": binary.stat().st_size,
        "sha256": subprocess.run(
            ["sha256sum", str(binary)], capture_output=True, text=True
        ).stdout.split(),
    }


def environment_facts() -> dict:
    return {
        "kernel": subprocess.run(["uname", "-r"], capture_output=True, text=True).stdout.strip(),
        "cpus": os.cpu_count(),
        "cc": subprocess.run(["cc", "--version"], capture_output=True, text=True)
        .stdout.splitlines()[:1],
        "fstype": subprocess.run(
            ["stat", "-f", "-c", "%T", "/tmp"], capture_output=True, text=True
        ).stdout.strip(),
    }


def summarize(name, expectation, baseline_runs, candidate_runs, refusals) -> dict:
    paired = []
    for base, cand in zip(baseline_runs, candidate_runs):
        if base.get("hit") and cand.get("hit"):
            paired.append((base["runtime_ns"], cand["runtime_ns"]))
    differences = [cand - base for base, cand in paired]
    ratios = [cand / base for base, cand in paired if base]
    restores = [
        cand.get("phases", {}).get("cas_restore_ns")
        for cand in candidate_runs
        if cand.get("hit") and cand.get("phases", {}).get("cas_restore_ns") is not None
    ]
    base_restores = [
        base.get("phases", {}).get("cas_restore_ns")
        for base in baseline_runs
        if base.get("hit") and base.get("phases", {}).get("cas_restore_ns") is not None
    ]
    single = [
        cand.get("phases", {}).get("restore")
        for cand in candidate_runs
        if cand.get("hit") and cand.get("phases", {}).get("restore")
    ]
    summary = {
        "workload": name,
        "expectation": expectation,
        "paired_samples": len(paired),
        "refusals": refusals,
        "baseline_hit_ns": quantiles([base for base, _ in paired]),
        "candidate_hit_ns": quantiles([cand for _, cand in paired]),
        "paired_difference_ns": quantiles(differences),
        "paired_ratio": quantiles(ratios),
        "difference_median_ci_ns": bootstrap_ci(differences),
        "restore_paths": sorted(
            {restore.get("path") for restore in single if restore.get("path")}
        ),
        "candidate_restore_ns": quantiles([value for value in restores if value]),
        "baseline_restore_ns": quantiles([value for value in base_restores if value]),
        "median_improvement": (
            ("{:.1%}".format(statistics.median(ratios)) if ratios else "no paired sample")
        ),
        "raw": {
            "baseline": [entry.get("runtime_ns") for entry in baseline_runs],
            "candidate": [entry.get("runtime_ns") for entry in candidate_runs],
            "baseline_decisions": [entry.get("decision") for entry in baseline_runs],
            "candidate_decisions": [entry.get("decision") for entry in candidate_runs],
            "restore_profiles": single,
        },
    }
    return summary


def print_workload(summary: dict) -> None:
    difference = summary["paired_difference_ns"]
    ratio = summary["paired_ratio"]
    print(f"== {summary['workload']} ({summary['expectation']})")
    print(
        "   paired {}  refusals {}".format(
            summary["paired_samples"], summary["refusals"]
        )
    )
    if difference:
        print(
            "   hit median baseline {:.3f} ms -> candidate {:.3f} ms".format(
                summary["baseline_hit_ns"]["median"] / 1e6,
                summary["candidate_hit_ns"]["median"] / 1e6,
            )
        )
        print(
            "   paired difference median {:+.3f} ms (p25 {:+.3f}, p75 {:+.3f}), "
            "ratio median {:.3f}".format(
                difference["median"] / 1e6,
                difference["p25"] / 1e6,
                difference["p75"] / 1e6,
                ratio["median"],
            )
        )
        ci = summary["difference_median_ci_ns"]
        if ci:
            print(
                "   difference median 95% CI [{:+.3f}, {:+.3f}] ms".format(
                    ci[0] / 1e6, ci[1] / 1e6
                )
            )
    restore = summary["candidate_restore_ns"]
    if restore:
        print("   candidate cas_restore median {:.3f} ms".format(restore["median"] / 1e6))
    print(f"   restore paths {summary['restore_paths']}")
    for arm in ("baseline", "candidate"):
        economics = summary["economics"][arm]
        if economics["cold_discovery_ns"] is None:
            continue
        print(
            "   {}: native {:.3f} cold {:.3f} first {:.3f} steady {:.3f} ms".format(
                arm,
                (economics["native_execution_ns"] or 0) / 1e6,
                (economics["cold_discovery_ns"] or 0) / 1e6,
                (economics["first_reuse_ns"] or 0) / 1e6,
                (economics["steady_state_reuse_ns"] or 0) / 1e6,
            )
        )
    cumulative = summary["economics"]["candidate"].get("cumulative") or {}
    if cumulative:
        print(
            "   cumulative candidate vs native: "
            + ", ".join(
                "n={} {:.1f} vs {:.1f} ms".format(
                    count,
                    entry["tracejit_ns"] / 1e6,
                    (entry["native_ns"] or 0) / 1e6,
                )
                for count, entry in cumulative.items()
            )
        )


if __name__ == "__main__":
    sys.exit(main())
