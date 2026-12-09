"""Evidence-derived seven-state decision for TJ-E001 revision 1.3.0.

Review item E001-B12: the decision takes one validated evidence object built
from raw records. A caller cannot supply an interval, a median or a state
bound. The thresholds are module constants.

Priority order:
CORRECTNESS FAILURE, INCOMPLETE, PILOT STOP, ECONOMICALLY NEGATIVE,
MARGINAL or INCONCLUSIVE, VIABLE, GUARD HEADROOM INSUFFICIENT,
SUPPORTS FURTHER RESEARCH.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Tuple

CORRECTNESS_FAILURE = "CORRECTNESS FAILURE"
INCOMPLETE = "INCOMPLETE"
PILOT_STOP = "PILOT STOP"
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

PRACTICAL_BENEFIT_THRESHOLD = 1.10
NEGATIVE_THRESHOLD = 1.00
GUARD_CEILING_THRESHOLD = 1.10
INTERVAL_LEVEL = 0.95
DECISION_REPETITIONS = 10
REQUIRED_TRIALS = 10
EVIDENCE_PROVENANCE = "raw-records"


class DecisionError(ValueError):
    """The evidence record contradicts the frozen decision rule."""


def _finite(value, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise DecisionError("%s must be a finite number" % name)
    return float(value)


@dataclass(frozen=True)
class Evidence:
    """One complete evidence record, produced from raw measurements."""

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
    contract_strata_complete: bool = True

    def __post_init__(self) -> None:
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
class Decision:
    state: str
    reason: str
    checks: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state not in DECISION_PRIORITY:
            raise DecisionError("unknown decision state: %r" % (self.state,))


def decide(evidence: Evidence) -> Decision:
    """Return one decision state from one validated evidence object.

    There are no interval, median or threshold parameters. A caller-supplied
    interval is rejected by the signature.
    """
    if not isinstance(evidence, Evidence):
        raise DecisionError("decide() takes one Evidence object")
    if evidence.incorrect_hits:
        return Decision(CORRECTNESS_FAILURE,
                        "established incorrect hit(s): %s" % ", ".join(evidence.incorrect_hits))
    if (evidence.unresolved or evidence.unusable or not evidence.coverage_complete
            or not evidence.contract_strata_complete):
        reasons = []
        if evidence.unresolved:
            reasons.append("unresolved oracle: %s" % ", ".join(evidence.unresolved))
        if evidence.unusable:
            reasons.append("unusable measurement: %s" % ", ".join(evidence.unusable))
        if not evidence.coverage_complete:
            reasons.append("complete registered population not measured")
        if not evidence.contract_strata_complete:
            reasons.append("a contract stratum is incomplete")
        return Decision(INCOMPLETE, "; ".join(reasons))
    if evidence.pilot_gate_failures:
        return Decision(PILOT_STOP,
                        "valid pilot failed gate(s): %s" % ", ".join(evidence.pilot_gate_failures))
    if evidence.s_net_lower > PRACTICAL_BENEFIT_THRESHOLD:
        if evidence.smax_guard is None:
            return Decision(INCOMPLETE, "guard-specific ceiling not measured")
        if evidence.smax_guard >= GUARD_CEILING_THRESHOLD:
            return Decision(
                SUPPORTS_FURTHER_RESEARCH,
                "net benefit lower bound %.6f > %.2f and guard ceiling %.6f >= %.2f"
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
