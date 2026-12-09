#!/usr/bin/env python3
"""TJ-R001 permission-state model, revision 2 (post-review repair).

Revision 1 was reviewed and rejected. This revision repairs the *semantics*; it
does not enlarge the sample to hide a defect.

  B1  An existing destination is opened without write permission on its parent;
      exclusive create reports EEXIST before the parent check; the same split is
      applied to child creation.
  B2  The destination-mode domain includes every mode the modelled transitions
      produce, and closure is verified for every state and operation.
  B3  Descriptors carry validity, access mode, inode binding (path inode or
      orphaned inode) and reference count. Close of an invalid descriptor is
      EBADF, and fchmod through an orphaned descriptor does not touch the path.
  B5  The pass-through claim is replaced by a dependency-and-observability rule;
      intermediate `stat` observations are modelled explicitly.
  B6  Session validation compares observations first, applies the transition
      second, and then verifies successor equivalence.
  B7  The decision is computed from the model evidence and the native artifact;
      a failed condition exits non-zero.
  B8  Every count in the documents is generated from this program.

Usage:  python3 research/tj-r001/model/perm_model.py --out research/tj-r001/evidence
        [--native research/tj-r001/evidence/native_sample.json]
        [--compiler research/tj-r001/evidence/compiler_evidence.json]
"""

from __future__ import annotations

import argparse
import itertools
import json
import os
import resource
import sys
import time
from collections import defaultdict

MODEL_VERSION = "2.0.0-post-review"

# ---------------------------------------------------------------------------
# Protocol parameters (PROTOCOL.md section 3, amendment A-1)
# ---------------------------------------------------------------------------

PARENT_MODES = [0o755, 0o775, 0o555]
UMASKS = [0o000, 0o022, 0o077]
# Initial destination modes: the four reviewer-framed modes plus 0444, which is
# the only way to exercise a write-denied existing destination. 0666 is added
# because the creation literal 0666 minus umask 0000 emits it (B2 closure).
MODES = [0o600, 0o644, 0o664, 0o666, 0o755, 0o444]
TREES = ["parent", "fork_same", "fork_new"]

# Descriptor value: ("absent",), ("closed",), or
# ("open", access, bound, refs), access in {ro, rw}, bound True when the
# descriptor still refers to the inode the path names, refs in {1, 2}.
FD_ABSENT = ("absent",)
FD_CLOSED = ("closed",)


def fd_open(access: str, bound: bool, refs: int = 1):
    return ("open", access, bound, refs)


def all_fd_values(path_present: bool):
    values = [FD_ABSENT, FD_CLOSED]
    for access in ("ro", "rw"):
        for refs in (1, 2):
            values.append(fd_open(access, False, refs))
            if path_present:
                values.append(fd_open(access, True, refs))
    return values


EVALUATION_CAP = 60_000
CPU_CAP_SECONDS = 2 * 3600
NATIVE_RUN_CAP = 96

DIMENSIONS = ["parent_mode", "umask", "dest_presence", "dest_mode", "tree", "fd"]
FD_FACETS = ["validity", "access", "binding", "refs"]

MODE_OCT = {m: oct(m) for m in MODES}


def make_state(pm, um, path, tree, fd):
    return (pm, um, path, tree, fd)


def valid_state(s) -> bool:
    pm, um, path, tree, fd = s
    if pm not in PARENT_MODES or um not in UMASKS or tree not in TREES:
        return False
    if path is not None and path not in MODES:
        return False
    if fd not in all_fd_values(path is not None):
        return False
    return True


def all_states():
    out = []
    for pm, um, tree in itertools.product(PARENT_MODES, UMASKS, TREES):
        for path in [None] + MODES:
            for fd in all_fd_values(path is not None):
                s = make_state(pm, um, path, tree, fd)
                out.append(s)
    return out


# ---------------------------------------------------------------------------
# Kernel rules (MODEL.md section 2.3), each verified by model/semantics_probe.py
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


