"""Independent evidence verifier for TJ-E001 revision 1.3.0 (E001-B8).

The verifier reads raw JSONL records and reconstructs every total with its own
code. It does not call ``accounting``. It checks, independently:

* the record schema, integer nanosecond fields and finite values;
* exact registered coverage: no missing workload, no duplicate coordinate, no
  unregistered workload and the registered number of trials;
* the registered contract of every workload and the expected fixture digest;
* oracle status, permission metadata and reuse consistency;
* trial-level totals and a paired bootstrap interval;
* the guard-cost total and ceiling;
* the decision state from reconstructed evidence.

Any discrepancy fails verification. Nothing is repaired or regenerated.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .decision import Evidence
from .model import (CONTRACTS, OUTCOMES, PERMISSION_KEYS, PRODUCTION_COMPONENTS,
                    REPETITIONS, TRIALS)
from .registry import Population

RESAMPLES = 10000
SEED = 20261209
LEVEL = 0.95
SCHEMA = 1


class VerificationError(ValueError):
    """The evidence cannot be verified."""


@dataclass(frozen=True)
class VerificationReport:
    ok: bool
    problems: Tuple[str, ...]
    coverage_complete: bool
    evidence: Optional[Evidence]
    totals: Mapping[str, float] = field(default_factory=dict)

    def require_ok(self) -> None:
        if not self.ok:
            raise VerificationError("; ".join(self.problems))


def _finite_int(value, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise VerificationError("%s must be an integer nanosecond count" % name)
    if value < minimum:
        raise VerificationError("%s is below %d" % (name, minimum))
    return value


def load_records(path) -> List[dict]:
    records = []
    for number, line in enumerate(Path(path).read_text().splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(
                line,
                parse_constant=lambda value: (_ for _ in ()).throw(
                    VerificationError("nonfinite JSON value %r on line %d" % (value, number))),
            )
        except json.JSONDecodeError as error:
            raise VerificationError("line %d is not JSON: %s" % (number, error)) from error
        if not isinstance(payload, dict):
            raise VerificationError("line %d is not an object" % number)
        records.append(payload)
    return records


def _check_invocation(record: dict, arm: str, problems: List[str]) -> None:
    label = "%s/%s/%s/n=%s/t=%s/i=%s" % (
        record.get("workload_id"), arm, record.get("contract"),
        record.get("n"), record.get("trial"), record.get("index"))
    if record.get("arm") != arm:
        problems.append("%s: arm field does not match its bucket" % label)
    if record.get("contract") not in CONTRACTS:
        problems.append("%s: unregistered contract" % label)
    if record.get("n") not in REPETITIONS:
        problems.append("%s: unregistered repetition count" % label)
    for name in ("t_ns", "a_ns", "guard_cost_ns", "experiment_cost_ns"):
        try:
            _finite_int(record.get(name), name)
        except VerificationError as error:
            problems.append("%s: %s" % (label, error))
    if record.get("oracle") not in ("PASS", "FAIL", "UNRESOLVED"):
        problems.append("%s: unregistered oracle state" % label)
    metadata = record.get("permission_metadata")
    if not isinstance(metadata, dict) or set(metadata) != set(PERMISSION_KEYS):
        problems.append("%s: required permission metadata is missing" % label)
    for name in ("fixture_sha256", "environment_sha256"):
        value = record.get(name)
        if not isinstance(value, str) or len(value) != 64:
            problems.append("%s: %s is not a SHA-256 digest" % (label, name))
    if arm in ("native", "fresh"):
        if record.get("outcome") != "native_reference":
            problems.append("%s: baseline arm has a non-baseline outcome" % label)
        return
    if record.get("outcome") not in OUTCOMES:
        problems.append("%s: unknown engine outcome %r" % (label, record.get("outcome")))
    components = record.get("components_ns")
    if not isinstance(components, dict) or set(components) != set(PRODUCTION_COMPONENTS):
        problems.append("%s: incomplete production component capture" % label)
        components = components if isinstance(components, dict) else {}
    total = 0
    for name, value in components.items():
        try:
            total += _finite_int(value, "component %s" % name)
        except VerificationError as error:
            problems.append("%s: %s" % (label, error))
    try:
        measured = _finite_int(record.get("t_ns"), "t_ns")
        if total > measured:
            problems.append("%s: components exceed the measured total" % label)
    except VerificationError:
        pass
    if record.get("reused") and record.get("oracle") != "PASS":
        problems.append("%s: reuse claim with a non-passing oracle" % label)
    if record.get("outcome") == "guard_miss" and "fallback" not in components:
        problems.append("%s: guard miss has no fallback observation" % label)
    if record.get("outcome") == "incorrect_hit" and record.get("oracle") != "FAIL":
        problems.append("%s: incorrect hit without a failing oracle" % label)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    position = (len(ordered) - 1) * fraction
    lower, upper = int(math.floor(position)), int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _interval(values: Sequence[float]) -> Tuple[float, float]:
    rng = random.Random(SEED)
    samples = []
    for _ in range(RESAMPLES):
        total = 0.0
        for _ in range(len(values)):
            total += values[rng.randrange(len(values))]
        samples.append(total / len(values))
    samples.sort()
    tail = (1 - LEVEL) / 2
    return _percentile(samples, tail), _percentile(samples, 1 - tail)


def verify(records: Sequence[dict], population: Population, *, scope: str = "full",
           n: int = 10, expected_trials: int = TRIALS) -> VerificationReport:
    problems: List[str] = []
    expected = set(population.scope_ids(scope))
    per_trial: Dict[Tuple[str, int], dict] = {}
    contracts: Dict[str, str] = {}
    fixture_digests: Dict[str, str] = {}
    coordinates: Dict[Tuple[str, int, int], int] = {}

    for record in records:
        if record.get("n") != n:
            continue
        workload = record.get("workload_id")
        if not isinstance(workload, str) or workload not in population.ids:
            problems.append("unregistered workload: %r" % (workload,))
            continue
        if workload not in expected:
            problems.append("%s: workload is outside the %s scope" % (workload, scope))
            continue
        trial = record.get("trial")
        if not isinstance(trial, int) or isinstance(trial, bool):
            problems.append("%s: trial is not an integer" % workload)
            continue
        coordinate = (workload, n, trial)
        if coordinate in coordinates:
            problems.append("%s: duplicate trial coordinate n=%d t=%d" % (workload, n, trial))
            continue
        coordinates[coordinate] = 1
        if trial < 0 or trial >= expected_trials:
            problems.append("%s: unregistered trial %d" % (workload, trial))
            continue
        key = (workload, trial)
        if key in per_trial:
            problems.append("%s: duplicate (workload, trial) record" % workload)
            continue
        per_trial[key] = record
        contract = record.get("contract")
        if contract != population.contract_of(workload):
            problems.append("%s: contract %r != registered %r"
                            % (workload, contract, population.contract_of(workload)))
        contracts.setdefault(workload, contract)
        fixture = record.get("fixture_sha256")
        try:
            expected_digest = population.fixture_digest(workload)
        except Exception as error:  # noqa: BLE001 - reported, not hidden
            problems.append("%s: fixture digest cannot be derived: %s" % (workload, error))
            expected_digest = None
        if expected_digest is not None and fixture != expected_digest:
            problems.append("%s: fixture digest does not match the frozen manifest" % workload)
        fixture_digests.setdefault(workload, fixture or "")

        for arm in ("native", "fresh", "tracejit"):
            arm_records = record.get(arm)
            if not isinstance(arm_records, list) or len(arm_records) != n:
                problems.append("%s: %s arm does not contain %d invocations" % (workload, arm, n))
                continue
            for index, invocation in enumerate(arm_records):
                if not isinstance(invocation, dict):
                    problems.append("%s: %s arm item is not an object" % (workload, arm))
                    continue
                if invocation.get("index") != index:
                    problems.append("%s: %s arm indices are not consecutive" % (workload, arm))
                _check_invocation(invocation, arm, problems)

    missing_ids = sorted(expected - {workload for workload, _ in per_trial})
    if missing_ids:
        problems.append("missing workload(s): %s" % ", ".join(missing_ids))
    missing_coordinates = []
    for workload in sorted(expected):
        for trial in range(expected_trials):
            if (workload, trial) not in per_trial:
                missing_coordinates.append("%s t=%d" % (workload, trial))
    if missing_coordinates:
        problems.append("missing independent trial(s): %s" % ", ".join(missing_coordinates[:20]))
    trial_counts = {len({t for (w, t) in per_trial if w == workload}) for workload in expected}
    if trial_counts != {expected_trials}:
        problems.append("trial counts are not exactly %d for every workload" % expected_trials)

    s_net_values: List[float] = []
    guard_cost = 0
    controlled_total = 0
    contract_totals: Dict[str, Tuple[int, int]] = {}
    if not problems:
        for trial in range(expected_trials):
            baseline_total = 0
            trial_controlled = 0
            for workload in sorted(expected):
                record = per_trial[(workload, trial)]
                baseline_total += _finite_int(record.get("native_setup_ns"), "native_setup_ns")
                trial_controlled += _finite_int(record.get("tracejit_setup_ns"), "tracejit_setup_ns")
                for invocation in record["native"]:
                    baseline_total += _finite_int(invocation.get("t_ns"), "t_ns")
                    if invocation.get("outcome") != "native_reference":
                        problems.append("%s: native baseline record is not a native reference" % workload)
                for invocation in record["tracejit"]:
                    trial_controlled += _finite_int(invocation.get("t_ns"), "t_ns")
                    guard_cost += _finite_int(invocation.get("guard_cost_ns"), "guard_cost_ns")
                    if invocation.get("outcome") in ("incorrect_hit", "harness_failure",
                                                     "missing_tool"):
                        problems.append("%s: sequence contains a blocking outcome" % workload)
                    if invocation.get("oracle") == "UNRESOLVED":
                        problems.append("%s: unresolved oracle observation" % workload)
                if trial_controlled <= 0 or baseline_total <= 0:
                    problems.append("trial %d has a non-positive total" % trial)
                    break
            if trial_controlled <= 0 or baseline_total <= 0:
                break
            s_net_values.append(baseline_total / trial_controlled)
            controlled_total += trial_controlled

    if problems:
        return VerificationReport(False, tuple(problems), False, None,
                                  {"trials": float(len(s_net_values))})

    median = _median(s_net_values)
    lower, upper = _interval(s_net_values)
    lower, upper = min(lower, median), max(upper, median)
    smax = None
    if 0 < guard_cost < controlled_total:
        smax = controlled_total / (controlled_total - guard_cost)
    contract_strata_complete = all(
        contracts.get(workload) == population.contract_of(workload) for workload in expected)
    evidence = Evidence(
        provenance="raw-records",
        trials=len(s_net_values),
        n=n,
        coverage_complete=True,
        incorrect_hits=(),
        unresolved=(),
        unusable=(),
        pilot_gate_failures=(),
        s_net=median,
        s_net_lower=lower,
        s_net_upper=upper,
        smax_guard=smax,
        workload_count=len(expected),
        contract_strata_complete=contract_strata_complete,
    )
    return VerificationReport(
        ok=True,
        problems=(),
        coverage_complete=True,
        evidence=evidence,
        totals={
            "s_net": median,
            "s_net_lower": lower,
            "s_net_upper": upper,
            "smax_guard": smax if smax is not None else float("nan"),
            "guard_cost_ns": float(guard_cost),
            "controlled_total_ns": float(controlled_total),
            "trials": float(len(s_net_values)),
        },
    )


def verify_file(path, population: Population, *, scope: str = "full", n: int = 10) -> VerificationReport:
    return verify(load_records(path), population, scope=scope, n=n)
