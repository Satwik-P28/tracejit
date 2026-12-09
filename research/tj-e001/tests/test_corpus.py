"""Corpus tests: authoring, read-only preflight and static mapping.

These tests materialise small generated fixtures only. They never execute a
registered workload or a preparation compiler recipe.
"""

import copy
import hashlib
import json
import os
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

    def test_frozen_map_preflight_passes(self):
        self.assertEqual(validate.command_map_preflight(), [])

    def test_command_map_covers_every_specification(self):
        population = validate.load_population()
        command_map = json.loads(validate.DEFAULT_MAP.read_text())
        self.assertEqual(set(command_map["commands"]), {s["id"] for s in population["specs"]})
        self.assertEqual(command_map["revision"], "1.3.1")


class TestManifestVerification(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        declared = {"shape": "source_tree", "params": {"seed": 7, "files": 2}}
        entries = generators.with_parent_dirs(generators.compute_entries(declared))
        self.manifest = {"shapes": {"fixture": {"root": "shape-fixture", "files": entries}}}
        generators.build("source_tree", declared["params"], self.root / "shape-fixture")

    def tearDown(self):
        self.tmp.cleanup()

    def problems(self):
        return prepare.verify(self.root, self.manifest)

    def test_unchanged_inputs_pass(self):
        self.assertEqual(self.problems(), [])

    def test_changed_fixture_contents_fail(self):
        target = self.root / "shape-fixture" / "stamp.txt"
        target.write_bytes(b"changed\n")
        self.assertTrue(any("sha256" in problem for problem in self.problems()))

    def test_changed_mode_with_unchanged_bytes_fails(self):
        target = self.root / "shape-fixture" / "stamp.txt"
        before = target.read_bytes()
        os.chmod(target, 0o600)
        self.assertEqual(target.read_bytes(), before)
        self.assertTrue(any("mode" in problem for problem in self.problems()))

    def test_changed_mtime_fails(self):
        target = self.root / "shape-fixture" / "stamp.txt"
        os.utime(target, ns=(generators.FIXED_MTIME_NS + 1, generators.FIXED_MTIME_NS + 1))
        self.assertTrue(any("mtime_ns" in problem for problem in self.problems()))

    def test_changed_symlink_target_fails(self):
        target = self.root / "shape-fixture" / "src-tree" / "link"
        self.assertTrue(target.is_symlink())
        target.unlink()
        os.symlink("dir01/file0001.c", target)
        self.assertTrue(any("symlink target" in problem for problem in self.problems()))

    def test_missing_input_fails(self):
        (self.root / "shape-fixture" / "stamp.txt").unlink()
        self.assertTrue(any("missing" in problem for problem in self.problems()))

    def test_extra_file_fails(self):
        (self.root / "shape-fixture" / "extra.txt").write_bytes(b"extra")
        self.assertTrue(any("unexpected input" in problem for problem in self.problems()))

    def test_unexpected_configuration_root_fails(self):
        (self.root / "unregistered-shape").mkdir()
        problems = self.problems()
        self.assertTrue(any("unexpected input configuration root" in problem
                            for problem in problems))

    def test_incomplete_registered_metadata_is_an_authoring_error(self):
        manifest = copy.deepcopy(self.manifest)
        manifest["shapes"]["fixture"]["files"][0].pop("mode")
        problems = prepare.verify(self.root, manifest)
        self.assertTrue(any("registered metadata is incomplete" in problem
                            for problem in problems))


class TestAuthoringAndPreflightSeparation(unittest.TestCase):
    def test_committed_manifest_is_reproducible_from_the_generators(self):
        population = prepare.load_population()
        computed = prepare.expected_manifest(population)
        committed = json.loads(prepare.DEFAULT_MANIFEST.read_text())
        self.assertEqual(computed, committed)

    def test_committed_manifest_registers_complete_metadata(self):
        manifest = json.loads(prepare.DEFAULT_MANIFEST.read_text())
        for record in manifest["shapes"].values():
            for entry in record["files"]:
                self.assertIsNotNone(entry.get("mode"))
                self.assertIsNotNone(entry.get("uid"))
                self.assertIsNotNone(entry.get("gid"))
                self.assertIsNotNone(entry.get("mtime_ns"))
                if entry["kind"] == "symlink":
                    self.assertIn("target", entry)

    def test_preflight_takes_no_manifest_argument_and_never_writes(self):
        manifest_before = prepare.DEFAULT_MANIFEST.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            problems = prepare.preflight(pathlib.Path(tmp))
            self.assertTrue(problems)
            with self.assertRaises(SystemExit):
                prepare.main(["preflight", "--root", tmp,
                              "--manifest", str(prepare.DEFAULT_MANIFEST)])
            with self.assertRaises(SystemExit):
                prepare.main(["verify", "--root", tmp])
        self.assertEqual(prepare.DEFAULT_MANIFEST.read_bytes(), manifest_before)

    def test_author_requires_an_explicit_output_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(SystemExit):
                prepare.main(["author", "--root", tmp])
            with self.assertRaises(SystemExit):
                prepare.main(["prepare", "--root", tmp])

    def test_preflight_rejects_missing_configuration_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            problems = prepare.preflight(pathlib.Path(tmp))
            self.assertTrue(any("missing input configuration root" in problem
                                for problem in problems))


class TestProtocolHashes(unittest.TestCase):
    def test_every_recorded_hash_matches_its_artifact(self):
        protocol = json.loads((STUDY_ROOT / "protocol.json").read_text())
        import seal
        for key, relative in seal.ARTIFACTS.items():
            target = STUDY_ROOT / relative
            if target.is_dir():
                actual = seal.tree_digest(target)
            else:
                actual = seal.sha256_file(target)
            self.assertEqual(protocol["hashes"][key], actual, key)


class TestFrozenMetadata(unittest.TestCase):
    def test_population_is_revision_1_3_1(self):
        population = json.loads((STUDY_ROOT / "population.json").read_text())
        self.assertEqual(population["revision"], "1.3.1")
        self.assertEqual(len(population["specs"]), 200)
        self.assertEqual(len(population["pilot"]["ids"]), 20)

    def test_committed_manifest_counts_are_exact(self):
        manifest = json.loads(prepare.DEFAULT_MANIFEST.read_text())
        self.assertEqual(len(manifest["shapes"]), 76)
        self.assertEqual(manifest["file_count"], 2854)
        self.assertEqual(manifest["symlink_count"], 5)
        self.assertEqual(manifest["dir_count"], 189)
        self.assertEqual(manifest["filesystem_entry_count"], 3048)
        self.assertEqual(manifest["entry_count"], 2854)
        self.assertEqual(manifest["total_bytes"], 39_415_338)
        self.assertEqual(manifest["format_version"], 3)
        self.assertEqual(manifest["revision"], "1.3.1")

    def test_derived_manifest_records_hashes_metadata_and_toolchain(self):
        derived = json.loads(prepare.DERIVED_MANIFEST.read_text())
        self.assertEqual(set(derived["fixtures"]),
                         {"main.o", "util.o", "util-pic.o", "app", "libutil.a", "libutil.so"})
        for record in derived["fixtures"].values():
            self.assertEqual(len(record["sha256"]), 64)
            self.assertGreater(record["bytes"], 0)
            self.assertTrue(record["provenance"])
            self.assertIsNotNone(record["uid"])
            self.assertIsNotNone(record["gid"])
            self.assertIsNotNone(record["mtime_ns"])
        self.assertEqual(derived["revision"], "1.3.1")
        self.assertTrue(derived["toolchain"]["tools"]["gcc"])

    def test_pinned_artifact_hash_and_metadata_are_registered(self):
        pinned = json.loads(prepare.PINNED_MANIFEST.read_text())
        record = pinned["artifacts"]["zlib-1.3.1.tar.gz"]
        self.assertEqual(record["sha256"],
                         "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23")
        self.assertIn("source_flat", pinned["layouts"])
        for entry in pinned["layouts"]["source_flat"]["files"]:
            self.assertIsNotNone(entry.get("mode"))
            self.assertIsNotNone(entry.get("mtime_ns"))


if __name__ == "__main__":
    unittest.main()
