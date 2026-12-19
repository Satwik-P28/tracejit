"""Production-compatible controlled adapter for TJ-E001 revision 1.3.1.

Review item E001-B7. The adapter invokes the unchanged, pinned TraceJIT CLI in
the form the historical contract verifier used::

    tracejit run --json [--contract <contract>] -- <command> <argument> ...

The command string is split once with POSIX shell rules, so the executable and
every argument keep their own boundary. It is never passed as one shell string.

With ``--json`` the production CLI writes one compact JSON object to standard
output. That object contains the command's captured stdout and stderr as byte
arrays, the command exit code, the cache decision, the reuse kind and the
eligibility flag. Command output is therefore taken from the report, never from
the CLI's own streams. The CLI's own standard error is retained separately as
engine diagnostics and is never compared with the command's stderr.

Guard components
----------------
The production CLI exposes aggregate phase timings (and, only when
``TRACEJIT_PHASE_TIMING_PATH`` is set, an aggregate guard profile). It does not
expose the nine protocol components. This adapter therefore refuses to invent
them: components come from a registered ``GuardInstrumentation`` whose procedure
must be approved in the frozen protocol. No procedure is approved in revision
1.3.1, so a controlled invocation cannot produce an economic record until a
separately reviewed research-only instrumentation procedure is registered.
That missing measurement is documented in PROTOCOL.md section 12.
"""

from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional, Sequence

from .model import CONTRACTS, PRODUCTION_COMPONENTS

ADMISSION_POLICY = "always"
REPORT_KEYS = (
    "kind",
    "cache_decision",
    "classification",
    "eligible_for_reuse",
    "stdout_bytes",
    "stderr_bytes",
    "exit_code",
)
CACHE_DECISIONS = ("Executed", "Reused", "Deoptimized", "Ineligible", "Skipped")


class AdapterError(RuntimeError):
    """The controlled invocation did not produce a usable production report."""


class InfrastructureFault(AdapterError):
    """A host-level fault. At most one re-attempt is registered."""


class InstrumentationUnavailable(RuntimeError):
    """The nine protocol guard components are not exposed by production."""


@dataclass(frozen=True)
class EngineReport:
    kind: str
    cache_decision: str
    decision_reason: str
    classification: str
    eligible_for_reuse: bool
    stdout: bytes
    stderr: bytes
    exit_code: int
    runtime_ns: int
    baseline_runtime_ns: int
    contract: Optional[str]
    execution_id: str = ""

    def __post_init__(self) -> None:
        if self.kind not in ("Executed", "Reused"):
            raise AdapterError("unregistered engine kind: %r" % (self.kind,))
        if self.cache_decision not in CACHE_DECISIONS:
            raise AdapterError("unregistered cache decision: %r" % (self.cache_decision,))
        if not isinstance(self.eligible_for_reuse, bool):
            raise AdapterError("engine eligibility is not boolean")

    @property
    def reused(self) -> bool:
        return self.kind == "Reused"

    def decision(self) -> dict:
        """The stored decision. It is the production value, not a mapping."""
        return {
            "kind": "reused" if self.reused else "executed",
            "cache_decision": self.cache_decision,
            "decision_reason": self.decision_reason,
            "classification": self.classification,
            "eligible_for_reuse": self.eligible_for_reuse,
        }

    def outcome(self, oracle_state: str) -> str:
        """Canonical outcome class from the actual decision and observation."""
        if self.reused:
            return "verified_reuse" if oracle_state == "PASS" else "incorrect_hit"
        if self.cache_decision == "Ineligible":
            return "ineligible_command"
        if self.cache_decision == "Deoptimized":
            return "guard_miss"
        return "conservative_refusal"


@dataclass(frozen=True)
class ProcessResult:
    """One process invocation, with command output and diagnostics separated."""

    stdout: bytes
    stderr: bytes
    exit_status: int
    duration_ns: int
    timed_out: bool = False
    report: Optional[EngineReport] = None
    diagnostics: bytes = b""
    start_ns: int = 0
    end_ns: int = 0

    def __post_init__(self) -> None:
        if self.duration_ns < 0:
            raise AdapterError("invocation duration is negative")


def build_argv(binary: str, tokens, contract: str) -> list:
    """Build the production argument vector from frozen tokens."""
    if contract not in CONTRACTS:
        raise AdapterError("unregistered contract: %r" % (contract,))
    tokens = list(tokens)
    if not tokens:
        raise AdapterError("registered command is empty")
    argv = [binary, "run", "--json", "--admission", ADMISSION_POLICY]
    if contract != "native":
        argv.extend(["--contract", contract])
    argv.append("--")
    argv.extend(tokens)
    return argv


