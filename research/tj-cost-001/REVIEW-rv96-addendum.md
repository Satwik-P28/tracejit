# Addendum to REVIEW-rv96 — re-check at head `e2af573`

Reviewer: independent. Scope: the fixes pushed to PR #96 after my review of `1d5d5fc`.
This addendum does not repeat the review, and it does not edit the author's files.
Spend: zero.

## 0. Head as read back from the API

| item | value |
| --- | --- |
| PR | #96, `open`, `draft: true` |
| Head | `e2af573286286c0cc25a8e32cd9e8960971d882b` on `research/tj-cost-001-host-independent-cost` |
| Base | `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` (`main`), ahead 8, behind 0 |
| Commits | **8**. New since my review: `e2af57328628` "Grade all three label constructions and close the row accounting" |
| Files | 18, +27550 / −0. Only 4 changed since `1d5d5fc`: `PROTOCOL.md`, `REPORT.md`, `analyze_cost.py`, `evidence/analysis.json` |

Files in the PR: `.github/workflows/tj-admit-002.yml`;
`research/tj-admit-002/{PROTOCOL.md, REPORT.md, analyze.py, measure_host.py, evidence/{analysis.json, analysis-runtime.json, host-a.json, host-b.json, host-c.json}}`;
`research/tj-cost-001/{PROTOCOL.md, REPORT.md, analyze_cost.py, features.py, remeasure_gzip_cold.py, evidence/{analysis.json, features.json, gzip-cold-diagnostic.json}}`.

sha256 at this head:

| file | git blob | sha256 |
| --- | --- | --- |
| `research/tj-cost-001/PROTOCOL.md` | `8d312f2c3c7837c67f2575a6ac8d537fe07ed5bb` | `374c8ccbf8b8c0f6b267eef590d8ed713875008654a90c7d7bc893a9b5b5a03d` |
| `research/tj-cost-001/REPORT.md` | `00072dc6350a922de459d6037e5037a5f22fce76` | `c328b35f5f11caa28e07b53fa65317cf5756447e425415e89443dd181cb1ffe8` |
| `research/tj-cost-001/evidence/analysis.json` | `f0401df5c4ea3fdeb4fa82cb98385198a32b8ff9` | `fcd26fb9a9e7a5fe5f75feec89ee4e017c223016c9b1d01e40204d0eba2d1790` |

`evidence/features.json` (`a970e286…`) and `evidence/gzip-cold-diagnostic.json` (`9218d186…`) are byte-identical to the head I reviewed. The frozen blob of `PROTOCOL.md` (`cddf03075d3d…`, sha256 `82be484b…`) is unchanged: the diff to `PROTOCOL.md` is §10 only.

## 1. How I re-checked

I parsed `host-a/b/c.json`, the three calibration files and `e2e.json` with my own code, built the 102 rows under each of the three constructions, fitted the 5-term least squares myself, and compared every cell against the record. I also ran the author's `analyze_cost.py` at this head on a scratch copy: exit 0, and it rewrote `evidence/analysis.json` to the same sha256 `fcd26fb9…`. All 102 rows' `D`, `C`, `H`, `R` agree with the committed file to its printed precision under all three constructions.

## 2. Blocker 1 — closed

2.1 The record now grades three constructions side by side (REPORT §4, `analysis.json` `constructions[]`), and every one of the nine cells follows from the raw evidence. My independent numbers, as (correct/total, false repays, false refusals, workloads):

* `child-runtime-adaptive-D`: 21/27 (6,0) 7/9; 12/18 (3,3) 4/6; 38/57 (16,3) 13/19.
* `wall-adaptive-D`: 24/27 (3,0) 8/9; 18/18 (0,0) 6/6; 42/57 (10,5) 15/19.
* `wall-native-D` (primary): 20/27 (3,4) 7/9; 9/18 (3,6) 3/6; 36/57 (18,3) 13/19.

Every figure matches the report, and the three primary coefficient vectors match (including the +4.803 restore sign flip in rotation 3).

