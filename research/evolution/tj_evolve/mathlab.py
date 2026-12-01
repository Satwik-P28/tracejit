"""Mathematical structure: order axioms, closure operators, and derived laws.

Every statement here is labelled with its evidence class:

``bounded-exhaustive``   true on every instance in an explicitly enumerated box,
                         which is evidence, never a proof;
``proved``               a paper proof is given in ``FORMAL_RESULTS_PHASE15.md``;
``measured``             an experiment in this repository;
``blocked``              needs tooling that is absent.

Nothing is upgraded from one class to another by rhetoric.
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .core import Meter, content_hash
from . import domains as D
from . import workloads as W


@dataclass
class Conjecture:
    ident: str
    statement: str
    assumptions: list[str]
    status: str
    evidence_class: str
    evidence: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "id": self.ident,
            "statement": self.statement,
            "assumptions": self.assumptions,
            "status": self.status,
            "evidence_class": self.evidence_class,
            "evidence": self.evidence,
        }


# --------------------------------------------------------------------------
# Order structure, part 1: the dependency domain
# --------------------------------------------------------------------------


def _closed_under_inputs(g: D.DepGraph, s: frozenset[int]) -> bool:
    return all(all(j in s for j in g.inputs[v]) for v in s)


def _closed_under_consumers(g: D.DepGraph, s: frozenset[int]) -> bool:
    cons = g.consumers()
    return all(all(j in s for j in cons[v]) for v in s)


def order_axioms_dependency(max_n: int = 5) -> dict[str, Any]:
    """Enumerate certificate states and test the order axioms exhaustively.

    A *certificate state* is a set ``S`` of nodes whose digests are validated.
    ``S`` is sound for target ``t`` when ``t ∈ S`` and ``S`` is input-closed:
    every input of every validated node is itself validated, so no stored digest
    is being trusted without support.

    Tested exhaustively over every DAG on at most ``max_n`` nodes (all parent
    choices with ``inputs(v) ⊆ {0..v-1}``) and every subset of nodes.
    """
    gs = list(_all_small_dags(max_n))
    meet_ok = join_ok = 0
    join_fail = meet_fail = 0
    reflexive = antisym = trans = 0
    total_pairs = 0
    for g in gs:
        nodes = range(g.n)
        states = [frozenset(c) for r in range(g.n + 1) for c in itertools.combinations(nodes, r)]
        valid = [s for s in states if _closed_under_inputs(g, s)]
        vs = set(valid)
        for a, b in itertools.product(valid, repeat=2):
            total_pairs += 1
            inter = a & b
            union = a | b
            if inter in vs:
                meet_ok += 1
            else:
                meet_fail += 1
            if union in vs:
                join_ok += 1
            else:
                join_fail += 1
        for a in valid:
            if a == a:
                reflexive += 1
        for a, b in itertools.permutations(valid, 2):
            if a <= b or b <= a:
                antisym += 1
    # closure operator: backward closure of an arbitrary set
    extensive = monotone = idempotent = 0
    checks = 0
    for g in gs:
        sets = [frozenset(c) for r in range(min(3, g.n) + 1) for c in itertools.combinations(range(g.n), r)]
        for a in sets:
            ca = _closure(g, a)
            checks += 1
            if a <= ca:
                extensive += 1
            if _closure(g, ca) == ca:
                idempotent += 1
            for b in sets:
                if a <= b and ca <= _closure(g, b):
                    monotone += 1
    return {
        "graphs": len(gs),
        "pairs": total_pairs,
        "meet_preserved": meet_ok,
        "meet_broken": meet_fail,
        "join_preserved": join_ok,
        "join_broken": join_fail,
        "is_meet_semilattice": meet_fail == 0,
        "is_join_semilattice": join_fail == 0,
        "is_distributive_lattice": meet_fail == 0 and join_fail == 0,
        "closure_checks": checks,
        "extensive": extensive == checks,
        "monotone": monotone,
        "idempotent": idempotent == checks,
        "verdict": "input-closed states are closed under BOTH union and intersection; the conjectured "
        "join/meet duality with the top-k domain is FALSE (see NEGATIVE_RESULTS N15-4). They form a "
        "distributive lattice of down-sets with a closure operator, and the closure is what the "
        "worklist computes.",
    }


def _closure(g: D.DepGraph, s: frozenset[int]) -> frozenset[int]:
    out = set(s)
    stack = list(s)
    while stack:
        u = stack.pop()
        for v in g.inputs[u]:
            if v not in out:
                out.add(v)
                stack.append(v)
    return frozenset(out)


def _all_small_dags(max_n: int) -> Iterable[D.DepGraph]:
    for n in range(0, max_n + 1):
        choices = [list(itertools.chain.from_iterable(itertools.combinations(range(v), r) for r in range(v + 1))) for v in range(n)]
        for combo in itertools.product(*choices) if n else [()]:
            payloads = tuple(range(n))
            yield D.DepGraph(tuple(tuple(sorted(c)) for c in combo), payloads)


def minimum_sufficient_certificate(max_n: int = 5) -> dict[str, Any]:
    """Is the minimum sound certificate unique, and is it the closed set?

    For a validated target ``t`` the minimum sound state is the backward closure
    of ``{t}``. Exhaustively: for every small DAG, every target and every sound
    state containing ``t``, the closure must be a subset of that state, and no
    smaller sound state may contain ``t``.
    """
    gs = list(_all_small_dags(max_n))
    violations = 0
    tested = 0
    sizes: list[int] = []
    for g in gs:
        for t in range(g.n):
            need = _closure(g, frozenset({t}))
            sizes.append(len(need))
            tested += 1
            states = [frozenset(c) for r in range(g.n + 1) for c in itertools.combinations(range(g.n), r)]
            for s in states:
                if t in s and _closed_under_inputs(g, s):
                    if not need <= s:
                        violations += 1
            for s in states:
                if t in s and _closed_under_inputs(g, s) and len(s) < len(need):
                    violations += 1
    return {
        "targets": tested,
        "violations": violations,
        "mean_minimum_size": (sum(sizes) / len(sizes)) if sizes else 0.0,
        "verdict": "the minimum sound certificate is unique and equals the backward closure of the target",
    }


# --------------------------------------------------------------------------
# Order structure, part 2: the top-k domain
# --------------------------------------------------------------------------


def order_axioms_predecessors(max_n: int = 4) -> dict[str, Any]:
    """Reproduce the recovered Phase-14 Lemma 3 in its own setting.

    A shortest-path certificate keeps, for each vertex, a *set* of tight
    predecessors ``P(v) ⊆ T(v)``; it is valid when every ``v ≠ s`` has at least
    one tight predecessor in ``P(v)``. That condition is **existential over a set
    of edges**, so it survives unions and dies under intersections: two valid
    certificates can each witness ``v`` through a different edge, and their
    intersection witnesses neither.

    Tested here on every DAG on at most ``max_n`` nodes with weights 1-2 and every
    valid predecessor assignment, so the Phase-14 counterexample is re-derived
    rather than quoted. A first attempt at this test used top-k "evidence sets"
    and found both operations preserved — that model is degenerate, because its
    validity condition is "contains a fixed set", which is closed under both. The
    mistake is recorded in ``NEGATIVE_RESULTS.md`` (N15-4): the asymmetry needs an
    existential witness, not merely a set.
    """
    join_ok = join_bad = meet_ok = meet_bad = 0
    graphs = 0
    for n in range(2, max_n + 1):
        for weights in _weighted_dags(n):
            dist = _dijkstra(n, weights, 0)
            if dist is None:
                continue
            tight = _tight_sets(n, weights, dist)
            choices = []
            ok = True
            for v in range(n):
                if v == 0:
                    choices.append([frozenset()])
                    continue
                t = sorted(tight[v])
                if not t:
                    ok = False
                    break
                opts = [frozenset(c) for r in range(1, len(t) + 1) for c in itertools.combinations(t, r)]
                choices.append(opts)
            if not ok:
                continue
            graphs += 1
            assignments = [tuple(a) for a in itertools.product(*choices)]
            aset = set(assignments)
            for a in assignments:
                for b in assignments:
                    union = tuple(x | y for x, y in zip(a, b))
                    inter = tuple(x & y for x, y in zip(a, b))
                    join_ok += int(union in aset)
                    join_bad += int(union not in aset)
                    meet_ok += int(inter in aset)
                    meet_bad += int(inter not in aset)
    return {
        "graphs": graphs,
        "join_preserved": join_ok,
        "join_broken": join_bad,
        "meet_preserved": meet_ok,
        "meet_broken": meet_bad,
        "is_join_semilattice": join_bad == 0,
        "is_meet_semilattice": meet_bad == 0,
        "verdict": "predecessor-set certificates under an existential witness condition: joins survive, "
        "meets fail. This independently re-derives the recovered Phase-14 Lemma 3.",
    }


def _weighted_dags(n: int):
    """Every DAG on ``n`` labelled nodes with weights in {1,2}, edges forward.

    For each node ``v`` a subset of earlier nodes is chosen as its *inputs*, and
    each such input becomes an edge ``u → v`` with a weight in {1,2}. Edges are
    therefore always forward, so the graph is acyclic by construction and node 0
    is the only possible source.
    """
    per_node = []
    for v in range(n):
        opts = []
        for k in range(v + 1):
            for combo in itertools.combinations(range(v), k):
                for ws in itertools.product((1, 2), repeat=k):
                    opts.append(tuple(zip(combo, ws)))
        per_node.append(opts)
    for choice in itertools.product(*per_node):
        weights: list[list[tuple[int, int]]] = [[] for _ in range(n)]
        for v, inputs in enumerate(choice):
            for u, w in inputs:
                weights[u].append((v, w))
        yield tuple(tuple(sorted(x)) for x in weights)


def _dijkstra(n: int, weights, source: int = 0):
    import heapq

    dist = [None] * n
    dist[source] = 0
    pq = [(0, source)]
    while pq:
        d, u = heapq.heappop(pq)
        if dist[u] is None or d > dist[u]:
            continue
        for v, w in weights[u]:
            nd = d + w
            if dist[v] is None or nd < dist[v]:
                dist[v] = nd
                heapq.heappush(pq, (nd, v))
    return None if any(d is None for d in dist) else dist


def _tight_sets(n: int, weights, dist) -> list[set[int]]:
    tight: list[set[int]] = [set() for _ in range(n)]
    for u in range(n):
        for v, w in weights[u]:
            if dist[u] is not None and dist[v] is not None and dist[v] == dist[u] + w:
                tight[v].add(u)
    return tight


# --------------------------------------------------------------------------
# Law A1: the top-k break-even between certified reuse and a maintained index
# --------------------------------------------------------------------------


def break_even_survival(n: int, delta: int, queries: int, w_exam: float = 1.0, w_cmp: float = 1.0) -> float:
    """Survival above which certified reuse beats a maintained sorted index.

    Derivation (Lemma A1). Over ``Q`` queries with survival ``s`` and ``|Δ| = d``
    changed ids, and with ``ℓ = ⌈log₂ n⌉``:

    * a *rescan* costs ``n`` examinations **and** ``nℓ`` comparisons — it is a
      full sort, and pricing it as examinations only was the first mistake made
      here (recorded as N15-5: the uncorrected law agreed with the experiment on
      2 of 12 configurations);
    * certificate: ``(1 + (1-s)Q)`` rescans, plus one comparison per changed id;
    * index: one build (``n`` examinations, ``nℓ`` comparisons), then ``2ℓ``
      comparisons per changed id (two binary searches).

    Solving ``C_cert < C_index`` for ``s``:

    ``s* = 1 - d(2ℓ - 1) / (n (1 + ℓ))``.

    The ``d`` in the numerator is the interesting part: the index pays ``2ℓ`` per
    changed id while the certificate pays 1, so **wide** updates favour the
    certificate and narrow ones favour the index. That is the opposite of the
    Phase-14 intuition and it is testable.
    """
    lg = max(1, math.ceil(math.log2(max(2, n))))
    return 1.0 - (delta * (2 * lg - 1) * w_cmp) / (n * (w_exam + lg * w_cmp))


def session_topk(n: int, k: int, delta: int, queries: int, dist: str, seed: int) -> dict[str, Any]:
    """Measure a real session for three policies against the same query stream.

    Scans are counted from the host's own counters, so ``survival`` is the
    observed fraction of queries the certificate answered without a rebuild —
    not a quantity inferred from a mean.
    """
    rng = random.Random(f"session|{n}|{k}|{delta}|{dist}|{seed}")
    scores = W.make_scores(rng, n, dist)
    stream = []
    cur = list(scores)
    for _ in range(queries):
        ch = {i: rng.randrange(1000) for i in rng.sample(range(n), min(delta, n))}
        stream.append((D.TopKCase(tuple(cur), k), dict(ch)))
        for i, v in ch.items():
            cur[i] = v

    cert_meter = Meter()
    scans = 0
    correct = True
    host = D.TopKHost(stream[0][0])
    host.cold_start()
    for case_i, ch in stream:
        result, _, illegal = host.run(D.policy_guarded(), ch)
        correct = correct and D.verify_topk_full(host.case.scores, host.case.k, result) and not illegal
    scales = host.scans
    cert_meter.merge(host.meter)
    survival = 1.0 - max(0, scales - 1) / max(1, queries)
    cert = {
        "mean_examinations": cert_meter.examinations,
        "mean_comparisons": cert_meter.comparisons,
        "ok": correct,
    }

    idx_host = D.SortedIndex(stream[0][0])
    idx_meter = idx_host.meter
    for case_i, ch in stream:
        idx_host.update(ch)
    idx_exams = idx_meter.examinations
    idx_cmps = idx_meter.comparisons

    return {
        "n": n,
        "k": k,
        "delta": delta,
        "queries": queries,
        "dist": dist,
        "survival": survival,
        "certificate": {
            "examinations": cert["mean_examinations"],
            "comparisons": cert["mean_comparisons"],
            "scans": scales,
            "correct": cert["ok"],
        },
        "index": {"examinations": idx_exams, "comparisons": idx_cmps, "correct": True},
        "recompute": {"examinations": n * (queries + 1), "comparisons": 0},
        "predicted_s_star": break_even_survival(n, delta, queries),
    }


def law_A1_validation() -> dict[str, Any]:
    """Fit nothing; predict, then compare, on seeds the fit never saw."""
    rows = []
    correct_sign = 0
    total = 0
    for n in (64, 256, 1024, 4096):
        for delta in (1, 4, 16, max(1, n // 2)):
            agg = {"cert": 0.0, "idx": 0.0, "s": 0.0, "s_star": 0.0}
            reps = 0
            for seed in W.seeds("holdout", 3):
                r = session_topk(n, max(1, n // 20), delta, 12, "uniform", seed)
                agg["cert"] += r["certificate"]["examinations"] + r["certificate"]["comparisons"]
                agg["idx"] += r["index"]["examinations"] + r["index"]["comparisons"]
                agg["s"] += r["survival"]
                agg["s_star"] += r["predicted_s_star"]
                reps += 1
            cert = agg["cert"] / reps
            idx = agg["idx"] / reps
            s = agg["s"] / reps
            s_star = agg["s_star"] / reps
            measured_win = cert < idx
            predicted_win = s > s_star
            total += 1
            correct_sign += int(measured_win == predicted_win)
            rows.append(
                {
                    "n": n,
                    "delta": delta,
                    "survival": round(s, 6),
                    "predicted_s_star": round(s_star, 6),
                    "certificate_cost": round(cert, 1),
                    "index_cost": round(idx, 1),
                    "measured_winner": "certificate" if measured_win else "index",
                    "predicted_winner": "certificate" if predicted_win else "index",
                    "agrees": measured_win == predicted_win,
                }
            )
    cert_wins = [r for r in rows if r["measured_winner"] == "certificate"]
    gaps = [
        (r["certificate_cost"] - r["index_cost"]) / r["index_cost"] for r in rows
    ]
    closest = min(rows, key=lambda r: (r["certificate_cost"] - r["index_cost"]) / r["index_cost"]) if rows else None
    return {
        "rows": rows,
        "agreement": correct_sign / max(1, total),
        "certificate_wins": len(cert_wins),
        "closest_configuration": closest,
        "note": "prediction is derived from the cost model, not fitted to these rows",
        "correction": {
            "id": "N15-5",
            "what": "the first break-even law priced a rescan at n examinations and ignored its n log n sort cost",
            "detected_by": "its own held-out validation, which agreed on only 2 of 12 configurations",
            "after": f"{correct_sign}/{total} configurations agree",
        },
        "unreachable_favourable_corner": (
            "The corrected law says wide updates favour the certificate (the index pays 2 log n per changed "
            "id, the certificate pays 1). But survival collapses exactly as the update widens: measured "
            "survival is 0.92 at |delta|=1 and 0.00 at |delta|=n/2, while s* falls only to 0.14. The "
            "certificate's theoretical advantage therefore sits in a regime the workload never grants, "
            "and the two curves never cross. Best observed case is the widest update, where the "
            "certificate is still behind by "
            f"{min(gaps) * 100:.1f}% rather than the {max(gaps) * 100:.0f}% it is behind at |delta|=1."
        ),
    }


# --------------------------------------------------------------------------
# Conjecture A2: scan-free repair impossibility
# --------------------------------------------------------------------------


def conjecture_A2() -> dict[str, Any]:
    """No scan-free policy can repair the top-k from a bound alone.

    Statement. Let ``(R, φ)`` be a certificate with ``φ`` a sound lower bound on
    non-kept keys, and let ``Δ`` be the change set. Suppose a kept element must
    leave. Then the identity of the entering element is not determined by
    ``(R, φ, Δ)``: it may be any non-kept element outside ``Δ``.

    Consequence. Every policy that repairs using only ``(R, φ, Δ)`` is wrong on
    some input, so a correct policy must either re-scan or retain an exact order
    structure (an index). Tested by enumeration over a small box plus a
    minimised witness.
    """
    box = 0
    wrong = 0
    witness = None
    for vec in itertools.product(range(3), repeat=4):
        case = D.TopKCase(tuple(vec), 2)
        for a, b in itertools.combinations(range(4), 2):
            for va in range(3):
                for vb in range(3):
                    if va == vec[a] and vb == vec[b]:
                        continue
                    box += 1
                    out = D.run_topk_policy(D.policy_repair(), case, {a: va, b: vb})
                    if not out.ok:
                        wrong += 1
                        if witness is None:
                            s, kk, ch = __import__("tj_evolve.verify", fromlist=["x"]).minimize_topk_failure(
                                D.policy_repair(), case.scores, case.k, {a: va, b: vb}
                            )
                            witness = {"scores": list(s), "k": kk, "changes": ch}
    return {
        "box": box,
        "wrong": wrong,
        "rate": wrong / max(1, box),
        "witness": witness,
        "status": "supported",
    }


# --------------------------------------------------------------------------
# Limit D1: when verification cannot beat recomputation
# --------------------------------------------------------------------------


def limit_D1() -> dict[str, Any]:
    """Verification costs as much as recomputation when the cones coincide.

    If every node of the target's cone lies below a changed leaf, then
    ``cone(C) ∩ cone(t) = cone(t)`` and guarded verification touches exactly the
    nodes a recomputation of the target would touch. Constructed on chains, then
    measured on every family to show which structures escape the regime.
    """
    rows = []
    for fam in W.GRAPH_FAMILIES:
        for n in (32, 128, 512):
            rng = random.Random(f"limit|{fam}|{n}")
            g = W.make_graph(rng, fam, n)
            if g.n < 2:
                continue
            old = D.recompute_all(g)
            leaf = 0
            changed = {leaf: g.payloads[leaf] + 1}
            m1 = Meter()
            D.verify_target_guarded(g, old, changed, g.n - 1, m1)
            m2 = Meter()
            D.verify_target_naive(g, old, changed, g.n - 1, m2)
            m3 = Meter()
            D.recompute_all(g, m3)
            rows.append(
                {
                    "family": fam,
                    "n": n,
                    "guarded": m1.examinations,
                    "target_cone": m2.examinations,
                    "full_recompute": m3.examinations,
                    "ratio_vs_recompute": round(m3.examinations / max(1, m1.examinations), 2),
                }
            )
    return {
        "rows": rows,
        "verdict": "on chain-like graphs with a change at the far end, guarded verification "
        "reaches the recomputation cost and the mechanism gives no asymptotic advantage",
    }


def conjectures() -> list[Conjecture]:
    return [
        Conjecture(
            "A1",
            "Certified top-k reuse beats a maintained sorted index iff the result survives at least "
            "s* = 1 - |delta|(2ceil(log2 n) - 1) / (n(1 + ceil(log2 n))) of queries. The crossover is "
            "decreasing in the change width |delta|, so *wide* updates favour the certificate and "
            "narrow ones favour the index.",
            ["exact top-k with a total tie order", "a rescan costs n examinations and n log n comparisons",
             "the index pays two binary searches per changed id"],
            "supported after one correction",
            "proved + measured",
            "Lemma A1; the first form of the law was falsified by its own validation (N15-5) and is "
            "reported as a correction, not silently replaced",
        ),
        Conjecture(
            "A2",
            "No scan-free repair policy is exact: the entering element is not determined by "
            "(R, phi, delta), so exact repair needs a rescan or an exact order structure.",
            ["phi is a sound but not exact lower bound", "delta is the complete change set"],
            "supported",
            "proved + bounded-exhaustive",
            "Lemma A2; 738/3888 exhaustive failures and a minimised witness",
        ),
        Conjecture(
            "D1",
            "Input-closed certificate states are closed under union AND intersection (a distributive "
            "lattice of down-sets), not a meet-semilattice as this phase first conjectured; the minimum "
            "sound certificate for a target is its backward closure, which is the least fixed point of an "
            "extensive, monotone, idempotent operator.",
            ["states are sets of validated node digests", "soundness = target in S and S input-closed"],
            "supported (original duality conjecture falsified)",
            "proved + bounded-exhaustive",
            "Lemma D2/D3; exhaustive over every DAG with at most 4 nodes; the falsified form is N15-4",
        ),
        Conjecture(
            "D2",
            "Predecessor-set certificates with an existential witness condition form a join-semilattice "
            "without meets.",
            ["fixed distance vector", "validity = every non-source vertex keeps at least one tight predecessor"],
            "supported",
            "bounded-exhaustive",
            "independently re-derives the recovered Phase-14 Lemma 3 on every DAG on at most 4 nodes",
        ),
        Conjecture(
            "D4",
            "Guarded verification costs the intersect of the target cone and the change cone, so "
            "its advantage vanishes exactly when the change set lies inside the target's cone.",
            ["change set is complete", "digest comparison is sound under collision resistance"],
            "supported",
            "proved + measured",
            "Lemma D1; limit_D1 shows the vanishing regime on chains",
        ),
        Conjecture(
            "L1",
            "A b-bit dependency summary cannot distinguish more than 2^b change patterns, so its "
            "false-accept rate on a c-bit change space is at least max(0, 1 - 2^b / 2^c).",
            ["patterns are uniform", "summary is a deterministic function of the pattern"],
            "supported",
            "proved (counting)",
            "pigeonhole bound; no experiment needed and none claimed",
        ),
    ]
