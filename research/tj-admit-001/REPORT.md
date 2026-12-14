# TJ-ADMIT-001 — an adaptive admission rule from the B2 cost model

Status: research record, revision 1. Branch `feature/tj-admit-001-adaptive-admission`, based on
`main` `ed18578`. Zero external spend; one local Linux x86_64 host (2 vCPU, kernel 7.0.0-38,
glibc 2.39, Landlock ABI 8, ext4 workspace).

Two things are delivered: a rule that decides whether one execution should be traced at all, and
the measurement of whether it stops the net losses B2 found. The rule is opt-in
(`--admission adaptive`); the default policy is unchanged. Every number below was printed by a
command in this record, and the command is in §9.

## 0. Verdicts

| question | answer |
| --- | --- |
| Does B2 reproduce from the committed artifact? | **yes** — fit, 14/20 losses, and the 128-repeat gcc row all reproduce (§2) |
| Does the rule stop the 14 net losses on the recorded corpus? | **yes offline**: all 14 are refused; +3,982 ms against always-admiring over the 20 rows (§5) |
| Does it preserve the wins? | **only partly**: it also refuses two clear wins (c-numeric, −1,294 and −1,342 ms against always) and one marginal win (−155 ms). Every refused loss is reported next to them (§5) |
| Does it flip a net loss end to end on this host? | **no**: correctness holds, but the rule refuses the two loss workloads and leaves them losses; it also refuses two profitable workloads, one of which it makes 13 ms worse than always. The B2 hit model does not transfer to this host (§7) |
| Is correctness affected? | **no**: 180 invocations, every adaptive and always invocation byte-identical to native in stdout, exit status and output files (§7.3) |

## 1. Evidence read first

| id | what it says | where |
| --- | --- | --- |
| B2 | realistic end-to-end session and the full cost model: `C = 95.93 + 1.119 D` ms, `H = 38.18 + 0.048 D` ms, 14/20 timed rows net losses, `gcc-noopt-compile` needs 128 repeats | `research/b2-e2e-cost-model.md` (branch `research/b2-e2e-cost-model`, commit `ecdf99d`) |
| E1 | the 20 timed rows B2 fits | `benchmarks/results/phaseaa/results.json`, sha256 `9fa3e85f…b2773` |
| — | the hit is dominated by restore work; repeat measurement | **TJ-RESTORE-001 and TJ-RESTORE-002 are not present in this repository under those ids.** Every local and remote branch and all 706 commits were searched. The closest committed evidence is `research/tj-exp-002-live-session.md` (commit `2315803`): restore is 95.5 % of the hit (23.3–29.9 ms, 39 hits over 3 repetitions), and the repeat measurement is the three fresh-cache repetitions in that record. That record is used here; the two named records are an open item for the owner (§10). |

## 2. B2 reproduction

`python3 research/tj-admit-001/reproduce_b2.py` (exit 0) reads the committed artifact, checks its
digest against the one B2 recorded, and recomputes every claim.

| claim | B2 | recomputed |
| --- | --- | --- |
| cold fit `C = a + b D` | 95.93 ms, 1.119, R² 0.871 | **95.93 ms, 1.119, R² 0.871** |
| hit fit `H = a + b D` | 38.18 ms, 0.048, R² 0.097 | **38.18 ms, 0.048, R² 0.097** |
| net-loss rows | 14 of 20 | **14 of 20** |
| rows where `H < D` | 6 of 20 | **6 of 20** |
| `gcc-noopt-compile` break-even | 128 | **128** |

Break-even is the committed harness definition (`benchmarks/realworld_v2/runner.py:989-994`):
`n* = max(1, ceil((C - D) / (D - H)))` **repeats after the cold run**. Total invocations from a
cold start are `N* = n* + 1`. Both columns are given below so the gcc figure is not ambiguous:
B2's 128 is the repeat count, so the row needs 129 invocations.

