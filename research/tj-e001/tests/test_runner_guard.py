"""Tests for the frozen schedule and the runner-owned sandbox. No workload runs."""

import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import oracle, runner  # noqa: E402
from harness.runner import InvalidSchedule, Sandbox, plan  # noqa: E402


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

    def test_every_arm_is_permuted_across_trials(self):
        schedules = plan(["E001-001"], (5,))
        orders = {entry.arms for entry in schedules}
        self.assertTrue(orders)
        for order in orders:
            self.assertEqual(sorted(order), ["fresh", "native", "tracejit"])
        self.assertGreater(len(orders), 1)

    def test_trial_counts_are_frozen(self):
        schedule = plan(["E001-001", "E001-002"], (5,), guard_profile_ids=["E001-002"])
        self.assertEqual(sum(1 for e in schedule if e.workload_id == "E001-001"),
                         runner.TRIALS)
        self.assertEqual(sum(1 for e in schedule if e.workload_id == "E001-002"),
                         runner.GUARD_PROFILE_TRIALS)

    def test_rejects_unregistered_repetition_count(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001"], (3,))

    def test_rejects_duplicate_workload(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001", "E001-001"], (5,))

    def test_rejects_guard_profile_outside_the_schedule(self):
        with self.assertRaises(InvalidSchedule):
            plan(["E001-001"], (5,), guard_profile_ids=["E001-002"])


class TestSandbox(unittest.TestCase):
    def test_restore_reproduces_the_registered_prestate_after_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            pristine = root / "pristine"
            pristine.mkdir()
            (pristine / "input.txt").write_text("registered\n")
            (pristine / "build").mkdir()
            (pristine / "build" / "out.bin").write_bytes(b"out")
            sandbox = Sandbox(root / "sandbox")
            baseline = oracle.prestate_digest(oracle.capture_tree(pristine))

            first = sandbox.restore(pristine, "E001-031", 0, "tracejit", 0)
            (first / "input.txt").write_text("mutated by the first invocation\n")
            (first / "output.txt").write_text("created\n")
            self.assertNotEqual(baseline, oracle.prestate_digest(oracle.capture_tree(first)))

            second = sandbox.restore(pristine, "E001-031", 0, "tracejit", 1)
            self.assertEqual(baseline, oracle.prestate_digest(oracle.capture_tree(second)))
            self.assertFalse((second / "output.txt").exists())

    def test_cache_root_is_fresh_per_call_and_survives_between_restores(self):
        with tempfile.TemporaryDirectory() as tmp:
            sandbox = Sandbox(pathlib.Path(tmp) / "sandbox")
            cache = sandbox.cache_root("E001-001", 0, "tracejit")
            (cache / "record.db").write_bytes(b"cache")
            self.assertTrue((cache / "record.db").exists())
            again = sandbox.cache_root("E001-001", 0, "tracejit")
            self.assertFalse((again / "record.db").exists())
            sandbox.close_trial("E001-001", 0)
            self.assertFalse(cache.exists())


if __name__ == "__main__":
    unittest.main()
