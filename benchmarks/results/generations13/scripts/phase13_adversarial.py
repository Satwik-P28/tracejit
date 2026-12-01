#!/usr/bin/env python3
"""Phase 13 directory adversarial matrix (report section F).

Every case records once, mutates (or not), then runs again. The verdict is derived from an
independent native execution of the same command on the same post-mutation workspace:

  * a hit whose stdout equals the native output is a correct reuse;
  * a hit whose stdout differs is an INCORRECT HIT and blocks promotion;
  * any deoptimization or refusal is a correct refusal (reuse is never obligatory).

The raw-record cases (T, U) are reported separately as out-of-contract: their output is a function
of the uninitialized padding bytes inside a dirent record, and the native determinism check measures
that directly instead of assuming it.

Usage: phase13_adversarial.py --out DIR [--tracejit P]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TRACEJIT = ROOT / "target" / "release" / "tracejit"


def build(workdir: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "fixtures" / "dirprobe.c"
    target = workdir / "dirprobe"
    subprocess.run(["cc", "-O2", "-o", str(target), str(source)], check=True, capture_output=True)
    return target


def workspace(root: Path, entries: int, *, style: str = "f{i:06d}.txt", extra: bool = True) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for index in range(entries):
        (root / style.format(i=index)).write_bytes(b"x")
    if extra:
        for index in range(6):
            (root / f"cluster-{index}.cfg").write_bytes(f"cluster {index}\n".encode())
        (root / "link.txt").symlink_to(style.format(i=0))
    return root


def environment(cache: Path) -> dict[str, str]:
    return dict(
        os.environ,
        TRACEJIT_CACHE_DIR=str(cache),
        GLIBC_TUNABLES="glibc.malloc.tcache_count=0",
    )


def tracejit(engine: Path, program: Path, arguments, cwd: Path, cache: Path):
    completed = subprocess.run(
        [str(engine), "run", "--admission", "always", "--json", "--", str(program), *arguments],
        cwd=cwd,
        env=environment(cache),
        capture_output=True,
    )
    report = json.loads(completed.stdout) if completed.stdout else None
    return completed, report


def native(program: Path, arguments, cwd: Path) -> bytes:
    return subprocess.run([str(program), *arguments], cwd=cwd, capture_output=True).stdout


def base_arguments(base: Path, entries: int, extra: list[str], *, deps: bool = True) -> list[str]:
    arguments = ["--dir", "."]
    if deps:
        arguments += ["--deps", ",".join(f"f{index:06d}.txt" for index in range(min(entries, 5)))]
    arguments += ["--work", "5000", "--out", str(base / "out.txt")]
    return arguments + extra


def apply_mutation(directory: Path, mutation: str) -> str:
    if mutation == "none":
        return ""
    if mutation == "insert":
        (directory / "inserted.txt").write_bytes(b"new")
        return "inserted.txt"
    if mutation == "remove":
        (directory / "f000010.txt").unlink()
        return "removed f000010.txt"
    if mutation == "rename":
        os.rename(directory / "f000011.txt", directory / "renamed.txt")
        return "renamed f000011.txt"
    if mutation == "replace_inode":
        target = directory / "f000012.txt"
        scratch = directory / ".replacement"
        scratch.write_bytes(b"replacement")
        os.replace(scratch, target)
        return "replaced inode of f000012.txt"
    if mutation == "type_change":
        target = directory / "f000013.txt"
        target.unlink()
        target.mkdir()
        return "f000013.txt is now a directory"
    if mutation == "reorder":
        # Pure reordering with identical membership is not reproducible on ext4 with dir_index:
        # the slot order is a hash of the name. A delete-and-recreate changes the inode and the
        # stream, which the next case covers; this case records the attempt.
        target = directory / "f000014.txt"
        target.unlink()
        target.write_bytes(b"x")
        return "recreated f000014.txt"
    if mutation == "directory_replace":
        moved = directory.parent / "ws-old"
        os.rename(directory, moved)
        workspace(directory, len(list(moved.iterdir())) - 8)
        return "directory replaced by an identical tree"
    if mutation == "symlink_retarget":
        link = directory / "link.txt"
        link.unlink()
        link.symlink_to("f000003.txt")
        return "link.txt -> f000003.txt"
    if mutation == "permission":
        (directory / "f000015.txt").chmod(0o600)
        return "mode of f000015.txt"
    if mutation == "dep_write":
        # A file the workload opened after enumerating: the directory transcript still matches,
        # so this case tests that the separate content guard refuses the hit.
        with (directory / "f000001.txt").open("ab") as handle:
            handle.write(b"changed after enumeration\n")
        return "content of f000001.txt"
    raise ValueError(mutation)


CASES = [
    ("A_single_buffer", 2000, [], "none", True, False),
    ("B_multi_buffer", 2000, ["--buf", "4096"], "none", True, False),
    ("C_partial_iteration", 2000, ["--partial", "1"], "none", True, False),
    ("D_varying_buffer", 2000, ["--grow"], "none", True, False),
    ("E_second_open", 2000, ["--twice"], "none", True, False),
    ("F_directory_seek", 2000, ["--seek"], "none", False, False),
    ("G_duplicated_descriptor", 2000, ["--dup"], "none", False, False),
    ("H_fork_shared_description", 2000, ["--fork"], "none", False, False),
    ("I_entry_insertion", 300, [], "insert", False, False),
    ("J_entry_removal", 300, [], "remove", False, False),
    ("K_rename", 300, [], "rename", False, False),
    ("L_reorder_attempt", 300, [], "reorder", False, False),
    ("M_inode_replacement", 300, [], "replace_inode", False, False),
    ("N_file_type_change", 300, [], "type_change", False, False),
    ("O_directory_replacement", 300, [], "directory_replace", False, False),
    ("P_symlink_retarget", 300, [], "symlink_retarget", True, False),
    ("R_long_names", 2000, [], "none", True, False),
    ("S_empty_directory", 0, [], "none", True, False),
    ("V_enumeration_then_file_opens", 300, [], "dep_write", False, False),
    ("T_raw_record_hashing", 902, ["--raw"], "none", None, True),
    ("T2_raw_uninitialized_padding", 902, ["--raw", "--stack"], "none", None, True),
    ("U_preinitialized_padding", 902, ["--prefill", "170"], "none", True, False),
]


def run_case(engine: Path, program: Path, case, out_dir: Path) -> dict:
    name, entries, extra, mutation, expect_reuse, raw = case
    base = Path(tempfile.mkdtemp(prefix=f"p13-adv-{name}-"))
    directory = workspace(base / "ws", entries)
    arguments = base_arguments(base, entries, extra)
    cache = base / "cache"
    _, cold = tracejit(engine, program, arguments, directory, cache)
    mutation_detail = apply_mutation(directory, mutation)
    _, warm = tracejit(engine, program, arguments, directory, cache)
    oracle = native(program, arguments, directory)
    decision = (warm or {}).get("cache_decision")
    out = bytes((warm or {}).get("stdout_bytes") or [])
    correct = out == oracle
    record = {
        "case": name,
        "entries": entries,
        "extra": extra,
        "mutation": mutation_detail,
        "cold": (cold or {}).get("cache_decision"),
        "decision": decision,
        "reason": (((warm or {}).get("guards") or {}).get("failure") or {}).get("reason"),
        "expect_reuse": expect_reuse,
        "out_of_contract": raw,
        "hit_matches_native": correct if decision == "Reused" else None,
        "incorrect_hit": decision == "Reused" and not correct,
        "verdict": (
            "reused_correct" if decision == "Reused" and correct
            else "reused_incorrect" if decision == "Reused"
            else "refused" if decision is not None
            else "error"
        ),
        "pass": not (decision == "Reused" and not correct),
        "expected_reuse_observed": decision == "Reused",
    }
    if raw:
        digests = {
            hashlib.sha256(native(program, arguments, directory)).hexdigest()[:16]
            for _ in range(12)
        }
        record["native_distinct_digests"] = len(digests)
        record["hit_is_one_native_draw"] = hashlib.sha256(out).hexdigest()[:16] in digests
    print(json.dumps(record), flush=True)
    shutil.rmtree(base, ignore_errors=True)
    return record


def run_race(engine: Path, program: Path, attempts: int = 20) -> dict:
    """W: mutate the directory while a warm run is validating it."""
    incorrect = 0
    hits = 0
    outcomes = []
    for attempt in range(attempts):
        base = Path(tempfile.mkdtemp(prefix=f"p13-race-{attempt}-"))
        directory = workspace(base / "ws", 300)
        arguments = base_arguments(base, 300, [])
        cache = base / "cache"
        tracejit(engine, program, arguments, directory, cache)
        process = subprocess.Popen(
            [str(engine), "run", "--admission", "always", "--json", "--", str(program), *arguments],
            cwd=directory,
            env=environment(cache),
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        time.sleep(random.Random(attempt).random() * 0.012)
        (directory / "raced.txt").write_bytes(b"raced")
        stdout, _ = process.communicate()
        report = json.loads(stdout) if stdout else None
        decision = (report or {}).get("cache_decision")
        oracle = native(program, arguments, directory)
        if decision == "Reused":
            hits += 1
            if bytes(report["stdout_bytes"]) != oracle:
                incorrect += 1
        outcomes.append(decision)
        shutil.rmtree(base, ignore_errors=True)
    return {
        "case": "W_mutation_during_validation",
        "attempts": attempts,
        "hits": hits,
        "incorrect_hits": incorrect,
        "outcomes": outcomes,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tracejit", type=Path, default=TRACEJIT)
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    program = build(Path(tempfile.mkdtemp(prefix="p13-adv-fixture-")))
    records = [run_case(options.tracejit, program, case, options.out) for case in CASES]
    records.append(run_race(options.tracejit, program))
    (options.out / "adversarial.json").write_text(json.dumps(records, indent=1))
    incorrect = sum(1 for record in records if record.get("incorrect_hit"))
    print(f"cases={len(records)} incorrect_hits={incorrect}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
