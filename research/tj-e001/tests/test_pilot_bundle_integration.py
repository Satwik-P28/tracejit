"""One producer-generated synthetic pilot bundle through the real harness path.

This test closes the gap left by ``test_regression_137``: that test builds trial
records with ``helpers.make_trial``, controls with ``helpers.controls`` and
contract attempts with ``_contracts``. Those are fixtures. Here nothing is
constructed by hand:

* ``experiment.run_experiment`` is the entry point;
* the schedule comes from the authenticated grant (``grant.build_schedule``);
* every trial is run by ``runner.execute_trial`` (restored pre-states, sandbox,
  cache lifecycle, arm order, sequence setup);
* controls are produced by ``controls.evaluate_controls``;
* contract references are produced by ``contract_reference.evaluate``;
* evidence is written by ``experiment.EvidenceWriter`` and ``evidence.BlobStore``;
* ``verifier.verify_run_bundle`` reconstructs the pilot from the written bundle.

Only two things are substituted:

1. External process execution. A synthetic process double stands in for the
   pinned CLI (``run --json``) and for direct command execution. It never runs a
   registered workload, a real economic command, or the production binary. It
   emulates the registered control command semantics so the producer's own
   control logic can be exercised.
2. Test-only approval boundaries that cannot exist here: the approved host pin,
   the reviewer key and authenticated grant, the reviewed artifact digests, the
   input preflight, the unapproved guard-instrumentation procedure and the
   audited ``contract_builds``. None of these touch trial, control or
   contract-reference evidence.

No economic workload is executed. No pilot or full run is authorised. No
measurement is claimed.
"""

import contextlib
import dataclasses
import hashlib
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(STUDY_ROOT) not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT))
if str(STUDY_ROOT / "corpus") not in sys.path:
    sys.path.insert(0, str(STUDY_ROOT / "corpus"))

import generators  # noqa: E402
import prepare  # noqa: E402
import harness.contract_reference as contract_reference  # noqa: E402
import harness.experiment as experiment  # noqa: E402
import harness.verifier as verifier  # noqa: E402
from harness import oracle  # noqa: E402
from harness import grant as grants  # noqa: E402
from harness.adapter import (  # noqa: E402
    AdapterError,
    ProcessResult,
    build_argv,
    parse_report,
)
from harness.controls import (  # noqa: E402
    READ_TOKENS,
    WRITE_TOKENS,
    target_executable_identity,
)
from harness.environment import EnvironmentPin  # noqa: E402
from harness import production_identity  # noqa: E402
from harness.model import CONTRACTS, PRODUCTION_COMPONENTS, TRIALS  # noqa: E402
from harness.registry import load_population  # noqa: E402
from harness.runner import workload_order  # noqa: E402

POPULATION = load_population()
ENGINE_BINARY = "synthetic-tracejit"
ENGINE_BINARY_SHA256 = hashlib.sha256(ENGINE_BINARY.encode()).hexdigest()
# The execution runtime identity is the production RuntimeIdentity object, not
# a host fingerprint. It is collected once for this process.
RUNTIME_IDENTITY = production_identity.collect_runtime_identity()
PILOT_N = 5
GUARD_PROCEDURE = "synthetic-guard-instrumentation"
ENVIRONMENT_IDENTITY_KEYS = ("PATH", "HOME", "TMPDIR", "TRACEJIT_CACHE_DIR",
                             "TRACEJIT_ADMISSION", "LC_ALL", "LANG", "TZ")
COMPONENTS = {name: 0 for name in PRODUCTION_COMPONENTS}
COMPONENTS["guard_validation"] = 100
STABILITY_TICK_NS = 10_000_000


