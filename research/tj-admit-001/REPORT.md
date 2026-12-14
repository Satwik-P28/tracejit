# TJ-ADMIT-001 — adaptive admission from measured host costs

Status: research record, revision 2. Branch `feature/tj-admit-001-adaptive-admission`, based on
`main` `ed18578`. Zero external spend; one local Linux x86_64 host (2 vCPU, kernel 7.0.0-38,
glibc 2.39, Landlock ABI 8, ext4 workspace, `/tmp` overlayfs).

Revision 1 built the rule from the B2 cost model of another machine and was reviewed at `0ceaeca`
(CHANGES REQUIRED, `research/tj-admit-001-review.md` on `review/tj-admit-001`). Revision 2 acts on
that review: the estimates are now measured on the host the rule runs on, the unsupported
extrapolation is gone, the correctness benchmark restores an output file and compares stderr, and
the restore evidence ships with this record. Every number below was printed by a command in §10.

## 0. Verdicts

| question | answer |
| --- | --- |
| Does B2 reproduce from the committed artifact? | **yes** — fit, 14/20 losses, and the 128-repeat gcc row all reproduce (§2) |
| Does the restore evidence hold up? | **yes, and it is merged**: `research/tj-restore-001/README.md` and `session.json` at `main` `c0a24f7` (§1.2) — median per-hit restore share **95.5 %**, 26.01 ms of a 27.24 ms median hit, over 39 hits |
| Does the rule now use measured host costs instead of a cross-host fit? | **yes**: two ceilings measured here, plus per-identity measurements that replace them; nothing is extrapolated (§3) |
| Does it stop the 14 net losses B2 found? | **yes offline**, as in revision 1: the revision-1 fit refuses all 14 and saves +3,982.49 ms over the 20 rows. That evaluation is kept as a historical benchmark only (§5.2) |
| Does it pay on this host? | **partly**: offline on this host's own measured rows it is **+1,126.22 ms against never-admitting** and **−373.65 ms against always-admitting**; end to end it is +2,041.87 ms against native and −814.61 ms against always (§7) |
| Does it flip a net loss end to end? | **it stops one**: `tiny-true` is a 31.71 ms loss under always and is refused, 8.98 ms better than always. `small-gzip` is traced and stays a loss (+54.35 ms over native); it is 7.79 ms worse than always. No workload becomes a win over native (§7.1) |
| Is correctness affected? | **no measured difference**: 225 invocations, and after every one the adaptive and always arms matched native in stdout bytes, **stderr bytes**, exit status and the **content, mode and size of the restored 16 MiB output file** (§7.3) |

## 1. Evidence read first

### 1.1 B2 and the corpus

| id | what it says | where |
| --- | --- | --- |
| B2 | `C = 95.93 + 1.119 D` ms, `H = 38.18 + 0.048 D` ms, 14/20 timed rows net losses, `gcc-noopt-compile` needs 128 repeats | `research/b2-e2e-cost-model.md` (branch `research/b2-e2e-cost-model`, commit `ecdf99d`) |
| E1 | the 20 timed rows B2 fits | `benchmarks/results/phaseaa/results.json`, sha256 `9fa3e85f…b2773` |

### 1.2 The restore evidence at `main`

The restore measurement is a **merged** record, not a citation to an unmerged branch, and it is not
represented here by any substitute:

