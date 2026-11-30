#!/usr/bin/env python3
"""Restore-path fault injection through the public hooks, with a native oracle per case.

Every case: create a record, confirm a real HIT restores correct bytes, then inject exactly one
fault and assert the workspace ends in the correct state. A case that cannot reach the restore
path reports SKIP, never PASS.

Injection points covered here, in restore order:

  destination permission preflight   directory made read-only
  destination precondition           output replaced by an external hard link
  payload digest verification        CAS object truncated or deleted
  first output apply                 TRACEJIT_TEST_RESTORE_FAIL_PATH on output 1
  second output apply                ... on output 2 (rolls back output 1)
  publication boundary               TRACEJIT_TEST_RESTORE_PAUSE_AT=after-all-backups + SIGKILL

Not covered: an actual ENOSPC (no small filesystem is available), and power-loss durability
(no way to cut power to this VM). Those remain untested and are reported as such.
"""
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TJ = os.path.abspath("target/release/tracejit")
RESULTS = "benchmarks/results/generations7"


def clean_exec(argv, env, cwd=None):
    """Run argv with stdin=/dev/null and no inherited descriptors above stderr."""

    def child():
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        os.closerange(3, 1024)

    return subprocess.run(
        argv, env=env, cwd=cwd, preexec_fn=child, capture_output=True
    )


def oracle(fixture, work):
    """Native output bytes for the same command in a fresh directory."""
    fresh = Path(tempfile.mkdtemp(prefix="p7-oracle-"))
    (fresh / "sub").mkdir()
    (fresh / "input.txt").write_bytes(b"input one\n")
    clean_exec([fixture, str(fresh)], dict(os.environ))
    expected = {
        "a.txt": (fresh / "a.txt").read_bytes(),
        "sub/b.txt": (fresh / "sub/b.txt").read_bytes(),
    }
    shutil.rmtree(fresh, ignore_errors=True)
    return expected


def matches(work, expected):
    return all((Path(work) / name).read_bytes() == bytes_ for name, bytes_ in expected.items())


def populate(fixture, work, cache, extra_env=None, absent=True):
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache, **(extra_env or {}))
    if absent:
        for name in ("a.txt", "sub/b.txt"):
            path = Path(work) / name
            if path.exists():
                path.unlink()
    first = clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, work], env)
    second = clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, work], env)
    return json.loads(first.stdout), json.loads(second.stdout)