2.2 The unit is now stated per row: each row in `analysis.json` carries `unit`, `D_ms`, `C_ms`, `H_ms` and `R`, and the 15 `tj1cal` rows say they are medians of `raw_*_ms` over three separate files, not one five-invocation window. The denominator is fixed by the frozen formula `R = (C + 4H) / (5D)`.

2.3 The sensitivity is stated plainly, not in a footnote: "scores 50 %, 66.7 % or 100 % on rotation 2 depending on the construction. That spread is the result", and §8 lists "A pre-registered label construction" under what could not be measured.

2.4 One imprecision remains, a NOTE not a blocker: §1's table says the unit of the two `wall-*` constructions is wall clock, but under those columns the 15 `tj1cal` rows are still child runtime (`analysis.json` gives their unit as "child runtime (raw_*_ms), fixed for this study"). The construction covers 72 of 102 rows. §1's bullet says the label mixes methods across sources, but it does not tie that to the table.

## 3. Blocker 2 — partly closed

3.1 The evidence carries the drop: `dropped_rows` has 9 entries with host, workload, round, decision and reason; `row_accounting` reads 81 − 9 + 30 = 102. REPORT §2 lists the three workloads × three rounds, and I confirmed in the raw data that all nine are `Ineligible` in all five always-arm invocations.

3.2 Still open: PROTOCOL §2 still says "Rows are dropped … (TJ-ADMIT-002 host-b's **two** output-file rows)". That is the same "two" the report now withdraws. §2 is inside §1–§9, so it needs an A1 entry, and A1 lists four corrections, not this one.

## 4. Blocker 3 — partly closed

4.1 The report now prints both readings for every rotation and every construction, with pass/fail per cell; each cell matches the `gates` block in `analysis.json`. The protocol change is named, not applied: §7 is untouched, `0.75` and "4 of 5" are untouched, and A1 says a future freeze must write the gate as a fraction with an explicit denominator or as counts fixed per split size.

4.2 Still open: A1 §7 says "Under the literal count all three rotations pass the workload gate; under the fraction none does." That is false except under `child-runtime-adaptive-D`. Under the primary construction rotation 2 is 3 of 6, so it fails the literal count. Under `wall-adaptive-D` rotations 1 and 2 pass the fraction (88.9 %, 100 %). The sentence needs the construction named or removal.

## 5. Protocol precedence — not closed in the protocol, closed in the report

5.1 REPORT now states the provenance plainly (header row, §2): the labels were measured at `8c2dc9b`, four commits before the `950cfa9` freeze, and the protocol "is not a pre-registration of them". A1 says "This protocol does not precede its labels."

5.2 PROTOCOL's own status line still reads "Status: frozen before any run of this study … that commit is also the last commit before the first measured run." That is true only of this study's own runs and reads as pre-registration. The status block is outside §1–§9, so it could be corrected without breaking the freeze rule.

## 6. The unit mix, the `tj1cal` rows and the stability table — corrected

6.1 §1 now states the mix: 72 TJ-ADMIT-002 rows and 15 `tj1cal` rows are child runtime, 15 `tj1e2e` rows are wall clock, so rotation 3 grades one label built from two methods. My row-by-row check agrees: the 30 `tj1cal`/`tj1e2e` rows sit in rotation 3's test set only, and only that set mixes.

6.2 §1 now states the 15 `tj1cal` rows are medians of `raw_direct_ms`, `raw_cold_ms` and `raw_hits_ms` from three separate files, counted as three rounds. That matches the files (`rounds: 5`, `raw_direct_ms` of five values in each of `host_calibration.json`, `host_calibration_remeasure.json`, `host_calibration_r3.json`).

