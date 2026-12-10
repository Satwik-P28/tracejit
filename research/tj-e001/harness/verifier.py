"""Independent evidence verifier for TJ-E001 revision 1.3.3 (E001-B10, B12).

The verifier reads raw JSONL records and reconstructs every quantity with its
own code. It does not import ``accounting`` or ``runner`` and it does not trust
a runner-claimed oracle state.

It checks, independently:

* the schema, integer nanosecond fields and finite values;
* exact registered coverage and the exact registered arm order;
* that every nested invocation belongs to its containing trial;
* that a tracejit invocation's embedded fresh reference is the observation
  actually recorded by the fresh-arm invocation at the same coordinate;
* that every observation manifest reconstructs the recorded observation, and,
  when a blob store is supplied, that the original bytes match their digests;
* that the trial environment is the independently approved fingerprint and
  that each arm ran under its recorded arm environment;
* the delivered and reference observations, and recomputes PASS, FAIL or
  UNRESOLVED from their digests and pre-state digests;
* the production engine decision, reuse, eligibility and guard attribution;
* the registered controls and host stability from their original observations,
  not from stored summaries;
* trial-level totals and the complete reporting estimand, including
  execution-time-weighted eligibility, eligibility changes between trials,
  conditional speedup, guard headroom, per-contract and per-family aggregates
  and, when every N is supplied, sustained break-even.

Correctness has absolute priority. An established incorrect hit is preserved
even when the economic sample is malformed, and the returned decision stays
CORRECTNESS FAILURE.
"""

from __future__ import annotations

