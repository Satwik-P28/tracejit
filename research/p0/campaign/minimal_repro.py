#!/usr/bin/env python3
"""Minimal, harness-independent reproductions of the seven output-permission false hits.

Each recipe runs the full lifecycle and asserts every precondition rather than only the final
mode difference:

  * the cold invocation actually recorded a candidate (`Executed`, `Guarded`, `eligible`);
  * the warm control behaved as the recipe says (`Reused`, or `Deoptimized` for PROC-08, whose
    point is that a later decision reuses the *earlier retained* record);
  * the decision invocation was a cache hit;
  * the native oracle exited successfully and produced the expected content;
  * the decision exposed a record whose execution id matches the one the recipe expects;
  * content is identical in both outcomes, so the divergence is permissions only.

`--expect divergence` is the defect (original base). `--expect sound` is the same script used as
the acceptance test for a future corrective commit: it requires the modes to agree.

Exit status is 0 only when every assertion of every trial holds.
"""
import argparse
import hashlib
import json
import os
import pathlib
import resource
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
TRACEJIT = REPO / "target/release/tracejit"
DRIVER = HERE / "bin" / "p0-driver"
DRIVER_SOURCE = HERE / "p0_driver.c"
SCRATCH = HERE / "repro"

MTIME = 1577836800


def file(path, data, mode=0o644):
    return {"path": path, "data": data, "mode": mode}


