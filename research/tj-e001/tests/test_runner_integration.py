"""Integrated runner tests for revision 1.3.2 (B3, B7, B8.1, B9).

A synthetic invoker supplies known invocation durations. No production binary,
registered economic workload, pilot or full run is executed.
"""

import os
import pathlib
import sys
import tempfile
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))
sys.path.insert(0, str(STUDY_ROOT / "corpus"))

import generators  # noqa: E402
import harness.adapter as adapter_module  # noqa: E402
from harness.adapter import (  # noqa: E402
    EngineReport,
    GuardInstrumentation,
    InstrumentationUnavailable,
    ProcessResult,
)
from harness.model import PRODUCTION_COMPONENTS  # noqa: E402
from harness.runner import Sandbox, TrialPlan, execute_trial  # noqa: E402
from tests.helpers import POPULATION  # noqa: E402

NATIVE = (1_000_000, 1_100_000, 900_000, 950_000, 1_050_000)
FRESH = (2_000_000, 2_100_000, 1_900_000, 1_950_000, 2_050_000)
TRACEJIT = (500_000, 520_000, 480_000, 490_000, 510_000)
N = 5


def spec_of(workload_id):
    return next(item for item in POPULATION.data["specs"]
                if item["id"] == workload_id)


def build_input(root: pathlib.Path, workload_id: str) -> pathlib.Path:
    declared = spec_of(workload_id)["input"]
    relative = POPULATION.input_root(workload_id)
    directory = root / relative
    generators.build(declared["shape"], declared.get("params", {}), directory,
                     declared.get("dirs", ()))
    return root


class StubGrant:
    """A boundary grant stub. It raises outside its cleared scope."""

    def __init__(self, ids):
        self.ids = set(ids)

    def covers(self, workload_id, n):
        if workload_id not in self.ids:
            raise RuntimeError("workload is outside the cleared set")
        if n not in (1, 2, 5, 10, 100):
            raise RuntimeError("N is outside the cleared set")


class FakeAdapter:
    def __init__(self, contract: str):
        self.contract = contract

    def argv(self, tokens):
        return ["fake-tracejit", self.contract, "--json", "--"] + list(tokens)

    def parse_report(self, payload):
        raise AssertionError("the synthetic invoker supplies the report directly")


