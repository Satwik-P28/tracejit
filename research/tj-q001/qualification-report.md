# TJ-Q001: post-merge correctness qualification report

| | |
| --- | --- |
| Branch | `research/tj-q001-post-merge-qualification` |
| Pinned base | `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994` |
| Head | the commit that adds this report on that branch (named in the hand-off message; tree is that commit's tree) |
| Qualified binary | `target/tj-q001-src/target/release/tracejit`, SHA-256 `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`, 9,224,176 bytes, `tracejit 0.3.0-beta.1` |
| Decision | **PASS** |
| Production source changed | none |
| Historical evidence changed | none |

## 1. Answer

The merged implementation satisfies its bounded output-permission correctness contract on the
original acceptance population. On a clean checkout of `3fe2d399` the original 111-record campaign
produced **zero supported-contract incorrect hits** in the 108 fully verified records, detected all
**four** planted boundary mismatches, and produced **26** verified positive hits plus one controlled
hit with unverified contract equivalence. The fourteen minimal permission trials and the six umask
trials are sound on the merged binary. Every observed change from the previously qualified campaign
(5 records) is a non-hit to non-hit move, named by the current record's own refusal reason; none
recovers eligibility and none weakens admission.

The public documentation agrees with the merged code after three corrections, listed in §9. The
independent evidence verifier passes 34 gates on this evidence and rejects all five tampered copies.

`PASS` is bounded: it does not establish universal observational equivalence, formal correctness, or
that every supported command is safe.

## 2. Provenance (Phase B)

| Item | Value |
| --- | --- |
| Source commit / tree | `3fe2d399…` / `29b426e9…`, detached worktree at `target/tj-q001-src` |
| Clean worktree | 0 modified entries, 0 untracked entries at build time |
| Build | `cargo build --release --locked -p tracejit-cli`, exit 0 |
| Binary SHA-256 | `9d5282e0…`; the campaign and both regression documents record the same digest |
| Rust | cargo `1.100.1 (3acc79c0c 2026-11-05)`, rustc `1.100.1 (20ddd0171 2026-11-25)`; also `1.89.0` for the second Clippy gate |
| C / Python | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`; Python `3.12.3` |
| Kernel / arch | Linux `7.0.0-38-generic`, `x86_64` |
| libc | glibc 2.39 (`libc.so.6` `755a371e…`) |
| Filesystem | `ext4` (`statfs` name `ext2/ext3`, magic `ef53`) on `/dev/vdc`; mount verification supported |
| Privileges | uid 263745097, gid 1001, `CapEff=0000000000000000`, `CapBnd=000001ffffffffff`, `NoNewPrivs: 1`, `Seccomp: 0`; unprivileged |
| `tracejit doctor --json` | `supported: true`, `ptrace: true`, `seccomp: true`, `landlock_abi: 8`, `proven: true`, 0 problems |
| Fixture | `p0_driver.c` `eafe3c5a…`; campaign driver binary `31ac46c3…`; minimal-trial driver rebuilt and hashed in `minimal.json` |
| Cache isolation | one fresh cache directory per campaign case; all 111 cold runs are executions, so no historical record was adopted |

Machine-readable: `environment.json`, `evidence/environment/`.

## 3. Protocol and budget

`PROTOCOL.md` and `protocol.json` were frozen before the build. No amendment was made. The frozen
input hashes (`matrix_v2.json` `bcf3ef6e…`, `run_campaign.py` `02900ba3…`, `p0_harness.py` `2092dbfb…`,
`p0_driver.c` `eafe3c5a…`, the two regression harnesses, and the historical revision-5 artifacts) are
re-checked by `verify.py` gate `frozen_inputs_unchanged`.

Execution well below the 2-CPU-hour cap: release build 63 s, campaign 13 s, minimal and umask trials
under a minute, 39 focused tests under 10 s after their build, three Clippy/Fmt gates under 1 min.

## 4. Campaign (Phase C)

Command: `python3 research/p0/campaign/run_campaign.py --matrix research/p0/campaign/matrix_v2.json
--out-dir research/tj-q001/evidence/campaign`, exit 0, 111 records.

Independent accounting, recomputed by `verify.py` from the run summaries and stored manifests (not
from the stored verdicts or the summary counts):

| Quantity | Value |
| --- | --- |
| Records / distinct specifications | 111 / 109 |
| Fully verified / partial | 108 / 3 (`META-01`, `META-10`, `NEG-05`) |
| Decision stage, verified | 31 hits, 55 deoptimised, 13 misses, 9 refusals |
| Decision stage, partial | 3 deoptimised (reported separately, never counted as verified) |
| Supported-contract incorrect hits | **0** |
| Planted boundary mismatches detected | **4 of 4** (`HIDDEN-01…04`, `false_hit_boundary`) |
| Native core-matching verified positives | 26 |
| Controlled positives with unverified contract equivalence | 1 (`CONTRACT-01`) |
| Failed positive controls | 14 (each with a recorded refusal or identity reason) |
| Verified positives with no output write (read-only) | 25 (e.g. `ALIAS-06`, `ORDER-04`) |
| Verified positives that restore an output | 1 (`RESTORE-10`) |
| Demonstrated invalidations after a warm hit | 43 of 54 forced-invalidation cases |
| Non-reuse without a warm hit | 11 |
| Identity-isolation demonstrations | 2 of 2 |
| Observed warm-hit → non-hit transitions (both populations) | 46 |
| Timestamp buckets over the 31 hits | 15 measurement-induced input atime, 12 documented output boundary, 4 diverged (planted controls) |
| Unexplained timestamp differences | 0 |

Refusals: `ORDER-05`, `PROC-02`, `RENAME-05/06/07`, `RESTORE-05/06/07/08`. Misses:
`CONTRACT-02/03/06/07`, `HIDDEN-05/06/07/10`, `NEG-08`, `PROC-06/07`, `RENAME-04`, `RESTORE-04`.
The remaining 55 records deoptimised, which executes the command instead of reusing it.

## 5. Mandatory regressions

| Suite | Command | Result |
| --- | --- | --- |
| Minimal permission trials | `minimal_repro.py --expect sound --trials 2` | **14/14 sound**, 0 failures, 0 skipped (`evidence/regressions/minimal.json`) |
| Umask trials | `umask_return_repro.py --expect sound --trials 2` | **6/6 sound**, 0 failures, 0 skipped (`evidence/regressions/umask.json`) |

Every one of these trials re-executed the command and matched the native oracle on stdout, stderr,
exit status, output content, permissions and the recipe's expected native mode. A conservative
re-execution is a pass by the frozen acceptance predicate; no trial was admitted as a hit.

## 6. Focused regressions and positive controls

| Group | Command filter | Tests | Result |
| --- | --- | --- | --- |
| Permission unit tests | `-p tracejit-guards --lib permission::` | 13 | passed, exit 0 |
| Restoration | `--test linux_integration -- restor` | 8 | passed, exit 0 |
| Descriptor | `--test linux_integration -- descriptor` | 8 | passed, exit 0 |
| Standard input | `--test linux_integration -- stdin` | 6 | passed, exit 0 |
| Unfingerprintable standard input | `--test linux_integration -- _never_adopted` | 2 | passed, exit 0 |
| Credential domain | `-p tracejit-trace --lib the_credential_domain_records_the_inherited_no_new_privs` | 1 | passed, exit 0 |
| Proven reuse positive control | `--test linux_integration -- enforced_execution_is_proven_reused_and_invalidated` | 1 | passed, exit 0 |

39 tests in total, 0 failed, 0 ignored, 0 `SKIP` markers. Logs: `evidence/regressions/focused/`.

Positive controls on this host: `doctor` reports `proven: true`, the proven-reuse test reuses and then
invalidates a record, and the campaign contributes 26 verified positives. Read-only reuse is
demonstrated by 25 verified positives; output-producing reuse by `RESTORE-10`, a verified hit whose
12 timestamp differences are all in the documented restored-output bucket. The host can therefore
demonstrate both required controls, so the INCOMPLETE condition does not apply.

## 7. Historical versus current outcomes

Baseline: `research/p0/campaign/raw/revision5/campaign` (binary `d7a137cb`, source `143a45a`),
unchanged. Comparison: 111 records, all matched by id; hit set identical (31 records); positive
control outcomes identical (26 verified, 1 controlled-unverified, 14 failed, 4 of 4 planted, 43
invalidations, 11 non-reuse without a warm hit, 2 of 2 isolation); timestamp buckets identical.

Five decision-stage changes, all non-hit to non-hit:

| Record | Historical | Current | Reason recorded by the current decision |
| --- | --- | --- | --- |
| `RENAME-04` | deoptimised | miss | record is `Unknown`: the retrace path ran because the record is not eligible |
| `RENAME-05` | deoptimised | refused | failed filesystem effect is not guardable (`input.txt`, errno 2) |
| `RENAME-06` | deoptimised | refused | failed rename is not guardable (`input.txt` → `renamed.txt`, errno 2) |
| `RENAME-07` | deoptimised | refused | failed rename is not guardable (same) |
| `RESTORE-07` | deoptimised | refused | failed rename is not guardable (same) |

All five are the merged code refusing to compile a guard for an operation that failed at record time,
which the earlier binary still deoptimised. The change removes eligibility, never adds it: 0 records
moved from a non-hit to a hit, and no positive control changed hands. `decision-delta.json` and
`decision-delta.csv` carry every record and the classification.

## 8. Evidence integrity

`verify.py` (34 gates) recomputes the decision stage, the observation comparison, the reconstruction
validity, the verdict and the control status of every record from raw material, then compares them
with the stored values. It fails on a skipped trial counted as a pass, an invalidation with no
preceding warm hit, an incorrect hit hidden as a match, a planted mismatch counted as a native
verified success, missing mandatory regressions, a binary or source mismatch, an adopted historical
cache record, a changed frozen input, or an unexplained historical change.

`test_verify.py` builds six scratch copies: the unmodified evidence is accepted, and five tampered
copies are rejected, each with the expected gate named. Result: `evidence/verifier-tamper-tests.json`.

## 9. Documentation corrections

`docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`:

1. Status changed from "design revision only. No production code changed. Production implementation
   remains gated on independent approval" to the merge record (`3fe2d399`, tree `29b426e9`) and a
   pointer to this qualification.
2. An `Implementation` row was added to the header table.
3. The §4 obligation-matrix preamble now says the "Production location today" and "Observed today"
   columns describe the pre-PR base, not the merged implementation.

`docs/P0_F1_PHASE_D_EVIDENCE.md` was **not** edited: its §11.3/§13.9 measurement boundary is correct
about the evidence it reports (binary `d7a137cb`). `contract-reconciliation.md` maps each checked
statement to the implementing code (umask normalization `linux.rs:1544`, `:3057`; `CLONE_FS` refusal
`:1554-1562`, `:1580-1583`; supervisor `NoNewPrivs` `:6160-6185`; credential keys
`permission.rs:140-152`, `:1022`; artifact mode and type `cache/lib.rs:57-60`, `:1452-1461`; ACL
probes `linux.rs:6362-6363`, `:6491`, `permission.rs:252-253`, `:362`; standard-input identity
`guards/lib.rs:494-540`, `core/lib.rs:514`).

## 10. Failures, skips and limitations

- **Failures:** none. No supported-contract incorrect hit occurred, so no FAIL gate was reached.
- **Skips:** none in the mandatory or focused suites (0 ignored, 0 `SKIP` markers). The three partial
  reconstructions (`META-01`, `META-10`, `NEG-05`) are unverified, not skipped, and are excluded from
  the verified population.
- **Refusals and misses:** 9 refusals and 13 misses, listed in §4. They are conservative outcomes, not
  failures.
- **Environment:** one host, one kernel, one filesystem type (`ext4`), one unprivileged credential.
  Results are per-host and are not a promise about other machines.
- **Known boundaries retained:** validate-to-restore TOCTOU; multi-output restoration is not
  crash-atomic; restored outputs carry recorded timestamps; unmodelled syscalls force refusal or can
  be missed (`LIMITATIONS.md`).
- **Not measured here:** performance, guard minimality, universal equivalence, external human
  reproduction, and the benchmark suites outside the frozen scope.
- **Historical evidence:** none was modified; the baseline is read-only.

## 11. Decision

**PASS.** Every acceptance condition in `PROTOCOL.md` §4 holds: exact clean-source and binary
provenance; 111 of 111 records accounted for; zero unexplained supported-contract incorrect hits; four
of four planted mismatches detected; 14 of 14 minimal and 6 of 6 umask trials sound; all non-skipped
targeted regressions sound; genuine read-only and output-producing positive controls on this host; no
unexplained change from the historical campaign; verifier integrity and tampering tests passing;
public documentation agreeing with the implementation; formatting and strict Clippy passing; and no
production Rust source or admission-rule change.

## 12. Hand-off record

- **Branch:** `research/tj-q001-post-merge-qualification`.
- **Base:** `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994`.
- **Head and tree:** the commit that adds this report and its tree, named in the final message; the
  study commit changes only `research/tj-q001/` and the three documentation statements in §9.
- **Decision:** PASS.
- **Tested binary SHA-256:** `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`.
- **Evidence verifier:** 34 gates passed on this evidence; 5 of 5 tampered copies rejected, unmodified
  evidence accepted.
- **Measured on this head:** the 111-record campaign, the 14 minimal trials, the 6 umask trials, the
  39 focused tests, the proven-reuse positive control, and the three style gates.
- **Inherited, not re-measured:** the revision-5 campaign figures are used only as the comparison
  baseline; they belong to binary `d7a137cb` from `143a45a`.

Permitted claim wording for this result:

> TraceJIT's merged implementation at commit `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, built as
> binary `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`, was evaluated against the
> original observation-completeness acceptance campaign and the specified regression suites. No
> supported-contract incorrect hits were observed in the verified tested population. Conservative
> refusals, partial observations, capability-dependent skips and known correctness boundaries are
> reported separately.
