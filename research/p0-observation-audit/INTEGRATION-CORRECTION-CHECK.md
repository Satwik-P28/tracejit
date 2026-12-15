# Check of PR #120 documentation correction (read-only)

Verdict: **ACCEPT**

This check covers only PR #120's correction to
`research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`. It does not approve PR #87
and does not decide any process consequence.

## Scope checked

- PR #120, branch `research/p0-assessment-pr87-head-correction`, head
  `d577e70cd2425ef8d80e15ab62c86c5c07037669`, parent
  `7e752ac9ea4960043131505177c896fd433ade2b` (current `main`).
- GitHub metadata: open PR, not draft, 1 commit, 1 changed file.
- Local git objects and metadata fetched from `origin`. No author file was edited.
- No build, test, cargo command, measurement, benchmark or merge simulation was run.
  No test count was re-run or restated. Zero spend.

## Point check

1. **Line 12 branch-head claim: fixed.**
   The row now calls `9b098723593db333490f68ba1643227ed7bf2b5e` the PR #87 head at the
   assessment snapshot. It states that the branch later advanced to
   `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, which was merged into `main` as
   `7e752ac9ea4960043131505177c896fd433ade2b`, and that the conflict analysis, commit
   counts and test-count references concern the original snapshot, not the integrated
   revision.
   - `9b098723593db333490f68ba1643227ed7bf2b5e` resolves to a real commit
     (`P0-F1: correct the control and collector wording in section 17`).
   - `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062` resolves to a real commit. It is the
     PR #87 GitHub head and the tip of `fix/r5-b1-b2-b3-admission-binding`. Its first
     parent is `9b09872`, and it is a descendant of `9b09872`.
   - `7e752ac9ea4960043131505177c896fd433ade2b` resolves to a real commit and is the
     current `origin/main` tip. It is a merge commit with parents
     `6c0e42380788c9f3299dc0faa5e23566f0ee9ac1` and
     `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`. Thus `a919f89` is the real head that
     entered `main` as `7e752ac`. PR #87 metadata also reports head `a919f89` and merge
     commit `7e752ac`.
2. **Opening paragraph historical `main`: fixed.**
   The opening now reads: "This assessment checks PR #87 against `main` as it was at
   the time of the assessment (`88b6370`), not `main` today." The commit `88b6370`
   resolves to a real commit (`Add BLOCKER-AUDIT for TJ-ECON-001 (#111)`). The existing
   snapshot row for `Current main` is unchanged.
3. **Closing procedural paragraph: fixed.**
   The file now ends with: "Procedural note: PR #113 was merged before its required
   independent check had finished. This later correction does not remove that fact."
   The paragraph states the timing fact and does not name or blame a person and does
   not speculate. GitHub metadata supports the timing: PR #113 was merged at
   `2026-12-15T07:26:13Z`, and PR #119 ("Add independent repair check for PR #113
   integration assessment") was created later, at `2026-12-15T14:07:34Z`.
4. **Nothing else changed: fixed.**
   The full diff from `7e752ac` to `d577e70` changes one file:
   `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`, with 6 insertions and
   2 deletions. The diff has three hunks only: the opening sentence, the line 12 table
   row and the new closing paragraph. The tree has the same 1892 file paths at both
   commits, and no file is added. All other findings, counts and conflict descriptions
   are untouched by the diff. No code, test, fixture or workflow file changed.

## New defect

None found.

## Limits

This check used git objects and GitHub metadata only. It did not re-run the assessment's
test counts, merge simulation or conflict count. It did not verify the historical
assessment beyond the four points above. It did not merge PR #120, mark it ready,
force-push or delete branches.

## What a person still has to decide

- Whether to merge PR #120.
- Separately, the substantive decisions from the assessment remain open: how to rebase
  and re-test PR #87 on the integrated revision, the authorization/restore API shape
  (Decision A), the hit-path ordering (Decision B), and the new elided-output
  regression (Decision C).
- How to handle the procedural lapse recorded for PR #113; this correction reports it
  but does not set a process remedy.

Note: the closing list of outstanding integration decisions above is historical. This
check checked the documentation, not the later integration. PR #87 records the
implementation and testing of those items at the branch head
`a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`. This documentation check does not itself
independently certify that implementation.
