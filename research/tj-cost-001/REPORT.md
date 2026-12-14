# TJ-COST-001 — retrospective exploratory analysis of host-independent cost estimation

Status: **Retrospective exploratory analysis, not prospective confirmation.** Three things must be
said before any number: the protocol postdates its own data, the label construction was
underspecified, and the acceptance threshold was ambiguous.

* **The protocol postdates its own data.** The labels were measured at `8c2dc9b`, four commits
  before the freeze at `950cfa9`. The freeze is a true ancestor of this result, but it was written
  after the label distribution was computable. It is not a pre-registration of the hypothesis.
* **The label construction was underspecified.** PROTOCOL §1 fixes `R = (C + 4H) / (5D)` but names
  no unit and no sample for `D`. Three constructions are defensible, and all three are kept in this
  record (§1, §4).
* **The acceptance threshold was ambiguous.** "Workload agreement at least 4 of 5" has no meaning on
  held-out splits of 9, 6 and 19 workloads (§4, PROTOCOL §10 A1). Both readings are printed.

**No rotation passes under the primary construction.** Under the alternative constructions the grade
rises, and that is printed in full; those alternatives do not establish generalisability, because
they change a choice the protocol left open on the same exposed rows and add no fresh data. No product
code, admission rule, threshold or default changes.

| item | value |
| --- | --- |
| Question | Can admission profitability be predicted from host-independent quantities alone, better than a constant? |
| Answer | **No under the primary construction** (row agreement 74.1 %, 50.0 %, 63.2 %; no rotation passes either reading of the gate). Alternative constructions raise the grade to 88.9 % with 8/9 workloads and 100 % with 6/6 in rotations 1 and 2, and they do not establish generalisability. |
| Base | `main` `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` |
| Branch | `research/tj-cost-001-host-independent-cost` |
| Frozen protocol | `research/tj-cost-001/PROTOCOL.md` at `950cfa9fe3287266561d7adf806955a4ecd8ed75`: blob `cddf03075d3dc08acbe3c8b23d68a9ddc6058446`, sha256 `82be484b48d9fe6affbdcc834bf246f8c663baac269b4381aed6ffd87e05ff17`. Amended at §10 A1 in this head: blob `7393221c087684165a062e6db67cfcefac419b90`, sha256 `8d01aa5ee94c10dae3b239f3ffecc8c377cb5570cb8eadfec65842afd52c8e03` |
| Freeze commit | `950cfa9fe3287266561d7adf806955a4ecd8ed75` — the protocol and its three scripts, one commit before this study's outputs |
| Label provenance | TJ-ADMIT-002's evidence was measured at `8c2dc9bf25c31c0a2b7af4abc802fc6aec3354b2`, **four commits before the freeze**. The protocol postdates the labels it grades; it is not a pre-registration of them. |
| Product code | not modified |

## 1. What was predicted, and in which unit

For one identity, the record holds a direct cost `D`, a cold traced cost `C` and a hit cost `H`. The
frozen label is the repayment ratio

    R = (C + 4H) / (5D),   repays iff R < 1.

The prediction came from four host-independent quantities and nothing else: dependency bytes, output
bytes, tracing events, and the number of pieces a hit restores. The model is one least-squares line
on `log R` with one intercept, no host term and no host-specific constant.

**PROTOCOL §1 fixes the ratio but not the unit and not which sample is `D`.** It says only that the
unit is never mixed inside a row. That is an underspecification of this record, not a property of the
data. So the label has more than one defensible construction, and all three are graded here, with the
same features, the same three rotations, the same cut and the same thresholds:

| construction | unit of `D`, `C`, `H` | `D` is taken from | role |
| --- | --- | --- | --- |
| `child-runtime-adaptive-D` | child runtime (`runtime_ns`) | adaptive arm, invocation 0 | the construction this record first published |
| `wall-adaptive-D` | wall clock (`wall_ns`, startup included) | adaptive arm, invocation 0 | same sample, wall unit |
| `wall-native-D` | wall clock (`wall_ns`, startup included) | median of the five native runs in the round | **primary** |

`wall-native-D` is primary because it is the only construction a frozen definition names.
TJ-ADMIT-002's frozen primary unit is wall clock, and its §2 defines `D` as "the median of the five
direct invocations in a round". Its child-runtime analysis is that study's A1, an amendment "added
after the primary wall-clock analysis was seen", and it "cannot upgrade the verdict". The first
construction in the table above uses exactly that post-hoc unit. The earlier version of this record
did not say so, and that was the defect.

