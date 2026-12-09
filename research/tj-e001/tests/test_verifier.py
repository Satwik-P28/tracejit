"""Independent verifier tests. Records are synthetic; no workload is executed."""

import copy
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.verifier import load_records, verify  # noqa: E402
from tests.helpers import POPULATION, as_dicts, make_population_records  # noqa: E402


class TestVerifier(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.records = make_population_records(n=10, trials=10, eligible_speed=5.0)
        cls.data = as_dicts(cls.records)

    def test_complete_evidence_verifies(self):
        report = verify(self.data, POPULATION)
        self.assertTrue(report.ok, report.problems)
        self.assertIsNotNone(report.evidence)
        self.assertEqual(report.evidence.trials, 10)
        self.assertEqual(report.evidence.workload_count, 200)
        self.assertGreater(report.evidence.s_net, 1.0)

    def test_missing_workload_is_incomplete(self):
        data = [item for item in self.data if item["workload_id"] != "E001-200"]
        report = verify(data, POPULATION)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing workload" in problem for problem in report.problems))

    def test_duplicate_trial_is_rejected(self):
        data = copy.deepcopy(self.data)
        data.append(copy.deepcopy(data[0]))
        report = verify(data, POPULATION)
        self.assertFalse(report.ok)
        self.assertTrue(any("duplicate" in problem for problem in report.problems))

    def test_missing_trial_is_rejected(self):
        data = [item for item in self.data
                if not (item["workload_id"] == "E001-001" and item["trial"] == 9)]
        report = verify(data, POPULATION)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing independent trial" in problem for problem in report.problems))

    def test_contract_change_is_rejected(self):
        data = copy.deepcopy(self.data)
        data[0]["contract"] = "native" if data[0]["contract"] != "native" else "compiler-runtime-v1"
        report = verify(data, POPULATION)
        self.assertFalse(report.ok)
        self.assertTrue(any("contract" in problem for problem in report.problems))

    def test_fixture_digest_change_is_rejected(self):
        data = copy.deepcopy(self.data)
        data[0]["fixture_sha256"] = "b" * 64
        report = verify(data, POPULATION)
        self.assertFalse(report.ok)
        self.assertTrue(any("fixture digest" in problem for problem in report.problems))

    def test_pilot_scope_rejects_extension_records(self):
        data = copy.deepcopy(self.data)
        data[0]["n"] = 5
        report = verify(data, POPULATION, scope="pilot", n=5)
        self.assertFalse(report.ok)

    def test_load_records_rejects_nonfinite_json(self):
        import tempfile
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
            handle.write('{"t_ns": NaN}\n')
            path = handle.name
        with self.assertRaises(Exception):
            load_records(path)
        pathlib.Path(path).unlink()


if __name__ == "__main__":
    unittest.main()
