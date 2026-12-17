#!/usr/bin/env python3
"""TJ-CACHE-001 amendment A-2: the charged-fill model, the declared key order, a stratified census.

Frozen with PROTOCOL.md §11 A-2 and MODEL.md revision 2 BEFORE this file is run. It does not
edit the frozen enumerator; it is a separate implementation because the objective changed.
Its comparators restate PROTOCOL.md §4 with one change that the charged model forces: the
per-item value nets out the node's own compute, u'(v) = (c(v)-h(v))*uses(v) - c(v) - m(v).
Charging the fill to the objective and not to the baseline's own estimate would make the
separation an artefact of the accounting, so both sides use u'.

Deterministic, standard library only, no network. Reads the two committed v1 evidence files
to report what the charged model does to their witnesses, and re-checks that this
implementation reproduces the committed v1 costs for them.

Run: python3 research/tj-cache-001/enumerate_charged.py --out research/tj-cache-001/evidence
"""

import argparse
import hashlib
import itertools
import json
import os
import sys

VERSION = "1.0.0"

# ------------------------------------------------------------------------------------------
# cost under MODEL.md revision 2 (charged) and revision 1 (pre-populated, "v1")
# ------------------------------------------------------------------------------------------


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


def query_cost(preds, S, r, c, h):
    f = {}
    for v in sorted(closure(preds, r)):
        if v in S:
            f[v] = h[v]
        else:
            f[v] = c[v] + sum(f[p] for p in preds[v])
    return f[r]


def fill_cost(preds, S, c):
    """Every node of closure(S) is computed once by the fill pass."""
    if not S:
        return 0
    seen = set()
    for v in S:
        seen |= closure(preds, v)
    return sum(c[v] for v in seen)


def total(inst, S, charged=True):
    n, preds, c, h, m, s, B, W = inst
    t = sum(query_cost(preds, S, r, c, h) for r in W) + sum(m[v] for v in S)
    if charged:
        t += fill_cost(preds, S, c)
    return t


def admissible(inst, S):
    n, preds, c, h, m, s, B, W = inst
    return sum(s[v] for v in S) <= B


def subsets(n):
    for mask in range(1 << n):
        yield frozenset(i for i in range(n) if mask >> i & 1)


def optimum(inst, charged=True):
    best = None
    sets = []
    for S in subsets(inst[0]):
        if not admissible(inst, S):
            continue
        v = total(inst, S, charged)
        if best is None or v < best:
            best, sets = v, [S]
        elif v == best:
            sets.append(S)
    return best, sets


def admissible_costs(inst, charged=True):
    return {S: total(inst, S, charged) for S in subsets(inst[0]) if admissible(inst, S)}


# ------------------------------------------------------------------------------------------
# comparators (PROTOCOL.md §4) with the charged per-item value
# ------------------------------------------------------------------------------------------


def reference_string(inst):
    n, preds, c, h, m, s, B, W = inst
    refs = []
    for r in W:
        refs.extend(sorted(closure(preds, r)))
    return refs


def lru_set(inst):
    n, preds, c, h, m, s, B, W = inst
    resident = []
    for v in reference_string(inst):
        if v in resident:
            resident.remove(v)
            resident.append(v)
            continue
        if s[v] > B:
            continue
        while resident and sum(s[u] for u in resident) + s[v] > B:
            resident.pop(0)
        if sum(s[u] for u in resident) + s[v] <= B:
            resident.append(v)
    return frozenset(resident)


def _next_use(positions, u, i):
    for p in positions.get(u, ()):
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
        while resident and sum(s[u] for u in resident) + s[v] > B:
            victim, vkey = None, None
            for u in resident:
                key = (_next_use(positions, u, i), s[u], -u)
                if vkey is None or key > vkey:
                    victim, vkey = u, key
            resident.remove(victim)
        if sum(s[u] for u in resident) + s[v] <= B:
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
    """u'(v) = (c(v)-h(v))*uses(v) - c(v) - m(v): charged per-item value."""
    n, preds, c, h, m, s, B, W = inst
    uses = uses_vector(inst)
    return [(c[v] - h[v]) * uses[v] - c[v] - m[v] for v in range(n)]


def density_set(inst):
    n, preds, c, h, m, s, B, W = inst
    u = item_value(inst)
    order = sorted([v for v in range(n) if u[v] > 0 and s[v] <= B],
                   key=lambda v: (-(u[v] / s[v]), s[v], v))
    S = set()
    for v in order:
        if sum(s[x] for x in S) + s[v] <= B:
            S.add(v)
    return frozenset(S)


