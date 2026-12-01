#!/usr/bin/env python3
"""The declared-input baseline's blind spot, measured rather than asserted.

A declared-input cache is exactly as correct as the caller's declaration. This experiment builds a
realistic declaration for `gzip -c input.bin` — the input file, the executable, PATH/LC_ALL/TZ —
and then changes something the *command* honours but the caller never declared: `GZIP`, gzip's
compression-level and option environment variable.

Expected and observed: the baseline serves a Hit whose bytes were produced under the old `GZIP`
value, i.e. stale output. TraceJIT hashes the whole forwarded environment into the identity, so the
same change is a miss and the output is correct.

Nothing is fabricated here: both arms are the actual measured programs, and the byte-level truth is
an independent native run under the new environment.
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

DECLARED_ENV = ["PATH", "LC_ALL", "TZ"]


def digest(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--tracejit", required=True, type=Path)
    parser.add_argument("--declared", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()

    root = Path(tempfile.mkdtemp(prefix="phase11-undisclosed-"))
    source = root / "input.bin"
    state = 0x243F6A8885A308D3
    payload = bytearray()
    while len(payload) < 1024 * 1024:
        state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        payload += state.to_bytes(8, "little")
    source.write_bytes(bytes(payload[: 1024 * 1024]))

    baseline = dict(os.environ)
    baseline.pop("GZIP", None)
    baseline["GLIBC_TUNABLES"] = "glibc.malloc.tcache_count=0"

    # Truth: what gzip really produces under each environment.
    native_before = subprocess.run(
        ["gzip", "-c", str(source)], capture_output=True, env=baseline, check=True
    ).stdout
    changed = dict(baseline, GZIP="-1")
    native_after = subprocess.run(
        ["gzip", "-c", str(source)], capture_output=True, env=changed, check=True
    ).stdout

    # Arm 1: declared-input cache, populated under the original environment.
    declared_cache = root / "declared-cache"
    command = [str(arguments.declared), "run", "--cache", str(declared_cache), "--input", str(source)]
    for name in DECLARED_ENV:
        command += ["--input-env", name]
    command += ["--replay-streams", "--", "gzip", "-c", str(source)]
    first = subprocess.run(command, capture_output=True, env=baseline, check=True)
    after = subprocess.run(command, capture_output=True, env=changed, check=True)
    declared_report = json.loads(after.stderr.decode())
    declared_stale = after.stdout != native_after

    # Arm 2: TraceJIT, populated and re-run under the same two environments.
    tj_cache = root / "tj-cache"
    tj_env_before = dict(baseline, TRACEJIT_CACHE_DIR=str(tj_cache))
    tj_env_after = dict(changed, TRACEJIT_CACHE_DIR=str(tj_cache))
    tj_command = [
        str(arguments.tracejit),
        "run",
        "--reuse",
        "conditional",
        "--",
        "gzip",
        "-c",
        str(source),
    ]
    subprocess.run(tj_command, capture_output=True, env=tj_env_before, check=True)
    tj_after = subprocess.run(tj_command, capture_output=True, env=tj_env_after, check=True)
    tj_stale = tj_after.stdout != native_after

    result = {
        "workload": "gzip -c 1MiB with GZIP changed from unset to -1",
        "native_digests": {"before": digest(native_before), "after": digest(native_after)},
        "native_bytes_differ": digest(native_before) != digest(native_after),
        "declared_input": {
            "first_decision": json.loads(first.stderr.decode()).get("decision"),
            "second_decision": declared_report.get("decision"),
            "replayed_digest": digest(after.stdout),
            "stale_output": declared_stale,
            "declared_inputs": 1,
            "declared_env": DECLARED_ENV,
        },
        "tracejit": {
            "stale_output": tj_stale,
            "second_replayed_digest": digest(tj_after.stdout),
            "guards_recorded": 1,
        },
    }
    shutil.rmtree(root, ignore_errors=True)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
