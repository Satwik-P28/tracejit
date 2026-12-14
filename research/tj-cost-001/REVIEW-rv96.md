# REVIEW-rv96 — independent review of TJ-COST-001 (PR #96)

Reviewer: independent review pass, rv96.
Head reviewed: `1d5d5fc5723d2abf73d5e9b8fa582cbd0ff883c5`.
Base: `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` (`main`).

I did not build this work. Everything below is checked against the GitHub API, the
commits, the committed bytes, and a re-derivation from the raw evidence.

## 0. The record as read back from the API

* PR #96, `state: open`, `draft: true`, head `Satwik-P28:research/tj-cost-001-host-independent-cost`
  at `1d5d5fc5723d2abf73d5e9b8fa582cbd0ff883c5`, base `Satwik-P28:main` at
  `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3`.
* **7 commits**, **18 files**, `+22824 / -0`. `compare/c8785ff...1d5d5fc` gives `ahead_by: 7`,
  `behind_by: 0`, so the branch is exactly the base plus these seven commits.
* Commits, in order:

| # | commit | message |
|---|---|---|
| 0 | `623f4e4172b18b4b2b7d0582c3509737ccd9478e` | Freeze the TJ-ADMIT-002 cross-host protocol and its measurement harness |
| 1 | `8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2` | Add the TJ-ADMIT-002 measurement workflow for two CI hosts |
| 2 | `deacbb16a6e8105141f09f743a9960f2ad34ab88` | Record the TJ-ADMIT-002 three-host result |
| 3 | `da5dce0227f4081e78d0cfaae315f3eb665a5070` | Add the product-unit mode to the TJ-ADMIT-002 analyzer |
| 4 | `fbf71209eb3a01e15619e72af4e297d97ef6c308` | Run the TJ-ADMIT-002 measurement on dispatch only |
| 5 | `950cfa9fe3287266561d7adf806955a4ecd8ed75` | Freeze the TJ-COST-001 protocol and its three scripts |
| 6 | `1d5d5fc5723d2abf73d5e9b8fa582cbd0ff883c5` | Record the TJ-COST-001 negative result |

* 18 files, with the git blob and the sha256 of the blob content read back through
  `GET /git/blobs/{sha}`:

| file | git blob | sha256 of the blob |
|---|---|---|
| `.github/workflows/tj-admit-002.yml` | `4bb8cfee2d09…` | `754b1c75e8eef7c80aed02ae9d0b95447ab79403b721d499174e7c07f2f06348` |
| `research/tj-admit-002/PROTOCOL.md` | `cb2541ede79a…` | `341dddf3131bf4dd4da9fc207bd7cde3b1e2301f5693e951757d436d3e0fcead` |
| `research/tj-admit-002/REPORT.md` | `b8a55377df68…` | `a5423b69e9be214722be85832b440ed6d21ff7a1d54d99ee7be4dabb113e6005` |
| `research/tj-admit-002/analyze.py` | `95d300f99083…` | `a1c0e397b39d81a070cda52ba3089f8bd21445e90c0c80dc1cf854856cd96487` |
| `research/tj-admit-002/evidence/analysis-runtime.json` | `379e9c07dc8e…` | `e611251a28a342b80380d005031ccc70854f013d9dcbb7e6d0c04896124e6966` |
| `research/tj-admit-002/evidence/analysis.json` | `247f9a2d58fa…` | `4c414ff12fd4001add007c07a54d3d7b8d8485e89a10dd191080756223b6da5e` |
| `research/tj-admit-002/evidence/host-a.json` | `e7e92d88fcf2…` | `205dea6de13f3a48d8f0383b4d98a8018fff018eb37402ad873b3828e3b5bd63` |
| `research/tj-admit-002/evidence/host-b.json` | `f44126363d58…` | `79c5f4e614911861b80d3683b873d4086a96bca996ab2c030c4c8a9901a31ee4` |
| `research/tj-admit-002/evidence/host-c.json` | `9dd1a6828405…` | `16d17c0351e6fff12b20d96d13238fdd7d623437d47146353c1676b322bbc068` |
| `research/tj-admit-002/measure_host.py` | `0479ac16c45b…` | `329fd8ab0cfa8345f61595158073daa219d41f413899cac026b1555e77a83282` |
| **`research/tj-cost-001/PROTOCOL.md`** | **`cddf03075d3d…`** | **`82be484b48d9fe6affbdcc834bf246f8c663baac269b4381aed6ffd87e05ff17`** |
| **`research/tj-cost-001/REPORT.md`** | **`fe801189ac16…`** | **`7b544aee273d9cca38573c6100b5c953b4007232571b726bbc662d006c08cccf`** |
| `research/tj-cost-001/analyze_cost.py` | `ca185f8fd57c…` | `b0dedde29e6d4f6aa49653a86eec45370bf2137998a18064215f7641b6b91e80` |
| **`research/tj-cost-001/evidence/analysis.json`** | **`98de13bdcd99…`** | **`a9fcb0ef70af7ddbf16fd18e2a7cf727cc664d9ac795bdc62417129a8d5339ad`** |
| **`research/tj-cost-001/evidence/features.json`** | **`927b5b993de8…`** | **`a970e286218a019c302b64152e8bfef872c48e278146f465fd9cd4c012a125e7`** |
| **`research/tj-cost-001/evidence/gzip-cold-diagnostic.json`** | **`6b85350be879…`** | **`9218d186a050cc0392d9863bea390421000af7882da65aec007363ca6e6b3306`** |
| `research/tj-cost-001/features.py` | `14d92034348d…` | `3c01b533727118968009ec9e0850021dce52f9d717bc3468c02859802a34ca9d` |
| `research/tj-cost-001/remeasure_gzip_cold.py` | `7a7523d72c70…` | `e318ff88593ff961093e80a2ba9402e8088414dc5e2ebe552309552beb64ca0f` |

