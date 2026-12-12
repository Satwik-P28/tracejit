"""Registered executable correctness controls for TJ-E001 revision 1.3.3.

Review item E001-B9. The controls are separate from the economic pilot. They
use a synthetic fixture, frozen argument vectors and their own cache roots. A
control execution never enters the economic sample.

The four controls are frozen:

``forced_hit_readonly``
    A read-only command reuses on its second invocation from the registered
    pre-state, and the reused delivery equals the native reference.

``forced_hit_output``
    A command that writes ``output.txt`` reuses on its second invocation from
    the registered pre-state, where ``output.txt`` is absent. The restored
    output must equal the native reference byte for byte.

``forced_miss_read``
    One of the selected first ten input lines is changed. The second invocation
    must not reuse, and its delivery must equal a native run on the mutated
    input. The pre-mutation native reference is retained too, so the selected
    output is shown to change.

``forced_miss_output``
    The same selected-line change for the output-producing command. A restored
    stale output would be an incorrect hit, so reuse must not survive.

The output command is registered as ``/bin/sh -c`` explicitly. The direct
adapter does not interpret a shell string, so the control registers the shell
that its redirection needs.

Every invocation compares the command's own delivered output, taken from the
production report's captured bytes, never the engine's JSON report. Observed
dependency paths come from the production record returned by ``explain``. When
that record does not name them, the control says so and does not pass.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, Optional

from . import evidence, oracle, production_identity
from .adapter import ProductionAdapter, native_argv

FIXTURE_SHAPE = "text_lines"
FIXTURE_PARAMS = {"seed": 991, "lines": 64, "width": 6}
FIXTURE_DIRS: tuple = ()
OUTPUT_PATH = "output.txt"


@dataclass(frozen=True)
class ControlSpec:
    kind: str
    name: str
    tokens: tuple
    mutates: tuple
    output: Optional[str] = None


READ_TOKENS = ("sed", "-n", "1,10p", "lines.txt")
WRITE_TOKENS = ("/bin/sh", "-c", "sed 's/a/b/g' lines.txt > output.txt")

CONTROLS = (
    ControlSpec("forced_hit_readonly", "read-only repeat", READ_TOKENS, ()),
    ControlSpec("forced_hit_output", "output-producing repeat", WRITE_TOKENS, (),
                OUTPUT_PATH),
    ControlSpec("forced_miss_read", "mutated read dependency", READ_TOKENS,
                ("lines.txt",)),
    ControlSpec("forced_miss_output", "mutated output dependency",
                WRITE_TOKENS, ("lines.txt",), OUTPUT_PATH),
)


class ControlError(RuntimeError):
    """A control cannot be evaluated as registered."""


def _build_fixture(root: Path) -> None:
    import sys

    from .registry import STUDY_ROOT
    corpus = str(STUDY_ROOT / "corpus")
    if corpus not in sys.path:
        sys.path.insert(0, corpus)
    import generators

    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    generators.build(FIXTURE_SHAPE, FIXTURE_PARAMS, root, FIXTURE_DIRS)


def _snapshot(source: Path, target: Path) -> None:
    if target.exists():
        shutil.rmtree(target)
    shutil.copytree(source, target, symlinks=True)


def _mutate_selected_line(root: Path, paths) -> list:
    """Change the first selected line and return the original and new bytes."""
    changed = []
    for relative in paths:
        target = root / relative
        if not target.is_file():
            raise ControlError("mutated dependency is not in the fixture: %s" % relative)
        before = target.read_bytes()
        lines = before.splitlines(keepends=True)
        if not lines:
            raise ControlError("mutated dependency is empty: %s" % relative)
        lines[0] = b"mutated-selected-line\n"
        after = b"".join(lines)
        target.write_bytes(after)
        changed.append({"path": relative, "before": before, "after": after})
    return changed


def command_output(result, report):
    """The command's delivered bytes, never the engine's JSON report."""
    if report is not None:
        return report.stdout, report.stderr, report.exit_code
    return result.stdout, result.stderr, result.exit_status


def _observe(root: Path, result, report) -> oracle.Observation:
    stdout, stderr, status = command_output(result, report)
    observation = oracle.capture_tree(root)
    observation.stdout = stdout
    observation.stderr = stderr
    observation.exit_status = status
    return observation


def _run_native(invoker, tokens, *, cwd: Path, env: Mapping[str, str],
                timeout_s: float):
    return invoker.run(native_argv(tokens), cwd=str(cwd), env=env, timeout_s=timeout_s)


def _normalised(path: str, cwd: Path) -> str:
    try:
        return Path(path).resolve().relative_to(cwd.resolve()).as_posix()
    except (ValueError, OSError):
        return path


def _dependency_evidence(adapter, report, *, cwd: Path, env: Mapping[str, str],
                         timeout_s: float) -> tuple:
    """Retain the original production explanation, not extracted paths."""
    if report is None or not report.execution_id:
        return None, [], "unavailable: the production report has no execution id", b""
    response = getattr(adapter, "explain_response", None)
    reader = getattr(adapter, "explain_record", None)
    if not callable(response) and not callable(reader):
        return None, [], "unavailable: this adapter cannot read the production record", b""
    try:
        if callable(response):
            record, raw = response(report.execution_id, cwd=str(cwd), env=env,
                                   timeout_s=timeout_s)
        else:
            record = reader(report.execution_id, cwd=str(cwd), env=env,
                            timeout_s=timeout_s)
            raw = (json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
                   if record is not None else b"")
    except Exception as error:  # noqa: BLE001 - recorded, never hidden
        return None, [], "unavailable: %s" % error, b""
    if record is None:
        return None, [], "unavailable: the production record does not name dependencies", raw
    identity = record.get("identity") if isinstance(record, dict) else None
    dependencies = identity.get("input_dependencies") if isinstance(identity, dict) else None
    paths = []
    for item in dependencies or ():
        path = item.get("path") if isinstance(item, dict) else None
        if isinstance(path, str) and path not in paths:
            paths.append(path)
    return (record, sorted({_normalised(path, cwd) for path in paths}),
            "production-record", raw)


def _record(observation: oracle.Observation, blob_store=None) -> dict:
    if blob_store is not None:
        evidence.store_observation(blob_store, observation)
    return {
        "observation": oracle.observation_record(observation),
        "observation_manifest": evidence.manifest_for(observation),
    }


ENVIRONMENT_IDENTITY_KEYS = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
                             "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")


def _effective_environment_sha256(env: Mapping[str, str]) -> str:
    """Digest the identity keys that can change a controlled execution."""
    payload = {name: env.get(name, "") for name in ENVIRONMENT_IDENTITY_KEYS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _cold_report(report, tokens, env: Mapping[str, str]) -> dict:
    """Bind the retained explanation to the cold execution identity."""
    record = {
        "execution_id": report.execution_id,
        "decision": report.decision(),
        "argv": list(tokens),
        "environment_sha256": _effective_environment_sha256(env),
        "environment": {name: env.get(name, "") for name in ENVIRONMENT_IDENTITY_KEYS},
    }
    return {"report": record,
            "sha256": evidence.manifest_sha256(record)}


def _prestate_record(prestate, blob_store=None) -> dict:
    if blob_store is not None:
        evidence.store_observation(blob_store, prestate)
        # The pre-state manifest uses empty stream placeholders. Keep their
        # blobs so every digest in the manifest can be checked.
        blob_store.put(b"")
    return {
        "sha256": oracle.prestate_digest(prestate),
        "manifest": _prestate_manifest(prestate),
    }


def _prestate_manifest(prestate) -> dict:
    """A pre-state has entries but no process streams; keep the entries."""
    placeholder = oracle.Observation(stdout=b"", stderr=b"", exit_status=-1,
                                     entries=prestate.entries)
    return evidence.manifest_for(placeholder)


def target_executable_identity(tokens, env, cwd=None) -> dict:
    """Independently established identity of the target command executable.

    The production executable digest is BLAKE3 of the resolved file
    (``crates/tracejit-guards/src/lib.rs``, ``hash_reader``). The record names
    the registered argv[0], the resolved path and the byte length, so the
    verifier can resolve and hash the artifact again instead of comparing two
    copies of one digest. It is not the TraceJIT engine binary, which is bound
    by the approved pin.
    """
    try:
        return production_identity.target_executable(tokens, env, cwd)
    except production_identity.IdentityError as error:
        raise ControlError(str(error)) from error


def _control_attempt(result, observation, *, attempt_id: str, phase: str) -> dict:
    # The retained bytes are the process stream. Both the process-prefixed name
    # and the plain stream name are recorded so the independent verifier can
    # bind each ``*_hex`` field to its digest without inferring the naming.
    return {
        "attempt_id": attempt_id, "phase": phase,
        "stdout_sha256": oracle.content_digest(result.stdout),
        "stderr_sha256": oracle.content_digest(result.stderr),
        "process_stdout_sha256": oracle.content_digest(result.stdout),
        "process_stderr_sha256": oracle.content_digest(result.stderr),
        "delivered_stdout_sha256": (oracle.content_digest(observation.stdout)
                                    if observation.stdout is not None else None),
        "delivered_stderr_sha256": (oracle.content_digest(observation.stderr)
                                    if observation.stderr is not None else None),
        "exit_status": result.exit_status,
        "diagnostics_sha256": oracle.content_digest(getattr(result, "diagnostics", b"")),
        "stdout_hex": result.stdout.hex(), "stderr_hex": result.stderr.hex(),
        "diagnostics_hex": getattr(result, "diagnostics", b"").hex(),
    }


def evaluate_controls(*, invoker, adapter: ProductionAdapter, work_root, environment,
                      base_env: Mapping[str, str], timeout_s: float,
                      blob_store=None, attempt_sink=None) -> list:
    """Run every registered control. Returns recorded evidence, not a verdict."""
    root = Path(work_root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    results = []
    for control in CONTROLS:
        fixture = root / (control.kind + "-fixture")
        _build_fixture(fixture)
        pristine = root / (control.kind + "-pristine")
        _snapshot(fixture, pristine)
        directory = root / control.kind
        _snapshot(pristine, directory)
        cache = root / ("cache-%s" % control.kind)
        cache.mkdir()
        env = dict(base_env)
        env["TRACEJIT_CACHE_DIR"] = str(cache)
        env["TRACEJIT_ADMISSION"] = "always"
        env["LC_ALL"] = "C"
        env["LANG"] = "C"
        env["TZ"] = "UTC"

        first_prestate = oracle.capture_tree(directory)
        first_prestate_record = _prestate_record(first_prestate, blob_store)
        first = adapter.run(list(control.tokens), cwd=str(directory), env=env,
                            timeout_s=timeout_s)
        first_report = first.report or adapter.parse_report(first.stdout)
        if first_report.reused:
            raise ControlError("control %s reused on its cold first invocation"
                               % control.kind)
        attempts = []

        def emit(attempt):
            attempts.append(attempt)
            if attempt_sink is not None:
                attempt_sink({"scope": "control", "control": control.kind,
                              "workload_id": None, "n": None, "trial": None,
                              "arm": None, "index": None, **attempt})

        first_observation = _observe(directory, first, first_report)
        first_record = _record(first_observation, blob_store)
        emit(_control_attempt(
            first, first_observation,
            attempt_id="control:%s:cold" % control.kind, phase="cold"))
        cold_report = _cold_report(first_report, control.tokens, env)
        cold_reference_dir = root / (control.kind + "-cold-reference")
        _snapshot(pristine, cold_reference_dir)
        cold_result = _run_native(invoker, control.tokens, cwd=cold_reference_dir,
                                  env=env, timeout_s=timeout_s)
        cold_observation = _observe(cold_reference_dir, cold_result, None)
        cold_reference = _record(cold_observation, blob_store)
        emit(_control_attempt(
            cold_result, cold_observation,
            attempt_id="control:%s:cold-reference" % control.kind,
            phase="cold-reference"))
        explanation, observed, source, explain_raw = _dependency_evidence(
            adapter, first_report, cwd=directory, env=env, timeout_s=timeout_s)

        premutation = None
        mutation = None
        if control.mutates:
            # The cold run created output.txt. Restore the pristine pre-state
            # before mutating, so the output-producing control starts from the
            # registered output-absent state. The command is unchanged.
            _snapshot(pristine, directory)
            mutation_before = oracle.capture_tree(directory)
            mutation_before_record = _prestate_record(mutation_before, blob_store)
            reference_dir = root / (control.kind + "-premutation")
            _snapshot(pristine, reference_dir)
            premutation_result = _run_native(invoker, control.tokens, cwd=reference_dir,
                                             env=env, timeout_s=timeout_s)
            premutation_observation = _observe(reference_dir, premutation_result, None)
            premutation = _record(premutation_observation, blob_store)
            emit(_control_attempt(
                premutation_result, premutation_observation,
                attempt_id="control:%s:premutation" % control.kind,
                phase="premutation"))
            changed = _mutate_selected_line(directory, control.mutates)
            mutation_after = oracle.capture_tree(directory)
            mutation_after_record = _prestate_record(mutation_after, blob_store)
            first_change = changed[0]
            before_sha = evidence.content_sha256(first_change["before"])
            after_sha = evidence.content_sha256(first_change["after"])
            if blob_store is not None:
                blob_store.put(first_change["before"])
                blob_store.put(first_change["after"])
            mutation = {
                "path": first_change["path"],
                "before_sha256": before_sha,
                "after_sha256": after_sha,
                "before_manifest": mutation_before_record["manifest"],
                "after_manifest": mutation_after_record["manifest"],
                "before_manifest_sha256": evidence.manifest_sha256(
                    mutation_before_record["manifest"]),
                "after_manifest_sha256": evidence.manifest_sha256(
                    mutation_after_record["manifest"]),
            }
            reference_dir = root / (control.kind + "-reference")
            _snapshot(directory, reference_dir)
        else:
            # A positive control starts its second invocation from the
            # registered pre-state, including an absent output file.
            _snapshot(pristine, directory)
            reference_dir = root / (control.kind + "-reference")
            _snapshot(directory, reference_dir)

        reference_prestate = oracle.capture_tree(reference_dir)
        reference_prestate_record = _prestate_record(reference_prestate, blob_store)
        reference_result = _run_native(invoker, control.tokens, cwd=reference_dir,
                                       env=env, timeout_s=timeout_s)
        reference_observation = _observe(reference_dir, reference_result, None)
        reference = _record(reference_observation, blob_store)
        emit(_control_attempt(
            reference_result, reference_observation,
            attempt_id="control:%s:reference" % control.kind, phase="reference"))
        reuse_prestate = oracle.capture_tree(directory)
        reuse_prestate_record = _prestate_record(reuse_prestate, blob_store)
        delivered = adapter.run(list(control.tokens), cwd=str(directory), env=env,
                                timeout_s=timeout_s)
        report = delivered.report or adapter.parse_report(delivered.stdout)
        second_observation = _observe(directory, delivered, report)
        second = _record(second_observation, blob_store)
        emit(_control_attempt(
            delivered, second_observation,
            attempt_id="control:%s:delivered" % control.kind, phase="delivered"))
        results.append({
            "kind": control.kind,
            "name": control.name,
            "command": list(control.tokens),
            # B9.4: three distinct identities, each retained as evidence.
            "engine_binary_sha256": environment.get("binary_sha256"),
            "runtime_identity_sha256": environment.get("runtime_identity_sha256"),
            "runtime_identity_algorithm": "blake3",
            "target_executable": target_executable_identity(control.tokens,
                                                            base_env, directory),
            "mutated": list(control.mutates),
            "output_path": control.output,
            "observed_dependencies": observed,
            "dependency_source": source,
            "cold_execution_id": first_report.execution_id,
            "cold_cwd": str(directory.resolve()),
            "cold_report": cold_report["report"],
            "cold_report_sha256": cold_report["sha256"],
            "cold_report_raw_hex": first.stdout.hex(),
            "cold_reference": cold_reference,
            "first_prestate_sha256": first_prestate_record["sha256"],
            "first_prestate_manifest": first_prestate_record["manifest"],
            "mutation": mutation,
            "explain_record": explanation,
            "explain_sha256": (evidence.manifest_sha256(explanation)
                               if explanation is not None else None),
            "explain_raw_sha256": (hashlib.sha256(explain_raw).hexdigest()
                                   if explain_raw else None),
            "explain_bytes_hex": (explain_raw.hex()
                                   if explanation is not None else None),
            "first": {"reused": first_report.reused, **first_record},
            "second": {"reused": report.reused, **second},
            "reference": reference,
            "premutation_reference": premutation,
            "reuse_prestate_sha256": reuse_prestate_record["sha256"],
            "reference_prestate_sha256": reference_prestate_record["sha256"],
            "reuse_prestate_manifest": reuse_prestate_record["manifest"],
            "reference_prestate_manifest": reference_prestate_record["manifest"],
            "reuse_prestate_paths": sorted(reuse_prestate.entries or {}),
            "attempts": attempts,
        })
    return results
