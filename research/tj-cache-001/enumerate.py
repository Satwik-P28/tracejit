#!/usr/bin/env python3
"""TJ-CACHE-001 frozen enumerator.

Deterministic. Standard library only. No randomness, no network, no external data.

Frozen with PROTOCOL.md before the first enumerated run. Every rule in this file is a
decision rule of the protocol: the comparator set, the canonical reference string, the
search order, the caps and the tie-breaks. Changing any of them is an amendment to
PROTOCOL.md §10, not an edit.

Run:  python3 research/tj-cache-001/enumerate.py --out research/tj-cache-001/evidence
"""

import argparse
import hashlib
import itertools
import json
import os
import sys

VERSION = "1.0.0"

# ----------------------------------------------------------------------------------
# instance = (n, preds, c, h, m, s, B, W)
# preds: tuple of tuples, edges only from a lower id to a higher id (so id order is a
# topological order); c/h/m/s: tuples of ints; W: tuple of target ids.
# ----------------------------------------------------------------------------------


def closure(preds, r):
    seen = set()
    stack = [r]
    while stack:
        v = stack.pop()
        if v in seen:
            continue
        seen.add(v)
        stack.extend(preds[v])
    return seen


def closure_sorted(preds, r):
    return sorted(closure(preds, r))


def query_cost(preds, S, r, c, h):
    """E(r,S): exact, by the recursion of MODEL.md Lemma 1, in topological id order."""
    f = {}
    for v in closure_sorted(preds, r):
        if v in S:
            f[v] = h[v]
        else:
            f[v] = c[v] + sum(f[p] for p in preds[v])
    return f[r]


def total_cost(inst, S):
    n, preds, c, h, m, s, B, W = inst
    return sum(query_cost(preds, S, r, c, h) for r in W) + sum(m[v] for v in S)


def admissible(inst, S):
    n, preds, c, h, m, s, B, W = inst
    return sum(s[v] for v in S) <= B


def subsets(n):
    for mask in range(1 << n):
        yield frozenset(i for i in range(n) if mask >> i & 1)


def optimum(inst):
    """Exact OPT over every admissible set, plus every set attaining it."""
    best = None
    sets = []
    for S in subsets(inst[0]):
        if not admissible(inst, S):
            continue
        v = total_cost(inst, S)
        if best is None or v < best:
            best = v
            sets = [S]
        elif v == best:
            sets.append(S)
    return best, sets


# ----------------------------------------------------------------------------------
# canonical reference string: for each query in order, the closure of its target in
# increasing id order (id order is topological). This string does not depend on S.
# ----------------------------------------------------------------------------------


def reference_string(inst):
    n, preds, c, h, m, s, B, W = inst
    refs = []
    for r in W:
        refs.extend(closure_sorted(preds, r))
    return refs


def sizes_sum(resident, s):
    return sum(s[u] for u in resident)


def lru_set(inst):
    n, preds, c, h, m, s, B, W = inst
    resident = []  # least recent first
    for v in reference_string(inst):
        if v in resident:
            resident.remove(v)
            resident.append(v)
            continue
        if s[v] > B:
            continue
        while resident and sizes_sum(resident, s) + s[v] > B:
            resident.pop(0)
        if sizes_sum(resident, s) + s[v] <= B:
            resident.append(v)
    return frozenset(resident)


def _next_use(positions, u, i):
    lst = positions.get(u, ())
    for p in lst:
        if p > i:
            return p
    return float("inf")


def belady_set(inst):
    n, preds, c, h, m, s, B, W = inst
    refs = reference_string(inst)
    positions = {}
    for i, v in enumerate(refs):
        positions.setdefault(v, []).append(i)
    resident = []
    for i, v in enumerate(refs):
        if v in resident:
            continue
        if s[v] > B:
            continue
        while resident and sizes_sum(resident, s) + s[v] > B:
            # farthest next use; tie: larger size; tie: lower id
            victim = None
            victim_key = None
            for u in resident:
                key = (_next_use(positions, u, i), s[u], -u)
                if victim_key is None or key > victim_key:
                    victim_key = key
                    victim = u
            resident.remove(victim)
        if sizes_sum(resident, s) + s[v] <= B:
            resident.append(v)
    return frozenset(resident)


def uses_vector(inst):
    n, preds, c, h, m, s, B, W = inst
    uses = [0] * n
    for r in W:
        for v in closure(preds, r):
            uses[v] += 1
    return uses


