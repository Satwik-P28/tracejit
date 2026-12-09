"""Synthetic-record tests for the TJ-E001 output oracle. No workload is executed."""

import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "research" / "tj-e001"))

from harness import oracle  # noqa: E402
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
    prestate_digest,
)


def file_entry(text, mode=0o644, uid=1000, gid=1000):
    return Entry(kind="file", content=text.encode(), mode=mode, uid=uid, gid=gid)


def observation(entries=None, stdout=b"out\n", stderr=b"", exit_status=0):
    return Observation(
        stdout=stdout,
        stderr=stderr,
        exit_status=exit_status,
        entries=dict(entries or {"out.txt": file_entry("x")}),
    )


class TestEquality(unittest.TestCase):
    def test_identical_observation_passes(self):
        result = compare(observation(), observation())
        self.assertEqual(result.status, PASS)
        self.assertTrue(result.passed)

    def test_stdout_digest_mismatch_fails(self):
        result = compare(observation(), observation(stdout=b"other\n"))
        self.assertEqual(result.status, FAIL)
        self.assertIn("stdout differs", " ".join(result.mismatches))

    def test_stderr_mismatch_fails(self):
        result = compare(observation(), observation(stderr=b"warn"))
        self.assertEqual(result.status, FAIL)

    def test_exit_status_mismatch_fails(self):
        result = compare(observation(), observation(exit_status=1))
        self.assertEqual(result.status, FAIL)

    def test_deleted_entry_fails(self):
        expected = observation({"a.txt": file_entry("a"), "b.txt": file_entry("b")})
        actual = observation({"a.txt": file_entry("a")})
        result = compare(expected, actual)
        self.assertEqual(result.status, FAIL)
        self.assertIn("b.txt", " ".join(result.mismatches))

    def test_permission_change_fails(self):
        expected = observation({"out.txt": file_entry("x", mode=0o644)})
        actual = observation({"out.txt": file_entry("x", mode=0o600)})
        result = compare(expected, actual)
        self.assertEqual(result.status, FAIL)

    def test_symlink_target_change_fails(self):
        expected = observation({"link": Entry(kind="symlink", target="a.txt", mode=0o777,
                                               uid=1000, gid=1000)})
        actual = observation({"link": Entry(kind="symlink", target="b.txt", mode=0o777,
                                             uid=1000, gid=1000)})
        result = compare(expected, actual)
        self.assertEqual(result.status, FAIL)
        self.assertIn("symlink target differs", " ".join(result.mismatches))

    def test_unexpected_entry_fails(self):
        expected = observation({"a.txt": file_entry("a")})
        actual = observation({"a.txt": file_entry("a"), "b.txt": file_entry("b")})
        self.assertEqual(compare(expected, actual).status, FAIL)


class TestUnresolved(unittest.TestCase):
    def test_missing_required_field_is_unresolved_not_pass(self):
        actual = observation()
        actual.exit_status = None
        result = compare(observation(), actual)
        self.assertEqual(result.status, UNRESOLVED)

    def test_missing_entries_are_unresolved(self):
        actual = observation()
        actual.entries = None
        self.assertEqual(compare(observation(), actual).status, UNRESOLVED)


class TestPreState(unittest.TestCase):
    def test_mutating_workload_with_equal_prestate_passes(self):
        before = observation({"in.txt": file_entry("x")})
        after = observation({"out.txt": file_entry("y")})
        result = compare(
            after,
            after,
            workload_id="E001-035",
            fresh_prestate=before,
            reuse_prestate=before,
        )
        self.assertEqual(result.status, PASS)

    def test_mutating_workload_with_unequal_prestate_is_unresolved(self):
        fresh_before = observation({"in.txt": file_entry("x")})
        reuse_before = observation({"in.txt": file_entry("changed")})
        after = observation({"out.txt": file_entry("y")})
        result = compare(
            after,
            after,
            workload_id="E001-035",
            fresh_prestate=fresh_before,
            reuse_prestate=reuse_before,
        )
        self.assertEqual(result.status, UNRESOLVED)

    def test_mutating_workload_without_prestates_is_unresolved(self):
        result = compare(observation(), observation(), workload_id="E001-126")
        self.assertEqual(result.status, UNRESOLVED)

    def test_prestate_digest_is_stable_and_sensitive(self):
        a = {"/w/in.txt": file_entry("x")}
        b = {"/w/in.txt": file_entry("x", mode=0o600)}
        self.assertEqual(prestate_digest(observation(a)), prestate_digest(observation(a)))
        self.assertNotEqual(prestate_digest(observation(a)), prestate_digest(observation(b)))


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
