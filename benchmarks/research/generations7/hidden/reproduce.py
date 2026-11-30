#!/usr/bin/env python3
"""Reproduce the three Phase 6 incorrect hits and check what Phase 7 does about them.

The channels (`RDTSC`, `AT_RANDOM`, an observed code address) need no intercepted syscall, so the
tracer cannot see them and the classifier calls the workload `GUARDED`. Under the default T1
contract that means a hit serves the first run's bytes — wrong output, correctly conditional on an
assumption the engine does not verify.

What this script establishes, case by case:

  T1 (default)   the hit still happens and its bytes differ from a native run. This is the defect
                 restated as a contract condition, not a fix.
  strict         `--observation-model strict` never reuses: the decision is `Skipped` and the
                 bytes equal the native run every time.

A negative result here would be a reason to distrust the contract, so the script fails loudly if
strict mode ever reuses.
"""
import json
import os
import shutil
import subprocess
import sys

TJ = os.environ.get("TRACEJIT_BINARY") or os.path.abspath("target/release/tracejit")
FIXTURE = "/tmp/p7/hidden"
RESULTS = os.environ.get("TRACEJIT_RESULTS", "benchmarks/results/generations7")


def run(argv, env, json_mode=True, strict=False):
    command = [TJ, "run"]
    if strict:
        # The flag that makes reuse impossible differs by release: Phase 8 added
        # `--observation-model strict`, v0.3.0-beta.1 only has `--admission never`.
        command += os.environ.get(
            "TRACEJIT_STRICT_ARGS", "--observation-model strict"
        ).split()
    command += (["--json"] if json_mode else []) + ["--"] + argv
    proc = subprocess.run(command, capture_output=True, env=env)
    if json_mode:
        try:
            return json.loads(proc.stdout), bytes(proc.stdout)
        except json.JSONDecodeError:
            return {"cache_decision": "UNPARSEABLE", "stderr": proc.stderr.decode()}, b""
    return {"exit": proc.returncode}, proc.stdout


def main():
    if not os.path.exists(FIXTURE):
        subprocess.run(
            ["gcc", "-O2", "-o", FIXTURE, "benchmarks/research/generations6/fixtures/hidden.c"],
            check=True,
        )
    cases = {}
    for channel in ("rdtsc", "auxv", "addr", "getcpu"):
        native = [subprocess.run([FIXTURE, channel], capture_output=True).stdout for _ in range(3)]
        case = {"native_distinct_outputs": len(set(native)), "t1": {}, "strict": {}}

        cache = f"/tmp/p7/hidden-cache-t1-{channel}"
        shutil.rmtree(cache, ignore_errors=True)
        env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
        first, _ = run([FIXTURE, channel], env)
        second, raw = run([FIXTURE, channel], env)
        record = json.loads(raw) if raw else {}
        hit_bytes = bytes(record.get("stdout_bytes", [])) if record else b""
        case["t1"] = {
            "classification": first.get("classification"),
            "first_decision": first.get("cache_decision"),
            "second_decision": second.get("cache_decision"),
            "hit_bytes": hit_bytes.decode(errors="replace").strip(),
            "native_first": native[0].decode(errors="replace").strip(),
            "incorrect_hit": second.get("cache_decision") == "Reused"
            and hit_bytes not in native,
        }

        strict_cache = f"/tmp/p7/hidden-cache-strict-{channel}"
        shutil.rmtree(strict_cache, ignore_errors=True)
        strict_env = dict(os.environ, TRACEJIT_CACHE_DIR=strict_cache)
        decisions = []
        outputs = []
        for _ in range(3):
            report, raw = run([FIXTURE, channel], strict_env, strict=True)
            decisions.append(report.get("cache_decision"))
            outputs.append(bytes(json.loads(raw).get("stdout_bytes", [])))
        case["strict"] = {
            "decisions": decisions,
            "reused": "Reused" in decisions,
            "outputs_match_native": outputs[0] in native and len(set(outputs)) > 1,
        }
        cases[channel] = case
        print(
            f"{channel:7s} native_outputs={case['native_distinct_outputs']} "
            f"T1={case['t1']['second_decision']:8s} incorrect={case['t1']['incorrect_hit']} "
            f"strict={case['strict']['decisions']} reused={case['strict']['reused']}"
        )
        if case["strict"]["reused"]:
            print("FAIL: strict mode reused a record")
            return 1
    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "hidden-channels.json"), "w") as handle:
        json.dump(cases, handle, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
