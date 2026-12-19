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

import copy
import dataclasses
import hashlib
import json
import pathlib
import shutil
import sys
import tempfile
import unittest
from unittest import mock

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(STUDY_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT))
if str(STUDY_ROOT / "corpus") not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT / "corpus"))

from harness import evidence, grant as grants, registry, verifier  # noqa: E402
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


def _environment_sha(environment):
    keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
            "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
    payload = {key: environment.get(key, "") for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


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
        """The engine decision contradicts its registered transition.

        The original report bytes are rewritten and re-digested together with
        their embedded copy, so the only remaining contradiction is between the
        reconstructed decision and the registered transition.
        """
        target = self.copy()
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        attempt_id = "contract:%s:verified_reuse:run" % CONTRACT
        attempt = _attempt(rows, attempt_id)
        payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
        self.assertEqual(payload["kind"], "Reused")
        payload["kind"] = "Executed"
        payload["cache_decision"] = {"decision": "Executed", "reason": "synthetic"}
        raw = _report_bytes(payload)
        substituted = {"kind": "executed", "cache_decision": "Executed",
                       "decision_reason": "synthetic",
                       "classification": "Guarded", "eligible_for_reuse": True}
        attempt["report"] = dict(substituted)
        attempt["stdout_hex"] = raw.hex()
        attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_jsonl(path, rows)
        reference_path = target / "contract-reference.json"
        references = _load_json(reference_path)
        for item in references[CONTRACT]["attempts"]:
            if item.get("attempt_id") == attempt_id:
                item["report"] = dict(substituted)
                item["stdout_hex"] = raw.hex()
                item["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_json(reference_path, references)
        message = self.rejection(target)
        self.assertIn("transition decision disagrees", message)
        self.assertNotIn("disagrees with the embedded evidence", message)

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
        """A substituted target executable contradicts the retained evidence.

        The engine digest is the approved pin and the runtime identity is the
        approved host identity. The target command executable is the identity a
        retained explanation can name, so that is the substituted boundary.
        """
        target = self.copy()
        path = target / "controls.json"
        controls = _load_json(path)
        control = controls[0]
        explanation = control["explain_record"]
        retained = control["target_executable"]["digest"]
        self.assertEqual(explanation["identity"]["executable_hash"], retained)
        explanation["identity"]["executable_hash"] = "9" * 64
        raw = json.dumps(explanation, sort_keys=True, separators=(",", ":")).encode()
        control["explain_sha256"] = evidence.manifest_sha256(explanation)
        control["explain_bytes_hex"] = raw.hex()
        control["explain_raw_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("target executable identity contradicts the retained explanation",
                      message)

    # 7b
    def _rewrite_explanation(self, control, mutate):
        explanation = control["explain_record"]
        mutate(explanation)
        raw = json.dumps(explanation, sort_keys=True,
                         separators=(",", ":")).encode()
        control["explain_sha256"] = evidence.manifest_sha256(explanation)
        control["explain_bytes_hex"] = raw.hex()
        control["explain_raw_sha256"] = hashlib.sha256(raw).hexdigest()

    def _first_control(self, target):
        path = target / "controls.json"
        controls = _load_json(path)
        return path, controls, controls[0]

    def test_production_runtime_schema(self):
        """A host-shaped runtime identity is not the production object."""
        target = self.copy()
        path, controls, control = self._first_control(target)

        def mutate(explanation):
            explanation["identity"]["runtime_identity"] = {
                "kernel": "synthetic-kernel", "machine": "x86_64"}

        self._rewrite_explanation(control, mutate)
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("does not have exactly the production fields", message)
        self.assertIn(control["kind"], message)

    def test_missing_runtime_identity_evidence(self):
        """Mandatory runtime identity evidence cannot be omitted."""
        target = self.copy()
        path, controls, control = self._first_control(target)
        del control["runtime_identity_sha256"]
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("the runtime identity digest is not retained", message)

    def test_incompatible_hash_algorithm(self):
        """A SHA-256 target digest is not the production BLAKE3 identity."""
        target = self.copy()
        path, controls, control = self._first_control(target)
        control["target_executable"]["algorithm"] = "sha256"
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("does not name the production BLAKE3 algorithm", message)

        target = self.copy()
        path, controls, control = self._first_control(target)
        control["target_executable"]["digest"] = hashlib.sha256(
            open(control["target_executable"]["path"], "rb").read()).hexdigest()
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("target executable evidence does not reconstruct the artifact",
                      message)

    def disposition(self, target):
        """("raised", message) or ("report", report). Both are refusals."""
        with baseline.approval_boundaries(self.pin, self.approved, self.artifacts,
                                          self.grant, production=False):
            try:
                report = verifier.verify_run_bundle(target,
                                                    grant_path=self.grant_path)
            except verifier.VerificationError as error:
                return "raised", str(error)
        return "report", report

    @staticmethod
    def _reused_invocation(records):
        record = next(item for item in records
                      if any(invocation.get("outcome") == "verified_reuse"
                             for invocation in item["tracejit"]))
        invocation = next(item for item in record["tracejit"]
                          if item.get("outcome") == "verified_reuse")
        return record, invocation

    @staticmethod
    def _rewrite_invocation(target, record, invocation, delivered):
        """Make the summary and the original process report say the same thing.

        The delivered stream, its digest, the retained CLI report and the trial
        observation are rewritten together, so the evidence stays internally
        consistent. Only the delivery itself is incorrect.
        """
        manifest = dict(invocation["observation_manifest"])
        manifest["stdout_sha256"] = hashlib.sha256(delivered).hexdigest()
        invocation["observation"] = evidence.observation_from_manifest(manifest)
        invocation["observation_manifest"] = manifest
        invocation["outcome"] = "incorrect_hit"
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout_sha256 differs"]
        evidence.BlobStore(target / "blobs").put(delivered)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        path = target / "raw-attempts.jsonl"
        attempts = _load_jsonl(path)
        for attempt in attempts:
            if (attempt.get("workload_id"), attempt.get("n"), attempt.get("trial"),
                    attempt.get("arm"), attempt.get("index")) != coordinate:
                continue
            payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
            payload["stdout_bytes"] = list(delivered)
            raw = _report_bytes(payload)
            attempt["stdout_hex"] = raw.hex()
            attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
            if attempt.get("phase") == "observation":
                attempt["delivered_stdout_sha256"] = hashlib.sha256(
                    delivered).hexdigest()
        _write_jsonl(path, attempts)
        return attempts

    # 8
    def test_correctness_precedence(self):
        """Only internally consistent incorrect reuse is a correctness finding."""
        contradicted = b"contradicted-delivery\n"

        # (a) A genuine incorrect reuse survives an unrelated bundle defect.
        target = self.copy()
        trials_path = target / "trials.jsonl"
        records = _load_jsonl(trials_path)
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, contradicted)
        _write_jsonl(trials_path, records)
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        control_id = next(row["attempt_id"] for row in rows
                          if row.get("scope") == "control")
        _write_jsonl(path, [row for row in rows
                            if row.get("attempt_id") != control_id])
        report = self.verify(target)
        self.assertFalse(report.ok)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE",
                         report.decision.reason)
        self.assertIn(record["workload_id"], report.incorrect_hits)

        # (b) A summary that contradicts the original process report is not an
        # established correctness failure.
        target = self.copy()
        trials_path = target / "trials.jsonl"
        records = _load_jsonl(trials_path)
        record, invocation = self._reused_invocation(records)
        manifest = dict(invocation["observation_manifest"])
        manifest["stdout_sha256"] = hashlib.sha256(contradicted).hexdigest()
        invocation["observation"] = evidence.observation_from_manifest(manifest)
        invocation["observation_manifest"] = manifest
        invocation["outcome"] = "incorrect_hit"
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout_sha256 differs"]
        evidence.BlobStore(target / "blobs").put(contradicted)
        _write_jsonl(trials_path, records)
        kind, payload = self.disposition(target)
        if kind == "report":
            self.assertNotEqual(payload.decision.state, "CORRECTNESS FAILURE")
        else:
            self.assertNotIn("established incorrect hit", payload)

        # (c) An unsupported incorrect_hit label is refused.
        target = self.copy()
        trials_path = target / "trials.jsonl"
        records = _load_jsonl(trials_path)
        record, invocation = self._reused_invocation(records)
        invocation["outcome"] = "incorrect_hit"
        _write_jsonl(trials_path, records)
        report = self.verify(target)
        self.assertFalse(report.ok)
        self.assertNotEqual(report.decision.state, "CORRECTNESS FAILURE")
        self.assertTrue(any("incorrect hit without a failing observation" in problem
                            for problem in report.problems), report.problems)

    # 8b
    def _control_incorrect_hit(self, target):
        """A miss control whose report, streams and observation agree on reuse."""
        path = target / "controls.json"
        controls = _load_json(path)
        control = next(item for item in controls
                       if item["kind"] == "forced_miss_read")
        stale = b"stale-reuse\n"
        digest = hashlib.sha256(stale).hexdigest()
        manifest = dict(control["second"]["observation_manifest"])
        manifest["stdout_sha256"] = digest
        control["second"]["observation"] = evidence.observation_from_manifest(manifest)
        control["second"]["observation_manifest"] = manifest
        control["second"]["reused"] = True
        evidence.BlobStore(target / "blobs").put(stale)
        for attempt in control["attempts"]:
            if attempt.get("phase") != "delivered":
                continue
            payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
            payload["kind"] = "Reused"
            payload["cache_decision"] = {"decision": "Reused", "reason": "synthetic"}
            payload["stdout_bytes"] = list(stale)
            raw = json.dumps(payload, sort_keys=True).encode()
            attempt["stdout_hex"] = raw.hex()
            attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
            attempt["delivered_stdout_sha256"] = digest
        _write_json(path, controls)
        attempts_path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(attempts_path)
        recorded = {item["attempt_id"]: item for item in control["attempts"]}
        for row in rows:
            if row.get("scope") != "control":
                continue
            item = recorded.get(row.get("attempt_id"))
            if item is None:
                continue
            for name in ("stdout_hex", "stdout_sha256", "delivered_stdout_sha256"):
                row[name] = item[name]
        _write_jsonl(attempts_path, rows)
        return control

    def test_control_reuse_flag_contradicts_its_report(self):
        """A control flag that its original report does not carry is refused."""
        target = self.copy()
        path, controls, control = self._first_control(target)
        self.assertEqual(control["kind"], "forced_hit_readonly")
        control["second"]["reused"] = False
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("delivered report reuse decision contradicts the control summary",
                      message)

    def test_contradictory_control_correctness(self):
        """A correctness claim its own evidence contradicts is refused."""
        target = self.copy()
        path = target / "controls.json"
        controls = _load_json(path)
        control = next(item for item in controls
                       if item["kind"] == "forced_miss_read")
        control["second"]["reused"] = True
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("delivered report reuse decision contradicts the control summary",
                      message)

        # A consistent claimed reuse whose observation no longer reconstructs
        # from its manifest is also refused, not counted.
        target = self.copy()
        control = self._control_incorrect_hit(target)
        path = target / "controls.json"
        controls = _load_json(path)
        claimed = next(item for item in controls
                       if item["kind"] == control["kind"])
        claimed["second"]["observation_manifest"] = {
            "stdout_sha256": hashlib.sha256(b"").hexdigest(),
            "stderr_sha256": hashlib.sha256(b"").hexdigest(),
            "exit_status": 0, "entries": []}
        _write_json(path, controls)
        message = self.rejection(target)
        self.assertIn("delivered manifest contradicts the recomputed observation",
                      message)
        self.assertNotIn("established incorrect hit", message)

    def test_simultaneous_trial_and_control_failures(self):
        """Both independently established failures are reported."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"trial-contradicted\n")
        _write_jsonl(target / "trials.jsonl", records)
        control = self._control_incorrect_hit(target)
        report = self.verify(target)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE",
                         report.decision.reason)
        self.assertFalse(report.totals.get("admissible"), report.totals)
        self.assertIn(record["workload_id"], report.incorrect_hits)
        self.assertIn("control:%s" % control["kind"], report.incorrect_hits)
        self.assertEqual(len(report.incorrect_hits),
                         len(set(report.incorrect_hits)))

    def test_contradictory_summary_and_attempt_digest(self):
        """A summary and an attempt digest that agree with each other but not
        with the original report establish nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        delivered = b"agreed-but-unreported\n"
        digest = hashlib.sha256(delivered).hexdigest()
        manifest = dict(invocation["observation_manifest"])
        manifest["stdout_sha256"] = digest
        invocation["observation"] = evidence.observation_from_manifest(manifest)
        invocation["observation_manifest"] = manifest
        invocation["outcome"] = "incorrect_hit"
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout_sha256 differs"]
        evidence.BlobStore(target / "blobs").put(delivered)
        _write_jsonl(target / "trials.jsonl", records)
        attempts_path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(attempts_path)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) != coordinate:
                continue
            if row.get("phase") == "observation":
                row["delivered_stdout_sha256"] = digest
        _write_jsonl(attempts_path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn(record["workload_id"], message)
        self.assertIn("original report stdout contradicts the observation", message)

    # R15-B5: the mandatory local supporting-evidence cases.
    def test_report_bytes_contradicting_their_digest(self):
        """An attempt whose bytes do not match its digest establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"digest-contradicted\n")
        _write_jsonl(target / "trials.jsonl", records)
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) == coordinate \
                    and row.get("phase") == "observation":
                row["stdout_sha256"] = hashlib.sha256(b"other-bytes").hexdigest()
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn(record["workload_id"], message)
        self.assertIn("do not match their digest", message)

    def test_fresh_reference_contradicting_its_bytes(self):
        """A fresh reference that its own bytes do not reproduce is no support."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation,
                                 b"reference-contradicted\n")
        fresh = next(item for item in record["fresh"]
                     if item["index"] == invocation["index"])
        manifest = dict(fresh["observation_manifest"])
        manifest["stdout_sha256"] = hashlib.sha256(b"invented-reference\n").hexdigest()
        fresh["observation"] = evidence.observation_from_manifest(manifest)
        fresh["observation_manifest"] = manifest
        _write_jsonl(target / "trials.jsonl", records)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("the fresh reference", message)

    def test_control_report_contradicting_delivered_stdout(self):
        """A control report that claims reuse but carries other bytes establishes
        no control failure."""
        target = self.copy()
        control = self._control_incorrect_hit(target)
        path = target / "controls.json"
        controls = _load_json(path)
        claimed = next(item for item in controls
                       if item["kind"] == control["kind"])
        for attempt in claimed["attempts"]:
            if attempt.get("phase") != "delivered":
                continue
            payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
            payload["stdout_bytes"] = list(b"contradicted-control-delivery\n")
            raw = json.dumps(payload, sort_keys=True).encode()
            attempt["stdout_hex"] = raw.hex()
            attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_json(path, controls)
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        recorded = {item["attempt_id"]: item for item in claimed["attempts"]}
        for row in rows:
            if row.get("scope") != "control" or row.get("control") != claimed["kind"]:
                continue
            item = recorded.get(row.get("attempt_id"))
            if item is None:
                continue
            row["stdout_hex"] = item["stdout_hex"]
            row["stdout_sha256"] = item["stdout_sha256"]
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("does not establish", message)
        self.assertIn("report stdout contradicts the observation", message)

    def test_control_raw_attempt_contradicting_the_embedded_attempt(self):
        """A raw attempt that disagrees with its embedded copy establishes no
        control failure."""
        target = self.copy()
        control = self._control_incorrect_hit(target)
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        raw = json.dumps({"kind": "Reused"}, sort_keys=True).encode()
        for row in rows:
            if row.get("scope") == "control" \
                    and row.get("control") == control["kind"] \
                    and row.get("phase") == "delivered":
                row["stdout_hex"] = raw.hex()
                row["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("raw attempt", message)
        self.assertIn("disagrees", message)

    # R15-B3: a coordinated substitution with a real digest from another file.
    def test_contract_target_substitution_with_a_real_digest(self):
        """Target evidence must resolve from the recorded command and environment.

        Every copy names the registered argv[0] and carries the genuine BLAKE3
        digest and length of a different, existing executable. Rejecting a
        fabricated digest would not establish this; the path must come from the
        registered command, the recorded environment and the execution cwd.
        """
        target = self.copy()
        from harness import production_identity
        replacement = pathlib.Path("/bin/true").resolve()
        digest, length = production_identity.blake3_file(replacement)
        record = {"argv0": "sed", "path": str(replacement), "length": length,
                  "algorithm": "blake3", "digest": digest}
        path = target / "contract-reference.json"
        references = _load_json(path)
        for item in references.values():
            for check in item["checks"].values():
                check["evidence"]["target_executable"] = dict(record)
                for side in ("run", "reference"):
                    check["evidence"][side]["target_executable"] = dict(record)
            for attempt in item["attempts"]:
                attempt["target_executable"] = dict(record)
        _write_json(path, references)
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if row.get("scope") == "contract-reference":
                row["target_executable"] = dict(record)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertIn("resolves another file", message)

    # R15-B4: the approved boundary.
    def test_break_even_requires_authenticated_identities(self):
        with self.assertRaises(verifier.VerificationError):
            verifier.verify_break_even(
                {}, baseline.POPULATION, controls=[], host_stability={},
                expected_environment="a" * 64, blobs=None)

    def test_approved_environment_without_identity_is_refused(self):
        from harness import experiment
        for missing in ("execution_runtime_identity", "runtime_identity_sha256",
                        "runtime_identity_algorithm", "host_fingerprint"):
            payload = dict(self.approved)
            del payload[missing]
            with tempfile.TemporaryDirectory() as directory:
                path = pathlib.Path(directory) / "approved.json"
                path.write_text(json.dumps(payload))
                with self.assertRaises(experiment.ExperimentError):
                    experiment.load_approved_environment(path, require_identity=True)

    def test_approved_host_fingerprint_is_reconstructed(self):
        from harness import experiment
        payload = dict(self.approved, host_fingerprint="0" * 64)
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "approved.json"
            path.write_text(json.dumps(payload))
            with self.assertRaises(experiment.ExperimentError):
                experiment.load_approved_environment(path, require_identity=True)

    def test_valid_hit_survives_an_invalid_sibling(self):
        """One invalid invocation does not suppress a valid incorrect reuse."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"sibling-survived\n")
        _write_jsonl(target / "trials.jsonl", records)
        sibling = next(item for item in record["tracejit"]
                       if item["index"] != invocation["index"])
        attempts_path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(attempts_path)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", sibling["index"])
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) == coordinate \
                    and row.get("phase") == "observation":
                row["stdout_hex"] = b"not-a-report".hex()
                row["stdout_sha256"] = hashlib.sha256(b"not-a-report").hexdigest()
        _write_jsonl(attempts_path, rows)
        report = self.verify(target)
        self.assertFalse(report.ok)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE",
                         report.decision.reason)
        self.assertIn(record["workload_id"], report.incorrect_hits)
        self.assertTrue(any("i=%d" % sibling["index"] in item
                            for item in report.excluded), report.excluded)

    # R16-B1: both sides of a control correctness comparison are reconstructed.
    def _substitute_reference(self, target, kind, replacement):
        """A replacement reference observation with a consistent manifest/blob."""
        path = target / "controls.json"
        controls = _load_json(path)
        control = next(item for item in controls if item["kind"] == kind)
        digest = hashlib.sha256(replacement).hexdigest()
        manifest = dict(control["reference"]["observation_manifest"])
        manifest["stdout_sha256"] = digest
        control["reference"]["observation"] = evidence.observation_from_manifest(
            manifest)
        control["reference"]["observation_manifest"] = manifest
        evidence.BlobStore(target / "blobs").put(replacement)
        _write_json(path, controls)
        return control

    def test_control_reference_contradicting_original_process_output(self):
        """R16-B1: a substituted reference observation establishes nothing.

        The observation, its manifest and its blob agree with each other and
        the delivered side is a valid reuse. Only the unchanged original
        direct-reference process bytes contradict the substituted observation.
        """
        target = self.copy()
        self._substitute_reference(target, "forced_hit_readonly",
                                   b"substituted-reference\n")
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("reference attempt stream is not the observation", message)

    def test_forced_hit_reference_contradicting_original_process_output(self):
        """R16-B2/R16-B1: the same rule applies to every forced-hit kind."""
        target = self.copy()
        self._substitute_reference(target, "forced_hit_output",
                                   b"substituted-output-reference\n")
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("reference attempt stream is not the observation", message)

    # R16-B2: forced-hit controls use the same correctness gate.
    def _forced_hit_incorrect(self, target, *, contradict_report=False):
        """A forced-hit control whose report, streams and observation agree."""
        path = target / "controls.json"
        controls = _load_json(path)
        control = next(item for item in controls
                       if item["kind"] == "forced_hit_readonly")
        stale = b"stale-hit\n"
        digest = hashlib.sha256(stale).hexdigest()
        manifest = dict(control["second"]["observation_manifest"])
        manifest["stdout_sha256"] = digest
        control["second"]["observation"] = evidence.observation_from_manifest(manifest)
        control["second"]["observation_manifest"] = manifest
        control["second"]["reused"] = True
        evidence.BlobStore(target / "blobs").put(stale)
        for attempt in control["attempts"]:
            if attempt.get("phase") != "delivered":
                continue
            payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
            payload["kind"] = "Reused"
            payload["cache_decision"] = {"decision": "Reused", "reason": "synthetic"}
            payload["stdout_bytes"] = list(
                b"contradicted-hit-delivery\n" if contradict_report else stale)
            raw = json.dumps(payload, sort_keys=True).encode()
            attempt["stdout_hex"] = raw.hex()
            attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
            attempt["delivered_stdout_sha256"] = digest
        _write_json(path, controls)
        attempts_path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(attempts_path)
        recorded = {item["attempt_id"]: item for item in control["attempts"]}
        for row in rows:
            if row.get("scope") != "control":
                continue
            item = recorded.get(row.get("attempt_id"))
            if item is None:
                continue
            for name in ("stdout_hex", "stdout_sha256", "delivered_stdout_sha256"):
                row[name] = item[name]
        _write_jsonl(attempts_path, rows)
        return control

    def test_forced_hit_valid_incorrect_reuse_is_a_correctness_failure(self):
        """R16-B2: a forced-hit incorrect reuse is established by the same gate."""
        target = self.copy()
        control = self._forced_hit_incorrect(target)
        report = self.verify(target)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE",
                         report.decision.reason)
        self.assertIn("control:%s" % control["kind"], report.incorrect_hits)
        self.assertFalse(report.totals.get("admissible"), report.totals)

    def test_forced_hit_report_contradicting_delivered_output(self):
        """R16-B2: a forced-hit report that carries other bytes establishes nothing."""
        target = self.copy()
        self._forced_hit_incorrect(target, contradict_report=True)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("report stdout is not the delivered observation", message)

    def test_forced_hit_raw_attempt_contradicting_the_embedded_attempt(self):
        """R16-B2: a forced-hit raw attempt that disagrees establishes nothing."""
        target = self.copy()
        control = self._forced_hit_incorrect(target)
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        raw = json.dumps({"kind": "Reused"}, sort_keys=True).encode()
        for row in rows:
            if row.get("scope") == "control" \
                    and row.get("control") == control["kind"] \
                    and row.get("phase") == "delivered":
                row["stdout_hex"] = raw.hex()
                row["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("raw attempt", message)
        self.assertIn("disagrees", message)

    # R16-B3: the local supporting evidence fails closed on its own defects.
    def test_local_missing_supporting_manifest(self):
        """R16-B3: a missing observation manifest establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"manifest-absent\n")
        del invocation["observation_manifest"]
        _write_jsonl(target / "trials.jsonl", records)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn(record["workload_id"], message)
        self.assertIn("has no structured observation manifest", message)

    def test_local_corrupt_supporting_blob(self):
        """R16-B3: a corrupt supporting blob establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"blob-corrupted\n")
        _write_jsonl(target / "trials.jsonl", records)
        digest = hashlib.sha256(b"blob-corrupted\n").hexdigest()
        evidence.BlobStore(target / "blobs")._path(digest).write_bytes(b"tampered")
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn(record["workload_id"], message)

    def test_local_reference_prestate_mismatch(self):
        """R16-B3: a reference pre-state that is not the fresh pre-state is no support."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"prestate-mismatch\n")
        controls = _load_json(target / "controls.json")
        other = next(item for item in controls
                     if item.get("reuse_prestate_manifest"))
        fresh = next(item for item in record["fresh"]
                     if item["index"] == invocation["index"])
        fresh["prestate_sha256"] = other["reuse_prestate_sha256"]
        fresh["prestate_manifest"] = dict(other["reuse_prestate_manifest"])
        fresh["reference_prestate_sha256"] = other["reuse_prestate_sha256"]
        fresh["reference_prestate_manifest"] = dict(other["reuse_prestate_manifest"])
        _write_jsonl(target / "trials.jsonl", records)
        # The fresh attempts describe the substituted pre-state, so only the
        # reference comparison remains inconsistent.
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) == (
                        record["workload_id"], record["n"], record["trial"],
                        "fresh", invocation["index"]):
                row["prestate_sha256"] = other["reuse_prestate_sha256"]
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("its reference pre-state is not the fresh pre-state", message)

    def test_local_mismatched_attempt_identity(self):
        """R16-B3: an attempt that is not the invocation's attempt is no support."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"identity-mismatch\n")
        invocation["attempt_id"] = invocation["attempt_id"] + "-stale"
        _write_jsonl(target / "trials.jsonl", records)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("its observation attempt is not its retained attempt", message)

    def test_local_reuse_outside_the_registered_schedule(self):
        """R16-B3: an incorrect reuse outside the authenticated schedule is no finding."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"schedule-outside\n")
        original = record["n"]
        record["n"] = original + 2
        _write_jsonl(target / "trials.jsonl", records)
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        for row in rows:
            if row.get("scope", "trial") == "trial" \
                    and row.get("workload_id") == record["workload_id"] \
                    and row.get("n") == original \
                    and row.get("trial") == record["trial"]:
                row["n"] = record["n"]
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("is not in the authenticated registered schedule", message)

    # R16-B4: the retained environment binds the contract resolution.
    def test_contract_path_and_executable_substitution(self):
        """R16-B4: a coordinated PATH and executable substitution is refused.

        A different directory holds an executable named ``sed`` with its own
        genuine digest, and the retained environment, its digest and every
        target record are rewritten consistently. Only the approved PATH can
        refuse this, because resolution succeeds inside the substituted PATH.
        """
        target = self.copy()
        from harness import production_identity
        fake_bin = target / "fake-bin"
        fake_bin.mkdir()
        shutil.copy2("/bin/true", fake_bin / "sed")
        replacement = (fake_bin / "sed").resolve()
        digest, length = production_identity.blake3_file(replacement)
        record = {"argv0": "sed", "path": str(replacement), "length": length,
                  "algorithm": "blake3", "digest": digest}
        path = target / "contract-reference.json"
        references = _load_json(path)
        for item in references.values():
            for check in item["checks"].values():
                block = check["evidence"]
                environment = dict(block.get("environment") or {})
                environment["PATH"] = str(fake_bin)
                environment_sha = _environment_sha(environment)
                block["environment"] = environment
                block["environment_sha256"] = environment_sha
                block["target_executable"] = dict(record)
                for side in ("run", "reference"):
                    block[side]["environment"] = dict(environment)
                    block[side]["environment_sha256"] = environment_sha
                    block[side]["target_executable"] = dict(record)
            for attempt in item["attempts"]:
                attempt["target_executable"] = dict(record)
        _write_json(path, references)
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if row.get("scope") == "contract-reference":
                row["target_executable"] = dict(record)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertIn("retained environment PATH is not the approved PATH", message)

    # R17-B1: the original direct-reference bytes and the delivered reference
    # digest must be the same bytes.
    def test_control_reference_digests_agree_with_substituted_observation(self):
        """R17-B1: a coordinated reference substitution establishes nothing.

        The observation, manifest, blob and delivered digests are changed in
        both attempt copies. The original direct process bytes stay unchanged,
        so they are the only remaining contradiction.
        """
        target = self.copy()
        replacement = b"coordinated-reference\n"
        control = self._substitute_reference(target, "forced_hit_readonly",
                                             replacement)
        digest = hashlib.sha256(replacement).hexdigest()
        for attempt in control["attempts"]:
            if attempt.get("phase") == "reference":
                attempt["delivered_stdout_sha256"] = digest
        path = target / "controls.json"
        controls = _load_json(path)
        claimed = next(item for item in controls if item["kind"] == control["kind"])
        for attempt in claimed["attempts"]:
            if attempt.get("phase") == "reference":
                attempt["delivered_stdout_sha256"] = digest
        _write_json(path, controls)
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if row.get("scope") == "control" \
                    and row.get("control") == claimed["kind"] \
                    and row.get("phase") == "reference":
                row["delivered_stdout_sha256"] = digest
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("original reference bytes are not the reference observation",
                      message)

    # R17-B2: the invocation coordinate and its supporting attempts.
    def test_local_out_of_range_invocation_index(self):
        """R17-B2: an invocation index at the repetition count establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"index-outside\n")
        old = invocation["index"]
        invocation["index"] = record["n"]
        # The fresh side moves with it, so the index range is the only defect.
        fresh = next(item for item in record["fresh"] if item["index"] == old)
        fresh["index"] = invocation["index"]
        _write_jsonl(target / "trials.jsonl", records)
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("index")) == (record["workload_id"], record["n"],
                                          record["trial"], old):
                row["index"] = invocation["index"]
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("outside the registered repetition count", message)

    def test_local_process_prestate_contradicts_the_invocation(self):
        """R17-B2: a supporting pre-state that is not the invocation's is no support."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation,
                                 b"prestate-contradicted\n")
        _write_jsonl(target / "trials.jsonl", records)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        changed = False
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) == coordinate \
                    and row.get("phase") in ("process", "observation"):
                # Both supporting copies agree with each other and disagree with
                # the invocation they support.
                row["prestate_sha256"] = "0" * 64
                changed = True
        self.assertTrue(changed)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("pre-state is not the invocation pre-state", message)

    def test_local_unregistered_retry_two(self):
        """R18-B1: an accepted retry outside {0, 1} establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"retry-two\n")
        old_id = invocation["attempt_id"]
        prefix = old_id[:-len(":0:observation")]
        invocation["retry"] = 2
        invocation["attempt_id"] = prefix + ":2:observation"
        _write_jsonl(target / "trials.jsonl", records)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) != coordinate:
                continue
            row["retry"] = 2
            if row.get("attempt_id") == old_id:
                row["attempt_id"] = invocation["attempt_id"]
            elif row.get("phase") == "process":
                row["attempt_id"] = prefix + ":2:process"
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("accepted retry is not registered", message)

    def test_local_retry_one_without_fault_record(self):
        """R18-B1: retry one without its fault record establishes nothing."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"retry-no-fault\n")
        old_id = invocation["attempt_id"]
        prefix = old_id[:-len(":0:observation")]
        invocation["retry"] = 1
        invocation["attempt_id"] = prefix + ":1:observation"
        _write_jsonl(target / "trials.jsonl", records)
        empty = hashlib.sha256(b"").hexdigest()
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        path = target / "raw-attempts.jsonl"
        rows = _load_jsonl(path)
        accepted = None
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) != coordinate:
                continue
            if row.get("phase") == "process":
                accepted = dict(row)
                row["attempt_id"] = prefix + ":1:process"
                row["retry"] = 1
            elif row.get("attempt_id") == old_id:
                row["attempt_id"] = invocation["attempt_id"]
                row["retry"] = 1
        self.assertIsNotNone(accepted)
        # The producer's fault path retains a failed, unobserved process attempt
        # at retry 0. Only the fault record is missing here.
        failed = dict(accepted)
        failed.update({
            "attempt_id": prefix + ":0:process", "retry": 0,
            "failed": True, "timed_out": False,
            "failure": "transient host fault", "process_observed": False,
            "stdout_hex": "", "stderr_hex": "",
            "stdout_sha256": empty, "stderr_sha256": empty,
            "delivered_stdout_sha256": empty, "delivered_stderr_sha256": empty,
            "diagnostics_hex": "", "diagnostics_sha256": empty,
        })
        rows.append(failed)
        _write_jsonl(path, rows)
        message = self.rejection(target)
        self.assertNotIn("established incorrect hit", message)
        self.assertIn("has no fault record", message)

    # R19-B1: the fault record itself must authorize the retry.
    def _local_findings(self, target):
        return verifier._local_correctness_findings(
            _load_jsonl(target / "trials.jsonl"),
            _load_jsonl(target / "raw-attempts.jsonl"),
            evidence.BlobStore(target / "blobs"),
            grants.build_schedule(self.grant),
            _load_jsonl(target / "faults.jsonl"))

    def _retry_one_baseline(self):
        """An incorrect reuse at retry one with the producer's fault record."""
        target = self.copy()
        records = _load_jsonl(target / "trials.jsonl")
        record, invocation = self._reused_invocation(records)
        self._rewrite_invocation(target, record, invocation, b"retry-hit\n")
        old_id = invocation["attempt_id"]
        prefix = old_id[:-len(":0:observation")]
        invocation["retry"] = 1
        invocation["attempt_id"] = prefix + ":1:observation"
        _write_jsonl(target / "trials.jsonl", records)
        coordinate = (record["workload_id"], record["n"], record["trial"],
                      "tracejit", invocation["index"])
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        accepted = None
        for row in rows:
            if (row.get("workload_id"), row.get("n"), row.get("trial"),
                    row.get("arm"), row.get("index")) != coordinate:
                continue
            if row.get("phase") == "process":
                accepted = dict(row)
                row["attempt_id"] = prefix + ":1:process"
                row["retry"] = 1
            elif row.get("attempt_id") == old_id:
                row["attempt_id"] = invocation["attempt_id"]
                row["retry"] = 1
        self.assertIsNotNone(accepted)
        empty = hashlib.sha256(b"").hexdigest()
        failed = dict(accepted)
        failed.update({
            "attempt_id": prefix + ":0:process", "retry": 0,
            "failed": True, "timed_out": False, "process_observed": False,
            "failure": "transient host fault", "stdout_hex": "", "stderr_hex": "",
            "stdout_sha256": empty, "stderr_sha256": empty,
            "delivered_stdout_sha256": empty, "delivered_stderr_sha256": empty,
            "diagnostics_hex": "", "diagnostics_sha256": empty,
        })
        rows.append(failed)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        fault = {"workload_id": record["workload_id"], "n": record["n"],
                 "trial": record["trial"], "arm": "tracejit",
                 "index": invocation["index"], "retry": 0,
                 "attempt_id": prefix + ":0:process",
                 "reason": "transient host fault", "reattempted": True}
        _write_jsonl(target / "faults.jsonl", [fault])
        return target, record, prefix, fault

    def _assert_not_established(self, target, record):
        hits, excluded = self._local_findings(target)
        self.assertNotIn(record["workload_id"], [hit[0] for hit in hits], excluded)
        return " ".join(excluded)

    def test_local_authorized_retry_is_established(self):
        """R19-B1: the complete fault record authorizes the accepted retry."""
        target, record, _, _ = self._retry_one_baseline()
        hits, excluded = self._local_findings(target)
        self.assertIn(record["workload_id"], [hit[0] for hit in hits], excluded)

    def test_local_fault_record_with_only_attempt_identity(self):
        """R19-B1: an identity alone does not authorize the retry."""
        target, record, _, fault = self._retry_one_baseline()
        _write_jsonl(target / "faults.jsonl",
                     [{name: fault[name] for name in (
                         "workload_id", "n", "trial", "arm", "index",
                         "attempt_id")}])
        message = self._assert_not_established(target, record)
        self.assertIn("does not name the retry-zero attempt", message)

    def test_local_fault_record_without_attempt_identity(self):
        """R19-B1: a missing identity on both sides authorizes nothing."""
        target, record, prefix, fault = self._retry_one_baseline()
        fault.pop("attempt_id")
        _write_jsonl(target / "faults.jsonl", [fault])
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        for row in rows:
            if row.get("attempt_id") == prefix + ":0:process":
                row.pop("attempt_id")
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self._assert_not_established(target, record)
        self.assertTrue("has no attempt identity" in message
                        or "has no valid identity" in message, message)

    def test_local_fault_record_with_another_coordinate(self):
        """R19-B1/R21-B1: a fault record for another coordinate authorizes nothing."""
        target, record, _, fault = self._retry_one_baseline()
        fault["index"] = fault["index"] + 1
        _write_jsonl(target / "faults.jsonl", [fault])
        message = self._assert_not_established(target, record)
        self.assertIn("another invocation coordinate", message)

    def test_local_fault_record_without_reattempt_authorization(self):
        """R19-B1: a record that does not authorize the reattempt is refused."""
        target, record, _, fault = self._retry_one_baseline()
        fault["reattempted"] = False
        _write_jsonl(target / "faults.jsonl", [fault])
        message = self._assert_not_established(target, record)
        self.assertIn("does not authorize the reattempt", message)

    def test_local_duplicate_fault_records(self):
        """R19-B1: two records for one failed attempt are not authorization."""
        target, record, _, fault = self._retry_one_baseline()
        _write_jsonl(target / "faults.jsonl", [fault, dict(fault)])
        message = self._assert_not_established(target, record)
        self.assertIn("duplicate fault records", message)

    def test_local_retry_with_two_failed_attempts(self):
        """R20-B1: two failed attempts make the retry support ambiguous."""
        target, record, prefix, _ = self._retry_one_baseline()
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        failed = next(row for row in rows
                      if row.get("attempt_id") == prefix + ":0:process")
        competing = dict(failed)
        competing["attempt_id"] = prefix + ":0b:process"
        rows.append(competing)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self._assert_not_established(target, record)
        self.assertIn("failed process attempts at retry 0", message)

    def test_local_retry_with_a_foreign_fault_record(self):
        """R20-B1: an unexplained fault record makes authorization ambiguous."""
        target, record, prefix, fault = self._retry_one_baseline()
        foreign = dict(fault)
        foreign["attempt_id"] = prefix + ":1:process"
        foreign["retry"] = 1
        foreign["reattempted"] = False
        _write_jsonl(target / "faults.jsonl", [fault, foreign])
        message = self._assert_not_established(target, record)
        self.assertIn("duplicate fault records", message)

    def test_local_fault_record_sharing_identity_at_another_coordinate(self):
        """R21-B1: one identity at two coordinates is a contradiction."""
        target, record, _, fault = self._retry_one_baseline()
        elsewhere = dict(fault)
        elsewhere["index"] = fault["index"] + 1
        elsewhere["reattempted"] = False
        _write_jsonl(target / "faults.jsonl", [fault, elsewhere])
        message = self._assert_not_established(target, record)
        self.assertIn("another invocation coordinate", message)

    def test_local_retry_with_a_boolean_retry_value(self):
        """R21-B1: False is not retry zero."""
        target, record, prefix, _ = self._retry_one_baseline()
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        failed = next(row for row in rows
                      if row.get("attempt_id") == prefix + ":0:process")
        failed["retry"] = False
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        message = self._assert_not_established(target, record)
        self.assertIn("non-integer retry", message)

    def test_local_retry_with_a_floating_point_retry_value(self):
        """R21-B1: 0.0 is not retry zero."""
        target, record, _, fault = self._retry_one_baseline()
        fault["retry"] = 0.0
        _write_jsonl(target / "faults.jsonl", [fault])
        message = self._assert_not_established(target, record)
        self.assertIn("non-integer retry", message)

    # R17-B3: secondary production verification needs complete attempt evidence.
    def test_incomplete_original_attempt_collection(self):
        """R17-B3: a missing original attempt refuses production verification."""
        target = self.copy()
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        victim = next(row for row in rows
                      if row.get("scope", "trial") == "trial"
                      and row.get("arm") == "tracejit"
                      and row.get("phase") == "process")
        coordinate = (victim.get("workload_id"), victim.get("n"),
                      victim.get("trial"), victim.get("arm"), victim.get("index"))
        remaining = [row for row in rows if not (
            (row.get("workload_id"), row.get("n"), row.get("trial"),
             row.get("arm"), row.get("index")) == coordinate
            and row.get("phase") == "process")]
        self.assertEqual(len(remaining), len(rows) - 1)
        _write_jsonl(target / "raw-attempts.jsonl", remaining)
        message = self.rejection(target)
        self.assertIn("0 process attempts at its accepted retry", message)

    # R18-B2: the secondary production entry point reconciles the whole bundle.
    def _evidence(self, target):
        header = _load_json(target / "run-header.json")
        references = None
        path = target / "contract-reference.json"
        if path.exists():
            references = _load_json(path)
        return {
            "records": _load_jsonl(target / "trials.jsonl"),
            "attempts": _load_jsonl(target / "raw-attempts.jsonl"),
            "faults": _load_jsonl(target / "faults.jsonl"),
            "status": _load_json(target / "run.json"),
            "controls": _load_json(target / "controls.json"),
            "host": _load_json(target / "host-stability.json"),
            "header": header,
            "references": references,
            "path": (header.get("environment") or {}).get("path"),
            "schedule": grants.build_schedule(self.grant),
            "blobs": evidence.BlobStore(target / "blobs"),
        }

    def _context(self, target):
        """The context the primary grant boundary authenticates for this bundle."""
        with baseline.approval_boundaries(self.pin, self.approved, self.artifacts,
                                          self.grant, production=False):
            return verifier.authenticate_run_bundle(
                target, grant_path=self.grant_path)

    def _secondary(self, target, **overrides):
        data = self._evidence(target)
        data.update(overrides)
        context = data.get("context")
        if context is None:
            context = self._context(target)
        with baseline.approval_boundaries(self.pin, self.approved, self.artifacts,
                                          self.grant, production=False):
            return verifier.verify(
                data["records"], data.get("population", baseline.POPULATION),
                scope="pilot", n=5,
                expected_trials=10, controls=data["controls"],
                host_stability=data["host"],
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], require_blobs=True, require_manifests=True,
                expected_host_samples=len(data["schedule"]) + 1, production=True,
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts=data["attempts"], faults=data["faults"],
                status=data["status"], schedule=data["schedule"],
                contract_references=data["references"],
                expected_path=data["path"], authenticated=data["authenticated"]
                if "authenticated" in data else context)

    def test_secondary_verification_with_complete_evidence(self):
        """R18-B2: the direct production entry point accepts the full bundle."""
        target = self.copy()
        report = self._secondary(target)
        self.assertTrue(report.ok, report.problems)

    def test_secondary_verification_without_native_attempts(self):
        """R18-B2: economic admissibility needs the native arm's attempts."""
        target = self.copy()
        data = self._evidence(target)
        attempts = [row for row in data["attempts"]
                    if not (row.get("scope", "trial") == "trial"
                            and row.get("arm") == "native")]
        report = self._secondary(target, attempts=attempts)
        self.assertFalse(report.ok)
        self.assertTrue(any("native" in problem for problem in report.problems),
                        report.problems)

    def test_secondary_verification_without_raw_control_attempts(self):
        """R18-B2: a control summary without its raw attempts is not evidence."""
        target = self.copy()
        data = self._evidence(target)
        attempts = [row for row in data["attempts"]
                    if row.get("scope") != "control"]
        report = self._secondary(target, attempts=attempts)
        self.assertFalse(report.ok)
        self.assertTrue(any("control" in problem for problem in report.problems),
                        report.problems)

    def test_secondary_verification_with_contradictory_attempt_duration(self):
        """R18-B2: a timing summary must match its original attempt duration."""
        target = self.copy()
        data = self._evidence(target)
        row = next(item for item in data["attempts"]
                   if item.get("scope", "trial") == "trial"
                   and item.get("phase") == "observation")
        row["duration_ns"] = int(row.get("duration_ns") or 0) + 1
        report = self._secondary(target, attempts=data["attempts"])
        self.assertFalse(report.ok)
        self.assertTrue(any("duration" in problem for problem in report.problems),
                        report.problems)

    def test_secondary_verification_without_contract_references(self):
        """R19-B2: the required contract set comes from the population."""
        target = self.copy()
        with self.assertRaises(verifier.VerificationError):
            self._secondary(target, references=None)

    def test_secondary_verification_with_empty_contract_references(self):
        """R19-B2: an empty mapping cannot omit the required contracts."""
        target = self.copy()
        rows = [row for row in _load_jsonl(target / "raw-attempts.jsonl")
                if row.get("scope") != "contract-reference"]
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        with self.assertRaises(verifier.VerificationError):
            self._secondary(target, references={})

    def test_secondary_verification_without_blob_store(self):
        """R19-B2: production mode always requires the original blob store."""
        target = self.copy()
        with self.assertRaises(verifier.VerificationError):
            self._secondary(target, blobs=None)

    def test_secondary_verification_without_authenticated_context(self):
        """R21-B2: a consistent caller mapping is not an authorized context."""
        target = self.copy()
        header = self._evidence(target)["header"]
        with self.assertRaises(verifier.VerificationError) as caught:
            self._secondary(target, authenticated=dict(header))
        self.assertIn("requires the authenticated run context",
                      str(caught.exception))

    def test_authenticated_context_rejects_a_substituted_header(self):
        """R21-B2: a coherent header substitution is still not authorized."""
        target = self.copy()
        header = _load_json(target / "run-header.json")
        environment = dict(header["environment"])
        environment["path"] = "/usr/local/bin:/bin"
        header["environment"] = environment
        header["frozen_environment"] = dict(header["frozen_environment"],
                                            PATH=environment["path"])
        header["environment_fingerprint"] = hashlib.sha256(json.dumps(
            environment, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        (target / "run-header.json").chmod(0o644)
        _write_json(target / "run-header.json", header)
        with self.assertRaises(verifier.VerificationError) as caught:
            self._context(target)
        self.assertIn("approved pin", str(caught.exception))

    def test_secondary_verification_with_attempts_from_another_path(self):
        """R20-B2: the approved PATH must be the one the attempts retain."""
        target = self.copy()
        rows = _load_jsonl(target / "raw-attempts.jsonl")
        changed = 0
        for row in rows:
            if row.get("scope", "trial") != "trial":
                continue
            identity = row.get("identity") or {}
            environment = dict(identity.get("environment") or {})
            environment["PATH"] = "/usr/local/bin:/bin"
            row["identity"] = dict(identity, environment=environment)
            changed += 1
        self.assertGreater(changed, 0)
        _write_jsonl(target / "raw-attempts.jsonl", rows)
        with self.assertRaises(verifier.VerificationError) as caught:
            self._secondary(target, attempts=rows)
        self.assertIn("does not retain the approved PATH", str(caught.exception))

    def test_break_even_with_incomplete_evidence(self):
        """R18-B2: break-even derives no estimate from incomplete evidence."""
        target = self.copy()
        data = self._evidence(target)
        attempts = [row for row in data["attempts"]
                    if not (row.get("scope", "trial") == "trial"
                            and row.get("arm") == "native")]
        with self.assertRaises(verifier.VerificationError):
            verifier.verify_break_even(
                {5: data["records"]}, baseline.POPULATION,
                controls=data["controls"], host_stability=data["host"],
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], scope="pilot",
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts_by_n={5: attempts}, faults_by_n={5: data["faults"]},
                status_by_n={5: data["status"]},
                schedule_by_n={5: data["schedule"]},
                contract_references_by_n={5: data["references"]},
                expected_path=data["path"],
                contexts_by_n={5: self._context(target)})

    def test_break_even_without_contract_reference_evidence(self):
        """R21-B2: break-even needs the authenticated contract evidence."""
        target = self.copy()
        data = self._evidence(target)
        with self.assertRaises(verifier.VerificationError) as caught:
            verifier.verify_break_even(
                {5: data["records"]}, baseline.POPULATION,
                controls=data["controls"], host_stability=data["host"],
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], scope="pilot",
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts_by_n={5: data["attempts"]},
                faults_by_n={5: data["faults"]},
                status_by_n={5: data["status"]},
                schedule_by_n={5: data["schedule"]},
                expected_path=data["path"],
                contexts_by_n={5: self._context(target)})
        self.assertIn("controlled-contract reference evidence",
                      str(caught.exception))

    def test_authenticated_context_rejects_a_replaced_authorisation_field(self):
        """R22-B1: a copied context cannot carry its token to new contents."""
        target = self.copy()
        context = self._context(target)
        replaced = dataclasses.replace(context, path="/usr/local/bin:/bin")
        self.assertIs(replaced.token, context.token)
        self.assertNotEqual(replaced.path, context.path)
        with self.assertRaises(verifier.VerificationError) as caught:
            self._secondary(target, authenticated=replaced)
        self.assertIn("modified after authentication", str(caught.exception))

    def test_authenticated_context_rejects_a_replaced_schedule(self):
        """R22-B1: an ordinary copy cannot shorten the authenticated schedule.

        The replacement keeps the authorisation token and differs only in one
        authorised field, so the refusal must come from the retained snapshot,
        before any economic admissibility is calculated.
        """
        target = self.copy()
        data = self._evidence(target)
        context = self._context(target)
        schedule = list(data["schedule"])
        self.assertGreater(len(schedule), 2)
        replaced = dataclasses.replace(context, schedule=tuple(schedule[:-1]))
        self.assertIs(replaced.token, context.token)
        with self.assertRaises(verifier.VerificationError) as caught:
            verifier.verify_break_even(
                {5: data["records"]}, baseline.POPULATION,
                controls=data["controls"], host_stability=data["host"],
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], scope="pilot",
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts_by_n={5: data["attempts"]},
                faults_by_n={5: data["faults"]},
                status_by_n={5: data["status"]},
                schedule_by_n={5: data["schedule"]},
                contract_references_by_n={5: data["references"]},
                expected_path=data["path"],
                contexts_by_n={5: replaced})
        self.assertIn("modified after authentication", str(caught.exception))

    def test_secondary_verification_rejects_a_reclassified_population(self):
        """R23-B1: unchanged declared data cannot move a derived classification."""
        target = self.copy()
        population = registry.Population(copy.deepcopy(baseline.POPULATION.data),
                                         copy.deepcopy(baseline.POPULATION.manifest))
        workload = population.pilot_ids[0]
        original = population._by_id[workload]
        family = "reclassified-family"
        contract = ("compiler-runtime-v1"
                    if original.contract != "compiler-runtime-v1"
                    else "allocator-entropy-v1")
        population._by_id[workload] = dataclasses.replace(
            original, family=family, contract=contract)
        # The declared inputs are unchanged; only the derived classification moved.
        self.assertEqual(population.data, baseline.POPULATION.data)
        self.assertEqual(population.manifest, baseline.POPULATION.manifest)
        self.assertEqual(population.family_of(workload), family)
        self.assertNotEqual(population.family_of(workload),
                            baseline.POPULATION.family_of(workload))
        with self.assertRaises(verifier.VerificationError) as caught:
            self._secondary(target, population=population)
        self.assertIn("classification is not the authenticated population",
                      str(caught.exception))

    def test_mutated_context_population_does_not_change_scoring(self):
        """R24-B1: the context population is not the one verification consumes.

        The context is authenticated, then only the family attribution of its
        returned population is changed. The clean population still satisfies
        both retained bindings, so the authenticated attribution must stay
        authoritative on the secondary entry point and in break-even.
        """
        target = self.copy()
        data = self._evidence(target)
        context = self._context(target)
        workload = baseline.POPULATION.pilot_ids[0]
        original = context.population._by_id[workload]
        family = "reclassified-family"
        self.assertNotEqual(original.family, family)
        context.population._by_id[workload] = dataclasses.replace(
            original, family=family)
        self.assertEqual(context.population.family_of(workload), family)
        self.assertNotEqual(context.population.family_of(workload),
                            baseline.POPULATION.family_of(workload))
        # The family attribution reaches the economic strata. Capture the names
        # the verifier builds them from, so the control observes the consumed
        # attribution and not only the aggregate totals.
        with mock.patch.object(verifier.reporting, "aggregate",
                               wraps=verifier.reporting.aggregate) as aggregate:
            clean = self._secondary(target)
            clean_names = list(aggregate.call_args.kwargs["strata_names"])
            mutated = self._secondary(target, authenticated=context)
            mutated_names = list(aggregate.call_args.kwargs["strata_names"])
        self.assertTrue(clean.ok, clean.problems)
        self.assertTrue(mutated.ok, mutated.problems)
        self.assertEqual(mutated.totals, clean.totals)
        self.assertEqual(mutated_names, clean_names)
        self.assertNotIn("family:%s" % family, mutated_names)
        self.assertIn("family:%s" % baseline.POPULATION.family_of(workload),
                      mutated_names)

        def break_even(authenticated_context):
            return verifier.verify_break_even(
                {5: data["records"]}, baseline.POPULATION,
                controls=data["controls"], host_stability=data["host"],
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], scope="pilot",
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts_by_n={5: data["attempts"]},
                faults_by_n={5: data["faults"]},
                status_by_n={5: data["status"]},
                schedule_by_n={5: data["schedule"]},
                contract_references_by_n={5: data["references"]},
                expected_path=data["path"],
                contexts_by_n={5: authenticated_context})

        with mock.patch.object(verifier.reporting, "aggregate",
                               wraps=verifier.reporting.aggregate) as aggregate:
            clean_break_even = break_even(self._context(target))
            clean_names = list(aggregate.call_args.kwargs["strata_names"])
            mutated_break_even = break_even(context)
            mutated_names = list(aggregate.call_args.kwargs["strata_names"])
        self.assertEqual(mutated_break_even["estimates"],
                         clean_break_even["estimates"])
        self.assertEqual(mutated_names, clean_names)
        self.assertNotIn("family:%s" % family, mutated_names)

    def test_insufficient_host_probe_coverage_is_refused(self):
        """R22-B2: the authenticated schedule fixes the mandatory probe count."""
        target = self.copy()
        data = self._evidence(target)
        required = len(data["schedule"]) + 1
        short = {"timings_ns": list(data["host"]["timings_ns"])[:2]}
        self.assertEqual(len(short["timings_ns"]), 2)
        self.assertGreater(required, 2)
        # The secondary production entry point applies the mandatory count even
        # though the caller supplies the full count and two positive timings.
        report = self._secondary(target, host=short)
        self.assertFalse(report.ok, report.totals)
        self.assertTrue(any("probe timings" in problem for problem in report.problems),
                        report.problems)
        # Break-even never passes the count, so it inherits the same boundary.
        with self.assertRaises(verifier.VerificationError) as caught:
            verifier.verify_break_even(
                {5: data["records"]}, baseline.POPULATION,
                controls=data["controls"], host_stability=short,
                expected_environment=data["header"]["environment_fingerprint"],
                blobs=data["blobs"], scope="pilot",
                expected_binary_sha256=data["header"]["binary_sha256"],
                expected_runtime_identity_sha256=(
                    self.approved["runtime_identity_sha256"]),
                attempts_by_n={5: data["attempts"]},
                faults_by_n={5: data["faults"]},
                status_by_n={5: data["status"]},
                schedule_by_n={5: data["schedule"]},
                contract_references_by_n={5: data["references"]},
                expected_path=data["path"],
                contexts_by_n={5: self._context(target)})
        message = str(caught.exception)
        self.assertIn("inadmissible evidence", message)
        self.assertIn("probe timings", message)

    def test_break_even_with_complete_evidence(self):
        """R18-B2: break-even consumes the same reconciled bundle evidence."""
        target = self.copy()
        data = self._evidence(target)
        result = verifier.verify_break_even(
            {5: data["records"]}, baseline.POPULATION,
            controls=data["controls"], host_stability=data["host"],
            expected_environment=data["header"]["environment_fingerprint"],
            blobs=data["blobs"], scope="pilot",
            expected_binary_sha256=data["header"]["binary_sha256"],
            expected_runtime_identity_sha256=self.approved["runtime_identity_sha256"],
            attempts_by_n={5: data["attempts"]}, faults_by_n={5: data["faults"]},
            status_by_n={5: data["status"]},
            schedule_by_n={5: data["schedule"]},
            contract_references_by_n={5: data["references"]},
            expected_path=data["path"],
            contexts_by_n={5: self._context(target)})
        # R20: assert the measured economics, not an aggregate label. The N=5
        # repetition is admissible and its measured net ratio is a real gain.
        estimate = result["estimates"][5]
        self.assertTrue(estimate["complete"], estimate)
        self.assertTrue(estimate["admissible"], estimate)
        self.assertIsInstance(estimate["s_net"], float)
        self.assertGreater(estimate["s_net"], 1.0, estimate)
        # Only N=5 is populated, so the aggregate itself stays unavailable.
        self.assertEqual(result["status"], "NOT AVAILABLE AT THIS AGGREGATION LEVEL")
        self.assertIsNone(result["value"])
        self.assertIsNone(result["first"])


if __name__ == "__main__":
    unittest.main()
