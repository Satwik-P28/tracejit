# TJ-P0-INTEGRATION-VERIFY-001: independent review

Separate reviewer review of draft PR #122 on branch
`research/tj-p0-integration-verify-001` at commit
`07d3990310153708d5e7c2aef6485444fa6eefbe`.
The subject under review is the single added file
`research/p0-observation-audit/INTEGRATION-VERIFY.md`. I did not write it and did not
edit it or any author file. The review base is current `main`
`41d1261696af8739fa305d05036d9819dc433ccf`.

This review is static only. No build, test, benchmark, measurement or network work was
run. Zero spend.

## Verdict

**NOT VERIFIED**

## Point findings

1. **CONFIRMED — heads and parent relationship.**
   `41d1261696af8739fa305d05036d9819dc433ccf` resolves. `7e752ac` resolves to
   `7e752ac9ea4960043131505177c896fd433ade2b` with parents
   `6c0e42380788c9f3299dc0faa5e23566f0ee9ac1` and
   `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`. `a919f89` resolves to
   `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062` and is the second parent of `7e752ac`.
   `git merge-base --is-ancestor` exits 0 for `a919f89` and `7e752ac` against `41d1261`.
   Qualification: the record's extra sentence that `a919f89` is also PR #87's GitHub head
   SHA was not checked offline; the local git parent relationship is confirmed.

2. **CONFIRMED — `a919f89` is a real integration.**
   `git show -s` shows parents `9b098723593db333490f68ba1643227ed7bf2b5e` and
   `18491f9d5b0d3d3d2b292736f2d74438f28a6511` (`main` merged into the branch), and the
   commit message records conflicts in `crates/tracejit-cache/src/lib.rs` and
   `crates/tracejit-core/src/lib.rs`. I read `git show --remerge-diff a919f89` directly.
   In the cache file, the conflict markers are replaced by the combined resolution:
   `restore_outputs` keeps the `RestorePolicy` signature, `restore_outputs_authorized`
   takes `RestorePolicy` and returns `RestoreOutcome`, `validate_destinations` and
   `verify_authorized_destinations` run before `restore_validated`, and the elision path
   retains `remaining_validated` and passes it to `restore_materialized`. In the core
   file, the import union keeps `validate_all_observing_destinations` and `Guard`; the
   hit path keeps the durable admission claim, then the test hook, then
   `restore_outputs_authorized` with `RestorePolicy`; it keeps `outcome.elided` and both
   `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` and `TRACEJIT_TEST_ADMISSION_FAIL`. No conflict
   markers remain in `crates/` on current `main`.

3. **CONFIRMED — only documentation changed after integration.**
   `git diff --name-status a919f89..41d1261` reports exactly:

   ```text
   A	research/p0-observation-audit/INTEGRATION-ASSESSMENT.md
   ```

   No production file differs between `a919f89` and current `main`.

4. **CONFIRMED statically, not executed — the three approved integration items are
   present on current `main`.**
   The cited lines match on `41d1261`:
   - Authorization and restore API shape: `crates/tracejit-cache/src/lib.rs:816`,
     `:851`, `:862`, `:871`, `:2071`, `:2088`, `:2425`;
     `crates/tracejit-guards/src/lib.rs:1966`; `crates/tracejit-core/src/lib.rs:1530`
     and `:876`.
   - Hit-path ordering: `crates/tracejit-core/src/lib.rs:776`, `:780`, `:810`, `:827`,
     `:859`, `:875`, `:876`, `:887`; hook at `:144` and `:148`;
     `SUPERVISOR_INSTRUMENTATION` at `:2019`, with the two variables at `:2034` and
     `:2037`.
   - Elided-output regression: `crates/tracejit-cli/tests/linux_integration.rs:2752`
     is `#[test]`, `:2753` is
     `fn an_elided_output_changed_after_guard_acceptance_is_refused()`, the test body
     runs through `:2851`, `:2792` passes `--elide-identical-restore`, `:2815` sets
     `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`, and `:2827`–`:2838` assert the refusal.
     `crates/tracejit-cli/Cargo.toml` has no `[[test]]` override, and
     `.github/workflows/ci.yml:87` selects the whole `linux_integration` target.
   The test could not be run here: neither `cargo` nor `rustc` is installed (searched
   `PATH` and common cargo paths; no local `target` or cargo registry/vendor is present).
   No test result or elapsed time was produced. The quoted PR #87 result in the record
   (`docs/P0_F1_PHASE_D_EVIDENCE.md` §18.1, lines 1816 and 1818) was read statically and
   was not independently executed.

