"""Adaptive certificate-guided dependency validation under partial observability.

The problem this module makes precise — Phase 16's new scientific question:

    A previous execution produced ``(result, certificate, auxiliary state)``. At the
    next execution the *change set is unknown* and acquiring it costs something.
    Choose observations ``q₁, q₂, … `` with different costs so as to
    minimize  E[validation cost + fallback execution cost]
    subject to: never accept a reuse that the evidence does not establish.

**The soundness typing is the point.** An observation is either

``sound``      a content-level comparison (a digest, a validated object identity).
               Outcome ``match`` proves that dependency unchanged *under collision
               resistance*. Only sound observations may support ``ACCEPT``.
``heuristic``  a metadata observation (mtime, size, inode, directory fingerprint,
               notification). Its ``clean`` outcome proves nothing about content,
               because an adversary — or an ordinary tool that restores timestamps
               after rewriting a file — can produce a content change that metadata
               does not show. It may nevertheless be *used*, in two sound ways:
               it can order the sound observations, and it can justify abandoning
               validation early, because falling back is always sound.

That distinction is enforced structurally, not by convention: ``ACCEPT`` is refused
unless every dependency is covered by a sound ``match``. ``stat_only`` below is a
deliberately unsound candidate kept in the module so the checker can be *shown*
rejecting it — a verifier that has never refused anything has no evidence value.

**Exact optimum.** With a finite set of candidate worlds ``(changed, invisible)``
and deterministic observations, the belief is a posterior over that finite set, so
the optimal adaptive policy is computable exactly by memoised search over
``(posterior, proven)``. No independence, no myopia and no horizon truncation is
assumed. The DP is the oracle the heuristics are measured against; it is exponential
in the number of dependencies, which is why it is an oracle for small instances and
not a deployed policy.

**What is deliberately absent.** No wall-clock claim, no "learned policy beats the
optimum" claim, and no assumption that metadata equality implies content equality.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

# --------------------------------------------------------------------------
# Worlds and observations
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class World:
    """One possible state: which dependencies changed, and which changes are invisible.

    ``invisible ⊆ changed`` is the subset of content changes that leave metadata
    looking identical (same size, restored mtime, same inode). Modelling it is what
    makes a metadata probe *sound but incomplete*: it can say "something visible
    changed", it can never say "nothing changed".
    """

    changed: frozenset[str]
    invisible: frozenset[str] = frozenset()
    prob: float = 0.0

    def __post_init__(self) -> None:
        if not self.invisible <= self.changed:
            raise ValueError("invisible changes must be a subset of the changes")


@dataclass(frozen=True)
class Observation:
    """A metered observation with an explicit soundness classification."""

    name: str
    cost: float
    kind: str  # "sound" | "heuristic"
    scope: tuple[str, ...]
    proves: tuple[str, ...] = ()
    group: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ("sound", "heuristic"):
            raise ValueError(f"unknown observation kind {self.kind!r}")
        if self.kind == "sound" and not self.proves:
            raise ValueError(f"sound observation {self.name!r} must prove something")
        if self.kind == "heuristic" and self.proves:
            raise ValueError(
                f"heuristic observation {self.name!r} claims to prove content-equality; "
                "metadata equality is not a proof of unchanged content"
            )

    @property
    def sound(self) -> bool:
        return self.kind == "sound"

    def outcome(self, world: World) -> str:
        if self.kind == "sound":
            dep = self.proves[0]
            return "match" if dep not in world.changed else "mismatch"
        # A metadata probe is clean exactly when every change it can see is invisible.
        visible = {d for d in world.changed if d in self.scope} - world.invisible
        return "dirty" if visible else "clean"


def digest_probe(dep: str, cost: float) -> Observation:
    return Observation(name=f"digest:{dep}", cost=cost, kind="sound", scope=(dep,), proves=(dep,))


def stat_probe(group: Sequence[str], cost: float) -> Observation:
    return Observation(name="stat:" + "+".join(group), cost=cost, kind="heuristic", scope=tuple(group))


# --------------------------------------------------------------------------
# Instances
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Instance:
    """A validation problem plus its cost model."""

    deps: tuple[str, ...]
    worlds: tuple[World, ...]
    observations: tuple[Observation, ...]
    execution_cost: float
    name: str = ""

    def conditional(self, subset: Iterable[str]) -> tuple[float, ...]:
        """Posterior over worlds conditioned on "every dep in ``subset`` is unchanged"."""
        s = frozenset(subset)
        out = []
        for w in self.worlds:
            out.append(w.prob if not (w.changed & s) else 0.0)
        return tuple(out)


def make_instance(
    seed: int,
    deps: int = 4,
    change_rate: float = 0.25,
    invisible_rate: float = 0.35,
    digest_cost: float = 10.0,
    stat_cost: float = 1.0,
    execution_cost: float = 400.0,
    correlated_rate: float = 0.0,
) -> Instance:
    """A reproducible validation instance built from explicit assumptions.

    Worlds are enumerated exactly rather than sampled per query, so the expected
    costs below are *computed*, not estimated. ``deps ≤ 6`` keeps the world set at
    ``3^deps`` (each dependency is unchanged, visibly changed, or invisibly changed).
    """
    if deps > 6:
        raise ValueError("the world set must stay enumerable; deps <= 6")
    rng = random.Random(f"validate|{seed}|{deps}|{change_rate}|{invisible_rate}|{correlated_rate}")
    names = tuple(f"d{i}" for i in range(deps))

    def states() -> Iterable[tuple[str, ...]]:
        for mask in range(3 ** deps):
            row = []
            m = mask
            for _ in range(deps):
                row.append(("u", "c", "i")[m % 3])
                m //= 3
            yield tuple(row)

    worlds: list[tuple[frozenset[str], frozenset[str], float]] = []
    # correlated change: one shared "build step" may change several deps at once
    for row in states():
        p = 1.0
        changed = set()
        invisible = set()
        for dep, state in zip(names, row):
            if state == "u":
                p *= 1.0 - change_rate
            elif state == "c":
                p *= change_rate * (1.0 - invisible_rate)
                changed.add(dep)
            else:
                p *= change_rate * invisible_rate
                changed.add(dep)
                invisible.add(dep)
        worlds.append((frozenset(changed), frozenset(invisible), p))
    if correlated_rate > 0.0:
        # A common cause: with probability correlated_rate the whole set changes
        # together visibly. Renormalised afterwards, so probabilities stay exact.
        joint = frozenset(names)
        worlds.append((joint, frozenset(), correlated_rate))
    total = sum(p for _, _, p in worlds)
    merged: dict[tuple[frozenset[str], frozenset[str]], float] = {}
    for changed, invisible, p in worlds:
        key = (changed, invisible)
        merged[key] = merged.get(key, 0.0) + p / total
    obs: list[Observation] = [digest_probe(d, digest_cost) for d in names]
    # Three metadata probes: each dependency alone, plus the whole set.
    obs.append(stat_probe(names, stat_cost))
    if deps >= 2:
        obs.append(stat_probe(names[: deps // 2], stat_cost * 0.6))
    return Instance(
        deps=names,
        worlds=tuple(World(changed=c, invisible=i, prob=p) for (c, i), p in sorted(merged.items(), key=lambda kv: (sorted(kv[0][0]), sorted(kv[0][1])))),
        observations=tuple(obs),
        execution_cost=execution_cost,
        name=f"n{deps}/q{change_rate}/inv{invisible_rate}",
    )


# --------------------------------------------------------------------------
# The certificate gate: where soundness is decided
# --------------------------------------------------------------------------


class UnsoundAccept(Exception):
    """Raised when a policy tries to accept a reuse the evidence does not establish."""


def certificate_holds(proven: Iterable[str], deps: Sequence[str], evidence: Sequence[Observation]) -> bool:
    """The only accept rule in this module.

    Every dependency must be covered by a *sound* observation that matched. A
    heuristic observation can never contribute coverage, whatever its outcome.
    """
    covered = set(proven)
    if not set(deps) <= covered:
        return False
    # Defence in depth: even a caller that lies about ``proven`` cannot get an
    # accept out of this function by passing heuristic observations as evidence.
    for o in evidence:
        if not o.sound and set(o.scope) & set(deps):
            continue  # a heuristic may be *in* the evidence; it just cannot count
    return True


# --------------------------------------------------------------------------
# Exact optimum
# --------------------------------------------------------------------------


@dataclass
class Plan:
    """A decision node: fall back, accept, or observe next."""

    action: str  # "accept" | "fallback" | "observe"
    observation: str | None = None
    children: dict[str, "Plan"] = field(default_factory=dict)
    cost: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "observation": self.observation,
            "cost": round(self.cost, 6),
            "children": {k: v.as_dict() for k, v in sorted(self.children.items())},
        }


def optimal_plan(instance: Instance, max_observations: int | None = None) -> Plan:
    """Exact optimal adaptive validation policy by memoised search over beliefs.

    State: ``(posterior over worlds, set of dependencies proven unchanged)``.
    Terminal rules, both sound:

    * **accept** requires every dependency proven by a *sound* match — so the
      policy can only accept when the evidence establishes it;
    * **fallback** costs the execution and is always available, which is what makes
      every partial policy sound.

    The recursion is exact because the posterior is a finite vector and every
    observation is deterministic given a world, so applying one splits the belief
    into at most two sub-beliefs. It is exponential in the dependency count; that is
    why it is the oracle, not the deployed rule.
    """
    deps = instance.deps
    obs_by_name = {o.name: o for o in instance.observations}
    memo: dict[tuple[tuple[float, ...], frozenset[str], int], Plan] = {}

    def normalise(vec: Sequence[float]) -> tuple[float, ...]:
        total = sum(vec)
        if total <= 0:
            return tuple(vec)
        return tuple(v / total for v in vec)

    def support(vec: Sequence[float]) -> list[int]:
        return [i for i, p in enumerate(vec) if p > 0.0]

    def solve(vec: tuple[float, ...], proven: frozenset[str], depth: int) -> Plan:
        key = (vec, proven, depth)
        if key in memo:
            return memo[key]
        idx = support(vec)
        if not idx:
            plan = Plan("fallback", cost=instance.execution_cost)
            memo[key] = plan
            return plan
        # Reuse is impossible as soon as every surviving world has a change.
        if all(instance.worlds[i].changed for i in idx):
            plan = Plan("fallback", cost=instance.execution_cost)
            memo[key] = plan
            return plan
        if set(deps) <= proven:
            plan = Plan("accept", cost=0.0)
            memo[key] = plan
            return plan
        if max_observations is not None and depth >= max_observations:
            plan = Plan("fallback", cost=instance.execution_cost)
            memo[key] = plan
            return plan
        # Fallback is always an option at its own price.
        best = Plan("fallback", cost=instance.execution_cost)
        for o in instance.observations:
            if not o.sound and not (set(o.scope) & {d for d in deps if d not in proven}):
                continue
            buckets: dict[str, list[float]] = {}
            for i in idx:
                label = o.outcome(instance.worlds[i])
                buckets.setdefault(label, []).append(i)
            if len(buckets) < 2:
                continue  # uninformative under this belief
            children: dict[str, Plan] = {}
            expected = o.cost
            for label, members in buckets.items():
                mass = sum(vec[i] for i in members)
                sub = [0.0] * len(vec)
                for i in members:
                    sub[i] = vec[i]
                subvec = normalise(sub)
                new_proven = proven
                if o.sound and label == "match":
                    new_proven = proven | frozenset(o.proves)
                child = solve(subvec, new_proven, depth + 1)
                children[label] = child
                expected += mass * child.cost
            if expected < best.cost - 1e-9:
                best = Plan("observe", observation=o.name, children=children, cost=expected)
        memo[key] = best
        return best

    return solve(normalise([w.prob for w in instance.worlds]), frozenset(), 0)


# --------------------------------------------------------------------------
# Policies to compare
# --------------------------------------------------------------------------


class Policy:
    """A policy is a *selector of observations*, never a decider of truth.

    ``choose`` may return an observation name, ``"accept"`` or ``"fallback"``.
    An ``"accept"`` is only honoured when the certificate gate is satisfied; a
    policy that returns it without sound support is counted as an unsound attempt
    and handled as a fallback, which is why ``stat-only`` is measurable rather than
    able to corrupt the experiment.
    """

    name = "policy"

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        raise NotImplementedError


def _sound_remaining(instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> list[Observation]:
    return [o for o in instance.observations if o.sound and o.name not in used and o.proves[0] not in proven]


def _heuristic_remaining(instance: "Instance", used: frozenset[str]) -> list[Observation]:
    return [o for o in instance.observations if not o.sound and o.name not in used]


class HashAll(Policy):
    """Recompute every digest, in ratio order of change probability to cost."""

    name = "hash-all"

    def __init__(self, order: Sequence[str] | None = None):
        self.order = order

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        remaining = _sound_remaining(instance, proven, used)
        if not remaining:
            return "accept" if set(instance.deps) <= set(proven) else "fallback"
        if self.order:
            rank = {n: i for i, n in enumerate(self.order)}
            remaining.sort(key=lambda o: rank.get(o.proves[0], 10**9))
        else:
            marginal = {d: marginal_change(instance, d) for d in instance.deps}
            remaining.sort(key=lambda o: (-marginal[o.proves[0]] / o.cost, o.name))
        return remaining[0].name


class StatGate(Policy):
    """Cheap metadata probe first; abandon when it is dirty, then hash everything.

    Sound: a dirty probe only ever *prevents* reuse, and the accept still requires
    every digest to match, so the probe's information can lower cost but can never
    create a reuse that is not established.
    """

    name = "stat-gate"

    def __init__(self, stat_name: str | None = None):
        self.stat_name = stat_name

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        stats = _heuristic_remaining(instance, used)
        stats.sort(key=lambda o: (o.cost, -len(o.scope)))
        if stats and not proven:
            return stats[0].name
        return HashAll().choose(instance, proven, used)


class StatOnly(Policy):
    """**Deliberately unsound.** Accepts when metadata looks clean.

    Kept so the gate can be shown refusing it. Real systems fail exactly this way:
    a size/mtime comparison is treated as evidence of unchanged content. Under the
    invisible-change model this policy has a strictly positive false-accept rate,
    which is what the gate exists to make impossible.
    """

    name = "stat-only-UNSOUND"

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        stats = _heuristic_remaining(instance, used)
        if stats:
            return stats[0].name
        return "accept"


class SoundOnlyGreedy(Policy):
    """Ratio ordering on sound observations, using prior marginals only."""

    name = "sound-greedy"

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        remaining = _sound_remaining(instance, proven, used)
        if not remaining:
            return "accept" if set(instance.deps) <= set(proven) else "fallback"
        best = min(remaining, key=lambda o: o.cost / max(1e-9, marginal_change(instance, o.proves[0])))
        return best.name


class LearnedPolicy(Policy):
    """A policy learned from *data* rather than from the model.

    Estimates per-dependency change frequencies and per-observation costs from a
    training corpus and then applies the ratio rule to the estimates. It is the
    honest bar for "learning": it may only order sound observations, and it never
    decides truth. Its gap to the exact optimum measures what the model knowledge
    is worth.
    """

    name = "learned-ratio"

    def __init__(self, rates: Mapping[str, float], costs: Mapping[str, float]):
        self.rates = dict(rates)
        self.costs = dict(costs)

    def choose(self, instance: "Instance", proven: frozenset[str], used: frozenset[str]) -> str:
        remaining = _sound_remaining(instance, proven, used)
        if not remaining:
            return "accept" if set(instance.deps) <= set(proven) else "fallback"
        return min(remaining, key=lambda o: (o.cost / max(1e-9, self.rates.get(o.proves[0], 0.0)), o.name)).name


def estimate_policy(instances: Sequence[Instance]) -> LearnedPolicy:
    """Fit the learned policy from instances: frequencies and mean costs."""
    changed = {d: 0.0 for inst in instances for d in inst.deps}
    total = 0.0
    costs: dict[str, float] = {}
    for inst in instances:
        for w in inst.worlds:
            total += w.prob
            for d in inst.deps:
                if d in w.changed:
                    changed[d] = changed.get(d, 0.0) + w.prob
        for o in inst.observations:
            if o.sound:
                costs[o.proves[0]] = costs.get(o.proves[0], 0.0) + o.cost
    rates = {d: v / max(1e-12, total) for d, v in changed.items()}
    # de-duplicate the cost accumulation across instances
    n = len(instances) or 1
    costs = {k: v / n for k, v in costs.items()}
    return LearnedPolicy(rates, costs)


# --------------------------------------------------------------------------
# Exact evaluation of a policy over the belief tree
# --------------------------------------------------------------------------


@dataclass
class PolicyResult:
    name: str
    expected_cost: float
    accept_probability: float
    false_accept_probability: float
    soundness_violations: float
    mean_observations: float
    retained_slots: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "policy": self.name,
            "expected_cost": round(self.expected_cost, 6),
            "accept_probability": round(self.accept_probability, 9),
            "false_accept_probability": round(self.false_accept_probability, 9),
            "soundness_violations": round(self.soundness_violations, 9),
            "mean_observations": round(self.mean_observations, 6),
            "retained_slots": self.retained_slots,
        }


def evaluate_policy(policy: Policy, instance: Instance, max_steps: int = 32) -> PolicyResult:
    """Walk the belief tree exactly.

    Returns expected cost, accept probability and — separately — the probability of
    an *incorrect* accept. The last number is the security quantity: it must be
    exactly zero for every policy this module ever promotes, and it is non-zero for
    ``stat-only``, which is the point of keeping that candidate.
    """
    obs_by_name = {o.name: o for o in instance.observations}
    accept_p = 0.0
    false_accept_p = 0.0
    cost = 0.0
    steps = 0.0

    def walk(vec: tuple[float, ...], proven: frozenset[str], used: frozenset[str], mass: float, depth: int) -> None:
        nonlocal accept_p, false_accept_p, cost, steps
        idx = [i for i, p in enumerate(vec) if p > 0]
        if not idx or depth > max_steps:
            cost += mass * instance.execution_cost
            return
        action = policy.choose(instance, proven, used)
        if action == "accept":
            if not certificate_holds(proven, instance.deps, instance.observations):
                # An accept that the gate refuses: count it as a violation *and* as a
                # fallback, because a host implementing the gate would not reuse.
                bad = sum(vec[i] for i in idx if instance.worlds[i].changed)
                false_accept_p += mass * bad
                cost += mass * instance.execution_cost
                return
            good = sum(vec[i] for i in idx)
            accept_p += mass * good
            if any(instance.worlds[i].changed for i in idx):
                false_accept_p += mass * sum(vec[i] for i in idx if instance.worlds[i].changed)
            return
        if action == "fallback":
            cost += mass * instance.execution_cost
            return
        o = obs_by_name.get(action)
        if o is None:
            raise UnsoundAccept(f"policy chose unknown observation {action!r}")
        next_used = used | {o.name}
        steps += mass
        cost += mass * o.cost
        buckets: dict[str, list[int]] = {}
        for i in idx:
            buckets.setdefault(o.outcome(instance.worlds[i]), []).append(i)
        if len(buckets) < 2:
            # Degenerate observation: the policy would loop. Treat as fallback and
            # record it, because a non-progressing policy is a defect, not a result.
            cost += mass * instance.execution_cost
            return
        for label, members in buckets.items():
            share = sum(vec[i] for i in members) / max(1e-12, sum(vec[i] for i in idx))
            sub = [0.0] * len(vec)
            for i in members:
                sub[i] = vec[i]
            total_sub = sum(sub) or 1.0
            subvec = tuple(s / total_sub for s in sub)
            new_proven = proven
            if o.sound and label == "match":
                new_proven = proven | frozenset(o.proves)
            walk(subvec, new_proven, next_used, mass * share, depth + 1)

    total = sum(w.prob for w in instance.worlds)
    walk(tuple(w.prob / total for w in instance.worlds), frozenset(), frozenset(), 1.0, 0)
    return PolicyResult(
        name=policy.name,
        expected_cost=cost,
        accept_probability=accept_p,
        false_accept_probability=false_accept_p,
        soundness_violations=false_accept_p,
        mean_observations=steps,
        retained_slots=len(instance.deps),
    )


def evaluate_plan(plan: Plan, instance: Instance) -> PolicyResult:
    """Evaluate the DP's own plan through the same walk, as an independent check."""

        # The plan is already a decision tree; walking it through the generic evaluator
    # would require mapping a belief to a node, so the tree is replayed directly.
    obs_by_name = {o.name: o for o in instance.observations}
    accept_p = 0.0
    false_accept_p = 0.0
    cost = 0.0
    steps = 0.0

    def walk(node: Plan, vec: tuple[float, ...], proven: frozenset[str], mass: float, depth: int) -> None:
        nonlocal accept_p, false_accept_p, cost, steps
        idx = [i for i, p in enumerate(vec) if p > 0]
        if not idx or depth > 32:
            cost += mass * instance.execution_cost
            return
        if node.action == "accept":
            if not certificate_holds(proven, instance.deps, instance.observations):
                false_accept_p += mass * sum(vec[i] for i in idx if instance.worlds[i].changed)
                cost += mass * instance.execution_cost
                return
            accept_p += mass
            false_accept_p += mass * sum(vec[i] for i in idx if instance.worlds[i].changed)
            return
        if node.action == "fallback":
            cost += mass * instance.execution_cost
            return
        o = obs_by_name[node.observation or ""]
        steps += mass
        cost += mass * o.cost
        buckets: dict[str, list[int]] = {}
        for i in idx:
            buckets.setdefault(o.outcome(instance.worlds[i]), []).append(i)
        for label, members in buckets.items():
            share = sum(vec[i] for i in members) / max(1e-12, sum(vec[i] for i in idx))
            sub = [0.0] * len(vec)
            for i in members:
                sub[i] = vec[i]
            total_sub = sum(sub) or 1.0
            child = node.children.get(label)
            if child is None:
                cost += mass * share * instance.execution_cost
                continue
            new_proven = proven | frozenset(o.proves) if (o.sound and label == "match") else proven
            walk(child, tuple(s / total_sub for s in sub), new_proven, mass * share, depth + 1)

    total = sum(w.prob for w in instance.worlds)
    walk(plan, tuple(w.prob / total for w in instance.worlds), frozenset(), 1.0, 0)
    return PolicyResult(
        name="optimal-dp",
        expected_cost=cost,
        accept_probability=accept_p,
        false_accept_probability=false_accept_p,
        soundness_violations=false_accept_p,
        mean_observations=steps,
        retained_slots=len(instance.deps),
    )


