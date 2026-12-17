# PR #87 integration assessment (read-only)

This assessment checks PR #87 against `main` as it was at the time of the assessment
(`88b6370`), not `main` today. It is read-only: no source
file, no record and no branch of PR #87 was changed, and no build, test or measurement
was run. Evidence comes from git inspection of the two trees and from a merge
simulation with `git merge-tree --write-tree origin/main fix/r5-b1-b2-b3-admission-binding`.

## 0. What was compared

| Item | Value |
| --- | --- |
| PR #87 head | PR #87 head at the assessment snapshot: `9b098723593db333490f68ba1643227ed7bf2b5e`. The branch subsequently advanced to `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, which was merged into `main` as `7e752ac9ea4960043131505177c896fd433ade2b`. The assessment's conflict analysis, commit counts and test-count references concern the original snapshot, not the integrated revision. |
| Current `main` (snapshot at `88b6370` only; `main` has since moved to `18491f9`) | `88b6370` (Add BLOCKER-AUDIT for TJ-ECON-001 (#111)), fetched 2026-12-15 |
| Merge base | `ed18578` (Merge PR #82, 2026-12-09) |
| Commits | 10 ahead of the merge base, **59 behind** `origin/main` at that `88b6370` snapshot (`git rev-list --count 9b09872..88b6370`); against `18491f9` the count is **68 behind** (`git rev-list --count 9b09872..18491f9`) |
| Files | 7 changed, +1700 / −63: `guards/permission.rs`, `guards/lib.rs`, `cache/lib.rs`, `core/lib.rs`, `cli/tests/linux_integration.rs`, `docs/P0_F1_PHASE_D_EVIDENCE.md`, `PROJECT_STATE.md` |
| Merge simulation | `git merge-tree --write-tree` returns tree `bb8a5ed` with content conflicts in `cache/lib.rs` (1) and `core/lib.rs` (3); the other five files auto-merge |

What `main` gained in those 59 commits that touches these files: the restore-elision
line (`a17c412` 2026-12-13, `74c0716`, `3b7dfbd`, `b070ee6`), the TJ-ADMIT-001 adaptive
admission line (`0ceaeca`, `869ae2d`, `cf41fe4`, `78878af`, `6c9300b`, `31b69c1`
2026-12-14), and PR #99 (`52af4a2`, TJ-CACHE-001 bounded record). None of them carries
the permission observations across the guard-to-restore boundary or changes the
permission correspondence in `artifact_correspondence`.

## 1. File-by-file disposition: still necessary, superseded, or in conflict

| File | Verdict | Conflict |
| --- | --- | --- |
| `crates/tracejit-guards/src/permission.rs` | **Necessary** (not superseded) | none |
| `crates/tracejit-guards/src/lib.rs` | **Necessary** (not superseded) | none |
| `crates/tracejit-cache/src/lib.rs` | **Necessary**, but its restore context was rewritten on `main` | 1 conflict region (merged lines 836–967) + API rework |
| `crates/tracejit-core/src/lib.rs` | **Necessary** (not superseded) | 3 conflict regions |
| `crates/tracejit-cli/tests/linux_integration.rs` | **Necessary** | none (auto-merges) |
| `docs/P0_F1_PHASE_D_EVIDENCE.md` | **Necessary as the PR's own record** | none (auto-merges; file unchanged on `main` since base) |
| `PROJECT_STATE.md` | **Needs a rebase edit** | none textually (auto-merges; content is stale) |

### 1.1 `crates/tracejit-guards/src/permission.rs` and `lib.rs` — necessary, apply cleanly

Both files are unchanged between `ed18578` and `origin/main` (`git diff --stat
ed18578..origin/main` lists neither), so every recording site the PR adds still sits at
the same place on `main`:

- PR lines 200–234: the thread-local `DESTINATION_OBSERVER`, `observe_destinations`,
  `record_destination`.
- PR lines 375, 644, 771–776, 864: recording in `check_path_state`, the `Creation`
  probe, the `Rename` endpoints (source and destination), and the `Metadata` probe.
- PR `guards/lib.rs` 1961–1981: `validate_all_observing_destinations`, a wrapper over
  the existing `validate_all_inner`. `main` still has `validate_all_inner` and the same
  profile scope.

Why they are still necessary: on `main` the guard pass is called as plain
`validate_all(...)` (`crates/tracejit-core/src/lib.rs:753`) and returns only a report.
No observation exists on `main` (`git grep` for `observe_destinations`,
`validate_all_observing_destinations`, `AuthorizedDestination` finds nothing), so the
guard-to-restore gap that PR87-R8-B1 closed is still present. The rename-source
observation (PR87-R9 review) is needed by the consistency rule for the same reason.

### 1.2 `crates/tracejit-cache/src/lib.rs` — necessary, conflicts, needs a decision

`main` rewrote the restore function the PR edits. The PR diff assumes the base
`restore_outputs(&self, outputs) -> Result<(), CacheError>`. On `main`:

- `crates/tracejit-cache/src/lib.rs:816` — `restore_outputs(&self, outputs: &[OutputArtifact], policy: RestorePolicy<'_>) -> Result<RestoreOutcome, CacheError>`.
- Lines 842–845 — the validation loop (`validate_output_precondition(output)?; validate_destination_inspection(output)?;`) still returns nothing and retains nothing.
- Lines 848–904 — the elision split: `!policy.elide_identical` → `restore_materialized(outputs)`; otherwise `destination_matches_post_state(output, policy.observed_metadata_paths)` (defined at line 1277) decides per output what is elided.
- Line 942 — `BackupPlan::plan(outputs)`; lines 2285–2355 — `plan_with_sequence` re-reads `fs::symlink_metadata` for each destination; line 1134 — `plan.resequence(outputs, plan.sequence.wrapping_add(1))` re-plans and re-reads again.
- Line 2016 — `validate_output_precondition` drops the `metadata` it inspected (returns `Result<(), CacheError>`).
- Line 6135 — `validate_destination_inspection` re-checks `output.path.exists()` and runs the ACL, capability and inode-flag probes by pathname.
- No `ValidatedDestination`, no `DestinationState`, no `AuthorizedDestination`, no `restore_validated`, no `validate_destinations` exist on `main` (grep finds none).

So **none of the PR's cache fixes is superseded**. The gaps it closes are all still
live on `main`: validation still retains nothing (PR87-B1), the backup plan still
re-samples instead of comparing with what validation inspected (R5-B1), and there is no
authorized restore entry point (PR87-R8-B1 / R9-B1).

The conflict is one region (merged lines 836–967 of `crates/tracejit-cache/src/lib.rs`):
the PR replaces the validation loop with `validate_destinations(outputs)?;
self.restore_validated(outputs, &validated)` and adds `restore_outputs_authorized`, while
`main` has already changed the same function body to the policy/elision form. Details of
the decision are in §2.

### 1.3 `crates/tracejit-core/src/lib.rs` — necessary, three conflicts

The PR's core changes are needed by defects that still exist on `main`:

- **Guard-to-restore handoff.** On `main`, the hit path runs
  `validate_all(&candidate.guards, options.guard_mode)` at line 753,
  `reuse_hit::GuardsPassed::admit(guards)` at 757, computes
  `observed_output_metadata` for elision at 783–825, writes the adaptive admission
  claim (`cache.begin_admission_evaluation(lookup_key)`) at ~830–852, and calls
  `cache.restore_outputs(&candidate.outputs, RestorePolicy { elide_identical, observed_metadata_paths })`
  at 840. Nothing carries the destination state the guards observed. The PR's
  `validate_all_observing_destinations`, `authorized_destinations`, the
  `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` hook and `restore_outputs_authorized` are all
  absent from `main`.
- **Intermediate metadata anchor (PR87-B2).** `artifact_correspondence`
  (`crates/tracejit-core/src/lib.rs:3244`) is unchanged on `main`: its `Metadata` arm
  compares only `observed.same_permissions(&final_state)` and has no check against the
  terminal state of the lifetime. The helpers the PR uses (`relevant_metadata_history`,
  `creation_transition_is_established`) still exist on `main`, and
  `mod permission_admission_tests` is at `main:3426`.
- The PR's `toctou` hook (`maybe_test_mutate_after_guard_acceptance`) attaches to
  `mod toctou` (`main:122`, which still has `maybe_test_mutate_before_validation` at 141).

Conflicts reported by `git merge-tree`:

1. Merged lines 32–39 — the `use tracejit_guards::{...}` import list (both sides added names; mechanical: keep the union).
2. Merged lines 862–892 — `main`'s `begin_admission_evaluation` claim plus the
   `cache.restore_outputs(&candidate.outputs, RestorePolicy { ... })` call against the
   PR's `cache.restore_outputs_authorized(&candidate.outputs, &authorized)`. This is a
   decision, see §2.
3. Merged lines 2041–2049 — `SUPERVISOR_INSTRUMENTATION`: `main` added
   `TRACEJIT_TEST_ADMISSION_FAIL`, the PR adds `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`.
   Mechanical: keep both (without the PR entry the new hook would change the lookup
   identity and the warm hit would never be found).

### 1.4 `crates/tracejit-cli/tests/linux_integration.rs` — necessary, auto-merges

The PR adds two integration tests (PR lines +246):

- `a_permission_mutation_between_validation_and_backup_planning_is_refused` — uses
  `TRACEJIT_TEST_RESTORE_PAUSE_AT=before-planning`, expects a refusal whose reason
  contains "changed after it was validated and before it was backed up".
- `a_permission_mutation_after_guard_acceptance_is_refused` — uses
  `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`, expects a refusal whose reason contains
  "after the permission guards authorized reuse".

`main` added 163 lines to the same file (elision test at 6976, admission tests) but the
insertion point auto-merges. Both tests' helpers exist on `main` (`invoke`,
`tracejit_command`, `stderr_of`, `restore_backup_count`,
`output_filesystem_is_verifiable`). Test count: base 98 `#[test]`, `main` 99, PR branch
100; the merged file would carry 101. The tests are still needed: without the PR code
the production path never refuses a post-guard change, so
`a_permission_mutation_after_guard_acceptance_is_refused` would fail on `main`.

### 1.5 Documentation files

- `docs/P0_F1_PHASE_D_EVIDENCE.md` — unchanged on `main` since the merge base (the file
  ends at §13 on `main`). The PR edits accepted wording in §11.1, §11.2 and §12 (PR diff
  hunks at lines 853, 878, 891, 958, 977) and appends §14–§17 (PR branch lines
  1420–1775). Auto-merges cleanly; still needed as the PR's own evidence record.
- `PROJECT_STATE.md` — auto-merges textually, but `main` has ~184 added lines and newer
  verification counts (e.g. `main:PROJECT_STATE.md:768` cites 408 passed). The PR's
  three P0-F1 subsections cite branch-local counts (428 passed, 99 integration) for the
  old head. A rebase must update those counters or drop them.

## 2. Conflicts that need a decision, not a mechanical fix

**Decision A — where authorization sits relative to restore elision (cache and core).**
On `main`, `restore_outputs` validates every destination first ("Every destination is
validated before the split", `cache/lib.rs:842–845`), then splits elided and
materialized outputs. The PR has no elision and returns `Result<(), CacheError>`. The
merged code must answer:

- Does `verify_authorized_destinations` run before the elision split (so an elided
  output is also held to the guard's observed state), or only on the materialized path?
  Running it before the split matches `main`'s own rule that an elided output gets the
  same checks as a restored one, and is the only placement that does not leave an
  elided output unchecked.
- What does the entry point return and take? `main`'s callers and ~49 cache test call
  sites use `restore_outputs(outputs, RestorePolicy)` returning `RestoreOutcome`; the
  PR's production call uses `restore_outputs_authorized(outputs, authorized)` returning
  `()`. The smallest consistent form is an authorized variant that also takes
  `RestorePolicy` and returns `RestoreOutcome`, keeps the existing `restore_outputs`
  for the cache's own tests, and applies validation → authorization verification →
  elision decision → `restore_materialized(outputs, &validated)`.
- Which of `restore_validated` (PR) and `restore_materialized` (main) survives; the PR's
  `restore_validated` contains the old base body of the materialized restore, and
  `main` has since added elision and the `restore_materialized` split.

**Decision B — ordering on the hit path (core).** The merged hit path has both the
PR's `authorized_destinations` + hook and `main`'s admission claim
(`begin_admission_evaluation`) and `RestorePolicy` construction. The order must be
fixed explicitly: guard pass with observations → `GuardsPassed::admit` → build
`authorized` (refusal continues with the retrace) → `observed_output_metadata` and
adaptive admission claim (main's code) → `toctou::maybe_test_mutate_after_guard_acceptance`
→ authorized restore call; and the `match restore { Ok(outcome) => ... }` arm must keep
`main`'s `outcome.elided` handling. `main`'s admission claim writes a durable marker
before restore, so the hook position relative to that write is a decision to state.

**Decision C — the authorized-path test for elision.** No existing test, PR or `main`,
covers an elided output whose destination changed after guard acceptance.
`a_permission_mutation_after_guard_acceptance_is_refused` runs without
`--elide-identical-restore`. Depending on Decision A, a test with the opt-in is needed.

Mechanical after A/B: `validate_destination_inspection(output, Option<&fs::Metadata>)`
and its two call sites (the validation loop and `verify_destination_before_publication`
at `cache/lib.rs:5888`), `BackupPlan::plan(outputs, &validated)` /
`resequence` / `install_backup_namespace` call sites (`cache/lib.rs:942`, `1134`, test
at `4327`), the `fault` thread-local arms and the `before-planning` boundary doc entry,
and the import list / `SUPERVISOR_INSTRUMENTATION` union.

## 3. Regression tests needed, and whether they can run here

Tests the PR adds (all 15 must be re-run on the rebased head):

| Layer | Tests |
| --- | --- |
| cache (5) | `a_permission_change_between_validation_and_planning_is_refused`, `a_change_between_validation_and_the_retained_state_is_refused`, `a_permission_change_before_planning_is_refused_by_the_restore`, `a_permission_change_between_planning_and_resequencing_is_refused`, `an_authorized_link_count_that_differs_is_refused` |
| core (6) | `conflicting_observations_of_one_destination_are_refused`, `repeated_identical_observations_authorize_the_destination`, `observations_that_differ_only_in_link_count_are_refused`, `a_deleted_output_is_authorized_by_the_observation_for_its_path`, `an_artifact_anchored_to_an_intermediate_metadata_state_is_refused`, `an_artifact_anchored_to_the_terminal_metadata_state_is_accepted` |
| guards (1) | `permission::tests::a_rename_observation_records_both_endpoints` |
| integration (2) | `a_permission_mutation_between_validation_and_backup_planning_is_refused`, `a_permission_mutation_after_guard_acceptance_is_refused` |

Also needed on the integrated head:

- Full `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) and
  `cargo test -p tracejit-cli --test linux_integration`, with `cargo fmt --all -- --check`
  and `cargo clippy --workspace --all-targets --all-features -- -D warnings`.
- `main`'s accepted features that share the touched code must still pass: the restore
  elision tests (`the_restore_elision_is_opt_in_and_skips_only_an_identical_destination`,
  `an_output_the_record_observes_the_metadata_of_is_never_elided`,
  `the_elided_name_must_still_name_the_descriptor_that_was_read`,
  `a_recorded_deletion_is_never_elided`,
  `without_the_opt_in_an_identical_destination_is_rewritten_as_before`) and the
  adaptive admission tests.
- One new test (Decision C): with `--elide-identical-restore` enabled, a destination
  changed after guard acceptance must not be served through elision.
- The two integration tests' expected reason text and pause boundary must be checked
  against the rebased cache: "changed after it was validated and before it was backed
  up" is the PR's `BackupPlan` message, and `before-planning` is a PR-added boundary
  name that must exist at the new placement.

**Can they run in this container?** Yes for the suite, with stated limits. The container
has `cargo` and `rustc 1.100.1`, `cc 13.3.0`, Linux 7.0.0 x86_64, and `/workspace` on
ext4. Earlier review sessions recorded the PR #87 head run here: `cargo test --workspace`
428 passed / 0 failed / 1 ignored / 28 suites and `linux_integration` 99 passed, with
fmt and strict Clippy exit 0. Those 428 passed and 99 integration passed are previously
recorded PR #87 counters from an earlier review session; nothing was run for this
assessment. The environment is unprivileged (`CapEff: 0`, no readable
Landlock LSM), so Landlock/PROVEN/sandbox capability tests skip here, as they did in
those runs. The merged tree was **not** built or run for this assessment (read-only
order), so whether `main`'s newer tests pass here is not determined.

## 4. Frozen records and already-accepted results

- **Nothing frozen is edited.** The PR touches no file under `research/`, `benchmarks/`
  or fixtures: `git diff --name-only ed18578..fix/...` is exactly the 7 files in §0.
  The P0 campaign raw records (`research/p0/campaign/raw/**`, including
  `revision6-regression`), `research/p0/PROTOCOL.md`, `matrix_v2.json` and the P0
  harness are untouched.
- **Accepted documentation wording it would change.** `docs/P0_F1_PHASE_D_EVIDENCE.md`
  §11.1, §11.2 and §12 (accepted Revision 5 wording, hunks at 853, 878, 891, 958, 977)
  receive the Revision 6 qualifications, and §14–§17 are appended. These are wording
  corrections already accepted earlier in the PR's review history; no recorded number or
  raw evidence file changes.
- **Behaviour changes that would affect already-accepted results if re-run.** The PR
  adds refusals: no observation for an output, conflicting observations, link-count
  difference, state change after validation / before planning / at resequencing /
  before authorization, and an intermediate metadata anchor. The recorded P0-F1
  evidence (binary `d7a137cb` from `143a45a`) stays as recorded; no campaign is re-run
  and no quoted figure changes. Any record that would now be refused is a new
  observation, not an edit to old records.
- **`main`'s accepted features the merge must preserve.** Restore elision (`a17c412`,
  `74c0716`, `3b7dfbd`), adaptive admission with the durable pre-use claim (`0ceaeca`
  …`31b69c1`), PR #99 (`52af4a2`), and the 59 `main` commits in general. The merge does
  not revert them textually; the conflict resolutions in §2 must keep their call shape,
  return type and ordering.
- **Stale counters.** `docs/P0_F1_PHASE_D_EVIDENCE.md` §16.4/§17.5 and the
  `PROJECT_STATE.md` subsections cite 428 passed and 99 integration for head `9b09872`;
  those are not true of any merged head and must be rewritten on rebase.

## 5. Smallest correct next step

**Rebase and re-test; do not leave frozen; do not narrow.**

- *Leave frozen* is not right: the defects the PR fixes are all still present on
  `main` (§1), so freezing would keep live gaps the reviews already accepted as fixes.
- *Narrow* is not right either: every source file carries part of one still-live fix
  (guards: observation; cache: retention and authorization; core: handoff and terminal
  anchor; tests: regressions).
- *Merge as is* is not possible: `git merge-tree` reports content conflicts in
  `cache/lib.rs` and `core/lib.rs`, and the cache API on `main` is a different shape.

The smallest correct step is a rebase of this branch onto `88b6370`, resolving the four
conflict regions with Decisions A and B, adding the Decision C regression, updating the
stale doc counters, and re-running the checks in §3. If a split is wanted for review,
the natural split is: (1) guards observation + cache retention/authorization reworked
against the policy restore, (2) core handoff and terminal anchor, (3) tests and docs.
The result is a new head that needs a fresh review against `main`; the earlier merge
clearance for `9b09872` does not carry over to a rebased tree.

## 6. What could not be determined without running the code

- Whether the merged tree compiles after the conflict resolutions (only the merged text
  and conflict regions were inspected).
- Whether `main`'s newer hit paths (elision, adaptive admission, restore boundary) ever
  reach the restore without a permission-guard observation for an output, or with
  observations that disagree. If they do, the PR's fail-closed rule turns those hits
  into refusals; that is a correctness-preserving outcome but a behaviour and test-count
  change that only running shows.
- Whether the two PR integration tests pass on `main`'s CLI: the JSON fields
  (`kind`, `cache_decision`, `decision_reason`), the two reason strings and the
  `before-planning` pause boundary were not executed.
- Whether the guard probes on `main` record the same set of paths the tests expect for
  the rename-source and deleted-output cases under `main`'s newer records.
- The current workspace test count on `main` and on the merged head (previously
  recorded PR #87 counters from an earlier review session give the PR branch run as
  428 passed / 1 ignored / 28 suites, with `linux_integration` 99 passed; those counters
  were not run for this assessment; `main` has more tests in
  `crates/tracejit-cache/src/lib.rs`: 79 `#[test]` versus 58 on the PR branch).
- Any privileged, Landlock or capability-dependent test result on this host (those
  skip here).

Procedural note: PR #113 was merged before its required independent check had finished.
This later correction does not remove that fact.
