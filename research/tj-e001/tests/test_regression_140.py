"""Revision 1.3.27: host-independent findings closed, host qualification left.

Every assertion below fails on the previous head (170b6aa) where it is a gap:

* one revision identifier is not yet used by the protocol, the record model and
  the documentation;
* the reviewer public-key registration is not yet documented as reviewer-owned;
* a missing ``guard_measured`` flag is still read as a measured zero in the
  independent verifier and in the reporting helper;
* amendment A-17 is not yet prepared as a proposal that is explicitly not
  adopted;
* the preparation records for inputs and competitor availability do not exist.

No workload is executed, no benchmark is run and no network retrieval is made.
"""

import copy
import json
import pathlib
import sys
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))

import harness.decision as decision  # noqa: E402
import harness.model as model  # noqa: E402
import harness.reporting as reporting  # noqa: E402
from harness import grant as grants  # noqa: E402
from harness.grant import ClearanceError, load_verification_key  # noqa: E402
from harness.verifier import verify  # noqa: E402
from tests import helpers as H  # noqa: E402


def _rows(speed=1.05, baseline_ns=1100):
    return [H.make_trial(sid, trial=trial, n=10, baseline_ns=baseline_ns, speed=speed)
            for sid in H.POPULATION.ids for trial in range(10)]


