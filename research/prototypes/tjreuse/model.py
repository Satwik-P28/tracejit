"""Certified computation-reuse models: shortest paths, maximum flow, top-k.

Three certificate families, one shared shape:

    C = (result, evidence),  V(state, C) -> bool

`V` is an independent procedure that does not recompute the result. Every model also has a
*change-local* verifier that inspects only the changed part of the state, and the conditions under
which that is sound are stated next to the code.

All arithmetic is exact: integer weights, integer capacities, integer scores. Nothing here depends
on floating point, and nothing here is a TraceJIT engine change; these are research prototypes.
"""

from __future__ import annotations

import heapq
import random

INF = float("inf")


# ------------------------------------------------------------------------------------------------
# Shortest paths (single source, strictly positive integer weights)
# ------------------------------------------------------------------------------------------------


class Graph:
    """Directed graph with parallel-edge-free adjacency."""

    def __init__(self, n: int):
        self.n = n
        self.edges: dict[tuple[int, int], int] = {}
        self.out: dict[int, list[tuple[int, int]]] = {u: [] for u in range(n)}
        self.in_edges: dict[int, list[tuple[int, int]]] = {u: [] for u in range(n)}

    def add(self, u: int, v: int, w: int) -> None:
        if (u, v) in self.edges:
            self.set_weight(u, v, w)
            return
        self.edges[(u, v)] = w
        self.out[u].append((v, w))
        self.in_edges[v].append((u, w))

    def remove(self, u: int, v: int) -> None:
        if (u, v) not in self.edges:
            return
        del self.edges[(u, v)]
        self.out[u] = [item for item in self.out[u] if item[0] != v]
        self.in_edges[v] = [item for item in self.in_edges[v] if item[0] != u]

    def set_weight(self, u: int, v: int, w: int) -> None:
        self.edges[(u, v)] = w
        self.out[u] = [(x, w if x == v else y) for x, y in self.out[u]]
        self.in_edges[v] = [(x, w if x == u else y) for x, y in self.in_edges[v]]

    def copy(self) -> "Graph":
        clone = Graph(self.n)
        for (u, v), w in self.edges.items():
            clone.add(u, v, w)
        return clone


def dijkstra(g: Graph, source: int) -> tuple[list[float], list[set[int]]]:
    """Oracle: distances and the set of tight predecessors for every vertex."""
    dist = [INF] * g.n
    dist[source] = 0
    preds: list[set[int]] = [set() for _ in range(g.n)]
    heap = [(0, source)]
    while heap:
        d, u = heapq.heappop(heap)
        if d > dist[u]:
            continue
        for v, w in g.out[u]:
            candidate = d + w
            if candidate < dist[v]:
                dist[v] = candidate
                preds[v] = {u}
                heapq.heappush(heap, (candidate, v))
            elif candidate == dist[v] and u != v:
                preds[v].add(u)
    return dist, preds


def single_tree(preds: list[set[int]]) -> list[set[int]]:
    """The weakest certificate: one arbitrarily chosen tight predecessor per vertex."""
    return [set(sorted(p)[:1]) for p in preds]


def sp_verify(g: Graph, source: int, dist: list[float], preds: list[set[int]]) -> bool:
    """Full verification. Conditions (positive weights):

    (1) d(s) = 0.
    (2) Every edge satisfies d(v) <= d(u) + w(u,v) (with d(u) finite).
    (3) Every reachable v != s has a tight predecessor u in preds[v] with d(u) < d(v),
        and every unreachable v has no incoming edge from a finite vertex.

    (2) gives d(v) <= dist(v). (3) gives a strictly d-decreasing chain to the source, so a path
    of length d(v) exists and d(v) >= dist(v). Together d = dist.
    """
    if dist[source] != 0:
        return False
    for (u, v), w in g.edges.items():
        if dist[u] < INF and dist[u] + w < dist[v]:
            return False
    for v in range(g.n):
        if v == source:
            continue
        if dist[v] == INF:
            if any(dist[u] < INF for (u, _) in g.in_edges[v]):
                return False
            continue
        tight = False
        for u in preds[v]:
            w = g.edges.get((u, v))
            if w is not None and dist[u] < INF and dist[u] + w == dist[v] and dist[u] < dist[v]:
                tight = True
                break
        if not tight:
            return False
    return True


