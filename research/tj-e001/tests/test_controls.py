"""Focused invariant tests for the registered control evidence.

These tests never execute a workload, the production binary or a benchmark.
They exercise the evidence helpers that bind a control explanation to its cold
execution, retain independent native references and reconstruct the registered
mutation from original bytes.
"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from harness import controls, evidence, oracle


class _Report:
    def __init__(self, execution_id="exec-1", decision=None):
        self.execution_id = execution_id
        self._decision = decision or {
            "kind": "executed",
            "cache_decision": "Executed",
            "decision_reason": "cold",
            "classification": "PROVEN",
            "eligible_for_reuse": True,
        }

    def decision(self):
        return dict(self._decision)


class TestColdReport(unittest.TestCase):
    def test_cold_report_binds_execution_command_and_environment(self):
        env = {"PATH": "/bin", "TMPDIR": "/tmp", "LC_ALL": "C", "UNRELATED": "x"}
        first = controls._cold_report(_Report("exec-1"), ["sed", "lines.txt"], env)
        second = controls._cold_report(_Report("exec-2"), ["sed", "lines.txt"], env)
        self.assertEqual(first["report"]["execution_id"], "exec-1")
        self.assertEqual(first["report"]["argv"], ["sed", "lines.txt"])
        self.assertNotEqual(first["sha256"], second["sha256"])
        self.assertEqual(
            first["report"]["environment_sha256"],
            controls._effective_environment_sha256(
                {"LC_ALL": "C", "TMPDIR": "/tmp", "PATH": "/bin"}))
        self.assertNotEqual(
            first["report"]["environment_sha256"],
            controls._effective_environment_sha256(
                {"PATH": "/bin", "TMPDIR": "/tmp2", "LC_ALL": "C"}))

    def test_environment_digest_ignores_unregistered_keys(self):
        first = controls._effective_environment_sha256({"PATH": "/bin", "HOME": "/home/a"})
        second = controls._effective_environment_sha256(
            {"HOME": "/home/a", "PATH": "/bin", "EXTRA": "ignored"})
        self.assertEqual(first, second)


class TestMutation(unittest.TestCase):
    def test_mutation_returns_original_and_new_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "lines.txt"
            original = b"first line\nsecond line\n"
            target.write_bytes(original)
            changed = controls._mutate_selected_line(root, ("lines.txt",))
            self.assertEqual(len(changed), 1)
            self.assertEqual(changed[0]["path"], "lines.txt")
            self.assertEqual(changed[0]["before"], original)
            self.assertNotEqual(changed[0]["after"], original)
            self.assertEqual(hashlib.sha256(changed[0]["before"]).hexdigest(),
                             hashlib.sha256(original).hexdigest())
            self.assertEqual(target.read_bytes(), changed[0]["after"])

    def test_missing_dependency_is_a_control_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(controls.ControlError):
                controls._mutate_selected_line(Path(tmp), ("missing.txt",))


class TestPrestateEvidence(unittest.TestCase):
    def test_prestate_manifest_and_blob_are_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "lines.txt").write_bytes(b"line 1\nline 2\n")
            prestate = oracle.capture_tree(root)
            store = evidence.BlobStore(root / "blobs")
            record = controls._prestate_record(prestate, store)
            self.assertEqual(record["sha256"], oracle.prestate_digest(prestate))
            self.assertEqual(record["manifest"], controls._prestate_manifest(prestate))
            self.assertEqual(record["sha256"], oracle.prestate_digest(prestate))
            self.assertTrue(record["manifest"]["entries"])
            self.assertTrue(evidence.verify_blobs(record["manifest"], store) == [])


if __name__ == "__main__":
    unittest.main()
