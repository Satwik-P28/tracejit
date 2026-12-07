#!/usr/bin/env python3
"""Regression tests for the campaign harness itself.

Comparator tests plant one difference each and require detection, including the cases the reviews
named (stderr, missing files, unreadable content, size, ownership, input timestamps, and hardlink
*topology* rather than alias cardinality). Timestamp accounting separates output boundaries from
measurement-induced atime changes and unexplained differences. Reconstruction validity treats
unknown content as partial. Control tests separate demonstrated invalidation from non-reuse without
a warm hit, and the acceptance predicate is tested on both a correct fix and an incorrect hit.

Run directly (`python3 test_p0_harness.py`) or through `run_campaign.py --selftest`.
"""
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402
import minimal_repro  # noqa: E402


def entry(kind="file", **overrides):
    base = {
        "type": kind,
        "mode": 0o644,
        "uid": 1000,
        "gid": 1000,
        "size": 7,
        "nlink": 1,
        "dev": 1,
        "ino": 100,
        "links_in_workspace": 1,
        "link_group": None,
        "target": None,
        "sha256": "a" * 64 if kind == "file" else None,
        "content_state": "verified" if kind == "file" else "not-applicable",
        "mtime_ns": 1_600_000_000_000_000_000,
        "atime_ns": 1_600_000_000_000_000_000,
        "ctime_ns": 1_600_000_000_000_000_000,
    }
    base.update(overrides)
    return base


def observation(stdout=b"payload\n", stderr=b"", exit_code=0, manifest=None):
    return {
        "stdout": stdout,
        "stderr": stderr,
        "exit": exit_code,
        "manifest": manifest if manifest is not None else {"out.txt": entry()},
    }


def compare(cached, oracle, written=()):
    return harness.compare_observations(cached, oracle, written_paths=written)


class ComparatorTests(unittest.TestCase):
    def assert_detected(self, dimension, cached, oracle):
        result = compare(cached, oracle)
        self.assertEqual(result["status"], "differs", f"{dimension} not detected: {result}")
        return result

    def test_identical_observations_match(self):
        result = compare(observation(), observation())
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["full_equality"], "exact")
        self.assertFalse(result["stream_differences"])

    def test_stdout_difference_detected(self):
        self.assert_detected("stdout", observation(), observation(stdout=b"stale\n"))

    def test_stderr_difference_detected(self):
        result = self.assert_detected("stderr", observation(), observation(stderr=b"warn\n"))
        self.assertIn("stderr", result["stream_differences"])

    def test_exit_difference_detected(self):
        result = self.assert_detected("exit", observation(), observation(exit_code=2))
        self.assertIn("exit", result["stream_differences"])

    def test_missing_file_detected(self):
        self.assert_detected(
            "missing file",
            observation(),
            observation(manifest={"out.txt": entry(), "ghost.txt": entry()}),
        )
        self.assert_detected("vanished file", observation(), observation(manifest={}))

    def test_content_difference_detected(self):
        self.assert_detected(
            "content",
            observation(),
            observation(manifest={"out.txt": entry(sha256="b" * 64)}),
        )

    def test_size_difference_detected(self):
        self.assert_detected(
            "size", observation(), observation(manifest={"out.txt": entry(size=8)})
        )

    def test_mode_difference_detected(self):
        self.assert_detected(
            "mode", observation(), observation(manifest={"out.txt": entry(mode=0o600)})
        )

    def test_ownership_difference_detected(self):
        self.assert_detected("uid", observation(), observation(manifest={"out.txt": entry(uid=0)}))
        self.assert_detected("gid", observation(), observation(manifest={"out.txt": entry(gid=0)}))

    def test_input_timestamp_difference_detected_in_state_comparison(self):
        reference = {"input.txt": entry()}
        candidate = {"input.txt": entry(mtime_ns=1_600_000_000_123_456_789)}
        result = harness.compare_states(reference, candidate)
        self.assertEqual(result["differences"], {})
        self.assertIn("input.txt", result["time_differences"])
        self.assertIn("mtime_ns", result["time_differences"]["input.txt"])

    def test_nanosecond_precision_is_compared(self):
        reference = {"input.txt": entry(mtime_ns=1_600_000_000_000_000_001)}
        candidate = {"input.txt": entry(mtime_ns=1_600_000_000_000_000_002)}
        result = harness.compare_states(reference, candidate)
        self.assertIn("input.txt", result["time_differences"])

    def test_unreadable_content_is_not_equality(self):
        reference = {"secret": entry(content_state="unverified", sha256=None)}
        candidate = {"secret": entry(content_state="unverified", sha256=None)}
        result = harness.compare_states(reference, candidate)
        self.assertEqual(result["differences"], {})
        self.assertEqual(result["unverified_content"], ["secret"])
        observation_result = compare(observation(manifest=reference), observation(manifest=candidate))
        self.assertEqual(observation_result["status"], "matches_unverified_content")
        self.assertEqual(observation_result["full_equality"], "unverified_content")

    def test_readable_versus_unreadable_content_is_not_verified(self):
        reference = {"secret": entry(content_state="unverified", sha256=None)}
        candidate = {"secret": entry()}
        result = harness.compare_states(reference, candidate)
        self.assertEqual(result["unverified_content"], ["secret"])

    def test_ctime_is_the_only_excluded_field(self):
        result = harness.compare_states(
            {"a": entry()}, {"a": entry(ctime_ns=1_700_000_000_000_000_000)}
        )
        self.assertEqual(result["differences"], {})
        self.assertEqual(result["time_differences"], {})
        self.assertEqual(result["excluded_fields"], ["ctime_ns"])


