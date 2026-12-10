"""Executable output-equivalence gate for TJ-E001 revision 1.3.1.

Rule (PROTOCOL.md section 10): a claimed reuse passes only when the delivered
observation equals the oracle observation on every required field. A missing
required observation is UNRESOLVED, never PASS. Fresh and reuse arms of a
mutating workload must start from equal relevant pre-state digests; otherwise
the trial is UNRESOLVED.

Revision 1.3.1 stores the original observation as digests of the delivered
stdout, stderr, exit status, complete file tree and complete permission
metadata. The verifier recomputes the comparison from those digests, so it does
not trust a claimed status.
"""

from __future__ import annotations

import hashlib
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, Optional, Sequence, Tuple

PASS = "PASS"
FAIL = "FAIL"
UNRESOLVED = "UNRESOLVED"
UNRESOLVED_SHA = "0" * 64

REQUIRED_FIELDS = ("stdout", "stderr", "exit_status", "entries")

MUTATING_WORKLOADS = frozenset(
    {"E001-031", "E001-035", "E001-039", "E001-126", "E001-137"}
)

OBSERVABLE_KINDS = frozenset({"file", "dir", "symlink"})


class OracleError(ValueError):
    """The oracle record or control is not usable."""


class InvalidControl(OracleError):
    """A forced-hit or forced-miss control does not meet the frozen rule."""


@dataclass(frozen=True)
class Entry:
    kind: str
    content: Optional[bytes] = None
    target: Optional[str] = None
    mode: Optional[int] = None
    uid: Optional[int] = None
    gid: Optional[int] = None
    mtime_ns: Optional[int] = None

    def __post_init__(self) -> None:
        if self.kind not in OBSERVABLE_KINDS:
            raise OracleError("unknown entry kind: %r" % (self.kind,))
        if self.kind == "symlink" and self.target is None:
            raise OracleError("a symlink entry needs its target")
        if self.kind == "file" and self.content is None:
            raise OracleError("a file entry needs its content bytes")
        for name, value in (("mode", self.mode), ("uid", self.uid), ("gid", self.gid),
                            ("mtime_ns", self.mtime_ns)):
            if value is not None and value < 0:
                raise OracleError("%s must be non-negative" % name)


@dataclass
class Observation:
    stdout: Optional[bytes] = None
    stderr: Optional[bytes] = None
    exit_status: Optional[int] = None
    # Sandbox-relative path -> entry. Absence from this map is a deletion for a
    # path that existed in the pre-state.
    entries: Optional[Dict[str, Entry]] = None

    def has(self, name: str) -> bool:
        return getattr(self, name) is not None


@dataclass
class OracleResult:
    status: str
    mismatches: Tuple[str, ...] = ()
    missing: Tuple[str, ...] = ()

    @property
    def passed(self) -> bool:
        return self.status == PASS


def content_digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prestate_digest(observation: Observation) -> str:
    """Digest of the relevant pre-state: entries, types, content, metadata."""
    h = hashlib.sha256()
    if observation.entries is None:
        raise OracleError("pre-state observation has no entries")
    for path in sorted(observation.entries):
        entry = observation.entries[path]
        h.update(path.encode())
        h.update(b"\0")
        h.update(entry.kind.encode())
        h.update(b"\0")
        if entry.content is not None:
            h.update(content_digest(entry.content).encode())
        if entry.target is not None:
            h.update(entry.target.encode())
        for value in (entry.mode, entry.uid, entry.gid, entry.mtime_ns):
            h.update(b"\0")
            h.update(str(value).encode())
        h.update(b"\n")
    return h.hexdigest()


def mode_digest(observation: Observation) -> str:
    """Digest of the complete permission metadata, independent of content."""
    h = hashlib.sha256()
    if observation.entries is None:
        raise OracleError("observation has no entries")
    for path in sorted(observation.entries):
        entry = observation.entries[path]
        record = [path, entry.kind]
        if entry.target is not None:
            record.append(entry.target)
        record.extend("" if value is None else str(value)
                      for value in (entry.mode, entry.uid, entry.gid))
        h.update("\0".join(record).encode())
        h.update(b"\n")
    return h.hexdigest()