Two further properties of the label are now stated, because they bound what any predictor can be
asked to do:

* **The label mixes two measurement methods across sources.** The 72 TJ-ADMIT-002 rows and the 15
  `tj1cal` rows are child runtime; the 15 `tj1e2e` rows are wall clock. Rotation 3 therefore grades
  one label built from two different measurements. The protocol permits it and this record cannot
  repair it; a predictor of such a label is being asked to be host-independent in a way the label is
  not.
* **The 15 `tj1cal` rows are not a five-invocation window.** Each is the median of `raw_direct_ms`,
  `raw_cold_ms` and `raw_hits_ms` from one calibration file, and the three files are three separate
  runs, not three rounds of one window. They are counted as three rounds for stability, which is a
  defensible aggregate but not the window the formula describes.

## 2. Data: 111 candidate rows, 9 dropped, 102 kept

| source | candidate rows | dropped | kept |
| --- | ---: | ---: | ---: |
| TJ-ADMIT-002, 3 hosts × 9 workloads × 3 rounds | 81 | 9 | 72 |
| TJ-ADMIT-001 calibration, 5 workloads × 3 files | 15 | 0 | 15 |
| TJ-ADMIT-001 e2e, 5 workloads × 3 rounds | 15 | 0 | 15 |
| **total** | **111** | **9** | **102** |

81 − 9 + 30 = 102. The nine dropped rows are three whole workloads on host-b, three rounds each.
Every one is `Ineligible` in all five always-arm invocations. Two reason strings appear: `permission
completeness: output paths {…/out.bin} but recorded filesystem obligations {}` and `no eligible
cached execution matched the pre-execution identity`. The record declares its output path and
records no filesystem obligation for it, so no execution is eligible.

| host | workload | rounds dropped | decision in every always invocation |
| --- | --- | ---: | --- |
| host-b | `tj2:ho-copy-2m` | 3 | `Ineligible` |
| host-b | `tj2:ho-writer-32m` | 3 | `Ineligible` |
| host-b | `tj2:cal-writer-8m` | 3 | `Ineligible` |

The earlier version of this record said "two host-b rows are absent". That was wrong: it counted
workloads in TJ-ADMIT-002's holdout population, not five-invocation rows. `dropped_rows` in
`evidence/analysis.json` now lists all nine with their decision and reason, as PROTOCOL §2 requires.

**The effect on the splits:** rotation 2 tests **18 rows over 6 workloads**, not 9, because host-b
never recorded those three workloads. Its small denominator is a capability limit of that host, not a
choice. Rotation 1 tests 27 rows over 9 workloads; rotation 3 tests 57 rows over 19 workloads.

**These samples are exposed, not fresh.** Every row was used in an earlier study's decision, and
TJ-ADMIT-002's own calibration set was used to choose that study's ceilings. No row here is a
holdout for model selection. The only holdout is a whole host, and the split was frozen before
fitting:

| rotation | training | held-out host |
| --- | --- | --- |
| 1 | host-a + host-b, plus host-a's TJ-ADMIT-001 rows | host-c (27 rows, 9 workloads) |
| 2 | host-a + host-c, plus host-a's TJ-ADMIT-001 rows | host-b (18 rows, 6 workloads) |
| 3 | host-b + host-c only | host-a (57 rows, 19 workloads) |

Rotation 3 excludes the TJ-ADMIT-001 rows on purpose: they were measured on host-a, the host being
held out, and including them would leak it.

## 3. Features

Extracted once on host-a into `evidence/features.json`; the timing of that pass is discarded.

