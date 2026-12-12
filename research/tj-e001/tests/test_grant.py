"""Authenticated grant tests for revision 1.3.3 (E001-B8.2, E001-B8.3).

A grant is issued outside the study tree, authenticated with a detached Ed25519
signature against a pinned reviewer public key, and bound to the reviewed
artifacts, the registered seeded schedule and the permitted scope. No experiment
is run and no workload is executed.
"""

import json
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness import signature  # noqa: E402
from harness.grant import (  # noqa: E402
    ClearanceError,
    GRANT_KEYS,
    canonical_payload,
    grant_payload,
    load_grant,
    load_grant_for_test,
    reviewed_artifacts,
    schedule_sha256,
    sign_payload,
    signed_grant,
)
from harness.runner import workload_order  # noqa: E402
from tests.helpers import POPULATION  # noqa: E402

ENVIRONMENT = "f" * 64
BINARY = "a" * 64
TEST_SECRET = "9d61b19deffd5a60ba844af492ec2cc44449c5697b326919703bac031cae7f60"
TEST_PUBLIC = signature.public_key(TEST_SECRET)
OTHER_SECRET = "4ccd089b28ff96da9db6c346ec114e0f5b8a319f35aba624da8cf6ed4fb8a6fb"
KEY_ID = "test-reviewer-2026-12"


class GrantCase(unittest.TestCase):
    def setUp(self):
        self.artifacts = reviewed_artifacts()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = pathlib.Path(self.tmp.name)

    def write(self, payload, name="grant.json"):
        path = self.directory / name
        path.write_text(json.dumps(payload))
        return path

    def payload(self, **overrides):
        body = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=ENVIRONMENT,
            binary_sha256=BINARY, test_mode=True, key_id=KEY_ID)
        body.update(overrides)
        return body

    def signed(self, payload=None, **overrides):
        body = payload if payload is not None else self.payload(**overrides)
        return signed_grant(body, TEST_SECRET)

    def load(self, path):
        return load_grant_for_test(
            path, kind="pilot", population=POPULATION, artifacts=self.artifacts,
            environment_fingerprint=ENVIRONMENT, binary_sha256=BINARY,
            public_key_hex=TEST_PUBLIC)

    def load_production(self, path):
        return load_grant(path, kind="pilot", population=POPULATION,
                          artifacts=self.artifacts,
                          environment_fingerprint=ENVIRONMENT,
                          binary_sha256=BINARY)


class TestSignaturePrimitive(unittest.TestCase):
    def test_rfc_8032_test_vector_1(self):
        self.assertEqual(TEST_PUBLIC,
                         "d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a")
        expected = ("e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155"
                    "5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b")
        self.assertEqual(signature.sign(TEST_SECRET, b""), expected)
        self.assertTrue(signature.verify(TEST_PUBLIC, b"", expected))
        self.assertFalse(signature.verify(TEST_PUBLIC, b"x", expected))
        self.assertFalse(signature.verify(TEST_PUBLIC, b"", "0" * 128))

    def test_identity_public_key_and_small_order_r_are_refused(self):
        identity = "01" + "00" * 31
        self.assertEqual(len(identity), 64)
        # R is the identity point and s is zero. The equation alone must not
        # admit this malformed signature.
        forged = identity + "00" * 32
        self.assertEqual(len(forged), 128)
        self.assertFalse(signature.verify(identity, b"", forged))
        self.assertFalse(signature.verify(TEST_PUBLIC, b"", forged))


