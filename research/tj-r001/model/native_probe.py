#!/usr/bin/env python3
"""TJ-R001 fixed native sample, revision 2 (review findings B1, B3, B7).

Changes from revision 1:

* the run list exercises the corrected semantics: existing destination with a
  non-writable parent, exclusive create over an existing entry, a read-only
  destination, an invalid descriptor, a duplicated reference, and a descriptor
  bound to an inode the path no longer names;
* every run is compared against the model, there are no hardcoded
  out-of-domain predictions, and a child reports its real errno through a pipe;
* any mismatch is a failed validation and the program exits non-zero;
* the program refuses to run with effective uid 0, because the modelled rules
  assume an unprivileged single-credential caller.

It builds, loads and runs no TraceJIT binary; the corrected-binary gate of
PROTOCOL.md section 1 stays closed.

Usage:  python3 research/tj-r001/model/native_probe.py --out research/tj-r001/evidence
"""

from __future__ import annotations

import argparse
import errno
import json
import os
import platform
import shutil
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perm_model as M  # noqa: E402


def mode_of(path):
    try:
        return os.stat(path).st_mode & 0o7777
    except FileNotFoundError:
        return None


def fs_type(path):
    with open("/proc/self/mountinfo", encoding="utf-8") as fh:
        best = None
        best_len = -1
        real = os.path.realpath(path)
        for line in fh:
            pre, _, post = line.partition(" - ")
            if not post:
                continue
            parts = pre.split()
            mount_point = parts[4]
            if real == mount_point or real.startswith(mount_point.rstrip("/") + "/"):
                if len(mount_point) > best_len:
                    best = post.split()[0]
                    best_len = len(mount_point)
        return best


class Run:
    def __init__(self, run_id, sequence, state, label):
        self.run_id = run_id
        self.sequence = sequence
        self.state = state
        self.label = label


RUNS = []


def add(sequence, state, label):
    if sequence not in M.SEQ_OPS:
        raise AssertionError(sequence)
    RUNS.append(Run(len(RUNS) + 1, sequence, state, label))


def S(pm, um, dest, tree="parent", fd=M.FD_ABSENT):
    return M.make_state(pm, um, dest, tree, fd)


