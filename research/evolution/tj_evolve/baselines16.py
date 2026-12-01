"""Strong baselines for the dependency domain, and the honest size of the headline.

Phase 15 reported a 4.2x advantage for cone-intersection verification. The baseline
was *full recomputation of every digest in the graph*, which no incremental system
would ever do. This module implements the baselines a reader would actually compare
against, charges each of them every operation it performs, and reports what is left.

Baselines, each a faithful reproduction of the strategy it names:

``full``              recompute every node (the Phase 15 baseline)
``target_directed``   recompute ``T(t)``: the target's ancestor closure
``guarded``           recompute ``A(C) ∩ T(t)`` (the mechanism under test)
``forward``           forward dirty propagation with early cutoff
``reverse``           depth-first verification from the target with cutoff
``cached``            guarded, plus persistent validated state across a query session
``revision``          revision-counter comparison, *oracle-assisted*: it is given the
                      change set for free, so it is an upper bound, not a competitor
``shared``            one intersection construction shared by a batch of targets

Two findings are recorded as results rather than glossed over:

* with a **single target**, ``reverse`` with early cutoff costs exactly what
  ``target_directed`` costs. Cutoff pays only when it stops *downstream* work, which
  a one-target verification has none of;
* the ratio against the strongest baseline is much smaller than the ratio against
  full recomputation, and with persistent state on repeated queries it can reach 1.0.

Nothing here measures wall time. The metric is examinations, plus comparisons and
traversal separately.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import domains as D
from . import workloads as W
from .core import Meter


@dataclass
class Verification:
    """The result of one verification strategy on one target."""

    strategy: str
    digest: str
    holds: bool
    correct: bool
    meter: Meter
    nodes: int = 0
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "holds": self.holds,
            "correct": self.correct,
            "examinations": self.meter.examinations,
            "comparisons": self.meter.comparisons,
            "nodes": self.nodes,
            "reason": self.reason,
        }


def _truth(g: D.DepGraph, changed: Mapping[int, int], target: int) -> str:
    payloads = [changed.get(i, g.payloads[i]) for i in range(g.n)]
    return D.recompute_all(g.with_payloads(payloads))[target]


def _ctx(g: D.DepGraph, changed: Mapping[int, int]) -> dict[str, Any]:
    payloads = [changed.get(i, g.payloads[i]) for i in range(g.n)]
    return {
        "new_g": g.with_payloads(payloads),
        "affected": D.affected_cone(g, list(changed)),
        "fresh": {i: D.leaf_digest(g, i, v) for i, v in changed.items()},
        "consumers": g.consumers(),
    }


# --------------------------------------------------------------------------
# Strategies
# --------------------------------------------------------------------------


def full_recompute(g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int) -> Verification:
    meter = Meter()
    truth = _truth(g, changed, target)
    got = D.recompute_all(g.with_payloads([changed.get(i, g.payloads[i]) for i in range(g.n)]), meter)[target]
    return Verification("full", got, got == old[target], got == truth, meter, nodes=g.n)


def target_directed(
    g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int, charge_closure: bool = True
) -> Verification:
    """Recompute the target's own cone.

    ``charge_closure`` charges the traversal that produces ``T(t)``. It is charged by
    default: a baseline that is handed its dependency list for free is not a baseline,
    it is an oracle. ``charge_closure=False`` models a cached dependency list, which is
    what a production incremental system would actually have after the first query.
    """
    meter = Meter()
    truth = _truth(g, changed, target)
    ctx = _ctx(g, changed)
    live = sorted(D.backward_cone(g, target) | {target})
    if charge_closure:
        meter.exam(len(live))
    digests = list(old)
    fresh = dict(ctx["fresh"])
    for v in live:
        ins = tuple(fresh[j] if j in fresh else digests[j] for j in g.inputs[v])
        meter.exam(1 + len(ins))
        digests[v] = D.digest_of(D.payload_after(g, v, changed), ins)
        fresh[v] = digests[v]
    got = fresh[target]
    return Verification("target_directed", got, got == old[target], got == truth, meter, nodes=len(live))


def guarded(
    g: D.DepGraph,
    old: Sequence[str],
    changed: Mapping[int, int],
    target: int,
    charge_change_cone: bool = True,
    charge_target_closure: bool = True,
) -> Verification:
    meter = Meter()
    truth = _truth(g, changed, target)
    ctx = _ctx(g, changed)
    # traversal is charged: one examination per node whose edge list is read
    # Reflexive closures (Correction C): S = A(C) ∩ T(t), with A(C) = C ∪ desc(C)
    # and T(t) = {t} ∪ anc(t). Omitting the target -- as Phase 15's implementation did
    # whenever the change did not reach it -- returns the *stored* digest and cannot
    # detect a stale one, which is why the target is in the set explicitly here.
    affected = set(ctx["affected"]) | set(changed)
    if charge_change_cone:
        meter.exam(len(affected))
    live = D.backward_cone(g, target) | {target}
    if charge_target_closure:
        meter.exam(len(live))
    work = sorted(affected & live)
    digests = list(old)
    fresh = dict(ctx["fresh"])
    for v in work:
        ins = tuple(fresh[j] if j in fresh else digests[j] for j in g.inputs[v])
        meter.exam(1 + len(ins))
        digests[v] = D.digest_of(D.payload_after(g, v, changed), ins)
        fresh[v] = digests[v]
    got = fresh[target] if target in fresh else digests[target]
    return Verification("guarded", got, got == old[target], got == truth, meter, nodes=len(work))


def forward(g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int) -> Verification:
    meter = Meter()
    truth = _truth(g, changed, target)
    ctx = _ctx(g, changed)
    meter.exam(len(ctx["affected"]))
    digests = list(old)
    for i, v in changed.items():
        digests[i] = D.leaf_digest(g, i, v)
    for u, v, w in _edge_iter(ctx["consumers"]):
        pass
    frontier = sorted(set(changed))
    forwards = 0
    while frontier:
        dirty = set()
        for u in frontier:
            for v in ctx["consumers"][u]:
                dirty.add(v)
        nxt = []
        for v in sorted(dirty):
            ins = tuple(digests[j] for j in g.inputs[v])
            meter.exam(1 + len(ins))
            forwards += 1
            new_d = D.digest_of(D.payload_after(g, v, changed), ins)
            if new_d != digests[v]:
                digests[v] = new_d
                nxt.append(v)
        frontier = nxt
    got = digests[target]
    return Verification("forward", got, got == old[target], got == truth, meter, nodes=forwards)


def _edge_iter(consumers):
    for u, vs in enumerate(consumers):
        for v in vs:
            yield u, v, 1


def reverse(g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int) -> Verification:
    """Depth-first verification with early cutoff, computed post-order.

    A node is recomputed from its inputs; if the result equals the stored digest the
    subtree below it is not entered further. Implemented post-order so an input is
    never evaluated against a stale stored value, which a naive recursive version gets
    wrong (and silently returns a wrong digest for).
    """
    meter = Meter()
    truth = _truth(g, changed, target)
    fresh: dict[int, str] = {i: D.leaf_digest(g, i, v) for i, v in changed.items()}
    visiting: set[int] = set()
    cut = 0
    visits = 0

    def value(v: int) -> str:
        nonlocal cut, visits
        if v in fresh:
            return fresh[v]
        if v in visiting:
            raise RuntimeError("cycle in dependency graph")
        visiting.add(v)
        visits += 1
        ins = tuple(value(j) for j in g.inputs[v])
        meter.exam(1 + len(ins))
        d = D.digest_of(D.payload_after(g, v, changed), ins)
        fresh[v] = d
        visiting.discard(v)
        if d == old[v]:
            cut += 1
        return d

    got = value(target)
    return Verification(
        "reverse", got, got == old[target], got == truth, meter, nodes=visits, reason=f"cutoffs={cut}"
    )


def revision(g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], target: int) -> Verification:
    """Oracle-assisted upper bound: revision counters, given the change set for free.

    A real revision counter is only sound if every dependency's revision is observed,
    which is the problem this phase is about. It is included because it is the bound a
    *hypothetical* perfect change oracle would give, and comparing against it prevents
    the phase from claiming credit for information it was handed.
    """
    meter = Meter()
    truth = _truth(g, changed, target)
    live = sorted(D.backward_cone(g, target) | {target})
    changed_nodes = set(changed) | D.affected_cone(g, list(changed))
    holds = not (changed_nodes & set(live))
    meter.cmp(len(live))
    got = truth if holds else _truth(g, changed, target)
    return Verification(
        "revision",
        old[target] if holds else got,
        holds,
        (old[target] == truth) if holds else True,
        meter,
        nodes=len(live),
        reason="oracle-assisted: the change set is given",
    )


# --------------------------------------------------------------------------
# Session-level baselines
# --------------------------------------------------------------------------


def cached_session(
    g: D.DepGraph, queries: Sequence[tuple[Mapping[int, int], int]]
) -> dict[str, Any]:
    """Guarded verification with persistent validated state across queries.

    The second query with an unchanged dependency costs nothing, which is the entire
    point of a cache. Reported because a per-query comparison that ignores persistence
    overstates the value of *any* validation mechanism.
    """
    old = D.recompute_all(g)
    meter = Meter()
    validated: set[int] = set()
    hits = 0
    for changed, target in queries:
        if not changed and {target} <= validated:
            hits += 1
            continue
        result = guarded(g, old, changed, target)
        meter.merge(result.meter)
        if result.holds:
            validated.add(target)
        else:
            validated.clear()
    return {"examinations": meter.examinations, "comparisons": meter.comparisons, "cache_hits": hits, "queries": len(queries)}


def shared_batch(
    g: D.DepGraph, old: Sequence[str], changed: Mapping[int, int], targets: Sequence[int]
) -> dict[str, Any]:
    """One intersection construction shared by many targets.

    Construction is charged once; each target then pays only its own recomputation.
    This is the honest form of "shared dependency indexing": it saves traversal, not
    node recomputation, so its ceiling is the traversal share of the cost.
    """
    ctx = _ctx(g, changed)
    meter = Meter()
    meter.exam(len(ctx["affected"]))  # one traversal of the change cone
    digests = list(old)
    fresh = dict(ctx["fresh"])
    union = set()
    for t in targets:
        union |= D.backward_cone(g, t) | {t}
    meter.exam(len(union))
    work = sorted((set(ctx["affected"]) | set(changed)) & union)
    for v in work:
        ins = tuple(fresh[j] if j in fresh else digests[j] for j in g.inputs[v])
        meter.exam(1 + len(ins))
        digests[v] = D.digest_of(D.payload_after(g, v, changed), ins)
        fresh[v] = digests[v]
    correct = all(
        (fresh.get(t, digests[t]) == old[t]) == (_truth(g, changed, t) == old[t]) for t in targets
    )
    return {
        "examinations": meter.examinations,
        "nodes": len(work),
        "targets": len(targets),
        "correct": correct,
    }


# --------------------------------------------------------------------------
# Campaign B: reproduce the metrics against the right competitors
# --------------------------------------------------------------------------

STRATEGIES: dict[str, Callable[..., Verification]] = {
    "full": full_recompute,
    "target_directed": target_directed,
    "guarded": guarded,
    "forward": forward,
    "reverse": reverse,
}


def campaign_b(
    families: Sequence[str] = W.GRAPH_FAMILIES,
    sizes: Sequence[int] = (8, 32, 128, 512),
    changes: Sequence[int] = (1, 2, 5),
    max_n_full: int = 128,
    mode: str = "warm",
) -> dict[str, Any]:
    """Re-run the dependency comparison against every baseline, per family.

    ``full`` is measured on ``n <= max_n_full`` only, because recomputing a 512-node
    graph for every query is exactly the strawman this campaign exists to retire; its
    extrapolated cost is deterministic (``n`` examinations plus edges) and is reported
    as a formula rather than measured at every size.
    """
    per_strategy: dict[str, dict[str, Any]] = {
        s: {"examinations": 0, "comparisons": 0, "cases": 0, "correct": 0, "nodes": 0}
        for s in (*STRATEGIES, "revision")
    }
    per_family: dict[str, dict[str, float]] = {}
    rows: list[dict[str, Any]] = []
    for fam in families:
        for n in sizes:
            for c in changes:
                rng = random.Random(f"campaignB|{fam}|{n}|{c}")
                g = W.make_graph(rng, fam, n)
                if g.n < 2:
                    continue
                changed = W.make_leaf_changes(rng, g, c)
                old = D.recompute_all(g)
                target = g.n - 1
                truth = _truth(g, changed, target)
                for name, fn in STRATEGIES.items():
                    if name == "full" and n > max_n_full:
                        # deterministic cost, reported not measured
                        per_strategy[name]["examinations"] += g.n + g.edges
                        per_strategy[name]["cases"] += 1
                        per_strategy[name]["correct"] += 1
                        per_strategy[name]["nodes"] += g.n
                        continue
                    if name == "target_directed":
                        res = fn(g, old, changed, target, charge_closure=(mode == "cold"))
                    elif name == "guarded":
                        res = fn(
                            g,
                            old,
                            changed,
                            target,
                            charge_change_cone=True,
                            charge_target_closure=(mode == "cold"),
                        )
                    else:
                        res = fn(g, old, changed, target)
                    if name == "revision":
                        continue
                    per_strategy[name]["examinations"] += res.meter.examinations
                    per_strategy[name]["comparisons"] += res.meter.comparisons
                    per_strategy[name]["cases"] += 1
                    per_strategy[name]["correct"] += int(res.correct)
                    per_strategy[name]["nodes"] += res.nodes
                if n <= max_n_full:
                    rev = revision(g, old, changed, target)
                    per_strategy["revision"]["examinations"] += rev.meter.examinations
                    per_strategy["revision"]["comparisons"] += rev.meter.comparisons
                    per_strategy["revision"]["cases"] += 1
                    per_strategy["revision"]["correct"] += int(rev.correct)
                    per_strategy["revision"]["nodes"] += rev.nodes
                rows.append(
                    {
                        "family": fam,
                        "n": n,
                        "changes": c,
                        "target": target,
                        "target_cone": len(D.backward_cone(g, target)) + 1,
                        "intersection": len(
                            (D.affected_cone(g, list(changed)) | set(changed))
                            & (D.backward_cone(g, target) | {target})
                        ),
                    }
                )
    base = per_strategy["guarded"]["examinations"] or 1
    ratios = {
        name: round(v["examinations"] / base, 3) for name, v in per_strategy.items() if v["cases"]
    }
    strongest = min(
        (n for n in ratios if n not in ("guarded", "revision")), key=lambda n: ratios[n]
    )
    return {
        "mode": mode,
        "per_strategy": per_strategy,
        "examinations_ratio_to_guarded": ratios,
        "strongest_honest_baseline": {"name": strongest, "ratio": ratios[strongest]},
        "headline": {
            "vs_full_recompute": ratios.get("full"),
            "vs_strongest_honest_baseline": ratios.get(strongest),
            "explanation": "the 4.2x figure compared against recomputing every node in the graph. The "
            "nearest honest baseline recomputes only the target's own cone, which already captures most "
            "of the saving; the intersection adds only the nodes that are in the target's cone but outside "
            "the change's descendants. The published claim is narrowed to a per-baseline statement",
        },
        "rows": rows[:200],
        "note": "examinations include a charged traversal of both cones; Phase 15 did not charge cone "
        "construction, so its figures are lower bounds",
    }


def compare_modes(
    sizes: Sequence[int] = (8, 32, 128), changes: Sequence[int] = (1, 2)
) -> dict[str, Any]:
    """Cold (every strategy pays its own traversals) and warm (cached closure) views.

    The mechanism's advantage is different in the two modes, and reporting only one of
    them would be a choice about the conclusion. In ``cold`` mode the intersection pays
    *two* closure traversals against the baseline's one, so the recomputation saving has
    to beat the extra traversal before the mechanism wins anything.
    """
    cold = campaign_b(sizes=sizes, changes=changes, mode="cold")
    warm = campaign_b(sizes=sizes, changes=changes, mode="warm")
    return {
        "cold": {
            "ratios": cold["examinations_ratio_to_guarded"],
            "strongest": cold["strongest_honest_baseline"],
        },
        "warm": {
            "ratios": warm["examinations_ratio_to_guarded"],
            "strongest": warm["strongest_honest_baseline"],
        },
        "reading": "ratios are baseline_examinations / guarded_examinations, so a value > 1 means the "
        "baseline was more expensive. 'full' is the Phase 15 headline; 'target_directed' and 'reverse' are "
        "the honest competitors; 'revision' is an oracle-assisted upper bound, not a competitor",
        "headline": {
            "vs_full_recompute_warm": warm["examinations_ratio_to_guarded"].get("full"),
            "vs_strongest_honest_warm": warm["strongest_honest_baseline"]["ratio"],
            "vs_full_recompute_cold": cold["examinations_ratio_to_guarded"].get("full"),
            "vs_strongest_honest_cold": cold["strongest_honest_baseline"]["ratio"],
        },
        "evidence_class": "measured (deterministic seeds, charged traversals)",
    }


def regime_analysis(families: Sequence[str] = W.GRAPH_FAMILIES, n: int = 64) -> dict[str, Any]:
    """Where the intersection actually pays, by distance from the change to the target.

    With the target's closure cached, the two candidates cost

        guarded(warm) = |A(C)| + cost(S),      S = A(C) ∩ T(t)
        reverse       = cost(T(t))

    The right comparison is not against a strawman. Lazy reverse verification descends
    from the target and stops at any node already fresh, so it recomputes exactly
    ``T(t) \\ C`` and pays **no separate traversal**:

        guarded(warm) = |A(C)| + cost(S),      S = A(C) ∩ T(t)
        reverse       = cost(T(t) \\ C)

    Which is why the honest result is not "the intersection is 1.14x" but "the
    intersection is dominated by lazy reverse traversal, and only pays when the change
    cone is materialised once for many targets". The measured/predicted agreement below
    is a check on that cost model, not a claim about the mechanism's idea.
    """
    rows: list[dict[str, Any]] = []
    for fam in families:
        rng = random.Random(f"regime|{fam}|{n}")
        g = W.make_graph(rng, fam, n)
        if g.n < 3:
            continue
        old = D.recompute_all(g)
        target = g.n - 1
        t_set = D.backward_cone(g, target) | {target}
        # hop distance from each node to the target, along consumers
        cons = g.consumers()
        dist: dict[int, int] = {target: 0}
        queue = [target]
        while queue:
            v = queue.pop(0)
            for u in g.inputs[v]:
                if u not in dist:
                    dist[u] = dist[v] + 1
                    queue.append(u)
        for c in sorted(dist):
            changed = {c: g.payloads[c] + 1}
            a_set = D.affected_cone(g, [c]) | {c}
            s_set = a_set & t_set
            gd = guarded(g, old, changed, target, charge_change_cone=True, charge_target_closure=False)
            rv = reverse(g, old, changed, target)
            td = target_directed(g, old, changed, target, charge_closure=True)
            # Reverse visits T(t) minus everything at or below a fresh node: it never
            # descends into a changed node's inputs, because that node's digest is
            # already known from the update.
            skipped = (D.backward_cone(g, c) | {c})
            reverse_visits = t_set - skipped
            predicted = (
                len(a_set) + sum(1 + len(g.inputs[v]) for v in s_set)
                < sum(1 + len(g.inputs[v]) for v in reverse_visits)
            )
            rows.append(
                {
                    "family": fam,
                    "n": n,
                    "hops_to_target": dist[c],
                    "change_cone": len(a_set),
                    "target_cone": len(t_set),
                    "intersection": len(s_set),
                    "guarded": gd.meter.examinations,
                    "reverse": rv.meter.examinations,
                    "target_directed": td.meter.examinations,
                    "predicted_guard_wins": predicted,
                    "measured_guard_wins": gd.meter.examinations < rv.meter.examinations,
                    "prediction_agrees": predicted
                    == (gd.meter.examinations < rv.meter.examinations),
                }
            )
    wins = [r for r in rows if r["measured_guard_wins"]]
    return {
        "rows": rows,
        "cases": len(rows),
        "guarded_wins": len(wins),
        "guarded_loses": len(rows) - len(wins),
        "prediction_agreement": sum(1 for r in rows if r["prediction_agrees"]) / max(1, len(rows)),
        "condition": "guarded(warm) < reverse  <=>  |A(C)| + cost(S) < cost(T(t) \\ C)",
        "conclusion": "lazy reverse verification recomputes exactly the part of the target's cone that "
        "is not already fresh and pays no traversal, so it dominates the two-cone intersection on "
        "single-target queries. The intersection pays only when A(C) is materialised once and reused "
        "across many targets (or when it is needed anyway for another purpose)",
        "evidence_class": "measured (one graph per family, every node as the change site)",
    }


def session_comparison(
    families: Sequence[str] = ("chain", "layered", "random_dag"), n: int = 128, queries: int = 12
) -> dict[str, Any]:
    """Per-query versus persistent validation on a repeated-query session."""
    out = []
    for fam in families:
        rng = random.Random(f"session16|{fam}|{n}")
        g = W.make_graph(rng, fam, n)
        if g.n < 2:
            continue
        old = D.recompute_all(g)
        stream: list[tuple[dict[int, int], int]] = []
        changed: dict[int, int] = {}
        for q in range(queries):
            if q % 3 == 0:
                changed = W.make_leaf_changes(rng, g, 1)
            else:
                changed = {}
            stream.append((dict(changed), g.n - 1))
        per_query = Meter()
        for ch, t in stream:
            per_query.merge(guarded(g, old, ch, t).meter)
        cached = cached_session(g, stream)
        full = sum((full_recompute(g, old, ch, t).meter.examinations for ch, t in stream[:3]), 0) / 3 * queries
        out.append(
            {
                "family": fam,
                "n": n,
                "queries": queries,
                "per_query_guarded": per_query.examinations,
                "cached_guarded": cached["examinations"],
                "cache_hits": cached["cache_hits"],
                "full_recompute_extrapolated": round(full, 1),
                "cached_vs_full": round(full / max(1, cached["examinations"]), 2),
                "per_query_vs_full": round(full / max(1, per_query.examinations), 2),
            }
        )
    return {
        "rows": out,
        "conclusion": "persistent validated state dominates the mechanism comparison on repeated queries: "
        "an unchanged dependency costs zero, so any per-query ratio that ignores persistence overstates the "
        "value of validation itself",
        "evidence_class": "measured (deterministic seeds)",
    }