| # | workload | D ms | C ms | H ms | n* repeats | N* uses | reps in corpus | repays inside the recorded workload | recorded n* |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| 0 | c-numeric-integration | 344.88 | 384.15 | 11.44 | 1 | 2 | 5 | yes | 1 |
| 1 | c-numeric-integration | 355.94 | 379.41 | 14.49 | 1 | 2 | 5 | yes | 1 |
| 2 | cut-columns | 3.58 | 49.47 | 24.11 | never | — | 20 | no | null |
| 3 | cut-columns | 3.31 | 43.42 | 21.09 | never | — | 20 | no | null |
| 4 | gcc-cc-heavy-tu | 610.11 | 806.31 | 86.35 | 1 | 2 | 5 | yes | 1 |
| 5 | gcc-cpp-preprocess | 16.46 | 195.65 | 68.94 | never | — | 20 | no | null |
| 6 | gcc-fanalyzer | 26.72 | 202.77 | 72.22 | never | — | 5 | no | null |
| 7 | gcc-noopt-compile | 73.28 | 365.46 | 70.98 | 128 | 129 | 10 | **no** | 128 |
| 8 | gcc-syntax-only | 29.32 | 261.09 | 73.32 | never | — | 20 | no | null |
| 9 | gzip-6-stdout | 7.29 | 33.64 | 17.12 | never | — | 10 | no | null |
| 10 | gzip-6-stdout | 6.62 | 46.92 | 13.14 | never | — | 10 | no | null |
| 11 | gzip-6-stdout | 6.19 | 40.18 | 13.41 | never | — | 10 | no | null |
| 12 | objdump-disassemble | 4.45 | 53.75 | 17.42 | never | — | 20 | no | null |
| 13 | objdump-disassemble | 4.70 | 58.50 | 18.79 | never | — | 20 | no | null |
| 14 | readelf-header | 2.54 | 39.47 | 16.05 | never | — | 20 | no | null |
| 15 | readelf-header | 2.47 | 36.99 | 16.95 | never | — | 20 | no | null |
| 16 | sed-substitute-file | 14.36 | 135.31 | 79.87 | never | — | 20 | no | null |
| 17 | sed-substitute-file | 13.57 | 117.57 | 73.35 | never | — | 20 | no | null |
| 18 | zlib-compile-adler32 | 99.79 | 351.74 | 78.37 | 12 | 13 | 20 | yes | 12 |
| 19 | zlib-compile-deflate | 611.47 | 819.07 | 83.07 | 1 | 2 | 5 | yes | 1 |

The n* formula agrees with the artifact's recorded `break_even_repeats` in **20 of 20** rows.

## 3. The rule

Notation, all in nanoseconds, per invocation of one cache identity:

