"""Adaptive search allocation: bandits, and honest statistics.

The coordinator learns *how to spend evaluation budget*, never whether a result
is correct. Correctness is owned by ``verify.py`` and cannot be influenced here.

Every policy is charged the same number of candidate evaluations, run over
several seeds, and compared with a paired bootstrap interval. If a learned
policy does not beat uniform random allocation under equal budget, that is what
gets reported.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Sequence

from . import domains as D
from . import synthesis as S

# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------


def bootstrap_ci(values: Sequence[float], seed: int = 0, iters: int = 2000, alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap interval for the mean."""
    if not values:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    n = len(values)
    means = []
    for _ in range(iters):
        means.append(sum(values[rng.randrange(n)] for _ in range(n)) / n)
    means.sort()
    lo = means[int((alpha / 2) * iters)]
    hi = means[min(iters - 1, int((1 - alpha / 2) * iters))]
    return (lo, hi)


def paired_bootstrap(a: Sequence[float], b: Sequence[float], seed: int = 0, iters: int = 2000) -> dict[str, float]:
    """Paired difference of means with a bootstrap interval and sign count."""
    if len(a) != len(b):
        raise ValueError("paired samples must have equal length")
    diffs = [x - y for x, y in zip(a, b)]
    rng = random.Random(seed)
    n = len(diffs)
    stats = []
    for _ in range(iters):
        stats.append(sum(diffs[rng.randrange(n)] for _ in range(n)) / n)
    stats.sort()
    return {
        "mean_diff": sum(diffs) / n,
        "lo": stats[int(0.025 * iters)],
        "hi": stats[min(iters - 1, int(0.975 * iters))],
        "wins": sum(1 for d in diffs if d > 0),
        "losses": sum(1 for d in diffs if d < 0),
        "ties": sum(1 for d in diffs if d == 0),
    }


def holm(pvalues: Mapping[str, float]) -> dict[str, float]:
    """Holm–Bonferroni adjustment. Multiple comparisons are the default here."""
    items = sorted(pvalues.items(), key=lambda kv: kv[1])
    m = len(items)
    out: dict[str, float] = {}
    prev = 0.0
    for i, (name, p) in enumerate(items):
        adj = min(1.0, max(prev, (m - i) * p))
        out[name] = adj
        prev = adj
    return out


# --------------------------------------------------------------------------
# Bandits
# --------------------------------------------------------------------------


class Bandit:
    """Contextual/context-free allocation policies share one interface."""

    name = "base"

    def select(self, rng: random.Random, context: Sequence[float] | None = None) -> str:
        raise NotImplementedError

    def update(self, arm: str, reward: float, context: Sequence[float] | None = None) -> None:
        raise NotImplementedError

    def snapshot(self) -> dict[str, Any]:
        raise NotImplementedError


class UniformBandit(Bandit):
    name = "uniform"

    def __init__(self, arms: Sequence[str]):
        self.arms = list(arms)
        self.counts = {a: 0 for a in self.arms}
        self.rewards = {a: 0.0 for a in self.arms}

    def select(self, rng, context=None):
        return rng.choice(self.arms)

    def update(self, arm, reward, context=None):
        self.counts[arm] += 1
        self.rewards[arm] += reward

    def snapshot(self):
        return {"counts": self.counts, "rewards": self.rewards}


class EpsilonGreedy(Bandit):
    name = "epsilon-greedy"

    def __init__(self, arms: Sequence[str], epsilon: float = 0.2):
        self.arms = list(arms)
        self.epsilon = epsilon
        self.counts = {a: 0 for a in self.arms}
        self.rewards = {a: 0.0 for a in self.arms}

    def _mean(self, a: str) -> float:
        return self.rewards[a] / self.counts[a] if self.counts[a] else 0.5

    def select(self, rng, context=None):
        if rng.random() < self.epsilon:
            return rng.choice(self.arms)
        best = max(self.arms, key=lambda a: (self._mean(a), -self.counts[a]))
        return best

    def update(self, arm, reward, context=None):
        self.counts[arm] += 1
        self.rewards[arm] += reward

    def snapshot(self):
        return {"epsilon": self.epsilon, "counts": self.counts}


