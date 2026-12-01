"""Phase 14 campaign driver: exhaustive, randomized, distributional, adversarial, scaling.

Usage:
    python3 research/prototypes/campaign.py passes --out research/evidence
    python3 research/prototypes/campaign.py scaling --out research/evidence
    python3 research/prototypes/campaign.py economics --out research/evidence

Every trial writes one JSON record. Aggregates are computed from the records, never hand-typed.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tjreuse.model import (  # noqa: E402
    INF,
    FlowNetwork,
    Graph,
    IncrementalTopK,
    affected_region_recompute,
    cut_capacity,
    dijkstra,
    flow_value,
    flow_verify,
    flow_verify_delta,
    flow_verify_refresh,
    max_flow,
    max_flow_warm_start,
    min_cut_reachable,
    single_tree,
    sp_verify,
    sp_verify_delta,
    topk,
    topk_certificate,
    topk_verify,
    topk_verify_delta,
)


# ------------------------------------------------------------------------------------------------
# Graph generators
# ------------------------------------------------------------------------------------------------


def _add_undirected(g: Graph, u: int, v: int, w: int) -> None:
    if u == v:
        return
    g.add(u, v, w)
    g.add(v, u, w)


def grid_graph(side: int, rng: random.Random, diagonals: bool = False, max_weight: int = 100) -> Graph:
    n = side * side
    g = Graph(n)
    for r in range(side):
        for c in range(side):
            u = r * side + c
            if c + 1 < side:
                _add_undirected(g, u, u + 1, rng.randint(1, max_weight))
            if r + 1 < side:
                _add_undirected(g, u, u + side, rng.randint(1, max_weight))
            if diagonals and r + 1 < side and c + 1 < side:
                _add_undirected(g, u, u + side + 1, rng.randint(1, max_weight))
    return g


def scale_free_graph(n: int, rng: random.Random, m: int = 2, max_weight: int = 100) -> Graph:
    g = Graph(n)
    targets = [0]
    for v in range(1, n):
        chosen = set()
        for _ in range(min(m, len(targets))):
            chosen.add(targets[rng.randrange(len(targets))])
        for u in chosen:
            _add_undirected(g, u, v, rng.randint(1, max_weight))
        targets.extend([v] * (len(chosen) + 1))
    return g


def clustered_graph(n: int, rng: random.Random, clusters: int = 5, max_weight: int = 100) -> Graph:
    g = Graph(n)
    members = [list(range(i, n, clusters)) for i in range(clusters)]
    for group in members:
        for i in range(len(group)):
            for j in range(i + 1, len(group)):
                if rng.random() < 0.35:
                    _add_undirected(g, group[i], group[j], rng.randint(1, max_weight))
    for i in range(clusters):
        u = rng.choice(members[i])
        v = rng.choice(members[(i + 1) % clusters])
        _add_undirected(g, u, v, rng.randint(1, max_weight))
    return g


def random_graph(n: int, m: int, rng: random.Random, max_weight: int = 100) -> Graph:
    g = Graph(n)
    for _ in range(m):
        u, v = rng.randrange(n), rng.randrange(n)
        if u != v:
            g.add(u, v, rng.randint(1, max_weight))
    return g


def random_flow_network(n: int, m: int, rng: random.Random, max_capacity: int = 10) -> FlowNetwork:
    net = FlowNetwork(n)
    for _ in range(m):
        u, v = rng.randrange(n), rng.randrange(n)
        if u != v:
            net.add(u, v, rng.randint(1, max_capacity))
    return net


def bipartite_flow_network(side: int, rng: random.Random, max_capacity: int = 10) -> FlowNetwork:
    """source -> left -> right -> sink, with enough arcs that the value is non-trivial."""
    n = 2 * side + 2
    net = FlowNetwork(n)
    source, sink = 0, n - 1
    left = range(1, side + 1)
    right = range(side + 1, 2 * side + 1)
    for u in left:
        net.add(source, u, rng.randint(1, max_capacity))
    for v in right:
        net.add(v, sink, rng.randint(1, max_capacity))
    for u in left:
        for _ in range(max(2, side // 4)):
            net.add(u, rng.choice(right), rng.randint(1, max_capacity))
    return net


def layered_flow_network(layers: int, width: int, rng: random.Random, max_capacity: int = 10) -> FlowNetwork:
    n = layers * width
    net = FlowNetwork(n)
    for layer in range(layers - 1):
        for i in range(width):
            u = layer * width + i
            for _ in range(2):
                v = (layer + 1) * width + rng.randrange(width)
                net.add(u, v, rng.randint(1, max_capacity))
    return net


# ------------------------------------------------------------------------------------------------
# Trial machinery
# ------------------------------------------------------------------------------------------------


def apply_graph_delta(g: Graph, delta) -> Graph:
    clone = g.copy()
    for u, v, _old, new in delta:
        if new is None:
            clone.remove(u, v)
        else:
            clone.add(u, v, new)
    return clone


def mutation_kind(delta) -> str:
    _u, _v, old, new = delta[0]
    if old is None:
        return "insert"
    if new is None:
        return "delete"
    return "reweight"


def sp_trial(g_old: Graph, source: int, delta, cert_mode: str = "multi") -> dict:
    dist, preds = dijkstra(g_old, source)
    cert = preds if cert_mode == "multi" else single_tree(preds)
    full_ok = sp_verify(g_old, source, dist, cert)
    g_new = apply_graph_delta(g_old, delta)
    oracle_dist, _ = dijkstra(g_new, source)
    oracle_valid = oracle_dist == dist
    delta_ok = sp_verify_delta(g_old, g_new, source, dist, cert, delta)
    refresh_ok = sp_verify(g_new, source, dist, cert)
    return {
        "cert_mode": cert_mode,
        "full_ok": full_ok,
        "delta_ok": delta_ok,
        "refresh_ok": refresh_ok,
        "oracle_valid": oracle_valid,
        "incorrect": delta_ok and not oracle_valid,
        "incorrect_refresh": refresh_ok and not oracle_valid,
        "false_invalidation": (not delta_ok) and oracle_valid,
        "false_invalidation_refresh": (not refresh_ok) and oracle_valid,
        "cert_size": sum(len(p) for p in cert),
        "n": g_old.n,
        "m": len(g_old.edges),
        "mutation_kind": mutation_kind(delta),
    }


def flow_feasible_optimal(net: FlowNetwork, flow, optimum: int, source: int, sink: int) -> bool:
    for (u, v), f in flow.items():
        c = net.capacity.get((u, v))
        if c is None:
            if f != 0:
                return False
        elif f < 0 or f > c:
            return False
    outgoing: dict[int, list[int]] = {u: [] for u in range(net.n)}
    incoming: dict[int, list[int]] = {u: [] for u in range(net.n)}
    for (u, v) in net.capacity:
        outgoing[u].append(v)
        incoming[v].append(u)
    for v in range(net.n):
        if v in (source, sink):
            continue
        if sum(flow.get((u, v), 0) for u in incoming[v]) != sum(flow.get((v, w), 0) for w in outgoing[v]):
            return False
    return flow_value(net, flow, source) == optimum


def flow_trial(net_old: FlowNetwork, source: int, sink: int, delta) -> dict:
    value, flow = max_flow(net_old, source, sink)
    side = min_cut_reachable(net_old, source, flow)
    full_ok = flow_verify(net_old, source, sink, flow, side)
    net_new = net_old.copy()
    for u, v, _old, new in delta:
        if new is None:
            net_new.remove(u, v)
        else:
            net_new.add(u, v, new)
    new_value, _ = max_flow(net_new, source, sink)
    oracle_valid = flow_feasible_optimal(net_new, flow, new_value, source, sink)
    delta_ok = flow_verify_delta(net_old, net_new, source, sink, flow, side, delta, value, cut_capacity(net_old, side))
    refresh_ok, _side = flow_verify_refresh(net_new, source, sink, flow)
    return {
        "full_ok": full_ok,
        "delta_ok": delta_ok,
        "refresh_ok": refresh_ok,
        "oracle_valid": oracle_valid,
        "incorrect": delta_ok and not oracle_valid,
        "incorrect_refresh": refresh_ok and not oracle_valid,
        "false_invalidation": (not delta_ok) and oracle_valid,
        "false_invalidation_refresh": (not refresh_ok) and oracle_valid,
        "value": value,
        "cut_size": len(side),
        "n": net_old.n,
        "m": len(net_old.capacity),
        "mutation_kind": mutation_kind(delta),
    }


def topk_trial(scores_old: list[int], k: int, changes: dict[int, int]) -> dict:
    cert = topk_certificate(scores_old, k)
    result = cert.result
    full_ok = topk_verify(scores_old, k, result)
    new_scores = list(scores_old)
    for i, s in changes.items():
        new_scores[i] = s
    oracle_valid = topk(new_scores, k) == result
    delta_ok = topk_verify_delta(scores_old, new_scores, k, result, set(changes), cert.floor_lb)
    refresh_ok = topk_verify(new_scores, k, result)
    return {
        "full_ok": full_ok,
        "delta_ok": delta_ok,
        "refresh_ok": refresh_ok,
        "oracle_valid": oracle_valid,
        "incorrect": delta_ok and not oracle_valid,
        "incorrect_refresh": refresh_ok and not oracle_valid,
        "false_invalidation": (not delta_ok) and oracle_valid,
        "false_invalidation_refresh": (not refresh_ok) and oracle_valid,
        "n": len(scores_old),
        "k": k,
        "changed": len(changes),
        "mutation_kind": "scores",
    }


def absorb(trial: dict, family: str, pass_name: str, seed: int, instance: str, mutation: str) -> dict:
    record = {
        "family": family,
        "pass": pass_name,
        "seed": seed,
        "instance": instance,
        "mutation": mutation,
    }
    record.update(trial)
    return record


def write_jsonl(path: Path, records) -> None:
    with path.open("w") as handle:
        for record in records:
            handle.write(json.dumps(record, sort_keys=True) + "\n")


def summarize(records) -> dict:
    summary = {}
    for record in records:
        key = f"{record['family']}/{record.get('cert_mode', 'default')}"
        bucket = summary.setdefault(
            key,
            {
                "trials": 0,
                "accepted": 0,
                "oracle_valid": 0,
                "incorrect": 0,
                        "false_invalidation": 0,
        "accepted_refresh": 0,
        "incorrect_refresh": 0,
        "false_invalidation_refresh": 0,
        "cert_self_rejections": 0,
            },
        )
        bucket["trials"] += 1
        bucket["accepted"] += int(record["delta_ok"])
        bucket["oracle_valid"] += int(record["oracle_valid"])
        bucket["incorrect"] += int(record["incorrect"])
        bucket["false_invalidation"] += int(record["false_invalidation"])
        bucket["accepted_refresh"] += int(record["refresh_ok"])
        bucket["incorrect_refresh"] += int(record["incorrect_refresh"])
        bucket["false_invalidation_refresh"] += int(record["false_invalidation_refresh"])
        bucket["cert_self_rejections"] += int(not record["full_ok"])
    return summary


# ------------------------------------------------------------------------------------------------
# Pass A: exhaustive small instances
# ------------------------------------------------------------------------------------------------


def pass_a() -> list[dict]:
    records: list[dict] = []
    sp_arcs = [(0, 1), (0, 2), (1, 2), (1, 3), (2, 3)]
    choices = [None, 1, 2]
    for assignment in itertools.product(choices, repeat=len(sp_arcs)):
        g = Graph(4)
        for (u, v), w in zip(sp_arcs, assignment):
            if w is not None:
                g.add(u, v, w)
        if not g.edges:
            continue
        for arc_index, (u, v) in enumerate(sp_arcs):
            for new in choices:
                if new == assignment[arc_index]:
                    continue
                delta = [(u, v, assignment[arc_index], new)]
                for mode in ("multi", "single"):
                    trial = sp_trial(g, 0, delta, cert_mode=mode)
                    records.append(absorb(trial, "shortest_path", "A", 0, "exhaustive-4", f"{u},{v}->{new}"))

    flow_arcs = [(0, 1), (1, 3), (0, 2), (2, 3), (1, 2)]
    for assignment in itertools.product(choices, repeat=len(flow_arcs)):
        net = FlowNetwork(4)
        for (u, v), c in zip(flow_arcs, assignment):
            if c is not None:
                net.add(u, v, c)
        for arc_index, (u, v) in enumerate(flow_arcs):
            for new in choices:
                if new == assignment[arc_index]:
                    continue
                delta = [(u, v, assignment[arc_index], new)]
                trial = flow_trial(net, 0, 3, delta)
                records.append(absorb(trial, "max_flow", "A", 0, "exhaustive-4", f"{u},{v}->{new}"))

    for scores in itertools.product([0, 1, 2], repeat=5):
        for i in range(5):
            for new in (0, 1, 2):
                if new == scores[i]:
                    continue
                trial = topk_trial(list(scores), 2, {i: new})
                records.append(absorb(trial, "topk", "A", 0, "exhaustive-5", f"{i}->{new}"))
    return records


# ------------------------------------------------------------------------------------------------
# Pass B: randomized, Pass C: distributional, Pass D: adversarial
# ------------------------------------------------------------------------------------------------


def random_sp_delta(g: Graph, rng: random.Random):
    edges = sorted(g.edges)
    kind = rng.choice(["weight", "weight", "delete", "insert"])
    if kind == "insert" or not edges:
        # An insert must target an absent arc: add() on an existing pair is a reweight, and
        # conflating the two would mislabel an increase as an insertion.
        for _ in range(100):
            u, v = rng.randrange(g.n), rng.randrange(g.n)
            if u != v and (u, v) not in g.edges:
                return [(u, v, None, rng.randint(1, 50))]
        kind = "weight"
    u, v = edges[rng.randrange(len(edges))]
    if kind == "delete":
        return [(u, v, g.edges[(u, v)], None)]
    old = g.edges[(u, v)]
    new = rng.randint(1, 50)
    return [(u, v, old, new)]


def random_flow_delta(net: FlowNetwork, rng: random.Random):
    arcs = sorted(net.capacity)
    kind = rng.choice(["capacity", "capacity", "delete", "insert"])
    if kind == "insert" or not arcs:
        for _ in range(100):
            u, v = rng.randrange(net.n), rng.randrange(net.n)
            if u != v and (u, v) not in net.capacity:
                return [(u, v, None, rng.randint(1, 10))]
        kind = "capacity"
    u, v = arcs[rng.randrange(len(arcs))]
    if kind == "delete":
        return [(u, v, net.capacity[(u, v)], None)]
    old = net.capacity[(u, v)]
    new = rng.randint(1, 10)
    while new == old:
        new = rng.randint(1, 10)
    return [(u, v, old, new)]


def pass_b() -> list[dict]:
    records: list[dict] = []
    for seed in range(6):
        rng = random.Random(1000 + seed)
        for _ in range(200):
            n = rng.randint(20, 80)
            kind = rng.choice(["random", "grid", "scale_free", "clustered"])
            if kind == "grid":
                side = max(4, int(math.sqrt(n)))
                g = grid_graph(side, rng)
            elif kind == "scale_free":
                g = scale_free_graph(n, rng)
            elif kind == "clustered":
                g = clustered_graph(n, rng)
            else:
                g = random_graph(n, rng.randint(2 * n, 4 * n), rng)
            delta = random_sp_delta(g, rng)
            records.append(absorb(sp_trial(g, 0, delta), "shortest_path", "B", seed, kind, delta[0][:2]))
        for _ in range(200):
            n = rng.randint(10, 24)
            net = random_flow_network(n, rng.randint(2 * n, 4 * n), rng)
            delta = random_flow_delta(net, rng)
            records.append(absorb(flow_trial(net, 0, n - 1, delta), "max_flow", "B", seed, "random", delta[0][:2]))
        for _ in range(200):
            n = rng.randint(20, 100)
            k = rng.choice([3, 10])
            scores = [rng.randint(0, 100) for _ in range(n)]
            changes = {rng.randrange(n): rng.randint(-50, 150) for _ in range(rng.randint(1, 3))}
            records.append(absorb(topk_trial(scores, k, changes), "topk", "B", seed, "random", "scores"))
    return records


def pass_c() -> list[dict]:
    records: list[dict] = []
    for seed in range(2):
        rng = random.Random(5000 + seed)
        for family in ("random_sparse", "random_dense", "grid", "road_like", "scale_free", "clustered"):
            for n in (60, 120):
                if family == "random_sparse":
                    g = random_graph(n, 2 * n, rng)
                elif family == "random_dense":
                    g = random_graph(n, 8 * n, rng)
                elif family == "grid":
                    g = grid_graph(max(4, int(math.sqrt(n))), rng)
                elif family == "road_like":
                    g = grid_graph(max(4, int(math.sqrt(n))), rng, diagonals=True, max_weight=200)
                elif family == "scale_free":
                    g = scale_free_graph(n, rng)
                else:
                    g = clustered_graph(n, rng)
                for _ in range(30):
                    delta = random_sp_delta(g, rng)
                    records.append(absorb(sp_trial(g, 0, delta), "shortest_path", "C", seed, family, delta[0][:2]))
        for topology in ("random", "layered"):
            for n in (12, 20):
                net = (
                    random_flow_network(n, 3 * n, rng)
                    if topology == "random"
                    else layered_flow_network(4, max(2, n // 4), rng)
                )
                for _ in range(30):
                    delta = random_flow_delta(net, rng)
                    records.append(absorb(flow_trial(net, 0, net.n - 1, delta), "max_flow", "C", seed, topology, delta[0][:2]))
        for distribution in ("uniform", "ties_heavy", "zipf"):
            for n in (50, 200):
                for _ in range(30):
                    if distribution == "uniform":
                        scores = [rng.randint(0, 1000) for _ in range(n)]
                    elif distribution == "ties_heavy":
                        scores = [rng.randint(0, 5) for _ in range(n)]
                    else:
                        scores = [min(1000, int(rng.paretovariate(1.2) * 20)) for _ in range(n)]
                    k = 10
                    changes = {rng.randrange(n): (scores[rng.randrange(n)] if rng.random() < 0.5 else rng.randint(0, 1000)) for _ in range(rng.randint(1, 2))}
                    records.append(absorb(topk_trial(scores, k, changes), "topk", "C", seed, distribution, "scores"))
    return records


def pass_d() -> list[dict]:
    records: list[dict] = []

    def sp_case(name, g, delta, expect):
        trial = sp_trial(g, 0, delta)
        trial["expected"] = expect
        records.append(absorb(trial, "shortest_path", "D", 0, name, "handcrafted"))

    # 1. Zero-weight edge: the chain argument needs strictly decreasing distances.
    g = Graph(3)
    g.add(0, 1, 1)
    g.add(1, 2, 1)
    g.add(0, 2, 2)
    sp_case("zero-weight-edge", g, [(0, 2, 2, 0)], "refuse-or-correct")
    # 2. Edge deletion keeps the distance valid through an alternative tight predecessor.
    g = Graph(4)
    for u, v, w in [(0, 1, 1), (0, 2, 1), (1, 3, 5), (2, 3, 5)]:
        g.add(u, v, w)
    sp_case("alternative-tight-predecessor", g, [(1, 3, 5, None)], "accept")
    # 3. Weight decrease on a shortest path invalidates the distance vector.
    g = Graph(3)
    for u, v, w in [(0, 1, 5), (0, 2, 6), (1, 2, 5)]:
        g.add(u, v, w)
    sp_case("decrease-on-path", g, [(1, 2, 5, 1)], "refuse")
    # 4. Deletion makes a vertex unreachable but the stored distance is finite.
    g = Graph(3)
    g.add(0, 1, 2)
    g.add(1, 2, 3)
    sp_case("become-unreachable", g, [(1, 2, 3, None)], "refuse")
    # 5. Unreachable vertex gains an edge: the stored infinity is wrong.
    g = Graph(3)
    g.add(0, 1, 2)
    sp_case("unreachable-gains-edge", g, [(0, 2, None, 1)], "refuse")
    # 6. Off-path weight increase: distances unchanged.
    g = Graph(4)
    for u, v, w in [(0, 1, 1), (1, 3, 1), (0, 2, 9), (2, 3, 9)]:
        g.add(u, v, w)
    sp_case("off-path-increase", g, [(2, 3, 9, 20)], "accept")

    def flow_case(name, net, delta, expect, source=0, sink=3):
        trial = flow_trial(net, source, sink, delta)
        trial["expected"] = expect
        records.append(absorb(trial, "max_flow", "D", 0, name, "handcrafted"))

    # 7. A saturated cut: interior capacity increase leaves the optimum unchanged.
    net = FlowNetwork(4)
    for u, v, c in [(0, 1, 2), (0, 2, 2), (1, 3, 2), (2, 3, 2)]:
        net.add(u, v, c)
    flow_case("interior-increase", net, [(1, 3, 2, 5)], "accept")
    # 8. Cut-edge capacity increase breaks the dual equality.
    flow_case("cut-increase", net, [(0, 1, 2, 5)], "refuse")
    # 9. Capacity decrease below the current flow is infeasible.
    flow_case("capacity-below-flow", net, [(1, 3, 2, 1)], "refuse")
    # 10. Deleting an unused interior arc preserves the flow.
    net2 = FlowNetwork(4)
    for u, v, c in [(0, 1, 2), (0, 2, 2), (1, 3, 2), (2, 3, 2), (1, 2, 1)]:
        net2.add(u, v, c)
    flow_case("delete-unused", net2, [(1, 2, 1, None)], "accept")
    # 11. Inserting an arc from S to T changes the cut capacity.
    flow_case("insert-crossing", net2, [(0, 3, None, 1)], "refuse")
    # 12. Deleting an arc that carries flow: conservation breaks.
    flow_case("delete-carrying", net2, [(1, 3, 2, None)], "refuse")

    def topk_case(name, scores, k, changes, expect):
        trial = topk_trial(scores, k, changes)
        trial["expected"] = expect
        records.append(absorb(trial, "topk", "D", 0, name, "handcrafted"))

    # 13. Tie at the boundary: the id tie-break makes the order total.
    topk_case("boundary-tie", [5, 5, 5, 1], 2, {2: 9}, "refuse")
    topk_case("boundary-tie-stable", [5, 5, 5, 1], 2, {3: 0}, "accept")
    # 14. Change inside the top-k that does not reorder: the result is still valid.
    topk_case("inside-no-reorder", [10, 9, 8, 1], 3, {0: 11}, "accept")
    # 15. Change inside the top-k that reorders: the stored order is wrong.
    topk_case("inside-reorder", [10, 9, 8, 1], 3, {2: 12}, "refuse")
    # 16. Negative scores and k = n: every item is returned, only order can change.
    topk_case("k-equals-n", [-1, -5, -3], 3, {1: -100}, "refuse")
    # 17. k = 0 is trivially valid.
    topk_case("k-zero", [1, 2, 3], 0, {}, "accept")
    # 18. A non-returned item rises above the boundary.
    topk_case("outside-crosses", [10, 9, 8, 7], 2, {3: 9}, "refuse")
    # 19. A non-returned item changes but stays below the boundary.
    topk_case("outside-stays", [10, 9, 8, 7], 2, {3: 1}, "accept")
    return records


# ------------------------------------------------------------------------------------------------
# Scaling and economics
# ------------------------------------------------------------------------------------------------


def median_ns(fn, repeat: int = 5) -> float:
    samples = []
    for _ in range(repeat):
        start = time.perf_counter_ns()
        fn()
        samples.append(time.perf_counter_ns() - start)
    return statistics.median(samples)


def scaling() -> dict:
    rng = random.Random(20261201)
    result = {"shortest_path": [], "max_flow": [], "topk": []}

    for n in (100, 200, 400, 800, 1600):
        g = random_graph(n, 4 * n, rng)
        dist, preds = dijkstra(g, 0)
        edges = sorted(g.edges)
        u, v = edges[rng.randrange(len(edges))]
        old_weight = g.edges[(u, v)]
        reweight = [(u, v, old_weight, old_weight + rng.randint(1, 20))]
        g_reweighted = apply_graph_delta(g, reweight)
        delta = random_sp_delta(g, rng)
        g_new = apply_graph_delta(g, delta)
        cert = preds
        result["shortest_path"].append(
            {
                "n": n,
                "m": len(g.edges),
                "cert_entries": sum(len(p) for p in cert),
                "recompute_ns": median_ns(lambda: dijkstra(g_new, 0)),
                "full_verify_ns": median_ns(lambda: sp_verify(g_new, 0, dist, cert)),
                "delta_verify_ns": median_ns(lambda: sp_verify_delta(g, g_new, 0, dist, cert, delta)),
                "reweight_recompute_ns": median_ns(lambda: dijkstra(g_reweighted, 0)),
                "reweight_delta_verify_ns": median_ns(
                    lambda: sp_verify_delta(g, g_reweighted, 0, dist, cert, reweight)
                ),
                "dynamic_recompute_ns": median_ns(
                    lambda: affected_region_recompute(g, g_reweighted, 0, dist, reweight)
                ),
                "delta_kind": mutation_kind(delta),
            }
        )

    for n in (20, 40, 80, 160):
        net = bipartite_flow_network(max(2, n // 2), rng)
        value, flow = max_flow(net, 0, n - 1)
        side = min_cut_reachable(net, 0, flow)
        delta = random_flow_delta(net, rng)
        net_new = net.copy()
        for u, v, _old, new in delta:
            if new is None:
                net_new.remove(u, v)
            else:
                net_new.add(u, v, new)
        result["max_flow"].append(
            {
                "n": net.n,
                "m": len(net.capacity),
                "value": value,
                "recompute_ns": median_ns(lambda: max_flow(net_new, 0, n - 1)),
                "full_verify_ns": median_ns(lambda: flow_verify(net_new, 0, n - 1, flow, side)),
                "delta_verify_ns": median_ns(lambda: flow_verify_delta(net, net_new, 0, n - 1, flow, side, delta, value, cut_capacity(net, side))),
                "refresh_verify_ns": median_ns(lambda: flow_verify_refresh(net_new, 0, n - 1, flow)),
                "warm_start_ns": median_ns(lambda: max_flow_warm_start(flow, net_new, 0, n - 1)),
                "delta_kind": mutation_kind(delta),
            }
        )

    for n in (1000, 10000, 100000):
        scores = [rng.randint(0, 100000) for _ in range(n)]
        k = 10
        changes = {rng.randrange(n): rng.randint(0, 100000)}
        cert = topk_certificate(scores, k)
        structure = IncrementalTopK(scores, k)
        result["topk"].append(
            {
                "n": n,
                "k": k,
                "recompute_ns": median_ns(lambda: topk(scores, k)),
                "full_verify_ns": median_ns(lambda: topk_verify(scores, k, cert.result)),
                "delta_verify_ns": median_ns(
                    lambda: topk_verify_delta(scores, scores, k, cert.result, set(changes), cert.floor_lb)
                ),
                "incremental_ns": median_per_update_ns(structure, changes),
            }
        )
    return result


def median_per_update_ns(structure: IncrementalTopK, changes: dict[int, int], reps: int = 200) -> float:
    """Steady-state cost of applying the change set to an already-built structure."""
    samples = []
    for _ in range(5):
        start = time.perf_counter_ns()
        for _ in range(reps):
            for i, s in changes.items():
                structure.update(i, s)
        samples.append((time.perf_counter_ns() - start) / reps)
    return statistics.median(samples)


def economics(scaling_result: dict, records: list[dict]) -> dict:
    survival = {}
    for record in records:
        if record["pass"] not in ("C", "B"):
            continue
        key = record["family"]
        bucket = survival.setdefault(key, [0, 0])
        bucket[0] += 1
        bucket[1] += int(record["oracle_valid"])

    def cost(ns: float) -> float:
        return ns / 1e6

    analysis = {}
    for family, points in scaling_result.items():
        if not points:
            continue
        point = points[len(points) // 2]
        p = survival.get(family, [1, 0])[1] / max(1, survival.get(family, [1, 1])[0])
        recompute = cost(point["recompute_ns"])
        verify = cost(point["delta_verify_ns"])
        full_verify = cost(point["full_verify_ns"])
        failed = verify + recompute
        per_query = p * verify + (1 - p) * failed
        session = 20
        construction = recompute
        model = (session * per_query + construction) / session
        baseline_recompute = recompute
        analysis[family] = {
            "n": point["n"],
            "p_survival": p,
            "recompute_ms": recompute,
            "delta_verify_ms": verify,
            "full_verify_ms": full_verify,
            "failed_attempt_ms": failed,
            "modelled_per_query_ms": model,
            "speedup_vs_recompute": baseline_recompute / model if model else None,
            "breakeven_p": (baseline_recompute - verify) / (failed - verify) if failed > verify else None,
        }
        if "dynamic_recompute_ns" in point:
            analysis[family]["dynamic_recompute_ms"] = cost(point["dynamic_recompute_ns"])
        if "warm_start_ns" in point:
            analysis[family]["warm_start_ms"] = cost(point["warm_start_ns"])
        if "incremental_ns" in point:
            analysis[family]["incremental_ms"] = cost(point["incremental_ns"])
    return analysis


# ------------------------------------------------------------------------------------------------
# Holdout: end-to-end sessions with an independent seed range
# ------------------------------------------------------------------------------------------------


SESSION_STEPS = 20
SESSION_SIZES = {"shortest_path": 400, "max_flow": 60, "topk": 20000}


def session(family: str, policy: str, seed: int) -> dict:
    """One 20-query session. The oracle runs outside the timed region; served results are compared
    with it afterwards, so timing never includes the check that would defeat the point."""
    rng = random.Random(seed)
    n = SESSION_SIZES[family]
    steps = 0
    hits = 0
    incorrect = 0
    total_ns = 0

    if family == "shortest_path":
        g = random_graph(n, 4 * n, rng)
        dist, preds = dijkstra(g, 0)
        dynamic_state = None
        for _ in range(SESSION_STEPS):
            delta = random_sp_delta(g, rng)
            g_new = apply_graph_delta(g, delta)
            start = time.perf_counter_ns()
            if policy == "delta":
                ok = sp_verify_delta(g, g_new, 0, dist, preds, delta)
                if ok:
                    served = dist
                else:
                    served, preds = dijkstra(g_new, 0)
            elif policy == "refresh":
                ok = sp_verify(g_new, 0, dist, preds)
                if ok:
                    served = dist
                else:
                    served, preds = dijkstra(g_new, 0)
            elif policy == "dynamic":
                ok = False
                served = affected_region_recompute(g, g_new, 0, dist, delta)
                preds = None
            else:
                ok = False
                served, preds = dijkstra(g_new, 0)
            total_ns += time.perf_counter_ns() - start
            oracle, _ = dijkstra(g_new, 0)
            incorrect += int(served != oracle)
            hits += int(ok)
            steps += 1
            g = g_new
            dist = served
        return _session_record(family, policy, seed, steps, hits, incorrect, total_ns)

    if family == "max_flow":
        net = bipartite_flow_network(max(2, n // 2), rng)
        value, flow = max_flow(net, 0, n - 1)
        side = min_cut_reachable(net, 0, flow)
        for _ in range(SESSION_STEPS):
            delta = random_flow_delta(net, rng)
            net_new = net.copy()
            for u, v, _old, new in delta:
                if new is None:
                    net_new.remove(u, v)
                else:
                    net_new.add(u, v, new)
            start = time.perf_counter_ns()
            if policy == "delta":
                ok = flow_verify_delta(net, net_new, 0, n - 1, flow, side, delta, value, cut_capacity(net, side))
                if ok:
                    served = value
                else:
                    served, flow = max_flow(net_new, 0, n - 1)
                    side = min_cut_reachable(net_new, 0, flow)
            elif policy == "refresh":
                ok, new_side = flow_verify_refresh(net_new, 0, n - 1, flow)
                if ok:
                    side = new_side
                    served = value
                else:
                    served, flow = max_flow(net_new, 0, n - 1)
                    side = min_cut_reachable(net_new, 0, flow)
            elif policy == "dynamic":
                ok = False
                served, flow = max_flow_warm_start(flow, net_new, 0, n - 1)
                side = min_cut_reachable(net_new, 0, flow)
            else:
                ok = False
                served, flow = max_flow(net_new, 0, n - 1)
                side = min_cut_reachable(net_new, 0, flow)
            total_ns += time.perf_counter_ns() - start
            oracle, _ = max_flow(net_new, 0, n - 1)
            incorrect += int(served != oracle)
            hits += int(ok)
            steps += 1
            net = net_new
            value = served
        return _session_record(family, policy, seed, steps, hits, incorrect, total_ns)

    scores = [rng.randint(0, 100000) for _ in range(n)]
    k = 10
    cert = topk_certificate(scores, k)
    structure = IncrementalTopK(scores, k)
    for _ in range(SESSION_STEPS):
        changes = {rng.randrange(n): rng.randint(0, 100000) for _ in range(rng.randint(1, 2))}
        new_scores = list(scores)
        for i, s in changes.items():
            new_scores[i] = s
        start = time.perf_counter_ns()
        if policy == "delta":
            ok = topk_verify_delta(scores, new_scores, k, cert.result, set(changes), cert.floor_lb)
            if ok:
                served = cert.result
            else:
                cert = topk_certificate(new_scores, k)
                served = cert.result
        elif policy == "refresh":
            ok = topk_verify(new_scores, k, cert.result)
            if ok:
                served = cert.result
            else:
                cert = topk_certificate(new_scores, k)
                served = cert.result
        elif policy == "dynamic":
            ok = False
            for i, s in changes.items():
                structure.update(i, s)
            served = structure.result()
        else:
            ok = False
            cert = topk_certificate(new_scores, k)
            served = cert.result
        total_ns += time.perf_counter_ns() - start
        oracle = topk(new_scores, k)
        incorrect += int(served != oracle)
        hits += int(ok)
        steps += 1
        scores = new_scores
    return _session_record(family, policy, seed, steps, hits, incorrect, total_ns)


def _session_record(family, policy, seed, steps, hits, incorrect, total_ns) -> dict:
    return {
        "family": family,
        "policy": policy,
        "seed": seed,
        "steps": steps,
        "hits": hits,
        "incorrect": incorrect,
        "total_ms": total_ns / 1e6,
        "per_query_ms": total_ns / 1e6 / max(1, steps),
    }


def holdout() -> dict:
    sessions = []
    families = list(SESSION_SIZES)
    policies = ("delta", "refresh", "recompute", "dynamic")
    for family_index, family in enumerate(families):
        for policy_index, policy in enumerate(policies):
            for index in range(8):
                seed = 9_000_000 + 1000 * index + 100 * family_index + policy_index
                sessions.append(session(family, policy, seed))
    aggregate = {}
    for record in sessions:
        key = f"{record['family']}/{record['policy']}"
        bucket = aggregate.setdefault(key, {"sessions": 0, "hits": 0, "steps": 0, "incorrect": 0, "per_query_ms": []})
        bucket["sessions"] += 1
        bucket["hits"] += record["hits"]
        bucket["steps"] += record["steps"]
        bucket["incorrect"] += record["incorrect"]
        bucket["per_query_ms"].append(record["per_query_ms"])
    for bucket in aggregate.values():
        bucket["hit_rate"] = bucket["hits"] / max(1, bucket["steps"])
        bucket["median_per_query_ms"] = statistics.median(bucket["per_query_ms"])
        del bucket["per_query_ms"]
    return {"sessions": sessions, "aggregate": aggregate}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("stage", choices=["passes", "scaling", "economics", "holdout", "all"])
    parser.add_argument("--out", default="research/evidence")
    args = parser.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    if args.stage in ("passes", "all"):
        records: list[dict] = []
        for name, producer in (("A", pass_a), ("B", pass_b), ("C", pass_c), ("D", pass_d)):
            produced = producer()
            print(f"pass {name}: {len(produced)} trials", flush=True)
            write_jsonl(out / f"pass_{name}.jsonl", produced)
            records.extend(produced)
        write_jsonl(out / "all_trials.jsonl", records)
        (out / "summary.json").write_text(json.dumps(summarize(records), indent=2, sort_keys=True) + "\n")
        print(json.dumps(summarize(records), indent=2, sort_keys=True))

    if args.stage in ("scaling", "all"):
        scaled = scaling()
        (out / "scaling.json").write_text(json.dumps(scaled, indent=2, sort_keys=True) + "\n")
        print(json.dumps(scaled, indent=2, sort_keys=True))

    if args.stage in ("economics", "all"):
        scaled = json.loads((out / "scaling.json").read_text())
        records = [json.loads(line) for line in (out / "all_trials.jsonl").read_text().splitlines()]
        analysis = economics(scaled, records)
        (out / "economics.json").write_text(json.dumps(analysis, indent=2, sort_keys=True) + "\n")
        print(json.dumps(analysis, indent=2, sort_keys=True))

    if args.stage in ("holdout", "all"):
        measured = holdout()
        (out / "holdout.json").write_text(json.dumps(measured, indent=2, sort_keys=True) + "\n")
        print(json.dumps(measured["aggregate"], indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
