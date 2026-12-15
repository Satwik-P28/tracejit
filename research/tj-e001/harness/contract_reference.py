"""Controlled-contract reference procedure for TJ-E001 revision 1.3.26.

Review item E001-B7.2. Each transition uses one working directory and one cache
root. Only the registered cause changes:

1. cold: guarded classification and agreement with a direct run;
2. reuse: same pre-state and cache, verified reuse;
3. content: same directory and cache, only the selected input content changes;
4. environment: same directory and cache, only the environment identity changes;
5. native: same directory and cache, a native engine run does not reuse the
   controlled entry.

The result is an audited empirical reference. It is not a proof of universal
controlled-runtime equivalence. Original observations and pre-state manifests
are retained so the bundle verifier can reconstruct each check.

The registered procedure is ``audited-direct-repeat-v1``. Every direct
reference side is executed ``REPEATS`` times from the same restored pre-state,
and the repeats must agree with each other and with the controlled delivery.
``REPEATS`` is read from ``protocol.json`` before the first execution and must
match the registration; a disagreement is a refusal, not a warning.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path
from typing import Mapping

from . import evidence, oracle
from .adapter import ProductionAdapter
from .controls import (READ_TOKENS, _build_fixture, _mutate_selected_line,
                       _observe, _run_native, _snapshot, target_executable_identity)


class ContractReferenceError(RuntimeError):
    """A controlled contract has not reproduced the registered checks."""


CHECKS = ("cold_guarded", "verified_reuse", "content_deoptimises",
          "environment_misses", "native_separates")

STUDY_ROOT = Path(__file__).resolve().parent.parent
PROTOCOL_PATH = STUDY_ROOT / "protocol.json"
# The registered procedure executes every direct reference side twice.
REPEATS = 2


def _registered_repeats() -> int:
    """The repeat count ``protocol.json`` registers for this procedure."""
    protocol = json.loads(PROTOCOL_PATH.read_text())
    block = (protocol.get("implementation") or {}).get("fresh_reference") or {}
    values = {entry.get("repeats") for entry in block.values()
              if isinstance(entry, Mapping)
              and entry.get("procedure") == "audited-direct-repeat-v1"}
    if len(values) != 1:
        raise ContractReferenceError(
            "the registered repeat count is not one value: %r" % (values,))
    return values.pop()


def _repeats_agree(runs) -> bool:
    """Every direct reference starts from the same pre-state and agrees."""
    if len(runs) != REPEATS:
        return False
    first = _semantic(oracle.observation_record(runs[0][0]))
    first_prestate = oracle.prestate_digest(runs[0][1])
    for observation, prestate, _process in runs[1:]:
        if _semantic(oracle.observation_record(observation)) != first:
            return False
        if oracle.prestate_digest(prestate) != first_prestate:
            return False
    return True


def _semantic(value: dict) -> dict:
    keys = ("stdout_sha256", "stderr_sha256", "exit_status", "tree_sha256",
            "mode_sha256", "entry_count")
    return {key: value.get(key) for key in keys}


def _digest_env(env: Mapping[str, str]) -> str:
    keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
            "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
    payload = {key: env.get(key, "") for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _evidence(observation, prestate, report, blob_store=None, *, cwd, cache_root,
             contract, environment_sha256, process=None, identity=None) -> dict:
    if blob_store is not None:
        evidence.store_observation(blob_store, observation)
        evidence.store_observation(blob_store, prestate)
    return {
        "process_stdout_sha256": (oracle.content_digest(process.stdout)
                                  if process is not None else None),
        "process_stderr_sha256": (oracle.content_digest(process.stderr)
                                  if process is not None else None),
        "process_exit_status": process.exit_status if process is not None else None,
        "process_duration_ns": process.duration_ns if process is not None else None,
        "diagnostics_sha256": (oracle.content_digest(process.diagnostics)
                               if process is not None else None),
        "observation": oracle.observation_record(observation),
        "observation_manifest": evidence.manifest_for(observation),
        "prestate_sha256": oracle.prestate_digest(prestate),
        "prestate_manifest": evidence.prestate_manifest_for(prestate),
        "reused": bool(report.reused) if report is not None else False,
        "classification": report.classification if report is not None else "direct",
        "cwd": str(Path(cwd).resolve()),
        "cache_root": str(Path(cache_root).resolve()),
        "contract": contract,
        "environment_sha256": environment_sha256,
        **(identity or {}),
    }


def evaluate(contract: str, *, invoker, adapter, work_root, base_env: Mapping[str, str],
             timeout_s: float, blob_store=None, attempt_sink=None,
             environment=None) -> dict:
    """Run every registered check and retain original evidence."""
    if contract not in ("allocator-entropy-v1", "compiler-runtime-v1"):
        raise ContractReferenceError("not a controlled contract: %r" % (contract,))
    registered = _registered_repeats()
    if registered != REPEATS:
        raise ContractReferenceError(
            "the registered repeat count %r is not the implemented %r"
            % (registered, REPEATS))
    root = Path(work_root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    fixture = root / "fixture"
    _build_fixture(fixture)
    pristine = root / "pristine"
    _snapshot(fixture, pristine)
    cache = root / "cache"
    cache.mkdir()
    env = dict(base_env)
    env["TRACEJIT_CACHE_DIR"] = str(cache)
    env["TRACEJIT_ADMISSION"] = "always"
    env["LC_ALL"] = "C"
    env["LANG"] = "C"
    env["TZ"] = "UTC"
    directory = root / "work"

    checks = {}
    attempts = []
    contracted_identity = {
        "engine_binary_sha256": (environment or {}).get("binary_sha256"),
        "runtime_identity_sha256": (environment or {}).get("runtime_identity_sha256"),
        "runtime_identity_algorithm": "blake3",
        "target_executable": target_executable_identity(READ_TOKENS, base_env),
    }

    def record(name, passed, detail, run, reference_runs, run_prestate,
               reference_prestate=None, environment=None, mutation=None,
               reference_cwd=None, run_contract=None, reference_contract=None):
        reference = reference_runs[0]
        repeats = list(reference_runs[1:])
        reference_prestate = (run_prestate if reference_prestate is None
                              else reference_prestate)
        environment = env if environment is None else environment
        environment_sha = _digest_env(environment)
        run_contract = contract if run_contract is None else run_contract
        reference_contract = (run_contract if reference_contract is None
                              else reference_contract)
        checks[name] = {
            "passed": bool(passed), "detail": detail,
            "evidence": {
                "run": _evidence(run[0], run_prestate, run[1], blob_store,
                                 cwd=directory, cache_root=cache,
                                 contract=run_contract,
                                 environment_sha256=environment_sha,
                                 process=run[2] if len(run) > 2 else None,
                                 identity=contracted_identity),
                "reference": _evidence(reference[0], reference_prestate, None,
                                       blob_store, cwd=reference_cwd or directory,
                                       cache_root=cache,
                                       contract=reference_contract,
                                       environment_sha256=environment_sha,
                                       process=reference[2] if len(reference) > 2 else None,
                                       identity=contracted_identity),
                # The repeated direct executions of the registered procedure.
                # Each repeat retains its own pre-state, its own process bytes
                # and its own observation, so the verifier rebuilds the
                # agreement instead of trusting the producer.
                "reference_repeats": len(reference_runs),
                "reference_repeat": [
                    _evidence(item[0], item[1], None, blob_store,
                              cwd=reference_cwd or directory, cache_root=cache,
                              contract=reference_contract,
                              environment_sha256=environment_sha,
                              process=item[2] if len(item) > 2 else None,
                              identity=contracted_identity)
                    for item in repeats],
                "environment_sha256": environment_sha,
                "cwd": str(directory.resolve()),
                "cache_root": str(cache.resolve()),
                "contract": run_contract,
                "reference_contract": reference_contract,
                "environment": {name: environment.get(name, "") for name in
                                ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
                                 "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")},
                "mutation": mutation,
                **contracted_identity,
            },
        }
        for side, triple, actual_contract in (("run", run, run_contract),
                                              ("reference", reference,
                                               reference_contract)):
            process = triple[2] if len(triple) > 2 else None
            observation = triple[0]
            attempt = {
                "scope": "contract-reference", "reference_study": contract,
                "invoked_contract": actual_contract,
                "attempt_id": "contract:%s:%s:%s" % (contract, name, side),
                "check": name, "side": side, "phase": name,
                "execution": "engine" if side == "run" else "direct",
                "process_observed": process is not None,
                "stdout_hex": process.stdout.hex() if process is not None else "",
                "stderr_hex": process.stderr.hex() if process is not None else "",
                "stdout_sha256": (oracle.content_digest(process.stdout)
                                  if process is not None else None),
                "stderr_sha256": (oracle.content_digest(process.stderr)
                                  if process is not None else None),
                "diagnostics_sha256": (oracle.content_digest(process.diagnostics)
                                       if process is not None else None),
                "delivered_stdout_sha256": oracle.content_digest(observation.stdout),
                "delivered_stderr_sha256": oracle.content_digest(observation.stderr),
                "exit_status": process.exit_status if process is not None else None,
                "report": (triple[1].decision()
                           if side == "run" and len(triple) > 1
                           and triple[1] is not None else None),
                "cwd": str(Path(reference_cwd if side == "reference" and reference_cwd
                               else directory).resolve()),
                "cache_root": str(Path(cache).resolve()),
                "diagnostics_hex": (process.diagnostics.hex()
                                    if process is not None else ""),
                **contracted_identity,
            }
            attempts.append(attempt)
            if attempt_sink is not None:
                attempt_sink(attempt)

    def direct(directory_path, environment, prepare=None):
        """``REPEATS`` independent direct executions from one pre-state.

        ``prepare`` restores the intended pre-state before every execution, so
        a repeat is an independent run and not a second reading of one run.
        """
        if prepare is None:
            def prepare():
                _snapshot(pristine, directory_path)
        runs = []
        for _ in range(REPEATS):
            prepare()
            before = oracle.capture_tree(directory_path)
            result = _run_native(invoker, READ_TOKENS, cwd=directory_path,
                                 env=environment, timeout_s=timeout_s)
            runs.append((_observe(directory_path, result, None), before, result))
        return runs

    _snapshot(pristine, directory)
    prestate = oracle.capture_tree(directory)
    reference_result = direct(directory, env)
    reference = reference_result[0][0]
    first = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                        timeout_s=timeout_s)
    first_report = first.report or adapter.parse_report(first.stdout)
    first_observation = _observe(directory, first, first_report)
    record("cold_guarded",
           first_report.classification == "Guarded"
           and not first_report.reused
           and _repeats_agree(reference_result)
           and _semantic(oracle.observation_record(first_observation))
           == _semantic(oracle.observation_record(reference)),
           "cold run is Guarded and equals two agreeing direct runs",
           (first_observation, first_report, first), reference_result, prestate,
           reference_result[0][1])

    _snapshot(pristine, directory)
    prestate = oracle.capture_tree(directory)
    reuse_reference_result = direct(directory, env)
    second = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                         timeout_s=timeout_s)
    second_report = second.report or adapter.parse_report(second.stdout)
    second_observation = _observe(directory, second, second_report)
    record("verified_reuse",
           second_report.reused
           and _repeats_agree(reuse_reference_result)
           and _semantic(oracle.observation_record(second_observation))
           == _semantic(oracle.observation_record(reuse_reference_result[0][0])),
           "second run reuses and equals two agreeing direct runs",
           (second_observation, second_report, second),
           reuse_reference_result, prestate, reuse_reference_result[0][1])

    _snapshot(pristine, directory)
    prestate = oracle.capture_tree(directory)
    changed = _mutate_selected_line(directory, ("lines.txt",))[0]
    content_prestate = oracle.capture_tree(directory)
    mutated_reference_dir = root / "content-reference"
    pristine_source = pristine / "lines.txt"
    pristine_root = pristine

    def _prepare_mutated_reference():
        _snapshot(pristine, mutated_reference_dir)
        _mutate_selected_line(mutated_reference_dir, ("lines.txt",))
        # The registered mutation must not create a new pre-state on every
        # repeat. Writing the file changes its modification time and the
        # directory's, so both are restored to the recorded pristine values and
        # every direct repeat starts from identical bytes and metadata.
        source = pristine_source.stat()
        os.utime(mutated_reference_dir / "lines.txt",
                 ns=(source.st_atime_ns, source.st_mtime_ns))
        root_stat = pristine_root.stat()
        os.utime(mutated_reference_dir,
                 ns=(root_stat.st_atime_ns, root_stat.st_mtime_ns))

    _prepare_mutated_reference()
    mutated_reference_result = direct(mutated_reference_dir, env,
                                      prepare=_prepare_mutated_reference)
    mutated_reference = mutated_reference_result[0][0]
    content_run = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                              timeout_s=timeout_s)
    content_report = content_run.report or adapter.parse_report(content_run.stdout)
    content_observation = _observe(directory, content_run, content_report)
    if blob_store is not None:
        blob_store.put(changed["before"])
        blob_store.put(changed["after"])
    mutation = {
        "path": changed["path"],
        "before_sha256": evidence.content_sha256(changed["before"]),
        "after_sha256": evidence.content_sha256(changed["after"]),
        "before_manifest": evidence.prestate_manifest_for(prestate),
        "after_manifest": evidence.prestate_manifest_for(
            oracle.capture_tree(directory)),
    }
    record("content_deoptimises",
           not content_report.reused
           and _repeats_agree(mutated_reference_result)
           and _semantic(oracle.observation_record(content_observation))
           == _semantic(oracle.observation_record(mutated_reference)),
           "content change alone deoptimises and equals two agreeing direct runs",
           (content_observation, content_report, content_run),
           mutated_reference_result, content_prestate,
           mutated_reference_result[0][1], env, mutation, mutated_reference_dir)

    _snapshot(pristine, directory)
    prestate = oracle.capture_tree(directory)
    env_mutated = dict(env)
    env_mutated["TMPDIR"] = str(root / "other-tmp")
    Path(env_mutated["TMPDIR"]).mkdir(exist_ok=True)
    env_reference_result = direct(directory, env_mutated)
    env_reference = env_reference_result[0][0]
    env_run = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env_mutated,
                          timeout_s=timeout_s)
    env_report = env_run.report or adapter.parse_report(env_run.stdout)
    env_observation = _observe(directory, env_run, env_report)
    record("environment_misses",
           not env_report.reused
           and _repeats_agree(env_reference_result)
           and _semantic(oracle.observation_record(env_observation))
           == _semantic(oracle.observation_record(env_reference)),
           "environment change alone misses and equals two agreeing direct runs",
           (env_observation, env_report, env_run), env_reference_result, prestate,
           env_reference_result[0][1], env_mutated)

    _snapshot(pristine, directory)
    prestate = oracle.capture_tree(directory)
    native_reference_result = direct(directory, env)
    native_adapter = ProductionAdapter(adapter.binary, "native")
    native = native_adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                                timeout_s=timeout_s)
    native_report = native.report or native_adapter.parse_report(native.stdout)
    native_observation = _observe(directory, native, native_report)
    record("native_separates",
           not native_report.reused
           and _repeats_agree(native_reference_result)
           and _semantic(oracle.observation_record(native_observation))
           == _semantic(oracle.observation_record(native_reference_result[0][0])),
           "native engine run with the same cache does not reuse a controlled entry",
           (native_observation, native_report, native),
           native_reference_result, prestate, native_reference_result[0][1],
           run_contract="native",
           reference_contract="native")

    failed = [name for name in CHECKS if not checks.get(name, {}).get("passed")]
    return {"contract": contract, "checks": checks, "failed": failed,
            "attempts": attempts, "repeats": REPEATS,
            "procedure": "audited-direct-repeat-v1",
            "evidence_class": "audited-empirical-reference",
            "claim": "fixture and host agreement; not universal equivalence"}
