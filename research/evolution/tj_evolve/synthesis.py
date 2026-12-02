"""Enumerative synthesis, evolutionary search, and quality-diversity archiving.

The candidate space is the IR from ``core.py`` restricted to domain-A decision
programs. Enumeration is type-directed and complexity-bounded; every candidate
is canonicalised and behaviourally deduplicated, so an equivalent program is
never evaluated twice. Nothing here decides correctness — that is ``verify.py``.
"""

from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Mapping, Sequence

from .core import (
    Fault,
    behavior_signature,
    canonicalize,
    check,
    content_hash,
    interpret,
    iter_actions,
)
from . import domains as D

# --------------------------------------------------------------------------
# Candidate space
# --------------------------------------------------------------------------

#: Predicates a policy may branch on.
PREDICATES: tuple[Any, ...] = (
    ("action", "EXAM_CHANGED_KEPT"),
    ("action", "EXAM_CHANGED_UNKEPT"),
    ("action", "CHECK_FRONTIER"),
    ("not", ("action", "EXAM_CHANGED_KEPT")),
    ("not", ("action", "EXAM_CHANGED_UNKEPT")),
)

#: Terminal actions. REPAIR_BOUNDARY is included on purpose: it is the plausible
#: unsound shortcut the search must discover, fail, and repair.
LEAVES: tuple[Any, ...] = (
    ("action", "ACCEPT"),
    ("action", "REBUILD_FULL"),
    ("action", "REPAIR_BOUNDARY"),
    ("action", "FALLBACK"),
)


def builtin_candidates() -> dict[str, Any]:
    return {
        "recompute": D.policy_recompute(),
        "guarded": D.policy_guarded(),
        "repair": D.policy_repair(),
    }


def enumerate_policies(max_depth: int = 2, max_programs: int = 4096) -> list[Any]:
    """Type-directed enumeration of decision programs up to ``max_depth``.

    Depth 0 is a bare leaf. Depth 1 is ``if p then leaf else leaf``. Depth 2
    nests one branch. Programs are canonicalised and deduplicated by structural
    hash, then by behaviour on a probe suite, so the enumerated set contains no
    two programs that agree everywhere we can cheaply test.
    """
    seen: set[str] = set()
    probes = _probes()
    seen_behavior: set[str] = set()
    out: list[Any] = []

    def add(prog: Any) -> None:
        try:
            check(prog, "int")
        except Exception:  # noqa: BLE001 - ill-typed programs are simply not candidates
            return
        canon = canonicalize(prog)
        h = content_hash({"ir": "tj-ir/1", "canonical": canon})
        if h in seen:
            return
        seen.add(h)
        sig = behavior_signature(canon, probes)
        if sig in seen_behavior:
            return
        seen_behavior.add(sig)
        out.append(canon)

    for leaf in LEAVES:
        add(leaf)
    if max_depth >= 1:
        for p, a, b in itertools.product(PREDICATES, LEAVES, LEAVES):
            add(("if", "int", p, a, b))
    if max_depth >= 2:
        inner = [("if", "int", p, a, b) for p, a, b in itertools.product(PREDICATES, LEAVES, LEAVES)]
        for p, a, b in itertools.product(PREDICATES, LEAVES, LEAVES):
            for branch in inner:
                add(("if", "int", p, branch, b))
                add(("if", "int", p, a, branch))
                if len(out) >= max_programs:
                    return out
    return out[:max_programs]


def _probes() -> list[dict[str, Any]]:
    """A fixed probe suite for behavioural deduplication."""
    probes: list[dict[str, Any]] = []
    for kept, unkept in itertools.product((False, True), repeat=2):
        for frontier in (False, True):
            for changes in (0, 1, 3):
                probes.append(
                    {
                        "changes": changes,
                        "k": 2,
                        "n": 8,
                        "__act__": _probe_act(kept, unkept, frontier),
                    }
                )
    return probes


#: Distinct codes per command, so two different terminal actions can never look
#: behaviourally identical to the deduplicator. Returning 0 for every command
#: collapsed the whole enumerated space into a single program the first time
#: this was written; that is recorded as a defect in ``FAILURES`` of the
#: campaign ledger rather than quietly patched.
_ACTION_CODES = {
    "ACCEPT": 1,
    "REBUILD_FULL": 2,
    "REPAIR_BOUNDARY": 3,
    "FALLBACK": 4,
    "EXPAND_FRONTIER": 5,
    "RECOMPUTE": 6,
}


def _probe_act(kept: bool, unkept: bool, frontier: bool):
    def act(name: str) -> Any:
        if name == "EXAM_CHANGED_KEPT":
            return int(kept)
        if name == "EXAM_CHANGED_UNKEPT":
            return int(unkept)
        if name == "CHECK_FRONTIER":
            return int(frontier)
        return _ACTION_CODES.get(name, 0)

    return act