The five mandated values all match what the PR body and REPORT claim, including
`PROTOCOL.md` = `82be484b…5ff17`. The git blob id the REPORT quotes for `PROTOCOL.md`
(`cddf03075d3dc08acbe3c8b23d68a9ddc6058446`) also matches.

## 1. How I checked

* Read every blob at the head through the API and recomputed its sha256 from the bytes.
* Re-derived the label and every row's `D`, `C`, `H`, `R` from the raw evidence
  (`research/tj-admit-002/evidence/host-{a,b,c}.json` and the `research/tj-admit-001` evidence at
  the base commit) with my own code, then re-fitted the three rotations with my own OLS.
* Ran the author's own `analyze_cost.py` against a copy of the head tree plus the base
  `research/tj-admit-001` evidence. It runs clean and writes a byte-identical `analysis.json`
  (`a9fcb0ef…`), so the committed analysis is what the committed script produces from the committed
  inputs.
* Tested two alternative label constructions that the evidence permits, to see whether the
  reported figures depend on choices the record does not state.

## 2. Findings

### BLOCKER 1 — the label's unit and its direct-cost sample are unstated and the grade is very sensitive to them

REPORT §1 states the formula but never says which **unit** the 72 TJ-ADMIT-002 rows use, nor which
direct sample is `D`. PROTOCOL §1 says "`child runtime` in its `runtime_ns` rows", which is the only
place the choice appears, and it is phrased as though the data had a `runtime_ns` variant by
construction. `analyze_cost.py` takes `D` from the **adaptive arm's first invocation** and `C`/`H`
from the **always arm**, in `runtime_ns` (child runtime).

The record supports other defensible constructions, and the answer moves a lot. Rotation 1's test
set is 27 TJ-ADMIT-002 rows; rotation 2's is 18. Both are pure TJ-ADMIT-002 rows, so a change of
label construction is a clean A/B, with the same features, the same three rotations, the same cut
and the same thresholds:

