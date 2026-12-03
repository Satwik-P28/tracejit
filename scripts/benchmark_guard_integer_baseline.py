#!/usr/bin/env python3
"""Fresh synthetic development comparison; both solvers use integer costs.

Frozen candidate and original benchmark unchanged. Reverse integer DP is a
stronger numerical baseline, using exact common-denominator scaling, cached
subset sums and early termination at the target. Test the search strategy
separately from representation. Full setup/time and separate Python-traced
peak memory. Three designs fixed before execution; no holdout or production
performance claim. 10% speed/10% memory is an exploratory screening rule.
"""
import argparse
from fractions import Fraction
from functools import lru_cache
import gc
import hashlib
import json
from math import lcm
import random
import statistics
import time
import tracemalloc

from guard_shortest_path import solve, replay, equivalent
from verify_resource_guard_dp import optimum

DESIGNS = ((401203, 6, 10, 3), (401204, 8, 12, 3), (401205, 10, 14, 4))
CASES = 24
REPS = 9


def integer_reverse(p, masks, costs, req, rc, target):
    denominator = lcm(*(x.denominator for x in p))
    weights = tuple(int(x * denominator) for x in p)

    @lru_cache(None)
    def mass(mask):
        if not mask:
            return 0
        bit = mask & -mask
        return weights[bit.bit_length()-1] + mass(mask ^ bit)

    @lru_cache(None)
    def acquire(mask):
        if not mask:
            return 0
        bit = mask & -mask
        return rc[bit.bit_length()-1] + acquire(mask ^ bit)

    @lru_cache(None)
    def visit(s, w):
        if s == target:
            return 0, ()
        best = None
        for i, m in enumerate(masks):
            ns, nw = s & m, w | req[i]
            if (ns, nw) == (s, w):
                continue
            tail = visit(ns, nw)
            if tail is None:
                continue
            edge = mass(s) * (costs[i] + acquire(req[i] & ~w))
            candidate = edge + tail[0], (i,) + tail[1]
            if best is None or candidate < best:
                best = candidate
        return best
    answer = visit((1 << len(p)) - 1, 0)
    count = visit.cache_info().currsize
    # Release cyclic cache closures in both measured integer DP arms.
    visit.cache_clear()
    mass.cache_clear()
    acquire.cache_clear()
    return (None if answer is None else (Fraction(answer[0], denominator), answer[1])), count


def make_cases(seed, n, guards, resources):
    rng = random.Random(seed)
    all_states = (1 << n) - 1
    for i in range(CASES):
        # Sparse targets and nontrivial feasible/infeasible cases rather than
        # concentrating on the trivial full-target case.
        target = 1 << rng.randrange(n) if i % 4 else 0
        weights = [rng.randrange(0, 19) for _ in range(n)]
        if not any(weights):
            weights[0] = 1
        p = tuple(Fraction(x, sum(weights)) for x in weights)
        masks = [rng.randrange(all_states + 1) | target for _ in range(guards)]
        if i % 4 == 0:
            masks[-1] = target
        if i % 4 == 1:
            # A non-target state survives all guards, making target infeasible.
            outside = (all_states ^ target) & -(all_states ^ target)
            masks = [m | outside for m in masks]
        yield (p, tuple(masks), tuple(rng.randrange(0, 15) for _ in masks),
               tuple(rng.randrange(1 << resources) for _ in masks),
               tuple(rng.randrange(0, 15) for _ in range(resources)), target)


ARMS = {"integer_reverse": integer_reverse, "integer_dijkstra": solve}


def execute(fn, cases):
    return [fn(*case) for case in cases]


def values(results):
    return [None if a is None else a[0] for a, _ in results]


def bench(design):
    cases = list(make_cases(*design))
    reference = execute(optimum, cases)
    expected = values(reference)
    visits = {}
    for name, fn in ARMS.items():
        result = execute(fn, cases)
        assert values(result) == expected
        for case, (a, _) in zip(cases, result, strict=True):
            if a is not None:
                replay(case, a)
        visits[name] = sum(n for _, n in result)
    rng = random.Random(design[0] + 10000)
    samples = []
    for i in range(REPS):
        order = list(ARMS)
        rng.shuffle(order)
        timings = {}
        for name in order:
            gc.collect()
            start = time.perf_counter_ns()
            result = execute(ARMS[name], cases)
            elapsed = time.perf_counter_ns() - start
            assert values(result) == expected and elapsed > 0
            timings[name] = elapsed
        samples.append({"block":i, "order":order, "ns":timings})
    memory = {}
    for name, fn in ARMS.items():
        gc.collect()
        tracemalloc.start()
        try:
            result = execute(fn, cases)
            assert values(result) == expected
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        memory[name] = peak
    ratio = statistics.median(s["ns"]["integer_reverse"]/s["ns"]["integer_dijkstra"] for s in samples)
    screen = ratio >= 1.10 and memory["integer_dijkstra"] <= 1.10*memory["integer_reverse"]
    return {"design":design,"cases":len(cases),"input_sha256":hashlib.sha256(repr(cases).encode()).hexdigest(),
            "infeasible":sum(x is None for x in expected),"mismatches":0,"visited_states":visits,
            "samples":samples,"peak_python_bytes":memory,"paired_median":ratio,
            "screen_10pct_speed_10pct_memory":screen}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    blocks = [bench(d) for d in DESIGNS]
    report = {"scope":"fresh synthetic development; both arms integer; no production claim",
              "blocks":blocks,"all_screened":all(b["screen_10pct_speed_10pct_memory"] for b in blocks)}
    with open(args.out,"w") as f:
        json.dump(report,f,indent=2,sort_keys=True)
        f.write("\n")
    print(json.dumps({**report,"blocks":[{k:v for k,v in b.items() if k!="samples"} for b in blocks]},sort_keys=True))
