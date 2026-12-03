#!/usr/bin/env python3
"""Pass 002: is an inherited descriptor's `fstat` a safe eligibility extension?

The Pass 001 census reported `fstat` on an inherited descriptor as unmodelled in 16
workloads. The tempting change is to admit it: the descriptor number is fixed, the read
offset is already guarded, and the call is process-local. This experiment tests that.

1. The adversarial counterexample. A C fixture calls `fstat(0)` and writes the reported
   size to its own output. The recorded run reads a file, the harness appends to that same
   file from outside the process, and the warm run is compared with a fresh native twin.
   The value changes while *nothing the process did* changed, so an engine that modelled
   `fstat` on an inherited descriptor as "just its flags" would replay the old size. The
   engine must refuse, and the refusal must still produce the native bytes.

2. The narrow class that would be safe. The same `fstat` whose *result the program ignores*
   is safe to admit; the experiment shows it is still refused today, so the blocking cost
   is the classification, not the value.

3. A census: for each command, whether `fstat` on an inherited descriptor is the *only*
   unmodelled observation. That separates "fewer classification errors" from "newly
   reusable workloads", and the counterexample is why the count is not a gain.

Usage:
    python3 benchmarks/pass002/eligibility_fstat.py --binary target/release/tracejit \
        --output benchmarks/results/pass002/eligibility
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

CONTRACT = "allocator-entropy-v1"

STAT_C = r"""
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
/* The value of an inherited descriptor's fstat decides the output. */
int main(void) {
  struct stat st;
  if (fstat(0, &st) != 0) return 1;
  char buf[64];
  int n = 0;
  long long value = (long long)st.st_size;
  if (value == 0) { buf[n++] = '0'; }
  while (value > 0) { buf[n++] = (char)('0' + value % 10); value /= 10; }
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) return 1;
  if (write(out, buf, (size_t)n) != n) return 1;
  if (write(out, "\n", 1) != 1) return 1;
  return close(out);
}
"""

STAT_BLIND_C = r"""
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
/* The same fstat, but the program ignores its result: the output is constant. */
int main(void) {
  struct stat st;
  (void)fstat(0, &st);
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) return 1;
  if (write(out, "constant\n", 9) != 9) return 1;
  return close(out);
}
"""

STAT_INO_C = r"""
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>
/* The inode of the inherited pipe is what the output depends on. */
int main(void) {
  struct stat st;
  if (fstat(0, &st) != 0) return 1;
  char buf[64];
  int n = 0;
  unsigned long long value = (unsigned long long)st.st_ino;
  if (value == 0) { buf[n++] = '0'; }
  while (value > 0) { buf[n++] = (char)('0' + value % 10); value /= 10; }
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) return 1;
  if (write(out, buf, (size_t)n) != n) return 1;
  if (write(out, "\n", 1) != 1) return 1;
  return close(out);
}
"""

FIXTURES = {
    "stat-in": STAT_C,
    "stat-blind": STAT_BLIND_C,
    "stat-ino": STAT_INO_C,
}

CENSUS = [
    ("cp", ["cp", "in.txt", "out.txt"]),
    ("gzip", ["gzip", "-6", "-c", "in.txt"]),
    ("bzip2", ["bzip2", "-c", "in.txt"]),
    ("tar", ["tar", "-cf", "out.tar", "in.txt"]),
    ("md5sum", ["md5sum", "in.txt"]),
    ("sha256sum", ["sha256sum", "in.txt"]),
    ("sed", ["sed", "-n", "1,5p", "in.txt"]),
    ("wc", ["wc", "-c", "in.txt"]),
    ("sort", ["sort", "-u", "in.txt"]),
    ("head", ["head", "-c", "1000", "in.txt"]),
    ("tail", ["tail", "-n", "5", "in.txt"]),
    ("cut", ["cut", "-d", " ", "-f1", "in.txt"]),
    ("cat", ["cat", "in.txt"]),
    ("tr", ["tr", "a-z", "A-Z", "in.txt"]),
    ("ls", ["ls"]),
    ("find", ["find", ".", "-name", "in.txt"]),
]


def env_for(cache: Path) -> dict:
    return {
        "PATH": os.environ["PATH"],
        "HOME": os.environ.get("HOME", "/tmp"),
        "LC_ALL": "C",
        "TZ": "UTC",
        "TRACEJIT_CACHE_DIR": str(cache),
        "TRACEJIT_ADMISSION": "always",
    }


def run(binary: Path, workspace: Path, cache: Path, argv, stdin_bytes=None, stdin_file=None):
    # `stdin_file` is the point of the counterexample: the inherited descriptor must be a
    # regular file whose status another process can change, not a pipe.
    if stdin_file is not None:
        with open(stdin_file, "rb") as handle:
            return subprocess.run(
                [str(binary), "run", "--json", "--contract", CONTRACT, "--", *argv],
                cwd=workspace,
                env=env_for(cache),
                stdin=handle,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
    return subprocess.run(
        [str(binary), "run", "--json", "--contract", CONTRACT, "--", *argv],
        cwd=workspace,
        env=env_for(cache),
        input=stdin_bytes or b"",
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )


def parse(completed) -> dict:
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {}


def build_fixtures(root: Path) -> None:
    for name, source in FIXTURES.items():
        src = root / f"{name}.c"
        src.write_text(source)
        completed = subprocess.run(
            ["cc", "-O0", "-Wall", "-Wextra", "-o", str(root / name), str(src)],
            capture_output=True,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(completed.stderr.decode("utf-8", "replace"))


def counterexample(binary: Path, root: Path) -> dict:
    """The record whose value changes with no action of the process."""
    workspace = root / "counterexample"
    workspace.mkdir()
    for name in FIXTURES:
        shutil.copy(root / "fixtures" / name, workspace / name)
    payload = "alpha beta gamma\n" * 40
    (workspace / "in.txt").write_text(payload)
    cache = root / "counterexample-cache"

    cold = parse(
        run(binary, workspace, cache, ["./stat-in"], stdin_file=workspace / "in.txt")
    )
    recorded = (workspace / "out.txt").read_text() if (workspace / "out.txt").is_file() else None

    # Another process appends to the file the inherited descriptor reads. The traced
    # program performs exactly the same calls as the recorded run.
    with open(workspace / "in.txt", "a") as handle:
        handle.write("appended by another process\n")

    with open(workspace / "in.txt", "rb") as handle:
        native = subprocess.run(
            ["./stat-in"],
            cwd=workspace,
            stdin=handle,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "LC_ALL": "C", "TZ": "UTC"},
        )
    native_value = (workspace / "out.txt").read_text()

    warm = parse(
        run(binary, workspace, cache, ["./stat-in"], stdin_file=workspace / "in.txt")
    )
    warm_value = (workspace / "out.txt").read_text() if (workspace / "out.txt").is_file() else None
    return {
        "case": "inherited-fstat-value-changes",
        "cold_decision": cold.get("cache_decision"),
        "cold_classification": cold.get("classification"),
        "recorded_output": recorded,
        "native_output": native_value,
        "warm_decision": warm.get("cache_decision"),
        "warm_classification": warm.get("classification"),
        "warm_reasons": warm.get("reasons"),
        "warm_output": warm_value,
        "reused": warm.get("cache_decision") == "Reused",
        "served_native_value": warm_value == native_value,
        "recorded_value_is_stale": recorded != native_value,
        "native_exit": native.returncode,
    }


def pipe_identity(root: Path) -> dict:
    """A fresh pipe per run: the inherited inode changes while the calls do not."""
    workspace = root / "pipe-identity"
    workspace.mkdir()
    for name in FIXTURES:
        shutil.copy(root / "fixtures" / name, workspace / name)
    values = []
    for _ in range(2):
        completed = subprocess.run(
            ["./stat-ino"],
            cwd=workspace,
            input=b"same bytes\n",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={"PATH": os.environ["PATH"], "LC_ALL": "C", "TZ": "UTC"},
        )
        if completed.returncode != 0:
            return {"case": "inherited-pipe-identity", "failed": completed.returncode}
        values.append((workspace / "out.txt").read_text().strip())
    return {
        "case": "inherited-pipe-identity",
        "two_fresh_pipes": values,
        "identity_changes_without_process_action": values[0] != values[1],
        "note": (
            "the same program with the same stdin bytes reports a different inherited "
            "pipe inode on each run, so any recorded identity is stale on reuse"
        ),
    }


def blind(binary: Path, root: Path) -> dict:
    """The same call whose result the program ignores: safe, but still refused."""
    workspace = root / "blind"
    workspace.mkdir()
    for name in FIXTURES:
        shutil.copy(root / "fixtures" / name, workspace / name)
    (workspace / "in.txt").write_text("alpha\n")
    cache = root / "blind-cache"
    stdin_bytes = b"alpha\n"
    cold = parse(run(binary, workspace, cache, ["./stat-blind"], stdin_bytes))
    if (workspace / "out.txt").is_file():
        (workspace / "out.txt").unlink()
    warm = parse(run(binary, workspace, cache, ["./stat-blind"], stdin_bytes))
    return {
        "case": "inherited-fstat-ignored",
        "cold_decision": cold.get("cache_decision"),
        "cold_classification": cold.get("classification"),
        "warm_decision": warm.get("cache_decision"),
        "warm_classification": warm.get("classification"),
        "warm_reasons": warm.get("reasons"),
        "reused": warm.get("cache_decision") == "Reused",
    }


def census(binary: Path, root: Path) -> list[dict]:
    workspace = root / "census"
    workspace.mkdir()
    (workspace / "in.txt").write_text("alpha beta gamma\n" * 200)
    cache = root / "census-cache"
    rows = []
    for name, argv in CENSUS:
        for output in ("out.txt", "out.tar"):
            if (workspace / output).is_file():
                (workspace / output).unlink()
        report = parse(run(binary, workspace, cache, argv))
        reasons = report.get("reasons") or []
        unmodelled = [
            reason for reason in reasons if reason.startswith("unmodeled")
        ]
        # The engine names this class "descriptor metadata on fd N has no private named
        # object"; keep matching the wording, not the syscall number it was decoded from.
        fstat = [reason for reason in unmodelled if "descriptor metadata" in reason]
        rows.append(
            {
                "command": name,
                "decision": report.get("cache_decision"),
                "classification": report.get("classification"),
                "unmodelled": len(unmodelled),
                "unmodelled_fstat": len(fstat),
                "fstat_is_the_sole_blocker": bool(fstat) and len(fstat) == len(unmodelled),
                "example": unmodelled[:2],
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", required=True)
    parser.add_argument("--output", default="benchmarks/results/pass002/eligibility")
    args = parser.parse_args()
    binary = Path(args.binary).resolve()
    output_dir = Path(__file__).resolve().parents[2] / args.output
    output_dir.mkdir(parents=True, exist_ok=True)

    root = Path(tempfile.mkdtemp(prefix="tracejit-fstat-"))
    (root / "fixtures").mkdir()
    build_fixtures(root / "fixtures")

    result = {
        "contract": CONTRACT,
        "counterexample": counterexample(binary, root),
        "pipe_identity": pipe_identity(root),
        "blind": blind(binary, root),
        "census": census(binary, root),
    }
    gate = result["counterexample"]
    result["conclusion"] = {
        "narrow_class_implemented": False,
        "why": (
            "the value an inherited descriptor's fstat returns is mutable system "
            "information: another process changed the file and the recorded bytes are stale"
        ),
        "census_commands": len(result["census"]),
        "unmodelled_fstat_commands": sum(
            1 for row in result["census"] if row["unmodelled_fstat"]
        ),
        "fstat_is_the_sole_blocker": sum(
            1 for row in result["census"] if row["fstat_is_the_sole_blocker"]
        ),
        "finite_steps": [
            "regular file: refused (this counterexample)",
            "anonymous pipe: not measured here",
            "named pipe, socket, terminal: not measured here",
        ],
    }
    assert gate["cold_decision"] in ("Executed", "Ineligible"), gate
    if not gate["served_native_value"]:
        raise SystemExit(f"the counterexample did not fail closed correctly: {gate}")
    if gate["reused"]:
        raise SystemExit(f"INCORRECT_REUSE: an inherited fstat was replayed: {gate}")

    (output_dir / "eligibility-fstat.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "census"}, indent=2))
    print("\ncommand, decision, unmodelled, unmodelled_fstat")
    for row in result["census"]:
        print(
            "{:<10} {:<12} {:>3} {:>3}".format(
                row["command"], row["decision"], row["unmodelled"], row["unmodelled_fstat"]
            )
        )
    print(f"\nRESULT eligibility-fstat {'FAIL' if gate['reused'] else 'PASS'}")
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
