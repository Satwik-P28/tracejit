"""Focused tests for the registered phase-counter mapping (revision 1.3.5)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.instrumentation import (InstrumentationMappingError, PROCEDURE_ID,
                                     map_phase_counters)


class TestPhaseCounters(unittest.TestCase):
    def test_nested_work_is_reported_once_in_the_total_and_once_as_a_subdivision(self):
        result = map_phase_counters(
            {"guard_validation": 100, "guard_recheck": 30, "lookup": 10},
            baseline_ns=1000, instrumented_ns=1012, end_to_end_ns=500)
        self.assertEqual(result["components"]["guard_validation"], 100)
        self.assertEqual(result["subdivisions"]["guard_validation_exclusive"], 70)
        self.assertEqual(result["subdivisions"]["guard_recheck"], 30)
        self.assertEqual(result["overhead_ns"], 12)
        self.assertFalse(result["applied"])

    def test_missing_counter_is_unavailable_and_measured_zero_is_explicit(self):
        result = map_phase_counters(
            {"lookup": 0}, baseline_ns=10, instrumented_ns=10, end_to_end_ns=100)
        self.assertIn("guard_validation", result["unavailable"])
        self.assertEqual(result["components"]["lookup"], 0)

    def test_attribution_over_end_to_end_is_refused(self):
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"guard_validation": 100}, baseline_ns=1,
                               instrumented_ns=1, end_to_end_ns=50)
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"guard_validation": 10, "guard_recheck": 11},
                               baseline_ns=1, instrumented_ns=1, end_to_end_ns=100)
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"invented": 1}, baseline_ns=1,
                               instrumented_ns=1, end_to_end_ns=100)
        self.assertEqual(PROCEDURE_ID, "phase-counter-v1")


if __name__ == "__main__":
    unittest.main()
