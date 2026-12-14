#!/usr/bin/env python3
"""Measure one host's per-invocation native, cold and hit costs for TJ-ADMIT-002.

Frozen with `PROTOCOL.md`. Every cost is wall-clock from outside the whole process, so process
startup is included in D, C and H. Workload sets are fixed here and must not be changed after the
protocol commit: four calibration rows (C-set) and five holdout rows (H-set).

For each (workload, round, arm) the script uses a fresh workspace copy and a fresh cache directory
and invokes the command five times. Outputs are removed before each invocation, so a hit restores
them. Raw samples are written, never only a summary.

Usage:

    python3 research/tj-admit-002/measure_host.py --role host-a --out evidence/host-a.json
    python3 research/tj-admit-002/measure_host.py --smoke          # mechanics only, discarded
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import stat
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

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

EMIT = r"""
#include <unistd.h>
int main(void) {
    return write(1, "calibration-row\n", 16) == 16 ? 0 : 3;
}
"""

DIGEST = r"""
#include <fcntl.h>
#include <unistd.h>

/* FNV-1a over the whole file, printed as 16 hex digits. No allocation, no clock, no randomness. */
static unsigned char buffer[65536];
static const char digits[] = "0123456789abcdef";

int main(void) {
    int fd = open("digest.bin", O_RDONLY);
    if (fd < 0) {
        return 2;
    }
    unsigned long long h = 1469598103934665603ULL;
    for (;;) {
        ssize_t count = read(fd, buffer, 65536);
        if (count < 0) {
            return 3;
        }
        if (count == 0) {
            break;
        }
        for (ssize_t i = 0; i < count; i++) {
            h ^= buffer[i];
            h *= 1099511628211ULL;
        }
    }
    char out[17];
    for (int i = 15; i >= 0; i--) { out[i] = digits[h & 0xf]; h >>= 4; }
    out[16] = '\n';
    return write(1, out, 17) == 17 ? 0 : 4;
}
"""

COPY = r"""
#include <fcntl.h>
#include <unistd.h>

static unsigned char buffer[65536];

