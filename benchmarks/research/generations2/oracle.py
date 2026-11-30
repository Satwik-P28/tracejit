#!/usr/bin/env python3
"""Independent state-history oracle for generation coherence (research only).

Why this module exists
----------------------
The first generation experiment judged a captured tree *torn* by comparing it against the two
end states a writer alternated between.  That is too coarse: a sequential writer creates
intermediate filesystem states, so a captured mixture may have existed at some instant even
though it never was a committed application state.  Four different questions were being
conflated.  This oracle separates them:

``point_in_time``
    Does the captured mapping equal the live tree at *some* instant?  Reconstructed from the
    writer's primitive-operation log, including states inside a commit.
``committed``
    Does it equal the tree at a commit boundary (the application-level generation the writer
    intended to expose)?
``per_file``
    Is every captured file's content a version that existed for that path at some instant?
``cross_file``
    Do the captured files satisfy the application-level relational invariant (for synthetic
    trees: one generation tag; for real trees: membership in one committed state).

The operation log is written by the writer and fsynced per operation; the oracle reads only that
log, never the writer's in-memory state and never a digest computed by the capture path.  It is
therefore an independent check rather than a self-consistency test.

A capture can be point-in-time consistent but not committed (a mixture that existed for a moment
during a commit), or committed but internally inconsistent (only if the writer itself commits
an inconsistent state).  The distinction matters: build inputs need committed consistency, and
most caching systems can at best demonstrate point-in-time consistency.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# --------------------------------------------------------------------------- #
# operation log
# --------------------------------------------------------------------------- #


@dataclass
class Op:
    seq: int
    kind: str  # "put" | "unlink"
    rel: str
    digest: str | None
    commit: int
    at_ns: int


class OpLog:
    """Append-only, fsynced record of every primitive mutation the writer performs."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_bytes(b"")
        self._ops: list[Op] = []

    def append(self, kind: str, rel: str, digest: str | None, commit: int) -> None:
        op = Op(len(self._ops) + 1, kind, rel, digest, commit, time.time_ns())
        line = json.dumps(op.__dict__, sort_keys=True).encode() + b"\n"
        with self.path.open("ab") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())
        self._ops.append(op)

    @property
    def ops(self) -> list[Op]:
        return list(self._ops)

    @classmethod
    def load(cls, path: Path) -> "OpLog":
        loaded = cls.__new__(cls)
        loaded.path = Path(path)
        loaded._ops = [Op(**json.loads(line)) for line in
                       Path(path).read_text().splitlines() if line.strip()]
        return loaded


# --------------------------------------------------------------------------- #
# writer
# --------------------------------------------------------------------------- #


class CommittingWriter:
    """Writes whole-file states commit by commit, in a caller-chosen path order.

    Each file is replaced atomically (write to a temporary + ``os.replace``), so one log entry
    corresponds to one observable content transition.  Within a commit the files are written in
    ``order``; that ordering is what makes certain captured mixtures impossible, and the oracle
    proves it from the log rather than trusting the experiment.
    """

    def __init__(self, root: Path, log_path: Path, order: list[str]):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.log = OpLog(log_path)
        self.order = list(order)
        self.commit_index = 0
        self.committed: list[dict[str, str]] = []

    def write_state(self, state: dict[str, bytes], order: list[str] | None = None,
                    commit: int | None = None) -> None:
        commit = self.commit_index + 1 if commit is None else commit
        for rel in (order or self.order):
            if rel not in state:
                continue
            path = self.root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            staging = path.with_name(path.name + ".oracle-tmp")
            payload = state[rel]
            with staging.open("wb") as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(staging, path)
            self.log.append("put", rel, sha256(payload), commit)
        self.commit_index = commit
        self.committed.append({rel: sha256(payload) for rel, payload in state.items()})

    def delete(self, rel: str, commit: int | None = None) -> None:
        commit = self.commit_index + 1 if commit is None else commit
        path = self.root / rel
        path.unlink(missing_ok=True)
        self.log.append("unlink", rel, None, commit)
        self.commit_index = commit


