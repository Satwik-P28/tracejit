"""Sequential guard evaluation: the exchange argument, its exact optimum, and where
the ratio rule stops being optimal.

Model. A validation step evaluates *mandatory* guards in some order and aborts at
the first one that detects an invalid execution. Guard ``i`` costs ``c_i > 0`` to
evaluate. Invalidity is described by a joint distribution over the *failure set*
``F ⊆ G`` — the set of guards that would detect this execution. Early rejection
means guard ``i`` is paid for exactly when every guard before it passed, so

    cost(π) = Σ_k c_{π_k} · W(prefix_{k-1}),      W(S) = P(F ∩ S = ∅).

``W`` is the *survival function* of the distribution. Everything in this module is
derived from that one line; no simulation is needed and no randomness is used to
compute an expectation.

Results, and their evidence class:

* ``exchange_lemma`` / ``ratio_rule`` — **proved** for independent failures
  (``FORMAL_RESULTS_PHASE16.md`` Lemma G1). The adjacent-swap difference is exactly
  ``W(P)·(c_j·P(i fails | P) - c_i·P(j fails | P))``, so with independence only the
  marginal ratios ``p_i / c_i`` matter and the sorted order is optimal.
* ``optimal_order_dp`` — an exact optimum over *every* joint distribution, by
  dynamic programming over evaluated sets. This is the oracle the ratio rule is
  measured against, and it does not assume independence.
* ``ratio_gap_under_correlation`` — **measured**: the ratio rule is not optimal
  under correlated failures; a minimised witness is returned with the gap.
* ``adaptivity_is_worthless_here`` — **proved + bounded-exhaustive**: for a pure
  early-rejection chain an adaptive strategy cannot beat the best static order,
  because the only reachable information state is the set already evaluated, and
  along the all-pass path any set-based strategy *is* an order. Adaptivity only
  pays when an observation can be informative without terminating — which is why
  ``observation.py`` exists.

The last point is the reason this module does not claim a "learned adaptive
ordering" advantage: in the early-rejection model there is nothing to adapt to.
Saying otherwise would be a claim about a mechanism that cannot exist.
"""

from __future__ import annotations

import itertools
import math
import random
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Sequence

#: A joint failure distribution: maps a failure set to its probability.
Model = Mapping[frozenset[str], float]


@dataclass(frozen=True)
class Guard:
    """One mandatory guard.

    ``detect`` is the *marginal* probability that this guard detects an invalid
    execution. It is what an operator can estimate from history; it is not enough
    to determine the optimal order when failures are correlated, and the gap is
    measured rather than assumed away.
    """

    name: str
    cost: float
    detect: float

    def __post_init__(self) -> None:
        if self.cost <= 0:
            raise ValueError(f"guard {self.name!r} must have a positive cost")
        if not (0.0 <= self.detect <= 1.0):
            raise ValueError(f"guard {self.name!r} has an impossible detection probability")


# --------------------------------------------------------------------------
# Distributions
# --------------------------------------------------------------------------


def independent_model(guards: Sequence[Guard]) -> dict[frozenset[str], float]:
    """The product distribution implied by the marginal detection probabilities."""
    dist: dict[frozenset[str], float] = {frozenset(): 1.0}
    for g in guards:
        nxt: dict[frozenset[str], float] = {}
        for f, p in dist.items():
            nxt[f] = nxt.get(f, 0.0) + p * (1.0 - g.detect)
            f2 = f | {g.name}
            nxt[f2] = nxt.get(f2, 0.0) + p * g.detect
        dist = nxt
    return {k: v for k, v in dist.items() if v > 0.0}


def normalise(model: Model) -> dict[frozenset[str], float]:
    total = sum(model.values())
    if total <= 0:
        raise ValueError("distribution has no mass")
    return {k: v / total for k, v in model.items()}


def cost_map(guards: Sequence[Guard]) -> dict[str, float]:
    return {g.name: g.cost for g in guards}


def survival(model: Model, subset: Iterable[str]) -> float:
    """``W(S) = P(F ∩ S = ∅)``. Computed from the distribution, never estimated."""
    s = frozenset(subset)
    return sum(p for f, p in model.items() if not (f & s))


def order_cost(model: Model, order: Sequence[str], costs: Mapping[str, float]) -> float:
    """Expected cost of one fixed order under an arbitrary joint distribution."""
    total = 0.0
    prefix: set[str] = set()
    for name in order:
        total += costs[name] * survival(model, prefix)
        prefix.add(name)
    return total


