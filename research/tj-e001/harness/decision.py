"""Seven-state decision rule for TJ-E001 revision 1.2.0 (PROTOCOL section 13).

States are mutually exclusive. Priority order when inputs overlap:
CORRECTNESS FAILURE, INCOMPLETE, PILOT STOP, ECONOMICALLY NEGATIVE,
MARGINAL_OR_INCONCLUSIVE, VIABLE_GUARD_HEADROOM_INSUFFICIENT,
SUPPORTS_FURTHER_RESEARCH.

Thresholds are module constants. The caller cannot change them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Sequence, Tuple

CORRECTNESS_FAILURE = "CORRECTNESS FAILURE"
INCOMPLETE = "INCOMPLETE"
PILOT_STOP = "PILOT STOP"
ECONOMICALLY_NEGATIVE = "ECONOMICALLY NEGATIVE"
MARGINAL = "MARGINAL_OR_INCONCLUSIVE"
VIABLE_GUARD_INSUFFICIENT = "VIABLE_GUARD_HEADROOM_INSUFFICIENT"
SUPPORTS_FURTHER_RESEARCH = "SUPPORTS_FURTHER_RESEARCH"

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
PRIMARY_NEGATIVE_REPETITIONS = 10


class DecisionError(ValueError):
    """The evidence record contradicts the frozen decision rule."""


@dataclass
class Decision:
    state: str
    reason: str
    checks: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if self.state not in DECISION_PRIORITY:
            raise DecisionError("unknown decision state: %r" % (self.state,))


def decide(
    *,
    incorrect_hits: Sequence[str] = (),
    unresolved_oracle: Sequence[str] = (),
    unusable_measurements: Sequence[str] = (),
    coverage_complete: bool = True,
    pilot_gate_failures: Sequence[str] = (),
    net_lower: Optional[float] = None,
    net_upper: Optional[float] = None,
    smax_guard: Optional[float] = None,
) -> Decision:
    """Return one decision state from the frozen evidence inputs."""
    if incorrect_hits:
        return Decision(
            CORRECTNESS_FAILURE,
            "established incorrect hit(s): %s" % ", ".join(incorrect_hits),
        )
    if unresolved_oracle or unusable_measurements or not coverage_complete:
        reasons = []
        if unresolved_oracle:
            reasons.append("unresolved oracle: %s" % ", ".join(unresolved_oracle))
        if unusable_measurements:
            reasons.append("unusable measurement: %s" % ", ".join(unusable_measurements))
        if not coverage_complete:
            reasons.append("complete registered population not measured")
        return Decision(INCOMPLETE, "; ".join(reasons))
    if pilot_gate_failures:
        return Decision(
            PILOT_STOP, "valid pilot failed gate(s): %s" % ", ".join(pilot_gate_failures)
        )
    if net_lower is None or net_upper is None:
        return Decision(INCOMPLETE, "95% measurement-uncertainty interval not available")
    if net_lower > net_upper:
        raise DecisionError("interval lower bound is above its upper bound")

    if net_lower > PRACTICAL_BENEFIT_THRESHOLD:
        if smax_guard is None:
            return Decision(INCOMPLETE, "guard-specific ceiling not measured")
        if smax_guard >= GUARD_CEILING_THRESHOLD:
            return Decision(
                SUPPORTS_FURTHER_RESEARCH,
                "net benefit lower bound %.6f > %.2f and guard ceiling %.6f >= %.2f"
                % (net_lower, PRACTICAL_BENEFIT_THRESHOLD, smax_guard, GUARD_CEILING_THRESHOLD),
            )
        return Decision(
            VIABLE_GUARD_INSUFFICIENT,
            "net benefit established but guard ceiling %.6f < %.2f"
            % (smax_guard, GUARD_CEILING_THRESHOLD),
        )
    if net_upper < NEGATIVE_THRESHOLD:
        return Decision(
            ECONOMICALLY_NEGATIVE,
            "upper bound %.6f < %.2f: measured net slowdown" % (net_upper, NEGATIVE_THRESHOLD),
        )
    return Decision(
        MARGINAL,
        "interval [%.6f, %.6f] neither clears %.2f nor stays below %.2f"
        % (net_lower, net_upper, PRACTICAL_BENEFIT_THRESHOLD, NEGATIVE_THRESHOLD),
    )
