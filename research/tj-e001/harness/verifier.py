"""Independent evidence verifier for TJ-E001 revision 1.3.1 (E001-B10).

The verifier reads raw JSONL records and reconstructs every quantity with its
own code. It does not import ``accounting`` and it does not trust the runner's
claimed oracle state.

It checks, independently:

* the schema, integer nanosecond fields and finite values;
* exact registered coverage, with no missing workload, duplicate coordinate or
  unregistered workload;
* that every nested invocation belongs to its containing workload, contract,
  repetition count, trial and index;
* the delivered and reference observations, and recomputes PASS, FAIL or
  UNRESOLVED from their digests and pre-state digests;
* that the recorded oracle state, mismatches and reuse claim agree with the
  recomputed state;
* the actual production engine decision, its reuse and eligibility flags;
* the native and controlled environments, which must differ for a non-native
  contract;
* the production component capture and the guard-cost attribution rule;
* the registered controls and host-stability results;
* trial-level totals, the median statistic and its paired median bootstrap;
* a complete decision for the full study or a separate pilot gate.

Failed and incomplete trials are preserved under ``excluded`` with a reason.
They never contribute to an economic sample. Nothing is repaired.
"""

from __future__ import annotations

import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from .decision import (
    ControlObservation,
    Decision,
    DecisionError,
    Evidence,
    PILOT_REPETITIONS,
    PILOT_WORKLOADS,
    PilotEvidence,
    REQUIRED_CONTROLS,
    _issue_evidence,
    _issue_pilot,
    decide,
    decide_pilot,
)
from .model import (
    CONTRACTS,
    ENGINE_DECISION_KEYS,
    OBSERVATION_KEYS,
    OBSERVATION_SHA_KEYS,
    ORACLE_STATES,
    PRODUCTION_COMPONENTS,
    REPETITIONS,
    TRIALS,
    UNUSABLE_OUTCOMES,
    derived_oracle_state,
)
from .registry import Population

RESAMPLES = 10000
SEED = 20261209
LEVEL = 0.95
SCHEMA = 2
HOST_DRIFT_LIMIT = 0.10
FULL_N = 10


class VerificationError(ValueError):
    """The evidence cannot be verified."""


@dataclass(frozen=True)
class VerificationReport:
    ok: bool
    problems: Tuple[str, ...]
    coverage_complete: bool
    evidence: Optional[Evidence]
    decision: Optional[Decision]
    excluded: Tuple[str, ...]
    pilot_evidence: Optional[PilotEvidence] = None
    totals: Mapping[str, object] = field(default_factory=dict)

    def require_ok(self) -> None:
        if not self.ok:
            raise VerificationError("; ".join(self.problems))


