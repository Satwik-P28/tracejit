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
from tests import helpers as H
from tests.test_regression_135 import _contract_item


def _environment():
    return {
        "status": "APPROVED",
        "kernel": "synthetic-kernel", "machine": "x86_64",
        "cpu_model": "synthetic-cpu", "cpu_count": 8,
        "filesystem": "synthetic-fs", "tmpdir_filesystem": "synthetic-tmpfs",
        "python_version": "3.12.0", "compiler": "synthetic-cc",
        "tool_versions": {"cc": "1.0"}, "binary_sha256": "1" * 64,
        "path": "/usr/bin:/bin",
    }


def _fingerprint(environment):
    return hashlib.sha256(json.dumps(
        environment, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _attempts(records):
    rows = []
    for record in records:
        for arm in ("native", "fresh", "tracejit"):
            for invocation in record[arm]:
                observation = invocation.get("observation") or {}
                rows.append({
                    "scope": "trial", "workload_id": record["workload_id"],
                    "n": record["n"], "trial": record["trial"], "arm": arm,
                    "index": invocation["index"],
                    "attempt_id": invocation.get("attempt_id"),
                    "phase": "observation", "retry": invocation.get("retry", 0),
                    "duration_ns": invocation["t_ns"], "failed": False,
                    "process_observed": True,
                    "stdout_hex": "", "stderr_hex": "",
                    "stdout_sha256": hashlib.sha256(b"").hexdigest(),
                    "stderr_sha256": hashlib.sha256(b"").hexdigest(),
                    "delivered_stdout_sha256": observation.get("stdout_sha256"),
                    "delivered_stderr_sha256": observation.get("stderr_sha256"),
                    "diagnostics_sha256": invocation.get("diagnostics_sha256"),
                    "report": (invocation.get("engine_decision") or None
                               if arm == "tracejit" else None),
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
        item["attempts"] = [{"scope": "contract-reference", "contract": contract,
                             "attempt_id": "contract:%s:synthetic" % contract,
                             "phase": "synthetic"}]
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
            record["revision"] = "1.3.4"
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
                    invocation["attempt_id"] = "trial:%s:%s:%s:%s:%s" % (
                        workload_id, n, trial, arm, invocation["index"])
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

            # A duplicated attempt identity is a contradiction.
            attempts = _attempts(records)
            attempts[1]["attempt_id"] = attempts[0]["attempt_id"]
            (root / "raw-attempts.jsonl").write_text(
                "".join(json.dumps(row, sort_keys=True) + "\n" for row in attempts))
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                with self.assertRaises(verifier.VerificationError):
                    verifier.verify_run_bundle(root, grant_path=root / "grant.json")

            # A control attempt that does not match its bytes is a contradiction.
            (root / "raw-attempts.jsonl").write_text(
                "".join(json.dumps(row, sort_keys=True) + "\n"
                        for row in _attempts(records)))
            broken = copy.deepcopy(controls)
            broken[0]["attempts"][0]["stdout_hex"] = "00"
            (root / "controls.json").write_text(json.dumps(broken))
            with mock.patch.object(experiment, "load_approved_environment",
                                   return_value=environment), \
                    mock.patch.object(grants, "reviewed_artifacts",
                                      return_value=artifacts), \
                    mock.patch.object(grants, "load_grant", return_value=grant):
                with self.assertRaises(verifier.VerificationError):
                    verifier.verify_run_bundle(root, grant_path=root / "grant.json")


if __name__ == "__main__":
    unittest.main()
