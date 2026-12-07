#!/usr/bin/env python3
"""Regression tests for the campaign harness itself.

Two kinds of test:

* comparator tests, each planting one difference and requiring detection, including the cases the
  review named (stderr, missing files, unreadable content, size, ownership, input timestamps,
  hardlink relationships) and the "unreadable is not equal" rule;
* verdict tests, requiring that no field suppresses another: a failed warm control must not hide a
  decision-stage false hit (review B1), in both the matching and the incorrect case.

Run directly (`python3 test_p0_harness.py`) or through `run_campaign.py --selftest`.
"""
import json
import pathlib
import sys
import unittest

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import p0_harness as harness  # noqa: E402


def entry(kind="file", **overrides):
    base = {
        "type": kind,
        "mode": 0o644,
        "uid": 1000,
        "gid": 1000,
        "size": 7,
        "nlink": 1,
        "links_in_workspace": 1,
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


class ComparatorTests(unittest.TestCase):
    def assert_detected(self, dimension, cached, oracle):
        result = harness.compare_observations(cached, oracle)
        self.assertEqual(result["status"], "differs", f"{dimension} not detected: {result}")
        return result

    def test_identical_observations_match(self):
        result = harness.compare_observations(observation(), observation())
        self.assertEqual(result["status"], "matches")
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
        self.assert_detected(
            "uid", observation(), observation(manifest={"out.txt": entry(uid=0)})
        )
        self.assert_detected(
            "gid", observation(), observation(manifest={"out.txt": entry(gid=0)})
        )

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

    def test_hardlink_topology_difference_detected(self):
        reference = {"a": entry(nlink=2, links_in_workspace=2),
                     "b": entry(nlink=2, links_in_workspace=2)}
        candidate = {"a": entry(nlink=1, links_in_workspace=1),
                     "b": entry(nlink=1, links_in_workspace=1)}
        result = harness.compare_states(reference, candidate)
        self.assertIn("a", result["differences"])
        self.assertIn("links_in_workspace", result["differences"]["a"])

    def test_unreadable_content_is_not_equality(self):
        reference = {"secret": entry(content_state="unverified", sha256=None)}
        candidate = {"secret": entry(content_state="unverified", sha256=None)}
        result = harness.compare_states(reference, candidate)
        self.assertEqual(result["differences"], {})
        self.assertEqual(result["unverified_content"], ["secret"])
        observation_result = harness.compare_observations(
            observation(manifest=reference), observation(manifest=candidate)
        )
        self.assertEqual(observation_result["status"], "matches_unverified_content")
        self.assertNotEqual(observation_result["status"], "matches")

    def test_readable_versus_unreadable_content_is_a_difference(self):
        reference = {"secret": entry(content_state="unverified", sha256=None)}
        candidate = {"secret": entry()}
        result = harness.compare_states(reference, candidate)
        self.assertEqual(result["unverified_content"], ["secret"])

    def test_mtime_only_difference_is_a_boundary_not_a_core_difference(self):
        result = harness.compare_observations(
            observation(), observation(manifest={"out.txt": entry(mtime_ns=1_700_000_000_000_000_000)})
        )
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["restored_mtime_candidates"], ["out.txt"])

    def test_ctime_is_the_only_excluded_field(self):
        result = harness.compare_states(
            {"a": entry()}, {"a": entry(ctime_ns=1_700_000_000_000_000_000)}
        )
        self.assertEqual(result["differences"], {})
        self.assertEqual(result["time_differences"], {})
        self.assertEqual(result["excluded_fields"], ["ctime_ns"])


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

    def test_aggregate_counts_concealed_false_hits_separately(self):
        records = []
        for warm, decision, status in (
            ("Reused", "Reused", "matches"),
            ("Reused", "Reused", "differs"),
            ("Executed", "Reused", "differs"),
            ("Executed", "Reused", "matches"),
            ("Executed", "Executed", "matches"),
        ):
            verdict = self.verdict(warm, decision, status)
            records.append({
                "id": f"{warm}-{decision}-{status}",
                "verdict": verdict,
                "case_status": "valid",
                "prediction": {"satisfied": True, "deviations": []},
            })
        counts = harness.aggregate(records)
        self.assertEqual(counts["cases"], 5)
        self.assertEqual(counts["hits"], 4)
        self.assertEqual(counts["false_hits_supported"], 2)
        self.assertEqual(counts["warm_control_failed"], 3)
        self.assertEqual(counts["warm_control_failed_but_decision_hit"], 2)
        self.assertEqual(counts["false_hits_concealed_by_warm_control_failure"], 1)


class PredictionTests(unittest.TestCase):
    def test_hit_prediction_satisfied(self):
        case = {"prediction": {"warm": "HIT", "decision": "HIT", "observation": "same"}}
        result = harness.evaluate_prediction(
            case, {"warm": run("Reused"), "decision": run("Reused")},
            {"status": "matches", "state": {"differences": {}}},
        )
        self.assertTrue(result["satisfied"])

    def test_hit_prediction_deviation_reported(self):
        case = {"prediction": {"warm": "HIT", "decision": "HIT", "observation": "same"}}
        result = harness.evaluate_prediction(
            case, {"warm": run("Executed"), "decision": run("Executed")},
            {"status": "matches", "state": {"differences": {}}},
        )
        self.assertFalse(result["satisfied"])
        self.assertTrue(any("warm" in item for item in result["deviations"]))
        self.assertTrue(any("decision" in item for item in result["deviations"]))

    def test_mode_divergence_prediction(self):
        case = {"prediction": {"warm": "HIT", "decision": "HIT", "observation": "mode"}}
        result = harness.evaluate_prediction(
            case, {"warm": run("Reused"), "decision": run("Reused")},
            {"status": "differs", "state": {"differences": {"out.txt": {"mode": {}}}}},
        )
        self.assertTrue(result["satisfied"])


class UnreadableIsNotEqualityTest(unittest.TestCase):
    def test_two_unknown_contents_are_not_reported_equal(self):
        left = harness.compare_states(
            {"a": entry(content_state="unverified", sha256=None)},
            {"a": entry(content_state="unverified", sha256=None)},
        )
        self.assertEqual(left["unverified_content"], ["a"])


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
