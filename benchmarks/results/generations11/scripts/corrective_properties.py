#!/usr/bin/env python3
"""Phase 11 corrective-release property probe.

Seven properties were named for review. This script measures the ones that can be measured from
outside the process; each result is recorded verbatim rather than summarised, so the report can
quote it:

  P3  explicit reuse discloses its conditional nature (text and JSON reports)
  P4  an unknown admission value fails closed (flag and environment)
  P5  explicit native selection overrides environment configuration  [research branch only]
  P6  ordinary execution does not require a usable cache
  P7  corrupt cache state cannot break ordinary execution

P1/P2 (published default replays; corrective default does not) are covered by
`hidden_channels_probe.py`.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def report() -> dict:
    return {}


def capture(argv: list, environment: dict) -> dict:
    process = subprocess.run(argv, capture_output=True, env=environment)
    return {
        "argv": argv,
        "exit": process.returncode,
        "stdout": process.stdout.decode(errors="replace"),
        "stderr": process.stderr.decode(errors="replace"),
    }


def json_report(result: dict) -> dict:
    try:
        return json.loads(result["stdout"])
    except (json.JSONDecodeError, KeyError):
        return {}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--label", required=True)
    parser.add_argument("--out", required=True, type=Path)
    arguments = parser.parse_args()

    binary = str(arguments.binary)
    scratch = Path(tempfile.mkdtemp(prefix="phase11-props-"))
    base = dict(os.environ)
    base.pop("TRACEJIT_ADMISSION", None)
    findings: dict = {"label": arguments.label, "binary": binary, "checks": {}}

    # ---- P3: does explicit reuse say what it is assuming? -----------------------------------
    cache = scratch / "p3"
    environment = dict(base, TRACEJIT_CACHE_DIR=str(cache))
    first = capture([binary, "run", "--admission", "always", "--", "/bin/true"], environment)
    second = capture([binary, "run", "--admission", "always", "--", "/bin/true"], environment)
    text = first["stderr"] + first["stdout"] + second["stderr"] + second["stdout"]
    findings["checks"]["P3_explicit_reuse_disclosure"] = {
        "first_exit": first["exit"],
        "second_exit": second["exit"],
        "mentions_conditional": "conditional" in text.lower(),
        "mentions_assumes": "assum" in text.lower(),
        "mentions_uncertified": any(
            word in text.lower() for word in ("not certified", "uncertified", "not a proof")
        ),
        "text_sample": text[-1200:],
    }

    # ---- P4: unknown admission values fail closed -------------------------------------------
    unknown_flag = capture(
        [binary, "run", "--admission", "sometimes", "--", "/bin/true"],
        dict(base, TRACEJIT_CACHE_DIR=str(scratch / "p4a")),
    )
    unknown_env = capture(
        [binary, "run", "--", "/bin/true"],
        dict(base, TRACEJIT_ADMISSION="sometimes", TRACEJIT_CACHE_DIR=str(scratch / "p4b")),
    )
    findings["checks"]["P4_unknown_admission"] = {
        "flag_exit": unknown_flag["exit"],
        "flag_names_problem": "sometimes" in unknown_flag["stderr"],
        "env_exit": unknown_env["exit"],
        "env_names_problem": "sometimes" in unknown_env["stderr"] + unknown_env["stdout"],
    }

    # ---- P5: explicit native selection beats the environment (research branch) ---------------
    override_cache = scratch / "p5"
    override_environment = dict(
        base, TRACEJIT_ADMISSION="always", TRACEJIT_CACHE_DIR=str(override_cache)
    )
    warm = capture([binary, "run", "--json", "--", "/bin/true"], override_environment)
    warm_report = json_report(warm)
    native = capture(
        [binary, "run", "--json", "--reuse", "native", "--", "/bin/true"], override_environment
    )
    native_report = json_report(native)
    findings["checks"]["P5_native_overrides_environment"] = {
        "supported": native["exit"] == 0,
        "warm_decision": warm_report.get("cache_decision"),
        "native_selection_decision": native_report.get("cache_decision"),
        "native_selection_mode": native_report.get("reuse_mode"),
        "stderr": native["stderr"][-400:] if native["exit"] != 0 else "",
    }

    # ---- P6: ordinary execution needs no usable cache ---------------------------------------
    unusable = "/proc/phase11-no-such-directory/cache"
    no_cache = capture(
        [binary, "run", "--json", "--", "/bin/true"],
        dict(base, TRACEJIT_CACHE_DIR=unusable),
    )
    findings["checks"]["P6_no_cache_needed"] = {
        "exit": no_cache["exit"],
        "decision": json_report(no_cache).get("cache_decision"),
        "stderr_tail": no_cache["stderr"][-400:],
    }

    # ---- P7: corrupt cache cannot break ordinary execution ----------------------------------
    corrupt = scratch / "p7"
    corrupt.mkdir(parents=True, exist_ok=True)
    # A directory where a database file would be, plus junk records: the worst shape a cache can
    # present to an ordinary invocation.
    for name in ("cache.sqlite", "cache.db", "index.sqlite"):
        (corrupt / name).write_bytes(b"\x00not a database\x00")
    (corrupt / "records").mkdir(exist_ok=True)
    (corrupt / "records" / "garbage").write_bytes(os.urandom(4096))
    corrupt_run = capture(
        [binary, "run", "--json", "--", "/bin/true"],
        dict(base, TRACEJIT_CACHE_DIR=str(corrupt)),
    )
    findings["checks"]["P7_corrupt_cache"] = {
        "exit": corrupt_run["exit"],
        "decision": json_report(corrupt_run).get("cache_decision"),
        "stderr_tail": corrupt_run["stderr"][-400:],
    }

    shutil.rmtree(scratch, ignore_errors=True)
    arguments.out.parent.mkdir(parents=True, exist_ok=True)
    arguments.out.write_text(json.dumps(findings, indent=2))
    print(json.dumps(findings["checks"], indent=2)[:6000])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