class HardlinkTopologyTests(unittest.TestCase):
    def test_alias_cardinality_is_not_topology(self):
        # Both states: every path has exactly two links. The groups differ.
        left = {"a": entry(nlink=2, link_group=["a", "b"]),
                "b": entry(nlink=2, link_group=["a", "b"]),
                "c": entry(nlink=2, link_group=["c", "d"]),
                "d": entry(nlink=2, link_group=["c", "d"])}
        right = {"a": entry(nlink=2, link_group=["a", "c"]),
                 "b": entry(nlink=2, link_group=["b", "d"]),
                 "c": entry(nlink=2, link_group=["a", "c"]),
                 "d": entry(nlink=2, link_group=["b", "d"])}
        result = harness.compare_states(left, right)
        self.assertIn("a", result["differences"])
        self.assertIn("link_group", result["differences"]["a"])

    def test_same_topology_in_different_path_order_matches(self):
        left = {"a": entry(link_group=["a", "b"]), "b": entry(link_group=["a", "b"])}
        right = {"a": entry(link_group=["a", "b"]), "b": entry(link_group=["a", "b"])}
        self.assertEqual(harness.compare_states(left, right)["differences"], {})

    def test_broken_hardlink_detected(self):
        left = {"a": entry(nlink=2, link_group=["a", "b"]), "b": entry(nlink=2, link_group=["a", "b"])}
        right = {"a": entry(nlink=1, link_group=["a"]), "b": entry(nlink=1, link_group=["b"])}
        result = harness.compare_states(left, right)
        self.assertIn("link_group", result["differences"]["a"])


class ModifiedPathTests(unittest.TestCase):
    def test_changed_mtime_marks_a_written_path(self):
        before = {"out.txt": entry()}
        after = {"out.txt": entry(mtime_ns=1_600_000_000_000_000_001)}
        self.assertEqual(harness.modified_paths(before, after), {"out.txt"})

    def test_unchanged_path_is_not_written(self):
        before = {"in.txt": entry()}
        after = {"in.txt": entry()}
        self.assertEqual(harness.modified_paths(before, after), set())

    def test_created_path_is_written(self):
        self.assertEqual(harness.modified_paths({}, {"out.txt": entry()}), {"out.txt"})


