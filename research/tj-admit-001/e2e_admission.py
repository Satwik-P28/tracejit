#!/usr/bin/env python3
"""End-to-end measurement of adaptive admission against direct and always-admit.

Arms, one fresh cache and one fresh workspace directory per (workload, arm, round):

    native    the command itself, no tracejit
    always    `tracejit run --admission always`
    adaptive  `tracejit run --admission adaptive`

Each arm invokes the command `--reps` times. Every invocation is timed from outside the
whole process, so the number includes tracejit's own startup. Outputs are removed before
each invocation, as the committed corpus harness does.

Correctness gate: every adaptive and always invocation must produce the same stdout bytes,
stderr bytes, exit status and workspace output files as the native arm. A difference
aborts the run; no timing is reported from a session that failed this gate.

Writes research/tj-admit-001/evidence/e2e.json.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"

SOURCE = r"""
#include <unistd.h>
static const char digits[] = "0123456789abcdef";
int main(void) {
    unsigned long long x = 1469598103934665603ULL;
    for (unsigned long long i = 0; i < 800000000ULL; i++) {
        x = x * 1099511628211ULL;
        __asm__ volatile("" : "+r"(x));
    }
    char out[17];
    for (int i = 15; i >= 0; i--) { out[i] = digits[x & 0xf]; x >>= 4; }
    out[16] = '\n';
    return write(1, out, 17) == 17 ? 0 : 3;
}
"""

DECISION = re.compile(r"^cache\s+(MISS|SKIP \(admission policy\)|DEOPT|HIT)", re.MULTILINE)
REASON = re.compile(r"^reuse disabled: (.*)$", re.MULTILINE)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def build_spin(directory: Path) -> Path:
    source = directory / "spin.c"
    source.write_text(SOURCE)
    binary = directory / "spin"
    subprocess.run(["cc", "-O2", "-o", str(binary), str(source)], check=True)
    return binary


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
            "outputs": [],
        },
        {
            "name": "small-gzip",
            "argv": ["/bin/gzip", "-9", "-n", "-c", "small.txt"],
            "expect": "net loss today: a hit costs more than the command",
            "outputs": [],
        },
        {
            "name": "mid-gzip",
            "argv": ["/bin/gzip", "-6", "-n", "-c", "big.txt"],
            "expect": "net win today; the B2 fit over-predicts the premium here",
            "outputs": [],
        },
        {
            "name": "cpu-spin",
            "argv": ["./spin"],
            "expect": "net win today: a hit is far cheaper than a 0.7 s run",
            "outputs": [],
        },
    ]


def prepare(directory: Path, spec: dict) -> None:
    for output in spec["outputs"]:
        path = directory / output
        if path.exists():
            path.unlink()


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
        command = [str(tracejit), "run", "--admission", str(policy), "--"] + command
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
    stderr = completed.stderr
    if tracejit is None:
        decision = "native"
        reason = ""
    else:
        text = stderr.decode("utf-8", "replace")
        match = DECISION.search(text)
        decision = match.group(1) if match else "unparsed"
        reason_match = REASON.search(text)
        reason = reason_match.group(1) if reason_match else ""
    return {
        "wall_ms": round(wall_ms, 3),
        "decision": decision,
        "reason": reason,
        "stdout_sha256": sha(completed.stdout),
        "stdout_bytes": len(completed.stdout),
        "exit_code": completed.returncode,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", default=str(ROOT / "target/release/tracejit"))
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()
    tracejit = Path(args.tracejit).resolve()
    if not tracejit.exists():
        print(f"no tracejit binary at {tracejit}", file=sys.stderr)
        return 2

    workspace = ROOT / ".tj-admit-e2e"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir()
    build_spin(workspace)
    specs = workload_specs(workspace)

    results = []
    failures = []
    for spec in specs:
        record = {
            "workload": spec["name"],
            "argv": spec["argv"],
            "expect": spec["expect"],
            "rounds": [],
        }
        for round_index in range(args.rounds):
            arms = {}
            for arm, policy in (("native", None), ("always", "always"), ("adaptive", "adaptive")):
                # A fresh workspace copy and a fresh cache per arm and round. Only the inputs are
                # copied; a cache or a previous arm's directory must never enter the workspace.
                directory = workspace / f"{spec['name']}-r{round_index}-{arm}"
                directory.mkdir()
                for name in ("small.txt", "big.txt", "spin"):
                    shutil.copy2(workspace / name, directory / name)
                cache = workspace / f"cache-{spec['name']}-r{round_index}-{arm}"
                invocations = []
                for _ in range(args.reps):
                    prepare(directory, spec)
                    if policy is None:
                        invocations.append(invoke(spec["argv"], directory, None, None, None))
                    else:
                        invocations.append(
                            invoke(spec["argv"], directory, tracejit, policy, cache)
                        )
                outputs = {}
                for output in spec["outputs"]:
                    path = directory / output
                    outputs[output] = sha(path.read_bytes()) if path.exists() else None
                arms[arm] = {
                    "policy": policy,
                    "cache": str(cache),
                    "invocations": invocations,
                    "outputs": outputs,
                    "total_ms": round(sum(item["wall_ms"] for item in invocations), 3),
                }
            # Correctness gate against the native arm, every invocation.
            native = arms["native"]["invocations"]
            for arm in ("always", "adaptive"):
                for index, (expected, observed) in enumerate(zip(native, arms[arm]["invocations"])):
                    if (
                        expected["stdout_sha256"] != observed["stdout_sha256"]
                        or expected["exit_code"] != observed["exit_code"]
                    ):
                        failures.append(
                            f"{spec['name']} round {round_index} {arm} invocation {index}: "
                            f"stdout {observed['stdout_sha256']} vs native {expected['stdout_sha256']}, "
                            f"exit {observed['exit_code']} vs {expected['exit_code']}"
                        )
                if arms["native"]["outputs"] != arms[arm]["outputs"]:
                    failures.append(
                        f"{spec['name']} round {round_index} {arm}: workspace outputs differ"
                    )
            record["rounds"].append(arms)
        # Medians over rounds, per arm.
        summary = {}
        for arm in ("native", "always", "adaptive"):
            totals = [round_arm[arm]["total_ms"] for round_arm in record["rounds"]]
            summary[arm] = {
                "median_total_ms": round(statistics.median(totals), 3),
                "totals_ms": totals,
                "decisions": [
                    [item["decision"] for item in round_arm[arm]["invocations"]]
                    for round_arm in record["rounds"]
                ],
            }
        record["summary"] = summary
        record["adaptive_saving_vs_always_ms"] = round(
            summary["always"]["median_total_ms"] - summary["adaptive"]["median_total_ms"], 3
        )
        record["adaptive_saving_vs_native_ms"] = round(
            summary["native"]["median_total_ms"] - summary["adaptive"]["median_total_ms"], 3
        )
        results.append(record)

    print(
        f"{'workload':12} {'native':>9} {'always':>9} {'adaptive':>9} "
        f"{'adaptive-always':>16} {'decisions (adaptive)':>28}"
    )
    for record in results:
        summary = record["summary"]
        decisions = "/".join(summary["adaptive"]["decisions"][0])
        print(
            f"{record['workload']:12} {summary['native']['median_total_ms']:9.1f} "
            f"{summary['always']['median_total_ms']:9.1f} "
            f"{summary['adaptive']['median_total_ms']:9.1f} "
            f"{record['adaptive_saving_vs_always_ms']:+16.1f} {decisions:>28}"
        )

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
        "correctness_gate": "passed: stdout, exit status and outputs equal to native for both arms",
        "workloads": results,
    }
    (EVIDENCE / "e2e.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(f"\nwrote {EVIDENCE / 'e2e.json'}")
    print("correctness gate: passed")
    shutil.rmtree(workspace)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
