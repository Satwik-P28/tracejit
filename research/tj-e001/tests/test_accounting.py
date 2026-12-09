"""Synthetic-record tests for TJ-E001 accounting. No workload is executed."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import accounting  # noqa: E402
from harness.accounting import (  # noqa: E402
    AccountingError,
    Invocation,
    WorkloadSequence,
    aggregate,
    break_even,
    cumulative_cost,
    extrapolated_break_even,
    smax_guard,
    NOT_OBSERVED,
)


def seq(spec_id="E001-001", eligible=False, baseline=1.0, setup=0.0, invocations=()):
    return WorkloadSequence(
        spec_id=spec_id,
        family="synthetic",
        contract="native",
        eligible=eligible,
        baseline_native_s=baseline,
        setup_s=setup,
        invocations=list(invocations),
    )


def inv(seconds, outcome="verified_hit", **components):
    return Invocation(seconds=seconds, outcome=outcome, components=dict(components))


class TestCumulativeCost(unittest.TestCase):
    def test_mixed_outcomes_are_all_charged(self):
        sequence = seq(
            invocations=[
                inv(2.0, "guard_miss", fallback=1.5),
                inv(1.0, "verified_hit", guard_validation=0.1, restoration=0.2, delivery=0.1),
                inv(3.0, "conservative_refusal"),
            ]
        )
        self.assertEqual(cumulative_cost(sequence, 2), 3.0)
        self.assertEqual(cumulative_cost(sequence, 3), 6.0)

    def test_setup_is_part_of_the_total(self):
        sequence = seq(setup=0.5, invocations=[inv(1.0), inv(1.0)])
        self.assertEqual(cumulative_cost(sequence, 2), 2.5)

    def test_components_may_not_exceed_the_total(self):
        with self.assertRaises(AccountingError):
            inv(1.0, fallback=2.0)

    def test_oracle_time_cannot_be_charged_as_production_cost(self):
        with self.assertRaises(AccountingError):
            inv(1.0, oracle=0.4)
        with self.assertRaises(AccountingError):
            inv(1.0, measurement=0.4)

    def test_unregistered_outcome_is_rejected(self):
        with self.assertRaises(AccountingError):
            inv(1.0, "cached_maybe")

    def test_short_sequence_is_rejected(self):
        with self.assertRaises(AccountingError):
            cumulative_cost(seq(invocations=[inv(1.0)]), 2)


class TestAggregates(unittest.TestCase):
    def test_net_aggregate_does_not_become_the_eligible_mean(self):
        population = []
        for i in range(200):
            eligible = i < 20
            speed = 0.1 if eligible else 1.0
            population.append(
                seq(
                    spec_id="E001-%03d" % (i + 1),
                    eligible=eligible,
                    baseline=1.0,
                    invocations=[inv(speed, "verified_hit" if eligible else "ineligible")],
                )
            )
        result = aggregate(population, 1)
        self.assertEqual(result.primary_status, "COMPLETE")
        self.assertAlmostEqual(result.s_net, 200 / 182, places=9)
        self.assertLess(result.s_net, 1.10)
        self.assertAlmostEqual(result.s_cond, 10.0, places=9)
        self.assertAlmostEqual(result.p_eligible, 0.1, places=9)
        self.assertAlmostEqual(result.smax_eligible, 1 / 0.9, places=9)

    def test_net_above_one_when_reuse_pays_across_the_population(self):
        population = [
            seq(spec_id="a", eligible=True, baseline=2.0, invocations=[inv(1.0, "verified_hit")]),
            seq(spec_id="b", eligible=False, baseline=2.0, invocations=[inv(2.0, "ineligible")]),
        ]
        result = aggregate(population, 1)
        self.assertAlmostEqual(result.s_net, 4.0 / 3.0, places=9)

    def test_missing_baseline_makes_the_primary_incomplete(self):
        population = [
            seq(spec_id="a", baseline=1.0, invocations=[inv(1.0, "verified_hit")]),
            seq(spec_id="b", baseline=None, invocations=[inv(1.0, "verified_hit")]),
        ]
        result = aggregate(population, 1)
        self.assertEqual(result.primary_status, "INCOMPLETE")
        self.assertIsNone(result.s_net)
        self.assertEqual(result.missing_baseline_ids, ["b"])
        self.assertAlmostEqual(result.secondary_s_net, 1.0, places=9)
        self.assertEqual(result.secondary_coverage, "1 of 2 workloads measured")

    def test_missing_tool_is_not_a_native_fallback(self):
        population = [
            seq(spec_id="a", baseline=1.0, invocations=[inv(1.0, "verified_hit")]),
            seq(spec_id="b", baseline=1.0, invocations=[inv(1.0, "missing_tool")]),
        ]
        result = aggregate(population, 1)
        self.assertEqual(result.primary_status, "INCOMPLETE")
        self.assertEqual(result.unusable_ids, ["b"])

    def test_guard_ceiling(self):
        self.assertAlmostEqual(smax_guard(10.0, 1.0), 10 / 9, places=9)
        with self.assertRaises(AccountingError):
            smax_guard(1.0, 1.0)


class TestBreakEven(unittest.TestCase):
    def test_observed_break_even(self):
        population = [
            seq(
                spec_id="a",
                setup=3.0,
                invocations=[inv(0.5, "verified_hit") for _ in range(100)],
            )
        ]
        result = break_even(population)
        self.assertEqual(result.status, "OBSERVED")
        self.assertEqual(result.value, 10)

    def test_not_observed_through_100(self):
        population = [
            seq(invocations=[inv(1.05, "ineligible") for _ in range(100)])
        ]
        result = break_even(population)
        self.assertEqual(result.status, NOT_OBSERVED)
        self.assertIsNone(result.value)

    def test_extrapolation_is_labelled_and_needs_a_justification(self):
        population = [seq(invocations=[inv(1.05, "ineligible") for _ in range(100)])]
        observed = break_even(population)
        self.assertEqual(observed.status, NOT_OBSERVED)
        with self.assertRaises(AccountingError):
            extrapolated_break_even({1: (200.0, 20200.0), 100: (20000.0, 20060.0)}, "")
        extrapolated = extrapolated_break_even(
            {1: (200.0, 20200.0), 100: (20000.0, 20060.0)},
            "linear model justified by two measured prefixes",
        )
        self.assertEqual(extrapolated.label, "EXTRAPOLATED")
        self.assertGreater(extrapolated.value, 100)
        self.assertAlmostEqual(observed.s_net_by_n[100], 1.0 / 1.05, places=9)

    def test_break_even_requires_complete_coverage(self):
        population = [
            seq(invocations=[inv(1.0, "verified_hit")]),
            seq(baseline=None, invocations=[inv(1.0, "verified_hit")]),
        ]
        with self.assertRaises(AccountingError):
            break_even(population)


if __name__ == "__main__":
    unittest.main()