int main(void) {
    int in = open("copy.bin", O_RDONLY);
    if (in < 0) {
        return 2;
    }
    int out = open("out.bin", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (out < 0) {
        return 3;
    }
    unsigned long long total = 0;
    for (;;) {
        ssize_t count = read(in, buffer, 65536);
        if (count < 0) {
            return 4;
        }
        if (count == 0) {
            break;
        }
        ssize_t written = 0;
        while (written < count) {
            ssize_t step = write(out, buffer + written, count - written);
            if (step <= 0) {
                return 5;
            }
            written += step;
        }
        total += count;
    }
    if (close(out) != 0) {
        return 6;
    }
    return write(2, "copy: done\n", 11) == 11 ? 0 : 7;
}
"""

WRITER = r"""
#include <fcntl.h>
#include <unistd.h>

/* Allocation-free: the malloc path reads getrandom on glibc 2.39 and would make the program
 * Nondeterministic. Writes BLOCKS * 64 KiB, so the hit has to restore a real output file. */
static unsigned char buffer[65536];

int main(void) {
    for (unsigned long long i = 0; i < SPIN_ITERATIONS; i++) {
        __asm__ volatile("" ::: "memory");
    }
    int fd = open("out.bin", O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) {
        return 2;
    }
    for (int block = 0; block < BLOCKS; block++) {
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
    return close(fd) == 0 ? 0 : 4;
}
"""

# Frozen C-set: calibration rows. None of these names or commands appears in an earlier TJ-ADMIT-001
# round (that round used /bin/true, spin-90ms, spin-700ms, gzip-stdout-4m, write-16m, tiny-true,
# small-gzip, mid-gzip, file-writer, cpu-spin).
CALIBRATION = [
    {"name": "cal-emit", "argv": ["./emit"], "outputs": []},
    {"name": "cal-spin-150", "argv": ["./spin150"], "outputs": []},
    {"name": "cal-gzip-2m", "argv": ["/bin/gzip", "-9", "-n", "-c", "cal-2m.txt"], "outputs": []},
    {"name": "cal-writer-8m", "argv": ["./writer8"], "outputs": ["out.bin"]},
]

# Frozen H-set: holdout rows. Fresh: none was used for any earlier decision, calibration or round.
HOLDOUT = [
    {"name": "ho-spin-250", "argv": ["./spin250"], "outputs": []},
    {"name": "ho-digest-3m", "argv": ["./digest"], "outputs": []},
    {"name": "ho-copy-2m", "argv": ["./copy"], "outputs": ["out.bin"]},
    {"name": "ho-gzip-1m5", "argv": ["/bin/gzip", "-6", "-n", "-c", "ho-1m5.txt"], "outputs": []},
    {"name": "ho-writer-32m", "argv": ["./writer32"], "outputs": ["out.bin"]},
]

FILES = [
    "cal-2m.txt",
    "ho-1m5.txt",
    "ho-2m.bin",
    "ho-3m.bin",
    "digest.bin",
    "copy.bin",
    "emit",
    "digest",
    "copy",
    "spin150",
    "spin250",
    "writer8",
    "writer32",
]
REPS = 5


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def host_identity() -> dict:
    cpu = ""
    with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    glibc = " ".join(platform.libc_ver())
    return {
        "platform": os.uname().sysname + " " + os.uname().machine,
        "kernel": os.uname().release,
        "cpus": os.cpu_count(),
        "cpu_model": cpu,
        "libc": glibc,
    }


def build(workspace: Path) -> None:
    def compile_source(name: str, text: str) -> None:
        source = workspace / f"{name}.c"
        source.write_text(text)
        subprocess.run(["cc", "-O2", "-o", str(workspace / name), str(source)], check=True)

    compile_source("emit", EMIT)
    compile_source("digest", DIGEST)
    compile_source("copy", COPY)
    compile_source("spin150", SPIN.replace("ITERATIONS", "60000000"))
    compile_source("spin250", SPIN.replace("ITERATIONS", "100000000"))
    compile_source(
        "writer8",
        WRITER.replace("SPIN_ITERATIONS", "20000000").replace("BLOCKS", "128"),
    )
    compile_source(
        "writer32",
        WRITER.replace("SPIN_ITERATIONS", "20000000").replace("BLOCKS", "512"),
    )
    (workspace / "cal-2m.txt").write_text(
        "".join(f"cal {i} alpha beta gamma delta epsilon zeta eta theta\n" for i in range(45000))
    )
    (workspace / "ho-1m5.txt").write_text(
        "".join(f"hold {i} the quick brown fox jumps over the lazy dog 0123\n" for i in range(33000))
    )
    rng = 0x2545F4914F6CDD1D
    block = bytearray()
    for _ in range(3 * 1024 * 1024):
        rng ^= (rng << 13) & 0xFFFFFFFFFFFFFFFF
        rng ^= rng >> 7
        rng ^= (rng << 17) & 0xFFFFFFFFFFFFFFFF
        block.append(rng & 0xFF)
    (workspace / "ho-2m.bin").write_bytes(bytes(block[: 2 * 1024 * 1024]))
    (workspace / "ho-3m.bin").write_bytes(bytes(block))
    # The custom programs read fixed names, so the same bytes are visible under both names.
    (workspace / "digest.bin").write_bytes(bytes(block))
    (workspace / "copy.bin").write_bytes(bytes(block[: 2 * 1024 * 1024]))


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


def invoke(argv, directory, tracejit, policy, cache) -> dict:
    command = list(argv)
    environment = dict(os.environ)
    if tracejit is not None:
        command = [str(tracejit), "run", "--admission", str(policy), "--json", "--"] + command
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
    wall_ns = time.monotonic_ns() - started
    if tracejit is None:
        return {
            "wall_ns": wall_ns,
            "decision": "native",
            "stdout_sha256": sha(completed.stdout),
            "stderr_sha256": sha(completed.stderr),
            "exit_code": completed.returncode,
        }
    if not completed.stdout.strip().startswith(b"{"):
        raise SystemExit(
            f"tracejit did not report JSON for {argv}: "
            f"{completed.stderr.decode('utf-8', 'replace')[:400]}"
        )
    report = json.loads(completed.stdout)
    return {
        "wall_ns": wall_ns,
        "decision": report.get("cache_decision") or "unreported",
        "reason": report.get("decision_reason") or "",
        "runtime_ns": report.get("runtime_ns"),
        "stdout_sha256": sha(bytes(report.get("stdout_bytes") or [])),
        "stderr_sha256": sha(bytes(report.get("stderr_bytes") or [])),
        "exit_code": report.get("exit_code"),
    }


def measure(tracejit: Path, workspace: Path, rounds: int, specs: list[dict]) -> list[dict]:
    results = []
    for spec in specs:
        record = {
            "workload": spec["name"],
            "argv": spec["argv"],
            "declared_outputs": spec["outputs"],
            "rounds": [],
            "failures": [],
        }
        for round_index in range(rounds):
            arms = {}
            for arm, policy in (("native", None), ("always", "always"), ("adaptive", "adaptive")):
                directory = workspace / f"{spec['name']}-r{round_index}-{arm}"
                directory.mkdir()
                for name in FILES:
                    shutil.copy2(workspace / name, directory / name)
                cache = workspace / f"cache-{spec['name']}-r{round_index}-{arm}"
                invocations = []
                for _ in range(REPS):
                    prepare(directory, spec)
                    if policy is None:
                        item = invoke(spec["argv"], directory, None, None, None)
                    else:
                        item = invoke(spec["argv"], directory, tracejit, policy, cache)
                    item["outputs"] = output_state(directory, spec)
                    invocations.append(item)
                arms[arm] = {
                    "policy": policy,
                    "invocations": invocations,
                    "total_ms": round(sum(item["wall_ns"] for item in invocations) / 1e6, 3),
                }
            native = arms["native"]["invocations"]
            for arm in ("always", "adaptive"):
                for index, (expected, observed) in enumerate(zip(native, arms[arm]["invocations"])):
                    for field in ("stdout_sha256", "stderr_sha256", "exit_code"):
                        if expected[field] != observed[field]:
                            record["failures"].append(
                                f"round {round_index} {arm} invocation {index}: {field} "
                                f"{observed[field]!r} vs native {expected[field]!r}"
                            )
                    if expected["outputs"] != observed["outputs"]:
                        record["failures"].append(
                            f"round {round_index} {arm} invocation {index}: output files differ"
                        )
                if arms[arm]["invocations"][0]["decision"] not in ("MISS", "Executed", "Skipped"):
                    record["failures"].append(
                        f"round {round_index} {arm}: first decision "
                        f"{arms[arm]['invocations'][0]['decision']!r} is not a cold miss"
                    )
                if arm == "always" and any(
                    item["decision"] not in ("MISS", "HIT", "Executed", "Reused")
                    for item in arms[arm]["invocations"]
                ):
                    record["failures"].append(
                        f"round {round_index} always did not reuse: "
                        f"{[i['decision'] for i in arms[arm]['invocations']]}"
                    )
            record["rounds"].append(arms)
        results.append(record)
    return results


def write_payload(tracejit: Path, results: list[dict], role: str, rounds: int, out: Path) -> dict:
    payload = {
        "study": "TJ-ADMIT-002",
        "role": role,
        "reps": REPS,
        "rounds": rounds,
        "cost_unit": "wall clock ns from outside the whole process, process startup included",
        "tracejit_sha256": sha(tracejit.read_bytes()),
        "tracejit_path": str(tracejit),
        "host": host_identity(),
        "git_commit": subprocess.run(
            ["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, check=False
        ).stdout.strip(),
        "calibration": [r for r in results if r["workload"].startswith("cal-")],
        "holdout": [r for r in results if r["workload"].startswith("ho-")],
        "failures": [
            f"{r['workload']}: {failure}" for r in results for failure in r["failures"]
        ],
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, indent=2) + "\n")
    return payload


def summarise(payload: dict) -> int:
    print(f"host {payload['role']}: {payload['host']['cpu_model']} / {payload['host']['kernel']} "
          f"/ {payload['host']['cpus']} cpus")
    for row in payload["calibration"] + payload["holdout"]:
        lines = []
        for arm in ("native", "always", "adaptive"):
            totals = [r[arm]["total_ms"] for r in row["rounds"]]
            lines.append(f"{arm} {sum(totals) / len(totals):8.1f}")
        print(f"  {row['workload']:15} " + "  ".join(lines))
    if payload["failures"]:
        print("CORRECTNESS GATE FAILED", file=sys.stderr)
        for failure in payload["failures"]:
            print("  " + failure, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", default=str(ROOT / "target/release/tracejit"))
    parser.add_argument("--role", default="host-a")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--out", default="evidence/host-a.json")
    parser.add_argument("--smoke", action="store_true", help="mechanics only; writes no evidence")
    args = parser.parse_args()
    tracejit = Path(args.tracejit).resolve()
    if not tracejit.exists():
        print(f"no tracejit binary at {tracejit}", file=sys.stderr)
        return 2

    workspace = Path(os.environ.get("TJ002_SCRATCH", str(ROOT / ".tj-admit-002-scratch")))
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True)
    try:
        build(workspace)
        specs = HOLDOUT + CALIBRATION
        if args.smoke:
            specs = [{"name": "smoke-emit", "argv": ["./emit"], "outputs": []}]
            results = measure(tracejit, workspace, 1, specs)
            for record in results:
                arms = record["rounds"][0]
                print(
                    record["workload"],
                    {arm: (arms[arm]["total_ms"], [i["decision"] for i in arms[arm]["invocations"]])
                     for arm in ("native", "always", "adaptive")},
                    record["failures"],
                )
            return 0
        results = measure(tracejit, workspace, args.rounds, specs)
        payload = write_payload(tracejit, results, args.role, args.rounds, Path(args.out))
        result = summarise(payload)
        print(f"wrote {args.out}")
        return result
    finally:
        shutil.rmtree(workspace, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
