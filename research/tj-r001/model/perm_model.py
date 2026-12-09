#!/usr/bin/env python3
"""TJ-R001 permission-state model, revision 4 (third post-review repair).

Revision 3 was reviewed and one further targeted repair round was authorised.
This revision answers the three findings of that review and nothing else.

  R3-B1  `unlink` discovers an absent destination before it checks parent
         write permission. Absent destination + parent 0555 is ENOENT, not
         EACCES. The rule was wrong in this model *and* in the oracle, which is
         why the oracle agreed: a second implementation of the same wrong rule
         is not kernel evidence. Both are corrected, and the case is a native
         regression run.
  R3-B2  Propositions 2 and 4 are repaired. The join is proved with the
         equivalence closure of the union of the stable sound relations (a
         join by non-empty intersections is a common refinement, so that proof
         did not work). Proposition 4 claims conditional, not global,
         redundancy. The separating witness is scoped to the bounded sequence
         set; it is not evidence that omitting inode binding is sound once the
         sequence set is closed under composition.
  R3-B3  The gate derives the compiler pair measurements, the oracle
         disagreement count, the control outcomes and the descriptor inode
         identities from the states, the keys and the run records. It no longer
         trusts a reported count or a summary boolean.

Revision-3 findings, still answered here:

  R2-B1  The native harness executes the declared creation literal (`op[1]`)
         for every creating operation, and covers all three literals on an
         absent destination under all three umasks.
  R2-B2  Descriptor *slots* are modelled individually (fd1 and fd2), and one
         open file description may be shared by both slots (a duplicated
         descriptor). Operations name a fixed slot, so closing fd1 and then
         writing fd1 is EBADF while writing fd2 still succeeds.
  R2-B3  The native harness instantiates initially orphaned descriptors and
         both sides of the separating witness, and verifies descriptor and
         destination identity with fstat and stat.
  R2-B4  The decision gate binds every artifact to this model version, this
         source digest and this analysis digest, checks complete coverage,
         recomputes every aggregate from the individual records, and requires
         the compiler controls.
  R2-B5  Applicability is an explicit observation (`INAPPLICABLE`). Soundness
         is equality of the extended observation on every declared sequence,
         so the join of sound partitions is sound without extra assumptions.
         Proposition 3 is stated on the stable closure, not on the bounded
         signatures.
  R2-B6  Merged pairs and oracle-confirmed accepted pairs are separate
         quantities in the compiler artifact and in the report.

Usage:  python3 research/tj-r001/model/perm_model.py --out research/tj-r001/evidence
        [--native research/tj-r001/evidence/native_sample.json]
        [--compiler research/tj-r001/evidence/compiler_evidence.json]
"""

from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import os
import resource
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MODEL_VERSION = "4.0.0-post-review-3"

# Findings closed by this revision, printed into the artifact so a stale
# evidence file names the review that it answers.
REVISION_FINDINGS = ["R3-B1", "R3-B2", "R3-B3"]

# ---------------------------------------------------------------------------
# Protocol parameters (PROTOCOL.md section 3, amendments A-1 and A-2)
# ---------------------------------------------------------------------------

PARENT_MODES = [0o755, 0o775, 0o555]
UMASKS = [0o000, 0o022, 0o077]
# Initial destination modes: the four reviewer-framed modes plus 0444, the only
# write-denied destination, and 0666, which `0666 & ~0000` emits (closure).
MODES = [0o600, 0o644, 0o664, 0o666, 0o755, 0o444]
TREES = ["parent", "fork_same", "fork_new"]

# Descriptor state: two slots plus at most one open file description.
#
#   fd = (slot1, slot2, ofd)
#   slot in {"absent", "closed", "open"}
#   ofd  in {None, (access, bound)}, access in {"ro", "rw"}, bound in {True, False}
#
# Invariants (invalid combinations are not enumerated):
#   * `ofd is None` iff no slot is "open";
#   * `bound` is False when the path is absent (nothing names the inode).
#
# A duplicated descriptor is two "open" slots that share one `ofd`. Access mode
# and inode binding belong to the open file description, not to the slot, so
# both slots always agree on them. That is the R2-B2 repair: slot lifetime and
# description lifetime are separate, and no reference count is needed, because
# every operation names one slot.
SLOT_ABSENT = "absent"
SLOT_CLOSED = "closed"
SLOT_OPEN = "open"
SLOT_VALUES = (SLOT_ABSENT, SLOT_CLOSED, SLOT_OPEN)

FD_NONE = (SLOT_ABSENT, SLOT_ABSENT, None)


def fd_of(slot1=SLOT_ABSENT, slot2=SLOT_ABSENT, access=None, bound=False):
    ofd = None if access is None else (access, bound)
    return (slot1, slot2, ofd)


def all_fd_values(path_present: bool):
    values = []
    for s1 in (SLOT_ABSENT, SLOT_CLOSED):
        for s2 in (SLOT_ABSENT, SLOT_CLOSED):
            values.append((s1, s2, None))
    bounds = [True, False] if path_present else [False]
    for access in ("ro", "rw"):
        for bound in bounds:
            for s1 in SLOT_VALUES:
                for s2 in SLOT_VALUES:
                    if SLOT_OPEN not in (s1, s2):
                        continue
                    values.append((s1, s2, (access, bound)))
    return values


def fd_valid(fd, path_present) -> bool:
    s1, s2, ofd = fd
    if s1 not in SLOT_VALUES or s2 not in SLOT_VALUES:
        return False
    open_slots = [s for s in (s1, s2) if s == SLOT_OPEN]
    if ofd is None:
        return not open_slots
    if not isinstance(ofd, tuple) or len(ofd) != 2:
        return False
    access, bound = ofd
    if access not in ("ro", "rw") or not isinstance(bound, bool):
        return False
    if bound and not path_present:
        return False
    return bool(open_slots)


EVALUATION_CAP = 250_000
CPU_CAP_SECONDS = 2 * 3600
NATIVE_RUN_CAP = 96

DIMENSIONS = ["parent_mode", "umask", "dest_presence", "dest_mode", "tree", "fd"]
FD_FACETS = [
    "slot1_validity",
    "slot2_validity",
    "slot1_closed_vs_absent",
    "slot2_closed_vs_absent",
    "slot_count",
    "access",
    "binding",
]

MODE_OCT = {m: oct(m) for m in MODES}


def make_state(pm, um, path, tree, fd):
    return (pm, um, path, tree, fd)


def valid_state(s) -> bool:
    pm, um, path, tree, fd = s
    if pm not in PARENT_MODES or um not in UMASKS or tree not in TREES:
        return False
    if path is not None and path not in MODES:
        return False
    return fd_valid(fd, path is not None)


def all_states():
    out = []
    for pm, um, tree in itertools.product(PARENT_MODES, UMASKS, TREES):
        for path in [None] + MODES:
            for fd in all_fd_values(path is not None):
                out.append(make_state(pm, um, path, tree, fd))
    return out


# ---------------------------------------------------------------------------
# Kernel rules (MODEL.md section 2.3), each verified by semantics_probe.py
# ---------------------------------------------------------------------------


def can_dir(pm: int) -> bool:
    """Owner write+search on the parent; the caller owns both objects."""
    return ((pm >> 6) & 0o3) == 0o3


def can_write(m) -> bool:
    return m is not None and bool(m & 0o200)


def can_read(m) -> bool:
    return m is not None and bool(m & 0o400)


def dest_access(path):
    if path is None:
        return None
    return (can_read(path), can_write(path))


def creation_mode(literal: int, umask_value: int) -> int:
    return literal & ~umask_value & 0o777


# Primitive operations. A descriptor operation names one slot: 0 is fd1, 1 is fd2.
SEQUENCES = [
    # Single-operation sequences on the path.
    ("create666", (("create", 0o666),)),
    ("create664", (("create", 0o664),)),
    ("create600", (("create", 0o600),)),
    ("create_excl666", (("create_excl", 0o666),)),
    ("create_trunc666", (("create_trunc", 0o666),)),
    ("open_w", (("open_w",),)),
    ("open_r", (("open_r",),)),
    ("stat", (("stat",),)),
    ("chmod600", (("chmod", 0o600),)),
    ("chmod644", (("chmod", 0o644),)),
    ("unlink", (("unlink",),)),
    ("rename_over666", (("rename_over", 0o666),)),
    ("child_create666", (("child_create", 0o666),)),
    # Single-operation sequences on one descriptor slot.
    ("write_fd1", (("write_fd", 0),)),
    ("write_fd2", (("write_fd", 1),)),
    ("fchmod_fd600_1", (("fchmod_fd", 0o600, 0),)),
    ("fchmod_fd600_2", (("fchmod_fd", 0o600, 1),)),
    ("close_fd1", (("close_fd", 0),)),
    ("close_fd2", (("close_fd", 1),)),
    # Multi-operation sequences.
    ("create666_chmod600", (("create", 0o666), ("chmod", 0o600))),
    ("stat_chmod600", (("stat",), ("chmod", 0o600))),
    ("create666_stat", (("create", 0o666), ("stat",))),
    ("chmod600_create_trunc666", (("chmod", 0o600), ("create_trunc", 0o666))),
    ("rename_over666_stat", (("rename_over", 0o666), ("stat",))),
    ("create666_open_w", (("create", 0o666), ("open_w",))),
    ("unlink_write_fd1", (("unlink",), ("write_fd", 0))),
    ("unlink_write_fd2", (("unlink",), ("write_fd", 1))),
    ("unlink_fchmod600_stat_1", (("unlink",), ("fchmod_fd", 0o600, 0), ("stat",))),
    ("unlink_fchmod600_stat_2", (("unlink",), ("fchmod_fd", 0o600, 1), ("stat",))),
    ("close_fd1_write_fd1", (("close_fd", 0), ("write_fd", 0))),
    ("close_fd1_write_fd2", (("close_fd", 0), ("write_fd", 1))),
    ("close_fd2_write_fd1", (("close_fd", 1), ("write_fd", 0))),
    ("close_fd1_create666", (("close_fd", 0), ("create", 0o666))),
    ("close_fd2_create666", (("close_fd", 1), ("create", 0o666))),
    ("close_fd1_close_fd2_write_fd2", (("close_fd", 0), ("close_fd", 1), ("write_fd", 1))),
    ("close_fd1_close_fd1_write_fd1", (("close_fd", 0), ("close_fd", 0), ("write_fd", 0))),
    ("close_fd1_fchmod600_stat2", (("close_fd", 0), ("fchmod_fd", 0o600, 1), ("stat",))),
    ("write_fd1_fchmod600_stat1", (("write_fd", 0), ("fchmod_fd", 0o600, 0), ("stat",))),
    ("write_fd2_fchmod600_stat2", (("write_fd", 1), ("fchmod_fd", 0o600, 1), ("stat",))),
]

