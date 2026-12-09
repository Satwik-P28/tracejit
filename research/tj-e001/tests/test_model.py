"""Raw record validation tests. No workload is executed."""

import dataclasses
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.model import (  # noqa: E402
    OBSERVATION_KEYS,
    RecordError,
    SETUP_METHOD,
    TrialRecord,
    UNRESOLVED_SHA,
    derived_oracle_state,
)
from tests.helpers import (  # noqa: E402
    ENVIRONMENT,
    POPULATION,
    PRESTATE,
    decision_for,
    invocation,
    observation,
)


def build_trial(spec_id, trial=0, n=10, *, baseline_ns=1_000_000, speed=1.0,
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


class TestObservationOracle(unittest.TestCase):
    def test_equal_observations_and_prestates_pass(self):
        self.assertEqual(derived_oracle_state(observation(), observation(),
                                              PRESTATE, PRESTATE), "PASS")

    def test_differing_observation_digest_fails(self):
        delivered = observation(stdout=b"other\n")
        self.assertEqual(derived_oracle_state(delivered, observation(),
                                              PRESTATE, PRESTATE), "FAIL")

    def test_claimed_pass_with_differing_digest_is_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="conservative_refusal", eligible=False,
                       oracle_state="PASS", delivered=observation(stdout=b"other\n"))

    def test_zeroed_digest_is_unresolved_not_pass(self):
        zeroed = observation(tree=UNRESOLVED_SHA)
        self.assertEqual(derived_oracle_state(zeroed, observation(),
                                              PRESTATE, PRESTATE), "UNRESOLVED")
        record = invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                            outcome="conservative_refusal", eligible=False,
                            oracle_state="UNRESOLVED")
        self.assertEqual(record.oracle, "UNRESOLVED")
        self.assertFalse(record.oracle == "PASS")

    def test_unequal_prestates_are_unresolved(self):
        self.assertEqual(
            derived_oracle_state(observation(), observation(),
                                 prestate_sha256="1" * 64,
                                 reference_prestate_sha256="2" * 64),
            "UNRESOLVED")

    def test_stored_observation_names_exactly_the_registered_fields(self):
        record = build_trial("E001-001").to_dict()["tracejit"][0]
        self.assertEqual(set(record["observation"]), set(OBSERVATION_KEYS))
        self.assertEqual(set(record["reference_observation"]), set(OBSERVATION_KEYS))


class TestInvocationRules(unittest.TestCase):
    def test_verified_reuse_passes(self):
        record = build_trial("E001-001", speed=2.0, eligible=True)
        self.assertEqual(record.repeated_outcome, "verified_reuse")
        self.assertTrue(record.clean)

    def test_complete_component_capture_is_required(self):
        with self.assertRaises(RecordError):
            build_trial("E001-001", eligible=False, omit_component="fallback")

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

    def test_engine_decision_must_agree_with_reuse_and_eligibility(self):
        record = invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                            outcome="verified_reuse", reused=True, eligible=True)
        wrong_eligibility = decision_for(reused=True, eligible=False,
                                         outcome="verified_reuse")
        with self.assertRaises(RecordError):
            dataclasses.replace(record, engine_decision=wrong_eligibility)
        wrong_kind = decision_for(reused=False, eligible=True,
                                  outcome="conservative_refusal")
        with self.assertRaises(RecordError):
            dataclasses.replace(record, engine_decision=wrong_kind)
        with self.assertRaises(RecordError):
            dataclasses.replace(record, engine_decision={})

    def test_unusable_engine_record_may_preserve_a_decision(self):
        preserved = invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                               outcome="harness_failure", reused=True, eligible=True,
                               oracle_state="UNRESOLVED")
        self.assertEqual(preserved.outcome, "harness_failure")
        self.assertEqual(preserved.engine_decision["kind"], "reused")
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                       outcome="harness_failure", reused=False, eligible=None,
                       oracle_state="UNRESOLVED", omit_component="recording")

    def test_sequence_setup_is_not_charged_to_an_invocation(self):
        record = invocation("E001-001", "tracejit", 1, 0, 0, 1000,
                            outcome="conservative_refusal", eligible=False)
        with self.assertRaises(RecordError):
            dataclasses.replace(record, a_ns=10)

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

    def test_native_arm_cannot_claim_reuse(self):
        native = invocation("E001-001", "native", 1, 0, 0, 1000)
        with self.assertRaises(RecordError):
            dataclasses.replace(native, reused=True)


class TestTrialRules(unittest.TestCase):
    def test_missing_invocation_is_rejected(self):
        record = build_trial("E001-001")
        with self.assertRaises(RecordError):
            TrialRecord(
                workload_id=record.workload_id, contract=record.contract, n=record.n,
                trial=record.trial, fixture_sha256=record.fixture_sha256,
                environment_sha256=record.environment_sha256,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=record.native[:-1], fresh=record.fresh, tracejit=record.tracejit)

    def test_arm_identity_must_match(self):
        record = build_trial("E001-001")
        with self.assertRaises(RecordError):
            TrialRecord(
                workload_id=record.workload_id, contract=record.contract, n=record.n,
                trial=record.trial, fixture_sha256=record.fixture_sha256,
                environment_sha256=record.environment_sha256,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=record.native, fresh=record.fresh,
                tracejit=tuple(reversed(record.tracejit)))

    def test_setup_must_use_an_independent_span(self):
        record = build_trial("E001-001")
        self.assertEqual(record.setup_method, SETUP_METHOD)
        with self.assertRaises(RecordError):
            dataclasses.replace(record, setup_method="first-invocation")

    def test_arm_order_is_a_permutation_of_all_three_arms(self):
        record = build_trial("E001-001")
        self.assertEqual(sorted(record.arm_order), ["fresh", "native", "tracejit"])
        with self.assertRaises(RecordError):
            dataclasses.replace(record, arm_order=("native", "tracejit"))
        with self.assertRaises(RecordError):
            dataclasses.replace(record, arm_order=("native", "native", "tracejit"))

    def test_fixture_digest_must_be_a_sha256(self):
        with self.assertRaises(RecordError):
            TrialRecord(
                workload_id="E001-001", contract=POPULATION.contract_of("E001-001"),
                n=1, trial=0, fixture_sha256="short", environment_sha256="a" * 64,
                native_setup_ns=0, tracejit_setup_ns=0, fresh_setup_ns=0,
                native=(invocation("E001-001", "native", 1, 0, 0, 10),),
                fresh=(invocation("E001-001", "fresh", 1, 0, 0, 10),),
                tracejit=(invocation("E001-001", "tracejit", 1, 0, 0, 10,
                                     outcome="conservative_refusal", eligible=False),))


if __name__ == "__main__":
    unittest.main()
