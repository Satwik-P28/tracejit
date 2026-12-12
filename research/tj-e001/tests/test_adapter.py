"""Adapter, frozen-argument and persistent-evidence tests for revision 1.3.2.

No production binary and no registered economic workload is executed. The
adapter tests only build argument vectors and compare frozen data.
"""

import pathlib
import sys
import tempfile
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))

from harness import adapter  # noqa: E402
from harness.adapter import build_argv, native_argv  # noqa: E402


def identity_inputs(cwd, env):
    return adapter.identity_inputs(cwd, env)
from harness.experiment import EvidenceWriter, HostStability  # noqa: E402
from harness.registry import load_population  # noqa: E402
from harness.runner import HostUnstable  # noqa: E402

POPULATION = load_population()


def shell_spec():
    for spec_id in POPULATION.ids:
        if POPULATION.command_shell(spec_id):
            return spec_id
    raise AssertionError("the population has no shell-interpreted command")


def direct_spec():
    for spec_id in POPULATION.ids:
        if not POPULATION.command_shell(spec_id):
            return spec_id
    raise AssertionError("the population has no direct command")


class TestFrozenArguments(unittest.TestCase):
    def test_direct_command_has_no_shell_wrapper(self):
        spec_id = direct_spec()
        tokens = POPULATION.command_argv(spec_id)
        self.assertFalse(POPULATION.command_shell(spec_id))
        self.assertNotEqual(tokens[:2], ["sh", "-c"])
        self.assertTrue(tokens)
        self.assertEqual(native_argv(tokens), list(tokens))

    def test_shell_command_has_an_explicit_shell_and_preserves_redirection(self):
        spec_id = shell_spec()
        tokens = POPULATION.command_argv(spec_id)
        self.assertTrue(POPULATION.command_shell(spec_id))
        self.assertEqual(tokens[:2], ["sh", "-c"])
        self.assertEqual(len(tokens), 3)
        command = next(item["command"] for item in POPULATION.data["specs"]
                       if item["id"] == spec_id)
        if command.startswith("sh -c"):
            import shlex
            self.assertEqual(tokens[2], shlex.split(command, posix=True)[2])
        else:
            self.assertEqual(tokens[2], command)
        self.assertIn(">", tokens[2]) if ">" in command else None

    def test_adapter_argument_vector_for_the_native_contract(self):
        tokens = POPULATION.command_argv(direct_spec())
        argv = build_argv("/bin/tracejit", tokens, "native")
        self.assertEqual(argv[:6],
                         ["/bin/tracejit", "run", "--json", "--admission", "always", "--"])
        self.assertEqual(argv[6:], list(tokens))
        self.assertNotIn("--contract", argv)

    def test_adapter_argument_vector_supplies_the_registered_contract(self):
        tokens = POPULATION.command_argv(direct_spec())
        argv = build_argv("/bin/tracejit", tokens, "compiler-runtime-v1")
        self.assertIn("--contract", argv)
        index = argv.index("--contract")
        self.assertEqual(argv[index + 1], "compiler-runtime-v1")
        self.assertEqual(argv[-len(tokens):], list(tokens))

    def test_unregistered_contract_is_refused(self):
        tokens = POPULATION.command_argv(direct_spec())
        with self.assertRaises(adapter.AdapterError):
            build_argv("/bin/tracejit", tokens, "made-up-contract")


class TestIdentityInputs(unittest.TestCase):
    def test_identity_inputs_are_absolute_and_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            first = identity_inputs(tmp, {"PATH": "/bin", "LC_ALL": "C"})
            second = identity_inputs(tmp, {"PATH": "/bin", "LC_ALL": "C"})
            self.assertEqual(first, second)
            self.assertEqual(first["cwd"], str(pathlib.Path(tmp).resolve()))
            self.assertEqual(first["environment"]["LC_ALL"], "C")

    def test_changed_directory_changes_identity(self):
        with tempfile.TemporaryDirectory() as one, tempfile.TemporaryDirectory() as two:
            self.assertNotEqual(identity_inputs(one, {"PATH": "/bin"})["cwd"],
                                identity_inputs(two, {"PATH": "/bin"})["cwd"])


class TestAdmissionScope(unittest.TestCase):
    def test_admission_policy_is_registered_and_labelled(self):
        import json
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        block = protocol["implementation"]["admission_policy"]
        self.assertEqual(block["policy"], "always")
        self.assertTrue(block["default_policy"])
        self.assertFalse(block["default_tracejit_performance"])
        self.assertIn("note", block)


class TestEvidenceWriter(unittest.TestCase):
    def test_header_is_written_once_and_never_overwritten(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = EvidenceWriter(tmp, header={"grant": "g", "commit": "c"})
            header = (pathlib.Path(tmp) / "run-header.json").read_text()
            writer.trial(_StubRecord(0))
            writer.trial(_StubRecord(1))
            self.assertEqual((pathlib.Path(tmp) / "run-header.json").read_text(), header)
            status = (pathlib.Path(tmp) / "run.json").read_text()
            self.assertIn("trials", status)
            self.assertNotIn('"grant"', status)
            writer.close()

    def test_raw_attempts_and_abort_are_retained(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = EvidenceWriter(tmp, header={"grant": "g"})
            writer.raw({"workload_id": "E001-001", "arm": "tracejit", "index": 0,
                        "retry": 0, "reason": "malformed report", "digest": "a" * 64})
            writer.abort("boom")
            self.assertTrue((pathlib.Path(tmp) / "raw-attempts.jsonl").is_file())
            text = (pathlib.Path(tmp) / "raw-attempts.jsonl").read_text()
            self.assertIn("malformed report", text)
            self.assertIn("abort", (pathlib.Path(tmp) / "run.json").read_text())
            writer.close()

    def test_host_stability_retains_every_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            stability = HostStability(pathlib.Path(tmp))
            stability.start()
            for _ in range(2):
                try:
                    stability.check()
                except HostUnstable:
                    # A tiny probe can drift on a loaded host. The probe result is
                    # still recorded, and the sequence must remain complete.
                    pass
            payload = stability.to_dict()
            timings = payload.get("probe_ns", payload.get("timings_ns"))
            self.assertIsInstance(timings, list)
            self.assertGreaterEqual(len(timings), 3)
            self.assertEqual(payload["samples"], len(timings))


class _StubRecord:
    def __init__(self, index):
        self.index = index

    def to_dict(self):
        return {"schema": 2, "trial": self.index}


if __name__ == "__main__":
    unittest.main()