6.3 §6 is corrected and correct. Under the primary construction exactly four of the 34 host-workload pairs cross the cut, with the printed values: host-a `cal-gzip-2m` 0.864 → 9.999 → 0.901, `cal-spin-150` 0.539 → 1.466 → 0.445, `ho-spin-250` 0.494 → 0.245 → 1.121, host-c `ho-gzip-1m5` 1.004 → 0.972 → 1.019. `ho-digest-3m` on host-a is 2.579 / 3.136 / 3.241 under the primary and 0.574 / 0.746 / 1.328 under the published construction; it is the only pair whose label flips under the published construction. The earlier "three different labels" sentence is withdrawn in so many words.

6.4 NOTE: the report's crossing table cannot be checked from the evidence field of the same name. `unstable_same_host` is a move-based list of 5 pairs; it includes host-a `cal-writer-8m` (4.838 → 54.988, never crosses) and omits the fourth crossing, host-c `ho-gzip-1m5`. Rename that field, or add the crossing flag the report uses.

## 7. The untested cause — now stated as unknown

7.1 §8 says "Why the 1,389.30 ms round happened. The diagnostic shows it did not repeat; it cannot say what caused it." That is the required statement.

7.2 §5 labels the cheap-command explanation "The favoured explanation, not a measured cause … offered after the result was seen". Its numbers are exact under the primary construction: predicted 0.044–0.954 against measured 2.373–27.322 for `cal-emit`, `true`, `tiny-true`, `small-gzip`; `cal-gzip-2m` predicted 1.246 on host-c and 1.456 on host-b against 0.497–0.513 and 0.475–0.497; `write-16m` predicted 15.446 against 0.816–0.982.

7.3 The diagnostic still changes no TJ-ADMIT-002 number: its evidence files are byte-identical between the two heads, and the three values it cites (82.24, 1389.30, 106.10 ms) are in `host-a.json`.

## 8. Does the negative hold — and does the record say a rotation passes

8.1 Yes, the negative holds, and it is stronger than the record says. Under §7's own conjunction — all three rotations must pass — no construction passes, under either reading: `child` fails rotations 2 and 3, `wall-adaptive` fails rotation 3, `wall-native` fails all three. The record states the negative under the primary and the support under `wall-adaptive`; it does not state that the conjunction fails under every construction. One sentence would say it.

8.2 The record says plainly that rotations pass: §4 "Stated plainly: under `wall-adaptive-D`, rotations 1 and 2 pass both gates under both readings", and the header Answer row repeats 88.9 % with 8/9 and 100 % with 6/6. That satisfies the requirement. `child-runtime-adaptive-D` rotation 1 also passes the literal reading (7/9, 21/27) and fails the fraction, and §4 prints that too.

## 9. No weakening, no product change

9.1 Only 4 files changed between the heads, all under `research/tj-cost-001/`. No `src/`, no `Cargo.*`, no `scripts/`, no workflow change: the workflow is still dispatch-only, as it was at the head I reviewed.

9.2 No frozen threshold moved: §7 and §1 are byte-identical, and `analyze_cost.py` still holds `GATE_ROW_ACCURACY = 0.75` and "4 of 5". The added 0.8 fraction is printed as a second, stricter reading and does not replace the frozen one. The primary construction is the strictest of the three, not the loosest.

9.3 One doc nit: §9's reproduction block checks out `950cfa9`, whose `analyze_cost.py` writes the old `analysis.json`; the committed file needs this head's script, as §9 itself says two paragraphs later.

## 10. What I could not verify

10.1 The features and the diagnostic were not re-measured: the `tracejit` binary (`8cfcc910…`) is not in the repository. I checked `features.json` for internal consistency and against REPORT §3 only.

10.2 Run times cannot be dated. Commit order is the only provenance available, so "the labels precede the freeze" is shown by commit order, not by timestamps.

## 11. Verdict

**ACCEPT WITH CHANGES at `e2af573286286c0cc25a8e32cd9e8960971d882b`** — the three constructions and their numbers reproduce exactly, the row accounting closes in report and evidence, and the gate is printed under both readings; before merge, fix A1's gate sentence (§4.2), correct §2's "two output-file rows" by amendment (§3.2) and the status line (§5.2), and either rename `unstable_same_host` or add the crossing list the report uses (§6.4).
