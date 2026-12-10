"""Integrated runner -> writer -> verifier regressions for revision 1.3.6."""

from __future__ import annotations

import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.experiment import EvidenceWriter  # noqa: E402
from harness.runner import Sandbox, TrialPlan, execute_trial  # noqa: E402
from harness.verifier import _reconcile_attempts, verify  # noqa: E402
from tests import helpers as H  # noqa: E402
from tests.test_runner_integration import (ENVIRONMENT, FakeAdapter,  # noqa: E402
                                           FakeInstrumentation, FakeInvoker,
                                           RunnerCase, build_input)


class TestIntegratedEvidencePath(RunnerCase):
    def test_bundle_accepts_a_complete_runner_bundle_then_rejects_tampering(self):
        entry = TrialPlan("E001-001", 5, 0, ("fresh", "native", "tracejit"))
        attempts = []
        faults = []
        record = execute_trial(
            entry, grant=self.grant, population=H.POPULATION,
            input_root=self.input_root, environment_pin=ENVIRONMENT,
            sandbox=self.sandbox, invoker=FakeInvoker(self.arms),
            adapter_factory=FakeAdapter,
            instrumentation=FakeInstrumentation(),
            approved_procedures={"synthetic-g1"},
            raw_sink=attempts.append, fault_sink=faults.append)
        bundle = self.root / "bundle"
        writer = EvidenceWriter(bundle, header={"study": "TJ-E001"})
        for attempt in attempts:
            writer.raw(attempt)
        writer.trial(record)
        writer.close()
        stored_attempts = [json.loads(line) for line in
                           (bundle / "raw-attempts.jsonl").read_text().splitlines()]
        status = {"status": "complete", "aborted": False, "trials": 1}
        problems = _reconcile_attempts([record.to_dict()], stored_attempts,
                                       faults, status, [entry])
        self.assertEqual(problems, [])
        duplicate = dict(stored_attempts[-1], attempt_id="duplicate")
        problems = _reconcile_attempts([record.to_dict()],
                                       stored_attempts + [duplicate],
                                       faults, status, [entry])
        self.assertTrue(any("exactly one observation attempt" in problem
                            for problem in problems))

    def test_b12_3_control_failure_is_not_admissible_for_break_even(self):
        rows = [H.make_trial(spec_id, trial=trial, n=5).to_dict()
                for spec_id in H.POPULATION.pilot_ids for trial in range(10)]
        data = H.controls(pass_all=False)
        report = verify(rows, H.POPULATION, scope="pilot", n=5,
                        controls=data, host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertFalse(report.totals.get("admissible", True))


if __name__ == "__main__":
    unittest.main()
