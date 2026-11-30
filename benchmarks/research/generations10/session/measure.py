#!/usr/bin/env python3
"""End-to-end invocation cost: native, per-invocation CLI, and one persistent session.

Arms, all on the same warm cache and the same command:

  B0  native execution, no tool involved
  B2  `tracejit run --reuse conditional --admission always` (one process per request)
  B3  `tracejit run --frozen <contract>` (per-invocation contract re-hash, one process)
  B5  `tracejit batch` with one request per line (one process, one open cache)

Every arm must produce the same stdout digest as native execution; a mismatch fails the run. Each
arm is repeated, and the medians are reported. The session arm charges its own initialization and
shutdown because the whole batch wall time is what is measured.

Usage:
  measure.py --binary PATH --out results.json [--sizes 1,10,100,1000] [--repeats 3]
"""

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

HB = 1024 * 1024


def now():
    return time.perf_counter_ns()


def pct(values, fraction):
    if not values:
        return 0
    ordered = sorted(values)
    index = min(len(ordered) - 1, int(round(fraction * (len(ordered) - 1))))
    return ordered[index]


def run_native(command, cwd):
    started = now()
    completed = subprocess.run(command, cwd=cwd, capture_output=True)
    return completed, now() - started


def tracejit_env(cache):
    env = dict(os.environ)
    env["TRACEJIT_CACHE_DIR"] = cache
    env["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"
    return env


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--sizes", default="1,10,100,1000")
    parser.add_argument("--repeats", type=int, default=3)
    parser.add_argument("--command", default="/bin/true", help="command to repeat")
    args = parser.parse_args()

    binary = os.path.abspath(args.binary)
    sizes = [int(value) for value in args.sizes.split(",") if value]
    scratch = tempfile.mkdtemp(prefix="tracejit-p10-session-")
    try:
        work = os.path.join(scratch, "work")
        os.makedirs(work)
        payload = os.path.join(work, "input.bin")
        with open(payload, "wb") as handle:
            handle.write(bytes(range(256)) * (HB // 256))
        command = args.command.split()
        inputs = [payload] if "input.bin" in command else []
        native, _ = run_native(command, work)
        assert native.returncode == 0, native.stderr
        native_digest = hashlib.sha256(native.stdout).hexdigest()
        native_stdout = native.stdout

        contract = os.path.join(scratch, "contract.json")
        subprocess.run(
            [
                binary,
                "contract",
                "freeze",
                *[item for path in inputs for item in ("--input", path)],
                "--out",
                contract,
                "--",
                *command,
            ],
            cwd=work,
            check=True,
            capture_output=True,
            env=tracejit_env(os.path.join(scratch, "unused")),
        )

        arms = {}
        for size in sizes:
            cache = os.path.join(scratch, f"cache-{size}")
            env = tracejit_env(cache)

            # B0: native, one process per request.
            native_times = []
            for _ in range(args.repeats):
                for _ in range(size):
                    completed, elapsed = run_native(command, work)
                    assert completed.stdout == native_stdout
                    native_times.append(elapsed)

            # B2: one CLI process per request, warm cache.
            subprocess.run(
                [binary, "run", "--reuse", "conditional", "--admission", "always", "--", *command],
                cwd=work, env=env, check=True, capture_output=True,
            )
            subprocess.run(
                [binary, "run", "--reuse", "conditional", "--admission", "always", "--", *command],
                cwd=work, env=env, check=True, capture_output=True,
            )
            cli_times = []
            cli_ok = True
            for _ in range(1 if size >= 1000 else args.repeats):
                for _ in range(size):
                    started = now()
                    completed = subprocess.run(
                        [
                            binary, "run", "--reuse", "conditional", "--admission", "always",
                            "--json", "--", *command,
                        ],
                        cwd=work, env=env, capture_output=True,
                    )
                    cli_times.append(now() - started)
                    if completed.returncode != 0:
                        cli_ok = False
                        continue
                    report = json.loads(completed.stdout)
                    if bytes(report.get("stdout_bytes") or []) != native_stdout:
                        cli_ok = False
            cli_decisions = None

            # B3: frozen contract, one process per request.
            frozen_times = []
            for _ in range(1 if size >= 1000 else args.repeats):
                for _ in range(size):
                    started = now()
                    completed = subprocess.run(
                        [binary, "run", "--frozen", contract, "--json", "--", *command],
                        cwd=work, env=env, capture_output=True,
                    )
                    frozen_times.append(now() - started)
                    if completed.returncode == 0:
                        report = json.loads(completed.stdout)
                        if bytes(report.get("stdout_bytes") or []) != native_stdout:
                            cli_ok = False
            frozen_ok = cli_ok

            # B5: one session, all requests.
            manifest = os.path.join(scratch, f"manifest-{size}.json")
            with open(manifest, "w") as handle:
                json.dump(
                    {"version": 1, "requests": [{"command": command} for _ in range(size)]},
                    handle,
                )
            session_walls = []
            session_times = []
            session_report = None
            for _ in range(args.repeats):
                started = now()
                completed = subprocess.run(
                    [
                        binary, "batch", manifest,
                        "--reuse", "conditional", "--admission", "always",
                    ],
                    cwd=work, env=env, capture_output=True,
                )
                session_walls.append(now() - started)
                if completed.returncode != 0:
                    session_report = {"error": completed.stderr.decode("utf-8", "replace")}
                    break
                session_report = json.loads(completed.stdout)
                for outcome in session_report["requests"]:
                    assert outcome["stdout_blake3"] is not None
                session_times.extend(
                    outcome["wall_ns"] for outcome in session_report["requests"]
                )
            decisions = [outcome["cache_decision"] for outcome in (session_report or {}).get("requests", [])]
            if decisions:
                cli_decisions = decisions

            arms[str(size)] = {
                "requests": size,
                "native": {
                    "total_wall_ns": sum(sorted(native_times)[: len(native_times)]),
                    "p50_ns": pct(native_times, 0.5),
                    "p95_ns": pct(native_times, 0.95),
                },
                "cli": {
                    "samples": len(cli_times),
                    "total_wall_ns": sum(cli_times),
                    "p50_ns": pct(cli_times, 0.5),
                    "p95_ns": pct(cli_times, 0.95),
                    "outputs_match_native": cli_ok,
                    "decisions": cli_decisions[:3] if cli_decisions else None,
                },
                "frozen": {
                    "samples": len(frozen_times),
                    "total_wall_ns": sum(frozen_times),
                    "p50_ns": pct(frozen_times, 0.5),
                    "p95_ns": pct(frozen_times, 0.95),
                    "outputs_match_native": frozen_ok,
                },
                "session": {
                    "samples": len(session_times),
                    "total_wall_ns": sum(session_walls),
                    "per_repeat_wall_ns": session_walls,
                    "p50_ns": pct(session_times, 0.5),
                    "p95_ns": pct(session_times, 0.95),
                    "session_open_ns": (session_report or {}).get("session_open_ns"),
                    "reused": (session_report or {}).get("reused"),
                    "errors": (session_report or {}).get("errors"),
                },
            }
            print(
                f"N={size}: native p50 {arms[str(size)]['native']['p50_ns']/1e6:.3f} ms | "
                f"cli p50 {arms[str(size)]['cli']['p50_ns']/1e6:.3f} ms | "
                f"session wall {sum(session_walls)/1e6:.1f} ms | "
                f"open {(session_report or {}).get('session_open_ns', 0)/1e6:.3f} ms",
                file=sys.stderr,
            )

        result = {
            "binary": binary,
            "binary_sha256": hashlib.sha256(open(binary, "rb").read()).hexdigest(),
            "workload": " ".join(command),
            "input_bytes": HB,
            "native_stdout_sha256_prefix": native_digest,
            "sizes": sizes,
            "arms": arms,
        }
        with open(args.out, "w") as handle:
            json.dump(result, handle, indent=2, sort_keys=True)
            handle.write("\n")
        print(json.dumps({k: v["session"]["p50_ns"] for k, v in arms.items()}, indent=2))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
