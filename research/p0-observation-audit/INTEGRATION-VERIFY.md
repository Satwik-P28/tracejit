# TJ-P0-INTEGRATION-VERIFY-001: integration record

Read-only verification of PR #87 on `main`, recorded on branch
`research/tj-p0-integration-verify-001` (base `41d1261696af8739fa305d05036d9819dc433ccf`).
No build, test, measurement or production edit was made for this record. This record
collects static evidence from git and files on current `main`, and quotes one existing
executed report separately. It gives no final verdict.

## 1. Heads read

| Item | SHA | Note |
| --- | --- | --- |
| `main` head read | `41d1261696af8739fa305d05036d9819dc433ccf` | From `git fetch origin main` (`FETCH_HEAD`), 2026-12-15. The local tracking ref `origin/main` was stale at `88b6370` before the fetch. |
| PR #87 merge commit on `main` | `7e752ac9ea4960043131505177c896fd433ade2b` | Parents: `6c0e42380788c9f3299dc0faa5e23566f0ee9ac1` (`main`) and `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062` (PR branch head). |
| PR #87 branch head merged | `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062` | Second parent of `7e752ac`. Also PR #87's GitHub head SHA. |

Ancestry checks (`git merge-base --is-ancestor`) confirm that `a919f89`, `7e752ac` and
`41d1261` are all ancestors of fetched `main` `41d1261`.

## 2. `a919f89` is a real integration

`a919f8987b1ca19e0b9bd7a5dbdf5de902f07062` is a merge commit with two parents:

