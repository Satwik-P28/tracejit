#!/usr/bin/env python3
"""Reference contract compiler (review finding B4).

The compiler sees only two inputs per invocation:

1. the recorded operation list of the invocation, and
2. the *permitted pre-state observations*: `stat` of the parent and of the
   destination, the inherited umask, the process tree shape, and the inherited
   descriptor's validity, access mode, inode binding and reference count.

It never reads the observation matrix. It emits a key built only from the facts
the recorded operation list can reach, resolved with the recorded values. The
result is evaluated against `oracle_model.py`, which recomputes every observation
independently, and the report gives accepted pairs, false acceptances and false
refusals.

Two reference compilers are measured:

* `C_obs` — the exact recorded pre-state: the coarsest key that needs no
  dependency reasoning.
* `C_dep` — the dependency-and-observability rule that replaces revision 1's
  pass-through proposition (finding B5).

Usage:  python3 research/tj-r001/model/contract_compiler.py --out DIR
Exit status is non-zero on any oracle disagreement or false acceptance.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oracle_model as oracle  # noqa: E402
import perm_model as M  # noqa: E402


def features(state):
    """The permitted pre-state observations, as `stat` and `fcntl` give them."""
    pm, um, path, tree, fd = state
    return {
        "dir_owner_write": bool((pm >> 6) & 0o2),
        "dir_owner_search": bool((pm >> 6) & 0o1),
        "dir_mode": pm,
        "umask": um,
        "dest_present": path is not None,
        "dest_mode": path,
        "dest_owner_write": None if path is None else bool(path & 0o200),
        "dest_owner_read": None if path is None else bool(path & 0o400),
        "tree_child": tree != "parent",
        "child_umask": 0o077 if tree == "fork_new" else um,
        "fd_valid": fd[0] == "open",
        "fd_access": fd[1] if fd[0] == "open" else None,
        "fd_bound": bool(fd[2]) if fd[0] == "open" else False,
        "fd_refs": fd[3] if fd[0] == "open" else 0,
    }


def key_of(facts, names, derived=None):
    derived = derived or {}
    return tuple(
        sorted((name, derived[name] if name in derived else facts[name]) for name in names)
    )


def compile_dep(ops, facts):
    """Dependency-and-observability key.

    The plan is interpreted over *sets* of possible path states, so a failing
    operation leaves the pre-state in the possible set. A fact enters the key
    only when it can change a recorded observation or the final artifact state.
    That is the replacement for revision 1's pass-through proposition (B5): the
    exact pre-state mode is omitted only when neither it nor a distinguishable
    consequence reaches an observation.
    """
    presence = {"yes"} if facts["dest_present"] else {"no"}
    modes = {"pre"} if facts["dest_present"] else {"absent"}
    fd_valid = facts["fd_valid"]
    fd_bound = facts["fd_bound"]
    fd_refs = facts["fd_refs"]
    dir_ok = facts["dir_owner_write"] and facts["dir_owner_search"]
    deps = set()
    derived = {}

    def dep_created_mode(literal, mask, tag=""):
        """Depend on the emitted mode, not on the umask that produced it."""
        name = f"{tag}emitted_mode_from_{literal:04o}"
        derived[name] = M.creation_mode(literal, mask)
        deps.add(name)

    def known(value):
        return ("k", value)

    for op in ops:
        name = op[0]
        if name in ("create", "create_trunc"):
            deps.add("dest_present")
            if "yes" in presence:
                deps.add("dest_owner_write")
            if "no" in presence:
                if dir_ok:
                    deps.update({"dir_owner_write", "dir_owner_search"})
                    dep_created_mode(op[1], facts["umask"])
                    modes = set(modes) | {known(M.creation_mode(op[1], facts["umask"]))}
                    if modes >= {"pre", "absent"}:
                        modes.discard("absent")
                    presence = {"yes"}
        elif name == "create_excl":
            deps.add("dest_present")
            if "no" in presence and dir_ok:
                deps.update({"dir_owner_write", "dir_owner_search"})
                dep_created_mode(op[1], facts["umask"])
                modes = set(modes) | {known(M.creation_mode(op[1], facts["umask"]))}
                if modes >= {"pre", "absent"}:
                    modes.discard("absent")
                presence = {"yes"}
        elif name in ("open_w", "open_r"):
            deps.add("dest_present")
            deps.add("dest_owner_write" if name == "open_w" else "dest_owner_read")
        elif name == "stat":
            deps.add("dest_present")
            if "pre" in modes:
                deps.add("dest_mode")
        elif name == "chmod":
            deps.add("dest_present")
            if "yes" in presence:
                new_modes = {known(op[1])}
                if "no" in presence:
                    new_modes.add("absent")
                modes = new_modes
        elif name == "unlink":
            deps.update({"dir_owner_write", "dir_owner_search", "dest_present"})
            if dir_ok:
                presence = {"no"}
                modes = {"absent"}
                fd_bound = False
        elif name == "rename_over":
            deps.update({"dir_owner_write", "dir_owner_search", "dest_present"})
            dep_created_mode(op[1], facts["umask"])
            if dir_ok:
                presence = {"yes"}
                modes = {known(M.creation_mode(op[1], facts["umask"]))}
                fd_bound = False
        elif name == "write_fd":
            deps.add("fd_valid")
            if fd_valid:
                deps.add("fd_access")
        elif name == "fchmod_fd":
            deps.add("fd_valid")
            if fd_valid:
                deps.add("fd_bound")
                if fd_bound and "yes" in presence:
                    new_modes = {known(op[1])}
                    if "no" in presence:
                        new_modes.add("absent")
                    modes = new_modes
        elif name == "close_fd":
            deps.add("fd_valid")
            if fd_valid:
                deps.add("fd_refs")
                fd_refs -= 1
                if fd_refs == 0:
                    fd_valid = False
                    fd_bound = False
        elif name == "child_create":
            deps.add("tree_child")
            if facts["tree_child"]:
                deps.add("dest_present")
                if "yes" in presence:
                    deps.add("dest_owner_write")
                if "no" in presence and dir_ok:
                    deps.update({"dir_owner_write", "dir_owner_search"})
                    dep_created_mode(op[1], facts["child_umask"], tag="child_")
                    modes = set(modes) | {known(M.creation_mode(op[1], facts["child_umask"]))}
                    if modes >= {"pre", "absent"}:
                        modes.discard("absent")
                    presence = {"yes"}
        else:
            raise AssertionError(name)

    # The final artifact state is always observed.
    if "yes" in presence and "no" in presence:
        deps.add("dest_present")
    if "pre" in modes and presence != {"no"}:
        deps.add("dest_mode")
    return key_of(facts, deps, derived), tuple(sorted(deps))


OBS_NAMES = [
    "dir_owner_write",
    "dir_owner_search",
    "umask",
    "dest_present",
    "dest_mode",
    "tree_child",
    "child_umask",
    "fd_valid",
    "fd_access",
    "fd_bound",
    "fd_refs",
]


def compile_obs(ops, facts):
    return key_of(facts, OBS_NAMES), tuple(sorted(OBS_NAMES))

def evaluate(name, compiler, states, oracle_matrix):
    n_seq = len(M.SEQUENCES)
    per_sequence = []
    total_merged = total_accept = total_false_accept = total_false_refuse = 0
    examples = []

    for j, (seq_name, ops) in enumerate(M.SEQUENCES):
        keys = []
        sizes = []
        for s in states:
            key, names = compiler(ops, features(s))
            keys.append(key)
            sizes.append(len(names))

        by_key = defaultdict(list)
        for i, k in enumerate(keys):
            by_key[k].append(i)

        merged = comparable = accepted_safe = 0
        for members in by_key.values():
            if len(members) < 2:
                continue
            merged += M.combinations2(len(members))
            by_obs = defaultdict(list)
            for i in members:
                obs = oracle_matrix[(i, j)]
                if obs is not None:
                    by_obs[obs].append(i)
            comparable += M.combinations2(sum(len(g) for g in by_obs.values()))
            accepted_safe += sum(M.combinations2(len(g)) for g in by_obs.values())
        false_accept = comparable - accepted_safe

        if false_accept and len(examples) < 6:
            for members in by_key.values():
                if len(members) < 2:
                    continue
                first = oracle_matrix[(members[0], j)]
                for i in members[1:]:
                    if first is not None and oracle_matrix[(i, j)] not in (None, first):
                        examples.append(
                            {
                                "sequence": seq_name,
                                "a": M.describe(states[members[0]]),
                                "b": M.describe(states[i]),
                                "observations": [
                                    repr(first),
                                    repr(oracle_matrix[(i, j)]),
                                ],
                            }
                        )
                        break
                if len(examples) >= 6:
                    break

        by_obs_all = defaultdict(list)
        for i in range(len(states)):
            obs = oracle_matrix[(i, j)]
            if obs is not None:
                by_obs_all[obs].append(i)
        false_refuse = 0
        for members in by_obs_all.values():
            if len(members) < 2:
                continue
            by_key_local = defaultdict(int)
            for i in members:
                by_key_local[keys[i]] += 1
            false_refuse += M.combinations2(len(members)) - sum(
                M.combinations2(c) for c in by_key_local.values()
            )

        total_merged += merged
        total_accept += accepted_safe
        total_false_accept += false_accept
        total_false_refuse += false_refuse
        per_sequence.append(
            {
                "sequence": seq_name,
                "classes": len(by_key),
                "merged_pairs": merged,
                "comparable_pairs": comparable,
                "accepted_pairs": accepted_safe,
                "false_acceptances": false_accept,
                "false_refusals": false_refuse,
                "key_facts_min": min(sizes),
                "key_facts_max": max(sizes),
                "key_facts_mean": round(sum(sizes) / len(sizes), 2),
            }
        )

    return {
        "compiler": name,
        "per_sequence": per_sequence,
        "totals": {
            "merged_pairs": total_merged,
            "accepted_pairs": total_accept,
            "false_acceptances": total_false_accept,
            "false_refusals": total_false_refuse,
        },
        "false_acceptance_examples": examples,
    }


def controls_admitted(states, index, oracle_matrix):
    out = []
    for control in M.POSITIVE_CONTROLS:
        a, b = control["a"], control["b"]
        if a not in index or b not in index:
            out.append({"id": control["id"], "admitted": None, "reason": "state not in domain"})
            continue
        ops = M.SEQ_OPS[control["sequence"]]
        j = M.SEQ_NAMES.index(control["sequence"])
        key_a, _ = compile_dep(ops, features(a))
        key_b, _ = compile_dep(ops, features(b))
        out.append(
            {
                "id": control["id"],
                "sequence": control["sequence"],
                "admitted_by_dependency_compiler": key_a == key_b,
                "oracle_equal": oracle_matrix[(index[a], j)] == oracle_matrix[(index[b], j)],
                "key_facts": len(key_a),
            }
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="research/tj-r001/evidence")
    args = parser.parse_args()

    states = M.all_states()
    index = {s: i for i, s in enumerate(states)}
    model_matrix = M.build_matrix(states)
    independent = oracle.matrix(states)

    disagreements = []
    for key, value in model_matrix.items():
        if independent[key] != value:
            disagreements.append(
                {
                    "state": M.describe(states[key[0]]),
                    "sequence": M.SEQ_NAMES[key[1]],
                    "model": None if value is None else repr(value),
                    "oracle": None if independent[key] is None else repr(independent[key]),
                }
            )

    obs_result = evaluate("C_obs_prestate_identity", compile_obs, states, independent)
    dep_result = evaluate("C_dep_dependency_rule", compile_dep, states, independent)
    controls = controls_admitted(states, index, independent)

    document = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/contract_compiler.py",
        "states": len(states),
        "sequences": len(M.SEQUENCES),
        "evaluations": len(model_matrix),
        "oracle_check": {
            "evaluations": len(model_matrix),
            "disagreements": len(disagreements),
            "examples": disagreements[:8],
        },
        "compilers": [obs_result, dep_result],
        "totals": dep_result["totals"],
        "obs_totals": obs_result["totals"],
        "controls": controls,
        "claims": {
            "computed_from_recorded_evidence_only": True,
            "minimality_claimed": False,
            "pr79_architecture_validated": False,
            "note": (
                "The compiler keys come from recorded pre-state observations and the recorded "
                "operation list, and are checked against an independently written oracle. No "
                "claim is made that the dependency rule is minimal, that PR #79's architecture "
                "is validated, or that production correctness follows."
            ),
        },
    }

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "compiler_evidence.json"), "w", encoding="utf-8") as fh:
        json.dump(document, fh, indent=2)
        fh.write("\n")

    print(
        json.dumps(
            {
                "states": len(states),
                "sequences": len(M.SEQUENCES),
                "oracle_disagreements": len(disagreements),
                "C_obs": obs_result["totals"],
                "C_dep": dep_result["totals"],
                "controls_admitted": [
                    c["id"] for c in controls if c.get("admitted_by_dependency_compiler")
                ],
            },
            indent=2,
        )
    )
    ok = len(disagreements) == 0 and dep_result["totals"]["false_acceptances"] == 0
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