def capture_tree(root, *, require_metadata: bool = True) -> Observation:
    """Capture the complete file tree under ``root`` as an oracle observation.

    Paths are relative to ``root``. The root directory itself is entry ``.``,
    with its own mode, owner, group and modification time. Standard streams and
    the exit status are attached by the caller.
    """
    entries: Dict[str, Entry] = {}
    base = Path(root)
    root_stat = base.lstat()
    entries["."] = Entry(kind="dir", mode=root_stat.st_mode & 0o777,
                         uid=root_stat.st_uid, gid=root_stat.st_gid,
                         mtime_ns=root_stat.st_mtime_ns)
    for current, dirnames, filenames in os.walk(base):
        current_path = Path(current)
        for name in list(dirnames):
            path = current_path / name
            relative = path.relative_to(base).as_posix()
            stat = path.lstat()
            if path.is_symlink():
                entries[relative] = Entry(kind="symlink", target=os.readlink(path),
                                          mode=stat.st_mode & 0o777, uid=stat.st_uid,
                                          gid=stat.st_gid, mtime_ns=stat.st_mtime_ns)
                dirnames.remove(name)
            else:
                entries[relative] = Entry(kind="dir", mode=stat.st_mode & 0o777,
                                          uid=stat.st_uid, gid=stat.st_gid,
                                          mtime_ns=stat.st_mtime_ns)
        for name in filenames:
            path = current_path / name
            relative = path.relative_to(base).as_posix()
            stat = path.lstat()
            if path.is_symlink():
                entries[relative] = Entry(kind="symlink", target=os.readlink(path),
                                          mode=stat.st_mode & 0o777, uid=stat.st_uid,
                                          gid=stat.st_gid, mtime_ns=stat.st_mtime_ns)
            else:
                entries[relative] = Entry(kind="file", content=path.read_bytes(),
                                          mode=stat.st_mode & 0o777, uid=stat.st_uid,
                                          gid=stat.st_gid, mtime_ns=stat.st_mtime_ns)
    if require_metadata:
        for path, entry in entries.items():
            if entry.mode is None:
                raise OracleError("captured entry has no permission metadata: %s" % path)
    return Observation(entries=entries)


def observation_record(observation: Observation) -> dict:
    """The raw stored form of one complete observation.

    Missing standard streams or entries produce empty digests, which the record
    model and the verifier treat as UNRESOLVED.
    """
    if observation.entries is None:
        tree = mode = mtimes = ""
        count = 0
    else:
        # Structure/content, permissions and modification times are stored
        # separately so the verifier can apply each to the right contract.
        tree = _structure_digest(observation)
        mode = mode_digest(observation)
        mtimes = _mtime_digest(observation)
        count = len(observation.entries)
    return {
        "stdout_sha256": (content_digest(observation.stdout)
                          if observation.stdout is not None else UNRESOLVED_SHA),
        "stderr_sha256": (content_digest(observation.stderr)
                          if observation.stderr is not None else UNRESOLVED_SHA),
        "exit_status": (observation.exit_status
                        if observation.exit_status is not None else -999),
        "tree_sha256": tree or UNRESOLVED_SHA,
        "mode_sha256": mode or UNRESOLVED_SHA,
        "mtime_sha256": mtimes or UNRESOLVED_SHA,
        "entry_count": count,
    }


def _structure_digest(observation: Observation) -> str:
    """Digest of paths, kinds, content and symlink targets only."""
    h = hashlib.sha256()
    if observation.entries is None:
        raise OracleError("observation has no entries")
    for path in sorted(observation.entries):
        entry = observation.entries[path]
        h.update(path.encode())
        h.update(b"\0")
        h.update(entry.kind.encode())
        if entry.content is not None:
            h.update(content_digest(entry.content).encode())
        if entry.target is not None:
            h.update(entry.target.encode())
        h.update(b"\n")
    return h.hexdigest()


def _mtime_digest(observation: Observation) -> str:
    """Digest of every entry's modification time, independent of content."""
    h = hashlib.sha256()
    if observation.entries is None:
        raise OracleError("observation has no entries")
    for path in sorted(observation.entries):
        entry = observation.entries[path]
        h.update(path.encode())
        h.update(b"\0")
        h.update(b"" if entry.mtime_ns is None else str(entry.mtime_ns).encode())
        h.update(b"\n")
    return h.hexdigest()


def restore_tree(source, target) -> None:
    """Replace ``target`` with an exact copy of the pristine input ``source``.

    This runs between repetitions so every invocation of a mutating workload
    starts from the same registered pre-state. It is harness setup, not an
    experimental invocation.
    """
    source, target = Path(source), Path(target)
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, symlinks=True)