| construction of `R` on the TJ-ADMIT-002 rows | rot 1 (host-c) | rot 2 (host-b) | rot 3 (host-a) |
|---|---|---|---|
| as published: child runtime, `D` = adaptive[0] | 21/27 (77.8 %) wl 7/9 | 12/18 (66.7 %) wl 4/6 | 38/57 (66.7 %) wl 13/19 |
| wall clock, `D` = adaptive[0] | 24/27 (88.9 %) wl 8/9 | **18/18 (100 %) wl 6/6** | 42/57 (73.7 %) wl 15/19 |
| wall clock, `D` = median of the 5 native runs | 20/27 (74.1 %) wl 7/9 | 9/18 (50.0 %) wl 3/6 | 36/57 (63.2 %) wl 13/19 |

In rotation 3 the 30 TJ-ADMIT-001 rows are identical under all three, at 18/30; only the 27
TJ-ADMIT-002 rows move (20/27 → 24/27).

The middle row matters. TJ-ADMIT-002's own REPORT §2 defines `D` as "the median of the five direct
invocations in a round" in **wall clock**, and its §6 labels the child-runtime analysis an
"amend[ment] … added after the primary wall-clock analysis was seen", which "cannot upgrade the
verdict". TJ-COST-001 uses exactly that post-hoc unit for its main label, and never says that the
unit it chose was the secondary one in the study it borrows its numbers from. On the evidence the
same held-out host scores **50 %, 66.7 % or 100 %** depending on the construction, and under the
middle one **two of the three rotations pass both frozen thresholds**.

This does not break the arithmetic of the published figures, which I reproduce exactly. It breaks
the claim that the record reports "the agreement it gets": there is no single agreement, the record
tests one unstated construction, and the one it does not test is the one its own source study
froze as primary. REPORT §5's "the failures are systematic, not noise" cannot stand on a figure
with this spread. Required: state the unit and the `D` sample in REPORT §1; report this table (or
an equivalent sensitivity check) in REPORT §4/§5; and say plainly which construction the negative
holds under and which it does not.

### BLOCKER 2 — the row accounting does not add up, and the drop is not listed as PROTOCOL §2 requires

REPORT §2 says "TJ-ADMIT-002: 3 hosts × 9 workloads × 3 rounds. Two host-b rows are absent because
that host could not record an output-file identity". The evidence holds 81 TJ-ADMIT-002 rows
(3 × 9 × 3), and `analysis.json` uses 72. **Nine rows are absent, not two**: three whole workloads
on host-b, each with three rounds — `ho-copy-2m`, `ho-writer-32m` and `cal-writer-8m`. Every one of
their fifteen `always` invocations per workload is `Ineligible`, with reason
"permission completeness: output paths {…/out.bin} but recorded filesystem obligations {}".
TJ-ADMIT-002's own wording is "two output-file rows" in its *holdout* population plus a third in
calibration; TJ-COST-001 copied the phrase into a table that counts five-invocation rows, where it
is wrong.

The arithmetic proves it: 81 + 15 + 15 = 111, and 111 − 2 = 109 ≠ 102, but 111 − 9 = 102.

PROTOCOL §2 promises "Every drop is listed in the record". It is not: `analysis.json`
`"dropped_rows": []` lists only rows whose *feature* was missing, and REPORT §8's "What could not
be measured" does not mention that host-b could never record three of the nine workloads. A reader
also cannot see that rotation 2 tests 6 workloads instead of 9 for that reason, which is the
whole explanation for its small denominator. Required: the correct count (3 workloads, 9 rows),
the reason, and the effect on rotation 2's population.

### BLOCKER 3 — the frozen workload gate "4 of 5" cannot be applied to splits of 9, 6 and 19 workloads, and the report silently resolves it after the fact

PROTOCOL §7 and REPORT §4 both fix the gate as "workload agreement at least 4 of 5". The rotations
have **9, 6 and 19** workloads. "4 of 5" is not defined for any of them. The report reads it as a
fraction (80 %) and so reports rotation 1 as a miss at 7/9 = 77.8 %.

Under the literal reading the gate is a count, and `7 ≥ 4`, `4 ≥ 4`, `13 ≥ 4`: **all three rotations
pass the workload gate**. Rotation 1 then passes *both* gates (0.7778 ≥ 0.75, 7 ≥ 4), and REPORT
§4's sentence "Every rotation fails at least one frozen threshold: rotation 1 misses the workload
fraction" is false as written. The verdict "not supported" survives, because rotations 2 and 3 fail
row accuracy (66.7 % < 0.75) under any reading — but the report's account of *why* each rotation
fails does not follow from its own frozen text.

