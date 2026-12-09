"""Synthetic-record accounting tests. No workload is executed."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.accounting import (  # noqa: E402
    AccountingError,
    Estimate,
    bootstrap_interval,
    break_even,
    estimate,
    extrapolated_break_even,
    smax_guard,
    NOT_OBSERVED,
)
from tests.helpers import make_trial  # noqa: E402


def records(n=1, trials=10):
    rows = []
    for trial in range(trials):
        rows.append(make_trial("E001-001", trial=trial, n=n, speed=2.0, eligible=True))
        rows.append(make_trial("E001-002", trial=trial, n=n, speed=1.0, eligible=False))
    return rows


class TestEstimate(unittest.TestCase):
    def test_estimate_uses_raw_paired_records(self):
        result = estimate(records(), 1)
        self.assertTrue(result.complete)
        self.assertEqual(result.workload_count, 2)
        self.assertEqual(result.trials, 10)
        self.assertAlmostEqual(result.s_net, 2.0 / 1.5, places=9)
        self.assertLessEqual(result.s_net_lower, result.s_net)
        self.assertGreaterEqual(result.s_net_upper, result.s_net)

    def test_interval_is_deterministic(self):
        first = estimate(records(), 1)
        second = estimate(records(), 1)
        self.assertEqual(first.interval, second.interval)

    def test_missing_trial_makes_the_estimate_incomplete(self):
        rows = records()
        rows.remove(rows[0])
        result = estimate(rows, 1)
        self.assertFalse(result.complete)
        self.assertTrue(any("missing trials" in problem for problem in result.problems))

    def test_duplicate_trial_is_rejected(self):
        rows = records()
        rows.append(rows[0])
        with self.assertRaises(AccountingError):
            estimate(rows, 1)

    def test_conditional_diagnostic_does_not_control(self):
        result = estimate(records(), 1)
        self.assertAlmostEqual(result.s_cond, 2.0, places=9)
        self.assertAlmostEqual(result.p_eligible, 0.5, places=9)
        self.assertAlmostEqual(result.smax_eligible, 2.0, places=9)

    def test_bootstrap_needs_two_trials(self):
        with self.assertRaises(AccountingError):
            bootstrap_interval([1.0])

    def test_guard_ceiling_uses_measured_values_only(self):
        self.assertAlmostEqual(smax_guard(1000, 100), 1000 / 900, places=9)
        with self.assertRaises(AccountingError):
            smax_guard(1000, 1000)


class TestBreakEven(unittest.TestCase):
    def test_observed_break_even(self):
        estimates = {}
        for n in (1, 2, 5, 10, 100):
            rows = [make_trial("E001-001", trial=trial, n=n,
                               speed=0.9 if n < 10 else 1.5, eligible=n >= 10)
                    for trial in range(10)]
            estimates[n] = estimate(rows, n)
        result = break_even(estimates)
        self.assertEqual(result.status, "OBSERVED")
        self.assertEqual(result.value, 10)

    def test_not_observed_through_100(self):
        estimates = {}
        for n in (1, 2, 5, 10, 100):
            rows = [make_trial("E001-001", trial=trial, n=n, speed=0.9, eligible=False)
                    for trial in range(10)]
            estimates[n] = estimate(rows, n)
        result = break_even(estimates)
        self.assertEqual(result.status, NOT_OBSERVED)
        self.assertIsNone(result.value)

    def test_extrapolation_is_labelled_and_needs_a_justification(self):
        with self.assertRaises(AccountingError):
            extrapolated_break_even({1: (200.0, 20200.0), 100: (20000.0, 20060.0)}, "")
        result = extrapolated_break_even(
            {1: (200.0, 20200.0), 100: (20000.0, 20060.0)},
            "linear model justified by two measured prefixes")
        self.assertEqual(result.label, "EXTRAPOLATED")
        self.assertGreater(result.value, 100)


if __name__ == "__main__":
    unittest.main()