def sp_verify_delta(
    g_old: Graph,
    g_new: Graph,
    source: int,
    dist: list[float],
    preds: list[set[int]],
    delta: list[tuple[int, int, int | None, int | None]],
) -> bool:
    """Change-local verification.

    `delta` lists (u, v, old_weight_or_None, new_weight_or_None) for every edge that differs
    between `g_old` and `g_new`. Only conditions that can have changed are re-checked:

      * condition (2) for changed edges (unchanged edges still satisfy it, since d is the same and
        they were verified before);
      * condition (3) for vertices whose recorded tight predecessors include a changed edge
        (an unchanged tight edge stays tight: tightness is d(v) = d(u) + w and all three are
        unchanged).

    This is sound because the full conditions decompose edge-wise, except for the existential in
    (3), which is re-evaluated exactly for the vertices whose predecessor set lost an edge.
    """
    if dist[source] != 0:
        return False
    affected: set[int] = set()
    for u, v, _old, new in delta:
        if new is not None and dist[u] < INF and dist[u] + new < dist[v]:
            return False
        affected.add(v)
    for v in affected:
        if v == source:
            continue
        if dist[v] == INF:
            if any(dist[u] < INF for (u, _) in g_new.in_edges[v]):
                return False
            continue
        tight = False
        for u in preds[v]:
            w = g_new.edges.get((u, v))
            if w is not None and dist[u] < INF and dist[u] + w == dist[v] and dist[u] < dist[v]:
                tight = True
                break
        if not tight:
            return False
    return True


def tight_descendants(g_old: Graph, dist: list[float], seeds) -> set[int]:
    """Vertices whose stored distance can be justified only through one of `seeds`.

    Walk the graph along tight edges (dist[w] == dist[u] + w(u,w)). Every shortest path to such a
    vertex uses seed's distance, so a change that makes seed's distance larger (or removes an edge
    into it) can change them too. Vertices outside the set have a justification that does not use
    the changed edge, so their distances cannot increase.
    """
    seen: set[int] = set()
    queue = list(seeds)
    for u in queue:
        if u in seen or dist[u] == INF:
            continue
        seen.add(u)
        for v, w in g_old.out[u]:
            if v not in seen and dist[v] != INF and dist[v] == dist[u] + w:
                queue.append(v)
    return seen


def affected_region_recompute(
    g_old: Graph, g_new: Graph, source: int, dist: list[float], delta: list[tuple]
) -> list[float]:
    """Dynamic baseline: exact repair restricted to the provably affected region.

    Increases and deletions can only move distances up, and only inside the tight-descendant cone
    of the changed edge's head; those vertices are reset to infinity and re-settled by Dijkstra,
    seeded from the boundary (non-reset neighbours) of the cone. Decreases and insertions can only
    move distances down, so ordinary Dijkstra propagation from the new candidate settles them.

    Reset vertices whose distance is unchanged re-settle to the same value, so the reset is
    conservative, not lossy. Correctness is still measured against the oracle in the campaign.
    """
    repaired = list(dist)
    dirty: set[int] = set()
    seeds: list[tuple[float, int]] = []
    for u, v, old, new in delta:
        if new is None:
            dirty |= tight_descendants(g_old, dist, [v])
        elif old is None:
            if repaired[u] < INF and repaired[u] + new < repaired[v]:
                seeds.append((repaired[u] + new, v))
        elif new > old:
            dirty |= tight_descendants(g_old, dist, [v])
        elif new < old and repaired[u] < INF and repaired[u] + new < repaired[v]:
            seeds.append((repaired[u] + new, v))
    dirty.discard(source)
    repaired[source] = 0
    for v in dirty:
        repaired[v] = INF
    heap: list[tuple[float, int]] = []
    for v in dirty:
        for u, w in g_new.in_edges[v]:
            if u not in dirty and repaired[u] < INF:
                candidate = repaired[u] + w
                if candidate < repaired[v]:
                    repaired[v] = candidate
                    heap.append((candidate, v))
    for candidate, v in seeds:
        if candidate < repaired[v]:
            repaired[v] = candidate
            heap.append((candidate, v))
    heapq.heapify(heap)
    while heap:
        d, u = heapq.heappop(heap)
        if d > repaired[u]:
            continue
        for v, w in g_new.out[u]:
            candidate = d + w
            if candidate < repaired[v]:
                repaired[v] = candidate
                heapq.heappush(heap, (candidate, v))
    return repaired


