#!/usr/bin/env python3
"""Adversarial suite: concurrent modification at every boundary of generation-bound reuse.

Hypothesis under test (docs/research/GENERATION_BOUND_EXECUTION_SPEC.md):

  H1  Bind reuse to an immutable generation of the automatically discovered dependency set.
      **Falsified if** any interleaving produces an observation that differs from native
      execution against that generation.

  H2  The live-workspace arm still serves stale bytes when the mutation lands after guard
      validation (the v0.3.0-beta.1 residual race).  This arm is the positive control: a
      harness that cannot reproduce the documented failure cannot certify a fix for it.

Arms
----
``live``             TraceJIT guarded reuse in the live workspace (published baseline).
``generation_copy``  discovered inputs copied into a content-addressed generation (candidate A).
``generation_link``  discovered inputs hard-linked into a generation (candidate A', unsafe).
``manifest_only``    no materialisation: re-hash the live tree, replay if the digest matches
                     (candidate D, the content-hash manifest baseline).

Boundaries
----------
``before_validation``  ``TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH`` (product hook, one fixed payload).
``after_validation``   ``TRACEJIT_TEST_RESTORE_PAUSE_PATH`` + ``_MARKER`` handshake: TraceJIT
                       blocks after the surviving guard pass and before applying the output.
``during_run``         an uncooperative writer races the whole reuse path.
``during_construction`` a writer races generation construction / the cold trace.

Every case is oracle-checked against native execution, and the number of interleavings is
recorded, not asserted.  Zero observed failures is not a proof of correctness.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))

import genlib  # noqa: E402

MUTATIONS = [
    "same_size_rewrite",
    "same_mtime_rewrite",
    "atomic_replace",
    "rename_swap",
    "unlink",
    "directory_mutation",
    "symlink_replacement",
    "hardlink_modification",
    "writable_fd",
    "concurrent_writers",
    "interrupted_construction",
]

ARMS = ["live", "generation_copy", "generation_link", "manifest_only"]

STATE_A = {"a.txt": b"A0\n", "b.txt": b"B0\n", "sub/c.txt": b"C0\n"}
STATE_B = {"a.txt": b"A1\n", "b.txt": b"B1\n", "sub/c.txt": b"C1\n"}
#: The fixed payload the product's pre-validation hook writes.
HOOK_STATE = {"a.txt": b"TOCTOU-MUTATED\n", "b.txt": b"B0\n", "sub/c.txt": b"C0\n"}


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #


def make_tree(root: Path, state: dict[str, bytes]) -> Path:
    tree = root / "tree"
    shutil.rmtree(tree, ignore_errors=True)
    (tree / "sub").mkdir(parents=True)
    for rel, payload in state.items():
        path = tree / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    if not (tree / "link").is_symlink():
        (tree / "link").unlink(missing_ok=True)
        os.symlink("a.txt", tree / "link")
    (tree / "hard").unlink(missing_ok=True)
    os.link(tree / "b.txt", tree / "hard")
    return tree


def apply_mutation(tree: Path, kind: str, state: dict[str, bytes] = STATE_B) -> str:
    """Apply one mutation to ``tree`` and return the mutation actually performed."""

    if kind == "same_size_rewrite":
        for rel, payload in state.items():
            (tree / rel).write_bytes(payload)
    elif kind == "same_mtime_rewrite":
        original = (tree / "a.txt").stat().st_mtime_ns
        (tree / "a.txt").write_bytes(state["a.txt"])
        os.utime(tree / "a.txt", ns=(original, original))
    elif kind == "atomic_replace":
        staging = tree / ".a.tmp"
        staging.write_bytes(state["a.txt"])
        os.replace(staging, tree / "a.txt")
    elif kind == "rename_swap":
        os.replace(tree / "a.txt", tree / "a.old")
        (tree / "a.txt").write_bytes(state["a.txt"])
    elif kind == "unlink":
        (tree / "sub/c.txt").unlink(missing_ok=True)
    elif kind == "directory_mutation":
        (tree / "sub/d.txt").write_bytes(b"D0\n")
    elif kind == "symlink_replacement":
        (tree / "link").unlink(missing_ok=True)
        os.symlink("b.txt", tree / "link")
    elif kind == "hardlink_modification":
        (tree / "hard").write_bytes(state["b.txt"])
    elif kind == "writable_fd":
        (tree / "a.txt").write_bytes(state["a.txt"])
    elif kind == "concurrent_writers":
        for offset in range(3):
            (tree / "a.txt").write_bytes(state["a.txt"] + bytes([48 + offset]))
    else:
        raise ValueError(kind)
    return kind


def snapshot(root: Path) -> Path:
    """A private copy of the live tree, used to compute the native oracle."""

    destination = root / "snapshot"
    shutil.rmtree(destination, ignore_errors=True)
    shutil.copytree(root / "tree", destination, symlinks=True)
    return destination


# --------------------------------------------------------------------------- #
# oracles and observations
# --------------------------------------------------------------------------- #


def native_digest(binary: Path, tree: Path, scratch: Path) -> dict:
    output = scratch / "oracle.txt"
    output.unlink(missing_ok=True)
    result = genlib.run([str(binary), str(tree), str(output)], scratch)
    digest = genlib.sha256_file(output) if output.is_file() else None
    return {"exit": result["exit"], "output": digest,
            "stdout": genlib.hashlib.sha256(result["stdout"].encode()).hexdigest()}


def observe(workspace: Path, run_result: dict) -> dict:
    output = workspace / "out.txt"
    return {
        "exit": run_result["exit"],
        "output": genlib.sha256_file(output) if output.is_file() else None,
        "stdout": genlib.hashlib.sha256(run_result["stdout"].encode()).hexdigest(),
    }


# --------------------------------------------------------------------------- #
# arms
# --------------------------------------------------------------------------- #


class Arm:
    """One reuse policy with a cold-populate and a measured invocation."""

    def __init__(self, name: str, binary: Path, workspace: Path, store: Path, cache: Path):
        self.name = name
        self.binary = binary
        self.workspace = workspace
        self.store = store
        self.cache = cache
        self.generation: dict | None = None
        self.manifest: dict | None = None
        self.output = workspace / ("out.txt" if name in {"live", "manifest_only"}
                                   else "publish.out")

    # -- shared helpers ---------------------------------------------------- #

    def _tracejit_argv(self, input_path: Path) -> list[str]:
        return [str(self.binary), "run", "--contract", genlib.CONTRACT, "--",
                str(HERE / "genwalk"), str(input_path), str(self.output)]

    def _populate(self, cwd: Path, input_path: Path, runs: int = 2) -> None:
        # Population must use the same cwd and argv as the measured invocation, because the
        # working directory is part of the execution identity.
        for _ in range(runs):
            self.output.unlink(missing_ok=True)
            genlib.run(self._tracejit_argv(input_path), cwd, genlib.env_for(self.cache))
        self.output.unlink(missing_ok=True)

    def prepare(self) -> dict:
        raise NotImplementedError

    def invoke(self, boundary: str, mutation: str, marker: Path) -> dict:
        raise NotImplementedError


class LiveArm(Arm):
    def prepare(self) -> dict:
        tree = self.workspace / "tree"
        self._populate(self.workspace, tree)
        return {"mode": "live", "input": str(tree)}

    def invoke(self, boundary: str, mutation: str, marker: Path) -> dict:
        tree = self.workspace / "tree"
        argv = self._tracejit_argv(tree)
        env = genlib.env_for(self.cache)
        cwd = self.workspace

        if boundary == "before_validation":
            env["TRACEJIT_TEST_PRE_RESTORE_MUTATE_PATH"] = str(tree / "a.txt")
            return genlib.run(argv, cwd, env)

        if boundary == "after_validation":
            env["TRACEJIT_TEST_RESTORE_PAUSE_PATH"] = str(self.output)
            env["TRACEJIT_TEST_RESTORE_PAUSE_MARKER"] = str(marker)
            process = subprocess.Popen(argv, cwd=cwd, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            paused = wait_for(Path(str(marker) + ".paused"), 20, process)
            if paused:
                apply_mutation(tree, mutation)
                Path(str(marker) + ".resume").write_text("go")
            stdout, stderr = process.communicate(timeout=120)
            return {"exit": process.returncode, "stdout": stdout.decode(errors="replace"),
                    "stderr": stderr.decode(errors="replace"), "paused": paused,
                    "maxrss_kb": 0, "seconds": 0.0}

        return genlib.run(argv, cwd, env)


class GenerationArm(Arm):
    strategy = "copy"

    def prepare(self) -> dict:
        tree = self.workspace / "tree"
        discovered = genlib.discover(self.binary, self.workspace,
                                     [str(HERE / "genwalk"), str(tree), str(self.output)],
                                     self.cache)
        self.inputs = discovered["inputs"]
        digest, entries, _ = genlib.hot_digest(self.workspace, self.inputs)
        self.generation = genlib.build(self.store, self.workspace, entries, self.strategy)
        self.entries = entries
        self._populate(Path(self.generation["path"]), Path(self.generation["path"]) / "tree")
        return {"mode": self.strategy, "digest": digest, "inputs": self.inputs,
                "generation": self.generation}

    def invoke(self, boundary: str, mutation: str, marker: Path) -> dict:
        generation = Path(self.generation["path"])
        argv = self._tracejit_argv(generation / "tree")
        env = genlib.env_for(self.cache)
        cwd = generation

        if boundary == "after_validation":
            env["TRACEJIT_TEST_RESTORE_PAUSE_PATH"] = str(self.output)
            env["TRACEJIT_TEST_RESTORE_PAUSE_MARKER"] = str(marker)
            process = subprocess.Popen(argv, cwd=cwd, env=env,
                                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            paused = wait_for(Path(str(marker) + ".paused"), 20, process)
            if paused:
                apply_mutation(self.workspace / "tree", mutation)
                Path(str(marker) + ".resume").write_text("go")
            stdout, stderr = process.communicate(timeout=120)
            result = {"exit": process.returncode, "stdout": stdout.decode(errors="replace"),
                      "stderr": stderr.decode(errors="replace"), "paused": paused,
                      "maxrss_kb": 0, "seconds": 0.0}
        else:
            result = genlib.run(argv, cwd, env)

        self.publish()
        return result

    def publish(self) -> None:
        if self.output.is_file():
            genlib.publish(self.output, self.workspace / "out.txt")


class LinkArm(GenerationArm):
    strategy = "hardlink"


class ManifestArm(Arm):
    """Content-hash manifest baseline: validate the live tree, then replay the cached output."""

    RELS = ["a.txt", "b.txt", "sub/c.txt", "link", "hard"]

    def prepare(self) -> dict:
        tree = self.workspace / "tree"
        entries = genlib.scan(tree, self.RELS)
        digest = genlib.manifest_digest(entries)
        self.manifest = {"digest": digest, "entries": [e.as_dict() for e in entries]}
        output = self.workspace / "out.txt"
        output.unlink(missing_ok=True)
        genlib.run([str(HERE / "genwalk"), str(tree), str(output)], self.workspace)
        self.cached = output.read_bytes() if output.is_file() else b""
        output.unlink(missing_ok=True)
        return {"mode": "manifest", "digest": digest,
                "inputs": [entry["rel"] for entry in self.manifest["entries"]]}

    def invoke(self, boundary: str, mutation: str, marker: Path) -> dict:
        tree = self.workspace / "tree"
        digest = genlib.manifest_digest(genlib.scan(tree, self.RELS))
        hit = digest == self.manifest["digest"]
        # The race: validate, then (in a real client) publish the cached output.  A mutation
        # between those steps is not observed by a hash check that already finished.
        if boundary == "after_validation" and hit:
            apply_mutation(tree, mutation)
            hit = True  # the check already passed; the mutation is after it
        elif not hit and boundary not in {"during_run", "during_construction"}:
            apply_mutation(tree, mutation)

        if hit:
            (self.workspace / "out.txt").write_bytes(self.cached)
            return {"exit": 0, "stdout": "", "stderr": "", "hit": True,
                    "maxrss_kb": 0, "seconds": 0.0}
        output = self.workspace / "out.txt"
        output.unlink(missing_ok=True)
        result = genlib.run([str(HERE / "genwalk"), str(tree), str(output)], self.workspace)
        return result


def race_writer(tree: Path, stop: threading.Event) -> None:
    """An uncooperative writer: no lock, no protocol, no cooperation with the cache."""

    index = 0
    while not stop.is_set():
        try:
            payload = STATE_B["a.txt"] if index % 2 == 0 else STATE_A["a.txt"]
            (tree / "a.txt").write_bytes(payload)
        except OSError:
            return
        index += 1
        time.sleep(0.001)


def generation_state(manifest_path: Path) -> str:
    """Which consistent writer state a generation's *content* equals, or ``torn``.

    Only content digests and symlink targets are compared.  Directory metadata legitimately
    differs between a live tree and a private copy of the same state, so including it would
    classify every coherent generation as torn.
    """

    recorded = json.loads(manifest_path.read_text())
    files = {entry["rel"]: entry["digest"] for entry in recorded["entries"]
             if entry["kind"] == "file" and entry["rel"].startswith("tree/")}
    for name, state in (("A", STATE_A), ("B", STATE_B)):
        if all(files.get(f"tree/{rel}") == genlib.hashlib.sha256(payload).hexdigest()
               for rel, payload in state.items()):
            return name
    return "torn"


def wait_for(path: Path, timeout: float, process: subprocess.Popen | None = None) -> bool:
    """Wait for the product's pause marker, but stop as soon as the run exits without pausing."""

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return True
        if process is not None and process.poll() is not None:
            return False
        time.sleep(0.005)
    return False


