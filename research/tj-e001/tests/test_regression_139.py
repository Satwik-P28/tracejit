"""Revision 1.3.26: seal coverage, artifact binding and direct repeats.

Each assertion fails on the previous head (3d86fc7), so the gap is demonstrated
rather than asserted:

* the seal registered ``harness/evidence.py`` and ``harness/reporting.py``, but
  the artifact set that the grant and the bundle verifier enforce did not name
  them, so a run produced by an edited evidence writer or reporting module was
  still accepted as the reviewed implementation;
* the registered controlled-contract reference procedure is
  ``audited-direct-repeat-v1`` with two independent direct executions per
  transition, and the producer ran one while the verifier asked for one.
"""

import copy
import json
import pathlib
import sys
import unittest

STUDY_ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(STUDY_ROOT))
sys.path.insert(0, str(STUDY_ROOT / "corpus"))

import seal  # noqa: E402
from harness import contract_reference  # noqa: E402
from harness import grant as grants  # noqa: E402
from harness.verifier import _verify_contract_reference  # noqa: E402
from tests import helpers as H  # noqa: E402
from tests.test_regression_135 import _contract_item  # noqa: E402

CONTROLLED = ("allocator-entropy-v1", "compiler-runtime-v1")


class TestRegression139(unittest.TestCase):
    def test_the_seal_covers_the_evidence_and_reporting_modules(self):
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        for key in ("evidence_sha256", "reporting_sha256"):
            self.assertIn(key, protocol["hashes"])
        for key, relative in seal.ARTIFACTS.items():
            target = STUDY_ROOT / relative
            actual = (seal.tree_digest(target) if target.is_dir()
                      else seal.sha256_file(target))
            self.assertEqual(actual, protocol["hashes"][key],
                             "%s does not match its sealed digest" % key)

    def test_the_artifact_binding_covers_every_sealed_module(self):
        """The grant and the bundle verifier bind the same modules as the seal."""
        bound = set(grants.ARTIFACT_FILES.values())
        missing = sorted(relative for relative in seal.ARTIFACTS.values()
                         if relative.endswith(".py")
                         and (relative.startswith("harness/")
                              or relative.startswith("corpus/"))
                         and relative not in bound)
        self.assertEqual(missing, [],
                         "reviewed-artifact binding omits %s" % ", ".join(missing))
        for name, relative in grants.ARTIFACT_FILES.items():
            self.assertTrue((STUDY_ROOT / relative).is_file(),
                            "bound artifact %s is missing" % name)

    def test_the_reference_requires_the_registered_direct_repeat(self):
        item = _contract_item()
        problems = []
        _verify_contract_reference(item, "allocator-entropy-v1", problems, None)
        self.assertEqual(problems, [])

        missing = copy.deepcopy(item)
        for check in missing["checks"].values():
            check["evidence"].pop("reference_repeat", None)
            check["evidence"].pop("reference_repeats", None)
        problems = []
        _verify_contract_reference(missing, "allocator-entropy-v1", problems, None)
        self.assertTrue(
            any("repeated direct reference" in problem for problem in problems),
            problems)

        disagreeing = copy.deepcopy(item)
        other = H.observation(stdout=b"another output\n")
        for check in disagreeing["checks"].values():
            repeat = check["evidence"]["reference_repeat"][0]
            repeat["observation"] = other
            repeat["observation_manifest"] = H.manifest_of(other)
        problems = []
        _verify_contract_reference(disagreeing, "allocator-entropy-v1",
                                   problems, None)
        self.assertTrue(
            any("repeat 2 disagrees with the first direct reference" in problem
                for problem in problems), problems)

        reused = copy.deepcopy(item)
        for check in reused["checks"].values():
            check["evidence"]["reference_repeat"][0]["reused"] = True
        problems = []
        _verify_contract_reference(reused, "allocator-entropy-v1", problems, None)
        self.assertTrue(
            any("claims reuse" in problem for problem in problems), problems)

    def test_the_registered_repeat_count_is_the_implemented_one(self):
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        block = protocol["implementation"]["fresh_reference"]
        for contract in CONTROLLED:
            self.assertEqual(block[contract]["procedure"],
                             "audited-direct-repeat-v1")
            self.assertEqual(block[contract]["repeats"], 2)
            self.assertEqual(block[contract]["repeats"],
                             contract_reference.REPEATS)
        self.assertEqual(contract_reference._registered_repeats(), 2)


if __name__ == "__main__":
    unittest.main()