| item | value |
| --- | --- |
| record | `research/tj-restore-001/README.md` at `main` `c0a24f7` (merged as PR #91), git blob `58693b6114af3d5043b922916ca8fd98f1d2b9b0`, 28,453 bytes |
| its measured session | `research/tj-restore-001/session.json`, git blob `60c1018b153042e3bbfbc63249c762343b443eb9`, 30,564 bytes; one run of `measure.py` |
| harness | `research/tj-restore-001/measure.py` (blob `b9ee2d90…`) on `workload.c` (blob `1f78eeb8…`): 64 KiB in, 16 MiB out |
| the second record | `research/tj-restore-002` exists on branch `research/tj-restore-002-independent-host` at `18d8a64`; it is not on `main` and nothing here depends on it |

**The statistic, plainly: the median per-hit restore share — 26.01 ms of a 27.24 ms median hit, 95.5 %,
over 39 hits.** The share is the median of the per-sample ratios `cas_restore_ns / runtime_ns`, not
the ratio of the two medians. The README states that figure and attributes it to TJ-EXP-002's 39
benign hits; its own session then measures the same shape at a larger n:

| measurement | hits | median hit ms | median restore ms | median restore share | build |
| --- | ---: | ---: | ---: | ---: | --- |
| quoted figure | 39 | 27.24 | 26.01 | **95.5 %** | tracejit 0.3.0-beta.1, sha256 `6852c704…` |
| TJ-RESTORE-001 `off` arm | 50 | 29.423 | 27.902 | **0.9499** | tracejit 0.3.0-beta.1, sha256 `4a7eff8a…` |
| TJ-RESTORE-001 `on` arm (`--elide-identical-restore`) | 50 | 7.120 | 5.604 | **0.7842** | the same build |

`verify_restore_share.py` exit 0: it recomputes both arms from the copy of `session.json` shipped
here (byte-identical, sha256 `b44e98753aadc3644172dadd03848a35700a0b79ac4f79929c7f65ceb15fcdf0`), matches the session's own summary exactly and the README's
table to the precision the README prints.

What this supports, and what it does not. It supports one fact this record needs: **a hit can be
restore-dominated** — there the hit cost twice the direct run (27.24 against 13.66–14.18 ms). §3.1
measures the same shape on this host: the 16 MiB restoring identity's hit is 35.61 ms, the largest hit
in the matrix, against a 43.99 ms run. It does not give a hit intercept for a cost model: a 27.24 ms
hit is one workload on one host, not a constant, and it says nothing about the trace premium. The rule
uses neither.

## 2. B2 reproduction

`python3 research/tj-admit-001/reproduce_b2.py` (exit 0, "B2 REPRODUCES") reads the committed artifact,
checks its digest, and recomputes every claim.

| claim | B2 | recomputed |
| --- | --- | --- |
| cold fit `C = a + b D` | 95.93 ms, 1.119, R² 0.871 | **95.93 ms, 1.119, R² 0.871** |
| hit fit `H = a + b D` | 38.18 ms, 0.048, R² 0.097 | **38.18 ms, 0.048, R² 0.097** |
| net-loss rows | 14 of 20 | **14 of 20** |
| rows where `H < D` | 6 of 20 | **6 of 20** |
| `gcc-noopt-compile` break-even | 128 | **128** |

Break-even is the committed harness definition (`benchmarks/realworld_v2/runner.py:989-994`):
`n* = max(1, ceil((C − D) / (D − H)))` **repeats after the cold run**; total invocations are
`N* = n* + 1`. Both units are stated so the gcc figure is unambiguous: B2's 128 is the repeat count,
so the row needs 129 invocations. The n* formula agrees with the artifact's recorded
`break_even_repeats` in **20 of 20** rows.

The fit reproduces, and it is still the wrong instrument for this host: R² 0.097 for `H`, and the
per-row over-estimate of the intercept is 2.0–2.9× on the small rows. §5.2 keeps the measurement
made with it; §3 replaces it.

## 3. The rule, from measured host costs

### 3.1 What is measured, and how

`python3 research/tj-admit-001/calibrate_host.py --rounds 5` measures five representative commands in
fresh caches: one direct run and one cold traced run followed by three hits per round, outputs removed
before every invocation. All three costs are the report's `runtime_ns` (the child's own runtime, the
same unit the cache stores for `direct_ns` and `hit_ns`), so a premium `C − D` is a difference of like
quantities.

| row | D ms | C ms | H ms | premium `C−D` ms |
| --- | ---: | ---: | ---: | ---: |
| `true` | 0.42 | 2.67 | 1.12 | +2.24 |
| `spin-90ms` | 48.37 | 41.04 | 1.10 | −7.32 |
| `spin-700ms` | 266.97 | 259.57 | 1.13 | −7.40 |
| `gzip-stdout-4m` | 60.06 | 55.01 | 2.89 | −5.05 |
| `write-16m` (16 MiB output, restored on every hit) | 43.99 | 73.55 | **35.61** | **+29.56** |

Three rows show a **negative** premium: the traced run measured *faster* than the direct run. That is
this host's noise, not a property of tracing, and it is reported rather than smoothed away. The
constant that matters is a ceiling, so noise in the direction of "the premium is small" is the safe
direction.

Constants, all in ns, from the largest per-row medians of the matrix:

| constant | value | meaning |
| --- | ---: | --- |
| `HOST_HIT_CEILING_NS` | 35.606 ms | the largest hit measured here: the 16 MiB restore |
| `HOST_PREMIUM_CEILING_NS` | 29.560 ms | the largest premium measured here: the same 16 MiB restore |
| `HOST_HIT_MIN_NS` | 1.100 ms | the smallest hit measured here |
| `BOOTSTRAP_BUDGET_NS` | 2 s | cumulative exploration budget per cache |
| `WRONG_COST_MARGIN` | 25 % | the cost of being wrong |

The unit test `the_constants_match_the_committed_calibration` parses
`evidence/host_calibration.json` and fails if any constant drifts from the measurement, so the numbers
in the binary and in the record cannot separate.

**The spread of the measurement is larger than any tuning question here.** A second run
(`calibrate_host.py --remeasure`, `evidence/host_calibration_remeasure.json`) measured a hit ceiling of
22.652 ms and a premium ceiling of 9.020 ms: **−36.4 %** and **−69.5 %** against the constants. The
constants are the larger of the runs, which is the conservative choice, and the residual risk of
over-reserving is that the rule bootstraps an identity it could have admitted. On this 2-vCPU VM,
timings of the same binary vary by ±30 %; the record states the spread instead of choosing a run that
looks good.