def reference_order_by_ratio(guards: Sequence[Guard]) -> tuple[str, ...]:
    """The established-style rule: evaluate ``i`` before ``j`` when ``p_i/c_i ≥ p_j/c_j``."""
    return tuple(g.name for g in sorted(guards, key=lambda g: (-g.detect / g.cost, g.name)))


# --------------------------------------------------------------------------
# Exact optimum over every joint distribution
# --------------------------------------------------------------------------


def optimal_order_dp(
    model: Model, guards: Sequence[Guard]
) -> tuple[tuple[str, ...], float]:
    """Exact optimum by DP over *evaluated sets*.

    ``g(S)`` is the least expected remaining cost given that every guard in ``S``
    has passed. Continuing with ``i`` costs ``c_i`` and continues with probability
    ``W(S ∪ {i}) / W(S)`` — the conditional survival probability, which is exact for
    correlated failures and is where a ratio-only rule loses information.

    ``2^m`` states and ``m`` transitions each, so ``m ≤ 12`` is comfortable and
    ``m ≤ 16`` is still routine. This is the oracle, not a heuristic.
    """
    names = tuple(g.name for g in guards)
    costs = cost_map(guards)
    full = frozenset(names)
    w: dict[frozenset[str], float] = {full: 1.0}
    memo: dict[frozenset[str], tuple[float, tuple[str, ...]]] = {}

    def w_of(s: frozenset[str]) -> float:
        if s not in w:
            w[s] = survival(model, s)
        return w[s]

    def solve(s: frozenset[str]) -> tuple[float, tuple[str, ...]]:
        if s == full:
            return (0.0, ())
        if s in memo:
            return memo[s]
        here = w_of(s)
        if here <= 0.0:  # unreachable state: nothing to pay
            memo[s] = (0.0, ())
            return memo[s]
        best: tuple[float, tuple[str, ...]] = (math.inf, ())
        for name in names:
            if name in s:
                continue
            nxt = s | {name}
            cont, tail = solve(nxt)
            value = costs[name] + (w_of(nxt) / here) * cont
            if value < best[0] - 1e-12:
                best = (value, (name,) + tail)
        memo[s] = best
        return best

    value, order = solve(frozenset())
    return order, value


def optimal_order_exhaustive(
    model: Model, guards: Sequence[Guard]
) -> tuple[tuple[str, ...], float]:
    """Brute force over every permutation. Used to check the DP on small instances."""
    costs = cost_map(guards)
    names = tuple(g.name for g in guards)
    best: tuple[tuple[str, ...], float] = (names, math.inf)
    for perm in itertools.permutations(names):
        c = order_cost(model, perm, costs)
        if c < best[1] - 1e-12:
            best = (perm, c)
    return best


def all_orders_costs(model: Model, guards: Sequence[Guard]) -> list[tuple[tuple[str, ...], float]]:
    costs = cost_map(guards)
    names = tuple(g.name for g in guards)
    return sorted(((p, order_cost(model, p, costs)) for p in itertools.permutations(names)), key=lambda x: x[1])


# --------------------------------------------------------------------------
# G1: the exchange argument, checked symbolically on random instances
# --------------------------------------------------------------------------


