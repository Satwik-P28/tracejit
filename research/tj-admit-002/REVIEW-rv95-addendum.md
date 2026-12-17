# Addendum to rv95 — fresh check of TJ-ADMIT-002 at `6d9810d`

Short addendum. It checks the six blockers of `REVIEW-rv95.md` against the new head. It is not a new
review. Everything below was recomputed from the raw evidence and the analyser at the head.

## Head read-back

`GET /repos/Satwik-P28/tracejit/pulls/95` returns `head.sha =
6d9810d64b8a6ee201186cfe8e2bc318e8a0f6e2`, `head.ref = research/tj-admit-002-cross-host`, `base.sha =
c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3`, `draft: true`, `state: open`, `title = "TJ-ADMIT-002:
Cross-host confirmation fails"`, `commits: 10`, `changed_files: 18`.

sha256 of the blob contents at this head:

| file | blob | sha256 |
| --- | --- | --- |
| `research/tj-admit-002/REPORT.md` | `937cb98b100940c70c21b9315f58fecca18d0604` | `3365fb83c9d02c15d6e82560dd799b74d532b0f7c74065afce1af2682a3ead9e` |
| `research/tj-admit-002/PROTOCOL.md` | `cb2541ede79a037d7a3da73f3187235e040b050b` | `341dddf3131bf4dd4da9fc207bd7cde3b1e2301f5693e951757d436d3e0fcead` |
| `research/tj-admit-002/evidence/analysis.json` | `f39e307c5437a581dd41f519c182e6c87b0cea7e` | `7941006c74b3a9c989e6574e381be88b3cb2b99d4eb32d64d3999ca57816efa3` |

`REPORT.md` and `analysis.json` changed. `PROTOCOL.md` is byte-identical to the version I reviewed
(`341dddf3…`, the freeze plus A1); the protocol was not edited. The three host evidence files are
also byte-identical to the previous head.

## Points

1. **The file list is 18 files, not 10.** The five new commits add the six revised TJ-ADMIT-002 files
   **and a second study, `research/tj-cost-001/` (8 files, 2 commits)**. I did not review TJ-COST-001.
   See point 12.
2. **Blocker 3 (frozen analyser): CLOSED.** `analysis.json` is now the output of the analyser the
   record names. `cea3e608675efb8fc78291ee901374d8b2e6e0da`'s `analyze.py` is the same blob as the
   head's (`63d557ae…`). I ran it on the three evidence files: `analysis.json` and
   `analysis-runtime.json` both regenerate byte-identically (0 diff lines), with the two sha256 values
   in report §11. §8 now lists each deviation with the commit that made it, including the post-run
   `da5dce0` not-measured change. I re-ran the frozen analyser: `same_sign_workloads: 1`, host-b
   `ho-copy-2m` +0.59 % as a measurement, host-b `ho-writer-32m` −226.48 % — exactly as §8.1 states,
   and §8.1 correctly attributes the 217-line count to me, against the previously committed file.
3. **Blocker 4 (mixed aggregation): CLOSED.** All four arms now use one aggregation (`native = 5 D`,
   `always = C + 4 H`, both adaptive arms from the same D, C and H). The four artefact "wins" are
   gone and read **0.00 %**: host-a `ho-copy-2m`, `ho-writer-32m`, `ho-digest-3m` and host-c
   `ho-copy-2m`. The like-for-like counts are stated and correct: host-a **0 wins / 4 ties / 1 loss**
   (`ho-spin-250` −7.42 %), host-b **1 / 1 / 1**, host-c **1 / 2 / 2** (−26.49 %, −115.87 %). I
   checked every cell of the §3 tables against `analysis.json`: no mismatch in any median, class or
   percentage. One nit: host-c `ho-copy-2m` reads **−0.02 %**, not 0.00 %, because of per-round
   rounding, so the §3 sentence "read 0.00 %" is true for six of the seven no-trace rows, not all.
4. **Blocker 5 (criterion 3): CLOSED.** `cross_host()` now counts `win` against `not win`. It records
   `same_win_status_on_valid_hosts: 4 of 5`, `criterion_3_met_on_valid_hosts: true`,
   `same_win_status_on_hosts_that_measured_every_row: 2 of 3`. The report says criterion 3 is met and
   names the failing criteria: **criterion 1 on host-a, host-b and host-c, and criterion 2 on host-b**.
   The "0 of 5" wording survives in exactly one place, the sentence that withdraws it.
5. **Blocker 6 (host-b ceilings): CLOSED.** §5 names `cal-writer-8m`, states `Ineligible` in **all 15
   invocations of all three rounds**, and gives both ceilings: 35.542 / 176.083 / 3.073 ms with the
   row, **6.663 / 21.747 / 3.073 ms** without it, with the note that the hit ceiling falls 81 %. The
   analysis uses the corrected values: `analysis.json` carries both, `skipped_calibration_rows:
   ["cal-writer-8m"]`, and host-b `ho-gzip-1m5` is a loss at −25.37 %.