def _finite_int(value, name: str, *, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise VerificationError("%s must be an integer nanosecond count" % name)
    if value < minimum:
        raise VerificationError("%s is below %d" % (name, minimum))
    return value


def _is_sha(value) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(
        character in "0123456789abcdef" for character in value)


def _median(values: Sequence[float]) -> float:
    ordered = sorted(values)
    if not ordered:
        raise VerificationError("median of an empty sample")
    middle = len(ordered) // 2
    return ordered[middle] if len(ordered) % 2 else (ordered[middle - 1] + ordered[middle]) / 2.0


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    position = (len(ordered) - 1) * fraction
    lower, upper = int(math.floor(position)), int(math.ceil(position))
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _median_interval(values: Sequence[float]) -> Tuple[float, float]:
    """Paired bootstrap of the median over trial-level replicates."""
    rng = random.Random(SEED)
    samples = []
    count = len(values)
    for _ in range(RESAMPLES):
        draw = sorted(values[rng.randrange(count)] for _ in range(count))
        samples.append(_median(draw))
    samples.sort()
    tail = (1 - LEVEL) / 2
    return _percentile(samples, tail), _percentile(samples, 1 - tail)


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


def _check_observation(value, name: str, problems: List[str]) -> bool:
    if not isinstance(value, dict):
        problems.append("%s is not an observation mapping" % name)
        return False
    if set(value) != set(OBSERVATION_KEYS):
        problems.append("%s does not contain exactly the registered observation fields"
                        % name)
        return False
    for key in OBSERVATION_SHA_KEYS:
        if not _is_sha(value[key]):
            problems.append("%s.%s is not a SHA-256 digest" % (name, key))
            return False
    if isinstance(value["exit_status"], bool) or not isinstance(value["exit_status"], int):
        problems.append("%s.exit_status is not an integer" % name)
        return False
    if isinstance(value["entry_count"], bool) or not isinstance(value["entry_count"], int) \
            or value["entry_count"] < 0:
        problems.append("%s.entry_count is not a non-negative integer" % name)
        return False
    return True


def _recompute_oracle(observation, reference, prestate, reference_prestate) -> str:
    try:
        return derived_oracle_state(observation, reference, prestate, reference_prestate)
    except Exception:  # noqa: BLE001 - an unusable observation is UNRESOLVED, not PASS
        return "UNRESOLVED"


def _check_engine_decision(value, *, reused, eligible, label: str,
                           problems: List[str]) -> None:
    if not isinstance(value, dict):
        problems.append("%s: engine decision is not a mapping" % label)
        return
    if set(value) != set(ENGINE_DECISION_KEYS):
        problems.append("%s: engine decision does not name the registered fields" % label)
        return
    kind = value["kind"]
    if kind not in ("executed", "reused"):
        problems.append("%s: unregistered engine kind %r" % (label, kind))
    if not isinstance(value["eligible_for_reuse"], bool):
        problems.append("%s: engine eligibility is not boolean" % label)
        return
    if value["eligible_for_reuse"] is not eligible:
        problems.append("%s: engine eligibility disagrees with the record" % label)
    if reused != (kind == "reused"):
        problems.append("%s: reuse flag disagrees with the engine kind" % label)


def _check_invocation(invocation, *, workload_id: str, contract: str, n: int, trial: int,
                      arm: str, index: int, problems: List[str],
                      flags: set) -> None:
    label = "%s/%s/%s/n=%d/t=%d/i=%d" % (workload_id, arm, contract, n, trial, index)
    if not isinstance(invocation, dict):
        problems.append("%s: invocation is not an object" % label)
        return
    for field_name, expected in (("workload_id", workload_id), ("contract", contract),
                                 ("n", n), ("trial", trial), ("arm", arm),
                                 ("index", index)):
        if invocation.get(field_name) != expected:
            problems.append("%s: invocation is bound to %s=%r, expected %r"
                            % (label, field_name, invocation.get(field_name), expected))
    try:
        _finite_int(invocation.get("t_ns"), "t_ns")
    except VerificationError as error:
        problems.append("%s: %s" % (label, error))
    if invocation.get("a_ns") != 0:
        problems.append("%s: sequence setup is charged to an invocation" % label)
    try:
        if _finite_int(invocation.get("retry"), "retry") > 1:
            problems.append("%s: more than one infrastructure re-attempt" % label)
    except VerificationError as error:
        problems.append("%s: %s" % (label, error))

    observation = invocation.get("observation")
    reference = invocation.get("reference_observation")
    observation_ok = _check_observation(observation, label + " observation", problems)
    reference_ok = _check_observation(reference, label + " reference", problems)
    prestate = invocation.get("prestate_sha256")
    reference_prestate = invocation.get("reference_prestate_sha256")
    if not _is_sha(prestate):
        problems.append("%s: pre-state digest is missing" % label)
        prestate = ""
    if not _is_sha(reference_prestate):
        problems.append("%s: reference pre-state digest is missing" % label)
        reference_prestate = ""

    recomputed = "UNRESOLVED"
    if observation_ok and reference_ok:
        recomputed = _recompute_oracle(observation, reference, prestate, reference_prestate)
    claimed = invocation.get("oracle")
    if claimed not in ORACLE_STATES:
        problems.append("%s: unregistered oracle state %r" % (label, claimed))
    elif claimed != recomputed:
        problems.append("%s: recorded oracle %r contradicts the recomputed %r"
                        % (label, claimed, recomputed))
    mismatches = invocation.get("oracle_mismatches")
    if not isinstance(mismatches, list):
        problems.append("%s: oracle mismatches are not a list" % label)
        mismatches = []
    if recomputed == "FAIL" and not mismatches:
        problems.append("%s: a failing observation has no listed mismatch" % label)
    if recomputed == "PASS" and mismatches:
        problems.append("%s: a passing observation carries mismatches" % label)
    if recomputed == "UNRESOLVED":
        flags.add("unresolved")

    outcome = invocation.get("outcome")
    reused = invocation.get("reused")
    eligible = invocation.get("eligible")
    if not isinstance(reused, bool):
        problems.append("%s: reuse flag is not boolean" % label)
        reused = False
    if arm in ("native", "fresh"):
        if outcome not in ("native_reference", "harness_failure"):
            problems.append("%s: baseline arm has outcome %r" % (label, outcome))
        if reused or eligible is not None:
            problems.append("%s: baseline arm records an engine decision" % label)
        if invocation.get("engine_decision"):
            problems.append("%s: baseline arm has an engine decision" % label)
        if invocation.get("components_ns"):
            problems.append("%s: baseline arm has engine components" % label)
        if outcome == "harness_failure":
            flags.add("unusable")
        return

    if outcome not in ("verified_reuse", "guard_miss", "conservative_refusal",
                       "ineligible_command", "missing_tool", "harness_failure",
                       "incorrect_hit"):
        problems.append("%s: unknown engine outcome %r" % (label, outcome))
    if outcome in ("harness_failure", "missing_tool"):
        flags.add("unusable")
        components = invocation.get("components_ns")
        if not isinstance(components, dict) or set(components) != set(PRODUCTION_COMPONENTS):
            problems.append("%s: incomplete production component capture" % label)
        elif any(not isinstance(value, int) or isinstance(value, bool) or value < 0
                 for value in components.values()):
            problems.append("%s: unusable component capture" % label)
        if invocation.get("engine_decision"):
            _check_engine_decision(invocation.get("engine_decision"), reused=reused,
                                   eligible=eligible, label=label, problems=problems)
        elif reused or eligible is not None:
            problems.append("%s: unusable record has a claim without a decision" % label)
        return
    if not isinstance(eligible, bool):
        problems.append("%s: engine eligibility is not boolean" % label)
        eligible = False
    components = invocation.get("components_ns")
    if not isinstance(components, dict) or set(components) != set(PRODUCTION_COMPONENTS):
        problems.append("%s: incomplete production component capture" % label)
        components = components if isinstance(components, dict) else {}
    component_total = 0
    for name in PRODUCTION_COMPONENTS:
        if name not in components:
            continue
        try:
            component_total += _finite_int(components[name], "component %s" % name)
        except VerificationError as error:
            problems.append("%s: %s" % (label, error))
    try:
        measured = _finite_int(invocation.get("t_ns"), "t_ns")
        if component_total > measured:
            problems.append("%s: components exceed the measured total" % label)
    except VerificationError:
        pass
    try:
        guard_cost = _finite_int(invocation.get("guard_cost_ns"), "guard_cost_ns")
        if guard_cost > _finite_int(components.get("guard_validation"), "guard_validation"):
            problems.append("%s: guard cost exceeds measured guard validation" % label)
    except VerificationError as error:
        problems.append("%s: %s" % (label, error))

    _check_engine_decision(invocation.get("engine_decision"), reused=reused,
                           eligible=eligible, label=label, problems=problems)

    if reused and outcome not in ("verified_reuse", "incorrect_hit"):
        problems.append("%s: reuse decision with outcome %r" % (label, outcome))
    if not reused and outcome in ("verified_reuse", "incorrect_hit"):
        problems.append("%s: reuse outcome without a reuse decision" % label)
    if outcome == "verified_reuse" and recomputed != "PASS":
        problems.append("%s: verified reuse with a %s observation" % (label, recomputed))
    if outcome == "incorrect_hit":
        flags.add("incorrect_hit")
        if recomputed != "FAIL":
            problems.append("%s: incorrect hit without a failing observation" % label)
    if outcome in UNUSABLE_OUTCOMES:
        flags.add("unusable")
    if outcome == "guard_miss" and "fallback" not in components:
        problems.append("%s: guard miss has no fallback observation" % label)
    if outcome == "ineligible_command" and eligible:
        problems.append("%s: ineligible command recorded as eligible" % label)


def _reconstruct_controls(controls, problems: List[str]):
    observations: List[ControlObservation] = []
    if controls is None:
        return observations, ["control results were not supplied"]
    seen = set()
    for item in controls:
        if not isinstance(item, Mapping):
            problems.append("control result is not an object")
            continue
        kind = item.get("kind")
        if kind not in REQUIRED_CONTROLS:
            problems.append("unregistered control kind %r" % (kind,))
            continue
        if kind in seen:
            problems.append("duplicate control result %r" % (kind,))
            continue
        seen.add(kind)
        try:
            observation = ControlObservation(
                kind=kind,
                name=item.get("name"),
                reused=item.get("reused"),
                ok=item.get("ok"),
                oracle=item.get("oracle", "UNRESOLVED"),
                reason=item.get("reason"),
            )
        except DecisionError as error:
            problems.append("control %s is not usable: %s" % (kind, error))
            continue
        observations.append(observation)
    missing = ["missing control %s" % kind for kind in REQUIRED_CONTROLS if kind not in seen]
    return observations, missing


def _reconstruct_host(host_stability, problems: List[str]):
    if not isinstance(host_stability, Mapping):
        return True, None, ["host stability results were not supplied"]
    stable = host_stability.get("stable")
    drift = host_stability.get("drift_ratio")
    samples = host_stability.get("samples")
    if not isinstance(stable, bool):
        problems.append("host stability flag is not boolean")
        return True, None, ["host stability result is malformed"]
    if isinstance(drift, bool) or not isinstance(drift, (int, float)) \
            or not math.isfinite(drift) or drift < 0:
        problems.append("host drift ratio is not a finite non-negative number")
        return stable, None, ["host stability result is malformed"]
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 2:
        problems.append("host stability needs at least two probe samples")
        return stable, float(drift), ["host stability result is malformed"]
    if drift > HOST_DRIFT_LIMIT and stable:
        problems.append("host drift %.6f exceeds %.2f but is recorded as stable"
                        % (drift, HOST_DRIFT_LIMIT))
    return stable, float(drift), []


def verify(records: Sequence[dict], population: Population, *, scope: str = "full",
           n: Optional[int] = None, expected_trials: int = TRIALS,
           controls=None, host_stability=None) -> VerificationReport:
    if scope not in ("pilot", "full"):
        raise VerificationError("unknown scope: %r" % (scope,))
    if n is None:
        n = PILOT_REPETITIONS if scope == "pilot" else FULL_N
    if scope == "pilot" and n != PILOT_REPETITIONS:
        raise VerificationError("the pilot gate is registered at N=%d" % PILOT_REPETITIONS)
    if n not in REPETITIONS:
        raise VerificationError("unregistered repetition count: %r" % (n,))

    expected_ids = tuple(sorted(population.scope_ids(scope)))
    expected = set(expected_ids)
    problems: List[str] = []
    excluded: List[str] = []
    per_trial: Dict[Tuple[str, int], dict] = {}
    blocked: Dict[Tuple[str, int], set] = {}

    for record in records:
        if not isinstance(record, dict):
            problems.append("record is not an object")
            continue
        record_n = record.get("n")
        if record_n != n:
            workload = record.get("workload_id")
            trial = record.get("trial")
            excluded.append("%s: record at N=%r is outside the verified N=%d sample"
                            % (workload, record_n, n))
            continue
        workload = record.get("workload_id")
        if not isinstance(workload, str) or workload not in population.ids:
            problems.append("unregistered workload: %r" % (workload,))
            continue
        if workload not in expected:
            problems.append("%s: workload is outside the %s scope" % (workload, scope))
            continue
        trial = record.get("trial")
        if isinstance(trial, bool) or not isinstance(trial, int):
            problems.append("%s: trial is not an integer" % workload)
            continue
        if trial < 0 or trial >= expected_trials:
            problems.append("%s: unregistered trial %d" % (workload, trial))
            continue
        key = (workload, trial)
        if key in per_trial:
            problems.append("%s: duplicate trial coordinate n=%d t=%d"
                            % (workload, n, trial))
            continue
        per_trial[key] = record

        label = "%s/n=%d/t=%d" % (workload, n, trial)
        contract = record.get("contract")
        if contract not in CONTRACTS:
            problems.append("%s: unregistered contract %r" % (label, contract))
        elif contract != population.contract_of(workload):
            problems.append("%s: contract %r does not match the registered %r"
                            % (label, contract, population.contract_of(workload)))
        try:
            expected_digest = population.fixture_digest(workload)
        except Exception as error:  # noqa: BLE001 - reported, not hidden
            problems.append("%s: fixture digest cannot be derived: %s" % (label, error))
            expected_digest = None
        if expected_digest is not None and record.get("fixture_sha256") != expected_digest:
            problems.append("%s: fixture digest does not match the frozen manifest" % label)
        if not _is_sha(record.get("environment_sha256")):
            problems.append("%s: environment digest is missing" % label)
        native_environment = record.get("native_environment_sha256")
        controlled_environment = record.get("controlled_environment_sha256")
        if not _is_sha(native_environment):
            problems.append("%s: native environment digest is missing" % label)
        if not _is_sha(controlled_environment):
            problems.append("%s: controlled environment digest is missing" % label)
        if contract in CONTRACTS and contract != "native" \
                and native_environment == controlled_environment:
            problems.append("%s: controlled arm ran with the native environment" % label)
        if record.get("setup_method") != "independent-sequence-setup-span":
            problems.append("%s: sequence setup is not an independent span" % label)
        if sorted(record.get("arm_order") or []) != ["fresh", "native", "tracejit"]:
            problems.append("%s: arm order is not a registered permutation" % label)
        for name in ("native_setup_ns", "tracejit_setup_ns", "fresh_setup_ns"):
            try:
                _finite_int(record.get(name), name)
            except VerificationError as error:
                problems.append("%s: %s" % (label, error))
        try:
            if _finite_int(record.get("retries"), "retries") > 1:
                problems.append("%s: more than one trial re-attempt" % label)
        except VerificationError as error:
            problems.append("%s: %s" % (label, error))

        flags: set = set()
        for arm in ("native", "fresh", "tracejit"):
            arm_records = record.get(arm)
            if not isinstance(arm_records, list) or len(arm_records) != n:
                problems.append("%s: %s arm does not contain %d invocations" % (label, arm, n))
                continue
            for index, invocation in enumerate(arm_records):
                _check_invocation(invocation, workload_id=workload, contract=contract,
                                  n=n, trial=trial, arm=arm, index=index,
                                  problems=problems, flags=flags)
        if flags:
            blocked.setdefault(key, set()).update(flags)

    missing_ids = [workload for workload in expected_ids if workload not in
                   {record_id for record_id, _ in per_trial}]
    if missing_ids:
        problems.append("missing workload(s): %s" % ", ".join(missing_ids))
    missing_trials = []
    for workload in expected_ids:
        for trial in range(expected_trials):
            if (workload, trial) not in per_trial:
                missing_trials.append("%s t=%d" % (workload, trial))
    if missing_trials:
        problems.append("missing independent trial(s): %s" % ", ".join(missing_trials[:20]))

    for (workload, trial), reasons in sorted(blocked.items()):
        excluded.append("%s: trial %d excluded from the economic sample: %s"
                        % (workload, trial, ", ".join(sorted(reasons))))

    if problems:
        return VerificationReport(False, tuple(problems), False, None, None,
                                  tuple(excluded))

    incorrect = sorted({workload for (workload, _), reasons in blocked.items()
                        if "incorrect_hit" in reasons})
    unresolved = sorted({workload for (workload, _), reasons in blocked.items()
                         if "unresolved" in reasons})
    unusable = sorted({workload for (workload, _), reasons in blocked.items()
                       if "unusable" in reasons})
    incomplete: List[str] = []
    blocked_trials = {trial for (_, trial) in blocked}
    if blocked_trials:
        incomplete.append("%d trial(s) excluded from the economic sample"
                          % len(blocked_trials))

    s_net_values: List[float] = []
    controlled_total = 0
    guard_total = 0
    for trial in range(expected_trials):
        if trial in blocked_trials:
            continue
        baseline_total = 0
        trial_controlled = 0
        trial_guard = 0
        for workload in expected_ids:
            record = per_trial[(workload, trial)]
            baseline_total += _finite_int(record.get("native_setup_ns"), "native_setup_ns")
            trial_controlled += _finite_int(record.get("tracejit_setup_ns"),
                                            "tracejit_setup_ns")
            for invocation in record["native"]:
                baseline_total += _finite_int(invocation.get("t_ns"), "t_ns")
            for invocation in record["tracejit"]:
                trial_controlled += _finite_int(invocation.get("t_ns"), "t_ns")
                trial_guard += _finite_int(invocation.get("guard_cost_ns"), "guard_cost_ns")
        if trial_controlled <= 0 or baseline_total <= 0:
            incomplete.append("trial %d has a non-positive total" % trial)
            continue
        s_net_values.append(baseline_total / trial_controlled)
        controlled_total += trial_controlled
        guard_total += trial_guard

    if len(s_net_values) < expected_trials:
        incomplete.append("%d of %d trials are usable" % (len(s_net_values),
                                                          expected_trials))
    coverage_complete = (not blocked_trials and not missing_ids and not missing_trials
                         and len(s_net_values) == expected_trials)
    if not s_net_values:
        s_net = lower = upper = 0.0
    else:
        s_net = _median(s_net_values)
        lower, upper = _median_interval(s_net_values)

    if controlled_total > 0:
        if guard_total == 0:
            smax_guard = 1.0
        elif guard_total < controlled_total:
            smax_guard = controlled_total / (controlled_total - guard_total)
        else:
            smax_guard = None
            incomplete.append("measured guard cost is not below the controlled total")
    else:
        smax_guard = None

    contract_strata_complete = all(
        per_trial[(workload, trial)].get("contract") == population.contract_of(workload)
        for workload in expected_ids for trial in range(expected_trials)
        if (workload, trial) in per_trial)

    control_observations, missing_controls = _reconstruct_controls(controls, problems)
    host_stable, host_drift, host_incomplete = _reconstruct_host(host_stability, problems)
    if problems:
        return VerificationReport(False, tuple(problems), False, None, None,
                                  tuple(excluded))

    control_failures = ["%s: %s" % (item.name, item.reason)
                        for item in control_observations if not item.ok]
    if not host_stable:
        control_failures.append("host stability gate failed: drift %.6f" % (host_drift or 0.0))

    if scope == "pilot":
        if len(expected_ids) != PILOT_WORKLOADS:
            problems.append("the pilot gate needs %d registered workloads, found %d"
                            % (PILOT_WORKLOADS, len(expected_ids)))
            return VerificationReport(False, tuple(problems), False, None, None,
                                      tuple(excluded))
        pilot_incomplete = incomplete + missing_controls + host_incomplete
        pilot = _issue_pilot(
            provenance="raw-records",
            trials=expected_trials,
            n=n,
            workload_count=len(expected_ids),
            incorrect_hits=tuple(incorrect),
            unresolved=tuple(unresolved),
            unusable=tuple(unusable),
            incomplete=tuple(pilot_incomplete),
            controls=tuple(control_observations),
            host_stable=host_stable,
            host_drift_ratio=host_drift if host_drift is not None else 0.0,
            s_net=s_net,
            s_net_lower=lower,
            s_net_upper=upper,
        )
        return VerificationReport(
            ok=True,
            problems=(),
            coverage_complete=coverage_complete,
            evidence=None,
            decision=decide_pilot(pilot),
            excluded=tuple(excluded),
            pilot_evidence=pilot,
            totals={
                "s_net": s_net,
                "s_net_lower": lower,
                "s_net_upper": upper,
                "smax_guard": smax_guard,
                "guard_cost_ns": float(guard_total),
                "controlled_total_ns": float(controlled_total),
                "trials": float(len(s_net_values)),
            },
        )

    evidence = _issue_evidence(
        provenance="raw-records",
        trials=expected_trials,
        n=n,
        coverage_complete=coverage_complete,
        incorrect_hits=tuple(incorrect),
        unresolved=tuple(unresolved),
        unusable=tuple(unusable),
        pilot_gate_failures=tuple(control_failures),
        s_net=s_net,
        s_net_lower=lower,
        s_net_upper=upper,
        smax_guard=smax_guard,
        workload_count=len(expected_ids),
        incomplete=tuple(incomplete + missing_controls + host_incomplete),
        contract_strata_complete=contract_strata_complete,
    )
    return VerificationReport(
        ok=True,
        problems=(),
        coverage_complete=coverage_complete,
        evidence=evidence,
        decision=decide(evidence),
        excluded=tuple(excluded),
        totals={
            "s_net": s_net,
            "s_net_lower": lower,
            "s_net_upper": upper,
            "smax_guard": smax_guard,
            "guard_cost_ns": float(guard_total),
            "controlled_total_ns": float(controlled_total),
            "trials": float(len(s_net_values)),
        },
    )


def verify_file(path, population: Population, *, scope: str = "full",
                n: Optional[int] = None, expected_trials: int = TRIALS,
                controls=None, host_stability=None) -> VerificationReport:
    return verify(load_records(path), population, scope=scope, n=n,
                  expected_trials=expected_trials, controls=controls,
                  host_stability=host_stability)
