#!/usr/bin/env python3
"""P0-F1 Revision 5 counterexample and corrective acceptance.

The Revision 2/3/4 harnesses are reused unchanged (`revision2_repro.py`); this module adds the
mechanism Revision 5 changed and runs it with the same two-phase protocol: attempt the defect
against the reviewed binary (build of `1052ef6`, whose `crates/` tree is `e0f2727`) with
`--expect divergence`, then require sound delivery from the corrected binary with `--expect sound`.

`R5-B7-PREPUBLICATION-PERMISSION` is constructible end to end. A restore is paused after the
backups and before the destination rename (`TRACEJIT_TEST_RESTORE_PAUSE_PATH`/`_MARKER`). While it
is paused another writer changes the destination's permission state **in place** — same inode, same
name, same link count, only mode 0644 -> 0600. The destination and the private rollback link are one
inode, so the change reaches both. The reviewed binary has no permission-state comparison at that
checkpoint, so it publishes the record's 0644 and destroys the mutated inode; the corrected binary
refuses inside the transaction, the mutated inode survives, and the retraced execution truncates it
in place, leaving the 0600 the native oracle leaves.

`R5-B7-CREATION-TRANSITION` is record fidelity rather than a live divergence: Revision 4 wrote the
artifact's final metadata into the creation observation's `produced`, so the correspondence check
compared the artifact with a copy of itself. On an honest record the rewrite only fires when the two
states differ, and then the metadata operation that changed it is recorded too, so the CLI cannot
emit a record that exposes the difference. It is pinned at unit level (see `UNIT_LEVEL`) and its
construction attempt is recorded in `SKIPPED` rather than omitted.
"""
import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time

import revision2_repro as r2

HERE = pathlib.Path(__file__).resolve().parent
DRIVER_SOURCE = HERE / "revision4_driver.c"


SKIPPED = {
    "R5-B7-CREATION-TRANSITION": {
        "why": "the artifact's final metadata must not be written into the creation's own "
               "descriptor-observed state; the two states are kept apart and the artifact must be "
               "reached by recorded metadata observations",
        "reason": "an honest CLI record cannot expose it: the revision 4 rewrite only fired when "
                  "the two states differed, and the metadata operation that changed the state is "
                  "recorded in that case, so the rewrite always coincided with a real transition. "
                  "Reaching the defect needs a stored record whose artifact metadata no recorded "
                  "transition reaches",
        "unit_test": "permission_admission_tests::"
                     "a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition",
    },
}

UNIT_LEVEL = {
    "R5-B7-PREPUBLICATION-PERMISSION": [
        "permission_artifact_tests::"
        "an_in_place_permission_change_after_the_backup_is_refused_before_publication",
        "linux_integration::an_in_place_permission_mutation_after_the_backup_is_refused",
    ],
    "R5-B7-CREATION-TRANSITION": [
        "permission_admission_tests::"
        "a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition",
    ],
}