# --------------------------------------------------------------------------- #
# coherence: can construction capture a state that never existed?
# --------------------------------------------------------------------------- #


def coherence(store: Path, root: Path, harness: Path, attempts: int = 40,
              verify_and_retry: bool = False) -> dict:
    """Race generation construction against a writer that alternates two consistent states.

    A generation is *coherent* only if its materialised content matches its own manifest, and
    that manifest equals one of the two states the writer ever produces.  A torn generation is
    one that matches neither: a state that never existed, captured by copying files while the
    writer moved between them.  With ``verify_and_retry`` the protocol re-hashes the materialised
    generation and rebuilds until the manifest matches, which is the only repair available to a
    copy-based store.
    """

    live = root / "live"
    shutil.rmtree(live, ignore_errors=True)
    make_tree(live, STATE_A)
    stop = threading.Event()

    def writer() -> None:
        index = 0
        while not stop.is_set():
            state = STATE_A if index % 2 == 0 else STATE_B
            for rel, payload in state.items():
                try:
                    (live / "tree" / rel).write_bytes(payload)
                except OSError:
                    return
            index += 1
            time.sleep(0.001)

    thread = threading.Thread(target=writer)
    thread.start()
    torn = 0
    retries: list[int] = []
    try:
        for attempt in range(attempts):
            attempt_store = store / f"attempt-{attempt}"
            attempt_store.mkdir(parents=True, exist_ok=True)
            used = 0
            state = "torn"
            while used < 8:
                used += 1
                _, entries, _ = genlib.hot_digest(live, ["tree"], expand=True)
                generation = genlib.build(attempt_store, live, entries, "copy")
                manifest = attempt_store / f"{generation['digest']}.json"
                check = (genlib.verify(Path(generation["path"]), manifest)
                         if manifest.is_file() else {"ok": False})
                if check["ok"]:
                    state = generation_state(manifest)
                    if state != "torn" or not verify_and_retry:
                        break
                elif not verify_and_retry:
                    state = "torn"
                    break
                genlib.force_rmtree(Path(generation["path"]))
                manifest.unlink(missing_ok=True)
            retries.append(used - 1)
            if state == "torn":
                torn += 1
    finally:
        stop.set()
        thread.join()

    return {
        "attempts": attempts,
        "verify_and_retry": verify_and_retry,
        "torn_generations": torn,
        "coherent_generations": attempts - torn,
        "max_retries_observed": max(retries) if retries else 0,
        "total_retries": sum(retries),
    }


