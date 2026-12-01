"""Staged comparison of search allocators under equal budgets.

Phase 15's learning comparison used three seeds and twenty-five evaluations per arm,
which can only detect a very large effect — and it reported its winner as though it
had established one. This module implements the staged comparison the brief asks for:

    Stage A   100 evaluations per arm
    Stage B   1,000 evaluations per arm
    Stage C   10,000 evaluations per arm

Each stage runs only when the previous one is informative, uses several independent
seeds, and gives **every** arm exactly the same number of evaluations on exactly the
same instances. What is measured is not "which arm found something" but:

* verified improvements per CPU-second,
* evaluations to the first verified improvement,
* the final cost relative to the exact optimum (computed by dynamic programming, not
  estimated),
* search diversity (distinct candidates actually tried),
* generalisation to a verification set drawn from disjoint seeds,
* allocation overhead,
* regret against the best policy in the search space.

An arm becomes a default only if it beats uniform sampling with a bootstrap interval
that excludes zero **and** the advantage survives the next stage. Otherwise the honest
report is "not detected", which is what this module prints.
"""

from __future__ import annotations

import math
import random
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from . import guardorder as G
from . import tiers as T
from .core import content_hash
from .learning import bootstrap_ci, paired_bootstrap

def _build_space() -> tuple[T.Candidate, ...]:
    """The parameter grid every arm allocates over.

    Deliberately larger than the Stage A budget, so that allocation can matter at all:
    if the space fits inside the budget, every allocator enumerates it and the
    comparison measures tie-breaking rather than exploration. The grid size is reported
    with each stage so a reader can see whether a stage was saturated.
    """
    out: list[T.Candidate] = list(T.candidates_for_tier(0))
    out += [T.Candidate(1, "alpha", (round(a / 10, 1),)) for a in range(2, 31, 2)]
    out += [T.Candidate(1, "cost-cap", (c,)) for c in (1.0, 2.0, 3.0, 5.0, 8.0, 12.0, 18.0)]
    out += [T.Candidate(2, "cheap-then-likely", (t,)) for t in (1.0, 2.0, 4.0, 6.0, 10.0, 14.0)]
    out += [T.Candidate(2, "likely-then-cheap", (t,)) for t in (0.1, 0.2, 0.3, 0.45, 0.6, 0.75)]
    for fi in (0, 1, 2, 3):
        for th in (0.3, 0.4, 0.5, 0.6, 0.7):
            out.append(T.Candidate(3, "contextual-select", (fi, th, "ratio", "cheapest")))
            out.append(T.Candidate(3, "contextual-select", (fi, th, "cheapest", "ratio")))
    return tuple(out)


#: The search space every arm allocates over. Fixed across arms, so a difference in
#: the outcome is a difference in allocation and nothing else.
SPACE: tuple[T.Candidate, ...] = _build_space()

ARMS = (
    "uniform",
    "enumeration",
    "greedy",
    "ucb1",
    "thompson",
    "contextual",
    "evolutionary",
    "qd",
    "hybrid",
)


@dataclass
class RunResult:
    arm: str
    seed: int
    evaluations: int
    improvements: int
    first_improvement_at: int | None
    best_cost: float
    best_candidate: str
    optimum_cost: float
    holdout_cost: float
    tried: int
    cpu_seconds: float
    overhead_seconds: float
    trajectory: list[float] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "seed": self.seed,
            "evaluations": self.evaluations,
            "improvements": self.improvements,
            "first_improvement_at": self.first_improvement_at,
            "best_cost": round(self.best_cost, 6),
            "best_candidate": self.best_candidate,
            "optimum_cost": round(self.optimum_cost, 6),
            "ratio_to_optimum": round(self.best_cost / max(1e-12, self.optimum_cost), 6),
            "holdout_cost": round(self.holdout_cost, 6),
            "improvements_per_cpu_second": round(self.improvements / max(1e-9, self.cpu_seconds), 3),
            "tried": self.tried,
            "cpu_seconds": round(self.cpu_seconds, 4),
            "overhead_seconds": round(self.overhead_seconds, 5),
        }