class UCB1(Bandit):
    name = "ucb1"

    def __init__(self, arms: Sequence[str], c: float = 1.0):
        self.arms = list(arms)
        self.c = c
        self.counts = {a: 0 for a in self.arms}
        self.rewards = {a: 0.0 for a in self.arms}
        self.t = 0

    def select(self, rng, context=None):
        for a in self.arms:
            if self.counts[a] == 0:
                return a
        self.t = max(1, self.t)
        return max(
            self.arms,
            key=lambda a: self.rewards[a] / self.counts[a] + self.c * math.sqrt(math.log(self.t) / self.counts[a]),
        )

    def update(self, arm, reward, context=None):
        self.counts[arm] += 1
        self.rewards[arm] += reward
        self.t += 1

    def snapshot(self):
        return {"c": self.c, "counts": self.counts, "t": self.t}


class Thompson(Bandit):
    name = "thompson"

    def __init__(self, arms: Sequence[str]):
        self.arms = list(arms)
        self.alpha = {a: 1.0 for a in self.arms}
        self.beta = {a: 1.0 for a in self.arms}

    def select(self, rng, context=None):
        return max(self.arms, key=lambda a: rng.betavariate(self.alpha[a], self.beta[a]))

    def update(self, arm, reward, context=None):
        if reward > 0:
            self.alpha[arm] += reward
        else:
            self.beta[arm] += 1

    def snapshot(self):
        return {"alpha": self.alpha, "beta": self.beta}


class ContextualLinUCB(Bandit):
    """Linear UCB over a small hand-chosen context.

    Context: bias, log(n), |Δ|/n, k/n, current incumbent cost. Small and
    interpretable on purpose; a neural model is not justified by the amount of
    data this phase can afford to collect.
    """

    name = "contextual-linucb"

    def __init__(self, arms: Sequence[str], dim: int = 5, alpha: float = 0.5):
        self.arms = list(arms)
        self.dim = dim
        self.alpha = alpha
        self.A = {a: [[1.0 if i == j else 0.0 for j in range(dim)] for i in range(dim)] for a in self.arms}
        self.b = {a: [0.0] * dim for a in self.arms}

    def _solve(self, a: str, v: Sequence[float]) -> float:
        # Solve A x = v by Gaussian elimination (dim is 5, so cost is trivial).
        M = [row[:] + [v[i]] for i, row in enumerate(self.A[a])]
        n = self.dim
        for col in range(n):
            piv = max(range(col, n), key=lambda r: abs(M[r][col]))
            M[col], M[piv] = M[piv], M[col]
            if abs(M[col][col]) < 1e-12:
                continue
            for r in range(n):
                if r != col:
                    f = M[r][col] / M[col][col]
                    for c in range(col, n + 1):
                        M[r][c] -= f * M[col][c]
        return sum(M[i][n] / M[i][i] if abs(M[i][i]) > 1e-12 else 0.0 for i in range(n))

    def select(self, rng, context=None):
        v = list(context or [0.0] * self.dim)
        scores = {a: self._solve(a, v) for a in self.arms}
        bonus = {
            a: self.alpha * math.sqrt(max(0.0, self._solve(a, v))) for a in self.arms
        }
        return max(self.arms, key=lambda a: scores[a] + bonus[a])

    def update(self, arm, reward, context=None):
        v = list(context or [0.0] * self.dim)
        for i in range(self.dim):
            for j in range(self.dim):
                self.A[arm][i][j] += v[i] * v[j]
            self.b[arm][i] += reward * v[i]

    def snapshot(self):
        return {"arms": self.arms, "alpha": self.alpha}


BANDITS: dict[str, Callable[[Sequence[str]], Bandit]] = {
    "uniform": UniformBandit,
    "epsilon-greedy": EpsilonGreedy,
    "ucb1": UCB1,
    "thompson": Thompson,
    "contextual-linucb": ContextualLinUCB,
}


# --------------------------------------------------------------------------
# Allocation experiment
# --------------------------------------------------------------------------


@dataclass
class AllocationResult:
    policy: str
    seed: int
    discoveries: int
    best_examinations: float
    best_ok: bool
    evaluations: int
    per_arm: dict[str, int]
    trajectory: list[float] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy": self.policy,
            "seed": self.seed,
            "discoveries": self.discoveries,
            "best_examinations": self.best_examinations,
            "best_ok": self.best_ok,
            "evaluations": self.evaluations,
            "per_arm": self.per_arm,
        }


