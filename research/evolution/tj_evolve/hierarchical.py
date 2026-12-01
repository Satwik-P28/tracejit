"""Hierarchical certificate structures: what a summary can and cannot prove.

The question is not "is a Merkle tree nice?", it is "what does a root let a verifier
skip, and what does that skip cost elsewhere?". A Merkle root over ``b`` leaves is a
*sound* group-level observation only if something trusted already holds the leaf
digests it was built from. If the verifier has to recompute the root from the files,
it pays for every leaf and the hierarchy buys nothing for validation.

Three regimes are therefore modelled separately, and every result names its regime:

``no_snapshot``      the group digest is recomputed from its members:
                     ``c_group(b) = c_open + b·c_leaf``. Hierarchy cannot avoid
                     reading the leaves here; it can only amortise the per-group open
                     overhead, so any gain is bounded by ``c_open`` and vanishes as
                     ``c_open / c_leaf → 0``.
``batched``          one sweep reads a group more cheaply than ``b`` separate opens:
                     ``c_group(b) = c_open + β·b·c_leaf``, ``β ∈ (0, 1]``.
``trusted_snapshot`` a producer that already validated the group publishes a root:
                     ``c_group(b) = c_root``, independent of ``b``. This is the only
                     regime where hierarchy can beat flat hashing asymptotically, and
                     it requires an explicit trust assumption that is stated, not
                     assumed away.

Cost accounting charges construction (every leaf hash and every internal node), the
update of a changed group, validation, and retained state. A hierarchy that is cheap
to validate but expensive to build and update is reported as such.
"""

from __future__ import annotations

import itertools
import math
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from . import guardorder as G

# --------------------------------------------------------------------------
# Partitions
# --------------------------------------------------------------------------


def fixed_blocks(members: Sequence[str], block: int) -> tuple[tuple[str, ...], ...]:
    return tuple(tuple(members[i : i + block]) for i in range(0, len(members), block))


def set_partitions(items: Sequence[str]) -> Iterable[tuple[tuple[str, ...], ...]]:
    """Every set partition. Bell(6)=203, Bell(8)=4140, so this is a small-instance tool."""
    if not items:
        yield ()
        return
    first, rest = items[0], items[1:]
    for partition in set_partitions(rest):
        yield ((first,),) + partition
        for i in range(len(partition)):
            merged = tuple(sorted(partition[i] + (first,)))
            yield partition[:i] + (merged,) + partition[i + 1 :]


# --------------------------------------------------------------------------
# Cost model
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class HierarchyCosts:
    leaf_digest: float = 10.0
    open_cost: float = 1.0
    beta: float = 1.0
    root_cost: float = 12.0
    execution: float = 400.0
    regime: str = "no_snapshot"

    def __post_init__(self) -> None:
        if self.regime not in ("no_snapshot", "batched", "trusted_snapshot"):
            raise ValueError(f"unknown regime {self.regime!r}")

    def group_cost(self, size: int) -> float:
        if size <= 0:
            return 0.0
        if self.regime == "trusted_snapshot":
            # A snapshot root covers a *whole* validated set; per-group cost is fixed.
            return self.root_cost
        if self.regime == "batched":
            return self.open_cost + self.beta * size * self.leaf_digest
        return self.open_cost + size * self.leaf_digest

    def group_is_sound(self) -> bool:
        """``no_snapshot`` groups are sound but useless: they cost the leaves anyway."""
        return True


# --------------------------------------------------------------------------
# Evaluation
# --------------------------------------------------------------------------


def _group_model(
    groups: Sequence[Sequence[str]], change_probs: Mapping[str, float], correlation: float
) -> dict[frozenset[str], float]:
    """Joint distribution over *dirty groups*.

    Independent per-dependency changes, plus a common cause with probability
    ``correlation`` that changes every dependency at once (the realistic "one
    rebuild invalidates the whole tree" case). Built by enumerating dependency
    change sets, which is exact and small for ``m ≤ 8``.
    """
    members = [d for g in groups for d in g]
    index = {d: i for i, d in enumerate(members)}
    dist: dict[frozenset[str], float] = {}
    n = len(members)
    for mask in range(1 << n):
        p = 1.0
        changed = set()
        for i, d in enumerate(members):
            q = change_probs.get(d, 0.0)
            if mask >> i & 1:
                p *= q
                changed.add(d)
            else:
                p *= 1.0 - q
        p *= 1.0 - correlation
        if p <= 0:
            continue
        dirty = frozenset(f"g{gi}" for gi, g in enumerate(groups) if changed & set(g))
        dist[dirty] = dist.get(dirty, 0.0) + p
    if correlation > 0:
        dirty = frozenset(f"g{gi}" for gi, g in enumerate(groups) if set(g) & set(members))
        dist[dirty] = dist.get(dirty, 0.0) + correlation
    total = sum(dist.values())
    return {k: v / total for k, v in dist.items() if v > 0}


