"""The production identity model, checked against independent fixtures.

Revision 1.3.16 (R15-B1, R15-B2) removes the two self-referential tests that
compared the Python serializer with its own digest function:

* ``tests/data/blake3-differential.json`` holds digests produced by the official
  BLAKE3 Python bindings 1.0.12 for 29 sizes (see its ``reference`` block for
  the generation command, input construction and streaming pattern). The test
  recomputes every one with the harness implementation.
* the runtime-identity fixture below is the literal compact JSON that
  ``serde_json::to_vec(RuntimeIdentity)`` writes for that value, in declaration
  order, with the tagged ``stdin`` object in its declaration order. Its digest
  was computed by the same reference library from those literal bytes.
"""

import json
import pathlib
import socket
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import production_identity as identity  # noqa: E402

DATA = pathlib.Path(__file__).resolve().parent / "data" / "blake3-differential.json"

VECTORS = (
    (b"", "af1349b9f5f9a1a6a0404dea36dcc9499bcb25c9adc112b7cc9a93cae41f3262"),
    (b"abc", "6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"),
    (bytes(range(256)) * 4,
     "882179b8dbccd285cda241d968cfcccb3156c5edac2fa3761bb6eda7ff8cb172"),
    (bytes(range(256)) * 4 + b"x",
     "9ac472df294bef505a27d1e0cc876d6a7ed6d90cafa30da5c05215643e550a01"),
    (bytes(range(256)) * 16,
     "0b3dda6fbfe01c93d79388632f66c5c1fa7813828ca8f62ef86304ee31036897"),
)

# serde_json::to_vec of the RuntimeIdentity below. The stdin content digest is
# BLAKE3 of b"abc"; the outer digest was produced by blake3 1.0.12 from exactly
# these bytes.
RUNTIME_IDENTITY_JSON = (
    b'{"os":"Linux","architecture":"x86_64","kernel_release":"6.1.0",'
    b'"kernel_version":"#1 SMP","hostname":"host","domain_name":"example.org",'
    b'"uid":1000,"euid":1000,"gid":1000,"egid":1000,"stack_limit_soft":8388608,'
    b'"stack_limit_hard":18446744073709551615,"nofile_limit_soft":1024,'
    b'"nofile_limit_hard":4096,"as_limit_soft":18446744073709551615,'
    b'"as_limit_hard":18446744073709551615,"rss_limit_soft":18446744073709551615,'
    b'"rss_limit_hard":18446744073709551615,"stdin":{"kind":"content","length":3,'
    b'"digest":"6437b3ac38465133ffb63b75273a8db548c558465d79db03fd359c6cd5bd9d85"}}'
)
RUNTIME_IDENTITY_DIGEST = (
    "ee441251a59eefe94ee0d701706af1c6ca337f876abbd6d1b7d6a48004dc217e")

FIXED_IDENTITY = {
    "os": "Linux", "architecture": "x86_64", "kernel_release": "6.1.0",
    "kernel_version": "#1 SMP", "hostname": "host", "domain_name": "example.org",
    "uid": 1000, "euid": 1000, "gid": 1000, "egid": 1000,
    "stack_limit_soft": 8388608,
    "stack_limit_hard": 18446744073709551615,
    "nofile_limit_soft": 1024, "nofile_limit_hard": 4096,
    "as_limit_soft": 18446744073709551615,
    "as_limit_hard": 18446744073709551615,
    "rss_limit_soft": 18446744073709551615,
    "rss_limit_hard": 18446744073709551615,
    "stdin": {"kind": "content", "length": 3,
              "digest": VECTORS[1][1]},
}


def _payload(size):
    return bytes(((index * 31 + 7) & 0xFF) for index in range(size))


class TestBlake3(unittest.TestCase):
    def test_reference_vectors(self):
        for data, expected in VECTORS:
            self.assertEqual(identity.blake3_hex(data), expected,
                             "BLAKE3 of %d bytes" % len(data))

    def test_independent_differential_transcript(self):
        """R15-B1: 29 sizes from the reference library, one-shot and streamed."""
        transcript = json.loads(DATA.read_text())
        self.assertEqual(transcript["reference"]["library"],
                         "blake3 (official Python bindings)")
        self.assertEqual(len(transcript["cases"]), 29)
        for case in transcript["cases"]:
            data = _payload(case["size"])
            self.assertEqual(identity.blake3_hex(data), case["one_shot"],
                             "one-shot %d bytes" % case["size"])
            hasher = identity._Hasher()
            offset = 0
            for take in case["stream_updates"]:
                chunk = data[offset:offset + take]
                hasher.update(chunk)
                offset += len(chunk)
            self.assertEqual(offset, len(data))
            self.assertEqual(hasher.hexdigest(), case["streamed"],
                             "streamed %d bytes" % case["size"])

    def test_finalization_is_not_destructive(self):
        """R15-B1: repeated finalization matches the reference hasher."""
        data = _payload(4096)
        hasher = identity._Hasher()
        hasher.update(data)
        first = hasher.digest()
        self.assertEqual(hasher.digest(), first)
        self.assertEqual(hasher.hexdigest(), first.hex())
        hasher.update(data)
        self.assertEqual(hasher.digest(), identity.blake3(data + data))


