# TJ-ADMIT-001 — adaptive admission from measured host costs

Status: research record, revision 6. Branch `feature/tj-admit-001-adaptive-admission`, merged with
`main` `c0a24f7` so that it can merge back; the cited restore record is on `main` `c0a24f7`. Zero
external spend; one local Linux x86_64 host (2 vCPU, kernel 7.0.0-38, glibc 2.39, Landlock ABI 8, ext4
workspace, `/tmp` overlayfs).

Revision 1 built the rule from the B2 cost model of another machine. It was reviewed at `0ceaeca`
(CHANGES REQUIRED). Revision 2 replaced the fit with host measurements. It was reviewed at `2fd7962`
(CHANGES REQUIRED), which found three blocking items and two that needed honest handling. **Revision 3
closed all five** (§13). It was reviewed at `cf41fe4` (CHANGES REQUIRED,
`research/tj-admit-001-review.md` §18–§26 on `review/tj-admit-001`), which closed B10, B9, B17 and B18,
marked B16 PARTIAL and named four blocking findings. **Revision 4 closes those four** (§14): a refused
stamp now refuses the record, two record numbers are corrected against their evidence, the flaky CLI
test accepts the refusals the rule actually produces, and a refused record write no longer destroys a
restored hit. It also answers the four non-blocking points B23–B26 and merges `main` `c0a24f7` into the
branch. It was reviewed at `c6d842c` (CHANGES REQUIRED, `research/tj-admit-001-review.md` §27–§35 at
`6b819ea`), which closed B20, B21 and B22 and kept B19 open: the library refused a failed stamp for the
rest of its process, but `tracejit run` is one process per command, so three CLI invocations served and
re-judged the same record, and the verdict reversed. **Revision 5 replaces that with durable pre-use
authorisation** (§15): before an adaptive hit is served, a pending evaluation is written to the cache;
if it cannot be written the command runs natively; it is cleared only after the decision is committed;
and a record whose claim was never cleared is never reused again. It also makes both remaining record
writes non-fatal (B29), corrects §0's net figure (B30) and states what B28 measured. Every number below
was printed by a command.

## 0. Verdicts

| question | answer |
| --- | --- |
| Does B2 reproduce from the committed artifact? | **yes** — fit, 14/20 losses, and the 128-repeat gcc row all reproduce (§2) |
| Does the restore evidence hold up? | **yes, and it is merged**: `research/tj-restore-001/README.md` and `session.json` at `main` `c0a24f7` (§1.2) — median per-hit restore share **95.5 %**, 26.01 ms of a 27.24 ms median hit, over 39 hits |
| Does the rule now use measured host costs instead of a cross-host fit? | **yes**: two ceilings measured here, plus per-identity measurements that replace them; nothing is extrapolated (§3) |
| Does it stop the 14 net losses B2 found? | **yes offline**, as in revision 1: the revision-1 fit refuses all 14 and saves +3,982.49 ms over the 20 rows. That evaluation is kept as a historical benchmark only (§5.2) |
| Does it pay on this host? | **partly**: offline on this host's own measured rows it is **+1,109.44 ms against never-admitting** and **−390.43 ms against always-admitting**; end to end on the revision-5 run it is **+1,492.60 ms better than native** and **−670.62 ms against always** (§7). That net is **`cpu-spin` alone**: it saves 1,781.98 ms and the other four workloads lose **289.38 ms together** against native (53.53 + 71.93 + 166.07 − 2.15). One workload is not a policy result (§7.1) |
| Does it flip a net loss end to end? | **`file-writer` yes, on 2 of 3 rounds**: it bootstraps, measures a 16 MiB hit, abandons the record and ends **191.11 ms better than always** (round 0 loses 24.67 ms, rounds 1 and 2 win 198.59 and 213.28). `tiny-true` is refused and ends **8.61 ms worse than always**: for a 0.5 ms command that difference is tracejit's own startup, not the rule. `small-gzip` is traced, measured, abandoned and ends 33.57 ms worse than always. `mid-gzip` ends 161.56 ms worse than always and **2.15 ms better than native** on this run; `cpu-spin` stays a win over native, 1,781.98 ms (§7.1) |
| Can a cache write failure destroy a completed run? | **no, on any write**: the report is built before the cost history or the execution record is written, and a failed write is recorded on the report (exit status, stdout, stderr kept). Both remaining `put_execution` call sites are non-fatal too: the hit path after a restore, and the pre-enforcement deoptimisation, which runs before the command starts. Tests `an_admission_write_failure_keeps_the_completed_native_result`, `a_record_write_failure_keeps_the_restored_hit` and `a_refused_record_write_before_an_enforced_retrace_keeps_the_run` inject each failure and pass (§6, §13.1, §14.4, §15.3) |
| Does `direct_ns` describe not tracing? | **yes**: only a native execution writes it, with no blend; a trace and a hit leave the 97.35 ms sample at 97.35 ms (cache test `the_direct_column_holds_only_the_native_sample`, §13.2) |
| Can a bad bootstrap be undone? | **yes, durably**: the first hit after a trace measures `H`, the rule judges the record, and a loser is stamped abandoned — never served and never retraced again. Before the hit is served, a **pending evaluation** is written to the cache database and cleared only after the decision is committed. If that claim cannot be written the command runs natively; if it is never cleared the record is never reused again. The bound therefore does not depend on process lifetime, which matters because `tracejit run` is one process per command. Every measuring policy honours the stamp. `always` reads neither the stamp nor the pending row, because its whole admission block is skipped (§13.3, §14.1, §15.1, §15.2) |
| Are the host constants bounds? | **no, estimates**: three committed runs measured a hit of 35.606 / 22.652 / 29.028 ms and a premium of 29.560 / 9.020 / 14.942 ms. The constants are the largest and smallest of the three, and the spread is printed beside them (§3.1) |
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

Three rows show a **negative** premium: the traced run measured *faster* than the direct run. This is
timing noise on a shared VM, not a property of tracing, and **it is not reproducible**: the second run
of the same matrix measured no negative premium at all (all five positive: +2.171, +3.033, +1.116,
+8.190, +9.020 ms), and the third measured two (`spin-90ms` −1.36, `spin-700ms` −3.91 ms). Revision 2
presented the three negatives as the host's noise and the spread as a separate paragraph, which read
as if both were stable facts. Revision 3 says it plainly, and the model handles a negative sample in
both places it can reach: the premium ceiling takes the largest premium, so a negative row cannot
lower it, and an identity whose measured cold cost is at or below its measured native run is treated
as **unmeasured** rather than as a free win (unit test
`a_negative_measured_premium_is_treated_as_unmeasured`).

Three runs of the same matrix, `--rounds 5` each, all committed:

| run | file | tracejit sha256 | hit | premium | smallest hit |
| --- | --- | --- | ---: | ---: | ---: |
| 1 | `host_calibration.json` | `68a26360…` | 35.606 ms | 29.560 ms | 1.100 ms |
| 2 | `host_calibration_remeasure.json` | `a03b955e…` | 22.652 ms | 9.020 ms | 0.919 ms |
| 3 | `host_calibration_r3.json` | `e650df1a…` | 29.028 ms | 14.942 ms | 0.979 ms |

The revision-3 record printed `ef435686…` in row 3. That sha belongs to the end-to-end binary of the
revision-3 `e2e.json`, not to the calibration file; the file is right and the record was wrong
(review finding B20). The end-to-end run has its own sha, named in §7 and §10.1, and this revision
measured a new build, so that sha is now `300c6aa7…`.

Constants, all in ns, from all three runs:

| constant | value | meaning |
| --- | ---: | --- |
| `HOST_HIT_CEILING_NS` | 35.606 ms | the largest hit of the three runs (run 1: the 16 MiB restore) |
| `HOST_PREMIUM_CEILING_NS` | 29.560 ms | the largest premium of the three runs (run 1, the same row) |
| `HOST_HIT_MIN_NS` | 0.919 ms | the smallest hit of the three runs (run 2) |
| `BOOTSTRAP_BUDGET_NS` | 2 s | cumulative exploration budget per cache |
| `BOOTSTRAP_HORIZON_REUSES` | 10 | the horizon a bootstrap must be able to repay in |
| `WRONG_COST_MARGIN` | 25 % | the cost of being wrong |

The unit test `the_constants_are_the_spread_of_the_three_committed_runs` parses all three files and
derives the constants: the largest hit, the largest premium, the smallest hit minimum. It fails if any
constant drifts, so the binary and this table cannot separate. It also asserts that at least one run
measured a premium less than half the estimate, which is the property the word *estimate* stands for.

