"""TJ-E001 input preparation and verification, revision 1.3.0.

Two separate operations, deliberately not combined:

* ``prepare`` materialises every registered input into a fresh, isolated
  directory from the frozen generators, the frozen derived-fixture recipes and
  the pinned public artifact. It can write the expected manifest only when the
  caller names an explicit output path; the default run never does.
* ``verify`` compares an existing input tree with the committed expected
  manifest and fails on any difference. It never regenerates expected hashes
  to accommodate a discrepancy.

The derived-fixture build and the pinned-artifact extraction are setup. They
are untimed and are not experimental invocations.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDY_ROOT = HERE.parent
DEFAULT_MANIFEST = HERE / "input-manifest.json"
DERIVED_MANIFEST = HERE / "derived-manifest.json"
PINNED_MANIFEST = HERE / "pinned-artifacts.json"
ARTIFACT_ROOT_DEFAULT = "/tmp/tj-e001-artifacts"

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
    return json.loads((path or (STUDY_ROOT / "population.json")).read_text())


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


def _write_c_sources(directory: Path) -> dict:
    """Materialise the frozen C sources used by every derived recipe."""
    from generators import GENERATORS

    files = GENERATORS["c_bundle"](seed=20261229, variant="all")
    provenance = {}
    for name, data in sorted(files.items()):
        if name not in ("main.c", "util.c", "small.c", "small.h", "notes.h"):
            continue
        (directory / name).write_bytes(data)
        provenance[name] = {
            "sha256": sha256_bytes(data),
            "bytes": len(data),
            "source": "corpus/generators.py:c_bundle(seed=20261229,variant=all)",
        }
    return provenance


def build_derived(directory: Path) -> dict:
    """Materialise every derived fixture in dependency order and hash it."""
    from generators import DERIVED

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
            fingerprints[output] = {
                "recipe": name,
                "commands": recipe["commands"],
                "sources": recipe["sources"],
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
                "mode": "%04o" % (path.stat().st_mode & 0o777),
            }
    manifest = {
        "study": "TJ-E001",
        "revision": "1.3.0",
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
        "note": ("Hashes, sizes, source provenance and the toolchain fingerprint of the "
                 "fixtures used by derived-input specifications. Preparation commands are "
                 "setup, not experimental invocations."),
    }
    for output, record in fingerprints.items():
        record["provenance"] = {
            "recipe": record["recipe"],
            "sources": {name: sources[name] for name in record["sources"] if name in sources},
            "preparation_chain": [name for name in order
                                  if output in DERIVED[name]["outputs"]],
        }
    return manifest


def load_json(path: Path, what: str) -> dict:
    if not path.is_file():
        raise PreparationError(
            "%s is missing at %s. Materialise it with `python3 corpus/prepare.py build-derived` "
            "and commit the result." % (what, path)
        )
    return json.loads(path.read_text())


def artifact_path(artifact: str) -> Path:
    root = Path(os.environ.get("TJ_E001_ARTIFACT_ROOT", ARTIFACT_ROOT_DEFAULT))
    return root / artifact


def _tar_entries(tarball: Path, strip_components: int) -> list:
    entries = []
    with tarfile.open(tarball, "r:gz") as archive:
        for member in archive.getmembers():
            parts = member.name.split("/")[strip_components:]
            if not parts or not parts[0]:
                continue
            relative = "/".join(parts)
            if member.isdir():
                entries.append({"path": relative, "kind": "dir", "bytes": 0, "sha256": None})
            elif member.isfile():
                data = archive.extractfile(member).read()
                entries.append({"path": relative, "kind": "file", "bytes": len(data),
                                "sha256": sha256_bytes(data)})
    return sorted(entries, key=lambda item: (item["path"], item["kind"]))


def build_pinned(artifact_root: Path) -> dict:
    """Verify the pinned artifact and record every layout's expected bytes."""
    manifest = {
        "study": "TJ-E001",
        "revision": "1.3.0",
        "artifacts": {},
        "layouts": {},
    }
    zlib = artifact_root / "zlib-1.3.1.tar.gz"
    expected = "9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23"
    if not zlib.is_file():
        raise PreparationError(
            "pinned artifact missing: %s (place the zlib 1.3.1 tarball there)" % zlib
        )
    actual = sha256_file(zlib)
    if actual != expected:
        raise PreparationError("pinned artifact hash mismatch: %s != %s" % (actual, expected))
    manifest["artifacts"]["zlib-1.3.1.tar.gz"] = {
        "sha256": actual,
        "bytes": zlib.stat().st_size,
        "urls": [
            "https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz",
            "https://zlib.net/zlib-1.3.1.tar.gz",
        ],
        "note": "Public artifact pinned by SHA-256; never generated.",
    }
    manifest["layouts"]["archive"] = {
        "artifact": "zlib-1.3.1.tar.gz",
        "files": [{
            "path": "zlib-1.3.1.tar.gz",
            "kind": "file",
            "bytes": zlib.stat().st_size,
            "sha256": actual,
        }],
    }
    manifest["layouts"]["source_flat"] = {
        "artifact": "zlib-1.3.1.tar.gz",
        "strip_components": 1,
        "files": _tar_entries(zlib, 1),
    }
    return manifest


