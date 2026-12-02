"""Regression tests for progressive search and generated decision source."""
import tempfile
import unittest
from pathlib import Path

from tj_evolve import codegen as C, domains as D, synthesis as S
from tj_evolve.core import canonicalize, program_hash


class CodegenTests(unittest.TestCase):
    def test_guarded_source_exact(self):
        policy = canonicalize(D.policy_guarded())
        cases = [(D.TopKCase((9, 7, 2), 1), {}), (D.TopKCase((3, 2, 1), 1), {2: 4})]
        with tempfile.TemporaryDirectory() as tmp:
            result = C.export_verified(policy, program_hash(policy), Path(tmp), cases)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(result["checked"], 2)
            self.assertTrue((Path(tmp) / result["source"]).is_file())

    def test_unrecognized_action_rejected(self):
        with self.assertRaises(C.Unsupported):
            C.expression(("action", "CHECK_SUMMARY"))

    def test_evolve_can_resume_and_skip_seen(self):
        cases = [(D.TopKCase((9, 7, 2), 1), {})]
        first = S.evolve(cases, seed=17, budget=10)
        second = S.evolve(cases, seed=18, budget=10,
                          warm_start=[i.policy for i in first.archive.cells.values()],
                          seen_hashes=first.lineage)
        self.assertNotEqual(first.seed, second.seed)
        self.assertLessEqual(second.archive.best().score.key(), first.archive.best().score.key())


if __name__ == "__main__":
    unittest.main()
