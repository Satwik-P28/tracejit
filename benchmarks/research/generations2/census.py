#!/usr/bin/env python3
"""Refusal census and eligibility experiment (Research 04, Phase C).

The engine's refusal reasons are the unit of analysis.  This script captures one real execution of
each workload under the published engine and records, per variant:

* classification and reason count, with temporary-suffix collapse (``unique_reasons``);
* a frequency distribution over refusal classes, including the kernel syscall number when the
  engine reports one;
* guard count and dependency coverage, so eligibility changes cannot be confused with a weaker
  closure.

Variants are **argv-level** because the workloads run under ``python3 -I``, which implies ``-E``:
``PYTHONDONTWRITEBYTECODE`` and friends are ignored by the child, so an environment-based variant
would be a no-op that looks like evidence.  That trap is exactly why the first run of this
experiment is preserved in ``NEGATIVE_RESULTS.md``.

The variants are workload configuration, not classifier changes:

``baseline``       the invocation as recorded in the previous round;
``no_bytecode``    ``-B``: CPython never attempts bytecode-cache writes;
``pycache_prefix`` ``-X pycache_prefix=<writable>``: the writes succeed in a throwaway directory.

An eligibility gain is only reported when the closure still contains every guarded class; a variant
that reduced the guard set would not be comparable.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "generations"))

import featurized  # noqa: E402
import workloads  # noqa: E402

TRACEJIT = Path("/tmp/base/tracejit-v0.3.0-beta.1-x86_64-unknown-linux-gnu/tracejit")
SYSCALL_NAMES = {5: "fstat", 72: "fcntl", 436: "close_range", 437: "openat2", 257: "openat",
                 262: "newfstatat", 9: "mmap", 10: "mprotect", 13: "rt_sigaction"}


def classify(reason: str) -> str:
    if reason.startswith("failed filesystem effect"):
        match = re.search(r"errno (\d+)", reason)
        return f"failed_fs_effect_errno{match.group(1) if match else '?'}"
    if "inherited" in reason and "fcntl" in reason:
        return "fcntl_inherited_fd"
    if "fcntl" in reason:
        return "fcntl_other"
    if reason.startswith("pipe "):
        return "pipe"
    if "clone file-descriptor" in reason:
        return "clone_fd_sharing"
    match = re.search(r"unmodeled successful syscall (\d+)", reason)
    if match:
        return f"unmodeled_syscall_{match.group(1)}_{SYSCALL_NAMES.get(int(match.group(1)), '?')}"
    return "other"


def variant_argv(argv: list[str], variant: str, prefix: Path) -> list[str]:
    if variant == "baseline":
        return argv
    if variant == "no_bytecode":
        return [argv[0], "-B", *argv[1:]]
    if variant == "pycache_prefix":
        return [argv[0], f"-X", f"pycache_prefix={prefix}", *argv[1:]]
    raise ValueError(variant)


def run_variant(workload, variant: str, root: Path) -> dict:
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True)
    live = root / "live"
    shutil.copytree(workload.tree_a, live)
    output = root / "out" / workload.output_name
    output.parent.mkdir(parents=True)
    cache = root / "cache"
    prefix = root / "pycache"
    prefix.mkdir()
    argv = variant_argv(workload.command(live, output), variant, prefix)
    manifest = featurized.capture(TRACEJIT, live, argv, cache, output)
    reasons = manifest["classification_reasons"]
    buckets = Counter(classify(reason) for reason in reasons)
    # Collapse CPython's per-process temporary names so duplicated attempts are visible.
    unique = {re.sub(r"\.\d{6,}$", "", reason) for reason in reasons}
    paths = Counter()
    for reason in reasons:
        match = re.search(r"effect is not guardable: (\S+)", reason)
        if match:
            paths[str(Path(re.sub(r"\.\d{6,}$", "", match.group(1))).parent)] += 1
    return {"classification": manifest["classification"], "reasons": len(reasons),
            "unique_reasons": len(unique), "buckets": dict(sorted(buckets.items())),
            "top_directories": dict(paths.most_common(5)),
            "guards": manifest["guard_count"], "coverage": manifest["coverage"],
            "exit": manifest["exit"], "output_sha256": manifest["output"]["sha256"],
            "argv_variant": argv[:3], "other_reasons": [r for r in reasons
                                                        if classify(r) == "other"][:4]}


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workloads", default="ir:cpython-subset,cpython:cpython-subset,genomics:")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, default=Path("/tmp/census4"))
    args = parser.parse_args(argv)
    log = workloads.fetch_all()
    report = {"schema": "tracejit.research.generations4.census/v1",
              "tracejit": str(TRACEJIT), "workloads": {}}
    for spec in args.workloads.split(","):
        name, _, subset = spec.partition(":")
        workload = workloads.prepare(name, log, subset=subset or None)
        entry = {"subset": subset or None,
                 "change_count": len(workload.changes()),
                 "provenance": workload.provenance, "variants": {}}
        for variant in ("baseline", "no_bytecode", "pycache_prefix"):
            print(f"census {name} {variant} ...", flush=True)
            entry["variants"][variant] = run_variant(
                workload, variant, args.scratch / f"{name}-{variant}")
        report["workloads"][name] = entry
        for variant, row in entry["variants"].items():
            print(f"  {variant:<15} {row['classification']:<8} reasons={row['reasons']:>3} "
                  f"unique={row['unique_reasons']:>3} guards={row['guards']:>3} "
                  f"{row['buckets']}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"wrote {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