def derived_entries(recipe: str, derived: dict) -> list:
    from generators import DERIVED, DERIVED_ALIASES

    recipe = DERIVED_ALIASES.get(recipe, recipe)
    if recipe not in DERIVED:
        raise PreparationError("unregistered derived recipe: %s" % recipe)
    from generators import with_parent_dirs

    entries = []
    for output in DERIVED[recipe]["outputs"]:
        record = derived["fixtures"].get(output)
        if record is None:
            raise PreparationError("derived manifest has no fixture %s" % output)
        entries.append({"path": output, "kind": "file", "bytes": record["bytes"],
                        "sha256": record["sha256"]})
    for directory in DERIVED[recipe].get("dirs", []):
        entries.append({"path": directory, "kind": "dir", "bytes": 0, "sha256": None})
    return with_parent_dirs(entries)


def expected_manifest(population: dict, root: str) -> dict:
    from generators import manifest_for

    manifest = manifest_for(population, root)
    derived = load_json(DERIVED_MANIFEST, "derived fixture manifest")
    pinned = load_json(PINNED_MANIFEST, "pinned artifact manifest")
    for key, record in manifest["shapes"].items():
        shape = record["shape"]
        if shape == "derived":
            record["files"] = derived_entries(record["recipe"], derived)
            record["derived_manifest"] = "corpus/derived-manifest.json"
        elif shape == "pinned":
            layout = record["params"].get("layout")
            if layout not in pinned["layouts"]:
                raise PreparationError("unregistered pinned layout: %r" % (layout,))
            from generators import with_parent_dirs

            record["files"] = with_parent_dirs(list(pinned["layouts"][layout]["files"]))
            record["pinned_manifest"] = "corpus/pinned-artifacts.json"
        record["entry_count"] = sum(1 for item in record["files"] if item["kind"] != "dir")
        record["dir_count"] = sum(1 for item in record["files"] if item["kind"] == "dir")
    manifest["entry_count"] = sum(r["entry_count"] for r in manifest["shapes"].values())
    manifest["dir_count"] = sum(r["dir_count"] for r in manifest["shapes"].values())
    manifest["total_bytes"] = sum(
        item["bytes"] for r in manifest["shapes"].values() for item in r["files"]
        if item["kind"] == "file"
    )
    manifest["derived_manifest_sha256"] = sha256_file(DERIVED_MANIFEST)
    manifest["pinned_manifest_sha256"] = sha256_file(PINNED_MANIFEST)
    return manifest


def _copy_pinned_artifacts(root: Path) -> None:
    artifact = artifact_path("zlib-1.3.1.tar.gz")
    if not artifact.is_file():
        raise PreparationError("pinned artifact missing: %s" % artifact)
    shutil.copyfile(artifact, root / "zlib-1.3.1.tar.gz")


def _extract_pinned(root: Path, layout: str) -> None:
    tarball = root / "zlib-1.3.1.tar.gz"
    if layout == "archive":
        return
    if layout == "source_flat":
        with tarfile.open(tarball, "r:gz") as archive:
            for member in archive.getmembers():
                parts = member.name.split("/")[1:]
                if not parts or not parts[0]:
                    continue
                relative = "/".join(parts)
                target = root / relative
                if member.isdir():
                    target.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    data = archive.extractfile(member).read()
                    target.write_bytes(data)
                    os.chmod(target, member.mode & 0o777)
        return
    raise PreparationError("unregistered pinned layout: %r" % (layout,))