# Primitive operations. A sequence is a tuple of operation tuples.
SEQUENCES = [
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
    ("write_fd", (("write_fd",),)),
    ("fchmod_fd600", (("fchmod_fd", 0o600),)),
    ("close_fd", (("close_fd",),)),
    ("child_create666", (("child_create", 0o666),)),
    ("create666_chmod600", (("create", 0o666), ("chmod", 0o600))),
    ("stat_chmod600", (("stat",), ("chmod", 0o600))),
    ("create666_stat", (("create", 0o666), ("stat",))),
    ("chmod600_create_trunc666", (("chmod", 0o600), ("create_trunc", 0o666))),
    ("unlink_write_fd", (("unlink",), ("write_fd",))),
    ("unlink_fchmod600_stat", (("unlink",), ("fchmod_fd", 0o600), ("stat",))),
    ("rename_over666_stat", (("rename_over", 0o666), ("stat",))),
    ("close_fd_write_fd", (("close_fd",), ("write_fd",))),
    ("close_fd_create666", (("close_fd",), ("create", 0o666))),
    ("close_fd_close_fd_write_fd", (("close_fd",), ("close_fd",), ("write_fd",))),
    ("write_fd_fchmod600_stat", (("write_fd",), ("fchmod_fd", 0o600), ("stat",))),
    ("create666_open_w", (("create", 0o666), ("open_w",))),
]

SEQ_NAMES = [name for name, _ in SEQUENCES]
SEQ_OPS = dict(SEQUENCES)

PRIMITIVE_OPS = [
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
    ("write_fd",),
    ("fchmod_fd", 0o600),
    ("close_fd",),
    ("child_create", 0o666),
]

SESSION_TRAJECTORIES = [
    ("create_then_excl_then_stat", ["create666", "create_excl666", "stat"]),
    ("trunc_then_chmod_then_stat", ["create_trunc666", "chmod600", "stat"]),
    ("unlink_then_create_then_stat", ["unlink", "create666", "stat"]),
    ("close_then_write_then_close", ["close_fd", "write_fd", "close_fd"]),
    ("chmod_then_trunc_then_excl", ["chmod600", "create_trunc666", "create_excl666"]),
    ("rename_then_stat_then_chmod", ["rename_over666", "stat", "chmod644"]),
]

INAPPLICABLE = ("inapplicable",)


# ---------------------------------------------------------------------------
# Transition and observation
# ---------------------------------------------------------------------------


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
        # directory's. This is the B1 correction.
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
        if not can_dir(pm):
            return state, ev(-1, "EACCES")
        if path is None:
            return state, ev(-1, "ENOENT")
        new_fd = _unbind(fd)
        return make_state(pm, um, None, tree, new_fd), ev(0, None)

    if kind == "rename_over":
        if not can_dir(pm):
            return state, ev(-1, "EACCES")
        new_mode = creation_mode(op[1], um)
        return make_state(pm, um, new_mode, tree, _unbind(fd)), ev(0, None, new_mode)

    if kind == "write_fd":
        if fd[0] != "open" or fd[1] != "rw":
            return state, ev(-1, "EBADF")
        return state, ev(0, None, path)

    if kind == "fchmod_fd":
        if fd[0] != "open":
            return state, ev(-1, "EBADF")
        if fd[2] and path is not None:
            return make_state(pm, um, op[1], tree, fd), ev(0, None, op[1])
        # Orphaned inode: the change is real but the path does not name it.
        return state, ev(0, None, path)

    if kind == "close_fd":
        if fd[0] != "open":
            return state, ev(-1, "EBADF")
        refs = fd[3] - 1
        new_fd = FD_CLOSED if refs == 0 else fd_open(fd[1], fd[2], refs)
        return make_state(pm, um, path, tree, new_fd), ev(0, None)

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


def _unbind(fd):
    if fd[0] == "open" and fd[2]:
        return fd_open(fd[1], False, fd[3])
    return fd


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


def apply_named(state, name):
    st = state
    for op in SEQ_OPS[name]:
        result = step(st, op)
        if result is None:
            return None
        st, _ = result
    return st


def signature(state, matrix, index):
    i = index[state]
    return tuple(matrix[(i, j)] for j in range(len(SEQUENCES)))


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

