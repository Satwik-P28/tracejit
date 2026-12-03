#!/usr/bin/env python3
"""Exact integer shortest-path guard optimizer for the finite immutable model.

Each probability is rational, costs are nonnegative integers and resources
stay acquired. Scale all probabilities by their common denominator; Dijkstra
then operates on exact integers. A state is (survivors, acquired resources).
Return a valid minimizing sequence or None for an infeasible target. This is
a bounded research solver, not a live OS reuse policy.
"""
from fractions import Fraction
from heapq import heappop, heappush
from math import lcm
import argparse
import json
import random
import statistics
import time

from verify_resource_guard_dp import optimum, brute


def solve(p, masks, costs, requires, resources, target):
    n, r = len(p), len(resources)
    if not 1 <= n <= 20 or not 0 <= r <= 16:
        raise ValueError("bounded state/resource domain required")
    if len(masks) != len(costs) or len(costs) != len(requires):
        raise ValueError("inconsistent guard arrays")
    if any(not isinstance(x, (Fraction, int)) for x in p):
        raise ValueError("probabilities must be exact rational numbers")
    p = tuple(Fraction(x) for x in p)
    if sum(p) != 1 or any(x < 0 for x in p):
        raise ValueError("invalid probability distribution")
    if any(type(x) is not int or x < 0 for x in (*costs, *resources)):
        raise ValueError("nonnegative integer costs required")
    full = (1 << n) - 1
    if type(target) is not int or not 0 <= target <= full:
        raise ValueError("target outside state domain")
    if any(type(m) is not int or not 0 <= m <= full or m & target != target for m in masks):
        raise ValueError("guard violates target or state domain")
    if any(type(q) is not int or not 0 <= q < 1 << r for q in requires):
        raise ValueError("resource mask outside domain")
    denominator = lcm(*(x.denominator for x in p))
    weights = tuple(int(x * denominator) for x in p)
    mass = {0: 0}
    charge = {0: 0}

    def subset_sum(mask, values, cache):
        if mask not in cache:
            bit = mask & -mask
            cache[mask] = values[bit.bit_length()-1] + subset_sum(mask ^ bit, values, cache)
        return cache[mask]

    start = (full, 0)
    distances = {start: 0}
    parents = {}
    queue = [(0, *start)]
    popped = 0
    while queue:
        cost, s, w = heappop(queue)
        node = (s, w)
        if cost != distances[node]:
            continue
        popped += 1
        if s == target:
            order = []
            while node != start:
                node, g = parents[node]
                order.append(g)
            return (Fraction(cost, denominator), tuple(reversed(order))), popped
        m = subset_sum(s, weights, mass)
        for g, guard in enumerate(masks):
            ns, nw = s & guard, w | requires[g]
            dest = (ns, nw)
            if dest == node:
                continue
            edge = m * (costs[g] + subset_sum(requires[g] & ~w, resources, charge))
            nxt = cost + edge
            if dest not in distances or nxt < distances[dest]:
                distances[dest] = nxt
                parents[dest] = node, g
                heappush(queue, (nxt, ns, nw))
    return None, popped


def replay(case, result):
    # Independently execute per world; verify the returned plan itself,
    # not just the numerical optimum. Zero-mass worlds still count for safety.
    p, masks, costs, req, rc, target = case
    value, order = result
    actual = Fraction(0)
    accepted = set()
    assert len(set(order)) == len(order)
    for i, prob in enumerate(p):
        warm = set()
        for g in order:
            assert 0 <= g < len(masks)
            need = {j for j in range(len(rc)) if req[g] & (1 << j)}
            actual += prob * (costs[g] + sum(rc[j] for j in need - warm))
            warm.update(need)
            if not (masks[g] & (1 << i)):
                break
        else:
            accepted.add(i)
    assert accepted == {i for i in range(len(p)) if target & (1 << i)}
    assert actual == value


