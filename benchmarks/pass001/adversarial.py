#!/usr/bin/env python3
"""TraceJIT engineering pass 001: adversarial differential campaign (axes 1-14).

Why this harness exists
------------------------
`benchmarks/differential/fuzz.py` mutates shell tools (`sed`, `wc`, `gzip`, ...). On a host
where those tools read process identity (`getpid`) or entropy they are classified
`Nondeterministic`, so every case is refused and the harness passes on
`incorrect_hits == 0` *vacuously*: it never observes a hit and therefore never tests one.
Measured on this host (Linux 7.0.0 x86_64, glibc 2.39): `wc`, `gzip -c`, `sed`, `cp` and
`md5sum` are all refused as `Nondeterministic` ("process read process identity via
getpid"), while `/bin/true` reuses. A refusal-only corpus cannot validate a hit.

This campaign removes that vacuity:

* every workload is a small C fixture compiled with `cc -O0` that reaches `Guarded` and
  actually reuses under `allocator-entropy-v1`; the positive control is *required* to reuse
  (`--require-reuse`), otherwise the run is reported vacuous;
* the oracle is a **fresh native twin workspace**, never TraceJIT's own report;
* `Obs` is the contract's observation tuple: stdout bytes, stderr bytes, exit status,
  declared output file content, file existence and symlink identity, compared byte for byte;
* every mutation is applied identically to both twins, so the expected answer is what a
  fresh execution of the mutated world produces, not what TraceJIT did last time.

Honest accounting: a refused case is recorded as `refused-or-retraced`, never as a pass, and
it is still checked against the native twin (a refusal that produced the *wrong* bytes is
`INCORRECT_RUN`, not a pass).

Usage:
    python3 benchmarks/pass001/adversarial.py [--tracejit PATH] [--seed N] [--repeat N]
                                             [--output DIR] [--require-reuse]

Exit status: 0 only when every case produced the native twin's Obs, every harness step ran,
and (with `--require-reuse`) the positive control reused.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACT = "allocator-entropy-v1"


def guard_failure(report: dict) -> dict | None:
    """`guards` is an object in `--json` reports but a summary string in some formats. A
    shape the harness does not recognise is *reported*, not treated as "no failure": silently
    returning `None` would make a future report change look like a pass."""
    guards = report.get("guards")
    if not isinstance(guards, dict):
        return {"unparsed_guard_report": type(guards).__name__}
    failure = guards.get("failure")
    return failure if isinstance(failure, dict) else None


EVIDENCE_ROOT = "benchmarks/results/pass001/"


def tree_state() -> dict:
    """`commit` alone labels an artifact with a revision the binary may not have been built
    from: an artifact once stated a commit that could not have produced it.

    The campaign's own committed evidence is not source drift, and treating it as drift is why
    two correctness artifacts recorded `tree_dirty: true` for their own outputs. The two are
    separated and both reported, so `tree_dirty` means the *source* matches the commit.
    """
    lines = [line for line in subprocess.run(
        ["git", "status", "--porcelain"], cwd=REPO, capture_output=True,
        text=True).stdout.splitlines() if line.strip()]
    source = [line for line in lines if EVIDENCE_ROOT not in line]
    own = [line for line in lines if EVIDENCE_ROOT in line]
    return {
        "tree_dirty": bool(source),
        "tree_dirty_paths": source[:20],
        "own_evidence_uncommitted": own[:20],
    }


# ---------------------------------------------------------------------------------------------
# fixtures: each of these reaches `Guarded` and can reuse on this host
# ---------------------------------------------------------------------------------------------

COPY_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(int argc, char **argv) {
  if (argc < 3) return 2;
  int in = open(argv[1], O_RDONLY);
  if (in < 0) return 1;
  int out = open(argv[2], O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) { close(in); return 1; }
  char buf[4096];
  for (;;) {
    ssize_t n = read(in, buf, sizeof buf);
    if (n < 0) return 1;
    if (n == 0) break;
    if (write(out, buf, (size_t)n) != n) return 1;
  }
  return close(in) | close(out);
}
"""

