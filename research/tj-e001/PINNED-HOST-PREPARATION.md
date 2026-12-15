# TJ-E001 host qualification and pin preparation evidence (revision 1.3.27)

Status: **BLOCKED_ON_HOST_QUALIFICATION. NOT APPROVED. NOT QUALIFIED.** No economic
workload was executed. The host pin is `UNPINNED` and remains the only open finding. A
cloud-container class is not the registered host pin and is not substituted.

The specification of the host pin and of the reviewer key, the check for each, and the plain
statement that neither can be set at zero cost here, are registered in `PROTOCOL.md` §16 and in
`protocol.json` -> `pins`. The values in `corpus/approved-environment.json` and
`corpus/reviewer-key.json` stay `UNPINNED`. A pin this host cannot satisfy would be a false
approval, and every execution path refuses without it.

Host qualification needs more than a machine identity: it needs a tested binary built from pinned
base `ed18578`, two complete `contract_builds` entries naming audited allocator and compiler
runtime files, Landlock support installed, and the pinned zlib artifact and materialised inputs
verified on that host. This host has none of the audited runtime builds or Landlock support, and
the pinned artifact is absent. Those gaps are host-dependent and are not fixed by recording a host
fingerprint.

## Approved environment pin

`corpus/approved-environment.json` is `UNPINNED`. No tested binary digest is registered.
`harness/experiment.py::load_approved_environment` therefore raises before any trial starts.

The collected pin must freeze every field in `harness/environment.py::REQUIRED_FIELDS`:

- kernel, machine, CPU model and count;
- filesystem of the binary's containing mount and of `TMPDIR`;
- Python version, compiler path and the tool versions of `gcc`, `ar`, `ld`, `make`, `python3`,
  `tar`, `gzip`, `xz`, `jq` and `node`;
- the effective `PATH`;
- the SHA-256 of the tested TraceJIT binary.

The approved pin must also contain a `contract_builds` object with one entry for each controlled
contract:

```json
{
  "allocator-entropy-v1": {
    "build_id": "<audited build identity>",
    "executable_path": "/absolute/path/to/the/audited/runtime",
    "executable_sha256": "<64 lowercase hex characters>",
    "runtime_path": "/absolute/path/to/the/audited/runtime/object",
    "runtime_sha256": "<64 lowercase hex characters>"
  },
  "compiler-runtime-v1": {
    "build_id": "<audited build identity>",
    "executable_path": "/absolute/path/to/the/audited/compiler",
    "executable_sha256": "<64 lowercase hex characters>",
    "runtime_path": "/absolute/path/to/the/audited/runtime",
    "runtime_sha256": "<64 lowercase hex characters>"
  }
}
```

The identity is accepted only when both named files exist, their actual SHA-256 values equal the
registered values, and the tested binary SHA-256 in the pin equals the collected binary SHA-256.
A nonempty `build_id` string alone is not a build binding. A controlled contract without a
complete, matching `contract_builds` entry is refused before any trial.

A pin missing any field is rejected. A collected pin that differs from the approved pin by any
field is rejected field by field.

## Input preparation recorded here (host-dependent part remains open)

Revision 1.3.27 records preparation in `INPUT-PREPARATION.md` and
`INPUT-PREPARATION-RECORD.json`:

- `corpus/prepare.py build-derived` built all six derived fixtures outside the study tree; all
  six SHA-256 values equal the committed `corpus/derived-manifest.json`.
- 67 generated and 7 derived configurations were materialised; all 74 content digests match the
  committed `corpus/input-manifest.json`. The only metadata difference on this host is ownership
  `uid` `58736151` vs `263745097`.
- The pinned zlib 1.3.1 archive is absent. Its two configurations (290 entries) were not
  materialised and were not downloaded or created.
- Read-only preflight exited non-zero with 2,767 discrepancies: 2,758 entry owner mismatches,
  6 derived fixture owner mismatches, 1 missing pinned artifact, 1 missing pinned configuration
  root and 1 missing pinned archive file. No manifest or hash was regenerated.
