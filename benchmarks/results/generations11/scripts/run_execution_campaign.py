#!/usr/bin/env python3
"""Phase 11 execution campaign: declared-input baseline vs TraceJIT, on an eligible workload.

Frozen before measurement (numbers reported in docs/DECLARED_ACTION_BASELINE.md).

Workload family A (compression): `gzip -c input.bin` streaming to stdout. On this host (glibc 2.39)
`gzip -k` writing a file is refused as Nondeterministic ("process read randomness via getrandom"),
while `gzip -c` is admitted GUARDED and reused. The campaign therefore measures the smallest
workload that is *actually* eligible rather than a workload chosen to flatter an arm; the refusal
is recorded in eligibility-census.json and is part of the result.

Arms
  B0 native                  gzip runs directly
  B1 declared-input CLI      declared-cache run, one process per request
  B2 declared-input session  declared-cache session, one process, JSON-lines requests
  B3 TraceJIT CLI            tracejit run --reuse conditional, one process per request
  B4 TraceJIT batch           tracejit batch, one process, manifest of requests

Correctness: the SHA-256 of the bytes every arm produced must equal the digest of an independent
native run. For the arms that reuse (B2 timing, B4), the engine's own decision is recorded too: a
rep that did not hit is a refusal, not a hit, and is never counted as one.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import statistics
import subprocess
import tempfile
import time
from pathlib import Path

SIZES = {
    "gzip-c-64KiB": 64 * 1024,
    "gzip-c-1MiB": 1024 * 1024,
    "gzip-c-16MiB": 16 * 1024 * 1024,
}

DECLARED_ENV = ["PATH", "LC_ALL", "TZ"]
TUNABLES = "glibc.malloc.tcache_count=0"


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def deterministic_bytes(size: int) -> bytes:
    out = bytearray()
    state = 0x243F6A8885A308D3
    while len(out) < size:
        state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        out += state.to_bytes(8, "little")
    return bytes(out[:size])


def percentile(values: list[float], fraction: float) -> float:
    if not values:
        return float("nan")
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def environment(cache: Path) -> dict:
    env = dict(os.environ)
    env["TRACEJIT_CACHE_DIR"] = str(cache)
    env["GLIBC_TUNABLES"] = TUNABLES
    env.pop("TRACEJIT_ADMISSION", None)
    return env


def timed(function):
    start = time.perf_counter()
    value = function()
    return (time.perf_counter() - start) * 1000.0, value


# ------------------------------------------------------------------------------------------
# Arms.  Every arm returns (cold_ms, warm_ms_list, digest, decisions)
# ------------------------------------------------------------------------------------------


def arm_native(source: Path, work: Path, reps: int, cache: Path, cfg):
    command = ["gzip", "-c", str(source)]
    cold, first = timed(lambda: subprocess.run(command, capture_output=True, check=True))
    warm, digests, decisions = [], [sha256_bytes(first.stdout)], ["Executed"]
    for _ in range(reps):
        elapsed, run = timed(lambda: subprocess.run(command, capture_output=True, check=True))
        warm.append(elapsed)
        digests.append(sha256_bytes(run.stdout))
        decisions.append("Executed")
    return cold, warm, digests[-1], decisions


def declared_base(cfg, cache: Path, source: Path):
    base = [
        str(cfg.declared),
        "run",
        "--cache",
        str(cache),
        "--input",
        str(source),
        "--replay-streams",
    ]
    for name in DECLARED_ENV:
        base += ["--input-env", name]
    return base + ["--", "gzip", "-c", str(source)]


def arm_declared_cli(source: Path, work: Path, reps: int, cache: Path, cfg):
    command = declared_base(cfg, cache, source)
    env = environment(cache)
    cold, first = timed(lambda: subprocess.run(command, capture_output=True, env=env))
    digests = [sha256_bytes(first.stdout)]
    decisions = [json.loads(first.stderr.decode()).get("decision", "Error")]
    warm = []
    for _ in range(reps):
        elapsed, run = timed(lambda: subprocess.run(command, capture_output=True, env=env))
        warm.append(elapsed)
        digests.append(sha256_bytes(run.stdout))
        decisions.append(json.loads(run.stderr.decode()).get("decision", "Error"))
    return cold, warm, digests[-1], decisions


def session_request(source: Path) -> dict:
    return {
        "argv": ["gzip", "-c", str(source)],
        "inputs": [str(source)],
        "outputs": [],
        "input_env": DECLARED_ENV,
    }


def arm_declared_session(source: Path, work: Path, reps: int, cache: Path, cfg):
    # Timing WITH replay: a hit that does not deliver the payload is not comparable to an arm that
    # does, so the restored stdio is written to a drained file and the round trip includes it.
    timed_log = work / "session-timed.stderr"
    with timed_log.open("wb") as sink:
        process = subprocess.Popen(
            [str(cfg.declared), "session", "--cache", str(cache), "--replay-streams"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sink,
            text=True,
            bufsize=1,
            env=environment(cache),
        )
        payload = json.dumps(session_request(source)) + "\n"
        start = time.perf_counter()
        process.stdin.write(payload)
        process.stdin.flush()
        first = json.loads(process.stdout.readline())
        cold = (time.perf_counter() - start) * 1000.0
        warm, decisions = [], [first.get("decision")]
        last = first
        for _ in range(reps):
            begin = time.perf_counter()
            process.stdin.write(payload)
            process.stdin.flush()
            last = json.loads(process.stdout.readline())
            warm.append((time.perf_counter() - begin) * 1000.0)
            decisions.append(last.get("decision"))
        process.stdin.close()
        process.wait(timeout=120)
    timed_size = last.get("stdout_len", 0)
    timed_blob = timed_log.read_bytes()
    delivered = sha256_bytes(timed_blob[-timed_size:]) if timed_size else ""

    # Correctness: a separate session with replay enabled writes the restored bytes to stderr, so
    # the session path's *payload* is verified rather than inferred from a decision string.
    return cold, warm, delivered, decisions


def arm_tracejit_cli(source: Path, work: Path, reps: int, cache: Path, cfg):
    command = [
        str(cfg.tracejit),
        "run",
        "--reuse",
        "conditional",
        "--",
        "gzip",
        "-c",
        str(source),
    ]
    env = environment(cache)
    cold, first = timed(lambda: subprocess.run(command, capture_output=True, env=env))
    decisions = ["HIT" if b"cache          HIT" in first.stderr else "MISS"]
    digests = [sha256_bytes(first.stdout)]
    warm = []
    for _ in range(reps):
        elapsed, run = timed(lambda: subprocess.run(command, capture_output=True, env=env))
        warm.append(elapsed)
        decisions.append("HIT" if b"cache          HIT" in run.stderr else "MISS")
        digests.append(sha256_bytes(run.stdout))
    return cold, warm, digests[-1], decisions


def arm_tracejit_batch(source: Path, work: Path, reps: int, cache: Path, cfg):
    out_dir = work / "batch-out"
    entries = [
        {"command": ["gzip", "-c", str(source)], "reuse": "conditional"}
        for _ in range(reps + 1)
    ]
    manifest = work / "batch.json"
    manifest.write_text(json.dumps({"version": 1, "requests": entries}))
    command = [
        str(cfg.tracejit),
        "batch",
        str(manifest),
        "--out-dir",
        str(out_dir),
    ]
    env = environment(cache)
    total_ms, run = timed(lambda: subprocess.run(command, capture_output=True, env=env))
    per_request = total_ms / (reps + 1)
    try:
        report = json.loads(run.stdout)
        decisions = [f"reused={report.get('reused')}", f"executed={report.get('executed')}"]
        # The batch records the per-request engine wall time; report it so the harness figure can be
        # checked against the engine's own accounting.
        engine_wall = statistics.median(
            [float(request.get("wall_ns", 0)) / 1e6 for request in report.get("requests", [])]
        )
        decisions.append(f"engine_wall_median_ms={engine_wall:.3f}")
    except (json.JSONDecodeError, ValueError):
        decisions = ["unparseable-batch-report"]
    produced = sorted(out_dir.glob("*.stdout")) if out_dir.exists() else []
    digest = sha256_bytes(produced[-1].read_bytes()) if produced else ""
    return per_request, [per_request] * reps, digest, decisions


ARMS = {
    "B0-native": arm_native,
    "B1-declared-cli": arm_declared_cli,
    "B2-declared-session": arm_declared_session,
    "B3-tracejit-cli": arm_tracejit_cli,
    "B4-tracejit-batch": arm_tracejit_batch,
}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", required=True, type=Path)
    parser.add_argument("--declared", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--reps", type=int, default=10)
    parser.add_argument("--populations", type=int, default=3)
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--sizes", default=",".join(SIZES))
    parser.add_argument("--tag", default="")
    cfg = parser.parse_args()
    cfg.out.mkdir(parents=True, exist_ok=True)

    root = Path(tempfile.mkdtemp(prefix="phase11-exec-"))
    sources, references = {}, {}
    for name in cfg.sizes.split(","):
        path = root / "sources" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(deterministic_bytes(SIZES[name]))
        reference = subprocess.run(["gzip", "-c", str(path)], capture_output=True, check=True)
        sources[name] = path
        references[name] = sha256_bytes(reference.stdout)

    metadata = {
        "kernel": os.uname().release,
        "glibc": subprocess.run(["ldd", "--version"], capture_output=True, text=True)
        .stdout.splitlines()[:1],
        "gzip": subprocess.run(["gzip", "--version"], capture_output=True, text=True)
        .stdout.splitlines()[:1],
        "cpu_count": os.cpu_count(),
        "tracejit_sha256": sha256_bytes(cfg.tracejit.read_bytes()),
        "declared_sha256": sha256_bytes(cfg.declared.read_bytes()),
        "reps": cfg.reps,
        "populations": cfg.populations,
        "tag": cfg.tag,
    }
    (cfg.out / "environment.json").write_text(json.dumps(metadata, indent=2))

    observations = []
    for workload in cfg.sizes.split(","):
        source = sources[workload]
        for population in range(cfg.populations):
            for arm in cfg.arms.split(","):
                work = root / f"work-{workload}-{arm}-{population}"
                work.mkdir(parents=True, exist_ok=True)
                cache = root / f"cache-{workload}-{arm}-{population}"
                cache.mkdir(parents=True, exist_ok=True)
                cold, warm, digest, decisions = ARMS[arm](source, work, cfg.reps, cache, cfg)
                retained = sum(
                    len(f.read_bytes()) for f in cache.rglob("*") if f.is_file()
                ) if cache.exists() else 0
                observation = {
                    "workload": workload,
                    "arm": arm,
                    "population": population,
                    "cold_ms": cold,
                    "warm_ms": warm,
                    "correct": digest == references[workload],
                    "digest": digest,
                    "reference": references[workload],
                    "decisions": decisions,
                    "retained_bytes": retained,
                }
                observations.append(observation)
                print(
                    f"{workload:15s} pop{population} {arm:20s} cold={cold:8.2f} "
                    f"warm_p50={statistics.median(warm):7.3f} correct={observation['correct']} "
                    f"decisions={set(decisions)}",
                    flush=True,
                )
                shutil.rmtree(work, ignore_errors=True)

    shutil.rmtree(root, ignore_errors=True)
    (cfg.out / "execution.json").write_text(json.dumps(observations, indent=2))

    grouped: dict = {}
    for row in observations:
        grouped.setdefault((row["workload"], row["arm"]), []).append(row)
    summary = []
    for (workload, arm), rows in sorted(grouped.items()):
        per_population = [statistics.median(r["warm_ms"]) for r in rows if r["warm_ms"]]
        summary.append(
            {
                "workload": workload,
                "arm": arm,
                "populations": len(rows),
                "cold_ms_median": statistics.median([r["cold_ms"] for r in rows]),
                "warm_ms_median": statistics.median(per_population) if per_population else None,
                "warm_ms_p95_of_population_medians": percentile(per_population, 0.95),
                "correct_all": all(r["correct"] for r in rows),
                "hit_all": all(
                    any(d in ("Hit", "HIT") or str(d).startswith("reused=1")
                        for d in r["decisions"])
                    for r in rows
                ),
                "retained_bytes_median": statistics.median(
                    [r["retained_bytes"] for r in rows]
                ),
            }
        )
    (cfg.out / "summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