def build_run_list():
    # Creation mode = literal & ~umask.
    for um in (0o000, 0o022, 0o077):
        add("create666", S(0o755, um, None), f"create0666 umask {oct(um)}")
    # Existing destination: file write permission, not directory permission (B1).
    for seq in ("create666", "create_trunc666", "create_excl666", "open_w"):
        add(seq, S(0o555, 0o022, 0o644), f"{seq} existing dest, parent 0555")
    add("create666", S(0o555, 0o022, None), "create0666 absent dest, parent 0555")
    add("create_excl666", S(0o555, 0o022, None), "create excl absent dest, parent 0555")
    add("create600", S(0o755, 0o022, 0o644), "create0600 existing dest 0644")
    # Truncation preserves the existing mode.
    for um, dest in ((0o000, 0o664), (0o022, 0o755), (0o022, 0o600)):
        add("create_trunc666", S(0o755, um, dest), f"trunc dest {oct(dest)} umask {oct(um)}")
    # A write-denied destination.
    add("create666", S(0o755, 0o022, 0o444), "create over read-only dest")
    add("create_trunc666", S(0o755, 0o022, 0o444), "trunc over read-only dest")
    add("create_excl666", S(0o755, 0o022, 0o444), "excl over read-only dest")
    add("open_w", S(0o755, 0o022, 0o444), "open_w read-only dest")
    add("open_r", S(0o755, 0o022, 0o444), "open_r read-only dest")
    # Rename replaces the destination inode.
    for um in (0o000, 0o022, 0o077):
        add("rename_over666", S(0o755, um, 0o644), f"rename umask {oct(um)}")
    add("rename_over666", S(0o555, 0o022, 0o644), "rename denied parent")
    add("rename_over666_stat", S(0o755, 0o022, 0o664), "rename then stat")
    # stat, and the intermediate observation of stat before chmod (B5).
    for dest in (0o600, 0o644, 0o664, 0o755):
        add("stat", S(0o755, 0o022, dest), f"stat {oct(dest)}")
    for dest in (0o644, 0o664, 0o666):
        add("stat_chmod600", S(0o755, 0o022, dest), f"stat then chmod from {oct(dest)}")
    add("chmod600_create_trunc666", S(0o755, 0o022, 0o755), "chmod then trunc")
    add("create666_chmod600", S(0o755, 0o022, 0o664), "create then chmod")
    add("create666_stat", S(0o755, 0o022, 0o644), "create existing then stat")
    add("create666_open_w", S(0o755, 0o022, None), "create then open_w")
    add("chmod644", S(0o755, 0o022, 0o600), "chmod 0644")
    # unlink.
    add("unlink", S(0o755, 0o022, 0o644), "unlink present")
    add("unlink", S(0o755, 0o022, None), "unlink absent")
    add("unlink", S(0o555, 0o022, 0o644), "unlink denied parent")
    # Child creation.
    add("child_create666", S(0o755, 0o022, None, "fork_same"), "child inherited mask")
    add("child_create666", S(0o755, 0o022, None, "fork_new"), "child reset mask")
    add("child_create666", S(0o555, 0o022, None, "fork_same"), "child denied parent")
    add("child_create666", S(0o555, 0o022, 0o644, "fork_new"), "child existing dest, denied parent")
    # Descriptor validity, access, binding and lifetime (B3).
    add("write_fd", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)), "write through rw descriptor")
    add("write_fd", S(0o755, 0o022, 0o644, fd=M.fd_open("ro", True)), "write through ro descriptor")
    add("write_fd", S(0o755, 0o022, 0o644), "write without a descriptor")
    add("write_fd", S(0o755, 0o022, 0o644, fd=M.FD_CLOSED), "write through closed descriptor")
    add("close_fd", S(0o755, 0o022, 0o644, fd=M.FD_CLOSED), "close a closed descriptor")
    add("close_fd", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)), "close a valid descriptor")
    add("close_fd_write_fd", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)), "close then write")
    add(
        "close_fd_write_fd",
        S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True, 2)),
        "close one of two references, then write",
    )
    add(
        "close_fd_close_fd_write_fd",
        S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True, 1)),
        "close twice, then write",
    )
    add("fchmod_fd600", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)), "fchmod via rw descriptor")
    add("fchmod_fd600", S(0o755, 0o022, 0o644, fd=M.fd_open("ro", True)), "fchmod via ro descriptor")
    add("fchmod_fd600", S(0o755, 0o022, 0o644), "fchmod without a descriptor")
    add("write_fd_fchmod600_stat", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)),
        "write, fchmod, stat through a bound descriptor")
    add("unlink_write_fd", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True)), "write after unlink")
    add("unlink_fchmod600_stat", S(0o755, 0o022, 0o664, fd=M.fd_open("rw", True)),
        "fchmod through an orphaned descriptor, then stat")
    add("close_fd_create666", S(0o755, 0o022, 0o644, fd=M.fd_open("rw", True, 2)),
        "close one reference, then create existing")


def setup_fd(work, dest, fd_state):
    """Return the list of open descriptor numbers that model the fd state."""
    try:
        os.close(3)
    except OSError:
        pass
    if fd_state[0] == "absent":
        return []
    if fd_state[0] == "closed":
        fd = os.open(dest, os.O_WRONLY)
        os.close(fd)
        return []
    _, access, bound, refs = fd_state
    if not bound:
        raise AssertionError("native setup only reaches bound descriptors")
    flags = os.O_WRONLY if access == "rw" else os.O_RDONLY
    fd = os.open(dest, flags)
    os.dup2(fd, 3)
    if fd != 3:
        os.close(fd)
    held = [3]
    if refs == 2:
        os.dup2(3, 4)
        held.append(4)
    return held