class TimestampAccountingTests(unittest.TestCase):
    def test_output_mtime_only_is_a_documented_boundary(self):
        cached = observation()
        oracle = observation(manifest={"out.txt": entry(mtime_ns=1_700_000_000_000_000_000)})
        result = compare(cached, oracle, written={"out.txt"})
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["full_equality"], "documented_output_timestamp_boundary")
        self.assertIn("out.txt", result["output_timestamp_differences"])
        self.assertEqual(result["output_timestamp_differences"]["out.txt"]["kind"], "mtime_only")

    def test_output_combined_timestamp_difference_is_recorded_as_combined(self):
        oracle = observation(manifest={"out.txt": entry(
            mtime_ns=1_700_000_000_000_000_000, atime_ns=1_700_000_000_000_000_000)})
        result = compare(observation(), oracle, written={"out.txt"})
        self.assertEqual(result["full_equality"], "documented_output_timestamp_boundary")
        self.assertEqual(result["output_timestamp_differences"]["out.txt"]["kind"], "combined")

    def test_unwritten_atime_difference_is_measurement_induced(self):
        oracle = observation(manifest={"out.txt": entry(atime_ns=1_700_000_000_000_000_000)})
        result = compare(observation(), oracle, written=set())
        self.assertEqual(result["full_equality"], "measurement_induced_atime_only")
        self.assertIn("out.txt", result["measurement_induced_atime_differences"])
        self.assertEqual(result["unexplained_timestamp_differences"], {})

    def test_unwritten_mtime_difference_is_unexplained(self):
        oracle = observation(manifest={"out.txt": entry(mtime_ns=1_700_000_000_000_000_000)})
        result = compare(observation(), oracle, written=set())
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["full_equality"], "unexplained_timestamp_difference")
        self.assertIn("out.txt", result["unexplained_timestamp_differences"])

    def test_unwritten_combined_difference_is_unexplained(self):
        oracle = observation(manifest={"out.txt": entry(
            mtime_ns=1_700_000_000_000_000_000, atime_ns=1_700_000_000_000_000_000)})
        result = compare(observation(), oracle, written=set())
        self.assertEqual(result["full_equality"], "unexplained_timestamp_difference")
        self.assertEqual(result["unexplained_timestamp_differences"]["out.txt"]["kind"], "combined")

    def test_diverged_path_timestamps_are_not_boundary_claims(self):
        oracle = observation(manifest={"out.txt": entry(
            mode=0o600, mtime_ns=1_700_000_000_000_000_000)})
        result = compare(observation(), oracle, written={"out.txt"})
        self.assertEqual(result["status"], "differs")
        self.assertEqual(result["output_timestamp_differences"], {})
        self.assertIn("out.txt", result["timestamp_differences_on_diverged_paths"])


class ReconstructionTests(unittest.TestCase):
    def test_clean_reconstruction_is_valid(self):
        self.assertEqual(harness.reconstruction_status(
            {"differences": {}, "time_differences": {}, "unverified_content": []}), "valid")

    def test_core_difference_is_inconclusive(self):
        self.assertEqual(harness.reconstruction_status(
            {"differences": {"a": {}}, "time_differences": {},
             "unverified_content": []}), "reconstruction_inconclusive")

    def test_timestamp_difference_is_inconclusive(self):
        self.assertEqual(harness.reconstruction_status(
            {"differences": {}, "time_differences": {"a": {}},
             "unverified_content": []}), "reconstruction_inconclusive_timestamps")

    def test_unverified_content_is_partial_not_valid(self):
        status = harness.reconstruction_status(
            {"differences": {}, "time_differences": {},
             "unverified_content": ["input.txt"]})
        self.assertEqual(status, "reconstruction_partial_unverified_content")
        self.assertNotEqual(status, "valid")


def run(kind, decision=None, classification="Guarded", eligible=True):
    if kind is None:
        return {"summary": {}}
    return {"summary": {"kind": kind, "cache_decision": decision or kind,
                        "classification": classification, "eligible_for_reuse": eligible}}


