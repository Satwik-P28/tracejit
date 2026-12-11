"""The production identity model, checked against fixed BLAKE3 vectors.

The vectors are reference BLAKE3 digests. They pin the algorithm, the chunk
boundary, the tree reduction and the root-flag handling, so the harness cannot
silently substitute another hash function or a different serialization.
"""

import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import production_identity as identity  # noqa: E402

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


class TestBlake3(unittest.TestCase):
    def test_reference_vectors(self):
        for data, expected in VECTORS:
            self.assertEqual(identity.blake3_hex(data), expected,
                             "BLAKE3 of %d bytes" % len(data))

    def test_streaming_matches_one_shot(self):
        data = bytes(range(256)) * 16
        digest = identity._Hasher()
        for index in range(0, len(data), 777):
            digest.update(data[index:index + 777])
        self.assertEqual(digest.hexdigest(), VECTORS[-1][1])


class TestRuntimeIdentity(unittest.TestCase):
    def test_collected_identity_is_the_production_object(self):
        value = identity.collect_runtime_identity()
        self.assertEqual(identity.runtime_identity_problems(value), [])
        self.assertEqual(list(value), list(identity.RUNTIME_IDENTITY_FIELDS))

    def test_serialization_is_compact_declaration_order(self):
        value = identity.collect_runtime_identity()
        payload = identity.runtime_identity_bytes(value)
        decoded = json.loads(payload)
        self.assertEqual(list(decoded), list(identity.RUNTIME_IDENTITY_FIELDS))
        self.assertNotIn(b", ", payload)
        self.assertEqual(identity.runtime_identity_digest(value),
                         identity.blake3_hex(payload))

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


if __name__ == "__main__":
    unittest.main()
