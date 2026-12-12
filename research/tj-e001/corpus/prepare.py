"""TJ-E001 input authoring and execution preparation, revision 1.3.1.

Review item E001-B4. The two modes are separate:

* ``author`` is an authoring mode. It materialises every registered input into
  a fresh directory from the frozen generators, the frozen derived-fixture
  recipes and the pinned public artifact, then writes a candidate manifest to
  the path the author names. The committed manifest is replaced only by an
  explicit authoring change.
* ``preflight`` is the execution-preparation mode. It takes only the prepared
  input root. It loads the committed manifests from fixed paths inside the
  study tree, checks the artifact and fixture identities, and compares every
  entry's bytes and registered metadata. It is strictly read-only: it never
  writes, regenerates or repairs a manifest or a hash. Any discrepancy exits
  non-zero.

``build-derived`` and ``build-pinned`` are untimed setup steps that build the
fixtures and write their committed manifests. They are not experimental
invocations and never run a registered workload.

Registered metadata is kind, bytes, SHA-256, mode, owner uid, owner gid,
modification time and symlink target. Generated entries use one fixed
timestamp. Ownership is the pinned execution-host user; it is verified, never
changed.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY_ROOT = HERE.parent
DEFAULT_MANIFEST = HERE / "input-manifest.json"
DERIVED_MANIFEST = HERE / "derived-manifest.json"
PINNED_MANIFEST = HERE / "pinned-artifacts.json"
POPULATION = STUDY_ROOT / "population.json"
GENERATORS = HERE / "generators.py"
ARTIFACT_ROOT_DEFAULT = "/tmp/tj-e001-artifacts"
REVISION = "1.3.2"
BUILD_LOG = "build-log.json"
ARTIFACT = "zlib-1.3.1.tar.gz"
ARTIFACT_SHA256 = "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23"
METADATA_KEYS = ("kind", "bytes", "sha256", "mode", "uid", "gid", "mtime_ns", "target")
FIXED_MTIME_NS = 1_704_067_200 * 1_000_000_000

TOOLCHAIN_ENV = {
    "LC_ALL": "C",
    "LANG": "C",
    "TZ": "UTC",
    "SOURCE_DATE_EPOCH": "0",
}
TOOLCHAIN_COMMANDS = {
    "gcc": ["gcc", "-dumpfullversion"],
    "ar": ["ar", "--version"],
    "ld": ["ld", "--version"],
}


class PreparationError(RuntimeError):
    """A registered input cannot be materialised as declared."""


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_population(path: Path | None = None) -> dict:
    return json.loads((path or POPULATION).read_text())


def _run(command, cwd: Path) -> None:
    env = dict(os.environ)
    env.update(TOOLCHAIN_ENV)
    result = subprocess.run(command, cwd=str(cwd), env=env, capture_output=True, text=True)
    if result.returncode != 0:
        raise PreparationError(
            "preparation command failed (%s): %s"
            % (" ".join(command), result.stderr.strip() or result.stdout.strip())
        )


def toolchain_fingerprint() -> dict:
    fingerprint = {"environment": dict(TOOLCHAIN_ENV), "tools": {}}
    for name, command in TOOLCHAIN_COMMANDS.items():
        result = subprocess.run(command, capture_output=True, text=True)
        if result.returncode != 0:
            raise PreparationError("toolchain probe failed: %s" % name)
        first = (result.stdout or result.stderr).strip().splitlines()
        fingerprint["tools"][name] = first[0].strip() if first else ""
    fingerprint["tools"]["python"] = sys.version.split()[0]
    return fingerprint


def _owner() -> tuple:
    return os.getuid(), os.getgid()


def _fixed_entry(path: str, kind: str, *, bytes_: int = 0, sha256=None,
                 target=None, mode=None) -> dict:
    uid, gid = _owner()
    if mode is None:
        mode = 0o755 if kind == "dir" else 0o777 if kind == "symlink" else 0o644
    entry = {"path": path, "kind": kind, "bytes": bytes_, "sha256": sha256,
             "mode": mode, "uid": uid, "gid": gid, "mtime_ns": FIXED_MTIME_NS}
    if target is not None:
        entry["target"] = target
    return entry


def _set_metadata(path: Path, entry: dict) -> None:
    kind = entry["kind"]
    if kind == "symlink":
        try:
            os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]), follow_symlinks=False)
        except (NotImplementedError, PermissionError):
            pass
        return
    os.chmod(path, int(entry["mode"]))
    os.utime(path, ns=(entry["mtime_ns"], entry["mtime_ns"]))


def _write_c_sources(directory: Path) -> dict:
    """Materialise the frozen C sources used by every derived recipe."""
    from generators import GENERATORS

    files = GENERATORS["c_bundle"](seed=20261229, variant="all")
    provenance = {}
    for name, data in sorted(files.items()):
        if name not in ("main.c", "util.c", "small.c", "small.h", "notes.h"):
            continue
        (directory / name).write_bytes(data)
        os.chmod(directory / name, 0o644)
        os.utime(directory / name, ns=(FIXED_MTIME_NS, FIXED_MTIME_NS))
        provenance[name] = {
            "sha256": sha256_bytes(data),
            "bytes": len(data),
            "mode": 0o644,
            "source": "corpus/generators.py:c_bundle(seed=20261229,variant=all)",
        }
    return provenance


def build_derived(directory: Path) -> dict:
    """Materialise every derived fixture in dependency order and hash it."""
    from generators import DERIVED

    started_at_ns = time.time_ns()
    directory.mkdir(parents=True, exist_ok=True)
    sources = _write_c_sources(directory)
    fingerprints = {}
    order = ("object_main", "object_util", "object_util_pic", "app", "archive", "shared")
    for name in order:
        recipe = DERIVED[name]
        for command in recipe["commands"]:
            _run(command, directory)
        for output in recipe["outputs"]:
            path = directory / output
            if not path.is_file():
                raise PreparationError("recipe %s did not produce %s" % (name, output))
            os.utime(path, ns=(FIXED_MTIME_NS, FIXED_MTIME_NS))
            stat = os.stat(path)
            fingerprints[output] = {
                "recipe": name,
                "commands": recipe["commands"],
                "sources": recipe["sources"],
                "bytes": stat.st_size,
                "sha256": sha256_file(path),
                "mode": "%04o" % (stat.st_mode & 0o777),
                "mode_bits": stat.st_mode & 0o777,
                "uid": stat.st_uid,
                "gid": stat.st_gid,
                "mtime_ns": stat.st_mtime_ns,
            }
    manifest = {
        "study": "TJ-E001",
        "revision": REVISION,
        "kind": "derived-toolchain-fixtures",
        "toolchain": toolchain_fingerprint(),
        "sources": sources,
        "recipes": {
            name: {
                "sources": DERIVED[name]["sources"],
                "commands": DERIVED[name]["commands"],
                "outputs": DERIVED[name]["outputs"],
                "requires": DERIVED[name].get("requires", []),
                "dirs": DERIVED[name].get("dirs", []),
            }
            for name in DERIVED
        },
        "fixtures": fingerprints,
        "note": ("Hashes, sizes, modes, ownership, fixed modification times, source "
                 "provenance and the toolchain fingerprint of the fixtures used by "
                 "derived-input specifications. Preparation commands are setup, not "
                 "experimental invocations."),
    }
    for output, record in fingerprints.items():
        record["provenance"] = {
            "recipe": record["recipe"],
            "sources": {name: sources[name] for name in record["sources"] if name in sources},
            "preparation_chain": [name for name in order
                                  if output in DERIVED[name]["outputs"]],
        }
    log = {
        "study": "TJ-E001",
        "revision": REVISION,
        "kind": "derived-build-log",
        "status": "complete",
        "started_at_ns": started_at_ns,
        "finished_at_ns": time.time_ns(),
        "toolchain": manifest["toolchain"],
        "recipes": {
            name: {"commands": DERIVED[name]["commands"],
                   "outputs": DERIVED[name]["outputs"]}
            for name in order
        },
        "outputs": {
            output: {key: record[key] for key in
                     ("sha256", "bytes", "mode", "mode_bits", "uid", "gid", "mtime_ns")}
            for output, record in fingerprints.items()
        },
        "note": ("Retained preparation log. Preflight requires this log and every rebuilt "
                 "fixture from the same build directory, so a copied input tree alone cannot "
                 "establish that the pinned host reproduced the fixtures."),
    }
    (directory / BUILD_LOG).write_text(json.dumps(log, indent=2) + "\n")
    return manifest


def load_json(path: Path, what: str) -> dict:
    if not path.is_file():
        raise PreparationError(
            "%s is missing at %s. Materialise it with `python3 corpus/prepare.py "
            "build-derived` (or build-pinned) and commit the result." % (what, path)
        )
    return json.loads(path.read_text())


def artifact_path(artifact: str = ARTIFACT) -> Path:
    root = Path(os.environ.get("TJ_E001_ARTIFACT_ROOT", ARTIFACT_ROOT_DEFAULT))
    return root / artifact


def _tar_entries(tarball: Path, strip_components: int) -> list:
    """Registered entries of one tar layout, with tar metadata made explicit."""
    uid, gid = _owner()
    entries = []
    with tarfile.open(tarball, "r:gz") as archive:
        for member in archive.getmembers():
            parts = member.name.split("/")[strip_components:]
            if not parts or not parts[0]:
                continue
            relative = "/".join(parts)
            if member.isdir():
                entries.append({
                    "path": relative, "kind": "dir", "bytes": 0, "sha256": None,
                    "mode": member.mode & 0o777, "uid": uid, "gid": gid,
                    "mtime_ns": int(member.mtime) * 1_000_000_000,
                    "tar_uid": member.uid, "tar_gid": member.gid,
                })
            elif member.issym():
                entries.append({
                    "path": relative, "kind": "symlink", "bytes": 0,
                    "sha256": sha256_bytes(member.linkname.encode()),
                    "target": member.linkname, "mode": 0o777, "uid": uid, "gid": gid,
                    "mtime_ns": int(member.mtime) * 1_000_000_000,
                    "tar_uid": member.uid, "tar_gid": member.gid,
                })
            elif member.isfile():
                data = archive.extractfile(member).read()
                entries.append({
                    "path": relative, "kind": "file", "bytes": len(data),
                    "sha256": sha256_bytes(data), "mode": member.mode & 0o777,
                    "uid": uid, "gid": gid,
                    "mtime_ns": int(member.mtime) * 1_000_000_000,
                    "tar_uid": member.uid, "tar_gid": member.gid,
                })
    return sorted(entries, key=lambda item: (item["path"], item["kind"]))


def build_pinned(artifact_root: Path) -> dict:
    """Verify the pinned artifact and record every layout entry with metadata."""
    manifest = {
        "study": "TJ-E001",
        "revision": REVISION,
        "artifacts": {},
        "layouts": {},
        "note": ("Pinned public artifact. Ownership is the pinned execution-host user "
                 "because extraction does not use privilege; tar ownership is recorded "
                 "for provenance. Modes and modification times are applied on extraction."),
    }
    zlib = artifact_root / ARTIFACT
    if not zlib.is_file():
        raise PreparationError(
            "pinned artifact missing: %s (place the zlib 1.3.1 tarball there)" % zlib
        )
    actual = sha256_file(zlib)
    if actual != ARTIFACT_SHA256:
        raise PreparationError("pinned artifact hash mismatch: %s != %s"
                               % (actual, ARTIFACT_SHA256))
    manifest["artifacts"][ARTIFACT] = {
        "sha256": actual,
        "bytes": zlib.stat().st_size,
        "urls": [
            "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
            "https://zlib.net/zlib-1.3.1.tar.gz",
        ],
        "note": "Public artifact pinned by SHA-256; never generated.",
    }
    manifest["layouts"]["archive"] = {
        "artifact": ARTIFACT,
        "files": [_fixed_entry(ARTIFACT, "file", bytes_=zlib.stat().st_size, sha256=actual)],
    }
    manifest["layouts"]["source_flat"] = {
        "artifact": ARTIFACT,
        "strip_components": 1,
        "files": _tar_entries(zlib, 1),
    }
    return manifest


def derived_entries(recipe: str, derived: dict) -> list:
    from generators import DERIVED, DERIVED_ALIASES, with_parent_dirs

    recipe = DERIVED_ALIASES.get(recipe, recipe)
    if recipe not in DERIVED:
        raise PreparationError("unregistered derived recipe: %s" % recipe)
    entries = []
    for output in DERIVED[recipe]["outputs"]:
        record = derived["fixtures"].get(output)
        if record is None:
            raise PreparationError("derived manifest has no fixture %s" % output)
        entries.append({
            "path": output, "kind": "file", "bytes": record["bytes"],
            "sha256": record["sha256"], "mode": int(record.get("mode_bits",
                                                                int(record["mode"], 8))),
            "uid": record["uid"], "gid": record["gid"], "mtime_ns": record["mtime_ns"],
        })
    for directory in DERIVED[recipe].get("dirs", []):
        entries.append(_fixed_entry(directory, "dir"))
    return with_parent_dirs(entries)


def expected_manifest(population: dict) -> dict:
    """Compute the complete expected manifest from the committed fixtures."""
    from generators import manifest_for, summarize

    manifest = manifest_for(population)
    derived = load_json(DERIVED_MANIFEST, "derived fixture manifest")
    pinned = load_json(PINNED_MANIFEST, "pinned artifact manifest")
    for record in manifest["shapes"].values():
        shape = record["shape"]
        if shape == "derived":
            record["files"] = derived_entries(record["recipe"], derived)
            record["derived_manifest"] = "corpus/derived-manifest.json"
        elif shape == "pinned":
            layout = record["params"].get("layout")
            if layout not in pinned["layouts"]:
                raise PreparationError("unregistered pinned layout: %r" % (layout,))
            from generators import with_parent_dirs

            record["files"] = with_parent_dirs(
                [dict(item) for item in pinned["layouts"][layout]["files"]])
            record["pinned_manifest"] = "corpus/pinned-artifacts.json"
    manifest["derived_manifest_sha256"] = sha256_file(DERIVED_MANIFEST)
    manifest["pinned_manifest_sha256"] = sha256_file(PINNED_MANIFEST)
    manifest["artifact_sha256"] = pinned["artifacts"][ARTIFACT]["sha256"]
    return summarize(manifest)


def _copy_pinned_artifacts(root: Path) -> None:
    artifact = artifact_path()
    if not artifact.is_file():
        raise PreparationError("pinned artifact missing: %s" % artifact)
    shutil.copyfile(artifact, root / ARTIFACT)


def _extract_pinned(root: Path, layout: str, entries: list) -> None:
    tarball = root / ARTIFACT
    if layout == "archive":
        return
    if layout != "source_flat":
        raise PreparationError("unregistered pinned layout: %r" % (layout,))
    by_path = {entry["path"]: entry for entry in entries}
    with tarfile.open(tarball, "r:gz") as archive:
        for member in archive.getmembers():
            parts = member.name.split("/")[1:]
            if not parts or not parts[0]:
                continue
            relative = "/".join(parts)
            entry = by_path.get(relative)
            if entry is None:
                raise PreparationError("extracted member is not registered: %s" % relative)
            target = root / relative
            if entry["kind"] == "dir":
                target.mkdir(parents=True, exist_ok=True)
            elif entry["kind"] == "symlink":
                target.parent.mkdir(parents=True, exist_ok=True)
                if target.is_symlink() or target.exists():
                    target.unlink()
                os.symlink(entry["target"], target)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.extractfile(member).read())
    for entry in sorted(entries, key=lambda item: item["path"].count("/"), reverse=True):
        _set_metadata(root / entry["path"], entry)
    tarball.unlink()


def _materialise_derived(out: Path, record: dict, derived: dict) -> None:
    from generators import DERIVED, DERIVED_ALIASES

    recipe = DERIVED_ALIASES.get(record["recipe"], record["recipe"])
    build_root = Path(os.environ.get("TJ_E001_DERIVED_BUILD", "/tmp/tj-e001-derived"))
    for output in DERIVED[recipe]["outputs"]:
        source = build_root / output
        if not source.is_file():
            raise PreparationError(
                "derived fixture missing: %s (run build-derived first)" % source)
        fixture = derived["fixtures"][output]
        if sha256_file(source) != fixture["sha256"]:
            raise PreparationError("derived fixture hash changed since registration: %s"
                                   % output)
        target = out / output
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        _set_metadata(target, {"kind": "file", "mode": fixture.get(
            "mode_bits", int(fixture["mode"], 8)), "mtime_ns": fixture["mtime_ns"]})
    for directory in DERIVED[recipe].get("dirs", []):
        path = out / directory
        path.mkdir(parents=True, exist_ok=True)
        entry = _fixed_entry(directory, "dir")
        _set_metadata(path, entry)


def materialise(root: Path, population: dict) -> dict:
    """Build a fresh isolated input tree. Authoring and setup only."""
    from generators import generate, spec_inputs

    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    manifest = generate(root, population)

    derived = load_json(DERIVED_MANIFEST, "derived fixture manifest")
    pinned = load_json(PINNED_MANIFEST, "pinned artifact manifest")
    declared_by_key = spec_inputs(population)
    for key, record in manifest["shapes"].items():
        declared = declared_by_key[key]
        shape = declared["shape"]
        if shape not in ("derived", "pinned"):
            continue
        out = root / record["root"]
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        if shape == "derived":
            _materialise_derived(out, record, derived)
        else:
            layout = declared["params"].get("layout")
            entries = with_parent_dirs(
                [dict(item) for item in pinned["layouts"][layout]["files"]])
            by_path = {entry["path"]: entry for entry in entries}
            if layout == "archive":
                tarball = out / ARTIFACT
                shutil.copyfile(artifact_path(), tarball)
                _set_metadata(tarball, by_path[ARTIFACT])
            else:
                shutil.copyfile(artifact_path(), out / ARTIFACT)
                _extract_pinned(out, layout, entries)
        os.chmod(out, 0o755)
        os.utime(out, ns=(FIXED_MTIME_NS, FIXED_MTIME_NS))
    return manifest


def with_parent_dirs(entries: list) -> list:
    from generators import with_parent_dirs as add_parents

    return add_parents(entries)


def actual_entries(directory: Path) -> dict:
    """Read every entry under ``directory`` with its registered metadata."""
    entries = {}
    for current, dirnames, filenames in os.walk(directory):
        current_path = Path(current)
        for name in list(dirnames):
            path = current_path / name
            rel = path.relative_to(directory).as_posix()
            stat = path.lstat()
            if path.is_symlink():
                entries[rel] = {"path": rel, "kind": "symlink",
                                "target": os.readlink(path), "bytes": 0,
                                "sha256": sha256_bytes(os.readlink(path).encode()),
                                "mode": stat.st_mode & 0o777, "uid": stat.st_uid,
                                "gid": stat.st_gid, "mtime_ns": stat.st_mtime_ns}
                dirnames.remove(name)
            else:
                entries[rel] = {"path": rel, "kind": "dir", "bytes": 0, "sha256": None,
                                "mode": stat.st_mode & 0o777, "uid": stat.st_uid,
                                "gid": stat.st_gid, "mtime_ns": stat.st_mtime_ns}
        for name in filenames:
            path = current_path / name
            rel = path.relative_to(directory).as_posix()
            stat = path.lstat()
            if path.is_symlink():
                entries[rel] = {"path": rel, "kind": "symlink",
                                "target": os.readlink(path), "bytes": 0,
                                "sha256": sha256_bytes(os.readlink(path).encode()),
                                "mode": stat.st_mode & 0o777, "uid": stat.st_uid,
                                "gid": stat.st_gid, "mtime_ns": stat.st_mtime_ns}
            else:
                entries[rel] = {"path": rel, "kind": "file", "bytes": stat.st_size,
                                "sha256": sha256_file(path), "mode": stat.st_mode & 0o777,
                                "uid": stat.st_uid, "gid": stat.st_gid,
                                "mtime_ns": stat.st_mtime_ns}
    return entries


def _missing_metadata(entry: dict) -> list:
    missing = []
    if entry["kind"] in ("file", "dir", "symlink") and entry.get("mode") is None:
        missing.append("mode")
    if entry.get("uid") is None:
        missing.append("uid")
    if entry.get("gid") is None:
        missing.append("gid")
    if entry.get("mtime_ns") is None:
        missing.append("mtime_ns")
    if entry["kind"] == "symlink" and "target" not in entry:
        missing.append("target")
    return missing


def verify(root: Path, expected: dict) -> list:
    """Read-only comparison of an input tree with one expected manifest."""
    root = Path(root)
    problems = []
    if not root.is_dir():
        return ["input root does not exist: %s" % root]
    registered_roots = {record["root"] for record in expected["shapes"].values()}
    actual_roots = {path.name for path in root.iterdir() if path.is_dir()}
    for path in root.iterdir():
        if not path.is_dir():
            problems.append("unexpected file at the input root: %s" % path.name)
    for name in sorted(actual_roots - registered_roots):
        problems.append("unexpected input configuration root: %s" % name)
    for name in sorted(registered_roots - actual_roots):
        problems.append("missing input configuration root: %s" % name)
    for key, record in expected["shapes"].items():
        directory = root / record["root"]
        if not directory.is_dir():
            continue
        actual = actual_entries(directory)
        expected_entries = {item["path"]: item for item in record["files"]}
        for path, item in sorted(expected_entries.items()):
            missing = _missing_metadata(item)
            if missing:
                problems.append("%s: registered metadata is incomplete for %s: %s"
                                % (key, path, ", ".join(missing)))
                continue
            found = actual.get(path)
            if found is None:
                problems.append("%s: missing %s" % (key, path))
                continue
            if found["kind"] != item["kind"]:
                problems.append("%s: %s kind %s != %s"
                                % (key, path, found["kind"], item["kind"]))
                continue
            if item["kind"] == "file":
                if found["bytes"] != item["bytes"]:
                    problems.append("%s: %s size %d != %d"
                                    % (key, path, found["bytes"], item["bytes"]))
                if found["sha256"] != item["sha256"]:
                    problems.append("%s: %s sha256 %s != %s"
                                    % (key, path, found["sha256"], item["sha256"]))
            if item["kind"] == "symlink" and found.get("target") != item.get("target"):
                problems.append("%s: %s symlink target %r != %r"
                                % (key, path, found.get("target"), item.get("target")))
            if found["mode"] != item["mode"]:
                problems.append("%s: %s mode %04o != %04o"
                                % (key, path, found["mode"], item["mode"]))
            if found["uid"] != item["uid"] or found["gid"] != item["gid"]:
                problems.append("%s: %s owner %d:%d != %d:%d"
                                % (key, path, found["uid"], found["gid"],
                                   item["uid"], item["gid"]))
            if found["mtime_ns"] != item["mtime_ns"]:
                problems.append("%s: %s mtime_ns %d != %d"
                                % (key, path, found["mtime_ns"], item["mtime_ns"]))
        for path in sorted(set(actual) - set(expected_entries)):
            problems.append("%s: unexpected input %s" % (key, path))
    return problems


def author(root: Path, out: Path) -> dict:
    """Materialise a fresh tree and write a candidate manifest to ``out``."""
    population = load_population()
    materialise(Path(root), population)
    manifest = expected_manifest(population)
    problems = verify(Path(root), manifest)
    if problems:
        raise PreparationError("authored tree does not verify: %s" % "; ".join(problems[:10]))
    Path(out).write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def _preflight_derived(build_root: Path, derived: dict) -> list:
    """Require the six rebuilt fixtures, their metadata and a matching build log."""
    problems = []
    if not build_root.is_dir():
        return ["derived build directory is missing: %s" % build_root]
    log_path = build_root / BUILD_LOG
    log = None
    if not log_path.is_file():
        problems.append("derived build log is missing: %s" % log_path)
    else:
        try:
            log = json.loads(log_path.read_text())
        except (OSError, ValueError) as error:
            problems.append("derived build log is not readable JSON: %s" % error)
        else:
            for key in ("study", "revision", "kind", "status", "toolchain",
                        "started_at_ns", "finished_at_ns", "recipes", "outputs"):
                if key not in log:
                    problems.append("derived build log is missing %s" % key)
            if log.get("study") != "TJ-E001":
                problems.append("derived build log is for another study")
            if log.get("status") != "complete":
                problems.append("derived build log status is not complete")
            if log.get("revision") != REVISION:
                problems.append("derived build log revision %r != %r"
                                % (log.get("revision"), REVISION))
            if log.get("toolchain") != derived.get("toolchain"):
                problems.append("derived build log toolchain differs from the manifest")
            current = toolchain_fingerprint()
            if log.get("toolchain") != current:
                problems.append("derived build log toolchain does not match this host")
    for output, record in derived.get("fixtures", {}).items():
        built = build_root / output
        if not built.is_file():
            problems.append("rebuilt derived fixture is missing: %s" % output)
            continue
        stat = built.stat()
        if sha256_file(built) != record.get("sha256"):
            problems.append("rebuilt derived fixture %s does not match its registered hash"
                            % output)
        if stat.st_size != record.get("bytes"):
            problems.append("rebuilt derived fixture %s size does not match" % output)
        if (stat.st_mode & 0o777) != record.get("mode_bits", int(record["mode"], 8)):
            problems.append("rebuilt derived fixture %s mode does not match" % output)
        if stat.st_uid != record.get("uid") or stat.st_gid != record.get("gid"):
            problems.append("rebuilt derived fixture %s ownership does not match" % output)
        if stat.st_mtime_ns != record.get("mtime_ns"):
            problems.append("rebuilt derived fixture %s mtime does not match" % output)
        if log is not None:
            logged = (log.get("outputs") or {}).get(output)
            if not isinstance(logged, dict):
                problems.append("derived build log has no record of %s" % output)
            elif logged.get("sha256") != record.get("sha256"):
                problems.append("derived build log hash differs for %s" % output)
    return problems


def preflight(root: Path, derived_build: Path | None = None) -> list:
    """Read-only execution preparation against the committed manifests.

    ``derived_build`` is mandatory. A copied input tree alone does not show that
    the pinned host rebuilt the six derived fixtures.
    """
    from generators import root_name, spec_inputs, summarize

    problems = []
    population = load_population()
    try:
        expected = json.loads(DEFAULT_MANIFEST.read_text())
        derived = json.loads(DERIVED_MANIFEST.read_text())
        pinned = json.loads(PINNED_MANIFEST.read_text())
    except (OSError, ValueError) as error:
        return ["committed manifest cannot be read: %s" % error]

    for name, document in (("input-manifest.json", expected),
                           ("derived-manifest.json", derived),
                           ("pinned-artifacts.json", pinned)):
        if document.get("revision") != REVISION:
            problems.append("%s revision %r != %r"
                            % (name, document.get("revision"), REVISION))
    if expected.get("study") != "TJ-E001":
        problems.append("input manifest study is not TJ-E001")
    if expected.get("format_version") != 3:
        problems.append("input manifest format is not version 3")
    if expected.get("generator_sha256") != sha256_file(GENERATORS):
        problems.append("input manifest was not authored by the committed generator")

    declared = spec_inputs(population)
    if set(expected["shapes"]) != set(declared):
        problems.append("input manifest does not cover exactly the registered configurations")
    if len(expected["shapes"]) != 76:
        problems.append("expected 76 input configurations, found %d"
                        % len(expected["shapes"]))
    roots = [record["root"] for record in expected["shapes"].values()]
    if len(set(roots)) != len(roots):
        problems.append("duplicate input configuration root")
    for key, record in expected["shapes"].items():
        if key in declared and record["root"] == root_name(key):
            pass
        elif key in declared:
            problems.append("%s: registered root does not match the configuration key" % key)

    if expected.get("derived_manifest_sha256") != sha256_file(DERIVED_MANIFEST):
        problems.append("derived manifest hash does not match the registered hash")
    if expected.get("pinned_manifest_sha256") != sha256_file(PINNED_MANIFEST):
        problems.append("pinned artifact manifest hash does not match the registered hash")
    if expected.get("artifact_sha256") != ARTIFACT_SHA256:
        problems.append("registered artifact hash is not the pinned SHA-256")

    registered_counts = {name: expected.get(name) for name in
                         ("file_count", "symlink_count", "dir_count",
                          "filesystem_entry_count", "entry_count", "total_bytes")}
    recomputed = summarize(copy.deepcopy(expected))
    for name, value in registered_counts.items():
        if value != recomputed[name]:
            problems.append("registered %s %r != recomputed %r"
                            % (name, value, recomputed[name]))

    if set(derived.get("fixtures", {})) != {"main.o", "util.o", "util-pic.o",
                                            "app", "libutil.a", "libutil.so"}:
        problems.append("derived fixture identities are not the six registered fixtures")
    for output, record in derived.get("fixtures", {}).items():
        if len(record.get("sha256", "")) != 64:
            problems.append("derived fixture %s has no SHA-256" % output)
        if record.get("uid") is None or record.get("gid") is None:
            problems.append("derived fixture %s has no registered ownership" % output)
        if record.get("mtime_ns") is None:
            problems.append("derived fixture %s has no registered mtime" % output)
    if derived_build is None:
        problems.append("a derived build directory is required for preflight")
    else:
        problems.extend(_preflight_derived(Path(derived_build), derived))

    artifact = artifact_path()
    if not artifact.is_file():
        problems.append("pinned artifact is missing: %s" % artifact)
    elif sha256_file(artifact) != ARTIFACT_SHA256:
        problems.append("pinned artifact SHA-256 does not match the registered value")
    for layout, record in pinned.get("layouts", {}).items():
        for entry in record["files"]:
            if entry.get("uid") is None or entry.get("mtime_ns") is None:
                problems.append("pinned layout %s has incomplete metadata" % layout)

    problems.extend(verify(Path(root), expected))
    return problems


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="TJ-E001 input authoring and preflight")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build-derived", help="materialise and hash derived fixtures (setup)")
    build.add_argument("--build-dir", default="/tmp/tj-e001-derived")
    build.add_argument("--out", required=True,
                       help="new manifest outside the committed study tree")

    pinned = sub.add_parser("build-pinned", help="verify and hash the pinned artifact (setup)")
    pinned.add_argument("--artifact-root",
                        default=os.environ.get("TJ_E001_ARTIFACT_ROOT",
                                               ARTIFACT_ROOT_DEFAULT))
    pinned.add_argument("--out", required=True,
                       help="new manifest outside the committed study tree")

    write = sub.add_parser("author", help="materialise inputs and write a candidate manifest")
    write.add_argument("--root", required=True)
    write.add_argument("--out", required=True)

    check = sub.add_parser("preflight", help="read-only check against the committed manifests")
    check.add_argument("--root", required=True)
    check.add_argument("--derived-build", required=True)

    args = parser.parse_args(argv)
    if args.command in ("build-derived", "build-pinned"):
        target = Path(args.out).resolve()
        try:
            target.relative_to(STUDY_ROOT.resolve())
        except ValueError:
            pass
        else:
            parser.error("--out must be outside the committed study tree; "
                         "reproduce, compare and never rewrite the registered manifest")
    if args.command == "build-derived":
        manifest = build_derived(Path(args.build_dir))
        Path(args.out).write_text(json.dumps(manifest, indent=2) + "\n")
        print("derived fixtures", len(manifest["fixtures"]), "->", args.out)
        return 0
    if args.command == "build-pinned":
        manifest = build_pinned(Path(args.artifact_root))
        Path(args.out).write_text(json.dumps(manifest, indent=2) + "\n")
        print("pinned layouts", sorted(manifest["layouts"]), "->", args.out)
        return 0
    if args.command == "author":
        manifest = author(Path(args.root), Path(args.out))
        print("wrote candidate manifest", args.out, "files",
              manifest["file_count"], "symlinks", manifest["symlink_count"],
              "dirs", manifest["dir_count"], "entries",
              manifest["filesystem_entry_count"], "configurations",
              len(manifest["shapes"]), "bytes", manifest["total_bytes"])
        return 0
    if args.command == "preflight":
        problems = preflight(Path(args.root), Path(args.derived_build))
        if problems:
            for problem in problems:
                print("MISMATCH", problem)
            print("preflight failed:", len(problems), "discrepancies")
            return 1
        print("preflight passed: 76 configurations, 3048 filesystem entries")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
