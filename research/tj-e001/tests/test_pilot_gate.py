"""Pilot-gate, median-bootstrap and evidence-integrity tests for revision 1.3.1.

Every record is synthetic. No workload, pilot or full execution is performed.
Records are constructed here from the raw schema so the test does not depend on
the shared helper module while it is being updated.
"""

import hashlib
import json
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import accounting, evidence, production_identity, verifier  # noqa: E402
from harness.accounting import Estimate, NOT_OBSERVED, NOT_SUSTAINED, OBSERVED  # noqa: E402
from harness.runner import arm_order  # noqa: E402
from harness.decision import (  # noqa: E402
    CORRECTNESS_FAILURE,
    INCOMPLETE,
    PILOT_PASS,
    PILOT_STOP,
    DecisionError,
    Evidence,
    PilotEvidence,
)
from harness.model import (  # noqa: E402
    OBSERVATION_KEYS,
    PRODUCTION_COMPONENTS,
    SETUP_METHOD,
)
from harness.registry import load_population  # noqa: E402

POPULATION = load_population()
PILOT_IDS = POPULATION.pilot_ids
TRIALS = 10
NATIVE_ENV = "a" * 64
CONTROLLED_ENV = "b" * 64


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


MANIFESTS: dict = {}


def _key(record: dict) -> tuple:
    return tuple(sorted(record.items()))


def observation(*, stdout: bytes = b"stdout", stderr: bytes = b"",
                exit_status: int = 0, include_output: bool = False,
                **overrides) -> dict:
    entries = [
        {"path": ".", "kind": "dir", "content_sha256": None, "target": None,
         "mode": 0o755, "uid": 1000, "gid": 1000, "mtime_ns": 1},
        {"path": "lines.txt", "kind": "file",
         "content_sha256": sha("line"), "target": None, "mode": 0o644,
         "uid": 1000, "gid": 1000, "mtime_ns": 1},
    ]
    if include_output:
        entries.append(
            {"path": "output.txt", "kind": "file",
             "content_sha256": sha(stdout.decode()), "target": None,
             "mode": 0o644, "uid": 1000, "gid": 1000, "mtime_ns": 1})
    manifest = {
        "stdout_sha256": sha(stdout.decode()),
        "stderr_sha256": sha(stderr.decode()),
        "exit_status": exit_status,
        "entries": entries,
    }
    values = evidence.observation_from_manifest(manifest)
    if overrides:
        values.update(overrides)
        MANIFESTS[_key(values)] = {}
    else:
        MANIFESTS[_key(values)] = manifest
    return values


def manifest_of(record: dict) -> dict:
    return dict(MANIFESTS.get(_key(record), {}))


def components(guard: int = 0) -> dict:
    values = {name: 0 for name in PRODUCTION_COMPONENTS}
    values["guard_validation"] = guard
    return values


