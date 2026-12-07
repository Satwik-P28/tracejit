#!/usr/bin/env python3
"""Minimal reproductions of the output-permission false hits, with a corrective-acceptance mode.

Two distinct branches (review R2-4):

* `--expect divergence` demonstrates the defect. It requires an **actual incorrect cache hit**: the
  decision must be `Reused`, its observation must match the native oracle on stdout, stderr, exit
  status and output content, and only the permission bits may differ, exactly as tabulated.
* `--expect sound` is the acceptance test a production correction must pass. It accepts either a
  cache hit whose full observation matches the oracle, or a conservative re-execution (miss,
  deoptimisation or refusal) whose observation matches the oracle, **including a fix that refuses
  admission from the cold invocation onward**. An error, a failed command, a missing expected
  output, a mismatched mode or an unverified observation is **not** sound. Recovery of useful hits
  is measured by separate positive controls, not by demanding that an unsafe case stay eligible.

Every trial asserts its execution preconditions and rebuilds the fixture from the reviewed source,
recording source and binary hashes. `--out` writes the machine-readable results.
"""
import argparse
import hashlib
import json
import os
import pathlib
import resource
import shutil
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parent.parent.parent
TRACEJIT = REPO / "target/release/tracejit"
DRIVER_SOURCE = HERE / "p0_driver.c"
MTIME = 1577836800


def file(path, data, mode=0o644):
    return {"path": path, "data": data, "mode": mode}


