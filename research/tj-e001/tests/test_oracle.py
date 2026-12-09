"""Synthetic-record tests for the TJ-E001 output oracle. No workload is executed."""

import pathlib
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import oracle  # noqa: E402
from harness.model import OBSERVATION_KEYS  # noqa: E402
from harness.oracle import (  # noqa: E402
    FAIL,
    PASS,
    UNRESOLVED,
    Entry,
    InvalidControl,
    Observation,
    check_forced_hit,
    check_forced_miss,
    compare,
    observation_record,
    prestate_digest,
    restore_tree,
)


MTIME = 1_704_067_200_000_000_000


def file_entry(text, mode=0o644, uid=1000, gid=1000, mtime_ns=MTIME):
    return Entry(kind="file", content=text.encode(), mode=mode, uid=uid, gid=gid,
                 mtime_ns=mtime_ns)


def observation(entries=None, stdout=b"out\n", stderr=b"", exit_status=0):
    return Observation(
        stdout=stdout,
        stderr=stderr,
        exit_status=exit_status,
        entries=dict(entries or {"out.txt": file_entry("x")}),
    )


def compare_obs(expected, actual):
    before = observation({"in.txt": file_entry("input")})
    return compare(expected, actual, fresh_prestate=before, reuse_prestate=before)


class TestEquality(unittest.TestCase):
    def test_identical_observation_passes(self):
        result = compare_obs(observation(), observation())
        self.assertEqual(result.status, PASS)
        self.assertTrue(result.passed)

    def test_stdout_digest_mismatch_fails(self):
        result = compare_obs(observation(), observation(stdout=b"other\n"))
        self.assertEqual(result.status, FAIL)
        self.assertIn("stdout differs", " ".join(result.mismatches))

    def test_stderr_mismatch_fails(self):
        self.assertEqual(compare_obs(observation(), observation(stderr=b"warn")).status, FAIL)

    def test_exit_status_mismatch_fails(self):
        self.assertEqual(compare_obs(observation(), observation(exit_status=1)).status, FAIL)

    def test_deleted_entry_fails(self):
        expected = observation({"a.txt": file_entry("a"), "b.txt": file_entry("b")})
        actual = observation({"a.txt": file_entry("a")})
        result = compare_obs(expected, actual)
        self.assertEqual(result.status, FAIL)
        self.assertIn("b.txt", " ".join(result.mismatches))

    def test_permission_change_fails(self):
        expected = observation({"out.txt": file_entry("x", mode=0o644)})
        actual = observation({"out.txt": file_entry("x", mode=0o600)})
        self.assertEqual(compare_obs(expected, actual).status, FAIL)

    def test_different_mode_digests_fail(self):
        expected = observation({"out.txt": file_entry("x", mode=0o755)})
        actual = observation({"out.txt": file_entry("x", mode=0o644)})
        self.assertNotEqual(observation_record(expected)["mode_sha256"],
                            observation_record(actual)["mode_sha256"])
        self.assertEqual(compare_obs(expected, actual).status, FAIL)

    def test_symlink_target_change_fails(self):
        expected = observation({"link": Entry(kind="symlink", target="a.txt", mode=0o777,
                                               uid=1000, gid=1000, mtime_ns=MTIME)})
        actual = observation({"link": Entry(kind="symlink", target="b.txt", mode=0o777,
                                             uid=1000, gid=1000, mtime_ns=MTIME)})
        result = compare_obs(expected, actual)
        self.assertEqual(result.status, FAIL)
        self.assertIn("symlink target differs", " ".join(result.mismatches))

    def test_unexpected_entry_fails(self):
        expected = observation({"a.txt": file_entry("a")})
        actual = observation({"a.txt": file_entry("a"), "b.txt": file_entry("b")})
        self.assertEqual(compare_obs(expected, actual).status, FAIL)