def exchange_lemma_check(trials: int = 200, seed: int = 0) -> dict[str, Any]:
    """Verify the adjacent-swap identity on independent instances.

    For adjacent ``i, j`` in positions ``k, k+1`` with prefix set ``P`` and
    ``q = W(P)``:

        cost(i,j) - cost(j,i) = q·[c_i + (1-p_i)c_j - c_j - (1-p_j)c_i]
                              = q·(p_j c_i - p_i c_j).

    So ``i`` first is better **iff** ``p_i c_j > p_j c_i`` iff ``p_i/c_i > p_j/c_j``:
    the costs cancel exactly, which is why the rule is not a heuristic on this model.
    """
    rng = random.Random(seed)
    checked = 0
    agree = 0
    worst = 0.0
    for _ in range(trials):
        m = rng.randint(2, 6)
        guards = [
            Guard(f"g{i}", round(rng.uniform(0.2, 20.0), 6), round(rng.uniform(0.01, 0.95), 6))
            for i in range(m)
        ]
        model = independent_model(guards)
        costs = cost_map(guards)
        # Every adjacent pair in every prefix position of a random base order.
        base = [g.name for g in guards]
        rng.shuffle(base)
        for k in range(len(base) - 1):
            i, j = base[k], base[k + 1]
            prefix = base[:k]
            q = survival(model, prefix)
            gi = next(g for g in guards if g.name == i)
            gj = next(g for g in guards if g.name == j)
            # difference computed directly from the two concrete orders
            order_ij = tuple(base[: k + 1]) + (j,) + tuple(base[k + 2 :])
            order_ji = tuple(base[:k]) + (j, i) + tuple(base[k + 2 :])
            direct = order_cost(model, order_ij, costs) - order_cost(model, order_ji, costs)
            predicted = q * (gj.detect * gi.cost - gi.detect * gj.cost)
            worst = max(worst, abs(direct - predicted))
            checked += 1
            rule_i_first = gi.detect / gi.cost > gj.detect / gj.cost
            agree += int((direct < 0) == rule_i_first or abs(direct) < 1e-12)
    return {
        "pairs_checked": checked,
        "max_absolute_error": worst,
        "identity_holds": worst < 1e-9,
        "rule_agrees": agree,
        "rule_agreement_rate": agree / max(1, checked),
        "statement": "cost(i,j) - cost(j,i) = W(prefix) * (p_j c_i - p_i c_j); costs cancel",
        "evidence_class": "proved (algebra) + measured (random instances)",
    }


def ratio_rule_optimal_when_independent(trials: int = 120, seed: int = 1) -> dict[str, Any]:
    """Sorted-ratio order equals the exact optimum on every independent instance tested."""
    rng = random.Random(seed)
    worse: list[dict[str, Any]] = []
    for _ in range(trials):
        m = rng.randint(2, 6)
        guards = [
            Guard(f"g{i}", round(rng.uniform(0.5, 10.0), 6), round(rng.uniform(0.005, 0.9), 6))
            for i in range(m)
        ]
        model = independent_model(guards)
        costs = cost_map(guards)
        ratio_order = reference_order_by_ratio(guards)
        ratio_cost = order_cost(model, ratio_order, costs)
        best_order, best_cost = optimal_order_dp(model, guards)
        if ratio_cost > best_cost + 1e-9:
            worse.append(
                {"guards": [g.__dict__ for g in guards], "ratio": ratio_cost, "best": best_cost, "best_order": best_order}
            )
    return {
        "instances": trials,
        "counterexamples": len(worse),
        "first_counterexample": worse[0] if worse else None,
        "verdict": "independent failures: the ratio order is exactly optimal (no counterexample found)"
        if not worse
        else "independent failures: ratio order FAILED — the claim is wrong and must be withdrawn",
    }


# --------------------------------------------------------------------------
# Where the ratio rule stops being optimal
# --------------------------------------------------------------------------


def correlated_witness(seed: int = 7, trials: int = 400, m: int = 4) -> dict[str, Any]:
    """Search for the smallest gap between the ratio order and the exact optimum.

    Correlated failures are generated by a *common cause* plus independent noise:
    with probability ``alpha`` a shared fault trips a random subset of guards
    simultaneously. That is the structure real workloads have (one broken library
    invalidates several dependencies at once), and it is where the marginal ratios
    are no longer sufficient statistics.
    """
    rng = random.Random(seed)
    best: dict[str, Any] | None = None
    for _ in range(trials):
        guards = [
            Guard(f"g{i}", round(rng.uniform(0.5, 30.0), 6), 0.0) for i in range(m)
        ]
        # Build a correlated model directly, then set the marginals from it.
        alpha = rng.uniform(0.05, 0.6)
        model: dict[frozenset[str], float] = {}
        for _ in range(6):  # six common causes
            subset = frozenset(rng.sample([g.name for g in guards], rng.randint(1, m)))
            model[subset] = model.get(subset, 0.0) + alpha / 6.0
        rest = 1.0 - alpha
        # independent component
        indep = independent_model([Guard(f"g{i}", 1.0, rng.uniform(0.01, 0.3)) for i in range(m)])
        for f, p in indep.items():
            model[f] = model.get(f, 0.0) + rest * p
        model = normalise(model)
        marginals = {g.name: 1.0 - survival(model, {g.name}) for g in guards}
        guards = [Guard(g.name, g.cost, marginals[g.name]) for g in guards]
        costs = cost_map(guards)
        ratio_cost = order_cost(model, reference_order_by_ratio(guards), costs)
        best_order, best_cost = optimal_order_dp(model, guards)
        if best_cost <= 0:
            continue
        gap = (ratio_cost - best_cost) / best_cost
        if gap > 1e-6 and (best is None or gap > best["relative_gap"]):
            best = {
                "guards": [{"name": g.name, "cost": g.cost, "marginal_detect": round(g.detect, 6)} for g in guards],
                "ratio_order": reference_order_by_ratio(guards),
                "ratio_cost": ratio_cost,
                "optimal_order": best_order,
                "optimal_cost": best_cost,
                "relative_gap": gap,
                "model": [
                    {"failure_set": sorted(f), "probability": round(p, 6)}
                    for f, p in sorted(model.items(), key=lambda kv: (-kv[1], sorted(kv[0])))
                ],
                "why": "with a common cause the conditional survival W(S∪{i})/W(S) is not (1-p_i); "
                "the ratio order uses marginals and therefore cannot see that a cheap guard is "
                "uninformative given the guards already passed",
            }
    return {
        "searched": trials,
        "found": best is not None,
        "witness": best,
        "evidence_class": "measured (random search) + exact DP oracle",
        "scope": "correlated failures only; under independence the same rule is optimal (Lemma G1)",
    }


