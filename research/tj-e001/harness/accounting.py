"""Cumulative end-to-end cost accounting for TJ-E001 revision 1.2.0.

Rule (PROTOCOL.md section 3): the measured total of a sequence is
    T_i(N) = A_i + sum_{k=1..N} t_i,k
with t_i,k the full wall clock of one invocation, including every cost that
invocation actually incurred. Component timings explain the total; they never
replace it. Oracle and measurement cost is excluded from T_i.

Outcome taxonomy (section 11): verified_hit, guard_miss, conservative_refusal,
ineligible, missing_tool, harness_failure, incorrect_hit.

The primary population aggregate is a ratio of total costs over the complete
registered population with equal frozen demand weights q_i = 1. Missing
baseline cost, missing_tool and harness_failure cannot enter it silently: they
mark the primary result INCOMPLETE and only a measured-subset secondary
estimate is exposed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

REPETITIONS: Tuple[int, ...] = (1, 2, 5, 10, 100)
NOT_OBSERVED = "NOT OBSERVED THROUGH 100"

OUTCOMES = frozenset(
    {
        "verified_hit",
        "guard_miss",
        "conservative_refusal",
        "ineligible",
        "missing_tool",
        "harness_failure",
        "incorrect_hit",
    }
)

# Outcomes that make a measurement unusable for the primary aggregate.
UNUSABLE_OUTCOMES = frozenset({"missing_tool", "harness_failure"})

# Every production cost component the protocol records. A component may be
# zero, but it must be named if it is charged.
PRODUCTION_COMPONENTS = (
    "cache_creation",
    "recording",
    "lookup",
    "guard_validation",
    "restoration",
    "fallback",
    "delivery",
    "contract_preparation",
    "persistent_storage",
)

COMPONENT_TOLERANCE_S = 1e-9


class AccountingError(ValueError):
    """The record violates a frozen accounting rule."""


@dataclass(frozen=True)
class Invocation:
    """One measured invocation of a workload under one arm."""

    seconds: float
    outcome: str
    components: Dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.outcome not in OUTCOMES:
            raise AccountingError("unknown outcome: %r" % (self.outcome,))
        if not isinstance(self.seconds, (int, float)) or self.seconds <= 0:
            raise AccountingError("invocation time must be positive")
        total = 0.0
        for name, value in self.components.items():
            if name not in PRODUCTION_COMPONENTS:
                raise AccountingError("unknown production component: %r" % (name,))
            if not isinstance(value, (int, float)) or value < 0:
                raise AccountingError("component seconds must be non-negative")
            total += value
        if total > self.seconds + COMPONENT_TOLERANCE_S:
            raise AccountingError(
                "components sum to %.9f s, above the measured total %.9f s"
                % (total, self.seconds)
            )


@dataclass
class WorkloadSequence:
    """All measured invocations of one registered specification."""

    spec_id: str
    family: str
    contract: str
    eligible: bool
    baseline_native_s: Optional[float]
    setup_s: float = 0.0
    q: float = 1.0
    invocations: List[Invocation] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.q != 1.0:
            raise AccountingError(
                "demand weight is frozen at q_i = 1 for the primary estimand"
            )
        if self.setup_s < 0:
            raise AccountingError("setup cost must be non-negative")
        if self.baseline_native_s is not None and self.baseline_native_s <= 0:
            raise AccountingError("baseline native cost must be positive")

    def require_invocations(self, n: int) -> None:
        if len(self.invocations) < n:
            raise AccountingError(
                "%s has %d invocations, %d required"
                % (self.spec_id, len(self.invocations), n)
            )

    def assertions_for(self, excluded_component: str) -> None:
        """Reject records that smuggle an excluded cost into production time."""
        for inv in self.invocations:
            if excluded_component in inv.components:
                raise AccountingError(
                    "oracle or measurement cost must not be charged as %r"
                    % (excluded_component,)
                )


def cumulative_cost(sequence: WorkloadSequence, n: int) -> float:
    """T_i(N) = A_i + sum_{k=1..N} t_i,k. Measured, never modelled."""
    sequence.require_invocations(n)
    return sequence.setup_s + sum(inv.seconds for inv in sequence.invocations[:n])


def baseline_cost(sequence: WorkloadSequence, n: int) -> float:
    """B_i(N) = N * baseline_native_i."""
    if sequence.baseline_native_s is None:
        raise AccountingError("missing baseline cost for %s" % sequence.spec_id)
    return n * sequence.baseline_native_s


def reject_oracle_time(sequence: WorkloadSequence) -> None:
    sequence.assertions_for("oracle")
    sequence.assertions_for("measurement")
    if "oracle" in sequence.__dict__:
        raise AccountingError("oracle cost must never be stored on the record")


def _usable(sequence: WorkloadSequence, n: int) -> bool:
    if sequence.baseline_native_s is None:
        return False
    if len(sequence.invocations) < n:
        return False
    return all(inv.outcome not in UNUSABLE_OUTCOMES for inv in sequence.invocations[:n])


def total_costs(sequences: Sequence[WorkloadSequence], n: int) -> Tuple[float, float]:
    """(B_total(N), T_total(N)) over a set of usable workloads."""
    b_total = 0.0
    t_total = 0.0
    for seq in sequences:
        b_total += seq.q * baseline_cost(seq, n)
        t_total += seq.q * cumulative_cost(seq, n)
    return b_total, t_total


@dataclass
class AggregateResult:
    n: int
    primary_status: str
    s_net: Optional[float]
    s_cond: Optional[float]
    p_eligible: Optional[float]
    smax_eligible: Optional[float]
    workload_count: int
    covered_count: int
    eligible_count: int
    missing_baseline_ids: List[str]
    unusable_ids: List[str]
    secondary_s_net: Optional[float] = None
    secondary_coverage: Optional[str] = None


def _subset_estimates(covered: Sequence[WorkloadSequence], n: int) -> Dict[str, object]:
    b_total, t_total = total_costs(covered, n)
    eligible = [seq for seq in covered if seq.eligible]
    s_cond = None
    if eligible:
        s_cond = sum(
            baseline_cost(seq, n) / cumulative_cost(seq, n) for seq in eligible
        ) / len(eligible)
    p_eligible = b_total and (
        sum(seq.q * baseline_cost(seq, n) for seq in eligible) / b_total
    )
    smax_eligible = None
    if p_eligible is not None and 0.0 <= p_eligible < 1.0:
        smax_eligible = 1.0 / (1.0 - p_eligible)
    return {
        "s_net": b_total / t_total,
        "s_cond": s_cond,
        "p_eligible": p_eligible,
        "smax_eligible": smax_eligible,
        "eligible_count": len(eligible),
    }


def aggregate(sequences: Sequence[WorkloadSequence], n: int) -> AggregateResult:
    """Primary whole-population net aggregate, or INCOMPLETE with a subset."""
    if n not in REPETITIONS:
        raise AccountingError("repetition count %r is not registered" % (n,))
    if not sequences:
        raise AccountingError("empty population")

    missing_baseline = [s.spec_id for s in sequences if s.baseline_native_s is None]
    unusable = [s.spec_id for s in sequences if not _usable(s, n)]
    covered = [s for s in sequences if _usable(s, n)]
    complete = not missing_baseline and not unusable

    if complete:
        est = _subset_estimates(covered, n)
        return AggregateResult(
            n=n,
            primary_status="COMPLETE",
            s_net=est["s_net"],
            s_cond=est["s_cond"],
            p_eligible=est["p_eligible"],
            smax_eligible=est["smax_eligible"],
            workload_count=len(sequences),
            covered_count=len(covered),
            eligible_count=est["eligible_count"],
            missing_baseline_ids=[],
            unusable_ids=[],
        )

    secondary = _subset_estimates(covered, n) if covered else None
    return AggregateResult(
        n=n,
        primary_status="INCOMPLETE",
        s_net=None,
        s_cond=None,
        p_eligible=None,
        smax_eligible=None,
        workload_count=len(sequences),
        covered_count=len(covered),
        eligible_count=sum(1 for seq in covered if seq.eligible),
        missing_baseline_ids=missing_baseline,
        unusable_ids=unusable,
        secondary_s_net=secondary["s_net"] if secondary else None,
        secondary_coverage=(
            "%d of %d workloads measured" % (len(covered), len(sequences))
            if secondary
            else "0 of %d workloads measured" % len(sequences)
        ),
    )


def smax_guard(total_current_s: float, removable_guard_s: float) -> float:
    """Smax,guard = T_current / (T_current - G), measured G only."""
    if total_current_s <= 0:
        raise AccountingError("total current cost must be positive")
    if removable_guard_s < 0 or removable_guard_s >= total_current_s:
        raise AccountingError("removable guard cost must satisfy 0 <= G < T_current")
    return total_current_s / (total_current_s - removable_guard_s)


@dataclass
class BreakEvenResult:
    value: Optional[int]
    status: str
    s_net_by_n: Dict[int, float]


def break_even(sequences: Sequence[WorkloadSequence]) -> BreakEvenResult:
    """Smallest registered N with S_net(N) >= 1.0, from cumulative costs."""
    by_n: Dict[int, float] = {}
    for n in REPETITIONS:
        result = aggregate(sequences, n)
        if result.primary_status != "COMPLETE":
            raise AccountingError(
                "break-even requires complete coverage; %d of %d measured at N=%d"
                % (result.covered_count, result.workload_count, n)
            )
        assert result.s_net is not None
        by_n[n] = result.s_net
        if result.s_net >= 1.0:
            return BreakEvenResult(value=n, status="OBSERVED", s_net_by_n=by_n)
    return BreakEvenResult(value=None, status=NOT_OBSERVED, s_net_by_n=by_n)


@dataclass
class ExtrapolatedBreakEven:
    value: Optional[float]
    label: str
    method: str
    justification: str


def extrapolated_break_even(
    measured: Dict[int, Tuple[float, float]], justification: str
) -> ExtrapolatedBreakEven:
    """A labelled extrapolation. Never reported as an observed break-even.

    `measured` maps N -> (B_total, T_total) from cumulative measurements.
    A linear fit T(N) = a + b*N and B(N) = c*N is used; the result is valid
    only when c > b. The justification must be non-empty and is stored.
    """
    if not justification or not justification.strip():
        raise AccountingError("an extrapolation requires a written justification")
    points = sorted(measured.items())
    if len(points) < 2:
        raise AccountingError("extrapolation needs at least two measured N")
    ns = [float(n) for n, _ in points]
    ts = [float(t) for _, (_, t) in points]
    cs = [float(b) / float(n) for n, (b, _) in points]
    if any(abs(c - cs[0]) > 1e-6 * max(1.0, abs(cs[0])) for c in cs):
        raise AccountingError("baseline cost is not linear in N; no extrapolation")
    c = cs[0]
    mean_n = sum(ns) / len(ns)
    mean_t = sum(ts) / len(ts)
    denom = sum((n - mean_n) ** 2 for n in ns)
    if denom == 0:
        raise AccountingError("no spread in N; no extrapolation")
    b = sum((n - mean_n) * (t - mean_t) for n, t in zip(ns, ts)) / denom
    a = mean_t - b * mean_n
    if c <= b:
        return ExtrapolatedBreakEven(
            value=None,
            label="EXTRAPOLATED",
            method="linear fit T(N)=a+b*N, B(N)=c*N; c<=b so no crossing",
            justification=justification,
        )
    value = a / (c - b)
    if value <= max(REPETITIONS):
        return ExtrapolatedBreakEven(
            value=None,
            label="EXTRAPOLATED",
            method="fit crossing at or below 100 was not observed; not extrapolated",
            justification=justification,
        )
    return ExtrapolatedBreakEven(
        value=value,
        label="EXTRAPOLATED",
        method="linear fit T(N)=a+b*N, B(N)=c*N; crossing a/(c-b)",
        justification=justification,
    )
