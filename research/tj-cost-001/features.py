#!/usr/bin/env python3
"""Extract host-independent features for every workload used by TJ-ADMIT-001 and TJ-ADMIT-002.

Frozen with `PROTOCOL.md`. Each command is recorded once with `--admission always` in a fresh cache,
and the record's own metadata is read: dependency count, effect counts (reads, writes, controls),
stdout and stderr byte counts, and the declared output files' byte sizes. The timing of this pass is
discarded; only structural quantities are kept.

The features are claimed to be host-independent because they count the program's effects, not the
host's speed. One host extracts them, and the protocol treats a difference on another kernel as a
limitation, not a correction.

Writes research/tj-cost-001/evidence/features.json.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = Path(__file__).resolve().parent / "evidence"
TRACEJIT = ROOT / "target/release/tracejit"


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def record(workload: str, study: str, argv: list[str], directory: Path, inputs: list[str]) -> dict:
    cache = directory / "cache"
    environment = dict(os.environ)
    environment["TRACEJIT_CACHE_DIR"] = str(cache)
    environment.pop("TRACEJIT_ADMISSION", None)
    completed = subprocess.run(
        [str(TRACEJIT), "run", "--admission", "always", "--json", "--"] + argv,
        cwd=directory,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if not completed.stdout.strip().startswith(b"{"):
        raise SystemExit(f"{workload}: no JSON report: {completed.stderr.decode('utf-8', 'replace')[:300]}")
    report = json.loads(completed.stdout)
    effects = report.get("effect_counts") or {}
    outputs = {}
    for name in ("out.bin",):
        path = directory / name
        if path.exists():
            outputs[name] = path.stat().st_size
    input_bytes = 0
    for name in inputs:
        path = directory / name
        if path.exists():
            input_bytes += path.stat().st_size
    stdout_bytes = len(bytes(report.get("stdout_bytes") or []))
    stderr_bytes = len(bytes(report.get("stderr_bytes") or []))
    restore_files = len(outputs) + (1 if stdout_bytes else 0) + (1 if stderr_bytes else 0)
    return {
        "workload": workload,
        "study": study,
        "argv": argv,
        "dependency_count": report.get("dependency_count"),
        "reads": effects.get("reads", 0),
        "writes": effects.get("writes", 0),
        "controls": effects.get("controls", 0),
        "tracing_events": effects.get("reads", 0) + effects.get("writes", 0) + effects.get("controls", 0),
        "stdout_bytes": stdout_bytes,
        "stderr_bytes": stderr_bytes,
        "output_files": outputs,
        "input_bytes": input_bytes,
        "output_bytes": stdout_bytes + stderr_bytes + sum(outputs.values()),
        "restore_files": restore_files,
        "restore_bytes": stdout_bytes + stderr_bytes + sum(outputs.values()),
        "cache_decision": report.get("cache_decision"),
        "classification": report.get("classification"),
    }


def extract_tj2(workspace: Path) -> list[dict]:
    module = load("tj2_measure", ROOT / "research/tj-admit-002/measure_host.py")
    build = workspace / "tj2"
    build.mkdir()
    module.build(build)
    rows = []
    for spec in module.HOLDOUT + module.CALIBRATION:
        directory = workspace / f"tj2-{spec['name']}"
        directory.mkdir()
        for name in module.FILES:
            shutil.copy2(build / name, directory / name)
        # Dependency volume is the bytes the command line actually names, plus the fixed input
        # the two custom readers open by name.
        extras = {"ho-digest-3m": ["digest.bin"], "ho-copy-2m": ["copy.bin"]}.get(spec["name"], [])
        inputs = [item for item in spec["argv"] if (build / item).is_file()] + extras
        rows.append(record(f"tj2:{spec['name']}", "tj-admit-002", spec["argv"], directory, inputs))
    return rows


def extract_tj1(workspace: Path) -> list[dict]:
    e2e = load("tj1_e2e", ROOT / "research/tj-admit-001/e2e_admission.py")
    cal = load("tj1_cal", ROOT / "research/tj-admit-001/calibrate_host.py")
    rows = []

    e2e_ws = workspace / "e2e"
    e2e_ws.mkdir()
    e2e.build(e2e_ws)
    for spec in e2e.workload_specs(e2e_ws):
        directory = workspace / f"tj1e2e-{spec['name']}"
        directory.mkdir()
        for name in ("small.txt", "big.txt", "spin", "writer"):
            shutil.copy2(e2e_ws / name, directory / name)
        rows.append(
            record(
                f"tj1e2e:{spec['name']}",
                "tj-admit-001 e2e",
                spec["argv"],
                directory,
                [item for item in spec["argv"] if (e2e_ws / item).is_file()],
            )
        )

    cal_ws = workspace / "cal"
    cal_ws.mkdir()
    cal.build(cal_ws)
    for spec in cal.rows(cal_ws):
        directory = workspace / f"tj1cal-{spec['name']}"
        directory.mkdir()
        for name in ("medium.txt", "spin-s", "spin-l", "writer"):
            shutil.copy2(cal_ws / name, directory / name)
        rows.append(
            record(
                f"tj1cal:{spec['name']}",
                "tj-admit-001 calibration",
                spec["argv"],
                directory,
                [item for item in spec["argv"] if (cal_ws / item).is_file()],
            )
        )
    return rows


def main() -> int:
    if not TRACEJIT.exists():
        print(f"no tracejit at {TRACEJIT}")
        return 2
    workspace = ROOT / ".tj-cost-features"
    if workspace.exists():
        shutil.rmtree(workspace)
    workspace.mkdir()
    try:
        rows = extract_tj2(workspace) + extract_tj1(workspace)
    finally:
        shutil.rmtree(workspace, ignore_errors=True)
    payload = {
        "study": "TJ-COST-001",
        "tracejit_sha256": hashlib.sha256(TRACEJIT.read_bytes()).hexdigest(),
        "host": {
            "cpu_model": next(
                (line.split(":", 1)[1].strip() for line in open("/proc/cpuinfo") if line.startswith("model name")),
                "",
            ),
            "kernel": os.uname().release,
            "cpus": os.cpu_count(),
        },
        "note": "structural quantities only; the timing of this pass is discarded",
        "rows": rows,
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "features.json").write_text(json.dumps(payload, indent=2) + "\n")
    for row in rows:
        print(
            f"{row['workload']:24} deps {row['dependency_count']:3} events {row['tracing_events']:4} "
            f"in {row['input_bytes']:9} out {row['output_bytes']:9} files {row['restore_files']} "
            f"{row['classification']}"
        )
    print(f"wrote {EVIDENCE / 'features.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
