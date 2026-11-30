#!/usr/bin/env python3
"""Warm-verification hot-path profile (Research 04, Phase D).

Two questions, measured separately:

1. Where does a warm hit spend its time?  The closure verifier is decomposed into file hashing,
   file stat, metadata probes, directory enumeration, symlink resolution, executable hashing and
   output verification.  Each phase is timed independently over several repetitions.
2. Does parallel hashing help?  File hashing dominates and is I/O- plus SHA-256-bound, so a thread
   pool may overlap read latency.  The parallel variant must produce **the same verdict** as the
   serial verifier on every trial, and it is only adopted if it wins on medians.

No metadata-only shortcut is used anywhere: every file is re-hashed, because size/mtime/inode
equality is not content equality.  A digest cache keyed on metadata is exactly the stale-reuse bug
this harness exists to prevent.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "generations"))

import featurized  # noqa: E402
import workloads  # noqa: E402

TRACEJIT = Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit")


def timed(manifest: dict, workspace: Path, output: Path) -> dict:
    """Serial verifier with per-class timings; mirrors ``featurized.verify`` exactly."""

    timings: dict[str, float] = {}

    def phase(name: str) -> None:
        timings[name] = timings.get(name, 0.0) + (time.perf_counter() - phase.mark)
        phase.mark = time.perf_counter()

    phase.mark = time.perf_counter()  # type: ignore[attr-defined]
    mismatches = 0
    for entry in manifest["closure"]["file"]:
        path = Path(entry["path"])
        if not path.is_file() or featurized.sha256_file(path) != entry["sha256"]:
            mismatches += 1
        signature = featurized._stat_signature(path)
        if (signature.get("mode"), signature.get("size")) != (entry.get("mode"), entry.get("size")):
            mismatches += 1
    phase("file_content_and_stat")
    for entry in manifest["closure"]["executable"]:
        path = Path(entry["path"])
        if not path.is_file() or featurized.sha256_file(path) != entry["sha256"]:
            mismatches += 1
    phase("executable")
    for kind in ("metadata", "symlink_metadata", "directory_open"):
        for entry in manifest["closure"][kind]:
            signature = featurized._stat_signature(Path(entry["path"]))
            expected = {key: value for key, value in entry.items() if key != "path"}
            if signature != expected:
                mismatches += 1
    phase("metadata_negative_and_directory_open")
    for entry in manifest["closure"]["directory_enum"]:
        current = featurized._enumeration(Path(entry["path"]))
        expected = {key: value for key, value in entry.items() if key != "path"}
        if current != expected:
            mismatches += 1
    phase("directory_enumeration")
    for entry in manifest["closure"]["symlink"]:
        path = Path(entry["path"])
        if entry.get("resolved"):
            if __import__("os").path.realpath(path) != entry["resolved"]:
                mismatches += 1
        elif not path.is_symlink() or __import__("os").readlink(path) != entry["target"]:
            mismatches += 1
    phase("symlink")
    if not output.is_file() or manifest["output"]["sha256"] != featurized.sha256_file(output):
        mismatches += 1
    phase("cached_output")
    return {"ok": mismatches == 0, "mismatches": mismatches,
            "seconds": sum(timings.values()), "phases": timings}


def parallel(manifest: dict, workspace: Path, output: Path, workers: int) -> dict:
    started = time.perf_counter()
    files = manifest["closure"]["file"]
    executables = manifest["closure"]["executable"]
    work = [(entry["path"], entry["sha256"]) for entry in files + executables]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        digests = list(pool.map(lambda item: featurized.sha256_file(Path(item[0]))
                                if Path(item[0]).is_file() else None, work))
    bad = sum(1 for (_, expected), actual in zip(work, digests) if expected != actual)
    for entry in files:
        signature = featurized._stat_signature(Path(entry["path"]))
        if (signature.get("mode"), signature.get("size")) != (entry.get("mode"), entry.get("size")):
            bad += 1
    for kind in ("metadata", "symlink_metadata", "directory_open"):
        for entry in manifest["closure"][kind]:
            expected = {key: value for key, value in entry.items() if key != "path"}
            if featurized._stat_signature(Path(entry["path"])) != expected:
                bad += 1
    for entry in manifest["closure"]["directory_enum"]:
        expected = {key: value for key, value in entry.items() if key != "path"}
        if featurized._enumeration(Path(entry["path"])) != expected:
            bad += 1
    if not output.is_file() or manifest["output"]["sha256"] != featurized.sha256_file(output):
        bad += 1
    return {"ok": bad == 0, "mismatches": bad, "seconds": time.perf_counter() - started,
            "workers": workers}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", default="ir")
    parser.add_argument("--subset", default=None)
    parser.add_argument("--reps", type=int, default=9)
    parser.add_argument("--workers", default="2,4,8")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/profile4"))
    args = parser.parse_args(argv)

    log = workloads.fetch_all()
    workload = workloads.prepare(args.workload, log, subset=args.subset)
    import shutil
    root = args.scratch / (args.subset or args.workload)
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    live = root / "live"
    shutil.copytree(workload.tree_a, live)
    output = root / "out" / workload.output_name
    output.parent.mkdir(parents=True)
    cached = root / "cached-output"
    manifest = featurized.capture(TRACEJIT, live, workload.command(live, output),
                                  root / "cache", output)
    shutil.copyfile(output, cached)

    serial, parallel_rows = [], []
    for _ in range(args.reps):
        serial.append(timed(manifest, live, cached))
        for workers in (int(w) for w in args.workers.split(",")):
            parallel_rows.append(parallel(manifest, live, cached, workers))
    # Equivalence: the fast path must reach the same verdict as the contract path.
    from featurized import verify
    contract = verify(manifest, live, cached)
    phase_medians = {}
    for phase in serial[0]["phases"]:
        phase_medians[phase] = statistics.median(row["phases"][phase] for row in serial)
    by_workers = {}
    for workers in (int(w) for w in args.workers.split(",")):
        rows = [row for row in parallel_rows if row["workers"] == workers]
        by_workers[workers] = {"p50_ms": statistics.median(r["seconds"] for r in rows) * 1000,
                               "min_ms": min(r["seconds"] for r in rows) * 1000,
                               "all_ok": all(r["ok"] for r in rows)}
    payload = {"schema": "tracejit.research.generations4.verify-profile/v1",
               "workload": args.workload, "subset": args.subset, "reps": args.reps,
               "verdicts_agree": contract["ok"] == serial[0]["ok"] ==
                                 all(r["ok"] for r in parallel_rows),
               "contract_ok": contract["ok"], "checks": contract["checks"],
               "serial": {"p50_ms": statistics.median(r["seconds"] for r in serial) * 1000,
                          "phases_p50_ms": phase_medians},
               "parallel": by_workers,
               "speedup": {str(w): statistics.median(r["seconds"] for r in serial) /
                           v["p50_ms"] * 1000 for w, v in by_workers.items()},
               "environment": {"python": sys.version.split()[0]}}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    print(json.dumps(payload, indent=2, sort_keys=True)[:2200])
    return 0 if payload["verdicts_agree"] else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
