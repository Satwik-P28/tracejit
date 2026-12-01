"""Counterexample-guided repair.

A failed candidate is evidence, not garbage. For every failure this module
records the input, the expected and actual results, the violated property,
minimises the counterexample, classifies it, links it to historical failures from
Phase 14, and proposes constrained repairs which are then retested against the
original counterexample *and* the whole regression corpus.

It never repairs a candidate by changing the expected answer, weakening a check
or suppressing an error: the oracle and the mandatory stages are immutable
(they are pinned in ``constitution/protected_manifest.json``).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .core import canonicalize, check, content_hash
from . import domains as D
from . import synthesis as S
from . import verify as V


@dataclass
class RepairProposal:
    name: str
    operator: str
    policy: Any
    passed_counterexample: bool
    passed_regression: bool
    score: S.Score | None
    note: str = ""

    @property
    def accepted(self) -> bool:
        return self.passed_counterexample and self.passed_regression

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "operator": self.operator,
            "passed_counterexample": self.passed_counterexample,
            "passed_regression": self.passed_regression,
            "accepted": self.accepted,
            "score": self.score.as_dict() if self.score else None,
            "note": self.note,
            "hash": content_hash({"ir": "tj-ir/1", "canonical": canonicalize(self.policy)}),
        }


def _replace_action(policy: Any, old: str, new: Any) -> Any:
    if not isinstance(policy, tuple):
        return policy
    if policy[0] == "action":
        return new if policy[1] == old else policy
    return tuple([policy[0]] + [_replace_action(c, old, new) if isinstance(c, tuple) else c for c in policy[1:]])


def _guard_repairs(policy: Any) -> list[Any]:
    """Wrap every unguarded ``REPAIR_BOUNDARY`` in a check on the unkept side."""
    out: list[Any] = []

    def walk(node: Any) -> None:
        if not isinstance(node, tuple):
            return
        if node[0] == "action" and node[1] == "REPAIR_BOUNDARY":
            out.append(node)
            return
        for c in node[1:]:
            if isinstance(c, tuple):
                walk(c)

    walk(policy)
    if not out:
        return []
    return [
        _guarded_variant(policy),
    ]


def _guarded_variant(policy: Any) -> Any:
    """Replace each bare repair with ``if unkept_bad then rebuild else repair``."""
    if not isinstance(policy, tuple):
        return policy
    if policy[0] == "action" and policy[1] == "REPAIR_BOUNDARY":
        return (
            "if",
            "int",
            ("action", "EXAM_CHANGED_UNKEPT"),
            ("action", "REBUILD_FULL"),
            ("action", "REPAIR_BOUNDARY"),
        )
    return tuple([policy[0]] + [_guarded_variant(c) if isinstance(c, tuple) else c for c in policy[1:]])


#: Repair operators, from most local to most conservative.
OPERATORS = (
    ("fallback-for-repair", lambda p: _replace_action(p, "REPAIR_BOUNDARY", ("action", "REBUILD_FULL"))),
    ("guard-repair", _guarded_variant),
    ("fallback-for-accept", lambda p: _replace_action(p, "ACCEPT", ("action", "REBUILD_FULL"))),
)


def proposepolicy_repairs(policy: Any) -> list[tuple[str, Any]]:
    out: list[tuple[str, Any]] = []
    for name, fn in OPERATORS:
        try:
            cand = canonicalize(fn(canonicalize(policy)))
            check(cand, "int")
        except Exception:  # noqa: BLE001
            continue
        if cand != canonicalize(policy):
            out.append((name, cand))
    return out


def repair(
    policy: Any,
    counterexamples: Sequence[V.Counterexample],
    regression: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
    admissible: Sequence[tuple[D.TopKCase, Mapping[int, int]]],
) -> dict[str, Any]:
    """Propose, retest and rank repairs. Returns a full evidence record."""
    proposals: list[RepairProposal] = []
    for name, cand in proposepolicy_repairs(policy):
        fw = all(
            D.run_topk_policy(cand, ce.case, ce.changes).ok for ce in counterexamples
        ) if counterexamples else False
        rg = D.grade_policy(cand, regression)
        sc = S.score_policy(cand, admissible) if rg["ok"] else None
        proposals.append(
            RepairProposal(
                name=name,
                operator=name,
                policy=cand,
                passed_counterexample=fw,
                passed_regression=rg["ok"],
                score=sc,
                note="retested on every minimised counterexample and the full regression corpus",
            )
        )
    proposals.sort(key=lambda p: (not p.accepted, p.score.examinations if p.score else 1e9))
    accepted = [p for p in proposals if p.accepted]
    return {
        "candidate": content_hash({"ir": "tj-ir/1", "canonical": canonicalize(policy)}),
        "counterexamples": [ce.as_dict() for ce in counterexamples],
        "proposals": [p.as_dict() for p in proposals],
        "accepted": [p.as_dict() for p in accepted],
        "chosen": accepted[0].as_dict() if accepted else None,
        "mechanisms": sorted({ce.mechanism for ce in counterexamples}),
        "historical_link": _historical_link([ce.mechanism for ce in counterexamples]),
    }


def _historical_link(mechanisms: Sequence[str]) -> list[dict[str, str]]:
    """Map a discovered mechanism to the recovered historical record.

    Kept explicit so the report cannot claim novelty for a defect that Phase 14
    already documented.
    """
    links = {
        "wrong-result": [
            {
                "phase": "14",
                "finding": "F4/C3: the first top-k change-local rule refused a valid reuse; the boundary rule does not identify the k+1-th element",
                "relationship": "same mechanism, reached here by synthesis rather than by hand",
            }
        ],
        "unsound-action": [
            {
                "phase": "14",
                "finding": "F4: repair rules that look sound are wrong at the boundary",
                "relationship": "same family",
            }
        ],
        "missing-dependency": [
            {
                "phase": "12/13",
                "finding": "hidden dependency channels: reuse without a complete dependency set",
                "relationship": "same mechanism as the engine's own historical defect",
            }
        ],
    }
    out: list[dict[str, str]] = []
    for m in mechanisms:
        out.extend(links.get(m, []))
    return out