- Static command-to-fixture validation passed for 200 mappings (static mapping only).

These are preparation results only. They do not qualify any host. The revision 1.3.2 passing
preflight remains revision-scoped historical evidence for a different host user.

## Preparation sequence on the qualified host

1. Place the pinned artifact `zlib-1.3.1.tar.gz` with SHA-256
   `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` in a
   clean artifact directory outside the study tree. No download was made here.
2. Run `corpus/prepare.py author` into a clean isolated root outside the study tree. The candidate
   manifest is for comparison only. Do not commit it after the freeze and do not regenerate
   expected hashes to fit the bytes.
3. Run `corpus/prepare.py build-derived` with an explicit output path outside the committed study
   tree, for example `--out /tmp/tj-e001-derived-r135/derived-manifest.json`. The output must not
   replace `corpus/derived-manifest.json` or `corpus/pinned-artifacts.json`. Reproduce those two
   committed files and compare the candidate with them. Retain `build-log.json`.
4. Run `corpus/prepare.py preflight --root <root> --derived-build <derived>`. It compares the
   materialised root with the committed manifests and never rewrites them. Stop on any
   discrepancy.
5. Build the tested binary from pinned base `ed18578`, collect the host pin, record both
   `contract_builds` entries with their actual executable and runtime SHA-256 values, confirm
   Landlock support, and write the approved pin with status `APPROVED`. Record the tested binary
   SHA-256.
6. The independent reviewer pins the Ed25519 public key in `corpus/reviewer-key.json` with status
   `APPROVED`, following `REVIEWER-KEY-REGISTRATION.md`. The operator does not generate or hold a
   key.
7. Only then request a clearance grant. The registered pilot scope is `N = 5` only unless
   amendment A-17 is separately reviewed and adopted.

No step above authorises execution. The pilot remains 0 of 200.

## How the host pin is checked

1. `harness/environment.py::collect(binary)` measures the host and returns the pin and its
   fingerprint.
2. `harness/experiment.py::verify_environment` compares every required field and every identity
   field with the approved pin and refuses on the first difference.
3. `harness/experiment.py::require_identity_evidence` recomputes the runtime identity digest and
   the host fingerprint from the recorded fields.
4. `harness/experiment.py::_require_contract_pins` re-hashes every named executable and runtime
   file and refuses a missing file, a digest mismatch, or a `build_id` equal to the tested binary.
5. `harness/verifier.py::authenticate_run_bundle` requires status `APPROVED`, re-derives the
   fingerprint from the run header, re-checks the identity fields, the `PATH`, the host
   fingerprint and the binary digest, and requires the header to name the reviewed commit and
   tree.
6. `harness/verifier.py::_verify_contract_reference` requires every controlled-contract
   transition to carry the approved engine digest, the approved runtime identity and the approved
   `PATH`.

## Reviewer key, and how a reviewer verifies it

`corpus/reviewer-key.json` must reach status `APPROVED` with `algorithm` `ed25519`, a `key_id`,
and a `public_key` of 64 lowercase hex characters. The reviewer-owned procedure is in
`REVIEWER-KEY-REGISTRATION.md`; the operator must not generate or hold a key.

1. The reviewer generates the key pair offline. The secret key never enters this repository, this
   host or the execution environment.
2. The reviewer records the status, key id and public key.
   `harness/grant.py::load_verification_key` refuses any other status, any other algorithm and any
   key that is not 64 lowercase hex characters.
3. `harness/grant.py::_load` requires the grant `key_id` to equal the pinned `key_id` and verifies
   the detached Ed25519 signature over the canonical payload with the pinned public key. It also
   re-checks the study, record revision `1.3.27`, scope, workload order, repetition order,
   schedule digest, trial count and every frozen artifact digest.
4. `harness/signature.py` rejects small-order keys and points and passes the RFC 8032 vectors. A
   second reviewer reproduces steps 2 and 3 from the pinned files.

The host pin cannot be set at zero cost here and is host-dependent. The reviewer key belongs to
the independent reviewer; an operator who pinned one would approve their own study.