# --------------------------------------------------------------------------
# Scoring
# --------------------------------------------------------------------------


@dataclass
class Score:
    ok: bool
    examinations: float
    comparisons: float
    scans: float
    repairs: float
    cases: int

    def key(self) -> tuple:
        # Lexicographic eligibility gate: correctness first, then cost.
        return (0 if self.ok else 1, self.examinations, self.comparisons)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "examinations": self.examinations,
            "comparisons": self.comparisons,
            "scans": self.scans,
            "repairs": self.repairs,
            "cases": self.cases,
        }


def score_policy(policy: Any, cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]]) -> Score:
    # Score exactly the representation stored and later verified.
    g = D.grade_policy(canonicalize(policy), cases)
    return Score(
        ok=g["ok"],
        examinations=g["mean_examinations"],
        comparisons=g["mean_comparisons"],
        scans=g["mean_scans"],
        repairs=g["mean_repairs"],
        cases=g["cases"],
    )


# --------------------------------------------------------------------------
# Mutation
# --------------------------------------------------------------------------

MUTATIONS = ("replace_leaf", "negate_predicate", "swap_branches", "wrap_guard", "crossover")


def _leaves_of(expr: Any, path: tuple = ()) -> list[tuple[tuple, Any]]:
    if not isinstance(expr, tuple):
        return []
    if expr[0] == "action":
        return [(path, expr)]
    out: list[tuple[tuple, Any]] = []
    for idx, c in enumerate(expr[1:], start=1):
        if isinstance(c, tuple):
            out.extend(_leaves_of(c, path + (idx,)))
    return out


def _replace(expr: Any, path: tuple, new: Any) -> Any:
    if not path:
        return new
    idx = path[0]
    items = list(expr)
    items[idx] = _replace(items[idx], path[1:], new)
    return tuple(items)


def mutate(policy: Any, op: str, rng: random.Random, donor: Any | None = None) -> Any:
    """Deterministically derive a child given (op, rng state)."""
    prog = canonicalize(policy)
    leaves = _leaves_of(prog)
    if not leaves:
        return prog
    if op == "replace_leaf":
        path, _ = rng.choice(leaves)
        return canonicalize(_replace(prog, path, rng.choice(LEAVES)))
    if op == "negate_predicate":
        for path, _ in _leaves_of(prog):
            pass
        preds = _predicates_of(prog)
        if not preds:
            return prog
        path, pred = rng.choice(preds)
        return canonicalize(_replace(prog, path, ("not", pred)))
    if op == "swap_branches":
        ifs = _ifs_of(prog)
        if not ifs:
            return prog
        path, node = rng.choice(ifs)
        return canonicalize(_replace(prog, path, ("if", "int", node[2], node[4], node[3])))
    if op == "wrap_guard":
        return canonicalize(("if", "int", rng.choice(PREDICATES), prog, rng.choice(LEAVES)))
    if op == "crossover":
        if donor is None:
            return prog
        dleaves = _leaves_of(canonicalize(donor))
        if not dleaves:
            return prog
        path, _ = rng.choice(leaves)
        _, anchor = rng.choice(dleaves)
        return canonicalize(_replace(prog, path, anchor))
    raise ValueError(op)


def _predicates_of(expr: Any, path: tuple = ()) -> list[tuple[tuple, Any]]:
    out: list[tuple[tuple, Any]] = []
    if not isinstance(expr, tuple):
        return out
    if expr[0] == "if":
        out.append((path + (2,), expr[2]))
        out.extend(_predicates_of(expr[3], path + (3,)))
        out.extend(_predicates_of(expr[4], path + (4,)))
    return out


def _ifs_of(expr: Any, path: tuple = ()) -> list[tuple[tuple, Any]]:
    out: list[tuple[tuple, Any]] = []
    if not isinstance(expr, tuple):
        return out
    if expr[0] == "if":
        out.append((path, expr))
        out.extend(_ifs_of(expr[3], path + (3,)))
        out.extend(_ifs_of(expr[4], path + (4,)))
    return out


# --------------------------------------------------------------------------
# Lineage
# --------------------------------------------------------------------------


@dataclass
class Individual:
    policy: Any
    hash: str
    parents: tuple[str, ...]
    mutation: str
    score: Score
    generation: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "hash": self.hash,
            "parents": list(self.parents),
            "mutation": self.mutation,
            "generation": self.generation,
            "score": self.score.as_dict(),
            "canonical": canonicalize(self.policy),
        }


def make_individual(
    policy: Any, parents: Sequence[str], mutation: str, score: Score, generation: int = 0
) -> Individual:
    canon = canonicalize(policy)
    return Individual(
        policy=canon,
        hash=content_hash({"ir": "tj-ir/1", "canonical": canon}),
        parents=tuple(parents),
        mutation=mutation,
        score=score,
        generation=generation,
    )