Required: restate the workload gate against the actual denominators before grading, or report both
readings and say which one the verdict uses. A frozen threshold that cannot be computed on the
frozen split is not a threshold.

### NOTE 4 — protocol precedence: the freeze is a true ancestor of the head, but it postdates the labels it grades

Ancestry, from `compare`:

* `8c2dc9b…` → `950cfa9…`: `ahead_by: 4` (the measurement commit is a strict ancestor of the freeze);
* `950cfa9…` → `1d5d5fc…`: `ahead_by: 1` (the freeze is a strict ancestor of the result commit);
* `c8785ff…` → `1d5d5fc…`: `ahead_by: 7`.

So the mandated requirement is met on the graph for the study's own three scripts: their outputs
first appear in commit 6, one commit after the freeze. But the **labels** were measured before it.
`host-a.json` records `git_commit: 8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2`, which is commit 1,
four commits before `950cfa9`. The TJ-ADMIT-002 evidence landed in commit 2 at 07:22:46; the
TJ-COST-001 protocol landed in commit 5 at 07:29:02. The thresholds and the `R` formula were
therefore written after the label distribution was computable and after the other study's result
was committed. REPORT §2 discloses this in bold ("These samples are exposed, not fresh"), which is
the right disclosure, and §2 of PROTOCOL says the same. The defect is narrow but real: "pushed
before any run of this study" is true only of the three scripts and will read to a reviewer as a
pre-registration of the hypothesis, which it is not. State the measurement commit `8c2dc9b` beside
the freeze commit.

### NOTE 5 — §10 of the frozen protocol describes a smoke run the frozen scripts cannot perform

PROTOCOL §10 says "a single mechanics run of `features.py` and a one-row smoke run of
`analyze_cost.py` were executed before this freeze", and that no feature or coefficient comes from
them. As frozen, `analyze_cost.py` has no row-selection path: `main()` always builds all 102 rows
and all three rotations. `features.py` likewise has no single-row mode: `main()` always extracts
all 19 workloads, so a "mechanics run" already produced every feature value the fit uses. Either
the smoke runs were made against edited copies (in which case they were not runs of the frozen
files), or §10 describes them inaccurately. Since §10 also says "Amendments: None", the protocol
cannot be corrected as it stands. The committed `features.json` and `analysis.json` are internally
consistent and reproduce, so this is a provenance statement, not a wrong number.

### NOTE 6 — the stated cause is an interpretation, consistent with the data, but not tested

The four rows exist with the values claimed. In the published construction: `tj2:cal-emit`
predicted 0.477 / 0.516 / 0.555 and measured 2.256–4.138; `tj1cal:true` predicted 0.032 and measured
3.234–3.553; `tj1e2e:tiny-true` predicted 0.032 and measured 16.606–26.385; `tj1e2e:small-gzip`
predicted 0.425 and measured 2.373–2.741. The predicted range 0.032–0.555 is the report's "0.03 to
0.56"; the measured range 2.256–26.385 is its "2.3 to 26.4" (the true minimum is 2.373, so "2.3" is
slightly under). The model form does have no additive fixed-cost term, so the explanation is
mechanically possible.

It is nonetheless told after the fact and never tested. PROTOCOL pre-registers thresholds, not
causes; no fit with a fixed-cost term was run, and BLOCKER 1 shows the picture changes under another
unit. REPORT §5's "So the failures are systematic, not noise" is an inference from the same
construction it is explaining. It should be marked as the explanation the author favours, not as
the measured cause.

### NOTE 7 — §6 overstates the evidence: three `R` moves are not three label flips, and one arrow reverses the series

The three pairs and their `R` values are correct: `tj2:cal-writer-8m` 2.390–7.996 (3.35×),
`tj2:ho-digest-3m` 0.574–1.328 (2.31×), `tj1e2e:file-writer` 2.953–6.388 (2.16×). `ho-digest-3m` is
also the **only** pair of the 34 host-workload pairs whose *label* changes across rounds (True,
True, False); every other pair stays on one side of the cut. The heading "The same host, the same
row, a different label" is supported for one pair, not three.

