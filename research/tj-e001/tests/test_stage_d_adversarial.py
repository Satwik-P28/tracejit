"""Stage D adversarial acceptance suite for TJ-E001 revision 1.3.12.

The baseline is the producer-generated synthetic pilot bundle from
``tests/test_pilot_bundle_integration.py``. One valid baseline is generated and
accepted (PILOT PASS). Every adversarial case copies that baseline, mutates the
copy and asserts the exact rejection reason or correctness disposition.

No complete trial, control or contract record is constructed by hand. No
economic workload is executed. All test-only approval boundaries stay active.

Categories (independent review, Stage D):
1. contract report contradiction      test_contract_report_contradiction
2. transition contradiction           test_transition_contradiction
3. direct-output contradiction        test_direct_output_contradiction
4. attempt completeness               test_attempt_completeness
5. diagnostic integrity               test_diagnostic_integrity
6. control reconstruction             test_control_reconstruction
7. invocation identity                test_invocation_identity
8. correctness precedence             test_correctness_precedence
"""

import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(STUDY_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT))
if str(STUDY_ROOT / "corpus") not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT / "corpus"))

from harness import evidence, verifier  # noqa: E402
from tests import test_pilot_bundle_integration as baseline  # noqa: E402

CONTRACT = "allocator-entropy-v1"


def _load_jsonl(path):
    return [json.loads(line) for line in pathlib.Path(path).read_text().splitlines()
            if line.strip()]


def _write_jsonl(path, rows):
    pathlib.Path(path).write_text("".join(json.dumps(row, sort_keys=True) + "\n"
                                          for row in rows))


def _load_json(path):
    return json.loads(pathlib.Path(path).read_text())


def _write_json(path, value):
    pathlib.Path(path).write_text(json.dumps(value))


def _attempt(rows, attempt_id):
    matches = [row for row in rows if row.get("attempt_id") == attempt_id]
    if len(matches) != 1:
        raise AssertionError("expected one attempt %r, found %d"
                             % (attempt_id, len(matches)))
    return matches[0]


def _report_bytes(payload):
    return json.dumps(payload, sort_keys=True).encode()


