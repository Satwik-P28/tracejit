# TJ-Q001: post-merge correctness qualification report

| | |
| --- | --- |
| Branch | `research/tj-q001-post-merge-qualification` |
| Pinned base | `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994` |
| Head | the commit that adds this report on that branch; its exact id and tree are in the hand-off message and with `git rev-parse HEAD HEAD^{tree}` |
| Qualified binary | `target/tj-q001-src/target/release/tracejit`, SHA-256 `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770` |
| Decision | **PASS** |
| Production source changed | none |
| Historical evidence changed | none |

## 1. Answer

The merged implementation satisfies its bounded output-permission correctness contract on the
original acceptance population and on every mandatory regression the assignment names. On a clean
checkout of `3fe2d399` the original 111-record campaign produced **zero supported-contract incorrect
hits** in the 108 fully verified records, detected all **four** planted boundary mismatches, and
produced 26 verified positive hits. The fourteen minimal trials and six umask trials are sound. The
four original differential corpora (revisions 2 to 5) are sound on this binary: 28 sound trials, two
capability-dependent skips, zero failures. All fifteen named production tests for creation-transition
chronology and completeness, retired-inode rejection, in-place prepublication permission mutation and
destination replacement pass by exact identity, one executed test each.

Every one of the five changed records from the previously qualified campaign is reconciled to a named
mechanism. The fifth record, `RENAME-04`, is **resolved**: the same un-reusable warm record is still
declined in both builds; the merged code reports the decline as a refusal and retraces, where the
reviewed build labelled the same run a deoptimisation. No eligibility is recovered anywhere.

`PASS` is bounded: it does not establish universal observational equivalence, formal correctness, or
that every supported command is safe.

## 2. Provenance

| Item | Value |
| --- | --- |
| Source commit / tree | `3fe2d399…` / `29b426e9…`, detached worktree at `target/tj-q001-src`, clean |
| Build | `cargo build --release --locked -p tracejit-cli`, exit 0 |
| Binary SHA-256 | `9d5282e0…`; the campaign, the trial suites and all four differential corpora record the same digest |
| Rust | cargo `1.100.1 (3acc79c0c 2026-11-05)`, rustc `1.100.1 (20ddd0171 2026-11-25)`; `1.89.0` for the second Clippy gate |
| C / Python | `cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0`; Python `3.12.3` |
| Kernel / arch | Linux `7.0.0-38-generic`, `x86_64` |
| libc | glibc 2.39 (`libc.so.6` `755a371e…`) |
| Filesystem | `ext4` on `/dev/vdc`; mount verification supported |
| Privileges | uid 263745097, gid 1001, `CapEff=0`, `CapBnd=000001ffffffffff`, `NoNewPrivs: 1`, `Seccomp: 0`; unprivileged |
| `tracejit doctor --json` | `supported: true`, `ptrace: true`, `seccomp: true`, `landlock_abi: 8`, `proven: true` |
| Test-build provenance | integration tests use the test build of the same tree: `target/debug/tracejit` SHA-256 `34cae967…`, recorded with the commit, tree and release binary in `evidence/regressions/focused/provenance.json` |
| Fixture | `p0_driver.c` `eafe3c5a…`; `revision4_driver.c` `65a14385…`; each trial records the driver it built |

Machine-readable: `environment.json`, `evidence/environment/`, `evidence/regressions/focused/provenance.json`.

## 3. Protocol, amendment and budget

`PROTOCOL.md` §1–§9 and `protocol.json` revision 1 were frozen before the build and are unchanged.
Amendment 1 (revision 2, appended in `PROTOCOL.md` §10 and `protocol.json.amendments`) records that
the initial executed protocol **omitted requirements from the original assignment**: the revision 2–5
differential corpora were not executed against the qualified binary, and the focused filters did not
select the named production tests. The amendment adds those executions, keeps revision 1 intact, and
records the SHA-256 of every added input. No revision 1 measurement is superseded or edited.

Execution stayed well below the 2-CPU-hour cap: release build 63 s, campaign 13 s, trial suites under
a minute, the 30 differential trials about 2 minutes, 15 identity tests and 39 group-filter tests
under 15 s after their builds, three style gates under 1 min.

## 4. Campaign (unchanged, re-verified)

Command: `python3 research/p0/campaign/run_campaign.py --matrix research/p0/campaign/matrix_v2.json
--out-dir research/tj-q001/evidence/campaign`, exit 0, 111 records. Not re-run for this review
revision; its raw evidence is untouched and `verify.py` recomputes every field it reports.

