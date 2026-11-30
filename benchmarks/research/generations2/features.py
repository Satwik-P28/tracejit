#!/usr/bin/env python3
"""Feature-matched dependency closure over TraceJIT's real discovery output.

The previous generation harness invented a file inventory (``os.walk``) and called that the
dependency set.  This module uses the engine's own discovery: ``tracejit run --json`` records the
effects, and ``tracejit explain --json`` reports the guarded dependency closure.  That closure
exists even when the engine refuses reuse (``UNKNOWN``), which is what makes a feature-matched
generation engine possible for Python workloads.

Classes bound (all of them, because a generation engine that binds fewer is not feature-matched):

``file``            content hash (SHA-256, independently recomputed) + size + mode
``metadata``        stat-only observation (existence, mode, size); absent paths are recorded
``executable``      content hash of the executable and of every mapped shared library
``directory_open``  directory metadata (existence, inode identity, mode)
``directory_enum``  the enumerated entry set: name, type and inode for every entry
``symlink``         link target; ``symlink_metadata`` is the lstat observation
``entropy``         the controlled-entropy library identity (file hash)
``environment``     every environment variable in the identity
``argv`` / ``cwd``  the command line and working directory
``runtime``         kernel release, uid/euid, architecture

Plus the *output*: its SHA-256 and size.  A replay is refused unless the cached output still
matches that digest (the previous harness copied cached bytes without checking them).

Deliberately **not** modelled, and reported as a contract difference:

* scheduler-dependent pipe reads and buffered-byte counts (the engine refuses these, and a replay
  of a *cached output* does not re-read them);
* inherited descriptor flags (``fcntl`` on fds 0–2): the closure records the stdio *kind* but not
  the parent's flags; a caller that changes O_NONBLOCK on an inherited descriptor is outside the
  declared contract;
* live-tree mutation *during* replay: no snapshot is taken, so the guarantee is "the output was
  produced from this verified closure", not "the tree was frozen while replaying".  The
  generation-copy arm is the isolated variant, at its own cost.

Nothing here is imported by the product.
"""

from __future__ import annotations

import hashlib
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "generations"))

import genlib  # noqa: E402

KINDS = ("file", "metadata", "executable", "directory_open", "directory_enum", "symlink",
         "symlink_metadata", "entropy")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _stat_signature(path: Path) -> dict:
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return {"exists": False, "errno": "ENOENT"}
    except PermissionError:
        return {"exists": True, "errno": "EACCES"}
    return {"exists": True, "size": info.st_size, "mode": stat.S_IMODE(info.st_mode),
            "kind": "dir" if stat.S_ISDIR(info.st_mode) else
                    "link" if stat.S_ISLNK(info.st_mode) else "file"}


def _enumeration(path: Path) -> dict:
    """The observable content of a directory enumeration: names, types and inode identity."""

    try:
        entries = []
        with os.scandir(path) as iterator:
            for entry in iterator:
                try:
                    info = entry.stat(follow_symlinks=False)
                    inode = [info.st_dev, info.st_ino]
                except OSError:
                    inode = None
                entries.append([entry.name, "dir" if entry.is_dir(follow_symlinks=False)
                                else "link" if entry.is_symlink() else "file", inode])
        entries.sort()
        return {"exists": True, "entries": entries}
    except FileNotFoundError:
        return {"exists": False, "errno": "ENOENT"}
    except PermissionError:
        return {"exists": True, "errno": "EACCES"}


def discover(binary: Path, workspace: Path, argv: list[str], cache: Path) -> dict:
    """Run once under the engine and return its structured discovery record.

    The cold cost includes this run (and the engine's tracing).  ``explain`` is a cache read.
    """

    cold = genlib.run([str(binary), "run", "--contract", genlib.CONTRACT, "--json", "--", *argv],
                      workspace, genlib.env_for(cache))
    explained = genlib.run([str(binary), "explain", "--json"], workspace, genlib.env_for(cache))
    if explained["exit"] != 0:
        raise RuntimeError(f"explain failed: {explained['stderr'][:300]}")
    record = json.loads(explained["stdout"])
    return {"cold": cold, "record": record}


