"""Adversarial evidence-integrity tests for revision 1.3.1.

Each test produces the result the implementation review required. Where the
production-to-evidence path exists, the test uses it. No economic workload,
pilot or full run is executed.
"""

import copy
import os
import pathlib
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import experiment, verifier  # noqa: E402
from harness.adapter import InstrumentationUnavailable  # noqa: E402
from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    INCOMPLETE,
    DecisionError,
    Evidence,
    decide,
)
from harness import signature  # noqa: E402
from harness.grant import (  # noqa: E402
    ClearanceError,
    grant_payload,
    issue_test_grant,
    load_grant_for_test,
    reviewed_artifacts,
    signed_grant,
)
from harness.model import RecordError  # noqa: E402
from harness.oracle import UNRESOLVED, Entry, Observation, compare  # noqa: E402
from tests import helpers as H  # noqa: E402
from tests.helpers import (  # noqa: E402
    POPULATION,
    controls,
    host_stability,
    invocation,
)
from tests.test_verifier import (  # noqa: E402
    ENVIRONMENT,
    make_trial,
    population_records,
)


class ProductionAdapterActivated(AssertionError):
    """Signals that a test grant reached the production adapter."""


def verify_full(data, **kwargs):
    return verifier.verify(data, POPULATION, controls=controls(),
                           host_stability=host_stability(),
                           expected_environment=ENVIRONMENT, **kwargs)


def full_data():
    return [record.to_dict() for record in
            population_records(n=10, trials=10, eligible_speed=5.0)]


def replace_trial(data, workload_id, trial, record):
    return [item for item in data
            if not (item["workload_id"] == workload_id and item["trial"] == trial)] + [record]


class TestCoverageAdversarial(unittest.TestCase):
    def test_remove_one_expected_workload_is_rejected(self):
        data = [item for item in full_data() if item["workload_id"] != "E001-200"]
        report = verify_full(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing workload" in problem for problem in report.problems))

    def test_duplicate_successful_workload_is_rejected(self):
        data = full_data()
        data.append(copy.deepcopy(data[0]))
        report = verify_full(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("duplicate" in problem for problem in report.problems))

    def test_omit_one_independent_trial_is_incomplete(self):
        data = [item for item in full_data()
                if not (item["workload_id"] == "E001-001" and item["trial"] == 9)]
        report = verify_full(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing independent trial" in problem
                            for problem in report.problems))


class TestRecordAdversarial(unittest.TestCase):
    def test_change_registered_contract_is_rejected(self):
        data = copy.deepcopy(full_data())
        item = next(record for record in data if record["workload_id"] == "E001-001")
        item["contract"] = "allocator-entropy-v1"
        for arm in ("native", "fresh", "tracejit"):
            for record in item[arm]:
                record["contract"] = "allocator-entropy-v1"
        report = verify_full(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("contract" in problem for problem in report.problems))

    def test_engine_reuse_with_failed_oracle_is_a_correctness_failure(self):
        data = full_data()
        for trial in range(10):
            record = make_trial("E001-001", trial=trial, n=10, eligible=True).to_dict()
            for item in record["tracejit"]:
                item["outcome"] = "incorrect_hit"
                item["reused"] = True
                item["eligible"] = True
                item["oracle"] = "FAIL"
                item["oracle_mismatches"] = ["stdout differs"]
                wrong = H.observation(stdout=b"different\n")
                item["observation"] = wrong
                item["observation_manifest"] = H.manifest_of(wrong)
                item["engine_decision"]["kind"] = "reused"
                item["engine_decision"]["cache_decision"] = "Reused"
                item["engine_decision"]["eligible_for_reuse"] = True
            data = replace_trial(data, "E001-001", trial, record)
        report = verify_full(data)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn("E001-001", report.evidence.incorrect_hits)

    def test_omit_required_fallback_observation_is_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 10, 0, 0, 1000,
                       outcome="guard_miss", eligible=True,
                       omit_component="fallback")
        data = copy.deepcopy(full_data())
        item = next(record for record in data if record["workload_id"] == "E001-001")
        bad = item["tracejit"][0]
        bad["components_ns"].pop("fallback")
        bad["outcome"] = "guard_miss"
        bad["engine_decision"]["cache_decision"] = "Deoptimized"
        report = verify_full(data)
        self.assertFalse(report.ok)
        self.assertTrue(any("incomplete production component" in problem
                            for problem in report.problems))

    def test_missing_observation_metadata_is_unresolved_not_pass(self):
        data = full_data()
        for trial in range(10):
            record = make_trial("E001-001", trial=trial, n=10,
                                eligible=False).to_dict()
            record["tracejit"] = [
                invocation("E001-001", "tracejit", 10, trial, index, 1000,
                           outcome="conservative_refusal", eligible=False,
                           oracle_state="UNRESOLVED",
                           environment=H._arm_environment("E001-001")).to_dict()
                for index in range(10)]
            data = replace_trial(data, "E001-001", trial, record)
        report = verify_full(data)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, INCOMPLETE)
        self.assertTrue(any("E001-001" in reason for reason in report.excluded))
        for excluded in report.excluded:
            self.assertNotIn("PASS", excluded)

    def test_permission_metadata_absent_on_both_sides_is_unresolved(self):
        expected = Observation(
            stdout=b"", stderr=b"", exit_status=0,
            entries={"out.txt": Entry(kind="file", content=b"x", mode=None)})
        actual = Observation(
            stdout=b"", stderr=b"", exit_status=0,
            entries={"out.txt": Entry(kind="file", content=b"x", mode=None)})
        self.assertEqual(compare(expected, actual).status, UNRESOLVED)

    def test_nonfinite_timing_values_are_rejected(self):
        with self.assertRaises(RecordError):
            invocation("E001-001", "tracejit", 10, 0, 0, float("nan"),
                       outcome="conservative_refusal", eligible=False)
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as handle:
            handle.write('{"t_ns": Infinity}\n')
            path = handle.name
        with self.assertRaises(Exception):
            verifier.load_records(path)
        pathlib.Path(path).unlink()

    def test_caller_supplied_interval_cannot_reach_the_decision(self):
        with self.assertRaises(TypeError):
            decide(net_lower=1.15, net_upper=1.25)
        with self.assertRaises(DecisionError):
            Evidence(provenance="raw-records", trials=10, n=10,
                     coverage_complete=True, incorrect_hits=(), unresolved=(),
                     unusable=(), pilot_gate_failures=(), s_net=1.2,
                     s_net_lower=1.15, s_net_upper=1.25, smax_guard=1.3,
                     workload_count=200)