### 3.2 The rule

Notation, all measured, per invocation of one cache identity:

* `D` — measured runtime of this identity (the cache's `direct_ns` sample; none → refuse).
* `C` — this identity's measured cold cost, else `D + HOST_PREMIUM_CEILING_NS`.
* `H` — this identity's measured hit cost, else `HOST_HIT_CEILING_NS`.
* `p̂ = (hits + 0.5) / (hits + deopts + 1)` — a Jeffreys prior of 0.5. With no reuse history this is
  0.5, never 1, and it falls as invalidations accumulate.
* `o = hits + skips + deopts` — invocations of this identity the cache has recorded.
* `W = C − D` — the cost of being wrong: the trace premium paid for nothing when the next use never
  comes.

```
ADMIT iff  G1 ∧ G2 ∧ G3 ∧ G5

G1  a direct-cost sample exists
G2  H < D                              a hit must be cheaper than the native run
G3  o ≥ 1                              this identity has been observed to repeat
G5  p̂ · (D − H)  ≥  (1 + λ) · W        λ = 0.25
```

G5 is an expected-cost comparison over one reuse. A refused invocation pays `D`. An admitted one pays
`C` now and `H` on the next reuse, so the expected gain is `p̂ (D − H)`; the loss if the reuse never
comes is `W`. The margin requires the expected gain to exceed that loss by 25 %, which is the same as
requiring `W / (p̂ (D − H)) ≤ 0.8`: **one reuse must be enough**. With the ceilings and the prior, that
admits an unmeasured identity only above `35.606 + 2.5 × 29.560 = 109.506 ms`.

G2 has two forms, and the difference is measured:

* **with a measured hit**, `H` is this identity's hit, and `H ≥ D` is a permanent refusal — no repeat
  can repay a hit that costs more than the run;
* **without one**, `H` is `HOST_HIT_MIN_NS`, not the ceiling. No hit measured on this host is cheaper
  than 1.1 ms, so a native run below 1.1 ms cannot be repaid by any repeat. Using the minimum here and
  the ceiling in G5 is deliberate: the minimum answers "is a hit *possible*", the ceiling answers "what
  should I expect to pay".

**There is no extrapolation gate.** Revision 1 gated the native runtime to a fitted domain and widened
it by 2× to keep a 620 ms case admissible; the review showed the widening was unsupported, and no unit
test pins it any more. A 5 s command is decided on its costs like any other (unit test
`a_runtime_far_above_the_historical_fit_range_is_decided_locally`).

### 3.3 The budgeted bootstrap trace

The ceilings are conservative: the 16 MiB restore sets them, and any smaller identity inherits a
35.6 ms worst-case hit. To escape that without weakening the estimate, an identity that passes G1, G2
and G3 but fails G5, and has **no cold sample of its own**, may spend **one exploration trace**:

* the trace is charged **before it runs** at `D + HOST_PREMIUM_CEILING_NS`, the worst premium measured
  here, and the charge is cumulative across identities in the cache's `admission_budget` row;
* it is refused once the cumulative reservation would pass `BOOTSTRAP_BUDGET_NS` = 2 s, so the total
  exploration spend of one cache is bounded by construction;
* it happens at most once per identity, because the trace writes `cold_ns`, and `cold_ns` ends the
  offer;
* it is an admission decision like any other: it selects the existing traced path and nothing else.

`admission_budget` (schema version 3) is the only new state. The check and the charge are one SQL
statement, so two concurrent invocations cannot both take the last of the budget.

### 3.4 Conditions where the rule refuses because the estimate is too uncertain

| condition | gate | what the rule would need |
| --- | --- | --- |
| no direct-cost sample for this identity | G1 | one direct measurement |
| the run is shorter than every hit measured on this host | G2 | nothing: no repeat can repay a trace |
| this identity's measured hit is not cheaper than its run | G2 | nothing: likewise |
| the identity has never been invoked twice | G3 | one observed repetition |
| one reuse does not repay the premium with the margin, and the exploration budget is spent | G5 | a cheaper hit, a smaller premium, or budget |

## 4. Implementation behind an opt-in flag

| file | change |
| --- | --- |
| `crates/tracejit-core/src/admission_adaptive.rs` | the pure rule, its measured constants, and 15 unit tests |
| `crates/tracejit-core/src/lib.rs` | `Admission::Adaptive`; the decision point calls the rule where `auto` calls its threshold; the bootstrap reservation; the traced child's own runtime stored as the cold sample |
| `crates/tracejit-cache/src/lib.rs` | `record_cold_cost` now creates the row it writes to and records the traced child's runtime; `reserve_admission_bootstrap` and the `admission_budget` table (schema 3) |
| `crates/tracejit-cli/src/main.rs` | `--admission adaptive` (opt-in; default remains `never`) |
| `crates/tracejit-cli/tests/adaptive_admission.rs` | 4 tests: default unchanged; a sub-millisecond command refused natively; an expensive command admitted then reused; **a restored 4 MiB output file and stderr byte-identical to direct execution** |

**Why an admission decision cannot change output.** The rule runs after lookup and before the existing
direct or traced path, exactly where `auto` runs today. It returns one bit plus a reason string. It
cannot promote a record, skip a guard, change a classification, or edit a report field other than the
pre-trace decision reason. Both branches it selects already existed: `run_direct` (ordinary execution)
and `execute_and_store` (the unchanged trace path). The values it adds are cost samples (`cold_ns`) and
a budget counter; neither is part of a cache key.

## 5. Offline evaluation against measured rows

### 5.1 This host's own matrix

`python3 research/tj-admit-001/evaluate_rule.py` simulates each calibration row as five invocations on
an unchanged input. Invocation 1 runs directly and records `D`; from invocation 2 the rule decides. An
admitted or bootstrapped invocation pays the row's measured `C`, and every later invocation pays the
measured `H`. The **decision inputs** are the ceilings and the samples the rule can see; the **costs
charged** are the row's measured `C` and `H`.

| workload | D ms | C ms | H ms | first decision | admit at | bootstrap at | policy ms | always ms | never ms | saving vs always |
| --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `true` | 0.42 | 2.67 | 1.12 | SKIP G2 | — | — | 2.12 | 7.14 | 2.12 | **+5.02** |
| `spin-90ms` | 48.37 | 41.04 | 1.10 | BOOTSTRAP | — | 2 | 92.71 | 45.44 | 241.84 | **−47.27** |
| `spin-700ms` | 266.97 | 259.57 | 1.13 | TRACE | 2 | — | 529.95 | 264.11 | 1334.86 | **−265.84** |
| `gzip-stdout-4m` | 60.06 | 55.01 | 2.89 | BOOTSTRAP | — | 2 | 123.73 | 66.56 | 300.31 | **−57.18** |
| `write-16m` | 43.99 | 73.56 | 35.61 | BOOTSTRAP | — | 2 | 224.37 | 215.98 | 219.97 | **−8.39** |

Totals over the five rows: rule **972.88 ms**, always **599.23 ms**, never **2,099.11 ms**. Net saving
against never-admitting **+1,126.22 ms**; against always-admitting **−373.65 ms**. Exploration
reserved: 241.11 ms of the 2 s budget.

What this says, including the bad parts:

* **The refusals are right.** `true` is refused at G2 and saves 5.02 ms against always: no hit can be
  cheaper than 0.42 ms here.
* **Every measured win is traced, and every one still loses to always.** `spin-700ms`, `gzip-stdout-4m`
  and `spin-90ms` all pay off against never (1334.86 → 529.95; 300.31 → 123.73; 241.84 → 92.71), but
  always-admitting is better on all three because it traces on invocation 1 and the rule must measure
  invocation 1 natively. That gap is exactly one direct run per identity. A session with guaranteed
  reuse is always-admitting's best case, and this comparison is therefore an upper bound for it, not a
  typical one.
* **One bootstrap is a measured loss.** `write-16m` bootstraps at invocation 2 and is 8.39 ms worse
  than always and 4.40 ms worse than never. Its hit (35.61 ms) is cheaper than its run (43.99 ms), but
  only by 8.38 ms, so one reuse cannot repay the 29.56 ms premium: the gain is 4.19 ms against a
  requirement of 36.95 ms. The ceilings cannot see that this identity's hit is nearly as dear as its
  run; the bootstrap is the price of finding out, and the loss is one premium, bounded and reported.
* The rule has no way to *abandon* a record after a bootstrap shows it to be a loser, because a
  reusable record takes the hit path without a decision. `write-16m` is that case (§8.7).

### 5.2 Revision-1 historical benchmark (superseded, preserved)

The 20 timed Phase AA rows are host A's measurements, and the revision-1 rule's inputs were host A's
fitted line, so that evaluation is internally consistent and is kept as the record of what revision 1
measured. It is **not** this host's evaluation, and the fit is no longer implemented;
`admission_rule.py::decide_b2_fit` exists only to reproduce it.

| # | workload | D ms | C ms | H ms | reps | first decision | policy ms | always ms | saving vs always |
| ---: | --- | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: |
| 0 | c-numeric-integration | 344.88 | 384.15 | 11.44 | 5 | SKIP G5 | 1724.42 | 429.93 | **−1294.49** |
| 1 | c-numeric-integration | 355.94 | 379.41 | 14.49 | 5 | SKIP G5 | 1779.72 | 437.38 | **−1342.34** |
| 2 | cut-columns | 3.58 | 49.47 | 24.11 | 20 | SKIP G2 | 71.61 | 507.62 | +436.01 |
| 3 | cut-columns | 3.31 | 43.42 | 21.09 | 20 | SKIP G2 | 66.12 | 444.04 | +377.92 |
| 4 | gcc-cc-heavy-tu | 610.11 | 806.31 | 86.35 | 5 | TRACE | 1675.46 | 1151.70 | −523.77 |
| 5 | gcc-cpp-preprocess | 16.46 | 195.65 | 68.94 | 20 | SKIP G2 | 329.23 | 1505.50 | +1176.27 |
| 6 | gcc-fanalyzer | 26.72 | 202.77 | 72.22 | 5 | SKIP G2 | 133.58 | 491.66 | +358.08 |
| 7 | gcc-noopt-compile | 73.28 | 365.46 | 70.98 | 10 | SKIP G5 | 732.81 | 1004.31 | +271.51 |
| 8 | gcc-syntax-only | 29.32 | 261.09 | 73.32 | 20 | SKIP G2 | 586.37 | 1654.13 | +1067.77 |
| 9 | gzip-6-stdout | 7.29 | 33.64 | 17.12 | 10 | SKIP G2 | 72.90 | 187.76 | +114.85 |
| 10 | gzip-6-stdout | 6.62 | 46.92 | 13.14 | 10 | SKIP G2 | 66.16 | 165.14 | +98.98 |
| 11 | gzip-6-stdout | 6.19 | 40.18 | 13.41 | 10 | SKIP G2 | 61.86 | 160.86 | +99.00 |
| 12 | objdump-disassemble | 4.45 | 53.75 | 17.42 | 20 | SKIP G2 | 88.92 | 384.70 | +295.78 |
| 13 | objdump-disassemble | 4.70 | 58.50 | 18.79 | 20 | SKIP G2 | 94.03 | 415.44 | +321.42 |
| 14 | readelf-header | 2.54 | 39.47 | 16.05 | 20 | SKIP G2 | 50.71 | 344.46 | +293.75 |
| 15 | readelf-header | 2.47 | 36.99 | 16.95 | 20 | SKIP G2 | 49.35 | 358.95 | +309.59 |
| 16 | sed-substitute-file | 14.36 | 135.31 | 79.87 | 20 | SKIP G2 | 287.20 | 1652.93 | +1365.72 |
| 17 | sed-substitute-file | 13.57 | 117.57 | 73.35 | 20 | SKIP G2 | 271.41 | 1511.24 | +1239.82 |
| 18 | zlib-compile-adler32 | 99.79 | 351.74 | 78.37 | 20 | SKIP G5 | 1995.81 | 1840.82 | **−154.99** |
| 19 | zlib-compile-deflate | 611.47 | 819.07 | 83.07 | 5 | TRACE | 1679.76 | 1151.36 | −528.39 |

Totals: rule **11,817.44 ms**, always **15,799.92 ms**, never **14,570.10 ms** — **+3,982.49 ms**
against always and +2,752.66 ms against never. Rows 0, 1, 4, 18 and 19 are the **five rows with a
negative saving** (−1,294.49, −1,342.34, −523.77, −154.99, −528.39 ms); only rows 4 and 19 are
admitted.

Two of those numbers were wrongly quoted as rule inputs in revision 1. The rule's own inputs for row 7
are `Ĉ 177.90 ms`, premium **104.62 ms**, `Ĥ 41.68 ms`, gain 15.80 ms against a requirement of
130.77 ms; for row 18 the predicted premium is **107.76 ms** (requirement 134.70 ms). Both decisions
are unchanged (G5 refuses); the revision-1 text quoted the measured `C − D` and `H` instead.

**Rejected variant, preserved.** The same script reproduces the late-horizon variant (horizon = the
repeats already observed). It admits rows 0 and 1 at invocation 3 (recovering 1,287.05 ms), row 18 at
invocation 6 (−47.90 ms), and **row 7 at invocation 10, the last one, where no reuse can follow:
1,024.98 ms, which is 292.18 ms worse than never admitting it at all and 107.09 ms worse than always**.
The one-reuse horizon is kept for that bound, not for the total.

## 6. Tests

* `cargo test -p tracejit-core admission_adaptive` — **15 passed**. Pinned: no sample → G1; a
  sub-millisecond run → G2 with no bootstrap; a measured hit dearer than the run → G2; no repeat → G3;
  a 5 s runtime decided locally (no extrapolation gate); a 120 ms win admitted at the ceilings; an 80 ms
  identity bootstrapped at the ceilings and admitted once its own 1 ms hit is measured; a cold sample
  ends the bootstrap; observed deopts lower the reuse rate and refuse a win; the margin refuses a bare
  break-even; the Jeffreys prior; the bootstrap charge covers the worst measured premium; **the four
  constants equal the committed calibration**.
* `cargo test -p tracejit-cli --test adaptive_admission` — **4 passed**, including
  `a_restored_output_file_and_stderr_match_direct_execution`: three adaptive invocations (Skipped,
  Executed, Reused) on a program that writes a 4 MiB file and one stderr line, with the file removed
  before each one; after every invocation the file's bytes and mode, the stderr bytes, the stdout bytes
  and the exit status equal a direct run.
* `cargo test -p tracejit-cache` — exit 0, including the two new tests
  `a_cold_cost_sample_creates_the_admission_row_it_needs` and
  `the_exploration_budget_is_cumulative_and_bounded`.
* `cargo fmt --all -- --check` clean; `cargo clippy --workspace --all-targets --all-features -- -D
  warnings` exit 0; `cargo build --release --workspace` exit 0.

## 7. End-to-end measurement on this host

`python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3` — exit 0. Five workloads, five
invocations per arm, three rounds, **a fresh cache and a fresh workspace per arm**. Outputs are removed
before every invocation, so a hit restores them. Arms: native (no tracejit), `always`, `adaptive`. Host:
the same 2-vCPU VM; binary sha256 `a03b955e025bfe3b2294fe55bca92c2d819f585c263e1554f73f649426ee8f1f`.

| workload | native total ms | always total ms | adaptive total ms | always − adaptive | adaptive − native | restored hits | adaptive decisions (round 0) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `tiny-true` (`/bin/true`) | 2.75 | 43.45 | 34.46 | **+8.98** | −31.71 | 0 | 5 × Skipped |
| `small-gzip` (300 KB, `-9`) | 23.54 | 70.10 | 77.89 | **−7.79** | −54.35 | 9 | Skipped, Executed, 3 × Reused |
| `mid-gzip` (23 MB, `-6`) | 849.55 | 538.66 | 725.54 | **−186.88** | +124.01 | 9 | Skipped, Executed, 3 × Reused |
| `file-writer` (16 MiB output) | 112.84 | 263.14 | 269.74 | **−6.60** | −156.89 | 9 | Skipped, Executed, 3 × Reused |
| `cpu-spin` (800 M iterations) | 3516.01 | 732.87 | 1355.18 | **−622.32** | +2160.82 | 9 | Skipped, Executed, 3 × Reused |
| **sum** | **4504.69** | **1648.21** | **2462.82** | **−814.61** | **+2041.87** | 36 | |

Each cell is the sum of five invocations, median of three rounds; the sum row adds those medians.

Per-round totals, so the spread is visible (this VM is shared; medians of three are reported):

| workload | always totals | adaptive totals |
| --- | --- | --- |
| `tiny-true` | 50.72, 30.59, 43.45 | 38.80, 29.67, 34.46 |
| `small-gzip` | 366.84, 70.10, 62.63 | 70.53, 98.94, 77.89 |
| `mid-gzip` | 538.66, 532.54, 557.40 | 999.40, 589.46, 725.54 |
| `file-writer` | 263.14, 575.66, 260.53 | 263.67, 269.74, 580.74 |
| `cpu-spin` | 697.54, 732.87, 864.16 | 1355.18, 5791.92, 1325.76 |

### 7.1 Does it stop a loss? One of the two

`tiny-true` is a 31.71 ms loss under always-admitting. The rule refuses it (G2: 0.42 ms is shorter than
every hit measured here) and ends 8.98 ms better than always. That is the only workload where the rule
beats always, and it is the case the rule exists for: a command that can never repay a trace.

`small-gzip` is also a loss under always-admitting, and the rule **traces** it: 4.7 ms per run is above
G2's measured minimum, one reuse does not repay the ceilings, so it bootstraps at invocation 2. It ends
at 77.89 ms, 7.79 ms worse than always and 54.35 ms worse than native. Tracing it was the wrong
decision, and the reason is that a 4.7 ms command cannot pay tracejit's own startup (about 5–7 ms per
invocation here) under any policy: only the native arm avoids that cost.