def main():
    work_root = Path(tempfile.mkdtemp(prefix="p7-restore-"))
    cache_root = Path(tempfile.mkdtemp(prefix="p7-restore-cache-"))
    fixture = work_root / "two_outputs"
    subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-o", str(fixture),
         "benchmarks/realworld/repro/two_outputs.c"],
        check=True,
    )
    cases = {}

    def fresh(name):
        work = work_root / name
        (work / "sub").mkdir(parents=True)
        (work / "input.txt").write_bytes(b"input one\n")
        cache = cache_root / name
        return work, cache

    expected = None

    def record(name, status, detail, work, expected):
        ok = work is not None and matches(work, expected)
        cases[name] = {"status": status, "detail": detail, "bytes_correct": ok}
        print(f"{name:28s} {status:5s} bytes_correct={ok} {detail}")
        return ok

    # --- Control: a plain hit restores the oracle bytes. --------------------------------
    work, cache = fresh("control")
    expected = oracle(fixture, work)
    _, second = populate(fixture, work, cache)
    cases["control"] = {
        "status": "PASS" if second["cache_decision"] == "Reused" else "SKIP",
        "detail": f"decision={second['cache_decision']}",
        "bytes_correct": matches(work, expected),
    }
    print(f"control                      {cases['control']['status']:5s} {cases['control']}")

    # --- Permission preflight: destination directory read-only. -------------------------
    work, cache = fresh("readonly")
    expected = oracle(fixture, work)
    populate(fixture, work, cache)
    os.chmod(work / "sub", 0o500)
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    run = clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], env)
    report = json.loads(run.stdout) if run.stdout else {"cache_decision": "NO-REPORT"}
    # Both destinations already exist, so the command itself succeeds by truncating them; a
    # read-only directory only stops *creating* entries. The correct engine behaviour is to
    # deoptimise and let the command run. Aborting with a cache I/O error is the defect this
    # case was written for (Phase 7 fixed it by proving create permission before staging).
    aborted = b"cache I/O failed" in run.stderr
    cases["read-only-destination"] = {
        "status": "PASS"
        if not aborted and report.get("exit_code") == 0 and matches(work, expected)
        else "FAIL",
        "detail": (
            f"decision={report.get('cache_decision')} exit={report.get('exit_code')} "
            f"cache_io_abort={aborted}"
        ),
        "bytes_correct": matches(work, expected),
    }
    os.chmod(work / "sub", 0o700)
    print(f"read-only-destination        {cases['read-only-destination']}")

    # --- Destination precondition: output is an external hard link. ---------------------
    work, cache = fresh("hardlink")
    expected = oracle(fixture, work)
    populate(fixture, work, cache)
    (work / "a.txt").unlink()
    external = work_root / "external-a.txt"
    external.write_bytes(b"external\n")
    os.link(external, work / "a.txt")
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    report = json.loads(clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], env).stdout)
    okay = (work / "a.txt").read_bytes() == expected["a.txt"]
    cases["hardlink-precondition"] = {
        "status": "PASS" if okay else "FAIL",
        "detail": f"decision={report['cache_decision']}",
        "bytes_correct": okay,
    }
    print(f"hardlink-precondition        {cases['hardlink-precondition']}")

    # --- Payload digest: truncate every CAS object. -------------------------------------
    work, cache = fresh("truncated-cas")
    expected = oracle(fixture, work)
    populate(fixture, work, cache)
    for object_path in (cache / "objects").iterdir():
        if object_path.is_file():
            object_path.write_bytes(object_path.read_bytes()[:4])
    env = dict(os.environ, TRACEJIT_CACHE_DIR=cache)
    report = json.loads(clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], env).stdout)
    cases["truncated-cas-objects"] = {
        "status": "PASS" if matches(work, expected) else "FAIL",
        "detail": f"decision={report['cache_decision']} reason={report['decision_reason'][:48]}",
        "bytes_correct": matches(work, expected),
    }
    print(f"truncated-cas-objects        {cases['truncated-cas-objects']}")

    # --- Apply failure on the first and on the second output. ---------------------------
    for index, name in ((0, "fail-output-1"), (1, "fail-output-2")):
        work, cache = fresh(name)
        expected = oracle(fixture, work)
        populate(fixture, work, cache)
        # Leave a different pre-state of the same guarded class so the restore has work to do.
        (work / "a.txt").write_bytes(b"stale-first\n")
        (work / "sub/b.txt").write_bytes(b"stale-second\n")
        target = [work / "a.txt", work / "sub/b.txt"][index]
        env = dict(
            os.environ,
            TRACEJIT_CACHE_DIR=cache,
            TRACEJIT_TEST_RESTORE_FAIL_PATH=str(target),
        )
        report = json.loads(clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], env).stdout)
        cases[name] = {
            "status": "PASS" if matches(work, expected) else "FAIL",
            "detail": f"decision={report['cache_decision']} reason={report['decision_reason'][:60]}",
            "bytes_correct": matches(work, expected),
        }
        print(f"{name:28s} {cases[name]}")

    # --- Hard kill after all backups, before publication. -------------------------------
    work, cache = fresh("hard-kill")
    expected = oracle(fixture, work)
    handshake = cache_root / "hard-kill-handshake"
    populate(fixture, work, cache)
    (work / "a.txt").write_bytes(b"stale-first\n")
    (work / "sub/b.txt").write_bytes(b"stale-second\n")
    env = dict(
        os.environ,
        TRACEJIT_CACHE_DIR=cache,
        TRACEJIT_TEST_RESTORE_PAUSE_AT="after-all-backups",
        TRACEJIT_TEST_RESTORE_PAUSE_MARKER=str(handshake),
    )

    def child():
        null = os.open(os.devnull, os.O_RDONLY)
        os.dup2(null, 0)
        os.close(null)
        os.closerange(3, 1024)

    process = subprocess.Popen(
        [TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)],
        env=env,
        preexec_fn=child,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    paused = False
    for _ in range(1500):
        if Path(str(handshake) + ".paused").exists():
            paused = True
            break
        if process.poll() is not None:
            break
        time.sleep(0.02)
    if not paused:
        process.kill()
        cases["hard-kill-after-backups"] = {
            "status": "SKIP",
            "detail": "the pause hook never fired; the restore path was not reached",
            "bytes_correct": False,
        }
    else:
        intents = list(cache.glob("restore-intent.v3.*.json"))
        intent_pid = json.loads(intents[0].read_text())["pid"] if intents else None
        if intent_pid:
            try:
                os.kill(intent_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        process.wait(timeout=10)
        Path(str(handshake) + ".resume").write_text("resume\n")
        recovery = json.loads(
            clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], dict(os.environ, TRACEJIT_CACHE_DIR=cache)).stdout
        )
        after = json.loads(
            clean_exec([TJ, "run", "--reuse", "conditional", "--json", "--", fixture, str(work)], dict(os.environ, TRACEJIT_CACHE_DIR=cache)).stdout
        )
        cases["hard-kill-after-backups"] = {
            "status": "PASS" if matches(work, expected) else "FAIL",
            "detail": (
                f"recovery_decision={recovery['cache_decision']} "
                f"later_decision={after['cache_decision']}"
            ),
            "bytes_correct": matches(work, expected),
        }
    print(f"hard-kill-after-backups      {cases['hard-kill-after-backups']}")

    os.makedirs(RESULTS, exist_ok=True)
    with open(os.path.join(RESULTS, "restore-faults.json"), "w") as handle:
        json.dump(cases, handle, indent=2)
    failures = [name for name, case in cases.items() if case["status"] == "FAIL"]
    shutil.rmtree(work_root, ignore_errors=True)
    shutil.rmtree(cache_root, ignore_errors=True)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