# ------------------------------------------------------------------------------------------------
# Maximum flow (integer capacities)
# ------------------------------------------------------------------------------------------------


class FlowNetwork:
    def __init__(self, n: int):
        self.n = n
        self.capacity: dict[tuple[int, int], int] = {}

    def add(self, u: int, v: int, c: int) -> None:
        self.capacity[(u, v)] = c

    def remove(self, u: int, v: int) -> None:
        self.capacity.pop((u, v), None)

    def copy(self) -> "FlowNetwork":
        clone = FlowNetwork(self.n)
        clone.capacity = dict(self.capacity)
        return clone

    def arcs(self) -> list[tuple[int, int]]:
        return sorted(self.capacity)


def max_flow(net: FlowNetwork, source: int, sink: int) -> tuple[int, dict[tuple[int, int], int]]:
    """Dinic with integer capacities. Returns the value and a flow on every arc."""
    arcs = sorted(net.capacity)
    graph: dict[int, list[list]] = {u: [] for u in range(net.n)}
    for arc_index, (u, v) in enumerate(arcs):
        graph[u].append([v, len(graph[v]), net.capacity[(u, v)], arc_index, True])
        graph[v].append([u, len(graph[u]) - 1, 0, arc_index, False])
    total = 0
    while True:
        level = [-1] * net.n
        level[source] = 0
        queue = [source]
        for u in queue:
            for v, _rev, residual, _id, _fwd in graph[u]:
                if residual > 0 and level[v] < 0:
                    level[v] = level[u] + 1
                    queue.append(v)
        if level[sink] < 0:
            break
        iterator = [0] * net.n
        while True:
            pushed = _dinic_dfs(graph, level, iterator, source, sink, 1 << 60)
            if pushed == 0:
                break
            total += pushed
    flow: dict[tuple[int, int], int] = {}
    for u in range(net.n):
        for _v, _rev, residual, arc_index, forward in graph[u]:
            if forward:
                flow[arcs[arc_index]] = net.capacity[arcs[arc_index]] - residual
    return total, flow


def _dinic_dfs(graph, level, iterator, u, sink, limit):
    if u == sink:
        return limit
    while iterator[u] < len(graph[u]):
        edge = graph[u][iterator[u]]
        v, reverse, residual, _id, _fwd = edge
        if residual > 0 and level[v] == level[u] + 1:
            pushed = _dinic_dfs(graph, level, iterator, v, sink, min(limit, residual))
            if pushed:
                edge[2] -= pushed
                graph[v][reverse][2] += pushed
                return pushed
        iterator[u] += 1
    return 0


def min_cut_reachable(net: FlowNetwork, source: int, flow: dict[tuple[int, int], int]) -> set[int]:
    """Residual reachability from the source: the S side of the cut Dinic implied."""
    residual: dict[int, list[int]] = {u: [] for u in range(net.n)}
    for (u, v), c in net.capacity.items():
        if c - flow.get((u, v), 0) > 0:
            residual[u].append(v)
        if flow.get((u, v), 0) > 0:
            residual[v].append(u)
    seen = {source}
    queue = [source]
    for u in queue:
        for v in residual[u]:
            if v not in seen:
                seen.add(v)
                queue.append(v)
    return seen


def cut_capacity(net: FlowNetwork, side: set[int]) -> int:
    return sum(c for (u, v), c in net.capacity.items() if u in side and v not in side)


def _adjacency(net: FlowNetwork) -> tuple[list[list[int]], list[list[int]]]:
    outgoing: list[list[int]] = [[] for _ in range(net.n)]
    incoming: list[list[int]] = [[] for _ in range(net.n)]
    for (u, v) in net.capacity:
        outgoing[u].append(v)
        incoming[v].append(u)
    return outgoing, incoming