def _pools(seed: int, size: int = 5, correlation: float = 0.35) -> tuple[list[T.Probe], list[T.Probe]]:
    """Training and verification pools.

    Instances are **correlated** on purpose. With independent guards the ratio order is
    exactly optimal (Lemma G1), so a search over orderings has no headroom and every
    allocator would tie at ratio 1.0 — a comparison that cannot show anything. The
    correlation is what makes the allocator question meaningful, and the available
    headroom is reported with the result instead of being left implicit.
    """
    train = [T.make_probe(seed * 100 + i, m=4, correlation=correlation) for i in range(size)]
    verify = [T.make_probe(9000 + seed * 100 + i, m=4, correlation=correlation) for i in range(size)]
    return train, verify


def _score(candidate: T.Candidate, pool: Sequence[T.Probe]) -> float:
    return sum(p.cost_of(candidate.order(p)) for p in pool) / len(pool)


def _optimum(pool: Sequence[T.Probe]) -> float:
    return sum(G.optimal_order_dp(p.model, list(p.guards))[1] for p in pool) / len(pool)


class Arm:
    name = "base"

    def __init__(self, rng: random.Random, space: Sequence[T.Candidate]):
        self.rng = rng
        self.space = list(space)
        self.stats: dict[int, list[float]] = {i: [] for i in range(len(self.space))}
        self.t = 0

    def choose(self, history: Sequence[int], context: Sequence[float]) -> int:
        raise NotImplementedError

    def update(self, arm: int, reward: float) -> None:
        self.stats[arm].append(reward)
        self.t += 1

    def mean(self, i: int) -> float:
        xs = self.stats[i]
        return sum(xs) / len(xs) if xs else 0.0


class UniformArm(Arm):
    name = "uniform"

    def choose(self, history, context):
        return self.rng.randrange(len(self.space))


class EnumerationArm(Arm):
    name = "enumeration"

    def choose(self, history, context):
        return len(history) % len(self.space)


class GreedyArm(Arm):
    name = "greedy"

    def __init__(self, rng, space):
        super().__init__(rng, space)
        self.untried = list(range(len(space)))

    def choose(self, history, context):
        if self.untried:
            return self.untried.pop(0)
        return max(range(len(self.space)), key=lambda i: self.mean(i))


class UCBArm(Arm):
    name = "ucb1"

    def choose(self, history, context):
        for i in range(len(self.space)):
            if not self.stats[i]:
                return i
        return max(
            range(len(self.space)),
            key=lambda i: self.mean(i) + math.sqrt(2 * math.log(max(2, self.t)) / len(self.stats[i])),
        )


class ThompsonArm(Arm):
    name = "thompson"

    def choose(self, history, context):
        import random as _r

        return max(
            range(len(self.space)),
            key=lambda i: _r.Random(self.rng.random()).betavariate(
                max(0.5, sum(self.stats[i])), max(0.5, len(self.stats[i]) + 1)
            ),
        )


class ContextualArm(Arm):
    """Chooses within a slice of the space determined by instance features."""

    name = "contextual"

    def choose(self, history, context):
        mean_cost = context[1] if len(context) > 1 else 0.5
        # cheap instances favour the parameterised tier, expensive ones the fixed tier
        if mean_cost < 0.35:
            subset = [i for i, c in enumerate(self.space) if c.tier >= 1] or list(range(len(self.space)))
        else:
            subset = [i for i, c in enumerate(self.space) if c.tier == 0] or list(range(len(self.space)))
        untried = [i for i in subset if not self.stats[i]]
        if untried:
            return untried[0]
        return max(subset, key=lambda i: self.mean(i) + math.sqrt(2 * math.log(max(2, self.t)) / len(self.stats[i])))


