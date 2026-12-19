"""Targeted regressions for the revision 1.3.5 bounded corrections.

Each test is written to fail at head 6517007 and pass after the repair. The
tests prefer contradictory evidence over valid synthetic records.
"""

from __future__ import annotations

import hashlib
import json
import pathlib
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import evidence, reporting  # noqa: E402
from harness.adapter import SubprocessInvoker  # noqa: E402
from harness.experiment import instrumentation_identity  # noqa: E402
from harness.instrumentation import (InstrumentationMappingError,  # noqa: E402
                                     map_phase_counters)
from harness.runner import TrialPlan, execute_trial  # noqa: E402
from harness.verifier import (_control_observation, _reconcile_attempts,  # noqa: E402
                              _verify_contract_reference, verify)
from tests import helpers as H  # noqa: E402
from tests.helpers import POPULATION  # noqa: E402
from tests.test_runner_integration import FakeAdapter, FakeInstrumentation  # noqa: E402


def pilot_rows():
    return [H.make_trial(spec_id, trial=trial, n=5).to_dict()
            for spec_id in POPULATION.pilot_ids for trial in range(10)]


class Provider(FakeInstrumentation):
    def configuration(self):
        return {}


def _environment_digest(environment):
    keys = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
            "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
    payload = {key: environment.get(key, "") for key in keys}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _contract_item(*, wrong_reuse=False):
    observation = H.observation(stdout=b"same\n")
    manifest = H.manifest_of(observation)
    prestate, prestate_manifest = H._control_prestate()
    env_map = {"PATH": "/usr/bin:/bin", "HOME": "/tmp/home", "TMPDIR": "/tmp/a",
               "TRACEJIT_CACHE_DIR": "/tmp/cache", "TRACEJIT_ADMISSION": "always",
               "LC_ALL": "C", "LANG": "C", "TZ": "UTC"}
    checks = {}
    for name, reuse in (("cold_guarded", False), ("verified_reuse", True),
                        ("content_deoptimises", False),
                        ("environment_misses", False), ("native_separates", False)):
        contract_name = "native" if name == "native_separates" else "allocator-entropy-v1"
        check_env = dict(env_map)
        if name == "environment_misses":
            check_env["TMPDIR"] = "/tmp/b"
        target = H.fixture_target(("sed",), env_map)
        env_sha = _environment_digest(check_env)
        identity = {"cwd": "/tmp/contract-work", "cache_root": "/tmp/contract-cache",
                    "contract": contract_name,
                    "reference_contract": contract_name,
                    "environment": check_env,
                    "engine_binary_sha256": H.FIXTURE_ENGINE_SHA,
                    "runtime_identity_algorithm": "blake3",
                    "target_executable": target,
                    "runtime_identity_sha256": H.fixture_runtime_identity_sha256(),
                    "environment_sha256": env_sha}
        block = {
            "observation": observation, "observation_manifest": manifest,
            "prestate_sha256": prestate, "prestate_manifest": prestate_manifest,
            "reused": reuse, "classification": "Guarded" if name == "cold_guarded" else "Executed",
            **identity,
        }
        check = {"passed": True, "detail": "synthetic",
                 "evidence": {"run": dict(block), "reference": dict(block),
                              "reference_repeats": 2,
                              "reference_repeat": [dict(block, reused=False)],
                              **identity}}
        if name == "content_deoptimises":
            check["evidence"]["mutation"] = {
                "path": "lines.txt",
                "before_sha256": hashlib.sha256(b"line 1\nline 2\n").hexdigest(),
                "after_sha256": hashlib.sha256(b"mutated-selected-line\nline 2\n").hexdigest(),
                "before_manifest": prestate_manifest,
                "after_manifest": prestate_manifest,
            }
        checks[name] = check
    if wrong_reuse:
        checks["verified_reuse"]["evidence"]["run"]["reused"] = False
    target = H.fixture_target(("sed",), env_map)
    attempts = []
    for name, reuse in (("cold_guarded", False), ("verified_reuse", True),
                        ("content_deoptimises", False),
                        ("environment_misses", False),
                        ("native_separates", False)):
        report = {"kind": "reused" if reuse else "executed",
                  "cache_decision": "Reused" if reuse else "Executed",
                  "decision_reason": "synthetic",
                  "classification": "Guarded", "eligible_for_reuse": True}
        process = json.dumps({
            "kind": "Reused" if reuse else "Executed",
            "cache_decision": {"decision": report["cache_decision"],
                               "reason": "synthetic"},
            "classification": "Guarded", "eligible_for_reuse": True,
            "stdout_bytes": list(b"same\n"), "stderr_bytes": [],
            "exit_code": 0, "execution_id": "synthetic-execution",
        }, sort_keys=True).encode()
        delivered = hashlib.sha256(b"same\n").hexdigest()
        delivered_stderr = hashlib.sha256(b"").hexdigest()
        for side in ("run", "reference"):
            direct = side == "reference"
            stream = b"same\n" if direct else process
            attempts.append({
                "attempt_id": "contract:allocator-entropy-v1:%s:%s" % (name, side),
                "check": name, "side": side,
                "execution": "direct" if direct else "engine",
                "process_observed": True,
                "cwd": "/tmp/contract-work", "cache_root": "/tmp/contract-cache",
                "engine_binary_sha256": H.FIXTURE_ENGINE_SHA,
                "runtime_identity_algorithm": "blake3",
                "target_executable": target,
                "runtime_identity_sha256": H.fixture_runtime_identity_sha256(),
                "stdout_hex": stream.hex(),
                "stdout_sha256": hashlib.sha256(stream).hexdigest(),
                "stderr_hex": "", "stderr_sha256": hashlib.sha256(b"").hexdigest(),
                "delivered_stdout_sha256": delivered,
                "delivered_stderr_sha256": delivered_stderr,
                "exit_status": 0,
                "diagnostics_hex": "",
                "diagnostics_sha256": hashlib.sha256(b"").hexdigest(),
                "report": None if direct else report,
            })
    return {"contract": "allocator-entropy-v1", "checks": checks, "failed": [],
            "attempts": attempts}


