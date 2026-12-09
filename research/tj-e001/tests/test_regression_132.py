"""Mandatory regression tests for revision 1.3.2.

Each test names one review requirement and asserts its required result. The
tests use synthetic fixtures and never execute an economic workload, a pilot or
a full run.
"""

import copy
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))
sys.path.insert(0, str(STUDY_ROOT / "corpus"))

import prepare  # noqa: E402
from harness import controls, evidence, experiment, grant, oracle  # noqa: E402
from harness.adapter import EngineReport, ProcessResult, SubprocessInvoker  # noqa: E402
from harness.decision import CORRECTNESS_FAILURE  # noqa: E402
from harness.model import RecordError  # noqa: E402
from harness.runner import (_require_registered_prestate, Sandbox, TrialPlan,  # noqa: E402
                            execute_trial)
from tests import helpers as H  # noqa: E402
from tests.helpers import POPULATION, controls as control_rows  # noqa: E402
from tests.helpers import host_stability  # noqa: E402
from tests.test_runner_integration import (FakeAdapter, FakeInstrumentation,  # noqa: E402
                                           FakeInvoker, build_input)
from harness.verifier import verify  # noqa: E402


def pilot_rows():
    return [H.make_trial(spec_id, trial=trial, n=5).to_dict()
            for spec_id in POPULATION.pilot_ids for trial in range(10)]


def verify_pilot(rows):
    return verify(rows, POPULATION, scope="pilot", n=5, controls=control_rows(),
                  host_stability=host_stability(),
                  expected_environment=H.ENVIRONMENT)


class DirectAdapter:
    """A real subprocess adapter that reports captured command output."""

    def run(self, tokens, *, cwd, env, timeout_s):
        result = SubprocessInvoker().run(list(tokens), cwd=cwd, env=env,
                                         timeout_s=timeout_s)
        report = EngineReport(
            kind="Executed", cache_decision="Executed", decision_reason="direct",
            classification="Proven", eligible_for_reuse=True,
            stdout=result.stdout, stderr=result.stderr,
            exit_code=result.exit_status, runtime_ns=result.duration_ns,
            baseline_runtime_ns=0, contract="native", execution_id="",
        )
        return ProcessResult(stdout=result.stdout, stderr=result.stderr,
                             exit_status=result.exit_status,
                             duration_ns=result.duration_ns, report=report)

    @staticmethod
    def parse_report(payload):
        raise AssertionError("the direct adapter supplies the report")


