"""Frozen complete reporting estimand for TJ-E001 revision 1.3.3.

Review item E001-B12.3. Every reported quantity is reconstructed at one
declared aggregation level and then combined at the same level:

* eligibility is execution-time weighted inside one independent trial;
* the population speedup is the median over trials of one ratio per trial;
* conditional speedup is the registered arithmetic mean over eligible
  workloads inside one trial, then the median over trials;
* guard headroom is computed from one trial's measured totals and then taken as
  the median over trials;
* per-contract and per-family aggregates use one ratio per stratum and trial,
  then the median over trials;
* first and sustained break-even need a complete estimate at every registered
  N. A single-N verification reports them as not available, never as estimated.

A ratio at one level is never divided by a total at another level. The formulas
and thresholds are the registered ones; this module only fixes the reporting
level.
"""

from __future__ import annotations

import math
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

REPETITIONS: Tuple[int, ...] = (1, 2, 5, 10, 100)
REPORTING_LEVELS = {
    "population_speedup": "median over trials of sum_i B_i / sum_i T_i inside one trial",
    "eligibility": "execution-time-weighted inside one trial, median over trials",
    "conditional_speedup": "arithmetic mean over eligible i inside one trial, median over trials",
    "guard_headroom": "per-trial T / (T - G), median over trials; zero G gives 1.0",
    "contract_aggregate": "per-trial sum within contract, ratio, median over trials",
    "family_aggregate": "per-trial sum within family, ratio, median over trials",
    "break_even": "requires a complete estimate at every registered N; never mixed with one N",
}


def median(values: Sequence[float]) -> Optional[float]:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def _ratio(baseline: int, controlled: int) -> Optional[float]:
    if baseline <= 0 or controlled <= 0:
        return None
    return baseline / controlled


def trial_row(*, baseline_total: int, controlled_total: int,
              eligible_baseline: int, guard_total: int,
              conditional: Sequence[float],
              strata: Mapping[str, Tuple[int, int]],
              guard_measured: bool) -> dict:
    """One independent trial, all quantities computed inside it.

    ``guard_measured`` has no default: a missing guard measurement can never be
    read as a measured zero guard cost. An unmeasured guard cost is reported as
    ``None`` and is never aggregated as zero.
    """
    if not isinstance(guard_measured, bool):
        raise TypeError("guard_measured must be an explicit boolean")
    if not guard_measured:
        smax_guard = None
        measured_guard_total = None
    elif guard_total == 0:
        smax_guard = 1.0
        measured_guard_total = guard_total
    else:
        smax_guard = (controlled_total / (controlled_total - guard_total)
                      if 0 < guard_total < controlled_total else None)
        measured_guard_total = guard_total
    return {
        "s_net": _ratio(baseline_total, controlled_total),
        "p_eligible": (eligible_baseline / baseline_total
                       if baseline_total > 0 else None),
        "s_cond": (sum(conditional) / len(conditional) if conditional else None),
        "smax_guard": smax_guard,
        "guard_measured": bool(guard_measured),
        "guard_total": measured_guard_total,
        "baseline_total": baseline_total,
        "controlled_total": controlled_total,
        "strata": {name: _ratio(baseline, controlled)
                   for name, (baseline, controlled) in strata.items()},
    }


def aggregate(rows: Sequence[Mapping], *, strata_names: Iterable[str]) -> dict:
    """Combine trial rows at their own level. Missing rows are not filled."""
    names = tuple(strata_names)
    s_net = [row["s_net"] for row in rows if row["s_net"] is not None]
    p_values = [row["p_eligible"] for row in rows if row["p_eligible"] is not None]
    s_cond = [row["s_cond"] for row in rows if row["s_cond"] is not None]
    guard_complete = bool(rows) and all(
        row.get("guard_measured") is True and row.get("guard_total") is not None
        for row in rows)
    smax = ([row["smax_guard"] for row in rows if row["smax_guard"] is not None]
            if guard_complete else [])
    p_eligible = median(p_values)
    strata = {}
    for name in names:
        values = [row["strata"][name] for row in rows
                  if row["strata"].get(name) is not None]
        strata[name] = median(values)
    eligibility_series = tuple(p_values)
    return {
        "s_net_by_trial": tuple(s_net),
        "s_net": median(s_net),
        "p_eligible_by_trial": eligibility_series,
        "p_eligible": p_eligible,
        "eligibility_changed_between_trials": len(set(round(value, 12)
                                                     for value in p_values)) > 1,
        "s_cond_by_trial": tuple(s_cond),
        "s_cond": median(s_cond),
        "smax_guard_by_trial": tuple(smax),
        "smax_guard": median(smax) if smax else None,
        "guard_complete": guard_complete,
        "smax_eligible": (1.0 if p_eligible == 0.0
                          else (1.0 / (1.0 - p_eligible)
                                if p_eligible is not None and p_eligible < 1.0
                                else "UNBOUNDED"
                                if p_eligible == 1.0 else None)),
        "smax_eligible_status": ("UNBOUNDED" if p_eligible == 1.0
                                 else "MEASURED" if p_eligible is not None
                                 else "UNAVAILABLE"),
        "guard_cost_by_trial": tuple(
            (row["guard_total"]
             if row.get("guard_measured") is True
             and row.get("guard_total") is not None else None)
            for row in rows),
        "guard_cost": (median([row["guard_total"] for row in rows])
                       if guard_complete else None),
        "strata": strata,
        "strata_names": names,
        "trials": len(rows),
    }


def break_even(estimates: Mapping[int, Mapping]) -> dict:
    """Sustained break-even from complete estimates at every registered N."""
    by_n = {}
    for n in REPETITIONS:
        estimate = estimates.get(n)
        if not estimate or not estimate.get("complete") or estimate.get("s_net") is None:
            return {"status": "NOT AVAILABLE AT THIS AGGREGATION LEVEL",
                    "value": None, "first": None,
                    "reason": "a complete estimate at every registered N is required"}
        by_n[n] = float(estimate["s_net"])
    first = next((n for n in REPETITIONS if by_n[n] >= 1.0), None)
    sustained = None
    for candidate in REPETITIONS:
        if all(by_n[n] >= 1.0 for n in REPETITIONS if n >= candidate):
            sustained = candidate
            break
    if sustained is not None:
        status = "OBSERVED"
    elif first is not None:
        status = "NOT SUSTAINED"
    else:
        status = "NOT OBSERVED"
    return {"status": status, "value": sustained, "first": first,
            "s_net_by_n": dict(by_n)}
