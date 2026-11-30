#!/usr/bin/env python3
"""Capability and isolation probes for generation storage mechanisms.

For each candidate mechanism this measures, on the host that actually runs the experiment:

* whether the mechanism is available at all (reflink, fs-verity, unprivileged user namespaces,
  read-only bind mounts, overlayfs, btrfs/ZFS tooling, ``chattr +i``);
* whether the materialised generation is isolated from an external writer that modifies the live
  file in place, renamed, or truncated;
* whether the generation itself can be written by its owner.

Availability is *measured*: a mechanism that cannot be exercised is recorded as unavailable with
its errno, never assumed to work because the kernel lists it.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))

import genlib  # noqa: E402


def probe_filesystem(root: Path) -> dict:
    try:
        info = os.statvfs(root)
    except OSError as error:
        return {"error": str(error)}
    kinds = {}
    with open("/proc/mounts", encoding="utf-8") as handle:
        for line in handle:
            parts = line.split()
            if len(parts) < 3:
                continue
            kinds[parts[1]] = parts[2]
    mount = ""
    for path in sorted(kinds, key=len, reverse=True):
        if str(root).startswith(path):
            mount = path
            break
    return {
        "path": str(root),
        "mount_point": mount,
        "fstype": kinds.get(mount, "unknown"),
        "block_size": info.f_bsize,
        "blocks": info.f_blocks,
        "free_bytes": info.f_bavail * info.f_frsize,
    }


def probe_reflink(root: Path) -> dict:
    source = root / ".reflink-source"
    target = root / ".reflink-target"
    try:
        source.write_bytes(b"reflink probe\n" * 4096)
        with source.open("rb") as src, target.open("wb") as dst:
            import fcntl

            fcntl.ioctl(dst.fileno(), genlib.FICLONE, src.fileno())
        return {"available": True}
    except OSError as error:
        return {"available": False, "errno": error.errno, "message": error.strerror}
    finally:
        source.unlink(missing_ok=True)
        target.unlink(missing_ok=True)


def probe_verity(root: Path) -> dict:
    path = root / ".verity-source"
    try:
        path.write_bytes(b"verity probe\n" * 1024)
        fd = os.open(path, os.O_RDONLY)
        try:
            genlib.enable_verity(fd)
            import fcntl
            import struct

            flags = struct.unpack("i", fcntl.ioctl(fd, genlib.FS_IOC_GETFLAGS, b"\0" * 4))[0]
            verity_bit = bool(flags & genlib.FS_VERITY_FL)
        finally:
            os.close(fd)
        write_refused = None
        try:
            with path.open("ab") as handle:
                handle.write(b"x")
            write_refused = False
        except OSError as error:
            write_refused = {"errno": error.errno, "message": error.strerror}
        return {"available": True, "verity_flag_set": verity_bit, "write_after_enable": write_refused}
    except (OSError, genlib.Unsupported) as error:
        errno = getattr(error, "errno", None)
        return {"available": False, "errno": errno, "message": str(error)}
    finally:
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        path.unlink(missing_ok=True)


def probe_userns(root: Path) -> dict:
    """Unprivileged user + mount namespace, and a read-only bind mount inside it."""

    script = r"""
set -e
mkdir -p "$1/inner"
echo payload > "$1/inner/file.txt"
unshare -Ur -m sh -c '
  mount --bind "$1/inner" "$1/inner"
  mount -o remount,ro,bind "$1/inner"
  echo "mounted-ro"
  touch "$1/inner/new.txt" 2>&1 || echo "write-refused"
