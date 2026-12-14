#!/usr/bin/env python3
"""Measure the cold and hit costs of this host, so the admission rule needs no cross-host fit.

The revision-1 rule imported the B2 fit `C = 95.93 + 1.119 D`, `H = 38.18 + 0.048 D` from a
different machine. Its hit regression explains 9.7 % of the variance of `H`, and on this host it
over-predicts both the hit and the trace premium by an order of magnitude, so the rule refused
profitable work. This script replaces the fit with two measured ceilings:

    HOST_HIT_CEILING_NS      the largest per-invocation hit cost measured on this host
    HOST_PREMIUM_CEILING_NS  the largest per-invocation trace premium (C - D) measured here

Both are estimates: the largest per-row medians of a fixed matrix of representative commands,
measured as the report's `runtime_ns` (the child's own runtime, the same unit the cache stores).
They are not bounds of the host. Three committed runs of this script moved the premium estimate by
up to 69.5 % and the hit estimate by up to 36.4 %, and a fourth run could move them in either
direction. The record prints every run's values beside the constants for that reason, and the
constants are the largest (hit, premium) and the smallest (hit minimum) of the three runs.

Every row is measured in a fresh cache directory. Repetitions are separate rounds; within a round
one direct run and one cold traced run are followed by three hits, and the outputs of a
file-producing row are removed before every invocation so that a hit has to restore them.

Usage:

    python3 research/tj-admit-001/calibrate_host.py                # measure, write evidence JSON
    python3 research/tj-admit-001/calibrate_host.py --remeasure    # a second run, reported
                                                                   # against the committed ceilings
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"

SPIN = r"""
#include <unistd.h>
static const char digits[] = "0123456789abcdef";
int main(void) {
    unsigned long long x = 1469598103934665603ULL;
    for (unsigned long long i = 0; i < ITERATIONS; i++) {
        x = x * 1099511628211ULL;
        __asm__ volatile("" : "+r"(x));
    }
    char out[17];
    for (int i = 15; i >= 0; i--) { out[i] = digits[x & 0xf]; x >>= 4; }
    out[16] = '\n';
    return write(1, out, 17) == 17 ? 0 : 3;
}
"""

WRITER = r"""
#include <fcntl.h>
#include <unistd.h>

/* Allocation-free: on glibc 2.39 the malloc path reads getrandom, which makes a program
 * Nondeterministic and therefore ineligible for reuse. The output is 16 MiB, the shape
 * TJ-EXP-002 measured its restore share on, and it writes one line to stderr. */
static unsigned char buffer[65536];

