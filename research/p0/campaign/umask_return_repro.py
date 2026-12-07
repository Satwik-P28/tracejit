#!/usr/bin/env python3
"""P0-F1: the observable `umask(2)` return value and mask normalization.

`minimal_repro.py` covers the seven accepted output-content/permission counterexamples. This
script covers the observable-return hypothesis (`R-UMASK-RETURN`) and the mask-normalization rows
(`R-UMASK-MASK-BITS`) on the same fixture, with the same two branches:

* `--expect divergence` requires a real incorrect cache hit whose observable output differs from
  the native oracle.
* `--expect sound` accepts a correct hit or a conservative re-execution, and requires stdout,
  stderr, exit status, expected-output presence, content and permissions to equal a fresh native
  execution.

Every trial rebuilds the fixture from source and records source and binary hashes.
"""
import argparse
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
TRACEJIT = REPO / "target/release/tracejit"
DRIVER_SOURCE = HERE / "p0_driver.c"
MTIME = 1577836800

CASES = {
    "R-UMASK-RETURN": {
        "why": "umask(0022) returns the inherited mask; no file is created",
        "argv": ["umask_return"],
        "umask_a": 0o022,
        "umask_b": 0o077,
        "output": None,
    },
    "R-UMASK-BITS-07777": {
        "why": "umask(07777) stores 0777, so a 0666 creation is 0000",
        "argv": ["umask_bits", "07777", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "output": "out.txt",
        "expected_mode": "0000",
        "expected_stdout": "previous=022\n",
        "divergence": False,
        "unreadable_output": True,
        "rebuild": True,
    },
    "R-UMASK-BITS-07111": {
        "why": "umask(07111) stores 0111, so a 0666 creation is 0666",
        "argv": ["umask_bits", "07111", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "output": "out.txt",
        "expected_mode": "0666",
        "expected_stdout": "previous=022\n",
        "divergence": False,
        "rebuild": True,
    },
}

MTIME_NS = MTIME * 10**9


class Failure(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def env_for(cache):
    return {
        "PATH": os.environ["PATH"],
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
        "TRACEJIT_CACHE_DIR": str(cache),
    }


def umask_setter(mask):
    def apply():
        os.umask(mask)
    return apply


def build_work(work):
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)


def run_tracejit(work, cache, case, driver, mask):
    completed = subprocess.run(
        [str(TRACEJIT), "run", "--admission", "always", "--json", "--", str(driver)]
        + list(case["argv"]),
        cwd=work,
        env=env_for(cache),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=umask_setter(mask),
    )
    if not completed.stdout:
        raise Failure(
            f"tracejit produced no report: exit {completed.returncode}: "
            f"{completed.stderr.decode()[-600:]}"
        )
    try:
        return json.loads(completed.stdout)
    except Exception as exception:  # noqa: BLE001
        raise Failure(f"unparseable report: {exception}: {completed.stdout[:300]!r}")


def run_native(work, case, driver, mask):
    completed = subprocess.run(
        [str(driver)] + list(case["argv"]),
        cwd=work,
        env=env_for(work / "unused-cache"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=umask_setter(mask),
    )
    return completed


def observation(report, work, output):
    result = {
        "stdout": bytes(report.get("stdout_bytes") or []),
        "stderr": bytes(report.get("stderr_bytes") or []),
        "exit": report.get("exit_code"),
    }
    if output is not None:
        path = work / output
        result["present"] = path.exists()
        readable = path.exists() and os.access(path, os.R_OK)
        result["readable"] = readable
        result["content_sha256"] = (
            hashlib.sha256(path.read_bytes()).hexdigest() if readable else None
        )
        result["mode"] = f"{path.stat().st_mode & 0o7777:04o}" if path.exists() else None
    return result


def native_observation(completed, work, output):
    result = {
        "stdout": completed.stdout,
        "stderr": completed.stderr,
        "exit": completed.returncode,
    }
    if output is not None:
        path = work / output
        result["present"] = path.exists()
        readable = path.exists() and os.access(path, os.R_OK)
        result["readable"] = readable
        result["content_sha256"] = (
            hashlib.sha256(path.read_bytes()).hexdigest() if readable else None
        )
        result["mode"] = f"{path.stat().st_mode & 0o7777:04o}" if path.exists() else None
    return result


def run_trial(identifier, case, driver, provenance, expect, trial):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"p0-{identifier}-{trial}-"))
    work = root / "work"
    cache = root / "cache"
    cache.mkdir()
    build_work(work)

    cold = run_tracejit(work, cache, case, driver, case["umask_a"])
    warm = run_tracejit(work, cache, case, driver, case["umask_a"])
    if expect == "divergence" and not case.get("divergence", True):
        return {"id": identifier, "trial": trial, "expectation": expect,
                "result": "not-applicable", "accepted": True}
    if expect == "divergence":
        check(cold.get("kind") == "Executed", f"cold was {cold.get('kind')!r}, not executed")
        check(
            cold.get("classification") in ("Guarded", "Proven"),
            f"cold classification {cold.get('classification')!r} is not reusable",
        )
        check(warm.get("cache_decision") == "Reused", "warm control was not a hit")

    # The mask-normalization cases create a destination that is deliberately unreadable, so a
    # second run in the same directory would fail the native open for an unrelated reason.
    if case.get("rebuild"):
        build_work(work)
    decision = run_tracejit(work, cache, case, driver, case["umask_b"])
    decision_obs = observation(decision, work, case["output"])

    build_work(work)
    oracle = run_native(work, case, driver, case["umask_b"])
    oracle_obs = native_observation(oracle, work, case["output"])

    matches = (
        decision_obs["stdout"] == oracle_obs["stdout"]
        and decision_obs["stderr"] == oracle_obs["stderr"]
        and decision_obs["exit"] == oracle_obs["exit"]
        and decision_obs.get("present", True) == oracle_obs.get("present", True)
        and decision_obs.get("content_sha256") == oracle_obs.get("content_sha256")
    )
    result = {
        "id": identifier,
        "trial": trial,
        "expectation": expect,
        "cold": cold.get("kind"),
        "warm": warm.get("cache_decision"),
        "decision_kind": decision.get("kind"),
        "decision_cache": decision.get("cache_decision"),
        "decision_stdout": decision_obs["stdout"].decode("utf-8", "replace"),
        "oracle_stdout": oracle_obs["stdout"].decode("utf-8", "replace"),
        "decision_mode": decision_obs.get("mode"),
        "oracle_mode": oracle_obs.get("mode"),
        "matches": matches,
        "provenance": provenance,
    }
    if expect == "divergence":
        check(decision.get("kind") == "Reused", "decision was not an incorrect hit")
        check(matches is False or decision_obs.get("mode") != oracle_obs.get("mode"),
              "the hit did not diverge")
        if identifier == "R-UMASK-RETURN":
            check(decision_obs["stdout"] == b"022\n" and oracle_obs["stdout"] == b"077\n",
                  f"unexpected streams {decision_obs['stdout']!r} / {oracle_obs['stdout']!r}")
        elif "expected_mode" in case:
            check(decision_obs.get("mode") == case["expected_mode"],
                  f"restored mode {decision_obs.get('mode')} != {case['expected_mode']}")
        result["result"] = "reproduced"
    else:
        check(decision.get("kind") in ("Reused", "Executed"),
              f"decision kind {decision.get('kind')!r} is neither a hit nor an execution")
        check(matches, "observations differ from fresh native execution")
        check(oracle_obs["exit"] == 0, "the oracle did not succeed")
        if case["output"] is not None:
            check(decision_obs.get("present") and oracle_obs.get("present"),
                  "expected output is missing")
            check(decision_obs["mode"] == oracle_obs["mode"],
                  f"mode {decision_obs['mode']} != fresh {oracle_obs['mode']}")
            if not case.get("unreadable_output"):
                check(decision_obs.get("content_sha256") == oracle_obs.get("content_sha256"),
                      "content differs from fresh execution")
        if "expected_mode" in case:
            check(decision_obs.get("mode") == case["expected_mode"],
                  f"observed mode {decision_obs.get('mode')} != {case['expected_mode']}")
            check(oracle_obs.get("mode") == case["expected_mode"],
                  f"fresh mode {oracle_obs.get('mode')} != {case['expected_mode']}")
        if "expected_stdout" in case:
            check(decision_obs["stdout"].decode() == case["expected_stdout"],
                  f"stdout {decision_obs['stdout']!r} != {case['expected_stdout']!r}")
        result["result"] = "sound"
    result["accepted"] = True
    return result


def build_driver():
    directory = pathlib.Path(tempfile.mkdtemp(prefix="p0-driver-"))
    binary = directory / "p0-driver"
    completed = subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(DRIVER_SOURCE),
         "-o", str(binary)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"fixture build failed: {completed.stderr[-800:]}")
    provenance = {
        "tracejit_sha256": hashlib.sha256(TRACEJIT.read_bytes()).hexdigest(),
        "driver_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "driver_source_sha256": hashlib.sha256(DRIVER_SOURCE.read_bytes()).hexdigest(),
        "kernel_release": os.uname().release,
        "python": sys.version.split()[0],
    }
    return binary, provenance


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=sorted(CASES))
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="sound")
    parser.add_argument("--out")
    arguments = parser.parse_args()

    unknown = set(arguments.case) - set(CASES)
    if unknown:
        raise SystemExit(f"unknown cases: {sorted(unknown)}")
    if not TRACEJIT.exists():
        raise SystemExit(f"build the CLI first: {TRACEJIT} is missing")

    driver, provenance = build_driver()
    print("provenance " + " ".join(f"{key}={value}" for key, value in provenance.items()))
    results = []
    failures = []
    for identifier in arguments.case:
        for trial in range(1, arguments.trials + 1):
            try:
                result = run_trial(identifier, CASES[identifier], driver, provenance,
                                   arguments.expect, trial)
                results.append(result)
                if "decision_kind" not in result:
                    print(f"{identifier} trial {trial}: -> {result['result']}")
                    continue
                print(
                    f"{identifier} trial {trial}: kind={result['decision_kind']} "
                    f"stdout={result['decision_stdout']!r}/{result['oracle_stdout']!r} "
                    f"mode={result['decision_mode']}/{result['oracle_mode']} -> {result['result']}"
                )
            except Failure as failure:
                failures.append({"id": identifier, "trial": trial, "error": str(failure)})
                print(f"{identifier} trial {trial}: FAILED - {failure}")

    document = {
        "provenance": provenance,
        "expectation": arguments.expect,
        "results": results,
        "failures": failures,
    }
    if arguments.out:
        path = pathlib.Path(arguments.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
    if failures:
        print(f"{len(failures)} trial(s) failed")
        raise SystemExit(1)
    print(f"{len(results)} trials passed with expectation={arguments.expect}")


if __name__ == "__main__":
    main()