class TestRegression140(unittest.TestCase):
    def test_one_revision_identifier_across_protocol_record_and_docs(self):
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        self.assertEqual(model.REVISION, "1.3.27")
        self.assertEqual(protocol["revision"], model.REVISION)
        self.assertEqual(protocol["implementation"]["revision"], model.REVISION)
        self.assertEqual(protocol["implementation"]["tests"][
            "mandatory_regression_revision"], model.REVISION)
        self.assertEqual(protocol["pins"]["revision"], model.REVISION)
        self.assertEqual(protocol["pins"]["record_revision"], model.REVISION)
        self.assertIn("revision %s" % model.REVISION,
                      protocol["authorisation"]["sequence"][0])
        self.assertEqual(protocol["status"], "BLOCKED_ON_HOST_QUALIFICATION")
        for relative in ("corpus/approved-environment.json",
                         "corpus/reviewer-key.json"):
            payload = json.loads((STUDY_ROOT / relative).read_text())
            self.assertEqual(payload["revision"], model.REVISION, relative)
        for relative in ("README.md", "STATE.md", "PROTOCOL.md",
                         "PINNED-HOST-PREPARATION.md"):
            text = (STUDY_ROOT / relative).read_text()
            self.assertIn(model.REVISION, text, relative)

    def test_reviewer_key_registration_is_prepared_and_reviewer_owned(self):
        payload = json.loads((STUDY_ROOT / "corpus/reviewer-key.json").read_text())
        self.assertEqual(payload["status"], "UNPINNED")
        self.assertIsNone(payload["public_key"])
        self.assertEqual(payload["revision"], model.REVISION)
        self.assertEqual(payload["registration_owner"], "independent-reviewer")
        self.assertFalse(payload["operator_may_generate_key"])
        with self.assertRaises(ClearanceError):
            load_verification_key()
        document = (STUDY_ROOT / "REVIEWER-KEY-REGISTRATION.md").read_text()
        self.assertIn("independent reviewer", document.lower())
        self.assertIn("do not generate", document.lower())

    def test_unmeasured_guard_cost_is_incomplete_and_never_zero(self):
        rows = H.as_dicts(_rows())
        rows[0]["tracejit"][0].pop("guard_measured")
        report = verify(rows, H.POPULATION, scope="full", n=10,
                        controls=H.controls(), host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertTrue(report.ok, report.problems)
        self.assertIsNone(report.totals["smax_guard"])
        self.assertEqual(decision.INCOMPLETE, report.decision.state)
        self.assertIn("guard-specific ceiling is not measured",
                      report.decision.reason)
        if report.evidence is not None:
            self.assertIsNone(report.evidence.smax_guard)

    def test_all_unmeasured_guard_costs_are_unavailable_not_zero(self):
        rows = H.as_dicts(_rows())
        for record in rows:
            for invocation in record["tracejit"]:
                invocation["guard_measured"] = False
                invocation["guard_cost_ns"] = 0
        report = verify(rows, H.POPULATION, scope="full", n=10,
                        controls=H.controls(), host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertTrue(report.ok, report.problems)
        self.assertFalse(report.reporting["guard_complete"])
        self.assertIsNone(report.reporting["guard_cost"])
        self.assertTrue(all(value is None
                            for value in report.reporting["guard_cost_by_trial"]))
        self.assertIsNone(report.reporting["smax_guard"])
        self.assertIsNone(report.totals["smax_guard"])
        self.assertIsNone(report.totals["guard_cost_ns"])
        self.assertEqual(decision.INCOMPLETE, report.decision.state)
        self.assertIn("guard-specific ceiling is not measured",
                      report.decision.reason)
        if report.evidence is not None:
            self.assertIsNone(report.evidence.smax_guard)
        unmeasured = reporting.trial_row(
            baseline_total=100, controlled_total=100, eligible_baseline=100,
            guard_total=0, conditional=[1.0], strata={}, guard_measured=False)
        self.assertIsNone(unmeasured["guard_total"])
        unmeasured_aggregate = reporting.aggregate(
            [unmeasured], strata_names=())
        self.assertFalse(unmeasured_aggregate["guard_complete"])
        self.assertIsNone(unmeasured_aggregate["guard_cost"])
        self.assertIsNone(unmeasured_aggregate["smax_guard"])
        measured_zero = reporting.trial_row(
            baseline_total=100, controlled_total=100, eligible_baseline=100,
            guard_total=0, conditional=[1.0], strata={}, guard_measured=True)
        self.assertEqual(measured_zero["guard_total"], 0)
        self.assertEqual(measured_zero["smax_guard"], 1.0)
        measured_aggregate = reporting.aggregate(
            [measured_zero], strata_names=())
        self.assertTrue(measured_aggregate["guard_complete"])
        self.assertEqual(measured_aggregate["guard_cost"], 0)
        self.assertEqual(measured_aggregate["smax_guard"], 1.0)

    def test_reporting_trial_row_requires_explicit_guard_measurement(self):
        with self.assertRaises(TypeError):
            reporting.trial_row(baseline_total=100, controlled_total=100,
                                eligible_baseline=100, guard_total=0,
                                conditional=[1.0], strata={})

    def test_guard_ceiling_threshold_is_measured_and_inclusive(self):
        self.assertEqual(decision.GUARD_CEILING_THRESHOLD, 1.10)
        row = reporting.trial_row(
            baseline_total=1300, controlled_total=1100, eligible_baseline=1300,
            guard_total=100, conditional=[1300 / 1100], strata={},
            guard_measured=True)
        self.assertAlmostEqual(row["smax_guard"], 1.10, places=12)
        rows = H.as_dicts(_rows())
        for record in rows:
            for invocation in record["native"]:
                invocation["t_ns"] = 13
            for invocation in record["tracejit"]:
                invocation["t_ns"] = 11
                invocation["guard_cost_ns"] = 1
                invocation["guard_measured"] = True
                invocation["components_ns"] = {
                    name: 0 for name in invocation["components_ns"]}
                invocation["components_ns"]["guard_validation"] = 1
        report = verify(rows, H.POPULATION, scope="full", n=10,
                        controls=H.controls(), host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertTrue(report.ok, report.problems)
        self.assertAlmostEqual(report.evidence.smax_guard, 1.10, places=12)
        self.assertEqual(report.decision.state,
                         decision.SUPPORTS_FURTHER_RESEARCH)

    def test_amendment_a17_is_prepared_but_not_adopted(self):
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        self.assertEqual(grants.PILOT_REPETITIONS, (5,))
        self.assertEqual(
            protocol["trials"]["clearance_scopes"]["pilot"]["repetitions"], [5])
        self.assertEqual(protocol["pilot"]["repetitions"], 5)
        self.assertNotIn("A-17", [item["id"] for item in protocol["amendments"]])
        proposed = {item["id"]: item for item in protocol["proposed_amendments"]}
        self.assertFalse(proposed["A-17"]["adopted"])
        self.assertEqual(proposed["A-17"]["status"], "PREPARED FOR REVIEW")
        document = (STUDY_ROOT / "AMENDMENT-A-17.md").read_text()
        self.assertIn("NOT ADOPTED", document)
        self.assertIn("(5, 10)", document)
        self.assertIn("1.10", document)

    def test_guard_instrumentation_review_record_exists(self):
        document = (STUDY_ROOT / "GUARD-INSTRUMENTATION-REVIEW.md").read_text()
        self.assertIn("1.10", document)
        self.assertIn("INCOMPLETE", document)
        self.assertIn("guard_measured", document)

    def test_preparation_records_exist(self):
        record = json.loads(
            (STUDY_ROOT / "INPUT-PREPARATION-RECORD.json").read_text())
        self.assertFalse(record["execution_performed"])
        self.assertTrue(record["digests"])
        self.assertIn("digest", json.dumps(record).lower())
        competitor = (STUDY_ROOT / "COMPETITOR-AVAILABILITY.md").read_text()
        self.assertIn("COMPETITOR UNAVAILABLE", competitor)
        self.assertIn("not executed", competitor.lower())


if __name__ == "__main__":
    unittest.main()