def knapsack_set(inst):
    n, preds, c, h, m, s, B, W = inst
    u = item_value(inst)
    items = [v for v in range(n) if u[v] > 0 and s[v] <= B]
    dp = [(0, 0, ())] * (B + 1)
    for v in items:
        sv, uv = s[v], u[v]
        new = list(dp)
        for b in range(sv, B + 1):
            prev = dp[b - sv]
            cand = (prev[0] + uv, prev[1] + 1, prev[2] + (v,))
            cur = new[b]
            if cand[0] > cur[0] or (cand[0] == cur[0] and cand[1] < cur[1]):
                new[b] = cand
        dp = new
    return frozenset(dp[B][2])


def roots_set(inst):
    n, preds, c, h, m, s, B, W = inst
    S = set()
    for v in sorted(set(W), key=lambda v: (s[v], v)):
        if sum(s[x] for x in S) + s[v] <= B:
            S.add(v)
    return frozenset(S)


def all_set(inst):
    n, preds, c, h, m, s, B, W = inst
    S = set()
    for v in sorted(range(n), key=lambda v: (s[v], v)):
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
# `density` and `knapsack` coincide at s == 1 (both take the top-B items by u with the
# lower-id tie-break), so the screen is six distinct rules even though seven are computed.
DISTINCT = ["never", "all", "roots", "lru", "belady", "density"]

# ------------------------------------------------------------------------------------------
# declared key order (PROTOCOL.md §5): n, |E|, B, T, c, h, m, topology, W
# ------------------------------------------------------------------------------------------


def topologies(n, n_edges):
    pairs = [(i, j) for i in range(n) for j in range(i + 1, n)]
    for combo in itertools.combinations(pairs, n_edges):
        preds = [[] for _ in range(n)]
        for i, j in combo:
            preds[j].append(i)
        yield tuple(tuple(sorted(p)) for p in preds)


def param_orders(n, cmax):
    """(c, h, m) in the declared order: c first, then h, then m."""
    for c in itertools.product(range(1, cmax + 1), repeat=n):
        for h in itertools.product(*[range(0, cv + 1) for cv in c]):
            for m in itertools.product((0, 1), repeat=n):
                yield (c, h, m)


def workloads(n, T):
    return itertools.product(range(n), repeat=T)


def covers_all(inst):
    n, preds, c, h, m, s, B, W = inst
    seen = set()
    for r in W:
        seen |= closure(preds, r)
    return len(seen) == n


def evaluate(inst, need_q4=False):
    """Short-circuit test of Q1..Q4. Returns a record or None."""
    costs = admissible_costs(inst, True)
    opt = min(costs.values())
    if costs[frozenset()] <= opt:          # `never` is optimal or tied: Q1 cannot hold
        return None
    sets = [S for S in costs if costs[S] == opt]
    if len(sets) != 1:                      # Q2
        return None
    Sopt = sets[0]
    cc = {}
    for name, fn in COMPARATORS:            # Q1
        S = fn(inst)
        cc[name] = costs[S]
        if cc[name] <= opt:
            return None
    u = item_value(inst)
    Sk = knapsack_set(inst)
    if sum(u[v] for v in Sk) <= sum(u[v] for v in Sopt):   # Q3
        return None
    if need_q4 and not any(u[v] <= 0 for v in Sopt):       # Q4
        return None
    return {"costs": costs, "opt": opt, "Sopt": Sopt, "cc": cc, "u": u, "Sk": Sk}


def search(name, n, n_edges_values, B_values, T_values, cmax, cap, need_q4=False):
    examined = 0
    for n_edges in n_edges_values:
        for B in B_values:
            for T in T_values:
                for c, h, m in param_orders(n, cmax):
                    s = tuple([1] * n)
                    for tops in topologies(n, n_edges):
                        for W in workloads(n, T):
                            inst = (n, tops, c, h, m, s, B, W)
                            if not covers_all(inst):
                                continue
                            if examined >= cap:
                                return {"stage": name, "cap": cap, "examined": examined,
                                        "cap_hit": True, "exhausted": False, "found": None}
                            examined += 1
                            got = evaluate(inst, need_q4)
                            if got is not None:
                                return {"stage": name, "cap": cap, "examined": examined,
                                        "cap_hit": False, "exhausted": True,
                                        "found": (inst, got, examined)}
    return {"stage": name, "cap": cap, "examined": examined,
            "cap_hit": False, "exhausted": True, "found": None}


