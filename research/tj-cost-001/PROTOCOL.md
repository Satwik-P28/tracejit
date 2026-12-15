# TJ-COST-001 — host-independent cost estimation for adaptive admission

Status: **frozen before any run of this study**. This file and the three scripts beside it are one
freeze commit; that commit is also the last commit before the first measured run. Nothing in
§1–§9 changes after the freeze; corrections go to §10 as dated amendments.

| item | value |
| --- | --- |
| Question | Can admission profitability be predicted from host-independent quantities alone, better than a constant? |
| Base | `main` `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` |
| Branch | `research/tj-cost-001-host-independent-cost` |
| Unit of work | `research/tj-cost-001/` only |
| Product code | **not modified**. No admission rule, threshold, guard, classifier or default changes |
| Spend | zero |
| Merge | draft PR only |

## 1. What is predicted

For one identity, one 5-invocation window on unchanged input, the samples a cache records are the
direct cost `D`, the cold traced cost `C` and the hit cost `H`. The quantity of interest is the
repayment ratio

    R = (C + 4 H) / (5 D)

and the label is **`repays` iff `R < 1`** — the trace plus four hits costs less than five direct
runs. This is a prediction of whether a trace repays its own cost. It is **not** a millisecond
ceiling, not a per-host constant, and not a gate for the product.

`R` is a ratio of three quantities measured in one unit in each row, so the label is unit-free:
`wall` in TJ-ADMIT-002's e2e-adjacent rows and `child runtime` in its `runtime_ns` rows are never
mixed inside one row. The label is the measured outcome; the prediction is what the model says
before the cost is known.

## 2. Data, and why it is exposed

All cost samples come from records already committed in this repository:

| source | rows | host |
| --- | --- | --- |
| `research/tj-admit-002/evidence/host-a.json`, `host-b.json`, `host-c.json` | per host, per workload, 3 rounds | host-a, host-b, host-c |
| `research/tj-admit-001/evidence/host_calibration*.json` | 5 workloads × 3 runs, child runtime | host-a |
| `research/tj-admit-001/evidence/e2e.json` | 5 workloads × 3 rounds, wall clock | host-a |

**These samples are exposed, not fresh.** Every row was used in an earlier study's decision, and
TJ-ADMIT-002's own calibration set was used to choose that study's ceilings. No row here is a
holdout for model selection. The only holdout in this study is a **whole host** (§4).

Rows are dropped, never repaired, when the underlying record did not reuse (TJ-ADMIT-002 host-b's two
output-file rows) or when a feature cannot be extracted. Every drop is listed in the record.

## 3. Features

Four host-independent quantities, extracted once into `evidence/features.json`:

| feature | definition |
| --- | --- |
| `input_bytes` (dependency volume) | total bytes of the regular files the command line names in its working directory |
| `output_bytes` (output size) | bytes the record must produce: stdout, stderr and declared output files |
| `tracing_events` (tracing events) | the record's own `effect_counts`: reads + writes + controls |
| `restore_files` (restoration work) | number of pieces a hit restores: declared output files plus a stdout stream plus a stderr stream |

`features.py` records each command once with `--admission always` in a fresh cache on host-a and
reads those fields from the JSON report. It discards the timing of that pass; timing is never a
feature. The claim under test is that these counts are properties of the program and its effects,
not of the host's speed. If another kernel records different syscalls for the same program, that is
a limitation of the features and is reported, not corrected.

The host-dependent timings (`D`, `C`, `H`, and the derived `R`) are kept beside every row as a
diagnostic only, in `evidence/analysis.json`.

## 4. Splits

Whole hosts are held out. Three rotations, fixed before fitting:

| rotation | training rows | held-out host |
| --- | --- | --- |
| 1 | host-a and host-b (TJ-ADMIT-002), plus host-a's TJ-ADMIT-001 rows | host-c |
| 2 | host-a and host-c (TJ-ADMIT-002), plus host-a's TJ-ADMIT-001 rows | host-b |
| 3 | host-b and host-c (TJ-ADMIT-002) only | host-a |

In rotation 3 the TJ-ADMIT-001 rows are excluded from training, because they were measured on
host-a and would leak the held-out host. No rotation uses a held-out host's rows for fitting, for
choosing a feature, or for choosing the cut.

## 5. Model

One model, frozen before fitting:

    log R  =  a + b1 log(1 + input_bytes) + b2 log(1 + output_bytes)
                + b3 log(1 + tracing_events) + b4 log(1 + restore_files)

Ordinary least squares on the training rows only, one intercept, **no host term and no per-host
constant**. The prediction is `exp(model)`; the predicted label is `predicted R < 1`.

## 6. Grading

Per rotation, on the held-out host:

* row agreement: correct rows / all rows, with the count of **false repays** (predicted repay,
  measured not) and **false refusals** (measured repay, predicted not);
* workload agreement: for each workload, the majority measured label against the majority predicted
  label, counted over its rounds;
* the full list of rows that disagree, with measured and predicted `R`.

The study reports **the agreement it gets**. A low agreement is the answer, not a defect to tune
away. The cut stays at `R < 1`, the feature list stays as above, and no coefficient is changed
after a held-out host is scored.

## 7. What counts as evidence for the hypothesis

The hypothesis is "host-independent quantities predict repayment". It is **supported** only if, in
all three rotations, workload agreement is at least 4 of 5 and row accuracy is at least 0.75, with
no rotation in which every held-out row is labelled the same way by the model while the measured
labels are mixed. Otherwise the record says the hypothesis **is not supported**, and keeps the
numbers. No threshold in §1, §5 or §6 moves to obtain the other answer.

