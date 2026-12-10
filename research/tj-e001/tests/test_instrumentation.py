"""Focused tests for the actual PhaseTimings mapping (revision 1.3.6)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.instrumentation import (InstrumentationMappingError, PROCEDURE_ID,
                                     map_phase_counters)

PAIR = [{"baseline_ns": 1000, "instrumented_ns": 1012,
         "coordinate": "E001-001/n=5/t=0/i=0",
         "baseline_attempt_id": "E001-001:5:0:native:0:0:observation",
         "instrumented_attempt_id": "E001-001:5:0:tracejit:0:0:observation",
         "baseline_observation_sha256": "1" * 64,
         "instrumented_observation_sha256": "1" * 64}]
ATTEMPTS = [{"attempt_id": "E001-001:5:0:native:0:0:observation", "duration_ns": 1000,
             "observation_sha256": "1" * 64},
            {"attempt_id": "E001-001:5:0:tracejit:0:0:observation", "duration_ns": 1012,
             "observation_sha256": "1" * 64}]


class TestPhaseCounters(unittest.TestCase):
    def test_actual_fields_are_mapped_side_by_side(self):
        result = map_phase_counters(
            {"guard_validation_ns": 100, "guard_recheck_ns": 30,
             "lookup_key_ns": 10, "record_decode_ns": 5,
             "sqlite_query_ns": 4},
            paired=PAIR, attempts=ATTEMPTS, end_to_end_ns=500)
        self.assertEqual(result["components"]["guard_validation"], 100)
        self.assertEqual(result["components"]["guard_recheck"], 30)
        self.assertEqual(result["components"]["lookup"], 15)
        self.assertEqual(result["components"]["sqlite_query"], 4)
        self.assertEqual(result["overhead_ns"], 12)
        self.assertFalse(result["applied"])

    def test_missing_counter_is_unavailable_and_measured_zero_is_explicit(self):
        result = map_phase_counters(
            {"lookup_key_ns": 0}, paired=PAIR, attempts=ATTEMPTS,
            end_to_end_ns=100)
        self.assertIn("guard_validation", result["unavailable"])
        self.assertEqual(result["components"]["lookup"], 0)

    def test_one_attempt_cannot_participate_in_two_pairs(self):
        shared = dict(PAIR[0])
        second = {"baseline_ns": 1000, "instrumented_ns": 1010,
                  "coordinate": "E001-001/n=5/t=0/i=1",
                  "baseline_attempt_id": "E001-001:5:0:native:0:0:observation",
                  "instrumented_attempt_id": "E001-001:5:0:tracejit:1:0:observation",
                  "baseline_observation_sha256": "1" * 64,
                  "instrumented_observation_sha256": "1" * 64}
        attempts = ATTEMPTS + [{"attempt_id": "E001-001:5:0:tracejit:1:0:observation",
                                "duration_ns": 1010,
                                "observation_sha256": "1" * 64}]
        with self.assertRaisesRegex(InstrumentationMappingError, "participates"):
            map_phase_counters({"guard_validation_ns": 1}, paired=[shared, second],
                               attempts=attempts, end_to_end_ns=100)

    def test_coordinate_must_reconstruct_from_its_attempts(self):
        wrong = dict(PAIR[0])
        wrong["coordinate"] = "E001-001/n=5/t=0/i=9"
        with self.assertRaisesRegex(InstrumentationMappingError, "reconstruct"):
            map_phase_counters({"guard_validation_ns": 1}, paired=[wrong],
                               attempts=ATTEMPTS, end_to_end_ns=100)
        unseen = dict(PAIR[0])
        unseen["instrumented_attempt_id"] = "synthetic-attempt"
        with self.assertRaisesRegex(InstrumentationMappingError, "reconstructable"):
            map_phase_counters({"guard_validation_ns": 1}, paired=[unseen],
                               attempts=ATTEMPTS + [{"attempt_id": "synthetic-attempt",
                                                     "duration_ns": 1012,
                                                     "observation_sha256": "1" * 64}],
                               end_to_end_ns=100)

    def test_attribution_over_end_to_end_is_refused(self):
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"guard_validation_ns": 100}, paired=PAIR,
                               attempts=ATTEMPTS, end_to_end_ns=50)
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"invented": 1}, paired=PAIR, attempts=ATTEMPTS,
                               end_to_end_ns=100)
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({}, paired=[], attempts=ATTEMPTS, end_to_end_ns=100)
        self.assertEqual(PROCEDURE_ID, "phase-counter-v2")


if __name__ == "__main__":
    unittest.main()