# --------------------------------------------------------------------------
# Evolution and quality-diversity
# --------------------------------------------------------------------------


@dataclass
class Archive:
    """MAP-Elites style archive over behavioural descriptors.

    Descriptors chosen because they separate *kinds* of algorithm rather than
    degrees of the same one: how often a full scan happens, and how often a
    local repair is attempted. Two candidates with different descriptors are
    kept even if one is faster, which is what prevents the population collapsing
    to a single benchmark winner.
    """

    cells: dict[tuple[int, int], Individual] = field(default_factory=dict)
    all_evaluated: int = 0
    duplicates: int = 0

    @staticmethod
    def descriptor(score: Score) -> tuple[int, int]:
        scans = min(3, int(round(score.scans * 2)))
        repairs = min(3, int(round(score.repairs * 2)))
        return (scans, repairs)

    def offer(self, ind: Individual) -> bool:
        self.all_evaluated += 1
        cell = self.descriptor(ind.score)
        cur = self.cells.get(cell)
        if cur is None or ind.score.key() < cur.score.key():
            if cur is not None and cur.hash == ind.hash:
                self.duplicates += 1
                return False
            self.cells[cell] = ind
            return True
        self.duplicates += 1
        return False

    def best(self) -> Individual | None:
        if not self.cells:
            return None
        return min(self.cells.values(), key=lambda i: i.score.key())

    def frontier(self) -> list[Individual]:
        """Non-dominated set over (examinations, comparisons), correct only."""
        cand = [i for i in self.cells.values() if i.score.ok]
        front: list[Individual] = []
        for i in cand:
            dominated = any(
                j.score.examinations <= i.score.examinations
                and j.score.comparisons <= i.score.comparisons
                and (j.score.examinations, j.score.comparisons) != (i.score.examinations, i.score.comparisons)
                for j in cand
            )
            if not dominated:
                front.append(i)
        return sorted(front, key=lambda i: i.score.key())

    def as_dict(self) -> dict[str, Any]:
        return {
            "cells": {f"{k[0]},{k[1]}": v.as_dict() for k, v in sorted(self.cells.items())},
            "evaluated": self.all_evaluated,
            "duplicates": self.duplicates,
        }


@dataclass
class SearchResult:
    archive: Archive
    lineage: dict[str, Individual]
    evaluations: int
    seed: int
    operators: dict[str, int]

    def best(self) -> Individual | None:
        return self.archive.best()


def evolve(
    cases: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    seed: int,
    budget: int = 120,
    population: int = 6,
    operators: Sequence[str] = MUTATIONS,
    selector: Callable[[Archive, int, random.Random], str] | None = None,
    warm_start: Sequence[Any] = (),
    seen_hashes: Iterable[str] = (),
) -> SearchResult:
    """Deterministic evolutionary search under a fixed evaluation budget.

    Reproduction is a pure function of (parent canonical hash, operator name,
    seed), so a lineage can be replayed exactly from the recorded hashes.
    """
    rng = random.Random(seed)
    archive = Archive()
    lineage: dict[str, Individual] = {}
    op_counts = {op: 0 for op in operators}
    evaluations = 0

    for name, prog in builtin_candidates().items():
        ind = make_individual(prog, [], f"seed:{name}", score_policy(prog, cases))
        lineage[ind.hash] = ind
        archive.offer(ind)

    seen = set(seen_hashes) | set(lineage)
    for prog in warm_start:
        check(prog, "int")
        ind = make_individual(prog, [], "checkpoint", score_policy(prog, cases))
        if ind.hash not in lineage:
            lineage[ind.hash] = ind
            archive.offer(ind)
    seen.update(lineage)
    while evaluations < budget:
        pick = selector(archive, evaluations, rng) if selector else rng.choice(operators)
        op = pick if pick in operators else rng.choice(operators)
        op_counts[op] = op_counts.get(op, 0) + 1
        parent = archive.best() or lineage[next(iter(lineage))]
        donors = [i.policy for i in lineage.values() if i.hash != parent.hash]
        child_rng = random.Random(f"{parent.hash}|{op}|{seed}|{evaluations}")
        child = mutate(parent.policy, op, child_rng, rng.choice(donors) if donors else None)
        evaluations += 1
        try:
            check(child, "int")
        except Exception:  # noqa: BLE001
            continue
        h = content_hash({"ir": "tj-ir/1", "canonical": canonicalize(child)})
        if h in seen:
            archive.duplicates += 1
            continue
        seen.add(h)
        sc = score_policy(child, cases)
        ind = make_individual(child, [parent.hash], op, sc, parent.generation + 1)
        lineage[ind.hash] = ind
        archive.offer(ind)
    return SearchResult(archive=archive, lineage=lineage, evaluations=evaluations, seed=seed, operators=op_counts)