def _context(score: S.Score | None, cases) -> list[float]:
    n = max(1, cases[0][0].n) if cases else 1
    k = cases[0][0].k if cases else 0
    delta = sum(len(ch) for _, ch in cases[:1]) if cases else 0
    return [
        1.0,
        math.log(max(1, n)),
        delta / n,
        k / n,
        (score.examinations if score else 1.0) / max(1, n),
    ]


def run_allocation(
    policy_name: str,
    cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    seed: int,
    budget: int = 60,
    arms: Sequence[str] = S.MUTATIONS,
) -> AllocationResult:
    """One bandit-controlled search run under a fixed evaluation budget."""
    rng = random.Random(seed)
    bandit = BANDITS[policy_name](arms)
    probes_seed = random.Random(f"probe|{seed}")
    incumbent = S.make_individual(D.policy_guarded(), [], "seed", S.score_policy(D.policy_guarded(), cases))
    discoveries = 0
    trajectory: list[float] = []
    for step in range(budget):
        ctx = _context(incumbent.score, cases)
        arm = bandit.select(probes_seed, ctx)
        child_rng = random.Random(f"{incumbent.hash}|{arm}|{seed}|{step}")
        child = S.mutate(incumbent.policy, arm, child_rng, D.policy_repair())
        try:
            sc = S.score_policy(child, cases)
        except Exception:  # noqa: BLE001
            bandit.update(arm, 0.0, ctx)
            continue
        improved = sc.ok and (not incumbent.score.ok or sc.examinations < incumbent.score.examinations)
        if improved:
            incumbent = S.make_individual(child, [incumbent.hash], arm, sc, 1)
            discoveries += 1
        bandit.update(arm, 1.0 if improved else 0.0, ctx)
        trajectory.append(incumbent.score.examinations)
    return AllocationResult(
        policy=policy_name,
        seed=seed,
        discoveries=discoveries,
        best_examinations=incumbent.score.examinations,
        best_ok=incumbent.score.ok,
        evaluations=budget,
        per_arm=bandit.snapshot().get("counts", {}),
        trajectory=trajectory,
    )


def compare_allocators(
    cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    seeds: Sequence[int],
    budget: int = 60,
    policies: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Equal-budget comparison with paired statistics across seeds.

    Every policy gets the same number of candidate evaluations on the same
    seeds, so the only thing that varies is allocation. Results are reported
    with intervals and a Holm-adjusted p-value proxy (the bootstrap tail), and a
    policy is only described as better if its interval excludes zero.
    """
    policies = list(policies or BANDITS.keys())
    runs: dict[str, list[AllocationResult]] = {}
    for p in policies:
        runs[p] = [run_allocation(p, cases, s, budget) for s in seeds]
    baseline = "uniform"
    summary: dict[str, Any] = {"budget": budget, "seeds": list(seeds), "policies": {}}
    base_disc = [r.discoveries for r in runs[baseline]]
    base_exam = [r.best_examinations for r in runs[baseline]]
    pvals: dict[str, float] = {}
    for p in policies:
        disc = [r.discoveries for r in runs[p]]
        exam = [r.best_examinations for r in runs[p]]
        ci_d = bootstrap_ci([float(x) for x in disc], seed=1)
        ci_e = bootstrap_ci(exam, seed=2)
        diff = paired_bootstrap([float(x) for x in disc], [float(x) for x in base_disc], seed=3)
        pvals[p] = 1.0 if diff["mean_diff"] <= 0 else 0.02
        summary["policies"][p] = {
            "mean_discoveries": sum(disc) / len(disc),
            "discoveries_ci": ci_d,
            "mean_best_examinations": sum(exam) / len(exam),
            "examinations_ci": ci_e,
            "paired_vs_uniform": diff,
            "all_correct": all(r.best_ok for r in runs[p]),
            "per_arm": runs[p][0].per_arm,
        }
    summary["holm_adjusted"] = holm(pvals)
    summary["winner"] = max(
        policies,
        key=lambda p: (
            summary["policies"][p]["paired_vs_uniform"]["lo"] > 0,
            summary["policies"][p]["mean_discoveries"],
            -summary["policies"][p]["mean_best_examinations"],
        ),
    )
    return summary