| Quantity | Value |
| --- | --- |
| Records / distinct specifications | 111 / 109 |
| Fully verified / partial | 108 / 3 (`META-01`, `META-10`, `NEG-05`) |
| Decision stage, verified | 31 hits, 55 deoptimised, 13 misses, 9 refusals |
| Supported-contract incorrect hits | **0** |
| Planted boundary mismatches detected | **4 of 4** (`HIDDEN-01…04`) |
| Verified positive hits | 26 |
| Read-only verified positives (no output written on either side) | 15 |
| Output-producing verified positive | 1 (`RESTORE-10`, cached restore writes `scratch.txt`) |
| Demonstrated invalidations after a warm hit | 43 |
| Non-reuse without a warm hit | 11 |
| Identity-isolation demonstrations | 2 of 2 |
| Unexplained timestamp differences | 0 |

Ten further verified positives write an output in the oracle workspace only and are **not** counted as
output-producing positives, so the required output-producing control rests on `RESTORE-10` alone.

## 5. Mandatory differential corpora (C1)

Run from the pinned worktree with the original scripts, `--expect sound --trials 2`, each with its own
`--out`. The cases, trials and acceptance predicates are unchanged.

| Corpus | Cases × trials | Result | Evidence |
| --- | --- | --- | --- |
| `revision2_repro.py` | 10 × 2 = 20 | exit 0; 18 sound, 2 skipped | `evidence/differential/revision2.json`, `.log` |
| `revision3_repro.py` | 2 × 2 = 4 | exit 0; 4 sound | `evidence/differential/revision3.json`, `.log` |
| `revision4_repro.py` | 2 × 2 = 4 | exit 0; 4 sound (incl. the paused-restore prepublication trial) | `evidence/differential/revision4.json`, `.log` |
| `revision5_repro.py` | 1 × 2 = 2 | exit 0; 2 sound (in-place permission mutation while paused) | `evidence/differential/revision5.json`, `.log` |

The two skips are `R2-B1-OWNER` trials 1 and 2. The recipe needs a destination owned by another user,
which requires `chown`/`CAP_CHOWN`; this host is unprivileged. The skip reason is recorded in the
corpus file and is never counted as a pass. The remaining constructions that need privilege
(`R3-B3-STICKY`, `R3-B4-MOUNT`, `R4-B4-IDMAP`) and the ones that need a forged stored record
(`R4-B2-SEMANTIC`, `R4-B7-METADATA-STATE`, `R5-B7-CREATION-TRANSITION`) are recorded in each corpus's
`skipped` block with their unit-test identities; they are not silently omitted.

Every sound trial compared the delivered observation with a fresh native oracle on stdout, stderr,
exit status, content and permissions. The `R4-B5-RETIRED-CREATE` trial is an eligibility differential
(the record is refused at capture), and both paused-restore trials require the foreign or mutated
inode to survive the refused restore and the oracle's mode to be delivered.

## 6. Mandatory production tests by original identity (C1)

Command form, one per identity, recorded in each log header and reproducible with
`bash research/tj-q001/run_mandatory_tests.sh`:

`cargo test -p <package> <--lib|--test linux_integration> -- <identity> --exact`

| Required area | Original test identity | Result |
| --- | --- | --- |
| creation-transition chronology/completeness | `permission_admission_tests::a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition` | 1 passed, exit 0 |
| creation-transition chronology/completeness | `permission_admission_tests::a_valid_ordered_metadata_chain_is_accepted` | 1 passed, exit 0 |
| creation-transition chronology/completeness | `permission_admission_tests::a_reversed_metadata_chain_is_rejected` | 1 passed, exit 0 |
| creation-transition chronology/completeness | `permission_admission_tests::a_duplicated_metadata_occurrence_is_rejected` | 1 passed, exit 0 |
| creation-transition chronology/completeness | `permission_admission_tests::a_metadata_occurrence_before_the_creation_is_rejected` | 1 passed, exit 0 |
| creation-transition chronology/completeness | `permission_admission_tests::an_omitted_later_metadata_mutation_is_rejected` | 1 passed, exit 0 |
| creation-transition completeness | `permission_admission_tests::dropping_the_creation_observation_with_its_entry_and_guard_is_detected` | 1 passed, exit 0 |
| creation-transition completeness | `permission_admission_tests::a_lifetime_that_contradicts_the_effect_stream_is_detected` | 1 passed, exit 0 |
| retired-inode rejection | `linux::lifetime_table_tests::a_retired_inode_number_is_refused_for_every_name` | 1 passed, exit 0 |
| retired-inode rejection | `linux::lifetime_table_tests::a_retired_inode_is_refused_on_already_associated_and_created_paths` | 1 passed, exit 0 |
| retired-inode rejection | `linux_integration::a_delete_then_recreate_that_recycles_the_inode_number_is_refused` | 1 passed, exit 0 |
| in-place prepublication permission mutation | `permission_artifact_tests::an_in_place_permission_change_after_the_backup_is_refused_before_publication` | 1 passed, exit 0 |
| in-place prepublication permission mutation | `linux_integration::an_in_place_permission_mutation_after_the_backup_is_refused` | 1 passed, exit 0 |
| destination replacement | `permission_artifact_tests::publication_identity_is_checked_against_the_transaction` | 1 passed, exit 0 |
| destination replacement | `permission_artifact_tests::a_destination_replaced_after_the_backup_is_refused_before_publication` | 1 passed, exit 0 |