import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from . import evidence, grant as grants, reporting
from .controls import CONTROLS as REGISTERED_CONTROLS
from .decision import (
    CORRECTNESS_FAILURE,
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
    FRESH_PROCEDURES,
    REVISION,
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
RANDOMISATION_SEED = 20261209
LEVEL = 0.95
SCHEMA = 3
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
    incorrect_hits: Tuple[str, ...] = ()
    reporting: Mapping[str, object] = field(default_factory=dict)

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


def _registered_arm_order(workload_id: str, n: int, trial: int) -> Tuple[str, ...]:
    """Local copy of the frozen permutation. The verifier does not call the runner."""
    seed = "%s:%s:%s:%s" % (RANDOMISATION_SEED, workload_id, n, trial)
    digest = hashlib.sha256(seed.encode()).digest()
    rng = random.Random(int.from_bytes(digest, "big"))
    items = ["fresh", "native", "tracejit"]
    rng.shuffle(items)
    return tuple(items)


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


def _check_observation(value, manifest, name: str, problems: List[str],
                       blobs=None, *, require_manifest: bool = False) -> bool:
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
    if not isinstance(manifest, Mapping) or not manifest:
        if evidence.is_resolved(value) or require_manifest:
            problems.append("%s has no structured observation manifest" % name)
        return True
    try:
        rebuilt = evidence.observation_from_manifest(manifest)
    except evidence.EvidenceError as error:
        problems.append("%s manifest is malformed: %s" % (name, error))
        return False
    if rebuilt != dict(value):
        problems.append("%s manifest contradicts the recomputed observation" % name)
        return False
    if blobs is not None:
        problems.extend("%s: %s" % (name, problem)
                        for problem in evidence.verify_blobs(manifest, blobs))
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
                      flags: set, incorrect: set, expected_environment: str,
                      fresh: Optional[Mapping] = None,
                      native: Optional[Mapping] = None, blobs=None,
                      require_manifest: bool = False) -> None:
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
    if expected_environment and invocation.get("environment_sha256") != expected_environment:
        problems.append("%s: arm environment digest does not match the recorded arm"
                        % label)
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
    observation_ok = _check_observation(
        observation, invocation.get("observation_manifest"),
        label + " observation", problems, blobs,
        require_manifest=require_manifest)
    reference_ok = _check_observation(
        reference, invocation.get("reference_observation_manifest"),
        label + " reference", problems, blobs,
        require_manifest=require_manifest)
    prestate = invocation.get("prestate_sha256")
    reference_prestate = invocation.get("reference_prestate_sha256")
    if not _is_sha(prestate):
        problems.append("%s: pre-state digest is missing" % label)
        prestate = ""
    if not _is_sha(reference_prestate):
        problems.append("%s: reference pre-state digest is missing" % label)
        reference_prestate = ""
    for name, digest in (("prestate_manifest", prestate),
                         ("reference_prestate_manifest", reference_prestate)):
        manifest = invocation.get(name)
        if not isinstance(manifest, Mapping) or not manifest:
            if require_manifest and digest and digest != "0" * 64:
                problems.append("%s: %s is missing" % (label, name))
            continue
        try:
            rebuilt = evidence.prestate_digest_from_manifest(manifest)
        except evidence.EvidenceError as error:
            problems.append("%s: %s is malformed: %s" % (label, name, error))
            continue
        if digest and rebuilt != digest:
            problems.append("%s: %s does not reconstruct the recorded digest"
                            % (label, name))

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

    if fresh is not None:
        if reference != fresh.get("observation"):
            problems.append(
                "%s: embedded fresh reference does not equal the fresh-arm observation "
                "at the same coordinate" % label)
        if invocation.get("reference_observation_manifest") != fresh.get(
                "observation_manifest"):
            problems.append(
                "%s: embedded fresh reference manifest does not equal the fresh arm"
                % label)
        if reference_prestate != fresh.get("prestate_sha256"):
            problems.append(
                "%s: embedded reference pre-state does not equal the fresh-arm pre-state"
                % label)
    if arm == "fresh" and native is not None:
        # The fresh arm is an independent direct execution. The historical
        # contract verifier required independent direct runs to agree.
        if observation != native.get("observation"):
            problems.append(
                "%s: fresh and native direct executions disagree" % label)
        if invocation.get("observation_manifest") != native.get(
                "observation_manifest"):
            problems.append(
                "%s: fresh and native direct observation manifests disagree" % label)
        if prestate != native.get("prestate_sha256"):
            problems.append(
                "%s: fresh and native direct pre-states disagree" % label)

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
    # B12.1: the correctness flag comes from independently verified engine
    # reuse and a failing observation, never from the claimed outcome label.
    if reused and recomputed == "FAIL":
        flags.add("incorrect_hit")
        incorrect.add(workload_id)
    if outcome in UNUSABLE_OUTCOMES:
        flags.add("unusable")
    if outcome == "guard_miss" and "fallback" not in components:
        problems.append("%s: guard miss has no fallback observation" % label)
    if outcome == "ineligible_command" and eligible:
        problems.append("%s: ineligible command recorded as eligible" % label)


def _registered_control(kind: str):
    return next((control for control in REGISTERED_CONTROLS
                 if control.kind == kind), None)


def _normalise_control_path(path: str, cwd) -> str:
    try:
        return Path(path).resolve().relative_to(Path(cwd).resolve()).as_posix()
    except (ValueError, OSError):
        return path