5. **NOT CONFIRMED — the separate-approval finding does not stand as a complete
   verification.**
   Local refs, commit history and tracked files contain no exact independent PR #87
   review artifact: I found no standalone review file, review branch, or commit with a
   reviewer identity, date, reviewed SHA and verdict for PR #87. The existing
   `review/*` branches are for other PRs; `docs/P0_F1_PHASE_D_EVIDENCE.md` §§15–17 record
   review findings and author responses, not a standalone approval artifact.
   However, the merge commit message of `7e752ac` states: "Independent review of the
   integrated head a919f89 returned APPROVE with no blockers. It confirms every
   file-occurrence guard kind records an observation, that reuse is refused when a
   permission observation is missing or conflicting, and that the command still runs and
   produces its correct result." The record under review does not mention this explicit
   approval claim. A merge commit message is an owner-authored claim, not the exact
   review artifact itself (it has no reviewer identity, independent source, or review
   date), so it does not prove that an independent review happened. It does contradict
   the record's unqualified "no independent APPROVE" framing and must be reconciled.
   The record's GitHub API details (review id `6346509267`, the `COMMENTED` Copilot
   review, the absence of an `APPROVED` review, and the `coderabbitai[bot]` comment)
   were not independently checked because network work is outside this work order. I do
   not accept the owner's negative as proof.

## Concrete defect

One concrete defect: record sections 5 and 6 (and the heading "PR #87 review record: no
independent APPROVE") assert a negative without addressing the explicit independent
APPROVE claim in PR #87 merge commit `7e752ac9ea4960043131505177c896fd433ade2b`, and
they rest on GitHub API facts that were not independently verified here. The author file
is not edited; the author or a human reviewer must correct or qualify it.

## Reviewer closing record

- Verdict: **NOT VERIFIED**
- Point 1: CONFIRMED (local git heads and parent relationship; GitHub-head attribution
  not checked offline)
- Point 2: CONFIRMED
- Point 3: CONFIRMED
- Point 4: CONFIRMED statically; test NOT EXECUTED (no Rust toolchain in this
  environment; elapsed time not measured)
- Point 5: NOT CONFIRMED (no exact artifact found locally, but the record omits the
  `APPROVED` claim in merge commit `7e752ac`; the GitHub API negative is unverified)
- Verification mode: STATIC, not executed
- Defect: record sections 5–6 omit the explicit independent APPROVE claim in PR #87
  merge commit `7e752ac` and rely on unverified GitHub API data
- Commit hash: `da01e1e7d458fb7c6c24d09a4ebca2d6a798597f` (commit that adds this report)
- PR number: #123 (draft)
- What a person still has to decide: locate and authenticate the exact independent PR
  #87 review artifact (reviewer identity, date, reviewed head `a919f89`, verdict
  APPROVE) or decide that the merge-commit claim is unsupported; decide whether the
  record needs correction before merge; decide whether static verification of points 1–4
  is sufficient or whether an executed run on a Rust host is required.

---

# Second pass: corrected record, retained CI logs, approval search

Review of corrected branch head `93932b23ee3ffe1bd7cb0d77e5672ebda3a72665` on
`research/tj-p0-integration-verify-001`, still draft PR #122. I did not edit
`research/p0-observation-audit/INTEGRATION-VERIFY.md` or any author file. This pass used
git, file inspection, and retained GitHub Actions and PR metadata only. No build, cargo,
test execution, workflow dispatch, measurement, or new host was used. Zero spend.

## 1. Correction verified — RESOLVED

The correction commit is `79dc84d4338b9cfe4ee8dce70bc7149b910a6751`, with parent
`07d3990310153708d5e7c2aef6485444fa6eefbe`. It changes only
`research/p0-observation-audit/INTEGRATION-VERIFY.md` (13 insertions, 8 deletions in
two hunks, sections 5 and 6). The heading is now exactly:
`## 5. Independent approval asserted; supporting artifact unlocated`.

Section 5 now states that merge commit `7e752ac` asserts an independent review of
`a919f89` returned APPROVE with no blockers, that no corresponding standalone review
artifact has been located, and that the GitHub PR review list contains no APPROVED
review. It says the only issue comment is from `coderabbitai[bot]` and the review
comment list is empty. Section 6's final gap bullet now carries the same assertion and
limit. All of that matches the described correction.