`mid-gzip` and `cpu-spin` are wins for always (538.66 against 849.55; 732.87 against 3516.01) and the
rule keeps most of them (+124.01 and +2160.82 against native) but pays one direct run, so it is 186.88
and 622.32 ms behind always. `file-writer` is a loss under both arms: its hit restores 16 MiB and is
nearly as dear as the run that produced it (35.61 against 43.99 ms in the calibration matrix), and the
rule's bootstrap makes it 6.60 ms worse than always.

**Verdict.** Offline against this host's own measured rows the rule is +1,126.22 ms against
never-admitting and −373.65 ms against always-admitting; end to end it is +2,041.87 ms against native
and −814.61 ms against always. It stops one measured loss and traces another one. It is a
conservative, safe policy that pays against never-admitting on every workload above the wrapper floor,
and it cannot beat a policy that knows the reuse will come, because it must measure the first
invocation natively.

### 7.2 What would be needed to make it pay more

The remaining loss against always is structural, not a calibration error: one direct run per identity,
plus the wrapper floor for commands under about 10 ms. Only a bootstrap-free first decision could close
it, and that is what `always` already is. The two knobs that do exist are the ceilings (a
re-measurement read 36.4 % and 69.5 % lower, §3.1) and the exploration budget (2 s per cache).

