#!/usr/bin/env python3
"""Adversarial differential testing: direct execution versus TraceJIT reuse.

Each case runs the same command twice under one declared contract, mutates the world between the
runs, and compares TraceJIT's bytes with a fresh native execution. A `Reused` decision whose bytes
differ from the native answer is an `incorrect_hit` and fails the run.

Mutations cover content, symlink retargeting, permissions, environment, stdin bytes,
metadata, directory replacement, truncation, append, rename and CAS corruption.
Concurrent races and executable replacement need separate controlled oracles.
Deterministic seeds; no claim of proof, only the cases listed in the report.

Non-vacuity
------------
This corpus uses shell tools, and on a host where they read process identity or entropy
every one of them is refused as `Nondeterministic`. The harness used to report `PASS` in
that situation: a refusal was labelled `ok` and the verdict only required
`incorrect_hits == 0`, so a run that never observed a single hit still claimed success.

A refused case is now `refused-or-retraced`, never `ok`; a refusal whose bytes differ
from the fresh native execution is `INCORRECT_RUN`; and the report carries
`observed_reuse_cases` and `vacuous`. `--require-reuse` makes the run fail when no hit
was observed, so CI can require a host where this corpus is meaningful.

Usage:
    python3 benchmarks/differential/fuzz.py [--seed N] [--output DIR] [--require-reuse]
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "allocator-entropy-v1"


def binary() -> Path:
    for candidate in (REPO / "target" / "release" / "tracejit", REPO / "target" / "debug" / "tracejit"):
        if candidate.is_file():
            return candidate
    sys.exit("no tracejit binary")


def env_for(cache: Path | None) -> dict:
    env = {"PATH": os.environ["PATH"], "HOME": os.environ.get("HOME", "/tmp"), "LC_ALL": "C", "TZ": "UTC"}
    if cache is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache)
        env["TRACEJIT_ADMISSION"] = "always"
    return env


def run(argv, cwd, env, stdin_bytes=b""):
    completed = subprocess.run(
        argv, cwd=cwd, env=env, input=stdin_bytes,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return {"stdout": completed.stdout, "stderr": completed.stderr, "exit": completed.returncode}


def traced(argv, cwd, env, stdin_bytes=b""):
    result = run([str(binary()), "run", "--json", "--contract", CONTRACT, "--", *argv], cwd, env, stdin_bytes)
    try:
        report = json.loads(result["stdout"])
    except json.JSONDecodeError:
        return None, result
    return report, result


def prepare(root: Path) -> None:
    (root / "input.txt").write_text("alpha\nbeta\ngamma\n" * 2000)
    (root / "other").mkdir()
    (root / "sub").mkdir()
    (root / "sub" / "input.txt").write_text("alpha from sub\n" * 100)
    (root / "a").mkdir()
    (root / "b").mkdir()
    (root / "a" / "input.txt").write_text("alpha from a\n" * 100)
    (root / "b" / "input.txt").write_text("alpha from b\n" * 100)
    os.symlink("a", root / "link")
    os.symlink("a/input.txt", root / "chain")


def native(argv, root, env, stdin_bytes=b""):
    return run(argv, root, env, stdin_bytes)


CASES = [
    ("sed", ["sed", "-e", "s/alpha/ALPHA/g", "input.txt"], b""),
    ("wc", ["wc", "-c", "input.txt"], b""),
    ("md5sum", ["md5sum", "input.txt"], b""),
    ("gzip", ["gzip", "-9", "-c", "input.txt"], b""),
    ("base64", ["base64", "input.txt"], b""),
    ("tr", ["tr", "a-z", "A-Z"], b"alpha beta\n"),
    ("sed-sub", ["sed", "-e", "s/alpha/ALPHA/g", "sub/input.txt"], b""),
    ("cat", ["cat", "input.txt"], b""),
    ("head", ["head", "-c", "1000", "input.txt"], b""),
    ("cut", ["cut", "-d", " ", "-f1", "input.txt"], b""),
    ("sed-range", ["sed", "-n", "1,5p", "input.txt"], b""),
    ("sort", ["sort", "-u", "input.txt"], b""),
    ("sed-link", ["sed", "-e", "s/alpha/ALPHA/g", "link/input.txt"], b""),
]


def replace_content(root: Path, rng: random.Random) -> None:
    (root / "input.txt").write_text(f"changed {rng.random()}\n" * 1500)


def repoint_symlink(root: Path, rng: random.Random) -> None:
    os.unlink(root / "link")
    os.symlink("b", root / "link")


def permissions(root: Path, rng: random.Random) -> None:
    (root / "input.txt").chmod(0o400)


def environment(root: Path, rng: random.Random) -> dict:
    return {"TZ": "Europe/Paris", "FUZZ_MARKER": str(rng.random())}


def executable_replacement(root: Path, rng: random.Random) -> None:
    shutil.copy(binary(), root / "tracejit-copy")
    (root / "tracejit-copy").write_bytes(b"\x7fELF" + os.urandom(64))


def stdin_offset(root: Path, rng: random.Random) -> bytes:
    return b"x" * 3


def touch_metadata(root: Path, rng: random.Random) -> None:
    os.utime(root / "input.txt", None)


def directory_replacement(root: Path, rng: random.Random) -> None:
    # The command reads `sub/input.txt`; replace the directory the relative path resolves through.
    shutil.rmtree(root / "sub2", ignore_errors=True)
    (root / "sub2").mkdir()
    (root / "sub2" / "input.txt").write_text("alpha from sub2\n" * 80)
    (root / "sub").rename(root / "sub-old")
    (root / "sub2").rename(root / "sub")


def truncate_input(root: Path, rng: random.Random) -> None:
    (root / "input.txt").write_text("truncated\n")


def append_input(root: Path, rng: random.Random) -> None:
    with open(root / "input.txt", "a") as handle:
        handle.write(f"appended {rng.random()}\n")


def rename_input(root: Path, rng: random.Random) -> None:
    os.rename(root / "input.txt", root / "input-moved.txt")


def concurrent_writer(root: Path, rng: random.Random) -> None:
    def writer():
        time.sleep(0.005)
        (root / "input.txt").write_text("concurrent\n" * 500)

    thread = threading.Thread(target=writer)
    thread.start()


def corrupt_object(cache: Path, rng: random.Random) -> str | None:
    objects = sorted((cache / "objects").glob("*"), key=lambda path: path.stat().st_mtime)
    if not objects:
        return None
    victim = objects[-1]
    victim.write_bytes(b"\x00" * 8)
    return victim.name


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--output", default="benchmarks/results/phase2j/differential")
    parser.add_argument(
        "--require-reuse",
        action="store_true",
        help="Fail when no case observed a hit: a refusal-only run tests nothing.",
    )
    args = parser.parse_args()
    rng = random.Random(args.seed)
    output_dir = REPO / args.output
    output_dir.mkdir(parents=True, exist_ok=True)

    root = Path(tempfile.mkdtemp(prefix="tracejit-fuzz-"))
    prepare(root)
    cache = root / "cache"
    env = env_for(cache)
    results = {"seed": args.seed, "contract": CONTRACT, "cases": [], "incorrect_hits": 0}

    for name, argv, stdin_bytes in CASES:
        cold, raw = traced(argv, root, env, stdin_bytes)
        if cold is None:
            results["cases"].append({"case": name, "status": "trace-failed",
                                     "stderr": raw["stderr"].decode(errors="replace")[:400]})
            continue
        expected = native(argv, root, env_for(None), stdin_bytes)
        warm, _ = traced(argv, root, env, stdin_bytes)
        if warm is None:
            results["cases"].append({"case": name, "status": "warm-unparsed"})
            continue
        entry = {
            "case": name,
            "classification": cold.get("classification"),
            "first_decision": cold.get("cache_decision"),
            "warm_decision": warm.get("cache_decision"),
            "first_matches_native": (bytes(cold.get("stdout_bytes") or []) == expected["stdout"] and bytes(cold.get("stderr_bytes") or []) == expected["stderr"] and cold.get("exit_code") == expected["exit"]),
            "warm_matches_native": (bytes(warm.get("stdout_bytes") or []) == expected["stdout"] and bytes(warm.get("stderr_bytes") or []) == expected["stderr"] and warm.get("exit_code") == expected["exit"]),
            "reused": warm.get("cache_decision") == "Reused",
        }
        if entry["reused"] and not entry["warm_matches_native"]:
            results["incorrect_hits"] += 1
            entry["status"] = "INCORRECT_HIT"
        elif entry["reused"]:
            entry["status"] = "ok"
        elif entry["warm_matches_native"]:
            # A refusal that produced the right bytes is neither a hit nor untested.
            entry["status"] = "refused-or-retraced"
        else:
            # A refusal that produced the *wrong* bytes is a replayed stale result.
            results["incorrect_runs"] += 1
            entry["status"] = "INCORRECT_RUN"
        results["cases"].append(entry)

    # Mutations: independent fresh workspace per pair; concurrent races need a separate oracle.
    for mutation in (replace_content, repoint_symlink, permissions, environment,
                     stdin_offset, touch_metadata, directory_replacement,
                     truncate_input, append_input, rename_input):
        for name, argv, stdin_bytes in CASES:
            if mutation is stdin_offset and name != "tr":
                continue
            if mutation is directory_replacement and name != "sed-sub":
                continue
            if mutation is repoint_symlink and name != "sed-link":
                continue
            with tempfile.TemporaryDirectory(prefix="tracejit-mutation-") as tmp:
                current_root = Path(tmp)
                prepare(current_root)
                cache = current_root / "cache"
                env = env_for(cache)
                cold, raw = traced(argv, current_root, env, stdin_bytes)
                if cold is None:
                    results["cases"].append({"case": f"{mutation.__name__}:{name}",
                                             "status": "trace-failed"})
                    continue
                changed_stdin = stdin_bytes
                native_env = env_for(None)
                if mutation is stdin_offset:
                    changed_stdin = mutation(current_root, rng)
                elif mutation is environment:
                    change = mutation(current_root, rng)
                    env.update(change)
                    native_env.update(change)
                else:
                    mutation(current_root, rng)
                expected = native(argv, current_root, native_env, changed_stdin)
                report, raw = traced(argv, current_root, env, changed_stdin)
                if report is None:
                    results["cases"].append({"case": f"{mutation.__name__}:{name}",
                                             "status": "refused-or-failed-closed"})
                    continue
                matches = (bytes(report.get("stdout_bytes") or []) == expected["stdout"]
                           and bytes(report.get("stderr_bytes") or []) == expected["stderr"]
                           and report.get("exit_code") == expected["exit"])
                decision = report.get("cache_decision")
                reused = decision == "Reused"
                incorrect = reused and not matches
                results["incorrect_hits"] += int(incorrect)
                if incorrect:
                    status = "INCORRECT_HIT"
                elif reused:
                    status = "ok"
                elif matches:
                    status = "refused-or-retraced"
                else:
                    results["incorrect_runs"] += 1
                    status = "INCORRECT_RUN"
                results["cases"].append({
                    "case": f"{mutation.__name__}:{name}",
                    "decision": decision,
                    "reused": reused,
                    "matches_native": matches,
                    "status": status,
                })

    # Corrupt a CAS object: a hit must never expose bytes that are not the stored bytes.
    cache = root / "cache-corrupt"
    env = env_for(cache)
    argv = ["md5sum", "input.txt"]
    traced(argv, root, env)
    victim = corrupt_object(cache, rng)
    expected = native(argv, root, env_for(None))
    report, raw = traced(argv, root, env)
    entry = {"case": "corrupt-object", "victim": victim, "decision": report.get("cache_decision") if report else None,
             "status": "refused-or-failed-closed"}
    if report is not None:
        actual = bytes(report.get("stdout_bytes") or [])
        if report.get("cache_decision") == "Reused" and actual != expected["stdout"]:
            entry["status"] = "INCORRECT_HIT"
            results["incorrect_hits"] += 1
        elif report.get("cache_decision") == "Reused" and actual == expected["stdout"]:
            entry["status"] = "ok"
        elif actual == expected["stdout"]:
            entry["status"] = "refused-or-retraced"
        else:
            results["incorrect_runs"] += 1
            entry["status"] = "INCORRECT_RUN"
    results["cases"].append(entry)

    results["scope"] = "deterministic contract differential; concurrent races and executable replacement excluded"
    results["observed_reuse_cases"] = sum(
        c.get("reused", False) or c.get("decision") == "Reused" for c in results["cases"]
    )
    results["harness_errors"] = sum(
        c["status"] in ("trace-failed", "warm-unparsed") for c in results["cases"]
    )
    # A run that never observed a hit cannot validate a hit. Say so in the artifact and, when
    # the caller requires a meaningful corpus, fail rather than report a vacuous PASS.
    results["vacuous"] = results["observed_reuse_cases"] == 0
    results["require_reuse"] = args.require_reuse
    output = output_dir / f"fuzz-{args.seed}.json"
    output.write_text(json.dumps(results, indent=2) + "\n")
    statuses = {}
    for case in results["cases"]:
        statuses[case["status"]] = statuses.get(case["status"], 0) + 1
    print(json.dumps({"cases": len(results["cases"]), "statuses": statuses,
                      "incorrect_hits": results["incorrect_hits"],
                      "incorrect_runs": results.get("incorrect_runs", 0),
                      "observed_reuse_cases": results["observed_reuse_cases"],
                      "vacuous": results["vacuous"]}, indent=2))
    shutil.rmtree(root, ignore_errors=True)
    if results["vacuous"]:
        print(
            "VACUOUS: no case reused on this host; this corpus measured no hit "
            "(use benchmarks/pass001/adversarial.py for a reusable C corpus)",
            file=sys.stderr,
        )
    failed = (
        results["incorrect_hits"] > 0
        or results.get("incorrect_runs", 0) > 0
        or results["harness_errors"] > 0
        or (args.require_reuse and results["vacuous"])
    )
    print("RESULT differential FAIL" if failed else "RESULT differential PASS")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