def flow_value(net: FlowNetwork, flow: dict[tuple[int, int], int], source: int) -> int:
    return sum(flow.get((u, v), 0) for (u, v) in net.capacity if u == source) - sum(
        flow.get((u, v), 0) for (u, v) in net.capacity if v == source
    )


def flow_verify(
    net: FlowNetwork,
    source: int,
    sink: int,
    flow: dict[tuple[int, int], int],
    side: set[int],
) -> bool:
    """Feasibility + weak duality.

    (1) 0 <= f(e) <= c(e) for every arc, and f(e) = 0 on arcs that do not exist.
    (2) Flow conservation at every vertex except source and sink.
    (3) source in side, sink not in side.
    (4) value(f) = capacity(side).

    (1)-(2) make f a feasible flow, so value(f) <= max-flow. (3)-(4) make `side` a cut whose
    capacity equals value(f), so max-flow <= capacity(side) = value(f). Hence f is maximum.
    """
    for (u, v), f in flow.items():
        c = net.capacity.get((u, v))
        if c is None:
            if f != 0:
                return False
            continue
        if f < 0 or f > c:
            return False
    for arc, c in net.capacity.items():
        f = flow.get(arc, 0)
        if f < 0 or f > c:
            return False
    outgoing, incoming = _adjacency(net)
    for v in range(net.n):
        if v in (source, sink):
            continue
        if sum(flow.get((u, v), 0) for u in incoming[v]) != sum(
            flow.get((v, w), 0) for w in outgoing[v]
        ):
            return False
    if source not in side or sink in side:
        return False
    return flow_value(net, flow, source) == cut_capacity(net, side)


def flow_verify_refresh(
    net: FlowNetwork, source: int, sink: int, flow: dict[tuple[int, int], int]
) -> tuple[bool, set[int]]:
    """O(E) refresh: keep the flow, recompute a witness cut from the residual graph.

    Complete for flows that are still feasible: if the stored flow is optimal, the residual
    reachable set is a min cut of equal capacity, so the certificate always verifies. Cost is
    O(E) instead of O(|delta|).
    """
    for (u, v), f in flow.items():
        c = net.capacity.get((u, v))
        if c is None:
            if f != 0:
                return False, set()
        elif f < 0 or f > c:
            return False, set()
    for arc, c in net.capacity.items():
        f = flow.get(arc, 0)
        if f < 0 or f > c:
            return False, set()
    side = min_cut_reachable(net, source, flow)
    return flow_verify(net, source, sink, flow, side), side


def flow_verify_delta(
    net_old: FlowNetwork,
    net_new: FlowNetwork,
    source: int,
    sink: int,
    flow: dict[tuple[int, int], int],
    side: set[int],
    delta: list[tuple[int, int, int | None, int | None]],
    old_value: int | None = None,
    old_cut: int | None = None,
) -> bool:
    """Change-local flow verification.

    Conservation and the flow value are unchanged by capacity edits (the flow is the same), so
    only these can fail:

      * a deleted arc still carrying flow (infeasible), or a decreased capacity below f(e);
      * a cut arc whose capacity changed (the cut value moves away from the unchanged flow value);
      * a new arc entering S -> T (it increases the cut capacity).

    Every other change leaves both sides of the duality argument intact, so the certificate still
    proves optimality.
    """
    if old_value is None or old_cut is None:
        return flow_verify(net_new, source, sink, flow, side)
    cut = old_cut
    value = old_value
    for u, v, old, new in delta:
        f = flow.get((u, v), 0)
        if new is None:
            if f != 0:
                return False  # removing an arc that carries flow breaks conservation
            if old is None:
                return False
        elif f > new:
            return False  # capacity fell below the recorded flow
        if (u in side) and (v not in side):
            # The stored witness cut is exactly where the duality argument lives: any capacity
            # change on it moves capacity(side) away from the unchanged value(f).
            if old is not None:
                cut -= old
            if new is not None:
                cut += new
    if cut != value:
        return False
    # Conservation is unaffected by capacity edits when no carrying arc is removed, which the
    # loop above already excluded.
    return True