## 8. Failure conditions and limits

A rotation is **invalid** if any of these occurs, and it is reported, not repaired:

* a training or test row's features are missing, or the design matrix is singular;
* a row's label cannot be computed because the recorded arms did not reuse;
* any script in this study raises.

Limits stated now: about 20 distinct workloads, four features, one model form, three hosts, and
repeated rounds from the same workloads. This is a small sample. Rows are not independent:
the same workload appears three times per host. No confidence interval is claimed beyond the
per-round spread that the record prints.

## 9. Separate diagnostic: one quiet re-measurement

Not part of the fit and not a label. `remeasure_gzip_cold.py` repeats host-a's `cal-gzip-2m` cold
trace three times, in fresh caches, on the same generated input. TJ-ADMIT-002 recorded that row's
cold cost as 82.24, 1389.30 and 106.10 ms. The diagnostic exists to say whether the 1,389.30 ms
round is repeatable on a quiet host.

It changes no TJ-ADMIT-002 number, softens no claim, and cannot alter that study's verdict. If it
disagrees with the earlier value, both numbers stand and the record says so.

## 10. Amendments

A single mechanics run of `features.py` and a one-row smoke run of `analyze_cost.py` were executed
before this freeze to check that the report fields exist and the scripts run. Their output is not
committed and no label, feature or coefficient comes from them.

### A1 — 2026-12-14, after the independent review of head `1d5d5fc`

Post-hoc. It changes no number, no cut, no feature and no threshold in §1–§9, and it cannot upgrade
or downgrade a result. It records four things the frozen text left open or wrong.

Read with this amendment, the study is a **retrospective exploratory analysis, not prospective
confirmation**: this protocol postdates its own data, the label construction is underspecified, and
the workload gate is ambiguous on this split.

**The label's construction (§1).** §1 fixes `R = (C + 4H) / (5D)` and says the unit is never mixed
inside a row, but it names no unit and no sample for `D`. Three constructions are defensible and
are now graded side by side in `REPORT.md` §4 and `evidence/analysis.json`: child runtime with `D`
= the adaptive arm's first invocation (the construction this record first published), wall clock
with the same `D`, and wall clock with `D` = the median of the five native runs. The third is
primary, because it is the only one a frozen definition names: TJ-ADMIT-002 froze wall clock as its
primary unit and defined `D` as the median of the five native runs, and its child-runtime analysis
is its A1, added after its primary analysis was seen. The grade moves with the construction:
rotation 2 reads 12/18, 18/18 and 9/18.

**The workload gate (§7).** "At least 4 of 5" is not defined on the held-out splits of 9, 6 and 19
workloads. Two readings are printed for every cell: the literal count (agreement >= 4) and the
fraction (agreement / workloads >= 0.8). The workload result, per rotation and per construction, is
the table REPORT §4 prints:

| construction | rotation 1 (9 workloads) | rotation 2 (6) | rotation 3 (19) |
| --- | --- | --- | --- |
| `child-runtime-adaptive-D` | 7/9: literal pass, fraction fail | 4/6: literal pass, fraction fail | 13/19: literal pass, fraction fail |
| `wall-adaptive-D` | 8/9: literal pass, fraction pass | 6/6: literal pass, fraction pass | 15/19: literal pass, fraction fail |
| `wall-native-D` (primary) | 7/9: literal pass, fraction fail | 3/6: literal fail, fraction fail | 13/19: literal pass, fraction fail |

Row accuracy under the primary construction is 74.1 %, 50.0 % and 63.2 %, so no rotation passes
either reading there. The record reads its verdict under the primary construction and prints both
readings for every cell; it does not choose a reading after seeing a result. An earlier sentence in
this amendment said that under the literal count all three rotations pass and under the fraction
none does. That was wrong: it fails for the primary construction in rotation 2 (3 of 6) and for
`wall-adaptive-D` (8/9 and 6/6 pass the fraction), and it contradicts REPORT §4. This table replaces
it. A future freeze must write the gate as a fraction with an explicit denominator, or as counts
fixed per split size, before any fit is run.

**Provenance (§2).** The labels were measured in `8c2dc9b`, four commits before this protocol. The
freeze is a true ancestor of the result and of the three scripts' output, but it postdates the data
it grades. This protocol does not precede its labels.

**The smoke-run sentence above.** As frozen, neither script has a single-row mode, so a one-row
smoke run of the frozen `analyze_cost.py` was not possible. The mechanics checks were made against
copies and are not runs of the frozen files. No feature value, coefficient or number in this record
comes from them.

**The drop count in §2.** §2 says "TJ-ADMIT-002 host-b's two output-file rows". That count is wrong.
Nine five-invocation rows are dropped: three workloads on host-b (`ho-copy-2m`, `ho-writer-32m`,
`cal-writer-8m`), three rounds each, every one `Ineligible` on permission completeness. The "two"
counted workloads in that study's holdout population, not rows. The frozen sentence is left in place
and corrected here; `evidence/analysis.json` lists all nine rows with their decision and reason, and
REPORT §2 prints the arithmetic 81 − 9 + 30 = 102.

**The `unstable_same_host` field.** In `evidence/analysis.json` that field holds the same-host pairs
whose `R` moved by at least 2× across rounds: five of them, including `cal-writer-8m` on host-a,
which never crosses the cut, and excluding host-c's `ho-gzip-1m5`, which does. It is a largest-move
list, not the crossing list REPORT §6 prints. The field keeps its frozen name and content because
renaming it would change the analysis blob; read it as "moves of at least 2×" and read the four
crossings from REPORT §6.