# --------------------------------------------------------------------------- #
# the suite
# --------------------------------------------------------------------------- #


def run_case(arm: Arm, mutation: str, boundary: str, workspace: Path, scratch: Path) -> dict:
    genlib.force_rmtree(workspace)
    workspace.mkdir(parents=True)
    genlib.force_rmtree(arm.store)
    arm.store.mkdir(parents=True)
    genlib.force_rmtree(arm.cache)
    make_tree(workspace, STATE_A)

    oracle_scratch = scratch / "oracle"
    shutil.rmtree(oracle_scratch, ignore_errors=True)
    oracle_scratch.mkdir(parents=True)
    pre = native_digest(HERE / "genwalk", snapshot_into(workspace, STATE_A, scratch), oracle_scratch)
    post_state = HOOK_STATE if boundary == "before_validation" else STATE_B
    post = native_digest(HERE / "genwalk", snapshot_into(workspace, post_state, scratch),
                         oracle_scratch)

    marker = scratch / "handshake"
    for suffix in (".paused", ".resume"):
        Path(str(marker) + suffix).unlink(missing_ok=True)

    stop = threading.Event()
    writer: threading.Thread | None = None
    if mutation == "interrupted_construction":
        writer = threading.Thread(target=race_writer, args=(workspace / "tree", stop))
        writer.start()

    prepared = arm.prepare()

    if mutation == "concurrent_writers" and writer is None:
        writer = threading.Thread(target=race_writer, args=(workspace / "tree", stop))
        writer.start()

    result = arm.invoke(boundary, mutation, marker)

    stop.set()
    if writer is not None:
        writer.join()
    observed = observe(workspace, result)
    decision = parse_decision(result.get("stderr", ""))

    # The contract differs by arm and must be measured, not assumed.  A generation arm is bound
    # to the generation's content *at exposure time* (which is not the pre-state for a hard-link
    # generation whose inode a writer shares).  A live-workspace run is bound to the live state.
    if isinstance(arm, GenerationArm):
        contract = native_digest(HERE / "genwalk", Path(arm.generation["path"]) / "tree",
                                 oracle_scratch)
    else:
        contract = post

    hit = decision.get("cache") == "HIT" or result.get("hit", False)
    return {
        "arm": arm.name,
        "mutation": mutation,
        "boundary": boundary,
        "paused": result.get("paused"),
        "decision": decision.get("cache"),
        "classified": decision.get("classified"),
        "hit": hit,
        "observed_output": observed["output"],
        "observed_exit": observed["exit"],
        "oracle_pre": pre["output"],
        "oracle_post": post["output"],
        "oracle_contract": contract["output"],
        # At the pre-validation boundary the product hook may not fire at all (a miss leaves the
        # tree untouched), so both the mutated and the untouched observation are admissible.
        "correct_under_contract": (
            (observed["output"] == contract["output"] and observed["exit"] == contract["exit"])
            or (boundary == "before_validation"
                and observed["output"] == pre["output"] and observed["exit"] == pre["exit"])),
        "hook_state_observed": boundary == "before_validation" and observed["output"] == post["output"],
        "correct_for_live_state": observed["output"] == post["output"],
        "oracle_applicable": isinstance(arm, GenerationArm)
                            or boundary in {"after_validation", "before_validation"},
        "stale_bytes": hit and observed["output"] != contract["output"]
                        and observed["output"] == pre["output"],
        "prepared": prepared,
    }


