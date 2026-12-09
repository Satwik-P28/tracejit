# TJ-E001 pinned-host preparation evidence (revision 1.3.2)

Status: **NOT APPROVED AND NOT MATERIALISED ON THIS HOST.** No economic
workload was executed. This note records what the approved pin requires and
what could and could not be checked here.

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
- the SHA-256 of the tested TraceJIT binary.

A pin missing any field is rejected. A collected pin that differs from the
approved pin by any field is rejected field by field.

## Input and rebuild evidence

The committed record from the 1.3.2 repair run reports a passing preflight:

- 76 generated configurations;
- 3,048 filesystem entries;
- six derived files with matching hashes, sizes, metadata, toolchain
  fingerprint and retained `build-log.json`.

That evidence cannot be re-created in the current session. The materialised
root `/tmp/tj-e001-inputs-v131`, the derived build `/tmp/tj-e001-derived-v132`
and the pinned artifact `/tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz` do not
survive in this environment. A fresh attempt reports:

```
MISMATCH pinned artifact is missing: /tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz
MISMATCH input root does not exist: /tmp/tj-e001-inputs-v131
preflight failed: 3 discrepancies
```

This is missing material, not a code defect. It must not be read as a pass.

## Preparation sequence on the approved host

1. Place the pinned artifact `zlib-1.3.1.tar.gz` with SHA-256
   `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` in a
   clean artifact directory outside the study tree.
2. Run `corpus/prepare.py author` into a clean isolated root. Do not commit
   generated inputs.
3. Run `corpus/prepare.py build-derived` on the same host and retain
   `build-log.json`.
4. Run `corpus/prepare.py preflight --root <root> --derived-build <derived>`.
   Stop on any discrepancy. Never regenerate expected hashes to fit the bytes.
5. Build the tested binary, collect the host pin and write the approved pin with
   status `APPROVED`. Record the binary SHA-256.
6. Only then request a clearance grant.

No step above authorises execution. The pilot remains 0 of 200.