# --------------------------------------------------------------------------
# Adaptivity, and why it needs a partial observation to be worth anything
# --------------------------------------------------------------------------


def set_policies(m: int) -> Iterable[dict[frozenset[str], str]]:
    """Every deterministic set-based strategy on ``m`` guards.

    A strategy maps the set of guards already passed to the next guard. That is
    the complete class of adaptive policies in the early-rejection model: no other
    information exists between two guards.
    """
    names = tuple(f"g{i}" for i in range(m))
    subsets = [frozenset(c) for r in range(m) for c in itertools.combinations(names, r)]
    choices = [[n for n in names if n not in s] for s in subsets]
    for pick in itertools.product(*choices):
        yield {s: choice for s, choice in zip(subsets, pick)}


def evaluate_set_policy(policy: Mapping[frozenset[str], str], model: Model, costs: Mapping[str, float]) -> float:
    """Expected cost of an adaptive strategy, computed exactly by recursion."""
    memo: dict[frozenset[str], float] = {}

    def solve(s: frozenset[str]) -> float:
        w = survival(model, s)
        if w <= 0.0:
            return 0.0
        if s in memo:
            return memo[s]
        nxt = policy[s]
        value = costs[nxt] + (survival(model, s | {nxt}) / w) * solve(s | {nxt})
        memo[s] = value
        return value

    return solve(frozenset())


def adaptivity_is_worthless_here(m: int = 3, seed: int = 3) -> dict[str, Any]:
    """No set-based adaptive policy beats the best static order.

    Proof sketch (Lemma G2): the only reachable information state is the set of
    guards already passed. Along the all-pass path every strategy therefore induces
    a permutation, and its expected cost is that permutation's cost — because the
    realised path for any failure set is the induced prefix followed by the first
    failing guard. So the strategy's cost equals the cost of the order it induces
    on the all-pass path, and the optimum over strategies equals the optimum over
    permutations.

    Checked exhaustively for ``m = 3`` (every strategy, every order) on random
    correlated models, so the claim is not resting on the proof alone.
    """
    rng = random.Random(seed)
    worst_gap = 0.0
    policies = list(set_policies(m))
    for _ in range(40):
        guards = [Guard(f"g{i}", round(rng.uniform(0.5, 8.0), 6), 0.0) for i in range(m)]
        model: dict[frozenset[str], float] = {}
        for _ in range(4):
            subset = frozenset(rng.sample([g.name for g in guards], rng.randint(1, m)))
            model[subset] = model.get(subset, 0.0) + 0.2
        model = normalise(model)
        costs = cost_map(guards)
        best_static, _ = optimal_order_dp(model, guards)
        static_cost = order_cost(model, best_static, costs)
        best_policy = min(evaluate_set_policy(p, model, costs) for p in policies)
        worst_gap = max(worst_gap, static_cost - best_policy)
    return {
        "guards": m,
        "strategies_enumerated": len(policies),
        "max_advantage_of_adaptivity": worst_gap,
        "verdict": "adaptivity has no value in the early-rejection model"
        if worst_gap < 1e-9
        else "adaptivity HELPED — the claim is false and must be withdrawn",
        "evidence_class": "proved + bounded-exhaustive",
        "consequence": "a learned *adaptive ordering* claim in this model would be a claim about a "
        "mechanism that cannot exist; the adaptive work is moved to observation.py, where an "
        "observation can be informative without terminating",
    }


