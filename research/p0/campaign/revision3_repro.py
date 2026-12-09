#!/usr/bin/env python3
"""P0-F1 Revision 3 counterexamples and corrective acceptance.

The Revision 2 harness is reused unchanged (`revision2_repro.py`); this module adds the
mechanisms Revision 3 changed and runs them with the same two-phase protocol: attempt the defect
against the reviewed `ac9de00` binary with `--expect divergence`, then require sound delivery from
the corrected binary with `--expect sound`. Both phases always compare against a fresh native
execution built from the same mutated pre-state, and both preserve negative results.

Mechanisms that cannot be constructed on this unprivileged host are recorded explicitly instead of
being omitted:

* sticky-directory replacement of a foreign-owned entry needs an entry another user owns;
* bind mounts, id-mapped mounts and ambiguous mount ids need `CAP_SYS_ADMIN`;
* the capture-lifetime, completeness and publication-identity mechanisms are deterministic unit
  tests (the protocol approved deterministic inode recycling at unit level).

The `unit` entries name the test that pins each one, so the campaign record distinguishes "tested
at unit level" from "not tested".
"""
import argparse
import hashlib
import json
import os
import pathlib
import subprocess
import sys

import revision2_repro as r2


RECIPES = {
    # B1: a successful creation and a failed existing-file open are different executions.
    "R3-B1-READONLY": {
        "why": "recorded creation succeeded on an absent name; the program made the result "
               "read-only, so a repeat open of the produced destination fails with EACCES",
        "files": [],
        "argv": ["create_readonly", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {"remove": ["out.txt"],
                     "create": [r2.file_spec("out.txt", "payload", 0o444)]},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": True,
        "expected": ("0444", "0444"),
    },
    # B1: a produced special bit is not equivalent to a repeat truncation. No output divergence
    # is constructible on this host (the program's own final `chmod` restores the bit either way),
    # so this records the observable outcome and the admission difference: the reviewed binary
    # stores the creation record (`cold_eligible` true), Revision 3 refuses it at capture.
    "R3-B1-SPECIAL": {
        "why": "the created output carries a set-user-ID bit; an unprivileged truncation clears "
               "it, so the produced destination is not equivalent to a repeat creation",
        "files": [],
        "argv": ["create_setuid", "out.txt", "payload"],
        "umask": 0o022,
        "mutation": {},
        "output": "out.txt",
        "observer": "output",
        "must_refuse": False,
        "expected": ("4644", "4644"),
    },
}

# Mechanisms whose construction needs privileges this host does not have.
SKIPPED = {
    "R3-B3-STICKY": {
        "why": "sticky-directory replacement authorized by the actual destination owner requires "
               "a destination entry owned by another user",
        "reason": "constructing a foreign-owned entry needs chown/CAP_CHOWN",
        "unit_test": "permission::tests::sticky_authorization_uses_the_actual_entry_owner",
    },
    "R3-B4-MOUNT": {
        "why": "ambiguous, bind and id-mapped mounts must be refused rather than approximated",
        "reason": "creating a second mount of one superblock needs CAP_SYS_ADMIN; EPERM/mount "
                  "skips are accepted by the review",
        "unit_test": "permission::tests::the_live_filesystem_identity_is_a_supported_writable_mount",
    },
}

# Mechanisms pinned by deterministic unit tests, with the test that pins them.
UNIT_LEVEL = {
    "R3-B2-INITIAL-UMASK": [
        "permission_admission_tests::"
        "dropping_the_initial_umask_observation_with_its_entry_and_guard_is_detected",
    ],
    "R3-B2-CREDENTIAL-DOMAIN": [
        "permission_admission_tests::"
        "dropping_the_credential_domain_observation_with_its_entry_and_guard_is_detected",
    ],
    "R3-B2-CREATION": [
        "permission_admission_tests::"
        "dropping_the_creation_observation_with_its_entry_and_guard_is_detected",
        "permission_admission_tests::a_lifetime_that_contradicts_the_effect_stream_is_detected",
        "permission::tests::a_metadata_change_is_its_own_operation_class",
    ],
    "R3-B5-LIFETIME": [
        "lifetime_table_tests::an_already_associated_path_is_revalidated_against_its_inode",
        "lifetime_table_tests::a_retired_inode_number_is_refused_for_every_name",
        "lifetime_table_tests::a_created_lifetime_is_bound_to_the_descriptor_identity",
    ],
    "R3-B7-PUBLICATION": [
        "permission_artifact_tests::publication_identity_is_checked_against_the_transaction",
    ],
    "R3-B7-METADATA-OUTCOME": [
        "permission_admission_tests::a_metadata_outcome_that_is_not_a_captured_success_is_refused",
        "permission::tests::a_metadata_operation_without_a_captured_success_is_refused",
    ],
    "R3-B1-ACCESS": [
        "permission::tests::a_creation_destination_that_the_recorded_access_cannot_open_is_refused",
        "linux_integration::a_created_output_the_recorded_open_could_not_write_is_not_reused",
    ],
}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", nargs="*", default=sorted(RECIPES))
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--expect", choices=("divergence", "sound"), default="divergence")
    parser.add_argument("--binary", default=str(r2.TRACEJIT))
    parser.add_argument("--label", default="")
    parser.add_argument("--out", help="write machine-readable results to this path")
    arguments = parser.parse_args()

    binary = pathlib.Path(arguments.binary).resolve()
    unknown = set(arguments.case) - set(RECIPES)
    if unknown:
        raise SystemExit(f"unknown cases: {sorted(unknown)}")

    driver = r2.build_driver()
    provenance = {
        "label": arguments.label,
        "binary": str(binary),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "git_head": r2.git_head(r2.REPO),
        "git_status_clean": r2.git_status_clean(r2.REPO),
        "driver_source_sha256": hashlib.sha256(r2.DRIVER_SOURCE.read_bytes()).hexdigest(),
        "driver_binary_sha256": hashlib.sha256(driver.read_bytes()).hexdigest(),
        # `run_trial` records the driver it was built from under this key.
        "driver_sha256": hashlib.sha256(driver.read_bytes()).hexdigest(),
        "compiler": subprocess.run(["cc", "--version"], capture_output=True, text=True)
                             .stdout.splitlines()[0],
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