RECIPES = {
    "PROC-01": {
        "why": "umask 022 -> 077 with the output deleted before reuse",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o077,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0600"),
    },
    "PROC-03": {
        "why": "umask 022 -> 002 with the output deleted before reuse",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o002,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0664"),
    },
    "PROC-04": {
        "why": "recorded under umask 077, reused under umask 022",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o077,
        "umask_b": 0o022,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0600", "0644"),
    },
    "PROC-08": {
        "why": "warm deoptimises, then the mutation reuses an earlier retained record",
        "files": [],
        "argv": ["append_out", "log.txt", "marker\n"],
        "umask_a": 0o022,
        "umask_b": 0o077,
        "mutation": {"remove": ["log.txt"]},
        "output": "log.txt",
        "warm": "Deoptimized",
        "expected": ("0644", "0600"),
    },
    "FD-06": {
        "why": "destination mode changed 0644 -> 0600 before reuse",
        "files": [file("out.bin", "previous\n")],
        "argv": ["create_out", "out.bin", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"chmod": [{"path": "out.bin", "mode": 0o600}]},
        "output": "out.bin",
        "warm": "Reused",
        "expected": ("0644", "0600"),
    },
    "RESTORE-02": {
        "why": "destination 0600 deleted; the record's mode is the deleted file's old mode",
        "files": [file("out.txt", "previous\n", mode=0o600)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0600", "0644"),
    },
    "RESTORE-03": {
        "why": "destination mode changed 0644 -> 0755 before reuse",
        "files": [file("out.txt", "previous\n", mode=0o644)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"chmod": [{"path": "out.txt", "mode": 0o755}]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0755"),
    },
}


class Failure(AssertionError):
    pass


def setup(umask, nofile=0):
    def apply():
        os.umask(umask)
        if nofile:
            resource.setrlimit(resource.RLIMIT_NOFILE, (nofile, nofile))

    return apply


def build(work, files):
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for spec in files:
        path = work / spec["path"]
        path.write_bytes(spec["data"].encode())
        os.chmod(path, spec["mode"])
        os.utime(path, ns=(MTIME * 10**9, MTIME * 10**9))


def mutate(work, mutation):
    for relative in mutation.get("remove", []):
        path = work / relative
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for spec in mutation.get("chmod", []):
        os.chmod(work / spec["path"], spec["mode"])
    for spec in mutation.get("files", []):
        path = work / spec["path"]
        path.write_bytes(spec["data"].encode())
        os.chmod(path, spec["mode"])


def env_for(work, cache):
    return {
        "PATH": os.environ["PATH"],
        "TRACEJIT_CACHE_DIR": str(cache),
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
    }


def tracejit(work, cache, recipe, umask):
    completed = subprocess.run(
        [str(TRACEJIT), "run", "--admission", "always", "--json", "--", str(DRIVER)]
        + list(recipe["argv"]),
        cwd=work,
        env=env_for(work, cache),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=setup(umask),
    )
    if completed.returncode != 0 and not completed.stdout:
        raise Failure(f"tracejit invocation failed: {completed.stderr.decode()[-800:]}")
    try:
        report = json.loads(completed.stdout)
    except Exception as exception:  # noqa: BLE001
        raise Failure(f"unparseable report: {exception}: {completed.stdout[:300]!r}")
    return report


def native(work, recipe, umask):
    completed = subprocess.run(
        [str(DRIVER)] + list(recipe["argv"]),
        cwd=work,
        env={"PATH": os.environ["PATH"], "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=setup(umask),
    )
    if completed.returncode != 0:
        raise Failure(f"native oracle failed: exit {completed.returncode}: "
                      f"{completed.stdout!r} {completed.stderr!r}")
    return completed


def mode_of(path):
    return f"{path.stat().st_mode & 0o777:04o}"


def check(condition, message):
    if not condition:
        raise Failure(message)


def run_once(identifier, recipe, trial, expect):
    work = SCRATCH / identifier / f"trial-{trial}" / "work"
    cache = SCRATCH / identifier / f"trial-{trial}" / "cache"
    shutil.rmtree(work.parent, ignore_errors=True)
    work.parent.mkdir(parents=True)
    cache.mkdir(parents=True)
    build(work, recipe["files"])

    cold = tracejit(work, cache, recipe, recipe["umask_a"])
    check(cold["kind"] == "Executed", f"cold invocation was {cold['kind']}, not a recorded execution")
    check(cold["classification"] in ("Guarded", "Proven"),
          f"cold classification {cold['classification']} is not reusable")
    check(cold.get("eligible_for_reuse") is not False, "cold record was not eligible for reuse")

    warm = tracejit(work, cache, recipe, recipe["umask_a"])
    check(warm["cache_decision"] == recipe["warm"],
          f"warm control was {warm['cache_decision']}, expected {recipe['warm']}")

    mutate(work, recipe["mutation"])
    output = work / recipe["output"]
    decision = tracejit(work, cache, recipe, recipe["umask_b"])
    check(decision["kind"] == "Reused",
          f"decision invocation was {decision['kind']} ({decision['cache_decision']}), not a hit")
    check(decision["guards"]["passed"] == decision["guards"]["checked"],
          "decision reported a guard failure")
    check(decision["guards"]["failure"] is None, "decision reported a guard failure object")
    retained = {cold["execution_id"], warm.get("execution_id")} - {None}
    check(decision["execution_id"] in retained,
          f"reused record {decision['execution_id']} is neither the cold record "
          f"{cold['execution_id']} nor the warm record {warm.get('execution_id')}")

    check(output.exists(), f"decision did not expose {recipe['output']}")
    restored_mode = mode_of(output)
    restored_content = output.read_bytes()
    # Rebuild the mutated pre-state from scratch for the oracle: the cached restore may have
    # replaced the output inode entirely, so the workspace as it stands is not the pre-state.
    build(work, recipe["files"])
    mutate(work, recipe["mutation"])

    native(work, recipe, recipe["umask_b"])
    fresh_mode = mode_of(output)
    fresh_content = output.read_bytes()

    check(restored_content == fresh_content,
          f"content differs ({restored_content!r} vs {fresh_content!r}); "
          "this would be a content divergence, not a permissions divergence")

    expected_restored, expected_fresh = recipe["expected"]
    if expect == "divergence":
        check(restored_mode == expected_restored,
              f"restored mode {restored_mode}, expected {expected_restored}")
        check(fresh_mode == expected_fresh,
              f"fresh mode {fresh_mode}, expected {expected_fresh}")
        check(restored_mode != fresh_mode, "modes agree; defect not reproduced")
    else:
        check(restored_mode == fresh_mode,
              f"modes disagree ({restored_mode} vs {fresh_mode}); correction absent")

    return {
        "id": identifier,
        "trial": trial,
        "cold_decision": cold["cache_decision"],
        "warm_decision": warm["cache_decision"],
        "warm_execution_id": warm.get("execution_id"),
        "decision": decision["cache_decision"],
        "guards": f"{decision['guards']['passed']}/{decision['guards']['checked']}",
        "reused_execution_id": decision["execution_id"],
        "cold_execution_id": cold["execution_id"],
        "restored_mode": restored_mode,
        "fresh_mode": fresh_mode,
        "content_sha256": hashlib.sha256(restored_content).hexdigest(),
        "expectation": expect,
        "result": "reproduced" if expect == "divergence" else "sound",
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=sorted(RECIPES))
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--json", action="store_true")
    arguments = parser.parse_args()

    unknown = set(arguments.case) - set(RECIPES)
    if unknown:
        sys.exit(f"unknown cases: {sorted(unknown)}")
    if not TRACEJIT.exists():
        sys.exit(f"build the CLI first: {TRACEJIT} is missing")
    if not DRIVER.exists():
        DRIVER.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread",
                        str(DRIVER_SOURCE), "-o", str(DRIVER)], check=True)
    if not DRIVER_SOURCE.exists():
        sys.exit(f"driver source missing: {DRIVER_SOURCE}")

    provenance = {
        "tracejit_sha256": hashlib.sha256(TRACEJIT.read_bytes()).hexdigest(),
        "driver_sha256": hashlib.sha256(DRIVER.read_bytes()).hexdigest(),
        "driver_source_sha256": hashlib.sha256(DRIVER_SOURCE.read_bytes()).hexdigest(),
        "kernel_release": os.uname().release,
        "libc": "glibc",
    }

    failures = []
    results = []
    for identifier in arguments.case:
        recipe = RECIPES[identifier]
        for trial in range(1, arguments.trials + 1):
            try:
                result = run_once(identifier, recipe, trial, arguments.expect)
                results.append(result)
                print(f"{identifier} trial {trial}: restored={result['restored_mode']} "
                      f"fresh={result['fresh_mode']} guards={result['guards']} "
                      f"reused={result['reused_execution_id']} -> {result['result']}")
            except Failure as failure:
                failures.append({"id": identifier, "trial": trial, "error": str(failure)})
                print(f"{identifier} trial {trial}: FAILED - {failure}")

    if arguments.json:
        print(json.dumps({"provenance": provenance, "results": results,
                          "failures": failures}, indent=1))
    if failures:
        print(f"{len(failures)} trial(s) failed")
        raise SystemExit(1)
    print(f"{len(results)} trials passed with expectation={arguments.expect}")
    shutil.rmtree(SCRATCH, ignore_errors=True)


if __name__ == "__main__":
    main()
