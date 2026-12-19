"""Raw measurement records for TJ-E001 revision 1.3.1.

Review items E001-B3, E001-B7, E001-B9 and E001-B10:

* The native baseline is not a scalar estimate. Every invocation of every arm is
  a raw record, and totals are computed from those records.
* Sequence setup ``A_i`` is measured by an independent span around arm
  initialisation. It is never copied from the first invocation's duration. The
  first invocation carries only its own measured ``t_ns``.
* Every invocation stores the digests of its delivered observation and of the
  fresh reference observation, plus the pre-state digest. The oracle state is
  derived from those digests; a claimed state that contradicts them is rejected.
* Every engine invocation stores the actual production decision it observed.
* Exactly one canonical outcome class is assigned per engine invocation.

The native arm is the strict-native reference. It has no engine decision, so it
uses the single baseline class ``native_reference``. Every other arm must use
one of the seven registered engine outcome classes.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from typing import Mapping, Optional, Tuple

from . import evidence

SCHEMA_VERSION = 3
STUDY = "TJ-E001"
REVISION = "1.3.27"

REPETITIONS: Tuple[int, ...] = (1, 2, 5, 10, 100)
TRIALS = 10
PILOT_TRIALS = 10
ARMS: Tuple[str, ...] = ("native", "fresh", "tracejit")

NATIVE_OUTCOME = "native_reference"
OUTCOMES: Tuple[str, ...] = (
    "verified_reuse",
    "guard_miss",
    "conservative_refusal",
    "ineligible_command",
    "missing_tool",
    "harness_failure",
    "incorrect_hit",
)
UNUSABLE_OUTCOMES = frozenset({"missing_tool", "harness_failure"})
BLOCKING_OUTCOMES = frozenset({"missing_tool", "harness_failure", "incorrect_hit"})
CONTRACTS: Tuple[str, ...] = ("native", "allocator-entropy-v1", "compiler-runtime-v1")

ORACLE_STATES: Tuple[str, ...] = ("PASS", "FAIL", "UNRESOLVED")

PRODUCTION_COMPONENTS: Tuple[str, ...] = (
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

# The delivered observation is stored as digests of the original bytes and of
# the complete filesystem metadata. Absence of a digest is UNRESOLVED, never
# PASS.
OBSERVATION_KEYS: Tuple[str, ...] = (
    "stdout_sha256",
    "stderr_sha256",
    "exit_status",
    "tree_sha256",
    "mode_sha256",
    "mtime_sha256",
    "entry_count",
)
OBSERVATION_SHA_KEYS: Tuple[str, ...] = (
    "stdout_sha256",
    "stderr_sha256",
    "tree_sha256",
    "mode_sha256",
    "mtime_sha256",
)

ENGINE_DECISION_KEYS: Tuple[str, ...] = (
    "kind",
    "cache_decision",
    "decision_reason",
    "classification",
    "eligible_for_reuse",
)

SETUP_METHOD = "independent-sequence-setup-span"
FRESH_PROCEDURES: Tuple[str, ...] = ("direct-subprocess", "audited-direct-repeat-v1")
UNRESOLVED_SHA = "0" * 64

WORKLOAD_ID = re.compile(r"^E001-\d{3}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")

PER_INVOCATION_TIMEOUT_NS = 300 * 1_000_000_000
PER_TRIAL_TIMEOUT_NS = 3600 * 1_000_000_000


class RecordError(ValueError):
    """A raw record violates a frozen measurement rule."""


def _int(value, name: str, *, minimum: Optional[int] = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise RecordError("%s must be an integer nanosecond count, got %r" % (name, value))
    if minimum is not None and value < minimum:
        raise RecordError("%s must be >= %d, got %d" % (name, minimum, value))
    return value


def _sha(value, name: str) -> str:
    if not isinstance(value, str) or not SHA256.match(value):
        raise RecordError("%s must be a SHA-256 hex digest" % name)
    return value


def _validate_observation(value, name: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise RecordError("%s must be a mapping of exact observation fields" % name)
    if set(value) != set(OBSERVATION_KEYS):
        raise RecordError("%s must name exactly %s" % (name, OBSERVATION_KEYS))
    for key in OBSERVATION_SHA_KEYS:
        _sha(value[key], "%s.%s" % (name, key))
    _int(value["entry_count"], "%s.entry_count" % name)
    exit_status = value["exit_status"]
    if isinstance(exit_status, bool) or not isinstance(exit_status, int):
        raise RecordError("%s.exit_status must be an integer" % name)
    return value


def _validate_manifest(observation: Mapping[str, object], manifest,
                       name: str) -> None:
    """The structured manifest must reconstruct the recorded digests.

    An unresolved observation may carry no manifest. Every resolved
    observation must carry one, so an independent verifier can recompute the
    digests instead of trusting them.
    """
    if not isinstance(manifest, Mapping):
        raise RecordError("%s manifest is not a mapping" % name)
    if not manifest:
        if evidence.is_resolved(observation):
            raise RecordError("%s has no structured manifest" % name)
        return
    try:
        rebuilt = evidence.observation_from_manifest(manifest)
    except evidence.EvidenceError as error:
        raise RecordError("%s manifest is malformed: %s" % (name, error)) from error
    if rebuilt != dict(observation):
        raise RecordError("%s manifest does not reconstruct the recorded observation"
                          % name)


def observation_holds(value: Mapping[str, object]) -> bool:
    """True when every required observation digest is present."""
    try:
        _validate_observation(value, "observation")
    except RecordError:
        return False
    return all(value[key] and value[key] != UNRESOLVED_SHA
               for key in OBSERVATION_SHA_KEYS)


def observation_digest(value: Mapping[str, object]) -> str:
    """Digest of one complete observation, for binding and comparison."""
    _validate_observation(value, "observation")
    payload = json.dumps(dict(value), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def derived_oracle_state(
    observation: Mapping[str, object],
    reference: Mapping[str, object],
    prestate_sha256: str = "",
    reference_prestate_sha256: str = "",
) -> str:
    """Recompute the oracle state from raw observations only.

    Missing digests or unequal pre-states are UNRESOLVED. Equal observations are
    PASS. Any differing field is FAIL.
    """
    if not observation_holds(observation) or not observation_holds(reference):
        return "UNRESOLVED"
    if (not prestate_sha256 or not reference_prestate_sha256
            or prestate_sha256 == UNRESOLVED_SHA
            or reference_prestate_sha256 == UNRESOLVED_SHA):
        return "UNRESOLVED"
    if prestate_sha256 != reference_prestate_sha256:
        return "UNRESOLVED"
    for key in OBSERVATION_KEYS:
        if key == "mtime_sha256":
            # Modification times are part of the restored pre-state contract, not
            # of delivered-output equality: a command that creates or renames an
            # output legitimately stamps a new time in each arm.
            continue
        if observation[key] != reference[key]:
            return "FAIL"
    return "PASS"


def observation_mismatches(observation: Mapping[str, object],
                           reference: Mapping[str, object]) -> Tuple[str, ...]:
    problems = []
    for key in OBSERVATION_KEYS:
        if key == "mtime_sha256":
            continue
        if observation.get(key) != reference.get(key):
            problems.append("%s differs: %r vs %r"
                            % (key, observation.get(key), reference.get(key)))
    return tuple(problems)


@dataclass(frozen=True)
class InvocationRecord:
    """One measured invocation of one workload, arm, repetition count and trial."""

    workload_id: str
    contract: str
    arm: str
    n: int
    trial: int
    index: int
    outcome: str
    t_ns: int
    a_ns: int
    observation: Mapping[str, object]
    reference_observation: Mapping[str, object]
    observation_manifest: Mapping[str, object]
    reference_observation_manifest: Mapping[str, object]
    prestate_sha256: str
    reference_prestate_sha256: str
    prestate_manifest: Mapping[str, object] = field(default_factory=dict)
    reference_prestate_manifest: Mapping[str, object] = field(default_factory=dict)
    components_ns: Mapping[str, int] = field(default_factory=dict)
    guard_cost_ns: int = 0
    reused: bool = False
    eligible: Optional[bool] = None
    oracle: str = "UNRESOLVED"
    oracle_mismatches: Tuple[str, ...] = ()
    engine_decision: Mapping[str, object] = field(default_factory=dict)
    experiment_cost_ns: int = 0
    fixture_sha256: str = ""
    environment_sha256: str = ""
    retry: int = 0
    attempt_id: str = ""
    diagnostics_sha256: str = ""
    guard_measured: Optional[bool] = None

    def __post_init__(self) -> None:
        if not WORKLOAD_ID.match(self.workload_id):
            raise RecordError("malformed workload id: %r" % (self.workload_id,))
        if self.contract not in CONTRACTS:
            raise RecordError("unregistered contract: %r" % (self.contract,))
        if self.arm not in ARMS:
            raise RecordError("unregistered arm: %r" % (self.arm,))
        if self.n not in REPETITIONS:
            raise RecordError("unregistered repetition count: %r" % (self.n,))
        _int(self.trial, "trial")
        _int(self.index, "index")
        _int(self.retry, "retry")
        if self.retry > 1:
            raise RecordError("at most one infrastructure re-attempt is registered")
        if self.index >= self.n:
            raise RecordError("index %d is outside a sequence of %d" % (self.index, self.n))
        if self.oracle not in ORACLE_STATES:
            raise RecordError("unregistered oracle state: %r" % (self.oracle,))
        _int(self.t_ns, "t_ns", minimum=0)
        _int(self.a_ns, "a_ns")
        if self.a_ns:
            raise RecordError("sequence setup is charged only by its own measurement")
        if self.t_ns > PER_TRIAL_TIMEOUT_NS:
            raise RecordError("record exceeds the per-trial timeout")
        _int(self.experiment_cost_ns, "experiment_cost_ns")
        _int(self.guard_cost_ns, "guard_cost_ns")
        if not isinstance(self.reused, bool):
            raise RecordError("reused must be boolean")
        if self.guard_measured is not None and not isinstance(self.guard_measured, bool):
            raise RecordError("guard_measured must be boolean or null")
        if self.eligible is not None and not isinstance(self.eligible, bool):
            raise RecordError("eligible must be boolean or null")
        _sha(self.fixture_sha256, "fixture_sha256")
        _sha(self.environment_sha256, "environment_sha256")
        _validate_observation(self.observation, "observation")
        _validate_observation(self.reference_observation, "reference_observation")
        _validate_manifest(self.observation, self.observation_manifest, "observation")
        _validate_manifest(self.reference_observation, self.reference_observation_manifest,
                           "reference_observation")
        _sha(self.prestate_sha256, "prestate_sha256")
        _sha(self.reference_prestate_sha256, "reference_prestate_sha256")
        self._validate_prestate_manifest(self.prestate_manifest, self.prestate_sha256,
                                         "prestate")
        self._validate_prestate_manifest(self.reference_prestate_manifest,
                                         self.reference_prestate_sha256,
                                         "reference_prestate")
        if not isinstance(self.oracle_mismatches, tuple):
            raise RecordError("oracle mismatches must be a tuple")

        derived = derived_oracle_state(
            self.observation, self.reference_observation,
            self.prestate_sha256, self.reference_prestate_sha256)
        if self.oracle != derived:
            raise RecordError(
                "claimed oracle state %r contradicts its raw observations (%r)"
                % (self.oracle, derived))
        if derived == "FAIL" and not self.oracle_mismatches:
            raise RecordError("a failing oracle must list its mismatches")
        if derived == "PASS" and self.oracle_mismatches:
            raise RecordError("a passing oracle cannot carry mismatches")

        if self.arm in ("native", "fresh"):
            self._validate_baseline()
        else:
            self._validate_engine()

    @staticmethod
    def _validate_prestate_manifest(manifest, digest: str, name: str) -> None:
        """A retained pre-state manifest must reconstruct the recorded digest."""
        if not isinstance(manifest, Mapping):
            raise RecordError("%s manifest is not a mapping" % name)
        if not manifest:
            return
        try:
            rebuilt = evidence.prestate_digest_from_manifest(manifest)
        except evidence.EvidenceError as error:
            raise RecordError("%s manifest is malformed: %s" % (name, error)) from error
        if rebuilt != digest:
            raise RecordError("%s manifest does not reconstruct the recorded digest" % name)

    def _validate_baseline(self) -> None:
        if self.outcome not in (NATIVE_OUTCOME, "harness_failure"):
            raise RecordError("%s arm may only use %r or a retained harness failure"
                              % (self.arm, NATIVE_OUTCOME))
        if self.reused or self.eligible is not None:
            raise RecordError("%s arm has no engine decision" % self.arm)
        if self.components_ns or self.guard_cost_ns:
            raise RecordError("%s arm has no engine cost components" % self.arm)
        if self.engine_decision:
            raise RecordError("%s arm has no engine decision to record" % self.arm)
        if self.experiment_cost_ns:
            raise RecordError("%s arm has no experiment-side engine cost" % self.arm)
        if self.outcome == "harness_failure" and self.oracle != "UNRESOLVED":
            raise RecordError("a baseline harness failure has an unresolved observation")

    def _validate_engine(self) -> None:
        if self.outcome not in OUTCOMES:
            raise RecordError("unknown engine outcome: %r" % (self.outcome,))
        if self.outcome in ("harness_failure", "missing_tool"):
            self._validate_components()
            if self.engine_decision:
                if set(self.engine_decision) != set(ENGINE_DECISION_KEYS):
                    raise RecordError("a preserved engine decision is malformed")
                kind = self.engine_decision["kind"]
                if kind not in ("executed", "reused"):
                    raise RecordError("unregistered engine kind: %r" % (kind,))
                if self.reused != (kind == "reused"):
                    raise RecordError("reuse flag disagrees with the engine kind")
                if (self.eligible is not None
                        and self.engine_decision["eligible_for_reuse"] is not self.eligible):
                    raise RecordError("engine decision eligibility disagrees with the record")
            elif self.reused or self.eligible is not None:
                raise RecordError("an unusable record without a decision has no claim")
            return
        if self.eligible is None:
            raise RecordError("engine arm must record eligibility")
        self._validate_components()
        if self.guard_cost_ns > self.components_ns.get("guard_validation", 0):
            raise RecordError("guard cost exceeds measured guard validation")

        if not isinstance(self.engine_decision, Mapping):
            raise RecordError("engine decision must be a mapping")
        if set(self.engine_decision) != set(ENGINE_DECISION_KEYS):
            raise RecordError("engine decision must name exactly %s" % (ENGINE_DECISION_KEYS,))
        kind = self.engine_decision["kind"]
        if kind not in ("executed", "reused"):
            raise RecordError("unregistered engine kind: %r" % (kind,))
        if not isinstance(self.engine_decision["eligible_for_reuse"], bool):
            raise RecordError("engine decision eligibility must be boolean")
        if self.engine_decision["eligible_for_reuse"] is not self.eligible:
            raise RecordError("engine decision eligibility disagrees with the record")
        if self.reused != (kind == "reused"):
            raise RecordError("reuse flag disagrees with the engine kind")

        if self.reused and self.outcome not in ("verified_reuse", "incorrect_hit"):
            raise RecordError("a reuse decision must be a reuse or an incorrect hit")
        if not self.reused and self.outcome in ("verified_reuse", "incorrect_hit"):
            raise RecordError("a reuse outcome requires a reuse decision")
        if self.outcome == "verified_reuse" and self.oracle != "PASS":
            raise RecordError("verified_reuse requires a passing oracle")
        if self.outcome == "incorrect_hit" and self.oracle != "FAIL":
            raise RecordError("an incorrect hit requires a failing oracle")
        if self.oracle == "FAIL" and self.outcome not in ("incorrect_hit", "harness_failure"):
            raise RecordError("a failing oracle must be an incorrect hit or a harness failure")
        if self.outcome == "guard_miss" and "fallback" not in self.components_ns:
            raise RecordError("a guard miss must record its fallback observation")
        if self.outcome == "ineligible_command" and self.eligible:
            raise RecordError("an ineligible command cannot be recorded as eligible")

    def _validate_components(self) -> None:
        if not isinstance(self.components_ns, Mapping):
            raise RecordError("components must be a mapping")
        unknown = set(self.components_ns) - set(PRODUCTION_COMPONENTS)
        if unknown:
            raise RecordError("unknown production component(s): %s" % ", ".join(sorted(unknown)))
        missing = set(PRODUCTION_COMPONENTS) - set(self.components_ns)
        if missing:
            raise RecordError("missing required cost component(s): %s" % ", ".join(sorted(missing)))
        total = 0
        for name in PRODUCTION_COMPONENTS:
            total += _int(self.components_ns[name], "component %s" % name)
        if total > self.t_ns:
            raise RecordError("components sum to %d ns above the measured %d ns" % (total, self.t_ns))

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA_VERSION,
            "study": STUDY,
            "revision": REVISION,
            "workload_id": self.workload_id,
            "contract": self.contract,
            "arm": self.arm,
            "n": self.n,
            "trial": self.trial,
            "index": self.index,
            "outcome": self.outcome,
            "t_ns": self.t_ns,
            "a_ns": self.a_ns,
            "components_ns": dict(self.components_ns),
            "guard_cost_ns": self.guard_cost_ns,
            "reused": self.reused,
            "eligible": self.eligible,
            "oracle": self.oracle,
            "oracle_mismatches": list(self.oracle_mismatches),
            "engine_decision": dict(self.engine_decision),
            "experiment_cost_ns": self.experiment_cost_ns,
            "observation": dict(self.observation),
            "reference_observation": dict(self.reference_observation),
            "observation_manifest": dict(self.observation_manifest),
            "reference_observation_manifest": dict(self.reference_observation_manifest),
            "prestate_sha256": self.prestate_sha256,
            "reference_prestate_sha256": self.reference_prestate_sha256,
            "prestate_manifest": dict(self.prestate_manifest),
            "reference_prestate_manifest": dict(self.reference_prestate_manifest),
            "fixture_sha256": self.fixture_sha256,
            "environment_sha256": self.environment_sha256,
            "retry": self.retry,
            "attempt_id": self.attempt_id,
            "diagnostics_sha256": self.diagnostics_sha256,
            "guard_measured": self.guard_measured,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "InvocationRecord":
        try:
            return cls(
                workload_id=data["workload_id"],
                contract=data["contract"],
                arm=data["arm"],
                n=data["n"],
                trial=data["trial"],
                index=data["index"],
                outcome=data["outcome"],
                t_ns=data["t_ns"],
                a_ns=data["a_ns"],
                components_ns=dict(data.get("components_ns", {})),
                guard_cost_ns=data.get("guard_cost_ns", 0),
                reused=data.get("reused", False),
                eligible=data.get("eligible"),
                oracle=data.get("oracle", "UNRESOLVED"),
                oracle_mismatches=tuple(data.get("oracle_mismatches", ())),
                engine_decision=dict(data.get("engine_decision", {})),
                experiment_cost_ns=data.get("experiment_cost_ns", 0),
                observation=data["observation"],
                reference_observation=data["reference_observation"],
                observation_manifest=data.get("observation_manifest", {}),
                reference_observation_manifest=data.get(
                    "reference_observation_manifest", {}),
                prestate_sha256=data["prestate_sha256"],
                reference_prestate_sha256=data["reference_prestate_sha256"],
                prestate_manifest=dict(data.get("prestate_manifest", {})),
                reference_prestate_manifest=dict(
                    data.get("reference_prestate_manifest", {})),
                fixture_sha256=data.get("fixture_sha256", ""),
                environment_sha256=data.get("environment_sha256", ""),
                retry=data.get("retry", 0),
                attempt_id=data.get("attempt_id", ""),
                diagnostics_sha256=data.get("diagnostics_sha256", ""),
                guard_measured=data.get("guard_measured"),
            )
        except KeyError as error:
            raise RecordError("missing raw field: %s" % error) from error


@dataclass(frozen=True)
class TrialRecord:
    """One independently initialised paired trial for one workload and N."""

    workload_id: str
    contract: str
    n: int
    trial: int
    fixture_sha256: str
    environment_sha256: str
    native_setup_ns: int
    tracejit_setup_ns: int
    fresh_setup_ns: int
    native: Tuple[InvocationRecord, ...]
    fresh: Tuple[InvocationRecord, ...]
    tracejit: Tuple[InvocationRecord, ...]
    arm_order: Tuple[str, ...] = ("fresh", "native", "tracejit")
    native_environment_sha256: str = ""
    fresh_environment_sha256: str = ""
    controlled_environment_sha256: str = ""
    setup_method: str = SETUP_METHOD
    fresh_procedure: str = "direct-subprocess"
    retries: int = 0

    def __post_init__(self) -> None:
        if not WORKLOAD_ID.match(self.workload_id):
            raise RecordError("malformed workload id: %r" % (self.workload_id,))
        if self.contract not in CONTRACTS:
            raise RecordError("unregistered contract: %r" % (self.contract,))
        if self.n not in REPETITIONS:
            raise RecordError("unregistered repetition count: %r" % (self.n,))
        _int(self.trial, "trial")
        _int(self.retries, "retries")
        if self.retries > 1:
            raise RecordError("at most one infrastructure re-attempt is registered per trial")
        if self.setup_method != SETUP_METHOD:
            raise RecordError("sequence setup must use an independent span")
        if self.fresh_procedure not in FRESH_PROCEDURES:
            raise RecordError("unregistered fresh-reference procedure: %r"
                              % (self.fresh_procedure,))
        expected_procedure = ("direct-subprocess" if self.contract == "native"
                              else "audited-direct-repeat-v1")
        if self.fresh_procedure != expected_procedure:
            raise RecordError("fresh-reference procedure %r does not match contract %r"
                              % (self.fresh_procedure, self.contract))
        for name in ("native_setup_ns", "tracejit_setup_ns", "fresh_setup_ns"):
            _int(getattr(self, name), name)
        if sorted(self.arm_order) != ["fresh", "native", "tracejit"]:
            raise RecordError("arm order must contain each arm once")
        _sha(self.fixture_sha256, "fixture_sha256")
        _sha(self.environment_sha256, "environment_sha256")
        _sha(self.native_environment_sha256, "native_environment_sha256")
        _sha(self.fresh_environment_sha256, "fresh_environment_sha256")
        _sha(self.controlled_environment_sha256, "controlled_environment_sha256")
        for arm_name, records in (("native", self.native), ("fresh", self.fresh),
                                  ("tracejit", self.tracejit)):
            if len(records) != self.n:
                raise RecordError("%s arm has %d records, %d required"
                                  % (arm_name, len(records), self.n))
            for index, record in enumerate(records):
                if record.arm != arm_name:
                    raise RecordError("%s arm contains a %r record" % (arm_name, record.arm))
                if (record.workload_id, record.contract, record.n, record.trial) != (
                        self.workload_id, self.contract, self.n, self.trial):
                    raise RecordError("arm record identity does not match its trial")
                if record.index != index:
                    raise RecordError("invocation indices must be consecutive from zero")
                if record.fixture_sha256 != self.fixture_sha256:
                    raise RecordError("arm records disagree about the fixture digest")
                # ``environment_sha256`` is the independently approved pin for
                # the trial. Each invocation carries its own arm environment,
                # which the verifier binds to the recorded arm digest.
                if arm_name == "native":
                    expected_environment = self.native_environment_sha256
                elif arm_name == "fresh":
                    expected_environment = self.fresh_environment_sha256
                else:
                    expected_environment = self.controlled_environment_sha256
                if record.environment_sha256 != expected_environment:
                    raise RecordError(
                        "%s arm record carries an environment that is not its arm "
                        "environment" % arm_name)

    @property
    def baseline_cost_ns(self) -> int:
        """B_i(N) = A_i + sum of the measured native invocations."""
        return self.native_setup_ns + sum(record.t_ns for record in self.native)

    @property
    def controlled_cost_ns(self) -> int:
        """T_i(N) = A_i + sum of the measured controlled invocations."""
        return self.tracejit_setup_ns + sum(record.t_ns for record in self.tracejit)

    @property
    def clean(self) -> bool:
        return all(record.outcome not in UNUSABLE_OUTCOMES
                   for record in self.native + self.fresh + self.tracejit)

    @property
    def incorrect_hit(self) -> bool:
        return any(record.outcome == "incorrect_hit" for record in self.tracejit)

    @property
    def unresolved(self) -> bool:
        return any(record.oracle == "UNRESOLVED"
                   for record in self.native + self.fresh + self.tracejit)

    @property
    def repeated_outcome(self) -> str:
        """The canonical engine outcome for the sequence, by frozen priority."""
        outcomes = [record.outcome for record in self.tracejit]
        for candidate in ("incorrect_hit", "harness_failure", "missing_tool",
                          "verified_reuse", "guard_miss", "conservative_refusal",
                          "ineligible_command"):
            if candidate in outcomes:
                return candidate
        raise RecordError("tracejit arm has no registered outcome")

    def to_dict(self) -> dict:
        return {
            "schema": SCHEMA_VERSION,
            "study": STUDY,
            "revision": REVISION,
            "workload_id": self.workload_id,
            "contract": self.contract,
            "n": self.n,
            "trial": self.trial,
            "fixture_sha256": self.fixture_sha256,
            "environment_sha256": self.environment_sha256,
            "native_setup_ns": self.native_setup_ns,
            "tracejit_setup_ns": self.tracejit_setup_ns,
            "fresh_setup_ns": self.fresh_setup_ns,
            "setup_method": self.setup_method,
            "arm_order": list(self.arm_order),
            "native_environment_sha256": self.native_environment_sha256,
            "fresh_environment_sha256": self.fresh_environment_sha256,
            "controlled_environment_sha256": self.controlled_environment_sha256,
            "fresh_procedure": self.fresh_procedure,
            "retries": self.retries,
            "native": [record.to_dict() for record in self.native],
            "fresh": [record.to_dict() for record in self.fresh],
            "tracejit": [record.to_dict() for record in self.tracejit],
        }

    @classmethod
    def from_dict(cls, data: dict) -> "TrialRecord":
        try:
            return cls(
                workload_id=data["workload_id"],
                contract=data["contract"],
                n=data["n"],
                trial=data["trial"],
                fixture_sha256=data["fixture_sha256"],
                environment_sha256=data["environment_sha256"],
                native_setup_ns=data["native_setup_ns"],
                tracejit_setup_ns=data["tracejit_setup_ns"],
                fresh_setup_ns=data["fresh_setup_ns"],
                native=tuple(InvocationRecord.from_dict(item) for item in data["native"]),
                fresh=tuple(InvocationRecord.from_dict(item) for item in data["fresh"]),
                tracejit=tuple(InvocationRecord.from_dict(item) for item in data["tracejit"]),
                arm_order=tuple(data.get("arm_order", ("fresh", "native", "tracejit"))),
                native_environment_sha256=data.get("native_environment_sha256", ""),
                fresh_environment_sha256=data.get("fresh_environment_sha256", ""),
                controlled_environment_sha256=data.get("controlled_environment_sha256", ""),
                setup_method=data.get("setup_method", SETUP_METHOD),
                fresh_procedure=data.get("fresh_procedure", "direct-subprocess"),
                retries=data.get("retries", 0),
            )
        except KeyError as error:
            raise RecordError("missing raw field: %s" % error) from error


def dumps(record: TrialRecord) -> str:
    return json.dumps(record.to_dict(), sort_keys=True, allow_nan=False)


def loads(line: str) -> TrialRecord:
    return TrialRecord.from_dict(json.loads(line))


def is_finite_number(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value))