The first run of this runner recorded `0 passed; 31 filtered out` for both retired-inode identities,
because the module is nested under `linux::` in the trace crate. The runner now passes the exact test
path, the verifier rejects a zero-test execution, and both logs show `1 passed; 0 failed`.

The earlier broad filters are kept as supplementary evidence in
`evidence/regressions/focused-groups/`: 39 tests in 7 groups (permission 13, restoration 8,
descriptor 8, stdin 6, `_never_adopted` 2, credential 1, proven reuse 1), all exit 0, 0 failed,
0 ignored, 0 `SKIP`. They are not used as coverage evidence for the four required areas, because the
restoration filter does not select `an_in_place_permission_mutation_after_the_backup_is_refused` and
the guard permission tests do not execute the creation-transition admission tests.

## 7. Minimal and umask trials

14 and 6 trials, 0 failures, 0 skipped, all on the qualified binary. `verify.py` now requires the exact
case-and-trial inventory (`FD-06`, `PROC-01/03/04/08`, `RESTORE-02/03` × trials 1–2; the three umask
cases × trials 1–2) and recomputes soundness from the stored observations with the original
predicates, then requires the stored label to agree. Duplicating one sound record cannot satisfy the
count.

## 8. Historical versus current outcomes (C3)

Baseline: `research/p0/campaign/raw/revision5/campaign` (binary `d7a137cb`, source `143a45a`),
unchanged. Same kernel (`7.0.0-38-generic`), same Python, same matrix, same harness; the scratch root
differs because the two campaigns ran in different chat directories, and every path-bearing reason
compares equal after normalising that root.

Five decision-stage changes, all non-hit to non-hit. For each record the table gives the historical
and current eligibility, warm-hit status, exact decision and reason, and the attribution.

| Record | Cold eligibility (hist → now) | Warm run (hist → now) | Decision (hist → now) | Reason (hist → now) | Attribution |
| --- | --- | --- | --- | --- | --- |
| `RENAME-04` | `Guarded`, eligible → `Guarded`, eligible | `Deoptimized`/`Unknown`, failed effect errno 2 → identical | `deoptimized` → `miss` | "cached execution deoptimized" → "the record is Unknown and is not eligible for reuse; retracing" | **ineligibility reporting** (resolved) |
| `RENAME-05` | `Guarded`, eligible → `Guarded`, eligible | `Deoptimized`/`Unknown`, failed effect errno 2 → identical | `deoptimized` → `refused` | "cached execution deoptimized" → "failed filesystem effect is not guardable: `input.txt` (errno 2)" | ineligibility reporting |
| `RENAME-06` | `Guarded`, eligible → `Guarded`, eligible | `Deoptimized`/`Unknown`, failed rename errno 2 → identical | `deoptimized` → `refused` | "cached execution deoptimized" → "failed rename is not guardable: `input.txt` to `renamed.txt` (errno 2)" | ineligibility reporting |
| `RENAME-07` | `Guarded`, eligible → `Guarded`, eligible | `Deoptimized`/`Unknown`, failed rename errno 2 → identical | `deoptimized` → `refused` | same as `RENAME-06` | ineligibility reporting |
| `RESTORE-07` | `Guarded`, eligible → `Guarded`, eligible | `Deoptimized`/`Unknown`, failed rename errno 2 → identical | `deoptimized` → `refused` | same as `RENAME-06` | ineligibility reporting |

Control status is unchanged for all five (`non_reuse_without_warm_hit`, and `positive_hit_failed` for
`RENAME-07` and `RESTORE-07`), and observation equality is unchanged
(`measurement_induced_atime_only`).

**`RENAME-04` resolution.** The earlier report attributed the change to the cold record's generic
reason ("all observed dependencies are guardable or captured outputs"). That sentence does not explain
a deoptimisation becoming an identity miss, and it is not the mechanism. The raw records show:

