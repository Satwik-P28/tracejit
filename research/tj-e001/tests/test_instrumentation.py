"""Focused tests for the registered phase-counter mapping (revision 1.3.4)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.instrumentation import (InstrumentationMappingError, PROCEDURE_ID,
                                     map_phase_counters)


class TestPhaseCounters(unittest.TestCase):
    def test_nested_recheck_is_subtracted_once(self):
        result = map_phase_counters({"guard_validation": 100, "guard_recheck": 30,
                                     "lookup": 10}, overhead_ns=7)
        self.assertEqual(result["components"]["guard_validation"], 70)
        self.assertEqual(result["components"]["lookup"], 10)
        self.assertEqual(result["overhead_ns"], 7)
        self.assertFalse(result["applied"])

    def test_unavailable_is_null_with_a_reason_never_zero(self):
        result = map_phase_counters({"guard_validation": 10}, overhead_ns=0)
        self.assertIn("recording", result["unavailable"])
        self.assertNotIn("recording", result["components"])

    def test_negative_or_unknown_phase_is_refused(self):
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"guard_validation": 10, "guard_recheck": 11},
                               overhead_ns=0)
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"invented": 1}, overhead_ns=0)
        self.assertEqual(PROCEDURE_ID, "phase-counter-v1")


if __name__ == "__main__":
    unittest.main()
