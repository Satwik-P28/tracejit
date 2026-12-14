#!/usr/bin/env python3
"""End-to-end measurement of adaptive admission against direct and always-admit.

Arms, one fresh cache and one fresh workspace directory per (workload, arm, round):

    native    the command itself, no tracejit
    always    `tracejit run --admission always --json`
    adaptive  `tracejit run --admission adaptive --json`

Each arm invokes the command `--reps` times. Every invocation is timed from outside the whole
process, so the number includes tracejit's own startup. Outputs are removed before each invocation,
as the committed corpus harness does, so a hit has to restore them.

Correctness gate: after every invocation, the program's stdout bytes, stderr bytes, exit status and
every declared output file (content, mode and size) must equal the native arm's. A difference aborts
the run; no timing is reported from a session that failed this gate. The comparison uses the JSON
report's `stdout_bytes`, `stderr_bytes` and `exit_code`, which are the bytes tracejit would emit for
the child.

Writes research/tj-admit-001/evidence/e2e.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import stat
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
 * Nondeterministic and therefore ineligible for reuse. Writes a 16 MiB output file and one line
 * to stderr, so the correctness gate exercises both a restored output file and stderr. */
static unsigned char buffer[65536];

int main(void) {
    for (unsigned long long i = 0; i < 60000000ULL; i++) {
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


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build(workspace: Path) -> None:
    for name, source_text in (("spin", SPIN.replace("ITERATIONS", "800000000")), ("writer", WRITER)):
        source = workspace / f"{name}.c"
        source.write_text(source_text)
        subprocess.run(["cc", "-O2", "-o", str(workspace / name), str(source)], check=True)


def workload_specs(directory: Path) -> list[dict]:
    small = directory / "small.txt"
    big = directory / "big.txt"
    small.write_text("".join(f"row {i} alpha beta gamma delta epsilon zeta eta theta\n" for i in range(6000)))
    big.write_text(
        "".join(f"line {i} the quick brown fox jumps over the lazy dog 0123456789\n" for i in range(450000))
    )
    return [
        {
            "name": "tiny-true",
            "argv": ["/bin/true"],
            "expect": "net loss today: a hit costs more than the command",
            "files": [],
            "outputs": [],
        },
        {
            "name": "small-gzip",
            "argv": ["/bin/gzip", "-9", "-n", "-c", "small.txt"],
            "expect": "net loss today: a hit costs more than the command",
            "files": ["small.txt"],
            "outputs": [],
        },
        {
            "name": "mid-gzip",
            "argv": ["/bin/gzip", "-6", "-n", "-c", "big.txt"],
            "expect": "net win today; the rule measures once before it decides",
            "files": ["big.txt"],
            "outputs": [],
        },
        {
            "name": "file-writer",
            "argv": ["./writer"],
            "expect": "16 MiB output file and a stderr line; the hit restores the file",
            "files": [],
            "outputs": ["out.bin"],
        },
        {
            "name": "cpu-spin",
            "argv": ["./spin"],
            "expect": "net win today: a hit is far cheaper than a 0.8 s run",
            "files": [],
            "outputs": [],
        },
    ]


def prepare(directory: Path, spec: dict) -> None:
    for output in spec["outputs"]:
        path = directory / output
        if path.exists():
            path.unlink()


def output_state(directory: Path, spec: dict) -> dict:
    state = {}
    for output in spec["outputs"]:
        path = directory / output
        if not path.exists():
            state[output] = None
            continue
        metadata = path.stat()
        state[output] = {
            "sha256": sha(path.read_bytes()),
            "mode": stat.S_IMODE(metadata.st_mode),
            "size": metadata.st_size,
        }
    return state


def invoke(
    argv: list[str],
    directory: Path,
    tracejit: Path | None,
    policy: str | None,
    cache: Path | None,
) -> dict:
    command = list(argv)
    environment = dict(os.environ)
    if tracejit is not None:
        command = [str(tracejit), "run", "--admission", str(policy), "--json", "--"] + command
        # Each arm gets its own cache. Without this the arms share the caller's default cache and
        # a "first" invocation can be an old hit from an unrelated session.
        environment["TRACEJIT_CACHE_DIR"] = str(cache)
        environment.pop("TRACEJIT_ADMISSION", None)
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
    wall_ms = (time.monotonic_ns() - started) / 1e6
    if tracejit is None:
        return {
            "wall_ms": round(wall_ms, 3),
            "decision": "native",
            "reason": "",
            "stdout_sha256": sha(completed.stdout),
            "stdout_bytes": len(completed.stdout),
            "stderr_sha256": sha(completed.stderr),
            "stderr_bytes": len(completed.stderr),
            "exit_code": completed.returncode,
        }
    if not completed.stdout.strip().startswith(b"{"):
        raise SystemExit(
            f"tracejit did not report JSON for {argv}: "
            f"{completed.stderr.decode('utf-8', 'replace')[:400]}"
        )
    report = json.loads(completed.stdout)
    stdout = bytes(report.get("stdout_bytes") or [])
    stderr = bytes(report.get("stderr_bytes") or [])
    return {
        "wall_ms": round(wall_ms, 3),
        "decision": report.get("cache_decision") or "unreported",
        "reason": report.get("decision_reason") or "",
        "runtime_ns": report.get("runtime_ns"),
        "stdout_sha256": sha(stdout),
        "stdout_bytes": len(stdout),
        "stderr_sha256": sha(stderr),
        "stderr_bytes": len(stderr),
        "exit_code": report.get("exit_code"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", default=str(ROOT / "target/release/tracejit"))
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=3)
    args = parser.parse_args()
    tracejit = Path(args.tracejit).resolve()
    if not tracejit.exists():
        print(f"no tracejit binary at {tracejit}", file=sys.stderr)
        return 2

    workspace = ROOT / ".tj-admit-e2e"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir()
    build(workspace)
    specs = workload_specs(workspace)

    results = []
    failures = []
    for spec in specs:
        record = {
            "workload": spec["name"],
            "argv": spec["argv"],
            "expect": spec["expect"],
            "declared_outputs": spec["outputs"],
            "rounds": [],
        }
        for round_index in range(args.rounds):
            arms = {}
            for arm, policy in (("native", None), ("always", "always"), ("adaptive", "adaptive")):
                # A fresh workspace copy and a fresh cache per arm and round. Only the inputs are
                # copied; a cache or a previous arm's directory must never enter the workspace.
                directory = workspace / f"{spec['name']}-r{round_index}-{arm}"
                directory.mkdir()
                for name in ("small.txt", "big.txt", "spin", "writer"):
                    shutil.copy2(workspace / name, directory / name)
                cache = workspace / f"cache-{spec['name']}-r{round_index}-{arm}"
                invocations = []
                for _ in range(args.reps):
                    prepare(directory, spec)
                    if policy is None:
                        item = invoke(spec["argv"], directory, None, None, None)
                    else:
                        item = invoke(spec["argv"], directory, tracejit, policy, cache)
                    item["outputs"] = output_state(directory, spec)
                    invocations.append(item)
                arms[arm] = {
                    "policy": policy,
                    "cache": str(cache),
                    "invocations": invocations,
                    "total_ms": round(sum(item["wall_ms"] for item in invocations), 3),
                }
            # Correctness gate against the native arm, every invocation: stdout bytes, stderr bytes,
            # exit status, and every declared output file's content, mode and size.
            native = arms["native"]["invocations"]
            for arm in ("always", "adaptive"):
                for index, (expected, observed) in enumerate(zip(native, arms[arm]["invocations"])):
                    for field in ("stdout_sha256", "stderr_sha256", "exit_code"):
                        if expected[field] != observed[field]:
                            failures.append(
                                f"{spec['name']} round {round_index} {arm} invocation {index}: "
                                f"{field} {observed[field]!r} vs native {expected[field]!r}"
                            )
                    if expected["outputs"] != observed["outputs"]:
                        failures.append(
                            f"{spec['name']} round {round_index} {arm} invocation {index}: "
                            f"output files {observed['outputs']} vs native {expected['outputs']}"
                        )
                if len(arms[arm]["invocations"]) != len(native):
                    failures.append(f"{spec['name']} round {round_index} {arm}: invocation count differs")
            record["rounds"].append(arms)
        # Totals and medians over rounds, per arm. One total is the sum of `--reps` invocations.
        summary = {}
        for arm in ("native", "always", "adaptive"):
            totals = [round_arm[arm]["total_ms"] for round_arm in record["rounds"]]
            restored = sum(
                1
                for round_arm in record["rounds"]
                for item in round_arm[arm]["invocations"]
                if item["decision"] == "Reused"
            )
            summary[arm] = {
                "median_total_ms": round(statistics.median(totals), 3),
                "totals_ms": totals,
                "decisions": [
                    [item["decision"] for item in round_arm[arm]["invocations"]]
                    for round_arm in record["rounds"]
                ],
                "reused_invocations": restored,
            }
        record["summary"] = summary
        record["saving_vs_always_ms"] = round(
            summary["always"]["median_total_ms"] - summary["adaptive"]["median_total_ms"], 3
        )
        record["saving_vs_native_ms"] = round(
            summary["native"]["median_total_ms"] - summary["adaptive"]["median_total_ms"], 3
        )
        results.append(record)

    print(
        f"{'workload':12} {'native':>9} {'always':>9} {'adaptive':>9} "
        f"{'always-adapt':>13} {'restored hits':>14} {'decisions (adaptive, round 0)':>32}"
    )
    for record in results:
        summary = record["summary"]
        decisions = "/".join(summary["adaptive"]["decisions"][0])
        print(
            f"{record['workload']:12} {summary['native']['median_total_ms']:9.1f} "
            f"{summary['always']['median_total_ms']:9.1f} "
            f"{summary['adaptive']['median_total_ms']:9.1f} "
            f"{record['saving_vs_always_ms']:+13.1f} "
            f"{summary['adaptive']['reused_invocations']:14d} {decisions:>32}"
        )
    print("\ncolumns: total ms of 5 invocations (median of 3 rounds); always-adapt = always - adaptive")

    if failures:
        print("\nCORRECTNESS GATE FAILED", file=sys.stderr)
        for failure in failures:
            print(f"  {failure}", file=sys.stderr)
        return 1

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    payload = {
        "tracejit": str(tracejit),
        "tracejit_sha256": sha(tracejit.read_bytes()),
        "reps": args.reps,
        "rounds": args.rounds,
        "host": {
            "platform": os.uname().sysname + " " + os.uname().machine,
            "kernel": os.uname().release,
            "cpus": os.cpu_count(),
        },
        "correctness_gate": (
            "passed: after every invocation, stdout bytes, stderr bytes, exit status and every "
            "declared output file (content, mode, size) equal to native for both arms"
        ),
        "workloads": results,
    }
    (EVIDENCE / "e2e.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(f"\nwrote {EVIDENCE / 'e2e.json'}")
    print("correctness gate: passed")
    shutil.rmtree(workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