| workload | dependency bytes | output bytes | tracing events | restored pieces |
| --- | ---: | ---: | ---: | ---: |
| tj2:ho-spin-250 | 16,048 | 17 | 26 | 1 |
| tj2:ho-digest-3m | 3,161,888 | 17 | 27 | 1 |
| tj2:ho-copy-2m | 2,113,264 | 2,097,163 | 62 | 2 |
| tj2:ho-gzip-1m5 | 2,062,314 | 87,338 | 29 | 1 |
| tj2:ho-writer-32m | 16,080 | 33,554,432 | 541 | 1 |
| tj2:cal-emit | 15,960 | 16 | 26 | 1 |
| tj2:cal-spin-150 | 16,048 | 17 | 26 | 1 |
| tj2:cal-gzip-2m | 2,602,314 | 113,310 | 29 | 1 |
| tj2:cal-writer-8m | 16,080 | 8,388,608 | 157 | 1 |
| tj1cal:true | 26,936 | 0 | 26 | 0 |
| tj1cal:spin-90ms | 16,048 | 17 | 26 | 1 |
| tj1cal:spin-700ms | 16,048 | 17 | 26 | 1 |
| tj1cal:gzip-stdout-4m | 4,222,314 | 225,544 | 29 | 1 |
| tj1cal:write-16m | 16,080 | 16,777,239 | 285 | 2 |
| tj1e2e:tiny-true | 26,936 | 0 | 26 | 0 |
| tj1e2e:small-gzip | 422,314 | 15,217 | 29 | 1 |
| tj1e2e:mid-gzip | 30,132,314 | 1,155,115 | 29 | 1 |
| tj1e2e:file-writer | 16,080 | 16,777,239 | 285 | 2 |
| tj1e2e:cpu-spin | 16,040 | 17 | 26 | 1 |

The dependency-bytes column of the small helper programs is the size of the arguments they read,
not a claim that the program reads 16 KB of data. It is the weakest feature and the fit gives it a
small weight.

## 4. Agreement on each held-out host, under all three constructions

Same 102 rows, same features, same rotations, same cut. Only the label's unit and `D` samples change.

| construction | rotation | rows | row agreement | workload agreement | false repays | false refusals |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `child-runtime-adaptive-D` | 1 (host-c) | 27 | 21 (77.8 %) | 7/9 (77.8 %) | 6 | 0 |
| | 2 (host-b) | 18 | 12 (66.7 %) | 4/6 (66.7 %) | 3 | 3 |
| | 3 (host-a) | 57 | 38 (66.7 %) | 13/19 (68.4 %) | 16 | 3 |
| `wall-adaptive-D` | 1 (host-c) | 27 | 24 (88.9 %) | 8/9 (88.9 %) | 3 | 0 |
| | 2 (host-b) | 18 | **18 (100 %)** | **6/6 (100 %)** | 0 | 0 |
| | 3 (host-a) | 57 | 42 (73.7 %) | 15/19 (78.9 %) | 10 | 5 |
| `wall-native-D` (primary) | 1 (host-c) | 27 | 20 (74.1 %) | 7/9 (77.8 %) | 3 | 4 |
| | 2 (host-b) | 18 | 9 (50.0 %) | 3/6 (50.0 %) | 3 | 6 |
| | 3 (host-a) | 57 | 36 (63.2 %) | 13/19 (68.4 %) | 18 | 3 |

The same held-out host therefore scores **50 %, 66.7 % or 100 %** on rotation 2 depending on the
construction. That spread is the result, and no construction is dropped from the record.

### The frozen gate, as it bears on this split

PROTOCOL §7 says "workload agreement is at least 4 of 5". The held-out splits hold **9, 6 and 19**
workloads, so the sentence is undefined here. Two readings are possible and both are now computed
for every rotation:

* **literal count:** workload agreement ≥ 4;
* **fraction:** workload agreement / workloads ≥ 0.8 (4 of 5 read as 80 %).

Row accuracy is fixed at ≥ 0.75 and gives the same answer under both readings.

| construction | rotation | row ≥ 0.75 | literal: workloads ≥ 4 | literal: both gates | fraction: workloads ≥ 80 % | fraction: both gates |
| --- | --- | --- | --- | --- | --- | --- |
| `child-runtime-adaptive-D` | 1 | pass | pass (7) | **pass** | fail (77.8 %) | fail |
| | 2 | fail | pass (4) | fail | fail | fail |
| | 3 | fail | pass (13) | fail | fail | fail |
| `wall-adaptive-D` | 1 | pass | pass (8) | **pass** | pass (88.9 %) | **pass** |
| | 2 | pass | pass (6) | **pass** | pass (100 %) | **pass** |
| | 3 | fail | pass (15) | fail | fail (78.9 %) | fail |
| `wall-native-D` (primary) | 1 | fail | pass (7) | fail | fail (77.8 %) | fail |
| | 2 | fail | fail (3) | fail | fail (50.0 %) | fail |
| | 3 | fail | pass (13) | fail | fail (68.4 %) | fail |

