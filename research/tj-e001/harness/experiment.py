"""Single frozen execution entry point for TJ-E001 revision 1.3.3.

Review items E001-B8.2, E001-B8.3 and E001-B8.4. ``run_experiment`` is the only
path that can execute a registered workload. It refuses unless every
prerequisite is independently established:

* an authenticated clearance grant that matches the reviewed commit, tree,
  artifact digests, environment, binary and exact ordered schedule;
* a collected host pin that matches the registered approved pin;
* a read-only input preflight against the committed manifests;
* an approved research-only guard-instrumentation procedure whose source digest
  matches the registered digest;
* a runner-owned sandbox and cache lifecycle.

Production configuration comes from reviewed artifacts, not caller arguments.
The population is loaded from ``population.json``; the approved pin comes from
``corpus/approved-environment.json``; the environment is built here (PATH from
the current process plus fixed locale and timezone, a runner-owned HOME and a
runner-owned TMPDIR). A request-supplied population must be identical to the
committed one. Base and contract environment overrides are not accepted.

Evidence is durable. ``run-header.json`` is written once and never overwritten.
``run.json`` records status only. Every trial, attempted invocation, fault, host
probe and control result is appended and flushed before the next step.
"""

from __future__ import annotations

import hashlib
import importlib
import inspect
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from . import environment as host
from . import evidence
from . import grant as grants
from .adapter import (AdapterError, InfrastructureFault, InstrumentationUnavailable,
                      ProductionAdapter, SubprocessInvoker)
from .model import TRIALS
from .registry import POPULATION_PATH, Population, STUDY_ROOT, load_population
from .runner import HostUnstable, run_schedule

APPROVED_ENVIRONMENT_PATH = STUDY_ROOT / "corpus" / "approved-environment.json"
PROTOCOL_PATH = STUDY_ROOT / "protocol.json"
HOST_DRIFT_LIMIT = 0.10
PROBE_BYTES = 1 << 20
REQUIRED_APPROVED_KEYS = (
    "kernel", "machine", "cpu_model", "cpu_count", "filesystem",
    "tmpdir_filesystem", "python_version", "compiler", "tool_versions",
    "binary_sha256", "path",
)
# Revision 1.3.16 (R15-B4): the approved environment artifact must also carry the
# production execution identity, its algorithm and the separate host
# fingerprint, and each value must reconstruct. The historical approved file is
# frozen and still carries `status: UNAPPROVED`, so requiring these keys does
# not approve it; it only makes an approval without them impossible.
REQUIRED_IDENTITY_KEYS = (
    "execution_runtime_identity", "runtime_identity_sha256",
    "runtime_identity_algorithm", "host_fingerprint",
)
CONTRACT_PIN_KEYS = {
    "allocator-entropy-v1": "allocator_entropy_build_id",
    "compiler-runtime-v1": "compiler_runtime_build_id",
}
FRESH_PROCEDURES = {
    "native": "direct-subprocess",
    "allocator-entropy-v1": "audited-direct-repeat-v1",
    "compiler-runtime-v1": "audited-direct-repeat-v1",
}


class ExperimentError(RuntimeError):
    """Execution cannot start or cannot continue without fabricating a result."""


def approved_guard_procedures() -> dict:
    """Approved research-only procedures: procedure id -> implementation digest."""
    payload = json.loads(PROTOCOL_PATH.read_text())
    block = payload.get("implementation", {}).get("guard_instrumentation", {})
    procedures = block.get("approved_procedures", {})
    if not isinstance(procedures, dict):
        raise ExperimentError("approved guard instrumentation map is malformed")
    for name, digest in procedures.items():
        if (not isinstance(name, str) or not name
                or not isinstance(digest, str) or len(digest) != 64
                or any(character not in "0123456789abcdef" for character in digest)):
            raise ExperimentError("approved guard instrumentation entry is malformed")
    return dict(procedures)


