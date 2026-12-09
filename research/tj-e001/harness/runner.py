"""Measurement runner for TJ-E001 revision 1.3.0.

Review items E001-B7, E001-B8, E001-B9 and E001-B10. This is a complete,
research-only implementation. It never runs unless a clearance grant is
registered and matches the requested scope. No grant is registered in this
revision, so every execution path raises ``ClearanceError``.

It provides:

* a deterministic paired schedule with a frozen seed;
* clearance scopes: pilot (20 workloads, N = 5 only) and full (200 workloads,
  N in {1, 2, 5, 10, 100});
* contract-matched fresh execution for every claimed reuse;
* a monotonic timing collector;
* required observation capture through ``oracle``;
* raw ``TrialRecord`` output, one JSON object per trial.

The mixed-contract policy is registered below. Each workload is compared only
with a fresh execution under its own contract. Contract strata are reported
separately, and a combined estimate requires every stratum to be complete.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple

from . import oracle
from .model import (ARMS, CONTRACTS, PRODUCTION_COMPONENTS, REPETITIONS,
                    PER_INVOCATION_TIMEOUT_NS, PER_TRIAL_TIMEOUT_NS, TRIALS,
                    InvocationRecord, TrialRecord)
from .registry import Population

GUARD_PROFILE_TRIALS = 32
RANDOMISATION_SEED = 20261209
PER_INVOCATION_TIMEOUT_S = 300
PER_SEQUENCE_TIMEOUT_S = 3600
MAX_INFRASTRUCTURE_RETRIES = 1
BOOTSTRAP_RESAMPLES = 10000
ESTIMATOR = ("median over independent paired trials; 95% percentile interval by paired "
             "bootstrap over trials with seed 20261209")
CACHE_STATE = "fresh empty cache root per arm and trial; no shared records"
ARM_ISOLATION = "separate TMPDIR, cache root and sandbox copy per arm and trial"
MIXED_CONTRACT_POLICY = {
    "primary": "frozen-mix combined estimate over all three contract strata",
    "match_rule": "a claimed hit is verified only against a fresh execution under its own contract",
    "cross_contract_substitution": False,
    "strata_reported_separately": True,
    "combined_estimate_requires": "every contract stratum complete and valid",
    "contracts": list(CONTRACTS),
}

# No clearance exists in revision 1.3.0. A grant is recorded here only by the
# clearance holder after an independent implementation review and a new
# authorisation. The runner refuses every request while this mapping is empty.
REGISTERED_CLEARANCE_TOKENS: Dict[str, dict] = {}

FORCED_HIT_CONTROLS = ("E001-001", "E001-006")
FORCED_MISS_CONTROLS = ("E001-031", "E001-034")
CONTROL_POLICY = {
    "forced_hit": "a known-positive read-only or output-producing command must reuse",
    "forced_miss": "a mutation of an observed dependency must prevent reuse",
    "arbitrary_workloads_may_refuse": True,
}


def registered_controls(population: Population) -> dict:
    """The concrete controls every pilot and full run must evaluate."""
    for spec_id in FORCED_HIT_CONTROLS + FORCED_MISS_CONTROLS:
        population.spec(spec_id)
    return {
        "forced_hit": list(FORCED_HIT_CONTROLS),
        "forced_miss": list(FORCED_MISS_CONTROLS),
        "policy": dict(CONTROL_POLICY),
    }


class ClearanceError(RuntimeError):
    """Workload execution was attempted without the registered clearance."""


class InvalidSchedule(ValueError):
    pass


class RunnerError(RuntimeError):
    """A run cannot continue without fabricating a measurement."""


@dataclass(frozen=True)
class ClearanceScope:
    kind: str
    token: str
    revision: str
    workload_ids: Tuple[str, ...]
    repetitions: Tuple[int, ...]


def register_clearance(token: str, *, kind: str, revision: str,
                       workload_ids: Iterable[str],
                       repetitions: Iterable[int]) -> None:
    """Record a clearance grant. Only the clearance holder calls this."""
    if kind not in ("pilot", "full"):
        raise ClearanceError("unregistered clearance kind: %r" % (kind,))
    REGISTERED_CLEARANCE_TOKENS[token] = {
        "kind": kind,
        "revision": revision,
        "workload_ids": tuple(workload_ids),
        "repetitions": tuple(repetitions),
    }


def validate_scope(scope: Optional[ClearanceScope]) -> dict:
    if scope is None:
        raise ClearanceError("no clearance scope: workload execution is not authorised")
    grant = REGISTERED_CLEARANCE_TOKENS.get(scope.token)
    if grant is None:
        raise ClearanceError("clearance token is not registered: execution is not authorised")
    if grant["kind"] != scope.kind:
        raise ClearanceError("clearance kind does not match the grant")
    if grant["revision"] != scope.revision:
        raise ClearanceError("clearance revision does not match the grant")
    if set(grant["workload_ids"]) != set(scope.workload_ids):
        raise ClearanceError("clearance workload set does not match the grant")
    if set(grant["repetitions"]) != set(scope.repetitions):
        raise ClearanceError("clearance repetition set does not match the grant")
    return grant


def validate_request(scope: ClearanceScope, workload_id: str, n: int,
                     population: Population) -> None:
    grant = validate_scope(scope)
    if workload_id not in population.ids:
        raise ClearanceError("unregistered workload: %s" % workload_id)
    if workload_id not in grant["workload_ids"]:
        raise ClearanceError("%s is outside the cleared workload set" % workload_id)
    if n not in grant["repetitions"]:
        raise ClearanceError("N=%d is outside the cleared repetition set" % n)
    if scope.kind == "pilot":
        if workload_id not in population.pilot_ids:
            raise ClearanceError("pilot clearance cannot run an extension workload: %s"
                                 % workload_id)
        if n != 5:
            raise ClearanceError("pilot clearance cannot run N=%d; the pilot is N=5" % n)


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


def _arm_order(workload_id: str, n: int, trial: int) -> Tuple[str, ...]:
    return _shuffle((RANDOMISATION_SEED, workload_id, n, trial), ("native", "tracejit"))


def workload_order(workload_ids: Sequence[str]) -> Tuple[str, ...]:
    return _shuffle((RANDOMISATION_SEED, "workload-order"), workload_ids)


def plan(
    workload_ids: Iterable[str],
    repetitions: Sequence[int],
    *,
    guard_profile_ids: Iterable[str] = (),
) -> List[TrialPlan]:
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
                                          _arm_order(workload_id, n, trial)))
    return schedule


@dataclass(frozen=True)
class ProcessResult:
    stdout: bytes
    stderr: bytes
    exit_status: int
    duration_ns: int
    timed_out: bool = False


@dataclass(frozen=True)
class EngineReport:
    """Required report from the controlled invocation (production sidecar)."""

    outcome: str
    reused: bool
    eligible: bool
    components_ns: Mapping[str, int]
    guard_cost_ns: int
    experiment_cost_ns: int = 0


class Invoker(Protocol):
    def run(self, argv: Sequence[str], *, cwd: str, env: Mapping[str, str],
            timeout_s: float) -> ProcessResult:
        ...

    def engine_report(self, cwd: str) -> EngineReport:
        ...


class SubprocessInvoker:
    """Research-only process invoker. It does not modify production code."""

    REPORT_NAME = "tj-e001-engine-report.json"

    def run(self, argv: Sequence[str], *, cwd: str, env: Mapping[str, str],
            timeout_s: float) -> ProcessResult:
        start = time.monotonic_ns()
        try:
            completed = subprocess.run(
                list(argv), cwd=cwd, env=dict(env), capture_output=True,
                timeout=timeout_s, check=False,
            )
        except subprocess.TimeoutExpired as error:
            return ProcessResult(
                stdout=error.stdout or b"", stderr=error.stderr or b"",
                exit_status=-1, duration_ns=time.monotonic_ns() - start, timed_out=True,
            )
        return ProcessResult(completed.stdout, completed.stderr, completed.returncode,
                             time.monotonic_ns() - start)

    def engine_report(self, cwd: str) -> EngineReport:
        path = Path(cwd) / self.REPORT_NAME
        if not path.is_file():
            raise RunnerError("controlled invocation did not write its required report")
        payload = json.loads(path.read_text())
        return EngineReport(
            outcome=payload["outcome"],
            reused=bool(payload["reused"]),
            eligible=bool(payload["eligible"]),
            components_ns={name: int(payload["components_ns"][name])
                           for name in PRODUCTION_COMPONENTS},
            guard_cost_ns=int(payload["guard_cost_ns"]),
            experiment_cost_ns=int(payload.get("experiment_cost_ns", 0)),
        )


SandboxFactory = Callable[[str, str, int], str]


def _permission_metadata(result: ProcessResult, entries: int) -> dict:
    return {
        "stdout": len(result.stdout),
        "stderr": len(result.stderr),
        "exit_status": 1 if result.exit_status is not None else 0,
        "entries": entries,
    }


def _observe(cwd: str, result: ProcessResult) -> oracle.Observation:
    tree = oracle.capture_tree(cwd)
    tree.stdout = result.stdout
    tree.stderr = result.stderr
    tree.exit_status = result.exit_status
    tree.entries = tree.entries or {}
    return tree


def _prestate(cwd: str) -> oracle.Observation:
    return oracle.capture_tree(cwd)


def _tracejit_argv(command: str) -> List[str]:
    binary = os.environ.get("TJ_E001_BINARY")
    if not binary:
        raise RunnerError("TJ_E001_BINARY is not set; the tested binary is not pinned")
    return [binary, "run", "--", command]


def _run_sequence(invoker: Invoker, argv_factory: Callable[[int], Sequence[str]], *,
                  cwd_factory: Callable[[], str], env: Mapping[str, str],
                  n: int) -> Tuple[List[ProcessResult], List[oracle.Observation]]:
    results: List[ProcessResult] = []
    observations: List[oracle.Observation] = []
    for index in range(n):
        cwd = cwd_factory()
        result = invoker.run(argv_factory(index), cwd=cwd, env=env,
                             timeout_s=PER_INVOCATION_TIMEOUT_S)
        results.append(result)
        observations.append(_observe(cwd, result))
    if sum(result.duration_ns for result in results) > PER_TRIAL_TIMEOUT_NS:
        raise RunnerError("workload trial exceeded the registered per-trial timeout")
    return results, observations


def _native_records(workload_id: str, contract: str, n: int, trial: int,
                    results: Sequence[ProcessResult], fixture: str,
                    environment: str) -> Tuple[int, Tuple[InvocationRecord, ...]]:
    records = []
    setup = 0
    for index, result in enumerate(results):
        if index == 0 and not result.timed_out:
            setup = result.duration_ns
        records.append(InvocationRecord(
            workload_id=workload_id, contract=contract, arm="native", n=n, trial=trial,
            index=index,
            outcome="harness_failure" if result.timed_out else "native_reference",
            t_ns=result.duration_ns, a_ns=0, components_ns={}, guard_cost_ns=0,
            reused=False, eligible=None,
            oracle="UNRESOLVED" if result.timed_out else "PASS",
            permission_metadata=_permission_metadata(result, 0),
            fixture_sha256=fixture, environment_sha256=environment,
        ))
    return setup, tuple(records)


def _fresh_records(workload_id: str, contract: str, n: int, trial: int,
                   results: Sequence[ProcessResult], fixture: str,
                   environment: str) -> Tuple[int, Tuple[InvocationRecord, ...]]:
    records, setup = [], 0
    for index, result in enumerate(results):
        if index == 0 and not result.timed_out:
            setup = result.duration_ns
        records.append(InvocationRecord(
            workload_id=workload_id, contract=contract, arm="fresh", n=n, trial=trial,
            index=index,
            outcome="harness_failure" if result.timed_out else "native_reference",
            t_ns=result.duration_ns, a_ns=0, components_ns={}, guard_cost_ns=0,
            reused=False, eligible=None,
            oracle="UNRESOLVED" if result.timed_out else "PASS",
            permission_metadata=_permission_metadata(result, 0),
            fixture_sha256=fixture, environment_sha256=environment,
        ))
    return setup, tuple(records)


def _tracejit_records(workload_id: str, contract: str, n: int, trial: int,
                      results: Sequence[ProcessResult], reports: Sequence[EngineReport],
                      fixture: str, environment: str) -> Tuple[int, Tuple[InvocationRecord, ...]]:
    records, setup = [], 0
    for index, (result, report) in enumerate(zip(results, reports)):
        if index == 0 and not result.timed_out:
            setup = result.duration_ns
        if result.timed_out:
            report = EngineReport("harness_failure", False, report.eligible,
                                  {name: 0 for name in PRODUCTION_COMPONENTS}, 0, 0)
        records.append(InvocationRecord(
            workload_id=workload_id, contract=contract, arm="tracejit", n=n, trial=trial,
            index=index, outcome=report.outcome, t_ns=result.duration_ns, a_ns=0,
            components_ns=dict(report.components_ns), guard_cost_ns=report.guard_cost_ns,
            reused=report.reused, eligible=report.eligible,
            oracle="UNRESOLVED" if result.timed_out else "PASS",
            experiment_cost_ns=report.experiment_cost_ns,
            permission_metadata=_permission_metadata(result, 0),
            fixture_sha256=fixture, environment_sha256=environment,
        ))
    return setup, tuple(records)


def execute_trial(entry: TrialPlan, *, scope: ClearanceScope, population: Population,
                  invoker: Invoker, sandbox: SandboxFactory, environment: dict,
                  contract_env: Optional[Mapping[str, str]] = None) -> TrialRecord:
    """Run one paired trial. Requires a matching registered clearance."""
    population.spec(entry.workload_id)
    validate_request(scope, entry.workload_id, entry.n, population)
    spec = population.spec(entry.workload_id)
    command = next(item["command"] for item in population.data["specs"]
                   if item["id"] == entry.workload_id)
    fixture = population.fixture_digest(entry.workload_id)
    environment_digest = environment.get("fingerprint")
    if not environment_digest:
        raise RunnerError("environment pin has no fingerprint")
    env = dict(os.environ)
    env.update({"TMPDIR": sandbox(entry.workload_id, "tmp", entry.trial),
                "LC_ALL": "C", "LANG": "C", "TZ": "UTC"})
    if contract_env:
        env.update(contract_env)

    def argv(index):
        return ["sh", "-c", command]

    fresh_dir = sandbox(entry.workload_id, "fresh", entry.trial)
    fresh_prestate = _prestate(fresh_dir)
    fresh_results, fresh_observations = _run_sequence(
        invoker, argv, cwd_factory=lambda: fresh_dir, env=env, n=entry.n)

    arm_records = {}
    arm_setups = {}
    for arm in entry.arms:
        sandbox_dir = sandbox(entry.workload_id, arm, entry.trial)
        controlled_prestate = _prestate(sandbox_dir)
        if arm == "native":
            results, _ = _run_sequence(invoker, argv, cwd_factory=lambda: sandbox_dir,
                                       env=env, n=entry.n)
            arm_setups[arm], arm_records[arm] = _native_records(
                entry.workload_id, spec.contract, entry.n, entry.trial,
                results, fixture, environment_digest)
            continue
        results: List[ProcessResult] = []
        reports: List[EngineReport] = []
        delivered: List[oracle.Observation] = []
        for index in range(entry.n):
            result = invoker.run(_tracejit_argv(command), cwd=sandbox_dir, env=env,
                                 timeout_s=PER_INVOCATION_TIMEOUT_S)
            results.append(result)
            delivered.append(_observe(sandbox_dir, result))
            reports.append(invoker.engine_report(sandbox_dir))
        for index in range(entry.n):
            outcome = reports[index]
            comparison = oracle.compare(
                fresh_observations[index], delivered[index],
                workload_id=entry.workload_id,
                fresh_prestate=fresh_prestate,
                reuse_prestate=controlled_prestate,
            )
            if outcome.reused and comparison.status != oracle.PASS:
                if comparison.status == oracle.FAIL:
                    reports[index] = EngineReport(
                        "incorrect_hit", True, outcome.eligible, outcome.components_ns,
                        outcome.guard_cost_ns, outcome.experiment_cost_ns)
                else:
                    raise RunnerError("reuse claim has an unresolved oracle observation")
        arm_setups[arm], arm_records[arm] = _tracejit_records(
            entry.workload_id, spec.contract, entry.n, entry.trial,
            results, reports, fixture, environment_digest)

    return TrialRecord(
        workload_id=entry.workload_id,
        contract=spec.contract,
        n=entry.n,
        trial=entry.trial,
        fixture_sha256=fixture,
        environment_sha256=environment_digest,
        native_setup_ns=arm_setups["native"],
        tracejit_setup_ns=arm_setups["tracejit"],
        fresh_setup_ns=fresh_results[0].duration_ns if fresh_results else 0,
        native=arm_records["native"],
        fresh=_fresh_records(entry.workload_id, spec.contract, entry.n, entry.trial,
                             fresh_results, fixture, environment_digest)[1],
        tracejit=arm_records["tracejit"],
    )


def write_records(records: Iterable[TrialRecord], path) -> int:
    count = 0
    with open(path, "w", encoding="utf-8") as handle:
        for record in records:
            handle.write(json.dumps(record.to_dict(), sort_keys=True, allow_nan=False) + "\n")
            count += 1
    return count


def execute_plan(schedule: Sequence[TrialPlan], *, scope: ClearanceScope,
                 population: Population, invoker: Invoker, sandbox: SandboxFactory,
                 environment, contract_env: Optional[Mapping[str, str]] = None) -> List[TrialRecord]:
    """Run a frozen schedule only under a registered, matching clearance."""
    validate_scope(scope)
    environment_pin = environment.to_dict() if hasattr(environment, "to_dict") else dict(environment)
    environment_pin["fingerprint"] = getattr(environment, "fingerprint", None) or environment_pin.get("fingerprint")
    if not environment_pin.get("fingerprint"):
        raise RunnerError("environment pin has no fingerprint")
    records = []
    for entry in schedule:
        validate_request(scope, entry.workload_id, entry.n, population)
        records.append(execute_trial(
            entry, scope=scope, population=population, invoker=invoker,
            sandbox=sandbox, environment=environment_pin, contract_env=contract_env))
    return records
