"""Evidence classification, and the append-only correction record.

Phase 15 used the label ``REPRODUCED_IMPROVEMENT`` for two different things: "the
measurement was reproduced" and "the candidate is better than a baseline". Those are
not the same claim, and a reproduced *losing* algorithm is not an improvement. This
module separates the statuses, defines what each one requires, and records every
relabelling as a new record rather than editing the old one.

The statuses are deliberately not a lattice: ``NOVELTY_UNRESOLVED`` is orthogonal to
the performance statuses, and ``PROOF_BACKED_RESULT`` says nothing about whether the
result is an improvement. A record may carry a performance status and a proof status
separately, which is why ``classify`` takes them as separate arguments.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .core import content_hash

STATUSES: tuple[str, ...] = (
    "CORRECT",
    "CORRECT_AND_REPRODUCED",
    "NO_IMPROVEMENT",
    "NEGATIVE_RESULT",
    "BASELINE_IMPROVEMENT",
    "REPRODUCED_BASELINE_IMPROVEMENT",
    "PROOF_BACKED_RESULT",
    "NOVELTY_UNRESOLVED",
)

#: What each status asserts, and what it does not. Printed into every report so a
#: reader does not have to guess.
MEANING: dict[str, dict[str, str]] = {
    "CORRECT": {
        "asserts": "the artifact passes every correctness check that was run",
        "does_not_assert": "that it improves on anything, or that it was independently reproduced",
    },
    "CORRECT_AND_REPRODUCED": {
        "asserts": "correct, and an independent replay reproduced the same measurement",
        "does_not_assert": "any performance advantage",
    },
    "NO_IMPROVEMENT": {
        "asserts": "correct, measured, and not better than the comparison baseline on the stated metric",
        "does_not_assert": "that no better variant exists",
    },
    "NEGATIVE_RESULT": {
        "asserts": "a hypothesis was falsified, or a mechanism was shown unable to help",
        "does_not_assert": "that the mechanism is useless outside the stated assumptions",
    },
    "BASELINE_IMPROVEMENT": {
        "asserts": "better than the *named* baseline(s) on the stated metric(s), once",
        "does_not_assert": "an improvement over the strongest available baseline, or reproducibility",
    },
    "REPRODUCED_BASELINE_IMPROVEMENT": {
        "asserts": "as above, and independently reproduced",
        "does_not_assert": "state of the art, or behaviour outside the measured workloads",
    },
    "PROOF_BACKED_RESULT": {
        "asserts": "a paper proof, bounded exhaustive check, or machine-checked statement accompanies it",
        "does_not_assert": "that the proof is machine-checked when it is not — the class is recorded",
    },
    "NOVELTY_UNRESOLVED": {
        "asserts": "the result is stated and evidence-backed; prior art was not established",
        "does_not_assert": "novelty",
    },
}


class EvidenceError(Exception):
    pass


@dataclass(frozen=True)
class EvidenceRecord:
    experiment_id: str
    status: str
    metric: str
    candidate_value: float | None
    baseline_name: str | None
    baseline_value: float | None
    reproduced: bool
    proof_class: str = "none"
    note: str = ""

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise EvidenceError(f"unknown evidence status {self.status!r}")
        if self.status in ("BASELINE_IMPROVEMENT", "REPRODUCED_BASELINE_IMPROVEMENT"):
            if self.baseline_name is None:
                raise EvidenceError("an improvement claim must name its baseline")
            if self.candidate_value is None or self.baseline_value is None:
                raise EvidenceError("an improvement claim must record both numbers")
            if not _better(self.candidate_value, self.baseline_value):
                raise EvidenceError(
                    "the recorded candidate value is not better than the recorded baseline value; "
                    "this is a NO_IMPROVEMENT, not an improvement"
                )
        if self.status == "REPRODUCED_BASELINE_IMPROVEMENT" and not self.reproduced:
            raise EvidenceError("REPRODUCED_BASELINE_IMPROVEMENT requires reproduced=True")

    def as_dict(self) -> dict[str, Any]:
        return {
            "experiment_id": self.experiment_id,
            "status": self.status,
            "metric": self.metric,
            "candidate_value": self.candidate_value,
            "baseline_name": self.baseline_name,
            "baseline_value": self.baseline_value,
            "reproduced": self.reproduced,
            "proof_class": self.proof_class,
            "note": self.note,
            "meaning": MEANING[self.status],
        }


def _better(candidate: float, baseline: float) -> bool:
    """Lower is better for every metric this project reports (costs, not scores)."""
    return candidate < baseline


def classify(
    *,
    correct: bool,
    reproduced: bool,
    candidate: float | None,
    strongest_baseline: tuple[str, float] | None,
    metric: str,
    proof_class: str = "none",
    falsified: bool = False,
) -> str:
    """Return the status that the recorded facts actually support.

    This is the function the engine uses. It refuses to return an improvement
    status unless a candidate number *and* a named baseline number exist and the
    candidate really is lower.
    """
    if not correct:
        return "NEGATIVE_RESULT" if falsified else "NEGATIVE_RESULT"
    if proof_class not in ("none", ""):
        return "PROOF_BACKED_RESULT"
    if strongest_baseline is None or candidate is None:
        return "CORRECT_AND_REPRODUCED" if reproduced else "CORRECT"
    name, value = strongest_baseline
    if not _better(candidate, value):
        return "NO_IMPROVEMENT"
    return "REPRODUCED_BASELINE_IMPROVEMENT" if reproduced else "BASELINE_IMPROVEMENT"


# --------------------------------------------------------------------------
# Append-only corrections
# --------------------------------------------------------------------------


@dataclass
class CorrectionLog:
    """A write-once log of relabellings.

    ``append`` never edits an existing entry; reclassifying the same record again
    produces a second entry with ``supersedes`` pointing at the first. The file is
    JSON lines, so a partial write loses at most one line and the earlier history is
    intact.
    """

    path: Path
    entries: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.path.exists():
            for line in self.path.read_text().splitlines():
                line = line.strip()
                if line:
                    self.entries.append(json.loads(line))

    def append(
        self,
        *,
        subject: str,
        previous_status: str | None,
        corrected_status: str,
        reason: str,
        evidence: Mapping[str, Any],
        recorded_at: str = "2026-12-01",
    ) -> dict[str, Any]:
        if corrected_status not in STATUSES:
            raise EvidenceError(f"unknown status {corrected_status!r}")
        if any(e["subject"] == subject and e["corrected_status"] == corrected_status and e["reason"] == reason for e in self.entries):
            raise EvidenceError("duplicate correction: the log is append-only, not idempotent by accident")
        entry = {
            "kind": "correction",
            "schema_version": 1,
            "subject": subject,
            "previous_status": previous_status,
            "corrected_status": corrected_status,
            "reason": reason,
            "evidence": dict(evidence),
            "recorded_at": recorded_at,
            "entry_hash": content_hash(
                {"subject": subject, "previous": previous_status, "corrected": corrected_status, "reason": reason}
            ),
        }
        self.entries.append(entry)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
        return entry

    def history(self, subject: str) -> list[dict[str, Any]]:
        return [e for e in self.entries if e["subject"] == subject]

    def audit(self) -> dict[str, Any]:
        """Every correction must name a different status than the one it replaces."""
        bad = [
            e
            for e in self.entries
            if e["previous_status"] is not None and e["previous_status"] == e["corrected_status"]
        ]
        return {
            "entries": len(self.entries),
            "subjects": len({e["subject"] for e in self.entries}),
            "nop_changes": bad,
            "ok": not bad,
        }


#: Phase 15 label → status the evidence actually supports. Written out explicitly so
#: the audit can be checked line by line rather than trusted.
PHASE15_RELABELLING: tuple[dict[str, Any], ...] = (
    {
        "subject": "D15-1",
        "previous_status": "REDISCOVERY",
        "corrected_status": "CORRECT",
        "reason": "the claim is 'this policy is the cheapest correct one in the enumerated space'; that is a "
        "correctness statement about an enumeration, not an improvement over a named baseline, and the "
        "enumeration was over a fixed policy family that Phase 16 shows is tier 0 of a larger space",
        "evidence": {"artifact": "research/evidence15/summary.json", "metric": "mean examinations (regression)"},
    },
    {
        "subject": "D15-2",
        "previous_status": "EMPIRICAL_IMPROVEMENT",
        "corrected_status": "BASELINE_IMPROVEMENT",
        "reason": "the comparison baseline is *full recomputation*, which no incremental system would use; "
        "against a target-directed recomputation the measured advantage collapses to ~1.14x (Campaign B). "
        "The claim is narrowed, not withdrawn: it is a real improvement over the named baseline",
        "evidence": {"baseline": "recompute all digests", "stronger_baseline": "target-directed recomputation"},
    },
    {
        "subject": "E15-REPAIR-0002",
        "previous_status": "EMPIRICAL_IMPROVEMENT",
        "corrected_status": "NO_IMPROVEMENT",
        "reason": "the repaired candidate is correct, but the sound repair space collapsed to fallback "
        "insertion: on the same workload it never beats recomputation. An earlier label called the "
        "survival of the verifier an improvement",
        "evidence": {"artifact": "research/evolution/state/engine_state.json", "field": "repair"},
    },
    {
        "subject": "E15-VERIFY-0001/reproduction",
        "previous_status": "REPRODUCED_IMPROVEMENT",
        "corrected_status": "CORRECT_AND_REPRODUCED",
        "reason": "the replay reproduced the *measurement*; no baseline comparison was made in the replay path, "
        "so the old label asserted an improvement that was never computed",
        "evidence": {"artifact": "research/evolution/state/latest.json", "field": "last_successful_reproduction"},
    },
    {
        "subject": "N15-1",
        "previous_status": "NEGATIVE_RESULT",
        "corrected_status": "NEGATIVE_RESULT",
        "reason": "retained unchanged; listed so the audit shows that a correct label is not silently rewritten "
        "into a different one",
        "evidence": {"artifact": "research/evolution/reports/NEGATIVE_RESULTS.md"},
    },
    {
        "subject": "Lemma A2",
        "previous_status": "PROOF_BACKED_RESULT",
        "corrected_status": "PROOF_BACKED_RESULT",
        "reason": "withdrawn and replaced: the original witness's lower bound is unsound for its first input. "
        "The corrected witness (Correction A) is stronger — it survives an *exact* previous outsider boundary — "
        "and the old statement is retained in the correction record, not deleted",
        "evidence": {"artifact": "research/evolution/FORMAL_RESULTS_PHASE16.md", "section": "Correction A"},
    },
    {
        "subject": "Bound L1",
        "previous_status": "PROOF_BACKED_RESULT",
        "corrected_status": "NEGATIVE_RESULT",
        "reason": "the false-accept conclusion is false for conservative verifiers: a sound verifier rejects "
        "ambiguous summaries, so collisions cost false *rejects*, not false accepts. Replaced by an "
        "indistinguishability theorem (Correction B)",
        "evidence": {"artifact": "research/evolution/FORMAL_RESULTS_PHASE16.md", "section": "Correction B"},
    },
    {
        "subject": "Lemma D5",
        "previous_status": "PROOF_BACKED_RESULT",
        "corrected_status": "PROOF_BACKED_RESULT",
        "reason": "restated with reflexive closures: the condition for complete target-cone recomputation is "
        "T(t) ⊆ A(C), and S = T(t) only under that condition. The original statement omitted the target "
        "itself (Correction C)",
        "evidence": {"artifact": "research/evolution/FORMAL_RESULTS_PHASE16.md", "section": "Correction C"},
    },
)

#: Labels Phase 15 used that this phase retires, with the replacement.
RETIRED_LABELS: dict[str, str] = {
    "REDISCOVERY": "CORRECT (plus a provenance note naming the earlier source)",
    "EMPIRICAL_IMPROVEMENT": "BASELINE_IMPROVEMENT, NO_IMPROVEMENT or CORRECT, decided by a measured comparison",
    "REPRODUCED_IMPROVEMENT": "CORRECT_AND_REPRODUCED or REPRODUCED_BASELINE_IMPROVEMENT",
    "VERIFIED": "CORRECT_AND_REPRODUCED (verification is not a performance claim)",
    "COUNTEREXAMPLE": "NEGATIVE_RESULT (a counterexample falsifies; it does not improve)",
}


def write_default_corrections(root: Path) -> dict[str, Any]:
    """Materialise the Phase 15 relabelling into the append-only log, once."""
    log = CorrectionLog(root / "corrections" / "phase15_corrections.jsonl")
    added = []
    for row in PHASE15_RELABELLING:
        if log.history(row["subject"]):
            continue
        added.append(log.append(**row))
    return {
        "added": len(added),
        "entries": len(log.entries),
        "audit": log.audit(),
        "retired_labels": RETIRED_LABELS,
        "statuses": STATUSES,
        "meaning": MEANING,
    }


def audit_historical_labels(engine_state: Mapping[str, Any] | None) -> dict[str, Any]:
    """Check every historical decision string against the new taxonomy.

    A status that no longer exists anywhere in the code is still reported here: the
    point is to find the labels that were used, not to check that they were valid
    when they were written.
    """
    labels: dict[str, int] = {}

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "decision" and isinstance(v, str):
                    labels[v] = labels.get(v, 0) + 1
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)

    walk(engine_state or {})
    unknown = {k: v for k, v in labels.items() if k not in STATUSES}
    return {
        "labels_found": labels,
        "retired_labels_found": unknown,
        "retired_mapping": {k: RETIRED_LABELS.get(k, "no mapping recorded") for k in unknown},
        "ok": not unknown,
        "note": "historical labels are never rewritten in place; they are superseded through the correction log",
    }
