"""Cumulative end-to-end cost accounting for TJ-E001 revision 1.3.1.

Review items E001-B3 and E001-B12:

* Every total is computed from raw invocation records. There is no scalar
  native baseline and no modelled invocation. Sequence setup is the separately
  measured ``A_i``; the first invocation carries only its own ``t_ns``.
* The replicate unit is the independently initialised paired trial. The
  reported estimate is the **median** over trials. Its 95% percentile interval
  comes from a paired bootstrap that resamples trials and recomputes the median
  on every resample. An interval is never widened to contain the point
  estimate.
* Eligibility-weighted quantities are computed within one trial and then
  combined across trials. A baseline from one trial is never paired with a
  total from another trial.
* Missing or duplicate trials make the estimate incomplete. Nothing is filled
  in or imputed.

T_i(N) = A_i + sum t_i,k for the tracejit arm.
B_i(N) = A_i + sum t_i,k for the strict-native arm.
S_net(N) = sum_i q_i * B_i(N) / sum_i q_i * T_i(N), q_i = 1.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .model import REPETITIONS, TRIALS

NOT_OBSERVED = "NOT OBSERVED THROUGH 100"
NOT_SUSTAINED = "NOT SUSTAINED THROUGH 100"
OBSERVED = "OBSERVED"
BOOTSTRAP_RESAMPLES = 10000
BOOTSTRAP_SEED = 20261209
INTERVAL_LEVEL = 0.95


class AccountingError(ValueError):
    """The records violate a frozen accounting rule."""


@dataclass(frozen=True)
class Estimate:
    n: int
    complete: bool
    problems: Tuple[str, ...]
    trials: int
    s_net: Optional[float]
    s_net_lower: Optional[float]
    s_net_upper: Optional[float]
    s_net_by_trial: Tuple[float, ...]
    s_cond: Optional[float]
    p_eligible: Optional[float]
    smax_eligible: Optional[float]
    workload_count: int
    eligible_count: int
    baseline_total_ns: Optional[int] = None
    controlled_total_ns: Optional[int] = None
    guard_cost_ns: int = 0

    @property
    def interval(self) -> Optional[Tuple[float, float]]:
        if self.s_net_lower is None or self.s_net_upper is None:
            return None
        return (self.s_net_lower, self.s_net_upper)


def median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    count = len(ordered)
    if count == 0:
        raise AccountingError("median of an empty sample")
    middle = count // 2
    if count % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def percentile(sorted_values: Sequence[float], fraction: float) -> float:
    if not sorted_values:
        raise AccountingError("percentile of an empty sample")
    if not 0.0 <= fraction <= 1.0:
        raise AccountingError("fraction must be in [0, 1]")
    position = (len(sorted_values) - 1) * fraction
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return sorted_values[lower]
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def bootstrap_interval(values: Sequence[float], *, resamples: int = BOOTSTRAP_RESAMPLES,
                       seed: int = BOOTSTRAP_SEED,
                       level: float = INTERVAL_LEVEL) -> Tuple[float, float]:
    """Paired bootstrap over trials that resamples the registered median.

    Every resample recomputes the median of the resampled trial-level values.
    The returned bounds are the percentile bounds of that distribution. They are
    not adjusted towards the observed median afterwards.
    """
    if len(values) < 2:
        raise AccountingError("an interval needs at least two independent trials")
    if resamples <= 0:
        raise AccountingError("resamples must be positive")
    rng = random.Random(seed)
    count = len(values)
    samples = []
    for _ in range(resamples):
        draw = sorted(values[rng.randrange(count)] for _ in range(count))
        samples.append(median(draw))
    samples.sort()
    tail = (1.0 - level) / 2.0
    return percentile(samples, tail), percentile(samples, 1.0 - tail)


def guard_ceiling(total_current_ns: int, removable_guard_ns: int) -> float:
    """Smax,guard = T_current / (T_current - G) from measured values only.

    Zero measured guard cost gives exactly 1.00, not an undefined ceiling.
    """
    if total_current_ns <= 0:
        raise AccountingError("total current cost must be positive")
    if removable_guard_ns < 0 or removable_guard_ns >= total_current_ns:
        raise AccountingError("G must satisfy 0 <= G < T_current")
    if removable_guard_ns == 0:
        return 1.0
    return total_current_ns / (total_current_ns - removable_guard_ns)


def smax_guard(total_current_ns: int, removable_guard_ns: int) -> float:
    return guard_ceiling(total_current_ns, removable_guard_ns)


def _index(records: Sequence, n: int) -> Dict[Tuple[str, int], object]:
    grouped: Dict[Tuple[str, int], object] = {}
    problems: List[str] = []
    for record in records:
        if record.n != n:
            continue
        key = (record.workload_id, record.trial)
        if key in grouped:
            problems.append("duplicate trial record %s n=%d trial=%d" % (key[0], n, key[1]))
        grouped[key] = record
    if problems:
        raise AccountingError("; ".join(problems))
    return grouped


def _values_complete(grouped: Mapping[Tuple[str, int], object], n: int,
                     expected_trials: int) -> Tuple[List[str], List[str]]:
    ids = sorted({spec_id for spec_id, _ in grouped})
    problems: List[str] = []
    for spec_id in ids:
        trials = {trial for (record_id, trial) in grouped if record_id == spec_id}
        missing = set(range(expected_trials)) - trials
        extra = trials - set(range(expected_trials))
        if missing:
            problems.append("%s: missing trials %s" % (spec_id, sorted(missing)))
        if extra:
            problems.append("%s: unregistered trials %s" % (spec_id, sorted(extra)))
    return ids, problems


def estimate(records: Sequence, n: int, *,
             expected_trials: int = TRIALS) -> Estimate:
    """Trial-level population estimate at one registered repetition count."""
    if n not in REPETITIONS:
        raise AccountingError("unregistered repetition count: %r" % (n,))
    grouped = _index(records, n)
    if not grouped:
        return Estimate(n, False, ("no records at N=%d" % n,), 0, None, None, None,
                        (), None, None, None, 0, 0)
    ids, problems = _values_complete(grouped, n, expected_trials)
    if problems:
        return Estimate(n, False, tuple(problems), 0, None, None, None, (), None,
                        None, None, len(ids), 0)

    per_trial: List[Dict[str, float]] = []
    for trial in range(expected_trials):
        baseline_total = 0
        controlled_total = 0
        eligible_baseline = 0
        s_cond_values: List[float] = []
        eligible_count = 0
        guard_cost = 0
        for spec_id in ids:
            record = grouped[(spec_id, trial)]
            if not record.clean:
                problems.append("%s: unusable outcome at trial %d" % (spec_id, trial))
            baseline = record.baseline_cost_ns
            controlled = record.controlled_cost_ns
            if controlled <= 0:
                problems.append("%s: non-positive controlled cost at trial %d"
                                % (spec_id, trial))
            baseline_total += baseline
            controlled_total += controlled
            eligible = record.tracejit[0].eligible
            if eligible is None:
                problems.append("%s: eligibility is not recorded" % spec_id)
                eligible = False
            if eligible:
                eligible_count += 1
                eligible_baseline += baseline
                s_cond_values.append(baseline / controlled)
            guard_cost += sum(item.guard_cost_ns for item in record.tracejit)
        if controlled_total <= 0:
            problems.append("trial %d has no positive controlled cost" % trial)
            continue
        per_trial.append({
            "s_net": baseline_total / controlled_total,
            "baseline_total": float(baseline_total),
            "controlled_total": float(controlled_total),
            "eligible_count": float(eligible_count),
            "guard_cost": float(guard_cost),
            "s_cond": (sum(s_cond_values) / len(s_cond_values)
                       if s_cond_values else None),
            "p_eligible": eligible_baseline / baseline_total if baseline_total else None,
        })
    if problems:
        return Estimate(n, False, tuple(problems), 0, None, None, None, (), None,
                        None, None, len(ids), 0)

    s_net_values = [item["s_net"] for item in per_trial]
    lower, upper = bootstrap_interval(s_net_values)
    point = median(s_net_values)
    baseline_total = int(median([item["baseline_total"] for item in per_trial]))
    controlled_total = int(median([item["controlled_total"] for item in per_trial]))
    eligible_count = int(median([item["eligible_count"] for item in per_trial]))
    guard_cost = int(median([item["guard_cost"] for item in per_trial]))
    cond_values = [item["s_cond"] for item in per_trial if item["s_cond"] is not None]
    s_cond = median(cond_values) if cond_values else None
    p_values = [item["p_eligible"] for item in per_trial if item["p_eligible"] is not None]
    p_eligible = median(p_values) if p_values else None
    smax_eligible = None
    if p_eligible == 1.0:
        # An unbounded idealised ceiling is a result, not a missing value.
        smax_eligible = "UNBOUNDED"
    elif p_eligible is not None and 0.0 <= p_eligible < 1.0:
        smax_eligible = 1.0 if p_eligible == 0.0 else 1.0 / (1.0 - p_eligible)
    return Estimate(
        n=n,
        complete=True,
        problems=(),
        trials=expected_trials,
        s_net=point,
        s_net_lower=lower,
        s_net_upper=upper,
        s_net_by_trial=tuple(s_net_values),
        s_cond=s_cond,
        p_eligible=p_eligible,
        smax_eligible=smax_eligible,
        workload_count=len(ids),
        eligible_count=eligible_count,
        baseline_total_ns=baseline_total,
        controlled_total_ns=controlled_total,
        guard_cost_ns=guard_cost,
    )


@dataclass(frozen=True)
class BreakEvenResult:
    """Sustained observed break-even, never the first local crossing."""

    value: Optional[int]
    status: str
    s_net_by_n: Mapping[int, float]
    first_passing: Optional[int] = None

    @property
    def sustained_from(self) -> Optional[int]:
        return self.value


def break_even(estimates: Mapping[int, Estimate]) -> BreakEvenResult:
    """Sustained break-even from complete estimates at every registered N.

    A break-even is *observed* only when S_net(N) >= 1.0 at every registered N
    from the reported value upward. A crossing that is later reversed is
    reported as NOT SUSTAINED, never as an observed break-even.
    """
    by_n: Dict[int, float] = {}
    for n in REPETITIONS:
        if n not in estimates:
            raise AccountingError("no estimate at N=%d" % n)
        result = estimates[n]
        if not result.complete:
            raise AccountingError("break-even requires complete coverage at N=%d" % n)
        if result.s_net is None:
            raise AccountingError("break-even requires a measured S_net at N=%d" % n)
        by_n[n] = result.s_net

    first_passing = next((n for n in REPETITIONS if by_n[n] >= 1.0), None)
    sustained = None
    for candidate in REPETITIONS:
        if all(by_n[n] >= 1.0 for n in REPETITIONS if n >= candidate):
            sustained = candidate
            break
    if sustained is not None:
        status = OBSERVED
    elif first_passing is not None:
        status = NOT_SUSTAINED
    else:
        status = NOT_OBSERVED
    return BreakEvenResult(value=sustained, status=status, s_net_by_n=by_n,
                           first_passing=first_passing)


@dataclass(frozen=True)
class ExtrapolatedBreakEven:
    value: Optional[float]
    label: str
    method: str
    justification: str


def extrapolated_break_even(
    measured: Mapping[int, Tuple[float, float]], justification: str
) -> ExtrapolatedBreakEven:
    """A labelled extrapolation. Never reported as an observed break-even."""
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
        return ExtrapolatedBreakEven(None, "EXTRAPOLATED",
                                     "linear fit T(N)=a+b*N, B(N)=c*N; c<=b so no crossing",
                                     justification)
    value = a / (c - b)
    if value <= max(REPETITIONS):
        return ExtrapolatedBreakEven(
            None, "EXTRAPOLATED",
            "fit crossing at or below 100 was not observed; not extrapolated", justification)
    return ExtrapolatedBreakEven(value, "EXTRAPOLATED",
                                 "linear fit T(N)=a+b*N, B(N)=c*N; crossing a/(c-b)",
                                 justification)