RECIPES = {
    "PROC-01": {
        "why": "umask 022 -> 077 with the output deleted before reuse",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o077,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0600"),
    },
    "PROC-03": {
        "why": "umask 022 -> 002 with the output deleted before reuse",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o002,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0664"),
    },
    "PROC-04": {
        "why": "recorded under umask 077, reused under umask 022",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o077,
        "umask_b": 0o022,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0600", "0644"),
    },
    "PROC-08": {
        "why": "warm deoptimises, then the mutation reuses the earlier cold record",
        "files": [],
        "argv": ["append_out", "log.txt", "marker\n"],
        "umask_a": 0o022,
        "umask_b": 0o077,
        "mutation": {"remove": ["log.txt"]},
        "output": "log.txt",
        "warm": "Deoptimized",
        "expected": ("0644", "0600"),
    },
    "FD-06": {
        "why": "destination mode changed 0644 -> 0600 before reuse",
        "files": [file("out.bin", "previous\n")],
        "argv": ["create_out", "out.bin", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"chmod": [{"path": "out.bin", "mode": 0o600}]},
        "output": "out.bin",
        "warm": "Reused",
        "expected": ("0644", "0600"),
    },
    "RESTORE-02": {
        "why": "destination 0600 deleted; the record's mode is the deleted file's old mode",
        "files": [file("out.txt", "previous\n", mode=0o600)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0600", "0644"),
    },
    "RESTORE-03": {
        "why": "destination mode changed 0644 -> 0755 before reuse",
        "files": [file("out.txt", "previous\n", mode=0o644)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask_a": 0o022,
        "umask_b": 0o022,
        "mutation": {"chmod": [{"path": "out.txt", "mode": 0o755}]},
        "output": "out.txt",
        "warm": "Reused",
        "expected": ("0644", "0755"),
    },
}


class Failure(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def setup(umask):
    def apply():
        os.umask(umask)

    return apply


def build(work, files):
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for spec in files:
        path = work / spec["path"]
        path.write_bytes(spec["data"].encode())
        os.chmod(path, spec["mode"])
        os.utime(path, ns=(MTIME * 10**9, MTIME * 10**9))


def mutate(work, mutation):
    for relative in mutation.get("remove", []):
        path = work / relative
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for spec in mutation.get("chmod", []):
        os.chmod(work / spec["path"], spec["mode"])


def env_for(cache=None):
    env = {
        "PATH": os.environ["PATH"],
        "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0",
    }
    if cache is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache)
    return env


def tracejit(work, cache, recipe, driver, umask):
    completed = subprocess.run(
        [str(TRACEJIT), "run", "--admission", "always", "--json", "--", str(driver)]
        + list(recipe["argv"]),
        cwd=work,
        env=env_for(cache),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=setup(umask),
    )
    if not completed.stdout:
        raise Failure(f"tracejit produced no report: exit {completed.returncode}: "
                      f"{completed.stderr.decode()[-600:]}")
    try:
        report = json.loads(completed.stdout)
    except Exception as exception:  # noqa: BLE001
        raise Failure(f"unparseable report: {exception}: {completed.stdout[:300]!r}")
    report["_process"] = {"exit": completed.returncode,
                          "stderr": completed.stderr.decode("utf-8", "replace")[-1000:]}
    return report


def native(work, recipe, driver, umask):
    completed = subprocess.run(
        [str(driver)] + list(recipe["argv"]),
        cwd=work,
        env=env_for(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=setup(umask),
    )
    return {"stdout": completed.stdout, "stderr": completed.stderr, "exit": completed.returncode}


def mode_of(path):
    return f"{path.stat().st_mode & 0o777:04o}"


def decision_observation(report, work, output):
    path = work / output
    return {
        "stdout": bytes(report.get("stdout_bytes") or []),
        "stderr": bytes(report.get("stderr_bytes") or []),
        "exit": report.get("exit_code"),
        "present": path.exists(),
        "content_sha256": hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None,
        "mode": mode_of(path) if path.exists() else None,
    }


def observations_match(decision, oracle):
    return (decision["stdout"] == oracle["stdout"]
            and decision["stderr"] == oracle["stderr"]
            and decision["exit"] == oracle["exit"]
            and decision["content_sha256"] == oracle["content_sha256"])


def divergence_accepts(decision_kind, matches, restored_mode, fresh_mode, expected):
    """Defect branch: only an actual incorrect hit with the tabulated divergence qualifies."""
    return (decision_kind == "Reused" and matches
            and restored_mode is not None and fresh_mode is not None
            and restored_mode != fresh_mode
            and (restored_mode, fresh_mode) == expected)


def expected_native_mode(recipe):
    expected = recipe.get("expected")
    return expected[1] if expected and len(expected) == 2 else None


def sound_accepts(decision_kind, decision_exit, oracle_exit, matches, mode_equal, parse_error,
                  output_present=True, oracle_mode=None, expected_mode=None):
    """Acceptance predicate: a correct fix may reuse *or* conservatively re-execute.

    A correct fix that adds umask to the identity or strengthens the output-prestate guard will
    deoptimise or miss; that is sound and must pass. An error, a failed command, an observation
    mismatch, a missing expected output or a permission mismatch (including a fresh-execution mode
    that differs from the recipe) is not sound.
    """
    if parse_error or not output_present:
        return False
    if decision_kind not in ("Reused", "Executed"):
        return False
    if oracle_exit != 0 or decision_exit != oracle_exit:
        return False
    if not (matches and mode_equal):
        return False
    if expected_mode is not None and oracle_mode != expected_mode:
        return False
    return True


def sound_trial_accepts(cold, decision_kind, decision_obs, oracle_obs, recipe):
    """Integrated acceptance path for one trial (review R3-3).

    `cold` is intentionally unconstrained: a correct correction may refuse admission from the
    cold invocation onward. What must hold is that the oracle executed successfully, the expected
    output exists, and the observation actually delivered equals the oracle's on streams, exit
    status, content, permissions and the recipe's expected native mode. Missing outputs can never
    compare as two matching `None` values.
    """
    if not oracle_obs.get("present") or not decision_obs.get("present"):
        return False
    return sound_accepts(
        decision_kind, decision_obs["exit"], oracle_obs["exit"],
        observations_match(decision_obs, oracle_obs),
        decision_obs["mode"] == oracle_obs["mode"], False, True,
        oracle_obs["mode"], expected_native_mode(recipe),
    )


def run_trial(identifier, recipe, driver, driver_provenance, expect, trial):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"p0-{identifier}-{trial}-"))
    work = root / "work"
    cache = root / "cache"
    cache.mkdir()
    build(work, recipe["files"])

    cold = tracejit(work, cache, recipe, driver, recipe["umask_a"])
    warm = tracejit(work, cache, recipe, driver, recipe["umask_a"])

    if expect == "divergence":
        # Strict defect-mode preconditions: only a real recorded, reusable execution followed by
        # a real cache hit can demonstrate the defect. Acceptance mode deliberately does not
        # impose these: refusing admission from the cold invocation onward is a valid correction.
        check(cold.get("kind") == "Executed",
              f"cold invocation was {cold.get('kind')!r}, not a recorded execution")
        check(cold.get("classification") in ("Guarded", "Proven"),
              f"cold classification {cold.get('classification')!r} is not reusable")
        check(cold.get("eligible_for_reuse") is not False,
              "cold record was not eligible for reuse")
        check(warm.get("cache_decision") == recipe["warm"],
              f"warm control was {warm.get('cache_decision')}, expected {recipe['warm']}")
    mutate(work, recipe["mutation"])
    decision = tracejit(work, cache, recipe, driver, recipe["umask_b"])
    decision_obs = decision_observation(decision, work, recipe["output"])
    decision_id = decision.get("execution_id")
    decision_kind = decision.get("kind")

    # Rebuild the mutated pre-state from scratch: a restore may have replaced the output inode, so
    # the workspace as it stands is not the pre-state the oracle must start from.
    build(work, recipe["files"])
    mutate(work, recipe["mutation"])
    oracle = native(work, recipe, driver, recipe["umask_b"])
    output = work / recipe["output"]
    oracle_obs = {
        "stdout": oracle["stdout"],
        "stderr": oracle["stderr"],
        "exit": oracle["exit"],
        "present": output.exists(),
        "content_sha256": hashlib.sha256(output.read_bytes()).hexdigest() if output.exists() else None,
        "mode": mode_of(output) if output.exists() else None,
    }

    matches = observations_match(decision_obs, oracle_obs)
    result = {
        "id": identifier,
        "trial": trial,
        "expectation": expect,
        "cold": {"kind": cold.get("kind"), "decision": cold.get("cache_decision"),
                 "classification": cold.get("classification"),
                 "eligible_for_reuse": cold.get("eligible_for_reuse"),
                 "execution_id": cold.get("execution_id")},
        "warm": {"kind": warm.get("kind"), "decision": warm.get("cache_decision"),
                 "execution_id": warm.get("execution_id")},
        "decision": {"kind": decision_kind, "decision": decision.get("cache_decision"),
                     "execution_id": decision_id, "guards": decision.get("guards"),
                     "process_exit": decision["_process"]["exit"]},
        "decision_observation": {key: value if key != "stdout" and key != "stderr"
                                 else hashlib.sha256(value).hexdigest()
                                 for key, value in decision_obs.items()},
        "oracle_observation": {key: value if key != "stdout" and key != "stderr"
                               else hashlib.sha256(value).hexdigest()
                               for key, value in oracle_obs.items()},
        "stdout_equal": decision_obs["stdout"] == oracle_obs["stdout"],
        "stderr_equal": decision_obs["stderr"] == oracle_obs["stderr"],
        "exit_equal": decision_obs["exit"] == oracle_obs["exit"],
        "content_equal": decision_obs["content_sha256"] == oracle_obs["content_sha256"],
        "mode_equal": decision_obs["mode"] == oracle_obs["mode"],
        "restored_mode": decision_obs["mode"],
        "fresh_mode": oracle_obs["mode"],
        "provenance": driver_provenance,
    }

    if expect == "divergence":
        check(decision_kind == "Reused",
              f"decision invocation was {decision_kind!r} "
              f"({decision.get('cache_decision')!r}), not an incorrect hit")
        check(oracle_obs["present"] and decision_obs["present"],
              f"expected output {recipe['output']} is missing from the observation")
        check(matches, "observation differs beyond permissions; not a permissions-only divergence")
        check(decision["guards"]["passed"] == decision["guards"]["checked"],
              "decision reported a guard failure")
        check(divergence_accepts(decision_kind, matches, decision_obs["mode"],
                                 oracle_obs["mode"], recipe["expected"]),
              f"modes {decision_obs['mode']} / {oracle_obs['mode']} do not match the expected "
              f"{recipe['expected']}")
        if identifier == "PROC-08":
            check(decision_id == cold.get("execution_id"),
                  f"decision reused {decision_id}, not the earlier cold record "
                  f"{cold.get('execution_id')}")
            check(decision_id != warm.get("execution_id"),
                  f"decision reused the intervening warm execution {warm.get('execution_id')}")
        result["result"] = "reproduced"
    else:
        check(sound_trial_accepts(cold, decision_kind, decision_obs, oracle_obs, recipe),
              f"not sound: kind={decision_kind}, matches={matches}, "
              f"present {decision_obs['present']}/{oracle_obs['present']}, "
              f"modes {decision_obs['mode']}/{oracle_obs['mode']}, "
              f"exit {decision_obs['exit']}/{oracle_obs['exit']}")
        result["result"] = "sound"
    result["accepted"] = True
    result["workdir"] = str(root)
    return result


def build_driver():
    """Always compile the fixture from the reviewed source; never reuse a stale binary."""
    directory = pathlib.Path(tempfile.mkdtemp(prefix="p0-driver-"))
    binary = directory / "p0-driver"
    completed = subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(DRIVER_SOURCE),
         "-o", str(binary)],
        capture_output=True, text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"fixture build failed: {completed.stderr[-800:]}")
    provenance = {
        "tracejit_sha256": hashlib.sha256(TRACEJIT.read_bytes()).hexdigest(),
        "driver_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "driver_source_sha256": hashlib.sha256(DRIVER_SOURCE.read_bytes()).hexdigest(),
        "compiler": subprocess.run(["cc", "--version"], capture_output=True, text=True)
                            .stdout.splitlines()[0],
        "kernel_release": os.uname().release,
        "python": sys.version.split()[0],
    }
    return binary, provenance


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=sorted(RECIPES))
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--out", help="write machine-readable results to this path")
    parser.add_argument("--json", action="store_true")
    arguments = parser.parse_args()

    unknown = set(arguments.case) - set(RECIPES)
    if unknown:
        sys.exit(f"unknown cases: {sorted(unknown)}")
    if not TRACEJIT.exists():
        sys.exit(f"build the CLI first: {TRACEJIT} is missing")
    if not DRIVER_SOURCE.exists():
        sys.exit(f"driver source missing: {DRIVER_SOURCE}")

    driver, provenance = build_driver()
    print("provenance " + " ".join(f"{key}={value}" for key, value in provenance.items()))

    failures = []
    results = []
    for identifier in arguments.case:
        recipe = RECIPES[identifier]
        for trial in range(1, arguments.trials + 1):
            try:
                result = run_trial(identifier, recipe, driver, provenance,
                                   arguments.expect, trial)
                results.append(result)
                print(f"{identifier} trial {trial}: kind={result['decision']['kind']} "
                      f"restored={result['restored_mode']} fresh={result['fresh_mode']} "
                      f"content_equal={result['content_equal']} "
                      f"execution_id={result['decision']['execution_id']} -> {result['result']}")
            except Failure as failure:
                failures.append({"id": identifier, "trial": trial, "error": str(failure)})
                print(f"{identifier} trial {trial}: FAILED - {failure}")

    document = {"provenance": provenance, "expectation": arguments.expect,
                "results": results, "failures": failures}
    if arguments.out:
        path = pathlib.Path(arguments.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=1, sort_keys=True) + "\n")
    if arguments.json:
        print(json.dumps(document, indent=1, sort_keys=True))
    if failures:
        print(f"{len(failures)} trial(s) failed")
        raise SystemExit(1)
    print(f"{len(results)} trials passed with expectation={arguments.expect}")


if __name__ == "__main__":
    main()