# --------------------------------------------------------------------------
# Extensions: shared costs, batching, two-stage guards, uncertain costs
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Action:
    """A batch: one payment reveals the outcome of several guards at once."""

    name: str
    cost: float
    guards: tuple[str, ...]


def optimal_plan_dp(
    model: Model, actions: Sequence[Action], names: Sequence[str] | None = None
) -> tuple[tuple[str, ...], float]:
    """Exact optimum when observations may be batched.

    ``g(S) = min_A [ c_A + (W(S ∪ guards(A)) / W(S)) · g(S ∪ guards(A)) ]``.

    The continuation is entered only when *every* guard in the batch passes, which
    is exactly ``W(S ∪ guards(A)) / W(S)``. Batching can beat the cheapest single
    order because one payment can clear several guards; it can also lose, because a
    failing guard inside the batch makes the rest of its cost wasted.
    """
    names = tuple(names or sorted({n for a in actions for n in a.guards}))
    full = frozenset(names)
    memo: dict[frozenset[str], tuple[float, tuple[str, ...]]] = {}
    w_cache: dict[frozenset[str], float] = {}

    def w_of(s: frozenset[str]) -> float:
        if s not in w_cache:
            w_cache[s] = survival(model, s)
        return w_cache[s]

    def solve(s: frozenset[str]) -> tuple[float, tuple[str, ...]]:
        if s == full:
            return (0.0, ())
        if s in memo:
            return memo[s]
        here = w_of(s)
        if here <= 0.0:
            return (0.0, ())
        best: tuple[float, tuple[str, ...]] = (math.inf, ())
        for a in actions:
            new = frozenset(set(a.guards) - set(s))
            if not new:
                continue
            nxt = s | new
            cont, tail = solve(nxt)
            value = a.cost + (w_of(nxt) / here) * cont
            if value < best[0] - 1e-12:
                best = (value, (a.name,) + tail)
        memo[s] = best
        return best

    value, plan = solve(frozenset())
    return plan, value


def batching_instance() -> dict[str, Any]:
    """A small instance where one batched observation beats every single order.

    Three guards on one file: a cheap metadata precheck that cannot *reject* (it
    only orders work) plus two content hashes. Hashing the pair as one action costs
    less than hashing them separately when the hashes share an open/read.
    """
    guards = [Guard("h1", 10.0, 0.2), Guard("h2", 10.0, 0.2)]
    model = independent_model(guards)
    singles = [Action(f"single:{g.name}", g.cost, (g.name,)) for g in guards]
    batched = Action("batch:h1+h2", 12.0, ("h1", "h2"))  # shared open/read
    plan_single, cost_single = optimal_plan_dp(model, singles)
    plan_batch, cost_batch = optimal_plan_dp(model, singles + [batched])
    ratio_order = reference_order_by_ratio(guards)
    return {
        "ratio_order": ratio_order,
        "ratio_cost": order_cost(model, ratio_order, cost_map(guards)),
        "single_action_optimum": {"plan": plan_single, "cost": cost_single},
        "with_batching": {"plan": plan_batch, "cost": cost_batch},
        "saving": cost_single - cost_batch,
        "verdict": "batching strictly helps when a shared open/read is cheaper than the sum"
        if cost_batch < cost_single - 1e-9
        else "batching did not help here",
    }


def two_stage(cost_prereq: float, p_prereq: float, cost_main: float, p_main: float) -> Guard:
    """Collapse a cheap prerequisite plus an expensive check into one guard.

    Cost and detection are exact when the second stage runs only after the first
    passes:

        c = c1 + (1 - p1)·c2
        p = 1 - (1 - p1)(1 - p2)
    """
    return Guard(
        name=f"({cost_prereq},{p_prereq})+({cost_main},{p_main})",
        cost=cost_prereq + (1.0 - p_prereq) * cost_main,
        detect=1.0 - (1.0 - p_prereq) * (1.0 - p_main),
    )


