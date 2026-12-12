"""Measurement runner for TJ-E001 revision 1.3.1.

Review items E001-B3, E001-B7, E001-B9 and E001-B10.

* Sequence setup ``A_i`` is measured by its own span around arm initialisation.
  The first invocation's duration is recorded once, as its own ``t_ns``, and is
  never copied into setup.
* Every invocation starts from a restored copy of the registered pristine input,
  so a mutating workload has the same pre-state at every repetition while the
  engine cache is retained across the repetitions of one arm.
* Each measured arm has its own environment. The native baseline never sees the
  contract variables of the controlled arm.
* The actual production decision, the delivered observation and the fresh
  reference observation are stored on every invocation.
* No clearance logic lives here. The single entry point is
  ``experiment.run_experiment``.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, List, Mapping, Optional, Sequence, Tuple

from . import evidence, oracle
from .adapter import (AdapterError, EngineReport, InfrastructureFault, ProcessResult,
                      ProductionAdapter, SubprocessInvoker, identity_inputs,
                      native_argv, validate_components)
from .grant import ClearanceError, Grant
from .model import (CONTRACTS, PER_INVOCATION_TIMEOUT_NS, PER_TRIAL_TIMEOUT_NS,
                    PRODUCTION_COMPONENTS, REPETITIONS, TRIALS, UNRESOLVED_SHA,
                    InvocationRecord, TrialRecord, derived_oracle_state,
                    observation_mismatches)
from .registry import Population

GUARD_PROFILE_TRIALS = 32
RANDOMISATION_SEED = 20261209
PER_INVOCATION_TIMEOUT_S = PER_INVOCATION_TIMEOUT_NS / 1_000_000_000
FOOTER = ""
CACHE_STATE = "one empty cache root per arm and trial, retained across repetitions, removed after the trial"
ARM_ISOLATION = "separate TMPDIR, cache root and restored working directory per arm and invocation"
MIXED_CONTRACT_POLICY = {
    "primary": "frozen-mix combined estimate over all three contract strata",
    "match_rule": "a claimed hit is verified only against a fresh execution under its own contract",
    "cross_contract_substitution": False,
    "strata_reported_separately": True,
    "combined_estimate_requires": "every contract stratum complete and valid",
    "contracts": list(CONTRACTS),
}


class RunnerError(RuntimeError):
    """A trial cannot continue without fabricating a measurement."""


class InvalidSchedule(ValueError):
    pass


class HostUnstable(RunnerError):
    """The host-stability gate rejected the trial."""


@dataclass(frozen=True)
class TrialPlan:
    workload_id: str
    n: int
    trial: int
    arms: Tuple[str, ...]


def _shuffle(seed_parts: Sequence[object], values: Sequence[str]) -> Tuple[str, ...]:
    seed = ":".join(str(part) for part in seed_parts)
    digest = hashlib.sha256(seed.encode()).digest()
    rng = random.Random(int.from_bytes(digest, "big"))
    items = list(values)
    rng.shuffle(items)
    return tuple(items)


def arm_order(workload_id: str, n: int, trial: int) -> Tuple[str, ...]:
    return _shuffle((RANDOMISATION_SEED, workload_id, n, trial), ("fresh", "native", "tracejit"))


def workload_order(workload_ids: Sequence[str]) -> Tuple[str, ...]:
    return _shuffle((RANDOMISATION_SEED, "workload-order"), workload_ids)


def plan(workload_ids: Sequence[str], repetitions: Sequence[int], *,
         guard_profile_ids: Sequence[str] = ()) -> List[TrialPlan]:
    """Frozen, deterministic schedule. Same inputs give the same schedule."""
    ids = list(workload_ids)
    if len(set(ids)) != len(ids):
        raise InvalidSchedule("duplicate workload id")
    guard = set(guard_profile_ids)
    if not guard <= set(ids):
        raise InvalidSchedule("guard-profile id is not in the workload set")
    schedule: List[TrialPlan] = []
    for workload_id in workload_order(ids):
        trials = GUARD_PROFILE_TRIALS if workload_id in guard else TRIALS
        for n in repetitions:
            if n not in REPETITIONS:
                raise InvalidSchedule("unregistered repetition count: %r" % (n,))
            for trial in range(trials):
                schedule.append(TrialPlan(workload_id, n, trial,
                                          arm_order(workload_id, n, trial)))
    return schedule


def _require_registered_prestate(actual, expected, label: str) -> None:
    """The restored work tree must equal the registered input tree exactly.

    This covers the root directory and every metadata field the input
    preflight verified, including modification times. A command may change
    them, but every repetition must start from the registered state.
    """
    if set(actual.entries) != set(expected.entries):
        raise RunnerError("%s: restored pre-state paths differ from the registered input"
                          % label)
    for path, expected_entry in expected.entries.items():
        if actual.entries[path] != expected_entry:
            raise RunnerError(
                "%s: restored pre-state entry %r differs from the registered input"
                % (label, path))


def _digest_env(env: Mapping[str, str]) -> str:
    payload = json.dumps(dict(sorted(env.items())), separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _measure(function: Callable[[], object]) -> Tuple[int, object]:
    start = time.monotonic_ns()
    value = function()
    return time.monotonic_ns() - start, value


class Sandbox:
    """Runner-owned sandbox. No caller callback decides where a workload runs."""

    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def trial_root(self, workload_id: str, trial: int) -> Path:
        return self.root / workload_id / ("trial-%03d" % trial)

    def working_directory(self, workload_id: str, trial: int, arm: str) -> Path:
        """One stable absolute path for every repetition of one arm.

        The pinned production cache key hashes the current working directory.
        A new directory per repetition would give a new key and suppress every
        intended hit. The path, not the contents, stays fixed; the registered
        pre-state is restored at that same path before each invocation.
        """
        return self.trial_root(workload_id, trial) / ("%s-work" % arm)

    def restore(self, pristine, workload_id: str, trial: int, arm: str,
                expected=None) -> Path:
        target = self.working_directory(workload_id, trial, arm)
        oracle.restore_tree(pristine, target)
        if expected is not None:
            _require_registered_prestate(oracle.capture_tree(target), expected,
                                         str(target))
        return target

    def cache_root(self, workload_id: str, trial: int, arm: str) -> Path:
        path = self.trial_root(workload_id, trial) / ("cache-%s" % arm)
        if path.exists():
            shutil.rmtree(path)
        path.mkdir(parents=True)
        return path

    def close_trial(self, workload_id: str, trial: int) -> None:
        path = self.trial_root(workload_id, trial)
        if path.exists():
            shutil.rmtree(path)


@dataclass
class RawInvocation:
    index: int
    result: ProcessResult
    prestate: oracle.Observation
    observation: oracle.Observation
    report: Optional[EngineReport] = None
    timed_out: bool = False
    failed: bool = False
    retry: int = 0
    failure: str = ""
    components: Optional[Mapping[str, int]] = None
    guard_cost_ns: int = 0
    experiment_cost_ns: int = 0
    attempt_id: str = ""
    diagnostics_sha256: str = ""


def _missing_observation() -> oracle.Observation:
    return oracle.Observation(stdout=None, stderr=None, exit_status=None, entries=None)


def _attach(observation: oracle.Observation, result: ProcessResult) -> oracle.Observation:
    observation.stdout = result.stdout
    observation.stderr = result.stderr
    observation.exit_status = result.exit_status
    return observation


def _run_one(invoker, argv, *, cwd: str, env: Mapping[str, str]) -> ProcessResult:
    return invoker.run(argv, cwd=cwd, env=env, timeout_s=PER_INVOCATION_TIMEOUT_S)


def _attempt_record(result, *, retry: int, failed: bool, failure: str,
                    timed_out: bool, prestate, observation=None,
                    report=None, process_observed: bool = True,
                    attempt_id: str = "") -> dict:
    """One attempted invocation, with its original process observation.

    The original bytes are retained as hex, not only as digests. The record is
    written before report parsing or instrumentation work, so a later defect
    cannot erase what the process produced.
    """
    record = {
        "attempt_id": attempt_id,
        "retry": retry,
        "failed": failed,
        "timed_out": timed_out,
        "failure": failure,
        "duration_ns": result.duration_ns if result is not None else None,
        "exit_status": result.exit_status if result is not None else None,
        "stdout_sha256": (oracle.content_digest(result.stdout)
                         if result is not None else None),
        "stderr_sha256": (oracle.content_digest(result.stderr)
                         if result is not None else None),
        "stdout_hex": result.stdout.hex() if result is not None else None,
        "stderr_hex": result.stderr.hex() if result is not None else None,
        "diagnostics_hex": (getattr(result, "diagnostics", b"").hex()
                            if result is not None else None),
        "diagnostics_sha256": (oracle.content_digest(
            getattr(result, "diagnostics", b"")) if result is not None else None),
        "delivered_stdout_sha256": (oracle.content_digest(observation.stdout)
                                    if observation is not None and observation.stdout is not None
                                    else None),
        "delivered_stderr_sha256": (oracle.content_digest(observation.stderr)
                                    if observation is not None and observation.stderr is not None
                                    else None),
        "prestate_sha256": oracle.prestate_digest(prestate),
        "prestate_manifest": evidence.manifest_for(prestate),
        "process_observed": process_observed,
        "report": None if report is None else report.decision(),
    }
    if observation is not None:
        record["observation"] = oracle.observation_record(observation)
        record["observation_manifest"] = evidence.manifest_for(observation)
    return record


def _raw_for(invoker, adapter, tokens, *, arm: str, cwd: str,
             env: Mapping[str, str], index: int, instrumentation,
             approved_procedures, fault_sink, restore, retry_budget,
             attempt_sink=None, attempt_prefix: str = "") -> RawInvocation:
    prestate = oracle.capture_tree(cwd)
    retry = 0

    def persist(result, *, failed, failure, timed_out, observation=None,
                report=None, process_observed=True, phase="process"):
        if attempt_sink is not None:
            payload = _attempt_record(
                result, retry=retry, failed=failed, failure=failure,
                timed_out=timed_out, prestate=prestate, observation=observation,
                report=report, process_observed=process_observed,
                attempt_id="%s:%d:%s" % (attempt_prefix, retry, phase))
            payload["phase"] = phase
            attempt_sink(payload)

    while True:
        start = time.monotonic_ns()
        try:
            if arm == "tracejit":
                result = _run_one(invoker, adapter.argv(tokens), cwd=cwd, env=env)
            else:
                result = _run_one(invoker, native_argv(tokens), cwd=cwd, env=env)
        except InfrastructureFault as error:
            # There is no process result to preserve. Do not invent empty streams.
            persist(None, failed=True, failure=str(error), timed_out=False,
                    process_observed=False)
            if retry >= 1:
                if fault_sink is not None:
                    fault_sink({"index": index, "arm": arm, "retry": retry,
                                "attempt_id": "%s:%d:process" % (attempt_prefix, retry),
                                "reason": str(error)})
                return RawInvocation(index=index, result=ProcessResult(
                    stdout=b"", stderr=b"", exit_status=-1,
                    duration_ns=time.monotonic_ns() - start),
                    prestate=prestate, observation=_missing_observation(),
                    timed_out=False, failed=True, retry=retry, failure=str(error),
                    attempt_id="%s:%d:process" % (attempt_prefix, retry))
            if retry_budget["used"] >= 1:
                if fault_sink is not None:
                    fault_sink({"index": index, "arm": arm, "retry": retry,
                                "attempt_id": "%s:%d:process" % (attempt_prefix, retry),
                                "reason": str(error), "reattempted": False,
                                "retry_limit_reached": True})
                return RawInvocation(index=index, result=ProcessResult(
                    stdout=b"", stderr=b"", exit_status=-1,
                    duration_ns=time.monotonic_ns() - start),
                    prestate=prestate, observation=_missing_observation(),
                    failed=True, retry=retry, failure=str(error),
                    attempt_id="%s:%d:process" % (attempt_prefix, retry))
            retry_budget["used"] = 1
            retry = 1
            if fault_sink is not None:
                fault_sink({"index": index, "arm": arm, "retry": 0,
                            "attempt_id": "%s:0:process" % attempt_prefix,
                            "reason": str(error), "reattempted": True})
            restore()
            prestate = oracle.capture_tree(cwd)
            continue
        except FileNotFoundError as error:
            persist(None, failed=True, failure="missing tool: %s" % error,
                    timed_out=False, process_observed=False)
            return RawInvocation(index=index, result=ProcessResult(
                stdout=b"", stderr=str(error).encode(), exit_status=127,
                duration_ns=0), prestate=prestate,
                observation=_missing_observation(), failed=True,
                retry=retry, failure="missing tool: %s" % error,
                attempt_id="%s:%d:process" % (attempt_prefix, retry))

        # Durable at the process boundary: persist before parsing or timing.
        persist(result, failed=result.timed_out, failure="",
                timed_out=result.timed_out)
        if arm == "tracejit":
            if result.timed_out:
                report = None
            elif result.report is not None:
                report = result.report
            else:
                try:
                    report = adapter.parse_report(result.stdout)
                except AdapterError as error:
                    # The original process result is already durable. A
                    # malformed report is an experiment defect, not a retry.
                    persist(result, failed=True, failure=str(error),
                            timed_out=False, phase="defect")
                    return RawInvocation(
                        index=index, result=result, prestate=prestate,
                        observation=_attach(oracle.capture_tree(cwd), result),
                                                         report=None, retry=retry, failed=True,
                        failure=str(error),
                        attempt_id="%s:%d:defect" % (attempt_prefix, retry))
        else:
            report = None

        experiment_start = time.monotonic_ns()
        observation = _attach(oracle.capture_tree(cwd), result)
        if report is not None:
            observation.stdout = report.stdout
            observation.stderr = report.stderr
            observation.exit_status = report.exit_code
        experiment_cost = time.monotonic_ns() - experiment_start
        if attempt_sink is not None:
            # Update the same attempt with the post-process observation. The
            # original bytes are already durable above.
            persist(result, failed=result.timed_out, failure="",
                    timed_out=result.timed_out, observation=observation,
                    report=report, phase="observation")
        if arm != "tracejit":
            return RawInvocation(index=index, result=result, prestate=prestate,
                                 observation=observation, retry=retry,
                                 experiment_cost_ns=experiment_cost,
                                 attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                                 diagnostics_sha256=oracle.content_digest(
                                     getattr(result, "diagnostics", b"")))

        if result.timed_out or report is None:
            return RawInvocation(index=index, result=result, prestate=prestate,
                                 observation=observation, report=report,
                                 timed_out=result.timed_out, retry=retry,
                                 failure="controlled invocation timed out"
                                 if result.timed_out else "no production report",
                                 attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                                 diagnostics_sha256=oracle.content_digest(
                                     getattr(result, "diagnostics", b"")))
        try:
            components = validate_components(
                instrumentation.components(report=report, cwd=cwd),
                instrumentation.procedure_id, approved_procedures)
            guard_cost = instrumentation.guard_cost_ns(report=report, components=components)
        except AdapterError as error:
            return RawInvocation(index=index, result=result, prestate=prestate,
                                 observation=observation, report=report, retry=retry,
                                 failed=True, failure=str(error),
                                 attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                                 diagnostics_sha256=oracle.content_digest(
                                     getattr(result, "diagnostics", b"")))
        if not isinstance(guard_cost, int) or isinstance(guard_cost, bool) or guard_cost < 0:
            return RawInvocation(index=index, result=result, prestate=prestate,
                                 observation=observation, report=report, retry=retry,
                                 failed=True, failure="guard cost is not measured",
                                 attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                                 diagnostics_sha256=oracle.content_digest(
                                     getattr(result, "diagnostics", b"")))
        if sum(components.values()) > result.duration_ns:
            return RawInvocation(index=index, result=result, prestate=prestate,
                                 observation=observation, report=report, retry=retry,
                                 failed=True,
                                 failure="measured components exceed the invocation",
                                 attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                                 diagnostics_sha256=oracle.content_digest(
                                     getattr(result, "diagnostics", b"")))
        return RawInvocation(index=index, result=result, prestate=prestate,
                             observation=observation, report=report, retry=retry,
                             components=components, guard_cost_ns=guard_cost,
                             experiment_cost_ns=experiment_cost,
                             attempt_id="%s:%d:observation" % (attempt_prefix, retry),
                             diagnostics_sha256=oracle.content_digest(
                                 getattr(result, "diagnostics", b"")))


def _deferred(index: int, prestate: oracle.Observation, reason: str) -> RawInvocation:
    return RawInvocation(index=index,
                         result=ProcessResult(stdout=b"", stderr=b"", exit_status=-1,
                                              duration_ns=0),
                         prestate=prestate, observation=_missing_observation(),
                         failed=True, failure=reason)


def _records(*, workload_id: str, contract: str, arm: str, n: int, trial: int,
             raws: Sequence[RawInvocation], reference: Sequence[RawInvocation],
             fixture: str, environment: str,
             blob_store=None) -> Tuple[InvocationRecord, ...]:
    records = []
    for raw in raws:
        ref = reference[raw.index] if raw.index < len(reference) else None
        if ref is None:
            ref_observation = _missing_observation()
            ref_prestate = UNRESOLVED_SHA
        else:
            ref_observation = ref.observation
            ref_prestate = oracle.prestate_digest(ref.prestate) if not ref.failed else UNRESOLVED_SHA
        observation = oracle.observation_record(raw.observation)
        reference_record = oracle.observation_record(ref_observation)
        observation_manifest = evidence.manifest_for(raw.observation)
        reference_manifest = evidence.manifest_for(ref_observation)
        if blob_store is not None:
            evidence.store_observation(blob_store, raw.observation)
            evidence.store_observation(blob_store, ref_observation)
            evidence.store_observation(blob_store, raw.prestate)
            if ref is not None:
                evidence.store_observation(blob_store, ref.prestate)
        # B12.1: a later measurement failure must not discard a pre-state that
        # was independently captured before the invocation.
        prestate = (oracle.prestate_digest(raw.prestate)
                    if raw.prestate is not None else UNRESOLVED_SHA)
        prestate_manifest = (evidence.prestate_manifest_for(raw.prestate)
                             if raw.prestate is not None else {})
        reference_prestate_manifest = ({} if ref is None or ref.failed
                                       else evidence.prestate_manifest_for(ref.prestate))
        state = derived_oracle_state(observation, reference_record, prestate, ref_prestate)
        mismatches = observation_mismatches(observation, reference_record) \
            if state == "FAIL" else ()

        if arm in ("native", "fresh"):
            outcome = "harness_failure" if (raw.failed or raw.timed_out) else "native_reference"
            records.append(InvocationRecord(
                workload_id=workload_id, contract=contract, arm=arm, n=n, trial=trial,
                index=raw.index, outcome=outcome, t_ns=raw.result.duration_ns, a_ns=0,
                observation=observation, reference_observation=reference_record,
                observation_manifest=observation_manifest,
                reference_observation_manifest=reference_manifest,
                prestate_sha256=prestate, reference_prestate_sha256=ref_prestate,
                prestate_manifest=prestate_manifest,
                reference_prestate_manifest=reference_prestate_manifest,
                oracle=state, oracle_mismatches=mismatches,
                experiment_cost_ns=0, fixture_sha256=fixture,
                environment_sha256=environment, retry=raw.retry,
                attempt_id=raw.attempt_id,
                diagnostics_sha256=raw.diagnostics_sha256,
                guard_measured=False))
            continue

        report = raw.report
        if raw.failed or raw.timed_out or report is None:
            outcome = "harness_failure"
            engine_decision = {} if report is None else report.decision()
            eligible = None if report is None else report.eligible_for_reuse
            reused = False if report is None else report.reused
            components = {name: 0 for name in PRODUCTION_COMPONENTS}
            guard_cost = 0
        else:
            outcome = ("harness_failure" if report.reused and state == "UNRESOLVED"
                       else report.outcome(state))
            engine_decision = report.decision()
            eligible = report.eligible_for_reuse
            reused = report.reused
            components = dict(raw.components or {})
            guard_cost = raw.guard_cost_ns
        records.append(InvocationRecord(
            workload_id=workload_id, contract=contract, arm=arm, n=n, trial=trial,
            index=raw.index, outcome=outcome, t_ns=raw.result.duration_ns, a_ns=0,
            observation=observation, reference_observation=reference_record,
            observation_manifest=observation_manifest,
            reference_observation_manifest=reference_manifest,
            prestate_sha256=prestate, reference_prestate_sha256=ref_prestate,
            prestate_manifest=prestate_manifest,
            reference_prestate_manifest=reference_prestate_manifest,
            components_ns=components, guard_cost_ns=guard_cost,
            reused=reused, eligible=eligible, oracle=state,
            oracle_mismatches=mismatches, engine_decision=engine_decision,
                            experiment_cost_ns=raw.experiment_cost_ns, fixture_sha256=fixture,
                environment_sha256=environment, retry=raw.retry,
                attempt_id=raw.attempt_id,
                diagnostics_sha256=raw.diagnostics_sha256,
                guard_measured=raw.components is not None))
    return tuple(records)


def _arm_environment(base: Mapping[str, str], *, contract: str,
                     contract_env: Optional[Mapping[str, str]],
                     tmpdir: Path, cache_root: Optional[Path]) -> dict:
    env = dict(base)
    env["TMPDIR"] = str(tmpdir)
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["TZ"] = "UTC"
    if cache_root is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache_root)
        env["TRACEJIT_ADMISSION"] = "always"
    if contract != "native" and contract_env:
        env.update(contract_env)
    return env


def execute_trial(entry: TrialPlan, *, population: Population, input_root, environment_pin: dict,
                  sandbox: Sandbox, invoker, adapter_factory, grant,
                  instrumentation, approved_procedures,
                  fault_sink=None, raw_sink=None, blob_store=None) -> TrialRecord:
    """Run one paired trial. Clearance is checked at this boundary."""
    if not isinstance(grant, Grant):
        raise ClearanceError(
            "the execution boundary requires an authenticated Grant object")
    grant.covers(entry.workload_id, entry.n)
    spec = population.spec(entry.workload_id)
    adapter = adapter_factory(spec.contract)
    # B8.2: a test-mode grant must never reach the production subprocess
    # adapter, even when every workload and repetition coordinate is valid.
    if grant.test_mode and (isinstance(adapter, ProductionAdapter)
                            or isinstance(invoker, SubprocessInvoker)):
        raise ClearanceError(
            "a test-mode grant cannot reach production execution objects")
    tokens = population.command_argv(entry.workload_id)
    fixture = population.fixture_digest(entry.workload_id)
    environment_digest = environment_pin.get("fingerprint")
    if not environment_digest:
        raise RunnerError("environment pin has no fingerprint")
    pristine = Path(input_root) / population.input_root(entry.workload_id)
    if not pristine.is_dir():
        raise RunnerError("registered input is missing: %s" % pristine)
    pristine_tree = oracle.capture_tree(pristine)
    # The base environment is part of the frozen pin. A caller cannot supply a
    # per-trial override; the approved environment is the only source.
    base = dict(environment_pin.get("base_env") or {})
    if not base:
        raise RunnerError("environment pin has no frozen base environment")
    tmp = sandbox.trial_root(entry.workload_id, entry.trial) / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)

    deadline = time.monotonic_ns() + PER_TRIAL_TIMEOUT_NS
    raws = {}
    setups = {}
    retry_budget = {"used": 0}

    def run_arm(arm: str, env: Mapping[str, str], cache_root: Optional[Path]) -> List[RawInvocation]:
        produced: List[RawInvocation] = []
        attempt_argv = (adapter.argv(tokens) if arm == "tracejit"
                        else native_argv(tokens))
        for index in range(entry.n):
            if time.monotonic_ns() > deadline:
                produced.append(_deferred(index, oracle.capture_tree(pristine),
                                          "registered per-trial timeout"))
                continue
            cwd = sandbox.restore(pristine, entry.workload_id, entry.trial, arm,
                                  pristine_tree)
            def attempt_sink(attempt):
                if raw_sink is not None:
                    raw_sink({
                        "workload_id": entry.workload_id, "n": entry.n,
                        "trial": entry.trial, "arm": arm, "index": index,
                        "argv": attempt_argv, "cwd": str(cwd),
                        "identity": identity_inputs(str(cwd), env),
                        **attempt,
                    })
            def fault_record(payload):
                if fault_sink is not None:
                    fault_sink({"workload_id": entry.workload_id, "n": entry.n,
                                "trial": entry.trial, "arm": arm, "index": index,
                                **payload})
            raw = _raw_for(
                invoker, adapter, tokens, arm=arm, cwd=str(cwd), env=env,
                index=index, instrumentation=instrumentation,
                approved_procedures=approved_procedures, fault_sink=fault_record,
                restore=lambda: sandbox.restore(
                    pristine, entry.workload_id, entry.trial, arm, pristine_tree),
                retry_budget=retry_budget, attempt_sink=attempt_sink,
                attempt_prefix="%s:%d:%d:%s:%d" % (
                    entry.workload_id, entry.n, entry.trial, arm, index))
            produced.append(raw)
        return produced

    environment_digests = {}
    for arm in entry.arms:
        if arm == "fresh":
            setups[arm], env = _measure(
                lambda: _arm_environment(base, contract=spec.contract,
                                         contract_env=None, tmpdir=tmp,
                                         cache_root=None))
            environment_digests[arm] = _digest_env(env)
            raws[arm] = run_arm("fresh", env, None)
            continue
        if arm == "native":
            setups[arm], env = _measure(
                lambda: _arm_environment(base, contract="native", contract_env=None,
                                         tmpdir=tmp, cache_root=None))
            environment_digests[arm] = _digest_env(env)
            raws[arm] = run_arm("native", env, None)
            continue

        def initialise_controlled_arm():
            cache = sandbox.cache_root(entry.workload_id, entry.trial, "tracejit")
            return _arm_environment(base, contract=spec.contract,
                                    contract_env=None, tmpdir=tmp,
                                    cache_root=cache)
        setups[arm], env = _measure(initialise_controlled_arm)
        environment_digests[arm] = _digest_env(env)
        raws[arm] = run_arm("tracejit", env, None)

    for arm in ("fresh", "native", "tracejit"):
        if arm not in raws:
            raise RunnerError("registered arm %r did not run" % arm)
    native_digest = environment_digests["native"]
    fresh_digest = environment_digests["fresh"]
    controlled_digest = environment_digests["tracejit"]
    if spec.contract != "native" and native_digest == controlled_digest:
        raise RunnerError("the controlled arm would run with the native environment")

    reference = raws["fresh"]
    trial = TrialRecord(
        workload_id=entry.workload_id,
        contract=spec.contract,
        n=entry.n,
        trial=entry.trial,
        fixture_sha256=fixture,
        environment_sha256=environment_digest,
        native_setup_ns=setups["native"],
        tracejit_setup_ns=setups["tracejit"],
        fresh_setup_ns=setups["fresh"],
        native=_records(workload_id=entry.workload_id, contract=spec.contract,
                        arm="native", n=entry.n, trial=entry.trial,
                        raws=raws["native"], reference=reference,
                        fixture=fixture, environment=native_digest,
                        blob_store=blob_store),
        fresh=_records(workload_id=entry.workload_id, contract=spec.contract,
                       arm="fresh", n=entry.n, trial=entry.trial,
                       raws=raws["fresh"], reference=reference,
                       fixture=fixture, environment=fresh_digest,
                       blob_store=blob_store),
        tracejit=_records(workload_id=entry.workload_id, contract=spec.contract,
                          arm="tracejit", n=entry.n, trial=entry.trial,
                          raws=raws["tracejit"], reference=reference,
                          fixture=fixture, environment=controlled_digest,
                          blob_store=blob_store),
        arm_order=tuple(entry.arms),
        native_environment_sha256=native_digest,
        fresh_environment_sha256=fresh_digest,
        controlled_environment_sha256=controlled_digest,
        fresh_procedure=("direct-subprocess" if spec.contract == "native"
                         else "audited-direct-repeat-v1"),
        retries=retry_budget["used"],
    )
    sandbox.close_trial(entry.workload_id, entry.trial)
    return trial


def run_schedule(schedule: Sequence[TrialPlan], *, population: Population, input_root,
                 environment_pin: dict, work_root, invoker, adapter_factory,
                 instrumentation, approved_procedures, grant,
                 writer, stability) -> int:
    """Execute a frozen schedule, persisting each trial before the next starts."""
    sandbox = Sandbox(work_root)
    written = 0
    for entry in schedule:
        trial = execute_trial(
            entry, population=population, input_root=input_root,
            environment_pin=environment_pin, sandbox=sandbox, invoker=invoker,
            adapter_factory=adapter_factory, grant=grant,
            instrumentation=instrumentation,
            approved_procedures=approved_procedures,
            fault_sink=lambda fault: writer.fault(dict(fault, workload_id=entry.workload_id,
                                                       trial=entry.trial)),
            raw_sink=writer.raw, blob_store=getattr(writer, "blobs", None))
        writer.trial(trial)
        written += 1
        stability.check()
    return written