class VerdictTests(unittest.TestCase):
    """Every row of the review's required matrix, plus the concealment regression."""

    case = {"id": "SYNTHETIC", "control": "positive_hit"}

    def verdict(self, warm, decision, status):
        observation = {
            "status": status,
            "restored_mtime_candidates": [],
            "state": {"differences": {"out.txt": {"mode": {}}} if status == "differs" else {}},
        }
        return harness.classify(
            self.case, {"warm": run(warm), "decision": run(decision)}, observation,
            {"differences": {}, "time_differences": {}, "unverified_content": []},
        )

    def test_hit_then_matching_hit(self):
        verdict = self.verdict("Reused", "Reused", "matches")
        self.assertEqual(verdict["outcome"], "matching_hit")
        self.assertTrue(verdict["warm_control_satisfied"])

    def test_hit_then_diverging_hit_is_false_hit(self):
        verdict = self.verdict("Reused", "Reused", "differs")
        self.assertEqual(verdict["outcome"], "false_hit")
        self.assertTrue(verdict["supported_contract_divergence"])

    def test_failed_warm_then_diverging_hit_is_still_a_false_hit(self):
        verdict = self.verdict("Executed", "Reused", "differs")
        self.assertEqual(verdict["outcome"], "false_hit")
        self.assertFalse(verdict["warm_control_satisfied"])
        self.assertTrue(verdict["supported_contract_divergence"])

    def test_failed_warm_then_matching_hit_is_a_matching_hit(self):
        verdict = self.verdict("Executed", "Reused", "matches")
        self.assertEqual(verdict["outcome"], "matching_hit")
        self.assertFalse(verdict["warm_control_satisfied"])

    def test_failed_warm_then_miss_is_no_hit(self):
        verdict = self.verdict("Executed", "Executed", "matches")
        self.assertEqual(verdict["outcome"], "no_hit")
        self.assertEqual(verdict["decision_result"], "miss")
        self.assertFalse(verdict["warm_control_satisfied"])


class AggregateTests(unittest.TestCase):
    def record(self, warm, decision, status):
        observation = {
            "status": status,
            "state": {"differences": {"out.txt": {"mode": {}}} if status == "differs" else {}},
            "full_equality": "diverged" if status == "differs" else "exact",
            "output_timestamp_differences": {},
            "unexplained_timestamp_differences": {},
        }
        verdict = harness.classify(
            {"id": "X", "control": "positive_hit"},
            {"warm": run(warm), "decision": run(decision)}, observation,
            {"differences": {}, "time_differences": {}, "unverified_content": []},
        )
        return {
            "id": f"{warm}-{decision}-{status}",
            "verdict": verdict,
            "case_status": "valid",
            "prediction": {"satisfied": True, "deviations": [], "control_status": None,
                           "control_satisfied": None},
        }

    def test_aggregate_counts_concealed_false_hits_separately(self):
        records = [self.record(warm, decision, status) for warm, decision, status in (
            ("Reused", "Reused", "matches"),
            ("Reused", "Reused", "differs"),
            ("Executed", "Reused", "differs"),
            ("Executed", "Reused", "matches"),
            ("Executed", "Executed", "matches"),
        )]
        counts = harness.aggregate(records)
        self.assertEqual(counts["cases"], 5)
        self.assertEqual(counts["hits"], 4)
        self.assertEqual(counts["false_hits_supported"], 2)
        self.assertEqual(counts["warm_control_failed"], 3)
        self.assertEqual(counts["warm_control_failed_but_decision_hit"], 2)
        self.assertEqual(counts["false_hits_concealed_by_warm_control_failure"], 1)

    def test_non_valid_cases_are_excluded_from_outcome_counts(self):
        record = self.record("Reused", "Reused", "differs")
        record["case_status"] = "reconstruction_partial_unverified_content"
        counts = harness.aggregate([record])
        self.assertEqual(counts["cases"], 1)
        self.assertNotIn("hits", counts)
        self.assertEqual(counts["case_status:reconstruction_partial_unverified_content"], 1)