class TestRuntimeIdentity(unittest.TestCase):
    def test_collected_identity_is_the_production_object(self):
        value = identity.collect_runtime_identity()
        self.assertEqual(identity.runtime_identity_problems(value), [])
        self.assertEqual(list(value), list(identity.RUNTIME_IDENTITY_FIELDS))

    def test_serialization_matches_the_rust_bytes(self):
        """R15-B1: byte-for-byte against the pinned serde_json form."""
        self.assertEqual(identity.runtime_identity_bytes(FIXED_IDENTITY),
                         RUNTIME_IDENTITY_JSON)
        self.assertEqual(identity.runtime_identity_digest(FIXED_IDENTITY),
                         RUNTIME_IDENTITY_DIGEST)

    def test_nested_stdin_order_is_canonical(self):
        """R15-B1: the nested enum is rebuilt, not copied in insertion order."""
        reordered = dict(FIXED_IDENTITY)
        reordered["stdin"] = {"digest": FIXED_IDENTITY["stdin"]["digest"],
                              "length": 3, "kind": "content"}
        self.assertEqual(identity.runtime_identity_bytes(reordered),
                         RUNTIME_IDENTITY_JSON)
        self.assertEqual(identity.runtime_identity_digest(reordered),
                         RUNTIME_IDENTITY_DIGEST)

    def test_integer_widths_are_enforced(self):
        """R15-B1: credentials are u32 and limits and lengths are u64."""
        for name, bad in (("uid", 1 << 32), ("euid", -1), ("gid", True),
                          ("stack_limit_hard", 1 << 64)):
            candidate = json.loads(json.dumps(FIXED_IDENTITY))
            candidate[name] = bad
            self.assertTrue(identity.runtime_identity_problems(candidate), name)
            self.assertIsNone(identity.runtime_identity_digest(candidate), name)
        candidate = json.loads(json.dumps(FIXED_IDENTITY))
        candidate["stdin"]["length"] = 1 << 64
        self.assertTrue(identity.runtime_identity_problems(candidate))
        candidate = json.loads(json.dumps(FIXED_IDENTITY))
        candidate["uid"] = (1 << 32) - 1
        candidate["stdin"]["length"] = (1 << 64) - 1
        self.assertEqual(identity.runtime_identity_problems(candidate), [])

    def test_a_host_fingerprint_is_not_a_runtime_identity(self):
        host = {"kernel": "6.0", "machine": "x86_64", "cpu_count": 8}
        self.assertIsNone(identity.runtime_identity_digest(host))
        self.assertTrue(identity.runtime_identity_problems(host))

    def test_stdin_enum_forms_are_validated(self):
        value = identity.collect_runtime_identity()
        for stdin, valid in (({"kind": "empty"}, True),
                             ({"kind": "content", "length": 1,
                               "digest": "0" * 64}, True),
                             ({"kind": "unfingerprintable", "reason": "pipe"}, True),
                             ({"kind": "content", "length": 1}, False),
                             ({"kind": "sha256"}, False)):
            candidate = dict(value)
            candidate["stdin"] = stdin
            self.assertEqual(identity.runtime_identity_problems(candidate) == [],
                             valid, stdin)


class TestStdinIdentity(unittest.TestCase):
    def test_a_non_regular_source_carries_the_production_reason(self):
        """R15-B1: the reason names the link target and the full mode."""
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        link = "/proc/self/fd/%d" % left.fileno()
        value = identity._stdin_identity(link)
        self.assertEqual(value["kind"], "unfingerprintable")
        import os
        import stat
        info = os.stat(link)
        self.assertTrue(stat.S_ISSOCK(info.st_mode))
        expected = ("standard input is not a regular file, so its bytes cannot be "
                    "read without consuming them (%s mode %s)"
                    % (os.readlink(link), format(info.st_mode, "#o")))
        self.assertEqual(value["reason"], expected)

    def test_an_uninspectable_source_is_an_error(self):
        """R15-B1: production errors instead of inventing a marker."""
        with self.assertRaises(identity.IdentityError) as raised:
            identity._stdin_identity("/nonexistent/tj-e001-stdin")
        self.assertIn("could not inspect stdin", str(raised.exception))