# Probes are runnable operation lists that are deliberately NOT part of the
# declared alphabet: the witness is equal on the whole alphabet and separates
# only under a probe. A contract for a program whose operations include the
# probe therefore needs the binding fact, which is the point of the witness.
PROBES = [
    ("chmod644_fchmod600_1", (("chmod", 0o644), ("fchmod_fd", 0o600, 0))),
]

SEQ_NAMES = [name for name, _ in SEQUENCES]
SEQ_OPS = dict(SEQUENCES)
SEQ_OPS.update(dict(PROBES))

PRIMITIVE_OPS = [
    (op[0],) if len(op) == 1 else op for op in [
        ("create", 0o666),
        ("create", 0o664),
        ("create", 0o600),
        ("create_excl", 0o666),
        ("create_trunc", 0o666),
        ("open_w",),
        ("open_r",),
        ("stat",),
        ("chmod", 0o600),
        ("chmod", 0o644),
        ("unlink",),
        ("rename_over", 0o666),
        ("child_create", 0o666),
        ("write_fd", 0),
        ("write_fd", 1),
        ("fchmod_fd", 0o600, 0),
        ("fchmod_fd", 0o600, 1),
        ("close_fd", 0),
        ("close_fd", 1),
    ]
]

SESSION_TRAJECTORIES = [
    ("create_then_excl_then_stat", ["create666", "create_excl666", "stat"]),
    ("trunc_then_chmod_then_stat", ["create_trunc666", "chmod600", "stat"]),
    ("unlink_then_create_then_stat", ["unlink", "create666", "stat"]),
    ("close_then_write_then_close", ["close_fd1", "write_fd1", "close_fd1"]),
    ("chmod_then_trunc_then_excl", ["chmod600", "create_trunc666", "create_excl666"]),
    ("rename_then_stat_then_chmod", ["rename_over666", "stat", "chmod644"]),
    ("dup_then_close_then_write_other", ["close_fd1", "write_fd2", "close_fd2"]),
]

INAPPLICABLE = ("inapplicable",)


# ---------------------------------------------------------------------------
# Transition and observation
# ---------------------------------------------------------------------------


def _unbind(fd):
    s1, s2, ofd = fd
    if ofd is not None and ofd[1]:
        ofd = (ofd[0], False)
    return (s1, s2, ofd)


def step(state, op):
    """Return (next_state, event), or None when the operation is inapplicable."""
    pm, um, path, tree, fd = state
    kind = op[0]

    def ev(ret, err, mode=None):
        return (ret, err, mode)

    if kind in ("create", "create_trunc"):
        literal = op[1]
        if path is None:
            if not can_dir(pm):
                return state, ev(-1, "EACCES")
            new_mode = creation_mode(literal, um)
            return make_state(pm, um, new_mode, tree, fd), ev(0, None, new_mode)
        # Existing entry: the kernel checks the file's write permission, not the
        # directory's (B1).
        if not can_write(path):
            return state, ev(-1, "EACCES")
        return state, ev(0, None, path)

    if kind == "create_excl":
        literal = op[1]
        if path is not None:
            # Existence is reported before the parent-directory check.
            return state, ev(-1, "EEXIST")
        if not can_dir(pm):
            return state, ev(-1, "EACCES")
        new_mode = creation_mode(literal, um)
        return make_state(pm, um, new_mode, tree, fd), ev(0, None, new_mode)

    if kind == "open_w":
        if path is None:
            return state, ev(-1, "ENOENT")
        if not can_write(path):
            return state, ev(-1, "EACCES")
        return state, ev(0, None, path)

    if kind == "open_r":
        if path is None:
            return state, ev(-1, "ENOENT")
        if not can_read(path):
            return state, ev(-1, "EACCES")
        return state, ev(0, None, path)

    if kind == "stat":
        if path is None:
            return state, ev(-1, "ENOENT")
        return state, ev(0, None, path)

    if kind == "chmod":
        if path is None:
            return state, ev(-1, "ENOENT")
        return make_state(pm, um, op[1], tree, fd), ev(0, None, op[1])

    if kind == "unlink":
        # The kernel resolves the entry before it asks for write permission on
        # the parent directory: an absent destination is ENOENT even when the
        # parent denies write (R3-B1). The opposite order was wrong in revision
        # 3 and in the oracle. `semantics_probe.py` and the native run labeled
        # "R3-B1: unlink absent dest, parent 0555: ENOENT" (run 48) record the
        # kernel's answer. Cite that label, not the ordinal: the ordinal shifts.
        if path is None:
            return state, ev(-1, "ENOENT")
        if not can_dir(pm):
            return state, ev(-1, "EACCES")
        return make_state(pm, um, None, tree, _unbind(fd)), ev(0, None)

    if kind == "rename_over":
        if not can_dir(pm):
            return state, ev(-1, "EACCES")
        new_mode = creation_mode(op[1], um)
        return make_state(pm, um, new_mode, tree, _unbind(fd)), ev(0, None, new_mode)

    if kind == "write_fd":
        slot = op[1]
        slots = fd[:2]
        ofd = fd[2]
        if slots[slot] != SLOT_OPEN:
            return state, ev(-1, "EBADF")
        if ofd is None or ofd[0] != "rw":
            return state, ev(-1, "EBADF")
        return state, ev(0, None, path)

    if kind == "fchmod_fd":
        mode = op[1]
        slot = op[2]
        slots = fd[:2]
        ofd = fd[2]
        if slots[slot] != SLOT_OPEN:
            return state, ev(-1, "EBADF")
        if ofd is not None and ofd[1] and path is not None:
            return make_state(pm, um, mode, tree, fd), ev(0, None, mode)
        # Orphaned open file description: the change is real but the path does
        # not name that inode.
        return state, ev(0, None, path)

    if kind == "close_fd":
        slot = op[1]
        slots = list(fd[:2])
        ofd = fd[2]
        if slots[slot] != SLOT_OPEN:
            return state, ev(-1, "EBADF")
        slots[slot] = SLOT_CLOSED
        if SLOT_OPEN not in slots:
            ofd = None
        return make_state(pm, um, path, tree, (slots[0], slots[1], ofd)), ev(0, None)

    if kind == "child_create":
        if tree == "parent":
            return None
        literal = op[1]
        child_um = 0o077 if tree == "fork_new" else um
        if path is None:
            if not can_dir(pm):
                return state, ev(-1, "EACCES")
            new_mode = creation_mode(literal, child_um)
            return make_state(pm, um, new_mode, tree, fd), ev(0, None, new_mode)
        if not can_write(path):
            return state, ev(-1, "EACCES")
        return state, ev(0, None, path)

    raise AssertionError(kind)


def observe(state, sequence):
    """(events, final present, final mode), or None when inapplicable.

    Only `stat` makes a mode visible at an operation. The final mode is always
    visible: it is the artifact's metadata.
    """
    st = state
    events = []
    for op in sequence:
        result = step(st, op)
        if result is None:
            return None
        st, event = result
        events.append((event[0], event[1], event[2] if op[0] == "stat" else None))
    return (tuple(events), st[2] is not None, st[2])


def ext_observe(state, sequence):
    """Extended observation: inapplicability is an observable value (R2-B5)."""
    o = observe(state, sequence)
    return INAPPLICABLE if o is None else o


def apply_named(state, name):
    st = state
    for op in SEQ_OPS[name]:
        result = step(st, op)
        if result is None:
            return None
        st, _ = result
    return st


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------


def k_identity(s):
    return ()


def k_umask(s):
    return (s[1],)


def k_dest_class(s):
    return (s[2] is None,)


def k_pr79_flat(s):
    return (s[0], s[1], s[3], s[2])


def k_full(s):
    return s


def k_parent_access(s):
    return (can_dir(s[0]), s[1], s[3], s[2], s[4])


def k_dest_access(s):
    return (s[0], s[1], s[3], s[2] is None, dest_access(s[2]), s[4])


CONTRACTS = {
    "K0_identity_only": k_identity,
    "K1_umask_only": k_umask,
    "K2_dest_class": k_dest_class,
    "K3_pr79_flat_no_fd": k_pr79_flat,
    "K4_full_state": k_full,
    "K5_parent_access_class": k_parent_access,
    "K6_dest_access_class": k_dest_access,
}

ABLATIONS = {
    "A1_no_umask": lambda s: (s[0], s[3], s[2], s[4]),
    "A2_no_parent": lambda s: (s[1], s[3], s[2], s[4]),
    "A3_parent_access": k_parent_access,
    "A4_dest_class": lambda s: (s[0], s[1], s[3], s[2] is None, s[4]),
    "A5_no_tree": lambda s: (s[0], s[1], s[2], s[4]),
    "A6_no_fd": k_pr79_flat,
    "A7_no_permission_state": k_identity,
}

# Revision-1 control, re-evaluated under the corrected semantics. PC4 is
# expected to FAIL: closing a descriptor that does not exist is EBADF, which
# revision 1 modelled as success. The failure is kept as evidence.
POSITIVE_CONTROLS = [
    {
        "id": "PC1",
        "label": "parent 0755 and 0775 agree for the owner",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_NONE),
        "b": make_state(0o775, 0o022, 0o644, "parent", FD_NONE),
        "sequence": "create666_stat",
        "revision": 1,
    },
    {
        "id": "PC2",
        "label": "a chmod overwrites the destination pre-state mode",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_NONE),
        "b": make_state(0o755, 0o022, 0o664, "parent", FD_NONE),
        "sequence": "create666_chmod600",
        "revision": 1,
    },
    {
        "id": "PC3",
        "label": "the 0600 literal has no bit the umask can clear",
        "a": make_state(0o755, 0o022, None, "parent", FD_NONE),
        "b": make_state(0o755, 0o077, None, "parent", FD_NONE),
        "sequence": "create600",
        "revision": 1,
    },
    {
        "id": "PC4",
        "label": "revision 1: close a descriptor that does not exist",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "b": make_state(0o755, 0o022, 0o644, "parent", FD_NONE),
        "sequence": "close_fd1_create666",
        "revision": 1,
    },
    {
        "id": "PC4b",
        "label": "corrected: a closed slot and a never-opened slot are indistinguishable",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_CLOSED, SLOT_ABSENT)),
        "b": make_state(0o755, 0o022, 0o644, "parent", FD_NONE),
        "sequence": "write_fd1",
        "revision": 2,
    },
    {
        "id": "PC4c",
        "label": "corrected: the descriptor access mode is invisible to path operations",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "b": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "ro", True)),
        "sequence": "close_fd1_create666",
        "revision": 2,
    },
    {
        "id": "PC5",
        "label": "rename replaces the destination inode and its mode",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_NONE),
        "b": make_state(0o755, 0o022, 0o600, "parent", FD_NONE),
        "sequence": "rename_over666",
        "revision": 1,
    },
    {
        "id": "PC6",
        "label": "revision 3: an operation on fd1 does not depend on fd2",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "b": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_CLOSED, "rw", True)),
        "sequence": "write_fd1",
        "revision": 3,
    },
]

