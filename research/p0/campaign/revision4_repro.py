#!/usr/bin/env python3
"""P0-F1 Revision 4 counterexamples and corrective acceptance.

The Revision 2/3 harnesses are reused unchanged (`revision2_repro.py`); this module adds the
mechanisms Revision 4 changed and runs them with the same two-phase protocol: attempt the defect
against the reviewed `0e4281b` binary with `--expect divergence`, then require sound delivery from
the corrected binary with `--expect sound`.

Two mechanisms are constructible end to end on this unprivileged host:

* `R4-B5-RETIRED-CREATE` — a command that removes its destination and recreates it, which is the
  compiler pattern. The record-level consequence is an eligibility differential: the reviewed
  binary admits the record, the corrected binary refuses it at capture because the recreated file
  reports the removed inode's identity.
* `R4-B7-PREPUBLICATION` — a real reuse whose restore is paused after the backups and before the
  destination rename (`TRACEJIT_TEST_RESTORE_PAUSE_PATH`/`_MARKER`). While it is paused another
  writer replaces the destination with a foreign inode. The reviewed binary renames over that
  inode (the destination becomes the staged inode with the recorded mode); the corrected binary
  refuses inside the transaction, so the foreign inode survives and the re-executed command
  truncates it in place — which is exactly what the native oracle does from the same pre-state.

The remaining three are refusal logic that a record can only reach through a forged record, so they
are pinned by deterministic unit tests (named in `UNIT_LEVEL`) and the construction attempt is
recorded in `SKIPPED` rather than omitted:

* `R4-B2-SEMANTIC` — an ordinary effect that still admits several operation classes;
* `R4-B7-METADATA-STATE` — a successful metadata request whose observed post-operation mode differs
  from the requested mode (a cleared set-GID bit needs a group the process cannot join without
  privilege);
* `R4-B4-IDMAP` — an id-mapped mount (an idmap namespace that differs from the filesystem's user
  namespace cannot be created without `CAP_SYS_ADMIN`; nested user namespaces are refused here).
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


RECIPES = {
    # B5: the destination is removed and recreated in the same execution. The reviewed binary
    # records the creation against the identity the execution itself retired; the corrected binary
    # refuses the identity as ambiguous (design `R-INODE-RECYCLE`, obligation O36).
    "R4-B5-RETIRED-CREATE": {
        "why": "the execution unlinks its destination and recreates it, and ext4 hands the freed "
               "inode number to the new file",
        "files": [],
        "before_each": [r2.file_spec("out.txt", "stale\n", 0o600)],
        "argv": ["replace_out", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "eligibility",
        "must_refuse": True,
        "expected": None,
    },
}

SKIPPED = {
    "R4-B2-SEMANTIC": {
        "why": "an ordinary effect that admits several operation classes must be refused; reaching "
               "it needs a record whose effect stream and permission observations disagree",
        "reason": "the public CLI never emits an inconsistent record; the disagreement has to be "
                  "forged in the stored record",
        "unit_test": "permission::tests::a_captured_semantic_narrows_every_anchor_to_one_class",
    },
    "R4-B7-METADATA-STATE": {
        "why": "a successful chmod/chown can leave a mode different from the requested one (a "
               "cleared set-GID bit), so the artifact must be compared with the observed "
               "post-operation state",
        "reason": "clearing set-GID needs the file's group to become one the process is not in, "
                  "which needs CAP_CHOWN on this host",
        "unit_test": "permission_admission_tests::"
                     "a_metadata_artifact_must_match_the_observed_post_operation_state",
    },
    "R4-B4-IDMAP": {
        "why": "an id-mapped mount must be detected through statmount's uidmap/gidmap mask, not "
               "through the unverified mountinfo token",
        "reason": "an id-mapped mount needs an idmap user namespace different from the filesystem's "
                  "user namespace; nested user namespaces are EPERM here and mount_setattr with an "
                  "idmap is EINVAL (recorded in the Revision 4 evidence)",
        "unit_test": "permission::tests::a_mount_without_a_verified_absence_of_an_id_mapping_is_"
                     "refused",
    },
}

UNIT_LEVEL = {
    "R4-B2-SEMANTIC": [
        "permission::tests::a_captured_semantic_narrows_every_anchor_to_one_class",
        "permission::tests::an_unrecorded_semantic_leaves_an_indistinguishable_anchor",
        "permission::tests::a_captured_creation_admits_only_a_created_lifetime",
        "permission_admission_tests::an_unrecorded_semantic_is_refused_as_indistinguishable",
        "permission_admission_tests::an_operation_that_contradicts_the_captured_semantic_is_refused",
    ],
    "R4-B5-RETIRED-CREATE": [
        "lifetime_table_tests::a_retired_inode_is_refused_on_already_associated_and_created_paths",
        "linux_integration::"
        "a_delete_then_recreate_that_recycles_the_inode_number_is_refused",
    ],
    "R4-B7-PREPUBLICATION": [
        "tests::a_destination_replaced_after_the_backup_is_refused_before_publication",
    ],
    "R4-B7-METADATA-STATE": [
        "permission_admission_tests::"
        "a_metadata_artifact_must_match_the_observed_post_operation_state",
    ],
    "R4-B4-IDMAP": [
        "permission::tests::a_mount_without_a_verified_absence_of_an_id_mapping_is_refused",
        "permission::tests::the_live_filesystem_identity_is_a_supported_writable_mount",
    ],
}


def build_driver():
    directory = pathlib.Path(tempfile.mkdtemp(prefix="r4-driver-"))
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
    """The sentinel environment every invocation of the prepublication trial shares.

    The hooks are supervisor-only: `tracejit_core` removes them from the traced command's
    environment and from the cache identity, but the harness exports them for *every* run anyway so
    that the experiment cannot depend on that sanitisation (the same discipline the
    `hard_kill_mid_restore_recovers_the_workspace_and_a_later_hit` integration test follows).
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
            stdout, stderr = process.communicate()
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


