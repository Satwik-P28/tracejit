"""Independent verifier tests for revision 1.3.1.

Records are synthetic; no workload, pilot or full run is executed.

The record builder is local because the shared helper currently gives every arm
a different environment digest while ``TrialRecord.environment_sha256`` is a
single trial-level value, which the model rejects. The local builder keeps the
invocation environment at the trial value and records the arm-specific digests
where the model stores them.
"""

import copy
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    INCOMPLETE,
    PILOT_PASS,
)
from harness.model import (  # noqa: E402
    UNRESOLVED_SHA,
    TrialRecord,
)
from harness.verifier import load_records, verify  # noqa: E402
from tests import helpers as H  # noqa: E402
from tests.helpers import POPULATION, controls, host_stability  # noqa: E402

ENVIRONMENT = H.ENVIRONMENT
NATIVE_ENVIRONMENT = H.NATIVE_ENVIRONMENT
CONTROLLED_ENVIRONMENT = H.CONTROLLED_ENVIRONMENT


def make_trial(spec_id: str, trial: int = 0, n: int = 10, *,
               baseline_ns: int = 1_000_000, speed: float = 1.0,
               eligible=None, outcome=None, omit_component=None,
               setup_ns: int = 0, tracejit=None, native=None) -> TrialRecord:
    if eligible is None:
        eligible = speed > 1.0
    baseline_each = max(1, baseline_ns // n)
    controlled_each = max(1, int(baseline_ns / speed) // n)
    if outcome is None:
        outcome = "verified_reuse" if eligible else "conservative_refusal"
    reference = H.observation()
    native = native or tuple(
        H.invocation(spec_id, "native", n, trial, index, baseline_each,
                     environment=NATIVE_ENVIRONMENT)
        for index in range(n))
    fresh = tuple(
        H.invocation(spec_id, "fresh", n, trial, index, baseline_each,
                     environment=H._fresh_environment(spec_id))
        for index in range(n))
    if tracejit is None:
        tracejit = tuple(
            H.invocation(spec_id, "tracejit", n, trial, index, controlled_each,
                         outcome=outcome, reused=(outcome == "verified_reuse"),
                         eligible=eligible, omit_component=omit_component,
                         reference=reference,
                         environment=H._arm_environment(spec_id))
            for index in range(n))
    from harness.runner import arm_order
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n,
        trial=trial, fixture_sha256=H._DIGESTS[spec_id],
        environment_sha256=ENVIRONMENT,
        native_setup_ns=setup_ns, tracejit_setup_ns=setup_ns,
        fresh_setup_ns=setup_ns, native=native, fresh=fresh, tracejit=tracejit,
        arm_order=arm_order(spec_id, n, trial),
        native_environment_sha256=NATIVE_ENVIRONMENT,
        fresh_environment_sha256=H._fresh_environment(spec_id),
        controlled_environment_sha256=H._arm_environment(spec_id),
        fresh_procedure=("direct-subprocess" if POPULATION.contract_of(spec_id) == "native"
                         else "audited-direct-repeat-v1"))


def population_records(*, n=10, trials=10, eligible_speed=5.0):
    records = []
    eligible = set(POPULATION.pilot_ids)
    for spec_id in POPULATION.ids:
        speed = eligible_speed if spec_id in eligible else 1.0
        for trial in range(trials):
            records.append(make_trial(spec_id, trial=trial, n=n, speed=speed,
                                      eligible=spec_id in eligible))
    return records


def as_dicts(records):
    return [record.to_dict() for record in records]


class TestFullStudyVerifier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = population_records(n=10, trials=10, eligible_speed=5.0)
        cls.data = as_dicts(cls.records)

    def verify(self, data=None, **kwargs):
        return verify(data if data is not None else self.data, POPULATION,
                      controls=controls(), host_stability=host_stability(),
                      expected_environment=ENVIRONMENT, **kwargs)

    def test_complete_per_n_measurement_is_not_a_full_decision(self):
        data = as_dicts(population_records(n=5, trials=10, eligible_speed=5.0))
        report = self.verify(data, n=5)
        self.assertTrue(report.ok, report.problems)
        self.assertIsNone(report.evidence)
        self.assertIsNone(report.decision)
        self.assertIsNotNone(report.totals.get("s_net"))

    def test_complete_evidence_verifies_with_a_decision(self):
        report = self.verify()
        self.assertTrue(report.ok, report.problems)
        self.assertIsNotNone(report.evidence)
        self.assertIsNotNone(report.decision)
        self.assertEqual(report.evidence.trials, 10)
        self.assertEqual(report.evidence.workload_count, 200)
        self.assertNotIn(report.decision.state, (INCOMPLETE, CORRECTNESS_FAILURE))
        self.assertGreater(report.evidence.s_net, 1.0)
        self.assertEqual(report.evidence.pilot_gate_failures, ())

    def test_missing_workload_is_incomplete(self):
        data = [item for item in self.data if item["workload_id"] != "E001-200"]
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing workload" in problem for problem in report.problems))

    def test_duplicate_trial_is_rejected(self):
        data = copy.deepcopy(self.data)
        data.append(copy.deepcopy(data[0]))
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("duplicate" in problem for problem in report.problems))

    def test_missing_trial_is_rejected(self):
        data = [item for item in self.data
                if not (item["workload_id"] == "E001-001" and item["trial"] == 9)]
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing independent trial" in problem
                            for problem in report.problems))

    def test_contract_change_is_rejected(self):
        data = copy.deepcopy(self.data)
        item = next(record for record in data if record["workload_id"] == "E001-001")
        item["contract"] = "native" if item["contract"] != "native" else "compiler-runtime-v1"
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("contract" in problem for problem in report.problems))

    def test_fixture_digest_change_is_rejected(self):
        data = copy.deepcopy(self.data)
        data[0]["fixture_sha256"] = "b" * 64
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("fixture digest" in problem for problem in report.problems))

    def test_changed_observation_with_claimed_pass_is_a_contradiction(self):
        data = copy.deepcopy(self.data)
        item = next(record for record in data if record["workload_id"] == "E001-001")
        item["tracejit"][0]["observation"]["stdout_sha256"] = "b" * 64
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("contradicts the recomputed" in problem
                            for problem in report.problems))

    def test_recomputed_incorrect_hit_is_a_correctness_failure(self):
        data = [record for record in self.data if record["workload_id"] != "E001-001"]
        for trial in range(10):
            record = make_trial("E001-001", trial=trial, n=10, eligible=True).to_dict()
            for invocation in record["tracejit"]:
                invocation["outcome"] = "incorrect_hit"
                invocation["reused"] = True
                invocation["eligible"] = True
                invocation["oracle"] = "FAIL"
                invocation["oracle_mismatches"] = ["stdout differs"]
                wrong = H.observation(stdout=b"different\n")
                invocation["observation"] = wrong
                invocation["observation_manifest"] = H.manifest_of(wrong)
                invocation["engine_decision"]["kind"] = "reused"
                invocation["engine_decision"]["cache_decision"] = "Reused"
                invocation["engine_decision"]["eligible_for_reuse"] = True
            data.append(record)
        report = self.verify(data)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn("E001-001", report.evidence.incorrect_hits)

    def test_unresolved_trial_is_excluded_and_makes_the_evidence_incomplete(self):
        data = [record for record in self.data
                if not (record["workload_id"] == "E001-001"
                        and record["trial"] == 0)]
        tracejit = tuple(
            H.invocation("E001-001", "tracejit", 10, 0, index, 1000,
                         outcome="harness_failure", eligible=None,
                         oracle_state="UNRESOLVED",
                         environment=H._arm_environment("E001-001"))
            for index in range(10))
        data.append(make_trial("E001-001", trial=0, n=10, eligible=True,
                               tracejit=tracejit).to_dict())
        report = self.verify(data)
        self.assertTrue(report.ok, report.problems)
        self.assertTrue(any("E001-001" in reason and "trial 0" in reason
                            for reason in report.excluded))
        self.assertEqual(report.decision.state, INCOMPLETE)
        self.assertFalse(report.coverage_complete)

    def test_record_at_another_repetition_count_is_excluded_not_skipped(self):
        data = copy.deepcopy(self.data)
        data.append(make_trial("E001-001", trial=0, n=5).to_dict())
        report = self.verify(data)
        self.assertTrue(report.ok, report.problems)
        self.assertTrue(any("outside the verified N=10 sample" in reason
                            for reason in report.excluded))

    def test_missing_controls_make_the_evidence_incomplete(self):
        report = verify(self.data, POPULATION, controls=None,
                        host_stability=host_stability(),
                        expected_environment=ENVIRONMENT)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, INCOMPLETE)
        self.assertTrue(any("control" in reason
                            for reason in report.evidence.incomplete))

    def test_unstable_host_is_a_pilot_stop(self):
        report = verify(self.data, POPULATION, controls=controls(),
                        host_stability=host_stability(stable=False, drift=0.4),
                        expected_environment=ENVIRONMENT)
        self.assertTrue(report.ok, report.problems)
        self.assertTrue(any("host stability" in reason
                            for reason in report.evidence.pilot_gate_failures))

    def test_load_records_rejects_nonfinite_json(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
            handle.write('{"t_ns": NaN}\n')
            path = handle.name
        with self.assertRaises(Exception):
            load_records(path)
        pathlib.Path(path).unlink()


class TestPilotGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = [make_trial(spec_id, trial=trial, n=5).to_dict()
                    for spec_id in POPULATION.pilot_ids for trial in range(10)]

    def verify(self, data=None):
        return verify(data if data is not None else self.data, POPULATION,
                      scope="pilot", n=5, controls=controls(),
                      host_stability=host_stability(),
                      expected_environment=ENVIRONMENT)

    def test_valid_twenty_workload_pilot_passes(self):
        report = self.verify()
        self.assertTrue(report.ok, report.problems)
        self.assertIsNotNone(report.pilot_evidence)
        self.assertEqual(report.pilot_evidence.workload_count, 20)
        self.assertEqual(report.pilot_evidence.trials, 10)
        self.assertEqual(report.decision.state, PILOT_PASS)

    def test_pilot_rejects_extension_records(self):
        data = self.data + [make_trial("E001-002", trial=0, n=5).to_dict()]
        report = self.verify(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("outside the pilot scope" in problem
                            for problem in report.problems))

    def test_pilot_incorrect_hit_is_a_correctness_failure(self):
        data = copy.deepcopy(self.data)
        item = data[0]
        for invocation in item["tracejit"]:
            invocation["outcome"] = "incorrect_hit"
            invocation["reused"] = True
            invocation["eligible"] = True
            invocation["oracle"] = "FAIL"
            invocation["oracle_mismatches"] = ["stdout differs"]
            wrong = H.observation(stdout=b"different\n")
            invocation["observation"] = wrong
            invocation["observation_manifest"] = H.manifest_of(wrong)
            invocation["engine_decision"]["kind"] = "reused"
            invocation["engine_decision"]["cache_decision"] = "Reused"
            invocation["engine_decision"]["eligible_for_reuse"] = True
        report = self.verify(data)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)


if __name__ == "__main__":
    unittest.main()