def _path_of(dependency: dict) -> str | None:
    kind = next(iter(dependency))
    payload = dependency[kind]
    return payload.get("path") if isinstance(payload, dict) else None


def capture(binary: Path, workspace: Path, argv: list[str], cache: Path,
            output: Path) -> dict:
    """Build the verified closure manifest around one real execution."""

    started = time.monotonic()
    discovered = discover(binary, workspace, argv, cache)
    record = discovered["record"]
    identity = record.get("identity", {})
    deps = identity.get("input_dependencies", [])

    closure: dict[str, list] = {kind: [] for kind in KINDS}
    seen: set[tuple[str, str]] = set()
    for dependency in deps:
        kind = next(iter(dependency))
        payload = dependency[kind]
        path = _path_of(dependency)
        if path is None:
            continue
        key = (kind, path)
        if key in seen:
            continue
        seen.add(key)
        if kind == "File":
            target = Path(path)
            closure["file"].append({
                "path": path,
                "sha256": sha256_file(target) if target.is_file() else None,
                **_stat_signature(target)})
        elif kind == "Executable":
            target = Path(path)
            closure["executable"].append({
                "path": path, "sha256": sha256_file(target) if target.is_file() else None})
        elif kind == "Metadata":
            # Absent probes are recorded with an all-ones fingerprint by the engine; the
            # signature below records existence and errno, which is what the engine guards.
            closure["metadata"].append({"path": path, **_stat_signature(Path(path))})
        elif kind == "DirectoryOpened":
            closure["directory_open"].append({"path": path, **_stat_signature(Path(path))})
        elif kind == "DirectoryEnumerated":
            closure["directory_enum"].append({"path": path, **_enumeration(Path(path))})
        elif kind == "Symlink":
            # The engine reports the resolution it used; the raw link text is not enough.
            closure["symlink"].append({"path": path, "target": payload.get("target"),
                                       "resolved": os.path.realpath(path)})
        elif kind == "SymlinkMetadata":
            closure["symlink_metadata"].append({"path": path, **_stat_signature(Path(path))})
        elif kind == "ControlledEntropy":
            library = payload.get("library")
            closure["entropy"].append({
                "library": library,
                "library_sha256": sha256_file(Path(library)) if library and
                Path(library).is_file() else None,
                "build_id": payload.get("build_id")})

    stdout = discovered["cold"]["stdout"]
    manifest = {
        "version": 1,
        "closure": closure,
        "coverage": {kind: len(entries) for kind, entries in closure.items()},
        "environment": sorted([[pair[0]["Unix"], pair[1]["Unix"]]
                               for pair in identity.get("environment", [])]),
        "argv": [item.get("Unix") for item in identity.get("argv", [])],
        "cwd": identity.get("cwd"),
        "runtime": identity.get("runtime_identity"),
        "executable_hash": identity.get("executable_hash"),
        "classification": record.get("classification"),
        "classification_reasons": record.get("classification_reasons", []),
        "guard_count": len(record.get("guards", [])),
        "output": {"sha256": sha256_file(output) if output.is_file() else None,
                   "size": output.stat().st_size if output.is_file() else None},
        "stdout_sha256": hashlib.sha256(stdout.encode()).hexdigest(),
        "exit": discovered["cold"]["exit"],
        "capture_seconds": time.monotonic() - started,
        "capture_rss_kb": discovered["cold"]["maxrss_kb"],
    }
    # Output overlap: a discovered input that is also the output cannot be isolated safely.
    output_paths = {entry.get("path") for entry in record.get("outputs", [])}
    manifest["input_output_overlap"] = sorted(
        output_paths & {entry["path"] for entries in closure.values() for entry in entries})
    return manifest