- first parent `9b098723593db333490f68ba1643227ed7bf2b5e` (PR #87 branch before the merge);
- second parent `18491f9d5b0d3d3d2b292736f2d74438f28a6511` (`main` merged into the branch).

Its commit message records conflicts in `crates/tracejit-cache/src/lib.rs` and
`crates/tracejit-core/src/lib.rs`. The resolutions, checked with
`git show --remerge-diff a919f89`, are:

- **`crates/tracejit-cache/src/lib.rs`:** kept the PR's validation-and-retention flow
  (`validate_destinations` → `restore_validated`) and combined it with `main`'s
  `RestorePolicy`/`RestoreOutcome` elision flow. `restore_outputs` keeps the policy
  signature. `restore_outputs_authorized` takes `RestorePolicy` and returns
  `RestoreOutcome`. `verify_authorized_destinations` runs before the elision decision.
  `restore_validated` takes the retained `ValidatedDestination` list and the policy; it
  tracks `remaining_validated` and passes it to `restore_materialized(outputs, validated)`.
  `ValidatedDestination` gained `#[derive(Clone, Debug)]`. Existing cache tests were
  updated to pass `RestorePolicy::default()`.
- **`crates/tracejit-core/src/lib.rs`:** kept the union of both import lists, including
  `validate_all_observing_destinations` and `Guard`. On the hit path, kept `main`'s
  durable adaptive-admission claim (`begin_admission_evaluation`), placed
  `maybe_test_mutate_after_guard_acceptance` after that claim and before the restore, and
  called `restore_outputs_authorized(&candidate.outputs, &authorized, RestorePolicy { ... })`.
  Kept `outcome.elided`. `SUPERVISOR_INSTRUMENTATION` contains both
  `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` and `TRACEJIT_TEST_ADMISSION_FAIL`.

The merge commit also added the elision-authorization regression test and updated
`docs/P0_F1_PHASE_D_EVIDENCE.md` §18 and `PROJECT_STATE.md`.

### File list between `a919f89` and current `main`

`git diff --name-status a919f8987b1ca19e0b9bd7a5dbdf5de902f07062 41d1261696af8739fa305d05036d9819dc433ccf`:

```text
A	research/p0-observation-audit/INTEGRATION-ASSESSMENT.md
```

Only one documentation file changed after `a919f89`. No production file differs between
`a919f89` and current `main` (`41d1261`).

## 3. Previously approved integration items on current `main`

The three approved items are Decisions A, B and C in
`docs/P0_F1_PHASE_D_EVIDENCE.md` §18 (lines 1782–1803) and
`PROJECT_STATE.md` lines 893–908.

### (a) Authorization and restore API shape

**Evidence type: static (file and line). Executed evidence: none in this work order.**

- `crates/tracejit-cache/src/lib.rs:816` — `pub fn restore_outputs(&self, outputs: &[OutputArtifact], policy: RestorePolicy<'_>) -> Result<RestoreOutcome, CacheError>` is preserved.
- `crates/tracejit-cache/src/lib.rs:851` — `pub fn restore_outputs_authorized(&self, outputs: &[OutputArtifact], authorized: &[AuthorizedDestination], policy: RestorePolicy<'_>) -> Result<RestoreOutcome, CacheError>`.
- `crates/tracejit-cache/src/lib.rs:862` — `verify_authorized_destinations(&validated, authorized)?;` runs before `restore_validated` (the elision decision starts at line 877).
- `crates/tracejit-cache/src/lib.rs:871` — `fn restore_validated(...)` takes the validated destinations and `RestorePolicy`.
- `crates/tracejit-cache/src/lib.rs:2071` — `fn validate_destinations`; `:2088` — `fn verify_authorized_destinations`; `:2425` — `pub struct AuthorizedDestination`.
- `crates/tracejit-guards/src/lib.rs:1966` — `pub fn validate_all_observing_destinations`.
- `crates/tracejit-core/src/lib.rs:1530` — `fn authorized_destinations`; `:876` — call to `cache.restore_outputs_authorized`.

### (b) Hit-path ordering

**Evidence type: static (file and line). Executed evidence: none in this work order.**

In `crates/tracejit-core/src/lib.rs` on current `main`, the hit path is in this order:

1. `:776` — `validate_all_observing_destinations(&candidate.guards, options.guard_mode)` (one guard pass that collects destination states).
2. `:780` — `reuse_hit::GuardsPassed::admit(guards)`.
3. `:810` — `authorized_destinations(&candidate.outputs, &observed_destinations)` (refusal continues with retrace on error).
4. `:827` — `observed_output_metadata` construction for elision.
5. `:859` — `cache.begin_admission_evaluation(lookup_key)` (durable adaptive-admission claim).
6. `:875` — `toctou::maybe_test_mutate_after_guard_acceptance()`.
7. `:876` — `cache.restore_outputs_authorized(&candidate.outputs, &authorized, RestorePolicy { elide_identical: options.elide_identical_restore, observed_metadata_paths: &observed_output_metadata })`.
8. `:887` — `phases.elided_outputs = outcome.elided;` in the `Ok(outcome)` arm.

Supporting details: the hook implementation is at `crates/tracejit-core/src/lib.rs:144` and reads `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` at `:148`; `SUPERVISOR_INSTRUMENTATION` is at `:2019` and contains `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` at `:2034` and `TRACEJIT_TEST_ADMISSION_FAIL` at `:2037`.

### (c) Elided-output regression test

**Static evidence (file and line):**

- `crates/tracejit-cli/tests/linux_integration.rs:2752` — `#[test]`.
- `crates/tracejit-cli/tests/linux_integration.rs:2753` — `fn an_elided_output_changed_after_guard_acceptance_is_refused()`.
- `:2754–:2757` — host guard: the test prints a `RESULT ... SKIP` line and returns if `output_filesystem_is_verifiable()` is false.
- `:2792` — the warm run passes `--elide-identical-restore`; `:2815` — it sets `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`; `:2827–:2838` — it asserts the result is not `Reused`, the cache decision is `Executed`, and the reason contains `"after the permission guards authorized reuse"`.

**How the test is selected from the test configuration:** it is an ordinary `#[test]` in the Cargo integration test target `linux_integration`, auto-discovered from the file under `crates/tracejit-cli/tests/`. `crates/tracejit-cli/Cargo.toml` declares only `[[bin]]` and has no `[[test]]` override. The hosted CI selects the whole target in `.github/workflows/ci.yml:87`:

```text
cargo test --locked -p tracejit-cli --test linux_integration -- --nocapture --test-threads=1
```

The release workflow also runs the target at `.github/workflows/release-build.yml:35` (`cargo test -p tracejit-cli --test linux_integration -- --nocapture`), and the PR template lists it at `.github/PULL_REQUEST_TEMPLATE.md:16`. No configuration selects this test alone; it runs as part of the `linux_integration` target.

**Existing executed record (not run for this work order):**

- PR #87 body, "Integration with `main` `18491f9`" section (GitHub PR #87): "Integrated head checks: ... `cargo test --workspace` 485 passed, 0 failed, 1 ignored, 29 suites; `cargo test -p tracejit-cli --test linux_integration -- --nocapture` 101 passed, 0 failed. All 14 existing PR regressions, the new elision-authorization regression, `main`'s elision tests and adaptive-admission tests passed." The same PR body states: "One unit test skipped its unaudited-assembler check; no privileged or Landlock skip occurred (seccomp and Landlock ABI 3+ were available)."
- `docs/P0_F1_PHASE_D_EVIDENCE.md` §18.1, line 1816: `| cargo test -p tracejit-cli --test linux_integration (--nocapture) | 101 passed, 0 failed, 0 ignored |`; line 1818: `| New elision-authorization regression | passed |`.

These quotations are from existing records on the integrated head `a919f89`. They are not a run made by this work order, and no raw CI log was opened.

## 4. Static vs executed evidence summary

| Item | Static file-and-line evidence on `main` `41d1261` | Executed evidence |
| --- | --- | --- |
| (a) Authorization and restore API shape | Yes: cache/lib.rs:816, 851, 862, 871, 2071, 2088, 2425; guards/lib.rs:1966; core/lib.rs:876, 1530 | None recorded by this work order |
| (b) Hit-path ordering | Yes: core/lib.rs:776, 780, 810, 827, 859, 875, 876, 887; hooks at 144, 148, 2034, 2037 | None recorded by this work order |
| (c) Elided-output regression test | Yes: linux_integration.rs:2752–2753 (full test 2752–2851), CI selection ci.yml:87 | Existing PR #87 report only: the new regression passed and `linux_integration` reported 101 passed, 0 failed. Not run here. |

## 5. Independent approval asserted; supporting artifact unlocated

Merge commit 7e752ac asserts that an independent review of a919f89 returned APPROVE with no blockers. No corresponding standalone review artifact has been located. The GitHub PR review list contains no APPROVED review.

The GitHub review list for PR #87 (`https://api.github.com/repos/Satwik-P28/tracejit/pulls/87/reviews`)
contains one review:

- review id `6346509267`, user `copilot-pull-request-reviewer[bot]`, state `COMMENTED`, commit `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, submitted `2026-12-15T07:40:28Z`; its body says Copilot could not review because the requester had insufficient remaining quota.

There is no review with state `APPROVED`. The only PR #87 issue comment is from
`coderabbitai[bot]`, and the review comment list is empty.

The bounded search checked the PR #87 review list, issue comments and review comments,
and remote branches, tags and repository files for an approval artifact. The branch
`research/tj-p0-integration-verify-001-review` (`ae9ce72`) carries a review of draft
PR #122, not an approval of `a919f89`. The standalone approval artifact was not located.

What is needed to identify the separate approval artifact: the exact review artifact must be
named, with (1) its source (URL or committed file/record), (2) reviewer identity, (3) the
commit SHA that was reviewed (`a919f89`, `9b09872` pre-merge head, or `7e752ac` as
merged), (4) the verdict (`APPROVED` or equivalent written decision), and (5) the date. If
the approval is a review on another PR, a committed review record, or a chat/issue
artifact outside PR #87, that artifact must be produced.

## 6. Defects found and scope limits

No concrete defect was found in the three items above by static inspection. This is not a
final verdict and does not establish runtime behaviour.

Gaps in this evidence:

- No build or test was run on current `main` `41d1261` for this record. The production
  files are identical to `a919f89` (only `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`
  was added after `a919f89`), but that identity is git evidence, not an executed check.
- The PR #87 test result is quoted from the PR body and `docs/P0_F1_PHASE_D_EVIDENCE.md`
  §18.1; no raw CI log or artifact was read.
- The test has a host-dependent skip branch at `linux_integration.rs:2754–2757`. The PR
  body says no privileged or Landlock skip occurred on its host, but this host was not
  tested here.
- Merge commit `7e752ac` asserts that an independent review of `a919f89` returned APPROVE with no blockers. No corresponding standalone review artifact has been located. The GitHub PR review list contains no APPROVED review.

## 7. What the reviewer must check independently

1. Confirm fetched `main` head and the three commits (`41d1261`, `7e752ac`, `a919f89`),
   and re-run `git diff --name-status a919f89 41d1261` to confirm only documentation
   changed.
2. Inspect the conflict-resolution claim in `a919f89` with `git show --remerge-diff a919f89`
   and verify both conflict files.
3. Inspect the cited lines on current `main` for (a), (b) and (c), and confirm no later
   edit changed them.
4. Decide whether static evidence plus the existing PR #87 report is sufficient, or run
   `cargo test -p tracejit-cli --test linux_integration` (and the workspace suite) on
   current `main` and check that `an_elided_output_changed_after_guard_acceptance_is_refused`
   reports `ok` rather than `SKIP`.
5. Check the GitHub review list and locate or reject the separate approval claim; an
   independent `APPROVED` review or other exact approval artifact must be identified.