# --------------------------------------------------------------------------- #
# history reconstruction
# --------------------------------------------------------------------------- #


class StateHistory:
    def __init__(self, ops: list[Op]):
        self.ops = ops

    @classmethod
    def from_log(cls, path: Path) -> "StateHistory":
        return cls(OpLog.load(path).ops)

    def prefix_states(self) -> list[dict[str, str]]:
        """Every filesystem state that existed, after each primitive operation."""
        state: dict[str, str] = {}
        states = [dict(state)]
        for op in self.ops:
            if op.kind == "put":
                state[op.rel] = op.digest  # type: ignore[assignment]
            else:
                state.pop(op.rel, None)
            states.append(dict(state))
        return states

    def commit_states(self) -> list[dict[str, str]]:
        """States at commit boundaries, in commit order."""
        state: dict[str, str] = {}
        by_commit: dict[int, dict[str, str]] = {}
        for op in self.ops:
            if op.kind == "put":
                state[op.rel] = op.digest  # type: ignore[assignment]
            else:
                state.pop(op.rel, None)
            by_commit[op.commit] = dict(state)
        return [by_commit[key] for key in sorted(by_commit)]

    def paths(self) -> set[str]:
        return {op.rel for op in self.ops}


# --------------------------------------------------------------------------- #
# capture
# --------------------------------------------------------------------------- #


@dataclass
class Capture:
    digests: dict[str, str]
    contents: dict[str, bytes] = field(default_factory=dict)
    order: list[str] = field(default_factory=list)

    def tags(self) -> set[str]:
        found = set()
        for payload in self.contents.values():
            head = payload.split(b"\n", 1)[0]
            if head.startswith(b"GEN="):
                found.add(head.decode(errors="replace"))
        return found


def capture_tree(tree: Path, order: list[str], on_file=None, keep_contents: bool = True) -> Capture:
    """Read files in ``order``; ``on_file(index)`` runs after the read (deterministic schedule)."""
    digests: dict[str, str] = {}
    contents: dict[str, bytes] = {}
    for index, rel in enumerate(order):
        payload = (tree / rel).read_bytes()
        digests[rel] = sha256(payload)
        if keep_contents:
            contents[rel] = payload
        if on_file is not None:
            on_file(index)
    return Capture(digests, contents, list(order))


# --------------------------------------------------------------------------- #
# verdicts
# --------------------------------------------------------------------------- #


def classify(capture: Capture, history: StateHistory) -> dict:
    prefixes = history.prefix_states()
    commits = history.commit_states()
    point_in_time = any(state == capture.digests for state in prefixes)
    committed = any(state == capture.digests for state in commits)
    per_file = all(
        any(state.get(rel) == digest for state in prefixes)
        for rel, digest in capture.digests.items()
    )
    tags = capture.tags()
    # The synthetic invariant: every file names the generation it belongs to.  A capture whose
    # files name different generations is internally inconsistent regardless of what the
    # filesystem held at any instant.
    cross_file = (len(tags) <= 1) if tags else committed
    if committed:
        verdict = "committed"
    elif point_in_time:
        verdict = "point_in_time_only"
    elif per_file:
        verdict = "torn_constituents_valid"
    else:
        verdict = "invalid_constituents"
    return {
        "point_in_time": point_in_time,
        "committed": committed,
        "per_file": per_file,
        "cross_file": cross_file,
        "tags": sorted(tags),
        "verdict": verdict,
        "prefix_states": len(prefixes),
        "commit_states": len(commits),
    }


def prove_impossible(capture: Capture, history: StateHistory) -> dict:
    """Show the capture matches no state that ever existed, from the operation log alone."""

    verdict = classify(capture, history)
    return {
        "never_existed": not verdict["point_in_time"],
        "never_committed": not verdict["committed"],
        "evidence": {
            "prefix_states_checked": verdict["prefix_states"],
            "commit_states_checked": verdict["commit_states"],
            "writer_order": [op.rel for op in history.ops if op.commit == max(
                (o.commit for o in history.ops), default=0)][:8],
        },
    }