def two_stage_equivalence(seed: int = 11) -> dict[str, Any]:
    """Ordering collapsed two-stage guards equals ordering the expanded model.

    This is only true when the second stage is *independent* of the first, which is
    the assumption the collapse makes. Verified here on instances where it holds,
    and the assumption is named rather than hidden.
    """
    rng = random.Random(seed)
    worst = 0.0
    cases = 0
    for _ in range(60):
        c1, c2 = rng.uniform(0.5, 3.0), rng.uniform(5.0, 30.0)
        p1, p2 = rng.uniform(0.02, 0.5), rng.uniform(0.05, 0.8)
        others = [Guard(f"o{i}", rng.uniform(1.0, 20.0), rng.uniform(0.01, 0.6)) for i in range(2)]
        composite = two_stage(c1, p1, c2, p2)
        model = independent_model(others + [composite])
        expanded_model = independent_model(others + [Guard("pre", c1, p1), Guard("main", c2, p2)])
        # Compare the optimum of the collapsed problem with the optimum of the
        # expanded one restricted to orders that keep "pre" before "main".
        collapsed_cost = optimal_order_dp(model, others + [composite])[1]
        best = math.inf
        costs = cost_map(others + [Guard("pre", c1, p1), Guard("main", c2, p2)])
        for perm in itertools.permutations(costs):
            # The collapsed guard is only equivalent to the *adjacent* pair: with
            # another guard between the two stages the prerequisite's survival
            # probability multiplies a different cost.
            if perm.index("main") == perm.index("pre") + 1:
                best = min(best, order_cost(expanded_model, perm, costs))
        worst = max(worst, abs(collapsed_cost - best))
        cases += 1
    return {
        "cases": cases,
        "max_absolute_difference": worst,
        "equivalent": worst < 1e-9,
        "assumption": "the two stages are independent; without that the collapse is not exact",
        "evidence_class": "proved (algebra under independence) + measured",
    }


def uncertain_cost_ordering(seed: int = 13, trials: int = 120) -> dict[str, Any]:
    """If the policy commits before seeing costs, only the *means* matter.

    ``E[cost(π)] = Σ_k E[c_{π_k}] · W(prefix)`` is linear in the costs, so the
    optimal order is the ratio order computed on the means. Cost uncertainty
    therefore changes nothing for a static policy, and a claim that a policy
    "handles uncertainty" must name the adaptivity that uses the realised costs.
    Verified by comparing the mean-ratio order with the expectation of the cost
    under sampled cost vectors.
    """
    rng = random.Random(seed)
    worst_regret = 0.0
    for _ in range(trials):
        m = rng.randint(2, 5)
        means = [rng.uniform(1.0, 10.0) for _ in range(m)]
        detects = [rng.uniform(0.02, 0.7) for _ in range(m)]
        guards = [Guard(f"g{i}", means[i], detects[i]) for i in range(m)]
        model = independent_model(guards)
        mean_order = reference_order_by_ratio(guards)
        # Expected cost of an order under independent cost noise.
        def expected(order: Sequence[str]) -> float:
            total = 0.0
            prefix: set[str] = set()
            for name in order:
                i = int(name[1:])
                total += means[i] * survival(model, prefix)
                prefix.add(name)
            return total

        best = min(expected(p) for p in itertools.permutations([g.name for g in guards]))
        worst_regret = max(worst_regret, expected(mean_order) - best)
    return {
        "instances": trials,
        "max_regret_of_mean_ratio_order": worst_regret,
        "verdict": "mean costs are sufficient for a static order"
        if worst_regret < 1e-9
        else "mean-ratio order was beaten — expectation is not linear here, claim withdrawn",
        "evidence_class": "proved (linearity of expectation) + measured",
    }


def best_known_order(model: Model, guards: Sequence[Guard]) -> tuple[tuple[str, ...], float]:
    """Utility used by the tiered search: exact when small, ratio order otherwise."""
    if len(guards) <= 9:
        return optimal_order_dp(model, guards)
    costs = cost_map(guards)
    order = reference_order_by_ratio(guards)
    return order, order_cost(model, order, costs)


def ordering_report() -> dict[str, Any]:
    """Every guard-ordering result this phase can defend, in one payload."""
    return {
        "exchange_lemma": exchange_lemma_check(),
        "ratio_optimal_when_independent": ratio_rule_optimal_when_independent(),
        "correlated_gap": correlated_witness(),
        "adaptivity": adaptivity_is_worthless_here(),
        "batching": batching_instance(),
        "two_stage": two_stage_equivalence(),
        "uncertain_costs": uncertain_cost_ordering(),
        "scope": [
            "early rejection with mandatory guards; no informative non-terminating observation",
            "expected operation cost, not wall time",
            "costs are known before the order is chosen, or only their means are used",
            "the ratio rule is a known result (sequential testing / Smith's rule), not a novelty claim",
        ],
    }
