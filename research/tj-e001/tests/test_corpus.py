"""Corpus tests: manifest creation, verification and static mapping.

These tests materialise small generated inputs only. They never execute a
registered workload or a preparation compiler recipe.
"""

import copy
import json
import pathlib
import sys
import tempfile
import unittest

HERE = pathlib.Path(__file__).resolve()
STUDY_ROOT = HERE.parents[1]
sys.path.insert(0, str(STUDY_ROOT / "corpus"))
sys.path.insert(0, str(STUDY_ROOT))

import generators  # noqa: E402
import prepare  # noqa: E402
import validate  # noqa: E402


class TestStaticMapping(unittest.TestCase):
    def test_every_command_mapping_is_valid(self):
        population = validate.load_population()
        problems = validate.validate(
            population, validate.load_manifest(), validate.load_derived(),
            validate.load_pinned(), json.loads(validate.DEFAULT_MAP.read_text()))
        self.assertEqual(problems, [])

    def test_command_map_covers_every_specification(self):
        population = validate.load_population()
        command_map = json.loads(validate.DEFAULT_MAP.read_text())
        self.assertEqual(set(command_map["commands"]), {s["id"] for s in population["specs"]})


class TestManifestVerification(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        declared = {"shape": "text_lines", "params": {"seed": 7, "lines": 20, "width": 4}}
        entries = generators.with_parent_dirs(generators.compute_entries(declared))
        self.manifest = {"shapes": {"fixture": {"root": "shape-fixture", "files": entries}}}
        generators.build("text_lines", declared["params"], self.root / "shape-fixture")

    def tearDown(self):
        self.tmp.cleanup()

    def test_unchanged_inputs_pass(self):
        self.assertEqual(prepare.verify(self.root, self.manifest), [])

    def test_changed_fixture_contents_fail(self):
        target = self.root / "shape-fixture" / "lines.txt"
        target.write_bytes(target.read_bytes() + b"tampered\n")
        problems = prepare.verify(self.root, self.manifest)
        self.assertTrue(any("sha256" in problem for problem in problems))

    def test_missing_input_fails(self):
        (self.root / "shape-fixture" / "lines.txt").unlink()
        problems = prepare.verify(self.root, self.manifest)
        self.assertTrue(any("missing" in problem for problem in problems))

    def test_constrained_manifest_does_not_verify_extra_files(self):
        (self.root / "shape-fixture" / "extra.txt").write_bytes(b"extra")
        problems = prepare.verify(self.root, self.manifest)
        self.assertTrue(any("unexpected" in problem for problem in problems))


class TestProtocolHashes(unittest.TestCase):
    def test_every_recorded_hash_matches_its_artifact(self):
        import hashlib
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        sys.path.insert(0, str(STUDY_ROOT / "corpus"))
        import seal
        for key, relative in seal.ARTIFACTS.items():
            target = STUDY_ROOT / relative
            if target.is_dir():
                actual = seal.tree_digest(target)
            else:
                actual = seal.sha256_file(target)
            self.assertEqual(protocol["hashes"][key], actual, key)


class TestFrozenMetadata(unittest.TestCase):
    def test_population_is_revision_1_3_0(self):
        population = json.loads((STUDY_ROOT / "population.json").read_text())
        self.assertEqual(population["revision"], "1.3.0")
        self.assertEqual(len(population["specs"]), 200)

    def test_committed_manifest_is_complete(self):
        manifest = validate.load_manifest()
        self.assertGreater(manifest["entry_count"], 900)
        self.assertGreater(manifest["total_bytes"], 30_000_000)
        self.assertIn("derived_manifest_sha256", manifest)
        self.assertIn("pinned_manifest_sha256", manifest)

    def test_derived_manifest_records_hashes_and_toolchain(self):
        derived = validate.load_derived()
        self.assertEqual(set(derived["fixtures"]),
                         {"main.o", "util.o", "util-pic.o", "app", "libutil.a", "libutil.so"})
        for record in derived["fixtures"].values():
            self.assertEqual(len(record["sha256"]), 64)
            self.assertGreater(record["bytes"], 0)
            self.assertTrue(record["provenance"])
        self.assertTrue(derived["toolchain"]["tools"]["gcc"])

    def test_pinned_artifact_hash_is_registered(self):
        pinned = validate.load_pinned()
        record = pinned["artifacts"]["zlib-1.3.1.tar.gz"]
        self.assertEqual(record["sha256"],
                         "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23")
        self.assertIn("source_flat", pinned["layouts"])

    def test_manifest_verification_never_writes_the_expected_manifest(self):
        manifest = validate.load_manifest()
        before = copy.deepcopy(manifest)
        self.assertEqual(prepare.verify(pathlib.Path("/nonexistent-tj-e001"), manifest) != [], True)
        self.assertEqual(before, manifest)


if __name__ == "__main__":
    unittest.main()
