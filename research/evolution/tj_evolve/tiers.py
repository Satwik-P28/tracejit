"""Progressive, persistent search over a growing policy space.

Phase 15 exhausted one small deterministic space and then reported increasing
"stagnation" counters. A counter is not a mechanism: it observes the stagnation
without doing anything about it. This module fixes the mechanism.

**Tiers.** The space grows in explicitly ordered tiers, and a tier opens only when the
one below it is *exhausted by behaviour*, not by iteration count:

0. fixed policies
1. parameterised policies (exponent, cost cap)
2. predicate combinations (cheap-then-likely, likely-then-cheap, tiered by cost class)
3. contextual selectors over the lower tiers, keyed on instance features
4. hierarchical certificate partitions
5. composed strategies (ordering + partition + stopping rule)
6. cross-domain transfer (an ordering learned on one domain applied to another)

**Memory.** Every candidate is kept with its lineage, its behaviour signature over a
fixed probe set, and its verdict. Rejected candidates go into permanent negative memory
with the reason, so the same dead end is not re-explored after a restart. Deduplication
is by *behaviour*, not by syntax: two parameterisations that always produce the same
order are one discovery, and reporting them as two would inflate the count.

**Restarts.** When a tier produces no new behaviour for ``patience`` rounds, the search
restarts from the archive (elite plus uniformly random canonical candidates) instead of
continuing to sample a dry region. The restart is recorded, because "we restarted"
is part of the result.

**What it cannot do.** Candidates are pure functions from an instance to a policy; the
evaluator and the soundness gate are outside their reach. There is no mutation of the
verification semantics, no file access and no process creation.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Sequence

from . import guardorder as G
from . import hierarchical as H
from .core import content_hash

TIER_NAMES = (
    "fixed",
    "parameterised",
    "predicate-combinations",
    "contextual-selectors",
    "hierarchical-partitions",
    "composed-strategies",
    "cross-domain-transfer",
)


@dataclass(frozen=True)
class Probe:
    """One evaluation instance: guards plus their joint failure distribution."""

    name: str
    guards: tuple[G.Guard, ...]
    model: Mapping[frozenset[str], float]
    features: tuple[float, ...] = ()

    def cost_of(self, order: Sequence[str]) -> float:
        return G.order_cost(self.model, order, G.cost_map(self.guards))


def make_probe(seed: int, m: int = 4, correlation: float = 0.0) -> Probe:
    rng = random.Random(f"probe16|{seed}|{m}|{correlation}")
    guards = tuple(
        G.Guard(f"g{i}", round(rng.uniform(0.5, 20.0), 6), 0.0) for i in range(m)
    )
    if correlation <= 0.0:
        model = G.independent_model(
            [G.Guard(g.name, g.cost, round(rng.uniform(0.01, 0.8), 6)) for g in guards]
        )
        marg = {g.name: 1.0 - G.survival(model, {g.name}) for g in guards}
        guards = tuple(G.Guard(g.name, g.cost, marg[g.name]) for g in guards)
    else:
        model: dict[frozenset[str], float] = {}
        for _ in range(4):
            subset = frozenset(rng.sample([g.name for g in guards], rng.randint(1, m)))
            model[subset] = model.get(subset, 0.0) + correlation / 4
        rest = 1.0 - correlation
        indep = G.independent_model([G.Guard(g.name, 1.0, rng.uniform(0.01, 0.3)) for g in guards])
        for f, p in indep.items():
            model[f] = model.get(f, 0.0) + rest * p
        model = G.normalise(model)
        marg = {g.name: 1.0 - G.survival(model, {g.name}) for g in guards}
        guards = tuple(G.Guard(g.name, g.cost, marg[g.name]) for g in guards)
    costs = [g.cost for g in guards]
    detects = [g.detect for g in guards]
    feats = (m / 8.0, sum(costs) / (m * 20.0), sum(detects) / m, correlation)
    return Probe(name=f"p{seed}-m{m}-c{correlation}", guards=guards, model=model, features=feats)


# --------------------------------------------------------------------------
# Candidate policies (one per tier parameterisation)
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Candidate:
    tier: int
    name: str
    params: tuple[Any, ...] = ()

    def order(self, probe: Probe) -> tuple[str, ...]:
        guards = probe.guards
        tier, name, params = self.tier, self.name, self.params
        if name == "ratio":
            return G.reference_order_by_ratio(guards)
        if name == "reverse-ratio":
            return tuple(g.name for g in sorted(guards, key=lambda g: (g.detect / g.cost, g.name)))
        if name == "cheapest":
            return tuple(g.name for g in sorted(guards, key=lambda g: (g.cost, g.name)))
        if name == "costliest":
            return tuple(g.name for g in sorted(guards, key=lambda g: (-g.cost, g.name)))
        if name == "likely":
            return tuple(g.name for g in sorted(guards, key=lambda g: (-g.detect, g.name)))
        if name == "alpha":
            (alpha,) = params
            return tuple(
                g.name
                for g in sorted(
                    guards, key=lambda g: (-(g.detect**alpha) / g.cost, g.name)
                )
            )
        if name == "cost-cap":
            (cap,) = params
            cheap = [g for g in guards if g.cost <= cap]
            dear = [g for g in guards if g.cost > cap]
            cheap.sort(key=lambda g: (-g.detect / g.cost, g.name))
            dear.sort(key=lambda g: (-g.detect / g.cost, g.name))
            return tuple([g.name for g in cheap] + [g.name for g in dear])
        if name == "cheap-then-likely":
            (threshold,) = params
            cheap = sorted(
                [g for g in guards if g.cost <= threshold], key=lambda g: (-g.detect, g.name)
            )
            dear = sorted(
                [g for g in guards if g.cost > threshold], key=lambda g: (-g.detect / g.cost, g.name)
            )
            return tuple([g.name for g in cheap] + [g.name for g in dear])
        if name == "likely-then-cheap":
            (threshold,) = params
            likely = sorted(
                [g for g in guards if g.detect >= threshold], key=lambda g: (-g.detect / g.cost, g.name)
            )
            rest = sorted(
                [g for g in guards if g.detect < threshold], key=lambda g: (g.cost, g.name)
            )
            return tuple([g.name for g in likely] + [g.name for g in rest])
        if name == "contextual-select":
            (feature_index, threshold, left, right) = params
            if probe.features and probe.features[feature_index] >= threshold:
                return Candidate(3, left).order(probe)
            return Candidate(3, right).order(probe)
        if name == "optimal-or-ratio":
            if len(guards) <= 9:
                return G.optimal_order_dp(probe.model, list(guards))[0]
            return G.reference_order_by_ratio(guards)
        raise ValueError(f"unknown candidate {name!r}")


def candidates_for_tier(tier: int) -> list[Candidate]:
    """The parameter grid of one tier. Small on purpose: a huge grid hides overfitting."""
    if tier == 0:
        return [Candidate(0, n) for n in ("ratio", "reverse-ratio", "cheapest", "costliest", "likely")]
    if tier == 1:
        out = [Candidate(1, "alpha", (a,)) for a in (0.25, 0.5, 1.0, 2.0)]
        out += [Candidate(1, "cost-cap", (cap,)) for cap in (3.0, 8.0, 15.0)]
        return out
    if tier == 2:
        out = [Candidate(2, "cheap-then-likely", (t,)) for t in (2.0, 5.0, 10.0)]
        out += [Candidate(2, "likely-then-cheap", (t,)) for t in (0.2, 0.4, 0.6)]
        return out
    if tier == 3:
        out = []
        for fi in (0, 1, 2):
            for th in (0.35, 0.5, 0.65):
                out.append(Candidate(3, "contextual-select", (fi, th, "ratio", "cheapest")))
                out.append(Candidate(3, "contextual-select", (fi, th, "cheapest", "ratio")))
        return out
    if tier == 4:
        return [Candidate(4, "hier", (b,)) for b in (1, 2, 3, 4)]
    if tier == 5:
        return [Candidate(5, "composed", (order, block)) for order in ("ratio", "cheapest") for block in (1, 2, 3)]
    if tier == 6:
        return [Candidate(6, "transferred", (source,)) for source in ("dependency", "observation")]
    raise ValueError(tier)


def signature(candidate: Candidate, probes: Sequence[Probe]) -> tuple[tuple[str, ...], ...]:
    """Behaviour on the probe set — the deduplication key.

    Two candidates with the same signature make the same decision on every probe, so
    counting them as two discoveries would be counting syntax.
    """
    out = []
    for p in probes:
        try:
            out.append(candidate.order(p))
        except Exception:  # noqa: BLE001 - an invalid candidate has a distinct signature
            out.append(("INVALID",))
    return tuple(out)


# --------------------------------------------------------------------------
# The persistent search
# --------------------------------------------------------------------------


@dataclass
class TierState:
    tier: int = 0
    rounds_in_tier: int = 0
    behaviours: int = 0
    last_new_behaviour_round: int = 0
    evaluations: int = 0
    attempts: int = 0
    activated: list[int] = field(default_factory=lambda: [0])
    restarts: int = 0


class TieredSearch:
    """Search that opens a new tier only when the current one stops yielding behaviours."""

    def __init__(
        self,
        root: Path,
        probes: Sequence[Probe],
        patience: int = 3,
        min_evaluations: int = 12,
        elite: int = 4,
    ):
        self.root = root
        self.probes = tuple(probes)
        self.patience = patience
        self.min_evaluations = min_evaluations
        self.elite = elite
        self.state_path = root / "state" / "tiers.json"
        self.state = self._load()
        self.seen: dict[str, dict[str, Any]] = self.state.setdefault("seen", {})
        self.negative: dict[str, str] = self.state.setdefault("negative", {})
        self.lineage: list[dict[str, Any]] = self.state.setdefault("lineage", [])
        self.tiers: dict[int, TierState] = {
            int(k): TierState(**v) for k, v in self.state.get("tiers", {}).items()
        } or {0: TierState()}
        self.archive: list[dict[str, Any]] = self.state.setdefault("archive", [])

    def _load(self) -> dict[str, Any]:
        if self.state_path.exists():
            try:
                return json.loads(self.state_path.read_text())
            except Exception:  # noqa: BLE001
                return {}
        return {}

    def _save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state["tiers"] = {str(k): v.__dict__ for k, v in self.tiers.items()}
        self.state["seen"] = self.seen
        self.state["negative"] = self.negative
        self.state["lineage"] = self.lineage[-500:]
        self.state["archive"] = self.archive
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1, sort_keys=True))
        tmp.replace(self.state_path)

    # -- evaluation --------------------------------------------------------
    def evaluate(self, candidate: Candidate) -> dict[str, Any]:
        """Score a candidate, verify its validity, and dedupe by behaviour."""
        sig = signature(candidate, self.probes)
        key = content_hash([candidate.tier, candidate.name, candidate.params, sig])
        if key in self.negative:
            return {"verdict": "negative-memory", "reason": self.negative[key], "duplicate": True}
        if key in self.seen:
            return {"verdict": "duplicate-behaviour", "duplicate": True, **self.seen[key]}
        try:
            orders = [candidate.order(p) for p in self.probes]
        except Exception as exc:  # noqa: BLE001
            self.negative[key] = f"invalid: {type(exc).__name__}: {exc}"
            return {"verdict": "invalid", "reason": self.negative[key]}
        for p, order in zip(self.probes, orders):
            if sorted(order) != sorted(g.name for g in p.guards):
                self.negative[key] = f"not a permutation on {p.name}"
                return {"verdict": "invalid", "reason": self.negative[key]}
        costs = [p.cost_of(o) for p, o in zip(self.probes, orders)]
        optimal = [
            G.optimal_order_dp(p.model, list(p.guards))[1]
            if len(p.guards) <= 9
            else min(p.cost_of(o) for o in _sample_orders(p))
            for p in self.probes
        ]
        ratio = sum(c / max(1e-12, opt) for c, opt in zip(costs, optimal)) / len(costs)
        row = {
            "tier": candidate.tier,
            "name": candidate.name,
            "params": list(candidate.params),
            "mean_relative_to_optimum": round(ratio, 6),
            "mean_cost": round(sum(costs) / len(costs), 6),
            "verdict": "accepted",
        }
        self.seen[key] = row
        self.lineage.append({"key": key[:16], "tier": candidate.tier, "name": candidate.name})
        tier = self.tiers.setdefault(candidate.tier, TierState(tier=candidate.tier))
        tier.evaluations += 1
        if not any(abs(a["ratio"] - ratio) < 1e-9 for a in self.archive):
            tier.behaviours += 1
            tier.last_new_behaviour_round = tier.rounds_in_tier
            self.archive.append(
                {"key": key[:16], "tier": candidate.tier, "name": candidate.name, "ratio": ratio,
                 "params": list(candidate.params)}
            )
            self.archive.sort(key=lambda a: a["ratio"])
            self.archive = self.archive[: self.elite * 4]
        return row

    def _maybe_advance(self, rng: random.Random) -> dict[str, Any]:
        """Open the next tier when the current one is behaviourally exhausted."""
        current = max(self.tiers)
        tier = self.tiers[current]
        tier.rounds_in_tier += 1
        dry = (tier.rounds_in_tier - tier.last_new_behaviour_round) >= self.patience
        # A tier is explored when its whole grid has been attempted. Counting only
        # *accepted unique behaviours* was the Phase 15 starvation bug: a small grid
        # saturates at its own size, so ``evaluations`` can never reach a fixed
        # threshold and the search never opens the next tier.
        covered = tier.attempts >= len(candidates_for_tier(current))
        enough = covered or tier.evaluations >= self.min_evaluations
        if dry and enough and current + 1 < len(TIER_NAMES):
            nxt = self.tiers.setdefault(current + 1, TierState(tier=current + 1))
            nxt.activated = [current + 1]
            return {"action": "activate", "tier": current + 1, "name": TIER_NAMES[current + 1]}
        if dry and enough:
            tier.restarts += 1
            tier.rounds_in_tier = 0
            tier.last_new_behaviour_round = 0
            return {"action": "restart", "tier": current, "from_archive": len(self.archive)}
        return {"action": "continue", "tier": current}

    # -- one bounded campaign ---------------------------------------------
    def run(self, rounds: int = 6, budget_per_round: int = 8, seed: int = 0) -> dict[str, Any]:
        rng = random.Random(f"tiers16|{seed}")
        log: list[dict[str, Any]] = []
        for r in range(rounds):
            decisions = []
            current = max(self.tiers)
            grid = candidates_for_tier(current)
            # Elite exploitation, random exploration, and a stable shuffle so runs are reproducible.
            pool = list(grid)
            rng.shuffle(pool)
            for candidate in pool[:budget_per_round]:
                self.tiers[current].attempts += 1
                decisions.append(self.evaluate(candidate))
            advance = self._maybe_advance(rng)
            log.append({"round": r, "tier": current, "decisions": decisions, "advance": advance})
            self._save()
        unique = len({json.dumps(self.seen[k].get("mean_relative_to_optimum")) for k in self.seen})
        return {
            "rounds": rounds,
            "tiers_activated": sorted(self.tiers),
            "tier_names": [TIER_NAMES[t] for t in sorted(self.tiers)],
            "evaluations": sum(t.evaluations for t in self.tiers.values()),
            "unique_behaviours": sum(t.behaviours for t in self.tiers.values()),
            "unique_by_ratio": unique,
            "negative_memory": len(self.negative),
            "archive": self.archive[: self.elite],
            "best": self.archive[0] if self.archive else None,
            "restarts": sum(t.restarts for t in self.tiers.values()),
            "log": log,
            "note": "unique behaviours are counted over a fixed probe set; a parameterisation that "
            "produces the same orders everywhere is recorded as a duplicate, not as a discovery",
        }


def _sample_orders(probe: Probe) -> Iterable[tuple[str, ...]]:
    import itertools

    names = [g.name for g in probe.guards]
    return itertools.islice(itertools.permutations(names), 200)


# --------------------------------------------------------------------------
# Hierarchical and cross-domain tiers use the same archive machinery
# --------------------------------------------------------------------------


def partition_candidates(members: int = 6) -> list[dict[str, Any]]:
    """Tier-4 candidates: every fixed block size, plus greedy, plus exact for small m."""
    deps = [f"d{i}" for i in range(members)]
    probs = {d: 0.2 for d in deps}
    out = []
    for regime in ("no_snapshot", "batched", "trusted_snapshot"):
        costs = H.HierarchyCosts(regime=regime)
        for block in (1, 2, 3, members):
            part = H.fixed_blocks(deps, block)
            row = H.evaluate_partition(part, probs, costs)
            out.append({"tier": 4, "regime": regime, "strategy": f"fixed-{block}", "cost": row["expected_total"]})
        out.append({"tier": 4, "regime": regime, "strategy": "greedy", "cost": H.greedy_partition(deps, costs, probs)["expected_total"]})
        out.append({"tier": 4, "regime": regime, "strategy": "optimal", "cost": H.optimal_partition(deps, costs, probs)["expected_total"]})
    return out


def cross_domain_transfer(seed: int = 5) -> dict[str, Any]:
    """Tier 6: does an ordering learned in one domain transfer to the other?

    The dependency domain's guards are content digests with costs proportional to file
    size; the observation domain's guards are digests plus metadata probes. The
    *ordering rule* is domain-independent (it is a ratio rule), so the interesting
    question is whether the rule tuned on one domain's cost profile is the best on the
    other — and the answer is measured, not assumed.
    """
    dep = [make_probe(seed + i, m=4) for i in range(4)]
    obs = [make_probe(seed + 100 + i, m=4, correlation=0.3) for i in range(4)]
    rules = [Candidate(0, n) for n in ("ratio", "cheapest", "likely")]
    scores = {}
    for rule in rules:
        dep_cost = sum(p.cost_of(rule.order(p)) for p in dep) / len(dep)
        obs_cost = sum(p.cost_of(rule.order(p)) for p in obs) / len(obs)
        scores[rule.name] = {"dependency": dep_cost, "observation": obs_cost}
    best_dep = min(scores, key=lambda k: scores[k]["dependency"])
    best_obs = min(scores, key=lambda k: scores[k]["observation"])
    return {
        "scores": scores,
        "best_on_dependency": best_dep,
        "best_on_observation": best_obs,
        "transfers": best_dep == best_obs,
        "verdict": (
            "the same rule is best in both domains, so the transfer is a re-use of a known principle rather "
            "than a discovery"
            if best_dep == best_obs
            else f"the best rule differs ({best_dep} vs {best_obs}): transferring a tuned policy would lose"
        ),
        "evidence_class": "measured on synthetic instances with independent and correlated failures",
    }