def generate(seed, count, max_states, max_guards):
    rng = random.Random(seed)
    for i in range(count):
        n, g, r = rng.randint(2, max_states), rng.randint(1, max_guards), rng.randrange(4)
        full = (1 << n) - 1
        target = rng.randrange(full + 1)
        weights = [rng.randrange(0, 9) for _ in range(n)]
        if not any(weights):
            weights[0] = 1
        p = tuple(Fraction(x, sum(weights)) for x in weights)
        masks = tuple(rng.randrange(full + 1) | target for _ in range(g))
        if i % 3 == 0:
            masks = masks[:-1] + (target,)
        costs = tuple(rng.randrange(10) for _ in range(g))
        req = tuple(rng.randrange(1 << r) for _ in range(g))
        rc = tuple(rng.randrange(10) for _ in range(r))
        yield p, masks, costs, req, rc, target


def equivalent(a, b):
    return (a is None and b is None) or (a is not None and b is not None and a[0] == b[0])


def experiment():
    small = list(generate(301203, 64, 5, 6))
    large = list(generate(301204, 96, 8, 12))
    cases = small + large
    zero_world = ((Fraction(1), Fraction(0)), (3,), (0,), (0,), (), 1)
    cases.extend([zero_world, ((Fraction(1),), (), (), (), (), 1),
                  ((Fraction(1),), (), (), (), (), 0)])
    infeasible = sequences = expanded = 0
    expected = []
    for idx, case in enumerate(cases):
        a, states = solve(*case)
        b, _ = optimum(*case)
        assert equivalent(a, b), (idx, a, b)
        if idx < len(small):
            c, tested = brute(*case)
            sequences += tested
            assert equivalent(a, c), (idx, a, c)
        if a is None:
            infeasible += 1
        else:
            replay(case, a)
        expected.append(None if a is None else str(a[0]))
        expanded += states
    assert solve(*zero_world)[0] is None
    invalid = [
        ((Fraction(1,2),), (), (), (), (), 1),
        ((Fraction(1),), (0,), (1,), (0,), (), 1),
        ((Fraction(1),), (1,), (-1,), (0,), (), 1),
        ((Fraction(1),), (1,), (1,), (2,), (), 1),
        ((Fraction(1),), (1,), (), (0,), (), 1),
        ((Fraction(1),), (1,), (1,), (0,), (), 2),
    ]
    for case in invalid:
        try:
            solve(*case)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid input accepted")
    # Paired setup-inclusive timing over the fixed larger corpus. Correctness
    # replay is outside timing. One runner, descriptive timing only.
    rng = random.Random(301205)
    samples = []
    for block in range(9):
        arms = ["fraction_dp", "integer_dijkstra"]
        rng.shuffle(arms)
        times = {}
        for arm in arms:
            start = time.perf_counter_ns()
            results = [((optimum if arm == "fraction_dp" else solve)(*case))[0] for case in large]
            times[arm] = time.perf_counter_ns() - start
            assert [None if a is None else str(a[0]) for a in results] == expected[len(small):len(small)+len(large)]
        samples.append({"block": block, "order": arms, "ns": times})
    return {"scope":"finite deterministic immutable states; exact rational probabilities; integer nonnegative costs",
            "cases":len(cases),"exhaustive_cases":len(small),"exhaustive_sequences":sequences,
            "infeasible":infeasible,"invalid_inputs_rejected":len(invalid),
            "expanded_states":expanded,"cost_mismatches":0,"returned_plans_replayed":len(cases)-infeasible,
            "large_seed":301204,"samples":samples,
            "descriptive_paired_speedup":statistics.median(s["ns"]["fraction_dp"]/s["ns"]["integer_dijkstra"] for s in samples)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    result = experiment()
    with open(args.out, "w") as f:
        json.dump(result, f, indent=2, sort_keys=True)
        f.write("\n")
    print(json.dumps({k:v for k,v in result.items() if k != "samples"}, sort_keys=True))