* `D` — measured native runtime of this identity (the cache's `direct_ns` sample; none → refuse).
* `Ĉ = 95.9286 + 1.1186 D` ms from B2; if a measured cold sample exists, `max(fit, sample)`.
* `Ĥ = 38.1779 + 0.0478 D` ms from B2, floored at 6 ms; if a measured hit sample exists,
  `max(fit, floor, sample)`.
* `p̂ = (hits + 0.5) / (hits + deopts + 1)` — a Jeffreys prior of 0.5. With no reuse history this
  is 0.5, never 1. The rate falls as invalidations accumulate.
* `o = hits + skips + deopts` — invocations of this identity the cache has recorded.
* `W = Ĉ − D` — **the cost of being wrong**: the trace premium paid for nothing when the next use
  never comes.

The rule decides to pay for a trace only when one more use repays it with a margin:

```
ADMIT iff  G1 ∧ G2 ∧ G3 ∧ G4 ∧ G5

G1  a direct-cost sample exists
G2  Ĥ < D                                  a hit must be cheaper than the native run
G3  o ≥ 1                                  this identity has been observed to repeat
G4  D ∈ [1.235, 1222.94] ms, or a measured cold sample exists
G5  p̂ · (D − Ĥ)  ≥  (1 + λ) · W            λ = 0.25
```

G5 is an expected-cost comparison. A refused invocation pays `D`. An admitted one pays `Ĉ` now and
`Ĥ` on the next reuse, so the expected gain is `p̂ (D − Ĥ)`; the loss if the reuse never comes is
`W`. The margin `λ` requires the expected gain to exceed that loss by 25 %. Equivalently, the rule
requires `r* = W / (p̂ (D − Ĥ))` future reuses and admits only when `r*` is at most
`1 / (1 + λ) = 0.8`, i.e. when **one reuse is enough**.

Reasons for each choice:

* **One-reuse horizon, not a guessed session length.** The future is unknown. Assuming `k` further
  uses would admit every workload whose past repeats reach `k` — which, as §5 shows, is how a
  refused marginal win turns into a late admission that is worse than never admitting. Assuming
  exactly one more use is the most conservative useful horizon and is falsifiable: if the reuse
  does not arrive, the loss is bounded by `W`.
* **The margin is the cost of being wrong.** With `λ = 0`, break-even alone is admitted. §6 shows
  a bare break-even case is refused.
* **`p̂` never starts at 1.** A new identity is treated as a coin flip, not as a certain hit.
* **The B2 fit may be extrapolated by 2× its measured native range.** The strict measured maximum
  (611.47 ms) refused a 620 ms command at first; that boundary is the largest sampled row, not an
  uncertainty edge. Beyond 1,222.94 ms a measured cold sample is required.

### Conditions where the rule refuses because the estimate is too uncertain

| condition | gate | what the rule would need |
| --- | --- | --- |
| no direct-cost sample for this identity | G1 | one direct measurement |
| the predicted hit is not cheaper than the native run | G2 | a measured hit sample below `D` |
| the identity has never been invoked twice | G3 | one observed repetition |
| native runtime far outside the fitted range and no cold sample | G4 | a measured cold sample |
| one reuse does not repay the premium with the margin | G5 | a higher reuse rate or a cheaper hit |

## 4. Implementation behind an opt-in flag

| file | change |
| --- | --- |
| `crates/tracejit-core/src/admission_adaptive.rs` | new: the pure rule, its constants and 12 unit tests |
| `crates/tracejit-core/src/lib.rs` | `Admission::Adaptive`; the decision point calls the rule where `auto` calls its threshold; the traced invocation's measured wall cost is stored as the cold sample |
| `crates/tracejit-cache/src/lib.rs` | `record_cold_cost`: fills the `cold_ns` column the rule uses |
| `crates/tracejit-cli/src/main.rs` | `--admission adaptive` (opt-in; default remains `never`) |
| `crates/tracejit-cli/tests/adaptive_admission.rs` | default unchanged, cheap command refused natively, expensive command admitted then reused with identical bytes |

**Why an admission decision cannot change output.** The rule runs after lookup and before the
existing direct or traced path, exactly where `auto` runs today. It returns one bit plus a reason
string. It cannot promote a record, skip a guard, change a classification, or edit a report field
other than the pre-trace `Skipped` reason. Both branches it selects already existed: `run_direct`
(ordinary execution) and `execute_and_store` (the unchanged trace path). The only new stored value
is a cost sample (`cold_ns`), which is not part of any cache key.

## 5. Offline test against every committed workload row

`python3 research/tj-admit-001/evaluate_rule.py` simulates each row as the corpus recorded it: the
identity is invoked `reps` times on an unchanged input. Invocation 1 has no history, runs directly
and records the cost sample. From invocation 2 the rule decides. A refused invocation pays the
row's measured `D`; an admitted one pays the row's measured `C`, and every later invocation is a
hit at the measured `H`. The **decision inputs** are the B2 fit (the rule cannot know `C` and `H`
before it traces); the **costs charged** are the measured rows. The comparison is always-admitting,
`C + (reps − 1) H`.

| # | workload | first decision | admits at | policy ms | always ms | saving vs always |
| ---: | --- | --- | ---: | ---: | ---: | ---: |
| 0 | c-numeric-integration | SKIP G5 | — | 1724.42 | 429.93 | **−1294.49** |
| 1 | c-numeric-integration | SKIP G5 | — | 1779.72 | 437.38 | **−1342.34** |
| 2 | cut-columns | SKIP G2 | — | 71.61 | 507.62 | +436.01 |
| 3 | cut-columns | SKIP G2 | — | 66.12 | 444.04 | +377.92 |
| 4 | gcc-cc-heavy-tu | TRACE | 2 | 1675.46 | 1151.70 | −523.77 |
| 5 | gcc-cpp-preprocess | SKIP G2 | — | 329.23 | 1505.50 | +1176.27 |
| 6 | gcc-fanalyzer | SKIP G2 | — | 133.58 | 491.66 | +358.08 |
| 7 | gcc-noopt-compile | SKIP G5 | — | 732.81 | 1004.31 | +271.51 |
| 8 | gcc-syntax-only | SKIP G2 | — | 586.37 | 1654.13 | +1067.77 |
| 9 | gzip-6-stdout | SKIP G2 | — | 72.90 | 187.76 | +114.85 |
| 10 | gzip-6-stdout | SKIP G2 | — | 66.16 | 165.14 | +98.98 |
| 11 | gzip-6-stdout | SKIP G2 | — | 61.86 | 160.86 | +99.00 |
| 12 | objdump-disassemble | SKIP G2 | — | 88.92 | 384.70 | +295.78 |
| 13 | objdump-disassemble | SKIP G2 | — | 94.03 | 415.44 | +321.42 |
| 14 | readelf-header | SKIP G2 | — | 50.71 | 344.46 | +293.75 |
| 15 | readelf-header | SKIP G2 | — | 49.35 | 358.95 | +309.59 |
| 16 | sed-substitute-file | SKIP G2 | — | 287.20 | 1652.93 | +1365.72 |
| 17 | sed-substitute-file | SKIP G2 | — | 271.41 | 1511.24 | +1239.82 |
| 18 | zlib-compile-adler32 | SKIP G5 | — | 1995.81 | 1840.82 | **−154.99** |
| 19 | zlib-compile-deflate | TRACE | 2 | 1679.76 | 1151.36 | −528.39 |

Totals over the 20 rows: rule **11,817.44 ms**, always **15,799.92 ms**, direct/never
**14,570.10 ms**. Net saving against always-admitting **+3,982.49 ms**; against never-admitting
**+2,752.66 ms**.

What this says, including the bad parts:

* **All 14 losses and the 128-repeat gcc row are refused.** Rows 2, 3, 5–17 are refused mostly at
  G2 because the B2 hit is dearer than the run; row 7 is refused at G5 because one reuse gains
  1.15 ms against a 292 ms premium. Those 15 refused rows contribute +7,826.47 ms of the total;
  the five admitted rows contribute −3,843.98 ms.
* **Two clear wins are refused and cost 2,637 ms.** Rows 0 and 1 have a measured cold premium of
  only 39 ms, but the B2 fit predicts 137 ms for their native runtime, so G5 refuses them. The fit
  is not wrong by much in R² terms and is still decisively wrong for these rows. This is kept, not
  tuned away: it is the measured price of a global fit.
* **Two admitted wins still lose against always** (−523.77 and −528.39 ms) because the policy must
  measure `D` once natively before it can decide. Any online policy that measures first pays that
  run; only an oracle avoids it.
* **One marginal win is refused** (−154.99 ms, row 18: the row needs 12 repeats and pays back in
  the 20 recorded, but one reuse does not repay the 252 ms predicted premium). A rejected variant
  with the horizon "observed repeats" is measured in the same script: it admits rows 0 and 1 at
  invocation 3 (recovering 1,287.05 ms), row 18 at invocation 6 (−47.90 ms), and **row 7 at
  invocation 10, the last one, where no reuse can follow: 1,024.98 ms, which is 292.18 ms worse
  than never admitting it at all and 107.09 ms worse than always**. The retained rule bounds every
  admit by one reuse; the variant trades that bound for a better total (+1,043 ms on this corpus)
  and fails exactly the case the bound exists for.
* The rule is better than *both* baselines on this corpus: it refuses what loses and still admits
  the two 600 ms workloads where one reuse repays the premium.

## 6. Unit and integration tests

* `cargo test -p tracejit-core admission_adaptive` — 12 passed. Pinned: no sample → G1; hit not
  cheaper → G2; no repeat → G3; extrapolation → G4; the B2 gcc row refused at G5; a 610 ms clear
  win admitted with `p = 0.5`; observed deopts can refuse an admitted win; a measured expensive
  hit refused; **a bare break-even refused** (the margin is load-bearing); the 2× fit tolerance;
  the Jeffreys prior.
* `cargo test -p tracejit-cli --test adaptive_admission` — 3 passed. Default unchanged
  (`Skipped`); a cheap command refused at G1/G2 and still executed; an 800 ms allocation-free C
  program admitted at invocation 2, reused at 3, with stdout and exit status identical to native.
* `cargo clippy --workspace --all-targets --all-features -- -D warnings` exit 0; `cargo fmt --all
  -- --check` clean; `cargo build --release --workspace` exit 0.

## 7. End-to-end measurement on this host

`python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3` — exit 0. Four workloads, five
invocations per arm, three rounds, **a fresh cache and a fresh workspace per arm**. Outputs are
removed before each invocation. Arms: native (no tracejit), `always`, `adaptive`. Host: the same
2-vCPU VM, kernel 7.0.0-38. Binary sha256 `f05719193bf031f296e31a503cd38b1d80e0707be9866c6b28c8617fe42a2b58`.

| workload | native median ms | always median ms | adaptive median ms | adaptive − always | adaptive decisions (round 0) |
| --- | ---: | ---: | ---: | ---: | --- |
| `tiny-true` (`/bin/true`) | 2.10 | 33.18 | 30.46 | **+2.72** | 5 × SKIP (G1, then G2) |
| `small-gzip` (300 KB, `-9`) | 18.74 | 40.01 | 53.08 | **−13.07** | 5 × SKIP (G1, then G2) |
| `mid-gzip` (30 MB, `-6`) | 702.54 | 254.22 | 749.45 | **−495.23** | 5 × SKIP (G1, then G5) |
| `cpu-spin` (800 M iterations) | 2865.02 | 634.53 | 1358.73 | **−724.20** | SKIP G1, MISS, HIT, HIT, HIT |

Per-round totals, so the spread is visible (this VM is shared; medians of three are reported):

| workload | always totals | adaptive totals |
| --- | --- | --- |
| tiny-true | 36.31, 30.72, 33.18 | 30.46, 28.79, 31.32 |
| small-gzip | 35.65, 40.65, 40.01 | 433.20, 53.08, 47.44 |
| mid-gzip | 254.17, 254.22, 869.12 | 749.45, 722.39, 957.44 |
| cpu-spin | 683.84, 630.91, 634.53 | 1358.73, 1129.46, 1620.81 |

### 7.1 Does it flip a net loss? No, on this host

`tiny-true` and `small-gzip` are losses today against native (33.18 vs 2.10; 40.01 vs 18.74). The
rule refuses both. But:

* Neither refusal turns the workload into a win, because **tracejit's own startup is about 5–7 ms
  per invocation on this host** and is paid under every policy. Wrapping a 0.4 ms or a 4 ms
  command cannot win; admission only removes the trace and hit cost.
* `small-gzip` becomes **13.07 ms worse than always**, because on this host a hit costs 1–3 ms, so
  always-admitting was already cheaper than five wrapped direct runs. The rule refused a
  profitable workload. That is a measured loss caused by a wrong cost estimate, reported as such.
* `mid-gzip` is a clear win for always (254 vs 703) that the rule refuses, at a cost of 495 ms.
* `cpu-spin` is admitted at invocation 2, so it saves 1,506 ms against native (2865 → 1359) but
  724 ms less than always, which traces at invocation 1.

The cause is not the formula; it is the **transfer of the B2 fit to another host**. The fit says a
hit costs 38–80 ms. This host's measured hits are 1–10 ms, and the fit says a 4 ms command's
premium is 97 ms where the measured premium is about 25 ms. The fit is host A's; using it here is
systematically pessimistic, so G2 refuses small filters that would win and G5 refuses 150 ms
commands that pay back in one reuse.

Verdict: **the rule stops the losses the recorded workload contains (offline, §5) and does not
transfer to a host whose hit cost is an order of magnitude lower (e2e, §7).** It is safe and
conservative, not profitable here. The next step is a host-local fit (§10).

### 7.2 What would be needed to make it pay on this host

A local calibration of `Ĉ` and `Ĥ`, measured once on the target host, or a cold/hit sample from
the first trace. Both are cheap and neither changes the formula: the rule already prefers measured
samples (`max(fit, sample)`), it just has none before it first traces. A bootstrap that traces once
to buy the sample is exactly the premium the rule exists to avoid, so it must be an explicit
owner decision, not a silent fallback.

### 7.3 Correctness

The harness aborts if any adaptive or always invocation differs from native in stdout bytes, exit
status, or output files. 4 workloads × 5 invocations × 3 rounds = 60 invocations per arm, 180 in
total; the gate passed on every adaptive and always invocation, and both arms of every workload
produced identical stdout hashes. There is no correctness difference between the policies in this
measurement.

## 8. What the rule cannot see

1. **A workload whose reuse pattern is unknown at admission time.** With no recorded direct sample
   and no recorded invocation, G1/G3 refuse: the first invocation always runs natively, and a
   command used only once is never traced. This is the intended answer: the rule does not guess.
   The cost is a missed opportunity on a genuinely repeated command, not a wrong result.
2. **The end of the session.** The horizon is one reuse. If the admitted invocation is the last
   one, the premium `W` is lost. The rule cannot distinguish that case from a session that
   continues; `λ` only bounds how much the gain must exceed the loss.
3. **The host's true hit cost before the first trace.** The pre-trace estimate is a fit measured on
   another machine. §7 measures the consequence: small filters are refused on a host with 1–3 ms
   hits.
4. **Dependency bytes.** B2 §4 (B5) shows guard cost grows with dependency bytes, not with `D`; a
   compiler hit costs 50–80 ms while the fit predicts 42 ms. The rule therefore cannot price a
   compiler hit and refuses the gcc rows it cannot justify.
5. **The wrapper floor.** Tracejit's own startup, identity and cache-open cost (about 5–7 ms per
   invocation here) is paid whether or not the cache is used. Admission cannot remove it, and any
   command cheaper than it loses when wrapped.
