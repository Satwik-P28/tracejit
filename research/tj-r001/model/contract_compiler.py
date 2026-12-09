#!/usr/bin/env python3
"""Reference contract compiler, revision 3 (review findings R2-B2, R2-B4, R2-B6).

The compiler sees only two inputs per invocation:

1. the recorded operation list of the invocation, and
2. the *permitted pre-state observations*: `stat` of the parent and of the
   destination, the inherited umask, the process tree shape, and the inherited
   descriptors' slot validity, access mode and inode binding.

It never reads the observation matrix. It emits a key built only from the facts
the recorded operation list can reach, resolved with the recorded values. The
result is evaluated against `oracle_model.py`, which recomputes every
observation independently.

Descriptor slots are per slot (R2-B2): every operation names one slot, so a key
needs that slot's validity and, for a write, its access mode. No reference
count is needed, because closing one slot does not change another slot's
validity. The compiler never emits a key that depends on a slot the operation
cannot reach, which is why the revision-2 reference-count fact is gone.

Merged pairs and oracle-confirmed accepted pairs are reported separately
(R2-B6): a merged pair can be refused by the oracle, and `merged - accepted`
counts exactly those pairs.

Usage:  python3 research/tj-r001/model/contract_compiler.py --out DIR
Exit status is non-zero on any oracle disagreement or false acceptance.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import oracle_model as oracle  # noqa: E402
import perm_model as M  # noqa: E402


def features(state):
    """The permitted pre-state observations, as `stat`/`fcntl` give them."""
    pm, um, path, tree, fd = state
    s1, s2, ofd = fd

    def slot(value):
        if value != M.SLOT_OPEN or ofd is None:
            return (False, None, False)
        return (True, ofd[0], ofd[1])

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
        "fd1": slot(s1),
        "fd2": slot(s2),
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
    """
    presence = {"yes"} if facts["dest_present"] else {"no"}
    modes = {"pre"} if facts["dest_present"] else {"absent"}
    slots = [facts["fd1"], facts["fd2"]]
    dir_ok = facts["dir_owner_write"] and facts["dir_owner_search"]
    deps = set()
    derived = {}

    def dep_created_mode(literal, mask, tag=""):
        name = f"{tag}emitted_mode_from_{literal:04o}"
        derived[name] = M.creation_mode(literal, mask)
        deps.add(name)

    def known(value):
        return ("k", value)

    def unbind():
        slots[:] = [(v, a, False) if v else (v, a, b) for (v, a, b) in slots]

    # A slot fact is named by the operation occurrence that reads it: the same
    # fact has different values before and after a close, so a shared name would
    # let a later step overwrite an earlier step's value.
    step_no = 0

    def dep_slot(i, *fields):
        valid, access, bound = slots[i]
        values = {"valid": valid, "access": access, "bound": bound}
        for field in fields:
            name = f"fd{i + 1}_{field}@{step_no}"
            derived[name] = values[field]
            deps.add(name)

    for step_no, op in enumerate(ops):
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
                unbind()
        elif name == "rename_over":
            deps.update({"dir_owner_write", "dir_owner_search", "dest_present"})
            dep_created_mode(op[1], facts["umask"])
            if dir_ok:
                presence = {"yes"}
                modes = {known(M.creation_mode(op[1], facts["umask"]))}
                unbind()
        elif name == "write_fd":
            i = op[1]
            valid, _access, _bound = slots[i]
            dep_slot(i, "valid")
            if valid:
                dep_slot(i, "access")
        elif name == "fchmod_fd":
            i = op[2]
            valid, _access, bound = slots[i]
            dep_slot(i, "valid")
            if valid:
                dep_slot(i, "bound")
                if bound and "yes" in presence:
                    new_modes = {known(op[1])}
                    if "no" in presence:
                        new_modes.add("absent")
                    modes = new_modes
        elif name == "close_fd":
            i = op[1]
            valid = slots[i][0]
            dep_slot(i, "valid")
            if valid:
                slots[i] = (False, None, False)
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
    "fd1",
    "fd2",
]


def compile_obs(ops, facts):
    return key_of(facts, OBS_NAMES), tuple(sorted(OBS_NAMES))