The table's `R across rounds` column shows only the extremes, and for `tj2:cal-writer-8m` the
actual order is 3.871 → 7.996 → 2.390, so "2.390 → 7.996" reverses time. State the series or say
"min–max".

### NOTE 8 — one label mixes two measurement methods, and the report never says so

PROTOCOL §1 permits it: the 72 TJ-ADMIT-002 rows are child runtime, `tj1cal` rows are child runtime,
`tj1e2e` rows are wall clock. Rotation 3's 57 rows therefore mix two methods inside one graded
label, and the report's §1 says only "a direct cost `D`". The other study's calibration file even
declares its statistic as "runtime_ns (the child's own runtime, the unit the cache stores)" while
`e2e.json` is wall. A predictor of a label built from two different measurements is being asked to
be host-independent in a way the label is not. Disclose it in REPORT §1 and in §8.

### NOTE 9 — the label rows for `tj1cal` are not a five-invocation window

REPORT §1 says "For one identity and one 5-invocation window the record holds `D`, `C`, `H`". The 15
`tj1cal` rows are medians of `raw_direct_ms`, `raw_cold_ms` and `raw_hits_ms` from three separate
calibration files, which are three separate runs, not three rounds of one window. That is a
defensible aggregate, but it is not the window the sentence describes, and each file is its own
round for the §6 stability test. Say what the 15 rows actually are.

### NOTE 10 — §8's "could not measure" list is incomplete

It lists fresh workloads, row independence, another kernel and a per-identity predictor. It omits
(i) that host-b never recorded three of the nine workloads, so restoration was never tested on that
host and rotation 2 has six workloads (see BLOCKER 2); (ii) that no sensitivity to the label's unit
or direct-cost sample was run (BLOCKER 1); and (iii) why the 1,389.30 ms round was not repeatable —
the diagnostic says it did not repeat and stops there.

### NOTE 11 — the PR's scope is wider than the protocol's unit of work

PROTOCOL's table says "Unit of work: `research/tj-cost-001/` only". The PR adds 10 files outside
it: the whole TJ-ADMIT-002 record plus `.github/workflows/tj-admit-002.yml`. The study cannot be
reproduced from `main` without them, so shipping both is the right call, but the protocol line is
now false, and this PR also ships an executable CI workflow under a research-record title. Say why
in the record.

### FIXED-BEFORE-HEAD 12 — the TJ-ADMIT-002 protocol was amended after its numbers were seen, and the amendment is disclosed

`deacbb1` modifies `research/tj-admit-002/PROTOCOL.md` in the same commit that adds its results:
`## 11. Amendments` goes from "None." to a dated A1 that says it was "added after the primary
wall-clock analysis was seen" and "cannot upgrade the verdict". That is the honest handling of a
post-hoc change and it is correctly labelled. I record it because TJ-COST-001 depends on that
amendment's unit (BLOCKER 1) while never referring to it.

### FIXED-BEFORE-HEAD 13 — the workflow was narrowed to dispatch-only before the head

`8c2dc9b` added `.github/workflows/tj-admit-002.yml`; `fbf7120` changed it to run only on
`workflow_dispatch`. The state at the head is the narrow one, so the branch cannot trigger
measurements on push.

## 3. What reproduced, and what did not follow

Recomputed from the raw evidence, independently of `analyze_cost.py`, and identical to the reported
figures in every case:

| rotation | held-out | rows | agreement | false repays | false refusals | workloads |
|---|---|---|---|---|---|---|
| 1 | host-c | 27 | 21 (77.8 %) | 6 | 0 | 7/9 |
| 2 | host-b | 18 | 12 (66.7 %) | 3 | 3 | 4/6 |
| 3 | host-a | 57 | 38 (66.7 %) | 16 | 3 | 13/19 |