class TestTargetExecutable(unittest.TestCase):
    def test_evidence_reconstructs_the_artifact(self):
        evidence = identity.target_executable(("sed",),
                                              {"PATH": "/bin:/usr/bin"})
        self.assertEqual(evidence["algorithm"], "blake3")
        issues = []
        digest = identity.target_executable_problems(evidence, ("sed",), issues)
        self.assertEqual(issues, [])
        self.assertEqual(digest, evidence["digest"])
        self.assertEqual(identity.blake3_file(evidence["path"]),
                         (evidence["digest"], evidence["length"]))

    def test_a_sha256_digest_is_not_the_production_identity(self):
        evidence = identity.target_executable(("sed",), {"PATH": "/bin:/usr/bin"})
        evidence = dict(evidence, algorithm="sha256")
        issues = []
        self.assertIsNone(
            identity.target_executable_problems(evidence, ("sed",), issues))
        self.assertTrue(any("BLAKE3" in item for item in issues))

    def test_a_substituted_artifact_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            path = pathlib.Path(directory) / "command"
            path.write_bytes(b"original\n")
            evidence = identity.target_executable((str(path),), {})
            path.write_bytes(b"changed\n")
            issues = []
            identity.target_executable_problems(evidence, (str(path),), issues)
            self.assertTrue(any("does not reconstruct the artifact" in item
                                for item in issues))

    def test_unresolvable_command_is_an_error(self):
        with self.assertRaises(identity.IdentityError):
            identity.target_executable(("no-such-command-tj-e001",),
                                       {"PATH": "/nonexistent"})


class TestResolver(unittest.TestCase):
    """R15-B2: the pinned ``resolve_executable`` semantics, off-cwd."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = pathlib.Path(self.temporary.name)
        self.execution = self.root / "execution"
        self.execution.mkdir()
        (self.execution / "tools").mkdir()
        self.verifier_cwd = self.root / "verifier"
        self.verifier_cwd.mkdir()

    def test_explicit_dot_command_uses_the_execution_cwd(self):
        program = self.execution / "command"
        program.write_bytes(b"execution\n")
        decoy = self.root / "decoy"
        decoy.mkdir()
        (decoy / "command").write_bytes(b"decoy\n")
        resolved = identity.resolve_executable(
            "./command", self.execution, {"PATH": str(decoy)})
        self.assertEqual(resolved, program.resolve())

    def test_a_relative_path_entry_uses_the_execution_cwd(self):
        program = self.execution / "tools" / "command"
        program.write_bytes(b"relative\n")
        resolved = identity.resolve_executable(
            "command", self.execution, {"PATH": "tools:/nonexistent"})
        self.assertEqual(resolved, program.resolve())

    def test_an_empty_path_entry_uses_the_execution_cwd(self):
        program = self.execution / "command"
        program.write_bytes(b"empty-entry\n")
        resolved = identity.resolve_executable("command", self.execution,
                                               {"PATH": ""})
        self.assertEqual(resolved, program.resolve())

    def test_a_missing_path_refuses(self):
        (self.execution / "command").write_bytes(b"x\n")
        self.assertIsNone(identity.resolve_executable("command", self.execution, {}))

    def test_plain_strings_are_not_the_production_wire_form(self):
        """R15-B2: the explanation is decoded from the serde OsString form."""
        target = identity.target_executable(("sed",), {"PATH": "/bin"})
        wire = {"argv": [identity.encode_os_string("sed")],
                "cwd": "/tmp",
                "environment": identity.encode_os_environment({"PATH": "/bin"})}
        issues = []
        self.assertEqual(identity.target_resolution_problems(target, wire, issues),
                         target["path"])
        self.assertEqual(issues, [])
        plain = {"argv": ["sed"], "cwd": "/tmp",
                 "environment": [["PATH", "/bin"]]}
        issues = []
        self.assertIsNone(identity.target_resolution_problems(target, plain, issues))
        self.assertTrue(any("wire form" in item for item in issues), issues)


if __name__ == "__main__":
    unittest.main()
