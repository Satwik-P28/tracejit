#!/usr/bin/env python3
"""Phase 13 authentic-workload attempt and eligibility census (report sections K and L).

Part 1 asks whether an authentic, versioned workload can be reused at all. It takes three
chronological revisions of one tracked file out of this repository's own history, compresses each
revision with `gzip -9 -c`, and compares a cold run, a warm run and a native run.

Part 2 runs a short census over common tools and records why each is refused, using the engine's own
classification and reasons. Nothing is classified by hand: every verdict below is the engine's.

Usage: phase13_authentic.py --out DIR [--tracejit P] [--root REPO]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
TRACEJIT = ROOT / "target" / "release" / "tracejit"
REVISIONS = ["9f07f7b", "abc3198", "d6a92cd"]
TOOL = "SPEC.md"


def environment(cache: Path) -> dict[str, str]:
    return dict(
        os.environ,
        TRACEJIT_CACHE_DIR=str(cache),
        GLIBC_TUNABLES="glibc.malloc.tcache_count=0",
    )


def tracejit(engine: Path, argv: list[str], cwd: Path, cache: Path):
    completed = subprocess.run(
        [str(engine), "run", "--admission", "always", "--json", "--", *argv],
        cwd=cwd,
        env=environment(cache),
        capture_output=True,
    )
    report = json.loads(completed.stdout) if completed.stdout else None
    return completed, report


def authentic(engine: Path, repo: Path, out: Path) -> list[dict]:
    base = Path(tempfile.mkdtemp(prefix="p13-auth-"))
    cache = base / "cache"
    rows = []
    for revision in REVISIONS:
        revision_file = base / f"{TOOL}.{revision}"
        shown = subprocess.run(
            ["git", "show", f"{revision}:{TOOL}"], cwd=repo, capture_output=True
        )
        revision_file.write_bytes(shown.stdout)
        argv = ["gzip", "-9", "-c", str(revision_file)]
        cold_completed, cold = tracejit(engine, argv, base, cache)
        warm_completed, warm = tracejit(engine, argv, base, cache)
        native = subprocess.run(argv, cwd=base, capture_output=True)
        record = {
            "workload": "gzip -9 -c",
            "revision": revision,
            "bytes_in": len(shown.stdout),
            "bytes_out": len(native.stdout),
            "cold": (cold or {}).get("cache_decision"),
            "warm": (warm or {}).get("cache_decision"),
            "classification": (warm or {}).get("classification"),
            "dependency_count": (warm or {}).get("dependency_count"),
            "reasons": (warm or {}).get("reasons"),
            "warm_matches_native": bytes((warm or {}).get("stdout_bytes") or []) == native.stdout,
            "decoded_matches": subprocess.run(
                ["gzip", "-d", "-c"],
                input=bytes((warm or {}).get("stdout_bytes") or []),
                capture_output=True,
            ).stdout
            == shown.stdout,
            "exit": (warm or {}).get("exit_code"),
        }
        rows.append(record)
        print(json.dumps(record), flush=True)
    shutil.rmtree(base, ignore_errors=True)
    (out / "authentic.json").write_text(json.dumps(rows, indent=1))
    return rows


CENSUS = [
    ("true", ["/bin/true"]),
    ("gzip", ["gzip", "-c", "/etc/hostname"]),
    ("xz", ["xz", "-c", "/etc/hostname"]),
    ("tar", ["tar", "-cf", "/dev/null", "/etc/hostname"]),
    ("sed", ["sed", "-n", "1p", "/etc/hostname"]),
    ("awk", ["awk", "{print}", "/etc/hostname"]),
    ("python3", ["python3", "-c", "print(1)"]),
    ("git", ["git", "--version"]),
    ("cc", ["cc", "--version"]),
]


def census(engine: Path, out: Path) -> list[dict]:
    base = Path(tempfile.mkdtemp(prefix="p13-census-"))
    cache = base / "cache"
    rows = []
    for name, argv in CENSUS:
        completed, first = tracejit(engine, argv, base, cache)
        _, second = tracejit(engine, argv, base, cache)
        rows.append(
            {
                "tool": name,
                "classification": (first or {}).get("classification"),
                "eligible": (first or {}).get("eligible_for_reuse"),
                "first": (first or {}).get("cache_decision"),
                "second": (second or {}).get("cache_decision"),
                "reasons": (first or {}).get("reasons"),
                "exit": (first or {}).get("exit_code"),
            }
        )
        print(json.dumps(rows[-1]), flush=True)
    (out / "census.json").write_text(json.dumps(rows, indent=1))
    shutil.rmtree(base, ignore_errors=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--tracejit", type=Path, default=TRACEJIT)
    parser.add_argument("--root", type=Path, default=ROOT)
    options = parser.parse_args()
    options.out.mkdir(parents=True, exist_ok=True)
    authentic(options.tracejit, options.root, options.out)
    census(options.tracejit, options.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
