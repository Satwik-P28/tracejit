#!/usr/bin/env python3
"""Adversarial matrix for the conditional-reuse arm (A4), Phase 12.

Each case establishes a warm cache, changes exactly one thing, and asserts what the contract
requires: either a refusal (no `Reused`) or a served result that still equals the oracle. A case
passes only if the observed output is correct; "refused" is reported as a separate column because a
refusal and a correct hit are both acceptable under a conditional contract.

A known limitation is not a case: the validate-to-restore race is not tested, because this engine
does not claim to close it, and a random race would not be a deterministic counterexample.

Usage: phase12_adversarial.py --out FILE --fixture P --tracejit P
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase12_campaign as campaign  # noqa: E402


def run(config, root, fixture, tracejit, *, extra_env=None, pass_fds=(), executable=None):
    environment = dict(os.environ, GLIBC_TUNABLES="glibc.malloc.tcache_count=0")
    environment["TRACEJIT_CACHE_DIR"] = str(root / "cache")
    environment.pop("TRACEJIT_ADMISSION", None)
    if extra_env:
        environment.update(extra_env)
    arguments = campaign.measurement_arguments(root / "ws", config, root / "out.txt")
    command = [str(tracejit), "run", "--admission", "always", "--json", "--",
               str(executable or fixture), *arguments]
    completed = subprocess.run(
        command, capture_output=True, cwd=root / "ws", env=environment, pass_fds=pass_fds
    )
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"decision": "Error", "stdout": b"", "exit": completed.returncode}
    return {
        "decision": str(report.get("cache_decision")),
        "stdout": bytes(report.get("stdout_bytes", [])),
        "exit": int(report.get("exit_code", -1)),
    }


def case(name: str, workdir: Path, fixture: Path, tracejit: Path, mutate, *, requires_refusal=True,
         extra_env=None, pass_fds=(), executable=None) -> dict:
    config = campaign.Config("adversarial", 100, 5, 2_000_000, 1, 0.0, [], 1)
    root = workdir / name
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    campaign.build_workspace(root / "ws", config, random.Random(f"adv:{name}"))
    first = run(config, root, executable or fixture, tracejit)
    expected_after = mutate(root / "ws", root)  # returns oracle bytes for the new state, or None
    second = run(config, root, fixture, tracejit, extra_env=extra_env, pass_fds=pass_fds,
                 executable=executable)
    if expected_after is None:
        expected_after = campaign.oracle(
            root / "ws", campaign.dependency_names(config.deps), config.work,
            config="config.cfg", probe="probe.txt", enumerate_root=".",
        )
    correct = second["stdout"] == expected_after
    refused = second["decision"] != "Reused"
    return {
        "case": name,
        "first_decision": first["decision"],
        "second_decision": second["decision"],
        "refused": refused,
        "correct": correct,
        "passed": correct and (refused or not requires_refusal),
        "note": "" if correct else "served bytes differ from the oracle",
        "observed": second["stdout"].decode(errors="replace").strip(),
        "expected": expected_after.decode(errors="replace").strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--tracejit", required=True, type=Path)
    arguments = parser.parse_args()
    workdir = Path(tempfile.mkdtemp(prefix="p12-adversarial-"))
    fixture = arguments.fixture
    tracejit = arguments.tracejit
    compile_flags = ["cc", "-O2", "-o"]

    def env_added(workspace: Path, root: Path):
        return None

    def file_appears(workspace: Path, root: Path):
        (workspace / "probe.txt").write_bytes(b"appeared\n")
        return None

    def directory_membership(workspace: Path, root: Path):
        (workspace / "newcomer.txt").write_bytes(b"new\n")
        return None

    def symlink_retarget(workspace: Path, root: Path):
        link = workspace / "link.txt"
        link.unlink()
        link.symlink_to("f3.txt")
        return None

    def permission_change(workspace: Path, root: Path):
        (workspace / "f0.txt").chmod(0o600)
        return None

    def metadata_change(workspace: Path, root: Path):
        path = workspace / "f1.txt"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        return None

    def mitigated_metadata(workspace: Path, root: Path):
        path = workspace / "f1.txt"
        stat = path.stat()
        os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))
        return campaign.oracle(workspace, campaign.dependency_names(5), 2_000_000,
                               config="config.cfg", probe="probe.txt", enumerate_root=".")

    def branch_input(workspace: Path, root: Path):
        (workspace / "config.cfg").write_bytes(b"mode=b\n")
        return None

    results = []
    cases = [
        ("environment_added", dict(mutate=env_added, extra_env={"PHASE12_EXTRA": "1"})),
        ("missing_file_appears", dict(mutate=file_appears)),
        ("directory_membership", dict(mutate=directory_membership)),
        ("symlink_retarget", dict(mutate=symlink_retarget)),
        ("permission_mutation", dict(mutate=permission_change, requires_refusal=False)),
        ("metadata_mutation", dict(mutate=metadata_change, requires_refusal=False)),
        ("branch_selection", dict(mutate=branch_input)),
    ]
    for name, options in cases:
        result = case(name, workdir, fixture, tracejit, **options)
        results.append(result)
        print(f"{name:24} {result['second_decision']:14} refused={result['refused']!s:5} "
              f"correct={result['correct']}", flush=True)

    # Changed executable at the same path: identical behaviour, different bytes. A record keyed on
    # identity must not be served. Both runs use the copy, so the path is stable.
    source = Path(__file__).resolve().parents[1] / "fixtures" / "workload.c"
    config = campaign.Config("adversarial", 100, 5, 2_000_000, 1, 0.0, [], 1)
    root = workdir / "changed_executable"
    root.mkdir(parents=True)
    campaign.build_workspace(root / "ws", config, random.Random("adv:exe"))
    copy = root / "workload"
    shutil.copy2(fixture, copy)
    first = run(config, root, copy, tracejit)
    variant = root / "variant"
    # `-O1` rather than an unused `-D` flag: the compiler must actually produce different bytes,
    # otherwise the "changed executable" case silently tests an unchanged one.
    subprocess.run(["cc", "-O1", "-DPHASE12_VARIANT=1", "-o", str(variant), str(source)],
                   check=True)
    assert variant.read_bytes() != copy.read_bytes(), "variant build must differ"
    shutil.copy2(variant, copy)  # same path, different content
    second = run(config, root, copy, tracejit)
    expected = campaign.oracle(root / "ws", campaign.dependency_names(5), 2_000_000,
                               config="config.cfg", probe="probe.txt", enumerate_root=".")
    results.append({
        "case": "changed_executable", "first_decision": first["decision"],
        "second_decision": second["decision"], "refused": second["decision"] != "Reused",
        "correct": second["stdout"] == expected,
        "passed": second["stdout"] == expected and second["decision"] != "Reused",
        "note": "same path, rebuilt bytes", "observed": second["stdout"].decode(errors="replace").strip(),
        "expected": expected.decode(errors="replace").strip(),
    })
    print(f"{'changed_executable':24} {second['decision']:14} "
          f"refused={second['decision'] != 'Reused'!s:5} correct={second['stdout'] == expected}")

    # Changed dynamic library: a preloaded object joins the process's mapped files.
    config = campaign.Config("adversarial", 100, 5, 2_000_000, 1, 0.0, [], 1)
    root = workdir / "library_change"
    root.mkdir(parents=True)
    campaign.build_workspace(root / "ws", config, random.Random("adv:lib"))
    first = run(config, root, fixture, tracejit)
    library = root / "libphase12.so"
    subprocess.run(["cc", "-shared", "-fPIC", "-x", "c", "-", "-o", str(library)],
                   input=b"void phase12_marker(void) {}\n", check=True)
    second = run(config, root, fixture, tracejit, extra_env={"LD_PRELOAD": str(library)})
    expected = campaign.oracle(root / "ws", campaign.dependency_names(5), 2_000_000,
                               config="config.cfg", probe="probe.txt", enumerate_root=".")
    results.append({
        "case": "library_change", "first_decision": first["decision"],
        "second_decision": second["decision"], "refused": second["decision"] != "Reused",
        "correct": second["stdout"] == expected,
        "passed": second["stdout"] == expected,
        "note": "LD_PRELOAD object added", "observed": second["stdout"].decode(errors="replace").strip(),
        "expected": expected.decode(errors="replace").strip(),
    })
    print(f"{'library_change':24} {second['decision']:14} "
          f"refused={second['decision'] != 'Reused'!s:5} correct={second['stdout'] == expected}")

    # Inherited descriptor beyond stdin: the engine must refuse reuse rather than model it.
    config = campaign.Config("adversarial", 100, 5, 2_000_000, 1, 0.0, [], 1)
    root = workdir / "inherited_descriptor"
    root.mkdir(parents=True)
    campaign.build_workspace(root / "ws", config, random.Random("adv:fd"))
    read_fd = os.open(str(root / "ws" / "f0.txt"), os.O_RDONLY)
    try:
        first = run(config, root, fixture, tracejit, pass_fds=(read_fd,))
        second = run(config, root, fixture, tracejit, pass_fds=(read_fd,))
    finally:
        os.close(read_fd)
    expected = campaign.oracle(root / "ws", campaign.dependency_names(5), 2_000_000,
                               config="config.cfg", probe="probe.txt", enumerate_root=".")
    results.append({
        "case": "inherited_descriptor", "first_decision": first["decision"],
        "second_decision": second["decision"], "refused": second["decision"] != "Reused",
        "correct": second["stdout"] == expected,
        "passed": second["stdout"] == expected and second["decision"] != "Reused",
        "note": "", "observed": second["stdout"].decode(errors="replace").strip(),
        "expected": expected.decode(errors="replace").strip(),
    })

    # Corrupted cached output: flip bytes in every object the store holds, then ask for a hit.
    config = campaign.Config("adversarial", 100, 5, 2_000_000, 1, 0.0, [], 1)
    root = workdir / "corrupt_object"
    root.mkdir(parents=True)
    campaign.build_workspace(root / "ws", config, random.Random("adv:corrupt"))
    first = run(config, root, fixture, tracejit)
    flipped = 0
    # Corrupt only content-addressed objects: the database itself is a different failure mode
    # (covered by the corrective tests), and breaking it here would test open-time refusal instead.
    for path in (root / "cache" / "objects").rglob("*"):
        if path.is_file() and path.stat().st_size > 0:
            data = bytearray(path.read_bytes())
            data[0] ^= 0xFF
            path.write_bytes(bytes(data))
            flipped += 1
    second = run(config, root, fixture, tracejit)
    expected = campaign.oracle(root / "ws", campaign.dependency_names(5), 2_000_000,
                               config="config.cfg", probe="probe.txt", enumerate_root=".")
    results.append({
        "case": "corrupted_cached_output", "first_decision": first["decision"],
        "second_decision": second["decision"], "refused": second["decision"] != "Reused",
        "correct": second["stdout"] == expected,
        "passed": second["stdout"] == expected,
        "note": f"{flipped} cache files corrupted", "observed": second["stdout"].decode(errors="replace").strip(),
        "expected": expected.decode(errors="replace").strip(),
    })
    print(f"{'corrupted_cached_output':24} {second['decision']:14} "
          f"refused={second['decision'] != 'Reused'!s:5} correct={second['stdout'] == expected}")

    shutil.rmtree(workdir, ignore_errors=True)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(results, indent=1))
    failed = [result["case"] for result in results if not result["passed"]]
    print(json.dumps({"cases": len(results), "failed": failed}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