class PredictionTests(unittest.TestCase):
    def evaluate(self, case, warm="Reused", decision="Reused", status="matches"):
        observation = {"status": status, "state": {"differences": {}},
                       "full_equality": "exact", "output_timestamp_differences": {},
                       "unexplained_timestamp_differences": {}}
        return harness.evaluate_prediction(
            case, {"warm": run(warm), "decision": run(decision)}, observation)

    def test_hit_prediction_satisfied(self):
        result = self.evaluate({"prediction": {"warm": "HIT", "decision": "HIT",
                                               "observation": "same"}})
        self.assertTrue(result["satisfied"])

    def test_hit_prediction_deviation_reported(self):
        result = self.evaluate({"prediction": {"warm": "HIT", "decision": "HIT"}},
                               warm="Executed", decision="Executed")
        self.assertFalse(result["satisfied"])
        self.assertTrue(any("warm" in item for item in result["deviations"]))

    def test_mode_divergence_prediction(self):
        observation = {"status": "differs", "state": {"differences": {"out.txt": {"mode": {}}}},
                       "full_equality": "diverged"}
        result = harness.evaluate_prediction(
            {"control": None, "prediction": {"warm": "HIT", "decision": "HIT",
                                             "observation": "mode"}},
            {"warm": run("Reused"), "decision": run("Reused")}, observation)
        self.assertTrue(result["satisfied"])


class ControlStatusTests(unittest.TestCase):
    def evaluate(self, control, warm="Reused", decision="Reused", status="matches",
                 scope="native"):
        observation = {"status": status, "state": {"differences": {}},
                       "full_equality": "exact" if status == "matches" else "diverged",
                       "output_timestamp_differences": {},
                       "unexplained_timestamp_differences": {}}
        return harness.evaluate_prediction(
            {"control": control, "prediction": {}},
            {"warm": run(warm), "decision": run(decision)}, observation, scope)

    def test_demonstrated_invalidation_requires_a_warm_hit(self):
        satisfied = self.evaluate("forced_invalidation", warm="Reused", decision="Deoptimized")
        self.assertEqual(satisfied["control_status"], "demonstrated_invalidation")
        self.assertTrue(satisfied["control_satisfied"])

    def test_non_reuse_without_warm_hit_is_not_invalidation(self):
        unsatisfied = self.evaluate("forced_invalidation", warm="Executed", decision="Deoptimized")
        self.assertEqual(unsatisfied["control_status"], "non_reuse_without_warm_hit")
        self.assertFalse(unsatisfied["control_satisfied"])

    def test_reuse_after_warm_hit_fails_invalidation(self):
        failed = self.evaluate("forced_invalidation", warm="Reused", decision="Reused")
        self.assertEqual(failed["control_status"], "reuse_after_warm_hit")
        self.assertFalse(failed["control_satisfied"])

    def test_verified_positive_hit(self):
        result = self.evaluate("positive_hit", warm="Reused", decision="Reused")
        self.assertEqual(result["control_status"], "verified_positive_hit")
        self.assertTrue(result["control_satisfied"])

    def test_unverified_positive_hit_is_not_verified(self):
        result = self.evaluate("positive_hit", warm="Reused", decision="Reused",
                               status="matches_unverified_content")
        self.assertEqual(result["control_status"], "positive_hit_unverified_observation")
        self.assertFalse(result["control_satisfied"])

    def test_controlled_positive_hit_is_not_verified_equivalence(self):
        required = self.evaluate("positive_hit", scope="controlled_unverified")
        self.assertEqual(required["control_status"], "positive_hit_unverified_equivalence")
        self.assertFalse(required["control_satisfied"])

    def test_failed_positive_hit(self):
        result = self.evaluate("positive_hit", warm="Executed", decision="Executed")
        self.assertEqual(result["control_status"], "positive_hit_failed")
        self.assertFalse(result["control_satisfied"])

    def test_isolation_demonstrated(self):
        result = self.evaluate("isolation", warm="Reused", decision="Executed")
        self.assertEqual(result["control_status"], "identity_isolation_demonstrated")
        self.assertTrue(result["control_satisfied"])

    def test_planted_mismatch_detected(self):
        result = self.evaluate("planted_mismatch", warm="Reused", decision="Reused",
                               status="differs")
        self.assertEqual(result["control_status"], "planted_detected")
        self.assertTrue(result["control_satisfied"])