def materialise(root: Path, population: dict) -> dict:
    """Build a fresh isolated input tree and return its actual manifest."""
    from generators import generate

    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    manifest = generate(root, population)

    derived_source = Path(os.environ.get("TJ_E001_DERIVED_BUILD", "/tmp/tj-e001-derived"))
    derived = load_json(DERIVED_MANIFEST, "derived fixture manifest")
    pinned = load_json(PINNED_MANIFEST, "pinned artifact manifest")
    for key, record in manifest["shapes"].items():
        shape = record["shape"]
        if shape not in ("derived", "pinned"):
            continue
        out = root / record["root"]
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        if shape == "derived":
            from generators import DERIVED, DERIVED_ALIASES

            recipe = DERIVED_ALIASES.get(record["recipe"], record["recipe"])
            for output in DERIVED[recipe]["outputs"]:
                source = derived_source / output
                if not source.is_file():
                    raise PreparationError(
                        "derived fixture missing: %s (run build-derived first)" % source
                    )
                target = out / output
                shutil.copyfile(source, target)
                os.chmod(target, int(derived["fixtures"][output]["mode"], 8))
            for directory in DERIVED[recipe].get("dirs", []):
                (out / directory).mkdir(parents=True, exist_ok=True)
        elif shape == "pinned":
            layout = record["params"].get("layout")
            record["files"] = list(pinned["layouts"][layout]["files"])
            tarball = out / "zlib-1.3.1.tar.gz"
            shutil.copyfile(artifact_path("zlib-1.3.1.tar.gz"), tarball)
            _extract_pinned(out, layout)
            if layout == "source_flat":
                tarball.unlink()
    return manifest


def actual_entries(directory: Path) -> dict:
    entries = {}
    for current, dirnames, filenames in os.walk(directory):
        current_path = Path(current)
        for name in list(dirnames):
            path = current_path / name
            rel = path.relative_to(directory).as_posix()
            if path.is_symlink():
                entries[rel] = {"path": rel, "kind": "symlink",
                                "target": os.readlink(path), "bytes": 0,
                                "sha256": sha256_bytes(os.readlink(path).encode())}
                dirnames.remove(name)
            else:
                entries[rel] = {"path": rel, "kind": "dir", "bytes": 0, "sha256": None}
        for name in filenames:
            path = current_path / name
            rel = path.relative_to(directory).as_posix()
            if path.is_symlink():
                entries[rel] = {"path": rel, "kind": "symlink",
                                "target": os.readlink(path), "bytes": 0,
                                "sha256": sha256_bytes(os.readlink(path).encode())}
            else:
                entries[rel] = {"path": rel, "kind": "file", "bytes": path.stat().st_size,
                                "sha256": sha256_file(path)}
    return entries


def verify(root: Path, expected: dict) -> list:
    """Compare an existing input tree with the committed expected manifest."""
    root = Path(root)
    problems = []
    if not root.is_dir():
        return ["input root does not exist: %s" % root]
    for key, record in expected["shapes"].items():
        directory = root / record["root"]
        if not directory.is_dir():
            problems.append("%s: missing input directory %s" % (key, record["root"]))
            continue
        actual = actual_entries(directory)
        expected_entries = {item["path"]: item for item in record["files"]}
        for path, item in sorted(expected_entries.items()):
            found = actual.get(path)
            if found is None:
                problems.append("%s: missing %s" % (key, path))
                continue
            if found["kind"] != item["kind"]:
                problems.append("%s: %s kind %s != %s" % (key, path, found["kind"], item["kind"]))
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
        for path in sorted(set(actual) - set(expected_entries)):
            problems.append("%s: unexpected input %s" % (key, path))
    return problems


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="TJ-E001 input preparation and verification")
    sub = parser.add_subparsers(dest="command", required=True)

    build = sub.add_parser("build-derived", help="materialise and hash derived fixtures")
    build.add_argument("--build-dir", default="/tmp/tj-e001-derived")
    build.add_argument("--out", default=str(DERIVED_MANIFEST))

    pinned = sub.add_parser("build-pinned", help="verify and hash the pinned artifact layouts")
    pinned.add_argument("--artifact-root",
                        default=os.environ.get("TJ_E001_ARTIFACT_ROOT", ARTIFACT_ROOT_DEFAULT))
    pinned.add_argument("--out", default=str(PINNED_MANIFEST))

    prepare = sub.add_parser("prepare", help="materialise inputs into a clean directory")
    prepare.add_argument("root")
    prepare.add_argument("--write-expected", default=None)

    check = sub.add_parser("verify", help="compare inputs with the committed manifest")
    check.add_argument("root")
    check.add_argument("--manifest", default=str(DEFAULT_MANIFEST))

    args = parser.parse_args(argv)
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
    if args.command == "prepare":
        population = load_population()
        materialise(Path(args.root), population)
        if args.write_expected:
            Path(args.write_expected).write_text(
                json.dumps(expected_manifest(population, args.root), indent=2) + "\n")
            print("wrote expected manifest", args.write_expected)
        print("prepared", args.root)
        return 0
    if args.command == "verify":
        population = load_population()
        expected = json.loads(Path(args.manifest).read_text())
        problems = verify(Path(args.root), expected)
        if problems:
            for problem in problems:
                print("MISMATCH", problem)
            print("verification failed:", len(problems), "discrepancies")
            return 1
        print("verification passed:", expected.get("entry_count", 0), "entries")
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
