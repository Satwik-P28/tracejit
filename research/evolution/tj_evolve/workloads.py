"""Adversarial workload generation and frozen evaluation partitions.

Workloads are generated from a *seed* and a *family name* only: no global
random state, no clock, no environment dependence, so a workload manifest
reproduces exactly. Counterexample search and algorithm evolution are kept
separate: the adversarial generator lives here and is used by both, but the
holdout partition is generated from seed ranges the search never sees and is
committed as a frozen manifest with hashes.
"""

from __future__ import annotations

import random
from dataclasses import dataclass
from typing import Any, Callable, Iterator, Mapping, Sequence

from .core import content_hash
from .domains import DepGraph, TopKCase, topk_key

# --------------------------------------------------------------------------
# Partitions
# --------------------------------------------------------------------------

#: The search may read ``development``; ``validation`` is for candidate
#: selection only; ``holdout`` and ``independent_reproduction`` are touched only
#: by qualified candidates, once. Ranges are disjoint by construction.
PARTITIONS: dict[str, tuple[int, int]] = {
    "development": (1000, 2000),
    "validation": (3000, 3500),
    "holdout": (7000, 7200),
    "independent_reproduction": (9000, 9100),
}


def seeds(partition: str, count: int) -> list[int]:
    lo, hi = PARTITIONS[partition]
    if count > (hi - lo):
        raise ValueError(f"{partition} has only {hi - lo} reserved seeds")
    return [lo + i for i in range(count)]


# --------------------------------------------------------------------------
# Domain A workloads
# --------------------------------------------------------------------------

SCORE_DISTRIBUTIONS = ("uniform", "heavy_tail", "clustered", "near_tie", "two_level", "constant")
CHANGE_PATTERNS = ("single", "small", "medium", "dense", "window", "boundary", "noop")


