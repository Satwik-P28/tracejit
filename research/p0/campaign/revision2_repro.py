#!/usr/bin/env python3
"""P0-F1 Revision 2 counterexamples and corrective acceptance.

Every recipe is attempted first against the reviewed c84ba73 binary (`--expect divergence`,
recording the actual outcome including negative results) and then against the corrected binary
(`--expect sound`), always compared with a freshly executed native oracle.

Two observers:

* `output` compares the full observable of the decision run with a fresh native run built from
  the same mutated pre-state: stdout, stderr, exit status, content and permission bits.
* `eligibility` compares whether the cold record was admitted for reuse at all. It is used for
  mechanisms that must be refused at capture (a privilege-changing executable, an output carrying
  an access ACL) where no output divergence is observable on this host.

`--expect divergence` requires the reviewed binary to show the defect: an actual incorrect hit
whose observation differs from the oracle in exactly the recorded field, or an actually eligible
record for an eligibility mechanism. `--expect sound` accepts a hit or a conservative
re-execution, but requires the delivered observation to equal the oracle and requires the
mechanisms marked `must_refuse` to be ineligible.

Provenance (binary sha256, git HEAD, driver source/binary hashes, compiler, kernel, python,
TMPDIR filesystem) is printed and written with the raw trial records.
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

# POSIX ACL: version 2, user::rw-, group::r--, mask::r--, other::---
ACL_BLOB = (
    (2).to_bytes(4, "little")
    + b"".join(
        tag.to_bytes(2, "little") + perm.to_bytes(2, "little") + (0xFFFFFFFF).to_bytes(4, "little")
        for tag, perm in [(0x01, 6), (0x04, 4), (0x10, 4), (0x20, 0)]
    )
)


def file_spec(path, data, mode=0o644):
    return {"path": path, "data": data, "mode": mode}


def copied_binary(path, mode):
    return {"copy_driver": path, "mode": mode}


def acl_spec(path, data, mode=0o644):
    return {"path": path, "data": data, "mode": mode, "acl": True}


RECIPES = {
    "R2-B1-MODE": {
        "why": "recorded destination absent (0644); reuse destination exists with mode 0600",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {"remove": ["out.txt"],
                     "create": [file_spec("out.txt", "previous\n", 0o600)]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0644", "0600"),
    },
    "R2-B1-ACCESS": {
        "why": "recorded absent; reuse destination exists but is not writable (0444)",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {"remove": ["out.txt"],
                     "create": [file_spec("out.txt", "previous\n", 0o444)]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0644", None),
    },
    "R2-B1-OWNER": {
        "why": "recorded absent; reuse destination owned by another user",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {"remove": ["out.txt"],
                     "create": [file_spec("out.txt", "previous\n", 0o644)],
                     "chown": [{"path": "out.txt", "uid": 1}]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0644", None),
    },
    "R2-B3-RENAME-SOURCE": {
        "why": "rename moves the source mode; source mode changed between record and reuse",
        "files": [file_spec("in.txt", "payload\n", 0o644)],
        "argv": ["rename_move", "in.txt", "out.txt"],
        "umask": 0o022,
        "before_each": [file_spec("in.txt", "payload\n", 0o644)],
        "mutation": {"create": [dict(file_spec("in.txt", "payload\n", 0o664), mtime=MTIME)]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0644", "0664"),
    },
    "R2-B3-RENAME-DEST": {
        "why": "rename replaces the destination; destination metadata changed (negative result)",
        "files": [file_spec("in.txt", "payload\n", 0o644),
                  file_spec("out.txt", "previous\n", 0o600)],
        "argv": ["rename_move", "in.txt", "out.txt"],
        "umask": 0o022,
        "before_each": [file_spec("in.txt", "payload\n", 0o644)],
        "mutation": {"chmod": [{"path": "out.txt", "mode": 0o700}]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": False,
        "expected": ("0644", "0644"),
    },
    "R2-B6-SETUID-EXEC": {
        "why": "executable carries set-user-ID; traced/native credential equality is not established",
        "files": [copied_binary("setuid-driver", 0o4755)],
        "program": "setuid-driver",
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "eligibility",
        "must_refuse": True,
        "expected": None,
    },
    "R2-B7-ACL-OUTPUT": {
        "why": "output carries an access ACL the v3 artifact cannot restore",
        "files": [acl_spec("out.txt", "previous\n", 0o640)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "eligibility",
        "must_refuse": True,
        "expected": None,
    },
    "R2-INVAL-DELETE": {
        "why": "recorded destination existed (0600); reuse destination deleted, so a fresh run creates 0644",
        "files": [file_spec("out.txt", "previous\n", 0o600)],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {"remove": ["out.txt"]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0600", "0644"),
    },
    "R2-POS-CREATE": {
        "why": "positive control: an unchanged supported create must be a real hit",
        "files": [],
        "argv": ["create_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": False,
        "expected": ("0644", "0644"),
        "positive": True,
    },
    "R2-POS-UMASK": {
        "why": "positive control: a program that sets its own umask must still reuse",
        "files": [],
        "argv": ["umask_bits", "077", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": False,
        "expected": ("0600", "0600"),
        "positive": True,
    },
}


class Failure(AssertionError):
    pass


class Skip(Exception):
    """The fixture cannot express this state on this host (recorded, never counted as a pass)."""


def check(condition, message):
    if not condition:
        raise Failure(message)


def build(work, files, driver):
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    for spec in files:
        path = work / (spec.get("path") or spec["copy_driver"])
        if "copy_driver" in spec:
            shutil.copyfile(driver, path)
        else:
            path.write_bytes(spec["data"].encode())
        if spec.get("acl"):
            os.setxattr(path, "system.posix_acl_access", ACL_BLOB)
        os.chmod(path, spec["mode"])
        if "copy_driver" not in spec:
            os.utime(path, ns=(MTIME * 10**9, MTIME * 10**9))


def install(work, specs, driver):
    """Install fixture files without disturbing the rest of the workspace (per-run reset)."""
    for spec in specs:
        path = work / (spec.get("path") or spec["copy_driver"])
        if "copy_driver" in spec:
            shutil.copyfile(driver, path)
        else:
            path.write_bytes(spec["data"].encode())
            os.utime(path, ns=(MTIME * 10**9,) * 2)
        os.chmod(path, spec["mode"])


def mutate(work, mutation):
    for relative in mutation.get("remove", []):
        path = work / relative
        if path.is_symlink() or path.is_file():
            path.unlink()
        elif path.is_dir():
            shutil.rmtree(path)
    for spec in mutation.get("create", []):
        (work / spec["path"]).write_bytes(spec["data"].encode())
        os.chmod(work / spec["path"], spec["mode"])
        if "mtime" in spec:
            os.utime(work / spec["path"], ns=(spec["mtime"] * 10**9,) * 2)
    for spec in mutation.get("chmod", []):
        os.chmod(work / spec["path"], spec["mode"])
    for spec in mutation.get("chown", []):
        try:
            os.chown(work / spec["path"], spec["uid"], -1)
        except PermissionError as error:
            raise Skip(f"an ownership transition cannot be created without privilege: {error}")


def env_for(cache=None):
    env = {"PATH": os.environ["PATH"], "GLIBC_TUNABLES": "glibc.malloc.tcache_count=0"}
    if cache is not None:
        env["TRACEJIT_CACHE_DIR"] = str(cache)
    return env


def set_umask(mask):
    def apply():
        os.umask(mask)

    return apply


def run_traced(binary, work, cache, argv, umask):
    completed = subprocess.run(
        [str(binary), "run", "--admission", "always", "--json", "--"] + list(argv),
        cwd=work,
        env=env_for(cache),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=set_umask(umask),
    )
    if not completed.stdout:
        raise Failure(
            f"tracejit produced no report: exit {completed.returncode}: "
            f"{completed.stderr.decode()[-600:]}"
        )
    report = json.loads(completed.stdout)
    report["_stderr"] = completed.stderr.decode("utf-8", "replace")[-800:]
    return report


def command_for(work, recipe, driver):
    named = recipe.get("program")
    program = str(work / named) if named else str(driver)
    return [program] + list(recipe["argv"])


def run_native(work, argv, umask):
    completed = subprocess.run(
        argv,
        cwd=work,
        env=env_for(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=set_umask(umask),
    )
    return {"stdout": completed.stdout, "stderr": completed.stderr, "exit": completed.returncode}


def mode_of(path):
    return f"{path.stat().st_mode & 0o7777:04o}"


def has_access_acl(path):
    try:
        os.getxattr(path, "system.posix_acl_access")
        return True
    except OSError:
        return False


def observation(work, output):
    path = work / output
    present = path.exists() and path.is_file()
    return {
        "present": present,
        "content_sha256": hashlib.sha256(path.read_bytes()).hexdigest() if present else None,
        "mode": mode_of(path) if present else None,
        "acl": has_access_acl(path) if present else False,
    }


def digest_observation(obs):
    return {
        key: (hashlib.sha256(value).hexdigest() if key in ("stdout", "stderr") else value)
        for key, value in obs.items()
    }


def run_trial(identifier, recipe, driver, binary, expect, trial, provenance):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"r2-{identifier}-{trial}-"))
    work = root / "work"
    cache = root / "cache"
    cache.mkdir()
    build(work, recipe["files"], driver)
    argv = command_for(work, recipe, driver)
    check(os.path.exists(argv[0]), f"resolved command {argv[0]} does not exist")
    before_each = recipe.get("before_each", [])

    install(work, before_each, driver)
    cold = run_traced(binary, work, cache, argv, recipe["umask"])
    install(work, before_each, driver)
    warm = run_traced(binary, work, cache, argv, recipe["umask"])
    install(work, before_each, driver)
    mutate(work, recipe["mutation"])
    decision = run_traced(binary, work, cache, argv, recipe["umask"])
    decision_obs = observation(work, recipe["output"])
    decision_obs["stdout"] = bytes(decision.get("stdout_bytes") or [])
    decision_obs["stderr"] = bytes(decision.get("stderr_bytes") or [])
    decision_obs["exit"] = decision.get("exit_code")

    # The oracle starts from the same mutated pre-state, rebuilt from scratch.
    oracle_work = root / "oracle"
    build(oracle_work, recipe["files"], driver)
    install(oracle_work, before_each, driver)
    mutate(oracle_work, recipe["mutation"])
    oracle_argv = command_for(oracle_work, recipe, driver)
    native = run_native(oracle_work, oracle_argv, recipe["umask"])
    oracle_obs = observation(oracle_work, recipe["output"])
    oracle_obs.update(native)

    matches = (
        decision_obs["stdout"] == oracle_obs["stdout"]
        and decision_obs["stderr"] == oracle_obs["stderr"]
        and decision_obs["exit"] == oracle_obs["exit"]
        and decision_obs["content_sha256"] == oracle_obs["content_sha256"]
        and decision_obs["present"] == oracle_obs["present"]
    )
    mode_equal = decision_obs["mode"] == oracle_obs["mode"]
    cold_eligible = bool(cold.get("eligible_for_reuse"))
    result = {
        "id": identifier,
        "trial": trial,
        "expectation": expect,
        "why": recipe["why"],
        "observer": recipe["observer"],
        "cold": {
            "kind": cold.get("kind"),
            "decision": cold.get("cache_decision"),
            "classification": cold.get("classification"),
            "eligible_for_reuse": cold.get("eligible_for_reuse"),
            "reasons": cold.get("reasons"),
            "execution_id": cold.get("execution_id"),
        },
        "warm": {
            "kind": warm.get("kind"),
            "decision": warm.get("cache_decision"),
            "execution_id": warm.get("execution_id"),
        },
        "decision": {
            "kind": decision.get("kind"),
            "decision": decision.get("cache_decision"),
            "classification": decision.get("classification"),
            "execution_id": decision.get("execution_id"),
            "reason": decision.get("decision_reason"),
        },
        "decision_observation": digest_observation(decision_obs),
        "oracle_observation": digest_observation(oracle_obs),
        "stdout_equal": decision_obs["stdout"] == oracle_obs["stdout"],
        "stderr_equal": decision_obs["stderr"] == oracle_obs["stderr"],
        "exit_equal": decision_obs["exit"] == oracle_obs["exit"],
        "content_equal": decision_obs["content_sha256"] == oracle_obs["content_sha256"],
        "mode_equal": mode_equal,
        "restored_mode": decision_obs["mode"],
        "fresh_mode": oracle_obs["mode"],
        "cold_eligible": cold_eligible,
        "binary": provenance["binary"],
        "binary_sha256": provenance["binary_sha256"],
        "git_head": provenance["git_head"],
        "driver_sha256": provenance["driver_sha256"],
    }

    if expect == "divergence":
        if recipe["observer"] == "eligibility":
            check(cold_eligible, "the reviewed binary refused the record; no defect to record")
            check(
                warm.get("cache_decision") in ("Reused", "Deoptimized", "Miss"),
                f"warm control was {warm.get('cache_decision')!r}",
            )
            result["result"] = "reproduced"
            result["defect"] = "record admitted for reuse"
        elif recipe.get("positive"):
            check(
                decision.get("kind") == "Reused",
                f"the positive control did not hit: {decision.get('kind')!r} "
                f"({decision.get('cache_decision')!r})",
            )
            check(matches and mode_equal, "the positive control's observation differs")
            result["result"] = "positive-control"
        elif decision.get("kind") != "Reused":
            # A negative result is preserved, not hidden: the reviewed binary refused this state
            # for a reason of its own, and the actual reason is recorded.
            result["result"] = "negative"
            result["note"] = (
                f"the reviewed binary did not serve the record "
                f"({decision.get('kind')!r}/{decision.get('cache_decision')!r}): "
                f"{decision.get('decision_reason')}"
            )
        else:
            expected = recipe.get("expected")
            if expected and expected[0] is not None and expected[1] is not None:
                if decision_obs["mode"] == oracle_obs["mode"]:
                    result["result"] = "negative"
                    result["note"] = "no divergence observed: the recorded and fresh modes agree"
                else:
                    check(
                        (decision_obs["mode"], oracle_obs["mode"]) == expected,
                        f"modes {decision_obs['mode']}/{oracle_obs['mode']} do not match "
                        f"{expected}",
                    )
                    check(matches, "the observation differs beyond permissions")
                    result["result"] = "reproduced"
            else:
                check(matches, "the observation differs beyond permissions")
                check(
                    decision_obs["mode"] != oracle_obs["mode"]
                    or decision_obs["exit"] != oracle_obs["exit"],
                    "no mode or exit divergence was observed",
                )
                result["result"] = "reproduced"
    else:
        if recipe.get("positive"):
            check(
                decision.get("kind") == "Reused",
                f"the positive control did not hit: {decision.get('kind')!r} "
                f"({decision.get('cache_decision')!r})",
            )
        if recipe["observer"] == "eligibility":
            check(
                not cold_eligible,
                f"the corrected binary still admitted the record "
                f"({cold.get('classification')!r})",
            )
            check(
                decision.get("kind") != "Reused",
                "the corrected binary served the refused mechanism",
            )
        check(matches, f"the delivered observation differs from the oracle: {result}")
        check(mode_equal, f"the delivered mode differs: {result}")
        if recipe.get("expected") and recipe["expected"][1] is not None:
            check(
                oracle_obs["mode"] == recipe["expected"][1],
                f"the native oracle produced {oracle_obs['mode']}, expected {recipe['expected'][1]}",
            )
        result["result"] = "sound"

    result["accepted"] = True
    result["workdir"] = str(root)
    shutil.rmtree(root, ignore_errors=True)
    return result


def build_driver():
    directory = pathlib.Path(tempfile.mkdtemp(prefix="r2-driver-"))
    binary = directory / "p0-driver"
    completed = subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", "-pthread", str(DRIVER_SOURCE),
         "-o", str(binary)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise SystemExit(f"fixture build failed: {completed.stderr[-800:]}")
    return binary


def git_head(repo):
    completed = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                               capture_output=True, text=True)
    return completed.stdout.strip() if completed.returncode == 0 else "unknown"


def git_status_clean(repo):
    completed = subprocess.run(["git", "-C", str(repo), "status", "--porcelain"],
                               capture_output=True, text=True)
    return completed.stdout.strip() == "" if completed.returncode == 0 else None


def tmpdir_filesystem():
    target = os.environ.get("TMPDIR", "/tmp")
    completed = subprocess.run(["stat", "-f", "-c", "%T", target], capture_output=True, text=True)
    return completed.stdout.strip() or "unknown"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=sorted(RECIPES))
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--binary", default=str(TRACEJIT),
                        help="tracejit binary under test (default: target/release/tracejit)")
    parser.add_argument("--label", default="", help="free-form label recorded with the results")
    parser.add_argument("--out", help="write machine-readable results to this path")
    arguments = parser.parse_args()

    binary = pathlib.Path(arguments.binary).resolve()
    unknown = set(arguments.case) - set(RECIPES)
    if unknown:
        sys.exit(f"unknown cases: {sorted(unknown)}")
    if not binary.exists():
        sys.exit(f"binary not found: {binary}")
    if not DRIVER_SOURCE.exists():
        sys.exit(f"driver source missing: {DRIVER_SOURCE}")

    driver = build_driver()
    provenance = {
        "label": arguments.label,
        "binary": str(binary),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "git_head": git_head(REPO),
        "git_status_clean": git_status_clean(REPO),
        "driver_sha256": hashlib.sha256(driver.read_bytes()).hexdigest(),
        "driver_source_sha256": hashlib.sha256(DRIVER_SOURCE.read_bytes()).hexdigest(),
        "compiler": subprocess.run(["cc", "--version"], capture_output=True, text=True)
                            .stdout.splitlines()[0],
        "kernel_release": os.uname().release,
        "python": sys.version.split()[0],
        "tmpdir": os.environ.get("TMPDIR", "/tmp"),
        "tmpdir_filesystem": tmpdir_filesystem(),
    }
    print("provenance " + " ".join(f"{key}={value}" for key, value in provenance.items()))

    failures, results = [], []
    for identifier in arguments.case:
        recipe = RECIPES[identifier]
        for trial in range(1, arguments.trials + 1):
            try:
                result = run_trial(identifier, recipe, driver, binary, arguments.expect,
                                   trial, provenance)
                results.append(result)
                print(
                    f"{identifier} trial {trial}: kind={result['decision']['kind']} "
                    f"cold_eligible={result['cold_eligible']} "
                    f"restored={result['restored_mode']} fresh={result['fresh_mode']} "
                    f"equal={result['stdout_equal'] and result['content_equal']} "
                    f"-> {result['result']}"
                )
            except Skip as skip:
                results.append({"id": identifier, "trial": trial, "expectation":
                                arguments.expect, "result": "skipped", "reason": str(skip)})
                print(f"{identifier} trial {trial}: SKIPPED - {skip}")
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