class TestFixtureAdversarial(unittest.TestCase):
    def test_changed_fixture_contents_fail_hash_verification(self):
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "corpus"))
        import generators
        import prepare
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            declared = {"shape": "text_lines", "params": {"seed": 3, "lines": 5}}
            entries = generators.with_parent_dirs(generators.compute_entries(declared))
            manifest = {"shapes": {"fixture": {"root": "shape-fixture",
                                               "files": entries}}}
            generators.build("text_lines", declared["params"], root / "shape-fixture")
            self.assertEqual(prepare.verify(root, manifest), [])
            target = root / "shape-fixture" / "lines.txt"
            target.write_bytes(b"changed")
            self.assertTrue(prepare.verify(root, manifest))


TEST_SECRET = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
OTHER_SECRET = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"
TEST_PUBLIC = signature.public_key(TEST_SECRET)


class TestGrantAdversarial(unittest.TestCase):
    def setUp(self):
        self.artifacts = reviewed_artifacts()
        self.environment = "f" * 64
        self.binary = "a" * 64
        self.key_id = "test-key"

    def _write(self, payload, directory=None):
        handle = tempfile.NamedTemporaryFile(
            "w", suffix=".json", delete=False,
            dir=directory if directory is not None else tempfile.gettempdir())
        handle.write(__import__("json").dumps(payload))
        handle.close()
        self.addCleanup(pathlib.Path(handle.name).unlink)
        return handle.name

    def _payload(self, **overrides):
        payload = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=self.environment,
            binary_sha256=self.binary, key_id=self.key_id, test_mode=True)
        payload.update(overrides)
        return signed_grant(payload, TEST_SECRET)

    def _load(self, payload):
        return load_grant_for_test(
            self._write(payload), kind="pilot", population=POPULATION,
            artifacts=self.artifacts,
            environment_fingerprint=self.environment,
            binary_sha256=self.binary, public_key_hex=TEST_PUBLIC)

    def test_valid_test_mode_grant_loads(self):
        grant = self._load(self._payload())
        self.assertTrue(grant.test_mode)
        self.assertEqual(set(grant.workload_ids), set(POPULATION.pilot_ids))

    def test_changed_artifact_digest_is_rejected(self):
        payload = self._payload()
        payload["artifacts"]["model"] = "0" * 64
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_wrong_revision_is_rejected(self):
        with self.assertRaises(ClearanceError):
            self._load(self._payload(revision="1.3.0"))

    def test_extension_workload_is_rejected(self):
        payload = self._payload()
        payload["workload_ids"] = list(payload["workload_ids"][:-1]) + ["E001-002"]
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_wrong_repetition_set_is_rejected(self):
        with self.assertRaises(ClearanceError):
            self._load(self._payload(repetitions=[100]))

    def test_wrong_trial_count_is_rejected(self):
        with self.assertRaises(ClearanceError):
            self._load(self._payload(trials=9))

    def test_short_token_is_rejected(self):
        with self.assertRaises(ClearanceError):
            self._load(self._payload(token="abc"))

    def test_grant_inside_the_study_tree_is_rejected(self):
        import harness.grant as grant_module
        target = pathlib.Path(grant_module.STUDY_ROOT) / "tests" / "_issued-grant.json"
        target.write_text(__import__("json").dumps(self._payload()))
        self.addCleanup(target.unlink)
        with self.assertRaises(ClearanceError):
            load_grant_for_test(target, kind="pilot", population=POPULATION,
                                artifacts=self.artifacts,
                                environment_fingerprint=self.environment,
                                binary_sha256=self.binary,
                                public_key_hex=TEST_PUBLIC)

    def test_production_grant_with_dirty_worktree_is_rejected(self):
        payload = self._payload(test_mode=False, worktree_clean=False)
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_unsigned_grant_is_rejected(self):
        payload = self._payload()
        payload.pop("signature")
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_grant_signed_with_another_key_is_rejected(self):
        payload = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=self.environment,
            binary_sha256=self.binary, key_id=self.key_id, test_mode=True)
        payload = signed_grant(payload, OTHER_SECRET)
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_unpinned_reviewer_key_is_rejected(self):
        from harness import grant as grant_module
        with mock.patch.object(grant_module, "load_verification_key",
                               side_effect=ClearanceError("unpinned")):
            with self.assertRaises(ClearanceError):
                grant_module.load_grant(
                    self._write(self._payload()), kind="pilot",
                    population=POPULATION, artifacts=self.artifacts,
                    environment_fingerprint=self.environment,
                    binary_sha256=self.binary)

    def test_changed_schedule_order_is_rejected(self):
        payload = self._payload()
        payload["workload_order"] = list(reversed(payload["workload_order"]))
        with self.assertRaises(ClearanceError):
            self._load(payload)

    def test_pilot_grant_cannot_cover_an_extension_workload_or_other_n(self):
        grant = self._load(self._payload())
        with self.assertRaises(ClearanceError):
            grant.covers("E001-002", 5)
        with self.assertRaises(ClearanceError):
            grant.covers(POPULATION.pilot_ids[0], 100)

    def test_test_mode_grant_cannot_activate_the_production_adapter(self):
        class Pin:
            fingerprint = self.environment
            binary_sha256 = self.binary
            def to_dict(self):
                return {}

        class Bomb:
            def __init__(self, *args, **kwargs):
                raise ProductionAdapterActivated(
                    "production adapter activated by a test grant")

        fake_prepare = types.ModuleType("prepare")
        fake_prepare.preflight = lambda root: []
        request = experiment.ExperimentRequest(
            scope_kind="pilot",
            grant_path=pathlib.Path(self._write(self._payload())),
            input_root=pathlib.Path(tempfile.gettempdir()),
            output_dir=pathlib.Path(tempfile.mkdtemp()),
            population=POPULATION,
            instrumentation=types.SimpleNamespace(
                procedure_id="synthetic-g1",
                components=lambda **kwargs: {},
                guard_cost_ns=lambda **kwargs: 0),
        )
        with mock.patch.dict(sys.modules, {"prepare": fake_prepare}), \
                mock.patch.object(experiment, "_binary", return_value="/bin/true"), \
                mock.patch.object(experiment.host, "collect", return_value=Pin()), \
                mock.patch.object(experiment, "load_approved_environment",
                                  return_value={}), \
                mock.patch.object(experiment, "verify_environment",
                                  return_value=None), \
                mock.patch.object(experiment, "approved_guard_procedures",
                                  return_value={"synthetic-g1": "0" * 64}), \
                mock.patch.object(experiment, "instrumentation_identity",
                                  return_value="0" * 64), \
                mock.patch.object(experiment.grants, "load_grant",
                                  return_value=issue_test_grant(
                                      token="1" * 64, kind="pilot",
                                      workload_ids=POPULATION.pilot_ids,
                                      workload_order=POPULATION.pilot_ids,
                                      repetitions=(5,), repetition_order=(5,),
                                      guard_profile_ids=(), schedule_sha256="0" * 64,
                                      trials=10, test_mode=True,
                                      key_id=self.key_id)), \
                mock.patch.object(experiment, "ProductionAdapter", Bomb):
            os_environ = mock.patch.dict("os.environ", {"TJ_E001_BINARY": "/bin/true"})
            os_environ.start()
            self.addCleanup(os_environ.stop)
            with self.assertRaises((ClearanceError, experiment.ExperimentError)):
                experiment.run_experiment(request)


if __name__ == "__main__":
    unittest.main()