**What the verdict uses, and what it does not.** The verdict is read under the primary construction
`wall-native-D`. There, no rotation passes either reading: rotation 1 fails row accuracy at 74.1 %,
rotation 2 fails both terms at 50.0 %, rotation 3 fails row accuracy at 63.2 %. **The hypothesis is
not supported.**

**Stated plainly:** under `wall-adaptive-D`, rotations 1 and 2 pass both gates under both readings,
and only rotation 3 fails (row accuracy 73.7 %, workload fraction 78.9 %). Under
`child-runtime-adaptive-D`, rotation 1 passes both gates under the literal reading and fails the
fraction reading. So "every rotation fails a frozen threshold" was true only of the construction
this record happened to publish, and only under the fraction reading; it is not true of the data
under all defensible constructions. The earlier sentence is withdrawn.

**The alternative constructions do not establish generalisability.** They change only the label's
unit and its direct-cost sample, on the same exposed rows, with no fresh data and with no choice
registered before the fit. A grade that moves from 50 % to 100 % on one held-out host when that
choice changes is a statement about the choice, not evidence about other hosts. The primary
construction is the one a frozen definition names, and under it no rotation passes.

The gate itself is the defect: a frozen threshold that cannot be computed on the frozen split is not
a threshold. PROTOCOL §10 A1 records the ambiguity, both readings, and the change a future freeze
needs (a fraction with an explicit denominator, or counts fixed per split size, written before any
fit is run). No threshold was lowered to obtain any of this: the fraction reading is the stricter of
the two, and both are printed for every cell.

Fitted coefficients under the primary construction, for the record only (they are not a product
rule):

| rotation | intercept | dependency | output | events | restored pieces |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | −4.251 | +0.150 | −0.064 | +1.302 | −2.064 |
| 2 | −3.978 | +0.162 | −0.056 | +1.038 | −1.335 |
| 3 | −6.339 | +0.059 | −0.074 | +0.790 | +4.803 |

The sign of the restoration term flips in rotation 3. That is a warning about four features on 19
workloads, and it is printed rather than hidden. The coefficients of the other two constructions are
in `evidence/analysis.json`.

## 5. Where it fails, under the primary construction

**The cheap commands.** `tj2:cal-emit`, `tj1cal:true`, `tj1e2e:tiny-true` and `tj1e2e:small-gzip`
were predicted to repay, with predicted `R` between 0.044 and 0.954, and measured `R` between 2.373
and 27.322. The model sees almost no bytes and almost no events, so it predicts almost no work.

**A false refusal in the other direction.** `tj2:cal-gzip-2m` was predicted 1.246 on host-c and
1.456 on host-b against measured 0.497–0.513 and 0.475–0.497: it repays and was refused. In rotation
3, `tj1cal:write-16m` was predicted 15.446 against a measured 0.816–0.982. Training on host-b and
host-c only had seen no 16 MiB writer whose trace repays, so the fit put a large positive weight on
restored pieces.

**The favoured explanation, not a measured cause.** The model form has no additive term for fixed
per-invocation overhead (startup, guard evaluation, record lookup), which would explain the cheap
commands. No fit with such a term was run, and the explanation is offered after the result was seen.
It is the explanation this record favours; it is not tested here, and §4 shows the picture moves
with the label's construction.

## 6. The label is not stable on one host

Under the primary construction, four host-workload pairs cross the `R = 1` cut across three rounds:

| host | workload | `R` per round | move |
| --- | --- | --- | ---: |
| host-a | `tj2:cal-gzip-2m` | 0.864 → 9.999 → 0.901 | 11.6× |
| host-a | `tj2:cal-spin-150` | 0.539 → 1.466 → 0.445 | 3.3× |
| host-a | `tj2:ho-spin-250` | 0.494 → 0.245 → 1.121 | 4.6× |
| host-c | `tj2:ho-gzip-1m5` | 1.004 → 0.972 → 1.019 | 1.05× |

The last one sits on the cut (1.004, 0.972, 1.019); its "crossing" is a rounding-scale move and is
listed for completeness, not as evidence of instability.

