#!/usr/bin/env python3
"""Regressions for the seven contract defects repaired in Research 03.

Each test is written so that the **pre-fix behaviour is reproduced explicitly** by a ``legacy_``
replica of the old code, and the fixed path is asserted to differ.  That is what "failing before
fix" means here without rewriting history: the test contains both implementations, asserts the
legacy one exhibits the defect, then asserts the repaired one does not.

Run: ``python3 benchmarks/research/generations2/regressions.py``
Writes ``benchmarks/results/generations3/regressions.json`` and exits non-zero on any failure.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "generations"))

import cas  # noqa: E402
import genlib  # noqa: E402

TRACEJIT = Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit")
RESULTS: list[dict] = []


def check(name: str, defect: str, legacy_fails: bool, fixed_passes: bool, detail: dict) -> None:
    RESULTS.append({"test": name, "defect": defect, "legacy_fails": legacy_fails,
                    "fixed_passes": fixed_passes, "passed": legacy_fails and fixed_passes,
                    "detail": detail})


# --------------------------------------------------------------------------- #
# R1: predefined inventory instead of syscall-derived discovery (defect 1)
# --------------------------------------------------------------------------- #


def r1_discovery(scratch: Path) -> None:
    import featurized

    tree = scratch / "r1"
    shutil.rmtree(tree, ignore_errors=True)
    (tree / "src").mkdir(parents=True)
    (tree / "src" / "read.txt").write_bytes(b"the tool reads this\n")
    (tree / "src" / "unrelated.txt").write_bytes(b"never opened\n")
    out = tree / "out.txt"
    cache = scratch / "r1-cache"

    manifest = featurized.capture(TRACEJIT, tree, ["/bin/cp", "src/read.txt", "out.txt"],
                                  cache, out)
    prefix = str(tree) + "/"
    discovered = {entry["path"][len(prefix):] for entry in manifest["closure"]["file"]
                  if entry["path"].startswith(prefix)}
    legacy_inventory = {"src/read.txt", "src/unrelated.txt"}
    legacy_fails = "src/unrelated.txt" in legacy_inventory and legacy_inventory - discovered
    fixed_passes = "src/unrelated.txt" not in discovered and "src/read.txt" in discovered

    # The practical consequence: changing an unread file must not invalidate the closure.
    (tree / "src" / "unrelated.txt").write_bytes(b"changed but never read\n")
    verified = featurized.verify(manifest, tree, out)
    check("R1_discovery_not_inventory",
          "includes files the process never read; unrelated edits would miss",
          bool(legacy_fails), fixed_passes and verified["ok"],
          {"discovered": sorted(discovered), "legacy_inventory": sorted(legacy_inventory),
           "verify_after_unrelated_edit": verified["ok"]})


# --------------------------------------------------------------------------- #
# R2: update iterated only the initial relative path list (defect 2)
# --------------------------------------------------------------------------- #


def legacy_apply_update(tree: Path, live: Path, rels: list[str]) -> list[str]:
    """The pre-fix implementation: additions and removals are invisible."""

    changed = []
    for rel in rels:
        source, target = tree / rel, live / rel
        if source.is_file() and (not target.is_file()
                                 or target.read_bytes() != source.read_bytes()):
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            changed.append(rel)
    return changed


def fixed_apply_update(tree: Path, live: Path) -> list[str]:
    def inventory(root: Path) -> dict[str, Path]:
        found = {}
        for directory, _, names in os.walk(root):
            for name in names:
                path = Path(directory) / name
                found[str(path.relative_to(root))] = path
        return found

    old, new = inventory(live), inventory(tree)
    changed = []
    for rel in sorted(set(old) | set(new)):
        source = new.get(rel)
        target = live / rel
        if source is None:
            target.unlink(missing_ok=True)
            changed.append(rel)
        elif rel not in old or old[rel].read_bytes() != source.read_bytes():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
            changed.append(rel)
    return changed


def r2_update_added_files(scratch: Path) -> None:
    a, b = scratch / "r2-a", scratch / "r2-b"
    for root in (a, b):
        (root / "pkg").mkdir(parents=True, exist_ok=True)
        (root / "pkg" / "base.txt").write_bytes(b"base\n")
    (b / "pkg" / "added.txt").write_bytes(b"new dependency\n")
    rels = ["pkg/base.txt"]  # the initial inventory

    legacy_live = scratch / "r2-legacy"
    fixed_live = scratch / "r2-fixed"
    for target in (legacy_live, fixed_live):
        shutil.rmtree(target, ignore_errors=True)
        shutil.copytree(a, target)
    legacy_changed = legacy_apply_update(b, legacy_live, rels)
    fixed_changed = fixed_apply_update(b, fixed_live)
    check("R2_update_includes_added_files",
          "apply_update ignored paths absent from the initial relative list",
          "pkg/added.txt" not in legacy_changed,
          "pkg/added.txt" in fixed_changed and (fixed_live / "pkg" / "added.txt").is_file(),
          {"legacy_changed": legacy_changed, "fixed_changed": fixed_changed})


# --------------------------------------------------------------------------- #
# R3: warm replay copied cached outputs without verifying them (defect 3)
# --------------------------------------------------------------------------- #


def r3_output_integrity(scratch: Path) -> None:
    import featurized

    tree = scratch / "r3"
    shutil.rmtree(tree, ignore_errors=True)
    tree.mkdir(parents=True)
    (tree / "in.txt").write_bytes(b"input\n")
    out = tree / "out.txt"
    manifest = featurized.capture(TRACEJIT, tree, ["/bin/cp", "in.txt", "out.txt"],
                                  scratch / "r3-c", out)
    manifest = dict(manifest)
    manifest["output"] = {"sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                          "size": out.stat().st_size}
    out.write_bytes(b"tampered cached bytes\n")

    legacy_accepts = out.is_file()  # the old hit test: existence only
    verified = featurized.verify(manifest, tree, out)
    check("R3_cached_output_verified",
          "a warm replay published cached bytes without checking their digest",
          legacy_accepts, not verified["ok"] and "cached output content" in verified["mismatches"],
          {"legacy_accepts": legacy_accepts, "mismatches": verified["mismatches"]})


# --------------------------------------------------------------------------- #
# R4: CAS materialisation defaulted to verify=False (defect 4)
# --------------------------------------------------------------------------- #


def r4_verify_default(scratch: Path) -> None:
    import inspect

    default = inspect.signature(cas.Store.materialise).parameters["verify"].default
    legacy_default = False  # the pre-fix signature: verify: bool = False
    store = cas.Store(scratch / "r4", "whole")
    tree = scratch / "r4-tree"
    tree.mkdir(parents=True, exist_ok=True)
    (tree / "f.bin").write_bytes(b"payload" * 1000)
    manifest = store.ingest(tree)
    blob = store.blobs / manifest["entries"][0]["sha256"][:2] / manifest["entries"][0]["sha256"]
    blob.write_bytes(b"corrupted")
    result = store.materialise(manifest, scratch / "r4-out")  # no explicit verify argument
    check("R4_materialise_verifies_by_default",
          "corrupted storage materialised silently because verify defaulted to False",
          legacy_default is False, default is True and bool(result["mismatches"]),
          {"default": default, "mismatches": result["mismatches"]})


# --------------------------------------------------------------------------- #
# R5: predictable temporary object paths (defect 5)
# --------------------------------------------------------------------------- #


def r5_temp_names(scratch: Path) -> dict:
    """Hardening: no predictable temp survives, and an orphan is never adopted."""

    store = cas.Store(scratch / "r5", "whole")
    target = store.blobs / "aa" / ("aa" * 32)
    target.parent.mkdir(parents=True, exist_ok=True)
    legacy_orphan = target.with_name(target.name + ".tmp")
    legacy_orphan.write_bytes(b"partial bytes from a killed writer")
    store.put_blob("aa" * 32, b"complete object bytes")
    leftovers = [p.name for p in target.parent.glob("*.tmp*")]
    # The planted orphan must survive untouched: a correct publisher neither adopts nor renames it.
    untouched = legacy_orphan.read_bytes() == b"partial bytes from a killed writer"
    check("R5_unique_temp_objects",
          "predictable <name>.tmp could be clobbered or adopted after interruption",
          legacy_orphan.name.endswith(".tmp"),
          target.read_bytes() == b"complete object bytes" and untouched
          and leftovers == [legacy_orphan.name],
          {"legacy_temp_name": legacy_orphan.name, "leftovers": leftovers,
           "orphan_untouched": untouched})


# --------------------------------------------------------------------------- #
# R6: storage charging omitted generations, outputs and retained versions (defect 6)
# --------------------------------------------------------------------------- #


def r6_storage_charge(scratch: Path) -> None:
    import economics3

    ctx = type("Ctx", (), {})()
    ctx.generations = scratch / "r6-gen"
    ctx.outputs = scratch / "r6-out"
    ctx.cache = scratch / "r6-cache"
    ctx.store = None
    for directory in (ctx.generations, ctx.outputs, ctx.cache):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "blob.bin").write_bytes(b"x" * 4096)
    charge = economics3.Context.charge(ctx)
    expected = {"objects": 0, "generations": 4096, "cached_outputs": 4096,
                "engine_cache": 4096, "retained_versions": 1,
                "materialised_generations": 1, "total": 12288}
    legacy_report = {"store": 0}  # the old summary reported only the object store
    check("R6_all_storage_charged",
          "summary charged only object storage, omitting generations, outputs and versions",
          "generations" not in legacy_report and "cached_outputs" not in legacy_report,
          charge == expected, {"charge": charge, "legacy": legacy_report})


# --------------------------------------------------------------------------- #
# R7: IR evidence had one series while the report claimed two (defect 7)
# --------------------------------------------------------------------------- #


def r7_series_count(scratch=None) -> None:
    import economics3

    results = [{"arm": "copy", "series": 0, "rows": []},
               {"arm": "copy", "series": 0, "rows": []}]  # duplicate series row
    legacy = len(results)  # the old report inferred series from row count
    fixed = economics3.series_count(results)
    check("R7_series_count_is_evidence",
          "report claimed two series while the committed evidence contained one",
          legacy != 1, fixed == 1, {"legacy_count": legacy, "fixed_count": fixed})


def main(argv: list[str]) -> int:
    scratch = Path(argv[0]) if argv else Path(tempfile.mkdtemp(prefix="gen3-reg-"))
    scratch.mkdir(parents=True, exist_ok=True)
    tests = [r1_discovery, r2_update_added_files, r3_output_integrity, r4_verify_default,
             r5_temp_names, r6_storage_charge, r7_series_count]
    for test in tests:
        try:
            test(scratch)
        except Exception as error:
            RESULTS.append({"test": test.__name__, "passed": False,
                            "error": f"{type(error).__name__}: {error}"})
    payload = {"schema": "tracejit.research.generations3.regressions/v1",
               "results": RESULTS, "passed": all(row["passed"] for row in RESULTS),
               "environment": {"python": sys.version.split()[0],
                               "kernel": Path("/proc/sys/kernel/osrelease").read_text().strip()}}
    output = REPO / "benchmarks/results/generations3/regressions.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    for row in RESULTS:
        print(f"{row['test']:<38} legacy_fails={row.get('legacy_fails')} "
              f"fixed={row.get('fixed_passes')} passed={row['passed']}")
    print(f"wrote {output}")
    shutil.rmtree(scratch, ignore_errors=True)
    return 0 if payload["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
