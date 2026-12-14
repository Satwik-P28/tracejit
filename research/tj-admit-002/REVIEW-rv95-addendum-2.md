# rv95 — second addendum: scope cleanup commit `354c7a9`

Reviewer: rv95 (independent). Date: 2026-12-14.
Scope: one commit, `354c7a9533be9bb65292f3dcdfc450f971a20231`, "Keep TJ-COST-001 out of the TJ-ADMIT-002 record", on top of the accepted head `6d9810d64b8a6ee201186cfe8e2bc318e8a0f6e2`.
This is not a new review. It checks one small change. Everything else in `REVIEW-rv95.md` and `REVIEW-rv95-addendum.md` stands.

## 1. The new head is one normal commit on top of the accepted head

- `354c7a9533be9bb65292f3dcdfc450f971a20231`, full sha as given.
- Parent: `6d9810d64b8a6ee201186cfe8e2bc318e8a0f6e2` only. Not a merge, not a rewrite.
- `compare/6d9810d...354c7a9`: `ahead_by: 1`, `behind_by: 0`, `total_commits: 1`. So `6d9810d` is an ancestor. Nothing reviewed was reverted or amended.
- PR #95 is still open and still a draft. Base is still `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3`.

## 2. PR #95 now carries only the TJ-ADMIT-002 work

File list of PR #95 at `354c7a9`: 10 files, +19807 −0. That is the same count and the same additions total as the accepted head.

- `.github/workflows/tj-admit-002.yml`
- `research/tj-admit-002/PROTOCOL.md`
- `research/tj-admit-002/REPORT.md`
- `research/tj-admit-002/analyze.py`
- `research/tj-admit-002/evidence/analysis-runtime.json`
- `research/tj-admit-002/evidence/analysis.json`
- `research/tj-admit-002/evidence/host-a.json`
- `research/tj-admit-002/evidence/host-b.json`
- `research/tj-admit-002/evidence/host-c.json`
- `research/tj-admit-002/measure_host.py`

No `research/tj-cost-001/` path appears in the list. No `research/tj-cost-001/` path exists in the tree at `354c7a9`. This closes the one open item of the first addendum (its point 14).

The study is not lost. PR #96 ("TJ-COST-001: host-independent cost estimation…", head `e2af573`, open) still lists all eight `research/tj-cost-001/` files. I checked the file list only. I did not read PR #96's content.

## 3. The three accepted artefact hashes are unchanged

sha256 of the file contents at `354c7a9`, and the git blob shas at both heads:

| Path | sha256 at `354c7a9` | blob at `6d9810d` | blob at `354c7a9` |
|---|---|---|---|
| `research/tj-admit-002/REPORT.md` | `3365fb83c9d02c15d6e82560dd799b74d532b0f7c74065afce1af2682a3ead9e` | `937cb98b100940c70c21b9315f58fecca18d0604` | same |
| `research/tj-admit-002/PROTOCOL.md` | `341dddf3131bf4dd4da9fc207bd7cde3b1e2301f5693e951757d436d3e0fcead` | `cb2541ede79a037d7a3da73f3187235e040b050b` | same |
| `research/tj-admit-002/evidence/analysis.json` | `7941006c74b3a9c989e6574e381be88b3cb2b99d4eb32d64d3999ca57816efa3` | `f39e307c5437a581dd41f519c182e6c87b0cea7e` | same |

The three sha256 values match the accepted head exactly. So do the other seven files: `analyze.py` `63d557ae…`, `measure_host.py` `0479ac16…`, `analysis-runtime.json` `558d6ed4…`, `host-a.json` `e7e92d88…`, `host-b.json` `f4412636…`, `host-c.json` `9dd1a682…`, workflow `4bb8cfee…`. Every TJ-ADMIT-002 path is byte-identical to `6d9810d`. The negative verdict therefore transfers to `354c7a9` without a new measurement.

## 4. The removal commit changes nothing else

`git diff --name-status 6d9810d 354c7a9` gives eight lines. All eight are `D` (deleted) and all eight start with `research/tj-cost-001/`:

`PROTOCOL.md`, `REPORT.md`, `analyze_cost.py`, `evidence/analysis.json`, `evidence/features.json`, `evidence/gzip-cold-diagnostic.json`, `features.py`, `remeasure_gzip_cold.py`.

No other path is added, changed or deleted. The API reports the same eight, each `removed`, +0 lines added. The commit message says "No TJ-ADMIT-002 file changes", and the tree agrees.

## 5. What I could not verify

- CI. I cannot read the run logs or artefacts, so I cannot say whether CI passed at `354c7a9`.
- The author's local branch. I read the pushed refs only.
- The content of PR #96. I checked its file list, not its record.

## Verdict

**ACCEPT — at head `354c7a9533be9bb65292f3dcdfc450f971a20231`.** One normal commit on top of the accepted head removes only `research/tj-cost-001/`. The three accepted hashes are unchanged, no TJ-ADMIT-002 file moved, and the earlier six blockers and the negative verdict still hold as recorded for `6d9810d`. With that scope item now closed, I have no remaining change to request for this PR.