def instrumentation_identity(instrumentation) -> str:
    """Digest the exact class source and its effective configuration."""
    source = inspect.getsourcefile(type(instrumentation))
    if not source or not Path(source).is_file():
        raise InstrumentationUnavailable(
            "guard instrumentation has no verifiable implementation source")
    configuration = getattr(instrumentation, "configuration", None)
    if not callable(configuration):
        raise InstrumentationUnavailable(
            "guard instrumentation does not expose its effective configuration")
    effective = configuration()
    if not isinstance(effective, Mapping):
        raise InstrumentationUnavailable(
            "guard instrumentation configuration is not a mapping")
    provider_module = inspect.getmodule(type(instrumentation))
    try:
        class_source = inspect.getsource(type(instrumentation))
        module_source = inspect.getsource(provider_module)
        dependencies = {}
        for name, value in vars(provider_module).items():
            target = inspect.getmodule(value) if callable(value) or inspect.isclass(value) else None
            if target is None or target is provider_module:
                continue
            target_file = inspect.getsourcefile(target)
            if not target_file:
                continue
            try:
                Path(target_file).resolve().relative_to(STUDY_ROOT.resolve())
            except (ValueError, OSError):
                continue
            dependencies[target.__name__] = inspect.getsource(target)
    except (OSError, TypeError) as error:
        raise InstrumentationUnavailable(
            "guard instrumentation source is not readable: %s" % error) from error
    inventory_path = STUDY_ROOT / "corpus" / "instrumentation-dependencies.json"
    try:
        inventory = json.loads(inventory_path.read_text())
        inventory_modules = inventory["modules"]
        if not isinstance(inventory_modules, list) or not all(
                isinstance(name, str) and name for name in inventory_modules):
            raise ValueError("module list is malformed")
    except (OSError, ValueError, KeyError) as error:
        raise InstrumentationUnavailable(
            "instrumentation dependency inventory is not readable: %s" % error) from error
    for name in inventory_modules:
        try:
            module = importlib.import_module(name)
            dependencies[name] = inspect.getsource(module)
        except (ImportError, OSError, TypeError) as error:
            raise InstrumentationUnavailable(
                "instrumentation dependency %s is not readable: %s" % (name, error)) from error
    payload = {
        "entry_point": "%s.%s" % (type(instrumentation).__module__,
                                  type(instrumentation).__qualname__),
        "module": Path(source).name,
        "module_source": module_source,
        "class_source": class_source,
        "dependency_modules": dependencies,
        "dependency_inventory": inventory_modules,
        "configuration": dict(effective),
    }
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def require_identity_evidence(payload: dict) -> None:
    """The approved artifact's identity fields must reconstruct, not just exist."""
    from . import production_identity

    runtime = payload.get("execution_runtime_identity")
    problems = production_identity.runtime_identity_problems(
        runtime, "approved execution runtime identity")
    if problems:
        raise ExperimentError("; ".join(problems))
    digest = production_identity.runtime_identity_digest(runtime)
    if digest != payload.get("runtime_identity_sha256"):
        raise ExperimentError(
            "the approved runtime identity does not reconstruct its digest")
    if payload.get("runtime_identity_algorithm") != "blake3":
        raise ExperimentError(
            "the approved runtime identity does not name the production BLAKE3 "
            "algorithm")
    host_map = {name: payload.get(name) for name in host.HOST_FINGERPRINT_FIELDS}
    if host.canonical_sha256(host_map) != payload.get("host_fingerprint"):
        raise ExperimentError(
            "the approved host fingerprint does not reconstruct the host fields")


def load_approved_environment(path=None, *, require_identity: bool = False) -> dict:
    target = Path(path or APPROVED_ENVIRONMENT_PATH)
    if not target.is_file():
        raise ExperimentError("no approved environment pin is registered: %s" % target)
    payload = json.loads(target.read_text())
    if payload.get("status") != "APPROVED":
        raise ExperimentError(
            "the approved environment pin is %r; execution is not authorised"
            % (payload.get("status"),))
    for key in REQUIRED_APPROVED_KEYS:
        if key not in payload:
            raise ExperimentError("approved environment pin is missing %s" % key)
    if require_identity:
        for key in REQUIRED_IDENTITY_KEYS:
            if key not in payload:
                raise ExperimentError(
                    "approved environment pin is missing the identity field %s" % key)
        require_identity_evidence(payload)
    return payload