class TestRegression135(unittest.TestCase):
    def test_b7_2_contract_reference_reconstructs_each_transition(self):
        problems = []
        _verify_contract_reference(_contract_item(), "allocator-entropy-v1", problems, None)
        self.assertEqual(problems, [])
        problems = []
        _verify_contract_reference(_contract_item(wrong_reuse=True),
                                   "allocator-entropy-v1", problems, None)
        self.assertTrue(any("reuse flag" in problem for problem in problems))

    def test_b7_4_actual_fields_are_mapped_and_overhead_is_paired(self):
        arm = "tracejit-controlled"

        def pair(index, baseline_ns, instrumented_ns, digest):
            return {
                "arm": arm,
                "baseline_condition": "phase_instrumentation_off",
                "instrumented_condition": "phase_instrumentation_on",
                "baseline_ns": baseline_ns, "instrumented_ns": instrumented_ns,
                "coordinate": "E001-001/n=5/t=0/i=%d" % index,
                "baseline_attempt_id": "E001-001:5:0:%s:%d:0:observation-off"
                                        % (arm, index),
                "instrumented_attempt_id": "E001-001:5:0:%s:%d:0:observation-on"
                                            % (arm, index),
                "baseline_observation_sha256": digest,
                "instrumented_observation_sha256": digest,
            }

        def retained(pairs):
            rows = []
            for item in pairs:
                for side, condition in (("baseline", "phase_instrumentation_off"),
                                        ("instrumented", "phase_instrumentation_on")):
                    rows.append({
                        "attempt_id": item[side + "_attempt_id"],
                        "duration_ns": item[side + "_ns"],
                        "observation_sha256": item[side + "_observation_sha256"],
                        "arm": item["arm"],
                        "instrumentation_condition": condition})
            return rows

        pairs = [pair(0, 1000, 1010, "1" * 64), pair(1, 1000, 1012, "3" * 64)]
        result = map_phase_counters(
            {"guard_validation_ns": 100, "guard_recheck_ns": 30,
             "lookup_key_ns": 10, "record_decode_ns": 5},
            paired=pairs, attempts=retained(pairs), end_to_end_ns=500)
        self.assertEqual(result["components"]["guard_validation"], 100)
        self.assertEqual(result["components"]["guard_recheck"], 30)
        self.assertEqual(result["components"]["lookup"], 15)
        self.assertEqual(result["overhead_ns"], 11)
        small = [pair(0, 1, 1, "1" * 64)]
        missing = map_phase_counters({}, paired=small, attempts=retained(small),
                                     end_to_end_ns=10)
        self.assertIn("guard_validation", missing["unavailable"])
        with self.assertRaises(InstrumentationMappingError):
            map_phase_counters({"guard_validation_ns": 100}, paired=small,
                               attempts=retained(small), end_to_end_ns=50)

    def test_b8_2_test_mode_grant_cannot_use_the_subprocess_invoker(self):
        entry = TrialPlan("E001-001", 5, 0, ("fresh", "native", "tracejit"))
        grant = H.make_grant(["E001-001"], repetitions=(5,))
        with self.assertRaises(Exception):
            execute_trial(
                entry, population=POPULATION, input_root=None,
                environment_pin={"fingerprint": H.ENVIRONMENT}, sandbox=None,
                invoker=SubprocessInvoker(), adapter_factory=lambda contract: FakeAdapter(contract),
                grant=grant, instrumentation=FakeInstrumentation(),
                approved_procedures=())

    def test_b8_3_provider_identity_binds_module_level_helpers(self):
        real = __import__("inspect").getsource

        def source(obj):
            if obj is Provider:
                return "class FakeInstrumentation: pass\n"
            return "HELPER = 1\n"

        with mock.patch("harness.experiment.inspect.getsource", side_effect=source):
            first = instrumentation_identity(Provider())
        with mock.patch("harness.experiment.inspect.getsource",
                        side_effect=lambda obj: ("class FakeInstrumentation: pass\n"
                                                 if obj is Provider
                                                 else "HELPER = 2\n")):
            second = instrumentation_identity(Provider())
        self.assertNotEqual(first, second)

    def test_b8_4_contradictory_duplicate_attempt_is_rejected(self):
        empty = hashlib.sha256(b"").hexdigest()
        record = {"workload_id": "E001-001", "n": 5, "trial": 0,
                  "native": [{"index": 0, "attempt_id": "native:0:observation",
                              "t_ns": 0, "retry": 0, "outcome": "native",
                              "diagnostics_sha256": empty,
                              "observation": {"stdout_sha256": empty,
                                              "stderr_sha256": empty,
                                              "exit_status": 0}}],
                  "fresh": [], "tracejit": []}
        schedule = [TrialPlan("E001-001", 5, 0, ("fresh", "native", "tracejit"))]
        attempt = {"workload_id": "E001-001", "n": 5, "trial": 0,
                   "arm": "native", "index": 0, "process_observed": True,
                   "attempt_id": "native:0:observation", "phase": "observation",
                   "retry": 0, "duration_ns": 0, "failed": False,
                   "diagnostics_sha256": empty, "stdout_hex": "", "stderr_hex": "",
                   "exit_status": 0, "stdout_sha256": empty, "stderr_sha256": empty}
        duplicate = dict(attempt, attempt_id="native:0:observation-2", duration_ns=9)
        problems = _reconcile_attempts([record], [attempt, duplicate], [],
                                       {"status": "complete", "aborted": False,
                                        "trials": 1}, schedule)
        self.assertTrue(any("exactly one observation attempt" in problem
                            for problem in problems))

    def test_b9_4_explanation_command_must_match_the_cold_report(self):
        data = H.controls()
        miss = next(item for item in data if item["kind"] == "forced_miss_read")
        miss["explain_record"]["command"] = ["wrong"]
        miss["explain_record"]["identity"]["command"] = ["wrong"]
        miss["explain_bytes_hex"] = json.dumps(
            miss["explain_record"], sort_keys=True,
            separators=(",", ":")).encode().hex()
        miss["explain_sha256"] = evidence.manifest_sha256(miss["explain_record"])
        report = verify(pilot_rows(), POPULATION, scope="pilot", n=5,
                        controls=data, host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertEqual(report.decision.state, "INCOMPLETE")

    def test_b10_2_missing_control_prestate_blob_is_rejected(self):
        item = H.controls()[0]
        problems = []
        unresolved = []
        blobs = evidence.BlobStore(pathlib.Path("/tmp/tj-e001-empty-blobs"))
        _control_observation(item, problems, blobs, unresolved,
                             require_manifest=True)
        self.assertTrue(any("missing" in problem or "blob" in problem
                            for problem in problems))

    def test_b10_3_contract_reference_passed_flag_is_not_trusted(self):
        item = _contract_item()
        item["checks"]["cold_guarded"]["evidence"]["run"]["classification"] = "Executed"
        problems = []
        _verify_contract_reference(item, "allocator-entropy-v1", problems, None)
        self.assertTrue(any("not Guarded" in problem for problem in problems))

    def test_b10_4_mutation_must_not_change_unrelated_entries(self):
        miss = next(row for row in H.controls() if row["kind"] == "forced_miss_read")
        extra = {"path": "unrelated.txt", "kind": "file",
                 "content_sha256": hashlib.sha256(b"x").hexdigest(),
                 "target": None, "mode": 0o644, "uid": 1000, "gid": 1000,
                 "mtime_ns": 1}
        miss["mutation"]["after_manifest"]["entries"].append(extra)
        miss["reference_prestate_manifest"] = miss["mutation"]["after_manifest"]
        miss["reuse_prestate_manifest"] = miss["mutation"]["after_manifest"]
        digest = evidence.prestate_digest_from_manifest(
            miss["mutation"]["after_manifest"])
        miss["reference_prestate_sha256"] = digest
        miss["reuse_prestate_sha256"] = digest
        problems = []
        unresolved = []
        observation = _control_observation(miss, problems, None, unresolved,
                                           require_manifest=True)
        self.assertIsNotNone(observation)
        self.assertFalse(observation.evidence_ok)

    def test_b12_1_harness_failure_does_not_hide_incorrect_reuse(self):
        rows = pilot_rows()
        item = rows[0]
        invocation = item["tracejit"][0]
        wrong = H.observation(stdout=b"wrong\n")
        invocation["outcome"] = "harness_failure"
        invocation["reused"] = True
        invocation["eligible"] = True
        invocation["oracle"] = "FAIL"
        invocation["oracle_mismatches"] = ["stdout differs"]
        invocation["observation"] = wrong
        invocation["observation_manifest"] = H.manifest_of(wrong)
        invocation["engine_decision"]["kind"] = "reused"
        invocation["engine_decision"]["cache_decision"] = "Reused"
        invocation["engine_decision"]["eligible_for_reuse"] = True
        report = verify(rows, POPULATION, scope="pilot", n=5,
                        controls=H.controls(), host_stability=H.host_stability(),
                        expected_environment=H.ENVIRONMENT)
        self.assertEqual(report.decision.state, "CORRECTNESS FAILURE")
        self.assertIn(item["workload_id"], report.incorrect_hits)

    def test_b12_3_unmeasured_guard_bound_is_not_a_measured_zero(self):
        row = reporting.trial_row(
            baseline_total=100, controlled_total=100, eligible_baseline=100,
            guard_total=0, conditional=[1.0], strata={}, guard_measured=False)
        self.assertIsNone(row["smax_guard"])
        self.assertFalse(row["guard_measured"])


if __name__ == "__main__":
    unittest.main()