def _control_observation(item, problems: List[str], blobs=None, unresolved=None,
                         *, require_manifest: bool = False):
    """Rebuild one control result from its frozen definition and raw evidence."""
    if unresolved is None:
        unresolved = []
    if not isinstance(item, Mapping):
        problems.append("control result is not an object")
        return None
    kind = item.get("kind")
    if kind not in REQUIRED_CONTROLS:
        problems.append("unregistered control kind %r" % (kind,))
        return None
    spec = _registered_control(kind)
    if spec is None:
        problems.append("control %s has no frozen definition" % kind)
        return None
    if item.get("command") != list(spec.tokens):
        problems.append("control %s command is not the registered command" % kind)
    if list(item.get("mutated") or []) != list(spec.mutates):
        problems.append("control %s mutation is not the registered mutation" % kind)
    if item.get("output_path") != spec.output:
        problems.append("control %s output path is not the registered path" % kind)

    first = item.get("first") or {}
    if first.get("reused") is not False:
        problems.append("control %s reused on its cold invocation" % kind)
    if not _check_observation(first.get("observation"),
                              first.get("observation_manifest"),
                              "control %s cold" % kind, problems, blobs,
                              require_manifest=require_manifest):
        return None

    second = item.get("second") or {}
    reference = item.get("reference") or {}
    prestate = item.get("reuse_prestate_sha256")
    reference_prestate = item.get("reference_prestate_sha256")
    if not (_check_observation(second.get("observation"),
                               second.get("observation_manifest"),
                               "control %s delivered" % kind, problems, blobs,
                               require_manifest=require_manifest)
            and _check_observation(reference.get("observation"),
                                   reference.get("observation_manifest"),
                                   "control %s reference" % kind, problems, blobs,
                                   require_manifest=require_manifest)):
        return None
    if not _is_sha(prestate) or not _is_sha(reference_prestate):
        problems.append("control %s has no pre-state digests" % kind)
        return None
    for name, digest in (("reuse_prestate_manifest", prestate),
                         ("reference_prestate_manifest", reference_prestate)):
        manifest = item.get(name)
        if not isinstance(manifest, Mapping) or not manifest:
            unresolved.append("control %s: %s is unavailable" % (kind, name))
            return None
        try:
            rebuilt = evidence.prestate_digest_from_manifest(manifest)
        except evidence.EvidenceError as error:
            problems.append("control %s: %s is malformed: %s" % (kind, name, error))
            return None
        if rebuilt != digest:
            problems.append("control %s: %s does not reconstruct its digest"
                            % (kind, name))
            return None

    oracle_state = _recompute_oracle(second["observation"], reference["observation"],
                                     prestate, reference_prestate)
    reused = item.get("second", {}).get("reused")
    if not isinstance(reused, bool):
        problems.append("control %s has no boolean reuse flag" % kind)
        return None
    expected_reuse = not kind.startswith("forced_miss")
    reasons = []
    if reused != expected_reuse:
        reasons.append("reuse flag %r != %r" % (reused, expected_reuse))
    if oracle_state != "PASS":
        reasons.append("reconstructed observation is %s" % oracle_state)

    if kind.startswith("forced_miss"):
        premutation = item.get("premutation_reference") or {}
        if not _check_observation(premutation.get("observation"),
                                  premutation.get("observation_manifest"),
                                  "control %s pre-mutation" % kind, problems, blobs,
                                  require_manifest=require_manifest):
            return None
        explanation = item.get("explain_record")
        if not isinstance(explanation, Mapping) or not item.get("cold_execution_id"):
            unresolved.append(
                "control %s: the production dependency explanation is unavailable"
                % kind)
            return None
        if item.get("explain_sha256") != evidence.manifest_sha256(explanation):
            problems.append("control %s: explanation digest does not match" % kind)
            return None
        identity = explanation.get("identity")
        dependencies = identity.get("input_dependencies") if isinstance(identity, Mapping) else None
        if not isinstance(dependencies, list):
            unresolved.append(
                "control %s: the production explanation does not name dependencies"
                % kind)
            return None
        cwd = item.get("cold_cwd") or "."
        observed = sorted({_normalise_control_path(path, cwd)
                           for path in (entry.get("path") for entry in dependencies)
                           if isinstance(path, str)})
        if not spec.mutates:
            reasons.append("no dependency was mutated")
        elif not set(spec.mutates) <= set(observed):
            reasons.append("mutated dependency is not in the production record")
        # B9.2: compare the selected output, not empty stdout. For the
        # output-producing control the selected output is the destination file.
        if spec.output:
            before = evidence.entry_content_sha256(
                premutation["observation_manifest"], spec.output)
            after = evidence.entry_content_sha256(
                reference["observation_manifest"], spec.output)
            if before is None or after is None or before == after:
                reasons.append("the mutation did not change the selected output")
        else:
            before = (premutation.get("observation") or {}).get("stdout_sha256")
            after = (reference.get("observation") or {}).get("stdout_sha256")
            if not _is_sha(before) or before == after:
                reasons.append("the mutation did not change the selected output")

    output_path = spec.output
    if output_path:
        delivered_paths = evidence.manifest_paths(second["observation_manifest"])
        reference_paths = evidence.manifest_paths(reference["observation_manifest"])
        if output_path not in delivered_paths or output_path not in reference_paths:
            reasons.append("%s was not created and restored" % output_path)
        if output_path in (item.get("reuse_prestate_paths") or []):
            reasons.append("%s existed in the registered pre-state" % output_path)
    try:
        return ControlObservation(
            kind=kind,
            name=item.get("name") or kind,
            reused=reused,
            ok=(reused == expected_reuse and oracle_state == "PASS" and not reasons),
            oracle=oracle_state,
            evidence_ok=not reasons,
            reason="; ".join(reasons) if reasons else "control evidence reconstructed",
        )
    except DecisionError as error:
        problems.append("control %s is not usable: %s" % (kind, error))
        return None


