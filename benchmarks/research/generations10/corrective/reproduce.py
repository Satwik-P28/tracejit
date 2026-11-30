#!/usr/bin/env python3
"""Reproduce the v0.3.0-beta.1 hidden-channel defect against a given binary.

The published beta admitted and stored a record for a command whose nondeterministic inputs the
tracer cannot observe (the timestamp counter, `AT_RANDOM`, an observed code address), then served
that record on a later invocation. This script establishes, per fixture channel:

  * what native execution does (the outputs differ between runs);
  * what three ordinary invocations of a binary do, with no policy flags at all;
  * whether any invocation was served from a record, and whether the bytes it reported were the
    bytes a native run would have produced.

An invocation counts as an incorrect reuse only when the tool reported `Reused` *and* the output it
exposed could not have come from that execution. Because these channels are nondeterministic, the
test for "stale" is that the reused bytes repeat an earlier invocation's bytes exactly while native
runs do not.

Usage:
  reproduce.py --binary PATH [--label NAME] [--out results.json] [--runs 3]
"""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, "..", "..", "..", ".."))
FIXTURE = os.path.join(REPO, "benchmarks/research/generations6/fixtures/hidden.c")
CHANNELS = ["rdtsc", "auxv", "addr"]


def build_fixture(directory):
    binary = os.path.join(directory, "hidden")
    subprocess.run(
        ["cc", "-O2", "-o", binary, FIXTURE],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    return binary


def digest(data):
    return hashlib.blake2b(data, digest_size=16).hexdigest()


def tracejit(binary, fixture, channel, cache, runs):
    env = dict(os.environ)
    env["TRACEJIT_CACHE_DIR"] = cache
    # glibc seeds tcache with getrandom on the first allocation, which would make the fixture
    # nondeterministic for a reason unrelated to the channel under test.
    env["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"
    observations = []
    for _ in range(runs):
        completed = subprocess.run(
            [binary, "run", "--json", "--", fixture, channel],
            capture_output=True,
            env=env,
        )
        report = None
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError:
            report = None
        observations.append(
            {
                "status": completed.returncode,
                "decision": (report or {}).get("cache_decision"),
                "reuse_mode": (report or {}).get("reuse_mode"),
                "kind": (report or {}).get("kind"),
                "exit_code": (report or {}).get("exit_code"),
                "stdout_bytes": bytes((report or {}).get("stdout_bytes") or []),
                "stderr_text": completed.stderr.decode("utf-8", "replace")[-400:],
            }
        )
    return observations


def native(fixture, channel, runs):
    observations = []
    for _ in range(runs):
        completed = subprocess.run([fixture, channel], capture_output=True)
        observations.append(
            {
                "status": completed.returncode,
                "stdout_bytes": completed.stdout,
                "stderr_bytes": completed.stderr,
            }
        )
    return observations


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--out", default="")
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()

    binary = os.path.abspath(args.binary)
    if not os.path.exists(binary):
        sys.exit(f"no such binary: {binary}")
    if not os.path.exists(FIXTURE):
        sys.exit(f"missing fixture: {FIXTURE}")

    binary_sha256 = hashlib.sha256(open(binary, "rb").read()).hexdigest()
    scratch = tempfile.mkdtemp(prefix="tracejit-p10-repro-")
    try:
        fixture = build_fixture(scratch)
        channels = []
        for channel in CHANNELS:
            cache = os.path.join(scratch, f"cache-{channel}")
            native_runs = native(fixture, channel, args.runs)
            tool_runs = tracejit(binary, fixture, channel, cache, args.runs)
            native_digests = [digest(run["stdout_bytes"]) for run in native_runs]
            tool_digests = [digest(run["stdout_bytes"]) for run in tool_runs]
            decisions = [run["decision"] for run in tool_runs]
            reused = [index for index, value in enumerate(decisions) if value == "Reused"]
            stale = False
            stale_detail = None
            for index in reused:
                earlier = tool_digests[:index]
                if tool_digests[index] in earlier:
                    stale = True
                    stale_detail = (
                        f"run {index} reported bytes identical to an earlier run "
                        f"({tool_digests[index]}) while native outputs differed"
                    )
                    break
            channels.append(
                {
                    "channel": channel,
                    "native_digests": native_digests,
                    "native_differs": len(set(native_digests)) > 1,
                    "decisions": decisions,
                    "reuse_modes": [run["reuse_mode"] for run in tool_runs],
                    "reused_runs": reused,
                    "tool_digests": tool_digests,
                    "stdout_lengths": [len(run["stdout_bytes"]) for run in tool_runs],
                    "exit_codes": [run["exit_code"] for run in tool_runs],
                    "incorrect_reuse": stale,
                    "incorrect_reuse_detail": stale_detail,
                    "cache_created": os.path.exists(cache),
                    "last_stderr": tool_runs[-1]["stderr_text"],
                }
            )
        result = {
            "label": args.label,
            "binary": binary,
            "binary_sha256": binary_sha256,
            "fixture": FIXTURE,
            "runs_per_channel": args.runs,
            "channels": channels,
            "any_incorrect_reuse": any(channel["incorrect_reuse"] for channel in channels),
        }
        if args.out:
            with open(args.out, "w") as handle:
                json.dump(result, handle, indent=2, sort_keys=True)
                handle.write("\n")
        print(json.dumps(result, indent=2, sort_keys=True))
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main()