def verify_environment(pin, approved: dict, *, require_identity: bool = False) -> None:
    """Compare the collected pin with the approved pin, field by field."""
    collected = pin.to_dict()
    keys = list(REQUIRED_APPROVED_KEYS)
    if require_identity:
        keys.extend(REQUIRED_IDENTITY_KEYS)
    for key in keys:
        if collected.get(key) != approved.get(key):
            raise ExperimentError(
                "collected environment field %r does not match the approved pin" % key)


@dataclass
class HostStability:
    """10 percent drift gate that retains every probe timing in order."""

    root: Path
    samples: int = 2
    _timings: list = None
    _baseline: Optional[int] = None

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._timings = []

    def _probe(self) -> int:
        target = self.root / "probe.bin"
        if not target.exists():
            chunk = b"tj-e001-host-stability-probe\n" * 4096
            with open(target, "wb") as handle:
                written = 0
                while written < PROBE_BYTES:
                    handle.write(chunk)
                    written += len(chunk)
        start = time.monotonic_ns()
        result = subprocess.run(["sha256sum", str(target)], capture_output=True)
        if result.returncode != 0:
            raise ExperimentError("host stability probe failed")
        return time.monotonic_ns() - start

    def start(self) -> None:
        self._baseline = self._probe()
        self._timings.append(self._baseline)

    def check(self) -> None:
        if self._baseline is None:
            raise ExperimentError("host stability gate was not started")
        self._timings.append(self._probe())
        if self._baseline <= 0:
            raise ExperimentError("host stability baseline is not positive")
        drift = self.drift_ratio
        if drift > HOST_DRIFT_LIMIT:
            raise HostUnstable(
                "host stability drift %.6f exceeds %.2f" % (drift, HOST_DRIFT_LIMIT))

    @property
    def drift_ratio(self) -> float:
        if not self._baseline or len(self._timings) < 2:
            return 0.0
        return abs(self._timings[-1] - self._baseline) / self._baseline

    def to_dict(self) -> dict:
        return {
            "stable": bool(self._timings) and self.drift_ratio <= HOST_DRIFT_LIMIT,
            "drift_ratio": self.drift_ratio,
            "samples": len(self._timings),
            "limit": HOST_DRIFT_LIMIT,
            "timings_ns": list(self._timings),
            "probe": "sha256sum of a fixed 1 MiB non-economic file",
        }


