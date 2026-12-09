"""Authenticated grant tests for revision 1.3.2 (E001-B8.2, E001-B8.3).

A grant is issued outside the study tree, authenticated with a detached HMAC
signature, and bound to the reviewed artifacts, the exact ordered schedule and
the permitted scope. No experiment is run and no workload is executed.
"""

import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.grant import (  # noqa: E402
    ClearanceError,
    GRANT_KEYS,
    canonical_payload,
    grant_payload,
    load_grant,
    reviewed_artifacts,
    schedule_sha256,
    sign_payload,
    signed_grant,
)
from tests.helpers import POPULATION  # noqa: E402

ENVIRONMENT = "f" * 64
BINARY = "a" * 64
KEY = b"an-independent-reviewer-key-for-tests"
KEY_ID = "test-reviewer-2026-12"
KEY_ENV = {"TJ_E001_GRANT_KEY": KEY.decode(), "TJ_E001_GRANT_KEY_ID": KEY_ID}


class TestGrantAuthentication(unittest.TestCase):
    def setUp(self):
        self.artifacts = reviewed_artifacts()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = pathlib.Path(self.tmp.name)
        self.env = patch.dict(os.environ, KEY_ENV, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, payload, name="grant.json"):
        path = self.directory / name
        path.write_text(json.dumps(payload))
        return path

    def payload(self, **overrides):
        payload = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=ENVIRONMENT,
            binary_sha256=BINARY, test_mode=True, key_id=KEY_ID)
        payload.update(overrides)
        return payload

    def signed(self, payload=None, **overrides):
        body = payload if payload is not None else self.payload(**overrides)
        return signed_grant(body)

    def load(self, path):
        return load_grant(path, kind="pilot", population=POPULATION,
                          artifacts=self.artifacts,
                          environment_fingerprint=ENVIRONMENT,
                          binary_sha256=BINARY)

    def test_authenticated_test_mode_grant_loads(self):
        grant = self.load(self.write(self.signed()))
        self.assertTrue(grant.test_mode)
        self.assertEqual(set(grant.workload_ids), set(POPULATION.pilot_ids))
        self.assertEqual(grant.workload_order, POPULATION.scope_ids("pilot"))
        self.assertEqual(grant.repetitions, (5,))
        self.assertEqual(grant.repetition_order, (5,))
        self.assertEqual(grant.trials, 10)
        self.assertEqual(grant.key_id, KEY_ID)
        self.assertEqual(grant.schedule_sha256,
                         schedule_sha256(grant.workload_order, grant.repetition_order))

    def test_one_character_signature_change_is_refused(self):
        payload = self.signed()
        signature = payload["signature"]
        payload["signature"] = ("0" if signature[0] != "0" else "1") + signature[1:]
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_signing_key_is_refused(self):
        payload = self.payload()
        payload["signature"] = sign_payload(payload, b"another-key")
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_key_id_is_refused(self):
        payload = self.payload(key_id="another-reviewer")
        payload["signature"] = sign_payload(payload, KEY)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_missing_signing_key_is_refused(self):
        path = self.write(self.signed())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TJ_E001_GRANT_KEY", None)
            with self.assertRaises(ClearanceError):
                self.load(path)

    def test_missing_key_id_is_refused(self):
        path = self.write(self.signed())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TJ_E001_GRANT_KEY_ID", None)
            with self.assertRaises(ClearanceError):
                self.load(path)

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


class TestGrantBinding(unittest.TestCase):
    def setUp(self):
        self.artifacts = reviewed_artifacts()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.directory = pathlib.Path(self.tmp.name)
        self.env = patch.dict(os.environ, KEY_ENV, clear=False)
        self.env.start()
        self.addCleanup(self.env.stop)

    def write(self, payload):
        path = self.directory / "grant.json"
        path.write_text(json.dumps(payload))
        return path

    def load(self, path):
        return load_grant(path, kind="pilot", population=POPULATION,
                          artifacts=self.artifacts,
                          environment_fingerprint=ENVIRONMENT,
                          binary_sha256=BINARY)

    def payload(self, **overrides):
        body = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=ENVIRONMENT,
            binary_sha256=BINARY, test_mode=True, key_id=KEY_ID)
        body.update(overrides)
        return body

    def signed(self, **overrides):
        return signed_grant(self.payload(**overrides))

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
            self.load(self.write(self.signed(workload_ids=list(POPULATION.pilot_ids[:-1])
                                             + ["E001-002"])))

    def test_wrong_repetition_set_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(repetitions=[5, 10])))

    def test_wrong_trial_count_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(trials=5)))

    def test_short_token_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(token="deadbeef")))

    def test_reordered_workload_order_without_a_new_digest_is_refused(self):
        payload = self.signed()
        order = list(payload["workload_order"])
        order[0], order[1] = order[1], order[0]
        payload["workload_order"] = order
        payload["signature"] = sign_payload(
            {key: value for key, value in payload.items() if key != "signature"}, KEY)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_reordered_schedule_with_matching_digest_loads(self):
        order = list(POPULATION.scope_ids("pilot"))
        order[0], order[1] = order[1], order[0]
        payload = self.signed(workload_order=order,
                              schedule_sha256=schedule_sha256(order, (5,)))
        grant = self.load(self.write(payload))
        self.assertEqual(grant.workload_order, tuple(order))
        self.assertEqual(grant.schedule_sha256,
                         schedule_sha256(order, (5,)))

    def test_reordered_repetition_order_is_bound(self):
        payload = self.signed(repetition_order=[5])
        payload["repetition_order"] = [10]
        payload["signature"] = sign_payload(
            {key: value for key, value in payload.items() if key != "signature"}, KEY)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_grant_inside_the_study_tree_is_refused(self):
        import harness.grant as grant_module
        target = pathlib.Path(grant_module.STUDY_ROOT) / "tests" / "_issued-grant.json"
        target.write_text(json.dumps(signed_grant(self.payload())))
        self.addCleanup(target.unlink)
        with self.assertRaises(ClearanceError):
            self.load(target)

    def test_production_grant_is_refused_for_a_dirty_worktree(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(test_mode=False, worktree_clean=False)))

    def test_production_grant_is_refused_when_the_study_worktree_is_dirty(self):
        payload = self.signed(test_mode=False)
        if not self.artifacts["worktree_clean"]:
            with self.assertRaises(ClearanceError):
                self.load(self.write(payload))
            return
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.signed(test_mode=False, worktree_clean=False)))

    def test_pilot_grant_cannot_cover_extension_or_other_n(self):
        grant = self.load(self.write(self.signed()))
        with self.assertRaises(ClearanceError):
            grant.covers("E001-002", 5)
        with self.assertRaises(ClearanceError):
            grant.covers(POPULATION.pilot_ids[0], 100)

    def test_canonical_payload_is_stable_and_excludes_the_signature(self):
        payload = self.payload()
        body = canonical_payload(dict(payload, signature="0" * 64))
        self.assertEqual(body, canonical_payload(payload))
        self.assertNotIn(b"signature", body)


if __name__ == "__main__":
    unittest.main()
