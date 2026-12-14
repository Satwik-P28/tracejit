# TJ-COST-001 — final check of the reframed head `3b97aae`

Independent check of draft PR #96 at `3b97aae446dc6872a06e5f10fac4496ee00443c2`, base
`main` `8d9077009672c159029c2bf7d90165c063492e80` (PR #95 merged). Zero spend. No author file
edited, no merge.

1. **The framing matches the ruling.** The title, the report's status block and the PR body all
   say "retrospective exploratory analysis, not prospective confirmation". The three required
   statements are in REPORT §0: the protocol postdates its own data (labels at `8c2dc9b`, four
   commits before the freeze at `950cfa9`, so it is "not a pre-registration of the hypothesis"),
   the label construction was underspecified, and the acceptance threshold was ambiguous. I found
   no prospective-confirmation language in the report, the title or the PR body. The only
   "frozen before" left is PROTOCOL's status header ("before any run of this study"). That is true
   of this study's own runs, and A1 in the same file corrects it in plain words: "This protocol
   does not precede its labels."

2. **All three constructions are present, with units and denominators.** REPORT §1 gives the unit
   and the `D` sample for each, and marks `wall-native-D` **primary**; §4 gives per-rotation rows,
   row agreement and workload agreement with their denominators. The commit that reframes also
   names the same primary: `evidence/analysis.json` has `primary_construction: wall-native-D`,
   three constructions with `unit`, 102 rows each and 72 TJ-ADMIT-002 rows.

3. **"No rotation passes under the primary construction" is true from the numbers.** Primary row
   accuracy is 74.1 %, 50.0 % and 63.2 %, all below 0.75, so both gate readings fail in every
   rotation. The alternatives are not presented as generalisability: §4 has an explicit paragraph
   that they change only the unit and the direct-cost sample on the same exposed rows, and that a
   grade moving from 50 % to 100 % on one host is "a statement about the choice, not evidence
   about other hosts". The status block and the Answer row say the same.

4. **The PR carries only the study, and the merge dropped nothing.** The diff from `8d9077` is
   eight added paths, all under `research/tj-cost-001/`, +7743/−0, with no TJ-ADMIT-002 path and
   no `src/`, `Cargo.*`, `scripts/` or workflow path. The merge commit `327c548` has the same eight
   blobs as its branch parent `39166df`; its diff against `8d9077` is those eight additions and
   nothing else, so it removed nothing from `main`. All eight paths are present at `3b97aae`.
   The merge does bring `main`'s own revision of four TJ-ADMIT-002 files into the branch history,
   because those files differ between the two parents. At the merge they equal `main`'s copies,
   so nothing of `main` was reverted, and the PR's file list still has no TJ-ADMIT-002 path.

5. **The three blockers:**
   - *Stated units and denominators:* closed (item 2).
   - *Row accounting:* closed in the report. REPORT §2 gives 111 candidates, 9 dropped, 102 kept,
     `81 − 9 + 30 = 102`, names the three host-b workloads and prints their decision and reasons;
     `analysis.json` has `dropped_rows` with nine entries and `row_accounting` with the same
     arithmetic. But PROTOCOL §2 still says "host-b's two output-file rows". That frozen sentence
     was not amended, so the record carries the old, wrong count in one place.
   - *Gate stated per rotation:* closed in the report. REPORT §4 prints both readings for all
     nine cells and states which reading the verdict uses. But PROTOCOL §10 A1 still says "Under
     the literal count all three rotations pass the workload gate; under the fraction none does."
     That is false for the primary construction (rotation 2: literal 3 of 6, so it fails) and for
     `wall-adaptive-D` (fraction 8/9 and 6/6 pass). REPORT §4 gives the correct per-rotation
     statement, so the protocol amendment and the report now contradict each other.

6. **One more residual defect, unchanged.** In `analysis.json`, the primary construction's
   `unstable_same_host` holds five entries and is not the crossing list of REPORT §6. It includes
   `tj2:cal-writer-8m` (4.838–54.988, never crosses) and omits `tj2:ho-gzip-1m5` on host-c, which
   §6 lists as a crossing. The name says "unstable"; the content is a largest-move list; §6 is a
   crossing list. The two do not agree.

7. **No number changed except by the reframing, and no holdout was retuned.** The commits
   `39166df` and `3b97aae` change prose only: the title, the status block, the Answer row, one
   added paragraph and the protocol blob/sha pointer. `analysis.json`, `analyze_cost.py`,
   `features.py`, `features.json` and `gzip-cold-diagnostic.json` are byte-identical blobs across
   `e2af573`, `39166df`, `327c548` and `3b97aae`. The rotations, features, cut and thresholds are
   the same. No product code changed.

8. **The merge conflicts are explained, and the resolution is correct.** The merge base of
   `39166df` and `8d9077` is `1d5d5fc`, an earlier head of this PR. `main`'s #95 line deleted all
   eight study files in `354c7a9` ("Keep TJ-COST-001 out of the TJ-ADMIT-002 record", 2,994
   deletions), while the PR modified four of them. That is the source of the four conflicts the
   merge message lists. The resolution keeps the PR's eight files, and `main`'s TJ-ADMIT-002
   content is unchanged.

9. **What I could not verify.** The features and the cold diagnostic were not re-measured: the
   `tracejit` binary (`8cfcc910…`) is not committed. Run dates cannot be checked, only commit
   order. I did not re-derive the primary `R` values at this head; `analysis.json` is byte-identical
   to the `e2af573` head I re-derived earlier, so its values are the ones checked there. A fresh
   check from the raw TJ-ADMIT-002 per-round files is not possible from this PR alone.

**Changes requested (documentation only, in the study's own files):**

1. Replace A1's gate sentence with the per-rotation result, or delete it and cite REPORT §4.
2. Record in A1 that PROTOCOL §2's "two output-file rows" is wrong: nine rows over three
   workloads, all `Ineligible`.
3. Make `unstable_same_host` name what it contains (largest moves), or make it the four crossings
   REPORT §6 lists.
4. Optional: one A1 sentence that the status line's "before any run of this study" means this
   study's own runs, not its labels.

**Verdict: ACCEPT WITH CHANGES at `3b97aae446dc6872a06e5f10fac4496ee00443c2`.**

## Final check at `5949df4`

Independent check of the same draft PR at `5949df48e20572c5ff540fdad064829ab90d4728`, parent
`3b97aae`. Only `PROTOCOL.md` and `REPORT.md` changed. Zero spend; no author file edited; no merge.

1. **A1's gate sentence now matches REPORT §4 in all nine cells.** A1 prints "`wall-native-D`
   (primary) | 7/9: literal pass, fraction fail | 3/6: literal fail, fraction fail | 13/19: literal
   pass, fraction fail"; §4 prints for those three rows row accuracy "fail", literal "pass (7) /
   fail (77.8 %)", "fail (3) / fail (50.0 %)" and "pass (13) / fail (68.4 %)". For
   `wall-adaptive-D` A1 prints "8/9: literal pass, fraction pass" and "6/6: literal pass, fraction
   pass"; §4 prints "pass (8) / pass (88.9 %)" and "pass (6) / pass (100 %)". A1 also quotes the
   sentence it replaces and says why it was wrong: the primary fails the literal count in rotation
   2 at 3 of 6, and `wall-adaptive-D` passes the fraction at 8/9 and 6/6.

2. **The drop count is corrected, not rewritten.** §2 still reads "host-b's two output-file rows",
   as the file's own freeze rule requires ("Nothing in §1–§9 changes after the freeze; corrections
   go to §10"); A1's new paragraph quotes that sentence, calls the count wrong, and states nine
   rows — `ho-copy-2m`, `ho-writer-32m`, `cal-writer-8m`, three rounds each, all `Ineligible` on
   permission completeness.

3. **The field is named, and no measured value moved.** REPORT §6 now says `unstable_same_host`
   holds the five same-host pairs whose `R` moved by at least 2×, names `cal-writer-8m` (4.838 →
   54.988, "never crossing") and records that host-c's `ho-gzip-1m5` is not in it. `analysis.json`
   has exactly five entries under the primary construction, includes `cal-writer-8m` and no
   `ho-gzip-1m5`. The five measured blobs are unchanged from `3b97aae`: `analysis.json`
   `f0401df5`, `analyze_cost.py` `8c6574db`, `features.py` `14d92034`, `features.json` `927b5b99`,
   `gzip-cold-diagnostic.json` `6b85350b`.

Not verified: the features and the cold diagnostic were not re-measured, and no `R` value was
re-derived; the blobs are the ones checked at `e2af573`. PR #98's title now names `3b97aae`, not
this head. A1's lead-in still says "It records four things" while A1 now records six; that is a
count of items, not a claim about the data.

**Verdict: ACCEPT at `5949df48e20572c5ff540fdad064829ab90d4728`.**