The new head `93932b23ee3ffe1bd7cb0d77e5672ebda3a72665` is a merge of `79dc84d` and
`main` `1ef18bf3e548a75c131ea7d14e80a0c0d4004f02`. The merge adds
`research/p0-observation-audit/INTEGRATION-CORRECTION-CHECK.md` from `main`; that file is
not an edit to the record. Against `main` `1ef18bf`, PR #122 adds only
`INTEGRATION-VERIFY.md`. Sections 1–4 and 7 of the record are byte-identical to
`07d3990`, so all previously confirmed findings remain intact and unaltered in
substance. Nothing changed outside sections 5 and 6 in the record, and no unexpected
change was found.

## 2. Retained CI logs — RESOLVED

GitHub Actions run `49485988546` is workflow `CI`, run number 703, head SHA
`a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, conclusion `success`, completed
`2026-12-15T07:16:48Z`. Its single `validate` job (`152340713313`) completed
`success`. I downloaded the retained run log archive and read the log for the `Tests`
and `Linux integration` steps.

In the `Tests` step, whose command is
`cargo test --locked --workspace --no-fail-fast -- --nocapture`, the log contains:

```text
2026-12-15T07:14:31.1056948Z test an_elided_output_changed_after_guard_acceptance_is_refused ... ok
```

In the `Linux integration` step, whose command is
`cargo test --locked -p tracejit-cli --test linux_integration -- --nocapture --test-threads=1`,
the log contains:

```text
2026-12-15T07:16:09.1606108Z test an_elided_output_changed_after_guard_acceptance_is_refused ... ok
```

The Linux integration summary is
`2026-12-15T07:16:09.1638717Z test result: ok. 101 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 29.64s`.
The log has no `RESULT an_elided_output_changed_after_guard_acceptance_is_refused SKIP`
line. The only `SKIP` result line in the log is
`2026-12-15T07:14:31.1292958Z RESULT compiler-runtime-guard SKIP unaudited build c08d1da1aece6162603ca65868979383a17a3db7`.
Thus the elided-output regression test executed and passed in both the workspace test
step and the Linux integration step. It did not take its host-dependent skip branch and
was not reported as ignored. This is retained-log evidence, not a test run by this
reviewer.

## 3. Independent approval search — RESOLVED

The owner's finding is confirmed from the independent search:

- PR #87 reviews: one review, id `6346509267`, user
  `copilot-pull-request-reviewer[bot]`, state `COMMENTED`, commit
  `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, submitted `2026-12-15T07:40:28Z`; its
  body reports insufficient remaining quota. There is no `APPROVED` review.
- PR #87 issue comments: one `coderabbitai[bot]` comment, which says automatic reviews
  are skipped for a repository below the star threshold. PR #87 review comments: zero.
- Tags: `v0.1.0`, `v0.1.1`, `v0.2.0-beta.1`, `v0.3.0-beta.1`; none points at `a919f89`.
- Branches and files: the bounded branch list has no PR #87 approval branch; the PR
  branch `fix/r5-b1-b2-b3-admission-binding` points at `a919f89`, and the `review/*`
  branches belong to other PRs. Repository code search for `a919f89` returns only
  `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`, which mentions the SHA, and
  code search for `"APPROVE with no blockers"` returns no files. Local refs and history
  find the assertion only in merge commit `7e752ac` and in later records discussing it.
- No exact standalone independent PR #87 review artifact (reviewer identity, date,
  reviewed head, and verdict) was located. The owner's negative finding stands.

## Second-pass closing record

- Verdict: **VERIFIED_WITH_LIMITS**
- Point 1 (correction): RESOLVED
- Point 2 (retained CI logs): RESOLVED — regression test executed and passed in both
  logged steps; no skip or ignore
- Point 3 (approval search): RESOLVED — owner's finding confirmed; no exact standalone
  review artifact located
- Verification mode: STATIC / retained-log review; no build, cargo, test execution,
  workflow dispatch, or measurement was run by this reviewer
- Limit: the merge commit `7e752ac` assertion of independent APPROVE remains without an
  exact supporting artifact; the executed evidence is the retained CI log at `a919f89`,
  not a new run on this host
- PR: #123 (draft)
- What a person still has to decide: whether the merge-commit assertion is acceptable
  for the PR #87 record without a standalone approval artifact, and whether to merge
  corrected PR #122.