def item_value(inst):
    """u(v) = (c(v) - h(v)) * uses(v) - m(v): the independent (set-free) saving."""
    n, preds, c, h, m, s, B, W = inst
    uses = uses_vector(inst)
    return [(c[v] - h[v]) * uses[v] - m[v] for v in range(n)]


def density_set(inst):
    n, preds, c, h, m, s, B, W = inst
    u = item_value(inst)
    order = sorted(
        [v for v in range(n) if u[v] > 0 and s[v] <= B],
        key=lambda v: (-(u[v] / s[v]), s[v], v),
    )
    S = set()
    for v in order:
        if sum(s[x] for x in S) + s[v] <= B:
            S.add(v)
    return frozenset(S)


def knapsack_set(inst):
    """Exact 0/1 knapsack on u(v) with sizes s(v). Deterministic tie-break."""
    n, preds, c, h, m, s, B, W = inst
    u = item_value(inst)
    items = [v for v in range(n) if u[v] > 0 and s[v] <= B]
    # dp[b] = (value, count, tuple) best for budget b
    dp = [(0, 0, ())] * (B + 1)
    for v in items:  # ascending id
        sv, uv = s[v], u[v]
        new = list(dp)
        for b in range(sv, B + 1):
            prev = dp[b - sv]
            cand = (prev[0] + uv, prev[1] + 1, prev[2] + (v,))
            cur = new[b]
            if cand[0] > cur[0] or (cand[0] == cur[0] and cand[1] < cur[1]):
                new[b] = cand
        dp = new
    best = dp[B]
    return frozenset(best[2])


def roots_set(inst):
    n, preds, c, h, m, s, B, W = inst
    order = sorted(set(W), key=lambda v: (s[v], v))
    S = set()
    for v in order:
        if sum(s[x] for x in S) + s[v] <= B:
            S.add(v)
    return frozenset(S)


def all_set(inst):
    n, preds, c, h, m, s, B, W = inst
    order = sorted(range(n), key=lambda v: (s[v], v))
    S = set()
    for v in order:
        if sum(s[x] for x in S) + s[v] <= B:
            S.add(v)
    return frozenset(S)


COMPARATORS = [
    ("never", lambda inst: frozenset()),
    ("all", all_set),
    ("roots", roots_set),
    ("lru", lru_set),
    ("belady", belady_set),
    ("density", density_set),
    ("knapsack", knapsack_set),
]
COMPARATOR_NAMES = [name for name, _ in COMPARATORS]


def comparator_costs(inst):
    out = {}
    for name, fn in COMPARATORS:
        S = fn(inst)
        assert admissible(inst, S), (name, S)
        out[name] = total_cost(inst, S)
    return out


# ----------------------------------------------------------------------------------
# search space (frozen in PROTOCOL.md §5)
# ----------------------------------------------------------------------------------


def topologies(n, n_edges):
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
    for combo in itertools.combinations(pairs, n_edges):
        preds = [[] for _ in range(n)]
        for i, j in combo:
            preds[j].append(i)
        yield tuple(tuple(sorted(p)) for p in preds)


def param_tuples(n, cmax):
    """(c, h, m) with 1 <= c <= cmax, 0 <= h <= c, 0 <= m <= 1."""
    per_node = []
    for v in range(n):
        opts = []
        for cv in range(1, cmax + 1):
            for hv in range(0, cv + 1):
                for mv in (0, 1):
                    opts.append((cv, hv, mv))
        per_node.append(opts)
    for combo in itertools.product(*per_node):
        yield (
            tuple(t[0] for t in combo),
            tuple(t[1] for t in combo),
            tuple(t[2] for t in combo),
        )


def workloads(n, T):
    for W in itertools.product(range(n), repeat=T):
        yield W


def instance_key(inst):
    n, preds, c, h, m, s, B, W = inst
    return (n, sum(len(p) for p in preds), B, len(W), c, h, m, preds, W)


def covers_all(inst):
    n, preds, c, h, m, s, B, W = inst
    seen = set()
    for r in W:
        seen |= closure(preds, r)
    return len(seen) == n