def _environment_digest(env):
    payload = {name: env.get(name, "") for name in ENVIRONMENT_IDENTITY_KEYS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def _tree_digest(cwd):
    record = oracle.observation_record(oracle.capture_tree(pathlib.Path(cwd)))
    return record["tree_sha256"]


def _command_effect(tokens, cwd):
    """The registered command semantics the controls depend on.

    No other registered workload command is executed: an unregistered command
    returns fixed synthetic bytes and touches no file.
    """
    directory = pathlib.Path(cwd)
    if list(tokens) == list(READ_TOKENS):
        source = directory / "lines.txt"
        if not source.is_file():
            return b"", b"lines.txt is missing\n", 1, {}
        lines = source.read_bytes().splitlines(keepends=True)[:10]
        return b"".join(lines), b"", 0, {}
    if list(tokens) == list(WRITE_TOKENS):
        source = directory / "lines.txt"
        if not source.is_file():
            return b"", b"lines.txt is missing\n", 1, {}
        data = source.read_bytes().replace(b"a", b"b")
        produce = {"output.txt": data}
        (directory / "output.txt").write_bytes(data)
        return b"", b"", 0, produce
    return b"synthetic-command-stdout\n", b"", 0, {}


class SyntheticEngine:
    """One in-memory engine: cache, restoration and explanations.

    The cache identity is (cache root, contract, working directory, frozen
    argument vector, environment identity, input tree). A different input tree
    or environment is a miss, exactly as the registered checks require.
    """

    def __init__(self):
        self._entries = {}
        self._explanations = {}

    @staticmethod
    def _dependencies(tokens):
        if list(tokens) in (list(READ_TOKENS), list(WRITE_TOKENS)):
            return [{"path": "lines.txt"}]
        return []

    def _key(self, contract, tokens, cwd, env):
        cache = env.get("TRACEJIT_CACHE_DIR") or ""
        payload = [cache, contract, str(pathlib.Path(cwd).resolve()),
                   list(tokens), _environment_digest(env), _tree_digest(cwd)]
        return hashlib.sha256(json.dumps(payload, sort_keys=True,
                                         separators=(",", ":")).encode()).hexdigest()

    def _report(self, *, reused, delivered, execution_id):
        stdout, stderr, status = delivered
        payload = {
            "kind": "Reused" if reused else "Executed",
            "cache_decision": {"decision": "Reused" if reused else "Executed",
                               "reason": "synthetic"},
            "classification": "Guarded",
            "eligible_for_reuse": True,
            "stdout_bytes": list(stdout),
            "stderr_bytes": list(stderr),
            "exit_code": status,
            "execution_id": execution_id,
        }
        return json.dumps(payload, sort_keys=True).encode()

    def _explanation(self, execution_id, *, tokens, cwd, env, environment_sha):
        # The production explanation carries ``Vec<OsString>`` and the ``os_map``
        # environment wire form, so the synthetic record uses it byte for byte.
        command = [production_identity.encode_os_string(str(token))
                   for token in tokens]
        environment = production_identity.encode_os_environment(
            {name: env.get(name, "") for name in ENVIRONMENT_IDENTITY_KEYS})
        record = {
            "id": execution_id,
            "execution_id": execution_id,
            "command": command,
            "environment_sha256": environment_sha,
            "identity": {
                # The target command executable, not the TraceJIT engine. The
                # production digest is BLAKE3.
                "executable_hash": target_executable_identity(tokens, env)["digest"],
                "argv": command,
                "command": command,
                "cwd": str(pathlib.Path(cwd).resolve()),
                "environment": environment,
                "environment_sha256": environment_sha,
                "input_dependencies": self._dependencies(tokens),
                "runtime_identity": dict(RUNTIME_IDENTITY),
            },
        }
        self._explanations[execution_id] = record

    def explain(self, execution_id):
        record = self._explanations.get(execution_id)
        if record is None:
            return None, b""
        raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        return record, raw

    def invoke(self, contract, tokens, cwd, env):
        """Return (report bytes, duration in nanoseconds)."""
        if contract not in CONTRACTS:
            raise AdapterError("unregistered contract: %r" % (contract,))
        key = self._key(contract, tokens, cwd, env)
        environment_sha = _environment_digest(env)
        if key in self._entries:
            stored = self._entries[key]
            for relative, data in stored["files"].items():
                target = pathlib.Path(cwd) / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            delivered = (stored["stdout"], stored["stderr"], stored["status"])
            reused = True
            duration = 200_000
        else:
            stdout, stderr, status, files = _command_effect(tokens, cwd)
            self._entries[key] = {"stdout": stdout, "stderr": stderr,
                                  "status": status, "files": files}
            delivered = (stdout, stderr, status)
            reused = False
            duration = 500_000
        execution_id = "synthetic-" + key[:32]
        self._explanation(execution_id, tokens=tokens, cwd=cwd, env=env,
                          environment_sha=environment_sha)
        return self._report(reused=reused, delivered=delivered,
                            execution_id=execution_id), duration


_ENGINE = None


class SyntheticProductionAdapter:
    """The adapter boundary over the synthetic process double."""

    def __init__(self, binary, contract, *, admission="always"):
        if contract not in CONTRACTS:
            raise AdapterError("unregistered contract: %r" % (contract,))
        self.binary = binary
        self.contract = contract

    def argv(self, tokens):
        return build_argv(self.binary, tokens, self.contract)

    @staticmethod
    def parse_report(payload):
        return parse_report(payload)

    def explain_response(self, execution_id, *, cwd, env, timeout_s=60.0):
        return _ENGINE.explain(execution_id)

    def explain_record(self, execution_id, *, cwd, env, timeout_s=60.0):
        record, _raw = _ENGINE.explain(execution_id)
        return record

    def run(self, tokens, *, cwd, env, timeout_s):
        raw, duration = _ENGINE.invoke(self.contract, list(tokens), cwd, env)
        return ProcessResult(stdout=raw, stderr=b"", exit_status=0,
                             duration_ns=duration, diagnostics=b"")


class SyntheticSubprocessInvoker:
    """The process boundary. No process is started and no workload is run."""

    def run(self, argv, *, cwd, env, timeout_s):
        argv = list(argv)
        if argv and argv[0] == ENGINE_BINARY:
            tokens = argv[argv.index("--") + 1:]
            contract = "native"
            if "--contract" in argv:
                contract = argv[argv.index("--contract") + 1]
            raw, duration = _ENGINE.invoke(contract, tokens, cwd, env)
            return ProcessResult(stdout=raw, stderr=b"", exit_status=0,
                                 duration_ns=duration, diagnostics=b"")
        stdout, stderr, status, _files = _command_effect(argv, cwd)
        return ProcessResult(stdout=stdout, stderr=stderr, exit_status=status,
                             duration_ns=1_000_000, diagnostics=b"")


class SyntheticInstrumentation:
    """Research-only component source. Not approved anywhere outside this test."""

    procedure_id = GUARD_PROCEDURE

    def configuration(self):
        return {"window": "synthetic"}

    def components(self, *, report, cwd):
        return dict(COMPONENTS)

    def guard_cost_ns(self, *, report, components):
        return components["guard_validation"]


class DeterministicStability:
    """Host-stability timings without touching the host.

    The verifier reconstructs drift from the retained probe timings; the shape,
    the sample count and the 10 percent gate are the registered ones.
    """

    def __init__(self, root, samples=2):
        self.root = pathlib.Path(root)
        self.samples = samples
        self.timings = []

    def start(self):
        self.timings = [STABILITY_TICK_NS]

    def check(self):
        self.timings.append(STABILITY_TICK_NS)

    def to_dict(self):
        return {"stable": True, "drift_ratio": 0.0, "samples": len(self.timings),
                "limit": 0.10, "timings_ns": list(self.timings),
                "probe": "synthetic non-economic probe"}


def _materialise_inputs(root):
    """Materialise every registered pilot input.

    Generated shapes use the frozen generator. ``derived`` and ``pinned`` shapes
    are materialised by their own preparation, which needs a pinned toolchain and
    the pinned artifact; this host has neither, so a deterministic stand-in tree
    is written. That is fixture setup, not evidence: the records and their
    pre-state manifests still come from the runner.
    """
    declared_by_id = {spec["id"]: spec["input"] for spec in POPULATION.data["specs"]}
    built = set()
    standins = []
    for workload_id in POPULATION.pilot_ids:
        relative = POPULATION.input_root(workload_id)
        target = pathlib.Path(root) / relative
        if relative in built:
            continue
        declared = declared_by_id[workload_id]
        shape = declared["shape"]
        if shape in ("derived", "pinned"):
            target.mkdir(parents=True, exist_ok=True)
            recipe = declared.get("params", {}).get("recipe", shape)
            (target / "standin.txt").write_bytes(
                ("tj-e001 synthetic %s standin\n" % recipe).encode())
            standins.append(workload_id)
        else:
            target.mkdir(parents=True, exist_ok=True)
            generators.build(shape, declared.get("params", {}), target,
                             declared.get("dirs", ()))
        built.add(relative)
    return standins


def _pin():
    return EnvironmentPin(
        kernel="synthetic-kernel", machine="x86_64", cpu_model="synthetic-cpu",
        cpu_count=8, filesystem="synthetic-fs", tmpdir_filesystem="synthetic-tmpfs",
        python_version="3.12.0", compiler="synthetic-cc",
        tool_versions={"cc": "1.0"}, binary_sha256=ENGINE_BINARY_SHA256,
        path="/usr/bin:/bin", binary_path=None)


def _approved(pin):
    approved = dict(pin.to_dict())
    approved["status"] = "APPROVED"
    return approved


def _artifacts():
    return {"commit": "a" * 40, "tree": "b" * 40, "worktree_clean": True,
            "artifacts": {"model": "0" * 64}}


def _pilot_grant(fingerprint):
    order = workload_order(POPULATION.pilot_ids)
    return dataclasses.replace(
        grants.issue_test_grant(
            token="1" * 64, kind="pilot", workload_ids=POPULATION.pilot_ids,
            workload_order=order, repetitions=(PILOT_N,),
            repetition_order=(PILOT_N,), guard_profile_ids=(),
            schedule_sha256=grants.schedule_sha256(order, (PILOT_N,), ()),
            trials=TRIALS, test_mode=True, key_id="synthetic-test-key"),
        test_mode=False, binary_sha256=ENGINE_BINARY_SHA256,
        environment_fingerprint=fingerprint)


@contextlib.contextmanager
def approval_boundaries(pin, approved, artifacts, grant, *, production: bool):
    """Test-only approval boundaries, active for production and verification."""
    with contextlib.ExitStack() as stack:
        stack.enter_context(mock.patch.dict(os.environ, {
            "TJ_E001_BINARY": ENGINE_BINARY,
            "TJ_E001_DERIVED_BUILD": "synthetic-derived-build"}))
        stack.enter_context(mock.patch.object(
            experiment, "load_approved_environment", return_value=approved))
        stack.enter_context(mock.patch.object(
            grants, "reviewed_artifacts", return_value=artifacts))
        stack.enter_context(mock.patch.object(grants, "load_grant", return_value=grant))
        if production:
            stack.enter_context(mock.patch.object(
                experiment.host, "collect", return_value=pin))
            stack.enter_context(mock.patch.object(
                experiment, "approved_guard_procedures",
                return_value={GUARD_PROCEDURE: "0" * 64}))
            stack.enter_context(mock.patch.object(
                experiment, "_require_approved_instrumentation", return_value=None))
            stack.enter_context(mock.patch.object(
                experiment, "_require_fresh_reference_procedures", return_value=None))
            stack.enter_context(mock.patch.object(
                experiment, "_require_contract_pins", return_value=None))
            stack.enter_context(mock.patch.object(
                experiment, "ProductionAdapter", SyntheticProductionAdapter))
            stack.enter_context(mock.patch.object(
                experiment, "SubprocessInvoker", SyntheticSubprocessInvoker))
            stack.enter_context(mock.patch.object(
                experiment, "HostStability", DeterministicStability))
            stack.enter_context(mock.patch.object(
                contract_reference, "ProductionAdapter", SyntheticProductionAdapter))
            stack.enter_context(mock.patch.object(prepare, "preflight", return_value=[]))
        yield


def produce_baseline(root, *, grant):
    """One valid producer-generated pilot bundle. Stage C and Stage D share it."""
    global _ENGINE
    _ENGINE = SyntheticEngine()
    root = pathlib.Path(root)
    input_root = root / "inputs"
    input_root.mkdir(parents=True)
    standins = _materialise_inputs(input_root)
    output = root / "run"
    output.mkdir()
    grant_path = root / "grant.json"
    grant_path.write_text(json.dumps({"synthetic": "test grant"}))
    result = experiment.run_experiment(experiment.ExperimentRequest(
        scope_kind="pilot", grant_path=grant_path,
        input_root=input_root, output_dir=output,
        population=POPULATION,
        instrumentation=SyntheticInstrumentation()))
    return result, output, grant_path, standins


class TestPilotBundleIntegration(unittest.TestCase):
    def test_producer_generated_pilot_bundle_reaches_pilot_pass(self):
        pin = _pin()
        approved = _approved(pin)
        artifacts = _artifacts()
        grant = _pilot_grant(pin.fingerprint)
        schedule = grants.build_schedule(grant)
        self.assertEqual(len(schedule), TRIALS * len(POPULATION.pilot_ids))

        with tempfile.TemporaryDirectory() as directory:
            root = pathlib.Path(directory)
            with approval_boundaries(pin, approved, artifacts, grant,
                                     production=True):
                result, output, grant_path, _standins = produce_baseline(
                    root, grant=grant)
                report = verifier.verify_run_bundle(
                    output, grant_path=grant_path)

            records = verifier.load_records(output / "trials.jsonl")
            invocations = sum(len(record[arm]) for record in records
                              for arm in ("native", "fresh", "tracejit"))
            self.assertEqual(result.status, "complete")
            self.assertEqual(result.trials, len(schedule))
            self.assertEqual(len(records), TRIALS * len(POPULATION.pilot_ids))
            self.assertEqual(invocations, TRIALS * len(POPULATION.pilot_ids) * PILOT_N * 3)
            self.assertTrue(report.ok, report.problems)
            self.assertTrue(report.coverage_complete, report.excluded)
            self.assertEqual(report.decision.state, "PILOT PASS", report.decision.reason)
            self.assertFalse(report.incorrect_hits)
            self.assertEqual(len(report.pilot_evidence.controls), 4)
            self.assertTrue(all(control.ok for control in report.pilot_evidence.controls))


if __name__ == "__main__":
    unittest.main()