int main(void) {
    for (unsigned long long i = 0; i < SPIN_ITERATIONS; i++) {
        __asm__ volatile("" ::: "memory");
    }
    int fd = open("out.bin", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        return 2;
    }
    for (int block = 0; block < 256; block++) {
        for (int i = 0; i < 65536; i++) {
            buffer[i] = (unsigned char)(block * 31 + i * 7);
        }
        ssize_t written = 0;
        while (written < 65536) {
            ssize_t count = write(fd, buffer + written, 65536 - written);
            if (count <= 0) {
                return 3;
            }
            written += count;
        }
    }
    if (close(fd) != 0) {
        return 4;
    }
    return write(2, "writer: 16 MiB written\n", 23) == 23 ? 0 : 5;
}
"""

DECISION = r"^cache\s+(MISS|SKIP \(admission policy\)|DEOPT|HIT)"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(directory: Path) -> None:
    for name, iterations in (("spin-s", 40_000_000), ("spin-l", 300_000_000)):
        source = directory / f"{name}.c"
        source.write_text(SPIN.replace("ITERATIONS", str(iterations)))
        subprocess.run(["cc", "-O2", "-o", str(directory / name), str(source)], check=True)
    writer = directory / "writer.c"
    writer.write_text(WRITER.replace("SPIN_ITERATIONS", "60000000"))
    subprocess.run(["cc", "-O2", "-o", str(directory / "writer"), str(writer)], check=True)
    medium = directory / "medium.txt"
    medium.write_text("".join(f"row {i} alpha beta gamma delta epsilon zeta\n" for i in range(90_000)))


def rows(directory: Path) -> list[dict]:
    return [
        {"name": "true", "argv": ["/bin/true"], "outputs": []},
        {"name": "spin-90ms", "argv": ["./spin-s"], "outputs": []},
        {"name": "spin-700ms", "argv": ["./spin-l"], "outputs": []},
        {"name": "gzip-stdout-4m", "argv": ["/bin/gzip", "-9", "-n", "-c", "medium.txt"], "outputs": []},
        {"name": "write-16m", "argv": ["./writer"], "outputs": ["out.bin"]},
    ]


def prepare(directory: Path, row: dict) -> None:
    for output in row["outputs"]:
        path = directory / output
        if path.exists():
            path.unlink()


def invoke(argv: list[str], directory: Path, tracejit: Path | None, policy: str | None, cache: Path | None) -> dict:
    command = list(argv)
    environment = dict(os.environ)
    if tracejit is not None:
        command = [str(tracejit), "run", "--admission", policy, "--json", "--"] + command
        environment["TRACEJIT_CACHE_DIR"] = str(cache)
    started = time.monotonic_ns()
    completed = subprocess.run(
        command,
        cwd=directory,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    wall_ns = time.monotonic_ns() - started
    stderr = completed.stderr.decode("utf-8", "replace")
    if tracejit is None:
        return {"runtime_ns": wall_ns, "decision": "native", "exit_code": completed.returncode}
    report = json.loads(completed.stdout) if completed.stdout.strip().startswith(b"{") else {}
    decision = "unparsed"
    for line in stderr.splitlines():
        if "cache " in line:
            decision = line.split("cache", 1)[1].strip()
            break
    if report.get("cache_decision"):
        decision = report["cache_decision"]
    return {
        "runtime_ns": int(report.get("runtime_ns") or wall_ns),
        "decision": decision,
        "exit_code": completed.returncode,
    }


def measure(tracejit: Path, workspace: Path, rounds: int) -> list[dict]:
    results = []
    for row in rows(workspace):
        samples = {"direct": [], "cold": [], "hit": []}
        decisions = []
        for round_index in range(rounds):
            for arm, policy, runs in (("direct", "never", 1), ("traced", "always", 1 + 3)):
                directory = workspace / f"{row['name']}-r{round_index}-{arm}"
                if directory.exists():
                    shutil.rmtree(directory)
                directory.mkdir()
                for name in ("medium.txt", "spin-s", "spin-l", "writer"):
                    shutil.copy2(workspace / name, directory / name)
                cache = workspace / f"cache-{row['name']}-r{round_index}-{arm}"
                if cache.exists():
                    shutil.rmtree(cache)
                for run in range(runs):
                    prepare(directory, row)
                    sample = invoke(row["argv"], directory, tracejit, policy, cache)
                    decisions.append(sample["decision"])
                    # The direct arm is `--admission never`, whose decision is `Skipped`. Only the
                    # traced arm has to reuse: a cold MISS followed by HITs.
                    if policy == "always" and sample["decision"] not in ("MISS", "HIT", "Executed", "Reused"):
                        raise SystemExit(
                            f"row {row['name']} round {round_index} {arm} did not reuse: "
                            f"{sample['decision']} (exit {sample['exit_code']})"
                        )
                    if policy == "never":
                        samples["direct"].append(sample["runtime_ns"])
                    elif run == 0:
                        samples["cold"].append(sample["runtime_ns"])
                    else:
                        samples["hit"].append(sample["runtime_ns"])
                shutil.rmtree(cache, ignore_errors=True)
        direct_ns = statistics.median(samples["direct"])
        cold_ns = statistics.median(samples["cold"])
        hit_ns = statistics.median(samples["hit"])
        results.append(
            {
                "workload": row["name"],
                "argv": row["argv"],
                "outputs": row["outputs"],
                "direct_ms": round(direct_ns / 1e6, 3),
                "cold_ms": round(cold_ns / 1e6, 3),
                "hit_ms": round(hit_ns / 1e6, 3),
                "premium_ms": round((cold_ns - direct_ns) / 1e6, 3),
                "reps": rounds * 3,
                "decisions": decisions[:6],
                "raw_hits_ms": [round(value / 1e6, 3) for value in samples["hit"]],
                "raw_direct_ms": [round(value / 1e6, 3) for value in samples["direct"]],
                "raw_cold_ms": [round(value / 1e6, 3) for value in samples["cold"]],
            }
        )
        print(
            f"{row['name']:16} D {direct_ns / 1e6:8.2f} ms  C {cold_ns / 1e6:8.2f} ms  "
            f"H {hit_ns / 1e6:8.2f} ms  premium {(cold_ns - direct_ns) / 1e6:+8.2f} ms"
        )
    return results


def ceilings(rows_: list[dict]) -> dict:
    """Estimates over the rows: the largest per-row median hit and the largest per-row median
    premium, plus the smallest per-row median hit.

    A main-tier maximum over single samples is dominated by one noisy sample on this 2-vCPU VM (a
    raw maximum read 42.9 ms for a hit whose median is 26.5 ms), so the estimate uses per-row
    medians. It is still an estimate, not a bound: a re-measurement of the same matrix moved the
    premium by up to 69.5 % and the hit by up to 36.4 % on this host.
    """
    hit_ns = max(int(round(statistics.median(row["raw_hits_ms"]) * 1e6)) for row in rows_)
    premium_ns = max(
        0,
        max(
            int(
                round(
                    (
                        statistics.median(row["raw_cold_ms"])
                        - statistics.median(row["raw_direct_ms"])
                    )
                    * 1e6
                )
            )
            for row in rows_
        ),
    )
    hit_min_ns = min(int(round(statistics.median(row["raw_hits_ms"]) * 1e6)) for row in rows_)
    return {"hit_ns": hit_ns, "premium_ns": premium_ns, "hit_min_ns": hit_min_ns}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", default=str(ROOT / "target/release/tracejit"))
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--remeasure", action="store_true")
    parser.add_argument("--out", default="host_calibration.json", help="evidence file to write")
    args = parser.parse_args()
    tracejit = Path(args.tracejit).resolve()
    if not tracejit.exists():
        print(f"no tracejit binary at {tracejit}", file=sys.stderr)
        return 2

    workspace = ROOT / ".tj-admit-calibrate"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir()
    build(workspace)
    measured = measure(tracejit, workspace, args.rounds)
    measurement = ceilings(measured)

    payload = {
        "statistic": (
            "per-invocation report runtime_ns (the child's own runtime, the unit the cache stores); "
            "median over rounds, one direct run and one cold traced run followed by three hits per round"
        ),
        "rounds": args.rounds,
        "tracejit_sha256": sha(tracejit.read_bytes()),
        "host": {
            "platform": os.uname().sysname + " " + os.uname().machine,
            "kernel": os.uname().release,
            "cpus": os.cpu_count(),
        },
        "rows": measured,
        "ceilings": measurement,
        "ceilings_note": (
            "hit_ns and premium_ns are the largest per-row medians of this run; hit_min_ns is the "
            "smallest. These are estimates of this host's costs, not bounds: three committed runs "
            "differ by up to 69.5 % (premium) and 36.4 % (hit), and a further run can move them "
            "either way. The constants in crates/tracejit-core/src/admission_adaptive.rs are the "
            "largest hit and premium and the smallest hit minimum of the three committed runs."
        ),
    }

    if args.remeasure:
        # Informational, not a gate: these are timings on a shared VM, so a second run can land
        # above or below the committed constant. The record quotes the difference as measured.
        committed = json.loads((EVIDENCE / "host_calibration.json").read_text())
        old = committed["ceilings"]
        (EVIDENCE / "host_calibration_remeasure.json").write_text(json.dumps(payload, indent=2) + "\n")
        print(
            f"committed ceilings: hit {old['hit_ns']} ns, premium {old['premium_ns']} ns\n"
            f"fresh ceilings:     hit {measurement['hit_ns']} ns, premium {measurement['premium_ns']} ns"
        )
        for key, label in (("hit_ns", "hit"), ("premium_ns", "premium")):
            delta = measurement[key] - old[key]
            print(f"{label:8} fresh - committed {delta:+d} ns ({delta / old[key] * 100:+.1f} %)")
        shutil.rmtree(workspace)
        return 0

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / args.out).write_text(json.dumps(payload, indent=2) + "\n")
    print()
    print(f"host hit ceiling      {measurement['hit_ns']} ns")
    print(f"host premium ceiling  {measurement['premium_ns']} ns")
    print(f"host hit minimum      {measurement['hit_min_ns']} ns")
    print()
    print("constants for crates/tracejit-core/src/admission_adaptive.rs:")
    print(f"pub const HOST_HIT_CEILING_NS: f64 = {measurement['hit_ns']:_}.0;")
    print(f"pub const HOST_PREMIUM_CEILING_NS: f64 = {measurement['premium_ns']:_}.0;")
    print(f"pub const HOST_HIT_MIN_NS: f64 = {measurement['hit_min_ns']:_}.0;")
    print(f"wrote {EVIDENCE / args.out}")
    shutil.rmtree(workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