class TestStageDAdversarial(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = pathlib.Path(cls.temporary.name)
        cls.pin = baseline._pin()
        cls.approved = baseline._approved(cls.pin)
        cls.artifacts = baseline._artifacts()
        cls.grant = baseline._pilot_grant(cls.pin.fingerprint)
        with baseline.approval_boundaries(cls.pin, cls.approved, cls.artifacts,
                                          cls.grant, production=True):
            result, cls.baseline, cls.grant_path, _standins = baseline.produce_baseline(
                cls.root / "baseline-root", grant=cls.grant)
            cls.baseline_report = verifier.verify_run_bundle(
                cls.baseline, grant_path=cls.grant_path)
        if result.status != "complete" or not cls.baseline_report.ok:
            raise AssertionError("the baseline bundle is not accepted: %s"
                                 % (cls.baseline_report.problems,))
        if cls.baseline_report.decision.state != "PILOT PASS":
            raise AssertionError("the baseline did not reach PILOT PASS")
        cls.copy_sequence = 0

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def copy(self):
        """An independent copy of the accepted baseline."""
        type(self).copy_sequence += 1
        target = self.root / ("copy-%02d" % self.copy_sequence)
        shutil.copytree(self.baseline, target)
        self.addCleanup(shutil.rmtree, target, True)
        return target

    def verify(self, target):
        with baseline.approval_boundaries(self.pin, self.approved, self.artifacts,
                                          self.grant, production=False):
            return verifier.verify_run_bundle(target, grant_path=self.grant_path)

    def rejection(self, target):
        """The exact rejection reason. A structural defect raises; a control or
        correctness defect is a refused report. Both are rejections."""
        with baseline.approval_boundaries(self.pin, self.approved, self.artifacts,
                                          self.grant, production=False):
            try:
                report = verifier.verify_run_bundle(target,
                                                    grant_path=self.grant_path)
            except verifier.VerificationError as error:
                return str(error)
        if report.ok:
            self.fail("the mutated bundle was accepted")
        reasons = "; ".join(report.problems)
        if report.decision is not None and report.decision.reason:
            reasons = "%s; %s" % (reasons, report.decision.reason)
        return reasons

    # 1
    def test_contract_report_contradiction(self):
        """An original native-engine report no longer agrees with its evidence."""
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        attempt = _attempt(rows, "contract:%s:native_separates:run" % CONTRACT)
        payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
        self.assertEqual(payload["kind"], "Executed")
        payload["kind"] = "Reused"
        payload["cache_decision"] = {"decision": "Reused", "reason": "synthetic"}
        raw = _report_bytes(payload)
        attempt["stdout_hex"] = raw.hex()
        attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertIn("disagrees with the embedded evidence", message)
        self.assertIn("contract:%s:native_separates:run" % CONTRACT, message)

    # 2
    def test_transition_contradiction(self):
        """The engine decision contradicts its registered transition."""
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        attempt_id = "contract:%s:verified_reuse:run" % CONTRACT
        substituted = {"kind": "executed", "cache_decision": "Executed",
                       "decision_reason": "synthetic",
                       "classification": "Guarded", "eligible_for_reuse": True}
        _attempt(rows, attempt_id)["report"] = dict(substituted)
        _write_jsonl(path, rows)
        reference_path = target / "contract-reference.json"
        references = _load_json(reference_path)
        for item in references[CONTRACT]["attempts"]:
            if item.get("attempt_id") == attempt_id:
                item["report"] = dict(substituted)
        _write_json(reference_path, references)
        message = self.rejection(target)
        self.assertIn("transition decision disagrees", message)

    # 3
    def test_direct_output_contradiction(self):
        """A direct execution's retained bytes no longer match what it delivered."""
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        attempt = _attempt(rows, "contract:%s:cold_guarded:reference" % CONTRACT)
        raw = b"contradicted-direct-output\n"
        attempt["stdout_hex"] = raw.hex()
        attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertIn("does not match the delivered stream", message)

    # 4
    def test_attempt_completeness(self):
        """A missing process attempt and a repeated phase are both refused."""
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        process = next(row for row in rows
                       if row.get("phase") == "process"
                       and row.get("workload_id") == "E001-101")
        coordinate = (process["workload_id"], process["n"], process["trial"],
                      process["arm"], process["index"])
        remaining = [row for row in rows
                     if (row.get("workload_id"), row.get("n"), row.get("trial"),
                         row.get("arm"), row.get("index")) != coordinate
                     or row.get("phase") != "process"]
        self.assertEqual(len(remaining), len(rows) - 1)
        _write_jsonl(path, remaining)
        message = self.rejection(target)
        self.assertIn("has no process attempt at its accepted retry", message)

        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        process = next(row for row in rows
                       if row.get("phase") == "process"
                       and row.get("workload_id") == "E001-111")
        duplicate = dict(process)
        duplicate["attempt_id"] = process["attempt_id"] + ":repeat"
        rows.append(duplicate)
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertIn("repeats the process attempt at retry 0", message)

    # 5
    def test_diagnostic_integrity(self):
        """Retained diagnostic bytes must reconstruct their own digest."""
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        attempt = next(row for row in rows
                       if row.get("arm") == "tracejit"
                       and row.get("phase") == "observation"
                       and row.get("workload_id") == "E001-001")
        self.assertTrue(attempt.get("diagnostics_hex") is not None)
        attempt["diagnostics_hex"] = "00"
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertIn("diagnostic bytes do not match their digest", message)

    # 6
    def test_control_reconstruction(self):
        """A claimed control decision must be produced by its original report."""
        target = self.copy()
        path = target / "controls.json"
        controls = _load_json(path)
        control = controls[0]
        self.assertEqual(control["kind"], "forced_hit_readonly")
        control["cold_report"]["decision"]["kind"] = "reused"
        control["cold_report_sha256"] = evidence.manifest_sha256(control["cold_report"])
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("cold report decision contradicts its original bytes", message)

    # 7
    def test_invocation_identity(self):
        """A substituted runtime identity contradicts the retained report."""
        target = self.copy()
        path = target / "controls.json"
        controls = _load_json(path)
        control = controls[0]
        explanation = control["explain_record"]
        explanation["identity"]["runtime_identity"] = {"kind": "substituted-runtime"}
        raw = json.dumps(explanation, sort_keys=True, separators=(",", ":")).encode()
        control["explain_sha256"] = evidence.manifest_sha256(explanation)
        control["explain_bytes_hex"] = raw.hex()
        control["explain_raw_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("cold report runtime_identity contradicts the explanation identity",
                      message)

    # 8
    def test_correctness_precedence(self):
        """Established incorrect reuse survives an unrelated bundle defect."""
        target = self.copy()
        trials_path = target / "trials.jsonl"
        records = _load_jsonl(trials_path)
        record = next(item for item in records
                      if any(invocation.get("outcome") == "verified_reuse"
                             for invocation in item["tracejit"]))
        invocation = next(item for item in record["tracejit"]
                          if item.get("outcome") == "verified_reuse")
        contradicted = b"contradicted-delivery\n"
        manifest = dict(invocation["observation_manifest"])
        manifest["stdout_sha256"] = hashlib.sha256(contradicted).hexdigest()
        rebuilt = evidence.observation_from_manifest(manifest)
        invocation["observation"] = rebuilt
        invocation["observation_manifest"] = manifest
        invocation["outcome"] = "incorrect_hit"
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout_sha256 differs"]
        _write_jsonl(trials_path, records)
        evidence.BlobStore(target / "blobs").put(contradicted)

        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        control_id = next(row["attempt_id"] for row in rows
                          if row.get("scope") == "control")
        rows = [row for row in rows if row.get("attempt_id") != control_id]
        _write_jsonl(path, rows)

        report = self.verify(target)
        self.assertFalse(report.ok)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE",
                         report.decision.reason)
        self.assertIn(record["workload_id"], report.incorrect_hits)

        # An unsupported correctness claim is refused as a structural defect.
        target = self.copy()
        trials_path = target / "trials.jsonl"
        records = _load_jsonl(trials_path)
        record = next(item for item in records
                      if any(invocation.get("outcome") == "verified_reuse"
                             for invocation in item["tracejit"]))
        invocation = next(item for item in record["tracejit"]
                          if item.get("outcome") == "verified_reuse")
        invocation["outcome"] = "incorrect_hit"
        _write_jsonl(trials_path, records)
        report = self.verify(target)
        self.assertFalse(report.ok)
        self.assertNotEqual(report.decision.state, "CORRECTNESS FAILURE")
        self.assertTrue(any("incorrect hit without a failing observation" in problem
                            for problem in report.problems), report.problems)


if __name__ == "__main__":
    unittest.main()