class TestRegression132(unittest.TestCase):
    def test_01_repeated_invocation_cache_identity_uses_one_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            input_root = root / "inputs"
            build_input(input_root, "E001-001")
            invoker = FakeInvoker(("native", "fresh", "tracejit"), n=5)
            record = execute_trial(
                TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit")),
                grant=types.SimpleNamespace(covers=lambda workload, n: None),
                population=POPULATION, input_root=input_root,
                environment_pin={"fingerprint": "e" * 64,
                                 "base_env": {"PATH": os.environ.get("PATH", "")}},
                sandbox=Sandbox(root / "work"), invoker=invoker,
                adapter_factory=FakeAdapter,
                instrumentation=FakeInstrumentation(),
                approved_procedures=frozenset({"synthetic-g1"}))
            for arm in ("native", "fresh", "tracejit"):
                paths = {call["cwd"] for call in invoker.calls if call["arm"] == arm}
                self.assertEqual(len(paths), 1, arm)
                self.assertTrue(next(iter(paths)).startswith(os.sep))
            self.assertEqual(len(record.tracejit), 5)

    def test_02_output_control_creates_and_restores_the_intended_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = controls.evaluate_controls(
                invoker=SubprocessInvoker(), adapter=DirectAdapter(),
                work_root=pathlib.Path(tmp), environment={},
                base_env={"PATH": os.environ.get("PATH", "")}, timeout_s=60.0)
        output = next(row for row in rows if row["kind"] == "forced_hit_output")
        delivered = evidence.manifest_paths(output["second"]["observation_manifest"])
        reference = evidence.manifest_paths(output["reference"]["observation_manifest"])
        self.assertIn("output.txt", delivered)
        self.assertIn("output.txt", reference)
        self.assertNotIn("output.txt", output["reuse_prestate_paths"])

    def test_03_read_dependency_mutation_changes_the_selected_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            rows = controls.evaluate_controls(
                invoker=SubprocessInvoker(), adapter=DirectAdapter(),
                work_root=pathlib.Path(tmp), environment={},
                base_env={"PATH": os.environ.get("PATH", "")}, timeout_s=60.0)
        read = next(row for row in rows if row["kind"] == "forced_miss_read")
        before = read["premutation_reference"]["observation"]["stdout_sha256"]
        after = read["reference"]["observation"]["stdout_sha256"]
        self.assertNotEqual(before, after)
        self.assertIn("lines.txt", read["mutated"])

    def test_04_controlled_report_comparison_uses_command_output(self):
        result = ProcessResult(stdout=b'{"engine": "json"}', stderr=b"engine",
                               exit_status=0, duration_ns=1)
        report = types.SimpleNamespace(stdout=b"delivered\n", stderr=b"",
                                       exit_code=0)
        self.assertEqual(controls.command_output(result, report),
                         (b"delivered\n", b"", 0))

    def test_05_missing_derived_rebuild_is_rejected_by_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            problems = prepare.preflight(pathlib.Path(tmp), None)
        self.assertTrue(any("derived" in problem.lower() for problem in problems),
                        problems[:3])

    def test_06_changed_root_or_timestamp_metadata_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = pathlib.Path(tmp) / "source"
            target = pathlib.Path(tmp) / "target"
            source.mkdir()
            (source / "lines.txt").write_bytes(b"line\n")
            expected = oracle.capture_tree(source)
            oracle.restore_tree(source, target)
            _require_registered_prestate(oracle.capture_tree(target), expected, "ok")
            os.utime(target, ns=(expected.entries["."].mtime_ns + 10,
                                 expected.entries["."].mtime_ns + 10))
            with self.assertRaises(Exception):
                _require_registered_prestate(oracle.capture_tree(target), expected, "root")

    def test_07_altered_embedded_fresh_reference_is_rejected(self):
        rows = pilot_rows()
        item = rows[0]
        other = H.observation(stdout=b"other\n")
        item["tracejit"][0]["reference_observation"] = other
        item["tracejit"][0]["reference_observation_manifest"] = H.manifest_of(other)
        report = verify_pilot(rows)
        self.assertFalse(report.ok)
        self.assertTrue(any("embedded fresh reference" in problem
                            for problem in report.problems))

    def test_08_unapproved_environment_override_is_denied(self):
        request = experiment.ExperimentRequest(
            scope_kind="pilot", grant_path=pathlib.Path("/nonexistent"),
            input_root=pathlib.Path("/tmp"), output_dir=pathlib.Path("/tmp/out"),
            population=POPULATION, instrumentation=None,
            environment_override={"PATH": "/tmp"})
        with self.assertRaises(experiment.ExperimentError):
            experiment.run_experiment(request)

    def test_09_unapproved_instrumentation_implementation_is_denied(self):
        class Provider:
            procedure_id = "unregistered-synthetic"
            implementation_sha256 = "0" * 64

            def components(self, **kwargs):
                return {}

        with self.assertRaises(Exception):
            experiment._require_approved_instrumentation(Provider())

    def test_10_altered_schedule_order_is_rejected_by_grant(self):
        artifacts = grant.reviewed_artifacts()
        key = "k" * 32
        with mock.patch.dict(os.environ, {grant.KEY_ENV: key,
                                                   grant.KEY_ID_ENV: "regression"}):
            payload = grant.signed_grant(grant.grant_payload(
                token="1" * 64, kind="pilot", population=POPULATION,
                artifacts=artifacts, environment_fingerprint="f" * 64,
                binary_sha256="a" * 64, key_id="regression", test_mode=True,
                workload_order=POPULATION.pilot_ids))
            payload["workload_order"] = list(reversed(payload["workload_order"]))
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as handle:
                json.dump(payload, handle)
                path = handle.name
            try:
                with self.assertRaises(grant.ClearanceError):
                    grant.load_grant(path, kind="pilot", population=POPULATION,
                                     artifacts=artifacts,
                                     environment_fingerprint="f" * 64,
                                     binary_sha256="a" * 64)
            finally:
                pathlib.Path(path).unlink()

    def test_11_pilot_with_n_100_rejects_the_whole_submission(self):
        rows = pilot_rows()
        rows.append(H.make_trial(POPULATION.pilot_ids[0], trial=0, n=100).to_dict())
        report = verify_pilot(rows)
        self.assertFalse(report.ok)
        self.assertTrue(any("rejects the whole pilot submission" in problem
                            for problem in report.problems))

    def test_12_incorrect_hit_survives_incomplete_evidence(self):
        rows = pilot_rows()
        rows = [row for row in rows
                if not (row["workload_id"] == POPULATION.pilot_ids[0]
                        and row["trial"] == 9)]
        item = rows[0]
        for invocation in item["tracejit"]:
            wrong = H.observation(stdout=b"wrong\n")
            invocation["outcome"] = "incorrect_hit"
            invocation["reused"] = True
            invocation["eligible"] = True
            invocation["oracle"] = "FAIL"
            invocation["oracle_mismatches"] = ["stdout differs"]
            invocation["observation"] = wrong
            invocation["observation_manifest"] = H.manifest_of(wrong)
            invocation["engine_decision"]["kind"] = "reused"
            invocation["engine_decision"]["cache_decision"] = "Reused"
            invocation["engine_decision"]["eligible_for_reuse"] = True
        report = verify_pilot(rows)
        self.assertFalse(report.ok)
        self.assertIsNotNone(report.decision)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn(item["workload_id"], report.incorrect_hits)

    def test_13_interrupted_trial_keeps_completed_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = experiment.EvidenceWriter(tmp, header={"study": "TJ-E001",
                                                            "scope": "pilot"})
            writer.trial(H.make_trial("E001-001", trial=0, n=5))
            writer.abort("host fault", reason_kind="infrastructure")
            writer.close()
            lines = (pathlib.Path(tmp) / "trials.jsonl").read_text().splitlines()
            self.assertEqual(len(lines), 1)
            status = json.loads((pathlib.Path(tmp) / "run.json").read_text())
            self.assertEqual(status["status"], "aborted")
            self.assertEqual(status["trials"], 1)

    def test_14_completed_run_keeps_the_original_provenance_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            header = {"study": "TJ-E001", "scope": "pilot", "commit": "abc"}
            writer = experiment.EvidenceWriter(tmp, header=header)
            original = (pathlib.Path(tmp) / "run-header.json").read_text()
            writer.complete(scope="pilot")
            writer.close()
            self.assertEqual((pathlib.Path(tmp) / "run-header.json").read_text(),
                             original)
            self.assertEqual(oct(os.stat(pathlib.Path(tmp) / "run-header.json").st_mode
                                 & 0o777), "0o444")


if __name__ == "__main__":
    unittest.main()