class TestGrantAuthentication(GrantCase):
    def test_authenticated_test_mode_grant_loads(self):
        grant = self.load(self.write(self.signed()))
        self.assertTrue(grant.test_mode)
        self.assertEqual(set(grant.workload_ids), set(POPULATION.pilot_ids))
        self.assertEqual(grant.workload_order,
                         workload_order(POPULATION.scope_ids("pilot")))
        self.assertEqual(grant.repetitions, (5,))
        self.assertEqual(grant.repetition_order, (5,))
        self.assertEqual(grant.trials, 10)
        self.assertEqual(grant.key_id, KEY_ID)
        self.assertEqual(grant.binary_sha256, BINARY)
        self.assertEqual(grant.environment_fingerprint, ENVIRONMENT)
        self.assertEqual(grant.schedule_sha256,
                         schedule_sha256(grant.workload_order, grant.repetition_order))

    def test_one_character_signature_change_is_refused(self):
        payload = self.signed()
        detached = payload["signature"]
        payload["signature"] = ("0" if detached[0] != "0" else "1") + detached[1:]
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_signing_key_is_refused(self):
        payload = self.payload()
        payload["signature"] = sign_payload(payload, OTHER_SECRET)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_key_id_is_refused(self):
        payload = self.signed(key_id="another-reviewer")
        with patch("harness.grant.load_verification_key",
                   return_value={"key_id": KEY_ID, "public_key": TEST_PUBLIC}):
            with self.assertRaises(ClearanceError):
                self.load_production(self.write(payload))

    def test_missing_signature_is_refused(self):
        payload = self.signed()
        payload.pop("signature")
        self.assertEqual(set(payload), set(GRANT_KEYS) - {"signature"})
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_signature_covers_the_entire_payload(self):
        payload = self.signed()
        payload["environment_fingerprint"] = "9" * 64
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_production_loader_refuses_while_the_reviewer_key_is_unpinned(self):
        path = self.write(self.signed())
        with self.assertRaises(ClearanceError):
            self.load_production(path)

    def test_pinned_approved_key_authenticates_a_grant(self):
        path = self.write(self.signed())
        with patch("harness.grant.load_verification_key",
                   return_value={"key_id": KEY_ID, "public_key": TEST_PUBLIC}):
            grant = self.load_production(path)
        self.assertTrue(grant.test_mode)
        self.assertEqual(grant.key_id, KEY_ID)


class TestGrantBinding(GrantCase):
    def test_changed_artifact_digest_is_refused(self):
        payload = self.signed()
        payload["artifacts"]["runner"] = "0" * 64
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_revision_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(revision="1.2.0")))

    def test_extension_workload_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(
                workload_ids=list(POPULATION.pilot_ids[:-1]) + ["E001-002"])))

    def test_nonempty_guard_profile_subset_is_refused(self):
        order = list(workload_order(POPULATION.scope_ids("pilot")))
        guard = [order[0]]
        payload = self.signed(
            guard_profile_ids=guard,
            schedule_sha256=schedule_sha256(order, (5,), guard))
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_repetition_set_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(repetitions=[5, 10])))

    def test_wrong_trial_count_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(trials=5)))

    def test_short_token_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(token="deadbeef")))

    def test_correctly_signed_out_of_order_workload_schedule_is_refused(self):
        order = list(workload_order(POPULATION.scope_ids("pilot")))
        order[0], order[1] = order[1], order[0]
        payload = self.signed(workload_order=order,
                              schedule_sha256=schedule_sha256(order, (5,)))
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_correctly_signed_wrong_repetition_order_is_refused(self):
        payload = self.signed(repetition_order=[5])
        payload["repetition_order"] = [10]
        payload["signature"] = sign_payload(payload, TEST_SECRET)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_reordered_workload_order_without_a_new_digest_is_refused(self):
        payload = self.signed()
        order = list(payload["workload_order"])
        order[0], order[1] = order[1], order[0]
        payload["workload_order"] = order
        payload["signature"] = sign_payload(payload, TEST_SECRET)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_grant_inside_the_study_tree_is_refused(self):
        import harness.grant as grant_module
        target = pathlib.Path(grant_module.STUDY_ROOT) / "tests" / "_issued-grant.json"
        target.write_text(json.dumps(self.signed()))
        self.addCleanup(target.unlink)
        with self.assertRaises(ClearanceError):
            self.load(target)

    def test_production_grant_is_refused_for_a_dirty_worktree(self):
        payload = self.signed(test_mode=False, worktree_clean=False)
        with patch("harness.grant.load_verification_key",
                   return_value={"key_id": KEY_ID, "public_key": TEST_PUBLIC}):
            with self.assertRaises(ClearanceError):
                self.load_production(self.write(payload))

    def test_test_loader_refuses_a_production_grant(self):
        payload = self.signed(test_mode=False)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_pilot_grant_cannot_cover_extension_or_other_n(self):
        grant = self.load(self.write(self.signed()))
        with self.assertRaises(ClearanceError):
            grant.covers("E001-002", 5)
        with self.assertRaises(ClearanceError):
            grant.covers(POPULATION.pilot_ids[0], 100)

    def test_canonical_payload_is_stable_and_excludes_the_signature(self):
        payload = self.payload()
        body = canonical_payload(dict(payload, signature="0" * 128))
        self.assertEqual(body, canonical_payload(payload))
        self.assertNotIn("signature", json.loads(body))


if __name__ == "__main__":
    unittest.main()