# Revision-1 controls, re-evaluated under the corrected semantics. PC4 is the
# original control and is expected to FAIL: closing an invalid descriptor is
# EBADF, which revision 1 modelled as success (B3). The failure is kept.
POSITIVE_CONTROLS = [
    {
        "id": "PC1",
        "label": "parent 0755 and 0775 agree for the owner",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_ABSENT),
        "b": make_state(0o775, 0o022, 0o644, "parent", FD_ABSENT),
        "sequence": "create666_stat",
        "revision": 1,
    },
    {
        "id": "PC2",
        "label": "a chmod overwrites the destination pre-state mode",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_ABSENT),
        "b": make_state(0o755, 0o022, 0o664, "parent", FD_ABSENT),
        "sequence": "create666_chmod600",
        "revision": 1,
    },
    {
        "id": "PC3",
        "label": "the 0600 literal has no bit the umask can clear",
        "a": make_state(0o755, 0o022, None, "parent", FD_ABSENT),
        "b": make_state(0o755, 0o077, None, "parent", FD_ABSENT),
        "sequence": "create600",
        "revision": 1,
    },
    {
        "id": "PC4",
        "label": "revision 1: close a descriptor that may be invalid",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_open("rw", True, 1)),
        "b": make_state(0o755, 0o022, 0o644, "parent", FD_ABSENT),
        "sequence": "close_fd_create666",
        "revision": 1,
    },
    {
        "id": "PC4b",
        "label": "corrected: a closed descriptor and a never-opened one are indistinguishable",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_CLOSED),
        "b": make_state(0o755, 0o022, 0o644, "parent", FD_ABSENT),
        "sequence": "write_fd",
        "revision": 2,
    },
    {
        "id": "PC4c",
        "label": "corrected: the descriptor access mode is invisible to path operations",
        "a": make_state(0o755, 0o022, 0o644, "parent", fd_open("rw", True, 2)),
        "b": make_state(0o755, 0o022, 0o644, "parent", fd_open("ro", True, 2)),
        "sequence": "close_fd_create666",
        "revision": 2,
    },
    {
        "id": "PC5",
        "label": "rename replaces the destination inode and its mode",
        "a": make_state(0o755, 0o022, 0o644, "parent", FD_ABSENT),
        "b": make_state(0o755, 0o022, 0o600, "parent", FD_ABSENT),
        "sequence": "rename_over666",
        "revision": 1,
    },
]

# The control set the decision gate requires: the revision-1 controls minus the
# one the review invalidated, plus its corrected replacement.
GATE_CONTROLS = ["PC1", "PC2", "PC3", "PC4b", "PC4c", "PC5"]


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def build_matrix(states):
    matrix = {}
    for i, s in enumerate(states):
        for j, (_, seq) in enumerate(SEQUENCES):
            matrix[(i, j)] = observe(s, seq)
    return matrix


def signature_quotient(states, matrix):
    groups = defaultdict(list)
    for i in range(len(states)):
        sig = tuple(matrix[(i, j)] for j in range(len(SEQUENCES)))
        groups[sig].append(i)
    return groups


def combinations2(n):
    return n * (n - 1) // 2