def search(name, n, n_edges_values, B_values, T_values, cmax, cap):
    """Lexicographic search: first instance on which every comparator is strictly worse."""
    examined = 0
    found = None
    order = 0
    for n_edges in n_edges_values:
        for tops in topologies(n, n_edges):
            for B in B_values:
                for T in T_values:
                    for c, h, m in param_tuples(n, cmax):
                        s = tuple(1 for _ in range(n))
                        for W in workloads(n, T):
                            inst = (n, tops, c, h, m, s, B, W)
                            if not covers_all(inst):
                                continue
                            examined += 1
                            if found is None:
                                order += 1
                                opt, sets = optimum(inst)
                                cc = comparator_costs(inst)
                                if all(cc[k] > opt for k in COMPARATOR_NAMES):
                                    found = (inst, opt, sets, cc, order)
                            if examined >= cap:
                                return {
                                    "stage": name,
                                    "cap": cap,
                                    "examined": examined,
                                    "exhausted": False,
                                    "found": found,
                                }
    return {
        "stage": name,
        "cap": cap,
        "examined": examined,
        "exhausted": True,
        "found": found,
    }


def instance_record(inst, opt, sets, cc, order):
    n, preds, c, h, m, s, B, W = inst
    u = item_value(inst)
    best_comp = min(cc.values())
    best_name = [k for k in COMPARATOR_NAMES if cc[k] == best_comp]
    return {
        "order_index": order,
        "n": n,
        "edges": [list(p) for p in preds],
        "c": list(c),
        "h": list(h),
        "m": list(m),
        "s": list(s),
        "B": B,
        "W": list(W),
        "uses": uses_vector(inst),
        "u_independent": u,
        "opt": opt,
        "opt_sets": [sorted(S) for S in sets],
        "opt_sets_count": len(sets),
        "comparator_cost": cc,
        "comparator_set": {name: sorted(fn(inst)) for name, fn in COMPARATORS},
        "best_comparator": best_name,
        "best_comparator_cost": best_comp,
        "ratio_best_comparator_over_opt": (best_comp / opt) if opt else None,
        "no_store_cost": total_cost(inst, frozenset()),
        "ratio_no_store_over_opt": (total_cost(inst, frozenset()) / opt) if opt else None,
        "every_comparator_loses": all(cc[k] > opt for k in COMPARATOR_NAMES),
        "unique_opt": len(sets) == 1,
        "opt_contains_zero_value_node": any(u[v] <= 0 for S in sets for v in S),
        "key": [n, sum(len(p) for p in preds), B, len(W),
                list(c), list(h), list(m),
                [list(p) for p in preds], list(W)],
    }


# ----------------------------------------------------------------------------------
# census and structural probes
# ----------------------------------------------------------------------------------


def census(n, max_edges, B_values, T_values, cmax, cap):
    """On the first `cap` covered instances: who attains OPT, and is the saving submodular?

    Submodularity of g(S) = C(empty) - C(S) is equivalent to decreasing marginal gains:
    for S subset of T and v not in T,  C(S) - C(S+v) >= C(T) - C(T+v).
    """
    examined = 0
    hit = {k: 0 for k in COMPARATOR_NAMES}
    ties = {k: 0 for k in COMPARATOR_NAMES}
    submod_violations = 0
    submod_checked = 0
    first_violation = None
    for n_edges in range(0, max_edges + 1):
        for tops in topologies(n, n_edges):
            for B in B_values:
                for T in T_values:
                    for c, h, m in param_tuples(n, cmax):
                        s = tuple(1 for _ in range(n))
                        for W in workloads(n, T):
                            inst = (n, tops, c, h, m, s, B, W)
                            if not covers_all(inst):
                                continue
                            examined += 1
                            costs = {}
                            for S in subsets(n):
                                if admissible(inst, S):
                                    costs[S] = total_cost(inst, S)
                            opt = min(costs.values())
                            for k, fn in COMPARATORS:
                                S = fn(inst)
                                if costs[S] == opt:
                                    hit[k] += 1
                                if costs[S] <= opt:
                                    ties[k] += 1
                            # submodularity probe on this instance
                            for S in costs:
                                for T2 in costs:
                                    if not (S < T2):
                                        continue
                                    for v in range(n):
                                        if v in T2:
                                            continue
                                        Sv, Tv = S | {v}, T2 | {v}
                                        if Sv not in costs or Tv not in costs:
                                            continue
                                        submod_checked += 1
                                        if costs[S] - costs[Sv] < costs[T2] - costs[Tv]:
                                            submod_violations += 1
                                            if first_violation is None:
                                                first_violation = {
                                                    "inst": instance_summary(inst),
                                                    "S": sorted(S), "T": sorted(T2),
                                                    "v": v,
                                                    "marg_S": costs[S] - costs[Sv],
                                                    "marg_T": costs[T2] - costs[Tv],
                                                }
                            if examined >= cap:
                                return {
                                    "examined": examined,
                                    "exhausted": False,
                                    "attains_opt": hit,
                                    "attains_opt_fraction": {k: hit[k] / examined for k in hit},
                                    "submod_checks": submod_checked,
                                    "submod_violations": submod_violations,
                                    "first_submod_violation": first_violation,
                                }
    return {
        "examined": examined,
        "exhausted": True,
        "attains_opt": hit,
        "attains_opt_fraction": {k: hit[k] / examined for k in hit},
        "submod_checks": submod_checked,
        "submod_violations": submod_violations,
        "first_submod_violation": first_violation,
    }