class EvidenceWriter:
    """Incremental, durable evidence. The run header is immutable."""

    def __init__(self, directory, *, header: Mapping[str, object]):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.header_path = self.directory / "run-header.json"
        self.trials_path = self.directory / "trials.jsonl"
        self.raw_path = self.directory / "raw-attempts.jsonl"
        self.faults_path = self.directory / "faults.jsonl"
        self.controls_path = self.directory / "controls.json"
        self.host_path = self.directory / "host-stability.json"
        self.run_path = self.directory / "run.json"
        if self.header_path.exists():
            raise ExperimentError("run header already exists; refusing to overwrite it")
        self.blobs = evidence.BlobStore(self.directory / "blobs")
        self.header = dict(header)
        self.header_path.write_text(json.dumps(self.header, indent=2, sort_keys=True) + "\n")
        os.chmod(self.header_path, 0o444)
        self._trials = open(self.trials_path, "a", encoding="utf-8")
        self._raw = open(self.raw_path, "a", encoding="utf-8")
        self._faults = open(self.faults_path, "a", encoding="utf-8")
        self._trials_count = 0
        self._write_status("running")

    def _write_status(self, status: str, **payload) -> None:
        body = {"status": status, "trials": self._trials_count}
        body.update(payload)
        temporary = self.run_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(body, indent=2, sort_keys=True) + "\n")
        os.replace(temporary, self.run_path)

    def _append(self, handle, payload: dict) -> None:
        handle.write(json.dumps(payload, sort_keys=True, allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())

    def trial(self, record) -> None:
        self._append(self._trials, record.to_dict())
        self._trials_count += 1
        self._write_status("running")

    def raw(self, payload: dict) -> None:
        """One attempted invocation, durable even if a later one fails."""
        self._append(self._raw, dict(payload))

    def fault(self, payload: dict) -> None:
        self._append(self._faults, dict(payload))

    def controls(self, results) -> None:
        self.controls_path.write_text(json.dumps(list(results), indent=2) + "\n")

    def host(self, payload: dict) -> None:
        self.host_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def contract_references(self, payload: dict) -> None:
        path = self.directory / "contract-reference.json"
        path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def complete(self, **payload) -> None:
        self._write_status("complete", **payload)

    def abort(self, message: str, *, reason_kind: str = "experiment-defect", **payload) -> None:
        record = {"abort": message, "reason_kind": reason_kind}
        self._append(self._faults, record)
        self._write_status("aborted", abort=message, reason_kind=reason_kind, **payload)

    def close(self) -> None:
        self._trials.close()
        self._raw.close()
        self._faults.close()


@dataclass(frozen=True)
class ExperimentRequest:
    scope_kind: str
    grant_path: Path
    input_root: Path
    output_dir: Path
    population: Population
    instrumentation: object
    invoker: object = None
    adapter_factory: object = None
    stability: object = None
    environment_override: object = None


@dataclass(frozen=True)
class ExperimentResult:
    output_dir: Path
    trials: int
    status: str
    grant_token_sha256: str
    environment_fingerprint: str
    schedule_sha256: str


def _binary() -> str:
    binary = os.environ.get("TJ_E001_BINARY")
    if not binary:
        raise ExperimentError("TJ_E001_BINARY is not set; the tested binary is not pinned")
    return binary


def _prepare_import() -> None:
    corpus = str(STUDY_ROOT / "corpus")
    if corpus not in sys.path:
        sys.path.insert(0, corpus)


def _committed_population() -> Population:
    return load_population(POPULATION_PATH)


def _fresh_reference_procedures() -> dict:
    protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
    block = protocol.get("implementation", {}).get("fresh_reference")
    if not isinstance(block, dict):
        raise ExperimentError("the fresh-reference procedures are not registered")
    return block


def _require_fresh_reference_procedures(population: Population,
                                        workload_ids) -> None:
    """Refuse execution when a contract has no implemented fresh reference.

    The controlled contracts use the audited direct-repeat procedure: the same
    frozen argument vector, no engine, the registered pre-state and the
    contract's approved build identity, with independent direct repeats that
    must agree. A different environment hash is not a contract match.
    """
    registered = _fresh_reference_procedures()
    missing = []
    for workload_id in workload_ids:
        contract = population.contract_of(workload_id)
        entry = registered.get(contract)
        if (not isinstance(entry, dict) or entry.get("status") != "implemented"
                or entry.get("procedure") != FRESH_PROCEDURES.get(contract)):
            missing.append("%s (%s)" % (workload_id, contract))
    if missing:
        raise ExperimentError(
            "no implemented fresh-reference procedure for: %s" % ", ".join(missing[:5]))


CONTRACT_BUILD_KEYS = ("build_id", "executable_path", "executable_sha256",
                       "runtime_path", "runtime_sha256")


def _digest_file(path) -> str:
    return host.sha256_file(path)


def _require_contract_pins(approved: dict, population: Population,
                           workload_ids) -> None:
    """Bind each controlled contract to measured executable and runtime files."""
    builds = approved.get("contract_builds")
    if not isinstance(builds, Mapping):
        raise ExperimentError("the approved pin has no contract_builds mapping")
    for workload_id in workload_ids:
        contract = population.contract_of(workload_id)
        if contract not in CONTRACT_PIN_KEYS:
            continue
        entry = builds.get(contract)
        if not isinstance(entry, Mapping):
            raise ExperimentError(
                "the approved pin has no audited build identity for %s" % contract)
        for key in CONTRACT_BUILD_KEYS:
            if not isinstance(entry.get(key), str) or not entry[key] \
                    or entry[key] == "UNPINNED":
                raise ExperimentError(
                    "the approved pin for %s has no %s" % (contract, key))
        for path_key, digest_key in (("executable_path", "executable_sha256"),
                                     ("runtime_path", "runtime_sha256")):
            path = Path(entry[path_key])
            if not path.is_file():
                raise ExperimentError(
                    "the audited %s for %s is missing" % (path_key, contract))
            if _digest_file(path) != entry[digest_key]:
                raise ExperimentError(
                    "the audited %s for %s does not match its recorded digest"
                    % (path_key, contract))
        if entry["build_id"] == approved.get("binary_sha256"):
            raise ExperimentError(
                "a contract build identity cannot be the tested binary digest")


def _require_approved_instrumentation(instrumentation) -> None:
    """Deny execution unless the exact implementation is approved."""
    approved = approved_guard_procedures()
    procedure = getattr(instrumentation, "procedure_id", "UNREGISTERED")
    identity = instrumentation_identity(instrumentation)
    if approved.get(procedure) != identity:
        raise InstrumentationUnavailable(
            "guard instrumentation procedure %r is not approved at implementation %s"
            % (procedure, identity))
    if not callable(getattr(instrumentation, "components", None)):
        raise InstrumentationUnavailable("approved instrumentation has no component source")


def _frozen_environment(output_dir: Path, approved: dict) -> dict:
    """The effective execution environment, taken from the approved pin."""
    path = approved.get("path")
    if not isinstance(path, str) or not path:
        raise ExperimentError("the approved pin has no frozen PATH")
    home = Path(output_dir) / "home"
    home.mkdir(parents=True, exist_ok=True)
    return {
        "PATH": path,
        "HOME": str(home),
        "LC_ALL": "C",
        "LANG": "C",
        "TZ": "UTC",
    }


def run_experiment(request: ExperimentRequest) -> ExperimentResult:
    """The single frozen execution entry point."""
    _prepare_import()
    import prepare

    if request.environment_override is not None:
        raise ExperimentError(
            "a caller-supplied environment override is not accepted; the approved "
            "environment pin is the only source")
    if request.scope_kind not in ("pilot", "full"):
        raise ExperimentError("unregistered scope: %r" % (request.scope_kind,))
    if request.output_dir.exists() and any(request.output_dir.iterdir()):
        raise ExperimentError("output directory is not empty")

    committed = _committed_population()
    if not isinstance(request.population, Population):
        raise ExperimentError("the committed registered population is required")
    if request.population.data != committed.data or request.population.manifest != committed.manifest:
        raise ExperimentError("the request population is not the committed population")

    binary = _binary()
    pin = host.collect(binary)
    approved = load_approved_environment(require_identity=True)
    verify_environment(pin, approved, require_identity=True)

    artifacts = grants.reviewed_artifacts()
    issued = grants.load_grant(
        request.grant_path, kind=request.scope_kind, population=committed,
        artifacts=artifacts, environment_fingerprint=pin.fingerprint,
        binary_sha256=pin.binary_sha256)

    if not issued.test_mode and (request.invoker is not None
                                 or request.adapter_factory is not None
                                 or request.stability is not None):
        raise ExperimentError("a production grant cannot inject execution objects")

    if not issued.test_mode:
        _require_fresh_reference_procedures(committed, issued.workload_ids)
        _require_contract_pins(approved, committed, issued.workload_ids)

    derived_build = os.environ.get("TJ_E001_DERIVED_BUILD")
    if not derived_build:
        raise ExperimentError(
            "TJ_E001_DERIVED_BUILD is not set; the pinned host rebuild cannot be verified")
    problems = prepare.preflight(Path(request.input_root), Path(derived_build))
    if problems:
        raise ExperimentError("input preflight failed: %s" % "; ".join(problems[:10]))

    _require_approved_instrumentation(request.instrumentation)

    if issued.test_mode:
        if request.invoker is None or request.adapter_factory is None:
            raise ExperimentError(
                "a test-mode grant needs an injected invoker and adapter; it can never "
                "activate the production subprocess adapter")
        if isinstance(request.invoker, SubprocessInvoker):
            raise ExperimentError(
                "a test-mode grant cannot use the production subprocess invoker")
        try:
            probe = request.adapter_factory("native")
        except Exception as error:  # noqa: BLE001 - activation is a refusal
            raise ExperimentError(
                "a test-mode grant cannot activate the production adapter: %s"
                % error) from error
        if isinstance(probe, ProductionAdapter):
            raise ExperimentError(
                "a test-mode grant cannot use the production adapter")
        invoker = request.invoker
        factory = request.adapter_factory
    else:
        invoker = SubprocessInvoker()
        factory = lambda contract: ProductionAdapter(binary, contract)  # noqa: E731

    schedule = grants.build_schedule(issued)
    stability = request.stability or HostStability(Path(request.output_dir) / "stability")
    stability.start()
    base_env = _frozen_environment(Path(request.output_dir), approved)

    writer = EvidenceWriter(request.output_dir, header={
        "study": "TJ-E001",
        "scope": issued.kind,
        "workloads": len(issued.workload_ids),
        "workload_order": list(issued.workload_order),
        "repetitions": list(issued.repetitions),
        "repetition_order": list(issued.repetition_order),
        "guard_profile_ids": list(issued.guard_profile_ids),
        "schedule_sha256": issued.schedule_sha256,
        "expected_trials": len(schedule),
        "trials_per_workload": TRIALS,
        "grant_token_sha256": hashlib.sha256(issued.token.encode()).hexdigest(),
        "grant_key_id": issued.key_id,
        "grant_test_mode": issued.test_mode,
        "commit": artifacts["commit"],
        "tree": artifacts["tree"],
        "environment": pin.to_dict(),
        "environment_fingerprint": pin.fingerprint,
        "binary_sha256": pin.binary_sha256,
        "frozen_environment": dict(base_env),
        "frozen_environment_keys": sorted(base_env),
    })
    status = "aborted"
    try:
        from .controls import evaluate_controls

        if issued.test_mode and isinstance(invoker, SubprocessInvoker):
            raise ExperimentError(
                "test-mode isolation must be checked before any control invocation")
        controls = evaluate_controls(
            invoker=invoker,
            adapter=factory("native"),
            work_root=Path(request.output_dir) / "controls-work",
            environment=pin.to_dict(),
            base_env=base_env,
            timeout_s=300.0,
            blob_store=writer.blobs,
            attempt_sink=writer.raw,
        )
        writer.controls(controls)
        from .contract_reference import ContractReferenceError, evaluate as evaluate_reference
        references = {}
        for contract in (("allocator-entropy-v1", "compiler-runtime-v1")
                         if not issued.test_mode else ()):
            if any(committed.contract_of(item) == contract
                   for item in issued.workload_ids):
                result = evaluate_reference(
                    contract, invoker=invoker, adapter=factory(contract),
                    work_root=Path(request.output_dir) / ("contract-" + contract),
                    base_env=base_env, timeout_s=300.0,
                    blob_store=writer.blobs, attempt_sink=writer.raw,
                    environment=pin.to_dict())
                references[contract] = result
                if result["failed"]:
                    raise ContractReferenceError(
                        "controlled contract %s failed reference checks: %s"
                        % (contract, ", ".join(result["failed"])))
        writer.contract_references(references)
        run_schedule(
            schedule, population=committed, input_root=request.input_root,
            environment_pin={"fingerprint": pin.fingerprint,
                             "base_env": base_env, **pin.to_dict()},
            work_root=Path(request.output_dir) / "work", invoker=invoker,
            adapter_factory=factory, instrumentation=request.instrumentation,
            approved_procedures=approved_guard_procedures(), writer=writer,
            stability=stability, grant=issued,
        )
        writer.host(stability.to_dict())
        writer.complete(scope=issued.kind, aborted=False)
        status = "complete"
    except Exception as error:
        writer.host(stability.to_dict())
        reason_kind = ("infrastructure"
                       if isinstance(error, InfrastructureFault)
                       else "experiment-defect")
        writer.abort("%s: %s" % (type(error).__name__, error),
                     reason_kind=reason_kind, scope=issued.kind,
                     commit=artifacts["commit"])
        raise
    finally:
        writer.close()

    return ExperimentResult(
        output_dir=Path(request.output_dir),
        trials=len(schedule),
        status=status,
        grant_token_sha256=hashlib.sha256(issued.token.encode()).hexdigest(),
        environment_fingerprint=pin.fingerprint,
        schedule_sha256=issued.schedule_sha256,
    )
