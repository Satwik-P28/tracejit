"""Tests for the frozen schedule and clearance scopes. No workload is executed."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import runner  # noqa: E402
from harness.registry import load_population  # noqa: E402
from harness.runner import (  # noqa: E402
    ClearanceError,
    ClearanceScope,
    InvalidSchedule,
    TrialPlan,
    plan,
    validate_request,
)


class TestSchedule(unittest.TestCase):
    def test_planning_is_deterministic(self):
        first = plan(["E001-001", "E001-002"], (1, 5))
        second = plan(["E001-001", "E001-002"], (1, 5))
        self.assertEqual(first, second)

    def test_workload_order_is_permuted_not_input_order(self):
        schedule = plan(["E001-001", "E001-002", "E001-003"], (5,))
        seen = []
        for entry in schedule:
            if entry.workload_id not in seen:
                seen.append(entry.workload_id)
        self.assertEqual(tuple(seen), runner.workload_order(
            ["E001-001", "E001-002", "E001-003"]))

    def test_arm_order_varies_across_trials(self):
        schedule = plan(["E001-001"], (5,))
        orders = {entry.arms for entry in schedule}
        self.assertEqual(orders, {("native", "tracejit"), ("tracejit", "native")})

    def test_trial_counts_are_frozen(self):
        schedule = plan(["E001-001", "E001-002"], (5,), guard_profile_ids=["E001-002"])
        self.assertEqual(sum(1 for e in schedule if e.workload_id == "E001-001"), runner.TRIALS)
        self.assertEqual(sum(1 for e in schedule if e.workload_id == "E001-002"),
                         runner.GUARD_PROFILE_TRIALS)

    def test_rejects_unregistered_repetition_count(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001"], (3,))

    def test_rejects_duplicate_workload(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001", "E001-001"], (5,))


class TestClearance(unittest.TestCase):
    def setUp(self):
        self.population = load_population()
        self.saved = dict(runner.REGISTERED_CLEARANCE_TOKENS)
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        runner.register_clearance(
            "test-pilot-token", kind="pilot", revision="1.3.0",
            workload_ids=self.population.pilot_ids, repetitions=(5,))
        self.scope = ClearanceScope(
            kind="pilot", token="test-pilot-token", revision="1.3.0",
            workload_ids=self.population.pilot_ids, repetitions=(5,))

    def tearDown(self):
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        runner.REGISTERED_CLEARANCE_TOKENS.update(self.saved)

    def test_execution_refused_without_a_registered_grant(self):
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        with self.assertRaises(ClearanceError):
            runner.validate_scope(self.scope)

    def test_unregistered_token_is_refused(self):
        scope = ClearanceScope(kind="pilot", token="other", revision="1.3.0",
                               workload_ids=self.population.pilot_ids, repetitions=(5,))
        with self.assertRaises(ClearanceError):
            runner.validate_scope(scope)

    def test_pilot_scope_runs_registered_pilot_workload(self):
        validate_request(self.scope, "E001-001", 5, self.population)

    def test_pilot_scope_denies_extension_workload(self):
        with self.assertRaises(ClearanceError):
            validate_request(self.scope, "E001-002", 5, self.population)

    def test_pilot_scope_denies_n_100(self):
        with self.assertRaises(ClearanceError):
            validate_request(self.scope, "E001-001", 100, self.population)

    def test_execute_requires_clearance_before_any_work(self):
        schedule = [TrialPlan("E001-001", 5, 0, ("native", "tracejit"))]
        runner.REGISTERED_CLEARANCE_TOKENS.clear()
        with self.assertRaises(ClearanceError):
            runner.execute_plan(schedule, scope=self.scope, population=self.population,
                                invoker=object(), sandbox=lambda *a: "/tmp",
                                environment={"fingerprint": "f"})
        self.assertEqual(runner.REGISTERED_CLEARANCE_TOKENS, {})


if __name__ == "__main__":
    unittest.main()
