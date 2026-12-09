"""Raw record validation tests. No workload is executed."""

import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.model import RecordError, TrialRecord  # noqa: E402
from tests.helpers import POPULATION, invocation, make_trial  # noqa: E402


class TestInvocationRules(unittest.TestCase):
    def test_verified_reuse_passes(self):
        record = make_trial("E001-001", speed=2.0, eligible=True)
        self.assertEqual(record.repeated_outcome, "verified_reuse")
        self.assertTrue(record.clean)

    def test_complete_component_capture_is_required(self):
        with self.assertRaises(RecordError):
            make_trial("E001-001", eligible=False, omit_component="fallback")

    def test_guard_miss_requires_fallback_observation(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="guard_miss", reused=False, eligible=True,
                       omit_component="fallback")

    def test_reuse_claim_requires_passing_oracle(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="verified_reuse", reused=True, eligible=True,
                       oracle_state="FAIL")

    def test_incorrect_hit_requires_failing_oracle(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="incorrect_hit", reused=True, eligible=True,
                       oracle_state="PASS")

    def test_nonfinite_and_negative_times_are_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, float("nan"),
                       outcome="conservative_refusal", eligible=False)
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, -5,
                       outcome="conservative_refusal", eligible=False)

    def test_unregistered_outcome_is_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="cached_maybe", eligible=False)

    def test_permission_metadata_is_required(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="conservative_refusal", eligible=False,
                       permission_metadata={})

    def test_native_arm_cannot_claim_reuse(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "native", 1, 0, 0, 1000, reused=True)


class TestTrialRules(unittest.TestCase):
    def test_missing_invocation_is_rejected(self):
        record = make_trial("E001-001")
        with self.assertRaises(RecordError):
            TrialRecord(
                workload_id=record.workload_id, contract=record.contract, n=record.n,
                trial=record.trial, fixture_sha256=record.fixture_sha256,
                environment_sha256=record.environment_sha256,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=record.native[:-1], fresh=record.fresh, tracejit=record.tracejit)

    def test_arm_identity_must_match(self):
        record = make_trial("E001-001")
        with self.assertRaises(RecordError):
            TrialRecord(
                workload_id=record.workload_id, contract=record.contract, n=record.n,
                trial=record.trial, fixture_sha256=record.fixture_sha256,
                environment_sha256=record.environment_sha256,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=record.native, fresh=record.fresh,
                tracejit=tuple(reversed(record.tracejit)))

    def test_fixture_digest_must_be_a_sha256(self):
        with self.assertRaises(RecordError):
            make_trial("E001-001", eligible=True).__class__(
                workload_id="E001-001", contract=POPULATION.contract_of("E001-001"),
                n=1, trial=0, fixture_sha256="short", environment_sha256="a" * 64,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=(invocation("E001-001", "native", 1, 0, 0, 10),),
                fresh=(invocation("E001-001", "fresh", 1, 0, 0, 10),),
                tracejit=(invocation("E001-001", "tracejit", 1, 0, 0, 10,
                                     outcome="conservative_refusal", eligible=False),))


if __name__ == "__main__":
    unittest.main()
