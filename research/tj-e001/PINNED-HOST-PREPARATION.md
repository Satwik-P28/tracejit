# TJ-E001 pinned-host preparation evidence (revision 1.3.26)

Status: **NOT APPROVED AND NOT MATERIALISED ON THIS HOST.** No economic
workload was executed. This note records what the approved pin requires and
what could and could not be checked here.

The specification of the host pin and of the reviewer key, the check for each,
and the plain statement that neither can be set at zero cost here, are
registered in `PROTOCOL.md` §16 and in `protocol.json` -> `pins`. The values in
`corpus/approved-environment.json` and `corpus/reviewer-key.json` stay
`UNPINNED`. That is the intended state: a pin this host cannot satisfy would be
a false approval, and every execution path refuses without it.

## Approved environment pin

`corpus/approved-environment.json` is `UNPINNED`. No tested binary digest is
registered. `harness/experiment.py::load_approved_environment` therefore raises
before any trial starts.

The collected pin must freeze every field in
`harness/environment.py::REQUIRED_FIELDS`:

- kernel, machine, CPU model and count;
- filesystem of the binary's containing mount and of `TMPDIR`;
- Python version, compiler path and the tool versions of `gcc`, `ar`, `ld`,
  `make`, `python3`, `tar`, `gzip`, `xz`, `jq` and `node`;
- the effective `PATH`;
- the SHA-256 of the tested TraceJIT binary.

The approved pin must also contain a `contract_builds` object with one entry
for each controlled contract:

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

The identity is accepted only when both named files exist, their actual
SHA-256 values equal the registered values, and the tested binary SHA-256 in
the pin equals the collected binary SHA-256. A nonempty `build_id` string alone
is not a build binding. A controlled contract without a complete, matching
`contract_builds` entry is refused before any trial.

A pin missing any field is rejected. A collected pin that differs from the
approved pin by any field is rejected field by field.

## Input and rebuild evidence

The revision 1.3.2 repair run retained a passing preflight record for:

- 76 generated configurations;
- 3,048 filesystem entries;
- six derived files with matching hashes, sizes, metadata, toolchain
  fingerprint and retained `build-log.json`.

That evidence is revision-scoped and cannot be re-created in the current
session. The materialised root `/tmp/tj-e001-inputs-v131`, the derived build
`/tmp/tj-e001-derived-v132` and the pinned artifact
`/tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz` do not survive in this environment.
A fresh attempt reports:

```
MISMATCH pinned artifact is missing: /tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz
MISMATCH input root does not exist: /tmp/tj-e001-inputs-v131
preflight failed: 3 discrepancies
```

This is missing material. It does not by itself prove the preflight code is
correct, and it must not be read as a pass.

## Preparation sequence on the approved host

1. Place the pinned artifact `zlib-1.3.1.tar.gz` with SHA-256
   `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` in a
   clean artifact directory outside the study tree.
2. Run `corpus/prepare.py author` into a clean isolated root outside the study
   tree. The candidate manifest is for comparison only. Do not commit it after
   the freeze and do not regenerate expected hashes to fit the bytes.
3. Run `corpus/prepare.py build-derived` with an explicit output path outside
   the committed study tree, for example
   `--out /tmp/tj-e001-derived-r134/derived-manifest.json`. The output must not
   replace `corpus/derived-manifest.json` or `corpus/pinned-artifacts.json`.
   Reproduce those two committed files and compare the candidate with them.
   Retain `build-log.json`.
4. Run `corpus/prepare.py preflight --root <root> --derived-build <derived>`.
   It compares the materialised root with the committed manifests and never
   rewrites them. Stop on any discrepancy.
5. Build the tested binary, collect the host pin, record both
   `contract_builds` entries with their actual executable and runtime SHA-256
   values, and write the approved pin with status `APPROVED`. Record the tested
   binary SHA-256.
6. Pin the reviewer Ed25519 public key in `corpus/reviewer-key.json` with status
   `APPROVED`.
7. Only then request a clearance grant.

No step above authorises execution. The pilot remains 0 of 200.

## How the host pin is checked

1. `harness/environment.py::collect(binary)` measures the host and returns the
   pin and its fingerprint.
2. `harness/experiment.py::verify_environment` compares every required field
   and every identity field with the approved pin and refuses on the first
   difference.
3. `harness/experiment.py::require_identity_evidence` recomputes the runtime
   identity digest and the host fingerprint from the recorded fields.
4. `harness/experiment.py::_require_contract_pins` re-hashes every named
   executable and runtime file and refuses a missing file, a digest mismatch,
   or a `build_id` equal to the tested binary.
5. `harness/verifier.py::authenticate_run_bundle` requires status `APPROVED`,
   re-derives the fingerprint from the run header, re-checks the identity
   fields, the `PATH`, the host fingerprint and the binary digest, and
   requires the header to name the reviewed commit and tree.
6. `harness/verifier.py::_verify_contract_reference` requires every
   controlled-contract transition to carry the approved engine digest, the
   approved runtime identity and the approved `PATH`.

## Reviewer key, and how a reviewer verifies it

`corpus/reviewer-key.json` must reach status `APPROVED` with `algorithm`
`ed25519`, a `key_id`, and a `public_key` of 64 lowercase hex characters.

1. The reviewer generates the key pair offline. The secret key never enters
   this repository, this host or the execution environment.
2. The reviewer records the status, key id and public key.
   `harness/grant.py::load_verification_key` refuses any other status, any
   other algorithm and any key that is not 64 lowercase hex characters.
3. `harness/grant.py::_load` requires the grant `key_id` to equal the pinned
   `key_id` and verifies the detached Ed25519 signature over the canonical
   payload with the pinned public key. It also re-checks the study, record
   revision `1.3.4`, scope, workload order, repetition order, schedule digest,
   trial count and every frozen artifact digest.
4. `harness/signature.py` rejects small-order keys and points and passes the
   RFC 8032 vectors. A second reviewer reproduces steps 2 and 3 from the
   pinned files.

Neither pin can be set at zero cost here. The host needs a tested binary built
from the pinned base `ed18578` and two audited `contract_builds` entries that
this host does not have. The reviewer key belongs to the independent reviewer,
and an operator who pinned one would be approving their own study.