This table is not the `unstable_same_host` field of `evidence/analysis.json`. That field holds the
same-host pairs whose `R` moved by at least 2× across rounds — five of them, including
`tj2:cal-writer-8m` on host-a (4.838 → 54.988, never crossing) and leaving out host-c's
`tj2:ho-gzip-1m5`, which is in this table. The field's name says "unstable"; its content is a
largest-move list. It keeps that name and content here, because renaming it would change the
analysis blob; read it as "moves of at least 2×" and read the four crossings from this table.

The earlier version of this record named three rows by their min and max and called them three
"different labels". Only one of those pairs, `tj2:ho-digest-3m` on host-a, changes its *label*
(0.574, 0.746, 1.328 — repays, repays, does not), and it does so only under the published
child-runtime construction: under the primary construction its `R` is 2.579, 3.136, 3.241 and it
never repays. The heading and the count are corrected here. Under the primary construction the four
pairs above cross the cut, and every other one of the 34 host-workload pairs stays on one side.

## 7. Separate diagnostic: one quiet re-measurement

Not part of the fit, no label, and it changes no TJ-ADMIT-002 number.

TJ-ADMIT-002 recorded `cal-gzip-2m`'s cold trace on host-a as 82.24, 1389.30 and 106.10 ms. Three
fresh cold traces in fresh caches on the same host and the same input now read:

| run | cold wall ms | child runtime ms | decision |
| --- | ---: | ---: | --- |
| 1 | 57.803 | 37.245 | Executed |
| 2 | 65.966 | 37.323 | Executed |
| 3 | 51.344 | 31.924 | Executed |

Median cold wall: 57.803 ms. **The 1,389.30 ms round did not repeat.** The diagnostic is quieter than
TJ-ADMIT-002's median of 106.10 ms as well. Both records stand: TJ-ADMIT-002's number is what that
run measured, and this diagnostic is what a later run measured. It cannot soften TJ-ADMIT-002 and
does not: that study's verdict is that the single-host result does not reproduce across hosts.

## 8. What could not be measured

* A held-out set of fresh workloads. All 102 rows are exposed; the host split is the only holdout.
* Independence between rows. The same workload appears three times per host; there are 19 distinct
  workloads, four features and one model form. No confidence interval beyond the printed round spread
  is claimed, and none would be sound.
* Features on another kernel. `features.py` ran on host-a only. If host-b's kernel records different
  syscalls for the same binary, the features are wrong for that host and this record cannot see it.
* A per-identity predictor. Every window here is five invocations; nothing tests how the prediction
  improves after many reuses.
* **Host-b's three output-file workloads.** `ho-copy-2m`, `ho-writer-32m` and `cal-writer-8m` were
  never recorded on host-b (§2). Restoration was never tested on that host, and rotation 2 has six
  workloads instead of nine.
* **A pre-registered label construction.** PROTOCOL §1 names no unit and no `D` sample, so the three
  constructions in §4 are a post-hoc sensitivity check, not a pre-registered choice. The primary is
  the one a frozen definition names, but this study's own protocol did not name it.
* **Why the 1,389.30 ms round happened.** The diagnostic shows it did not repeat; it cannot say
  what caused it.
* The feature pass and the cold traces cannot be re-run from this repository alone: the `tracejit`
  binary (`8cfcc910…`) is not committed. The committed `features.json` is checked for internal
  consistency, not re-measured.

## 9. Reproduction

```bash
git checkout 950cfa9fe3287266561d7adf806955a4ecd8ed75
cargo build --locked --release --bin tracejit
python3 research/tj-cost-001/features.py
python3 research/tj-cost-001/analyze_cost.py
python3 research/tj-cost-001/remeasure_gzip_cold.py
```

`features.py` and `remeasure_gzip_cold.py` are unchanged since the freeze. `analyze_cost.py` is not:
it now grades the three constructions and both gate readings, and it writes
`evidence/analysis.json` (sha256 `fcd26fb9a9e7a5fe5f75feec89ee4e017c223016c9b1d01e40204d0eba2d1790`)
with every row's `D`, `C`, `H`, `R`, unit and construction beside the prediction, and with all nine
dropped rows listed. The committed `features.json` and `gzip-cold-diagnostic.json` are the frozen
ones: sha256 `a970e286218a019c302b64152e8bfef872c48e278146f465fd9cd4c012a125e7` and
`9218d186a050cc0392d9863bea390421000af7882da65aec007363ca6e6b3306`.
