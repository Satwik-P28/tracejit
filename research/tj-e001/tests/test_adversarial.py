"""Adversarial evidence-integrity tests required by the implementation review.

Each test has the result the reviewer required. No economic workload, pilot or
full execution is performed; every record is synthetic.
"""

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import runner, verifier  # noqa: E402
from harness.accounting import AccountingError  # noqa: E402
from harness.decision import CORRECTNESS_FAILURE, Evidence, decide  # noqa: E402
from harness.model import RecordError  # noqa: E402
from harness.oracle import UNRESOLVED, Entry, Observation, compare  # noqa: E402
from harness.registry import load_population  # noqa: E402
from harness.model import TrialRecord  # noqa: E402
from tests.helpers import POPULATION, invocation, make_trial  # noqa: E402


def pilot_records(trials=10, n=5):
    return [make_trial(spec_id, trial=trial, n=n)
            for spec_id in POPULATION.pilot_ids for trial in range(trials)]


def evidence(**overrides):
    values = dict(
        provenance="raw-records", trials=10, n=10, coverage_complete=True,
        incorrect_hits=(), unresolved=(), unusable=(), pilot_gate_failures=(),
        s_net=1.2, s_net_lower=1.15, s_net_upper=1.25, smax_guard=1.3,
        workload_count=200, contract_strata_complete=True)
    values.update(overrides)
    return Evidence(**values)


class TestCoverageAdversarial(unittest.TestCase):
    def test_remove_one_expected_workload_is_incomplete_or_rejected(self):
        records = [r for r in pilot_records() if r.workload_id != POPULATION.pilot_ids[-1]]
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertIn(POPULATION.pilot_ids[-1], report.missing_ids)

    def test_duplicate_successful_workload_is_rejected(self):
        records = pilot_records()
        records.append(records[0])
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertTrue(report.duplicate_coordinates)

    def test_omit_one_independent_trial_is_incomplete(self):
        records = pilot_records()
        records.remove(records[4])
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertTrue(report.missing_coordinates)


class TestRecordAdversarial(unittest.TestCase):
    def test_change_registered_contract_is_rejected(self):
        wrong = make_trial("E001-001", n=5).to_dict()
        wrong["contract"] = "allocator-entropy-v1"
        for arm in ("native", "fresh", "tracejit"):
            for item in wrong[arm]:
                item["contract"] = "allocator-entropy-v1"
        trial = TrialRecord.from_dict(wrong)
        records = [r for r in pilot_records() if r.workload_id != "E001-001"]
        records.append(trial)
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertIn("E001-001", report.contract_mismatches)

    def test_omit_permission_metadata_on_both_sides_is_unresolved(self):
        expected = Observation(
            stdout=b"", stderr=b"", exit_status=0,
            entries={"out.txt": Entry(kind="file", content=b"x", mode=None)})
        actual = Observation(
            stdout=b"", stderr=b"", exit_status=0,
            entries={"out.txt": Entry(kind="file", content=b"x", mode=None)})
        self.assertEqual(compare(expected, actual).status, UNRESOLVED)

    def test_engine_reuse_with_failed_oracle_is_a_correctness_failure(self):
        self.assertEqual(decide(evidence(incorrect_hits=("E001-121",))).state,
                         CORRECTNESS_FAILURE)
        bad = make_trial("E001-001", eligible=True).to_dict()["tracejit"][0]
        bad["reused"] = True
        bad["oracle"] = "FAIL"
        problems = []
        verifier._check_invocation(bad, "tracejit", problems)
        self.assertTrue(any("reuse claim" in problem for problem in problems))

    def test_omit_required_fallback_observation_is_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="guard_miss", eligible=True, omit_component="fallback")
        bad = make_trial("E001-001").to_dict()["tracejit"][0]
        bad["components_ns"].pop("fallback")
        problems = []
        verifier._check_invocation(bad, "tracejit", problems)
        self.assertTrue(any("incomplete production component" in problem
                            for problem in problems))

    def test_nonfinite_timing_values_are_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, float("nan"),
                       outcome="conservative_refusal", eligible=False)
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
            handle.write('{"t_ns": Infinity}\n')
            path = handle.name
        with self.assertRaises(Exception):
            verifier.load_records(path)
        pathlib.Path(path).unlink()

    def test_caller_supplied_interval_is_rejected(self):
        with self.assertRaises(TypeError):
            decide(net_lower=1.15, net_upper=1.25)


class TestFixtureAdversarial(unittest.TestCase):
    def test_changed_fixture_contents_fail_hash_verification(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "corpus"))
        import generators
        import prepare
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            declared = {"shape": "text_lines", "params": {"seed": 3, "lines": 5}}
            entries = generators.with_parent_dirs(generators.compute_entries(declared))
            manifest = {"shapes": {"fixture": {"root": "shape-fixture", "files": entries}}}
            generators.build("text_lines", declared["params"], root / "shape-fixture")
            self.assertEqual(prepare.verify(root, manifest), [])
            target = root / "shape-fixture" / "lines.txt"
            target.write_bytes(b"changed")
            self.assertTrue(prepare.verify(root, manifest))


class TestClearanceAdversarial(unittest.TestCase):
    def setUp(self):
        self.population = load_population()
        self.saved = dict(runner.REGISTERED_CLEARANCE_TOKENS)
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        runner.register_clearance(
            "adversarial-pilot", kind="pilot", revision="1.3.0",
            workload_ids=self.population.pilot_ids, repetitions=(5,))
        self.scope = runner.ClearanceScope(
            kind="pilot", token="adversarial-pilot", revision="1.3.0",
            workload_ids=self.population.pilot_ids, repetitions=(5,))

    def tearDown(self):
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        runner.REGISTERED_CLEARANCE_TOKENS.update(self.saved)

    def test_extension_workload_under_pilot_clearance_is_denied(self):
        with self.assertRaises(runner.ClearanceError):
            runner.validate_request(self.scope, self.population.extension_ids[0], 5,
                                    self.population)

    def test_n_100_under_pilot_clearance_is_denied(self):
        with self.assertRaises(runner.ClearanceError):
            runner.validate_request(self.scope, self.population.pilot_ids[0], 100,
                                    self.population)


if __name__ == "__main__":
    unittest.main()
