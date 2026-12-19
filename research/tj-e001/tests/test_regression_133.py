"""Mandatory regression tests for revision 1.3.3.

One test per outstanding finding of the 1.3.2 review. Every test uses synthetic
fixtures. No economic workload, pilot or full run is executed.
"""

import copy
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import types
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))
sys.path.insert(0, str(STUDY_ROOT / "corpus"))

import validate  # noqa: E402
from harness import controls, evidence, experiment, grant, reporting, signature  # noqa: E402
from harness.adapter import (AdapterError, EngineReport, InfrastructureFault,  # noqa: E402
                             ProcessResult)
from harness.decision import CORRECTNESS_FAILURE, INCOMPLETE, PILOT_STOP  # noqa: E402
from harness.grant import ClearanceError  # noqa: E402
from harness.model import PRODUCTION_COMPONENTS  # noqa: E402
from harness.runner import Sandbox, TrialPlan, execute_trial  # noqa: E402
from harness.verifier import (VerificationError, _check_observation,  # noqa: E402
                              _local_correctness_findings, _reconcile_attempts,
                              _reconstruct_host, verify, verify_break_even,
                              verify_run_bundle)
from tests import helpers as H  # noqa: E402
from tests.helpers import POPULATION, controls as control_rows  # noqa: E402
from tests.helpers import host_stability  # noqa: E402
from tests.test_runner_integration import (FakeAdapter, FakeInstrumentation,  # noqa: E402
                                           build_input)


def pilot_rows():
    return [H.make_trial(spec_id, trial=trial, n=5).to_dict()
            for spec_id in POPULATION.pilot_ids for trial in range(10)]


def verify_pilot(rows, *, control_data=None, host=None):
    return verify(rows, POPULATION, scope="pilot", n=5,
                  controls=control_rows() if control_data is None else control_data,
                  host_stability=host_stability() if host is None else host,
                  expected_environment=H.ENVIRONMENT)


class RetryInvoker:
    """One transient host fault on the first controlled invocation."""

    def __init__(self):
        self.failed = False

    def run(self, argv, *, cwd, env, timeout_s):
        if argv and argv[0] == "fake-tracejit" and not self.failed:
            self.failed = True
            raise InfrastructureFault("transient host fault")
        return ProcessResult(stdout=b"", stderr=b"", exit_status=0, duration_ns=1000)


class RetryAdapter(FakeAdapter):
    def parse_report(self, payload):
        return EngineReport(
            kind="Executed", cache_decision="Executed", decision_reason="synthetic",
            classification="PROVEN", eligible_for_reuse=True, stdout=b"",
            stderr=b"", exit_code=0, runtime_ns=1000, baseline_runtime_ns=0,
            contract=self.contract)


class RetryReuseInvoker:
    """One transient host fault, then a controlled report that reuses wrongly."""

    def __init__(self):
        self.failed = False

    def run(self, argv, *, cwd, env, timeout_s):
        if argv and argv[0] == "fake-tracejit" and not self.failed:
            self.failed = True
            raise InfrastructureFault("transient host fault")
        if argv and argv[0] == "fake-tracejit":
            payload = {
                "kind": "Reused",
                "cache_decision": {"decision": "Reused", "reason": "synthetic"},
                "classification": "PROVEN", "eligible_for_reuse": True,
                "stdout_bytes": list(b"wrong\n"), "stderr_bytes": [],
                "exit_code": 0, "execution_id": "synthetic-execution",
            }
            return ProcessResult(stdout=json.dumps(payload, sort_keys=True).encode(),
                                 stderr=b"", exit_status=0, duration_ns=1000)
        return ProcessResult(stdout=b"", stderr=b"", exit_status=0, duration_ns=1000)


class RetryReuseAdapter(FakeAdapter):
    """The production report parser, so the retained bytes are the report."""

    def parse_report(self, payload):
        from harness.adapter import parse_report as parse_engine_report
        return parse_engine_report(payload)


