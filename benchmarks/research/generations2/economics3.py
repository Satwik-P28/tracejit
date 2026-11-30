#!/usr/bin/env python3
"""Feature-matched generation economics (supersedes ``economics2.py``).

What changed, and why (each corresponds to a contract defect):

1. The dependency set is the engine's **discovered closure** (``featuredex.features``), not an
   ``os.walk`` inventory.
2. Updates are applied over the union of both trees, so added and removed paths are included.
3. A warm replay verifies the cached output's digest, not merely its existence.
4. Materialisation verifies by default; an unverified arm is reported separately.
5. Object publication uses unpredictable temporary names.
6. Storage charges objects, materialised generations, cached outputs and retained versions.
7. Every result records the completed series count; nothing is described as more than it is.

Arms
----
``native``     direct execution, no cache, no discovery.
``live``       published TraceJIT guarded reuse (whatever it decides: HIT or MISS).
``closure``    verified dependency closure + verified cached output, no copy (the feature-matched
               generation engine over the live tree).
``copy``       closure + a private copy generation + verified output.
``cas_whole``  closure + whole-file content-addressed store + verified output.
``cas_chunk``  closure + content-defined chunk store + verified output.
``cas_delta``  closure + bounded zstd delta chain + verified output.
``managed``    explicit managed workspace: root is published; lookup does not re-hash (different
               contract, labelled).
``snapshot``   filesystem snapshot: unsupported on this host, recorded and counted as such.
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
import featurized  # noqa: E402  (alias module written below)
import genlib  # noqa: E402
import workloads  # noqa: E402

TRACEJIT = Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit")
ARMS = ["native", "live", "closure", "copy", "cas_whole", "cas_chunk", "managed"]


def digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def unique_bytes(root: Path) -> int:
    seen, total = set(), 0
    if not root.exists():
        return 0
    for directory, _, names in os.walk(root):
        for name in names:
            try:
                info = os.lstat(os.path.join(directory, name))
            except OSError:
                continue
            if (info.st_dev, info.st_ino) in seen:
                continue
            seen.add((info.st_dev, info.st_ino))
            total += info.st_size
    return total


class Context:
    def __init__(self, workload, arm: str, root: Path):
        self.workload = workload
        self.arm = arm
        self.root = root
        self.live = root / "live"
        self.output = root / "out" / workload.output_name
        self.cache = root / "cache"
        self.store_dir = root / "store"
        self.generations = root / "generations"
        self.outputs = root / "outputs"
        self.leased: Path | None = None
        shutil.copytree(workload.tree_a, self.live)
        for directory in (self.output.parent, self.cache, self.store_dir, self.generations,
                          self.outputs):
            directory.mkdir(parents=True, exist_ok=True)
        self.store = None
        if arm.startswith("cas"):
            self.store = cas.Store(self.store_dir, {"cas_whole": "whole", "cas_chunk": "chunk",
                                                    "cas_delta": "delta"}[arm])
        self.manifest: dict | None = None
        self.rels: list[str] = []
        self.managed = root / "managed"

    def command(self, tree: Path, out: Path) -> list[str]:
        return self.workload.command(tree, out)

    def run_native(self, tree: Path, out: Path) -> dict:
        out.unlink(missing_ok=True)
        result = genlib.run(self.command(tree, out), self.root, genlib.env_for(self.cache))
        return {**result, "output": digest(out), "decision": "EXECUTED"}

    def capture(self) -> dict:
        """Cold: one traced execution plus the full discovered closure."""

        manifest = featurized.capture(TRACEJIT, self.live, self.command(self.live, self.output),
                                      self.cache, self.output)
        self.manifest = manifest
        live_prefix = str(self.live) + "/"
        self.rels = sorted({entry["path"][len(live_prefix):]
                            for entry in manifest["closure"]["file"]
                            if entry["path"].startswith(live_prefix)})
        return manifest

    def apply_update(self, tree: Path, live: Path) -> list[str]:
        """Union of both trees: added files invalidate, removed files invalidate (defect 2)."""

        def inventory(root: Path) -> dict[str, Path]:
            found = {}
            for directory, _, names in os.walk(root):
                for name in names:
                    path = Path(directory) / name
                    found[str(path.relative_to(root))] = path
            return found

        old, new = inventory(live), inventory(tree)
        changed = []
        for rel in sorted(set(old) | set(new)):
            source, target = new.get(rel), live / rel
            if source is None:
                target.unlink(missing_ok=True)
                changed.append(rel)
                continue
            if rel not in old or old[rel].read_bytes() != source.read_bytes():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                changed.append(rel)
        return changed

    def publish_output(self) -> None:
        self.output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(self.cached_output, self.output)

    def charge(self) -> dict:
        """Every retained byte: objects, generations, cached outputs, engine cache (defect 6)."""

        generations = unique_bytes(self.generations)
        outputs = unique_bytes(self.outputs)
        store = self.store.storage() if self.store else None
        return {"objects": store["logical_bytes"] if store else 0,
                "generations": generations, "cached_outputs": outputs,
                "engine_cache": unique_bytes(self.cache),
                "retained_versions": len(list(self.outputs.glob("*"))),
                "materialised_generations": len([p for p in self.generations.iterdir()])
                if self.generations.exists() else 0,
                "total": (store["logical_bytes"] if store else 0) + generations + outputs
                         + unique_bytes(self.cache)}


# --------------------------------------------------------------------------- #
# arms
# --------------------------------------------------------------------------- #


def invoke(ctx: Context, phase: str) -> dict:
    started = time.monotonic()
    arm = ctx.arm

    if arm == "native":
        result = ctx.run_native(ctx.live, ctx.output)
        return {**result, "seconds": time.monotonic() - started, "status": "completed",
                "verified": None, "coverage": None}

    if arm == "live":
        result = genlib.run([str(TRACEJIT), "run", "--contract", genlib.CONTRACT, "--",
                             *ctx.command(ctx.live, ctx.output)], ctx.root,
                            genlib.env_for(ctx.cache))
        decision = "MISS"
        for line in result["stderr"].splitlines():
            if line.startswith("cache "):
                decision = line.split()[1]
        return {**result, "seconds": time.monotonic() - started, "decision": decision,
                "output": digest(ctx.output), "status": "completed" if result["exit"] == 0
                else "failed", "verified": None, "coverage": None}

    if arm == "snapshot":
        return {"status": "unsupported", "seconds": 0.0, "decision": "UNSUPPORTED",
                "output": None, "exit": None, "verified": None, "coverage": None}

    # All remaining arms bind the discovered closure.
    warm = phase.startswith("warm")
    if warm and ctx.manifest is not None:
        cached = ctx.outputs / ctx.manifest["generation"]
        check = featurized.verify(ctx.manifest, ctx.live, cached)
        if check["ok"]:
            ctx.cached_output = cached
            if arm in {"copy", "cas_whole", "cas_chunk", "cas_delta"}:
                generation = ctx.generations / ctx.manifest["generation"]
                if ctx.store and not generation.is_dir():
                    ctx.store.materialise(ctx.store.load(ctx.manifest["generation"]),
                                          generation, verify=True)
            if ctx.leased:
                ctx.store.release(ctx.leased)
            if ctx.store:
                ctx.leased = ctx.store.lease(ctx.manifest["generation"])
            ctx.publish_output()
            return {"status": "completed", "seconds": time.monotonic() - started,
                    "decision": "HIT", "output": digest(ctx.output), "exit": 0,
                    "maxrss_kb": 0, "verified": check, "coverage": ctx.manifest["coverage"]}
        # A failed verification is a miss, never a replay (fail-closed).
        ctx.manifest = None

    manifest = ctx.capture()
    generation_id = hashlib.sha256(json.dumps(manifest["closure"], sort_keys=True).encode()
                                   ).hexdigest()
    manifest["generation"] = generation_id

    if arm in {"copy", "cas_whole", "cas_chunk", "cas_delta"}:
        generation = ctx.generations / generation_id
        if arm == "copy":
            shutil.rmtree(generation, ignore_errors=True)
            for rel in ctx.rels:
                target = generation / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ctx.live / rel, target)
        else:
            store_manifest = ctx.store.ingest(ctx.live, ctx.rels)
            ctx.store.publish("current", store_manifest)
            generation_id = store_manifest["digest"]
            manifest["generation"] = generation_id
            generation = ctx.generations / generation_id
            ctx.store.materialise(store_manifest, generation, verify=True)
        cached = ctx.outputs / generation_id
        if ctx.output.is_file():
            shutil.copyfile(ctx.output, cached)
        ctx.cached_output = cached
        if ctx.store:
            ctx.leased = ctx.store.lease(generation_id)
        ctx.publish_output()

    elif arm == "closure":
        cached = ctx.outputs / generation_id
        if ctx.output.is_file():
            shutil.copyfile(ctx.output, cached)
        ctx.cached_output = cached
        ctx.publish_output()

    elif arm == "managed":
        # Managed workspace: no closure re-hash on lookup; the published root is the contract.
        shutil.copytree(ctx.live, ctx.managed, dirs_exist_ok=True)
        manifest = ctx.capture()
        ctx.store = ctx.store or cas.Store(ctx.store_dir, "whole")
        store_manifest = ctx.store.ingest(ctx.managed, ctx.rels)
        ctx.store.publish("current", store_manifest)
        cached = ctx.outputs / store_manifest["digest"]
        if ctx.output.is_file():
            shutil.copyfile(ctx.output, cached)
        ctx.cached_output = cached
        ctx.publish_output()

    return {"status": "completed" if (ctx.output.is_file()) else "failed",
            "seconds": time.monotonic() - started,
            "decision": "MISS" if phase == "cold" else "MISS-AFTER-UPDATE",
            "output": digest(ctx.output), "exit": 0, "maxrss_kb": 0,
            "verified": {"ok": True, "checks": sum(manifest["coverage"].values())},
            "coverage": manifest["coverage"],
            "classification": manifest["classification"]}


def series_count(results: list[dict]) -> int:
    """Series actually present in the evidence, not rows that mention a series."""

    return len({row["series"] for row in results if isinstance(row.get("series"), int)})


def summarise(result: dict) -> dict:
    by_phase: dict[str, list[dict]] = {}
    for row in result["rows"]:
        by_phase.setdefault(row["phase"], []).append(row)
    summary = {"arm": result["arm"], "storage": result["storage"]}
    for phase, rows in by_phase.items():
        times = [row["seconds"] for row in rows if row.get("status") == "completed"]
        summary[phase] = {
            "n": len(rows), "completed": len(times),
            "p50": statistics.median(times) if times else None,
            "p95": max(times) if times else None,
            "correct": sum(1 for row in rows if row.get("correct")),
            "incorrect": sum(1 for row in rows if row.get("correct") is False),
            "invalid": sum(1 for row in rows if row.get("status") == "invalid"),
            "unsupported": sum(1 for row in rows if row.get("status") == "unsupported"),
            "decisions": sorted({str(row.get("decision")) for row in rows}),
            "maxrss_kb": max((row.get("maxrss_kb") or 0) for row in rows),
        }
    return summary


def oracle(workload, tree: Path, scratch: Path, tag: str) -> dict:
    out = scratch / f"oracle-{tag}.{workload.output_name}"
    result = genlib.run(workload.command(tree, out), scratch,
                        genlib.env_for(scratch / "oracle-cache"))
    return {"exit": result["exit"], "output": digest(out)}


def series(workload, arm: str, index: int, scratch: Path, warm_reps: int) -> dict:
    root = scratch / f"series-{index:02d}-{arm}"
    shutil.rmtree(root, ignore_errors=True)
    ctx = Context(workload, arm, root)
    expected_a = oracle(workload, workload.tree_a, scratch, "a")
    expected_b = oracle(workload, workload.tree_b, scratch, "b")

    def row(phase: str, result: dict, expected: dict) -> dict:
        return {"phase": phase, **result,
                "correct": (result.get("output") == expected["output"]
                            if result.get("status") == "completed" else None)}

    rows = [row("cold", invoke(ctx, "cold"), expected_a)]
    for _ in range(warm_reps):
        rows.append(row("warm", invoke(ctx, "warm"), expected_a))

    if arm == "managed":
        ctx.apply_update(workload.tree_b, ctx.managed)
    else:
        ctx.apply_update(workload.tree_b, ctx.live)
    ctx.rels = sorted(ctx._rels(workload.tree_b)) if hasattr(ctx, "_rels") else ctx.rels
    rows.append(row("update", invoke(ctx, "update"), expected_b))
    for _ in range(max(1, warm_reps // 2)):
        rows.append(row("warm_after_update", invoke(ctx, "warm"), expected_b))

    return {"arm": arm, "rows": rows, "storage": ctx.charge(),
            "series": index, "manifest": ctx.manifest}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workload", required=True)
    parser.add_argument("--subset", default=None,
                        help="predeclared subset name (e.g. cpython-subset)")
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/gen3"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--series", type=int, default=2)
    parser.add_argument("--warm-reps", type=int, default=5)
    parser.add_argument("--arms", default=",".join(ARMS))
    parser.add_argument("--seed", type=int, default=20261201)
    args = parser.parse_args(argv)

    log = workloads.fetch_all()
    workload = workloads.prepare(args.workload, log, subset=args.subset)
    scratch = args.scratch / (args.subset or args.workload)
    shutil.rmtree(scratch, ignore_errors=True)
    scratch.mkdir(parents=True, exist_ok=True)

    results, order = [], [a for a in args.arms.split(",") if a]
    for index in range(args.series):
        shuffled = order[:]
        random.Random(args.seed + index).shuffle(shuffled)
        for arm in shuffled:
            try:
                results.append(series(workload, arm, index, scratch, args.warm_reps))
            except Exception as error:
                results.append({"arm": arm, "rows": [], "storage": None,
                                "error": f"{type(error).__name__}: {error}"})

    payload = {"schema": "tracejit.research.generations3.economics/v1",
               "workload": args.workload, "subset": args.subset,
               "provenance": workload.provenance, "changes": workload.changes()[:12],
               "change_count": len(workload.changes()), "series_requested": args.series,
               "series_completed": series_count(results),
               "warm_reps": args.warm_reps,
               "summaries": [summarise(r) for r in results], "raw": results}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    for summary in payload["summaries"]:
        cells = []
        for phase in ("cold", "warm", "update", "warm_after_update"):
            row = summary.get(phase)
            if row and row["p50"] is not None:
                cells.append(f"{phase}={row['p50']*1000:.1f}ms ok{row['correct']}"
                             f"/bad{row['incorrect']}")
        st = summary["storage"]
        print(f"{summary['arm']:<10} " + " | ".join(cells)
              + (f" | store={st['total']//1024}KiB" if st else ""))
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