def _reconstruct_controls(controls, problems: List[str], blobs=None,
                          *, require_manifest: bool = False):
    observations: List[ControlObservation] = []
    unresolved: List[str] = []
    if controls is None:
        return observations, ["control results were not supplied"], unresolved
    seen = set()
    for item in controls:
        observation = _control_observation(item, problems, blobs, unresolved,
                                           require_manifest=require_manifest)
        if observation is None:
            continue
        if observation.kind in seen:
            problems.append("duplicate control result %r" % (observation.kind,))
            continue
        seen.add(observation.kind)
        observations.append(observation)
    missing = ["missing control %s" % kind for kind in REQUIRED_CONTROLS if kind not in seen]
    return observations, missing, unresolved


def _reconstruct_host(host_stability, problems: List[str], expected_samples=None):
    """Recompute drift and stability from the original probe timings."""
    if not isinstance(host_stability, Mapping):
        return True, None, ["host stability results were not supplied"]
    timings = host_stability.get("timings_ns")
    if not isinstance(timings, list) or len(timings) < 2:
        problems.append("host stability has fewer than two original probe timings")
        return True, None, ["host stability result is malformed"]
    if expected_samples is not None and len(timings) != expected_samples:
        problems.append(
            "host stability has %d probe timings, %d required by the frozen schedule"
            % (len(timings), expected_samples))
        return True, None, ["host stability probe coverage is incomplete"]
    for value in timings:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            problems.append("host stability has a non-positive probe timing")
            return True, None, ["host stability result is malformed"]
    baseline = timings[0]
    drift = max(abs(value - baseline) for value in timings) / baseline
    stable = drift <= HOST_DRIFT_LIMIT
    return stable, drift, []