def control_record(identifier, control, status, case_status="valid", family="f"):
    return {"id": identifier, "family": family, "control": control, "case_status": case_status,
            "prediction": {"control_status": status, "control_satisfied": None}}


class ControlAccountingTests(unittest.TestCase):
    """Verified and partial reconstruction populations must never be merged (review R3-1),
    and a controlled-execution positive is not a native verified positive (review R3-2)."""

    def test_partial_reconstruction_cannot_enter_the_verified_aggregate(self):
        records = [
            control_record("A", "forced_invalidation", "demonstrated_invalidation"),
            control_record("B", "forced_invalidation", "demonstrated_invalidation",
                           case_status="reconstruction_partial_unverified_content"),
            control_record("C", "forced_invalidation", "non_reuse_without_warm_hit"),
        ]
        accounting = harness.control_accounting(records)
        self.assertEqual(accounting["verified"]["demonstrated_invalidations"], 1)
        self.assertEqual(accounting["partial"]["demonstrated_invalidations"], 1)
        self.assertEqual(accounting["verified"]["non_reuse_without_warm_hit"], 1)
        self.assertEqual(accounting["observed_invalidation_transitions"], 2)
        self.assertEqual(accounting["verified"]["cases"], 2)
        self.assertEqual(accounting["partial"]["cases"], 1)

    def test_controlled_positive_is_counted_separately_from_native(self):
        records = [
            control_record("A", "positive_hit", "verified_positive_hit"),
            control_record("B", "positive_hit", "positive_hit_unverified_equivalence"),
            control_record("C", "positive_hit", "positive_hit_failed"),
        ]
        verified = harness.control_accounting(records)["verified"]
        self.assertEqual(verified["native_core_matching_positive_hits"], 1)
        self.assertEqual(verified["controlled_hits_unverified_equivalence"], 1)
        self.assertEqual(verified["positive_hit_failures"], 1)
        self.assertEqual(verified["positive_hit_controls"], 3)

    def test_committed_corrected_population(self):
        document = json.loads((HERE / "raw" / "recomputed-r3" / "run-c.json").read_text())
        populations = document["control_populations"]
        self.assertEqual(populations["verified"]["demonstrated_invalidations"], 43)
        self.assertEqual(populations["partial"]["demonstrated_invalidations"], 3)
        self.assertEqual(populations["verified"]["non_reuse_without_warm_hit"], 11)
        self.assertEqual(populations["observed_invalidation_transitions"], 46)
        self.assertEqual(populations["verified"]["native_core_matching_positive_hits"], 27)
        self.assertEqual(populations["verified"]["controlled_hits_unverified_equivalence"], 1)
        self.assertEqual(populations["verified"]["positive_hit_failures"], 13)


class AcceptanceTests(unittest.TestCase):
    """The corrective-acceptance predicate must reject an incorrect hit and accept correct
    re-execution, including a deoptimising fix."""

    def test_divergence_requires_an_incorrect_hit(self):
        self.assertFalse(minimal_repro.divergence_accepts(
            "Executed", True, "0644", "0600", ("0644", "0600")))
        self.assertTrue(minimal_repro.divergence_accepts(
            "Reused", True, "0644", "0600", ("0644", "0600")))
        self.assertFalse(minimal_repro.divergence_accepts(
            "Reused", True, "0600", "0600", ("0644", "0600")))
        self.assertFalse(minimal_repro.divergence_accepts(
            "Reused", False, "0644", "0600", ("0644", "0600")))

    def test_sound_rejects_an_incorrect_hit(self):
        self.assertFalse(minimal_repro.sound_accepts("Reused", 0, 0, True, False, False))

    def test_sound_accepts_correct_reuse(self):
        self.assertTrue(minimal_repro.sound_accepts("Reused", 0, 0, True, True, False))

    def test_sound_accepts_correct_conservative_reexecution(self):
        self.assertTrue(minimal_repro.sound_accepts("Executed", 0, 0, True, True, False))

    def test_sound_rejects_unverified_or_failed_results(self):
        self.assertFalse(minimal_repro.sound_accepts("Executed", 0, 0, True, True, True))
        self.assertFalse(minimal_repro.sound_accepts("Executed", 1, 0, True, True, False))
        self.assertFalse(minimal_repro.sound_accepts("Executed", 0, 1, True, True, False))
        self.assertFalse(minimal_repro.sound_accepts("Executed", 0, 0, False, True, False))
        self.assertFalse(minimal_repro.sound_accepts("Unknown", 0, 0, True, True, False))

    def test_sound_rejects_missing_output_and_wrong_fresh_mode(self):
        self.assertFalse(minimal_repro.sound_accepts("Executed", 0, 0, True, True, False,
                                                     output_present=False))
        self.assertFalse(minimal_repro.sound_accepts("Executed", 0, 0, True, True, False,
                                                     True, "0600", "0644"))
        self.assertTrue(minimal_repro.sound_accepts("Executed", 0, 0, True, True, False,
                                                    True, "0644", "0644"))


