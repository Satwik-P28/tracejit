#!/usr/bin/env python3
"""TJ-R001 fixed native sample, revision 3 (review findings R2-B1, R2-B2, R2-B3).

Changes from revision 2:

* every creating operation executes the literal the *model* declares (`op[1]`),
  not a hardcoded 0666 (R2-B1), and all three literals are exercised on an
  absent destination under all three umasks;
* descriptor slots are fixed integers: fd1 is file descriptor 3, fd2 is file
  descriptor 4. An operation always names its own slot, so closing fd1 and then
  writing fd1 is EBADF even when fd2 still holds the same description (R2-B2).
  There is no "first open descriptor" selection;
* initially orphaned descriptors are instantiated: the descriptor is opened,
  the path is unlinked, and the path is re-created, so the description and the
  path name different inodes. Descriptor and destination identity is verified
  with fstat and stat (R2-B3);
* both sides of the separating witness are run natively and the separation is
  checked, not assumed;
* the R3-B1 regression is one of the fixed runs: `unlink` on an absent
  destination under parent 0555 must return ENOENT, not EACCES. Revision 3
  missed exactly that intersection, and so did its oracle, which is why the two
  agreed;
* the artifact records the model version, the model source digest and the
  analysis digest, and the model gate recomputes every prediction and every
  aggregate from these records (R2-B4);
* the run list is `perm_model.NATIVE_RUNS`, so coverage cannot drift from the
  model.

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

SLOT_FD = {0: 3, 1: 4}
TEMP_FD = 9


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


def setup_descriptor(work, dest, dest_mode, fd_state):
    """Place the declared descriptor state on the fixed numbers 3 and 4.

    Returns an identity record for an open file description, or None.
    """
    for num in (3, 4, TEMP_FD):
        try:
            os.close(num)
        except OSError:
            pass

    s1, s2, ofd = fd_state
    slots = (s1, s2)

    # A slot that must look closed: give the number a real descriptor, then
    # close it. This is exactly "the number was valid and is not any more".
    for slot, num in SLOT_FD.items():
        if slots[slot] == M.SLOT_CLOSED:
            probe = os.open(work, os.O_RDONLY)
            os.close(probe)

    if ofd is None:
        return None

    access, bound = ofd
    flags = os.O_WRONLY if access == "rw" else os.O_RDONLY

    if bound:
        base = os.open(dest, flags)
    else:
        # Orphaned: the description must outlive the path entry.
        if dest_mode is None:
            created = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(created)
        base = os.open(dest, flags)
        os.unlink(dest)
        if dest_mode is not None:
            created = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            os.close(created)
            os.chmod(dest, dest_mode)

    # Move the description out of the low range before pinning the slots.
    os.dup2(base, TEMP_FD)
    os.close(base)
    base = TEMP_FD

    open_slots = [slot for slot in (0, 1) if slots[slot] == M.SLOT_OPEN]
    for slot in open_slots:
        os.dup2(base, SLOT_FD[slot])
    os.close(base)

    probe_num = SLOT_FD[open_slots[0]]
    fd_stat = os.fstat(probe_num)
    identity = {
        "slot": open_slots[0] + 1,
        "descriptor": probe_num,
        "fd_ino": fd_stat.st_ino,
        "fd_dev": fd_stat.st_dev,
    }
    if dest_mode is not None:
        dest_stat = os.stat(dest)
        identity.update(
            {
                "dest_ino": dest_stat.st_ino,
                "dest_dev": dest_stat.st_dev,
                "same_inode": (fd_stat.st_dev, fd_stat.st_ino)
                == (dest_stat.st_dev, dest_stat.st_ino),
            }
        )
    else:
        identity.update({"dest_ino": None, "dest_dev": None, "same_inode": False})
    return identity


def execute(state, sequence, root):
    """Run the sequence natively; return (events, final mode, identity)."""
    work = tempfile.mkdtemp(dir=root)
    dest = os.path.join(work, "dest")
    src = os.path.join(work, "src")
    pm, um, dest_mode, tree, fd_state = state

    os.chmod(work, 0o700)
    if dest_mode is not None:
        created = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.close(created)
        os.chmod(dest, dest_mode)
    saved_umask = os.umask(um)
    identity = setup_descriptor(work, dest, dest_mode, fd_state)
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

    try:
        for op in M.SEQ_OPS[sequence]:
            name = op[0]
            if name == "create":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT, op[1]))
            elif name == "create_trunc":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT | os.O_TRUNC, op[1]))
            elif name == "create_excl":
                record(lambda: open_close(os.O_WRONLY | os.O_CREAT | os.O_EXCL, op[1]))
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
                    s = os.open(src, os.O_WRONLY | os.O_CREAT | os.O_EXCL, op[1])
                    os.close(s)
                    os.rename(src, dest)

                record(do_rename)
            elif name == "write_fd":
                record(lambda: os.write(SLOT_FD[op[1]], b"x"))
            elif name == "fchmod_fd":
                record(lambda: os.fchmod(SLOT_FD[op[2]], op[1]))
            elif name == "close_fd":
                record(lambda: os.close(SLOT_FD[op[1]]))
            elif name == "child_create":
                r, w = os.pipe()
                pid = os.fork()
                if pid == 0:
                    try:
                        os.close(r)
                        if tree == "fork_new":
                            os.umask(0o077)
                        f = os.open(dest, os.O_WRONLY | os.O_CREAT, op[1])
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
        for num in (3, 4):
            try:
                os.close(num)
            except OSError:
                pass
        try:
            os.chmod(work, 0o755)
            shutil.rmtree(work, ignore_errors=True)
        except OSError:
            pass

    return tuple(events), final_mode, identity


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

    if len(M.NATIVE_RUNS) > M.NATIVE_RUN_CAP:
        print(f"refusing: {len(M.NATIVE_RUNS)} runs exceed the cap {M.NATIVE_RUN_CAP}", file=sys.stderr)
        return 2

    os.makedirs(args.out, exist_ok=True)
    # Scratch lives on the same volume as the evidence directory: the declared
    # filesystem is the one recorded in the artifact.
    root = tempfile.mkdtemp(dir=args.out, prefix="scratch-")
    start = time.monotonic()
    records = []
    try:
        for run, state in zip(M.NATIVE_RUNS, M.NATIVE_RUN_STATES):
            predicted = M.observe(state, M.SEQ_OPS[run["sequence"]])
            actual_events, actual_final, identity = execute(state, run["sequence"], root)
            predicted_form = M.prediction_form(predicted)
            kernel_form = {
                "events": [list(e) for e in actual_events],
                "final_mode": None if actual_final is None else oct(actual_final),
            }
            match = predicted_form is not None and predicted_form == kernel_form
            record = {
                "run": run["id"],
                "sequence": run["sequence"],
                "label": run["label"],
                "state": M.describe(state),
                "kernel_native": kernel_form,
                "model_prediction": predicted_form,
                "match": match,
                "identity": identity,
            }
            if "witness" in run:
                record["witness"] = run["witness"]
            records.append(record)
    finally:
        shutil.rmtree(root, ignore_errors=True)

    elapsed = time.monotonic() - start
    mismatches = [r for r in records if not r["match"]]

    # R2-B3: the two sides of the separating witness, checked natively.
    by_witness = {r["witness"]: r for r in records if "witness" in r}
    witness_check = {"present": set(by_witness) == set(M.WITNESS_LABELS)}
    if witness_check["present"]:
        orphan = by_witness["orphan"]
        bound = by_witness["bound"]
        orphan_ident = orphan.get("identity") or {}
        bound_ident = bound.get("identity") or {}
        orphan_final = orphan["kernel_native"]["final_mode"]
        bound_final = bound["kernel_native"]["final_mode"]
        witness_check.update(
            {
                "orphan_run": orphan["run"],
                "bound_run": bound["run"],
                "sequence": orphan["sequence"],
                "orphan_same_inode": orphan_ident.get("same_inode"),
                "bound_same_inode": bound_ident.get("same_inode"),
                "orphan_fd_ino": orphan_ident.get("fd_ino"),
                "orphan_dest_ino": orphan_ident.get("dest_ino"),
                "bound_fd_ino": bound_ident.get("fd_ino"),
                "bound_dest_ino": bound_ident.get("dest_ino"),
                "orphan_final_mode": orphan_final,
                "bound_final_mode": bound_final,
            }
        )
        witness_check["separated"] = bool(
            orphan_ident.get("same_inode") is False
            and bound_ident.get("same_inode") is True
            and orphan_final == "0o644"
            and bound_final == "0o600"
            and orphan["match"]
            and bound["match"]
        )
    else:
        witness_check["separated"] = False

    states = M.all_states()
    document = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/native_probe.py",
        "model_version": M.MODEL_VERSION,
        "model_source_sha256": M.model_source_digest(),
        "analysis_digest": M.analysis_digest(states),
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
        "witness_check": witness_check,
        "records": records,
    }
    with open(os.path.join(args.out, "native_sample.json"), "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=2)
        fh.write("\n")

    print(
        json.dumps(
            {
                "model_version": M.MODEL_VERSION,
                "runs": document["runs"],
                "matches": document["matches"],
                "mismatches": len(mismatches),
                "kernel": document["kernel"],
                "filesystem_type": document["filesystem_type"],
                "unprivileged": document["unprivileged"],
                "witness_check": witness_check,
                "elapsed_seconds": document["elapsed_seconds"],
            },
            indent=2,
        )
    )
    if mismatches:
        for record in mismatches:
            print(
                json.dumps(
                    {
                        "run": record["run"],
                        "label": record["label"],
                        "predicted": record["model_prediction"],
                        "kernel": record["kernel_native"],
                    }
                ),
                file=sys.stderr,
            )
        return 1
    if not witness_check.get("separated"):
        print("refusing: the separating witness was not reproduced natively", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