def compare(
    expected: Observation,
    actual: Observation,
    *,
    required: Sequence[str] = REQUIRED_FIELDS,
    require_metadata: bool = True,
    workload_id: Optional[str] = None,
    fresh_prestate: Optional[Observation] = None,
    reuse_prestate: Optional[Observation] = None,
) -> OracleResult:
    """Compare a delivered observation with the oracle observation."""
    missing = tuple(name for name in required if not expected.has(name) or not actual.has(name))
    if missing:
        return OracleResult(status=UNRESOLVED, missing=missing,
                            mismatches=("missing required observation",))

    if fresh_prestate is None or reuse_prestate is None:
        return OracleResult(
            status=UNRESOLVED,
            mismatches=("both pre-state records are required",),
        )
    if prestate_digest(fresh_prestate) != prestate_digest(reuse_prestate):
        return OracleResult(
            status=UNRESOLVED,
            mismatches=("fresh and reuse arms started from different pre-states",),
        )

    mismatches = []

    if expected.stdout != actual.stdout:
        mismatches.append(
            "stdout differs: expected %d bytes sha256 %s, got %d bytes sha256 %s"
            % (
                len(expected.stdout or b""),
                content_digest(expected.stdout or b""),
                len(actual.stdout or b""),
                content_digest(actual.stdout or b""),
            )
        )
    if expected.stderr != actual.stderr:
        mismatches.append("stderr differs")
    if expected.exit_status != actual.exit_status:
        mismatches.append(
            "exit status differs: expected %r, got %r"
            % (expected.exit_status, actual.exit_status)
        )

    if "entries" in required:
        exp_entries = expected.entries or {}
        act_entries = actual.entries or {}
        for path in sorted(set(exp_entries) | set(act_entries)):
            if path not in act_entries:
                mismatches.append("deleted or missing entry: %s" % path)
                continue
            if path not in exp_entries:
                mismatches.append("unexpected entry: %s" % path)
                continue
            e = exp_entries[path]
            a = act_entries[path]
            if e.kind != a.kind:
                mismatches.append("type differs at %s: %s vs %s" % (path, e.kind, a.kind))
                continue
            if e.kind == "file" and e.content != a.content:
                mismatches.append(
                    "file content differs at %s: sha256 %s vs %s"
                    % (path, content_digest(e.content or b""), content_digest(a.content or b""))
                )
            if e.kind == "symlink" and e.target != a.target:
                mismatches.append(
                    "symlink target differs at %s: %r vs %r" % (path, e.target, a.target)
                )
            if require_metadata:
                if e.mode is None or a.mode is None:
                    return OracleResult(
                        status=UNRESOLVED,
                        mismatches=("missing permission metadata at %s" % path,),
                    )
                if (e.mode, e.uid, e.gid) != (a.mode, a.uid, a.gid):
                    mismatches.append(
                        "permission metadata differs at %s: %r vs %r"
                        % (path, (e.mode, e.uid, e.gid), (a.mode, a.uid, a.gid))
                    )
                # Modification time is a restored pre-state contract, not a
                # delivered-output equality: new or renamed outputs get a new
                # timestamp in every arm. Its presence is still required.
                if e.mtime_ns is None or a.mtime_ns is None:
                    return OracleResult(
                        status=UNRESOLVED,
                        mismatches=("missing modification time at %s" % path,),
                    )

    if mismatches:
        return OracleResult(status=FAIL, mismatches=tuple(mismatches))
    return OracleResult(status=PASS)


@dataclass
class ControlResult:
    kind: str
    valid: bool
    ok: bool
    reason: str


def check_forced_hit(reused: bool, known_positive: bool) -> ControlResult:
    """A known-positive control must reuse. Arbitrary commands may refuse."""
    if not known_positive:
        raise InvalidControl("a forced-hit control must be a known positive")
    return ControlResult(
        kind="forced_hit",
        valid=True,
        ok=reused,
        reason="known-positive control reused" if reused else "known-positive control did not reuse",
    )


def check_forced_miss(
    mutated: Iterable[str], observed_dependencies: Iterable[str], reused: bool
) -> ControlResult:
    """A forced miss must invalidate a dependency the record observed."""
    mutated_set = set(mutated)
    observed_set = set(observed_dependencies)
    if not mutated_set:
        raise InvalidControl("a forced-miss control must declare a mutated dependency")
    if not mutated_set <= observed_set:
        raise InvalidControl(
            "mutated dependency is not in the observed dependency set: %s"
            % ", ".join(sorted(mutated_set - observed_set))
        )
    return ControlResult(
        kind="forced_miss",
        valid=True,
        ok=not reused,
        reason="invalidated dependency correctly prevented reuse"
        if not reused
        else "reuse survived an invalidated observed dependency",
    )
