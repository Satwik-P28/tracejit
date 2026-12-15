#!/usr/bin/env python3
"""TJ-CACHE-001 amendment A-1 enumerator: strict separating instance.

Frozen with PROTOCOL.md §11 A-1 BEFORE this file is run. It does not edit the frozen
enumerator; it imports its comparator definitions, its cost function and its search order,
so no rule can drift between the primary run and this one.

Why this exists (stated before the run): the primary search minimises the frozen
lexicographic key, so the first separating instance it found is decided by a *tie* in the
independent value u(v). That does not exhibit H1 (no node of the optimal set has u <= 0),
and a tie can be broken either way. This search adds four predicates, fixed here:

  P1 every comparator of PROTOCOL.md §4 costs strictly more than OPT;
  P2 the optimal set is unique;
  P3 the optimal set contains a node v with u(v) <= 0 (H1 as frozen);
  P4 the independent value of the exact per-item knapsack set is STRICTLY larger than the
     independent value of the optimal set, so every exact maximiser of u picks a set with
     strictly better per-item score and still loses.

P4 is what makes the witness independent of any tie-break rule.

Run: python3 research/tj-cache-001/enumerate_strict.py --out research/tj-cache-001/evidence
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import enumerate as base  # noqa: E402  (frozen definitions, imported not copied)

VERSION = "1.0.0"


def u_sum(inst, S):
    u = base.item_value(inst)
    return sum(u[v] for v in S)


def check(inst):
    opt, sets = base.optimum(inst)
    if len(sets) != 1:
        return None
    Sopt = sets[0]
    u = base.item_value(inst)
    if not any(u[v] <= 0 for v in Sopt):
        return None
    cc = base.comparator_costs(inst)
    if not all(cc[k] > opt for k in base.COMPARATOR_NAMES):
        return None
    Sk = base.knapsack_set(inst)
    if u_sum(inst, Sk) <= u_sum(inst, Sopt):
        return None
    return opt, Sopt, cc, Sk, u


def search(n, edges_values, B_values, T_values, cmax, cap):
    examined = 0
    for n_edges in edges_values:
        for tops in base.topologies(n, n_edges):
            for B in B_values:
                for T in T_values:
                    for c, h, m in base.param_tuples(n, cmax):
                        s = tuple([1] * n)
                        for W in base.workloads(n, T):
                            inst = (n, tops, c, h, m, s, B, W)
                            if not base.covers_all(inst):
                                continue
                            if examined >= cap:
                                return {"examined": examined, "cap": cap,
                                        "exhausted": False, "found": None}
                            examined += 1
                            got = check(inst)
                            if got is not None:
                                return {"examined": examined, "cap": cap,
                                        "exhausted": True, "found": (inst,) + got}
    return {"examined": examined, "cap": cap, "exhausted": True, "found": None}


def record(inst, opt, Sopt, cc, Sk, u):
    n, preds, c, h, m, s, B, W = inst
    rows = []
    for S in base.subsets(n):
        if not base.admissible(inst, S):
            continue
        rows.append({"S": sorted(S), "cost": base.total_cost(inst, S),
                     "u_independent_sum": u_sum(inst, S)})
    rows.sort(key=lambda r: (r["cost"], r["S"]))
    return {
        "n": n,
        "edges": [list(p) for p in preds],
        "c": list(c), "h": list(h), "m": list(m), "s": list(s),
        "B": B, "W": list(W),
        "uses": base.uses_vector(inst),
        "u_independent": u,
        "opt": opt,
        "unique_opt_set": sorted(Sopt),
        "opt_contains_zero_value_node": [v for v in Sopt if u[v] <= 0],
        "comparator_cost": cc,
        "comparator_set": {name: sorted(fn(inst)) for name, fn in base.COMPARATORS},
        "best_comparator": min(cc.values()),
        "best_comparator_names": [k for k in base.COMPARATOR_NAMES if cc[k] == min(cc.values())],
        "ratio_best_comparator_over_opt": min(cc.values()) / opt,
        "no_store_cost": base.total_cost(inst, frozenset()),
        "ratio_no_store_over_opt": base.total_cost(inst, frozenset()) / opt,
        "knapsack_set": sorted(Sk),
        "u_of_opt": u_sum(inst, Sopt),
        "u_of_knapsack": u_sum(inst, Sk),
        "all_admissible_sets": rows,
        "every_comparator_loses": all(cc[k] > opt for k in base.COMPARATOR_NAMES),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/tj-cache-001/evidence")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    out = {"study": "TJ-CACHE-001", "amendment": "A-1",
           "script_version": VERSION,
           "script_sha256": base.sha256(os.path.abspath(__file__)),
           "enumerator_sha256": base.sha256(
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "enumerate.py")),
           "comparators": base.COMPARATOR_NAMES}

    s3 = search(3, [1, 2, 3], [1, 2, 3], [2, 3], 3, 2000000)
    out["stage3"] = {"cap": s3["cap"], "examined": s3["examined"],
                     "exhausted": s3["exhausted"],
                     "found": record(*s3["found"]) if s3["found"] else None}
    if s3["found"] is None:
        s4 = search(4, [1, 2, 3], [1, 2], [2], 3, 3000000)
        out["stage4"] = {"cap": s4["cap"], "examined": s4["examined"],
                         "exhausted": s4["exhausted"],
                         "found": record(*s4["found"]) if s4["found"] else None}

    path = os.path.join(args.out, "results-strict.json")
    with open(path, "w") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps(out, indent=2, sort_keys=True)[:6000])
    print("wrote", path)


if __name__ == "__main__":
    main()
