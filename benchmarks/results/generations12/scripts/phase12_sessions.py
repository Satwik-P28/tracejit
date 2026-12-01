#!/usr/bin/env python3
"""Session-level arms on a stable workload, plus the directory-guard bracket and Stage D prediction.

A5 (TraceJIT batch) cannot be interleaved with external mutations, so it is measured only where a
batch is legitimate: a sequence of invocations whose inputs do not change. The same applies to the
declared-input session arm. Both are compared on total wall time for the same 30 invocations, with
the per-invocation CLI arms as the reference point.

The research binary is used for A5 because the batch interface only exists on the research line
(f6b8462). That is stated in the report rather than hidden: it is the same engine family, a
different build, and it is labelled as such in every row.

Usage: phase12_sessions.py --out DIR --fixture P --tracejit P --research P --baseline P
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase12_campaign as campaign  # noqa: E402


def stable_workspace(files: int, deps: int, work: int, seed: int) -> tuple[campaign.Config, Path]:
    config = campaign.Config(f"stable-{files}-{deps}", files, deps, work, 30, 0.0, [], 1)
    root = Path(tempfile.mkdtemp(prefix=f"p12-session-{files}-"))
    campaign.build_workspace(root / "ws", config, random.Random(f"stable:{seed}"))
    return config, root


def timed(command: list[str], *, cwd: Path, env: dict, stdin: bytes | None = None) -> tuple[int, float]:
    started = time.perf_counter_ns()
    completed = subprocess.run(
        command, cwd=cwd, env=env, input=stdin, capture_output=True
    )
    return completed.returncode, time.perf_counter_ns() - started


def session_arms(files: int, deps: int, work: int, *, fixture: Path, tracejit: Path,
                 research: Path, baseline: Path, repetitions: int = 3) -> dict:
    invocations = 30
    rows: dict[str, list[float]] = {}
    config, root = stable_workspace(files, deps, work, 1)
    workspace = root / "ws"
    artifact = root / "out.txt"
    arguments = campaign.measurement_arguments(workspace, config, artifact)
    dependencies = campaign.dependency_names(deps)
    environment = dict(os.environ, GLIBC_TUNABLES="glibc.malloc.tcache_count=0")

    # A10: native, one process per invocation.
    def native() -> None:
        for _ in range(invocations):
            timed([str(fixture), *arguments], cwd=workspace, env=environment)

    # A4: TraceJIT CLI, one process per invocation, warm cache.
    def tracejit_cli() -> None:
        for _ in range(invocations):
            timed(
                [str(tracejit), "run", "--admission", "always", "--",
                 str(fixture), *arguments],
                cwd=workspace,
                env=dict(environment, TRACEJIT_CACHE_DIR=str(root / "tj-cache")),
            )

    # A1s: declared-input session, one process for the whole sequence.
    requests = [
        json.dumps({
            "argv": [str(fixture), *arguments],
            "cwd": str(workspace),
            "inputs": dependencies,
            "optional": ["config.cfg", "probe.txt"],
            "dir_names": ["."],
        }) + "\n"
        for _ in range(invocations)
    ]
    payload = "".join(requests).encode()

    def declared_session() -> None:
        timed(
            [str(baseline), "session", "--cache", str(root / "declared-cache")],
            cwd=workspace, env=environment, stdin=payload,
        )

    def declared_cli() -> None:
        for _ in range(invocations):
            command = [str(baseline), "run", "--cache", str(root / "declared-cli"), "--replay-streams"]
            for dep in dependencies:
                command += ["--input", dep]
            command += ["--optional", "config.cfg", "--optional", "probe.txt", "--dir-names", "."]
            command += ["--", str(fixture), *arguments]
            timed(command, cwd=workspace, env=environment)

    # A5: TraceJIT batch, research build, one process for the whole sequence.
    manifest = {
        "version": 1,
        "requests": [
            {"command": [str(fixture), *arguments], "cwd": str(workspace),
             "reuse": "conditional"}
            for _ in range(invocations)
        ],
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest))

    def tracejit_batch() -> None:
        timed(
            [str(research), "batch", str(manifest_path), "--out-dir", str(root / "batch-out")],
            cwd=workspace,
            env=dict(environment, TRACEJIT_CACHE_DIR=str(root / "batch-cache")),
        )

    for name, function, warmup in (
        ("A0_native", native, False),
        ("A4_tracejit_cli", tracejit_cli, True),
        ("A1s_declared_session", declared_session, True),
        ("A1c_declared_cli", declared_cli, True),
        ("A5_tracejit_batch", tracejit_batch, True),
    ):
        cache_dirs = [
            root / "tj-cache", root / "declared-cache", root / "declared-cli",
            root / "batch-cache", root / "batch-out",
        ]
        for cache in cache_dirs:
            shutil.rmtree(cache, ignore_errors=True)
        if warmup:
            function()  # cold sequence: discovery and cache construction are paid once
        samples = []
        for _ in range(repetitions):
            status, elapsed = _measure(function)
            samples.append(elapsed)
            if status != 0:
                samples.append(-1)
        rows[name] = [round(value / 1e6, 2) for value in samples]

    shutil.rmtree(root, ignore_errors=True)
    return {
        "files": files,
        "deps": deps,
        "work": work,
        "invocations": invocations,
        "median_total_ms": {name: statistics.median(values) for name, values in rows.items()},
        "samples_ms": rows,
    }


def _measure(function) -> tuple[int, float]:
    started = time.perf_counter_ns()
    try:
        function()
    except subprocess.CalledProcessError:
        return 1, time.perf_counter_ns() - started
    return 0, time.perf_counter_ns() - started


def directory_bracket(fixture: Path, tracejit: Path) -> list[dict]:
    results = []
    for files in (700, 850, 900, 950, 980, 1000, 1024, 1100):
        config = campaign.Config(f"n{files}", files, 20, 2_000_000, 2, 0.0, [], 1)
        root = Path(tempfile.mkdtemp(prefix=f"p12-bracket-{files}-"))
        campaign.build_workspace(root / "ws", config, random.Random("bracket"))
        environment = dict(
            os.environ,
            TRACEJIT_CACHE_DIR=str(root / "cache"),
            GLIBC_TUNABLES="glibc.malloc.tcache_count=0",
        )
        arguments = campaign.measurement_arguments(root / "ws", config, root / "out.txt")
        command = [str(tracejit), "run", "--admission", "always", "--json", "--",
                   str(fixture), *arguments]
        decisions = []
        for _ in range(2):
            completed = subprocess.run(command, capture_output=True, cwd=root / "ws", env=environment)
            report = json.loads(completed.stdout)
            decisions.append(report["cache_decision"])
        entries = len(list((root / "ws").iterdir()))
        results.append({"files": files, "entries": entries, "decisions": decisions})
        print(f"bracket entries={entries}: {decisions}", flush=True)
        shutil.rmtree(root, ignore_errors=True)
    return results


def prediction(stage_b: Path, stage_c: Path) -> dict:
    """Expected cost = pH + (1-p)(N + M), fitted on Stage B, scored on Stage C without refitting."""
    b = json.loads(stage_b.read_text())
    c = json.loads(stage_c.read_text())
    fitted = {}
    for row in b["rows"]:
        if row["arm"] != "A4_tracejit_cli" or row["hit_rate"] == 0:
            continue
        fitted[row["config"]] = {
            "p": row["hit_rate"],
            "H": row["median_hit_ms"],
            "N": row["median_miss_ms"],
            "mean": row["mean_invocation_ms"],
        }
    native = {row["config"]: row["mean_invocation_ms"] for row in b["rows"] if row["arm"] == "A0_native"}
    scored = []
    for row in c["rows"]:
        if row["arm"] != "A4_tracejit_cli" or row["config"] not in fitted:
            continue
        model = fitted[row["config"]]
        # A miss costs the trace, not the native run: M = observed miss - native.
        overhead = model["N"] - native[row["config"]]
        predicted = model["p"] * model["H"] + (1 - model["p"]) * (native[row["config"]] + overhead)
        scored.append({
            "config": row["config"],
            "predicted_ms": round(predicted, 3),
            "observed_ms": row["mean_invocation_ms"],
            "error_pct": round(100 * (predicted - row["mean_invocation_ms"]) / row["mean_invocation_ms"], 1),
            "parameters": model,
        })
    return {"fitted_from": str(stage_b), "scored_on": str(stage_c), "rows": scored}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--tracejit", required=True, type=Path)
    parser.add_argument("--research", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--stage-b", type=Path)
    parser.add_argument("--stage-c", type=Path)
    arguments = parser.parse_args()
    arguments.out.mkdir(parents=True, exist_ok=True)

    bracket = directory_bracket(arguments.fixture, arguments.tracejit)
    (arguments.out / "directory-guard-bracket.json").write_text(json.dumps(bracket, indent=1))

    sessions = []
    for files, deps, work in ((100, 5, 2_000_000), (500, 20, 20_000_000), (2000, 100, 20_000_000)):
        result = session_arms(
            files, deps, work, fixture=arguments.fixture, tracejit=arguments.tracejit,
            research=arguments.research, baseline=arguments.baseline,
        )
        sessions.append(result)
        print(json.dumps(result["median_total_ms"]), flush=True)
    (arguments.out / "session-arms.json").write_text(json.dumps(sessions, indent=1))

    if arguments.stage_b and arguments.stage_c:
        result = prediction(arguments.stage_b, arguments.stage_c)
        (arguments.out / "prediction.json").write_text(json.dumps(result, indent=1))
        print(json.dumps(result["rows"], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