* All 102 rows: `D`, `C`, `H`, `R` match `analysis.json` to the printed precision, 0 mismatches, no
  row in the analysis that I could not derive and none I derived that is missing.
* All three coefficient vectors match: rotation 1 (−4.1485, +0.1090, −0.0559, +1.3508, −2.7989),
  rotation 2 (−4.0011, +0.1270, −0.0518, +1.0976, −1.9632), rotation 3 (−6.7235, +0.0457, −0.0743,
  +0.8504, **+4.4719**). The restoration term's sign flips in rotation 3 exactly as REPORT §4 says.
* Rotation 3's training set is 45 rows = host-b 18 + host-c 27, with **zero** TJ-ADMIT-001 rows:
  PROTOCOL §4's exclusion is really implemented (the filter is `row["host"] in train_hosts` and the
  `tj1` rows are tagged `host-a`). Nothing was retuned: the committed betas are exactly what OLS
  gives on the frozen design, and the head commit changes no protocol file.
* `ho-digest-3m` on host-a: 0.574 (D 5.477, C 8.197, H 1.880), 0.746, 1.328 (D 4.977, C 14.508,
  H 4.635). The cut is crossed, and it is the only pair of 34 that crosses it.
* The 72 TJ-ADMIT-002 rows' `D` really is a native run: the adaptive arm's first invocation is
  `Skipped` in all 72 cases.
* The diagnostic's raw samples are in the evidence: 57.803 / 65.966 / 51.344 ms wall, child runtime
  37.245 / 37.323 / 31.924 ms, decision `Executed` in all three. TJ-ADMIT-002's own cold wall values
  for that row are 82.242 / 1389.296 / 106.097 ms, so "82.24, 1389.30, 106.10" is right. The
  diagnostic's `tracejit_sha256` (`8cfcc910…`) equals `host-a.json`'s and `features.json`'s, and the
  `host` block matches `host-a.json`, so "same host, same input" holds on the evidence. Commit 6
  touches only `research/tj-cost-001/`, so no TJ-ADMIT-002 number changed with it.
* Claims discipline: no "reviewed", "accepted" or "approved" self-claim in
  `research/tj-cost-001/`; no confidence interval is claimed beyond the printed spread; no
  `crates/` file, admission rule, threshold or default is touched; REPORT says the negative is kept.
* Exposure honesty: REPORT §2 states "These samples are exposed, not fresh … The only holdout is a
  whole host" in the body, above the split table, and the PR body repeats it. This is where a reader
  meets the result, not a footnote.

## 4. What I could not verify

* I did not rebuild `tracejit` or re-run `features.py` / `remeasure_gzip_cold.py`. The features are
  checked for internal consistency (for example `restore_files` = output files + stdout stream +
  stderr stream) and against the report's table, not re-measured. The `tracejit` binary
  `8cfcc910…` is not in the repository, so the feature pass cannot be redone from this head alone.
* I cannot date the runs. The committed artifacts carry no run timestamp; only the commits are
  datable, and commit 6 is 73 seconds after commit 5. Whether the full feature pass, the analysis
  and the three cold traces all ran inside that window is not something git can settle.
* I cannot tell from a diff whether any construction was tried and discarded before the head. I can
  only say the committed code contains no trace of one and the committed numbers are what it
  produces.
* `host-b` and `host-c` ran on GitHub-hosted runners (`6.8.0-1073-azure`, `7.0.0-1018-aws`). I
  cannot independently confirm those runs beyond the workflow and the recorded run id.

## 5. Verdict

The negative result itself holds under the published construction: every figure in REPORT §4
reproduces exactly from the raw evidence, the frozen split is really implemented, and no product
code, rule or default moved. What does not yet hold is the reporting: the label's unit and direct
cost sample are unstated and move the grade from 50 % to 100 % on one held-out host (BLOCKER 1),
the drop accounting is wrong and contradicts PROTOCOL §2 (BLOCKER 2), and the frozen workload gate
is undefined on the frozen split and is resolved silently after the fact (BLOCKER 3).

ACCEPT WITH CHANGES at `1d5d5fc5723d2abf73d5e9b8fa582cbd0ff883c5`.