def verify(records: Sequence[dict], population: Population, *, scope: str = "full",
           n: Optional[int] = None, expected_trials: int = TRIALS,
           controls=None, host_stability=None,
           expected_environment: Optional[str] = None,
           blobs=None, require_blobs: bool = False,
           require_manifests: bool = False,
           expected_host_samples: Optional[int] = None,
           production: bool = False) -> VerificationReport:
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
    if require_blobs and blobs is None:
        problems.append(
            "the original blob store is required to verify production evidence")
    excluded: List[str] = []
    per_trial: Dict[Tuple[str, int], dict] = {}
    blocked: Dict[Tuple[str, int], set] = {}
    established_incorrect: set = set()

    if expected_environment is None:
        problems.append("the approved environment fingerprint was not supplied")
    elif not _is_sha(expected_environment):
        problems.append("the approved environment fingerprint is not a SHA-256 digest")

    for record in records:
        if not isinstance(record, dict):
            problems.append("record is not an object")
            continue
        if production:
            if record.get("schema") != SCHEMA:
                problems.append("record schema %r is not the production schema %d"
                                % (record.get("schema"), SCHEMA))
            if record.get("study") != "TJ-E001":
                problems.append("record is not a TJ-E001 record")
            if record.get("revision") != REVISION:
                problems.append("record revision %r is not %r"
                                % (record.get("revision"), REVISION))
        record_n = record.get("n")
        if record_n != n:
            workload = record.get("workload_id")
            if scope == "pilot":
                problems.append(
                    "%s: record at N=%r rejects the whole pilot submission"
                    % (workload, record_n))
            else:
                excluded.append(
                    "%s: record at N=%r is outside the verified N=%d sample"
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
        if record.get("environment_sha256") != expected_environment:
            problems.append("%s: environment digest is not the approved fingerprint" % label)
        native_environment = record.get("native_environment_sha256")
        fresh_environment = record.get("fresh_environment_sha256")
        controlled_environment = record.get("controlled_environment_sha256")
        if not _is_sha(native_environment):
            problems.append("%s: native environment digest is missing" % label)
        if not _is_sha(fresh_environment):
            problems.append("%s: fresh environment digest is missing" % label)
        if not _is_sha(controlled_environment):
            problems.append("%s: controlled environment digest is missing" % label)
        if contract in CONTRACTS and contract != "native" \
                and native_environment == controlled_environment:
            problems.append("%s: controlled arm ran with the native environment" % label)
        if contract == "native" and fresh_environment != native_environment:
            problems.append("%s: a native fresh arm ran with another environment" % label)
        if record.get("setup_method") != "independent-sequence-setup-span":
            problems.append("%s: sequence setup is not an independent span" % label)
        expected_procedure = ("direct-subprocess" if contract == "native"
                              else "audited-direct-repeat-v1")
        if record.get("fresh_procedure") not in FRESH_PROCEDURES:
            problems.append("%s: unregistered fresh-reference procedure %r"
                            % (label, record.get("fresh_procedure")))
        elif record.get("fresh_procedure") != expected_procedure:
            problems.append("%s: fresh-reference procedure does not match the contract"
                            % label)
        order = record.get("arm_order")
        expected_order = list(_registered_arm_order(workload, n, trial))
        if order != expected_order:
            problems.append("%s: arm order %r is not the registered permutation %r"
                            % (label, order, expected_order))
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
        arms = {}
        for arm in ("native", "fresh", "tracejit"):
            arm_records = record.get(arm)
            if not isinstance(arm_records, list) or len(arm_records) != n:
                problems.append("%s: %s arm does not contain %d invocations" % (label, arm, n))
                continue
            arms[arm] = arm_records
        for arm in ("native", "fresh", "tracejit"):
            if arm not in arms:
                continue
            if arm == "native":
                arm_environment = native_environment
            elif arm == "fresh":
                arm_environment = fresh_environment
            else:
                arm_environment = controlled_environment
            for index, invocation in enumerate(arms[arm]):
                fresh = arms.get("fresh")[index] if (
                    arm == "tracejit" and index < len(arms.get("fresh", ()))) else None
                native = arms.get("native")[index] if (
                    arm == "fresh" and index < len(arms.get("native", ()))) else None
                _check_invocation(invocation, workload_id=workload, contract=contract,
                                  n=n, trial=trial, arm=arm, index=index,
                                  problems=problems, flags=flags,
                                  incorrect=established_incorrect,
                                  expected_environment=arm_environment,
                                  fresh=fresh, native=native, blobs=blobs,
                                  require_manifest=require_manifests)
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

    incorrect = sorted(established_incorrect)
    correctness = (Decision(CORRECTNESS_FAILURE,
                            "established incorrect hit(s): %s" % ", ".join(incorrect))
                   if incorrect else None)
    if problems:
        return VerificationReport(False, tuple(problems), False, None, correctness,
                                  tuple(excluded), incorrect_hits=tuple(incorrect))

    unresolved = sorted({workload for (workload, _), reasons in blocked.items()
                         if "unresolved" in reasons})
    unusable = sorted({workload for (workload, _), reasons in blocked.items()
                       if "unusable" in reasons})
    incomplete: List[str] = []
    blocked_trials = {trial for (_, trial) in blocked}
    if blocked_trials:
        incomplete.append("%d trial(s) excluded from the economic sample"
                          % len(blocked_trials))

    strata_names = tuple("contract:%s" % name for name in CONTRACTS) + tuple(
        "family:%s" % name for name in sorted({population.family_of(item)
                                               for item in expected_ids}))
    rows = []
    guard_total = 0
    controlled_total = 0
    for trial in range(expected_trials):
        if trial in blocked_trials:
            continue
        baseline = 0
        controlled = 0
        eligible_baseline = 0
        trial_guard = 0
        conditional: List[float] = []
        strata: Dict[str, List[int]] = {name: [0, 0] for name in strata_names}
        for workload in expected_ids:
            record = per_trial[(workload, trial)]
            baseline += _finite_int(record.get("native_setup_ns"), "native_setup_ns")
            controlled += _finite_int(record.get("tracejit_setup_ns"),
                                      "tracejit_setup_ns")
            for invocation in record["native"]:
                baseline += _finite_int(invocation.get("t_ns"), "t_ns")
            workload_baseline = _finite_int(record.get("native_setup_ns"),
                                            "native_setup_ns") + sum(
                _finite_int(item.get("t_ns"), "t_ns") for item in record["native"])
            workload_controlled = _finite_int(record.get("tracejit_setup_ns"),
                                              "tracejit_setup_ns") + sum(
                _finite_int(item.get("t_ns"), "t_ns") for item in record["tracejit"])
            trial_guard += sum(_finite_int(item.get("guard_cost_ns"), "guard_cost_ns")
                               for item in record["tracejit"])
            eligible = record["tracejit"][0].get("eligible")
            if eligible is True:
                eligible_baseline += workload_baseline
                if workload_controlled > 0:
                    conditional.append(workload_baseline / workload_controlled)
            for name in ("contract:%s" % record.get("contract"),
                         "family:%s" % population.family_of(workload)):
                if name in strata:
                    strata[name][0] += workload_baseline
                    strata[name][1] += workload_controlled
            controlled += sum(_finite_int(item.get("t_ns"), "t_ns")
                              for item in record["tracejit"])
            controlled_total += workload_controlled
        if controlled <= 0 or baseline <= 0:
            incomplete.append("trial %d has a non-positive total" % trial)
            continue
        rows.append(reporting.trial_row(
            baseline_total=baseline, controlled_total=controlled,
            eligible_baseline=eligible_baseline, guard_total=trial_guard,
            conditional=conditional,
            strata={name: (value[0], value[1]) for name, value in strata.items()}))
        guard_total += trial_guard

    report = reporting.aggregate(rows, strata_names=strata_names)
    s_net_values = list(report["s_net_by_trial"])
    if len(s_net_values) < expected_trials:
        incomplete.append("%d of %d trials are usable" % (len(s_net_values),
                                                          expected_trials))
    coverage_complete = (not blocked_trials and not missing_ids and not missing_trials
                         and len(s_net_values) == expected_trials)
    s_net = report["s_net"] if report["s_net"] is not None else 0.0
    if s_net_values:
        lower, upper = _median_interval(s_net_values)
    else:
        lower = upper = 0.0
    smax_guard = report["smax_guard"]
    if smax_guard is None:
        incomplete.append("guard-specific ceiling is not measured")

    contract_strata_complete = all(
        per_trial[(workload, trial)].get("contract") == population.contract_of(workload)
        for workload in expected_ids for trial in range(expected_trials)
        if (workload, trial) in per_trial)

    control_observations, missing_controls, unresolved_controls = _reconstruct_controls(
        controls, problems, blobs, require_manifest=require_manifests)
    host_stable, host_drift, host_incomplete = _reconstruct_host(
        host_stability, problems, expected_host_samples)
    # B12.1: a failed negative control is a correctness failure, with the same
    # priority as an established incorrect hit in the economic sample.
    control_correctness = [item for item in control_observations
                           if item.kind.startswith("forced_miss") and not item.ok]
    control_incorrect = tuple("control:%s" % item.kind for item in control_correctness)
    if control_correctness and correctness is None:
        correctness = Decision(
            CORRECTNESS_FAILURE,
            "control correctness failure: %s"
            % "; ".join("%s: %s" % (item.name, item.reason)
                        for item in control_correctness))
    if problems:
        return VerificationReport(False, tuple(problems), coverage_complete, None,
                                  correctness, tuple(excluded),
                                  incorrect_hits=tuple(incorrect))

    control_failures = ["%s: %s" % (item.name, item.reason)
                        for item in control_observations if not item.ok]
    if not host_stable:
        control_failures.append("host stability gate failed: drift %.6f" % (host_drift or 0.0))
    report["break_even"] = reporting.break_even({})

    totals = {
        "s_net": s_net,
        "s_net_lower": lower,
        "s_net_upper": upper,
        "smax_guard": smax_guard,
        "guard_cost_ns": float(guard_total),
        "controlled_total_ns": float(controlled_total),
        "trials": float(len(s_net_values)),
    }

    if scope == "pilot":
        if len(expected_ids) != PILOT_WORKLOADS:
            problems.append("the pilot gate needs %d registered workloads, found %d"
                            % (PILOT_WORKLOADS, len(expected_ids)))
            return VerificationReport(False, tuple(problems), False, None,
                                      correctness, tuple(excluded),
                                      incorrect_hits=tuple(incorrect))
        pilot_incomplete = (incomplete + missing_controls + unresolved_controls
                            + host_incomplete)
        pilot = _issue_pilot(
            provenance="raw-records",
            trials=expected_trials,
            n=n,
            workload_count=len(expected_ids),
            incorrect_hits=tuple(incorrect) + control_incorrect,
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
            totals=totals,
            incorrect_hits=tuple(incorrect),
            reporting=report,
        )

    net_evidence = _issue_evidence(
        provenance="raw-records",
        trials=expected_trials,
        n=n,
        coverage_complete=coverage_complete,
        incorrect_hits=tuple(incorrect) + control_incorrect,
        unresolved=tuple(unresolved),
        unusable=tuple(unusable),
        pilot_gate_failures=tuple(control_failures),
        s_net=s_net,
        s_net_lower=lower,
        s_net_upper=upper,
        smax_guard=smax_guard,
        workload_count=len(expected_ids),
        incomplete=tuple(incomplete + missing_controls + unresolved_controls
                         + host_incomplete),
        contract_strata_complete=contract_strata_complete,
    )
    return VerificationReport(
        ok=True,
        problems=(),
        coverage_complete=coverage_complete,
        evidence=net_evidence,
        decision=decide(net_evidence),
        excluded=tuple(excluded),
        totals=totals,
        incorrect_hits=tuple(incorrect),
        reporting=report,
    )


def verify_run_bundle(output_dir, population: Population, *, grant_path,
                      artifacts: Optional[Mapping] = None) -> VerificationReport:
    """Verify one production run from its authenticated bundle.

    The grant, immutable run header, approved environment and exact schedule are
    loaded together. A test-mode header, a synthetic record or a missing blob
    store is refused as production evidence.
    """
    root = Path(output_dir)
    try:
        header = json.loads((root / "run-header.json").read_text())
    except (OSError, ValueError) as error:
        raise VerificationError("run header is not readable: %s" % error) from error
    if not isinstance(header, Mapping):
        raise VerificationError("run header is not an object")
    if header.get("study") != "TJ-E001":
        raise VerificationError("run header is not a TJ-E001 header")
    if header.get("grant_test_mode") is not False:
        raise VerificationError(
            "a test-mode run header cannot be verified as production evidence")
    for key in ("scope", "schedule_sha256", "environment_fingerprint",
                "binary_sha256", "expected_trials", "workload_order",
                "repetitions", "commit", "tree", "environment",
                "frozen_environment"):
        if key not in header:
            raise VerificationError("run header is missing %s" % key)
    environment = header["environment"]
    if not isinstance(environment, Mapping):
        raise VerificationError("run header environment is not an object")
    recomputed = hashlib.sha256(json.dumps(
        dict(environment), sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if recomputed != header["environment_fingerprint"]:
        raise VerificationError(
            "run header environment fingerprint does not reconstruct the recorded pin")
    frozen_environment = header["frozen_environment"]
    if not isinstance(frozen_environment, Mapping):
        raise VerificationError("run header frozen environment is not an object")
    if frozen_environment.get("PATH") != environment.get("path"):
        raise VerificationError(
            "the effective PATH is not the approved environment PATH")
    artifacts = dict(artifacts or grants.reviewed_artifacts())
    if header["commit"] != artifacts["commit"] or header["tree"] != artifacts["tree"]:
        raise VerificationError("run header does not name the reviewed commit and tree")
    issued = grants.load_grant(
        grant_path, kind=header["scope"], population=population,
        artifacts=artifacts,
        environment_fingerprint=header["environment_fingerprint"],
        binary_sha256=header["binary_sha256"])
    if issued.test_mode:
        raise VerificationError("a test-mode grant cannot authorise production evidence")
    if issued.schedule_sha256 != header["schedule_sha256"]:
        raise VerificationError("run header schedule digest does not match the grant")
    if tuple(header["workload_order"]) != issued.workload_order:
        raise VerificationError("run header workload order does not match the grant")
    if tuple(header["repetitions"]) != issued.repetitions:
        raise VerificationError("run header repetition order does not match the grant")
    schedule = grants.build_schedule(issued)
    if header["expected_trials"] != len(schedule):
        raise VerificationError("run header trial count does not match the frozen schedule")
    try:
        records = load_records(root / "trials.jsonl")
        controls = json.loads((root / "controls.json").read_text())
        host_stability = json.loads((root / "host-stability.json").read_text())
    except (OSError, ValueError) as error:
        raise VerificationError("run evidence is not readable: %s" % error) from error
    blobs = evidence.BlobStore(root / "blobs")
    n = PILOT_REPETITIONS if issued.kind == "pilot" else FULL_N
    return verify(
        records, population, scope=issued.kind, n=n,
        expected_trials=TRIALS, controls=controls,
        host_stability=host_stability,
        expected_environment=header["environment_fingerprint"],
        blobs=blobs, require_blobs=True, require_manifests=True,
        expected_host_samples=len(schedule) + 1, production=True)


def verify_break_even(records_by_n, population: Population, *, controls,
                      host_stability, expected_environment, blobs,
                      scope: str = "full") -> dict:
    """Sustained break-even reconstructed from raw evidence at every N."""
    estimates = {}
    for n in REPETITIONS:
        records = records_by_n.get(n)
        if records is None:
            estimates[n] = {"complete": False, "s_net": None}
            continue
        report = verify(
            records, population, scope=scope, n=n, controls=controls,
            host_stability=host_stability,
            expected_environment=expected_environment, blobs=blobs,
            require_blobs=True, require_manifests=True, production=True)
        estimates[n] = {
            "complete": bool(report.ok and report.coverage_complete),
            "s_net": report.totals.get("s_net"),
        }
    return reporting.break_even(estimates)


def verify_file(path, population: Population, *, scope: str = "full",
                n: Optional[int] = None, expected_trials: int = TRIALS,
                controls=None, host_stability=None,
                expected_environment: Optional[str] = None,
                blobs=None, require_blobs: bool = False,
                require_manifests: bool = False,
                expected_host_samples: Optional[int] = None,
                production: bool = False) -> VerificationReport:
    return verify(load_records(path), population, scope=scope, n=n,
                  expected_trials=expected_trials, controls=controls,
                  host_stability=host_stability,
                  expected_environment=expected_environment, blobs=blobs,
                  require_blobs=require_blobs,
                  require_manifests=require_manifests,
                  expected_host_samples=expected_host_samples,
                  production=production)
