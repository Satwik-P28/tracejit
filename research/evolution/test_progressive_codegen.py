"""Regression tests for progressive search and generated decision source."""
import tempfile
import unittest
from pathlib import Path

from tj_evolve import codegen as C, domains as D, synthesis as S
from tj_evolve.core import canonicalize, program_hash, interpret


class CodegenTests(unittest.TestCase):
    def test_effectful_canonicalization_preserves_observation_order(self):
        a = ("action", "EXAM_CHANGED_KEPT")
        b = ("action", "EXAM_CHANGED_UNKEPT")
        accept = ("action", "ACCEPT")
        # Equal branches do not make the condition observationally irrelevant.
        equal_branches = ("if", "int", a, accept, accept)
        unused_let = ("let", "bool", "unused", a, accept)
        both = ("and", a, b)
        reversed_both = ("and", b, a)
        absorb = ("and", a, ("const", "bool", False))
        self.assertNotEqual(program_hash(both), program_hash(reversed_both))
        for expression in (equal_branches, unused_let, both, reversed_both, absorb):
            def run(node):
                actions = []
                def act(name):
                    actions.append(name)
                    return 1
                result, fuel = interpret({"__act__": act}, node)
                return result, fuel, actions
            self.assertEqual(run(expression), run(canonicalize(expression)))
        self.assertEqual(canonicalize(("add", ("const", "int", 2),
                                       ("const", "int", 3))), ("const", "int", 5))

    def test_guarded_source_exact(self):
        policy = canonicalize(D.policy_guarded())
        cases = [(D.TopKCase((9, 7, 2), 1), {}), (D.TopKCase((3, 2, 1), 1), {2: 4})]
        with tempfile.TemporaryDirectory() as tmp:
            result = C.export_verified(policy, program_hash(policy), Path(tmp), cases)
            self.assertEqual(result["status"], "passed", result)
            self.assertEqual(result["checked"], 2)
            self.assertEqual(result["native_checked"], 2)
            self.assertTrue((Path(tmp) / result["rust_source"]).is_file())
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