def trial_record(workload_id: str, trial: int, *, n: int = 5,
                 contract: str = None, native_ns: int = 2000,
                 controlled_ns: int = 1000, guard: int = 0,
                 outcome: str = "verified_reuse", reused: bool = True,
                 delivered: dict = None, claimed: str = "PASS",
                 mismatches=None, native_environment: str = None,
                 controlled_environment: str = None) -> dict:
    contract = contract or POPULATION.contract_of(workload_id)
    fixture = POPULATION.fixture_digest(workload_id)
    native_env = native_environment or NATIVE_ENV
    controlled_env = controlled_environment or (
        native_env if contract == "native" else CONTROLLED_ENV)
    fresh_env = native_env if contract == "native" else controlled_env
    reference = observation()
    delivered = delivered if delivered is not None else observation()
    prestate = sha("prestate")
    if mismatches is None:
        mismatches = [] if claimed == "PASS" else ["stdout_sha256 differs"]

    def baseline(arm, index):
        return {
            "schema": 2,
            "study": "TJ-E001",
            "revision": "1.3.1",
            "workload_id": workload_id,
            "contract": contract,
            "arm": arm,
            "n": n,
            "trial": trial,
            "index": index,
            "outcome": "native_reference",
            "t_ns": native_ns,
            "a_ns": 0,
            "components_ns": {},
            "guard_cost_ns": 0,
            "reused": False,
            "eligible": None,
            "oracle": "PASS",
            "oracle_mismatches": [],
            "engine_decision": {},
            "experiment_cost_ns": 0,
            "observation": reference,
            "reference_observation": reference,
            "observation_manifest": manifest_of(reference),
            "reference_observation_manifest": manifest_of(reference),
            "prestate_sha256": prestate,
            "reference_prestate_sha256": prestate,
            "fixture_sha256": fixture,
            "environment_sha256": (native_env if arm == "native"
                                   else fresh_env if arm == "fresh"
                                   else controlled_env),
            "retry": 0,
        }

    kind = "reused" if reused else "executed"
    eligible = reused
    decision = {
        "kind": kind,
        "cache_decision": "Reused" if reused else "Executed",
        "decision_reason": "synthetic",
        "classification": "Guarded",
        "eligible_for_reuse": eligible,
    }

    def engine(index):
        return {
            "schema": 2,
            "study": "TJ-E001",
            "revision": "1.3.1",
            "workload_id": workload_id,
            "contract": contract,
            "arm": "tracejit",
            "n": n,
            "trial": trial,
            "index": index,
            "outcome": outcome,
            "t_ns": controlled_ns,
            "a_ns": 0,
            "components_ns": components(guard),
            "guard_cost_ns": guard,
            "guard_measured": True,
            "reused": reused,
            "eligible": eligible,
            "oracle": claimed,
            "oracle_mismatches": list(mismatches),
            "engine_decision": decision,
            "experiment_cost_ns": 0,
            "observation": delivered,
            "reference_observation": reference,
            "observation_manifest": manifest_of(delivered),
            "reference_observation_manifest": manifest_of(reference),
            "prestate_sha256": prestate,
            "reference_prestate_sha256": prestate,
            "fixture_sha256": fixture,
            "environment_sha256": controlled_env,
            "retry": 0,
        }

    return {
        "schema": 2,
        "study": "TJ-E001",
        "revision": "1.3.1",
        "workload_id": workload_id,
        "contract": contract,
        "n": n,
        "trial": trial,
        "fixture_sha256": fixture,
        "environment_sha256": native_env,
        "native_setup_ns": 0,
        "tracejit_setup_ns": 0,
        "fresh_setup_ns": 0,
        "setup_method": SETUP_METHOD,
        "arm_order": list(arm_order(workload_id, n, trial)),
        "native_environment_sha256": native_env,
        "fresh_environment_sha256": fresh_env,
        "controlled_environment_sha256": controlled_env,
        "fresh_procedure": ("direct-subprocess" if contract == "native"
                            else "audited-direct-repeat-v1"),
        "retries": 0,
        "native": [baseline("native", index) for index in range(n)],
        "fresh": [baseline("fresh", index) for index in range(n)],
        "tracejit": [engine(index) for index in range(n)],
    }


def pilot_records(**overrides):
    return [trial_record(workload_id, trial, **overrides)
            for workload_id in PILOT_IDS for trial in range(TRIALS)]