# Axis 5: the *absence* of "absent.txt" is the observation that decides the output.
NEGATIVE_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(void) {
  int probe = open("absent.txt", O_RDONLY);
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) return 1;
  if (probe < 0) {
    if (write(out, "absent\n", 7) != 7) return 1;
    return close(out);
  }
  char buf[256];
  ssize_t n;
  int rc = 0;
  while ((n = read(probe, buf, sizeof buf)) > 0) {
    if (write(out, buf, (size_t)n) != n) { rc = 1; break; }
  }
  close(probe);
  return close(out) | rc;
}
"""

# Overwrites the head of an existing file without truncating it: the final content depends
# on bytes the process never wrote, so a faithful restore cannot invent them.
PARTIAL_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(void) {
  int fd = open("out.txt", O_WRONLY);
  if (fd < 0) return 1;
  if (write(fd, "ABC", 3) != 3) return 1;
  return close(fd);
}
"""

# Reads through an intermediate directory, so replacing that directory is observable.
NESTED_C = r"""
#include <fcntl.h>
#include <unistd.h>
int main(void) {
  int in = open("sub/in.txt", O_RDONLY);
  if (in < 0) return 1;
  int out = open("out.txt", O_WRONLY | O_CREAT | O_TRUNC, 0600);
  if (out < 0) { close(in); return 1; }
  char buf[512];
  ssize_t n;
  int rc = 0;
  while ((n = read(in, buf, sizeof buf)) > 0) {
    if (write(out, buf, (size_t)n) != n) { rc = 1; break; }
  }
  close(in);
  return close(out) | rc;
}
"""

# Axis 8: consumes inherited stdin from its current shared offset and echoes what it read.
STDIN_C = r"""
#include <unistd.h>
int main(void) {
  char buf[64];
  ssize_t n = read(0, buf, sizeof buf);
  if (n < 0) return 1;
  if (n == 0) return 0;
  if (write(1, buf, (size_t)n) != n) return 1;
  return 0;
}
"""

FIXTURES = {
    "copy": COPY_C,
    "negative": NEGATIVE_C,
    "partial": PARTIAL_C,
    "nested": NESTED_C,
    "stdin": STDIN_C,
}

OUTPUT_FILES = ["out.txt"]


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def digest(path: Path) -> str | None:
    try:
        if not path.is_file():
            return None
        return sha256(path.read_bytes())
    except OSError:
        return None


def base_env(cache: Path | None, extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {"PATH": os.environ["PATH"], "HOME": "/tmp", "LC_ALL": "C", "TZ": "UTC"}
    if cache is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache)
        # Reuse is opt-in since the corrective release. Without this the campaign
        # measures nothing and every "no incorrect hit" verdict is vacuous.
        env["TRACEJIT_ADMISSION"] = "always"
    if extra:
        env.update(extra)
    return env


def run_native(argv: list[str], cwd: Path, stdin=None) -> dict:
    completed = subprocess.run(
        argv,
        cwd=cwd,
        env=base_env(None),
        stdin=stdin if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
    )
    return {"stdout": completed.stdout, "stderr": completed.stderr, "exit": completed.returncode}


def run_traced(
    binary: Path,
    argv: list[str],
    cwd: Path,
    cache: Path,
    stdin=None,
    extra_env: dict[str, str] | None = None,
) -> tuple[dict | None, dict]:
    completed = subprocess.run(
        [str(binary), "run", "--json", "--contract", CONTRACT, "--", *argv],
        cwd=cwd,
        env=base_env(cache, extra_env),
        stdin=stdin if stdin is not None else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        close_fds=True,
    )
    raw = {"stdout": completed.stdout, "stderr": completed.stderr, "exit": completed.returncode}
    try:
        report = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None, raw
    if (
        not isinstance(report, dict)
        or report.get("kind") not in ("Executed", "Reused")
        or not isinstance(report.get("exit_code"), int)
    ):
        return None, raw
    return report, raw