def record(found):
    inst, got, index = found
    n, preds, c, h, m, s, B, W = inst
    u = got["u"]
    rows = [{"S": sorted(S), "cost": got["costs"][S],
             "u_sum": sum(u[v] for v in S)} for S in got["costs"]]
    rows.sort(key=lambda r: (r["cost"], r["S"]))
    return {
        "declared_order_index": index,
        "n": n, "edges": [list(p) for p in preds],
        "c": list(c), "h": list(h), "m": list(m), "s": list(s), "B": B, "W": list(W),
        "uses": uses_vector(inst), "u_charged": u,
        "opt": got["opt"], "unique_opt_set": sorted(got["Sopt"]),
        "opt_zero_or_negative_value_nodes": [v for v in got["Sopt"] if u[v] <= 0],
        "comparator_cost": got["cc"],
        "comparator_set": {name: sorted(fn(inst)) for name, fn in COMPARATORS},
        "best_comparator_cost": min(got["cc"].values()),
        "best_comparator_names": [k for k, _ in COMPARATORS
                                  if got["cc"][k] == min(got["cc"].values())],
        "ratio_best_over_opt": min(got["cc"].values()) / got["opt"],
        "no_store_cost": got["costs"][frozenset()],
        "knapsack_set": sorted(got["Sk"]),
        "u_sum_opt": sum(u[v] for v in got["Sopt"]),
        "u_sum_knapsack": sum(u[v] for v in got["Sk"]),
        "every_comparator_loses": all(got["cc"][k] > got["opt"] for k, _ in COMPARATORS),
        "all_admissible_sets": rows,
    }


# ------------------------------------------------------------------------------------------
# census, stratified by |E| so that the composition is declared and complete per stratum
# ------------------------------------------------------------------------------------------


def census(n, strata, per_stratum, B_values, T_values, cmax):
    out = {}
    for n_edges in strata:
        examined = 0
        hit = {k: 0 for k, _ in COMPARATORS}
        addit_checked = 0
        addit_violations = 0
        sub_checks = 0
        sub_violations = 0
        first_sub_violation = None
        done = False
        for B in B_values:
            for T in T_values:
                for c, h, m in param_orders(n, cmax):
                    s = tuple([1] * n)
                    for tops in topologies(n, n_edges):
                        for W in workloads(n, T):
                            inst = (n, tops, c, h, m, s, B, W)
                            if not covers_all(inst):
                                continue
                            if examined >= per_stratum:
                                done = True
                                break
                            examined += 1
                            costs = admissible_costs(inst, True)
                            opt = min(costs.values())
                            for k, fn in COMPARATORS:
                                if costs[fn(inst)] == opt:
                                    hit[k] += 1
                            if n_edges == 0:
                                # additive identity check: C(S) = C(empty) - sum_{v in S} u(v)
                                u = item_value(inst)
                                c0 = costs[frozenset()]
                                for S, val in costs.items():
                                    addit_checked += 1
                                    if val != c0 - sum(u[v] for v in S):
                                        addit_violations += 1
                            else:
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
                                            sub_checks += 1
                                            if costs[S] - costs[Sv] < costs[T2] - costs[Tv]:
                                                sub_violations += 1
                                                if first_sub_violation is None:
                                                    first_sub_violation = {
                                                        "c": list(c), "h": list(h), "m": list(m),
                                                        "B": B, "W": list(W),
                                                        "edges": [list(p) for p in tops],
                                                        "S": sorted(S), "T": sorted(T2), "v": v}
                        if done:
                            break
                    if done:
                        break
                if done:
                    break
            if done:
                break
        out["edges=%d" % n_edges] = {
            "examined": examined,
            "stratum_capped": done,
            "attains_opt": hit,
            "attains_opt_fraction": {k: hit[k] / examined for k in hit},
            "edgeless_additivity_checks": addit_checked,
            "edgeless_additivity_violations": addit_violations,
            "submod_checks": sub_checks,
            "submod_violations": sub_violations,
            "first_submod_violation": first_sub_violation,
        }
    return out


# ------------------------------------------------------------------------------------------
# family F(k,T) under the charged model
# ------------------------------------------------------------------------------------------


def family(k, T):
    n = k + 1
    root = n - 1
    preds = [() for _ in range(n)]
    preds[root] = tuple(range(k))
    ones = tuple([1] * n)
    zeros = tuple([0] * n)
    return (n, tuple(preds), ones, ones, zeros, ones, 1, tuple([root] * T))


def family_table(kmax, tmax):
    rows = []
    for k in range(1, kmax + 1):
        for T in range(1, tmax + 1):
            inst = family(k, T)
            opt, sets = optimum(inst, True)
            cc = {name: total(inst, fn(inst), True) for name, fn in COMPARATORS}
            rows.append({
                "k": k, "T": T, "opt": opt, "opt_sets": [sorted(S) for S in sets],
                "no_store": total(inst, frozenset(), True),
                "best_comparator_cost": min(cc.values()),
                "best_comparator_names": [n for n, _ in COMPARATORS if cc[n] == min(cc.values())],
                "ratio_best_over_opt": min(cc.values()) / opt,
                "per_item_class_cost": min(cc["never"], cc["density"], cc["knapsack"]),
                "u_charged": item_value(inst),
                "comparator_cost": cc,
                "closed_form_opt": T + k + 1,
                "closed_form_no_store": T * (k + 1),
                "closed_form_ratio_no_store": T * (k + 1) / (T + k + 1),
            })
    return rows


