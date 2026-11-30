#!/usr/bin/env python3
"""Immutable-generation store prototype (research only; never imported by the product).

This module is the experimental vehicle for ``docs/research/GENERATION_*.md``.  It implements

* automatic dependency discovery over ``tracejit explain --json`` (``identity.input_dependencies``);
* a Merkle manifest over a discovered dependency set (content, metadata, entries, symlinks,
  hard-link identity);
* generation construction under six candidate strategies, each with a recorded immutability
  class, so the capability of the host is measured rather than assumed;
* generation validation (re-hash) and output publication by atomic rename;
* measured subprocess execution (wall time and per-child ``ru_maxrss``).

Nothing here is wired into the product crates.  The branch ``research/immutable-generations``
is not merged to ``main`` and this module is not a supported interface.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import shutil
import stat
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

CONTRACT = "allocator-entropy-v1"
CHUNK = 1 << 20

#: FS_IOC_ENABLE_VERITY (fsverity_enable_arg, 128 bytes) and FS_IOC_GETFLAGS.
FS_IOC_ENABLE_VERITY = 0x40806685
FS_IOC_GETFLAGS = 0x80086601
FS_VERITY_FL = 0x00100000
FICLONE = 0x40049409


class Unsupported(Exception):
    """The host or filesystem cannot provide this storage strategy."""


# --------------------------------------------------------------------------- #
# digesting and manifests
# --------------------------------------------------------------------------- #


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass(frozen=True)
class Entry:
    rel: str
    kind: str  # "file" | "dir" | "symlink"
    mode: int
    mtime_ns: int
    size: int
    digest: str | None = None
    target: str | None = None
    inode: list[int] | None = None

    def as_dict(self) -> dict:
        return {
            "rel": self.rel,
            "kind": self.kind,
            "mode": self.mode,
            "mtime_ns": self.mtime_ns,
            "size": self.size,
            "digest": self.digest,
            "target": self.target,
            "inode": self.inode,
        }


def scan(source: Path, rels: Iterable[str], expand: bool = False) -> list[Entry]:
    """Describe the named paths (and their ancestors) as a deterministic manifest.

    ``expand`` walks a named directory recursively.  Without it, a directory is recorded as one
    entry (its identity, mode and mtime) and its children are only included if named explicitly —
    which is what a discovery-driven input list already does.
    """

    wanted: set[str] = set()
    for rel in rels:
        rel = rel.strip("/")
        if not rel:
            continue
        parts = rel.split("/")
        for index in range(1, len(parts) + 1):
            wanted.add("/".join(parts[:index]))

    if expand:
        for rel in sorted(wanted):
            root = source / rel
            if root.is_dir() and not root.is_symlink():
                for directory, names, files in os.walk(root):
                    for name in names + files:
                        wanted.add(os.path.relpath(os.path.join(directory, name), source))
    entries: list[Entry] = []
    for rel in sorted(wanted):
        path = source / rel
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            continue  # a negative dependency; recorded by the caller, not materialised here
        mode = stat.S_IMODE(info.st_mode)
        if stat.S_ISLNK(info.st_mode):
            entries.append(Entry(rel, "symlink", mode, info.st_mtime_ns, 0,
                                 target=os.readlink(path)))
        elif stat.S_ISDIR(info.st_mode):
            entries.append(Entry(rel, "dir", mode, info.st_mtime_ns, 0))
        elif stat.S_ISREG(info.st_mode):
            inode = [info.st_dev, info.st_ino] if info.st_nlink > 1 else None
            entries.append(Entry(rel, "file", mode, info.st_mtime_ns, info.st_size,
                                 digest=sha256_file(path), inode=inode))
        else:
            raise Unsupported(f"unsupported entry kind at {path}")
    return entries


def manifest_digest(entries: list[Entry]) -> str:
    payload = json.dumps([entry.as_dict() for entry in entries],
                         sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def hot_digest(source: Path, rels: Iterable[str], expand: bool = False
               ) -> tuple[str, list[Entry], float]:
    """Content digest of the live tree, without materialising anything (the lookup cost)."""

    started = time.monotonic()
    entries = scan(source, rels, expand)
    digest = manifest_digest(entries)
    return digest, entries, time.monotonic() - started


# --------------------------------------------------------------------------- #
# generation construction
# --------------------------------------------------------------------------- #


def _clear_write_bits(path: Path, mode: int) -> None:
    os.chmod(path, mode & ~0o222)


def _materialise(store: Path, source: Path, entries: list[Entry], destination: Path,
                 strategy: str, previous: Path | None) -> dict:
    """Create ``destination`` holding the manifest content under one strategy."""

    materialised = 0
    shared = 0
    previous_index: dict[str, Path] = {}
    if previous is not None and previous.is_dir():
        for entry in scan(previous, [e.rel for e in entries if e.kind == "file"]):
            if entry.digest:
                previous_index[entry.digest] = previous / entry.rel

    # Directories first, so children can be written into them.  Write bits are cleared only
    # after every child exists, or the next child cannot be created.
    destination.mkdir(parents=True, exist_ok=True)
    for entry in (e for e in entries if e.kind == "dir"):
        (destination / entry.rel).mkdir(parents=True, exist_ok=True)

    for entry in (e for e in entries if e.kind != "dir"):
        target = destination / entry.rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if entry.kind == "symlink":
            if target.is_symlink() or target.exists():
                target.unlink()
            os.symlink(entry.target or "", target)
            continue

        origin = source / entry.rel
        if strategy == "hardlink":
            os.link(origin, target)
        elif strategy == "reflink":
            with origin.open("rb") as src, target.open("wb") as dst:
                try:
                    fcntl.ioctl(dst.fileno(), FICLONE, src.fileno())
                except OSError as error:
                    target.unlink(missing_ok=True)
                    raise Unsupported(f"FICLONE failed: errno {error.errno}") from error
            shutil.copystat(origin, target)
        elif strategy == "incremental" and entry.digest in previous_index:
            os.link(previous_index[entry.digest], target)
            shared += entry.size
        else:
            shutil.copy2(origin, target)
            materialised += entry.size
            if strategy in {"copy", "verity", "incremental"}:
                _clear_write_bits(target, entry.mode)

        os.utime(target, ns=(entry.mtime_ns, entry.mtime_ns))

    # Directory metadata last: creating children changes mtimes, and a read-only directory
    # cannot receive a later child.
    for entry in sorted((e for e in entries if e.kind == "dir"), key=lambda e: e.rel.count("/"),
                        reverse=True):
        target = destination / entry.rel
        if strategy in {"copy", "reflink", "verity", "incremental"}:
            os.chmod(target, entry.mode & ~0o222)
        os.utime(target, ns=(entry.mtime_ns, entry.mtime_ns))

    return {"materialised_bytes": materialised, "shared_bytes": shared}


def build(store: Path, source: Path, entries: list[Entry], strategy: str = "copy",
          previous: Path | None = None) -> dict:
    """Materialise a generation.  Returns its path, digest, cost and immutability class."""

    digest = manifest_digest(entries)
    generation = store / digest
    manifest_path = store / f"{digest}.json"
    started = time.monotonic()

    # A previous attempt at this digest may have been interrupted, or may have raced a writer.
    # Verify before trusting it: a generation directory that does not match its manifest is
    # removed and rebuilt, never reused.
    if generation.is_dir() and manifest_path.is_file():
        if not verify(generation, manifest_path)["ok"]:
            force_rmtree(generation)

    if strategy == "manifest":
        result = {"materialised_bytes": 0, "shared_bytes": 0}
        immutable = "none (validation only; live files stay mutable)"
    elif strategy == "reflink":
        if generation.is_dir():
            result = {"materialised_bytes": 0, "shared_bytes": 0}
            immutable = "kernel copy-on-write isolation of file content"
        else:
            result = _materialise(store, source, entries, generation, strategy, previous)
            immutable = "kernel copy-on-write isolation of file content"
    elif strategy == "verity":
        result = _materialise(store, source, entries, generation, strategy, previous)
        enabled = 0
        for entry in entries:
            if entry.kind != "file":
                continue
            path = generation / entry.rel
            fd = os.open(path, os.O_RDONLY)
            try:
                enable_verity(fd)
                enabled += 1
            finally:
                os.close(fd)
        immutable = f"kernel-enforced read-only content ({enabled} files verified)"
    else:
        if generation.is_dir():
            result = {"materialised_bytes": 0, "shared_bytes": 0}
        else:
            result = _materialise(store, source, entries, generation, strategy, previous)
        immutable = {
            "copy": "advisory (write bits cleared; owner can restore them)",
            "hardlink": "none (shares the live inode; in-place writes are visible)",
            "incremental": "mixed (shared entries hardlinked; new entries copied read-only)",
            "manifest": "none",
        }[strategy]

    manifest_path.write_text(json.dumps(
        {"version": 1, "digest": digest, "strategy": strategy, "source": str(source),
         "entries": [entry.as_dict() for entry in effective_entries(entries, strategy)]},
        indent=2, sort_keys=True) + "\n")
    generation.mkdir(parents=True, exist_ok=True)

    return {
        "digest": digest,
        "path": str(generation),
        "strategy": strategy,
        "immutability": immutable,
        "seconds": time.monotonic() - started,
        "reused_existing": False,
        **result,
    }


READONLY_STRATEGIES = {"copy", "verity", "incremental"}


def effective_entries(entries: list[Entry], strategy: str) -> list[Entry]:
    """The manifest as materialised: a read-only strategy clears the write bits it clears."""

    if strategy not in READONLY_STRATEGIES:
        return entries
    return [Entry(entry.rel, entry.kind, entry.mode & ~0o222, entry.mtime_ns, entry.size,
                  entry.digest, entry.target, entry.inode) for entry in entries]


def force_rmtree(path: Path) -> None:
    """Remove a tree that may contain read-only directories created by a read-only strategy."""

    if not path.exists():
        return
    for directory, _, _ in os.walk(path):
        try:
            os.chmod(directory, 0o755)
        except OSError:
            pass
    shutil.rmtree(path, ignore_errors=True)


def enable_verity(fd: int) -> None:
    import ctypes

    class EnableArg(ctypes.Structure):
        _fields_ = [
            ("version", ctypes.c_uint32), ("hash_algorithm", ctypes.c_uint32),
            ("block_size", ctypes.c_uint32), ("salt_size", ctypes.c_uint32),
            ("salt_ptr", ctypes.c_uint64), ("sig_size", ctypes.c_uint32),
            ("reserved1", ctypes.c_uint32), ("sig_ptr", ctypes.c_uint64),
            ("reserved2", ctypes.c_uint64 * 11),
        ]

    argument = EnableArg(1, 1, 4096, 0, 0, 0, 0, 0, (ctypes.c_uint64 * 11)(*[0] * 11))
    try:
        fcntl.ioctl(fd, FS_IOC_ENABLE_VERITY, bytes(argument))
    except OSError as error:
        raise Unsupported(f"FS_IOC_ENABLE_VERITY failed: errno {error.errno}") from error


def verify(generation: Path, manifest_path: Path) -> dict:
    """Re-hash a generation against its manifest: the validation cost and outcome."""

    started = time.monotonic()
    manifest = json.loads(manifest_path.read_text())
    mismatches: list[str] = []
    for raw in manifest["entries"]:
        entry = Entry(**raw)
        path = generation / entry.rel
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            mismatches.append(f"{entry.rel}: missing")
            continue
        if entry.kind == "symlink":
            if not path.is_symlink() or os.readlink(path) != entry.target:
                mismatches.append(f"{entry.rel}: symlink target")
            continue
        if entry.kind == "dir":
            if not path.is_dir() or stat.S_IMODE(info.st_mode) != entry.mode:
                mismatches.append(f"{entry.rel}: directory metadata")
            continue
        if not path.is_file() or info.st_size != entry.size or sha256_file(path) != entry.digest:
            mismatches.append(f"{entry.rel}: content")
    return {"ok": not mismatches, "mismatches": mismatches,
            "seconds": time.monotonic() - started}


def publish(source: Path, destination: Path) -> None:
    """Expose a produced output at its live path with one atomic rename.

    The rename is used directly when source and destination are on the same filesystem; only a
    cross-device publication pays for a copy.  This halves the peak space of a large output and
    keeps the publication atomic.
    """

    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(source, destination)
        return
    except OSError as error:
        if error.errno != 18:  # EXDEV only
            raise
    staging = destination.with_name(f".{destination.name}.tracejit-research-staging")
    shutil.copy2(source, staging)
    os.replace(staging, destination)
    source.unlink(missing_ok=True)


# --------------------------------------------------------------------------- #
# subprocess execution with measured RSS
# --------------------------------------------------------------------------- #


def run(argv: list[str], cwd: Path, env: dict | None = None) -> dict:
    """Run one child and return its observation, wall time and peak RSS.

    ``os.fork``/``os.wait4`` is used instead of ``subprocess`` because ``RUSAGE_CHILDREN``
    aggregates every child the harness ever started, which would make per-arm peak memory
    meaningless.
    """

    env = dict(env or os.environ)
    out_r, out_w = os.pipe()
    err_r, err_w = os.pipe()
    started = time.monotonic()
    pid = os.fork()
    if pid == 0:  # pragma: no cover - child
        try:
            os.chdir(cwd)
            os.dup2(out_w, 1)
            os.dup2(err_w, 2)
            os.closerange(3, 256)
            os.execvpe(argv[0], argv, env)
        except BaseException:
            os._exit(127)

    os.close(out_w)
    os.close(err_w)
    chunks = {out_r: b"", err_r: b""}
    import select

    open_reads = {out_r, err_r}
    while open_reads:
        ready, _, _ = select.select(list(open_reads), [], [], 60)
        for fd in ready:
            data = os.read(fd, 65536)
            if not data:
                open_reads.discard(fd)
                os.close(fd)
            else:
                chunks[fd] += data
    _, status, usage = os.wait4(pid, 0)
    elapsed = time.monotonic() - started
    code = os.waitstatus_to_exitcode(status)
    return {
        "argv": argv,
        "exit": code,
        "stdout": chunks[out_r].decode(errors="replace"),
        "stderr": chunks[err_r].decode(errors="replace"),
        "seconds": elapsed,
        "maxrss_kb": usage.ru_maxrss,
    }


def env_for(cache: Path, extra: dict | None = None) -> dict:
    """A stable environment: identity includes every variable, so it is pinned explicitly."""

    env = {
        "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
        "HOME": "/nonexistent-tracejit-research",
        "LC_ALL": "C",
        "TZ": "UTC",
        "TRACEJIT_CACHE_DIR": str(cache),
    }
    if extra:
        env.update(extra)
    return env


def tracejit(tracejit_binary: Path, argv: list[str], cwd: Path, cache: Path,
             extra: dict | None = None) -> dict:
    return run([str(tracejit_binary), "run", "--contract", CONTRACT, "--", *argv],
               cwd, env_for(cache, extra))


# --------------------------------------------------------------------------- #
# automatic dependency discovery
# --------------------------------------------------------------------------- #


def _strings(value, found: list[str]) -> None:
    if isinstance(value, str):
        found.append(value)
    elif isinstance(value, dict):
        for item in value.values():
            _strings(item, found)
    elif isinstance(value, list):
        for item in value:
            _strings(item, found)


def discover(binary: Path, workspace: Path, argv: list[str], cache: Path) -> dict:
    """Trace the command once and read the dependencies the trace recorded.

    ``tracejit explain --json`` reports ``identity.input_dependencies``; that is the automatic
    dependency set this experiment binds a generation to.  Only paths inside the workspace are
    materialised; system paths (libc, the executable) are environment identity and are recorded
    by TraceJIT's own identity, not copied into the generation.
    """

    cold = run([str(binary), "run", "--contract", CONTRACT, "--json", "--", *argv],
               workspace, env_for(cache))
    explained = run([str(binary), "explain", "--json"], workspace, env_for(cache))
    if explained["exit"] != 0:
        raise RuntimeError(f"explain failed: {explained['stderr'][:400]}")
    document = json.loads(explained["stdout"])

    raw: list[str] = []
    _strings(document.get("identity", {}).get("input_dependencies", []), raw)
    outputs = [entry.get("path") for entry in document.get("outputs", []) if isinstance(entry, dict)]
    try:
        live_document = json.loads(cold["stdout"])
        cold_outputs = [entry.get("path") for entry in live_document.get("outputs", [])
                        if isinstance(entry, dict)]
        if cold_outputs:
            outputs = cold_outputs
    except (ValueError, KeyError):
        pass
    relative: set[str] = set()
    for candidate in raw:
        if not isinstance(candidate, str) or not candidate.startswith("/"):
            continue
        if candidate in outputs:
            continue  # an output is not an input of its own generation
        try:
            rel = os.path.relpath(candidate, workspace)
        except ValueError:
            continue
        if rel.startswith(".."):
            continue
        if (workspace / rel).exists() or (workspace / rel).is_symlink():
            relative.add(rel)
    return {
        "execution_id": document.get("id"),
        "classification": document.get("classification"),
        "reasons": document.get("classification_reasons"),
        "inputs": sorted(relative),
        "outputs": outputs,
        "cold": cold,
        "guard_count": len(document.get("guards", [])),
    }


if __name__ == "__main__":  # smoke probe: print discovery for a command
    workspace = Path(sys.argv[1])
    binary = Path(sys.argv[2])
    cache = Path(sys.argv[3])
    argv = sys.argv[4:]
    print(json.dumps(discover(binary, workspace, argv, cache), indent=2, default=str))