class TestUnresolved(unittest.TestCase):
    def test_missing_required_field_is_unresolved_not_pass(self):
        actual = observation()
        actual.exit_status = None
        self.assertEqual(compare_obs(observation(), actual).status, UNRESOLVED)

    def test_missing_entries_are_unresolved(self):
        actual = observation()
        actual.entries = None
        self.assertEqual(compare_obs(observation(), actual).status, UNRESOLVED)

    def test_both_prestates_are_required(self):
        self.assertEqual(compare(observation(), observation()).status, UNRESOLVED)

    def test_different_prestates_are_unresolved(self):
        before = observation({"in.txt": file_entry("x")})
        changed = observation({"in.txt": file_entry("changed")})
        result = compare(observation(), observation(),
                         fresh_prestate=before, reuse_prestate=changed)
        self.assertEqual(result.status, UNRESOLVED)


class TestPreState(unittest.TestCase):
    def test_equal_prestate_passes(self):
        before = observation({"in.txt": file_entry("x")})
        after = observation({"out.txt": file_entry("y")})
        result = compare(after, after, workload_id="E001-035",
                         fresh_prestate=before, reuse_prestate=before)
        self.assertEqual(result.status, PASS)

    def test_prestate_digest_is_stable_and_sensitive(self):
        a = {"/w/in.txt": file_entry("x")}
        b = {"/w/in.txt": file_entry("x", mode=0o600)}
        self.assertEqual(prestate_digest(observation(a)), prestate_digest(observation(a)))
        self.assertNotEqual(prestate_digest(observation(a)), prestate_digest(observation(b)))

    def test_observation_record_names_exactly_the_six_fields(self):
        record = observation_record(observation())
        self.assertEqual(set(record), set(OBSERVATION_KEYS))
        for name in OBSERVATION_KEYS:
            self.assertIn(name, record)
        missing = observation()
        missing.stdout = None
        self.assertEqual(observation_record(missing)["stdout_sha256"], "0" * 64)

    def test_restore_tree_returns_a_mutated_directory_to_the_pristine_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            pristine = pathlib.Path(tmp) / "pristine"
            work = pathlib.Path(tmp) / "work"
            pristine.mkdir()
            (pristine / "lines.txt").write_text("one\ntwo\n")
            (pristine / "build").mkdir()
            (pristine / "build" / "out.bin").write_bytes(b"binary")
            oracle.restore_tree(pristine, work)
            baseline = prestate_digest(oracle.capture_tree(work))
            (work / "lines.txt").write_text("changed\n")
            (work / "new.txt").write_text("unexpected\n")
            (work / "build" / "out.bin").unlink()
            self.assertNotEqual(baseline, prestate_digest(oracle.capture_tree(work)))
            oracle.restore_tree(pristine, work)
            self.assertEqual(baseline, prestate_digest(oracle.capture_tree(work)))
            self.assertEqual((work / "lines.txt").read_text(), "one\ntwo\n")
            self.assertFalse((work / "new.txt").exists())


class TestControls(unittest.TestCase):
    def test_known_positive_forced_hit_must_reuse(self):
        self.assertTrue(check_forced_hit(True, True).ok)
        self.assertFalse(check_forced_hit(False, True).ok)
        with self.assertRaises(InvalidControl):
            check_forced_hit(True, False)

    def test_invalid_forced_miss_mutation_is_rejected(self):
        with self.assertRaises(InvalidControl):
            check_forced_miss({"irrelevant.txt"}, {"stdin"}, False)
        with self.assertRaises(InvalidControl):
            check_forced_miss(set(), {"stdin"}, False)

    def test_valid_forced_miss_is_accepted(self):
        result = check_forced_miss({"stdin"}, {"stdin", "out.txt"}, False)
        self.assertTrue(result.valid)
        self.assertTrue(result.ok)
        survived = check_forced_miss({"stdin"}, {"stdin"}, True)
        self.assertFalse(survived.ok)


if __name__ == "__main__":
    unittest.main()