def native_argv(tokens) -> list:
    """The frozen tokens, run directly. A shell is present only if registered."""
    result = list(tokens)
    if not result:
        raise AdapterError("registered command is empty")
    return result


def identity_inputs(cwd: str, env: Mapping[str, str]) -> dict:
    """Identity-sensitive inputs that must stay frozen across a sequence.

    The pinned production cache key hashes the current working directory. The
    harness records the absolute path and the identity-sensitive environment so
    a reviewer can check that both are stable across repetitions.
    """
    keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR", "TRACEJIT_ADMISSION",
            "LC_ALL", "LANG", "TZ")
    return {"cwd": str(Path(cwd).resolve()),
            "environment": {name: env.get(name, "") for name in keys if name in env}}


def _bytes(value, field: str) -> bytes:
    if not isinstance(value, list):
        raise AdapterError("report field %s is not a byte array" % field)
    try:
        return bytes(int(item) for item in value)
    except (TypeError, ValueError) as error:
        raise AdapterError("report field %s is not bytes: %s" % (field, error)) from error


def parse_report(payload: bytes) -> EngineReport:
    """Parse the production JSON report. Diagnostics are not accepted here.

    A malformed report is an experiment defect, not a host-level infrastructure
    fault. Only transport failures may be re-attempted.
    """
    try:
        value = json.loads(payload.decode())
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise AdapterError("production report is not JSON: %s" % error) from error
    if not isinstance(value, dict):
        raise AdapterError("production report is not an object")
    for key in REPORT_KEYS:
        if key not in value:
            raise AdapterError("production report is missing %s" % key)
    decision = value.get("cache_decision")
    if not isinstance(decision, dict):
        raise AdapterError("production report has no cache decision object")
    choice = decision.get("decision")
    if choice not in CACHE_DECISIONS:
        raise AdapterError("production report has an unknown cache decision %r"
                           % (choice,))
    try:
        return EngineReport(
            kind=value["kind"],
            cache_decision=choice,
            decision_reason=str(decision.get("reason", "")),
            classification=str(value.get("classification", "")),
            eligible_for_reuse=value["eligible_for_reuse"],
            stdout=_bytes(value["stdout_bytes"], "stdout_bytes"),
            stderr=_bytes(value["stderr_bytes"], "stderr_bytes"),
            exit_code=int(value["exit_code"]),
            runtime_ns=int(value.get("runtime_ns", 0) or 0),
            baseline_runtime_ns=int(value.get("baseline_runtime_ns", 0) or 0),
            contract=value.get("contract"),
            execution_id=str(value.get("execution_id") or ""),
        )
    except (TypeError, ValueError) as error:
        raise AdapterError("production report has a malformed field: %s" % error) from error