6. **Blocker 7 (hit minimum): CLOSED as a disclosure, with two residuals — and a correction to my own
   finding.** The record states the contradiction (1,100,000 ns frozen against 919,000 ns shipped),
   says the runs used 919,000, and stores the per-row decisions under both values in
   `analysis.json::borrowed_hit_min_sensitivity`. **My earlier impact sentence was mis-scoped and I
   withdraw it:** I substituted 1.1 ms into the *local* ceilings, whose hit minimum is 3.188 ms; the
   frozen 1,100,000 ns is the *borrowed* constant. On the borrowed arm, host-a changes no decision —
   the author's finding is right. Residuals: (a) the stored sweep is host-a only, and on host-c
   `ho-copy-2m` the borrowed arm does change gate, `SKIPG5` → `SKIPG2`, with the same total and the
   same tie, so "changes no host-a decision" is correct but not "changes no decision"; (b) the frozen
   §4 value is still wrong and can only be read correctly from the report.
7. **Blocker 8 (reproduction): CLOSED.** §11 now names `cea3e60`, runs the analyser there, and states
   the two sha256 values. I ran exactly those two commands: both outputs match the committed files
   byte-for-byte. The section also states that the frozen analyser cannot reproduce either file, where
   its output is recorded, and that the workflow does not pin the measured commit (evidence
   `git_commit` is the only link).
8. **Title and opening sentence: CLOSED.** The title is "TJ-ADMIT-002: Cross-host confirmation
   fails". The first sentence is "The cross-host confirmation failed: the single-host result of
   TJ-ADMIT-001 does not reproduce on other hosts." The answer row names the failing criteria. The
   negative is stated outright, before any evidence.
9. **A1: still exploratory and separate.** §9 is headed "A1, exploratory only", repeats that it is not
   the primary analysis and does not rescue the verdict, and its numbers match `analysis-runtime.json`
   (host-a 1 win / 0 losses, host-b 1 win / 0 losses, host-c 1 win / 1 loss at −55.12 %; criterion 3
   met on the valid hosts; `"reproduces": false`). One pointer would help: A1 in the frozen protocol
   says "no ceiling changes", while the record now corrects host-b's ceiling. The correction lives in
   report §5 and §8.5, not in the frozen amendment, so the two are consistent but a reader can trip.
10. **The negative verdict still holds, and is stronger.** Criterion 1 now fails on **all three**
    hosts (host-a −7.42 %, host-b −25.37 %, host-c −26.49 % and −115.87 %), and criterion 2 fails on
    host-b. `analysis.json` records `hosts_meeting_frozen_criteria: []` and `"reproduces": false`. The
    cached `reproduces` flag is computed from criteria 1 and 2 and criterion 3 on the valid hosts, and
    it is false on those alone.
11. **No rule, threshold or guard was weakened.** `admission_rule.py`, `evaluate_rule.py` and
    `crates/tracejit-core/src/admission_adaptive.rs` are byte-identical to the base commit; nothing
    under `crates/`, `scripts/`, `docs/` or `benchmarks/` changed. `WIN = 0.95` and `LOSS = 1.05` are
    unchanged, and the analyser still applies the rule through the same `decide()` and
    `simulate_local()`. Every analysis change moves the result the other way: four spurious wins
    removed, host-a and host-b each gain a loss, and host-b's corrected ceilings are **tighter**
    (hit 6.663 < 35.542 ms, premium 21.747 < 176.083 ms). The fix does not make the rule look better.
12. **NOTE — the PR now carries a second, unreviewed study.** `research/tj-cost-001/` (8 files:
    protocol, report, two scripts, `analyze_cost.py`, three evidence files) arrived in commits
    `950cfa9` and `1d5d5fc`, before the corrections. It is outside this review and I make no statement
    about it. Merging this PR would merge it unread. Split it out, or bring it for its own review.
13. **NOTE — one JSON field is easy to misread.** `cross_host.per_workload[*].same_win_status` is
    computed only over the hosts that measured the row, so `ho-copy-2m` and `ho-writer-32m` show
    `true` although host-b did not measure them. The report text is careful and correct; the field
    name invites the wrong reading.
14. **Verified unchanged:** the §2 cost tables still reproduce exactly from the raw samples for all
    9 rows × 3 hosts; the three host evidence files are byte-identical to the previous head; the
    protocol blob is unchanged; no REVIEWED or ACCEPTED claim appears; no interval stronger than the
    three-round min–max is claimed.

## What I could not verify

The CI run `49233704347` and its artefacts (still only the committed JSONs, with no timestamp); the
three `tracejit` binary sha256 values (I did not rebuild); that the author's own re-run of the frozen
analyser happened (only that its stated values reproduce here); and anything in `research/tj-cost-001/`.

## Verdict

ACCEPT WITH CHANGES — at head `6d9810d64b8a6ee201186cfe8e2bc318e8a0f6e2`. The TJ-ADMIT-002 record is
accepted: all six blockers are closed, the negative verdict holds and is stronger, and no threshold
moved. The one remaining change is outside the record: remove the unreviewed `research/tj-cost-001/`
study from this PR, or bring it for review.
