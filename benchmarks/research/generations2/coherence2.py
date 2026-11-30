#!/usr/bin/env python3
"""Corrected coherence experiment: deterministic schedules and an independent history oracle.

The first experiment (``benchmarks/research/generations/adversarial_suite.py``) raced a writer
that alternated two states and compared a captured tree against those two states.  That could not
distinguish "this combination never existed" from "this combination existed for a moment inside a
commit but was never committed".  This suite fixes the methodology:

* the writer commits a sequence of states, writing files in a fixed order and logging every
  atomic replace to an fsynced operation log;
* the oracle reconstructs *every* filesystem state that existed from that log;
* deterministic schedules read a prefix of the files before a commit and the remainder after it,
  which makes the captured mixture impossible (the writer wrote the early files first, so no
  instant ever had old-early/new-late);
* a reversed schedule produces a mixture that *did* exist at an instant but was never committed,
  separating point-in-time from committed consistency;
* the four verdicts (point-in-time, committed, per-file, cross-file) are reported separately.

Strategies measured under the same schedules:

``copy``                   shutil-style copy in manifest order.
``copy_reverse``           copy in reverse order (point-in-time consistent, not committed).
``copy_manifest_before``   hash the live tree first, copy, rebuild; a mismatch is retried.
``copy_self_manifest``     build the manifest from the copy itself (self-verification tautology).
``cas``                    read files and content-address them in one pass (candidate "chunked").
``cas_verify``             read hashes first, then chunks, compare (bounded retry).
``link``                   hard-link the live files (no isolation at all).

Nothing here is imported by the product.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))

import oracle  # noqa: E402


def gen_state(k: int, files: int) -> dict[str, bytes]:
    """A consistent generation: every file carries the same tag and generation-dependent body."""

    body = hashlib.sha256(f"payload-{k}".encode()).digest()
    return {
        f"pkg/mod{i // 7}/f{i:03d}.txt": b"GEN=%d\n" % k + body + bytes([k % 251]) * (64 + i)
        for i in range(files)
    }


def order_of(state: dict[str, bytes]) -> list[str]:
    return sorted(state)


def _pace(delay: float) -> None:
    """Model a realistic per-file read cost so a capture and a writer actually overlap."""
    if delay:
        time.sleep(delay)


# --------------------------------------------------------------------------- #
# strategies (all deterministic about the order in which they touch files)
# --------------------------------------------------------------------------- #


def strategy_copy(tree: Path, dest: Path, files: list[str], on_file=None,
                  pace: float = 0.0) -> dict:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    digests = {}
    for index, rel in enumerate(files):
        _pace(pace)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tree / rel, target)
        digests[rel] = oracle.sha256(target.read_bytes())
        if on_file is not None:
            on_file(index)
    return {"digests": digests, "manifest_source": "copy"}


def strategy_copy_reverse(tree: Path, dest: Path, files: list[str], on_file=None,
                          pace: float = 0.0) -> dict:
    return strategy_copy(tree, dest, list(reversed(files)),
                         None if on_file is None else (lambda i: on_file(len(files) - 1 - i)),
                         pace)


def strategy_copy_manifest_before(tree: Path, dest: Path, files: list[str], on_file=None,
                                  retries: int = 6, pace: float = 0.0) -> dict:
    """Read the manifest first, copy, and reject a copy whose hashes drifted from it."""

    attempts = 0
    while True:
        attempts += 1
        expected = {rel: oracle.sha256((tree / rel).read_bytes()) for rel in files}
        result = strategy_copy(tree, dest, files, on_file, pace)
        if result["digests"] == expected:
            return {**result, "attempts": attempts, "manifest_source": "before-copy"}
        if attempts >= retries:
            return {**result, "attempts": attempts, "manifest_source": "before-copy",
                    "gave_up": True}


def strategy_copy_self_manifest(tree: Path, dest: Path, files: list[str], on_file=None,
                                pace: float = 0.0) -> dict:
    """The tautology: a manifest computed from the copy always matches the copy."""

    result = strategy_copy(tree, dest, files, on_file, pace)
    manifest = dict(result["digests"])
    return {**result, "attempts": 1, "manifest_source": "copy",
            "self_consistent": all(oracle.sha256((dest / rel).read_bytes()) == digest
                                   for rel, digest in manifest.items())}


def strategy_cas(tree: Path, dest: Path, files: list[str], on_file=None,
                 pace: float = 0.0) -> dict:
    """One-pass content addressing: read each file, store it under its digest."""

    shutil.rmtree(dest, ignore_errors=True)
    (dest / "blobs").mkdir(parents=True)
    digests = {}
    for index, rel in enumerate(files):
        _pace(pace)
        payload = (tree / rel).read_bytes()
        digest = oracle.sha256(payload)
        (dest / "blobs" / digest).write_bytes(payload)
        digests[rel] = digest
        if on_file is not None:
            on_file(index)
    return {"digests": digests, "manifest_source": "one-pass-read"}


def strategy_cas_verify(tree: Path, dest: Path, files: list[str], on_file=None,
                        retries: int = 6, pace: float = 0.0) -> dict:
    """Two-pass: hashes first, then bodies; a mismatch means the tree moved and is retried."""

    attempts = 0
    while True:
        attempts += 1
        first = {rel: oracle.sha256((tree / rel).read_bytes()) for rel in files}
        result = strategy_cas(tree, dest, files, on_file, pace)
        if result["digests"] == first:
            return {**result, "attempts": attempts, "manifest_source": "two-pass"}
        if attempts >= retries:
            return {**result, "attempts": attempts, "manifest_source": "two-pass",
                    "gave_up": True}


def strategy_link(tree: Path, dest: Path, files: list[str], on_file=None,
                  pace: float = 0.0) -> dict:
    shutil.rmtree(dest, ignore_errors=True)
    dest.mkdir(parents=True)
    for index, rel in enumerate(files):
        _pace(pace)
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        os.link(tree / rel, target)
        if on_file is not None:
            on_file(index)
    # Exposure digests: what a consumer of this generation would see *now*.
    return {"digests": {rel: oracle.sha256((dest / rel).read_bytes()) for rel in files},
            "manifest_source": "hardlink"}


STRATEGIES = {
    "copy": strategy_copy,
    "copy_reverse": strategy_copy_reverse,
    "copy_manifest_before": strategy_copy_manifest_before,
    "copy_self_manifest": strategy_copy_self_manifest,
    "cas": strategy_cas,
    "cas_verify": strategy_cas_verify,
    "link": strategy_link,
}


# --------------------------------------------------------------------------- #
# deterministic experiments
# --------------------------------------------------------------------------- #


def run_deterministic(strategy: str, scratch: Path, files: int = 60,
                      half_reads: bool = True, trigger: bool = True) -> dict:
    """Read the first half, commit the next generation, read the second half.

    With the writer's fixed order this mixture is impossible: by the time a late file has its new
    content, every earlier file already had its new content.  The oracle proves this from the log.
    """

    root = scratch / f"det-{strategy}"
    shutil.rmtree(root, ignore_errors=True)
    tree = root / "tree"
    tree.mkdir(parents=True)
    state_a = gen_state(1, files)
    state_b = gen_state(2, files)
    order = order_of(state_a)
    for rel, payload in state_a.items():
        (tree / rel).parent.mkdir(parents=True, exist_ok=True)
        (tree / rel).write_bytes(payload)

    log_path = root / "ops.jsonl"
    writer = oracle.CommittingWriter(tree, log_path, order)
    writer.write_state(state_a, commit=1)

    marker = {"committed": False}
    dest = root / "gen"
    reads = len(order) // 2 if half_reads else len(order) - 1

    def on_file(index: int) -> None:
        if trigger and index + 1 == reads and not marker["committed"]:
            writer.write_state(state_b, commit=2)
            marker["committed"] = True

    result = STRATEGIES[strategy](tree, dest, order, on_file)

    history = oracle.StateHistory.from_log(log_path)
    captured = oracle.Capture(result["digests"], {}, order)
    verdict = oracle.classify(captured, history)

    # What a native execution would have seen is the captured mapping itself; the oracle judges
    # it, so no self-reported tag is used here.
    return {
        "experiment": "deterministic",
        "strategy": strategy,
        "files": files,
        "commit_triggered": marker["committed"],
        "reads_before_commit": reads,
        "verdict": verdict,
        "attempts": result.get("attempts", 1),
        "gave_up": result.get("gave_up", False),
        "manifest_source": result.get("manifest_source"),
        "self_consistent": result.get("self_consistent"),
        "never_existed": not verdict["point_in_time"],
        "tag_set": verdict["tags"],
        **({"captured_digest": hashlib.sha256(
            json.dumps(result["digests"], sort_keys=True).encode()).hexdigest()}),
    }


def deterministic_suite(scratch: Path) -> list[dict]:
    rows = []
    for strategy in STRATEGIES:
        # copy_reverse is also run with a full sweep so the point-in-time-only case is visible.
        rows.append(run_deterministic(strategy, scratch))
    rows.append(run_deterministic("copy_reverse", scratch, half_reads=False))
    return rows


# --------------------------------------------------------------------------- #
# random schedules against a real writer
# --------------------------------------------------------------------------- #


def run_random(strategy: str, scratch: Path, commits: int = 12, files: int = 40,
               reps: int = 6, seed: int = 20261130, pace: float = 0.0024) -> dict:
    """Race a capture against a writer that commits a new generation continuously."""

    rng = random.Random(seed)
    torn = 0
    committed = 0
    point_only = 0
    per_file_only = 0
    attempts: list[int] = []
    errors: list[str] = []
    failed = 0
    for rep in range(reps):
        rep_torn = False
        for attempt in range(3):
            root = scratch / f"rand-{strategy}-{rep}-{attempt}"
            shutil.rmtree(root, ignore_errors=True)
            tree = root / "tree"
            tree.mkdir(parents=True)
            state = gen_state(0, files)
            order = order_of(state)
            for rel, payload in state.items():
                (tree / rel).parent.mkdir(parents=True, exist_ok=True)
                (tree / rel).write_bytes(payload)
            log_path = root / "ops.jsonl"
            writer = oracle.CommittingWriter(tree, log_path, order)
            writer.write_state(state, commit=1)
            stop = threading.Event()

            def writing() -> None:
                k = 1
                while not stop.is_set() and k < commits:
                    k += 1
                    writer.write_state(gen_state(k, files), commit=k)

            thread = threading.Thread(target=writing)
            thread.start()
            dest = root / "gen"
            failure = None
            try:
                result = STRATEGIES[strategy](tree, dest, order, pace=pace)
            except Exception as error:  # a strategy may fail outright against a racing writer
                result = {"digests": {}, "attempts": 1}
                failure = f"{type(error).__name__}: {error}"
            finally:
                stop.set()
                thread.join()
            if failure is not None:
                errors.append(failure)
                failed += 1
                break
            history = oracle.StateHistory.from_log(log_path)
            verdict = oracle.classify(oracle.Capture(result["digests"], {}, order), history)
            if verdict["committed"]:
                committed += 1
                break  # no need to retry a coherent construction
            if not rep_torn:
                rep_torn = True
                if verdict["point_in_time"]:
                    point_only += 1
                elif verdict["per_file"]:
                    per_file_only += 1
                attempts.append(result.get("attempts", 1))
            if not result.get("gave_up", False):
                break  # the strategy finished its own bounded retries; one torn case recorded
        torn += int(rep_torn)
    return {
        "experiment": "random",
        "strategy": strategy,
        "reps": reps,
        "files": files,
        "commits": commits,
        "torn": torn,
        "committed": committed,
        "point_in_time_only": point_only,
        "per_file_only": per_file_only,
        "max_attempts": max(attempts) if attempts else 1,
        "errors": failed,
        "error_detail": errors[:3],
    }


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/generations2-coherence"))
    parser.add_argument("--output", type=Path,
                        default=REPO / "benchmarks/results/generations2/coherence.json")
    parser.add_argument("--reps", type=int, default=6)
    args = parser.parse_args(argv)

    shutil.rmtree(args.scratch, ignore_errors=True)
    args.scratch.mkdir(parents=True, exist_ok=True)

    deterministic = deterministic_suite(args.scratch)
    # A control: a quiescent capture must be committed-consistent, or the oracle is broken.
    control = run_deterministic("copy", args.scratch, half_reads=False, trigger=False)
    control["experiment"] = "control"
    control["strategy"] = "copy_quiescent"

    random_rows = [run_random(strategy, args.scratch, reps=args.reps) for strategy in STRATEGIES]

    payload = {
        "schema": "tracejit.research.generations2.coherence/v1",
        "oracle": {
            "module": "benchmarks/research/generations2/oracle.py",
            "reads": "writer operation log (fsynced per atomic replace)",
            "verdicts": ["point_in_time", "committed", "per_file", "cross_file"],
        },
        "deterministic": deterministic,
        "control": control,
        "random": random_rows,
        "environment": {"kernel": Path("/proc/sys/kernel/osrelease").read_text().strip(),
                        "python": sys.version.split()[0]},
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    print(f"{'experiment':<14}{'strategy':<22}{'verdict':<26}{'never_existed':<14}{'attempts'}")
    for row in deterministic:
        print(f"det           {row['strategy']:<22}{row['verdict']['verdict']:<26}"
              f"{str(row['never_existed']):<14}{row['attempts']}")
    print(f"control       {control['strategy']:<22}{control['verdict']['verdict']}")
    for row in random_rows:
        print(f"random        {row['strategy']:<22}torn={row['torn']}/{row['reps']} "
              f"committed={row['committed']} pit_only={row['point_in_time_only']} "
              f"per_file_only={row['per_file_only']} errors={row['errors']}")
    print(f"\nwrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
