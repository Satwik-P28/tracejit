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