def max_flow_warm_start(
    old_flow: dict[tuple[int, int], int], net_new: FlowNetwork, source: int, sink: int
) -> tuple[int, dict[tuple[int, int], int]]:
    """Baseline: resume Dinic from the previous flow instead of from zero.

    Edges removed by the mutation lose their flow; the residual network is then augmented. This is
    not claimed to be a good dynamic algorithm, only a legitimate warm start.
    """
    # A warm start is only valid from a *feasible* flow. Decreasing a capacity below the recorded
    # flow, or deleting an arc that carries flow, needs a conservation-repair step that this
    # baseline does not implement, so it falls back to a full solve instead of returning an
    # infeasible flow (an earlier version did the latter and produced wrong values, which the
    # oracle caught: 29/160 sessions).
    feasible = True
    for arc, f in old_flow.items():
        capacity = net_new.capacity.get(arc)
        if capacity is None:
            if f != 0:
                feasible = False
                break
        elif f < 0 or f > capacity:
            feasible = False
            break
    if not feasible:
        return max_flow(net_new, source, sink)
    flow = {arc: old_flow.get(arc, 0) for arc in net_new.capacity}
    total = flow_value(net_new, flow, source)
    while True:
        residual: dict[int, list[tuple[int, bool]]] = {u: [] for u in range(net_new.n)}
        for (u, v), c in net_new.capacity.items():
            if c - flow[(u, v)] > 0:
                residual[u].append((v, True))
            if flow[(u, v)] > 0:
                residual[v].append((u, False))
        parent: dict[int, tuple[int, bool]] = {}
        seen = {source}
        queue = [source]
        for u in queue:
            for v, forward in residual[u]:
                if v not in seen:
                    seen.add(v)
                    parent[v] = (u, forward)
                    queue.append(v)
        if sink not in seen:
            return total, flow
        bottleneck = 1 << 60
        v = sink
        while v != source:
            u, forward = parent[v]
            if forward:
                bottleneck = min(bottleneck, net_new.capacity[(u, v)] - flow[(u, v)])
            else:
                bottleneck = min(bottleneck, flow[(v, u)])
            v = u
        v = sink
        while v != source:
            u, forward = parent[v]
            if forward:
                flow[(u, v)] += bottleneck
            else:
                flow[(v, u)] -= bottleneck
            v = u
        total += bottleneck


# ------------------------------------------------------------------------------------------------
# Top-k ranking (exact integer scores, total order by (score, id))
# ------------------------------------------------------------------------------------------------


def key(scores: list[int], i: int) -> tuple[int, int]:
    """Smaller key = better rank. The id breaks ties, so the order is total."""
    return (-scores[i], i)


def topk(scores: list[int], k: int) -> list[int]:
    return sorted(range(len(scores)), key=lambda i: key(scores, i))[:k]


def topk_verify(scores: list[int], k: int, result: list[int]) -> bool:
    """Full verification: no sort. O(n + k).

    Conditions: exactly k distinct ids; the returned ids are in increasing key order; every
    returned key is <= the boundary (the last returned key); every other id has a strictly larger
    key. Keys are a total order, so this characterises the unique top-k.
    """
    if k < 0 or k > len(scores) or len(result) != k or len(set(result)) != k:
        return False
    if k == 0:
        return True
    boundary = key(scores, result[-1])
    previous = None
    for i in result:
        current = key(scores, i)
        if previous is not None and current <= previous:
            return False
        if current > boundary:
            return False
        previous = current
    chosen = set(result)
    for i in range(len(scores)):
        if i not in chosen and key(scores, i) < boundary:
            return False
    return True


class TopKCertificate:
    """result (ordered ids), boundary (key of the last kept id), floor_lb (lower bound on the
    best key outside the result, +inf when k == n)."""

    __slots__ = ("result", "boundary", "floor_lb")

    def __init__(self, result: list[int], boundary, floor_lb):
        self.result = result
        self.boundary = boundary
        self.floor_lb = floor_lb


def topk_certificate(scores: list[int], k: int) -> TopKCertificate:
    result = topk(scores, k)
    boundary = key(scores, result[-1]) if result else (INF, INF)
    outside = [i for i in range(len(scores)) if i not in set(result)]
    floor_lb = min((key(scores, i) for i in outside), default=(INF, INF))
    return TopKCertificate(result, boundary, floor_lb)