def analyse_contract(name, keyfn, states, matrix):
    """Count merges, safe merges and unsound merges.

    Two states are only comparable on a sequence that applies to both. A pair
    that differs only where one sequence is inapplicable is *not* an unsoundness
    witness: those are different commands. Such pairs are counted separately as
    `not_comparable_merges`.
    """
    n_seq = len(SEQUENCES)
    by_key = defaultdict(list)
    for i, s in enumerate(states):
        by_key[keyfn(s)].append(i)

    merged = 0
    safe = 0
    comparable_pairs = 0
    unsound_examples = []
    for key, members in by_key.items():
        if len(members) < 2:
            continue
        merged += combinations2(len(members))
        masks = defaultdict(list)
        for i in members:
            mask = frozenset(j for j in range(n_seq) if matrix[(i, j)] is not None)
            masks[mask].append(i)
        mask_items = sorted(masks.items(), key=lambda kv: sorted(kv[0]))
        for pos, (m1, g1) in enumerate(mask_items):
            for m2, g2 in mask_items[pos:]:
                common = m1 & m2
                order = sorted(common)
                b1 = defaultdict(list)
                b2 = defaultdict(list)
                for i in g1:
                    b1[tuple(matrix[(i, j)] for j in order)].append(i)
                if m1 is m2:
                    b2 = b1
                else:
                    for i in g2:
                        b2[tuple(matrix[(i, j)] for j in order)].append(i)
                total = len(g1) * len(g2) if m1 is not m2 else combinations2(len(g1))
                local_safe = 0
                for sig, members1 in b1.items():
                    members2 = b2.get(sig, [])
                    if m1 is m2:
                        local_safe += combinations2(len(members1))
                    else:
                        local_safe += len(members1) * len(members2)
                comparable_pairs += total
                safe += local_safe
                if total - local_safe > 0 and len(unsound_examples) < 6:
                    groups = [g for g in b1.values() if g]
                    if len(groups) >= 2:
                        a, b = groups[0][0], groups[1][0]
                        differing = [
                            SEQ_NAMES[j]
                            for j in order
                            if matrix[(a, j)] != matrix[(b, j)]
                        ]
                        unsound_examples.append(
                            {
                                "a": describe(states[a]),
                                "b": describe(states[b]),
                                "differing_sequences": differing,
                            }
                        )

    per_sequence = []
    for j, seq_name in enumerate(SEQ_NAMES):
        pairs = 0
        local_safe = 0
        local_unsound = 0
        for key, members in by_key.items():
            if len(members) < 2:
                continue
            by_obs = defaultdict(int)
            for i in members:
                obs = matrix[(i, j)]
                if obs is None:
                    continue
                by_obs[obs] += 1
            comparable = sum(by_obs.values())
            pairs += combinations2(comparable)
            local_safe += sum(combinations2(c) for c in by_obs.values())
            local_unsound += combinations2(comparable) - sum(
                combinations2(c) for c in by_obs.values()
            )
        per_sequence.append(
            {
                "sequence": seq_name,
                "merged_pairs": pairs,
                "safe_merges": local_safe,
                "unsound_pairs": local_unsound,
            }
        )

    return {
        "contract": name,
        "classes": len(by_key),
        "merged_pairs": merged,
        "comparable_merged_pairs": comparable_pairs,
        "not_comparable_merges": merged - comparable_pairs,
        "globally_safe_merges": safe,
        "unsound_pairs": comparable_pairs - safe,
        "sound": comparable_pairs - safe == 0,
        "per_sequence": per_sequence,
        "unsound_examples": unsound_examples,
    }


def describe(s):
    pm, um, path, tree, fd = s
    if fd[0] == "open":
        fd_desc = f"open:{fd[1]}:{'bound' if fd[2] else 'orphan'}:refs{fd[3]}"
    else:
        fd_desc = fd[0]
    return {
        "parent": oct(pm),
        "umask": oct(um),
        "dest": None if path is None else oct(path),
        "tree": tree,
        "fd": fd_desc,
    }


