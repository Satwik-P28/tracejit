"""Evidence-derived seven-state decision for TJ-E001 revision 1.3.1.

Review item E001-B12:

* Full-study and pilot evidence are separate objects. Only the verifier can
  construct either one: a module-private issue token is required, so a caller
  cannot state a median, an interval, a ceiling or a coverage flag and ask for a
  decision.
* The affirmative threshold is inclusive: ``S_net`` lower bound >= 1.10.
* The pilot gate is a separate evaluator. It gates a 20-workload N=5 pilot on
  correctness, measurement integrity, registered controls and host stability.
  It does not require an economic benefit or a guard ceiling.

Priority order for the full study:
CORRECTNESS FAILURE, INCOMPLETE, PILOT STOP, ECONOMICALLY NEGATIVE,
MARGINAL or INCONCLUSIVE, VIABLE, GUARD HEADROOM INSUFFICIENT,
SUPPORTS FURTHER RESEARCH.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional, Tuple

CORRECTNESS_FAILURE = "CORRECTNESS FAILURE"
INCOMPLETE = "INCOMPLETE"
PILOT_STOP = "PILOT STOP"
PILOT_PASS = "PILOT PASS"
ECONOMICALLY_NEGATIVE = "ECONOMICALLY NEGATIVE"
MARGINAL = "MARGINAL or INCONCLUSIVE"
VIABLE_GUARD_INSUFFICIENT = "VIABLE, GUARD HEADROOM INSUFFICIENT"
SUPPORTS_FURTHER_RESEARCH = "SUPPORTS FURTHER RESEARCH"

DECISION_PRIORITY: Tuple[str, ...] = (
    CORRECTNESS_FAILURE,
    INCOMPLETE,
    PILOT_STOP,
    ECONOMICALLY_NEGATIVE,
    MARGINAL,
    VIABLE_GUARD_INSUFFICIENT,
    SUPPORTS_FURTHER_RESEARCH,
)
ALLOWED_STATES = DECISION_PRIORITY + (PILOT_PASS,)

PRACTICAL_BENEFIT_THRESHOLD = 1.10
NEGATIVE_THRESHOLD = 1.00
GUARD_CEILING_THRESHOLD = 1.10
INTERVAL_LEVEL = 0.95
DECISION_REPETITIONS = 10
PILOT_REPETITIONS = 5
PILOT_WORKLOADS = 20
REQUIRED_TRIALS = 10
EVIDENCE_PROVENANCE = "raw-records"

REQUIRED_CONTROLS: Tuple[str, ...] = (
    "forced_hit_readonly",
    "forced_hit_output",
    "forced_miss_read",
    "forced_miss_output",
)

_ISSUE_TOKEN = object()


class DecisionError(ValueError):
    """The evidence record contradicts the frozen decision rule."""


def _finite(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DecisionError("%s must be a finite number" % name)
    return float(value)


@dataclass(frozen=True)
class ControlObservation:
    """One reconstructed control result. ``ok`` is derived from the real run."""

    kind: str
    name: str
    reused: bool
    ok: bool
    reason: str
    oracle: str = "UNRESOLVED"
    evidence_ok: bool = True
    correctness_violation: bool = False

    def __post_init__(self) -> None:
        if self.kind not in REQUIRED_CONTROLS:
            raise DecisionError("unregistered control kind: %r" % (self.kind,))
        if not isinstance(self.name, str) or not self.name:
            raise DecisionError("a control needs a name")
        if not isinstance(self.reused, bool) or not isinstance(self.ok, bool):
            raise DecisionError("control reuse and outcome must be boolean")
        if not isinstance(self.reason, str) or not self.reason:
            raise DecisionError("a control needs a recorded reason")
        if self.oracle not in ("PASS", "FAIL", "UNRESOLVED"):
            raise DecisionError("a control needs a recomputed oracle state")
        if not isinstance(self.evidence_ok, bool):
            raise DecisionError("control evidence flag must be boolean")
        if not isinstance(self.correctness_violation, bool):
            raise DecisionError("control correctness flag must be boolean")
        if self.correctness_violation and not (self.reused and self.oracle == "FAIL"):
            raise DecisionError(
                "a control correctness violation needs observed reuse of a failing result")
        expected_reuse = (not self.kind.startswith("forced_miss"))
        expected_ok = (self.reused == expected_reuse and self.oracle == "PASS"
                       and self.evidence_ok)
        if self.ok != expected_ok:
            raise DecisionError("control outcome contradicts its reuse and observation")


@dataclass(frozen=True)
class Evidence:
    """One complete full-study evidence record produced by the verifier."""

    provenance: str
    trials: int
    n: int
    coverage_complete: bool
    incorrect_hits: Tuple[str, ...]
    unresolved: Tuple[str, ...]
    unusable: Tuple[str, ...]
    pilot_gate_failures: Tuple[str, ...]
    s_net: float
    s_net_lower: float
    s_net_upper: float
    smax_guard: Optional[float]
    workload_count: int
    incomplete: Tuple[str, ...] = ()
    contract_strata_complete: bool = True
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _ISSUE_TOKEN:
            raise DecisionError(
                "evidence is issued only from verified raw records; direct construction is refused")
        if self.provenance != EVIDENCE_PROVENANCE:
            raise DecisionError("evidence must be derived from raw records")
        if self.trials != REQUIRED_TRIALS:
            raise DecisionError("evidence needs exactly %d independent trials, got %r"
                                % (REQUIRED_TRIALS, self.trials))
        if self.n != DECISION_REPETITIONS:
            raise DecisionError("the primary decision is at N=%d" % DECISION_REPETITIONS)
        for name in ("s_net", "s_net_lower", "s_net_upper"):
            _finite(getattr(self, name), name)
        if self.s_net_lower > self.s_net_upper:
            raise DecisionError("interval lower bound is above its upper bound")
        if not self.s_net_lower <= self.s_net <= self.s_net_upper:
            raise DecisionError("point estimate is outside its interval")
        if self.smax_guard is not None:
            _finite(self.smax_guard, "smax_guard")
        if self.workload_count != 200:
            raise DecisionError("a full-population decision needs 200 workloads")


@dataclass(frozen=True)
class PilotEvidence:
    """One verified 20-workload pilot at N=5. Separate from the full study."""

    provenance: str
    trials: int
    n: int
    workload_count: int
    incorrect_hits: Tuple[str, ...]
    unresolved: Tuple[str, ...]
    unusable: Tuple[str, ...]
    incomplete: Tuple[str, ...]
    controls: Tuple[ControlObservation, ...]
    host_stable: bool
    host_drift_ratio: float
    s_net: float
    s_net_lower: float
    s_net_upper: float
    _token: object = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self._token is not _ISSUE_TOKEN:
            raise DecisionError(
                "pilot evidence is issued only from verified raw records")
        if self.provenance != EVIDENCE_PROVENANCE:
            raise DecisionError("pilot evidence must be derived from raw records")
        if self.trials != REQUIRED_TRIALS:
            raise DecisionError("the pilot needs exactly %d independent trials" % REQUIRED_TRIALS)
        if self.n != PILOT_REPETITIONS:
            raise DecisionError("the pilot gate is at N=%d" % PILOT_REPETITIONS)
        if self.workload_count != PILOT_WORKLOADS:
            raise DecisionError("the pilot gate needs %d workloads" % PILOT_WORKLOADS)
        for name in ("s_net", "s_net_lower", "s_net_upper", "host_drift_ratio"):
            _finite(getattr(self, name), name)
        if self.host_drift_ratio < 0:
            raise DecisionError("host drift must be non-negative")
        if not isinstance(self.host_stable, bool):
            raise DecisionError("host stability must be boolean")
        if not self.s_net_lower <= self.s_net <= self.s_net_upper:
            raise DecisionError("pilot point estimate is outside its interval")
        if not isinstance(self.controls, tuple):
            raise DecisionError("control results must be a tuple")


@dataclass(frozen=True)
class Decision:
    state: str
    reason: str
    checks: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state not in ALLOWED_STATES:
            raise DecisionError("unknown decision state: %r" % (self.state,))


def _issue_evidence(**kwargs) -> Evidence:
    """Private: called only by the verifier after reconstruction."""
    return Evidence(_token=_ISSUE_TOKEN, **kwargs)


def _issue_pilot(**kwargs) -> PilotEvidence:
    """Private: called only by the verifier after reconstruction."""
    return PilotEvidence(_token=_ISSUE_TOKEN, **kwargs)


def decide(evidence: Evidence) -> Decision:
    """Return one decision state from one verified full-study evidence object."""
    if not isinstance(evidence, Evidence):
        raise DecisionError("decide() takes one verified Evidence object")
    if evidence.incorrect_hits:
        return Decision(CORRECTNESS_FAILURE,
                        "established incorrect hit(s): %s" % ", ".join(evidence.incorrect_hits))
    if (evidence.unresolved or evidence.unusable or evidence.incomplete
            or not evidence.coverage_complete or not evidence.contract_strata_complete):
        reasons = []
        if evidence.unresolved:
            reasons.append("unresolved oracle: %s" % ", ".join(evidence.unresolved))
        if evidence.unusable:
            reasons.append("unusable measurement: %s" % ", ".join(evidence.unusable))
        if evidence.incomplete:
            reasons.extend(evidence.incomplete)
        if not evidence.coverage_complete:
            reasons.append("complete registered population not measured")
        if not evidence.contract_strata_complete:
            reasons.append("a contract stratum is incomplete")
        return Decision(INCOMPLETE, "; ".join(reasons))
    if evidence.pilot_gate_failures:
        return Decision(PILOT_STOP,
                        "valid pilot failed gate(s): %s"
                        % ", ".join(evidence.pilot_gate_failures))
    if evidence.s_net_lower >= PRACTICAL_BENEFIT_THRESHOLD:
        if evidence.smax_guard is None:
            return Decision(INCOMPLETE, "guard-specific ceiling not measured")
        if evidence.smax_guard >= GUARD_CEILING_THRESHOLD:
            return Decision(
                SUPPORTS_FURTHER_RESEARCH,
                "net benefit lower bound %.6f >= %.2f and guard ceiling %.6f >= %.2f"
                % (evidence.s_net_lower, PRACTICAL_BENEFIT_THRESHOLD,
                   evidence.smax_guard, GUARD_CEILING_THRESHOLD))
        return Decision(
            VIABLE_GUARD_INSUFFICIENT,
            "net benefit established but guard ceiling %.6f < %.2f"
            % (evidence.smax_guard, GUARD_CEILING_THRESHOLD))
    if evidence.s_net_upper < NEGATIVE_THRESHOLD:
        return Decision(
            ECONOMICALLY_NEGATIVE,
            "upper bound %.6f < %.2f: measured net slowdown"
            % (evidence.s_net_upper, NEGATIVE_THRESHOLD))
    return Decision(
        MARGINAL,
        "interval [%.6f, %.6f] neither clears %.2f nor stays below %.2f"
        % (evidence.s_net_lower, evidence.s_net_upper,
           PRACTICAL_BENEFIT_THRESHOLD, NEGATIVE_THRESHOLD))


def decide_pilot(pilot: PilotEvidence) -> Decision:
    """Gate the 20-workload pilot. No economic threshold is applied."""
    if not isinstance(pilot, PilotEvidence):
        raise DecisionError("decide_pilot() takes one verified PilotEvidence object")
    if pilot.incorrect_hits:
        return Decision(CORRECTNESS_FAILURE,
                        "pilot established incorrect hit(s): %s"
                        % ", ".join(pilot.incorrect_hits))
    if pilot.unresolved or pilot.unusable or pilot.incomplete:
        reasons = []
        if pilot.unresolved:
            reasons.append("unresolved oracle: %s" % ", ".join(pilot.unresolved))
        if pilot.unusable:
            reasons.append("unusable measurement: %s" % ", ".join(pilot.unusable))
        if pilot.incomplete:
            reasons.extend(pilot.incomplete)
        return Decision(INCOMPLETE, "; ".join(reasons))
    present = {control.kind for control in pilot.controls}
    missing = [kind for kind in REQUIRED_CONTROLS if kind not in present]
    if missing:
        return Decision(INCOMPLETE, "missing control(s): %s" % ", ".join(missing))
    failed = [control for control in pilot.controls if not control.ok]
    if failed:
        return Decision(PILOT_STOP,
                        "failed control(s): %s"
                        % "; ".join("%s: %s" % (item.name, item.reason) for item in failed))
    if not pilot.host_stable:
        return Decision(PILOT_STOP,
                        "host stability gate failed: drift %.6f exceeds %.2f"
                        % (pilot.host_drift_ratio, 0.10))
    return Decision(PILOT_PASS,
                    "pilot measurement, correctness and control gates passed; "
                    "no economic claim is made")
