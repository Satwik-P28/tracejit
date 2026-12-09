"""Evidence-derived decision tests, all through the verifier path."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    ECONOMICALLY_NEGATIVE,
    INCOMPLETE,
    MARGINAL,
    PILOT_PASS,
    PILOT_STOP,
    SUPPORTS_FURTHER_RESEARCH,
    VIABLE_GUARD_INSUFFICIENT,
    DecisionError,
    Evidence,
    decide,
)
from harness.verifier import verify  # noqa: E402
from harness.model import TrialRecord  # noqa: E402
from tests.helpers import (  # noqa: E402
    ENVIRONMENT,
    POPULATION,
    as_dicts,
    controls,
    host_stability,
    invocation,
    observation,
)


def make_trial(spec_id, trial=0, n=10, *, baseline_ns=1_000_000, speed=1.0,
               eligible=None):
    """A valid paired trial; the shared helper mislabels the arm environment."""
    if eligible is None:
        eligible = speed > 1.0
    baseline_each = max(1, baseline_ns // n)
    controlled_each = max(1, int(baseline_ns / speed) // n)
    outcome = "verified_reuse" if eligible else "conservative_refusal"
    reference = observation()
    native = tuple(invocation(spec_id, "native", n, trial, i, baseline_each)
                   for i in range(n))
    fresh = tuple(invocation(spec_id, "fresh", n, trial, i, baseline_each)
                  for i in range(n))
    tracejit = tuple(
        invocation(spec_id, "tracejit", n, trial, i, controlled_each,
                   outcome=outcome, reused=(outcome == "verified_reuse"),
                   eligible=eligible, reference=reference)
        for i in range(n))
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n, trial=trial,
        fixture_sha256=POPULATION.fixture_digest(spec_id), environment_sha256=ENVIRONMENT,
        native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
        native=native, fresh=fresh, tracejit=tracejit,
        arm_order=("fresh", "native", "tracejit"),
        native_environment_sha256="b" * 64,
        controlled_environment_sha256="c" * 64)


def uniform(speed, *, n=10, baseline_ns=1100, eligible=None, workload_ids=None):
    ids = tuple(workload_ids or POPULATION.ids)
    eligible = (speed > 1.0) if eligible is None else eligible
    return [make_trial(sid, trial=trial, n=n, baseline_ns=baseline_ns,
                       speed=speed, eligible=eligible)
            for sid in ids for trial in range(10)]


def verified(records, *, scope="full", n=10, control_rows=None, host=None):
    return verify(
        as_dicts(records), POPULATION, scope=scope, n=n,
        controls=control_rows if control_rows is not None else controls(),
        host_stability=host if host is not None else host_stability(),
    )


class TestStates(unittest.TestCase):
    def test_supports_further_research_at_the_inclusive_threshold(self):
        report = verified(uniform(1.05, n=10, baseline_ns=110))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.evidence.s_net_lower, 1.1)
        self.assertEqual(report.evidence.s_net, 1.1)
        self.assertEqual(report.decision.state, SUPPORTS_FURTHER_RESEARCH)

    def test_zero_guard_cost_gives_one_and_guard_headroom_insufficient(self):
        rows = as_dicts(uniform(1.1))
        for record in rows:
            for invocation in record["tracejit"]:
                invocation["guard_cost_ns"] = 0
                invocation["components_ns"]["guard_validation"] = 0
        report = verify(rows, POPULATION, scope="full", n=10,
                        controls=controls(), host_stability=host_stability())
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.evidence.smax_guard, 1.0)
        self.assertEqual(report.decision.state, VIABLE_GUARD_INSUFFICIENT)

    def test_correctness_failure_dominates(self):
        rows = as_dicts(uniform(1.1))
        row = next(item for item in rows if item["workload_id"] == "E001-007")
        invocation = row["tracejit"][0]
        invocation["outcome"] = "incorrect_hit"
        invocation["reused"] = True
        invocation["eligible"] = True
        invocation["engine_decision"] = {
            "kind": "reused", "cache_decision": "Reused",
            "decision_reason": "synthetic", "classification": "PROVEN",
            "eligible_for_reuse": True,
        }
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout_sha256 differs"]
        invocation["observation"] = observation(stdout=b"wrong\n")
        report = verify(rows, POPULATION, scope="full", n=10,
                        controls=controls(), host_stability=host_stability())
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn("E001-007", report.decision.reason)

    def test_pilot_stop_on_failed_control(self):
        report = verified(uniform(1.1), control_rows=controls(pass_all=False))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, PILOT_STOP)

    def test_negative_when_the_upper_bound_is_below_one(self):
        report = verified(uniform(0.8, baseline_ns=800))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, ECONOMICALLY_NEGATIVE)

    def test_marginal_interval(self):
        report = verified(uniform(1.02, baseline_ns=1020))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, MARGINAL)

    def test_incomplete_without_control_and_host_evidence(self):
        report = verify(as_dicts(uniform(1.1)), POPULATION, scope="full", n=10)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, INCOMPLETE)

    def test_missing_workload_is_incomplete_not_usable(self):
        rows = as_dicts(uniform(1.1))
        rows = [item for item in rows if item["workload_id"] != "E001-200"]
        report = verify(rows, POPULATION, scope="full", n=10,
                        controls=controls(), host_stability=host_stability())
        self.assertFalse(report.ok)
        self.assertTrue(any("missing workload" in problem for problem in report.problems))


class TestPilotGate(unittest.TestCase):
    def pilot_rows(self):
        return [make_trial(sid, trial=trial, n=5, baseline_ns=1100, speed=1.0,
                           eligible=True)
                for sid in POPULATION.pilot_ids for trial in range(10)]

    def test_valid_pilot_is_separate_and_does_not_apply_economics(self):
        report = verify(as_dicts(self.pilot_rows()), POPULATION, scope="pilot", n=5,
                        controls=controls(), host_stability=host_stability())
        self.assertTrue(report.ok, report.problems)
        self.assertIsNotNone(report.pilot_evidence)
        self.assertIsNone(report.evidence)
        self.assertEqual(report.decision.state, PILOT_PASS)
        self.assertNotEqual(report.decision.state, SUPPORTS_FURTHER_RESEARCH)

    def test_failed_positive_control_stops_the_pilot(self):
        report = verify(as_dicts(self.pilot_rows()), POPULATION, scope="pilot", n=5,
                        controls=controls(pass_all=False),
                        host_stability=host_stability())
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, PILOT_STOP)

    def test_unstable_host_stops_the_pilot(self):
        report = verify(as_dicts(self.pilot_rows()), POPULATION, scope="pilot", n=5,
                        controls=controls(),
                        host_stability=host_stability(stable=False, drift=0.5))
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, PILOT_STOP)


class TestEvidenceIntegrity(unittest.TestCase):
    def test_caller_supplied_interval_is_rejected(self):
        with self.assertRaises(TypeError):
            decide(net_lower=1.2, net_upper=1.3)

    def test_evidence_cannot_be_constructed_directly(self):
        with self.assertRaises(DecisionError):
            Evidence(
                provenance="raw-records", trials=10, n=10, coverage_complete=True,
                incorrect_hits=(), unresolved=(), unusable=(), pilot_gate_failures=(),
                s_net=1.2, s_net_lower=1.15, s_net_upper=1.25, smax_guard=1.3,
                workload_count=200)

    def test_decide_rejects_anything_that_is_not_verified_evidence(self):
        with self.assertRaises(DecisionError):
            decide(1.2)

    def test_thresholds_are_constants(self):
        import harness.decision as decision
        self.assertEqual(decision.PRACTICAL_BENEFIT_THRESHOLD, 1.10)
        self.assertEqual(decision.GUARD_CEILING_THRESHOLD, 1.10)
        self.assertEqual(decision.NEGATIVE_THRESHOLD, 1.00)


if __name__ == "__main__":
    unittest.main()