def evaluate_partition(
    groups: Sequence[Sequence[str]],
    change_probs: Mapping[str, float],
    costs: HierarchyCosts,
    correlation: float = 0.0,
) -> dict[str, Any]:
    """Expected validation cost of a partition, with the best group order.

    A dirty group means at least one dependency in it changed, so reuse is impossible
    and the policy falls back immediately. The expected cost is therefore exactly the
    ordered-testing cost with one guard per group plus the fallback, which is computed
    by ``guardorder``'s exact DP rather than approximated.
    """
    guards = [
        G.Guard(f"g{i}", costs.group_cost(len(g)), 0.0) for i, g in enumerate(groups)
    ]
    model = _group_model(groups, change_probs, correlation)
    marginals = {g.name: 1.0 - G.survival(model, {g.name}) for g in guards}
    guards = [G.Guard(g.name, g.cost, marginals[g.name]) for g in guards]
    order, validation = G.optimal_order_dp(model, guards)
    survival_all = G.survival(model, [g.name for g in guards])
    fallback = costs.execution * (1.0 - survival_all)
    construction = sum(len(g) for g in groups) * costs.leaf_digest + max(0, len(groups) - 1) * costs.leaf_digest
    retained = (
        len(groups) * 32  # roots only, when a snapshot supplies the leaves
        if costs.regime == "trusted_snapshot"
        else (len(groups) + sum(len(g) for g in groups)) * 32
    )
    update = costs.leaf_digest * (1 + max(1, math.ceil(math.log2(max(2, len(groups))))))
    return {
        "groups": [list(g) for g in groups],
        "group_sizes": [len(g) for g in groups],
        "group_costs": [round(costs.group_cost(len(g)), 3) for g in groups],
        "order": list(order),
        "validation_cost": round(validation, 3),
        "fallback_cost": round(fallback, 3),
        "expected_total": round(validation + fallback, 3),
        "accept_probability": round(survival_all, 9),
        "construction_cost_once": round(construction, 3),
        "update_cost_per_changed_group": round(update, 3),
        "retained_bytes": retained,
    }


def flat_hierarchy(members: Sequence[str], costs: HierarchyCosts, change_probs, correlation=0.0) -> dict[str, Any]:
    """No hierarchy: one digest per dependency."""
    return evaluate_partition([(m,) for m in members], change_probs, costs, correlation)


def optimal_partition(
    members: Sequence[str],
    costs: HierarchyCosts,
    change_probs: Mapping[str, float],
    correlation: float = 0.0,
    max_members: int = 6,
) -> dict[str, Any]:
    """Exact best partition over *all* set partitions, for small instances."""
    if len(members) > max_members:
        raise ValueError(f"exhaustive partitions only for <= {max_members} members")
    best = None
    for partition in set_partitions(list(members)):
        row = evaluate_partition(partition, change_probs, costs, correlation)
        if best is None or row["expected_total"] < best["expected_total"]:
            best = row
    assert best is not None
    return best


def greedy_partition(
    members: Sequence[str],
    costs: HierarchyCosts,
    change_probs: Mapping[str, float],
    correlation: float = 0.0,
) -> dict[str, Any]:
    """Agglomerative merging: merge the adjacent pair that lowers cost most, until none does.

    Reported separately from the exact optimum so a heuristic result is never mistaken
    for an optimal one. It is the kind of rule a real system could afford at scale.
    """
    groups: list[tuple[str, ...]] = [(m,) for m in members]
    current = evaluate_partition(groups, change_probs, costs, correlation)["expected_total"]
    improved = True
    while improved:
        improved = False
        best_gain = 1e-9
        best_move = None
        for i in range(len(groups) - 1):
            trial = groups[:i] + [groups[i] + groups[i + 1]] + groups[i + 2 :]
            value = evaluate_partition(trial, change_probs, costs, correlation)["expected_total"]
            if current - value > best_gain:
                best_gain = current - value
                best_move = trial
        if best_move is not None:
            groups = best_move
            current -= best_gain
            improved = True
    row = evaluate_partition(groups, change_probs, costs, correlation)
    row["constructor"] = "greedy-adjacent-merge"
    return row


