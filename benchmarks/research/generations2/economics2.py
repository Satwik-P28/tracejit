#!/usr/bin/env python3
"""Comparative economics on authentic workloads.

Arms
----
``native``          direct execution, no cache.
``live``            published TraceJIT v0.3.0-beta.1 guarded reuse, live workspace.
``copy``            full-copy generation, looked up by re-hashing the live dependency set.
``link``            hard-link generation (control: shares the live inode, unsafe).
``cas_whole``       whole-file content-addressed store, Merkle root, atomic publication.
``cas_chunk``       content-defined chunk store (chunker.c), Merkle root, atomic publication.
``cas_delta``       whole-file store with one bounded zstd delta per changed file.
``managed``         the same store, but the workspace is generation-managed: lookup reads the
                    published root instead of re-hashing the live tree.
``snapshot``        filesystem snapshot (unsupported on this host; recorded, not simulated).

Phases per series: cold (empty cache and store), warm (repeated lookup), update (real revision
B), warm-after-update.  Every timed invocation is checked against a native oracle; exit status and
the execution decision are recorded per invocation.  Failed, invalid and unsupported invocations
are counted separately from successful ones.

Nothing here is imported by the product.
"""

from __future__ import annotations

import argparse
import hashlib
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
sys.path.insert(0, str(HERE.parent / "generations"))

import cas  # noqa: E402
import genlib  # noqa: E402
import workloads  # noqa: E402

TRACEJIT = Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit")
ARMS = ["native", "live", "copy", "link", "cas_whole", "cas_chunk", "cas_delta", "managed"]


def pct(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(fraction * (len(ordered) - 1)))))
    return ordered[index]


def digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def unique_bytes(root: Path) -> int:
    seen = set()
    total = 0
    for directory, _, names in os.walk(root):
        for name in names:
            info = os.lstat(os.path.join(directory, name))
            if (info.st_dev, info.st_ino) in seen:
                continue
            seen.add((info.st_dev, info.st_ino))
            total += info.st_size
    return total


class Context:
    """One workload, one arm, one series: its own live tree, cache and store."""

    def __init__(self, workload: workloads.Workload, arm: str, root: Path):
        self.workload = workload
        self.arm = arm
        self.root = root
        self.live = root / "live"
        self.output = root / "out" / workload.output_name
        self.cache = root / "cache"
        self.store_dir = root / "store"
        self.generations = root / "generations"
        self.outputs = root / "outputs"
        self.rels = self._rels(workload.tree_a)
        shutil.copytree(workload.tree_a, self.live)
        for directory in (self.output.parent, self.cache, self.store_dir, self.generations,
                          self.outputs):
            directory.mkdir(parents=True, exist_ok=True)
        self.store = None
        if arm.startswith("cas") or arm == "managed":
            mode = {"cas_whole": "whole", "cas_chunk": "chunk", "cas_delta": "delta",
                    "managed": "whole"}[arm]
            self.store = cas.Store(self.store_dir, mode)
        self.current: dict | None = None
        self.cached_output: Path | None = None
        self.manifest = None

    @staticmethod
    def _rels(tree: Path) -> list[str]:
        found = []
        for directory, dirnames, names in os.walk(tree):
            dirnames.sort()
            for name in sorted(names):
                found.append(str((Path(directory) / name).relative_to(tree)))
        return found

    # -- helpers ----------------------------------------------------------- #

    def command(self, tree: Path, out: Path) -> list[str]:
        return self.workload.command(tree, out)

    def run_native(self, tree: Path, out: Path) -> dict:
        out.unlink(missing_ok=True)
        result = genlib.run(self.command(tree, out), self.root, genlib.env_for(self.cache))
        return {**result, "output": digest(out), "decision": "EXECUTED"}

    def scan(self) -> tuple[str, dict]:
        """Hash the live dependency set: the transparent lookup cost."""

        entries = []
        for rel in self.rels:
            path = self.live / rel
            if not path.is_file():
                continue
            data = path.read_bytes()
            entries.append({"rel": rel, "sha256": hashlib.sha256(data).hexdigest(),
                            "size": len(data)})
        payload = json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(payload).hexdigest(), {entry["rel"]: entry for entry in entries}

    def publish_output(self) -> None:
        self.output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.cached_output, self.output)

    def apply_update(self, tree: Path, live: Path, only: list[str] | None = None) -> list[str]:
        changed = []
        for rel in self.rels:
            source, target = tree / rel, live / rel
            if not source.is_file():
                target.unlink(missing_ok=True)
                changed.append(rel)
                continue
            if only is not None and rel not in only:
                continue
            if not target.is_file() or target.read_bytes() != source.read_bytes():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                changed.append(rel)
        return changed


