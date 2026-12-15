"""Revision 1.3.9: exercise the actual contract-reference producer."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from harness import contract_reference, evidence
from harness.adapter import EngineReport, ProcessResult
from harness.verifier import _reconcile_attempts, _verify_contract_reference


def _report_bytes(reused=False):
    return json.dumps({
        "kind": "Reused" if reused else "Executed",
        "cache_decision": {"decision": "Reused" if reused else "Executed",
                           "reason": "synthetic"},
        "classification": "Guarded", "eligible_for_reuse": True,
        "stdout_bytes": list(b"same\n"), "stderr_bytes": [], "exit_code": 0,
        "execution_id": "synthetic-execution",
    }, sort_keys=True).encode()


class FakeInvoker:
    def run(self, argv, *, cwd, env, timeout_s):
        return ProcessResult(stdout=b"same\n", stderr=b"", exit_status=0,
                             duration_ns=1, diagnostics=b"")


class FakeNativeAdapter:
    def __init__(self, binary, contract):
        self.binary = binary
        self.contract = contract

    def run(self, tokens, *, cwd, env, timeout_s):
        report = EngineReport(kind="Executed", cache_decision="Executed",
                              decision_reason="synthetic", classification="Guarded",
                              eligible_for_reuse=True, stdout=b"same\n",
                              stderr=b"", exit_code=0, runtime_ns=1,
                              baseline_runtime_ns=1, contract=self.contract)
        return ProcessResult(stdout=_report_bytes(), stderr=b"",
                             exit_status=0, duration_ns=1, report=report)


class FakeControlledAdapter(FakeNativeAdapter):
    def __init__(self):
        self.binary = "synthetic-tracejit"
        self.calls = 0

    def run(self, tokens, *, cwd, env, timeout_s):
        self.calls += 1
        reused = self.calls == 2
        report = EngineReport(
            kind="Reused" if reused else "Executed",
            cache_decision="Reused" if reused else "Executed",
            decision_reason="synthetic",
            classification="Guarded", eligible_for_reuse=True,
            stdout=b"same\n", stderr=b"", exit_code=0, runtime_ns=1,
            baseline_runtime_ns=1, contract="allocator-entropy-v1")
        return ProcessResult(stdout=_report_bytes(reused), stderr=b"",
                             exit_status=0, duration_ns=1, report=report)


class TestContractReferenceProducer(unittest.TestCase):
    def test_actual_producer_completes_all_five_checks(self):
        attempts = []
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            blobs = evidence.BlobStore(root / "blobs")
            with mock.patch.object(contract_reference, "ProductionAdapter",
                                   FakeNativeAdapter):
                pin = {"binary_sha256": "0" * 64,
                       "runtime_identity_sha256": "1" * 64}
                result = contract_reference.evaluate(
                    "allocator-entropy-v1", invoker=FakeInvoker(),
                    adapter=FakeControlledAdapter(), work_root=root / "work",
                    base_env={"PATH": "/bin"}, timeout_s=1,
                    blob_store=blobs, attempt_sink=attempts.append,
                    environment=pin)
            self.assertEqual(result["failed"], [])
            # The registered procedure is ``audited-direct-repeat-v1`` with two
            # independent direct executions per transition. Each transition
            # retains the second direct reference beside the first.
            self.assertEqual(result["procedure"], "audited-direct-repeat-v1")
            self.assertEqual(result["repeats"], 2)
            for check in result["checks"].values():
                evidence_block = check["evidence"]
                self.assertEqual(evidence_block["reference_repeats"], 2)
                self.assertEqual(len(evidence_block["reference_repeat"]), 1)
                repeat = evidence_block["reference_repeat"][0]
                self.assertFalse(repeat["reused"])
                self.assertEqual(repeat["prestate_sha256"],
                                 evidence_block["reference"]["prestate_sha256"])
            self.assertEqual(len(attempts), 10)
            self.assertEqual(len({item["attempt_id"] for item in attempts}), 10)
            self.assertEqual({item["reference_study"] for item in attempts},
                             {"allocator-entropy-v1"})
            native = [item for item in attempts
                      if item["check"] == "native_separates"]
            self.assertEqual({item["invoked_contract"] for item in native},
                             {"native"})
            problems = []
            _verify_contract_reference(
                result, "allocator-entropy-v1", problems, blobs,
                expected_binary_sha256=pin["binary_sha256"],
                expected_runtime_identity_sha256=pin["runtime_identity_sha256"])
            self.assertEqual(problems, [])
            problems = _reconcile_attempts(
                [], attempts, [], {"status": "complete", "aborted": False,
                                   "trials": 0}, [],
                contract_references={"allocator-entropy-v1": result})
            self.assertEqual(problems, [])


if __name__ == "__main__":
    unittest.main()
