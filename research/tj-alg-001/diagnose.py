#!/usr/bin/env python3
"""TJ-ALG-001 diagnostic: hierarchical reuse of a producer stage.

This is a standalone mechanism screen, not a TraceJIT engine test.  It compares
direct execution of a two-stage pipeline with a strict child-stage cache that
validates the child's full input and executable digests and verifies the cached
child output before replaying it to the consumer.

No production code or frozen record is read or written by this script.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SIZES = [256 * 1024, 4 * 1024 * 1024, 32 * 1024 * 1024]
REPS = 12
SEED = 20261215
GZIP = "/usr/bin/gzip"
GZIP_FLAGS = ["-n", "-6", "-c"]
CLEAN_ENV = {"PATH": "/usr/bin:/bin", "LC_ALL": "C", "TZ": "UTC"}
SCHEMA = "tj-alg-001-hier-v1"
BOOTSTRAP_SAMPLES = 10000


def file_digest(path: Path) -> tuple[str, int]:
    h = hashlib.blake2b(digest_size=32)
    size = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 20)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return h.hexdigest(), size


def run_direct(input_path: Path, param: str, consumer: Path) -> tuple[bytes, int, int, int]:
    t0 = time.perf_counter_ns()
    p1 = subprocess.Popen(
        [GZIP, *GZIP_FLAGS, str(input_path)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=CLEAN_ENV,
    )
    p2 = subprocess.Popen(
        [str(consumer), param],
        stdin=p1.stdout,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=CLEAN_ENV,
    )
    assert p1.stdout is not None
    p1.stdout.close()
    out, _ = p2.communicate()
    rc2 = p2.returncode
    rc1 = p1.wait()
    t1 = time.perf_counter_ns()
    return out, rc1, rc2, t1 - t0


class ChildCache:
    def __init__(self, cache_dir: Path, consumer: Path):
        self.dir = cache_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.out_path = self.dir / "stage-a.out"
        self.meta_path = self.dir / "stage-a.json"
        self.consumer = consumer
        self.corrupt_rejections = 0

    def _identity(self, input_path: Path, input_digest: str, input_size: int) -> tuple[str, dict]:
        gzip_digest, gzip_size = file_digest(Path(GZIP))
        consumer_digest, consumer_size = file_digest(self.consumer)
        body = {
            "schema": SCHEMA,
            "argv": [GZIP, *GZIP_FLAGS, str(input_path.resolve())],
            "env": CLEAN_ENV,
            "input_path": str(input_path.resolve()),
            "input_digest": input_digest,
            "input_size": input_size,
            "producer": {"path": GZIP, "digest": gzip_digest, "size": gzip_size},
            "consumer": {
                "path": str(self.consumer.resolve()),
                "digest": consumer_digest,
                "size": consumer_size,
            },
        }
        key = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        return key, body

    def run(self, input_path: Path, param: str) -> dict:
        t0 = time.perf_counter_ns()
        input_digest, input_size = file_digest(input_path)
        key, identity = self._identity(input_path, input_digest, input_size)

        hit = False
        cached_output = None
        meta = None
        if self.meta_path.exists():
            try:
                meta = json.loads(self.meta_path.read_text())
            except (OSError, ValueError):
                meta = None
        if meta and meta.get("key") == key and self.out_path.exists():
            try:
                candidate = self.out_path.read_bytes()
            except OSError:
                candidate = None
            if candidate is not None:
                digest = hashlib.blake2b(candidate, digest_size=32).hexdigest()
                if (
                    digest == meta.get("output_digest")
                    and len(candidate) == meta.get("output_size")
                ):
                    hit = True
                    cached_output = candidate
                else:
                    self.corrupt_rejections += 1
        t_validate = time.perf_counter_ns()

        produced_ns = 0
        stored_ns = 0
        if hit:
            output = cached_output
        else:
            t_prod0 = time.perf_counter_ns()
            proc = subprocess.run(
                [GZIP, *GZIP_FLAGS, str(input_path)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=CLEAN_ENV,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"producer failed with {proc.returncode}")
            output = proc.stdout
            t_prod1 = time.perf_counter_ns()
            produced_ns = t_prod1 - t_prod0
            out_digest = hashlib.blake2b(output, digest_size=32).hexdigest()
            tmp = self.dir / f"stage-a.tmp.{os.getpid()}"
            tmp.write_bytes(output)
            os.replace(tmp, self.out_path)
            new_meta = {
                "key": key,
                "output_digest": out_digest,
                "output_size": len(output),
                "identity": identity,
            }
            meta_tmp = self.dir / f"stage-a-meta.tmp.{os.getpid()}"
            meta_tmp.write_text(json.dumps(new_meta, sort_keys=True))
            os.replace(meta_tmp, self.meta_path)
            stored_ns = time.perf_counter_ns() - t_prod1

        t_cons0 = time.perf_counter_ns()
        proc = subprocess.run(
            [str(self.consumer), param],
            input=output,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=CLEAN_ENV,
            check=False,
        )
        t_end = time.perf_counter_ns()
        return {
            "elapsed_ns": t_end - t0,
            "validate_ns": t_validate - t0,
            "produce_ns": produced_ns,
            "store_ns": stored_ns,
            "consumer_ns": t_end - t_cons0,
            "hit": hit,
            "output": proc.stdout,
            "returncode": proc.returncode,
            "key": key,
        }


def summary(values_ms: list[float]) -> dict:
    mean = statistics.mean(values_ms)
    stdev = statistics.stdev(values_ms) if len(values_ms) > 1 else 0.0
    return {
        "n": len(values_ms),
        "median_ms": statistics.median(values_ms),
        "mean_ms": mean,
        "stdev_ms": stdev,
        "cv_percent": 100.0 * stdev / mean if mean else 0.0,
        "min_ms": min(values_ms),
        "max_ms": max(values_ms),
        "values_ms": values_ms,
    }


def bootstrap_median_ci(values: list[float], rng: random.Random) -> dict:
    medians = []
    n = len(values)
    for _ in range(BOOTSTRAP_SAMPLES):
        sample = [values[rng.randrange(n)] for _ in range(n)]
        medians.append(statistics.median(sample))
    medians.sort()
    lo = medians[int(0.025 * (BOOTSTRAP_SAMPLES - 1))]
    hi = medians[int(0.975 * (BOOTSTRAP_SAMPLES - 1))]
    return {"low_ms": lo, "high_ms": hi, "samples": BOOTSTRAP_SAMPLES}


def main() -> int:
    script_dir = Path(__file__).resolve().parent
    evidence_path = script_dir / "evidence" / "diagnostic.json"
    evidence_path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED + 1)

    with tempfile.TemporaryDirectory(prefix=".work-", dir=script_dir) as tmp:
        work = Path(tmp)
        consumer = work / "consumer"
        consumer_src = script_dir / "consumer.c"
        compile_proc = subprocess.run(
            ["gcc", "-O2", "-std=c11", "-Wall", "-Wextra", "-o", str(consumer), str(consumer_src)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if compile_proc.returncode != 0:
            sys.stderr.write(compile_proc.stderr)
            return 1
        gzip_version = subprocess.run(
            [GZIP, "--version"], stdout=subprocess.PIPE, text=True, check=True
        ).stdout.splitlines()[0]
        gcc_version = subprocess.run(
            ["gcc", "--version"], stdout=subprocess.PIPE, text=True, check=True
        ).stdout.splitlines()[0]
        consumer_digest, consumer_size = file_digest(consumer)
        gzip_digest, gzip_size = file_digest(Path(GZIP))

        all_results = []
        all_correct = True
        for size in SIZES:
            size_dir = work / f"size-{size}"
            size_dir.mkdir()
            input_path = size_dir / "input.bin"
            input_bytes = random.Random(SEED + size).randbytes(size)
            input_path.write_bytes(input_bytes)
            input_digest_before, _ = file_digest(input_path)

            params = ["cold"] + [f"p{i:02d}" for i in range(REPS)] + [
                "corrupt",
                "after-corrupt",
            ]
            oracle = {}
            for param in params:
                out, rc1, rc2, _ = run_direct(input_path, param, consumer)
                if rc1 != 0 or rc2 != 0:
                    raise RuntimeError(f"oracle failed on {param}: {rc1}/{rc2}")
                oracle[param] = out

            # Whole-command identities differ for every warm parameter.
            whole_keys = set()
            for i in range(REPS):
                body = {
                    "input_digest": input_digest_before,
                    "argv": [GZIP, *GZIP_FLAGS, str(input_path.resolve()), f"p{i:02d}"],
                    "producer": gzip_digest,
                    "consumer": consumer_digest,
                    "env": CLEAN_ENV,
                }
                whole_keys.add(
                    hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
                )
            whole_unique = len(whole_keys) == REPS

            cache = ChildCache(size_dir / "cache", consumer)
            direct_cold = run_direct(input_path, "cold", consumer)
            cold_ok = direct_cold[1] == 0 and direct_cold[2] == 0 and direct_cold[0] == oracle["cold"]
            size_correct = cold_ok and whole_unique

            hier_cold = cache.run(input_path, "cold")
            cold_hier_ok = (
                hier_cold["returncode"] == 0
                and hier_cold["output"] == oracle["cold"]
                and not hier_cold["hit"]
            )
            size_correct = size_correct and cold_hier_ok

            direct_times = []
            hier_times = []
            hier_components = []
            hits = 0
            for i in range(REPS):
                param = f"p{i:02d}"
                if i % 2 == 0:
                    out, rc1, rc2, dt = run_direct(input_path, param, consumer)
                    direct_ok = rc1 == 0 and rc2 == 0 and out == oracle[param]
                    h = cache.run(input_path, param)
                    hier_ok = h["returncode"] == 0 and h["output"] == oracle[param]
                else:
                    h = cache.run(input_path, param)
                    hier_ok = h["returncode"] == 0 and h["output"] == oracle[param]
                    out, rc1, rc2, dt = run_direct(input_path, param, consumer)
                    direct_ok = rc1 == 0 and rc2 == 0 and out == oracle[param]
                size_correct = size_correct and direct_ok and hier_ok
                direct_times.append(dt / 1e6)
                hier_times.append(h["elapsed_ns"] / 1e6)
                hits += 1 if h["hit"] else 0
                hier_components.append(
                    {
                        "hit": h["hit"],
                        "elapsed_ms": h["elapsed_ns"] / 1e6,
                        "validate_ms": h["validate_ns"] / 1e6,
                        "produce_ms": h["produce_ns"] / 1e6,
                        "store_ms": h["store_ns"] / 1e6,
                        "consumer_ms": h["consumer_ns"] / 1e6,
                    }
                )

            # Corrupt the cached child output and require verification to reject it.
            original_cache = cache.out_path.read_bytes()
            tampered = bytearray(original_cache)
            tampered[len(tampered) // 2] ^= 0x01
            cache.out_path.write_bytes(bytes(tampered))
            h_corrupt = cache.run(input_path, "corrupt")
            corrupt_ok = (
                h_corrupt["returncode"] == 0
                and h_corrupt["output"] == oracle["corrupt"]
                and not h_corrupt["hit"]
                and cache.corrupt_rejections >= 1
            )
            h_after = cache.run(input_path, "after-corrupt")
            after_ok = (
                h_after["returncode"] == 0
                and h_after["output"] == oracle["after-corrupt"]
                and h_after["hit"]
            )
            size_correct = size_correct and corrupt_ok and after_ok

            # Same-size content mutation with the original mtime restored.
            st_before = input_path.stat()
            mutated = bytearray(input_bytes)
            mutated[0] ^= 0x01
            input_path.write_bytes(bytes(mutated))
            os.utime(input_path, ns=(st_before.st_atime_ns, st_before.st_mtime_ns))
            st_after = input_path.stat()
            input_digest_after, _ = file_digest(input_path)
            oracle_mut, rc1, rc2, _ = run_direct(input_path, "mutated", consumer)
            if rc1 != 0 or rc2 != 0:
                raise RuntimeError("oracle failed on mutated input")
            h_mut = cache.run(input_path, "mutated")
            mutation_ok = (
                h_mut["returncode"] == 0
                and h_mut["output"] == oracle_mut
                and not h_mut["hit"]
            )
            size_correct = size_correct and mutation_ok
            all_correct = all_correct and size_correct

            paired_savings = [d - h for d, h in zip(direct_times, hier_times)]
            direct_summary = summary(direct_times)
            hier_summary = summary(hier_times)
            saving_summary = summary(paired_savings)
            saving_summary["bootstrap_ci_95"] = bootstrap_median_ci(
                paired_savings, rng
            )
            reduction = 100.0 * saving_summary["median_ms"] / direct_summary["median_ms"]
            session = {
                "direct_13_invocation_ms": direct_cold[3] / 1e6 + sum(direct_times),
                "hierarchical_13_invocation_ms": hier_cold["elapsed_ns"] / 1e6
                + sum(hier_times),
                "cold_direct_ms": direct_cold[3] / 1e6,
                "cold_hierarchical_ms": hier_cold["elapsed_ns"] / 1e6,
            }
            size_result = {
                "input_bytes": size,
                "input_sha256": hashlib.sha256(input_bytes).hexdigest(),
                "whole_command_unique_keys": len(whole_keys),
                "whole_command_identities_all_distinct": whole_unique,
                "correctness": {
                    "all_timed_outputs_and_statuses_match_oracle": size_correct,
                    "cold_direct_ok": cold_ok,
                    "cold_hierarchical_ok": cold_hier_ok,
                    "corrupt_cache_rejected_and_recomputed": corrupt_ok,
                    "cache_hit_after_corrupt_recovery": after_ok,
                    "mutation_detected_and_recomputed": mutation_ok,
                    "mutation_same_size": st_before.st_size == st_after.st_size,
                    "mutation_mtime_restored": st_before.st_mtime_ns == st_after.st_mtime_ns,
                    "mutation_input_digest_before": input_digest_before,
                    "mutation_input_digest_after": input_digest_after,
                    "corrupt_rejections": cache.corrupt_rejections,
                },
                "warm_hits": hits,
                "warm_repetitions": REPS,
                "direct": direct_summary,
                "hierarchical": hier_summary,
                "paired_saving_direct_minus_hierarchical": saving_summary,
                "median_reduction_percent": reduction,
                "hierarchical_components": hier_components,
                "session": session,
            }
            all_results.append(size_result)

        criteria = []
        for row in all_results:
            ci_low = row["paired_saving_direct_minus_hierarchical"]["bootstrap_ci_95"][
                "low_ms"
            ]
            criteria.append(
                {
                    "input_bytes": row["input_bytes"],
                    "correctness": row["correctness"][
                        "all_timed_outputs_and_statuses_match_oracle"
                    ],
                    "reduction_percent": row["median_reduction_percent"],
                    "paired_ci_low_ms": ci_low,
                    "meets_20pct_and_ci_above_zero": row["median_reduction_percent"] >= 20.0
                    and ci_low > 0.0,
                }
            )
        verdict_criterion_met = all_correct and any(
            c["meets_20pct_and_ci_above_zero"]
            and c["input_bytes"] >= 4 * 1024 * 1024
            for c in criteria
        )

        result = {
            "study": "TJ-ALG-001",
            "kind": "standalone mechanism diagnostic; not a TraceJIT engine test",
            "generated_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "script_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "consumer_source_sha256": hashlib.sha256(consumer_src.read_bytes()).hexdigest(),
            "host": {
                "platform": platform.platform(),
                "machine": platform.machine(),
                "cpu_count": os.cpu_count(),
                "python": sys.version.split()[0],
                "gcc": gcc_version,
                "gzip": gzip_version,
                "gzip_sha256": gzip_digest,
                "gzip_size": gzip_size,
                "consumer_sha256": consumer_digest,
                "consumer_size": consumer_size,
                "env": CLEAN_ENV,
                "gzip_flags": GZIP_FLAGS,
            },
            "repetitions": REPS,
            "sizes": all_results,
            "verdict_criterion_met": verdict_criterion_met,
            "verdict_criteria": criteria,
            "all_correctness_checks": all_correct,
        }
        evidence_path.write_text(json.dumps(result, indent=2) + "\n")

    print(f"wrote {evidence_path}")
    for row in all_results:
        d = row["direct"]
        h = row["hierarchical"]
        s = row["paired_saving_direct_minus_hierarchical"]
        ci = s["bootstrap_ci_95"]
        print(
            f"size={row['input_bytes']:>9} B  direct_median={d['median_ms']:.3f} ms "
            f"(CV {d['cv_percent']:.1f}%)  hier_median={h['median_ms']:.3f} ms "
            f"(CV {h['cv_percent']:.1f}%)  saving_median={s['median_ms']:.3f} ms "
            f"CI95=[{ci['low_ms']:.3f}, {ci['high_ms']:.3f}]  "
            f"reduction={row['median_reduction_percent']:.1f}%  hits={row['warm_hits']}/{row['warm_repetitions']}"
        )
        print(
            f"  correctness={row['correctness']['all_timed_outputs_and_statuses_match_oracle']} "
            f"mutation={row['correctness']['mutation_detected_and_recomputed']} "
            f"corrupt={row['correctness']['corrupt_cache_rejected_and_recomputed']} "
            f"post_corrupt_hit={row['correctness']['cache_hit_after_corrupt_recovery']}"
        )
    print(f"all_correctness_checks={all_correct} verdict_criterion_met={verdict_criterion_met}")
    return 0 if all_correct else 1


if __name__ == "__main__":
    raise SystemExit(main())