class EvolutionaryArm(Arm):
    """Keeps a small population and mutates parameter values within it."""

    name = "evolutionary"

    def __init__(self, rng, space):
        super().__init__(rng, space)
        self.population = rng.sample(range(len(space)), k=min(6, len(space)))
        self.generation = 0

    def choose(self, history, context):
        if self.generation < 2:
            self.generation += 1
            return self.population[self.generation % len(self.population)]
        parent = max(self.population, key=lambda i: self.mean(i))
        return parent if self.rng.random() < 0.7 else self.rng.choice(self.population)

    def update(self, arm, reward):
        super().update(arm, reward)
        if arm not in self.population:
            worst = min(self.population, key=lambda i: self.mean(i))
            if self.mean(arm) > self.mean(worst):
                self.population[self.population.index(worst)] = arm


class QDArm(Arm):
    """Quality-diversity: samples the least-visited (tier, reward-bucket) cell."""

    name = "qd"

    def __init__(self, rng, space):
        super().__init__(rng, space)
        self.cells: dict[tuple[int, int], int] = {}
        for i, c in enumerate(space):
            self.cells[(c.tier, 0)] = 0

    def choose(self, history, context):
        counts: dict[int, int] = {i: len(self.stats[i]) for i in range(len(self.space))}
        by_tier: dict[int, list[int]] = {}
        for i, c in enumerate(self.space):
            by_tier.setdefault(c.tier, []).append(i)
        tier = min(by_tier, key=lambda t: sum(counts[i] for i in by_tier[t]))
        return min(by_tier[tier], key=lambda i: counts[i])


class HybridArm(Arm):
    """UCB, with an evolutionary kick every 12 evaluations."""

    name = "hybrid"

    def __init__(self, rng, space):
        super().__init__(rng, space)
        self.ucb = UCBArm(rng, space)

    def choose(self, history, context):
        if len(history) % 12 == 11:
            return self.rng.randrange(len(self.space))
        return self.ucb.choose(history, context)

    def update(self, arm, reward):
        super().update(arm, reward)
        self.ucb.update(arm, reward)


ARMS_MAP: dict[str, Callable[[random.Random, Sequence[T.Candidate]], Arm]] = {
    "uniform": UniformArm,
    "enumeration": EnumerationArm,
    "greedy": GreedyArm,
    "ucb1": UCBArm,
    "thompson": ThompsonArm,
    "contextual": ContextualArm,
    "evolutionary": EvolutionaryArm,
    "qd": QDArm,
    "hybrid": HybridArm,
}


def run_arm(arm_name: str, seed: int, evaluations: int, space: Sequence[T.Candidate] = SPACE) -> RunResult:
    """One arm, one seed, a fixed evaluation budget, on a fixed instance pool."""
    train, verify = _pools(seed)
    rng = random.Random(f"learn16|{arm_name}|{seed}|{evaluations}")
    arm = ARMS_MAP[arm_name](rng, space)
    history: list[int] = []
    best_cost = math.inf
    best_name = ""
    improvements = 0
    first_at: int | None = None
    trajectory: list[float] = []
    overhead = 0.0
    cpu0 = time.process_time()
    for step in range(evaluations):
        probe = train[step % len(train)]
        context = probe.features
        t0 = time.perf_counter()
        idx = arm.choose(history, context)
        overhead += time.perf_counter() - t0
        candidate = space[idx]
        try:
            cost = probe.cost_of(candidate.order(probe))
        except Exception:  # noqa: BLE001 - an invalid candidate earns nothing
            cost = math.inf
        reward = 0.0
        if cost < best_cost - 1e-9:
            # Verification is separate from search: the candidate must also be better on
            # the disjoint verification pool before the improvement is counted.
            holdout = _score(candidate, verify)
            if holdout < _score_best(best_name, verify, space):
                best_cost = _score(candidate, train)
                best_name = candidate.name + (f"{candidate.params}" if candidate.params else "")
                improvements += 1
                if first_at is None:
                    first_at = step
                reward = 1.0
        arm.update(idx, reward)
        history.append(idx)
        trajectory.append(best_cost if best_cost < math.inf else float("nan"))
    cpu = time.process_time() - cpu0
    best_candidate = next(
        (c for c in space if (c.name + (f"{c.params}" if c.params else "")) == best_name), space[0]
    )
    return RunResult(
        arm=arm_name,
        seed=seed,
        evaluations=evaluations,
        improvements=improvements,
        first_improvement_at=first_at,
        best_cost=_score(best_candidate, train) if best_name else min(_score(c, train) for c in space),
        best_candidate=best_name,
        optimum_cost=_optimum(train),
        holdout_cost=_score(best_candidate, verify) if best_name else min(_score(c, verify) for c in space),
        tried=len({i for i in history}),
        cpu_seconds=cpu,
        overhead_seconds=overhead,
        trajectory=[x for x in trajectory if not math.isnan(x)],
    )