### 7.3 Correctness

Harness path, per invocation of the adaptive and always arms: the JSON report's `stdout_bytes`,
`stderr_bytes` and `exit_code` are compared with the native arm's bytes and status, and every declared
output file is compared with `sha256`, `mode` and `size`. 5 workloads × 5 invocations × 3 rounds × 3
arms = **225 invocations**; the gate passed on every one, and the file-producing workload restored its
16 MiB output **9 times per arm** (3 rounds × 3 hits after the cold run), each byte-identical with the
same mode.

That is the check revision 1 claimed and did not perform: its four workloads declared no output files
and its harness had no stderr field. Both are now exercised, in the harness and in the CLI test.

## 8. What the rule cannot see

1. **This identity's hit cost before it traces.** The ceiling is the worst hit measured here — a 16 MiB
   restore — so it over-reserves for identities with small outputs. A bootstrap replaces it, at the
   price of one trace, and the budget bounds the total.
2. **The end of the session.** The horizon is one reuse. If the admitted invocation is the last, the
   premium is lost. `file-writer` shows the related case: a bootstrap that measures a losing identity
   cannot be taken back, because a stored record takes the hit path without a decision.
3. **Restore-weighted hits.** A hit that restores a large file can cost more than the run that produced
   the file (§1.2, 26.01 of 27.24 ms). The rule prices that only through a measurement, never from `D`.