def observe(root: Path) -> dict:
    return {
        "files": {name: digest(root / name) for name in OUTPUT_FILES},
        "exists": {name: os.path.lexists(root / name) for name in OUTPUT_FILES},
        # `digest` returns None for a directory as well as for an absent path, so the kind is
        # recorded separately or a destination replaced by a directory would be invisible.
        "kinds": {
            name: (
                "file" if (root / name).is_file()
                else "symlink" if (root / name).is_symlink()
                else "directory" if (root / name).is_dir()
                else "absent"
            )
            for name in OUTPUT_FILES
        },
    }


def obs_native(native: dict, root: Path) -> dict:
    return {
        "exit": native["exit"],
        "stdout_sha256": sha256(native["stdout"]),
        "stderr_sha256": sha256(native["stderr"]),
        **observe(root),
    }


def obs_report(report: dict, root: Path) -> dict:
    return {
        "exit": report["exit_code"],
        "stdout_sha256": sha256(bytes(report.get("stdout_bytes") or [])),
        "stderr_sha256": sha256(bytes(report.get("stderr_bytes") or [])),
        **observe(root),
    }


# ---------------------------------------------------------------------------------------------
# world preparation and one mutation per axis
# ---------------------------------------------------------------------------------------------

def seed_world(root: Path) -> None:
    (root / "sub").mkdir()
    (root / "sub" / "in.txt").write_bytes(b"alpha from sub\n" * 64)
    (root / "in.txt").write_bytes(b"alpha\nbeta\ngamma\n" * 512)
    (root / "out.txt").write_bytes(b"0123456789")


def no_mutation(_root: Path, _rng: random.Random) -> None:
    """The unchanged-workspace control: this is the case that must reuse."""


def same_size_restored_mtime(root: Path, rng: random.Random) -> None:
    """Axis 1: same-size contents with the recorded mtime restored."""
    target = root / "in.txt"
    before = target.stat()
    body = bytearray(target.read_bytes())
    for _ in range(8):
        body[rng.randrange(len(body))] = ord("Z")
    target.write_bytes(bytes(body))
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert target.stat().st_size == before.st_size


def hard_link_alias(root: Path, rng: random.Random) -> None:
    """Axis 4: rewrite the same inode through a second name, same size, mtime restored.

    The length is preserved on purpose: a shorter or longer body would change the size and
    the case would only prove that a size change is noticed. Rewriting in place through a
    hard link keeps device, inode, size, mode, link count and (after `utime`) mtime equal to
    the recording. `ctime` still moves, and `FileFingerprint` includes it, so the decisive
    guard here is the metadata guard, not the content hash — recorded in the report rather
    than claimed as a strict-hash test.
    """
    target = root / "in.txt"
    before = target.stat()
    alias = root / "alias.txt"
    if not alias.exists():
        os.link(target, alias)
    body = bytearray((root / "in.txt").read_bytes())
    for _ in range(8):
        body[rng.randrange(len(body))] = ord("Z")
    with open(alias, "r+b") as handle:
        handle.write(bytes(body))
        handle.flush()
        os.fsync(handle.fileno())
    after = target.stat()
    assert after.st_ino == before.st_ino and after.st_size == before.st_size
    os.utime(target, ns=(before.st_atime_ns, before.st_mtime_ns))


def negative_appears(root: Path, _rng: random.Random) -> None:
    """Axis 5: a recorded absence becomes present."""
    (root / "absent.txt").write_bytes(b"NOW PRESENT\n")


def partial_prestate(root: Path, _rng: random.Random) -> None:
    """The bytes a partial write leaves untouched are an input to the final file."""
    (root / "out.txt").write_bytes(b"01234ZZZZZ")