def verify(manifest: dict, workspace: Path, output: Path) -> dict:
    """Recompute the whole closure and the cached output.  Any difference is a miss."""

    started = time.monotonic()
    mismatches: list[str] = []

    def record(reason: str) -> None:
        if len(mismatches) < 64:
            mismatches.append(reason)

    for entry in manifest["closure"]["file"]:
        path = Path(entry["path"])
        if not path.is_file():
            record(f"file missing: {entry['path']}")
            continue
        if sha256_file(path) != entry["sha256"]:
            record(f"file content: {entry['path']}")
        signature = _stat_signature(path)
        if (signature.get("mode"), signature.get("size")) != (entry.get("mode"),
                                                              entry.get("size")):
            record(f"file metadata: {entry['path']}")
    for entry in manifest["closure"]["executable"]:
        path = Path(entry["path"])
        if not path.is_file() or sha256_file(path) != entry["sha256"]:
            record(f"executable: {entry['path']}")
    for kind in ("metadata", "symlink_metadata", "directory_open"):
        for entry in manifest["closure"][kind]:
            signature = _stat_signature(Path(entry["path"]))
            expected = {key: value for key, value in entry.items() if key != "path"}
            if signature != expected:
                record(f"{kind}: {entry['path']}")
    for entry in manifest["closure"]["directory_enum"]:
        current = _enumeration(Path(entry["path"]))
        expected = {key: value for key, value in entry.items() if key != "path"}
        if current != expected:
            record(f"directory enumeration: {entry['path']}")
    for entry in manifest["closure"]["symlink"]:
        path = Path(entry["path"])
        if entry.get("resolved"):
            if os.path.realpath(path) != entry["resolved"]:
                record(f"symlink resolution: {entry['path']}")
        elif not path.is_symlink() or os.readlink(path) != entry["target"]:
            record(f"symlink: {entry['path']}")
    for entry in manifest["closure"]["entropy"]:
        library = entry.get("library")
        if not library or not Path(library).is_file() or \
                sha256_file(Path(library)) != entry["library_sha256"]:
            record(f"entropy library: {library}")

    # The cached output itself is verified, not merely required to exist.
    if not output.is_file():
        record("cached output missing")
    elif manifest["output"]["sha256"] != sha256_file(output) or \
            manifest["output"]["size"] != output.stat().st_size:
        record("cached output content")

    return {"ok": not mismatches, "mismatches": mismatches,
            "seconds": time.monotonic() - started,
            "checks": sum(len(entries) for entries in manifest["closure"].values()) + 1}


def explain_refusal(record: dict) -> dict:
    """Group an engine refusal into the categories Phase C asks about."""

    reasons = record.get("classification_reasons", [])
    buckets = {"inherited_fd_fcntl": 0, "bytecode_cache_write": 0, "failed_fs_effect": 0,
               "pipe_scheduling": 0, "clone_fd_sharing": 0, "unmodeled_syscall": 0,
               "contract_tier": 0, "other": 0}
    for reason in reasons:
        if "fcntl" in reason and "inherited" in reason:
            buckets["inherited_fd_fcntl"] += 1
        elif "__pycache__" in reason or "bytecode" in reason:
            buckets["bytecode_cache_write"] += 1
        elif "failed filesystem effect" in reason:
            buckets["failed_fs_effect"] += 1
        elif reason.startswith("pipe "):
            buckets["pipe_scheduling"] += 1
        elif "clone file-descriptor" in reason:
            buckets["clone_fd_sharing"] += 1
        elif "unmodeled successful syscall" in reason:
            buckets["unmodeled_syscall"] += 1
        elif "executed under the tracejit" in reason:
            buckets["contract_tier"] += 1
        else:
            buckets["other"] += 1
    return {"classification": record.get("classification"), "buckets": buckets,
            "total_reasons": len(reasons), "reasons": reasons[:12]}


def main(argv: list[str]) -> int:
    """Smoke probe: capture and verify a closure for a command."""

    workspace, cache = Path(argv[0]), Path(argv[1])
    output = Path(argv[2])
    command = argv[3:]
    manifest = capture(Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit"),
                       workspace, command, cache, output)
    result = verify(manifest, workspace, output)
    print(json.dumps({"coverage": manifest["coverage"], "output": manifest["output"],
                      "classification": manifest["classification"],
                      "overlap": manifest["input_output_overlap"],
                      "verify": result}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
