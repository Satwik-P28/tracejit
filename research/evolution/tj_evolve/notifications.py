"""Discovery notifications: only for events a supervisor would act on.

The failure this replaces is noisy reporting: a notification per green test, or a
notification for a 0.4% improvement that repeated on every cycle. Both train a reader
to ignore the channel.

Rules enforced here:

* only the eight event types below can be emitted; anything else raises;
* an event has a *threshold* and a *dedup key*, and an identical event with the same
  evidence is suppressed after the first emission;
* every notification carries what happened, why it matters, exact evidence references,
  limitations and the recommended next experiment — a notification without those is a
  notification nobody can act on;
* a repeated event with *new* evidence is emitted again but points at the earlier one,
  so a supervisor can see progress rather than repetition.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from .core import content_hash

EVENTS: dict[str, dict[str, str]] = {
    "NEW_CORRECTNESS_FAILURE": {
        "severity": "high",
        "why": "a candidate that was believed correct is not; everything downstream of it is void",
    },
    "MATHEMATICAL_CONJECTURE_FALSIFIED": {
        "severity": "high",
        "why": "a stated result must be corrected, and the correction is itself a result",
    },
    "NEW_PROOF_CANDIDATE": {
        "severity": "medium",
        "why": "a machine-checkable or paper-checkable statement exists and needs review",
    },
    "STRONG_BASELINE_IMPROVEMENT": {
        "severity": "high",
        "why": "a candidate beats the strongest applicable baseline by a margin that survives measurement",
    },
    "INDEPENDENT_REPRODUCTION": {
        "severity": "medium",
        "why": "a claim moved from 'measured once' to 'reproducible'",
    },
    "NEW_ADVERSARIAL_FAMILY": {
        "severity": "medium",
        "why": "a new input family breaks or stresses a mechanism; it belongs in the held-out suite",
    },
    "LEARNED_POLICY_OUTPERFORMS_BASELINE": {
        "severity": "high",
        "why": "the default allocator would change, which is a policy decision",
    },
    "RESEARCH_DIRECTION_EXHAUSTED": {
        "severity": "low",
        "why": "budget should move elsewhere; continuing would spend compute to learn nothing",
    },
    "INFRASTRUCTURE_BLOCKED": {
        "severity": "medium",
        "why": "the laboratory cannot run, so silence must not be read as 'nothing found'",
    },
}

#: Minimum magnitudes. A "strong" improvement is one that clears this ratio against the
#: strongest baseline; smaller improvements are recorded in the ledger and stay quiet.
THRESHOLDS: dict[str, float] = {
    "STRONG_BASELINE_IMPROVEMENT": 1.25,
    "LEARNED_POLICY_OUTPERFORMS_BASELINE": 1.10,
}


@dataclass
class Notification:
    event: str
    title: str
    what_happened: str
    why_it_matters: str
    evidence: list[str]
    limitations: list[str]
    next_experiment: str
    magnitude: float | None = None
    at: int = field(default_factory=lambda: int(time.time()))

    def __post_init__(self) -> None:
        if self.event not in EVENTS:
            raise ValueError(f"unknown notification event {self.event!r}")
        if not self.evidence:
            raise ValueError("a notification must cite evidence")
        if not self.next_experiment:
            raise ValueError("a notification must recommend a next experiment")

    @property
    def dedup_key(self) -> str:
        return content_hash(
            {"event": self.event, "title": self.title, "evidence": sorted(self.evidence)}
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "event": self.event,
            "severity": EVENTS[self.event]["severity"],
            "title": self.title,
            "what_happened": self.what_happened,
            "why_it_matters": self.why_it_matters,
            "evidence": self.evidence,
            "limitations": self.limitations,
            "next_experiment": self.next_experiment,
            "magnitude": self.magnitude,
            "at": self.at,
            "dedup_key": self.dedup_key[:16],
        }

    def to_markdown(self) -> str:
        lines = [
            f"# {self.event}: {self.title}",
            "",
            f"**Severity** {EVENTS[self.event]['severity']} · **at** {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(self.at))}",
            "",
            "## What happened",
            self.what_happened,
            "",
            "## Why it matters",
            self.why_it_matters or EVENTS[self.event]["why"],
            "",
            "## Evidence",
            *[f"- `{e}`" for e in self.evidence],
            "",
            "## Limitations",
            *([f"- {x}" for x in self.limitations] or ["- none recorded"]),
            "",
            "## Recommended next experiment",
            self.next_experiment,
            "",
        ]
        return "\n".join(lines)


class NotificationCenter:
    """Emits deduplicated notifications and keeps the suppression record."""

    def __init__(self, root: Path):
        self.root = root
        self.dir = root / "state" / "notifications"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.seen_path = self.dir / "seen.json"
        self.seen: dict[str, dict[str, Any]] = {}
        if self.seen_path.exists():
            try:
                self.seen = json.loads(self.seen_path.read_text())
            except Exception:  # noqa: BLE001
                self.seen = {}

    def _save(self) -> None:
        tmp = self.seen_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.seen, indent=1, sort_keys=True))
        tmp.replace(self.seen_path)

    def allowed(self, n: Notification) -> tuple[bool, str]:
        threshold = THRESHOLDS.get(n.event)
        if threshold is not None and (n.magnitude is None or n.magnitude < threshold):
            return False, f"below the {threshold}x threshold for {n.event}"
        return True, ""

    def emit(self, n: Notification) -> dict[str, Any]:
        ok, why = self.allowed(n)
        if not ok:
            return {"emitted": False, "reason": why, "event": n.event}
        key = n.dedup_key
        prior = self.seen.get(key)
        if prior:
            prior["count"] = int(prior.get("count", 1)) + 1
            prior["last_at"] = n.at
            self._save()
            return {
                "emitted": False,
                "reason": "duplicate: identical event with identical evidence",
                "event": n.event,
                "count": prior["count"],
                "first_at": prior.get("first_at"),
            }
        path = self.dir / f"{n.at}-{n.event.lower()}.md"
        path.write_text(n.to_markdown())
        self.seen[key] = {"event": n.event, "first_at": n.at, "count": 1, "path": str(path)}
        self._save()
        return {"emitted": True, "event": n.event, "path": str(path), "severity": EVENTS[n.event]["severity"]}

    def history(self) -> list[dict[str, Any]]:
        return sorted(self.seen.values(), key=lambda v: v.get("first_at", 0))


def from_campaign(payload: Mapping[str, Any]) -> list[Notification]:
    """Derive notifications from campaign evidence, applying the thresholds.

    Only facts present in the payload produce notifications; there is no "if nothing
    is wrong, say something anyway" path, because that is how a channel becomes noise.
    """
    out: list[Notification] = []
    corr = payload.get("corrections", {})
    if corr.get("soundness_makes_b_vacuous"):
        out.append(
            Notification(
                event="MATHEMATICAL_CONJECTURE_FALSIFIED",
                title="the Phase 15 false-accept lower bound is false",
                what_happened="A sound verifier rejects ambiguous summaries, so summary collisions cost false "
                "rejects, not false accepts. A one-bit legality-aware summary has zero error.",
                why_it_matters="The published lemma asserted a lower bound that does not exist.",
                evidence=["research/evolution/FORMAL_RESULTS_PHASE16.md#correction-b",
                          "evidence16/correction_B.json"],
                limitations=["The replacement is a per-instance exact identity, not an asymptotic law."],
                next_experiment="State the false-reject identity in the paper and check it with Z3 on a larger "
                "pattern space.",
            )
        )
    baseline = payload.get("campaign_b", {})
    headline = baseline.get("headline", {})
    rounded = headline.get("vs_full_recompute_warm")
    if headline.get("vs_strongest_honest_warm") is not None and headline["vs_strongest_honest_warm"] < 1.0:
        out.append(
            Notification(
                event="MATHEMATICAL_CONJECTURE_FALSIFIED",
                title="cone-intersection verification does not beat lazy reverse verification",
                what_happened=f"Measured {headline['vs_strongest_honest_warm']:.2f}x against the strongest honest "
                f"baseline (reverse traversal), and {rounded}x against full recomputation.",
                why_it_matters="The Phase 15 mechanism was described as an improvement; against the nearest "
                "baseline it is a loss once traversal is charged.",
                evidence=["evidence16/campaign_B.json", "research/evolution/reports/BASELINE_REGISTRY.md"],
                limitations=["Examinations only, on synthetic graphs, with deterministic seeds."],
                next_experiment="Measure on real traces once per-guard costs are instrumented.",
            )
        )
    traces = payload.get("campaign_e", {})
    if traces and not traces.get("live", {}).get("available", False):
        out.append(
            Notification(
                event="INFRASTRUCTURE_BLOCKED",
                title="no live trace corpus could be produced",
                what_happened=str(traces.get("reason") or traces.get("live", {}).get("reason")),
                why_it_matters="Without real traces the validation policies cannot be evaluated on TraceJIT's own "
                "workloads, only on synthetic ones.",
                evidence=["evidence16/campaign_E.json"],
                limitations=["Recorded explain output may exist from earlier phases; see the adapter status."],
                next_experiment="Build the CLI, run the corpus builder, and add per-guard timing instrumentation.",
            )
        )
    return out


def emit_from_campaign(root: Path, payload: Mapping[str, Any]) -> dict[str, Any]:
    center = NotificationCenter(root)
    results = [center.emit(n) for n in from_campaign(payload)]
    return {
        "emitted": sum(1 for r in results if r.get("emitted")),
        "suppressed": sum(1 for r in results if not r.get("emitted")),
        "results": results,
        "history": center.history(),
    }
