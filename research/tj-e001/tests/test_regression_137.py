"""Revision 1.3.7: one complete production-shaped bundle through the real path."""

import copy
import dataclasses
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import evidence, experiment, verifier
from harness import grant as grants
from harness.environment import HOST_FINGERPRINT_FIELDS, canonical_sha256
from tests import helpers as H
from tests.test_regression_135 import _contract_item


def _environment():
    environment = {
        "status": "APPROVED",
        "kernel": "synthetic-kernel", "machine": "x86_64",
        "cpu_model": "synthetic-cpu", "cpu_count": 8,
        "filesystem": "synthetic-fs", "tmpdir_filesystem": "synthetic-tmpfs",
        "python_version": "3.12.0", "compiler": "synthetic-cc",
        "tool_versions": {"cc": "1.0"}, "binary_sha256": "1" * 64,
        "path": "/usr/bin:/bin",
        "execution_runtime_identity": H.fixture_runtime_identity(),
        "runtime_identity_algorithm": "blake3",
        "runtime_identity_sha256": H.fixture_runtime_identity_sha256(),
    }
    environment["host_fingerprint"] = canonical_sha256(
        {name: environment[name] for name in HOST_FINGERPRINT_FIELDS})
    return environment


def _fingerprint(environment):
    return hashlib.sha256(json.dumps(
        environment, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _delivered_bytes(observation):
    digest = observation.get("stdout_sha256")
    return {hashlib.sha256(b"same\n").hexdigest(): b"same\n",
            hashlib.sha256(b"different\n").hexdigest(): b"different\n",
            hashlib.sha256(b"").hexdigest(): b""}.get(digest, b"")


def _report_bytes(invocation):
    decision = invocation.get("engine_decision") or {}
    delivered = _delivered_bytes(invocation.get("observation") or {})
    payload = {
        "kind": "Reused" if decision.get("kind") == "reused" else "Executed",
        "cache_decision": {"decision": decision.get("cache_decision", "Executed"),
                           "reason": decision.get("decision_reason", "synthetic")},
        "decision_reason": decision.get("decision_reason", "synthetic"),
        "classification": decision.get("classification", "PROVEN"),
        "eligible_for_reuse": bool(decision.get("eligible_for_reuse")),
        "stdout_bytes": list(delivered), "stderr_bytes": [], "exit_code": 0,
        "execution_id": "synthetic-execution",
    }
    return json.dumps(payload, sort_keys=True).encode()


def _attempts(records):
    """Both durable attempts the producer writes: process, then observation."""
    rows = []
    # The producer retains the execution identity of every attempt. This fixture
    # must carry it too, because production verification binds the approved PATH
    # to the identity the original attempt recorded.
    identity = {"cwd": "/tmp/tj-e001-attempt",
                "environment": {"PATH": _environment()["path"]}}
    for record in records:
        for arm in ("native", "fresh", "tracejit"):
            for invocation in record[arm]:
                observation = invocation.get("observation") or {}
                report_bytes = _report_bytes(invocation) if arm == "tracejit" else b""
                attempt_id = invocation.get("attempt_id", "")
                prefix = (attempt_id[:-len(":observation")]
                          if attempt_id.endswith(":observation") else attempt_id)
                base = {
                    "scope": "trial", "workload_id": record["workload_id"],
                    "n": record["n"], "trial": record["trial"], "arm": arm,
                    "index": invocation["index"],
                    "retry": invocation.get("retry", 0),
                    "duration_ns": invocation["t_ns"], "failed": False,
                    "process_observed": True,
                    "stdout_hex": report_bytes.hex(), "stderr_hex": "",
                    "stdout_sha256": hashlib.sha256(report_bytes).hexdigest(),
                    "stderr_sha256": hashlib.sha256(b"").hexdigest(),
                    "delivered_stdout_sha256": observation.get("stdout_sha256"),
                    "delivered_stderr_sha256": observation.get("stderr_sha256"),
                    "exit_status": observation.get("exit_status", 0),
                    "prestate_sha256": invocation.get("prestate_sha256"),
                    "diagnostics_sha256": hashlib.sha256(b"").hexdigest(),
                    "diagnostics_hex": "", "identity": dict(identity),
                }
                rows.append({"attempt_id": prefix + ":process", "phase": "process",
                             "report": None, **base})
                rows.append({
                    "attempt_id": invocation.get("attempt_id"),
                    "phase": "observation",
                    "report": (invocation.get("engine_decision") or None
                               if arm == "tracejit" else None),
                    **base,
                })
    return rows


def _contracts(contracts):
    items = {}
    for contract in contracts:
        item = copy.deepcopy(_contract_item())
        item["contract"] = contract
        for check in item["checks"].values():
            for side in ("run", "reference"):
                block = check["evidence"][side]
                if block.get("contract") != "native":
                    block["contract"] = contract
                if block.get("reference_contract") != "native":
                    block["reference_contract"] = contract
            if check["evidence"].get("contract") != "native":
                check["evidence"]["contract"] = contract
            if check["evidence"].get("reference_contract") != "native":
                check["evidence"]["reference_contract"] = contract
            # The registered procedure retains two independent direct executions
            # per transition; the second one is a direct run and never reuses.
            check["evidence"]["reference_repeats"] = 2
            check["evidence"]["reference_repeat"] = [
                dict(check["evidence"]["reference"], reused=False)]
        attempts = []
        for check, count in ((name, 2) for name in
                             ("cold_guarded", "verified_reuse", "content_deoptimises",
                              "environment_misses", "native_separates")):
            for index in range(count):
                side = "run" if index == 0 else "reference"
                invoked = "native" if check == "native_separates" else contract
                execution = "engine" if side == "run" else "direct"
                report = None
                raw = b"same\n"
                if execution == "engine":
                    reused = check == "verified_reuse"
                    report = {"kind": "reused" if reused else "executed",
                              "cache_decision": "Reused" if reused else "Executed",
                              "decision_reason": "synthetic",
                              "classification": "Guarded",
                              "eligible_for_reuse": True}
                    raw = json.dumps({
                        "kind": "Reused" if report["kind"] == "reused" else "Executed",
                        "cache_decision": {"decision": report["cache_decision"],
                                           "reason": "synthetic"},
                        "classification": "Guarded", "eligible_for_reuse": True,
                        "stdout_bytes": list(b"same\n"), "stderr_bytes": [],
                        "exit_code": 0, "execution_id": "synthetic-execution",
                    }, sort_keys=True).encode()
                block = item["checks"][check]["evidence"]
                attempts.append({
                    "scope": "contract-reference", "reference_study": contract,
                    "invoked_contract": invoked, "execution": execution,
                    "attempt_id": "contract:%s:%s:%s" % (contract, check, side),
                    "check": check, "side": side, "phase": check,
                    "cwd": block["cwd"], "cache_root": block["cache_root"],
                    "engine_binary_sha256": block["engine_binary_sha256"],
                    "target_executable": block["target_executable"],
                    "runtime_identity_algorithm": block["runtime_identity_algorithm"],
                    "runtime_identity_sha256": block["runtime_identity_sha256"],
                    "diagnostics_hex": "",
                    "diagnostics_sha256": hashlib.sha256(b"").hexdigest(),
                    "process_observed": True, "stdout_hex": raw.hex(), "stderr_hex": "",
                    "stdout_sha256": hashlib.sha256(raw).hexdigest(),
                    "stderr_sha256": hashlib.sha256(b"").hexdigest(),
                    "delivered_stdout_sha256": hashlib.sha256(b"same\n").hexdigest(),
                    "delivered_stderr_sha256": hashlib.sha256(b"").hexdigest(),
                    "exit_status": 0, "report": report,
                })
        item["attempts"] = attempts
        items[contract] = item
    return items


class TestRegression137(unittest.TestCase):
    def test_complete_synthetic_bundle_is_accepted_and_contradictions_rejected(self):
        environment = _environment()
        fingerprint = _fingerprint(environment)
        grant = dataclasses.replace(
            H.make_grant(H.POPULATION.pilot_ids, test_mode=True),
            test_mode=False,
            binary_sha256=environment["binary_sha256"],
            environment_fingerprint=fingerprint)
        schedule = grants.build_schedule(grant)
        records = []
        for plan in schedule:
            workload_id, n, trial = plan.workload_id, plan.n, plan.trial
            record = dataclasses.asdict(H.make_trial(workload_id, trial, n))
            record["schema"] = 3
            record["study"] = "TJ-E001"
            record["revision"] = "1.3.27"
            record["environment_sha256"] = fingerprint
            record["native_environment_sha256"] = fingerprint
            native_contract = record["contract"] == "native"
            record["fresh_environment_sha256"] = (fingerprint if native_contract
                                                  else "2" * 64)
            record["controlled_environment_sha256"] = (fingerprint if native_contract
                                                       else "3" * 64)
            _prestate, prestate_manifest = H._control_prestate()
            prestate_digest = evidence.prestate_digest_from_manifest(prestate_manifest)
            for arm in ("native", "fresh", "tracejit"):
                arm_environment = (fingerprint if arm == "native"
                                   else (fingerprint if native_contract else "2" * 64)
                                   if arm == "fresh"
                                   else (fingerprint if native_contract else "3" * 64))
                for invocation in record[arm]:
                    invocation["environment_sha256"] = arm_environment
                    invocation["prestate_sha256"] = prestate_digest
                    invocation["reference_prestate_sha256"] = prestate_digest
                    invocation["prestate_manifest"] = prestate_manifest
                    invocation["reference_prestate_manifest"] = prestate_manifest
                    invocation["attempt_id"] = "trial:%s:%s:%s:%s:%s:observation" % (
                        workload_id, n, trial, arm, invocation["index"])
                    invocation["diagnostics_sha256"] = hashlib.sha256(b"").hexdigest()
            records.append(record)
        controls = H.controls()
        artifacts = {"commit": "a" * 40, "tree": "b" * 40, "artifacts": {}}
        header = {
            "study": "TJ-E001", "scope": "pilot", "grant_test_mode": False,
            "schedule_sha256": grant.schedule_sha256,
            "environment_fingerprint": fingerprint,
            "binary_sha256": environment["binary_sha256"],
            "expected_trials": len(schedule),
            "workload_order": list(grant.workload_order),
            "repetitions": list(grant.repetitions),
            "guard_profile_ids": list(grant.guard_profile_ids),
            "commit": artifacts["commit"], "tree": artifacts["tree"],
            "environment": environment,
            "frozen_environment": {"PATH": environment["path"]},
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "run-header.json").write_text(json.dumps(header))
            (root / "trials.jsonl").write_text(
                "".join(json.dumps(row, sort_keys=True) + "\n" for row in records))
            raw_attempts = _attempts(records)
            for control in controls:
                for attempt in control["attempts"]:
                    raw_attempts.append({"scope": "control", "control": control["kind"],
                                         **attempt})
            for contract, item in _contracts(
                    ("allocator-entropy-v1", "compiler-runtime-v1")).items():
                for attempt in item.get("attempts", ()):
                    raw_attempts.append(attempt)
            (root / "raw-attempts.jsonl").write_text(
                "".join(json.dumps(row, sort_keys=True) + "\n"
                        for row in raw_attempts))
            (root / "faults.jsonl").write_text("")
            (root / "run.json").write_text(json.dumps(
                {"status": "complete", "aborted": False, "trials": len(records)}))
            (root / "controls.json").write_text(json.dumps(controls))
            (root / "host-stability.json").write_text(json.dumps(
                {"timings_ns": [10_000_000] * (len(schedule) + 1),
                 "probe": "synthetic non-economic probe"}))
            (root / "contract-reference.json").write_text(json.dumps(
                _contracts(("allocator-entropy-v1", "compiler-runtime-v1"))))
            blobs = evidence.BlobStore(root / "blobs")
            for data in (b"", b"same\n", b"line 1\nline 2\n",
                         b"mutated-selected-line\nline 2\n", b"rebuilt\n",
                         b"mutated\n", b"original\n", b"output\n"):
                blobs.put(data)
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                report = verifier.verify_run_bundle(
                    root, grant_path=root / "grant.json")
            self.assertTrue(report.ok, report.problems)
            self.assertTrue(report.coverage_complete)
            self.assertEqual(report.decision.state, "PILOT PASS")

            def rewrite_attempts(rows):
                (root / "raw-attempts.jsonl").write_text(
                    "".join(json.dumps(row, sort_keys=True) + "\n" for row in rows))

            # A duplicated attempt identity is a contradiction.
            attempts = copy.deepcopy(raw_attempts)
            attempts[1]["attempt_id"] = attempts[0]["attempt_id"]
            rewrite_attempts(attempts)
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                with self.assertRaisesRegex(verifier.VerificationError,
                                            "duplicate attempt id"):
                    verifier.verify_run_bundle(root, grant_path=root / "grant.json")

            # A control attempt that does not match its bytes is a contradiction.
            rewrite_attempts(copy.deepcopy(raw_attempts))
            broken = copy.deepcopy(controls)
            broken[0]["attempts"][0]["stdout_hex"] = "00"
            (root / "controls.json").write_text(json.dumps(broken))
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                with self.assertRaisesRegex(verifier.VerificationError,
                                            "does not match its bytes"):
                    verifier.verify_run_bundle(root, grant_path=root / "grant.json")

            # Remove one contract-reference attempt and keep the rest intact.
            (root / "controls.json").write_text(json.dumps(controls))
            attempts = copy.deepcopy(raw_attempts)
            attempts = [row for row in attempts
                        if row.get("attempt_id") != "contract:allocator-entropy-v1:verified_reuse:run"]
            rewrite_attempts(attempts)
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                with self.assertRaisesRegex(verifier.VerificationError,
                                            "attempts are not exact"):
                    verifier.verify_run_bundle(root, grant_path=root / "grant.json")


if __name__ == "__main__":
    unittest.main()
