"""Coverage and contract tests for the registered population."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.registry import Population, RegistryError, load_population  # noqa: E402
from tests.helpers import POPULATION, make_trial  # noqa: E402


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
        import copy
        data = copy.deepcopy(POPULATION.data)
        data["specs"][0]["contract"] = "made-up"
        with self.assertRaises(RegistryError):
            Population(data, None)


class TestCoverage(unittest.TestCase):
    def test_complete_pilot_coverage(self):
        report = POPULATION.coverage(pilot_records(), scope="pilot", n=5)
        self.assertTrue(report.complete)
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


if __name__ == "__main__":
    unittest.main()
