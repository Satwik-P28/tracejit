#!/usr/bin/env python3
"""Negative controls for the differential qualification gate.

The gate in `fuzz.py` is only meaningful if it refuses the ways a run can look successful
without validating anything. Each control below injects one of those ways and requires
`qualification` to fail; the last requires a non-vacuous control to pass, so the gate is not
a constant `False` either.

These run without the engine, so they execute on any host; the corpus itself still needs a
host where the engine can reuse (see `benchmarks/pass001/adversarial.py`).

Usage:
    python3 -m unittest benchmarks/differential/test_qualification.py -v
"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fuzz import (  # noqa: E402
    ENVIRONMENT_UNSUPPORTED,
    EXPECTED_REFUSAL,
    INCORRECT_EXECUTION,
    INCORRECT_REUSE,
    INCONCLUSIVE,
    VERIFIED_DEOPTIMIZATION,
    VERIFIED_REUSE,
    classify_case,
    qualification,
)


def case(category):
    return {"case": "injected", "category": category}


class GateRefusesEveryFalsePass(unittest.TestCase):
    def test_a_refusal_only_experiment_cannot_pass_a_reuse_gate(self):
        # The defect Pass 001 found: 108 refusals, zero hits, `PASS`.
        result = qualification([case(EXPECTED_REFUSAL)] * 108, require_reuse=True)
        self.assertFalse(result["passed"])
        self.assertFalse(result["reuse_qualified"])
        self.assertTrue(result["correctness_qualified"])

    def test_a_mismatching_native_oracle_fails(self):
        result = qualification(
            [case(VERIFIED_REUSE), case(INCORRECT_REUSE)], require_reuse=True
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["categories"][INCORRECT_REUSE], 1)
        self.assertFalse(result["correctness_qualified"])

    def test_a_missing_result_fails(self):
        # No case at all is not a qualified run: nothing was verified.
        result = qualification([], require_reuse=False)
        self.assertFalse(result["passed"])
        self.assertFalse(result["correctness_qualified"])
        self.assertEqual(result["verified_correctness_cases"], 0)

    def test_an_incorrect_child_termination_fails(self):
        # The bytes can match while the status does not; `INCORRECT_EXECUTION` is separate
        # from `INCORRECT_REUSE` so a wrong status is never reported as a good execution.
        result = qualification(
            [case(VERIFIED_REUSE), case(INCORRECT_EXECUTION)], require_reuse=False
        )
        self.assertFalse(result["passed"])
        self.assertEqual(result["categories"][INCORRECT_EXECUTION], 1)

    def test_an_unsupported_environment_is_not_correctness_verification(self):
        result = qualification(
            [case(ENVIRONMENT_UNSUPPORTED), case(INCONCLUSIVE)], require_reuse=False
        )
        self.assertFalse(result["passed"])
        self.assertFalse(result["correctness_qualified"])
        self.assertEqual(result["verified_correctness_cases"], 0)

    def test_a_non_vacuous_control_passes(self):
        result = qualification(
            [
                case(VERIFIED_REUSE),
                case(VERIFIED_DEOPTIMIZATION),
                case(EXPECTED_REFUSAL),
            ],
            require_reuse=True,
        )
        self.assertTrue(result["passed"])
        self.assertEqual(result["verified_correctness_cases"], 3)


class ClassificationNamesTheReason(unittest.TestCase):
    def test_a_refusal_is_never_ok(self):
        self.assertEqual(classify_case("Executed", True), EXPECTED_REFUSAL)
        self.assertEqual(classify_case("Ineligible", True), EXPECTED_REFUSAL)
        self.assertEqual(classify_case("Skipped", True), EXPECTED_REFUSAL)

    def test_a_reuse_with_wrong_bytes_is_incorrect_reuse(self):
        self.assertEqual(classify_case("Reused", False), INCORRECT_REUSE)
        self.assertEqual(classify_case("Reused", True), VERIFIED_REUSE)

    def test_a_deoptimization_that_matches_is_verified(self):
        self.assertEqual(classify_case("Deoptimized", True), VERIFIED_DEOPTIMIZATION)
        self.assertEqual(classify_case("Deoptimized", False), INCORRECT_EXECUTION)

    def test_an_unobserved_case_is_inconclusive(self):
        self.assertEqual(classify_case(None, True), INCONCLUSIVE)


if __name__ == "__main__":
    unittest.main(verbosity=2)