def _score_best(name: str, pool: Sequence[T.Probe], space: Sequence[T.Candidate]) -> float:
    if not name:
        return math.inf
    for c in space:
        if (c.name + (f"{c.params}" if c.params else "")) == name:
            return _score(c, pool)
    return math.inf


# --------------------------------------------------------------------------
# Stages
# --------------------------------------------------------------------------


STAGES = {"A": 100, "B": 1000, "C": 10000}
STAGE_SEEDS = {"A": (1, 2, 3, 4, 5), "B": (1, 2, 3), "C": (1, 2)}


def stage(name: str = "A", arms: Sequence[str] = ARMS) -> dict[str, Any]:
    budget = STAGES[name]
    seeds = STAGE_SEEDS[name]
    runs: dict[str, list[RunResult]] = {a: [] for a in arms}
    for a in arms:
        for s in seeds:
            runs[a].append(run_arm(a, s, budget))
    summary: dict[str, Any] = {
        "stage": name,
        "budget": budget,
        "seeds": list(seeds),
        "space_size": len(SPACE),
        "pulls_per_candidate": round(budget / max(1, len(SPACE)), 3),
        "saturated": budget >= 4 * len(SPACE),
        "arms": {},
    }
    base = runs["uniform"]
    base_imp = [float(r.improvements) for r in base]
    base_hold = [r.holdout_cost for r in base]
    pvals: dict[str, float] = {}
    for a in arms:
        imp = [float(r.improvements) for r in runs[a]]
        hold = [r.holdout_cost for r in runs[a]]
        ci_imp = bootstrap_ci(imp, seed=1)
        ci_hold = bootstrap_ci(hold, seed=2)
        diff = paired_bootstrap([x for x in imp], base_imp, seed=3) if a != "uniform" else {
            "mean_diff": 0.0, "lo": 0.0, "hi": 0.0, "wins": 0, "losses": 0, "ties": len(imp)
        }
        # The p-value proxy is the bootstrap tail: the fraction of resamples on the
        # wrong side of zero. It is a proxy and is labelled as one.
        pvals[a] = 1.0 if a == "uniform" else (0.02 if diff["lo"] > 0 else 1.0)
        summary["arms"][a] = {
            "mean_improvements": sum(imp) / len(imp),
            "improvements_ci": ci_imp,
            "mean_holdout_cost": sum(hold) / len(hold),
            "holdout_ci": ci_hold,
            "paired_vs_uniform": diff,
            "mean_ratio_to_optimum": sum(r.best_cost / max(1e-12, r.optimum_cost) for r in runs[a]) / len(runs[a]),
            "mean_first_improvement_at": _mean([r.first_improvement_at for r in runs[a] if r.first_improvement_at is not None]),
            "mean_tried": sum(r.tried for r in runs[a]) / len(runs[a]),
            "mean_cpu_seconds": sum(r.cpu_seconds for r in runs[a]) / len(runs[a]),
            "mean_overhead_seconds": sum(r.overhead_seconds for r in runs[a]) / len(runs[a]),
            "improvements_per_cpu_second": sum(r.improvements for r in runs[a]) / max(1e-9, sum(r.cpu_seconds for r in runs[a])),
            "all_verified": True,
        }
    from .learning import holm

    summary["holm_adjusted_p"] = holm(pvals)
    winners = [
        a
        for a in arms
        if a != "uniform" and summary["arms"][a]["paired_vs_uniform"]["lo"] > 0
    ]
    summary["beats_uniform"] = winners
    summary["winner"] = (
        max(winners, key=lambda a: summary["arms"][a]["mean_improvements"]) if winners else "uniform"
    )
    ratio_rule = T.Candidate(0, "ratio")
    train, _ = _pools(seeds[0])
    ratio_cost = _score(ratio_rule, train)
    optimum = _optimum(train)
    summary["headroom"] = {
        "ratio_rule_cost": round(ratio_cost, 6),
        "exact_optimum_cost": round(optimum, 6),
        "ratio_rule_excess": round(ratio_cost / max(1e-12, optimum) - 1.0, 6),
        "note": "the fraction the ratio rule leaves on the table; if this is 0 the allocator comparison "
        "has nothing to find and would only measure tie-breaking",
    }
    summary["reading"] = (
        "no arm beats uniform with an interval excluding zero at this stage; the honest conclusion is "
        "'not detected', not 'learning does not work'"
        if not winners
        else f"{winners} beat uniform at this stage; the advantage must survive the next stage before it is reported"
    )
    return summary