# Controls that must be REFUSED. PCX1 is the reviewer's counterexample: with a
# shared description, closing fd1 makes fd1 EBADF but fd2 must still work. A
# model that treats the two slot numbers as one descriptor cannot separate the
# two states, and the gate fails.
COUNTEREXAMPLE_CONTROLS = [
    {
        "id": "PCX1",
        "label": "closing fd1 leaves fd2 usable only when fd2 exists",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "b": make_state(0o755, 0o022, 0o644, "parent", fd_of(SLOT_OPEN, SLOT_CLOSED, "rw", True)),
        "sequence": "close_fd1_write_fd2",
    },
]

GATE_CONTROLS = ["PC1", "PC2", "PC3", "PC4b", "PC4c", "PC5", "PC6"]
GATE_COUNTEREXAMPLES = ["PCX1"]

# The separating witness of R2-B3. The two states differ only in whether the
# open file description still names the inode the path names. They have equal
# extended observations on every declared sequence, and the sequence below
# separates them once the path mode changes.
WITNESS_A = make_state(0o755, 0o000, 0o600, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "ro", False))
WITNESS_B = make_state(0o755, 0o000, 0o600, "parent", fd_of(SLOT_OPEN, SLOT_ABSENT, "ro", True))
WITNESS_SEPARATOR = "chmod644_fchmod600_1"  # a probe, not a declared sequence


# ---------------------------------------------------------------------------
# Native run list (single source of truth for coverage and for the gate)
# ---------------------------------------------------------------------------


def S(pm, um, dest, tree="parent", fd=FD_NONE):
    return make_state(pm, um, dest, tree, fd)