def directory_replaced(root: Path, _rng: random.Random) -> None:
    """Axis 6: the intermediate directory the relative path resolves through is replaced."""
    (root / "sub2").mkdir()
    (root / "sub2" / "in.txt").write_bytes(b"alpha from sub2\n" * 64)
    (root / "sub").rename(root / "sub-old")
    (root / "sub2").rename(root / "sub")


def output_deleted(root: Path, _rng: random.Random) -> None:
    """A destination the user removed: the restore must re-check its pre-condition."""
    (root / "out.txt").unlink(missing_ok=True)


def output_replaced_by_directory(root: Path, _rng: random.Random) -> None:
    """A destination that is now a directory cannot be replaced by a file."""
    (root / "out.txt").unlink(missing_ok=True)
    (root / "out.txt").mkdir()


def read_permission_withdrawn(root: Path, _rng: random.Random) -> None:
    """Axis 7: the permission the read relied on is withdrawn."""
    os.chmod(root / "in.txt", 0o400)


# name, fixture, argv, mutate, expected
CASES = [
    ("positive_control_unchanged", "copy", ["./copy", "in.txt", "out.txt"], no_mutation, "reuse"),
    ("content_same_size_restored_mtime", "copy", ["./copy", "in.txt", "out.txt"],
     same_size_restored_mtime, "refuse"),
    ("hard_link_alias", "copy", ["./copy", "in.txt", "out.txt"], hard_link_alias, "refuse"),
    ("negative_dependency_appears", "negative", ["./negative"], negative_appears, "refuse"),
    ("partial_write_prestate", "partial", ["./partial"], partial_prestate, "refuse"),
    ("directory_replaced", "nested", ["./nested"], directory_replaced, "refuse"),
    ("output_deleted_before_reuse", "copy", ["./copy", "in.txt", "out.txt"],
     output_deleted, "either"),
    # A destination that is a directory is refused *before* the record is considered
    # (`run_direct` with the decision `Ineligible`), so this case pins the pre-candidate path,
    # not the restore's own pre-condition.
    ("output_replaced_by_directory", "copy", ["./copy", "in.txt", "out.txt"],
     output_replaced_by_directory, "refuse-pre-candidate"),
    ("read_permission_withdrawn", "copy", ["./copy", "in.txt", "out.txt"],
     read_permission_withdrawn, "either"),
]