'
echo "$(cat "$1/inner/file.txt")" > /dev/null
"""
    try:
        completed = subprocess.run(["unshare", "-Ur", "-m", "sh", "-c", "echo userns-ok"],
                                   capture_output=True, text=True, timeout=30)
        userns = completed.returncode == 0 and "userns-ok" in completed.stdout
    except (OSError, subprocess.SubprocessError):
        userns = False
    if not userns:
        return {"available": False, "userns": False}

    inner = root / "inner"
    inner.mkdir(parents=True, exist_ok=True)
    (inner / "file.txt").write_text("payload\n")
    bind_script = (
        'P="$1"; export P; unshare -Ur -m sh -c \'mount --bind "$P/inner" "$P/inner" && '
        'mount -o remount,ro,bind "$P/inner" && echo mounted-ro && '
        '(echo x > "$P/inner/new.txt" 2>/dev/null && echo write-allowed || echo write-refused)\''
    )
    try:
        completed = subprocess.run(["sh", "-c", bind_script, "sh", str(root)],
                                   capture_output=True, text=True, timeout=30)
        return {"available": "mounted-ro" in completed.stdout, "userns": True,
                "readonly_bind": "mounted-ro" in completed.stdout,
                "write_through_readonly_bind": "write-refused" in completed.stdout,
                "stdout": completed.stdout.strip()[:200], "stderr": completed.stderr.strip()[:300]}
    finally:
        genlib.force_rmtree(inner)


def probe_overlay(root: Path) -> dict:
    base = root / "overlay"
    for name in ("lower", "upper", "work", "merged"):
        (base / name).mkdir(parents=True, exist_ok=True)
    (base / "lower" / "file.txt").write_text("lower\n")
    # Unprivileged overlayfs requires the ``userxattr`` option (kernel 5.11+); try both forms so
    # that "unavailable" is measured rather than assumed.
    attempts = []
    for options in ("lowerdir=$P/lower,upperdir=$P/upper,workdir=$P/work",
                    "userxattr,lowerdir=$P/lower,upperdir=$P/upper,workdir=$P/work"):
        script = ('P="$1"; export P; unshare -Ur -m sh -c \'mount -t overlay overlay -o '
                  + options + ' "$P/merged" && echo overlay-ok && '
                  '(echo x > "$P/merged/new.txt" && echo write-allowed || echo write-refused)\'')
        completed = subprocess.run(["sh", "-c", script, "sh", str(base)],
                                   capture_output=True, text=True, timeout=30)
        attempts.append({"options": options, "stdout": completed.stdout.strip()[:120],
                         "stderr": completed.stderr.strip()[:200]})
        if "overlay-ok" in completed.stdout:
            return {"available": True,
                    "copy_up_write_allowed": "write-allowed" in completed.stdout,
                    "options": options, "attempts": attempts}
    return {"available": False, "attempts": attempts,
            "stderr": attempts[-1]["stderr"] if attempts else ""}


def probe_tools() -> dict:
    return {name: shutil.which(name) is not None
            for name in ("btrfs", "zfs", "mkfs.btrfs", "fsverity", "chattr", "mount", "unshare")}


def probe_immutable_flag(root: Path) -> dict:
    path = root / ".immutable-probe"
    path.write_text("immutable\n")
    completed = subprocess.run(["chattr", "+i", str(path)], capture_output=True, text=True)
    available = completed.returncode == 0
    if available:
        subprocess.run(["chattr", "-i", str(path)], capture_output=True, text=True)
    path.unlink(missing_ok=True)
    return {"available": available, "stderr": completed.stderr.strip()[:200]}


def isolation_probe(root: Path, strategies: list[str]) -> list[dict]:
    """Does an external in-place write to the live file reach the generation?"""

    results = []
    for strategy in strategies:
        live = root / f"live-{strategy}"
        store = root / f"store-{strategy}"
        shutil.rmtree(live, ignore_errors=True)
        shutil.rmtree(store, ignore_errors=True)
        live.mkdir(parents=True)
        store.mkdir(parents=True)
        (live / "tree").mkdir()
        source = live / "tree" / "input.bin"
        source.write_bytes(b"original payload\n" * 1024)
        entries = genlib.scan(live, ["tree"], expand=True)
        try:
            generation = genlib.build(store, live, entries, strategy)
        except genlib.Unsupported as error:
            results.append({"strategy": strategy, "available": False, "message": str(error)})
            continue

        record = {"strategy": strategy, "available": True,
                  "immutability": generation["immutability"]}
        generation_file = Path(generation["path"]) / "tree" / "input.bin"

        record["external_inplace_write_visible"] = write_and_compare(
            source, generation_file, b"mutated in place\n" * 1024)
        record["external_rename_replace_visible"] = rename_and_compare(
            source, generation_file, b"replaced atomically\n" * 1024)
        record["external_truncate_visible"] = truncate_and_compare(source, generation_file)
        record["generation_writable_by_owner"] = writable(generation_file)
        results.append(record)
    return results


def write_and_compare(live: Path, generation: Path, payload: bytes) -> bool:
    before = genlib.sha256_file(generation)
    live.write_bytes(payload)
    return genlib.sha256_file(generation) != before


def rename_and_compare(live: Path, generation: Path, payload: bytes) -> bool:
    before = genlib.sha256_file(generation)
    staging = live.with_suffix(".new")
    staging.write_bytes(payload)
    os.replace(staging, live)
    return genlib.sha256_file(generation) != before


def truncate_and_compare(live: Path, generation: Path) -> bool:
    before = genlib.sha256_file(generation)
    with live.open("r+b") as handle:
        handle.truncate(0)
    return genlib.sha256_file(generation) != before


def writable(path: Path) -> bool:
    try:
        with path.open("ab"):
            return True
    except OSError:
        return False


def main(argv: list[str]) -> int:
    parser_output = REPO / "benchmarks/results/generations/capabilities.json"
    scratch = Path(argv[0]) if argv else Path("/tmp/generations-capabilities")
    output = Path(argv[1]) if len(argv) > 1 else parser_output
    genlib.force_rmtree(scratch)
    scratch.mkdir(parents=True)

    roots = {"scratch": scratch, "workspace": REPO}
    payload = {
        "schema": "tracejit.research.generations.capabilities/v1",
        "kernel": Path("/proc/sys/kernel/osrelease").read_text().strip(),
        "filesystems": {name: probe_filesystem(path) for name, path in roots.items()},
        "reflink": {name: probe_reflink(path) for name, path in roots.items()},
        "fs_verity": {name: probe_verity(path) for name, path in roots.items()},
        "user_namespace": probe_userns(scratch / "userns"),
        "overlayfs": probe_overlay(scratch / "overlay"),
        "tools": probe_tools(),
        "chattr_immutable": probe_immutable_flag(scratch),
        "isolation": isolation_probe(scratch / "isolation",
                                     ["copy", "hardlink", "reflink", "verity"]),
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps({key: payload[key] for key in
                      ("filesystems", "reflink", "fs_verity", "tools", "chattr_immutable")}, indent=2))
    print(json.dumps(payload["isolation"], indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