def instance_summary(inst):
    n, preds, c, h, m, s, B, W = inst
    return {"n": n, "edges": [list(p) for p in preds], "c": list(c), "h": list(h),
            "m": list(m), "s": list(s), "B": B, "W": list(W)}


# ----------------------------------------------------------------------------------
# family F(k,T): leaves l_1..l_k, root r; all c = h = 1, s = 1, m = 0, B = 1; r repeated T
# ----------------------------------------------------------------------------------


def family(k, T):
    n = k + 1
    root = n - 1
    preds = [() for _ in range(n)]
    preds[root] = tuple(range(k))
    c = tuple([1] * n)
    h = tuple([1] * n)
    m = tuple([0] * n)
    s = tuple([1] * n)
    B = 1
    W = tuple([root] * T)
    return (n, tuple(preds), c, h, m, s, B, W)


def family_table(kmax, tmax):
    rows = []
    for k in range(1, kmax + 1):
        for T in range(1, tmax + 1):
            inst = family(k, T)
            opt, sets = optimum(inst)
            cc = comparator_costs(inst)
            best = min(cc.values())
            rows.append({
                "k": k, "T": T,
                "opt": opt,
                "no_store": total_cost(inst, frozenset()),
                "best_comparator_cost": best,
                "ratio_best_over_opt": best / opt,
                "opt_sets": [sorted(S) for S in sets],
                "u_independent": item_value(inst),
                "comparator_cost": cc,
                "closed_form_opt": k + T,          # (k+1) + (T-1) * h(root) = k + T with h=1
                "closed_form_no_store": T * (k + 1),
            })
    return rows


# ----------------------------------------------------------------------------------
# main
# ----------------------------------------------------------------------------------


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/tj-cache-001/evidence")
    ap.add_argument("--stage", default="all", choices=["all", "search", "census", "family"])
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    result = {
        "study": "TJ-CACHE-001",
        "enumerator_version": VERSION,
        "enumerator_sha256": sha256(os.path.abspath(__file__)),
        "python": sys.version.split()[0],
        "comparators": COMPARATOR_NAMES,
    }

    if args.stage in ("all", "search"):
        # Stage 3 (n = 3) and Stage 4 (n = 4). Caps are frozen in PROTOCOL.md §5.
        s3 = search("stage3-n3", 3, [1, 2, 3], [1, 2, 3], [2, 3], 3, 2000000)
        s4 = None
        if s3["found"] is None:
            s4 = search("stage4-n4", 4, [1, 2, 3], [1, 2], [2], 3, 3000000)
        result["stage3"] = {
            "cap": s3["cap"], "examined": s3["examined"], "exhausted": s3["exhausted"],
            "found": instance_record(*s3["found"]) if s3["found"] else None,
        }
        if s4 is not None:
            result["stage4"] = {
                "cap": s4["cap"], "examined": s4["examined"], "exhausted": s4["exhausted"],
                "found": instance_record(*s4["found"]) if s4["found"] else None,
            }

    if args.stage in ("all", "census"):
        result["census"] = census(3, 3, [1, 2, 3], [2, 3], 3, 200000)

    if args.stage in ("all", "family"):
        result["family"] = family_table(8, 8)

    path = os.path.join(args.out, "results.json")
    with open(path, "w") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: (v if k not in ("family",) else f"{len(v)} rows")
                      for k, v in result.items()}, indent=2)[:4000])
    print("wrote", path)


if __name__ == "__main__":
    main()