4. **Dependency bytes.** B2 §4 (B5) shows guard cost grows with dependency bytes, not with `D`. The
   ceilings come from small-output commands, so a compiler-like identity with a large guard set is
   under-priced until it is measured.
5. **The wrapper floor.** Tracejit's own startup (about 5–7 ms per invocation here) is paid whether or
   not the cache is used. `small-gzip` (§7.1) is the measured example.
6. **Cache state beyond this identity.** Eviction (8 candidates), cwd splits, cache growth and
   page-cache pressure are not in the decision.
7. **Whether a bootstrap lands on an eligible identity.** The reservation is spent before the trace; if
   the program turns out to be ineligible (randomness, unsupported output filesystem), the trace bought
   nothing. Observed in the CLI test's first run, which used `/tmp` (overlayfs) and was refused for its
   output file.
8. **Deopt cycles.** Both evaluations assume every post-trace invocation reuses the input. A cycle of
   admit → hit → invalidate → admit pays the premium again, once per cycle.

## 9. Negative results preserved

* Two clear wins on host A (rows 0 and 1) were refused by the revision-1 rule at a cost of 2,637 ms
  against always; one marginal win (row 18) at 155 ms (§5.2).
* The late-horizon variant loses 292.18 ms against never-admitting on row 7, admitted on the last
  invocation (§5.2).