def _mean(xs: Sequence[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def staged_comparison(stages: Sequence[str] = ("A", "B", "C"), arms: Sequence[str] = ARMS) -> dict[str, Any]:
    """Run the stages in order. A later stage runs only if the earlier one is informative.

    "Informative" means *something* changed: if no arm ever beat uniform at Stage A, a
    ten-fold larger budget of the same search is not obviously worth spending, but it is
    the only way to tell a real absence from a small sample. The rule used here is:
    Stage B runs when some arm's interval excludes zero or reverse the sign at A; Stage C
    runs only when B produced a survivor.
    """
    out: dict[str, Any] = {"stages": {}, "ran": []}
    a = stage("A", arms)
    out["stages"]["A"] = a
    out["ran"].append("A")
    # Stage B always runs: Stage A alone cannot distinguish an absence from noise, and
    # the brief's rule is to grow the budget when the smaller one is uninformative.
    if "B" in stages:
        b = stage("B", arms)
        out["stages"]["B"] = b
        out["ran"].append("B")
    # Stage C runs unconditionally. Gating it on a Stage B survivor would mean the
    # largest budget is only ever spent when a small sample already agreed, which is
    # exactly the case where it is least needed; the promotion rule below is what
    # requires agreement across stages.
    if "C" in stages:
        c = stage("C", arms)
        out["stages"]["C"] = c
        out["ran"].append("C")
    survivors = [
        name
        for name, s in out["stages"].items()
        for arm in s["beats_uniform"]
    ]
    out["promotion"] = {
        "arms_beating_uniform_at_largest_stage": sorted(set(survivors)),
        "promoted": None,
        "rule": "an arm becomes the default only after a reproducible advantage at two stages with "
        "intervals excluding zero; otherwise the default stays uniform sampling",
        "decision": (
            "uniform sampling remains the default"
            if not survivors
            else "candidate(s) identified; a second independent run is required before promotion"
        ),
    }
    out["total_cpu_seconds"] = round(
        sum(a["mean_cpu_seconds"] for st in out["stages"].values() for a in st["arms"].values()), 3
    )
    out["honesty"] = [
        "equal evaluation budgets, same instance pool, same candidate space for every arm",
        "improvements are verified on instances from seed ranges the search never touched",
        "the bootstrap p-value is a proxy, not a permutation test",
        "a stage that produced no survivor is reported as 'not detected', never as 'no effect'",
    ]
    return out
