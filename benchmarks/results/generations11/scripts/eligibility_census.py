#!/usr/bin/env python3
"""Which realistic workloads does TraceJIT actually admit on this host?

The brief is explicit that nothing may be assumed eligible. This census runs each candidate twice
under explicit reuse and records the engine's own verdict and refusal reasons. A candidate that
refuses is reported as refused, with its cost, and is never replaced by a synthetic workload.

Each case is exercised with a *fresh* cache and with the output file removed before every
invocation, because an existing output turns the second run's `O_EXCL`-style create into a failed
effect, which is a different (and legitimate) refusal.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CASES = {
    # name: (argv template using {input}/{output}, needs_input)
    "gzip": (["gzip", "-kf", "{input}"], True),
    "gzip-stdout": (["gzip", "-c", "{input}"], True),
    "bzip2": (["bzip2", "-kf", "{input}"], True),
    "bzip2-stdout": (["bzip2", "-c", "{input}"], True),
    "xz": (["xz", "-kf", "{input}"], True),
    "cat": (["cat", "{input}"], True),
    "sha256sum": (["sha256sum", "{input}"], True),
    "sed": (["sed", "-e", "s/[0-9]/#/g", "{input}"], True),
    "sort": (["sort", "{input}"], True),
    "wc": (["wc", "-c", "{input}"], True),
    "true": (["/bin/true"], False),
    "printf": (["/bin/echo", "hello"], False),
}


def run(binary: Path, cache: Path, argv: list[str], cwd: Path) -> dict:
    environment = dict(os.environ)
    environment["TRACEJIT_CACHE_DIR"] = str(cache)
    environment["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"
    environment.pop("TRACEJIT_ADMISSION", None)
    process = subprocess.run(
        [str(binary), "run", "--json", "--admission", "always", "--", *argv],
        capture_output=True,
        cwd=cwd,
        env=environment,
    )
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError:
        return {"exit": process.returncode, "unparseable": process.stdout[:200].decode(errors="replace"),
                "stderr": process.stderr[-300:].decode(errors="replace")}
    return {
        "exit": process.returncode,
        "decision": report.get("cache_decision"),
        "classification": report.get("classification"),
        "eligible": report.get("eligible_for_reuse"),
        "reasons": report.get("reasons"),
        "runtime_ns": report.get("runtime_ns"),
        "dependency_count": report.get("dependency_count"),
        "output_count": report.get("output_count"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--size", type=int, default=1024 * 1024)
    arguments = parser.parse_args()

    root = Path(tempfile.mkdtemp(prefix="phase11-census-"))
    source = root / "input.bin"
    state = 0x243F6A8885A308D3
    payload = bytearray()
    while len(payload) < arguments.size:
        state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        payload += state.to_bytes(8, "little")
    source.write_bytes(bytes(payload[: arguments.size]))

    census = {}
    for name, (template, needs_input) in CASES.items():
        work = root / name
        work.mkdir()
        shutil.copy2(source, work / "input.bin")
        argv = [
            part.format(input="input.bin", output="input.bin.out") for part in template
        ]
        cache = root / f"cache-{name}"
        first = run(arguments.binary, cache, argv, work)
        for stale in work.glob("input.bin.*"):
            stale.unlink()
        second = run(arguments.binary, cache, argv, work)
        census[name] = {"first": first, "second": second}
        print(
            f"{name:14s} class={str(first.get('classification')):18s} "
            f"first={str(first.get('decision')):11s} second={str(second.get('decision')):11s} "
            f"reasons={first.get('reasons')}",
            flush=True,
        )

    shutil.rmtree(root, ignore_errors=True)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(census, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