* The revision-1 ceiling was a 38.18 ms hit floor from a regression with R² 0.097, which refused
  everything below 424 ms whatever the host measured. That is why it was replaced, not tuned.
* The 2× extrapolation band is gone: it was added to keep a 620 ms case admissible, and no measurement
  supported it. A unit test pinned it in revision 1; none does now.
* The first attempt at a host ceiling used the maximum over raw samples and read 42.931 ms for a hit
  whose median is 26.53 ms, and 50.939 ms for a premium whose median is 22.55 ms. A single noisy sample
  on this VM set the bound, so the ceiling uses per-row medians. Disclosed rather than dropped.
* Three rows of the calibration matrix show a negative premium (§3.1): on this host the traced run is
  sometimes faster than the direct one. Kept in the table.
* The rule bootstraps `small-gzip` and `write-16m` and both end worse than always (§5.1, §7.1).

## 10. Reproduction

```bash
python3 research/tj-admit-001/reproduce_b2.py                  # B2, exit 0, "B2 REPRODUCES"
python3 research/tj-admit-001/verify_restore_share.py          # TJ-RESTORE-001 arms: 0.9499 off, 0.7842 on
python3 research/tj-admit-001/calibrate_host.py --rounds 5     # the ceilings (timings vary; see §3.1)
python3 research/tj-admit-001/calibrate_host.py --remeasure --rounds 5
python3 research/tj-admit-001/evaluate_rule.py                 # both offline tables
cargo test -p tracejit-core admission_adaptive
cargo test -p tracejit-cli --test adaptive_admission
cargo test -p tracejit-cache
cargo build --release --workspace
python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3
```

Evidence: `research/tj-admit-001/evidence/reproduction.json` (B2), `restore_share.json`,
`tj-restore-001-session.json` (a byte-identical copy of the merged session), `host_calibration.json`,
`host_calibration_remeasure.json`, `offline_eval.json`, `e2e.json`.

## 11. Disposition of the review's findings

