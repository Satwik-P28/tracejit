"""Single frozen execution entry point for TJ-E001 revision 1.3.1.

Review item E001-B8. ``run_experiment`` is the only path that can execute a
registered workload. It refuses unless every prerequisite is independently
established:

* an issued clearance grant that matches the current commit, tree, artifact
  digests, environment pin and permitted schedule (``harness/grant.py``);
* a collected host pin that matches the registered approved pin and the tested
  binary digest;
* a read-only input preflight against the committed manifests;
* an approved research-only guard-instrumentation procedure;
* a runner-owned sandbox and cache lifecycle.

It constructs the environment, sandbox, cache, schedule and production adapter
itself. It writes every completed trial to disk before the next trial starts,
writes every infrastructure fault, records the host-stability gate and writes an
explicit abort record if execution raises.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, Optional

from . import environment as host
from . import grant as grants
from .adapter import (InstrumentationUnavailable, ProductionAdapter, SubprocessInvoker,
                      validate_components)
from .model import CONTRACTS, TRIALS
from .registry import Population, STUDY_ROOT
from .runner import HostUnstable, plan, run_schedule

APPROVED_ENVIRONMENT_PATH = STUDY_ROOT / "corpus" / "approved-environment.json"
PROTOCOL_PATH = STUDY_ROOT / "protocol.json"
HOST_DRIFT_LIMIT = 0.10
PROBE_BYTES = 1 << 20
REQUIRED_APPROVED_KEYS = (
    "kernel", "machine", "cpu_model", "cpu_count", "filesystem",
    "tmpdir_filesystem", "python_version", "compiler", "tool_versions",
    "binary_sha256",
)


class ExperimentError(RuntimeError):
    """Execution cannot start or cannot continue without fabricating a result."""


def approved_guard_procedures() -> frozenset:
    """Approved research-only instrumentation procedures. Empty in 1.3.1."""
    payload = json.loads(PROTOCOL_PATH.read_text())
    block = payload.get("implementation", {}).get("guard_instrumentation", {})
    procedures = block.get("approved_procedures", [])
    if not isinstance(procedures, list) or not all(isinstance(item, str) for item in procedures):
        raise ExperimentError("approved guard instrumentation list is malformed")
    return frozenset(procedures)


def load_approved_environment(path=None) -> dict:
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
    return payload


def verify_environment(pin, approved: dict) -> None:
    """Compare the collected pin with the approved pin, field by field."""
    collected = pin.to_dict()
    for key in REQUIRED_APPROVED_KEYS:
        if collected.get(key) != approved.get(key):
            raise ExperimentError(
                "collected environment field %r does not match the approved pin"
                % key)


@dataclass
class HostStability:
    """10 percent drift gate on a fixed, non-economic probe."""

    root: Path
    samples: int = 2
    _baseline: Optional[int] = None
    _last: Optional[int] = None

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _probe(self) -> int:
        target = self.root / "probe.bin"
        if not target.exists():
            digest = hashlib.sha256()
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
        self._last = self._baseline

    def check(self) -> None:
        if self._baseline is None:
            raise ExperimentError("host stability gate was not started")
        self._last = self._probe()
        if self._baseline <= 0:
            raise ExperimentError("host stability baseline is not positive")
        drift = abs(self._last - self._baseline) / self._baseline
        if drift > HOST_DRIFT_LIMIT:
            raise HostUnstable(
                "host stability drift %.6f exceeds %.2f"
                % (drift, HOST_DRIFT_LIMIT))

    @property
    def drift_ratio(self) -> float:
        if not self._baseline or self._last is None:
            return 0.0
        return abs(self._last - self._baseline) / self._baseline

    def to_dict(self) -> dict:
        return {
            "stable": self._baseline is not None
            and self.drift_ratio <= HOST_DRIFT_LIMIT,
            "drift_ratio": self.drift_ratio,
            "samples": self.samples,
            "limit": HOST_DRIFT_LIMIT,
            "probe": "sha256sum of a fixed 1 MiB non-economic file",
        }


class EvidenceWriter:
    """Incremental, durable evidence. Nothing accumulates only in memory."""

    def __init__(self, directory, *, header: Mapping[str, object]):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.trials_path = self.directory / "trials.jsonl"
        self.faults_path = self.directory / "faults.jsonl"
        self.controls_path = self.directory / "controls.json"
        self.host_path = self.directory / "host-stability.json"
        self.run_path = self.directory / "run.json"
        self._trials = open(self.trials_path, "a", encoding="utf-8")
        self._faults = open(self.faults_path, "a", encoding="utf-8")
        self._trials_count = 0
        self._status = "running"
        self._write_run(dict(header, status=self._status, trials=0))

    def _write_run(self, payload: dict) -> None:
        temporary = self.run_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
        os.replace(temporary, self.run_path)

    def _append(self, handle, payload: dict) -> None:
        handle.write(json.dumps(payload, sort_keys=True, allow_nan=False) + "\n")
        handle.flush()
        os.fsync(handle.fileno())

    def trial(self, record) -> None:
        self._append(self._trials, record.to_dict())
        self._trials_count += 1
        self._write_run({"status": "running", "trials": self._trials_count})

    def fault(self, payload: dict) -> None:
        self._append(self._faults, payload)

    def controls(self, results) -> None:
        self.controls_path.write_text(json.dumps(list(results), indent=2) + "\n")

    def host(self, payload: dict) -> None:
        self.host_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    def complete(self, **payload) -> None:
        self._status = "complete"
        self._write_run(dict(payload, status=self._status, trials=self._trials_count))

    def abort(self, message: str, **payload) -> None:
        self._status = "aborted"
        self._append(self._faults, {"abort": message})
        self._write_run(dict(payload, status=self._status, trials=self._trials_count,
                             abort=message))

    def close(self) -> None:
        self._trials.close()
        self._faults.close()


@dataclass(frozen=True)
class ExperimentRequest:
    scope_kind: str
    grant_path: Path
    input_root: Path
    output_dir: Path
    population: Population
    instrumentation: object
    approved_environment_path: Optional[Path] = None
    invoker: object = None
    adapter_factory: object = None
    stability: object = None
    contract_env: Optional[Mapping[str, str]] = None
    base_env: Optional[Mapping[str, str]] = None


@dataclass(frozen=True)
class ExperimentResult:
    output_dir: Path
    trials: int
    status: str
    grant_token_sha256: str
    environment_fingerprint: str


def _binary() -> str:
    binary = os.environ.get("TJ_E001_BINARY")
    if not binary:
        raise ExperimentError("TJ_E001_BINARY is not set; the tested binary is not pinned")
    return binary


def _prepare_import() -> None:
    corpus = str(STUDY_ROOT / "corpus")
    if corpus not in sys.path:
        sys.path.insert(0, corpus)


def run_experiment(request: ExperimentRequest) -> ExperimentResult:
    """The single frozen execution entry point."""
    _prepare_import()
    import prepare

    if not isinstance(request.population, Population):
        raise ExperimentError("a validated registered population is required")
    if request.scope_kind not in ("pilot", "full"):
        raise ExperimentError("unregistered scope: %r" % (request.scope_kind,))
    if request.output_dir.exists() and any(request.output_dir.iterdir()):
        raise ExperimentError("output directory is not empty")

    binary = _binary()
    pin = host.collect(binary)
    approved_path = request.approved_environment_path or APPROVED_ENVIRONMENT_PATH
    verify_environment(pin, load_approved_environment(approved_path))

    artifacts = grants.reviewed_artifacts()
    issued = grants.load_grant(
        request.grant_path, kind=request.scope_kind, population=request.population,
        artifacts=artifacts, environment_fingerprint=pin.fingerprint,
        binary_sha256=pin.binary_sha256)

    if not issued.test_mode and (request.invoker is not None
                                 or request.adapter_factory is not None
                                 or request.stability is not None):
        raise ExperimentError("a production grant cannot inject execution objects")

    problems = prepare.preflight(Path(request.input_root))
    if problems:
        raise ExperimentError("input preflight failed: %s" % "; ".join(problems[:10]))

    approved = approved_guard_procedures()
    procedure = getattr(request.instrumentation, "procedure_id", "UNREGISTERED")
    if procedure not in approved:
        raise InstrumentationUnavailable(
            "guard instrumentation procedure %r is not approved; the nine components "
            "cannot be measured by the unchanged production CLI" % (procedure,))
    # Refuse now if the approved procedure still has no usable implementation.
    probe = request.instrumentation.components
    if not callable(probe):
        raise InstrumentationUnavailable("approved instrumentation has no component source")

    if issued.test_mode:
        if request.invoker is None or request.adapter_factory is None:
            raise ExperimentError(
                "a test-mode grant needs an injected invoker and adapter; it can never "
                "activate the production subprocess adapter")
        invoker = request.invoker
        factory = request.adapter_factory
    else:
        invoker = SubprocessInvoker()
        factory = lambda contract: ProductionAdapter(binary, contract)  # noqa: E731

    schedule = plan(list(issued.workload_ids), list(issued.repetitions))
    stability = request.stability or HostStability(Path(request.output_dir) / "stability")
    stability.start()

    writer = EvidenceWriter(request.output_dir, header={
        "study": "TJ-E001",
        "scope": issued.kind,
        "workloads": len(issued.workload_ids),
        "repetitions": list(issued.repetitions),
        "expected_trials": len(schedule),
        "trials_per_workload": TRIALS,
        "grant_token_sha256": hashlib.sha256(issued.token.encode()).hexdigest(),
        "grant_test_mode": issued.test_mode,
        "commit": artifacts["commit"],
        "tree": artifacts["tree"],
        "environment": pin.to_dict(),
        "environment_fingerprint": pin.fingerprint,
    })
    status = "aborted"
    try:
        from .controls import evaluate_controls

        controls = evaluate_controls(
            invoker=invoker,
            adapter=factory("native"),
            work_root=Path(request.output_dir) / "controls-work",
            environment=pin.to_dict(),
            base_env=request.base_env or os.environ,
            timeout_s=300.0,
        )
        writer.controls(controls)
        run_schedule(
            schedule, population=request.population, input_root=request.input_root,
            environment_pin={"fingerprint": pin.fingerprint, **pin.to_dict()},
            work_root=Path(request.output_dir) / "work", invoker=invoker,
            adapter_factory=factory, instrumentation=request.instrumentation,
            approved_procedures=approved, writer=writer, stability=stability,
            base_env=request.base_env, contract_env=request.contract_env,
        )
        writer.host(stability.to_dict())
        writer.complete(scope=issued.kind, aborted=False)
        status = "complete"
    except Exception as error:
        writer.host(stability.to_dict())
        writer.abort("%s: %s" % (type(error).__name__, error),
                     scope=issued.kind, commit=artifacts["commit"])
        raise
    finally:
        writer.close()

    return ExperimentResult(
        output_dir=Path(request.output_dir),
        trials=len(schedule),
        status=status,
        grant_token_sha256=hashlib.sha256(issued.token.encode()).hexdigest(),
        environment_fingerprint=pin.fingerprint,
    )