def make_scores(rng: random.Random, n: int, dist: str, alphabet: int = 1000) -> list[int]:
    if dist == "uniform":
        return [rng.randrange(alphabet) for _ in range(n)]
    if dist == "heavy_tail":
        # Zipf-like: a few dominant elements, a long flat tail.
        out = []
        for _ in range(n):
            if rng.random() < 0.05:
                out.append(alphabet - 1 - rng.randrange(max(1, alphabet // 10)))
            else:
                out.append(rng.randrange(max(1, alphabet // 100)))
        return out
    if dist == "clustered":
        centres = [rng.randrange(alphabet) for _ in range(max(1, n // 20))]
        return [centres[rng.randrange(len(centres))] + rng.randrange(3) for _ in range(n)]
    if dist == "near_tie":
        base = alphabet // 2
        return [base + rng.randrange(2) for _ in range(n)]
    if dist == "two_level":
        return [alphabet - 1 if rng.random() < 0.5 else 0 for _ in range(n)]
    if dist == "constant":
        return [alphabet // 2] * n
    raise ValueError(dist)


def make_changes(
    rng: random.Random,
    scores: Sequence[int],
    k: int,
    pattern: str,
    alphabet: int = 1000,
) -> dict[int, int]:
    n = len(scores)
    if n == 0:
        return {}
    order = sorted(range(n), key=lambda i: (-scores[i], i))
    kept = set(order[:k])
    boundary_pos = min(k, n - 1)
    if pattern == "noop":
        i = rng.randrange(n)
        return {i: scores[i]}
    if pattern == "single":
        ids = [rng.randrange(n)]
    elif pattern == "small":
        ids = rng.sample(range(n), min(4, n))
    elif pattern == "medium":
        ids = rng.sample(range(n), min(32, n))
    elif pattern == "dense":
        ids = rng.sample(range(n), min(max(1, n // 4), n))
    elif pattern == "window":
        start = rng.randrange(max(1, n))
        width = min(n, max(1, n // 8))
        ids = [(start + j) % n for j in range(width)]
    elif pattern == "boundary":
        # Adversarial: churn the elements that sit exactly on the cut.
        lo = max(0, boundary_pos - 2)
        hi = min(n, boundary_pos + 3)
        ids = list(range(lo, hi))
    else:
        raise ValueError(pattern)
    out: dict[int, int] = {}
    for i in ids:
        if pattern == "boundary":
            out[i] = alphabet - 1 - rng.randrange(3)
        else:
            out[i] = rng.randrange(alphabet)
    return out


@dataclass(frozen=True)
class TopKWorkload:
    name: str
    dist: str
    pattern: str
    n: int
    k: int
    seed: int

    def build(self, queries: int = 8) -> list[tuple[TopKCase, Mapping[int, int]]]:
        rng = random.Random(f"topk|{self.seed}|{self.dist}|{self.n}|{self.k}|{self.pattern}")
        scores = make_scores(rng, self.n, self.dist)
        case = TopKCase(tuple(scores), self.k)
        out: list[tuple[TopKCase, Mapping[int, int]]] = []
        cur = scores
        for _ in range(queries):
            ch = make_changes(rng, cur, self.k, self.pattern)
            nxt = list(cur)
            for i, v in ch.items():
                nxt[i] = v
            out.append((TopKCase(tuple(cur), self.k), ch))
            cur = nxt
        return out


def topk_suite(
    dists: Sequence[str] = SCORE_DISTRIBUTIONS,
    patterns: Sequence[str] = CHANGE_PATTERNS,
    sizes: Sequence[tuple[int, int]] = ((0, 0), (1, 1), (1, 0), (8, 3), (32, 8)),
    partition: str = "development",
    per_cell: int = 2,
    queries: int = 6,
) -> list[tuple[TopKCase, Mapping[int, int]]]:
    """A labelled suite: distribution x change pattern x size."""
    out: list[tuple[TopKCase, Mapping[int, int]]] = []
    for si, (n, k) in enumerate(sizes):
        for di, dist in enumerate(dists):
            for pi, pattern in enumerate(patterns):
                for j in range(per_cell):
                    sd = seeds(partition, 1)[0] + si * 1000 + di * 100 + pi * 10 + j
                    wl = TopKWorkload(f"{dist}/{pattern}/{n}x{k}", dist, pattern, n, k, sd)
                    out.extend(wl.build(queries))
    return out


def exhaustive_pairs(alphabet: int = 3, n: int = 4, k: int = 2) -> list[tuple[TopKCase, Mapping[int, int]]]:
    """Every score vector crossed with every *two-element* change.

    The single-change box is not enough to reach the boundary-repair defect: a
    repair needs one kept element to leave *and* a replacement to be wrongly
    chosen, which is inherently a two-change situation. This box is where the
    Phase-14 F4/C3 mechanism is reachable, and it is the reason the search can
    discover it rather than being told about it.
    """
    from itertools import combinations, product

    out: list[tuple[TopKCase, Mapping[int, int]]] = []
    for vec in product(range(alphabet), repeat=n):
        case = TopKCase(tuple(vec), k)
        for a, b in combinations(range(n), 2):
            for va in range(alphabet):
                for vb in range(alphabet):
                    if va == vec[a] and vb == vec[b]:
                        continue
                    out.append((case, {a: va, b: vb}))
    return out


def exhaustive_small_topk(alphabet: int = 3, n: int = 4, k: int = 2) -> list[tuple[TopKCase, Mapping[int, int]]]:
    """Every score vector over a small alphabet, crossed with every single change.

    This is the Stage 2 pass: it is finite, complete for its parameter box, and
    is labelled a *bounded exhaustive result*, never a proof.
    """
    out: list[tuple[TopKCase, Mapping[int, int]]] = []
    from itertools import product

    for vec in product(range(alphabet), repeat=n):
        case = TopKCase(tuple(vec), k)
        for i in range(n):
            for v in range(alphabet):
                if v != vec[i]:
                    out.append((case, {i: v}))
    return out


# --------------------------------------------------------------------------
# Domain D workloads
# --------------------------------------------------------------------------

GRAPH_FAMILIES = ("chain", "layered", "diamond", "wide", "random_dag", "deep_chain", "fork_join")


def make_graph(rng: random.Random, family: str, n: int) -> DepGraph:
    if n <= 0:
        return DepGraph((), ())
    inputs: list[list[int]] = [[] for _ in range(n)]
    if family == "chain":
        for i in range(1, n):
            inputs[i] = [i - 1]
    elif family == "deep_chain":
        for i in range(1, n):
            inputs[i] = [i - 1]
    elif family == "layered":
        width = max(1, int(n ** 0.5))
        for i in range(n):
            layer = i // width
            if layer == 0:
                continue
            prev = [(layer - 1) * width + j for j in range(width)]
            inputs[i] = [j for j in prev if j < i][: max(1, width // 2)]
    elif family == "diamond":
        # wide independent branches over a shared deep suffix: the structure
        # where a *target* is far from a change but shares a long tail.
        third = max(1, n // 3)
        for i in range(1, third):
            inputs[i] = [i - 1]
        for i in range(third, n):
            if i == third:
                inputs[i] = [third - 1]
            else:
                inputs[i] = [i - 1]
        for i in range(third, n):
            if i - third < third - 1:
                inputs[i] = sorted({i - 1, max(0, i - third)})
    elif family == "wide":
        for i in range(1, n):
            inputs[i] = [0]
    elif family == "fork_join":
        fan = max(2, int(n ** 0.5))
        for i in range(1, n):
            if i < fan:
                inputs[i] = [0]
            else:
                src = [j for j in range(1, fan) if j < i]
                inputs[i] = src[:2]
    elif family == "random_dag":
        for i in range(1, n):
            width = min(i, 1 + rng.randrange(3))
            inputs[i] = sorted(rng.sample(range(i), width))
    else:
        raise ValueError(family)
    for i in range(n):
        inputs[i] = tuple(sorted(set(j for j in inputs[i] if j < i)))
    payloads = tuple(rng.randrange(1000) for _ in range(n))
    # The tail half of a layered/chain graph normalizes payloads, so a payload
    # change has a real chance of being a semantic no-op (early cutoff).
    norms = tuple(1 if (i >= n // 2 and family in ("layered", "chain", "fork_join")) else 0 for i in range(n))
    return DepGraph(tuple(tuple(x) for x in inputs), payloads, norms)


def make_leaf_changes(rng: random.Random, g: DepGraph, count: int) -> dict[int, int]:
    leaves = [i for i in range(g.n) if not g.inputs[i]] or list(range(g.n))
    out: dict[int, int] = {}
    for i in rng.sample(leaves, min(count, len(leaves))):
        # half the time make a semantic no-op by flipping parity-preserving value
        if g.norms and g.norms[i] == 1:
            out[i] = g.payloads[i] + 2
        else:
            out[i] = g.payloads[i] + 1 + rng.randrange(7)
    return out


@dataclass(frozen=True)
class DepCase:
    graph: DepGraph
    changed: Mapping[int, int]
    target: int | None


def dep_suite(
    families: Sequence[str] = GRAPH_FAMILIES,
    sizes: Sequence[int] = (0, 1, 2, 8, 32, 128),
    partition: str = "development",
    per_cell: int = 1,
    changes: Sequence[int] = (1, 2, 5),
) -> list[DepCase]:
    out: list[DepCase] = []
    base = seeds(partition, 1)[0]
    for fi, fam in enumerate(families):
        for si, n in enumerate(sizes):
            for ci, c in enumerate(changes):
                for j in range(per_cell):
                    rng = random.Random(f"dep|{base}|{fam}|{n}|{c}|{j}")
                    g = make_graph(rng, fam, n)
                    changed = make_leaf_changes(rng, g, c)
                    # targets: root, a mid node and a leaf
                    targets = [None] if n == 0 else [n - 1, n // 2, 0]
                    out.append(DepCase(g, changed, targets[(fi + si) % len(targets)]))
    return out


# --------------------------------------------------------------------------
# Manifests
# --------------------------------------------------------------------------


def manifest(cases: Sequence[Any], label: str) -> dict[str, Any]:
    """A content-addressed description of a frozen workload set."""
    rows = []
    for c in cases:
        if isinstance(c, tuple):
            case, changes = c
            rows.append({"scores": list(case.scores), "k": case.k, "changes": dict(changes)})
        else:
            g: DepGraph = c.graph
            rows.append(
                {
                    "inputs": [list(x) for x in g.inputs],
                    "payloads": list(g.payloads),
                    "norms": list(g.norms),
                    "changed": dict(c.changed),
                    "target": c.target,
                }
            )
    return {
        "label": label,
        "count": len(rows),
        "digest": content_hash(rows),
        "rows_hash": content_hash(rows),
    }
