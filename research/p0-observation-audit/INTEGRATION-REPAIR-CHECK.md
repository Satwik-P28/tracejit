# Independent check of the PR #113 integration-assessment repair

## Verdict

**REJECT**

## Target and scope

- PR #113, branch `research/p0-integration-assessment`
- Commit `171d54a61f09cc84b630c9e89e7da573c36ec3c7`
- Parent `b3eecdfef5981d8606e1b26d37b1d64ddb57044d`
- Changed file: `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md` only
- Check type: read-only git inspection. No build, test, cargo, measurement or benchmark was run. Zero spend.

Live PR metadata observed during this check: PR #113 is closed and merged, not an open draft
(head `171d54a`, merge commit `6c0e423`, merged 2026-12-15T07:26:13Z). PR #87 is also merged
(head `a919f89`, merge commit `7e752ac`). This check changed neither PR and edited no
author file.

## Commit and diff integrity

- `171d54a61f09cc84b630c9e89e7da573c36ec3c7` has one parent, exactly
  `b3eecdfef5981d8606e1b26d37b1d64ddb57044d`.
- `git diff-tree --name-status -r` lists one file:
  `M research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`.
- The diff is +11 / -7 lines in five hunks, all in that Markdown document. `git diff --check`
  is clean.
- The diff contains no code, test, fixture or workflow change. Nothing requires a build or
  run to check this commit.
- All changed lines belong to the three requested repairs: the line 12 hash, the snapshot
  qualifier on lines 13 and 15, and the counter qualification on lines 226–230 and 297–300.
  No other passage was silently changed. No threshold, count, disposition or conclusion was
  altered.

## Point-by-point result

### 1. Full hash, real commit, branch head and short prefix — NOT FIXED

- Line 12 now reads
  `9b098723593db333490f68ba1643227ed7bf2b5e`. This is a real commit object
  (`git cat-file -t` returns `commit`), with subject
  `P0-F1: correct the control and collector wording in section 17`.
- That commit is **not the head** of `fix/r5-b1-b2-b3-admission-binding`. The branch head,
  both locally and on `origin` (`git ls-remote`), is
  `a919f8987b1ca19e0b9bd7a5dbdf5de902f07062`, a merge of
  `18491f9d5b0d3d3d2b292736f2d74438f28a6511` into the branch. PR #87's API head is also
  `a919f89`. `9b09872` is the first parent of `a919f89` (its previous head), and
  `git rev-list --count 9b09872..a919f89` is 69 because the head merge brings in `18491f9`
  and its history. Line 12 still labels `9b09872` as the PR #87 head of that branch, with
  no snapshot qualifier.
- The short form `9b09872` remains at line 15, line 260 and line 281 in the repaired file,
  not at lines 15, 258 and 279. The two lines inserted in the section 3 counter block shift
  the later line numbers by two. All three short forms are correct prefixes of the full hash
  and resolve to the same commit.

### 2. Earlier counters read as previous PR #87 counters, not this assessment — FIXED

- Lines 226–230 now say the PR #87 head was run in earlier review sessions, and add:
  "Those 428 passed and 99 integration passed are previously recorded PR #87 counters from
  an earlier review session; nothing was run for this assessment."
- Lines 297–300 now say: "previously recorded PR #87 counters from an earlier review session
  give the PR branch run as 428 passed / 1 ignored / 28 suites, with `linux_integration` 99
  passed; those counters were not run for this assessment".
- The counts `428 passed`, `0 failed`, `1 ignored`, `28 suites` and `99 integration passed`
  are unchanged. The text now plainly attributes them to an earlier review session and not
  to work run for this assessment.

### 3. Snapshot qualifier for `88b6370` and 68 behind `18491f9` — FIXED

- Line 13 now reads `Current main (snapshot at 88b6370 only; main has since moved to
  18491f9)` before the `88b6370` value.
- Line 15 now reads `10 ahead of the merge base, **59 behind** origin/main at that 88b6370
  snapshot (git rev-list --count 9b09872..88b6370); against 18491f9 the count is **68
  behind** (git rev-list --count 9b09872..18491f9)`.
- The figures are confirmed: merge base `ed18578`; `git rev-list --count ed18578..9b09872`
  is 10; `git rev-list --count 9b09872..88b6370` is 59; and
  `git rev-list --count 9b09872..18491f9` is 68. No numeric value was changed or lost.

### 4. No other passage, count, disposition, conclusion or code change — VERIFIED

The five diff hunks contain only the three repairs above. No threshold, count, disposition
or conclusion differs from the parent. The newly added snapshot and counter qualifiers are
supported by git. The false line 12 head label is not introduced by this repair; it is a
pre-existing label that the repair failed to qualify or correct, and it remains blocking
under point 1.

## New defects found

1. **Blocking: the branch-head claim remains false.** `9b09872…` resolves, but the current
   head of `fix/r5-b1-b2-b3-admission-binding` is `a919f89…`. The repaired record still
   calls `9b09872…` the PR #87 head without a snapshot qualifier.
2. **Secondary: the short-form line positions moved.** The requested line positions 258 and
   279 are now lines 260 and 281, because the counter edits add two lines before section 4.

## What a person still has to decide

1. How to correct line 12: qualify `9b09872…` as the PR #87 head at the assessment snapshot
   and record that the branch later moved to `a919f89…` (merged as `7e752ac`), or redo the
   assessment against the current head. Changing only the hash to `a919f89…` would
   invalidate the recorded merge simulation and counts, which were made for `9b09872`.
2. Whether the exact line positions 258 and 279 are required for the three short references;
   the content is present at lines 15, 260 and 281.
3. Whether a follow-up correction is needed now that PR #113 is already merged and current
   `main` is `7e752ac` (not `88b6370` or `18491f9`), including whether to refresh or retire
   the assessment snapshot.

## Point status

- Point 1 (full hash, real commit, branch head, short prefix and line positions):
  **NOT FIXED**
- Point 2 (earlier counters qualified as previously recorded PR #87 counters from an earlier
  review session, not run for this assessment): **FIXED**
- Point 3 (`88b6370` snapshot qualifier and 68 behind at `18491f9`): **FIXED**
- No other passage changed; no threshold, count, disposition or conclusion altered; no
  code, test, fixture or workflow change: **VERIFIED**
- Nothing required to be built or run for this check: **CONFIRMED** (Markdown-only diff; no
  build, test, cargo, measurement or benchmark was run; zero spend)
