#!/usr/bin/env python3
"""Phase 13 directory campaign: mechanism isolation, scaling, variants, buffers and name shapes.

Every measurement is a pair of runs of the same command against the same workspace:

  * the first run records (cold discovery),
  * the second run either reuses, deoptimizes or refuses.

The independent oracle is the fixture executed natively. A hit is only counted as correct when the
replayed stdout equals that native result. Reuse that does not reproduce the native answer is
reported as an incorrect hit, not as a speedup.

Usage:
  phase13_directory.py --stage mechanism --out DIR
  phase13_directory.py --stage scaling   --out DIR [--old OLD_BINARY]
  phase13_directory.py --stage variants  --out DIR
  phase13_directory.py --stage buffers   --out DIR
  phase13_directory.py --stage names     --out DIR
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TRACEJIT = ROOT / "target" / "release" / "tracejit"

NAME_STYLES = {
    "short": lambda i: f"f{i}",
    "seven": lambda i: f"f{i:06d}",
    "eleven": lambda i: f"file-{i:06d}",
    "fifteen": lambda i: f"entry-{i:09d}",
    "long": lambda i: "n" * 40 + f"{i:05d}",
}


def build_fixtures(workdir: Path) -> Path:
    source = Path(__file__).resolve().parents[1] / "fixtures" / "dirprobe.c"
    target = workdir / "dirprobe"
    subprocess.run(["cc", "-O2", "-o", str(target), str(source)], check=True, capture_output=True)
    return target


def workspace(root: Path, entries: int, *, style: str = "seven", cluster: int = 6) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    name = NAME_STYLES[style]
    for index in range(entries):
        (root / name(index)).write_bytes(b"x")
    for index in range(cluster):
        (root / f"cluster-{index}.cfg").write_bytes(f"cluster {index}\n".encode())
    (root / "link.txt").symlink_to(name(0))
    return root


def deps(entries: int, count: int = 20, style: str = "seven") -> str:
    limit = max(0, min(count, entries))
    return ",".join(NAME_STYLES[style](index) for index in range(limit))


def environment(cache: Path) -> dict[str, str]:
    return dict(
        os.environ,
        TRACEJIT_CACHE_DIR=str(cache),
        GLIBC_TUNABLES="glibc.malloc.tcache_count=0",
    )


def run(
    engine: Path,
    program: Path,
    arguments: list[str],
    *,
    cwd: Path,
    cache: Path,
    timing: Path | None = None,
):
    env = environment(cache)
    if timing is not None:
        env["TRACEJIT_PHASE_TIMING"] = "1"
        env["TRACEJIT_PHASE_TIMING_PATH"] = str(timing)
    started = time.perf_counter_ns()
    completed = subprocess.run(
        [str(engine), "run", "--admission", "always", "--json", "--", str(program), *arguments],
        cwd=cwd,
        env=env,
        capture_output=True,
    )
    elapsed = time.perf_counter_ns() - started
    report = json.loads(completed.stdout) if completed.stdout else None
    phases = None
    if timing is not None and timing.exists():
        phases = json.loads(timing.read_text())
        timing.unlink()
    return elapsed, completed, report, phases


def native(program: Path, arguments: list[str], *, cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run([str(program), *arguments], cwd=cwd, capture_output=True)


def evidence(tag: str, entries: int, style: str = "seven"):
    base = Path(tempfile.mkdtemp(prefix=f"p13-{tag}-"))
    directory = workspace(base / "ws", entries, style=style)
    arguments = [
        "--dir",
        ".",
        "--deps",
        deps(entries, style=style),
        "--work",
        "20000",
        "--out",
        str(base / "out.txt"),
    ]
    return base, directory, arguments


def summarize(report: dict | None, completed: subprocess.CompletedProcess) -> dict:
    if report is None:
        return {
            "decision": None,
            "exit": completed.returncode,
            "stderr": completed.stderr.decode()[:400],
        }
    guards = report.get("guards") or {}
    failure = guards.get("failure")
    return {
        "decision": report["cache_decision"],
        "exit": report["exit_code"],
        "failure": failure["reason"] if failure else None,
        "guards": guards.get("checked"),
        "deps": report["dependency_count"],
        "stdout_sha": hashlib.sha256(bytes(report["stdout_bytes"])).hexdigest()[:16],
    }


def transcript(engine: Path, directory: Path, cache: Path) -> dict | None:
    explained = subprocess.run(
        [str(engine), "explain", "--json"],
        cwd=directory,
        env=environment(cache),
        capture_output=True,
    )
    if not explained.stdout:
        return None
    stored = json.loads(explained.stdout)
    for effect in stored["effects"]:
        read = effect.get("effect", {}).get("Read")
        if not read or "DirectoryEnumerated" not in read:
            continue
        record = read["DirectoryEnumerated"]
        return {
            "calls": [
                {"requested": request["requested"], "bytes": len(request["returned"])}
                for request in record["requests"]
            ],
            "inode": (record.get("fingerprint") or {}).get("ino"),
        }
    return None


def stage_mechanism(engine: Path, program: Path, out: Path) -> None:
    rows = []
    for entries in (100, 500, 800, 852, 902, 1000, 2000, 10000):
        base, directory, arguments = evidence("mech", entries)
        cache = base / "cache"
        oracle = native(program, arguments, cwd=directory)
        record = {"entries": entries, "runs": []}
        for _ in range(3):
            elapsed, completed, report, _ = run(engine, program, arguments, cwd=directory, cache=cache)
            record["runs"].append({**summarize(report, completed), "ns": elapsed})
        record["native"] = oracle.stdout.decode().strip()
        record["warm_matches_native"] = record["runs"][1].get("stdout_sha") == hashlib.sha256(
            oracle.stdout
        ).hexdigest()[:16]
        record["transcript"] = transcript(engine, directory, cache)
        rows.append(record)
        print(json.dumps(record), flush=True)
    (out / "mechanism.json").write_text(json.dumps(rows, indent=1))


def stage_scaling(engine: Path, program: Path, out: Path, old: Path | None) -> None:
    rows = []
    for entries in (100, 500, 1000, 2000, 10000):
        for label, candidate in (("repaired", engine), ("original", old)):
            if candidate is None:
                continue
            base, directory, arguments = evidence(f"scale-{label}", entries)
            cache = base / "cache"
            timing = base / "phases.json"
            native_started = time.perf_counter_ns()
            oracle = native(program, arguments, cwd=directory)
            native_ns = time.perf_counter_ns() - native_started
            cold_ns, cold_completed, cold, _ = run(
                candidate, program, arguments, cwd=directory, cache=cache, timing=timing
            )
            warm_ns, warm_completed, warm, phases = run(
                candidate, program, arguments, cwd=directory, cache=cache, timing=timing
            )
            footprint = sum(path.stat().st_size for path in cache.rglob("*") if path.is_file())
            warm_out = bytes(warm["stdout_bytes"]) if warm else None
            rows.append(
                {
                    "entries": entries,
                    "engine": label,
                    "decisions": [
                        summarize(cold, cold_completed)["decision"],
                        summarize(warm, warm_completed)["decision"],
                    ],
                    "failure": summarize(warm, warm_completed)["failure"],
                    "native_ns": native_ns,
                    "cold_ns": cold_ns,
                    "warm_ns": warm_ns,
                    "directory_validation_ns": (phases or {}).get("guard_validation_ns"),
                    "guards": summarize(warm, warm_completed)["guards"],
                    "cache_bytes": footprint,
                    "warm_matches_native": warm_out == oracle.stdout,
                    "native_rss_kb": None,
                }
            )
            print(json.dumps(rows[-1]), flush=True)
    (out / "scaling.json").write_text(json.dumps(rows, indent=1))


def two_run_row(engine: Path, program: Path, base: Path, directory: Path, arguments, cache: Path):
    _, _, first, _ = run(engine, program, arguments, cwd=directory, cache=cache)
    elapsed, completed, second, _ = run(engine, program, arguments, cwd=directory, cache=cache)
    oracle = native(program, arguments, cwd=directory)
    summary = summarize(second, completed)
    summary["warm_ns"] = elapsed
    summary["cold_decision"] = summarize(first, None)["decision"] if first else None
    summary["warm_matches_native"] = (
        second is not None and bytes(second["stdout_bytes"]) == oracle.stdout
    )
    return summary


def stage_variants(engine: Path, program: Path, out: Path) -> None:
    rows = []
    entries = 2000
    for variant in ("V0", "V1", "V2", "V3"):
        repetitions = []
        for _ in range(5):
            base, directory, _ = evidence(f"var-{variant}", entries)
            output = str(base / "out.txt")
            arguments = {
                "V0": ["--dir", ".", "--deps", deps(entries), "--work", "20000", "--out", output],
                "V1": ["--deps", deps(entries), "--work", "20000", "--out", output],
                "V2": ["--dir", ".", "--work", "20000", "--out", output],
                "V3": [
                    "--deps",
                    deps(entries, 120),
                    "--work",
                    "20000",
                    "--out",
                    output,
                ],
            }[variant]
            repetitions.append(
                two_run_row(engine, program, base, directory, arguments, base / "cache")
            )
        rows.append({"variant": variant, "entries": entries, "repetitions": repetitions})
        print(json.dumps(rows[-1]), flush=True)
    (out / "variants.json").write_text(json.dumps(rows, indent=1))


def stage_buffers(engine: Path, program: Path, out: Path) -> None:
    rows = []
    entries = 2000
    for capacity in (256, 1024, 4096, 16384, 32768, 65536):
        base, directory, arguments = evidence(f"buf-{capacity}", entries)
        arguments = [
            "--dir",
            ".",
            "--buf",
            str(capacity),
            "--deps",
            deps(entries),
            "--work",
            "20000",
            "--out",
            str(base / "out.txt"),
        ]
        row = two_run_row(engine, program, base, directory, arguments, base / "cache")
        rows.append({"capacity": capacity, **row})
        print(json.dumps(rows[-1]), flush=True)
    (out / "buffers.json").write_text(json.dumps(rows, indent=1))


def stage_names(engine: Path, program: Path, out: Path) -> None:
    rows = []
    entries = 2000
    for style in NAME_STYLES:
        base, directory, _ = evidence(f"name-{style}", entries, style=style)
        arguments = [
            "--dir",
            ".",
            "--deps",
            deps(entries, style=style),
            "--work",
            "20000",
            "--out",
            str(base / "out.txt"),
        ]
        row = two_run_row(engine, program, base, directory, arguments, base / "cache")
        rows.append({"style": style, "name_bytes": len(NAME_STYLES[style](0)), **row})
        print(json.dumps(rows[-1]), flush=True)
    (out / "names.json").write_text(json.dumps(rows, indent=1))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--stage", required=True)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tracejit", type=Path, default=TRACEJIT)
    parser.add_argument("--old", type=Path)
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    program = build_fixtures(Path(tempfile.mkdtemp(prefix="p13-fixtures-")))
    stages = {
        "mechanism": lambda: stage_mechanism(options.tracejit, program, options.out),
        "scaling": lambda: stage_scaling(options.tracejit, program, options.out, options.old),
        "variants": lambda: stage_variants(options.tracejit, program, options.out),
        "buffers": lambda: stage_buffers(options.tracejit, program, options.out),
        "names": lambda: stage_names(options.tracejit, program, options.out),
    }
    stages[options.stage]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