6. **Cache state beyond this identity.** Eviction (8 candidates), cwd splits, cache growth and
   page-cache pressure are not in the decision. A refused trace also means no record, so a later
   burst of uses cannot be served without a new decision.

## 9. Reproduction

```bash
python3 research/tj-admit-001/reproduce_b2.py     # B2, exit 0 and "B2 REPRODUCES"
python3 research/tj-admit-001/evaluate_rule.py    # per-row offline table
cargo test -p tracejit-core admission_adaptive
cargo test -p tracejit-cli --test adaptive_admission
cargo build --release --workspace
python3 research/tj-admit-001/e2e_admission.py --reps 5 --rounds 3
```

Evidence: `research/tj-admit-001/evidence/reproduction.json`,
`research/tj-admit-001/evidence/offline_eval.json`, `research/tj-admit-001/evidence/e2e.json`.

## 10. Open items for the owner

1. **TJ-RESTORE-001 / TJ-RESTORE-002 are not in the repository.** Their finding is represented
   here by `research/tj-exp-002-live-session.md` (restore 95.5 % of the hit). If the two records
   exist outside this repository, they should be added and this section corrected.
2. **Host-local calibration.** The rule needs a measured `Ĉ`/`Ĥ` for the host it runs on. That is a
   measurement campaign, not a rule change, and it is the only path to admitting wins on this
   host.
3. **Whether `adaptive` may ever bootstrap a trace** to obtain the first hit sample. That trades a
   bounded premium for information; it is an economic policy decision.
4. **Default behaviour.** `adaptive` is opt-in and the default remains `never`. Making it the
   default requires the calibration above and a decision about the wrapper floor for very short
   commands.

## 11. Negative results preserved

* Two clear wins (c-numeric, rows 0 and 1) are refused by the rule and cost 2,637 ms against
  always. Kept; not tuned away.
* One marginal win (row 18, adler32) is refused and costs 155 ms.
* The late-admission variant (horizon = observed repeats) is measured, not argued: it loses
  292.18 ms against never admitting on row 7 (admitted on the last invocation) and 107.09 ms
  against always on row 18, although it recovers rows 0 and 1. The one-reuse horizon is kept for
  the bound, not for the total.
* The strict fit-range gate refused a 620 ms command (1.4 % above the largest sampled row) before
  the 2× tolerance was stated.
* The first e2e harness run did not set `TRACEJIT_CACHE_DIR`, so arms shared the caller's default
  cache and "first" invocations were old hits. That run is invalid and is not reported; the harness
  now sets a per-arm cache and the reported run above is the corrected one.
