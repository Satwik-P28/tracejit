"""Focused tests for the actual PhaseTimings mapping (revision 1.3.14)."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.instrumentation import (InstrumentationMappingError, PROCEDURE_ID,
                                     map_phase_counters)

ARM = "tracejit-controlled"
OFF = "phase_instrumentation_off"
ON = "phase_instrumentation_on"


def _attempt(attempt_id, duration, *, condition, arm=ARM, observation="1" * 64):
    return {"attempt_id": attempt_id, "duration_ns": duration,
            "observation_sha256": observation, "arm": arm,
            "instrumentation_condition": condition}


PAIR = [{"baseline_ns": 1000, "instrumented_ns": 1012,
         "coordinate": "E001-001/n=5/t=0/i=0", "arm": ARM,
         "baseline_condition": OFF, "instrumented_condition": ON,
         "baseline_attempt_id": "E001-001:5:0:tracejit:0:0:observation:off",
         "instrumented_attempt_id": "E001-001:5:0:tracejit:0:0:observation:on",
         "baseline_observation_sha256": "1" * 64,
         "instrumented_observation_sha256": "1" * 64}]
ATTEMPTS = [_attempt("E001-001:5:0:tracejit:0:0:observation:off", 1000,
                     condition=OFF),
            _attempt("E001-001:5:0:tracejit:0:0:observation:on", 1012,
                     condition=ON)]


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
                  "coordinate": "E001-001/n=5/t=0/i=1", "arm": ARM,
                  "baseline_condition": OFF, "instrumented_condition": ON,
                  "baseline_attempt_id": "E001-001:5:0:tracejit:0:0:observation:off",
                  "instrumented_attempt_id": "E001-001:5:0:tracejit:1:0:observation:on",
                  "baseline_observation_sha256": "1" * 64,
                  "instrumented_observation_sha256": "1" * 64}
        attempts = ATTEMPTS + [_attempt(
            "E001-001:5:0:tracejit:1:0:observation:on", 1010, condition=ON)]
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
                               attempts=ATTEMPTS + [
                                   _attempt("synthetic-attempt", 1012, condition=ON)],
                               end_to_end_ns=100)

    def test_attempt_condition_must_match_its_role(self):
        attempts = [_attempt("E001-001:5:0:tracejit:0:0:observation:off", 1000,
                             condition=ON),
                    ATTEMPTS[1]]
        with self.assertRaisesRegex(InstrumentationMappingError, "registered"):
            map_phase_counters({"guard_validation_ns": 1}, paired=PAIR,
                               attempts=attempts, end_to_end_ns=100)

    def test_swapped_roles_are_refused(self):
        swapped = dict(PAIR[0])
        swapped["baseline_condition"] = ON
        swapped["instrumented_condition"] = OFF
        with self.assertRaisesRegex(InstrumentationMappingError, "role names"):
            map_phase_counters({"guard_validation_ns": 1}, paired=[swapped],
                               attempts=ATTEMPTS, end_to_end_ns=100)

    def test_another_arm_cannot_be_paired(self):
        attempts = [ATTEMPTS[0],
                    _attempt("E001-001:5:0:tracejit:0:0:observation:on", 1012,
                             condition=ON, arm="native")]
        with self.assertRaisesRegex(InstrumentationMappingError, "another arm"):
            map_phase_counters({"guard_validation_ns": 1}, paired=PAIR,
                               attempts=attempts, end_to_end_ns=100)

    def test_duplicate_retained_attempt_id_is_refused(self):
        with self.assertRaisesRegex(InstrumentationMappingError, "ambiguous"):
            map_phase_counters({"guard_validation_ns": 1}, paired=PAIR,
                               attempts=ATTEMPTS + [dict(ATTEMPTS[0])],
                               end_to_end_ns=100)

    def test_missing_attempt_id_is_refused(self):
        nameless = dict(ATTEMPTS[0])
        nameless.pop("attempt_id")
        with self.assertRaisesRegex(InstrumentationMappingError, "no attempt id"):
            map_phase_counters({"guard_validation_ns": 1}, paired=PAIR,
                               attempts=[nameless, ATTEMPTS[1]],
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
