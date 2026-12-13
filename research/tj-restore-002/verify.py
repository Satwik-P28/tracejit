#!/usr/bin/env python3
"""TJ-RESTORE-002: independent correctness checks for the restore elision.

This does not read the branch's tests. It drives the release binary, then reads the cache
database and the content-addressed store directly, and compares them with the destination
file on disk and with an independently computed BLAKE3 digest.

Checks, all with `--elide-identical-restore` on:

  C1  a hit reports `elided_outputs` above zero (the phase-timing record and the JSON report);
  C2  a following identical invocation still hits, with the output left in place;
  C3  the destination's content digest equals the digest the cache record stores for it, and
      the store's object for that digest holds the same bytes.

Usage: python3 research/tj-restore-002/verify.py [--output FILE]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

from blake3 import blake3

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "research" / "tj-restore-001" / "workload.c"
BINARY = ROOT / "target" / "release" / "tracejit"
SESSION_ROOT = ROOT / ".tjrestore002" / "verify"
BLOCKS = 256
BUFFER = 65536


def build_workload(destination: Path) -> None:
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(SOURCE), "-o", str(destination)],
        check=True,
    )


def invoke(work: Path, workload: Path, cache: Path, phase: Path, elide: bool) -> dict:
    env = {
        "HOME": os.environ.get("HOME", "/root"),
        "LC_ALL": "C",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "TRACEJIT_CACHE_DIR": str(cache),
        "TRACEJIT_PHASE_TIMING": "1",
        "TRACEJIT_PHASE_TIMING_PATH": str(phase),
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
    }
    command = [str(BINARY), "run", "--admission", "always", "--json"]
    if elide:
        command.append("--elide-identical-restore")
    command += ["--", str(workload), "input.bin", "output.bin"]
    completed = subprocess.run(
        command, cwd=work, env=env, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if completed.returncode != 0:
        raise RuntimeError(
            f"{' '.join(command)} exited {completed.returncode}: "
            f"{completed.stderr.decode(errors='replace')}"
        )
    report = json.loads(completed.stdout)
    # The binary writes the phase-timing file on the reuse path only, so the cold run has none.
    timings = json.loads(phase.read_text()) if phase.is_file() else None
    return {"report": report, "phases": timings}


def latest_record(cache: Path) -> dict:
    database = cache / "db.sqlite3"
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as connection:
        row = connection.execute(
            "SELECT record_json FROM executions ORDER BY CAST(updated_unix_ms AS INTEGER) DESC,"
            " rowid DESC LIMIT 1"
        ).fetchone()
    if row is None:
        raise RuntimeError("no record in the cache database")
    return json.loads(row[0])


def hash_hex(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(f"{int(byte):02x}" for byte in value)
    raise RuntimeError(f"unexpected hash encoding: {value!r}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parent / "correctness.json")
    args = parser.parse_args()

    if not BINARY.is_file():
        print(f"missing release binary {BINARY}", file=sys.stderr)
        return 2
    if SESSION_ROOT.exists():
        shutil.rmtree(SESSION_ROOT)
    work = SESSION_ROOT / "work"
    cache = SESSION_ROOT / "cache"
    work.mkdir(parents=True)
    cache.mkdir(parents=True)
    workload = SESSION_ROOT / "workload"
    build_workload(workload)
    input_bytes = bytes((index * 7 + 11) % 251 for index in range(BUFFER))
    (work / "input.bin").write_bytes(input_bytes)
    output = work / "output.bin"
    phase = SESSION_ROOT / "phases.json"
    expected_bytes = input_bytes * BLOCKS
    expected_blake3 = blake3(expected_bytes).hexdigest()
    expected_sha256 = hashlib.sha256(expected_bytes).hexdigest()

    results: dict[str, dict] = {}

    cold = invoke(work, workload, cache, phase, elide=True)
    results["cold"] = {
        "kind": cold["report"]["kind"],
        "phase_timing_file_written": cold["phases"] is not None,
    }
    if cold["report"]["kind"] != "Executed":
        raise RuntimeError(f"the cold run was not executed: {cold['report']}")
    if hashlib.sha256(output.read_bytes()).hexdigest() != expected_sha256:
        raise RuntimeError("the cold output is not the expected bytes")

    record = latest_record(cache)
    artifact = next(
        (a for a in record["outputs"] if Path(a["path"]).name == "output.bin"), None
    )
    if artifact is None:
        raise RuntimeError("the record names no output.bin")
    if artifact["kind"] != "File":
        raise RuntimeError(f"the recorded output kind is {artifact['kind']}")
    recorded_digest = hash_hex(artifact["content"])
    object_path = cache / "objects" / recorded_digest
    object_bytes = object_path.read_bytes()
    c3 = {
        "recorded_content_digest": recorded_digest,
        "independent_blake3_of_expected_bytes": expected_blake3,
        "cas_object_present": object_path.is_file(),
        "cas_object_blake3": blake3(object_bytes).hexdigest(),
        "cas_object_equals_destination": object_bytes == output.read_bytes(),
        "destination_blake3_after_cold": blake3(output.read_bytes()).hexdigest(),
    }

    first = invoke(work, workload, cache, phase, elide=True)
    inode_before = output.stat().st_ino
    first_phase = dict(first["phases"])
    results["hit1"] = {
        "kind": first["report"]["kind"],
        "elided_outputs": first_phase.get("elided_outputs"),
        "compared_outputs": first_phase.get("compared_outputs"),
        "materialized_outputs": first_phase.get("materialized_outputs"),
        "cas_restore_ns": first_phase.get("cas_restore_ns"),
        "destination_blake3": blake3(output.read_bytes()).hexdigest(),
        "inode": output.stat().st_ino,
    }

    second = invoke(work, workload, cache, phase, elide=True)
    second_phase = dict(second["phases"])
    results["hit2"] = {
        "kind": second["report"]["kind"],
        "elided_outputs": second_phase.get("elided_outputs"),
        "cas_restore_ns": second_phase.get("cas_restore_ns"),
        "inode": output.stat().st_ino,
        "inode_preserved_from_hit1": output.stat().st_ino == inode_before,
        "destination_blake3": blake3(output.read_bytes()).hexdigest(),
        "destination_matches_recorded_digest": blake3(output.read_bytes()).hexdigest() == recorded_digest,
        "destination_matches_expected_bytes": output.read_bytes() == expected_bytes,
        "recorded_mode": artifact.get("unix_mode"),
        "actual_mode": output.stat().st_mode & 0o7777,
        "recorded_mtime_ns": artifact.get("unix_modified_ns"),
        "actual_mtime_ns": output.stat().st_mtime_ns,
    }

    checks = {
        "C1_hit_reports_elided_outputs_above_zero": (results["hit1"]["elided_outputs"] or 0) > 0,
        "C2_second_identical_run_still_hits": results["hit2"]["kind"] == "Reused",
        "C2_second_hit_also_elided": (results["hit2"]["elided_outputs"] or 0) > 0,
        "C3_recorded_digest_equals_independent_blake3": c3["recorded_content_digest"] == expected_blake3,
        "C3_cas_object_present_and_digest_matches": c3["cas_object_present"]
        and c3["cas_object_blake3"] == recorded_digest,
        "C3_destination_matches_recorded_digest": results["hit2"]["destination_matches_recorded_digest"],
        "C3_destination_matches_expected_bytes": results["hit2"]["destination_matches_expected_bytes"],
        "C3_mode_matches_record": results["hit2"]["recorded_mode"] == results["hit2"]["actual_mode"],
        "C3_mtime_matches_record": results["hit2"]["recorded_mtime_ns"] == results["hit2"]["actual_mtime_ns"],
    }
    payload = {
        "host": platform.node(),
        "kernel": platform.release(),
        "binary_sha256": hashlib.sha256(BINARY.read_bytes()).hexdigest(),
        "output_bytes": len(expected_bytes),
        "expected_sha256": expected_sha256,
        "results": results,
        "record_check": c3,
        "checks": checks,
        "all_checks_pass": all(checks.values()),
    }
    args.output.write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps(payload, indent=2))
    return 0 if payload["all_checks_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
