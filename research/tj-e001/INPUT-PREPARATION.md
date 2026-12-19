# TJ-E001 input materialisation preparation (revision 1.3.27, 2026-12-15)

Status: **PREPARATION ONLY. NOT HOST QUALIFIED. NO WORKLOAD EXECUTED.** All preparation was
outside the study tree in `/tmp`; no committed manifest, expected hash or artifact was edited. The
machine-readable digest record is `INPUT-PREPARATION-RECORD.json`.

This record does not qualify the eventual execution host. Preparation done here does not substitute
for input materialisation and preflight on the approved host. The study state remains
`BLOCKED_ON_HOST_QUALIFICATION`.

## 1. Commands run (preparation only, zero spend, no retrieval)

1. `python3 corpus/prepare.py build-derived --build-dir /tmp/tj-e001-derived-build --out
   /tmp/tj-e001-derived-candidate.json` — exit 0; 6 derived fixtures built, candidate manifest
   written outside the study tree.
2. `TJ_E001_DERIVED_BUILD=/tmp/tj-e001-derived-build python3 corpus/prepare.py author --root
   /tmp/tj-e001-input-root --out /tmp/tj-e001-candidate-manifest.json` — exit 1; 67 generated and
   7 derived configurations materialised, then stopped at the missing pinned artifact
   `/tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz` (`FileNotFoundError`). No candidate manifest was
   written and no committed manifest was touched.
3. `python3 corpus/prepare.py preflight --root /tmp/tj-e001-input-root --derived-build
   /tmp/tj-e001-derived-build` — exit 1; 2,767 discrepancies, all reported honestly below. The
   preflight is read-only and regenerated nothing.
4. `python3 corpus/validate.py preflight` — exit 0; `validation passed: 200 command mappings`
   (static mapping validation only; no command was executed).

## 2. Digests recorded

Committed manifests (unchanged):

| Artifact | SHA-256 |
| --- | --- |
| `corpus/input-manifest.json` | `f2ef98b0d16548084408b79e5fe185d50f967bdadac981cd318b579ceef47ba7` |
| `corpus/derived-manifest.json` | `92fedf31b2d9c611da4d78a4083803d5c71a9e103fdb2b9067a7f82bd827262e` |
| `corpus/pinned-artifacts.json` | `3533b62867da147d2f803b40eeeaa4a61d665d28e87ebdc4530f27c0eee25f71` |

Materialised preparation:

| Quantity | SHA-256 / result |
| --- | --- |
| Candidate derived manifest `/tmp/tj-e001-derived-candidate.json` | `8b02e0416cde6d035d7b3248f43f580714f334ea716901404b908305c534e8e1` |
| Content digest aggregate of the 74 materialised configurations | `d5c6cffb61c52344d54998e7310d9f19bf3436639cc0a95d89956e28ce17e02a` |
| `app` | `36998ea20e433b7cd7d931c664710d0a0efa6e029c5d90e9ed00e9577c19bc74` |
| `libutil.a` | `42cb3e497bd33c1d8012c7a1424b7e1cc63e1fa321b6f43508f4077836c6ec67` |
| `libutil.so` | `0f7281afd5a65cfd964bb13ce631648cfac41ddcac2ee6934e67a51dbbd76886` |
| `main.o` | `cfd352f68e9375c7d0c4f693e31395b66aae3bc219dfb769d321dd9d43cc16aa` |
| `util-pic.o` | `a7108f2ed27ba26783d383b5022445a5c238452bd1ba783fd20c09e71fcd40fe` |
| `util.o` | `a7108f2ed27ba26783d383b5022445a5c238452bd1ba783fd20c09e71fcd40fe` |
| Pinned zlib 1.3.1 expected | `9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23` (artifact absent) |

All six derived candidate digests equal the committed `corpus/derived-manifest.json` values. The
candidate manifest file hash differs from the committed manifest because its recorded owner `uid`
is this host's `58736151`, while the committed host owner is `263745097` (`gid` matches `1001`).
The manifest was not copied over the committed one.

## 3. Verification result

* **74 of 74** materialised configurations (67 generated + 7 derived) have kind, bytes, SHA-256,
  mode, modification time and symlink target exactly equal to `corpus/input-manifest.json`.
* **0 content mismatches**. The only per-entry difference is ownership `uid`
  `58736151` vs `263745097`; this is host metadata, not content.
* **2 pinned configurations not materialised**: the archive layout (1 entry) and the flat source
  tree (289 entries), 290 entries in total. The pinned artifact
  `/tmp/tj-e001-artifacts/zlib-1.3.1.tar.gz` is absent and was not downloaded or created.
* Preflight discrepancies: **2,767** = 2,758 entry owner mismatches + 6 derived fixture owner
  mismatches + 1 missing pinned artifact + 1 missing pinned configuration root + 1 missing pinned
  archive file. Preflight exited non-zero, as required.
* Static command-to-fixture mapping validation passed for all 200 specifications. This is static
  mapping validation only and makes no claim about command semantics or execution success.

## 4. What remains host-dependent

* Materialise the pinned zlib 1.3.1 archive (verified by SHA-256) and its two layouts on the
  qualified host.
* Rebuild or copy the six derived fixtures with the qualified host's registered ownership and
  metadata, and retain `build-log.json` in the build directory.
* Run read-only `corpus/prepare.py preflight --root <dir> --derived-build <dir>` on the qualified
  host and stop on any discrepancy. Never regenerate an expected hash.

No workload, benchmark or registered experimental invocation was executed. No network retrieval
was made. The materialised tree is temporary preparation outside the study tree and is not a
qualified input root.