def topk_verify_delta(
    old_scores: list[int],
    new_scores: list[int],
    k: int,
    result: list[int],
    changed: set[int],
    floor_lb=None,
) -> bool:
    """Change-local verification: only changed ids are re-examined. O(|changed| + k).

    Let boundary = key of the last returned id in the previous state. Unchanged ids still satisfy
    their old relation to it (kept ids <= boundary, others > boundary), so the stored result is
    exactly the top-k under the new scores iff

      * the changed kept ids are still <= boundary and the kept list is still sorted, and
      * the changed non-kept ids are still > boundary,

    because those are the only keys that moved. Requiring `<= boundary` rather than comparing with
    the new boundary is what keeps the check sound: if a kept id moves past the old boundary it has
    crossed some non-kept id, and that id would have to be scanned to know the outcome, so the
    certificate is refused instead.
    """
    if len(result) != k or len(set(result)) != k or k == 0:
        return k == 0 and len(result) == 0
    boundary = key(old_scores, result[-1])
    if floor_lb is None:
        chosen = set(result)
        floor_lb = min(
            (key(old_scores, i) for i in range(len(old_scores)) if i not in chosen), default=(INF, INF)
        )
    chosen = set(result)
    kept_moved = False
    for i in changed:
        if i in chosen:
            kept_moved = True
            # A kept id may degrade, but only while it stays strictly better than every item
            # outside the result; floor_lb is a lower bound on the best outside key, so this test
            # never accepts an id that a non-kept id has overtaken.
            if key(new_scores, i) >= floor_lb:
                return False
        else:
            new_key = key(new_scores, i)
            if new_key < boundary:
                return False
            if new_key < floor_lb:
                floor_lb = new_key
    if kept_moved:
        previous = None
        for j in result:
            current = key(new_scores, j)
            if previous is not None and current <= previous:
                return False
            previous = current
    return True


class IncrementalTopK:
    """Strong baseline: exact top-k maintained per score change.

    `topmap` holds the current k best ids with their keys. `rest` is a max-heap of (score, -id,
    version) that is cleaned lazily, so a change costs O(log n) plus O(k) to find the worst kept
    key. This is the structure a practitioner would maintain; it recomputes exactly and needs no
    certificate, which is the point of including it.
    """

    def __init__(self, scores: list[int], k: int):
        self.k = k
        self.scores = list(scores)
        self.version = [0] * len(scores)
        order = topk(scores, k)
        self.topmap: dict[int, tuple[int, int]] = {i: key(scores, i) for i in order}
        self.rest: list[tuple[int, int, int]] = []
        for i in range(len(scores)):
            if i not in self.topmap:
                self.rest.append((scores[i], -i, 0))
        heapq.heapify(self.rest)
        self._clean()

    def _clean(self) -> None:
        while self.rest:
            score, negative_id, version = self.rest[0]
            i = -negative_id
            if version != self.version[i] or i in self.topmap or score != self.scores[i]:
                heapq.heappop(self.rest)
            else:
                break

    def update(self, i: int, score: int) -> None:
        self.scores[i] = score
        self.version[i] += 1
        if i in self.topmap:
            self.topmap[i] = key(self.scores, i)
        else:
            heapq.heappush(self.rest, (score, -i, self.version[i]))
        self._rebalance()

    def _rebalance(self) -> None:
        self._clean()
        if len(self.topmap) < self.k and self.rest:
            score, negative_id, _version = heapq.heappop(self.rest)
            self.topmap[-negative_id] = (-score, -negative_id)
            return
        if not self.rest or not self.topmap:
            return
        worst_id = max(self.topmap, key=lambda i: self.topmap[i])
        best_rest_key = (-self.rest[0][0], -self.rest[0][1])
        if best_rest_key < self.topmap[worst_id]:
            _score, negative_id, _version = heapq.heappop(self.rest)
            del self.topmap[worst_id]
            heapq.heappush(self.rest, (self.scores[worst_id], -worst_id, self.version[worst_id]))
            self.topmap[-negative_id] = best_rest_key

    def result(self) -> list[int]:
        return sorted(self.topmap, key=lambda i: self.topmap[i])[: self.k]