def snapshot_into(workspace: Path, state: dict[str, bytes], scratch: Path) -> Path:
    target = scratch / f"state-{abs(hash(tuple(sorted(state.items()))))}"
    shutil.rmtree(target, ignore_errors=True)
    make_tree(target, state)
    return target / "tree"


def parse_decision(stderr: str) -> dict:
    decision: dict[str, str] = {}
    for line in stderr.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in {"cache", "classified", "guards", "contract"}:
            decision[parts[0]] = parts[1]
    return decision


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracejit", type=Path,
                        default=Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit"))
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/generations-adversarial"))
    parser.add_argument("--output", type=Path, default=REPO / "benchmarks/results/generations/adversarial.json")
    parser.add_argument("--reps", type=int, default=5)
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--mutations", default=",".join(MUTATIONS))
    parser.add_argument("--skip-coherence", action="store_true")
    parser.add_argument("--coherence-attempts", type=int, default=40)
    args = parser.parse_args(argv)

    subprocess.run(["cc", "-O2", "-o", str(HERE / "genwalk"), str(HERE / "workload.c")], check=True)

    scratch = args.scratch
    genlib.force_rmtree(scratch)
    scratch.mkdir(parents=True)

    cases: list[dict] = []
    for arm_name in [value for value in args.arms.split(",") if value]:
        for mutation in [value for value in args.mutations.split(",") if value]:
            boundary = {"concurrent_writers": "during_run",
                        "interrupted_construction": "during_construction"}.get(
                            mutation, "after_validation")
            for rep in range(args.reps):
                workspace = scratch / "ws"
                store = scratch / "store"
                cache = scratch / "cache"
                if arm_name == "live":
                    arm: Arm = LiveArm(arm_name, args.tracejit, workspace, store, cache)
                elif arm_name == "generation_copy":
                    arm = GenerationArm(arm_name, args.tracejit, workspace, store, cache)
                elif arm_name == "generation_link":
                    arm = LinkArm(arm_name, args.tracejit, workspace, store, cache)
                else:
                    arm = ManifestArm(arm_name, args.tracejit, workspace, store, cache)
                try:
                    cases.append(run_case(arm, mutation, boundary, workspace, scratch))
                except Exception as error:  # a case that cannot run is recorded, not hidden
                    cases.append({"arm": arm_name, "mutation": mutation, "boundary": boundary,
                                  "rep": rep, "error": f"{type(error).__name__}: {error}"})
                finally:
                    for suffix in (".paused", ".resume"):
                        Path(str(scratch / "handshake") + suffix).unlink(missing_ok=True)

    # The product hook for the pre-validation boundary is a separate positive control.
    for rep in range(2):
        workspace = scratch / "ws"
        arm = LiveArm("live", args.tracejit, workspace, scratch / "store", scratch / "cache")
        try:
            cases.append(run_case(arm, "same_size_rewrite", "before_validation", workspace, scratch))
        except Exception as error:
            cases.append({"arm": "live", "mutation": "same_size_rewrite",
                          "boundary": "before_validation", "error": str(error)})

    coherence_results = []
    if not args.skip_coherence:
        # Control: with no writer, construction and verification must succeed.  Without this,
        # a "100 % torn" result could not be distinguished from a broken verifier.
        control_store = scratch / "coherence-control"
        control_store.mkdir(parents=True, exist_ok=True)
        control_live = scratch / "coherence-control-live"
        make_tree(control_live, STATE_A)
        _, control_entries, _ = genlib.hot_digest(control_live, ["tree"], expand=True)
        control_generation = genlib.build(control_store, control_live, control_entries, "copy")
        control_verification = genlib.verify(Path(control_generation["path"]),
                                             control_store / f"{control_generation['digest']}.json")
        coherence_results.append({"attempts": 1, "verify_and_retry": False,
                                  "torn_generations": int(not control_verification["ok"]),
                                  "coherent_generations": int(control_verification["ok"]),
                                  "max_retries_observed": 0, "total_retries": 0,
                                  "control": True,
                                  "state": generation_state(control_store / f"{control_generation['digest']}.json")})
        for verify_mode in (False, True):
            coherence_results.append(coherence(scratch / f"coherence-store-{verify_mode}",
                                               scratch / f"coherence-{verify_mode}", HERE,
                                               args.coherence_attempts, verify_mode))

    summary: dict[str, dict] = {}
    for case in cases:
        key = f"{case['arm']}/{case['boundary']}"
        bucket = summary.setdefault(key, {"cases": 0, "evaluated": 0, "hits": 0,
                                          "stale_bytes": 0, "correct_under_contract": 0,
                                          "correct_for_live_state": 0, "errors": 0})
        if "error" in case:
            bucket["errors"] += 1
            continue
        bucket["cases"] += 1
        bucket["hits"] += int(case["hit"])
        bucket["stale_bytes"] += int(case["stale_bytes"])
        bucket["evaluated"] += int(case.get("oracle_applicable", False))
        bucket["correct_under_contract"] += int(case["correct_under_contract"])
        bucket["correct_for_live_state"] += int(case["correct_for_live_state"])

    payload = {
        "schema": "tracejit.research.generations.adversarial/v1",
        "tracejit_version": subprocess.run([str(args.tracejit), "--version"], capture_output=True,
                                           text=True).stdout.strip(),
        "contract": genlib.CONTRACT,
        "mutations": MUTATIONS,
        "arms": ARMS,
        "interleavings": len([case for case in cases if "error" not in case]),
        "attempted": len(cases),
        "summary": summary,
        "coherence": coherence_results,
        "environment": environment(),
        "cases": cases,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: {k: v for k, v in value.items()} for key, value in summary.items()}, indent=2))
    print(json.dumps(coherence_results, indent=2))
    return 0


def environment() -> dict:
    kernel = Path("/proc/sys/kernel/osrelease").read_text().strip()
    return {"kernel": kernel, "python": sys.version.split()[0],
            "machine": os.uname().machine}


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