# --------------------------------------------------------------------------- #
# arms
# --------------------------------------------------------------------------- #


def invoke(ctx: Context, phase: str) -> dict:
    arm = ctx.arm
    started = time.monotonic()

    if arm == "native":
        result = ctx.run_native(ctx.live, ctx.output)
        return {**result, "seconds": time.monotonic() - started, "status": "completed"}

    if arm == "live":
        result = genlib.run(
            [str(TRACEJIT), "run", "--contract", genlib.CONTRACT, "--",
             *ctx.command(ctx.live, ctx.output)],
            ctx.root, genlib.env_for(ctx.cache))
        decision = "MISS"
        for line in result["stderr"].splitlines():
            if line.startswith("cache "):
                decision = line.split()[1]
        if result["exit"] == 0 and not ctx.output.is_file():
            return {**result, "status": "invalid", "seconds": time.monotonic() - started,
                    "decision": decision, "output": None}
        return {**result, "seconds": time.monotonic() - started, "decision": decision,
                "output": digest(ctx.output), "status": "completed"}

    if arm == "snapshot":
        return {"status": "unsupported", "seconds": 0.0, "decision": "UNSUPPORTED",
                "output": None, "exit": None}

    if arm == "managed":
        return invoke_managed(ctx, phase, started)

    if arm in {"copy", "link"}:
        return invoke_generation(ctx, phase, started)

    if arm.startswith("cas"):
        return invoke_cas(ctx, phase, started)

    raise ValueError(arm)


def build_generation(ctx: Context, generation: Path, strategy: str) -> None:
    """Materialise the live dependency set into a private, content-named generation."""

    shutil.rmtree(generation, ignore_errors=True)
    for rel in ctx.rels:
        source = ctx.live / rel
        if not source.is_file():
            continue
        target = generation / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if strategy == "hardlink":
            os.link(source, target)
        else:
            shutil.copy2(source, target)


def invoke_generation(ctx: Context, phase: str, started: float) -> dict:
    """Transparent generation: every lookup re-hashes the live set."""

    live_digest, _ = ctx.scan()
    generation = ctx.generations / live_digest
    cached = ctx.outputs / live_digest

    if generation.is_dir() and cached.is_file() and phase.startswith("warm"):
        ctx.cached_output = cached
        ctx.publish_output()
        return {"status": "completed", "seconds": time.monotonic() - started,
                "decision": "HIT", "output": digest(ctx.output), "exit": 0, "maxrss_kb": 0}

    strategy = "hardlink" if ctx.arm == "link" else "copy"
    build_generation(ctx, generation, strategy)
    result = ctx.run_native(generation, generation / ctx.workload.output_name)
    if result["exit"] == 0 and result["output"]:
        shutil.copyfile(generation / ctx.workload.output_name, cached)
        ctx.cached_output = cached
        ctx.publish_output()
    return {"status": "completed" if result["exit"] == 0 else "failed",
            "seconds": time.monotonic() - started,
            "decision": "MISS" if phase == "cold" else "MISS-AFTER-UPDATE",
            "output": digest(ctx.output), "exit": result["exit"],
            "maxrss_kb": result["maxrss_kb"]}


def invoke_cas(ctx: Context, phase: str, started: float) -> dict:
    store = ctx.store
    live_digest, _ = ctx.scan()
    cached = ctx.outputs / live_digest
    generation = ctx.generations / live_digest

    if cached.is_file() and phase.startswith("warm"):
        ctx.cached_output = cached
        if not generation.is_dir():
            materialised = store.materialise(store.load(live_digest), generation)
        ctx.publish_output()
        return {"status": "completed", "seconds": time.monotonic() - started,
                "decision": "HIT", "output": digest(ctx.output), "exit": 0, "maxrss_kb": 0}

    manifest = store.ingest(ctx.live, ctx.rels, previous=ctx.manifest)
    store.publish("current", manifest)
    ctx.manifest = manifest
    materialised = store.materialise(manifest, generation)
    inner = ctx.run_native(generation, generation / ctx.workload.output_name)
    if inner["exit"] == 0 and inner["output"]:
        shutil.copyfile(generation / ctx.workload.output_name, cached)
        ctx.cached_output = cached
        ctx.publish_output()
    return {"status": "completed" if inner["exit"] == 0 else "failed",
            "seconds": time.monotonic() - started,
            "decision": "MISS" if phase == "cold" else "MISS-AFTER-UPDATE",
            "output": digest(ctx.output), "exit": inner["exit"],
            "maxrss_kb": inner["maxrss_kb"],
            "store_bytes": manifest["bytes_read"]}