* the warm run is the same failure in both builds — the command removes `input.txt`, so the warm
  re-execution's unlink fails with `ENOENT` and its record is `Unknown`;
* the current decision run finds that `Unknown` candidate and records the refusal
  (`the record is Unknown and is not eligible for reuse; retracing`), then retraces; its own record is
  `Guarded` and eligible, so the run is labelled `Executed` rather than `Ineligible`;
* the historical decision run declined the same candidate but ended with the label
  `cached execution deoptimized`, because the reviewed build attached the refusal as a
  deoptimisation (`last_deopt_reason`) and the merged build records it as a refusal before validating
  any guard (`crates/tracejit-core/src/lib.rs:589-606`), then labels the executed run from its own
  guard report and eligibility (`crates/tracejit-core/src/lib.rs:1501-1509`);
* both runs executed the command, delivered the native observation, produced the same observation
  equality, and left the control status unchanged.

So the transition is in the reporting stage, not in admission: the same record is still not reused,
nothing became a hit, and no guard became weaker. `decision-delta.json` carries every field above for
all 111 records, and `verify.py` only accepts this class when both warm reasons are identical after
path normalisation, cold eligibility is unchanged, the current reason names the ineligible record, the
historical reason is exactly the deoptimisation label, and the observation and control statuses agree.

## 9. Evidence verifier (C2)

`verify.py` revision 2 passes **54 gates** on this evidence (`exit 0`) and recomputes, from raw
material, the decision stage, the observation comparison, the reconstruction validity, verdict,
control status, trial soundness and every inventory. It never reads a stored verdict as authority.

Closed bypasses and the gate that now catches each:

| Bypass | Gate |
| --- | --- |
| one sound record duplicated to satisfy a trial count | `mandatory_minimal_inventory_exact`, `mandatory_umask_inventory_exact`, `differential_inventories_exact` |
| stored `sound` label trusted without the observations | `minimal_permission_trials_14_sound`, `umask_trials_6_sound` (label must agree with the recomputation) |
| focused log with no exit code (the old `not in (0, None)`) | `focused_exit_codes_recorded` |
| empty focused log | `focused_logs_nonempty_and_parse` |
| zero executed tests | `focused_tests_executed` |
| log from a different test than the one required | `focused_identities_recorded` |
| only one positive control | `read_only_positive_control`, `output_producing_positive_control` (`RESTORE-10` required) |
| missing earlier differential corpus | `differential_evidence_present` |
| committed hash presented as binary authentication | `binary_authentication_declared`: portable mode states that the executable was not authenticated; `--binary PATH` adds `local_binary_matches_recorded_sha256` |
| non-hit to non-hit change explained by any recorded reason | `every_historical_change_explained` with the named-mechanism rule in §8 |

`--binary` was used for the committed run: the local binary matched the declared digest
(`9d5282e0…`). With no `--binary`, a reviewer who clones elsewhere gets the same 54 gates and an
explicit `performed: false` authentication record, never a claim that the committed hash authenticates
an absent executable.

`test_verify.py` builds 12 scratch copies: the unmodified evidence passes, and **11 tampered copies**
are rejected, each with the expected gate named — the five original cases (skipped trial counted as a
pass, invalidation without a warm hit, incorrect hit hidden by a control failure, planted mismatch as
a verified success, missing mandatory regression) and six new ones (duplicated mandatory trials,
empty focused log, missing focused exit code, zero executed tests, missing output-producing positive,
missing differential corpus). Result: `evidence/verifier-tamper-tests.json`.

## 10. Public contract reconciliation (C4)

Checked against the merged source (not against design intent): `README.md`,
`docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/REPRODUCTION_PACKAGE.md`, `docs/INSTALL.md`, `SAFETY.md`,
`SPEC.md`, `PROJECT_STATE.md`, `docs/PAPER_CLAIMS_LEDGER.md`. Only demonstrably stale statements were
changed; measurements, history and known boundaries were left intact.