class ProductionAdapter:
    """Run one controlled invocation with the pinned TraceJIT CLI."""

    def __init__(self, binary: str, contract: str, *, admission: str = ADMISSION_POLICY):
        if contract not in CONTRACTS:
            raise AdapterError("unregistered contract: %r" % (contract,))
        if admission != ADMISSION_POLICY:
            raise AdapterError("the registered admission policy is %r" % admission)
        self.binary = binary
        self.contract = contract

    def argv(self, tokens) -> list:
        return build_argv(self.binary, tokens, self.contract)

    @staticmethod
    def parse_report(payload: bytes) -> EngineReport:
        return parse_report(payload)

    def explain_response(self, execution_id: str, *, cwd: str,
                         env: Mapping[str, str],
                         timeout_s: float = 60.0) -> tuple:
        """Return the parsed record and the original subprocess bytes."""
        if not execution_id:
            return None, b""
        try:
            completed = subprocess.run(
                [self.binary, "explain", execution_id, "--json"],
                cwd=cwd, env=dict(env), capture_output=True, timeout=timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise InfrastructureFault("cannot read the production record: %s" % error)
        if completed.returncode != 0:
            raise InfrastructureFault(
                "production record cannot be explained: %s"
                % completed.stderr.decode(errors="replace").strip())
        try:
            record = json.loads(completed.stdout.decode())
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AdapterError("explained record is not JSON: %s" % error)
        if not isinstance(record, dict):
            raise AdapterError("explained record is not an object")
        return record, completed.stdout

    def explain_record(self, execution_id: str, *, cwd: str,
                       env: Mapping[str, str],
                       timeout_s: float = 60.0) -> Optional[dict]:
        """Return the original production explanation record.

        The ``--json`` report names only a dependency count. The pinned CLI's
        ``explain`` subcommand returns the stored record, which names every
        observed input path. The complete record is retained so an independent
        verifier can reconstruct the dependency set. ``None`` means the record
        does not expose the paths.
        """
        if not execution_id:
            return None
        try:
            completed = subprocess.run(
                [self.binary, "explain", execution_id, "--json"],
                cwd=cwd, env=dict(env), capture_output=True, timeout=timeout_s,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise InfrastructureFault("cannot read the production record: %s" % error)
        if completed.returncode != 0:
            raise InfrastructureFault(
                "production record cannot be explained: %s"
                % completed.stderr.decode(errors="replace").strip())
        try:
            record = json.loads(completed.stdout.decode())
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AdapterError("explained record is not JSON: %s" % error)
        if not isinstance(record, dict):
            raise AdapterError("explained record is not an object")
        identity = record.get("identity")
        dependencies = identity.get("input_dependencies") if isinstance(identity, dict) else None
        if not isinstance(dependencies, list):
            return None
        return record

    def run(self, tokens, *, cwd: str, env: Mapping[str, str],
            timeout_s: float) -> ProcessResult:
        argv = self.argv(tokens)
        start = time.monotonic_ns()
        try:
            completed = subprocess.run(
                argv, cwd=cwd, env=dict(env), capture_output=True,
                timeout=timeout_s, check=False,
            )
        except subprocess.TimeoutExpired as error:
            return ProcessResult(
                stdout=error.stdout or b"", stderr=error.stderr or b"",
                exit_status=-1, duration_ns=time.monotonic_ns() - start,
                timed_out=True, diagnostics=error.stderr or b"",
            )
        duration = time.monotonic_ns() - start
        return ProcessResult(
            stdout=completed.stdout,
            stderr=completed.stderr,
            exit_status=completed.returncode,
            duration_ns=duration,
            report=parse_report(completed.stdout),
            diagnostics=completed.stderr,
            start_ns=start,
            end_ns=start + duration,
        )


class SubprocessInvoker:
    """The only process invoker used by a production grant."""

    def run(self, argv, *, cwd: str, env: Mapping[str, str],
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
                exit_status=-1, duration_ns=time.monotonic_ns() - start,
                timed_out=True, diagnostics=error.stderr or b"",
            )
        duration = time.monotonic_ns() - start
        return ProcessResult(
            stdout=completed.stdout, stderr=completed.stderr,
            exit_status=completed.returncode, duration_ns=duration,
            diagnostics=completed.stderr, start_ns=start, end_ns=start + duration,
        )


class NativeRunner:
    """Run one command directly, without the engine."""

    def run(self, tokens, *, cwd: str, env: Mapping[str, str],
            timeout_s: float) -> ProcessResult:
        argv = native_argv(tokens)
        start = time.monotonic_ns()
        try:
            completed = subprocess.run(
                argv, cwd=cwd, env=dict(env), capture_output=True,
                timeout=timeout_s, check=False,
            )
        except subprocess.TimeoutExpired as error:
            return ProcessResult(
                stdout=error.stdout or b"", stderr=error.stderr or b"",
                exit_status=-1, duration_ns=time.monotonic_ns() - start,
                timed_out=True, diagnostics=b"",
            )
        duration = time.monotonic_ns() - start
        return ProcessResult(
            stdout=completed.stdout, stderr=completed.stderr,
            exit_status=completed.returncode, duration_ns=duration,
            diagnostics=b"", start_ns=start, end_ns=start + duration,
        )


class GuardInstrumentation:
    """Research-only provider of the nine protocol components.

    A concrete provider must carry an approved ``procedure_id``. This base
    class refuses to produce values on its own.
    """

    procedure_id = "UNREGISTERED"

    def components(self, *, report: EngineReport, cwd: str) -> Mapping[str, int]:
        raise InstrumentationUnavailable(
            "the nine guard components are not exposed by the unchanged production CLI; "
            "no research-only instrumentation procedure is registered in revision 1.3.1")

    def guard_cost_ns(self, *, report: EngineReport, components: Mapping[str, int]) -> int:
        raise InstrumentationUnavailable(
            "guard cost is not exposed by the unchanged production CLI")


def validate_components(components, procedure_id: str, approved: frozenset) -> dict:
    """Accept components only from an approved research-only procedure."""
    if procedure_id not in approved:
        raise InstrumentationUnavailable(
            "guard instrumentation procedure %r is not approved" % (procedure_id,))
    if not isinstance(components, Mapping):
        raise AdapterError("guard components are not a mapping")
    if set(components) != set(PRODUCTION_COMPONENTS):
        raise AdapterError("guard components must name exactly %s"
                           % (PRODUCTION_COMPONENTS,))
    result = {}
    for name in PRODUCTION_COMPONENTS:
        value = components[name]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise AdapterError("component %s is not a non-negative integer" % name)
        result[name] = value
    return result
