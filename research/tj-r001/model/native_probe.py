#!/usr/bin/env python3
"""TJ-R001 fixed native sample: does the model's permission arithmetic match the kernel?

This is a fidelity check, not a benchmark and not a test of TraceJIT. It runs ordinary
child processes in a directory on the workspace volume. It does not build, load or
invoke any TraceJIT binary; the corrected-binary gate of PROTOCOL.md section 1 stays closed.

The run list is frozen with PROTOCOL.md before execution. At most 48 runs.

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
    def __init__(self, run_id, sequence, state, umask, dest_mode, label=None, in_domain=True):
        self.run_id = run_id
        self.sequence = sequence
        self.state = state
        self.umask = umask
        self.dest_mode = dest_mode
        self.label = label
        self.in_domain = in_domain


RUNS = []


def add(sequence, state, label=None, in_domain=True):
    RUNS.append(
        Run(
            len(RUNS) + 1,
            sequence,
            state,
            state[1],
            state[2],
            label=label,
            in_domain=in_domain,
        )
    )


def build_run_list():
    # A. creation mode = literal & ~umask
    for um in (0o000, 0o022, 0o077):
        add("create666", M.make_state(0o755, um, None, "parent", "none"))
    # B. truncation preserves an existing mode, independent of umask
    for um in (0o000, 0o022):
        for dest in (0o600, 0o644, 0o664, 0o755):
            add("create_trunc666", M.make_state(0o755, um, dest, "parent", "none"))
    # C. rename replaces the destination inode, so its mode is the source's creation mode
    for um in (0o000, 0o022, 0o077):
        add("rename_over666", M.make_state(0o755, um, 0o644, "parent", "none"))
    # D. chmod before a truncating create: the pre-state mode cannot reach the observation
    for um in (0o000, 0o022):
        for dest in (0o600, 0o644, 0o664, 0o755):
            add("chmod600_create_trunc666", M.make_state(0o755, um, dest, "parent", "none"))
    # E. stat reports the mode
    for dest in (0o600, 0o644, 0o664, 0o755):
        add("stat", M.make_state(0o755, 0o022, dest, "parent", "none"))
    # F. open for write: every modelled mode has the owner write bit
    for dest in (0o600, 0o644, 0o664, 0o755):
        add("open_w", M.make_state(0o755, 0o022, dest, "parent", "none"))
    # G. parent without owner write+search denies the mutating operations
    add("create666", M.make_state(0o555, 0o022, None, "parent", "none"))
    add("unlink", M.make_state(0o555, 0o022, 0o644, "parent", "none"))
    add("rename_over666", M.make_state(0o555, 0o022, 0o644, "parent", "none"))
    # H. child creation mask
    add("child_create666", M.make_state(0o755, 0o022, None, "fork_same", "none"))
    add("child_create666", M.make_state(0o755, 0o022, None, "fork_new", "none"))
    # I. descriptor lifetime: a duplicated description survives close, a closed one does not
    add("close_fd_write_fd", M.make_state(0o755, 0o022, 0o644, "parent", "inh"))
    add("close_fd_write_fd", M.make_state(0o755, 0o022, 0o644, "parent", "inh_dup"))
    # J. write through an inherited descriptor after unlink
    add("unlink_write_fd", M.make_state(0o755, 0o022, 0o644, "parent", "inh"))
    # K. fidelity-only: a mode outside the frozen state space, checking the access rule
    add("open_w", M.make_state(0o755, 0o022, 0o444, "parent", "none"), in_domain=False)
    add("open_r", M.make_state(0o755, 0o022, 0o444, "parent", "none"), in_domain=False)


def predict(run):
    if run.in_domain:
        seq = dict(M.SEQUENCES)[run.sequence]
        obs = M.observe(run.state, seq)
        return obs
    # Out-of-domain fidelity rows: compute the formula directly, no model state.
    if run.sequence == "open_w":
        return (((-1, "EACCES", None),), run.dest_mode)
    if run.sequence == "open_r":
        return (((0, None, None),), run.dest_mode)
    raise AssertionError(run.sequence)


def prepare(root, run):
    """Build the pre-state in a fresh directory and return (path, parent_mode)."""
    parent_mode = run.state[0]
    work = tempfile.mkdtemp(dir=root)
    os.chmod(work, 0o700)
    if run.dest_mode is not None:
        dest = os.path.join(work, "dest")
        fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(fd)
        os.chmod(dest, run.dest_mode)
    os.chmod(work, parent_mode)
    return work


def execute(run, root):
    """Perform the sequence natively and return (events, final existence, final mode)."""
    work = prepare(root, run)
    dest = os.path.join(work, "dest")
    src = os.path.join(work, "src")
    events = []
    saved_umask = os.umask(run.umask)
    held = []
    try:
        def rec(fn, stat=False):
            """Run one operation; record (ret, errno, observed mode).

            Only `stat` returns a mode to the process, so only it records one. The
            final mode is compared separately, as the output artifact's metadata.
            """
            try:
                fn()
            except OSError as exc:
                events.append(
                    (-1, errno.errorcode.get(exc.errno, str(exc.errno)), None, run.sequence)
                )
                return False
            events.append((0, None, mode_of(dest) if stat else None, run.sequence))
            return True

        def open_close(path, flags, mode=None):
            fd = os.open(path, flags) if mode is None else os.open(path, flags, mode)
            os.close(fd)

        seq = run.sequence
        if seq in ("create666", "create_trunc666"):
            rec(lambda: open_close(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666))
        elif seq == "rename_over666":
            try:
                open_close(src, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
            except OSError as exc:
                # The source is created in the same directory, so a denied parent
                # denies the rename as a whole (the model has one event for it).
                events.append(
                    (-1, errno.errorcode.get(exc.errno, str(exc.errno)), None, seq)
                )
            else:
                rec(lambda: os.rename(src, dest))
        elif seq == "chmod600_create_trunc666":
            rec(lambda: os.chmod(dest, 0o600))
            rec(lambda: open_close(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666))
        elif seq == "stat":
            rec(lambda: os.stat(dest), stat=True)
        elif seq == "open_w":
            rec(lambda: open_close(dest, os.O_WRONLY))
        elif seq == "open_r":
            rec(lambda: open_close(dest, os.O_RDONLY))
        elif seq == "unlink":
            rec(lambda: os.unlink(dest))
        elif seq == "child_create666":
            pid = os.fork()
            if pid == 0:
                try:
                    if run.state[3] == "fork_new":
                        os.umask(0o077)
                    os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
                    os._exit(0)
                except OSError:
                    os._exit(1)
            _, status = os.waitpid(pid, 0)
            ok = os.waitstatus_to_exitcode(status) == 0
            events.append(((0 if ok else -1), (None if ok else "EACCES"), None, seq))
        elif seq in ("close_fd_write_fd", "unlink_write_fd"):
            base = os.open(dest, os.O_WRONLY)
            if base == 3:  # os.open already took fd 3; keep a separate description
                base = os.dup(base)
            os.dup2(base, 3)
            os.close(base)
            if run.state[4] == "inh_dup":
                os.dup2(3, 4)
                held.append(4)
            held.append(3)
            if seq == "unlink_write_fd":
                rec(lambda: os.unlink(dest))
                rec(lambda: os.write(3, b"x"))
            else:
                rec(lambda: os.close(3))
                held.remove(3)
                if 4 in held:
                    rec(lambda: os.write(4, b"x"))
                else:
                    rec(lambda: os.write(3, b"x"))
        else:
            raise AssertionError(seq)
    finally:
        os.umask(saved_umask)
        for fd in held:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            os.chmod(work, 0o755)
        except OSError:
            pass

    final_mode = mode_of(dest)
    final_present = os.path.exists(dest)
    shutil.rmtree(work, ignore_errors=True)
    # The model records the final mode, not a separate existence flag.
    return tuple(events), (final_mode if final_present else None)


def normalise_events(events):
    """Reduce a model or native event list to (ret, errno, observed mode)."""
    return [tuple(event[:3]) for event in events]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    args = parser.parse_args()

    build_run_list()
    if len(RUNS) > 48:
        print(f"refusing: {len(RUNS)} native runs exceed the frozen cap of 48", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    root = tempfile.mkdtemp(dir=args.out, prefix="scratch-")
    start = time.monotonic()
    records = []
    try:
        for run in RUNS:
            predicted = predict(run)
            actual_events, actual_final = execute(run, root)
            pred_events = normalise_events(predicted[0])
            actual_norm = normalise_events(actual_events)
            # A model `stat` returns the mode as the event value; the native `stat` row
            # records the same value, so the tuples compare directly.
            match = pred_events == actual_norm and predicted[1] == actual_final
            records.append(
                {
                    "run": run.run_id,
                    "sequence": run.sequence,
                    "state": [
                        oct(run.state[0]),
                        oct(run.state[1]),
                        None if run.state[2] is None else oct(run.state[2]),
                        run.state[3],
                        run.state[4],
                    ],
                    "in_model_domain": run.in_domain,
                    "kernel_native": {
                        "events": [list(e[:3]) for e in actual_norm],
                        "final_mode": None if actual_final is None else oct(actual_final),
                    },
                    "model_prediction": {
                        "events": [list(e[:3]) for e in pred_events],
                        "final_mode": None if predicted[1] is None else oct(predicted[1]),
                    },
                    "match": match,
                }
            )
    finally:
        shutil.rmtree(root, ignore_errors=True)

    elapsed = time.monotonic() - start
    sample = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/native_probe.py",
        "binary_under_test": None,
        "corrected_binary_blocked": True,
        "kernel": platform.release(),
        "filesystem_type": fs_type(args.out),
        "runs": len(records),
        "matches": sum(1 for r in records if r["match"]),
        "mismatches": [r for r in records if not r["match"]],
        "elapsed_seconds": round(elapsed, 3),
        "records": records,
    }
    with open(os.path.join(args.out, "native_sample.json"), "w", encoding="utf-8") as fh:
        json.dump(sample, fh, indent=2)
        fh.write("\n")

    print(
        json.dumps(
            {
                "runs": sample["runs"],
                "matches": sample["matches"],
                "mismatches": len(sample["mismatches"]),
                "filesystem_type": sample["filesystem_type"],
                "kernel": sample["kernel"],
                "elapsed_seconds": sample["elapsed_seconds"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
