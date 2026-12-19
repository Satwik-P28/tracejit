"""Corpus tests: authoring, read-only preflight and static mapping.

These tests materialise small generated fixtures only. They never execute a
registered workload or a preparation compiler recipe.
"""

import copy
import hashlib
import json
import os
import pathlib
import shutil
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
        self.assertEqual(command_map["revision"], "1.3.3")


class TestFrozenArgv(unittest.TestCase):
    def test_output_producing_form_uses_an_explicit_shell(self):
        shell, argv = validate.freeze_argv("sed 's/a/b/g' lines.txt > output.txt")
        self.assertTrue(shell)
        self.assertEqual(argv, ["sh", "-c", "sed 's/a/b/g' lines.txt > output.txt"])

    def test_a_direct_command_has_no_shell_wrapper(self):
        shell, argv = validate.freeze_argv("sed -n '1,5000p' lines.txt")
        self.assertFalse(shell)
        self.assertEqual(argv, ["sed", "-n", "1,5000p", "lines.txt"])

    def test_quoted_literal_arguments_do_not_request_a_shell(self):
        cases = (
            ("sed -E 's/([0-9]+)/[\\1]/g' lines.txt",
             ["sed", "-E", "s/([0-9]+)/[\\1]/g", "lines.txt"]),
            ("awk '{s+=$1} END {print s}' numbers.txt",
             ["awk", "{s+=$1} END {print s}", "numbers.txt"]),
            ("jq 'map(select(.active)) | length' rows.json",
             ["jq", "map(select(.active)) | length", "rows.json"]),
            ("find src-tree -name '*.c' -newer stamp.txt",
             ["find", "src-tree", "-name", "*.c", "-newer", "stamp.txt"]),
            ("find src-tree -type f -exec chmod 0644 {} +",
             ["find", "src-tree", "-type", "f", "-exec", "chmod", "0644",
              "{}", "+"]),
        )
        for command, expected in cases:
            shell, argv = validate.freeze_argv(command)
            self.assertFalse(shell, command)
            self.assertEqual(argv, expected, command)

    def test_an_actual_unquoted_operator_still_requests_a_shell(self):
        command = "gzip -c blob.bin | gzip -dc > roundtrip.bin"
        shell, argv = validate.freeze_argv(command)
        self.assertTrue(shell)
        self.assertEqual(argv, ["sh", "-c", command])

    def test_expansion_is_active_only_outside_single_quotes(self):
        self.assertFalse(validate.freeze_argv("awk '{print $1}' f.txt")[0])
        self.assertTrue(validate.freeze_argv("echo $HOME")[0])
        self.assertTrue(validate.freeze_argv('echo "$HOME"')[0])
        self.assertFalse(validate.freeze_argv('echo "a > b"')[0])

    def test_explicit_sh_c_is_frozen_without_doubling_the_wrapper(self):
        command = 'sh -c "mkdir -p out && ln -s ../data/real.txt out/alias.txt"'
        shell, argv = validate.freeze_argv(command)
        self.assertTrue(shell)
        self.assertEqual(argv[0:2], ["sh", "-c"])
        self.assertNotIn("sh -c", argv[2])

    def test_every_entry_freezes_argv_and_shell(self):
        command_map = json.loads(validate.DEFAULT_MAP.read_text())
        self.assertEqual(len(command_map["commands"]), 200)
        for spec_id, entry in command_map["commands"].items():
            self.assertIsInstance(entry["shell"], bool, spec_id)
            self.assertIsInstance(entry["argv"], list, spec_id)
            self.assertTrue(entry["argv"], spec_id)
            self.assertTrue(all(isinstance(token, str) for token in entry["argv"]), spec_id)

    def test_tampered_argv_or_shell_flag_fails_validation(self):
        population = validate.load_population()
        base = json.loads(validate.DEFAULT_MAP.read_text())
        for field, value in (("argv", ["sh", "-c", "true"]), ("shell", None)):
            command_map = copy.deepcopy(base)
            spec_id = "E001-001"
            command_map["commands"][spec_id][field] = (
                not command_map["commands"][spec_id][field] if field == "shell" else value)
            problems = validate.validate(
                population, validate.load_manifest(), validate.load_derived(),
                validate.load_pinned(), command_map)
            self.assertTrue(problems, field)


class TestDerivedRebuildRequirement(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.source = pathlib.Path(cls.tmp.name) / "derived"
        prepare.build_derived(cls.source)
        cls.derived = json.loads(prepare.DERIVED_MANIFEST.read_text())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.tmpdir = tempfile.TemporaryDirectory()
        self.build = pathlib.Path(self.tmpdir.name) / "derived"
        shutil.copytree(self.source, self.build)

    def tearDown(self):
        self.tmpdir.cleanup()

    def problems(self):
        return prepare._preflight_derived(self.build, self.derived)

    def test_rebuilt_fixtures_and_log_pass(self):
        self.assertEqual(self.problems(), [])

    def test_absent_build_directory_fails(self):
        problems = prepare._preflight_derived(self.build / "absent", self.derived)
        self.assertTrue(any("build directory is missing" in problem for problem in problems))

    def test_missing_rebuilt_fixture_fails(self):
        (self.build / "main.o").unlink()
        self.assertTrue(any("rebuilt derived fixture is missing" in problem
                            for problem in self.problems()))

    def test_changed_rebuilt_hash_fails(self):
        target = self.build / "main.o"
        target.write_bytes(target.read_bytes() + b"x")
        self.assertTrue(any("registered hash" in problem for problem in self.problems()))

    def test_changed_rebuilt_mode_fails(self):
        target = self.build / "app"
        os.chmod(target, 0o600)
        self.assertTrue(any("mode does not match" in problem for problem in self.problems()))

    def test_changed_rebuilt_mtime_fails(self):
        target = self.build / "main.o"
        now = target.stat().st_mtime_ns
        os.utime(target, ns=(now + 1, now + 1))
        self.assertTrue(any("mtime does not match" in problem for problem in self.problems()))

    def test_missing_build_log_fails(self):
        (self.build / prepare.BUILD_LOG).unlink()
        self.assertTrue(any("build log is missing" in problem for problem in self.problems()))

    def test_incomplete_build_log_fails(self):
        path = self.build / prepare.BUILD_LOG
        log = json.loads(path.read_text())
        log["status"] = "pending"
        path.write_text(json.dumps(log))
        self.assertTrue(any("status is not complete" in problem for problem in self.problems()))

    def test_log_from_another_toolchain_fails(self):
        path = self.build / prepare.BUILD_LOG
        log = json.loads(path.read_text())
        log["toolchain"] = {"environment": {}, "tools": {}}
        path.write_text(json.dumps(log))
        self.assertTrue(any("toolchain" in problem for problem in self.problems()))

    def test_preflight_without_a_build_directory_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            problems = prepare.preflight(pathlib.Path(tmp))
            self.assertTrue(any("derived build directory is required" in problem
                                for problem in problems))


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
            problems = prepare.preflight(pathlib.Path(tmp), pathlib.Path(tmp))
            self.assertTrue(problems)
            with self.assertRaises(SystemExit):
                prepare.main(["preflight", "--root", tmp, "--derived-build", tmp,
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
            problems = prepare.preflight(pathlib.Path(tmp), pathlib.Path(tmp))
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
    def test_population_is_revision_1_3_2(self):
        population = json.loads((STUDY_ROOT / "population.json").read_text())
        self.assertEqual(population["revision"], "1.3.2")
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
        self.assertEqual(manifest["revision"], "1.3.2")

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
        self.assertEqual(derived["revision"], "1.3.2")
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