def build_driver():
    directory = pathlib.Path(tempfile.mkdtemp(prefix="r5-driver-"))
    binary = directory / "revision4-driver"
    completed = subprocess.run(
        ["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(DRIVER_SOURCE), "-o", str(binary)],
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise r2.Failure(f"driver compilation failed: {completed.stderr[-800:]}")
    return binary


def hooks_for(work, marker):
    """The supervisor-only pause sentinel, exported for every invocation.

    The hooks are removed from the traced command's environment and from the cache identity by
    `tracejit_core`, but the harness exports them for every run anyway so the experiment cannot
    depend on that sanitisation.
    """
    return {
        "TRACEJIT_TEST_RESTORE_PAUSE_PATH": str(work / "out.txt"),
        "TRACEJIT_TEST_RESTORE_PAUSE_MARKER": str(marker),
    }


def traced(binary, work, cache, argv, umask, extra_env=None):
    environment = r2.env_for(cache)
    environment.update(extra_env or {})
    completed = subprocess.run(
        [str(binary), "run", "--admission", "always", "--json", "--"] + list(argv),
        cwd=work,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=r2.set_umask(umask),
    )
    if not completed.stdout:
        raise r2.Failure(
            f"tracejit produced no report: exit {completed.returncode}: "
            f"{completed.stderr.decode('utf-8', 'replace')[-600:]}"
        )
    return json.loads(completed.stdout)


def start_paused(binary, work, cache, argv, umask, marker):
    """Starts a reusing run that blocks at the per-output restore pause."""
    environment = r2.env_for(cache)
    environment.update(hooks_for(work, marker))
    process = subprocess.Popen(
        [str(binary), "run", "--admission", "always", "--json", "--"] + list(argv),
        cwd=work,
        env=environment,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=r2.set_umask(umask),
    )
    paused = pathlib.Path(f"{marker}.paused")
    deadline = time.time() + 60
    while not paused.exists():
        if process.poll() is not None:
            _stdout, stderr = process.communicate()
            raise r2.Failure(
                f"the restore pause never fired (exit {process.returncode}): "
                f"{stderr.decode('utf-8', 'replace')[-600:]}"
            )
        if time.time() > deadline:
            process.kill()
            process.communicate()
            raise r2.Failure("the restore pause never fired within 60s")
        time.sleep(0.01)
    return process


def identity(path):
    status = path.stat()
    return [status.st_dev, status.st_ino]


def permission_trial(identifier, driver, binary, expect, trial, provenance):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"r5-{identifier}-{trial}-"))
    work = root / "work"
    cache = root / "cache"
    oracle_work = root / "oracle"
    marker = root / "restore-handshake"
    work.mkdir()
    cache.mkdir()
    oracle_work.mkdir()
    argv = [str(driver), "modify_out", "out.txt", "payload"]
    umask = 0o022

    # 1. Record the command over an existing writable 0644 destination, so the artifact carries
    #    0644 and the restore must replace that destination through its backup.
    recorded = work / "out.txt"
    recorded.write_bytes(b"stale\n")
    os.chmod(recorded, 0o644)
    cold = traced(binary, work, cache, argv, umask, hooks_for(work, marker))
    r2.check(cold.get("eligible_for_reuse") is True, f"the cold record is not reusable: {cold}")

    # 2. A different-but-admissible pre-state: same class and mode, different bytes.
    recorded.write_bytes(b"stale-one\n")
    os.chmod(recorded, 0o644)

    # 3. Start the reuse and stop it after the backups, before the destination rename.
    process = start_paused(binary, work, cache, argv, umask, marker)

    # 4. The in-place permission mutation: same inode, same name, same link count, mode 0600.
    #    The private backup is a hard link to this inode, so the change reaches it as well.
    inode = identity(recorded)
    os.chmod(recorded, 0o600)
    r2.check(identity(recorded) == inode, "the in-place chmod changed the inode")

    # 5. Let the restore continue.
    pathlib.Path(f"{marker}.resume").write_bytes(b"resume\n")
    stdout, stderr = process.communicate(timeout=180)
    if not stdout:
        raise r2.Failure(
            f"the reuse produced no report (exit {process.returncode}): "
            f"{stderr.decode('utf-8', 'replace')[-600:]}"
        )
    decision = json.loads(stdout)
    decision_obs = r2.observation(work, "out.txt")
    decision_obs["stdout"] = bytes(decision.get("stdout_bytes") or [])
    decision_obs["stderr"] = bytes(decision.get("stderr_bytes") or [])
    decision_obs["exit"] = decision.get("exit_code")
    survived = identity(recorded) == inode

    # 6. The oracle is a native run from exactly the mutated pre-state.
    oracle = oracle_work / "out.txt"
    oracle.write_bytes(b"stale-one\n")
    os.chmod(oracle, 0o644)
    os.chmod(oracle, 0o600)
    native = r2.run_native(oracle_work, argv, umask)
    oracle_obs = r2.observation(oracle_work, "out.txt")
    oracle_obs.update(native)

    matches = (
        decision_obs["stdout"] == oracle_obs["stdout"]
        and decision_obs["stderr"] == oracle_obs["stderr"]
        and decision_obs["exit"] == oracle_obs["exit"]
        and decision_obs["content_sha256"] == oracle_obs["content_sha256"]
        and decision_obs["present"] == oracle_obs["present"]
    )
    result = {
        "id": identifier,
        "trial": trial,
        "expectation": expect,
        "why": (
            "the restore is paused after the backups; the destination's permission state is "
            "changed in place, which changes the private backup too because they are one inode"
        ),
        "observer": "output",
        "cold": {
            "kind": cold.get("kind"),
            "decision": cold.get("cache_decision"),
            "classification": cold.get("classification"),
            "eligible_for_reuse": cold.get("eligible_for_reuse"),
        },
        "decision": {
            "kind": decision.get("kind"),
            "decision": decision.get("cache_decision"),
            "reason": decision.get("decision_reason"),
        },
        "decision_observation": r2.digest_observation(decision_obs),
        "oracle_observation": r2.digest_observation(oracle_obs),
        "content_equal": decision_obs["content_sha256"] == oracle_obs["content_sha256"],
        "mode_equal": decision_obs["mode"] == oracle_obs["mode"],
        "restored_mode": decision_obs["mode"],
        "fresh_mode": oracle_obs["mode"],
        "mutated_inode_survived": survived,
        "binary": provenance["binary"],
        "binary_sha256": provenance["binary_sha256"],
        "git_head": provenance["git_head"],
        "driver_sha256": provenance["driver_sha256"],
    }
    if expect == "divergence":
        r2.check(
            decision.get("kind") == "Reused",
            f"the reviewed binary did not serve the record: {decision.get('kind')!r} "
            f"({decision.get('cache_decision')!r})",
        )
        r2.check(matches, "the observation differs beyond permissions")
        r2.check(
            not survived,
            "the mutated inode survived, so no missing permission-state check is shown",
        )
        r2.check(
            (decision_obs["mode"], oracle_obs["mode"]) == ("0644", "0600"),
            f"modes {decision_obs['mode']}/{oracle_obs['mode']} do not match ('0644', '0600')",
        )
        result["result"] = "reproduced"
        result["defect"] = (
            "the destination's permission state changed after the plan validated it; the restore "
            "published the record's mode over the mutated inode"
        )
    else:
        r2.check(
            decision.get("kind") != "Reused",
            "the corrected binary still published over a destination whose permission state "
            "changed after the backup",
        )
        r2.check(matches, f"the delivered observation differs from the oracle: {result}")
        r2.check(
            decision_obs["mode"] == oracle_obs["mode"],
            f"the delivered mode {decision_obs['mode']} differs from the oracle "
            f"{oracle_obs['mode']}",
        )
        r2.check(
            survived,
            "the mutated inode did not survive the refused restore",
        )
        result["result"] = "sound"
    result["accepted"] = True
    result["workdir"] = str(root)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=["R5-B7-PREPUBLICATION-PERMISSION"])
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--binary", default=str(r2.TRACEJIT))
    parser.add_argument("--label", default="")
    parser.add_argument("--out", help="write machine-readable results to this path")
    arguments = parser.parse_args()

    binary = pathlib.Path(arguments.binary).resolve()
    unknown = set(arguments.case) - set(UNIT_LEVEL)
    if unknown:
        raise SystemExit(f"unknown cases: {sorted(unknown)}")

    driver = build_driver()
    provenance = {
        "label": arguments.label,
        "binary": str(binary),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "git_head": r2.git_head(r2.REPO),
        "git_status_clean": r2.git_status_clean(r2.REPO),
        "driver_source_sha256": hashlib.sha256(DRIVER_SOURCE.read_bytes()).hexdigest(),
        "driver_sha256": hashlib.sha256(driver.read_bytes()).hexdigest(),
        "compiler": subprocess.run(
            ["cc", "--version"], capture_output=True, text=True
        ).stdout.splitlines()[0],
        "kernel_release": os.uname().release,
        "python": sys.version.split()[0],
        "tmpdir": os.environ.get("TMPDIR", "/tmp"),
        "tmpdir_filesystem": r2.tmpdir_filesystem(),
        "expectation": arguments.expect,
    }

    results = []
    failures = []
    for identifier in arguments.case:
        if identifier in SKIPPED:
            results.append(
                {
                    "id": identifier,
                    "expectation": arguments.expect,
                    "result": "skipped",
                    "reason": SKIPPED[identifier]["reason"],
                    "unit_test": SKIPPED[identifier]["unit_test"],
                }
            )
            continue
        for trial in range(1, arguments.trials + 1):
            try:
                results.append(
                    permission_trial(identifier, driver, binary, arguments.expect, trial,
                                     provenance)
                )
            except (r2.Failure, AssertionError) as error:
                failures.append({"id": identifier, "trial": trial, "error": str(error)})
                results.append(
                    {
                        "id": identifier,
                        "trial": trial,
                        "expectation": arguments.expect,
                        "result": "failed",
                        "error": str(error),
                        "binary_sha256": provenance["binary_sha256"],
                        "git_head": provenance["git_head"],
                    }
                )

    summary = {
        "provenance": provenance,
        "skipped": SKIPPED,
        "unit_level": UNIT_LEVEL,
        "trials": results,
        "failures": failures,
        "counts": {
            "trials": len(results),
            "reproduced": sum(1 for r in results if r.get("result") == "reproduced"),
            "sound": sum(1 for r in results if r.get("result") == "sound"),
            "skipped": sum(1 for r in results if r.get("result") == "skipped"),
            "failed": sum(1 for r in results if r.get("result") == "failed"),
        },
    }
    text = json.dumps(summary, indent=2, sort_keys=True)
    print(text)
    if arguments.out:
        path = pathlib.Path(arguments.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + "\n")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
