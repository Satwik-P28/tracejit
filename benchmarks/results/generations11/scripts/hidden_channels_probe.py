#!/usr/bin/env python3
"""Phase 11 corrective-release probe: does an ordinary invocation serve a hidden-channel record?

This is deliberately *not* a pass/fail gate on the engine's contract. It records, per published and
corrective binary, what an ordinary invocation does and what an explicit opt-in does:

  ordinary   `tracejit run --json -- <fixture> <channel>`   (no policy flags at all)
  explicit   the same with `--admission always`

The three channels are the Phase 6 counterexamples: `RDTSC`, `AT_RANDOM` from the auxiliary vector,
and a code address observed without any intercepted syscall. Each differs between two native runs, so
a served record is identifiable from its bytes alone: it repeats an earlier value and therefore
cannot equal the current native output.

What the probe establishes
  * whether the default path can reach the record at all (corrective: no),
  * whether explicit reuse still reaches it (corrective: yes — the documented condition),
  * whether a genuine HIT occurred before any replay claim is made (a `Reused` decision plus a
    recorded `stdout_bytes` field), so no arm can pass vacuously by running the command natively.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

CHANNELS = ("rdtsc", "auxv", "addr", "getcpu")


def run(binary: Path, cache: Path, argv: list[str], extra: list[str]) -> dict:
    environment = dict(os.environ)
    environment["TRACEJIT_CACHE_DIR"] = str(cache)
    environment.pop("TRACEJIT_ADMISSION", None)
    process = subprocess.run(
        [str(binary), "run", "--json", *extra, "--", *argv],
        capture_output=True,
        env=environment,
    )
    record: dict = {"exit": process.returncode}
    try:
        report = json.loads(process.stdout)
    except json.JSONDecodeError:
        record["unparseable"] = process.stdout.decode(errors="replace")[:400]
        record["stderr"] = process.stderr.decode(errors="replace")[:400]
        return record
    record["decision"] = report.get("cache_decision")
    record["classification"] = report.get("classification")
    record["reuse_mode"] = report.get("reuse_mode")
    record["certified"] = report.get("certified")
    record["stdout"] = bytes(report.get("stdout_bytes") or []).decode(errors="replace").strip()
    return record


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--fixture", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--label", required=True)
    arguments = parser.parse_args()

    scratch = Path(tempfile.mkdtemp(prefix="phase11-hidden-"))
    results = {"label": arguments.label, "binary": str(arguments.binary), "channels": {}}

    for channel in CHANNELS:
        native = [
            subprocess.run(
                [str(arguments.fixture), channel], capture_output=True
            ).stdout.decode(errors="replace").strip()
            for _ in range(3)
        ]
        entry = {"native_outputs": native, "native_distinct": len(set(native))}

        cache = scratch / f"ordinary-{channel}"
        ordinary = [run(arguments.binary, cache, [str(arguments.fixture), channel], []) for _ in range(3)]
        entry["ordinary"] = {
            "decisions": [step.get("decision") for step in ordinary],
            "mode": ordinary[-1].get("reuse_mode"),
            "classification": ordinary[-1].get("classification"),
            "cache_created": cache.exists(),
            "served_a_record": any(step.get("decision") == "Reused" for step in ordinary),
            "replayed_bytes": [step.get("stdout") for step in ordinary],
            "replay_incorrect": any(
                step.get("decision") == "Reused" and step.get("stdout") not in native
                for step in ordinary
            ),
        }

        explicit_cache = scratch / f"explicit-{channel}"
        explicit = [
            run(
                arguments.binary,
                explicit_cache,
                [str(arguments.fixture), channel],
                ["--admission", "always"],
            )
            for _ in range(3)
        ]
        entry["explicit"] = {
            "decisions": [step.get("decision") for step in explicit],
            "mode": explicit[-1].get("reuse_mode"),
            "served_a_record": any(step.get("decision") == "Reused" for step in explicit),
            "replay_incorrect": any(
                step.get("decision") == "Reused" and step.get("stdout") not in native
                for step in explicit
            ),
            "replayed_bytes": [step.get("stdout") for step in explicit],
        }
        results["channels"][channel] = entry
        print(
            f"{channel:7s} native_distinct={entry['native_distinct']} "
            f"ordinary={entry['ordinary']['decisions']} "
            f"ordinary_incorrect={entry['ordinary']['replay_incorrect']} "
            f"explicit={entry['explicit']['decisions']} "
            f"explicit_incorrect={entry['explicit']['replay_incorrect']}",
            flush=True,
        )

    shutil.rmtree(scratch, ignore_errors=True)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(results, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