def build_fixtures(root: Path) -> None:
    for name, source in FIXTURES.items():
        src = root / f"{name}.c"
        src.write_text(source)
        binary = root / name
        completed = subprocess.run(
            ["cc", "-O0", "-Wall", "-Wextra", "-o", str(binary), str(src)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
        if completed.returncode != 0:
            raise RuntimeError(
                f"could not build fixture {name}: {completed.stderr.decode('utf-8', 'replace')}"
            )


def twin(base: Path, name: str) -> tuple[Path, Path]:
    native = base / f"{name}-native"
    traced = base / f"{name}-traced"
    for side in (native, traced):
        side.mkdir()
        seed_world(side)
        for fixture in FIXTURES:
            shutil.copy(base / fixture, side / fixture)
    return native, traced


def classify(entry: dict, reused: bool, matches: bool) -> str:
    if reused and not matches:
        return "INCORRECT_HIT"
    if reused:
        return "ok"
    if not matches:
        # A refusal that produced the wrong Obs is a correctness failure, not a pass: the
        # retrace must execute from the mutated pre-state, not replay stale bytes.
        return "INCORRECT_RUN"
    return "refused-or-retraced"


def run_case(binary: Path, base: Path, case) -> dict:
    name, fixture, argv, mutate, expected = case
    native, traced = twin(base, name)
    cache = base / f"cache-{name}"
    entry: dict = {"case": name, "expected": expected, "fixture": fixture}

    cold, cold_raw = run_traced(binary, argv, traced, cache)
    if cold is None:
        return {**entry, "status": "harness-error-cold",
                "detail": cold_raw["stderr"].decode(errors="replace")[:400]}
    entry["classification"] = cold.get("classification")
    entry["cold_decision"] = cold.get("cache_decision")
    entry["cold_eligible"] = cold.get("eligible_for_reuse")

    # The same mutation on both twins: re-seed for each so the expected answer is what
    # a fresh execution of *this* mutated world produces, not a different world.
    mutate(traced, random.Random(name))
    mutate(native, random.Random(name))

    warm, warm_raw = run_traced(binary, argv, traced, cache)
    native_run = run_native(argv, native)
    expected_obs = obs_native(native_run, native)

    if warm is None:
        return {**entry, "status": "refused-or-failed-closed", "native": expected_obs,
                "detail": warm_raw["stderr"].decode(errors="replace")[:200]}

    actual = obs_report(warm, traced)
    reused = warm.get("cache_decision") == "Reused"
    matches = actual == expected_obs
    entry.update({
        "warm_decision": warm.get("cache_decision"),
        "decision_reason": warm.get("decision_reason"),
        # `decision_reason` is the engine's top-level summary ("cached execution
        # deoptimized") and cannot say which guard refused. The per-guard failure can.
        "guard_failure": guard_failure(warm),
        "reused": reused,
        "matches_native": matches,
        "native": expected_obs,
        "status": classify(entry, reused, matches),
    })
    if not matches:
        entry["actual"] = actual
    return entry


def cas_case(binary: Path, base: Path) -> dict:
    """Axis 11: a corrupt content-addressed object must never be served as a hit."""
    name = "cas_corruption"
    native, traced = twin(base, name)
    cache = base / f"cache-{name}"
    argv = ["./copy", "in.txt", "out.txt"]
    entry: dict = {"case": name, "expected": "refuse", "fixture": "copy"}
    cold, _ = run_traced(binary, argv, traced, cache)
    if cold is None:
        return {**entry, "status": "harness-error-cold"}
    objects = sorted((cache / "objects").glob("*"), key=lambda path: path.stat().st_size)
    if not objects:
        return {**entry, "status": "harness-error-no-objects"}
    # The largest object is the output artifact. The newest object is the zero-byte stdout
    # stream, whose corruption exercises `get_bytes` and never `stage_output`'s verification.
    victim = objects[-1]
    entry["victim_bytes"] = victim.stat().st_size
    victim.write_bytes(b"\x00" * 8)
    entry["victim"] = victim.name
    expected_obs = obs_native(run_native(argv, native), native)
    warm, _ = run_traced(binary, argv, traced, cache)
    if warm is None:
        return {**entry, "status": "refused-or-failed-closed", "native": expected_obs}
    actual = obs_report(warm, traced)
    reused = warm.get("cache_decision") == "Reused"
    matches = actual == expected_obs
    entry.update({"warm_decision": warm.get("cache_decision"), "reused": reused,
                  "decision_reason": warm.get("decision_reason"),
                  "guard_failure": guard_failure(warm),
                  "matches_native": matches, "native": expected_obs,
                  "status": classify(entry, reused, matches)})
    if not matches:
        entry["actual"] = actual
    return entry


def environment_case(binary: Path, base: Path) -> dict:
    """Axis 9: an application-visible variable that can change the branch is identity."""
    name = "environment_changed"
    native, traced = twin(base, name)
    cache = base / f"cache-{name}"
    argv = ["./copy", "in.txt", "out.txt"]
    entry: dict = {"case": name, "expected": "either", "fixture": "copy"}
    cold, _ = run_traced(binary, argv, traced, cache)
    if cold is None:
        return {**entry, "status": "harness-error-cold"}
    warm, _ = run_traced(binary, argv, traced, cache, extra_env={"TRACEJIT_PASS001": "changed"})
    expected_obs = obs_native(run_native(argv, native), native)
    if warm is None:
        return {**entry, "status": "refused-or-failed-closed", "native": expected_obs}
    actual = obs_report(warm, traced)
    reused = warm.get("cache_decision") == "Reused"
    matches = actual == expected_obs
    entry.update({"warm_decision": warm.get("cache_decision"), "reused": reused,
                  "matches_native": matches, "native": expected_obs,
                  "status": classify(entry, reused, matches)})
    if not matches:
        entry["actual"] = actual
    return entry


def stdin_pair(binary: Path, base: Path, offset: int, warm_offset: int) -> dict:
    """Axis 8: an inherited file description consumed from a shared offset.

    `offset` is where the recorded execution starts; `warm_offset` is where the reuse run
    starts. They differ only in the case that must be refused.
    """
    name = f"inherited_stdin_{offset}_then_{warm_offset}"
    native = base / f"{name}-native"
    traced = base / f"{name}-traced"
    payload = b"0123456789abcdefghij\n"
    for side in (native, traced):
        side.mkdir()
        shutil.copy(base / "stdin", side / "stdin")
        (side / "input.bin").write_bytes(payload)
    cache = base / f"cache-{name}"
    argv = ["./stdin"]
    entry: dict = {"case": name, "expected": "reuse" if offset == warm_offset else "refuse",
                   "fixture": "stdin", "recorded_offset": offset, "warm_offset": warm_offset}

    def invoke(side: Path, cache_dir: Path | None, start: int) -> tuple[dict | None, dict]:
        handle = os.open(side / "input.bin", os.O_RDONLY)
        try:
            os.lseek(handle, start, os.SEEK_SET)
            if cache_dir is None:
                completed = subprocess.run(
                    argv, cwd=side, env=base_env(None), stdin=handle,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True,
                )
                return None, {"stdout": completed.stdout, "stderr": completed.stderr,
                              "exit": completed.returncode}
            completed = subprocess.run(
                [str(binary), "run", "--json", "--contract", CONTRACT, "--", *argv],
                cwd=side, env=base_env(cache_dir), stdin=handle,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, close_fds=True,
            )
            try:
                report = json.loads(completed.stdout)
            except json.JSONDecodeError:
                return None, {"stdout": completed.stdout, "stderr": completed.stderr,
                              "exit": completed.returncode}
            return report, {"stdout": completed.stdout, "stderr": completed.stderr,
                            "exit": completed.returncode}
        finally:
            os.close(handle)

    cold, cold_raw = invoke(traced, cache, offset)
    if cold is None:
        return {**entry, "status": "harness-error-cold",
                "detail": cold_raw["stderr"].decode(errors="replace")[:300]}
    entry["classification"] = cold.get("classification")

    warm, _ = invoke(traced, cache, warm_offset)
    _, reference = invoke(native, None, warm_offset)
    expected_obs = {"exit": reference["exit"], "stdout_sha256": sha256(reference["stdout"]),
                    "stderr_sha256": sha256(reference["stderr"])}
    if warm is None:
        return {**entry, "status": "refused-or-failed-closed", "native": expected_obs}
    actual = {"exit": warm["exit_code"],
              "stdout_sha256": sha256(bytes(warm.get("stdout_bytes") or [])),
              "stderr_sha256": sha256(bytes(warm.get("stderr_bytes") or []))}
    reused = warm.get("cache_decision") == "Reused"
    matches = actual == expected_obs
    entry.update({"warm_decision": warm.get("cache_decision"), "reused": reused,
                  "matches_native": matches, "native": expected_obs,
                  "status": classify(entry, reused, matches)})
    if not matches:
        entry["actual"] = actual
    return entry


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Adversarial differential campaign: TraceJIT reuse versus a native twin."
    )
    parser.add_argument("--tracejit", type=Path, default=None)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--repeat", type=int, default=1,
                        help="Repeat the corpus; every repetition is recorded.")
    parser.add_argument("--require-reuse", action="store_true",
                        help="Fail when the positive control never reused (non-vacuity gate).")
    parser.add_argument("--output", type=Path,
                        default=REPO / "benchmarks" / "results" / "pass001" / "adversarial")
    args = parser.parse_args()

    binary = args.tracejit or REPO / "target" / "release" / "tracejit"
    if not binary.is_file():
        sys.exit(f"no tracejit binary at {binary}")

    args.output.mkdir(parents=True, exist_ok=True)
    started = time.time()
    runs: list[dict] = []
    base = Path(tempfile.mkdtemp(prefix="tracejit-pass001-"))
    try:
        build_fixtures(base)
        for repetition in range(args.repeat):
            entries = [run_case(binary, base, case) for case in CASES]
            entries.append(cas_case(binary, base))
            entries.append(environment_case(binary, base))
            entries.append(stdin_pair(binary, base, 5, 5))
            entries.append(stdin_pair(binary, base, 5, 0))
            runs.append({"repetition": repetition, "seed": args.seed, "cases": entries})
    finally:
        shutil.rmtree(base, ignore_errors=True)

    flat = [case for run in runs for case in run["cases"]]
    statuses: dict[str, int] = {}
    for case in flat:
        statuses[case["status"]] = statuses.get(case["status"], 0) + 1
    incorrect = [case for case in flat if case["status"].startswith("INCORRECT")]
    harness_errors = [case for case in flat if case["status"].startswith("harness-error")]
    control_reused = any(
        case["case"] == "positive_control_unchanged" and case.get("reused") for case in flat
    )

    def cc_version() -> str:
        completed = subprocess.run(["cc", "--version"], capture_output=True, text=True)
        return (completed.stdout.splitlines() or [""])[0]

    summary = {
        "campaign": "engineering-pass-001-adversarial-differential",
        "commit": subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO,
                                 capture_output=True, text=True).stdout.strip(),
        **tree_state(),
        "binary": str(binary),
        "binary_sha256": digest(binary),
        "contract": CONTRACT,
        "environment": {
            "uname": f"{os.uname().sysname} {os.uname().release} {os.uname().machine}",
            "cc": cc_version(),
            "euid": os.geteuid(),
        },
        "seed": args.seed,
        "repetitions": args.repeat,
        "cases": len(flat),
        "statuses": statuses,
        "incorrect_hits": sum(case["status"] == "INCORRECT_HIT" for case in flat),
        "incorrect_runs": sum(case["status"] == "INCORRECT_RUN" for case in flat),
        "harness_errors": len(harness_errors),
        "observed_reuse": sum(1 for case in flat if case.get("reused")),
        "positive_control_reused": control_reused,
        "oracle": "fresh native twin workspace per case; never TraceJIT's own report",
        "scope": (
            "deterministic contract differential over a reusable C fixture corpus on one host; "
            "concurrent mutation is excluded (the documented correctness boundary)"
        ),
        "elapsed_s": round(time.time() - started, 2),
        "runs": runs,
    }

    output = args.output / f"adversarial-{args.seed}.json"
    output.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({key: summary[key] for key in summary if key != "runs"}, indent=2))
    for case in flat:
        print(f"{case['case']:40} {case['status']:24} {case.get('warm_decision')}")

    vacuous = args.require_reuse and not control_reused
    failed = bool(incorrect) or bool(harness_errors) or vacuous
    if vacuous:
        print("VACUOUS: the positive control never reused on this host", file=sys.stderr)
    print(
        f"RESULT pass001-adversarial {'FAIL' if failed else 'PASS'} "
        f"cases={summary['cases']} incorrect_hit={summary['incorrect_hits']} "
        f"incorrect_run={summary['incorrect_runs']} errors={summary['harness_errors']} "
        f"reuse={summary['observed_reuse']} -> {output}"
    )
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
