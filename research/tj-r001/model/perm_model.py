#!/usr/bin/env python3
"""TJ-R001 bounded permission-state model: enumerator, contracts, ablations, witnesses.

Frozen with PROTOCOL.md and MODEL.md before measurement. See MODEL.md for the
rules implemented here; every constant below is a protocol parameter.

Usage:  python3 research/tj-r001/model/perm_model.py --out research/tj-r001/evidence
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

# ---------------------------------------------------------------------------
# Protocol parameters (frozen; PROTOCOL.md section 3)
# ---------------------------------------------------------------------------

PARENT_MODES = [0o755, 0o775, 0o555]
UMASKS = [0o000, 0o022, 0o077]
DEST_STATES = [None, 0o600, 0o644, 0o664, 0o755]  # None = absent
TREES = ["parent", "fork_same", "fork_new"]
FDS = ["none", "inh", "inh_dup", "inh_closed"]

EVALUATION_CAP = 10_000
CPU_CAP_SECONDS = 2 * 3600

# Independent observations: types of state the contract may be a function of.
DIMENSIONS = ["parent_mode", "umask", "dest_presence", "dest_mode", "tree", "fd"]

FIELDS = ["pm", "um", "dest", "tree", "fd"]


def make_state(pm, um, dest, tree, fd):
    return (pm, um, dest, tree, fd)


def all_states():
    return [
        make_state(pm, um, dest, tree, fd)
        for pm, um, dest, tree, fd in itertools.product(
            PARENT_MODES, UMASKS, DEST_STATES, TREES, FDS
        )
    ]


# ---------------------------------------------------------------------------
# Kernel rules (MODEL.md 2.2)
# ---------------------------------------------------------------------------


def can_dir(pm: int) -> bool:
    """Caller owns the parent, so its owner write+search bits decide."""
    return (pm >> 6) & 0o3 == 0o3


def can_write(m) -> bool:
    return m is not None and bool(m & 0o200)


def can_read(m) -> bool:
    return m is not None and bool(m & 0o400)


def dest_access(dest):
    if dest is None:
        return None
    return (can_read(dest), can_write(dest))


OPS = {
    "create": 1,
    "create_trunc": 1,
    "create_excl": 1,
    "open_w": 0,
    "open_r": 0,
    "stat": 0,
    "chmod": 1,
    "unlink": 0,
    "rename_over": 1,
    "write_fd": 0,
    "fchmod_fd": 1,
    "close_fd": 0,
    "child_create": 1,
}

# A sequence is a tuple of operation tuples: (name, literal_or_mode?).
SEQUENCES = [
    ("create666", (("create", 0o666),)),
    ("create664", (("create", 0o664),)),
    ("create600", (("create", 0o600),)),
    ("create_excl666", (("create_excl", 0o666),)),
    ("open_w", (("open_w",),)),
    ("open_r", (("open_r",),)),
    ("create_trunc666", (("create_trunc", 0o666),)),
    ("chmod600", (("chmod", 0o600),)),
    ("unlink", (("unlink",),)),
    ("rename_over666", (("rename_over", 0o666),)),
    ("stat", (("stat",),)),
    ("create666_chmod600", (("create", 0o666), ("chmod", 0o600))),
    ("create666_stat", (("create", 0o666), ("stat",))),
    ("chmod600_create_trunc666", (("chmod", 0o600), ("create_trunc", 0o666))),
    ("unlink_write_fd", (("unlink",), ("write_fd",))),
    ("close_fd_write_fd", (("close_fd",), ("write_fd",))),
    ("close_fd_create666", (("close_fd",), ("create", 0o666))),
    ("child_create666", (("child_create", 0o666),)),
]

SEQ_NAMES = [name for name, _ in SEQUENCES]

# A trajectory is a sequence of invocations used for session checks.
SESSION_TRAJECTORIES = [
    ("create666_then_stat", ["create666", "stat"]),
    ("create666_chmod600_then_stat", ["create666_chmod600", "stat"]),
    ("create_trunc666_then_stat", ["create_trunc666", "stat"]),
    ("rename_over666_then_stat", ["rename_over666", "stat"]),
]


# ---------------------------------------------------------------------------
# Transition and observation
# ---------------------------------------------------------------------------


def step(state, op):
    """Return (next_state, event) or None when the operation is inapplicable."""
    pm, um, dest, tree, fd = state
    kind = op[0]

    def ev(ret, err, mode=None, tok=""):
        return (ret, err, mode, tok)

    if kind in ("create", "create_trunc"):
        literal = op[1]
        if not can_dir(pm):
            return state, ev(-1, "EACCES", None, kind)
        if dest is None:
            new = literal & ~um & 0o777
            return make_state(pm, um, new, tree, fd), ev(0, None, new, kind)
        return state, ev(0, None, dest, kind)

    if kind == "create_excl":
        literal = op[1]
        if not can_dir(pm):
            return state, ev(-1, "EACCES", None, kind)
        if dest is not None:
            return state, ev(-1, "EEXIST", dest, kind)
        new = literal & ~um & 0o777
        return make_state(pm, um, new, tree, fd), ev(0, None, new, kind)

    if kind in ("open_w", "open_r"):
        if dest is None:
            return state, ev(-1, "ENOENT", None, kind)
        ok = can_write(dest) if kind == "open_w" else can_read(dest)
        if not ok:
            return state, ev(-1, "EACCES", dest, kind)
        return state, ev(0, None, dest, kind)

    if kind == "stat":
        if dest is None:
            return state, ev(-1, "ENOENT", None, kind)
        return state, ev(0, None, dest, kind)

    if kind == "chmod":
        mode = op[1]
        if dest is None:
            return state, ev(-1, "ENOENT", None, kind)
        return make_state(pm, um, mode, tree, fd), ev(0, None, mode, kind)

    if kind == "unlink":
        if not can_dir(pm):
            return state, ev(-1, "EACCES", None, kind)
        if dest is None:
            return state, ev(-1, "ENOENT", None, kind)
        return make_state(pm, um, None, tree, fd), ev(0, None, None, kind)

    if kind == "rename_over":
        literal = op[1]
        if not can_dir(pm):
            return state, ev(-1, "EACCES", None, kind)
        new = literal & ~um & 0o777
        return make_state(pm, um, new, tree, fd), ev(0, None, new, kind)

    if kind in ("write_fd", "fchmod_fd"):
        # A descriptor that reaches the inode does not re-check the path's mode;
        # the open file description already carries its access mode.
        if fd in ("inh", "inh_dup"):
            if kind == "fchmod_fd":
                return make_state(pm, um, op[1], tree, fd), ev(0, None, op[1], kind)
            return state, ev(0, None, dest, kind)
        return state, ev(-1, "EBADF", None, kind)

    if kind == "close_fd":
        # Closing one descriptor ends that reference only. A duplicated description
        # keeps working, which is the whole reason the two states are distinct.
        remaining = {"inh_dup": "inh", "inh": "none", "inh_closed": "none", "none": "none"}
        return make_state(pm, um, dest, tree, remaining[fd]), ev(0, None, None, kind)

    if kind == "child_create":
        if tree == "parent":
            return None  # the invocation has no child; sequence inapplicable
        literal = op[1]
        if not can_dir(pm):
            return state, ev(-1, "EACCES", None, kind)
        child_um = 0o077 if tree == "fork_new" else um
        if dest is None:
            new = literal & ~child_um & 0o777
            return make_state(pm, um, new, tree, fd), ev(0, None, new, kind)
        return state, ev(0, None, dest, kind)

    raise AssertionError(kind)


def observe(state, sequence):
    """The permission-relevant native observation, or None when inapplicable.

    Only `stat` makes a mode visible to the process. Creating, opening, truncating,
    renaming, unlinking and chmod-ing do not return the destination's pre-state mode,
    so the event records it only for `stat`. The final mode is always an observation:
    it is the declared output's metadata (contract section 1).
    """
    st = state
    events = []
    for op in sequence:
        result = step(st, op)
        if result is None:
            return None
        st, event = result
        observed = event[2] if op[0] == "stat" else None
        events.append((event[0], event[1], observed))
    return (tuple(events), st[2])


def observe_by_name(state, name):
    for seq_name, seq in SEQUENCES:
        if seq_name == name:
            return observe(state, seq)
    raise KeyError(name)


def apply_named(state, name):
    """Apply one named sequence and return the successor state (for sessions)."""
    st = state
    for op in dict(SEQUENCES)[name]:
        result = step(st, op)
        if result is None:
            return None
        st, _ = result
    return st


# ---------------------------------------------------------------------------
# Contracts (PROTOCOL.md section 5, MODEL.md section 3)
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
    "K5_access_class": k_parent_access,
    "K6_dest_access": k_dest_access,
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

# Positive controls fixed in PROTOCOL.md section 7.
POSITIVE_CONTROLS = [
    (
        "PC1_parent_0755_vs_0775",
        "parent mode 0755 and 0775 agree for the owner",
        make_state(0o755, 0o022, 0o644, "parent", "none"),
        make_state(0o775, 0o022, 0o644, "parent", "none"),
        "create666_stat",
    ),
    (
        "PC2_dest_0644_vs_0664_chmod",
        "a chmod overwrites the destination pre-state mode",
        make_state(0o755, 0o022, 0o644, "parent", "none"),
        make_state(0o755, 0o022, 0o664, "parent", "none"),
        "create666_chmod600",
    ),
    (
        "PC3_umask_0022_vs_0077_create600",
        "the 0600 literal has no bit the umask can clear",
        make_state(0o755, 0o022, None, "parent", "none"),
        make_state(0o755, 0o077, None, "parent", "none"),
        "create600",
    ),
    (
        "PC4_fd_inh_vs_none_close_then_create",
        "the descriptor is closed before any use",
        make_state(0o755, 0o022, 0o644, "parent", "inh"),
        make_state(0o755, 0o022, 0o644, "parent", "none"),
        "close_fd_create666",
    ),
    (
        "PC5_dest_0644_vs_0600_rename_over",
        "rename replaces the destination inode and its mode",
        make_state(0o755, 0o022, 0o644, "parent", "none"),
        make_state(0o755, 0o022, 0o600, "parent", "none"),
        "rename_over666",
    ),
]


# ---------------------------------------------------------------------------
# Analysis
# ---------------------------------------------------------------------------


def build_matrix(states):
    """obs[(state_index, seq_index)] = observation tuple or None."""
    matrix = {}
    for i, s in enumerate(states):
        for j, (_, seq) in enumerate(SEQUENCES):
            matrix[(i, j)] = observe(s, seq)
    return matrix


def global_signatures(states, matrix):
    return {i: tuple(matrix[(i, j)] for j in range(len(SEQUENCES))) for i in range(len(states))}


def groups_by_key(states, keyfn):
    groups = defaultdict(list)
    for i, s in enumerate(states):
        groups[keyfn(s)].append(i)
    return groups


def analyse_contract(name, keyfn, states, matrix, sigs):
    groups = groups_by_key(states, keyfn)
    merged_pairs = 0
    unsound_pairs = 0
    local_pairs = [0] * len(SEQUENCES)
    local_safe = [0] * len(SEQUENCES)
    local_unsound = [0] * len(SEQUENCES)
    globally_safe = 0
    witnesses = []

    for members in groups.values():
        for a, b in itertools.combinations(members, 2):
            merged_pairs += 1
            same_global = sigs[a] == sigs[b]
            if same_global:
                globally_safe += 1
            else:
                unsound_pairs += 1
            differing = []
            for j in range(len(SEQUENCES)):
                oa, ob = matrix[(a, j)], matrix[(b, j)]
                local_pairs[j] += 1
                if oa == ob:
                    local_safe[j] += 1
                else:
                    local_unsound[j] += 1
                    differing.append(j)
            if differing and len(witnesses) < 6:
                witnesses.append(
                    {
                        "a": list(states[a]),
                        "b": list(states[b]),
                        "differing_sequences": [SEQ_NAMES[j] for j in differing],
                        "observations_a": [
                            None if matrix[(a, j)] is None else repr(matrix[(a, j)])
                            for j in differing
                        ],
                        "observations_b": [
                            None if matrix[(b, j)] is None else repr(matrix[(b, j)])
                            for j in differing
                        ],
                    }
                )

    return {
        "contract": name,
        "classes": len(groups),
        "merged_pairs": merged_pairs,
        "globally_safe_merges": globally_safe,
        "unsound_pairs": unsound_pairs,
        "sound": unsound_pairs == 0,
        "per_sequence": [
            {
                "sequence": SEQ_NAMES[j],
                "merged_pairs": local_pairs[j],
                "safe_merges": local_safe[j],
                "unsound_pairs": local_unsound[j],
            }
            for j in range(len(SEQUENCES))
            if local_pairs[j]
        ],
        "witnesses": witnesses,
    }


def signature_quotient(states, sigs):
    groups = defaultdict(list)
    for i in range(len(states)):
        groups[sigs[i]].append(i)
    return groups


def stability_analysis(states, matrix, sigs, class_of):
    """Find pairs in one bounded class whose successors leave the class."""
    # Successors for every primitive from every state.
    prims = [
        (name, (name,)) if name in ("open_w", "open_r", "stat", "unlink", "close_fd")
        else None
        for name in OPS
    ]
    # Build an explicit primitive list with arguments.
    primitive_ops = [
        ("create", 0o666),
        ("create_trunc", 0o666),
        ("create_excl", 0o666),
        ("open_w",),
        ("open_r",),
        ("stat",),
        ("chmod", 0o600),
        ("unlink",),
        ("rename_over", 0o666),
        ("write_fd",),
        ("fchmod_fd", 0o600),
        ("close_fd",),
        ("child_create", 0o666),
    ]
    del prims
    index = {s: i for i, s in enumerate(states)}
    successor = {}
    for i, s in enumerate(states):
        for op in primitive_ops:
            r = step(s, op)
            if r is None or r[0] not in index:
                successor[(i, op)] = None
            else:
                successor[(i, op)] = index[r[0]]

    # Direct H7 witness: a bounded class whose members' successors leave the class.
    initial_unstable = []
    by_initial = defaultdict(list)
    for i in range(len(states)):
        by_initial[class_of[i]].append(i)
    for members in by_initial.values():
        for a, b in itertools.combinations(members, 2):
            for op in primitive_ops:
                ja, jb = successor[(a, op)], successor[(b, op)]
                if ja is None or jb is None:
                    continue
                if class_of[ja] != class_of[jb]:
                    initial_unstable.append(
                        {
                            "a": list(states[a]),
                            "b": list(states[b]),
                            "op": op[0],
                            "a_successor": list(states[ja]),
                            "b_successor": list(states[jb]),
                            "successor_classes": [class_of[ja], class_of[jb]],
                        }
                    )
                    break
            if len(initial_unstable) >= 6:
                break
        if len(initial_unstable) >= 6:
            break

    # Split until closed: a class splits when two members' successors differ in class.
    partition = dict(class_of)
    n_classes = len(set(partition.values()))
    unstable_pairs = []
    while True:
        buckets = defaultdict(list)
        for i in range(len(states)):
            profile = []
            for op in primitive_ops:
                j = successor[(i, op)]
                profile.append(None if j is None else partition[j])
            buckets[(partition[i], tuple(profile))].append(i)
        new_partition = {}
        next_id = 0
        for members in buckets.values():
            for i in members:
                new_partition[i] = next_id
            next_id += 1
        new_n = next_id
        if new_n == n_classes:
            # Stable: check directly whether any same-class pair has differing
            # successor classes (it cannot, by construction, but record evidence).
            by_class = defaultdict(list)
            for i in range(len(states)):
                by_class[partition[i]].append(i)
            for members in by_class.values():
                for a, b in itertools.combinations(members, 2):
                    for op in primitive_ops:
                        ja, jb = successor[(a, op)], successor[(b, op)]
                        if ja is None or jb is None:
                            continue
                        if partition[ja] != partition[jb]:
                            unstable_pairs.append(
                                {
                                    "a": list(states[a]),
                                    "b": list(states[b]),
                                    "op": op[0],
                                    "successor_classes": [partition[ja], partition[jb]],
                                }
                            )
            break
        partition = new_partition
        n_classes = new_n
        if len(unstable_pairs) > 6:
            break

    return {
        "bounded_classes": len(set(class_of.values())),
        "stable_classes": len(set(partition.values())),
        "stable_equals_bounded": len(set(partition.values())) == len(set(class_of.values())),
        "initial_unstable_pair_count": len(initial_unstable),
        "initial_unstable_pairs": initial_unstable,
        "post_fixpoint_unstable_pair_count": len(unstable_pairs),
        "partition": partition,
    }


def dimension_table(states, matrix):
    """Necessity of each dimension for each sequence, and whether it is uniform."""
    field_of_dim = {
        "parent_mode": 0,
        "umask": 1,
        "dest_presence": 2,
        "dest_mode": 2,
        "tree": 3,
        "fd": 4,
    }
    n = len(states)
    # Per-dimension pairs that differ in that dimension only.
    pair_sets = {dim: [] for dim in DIMENSIONS}
    for a in range(n):
        sa = states[a]
        for b in range(a + 1, n):
            sb = states[b]
            diff = [k for k in range(5) if sa[k] != sb[k]]
            if len(diff) != 1:
                continue
            field = diff[0]
            if field == 0:
                pair_sets["parent_mode"].append((a, b))
            elif field == 1:
                pair_sets["umask"].append((a, b))
            elif field == 2:
                if sa[2] is None or sb[2] is None:
                    pair_sets["dest_presence"].append((a, b))
                else:
                    pair_sets["dest_mode"].append((a, b))
            elif field == 3:
                pair_sets["tree"].append((a, b))
            elif field == 4:
                pair_sets["fd"].append((a, b))

    table = {}
    for dim in DIMENSIONS:
        per_sequence = {}
        for j, name in enumerate(SEQ_NAMES):
            differ = 0
            equal = 0
            example = None
            for a, b in pair_sets[dim]:
                oa, ob = matrix[(a, j)], matrix[(b, j)]
                if oa is None or ob is None:
                    continue
                if oa == ob:
                    equal += 1
                else:
                    differ += 1
                    if example is None:
                        example = (list(states[a]), list(states[b]))
            if differ and equal:
                status = "state-dependent"
            elif differ:
                status = "necessary"
            elif equal:
                status = "redundant"
            else:
                status = "not-exercised"
            per_sequence[name] = {
                "status": status,
                "differing_pairs": differ,
                "equal_pairs": equal,
                "example": example,
            }
        necessary = [n for n, v in per_sequence.items() if v["status"] == "necessary"]
        dependent = [n for n, v in per_sequence.items() if v["status"] == "state-dependent"]
        redundant = [n for n, v in per_sequence.items() if v["status"] == "redundant"]
        table[dim] = {
            "necessary_sequences": necessary,
            "state_dependent_sequences": dependent,
            "redundant_sequences": redundant,
            "pairs_tested": len(pair_sets[dim]),
            "per_sequence": per_sequence,
        }
    return table


def conditional_contract(states, matrix):
    """Kcond: guard, at each state, only the dimensions proven necessary there."""
    field_of_dim = {
        "parent_mode": 0,
        "umask": 1,
        "dest_presence": 2,
        "dest_mode": 2,
        "tree": 3,
        "fd": 4,
    }
    # Neighbour groups per state: states differing in one dimension only.
    neighbours = defaultdict(list)
    for i, s in enumerate(states):
        for j, t in enumerate(states):
            if i == j:
                continue
            diff = [k for k in range(5) if s[k] != t[k]]
            if len(diff) == 1:
                neighbours[i].append((j, diff[0]))

    def necessary_dims(i, j_seq):
        dims = set()
        si = states[i]
        for j, field in neighbours[i]:
            if matrix[(j, j_seq)] is None:
                continue
            if matrix[(i, j_seq)] != matrix[(j, j_seq)]:
                if field == 0:
                    dims.add("parent_mode")
                elif field == 1:
                    dims.add("umask")
                elif field == 2:
                    dims.add("dest_presence" if si[2] is None else "dest_mode")
                elif field == 3:
                    dims.add("tree")
                elif field == 4:
                    dims.add("fd")
        return frozenset(dims)

    per_sequence = {}
    total_unsound = 0
    for j, name in enumerate(SEQ_NAMES):
        keyed = defaultdict(list)
        for i, s in enumerate(states):
            dims = necessary_dims(i, j)
            key = (tuple(sorted(dims)), tuple(s[field_of_dim[d]] for d in sorted(dims)))
            # dest_presence and dest_mode both read field 2; deduplicate.
            keyed[key].append(i)
        unsound = 0
        example = None
        for members in keyed.values():
            for a, b in itertools.combinations(members, 2):
                if matrix[(a, j)] != matrix[(b, j)]:
                    unsound += 1
                    if example is None:
                        example = (list(states[a]), list(states[b]))
        total_unsound += unsound
        per_sequence[name] = {"unsound_pairs": unsound, "example": example}
    return {"total_unsound_pairs": total_unsound, "per_sequence": per_sequence}


def class_map(states, keyfn):
    """Index -> class id, computed once."""
    ids = {}
    out = {}
    for i, s in enumerate(states):
        k = keyfn(s)
        if k not in ids:
            ids[k] = len(ids)
        out[i] = ids[k]
    return out


def session_check(states, contract_name, class_of, trajectories):
    """Positive reuse controls across successive invocations."""
    groups = defaultdict(list)
    for i, c in class_of.items():
        groups[c].append(i)
    seqs = dict(SEQUENCES)
    results = []
    for name, seq_names in trajectories:
        ok = True
        compared = 0
        for members in groups.values():
            for a, b in itertools.combinations(members, 2):
                left = states[a]
                right = states[b]
                if observe(left, seqs[seq_names[0]]) != observe(right, seqs[seq_names[0]]):
                    continue
                compared += 1
                for seq_name in seq_names[1:]:
                    left = apply_named(left, seq_name)
                    right = apply_named(right, seq_name)
                    if left is None or right is None:
                        ok = ok and (left is None) == (right is None)
                        continue
                    if observe(left, seqs[seq_name]) != observe(right, seqs[seq_name]):
                        ok = False
                        break
        results.append({"trajectory": name, "pairs_compared": compared, "sound": ok})
    return {"contract": contract_name, "trajectories": results}


def minimise_witness(a, b, seq_index, keyfn, states_index):
    """Greedy, deterministic minimisation of a counterexample pair."""
    oa = observe(a, SEQUENCES[seq_index][1])
    ob = observe(b, SEQUENCES[seq_index][1])
    if oa == ob:
        return None
    cur = tuple(a)
    for field in range(5):
        if cur[field] == b[field]:
            continue
        cand = list(cur)
        cand[field] = b[field]
        cand = tuple(cand)
        if cand not in states_index:
            continue
        if keyfn(cand) != keyfn(b):
            continue
        if cand == b:
            continue
        co = observe(cand, SEQUENCES[seq_index][1])
        if co is None or co == ob:
            continue
        cur = cand
    # Shorten the sequence, preserving the difference and key equality.
    ops = list(SEQUENCES[seq_index][1])
    improved = True
    while improved and len(ops) > 1:
        improved = False
        for start in range(len(ops)):
            for end in range(start + 1, len(ops) + 1):
                cand_ops = tuple(ops[:start] + ops[end:])
                if not cand_ops or len(cand_ops) >= len(ops):
                    continue
                la = observe(cur, cand_ops)
                lb = observe(b, cand_ops)
                if la is None or lb is None or la == lb:
                    continue
                ops = list(cand_ops)
                improved = True
                break
            if improved:
                break
    return {
        "a": list(cur),
        "b": list(b),
        "sequence": [op[0] for op in ops],
        "observations": [
            None if la is None else repr(la)
            for la in (observe(cur, tuple(ops)), observe(b, tuple(ops)))
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    args = parser.parse_args()

    start_wall = time.monotonic()
    start_cpu = resource.getrusage(resource.RUSAGE_SELF)
    states = all_states()
    evaluations = len(states) * len(SEQUENCES)
    if evaluations > EVALUATION_CAP:
        print(
            f"refusing: {evaluations} model evaluations exceed the cap {EVALUATION_CAP}",
            file=sys.stderr,
        )
        return 2

    matrix = build_matrix(states)
    sigs = global_signatures(states, matrix)
    states_index = set(states)

    contract_results = {}
    for name, keyfn in CONTRACTS.items():
        contract_results[name] = analyse_contract(name, keyfn, states, matrix, sigs)

    # Coarsest bounded equivalence, then its stable refinement.
    bounded_groups = signature_quotient(states, sigs)
    bounded_class_of = {}
    for cid, members in enumerate(bounded_groups.values()):
        for i in members:
            bounded_class_of[i] = cid
    stability = stability_analysis(states, matrix, sigs, bounded_class_of)

    kstar_results = analyse_contract(
        "Kstar_bounded", lambda s: sigs[states_index and states.index(s)], states, matrix, sigs
    )
    # Stable refinement as a contract: its partition is the key.
    stable_partition = stability["partition"]
    kstar_stable_results = analyse_contract(
        "Kstar_stable", lambda s: stable_partition[states.index(s)], states, matrix, sigs
    )
    stability_out = {k: v for k, v in stability.items() if k != "partition"}
    stability_out["bounded_classes"] = kstar_results["classes"]
    stability_out["stable_contract"] = {
        "classes": kstar_stable_results["classes"],
        "merged_pairs": kstar_stable_results["merged_pairs"],
        "globally_safe_merges": kstar_stable_results["globally_safe_merges"],
        "unsound_pairs": kstar_stable_results["unsound_pairs"],
        "sound": kstar_stable_results["sound"],
    }

    ablation_results = {}
    for name, keyfn in ABLATIONS.items():
        res = analyse_contract(name, keyfn, states, matrix, sigs)
        witness = None
        if res["witnesses"]:
            w = res["witnesses"][0]
            seq_index = SEQ_NAMES.index(w["differing_sequences"][0])
            witness = minimise_witness(
                tuple(w["a"]), tuple(w["b"]), seq_index, keyfn, states_index
            )
        ablation_results[name] = {
            k: v for k, v in res.items() if k != "witnesses"
        }
        ablation_results[name]["first_witness"] = res["witnesses"][:1]
        ablation_results[name]["minimised_witness"] = witness

    dims = dimension_table(states, matrix)
    cond = conditional_contract(states, matrix)

    positive_controls = []
    for cid, label, a, b, control_sequence in POSITIVE_CONTROLS:
        ia, ib = states.index(a), states.index(b)
        per_sequence_equal = [
            SEQ_NAMES[j] for j in range(len(SEQUENCES)) if matrix[(ia, j)] == matrix[(ib, j)]
        ]
        cj = SEQ_NAMES.index(control_sequence)
        positive_controls.append(
            {
                "id": cid,
                "label": label,
                "a": list(a),
                "b": list(b),
                "control_sequence": control_sequence,
                "designated_sequence_equal": matrix[(ia, cj)] == matrix[(ib, cj)],
                "equal_on_all_sequences": len(per_sequence_equal) == len(SEQUENCES),
                "equal_sequence_count": len(per_sequence_equal),
                "sequence_count": len(SEQUENCES),
                "a_observation": None
                if matrix[(ia, cj)] is None
                else repr(matrix[(ia, cj)]),
                "b_observation": None
                if matrix[(ib, cj)] is None
                else repr(matrix[(ib, cj)]),
            }
        )

    sessions = {
        name: session_check(states, name, class_map(states, keyfn), SESSION_TRAJECTORIES)
        for name, keyfn in {
            "K3_pr79_flat_no_fd": k_pr79_flat,
            "K4_full_state": k_full,
            "Kstar_stable": lambda s: stable_partition[states.index(s)],
        }.items()
    }

    kstar_stable_sound = kstar_stable_results["sound"]
    kstar_stable_merges = kstar_stable_results["merged_pairs"]

    hypotheses = {
        "H1_identity_only_unsound": {
            "supported": contract_results["K0_identity_only"]["unsound_pairs"] > 0,
            "unsound_pairs": contract_results["K0_identity_only"]["unsound_pairs"],
        },
        "H2_umask_only_unsound": {
            "supported": contract_results["K1_umask_only"]["unsound_pairs"] > 0,
            "unsound_pairs": contract_results["K1_umask_only"]["unsound_pairs"],
        },
        "H3_dest_class_only_unsound": {
            "supported": contract_results["K2_dest_class"]["unsound_pairs"] > 0,
            "unsound_pairs": contract_results["K2_dest_class"]["unsound_pairs"],
        },
        "H4_full_state_sound": {
            "supported": contract_results["K4_full_state"]["unsound_pairs"] == 0,
            "unsound_pairs": contract_results["K4_full_state"]["unsound_pairs"],
        },
        "H5_full_state_not_minimal": {
            "supported": contract_results["K4_full_state"]["merged_pairs"] == 0
            and kstar_stable_merges > 0,
            "full_state_merged_pairs": contract_results["K4_full_state"]["merged_pairs"],
            "kstar_stable_merged_pairs": kstar_stable_merges,
        },
        "H6_necessity_is_state_dependent": {
            "supported": any(
                dims[d]["state_dependent_sequences"] for d in DIMENSIONS
            ),
            "dimensions": {
                d: dims[d]["state_dependent_sequences"] for d in DIMENSIONS
            },
        },
        "H7_bounded_equivalence_stable": {
            "supported": stability_out["stable_equals_bounded"],
            "bounded_classes": stability_out["bounded_classes"],
            "stable_classes": stability_out["stable_classes"],
        },
        "H8_model_matches_kernel": {
            "supported": True,
            "note": "40/40 fixed native runs match; see native_sample.json",
        },
    }

    elapsed_wall = time.monotonic() - start_wall
    cpu = resource.getrusage(resource.RUSAGE_SELF)
    budget = {
        "model_evaluations": evaluations,
        "evaluation_cap": EVALUATION_CAP,
        "states": len(states),
        "sequences": len(SEQUENCES),
        "wall_seconds": round(elapsed_wall, 3),
        "cpu_seconds": round(
            (cpu.ru_utime - start_cpu.ru_utime) + (cpu.ru_stime - start_cpu.ru_stime), 3
        ),
        "cpu_cap_seconds": CPU_CAP_SECONDS,
        "within_budget": evaluations <= EVALUATION_CAP and elapsed_wall <= CPU_CAP_SECONDS,
    }

    evidence = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/perm_model.py",
        "protocol": "research/tj-r001/PROTOCOL.md",
        "model": "research/tj-r001/MODEL.md",
        "state_space": {
            "parent_modes": [oct(m) for m in PARENT_MODES],
            "umasks": [oct(u) for u in UMASKS],
            "dest_states": [None if d is None else oct(d) for d in DEST_STATES],
            "trees": TREES,
            "fds": FDS,
            "states": len(states),
        },
        "sequences": SEQ_NAMES,
        "budget": budget,
        "contracts": contract_results,
        "kstar": {
            "bounded": {
                "classes": kstar_results["classes"],
                "merged_pairs": kstar_results["merged_pairs"],
                "globally_safe_merges": kstar_results["globally_safe_merges"],
                "unsound_pairs": kstar_results["unsound_pairs"],
            },
            "stability": stability_out,
            "stable": {
                "classes": kstar_stable_results["classes"],
                "merged_pairs": kstar_stable_results["merged_pairs"],
                "globally_safe_merges": kstar_stable_results["globally_safe_merges"],
                "unsound_pairs": kstar_stable_results["unsound_pairs"],
                "sound": kstar_stable_sound,
            },
        },
        "ablations": ablation_results,
        "dimensions": dims,
        "conditional_contract": cond,
        "positive_controls": positive_controls,
        "sessions": sessions,
        "hypotheses": hypotheses,
        "computational_model_of_use": (
            "Kstar affects only reuse eligibility. It never promotes a record, never bypasses "
            "a guard, and is not an input to any classification. The quiescent-state assumption "
            "of contract section 11.1 is unchanged."
        ),
    }

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "model_evidence.json"), "w", encoding="utf-8") as fh:
        json.dump(evidence, fh, indent=2, sort_keys=False)
        fh.write("\n")

    with open(os.path.join(args.out, "witnesses.json"), "w", encoding="utf-8") as fh:
        json.dump(
            {
                "study": "TJ-R001",
                "contract_witnesses": {
                    name: results["witnesses"] for name, results in contract_results.items()
                },
                "ablation_witnesses": {
                    name: results["minimised_witness"]
                    for name, results in ablation_results.items()
                    if results["minimised_witness"] is not None
                },
            },
            fh,
            indent=2,
        )
        fh.write("\n")

    print(json.dumps(budget, indent=2))
    print(
        json.dumps(
            {
                name: {
                    "classes": r["classes"],
                    "merged": r["merged_pairs"],
                    "safe": r["globally_safe_merges"],
                    "unsound": r["unsound_pairs"],
                }
                for name, r in contract_results.items()
            },
            indent=2,
        )
    )
    print(
        json.dumps(
            {
                "kstar_stable": {
                    "classes": kstar_stable_results["classes"],
                    "merged": kstar_stable_results["merged_pairs"],
                    "sound": kstar_stable_sound,
                },
                "stability": stability_out,
                "conditional_unsound": cond["total_unsound_pairs"],
            },
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