def execute(run, root):
    """Run the sequence natively; return (events, final present, final mode)."""
    work = tempfile.mkdtemp(dir=root)
    dest = os.path.join(work, "dest")
    src = os.path.join(work, "src")
    pm, um, dest_mode, tree, fd_state = run.state

    os.chmod(work, 0o700)
    if dest_mode is not None:
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        os.chmod(dest, dest_mode)
    saved_umask = os.umask(um)
    open_fds = setup_fd(work, dest, fd_state)
    os.chmod(work, pm)

    events = []

    def record(fn, stat=False):
        try:
            fn()
        except OSError as exc:
            events.append((-1, errno.errorcode.get(exc.errno, str(exc.errno)), None))
            return False
        events.append((0, None, mode_of(dest) if stat else None))
        return True

    def open_close(flags, mode=None):
        f = os.open(dest, flags) if mode is None else os.open(dest, flags, mode)
        os.close(f)

    def first_fd():
        return open_fds[0] if open_fds else 3

    def close_one():
        fd = first_fd()
        os.close(fd)
        if fd in open_fds:
            open_fds.remove(fd)
        return fd

    try:
        for op in M.SEQ_OPS[run.sequence]:
            name = op[0]
            if name == "create":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT, 0o666))
            elif name == "create_trunc":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666))
            elif name == "create_excl":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666))
            elif name == "open_w":
                record(lambda: open_close(os.O_WRONLY))
            elif name == "open_r":
                record(lambda: open_close(os.O_RDONLY))
            elif name == "stat":
                record(lambda: os.stat(dest), stat=True)
            elif name == "chmod":
                record(lambda: os.chmod(dest, op[1]))
            elif name == "unlink":
                record(lambda: os.unlink(dest))
            elif name == "rename_over":
                def do_rename():
                    s = os.open(src, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
                    os.close(s)
                    os.rename(src, dest)

                record(do_rename)
            elif name == "write_fd":
                record(lambda: os.write(first_fd(), b"x"))
            elif name == "fchmod_fd":
                record(lambda: os.fchmod(first_fd(), op[1]))
            elif name == "close_fd":
                record(close_one)
            elif name == "child_create":
                r, w = os.pipe()
                pid = os.fork()
                if pid == 0:
                    try:
                        os.close(r)
                        if tree == "fork_new":
                            os.umask(0o077)
                        f = os.open(dest, os.O_WRONLY | os.O_CREAT, 0o666)
                        os.close(f)
                        os.write(w, b"0")
                    except OSError as exc:
                        os.write(w, str(exc.errno).encode())
                    finally:
                        os._exit(0)
                os.close(w)
                payload = os.read(r, 32).decode() or "-1"
                os.close(r)
                os.waitpid(pid, 0)
                if payload == "0":
                    events.append((0, None, None))
                else:
                    try:
                        events.append((-1, errno.errorcode.get(int(payload), payload), None))
                    except ValueError:
                        events.append((-1, payload, None))
            else:
                raise AssertionError(name)
        final_mode = mode_of(dest)
    finally:
        os.umask(saved_umask)
        for fd in open_fds:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.chmod(work, 0o755)
            shutil.rmtree(work, ignore_errors=True)
        except OSError:
            pass

    return tuple(events), final_mode is not None, final_mode


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    args = parser.parse_args()

    if os.geteuid() == 0:
        print(
            "refusing: the modelled rules assume an unprivileged caller; run as a normal user",
            file=sys.stderr,
        )
        return 2

    build_run_list()
    if len(RUNS) > M.NATIVE_RUN_CAP:
        print(f"refusing: {len(RUNS)} runs exceed the cap {M.NATIVE_RUN_CAP}", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    # Scratch lives on the same volume as the evidence directory: the declared
    # filesystem is the one recorded in the artifact.
    root = tempfile.mkdtemp(dir=args.out, prefix="scratch-")
    start = time.monotonic()
    records = []
    try:
        for run in RUNS:
            predicted = M.observe(run.state, M.SEQ_OPS[run.sequence])
            actual_events, actual_present, actual_final = execute(run, root)
            predicted_events = None if predicted is None else predicted[0]
            match = predicted is not None and predicted_events == actual_events and predicted[2] == (
                actual_final if actual_present else None
            )
            records.append(
                {
                    "run": run.run_id,
                    "sequence": run.sequence,
                    "label": run.label,
                    "state": M.describe(run.state),
                    "kernel_native": {
                        "events": [list(e) for e in actual_events],
                        "final_mode": None if actual_final is None else oct(actual_final),
                    },
                    "model_prediction": None
                    if predicted is None
                    else {
                        "events": [list(e) for e in predicted_events],
                        "final_mode": None if predicted[2] is None else oct(predicted[2]),
                    },
                    "match": match,
                }
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    elapsed = time.monotonic() - start
    mismatches = [r for r in records if not r["match"]]
    document = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/native_probe.py",
        "model_version": M.MODEL_VERSION,
        "binary_under_test": None,
        "corrected_binary_blocked": True,
        "tracjit_built_or_run": False,
        "kernel": platform.release(),
        "filesystem_type": fs_type(args.out),
        "unprivileged": os.geteuid() != 0,
        "euid": os.geteuid(),
        "runs": len(records),
        "comparisons": len(records),
        "matches": len(records) - len(mismatches),
        "mismatches": mismatches,
        "elapsed_seconds": round(elapsed, 3),
        "records": records,
    }
    with open(os.path.join(args.out, "native_sample.json"), "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=2)
        fh.write("\n")

    print(
        json.dumps(
            {
                "runs": document["runs"],
                "matches": document["matches"],
                "mismatches": len(mismatches),
                "kernel": document["kernel"],
                "filesystem_type": document["filesystem_type"],
                "unprivileged": document["unprivileged"],
                "elapsed_seconds": document["elapsed_seconds"],
            },
            indent=2,
        )
    )
    return 0 if not mismatches else 1


if __name__ == "__main__":
    sys.exit(main())