def evaluate(name, compiler, states, ext_matrix):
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

        merged = 0
        accepted = 0
        for members in by_key.values():
            if len(members) < 2:
                continue
            merged += M.combinations2(len(members))
            counts = Counter(ext_matrix[(i, j)] for i in members)
            accepted += sum(M.combinations2(c) for c in counts.values())
        false_accept = merged - accepted

        if false_accept and len(examples) < 6:
            for members in by_key.values():
                if len(members) < 2:
                    continue
                first = ext_matrix[(members[0], j)]
                for i in members[1:]:
                    if ext_matrix[(i, j)] != first:
                        examples.append(
                            {
                                "sequence": seq_name,
                                "a": M.describe(states[members[0]]),
                                "b": M.describe(states[i]),
                                "observations": [
                                    repr(first),
                                    repr(ext_matrix[(i, j)]),
                                ],
                            }
                        )
                        break
                if len(examples) >= 6:
                    break

        by_obs = defaultdict(list)
        for i in range(len(states)):
            by_obs[ext_matrix[(i, j)]].append(i)
        false_refuse = 0
        for members in by_obs.values():
            if len(members) < 2:
                continue
            by_key_local = Counter(keys[i] for i in members)
            false_refuse += M.combinations2(len(members)) - sum(
                M.combinations2(c) for c in by_key_local.values()
            )

        total_merged += merged
        total_accept += accepted
        total_false_accept += false_accept
        total_false_refuse += false_refuse
        per_sequence.append(
            {
                "sequence": seq_name,
                "classes": len(by_key),
                "merged_pairs": merged,
                "accepted_pairs": accepted,
                "merged_minus_accepted": merged - accepted,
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
            "merged_minus_accepted": total_merged - total_accept,
            "false_acceptances": total_false_accept,
            "false_refusals": total_false_refuse,
        },
        "false_acceptance_examples": examples,
    }


def controls_admitted(states, index, ext_matrix):
    out = []
    for control in M.POSITIVE_CONTROLS + M.COUNTEREXAMPLE_CONTROLS:
        a, b = control["a"], control["b"]
        kind = "counterexample" if control in M.COUNTEREXAMPLE_CONTROLS else "positive"
        if a not in index or b not in index:
            out.append({"id": control["id"], "kind": kind, "admitted": None,
                        "reason": "state not in domain"})
            continue
        ops = M.SEQ_OPS[control["sequence"]]
        j = M.SEQ_NAMES.index(control["sequence"])
        key_a, _ = compile_dep(ops, features(a))
        key_b, _ = compile_dep(ops, features(b))
        observed_differ = ext_matrix[(index[a], j)] != ext_matrix[(index[b], j)]
        out.append(
            {
                "id": control["id"],
                "kind": kind,
                "sequence": control["sequence"],
                "admitted_by_dependency_compiler": key_a == key_b,
                "observed_differ": observed_differ,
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
    ext_matrix = {
        key: (M.INAPPLICABLE if value is None else value) for key, value in independent.items()
    }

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

    obs_result = evaluate("C_obs_prestate_identity", compile_obs, states, ext_matrix)
    dep_result = evaluate("C_dep_dependency_rule", compile_dep, states, ext_matrix)
    controls = controls_admitted(states, index, ext_matrix)

    source_sha = M.model_source_digest()
    analysis_sha = M.analysis_digest(states)
    evaluations = len(states) * len(M.SEQUENCES)

    document = {
        "study": "TJ-R001",
        "generated_by": "research/tj-r001/model/contract_compiler.py",
        "model_version": M.MODEL_VERSION,
        "model_source_sha256": source_sha,
        "analysis_digest": analysis_sha,
        "states": len(states),
        "sequences": len(M.SEQUENCES),
        "evaluations": evaluations,
        "coverage": {
            "states_enumerated": len(states),
            "sequences_declared": len(M.SEQUENCES),
            "evaluations_expected": evaluations,
            "evaluations_performed": len(independent),
            "sequences_covered": [r["sequence"] for r in dep_result["per_sequence"]],
            "complete": len(independent) == evaluations == len(model_matrix),
        },
        "oracle_check": {
            "evaluations": len(model_matrix),
            "disagreements": len(disagreements),
            "examples": disagreements[:8],
            "oracle_implementation": "research/tj-r001/model/oracle_model.py",
        },
        "compilers": [obs_result, dep_result],
        "totals": dep_result["totals"],
        "obs_totals": obs_result["totals"],
        "controls": controls,
        "claims": {
            "computed_from_recorded_evidence_only": True,
            "minimality_claimed": False,
            "pr79_architecture_validated": False,
            "merged_is_not_accepted": True,
            "note": (
                "Merged pairs are pairs the key treats as interchangeable. Accepted pairs are "
                "those the independent oracle confirms sound. The difference is counted in "
                "merged_minus_accepted. No claim is made that the dependency rule is minimal, "
                "that PR #79's architecture is validated, or that production correctness follows."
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
                "model_version": M.MODEL_VERSION,
                "states": len(states),
                "sequences": len(M.SEQUENCES),
                "evaluations": evaluations,
                "oracle_disagreements": len(disagreements),
                "C_obs": obs_result["totals"],
                "C_dep": dep_result["totals"],
                "controls_admitted": [
                    c["id"] for c in controls if c.get("admitted_by_dependency_compiler")
                ],
                "counterexamples_refused": [
                    c["id"] for c in controls
                    if c["kind"] == "counterexample"
                    and c.get("admitted_by_dependency_compiler") is False
                ],
            },
            indent=2,
        )
    )
    ok = (
        len(disagreements) == 0
        and dep_result["totals"]["false_acceptances"] == 0
        and document["coverage"]["complete"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