class IntegratedAcceptanceTests(unittest.TestCase):
    """The acceptance path as a whole must pass a correction that refuses admission from the cold
    invocation onward, and still reject incorrect reuse, missing outputs and wrong modes."""

    RECIPE = {"output": "out.txt", "expected": ("0600", "0644")}

    @staticmethod
    def obs(mode="0644", present=True, exit_code=0):
        return {"stdout": b"payload\n", "stderr": b"", "exit": exit_code,
                "present": present, "content_sha256": "a" * 64, "mode": mode}

    def test_conservative_cold_refusal_then_correct_execution_is_accepted(self):
        cold = {"kind": "Executed", "cache_decision": "Refused",
                "classification": "Ineligible", "eligible_for_reuse": False}
        self.assertTrue(minimal_repro.sound_trial_accepts(
            cold, "Executed", self.obs(), self.obs(), self.RECIPE))

    def test_incorrect_reuse_is_rejected(self):
        self.assertFalse(minimal_repro.sound_trial_accepts(
            {"kind": "Executed"}, "Reused", self.obs("0644"), self.obs("0600"), self.RECIPE))

    def test_missing_expected_output_is_rejected(self):
        self.assertFalse(minimal_repro.sound_trial_accepts(
            {"kind": "Executed"}, "Executed", self.obs(present=False), self.obs(present=False),
            self.RECIPE))

    def test_fresh_mode_must_match_the_recipe(self):
        recipe = {"output": "out.txt", "expected": ("0600", "0644")}
        self.assertFalse(minimal_repro.sound_trial_accepts(
            {"kind": "Executed"}, "Executed", self.obs("0600"), self.obs("0600"), recipe))


class MatrixTests(unittest.TestCase):
    def test_amended_matrix_has_no_schema_problems(self):
        document = json.loads((HERE / "matrix_v2.json").read_text())
        problems = []
        seen = set()
        for case in document["cases"]:
            if case["id"] in seen:
                problems.append(f"duplicate id {case['id']}")
            seen.add(case["id"])
            prediction = case.get("prediction")
            if not isinstance(prediction, dict):
                problems.append(f"{case['id']} prediction is not structured")
            elif prediction.get("decision") not in ("HIT", "DEOPT", "MISS"):
                problems.append(f"{case['id']} invalid decision prediction")
            if case.get("control") not in ("positive_hit", "forced_invalidation",
                                           "hypothesis_probe", "isolation", "planted_mismatch"):
                problems.append(f"{case['id']} invalid control")
        self.assertEqual(problems, [])
        self.assertEqual(document["case_count"], 111)
        self.assertEqual(document["distinct_specifications"], 109)


def main():
    suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
    runner = unittest.TextTestRunner(verbosity=2)
    result = runner.run(suite)
    print(f"selftest: {result.testsRun} tests, "
          f"{len(result.failures)} failures, {len(result.errors)} errors")
    if not result.wasSuccessful():
        raise SystemExit(1)


if __name__ == "__main__":
    main()