def _native_runs():
    runs = []

    def add(sequence, state, label, witness=None):
        if sequence not in SEQ_OPS:
            raise AssertionError(sequence)
        if not valid_state(state):
            raise AssertionError(f"native run outside the domain: {state}")
        run = {"id": len(runs) + 1, "sequence": sequence, "label": label}
        if witness is not None:
            run["witness"] = witness
        runs.append(run)
        runs[-1]["state_tuple"] = state

    # R2-B1: every declared creation literal, on an absent destination, under
    # every umask. The native harness must execute the literal, not a constant.
    for literal, seq in ((0o666, "create666"), (0o664, "create664"), (0o600, "create600")):
        for um in (0o000, 0o022, 0o077):
            add(seq, S(0o755, um, None), f"absent dest, literal {oct(literal)}, umask {oct(um)}")
    # Existing destination: file permission decides, not the parent (B1).
    for seq in ("create666", "create_trunc666", "create_excl666", "open_w"):
        add(seq, S(0o555, 0o022, 0o644), f"{seq} existing dest, parent 0555")
    add("create664", S(0o755, 0o022, 0o644), "create0664 existing dest 0644")
    add("create600", S(0o755, 0o022, 0o644), "create0600 existing dest 0644")
    # Absent destination under a denied parent.
    for seq in ("create666", "create664", "create600", "create_excl666"):
        add(seq, S(0o555, 0o022, None), f"{seq} absent dest, parent 0555")
    # A write-denied destination.
    for seq in ("create666", "create664", "create_trunc666", "create_excl666", "open_w", "open_r"):
        add(seq, S(0o755, 0o022, 0o444), f"{seq} read-only dest")
    # Truncation preserves the existing mode.
    for um, dest in ((0o000, 0o664), (0o022, 0o755), (0o022, 0o600)):
        add("create_trunc666", S(0o755, um, dest), f"trunc dest {oct(dest)} umask {oct(um)}")
    # Rename replaces the destination inode.
    for um in (0o000, 0o022, 0o077):
        add("rename_over666", S(0o755, um, 0o644), f"rename umask {oct(um)}")
    add("rename_over666", S(0o555, 0o022, 0o644), "rename denied parent")
    # stat, and the intermediate observation of stat before chmod.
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
    # R3-B1: the intersection that revision 3 missed. An absent destination
    # under a write-denied parent is ENOENT, because existence is discovered
    # before permission is needed.
    add("unlink", S(0o555, 0o022, None),
        "R3-B1: unlink absent dest, parent 0555: ENOENT")
    # Child creation.
    add("child_create666", S(0o755, 0o022, None, "fork_same"), "child inherited mask")
    add("child_create666", S(0o755, 0o022, None, "fork_new"), "child reset mask")
    add("child_create666", S(0o555, 0o022, None, "fork_same"), "child denied parent")
    add("child_create666", S(0o555, 0o022, 0o644, "fork_new"), "child existing dest, denied parent")
    # Descriptor slots: validity, access, binding (R2-B2).
    add("write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "write through fd1 rw bound")
    add("write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "ro", True)),
        "write through fd1 ro bound")
    add("write_fd1", S(0o755, 0o022, 0o644), "write without a descriptor")
    add("write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_CLOSED, SLOT_ABSENT)),
        "write through closed fd1")
    add("write_fd2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "write through fd2 of a duplicated descriptor")
    add("write_fd2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_CLOSED, "rw", True)),
        "write through closed fd2")
    add("close_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_CLOSED, SLOT_ABSENT)),
        "close a closed fd1")
    add("close_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "close a valid fd1")
    add("close_fd2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "close an absent fd2")
    # The reviewer's lifetime case, natively (R2-B2).
    add("close_fd1_write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "close fd1, then write fd1: EBADF although fd2 is open")
    add("close_fd1_write_fd2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "close fd1, then write fd2: the description survives")
    add("close_fd2_write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "close fd2, then write fd1: the description survives")
    add("close_fd1_close_fd2_write_fd2",
        S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "close both slots, then write fd2: EBADF")
    add("close_fd1_create666", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "close one slot, then create over an existing dest")
    add("close_fd1_fchmod600_stat2",
        S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "ro", True)),
        "close fd1, fchmod through the surviving fd2")
    add("fchmod_fd600_1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "fchmod via fd1 rw")
    add("fchmod_fd600_1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "ro", True)),
        "fchmod via fd1 ro")
    add("fchmod_fd600_1", S(0o755, 0o022, 0o644), "fchmod without a descriptor")
    add("fchmod_fd600_2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "ro", True)),
        "fchmod via fd2 of a duplicated descriptor")
    add("unlink_write_fd1", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "write through fd1 after unlink")
    add("unlink_write_fd2", S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "write through fd2 after unlink")
    add("unlink_fchmod600_stat_1", S(0o755, 0o022, 0o664, fd=fd_of(SLOT_OPEN, SLOT_ABSENT, "rw", True)),
        "fchmod through an orphaned fd1, then stat")
    add("write_fd2_fchmod600_stat2",
        S(0o755, 0o022, 0o644, fd=fd_of(SLOT_OPEN, SLOT_OPEN, "rw", True)),
        "write, fchmod and stat through fd2")
    # R2-B3: both sides of the separating witness, with identity checks.
    add(WITNESS_SEPARATOR, WITNESS_A, "witness: orphaned open file description", witness="orphan")
    add(WITNESS_SEPARATOR, WITNESS_B, "witness: bound open file description", witness="bound")
    return runs


_native_runs_raw = _native_runs()
NATIVE_RUNS = [{k: v for k, v in run.items() if k != "state_tuple"} for run in _native_runs_raw]
NATIVE_RUN_STATES = [run["state_tuple"] for run in _native_runs_raw]
WITNESS_LABELS = ("orphan", "bound")


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def combinations2(n):
    return n * (n - 1) // 2


def build_matrix(states):
    matrix = {}
    for i, s in enumerate(states):
        for j, (_, seq) in enumerate(SEQUENCES):
            matrix[(i, j)] = observe(s, seq)
    return matrix


def ext_signatures(matrix, n_states, n_seq):
    return [
        tuple(INAPPLICABLE if matrix[(i, j)] is None else matrix[(i, j)] for j in range(n_seq))
        for i in range(n_states)
    ]


def analyse_contract(name, keyfn, states, ext_sig):
    """Merges, oracle-safe merges and unsound merges under the extended rule.

    A merged pair is sound only when the two states have the same extended
    observation on *every* declared sequence. Inapplicability is an observed
    value, so a pair that differs only in applicability is unsound here (R2-B5).
    Such pairs are also counted separately as `applicability_only_pairs`, which
    is the quantity revision 2 excluded from its unsoundness count.
    """
    n_seq = len(ext_sig[0])
    by_key = defaultdict(list)
    for i, s in enumerate(states):
        by_key[keyfn(s)].append(i)

    merged = 0
    safe = 0
    jointly_equal = 0
    unsound_examples = []
    for key, members in sorted(by_key.items(), key=lambda kv: repr(kv[0])):
        n = len(members)
        if n < 2:
            continue
        merged += combinations2(n)
        groups = defaultdict(list)
        for i in members:
            groups[ext_sig[i]].append(i)
        class_safe = sum(combinations2(len(g)) for g in groups.values())
        safe += class_safe
        if combinations2(n) - class_safe > 0 and len(unsound_examples) < 6:
            ordered = sorted(groups.items(), key=lambda kv: -len(kv[1]))
            if len(ordered) >= 2:
                a = ordered[0][1][0]
                b = ordered[1][1][0]
                differing = []
                for j in range(n_seq):
                    if ext_sig[a][j] != ext_sig[b][j]:
                        seen = (
                            "inapplicable"
                            if ext_sig[a][j] == INAPPLICABLE or ext_sig[b][j] == INAPPLICABLE
                            else "observation"
                        )
                        differing.append({"sequence": SEQ_NAMES[j], "difference": seen})
                unsound_examples.append(
                    {
                        "a": describe(states[a]),
                        "b": describe(states[b]),
                        "differing_sequences": differing,
                    }
                )
        # Applicability-only pairs: equal on every sequence that applies to both.
        by_mask = defaultdict(list)
        for i in members:
            mask = tuple(j for j in range(n_seq) if ext_sig[i][j] != INAPPLICABLE)
            by_mask[mask].append(i)
        mask_items = sorted(by_mask.items(), key=lambda kv: len(kv[0]))
        for pos, (m1, g1) in enumerate(mask_items):
            for m2, g2 in mask_items[pos:]:
                common = m1 if len(m1) <= len(m2) else m2
                order = sorted(common)
                b1 = defaultdict(list)
                for i in g1:
                    b1[tuple(ext_sig[i][j] for j in order)].append(i)
                if m1 is m2:
                    b2 = b1
                else:
                    b2 = defaultdict(list)
                    for i in g2:
                        b2[tuple(ext_sig[i][j] for j in order)].append(i)
                for sig, members1 in b1.items():
                    members2 = b2.get(sig, [])
                    if m1 is m2:
                        jointly_equal += combinations2(len(members1))
                    else:
                        jointly_equal += len(members1) * len(members2)

    # Pairs that are equal on every sequence that applies to both. Pairs inside
    # one mask are already counted in `safe`; only pairs whose masks differ add
    # to this quantity, which is the one revision 2 excluded from unsoundness.
    applicability_only = jointly_equal - safe
    unsound = merged - safe
    per_sequence = []
    for j, seq_name in enumerate(SEQ_NAMES):
        pairs = 0
        equal = 0
        for members in by_key.values():
            if len(members) < 2:
                continue
            counts = Counter(ext_sig[i][j] for i in members)
            pairs += combinations2(len(members))
            equal += sum(combinations2(c) for c in counts.values())
        per_sequence.append(
            {
                "sequence": seq_name,
                "merged_pairs": pairs,
                "equal_pairs": equal,
                "differing_pairs": pairs - equal,
            }
        )

    return {
        "contract": name,
        "classes": len(by_key),
        "merged_pairs": merged,
        "sound_merges": safe,
        "unsound_pairs": unsound,
        "applicability_only_pairs": applicability_only,
        "sound": unsound == 0,
        "per_sequence": per_sequence,
        "unsound_examples": unsound_examples,
    }


def describe(s):
    pm, um, path, tree, fd = s
    s1, s2, ofd = fd
    return {
        "parent": oct(pm),
        "umask": oct(um),
        "dest": None if path is None else oct(path),
        "tree": tree,
        "fd": {
            "slots": [s1, s2],
            "ofd": None if ofd is None else {"access": ofd[0], "bound": ofd[1]},
        },
    }


def state_of_described(d):
    fd_doc = d["fd"]
    ofd_doc = fd_doc["ofd"]
    ofd = None if ofd_doc is None else (ofd_doc["access"], bool(ofd_doc["bound"]))
    return (
        int(d["parent"], 8),
        int(d["umask"], 8),
        None if d["dest"] is None else int(d["dest"], 8),
        d["tree"],
        (fd_doc["slots"][0], fd_doc["slots"][1], ofd),
    )


def closure_check(states, index):
    """Every successor of every state under every primitive is in the domain."""
    violations = []
    inapplicable = 0
    checked = 0
    for s in states:
        for op in PRIMITIVE_OPS:
            checked += 1
            result = step(s, op)
            if result is None:
                inapplicable += 1
                continue
            succ = result[0]
            if succ not in index:
                violations.append(
                    {
                        "state": describe(s),
                        "operation": op[0],
                        "successor": describe(succ),
                        "reason": "successor outside the enumerated domain",
                    }
                )
    return {
        "transitions_checked": checked,
        "inapplicable_transitions": inapplicable,
        "out_of_domain_successors": len(violations),
        "closed": len(violations) == 0,
        "violations": violations[:8],
    }


def stability_analysis(states, class_of, index):
    """Refine to the coarsest partition closed under every primitive."""
    successor = {}
    for i, s in enumerate(states):
        for k, op in enumerate(PRIMITIVE_OPS):
            result = step(s, op)
            successor[(i, k)] = None if result is None else index[result[0]]

    initial_classes = len(set(class_of.values()))
    initial_unstable = []
    by_initial = defaultdict(list)
    for i, c in class_of.items():
        by_initial[c].append(i)
    for members in by_initial.values():
        for a, b in itertools.combinations(members, 2):
            for k, op in enumerate(PRIMITIVE_OPS):
                ja, jb = successor[(a, k)], successor[(b, k)]
                if (ja is None) != (jb is None):
                    initial_unstable.append(
                        {
                            "a": describe(states[a]),
                            "b": describe(states[b]),
                            "operation": op[0],
                            "reason": "one member has no successor: process tree differs",
                        }
                    )
                    break
                if ja is None:
                    continue
                if class_of[ja] != class_of[jb]:
                    separating = None
                    for seq_name in SEQ_NAMES:
                        oa = ext_observe(states[ja], SEQ_OPS[seq_name])
                        ob = ext_observe(states[jb], SEQ_OPS[seq_name])
                        if oa != ob:
                            separating = {
                                "sequence": seq_name,
                                "a_observation": repr(oa),
                                "b_observation": repr(ob),
                            }
                            break
                    initial_unstable.append(
                        {
                            "a": describe(states[a]),
                            "b": describe(states[b]),
                            "operation": op[0],
                            "successor_classes": [class_of[ja], class_of[jb]],
                            "separating_sequence": separating,
                        }
                    )
                    break
            if len(initial_unstable) >= 6:
                break
        if len(initial_unstable) >= 6:
            break

    partition = dict(class_of)
    rounds = 0
    while True:
        rounds += 1
        buckets = defaultdict(list)
        for i in range(len(states)):
            profile = tuple(
                INAPPLICABLE if successor[(i, k)] is None else partition[successor[(i, k)]]
                for k in range(len(PRIMITIVE_OPS))
            )
            buckets[(partition[i], profile)].append(i)
        new_partition = {}
        for cid, members in enumerate(buckets.values()):
            for i in members:
                new_partition[i] = cid
        if len(buckets) == len(set(partition.values())):
            partition = new_partition
            break
        partition = new_partition

    # Verify congruence directly, independently of the refinement.
    violations = []
    by_class = defaultdict(list)
    for i, c in partition.items():
        by_class[c].append(i)
    for members in by_class.values():
        for a, b in itertools.combinations(members, 2):
            for k, op in enumerate(PRIMITIVE_OPS):
                ja, jb = successor[(a, k)], successor[(b, k)]
                if (ja is None) != (jb is None):
                    violations.append(
                        {
                            "a": describe(states[a]),
                            "b": describe(states[b]),
                            "operation": op[0],
                            "reason": "applicability differs inside one class",
                        }
                    )
                    continue
                if ja is None:
                    continue
                if partition[ja] != partition[jb]:
                    violations.append(
                        {
                            "a": describe(states[a]),
                            "b": describe(states[b]),
                            "operation": op[0],
                            "successor_classes": [partition[ja], partition[jb]],
                        }
                    )
    return {
        "bounded_classes": initial_classes,
        "stable_classes": len(set(partition.values())),
        "refinement_rounds": rounds,
        "stable_equals_bounded": len(set(partition.values())) == initial_classes,
        "initial_unstable_pair_count": len(initial_unstable),
        "initial_unstable_pairs": initial_unstable,
        "congruence_verified": len(violations) == 0,
        "congruence_violations": len(violations),
        "congruence_examples": violations[:6],
        "partition": partition,
    }


def _pair_counts(states, ext_sig, eligible, group_of, sub_of):
    """Per sequence: (pairs in one group with different sub-values, how many of
    those pairs agree on the extended observation)."""
    n_seq = len(ext_sig[0])
    per_sequence = []
    for j in range(n_seq):
        group_n = Counter()
        group_sub_n = defaultdict(Counter)
        group_obs_n = Counter()
        group_sub_obs_n = defaultdict(Counter)
        for i, s in enumerate(states):
            if not eligible(s):
                continue
            g = group_of(s)
            sub = sub_of(s)
            obs = ext_sig[i][j]
            group_n[g] += 1
            group_sub_n[g][sub] += 1
            group_obs_n[(g, obs)] += 1
            group_sub_obs_n[(g, obs)][sub] += 1
        total = 0
        for g, n in group_n.items():
            total += combinations2(n) - sum(combinations2(c) for c in group_sub_n[g].values())
        equal = 0
        for key, n in group_obs_n.items():
            equal += combinations2(n) - sum(
                combinations2(c) for c in group_sub_obs_n[key].values()
            )
        per_sequence.append((total, equal))
    return per_sequence


def _status(differ, equal):
    if differ and equal:
        return "state-dependent"
    if differ:
        return "necessary"
    if equal:
        return "redundant"
    return "not-exercised"


def dimension_table(states, ext_sig):
    specs = {
        "parent_mode": (
            lambda s: True,
            lambda s: (s[1], s[3], s[2], s[4]),
            lambda s: s[0],
        ),
        "umask": (
            lambda s: True,
            lambda s: (s[0], s[3], s[2], s[4]),
            lambda s: s[1],
        ),
        "dest_presence": (
            lambda s: True,
            lambda s: (s[0], s[1], s[3], s[4]),
            lambda s: s[2] is not None,
        ),
        "dest_mode": (
            lambda s: s[2] is not None,
            lambda s: (s[0], s[1], s[3], s[4]),
            lambda s: s[2],
        ),
        "tree": (
            lambda s: True,
            lambda s: (s[0], s[1], s[2], s[4]),
            lambda s: s[3],
        ),
        "fd": (
            lambda s: True,
            lambda s: (s[0], s[1], s[2], s[3]),
            lambda s: s[4],
        ),
    }
    table = {}
    for dim in DIMENSIONS:
        eligible, group_of, sub_of = specs[dim]
        counts = _pair_counts(states, ext_sig, eligible, group_of, sub_of)
        pairs_tested = sum(total for total, _equal in counts)
        per_sequence = {}
        for j, (total, equal) in enumerate(counts):
            per_sequence[SEQ_NAMES[j]] = {
                "status": _status(total - equal, equal),
                "differing_pairs": total - equal,
                "equal_pairs": equal,
            }
        table[dim] = {
            "pairs_tested": pairs_tested,
            "necessary_sequences": [n for n, v in per_sequence.items() if v["status"] == "necessary"],
            "state_dependent_sequences": [
                n for n, v in per_sequence.items() if v["status"] == "state-dependent"
            ],
            "redundant_sequences": [
                n for n, v in per_sequence.items() if v["status"] == "redundant"
            ],
            "per_sequence": per_sequence,
        }
    return table


def fd_facet_table(states, ext_sig):
    def s1(s):
        return s[4][0]

    def s2(s):
        return s[4][1]

    def ofd(s):
        return s[4][2]

    def is_open(v):
        return v == SLOT_OPEN

    specs = {
        "slot1_validity": (
            lambda s: ofd(s) is not None and is_open(s2(s)),
            lambda s: (s[0], s[1], s[2], s[3], ofd(s), s2(s)),
            lambda s: is_open(s1(s)),
        ),
        "slot2_validity": (
            lambda s: ofd(s) is not None and is_open(s1(s)),
            lambda s: (s[0], s[1], s[2], s[3], ofd(s), s1(s)),
            lambda s: is_open(s2(s)),
        ),
        "slot1_closed_vs_absent": (
            lambda s: not is_open(s1(s)),
            lambda s: (s[0], s[1], s[2], s[3], ofd(s), s2(s)),
            lambda s: s1(s),
        ),
        "slot2_closed_vs_absent": (
            lambda s: not is_open(s2(s)),
            lambda s: (s[0], s[1], s[2], s[3], ofd(s), s1(s)),
            lambda s: s2(s),
        ),
        "slot_count": (
            lambda s: ofd(s) is not None,
            lambda s: (s[0], s[1], s[2], s[3], ofd(s)),
            lambda s: is_open(s1(s)) and is_open(s2(s)),
        ),
        "access": (
            lambda s: ofd(s) is not None,
            lambda s: (s[0], s[1], s[2], s[3], s1(s), s2(s)),
            lambda s: ofd(s)[0],
        ),
        "binding": (
            lambda s: ofd(s) is not None,
            lambda s: (s[0], s[1], s[2], s[3], s1(s), s2(s)),
            lambda s: ofd(s)[1],
        ),
    }
    out = {}
    for facet in FD_FACETS:
        eligible, group_of, sub_of = specs[facet]
        counts = _pair_counts(states, ext_sig, eligible, group_of, sub_of)
        per_sequence = {
            SEQ_NAMES[j]: {"differing_pairs": total - equal, "equal_pairs": equal}
            for j, (total, equal) in enumerate(counts)
        }
        out[facet] = {
            "pairs_tested": sum(total for total, _equal in counts),
            "necessary_sequences": [
                n for n, v in per_sequence.items() if v["differing_pairs"]
            ],
            "per_sequence": per_sequence,
        }
    return out


def session_check(states, class_of, trajectories):
    """Positive reuse across invocations; observations before transitions (B6)."""
    index = {s: i for i, s in enumerate(states)}
    groups = defaultdict(list)
    for i, c in class_of.items():
        groups[c].append(i)
    results = []
    for name, seq_names in trajectories:
        failures = []
        compared = 0
        for members in groups.values():
            if len(members) < 2:
                continue
            for a, b in itertools.combinations(members, 2):
                compared += 1
                left, right = states[a], states[b]
                dead = False
                for seq_name in seq_names:
                    oa = ext_observe(left, SEQ_OPS[seq_name])
                    ob = ext_observe(right, SEQ_OPS[seq_name])
                    if oa != ob:
                        failures.append(
                            {
                                "pair": [describe(left), describe(right)],
                                "step": seq_name,
                                "reason": "observations differ before the transition",
                            }
                        )
                        dead = True
                        break
                    if oa == INAPPLICABLE:
                        continue
                    left, right = apply_named(left, seq_name), apply_named(right, seq_name)
                    if left is None or right is None:
                        continue
                    if class_of[index[left]] != class_of[index[right]]:
                        failures.append(
                            {
                                "pair": [describe(states[a]), describe(states[b])],
                                "step": seq_name,
                                "reason": "successors leave the class",
                            }
                        )
                        dead = True
                        break
                if dead and len(failures) >= 6:
                    break
            if len(failures) >= 6:
                break
        results.append(
            {
                "trajectory": name,
                "pairs_compared": compared,
                "sound": not failures,
                "failures": failures[:6],
            }
        )
    return results


def simulate_session(state, seq_names):
    st = state
    obs = []
    for name in seq_names:
        o = observe(st, SEQ_OPS[name])
        if o is None:
            return None
        obs.append(o)
        st = apply_named(st, name)
    return {"observations": [repr(o) for o in obs], "final": describe(st)}


def minimise_witness(a, b, sequence, keyfn, index):
    """Greedy deterministic minimisation of a counterexample pair."""
    oa, ob = ext_observe(a, sequence), ext_observe(b, sequence)
    if oa == ob:
        return None
    cur = tuple(a)
    for field in range(5):
        if cur[field] == b[field]:
            continue
        cand = list(cur)
        cand[field] = b[field]
        cand = tuple(cand)
        if cand not in index or cand == b:
            continue
        if keyfn(cand) != keyfn(b):
            continue
        co = ext_observe(cand, sequence)
        if co == ob:
            continue
        cur = cand
    ops = list(sequence)
    improved = True
    while improved and len(ops) > 1:
        improved = False
        for start in range(len(ops)):
            for end in range(start + 1, len(ops) + 1):
                cand_ops = tuple(ops[:start] + ops[end:])
                if not cand_ops or len(cand_ops) >= len(ops):
                    continue
                la, lb = ext_observe(cur, cand_ops), ext_observe(b, cand_ops)
                if la == lb:
                    continue
                ops = list(cand_ops)
                improved = True
                break
            if improved:
                break
    return {
        "a": describe(cur),
        "b": describe(b),
        "sequence": [op[0] for op in ops],
        "observations": [
            repr(ext_observe(cur, tuple(ops))),
            repr(ext_observe(b, tuple(ops))),
        ],
    }


# ---------------------------------------------------------------------------
# Artifact binding (R2-B4)
# ---------------------------------------------------------------------------


def sha256_bytes(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return sha256_bytes(fh.read())


def model_source_digest() -> str:
    return sha256_file(os.path.abspath(__file__))


def analysis_digest(states) -> str:
    payload = json.dumps(
        {
            "model_version": MODEL_VERSION,
            "sequences": [[name, [list(op) for op in ops]] for name, ops in SEQUENCES],
            "probes": [[name, [list(op) for op in ops]] for name, ops in PROBES],
            "primitives": [list(op) for op in PRIMITIVE_OPS],
            "states": [describe(s) for s in states],
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return sha256_bytes(payload.encode("utf-8"))


def prediction_form(o):
    if o is None:
        return None
    return {
        "events": [list(e) for e in o[0]],
        "final_mode": None if o[2] is None else oct(o[2]),
    }


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _gate_result(checks, extra=None):
    failed = [name for name, value in checks.items() if not value["passed"]]
    result = {
        "present": checks.get("present", {"passed": False})["passed"],
        "checks": checks,
        "failed_checks": failed,
        "passed": not failed,
    }
    if extra:
        result.update(extra)
    return result


def verify_native(native, states_index, source_sha, analysis_sha, model_witness_differs):
    checks = {}

    def ck(name, ok, detail=None):
        checks[name] = {"passed": bool(ok), "detail": detail}

    ck("present", native is not None)
    if native is None:
        return _gate_result(checks)

    expected = NATIVE_RUNS
    records = native.get("records") or []
    ck("model_version", native.get("model_version") == MODEL_VERSION,
       f"artifact {native.get('model_version')} vs model {MODEL_VERSION}")
    ck("model_source_sha256", native.get("model_source_sha256") == source_sha)
    ck("analysis_digest", native.get("analysis_digest") == analysis_sha)
    ck("unprivileged", native.get("unprivileged") is True)
    ck("no_binary_under_test",
       native.get("tracjit_built_or_run") is False
       and native.get("corrected_binary_blocked") is True)
    ck("environment",
       isinstance(native.get("kernel"), str) and bool(native.get("kernel"))
       and isinstance(native.get("filesystem_type"), str) and bool(native.get("filesystem_type")))
    ck("run_count", native.get("runs") == len(expected) and len(records) == len(expected),
       f"{native.get('runs')} declared, {len(records)} records, {len(expected)} required")
    ck("comparison_count", native.get("comparisons") == native.get("runs"))
    ck("run_identities", [r.get("run") for r in records] == [r["id"] for r in expected])
    ck("run_coverage",
       len(records) == len(expected)
       and all(
           rec.get("sequence") == exp["sequence"] and rec.get("state") == describe(state)
           for rec, exp, state in zip(records, expected, NATIVE_RUN_STATES)
       ))
    ck("run_domain", all(state in states_index for state in NATIVE_RUN_STATES))

    predictions_fresh = len(records) == len(expected)
    matches_recomputed = len(records) == len(expected)
    if len(records) == len(expected):
        for rec, exp, state in zip(records, expected, NATIVE_RUN_STATES):
            fresh = prediction_form(observe(state, SEQ_OPS[exp["sequence"]]))
            if rec.get("model_prediction") != fresh:
                predictions_fresh = False
            if not (rec.get("match") is True and rec.get("kernel_native") == fresh):
                matches_recomputed = False
    ck("predictions_recomputed", predictions_fresh)
    ck("matches_recomputed",
       matches_recomputed
       and native.get("matches") == len(expected)
       and not native.get("mismatches"))
    # R3-B3: identity is recomputed from the device and inode numbers of the
    # record, never taken from the record's own boolean, and the declared inode
    # binding of the state says what the identity must be.
    identity_ok = True
    identity_details = []
    if len(records) != len(expected):
        identity_ok = False
        identity_details.append("record count differs from the run list")
    for rec, exp, state in zip(records, expected, NATIVE_RUN_STATES):
        ofd = state[4][2]
        path = state[2]
        ident = rec.get("identity")
        if ofd is None:
            if ident is not None:
                identity_ok = False
                identity_details.append({"run": exp["id"], "reason": "identity without a descriptor"})
            continue
        if not isinstance(ident, dict):
            identity_ok = False
            identity_details.append({"run": exp["id"], "reason": "missing identity record"})
            continue
        same = (ident.get("fd_dev"), ident.get("fd_ino")) == (
            ident.get("dest_dev"),
            ident.get("dest_ino"),
        )
        declared_binding = bool(ofd[1] and path is not None)
        numbers_present = ident.get("fd_dev") is not None and ident.get("fd_ino") is not None
        dest_numbers = (ident.get("dest_dev") is not None, ident.get("dest_ino") is not None)
        ok = (
            numbers_present
            and ident.get("same_inode") is same
            and same == declared_binding
            and (all(dest_numbers) if path is not None else not any(dest_numbers))
        )
        if not ok:
            identity_ok = False
            identity_details.append(
                {
                    "run": exp["id"],
                    "reason": "identity inconsistent with the declared binding",
                    "recorded_same_inode": ident.get("same_inode"),
                    "recomputed_same_inode": same,
                    "declared_binding": declared_binding,
                }
            )
    ck("identity_recomputed", identity_ok, identity_details[:6])

    witness = native.get("witness_check") or {}
    by_witness = {rec.get("witness"): rec for rec in records if rec.get("witness")}
    witness_present = set(by_witness) == set(WITNESS_LABELS) and len(records) == len(expected)
    ck("witness_runs_present", witness_present, sorted(by_witness))
    if witness_present:
        def same_inode(rec):
            ident = rec.get("identity") or {}
            return (ident.get("fd_dev"), ident.get("fd_ino")) == (
                ident.get("dest_dev"),
                ident.get("dest_ino"),
            )

        orphan, bound = by_witness["orphan"], by_witness["bound"]
        recomputed_same = {
            "orphan_same_inode": same_inode(orphan),
            "bound_same_inode": same_inode(bound),
        }
        declared_same = {
            "orphan_same_inode": witness.get("orphan_same_inode"),
            "bound_same_inode": witness.get("bound_same_inode"),
        }
        ck(
            "witness_identity_recomputed",
            declared_same["orphan_same_inode"] is False
            and declared_same["bound_same_inode"] is True
            and recomputed_same["orphan_same_inode"] is False
            and recomputed_same["bound_same_inode"] is True,
            {"declared": declared_same, "recomputed": recomputed_same},
        )
        # R4-B2: the witness summary repeats the numeric inode fields and the
        # run numbers of the records. They are compared with the records they
        # summarize, so a duplicated number cannot drift from its source.
        def witness_numbers(rec):
            ident = rec.get("identity") or {}
            return (ident.get("fd_ino"), ident.get("dest_ino"))

        declared_numbers = (
            witness.get("orphan_fd_ino"),
            witness.get("orphan_dest_ino"),
            witness.get("bound_fd_ino"),
            witness.get("bound_dest_ino"),
        )
        recomputed_numbers = witness_numbers(orphan) + witness_numbers(bound)
        ck(
            "witness_inode_numbers_recomputed",
            declared_numbers == recomputed_numbers
            and witness.get("orphan_run") == orphan.get("run")
            and witness.get("bound_run") == bound.get("run")
            and witness.get("sequence") == orphan.get("sequence") == bound.get("sequence"),
            {
                "declared_numbers": declared_numbers,
                "recomputed_numbers": recomputed_numbers,
                "declared_runs": [witness.get("orphan_run"), witness.get("bound_run")],
                "recorded_runs": [orphan.get("run"), bound.get("run")],
            },
        )
        recomputed_modes = {
            "orphan": (orphan.get("kernel_native") or {}).get("final_mode"),
            "bound": (bound.get("kernel_native") or {}).get("final_mode"),
        }
        ck(
            "witness_modes",
            witness.get("orphan_final_mode") == recomputed_modes["orphan"] == "0o644"
            and witness.get("bound_final_mode") == recomputed_modes["bound"] == "0o600",
            recomputed_modes,
        )
        ck(
            "witness_separation",
            witness.get("separated") is True
            and model_witness_differs is True
            and orphan.get("sequence") == bound.get("sequence") == WITNESS_SEPARATOR
            and orphan.get("run") == expected[-2]["id"]
            and bound.get("run") == expected[-1]["id"]
            and recomputed_modes["orphan"] != recomputed_modes["bound"],
        )
    return _gate_result(checks, {"runs": native.get("runs"), "kernel": native.get("kernel"),
                                 "filesystem_type": native.get("filesystem_type")})


def _recompute_compiler(states, index):
    """Derive every compiler measurement from the states, keys and observations.

    R3-B3: the gate must not trust a reported pair count, a reported oracle
    disagreement count or a reported control boolean. This function imports the
    compiler's *key rules* and the oracle's observation function and rebuilds
    the per-sequence table itself, with its own counting loops. A fabricated
    artifact row therefore cannot pass.
    """
    import contract_compiler as cc  # noqa: E402  (lazy: avoids an import cycle)
    import oracle_model as oracle  # noqa: E402

    ext_matrix = {}
    disagreements = 0
    examples = []
    for i, state in enumerate(states):
        for j, (seq_name, seq) in enumerate(SEQUENCES):
            reference = oracle.observe(state, seq)
            ext_matrix[(i, j)] = INAPPLICABLE if reference is None else reference
            if observe(state, seq) != reference:
                disagreements += 1
                if len(examples) < 4:
                    examples.append({"state": describe(state), "sequence": seq_name})

    n_seq = len(SEQUENCES)
    expected = {}
    for name, compiler in (
        ("C_obs_prestate_identity", cc.compile_obs),
        ("C_dep_dependency_rule", cc.compile_dep),
    ):
        keys = []
        sizes = []
        for j, (seq_name, ops) in enumerate(SEQUENCES):
            column = []
            for state in states:
                key, names = compiler(ops, cc.features(state))
                column.append(key)
                sizes.append(len(names))
            merged = 0
            accepted = 0
            classes = len(set(column))
            groups = defaultdict(list)
            for i, key in enumerate(column):
                groups[key].append(i)
            for members in groups.values():
                n = len(members)
                if n < 2:
                    continue
                merged += combinations2(n)
                seen = Counter(ext_matrix[(i, j)] for i in members)
                accepted += sum(combinations2(c) for c in seen.values())
            by_observation = defaultdict(list)
            for i in range(len(states)):
                by_observation[ext_matrix[(i, j)]].append(i)
            false_refusals = 0
            for members in by_observation.values():
                n = len(members)
                if n < 2:
                    continue
                local = Counter(column[i] for i in members)
                false_refusals += combinations2(n) - sum(
                    combinations2(c) for c in local.values()
                )
            column_sizes = sizes[-len(states):]
            expected.setdefault(name, []).append(
                {
                    "sequence": seq_name,
                    "classes": classes,
                    "merged_pairs": merged,
                    "accepted_pairs": accepted,
                    "merged_minus_accepted": merged - accepted,
                    "false_acceptances": merged - accepted,
                    "false_refusals": false_refusals,
                    "key_facts_min": min(column_sizes),
                    "key_facts_max": max(column_sizes),
                    "key_facts_mean": round(sum(column_sizes) / len(column_sizes), 2),
                }
            )

    totals = {}
    for name, rows in expected.items():
        totals[name] = {
            field: sum(row[field] for row in rows)
            for field in ("merged_pairs", "accepted_pairs", "merged_minus_accepted",
                          "false_acceptances", "false_refusals")
        }

    controls = []
    for control in POSITIVE_CONTROLS + COUNTEREXAMPLE_CONTROLS:
        kind = "counterexample" if control in COUNTEREXAMPLE_CONTROLS else "positive"
        a, b = control["a"], control["b"]
        if a not in index or b not in index:
            controls.append({"id": control["id"], "kind": kind,
                             "admitted_by_dependency_compiler": None,
                             "observed_differ": None})
            continue
        j = SEQ_NAMES.index(control["sequence"])
        ops = SEQ_OPS[control["sequence"]]
        key_a, _ = cc.compile_dep(ops, cc.features(a))
        key_b, _ = cc.compile_dep(ops, cc.features(b))
        controls.append(
            {
                "id": control["id"],
                "kind": kind,
                "admitted_by_dependency_compiler": key_a == key_b,
                "observed_differ": ext_matrix[(index[a], j)] != ext_matrix[(index[b], j)],
            }
        )

    return {
        "per_sequence": expected,
        "totals": totals,
        "controls": controls,
        "oracle_disagreements": disagreements,
        "oracle_examples": examples,
        "evaluations": len(ext_matrix),
    }


def verify_compiler(compiler, states, source_sha, analysis_sha):
    checks = {}

    def ck(name, ok, detail=None):
        checks[name] = {"passed": bool(ok), "detail": detail}

    ck("present", compiler is not None)
    if compiler is None:
        return _gate_result(checks)

    n_states = len(states)
    n_seq = len(SEQUENCES)
    evaluations = n_states * n_seq
    ck("model_version", compiler.get("model_version") == MODEL_VERSION)
    ck("model_source_sha256", compiler.get("model_source_sha256") == source_sha)
    ck("analysis_digest", compiler.get("analysis_digest") == analysis_sha)
    ck("coverage_counts",
       compiler.get("states") == n_states
       and compiler.get("sequences") == n_seq
       and compiler.get("evaluations") == evaluations,
       f"{compiler.get('states')}x{compiler.get('sequences')}={compiler.get('evaluations')}"
       f" vs {n_states}x{n_seq}={evaluations}")

    index = {s: i for i, s in enumerate(states)}
    fresh = _recompute_compiler(states, index)
    oracle = compiler.get("oracle_check") or {}
    ck("oracle_check",
       oracle.get("evaluations") == fresh["evaluations"] == evaluations
       and oracle.get("disagreements") == fresh["oracle_disagreements"] == 0,
       {"reported": oracle.get("disagreements"),
        "recomputed": fresh["oracle_disagreements"],
        "examples": fresh["oracle_examples"]})

    compilers = {c.get("compiler"): c for c in compiler.get("compilers") or []}
    rows_match = True
    totals_recomputed = True
    details = {}
    row_fields = (
        "classes",
        "merged_pairs",
        "accepted_pairs",
        "merged_minus_accepted",
        "false_acceptances",
        "false_refusals",
        "key_facts_min",
        "key_facts_max",
        "key_facts_mean",
    )
    for name in ("C_obs_prestate_identity", "C_dep_dependency_rule"):
        entry = compilers.get(name)
        if not entry:
            totals_recomputed = False
            rows_match = False
            details[name] = "missing"
            continue
        reported_rows = entry.get("per_sequence", [])
        wanted_rows = fresh["per_sequence"][name]
        if [r.get("sequence") for r in reported_rows] != SEQ_NAMES:
            rows_match = False
            details[name] = "sequence coverage differs"
            continue
        mismatched = []
        for reported, wanted in zip(reported_rows, wanted_rows):
            for field in row_fields:
                if reported.get(field) != wanted[field]:
                    mismatched.append(
                        {
                            "sequence": wanted["sequence"],
                            "field": field,
                            "reported": reported.get(field),
                            "recomputed": wanted[field],
                        }
                    )
        if mismatched:
            rows_match = False
            details.setdefault("row_mismatches", {})[name] = mismatched[:6]
        declared = entry.get("totals", {})
        wanted_totals = fresh["totals"][name]
        ok = all(declared.get(field) == wanted_totals[field] for field in wanted_totals)
        if not ok:
            totals_recomputed = False
            details.setdefault("totals_mismatches", {})[name] = {
                field: {"reported": declared.get(field), "recomputed": wanted_totals[field]}
                for field in wanted_totals
                if declared.get(field) != wanted_totals[field]
            }
        details.setdefault("recomputed", {})[name] = wanted_totals

    ck("per_sequence_recomputed", rows_match and totals_recomputed, details)
    ck("totals_recomputed", totals_recomputed)
    # R4-B2: `obs_totals` is published separately from the per-compiler totals,
    # so it is validated against the gate's own totals, not trusted.
    obs_declared = compiler.get("obs_totals") or {}
    obs_wanted = fresh["totals"]["C_obs_prestate_identity"]
    ck(
        "obs_totals_recomputed",
        all(obs_declared.get(field) == obs_wanted[field] for field in obs_wanted),
        {
            field: {"reported": obs_declared.get(field), "recomputed": obs_wanted[field]}
            for field in obs_wanted
            if obs_declared.get(field) != obs_wanted[field]
        },
    )
    dep = fresh["totals"]["C_dep_dependency_rule"]
    ck("merged_vs_accepted_distinct",
       dep["accepted_pairs"] <= dep["merged_pairs"] and dep["accepted_pairs"] > 0,
       dep)
    ck("zero_false_acceptances", dep["false_acceptances"] == 0, dep)
    top = compiler.get("totals") or {}
    ck("top_totals_recomputed",
       all(top.get(field) == dep[field] for field in dep), top)

    reported_controls = {c.get("id"): c for c in compiler.get("controls") or []}
    fresh_controls = {c["id"]: c for c in fresh["controls"]}
    control_mismatches = [
        {
            "id": cid,
            "reported_admitted": reported_controls.get(cid, {}).get(
                "admitted_by_dependency_compiler"
            ),
            "recomputed_admitted": fresh_controls[cid]["admitted_by_dependency_compiler"],
            "reported_differ": reported_controls.get(cid, {}).get("observed_differ"),
            "recomputed_differ": fresh_controls[cid]["observed_differ"],
        }
        for cid in fresh_controls
        if reported_controls.get(cid, {}).get("admitted_by_dependency_compiler")
        is not fresh_controls[cid]["admitted_by_dependency_compiler"]
        or reported_controls.get(cid, {}).get("observed_differ")
        is not fresh_controls[cid]["observed_differ"]
    ]
    ck("controls_recomputed", not control_mismatches, control_mismatches)
    positive_ok = all(
        fresh_controls[cid]["admitted_by_dependency_compiler"] is True for cid in GATE_CONTROLS
    )
    negative_ok = all(
        fresh_controls[cid]["admitted_by_dependency_compiler"] is False
        and fresh_controls[cid]["observed_differ"] is True
        for cid in GATE_COUNTEREXAMPLES
    )
    ck("positive_controls_admitted", positive_ok,
       {cid: fresh_controls[cid]["admitted_by_dependency_compiler"] for cid in GATE_CONTROLS})
    ck("counterexample_controls_refused", negative_ok,
       {cid: fresh_controls[cid]["admitted_by_dependency_compiler"]
        for cid in GATE_COUNTEREXAMPLES})
    claims = compiler.get("claims") or {}
    ck("claims_qualified",
       claims.get("minimality_claimed") is False
       and claims.get("pr79_architecture_validated") is False)
    return _gate_result(checks)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    parser.add_argument("--native", default="research/tj-r001/evidence/native_sample.json")
    parser.add_argument(
        "--compiler", default="research/tj-r001/evidence/compiler_evidence.json"
    )
    args = parser.parse_args()

    start_wall = time.monotonic()
    start_cpu = resource.getrusage(resource.RUSAGE_SELF)

    source_sha = model_source_digest()
    states = all_states()
    index = {s: i for i, s in enumerate(states)}
    analysis_sha = analysis_digest(states)
    evaluations = len(states) * len(SEQUENCES)
    if evaluations > EVALUATION_CAP:
        print(f"refusing: {evaluations} evaluations exceed the cap {EVALUATION_CAP}", file=sys.stderr)
        return 2

    matrix = build_matrix(states)
    ext_sig = ext_signatures(matrix, len(states), len(SEQUENCES))
    closure = closure_check(states, index)

    contract_results = {
        name: analyse_contract(name, keyfn, states, ext_sig) for name, keyfn in CONTRACTS.items()
    }

    bounded_groups = defaultdict(list)
    for i in range(len(states)):
        bounded_groups[ext_sig[i]].append(i)
    bounded_class_of = {}
    for cid, members in enumerate(bounded_groups.values()):
        for i in members:
            bounded_class_of[i] = cid
    stability = stability_analysis(states, bounded_class_of, index)
    partition = stability.pop("partition")
    stable_class_of = {i: partition[i] for i in range(len(states))}

    kstar_bounded = analyse_contract(
        "Kstar_bounded", lambda s: bounded_class_of[index[s]], states, ext_sig
    )
    kstar_stable = analyse_contract(
        "Kstar_stable", lambda s: stable_class_of[index[s]], states, ext_sig
    )

    ablation_results = {}
    for name, keyfn in ABLATIONS.items():
        res = analyse_contract(name, keyfn, states, ext_sig)
        witness = None
        if res["unsound_examples"]:
            example = res["unsound_examples"][0]
            a = state_of_described(example["a"])
            b = state_of_described(example["b"])
            first = example["differing_sequences"][0]
            if first["difference"] == "observation":
                j = SEQ_NAMES.index(first["sequence"])
                witness = minimise_witness(a, b, SEQ_OPS[SEQ_NAMES[j]], keyfn, index)
            else:
                witness = {
                    "a": describe(a),
                    "b": describe(b),
                    "sequence": [first["sequence"]],
                    "reason": "the sequence does not apply to one of the states",
                    "observations": [
                        repr(ext_observe(a, SEQ_OPS[first["sequence"]])),
                        repr(ext_observe(b, SEQ_OPS[first["sequence"]])),
                    ],
                }
        ablation_results[name] = {
            "merged_pairs": res["merged_pairs"],
            "sound_merges": res["sound_merges"],
            "unsound_pairs": res["unsound_pairs"],
            "sound": res["sound"],
            "classes": res["classes"],
            "minimised_witness": witness,
        }

    dimensions = dimension_table(states, ext_sig)
    fd_facets = fd_facet_table(states, ext_sig)

    controls = []
    control_status = {}
    for control in POSITIVE_CONTROLS:
        a, b = control["a"], control["b"]
        ia, ib = index[a], index[b]
        j = SEQ_NAMES.index(control["sequence"])
        designated_equal = ext_sig[ia][j] == ext_sig[ib][j]
        equal_on_all = [SEQ_NAMES[k] for k in range(len(SEQUENCES)) if ext_sig[ia][k] == ext_sig[ib][k]]
        entry = {
            "id": control["id"],
            "kind": "positive",
            "label": control["label"],
            "revision": control["revision"],
            "a": describe(a),
            "b": describe(b),
            "sequence": control["sequence"],
            "designated_sequence_equal": designated_equal,
            "equal_on_all_sequences": len(equal_on_all) == len(SEQUENCES),
            "equal_sequence_count": len(equal_on_all),
            "sequence_count": len(SEQUENCES),
            "observations": [repr(ext_sig[ia][j]), repr(ext_sig[ib][j])],
            "status": "pass" if designated_equal else "fail",
        }
        controls.append(entry)
        control_status[entry["id"]] = entry

    counterexamples = []
    for control in COUNTEREXAMPLE_CONTROLS:
        a, b = control["a"], control["b"]
        ia, ib = index[a], index[b]
        j = SEQ_NAMES.index(control["sequence"])
        differs = ext_sig[ia][j] != ext_sig[ib][j]
        entry = {
            "id": control["id"],
            "kind": "counterexample",
            "label": control["label"],
            "a": describe(a),
            "b": describe(b),
            "sequence": control["sequence"],
            "observed_differ": differs,
            "observations": [repr(ext_sig[ia][j]), repr(ext_sig[ib][j])],
            "status": "pass" if differs else "fail",
        }
        counterexamples.append(entry)
        control_status[entry["id"]] = entry

    gate_controls_pass = all(control_status[cid]["status"] == "pass" for cid in GATE_CONTROLS)
    gate_counterexamples_pass = all(
        control_status[cid]["status"] == "pass" for cid in GATE_COUNTEREXAMPLES
    )

    sessions = {
        "K3_pr79_flat_no_fd": session_check(
            states, {i: k_pr79_flat(states[i]) for i in range(len(states))},
            SESSION_TRAJECTORIES,
        ),
        "K4_full_state": session_check(
            states, {i: i for i in range(len(states))}, SESSION_TRAJECTORIES
        ),
        "Kstar_stable": session_check(states, stable_class_of, SESSION_TRAJECTORIES),
    }

    # Intermediate observation: the stat-then-chmod counterexample (B5).
    intermediate = []
    for path in (0o644, 0o664, 0o666):
        st = make_state(0o755, 0o022, path, "parent", FD_NONE)
        observed = observe(st, SEQ_OPS["stat_chmod600"])
        successor = apply_named(st, "stat_chmod600")
        intermediate.append(
            {
                "state": describe(st),
                "stat_saw": None if observed is None else oct(observed[0][0][2]),
                "final_mode": None if successor is None else oct(successor[2]),
                "session": simulate_session(st, ["stat_chmod600"]),
            }
        )
    finals = {entry["final_mode"] for entry in intermediate}
    intermediate_summary = {
        "final_modes": sorted(finals),
        "final_modes_all_equal": len(finals) == 1,
        "stat_saw": [entry["stat_saw"] for entry in intermediate],
        "stat_saw_all_equal": len({entry["stat_saw"] for entry in intermediate}) == 1,
        "conclusion": (
            "restoring the final mode does not remove the need to observe the pre-state mode, "
            "because the intermediate stat already observed it"
            if len(finals) == 1 and len({entry["stat_saw"] for entry in intermediate}) > 1
            else "no intermediate observation difference found"
        ),
    }

    # The separating witness (R2-B3, MODEL.md section 8).
    witness_equal_on = [
        SEQ_NAMES[k] for k in range(len(SEQUENCES))
        if ext_sig[index[WITNESS_A]][k] == ext_sig[index[WITNESS_B]][k]
    ]
    witness_after = [
        apply_named(WITNESS_A, "chmod644"),
        apply_named(WITNESS_B, "chmod644"),
    ]
    witness_sep = ext_observe(witness_after[0], SEQ_OPS[WITNESS_SEPARATOR]) != ext_observe(
        witness_after[1], SEQ_OPS[WITNESS_SEPARATOR]
    )
    # R3-B2: the bounded equivalence is not preserved by composition. Show which
    # declared sequence already separates the successors, and whether the stable
    # refinement therefore splits the witness pair.
    witness_successor_split = [
        SEQ_NAMES[k]
        for k in range(len(SEQUENCES))
        if ext_sig[index[witness_after[0]]][k] != ext_sig[index[witness_after[1]]][k]
    ]
    same_stable = stable_class_of[index[WITNESS_A]] == stable_class_of[index[WITNESS_B]]
    stability_witness = {
        "a": describe(WITNESS_A),
        "b": describe(WITNESS_B),
        "equal_on_all_sequences": len(witness_equal_on) == len(SEQUENCES),
        "equal_sequence_count": len(witness_equal_on),
        "sequence_count": len(SEQUENCES),
        "bounded_classes": [
            bounded_class_of[index[WITNESS_A]],
            bounded_class_of[index[WITNESS_B]],
        ],
        "same_bounded_class": (
            bounded_class_of[index[WITNESS_A]] == bounded_class_of[index[WITNESS_B]]
        ),
        "stable_classes": [
            stable_class_of[index[WITNESS_A]],
            stable_class_of[index[WITNESS_B]],
        ],
        "same_stable_class": (
            stable_class_of[index[WITNESS_A]] == stable_class_of[index[WITNESS_B]]
        ),
        "successor_classes_after_chmod644": [
            stable_class_of[index[witness_after[0]]],
            stable_class_of[index[witness_after[1]]],
        ],
        "declared_sequences_separating_successors": witness_successor_split,
        "shared_prefix": "chmod644",
        "probe": WITNESS_SEPARATOR,
        "probe_in_declared_alphabet": WITNESS_SEPARATOR in SEQ_NAMES,
        "separated": witness_sep,
        "interpretation": (
            "the pair is equal on all declared sequences but not on their compositional "
            "closure: the refinement splits it, because chmod644 maps it to two states that "
            "the declared sequence fchmod_fd600_1 separates. Bounded equality on the declared "
            "set is therefore not preserved by composition, and only the stable closure is "
            "reusable across invocations"
            if witness_successor_split and not same_stable
            else "the pair is equal on all declared sequences and survives the stable closure"
        ),
        "a_after": {
            "final_mode": prediction_form(ext_observe(witness_after[0], SEQ_OPS[WITNESS_SEPARATOR]))
            if witness_sep else None
        },
        "b_after": {
            "final_mode": prediction_form(ext_observe(witness_after[1], SEQ_OPS[WITNESS_SEPARATOR]))
            if witness_sep else None
        },
    }
    model_witness_differs = bool(
        witness_sep
        and prediction_form(ext_observe(witness_after[0], SEQ_OPS[WITNESS_SEPARATOR]))["final_mode"]
        != prediction_form(ext_observe(witness_after[1], SEQ_OPS[WITNESS_SEPARATOR]))["final_mode"]
    )

    native = load_json(args.native)
    compiler = load_json(args.compiler)
    native_gate = verify_native(native, index, source_sha, analysis_sha, model_witness_differs)
    native_gate["artifact"] = os.path.relpath(args.native) if args.native else None
    compiler_gate = verify_compiler(compiler, states, source_sha, analysis_sha)
    compiler_gate["artifact"] = os.path.relpath(args.compiler)

    hypotheses = {
        "H1_identity_only_unsound": contract_results["K0_identity_only"]["unsound_pairs"] > 0,
        "H2_umask_only_unsound": contract_results["K1_umask_only"]["unsound_pairs"] > 0,
        "H3_dest_class_only_unsound": contract_results["K2_dest_class"]["unsound_pairs"] > 0,
        "H4_full_state_sound": contract_results["K4_full_state"]["unsound_pairs"] == 0,
        "H5_full_state_not_minimal": contract_results["K4_full_state"]["merged_pairs"] == 0
        and kstar_stable["merged_pairs"] > 0,
        "H6_necessity_is_state_dependent": any(
            dimensions[d]["state_dependent_sequences"] for d in DIMENSIONS
        ),
        "H7_bounded_equivalence_stable": stability["stable_equals_bounded"],
        "H8_model_matches_kernel": native_gate["passed"],
        "H9_slot_lifetime_observable": model_witness_differs
        and gate_counterexamples_pass,
    }

    conditions = {
        "domain_closed_under_transitions": closure["closed"],
        "kstar_stable_sound": kstar_stable["unsound_pairs"] == 0,
        "congruence_verified": stability["congruence_verified"],
        "positive_controls": {"required": GATE_CONTROLS, "passed": gate_controls_pass},
        "counterexample_controls": {
            "required": GATE_COUNTEREXAMPLES,
            "passed": gate_counterexamples_pass,
        },
        "native_sample": native_gate["passed"],
        "reference_compiler": compiler_gate["passed"],
    }
    decision = "FEASIBLE" if all(
        [
            closure["closed"],
            kstar_stable["unsound_pairs"] == 0,
            stability["congruence_verified"],
            gate_controls_pass,
            gate_counterexamples_pass,
            native_gate["passed"],
            compiler_gate["passed"],
        ]
    ) else "NOT FEASIBLE"

    elapsed = time.monotonic() - start_wall
    cpu = resource.getrusage(resource.RUSAGE_SELF)
    budget = {
        "model_evaluations": evaluations,
        "evaluation_cap": EVALUATION_CAP,
        "states": len(states),
        "sequences": len(SEQUENCES),
        "wall_seconds": round(elapsed, 3),
        "cpu_seconds": round(
            (cpu.ru_utime - start_cpu.ru_utime) + (cpu.ru_stime - start_cpu.ru_stime), 3
        ),
        "cpu_cap_seconds": CPU_CAP_SECONDS,
        "within_budget": evaluations <= EVALUATION_CAP and elapsed <= CPU_CAP_SECONDS,
    }

    evidence = {
        "study": "TJ-R001",
        "model_version": MODEL_VERSION,
        "revision_note": (
            "revision 4 is the final targeted repair authorised after the third review of "
            "PR #80 (R3-B1 to R3-B3); no further measurement was added beyond the frozen "
            "confirmation experiment and the R3-B1 native regression"
        ),
        "revision_findings": REVISION_FINDINGS,
        "native_regressions": [
            {
                "finding": "R3-B1",
                "sequence": "unlink",
                "state": describe(S(0o555, 0o022, None, "parent", FD_NONE)),
                "expected_events": [[-1, "ENOENT", None]],
                "note": (
                    "absent destination under a write-denied parent: the kernel returns "
                    "ENOENT, because it discovers the entry does not exist before it needs "
                    "write permission to remove it"
                ),
            }
        ],
        "generated_by": "research/tj-r001/model/perm_model.py",
        "model_source_sha256": source_sha,
        "analysis_digest": analysis_sha,
        "state_space": {
            "parent_modes": [oct(m) for m in PARENT_MODES],
            "umasks": [oct(u) for u in UMASKS],
            "dest_modes": [oct(m) for m in MODES],
            "trees": TREES,
            "fd_values_path_present": len(all_fd_values(True)),
            "fd_values_path_absent": len(all_fd_values(False)),
            "states": len(states),
            "state_tuple": "(parent_mode, umask, dest_mode_or_None, tree, (slot1, slot2, ofd))",
            "descriptor_slots": 2,
            "descriptions_per_state": 1,
        },
        "sequences": SEQ_NAMES,
        "sequence_count": len(SEQUENCES),
        "observation_rule": (
            "the extended observation is the event tuple of each operation, the final "
            "presence and the final mode, with inapplicability recorded as INAPPLICABLE"
        ),
        "budget": budget,
        "closure": closure,
        "contracts": contract_results,
        "kstar": {
            "bounded": {
                "classes": kstar_bounded["classes"],
                "merged_pairs": kstar_bounded["merged_pairs"],
                "unsound_pairs": kstar_bounded["unsound_pairs"],
                "sound": kstar_bounded["sound"],
            },
            "stability": stability,
            "stable": {
                "classes": kstar_stable["classes"],
                "merged_pairs": kstar_stable["merged_pairs"],
                "sound_merges": kstar_stable["sound_merges"],
                "unsound_pairs": kstar_stable["unsound_pairs"],
                "sound": kstar_stable["sound"],
            },
        },
        "stability_witness": stability_witness,
        "ablations": ablation_results,
        "dimensions": dimensions,
        "fd_facets": fd_facets,
        "positive_controls": controls,
        "counterexample_controls": counterexamples,
        "gate_controls": GATE_CONTROLS,
        "gate_counterexamples": GATE_COUNTEREXAMPLES,
        "sessions": sessions,
        "intermediate_observation_demo": intermediate,
        "intermediate_observation_summary": intermediate_summary,
        "hypotheses": hypotheses,
        "gates": {
            "native": native_gate,
            "compiler": compiler_gate,
            "conditions": conditions,
            "binding": {
                "model_version": MODEL_VERSION,
                "model_source_sha256": source_sha,
                "analysis_digest": analysis_sha,
            },
        },
        "decision": decision,
        "computational_model_of_use": (
            "The partition affects reuse eligibility only. It never promotes a record, never "
            "bypasses a guard, and is not an input to any classification. No production "
            "correctness is claimed; the corrected binary was not built or run."
        ),
    }

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "model_evidence.json"), "w", encoding="utf-8") as fh:
        json.dump(evidence, fh, indent=2)
        fh.write("\n")

    with open(os.path.join(args.out, "witnesses.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "study": "TJ-R001",
                "model_version": MODEL_VERSION,
                "contract_witnesses": {
                    name: res["unsound_examples"] for name, res in contract_results.items()
                },
                "ablation_witnesses": {
                    name: res["minimised_witness"] for name, res in ablation_results.items()
                },
                "positive_control_failures": [c for c in controls + counterexamples
                                              if c["status"] == "fail"],
                "stability_witness": stability_witness,
            },
            fh,
            indent=2,
        )
        fh.write("\n")

    print(
        json.dumps(
            {
                "model_version": MODEL_VERSION,
                "states": len(states),
                "sequences": len(SEQUENCES),
                "evaluations": evaluations,
                "cpu_seconds": budget["cpu_seconds"],
                "closure": closure["closed"],
                "kstar_bounded_classes": kstar_bounded["classes"],
                "kstar_stable_classes": kstar_stable["classes"],
                "kstar_stable_unsound": kstar_stable["unsound_pairs"],
                "congruence": stability["congruence_verified"],
                "gate_controls": {cid: control_status[cid]["status"] for cid in GATE_CONTROLS},
                "gate_counterexamples": {
                    cid: control_status[cid]["status"] for cid in GATE_COUNTEREXAMPLES
                },
                "pc4_original": control_status["PC4"]["status"],
                "witness_separated": witness_sep,
                "native_gate": native_gate["passed"],
                "native_failed_checks": native_gate["failed_checks"],
                "compiler_gate": compiler_gate["passed"],
                "compiler_failed_checks": compiler_gate["failed_checks"],
                "decision": decision,
            },
            indent=2,
        )
    )
    return 0 if decision == "FEASIBLE" else 1


if __name__ == "__main__":
    sys.exit(main())
