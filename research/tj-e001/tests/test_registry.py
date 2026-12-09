"""Coverage and contract tests for the registered population."""

import copy
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.model import TrialRecord  # noqa: E402
from harness.registry import Population, RegistryError  # noqa: E402
from tests.helpers import ENVIRONMENT, POPULATION, invocation, observation  # noqa: E402


def make_trial(spec_id, trial=0, n=10):
    """A valid paired trial; the shared helper mislabels the arm environment."""
    reference = observation()
    native = tuple(invocation(spec_id, "native", n, trial, i, 100) for i in range(n))
    fresh = tuple(invocation(spec_id, "fresh", n, trial, i, 100) for i in range(n))
    tracejit = tuple(
        invocation(spec_id, "tracejit", n, trial, i, 100,
                   outcome="conservative_refusal", reused=False, eligible=False,
                   reference=reference)
        for i in range(n))
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n, trial=trial,
        fixture_sha256=POPULATION.fixture_digest(spec_id), environment_sha256=ENVIRONMENT,
        native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
        native=native, fresh=fresh, tracejit=tracejit,
        arm_order=("fresh", "native", "tracejit"),
        native_environment_sha256="b" * 64,
        controlled_environment_sha256="c" * 64)


def pilot_records(n=5, trials=10):
    records = []
    for spec_id in POPULATION.pilot_ids:
        for trial in range(trials):
            records.append(make_trial(spec_id, trial=trial, n=n))
    return records


class TestPopulation(unittest.TestCase):
    def test_population_shape(self):
        self.assertEqual(len(POPULATION.ids), 200)
        self.assertEqual(len(POPULATION.pilot_ids), 20)
        self.assertEqual(len(POPULATION.extension_ids), 180)

    def test_fixture_digest_is_stable(self):
        self.assertEqual(POPULATION.fixture_digest("E001-001"),
                         POPULATION.fixture_digest("E001-001"))
        self.assertNotEqual(POPULATION.fixture_digest("E001-001"),
                            POPULATION.fixture_digest("E001-004"))

    def test_unknown_contract_is_rejected(self):
        data = copy.deepcopy(POPULATION.data)
        data["specs"][0]["contract"] = "made-up"
        with self.assertRaises(RegistryError):
            Population(data, None)

    def test_duplicate_specification_id_is_rejected(self):
        data = copy.deepcopy(POPULATION.data)
        data["specs"][1]["id"] = data["specs"][0]["id"]
        with self.assertRaises(RegistryError):
            Population(data, None)

    def test_malformed_pilot_block_is_rejected(self):
        data = copy.deepcopy(POPULATION.data)
        data["specs"][0]["pilot"] = False
        with self.assertRaises(RegistryError):
            Population(data, None)

    def test_wrong_family_count_is_rejected(self):
        data = copy.deepcopy(POPULATION.data)
        data["specs"][0]["family"] = "unregistered-family"
        with self.assertRaises(RegistryError):
            Population(data, None)


class TestCoverage(unittest.TestCase):
    def test_complete_pilot_coverage(self):
        report = POPULATION.coverage(pilot_records(), scope="pilot", n=5)
        self.assertTrue(report.complete, report.problems)
        self.assertEqual(report.trial_count, 10)
        self.assertEqual(report.missing_ids, ())

    def test_missing_workload_is_incomplete(self):
        records = [r for r in pilot_records() if r.workload_id != POPULATION.pilot_ids[-1]]
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertIn(POPULATION.pilot_ids[-1], report.missing_ids)

    def test_missing_trial_is_incomplete(self):
        records = pilot_records()
        dropped = next(r for r in records if r.trial == 3)
        records.remove(dropped)
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertIn("%s:n=5:t=3" % dropped.workload_id, report.missing_coordinates)

    def test_duplicate_trial_is_rejected(self):
        records = pilot_records()
        records.append(records[0])
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertTrue(report.duplicate_coordinates)

    def test_extension_workload_in_pilot_scope_is_unregistered(self):
        records = pilot_records() + [make_trial(POPULATION.extension_ids[0], n=5)]
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertTrue(report.unregistered_ids)

    def test_changed_registered_contract_is_a_mismatch(self):
        records = pilot_records()
        original = records[0]
        wrong = original.to_dict()
        wrong["contract"] = "allocator-entropy-v1"
        for arm in ("native", "fresh", "tracejit"):
            for invocation in wrong[arm]:
                invocation["contract"] = "allocator-entropy-v1"
        records[0] = TrialRecord.from_dict(wrong)
        report = POPULATION.coverage(records, scope="pilot", n=5)
        self.assertFalse(report.complete)
        self.assertIn(original.workload_id, report.contract_mismatches)


if __name__ == "__main__":
    unittest.main()