| finding | disposition |
| --- | --- |
| **B1** correctness gate never checked output files or stderr | **fixed**: a 16 MiB file-producing workload and a stderr line, compared per invocation (`sha256`, mode, size, stderr bytes); the CLI test does the same for a restored 4 MiB file (§7.3, §6) |
| **B2** a measured sample could not move `max(fit, sample)` | **fixed**: the fit is gone; a per-identity measurement **replaces** the ceiling, and §7.2 of revision 1 is removed. The revision-1 threshold (424 ms, independent of any measurement) is recorded here as the reason for the change |
| **B3** G2 was an unconditional 38.18 ms floor | **fixed**: G2 is the measured minimum hit (1.1 ms) before a sample and the exact comparison after it; the false claim that a sample below `D` could pass G2 is gone with the floor |
| **B4** two controls could never fire | **fixed**: the 6 ms hit floor and the lower extrapolation bound are deleted with the fit |
| **B5** the 2× tolerance was tuned to a case | **fixed**: removed, with no test pinning an unsupported admit; §9 keeps the record |
| **B6** the 95.5 % number lived on an unmerged branch | **fixed**: §1.2 now cites `research/tj-restore-001/README.md` and `session.json` at `main` `c0a24f7` (merged as PR #91), names the build, states the statistic, and ships a byte-identical session copy that `verify_restore_share.py` recomputes |
| **B7** the offline evaluation assumes a perfect hit rate | **stated** in §5 and §8.8; not modelled |
| **B8** `p̂` from one sample is a prior; one event flips it | **stated**: the formula is unchanged on purpose (a skip is a decision, not reuse evidence), the prior is named as a Jeffreys prior, and a unit test shows one deopt cycle refusing a win |
| **B9** the stored "direct" sample is a blend; `record_cold_cost` was a bare UPDATE | **partly fixed**: `record_cold_cost` now creates its row, uses the traced child's runtime and has a test; the 3:1 blend of `direct_ns` is unchanged and recorded in §8 |
| **B10** a refused run can abort after the child ran | **open, unchanged**: the refusal path still writes an admission row, so a cache write failure can turn a completed native run into an error report |
| **B11** PROJECT_STATE said 240 invocations and 1–10 ms hits | **fixed**: 225 invocations, and the measured hits of this host stated as 0.9–35.6 ms |
| **B12** "the five admitted rows" | **fixed**: "the five rows with a negative saving" (§5.2) |
| **B13** measured quantities quoted as predictions | **fixed**: row 7 and row 18 now quote the rule's inputs (§5.2) |
| **B14** §0 called two refused workloads "profitable" | **fixed**: §0 and §7.1 agree that only `mid-gzip` was profitable |
| **B15** §7 labelled totals as medians and inverted its sign column | **fixed**: the table says "total of five invocations, median of three rounds", and the column is `always − adaptive` with its direction stated |

The four decisions of record are implemented: a bootstrap trace is allowed, budgeted and bounded (§3.3);
host-local `C`/`H` are measured and required by a unit test (§3.1); measured values replace the fit
(§3.2); and the 2× tolerance is dropped (§3.2, §9).

## 12. Recheck of the open items, against the merged restore evidence

The four items open in revision 2 are rechecked here. None is closed by the correction, and one gains
a measured cross-link.

| item | state | basis |
| --- | --- | --- |
| **B10** a refusal writes an admission row, so a cache write failure can abort a completed native run | **still open, unchanged** | `run_direct` calls `cache.record_admission(...)?` after the child has exited and before the report is returned, so a full or read-only cache turns a successful run into an error. `admission = never` opens no cache at all, so `adaptive` is exposed where `never` is not. The restore record says nothing about it. |
| **`direct_ns` is a 3:1 blend** | **still open, unchanged** | `record_admission` keeps `(3 · old + new) / 4`, and the cold path passes `record.baseline_runtime_ns`, which is the *traced* run's runtime. `D` therefore carries traced cost. Changing the blend changes every identity's view, so it needs its own measurement. |
| **No abandonment after a bootstrap** | **still open, with a new measured cross-link** | `write-16m` bootstraps and then keeps taking the hit path (§5.1). The merged record measures that such a hit's restore can be elided: 27.902 → 5.604 ms median with `--elide-identical-restore` (§1.2). So the losing case is reducible *outside* the rule — but `adaptive` may not assume a flag the caller did not set, and it still cannot stop using a stored record. |
| **The ceilings need a second host** | **still open** | `research/tj-restore-002` exists only on `research/tj-restore-002-independent-host` (head `18d8a64`, not on `main`) and reproduces the restore elision on a second **workspace**, not a second host's `C`/`H`. No second host has measured the ceilings, so `HOST_*` remains this host's measurement. |

Unchanged: **`adaptive` is opt-in and the default remains `never`.** Making it the default still needs
the wrapper-floor decision for commands under about 10 ms.