def invoke_managed(ctx: Context, phase: str, started: float) -> dict:
    """Managed workspace: the root is published explicitly, so lookup never re-hashes."""

    store = ctx.store
    managed = ctx.root / "managed"
    if not managed.is_dir():
        manifest = store.ingest(ctx.live, ctx.rels)
        store.publish("current", manifest)
        ctx.manifest = manifest
        store.materialise(manifest, managed)
        inner = ctx.run_native(managed, managed / ctx.workload.output_name)
        if inner["exit"] == 0 and inner["output"]:
            shutil.copyfile(managed / ctx.workload.output_name,
                            ctx.outputs / manifest["digest"])
        ctx.cached_output = ctx.outputs / manifest["digest"]
        ctx.publish_output()
        return {"status": "completed", "seconds": time.monotonic() - started,
                "decision": "MISS", "output": digest(ctx.output), "exit": inner["exit"],
                "maxrss_kb": inner["maxrss_kb"]}

    root = store.read_ref("current")
    cached = ctx.outputs / root
    if cached.is_file() and phase.startswith("warm"):
        ctx.cached_output = cached
        ctx.publish_output()
        return {"status": "completed", "seconds": time.monotonic() - started,
                "decision": "HIT(explicit-root)", "output": digest(ctx.output), "exit": 0,
                "maxrss_kb": 0}

    manifest = store.ingest(managed, ctx.rels, previous=ctx.manifest)
    store.publish("current", manifest)
    ctx.manifest = manifest
    inner = ctx.run_native(managed, managed / ctx.workload.output_name)
    if inner["exit"] == 0 and inner["output"]:
        shutil.copyfile(managed / ctx.workload.output_name, ctx.outputs / manifest["digest"])
    ctx.cached_output = ctx.outputs / manifest["digest"]
    ctx.publish_output()
    return {"status": "completed" if inner["exit"] == 0 else "failed",
            "seconds": time.monotonic() - started, "decision": "MISS-AFTER-UPDATE",
            "output": digest(ctx.output), "exit": inner["exit"],
            "maxrss_kb": inner["maxrss_kb"]}


# --------------------------------------------------------------------------- #
# series
# --------------------------------------------------------------------------- #


def oracle(workload: workloads.Workload, tree: Path, scratch: Path, name: str) -> dict:
    out = scratch / f"oracle-{name}.{workload.output_name}"
    result = genlib.run(workload.command(tree, out), scratch,
                        genlib.env_for(scratch / "oracle-cache"))
    return {"exit": result["exit"], "output": digest(out), "maxrss_kb": result["maxrss_kb"]}