**These are estimates, not bounds, and the spread is larger than any tuning question here.** Between
the three runs the premium estimate moved from 29.560 to 9.020 ms (**−69.5 %**) and the hit estimate from
35.606 to 22.652 ms (**−36.4 %**); the third run landed at −49.5 % and −18.5 % against the constants.
Nothing bounds the upward direction, so a fourth run could move them either way. Revision 2 called them
upper bounds and argued that over-reserving can only make the rule stricter; that sentence is gone.
When the estimates are too low the rule is eager for an identity it has not measured, and the limits on
that exposure are the 25 % margin, the per-identity measurement that replaces the estimate, and the
bootstrap budget. The smallest hit minimum is a particular example of the error: revision 2 used
1.100 ms, which was the smallest hit of *one* run, not the smallest measurement.

### 3.2 The rule

Notation, all measured, per invocation of one cache identity:

* `D` — measured runtime of this identity (the cache's `direct_ns` sample; none → refuse). **Only a
  native execution writes it, and it is stored as measured**: no blend, no average, no traced
  runtime. A cache test holds a 97.35 ms native sample at 97.35 ms across a 115.25 ms trace and a
  2.05 ms hit (§13.2).
* `C` — this identity's measured cold cost when it is above `D`, else `D + HOST_PREMIUM_CEILING_NS`.
  A measured cold cost at or below the native run is timing noise and is treated as unmeasured.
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
* **without one**, `H` is `HOST_HIT_MIN_NS`, not the ceiling. No hit measured on this host in three
  runs is cheaper than 0.919 ms, so a native run below 0.919 ms cannot be repaid by any repeat. Using
  the minimum here and the ceiling in G5 is deliberate: the minimum answers "is a hit *possible*", the
  ceiling answers "what should I expect to pay".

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
* it is offered only when it could pay: at the optimistic saving of the run time less the smallest hit
  measured here, the charge must be repaid within `BOOTSTRAP_HORIZON_REUSES` = 10 reuses. A 1 ms
  command therefore gets a stated refusal, not a 30 ms trace (unit test
  `a_millisecond_command_is_refused_without_an_exploration_trace`);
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
| the run is too short for a trace to repay even at the smallest hit, within 10 reuses | G5 | a longer run, or a measured hit of its own |
| this identity's record was abandoned after measurement (§13.3) | — | a cheaper hit for that identity; the stamp is not cleared, and every measuring policy honours it |

## 4. Implementation behind an opt-in flag

| file | change |
| --- | --- |
| `crates/tracejit-core/src/admission_adaptive.rs` | the pure rule, its measured constants, the abandonment judgement and its sample age limit, and 19 unit tests |
| `crates/tracejit-core/src/lib.rs` | `Admission::Adaptive`; the decision point calls the rule where `auto` calls its threshold; the bootstrap reservation; the traced child's own runtime stored as the cold sample |
| `crates/tracejit-cache/src/lib.rs` | `record_cold_cost` now creates the row it writes to and records the traced child's runtime; `reserve_admission_bootstrap` and the `admission_budget` table (schema 3); schema 4 adds the one-way `abandoned_unix_ms` stamp, the in-memory refusal of a stamp that could not be written, and the `TRACEJIT_TEST_RECORD_FAIL` hook |
| `crates/tracejit-cli/src/main.rs` | `--admission adaptive` (opt-in; default remains `never`) |
| `crates/tracejit-cli/tests/adaptive_admission.rs` | 6 tests: default unchanged; a short command refused natively at whichever cost gate refuses it; an expensive command admitted then reused; **a restored 4 MiB output file and stderr byte-identical to direct execution**; an admission write failure that keeps the native result; a record write failure that keeps the restored hit |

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
| `write-16m` | 43.99 | 73.56 | 35.61 | BOOTSTRAP | — | 2 | 241.15 | 215.98 | 219.97 | **−25.17** |

`write-16m` is the only row that is abandoned: at invocation 3, on measured evidence (§13.3).

Totals over the five rows: rule **989.66 ms**, always **599.23 ms**, never **2,099.11 ms**. Net saving
against never-admitting **+1,109.44 ms**; against always-admitting **−390.43 ms**. Exploration
reserved: 241.10 ms of the 2 s budget. Without abandonment the same five rows total 972.88 ms, so the
stamp costs **16.78 ms** in a five-invocation window — stated in §13.3 because it is a real cost, not a
free safety property.

What this says, including the bad parts:

* **The refusals are right.** `true` is refused at G2 and saves 5.02 ms against always: no hit can be
  cheaper than 0.42 ms here.
* **Every measured win is traced, and every one still loses to always.** `spin-700ms`, `gzip-stdout-4m`
  and `spin-90ms` all pay off against never (1334.86 → 529.95; 300.31 → 123.73; 241.84 → 92.71), but
  always-admitting is better on all three because it traces on invocation 1 and the rule must measure
  invocation 1 natively. That gap is exactly one direct run per identity. A session with guaranteed
  reuse is always-admitting's best case, and this comparison is therefore an upper bound for it, not a
  typical one.
* **One bootstrap shows a measurement the estimates could not predict, and the record is retired.**
  `write-16m` bootstraps at invocation 2, serves one hit at invocation 3 and is then abandoned. Its hit
  (35.61 ms) is cheaper than its run (43.99 ms) but only by 8.38 ms, so one reuse cannot repay the
  29.56 ms premium: the gain is 4.19 ms against a requirement of 36.95 ms. It ends 25.17 ms worse than
  always and 21.18 ms worse than never — of which 8.39 ms is the pre-abandonment figure and 16.78 ms is
  the cost of the stamp. That stamp is a choice with a price, stated in §13.3: serving the hit on every
  later invocation would give back 8.38 ms each time, so retiring the record is only free if the session
  is short and the policy's own one-reuse test is taken seriously.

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

* `cargo test -p tracejit-core admission_adaptive` — **19 passed**. Pinned: no sample → G1; a
  sub-millisecond run → G2 with no bootstrap; a measured hit dearer than the run → G2; no repeat → G3;
  a 5 s runtime decided locally (no extrapolation gate); a 120 ms win admitted at the ceilings; an 80 ms
  identity bootstrapped at the ceilings and admitted once its own 1 ms hit is measured; a cold sample
  ends the bootstrap; observed deopts lower the reuse rate and refuse a win; the margin refuses a bare
  break-even; the Jeffreys prior; the bootstrap charge covers the worst measured premium; **the three
  constants equal the largest and smallest of the three committed runs, and the spread is asserted**;
  a negative measured premium is treated as unmeasured; a 0.99 ms command is refused without an
  exploration trace; **measured evidence retires a record the rule would refuse, and keeps one it would
  admit**; **a sample older than 30 days retires nothing** (`a_stale_sample_does_not_retire_a_record`).
* `cargo test -p tracejit-cli --test adaptive_admission` — **10 passed**, in two full-file runs (the
  focused run and the workspace run of §15.7), with no failure. The file includes
  `an_unrecordable_pending_evaluation_runs_natively` and
  `an_uncleared_pending_evaluation_is_never_reused` (B19, five separate processes each),
  `always_does_not_consult_the_abandonment_stamp` (B28) and
  `a_refused_record_write_before_an_enforced_retrace_keeps_the_run` (B29); the six tests of revision 4
  passed five full-file runs in a row before these four were added (§14.7). It includes
  `an_admission_write_failure_keeps_the_completed_native_result`: the admission table refuses every
  write, and both invocations still return exit 7, `native-output`, `native-error`, and a report that
  states the bookkeeping failure; `a_record_write_failure_keeps_the_restored_hit`: the third
  invocation restores a 4 MiB output file and its stderr line and the record write is then refused — it
  still exits 0, still reports the hit, and states the refused write; and
  `a_restored_output_file_and_stderr_match_direct_execution`: three adaptive invocations (Skipped,
  Executed, Reused) on a program that writes a 4 MiB file and one stderr line, with the file removed
  before each one; after every invocation the file's bytes and mode, the stderr bytes, the stdout bytes
  and the exit status equal a direct run.
* `cargo test -p tracejit-cache --lib` — **79 passed**, including
  `the_direct_column_holds_only_the_native_sample` (a 97.35 ms native sample survives a 115.25 ms trace
  and a 2.05 ms hit unchanged), `abandonment_is_a_one_way_stamp`,
  `a_refused_stamp_refuses_the_record_for_the_life_of_the_process`,
  `a_pending_evaluation_refuses_the_record_until_it_is_cleared` (B19: the claim is durable, a second
  claim is refused, and only a clear releases the record),
  `a_cold_cost_sample_creates_the_admission_row_it_needs` and
  `the_exploration_budget_is_cumulative_and_bounded`. Revision 4 printed 58: that is the pre-merge
  count at `78878af`, and 78 on the merged tree (§14.7, §15.4).
* `cargo fmt --all -- --check` clean; `cargo clippy --workspace --all-targets --all-features -- -D
  warnings` exit 0; `cargo build --release --workspace` exit 0.

## 7. End-to-end measurement on this host

`python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3` — exit 0. Five workloads, five
invocations per arm, three rounds, **a fresh cache and a fresh workspace per arm**. Outputs are removed
before every invocation, so a hit restores them. Arms: native (no tracejit), `always`, `adaptive`. Host:
the same 2-vCPU VM; binary sha256 `8cfcc910b3c8447189be101e840b379f8be3af4dc8a6ac9f0c320c0c72cc487a`.

Revision 5 re-ran the whole matrix on the revision-5 build, because the pending evaluation adds two
SQLite writes to every adaptive hit and the table has to describe the code that ships. Same harness,
same host, same five workloads, same 225 invocations, correctness gate passed. The measured tree is
commit `31b69c1`, which records this run; the only change after it is documentation. This host is
shared, so the totals move between runs; §7.1 names the round where a sign changes.

| workload | native total ms | always total ms | adaptive total ms | always − adaptive | adaptive − native | reused invocations (always / adaptive) | adaptive decisions (round 0) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `tiny-true` (`/bin/true`) | 2.37 | 47.29 | 55.90 | **−8.61** | +53.53 | 12 / 0 | 5 × Skipped |
| `small-gzip` (300 KB, `-9`) | 20.13 | 58.49 | 92.06 | **−33.57** | +71.93 | 12 / 4 | Skipped, Executed, 3 × Reused |
| `mid-gzip` (23 MB, `-6`) | 682.40 | 518.69 | 680.25 | **−161.56** | −2.15 | 12 / 7 | Skipped, Executed, Reused, Skipped, Skipped |
| `file-writer` (16 MiB output) | 79.96 | 437.14 | 246.04 | **+191.11** | +166.07 | 12 / 3 | Skipped, Executed, Reused, Skipped, Skipped |
| `cpu-spin` (800 M iterations) | 3073.06 | 633.08 | 1291.08 | **−657.99** | −1781.98 | 12 / 9 | Skipped, Executed, 3 × Reused |
| **sum** | **3857.92** | **1694.70** | **2365.32** | **−670.62** | **−1492.60** | 60 / 23 | |

Each cell is the sum of five invocations, median of three rounds; the sum row adds those medians. Signs:
`always − adaptive` positive means adaptive is faster; `adaptive − native` positive means adaptive is
slower than running the command directly. The hit counts are the `Reused` decisions in every round of
the arm.

Per-round totals, so the spread is visible (this VM is shared; medians of three are reported):

| workload | always totals | adaptive totals |
| --- | --- | --- |
| `tiny-true` | 63.10, 42.25, 47.29 | 55.90, 50.26, 254.09 |
| `small-gzip` | 58.49, 57.68, 75.60 | 92.46, 92.06, 74.32 |
| `mid-gzip` | 538.46, 471.27, 518.69 | 2455.49, 680.25, 661.58 |
| `file-writer` | 222.61, 437.14, 459.32 | 247.28, 238.56, 246.04 |
| `cpu-spin` | 612.54, 633.08, 881.18 | 1257.12, 1291.08, 1298.30 |

### 7.1 Does it stop a loss? One of the two, and that one is round-dependent

`file-writer` is the case the second review asked about, and the abandonment keeps its sign. Its
16 MiB hit is dear per use, so the rule serves one hit per round, measures that one reuse cannot repay
the premium, and retires the record. It ends **191.11 ms better than always** and 166.07 ms worse than
native. The sign rests on two of three rounds: always 222.61 against adaptive 247.28 (round 0, a
24.67 ms loss for adaptive), 437.14 against 238.56 (round 1, a 198.59 ms win) and 459.32 against
246.04 (round 2, a 213.28 ms win). The median comparison is the figure quoted, and the round that
disagrees is printed (review finding B26). Revision 2 served every later hit here and ended 6.60 ms
worse than always; §13.3 states what the stamp costs in the offline window, where it loses 16.78 ms.

`tiny-true` is a 0.5 ms command. The rule refuses it (G1 on invocation 1, then G2: no hit is cheaper
than a run this short) and never traces it. On this run it ends **8.61 ms worse than always**: 55.90
against 47.29 ms over five invocations. That difference is tracejit's own startup, not a decision of
the rule. The per-round totals show what a shared host does to a 5 ms difference: 55.90 against 63.10
(adaptive better by 7.20), 50.26 against 42.25 (worse by 8.01), 254.09 against 47.29 (worse by
206.80, one loaded round). The median is quoted and the outlier is printed; none of the three is a
property of the policy.

`small-gzip` is also a loss under always-admitting, and the rule **traces** it: one bootstrap, then
four hits over the three rounds before abandonment. It ends at 92.06 ms, **33.57 ms worse than always**,
and the bootstrap plus the wrapper is the whole loss. A 4 ms command cannot pay tracejit's startup
under any policy that opens the cache; only the native arm avoids that cost.

`cpu-spin` is a win for always (633.08 against 3073.06) and the rule keeps it — it is **1781.98 ms
faster than native** — but pays one direct run and is 657.99 ms behind always. `mid-gzip` ends at
680.25 ms, **2.15 ms better than native and 161.56 ms behind always**, and its rounds disagree most of
all (2455.49, 680.25, 661.58). At revision 4 it was 228.99 ms slower than native; the difference
between those two runs is the host, not the code, and both are printed. The record keeps the negative
result of revision 4 rather than replacing it.

**Verdict.** Offline against this host's own measured rows the rule is +1,109.44 ms against
never-admitting and −390.43 ms against always-admitting; end to end on this run it is **+1,492.60 ms
better than native** and **670.62 ms worse than always**. That net is one workload: `cpu-spin` saves
1781.98 ms, and the other four lose **289.38 ms together** against native. It stops one measured loss
under always (`file-writer`), and that one moves with the round. It is a conservative, safe policy
that cannot beat a policy which knows the reuse will come, because it must measure the first
invocation natively.

### 7.2 What would be needed to make it pay more

The remaining loss against always is structural, not a calibration error: one direct run per identity,
the wrapper floor for commands under about 10 ms, and the abandonment of a record whose hit cannot
repay its premium. Only a bootstrap-free first decision could close the first two, and that is what
`always` already is. The knobs that do exist are the estimates (two re-measurements read 36.4 % and
69.5 % lower, §3.1), the exploration budget (2 s per cache) and the decision to abandon.

### 7.3 Correctness

Harness path, per invocation of the adaptive and always arms: the JSON report's `stdout_bytes`,
`stderr_bytes` and `exit_code` are compared with the native arm's bytes and status, and every declared
output file is compared with `sha256`, `mode` and `size`. 5 workloads × 5 invocations × 3 rounds × 3
arms = **225 invocations**; the gate passed on every one, and the file-producing workload restored its
16 MiB output **12 times in the always arm and 3 in the adaptive arm** (one hit per round, then the
record is abandoned), each byte-identical with the same mode.

That is the check revision 1 claimed and did not perform: its four workloads declared no output files
and its harness had no stderr field. Both are now exercised, in the harness and in the CLI test.

## 8. What the rule cannot see

1. **This identity's hit cost before it traces.** The ceiling is the worst hit measured here — a 16 MiB
   restore — so it over-reserves for identities with small outputs. A bootstrap replaces it, at the
   price of one trace, and the budget bounds the total.
2. **The end of the session.** The horizon is one reuse. If the admitted invocation is the last, the
   premium is lost, and no later measurement can bring it back. A bootstrap that measures a loser is
   retired at the first hit after it (§13.3), which bounds the loss but does not recover the premium.
3. **Restore-weighted hits.** A hit that restores a large file can cost more than the run that produced
   the file (§1.2, 26.01 of 27.24 ms). The rule prices that only through a measurement, never from `D`.
4. **Dependency bytes.** B2 §4 (B5) shows guard cost grows with dependency bytes, not with `D`. The
   ceilings come from small-output commands, so a compiler-like identity with a large guard set is
   under-priced until it is measured.
5. **The wrapper floor.** Tracejit's own startup (about 7–11 ms per invocation here) is paid whether or
   not the cache is used. `small-gzip` (§7.1) is the measured example.
6. **Cache state beyond this identity.** Eviction (8 candidates), cwd splits, cache growth and
   page-cache pressure are not in the decision.
7. **Whether a bootstrap lands on an eligible identity.** The reservation is spent before the trace; if
   the program turns out to be ineligible (randomness, unsupported output filesystem), the trace bought
   nothing. Observed in the CLI test's first run, which used `/tmp` (overlayfs) and was refused for its
   output file.
8. **Deopt cycles.** Both evaluations assume every post-trace invocation reuses the input, except
   where §13.3 abandons the record. A cycle of admit → hit → invalidate → admit pays the premium again,
   once per cycle. An abandonment also does not re-open the question: the stamp is permanent, so an
   identity whose hit later becomes cheap in the same cache is not served again.
9. **A cache that cannot write.** Two writes matter (a full disk, a read-only file system). The
   abandonment stamp is one: when it is refused, the refusal is remembered in memory for the rest of
   that process. The other is the **pending evaluation** written before an adaptive hit: when it cannot
   be written, no hit is served at all and the command runs natively. So an adaptive cache whose
   **database file** is read-only in a writable directory serves no hits, and a claim that is never
   cleared retires its record from reuse for ever (§13.3, §15.1). Neither is a bound that a single
   process has to hold. The boundary is the cache **directory**, not the database file: when the
   directory is read-only, `always`, `auto` and `adaptive` cannot open the cache at all and exit 1 at
   `Cache::open` with no run report and no command output (`tracejit: <error>` on stderr), so no
   command runs and this reason does not apply.
   `--admission never` is the only policy that runs there. That is pre-existing behaviour at
   `Cache::open`, not a consequence of the pending claim (§16.1).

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
* Three rows of the first calibration run show a negative premium (§3.1): on this host the traced run is
  sometimes faster than the direct one. **They do not reproduce**: the second run measured none, the
  third measured two. Kept in every table, and treated as unmeasured at the identity level.
* Revision 2 bootstrapped `small-gzip` and `write-16m` and both ended worse than always (§7). Revision 3
  tracejit's startup under any policy that opens the cache. Revision 3 traced `small-gzip` and lost
  31.84 ms to always on it; revision 4 traces it again and loses 49.31 ms (§7.1).
* **Abandonment has a price and it is measured.** On `write-16m` the stamp costs 16.78 ms in the
  five-invocation offline window (241.15 ms against 224.37 ms), because serving the already-paid hit
  would save 8.38 ms on every later use. The stamp is a policy choice — its own one-reuse test must be
  taken seriously — not a free safety property (§13.3).
* **The sign of the one win moves with the round.** `file-writer`'s 49.62 ms win against always in
  revision 4 rests on two of three rounds; round 2 loses 254.98 ms. `tiny-true`'s refusal was 7.70 ms
  better than always at revision 3 and 3.21 ms worse at revision 4. Both comparisons are kept.
* **`mid-gzip` is 228.99 ms slower than native on the revision-4 run**, where revision 3 measured it
  56.27 ms faster. The negative result is kept.
* **A stamp that cannot be written is not durable (revision 4).** The process refuses the record from
  then on, and the next process served it once more; that was measured at revision 4. **Superseded by
  §15.1:** under revision 5 the pending claim, not the stamp, bounds reuse, so with the claim taken and
  not cleared the next process answers `PendingEvaluation` and runs natively (§13.3, §15.1, §16.3). The
  revision-4 result is kept as a result, not as the current bound.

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
`host_calibration_remeasure.json`, `host_calibration_r3.json`, `offline_eval.json`, `e2e.json`.

## 10.1 The revision-3 run, as printed

```
python3 research/tj-admit-001/calibrate_host.py --rounds 5 --out host_calibration_r3.json   # exit 0
  true             D     0.43 ms  C     2.99 ms  H     0.98 ms  premium    +2.56 ms
  spin-90ms        D    38.12 ms  C    36.75 ms  H     0.98 ms  premium    -1.36 ms
  spin-700ms       D   266.58 ms  C   262.68 ms  H     1.02 ms  premium    -3.91 ms
  gzip-stdout-4m   D    46.06 ms  C    55.64 ms  H     2.68 ms  premium    +9.58 ms
  write-16m        D    35.70 ms  C    50.64 ms  H    29.03 ms  premium   +14.94 ms
  host hit ceiling 29028000 ns | host premium ceiling 14942000 ns | host hit minimum 979000 ns

python3 research/tj-admit-001/evaluate_rule.py                                           # exit 0
  local totals: rule 989.66 ms | always 599.23 ms | never 2099.11 ms
  local net saving of the rule vs always: -390.43 ms | vs never: +1109.44 ms
  records abandoned after measurement: 1; without abandonment the rule would total 972.88 ms (-16.78 ms)

cargo test -p tracejit-core admission_adaptive        # 19 passed
cargo test -p tracejit-cli --test adaptive_admission  # 6 passed
cargo test -p tracejit-cache --lib                    # 58 passed
```

The e2e table of §7 is this build: `python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3`,
exit 0, correctness gate passed, binary sha256 `300c6aa7…`. Revision 4 re-ran it on the revision-4
build; the totals differ from revision 3 because the host is shared, and both runs are printed.

## 11. Disposition of the review's findings

| finding | disposition |
| --- | --- |
| **B1** correctness gate never checked output files or stderr | **fixed**: a 16 MiB file-producing workload and a stderr line, compared per invocation (`sha256`, mode, size, stderr bytes); the CLI test does the same for a restored 4 MiB file (§7.3, §6) |
| **B2** a measured sample could not move `max(fit, sample)` | **fixed**: the fit is gone; a per-identity measurement **replaces** the ceiling, and §7.2 of revision 1 is removed. The revision-1 threshold (424 ms, independent of any measurement) is recorded here as the reason for the change |
| **B3** G2 was an unconditional 38.18 ms floor | **fixed**: G2 is the measured minimum hit (0.919 ms) before a sample and the exact comparison after it; the false claim that a sample below `D` could pass G2 is gone with the floor |
| **B4** two controls could never fire | **fixed**: the 6 ms hit floor and the lower extrapolation bound are deleted with the fit |
| **B5** the 2× tolerance was tuned to a case | **fixed**: removed, with no test pinning an unsupported admit; §9 keeps the record |
| **B6** the 95.5 % number lived on an unmerged branch | **fixed**: §1.2 now cites `research/tj-restore-001/README.md` and `session.json` at `main` `c0a24f7` (merged as PR #91), names the build, states the statistic, and ships a byte-identical session copy that `verify_restore_share.py` recomputes |
| **B7** the offline evaluation assumes a perfect hit rate | **stated** in §5 and §8.8; not modelled |
| **B8** `p̂` from one sample is a prior; one event flips it | **stated**: the formula is unchanged on purpose (a skip is a decision, not reuse evidence), the prior is named as a Jeffreys prior, and a unit test shows one deopt cycle refusing a win |
| **B9** the stored "direct" sample is a blend; `record_cold_cost` was a bare UPDATE | **fixed**: the blend is gone. `record_native_direct` is the only writer of `direct_ns` and only a native execution calls it; `record_hit` and `record_cold` have their own columns. Cache test `the_direct_column_holds_only_the_native_sample`; the e2e measurement was re-run because `D` changed for every identity (§13.2) |
| **B10** a refused run can abort after the child ran | **fixed**: the report is built before the cost history is written, and a failed write is recorded on the report (`reasons` and `decision_reason`), never raised. CLI test `an_admission_write_failure_keeps_the_completed_native_result` injects a failure on every admission write and keeps exit 7 with the child's bytes (§13.1) |
| **B11** PROJECT_STATE said 240 invocations and 1–10 ms hits | **fixed**: 225 invocations, and the measured hits of this host stated as 0.9–35.6 ms |
| **B12** "the five admitted rows" | **fixed**: "the five rows with a negative saving" (§5.2) |
| **B13** measured quantities quoted as predictions | **fixed**: row 7 and row 18 now quote the rule's inputs (§5.2) |
| **B14** §0 called two refused workloads "profitable" | **fixed**: §0 and §7.1 agree that only `mid-gzip` was profitable |
| **B15** §7 labelled totals as medians and inverted its sign column | **fixed**: the table says "total of five invocations, median of three rounds", and the column is `always − adaptive` with its direction stated |
| **B16** (second review) no abandonment and no bounded reconsideration after a bootstrap | **fixed**: the first hit after a trace is judged on measurement; a record the rule would refuse is stamped abandoned and is never served or retraced again. Bound: one decision per record, no second trace, one premium plus the hits served before the stamp. Unit test `measured_evidence_retires_a_record_the_rule_would_refuse`, cache test `abandonment_is_a_one_way_stamp`, and live evidence in `e2e.json` (§13.3) |
| **B17** (second review) the constants were called bounds | **fixed**: all three runs are printed beside the constants, the constants are the largest and smallest of the three, and the text says they are estimates that a fourth run can move either way. Unit test `the_constants_are_the_spread_of_the_three_committed_runs` derives them from the three files (§3.1) |
| **B18** (second review) the three negative-premium rows do not reproduce | **fixed**: §3.1 states that run 2 measured none and run 3 measured two, and a measured cold cost at or below the native run is treated as unmeasured rather than as a free win. Unit test `a_negative_measured_premium_is_treated_as_unmeasured` (§13.5) |
| **B19** (third review) the abandonment bound is false while the stamp write fails | **fixed twice**: revision 4 refused a refused stamp in memory for the rest of that process; revision 5 replaced that with a durable pending evaluation written before the hit, so the bound survives the process. Three tests, two of them across real process boundaries (§14.1, §15.1) |
| **B20** (third review) two numbers are not in the evidence | **fixed**: §3.1 row 3 now gives the sha `host_calibration_r3.json` holds (`e650df1a…`, not the end-to-end `ef435686…`), and the stamp count is corrected to what `e2e.json` holds. The record was wrong; the files were right (§14.2) |
| **B21** (third review) a CLI test failed 2 of 5 runs | **fixed**: the test accepts the refusals the rule actually produces (G1, G2 or G5) and still requires a native run; five full-file runs pass. The floor is not widened: on this host the refusal is G2 at D 0.76 ms (§14.3) |
| **B22** (third review) a refused record write destroys a restored hit | **fixed**: the hit path and the traced path build their report before writing the record, and a failure is stated on it. CLI test `a_record_write_failure_keeps_the_restored_hit` (§14.4) |
| **B23** an old blended `direct_ns` row is never repaired | **stated**: only the next native execution replaces it, and a hit never does (§13.2, §14.5) |
| **B24** `--admission auto` serves a stamped record | **fixed**: every measuring policy honours the stamp (§14.1) |
| **B25** abandonment judges a sample with no age limit | **fixed**: the same 30-day limit applies, tested at the boundary (§14.5) |
| **B26** the `file-writer` sign rests on two of three rounds | **stated** in §0 and §7.1, with the round that disagrees (§14.5) |

The four decisions of record are implemented: a bootstrap trace is allowed, budgeted and bounded (§3.3);
host-local `C`/`H` are measured and required by a unit test (§3.1); measured values replace the fit
(§3.2); and the 2× tolerance is dropped (§3.2, §9).

## 12. Recheck of the open items after revision 3

The four items open in revision 2 are rechecked here, against the code and the measurements of this
revision.

| item | state | basis |
| --- | --- | --- |
| **B10** a refusal writes an admission row, so a cache write failure can abort a completed native run | **closed** | the report is built first; the write is attempted on the report and a failure is appended to `reasons` and `decision_reason`. CLI test injects a failure on every admission write and keeps exit 7, stdout, stderr (§13.1) |
| **`direct_ns` is a 3:1 blend** | **closed** | only `record_native_direct` writes `direct_ns`, with no blend; `record_hit` and `record_cold` write their own columns. Cache test, plus a re-run of both evaluations (§13.2) |
| **No abandonment after a bootstrap** | **closed** | the first hit after a trace is judged on measurement; a loser is stamped abandoned and is never served or retraced again. Bound: one decision per record, no second trace. Live in `e2e.json` on `file-writer` and `small-gzip` (§13.3) |
| **The ceilings need a second host** | **still open, by nature** | `research/tj-restore-002` exists only on `research/tj-restore-002-independent-host` (head `18d8a64`, not on `main`) and reproduces the restore elision on a second **workspace**, not a second host's `C`/`H`. Three runs of *this* host now state the spread, which is the honest substitute, but no second host has measured the constants |

Unchanged: **`adaptive` is opt-in and the default remains `never`.** Making it the default still needs
the wrapper-floor decision for commands under about 10 ms.

## 13. Revision 3: the three blockers and the two findings

The second review (`research/tj-admit-001-review.md` §10–§17 at `61019cb`) confirmed the revision-2
correction and ruled three items blocking and two "acceptable only if handled honestly". Each is
answered here with the code, the test and the number.

### 13.1 B10 — a completed run keeps its result when bookkeeping fails

`run_direct` now builds the whole `RunReport` — stdout, stderr, exit status, termination — and only
then attempts the admission write. A failure is turned into a sentence on the report:

```
admission cost history was not recorded: injected admission write failure
```

appended to `reasons` and to `decision_reason`, and the run returns `Ok`. The same rule now covers the
other three bookkeeping writes: the hit path (`record_hit`), the traced path (`record_cold`, which also
counts a deopt), and the hit-path abandonment stamp. None of them can replace a completed execution
with an error.

The test is `an_admission_write_failure_keeps_the_completed_native_result`. A shell child prints
`native-output`, writes `native-error` to stderr and exits 7; the cache refuses every admission write;
two adaptive invocations each return **exit 7** with those bytes and a report that names the failure.
Because the write failed, no cost sample exists, so both invocations are refused at G1 — the policy
loses its measurement, not the user's result. That is the trade the review asked for.

### 13.2 B9 — the direct estimate comes only from native executions

The 3:1 blend is removed. `Cache` now has three writers, each with its own column:

| writer | column | who may call it |
| --- | --- | --- |
| `record_native_direct` | `direct_ns` = this native sample, `skips + 1` | only `run_direct`, the native path |
| `record_hit` | `hit_ns` = this hit sample, `hits + 1` | the hit path |
| `record_cold` | `cold_ns`, `deopts` | the traced path |

The reviewed head measured the old behaviour exactly: 97.35 ms native became 101.83 ms after one traced
run and 105.18 ms after one hit, 8.0 % above the only native run ever measured. The cache test
`the_direct_column_holds_only_the_native_sample` reproduces those numbers against the new API and
asserts that `direct_ns` stays **97,352,770 ns** while `cold_ns` is 115,248,717 and `hit_ns` is
2,050,000.

This changes `D` for every identity, so both evaluations were re-measured on this build. Offline the
rule moved from +1,126.22 / −373.65 ms (against never / always) to **+1,109.44 / −390.43 ms**; end to end
it moved from +2,041.87 / −814.61 ms (against native / always) to **+1,159.68 better than native /
775.93 ms worse than always**. The end-to-end change is dominated by §13.3, not by this one. Revision 4
re-measured again (§7); the direction is the same and this paragraph keeps the revision-3 figures it
describes.

**A row written under the old blend is not repaired.** No migration rewrites `direct_ns`; schema 4 only
adds the stamp. The rule of the cache is: `direct_ns` becomes native-only at the next **native**
execution of that identity, because `record_native_direct` overwrites it with the sample it just
measured, while a hit and a trace never change it. An identity that keeps taking the hit path therefore
keeps its blended value, and `abandonment` reads that value on every adaptive hit. Clearing the column
once (`direct_ns = 0`) would also be honest and costs one direct run per warm identity; this revision
states the rule instead of choosing that (review finding B23).

### 13.3 B16 — abandonment, and the bound

A bootstrap can measure an identity whose record cannot repay. Revision 3 answers with one decision
per record:

1. the hit is served and its cost is recorded;
2. `admission_adaptive::abandonment` judges the record on the **measured** numbers;
3. if it refuses — the measured hit is not cheaper than the run, or one reuse of the measured hit
   cannot repay the measured premium with the 25 % margin — the record is stamped abandoned;
4. from then on the admission block sees the stamp and calls `run_direct`, so the identity is **never
   served and never retraced** again. The stamp is a one-way write in SQLite, tested by
   `abandonment_is_a_one_way_stamp`, and it survives later native samples.

**The bound, and it is durable.** A record is judged at most once, because the first refusal ends its
life; no second trace is ever bought for the same identity, because the cold sample already exists and
the budget is per cache; and the excess over the best alternative is one premium plus the hits served
between the trace and the stamp — one hit in both measured cases. That bound rests on the stamp
persisting, and the stamp is a SQLite write. A cache whose **database file** is read-only in a
writable directory refuses it, and revision 3 then served and judged the same record on every
invocation. A **read-only cache directory** is a different case: `always`, `auto` and `adaptive` exit
1 at `Cache::open` with `tracejit: <error>` on stderr and no command runs, so nothing is served or
judged, and `--admission never` is the only policy that runs (§16.1).

Revision 5 makes the bound independent of any single write. Before an adaptive hit that needs a
decision is served, `Cache::begin_admission_evaluation` writes a **pending evaluation** to the cache
database, before any cached output is restored. If that write fails, no hit is served and no adaptive
decision is taken: the command runs natively. The row is cleared only after the cost history — and, when
the rule abandons the record, the stamp — are committed. A row that is still there on a later process
means a decision was never recorded, and `Cache::admission_block` refuses the record from then on.
Because `tracejit run` is one process per command, this is the only durable form of the bound: process
memory cannot hold it (review findings B19 and B27, §15.1). The cost is stated plainly: a process killed
between the claim and the clear retires that identity from reuse, and a record with an unreadable cost
history is retired the same way. Both are fail-closed — the command still runs, natively, with the same
bytes — and both are reported on the run that sees them.

Revision 4's process-wide memory (`refused_stamps`) remains as a second guard inside one process, and its
test `a_refused_stamp_refuses_the_record_for_the_life_of_the_process` still passes. It is no longer what
the bound rests on, and §14.1's "one hit per process" sentence is superseded by this section.

**What it costs, stated plainly.** For `write-16m` the premium is already paid, so serving its
35.61 ms hit would save 8.38 ms on every later invocation. Retiring the record instead makes each of
those invocations pay 43.99 ms. In the five-invocation offline window that is **16.78 ms** (241.15 ms
with the stamp against 224.37 ms without), and on `file-writer` end to end it is the opposite sign:
retiring the record ends **207.15 ms better than always** at revision 3, **49.62 ms** at revision 4 and
**191.11 ms** at revision 5, where revision 2 ended 6.60 ms worse. The
stamp is a policy choice — the rule's own one-reuse test must be honoured — and this record carries its
price rather than hiding it.

**Live evidence.** `e2e.json` shows it, not just a simulation: `file-writer` decides
`Skipped, Executed, Reused, Skipped, Skipped` in round 0 and serves one hit per round, and every later
invocation carries `the admission policy abandoned this identity: its measured hit cost was not below
its native runtime, so neither a hit nor a second trace can pay; running natively`. Ten invocations in
the revision-5 run carry that reason: six `file-writer`, two `small-gzip`, two `mid-gzip`. The count of
visible reasons is smaller than the count of stamps by design: a stamp written after the last
invocation of a round cannot be shown by an invocation that follows it in the same round (review
finding B30.3). Revision 3 printed "nine stamps"; the file it cited held three, so that sentence was
wrong (B20).

### 13.4 B17 — the constants are estimates

Every measured value is printed next to the constants (§3.1): hit 35.606 / 22.652 / 29.028 ms, premium
29.560 / 9.020 / 14.942 ms, smallest hit 1.100 / 0.919 / 0.979 ms. The constants are the largest hit,
the largest premium and the smallest hit minimum of the three, and the unit test derives them from the
three committed files. Three claims are corrected:

* "An upper bound, never a prediction" is gone from the code; the text says estimate and says a fourth
  run can move it either way;
* `HOST_HIT_MIN_NS` was 1.100 ms, which was not the smallest measurement (0.919 ms). It is 0.919 ms
  now;
* the evidence note claimed three runs while two were committed. Three are committed now, and the note
  names the rule that derives the constants.

One consequence is visible in the rule: with 0.919 ms as the floor, a 0.99 ms command is no longer
refused at G2. It would have been handed a bootstrap trace worth thirty times its run, so the bootstrap
now has a second bound — it is offered only when the charge can be repaid within
`BOOTSTRAP_HORIZON_REUSES` = 10 reuses at the optimistic saving. Test
`a_millisecond_command_is_refused_without_an_exploration_trace`.

### 13.5 B18 — the negative-premium rows, and what the model does with them

Run 1 measured three negative premiums (`spin-90ms` −7.324, `spin-700ms` −7.398, `gzip-stdout-4m`
−5.049 ms); run 2 measured none; run 3 measured two (`spin-90ms` −1.36, `spin-700ms` −3.91 ms). §3.1
now says so, with the per-row values of all three runs in the evidence files beside it. The model handles
a negative sample in the two places it can reach it:

* the premium estimate takes the largest premium of the matrix, so a negative row cannot lower it;
* an identity whose measured cold cost is at or below its measured native run is treated as
  **unmeasured**, so the estimate stands and `G5` keeps its margin. Without that, a crossing of two
  timings would read as "the trace is free" and pass `G5` with no margin at all (unit test
  `a_negative_measured_premium_is_treated_as_unmeasured`).

## 14. Revision 4: the third review

The third review (`research/tj-admit-001-review.md` §18–§26 at `579f451` on `review/tj-admit-001`)
closed B10, B9, B17 and B18, marked B16 PARTIAL and ruled four findings blocking. Each is answered here
with the code, the test and the number.

### 14.1 B19 — a stamp that cannot be written still refuses the record (superseded by §15.1)

`Cache::abandon_admission` is a SQLite write, and a cache that reads but cannot write refuses it. The
method now remembers that refusal in a process-wide set keyed by cache root and lookup key, and
`Cache::is_abandoned` consults it after the durable column. So the record is refused for the life of
the process even though its row is unstamped. The admission block in `crates/tracejit-core/src/lib.rs`
calls `is_abandoned` before any record is read, so a refused stamp cannot lead to another hit or to a
second trace.

The test is `a_refused_stamp_refuses_the_record_for_the_life_of_the_process` (cache crate). It seeds a
row, sets `PRAGMA query_only=ON` so the write is refused for real, asserts that the write fails, that the
durable column is still 0, that `is_abandoned` is still true, and that a **new `Cache` handle opened in
the same process** still refuses the record while another identity is not affected.

The honest limit, and the fourth review measured it: the memory is not durable, and `tracejit run` is
one process per command, so "one hit per process" is one hit per invocation. The reviewer refused the
stamp with a SQLite trigger and ran three CLI invocations: all three served the record (`hits` 1 → 3,
stamp 0), the fourth and fifth showed no abandonment note, and the rule re-admitted what it had refused.
That is why revision 5 replaces the bound instead of documenting it: §15.1 writes a durable pending
evaluation before the hit.

B24 is closed in the same place: the stamp is a property of the record, so `auto` and `auto-legacy`
honour it as `adaptive` does, and each of them runs the command natively instead of serving a record its
own measurement refused. `always` is the exception, and it is not a stamp reader: its whole admission
block, including the stamp and the pending-row checks, is skipped, so a record with an uncleared claim
is still served by `always` (§15.2, §16.3).

### 14.2 B20 — two numbers corrected to their files

**The record was wrong and the files were right.** `host_calibration_r3.json` holds
`"tracejit_sha256": "e650df1afb81aafcd06e1ff9afb5e382941e885a1d33b0640bb726040504dee4"`; revision 3
printed `ef435686…` in that row, which is the sha of the end-to-end binary in `e2e.json`. §3.1 now
prints `e650df1a…` and names the mistake.

The stamp count was wrong the same way. Revision 3 said "nine stamps in total across the run for
`file-writer` and two for `small-gzip`". The `e2e.json` it cited holds three stamps for `file-writer`
(one per round) and two visible for `small-gzip`. The revision-4 run holds three for each, one per
round, and nine invocations carrying the abandoned reason. §13.3 now states what the file holds, and
§7 prints the run.

### 14.3 B21 — the short-command test matches the rule

`a_cheap_command_is_refused_and_still_runs_natively` asserted only `G1` or `G2`. At head `cf41fe4` the
second invocation measured 1.22–1.25 ms on the reviewer's loaded host, above the 0.919 ms hit minimum,
and the rule refused at `G5` instead, so the test failed 2 of 5 file runs. On this host today the same
invocation measures D 0.76 ms and the refusal is `G2`:

```
Skipped | adaptive admission refused at G1 (D 0.00 ms, ...)
Skipped | adaptive admission refused at G2 (D 0.76 ms, C 30.32 ms, H 35.61 ms, p 0.500, observed 1, ...)
```

The test now accepts `G1`, `G2` or `G5` and keeps every other assertion: the decision is `Skipped`, the
kind is `Executed`, and the command runs. Five full-file runs of `cargo test -p tracejit-cli --test
adaptive_admission` each printed `6 passed; 0 failed`. The floor is not widened: a run below 0.919 ms is
still refused at `G2`, and the rule is unchanged. The remaining limit is honest and named: the test is
deterministic while `/bin/true` measures below 4.31 ms on this host, the point where the bootstrap
horizon starts to offer a trace; above that the rule has changed its answer, and the test would say so
rather than hide it.

### 14.4 B22 — a refused record write keeps a completed result

The hit path called `cache.put_execution(&candidate)?` after `restore_outputs` had already replaced the
workspace, and `store_outcome` called it after the traced child had finished. Both now build the report
first and append `the execution record was not persisted: {error}` to its reasons when the write fails.
The fault-injection hook is `TRACEJIT_TEST_RECORD_FAIL`, filtered from the child environment like the
other supervisor knobs.

The test is `a_record_write_failure_keeps_the_restored_hit`. Three adaptive invocations of a program that
writes a 4 MiB file and one stderr line; the third is the first hit, it restores the file, and the record
write is refused. The test asserts exit 0, a printed report, `Reused`, the hit's own decision reason, the
native bytes on stdout and stderr, the native output file, and the refused write on the report. The
reviewer measured the old behaviour as exit 1, no output, no report, with the file already restored.

### 14.5 B23–B26, the four open points

* **B23 — old blended rows.** Stated in §13.2: no migration rewrites `direct_ns`; it becomes native-only
  at the next **native** execution, and a hit never changes it. So a warm identity that keeps hitting
  keeps its blended value, and `abandonment` reads it.
* **B24 — `auto` served a stamped record.** Fixed in §14.1: every measuring policy honours the stamp.
* **B25 — no age limit on the judged sample.** `abandonment` now takes the current time and refuses to
  judge a sample older than `ADMISSION_SAMPLE_TTL_MS` (30 days), the same limit `decide` applies. The
  stamp is permanent, so the number it rests on must be current. Test
  `a_stale_sample_does_not_retire_a_record`, including the inclusive boundary. The Python mirror takes
  the same argument and the offline totals are unchanged (`offline_eval.json`).
* **B26 — the `file-writer` sign.** Stated where the number is: §0 and §7.1 name round 2, where adaptive
  loses 254.98 ms, so the median win of 49.62 ms rests on two of three rounds.

### 14.6 The merge with `main`

The branch did not merge into `main` `c0a24f7`: both sides had appended their own scratch rules at the
end of `.gitignore`, so `git merge-tree` exited 1 on that file. A rebase of five published commits would
need a force-push, which the rules forbid, so the branch **merges** `c0a24f7` instead: one merge commit,
fast-forward push, `main` untouched. The conflict is resolved by keeping both sides — `main`'s
TJ-RESTORE-001 block (`.tjrestore001/`, `.tmpdir/`) and this branch's `.tj-admit-e2e/` and
`.tj-admit-calibrate/` — with nothing dropped from either.

### 14.7 Checks on this head

`cargo fmt --all -- --check` clean; `cargo clippy --workspace --all-targets --all-features -- -D
warnings` exit 0. On the revision-4 branch commit `78878af`: `cargo test --workspace` **444 passed, 0
failed, 1 ignored** (29 result lines, including `linux_integration`'s 97), and `cargo test -p tracejit-cli
--test linux_integration -- --test-threads=1` **97 passed**. On the merged tree `6c9300b` the same four
commands printed **465 passed, 0 failed, 1 ignored** and **98 passed**; the difference is the
TJ-RESTORE-001 tests that `main` brings. `cargo test -p tracejit-core admission_adaptive` **19
passed**; `cargo test -p tracejit-cli --test adaptive_admission` **6 passed**, five file runs in a row
with no failure; `cargo test -p tracejit-cache --lib` **58 passed**. The harness is §7: exit 0, 225
invocations, correctness gate passed. `evaluate_rule.py`, `reproduce_b2.py` and `verify_restore_share.py` exit 0, and
`offline_eval.json`, `reproduction.json` and `restore_share.json` are unchanged by this revision.

## 15. Revision 5: the fourth review

The fourth review (`research/tj-admit-001-review.md` §27–§35 at `6b819ea` on `review/tj-admit-001`)
reproduced every check of revision 4 — 465 passed and 98 on the merged tree, 444 and 97 at `78878af`,
cache `--lib` 78, CLI 6 in five runs, the harness exit 0 over 225 invocations — and closed B20, B21 and
B22. It kept **B19 open**: the library refusal was real, but `tracejit run` is one process per command,
so the reviewer's three CLI invocations all served the refused record and the verdict reversed. B29
blocked merge with it; B28 and B30 did not block and are fixed here.

### 15.1 B19 — durable pre-use authorisation (was B19 and B27)

The consultant's ruling, which the owner adopted, was: no side marker file, no promise from
process-local memory, and durable pre-use authorisation with a native fallback. The rule has three
parts, and the code now has one line of state per identity per hit:

1. **Before** an adaptive hit that needs a decision is served, the claim is persisted.
   `Cache::begin_admission_evaluation` inserts `lookup_key` and a timestamp into a new
   `admission_pending` table (schema version 5) **before** `restore_outputs` touches the workspace. If
   that insert fails — a read-only database, a full disk, a concurrent claim — the loop calls
   `run_direct`: no hit is served and no adaptive decision is taken.
2. The claim is cleared **only after** the decision is committed: `record_hit` (the measured hit cost
   it judges) and, when the rule abandons the record, `abandon_admission`. A failed cost history or a
   failed stamp leaves the claim in place.
3. A record with an outstanding claim is never reused. `Cache::admission_block` answers
   `Abandoned`, `PendingEvaluation` or nothing in one query, before any candidate is decoded, and the
   `PendingEvaluation` answer calls `run_direct` with the reason
   `a pending admission evaluation for this identity was never cleared: the decision that authorises
   reuse is not durable, so neither a hit nor a second trace can pay; running natively`.

   The reason string is the code's report text, and it describes steady state. The first invocation
   after a killed restore does trace once, through the interrupted-restore recovery in `tracejit-core`
   before the admission block, then re-executes. It serves no hit and the record stays retired, so the
   invariant holds while the sentence does not (§16.3).

Every path where the claim was taken and the hit was not served releases it too — a corrupt object, a
refused output precondition, any restore error, and the inherited-stream deopt — so a record is not
retired because a restore failed.

**The consequences, stated plainly.** While the cache **database file** cannot be written, adaptive
serves no hits at all; it runs every command natively. That is the ruling's price and it is fail-closed.
The boundary is the kind of write refusal: a **read-only cache directory** stops every policy except
`never` before a command starts, at `Cache::open`, with exit 1, no run report and no command output
(`tracejit: <error>` on stderr), so the native fallback cannot run there either (§16.1). A process killed
between the claim and the clear, or a record whose cost history cannot be read, retires that identity
from reuse; again the command still runs, natively, with the same bytes. Revision 4's process-wide
`refused_stamps` set is kept as a second guard inside one process, and its test still passes, but the
bound no longer rests on it.

**What this answers about "one process".** §13.3 now says that `tracejit run` is one process per
command and that the bound does not depend on process lifetime (B27). No sentence in this record claims
a bound a single process cannot hold.

**Tests, with real process boundaries.** Each invocation below is a separate `tracejit` process against
one shared cache, and the hit counter is read from the cache database, not from the report:

* `an_unrecordable_pending_evaluation_runs_natively` — `always` writes the record, `auto` serves one hit
  (`hits` 1), then **five** adaptive processes run with `TRACEJIT_TEST_PENDING_FAIL`. Each must be
  `Skipped`, `kind: Executed`, with the pending refusal on the report, the native stdout and stderr
  bytes, exit 0. After the five, `hits` is still 1 and no claim row exists.
* `an_uncleared_pending_evaluation_is_never_reused` — the third process is served (the hit is not lost)
  but its cost history write is refused (`TRACEJIT_TEST_ADMISSION_FAIL`), so the claim stays. Five
  further adaptive processes with write access restored must all be `Skipped`, `hits` must still be 1
  and the claim row must still be there: the record is not readmitted. The refused decision write is on
  the served report, which is also B22's property under a different trigger.
* `a_pending_evaluation_refuses_the_record_until_it_is_cleared` (cache crate) — the claim is durable
  across a dropped handle, a second claim is refused, another identity is not affected, and only a
  clear releases the record.

### 15.2 B28 — `always` does not consult the stamp, and the help text is true

The review's premise was that `is_abandoned` is consulted for every policy except `never`. It is not:
the whole admission block, including that check, sits inside `if options.admission != Admission::Always`
in `crates/tracejit-core/src/lib.rs`. `always` never reads the stamp or the pending row, so
`--admission always` and the help text "Trace and cache every invocation" still describe the same code.
The record says which policies honour the stamp (§13.3, §14.1): the measuring ones.

The test is `always_does_not_consult_the_abandonment_stamp`. It records with `always`, serves one `auto`
hit, stamps the record in the database (no CLI path can abandon from `always`), and then asserts that
`always` still serves the hit with the native bytes, while `auto` on the same stamped record is
`Skipped` with `the admission policy abandoned this identity` on the report and the hit counter
unchanged. If the code ever made `always` honour the stamp, this test fails and the help text is wrong.

### 15.3 B29 — both remaining `put_execution` calls are non-fatal

Two `?` sites survived revision 4. Both now build the result first and put the refusal on the report:

* the **pre-enforcement deoptimisation**, which runs before the command starts: the reason is
  `cached execution deoptimized before enforcement; the deoptimised record was not persisted: …`;
* the **inherited-stream deopt after a successful restore**, the same fix: the workspace already holds
  the restored bytes, so the run is retraced and the refusal is appended to the retrace reason.

The test is `a_refused_record_write_before_an_enforced_retrace_keeps_the_run`. A `Guarded` record is
created with `always`; the input then changes, so the recorded guard fails; an `--enforce` run keeps the
candidate for re-execution, fails its guards and must write the deoptimisation to the record, which
`TRACEJIT_TEST_RECORD_FAIL` refuses. Before this fix that refusal was an abort before the command
started: no execution, no report. The test asserts exit 0, a printed report, `Deoptimized`, the
retraced stdout bytes, and both the deoptimisation and the refused write on the report.

**The inherited-stream site is reachable and untested.** The earlier text said this tree classifies a
read from inherited descriptor 0 as `not replayable` and cited
`docs/audits/PHASE2D_DIRECT_COMPATIBILITY.md` for it; both were wrong. The fifth review produced an
`InheritedStream` guard by a read from inherited fd 0 at a regular file on this tree and read it out of
the stored record, and a second process that shares the descriptor is enough. The site is fixed and
inspected; the tested site is the pre-enforcement one. This record claims no test for the
inherited-stream site (§16.2).

### 15.4 B30 — three record items

1. **The cache test count.** §6 printed 58 after the merged-tree counts. 58 is the pre-merge number at
   `78878af`; 78 on the merged tree (`6c9300b`), 79 with revision 5's new test. §6 now names the tree.
2. **§0's net.** The +1,246.54 ms of revision 4 and the +1,492.60 ms of revision 5 are `cpu-spin`
   alone. §0 now says so and prints the other four workloads' 289.38 ms combined loss, and §7.1 names
   all four.
3. **§13.3's stamp clause.** Five of six stamps were shown by the file and the sixth was inferred. §13.3
   now states the invariant instead: a stamp written after the last invocation of a round cannot be
   shown by that round, and the revision-5 run's ten abandoned-reason invocations are named by workload.

### 15.5 What did not move

No classification, guard, restore check, cache key, admission constant, threshold or typestate gate
changed. The adaptive rule is the revision-4 rule: same ceilings, same 30-day sample limit, same
bootstrap budget, same one-reuse test. The new writes are bookkeeping that can refuse a hit, never
permit one, and the only test assertion touched in this revision is the new suite. Schema version 5 adds
one table; `main`'s cache migrates into it in one transaction with the existing v1 migration.

### 15.6 The revision-5 numbers, against revision 4's

The harness was re-run because an adaptive hit now writes two more rows (§7): binary
`8cfcc910b3c8447189be101e840b379f8be3af4dc8a6ac9f0c320c0c72cc487a`, exit 0, 225 invocations,
correctness gate passed. Adaptive is 1,492.60 ms better than native and 670.62 ms worse than always on
this run, against 1,246.54 and 974.46 at revision 4. The per-workload signs move with the host: `mid-gzip`
was 228.99 ms slower than native and is 2.15 ms better here, `file-writer` was 49.62 ms better than
always and is 191.11 ms better here, `tiny-true` was 3.21 ms worse than always and is 8.61 ms worse. The
round that disagrees is printed in every case (§7.1), and no claim of speedup rests on a single run.

### 15.7 Checks on this head

`cargo fmt --all -- --check` clean; `cargo clippy --workspace --all-targets --all-features -- -D
warnings` exit 0; `cargo build --release --workspace` exit 0. `cargo test --workspace` **469 passed, 0
failed, 1 ignored** (29 result lines, including `linux_integration`'s 98). `cargo test -p tracejit-cli
--test linux_integration -- --test-threads=1` **98 passed**. `cargo test -p tracejit-cache --lib` **79
passed**; `cargo test -p tracejit-core admission_adaptive` **19 passed**; `cargo test -p tracejit-cli
--test adaptive_admission` **10 passed**. The harness is §7: exit 0, 225 invocations, gate passed.
`evaluate_rule.py`, `reproduce_b2.py` and `verify_restore_share.py` exit 0, and `offline_eval.json`,
`reproduction.json` and `restore_share.json` are unchanged by this revision.

### 15.8 State of the fourth review's findings

| finding | state at this head | proof |
| --- | --- | --- |
| **B19** the bound is false while the stamp write fails | **CLOSED** — durable claim before the hit, cleared only after the decision, never reused when uncleared; the CLI is a sequence of processes and the bound no longer depends on one | `an_unrecordable_pending_evaluation_runs_natively` (five processes), `an_uncleared_pending_evaluation_is_never_reused` (five processes after write access is restored), `a_pending_evaluation_refuses_the_record_until_it_is_cleared` (cache); §15.1 |
| **B27** the record does not say what a process is in the CLI | **CLOSED** — §13.3 states it and §15.1 states the consequence | the two B19 tests: a later process is refused |
| **B28** `always` and the stamp | **CLOSED** — the premise was wrong; `always` never reads the stamp, and the help text is unchanged and true | `always_does_not_consult_the_abandonment_stamp`; §15.2 |
| **B29** two `put_execution` calls still abort a result | **CLOSED** — both are non-fatal, before the command starts and after a restore | `a_refused_record_write_before_an_enforced_retrace_keeps_the_run`; the inherited-stream site is reachable and untested (§15.3, §16.2) |
| **B30** three record items | **CLOSED** — cache count names its tree, §0 names `cpu-spin` and the 289.38 ms of the other four, §13.3 states the stamp-visibility rule | §15.4, §6, §0, §13.3; the table of §7 is recomputed from `e2e.json` |
| B20, B21, B22 | closed by the fourth review at `c6d842c`; nothing here moves them | review §29–§31 |
| B10, B9, B16, B17, B18, B23–B26 | still closed and unchanged | §13, §14.5 |

## 16. Revision 6: the B31–B34 record corrections

The fifth review (`research/tj-admit-001-review.md` §44–§47 at `906d2c2` on `review/tj-admit-001`)
accepted head `e66aa11` and left four record findings open, none of them blocking. This revision is
documentation only: no code, no test, no assertion, no threshold, no measured number and no closed
finding moves. Each finding is named here, and its boundary is stated plainly.

### 16.1 B31 — the read-only file system, and the two cases it covers

The record used one sentence for "a full disk, a read-only file system". There are two cases. This
section reasons from the code, not from a committed measurement: `Cache::open` needs a writable database
and directory, and the adaptive loop calls `run_direct` when the claim insert fails. The fifth review
(`research/tj-admit-001-review.md` §44) reports both cases; no test in this tree chmods a real database
file or cache directory.

* A **read-only database file in a writable directory**: the claim write is refused, no hit is served,
  and the command still runs natively with the same bytes. This is the described behaviour, and it is
  the case the bound's fail-closed fallback rests on.
* A **read-only cache directory**: `always`, `auto` and `adaptive` exit 1 at `Cache::open` before any
  command starts, with no run report and no command output; `main.rs` prints `tracejit: <error>` to
  stderr. `--admission never` is the only policy that runs. The
  native fallback cannot run there either, because the cache open fails first. This failure is
  pre-existing at `Cache::open` and is not caused by the pending claim.

§13.3, §15.1 and §8.9 now state both cases, and §13.3's parenthetical that named only "a read-only file
system" is corrected.

### 16.2 B32 — the inherited-stream site is reachable

§15.3 said a read from inherited descriptor 0 is classified `not replayable` and cited
`docs/audits/PHASE2D_DIRECT_COMPATIBILITY.md`, so the `InheritedStream` guard could not be produced
here. That is false: the review produced the guard by reading inherited fd 0 at a regular file on this
tree and read it out of the stored record, and a second process that shares the descriptor is enough.
The site is reachable. It is fixed and inspected, and it is **untested**; the tested site is the
pre-enforcement deoptimisation. The `not replayable` reason and the `PHASE2D` citation are withdrawn,
and no sentence now says the site cannot be tested.

### 16.3 B33 — two sentences made exact

1. §15.1's pending reason "neither a hit nor a second trace can pay" describes steady state. The first
   invocation after a killed restore does trace once, through the interrupted-restore recovery in
   `tracejit-core` before the admission block, then re-executes. It serves no hit and the record stays
   retired, so the bound holds and only the sentence was inexact. The quoted string is the code's report
   text and is unchanged; §15.1 states the recovery window beside it.
2. "Every measuring policy honours the stamp" (§0, §14.1) now says the other half: `always` reads
   neither the stamp nor the pending row, because its admission block is skipped entirely, so a record
   with an uncleared claim is still served by `always` (§15.2).

### 16.4 B34 — what a green `ubuntu-22.04` leg now means

The gate for the five output-file tests is the guard's own admission condition. `tracejit-core` marks an
output `Unknown` unless the filesystem is supported and `identity.idmap` is `MountIdMapping::Absent`
(core 1636–1676), and `validate_filesystem` refuses on the same two conditions at replay (guards
1408–1426). A host that cannot answer the mount-id question cannot admit an output-file record, so it
cannot produce an output-file hit; a test that asserts such a hit has nothing to assert there.

The consequences, stated plainly:

* The `ubuntu-22.04` leg cannot show the five skips in its log. It runs the ten `adaptive_admission`
  tests. Its kernel cannot report the two map bits and the supported mask that `mount_idmap` requires
  (they arrived in Linux 6.15), so five tests take the skip branch and five execute. The 22.04
  workspace steps are `phase11-matrix.yml` (debug and release) and `research-reproduction.yml`
  `verify (ubuntu-22.04)`, and none passes `--nocapture`; cargo captures the stderr of a passing test.
  So no `ubuntu-22.04` log holds a `RESULT … SKIP` line, and the five-skip reading comes from the fifth
  review's overlay file system lab run (§47), not from a 22.04 CI log. The `6.8.0-1073-azure` kernel
  string is the implementer's reading of the runner, not an observation in this record.
* A skipped test still counts as passed in that workflow. Cargo's summary reads
  `test result: ok. 10 passed; 0 failed` and the step exits 0, the same summary a fully capable host
  prints. On 22.04 the skip leaves no visible difference in the log. The only workspace step that
  passes `--nocapture` is `ci.yml`, and it runs on `ubuntu-24.04`. A skip count or annotation on the
  22.04 job would make the skips visible; this record does not add one.
* A capable host cannot hide a failure behind the gate. The gate is true only where the product itself
  would admit an output-file record, so a host that could fail the assertion cannot skip it. The gate
  ignores `read_only` and `mount_id == 0`, so a host that fails either still runs the test and fails it.
  The narrow risk is a test filesystem that becomes unsupported, for example the target tmpdir moving
  to overlayfs: five assertions then leave without a red check.
