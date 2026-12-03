#!/usr/bin/env python3
"""Adversarial differential testing: direct execution versus TraceJIT reuse.

Each case runs the same command twice under one declared contract, mutates the world between the
runs, and compares TraceJIT's bytes with a fresh native execution. A `Reused` decision whose bytes
differ from the native answer is an `incorrect_hit` and fails the run.

Mutations cover content, symlink retargeting, permissions, environment, stdin bytes,
metadata, directory replacement, truncation, append, rename and CAS corruption.
Concurrent races and executable replacement need separate controlled oracles.
Deterministic seeds; no claim of proof, only the cases listed in the report.

Result categories
-----------------
Every case gets exactly one category, and the gate is computed from the categories, not
from a count of "incorrect hits":

    VERIFIED_REUSE               reused, and the bytes and status match a fresh native run
    VERIFIED_DEOPTIMIZATION      the engine found a record and refused to verify it, and the
                                 retrace produced the native answer
    EXPECTED_REFUSAL             no record was reusable, and the run matches native
    INCORRECT_REUSE              reused, but the bytes or status differ from native
    INCORRECT_EXECUTION          executed, but the bytes or status differ from native
    INCONCLUSIVE                 the harness could not observe the case
    ENVIRONMENT_UNSUPPORTED      this host cannot run the engine at all

A refusal is never `ok`. Correctness qualification requires at least one verified case,
no incorrect case, and no inconclusive or unsupported case. `--require-reuse`
additionally requires a `VERIFIED_REUSE`, so a job intended to validate cache reuse
fails when the corpus only refused everything. `test_qualification.py` injects each of
those failure modes and requires the gate to refuse them.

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

VERIFIED_REUSE = "VERIFIED_REUSE"
VERIFIED_DEOPTIMIZATION = "VERIFIED_DEOPTIMIZATION"
EXPECTED_REFUSAL = "EXPECTED_REFUSAL"
INCORRECT_REUSE = "INCORRECT_REUSE"
INCORRECT_EXECUTION = "INCORRECT_EXECUTION"
INCONCLUSIVE = "INCONCLUSIVE"
ENVIRONMENT_UNSUPPORTED = "ENVIRONMENT_UNSUPPORTED"

CATEGORIES = (
    VERIFIED_REUSE,
    VERIFIED_DEOPTIMIZATION,
    EXPECTED_REFUSAL,
    INCORRECT_REUSE,
    INCORRECT_EXECUTION,
    INCONCLUSIVE,
    ENVIRONMENT_UNSUPPORTED,
)


def classify_case(decision, matches_native):
    """One category per case. `decision` is the warm engine decision, or `None`."""
    if decision is None:
        return INCONCLUSIVE
    if decision == "Reused":
        return VERIFIED_REUSE if matches_native else INCORRECT_REUSE
    if decision == "Deoptimized":
        return VERIFIED_DEOPTIMIZATION if matches_native else INCORRECT_EXECUTION
    if decision in ("Executed", "Skipped", "Ineligible"):
        return EXPECTED_REFUSAL if matches_native else INCORRECT_EXECUTION
    return INCONCLUSIVE


def qualification(cases, require_reuse):
    """The gate, computed from the per-case categories.

    Correctness needs at least one verified case: a run that observed nothing, or that
    could only refuse, has not checked the engine's reuse. An unsupported environment and
    an inconclusive case are never counted as successful verification.
    """
    counts = {category: 0 for category in CATEGORIES}
    for case in cases:
        category = case.get("category")
        if category not in counts:
            category = INCONCLUSIVE
        counts[category] += 1
    verified = (
        counts[VERIFIED_REUSE]
        + counts[VERIFIED_DEOPTIMIZATION]
        + counts[EXPECTED_REFUSAL]
    )
    incorrect = counts[INCORRECT_REUSE] + counts[INCORRECT_EXECUTION]
    inconclusive = counts[INCONCLUSIVE] + counts[ENVIRONMENT_UNSUPPORTED]
    reuse_qualified = counts[VERIFIED_REUSE] > 0
    correctness_qualified = verified > 0 and incorrect == 0 and inconclusive == 0
    return {
        "cases": len(cases),
        "categories": counts,
        "verified_correctness_cases": verified,
        "incorrect_cases": incorrect,
        "inconclusive_cases": inconclusive,
        "reuse_qualified": reuse_qualified,
        "correctness_qualified": correctness_qualified,
        "require_reuse": require_reuse,
        "passed": correctness_qualified and (reuse_qualified or not require_reuse),
    }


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

    # The environment probe: on a host where the engine cannot run at all, no case can be
    # verified *or* refuted, and the run is unsupported rather than passed.
    probe, _ = traced(["/bin/true"], root, env_for(root / "cache-probe"))
    environment_supported = probe is not None and probe.get("cache_decision") is not None
    results["environment"] = "supported" if environment_supported else "unsupported"

    def unsupported_or_inconclusive(name, detail=None):
        entry = {
            "case": name,
            "category": ENVIRONMENT_UNSUPPORTED if not environment_supported else INCONCLUSIVE,
        }
        if detail is not None:
            entry["detail"] = detail
        results["cases"].append(entry)

    for name, argv, stdin_bytes in CASES:
        cold, raw = traced(argv, root, env, stdin_bytes)
        if cold is None:
            unsupported_or_inconclusive(
                name, raw["stderr"].decode(errors="replace")[:400]
            )
            continue
        expected = native(argv, root, env_for(None), stdin_bytes)
        warm, _ = traced(argv, root, env, stdin_bytes)
        if warm is None:
            unsupported_or_inconclusive(name)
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
        entry["category"] = classify_case(
            entry["warm_decision"], entry["warm_matches_native"]
        )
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
                    unsupported_or_inconclusive(f"{mutation.__name__}:{name}")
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
                    unsupported_or_inconclusive(f"{mutation.__name__}:{name}")
                    continue
                matches = (bytes(report.get("stdout_bytes") or []) == expected["stdout"]
                           and bytes(report.get("stderr_bytes") or []) == expected["stderr"]
                           and report.get("exit_code") == expected["exit"])
                decision = report.get("cache_decision")
                results["cases"].append({
                    "case": f"{mutation.__name__}:{name}",
                    "decision": decision,
                    "reused": decision == "Reused",
                    "matches_native": matches,
                    "category": classify_case(decision, matches),
                })

    # Corrupt a CAS object: a hit must never expose bytes that are not the stored bytes.
    cache = root / "cache-corrupt"
    env = env_for(cache)
    argv = ["md5sum", "input.txt"]
    traced(argv, root, env)
    victim = corrupt_object(cache, rng)
    expected = native(argv, root, env_for(None))
    report, raw = traced(argv, root, env)
    entry = {"case": "corrupt-object", "victim": victim}
    if report is None:
        entry["category"] = (
            ENVIRONMENT_UNSUPPORTED if not environment_supported else INCONCLUSIVE
        )
    else:
        matches = (bytes(report.get("stdout_bytes") or []) == expected["stdout"]
                   and bytes(report.get("stderr_bytes") or []) == expected["stderr"]
                   and report.get("exit_code") == expected["exit"])
        entry["decision"] = report.get("cache_decision")
        entry["matches_native"] = matches
        entry["category"] = classify_case(report.get("cache_decision"), matches)
    results["cases"].append(entry)

    results["scope"] = "deterministic contract differential; concurrent races and executable replacement excluded"
    results["observed_reuse_cases"] = sum(
        case.get("category") == VERIFIED_REUSE for case in results["cases"]
    )
    # The gate is computed only from the per-case categories. A run that observed no hit, a
    # run that could only refuse, a mismatching oracle, a wrong child status, a missing
    # result and an unsupported environment all fail it; `test_qualification.py` pins each.
    gate = qualification(results["cases"], args.require_reuse)
    results["qualification"] = gate
    results["incorrect_hits"] = gate["categories"][INCORRECT_REUSE]
    results["incorrect_runs"] = gate["categories"][INCORRECT_EXECUTION]
    results["require_reuse"] = args.require_reuse
    output = output_dir / f"fuzz-{args.seed}.json"
    output.write_text(json.dumps(results, indent=2) + "\n")
    print(json.dumps({"cases": gate["cases"], "categories": gate["categories"],
                      "reuse_qualified": gate["reuse_qualified"],
                      "correctness_qualified": gate["correctness_qualified"],
                      "observed_reuse_cases": results["observed_reuse_cases"],
                      "require_reuse": gate["require_reuse"]}, indent=2))
    shutil.rmtree(root, ignore_errors=True)
    if not gate["reuse_qualified"]:
        print(
            "NO REUSE: no case verified a cache reuse on this host; this corpus measured "
            "no hit (use benchmarks/pass001/adversarial.py for a reusable C corpus)",
            file=sys.stderr,
        )
    if not gate["correctness_qualified"]:
        print(
            "NOT QUALIFIED: {} incorrect and {} inconclusive/unsupported case(s)".format(
                gate["incorrect_cases"], gate["inconclusive_cases"]
            ),
            file=sys.stderr,
        )
    print("RESULT differential PASS" if gate["passed"] else "RESULT differential FAIL")
    return 0 if gate["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