class FakeInvoker:
    """Deterministic durations, driven by the frozen arm order."""

    def __init__(self, arms, n=N, *, reuse=False, mismatch=False, mutate=None):
        self.arms = tuple(arms)
        self.n = n
        self.reuse = reuse
        self.mismatch = mismatch
        self.mutate = mutate
        self.calls = []
        self._sequence = 0

    def _arm_for_call(self):
        index = self._sequence
        self._sequence += 1
        return self.arms[index // self.n], index % self.n

    def run(self, argv, *, cwd, env, timeout_s):
        arm, index = self._arm_for_call()
        self.calls.append({"arm": arm, "index": index, "argv": tuple(argv),
                           "cwd": cwd, "env": dict(env)})
        durations = {"native": NATIVE, "fresh": FRESH, "tracejit": TRACEJIT}[arm]
        if self.mutate is not None:
            self.mutate(pathlib.Path(cwd), tuple(argv))
        if arm == "tracejit":
            if self.mismatch:
                (pathlib.Path(cwd) / "unexpected.txt").write_bytes(b"wrong\n")
            report = EngineReport(
                kind="Reused" if self.reuse else "Executed",
                cache_decision="Reused" if self.reuse else "Executed",
                decision_reason="synthetic",
                classification="PROVEN",
                eligible_for_reuse=True,
                stdout=b"",
                stderr=b"",
                exit_code=0,
                runtime_ns=durations[index],
                baseline_runtime_ns=0,
                contract=argv[1] if len(argv) > 1 else None,
            )
            return ProcessResult(stdout=b"", stderr=b"", exit_status=0,
                                 duration_ns=durations[index], report=report)
        return ProcessResult(stdout=b"", stderr=b"", exit_status=0,
                             duration_ns=durations[index])


class FakeInstrumentation:
    procedure_id = "synthetic-g1"

    def components(self, *, report, cwd):
        return {name: 10 for name in PRODUCTION_COMPONENTS}

    def guard_cost_ns(self, *, report, components):
        return 0


APPROVED = frozenset({"synthetic-g1"})
ENVIRONMENT = {"fingerprint": "e" * 64}


class RunnerCase(unittest.TestCase):
    workload_id = "E001-001"
    arms = ("native", "fresh", "tracejit")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.input_root = self.root / "inputs"
        build_input(self.input_root, self.workload_id)
        self.sandbox = Sandbox(self.root / "work")
        self.grant = StubGrant(POPULATION.ids)

    def tearDown(self):
        self.tmp.cleanup()

    def run_trial(self, invoker, *, workload_id=None, n=N,
                  grant=None):
        workload_id = workload_id or self.workload_id
        entry = TrialPlan(workload_id, n, 0, self.arms)
        return execute_trial(
            entry, grant=grant or self.grant, population=POPULATION,
            input_root=self.input_root, environment_pin=ENVIRONMENT,
            sandbox=self.sandbox, invoker=invoker,
            adapter_factory=FakeAdapter, instrumentation=FakeInstrumentation(),
            approved_procedures=APPROVED,
            base_env={"PATH": os.environ.get("PATH", "")},
            )


class TestKnownDurations(RunnerCase):
    def test_exact_reconstructed_totals_do_not_double_count_setup(self):
        record = self.run_trial(FakeInvoker(self.arms))
        self.assertEqual([item.t_ns for item in record.native], list(NATIVE[:N]))
        self.assertEqual([item.t_ns for item in record.fresh], list(FRESH[:N]))
        self.assertEqual([item.t_ns for item in record.tracejit], list(TRACEJIT[:N]))
        self.assertEqual(record.baseline_cost_ns,
                         record.native_setup_ns + sum(NATIVE[:N]))
        self.assertEqual(record.controlled_cost_ns,
                         record.tracejit_setup_ns + sum(TRACEJIT[:N]))
        self.assertNotEqual(record.native_setup_ns, NATIVE[0])
        for invocation in record.native + record.fresh + record.tracejit:
            self.assertEqual(invocation.a_ns, 0)

    def test_arm_order_is_a_permutation_and_setup_is_independent(self):
        record = self.run_trial(FakeInvoker(self.arms))
        self.assertEqual(sorted(record.arm_order), ["fresh", "native", "tracejit"])
        self.assertEqual(record.setup_method, "independent-sequence-setup-span")
        self.assertGreater(record.native_setup_ns, 0)

    def test_grant_is_checked_at_the_execution_boundary(self):
        with self.assertRaises(RuntimeError):
            self.run_trial(FakeInvoker(self.arms), workload_id="E001-101",
                           grant=StubGrant({"E001-001"}))


class TestStableIdentity(RunnerCase):
    def test_each_arm_uses_one_stable_absolute_working_directory(self):
        invoker = FakeInvoker(self.arms)
        self.run_trial(invoker)
        by_arm = {}
        for call in invoker.calls:
            by_arm.setdefault(call["arm"], []).append(call)
        for arm, calls in by_arm.items():
            paths = {call["cwd"] for call in calls}
            self.assertEqual(len(paths), 1, arm)
            self.assertTrue(pathlib.Path(calls[0]["cwd"]).is_absolute())
            identities = [adapter_module.identity_inputs(call["cwd"], call["env"])
                          for call in calls]
            for identity in identities[1:]:
                self.assertEqual(identity, identities[0], arm)

    def test_cache_is_outside_the_working_directory(self):
        invoker = FakeInvoker(self.arms)
        self.run_trial(invoker)
        working = {call["cwd"] for call in invoker.calls if call["arm"] == "tracejit"}
        cache = {call["env"]["TRACEJIT_CACHE_DIR"] for call in invoker.calls
                 if call["arm"] == "tracejit"}
        self.assertEqual(len(cache), 1)
        cache_path = pathlib.Path(cache.pop())
        for work in working:
            self.assertNotEqual(cache_path, pathlib.Path(work))
            self.assertNotIn(str(cache_path) + os.sep, str(pathlib.Path(work)) + os.sep)

    def test_mutating_workload_restores_the_pre_state_before_every_repetition(self):
        def mutate(cwd, argv):
            source = cwd / "build" / "out.bin"
            target = cwd / "build" / "out2.bin"
            if source.exists() and not target.exists():
                os.rename(source, target)

        self.workload_id = "E001-031"
        build_input(self.input_root, "E001-031")
        record = self.run_trial(FakeInvoker(self.arms, mutate=mutate))
        self.assertEqual(len({item.prestate_sha256 for item in record.native}), 1)
        self.assertEqual({item.prestate_sha256 for item in record.fresh},
                         {item.prestate_sha256 for item in record.native})
        self.assertEqual({item.prestate_sha256 for item in record.tracejit},
                         {item.prestate_sha256 for item in record.native})


class TestOraclePropagation(RunnerCase):
    def test_reuse_with_a_changed_delivery_preserves_failed_evidence(self):
        record = self.run_trial(FakeInvoker(self.arms, n=2, reuse=True, mismatch=True), n=2)
        for item in record.tracejit:
            self.assertTrue(item.reused)
            self.assertEqual(item.oracle, "FAIL")
            self.assertTrue(item.oracle_mismatches)
            self.assertIn(item.outcome, ("incorrect_hit", "harness_failure"))

    def test_verified_reuse_with_equal_delivery_passes(self):
        record = self.run_trial(FakeInvoker(self.arms, n=2, reuse=True), n=2)
        for item in record.tracejit:
            self.assertTrue(item.reused)
            self.assertEqual(item.oracle, "PASS")
            self.assertEqual(item.outcome, "verified_reuse")


class TestInstrumentation(RunnerCase):
    def _run_with(self, instrumentation, approved):
        entry = TrialPlan(self.workload_id, 1, 0, self.arms)
        return execute_trial(
            entry, grant=self.grant, population=POPULATION,
            input_root=self.input_root, environment_pin=ENVIRONMENT,
            sandbox=self.sandbox, invoker=FakeInvoker(self.arms, n=1),
            adapter_factory=FakeAdapter, instrumentation=instrumentation,
            approved_procedures=approved,
            base_env={"PATH": os.environ.get("PATH", "")})

    def test_missing_instrumentation_is_refused(self):
        with self.assertRaises(InstrumentationUnavailable):
            self._run_with(GuardInstrumentation(), APPROVED)

    def test_unapproved_procedure_is_refused(self):
        with self.assertRaises(InstrumentationUnavailable):
            self._run_with(FakeInstrumentation(), frozenset())


if __name__ == "__main__":
    unittest.main()