def state_of_described(d):
    fd = d["fd"]
    if fd == "absent":
        fdv = FD_ABSENT
    elif fd == "closed":
        fdv = FD_CLOSED
    else:
        _, access, binding, refs = fd.split(":")
        fdv = fd_open(access, binding == "bound", int(refs[4:]))
    return (
        int(d["parent"], 8),
        int(d["umask"], 8),
        None if d["dest"] is None else int(d["dest"], 8),
        d["tree"],
        fdv,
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


def stability_analysis(states, matrix, class_of, index):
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
                        oa = observe(states[ja], SEQ_OPS[seq_name])
                        ob = observe(states[jb], SEQ_OPS[seq_name])
                        if oa is not None and ob is not None and oa != ob:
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
                            "same_bounded_class": class_of[a] == class_of[b],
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


def dimension_table(states, matrix):
    pairs = {dim: [] for dim in DIMENSIONS}
    for a, b in itertools.combinations(range(len(states)), 2):
        sa, sb = states[a], states[b]
        diff = [k for k in range(5) if sa[k] != sb[k]]
        if len(diff) != 1:
            continue
        field = diff[0]
        if field == 0:
            pairs["parent_mode"].append((a, b))
        elif field == 1:
            pairs["umask"].append((a, b))
        elif field == 2:
            if sa[2] is None or sb[2] is None:
                pairs["dest_presence"].append((a, b))
            else:
                pairs["dest_mode"].append((a, b))
        elif field == 3:
            pairs["tree"].append((a, b))
        else:
            pairs["fd"].append((a, b))

    table = {}
    for dim in DIMENSIONS:
        per_sequence = {}
        for j, name in enumerate(SEQ_NAMES):
            differ = 0
            equal = 0
            example = None
            for a, b in pairs[dim]:
                oa, ob = matrix[(a, j)], matrix[(b, j)]
                if oa is None or ob is None:
                    continue
                if oa == ob:
                    equal += 1
                else:
                    differ += 1
                    if example is None:
                        example = {"a": describe(states[a]), "b": describe(states[b])}
            status = (
                "state-dependent"
                if differ and equal
                else "necessary"
                if differ
                else "redundant"
                if equal
                else "not-exercised"
            )
            per_sequence[name] = {
                "status": status,
                "differing_pairs": differ,
                "equal_pairs": equal,
                "example": example,
            }
        table[dim] = {
            "pairs_tested": len(pairs[dim]),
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


def fd_facet_table(states, matrix):
    """Which descriptor facet is observable, for pairs differing only in it."""
    groups = {facet: [] for facet in FD_FACETS}
    for a, b in itertools.combinations(range(len(states)), 2):
        sa, sb = states[a], states[b]
        if sa[:4] != sb[:4]:
            continue
        fa, fb = sa[4], sb[4]
        if fa == fb:
            continue
        if fa[0] != "open" or fb[0] != "open":
            groups["validity"].append((a, b))
            continue
        if fa[1] != fb[1]:
            groups["access"].append((a, b))
        elif fa[2] != fb[2]:
            groups["binding"].append((a, b))
        elif fa[3] != fb[3]:
            groups["refs"].append((a, b))

    out = {}
    for facet, index_pairs in groups.items():
        per_sequence = {}
        for j, name in enumerate(SEQ_NAMES):
            differ = equal = 0
            for a, b in index_pairs:
                oa, ob = matrix[(a, j)], matrix[(b, j)]
                if oa is None or ob is None:
                    continue
                if oa == ob:
                    equal += 1
                else:
                    differ += 1
            per_sequence[name] = {"differing_pairs": differ, "equal_pairs": equal}
        out[facet] = {
            "pairs_tested": len(index_pairs),
            "necessary_sequences": [n for n, v in per_sequence.items() if v["differing_pairs"]],
            "per_sequence": per_sequence,
        }
    return out


def session_check(states, class_of, trajectories):
    """Positive reuse across invocations; observations before transitions (B6)."""
    groups = defaultdict(list)
    for i, c in class_of.items():
        groups[c].append(i)
    results = []
    for name, seq_names in trajectories:
        failures = []
        compared = 0
        for members in groups.values():
            for a, b in itertools.combinations(members, 2):
                compared += 1
                left, right = states[a], states[b]
                dead = False
                for seq_name in seq_names:
                    oa, ob = observe(left, SEQ_OPS[seq_name]), observe(right, SEQ_OPS[seq_name])
                    if (oa is None) != (ob is None):
                        failures.append(
                            {"pair": [describe(left), describe(right)], "step": seq_name,
                             "reason": "applicability differs"}
                        )
                        dead = True
                        break
                    if oa is None:
                        continue
                    if oa != ob:
                        failures.append(
                            {"pair": [describe(left), describe(right)], "step": seq_name,
                             "reason": "observations differ before the transition"}
                        )
                        dead = True
                        break
                    left, right = apply_named(left, seq_name), apply_named(right, seq_name)
                    if left is None or right is None:
                        continue
                    if class_of[states.index(left)] != class_of[states.index(right)]:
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
            {"trajectory": name, "pairs_compared": compared, "sound": not failures,
             "failures": failures[:6]}
        )
    return results


def simulate_session(state, seq_names):
    """For evidence: observation sequence and final artifact mode."""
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
    oa, ob = observe(a, sequence), observe(b, sequence)
    if oa is None or ob is None or oa == ob:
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
        co = observe(cand, sequence)
        if co is None or co == ob:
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
                la, lb = observe(cur, cand_ops), observe(b, cand_ops)
                if la is None or lb is None or la == lb:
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
            None if la is None else repr(la) for la in (observe(cur, tuple(ops)), observe(b, tuple(ops)))
        ],
    }