class TestRegression133(unittest.TestCase):
    def test_01_quoted_literals_do_not_add_a_shell_wrapper(self):
        for command in ("sed -E 's/([0-9]+)/[\\\\1]/g' lines.txt",
                        "awk '{s+=$1} END {print s}' numbers.txt",
                        "jq '.[] | .id' rows.json",
                        "find src-tree -name '*.c' -newer stamp.txt",
                        "find src-tree -type f -exec chmod 0644 {} +"):
            shell, argv = validate.freeze_argv(command)
            self.assertFalse(shell, command)
            self.assertNotEqual(argv[:2], ["sh", "-c"], command)
        shell, argv = validate.freeze_argv("sed 's/a/b/g' lines.txt > output.txt")
        self.assertTrue(shell)
        self.assertEqual(argv[:2], ["sh", "-c"])

    def test_02_both_controlled_contracts_have_an_implemented_fresh_reference(self):
        controlled = [spec_id for spec_id in POPULATION.ids
                      if POPULATION.contract_of(spec_id) != "native"]
        self.assertTrue(controlled)
        experiment._require_fresh_reference_procedures(POPULATION, controlled)
        experiment._require_fresh_reference_procedures(POPULATION, ["E001-001"])
        with self.assertRaises(experiment.ExperimentError):
            experiment._require_contract_pins({}, POPULATION, controlled)

    def test_02b_contract_build_identity_is_bound_to_measured_files(self):
        controlled = next(item for item in POPULATION.ids
                          if POPULATION.contract_of(item) == "allocator-entropy-v1")
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            executable = root / "allocator.so"
            runtime = root / "libc.so"
            executable.write_bytes(b"executable")
            runtime.write_bytes(b"runtime")
            entry = {"build_id": "audited-build-1",
                     "executable_path": str(executable),
                     "executable_sha256": hashlib.sha256(b"executable").hexdigest(),
                     "runtime_path": str(runtime),
                     "runtime_sha256": hashlib.sha256(b"runtime").hexdigest()}
            approved = {"binary_sha256": "a" * 64,
                        "contract_builds": {"allocator-entropy-v1": entry}}
            experiment._require_contract_pins(approved, POPULATION, [controlled])
            runtime.write_bytes(b"tampered")
            with self.assertRaises(experiment.ExperimentError):
                experiment._require_contract_pins(approved, POPULATION, [controlled])

    def test_03_instrumentation_amendment_is_prepared_but_not_applied(self):
        document = STUDY_ROOT / "INSTRUMENTATION-AMENDMENT.md"
        self.assertTrue(document.is_file())
        text = document.read_text()
        self.assertIn("REGISTERED FOR REVIEW", text)
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        block = protocol["implementation"]["instrumentation"]
        self.assertEqual(block["amendment_status"], "REGISTERED FOR REVIEW")
        self.assertFalse(block["amendment_applied"])
        self.assertEqual(block["approved_procedures"], {})

    def test_04_execution_boundary_requires_an_authenticated_grant_object(self):
        with self.assertRaises(ClearanceError):
            execute_trial(
                TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit")),
                grant=types.SimpleNamespace(covers=lambda workload, n: None),
                population=POPULATION, input_root="/tmp", environment_pin={},
                sandbox=None, invoker=None, adapter_factory=None,
                instrumentation=None, approved_procedures=frozenset())
        with self.assertRaises(ClearanceError):
            grant.load_grant("/nonexistent", kind="pilot", population=POPULATION,
                             artifacts={}, environment_fingerprint="f" * 64,
                             binary_sha256="a" * 64)

    def test_05_instrumentation_digest_and_environment_come_from_approved_material(self):
        class Provider:
            procedure_id = "synthetic"
            implementation_sha256 = "0" * 64

            def configuration(self):
                return {"phase": "guard_validation"}

            def components(self, **kwargs):
                return {}

        digest = experiment.instrumentation_identity(Provider())
        self.assertNotEqual(digest, "0" * 64)
        self.assertNotEqual(digest, hashlib.sha256(
            pathlib.Path(__file__).read_bytes()).hexdigest())

        class Changed(Provider):
            def configuration(self):
                return {"phase": "other"}

        self.assertNotEqual(digest, experiment.instrumentation_identity(Changed()))
        with tempfile.TemporaryDirectory() as tmp:
            env = experiment._frozen_environment(pathlib.Path(tmp), {"path": "/approved/bin"})
            self.assertEqual(env["PATH"], "/approved/bin")
            with self.assertRaises(experiment.ExperimentError):
                experiment._frozen_environment(pathlib.Path(tmp), {})

    def test_06_retry_path_runs_and_every_arm_attempt_is_persisted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            input_root = root / "inputs"
            build_input(input_root, "E001-001")
            attempts = []
            record = execute_trial(
                TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit")),
                grant=H.make_grant(["E001-001"], repetitions=(5,)),
                population=POPULATION, input_root=input_root,
                environment_pin={"fingerprint": "e" * 64,
                                 "base_env": {"PATH": os.environ.get("PATH", "")}},
                sandbox=Sandbox(root / "work"), invoker=RetryInvoker(),
                adapter_factory=RetryAdapter,
                instrumentation=FakeInstrumentation(),
                approved_procedures=frozenset({"synthetic-g1"}),
                raw_sink=attempts.append)
            self.assertEqual(record.retries, 1)
            self.assertEqual({item["arm"] for item in attempts},
                             {"native", "fresh", "tracejit"})
            self.assertTrue(any(item.get("retry") == 1 for item in attempts))
        with self.assertRaises(AdapterError):
            from harness.adapter import parse_report
            parse_report(b"not a report")
        problems = []
        _reconstruct_host(host_stability(), problems, expected_samples=5)
        self.assertTrue(any("probe timings" in problem for problem in problems))

    def test_07_output_control_compares_the_destination_file_digest(self):
        rows = pilot_rows()
        data = control_rows()
        output = next(item for item in data if item["kind"] == "forced_miss_output")
        output["reference"] = copy.deepcopy(output["premutation_reference"])
        report = verify_pilot(rows, control_data=data)
        # An ineffective mutation is a control failure, not established
        # incorrect reuse. It stops the pilot but is not CORRECTNESS FAILURE.
        self.assertEqual(report.decision.state, PILOT_STOP)
        self.assertTrue(any("selected output" in item.reason
                            for item in report.pilot_evidence.controls
                            if item.kind == "forced_miss_output"))

    def test_08_missing_production_explanation_leaves_the_control_unresolved(self):
        rows = pilot_rows()
        data = control_rows()
        read = next(item for item in data if item["kind"] == "forced_miss_read")
        read["explain_record"] = None
        report = verify_pilot(rows, control_data=data)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, INCOMPLETE)
        self.assertTrue(any("dependency explanation" in reason
                            for reason in report.pilot_evidence.incomplete))
        other = control_rows()
        item = next(entry for entry in other if entry["kind"] == "forced_miss_read")
        item["explain_record"] = dict(item["explain_record"],
                                      execution_id="another-execution")
        item["explain_sha256"] = evidence.manifest_sha256(item["explain_record"])
        mismatched = verify_pilot(rows, control_data=other)
        self.assertFalse(mismatched.ok)
        self.assertTrue(any("not bound to the recorded cold execution" in problem
                            for problem in mismatched.problems))

    def test_09_production_evidence_requires_original_blobs_and_metadata(self):
        document = H.manifest(stdout=b"hello\n")
        observation = evidence.observation_from_manifest(document)
        with tempfile.TemporaryDirectory() as tmp:
            store = evidence.BlobStore(tmp)
            store.put(b"")
            store.put(b"hello\n")
            store.put(b"line 1\nline 2\n")
            problems = []
            self.assertTrue(_check_observation(observation, document, "obs", problems,
                                               store, require_manifest=True))
            self.assertEqual(problems, [])
            self.assertEqual(evidence.verify_blobs(document, store), [])
            digest = document["stdout_sha256"]
            store._path(digest).write_bytes(b"tampered")
            self.assertTrue(evidence.verify_blobs(document, store))
        broken = copy.deepcopy(document)
        broken["entries"][0]["mode"] = None
        self.assertTrue(evidence.validate_manifest(broken))
        report = verify([], POPULATION, scope="pilot", n=5,
                        controls=control_rows(), host_stability=host_stability(),
                        expected_environment=H.ENVIRONMENT,
                        require_blobs=True, blobs=None)
        self.assertTrue(any("blob store" in problem for problem in report.problems))

    def test_10_production_bundle_rejects_a_test_mode_header(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            header = {"study": "TJ-E001", "scope": "pilot", "grant_test_mode": True,
                      "schedule_sha256": "0" * 64, "environment_fingerprint": "f" * 64,
                      "binary_sha256": "a" * 64, "expected_trials": 200,
                      "workload_order": list(POPULATION.pilot_ids),
                      "repetitions": [5], "commit": "c", "tree": "t"}
            (root / "run-header.json").write_text(json.dumps(header))
            with self.assertRaises(VerificationError):
                verify_run_bundle(root, POPULATION, grant_path=root / "grant.json")

    def test_10b_test_grant_cannot_reach_a_production_adapter(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(ClearanceError):
                execute_trial(
                    TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit")),
                    grant=H.make_grant(["E001-001"], repetitions=(5,)),
                    population=POPULATION, input_root=tmp,
                    environment_pin={"fingerprint": "e" * 64,
                                     "base_env": {"PATH": "/bin"}},
                    sandbox=None, invoker=None,
                    adapter_factory=lambda contract: __import__(
                        "harness.adapter", fromlist=["ProductionAdapter"]
                    ).ProductionAdapter("/bin/true", contract),
                    instrumentation=None, approved_procedures=frozenset())

    def test_10c_bundle_reconciles_original_attempts_and_schedule_order(self):
        empty = hashlib.sha256(b"").hexdigest()
        record = {"workload_id": "E001-001", "n": 5, "trial": 0,
                  "native": [{"index": 0, "attempt_id": "native:0:observation",
                               "t_ns": 0, "retry": 0, "outcome": "native",
                               "diagnostics_sha256": empty,
                               "observation": {"stdout_sha256": empty,
                                               "stderr_sha256": empty,
                                               "exit_status": 0}}],
                  "fresh": [{"index": 0, "attempt_id": "fresh:0:observation",
                             "t_ns": 0, "retry": 0, "outcome": "fresh",
                             "diagnostics_sha256": empty,
                             "observation": {"stdout_sha256": empty,
                                             "stderr_sha256": empty,
                                             "exit_status": 0}}],
                  "tracejit": [{"index": 0, "attempt_id": "tracejit:0:observation",
                                "t_ns": 0, "retry": 0, "outcome": "guard_miss",
                                "diagnostics_sha256": empty,
                                "engine_decision": {"kind": "executed",
                                                    "cache_decision": "Deoptimized",
                                                    "decision_reason": "synthetic",
                                                    "classification": "UNKNOWN",
                                                    "eligible_for_reuse": False},
                                "observation": {"stdout_sha256": empty,
                                                "stderr_sha256": empty,
                                                "exit_status": 0}}]}
        schedule = [TrialPlan("E001-001", 5, 0,
                              ("fresh", "native", "tracejit"))]
        report = json.dumps({
            "kind": "Executed",
            "cache_decision": {"decision": "Deoptimized", "reason": "synthetic"},
            "classification": "UNKNOWN", "eligible_for_reuse": False,
            "stdout_bytes": [], "stderr_bytes": [], "exit_code": 0,
            "execution_id": "synthetic-execution",
        }, sort_keys=True).encode()
        attempts = []
        for arm in ("fresh", "native", "tracejit"):
            raw = report if arm == "tracejit" else b""
            shared = {"workload_id": "E001-001", "n": 5, "trial": 0,
                      "arm": arm, "index": 0, "process_observed": True,
                      "retry": 0, "duration_ns": 0, "failed": False,
                      "diagnostics_sha256": empty, "diagnostics_hex": "",
                      "delivered_stdout_sha256": empty,
                      "delivered_stderr_sha256": empty,
                      "stdout_hex": raw.hex(), "stderr_hex": "",
                      "exit_status": 0,
                      "stdout_sha256": hashlib.sha256(raw).hexdigest(),
                      "stderr_sha256": empty}
            attempts.append({"attempt_id": "%s:0:process" % arm,
                             "phase": "process", "report": None, **shared})
            attempts.append({"attempt_id": "%s:0:observation" % arm,
                             "phase": "observation",
                             "report": ({"kind": "executed",
                                         "cache_decision": "Deoptimized",
                                         "decision_reason": "synthetic",
                                         "classification": "UNKNOWN",
                                         "eligible_for_reuse": False}
                                        if arm == "tracejit" else None),
                             **shared})
        status = {"status": "complete", "aborted": False, "trials": 1}
        self.assertEqual(_reconcile_attempts([record], attempts, [], status, schedule), [])
        problems = _reconcile_attempts([record], attempts[:-1], [], status, schedule)
        self.assertTrue(any("needs exactly one observation attempt" in problem
                            for problem in problems))
        problems = _reconcile_attempts([record], attempts, [],
                                       {"status": "aborted"}, schedule)
        self.assertTrue(any("complete final status" in problem for problem in problems))

    def test_11_controls_are_reconstructed_against_their_frozen_definition(self):
        rows = pilot_rows()
        data = control_rows()
        data[0]["command"] = ["sed"]
        report = verify_pilot(rows, control_data=data)
        self.assertFalse(report.ok)
        self.assertTrue(any("registered command" in problem for problem in report.problems))

    def test_12_verified_reuse_with_a_failing_observation_is_a_correctness_failure(self):
        rows = pilot_rows()
        item = rows[0]
        for invocation in item["tracejit"]:
            wrong = H.observation(stdout=b"wrong\n")
            invocation["outcome"] = "verified_reuse"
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
        self.assertIsNotNone(report.decision)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn(item["workload_id"], report.incorrect_hits)

    def test_13_failed_negative_control_has_correctness_priority(self):
        data = control_rows()
        miss = next(item for item in data if item["kind"] == "forced_miss_read")
        wrong = H.observation(stdout=b"wrong\n")
        H.set_control_delivered(miss, b"wrong\n", reused=True)
        miss["second"]["observation"] = wrong
        miss["second"]["observation_manifest"] = H.manifest_of(wrong)
        miss["second"]["reused"] = True
        report = verify_pilot(pilot_rows(), control_data=data)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        # A control that fails without observed incorrect reuse is not a
        # correctness failure; it is a pilot gate failure.
        other = verify_pilot(pilot_rows(), control_data=control_rows(pass_all=False))
        self.assertEqual(other.decision.state, PILOT_STOP)

    def test_14_conditional_speedup_is_the_registered_mean_and_break_even_is_reconstructed(self):
        unbounded = reporting.aggregate([reporting.trial_row(
            baseline_total=100, controlled_total=50, eligible_baseline=100,
            guard_total=0, conditional=[2.0], strata={},
            guard_measured=True)], strata_names=())
        self.assertEqual(unbounded["smax_eligible"], "UNBOUNDED")
        self.assertEqual(unbounded["smax_eligible_status"], "UNBOUNDED")
        row = reporting.trial_row(
            baseline_total=100, controlled_total=50, eligible_baseline=100,
            guard_total=0, conditional=[1.0, 3.0], strata={},
            guard_measured=True)
        self.assertEqual(row["s_cond"], 2.0)
        # R18-B2: break-even consumes only reconciled run evidence. Summary
        # records alone are refused before any estimate is formed.
        with self.assertRaises(VerificationError):
            verify_break_even(
                {5: pilot_rows()}, POPULATION, controls=control_rows(),
                host_stability=host_stability(), expected_environment=H.ENVIRONMENT,
                blobs=evidence.BlobStore(tempfile.mkdtemp()), scope="pilot",
                expected_binary_sha256=H.FIXTURE_ENGINE_SHA,
                expected_runtime_identity_sha256=H.fixture_runtime_identity_sha256(),
                attempts_by_n={5: []})
        result = reporting.break_even(
            {n: {"complete": False, "s_net": None}
             for n in reporting.REPETITIONS})
        self.assertEqual(result["status"], "NOT AVAILABLE AT THIS AGGREGATION LEVEL")

    def test_15_secondary_production_verification_requires_attempts(self):
        """R16-B4: a production-marked secondary path needs original attempts.

        Caller-supplied digests, blobs and summary records are not enough. The
        local correctness validator rebuilds the attempts themselves, so both
        production helpers refuse when those attempts are absent.
        """
        with self.assertRaises(VerificationError):
            verify(pilot_rows(), POPULATION, scope="pilot", n=5,
                   controls=control_rows(), host_stability=host_stability(),
                   expected_environment=H.ENVIRONMENT,
                   require_blobs=True, blobs=evidence.BlobStore(tempfile.mkdtemp()),
                   require_manifests=True, production=True,
                   expected_binary_sha256=H.FIXTURE_ENGINE_SHA,
                   expected_runtime_identity_sha256=(
                       H.fixture_runtime_identity_sha256()))
        # R17-B3/R18-B2: an explicitly empty attempt collection is not evidence,
        # and a production call without the reconciled run evidence is refused.
        with self.assertRaises(VerificationError):
            verify(
                pilot_rows(), POPULATION, scope="pilot", n=5,
                controls=control_rows(), host_stability=host_stability(),
                expected_environment=H.ENVIRONMENT, require_blobs=True,
                blobs=evidence.BlobStore(tempfile.mkdtemp()),
                require_manifests=True, production=True, attempts=[],
                expected_binary_sha256=H.FIXTURE_ENGINE_SHA,
                expected_runtime_identity_sha256=(
                    H.fixture_runtime_identity_sha256()))
        with self.assertRaises(VerificationError):
            verify_break_even(
                {5: pilot_rows()}, POPULATION, controls=control_rows(),
                host_stability=host_stability(), expected_environment=H.ENVIRONMENT,
                blobs=evidence.BlobStore(tempfile.mkdtemp()), scope="pilot",
                expected_binary_sha256=H.FIXTURE_ENGINE_SHA,
                expected_runtime_identity_sha256=H.fixture_runtime_identity_sha256(),
                attempts_by_n={5: []})

    def test_16_producer_shaped_retry_establishes_incorrect_reuse(self):
        """R18-B1: the runner's own retry path authorizes the local finding.

        The retry is produced by ``execute_trial`` and the runner's
        infrastructure-fault path, so the failed retry-zero attempt, its fault
        record and the accepted retry-one attempts are the producer's own.
        """
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            input_root = root / "inputs"
            build_input(input_root, "E001-001")
            attempts, faults = [], []
            plan = TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit"))
            record = execute_trial(
                plan, grant=H.make_grant(["E001-001"], repetitions=(5,)),
                population=POPULATION, input_root=input_root,
                environment_pin={"fingerprint": "e" * 64,
                                 "base_env": {"PATH": os.environ.get("PATH", "")}},
                sandbox=Sandbox(root / "work"), invoker=RetryReuseInvoker(),
                adapter_factory=RetryReuseAdapter,
                instrumentation=FakeInstrumentation(),
                approved_procedures=frozenset({"synthetic-g1"}),
                raw_sink=attempts.append, fault_sink=faults.append)
            self.assertEqual(record.retries, 1)
            self.assertTrue(any(fault.get("reattempted") is True for fault in faults))
            self.assertTrue(any(item.get("retry") == 0 and item.get("failed")
                                for item in attempts))
            hits, excluded = _local_correctness_findings(
                [record.to_dict()], attempts, None, [plan], faults)
            self.assertIn(("E001-001", 0), hits, excluded)
            self.assertEqual(excluded, [])


if __name__ == "__main__":
    unittest.main()
