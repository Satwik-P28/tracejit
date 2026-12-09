"""Synthetic-record accounting tests. No workload is executed."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.accounting import (  # noqa: E402
    AccountingError,
    NOT_OBSERVED,
    NOT_SUSTAINED,
    OBSERVED,
    bootstrap_interval,
    break_even,
    estimate,
    extrapolated_break_even,
    guard_ceiling,
    median,
    smax_guard,
)
from harness.model import TrialRecord  # noqa: E402
from tests.helpers import ENVIRONMENT, POPULATION, invocation, observation  # noqa: E402


def make_trial(spec_id, trial=0, n=10, *, baseline_ns=1_000_000, speed=1.0,
               eligible=None, outcome=None, omit_component=None):
    """A valid paired trial; the shared helper mislabels the arm environment."""
    if eligible is None:
        eligible = speed > 1.0
    baseline_each = max(1, baseline_ns // n)
    controlled_each = max(1, int(baseline_ns / speed) // n)
    if outcome is None:
        outcome = "verified_reuse" if eligible else "conservative_refusal"
    reference = observation()
    native = tuple(invocation(spec_id, "native", n, trial, i, baseline_each)
                   for i in range(n))
    fresh = tuple(invocation(spec_id, "fresh", n, trial, i, baseline_each)
                  for i in range(n))
    tracejit = tuple(
        invocation(spec_id, "tracejit", n, trial, i, controlled_each,
                   outcome=outcome, reused=(outcome == "verified_reuse"),
                   eligible=eligible, omit_component=omit_component,
                   reference=reference)
        for i in range(n))
    return TrialRecord(
        workload_id=spec_id, contract=POPULATION.contract_of(spec_id), n=n, trial=trial,
        fixture_sha256=POPULATION.fixture_digest(spec_id), environment_sha256=ENVIRONMENT,
        native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
        native=native, fresh=fresh, tracejit=tracejit,
        arm_order=("fresh", "native", "tracejit"),
        native_environment_sha256="b" * 64,
        controlled_environment_sha256="c" * 64)

ALL_N = (1, 2, 5, 10, 100)


def records(n=10, trials=10, speed=1.0, *, eligible=None):
    return [make_trial("E001-001", trial=trial, n=n, speed=speed,
                       eligible=(speed > 1.0) if eligible is None else eligible)
            for trial in range(trials)]


class TestMedianStatistic(unittest.TestCase):
    def test_estimate_reports_the_median_not_the_mean(self):
        speeds = [1.0] * 6 + [100.0] * 4
        rows = [make_trial("E001-001", trial=trial, n=10, speed=speeds[trial],
                           eligible=speeds[trial] > 1.0)
                for trial in range(10)]
        result = estimate(rows, 10)
        self.assertTrue(result.complete, result.problems)
        self.assertAlmostEqual(result.s_net, 1.0, places=9)
        self.assertNotAlmostEqual(result.s_net, 40.6, places=3)

    def test_bootstrap_resamples_the_median(self):
        self.assertEqual(median([3.0, 1.0, 2.0]), 2.0)
        self.assertEqual(bootstrap_interval([1.0] * 10), (1.0, 1.0))

    def test_interval_is_not_widened_to_contain_the_point_estimate(self):
        rows = [make_trial("E001-001", trial=trial, n=10, speed=2.0, eligible=True)
                for trial in range(10)]
        result = estimate(rows, 10)
        self.assertEqual(result.interval, bootstrap_interval(result.s_net_by_trial))

    def test_interval_is_deterministic(self):
        self.assertEqual(estimate(records(), 10).interval,
                         estimate(records(), 10).interval)

    def test_missing_trial_makes_the_estimate_incomplete(self):
        rows = records()
        rows.remove(rows[0])
        result = estimate(rows, 10)
        self.assertFalse(result.complete)
        self.assertTrue(any("missing trials" in problem for problem in result.problems))

    def test_duplicate_trial_is_rejected(self):
        rows = records()
        rows.append(rows[0])
        with self.assertRaises(AccountingError):
            estimate(rows, 10)

    def test_eligible_quantities_use_the_same_trials(self):
        rows = [make_trial("E001-001", trial=trial, n=10,
                           speed=2.0 if trial < 5 else 1.0,
                           eligible=trial < 5)
                for trial in range(10)]
        result = estimate(rows, 10)
        self.assertTrue(result.complete, result.problems)
        self.assertGreater(result.p_eligible, 0.0)
        self.assertLess(result.p_eligible, 1.0)
        self.assertAlmostEqual(result.smax_eligible,
                               1.0 / (1.0 - result.p_eligible), places=9)

    def test_zero_guard_cost_gives_ceiling_exactly_one(self):
        self.assertEqual(guard_ceiling(1000, 0), 1.0)
        self.assertEqual(smax_guard(1000, 0), 1.0)
        self.assertAlmostEqual(smax_guard(1000, 100), 1000 / 900, places=9)
        with self.assertRaises(AccountingError):
            smax_guard(1000, 1000)


class TestBreakEven(unittest.TestCase):
    def _estimates(self, speeds):
        estimates = {}
        for n in ALL_N:
            rows = [make_trial("E001-001", trial=trial, n=n, speed=speeds[n],
                               eligible=speeds[n] > 1.0)
                    for trial in range(10)]
            estimates[n] = estimate(rows, n)
        return estimates

    def test_sustained_break_even_skips_a_local_crossing(self):
        speeds = {1: 0.9, 2: 0.9, 5: 0.9, 10: 1.5, 100: 1.5}
        result = break_even(self._estimates(speeds))
        self.assertEqual(result.status, OBSERVED)
        self.assertEqual(result.value, 10)
        self.assertEqual(result.first_passing, 10)

    def test_a_crossing_that_reverses_is_not_sustained(self):
        speeds = {1: 0.9, 2: 0.9, 5: 0.9, 10: 1.5, 100: 0.9}
        result = break_even(self._estimates(speeds))
        self.assertEqual(result.status, NOT_SUSTAINED)
        self.assertIsNone(result.value)
        self.assertEqual(result.first_passing, 10)

    def test_no_crossing_is_not_observed(self):
        speeds = {n: 0.9 for n in ALL_N}
        result = break_even(self._estimates(speeds))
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
