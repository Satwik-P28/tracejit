"""Evidence-derived decision tests."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    ECONOMICALLY_NEGATIVE,
    INCOMPLETE,
    MARGINAL,
    PILOT_STOP,
    SUPPORTS_FURTHER_RESEARCH,
    VIABLE_GUARD_INSUFFICIENT,
    DecisionError,
    Evidence,
    decide,
)


def evidence(**overrides):
    values = dict(
        provenance="raw-records",
        trials=10,
        n=10,
        coverage_complete=True,
        incorrect_hits=(),
        unresolved=(),
        unusable=(),
        pilot_gate_failures=(),
        s_net=1.2,
        s_net_lower=1.15,
        s_net_upper=1.25,
        smax_guard=1.3,
        workload_count=200,
        contract_strata_complete=True,
    )
    values.update(overrides)
    return Evidence(**values)


class TestStates(unittest.TestCase):
    def test_correctness_failure_dominates(self):
        result = decide(evidence(incorrect_hits=("E001-007",)))
        self.assertEqual(result.state, CORRECTNESS_FAILURE)

    def test_incomplete_on_unresolved_oracle(self):
        self.assertEqual(decide(evidence(unresolved=("E001-009",))).state, INCOMPLETE)

    def test_incomplete_on_incomplete_coverage(self):
        self.assertEqual(decide(evidence(coverage_complete=False)).state, INCOMPLETE)

    def test_incomplete_on_incomplete_contract_stratum(self):
        self.assertEqual(decide(evidence(contract_strata_complete=False)).state, INCOMPLETE)

    def test_pilot_stop_on_frozen_gate(self):
        result = decide(evidence(pilot_gate_failures=("positive reuse control failed",)))
        self.assertEqual(result.state, PILOT_STOP)

    def test_negative_when_the_upper_bound_is_below_one(self):
        result = decide(evidence(s_net=0.8, s_net_lower=0.7, s_net_upper=0.95))
        self.assertEqual(result.state, ECONOMICALLY_NEGATIVE)

    def test_marginal_interval(self):
        result = decide(evidence(s_net=1.02, s_net_lower=1.00, s_net_upper=1.05))
        self.assertEqual(result.state, MARGINAL)

    def test_viable_but_guard_headroom_insufficient(self):
        result = decide(evidence(smax_guard=1.05))
        self.assertEqual(result.state, VIABLE_GUARD_INSUFFICIENT)

    def test_supports_further_research(self):
        self.assertEqual(decide(evidence()).state, SUPPORTS_FURTHER_RESEARCH)

    def test_supports_requires_measured_guard_ceiling(self):
        result = decide(evidence(smax_guard=None, s_net=1.2, s_net_lower=1.2, s_net_upper=1.2))
        self.assertEqual(result.state, INCOMPLETE)

    def test_thresholds_are_constants(self):
        import harness.decision as decision
        self.assertEqual(decision.PRACTICAL_BENEFIT_THRESHOLD, 1.10)
        self.assertEqual(decision.GUARD_CEILING_THRESHOLD, 1.10)
        self.assertEqual(decision.NEGATIVE_THRESHOLD, 1.00)


class TestEvidenceIntegrity(unittest.TestCase):
    def test_caller_supplied_interval_is_rejected(self):
        with self.assertRaises(TypeError):
            decide(net_lower=1.2, net_upper=1.3)

    def test_hand_built_evidence_with_wrong_provenance_is_rejected(self):
        with self.assertRaises(DecisionError):
            evidence(provenance="caller")

    def test_evidence_needs_ten_trials(self):
        with self.assertRaises(DecisionError):
            evidence(trials=9)

    def test_point_estimate_must_be_inside_the_interval(self):
        with self.assertRaises(DecisionError):
            evidence(s_net=1.4, s_net_lower=1.0, s_net_upper=1.1)

    def test_full_population_is_required(self):
        with self.assertRaises(DecisionError):
            evidence(workload_count=20)


if __name__ == "__main__":
    unittest.main()
