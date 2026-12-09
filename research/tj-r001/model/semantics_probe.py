#!/usr/bin/env python3
"""Syscall-semantics probe used to justify the repaired transition rules.

Independent of `perm_model.py`: it drives the kernel directly and prints the
observed outcome for each contested case, so the rules in MODEL.md §2 can be
checked without trusting the model. It builds and runs no TraceJIT binary.

Usage:  python3 research/tj-r001/model/semantics_probe.py [--out DIR]
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import platform
import shutil
import tempfile


def code(exc):
    return errno.errorcode.get(exc.errno, str(exc.errno))


def mk(root, parent_mode, dest_mode):
    d = tempfile.mkdtemp(dir=root)
    os.chmod(d, 0o700)
    p = os.path.join(d, "dest")
    if dest_mode is not None:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        os.chmod(p, dest_mode)
    os.chmod(d, parent_mode)
    return d, p


def mode_of(p):
    try:
        return os.stat(p).st_mode & 0o777
    except FileNotFoundError:
        return None


def try_open(root, parent_mode, dest_mode, flags, mode=0o666):
    d, p = mk(root, parent_mode, dest_mode)
    try:
        fd = os.open(p, flags, mode)
        os.close(fd)
        outcome = "ok"
    except OSError as exc:
        outcome = code(exc)
    result = (outcome, mode_of(p))
    os.chmod(d, 0o755)
    shutil.rmtree(d, ignore_errors=True)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=None)
    args = parser.parse_args()

    root = tempfile.mkdtemp(dir="/tmp", prefix="tj-r001-probe-")
    rows = []

    def row(case, parent_mode, dest_mode, operation, outcome, final=None):
        rows.append(
            {
                "case": case,
                "parent_mode": None if parent_mode is None else oct(parent_mode),
                "dest_mode": None if dest_mode is None else oct(dest_mode),
                "operation": operation,
                "outcome": outcome,
                "final_mode": None if final is None else oct(final),
            }
        )

    W = os.O_WRONLY
    C = os.O_CREAT
    T = os.O_TRUNC
    X = os.O_EXCL

    cases = [
        ("existing dest, parent denied", 0o555, 0o644, W | C),
        ("existing dest, parent denied, trunc", 0o555, 0o644, W | C | T),
        ("existing dest, parent denied, excl", 0o555, 0o644, W | C | X),
        ("existing dest, parent denied, open only", 0o555, 0o644, W),
        ("existing dest, parent denied, read only", 0o555, 0o644, os.O_RDONLY),
        ("absent dest, parent denied, excl", 0o555, None, W | C | X),
        ("absent dest, parent denied, create", 0o555, None, W | C),
        ("read-only dest, create", 0o755, 0o444, W | C),
        ("read-only dest, trunc", 0o755, 0o444, W | C | T),
        ("read-only dest, create excl", 0o755, 0o444, W | C | X),
        ("read-only dest, read only", 0o755, 0o444, os.O_RDONLY),
        ("read-only dest, open write", 0o755, 0o444, W),
    ]
    for name, pm, dm, flags in cases:
        outcome, final = try_open(root, pm, dm, flags)
        row(name, pm, dm, f"open(flags={flags:#o})", outcome, final)

    # Invalid descriptor lifetime: close twice, write after close.
    d, p = mk(root, 0o755, 0o644)
    fd = os.open(p, os.O_RDONLY)
    os.close(fd)
    try:
        os.close(fd)
        row("close an invalid descriptor", 0o755, 0o644, "close(fd)", "ok")
    except OSError as exc:
        row("close an invalid descriptor", 0o755, 0o644, "close(fd)", code(exc))
    try:
        os.write(fd, b"x")
        row("write an invalid descriptor", 0o755, 0o644, "write(fd)", "ok")
    except OSError as exc:
        row("write an invalid descriptor", 0o755, 0o644, "write(fd)", code(exc))

    # fchmod through a read-only descriptor.
    fd = os.open(p, os.O_RDONLY)
    try:
        os.fchmod(fd, 0o600)
        row(
            "fchmod through a read-only descriptor",
            0o755,
            0o644,
            "fchmod(fd,0600)",
            "ok",
            mode_of(p),
        )
    except OSError as exc:
        row("fchmod through a read-only descriptor", 0o755, 0o644, "fchmod(fd,0600)", code(exc))
    os.close(fd)

    # Descriptor bound to the replaced inode: write works, fchmod does not touch the path.
    os.chmod(p, 0o644)
    fd = os.open(p, os.O_RDWR)
    src = os.path.join(d, "src")
    s = os.open(src, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    os.close(s)
    os.rename(src, p)
    replaced_mode = mode_of(p)
    try:
        os.write(fd, b"x")
        write_outcome = "ok"
    except OSError as exc:
        write_outcome = code(exc)
    os.fchmod(fd, 0o640)
    row(
        "write through fd after rename replaced the path",
        0o755,
        0o644,
        "write(fd) after rename",
        write_outcome,
        replaced_mode,
    )
    row(
        "fchmod through fd after rename replaced the path",
        0o755,
        0o644,
        "fchmod(fd,0640) after rename",
        "ok",
        mode_of(p),
    )
    os.close(fd)

    # Duplicated description lifetime: close one copy, the other still works.
    os.chmod(p, 0o644)
    fd = os.open(p, os.O_WRONLY)
    dup = os.dup(fd)
    os.close(fd)
    try:
        os.write(dup, b"x")
        row("write the surviving duplicate", 0o755, 0o644, "dup,close,write", "ok", mode_of(p))
    except OSError as exc:
        row("write the surviving duplicate", 0o755, 0o644, "dup,close,write", code(exc))
    os.close(dup)
    try:
        os.write(dup, b"x")
        row("write after closing both copies", 0o755, 0o644, "dup,close,close,write", "ok")
    except OSError as exc:
        row("write after closing both copies", 0o755, 0o644, "dup,close,close,write", code(exc))
    os.chmod(d, 0o755)
    shutil.rmtree(d, ignore_errors=True)

    # unlink: the kernel discovers an absent destination before it checks
    # write permission on the parent (R3-B1). Revision 3 had the opposite order
    # in the model and in the oracle.
    for name, pm, dm in (
        ("unlink absent dest, parent denied", 0o555, None),
        ("unlink existing dest, parent denied", 0o555, 0o644),
        ("unlink absent dest, parent writable", 0o755, None),
        ("unlink existing dest, parent writable", 0o755, 0o644),
    ):
        d, p = mk(root, pm, dm)
        try:
            os.unlink(p)
            outcome = "ok"
        except OSError as exc:
            outcome = code(exc)
        row(name, pm, dm, "unlink(dest)", outcome, mode_of(p))
        os.chmod(d, 0o755)
        shutil.rmtree(d, ignore_errors=True)

    # Intermediate observation: stat before chmod sees the pre-state mode.
    for m in (0o644, 0o664, 0o666):
        d2, p2 = mk(root, 0o755, m)
        seen = os.stat(p2).st_mode & 0o777
        os.chmod(p2, 0o600)
        row(
            "stat then chmod",
            0o755,
            m,
            "stat,chmod(0600)",
            f"stat_saw_{oct(seen)}",
            mode_of(p2),
        )
        os.chmod(d2, 0o755)
        shutil.rmtree(d2, ignore_errors=True)

    shutil.rmtree(root, ignore_errors=True)

    document = {
        "study": "TJ-R001",
        "probe": "syscall semantics, run directly against the kernel",
        "kernel": platform.release(),
        "unprivileged": os.geteuid() != 0,
        "euid": os.geteuid(),
        "rows": rows,
    }
    print(json.dumps(document, indent=2))
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "semantics_probe.json"), "w", encoding="utf-8") as fh:
            json.dump(document, fh, indent=2)
            fh.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