# ------------------------------------------------------------------------------------------
# what the charged model does to the two committed v1 witnesses
# ------------------------------------------------------------------------------------------


def rebuild(f):
    return (f["n"], tuple(tuple(p) for p in f["edges"]), tuple(f["c"]), tuple(f["h"]),
            tuple(f["m"]), tuple(f["s"]), f["B"], tuple(f["W"]))


def v1_witnesses(here):
    out = {}
    for tag, name in (("primary_v1", "results.json"), ("strict_v1", "results-strict.json")):
        path = os.path.join(here, "evidence", name)
        data = json.load(open(path))
        f = data["stage3"]["found"]
        inst = rebuild(f)
        sets = [S for S in subsets(inst[0]) if admissible(inst, S)]
        c1 = {tuple(sorted(S)): total(inst, S, False) for S in sets}
        c2 = {tuple(sorted(S)): total(inst, S, True) for S in sets}
        cc1 = {name2: total(inst, fn(inst), False) for name2, fn in COMPARATORS}
        cc2 = {name2: total(inst, fn(inst), True) for name2, fn in COMPARATORS}
        out[tag] = {
            "instance": {k: f[k] for k in ("n", "edges", "c", "h", "m", "s", "B", "W")},
            "cost_v1_by_set": {str(list(k)): v for k, v in sorted(c1.items(), key=lambda x: x[1])},
            "cost_v2_charged_by_set": {str(list(k)): v for k, v in sorted(c2.items(), key=lambda x: x[1])},
            "opt_v1": min(c1.values()),
            "opt_v2_charged": min(c2.values()),
            "comparator_cost_v1": cc1,
            "comparator_cost_v2_charged": cc2,
            "reproduces_committed_v1": all(cc1[name2] == f["comparator_cost"][name2]
                                          for name2, _ in COMPARATORS),
            "v1_opt_matches_committed": min(c1.values()) == f["opt"],
            "separates_under_v1": all(cc1[n] > min(c1.values()) for n, _ in COMPARATORS),
            "separates_under_v2_charged": all(cc2[n] > min(c2.values()) for n, _ in COMPARATORS),
        }
    return out


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="research/tj-cache-001/evidence")
    ap.add_argument("--stage", default="all", choices=["all", "search", "census", "family", "witnesses"])
    args = ap.parse_args()
    here = os.path.dirname(os.path.abspath(__file__))
    os.makedirs(args.out, exist_ok=True)

    res = {
        "study": "TJ-CACHE-001", "amendment": "A-2", "model": "revision 2 (charged fill)",
        "script_version": VERSION,
        "script_sha256": sha256(os.path.abspath(__file__)),
        "comparators_computed": [n for n, _ in COMPARATORS],
        "comparators_distinct_at_unit_size": DISTINCT,
    }

    if args.stage in ("all", "witnesses"):
        res["v1_witnesses_under_v2"] = v1_witnesses(here)

    if args.stage in ("all", "search"):
        # Pass A: the witness. Declared key order. Caps are frozen in PROTOCOL.md §11 A-2.
        a3 = search("A2-stage3-passA", 3, [1, 2, 3], [1, 2, 3], [2, 3], 3, 12_000_000)
        res["passA_stage3"] = {k: a3[k] for k in ("cap", "examined", "cap_hit", "exhausted")}
        res["passA_stage3"]["found"] = record(a3["found"]) if a3["found"] else None
        if a3["found"] is None:
            a4 = search("A2-stage4-passA", 4, [1, 2, 3], [1, 2], [2], 3, 3_000_000)
            res["passA_stage4"] = {k: a4[k] for k in ("cap", "examined", "cap_hit", "exhausted")}
            res["passA_stage4"]["found"] = record(a4["found"]) if a4["found"] else None
        # Pass B: the same, plus a zero-or-negative-value node inside the optimum.
        b3 = search("A2-stage3-passB", 3, [1, 2, 3], [1, 2, 3], [2, 3], 3, 2_000_000, need_q4=True)
        res["passB_stage3"] = {k: b3[k] for k in ("cap", "examined", "cap_hit", "exhausted")}
        res["passB_stage3"]["found"] = record(b3["found"]) if b3["found"] else None

    if args.stage in ("all", "census"):
        res["census"] = census(3, [0, 1, 2, 3], 50_000, [1, 2, 3], [2, 3], 3)

    if args.stage in ("all", "family"):
        res["family"] = family_table(8, 8)

    path = os.path.join(args.out, "results-charged.json")
    with open(path, "w") as fh:
        json.dump(res, fh, indent=2, sort_keys=True)
        fh.write("\n")
    print("wrote", path)


if __name__ == "__main__":
    main()
