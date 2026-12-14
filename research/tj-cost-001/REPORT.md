# TJ-COST-001 — host-independent cost estimation for adaptive admission

Status: research record, draft for review. **The hypothesis is not supported.** Host-independent
structural quantities do not predict whether a trace repays its own cost well enough on held-out
hosts. The negative result is kept, and no product rule changes.

| item | value |
| --- | --- |
| Question | Can admission profitability be predicted from host-independent quantities alone? |
| Answer | **No, not at the frozen thresholds.** Row agreement 77.8 %, 66.7 %, 66.7 % in the three host rotations |
| Base | `main` `c8785ff3a3f9adb829254f7b46d74be1f0b0c9d3` |
| Branch | `research/tj-cost-001-host-independent-cost` |
| Frozen protocol | `research/tj-cost-001/PROTOCOL.md`, blob `cddf03075d3dc08acbe3c8b23d68a9ddc6058446`, sha256 `82be484b48d9fe6affbdcc834bf246f8c663baac269b4381aed6ffd87e05ff17` |
| Freeze commit | `950cfa9fe3287266561d7adf806955a4ecd8ed75` — the protocol and its three scripts, pushed before any run of this study |
| Product code | not modified |

## 1. What was predicted

For one identity and one 5-invocation window the record holds a direct cost `D`, a cold traced cost
`C` and a hit cost `H`. The frozen label is the repayment ratio

    R = (C + 4H) / (5D),   repays iff R < 1.

The prediction came from four host-independent quantities and nothing else: dependency bytes,
output bytes, tracing events, and the number of pieces a hit restores. The model was one least-
squares line on `log R` with one intercept, no host term and no host-specific constant.

## 2. Data, and what it is not

102 rows from records already committed:

* TJ-ADMIT-002: 3 hosts × 9 workloads × 3 rounds. Two host-b rows are absent because that host could
  not record an output-file identity; they are not replaced.
* TJ-ADMIT-001 calibration: 5 workloads × 3 runs, child runtime.
* TJ-ADMIT-001 e2e: 5 workloads × 3 rounds, wall clock.

**These samples are exposed, not fresh.** Every one was used in an earlier study, and TJ-ADMIT-002's
calibration set was used to choose that study's own ceilings. Nothing here is a fresh holdout for
model selection. The only holdout is a whole host, and the split was frozen before fitting:

| rotation | training | held-out host |
| --- | --- | --- |
| 1 | host-a + host-b, plus host-a's TJ-ADMIT-001 rows | host-c (27 rows) |
| 2 | host-a + host-c, plus host-a's TJ-ADMIT-001 rows | host-b (18 rows) |
| 3 | host-b + host-c only | host-a (57 rows) |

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

## 4. Agreement on each held-out host

Frozen thresholds: row accuracy at least 0.75 **and** workload agreement at least 4 of 5, in every
rotation.

| rotation | held-out host | rows | row agreement | workload agreement | false repays | false refusals |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 | host-c | 27 | 21 (77.8 %) | 7/9 (77.8 %) | 6 | 0 |
| 2 | host-b | 18 | 12 (66.7 %) | 4/6 (66.7 %) | 3 | 3 |
| 3 | host-a | 57 | 38 (66.7 %) | 13/19 (68.4 %) | 16 | 3 |

Every rotation fails at least one frozen threshold: rotation 1 misses the workload fraction,
rotations 2 and 3 miss both. **The hypothesis is not supported.** The cut, the model form and the
feature list were not changed after these numbers were seen.

Fitted coefficients, for the record only (they are not a product rule):

| rotation | intercept | dependency | output | events | restored pieces |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | −4.149 | +0.109 | −0.056 | +1.351 | −2.799 |
| 2 | −4.001 | +0.127 | −0.052 | +1.098 | −1.963 |
| 3 | −6.723 | +0.046 | −0.074 | +0.850 | +4.472 |

The sign of the restoration term flips between rotations. That is a warning about four features on
19 workloads, and it is printed rather than hidden.

## 5. Where it fails

**The cheap commands.** `tj2:cal-emit` (`/bin/echo`-sized work), `tj1cal:true`,
`tj1e2e:tiny-true` and `tj1e2e:small-gzip` were all predicted to repay, with predicted `R` between
0.03 and 0.56, and measured `R` between 2.3 and 26.4. The model sees almost no bytes and almost no
events, so it predicts almost no work, and it has no term for the fixed cost every hit carries:
process startup, guard evaluation and record lookup. On a cheap command that fixed cost is the whole
story, and it is not one of the four host-independent quantities.

**`tj2:ho-copy-2m` on host-c.** Predicted 0.426, measured 3.467 to 3.766. The copy moves 2 MiB and
has 62 events, so the model expects a large native cost, but host-c runs it in about 1 ms and the
trace costs 16 ms cold.

**A false refusal in the other direction.** In rotation 3, `tj1cal:write-16m` was predicted 9.071
against a measured 0.816 to 0.982. Training on host-b and host-c only had seen no 16 MiB writer
whose trace repays, so the fit put a large positive weight on restored pieces and refused a row
that repays.

So the failures are systematic, not noise: the model cannot represent fixed per-invocation
overhead, and its two largest terms move with whichever workloads happen to be in the training set.

## 6. The same host, the same row, a different label

The label is not stable on one host, which bounds any predictor built on it. Three workload-host
pairs moved by more than 2× across three rounds:

| host | workload | `R` across rounds | move |
| --- | --- | --- | ---: |
| host-a | tj2:cal-writer-8m | 2.390 → 7.996 | 3.35× |
| host-a | tj2:ho-digest-3m | 0.574 → 1.328 | 2.31× |
| host-a | tj1e2e:file-writer | 2.953 → 6.388 | 2.16× |

`ho-digest-3m` crosses the cut on the same host with no change to the program or the input: it
repays in one round and does not in another. A predictor of a quantity that flips on one machine
cannot be expected to transfer to another.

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
does not: the TJ-ADMIT-002 verdict is that the single-host result does not reproduce across hosts.

## 8. What could not be measured

* A held-out set of fresh workloads. All 102 rows are exposed; the host split is the only holdout.
* Independence between rows. The same workload appears three times per host; there are 19 distinct
  workloads, four features and one model form. No confidence interval beyond the printed round spread
  is claimed, and none would be sound.
* Features on another kernel. `features.py` ran on host-a only. If host-b's kernel records different
  syscalls for the same binary, the features are wrong for that host and this record cannot see it.
* A per-identity predictor. Every window here is five invocations; nothing tests how the prediction
  improves after many reuses.

## 9. Reproduction

```bash
git checkout 950cfa9fe3287266561d7adf806955a4ecd8ed75
cargo build --locked --release --bin tracejit
python3 research/tj-cost-001/features.py
python3 research/tj-cost-001/analyze_cost.py
python3 research/tj-cost-001/remeasure_gzip_cold.py
```

Evidence: `evidence/features.json`, `evidence/analysis.json`, `evidence/gzip-cold-diagnostic.json`.
`analysis.json` keeps every row's `D`, `C`, `H`, `R` and label beside the prediction, so a reader can
recheck any disagreement.
