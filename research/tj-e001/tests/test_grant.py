"""Grant binding tests for revision 1.3.1 (E001-B8).

A grant is issued outside the study tree and bound to the reviewed artifacts,
the permitted scope, the repetition set and the trial count. No experiment is
run and no workload is executed.
"""

import json
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

from harness.grant import (  # noqa: E402
    ClearanceError,
    grant_payload,
    load_grant,
    reviewed_artifacts,
)
from tests.helpers import POPULATION  # noqa: E402

ENVIRONMENT = "f" * 64
BINARY = "a" * 64


class TestGrantBinding(unittest.TestCase):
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
        payload = grant_payload(
            token="1" * 64, kind="pilot", population=POPULATION,
            artifacts=self.artifacts, environment_fingerprint=ENVIRONMENT,
            binary_sha256=BINARY, test_mode=True)
        payload.update(overrides)
        return payload

    def load(self, path):
        return load_grant(path, kind="pilot", population=POPULATION,
                          artifacts=self.artifacts,
                          environment_fingerprint=ENVIRONMENT,
                          binary_sha256=BINARY)

    def test_test_mode_grant_outside_the_study_tree_loads(self):
        grant = self.load(self.write(self.payload()))
        self.assertTrue(grant.test_mode)
        self.assertEqual(set(grant.workload_ids), set(POPULATION.pilot_ids))
        self.assertEqual(grant.repetitions, (5,))
        self.assertEqual(grant.trials, 10)

    def test_changed_artifact_digest_is_refused(self):
        payload = self.payload()
        payload["artifacts"]["runner"] = "0" * 64
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_revision_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.payload(revision="1.2.0")))

    def test_extension_workload_is_refused(self):
        payload = self.payload()
        payload["workload_ids"] = list(payload["workload_ids"][:-1]) + ["E001-002"]
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_wrong_repetition_set_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.payload(repetitions=[5, 10])))

    def test_wrong_trial_count_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.payload(trials=5)))

    def test_short_token_is_refused(self):
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.payload(token="deadbeef")))

    def test_grant_inside_the_study_tree_is_refused(self):
        import harness.grant as grant_module
        target = pathlib.Path(grant_module.STUDY_ROOT) / "tests" / "_issued-grant.json"
        target.write_text(json.dumps(self.payload()))
        self.addCleanup(target.unlink)
        with self.assertRaises(ClearanceError):
            self.load(target)

    def test_production_grant_is_refused_for_a_dirty_worktree(self):
        payload = self.payload(test_mode=False, worktree_clean=False)
        with self.assertRaises(ClearanceError):
            self.load(self.write(payload))

    def test_production_grant_is_refused_when_the_study_worktree_is_dirty(self):
        payload = self.payload(test_mode=False)
        if not self.artifacts["worktree_clean"]:
            with self.assertRaises(ClearanceError):
                self.load(self.write(payload))
            return
        with self.assertRaises(ClearanceError):
            self.load(self.write(self.payload(test_mode=False,
                                             worktree_clean=False)))

    def test_pilot_grant_cannot_cover_extension_or_other_n(self):
        grant = self.load(self.write(self.payload()))
        with self.assertRaises(ClearanceError):
            grant.covers("E001-002", 5)
        with self.assertRaises(ClearanceError):
            grant.covers(POPULATION.pilot_ids[0], 100)


if __name__ == "__main__":
    unittest.main()