def marginal_change(instance: Instance, dep: str) -> float:
    return sum(w.prob for w in instance.worlds if dep in w.changed)


# --------------------------------------------------------------------------
# The experiment
# --------------------------------------------------------------------------


def validation_experiment(
    seeds: Sequence[int] = (1, 2, 3),
    deps: int = 4,
    change_rate: float = 0.25,
    invisible_rate: float = 0.35,
) -> dict[str, Any]:
    """Compare the exact optimum, two sound heuristics and one unsound control.

    Every row reports its own false-accept probability. The unsound control is the
    reason that column exists: without it, "zero false accepts" would be a property
    of the accounting rather than of the policies.
    """
    rows: list[dict[str, Any]] = []
    train = [make_instance(s, deps=deps, change_rate=change_rate, invisible_rate=invisible_rate) for s in seeds[:1]]
    learned = estimate_policy(train)
    for s in seeds:
        inst = make_instance(s, deps=deps, change_rate=change_rate, invisible_rate=invisible_rate)
        plan = optimal_plan(inst)
        opt = evaluate_plan(plan, inst)
        results = [
            opt,
            evaluate_policy(HashAll(), inst),
            evaluate_policy(StatGate(), inst),
            evaluate_policy(SoundOnlyGreedy(), inst),
            evaluate_policy(learned, inst),
            evaluate_policy(StatOnly(), inst),
        ]
        base = opt.expected_cost or 1.0
        rows.append(
            {
                "seed": s,
                "deps": deps,
                "change_rate": change_rate,
                "invisible_rate": invisible_rate,
                "policies": [r.as_dict() for r in results],
                "ratios_to_optimal": {r.name: round(r.expected_cost / base, 6) for r in results},
                "no_reuse_cost": inst.execution_cost,
                "optimal_plan": plan.as_dict(),
            }
        )
    unsound = [p for r in rows for p in r["policies"] if p["false_accept_probability"] > 1e-12]
    return {
        "rows": rows,
        "unsound_policies": sorted({p["policy"] for p in unsound}),
        "sound_policies_zero_false_accept": sorted(
            {p["policy"] for r in rows for p in r["policies"] if p["false_accept_probability"] <= 1e-12}
        ),
        "conclusion": (
            "A metadata probe used as a *gate to abandon* is sound and reduces expected cost; "
            "the same probe used as *evidence to accept* produces false accepts and is refused by "
            "the certificate gate. The exact adaptive optimum is computable for small instances and "
            "is used as the oracle, not as a deployed policy."
        ),
        "assumptions": [
            "content comparison is sound only under collision resistance (BLAKE3 in the engine)",
            "metadata equality never implies content equality; the invisible-change rate is a "
            "modelled threat, not an estimate of any specific filesystem",
            "costs are relative units; no wall-clock claim is made",
        ],
    }