def load_json(path):
    if not path or not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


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

    states = all_states()
    index = {s: i for i, s in enumerate(states)}
    evaluations = len(states) * len(SEQUENCES)
    if evaluations > EVALUATION_CAP:
        print(f"refusing: {evaluations} evaluations exceed the cap {EVALUATION_CAP}", file=sys.stderr)
        return 2

    matrix = build_matrix(states)
    closure = closure_check(states, index)

    contract_results = {
        name: analyse_contract(name, keyfn, states, matrix) for name, keyfn in CONTRACTS.items()
    }

    bounded_groups = signature_quotient(states, matrix)
    bounded_class_of = {}
    for cid, members in enumerate(bounded_groups.values()):
        for i in members:
            bounded_class_of[i] = cid
    stability = stability_analysis(states, matrix, bounded_class_of, index)
    partition = stability.pop("partition")
    stable_class_of = {i: partition[i] for i in range(len(states))}

    kstar_bounded = analyse_contract(
        "Kstar_bounded", lambda s: bounded_class_of[index[s]], states, matrix
    )
    kstar_stable = analyse_contract(
        "Kstar_stable", lambda s: stable_class_of[index[s]], states, matrix
    )

    ablation_results = {}
    for name, keyfn in ABLATIONS.items():
        res = analyse_contract(name, keyfn, states, matrix)
        witness = None
        if res["unsound_examples"]:
            example = res["unsound_examples"][0]
            a = state_of_described(example["a"])
            b = state_of_described(example["b"])
            j = SEQ_NAMES.index(example["differing_sequences"][0])
            witness = minimise_witness(a, b, SEQ_OPS[SEQ_NAMES[j]], keyfn, index)
        ablation_results[name] = {
            "merged_pairs": res["merged_pairs"],
            "globally_safe_merges": res["globally_safe_merges"],
            "unsound_pairs": res["unsound_pairs"],
            "sound": res["sound"],
            "classes": res["classes"],
            "minimised_witness": witness,
        }

    dimensions = dimension_table(states, matrix)
    fd_facets = fd_facet_table(states, matrix)

    controls = []
    for control in POSITIVE_CONTROLS:
        a, b = control["a"], control["b"]
        ia, ib = index[a], index[b]
        j = SEQ_NAMES.index(control["sequence"])
        designated_equal = matrix[(ia, j)] == matrix[(ib, j)]
        equal_on_all = [
            SEQ_NAMES[k] for k in range(len(SEQUENCES)) if matrix[(ia, k)] == matrix[(ib, k)]
        ]
        controls.append(
            {
                "id": control["id"],
                "label": control["label"],
                "revision": control["revision"],
                "a": describe(a),
                "b": describe(b),
                "sequence": control["sequence"],
                "designated_sequence_equal": designated_equal,
                "equal_on_all_sequences": len(equal_on_all) == len(SEQUENCES),
                "equal_sequence_count": len(equal_on_all),
                "sequence_count": len(SEQUENCES),
                "observations": [
                    None if matrix[(i, j)] is None else repr(matrix[(i, j)]) for i in (ia, ib)
                ],
                "status": "pass" if designated_equal else "fail",
            }
        )
    control_status = {c["id"]: c for c in controls}
    gate_controls_pass = all(control_status[cid]["status"] == "pass" for cid in GATE_CONTROLS)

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

    # A dependency-rule demonstration: the intermediate `stat` observation.
    intermediate = []
    for path in (0o644, 0o664, 0o666):
        st = make_state(0o755, 0o022, path, "parent", FD_ABSENT)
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

    native = load_json(args.native)
    compiler = load_json(args.compiler)

    native_gate = {
        "artifact": os.path.relpath(args.native) if args.native else None,
        "present": native is not None,
        "runs": None,
        "mismatches": None,
        "unprivileged": None,
        "passed": False,
    }
    if native is not None:
        native_gate.update(
            {
                "runs": native.get("runs"),
                "mismatches": len(native.get("mismatches", [])),
                "unprivileged": native.get("unprivileged"),
                "kernel": native.get("kernel"),
                "filesystem_type": native.get("filesystem_type"),
            }
        )
        native_gate["passed"] = bool(
            native.get("runs", 0) > 0
            and len(native.get("mismatches", [])) == 0
            and native.get("unprivileged") is True
            and native.get("comparisons", 0) == native.get("runs", -1)
        )

    compiler_gate = {
        "artifact": os.path.relpath(args.compiler),
        "present": compiler is not None,
        "passed": False,
    }
    if compiler is not None:
        compiler_gate.update(
            {
                "false_acceptances": compiler.get("totals", {}).get("false_acceptances"),
                "false_refusals": compiler.get("totals", {}).get("false_refusals"),
                "oracle_disagreements": compiler.get("oracle_check", {}).get("disagreements"),
            }
        )
        compiler_gate["passed"] = bool(
            compiler_gate["oracle_disagreements"] == 0
            and compiler_gate["false_acceptances"] == 0
        )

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
    }

    conditions = {
        "domain_closed_under_transitions": closure["closed"],
        "kstar_stable_sound": kstar_stable["sound"],
        "congruence_verified": stability["congruence_verified"],
        "positive_controls": {"required": GATE_CONTROLS, "passed": gate_controls_pass},
        "native_sample": native_gate["passed"],
        "reference_compiler": compiler_gate["passed"],
    }
    decision = "FEASIBLE" if all(
        [
            closure["closed"],
            kstar_stable["sound"],
            stability["congruence_verified"],
            gate_controls_pass,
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
        "revision_note": "revision 2 repairs the eight blocking findings of the PR #80 review",
        "generated_by": "research/tj-r001/model/perm_model.py",
        "state_space": {
            "parent_modes": [oct(m) for m in PARENT_MODES],
            "umasks": [oct(u) for u in UMASKS],
            "dest_modes": [oct(m) for m in MODES],
            "trees": TREES,
            "fd_values": len(all_fd_values(True)),
            "states": len(states),
            "state_tuple": "(parent_mode, umask, dest_mode_or_None, tree, descriptor)",
        },
        "sequences": SEQ_NAMES,
        "sequence_count": len(SEQUENCES),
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
                "globally_safe_merges": kstar_stable["globally_safe_merges"],
                "unsound_pairs": kstar_stable["unsound_pairs"],
                "sound": kstar_stable["sound"],
            },
        },
        "ablations": ablation_results,
        "dimensions": dimensions,
        "fd_facets": fd_facets,
        "positive_controls": controls,
        "gate_controls": GATE_CONTROLS,
        "sessions": sessions,
        "intermediate_observation_demo": intermediate,
        "intermediate_observation_summary": intermediate_summary,
        "hypotheses": hypotheses,
        "gates": {
            "native": native_gate,
            "compiler": compiler_gate,
            "conditions": conditions,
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
                "positive_control_failures": [
                    c for c in controls if c["status"] == "fail"
                ],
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
                "kstar_stable_sound": kstar_stable["sound"],
                "congruence": stability["congruence_verified"],
                "gate_controls": {cid: control_status[cid]["status"] for cid in GATE_CONTROLS},
                "pc4_original": control_status["PC4"]["status"],
                "native_gate": native_gate["passed"],
                "compiler_gate": compiler_gate["passed"],
                "decision": decision,
            },
            indent=2,
        )
    )
    return 0 if decision == "FEASIBLE" else 1


if __name__ == "__main__":
    sys.exit(main())
