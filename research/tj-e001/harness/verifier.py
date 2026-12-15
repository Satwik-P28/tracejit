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

import copy
import hashlib
import json
import math
import random
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Sequence, Tuple

from . import evidence, grant as grants, production_identity, reporting
from .environment import HOST_FINGERPRINT_FIELDS, canonical_sha256
from .adapter import AdapterError, parse_report
from .controls import CONTROLS as REGISTERED_CONTROLS
from .controls import READ_TOKENS
from .decision import (
    CORRECTNESS_FAILURE,
    DECISION_REPETITIONS,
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


def _check_retained_diagnostics(container, label: str, problems: List[str]) -> None:
    """B8.4: retained diagnostic bytes must reconstruct their own digest.

    An invocation whose process was never observed has no diagnostic stream,
    so it is not required to retain one.
    """
    if container.get("process_observed") is False:
        return
    value = container.get("diagnostics_hex")
    if not isinstance(value, str):
        problems.append("%s does not retain its diagnostic bytes" % label)
        return
    try:
        data = bytes.fromhex(value)
    except ValueError:
        problems.append("%s has malformed diagnostic bytes" % label)
        return
    if hashlib.sha256(data).hexdigest() != container.get("diagnostics_sha256"):
        problems.append("%s diagnostic bytes do not match their digest" % label)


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
        if blobs is not None:
            problems.extend("%s: %s: %s" % (label, name, problem)
                            for problem in evidence.verify_blobs(manifest, blobs))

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
        if arm == "fresh" and native is not None:
            # B7.2: this path is reachable and compares the two independent
            # direct arms. Mutable output timestamps are excluded; stdout,
            # stderr, exit status, tree content, mode and entry count must agree.
            if _semantic_observation(observation) != _semantic_observation(
                    native.get("observation")):
                problems.append(
                    "%s: fresh and native direct executions disagree" % label)
            if prestate != native.get("prestate_sha256"):
                problems.append(
                    "%s: fresh and native direct pre-states disagree" % label)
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
    if outcome not in ("verified_reuse", "guard_miss", "conservative_refusal",
                       "ineligible_command", "missing_tool", "harness_failure",
                       "incorrect_hit"):
        problems.append("%s: unknown engine outcome %r" % (label, outcome))
    if outcome in ("harness_failure", "missing_tool"):
        # B12.1: an established incorrect reuse is not hidden by a harness
        # failure or a missing tool.
        if reused and recomputed == "FAIL":
            flags.add("incorrect_hit")
            incorrect.add(workload_id)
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


def _semantic_observation(value) -> dict:
    """Fields that must agree between independent direct executions.

    ``mtime_sha256`` is excluded: two correct direct runs may write the same
    content at different times. It remains part of the stored observation.
    """
    if not isinstance(value, Mapping):
        return {}
    keys = ("stdout_sha256", "stderr_sha256", "exit_status", "tree_sha256",
            "mode_sha256", "entry_count")
    return {key: value.get(key) for key in keys}


def _registered_control(kind: str):
    return next((control for control in REGISTERED_CONTROLS
                 if control.kind == kind), None)


def _runtime_identity_sha256(value) -> Optional[str]:
    """BLAKE3 of the production ``RuntimeIdentity`` serialization.

    The production runtime identity is the Rust struct, not a host fingerprint.
    A value that is not that struct has no digest here.
    """
    return production_identity.runtime_identity_digest(value)


def _check_invocation_identities(item, label: str, identity, problems: List[str],
                                 expected_binary_sha256: Optional[str],
                                 expected_runtime_identity_sha256: Optional[str],
                                 command=None) -> bool:
    """B9.4: three distinct identities, each bound to retained evidence.

    * the engine binary is the approved SHA-256 pin, carried by the grant and
      the run header, never read from a report;
    * the target command executable is independently resolved and hashed with
      the production BLAKE3 algorithm; the retained explanation's
      ``executable_hash`` must equal that fact;
    * the execution runtime identity is the production ``RuntimeIdentity``
      object; its BLAKE3 digest must reconstruct from its own bytes and equal
      the approved digest.

    The host environment fingerprint is a fourth, separate object. It is
    authenticated approval material and is never compared with a runtime.
    """
    if expected_binary_sha256 is not None and not _is_sha(expected_binary_sha256):
        problems.append("%s: the approved engine digest is not a SHA-256" % label)
        return False
    engine = item.get("engine_binary_sha256")
    if not _is_sha(engine):
        problems.append("%s: the engine binary digest is not retained" % label)
        return False
    if expected_binary_sha256 is not None and engine != expected_binary_sha256:
        problems.append("%s: engine identity is not the approved binary" % label)
        return False
    if not isinstance(identity, Mapping):
        problems.append("%s: the retained explanation has no identity" % label)
        return False
    issues: List[str] = []
    target = production_identity.target_executable_problems(
        item.get("target_executable"), command, issues,
        label="%s target executable" % label)
    if issues:
        problems.extend(issues)
        return False
    if identity.get("executable_hash") != target:
        problems.append("%s: target executable identity contradicts the retained "
                        "explanation" % label)
        return False
    production_identity.target_resolution_problems(
        item.get("target_executable"), identity, issues,
        label="%s target executable" % label)
    if issues:
        problems.extend(issues)
        return False
    if item.get("runtime_identity_algorithm") != "blake3":
        problems.append("%s: the runtime identity algorithm is not the production "
                        "BLAKE3" % label)
        return False
    retained = item.get("runtime_identity_sha256")
    if not _is_sha(retained):
        problems.append("%s: the runtime identity digest is not retained" % label)
        return False
    runtime = identity.get("runtime_identity")
    schema = production_identity.runtime_identity_problems(
        runtime, "%s runtime identity" % label)
    if schema:
        problems.extend(schema)
        return False
    digest = _runtime_identity_sha256(runtime)
    if digest != retained:
        problems.append("%s: runtime identity does not reconstruct its digest" % label)
        return False
    if expected_runtime_identity_sha256 is not None \
            and digest != expected_runtime_identity_sha256:
        problems.append("%s: runtime identity contradicts the approved host" % label)
        return False
    return True


def _normalise_control_path(path: str, cwd) -> str:
    try:
        return Path(path).resolve().relative_to(Path(cwd).resolve()).as_posix()
    except (ValueError, OSError):
        return path


def _environment_identity_map(value):
    """Decode the production environment wire form.

    The pinned explanation serializes ``BTreeMap<OsString, OsString>`` as a
    sequence of pairs of ``{"Unix": [bytes]}`` values. A plain mapping is the
    harness's own evidence block, not the production explanation, so it is
    refused here.
    """
    return production_identity.decode_os_environment(value)


def _decoded_command(value):
    """Decode a production ``Vec<OsString>`` command, or ``None``."""
    return production_identity.decode_os_string_list(value)


def _check_observed_reuse_cold_report(item, kind, problems: List[str],
                                      unresolved: List[str], *,
                                      expected_binary_sha256: Optional[str] = None,
                                      expected_runtime_identity_sha256:
                                      Optional[str] = None):
    """B10.3/B9.4 for observed-reuse controls.

    The miss controls reconstruct their cold report on the full failure path.
    An observed-reuse control returns before that path, so its claimed cold
    decision and its executable/runtime identity are reconstructed here from
    the retained report bytes and the retained explanation.
    """
    raw_hex = item.get("cold_report_raw_hex")
    if not isinstance(raw_hex, str):
        unresolved.append("control %s: original cold report bytes are unavailable" % kind)
        return
    try:
        raw_report = json.loads(bytes.fromhex(raw_hex))
    except (ValueError, json.JSONDecodeError) as error:
        problems.append("control %s: original cold report is malformed: %s"
                        % (kind, error))
        return
    cold_summary = item.get("cold_report") or {}
    if raw_report.get("execution_id") != cold_summary.get("execution_id"):
        problems.append("control %s: cold report bytes disagree with the summary" % kind)
        return
    summary_decision = cold_summary.get("decision")
    cache = raw_report.get("cache_decision")
    if (not isinstance(summary_decision, Mapping)
            or not isinstance(cache, Mapping)
            or raw_report.get("kind") not in ("Executed", "Reused")):
        problems.append("control %s: cold report decision is not reconstructable" % kind)
        return
    reconstructed_decision = {
        "kind": "reused" if raw_report["kind"] == "Reused" else "executed",
        "cache_decision": cache.get("decision"),
        "decision_reason": str(cache.get("reason", "")),
        "classification": raw_report.get("classification"),
        "eligible_for_reuse": raw_report.get("eligible_for_reuse"),
    }
    if reconstructed_decision != dict(summary_decision):
        problems.append("control %s: cold report decision contradicts its original "
                        "bytes" % kind)
        return
    explanation = item.get("explain_record")
    if not isinstance(explanation, Mapping) \
            or item.get("explain_sha256") != evidence.manifest_sha256(explanation):
        problems.append("control %s: explanation digest does not match" % kind)
        return
    spec = _registered_control(kind)
    _check_invocation_identities(item, "control %s" % kind,
                                 explanation.get("identity"), problems,
                                 expected_binary_sha256,
                                 expected_runtime_identity_sha256,
                                 command=list(spec.tokens) if spec else None)


def _attempt_byte_problems(attempt, label: str, problems: List[str]) -> None:
    """Every retained attempt stream must reconstruct its own digest."""
    for stream in ("stdout", "stderr", "diagnostics"):
        value = attempt.get(stream + "_hex")
        if not isinstance(value, str):
            problems.append("%s has no retained %s bytes" % (label, stream))
            continue
        try:
            data = bytes.fromhex(value)
        except ValueError:
            problems.append("%s has malformed %s bytes" % (label, stream))
            continue
        if hashlib.sha256(data).hexdigest() != attempt.get(stream + "_sha256"):
            problems.append("%s %s bytes do not match their digest" % (label, stream))


def _control_correctness_evidence(item, kind: str, delivered, reference,
                                  report_decisions, report_problems,
                                  raw_attempts=None, blobs=None):
    """B12.1/R15-B5/R16-B1/R16-B3: one local validator for a claim.

    A control failure is established only when both sides of its comparison are
    reconstructed from their own original bytes: exactly one delivered attempt
    and exactly one reference attempt, each under its registered identity, with
    bytes that rebuild their recorded digests, raw copies that agree with the
    embedded copies, intact observation manifests, pre-state manifests and
    blobs, a parsed delivered report that carries the claimed reuse and the
    delivered streams, a reference attempt whose bytes produced the reference
    observation, and a direct exit status that agrees with it. A contradiction
    or a missing part refuses the claim. It never inherits a guarantee from a
    structural check that did not pass.
    """
    reasons = list(report_problems)
    attempts = item.get("attempts")
    if not isinstance(attempts, list):
        return False, reasons + ["its attempts are not a list"]

    def registered(phase, label):
        found = [attempt for attempt in attempts if isinstance(attempt, Mapping)
                 and attempt.get("phase") == phase]
        expected_id = "control:%s:%s" % (kind, phase)
        if len(found) != 1:
            return None, ["its %s attempt is not exactly one" % label]
        if found[0].get("attempt_id") != expected_id:
            return None, ["its %s attempt is not the registered %s"
                          % (label, expected_id)]
        return found[0], []

    attempt, missing = registered("delivered", "delivered")
    reasons.extend(missing)
    reference_attempt, missing = registered("reference", "reference")
    reasons.extend(missing)
    if attempt is None or reference_attempt is None:
        return False, reasons
    if (item.get("second") or {}).get("reused") is not True:
        reasons.append("its reuse flag is not true")
    if report_decisions.get("delivered") is not True:
        reasons.append("its delivered report does not claim reuse")
    _attempt_byte_problems(attempt, "its delivered attempt", reasons)
    _attempt_byte_problems(reference_attempt, "its reference attempt", reasons)
    observed_stdout = (delivered.get("stdout_sha256")
                       if isinstance(delivered, Mapping) else None)
    observed_stderr = (delivered.get("stderr_sha256")
                       if isinstance(delivered, Mapping) else None)
    if attempt.get("delivered_stdout_sha256") != observed_stdout:
        reasons.append("its delivered attempt stream is not the observation")
    if attempt.get("delivered_stderr_sha256") != observed_stderr:
        reasons.append("its delivered error stream is not the observation")
    if isinstance(reference, Mapping):
        if reference_attempt.get("delivered_stdout_sha256") != reference.get(
                "stdout_sha256"):
            reasons.append("its reference attempt stream is not the observation")
        if reference_attempt.get("delivered_stderr_sha256") != reference.get(
                "stderr_sha256"):
            reasons.append("its reference attempt error stream is not the observation")
        if reference_attempt.get("exit_status") != reference.get("exit_status"):
            reasons.append("its reference attempt exit is not the observation")
        # R17-B1: the original direct-reference process bytes and the digest the
        # reference attempt delivered must be the same bytes. A substituted
        # delivered digest with unchanged process bytes is contradictory.
        if reference_attempt.get("stdout_sha256") != reference.get("stdout_sha256"):
            reasons.append("its original reference bytes are not the reference "
                           "observation")
        if reference_attempt.get("stderr_sha256") != reference.get("stderr_sha256"):
            reasons.append("its original reference error bytes are not the "
                           "reference observation")
    try:
        parsed = parse_report(bytes.fromhex(attempt.get("stdout_hex") or ""))
    except (ValueError, AdapterError):
        reasons.append("its delivered report is not parseable")
    else:
        if parsed.reused is not True:
            reasons.append("its delivered report does not carry reuse")
        if hashlib.sha256(parsed.stdout).hexdigest() != observed_stdout:
            reasons.append("its report stdout is not the delivered observation")
        if hashlib.sha256(parsed.stderr).hexdigest() != observed_stderr:
            reasons.append("its report stderr is not the delivered observation")
        if isinstance(delivered, Mapping) and parsed.exit_code != delivered.get("exit_status"):
            reasons.append("its report exit is not the delivered observation")
    if raw_attempts is not None:
        for embedded in (attempt, reference_attempt):
            matches = [row for row in raw_attempts if isinstance(row, Mapping)
                       and row.get("attempt_id") == embedded.get("attempt_id")]
            if len(matches) != 1:
                reasons.append("its raw attempt %r is not exactly one"
                               % (embedded.get("attempt_id"),))
                continue
            # R17-B1: the raw copy must be the same registered phase, not only
            # a row that shares the attempt identity.
            for name in ("phase", "stdout_hex", "stderr_hex", "stdout_sha256",
                         "stderr_sha256", "delivered_stdout_sha256",
                         "delivered_stderr_sha256", "diagnostics_hex",
                         "diagnostics_sha256", "exit_status"):
                if matches[0].get(name) != embedded.get(name):
                    reasons.append("its raw attempt %r disagrees with the embedded "
                                   "attempt on %s"
                                   % (embedded.get("attempt_id"), name))
    # R16-B3: the supporting evidence must fail closed on its own defects. A
    # missing observation manifest, a manifest that does not rebuild its
    # observation, or a corrupt blob is a defect in this claim, not an unrelated
    # structural problem that can be set aside.
    for label, observation, manifest in (
            ("delivered", delivered,
             (item.get("second") or {}).get("observation_manifest")),
            ("reference", reference,
             (item.get("reference") or {}).get("observation_manifest"))):
        local: List[str] = []
        if not _check_observation(observation, manifest,
                                  "its %s correctness evidence" % label, local, blobs,
                                  require_manifest=True):
            reasons.extend(local or ["its %s observation is malformed" % label])
        else:
            reasons.extend(local)
    for name, digest in (("reuse_prestate_manifest",
                          item.get("reuse_prestate_sha256")),
                         ("reference_prestate_manifest",
                          item.get("reference_prestate_sha256"))):
        manifest = item.get(name)
        if not _is_sha(digest) or not isinstance(manifest, Mapping) or not manifest:
            reasons.append("its %s is missing" % name)
            continue
        try:
            rebuilt = evidence.prestate_digest_from_manifest(manifest)
        except evidence.EvidenceError as error:
            reasons.append("its %s is malformed: %s" % (name, error))
            continue
        if rebuilt != digest:
            reasons.append("its %s does not reconstruct" % name)
            continue
        if blobs is not None:
            reasons.extend("its %s: %s" % (name, problem)
                           for problem in evidence.verify_blobs(manifest, blobs))
    if (isinstance(delivered, Mapping) and isinstance(reference, Mapping)
            and _semantic_observation(delivered)
            == _semantic_observation(reference)):
        reasons.append("its delivered observation equals the reference")
    return not reasons, reasons


def _control_observation(item, problems: List[str], blobs=None, unresolved=None,
                         *, require_manifest: bool = False,
                         expected_binary_sha256: Optional[str] = None,
                         expected_runtime_identity_sha256: Optional[str] = None,
                         raw_attempts=None):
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
    # B9.4: the engine digest is the approved pin, retained beside the control.
    engine = item.get("engine_binary_sha256")
    if not _is_sha(engine):
        problems.append("control %s: the engine binary digest is not retained" % kind)
    elif expected_binary_sha256 is not None and engine != expected_binary_sha256:
        problems.append("control %s: engine identity is not the approved binary" % kind)
    if item.get("runtime_identity_algorithm") != "blake3":
        problems.append("control %s: the runtime identity algorithm is not the "
                        "production BLAKE3" % kind)

    first = item.get("first") or {}
    if first.get("reused") is not False:
        problems.append("control %s reused on its cold invocation" % kind)
    if not _check_observation(first.get("observation"),
                              first.get("observation_manifest"),
                              "control %s cold" % kind, problems, blobs,
                              require_manifest=require_manifest):
        return None

    cold_report = item.get("cold_report")
    if not isinstance(cold_report, Mapping):
        problems.append("control %s has no original cold report" % kind)
        return None
    cold_id = item.get("cold_execution_id")
    if cold_report.get("execution_id") != cold_id or not isinstance(cold_id, str) \
            or not cold_id:
        problems.append("control %s cold report is not bound to its execution id" % kind)
    if cold_report.get("argv") != list(spec.tokens):
        problems.append("control %s cold report names another command" % kind)
    if item.get("cold_report_sha256") != evidence.manifest_sha256(cold_report):
        problems.append("control %s cold report digest does not match" % kind)
    cold_reference = item.get("cold_reference") or {}
    if not _check_observation(cold_reference.get("observation"),
                              cold_reference.get("observation_manifest"),
                              "control %s independent cold reference" % kind,
                              problems, blobs, require_manifest=require_manifest):
        return None
    if _semantic_observation(first.get("observation")) != _semantic_observation(
            cold_reference.get("observation")):
        reasons_cold = "the cold controlled run disagrees with an independent native reference"
    else:
        reasons_cold = ""

    first_prestate = item.get("first_prestate_sha256")
    first_manifest = item.get("first_prestate_manifest")
    if not _is_sha(first_prestate) or not isinstance(first_manifest, Mapping) \
            or not first_manifest:
        unresolved.append("control %s: cold pre-state is unavailable" % kind)
        return None
    try:
        if evidence.prestate_digest_from_manifest(first_manifest) != first_prestate:
            problems.append("control %s cold pre-state does not reconstruct" % kind)
    except evidence.EvidenceError as error:
        problems.append("control %s cold pre-state is malformed: %s" % (kind, error))
        return None
    if blobs is not None:
        problems.extend("control %s cold pre-state: %s" % (kind, problem)
                        for problem in evidence.verify_blobs(first_manifest, blobs))

    attempts = item.get("attempts")
    if not isinstance(attempts, list):
        problems.append("control %s has no retained attempts" % kind)
        return None
    phases = {attempt.get("phase") for attempt in attempts if isinstance(attempt, Mapping)}
    required_phases = {"cold", "cold-reference", "reference", "delivered"}
    if not required_phases <= phases:
        problems.append("control %s has incomplete original attempts" % kind)
        return None
    delivered_attempt = next((attempt for attempt in attempts
                              if attempt.get("phase") == "delivered"), None)
    second = item.get("second") or {}
    reference = item.get("reference") or {}
    if delivered_attempt.get("delivered_stdout_sha256") != (
            second.get("observation") or {}).get("stdout_sha256"):
        problems.append("control %s attempt delivered stream is not the observation" % kind)
    # B10.3: the original report bytes must reproduce the cold and the delivered
    # observation, including the reuse decision. Agreement between two summaries
    # is not a reconstruction.
    report_decisions = {}
    report_problems: List[str] = []

    def note(message):
        problems.append(message)
        report_problems.append(message)

    for phase, recorded in (("cold", first.get("observation")),
                            ("delivered", second.get("observation"))):
        retained = next((attempt for attempt in attempts
                         if attempt.get("phase") == phase), None)
        if recorded is None or retained is None:
            continue
        try:
            parsed = parse_report(bytes.fromhex(retained.get("stdout_hex") or ""))
        except (ValueError, AdapterError):
            note("control %s %s attempt report is not parseable"
                 % (kind, phase))
            continue
        report_decisions[phase] = parsed.reused
        if hashlib.sha256(parsed.stdout).hexdigest() != recorded.get("stdout_sha256"):
            note("control %s %s report stdout contradicts the observation"
                 % (kind, phase))
        if hashlib.sha256(parsed.stderr).hexdigest() != recorded.get("stderr_sha256"):
            note("control %s %s report stderr contradicts the observation"
                 % (kind, phase))
        if parsed.exit_code != recorded.get("exit_status"):
            note("control %s %s report exit contradicts the observation"
                 % (kind, phase))
        if hashlib.sha256(bytes.fromhex(retained.get("stdout_hex") or "")).hexdigest() \
                != retained.get("stdout_sha256"):
            note("control %s %s attempt bytes do not match their digest"
                 % (kind, phase))
        if retained.get("delivered_stdout_sha256") != recorded.get("stdout_sha256"):
            note("control %s %s attempt delivered stream contradicts the "
                 "observation" % (kind, phase))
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
        if blobs is not None:
            problems.extend("control %s %s: %s" % (kind, name, problem)
                            for problem in evidence.verify_blobs(manifest, blobs))

    oracle_state = _recompute_oracle(second["observation"], reference["observation"],
                                     prestate, reference_prestate)
    reused = item.get("second", {}).get("reused")
    if not isinstance(reused, bool):
        problems.append("control %s has no boolean reuse flag" % kind)
        return None
    # B10.3: the claimed reuse flag must be the decision its original report
    # carries. A flag taken from the summary alone is not evidence.
    delivered_report_reused = report_decisions.get("delivered")
    if delivered_report_reused is None:
        problems.append("control %s delivered report is not reconstructable" % kind)
    elif delivered_report_reused is not reused:
        problems.append("control %s delivered report reuse decision contradicts the "
                        "control summary" % kind)
    if report_decisions.get("cold") is not False and "cold" in report_decisions:
        problems.append("control %s cold report claims reuse" % kind)
    expected_reuse = not kind.startswith("forced_miss")
    reasons = []
    if reused != expected_reuse:
        reasons.append("reuse flag %r != %r" % (reused, expected_reuse))
    if oracle_state != "PASS":
        reasons.append("reconstructed observation is %s" % oracle_state)

    if not kind.startswith("forced_miss"):
        # B10.3/B9.4: an observed-reuse control must also produce its claimed
        # cold decision and its executable/runtime identity from retained bytes.
        _check_observed_reuse_cold_report(
            item, kind, problems, unresolved,
            expected_binary_sha256=expected_binary_sha256,
            expected_runtime_identity_sha256=expected_runtime_identity_sha256)

    # B12.1/B10.3/R16-B2: every registered control kind passes the same gate.
    # The expected reuse behaviour of a control is separate from whether a
    # correctness violation is established. A violation is established only
    # when the one local validator accepts both sides of the claim.
    if reused and oracle_state == "FAIL":
        consistent, detail = _control_correctness_evidence(
            item, kind, second.get("observation"), reference.get("observation"),
            report_decisions, report_problems, raw_attempts, blobs)
        if not consistent:
            problems.append(
                "control %s claims a correctness violation its evidence does "
                "not establish: %s"
                % (kind, "; ".join(detail) if detail else "contradictory report"))
            return None
        return ControlObservation(
            kind=kind, name=item.get("name") or kind, reused=True,
            ok=False, oracle=oracle_state, evidence_ok=False,
            correctness_violation=True,
            reason="observed reuse of a failing result")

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
        explanation_id = (explanation.get("id") or explanation.get("execution_id")
                          if isinstance(explanation, Mapping) else None)
        if explanation_id is None and isinstance(identity, Mapping):
            explanation_id = (identity.get("id")
                              or identity.get("execution_id"))
        if explanation_id != item.get("cold_execution_id"):
            problems.append(
                "control %s: explanation is not bound to the recorded cold execution"
                % kind)
            return None
        raw_hex = item.get("cold_report_raw_hex")
        if not isinstance(raw_hex, str):
            unresolved.append("control %s: original cold report bytes are unavailable" % kind)
            return None
        try:
            raw_report = json.loads(bytes.fromhex(raw_hex))
        except (ValueError, json.JSONDecodeError) as error:
            problems.append("control %s: original cold report is malformed: %s"
                            % (kind, error))
            return None
        cold_summary = item.get("cold_report") or {}
        if raw_report.get("execution_id") != cold_summary.get("execution_id"):
            problems.append("control %s: cold report bytes disagree with the summary" % kind)
            return None
        # B10.3: the claimed cold decision is rebuilt from the original report
        # bytes. A summary that the retained bytes do not produce is refused.
        summary_decision = cold_summary.get("decision")
        cache = raw_report.get("cache_decision")
        if (not isinstance(summary_decision, Mapping)
                or not isinstance(cache, Mapping)
                or raw_report.get("kind") not in ("Executed", "Reused")):
            problems.append("control %s: cold report decision is not reconstructable"
                            % kind)
            return None
        reconstructed_decision = {
            "kind": "reused" if raw_report["kind"] == "Reused" else "executed",
            "cache_decision": cache.get("decision"),
            "decision_reason": str(cache.get("reason", "")),
            "classification": raw_report.get("classification"),
            "eligible_for_reuse": raw_report.get("eligible_for_reuse"),
        }
        if reconstructed_decision != dict(summary_decision):
            problems.append("control %s: cold report decision contradicts its original "
                            "bytes" % kind)
            return None
        # B9.4: three distinct identities, bound to retained evidence rather
        # than to fields the production CLI report does not emit.
        if not _check_invocation_identities(item, "control %s" % kind, identity,
                                            problems, expected_binary_sha256,
                                            expected_runtime_identity_sha256,
                                            command=list(spec.tokens)):
            return None
        explain_hex = item.get("explain_bytes_hex")
        if not isinstance(explain_hex, str):
            unresolved.append("control %s: original explanation bytes are unavailable" % kind)
            return None
        try:
            explain_bytes = bytes.fromhex(explain_hex)
            retained_explanation = json.loads(explain_bytes)
        except (ValueError, json.JSONDecodeError) as error:
            problems.append("control %s: explanation bytes are malformed: %s" % (kind, error))
            return None
        canonical_sha = evidence.manifest_sha256(explanation)
        if item.get("explain_sha256") != canonical_sha:
            problems.append("control %s: canonical explanation digest does not match" % kind)
            return None
        raw_sha = hashlib.sha256(explain_bytes).hexdigest()
        if not item.get("explain_raw_sha256"):
            problems.append("control %s: raw explanation digest is missing" % kind)
            return None
        if item.get("explain_raw_sha256") != raw_sha:
            problems.append("control %s: raw explanation bytes do not match" % kind)
            return None
        if retained_explanation != explanation:
            problems.append("control %s: explanation bytes disagree with the record" % kind)
            return None
        raw_command = (explanation.get("command")
                       or (identity.get("command")
                           if isinstance(identity, Mapping) else None))
        explanation_command = _decoded_command(raw_command)
        if explanation_command != cold_summary.get("argv"):
            unresolved.append("control %s: explanation command identity is unavailable" % kind)
            return None
        if isinstance(identity, Mapping):
            if _decoded_command(identity.get("argv")) not in (
                    None, cold_summary.get("argv")):
                problems.append("control %s: explanation argv disagrees with the cold report"
                                % kind)
                return None
            if identity.get("cwd") not in (None, item.get("cold_cwd")):
                problems.append("control %s: explanation cwd disagrees with the cold report"
                                % kind)
                return None
        explanation_env = (explanation.get("environment_sha256")
                           or (identity.get("environment_sha256")
                               if isinstance(identity, Mapping) else None))
        identity_env = (_environment_identity_map(identity.get("environment"))
                        if isinstance(identity, Mapping) else None)
        if identity_env is not None:
            keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
                    "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
            payload = {key: identity_env.get(key, "") for key in keys}
            reconstructed = hashlib.sha256(json.dumps(
                payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            if explanation_env is not None and explanation_env != reconstructed:
                problems.append("control %s: explanation environment digest contradicts "
                                "the retained environment" % kind)
                return None
            explanation_env = reconstructed
        if isinstance(identity, Mapping):
            for required in ("executable_hash", "argv", "cwd", "environment",
                             "runtime_identity"):
                if identity.get(required) in (None, "", [], {}):
                    problems.append("control %s: explanation identity lacks %s"
                                    % (kind, required))
                    return None
        if explanation_env is None:
            unresolved.append("control %s: production does not expose an environment identity"
                              % kind)
            return None
        if explanation_env != cold_summary.get("environment_sha256"):
            problems.append("control %s: explanation environment disagrees with the cold report"
                            % kind)
            return None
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
        mutation = item.get("mutation")
        if not isinstance(mutation, Mapping):
            unresolved.append("control %s: exact mutation evidence is unavailable" % kind)
            return None
        mutated_path = mutation.get("path")
        before_sha = mutation.get("before_sha256")
        after_sha = mutation.get("after_sha256")
        if mutated_path not in spec.mutates or not _is_sha(before_sha) \
                or not _is_sha(after_sha) or before_sha == after_sha:
            reasons.append("the registered mutation is not reconstructed")
        for name, expected in (("before_manifest", before_sha),
                               ("after_manifest", after_sha)):
            manifest = mutation.get(name)
            if not isinstance(manifest, Mapping) or not manifest:
                unresolved.append("control %s: mutation %s is unavailable" % (kind, name))
                return None
            manifest_problems = evidence.validate_manifest(manifest)
            if manifest_problems:
                problems.append("control %s mutation %s is malformed: %s"
                                % (kind, name, "; ".join(manifest_problems)))
                return None
            if evidence.entry_content_sha256(manifest, mutated_path) != expected:
                reasons.append("mutation %s does not match the retained bytes" % name)
            if blobs is not None:
                problems.extend("control %s mutation %s: %s" % (kind, name, problem)
                                for problem in evidence.verify_blobs(manifest, blobs))
        before_manifest = mutation.get("before_manifest") or {}
        after_manifest = mutation.get("after_manifest") or {}
        if before_manifest != first_manifest:
            reasons.append("mutation before-manifest is not the complete pristine pre-state")
        before_entries = {entry.get("path"): entry for entry in
                          before_manifest.get("entries", ())}
        after_entries = {entry.get("path"): entry for entry in
                         after_manifest.get("entries", ())}
        if set(before_entries) != set(after_entries):
            reasons.append("mutation changed the set of filesystem entries")
        for path, entry in before_entries.items():
            if path != mutated_path and after_entries.get(path) != entry:
                reasons.append("mutation changed unrelated entry %s" % path)
        if blobs is not None:
            try:
                before_bytes = blobs.get(before_sha)
                after_bytes = blobs.get(after_sha)
            except evidence.EvidenceError as error:
                reasons.append("mutation bytes are unavailable: %s" % error)
            else:
                lines = before_bytes.splitlines(keepends=True)
                expected_after = b"mutated-selected-line\n" + b"".join(lines[1:])
                if after_bytes != expected_after:
                    reasons.append("mutation is not the exact registered transformation")
        if evidence.entry_content_sha256(
                item.get("reference_prestate_manifest") or {}, mutated_path) != after_sha:
            reasons.append("the delivered pre-state is not the mutated pre-state")
        if after_manifest != (item.get("reuse_prestate_manifest") or {}):
            reasons.append("mutation after-manifest is not the actual reuse pre-state")
        if after_manifest != (item.get("reference_prestate_manifest") or {}):
            reasons.append("mutation after-manifest is not the actual reference pre-state")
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
        if any(entry.get("path") == output_path for entry in
               (item.get("reuse_prestate_manifest") or {}).get("entries", ())):
            reasons.append("%s existed in the verified pre-state" % output_path)
    reasons = ([reasons_cold] if reasons_cold else []) + reasons
    try:
        return ControlObservation(
            kind=kind,
            name=item.get("name") or kind,
            reused=reused,
            ok=(reused == expected_reuse and oracle_state == "PASS" and not reasons),
            oracle=oracle_state,
            evidence_ok=not reasons,
            correctness_violation=False,
            reason="; ".join(reasons) if reasons else "control evidence reconstructed",
        )
    except DecisionError as error:
        problems.append("control %s is not usable: %s" % (kind, error))
        return None


def _reconstruct_controls(controls, problems: List[str], blobs=None,
                          *, require_manifest: bool = False,
                          expected_binary_sha256: Optional[str] = None,
                          expected_runtime_identity_sha256: Optional[str] = None,
                          attempts=None):
    observations: List[ControlObservation] = []
    unresolved: List[str] = []
    if controls is None:
        return observations, ["control results were not supplied"], unresolved
    seen = set()
    for item in controls:
        kind = item.get("kind") if isinstance(item, Mapping) else None
        rows = None
        if attempts is not None:
            rows = [row for row in attempts if isinstance(row, Mapping)
                    and row.get("scope") == "control" and row.get("control") == kind]
        observation = _control_observation(item, problems, blobs, unresolved,
                                           require_manifest=require_manifest,
                                           expected_binary_sha256=expected_binary_sha256,
                                           expected_runtime_identity_sha256=(
                                               expected_runtime_identity_sha256),
                                           raw_attempts=rows)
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
           production: bool = False,
           expected_binary_sha256: Optional[str] = None,
           expected_runtime_identity_sha256: Optional[str] = None,
           attempts=None, schedule=None, faults=None, status=None,
           contract_references=None, expected_path=None,
           authenticated=None) -> VerificationReport:
    if scope not in ("pilot", "full"):
        raise VerificationError("unknown scope: %r" % (scope,))
    if production and (not _is_sha(expected_binary_sha256)
                       or not _is_sha(expected_runtime_identity_sha256)):
        # R15-B4: a production verification entry point has no authenticated
        # identities to compare against, so it refuses instead of admitting
        # evidence it cannot bind.
        raise VerificationError(
            "production verification requires the authenticated engine and "
            "runtime identity digests")
    if production and attempts is None:
        # R16-B4: a production-marked secondary verification cannot proceed on
        # caller-supplied digests and summary records alone. The original
        # attempt evidence is what the local correctness validator rebuilds.
        raise VerificationError(
            "production verification requires the original attempt evidence")
    if production and (faults is None or status is None or schedule is None):
        # R18-B2: economic admissibility is derived only from evidence that
        # passed the complete bundle reconciliation. A correctness-specific
        # validator is not a substitute for that boundary.
        raise VerificationError(
            "production verification requires the complete run evidence: "
            "attempts, faults, final status and schedule")
    if production and (blobs is None or not require_blobs or not require_manifests):
        # R19-B2: the primary and secondary production boundaries use one
        # evidence policy. Original blobs and manifest verification are not
        # optional because the caller forgot to ask for them.
        raise VerificationError(
            "production verification requires the original blob store and "
            "manifest verification")
    if production:
        # R21-B2: the secondary boundary accepts only the context the primary
        # grant boundary authenticated. A caller-supplied header that agrees
        # with the evidence is consistent, not authorized.
        authorized = _authorized_snapshot(authenticated)
        # R22-B1: the authority is the snapshot the grant boundary retained, not
        # the fields of the caller's object. A frozen dataclass still permits
        # ``dataclasses.replace`` and the token is an ordinary constructor field,
        # so a copied or replaced context that keeps the token would otherwise
        # carry its authorisation to new contents. The snapshot stays
        # authoritative, and the effective authorisation fields checked below
        # must still equal it. This is not a comparison of every field of the
        # context object; only the fields this boundary enforces.
        if (authenticated.scope != authorized.scope
                or authenticated.environment_fingerprint
                != authorized.environment_fingerprint
                or authenticated.binary_sha256 != authorized.binary_sha256
                or authenticated.runtime_identity_sha256
                != authorized.runtime_identity_sha256
                or authenticated.path != authorized.path
                or authenticated.expected_trials != authorized.scheduled_trials
                or _schedule_binding(authenticated.schedule)
                != authorized.schedule):
            raise VerificationError(
                "the authenticated run context was modified after authentication")
        if authorized.scope != scope:
            raise VerificationError(
                "the authenticated context scope does not match the verified scope")
        if authorized.environment_fingerprint != expected_environment:
            raise VerificationError(
                "the verified environment is not the authenticated environment")
        if authorized.binary_sha256 != expected_binary_sha256:
            raise VerificationError(
                "the verified engine digest is not the authenticated binary")
        if authorized.runtime_identity_sha256 != expected_runtime_identity_sha256:
            raise VerificationError(
                "the verified runtime identity is not the authenticated identity")
        if authorized.path != expected_path:
            raise VerificationError(
                "the verified PATH is not the authenticated environment PATH")
        if _population_digest(population) != authorized.population_digest:
            raise VerificationError(
                "the verified population is not the authenticated population")
        if _population_binding(population) != authorized.population_binding:
            # R23-B1: the declared data and manifest can stay identical while a
            # derived classification changes, because ``Population`` reads family
            # and contract attribution from ``self._by_id``. The classification
            # reconstructed at the grant boundary is authoritative.
            raise VerificationError(
                "the verified population classification is not the authenticated "
                "population")
        # R23-B1/R24-B1: score against the snapshot's private reconstruction,
        # never against the caller's argument or the context the caller holds.
        population = authorized.population
        if not isinstance(schedule, (list, tuple)):
            raise VerificationError(
                "production verification requires the authenticated schedule")
        if _schedule_binding(schedule) != authorized.schedule:
            raise VerificationError(
                "the verified schedule is not the authenticated schedule")
        # R23-B1: the per-workload trial count and the repetition count come from
        # the authenticated schedule. The header's expected_trials counts
        # scheduled entries, so it is never compared with the per-workload count.
        # ``authorized.schedule`` is the immutable binding: one tuple of
        # (workload, n, trial, arms) per scheduled entry.
        schedule_ns = {entry[1] for entry in authorized.schedule}
        if len(schedule_ns) != 1:
            raise VerificationError(
                "the authenticated schedule does not name one repetition count")
        authorized_n = schedule_ns.pop()
        per_workload: Dict[Tuple[str, int], int] = {}
        for entry in authorized.schedule:
            key = (entry[0], entry[1])
            per_workload[key] = per_workload.get(key, 0) + 1
        if len(set(per_workload.values())) != 1:
            raise VerificationError(
                "the authenticated schedule does not name one per-workload trial "
                "count")
        authorized_trials = next(iter(per_workload.values()))
        if n is not None and n != authorized_n:
            raise VerificationError(
                "the verified repetition count is not the authenticated schedule")
        n = authorized_n
        expected_trials = authorized_trials
        # R22-B2: host-probe coverage is mandatory and derived from the
        # authenticated schedule, not from the caller's argument. A caller
        # cannot omit it or weaken it, and break-even inherits this boundary
        # because it verifies through this entry point.
        required_host_samples = len(authorized.schedule) + 1
        if expected_host_samples is None:
            expected_host_samples = required_host_samples
        elif expected_host_samples != required_host_samples:
            raise VerificationError(
                "production verification requires %d host probe timings from the "
                "authenticated schedule, not %d"
                % (required_host_samples, expected_host_samples))
        for attempt in attempts:
            if not isinstance(attempt, Mapping) \
                    or attempt.get("scope", "trial") != "trial":
                continue
            identity = attempt.get("identity")
            retained = (identity.get("environment")
                        if isinstance(identity, Mapping) else None)
            coordinate = (attempt.get("workload_id"), attempt.get("n"),
                          attempt.get("trial"), attempt.get("arm"),
                          attempt.get("index"))
            if not isinstance(retained, Mapping) \
                    or not isinstance(identity.get("cwd"), str):
                raise VerificationError(
                    "original attempt %r retains no execution identity"
                    % (coordinate,))
            if retained.get("PATH") != expected_path:
                raise VerificationError(
                    "original attempt %r does not retain the approved PATH"
                    % (coordinate,))
    if n is None:
        n = PILOT_REPETITIONS if scope == "pilot" else FULL_N
    if scope == "pilot" and n != PILOT_REPETITIONS:
        raise VerificationError("the pilot gate is registered at N=%d" % PILOT_REPETITIONS)
    if n not in REPETITIONS:
        raise VerificationError("unregistered repetition count: %r" % (n,))

    expected_ids = tuple(sorted(population.scope_ids(scope)))
    expected = set(expected_ids)
    required_contracts: List[str] = []
    if production:
        # R19-B2: the required controlled-contract set comes from the registered
        # population and scope, not from the caller's mapping.
        required_contracts = sorted({
            population.contract_of(item) for item in expected_ids
            if population.contract_of(item) != "native"})
        if required_contracts:
            if not isinstance(contract_references, Mapping):
                raise VerificationError(
                    "production verification requires controlled-contract reference "
                    "evidence: %s" % ", ".join(required_contracts))
            missing = [contract for contract in required_contracts
                       if not isinstance(contract_references.get(contract), Mapping)]
            if missing:
                raise VerificationError(
                    "production verification has no contract reference evidence "
                    "for: %s" % ", ".join(missing))
            if not isinstance(expected_path, str) or not expected_path:
                raise VerificationError(
                    "production verification requires the approved PATH to bind "
                    "controlled-contract evidence")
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

    if production:
        # R18-B2: reuse the one complete reconciliation boundary. It covers all
        # three arms, the control attempt groups, the attempt durations, the
        # faults, the final status and the schedule.
        problems.extend(_reconcile_attempts(
            records, attempts, faults, status, schedule, controls=controls,
            contract_references=contract_references))
        for contract in required_contracts:
            # R19-B2: raw-to-embedded reconciliation is not semantic
            # reconstruction. The secondary boundary reuses the existing
            # contract verifier instead of a second implementation.
            item = contract_references[contract]
            if item.get("failed"):
                failed = item.get("failed")
                problems.append(
                    "contract reference failed for %s: %s"
                    % (contract, ", ".join(failed)
                       if isinstance(failed, (list, tuple)) else failed))
            _verify_contract_reference(
                item, contract, problems, blobs,
                expected_binary_sha256=expected_binary_sha256,
                expected_runtime_identity_sha256=expected_runtime_identity_sha256,
                expected_path=expected_path)
    if attempts is not None and (production or established_incorrect):
        # R16-B3/R17-B3: the local validator is the only source of an
        # established incorrect hit. A production-marked secondary verification
        # also reconciles the complete original attempt evidence first, so it
        # cannot derive admissible results from missing or incomplete attempts.
        if production and not attempts:
            problems.append("production evidence has no original attempt records")
        local_hits, local_excluded = _local_correctness_findings(
            records, attempts, blobs, schedule, faults)
        if production:
            for reason in local_excluded:
                problems.append("original attempt evidence is not complete: %s"
                                % reason)
        if established_incorrect:
            verified = {hit[0] for hit in local_hits}
            unsupported = established_incorrect - verified
            if unsupported:
                problems.append(
                    "incorrect-hit claim(s) without supporting local evidence: %s"
                    % ", ".join(sorted(unsupported)))
                problems.extend(local_excluded)
            established_incorrect = established_incorrect & verified
    incorrect = sorted(established_incorrect)
    correctness = (Decision(CORRECTNESS_FAILURE,
                            "established incorrect hit(s): %s" % ", ".join(incorrect))
                   if incorrect else None)
    if problems:
        # B12.1: available control correctness is established before a
        # structural failure can hide an incorrect reuse.
        early_controls, _, _ = _reconstruct_controls(
            controls, problems, blobs, require_manifest=require_manifests,
            expected_binary_sha256=expected_binary_sha256,
            expected_runtime_identity_sha256=expected_runtime_identity_sha256,
            attempts=attempts)
        early_incorrect = [item for item in early_controls
                           if item.correctness_violation]
        if early_incorrect:
            incorrect = sorted(set(incorrect) | {"control:%s" % item.kind
                                                 for item in early_incorrect})
            if correctness is None:
                correctness = Decision(
                    CORRECTNESS_FAILURE,
                    "control correctness failure: %s"
                    % "; ".join("%s: %s" % (item.name, item.reason)
                                for item in early_incorrect))
            else:
                correctness = Decision(
                    CORRECTNESS_FAILURE,
                    "%s; control correctness failure: %s"
                    % (correctness.reason,
                       "; ".join("%s: %s" % (item.name, item.reason)
                                 for item in early_incorrect)))
        return VerificationReport(False, tuple(problems), False, None,
                                  correctness or Decision(
                                      "INCOMPLETE", "evidence is structurally incomplete"),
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
        trial_guard_measured = all(
            item.get("guard_measured") is True
            for workload in expected_ids
            for item in per_trial[(workload, trial)]["tracejit"])
        rows.append(reporting.trial_row(
            baseline_total=baseline, controlled_total=controlled,
            eligible_baseline=eligible_baseline, guard_total=trial_guard,
            conditional=conditional,
            strata={name: (value[0], value[1]) for name, value in strata.items()},
            guard_measured=trial_guard_measured))
        if trial_guard_measured:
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
        controls, problems, blobs, require_manifest=require_manifests,
        expected_binary_sha256=expected_binary_sha256,
        expected_runtime_identity_sha256=expected_runtime_identity_sha256,
        attempts=attempts)
    host_stable, host_drift, host_incomplete = _reconstruct_host(
        host_stability, problems, expected_host_samples)
    # B12.1: only observed reuse of a failing result is a correctness failure.
    # A failed control with ineffective mutation, invalid construction or
    # incomplete evidence is a pilot gate or incomplete result, not an
    # established incorrect hit.
    control_correctness = [item for item in control_observations
                           if item.correctness_violation]
    control_incorrect = tuple("control:%s" % item.kind for item in control_correctness)
    if control_incorrect:
        # B12.1: a control-derived correctness failure survives every later
        # structural return with its identifier.
        incorrect.extend(control_incorrect)
    if control_correctness and correctness is None:
        correctness = Decision(
            CORRECTNESS_FAILURE,
            "control correctness failure: %s"
            % "; ".join("%s: %s" % (item.name, item.reason)
                        for item in control_correctness))
    if problems:
        return VerificationReport(False, tuple(problems), coverage_complete, None,
                                  correctness or Decision(
                                      "INCOMPLETE", "evidence is structurally incomplete"),
                                  tuple(excluded), incorrect_hits=tuple(incorrect))

    control_failures = ["%s: %s" % (item.name, item.reason)
                        for item in control_observations if not item.ok]
    if not host_stable:
        control_failures.append("host stability gate failed: drift %.6f" % (host_drift or 0.0))
    report["break_even"] = reporting.break_even({})

    guard_complete = report["guard_complete"]
    totals = {
        "s_net": s_net,
        "s_net_lower": lower,
        "s_net_upper": upper,
        "smax_guard": smax_guard,
        "guard_cost_ns": (float(guard_total)
                          if guard_complete and rows else None),
        "controlled_total_ns": float(controlled_total),
        "trials": float(len(s_net_values)),
        "admissible": not (incomplete or missing_controls or unresolved_controls
                           or host_incomplete or incorrect or control_incorrect
                           or control_failures or not host_stable or problems),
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
            incorrect_hits=tuple(dict.fromkeys(tuple(incorrect) + control_incorrect)),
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

    if n != DECISION_REPETITIONS:
        # B12.3: a complete per-N measurement is not a full-study decision.
        # Return its reconstructed totals so break-even can use the whole grid.
        return VerificationReport(
            ok=True, problems=(), coverage_complete=coverage_complete,
            evidence=None, decision=None, excluded=tuple(excluded),
            totals=totals, incorrect_hits=tuple(incorrect),
            reporting=report)

    net_evidence = _issue_evidence(
        provenance="raw-records",
        trials=expected_trials,
        n=n,
        coverage_complete=coverage_complete,
        incorrect_hits=tuple(dict.fromkeys(tuple(incorrect) + control_incorrect)),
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


def _is_retry_index(value) -> bool:
    """R21-B1: a retry index is an exact integer. ``False`` and ``0.0`` are not."""
    return isinstance(value, int) and not isinstance(value, bool)


def _retry_authorization(key, candidates, faults):
    """R21-B1: exactly one fault record authorizes exactly one retry.

    An authorization is unambiguous only when the evidence has one failed
    retry-zero process attempt and one fault record for it. The record must
    name that attempt, carry the exact integer retry zero, authorize the
    reattempt and give a reason. A second failed attempt, a second record, an
    unexplained record, or a record that names the same attempt at another
    invocation coordinate makes the authorization ambiguous, and ambiguity
    authorizes nothing.

    Returns ``(problems, authorized_attempt_ids)``.
    """
    problems: List[str] = []
    failed_process = [item for item in candidates
                      if isinstance(item, Mapping)
                      and item.get("phase") == "process"
                      and item.get("failed") is True]
    for item in failed_process:
        # R21-B1: ``False == 0`` and ``0.0 == 0`` are not retry zero.
        if not _is_retry_index(item.get("retry")):
            problems.append("%r failed attempt has a non-integer retry %r"
                            % (key, item.get("retry")))
            return problems, set()
    supported = [item for item in failed_process if item.get("retry") == 0]
    if not supported:
        problems.append("%r retry 1 has no failed process attempt at retry 0" % (key,))
        return problems, set()
    if len(supported) > 1:
        # R20-B1: two failed attempts make the retry support ambiguous. Picking
        # the one the fault happens to name would hide the other attempt.
        problems.append("%r retry 1 has %d failed process attempts at retry 0"
                        % (key, len(supported)))
        return problems, set()
    failed = supported[0]
    attempt_id = failed.get("attempt_id")
    if not isinstance(attempt_id, str) or not attempt_id:
        problems.append(
            "%r failed attempt at retry 0 has no valid identity" % (key,))
        return problems, set()
    located = []
    contradictory = []
    for fault in faults or ():
        if not isinstance(fault, Mapping) or "abort" in fault:
            continue
        coordinate = (fault.get("workload_id"), fault.get("n"),
                      fault.get("trial"), fault.get("arm"), fault.get("index"))
        if coordinate == key:
            located.append(fault)
        elif fault.get("attempt_id") == attempt_id:
            # R21-B1: the fault log names the supporting attempt somewhere
            # else. The reconciler sees both records; the local helper must not
            # authorize on the coordinate that happens to suit it.
            contradictory.append(fault)
    if contradictory:
        problems.append(
            "%r fault record names its failed attempt at another invocation "
            "coordinate" % (key,))
        return problems, set()
    if not located:
        problems.append(
            "%r failed attempt at retry 0 has no fault record" % (key,))
        return problems, set()
    if len(located) > 1:
        # R20-B1: two records are not authorization, whether they name the same
        # attempt or competing attempts.
        problems.append("%r has duplicate fault records for one failed attempt"
                        % (key,))
        return problems, set()
    fault = located[0]
    named = fault.get("attempt_id")
    if not isinstance(named, str) or not named:
        problems.append("%r fault record has no attempt identity" % (key,))
        return problems, set()
    if named != attempt_id:
        problems.append(
            "%r fault record names no failed retry-0 process attempt" % (key,))
        return problems, set()
    if "retry" not in fault:
        problems.append(
            "%r fault record does not name the retry-zero attempt" % (key,))
        return problems, set()
    if not _is_retry_index(fault.get("retry")):
        problems.append("%r fault record has a non-integer retry %r"
                        % (key, fault.get("retry")))
        return problems, set()
    if fault.get("retry") != 0:
        problems.append(
            "%r fault record does not name the retry-zero attempt" % (key,))
        return problems, set()
    if fault.get("reattempted") is not True:
        problems.append(
            "%r fault record does not authorize the reattempt" % (key,))
        return problems, set()
    reason = fault.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        problems.append("%r fault record has no failure reason" % (key,))
        return problems, set()
    return problems, {attempt_id}


def _reconcile_attempts(records: Sequence[dict], attempts: Sequence[dict],
                        faults: Sequence[dict], status: Mapping,
                        schedule: Sequence, controls=None,
                        contract_references=None) -> List[str]:
    """Reconcile original attempts, faults and final status with the schedule."""
    problems: List[str] = []
    if status.get("status") != "complete":
        problems.append("the run did not record a complete final status")
    if status.get("aborted") not in (False, None):
        problems.append("the run recorded an abort")
    if status.get("trials") != len(records):
        problems.append("the final status trial count does not match the records")
    if any(isinstance(item, Mapping) and "abort" in item for item in faults):
        problems.append("the infrastructure fault log contains an abort record")
    expected = [(entry.workload_id, entry.n, entry.trial) for entry in schedule]
    actual = [(record.get("workload_id"), record.get("n"), record.get("trial"))
              for record in records]
    if actual != expected:
        problems.append("trial records are not in the exact registered schedule order")
    expected_keys = set()
    for record in records:
        for arm in ("native", "fresh", "tracejit"):
            for invocation in record.get(arm, ()):
                expected_keys.add((record.get("workload_id"), record.get("n"),
                                   record.get("trial"), arm,
                                   invocation.get("index")))
    grouped: Dict[tuple, List[Mapping]] = {}
    control_grouped: Dict[str, List[Mapping]] = {}
    contract_grouped: Dict[str, List[Mapping]] = {}
    attempt_ids = set()
    for attempt in attempts:
        if not isinstance(attempt, Mapping):
            problems.append("raw attempt record is not an object")
            continue
        scope = attempt.get("scope", "trial")
        if scope == "control":
            control_grouped.setdefault(attempt.get("control"), []).append(attempt)
            continue
        if scope == "contract-reference":
            study = attempt.get("reference_study") or attempt.get("contract")
            contract_grouped.setdefault(study, []).append(attempt)
            continue
        key = (attempt.get("workload_id"), attempt.get("n"), attempt.get("trial"),
               attempt.get("arm"), attempt.get("index"))
        if key not in expected_keys:
            problems.append("attempt %r is outside the registered schedule" % (key,))
            continue
        attempt_id = attempt.get("attempt_id")
        if not isinstance(attempt_id, str) or not attempt_id:
            problems.append("attempt %r has no unique attempt id" % (key,))
        elif attempt_id in attempt_ids:
            problems.append("duplicate attempt id %r" % (attempt_id,))
        else:
            attempt_ids.add(attempt_id)
        grouped.setdefault(key, []).append(attempt)
        if attempt.get("process_observed"):
            for name in ("stdout_hex", "stderr_hex"):
                value = attempt.get(name)
                if not isinstance(value, str):
                    problems.append("attempt %r does not retain %s" % (key, name))
                    continue
                try:
                    data = bytes.fromhex(value)
                except ValueError:
                    problems.append("attempt %r has malformed %s" % (key, name))
                    continue
                expected_sha = attempt.get(name.replace("_hex", "_sha256"))
                if hashlib.sha256(data).hexdigest() != expected_sha:
                    problems.append("attempt %r %s does not match its bytes"
                                    % (key, name))
    for record in records:
        for arm in ("native", "fresh", "tracejit"):
            for invocation in record.get(arm, ()):
                key = (record.get("workload_id"), record.get("n"),
                       record.get("trial"), arm, invocation.get("index"))
                candidates = grouped.get(key, [])
                # B8.4: the registered attempt multiplicities are exact. One
                # process attempt at the accepted retry, at most one observation
                # attempt and one defect record, and no phase repeated at the
                # same retry. Each retained diagnostic stream is reconstructed
                # from its own original bytes.
                accepted_retry = invocation.get("retry")
                phases = {}
                for item in candidates:
                    phase = item.get("phase")
                    retry = item.get("retry")
                    if phase not in ("process", "observation", "defect"):
                        problems.append(
                            "%r has an unregistered attempt phase %r" % (key, phase))
                        continue
                    if isinstance(retry, bool) or not isinstance(retry, int) \
                            or retry not in (0, 1):
                        problems.append(
                            "%r has an unregistered attempt retry %r" % (key, retry))
                        continue
                    if (retry, phase) in phases:
                        problems.append(
                            "%r repeats the %s attempt at retry %d"
                            % (key, phase, retry))
                        continue
                    phases[(retry, phase)] = item
                    if isinstance(accepted_retry, int) and retry > accepted_retry:
                        problems.append(
                            "%r retains an attempt after its accepted retry" % (key,))
                    _check_retained_diagnostics(item, "%r attempt" % (key,), problems)
                if (accepted_retry, "process") not in phases:
                    problems.append(
                        "%r has no process attempt at its accepted retry" % (key,))
                # B8.4: a retry is only supported by a registered failed attempt
                # and the fault record that names it.
                if accepted_retry == 1:
                    authorization, _ = _retry_authorization(key, candidates, faults)
                    problems.extend(authorization)
                if len([slot for slot in phases if slot[1] == "defect"]) > 1:
                    problems.append("%r retains more than one defect record" % (key,))
                observations = [item for item in candidates
                                if item.get("phase") == "observation"]
                failed_outcome = invocation.get("outcome") in (
                    "harness_failure", "missing_tool")
                if len(observations) != 1:
                    if failed_outcome and len(candidates) == 1:
                        attempt = candidates[0]
                    else:
                        problems.append(
                            "%r needs exactly one observation attempt, found %d"
                            % (key, len(observations)))
                        continue
                else:
                    attempt = observations[0]
                if attempt.get("attempt_id") != invocation.get("attempt_id"):
                    problems.append("%r attempt id does not match the invocation" % (key,))
                if attempt.get("retry") != invocation.get("retry"):
                    problems.append("%r attempt retry does not match" % (key,))
                if attempt.get("duration_ns") != invocation.get("t_ns"):
                    problems.append("%r attempt duration does not match t_ns" % (key,))
                observation = invocation.get("observation") or {}
                # B8.4B: the process stream is the TraceJIT JSON report; the
                # delivered stream is the command output inside that report.
                if not failed_outcome:
                    for name in ("delivered_stdout_sha256", "delivered_stderr_sha256"):
                        if attempt.get(name) != observation.get(name.replace("delivered_", "")):
                            problems.append("%r attempt %s does not match the delivered observation"
                                            % (key, name))
                    if arm in ("native", "fresh"):
                        for name in ("stdout_sha256", "stderr_sha256"):
                            if attempt.get(name) != observation.get(name):
                                problems.append("%r process %s does not match the delivered stream"
                                                % (key, name))
                if attempt.get("diagnostics_sha256") != invocation.get(
                        "diagnostics_sha256"):
                    problems.append("%r attempt diagnostics do not match" % (key,))
                # B8.4: the process and observation records must describe the
                # same invocation, not two independently valid records.
                process_attempt = phases.get((accepted_retry, "process"))
                if process_attempt is not None and process_attempt is not attempt:
                    for name in ("stdout_sha256", "stderr_sha256", "stdout_hex",
                                 "stderr_hex", "exit_status", "diagnostics_sha256",
                                 "prestate_sha256"):
                        if process_attempt.get(name) != attempt.get(name):
                            problems.append("%r process and observation attempts "
                                            "disagree on %s" % (key, name))
                expected_report = (invocation.get("engine_decision") or None
                                   if arm == "tracejit" else None)
                if attempt.get("report") != expected_report:
                    problems.append("%r attempt report does not reconstruct the engine decision"
                                    % (key,))
                if arm == "tracejit" and not failed_outcome and not attempt.get(
                        "stdout_hex"):
                    problems.append("%r successful controlled attempt has no original report"
                                    % (key,))
                if (arm == "tracejit" and isinstance(attempt.get("stdout_hex"), str)
                        and attempt["stdout_hex"]):
                    try:
                        parsed = parse_report(bytes.fromhex(attempt["stdout_hex"]))
                    except (ValueError, AdapterError) as error:
                        problems.append("%r original report is not parseable: %s"
                                        % (key, error))
                    else:
                        if parsed.decision() != expected_report:
                            problems.append("%r stored decision contradicts the original report"
                                            % (key,))
                        if hashlib.sha256(parsed.stdout).hexdigest() != observation.get(
                                "stdout_sha256"):
                            problems.append("%r report stdout contradicts the delivered stream"
                                            % (key,))
                        if hashlib.sha256(parsed.stderr).hexdigest() != observation.get(
                                "stderr_sha256"):
                            problems.append("%r report stderr contradicts the delivered stream"
                                            % (key,))
                        if parsed.exit_code != observation.get("exit_status"):
                            problems.append("%r report exit status contradicts the delivered stream"
                                            % (key,))
                if not attempt.get("process_observed"):
                    problems.append("%r accepted invocation has no process observation"
                                    % (key,))
                failed = invocation.get("outcome") in ("harness_failure", "missing_tool")
                if bool(attempt.get("failed")) != failed:
                    problems.append("%r attempt failure flag does not match the outcome"
                                    % (key,))
    by_id = {item.get("attempt_id"): item for values in grouped.values()
             for item in values}
    for fault in faults:
        if not isinstance(fault, Mapping) or "abort" in fault:
            continue
        key = (fault.get("workload_id"), fault.get("n"), fault.get("trial"),
               fault.get("arm"), fault.get("index"))
        attempt = by_id.get(fault.get("attempt_id"))
        if key not in grouped or attempt is None:
            problems.append("fault record %r has no exact matching attempt" % (key,))
            continue
        if (attempt.get("workload_id"), attempt.get("n"), attempt.get("trial"),
                attempt.get("arm"), attempt.get("index")) != key:
            problems.append("fault record %r names another invocation coordinate" % (key,))
        if not attempt.get("failed") or attempt.get("retry") != fault.get("retry"):
            problems.append("fault record %r does not name its failed attempt" % (key,))
    if controls is not None:
        known_controls = {item.get("kind") for item in controls}
        for unknown in sorted(set(control_grouped) - known_controls):
            problems.append("control attempt group %r is not registered" % (unknown,))
        for item in controls:
            kind = item.get("kind")
            group = control_grouped.get(kind, [])
            for attempt in group:
                # B8.4: diagnostic bytes are validated in every namespace.
                _check_retained_diagnostics(attempt, "control %s attempt" % kind,
                                            problems)
            expected_phases = ["cold", "cold-reference", "reference", "delivered"]
            if item.get("mutated"):
                expected_phases.append("premutation")
            phases = [attempt.get("phase") for attempt in group]
            if sorted(phases) != sorted(expected_phases):
                problems.append("control %s attempt phases are not exact" % kind)
            item_attempts = {attempt.get("attempt_id"): attempt
                             for attempt in item.get("attempts", ())}
            for attempt in group:
                recorded = item_attempts.get(attempt.get("attempt_id"))
                if recorded is None:
                    problems.append("control %s attempt is absent from controls.json" % kind)
                else:
                    for name in ("stdout_sha256", "stderr_sha256"):
                        if attempt.get(name) != recorded.get(name):
                            problems.append("control %s raw attempt %s disagrees"
                                            % (kind, name))
                    for name in ("process_stdout_sha256", "process_stderr_sha256"):
                        if recorded.get(name) != attempt.get(name):
                            problems.append("control %s raw attempt %s disagrees"
                                            % (kind, name))
                    for name in ("delivered_stdout_sha256", "delivered_stderr_sha256",
                                 "diagnostics_sha256", "diagnostics_hex"):
                        if recorded.get(name) != attempt.get(name):
                            problems.append("control %s raw attempt %s disagrees"
                                            % (kind, name))
                    for name in ("stdout_hex", "stderr_hex"):
                        value = recorded.get(name)
                        if not isinstance(value, str):
                            problems.append("control %s recorded attempt has no %s"
                                            % (kind, name))
                            continue
                        try:
                            data = bytes.fromhex(value)
                        except ValueError:
                            problems.append("control %s recorded attempt has malformed %s"
                                            % (kind, name))
                            continue
                        if hashlib.sha256(data).hexdigest() != recorded.get(
                                name.replace("_hex", "_sha256")):
                            problems.append("control %s recorded attempt %s does not match its bytes"
                                            % (kind, name))
                attempt_id = attempt.get("attempt_id")
                if not isinstance(attempt_id, str) or not attempt_id:
                    problems.append("control %s attempt has no identity" % kind)
                elif attempt_id in attempt_ids:
                    problems.append("duplicate attempt id %r" % (attempt_id,))
                else:
                    attempt_ids.add(attempt_id)
                for name in ("stdout_hex", "stderr_hex"):
                    value = attempt.get(name)
                    if not isinstance(value, str):
                        problems.append("control %s attempt has no %s" % (kind, name))
                        continue
                    try:
                        data = bytes.fromhex(value)
                    except ValueError:
                        problems.append("control %s attempt has malformed %s" % (kind, name))
                        continue
                    if hashlib.sha256(data).hexdigest() != attempt.get(
                            name.replace("_hex", "_sha256")):
                        problems.append("control %s attempt %s does not match its bytes"
                                        % (kind, name))
    if contract_references is not None:
        known_contracts = set(contract_references)
        for unknown in sorted(set(contract_grouped) - known_contracts):
            problems.append("contract attempt group %r is not registered" % (unknown,))
        for contract, item in contract_references.items():
            group = contract_grouped.get(contract, [])
            item_attempts = item.get("attempts", ()) if isinstance(item, Mapping) else ()
            if not group:
                problems.append("contract reference %s has no attempts" % contract)
                continue
            expected_ids = {"contract:%s:%s:%s" % (contract, check, side)
                            for check in ("cold_guarded", "verified_reuse",
                                          "content_deoptimises", "environment_misses",
                                          "native_separates")
                            for side in ("run", "reference")}
            actual = {attempt.get("attempt_id"): attempt for attempt in group}
            if set(actual) != expected_ids or len(group) != len(expected_ids):
                problems.append("contract reference %s attempts are not exact" % contract)
            embedded = {item.get("attempt_id"): item
                        for item in item_attempts}
            for attempt_id, attempt in actual.items():
                other = embedded.get(attempt_id)
                if other is None:
                    problems.append("contract attempt %s is absent from the embedded "
                                    "evidence" % attempt_id)
                else:
                    # B10.3: the original attempt and the embedded evidence
                    # must agree on the registered execution mechanism, the
                    # delivered output, the status and the reported decision,
                    # not only on the raw report bytes.
                    for field in ("execution", "stdout_hex", "stderr_hex", "report",
                                  "delivered_stdout_sha256", "delivered_stderr_sha256",
                                  "exit_status", "invoked_contract", "check", "side",
                                  "process_observed", "target_executable",
                                  "runtime_identity_algorithm", "runtime_identity_sha256"):
                        if attempt.get(field) != other.get(field):
                            problems.append("contract attempt %s %s disagrees with the "
                                            "embedded evidence" % (attempt_id, field))
                    block = ((item.get("checks") or {}).get(attempt.get("check"))
                             or {}).get("evidence") or {}
                    if attempt.get("cache_root") != block.get("cache_root"):
                        problems.append("contract attempt %s cache identity disagrees "
                                        "with its transition evidence" % attempt_id)
                    if attempt.get("side") == "run" \
                            and attempt.get("cwd") != block.get("cwd"):
                        problems.append("contract attempt %s working directory disagrees "
                                        "with its transition evidence" % attempt_id)
                check = attempt.get("check")
                side = attempt.get("side")
                expected_contract = ("native" if check == "native_separates"
                                     else contract)
                if attempt.get("reference_study") != contract:
                    problems.append("contract reference attempt names another study")
                if attempt.get("invoked_contract") != expected_contract:
                    problems.append("contract reference attempt names another invoked contract")
                for name in ("stdout_hex", "stderr_hex"):
                    value = attempt.get(name)
                    if not isinstance(value, str):
                        problems.append("contract attempt %s has no %s" % (attempt_id, name))
                        continue
                    try:
                        data = bytes.fromhex(value)
                    except ValueError:
                        problems.append("contract attempt %s has malformed %s"
                                        % (attempt_id, name))
                        continue
                    if hashlib.sha256(data).hexdigest() != attempt.get(
                            name.replace("_hex", "_sha256")):
                        problems.append("contract attempt %s %s does not match its bytes"
                                        % (attempt_id, name))
                _check_retained_diagnostics(attempt,
                                            "contract attempt %s" % attempt_id,
                                            problems)
                # B9.4/B7.2: three distinct identities per controlled attempt.
                # Their approval binding is enforced against the evidence block
                # in _verify_contract_reference.
                for name in ("engine_binary_sha256", "runtime_identity_sha256"):
                    if not _is_sha(attempt.get(name)):
                        problems.append("contract attempt %s does not retain %s"
                                        % (attempt_id, name))
                target_issues: List[str] = []
                production_identity.target_executable_problems(
                    attempt.get("target_executable"), None, target_issues,
                    label="contract attempt %s" % attempt_id)
                problems.extend(target_issues)
                if attempt.get("runtime_identity_algorithm") != "blake3":
                    problems.append("contract attempt %s does not name the production "
                                    "BLAKE3 runtime algorithm" % attempt_id)
                # B10.3: the mechanism follows the registered comparison side.
                # An agreement between two copies of the same claim is not an
                # independent reconstruction of what the side must be.
                side = attempt.get("side")
                execution = {"run": "engine", "reference": "direct"}.get(side)
                if execution is None:
                    problems.append("contract attempt %s names an unregistered side %r"
                                    % (attempt_id, side))
                    continue
                if attempt.get("execution") != execution:
                    problems.append("contract attempt %s claims the %r mechanism but the "
                                    "registered %s side is %r"
                                    % (attempt_id, attempt.get("execution"), side,
                                       execution))
                if execution == "direct":
                    for name in ("stdout_sha256", "stderr_sha256"):
                        if attempt.get(name) != attempt.get(
                                name.replace("stdout", "delivered_stdout")
                                .replace("stderr", "delivered_stderr")):
                            problems.append("contract direct attempt %s %s does not match "
                                            "the delivered stream" % (attempt_id, name))
                elif execution == "engine":
                    if not attempt.get("stdout_hex"):
                        problems.append("contract engine attempt %s has no report"
                                        % attempt_id)
                    else:
                        try:
                            parsed = parse_report(bytes.fromhex(attempt["stdout_hex"]))
                        except (ValueError, AdapterError) as error:
                            problems.append("contract attempt %s report is not parseable: %s"
                                            % (attempt_id, error))
                        else:
                            if parsed.decision() != attempt.get("report"):
                                problems.append("contract attempt %s report decision disagrees"
                                                % attempt_id)
                            if hashlib.sha256(parsed.stdout).hexdigest() != attempt.get(
                                    "delivered_stdout_sha256"):
                                problems.append("contract attempt %s report stdout disagrees"
                                                % attempt_id)
                            if hashlib.sha256(parsed.stderr).hexdigest() != attempt.get(
                                    "delivered_stderr_sha256"):
                                problems.append("contract attempt %s report stderr disagrees"
                                                % attempt_id)
                            if parsed.exit_code != attempt.get("exit_status"):
                                problems.append("contract attempt %s report exit disagrees"
                                                % attempt_id)
    if not attempts:
        problems.append("the run bundle has no original attempt records")
    return problems


CONTRACT_ENVIRONMENT_KEYS = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
                             "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")

# The registered reference procedure is ``audited-direct-repeat-v1``: every
# direct reference side is executed this many times, from the same pre-state,
# and the repeats must agree with each other and with the controlled delivery
# (``protocol.json`` -> ``implementation.fresh_reference`` -> ``repeats``).
REGISTERED_CONTRACT_REFERENCE_REPEATS = 2


def _contract_environment_digest(environment) -> str:
    """R16-B4: the retained environment identity, recomputed from its fields."""
    payload = {key: environment.get(key, "") for key in CONTRACT_ENVIRONMENT_KEYS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _verify_contract_reference(item, contract: str, problems: List[str], blobs, *,
                               expected_binary_sha256: Optional[str] = None,
                               expected_runtime_identity_sha256: Optional[str] = None,
                               expected_path: Optional[str] = None
                               ) -> None:
    """Reconstruct every controlled-contract check from original evidence."""
    if not isinstance(item, Mapping):
        problems.append("contract reference for %s is not an object" % contract)
        return
    if item.get("contract") != contract:
        problems.append("contract reference names another contract")
    checks = item.get("checks")
    if not isinstance(checks, Mapping):
        problems.append("contract reference for %s has no checks" % contract)
        return
    expected_reuse = {"cold_guarded": False, "verified_reuse": True,
                      "content_deoptimises": False, "environment_misses": False,
                      "native_separates": False}
    # B9.4/B7.2: three distinct identities per controlled transition, retained
    # in the evidence block and bound to the approved engine, the independently
    # resolved target artifact and the production runtime identity.
    target_records = []
    bound_targets = {}
    registered = list(READ_TOKENS)
    for name, check in checks.items():
        block = ((check or {}).get("evidence") or {})
        environment = block.get("environment")
        for side in ("run", "reference"):
            part = block.get(side) or {}
            engine = part.get("engine_binary_sha256")
            if not _is_sha(engine):
                problems.append("contract %s %s %s evidence does not retain the engine "
                                "binary digest" % (contract, name, side))
            elif expected_binary_sha256 is not None \
                    and engine != expected_binary_sha256:
                problems.append("contract %s %s engine identity is not the approved "
                                "binary" % (contract, name))
            issues: List[str] = []
            # R15-B3: the target evidence is bound to the registered command, not
            # only to its own digest. A coordinated substitution of another
            # executable, with that executable's real digest, is still refused.
            digest = production_identity.target_executable_problems(
                part.get("target_executable"), registered, issues,
                label="contract %s %s %s target executable" % (contract, name, side))
            if not isinstance(environment, Mapping):
                issues.append("contract %s %s %s transition has no recorded "
                              "environment" % (contract, name, side))
            elif _contract_environment_digest(environment) != part.get(
                    "environment_sha256"):
                # R16-B4: a retained environment that does not reconstruct its
                # declared identity cannot bind the decision it explains.
                issues.append(
                    "contract %s %s %s retained environment does not reconstruct "
                    "its declared digest" % (contract, name, side))
            elif expected_path is not None and environment.get("PATH") != expected_path:
                issues.append(
                    "contract %s %s %s retained environment PATH is not the "
                    "approved PATH" % (contract, name, side))
            elif digest is not None:
                resolved = production_identity.resolve_executable(
                    registered[0], part.get("cwd"), environment)
                if resolved is None:
                    issues.append(
                        "contract %s %s %s recorded environment does not resolve the "
                        "registered command" % (contract, name, side))
                elif str(resolved) != part["target_executable"].get("path"):
                    issues.append(
                        "contract %s %s %s recorded environment resolves another file"
                        % (contract, name, side))
            problems.extend(issues)
            if digest is not None:
                target_records.append(part.get("target_executable"))
                bound_targets[(name, side)] = dict(
                    target_executable=part.get("target_executable"),
                    engine_binary_sha256=engine,
                    runtime_identity_sha256=part.get("runtime_identity_sha256"),
                    runtime_identity_algorithm=part.get("runtime_identity_algorithm"))
            runtime = part.get("runtime_identity_sha256")
            if not _is_sha(runtime):
                problems.append("contract %s %s %s evidence does not retain the "
                                "runtime identity digest" % (contract, name, side))
            elif part.get("runtime_identity_algorithm") != "blake3":
                problems.append("contract %s %s %s runtime identity does not name the "
                                "production BLAKE3 algorithm" % (contract, name, side))
            elif expected_runtime_identity_sha256 is not None \
                    and runtime != expected_runtime_identity_sha256:
                problems.append("contract %s %s runtime identity contradicts the "
                                "approved host" % (contract, name))
    if target_records and any(record != target_records[0]
                              for record in target_records[1:]):
        problems.append("contract %s target executable evidence is not one artifact"
                        % contract)
    # The same validated identity must be the one the attempt records carry, in
    # the embedded evidence and in the original attempt group.
    for name in expected_reuse:
        for side in ("run", "reference"):
            bound = bound_targets.get((name, side))
            if bound is None:
                continue
            for attempt in item.get("attempts", ()):
                if not isinstance(attempt, Mapping):
                    continue
                if (attempt.get("check"), attempt.get("side")) != (name, side):
                    continue
                for key, value in bound.items():
                    if attempt.get(key) != value:
                        problems.append(
                            "contract %s %s %s attempt retains another %s"
                            % (contract, name, side, key))
    identities = []
    environments = {}
    produced = {attempt.get("attempt_id"): attempt
                for attempt in item.get("attempts", ())}
    for name, reuse in expected_reuse.items():
        check = checks.get(name)
        if not isinstance(check, Mapping):
            problems.append("contract reference is missing %s" % name)
            continue
        evidence_block = check.get("evidence")
        if not isinstance(evidence_block, Mapping):
            problems.append("contract reference %s has no original evidence" % name)
            continue
        run = evidence_block.get("run") or {}
        reference = evidence_block.get("reference") or {}
        identities.append((run.get("cwd"), run.get("cache_root"),
                           run.get("contract"), name))
        environments[name] = evidence_block.get("environment_sha256")
        if name == "native_separates" and run.get("contract") != "native":
            problems.append("contract reference native separation is not native")
        if evidence_block.get("reference_contract") != reference.get("contract"):
            problems.append("contract reference run and reference contracts disagree")
        if not _check_observation(run.get("observation"),
                                  run.get("observation_manifest"),
                                  "contract %s %s run" % (contract, name),
                                  problems, blobs, require_manifest=True):
            continue
        if not _check_observation(reference.get("observation"),
                                  reference.get("observation_manifest"),
                                  "contract %s %s reference" % (contract, name),
                                  problems, blobs, require_manifest=True):
            continue
        if _semantic_observation(run.get("observation")) != _semantic_observation(
                reference.get("observation")):
            problems.append("contract reference %s observations disagree" % name)
        # The registered procedure retains two independent direct executions per
        # transition. The repeat must reconstruct from its own blobs, must start
        # from the reference pre-state under the same environment and identities,
        # and must agree with the first direct reference and with the controlled
        # delivery. Without this the procedure would be a single sample and the
        # registration would be false.
        declared = evidence_block.get("reference_repeats")
        repeated = evidence_block.get("reference_repeat")
        if declared != REGISTERED_CONTRACT_REFERENCE_REPEATS:
            problems.append(
                "contract reference %s does not record the registered %d direct "
                "repeats" % (name, REGISTERED_CONTRACT_REFERENCE_REPEATS))
        if not isinstance(repeated, list) \
                or len(repeated) != REGISTERED_CONTRACT_REFERENCE_REPEATS - 1:
            problems.append(
                "contract reference %s does not retain its repeated direct "
                "reference" % name)
        else:
            for index, item in enumerate(repeated, start=2):
                if not isinstance(item, Mapping):
                    problems.append(
                        "contract reference %s repeat %d is not an object"
                        % (name, index))
                    continue
                if item.get("reused") is not False:
                    problems.append(
                        "contract reference %s repeat %d is a direct run that "
                        "claims reuse" % (name, index))
                if item.get("contract") != reference.get("contract"):
                    problems.append(
                        "contract reference %s repeat %d names another contract"
                        % (name, index))
                if item.get("environment_sha256") != reference.get(
                        "environment_sha256"):
                    problems.append(
                        "contract reference %s repeat %d used another environment"
                        % (name, index))
                if item.get("prestate_sha256") != reference.get("prestate_sha256"):
                    problems.append(
                        "contract reference %s repeat %d did not start from the "
                        "reference pre-state" % (name, index))
                for key in ("engine_binary_sha256", "runtime_identity_sha256",
                            "runtime_identity_algorithm", "target_executable"):
                    if item.get(key) != reference.get(key):
                        problems.append(
                            "contract reference %s repeat %d retains another %s"
                            % (name, index, key))
                if not _check_observation(item.get("observation"),
                                          item.get("observation_manifest"),
                                          "contract %s %s repeat %d"
                                          % (contract, name, index),
                                          problems, blobs, require_manifest=True):
                    continue
                if _semantic_observation(item.get("observation")) \
                        != _semantic_observation(reference.get("observation")):
                    problems.append(
                        "contract reference %s repeat %d disagrees with the first "
                        "direct reference" % (name, index))
                if _semantic_observation(item.get("observation")) \
                        != _semantic_observation(run.get("observation")):
                    problems.append(
                        "contract reference %s repeat %d disagrees with the "
                        "controlled delivery" % (name, index))
        if run.get("reused") is not reuse:
            problems.append("contract reference %s reuse flag is wrong" % name)
        attempt = produced.get("contract:%s:%s:run" % (contract, name))
        observed = run.get("observation") or {}
        if attempt is None:
            problems.append("contract reference %s has no original run attempt" % name)
        else:
            if not isinstance(attempt.get("report"), Mapping):
                problems.append("contract reference %s run attempt has no decision"
                                % name)
            elif bool(attempt["report"].get("kind") == "reused") is not reuse:
                problems.append("contract reference %s transition decision disagrees"
                                % name)
            try:
                parsed = parse_report(bytes.fromhex(attempt.get("stdout_hex") or ""))
            except (ValueError, AdapterError) as error:
                problems.append("contract reference %s original run report is not "
                                "parseable: %s" % (name, error))
            else:
                # B10.3: the transition observation must be produced by the
                # original report bytes, not by a stored summary.
                if parsed.decision() != attempt.get("report"):
                    problems.append("contract reference %s run report contradicts its "
                                    "retained decision" % name)
                if parsed.reused is not reuse:
                    problems.append("contract reference %s transition decision "
                                    "disagrees" % name)
                if hashlib.sha256(parsed.stdout).hexdigest() != observed.get(
                        "stdout_sha256"):
                    problems.append("contract reference %s run report stdout "
                                    "contradicts the transition observation" % name)
                if hashlib.sha256(parsed.stderr).hexdigest() != observed.get(
                        "stderr_sha256"):
                    problems.append("contract reference %s run report stderr "
                                    "contradicts the transition observation" % name)
                if parsed.exit_code != observed.get("exit_status"):
                    problems.append("contract reference %s run report exit contradicts "
                                    "the transition observation" % name)
            if attempt.get("delivered_stdout_sha256") != observed.get("stdout_sha256") \
                    or attempt.get("delivered_stderr_sha256") != observed.get(
                        "stderr_sha256"):
                problems.append("contract reference %s run attempt delivered stream "
                                "contradicts the transition observation" % name)
        direct = produced.get("contract:%s:%s:reference" % (contract, name))
        if direct is None:
            problems.append("contract reference %s has no original reference attempt"
                            % name)
        else:
            observed_reference = reference.get("observation") or {}
            if direct.get("execution") != "direct":
                problems.append("contract reference %s reference attempt claims another "
                                "mechanism" % name)
            if direct.get("delivered_stdout_sha256") != observed_reference.get(
                    "stdout_sha256") or direct.get("delivered_stderr_sha256") != \
                    observed_reference.get("stderr_sha256"):
                problems.append("contract reference %s reference attempt delivered "
                                "stream contradicts the transition observation" % name)
            if direct.get("exit_status") != observed_reference.get("exit_status"):
                problems.append("contract reference %s reference attempt exit contradicts "
                                "the transition observation" % name)
        if name == "cold_guarded" and run.get("classification") != "Guarded":
            problems.append("contract reference cold run is not Guarded")
        if run.get("environment_sha256") != evidence_block.get("environment_sha256"):
            problems.append("contract reference %s run environment is not the recorded one"
                            % name)
        # B7.2: every registered transition, including the content transition,
        # must reconstruct the same pre-state content from its retained manifest.
        # The content transition is compared on content because the two mutated
        # copies carry independent execution-time modification stamps.
        content_digests = []
        for block in (run, reference):
            manifest = block.get("prestate_manifest")
            try:
                content_digests.append(
                    evidence.observation_from_manifest(manifest)["tree_sha256"])
            except (evidence.EvidenceError, KeyError, TypeError):
                content_digests.append(None)
        if content_digests[0] is None or content_digests[0] != content_digests[1]:
            problems.append("contract reference %s run and reference pre-state content "
                            "differs" % name)
        if name != "content_deoptimises" and run.get("prestate_sha256") != reference.get(
                "prestate_sha256"):
            problems.append("contract reference %s run and reference pre-states differ" % name)
        if name == "environment_misses":
            if run.get("environment_sha256") == environments.get("cold_guarded"):
                problems.append("contract reference environment check did not change identity")
            if run.get("environment_sha256") != reference.get("environment_sha256"):
                problems.append("contract reference environment run and reference differ")
            cold_env = (checks.get("cold_guarded", {}).get("evidence", {})
                        .get("environment") or {})
            changed_env = evidence_block.get("environment") or {}
            if set(cold_env) != set(changed_env):
                problems.append("contract reference environment keys changed")
            else:
                changed = [key for key in cold_env if cold_env[key] != changed_env[key]]
                if changed != ["TMPDIR"]:
                    problems.append("contract reference environment changed more than TMPDIR")
        elif run.get("environment_sha256") != environments.get("cold_guarded"):
            problems.append("contract reference %s changed the environment" % name)
        for label, block in (("run", run), ("reference", reference)):
            manifest = block.get("prestate_manifest")
            digest = block.get("prestate_sha256")
            if not isinstance(manifest, Mapping) or not manifest or not _is_sha(digest):
                problems.append("contract reference %s %s pre-state is missing"
                                % (name, label))
                continue
            try:
                if evidence.prestate_digest_from_manifest(manifest) != digest:
                    problems.append("contract reference %s %s pre-state does not reconstruct"
                                    % (name, label))
            except evidence.EvidenceError as error:
                problems.append("contract reference %s %s pre-state is malformed: %s"
                                % (name, label, error))
            if blobs is not None:
                problems.extend("contract reference %s %s pre-state: %s"
                                % (name, label, problem)
                                for problem in evidence.verify_blobs(manifest, blobs))
        if name == "content_deoptimises":
            mutation = evidence_block.get("mutation")
            if not isinstance(mutation, Mapping):
                problems.append("contract reference content mutation is missing")
                continue
            before_sha = mutation.get("before_sha256")
            after_sha = mutation.get("after_sha256")
            if not _is_sha(before_sha) or not _is_sha(after_sha):
                problems.append("contract reference mutation digests are missing")
                continue
            if blobs is not None:
                try:
                    before = blobs.get(before_sha)
                    after = blobs.get(after_sha)
                except evidence.EvidenceError as error:
                    problems.append("contract reference mutation bytes are missing: %s"
                                    % error)
                    continue
                lines = before.splitlines(keepends=True)
                expected = b"mutated-selected-line\n" + b"".join(lines[1:])
                if after != expected:
                    problems.append("contract reference mutation is not the registered change")
            if mutation.get("after_manifest") != run.get("prestate_manifest"):
                problems.append("contract reference mutation after-manifest is not the content pre-state")
    if identities:
        cwds = {item[0] for item in identities}
        caches = {item[1] for item in identities}
        contracts = {item[2] for item in identities}
        if len(cwds) != 1:
            problems.append("contract reference transitions do not share one working directory")
        if len(caches) != 1:
            problems.append("contract reference transitions do not share one cache identity")
        if contracts != {contract, "native"}:
            problems.append("contract reference transitions do not bind the controlled and native contracts")


def _local_invocation_validity(record, arm, invocation, grouped, blobs,
                               registered=None, faults=None):
    """B12.1: rebuild one invocation from its original bytes, locally.

    Returns ``(valid, reason)``. The rules are the reconciliation rules the
    bundle already applies: one observation attempt at the accepted retry, a
    manifest that reconstructs its observation, original report bytes that
    reproduce the delivered streams, exit status and engine decision, a process
    attempt that describes the same invocation, and an oracle state that follows
    from the retained digests. Nothing here trusts a stored summary.
    """
    coordinate = (record.get("workload_id"), record.get("n"), record.get("trial"))
    if registered is not None and coordinate not in registered:
        return False, "is not in the authenticated registered schedule"
    # R17-B2: the invocation index must fall inside the registered repetition
    # count. A trial registered at N cannot establish invocation N.
    index = invocation.get("index")
    repetitions = record.get("n")
    if isinstance(index, bool) or not isinstance(index, int) or index < 0:
        return False, "its invocation index is not a non-negative integer"
    if isinstance(repetitions, bool) or not isinstance(repetitions, int) \
            or index >= repetitions:
        return False, "its invocation index is outside the registered repetition count"
    key = (record.get("workload_id"), record.get("n"), record.get("trial"), arm,
           invocation.get("index"))
    candidates = grouped.get(key, [])
    observed = [item for item in candidates if item.get("phase") == "observation"]
    if len(observed) != 1:
        return False, "has %d observation attempts, expected one" % len(observed)
    attempt = observed[0]
    if attempt.get("retry") != invocation.get("retry"):
        return False, "its observation attempt is at another retry"
    # R16-B3: the accepted attempt is the invocation's own retained attempt, not
    # a row that merely shares its coordinate.
    retained = invocation.get("attempt_id")
    if not isinstance(retained, str) or not retained:
        return False, "its retained attempt identity is missing"
    if attempt.get("attempt_id") != retained:
        return False, "its observation attempt is not its retained attempt"
    observation = invocation.get("observation")
    reference = invocation.get("reference_observation")
    issues: List[str] = []
    if not _check_observation(observation, invocation.get("observation_manifest"),
                              "local observation", issues, blobs,
                              require_manifest=True):
        return False, "; ".join(issues) or "its observation is malformed"
    # A missing manifest or a corrupt supporting blob appends a problem while
    # the observation itself is well formed. It is still a defect here.
    if issues:
        return False, "; ".join(issues)
    if not _check_observation(reference,
                              invocation.get("reference_observation_manifest"),
                              "local reference observation", issues, blobs,
                              require_manifest=True):
        return False, "; ".join(issues) or "its reference observation is malformed"
    if issues:
        return False, "; ".join(issues)
    prestate = invocation.get("prestate_sha256")
    reference_prestate = invocation.get("reference_prestate_sha256")
    for name, digest in (("prestate_manifest", prestate),
                         ("reference_prestate_manifest", reference_prestate)):
        manifest = invocation.get(name)
        if not _is_sha(digest):
            return False, "its %s digest is missing" % name
        if not isinstance(manifest, Mapping) or not manifest:
            return False, "its %s is missing" % name
        try:
            if evidence.prestate_digest_from_manifest(manifest) != digest:
                return False, "its %s does not reconstruct" % name
        except evidence.EvidenceError as error:
            return False, "its %s is malformed: %s" % (name, error)
        if blobs is not None:
            remaining = evidence.verify_blobs(manifest, blobs)
            if remaining:
                return False, "its %s: %s" % (name, remaining[0])
    integrity: List[str] = []
    _attempt_byte_problems(attempt, "its observation attempt", integrity)
    if integrity:
        return False, integrity[0]
    for field, name in (("delivered_stdout_sha256", "stdout_sha256"),
                        ("delivered_stderr_sha256", "stderr_sha256")):
        if attempt.get(field) != observation.get(name):
            return False, "its attempt %s contradicts the delivered observation" % field
    # R17-B2/R18-B1: select the process attempt at the accepted retry. A
    # registered retry legitimately retains a failed attempt at retry 0 beside
    # the accepted process attempt at retry 1, and only retry 0 and retry 1 are
    # registered. Retry 1 needs its failed attempt and the fault record that
    # names it; the local path does not accept an unregistered retry.
    accepted_retry = invocation.get("retry")
    if isinstance(accepted_retry, bool) or not isinstance(accepted_retry, int) \
            or accepted_retry not in (0, 1):
        return False, "its accepted retry is not registered"
    if accepted_retry == 1:
        # R20-B1: one validated helper decides authorization at both entry
        # points. The local path has no second membership rule of its own.
        authorization, _ = _retry_authorization(key, candidates, faults)
        if authorization:
            return False, authorization[0]
    processes = [item for item in candidates if item.get("phase") == "process"
                 and item.get("retry") == accepted_retry]
    if len(processes) != 1:
        return False, ("has %d process attempts at its accepted retry, expected one"
                       % len(processes))
    process = processes[0]
    # An accepted supporting attempt must describe an observed process, not
    # only carry populated byte fields.
    for embedded, label in ((process, "process"), (attempt, "observation")):
        if embedded.get("process_observed") is not True:
            return False, "its %s attempt was not observed" % label
    integrity = []
    _attempt_byte_problems(process, "its process attempt", integrity)
    if integrity:
        return False, integrity[0]
    for name in ("stdout_sha256", "stderr_sha256", "stdout_hex", "stderr_hex",
                 "exit_status", "diagnostics_sha256", "diagnostics_hex",
                 "prestate_sha256"):
        if process.get(name) != attempt.get(name):
            return False, "its process and observation attempts disagree on %s" % name
    # The supporting attempts must describe the invocation's own pre-state.
    for embedded, label in ((process, "process"), (attempt, "observation")):
        if embedded.get("prestate_sha256") != prestate:
            return False, ("its %s attempt pre-state is not the invocation pre-state"
                           % label)
    if arm == "tracejit":
        raw = attempt.get("stdout_hex")
        if not isinstance(raw, str) or not raw:
            return False, "its original report bytes are missing"
        try:
            parsed = parse_report(bytes.fromhex(raw))
        except (ValueError, AdapterError) as error:
            return False, "its original report is not parseable: %s" % error
        if parsed.decision() != invocation.get("engine_decision"):
            return False, "its original report contradicts the stored engine decision"
        if parsed.reused is not invocation.get("reused"):
            return False, "its original report contradicts the stored reuse flag"
        if hashlib.sha256(parsed.stdout).hexdigest() != observation.get("stdout_sha256"):
            return False, "its original report stdout contradicts the observation"
        if hashlib.sha256(parsed.stderr).hexdigest() != observation.get("stderr_sha256"):
            return False, "its original report stderr contradicts the observation"
        if parsed.exit_code != observation.get("exit_status"):
            return False, "its original report exit contradicts the observation"
    else:
        # The reference and native arms deliver the process bytes themselves, so
        # the retained bytes must reconstruct the observation, not only agree
        # with another summary of it.
        for name in ("stdout_sha256", "stderr_sha256"):
            if attempt.get(name) != observation.get(name):
                return False, ("its original %s bytes contradict the observation"
                               % name)
        if attempt.get("exit_status") != observation.get("exit_status"):
            return False, "its attempt exit status contradicts the observation"
    claimed = invocation.get("oracle")
    if claimed not in ORACLE_STATES:
        return False, "its oracle state is not registered"
    recomputed = _recompute_oracle(observation, reference, prestate, reference_prestate)
    if recomputed != claimed:
        return False, "its oracle state %r does not follow from its evidence (%r)" % (
            claimed, recomputed)
    return True, ""


def _local_correctness_findings(records, attempts, blobs, schedule=None, faults=None):
    """B12.1: established incorrect reuse and explicit exclusions.

    Correctness is reconstructed at the individual invocation boundary from the
    original report bytes, the raw attempts and the reference evidence. One
    invalid invocation does not suppress a valid incorrect reuse in the same
    trial. An invocation whose own evidence does not establish a failure is
    excluded with its coordinate and reason, not counted and not silently lost.
    """
    registered = None
    if schedule is not None:
        registered = {(plan.workload_id, plan.n, plan.trial) for plan in schedule}
    grouped: Dict[tuple, List[Mapping]] = {}
    for attempt in attempts:
        if not isinstance(attempt, Mapping):
            continue
        if attempt.get("scope", "trial") != "trial":
            continue
        key = (attempt.get("workload_id"), attempt.get("n"), attempt.get("trial"),
               attempt.get("arm"), attempt.get("index"))
        grouped.setdefault(key, []).append(attempt)
    established: List[tuple] = []
    excluded: List[str] = []
    for record in records:
        if not isinstance(record, Mapping):
            continue
        for invocation in record.get("tracejit", ()):
            coordinate = "%s/tracejit/n=%s/t=%s/i=%s" % (
                record.get("workload_id"), record.get("n"), record.get("trial"),
                invocation.get("index"))
            if invocation.get("outcome") in ("harness_failure", "missing_tool"):
                # An unusable invocation makes no correctness claim. It is
                # counted as unusable by the structural verification.
                continue
            valid, reason = _local_invocation_validity(
                record, "tracejit", invocation, grouped, blobs, registered,
                faults)
            if not valid:
                excluded.append("trial %s: %s" % (coordinate, reason))
                continue
            fresh = next((item for item in record.get("fresh", ())
                          if item.get("index") == invocation.get("index")), None)
            if fresh is None:
                excluded.append("trial %s: the fresh reference invocation is missing"
                                % coordinate)
                continue
            fresh_valid, fresh_reason = _local_invocation_validity(
                record, "fresh", fresh, grouped, blobs, registered,
                faults)
            if not fresh_valid:
                excluded.append("trial %s: the fresh reference %s"
                                % (coordinate, fresh_reason))
                continue
            if fresh.get("observation") != invocation.get("reference_observation"):
                excluded.append("trial %s: its reference is not the fresh observation"
                                % coordinate)
                continue
            # R16-B3: the local path binds the reference coordinates itself. It
            # does not rely on the structural check that may have failed.
            if invocation.get("reference_observation_manifest") != fresh.get(
                    "observation_manifest"):
                excluded.append("trial %s: its reference manifest is not the fresh "
                                "manifest" % coordinate)
                continue
            if invocation.get("reference_prestate_sha256") != fresh.get(
                    "prestate_sha256"):
                excluded.append("trial %s: its reference pre-state is not the fresh "
                                "pre-state" % coordinate)
                continue
            if invocation.get("reused") is True and invocation.get("oracle") == "FAIL":
                established.append((record.get("workload_id"), invocation.get("index")))
    return established, excluded


@dataclass(frozen=True)
class AuthenticatedRunContext:
    """The production context authenticated at the primary grant boundary.

    R21-B2: only ``authenticate_run_bundle`` creates one that a secondary
    verification accepts. The private token records that the approved
    environment, the reviewed artifacts and the signed grant were loaded and
    checked, not that a caller composed consistent fields.
    """

    header: Mapping
    population: Population
    grant: object
    schedule: tuple
    scope: str
    expected_trials: int
    environment: Mapping
    approved: Mapping
    artifacts: Mapping
    binary_sha256: str
    runtime_identity_sha256: str
    environment_fingerprint: str
    path: str
    token: object = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class _AuthorizedSnapshot:
    """The authorisation state the grant boundary retains.

    R22-B1: ``_AUTHORIZED_CONTEXTS`` maps each context token to one of these.
    A secondary verification reads these values rather than the caller's
    context fields, so copying or replacing a context cannot move its
    authorisation to new contents. The value fields are immutable; the
    population is the trusted reconstruction built by the grant boundary, and
    its effective binding is retained beside it. R24-B1: that reconstruction is
    private to this snapshot and is not the object the returned context holds.
    """

    scope: str
    environment_fingerprint: str
    binary_sha256: str
    runtime_identity_sha256: str
    path: str
    population: Population
    population_digest: str
    population_binding: tuple
    schedule: tuple
    scheduled_trials: int


_AUTHORIZED_CONTEXTS: Dict[object, _AuthorizedSnapshot] = {}


def _population_digest(population: Population) -> str:
    """A digest of the population and its manifest, safe to retain."""
    return canonical_sha256({
        "data": population.data,
        "manifest": population.manifest if population.manifest is not None else {},
    })


def _population_binding(population: Population) -> tuple:
    """Every effective population value this verifier consumes.

    R23-B1: ``Population`` derives ``self.specs`` and ``self._by_id`` when it is
    constructed, and family and contract attribution is read from that derived
    state. The declared data and manifest do not describe it, so it is bound
    here as well.
    """
    ids = tuple(population.ids)
    return (ids,
            tuple((spec.id, spec.family, spec.contract, bool(spec.pilot),
                   spec.stratum) for spec in population.specs),
            tuple((item, population.family_of(item),
                   population.contract_of(item)) for item in ids),
            tuple(population.scope_ids("pilot")),
            tuple(population.scope_ids("full")))


def _schedule_binding(entries) -> tuple:
    """The immutable schedule binding used by the authenticated state."""
    return tuple((entry.workload_id, entry.n, entry.trial, tuple(entry.arms))
                 for entry in entries)


def _authorized_snapshot(authenticated) -> _AuthorizedSnapshot:
    """The retained snapshot for an authenticated context, or a refusal."""
    if not isinstance(authenticated, AuthenticatedRunContext):
        raise VerificationError(
            "production verification requires the authenticated run context "
            "from the grant boundary")
    snapshot = _AUTHORIZED_CONTEXTS.get(authenticated.token)
    if snapshot is None:
        raise VerificationError(
            "production verification requires the authenticated run context "
            "from the grant boundary")
    return snapshot


def authenticate_run_bundle(output_dir, population: Population = None, *,
                            grant_path,
                            artifacts: Optional[Mapping] = None
                            ) -> AuthenticatedRunContext:
    """Authenticate one production run's context at the primary boundary.

    R21-B2: this is the one place that loads the committed population, the
    approved environment, the reviewed artifacts and the signed grant. A
    secondary verification accepts only the object this function returns, so
    it cannot substitute a consistent context for an authorized one.
    """
    from .experiment import (REQUIRED_APPROVED_KEYS, REQUIRED_IDENTITY_KEYS,
                             load_approved_environment, require_identity_evidence)
    from .registry import load_population

    committed = load_population()
    if population is not None and (population.data != committed.data
                                   or population.manifest != committed.manifest):
        raise VerificationError("the supplied population is not the committed population")
    population = committed
    # R23-B1: reconstruct the population from the authenticated declared data,
    # so verification consumes derived state this boundary built itself and not
    # derived state a caller can change under an unchanged data and manifest.
    # R24-B1: the returned context gets its own reconstruction. The one the
    # verification consumes is private to the snapshot and shares no mutable
    # object with the context, so mutating ``context.population`` cannot reach
    # the authenticated attribution.
    context_population = Population(copy.deepcopy(committed.data),
                                    copy.deepcopy(committed.manifest))
    trusted_population = Population(copy.deepcopy(committed.data),
                                    copy.deepcopy(committed.manifest))
    population = context_population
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
                "repetitions", "guard_profile_ids", "commit", "tree",
                "environment", "frozen_environment"):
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
    # R15-B4: the approved artifact must carry the production identity, its
    # algorithm and the separate host fingerprint, and every value must
    # reconstruct. The historical approved file is frozen and unapproved, so this
    # adds no approval; it refuses an approval that omits the identity.
    approved = load_approved_environment(require_identity=True)
    if approved.get("status") != "APPROVED":
        raise VerificationError("the approved environment pin is not APPROVED")
    require_identity_evidence(approved)
    for key in list(REQUIRED_APPROVED_KEYS) + list(REQUIRED_IDENTITY_KEYS):
        if approved.get(key) != environment.get(key):
            raise VerificationError(
                "the recorded environment does not match the approved pin field %s"
                % key)
    recomputed_artifacts = grants.reviewed_artifacts()
    if artifacts is not None and dict(artifacts) != recomputed_artifacts:
        raise VerificationError("caller-supplied artifacts are not the reviewed artifacts")
    artifacts = recomputed_artifacts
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
    if issued.binary_sha256 != header["environment"].get("binary_sha256"):
        raise VerificationError("the authenticated binary digest does not match the run")
    if issued.environment_fingerprint != header["environment_fingerprint"]:
        raise VerificationError("the authenticated environment does not match the run")
    if tuple(header["workload_order"]) != issued.workload_order:
        raise VerificationError("run header workload order does not match the grant")
    if tuple(header["repetitions"]) != issued.repetitions:
        raise VerificationError("run header repetition order does not match the grant")
    if tuple(header["guard_profile_ids"]) != issued.guard_profile_ids:
        raise VerificationError("run header guard-profile subset does not match the grant")
    schedule = grants.build_schedule(issued)
    if header["expected_trials"] != len(schedule):
        raise VerificationError("run header trial count does not match the frozen schedule")
    # B9.4: the approved pin retains the production execution runtime identity
    # and its digest. It is approved material, not a field of a production
    # report. A missing or non-production identity is refused.
    expected_runtime_identity_sha256 = header["environment"].get(
        "runtime_identity_sha256")
    if not _is_sha(expected_runtime_identity_sha256):
        raise VerificationError(
            "the approved host pin does not retain a runtime identity digest")
    if header["environment"].get("runtime_identity_algorithm") != "blake3":
        raise VerificationError(
            "the approved host pin does not name the production runtime identity "
            "algorithm")
    runtime_identity = header["environment"].get("execution_runtime_identity")
    runtime_problems = production_identity.runtime_identity_problems(
        runtime_identity, "run header execution runtime identity")
    if runtime_problems:
        raise VerificationError("; ".join(runtime_problems))
    if production_identity.runtime_identity_digest(runtime_identity) \
            != expected_runtime_identity_sha256:
        raise VerificationError(
            "the run header runtime identity does not reconstruct its digest")
    host_fingerprint = header["environment"].get("host_fingerprint")
    if not _is_sha(host_fingerprint):
        raise VerificationError(
            "the approved host pin does not retain a host environment fingerprint")
    # R15-B4: the host fingerprint is a separate, reconstructable object. It is
    # not the runtime identity and it must reproduce from the recorded host fields.
    recorded_host = {name: environment.get(name)
                     for name in HOST_FINGERPRINT_FIELDS}
    if canonical_sha256(recorded_host) != host_fingerprint:
        raise VerificationError(
            "the recorded host fingerprint does not reconstruct the host fields")
    if approved.get("host_fingerprint") != host_fingerprint:
        raise VerificationError(
            "the recorded host fingerprint is not the approved fingerprint")
    context = AuthenticatedRunContext(
        header=header, population=population, grant=issued,
        schedule=tuple(schedule), scope=header["scope"],
        expected_trials=header["expected_trials"], environment=environment,
        approved=approved, artifacts=artifacts,
        binary_sha256=header["binary_sha256"],
        runtime_identity_sha256=expected_runtime_identity_sha256,
        environment_fingerprint=header["environment_fingerprint"],
        path=environment["path"], token=object())
    # R22-B1: retain the authorisation here, once, as immutable values. The
    # token identifies this snapshot; it is not itself the authorisation.
    _AUTHORIZED_CONTEXTS[context.token] = _AuthorizedSnapshot(
        scope=context.scope,
        environment_fingerprint=context.environment_fingerprint,
        binary_sha256=context.binary_sha256,
        runtime_identity_sha256=context.runtime_identity_sha256,
        path=context.path,
        population=trusted_population,
        population_digest=_population_digest(trusted_population),
        population_binding=_population_binding(trusted_population),
        schedule=_schedule_binding(context.schedule),
        scheduled_trials=len(schedule))
    return context


def verify_run_bundle(output_dir, population: Population = None, *, grant_path,
                      artifacts: Optional[Mapping] = None) -> VerificationReport:
    """Verify one production run from its authenticated bundle.

    R21-B2: the context comes from ``authenticate_run_bundle``, the one
    primary boundary. A caller cannot substitute the population, the approved
    environment, the reviewed artifacts or the schedule. A test-mode header, a
    synthetic record, missing attempts or a missing blob store is refused as
    production evidence.
    """
    context = authenticate_run_bundle(output_dir, population,
                                      grant_path=grant_path,
                                      artifacts=artifacts)
    population = context.population
    header = context.header
    issued = context.grant
    schedule = context.schedule
    expected_runtime_identity_sha256 = context.runtime_identity_sha256
    root = Path(output_dir)
    try:
        records = load_records(root / "trials.jsonl")
        attempts = load_records(root / "raw-attempts.jsonl")
        faults = load_records(root / "faults.jsonl")
        status = json.loads((root / "run.json").read_text())
        controls = json.loads((root / "controls.json").read_text())
        host_stability = json.loads((root / "host-stability.json").read_text())
    except (OSError, ValueError) as error:
        raise VerificationError("run evidence is not readable: %s" % error) from error
    blobs = evidence.BlobStore(root / "blobs")
    controlled = sorted({population.contract_of(item) for item in issued.workload_ids
                         if population.contract_of(item) != "native"})
    references = {}
    reference_problems: List[str] = []
    if controlled:
        try:
            references = json.loads((root / "contract-reference.json").read_text())
        except (OSError, ValueError) as error:
            reference_problems.append(
                "controlled-contract reference evidence is not readable: %s" % error)
        for contract in controlled:
            item = references.get(contract)
            if not isinstance(item, Mapping):
                reference_problems.append(
                    "no contract reference evidence for %s" % contract)
                continue
            if item.get("failed"):
                reference_problems.append(
                    "contract reference failed for %s: %s"
                    % (contract, ", ".join(item["failed"])))
            _verify_contract_reference(
                item, contract, reference_problems, blobs,
                expected_binary_sha256=header["binary_sha256"],
                expected_runtime_identity_sha256=expected_runtime_identity_sha256,
                expected_path=(header.get("environment") or {}).get("path"))
    bundle_problems = _reconcile_attempts(
        records, attempts, faults, status, schedule, controls=controls,
        contract_references=references if controlled else None)
    if bundle_problems or reference_problems:
        # B12.1: correctness is reconstructed locally from the raw records and
        # the controls, so an unrelated structural defect cannot hide an
        # established incorrect reuse. Trial and control findings are aggregated
        # into one disposition; economic admissibility stays a separate total.
        # B12.1: correctness is reconstructed at the invocation boundary from
        # the original report bytes, the raw attempts and the reference
        # evidence. A valid incorrect reuse survives an unrelated defect, and
        # every unsupported observation is reported with its coordinate.
        local_hits, local_excluded = _local_correctness_findings(
            records, attempts, blobs, schedule, faults)
        try:
            early = verify(
                records, population,
                scope=issued.kind,
                n=PILOT_REPETITIONS if issued.kind == "pilot" else FULL_N,
                expected_trials=TRIALS, controls=controls,
                host_stability=host_stability,
                expected_environment=header["environment_fingerprint"],
                blobs=blobs, require_blobs=True, require_manifests=True,
                expected_host_samples=len(schedule) + 1, production=True,
                expected_binary_sha256=header["binary_sha256"],
                expected_runtime_identity_sha256=expected_runtime_identity_sha256,
                attempts=attempts, schedule=schedule, faults=faults,
                status=status,
                contract_references=(references if controlled else None),
                expected_path=(header.get("environment") or {}).get("path"),
                authenticated=context)
        except Exception:  # noqa: BLE001 - the defect is reported below
            early = None
        control_problems: List[str] = []
        control_observations, _, _ = _reconstruct_controls(
            controls, control_problems, blobs, require_manifest=True,
            expected_binary_sha256=header["binary_sha256"],
            expected_runtime_identity_sha256=expected_runtime_identity_sha256,
            attempts=attempts)
        control_incorrect = tuple(
            "control:%s" % item.kind for item in control_observations
            if item.correctness_violation)
        trial_incorrect = tuple(sorted({hit[0] for hit in local_hits}))
        established = tuple(dict.fromkeys(trial_incorrect + control_incorrect))
        exclusions = tuple(early.excluded if early is not None else ()) \
            + tuple(local_excluded)
        if established:
            reasons = []
            if trial_incorrect:
                reasons.append("established incorrect hit(s): %s"
                               % ", ".join(trial_incorrect))
            if control_incorrect:
                reasons.append("control correctness failure: %s"
                               % ", ".join(control_incorrect))
            return VerificationReport(
                False, tuple(bundle_problems + reference_problems) + tuple(
                    early.problems if early is not None else ()),
                bool(early.coverage_complete) if early is not None else False,
                None, Decision(CORRECTNESS_FAILURE, "; ".join(reasons)),
                exclusions, incorrect_hits=established)
        # B12.1: unsupported observations are reported with their coordinates,
        # even when the structural defect raises.
        raise VerificationError("; ".join(list(bundle_problems + reference_problems)
                                          + list(local_excluded)
                                          + list(dict.fromkeys(control_problems))))
    n = PILOT_REPETITIONS if issued.kind == "pilot" else FULL_N
    return verify(
        records, population, scope=issued.kind, n=n,
        expected_trials=TRIALS, controls=controls,
        host_stability=host_stability,
        expected_environment=header["environment_fingerprint"],
        blobs=blobs, require_blobs=True, require_manifests=True,
        expected_host_samples=len(schedule) + 1, production=True,
        expected_binary_sha256=header["binary_sha256"],
        expected_runtime_identity_sha256=expected_runtime_identity_sha256,
        attempts=attempts, schedule=schedule, faults=faults, status=status,
        contract_references=(references if controlled else None),
        expected_path=(header.get("environment") or {}).get("path"),
        authenticated=context)


def verify_break_even(records_by_n, population: Population, *, controls,
                      host_stability, expected_environment, blobs,
                      scope: str = "full",
                      expected_binary_sha256: Optional[str] = None,
                      expected_runtime_identity_sha256: Optional[str] = None,
                      attempts_by_n=None, faults_by_n=None, status_by_n=None,
                      schedule_by_n=None,
                      contract_references_by_n=None,
                      expected_path=None, contexts_by_n=None) -> dict:
    """Sustained break-even reconstructed from raw evidence at every N.

    R15-B4: this is a production verification entry point, so it requires the
    authenticated engine and runtime identity digests and refuses without them.
    """
    if not _is_sha(expected_binary_sha256) \
            or not _is_sha(expected_runtime_identity_sha256):
        raise VerificationError(
            "production break-even verification requires the authenticated engine "
            "and runtime identity digests")
    # R16-B4: every repetition with trial records needs its original attempt
    # evidence. Summary records alone are not production evidence.
    if not isinstance(attempts_by_n, Mapping):
        raise VerificationError(
            "production break-even verification requires the original attempt "
            "evidence at every repetition")
    if not isinstance(faults_by_n, Mapping) or not isinstance(status_by_n, Mapping) \
            or not isinstance(schedule_by_n, Mapping):
        raise VerificationError(
            "production break-even verification requires the reconciled run "
            "evidence at every repetition")
    # R21-B2: every repetition carries the context its own run obtained from
    # the primary grant boundary. A shared caller-supplied context cannot
    # describe several runs.
    if not isinstance(contexts_by_n, Mapping):
        raise VerificationError(
            "production break-even verification requires the authenticated run "
            "context at every repetition")
    estimates = {}
    for n in REPETITIONS:
        records = records_by_n.get(n)
        if records is None:
            estimates[n] = {"complete": False, "s_net": None}
            continue
        if n not in attempts_by_n or not attempts_by_n[n]:
            raise VerificationError(
                "production break-even verification has no original attempt "
                "evidence at N=%d" % n)
        if n not in faults_by_n or n not in status_by_n or n not in schedule_by_n:
            raise VerificationError(
                "production break-even verification has no reconciled run "
                "evidence at N=%d" % n)
        if n not in contexts_by_n:
            raise VerificationError(
                "production break-even verification has no authenticated run "
                "context at N=%d" % n)
        report = verify(
            records, population, scope=scope, n=n, controls=controls,
            host_stability=host_stability,
            expected_environment=expected_environment, blobs=blobs,
            require_blobs=True, require_manifests=True, production=True,
            expected_binary_sha256=expected_binary_sha256,
            expected_runtime_identity_sha256=expected_runtime_identity_sha256,
            attempts=attempts_by_n[n], faults=faults_by_n[n],
            status=status_by_n[n], schedule=schedule_by_n[n],
            contract_references=(contract_references_by_n or {}).get(n),
            expected_path=expected_path, authenticated=contexts_by_n[n])
        if not report.ok:
            # R18-B2: no admissible estimate is derived from evidence that did
            # not pass the complete reconciliation.
            raise VerificationError(
                "production break-even verification has inadmissible evidence "
                "at N=%d: %s" % (n, "; ".join(report.problems[:3])))
        estimates[n] = {
            "complete": bool(report.ok and report.coverage_complete
                             and report.totals.get("admissible")
                             and report.totals.get("s_net") is not None
                             and not report.incorrect_hits),
            "s_net": report.totals.get("s_net"),
            "admissible": bool(report.totals.get("admissible")),
        }
    result = reporting.break_even(estimates)
    # Break-even regression: the measured per-repetition estimates stay
    # visible, so a caller can check actual economic admissibility rather than
    # an aggregate label.
    result["estimates"] = {n: dict(value) for n, value in estimates.items()}
    return result


def verify_file(path, population: Population, *, scope: str = "full",
                n: Optional[int] = None, expected_trials: int = TRIALS,
                controls=None, host_stability=None,
                expected_environment: Optional[str] = None,
                blobs=None, require_blobs: bool = False,
                require_manifests: bool = False,
                expected_host_samples: Optional[int] = None,
                production: bool = False, authenticated=None) -> VerificationReport:
    return verify(load_records(path), population, scope=scope, n=n,
                  expected_trials=expected_trials, controls=controls,
                  host_stability=host_stability,
                  expected_environment=expected_environment, blobs=blobs,
                  require_blobs=require_blobs,
                  require_manifests=require_manifests,
                  expected_host_samples=expected_host_samples,
                  production=production, authenticated=authenticated)