def control_results():
    from harness.controls import CONTROLS as REGISTERED

    prestate_manifest = {
        "stdout_sha256": sha(""), "stderr_sha256": sha(""), "exit_status": 0,
        "entries": [
            {"path": ".", "kind": "dir", "content_sha256": None,
             "target": None, "mode": 0o755, "uid": 1000, "gid": 1000,
             "mtime_ns": 1},
            {"path": "lines.txt", "kind": "file",
             "content_sha256": sha("line"), "target": None, "mode": 0o644,
             "uid": 1000, "gid": 1000, "mtime_ns": 1},
        ],
    }
    prestate = evidence.prestate_digest_from_manifest(prestate_manifest)
    control_env = {"PATH": "/bin", "HOME": "/tmp", "TMPDIR": "/tmp",
                   "TRACEJIT_CACHE_DIR": "/tmp/cache",
                   "TRACEJIT_ADMISSION": "always", "LC_ALL": "C",
                   "LANG": "C", "TZ": "UTC"}
    control_env_sha = hashlib.sha256(json.dumps(
        control_env, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    explanation = {"execution_id": "synthetic-execution-1",
                   "identity": {"input_dependencies": [{"path": "lines.txt"}]}}
    rows = []
    for spec in REGISTERED:
        kind = spec.kind
        miss = kind.startswith("forced_miss")
        output_kind = spec.output is not None
        reference = observation(stdout=(b"mutated" if miss else b"rebuilt"),
                                include_output=output_kind)
        premutation = (observation(stdout=b"original", include_output=output_kind)
                       if miss else None)
        after_manifest = json.loads(json.dumps(prestate_manifest))
        if miss:
            after_manifest["entries"][1]["content_sha256"] = sha("mutated")
        after_prestate = evidence.prestate_digest_from_manifest(after_manifest)
        cold_report = {
            "execution_id": "synthetic-execution-1",
            "decision": {"kind": "executed", "cache_decision": "Executed",
                         "decision_reason": "synthetic", "classification": "Guarded",
                         "eligible_for_reuse": True},
            "argv": list(spec.tokens), "environment_sha256": control_env_sha,
        }
        # The original report bytes the summary must be reconstructed from.
        # The production CLI report names neither the engine binary nor the
        # runtime, so the fixture does not invent those fields.
        cold_raw = {
            "kind": "Executed",
            "cache_decision": {"decision": "Executed", "reason": "synthetic"},
            "classification": "Guarded", "eligible_for_reuse": True,
            "stdout_bytes": list(b"mutated" if miss else b"rebuilt"),
            "stderr_bytes": [], "exit_code": 0,
            "execution_id": "synthetic-execution-1",
        }
        mutation = ({"path": "lines.txt", "before_sha256": sha("line"),
                     "after_sha256": sha("mutated"),
                     "before_manifest": prestate_manifest,
                     "after_manifest": after_manifest}
                    if miss else None)
        runtime_identity = production_identity.collect_runtime_identity()
        target = production_identity.target_executable(spec.tokens, control_env)
        wire_command = [production_identity.encode_os_string(str(token))
                        for token in spec.tokens]
        wire_environment = production_identity.encode_os_environment(control_env)
        explanation = {"execution_id": "synthetic-execution-1",
                       "command": wire_command,
                       "environment_sha256": control_env_sha,
                       "identity": {"input_dependencies": [{"path": "lines.txt"}],
                                    "command": wire_command,
                                    "argv": wire_command,
                                    "executable_hash": target["digest"],
                                    "cwd": "/tmp/tj-e001-control",
                                    "environment": wire_environment,
                                    "runtime_identity": runtime_identity,
                                    "environment_sha256": control_env_sha}}
        retained_report = json.dumps(cold_raw, sort_keys=True).encode()
        delivered_payload = json.loads(retained_report)
        if not miss:
            delivered_payload["kind"] = "Reused"
            delivered_payload["cache_decision"] = {"decision": "Reused",
                                                  "reason": "synthetic"}
        delivered_report = json.dumps(delivered_payload, sort_keys=True).encode()
        attempts = [
            {"attempt_id": "control:%s:%s" % (kind, phase), "phase": phase,
             "delivered_stdout_sha256": reference.get("stdout_sha256"),
             "delivered_stderr_sha256": reference.get("stderr_sha256"),
             "stdout_hex": (delivered_report if phase == "delivered"
                            else retained_report).hex(), "stderr_hex": "",
             "stdout_sha256": hashlib.sha256(
                 delivered_report if phase == "delivered"
                 else retained_report).hexdigest(),
             "stderr_sha256": hashlib.sha256(b"").hexdigest(),
             "exit_status": 0, "diagnostics_hex": "",
             "diagnostics_sha256": hashlib.sha256(b"").hexdigest()}
            for phase in ("cold", "cold-reference", "reference", "delivered")
        ]
        rows.append({
            "kind": kind, "name": "CTRL-" + kind,
            "command": list(spec.tokens),
            "mutated": list(spec.mutates),
            "output_path": spec.output,
            "observed_dependencies": ["lines.txt"],
            "dependency_source": "production-record",
            "cold_execution_id": "synthetic-execution-1",
            "cold_cwd": "/tmp/tj-e001-control",
            "engine_binary_sha256": "1" * 64,
            "runtime_identity_algorithm": "blake3",
            "target_executable": target,
            "runtime_identity_sha256": production_identity.runtime_identity_digest(
                runtime_identity),
            "cold_report": cold_report,
            "cold_report_sha256": evidence.manifest_sha256(cold_report),
            "cold_report_raw_hex": json.dumps(cold_raw).encode().hex(),
            "cold_reference": {"observation": reference,
                              "observation_manifest": manifest_of(reference)},
            "first_prestate_sha256": prestate,
            "first_prestate_manifest": prestate_manifest,
            "mutation": mutation,
            "explain_record": explanation,
            "explain_sha256": evidence.manifest_sha256(explanation),
            "explain_raw_sha256": hashlib.sha256(json.dumps(
                explanation, sort_keys=True, separators=(",", ":")).encode()).hexdigest(),
            "explain_bytes_hex": json.dumps(explanation, sort_keys=True,
                                            separators=(",", ":")).encode().hex(),
            "first": {"reused": False, "observation": reference,
                      "observation_manifest": manifest_of(reference)},
            "second": {"reused": not miss, "observation": reference,
                       "observation_manifest": manifest_of(reference)},
            "reference": {"observation": reference,
                          "observation_manifest": manifest_of(reference)},
            "premutation_reference": (
                {"observation": premutation,
                 "observation_manifest": manifest_of(premutation)}
                if premutation is not None else None),
            "reuse_prestate_sha256": after_prestate,
            "reference_prestate_sha256": after_prestate,
            "reuse_prestate_manifest": after_manifest,
            "reference_prestate_manifest": after_manifest,
            "reuse_prestate_paths": [".", "lines.txt"],
            "attempts": attempts,
        })
    return rows


HOST_STABLE = {"timings_ns": [10_000_000] * 10 + [10_100_000],
               "probe": "synthetic non-economic probe"}


def estimate(n, s_net):
    return Estimate(n=n, complete=True, problems=(), trials=TRIALS, s_net=s_net,
                    s_net_lower=s_net, s_net_upper=s_net, s_net_by_trial=(s_net,),
                    s_cond=None, p_eligible=None, smax_eligible=None,
                    workload_count=1, eligible_count=0)


class TestPilotGate(unittest.TestCase):
    def test_valid_pilot_verifies_and_passes_the_gate(self):
        report = verifier.verify(pilot_records(), POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertIsNotNone(report.pilot_evidence)
        self.assertEqual(report.pilot_evidence.workload_count, 20)
        self.assertEqual(report.pilot_evidence.trials, TRIALS)
        self.assertEqual(report.pilot_evidence.n, 5)
        self.assertEqual(report.decision.state, PILOT_PASS)
        self.assertTrue(report.coverage_complete)

    def test_failed_positive_control_stops_the_pilot(self):
        controls = control_results()
        control = controls[0]
        control["second"]["reused"] = False
        # The claimed decision and its original report must agree, so a failed
        # positive control is a genuine miss, not a contradicted summary.
        for attempt in control["attempts"]:
            if attempt.get("phase") != "delivered":
                continue
            payload = json.loads(bytes.fromhex(attempt["stdout_hex"]))
            payload["kind"] = "Executed"
            payload["cache_decision"] = {"decision": "Executed",
                                        "reason": "synthetic"}
            raw = json.dumps(payload, sort_keys=True).encode()
            attempt["stdout_hex"] = raw.hex()
            attempt["stdout_sha256"] = hashlib.sha256(raw).hexdigest()
        report = verifier.verify(pilot_records(), POPULATION, scope="pilot", n=5,
                                 controls=controls, host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, PILOT_STOP)

    def test_unstable_host_stops_the_pilot(self):
        report = verifier.verify(pilot_records(), POPULATION, scope="pilot", n=5,
                                 controls=control_results(),
                                 host_stability={"timings_ns": [10_000_000] * 10 + [13_000_000],
                                                 "probe": "synthetic"},
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, PILOT_STOP)

    def test_missing_control_is_incomplete(self):
        report = verifier.verify(pilot_records(), POPULATION, scope="pilot", n=5,
                                 controls=control_results()[:2],
                                 host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, INCOMPLETE)


class TestCorrectnessReconstruction(unittest.TestCase):
    def _replace(self, records, workload_id, trial, replacement):
        return [item for item in records
                if not (item["workload_id"] == workload_id and item["trial"] == trial)] \
            + [replacement]

    def test_recomputed_incorrect_hit_is_a_correctness_failure(self):
        bad = trial_record(PILOT_IDS[0], 0,
                           delivered=observation(stdout=b"wrong"),
                           outcome="incorrect_hit", reused=True, claimed="FAIL")
        records = self._replace(pilot_records(), PILOT_IDS[0], 0, bad)
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.decision.state, CORRECTNESS_FAILURE)
        self.assertIn(PILOT_IDS[0], report.pilot_evidence.incorrect_hits)
        self.assertTrue(report.excluded)

    def test_corrupted_digest_with_passing_claim_fails_verification(self):
        bad = trial_record(PILOT_IDS[1], 0,
                           delivered=observation(stderr_sha256=sha("tampered")),
                           claimed="PASS")
        records = self._replace(pilot_records(), PILOT_IDS[1], 0, bad)
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertFalse(report.ok)
        self.assertTrue(any("recomputed" in problem for problem in report.problems))

    def test_foreign_invocation_is_rejected(self):
        records = pilot_records()
        records[0]["tracejit"][0]["workload_id"] = PILOT_IDS[2]
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertFalse(report.ok)
        self.assertTrue(any("bound to workload_id" in problem for problem in report.problems))

    def test_native_environment_reused_by_a_controlled_arm_is_rejected(self):
        non_native = [wid for wid in PILOT_IDS
                      if POPULATION.contract_of(wid) != "native"]
        if not non_native:
            self.skipTest("no non-native pilot workload")
        workload = non_native[0]
        records = self._replace(
            pilot_records(), workload, 0,
            trial_record(workload, 0, controlled_environment=NATIVE_ENV))
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertFalse(report.ok)
        self.assertTrue(any("native environment" in problem for problem in report.problems))

    def test_other_repetition_counts_are_excluded_not_silently_skipped(self):
        records = pilot_records()
        records.append(trial_record(PILOT_IDS[0], 0, n=10))
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertFalse(report.ok)
        self.assertTrue(any("rejects the whole pilot submission" in problem
                            for problem in report.problems))

    def test_missing_trial_is_rejected(self):
        records = pilot_records()
        records.remove(records[3])
        report = verifier.verify(records, POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertFalse(report.ok)
        self.assertTrue(any("missing independent trial" in problem
                            for problem in report.problems))


class TestEvidenceIssuance(unittest.TestCase):
    def test_caller_cannot_construct_full_evidence(self):
        with self.assertRaises(DecisionError):
            Evidence(provenance="raw-records", trials=10, n=10,
                     coverage_complete=True, incorrect_hits=(), unresolved=(),
                     unusable=(), pilot_gate_failures=(), s_net=1.2,
                     s_net_lower=1.15, s_net_upper=1.25, smax_guard=1.3,
                     workload_count=200, contract_strata_complete=True)

    def test_caller_cannot_construct_pilot_evidence(self):
        with self.assertRaises(DecisionError):
            PilotEvidence(provenance="raw-records", trials=10, n=5, workload_count=20,
                          incorrect_hits=(), unresolved=(), unusable=(), incomplete=(),
                          controls=(), host_stable=True, host_drift_ratio=0.0,
                          s_net=1.0, s_net_lower=1.0, s_net_upper=1.0)


class TestStatistics(unittest.TestCase):
    def test_zero_guard_cost_gives_exactly_one(self):
        self.assertEqual(accounting.guard_ceiling(1000, 0), 1.0)
        report = verifier.verify(pilot_records(guard=0), POPULATION, scope="pilot", n=5,
                                 controls=control_results(), host_stability=HOST_STABLE,
                                 expected_environment=NATIVE_ENV)
        self.assertTrue(report.ok, report.problems)
        self.assertEqual(report.totals["smax_guard"], 1.0)

    def test_break_even_requires_sustained_coverage(self):
        reversed_later = {1: estimate(1, 1.2), 2: estimate(2, 1.1),
                          5: estimate(5, 1.3), 10: estimate(10, 1.4),
                          100: estimate(100, 0.9)}
        result = accounting.break_even(reversed_later)
        self.assertEqual(result.first_passing, 1)
        self.assertIsNone(result.value)
        self.assertEqual(result.status, NOT_SUSTAINED)

        given_up_then_held = {1: estimate(1, 1.2), 2: estimate(2, 1.1),
                              5: estimate(5, 0.9), 10: estimate(10, 1.3),
                              100: estimate(100, 1.4)}
        result = accounting.break_even(given_up_then_held)
        self.assertEqual(result.value, 10)
        self.assertEqual(result.status, OBSERVED)

        sustained = {n: estimate(n, 1.2) for n in (1, 2, 5, 10, 100)}
        result = accounting.break_even(sustained)
        self.assertEqual(result.value, 1)
        self.assertEqual(result.status, OBSERVED)

        never = {n: estimate(n, 0.9) for n in (1, 2, 5, 10, 100)}
        result = accounting.break_even(never)
        self.assertIsNone(result.value)
        self.assertEqual(result.status, NOT_OBSERVED)

    def test_median_bootstrap_is_not_the_mean_and_is_not_widened(self):
        values = [1.0] * 9 + [100.0]
        lower, upper = accounting.bootstrap_interval(values)
        point = accounting.median(values)
        self.assertEqual(point, 1.0)
        self.assertLessEqual(lower, point)
        self.assertGreaterEqual(upper, point)
        self.assertLess(upper, 2.0)

        # An independent mean bootstrap gives a very different interval.
        import random
        rng = random.Random(accounting.BOOTSTRAP_SEED)
        means = []
        for _ in range(accounting.BOOTSTRAP_RESAMPLES):
            draw = [values[rng.randrange(len(values))] for _ in range(len(values))]
            means.append(sum(draw) / len(draw))
        means.sort()
        mean_upper = accounting.percentile(means, 0.975)
        self.assertGreater(mean_upper, 5.0)
        self.assertLess(upper, mean_upper)

    def test_estimate_point_is_the_trial_median(self):
        from types import SimpleNamespace
        speeds = [2.0] * 9 + [100.0]
        records = [
            SimpleNamespace(
                n=5,
                workload_id="E001-001",
                trial=trial,
                clean=True,
                baseline_cost_ns=5000,
                controlled_cost_ns=max(1, int(5000 / speed)),
                tracejit=[SimpleNamespace(eligible=True, guard_cost_ns=0)],
            )
            for trial, speed in enumerate(speeds)
        ]
        result = accounting.estimate(records, 5)
        self.assertTrue(result.complete)
        self.assertEqual(result.s_net, accounting.median(result.s_net_by_trial))
        self.assertLess(result.s_net_upper, 2.0 * result.s_net)


if __name__ == "__main__":
    unittest.main()
