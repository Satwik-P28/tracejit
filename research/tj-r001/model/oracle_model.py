#!/usr/bin/env python3
"""Independent oracle for the TJ-R001 permissions model, revision 3.

This module recomputes every observation from the syscall rules in a different
representation from `perm_model.py`: a dict state with two descriptor slots and
one open file description, digit-wise permission tests and an operation table.
It shares only the *input* enumeration (the state tuples and sequence list are
the protocol's declaration, not its logic). Any difference between the two
matrices is a defect and is reported by `contract_compiler.py`.

The rules encoded here were checked against the kernel by
`model/semantics_probe.py`; see `evidence/semantics_probe.json`.

A warning that this revision had to learn: two implementations of the same
wrong rule agree. Revision 3 checked parent write permission before checking
whether the destination exists for `unlink`, in this file and in the model, so
it reported zero disagreements on a rule the kernel does not implement. The
kernel checks are `semantics_probe.py` and the native sample; oracle agreement
is a coding check, not kernel evidence.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import perm_model as M  # noqa: E402  (input enumeration only)


def to_dict(state):
    pm, um, path, tree, fd = state
    s1, s2, ofd = fd
    return {
        "parent": pm,
        "umask": um,
        "path": path,
        "tree": tree,
        "slots": [s1, s2],
        "ofd": None if ofd is None else {"acc": ofd[0], "bound": ofd[1]},
    }


def owner_bits(mode, shift=6):
    return (mode >> shift) & 0b111


def owner_can_write(mode):
    return owner_bits(mode) & 0b010 != 0


def owner_can_read(mode):
    return owner_bits(mode) & 0b100 != 0


def owner_can_open_dir(mode):
    return owner_bits(mode) & 0b011 == 0b011


def apply_mask(literal, mask):
    return literal & (0o777 ^ mask)


def trans(st, op):
    """Return (new_state, event) or None when inapplicable."""
    name = op[0]
    path = st["path"]
    slots = st["slots"]
    ofd = st["ofd"]
    new = {
        "parent": st["parent"],
        "umask": st["umask"],
        "path": path,
        "tree": st["tree"],
        "slots": list(slots),
        "ofd": None if ofd is None else dict(ofd),
    }

    def event(ret, err, mode=None):
        return (ret, err, mode)

    def unbind():
        if new["ofd"] is not None and new["ofd"]["bound"]:
            new["ofd"] = {"acc": new["ofd"]["acc"], "bound": False}

    if name in ("create", "create_trunc"):
        if path is not None:
            return (st, event(0, None, path)) if owner_can_write(path) else (
                st, event(-1, "EACCES"))
        if not owner_can_open_dir(st["parent"]):
            return st, event(-1, "EACCES")
        new["path"] = apply_mask(op[1], st["umask"])
        return new, event(0, None, new["path"])

    if name == "create_excl":
        if path is not None:
            return st, event(-1, "EEXIST")
        if not owner_can_open_dir(st["parent"]):
            return st, event(-1, "EACCES")
        new["path"] = apply_mask(op[1], st["umask"])
        return new, event(0, None, new["path"])

    if name == "open_w":
        if path is None:
            return st, event(-1, "ENOENT")
        return (st, event(0, None, path)) if owner_can_write(path) else (st, event(-1, "EACCES"))

    if name == "open_r":
        if path is None:
            return st, event(-1, "ENOENT")
        return (st, event(0, None, path)) if owner_can_read(path) else (st, event(-1, "EACCES"))

    if name == "stat":
        if path is None:
            return st, event(-1, "ENOENT")
        return st, event(0, None, path)

    if name == "chmod":
        if path is None:
            return st, event(-1, "ENOENT")
        new["path"] = op[1]
        return new, event(0, None, op[1])

    if name == "unlink":
        # Existence first, permission second (R3-B1). The lookup that reports
        # ENOENT does not need write permission on the parent.
        if path is None:
            return st, event(-1, "ENOENT")
        if not owner_can_open_dir(st["parent"]):
            return st, event(-1, "EACCES")
        new["path"] = None
        unbind()
        return new, event(0, None)

    if name == "rename_over":
        if not owner_can_open_dir(st["parent"]):
            return st, event(-1, "EACCES")
        new["path"] = apply_mask(op[1], st["umask"])
        unbind()
        return new, event(0, None, new["path"])

    if name == "write_fd":
        slot = op[1]
        if new["slots"][slot] != M.SLOT_OPEN or new["ofd"] is None:
            return st, event(-1, "EBADF")
        return (st, event(0, None, path)) if new["ofd"]["acc"] == "rw" else (
            st, event(-1, "EBADF"))

    if name == "fchmod_fd":
        mode, slot = op[1], op[2]
        if new["slots"][slot] != M.SLOT_OPEN or new["ofd"] is None:
            return st, event(-1, "EBADF")
        if new["ofd"]["bound"] and path is not None:
            new["path"] = mode
            return new, event(0, None, mode)
        return st, event(0, None, path)

    if name == "close_fd":
        slot = op[1]
        if new["slots"][slot] != M.SLOT_OPEN:
            return st, event(-1, "EBADF")
        new["slots"][slot] = M.SLOT_CLOSED
        if M.SLOT_OPEN not in new["slots"]:
            new["ofd"] = None
        return new, event(0, None)

    if name == "child_create":
        if st["tree"] == "parent":
            return None
        mask = 0o077 if st["tree"] == "fork_new" else st["umask"]
        if path is not None:
            if not owner_can_write(path):
                return st, event(-1, "EACCES")
            return st, event(0, None, path)
        if not owner_can_open_dir(st["parent"]):
            return st, event(-1, "EACCES")
        new["path"] = apply_mask(op[1], mask)
        return new, event(0, None, new["path"])

    raise AssertionError(name)


def observe(state, ops):
    st = to_dict(state)
    events = []
    for op in ops:
        result = trans(st, op)
        if result is None:
            return None
        st, event = result
        events.append((event[0], event[1], event[2] if op[0] == "stat" else None))
    return (tuple(events), st["path"] is not None, st["path"])


def matrix(states, sequences=None):
    sequences = sequences if sequences is not None else M.SEQUENCES
    return {
        (i, j): observe(s, seq)
        for i, s in enumerate(states)
        for j, (_, seq) in enumerate(sequences)
    }
