"""Tests for the frozen schedule and the execution guard."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import runner  # noqa: E402
from harness.runner import (  # noqa: E402
    ClearanceError,
    InvalidSchedule,
    execute_workload,
    plan,
    validate_clearance,
)


class TestSchedule(unittest.TestCase):
    def test_planning_is_deterministic(self):
        first = plan(["E001-001", "E001-002"], (1, 5))
        second = plan(["E001-001", "E001-002"], (1, 5))
        self.assertEqual(first, second)

    def test_arm_order_varies_across_trials(self):
        schedule = plan(["E001-001"], (5,))
        orders = {entry.arms for entry in schedule}
        self.assertEqual(orders, {("native", "tracejit"), ("tracejit", "native")})

    def test_trial_counts_are_frozen(self):
        schedule = plan(["E001-001", "E001-002"], (5,), guard_profile_ids=["E001-002"])
        self.assertEqual(sum(1 for e in schedule if e.workload_id == "E001-001"), runner.TRIALS)
        self.assertEqual(
            sum(1 for e in schedule if e.workload_id == "E001-002"),
            runner.GUARD_PROFILE_TRIALS,
        )

    def test_rejects_unregistered_repetition_count(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001"], (3,))

    def test_rejects_guard_profile_outside_the_set(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001"], (5,), guard_profile_ids=["E001-999"])


class TestClearance(unittest.TestCase):
    def test_execution_refused_without_clearance(self):
        with self.assertRaises(ClearanceError):
            validate_clearance(None)
        with self.assertRaises(ClearanceError):
            validate_clearance("some-other-token")

    def test_registered_token_is_accepted_but_execution_still_blocked(self):
        validate_clearance(runner.REQUIRED_CLEARANCE_TOKEN)
        with self.assertRaises(NotImplementedError):
            execute_workload("E001-001", 5)


if __name__ == "__main__":
    unittest.main()