def series(workload: workloads.Workload, arm: str, index: int, scratch: Path,
           warm_reps: int) -> dict:
    root = scratch / f"series-{index:02d}-{arm}"
    shutil.rmtree(root, ignore_errors=True)
    ctx = Context(workload, arm, root)
    expected_a = oracle(workload, workload.tree_a, scratch, "a")
    expected_b = oracle(workload, workload.tree_b, scratch, "b")

    rows = []
    cold = invoke(ctx, "cold")
    rows.append({**{"phase": "cold", "arm": arm}, **cold,
                 "correct": cold.get("output") == expected_a["output"]
                            and cold.get("exit") == expected_a["exit"]})
    for rep in range(warm_reps):
        warm = invoke(ctx, "warm")
        rows.append({**{"phase": "warm", "arm": arm}, **warm,
                     "correct": warm.get("output") == expected_a["output"]
                                and warm.get("exit") == expected_a["exit"]})

    if arm != "managed":
        ctx.apply_update(workload.tree_b, ctx.live)
    else:
        changed = ctx.apply_update(workload.tree_b, ctx.root / "managed")
        ctx.rels = [rel for rel in ctx._rels(workload.tree_b)]
    update = invoke(ctx, "update")
    rows.append({**{"phase": "update", "arm": arm}, **update,
                 "correct": update.get("output") == expected_b["output"]
                            and update.get("exit") == expected_b["exit"]})
    for rep in range(max(1, warm_reps // 2)):
        after = invoke(ctx, "warm")
        rows.append({**{"phase": "warm_after_update", "arm": arm}, **after,
                     "correct": after.get("output") == expected_b["output"]
                                and after.get("exit") == expected_b["exit"]})

    store = ctx.store.storage() if ctx.store else None
    return {
        "arm": arm,
        "rows": rows,
        "storage": store,
        "generation_bytes": unique_bytes(ctx.generations) if ctx.generations.exists() else 0,
        "live_bytes": unique_bytes(ctx.live),
        "cache_bytes": unique_bytes(ctx.cache),
        "cold_bytes_written": store["bytes_written_this_session"] if store else None,
    }


def summarise(result: dict) -> dict:
    by_phase: dict[str, list[dict]] = {}
    for row in result["rows"]:
        by_phase.setdefault(row["phase"], []).append(row)
    summary = {"arm": result["arm"], "storage": result["storage"],
               "generation_bytes": result["generation_bytes"],
               "live_bytes": result["live_bytes"], "cache_bytes": result["cache_bytes"]}
    for phase, rows in by_phase.items():
        times = [row["seconds"] for row in rows if row.get("status") == "completed"]
        summary[phase] = {
            "n": len(rows),
            "completed": len(times),
            "p50": statistics.median(times) if times else None,
            "p95": pct(times, 0.95),
            "correct": sum(1 for row in rows if row.get("correct")),
            "incorrect": sum(1 for row in rows
                             if row.get("status") == "completed" and not row.get("correct")),
            "stale": sum(1 for row in rows
                         if row.get("status") == "completed" and row.get("stale")),
            "invalid": sum(1 for row in rows if row.get("status") == "invalid"),
            "failed": sum(1 for row in rows if row.get("status") == "failed"),
            "unsupported": sum(1 for row in rows if row.get("status") == "unsupported"),
            "decisions": sorted({row.get("decision") for row in rows}),
            "maxrss_kb": max((row.get("maxrss_kb") or 0) for row in rows),
        }
    return summary


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", required=True, choices=["cpython", "genomics", "ir"])
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/generations2-economics"))
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--series", type=int, default=2)
    parser.add_argument("--warm-reps", type=int, default=5)
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--seed", type=int, default=20261130)
    args = parser.parse_args(argv)

    log = workloads.fetch_all()
    workload = workloads.prepare(args.workload, log)
    scratch = args.scratch / args.workload
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True, exist_ok=True)

    results = []
    order = [arm for arm in args.arms.split(",") if arm]
    for index in range(args.series):
        shuffled = order[:]
        random.Random(args.seed + index).shuffle(shuffled)
        for arm in shuffled:
            try:
                results.append(series(workload, arm, index, scratch, args.warm_reps))
            except Exception as error:
                results.append({"arm": arm, "rows": [], "error": f"{type(error).__name__}: {error}",
                                "storage": None, "generation_bytes": 0, "live_bytes": 0,
                                "cache_bytes": 0})

    summaries = [summarise(result) for result in results]
    payload = {
        "schema": "tracejit.research.generations2.economics/v1",
        "workload": args.workload,
        "provenance": workload.provenance,
        "changes": workload.changes()[:12],
        "change_count": len(workload.changes()),
        "toolchain": workloads.toolchain(),
        "tracejit": str(TRACEJIT),
        "series": args.series,
        "warm_reps": args.warm_reps,
        "summaries": summaries,
        "raw": results,
    }
    output = args.output or (REPO / f"benchmarks/results/generations2/economics-{args.workload}.json")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    print(f"{'arm':<12}{'phase':<20}{'p50':>9}{'p95':>9}{'ok':>4}{'bad':>4}{'decisions'}")
    for summary in summaries:
        for phase in ("cold", "warm", "update", "warm_after_update"):
            row = summary.get(phase)
            if not row:
                continue
            p50 = f"{row['p50']*1000:.1f}ms" if row["p50"] is not None else "-"
            p95 = f"{row['p95']*1000:.1f}ms" if row["p95"] is not None else "-"
            print(f"{summary['arm']:<12}{phase:<20}{p50:>9}{p95:>9}{row['correct']:>4}"
                  f"{row['incorrect']:>4} {','.join(str(d) for d in row['decisions'])}")
    print(f"\nwrote {output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