def prepublication_trial(identifier, recipe, driver, binary, expect, trial, provenance):
    root = pathlib.Path(tempfile.mkdtemp(prefix=f"r4-{identifier}-{trial}-"))
    work = root / "work"
    cache = root / "cache"
    oracle_work = root / "oracle"
    marker = root / "restore-handshake"
    work.mkdir()
    cache.mkdir()
    oracle_work.mkdir()
    argv = [str(driver), "modify_out", "out.txt", "payload"]
    umask = 0o022

    # 1. Record the command over an existing writable destination (mode 0644, so the record's
    #    artifact carries 0644 and a restore publishes 0644).
    recorded = work / "out.txt"
    recorded.write_bytes(b"stale\n")
    os.chmod(recorded, 0o644)
    cold = traced(binary, work, cache, argv, umask, hooks_for(work, marker))

    # 2. A different-but-admissible pre-state: same class and mode (the destination mode is part of
    #    this artifact's guard), different bytes, so the restore really has to replace the
    #    destination through its backup.
    recorded.write_bytes(b"stale-one\n")
    os.chmod(recorded, 0o644)

    # 3. Start the reuse and stop it after the backups, before the destination rename.
    process = start_paused(binary, work, cache, argv, umask, marker)

    # 4. Another writer replaces the destination while the transaction is paused: a different
    #    inode, mode 0600. Publishing now would destroy an inode the transaction never backed up,
    #    and rolling back would install the older state over this writer's file.
    recorded.unlink()
    recorded.write_bytes(b"foreign\n")
    os.chmod(recorded, 0o600)
    foreign = identity(recorded)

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
    survived = identity(recorded) == foreign

    # 6. The oracle is a native run from exactly that pre-state.
    oracle = oracle_work / "out.txt"
    oracle.write_bytes(b"foreign\n")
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
        "why": recipe["why"],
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
        "foreign_inode_survived": survived,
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
            "the foreign inode was not replaced, so no missing prepublication check is shown",
        )
        r2.check(
            (decision_obs["mode"], oracle_obs["mode"]) == ("0644", "0600"),
            f"modes {decision_obs['mode']}/{oracle_obs['mode']} do not match ('0644', '0600')",
        )
        result["result"] = "reproduced"
        result["defect"] = (
            "the destination was renamed over after the backup; the foreign inode was destroyed "
            "and the published mode is the record's, not the pre-state's"
        )
    else:
        r2.check(
            decision.get("kind") != "Reused",
            "the corrected binary still published over a destination replaced after the backup",
        )
        r2.check(matches, f"the delivered observation differs from the oracle: {result}")
        r2.check(
            decision_obs["mode"] == oracle_obs["mode"],
            f"the delivered mode {decision_obs['mode']} differs from the oracle "
            f"{oracle_obs['mode']}",
        )
        r2.check(
            survived,
            "the foreign inode did not survive the refused restore, so a writer's file was still "
            "destroyed",
        )
        result["result"] = "sound"
    result["accepted"] = True
    result["workdir"] = str(root)
    return result


def main():
    parser = argparse.ArgumentParser()
    cases = sorted(list(RECIPES) + ["R4-B7-PREPUBLICATION"])
    parser.add_argument("--case", nargs="*", default=cases)
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--binary", default=str(r2.TRACEJIT))
    parser.add_argument("--label", default="")
    parser.add_argument("--out", help="write machine-readable results to this path")
    arguments = parser.parse_args()

    binary = pathlib.Path(arguments.binary).resolve()
    known = set(cases)
    unknown = set(arguments.case) - known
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
        for trial in range(1, arguments.trials + 1):
            try:
                if identifier == "R4-B7-PREPUBLICATION":
                    results.append(
                        prepublication_trial(
                            identifier, {"why": "see the module docstring"}, driver, binary,
                            arguments.expect, trial, provenance,
                        )
                    )
                else:
                    results.append(
                        r2.run_trial(identifier, RECIPES[identifier], driver, binary,
                                     arguments.expect, trial, provenance)
                    )
            except r2.Skip as skip:
                results.append(
                    {
                        "id": identifier,
                        "trial": trial,
                        "expectation": arguments.expect,
                        "result": "skipped",
                        "reason": str(skip),
                    }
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
        "recipes": RECIPES,
        "skipped": SKIPPED,
        "unit_level": UNIT_LEVEL,
        "trials": results,
        "failures": failures,
        "counts": {
            "trials": len(results),
            "reproduced": sum(1 for r in results if r.get("result") == "reproduced"),
            "negative": sum(1 for r in results if r.get("result") == "negative"),
            "sound": sum(1 for r in results if r.get("result") == "sound"),
            "positive_controls": sum(
                1 for r in results if r.get("result") == "positive-control"
            ),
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
