"""Integrated runner tests for revision 1.3.1 (E001-B3, B7, B9).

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


class FakeAdapter:
    def __init__(self, contract: str):
        self.contract = contract

    def argv(self, command):
        return ["fake-tracejit", self.contract, "--json", "--"] + command.split()

    def parse_report(self, payload):
        raise AssertionError("the synthetic invoker supplies the report directly")


class FakeInvoker:
    """Deterministic durations. Optionally simulates a mutating command."""

    def __init__(self, *, reuse: bool = False, mismatch: bool = False,
                 mutate=None):
        self.reuse = reuse
        self.mismatch = mismatch
        self.mutate = mutate
        self.calls = []

    def run(self, argv, *, cwd, env, timeout_s):
        name = pathlib.Path(cwd).name
        arm, index_text = name.rsplit("-", 1)
        index = int(index_text)
        self.calls.append((arm, index, tuple(argv)))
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
                contract=argv[1],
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


class TestKnownDurations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.input_root = self.root / "inputs"
        build_input(self.input_root, "E001-001")
        build_input(self.input_root, "E001-101")
        self.sandbox = Sandbox(self.root / "work")

    def tearDown(self):
        self.tmp.cleanup()

    def run_trial(self, invoker, *, workload_id="E001-001", n=N,
                  contract_env=None):
        entry = TrialPlan(workload_id, n, 0, ("native", "fresh", "tracejit"))
        return execute_trial(
            entry, population=POPULATION, input_root=self.input_root,
            environment_pin=ENVIRONMENT, sandbox=self.sandbox, invoker=invoker,
            adapter_factory=FakeAdapter, instrumentation=FakeInstrumentation(),
            approved_procedures=APPROVED,
            base_env={"PATH": os.environ.get("PATH", "")},
            contract_env=contract_env)

    def test_exact_reconstructed_totals_do_not_double_count_setup(self):
        record = self.run_trial(FakeInvoker())
        self.assertEqual([item.t_ns for item in record.native], list(NATIVE[:N]))
        self.assertEqual([item.t_ns for item in record.fresh], list(FRESH[:N]))
        self.assertEqual([item.t_ns for item in record.tracejit], list(TRACEJIT[:N]))
        self.assertEqual(record.baseline_cost_ns,
                         record.native_setup_ns + sum(NATIVE[:N]))
        self.assertEqual(record.controlled_cost_ns,
                         record.tracejit_setup_ns + sum(TRACEJIT[:N]))
        # The first invocation is charged once, as its own invocation, never as setup.
        self.assertNotEqual(record.native_setup_ns, NATIVE[0])
        self.assertEqual(record.baseline_cost_ns - record.native_setup_ns, sum(NATIVE[:N]))
        for invocation in record.native + record.fresh + record.tracejit:
            self.assertEqual(invocation.a_ns, 0)

    def test_setup_is_an_independent_span_and_arm_order_is_a_permutation(self):
        record = self.run_trial(FakeInvoker())
        self.assertEqual(sorted(record.arm_order), ["fresh", "native", "tracejit"])
        self.assertEqual(record.setup_method, "independent-sequence-setup-span")
        self.assertGreater(record.native_setup_ns, 0)

    def test_a_contract_workload_runs_the_controlled_arm_in_another_environment(self):
        record = self.run_trial(FakeInvoker(), workload_id="E001-101",
                                contract_env={"TJ_E001_CONTRACT_MARKER": "1"})
        self.assertEqual(record.contract, "compiler-runtime-v1")
        self.assertNotEqual(record.native_environment_sha256,
                            record.controlled_environment_sha256)


class TestPreStateRestoration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.input_root = self.root / "inputs"
        build_input(self.input_root, "E001-031")
        self.sandbox = Sandbox(self.root / "work")

    def tearDown(self):
        self.tmp.cleanup()

    def mutate(self, cwd, argv):
        if "build/out.bin" not in argv:
            return
        source = cwd / "build" / "out.bin"
        target = cwd / "build" / "out2.bin"
        if source.exists():
            os.rename(source, target)

    def test_mutating_workload_restores_the_registered_pre_state_each_time(self):
        entry = TrialPlan("E001-031", 5, 0, ("native", "fresh", "tracejit"))
        record = execute_trial(
            entry, population=POPULATION, input_root=self.input_root,
            environment_pin=ENVIRONMENT, sandbox=self.sandbox,
            invoker=FakeInvoker(mutate=self.mutate),
            adapter_factory=FakeAdapter, instrumentation=FakeInstrumentation(),
            approved_procedures=APPROVED,
            base_env={"PATH": os.environ.get("PATH", "")})
        native_prestates = {item.prestate_sha256 for item in record.native}
        fresh_prestates = {item.prestate_sha256 for item in record.fresh}
        tracejit_prestates = {item.prestate_sha256 for item in record.tracejit}
        self.assertEqual(len(native_prestates), 1)
        self.assertEqual(native_prestates, fresh_prestates)
        self.assertEqual(native_prestates, tracejit_prestates)
        for item in record.tracejit:
            self.assertEqual(item.oracle, "PASS")


class TestOraclePropagation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.input_root = self.root / "inputs"
        build_input(self.input_root, "E001-001")
        self.sandbox = Sandbox(self.root / "work")

    def tearDown(self):
        self.tmp.cleanup()

    def trial(self, invoker):
        entry = TrialPlan("E001-001", 2, 0, ("native", "fresh", "tracejit"))
        return execute_trial(
            entry, population=POPULATION, input_root=self.input_root,
            environment_pin=ENVIRONMENT, sandbox=self.sandbox, invoker=invoker,
            adapter_factory=FakeAdapter, instrumentation=FakeInstrumentation(),
            approved_procedures=APPROVED,
            base_env={"PATH": os.environ.get("PATH", "")})

    def test_reuse_with_a_changed_delivery_preserves_failed_evidence(self):
        record = self.trial(FakeInvoker(reuse=True, mismatch=True))
        for item in record.tracejit:
            self.assertTrue(item.reused)
            self.assertEqual(item.oracle, "FAIL")
            self.assertTrue(item.oracle_mismatches)
            self.assertIn(item.outcome, ("incorrect_hit", "harness_failure"))
        self.assertGreaterEqual(record.retries, 0)

    def test_verified_reuse_with_equal_delivery_passes(self):
        record = self.trial(FakeInvoker(reuse=True))
        for item in record.tracejit:
            self.assertTrue(item.reused)
            self.assertEqual(item.oracle, "PASS")
            self.assertEqual(item.outcome, "verified_reuse")


class TestInstrumentation(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        self.input_root = self.root / "inputs"
        build_input(self.input_root, "E001-001")
        self.sandbox = Sandbox(self.root / "work")

    def tearDown(self):
        self.tmp.cleanup()

    def run_with(self, instrumentation, approved):
        entry = TrialPlan("E001-001", 5, 0, ("native", "fresh", "tracejit"))
        return execute_trial(
            entry, population=POPULATION, input_root=self.input_root,
            environment_pin=ENVIRONMENT, sandbox=self.sandbox,
            invoker=FakeInvoker(), adapter_factory=FakeAdapter,
            instrumentation=instrumentation, approved_procedures=approved,
            base_env={"PATH": os.environ.get("PATH", "")})

    def test_missing_instrumentation_raises_instead_of_fabricating_components(self):
        with self.assertRaises(InstrumentationUnavailable):
            self.run_with(GuardInstrumentation(), APPROVED)

    def test_unapproved_procedure_raises(self):
        with self.assertRaises(InstrumentationUnavailable):
            self.run_with(FakeInstrumentation(), frozenset())


if __name__ == "__main__":
    unittest.main()
