"""Synthetic-record tests for the seven-state TJ-E001 decision rule."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import decision  # noqa: E402
from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    ECONOMICALLY_NEGATIVE,
    INCOMPLETE,
    MARGINAL,
    PILOT_STOP,
    SUPPORTS_FURTHER_RESEARCH,
    VIABLE_GUARD_INSUFFICIENT,
    decide,
)


class TestStates(unittest.TestCase):
    def test_correctness_failure_dominates(self):
        result = decide(
            incorrect_hits=["E001-007"],
            net_lower=5.0,
            net_upper=6.0,
            smax_guard=3.0,
        )
        self.assertEqual(result.state, CORRECTNESS_FAILURE)

    def test_incomplete_on_unresolved_oracle(self):
        result = decide(unresolved_oracle=["E001-009"], net_lower=2.0, net_upper=2.1)
        self.assertEqual(result.state, INCOMPLETE)

    def test_incomplete_on_incomplete_coverage(self):
        result = decide(coverage_complete=False, net_lower=2.0, net_upper=2.1)
        self.assertEqual(result.state, INCOMPLETE)

    def test_incomplete_without_interval(self):
        self.assertEqual(decide().state, INCOMPLETE)

    def test_pilot_stop_on_frozen_gate(self):
        result = decide(
            pilot_gate_failures=["positive reuse control failed"],
            net_lower=1.5,
            net_upper=1.7,
            smax_guard=2.0,
        )
        self.assertEqual(result.state, PILOT_STOP)

    def test_negative_when_the_upper_bound_is_below_one(self):
        result = decide(net_lower=0.70, net_upper=0.95, smax_guard=2.0)
        self.assertEqual(result.state, ECONOMICALLY_NEGATIVE)

    def test_marginal_interval(self):
        result = decide(net_lower=1.00, net_upper=1.05, smax_guard=2.0)
        self.assertEqual(result.state, MARGINAL)

    def test_viable_but_guard_headroom_insufficient(self):
        result = decide(net_lower=1.20, net_upper=1.40, smax_guard=1.05)
        self.assertEqual(result.state, VIABLE_GUARD_INSUFFICIENT)

    def test_supports_further_research(self):
        result = decide(net_lower=1.20, net_upper=1.40, smax_guard=1.30)
        self.assertEqual(result.state, SUPPORTS_FURTHER_RESEARCH)

    def test_supports_requires_measured_guard_ceiling(self):
        result = decide(net_lower=1.20, net_upper=1.40, smax_guard=None)
        self.assertEqual(result.state, INCOMPLETE)

    def test_thresholds_are_constants(self):
        self.assertEqual(decision.PRACTICAL_BENEFIT_THRESHOLD, 1.10)
        self.assertEqual(decision.GUARD_CEILING_THRESHOLD, 1.10)
        self.assertEqual(decision.NEGATIVE_THRESHOLD, 1.00)


if __name__ == "__main__":
    unittest.main()
