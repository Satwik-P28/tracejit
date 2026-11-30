#!/usr/bin/env python3
"""Economics of generation-bound reuse against four baselines.

Arms
----
``native``                 direct execution, no cache.
``live``                   existing TraceJIT guarded reuse in the live workspace (v0.3.0-beta.1).
``generation_copy``        discovered inputs copied into a content-addressed generation.
``generation_link``        discovered inputs hard-linked into a generation (no isolation).
``generation_incremental`` changed entries copied, unchanged entries shared with the previous
                           generation (candidate E, structural sharing).
``manifest_only``          re-hash the live input set, replay the cached output (candidate D).

Every generation cost is inside the timer: discovery/hot hashing, construction, validation,
replay and output publication.  Nothing is pre-computed outside a measurement.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import statistics
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))

import genlib  # noqa: E402

WORKLOAD = HERE / "genwalk"
SIZES = [1 << 20, 10 << 20, 100 << 20, 1000 << 20]
REPS = {1 << 20: 3, 10 << 20: 3, 100 << 20: 2, 1000 << 20: 1}
#: At 1000 MiB one case needs roughly three copies of the input at once (live input, generation,
#: cached output).  A run with two repetitions exhausted this host's 9.8 GiB scratch filesystem
#: (ENOSPC, recorded as a negative result), so the largest size runs one repetition with the same
#: arm set as every other size.
LARGEST_REPS = 1
ARMS = ["native", "live", "generation_copy", "generation_link",
        "generation_incremental", "manifest_only"]


def write_payload(path: Path, size: int, salt: bytes = b"") -> None:
    """Deterministic, incompressible-ish content, written in chunks to bound memory."""

    rng = random.Random(20261129)
    remaining = size
    with path.open("wb") as handle:
        handle.write(salt)
        remaining -= len(salt)
        while remaining > 0:
            chunk = min(1 << 20, remaining)
            handle.write(rng.randbytes(chunk))
            remaining -= chunk


def rewrite_region(path: Path, size: int) -> None:
    """Change one 4 KiB region: the cheapest possible input update."""

    with path.open("r+b") as handle:
        handle.seek(max(0, size // 2 - 2048))
        handle.write(random.Random(7).randbytes(min(4096, max(1, size // 4))))


def tree_bytes(root: Path) -> int:
    """Unique bytes on disk: a hard-linked or shared entry is counted once, by inode.

    Summing ``st_size`` per path would count a hard-linked generation twice and overstate the
    storage amplification of exactly the strategies that are supposed to save space.
    """

    seen: set[tuple[int, int]] = set()
    total = 0
    for directory, _, files in os.walk(root):
        for name in files:
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            key = (info.st_dev, info.st_ino)
            if key in seen:
                continue
            seen.add(key)
            total += info.st_size
    return total


def rels() -> list[str]:
    return ["tree", "tree/input.bin"]


def tracejit_run(binary: Path, input_path: Path, output: Path, cwd: Path, cache: Path) -> dict:
    return genlib.run([str(binary), "run", "--contract", genlib.CONTRACT, "--",
                       str(WORKLOAD), str(input_path), str(output)], cwd, genlib.env_for(cache))


def native_run(tree: Path, output: Path, cwd: Path) -> dict:
    output.unlink(missing_ok=True)
    return genlib.run([str(WORKLOAD), str(tree), str(output)], cwd, genlib.env_for(cwd / "unused"))


def measure(binary: Path, arm: str, size: int, workspace: Path, rep: int) -> dict:
    store = workspace / "store"
    cache = workspace / "cache"
    tree = workspace / "tree"
    output = workspace / "out.txt"
    genlib.force_rmtree(store)
    genlib.force_rmtree(cache)
    store.mkdir(parents=True)
    cache.mkdir(parents=True)
    (tree).mkdir(parents=True, exist_ok=True)
    write_payload(tree / "input.bin", size)

    row = {"arm": arm, "size_bytes": size, "rep": rep}

    def timed_native() -> dict:
        result = native_run(tree, output, workspace)
        return {"seconds": result["seconds"], "maxrss_kb": result["maxrss_kb"]}

    if arm == "native":
        row["cold"] = timed_native()
        row["warm"] = timed_native()
        rewrite_region(tree / "input.bin", size)
        row["update"] = timed_native()
        row["storage_bytes"] = 0
        return row

    if arm == "live":
        for _ in range(2):
            output.unlink(missing_ok=True)
            tracejit_run(binary, tree, output, workspace, cache)
        output.unlink(missing_ok=True)
        started = time.monotonic()
        cold = tracejit_run(binary, tree, output, workspace, cache)
        row["cold"] = {"seconds": time.monotonic() - started, "maxrss_kb": cold["maxrss_kb"],
                       "decision": decision_of(cold["stderr"])}
        output.unlink(missing_ok=True)
        started = time.monotonic()
        warm = tracejit_run(binary, tree, output, workspace, cache)
        row["warm"] = {"seconds": time.monotonic() - started, "maxrss_kb": warm["maxrss_kb"],
                       "decision": decision_of(warm["stderr"])}
        rewrite_region(tree / "input.bin", size)
        output.unlink(missing_ok=True)
        started = time.monotonic()
        update = tracejit_run(binary, tree, output, workspace, cache)
        row["update"] = {"seconds": time.monotonic() - started, "maxrss_kb": update["maxrss_kb"],
                         "decision": decision_of(update["stderr"])}
        row["storage_bytes"] = tree_bytes(cache)
        return row

    if arm == "manifest_only":
        manifest_path = workspace / "manifest.json"
        cache_copy = workspace / "cached.out"

        def validate() -> float:
            started = time.monotonic()
            digest, entries, _ = genlib.hot_digest(workspace, rels())
            return digest, entries, time.monotonic() - started

        digest, entries, lookup = validate()
        (manifest_path).write_text(json.dumps({"digest": digest, "entries": [e.as_dict() for e in entries]}))
        output.unlink(missing_ok=True)
        native = native_run(tree, output, workspace)
        shutil.copy2(output, cache_copy)
        row["cold"] = {"seconds": lookup + native["seconds"], "maxrss_kb": native["maxrss_kb"],
                       "lookup_s": lookup, "decision": "cold"}
        digest, _, lookup = validate()
        hit = digest == json.loads(manifest_path.read_text())["digest"]
        started = time.monotonic()
        shutil.copy2(cache_copy, output)
        row["warm"] = {"seconds": lookup + (time.monotonic() - started), "maxrss_kb": 0,
                       "lookup_s": lookup, "decision": "HIT" if hit else "MISS"}
        rewrite_region(tree / "input.bin", size)
        digest, entries, lookup = validate()
        native = native_run(tree, output, workspace)
        shutil.copy2(output, cache_copy)
        (manifest_path).write_text(json.dumps({"digest": digest, "entries": [e.as_dict() for e in entries]}))
        row["update"] = {"seconds": lookup + native["seconds"], "maxrss_kb": native["maxrss_kb"],
                         "lookup_s": lookup, "decision": "MISS"}
        row["storage_bytes"] = cache_copy.stat().st_size
        return row

    # generation arms
    strategy = {"generation_copy": "copy", "generation_link": "hardlink",
                "generation_incremental": "incremental"}[arm]
    generation = None
    previous = None

    def build_and_run(decision_label: str) -> dict:
        nonlocal generation, previous
        started = time.monotonic()
        digest, entries, lookup = genlib.hot_digest(workspace, rels())
        construction = genlib.build(store, workspace, entries, strategy, previous)
        launch = Path(construction["path"]) / "tree"
        gen_output = store / f"publish-{construction['digest']}.out"
        gen_output.unlink(missing_ok=True)
        run_started = time.monotonic()
        result = tracejit_run(binary, launch, gen_output, Path(construction["path"]), cache)
        replay = time.monotonic() - run_started
        if gen_output.is_file():
            genlib.publish(gen_output, output)
        total = time.monotonic() - started
        previous = Path(construction["path"])
        generation = construction
        return {"seconds": total, "maxrss_kb": result["maxrss_kb"], "lookup_s": lookup,
                "construction_s": construction["seconds"], "replay_s": replay,
                "decision": decision_of(result["stderr"]) or decision_label}

    # Population: two cold runs so the measured cold run starts from a warm cache but an
    # absent output, exactly as the live arm is measured.
    for _ in range(2):
        output.unlink(missing_ok=True)
        build_and_run("cold")
    output.unlink(missing_ok=True)
    row["cold"] = build_and_run("cold")
    output.unlink(missing_ok=True)
    row["warm"] = build_and_run("warm")
    rewrite_region(tree / "input.bin", size)
    output.unlink(missing_ok=True)
    row["update"] = build_and_run("update")
    row["storage_bytes"] = tree_bytes(store)
    row["generation"] = {"strategy": strategy,
                         "immutability": generation["immutability"] if generation else None,
                         "materialised_bytes": generation["materialised_bytes"] if generation else 0,
                         "shared_bytes": generation["shared_bytes"] if generation else 0}
    return row


def decision_of(stderr: str) -> str:
    for line in stderr.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "cache":
            return parts[1]
    return "unknown"


def summarise(rows: list[dict]) -> dict:
    summary: dict[str, dict] = {}
    for arm in ARMS:
        for size in SIZES:
            selected = [row for row in rows if row["arm"] == arm and row["size_bytes"] == size]
            if not selected:
                continue
            entry = {"n": len(selected), "size_bytes": size}
            for phase in ("cold", "warm", "update"):
                values = [row[phase]["seconds"] for row in selected if phase in row]
                entry[phase] = {
                    "median_s": statistics.median(values),
                    "min_s": min(values), "max_s": max(values),
                    "samples": values,
                }
            storage = max(row.get("storage_bytes", 0) for row in selected)
            entry["storage_bytes"] = storage
            entry["storage_amplification"] = storage / size
            cold = entry["cold"]["median_s"]
            warm = entry["warm"]["median_s"]
            native = statistics.median(
                [row["warm"]["seconds"] for row in rows
                 if row["arm"] == "native" and row["size_bytes"] == size] or [warm])
            if native > warm:
                entry["break_even_invocations"] = max(2, int(-(-(cold - warm) // (native - warm))))
            else:
                entry["break_even_invocations"] = None
            entry["cold_start_penalty_s"] = cold - native
            entry["warm_vs_native"] = warm / native if native else None
            decisions = [row["warm"].get("decision") for row in selected]
            entry["warm_decisions"] = decisions
            summary[f"{arm}/{size}"] = entry
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tracejit", type=Path,
                        default=Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit"))
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/generations-economics"))
    parser.add_argument("--output", type=Path,
                        default=REPO / "benchmarks/results/generations/economics.json")
    parser.add_argument("--sizes", default=",".join(str(size) for size in SIZES))
    parser.add_argument("--arms", default=",".join(ARMS))
    args = parser.parse_args(argv)

    sizes = [int(value) for value in args.sizes.split(",") if value]
    arms = [value for value in args.arms.split(",") if value]
    genlib.force_rmtree(args.scratch)
    args.scratch.mkdir(parents=True)

    rows: list[dict] = []
    for size in sizes:
        for rep in range(REPS.get(size, 2)):
            order = list(arms)
            random.Random(size + rep).shuffle(order)  # interleave so drift cannot favour an arm
            for arm in order:
                workspace = args.scratch / f"{arm}-{size}-{rep}"
                try:
                    rows.append(measure(args.tracejit, arm, size, workspace, rep))
                except genlib.Unsupported as error:
                    rows.append({"arm": arm, "size_bytes": size, "rep": rep,
                                 "unsupported": str(error)})
                finally:
                    genlib.force_rmtree(workspace)

    payload = {
        "schema": "tracejit.research.generations.economics/v1",
        "contract": genlib.CONTRACT,
        "sizes": sizes,
        "arms": arms,
        "reps": {str(size): REPS.get(size, 2) for size in sizes},
        "environment": environment(),
        "summary": summarise([row for row in rows if "unsupported" not in row]),
        "rows": rows,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    for key, value in payload["summary"].items():
        print(f"{key:34s} cold={value['cold']['median_s']*1000:8.1f}ms "
              f"warm={value['warm']['median_s']*1000:8.1f}ms "
              f"update={value['update']['median_s']*1000:8.1f}ms "
              f"amp={value['storage_amplification']:5.2f}x "
              f"breakeven={value['break_even_invocations']}")
    return 0


def environment() -> dict:
    cpu = "unknown"
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.startswith("model name"):
                cpu = line.split(":", 1)[1].strip()
                break
    except OSError:
        pass
    return {"kernel": Path("/proc/sys/kernel/osrelease").read_text().strip(),
            "cpu": cpu, "python": sys.version.split()[0],
            "filesystem": os.statvfs(REPO).f_bsize}


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
