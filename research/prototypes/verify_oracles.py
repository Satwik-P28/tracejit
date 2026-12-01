"""Oracle independence check: Dinic vs Edmonds-Karp vs brute-force min cut on small graphs.

This is the check that lets the flow campaign claim its oracle is independent of the certificate
verifier. It is not a proof for larger graphs; it is bounded evidence over all subsets.
"""
import itertools
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tjreuse.model import FlowNetwork, cut_capacity, max_flow


def edmonds_karp(net, source, sink):
    capacity = dict(net.capacity)
    flow = {arc: 0 for arc in capacity}
    while True:
        parent = {}
        seen = {source}
        queue = [source]
        for u in queue:
            for (a, b), c in capacity.items():
                if a == u and c - flow[(a, b)] > 0 and b not in seen:
                    seen.add(b)
                    parent[b] = (a, b)
                    queue.append(b)
        if sink not in seen:
            break
        bottleneck = 10**9
        v = sink
        while v != source:
            u, b = parent[v]
            bottleneck = min(bottleneck, capacity[(u, b)] - flow[(u, b)])
            v = u
        v = sink
        while v != source:
            u, b = parent[v]
            flow[(u, b)] += bottleneck
            v = u
    return sum(flow[(source, v)] for (u, v) in capacity if u == source)


def brute_min_cut(net, source, sink):
    middle = [v for v in range(net.n) if v not in (source, sink)]
    best = None
    for r in range(len(middle) + 1):
        for combination in itertools.combinations(middle, r):
            side = {source} | set(combination)
            if sink in side:
                continue
            candidate = cut_capacity(net, side)
            best = candidate if best is None else min(best, candidate)
    return best


def main() -> int:
    rng = random.Random(7)
    mismatches = 0
    for _ in range(400):
        n = rng.randint(3, 6)
        net = FlowNetwork(n)
        for _ in range(rng.randint(1, 10)):
            u, v = rng.randrange(n), rng.randrange(n)
            if u != v:
                net.add(u, v, rng.randint(1, 5))
        value, _flow = max_flow(net, 0, n - 1)
        if not (value == edmonds_karp(net, 0, n - 1) == brute_min_cut(net, 0, n - 1)):
            mismatches += 1
    print(f"mismatches: {mismatches}/400")
    return 1 if mismatches else 0


if __name__ == "__main__":
    raise SystemExit(main())