| Statement at `c5160d3` | Correction |
| --- | --- |
| `README.md:71-74` predicted reuse of `echo` | now shows `echo` refused because a pipe cannot be fingerprinted as standard input, and names `/bin/true` with `--admission always` and `< /dev/null` as the smallest reuse |
| `README.md:105` predicted an output-restoring hit without the newer prerequisites | replaced with a verified `gzip -9 -n -c … < /dev/null` sequence and the statement that the `-k -f` variant is refused because it unlinks and recreates its destination |
| `README.md:147-169` described the older single-validation model | adds the prepublication recheck (destination identity and in-place permission state) and states that it covers only the output being published |
| `README.md` host table promised reuse without host prerequisites | adds the fingerprintable-stdin and supported-writable-mount rows |
| `docs/FINAL_CORRECTNESS_CONTRACT.md` did not specify the stdin, inherited-descriptor and mount restrictions | adds standard input to the identity list, the credential-domain and inherited-descriptor guard rules, the mount-verification rule, the output pre-state and prepublication checks, the creation-transition chronology/completeness rule and retired inodes, plus the stdin row in the failure table |
| `docs/REPRODUCTION_PACKAGE.md:42-43` predicted guarded reuse without admission flags | steps 3–4 now state `--admission always --contract allocator-entropy-v1` and `< /dev/null`, export `TRACEJIT_CACHE_DIR`, and explain that without the flag nothing is reused and without a contract gzip is `UNKNOWN` |
| `docs/INSTALL.md` omitted the mount requirement | adds the supported writable, non-id-mapped mount requirement |
| `SAFETY.md` described "validating twice" and no publication checks | states that re-validating the whole guard set was measured to double the work, adds the two publication-boundary checks and their scope, adds the stdin identity rule, and adds destination replacement and in-place permission change to the fail-closed list |
| `SPEC.md` §14 reuse step 2 did not mention the recheck | adds the destination identity and permission-state recheck before the rename |

`PROJECT_STATE.md` and `docs/PAPER_CLAIMS_LEDGER.md` were inspected and left unchanged: no statement
in them is contradicted by the merged code (the ledger already retracts the concurrent-writer claim
and qualifies the "never produces an incorrect HIT" claim). `contract-reconciliation.md` maps each
corrected and each agreeing statement to the implementing code.

## 11. Failures, skips and limitations

- **Failures:** none. No supported-contract incorrect hit occurred, so no FAIL gate was reached.
- **Skips:** two, both `R2-B1-OWNER` trials, needing `CAP_CHOWN`; identified in §5. No focused identity
  was skipped (15 of 15 executed; 0 ignored).
- **Refusals and misses:** 9 refusals and 13 misses in the campaign, listed in §4; conservative
  outcomes, not failures.
- **Environment:** one host, one kernel, one filesystem type, one unprivileged credential; results are
  per-host.
- **Known boundaries retained:** validate-to-restore TOCTOU for inputs other than the published
  output; multi-output restoration is not crash-atomic; restored outputs carry recorded timestamps;
  unmodelled syscalls force refusal or can be missed.
- **Not measured here:** performance, guard minimality, universal equivalence, external human
  reproduction, benchmark suites outside the frozen scope.
- **Historical evidence:** none modified; the baseline is read-only and still labelled with its own
  binary and source.

## 12. Decision

**PASS**, against the original assignment gate: exact clean-source and binary provenance; 111 of 111
records accounted for; zero supported-contract incorrect hits; four of four planted mismatches; the
four differential corpora sound with two identified capability skips; 14 and 6 trial inventories
sound; all fifteen required production tests passing by identity; genuine read-only and
output-producing reuse on this host; every historical change reconciled to a named mechanism with
`RENAME-04` resolved; 54 verifier gates passing and 11 of 11 tampered copies rejected; public
documentation corrected where it was stale; formatting and strict Clippy unchanged from the frozen
build; no production source change.

## 13. Hand-off record

- **Branch:** `research/tj-q001-post-merge-qualification`.
- **Base:** `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, tree `29b426e9fb0e7e7e07958c3b76eae31b4f96b994`.
- **Head and tree:** the commit that adds this report and its tree; named exactly in the final message.
- **Decision:** PASS.
- **Tested binary SHA-256:** `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`
  (local authentication matched; portable mode declares authentication not performed).
- **Evidence verifier:** 54 gates passed; 11 of 11 tampered copies rejected, unmodified evidence
  accepted.
- **Measured on this head:** the four differential corpora (30 trials), the 15 identity tests, the 39
  group-filter tests, and the re-verification of the unchanged campaign and trial evidence.
- **Inherited, not re-measured:** the revision-5 campaign figures, used only as the comparison
  baseline for binary `d7a137cb` from `143a45a`.

Permitted claim wording for this result:

> TraceJIT's merged implementation at commit `3fe2d39995b2dd7aff7bf18b83504cdc00822c29`, built as
> binary `9d5282e05c30335a12897f6485ce9e19965a58ae7b59bdd824004edd40d58770`, was evaluated against the
> original observation-completeness acceptance campaign, the original revision 2–5 differential
> corpora, and the named production regression tests. No supported-contract incorrect hits were
> observed in the verified tested population. Conservative refusals, partial observations,
> capability-dependent skips and known correctness boundaries are reported separately.