# --------------------------------------------------------------------------
# The regime experiment
# --------------------------------------------------------------------------


def hierarchy_experiment(
    members: int = 6,
    change_rate: float = 0.2,
    localized: bool = True,
) -> dict[str, Any]:
    """Compare flat hashing, fixed blocks, greedy merging and the exact optimum.

    ``localized`` puts most of the change probability on one contiguous region, which
    is the structure a hierarchy can exploit. ``uniform`` spreads it, which is the
    structure that punishes over-large groups.
    """
    deps = [f"d{i}" for i in range(members)]
    if localized:
        probs = {d: (change_rate * 3 if i < max(1, members // 3) else change_rate / 3) for i, d in enumerate(deps)}
    else:
        probs = {d: change_rate for d in deps}
    rows: list[dict[str, Any]] = []
    for regime, beta, root in (
        ("no_snapshot", 1.0, 10.0),
        ("batched", 0.5, 10.0),
        ("trusted_snapshot", 1.0, 12.0),
    ):
        costs = HierarchyCosts(regime=regime, beta=beta, root_cost=root)
        flat = flat_hierarchy(deps, costs, probs)
        candidates = [dict(flat, strategy="flat")]
        for block in (2, 3, 4, 6):
            if block > members:
                continue
            part = fixed_blocks(deps, block)
            candidates.append(dict(evaluate_partition(part, probs, costs), strategy=f"fixed-block-{block}"))
        candidates.append(dict(greedy_partition(deps, costs, probs), strategy="greedy"))
        candidates.append(dict(optimal_partition(deps, costs, probs), strategy="optimal"))
        base = flat["expected_total"]
        for row in candidates:
            row["ratio_to_flat"] = round(row["expected_total"] / base, 6)
            row["regime"] = regime
            row["regime_note"] = {
                "no_snapshot": "group digest recomputed from its members: no validation advantage possible",
                "batched": "one sweep per group at beta=0.5 of the per-leaf cost",
                "trusted_snapshot": "a validated producer publishes the group root",
            }[regime]
        rows.extend(candidates)
    best_by_regime = {}
    for regime in ("no_snapshot", "batched", "trusted_snapshot"):
        subset = [r for r in rows if r["regime"] == regime]
        best_by_regime[regime] = min(subset, key=lambda r: r["expected_total"])["strategy"]
    return {
        "members": members,
        "change_rate": change_rate,
        "localized": localized,
        "change_probabilities": probs,
        "rows": rows,
        "best_strategy_by_regime": best_by_regime,
        "conclusion": (
            "Without a sound group-level observation the hierarchy still reads every leaf; the only "
            "saving is the amortised per-group open cost, so its advantage is bounded by c_open/c_leaf and "
            "disappears when hashing dominates. With batching the saving is bounded by the sharing factor. "
            "With a trusted snapshot the saving is real, and the trust assumption that produces the root "
            "is explicit rather than hidden in the word 'Merkle'."
        ),
        "scope": "synthetic cost model; no filesystem measurement is claimed here",
    }


def regimes_summary() -> dict[str, Any]:
    """The full picture across locality and change rate, for the report table."""
    rows = []
    for members in (4, 6):
        for localized in (True, False):
            for rate in (0.05, 0.2, 0.5):
                exp = hierarchy_experiment(members=members, change_rate=rate, localized=localized)
                rows.append(
                    {
                        "members": members,
                        "localized": localized,
                        "change_rate": rate,
                        "best_by_regime": exp["best_strategy_by_regime"],
                        "best_ratio": {
                            regime: min(
                                (r["ratio_to_flat"] for r in exp["rows"] if r["regime"] == regime),
                                default=None,
                            )
                            for regime in ("no_snapshot", "batched", "trusted_snapshot")
                        },
                    }
                )
    return {
        "rows": rows,
        "reading": "a ratio of 1.0 means the best hierarchy is exactly as expensive as flat hashing; "
        "values above 1.0 mean hierarchy lost",
        "evidence_class": "computed from an explicit cost model (exhaustive over partitions for m<=6)",
    }
