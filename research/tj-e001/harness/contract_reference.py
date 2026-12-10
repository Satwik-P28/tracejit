"""Controlled-contract reference procedure for TJ-E001 revision 1.3.4.

Review item E001-B7.2. The old contract verifier checked more than two direct
runs. This module registers and runs the five checks for each controlled
contract on the same synthetic fixture:

1. the first controlled invocation is guarded and agrees with a direct run;
2. a second invocation from the same pre-state reuses and still agrees;
3. a content mutation deoptimises and agrees with a direct run on the mutation;
4. an environment-identity mutation misses the cached entry and agrees;
5. a native direct invocation with access to the same cache root does not
   produce a controlled reuse.

It is an audited *empirical* reference procedure. Agreement of these runs is
evidence for this fixture and host; it is not a proof of universal
controlled-runtime equivalence.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Mapping

from . import oracle
from .adapter import ProductionAdapter, native_argv
from .controls import (READ_TOKENS, _build_fixture, _mutate_selected_line,
                       _observe, _run_native, _snapshot)


class ContractReferenceError(RuntimeError):
    """A controlled contract has not reproduced the registered checks."""


CHECKS = ("cold_guarded", "verified_reuse", "content_deoptimises",
          "environment_misses", "native_separates")


def _semantic(value: dict) -> dict:
    keys = ("stdout_sha256", "stderr_sha256", "exit_status", "tree_sha256",
            "mode_sha256", "entry_count")
    return {key: value.get(key) for key in keys}


def _observation(root: Path, result, report) -> dict:
    observation = _observe(root, result, report)
    return {"observation": oracle.observation_record(observation),
            "manifest": None}


def _digest_env(env: Mapping[str, str]) -> str:
    keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
            "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
    payload = {key: env.get(key, "") for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def evaluate(contract: str, *, invoker, adapter, work_root, base_env: Mapping[str, str],
             timeout_s: float) -> dict:
    """Run every registered check and return evidence, not just a boolean."""
    if contract not in ("allocator-entropy-v1", "compiler-runtime-v1"):
        raise ContractReferenceError("not a controlled contract: %r" % (contract,))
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

    checks = {}

    def record(name, passed, detail, evidence_value):
        checks[name] = {"passed": bool(passed), "detail": detail,
                        "evidence": evidence_value}

    def direct(directory):
        return _run_native(invoker, READ_TOKENS, cwd=directory, env=env,
                           timeout_s=timeout_s)

    directory = root / "cold"
    _snapshot(pristine, directory)
    reference = _observe(directory, direct(directory), None)
    first = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                        timeout_s=timeout_s)
    first_report = first.report or adapter.parse_report(first.stdout)
    first_observation = _observe(directory, first, first_report)
    record("cold_guarded",
           not first_report.reused and _semantic(oracle.observation_record(first_observation))
           == _semantic(oracle.observation_record(reference)),
           "first controlled run is guarded and equals the direct run",
           {"execution_id": first_report.execution_id, "environment": _digest_env(env)})

    _snapshot(pristine, directory)
    second = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                         timeout_s=timeout_s)
    second_report = second.report or adapter.parse_report(second.stdout)
    second_observation = _observe(directory, second, second_report)
    record("verified_reuse",
           second_report.reused and _semantic(
               oracle.observation_record(second_observation))
           == _semantic(oracle.observation_record(reference)),
           "second controlled run reuses and equals the direct run",
           {"execution_id": second_report.execution_id})

    directory = root / "content"
    _snapshot(pristine, directory)
    mutated_reference_dir = root / "content-reference"
    _snapshot(pristine, mutated_reference_dir)
    _mutate_selected_line(mutated_reference_dir, ("lines.txt",))
    mutated_reference = _observe(mutated_reference_dir, direct(mutated_reference_dir), None)
    _mutate_selected_line(directory, ("lines.txt",))
    changed = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                          timeout_s=timeout_s)
    changed_report = changed.report or adapter.parse_report(changed.stdout)
    changed_observation = _observe(directory, changed, changed_report)
    record("content_deoptimises",
           not changed_report.reused and _semantic(
               oracle.observation_record(changed_observation))
           == _semantic(oracle.observation_record(mutated_reference)),
           "a content change deoptimises and equals the mutated direct run",
           {"execution_id": changed_report.execution_id})

    directory = root / "environment"
    _snapshot(pristine, directory)
    env_mutated = dict(env)
    env_mutated["TMPDIR"] = str(root / "other-tmp")
    Path(env_mutated["TMPDIR"]).mkdir(exist_ok=True)
    env_reference = _observe(directory, _run_native(
        invoker, READ_TOKENS, cwd=directory, env=env_mutated,
        timeout_s=timeout_s), None)
    env_run = adapter.run(list(READ_TOKENS), cwd=str(directory), env=env_mutated,
                          timeout_s=timeout_s)
    env_report = env_run.report or adapter.parse_report(env_run.stdout)
    env_observation = _observe(directory, env_run, env_report)
    record("environment_misses",
           not env_report.reused and _semantic(
               oracle.observation_record(env_observation))
           == _semantic(oracle.observation_record(env_reference)),
           "an environment-identity change misses and equals the direct run",
           {"environment": _digest_env(env_mutated)})

    directory = root / "native"
    _snapshot(pristine, directory)
    native_adapter = ProductionAdapter(adapter.binary, "native")
    native = native_adapter.run(list(READ_TOKENS), cwd=str(directory), env=env,
                                timeout_s=timeout_s)
    native_report = native.report or native_adapter.parse_report(native.stdout)
    native_observation = _observe(directory, native, native_report)
    record("native_separates",
           not native_report.reused
           and _semantic(oracle.observation_record(native_observation))
           == _semantic(oracle.observation_record(reference)),
           "a native engine run with the same cache root does not reuse a controlled entry",
           {"execution_id": native_report.execution_id})

    failed = [name for name in CHECKS if not checks.get(name, {}).get("passed")]
    return {"contract": contract, "checks": checks, "failed": failed,
            "procedure": "audited-contract-reference-v2",
            "evidence_class": "audited-empirical-reference",
            "claim": "fixture and host agreement; not universal equivalence"}
