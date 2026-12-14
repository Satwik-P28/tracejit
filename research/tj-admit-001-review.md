# TJ-ADMIT-001 — independent review

| field | value |
| --- | --- |
| repository | `Satwik-P28/tracejit` |
| PR | #92, draft, branch `feature/tj-admit-001-adaptive-admission` |
| reviewed head | `0ceaeca` (single commit on `ed18578`) |
| base | `ed18578` |
| record under review | `research/tj-admit-001/REPORT.md`, scripts and `evidence/` beside it |
| reviewer scope | read only. No edit to the PR branch, no push to it, no merge, no change to `main` |
| review date | 2026-12-14 |

The review says what I checked, what failed, and what only the owner can decide. Findings are numbered
B1, B2, … and each is marked **blocking** or **non-blocking**.

## 0. What I ran

The PR head was checked out into a separate worktree (`git worktree add .review-pr92 0ceaeca`).
No file of the PR branch was modified. Both Python scripts were re-run and both wrote their evidence
file back byte-identically (`git status --porcelain` empty afterwards), so the committed JSON is
exactly what the committed scripts produce.

| command | result |
| --- | --- |
| `python3 research/tj-admit-001/reproduce_b2.py` | exit 0, "B2 REPRODUCES"; `evidence/reproduction.json` unchanged |
| `python3 research/tj-admit-001/evaluate_rule.py` | exit 0; `evidence/offline_eval.json` unchanged; totals and every row match REPORT §5 |
| `sha256sum benchmarks/results/phaseaa/results.json` | `9fa3e85f68b4acce5a95b9d780384e584ff0dced01da2c4c63b741087a4b2773`, the digest the script requires |
| `cargo test -p tracejit-core admission_adaptive` | 12 passed, 0 failed (toolchain installed by me in this review) |
| `cargo test -p tracejit-cli --test adaptive_admission` | 3 passed, 0 failed |
| `git rev-list --all --count` | 707 |
| `git ls-tree -r 0ceaeca \| grep -i tj-restore` | no match |
| `git ls-tree -r 0ceaeca \| grep tj-exp-002` | no match |

I did **not** re-run `e2e_admission.py`: it needs a release build whose binary sha256 would differ from
the recorded one, so the re-run would not check the recorded run. I checked the committed
`evidence/e2e.json` against every number in REPORT §7 instead. I did not run `cargo fmt`/clippy; those
two claims are unverified by me.

## 1. Do the report's numbers come from the committed artifacts?

Yes for everything that matters, with the exceptions in B6, B8, B9, B11 and B13.

* The two least-squares fits, R² 0.871 and 0.097, 14 of 20 net losses, 6 of 20 rows with `H < D`,
  `n*` agreeing with the artifact's `break_even_repeats` in 20 of 20 rows, and the gcc row's 128 are
  all recomputed from `benchmarks/results/phaseaa/results.json` and reproduce exactly.
* `assessment == "loss"` in the artifact is exactly the set of rows whose `break_even_repeats` is
  `null` (rows 2, 3, 5, 6, 8–17). The report's "14 net losses" is that set, not a hand count.
* §5's per-row table, its three totals (11,817.44 / 15,799.92 / 14,570.10 ms) and both differences
  (+3,982.49 against always, +2,752.66 against never) match `offline_eval.json` to the last digit.
* §7's medians, per-round totals, decisions and the binary sha256 (`f0571919…2b58`) match
  `evidence/e2e.json`. The host fields match (Linux x86_64, kernel `7.0.0-38-generic`, 2 CPUs).
* Degraded: §5's "1.15 ms against a 292 ms premium" (row 7) and "the 252 ms predicted premium"
  (row 18) are measured quantities, not the rule's inputs (B8). §5's "five admitted rows" is a
  mislabel (B9). PROJECT_STATE carries two numbers the evidence does not support (B11).
* Not available at the PR head: the 95.5 % restore share (B6). The claim that an earlier e2e run was
  invalid because it did not set `TRACEJIT_CACHE_DIR` (REPORT §11) is a narrative about a run that is
  not committed; it is disclosed and cannot be checked either way. The same holds for §11's "the
  strict gate refused a 620 ms command before the tolerance was stated".

## 2. Break-even, re-derived by hand

`n* = max(1, ceil((C − D) / (D − H)))`, repeats **after** the cold traced run, from
`benchmarks/realworld_v2/runner.py:989-994`.

| row | workload | D ms | C ms | H ms | (C−D)/(D−H) | n* repeats | N* total invocations |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 7 | gcc-noopt-compile | 73.28 | 365.46 | 70.98 | 292.18 / 2.30 = 127.03 | **128** | 129 |
| 18 | zlib-compile-adler32 | 99.79 | 351.74 | 78.37 | 251.95 / 21.42 = 11.76 | **12** | 13 |
| 0 | c-numeric-integration | 344.88 | 384.15 | 11.44 | 39.27 / 333.44 = 0.118 | **1** | 2 |
| 2 | cut-columns | 3.58 | 49.47 | 24.11 | `H > D` → no repeat repays | **never** | — |

All four agree with `reproduction.json` and with the artifact.

**Is the definition stated consistently?** Inside the PR record, yes, and it is the only place in the
repository that states both units: §2 gives `n*` and `N* = n* + 1` side by side and says in words that
"B2's 128 is the repeat count, so the row needs 129 invocations". B2's own formula line agrees
(`ceil((C−D)/(D−H))`, `research/b2-e2e-cost-model.md`, commit `ecdf99d`).

**Does anything count total invocations instead?** Yes, three things, none of them in the PR, and the
report does not reconcile with them:

* `benchmarks/realworld_v2/runner.py` `time_workload` builds `session["2"…"50"]` as
  `direct_ns = repeats × direct`, `traced_ns = cold + (repeats−1) × hit` — those keys are total
  invocations, and they are called `repeats` in the same function that emits `break_even_repeats` as
  repeats-after-cold. One word, two meanings, one file.
* `benchmarks/phase_ae/competitive_matrix.py:490` defines `break_even` as
  `max(2, ceil((C−H)/(D−H)))` and its docstring says "integer **invocations**". That is `n* + 1`.
  For the gcc row it returns 129, not 128.
* `docs/COMPETITIVE_EVIDENCE_AUDIT.md:92` and PROJECT_STATE (§ Phase AE) quote that convention as the
  project's break-even, so the project's published "break-even 2" and this record's "n* = 1" are
  different units for the same measurement.

B2's own prose also mixes them: "A 32-TU build gives each identity 30 observations… so that row never
repays" compares `n* = 128` repeats with 30 observations. The conclusion ("never repays") holds either
way, but the units do not.

## 3. Attacking the rule

The rule as implemented (`crates/tracejit-core/src/admission_adaptive.rs`, mirrored by
`admission_rule.py`) is:

```
Ĉ = max(95.9286 + 1.1186 D, measured cold)        Ĥ = max(38.1779 + 0.0478 D, 6 ms, measured hit)
p̂ = (hits + 0.5) / (hits + deopts + 1)             o = hits + skips + deopts
ADMIT iff G1..G5, with G5: p̂ (D − Ĥ) ≥ 1.25 (Ĉ − D)
```

### B2 — the stated remedy cannot work. **Blocking.**

REPORT §7.2 says the missing piece is "a local calibration of `Ĉ` and `Ĥ` … Both are cheap and neither
changes the formula: the rule already prefers measured samples (`max(fit, sample)`), it just has none
before it first traces."

`max()` does not prefer a measured sample. It keeps whichever estimate is **larger**, and on this host
the fit is larger for both quantities (fit hit 38–80 ms, measured 1–3 ms; fit premium 97 ms, measured
about 25 ms). A sample can therefore only ever make the rule more pessimistic. Measured with the
committed Python rule:

| inputs | first native runtime `D` the rule will admit |
| --- | --- |
| no measured hit | 424.0 ms |
| measured hit 1 ms | 424.0 ms |
| measured hit 5 ms | 424.0 ms |
| measured hit 1 ms **and** measured cold `D + 20 ms` | 424.0 ms |

424.0 ms is the algebraic threshold of the fit + prior + margin: `0.5 (D − Ĥ) = 1.25 (Ĉ − D)` with
`Ĥ = 38.18 + 0.0478D`. It does not move with any measurement of this host. The e2e's own worst case is
the same effect: at `D = 140 ms` with a measured cold of 150 ms and a measured hit of 2 ms, G5 still
refuses with `cold_ms 252.53` (the fit), gain 71.35 ms against a requirement of 140.67 ms.

So the report's next step is wrong as written. **Calibrating the constants** (a new `a`, `b` per host)
would work and is a formula change; **supplying samples** cannot. The record must say which, because
the owner's decision 2 depends on it.

### B3 — G2 is an unconditional 38 ms floor built on a regression that does not predict `H`. **Blocking.**

`Ĥ = 38.1779 + 0.0478 D` before any comparison, and `max()` keeps it, so G2 refuses every identity with
`D < 38.18 ms` on any host, forever, even after a measured hit of 1 ms (demonstrated above:
`/bin/true`, `D = 0.41 ms` → `hit_ms 38.20`, G2).

The fit does not predict `H` even inside its own corpus. R² is 0.097: the model explains 9.7 % of the
variance of `H`. For its own small rows the intercept is 2.0–2.9× too high:

| row | D ms | measured H ms | fitted Ĥ ms | over-estimate |
| ---: | ---: | ---: | ---: | ---: |
| 10 | 6.62 | 13.14 | 38.49 | 2.93× |
| 11 | 6.19 | 13.41 | 38.47 | 2.87× |
| 14 | 2.54 | 16.05 | 38.30 | 2.39× |
| 9 | 7.29 | 17.12 | 38.53 | 2.25× |

REPORT §3's table says G2's remedy is "a measured hit sample below `D`". That is false under the
implemented rule: no measured sample below `D` can satisfy G2 while the fit is 38 ms. The same table
row is what justifies refusing small filters, so the record's own explanation of its refusals is
wrong for this gate.

G2 can also pass on a false premise in the other direction (true `H` above the fit): rows 4 and 19 are
admitted with 51.5 ms and 53.6 ms of slack over the requirement when the corpus's true `H` is
substituted, so the error is absorbed here — but only because `Ĉ − D` is large at `D ≈ 610 ms`. No gate
tests a lower bound on `H`; at a large `D` with a dependency-heavy hit (B2 §4: guards grow with
dependency bytes, not `D`; the record's §8.4 admits "a compiler hit costs 50–80 ms while the fit
predicts 42 ms") the rule would admit an identity whose true hit is dearer than the fit says.

### B4 — two of the rule's controls can never fire. **Non-blocking.**

* `HIT_COST_FLOOR_NS = 6 ms` never binds: the fit intercept (38.18 ms) is always above it.
* G4's lower bound `1.235 ms` never binds: G2 already requires `D > 38.18 ms`.

So §3's "floored at 6 ms" and the downward "2×" are inert. The 6 ms floor also contradicts three
measurements in this repository (corpus rows 11–24 ms, exp-002 5–30 ms, this host 1–3 ms) and
PROJECT_STATE's "~11 ms hit". Two constants should be removed or documented as dormant; a reader
currently takes them for active constraints.

### B5 — the 2× tolerance is a fudge, but a bounded one. **Non-blocking.**

No row above 611.47 ms was measured, so the band 611.47–1,222.94 ms is admitted on extrapolation
alone, and REPORT §11 states the tolerance was added because the strict bound refused a 620 ms command
"1.4 % above the largest sampled row". That is the definition of tuning to a case. The exposure is
small: at the top of the measured range the fit under-predicts `C` by 3.6 % (row 4) and 5.3 % (row 19),
the premium grows only at 0.1186 per ms of `D`, and a wrong admit loses at most one premium. The
tolerance is acceptable **only** as a labelled guess; today a unit test
(`the_fit_tolerance_covers_twice_the_measured_range`) pins a 620 ms admit that no measurement supports.
Recommendation: measure two or three points between 611 and 1,223 ms, or drop the doubling.

### B6 — the 95.5 % figure is not reachable from the PR. **Blocking.** (detail in §5 below)

### B7 — the offline evaluation assumes a perfect hit rate after admission. **Non-blocking.**

`evaluate_rule.py` sets `traced = True` forever, so every invocation after the admitted one is charged
`H`, never `C`. §5's `+3,982.49 ms` is therefore conditional on the admitted trace being reused every
time — the assumption `p̂` exists to hedge. A deopt cycle (admit → hit → invalidate → admit) pays the
premium repeatedly; the report's "a wrong admit loses at most `C − D`" is a per-decision bound, not a
per-session one. §5 does not state this.

### B8 — `p̂` from one sample is a prior, not evidence, and one event flips the decision. **Non-blocking.**

The smoothing is Jeffreys (α = 0.5), not Laplace; the formula is right and the name in some discussion
is not. `hits = deopts = 0` gives exactly 0.5, so the first admission is a coin flip written as an
expectation. One event moves it hard: `p̂` 0.5 → 0.75 after one hit, 0.5 → 0.25 after one deopt. For
row 4 (`D = 610.11`), gain 271.38 ms against a requirement of 210.36 ms, a single deopt takes the gain
to 135.7 ms and refuses the identity. `skips` counts toward G3's `o` but not toward the denominator, so
a long record of refusals does not lower `p̂` at all. G3 itself is satisfied by the first skip — it
tests "invoked twice", not "reuses". The rule may therefore admit an identity seen exactly twice and
never again, and lose `C − D`; §8.2 discloses this, but §3's "one reuse is enough" reads as though the
rule had evidence for the reuse.

### B9 — the stored "direct" sample is not always a native run. **Non-blocking.**

`record_admission` is called with `record.baseline_runtime_ns` (the **traced** child's runtime) on the
cold path and `candidate.baseline_runtime_ns` on the hit path, blended 3:1 into the column called
`direct_ns`. So `D` is a blend that includes traced runtimes, not "the measured native runtime of this
identity" as §3 states. `record_cold_cost` is a bare `UPDATE`; if no admission row exists it changes
0 rows and reports success. Neither behaviour is tested.

### B10 — a refused run can abort after the child ran. **Non-blocking.**

A refusal returns `run_direct(prepared, Some(&cache), Some(lookup_key), …)`, which calls
`record_admission(...)?`. A cache write failure therefore turns a completed native run into an error
report (the child's outputs are already on disk, so no output is dropped). `admission = never` opens no
cache at all, by design; `adaptive` does, so a corrupt or read-only cache can abort a run that `never`
would complete. Not tested, and not stated in the record.

## 4. The end-to-end test

Facts I could verify from `evidence/e2e.json` and the harness: 4 workloads × 5 invocations × 3 rounds
× 3 arms = 180 invocations; one cache directory per (workload, round, arm); a fresh workspace directory
per arm with only the inputs copied; every decision string and reason matches REPORT §7's table; the
recorded binary sha256 matches §7.

### B1 — the correctness gate does not check output files or stderr, and the record says it does. **Blocking.**

* All four workloads declare `outputs: []` (no file outputs: `/bin/true`, two `gzip -c` to stdout, one
  spin program writing 17 bytes to stdout). The arm-level comparison `native["outputs"] != arm["outputs"]`
  is therefore `{} != {}` for every arm and round.
* `invoke()` returns `decision, reason, stdout_sha256, stdout_bytes, wall_ms, exit_code` — there is no
  stderr hash, and no comparison of stderr anywhere in `main()`.
* The harness docstring promises "stdout bytes, stderr bytes, exit status and workspace output files";
  `correctness_gate` in the evidence says "stdout, exit status and outputs equal to native"; REPORT §7.3
  says "byte-identical to native in stdout, exit status and output files"; PROJECT_STATE repeats it.

What was actually checked is stdout bytes and exit status, per invocation, for both arms. That is a
real check and it passed. The output-file clause is empty, and the workloads never exercise the restore
path — the very work that the record says is 95.5 % of a hit. A rule whose hit cost is restore cost was
measured on four workloads that restore nothing.

Can a refusal drop a needed output? By construction, no: a refusal calls the existing direct path, so
the child writes its own outputs. But this is an argument, not a measurement, and the PR does not test
it. Fix: add one workload with a file output (`gzip -9 -f -n` on a 16 MiB file is enough), compare the
restored file's bytes and mode, and compare stderr; or restate the claim as "stdout and exit status".

The two CLI tests are a weaker version of the same gap: `an_expensive_repeated_command_is_admitted_then_reused_with_identical_output`
compares `stdout_bytes` and `exit_code` only. No test anywhere in the PR compares a restored output file
byte for byte.

## 5. The restore records

**What is in the repository.** No path matching `tj-restore-001`, `tj-restore-002` or `*restore-00*`
exists in any commit:

* `git log --all --diff-filter=A -- '*tj-restore*' '*restore-001*' '*restore-002*'` → nothing.
* `git ls-tree -r 0ceaeca --name-only | grep -i restore` → only `docs/OUTPUT_RESTORE_SEMANTICS.md`,
  `docs/final/P0_RESTORE_DURABILITY.md`, `docs/research/formal/restore_crash.{tla,cfg}`,
  `benchmarks/realworld/repro/partial_restore.sh`, `scripts/phase_k4_restore_fault.sh`, one log.
* `git rev-list --all --count` is 707 today, not 706; that is immaterial and does not change the answer.

The author's negative result is correct. So is the substitute's identity: `research/tj-exp-002-live-session.md`
was added at `2315803` on branch `research/tj-exp-002-live-session`, whose base is also `ed18578`.
I verified the cited numbers against that commit: 39 hits over 3 repetitions, hit `runtime_ns` median
**27.24 ms** (min 24.39, max 31.27), `cas_restore_ns` median **26.01 ms** (min **23.27**, max **29.88**),
restore share median **0.9549**. REPORT §1's "(23.3–29.9 ms, 39 hits over 3 repetitions)" and "95.5 %"
are exact.

### B6 — but the file is not in the PR tree and not in `main`. **Blocking.**

`git ls-tree -r 0ceaeca | grep tj-exp-002` is empty, and `2315803` is not an ancestor of `0ceaeca`
(`git merge-base --is-ancestor` → no). Same for B2: `research/b2-e2e-cost-model.md` lives only on
`research/b2-e2e-cost-model` at `ecdf99d`, not on `main` and not on the PR branch. A reader of the PR
cannot open either file. B2 is at least released by `reproduce_b2.py` checking a recorded sha256; the
95.5 % number has no such release.

**Does the substitute support the claim?** Only the claim it is cited for, and that needs to be said:
it supports "restore dominates a hit" for a 16 MiB output on one host (27.24 ms hit, 26.01 ms restore).
It does **not** support the B2 hit intercept: its own hits are 5–30 ms, below the 38.18 ms the rule uses
as a floor. It explicitly does **not** support the trace premium — the same record says "`X2 − D` spans
−7.17 to +11.58 ms in three samples, so this session cannot resolve a trace premium", and `C − D` is
the quantity the whole rule turns on. It also cannot speak to a 1–3 ms hit host.

## 6. The four decisions the author asked for

### D1. Is the substitute record acceptable?

**My view: acceptable only after it is made reachable, and only for the one claim it supports.**
Right now the record is cited to a branch that is not merged, so the strongest supporting number in
§1 cannot be checked by a reviewer of the PR. Add `research/tj-exp-002-live-session.md` (or a
one-page extract with the 39-hit table) to this PR or to `main`, and add one sentence to §1 stating
that it supports the restore share and nothing about `C − D` or the 38 ms intercept. Until then the
PR asks a reader to trust a number they cannot open. That is the reason B6 is blocking, not the
substitute's content, which is honest and matches its source.

### D2. Must a host-local `C`/`H` measurement come before any merge?

**My view: a measurement is necessary but not sufficient, and as written it would not help.** B2 shows
that no measured `Ĉ`/`Ĥ` sample can move the decision while `max(fit, sample)` stands: the first
admissible native runtime is 424 ms with no sample, with a 1 ms sample and with a 5 ms sample. What
must come first is a decision about whether a measured value may **replace** the fit — that is the only
change that makes a 4 ms `gzip` or a 140 ms `gzip` admissible on this host. Only then does a local
measurement of `Ĉ`, `Ĥ` and the premium mean anything, and only then can §5 and §7 be re-run against
local constants. Merging as-is ships a rule that, on the author's own host, refuses everything below
424 ms including a 2.8× win; that is not unsafe (an admission cannot change output), but it is not a
usable admission rule, and the record's proposed remedy misdescribes it.

### D3. May `adaptive` ever spend one bootstrap trace to obtain the first hit sample?

**My view: no, not under the current rule.** A bootstrap trace would buy a hit sample that `max()`
cannot use (B2) and a cold sample that only lifts G4 above 1,222.94 ms. It would pay a premium for
information the rule discards. The question becomes meaningful only after a measured hit may replace
the fit; then a bootstrap trace is a real trade (one premium for `Ĥ` and `Ĉ` on this host) and should
be a separate, explicit mode with its own bound, never a silent fallback. The record already says it
must be an owner decision; I agree, and I would defer it until D2 is settled.

### D4. Is the 2× tolerance acceptable?

**My view: acceptable as a labelled guess, not as a tested behaviour.** It widens the admit region only
above 611.47 ms, no measurement exists there, and the worst case is one wasted premium, so it is not a
safety problem. But it was added to keep a 620 ms case admissible, a unit test now pins that admit, and
no measurement supports it — which is the pattern the repository's own rules forbid. Either measure two
or three points in (611, 1,223) ms and cite them, or remove the doubling and keep G4 strict. If it
stays, §3 must call it a guess with no evidence, not "a stated tolerance for an affine fit".

## 7. Findings that are only editorial

* **B11 — PROJECT_STATE contradicts the evidence (non-blocking).** It says "240 invocations"
  (4 × 5 × 3 × 3 = 180) and "measured hit cost (1–10 ms)", where REPORT §7.1 says 1–3 ms. Both ship
  with the PR. The 240 is simply wrong; 1–10 may be a mix of the two hits classes, but it is not the
  number in the record.
* **B12 — §5's "the five admitted rows contribute −3,843.98 ms" (non-blocking).** Only rows 4 and 19
  are admitted. The five rows with a negative saving are 0, 1, 4, 18, 19. The arithmetic
  (−3,843.98 = −1,294.49 − 1,342.34 − 523.77 − 154.99 − 528.39) is right; the noun is wrong.
* **B13 — §5 quotes measured quantities as predictions (non-blocking).** Row 7: the rule's inputs are
  `Ĉ 177.90`, premium 104.62, `Ĥ 41.68`, gain 15.80 against a requirement of 130.77 ms — not "1.15 ms
  against a 292 ms premium", which are the measured `H` and `C − D`. Row 18: predicted premium 107.76
  (requirement 134.70), not "the 252 ms predicted premium". Both decisions are unchanged (G5 refuses),
  but the text does not reproduce the rule it describes.
* **B14 — §0 calls two refused workloads "profitable" (non-blocking).** Only `mid-gzip` is profitable
  (always 254.22 vs native 702.54 ms). `small-gzip` is a loss against native (40.01 vs 18.74) that the
  refusal makes 13.07 ms worse than always; §7.1 says this correctly. §0 should match §7.1.
* **B15 — §7's table labels 5-invocation totals as "median ms" and inverts its sign column
  (non-blocking).** The values are the sum of five invocations, and the column headed "adaptive −
  always" contains `always − adaptive` (tiny-true +2.72 where adaptive is 2.72 ms faster; small-gzip
  −13.07 where adaptive is 13.07 ms slower). The values match `e2e.json`; the labels do not. §7.1 then
  mixes the two units ("0.4 ms or a 4 ms command" beside a 2.10 ms total).

## 8. Verdict for head `0ceaeca`

**CHANGES REQUIRED.**

**Merge clearance is not granted for `0ceaeca`.**

The research is honest where it is checkable: the cost model reproduces exactly, the negative results
are preserved, the two scripts rebuild their committed evidence byte for byte, the 12 unit tests and
3 CLI tests pass, and the author reports the end-to-end failure against their own rule rather than
hiding it. The blockers are all claim-level, and each has a small fix:

1. **B1** — test one file-output workload and compare its restored bytes and mode, and compare stderr;
   or narrow §7.3 and `correctness_gate` to stdout and exit status.
2. **B2** — replace §7.2's "the rule already prefers measured samples" with the truth: a sample cannot
   lower `Ĉ` or `Ĥ`; only a host-local *calibration of the constants* changes the decision. State the
   424 ms threshold the current rule imposes, so the owner sees that D2 and D3 are formula questions.
3. **B3** — correct §3's G2 row ("a measured hit sample below `D`" cannot pass G2), and say that G2 is
   an unconditional 38 ms floor taken from a regression with R² 0.097.
4. **B6** — add `research/tj-exp-002-live-session.md` (or an extract) to the PR or `main`, and say in §1
   exactly what it does and does not support.

B4, B5, B7–B15 should be corrected in the same revision; they are small and none changes a decision or
a measured total. After 1–4 are done I would re-review the new head as ACCEPT WITH CHANGES, with B5 (the
2× tolerance) as the one item I would still want the owner to decide rather than the author.

## 9. What I found, and what only the owner can decide

**What I found.** Every numerical claim that can be checked from the committed artifacts is correct and
reproducible: the two fits, 14 of 20 losses, the 128-repeat gcc row, all 20 break-evens, the offline
totals of +3,982.49 ms, and every end-to-end median, decision and binary hash. The four losses against
the rule's own corpus and the end-to-end failure are real and disclosed. What fails is (a) the
correctness claim, which never compared an output file or stderr and never exercised restore, (b) the
proposed remedy, which `max(fit, sample)` makes impossible, (c) the G2 explanation, which a 38 ms
unconditional floor contradicts, and (d) the reachability of the 95.5 % restore number, which lives on
an unmerged branch. The rule is safe (it cannot change output), and it is not usable on this host: it
refuses everything below a 424 ms native runtime whatever the host measures.

**What only the owner can decide.**

* Whether the record may cite a file that is not merged (D1), or whether that file must land first.
* Whether measured `C`/`H` may **replace** the B2 fit instead of being floored by it (D2) — a formula
  change, and the only path to a rule that pays on a host with 1–3 ms hits.
* Whether `adaptive` may ever pay one bootstrap trace for a first hit sample (D3), which is pointless
  under `max()` and a real trade only after D2.
* Whether the 2× extrapolation band stays (D4), and whether a research record may pin a behaviour with a unit test that no measurement supports.

---

# Second review — head `2fd7962`

| field | value |
| --- | --- |
| repository | `Satwik-P28/tracejit` |
| PR | #92, still draft, branch `feature/tj-admit-001-adaptive-admission` |
| reviewed head | `2fd7962` |
| base | `ed18578`; `main` is now `c0a24f7` (PR #91 merged) |
| record under review | `research/tj-admit-001/REPORT.md`, revision 2, with scripts and `evidence/` |
| reviewer scope | read only: no edit to the PR branch, no push to it, no merge, no change to `main` |
| method | detached worktree `.review-pr92b` at `2fd7962`. Three one-line mutations were applied to that copy, run, and reverted; `git status --porcelain` was empty after each |

This section answers the consultant's ruling: three findings block a merge, two are acceptable only if they
are handled honestly, and nothing from the first review may be weakened. Each item gets FIXED, PARTIAL or
OPEN. B9 and B10 keep their first-review numbers; the abandonment finding is new and is numbered B16.

## 10. What I ran at this head

| command | result |
| --- | --- |
| `cargo test -p tracejit-core admission_adaptive` | **15 passed**, 0 failed |
| `cargo test -p tracejit-cli --test adaptive_admission` | **4 passed**, 0 failed |
| mutation A: one extra byte on the restored stderr | test **failed** at `adaptive_admission.rs:302`, "invocation 2: stderr differs from direct execution"; reverted |
| mutation C: `restore_outputs` returns `Ok(())` before restoring | test **failed** at `adaptive_admission.rs:293`, "output file after the invocation: NotFound"; reverted |
| `python3 research/tj-admit-001/verify_restore_share.py` | exit 0; both arms recomputed (0.9499 off, 0.7842 on) |
| `sha256sum` of the shipped session copy | `b44e9875…fcdf0`, byte-identical to `main`'s `research/tj-restore-001/session.json` |
| `calibrate_host.py --rounds 5` (a third run, my build `326e3f52…`) | exit 0; §13 below |
| three live experiments (§12) | B10, the `direct_ns` blend, and one refused and reused run |

I did **not** re-run `e2e_admission.py`: the record's run used binary `a03b955e…`, and a rebuild cannot
reproduce that hash. I checked the committed `evidence/e2e.json` instead (§14). I did not run `cargo
fmt` or clippy; those two claims are not verified by me. The worktree was reverted after every mutation,
and no file of the PR branch was changed.

## 11. The correction the author made: **B6 is FIXED**

| claim in §1.2 | what is on `main` `c0a24f7` | verdict |
| --- | --- | --- |
| `research/tj-restore-001/README.md`, 28,453 bytes, blob `58693b6…` | 28,453 bytes, blob `58693b6114af3d5043b922916ca8fd98f1d2b9b0` | correct |
| `session.json`, 30,564 bytes, blob `60c1018…` | 30,564 bytes, blob `60c1018b153042e3bbfbc63249c762343b443eb9` | correct |
| `measure.py` blob `b9ee2d90…`, `workload.c` blob `1f78eeb8…` | present with those blobs | correct |
| "median per-hit restore share 95.5 %, 26.01 ms of a 27.24 ms median hit, over 39 hits" | README line 20: "the restore was 26.01 ms of a 27.24 ms median hit (95.5 %)", attributed to TJ-EXP-002's 39 hits | correct |
| "the median of the per-sample ratios, not the ratio of the two medians" | README line 216 says exactly that | correct |
| "`verify_restore_share.py` recomputes both arms" | exit 0, 0.9499 off and 0.7842 on, matching the README table | correct |

The record no longer cites a substitute. It states what the evidence supports and what it does not
("it does not give a hit intercept for a cost model"). **B6 is closed.** The branch does not contain the
cited file, because the file lives on `main` and the branch was cut before PR #91; that is correct for a
merge into `main`, and it means the branch alone cannot show the file.

## 12. The three findings the consultant ruled blocking

### B10 — a cache write failure still aborts a completed native run. **OPEN. Blocking.**

`run_direct` calls `cache.record_admission(…)?` after the child has exited. The `?` returns the error to
the caller, so the `RunReport` that carries the child's stdout, stderr and status is never built. Nothing
in this head changes that, and REPORT §11 and §12 both record it as open.

I reproduced it. A trigger on the `admission` table raises an error on every write (the parent process is
root, so file permissions cannot be used). The child is a shell script that prints a line, writes a marker
file and exits 0:

| run | policy | tracejit exit | child ran (marker file) | stderr |
| --- | --- | ---: | --- | --- |
| 1, builds the cache row | `adaptive` | 0 | yes | empty |
| 2, same cache and child | `adaptive` | **1** | **yes** | `tracejit: cache database failed: injected admission write failure` |
| 3, same cache and child | `never` | 0 | yes | empty |

The child succeeded in all three runs. Run 2 lost its result: no JSON report, no stdout, exit 1. Run 3
succeeds because `never` opens no cache. **A completed native execution must keep its result when the
bookkeeping fails**; it does not. No test pins the property. The fix is small: log or ignore the error on
the post-execution write and return the report.

### B9 — the "direct" estimate is still mostly traced runtimes. **OPEN. Blocking.**

`record_admission` keeps its 3:1 blend into the column called `direct_ns`, and the value it blends in is
`baseline_runtime_ns` — the **traced** child's runtime — on three of the four call sites: the cold path
(`store_outcome`), the bootstrap path (same), and the hit path, which passes
`candidate.baseline_runtime_ns`. Only `run_direct` passes a native measurement. So the rule's `D` is not
"the measured native runtime of this identity".

Measured on a 100 M-iteration spin program, one cache, three invocations:

| invocation | decision | runtime reported | stored `direct_ns` | stored `cold_ns` |
| --- | --- | ---: | ---: | ---: |
| 1 | Skipped (native) | 97.35 ms | 97,352,770 | 0 |
| 2 | Executed (budgeted bootstrap trace) | 115.25 ms | **101,826,756** = (3·97,352,770 + 115,248,717)/4 | 115,248,717 |
| 3 | Reused (hit 2.05 ms) | 2.05 ms | **105,182,246** = (3·101,826,756 + 115,248,717)/4 | 115,248,717 |

The arithmetic matches to the unit. After three invocations the stored "direct" cost is 105.18 ms, 8.0 %
above the only native run ever measured, and the single native sample carries weight 9/16. On a hit, the
traced baseline is blended in again. **Direct-runtime measurements must come only from native
executions.** The cold cost already has its own column, so the fix is to write `direct_ns` only from
`run_direct`; but it changes every identity's `D`, so it needs its own measurement before it lands.

### B16 — no abandonment and no bounded reconsideration after a bootstrap. **OPEN. Blocking.** (new number)

The first review raised this in §4 and §7.1 of the record without numbering it as a finding. The
consultant ruled on it and I agree: it blocks merge.

The admission rule is consulted only when no reusable record exists (`if measuring && !reusable`). Once a
record is stored, every later invocation takes the hit path and no policy runs. A bootstrap can therefore
measure an identity whose hit is not cheaper than its run or whose premium does not repay, and the record
is still served forever. `write-16m` is the case: it bootstraps at invocation 2, its hit is 35.61 ms
against a 43.99 ms run and a 29.56 ms premium, one reuse cannot repay that (4.19 ms of gain against a
36.95 ms requirement), and it ends **6.60 ms worse than always** end to end and 4.40 ms worse than never in
§5.1's offline table. My
run 3 above shows the same shape: after the trace, the third invocation was `Reused` with no decision
shown, whatever the measured costs say.

Nothing in the code counts hits since the bootstrap, reconsiders a stored record, or stops serving it.
`--elide-identical-restore` reduces such a hit (27.902 → 5.604 ms in the merged record) but `adaptive` may
not assume a flag the caller did not set. **A bootstrap must be followed by bounded reconsideration.**
Without it, one bad bootstrap is a permanent, undisclosed cost, and the record's own §5.1 says so.

## 13. The two findings that must be handled honestly

### B17 — the ceilings are uncertain estimates, but the record and the code still call them bounds. **PARTIAL.**

The record discloses the spread in §3.1 and §7.2, which is the honest part. It is not enough:

* `admission_adaptive.rs` still says the hit ceiling is "An upper bound, never a prediction" and that the
  ceilings "cannot extrapolate and … can only make the rule stricter". After a 69.5 % drop on re-measurement
  that sentence is not supportable, and the argument that a refused identity is merely over-reserved rests
  on it.
* A third run on this host (mine, `--rounds 5`) measured a **premium ceiling of 20.546 ms (−30.5 %)** and a
  **hit ceiling of 33.828 ms (−5.0 %)** against the committed constants. So a run can move them down by
  another third, and nothing in the record bounds the upward direction. They are estimates from two
  sessions, not bounds of the host.
* `HOST_HIT_MIN_NS` is 1.100 ms while the same runs measured 0.919 and 1.060 ms. The minimum is not a
  minimum of the measurements, and the record's "the constants are the larger of the runs" does not hold
  for it.
* `evidence/host_calibration.json` says `ceilings_note`: "The record compares three calibration runs and
  uses the largest ceilings of the three". Two runs are committed (`68a26360…`, `a03b955e…`), and the
  first attempt is described but not committed. The count is unbacked.

What would settle it: call them estimates, print the three (or more) measured values beside each constant,
and say that a fourth run could move them in either direction. No test asserts the spread, so the unit test
that pins the constants makes them look like facts.

### B18 — the three negative-premium rows do not reproduce. **PARTIAL.**

The rows are in the table and in §9, so they are not hidden. But "three negative-premium rows" describes
one session, not this host:

| run | binary | negative premiums | premium ceiling |
| --- | --- | ---: | ---: |
| committed calibration | `68a26360…` | **3** of 5 (`spin-90ms` −7.324, `spin-700ms` −7.398, `gzip` −5.049) | 29.560 ms |
| committed remeasure | `a03b955e…` | **0** of 5 (all positive: +3.033, +1.116, +8.190 …) | 9.020 ms |
| my third run | `326e3f52…` | **1** of 5 (`spin-90ms` −1.664) | 20.546 ms |

The author's own second run already shows none of the three, and the record does not say so: it presents
the negatives as the host's noise and the spread as a separate paragraph, which reads as if both were
stable facts. The per-row direct and cold medians move just as far (`write-16m` direct 43.995 → 32.357 →
16.966 ms; cold 73.555 → 41.377 → 35.381 ms), so the rows that set the constants are the rows that move
most.

The model handles a negative row correctly for the ceiling (it takes the largest premium, so a negative
row cannot lower it). It does not handle one at the identity level: a measured `cold_ns` below `direct_ns`
makes `W = C − D` negative, so G5 passes with no margin at all, and no test covers that case. Fix: say in
§3.1 that the remeasure measured no negative premium, and treat a negative measured premium as
"unmeasured" rather than as a free win.

## 14. Nothing from the first review is weakened

| first-review item | this head | evidence |
| --- | --- | --- |
| B2: a measured sample could not move `max(fit, sample)` | **fixed, still** | the fit is not in the rule; `decide` uses `cost.cold_ns` / `cost.hit_ns` when they are non-zero. `a_measured_hit_sample_replaces_the_ceiling` asserts that the same inputs bootstrap without the sample and are admitted with it, and it passes |
| B3: G2 was an unconditional 38.18 ms floor | **fixed, still** | G2 before a sample is `HOST_HIT_MIN_NS` = 1.1 ms; after one it is the measured hit. No test admits a run shorter than every measured hit |
| B4: two controls could never fire | **fixed, still** | the 6 ms floor and the lower extrapolation bound are deleted |
| B5: the 2× tolerance | **gone, still** | no `2.0 *` band, no extrapolation gate, no test pinning one. `a_runtime_far_above_the_historical_fit_range_is_decided_locally` replaces it and passes |
| B1: no output file and no stderr in the correctness gate | **fixed, still** | see below |
| B11: `PROJECT_STATE` said 240 invocations and 1–10 ms hits | **fixed** | now 225 invocations and 0.9–35.6 ms |
| B12–B15: four editorial errors | **fixed** | "the five rows with a negative saving"; row 7 and row 18 quote the rule's inputs (177.90 / 104.62 / 41.68 / 15.80 / 130.77 and 107.76 / 134.70); §0 and §7.1 agree that only `mid-gzip` pays; §7's labels and sign column are corrected |

The correctness gate is not weakened. In `evidence/e2e.json`, `file-writer` declares `out.bin` with
16,777,216 bytes, mode `0644` and sha256 `ca380018…`, and that state is **identical in all 45 invocations**
of that workload across the three arms and three rounds — including the 9 restored hits per arm. The
23-byte stderr line of that workload is compared on every invocation too; the other four workloads emit
nothing on stderr, so one workload carries that clause. Every workload has exactly one distinct stdout
hash across all arms and invocations.

The CLI test is load-bearing, not decorative: one extra byte on the restored stderr fails it (mutation A),
and skipping the restore fails it (mutation C). The published-metadata check lives inside `restore_outputs`
(line 824), so a skipped restore is not caught by a later gate: the file was missing after the invocation,
which is only possible if the hit was served without restoring it, and the test catches exactly that.

## 15. New editorial findings at this head

* **The `run_direct` comment contradicts its next line.** It says "No cache is open on the ordinary native
  path, so there is no cost history to update", then writes the cost history when a cache is passed. That
  comment is also the source of B10's framing.
* **The remeasure is not a re-measurement of the same binary.** §3.1 compares two runs that used
  `68a26360…` and `a03b955e…`. The record does not say the binary changed. It should, since a build can
  change the traced runtime.
* **The e2e gate compares the report's own bytes.** `invoke()` hashes `report["stdout_bytes"]` and
  `report["stderr_bytes"]`, which are tracejit's claims about the child, not the bytes the wrapper wrote.
  The output file is checked on disk, so the file clause is independent; the stream clauses trust the
  report. Non-blocking, and it is what the first review asked for, but it is worth one sentence in §7.3.
* **`ceilings_note` says three runs; two are committed** (see B17).

## 16. Verdict for head `2fd7962`

**CHANGES REQUIRED.**

**Merge clearance is not granted for `2fd7962`.**

The correction the author made is right: the restore record is merged, the 95.5 % is quoted correctly,
verified from `main` by its blob hashes, and reproduced from a byte-identical session copy. The first
review's blockers B1–B5 stay fixed, the host-local calibration still replaces the fit, the 2× tolerance is
still gone, and both correctness tests fail when the property they guard is broken. That is real progress.

What blocks a merge is the consultant's three items, and none of them moved in this head:

1. **B10** — a completed native run still dies when the bookkeeping write fails. I showed it live: exit 1
   with the child's output lost, where `--admission never` exits 0 on the same cache. The fix is a few lines
   and needs one test.
2. **B9** — the "direct" cost is still 3:1 traced. I measured the stored value to the unit: 97.35 ms
   native becomes 105.18 ms after one trace and one hit. The fix is a few lines, but it changes every
   identity's `D`, so it needs a fresh measurement of the offline and end-to-end numbers.
3. **B16** — a bootstrap that measures a loser still has no way to stop serving the record. `write-16m`
   loses 6.60 ms against always end to end (4.40 ms against never offline), and the record says the rule
   cannot see it.

B17 and B18 do not block, but they must be handled plainly: the constants are estimates with a disclosed
spread, not bounds, and the "three negative-premium rows" is one session's noise that the author's own
remeasure does not reproduce.

After 1–3 are fixed I would expect ACCEPT WITH CHANGES; the rule is safe (it cannot change output) and it
is now honest about what it cannot see. B17 and B18 should be corrected in the same revision.

## 17. What I found, and what only the owner can decide

**What I found.** At `2fd7962` the record's own numbers check out and its weakest correction is fixed: the
restore record is on `main`, its statistic is quoted exactly, and the shipped copy reproduces. The first
review's blockers stay closed, and the correctness gate now fails when the output file or the stderr is
wrong — I broke each one on purpose and the test caught it. What does not hold is the failure path and the
cost input: a run that succeeded is still thrown away when a cache write fails (measured), the "direct"
cost is still mostly traced runtime (measured), a losing record is still served forever (read from the code
and shown by the `write-16m` case), the ceilings still move by a third between runs and are still called
bounds, and the three negative-premium rows appear in only one of the three runs that exist.

**What only the owner can decide.**

* **B10: may bookkeeping fail a user's command?** My view: no. Correctness first, and the wrapper should
  never replace a completed result with an error. The owner must confirm that a cache failure is a logged
  event, not an exit code.
* **B9: may a direct-cost estimate include traced runtimes?** My view: no, because the decision is "trace or
  not" and the estimate must describe not tracing. The owner decides whether that fix waits for its own
  measurement or blocks this PR; either way, the constant that feeds G1/G5 changes for every identity.
* **B16: is a disclosed, bounded loss acceptable before abandonment exists?** `write-16m` loses 6.60 ms
  against always on a 16 MiB output. The owner must decide whether a v1 opt-in policy may ship with that
  case stated and unbounded in time, or whether bounded reconsideration is required first. I would require
  it: a policy that cannot drop a record has no way back from a bad bootstrap.
* **B17: may the record call the constants estimates and keep the bootstrap?** The bootstrap spends real
  time against an estimate that moved 69.5 % once. The owner decides whether the 2 s budget is the right
  response to that uncertainty, or whether a measured premium per identity should come before the budget.

# Third review — head `cf41fe4`

Reviewed on 2026-12-14. Head under review: `cf41fe41242670def570d98444797359ed5cec8d` on
`feature/tj-admit-001-adaptive-admission`, one commit after `2fd7962`. This section reviews that head
only. Nothing on the PR branch was edited, pushed, merged or checked out.

## 18. What I read and ran at this head

* **API first, before any diff.** `GET /repos/Satwik-P28/tracejit/pulls/92`: `state open`,
  `draft true`, `merged false`, `commits 5`, `changed_files 22`, `head.sha
  cf41fe41242670def570d98444797359ed5cec8d`, `head.ref feature/tj-admit-001-adaptive-admission`,
  `base.sha ed18578deda93217b4bb9794b97a0a903f4eb31a`, `mergeable_state dirty`. The branch ref and
  the PR head agree. `main` is still `c0a24f780dd5929e1b42946cd8b20c236b4a9c3c`. The commit list is
  `0ceaeca`, `869ae2d`, `7255132`, `2fd7962`, `cf41fe4`. The compare `2fd7962...cf41fe4` is one
  commit over 12 files: 7 under `crates/`, 5 under `research/tj-admit-001/` (including the new
  `evidence/host_calibration_r3.json`) and `PROJECT_STATE.md`.
* **A detached worktree**, `.review-pr92c`, at `cf41fe4`. The branch was never checked out, and
  `git status` is empty after the review.
* **Builds and tests on this host**: `cargo build --release` finished in 1 m 21 s;
  `cargo fmt --all -- --check` exit 0; `cargo test -p tracejit-core admission_adaptive` **18
  passed**; `cargo test -p tracejit-cache --lib` **57 passed**; `cargo test -p tracejit-cli --test
  adaptive_admission` **failed in 2 of 5 runs** (B21). `cargo test --workspace` and
  `linux_integration` were not re-run; clippy was not re-run.
* **Merge check**: `git merge-tree --write-tree cf41fe4 c0a24f7` exits 1. The one conflict is
  `.gitignore`: both sides appended their own scratch rules at the end of the file (`main` added
  `.tjrestore001/` and `.tmpdir/`, the PR added its own scratch entries). A rebase is needed before
  this can merge at all; the `dirty` state is not a code conflict.
* **The numbers were recomputed from the committed files**, not from the message:
  `evidence/e2e.json` (225 invocations), `evidence/offline_eval.json`, and the three
  `evidence/host_calibration*.json` files. The harness was not re-run, so `e2e_admission.py` and
  `calibrate_host.py` are not independently reproduced. Neither binary named in the evidence can be
  rebuilt from this tree, so no run in the record is attributable to a commit by sha.
* **Live experiments on my own release build** at `cf41fe4` (`.lab/`): a C child that spins and
  writes a 16 MiB `out.bin`, run under `adaptive`, `always`, `auto` and `never`, plus SQLite
  triggers injected to fail one write at a time. Every mutation was in a throwaway cache; no source
  file was changed.

## 19. B10 — a completed native run keeps its result. **CLOSED**, with one write path not covered

The fix is where and how the message says. `run_direct` (`crates/tracejit-core/src/lib.rs` ~1221)
builds the whole `RunReport` — `stdout`, `stderr`, `exit_code`, `termination` — and only then calls
`cache.record_native_direct(...)`. A failure pushes `admission cost history was not recorded: {error}`
onto `report.reasons` and rewrites `decision_reason`, and the function returns `Ok(report)`. Nothing
on that path can change the bytes or the status, because they are already in the struct.

The hit path (`record_hit`), the traced path (`record_cold`) and the abandonment stamp
(`abandon_admission`) follow the same rule: each error is appended to `reasons`, never raised. The
hit path even keeps the report after `restore_outputs` has changed the workspace. The CLI test
`an_admission_write_failure_keeps_the_completed_native_result` (green here: exit 7 with the child's
bytes on both invocations) is the evidence.

**The write path it did not list** is `Cache::reserve_admission_bootstrap` (cache lib ~1217), still
called with `?` at core lib ~534, and it is a fourth admission-table write. It cannot do what B10
describes, because it runs **before** the child starts: a failure there aborts a run that has not
happened yet, which is fail-closed and correct. The same holds for the two admission-table reads,
`is_abandoned` (`?` at ~477) and `admission_cost` (`?` at ~507): both are before execution. So B10 as
scoped — *a write failure may not change the result of a run that already happened* — holds for the
admission table. The test hook `TRACEJIT_TEST_ADMISSION_FAIL` is filtered from the child environment
in `SUPERVISOR_INSTRUMENTATION`, like the other hooks, so it cannot change the identity under test.

**One write of the same class is still fatal** — not the admission table, so not B10, but the same
user-visible outcome. See B22.

## 20. B9 — `direct_ns` comes only from a native execution. **CLOSED**, with old rows untouched

Proven from the code, not from the comment. The `admission` table has four writers, and `direct_ns`
appears in each of them only as follows:

| writer | `direct_ns` on INSERT | `direct_ns` on conflict |
| --- | --- | --- |
| `record_native_direct` | the sample (`?2`) | `direct_ns=excluded.direct_ns` |
| `record_hit` | `0` | not touched |
| `record_cold` | `0` | not touched |
| `abandon_admission` | `0` | not touched |

`record_native_direct` has one caller, `run_direct`, and `run_direct` is only the native path.
`store_outcome` no longer writes an admission row at all: that call is deleted in the diff, so the
traced `baseline_runtime_ns` cannot reach `direct_ns` by any route. The 3:1 blend is gone from the
cache crate, and there is no other `UPDATE admission SET direct_ns` outside the test that pins the
unsigned-overflow check. The cache test `the_direct_column_holds_only_the_native_sample` holds
97,352,770 ns across a 115,248,717 ns cold sample and a 2,050,000 ns hit, and it passes.

Live: a native run measured 56,874,723 ns; the next two native runs overwrote it with 49,181,880 and
48,888,090 ns — stored as measured, no blend — while hits left `direct_ns` at exactly the value
already in the row.

**A record written under the old blend is not repaired and not detected.** The schema version is
bumped to 4, but the migration only adds `abandoned_unix_ms`; nothing clears, rescales or marks a
blended `direct_ns`. Such a row is replaced only by the next *native* execution of that identity, and
a warm identity that keeps taking the hit path never runs natively again: `record_hit` does not touch
the column. Measured: after seeding a row with the reviewed 105,182,246 ns blended value, two
adaptive hits left `direct_ns` at 105,182,246 ns both times. The record's sentence "this changes `D`
for every identity" is true only for identities that next run natively. Cost-only, but not what the
record says. See B23.

## 21. B16 — abandonment. **PARTIAL**: the mechanism is real, the bound is not enforced

The mechanism works, and it is live. After a seeded native sample of 100,000 ns on a record whose
16 MiB hit measured 50.60 ms, the first adaptive hit returned `Reused` and stamped
`abandoned_unix_ms`; the appended reason was

> `adaptive admission abandons this record for later invocations: the measured hit (50.60 ms) is not
> cheaper than the native runtime (0.10 ms)`

and the next invocation ran natively with the stated reason. The following native run replaced
`direct_ns` with a real sample (48,727,679 ns) and **kept the stamp**, which is the property
`abandonment_is_a_one_way_stamp` asserts. The unit test
`measured_evidence_retires_a_record_the_rule_would_refuse` covers both losing shapes. No second
trace is bought after a stamp, because `is_abandoned` returns `run_direct` before any record is read.

**The bound depends on a write that can fail, and the record states it as absolute.** Report §13.3:
"A record is judged at most once … Unbounded service is gone: nothing serves a record forever." With
a SQLite trigger that refuses only the `abandoned_unix_ms` update, one record was judged and served
**three times in a row**:

| invocation | decision | report note |
| --- | --- | --- |
| B3 | `Reused` | `adaptive admission could not abandon this record: cache database failed: injected stamp failure` |
| B4 | `Reused` | same |
| B5 | `Reused` | same |

`hits` reached 3 and the stamp stayed 0. Each hit after the first is a fresh decision on the same
record, and when the measured hit is dearer than the run — the case that justifies the stamp — every
one of them loses `H − D` again. The loss is bounded only by the number of invocations, which is not
a bound. A cache that reads but refuses writes is a real state (a full disk); the code reports it
honestly and then keeps serving. See B19.

**Two smaller holes in "never served again".** (a) The stamp is read only under
`Admission::Adaptive` (core ~477). With `--admission auto` on the same cache after a stamp, the
record was served again (`Reused`, `hits` 1 → 2, stamp still set), so the stamp is one-way within one
policy, not within the cache. See B24. (b) `abandonment` reads `admission_cost` with **no** sample
TTL, while `decide` filters samples older than `ADMISSION_SAMPLE_TTL_MS` (30 days). A stale
`direct_ns` can therefore permanently retire a record that today's rule would not judge on. See B25.

## 22. The numbers against the files

**They hold.** Recomputed from `evidence/e2e.json` with the medians the record says it uses (total of
five invocations per round, median of three rounds):

| workload | native | always | adaptive | always − adaptive | adaptive − native |
| --- | ---: | ---: | ---: | ---: | ---: |
| `tiny-true` | 2.68 | 53.29 | 45.59 | +7.70 | +42.91 |
| `small-gzip` | 19.71 | 60.33 | 92.17 | −31.84 | +72.46 |
| `mid-gzip` | 719.42 | 495.96 | 663.15 | −167.19 | −56.27 |
| `file-writer` | 100.64 | 556.21 | 349.06 | +207.15 | +248.42 |
| `cpu-spin` | 3062.95 | 803.98 | 1595.75 | −791.76 | −1467.20 |
| **sum** | **3905.40** | **1969.79** | **2745.72** | **−775.93** | **+1159.68** |

The two headline totals follow: 775.93 ms worse than always, 1,159.68 ms better than native. The
`file-writer` sequence is `Skipped, Executed, Reused, Skipped, Skipped` in all three rounds, with the
abandoned reason on the fourth and fifth invocations. Restored hits are 9 in the always arm and 3 in
the adaptive arm, as §7.3 says. `offline_eval.json` gives +1,109.445 / −390.432 ms and
`policy_ms 989.66` against `policy_without_abandonment_ms 972.882`, which is the 16.78 ms the record
attributes to the stamp. The three calibration files give the largest hit 35.606 ms, the largest
premium 29.560 ms and the smallest hit 0.919 ms, so `HOST_*` are exactly what the module says, and
`the_constants_are_the_spread_of_the_three_committed_runs` derives them from the files (18 passed).

**Two numbers do not follow.**

1. §3.1's table gives run 3, `host_calibration_r3.json`, tracejit sha256 `ef435686…`, and §7 line 382
   calls `ef435686…` the calibration binary. The committed file says otherwise:
   `host_calibration_r3.json` has `"tracejit_sha256": "e650df1a…"`. `ef435686…` is the sha in
   `e2e.json`. The module table in `admission_adaptive.rs` avoids the problem by writing "this build"
   with no sha. One of the two claims is wrong, and the table is the one the unit test is said to keep
   from drifting. See B20.
2. §13.3 says "(nine stamps in total across the run for `file-writer` and two for `small-gzip`)". The
   committed data has **three** stamps for `file-writer` — one `Reused` per round, each followed by
   two native invocations — and six invocations carrying the abandoned reason. `small-gzip` has two
   of each. Nine is not in the file. See B20.

**One sign is less solid than the prose.** `file-writer`'s "207.15 ms better than always" is
median-to-median, and the per-round totals §7 prints show the sign flipping in round 2: always
304.36 ms against adaptive 506.10 ms, a 201.74 ms loss. Two of three rounds favour the stamp, one does
not. The table carries the spread, but §7.1 says "the abandonment changed its sign" without saying it
rests on two of three noisy rounds. See B26.

## 23. Is any admission rule weakened to win a benchmark

**No safety rule is touched.** The diff contains no change to classification, to `cache_eligible`, to
guard validation, to the permission manifest, to restore verification, or to the typestate gate. The
adaptive path can only choose between the existing direct and traced paths, so it cannot change what
a program produces.

**Two cost rules moved, both declared.** The G2 floor fell from 1.100 to 0.919 ms, which admits a
command of 0.92–1.10 ms that revision 2 refused. That loosening is a correction of a wrongly stated
minimum (all three files measure a smaller hit than 1.100 ms), it is only a cost decision, and it is
paired with a new strict bound: the bootstrap needs `10 × (D − HOST_HIT_MIN_NS) ≥ D + premium`, so
the same change *removes* traces for short commands. A measured cold sample at or below the native
run is now treated as unmeasured, which makes the estimate stricter, not looser. The abandonment makes
the policy stricter still, at a stated price. I find no admission rule weakened for a benchmark
number. That is not the same as saying the benchmark numbers are safe: `small-gzip` still loses
31.84 ms, and the +1,159.68 ms total moves with the VM (B26).

## 24. Findings at this head

### B19 — the abandonment bound is not enforced when the stamp write fails. **Blocking.**

Report §13.3 claims "A record is judged at most once" and "nothing serves a record forever". Code:
`abandon_admission` is best-effort and its failure is only appended to the report (core ~842). With
the stamp refused, the same record was served and re-judged on three consecutive invocations (B3–B5
above), losing `H − D` each time it is dearer than the run. The honest statement is: judged once
**per record, per successful stamp write**, and the loss is not bounded while the write keeps
failing. Fix is either a stated caveat in §13.3 and the module doc, or treating a refused stamp as a
refusal to serve for that invocation — never as a change to the exit status.

### B20 — two numbers in the record are not in the evidence. **Blocking (record integrity).**

The run-3 sha256 (`ef435686…` in §3.1 and §7, `e650df1a…` in `host_calibration_r3.json`) and "nine
stamps" (`3` in `e2e.json`) cannot both be right. The project's rule is that no number is written that
a committed file does not contain. Both are one-line fixes, but a record that misstates its own
evidence cannot be merged as it stands.

### B21 — a CLI test fails on this host, so "441 passed" is not reproducible. **Blocking.**

`a_cheap_command_is_refused_and_still_runs_natively` asserts `G1` or `G2` (test line 123) for
`/bin/true`. With the floor at 0.919 ms and a loaded VM, the second invocation measures 1.22–1.25 ms
and is refused at G5 instead:

> `unexpected gate in "adaptive admission refused at G5 (D 1.22 ms, C 30.78 ms, H 35.61 ms, p 0.500,
> observed 1, gain -17.19 ms, required 36.95 ms)"`

Failure rate over five full-file runs: 2 of 5. Run alone it passes, which is why it passed for the
author. The assertion must match the rule (G1, G2 or a stated G5 refusal) or the command's cost must
be pinned. The record's own check list (§10) says this file gives 5 passed.

### B22 — a cache-record write still destroys a completed hit. **Non-blocking, open.**

After `restore_outputs` returns `Ok(())`, the hit path calls `cache.put_execution(&candidate)?`
(core ~816). That is bookkeeping on the record, not on the admission table, so B10 does not cover it,
but the outcome is the B10 outcome. Measured: a canonical 16 MiB output was corrupted in place
(16,777,223 bytes, sha `c2392504…`), a trigger refused the record write, and the hit restored the
canonical bytes (16,777,216 bytes, sha `ca380018…`) and then exited **1** with

> `tracejit: cache database failed: injected record write failure: … Error code 1811: constraint
> failed`

and no report and no stdout. The workspace had already changed. The same `?` is in `store_outcome`
for the traced path. This predates `cf41fe4` and is outside the three blockers, but it is the same
class the review has now twice asked to be closed, and it is the one path where "bookkeeping never
costs the user the result" is still false.

### B23 — a row written under the old blend is never repaired. **Non-blocking, open.**

No migration for `direct_ns`; only the next native execution replaces it. A warm identity that keeps
hitting keeps the blended value (measured: 105,182,246 ns after two hits). Since `abandonment` reads
it on every adaptive hit, an inflated old `D` also makes the rule less likely to retire a losing
record. The record should say this, or the schema bump should clear the column once — the blended
value is unmeasurable, so `direct_ns = 0` would be honest.

### B24 — the stamp is one-way only inside `adaptive`. **Non-blocking, open.**

`is_abandoned` is consulted under `Admission::Adaptive` only. On the same cache, after the stamp,
`--admission auto` served the record again (`Reused`, `hits` 1 → 2, stamp unchanged). If the stamp is
meant to be a property of the record, every measuring policy should honour it; if it is meant to be a
property of the adaptive policy, §13.3 should not say "never served again".

### B25 — abandonment judges a sample with no age limit. **Non-blocking, open.**

`decide` refuses to use a sample older than 30 days (`ADMISSION_SAMPLE_TTL_MS`); `abandonment` does
not, and its stamp is permanent. A month-old `direct_ns` can retire a record for good. Applying the
same TTL would make the permanent decision rest on a current number.

### B26 — the `file-writer` sign rests on two of three noisy rounds. **Non-blocking, open.**

Per-round totals in §7: always 740.57 / 304.36 / 556.21, adaptive 281.54 / 349.06 / 506.10. Round 2
is a 201.74 ms loss for the stamp. The median comparison is legitimate and the table is printed, but
§7.1's "it ends 207.15 ms better than always" and §0's "it stops two" are stated without that. One
sentence naming the round would fix it.

## 25. Verdict for head `cf41fe4`

| item | state |
| --- | --- |
| **B10** admission write failure changing a completed run | **CLOSED** (admission table; the budget reservation and the reads are pre-execution by construction) |
| **B9** `direct_ns` blended from traced samples | **CLOSED** (one writer, native path only; old rows untouched → B23) |
| **B16** no abandonment, no bounded reconsideration | **PARTIAL** (mechanism real and live; the stated bound needs a successful stamp write → B19, `auto` ignores the stamp → B24, stale sample → B25) |
| **B17** constants called bounds | **CLOSED** (three runs printed, test derives them, 0.919 ms floor corrected) |
| **B18** negative-premium rows not reproduced or modelled | **CLOSED** (two rows in run 3, per-run statement, `cold ≤ direct` treated as unmeasured, test present) |
| B1–B5, B11–B15 from the first review | still fixed; nothing weakened (`a_restored_output_file_and_stderr_match_direct_execution` present and green; no extrapolation gate; no 2× widening) |

**Verdict: CHANGES REQUIRED for `cf41fe4`.**

**Merge clearance is not granted.** The policy is materially closer than `2fd7962`: the three
blockers are closed, closed and partial, the numbers that matter recompute exactly, and no safety
property moved. What blocks a merge is smaller and concrete: a claim in the record that the code does
not enforce (B19), a test that fails two runs in five at this head (B21), and two numbers that are not
in the committed evidence (B20). B22 is the one open defect that can still cost a user a completed
result; it is pre-existing and I do not make it a condition of this PR, but it should be the next
record's first item.

## 26. What I found, and what only the owner can decide

**What I found.** Yes to the three claims in the way that matters: a completed native run keeps its
bytes and its status when the admission table refuses a write (read, tested, test green); `direct_ns`
has one writer and it is the native path (read, and measured); a record that measures itself a loser
is retired and stays retired (run in the lab, and in `e2e.json`). No, to two of the sentences that
describe them: the retirement is not "once per record" when the stamp cannot be written, and it is not
"never served again" under another policy. And no to the record's arithmetic in two places, and to
"441 passed" on this host.

**What only the owner can decide.**

* **B19: may a stamp that cannot be written leave the record served forever?** My view: no — say so,
  or stop serving for the rest of the process when the stamp is refused. The owner decides which,
  because the second changes what a hit means.
* **B22: may the record store fail a hit?** My view: no, for the same reason B10 was blocking. But it
  is older than this PR and larger than it (the traced path has the same `?`), so it should be its own
  record unless the owner wants it here.
* **B23: should a schema bump clear `direct_ns`?** Clearing it costs one direct run per warm identity
  and removes a wrong number permanently. The alternative is to document that old rows keep the
  blend. The owner picks.
* **B21: is a load-sensitive test acceptable?** The cheapest honest fix is to let the assertion accept
  the refusal the rule actually produces. The owner decides whether to instead pin the timing.
# Fourth review — head `c6d842c`

Reviewed on 2026-12-14. Head under review: `c6d842c68589207a1a6d7b2058a29b393c95f037` on
`feature/tj-admit-001-adaptive-admission`. This section reviews that head only. Nothing on the PR
branch was edited, pushed, merged or checked out.

## 27. What I verified at this head

* **API first, before any diff.** `GET /repos/Satwik-P28/tracejit/pulls/92`: `state open`,
  `draft true`, `merged false`, `head.sha c6d842c68589207a1a6d7b2058a29b393c95f037`,
  `head.ref feature/tj-admit-001-adaptive-admission`, `base.sha
  c0a24f780dd5929e1b42946cd8b20c236b4a9c3c`, `mergeable true`, `mergeable_state unstable`. The
  commit list is `0ceaeca`, `869ae2d`, `7255132`, `2fd7962`, `cf41fe4`, `78878af`, `6c9300b`,
  `c6d842c` — eight commits. `GET /repos/Satwik-P28/tracejit/git/ref/heads/main` still returns
  `c0a24f780dd5929e1b42946cd8b20c236b4a9c3c`, so `main` was not rewritten. `git merge-tree
  --write-tree c6d842c c0a24f7` exits **0**.
* **The merge is a merge, not a rebase.** `6c9300b` has two parents, `78878af` and `c0a24f7`. The
  merge brings `main`'s TJ-RESTORE-001 tree into the branch (1621 lines in `tracejit-cache`, 163 in
  `linux_integration`, `research/tj-restore-001/*`). `.gitignore` keeps both sides: `.tj-admit-e2e/`
  (line 25), `.tjrestore001/`, `.tmpdir/` and `.tj-admit-calibrate/` (line 46).
  `c6d842c` itself changes **only** `research/tj-admit-001/REPORT.md` (+11 / −7), as its message
  says.
* **A detached worktree**, `.review-pr92d`, at `c6d842c`, and a second one, `.review-78878af`, at
  `78878af` for the pre-merge count. The branch was never checked out. `git status` in this review
  branch is clean at the end.
* **Checks I ran myself** (`cargo build --release`, then the project's own gate):

| check | this host | the record | verdict |
| --- | --- | --- | --- |
| `cargo build --release` | exit 0 | — | ok |
| `cargo fmt --all -- --check` | exit 0 | clean | matches |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 | clean | matches |
| `cargo test --workspace` at `6c9300b`/`c6d842c` | **465 passed, 0 failed, 1 ignored** | 465 | matches exactly |
| `cargo test --workspace` at `78878af` | **444 passed, 0 failed, 1 ignored** | 444 | matches exactly |
| `cargo test -p tracejit-cli --test linux_integration -- --test-threads=1` | **98 passed** (merged), **97** (78878af) | 98 then 97 | matches |
| `cargo test -p tracejit-core admission_adaptive` | **19 passed** | 19 | matches |
| `cargo test -p tracejit-cache --lib` | **78 passed** (merged), **58** (78878af) | 58 | see B30 |
| `cargo test -p tracejit-cli --test adaptive_admission`, five full runs | **6 passed, 0 failed** in each of 5 | 6, five runs | matches (B21) |
| `e2e_admission.py --reps 5 --rounds 3` | exit **0**, correctness gate **passed**, 225 invocations | exit 0, gate passed | matches |
| `evaluate_rule.py`, `reproduce_b2.py`, `verify_restore_share.py` | 0, 0, 0 | 0 | matches |

* **The harness ran on a loaded host, as mine always is.** I report its exit code and its gate, not
  its timings. Its own table reads: `tiny-true` 2.6 / 44.2 / 35.8, `small-gzip` 21.0 / 58.5 / 71.1,
  `mid-gzip` 733.3 / 562.2 / 873.0, `file-writer` 78.4 / 363.3 / 281.2, `cpu-spin` 2880.7 / 666.3 /
  1253.3 ms (native / always / adaptive). One thing in it is not noise: on this run `file-writer`
  decided `Skipped, Executed, Reused, Reused, Reused` in round 0 — **three hits and no stamp**,
  because the measured hit was not dearer than the run. The retirement is a measurement, and it moves
  with the host. See §33.
* **Live experiments on my own release build** at `c6d842c` (`.lab4/`): a C child that spins and
  writes a 16 MiB `out.bin`, run under `adaptive` with SQLite triggers injected to refuse one write at
  a time. Every mutation was in a throwaway cache; no source file was changed.

## 28. B19 — a refused stamp. **OPEN** for the CLI; the library fix is real

**What the code does now.** `Cache::abandon_admission` runs the write, and on **any** error it calls
`remember_refused_stamp`, which inserts `"{root}|{lookup_key}"` into a process-wide `OnceLock<Mutex<HashSet<String>>>`
(`crates/tracejit-cache/src/lib.rs` ~420). `Cache::is_abandoned` reads the durable column first and,
if it is 0, asks that set. `crates/tracejit-core/src/lib.rs` ~486 checks `is_abandoned` before any
record is read, for every policy except `never`.

**What the set promises, exactly.** Inside **one process**, after a refused stamp, every later
`Cache` handle for that root and lookup key refuses that record, and the durable column stays 0. The
test `a_refused_stamp_refuses_the_record_for_the_life_of_the_process` proves it with
`PRAGMA query_only=ON`, a second handle, and an unaffected identity; it passes here.

**What it does not promise.**

1. **Nothing to a later process.** Not durable, as the code comment and §13.3 say.
2. **Nothing about the root's spelling.** The key is `root.display()` and `Cache::open` does not
   canonicalize the path, so `/x/cache` and `/x/./cache` are two different keys.
3. **It only remembers refusals this process made.** A process that starts later learns nothing.
4. **It grows without limit** in a long-lived process: one string per refused root and key, never
   cleared until exit.

**What that means for the shipped binary.** `tracejit run` executes one command per process. There
is no daemon and no multi-command mode (`Command` is `Run`, `Analyze`, `Explain`, `Doctor`, `Cache`,
`Certify`, `VerifyCertificate`, `AdmissionEval`, `Refine`). So "one hit per process" is "one hit per
invocation", which is what the hit path does anyway, and the loss the stamp exists to stop is **not
bounded** while the write fails. This is the defect B19 named, unchanged for a user of the CLI.

**Measured.** Fresh cache, two adaptive invocations (G1 native, then the trace), then a trigger that
refuses only the `abandoned_unix_ms` update, then three more invocations:

| invocation | decision | note on the report | row after it (`hits`, `abandoned_unix_ms`) |
| --- | --- | --- | --- |
| 3 | `Reused` | `adaptive admission could not abandon this record: cache database failed: injected stamp failure; this process will not serve it again` | 1, 0 |
| 4 | `Reused` | **no abandonment note at all** | 2, 0 |
| 5 | `Reused` | **no abandonment note at all** | 3, 0 |

Three consecutive invocations served the same record with the stamp refused. The note is pushed only
when `abandonment` returns `Some`, so invocations 4 and 5 show that the record was **judged again and
kept** — the rule's reuse rate moved and it admitted what it had refused at invocation 3. So the
sentence "the decision cannot oscillate" (§13.3, and the comment at core ~840) is false while the
stamp write fails: the verdict is re-taken on every invocation and can reverse. A second run with a
45.75 ms native sample and hits of 41.0 / 26.3 / 39.2 ms served the record three times again.

**What the record says.** §13.3 now says: "The memory is not durable: while the write keeps failing,
each later process can serve the record once more. The bound is therefore **one hit per process while
the stamp is refused**". §8.9 repeats it. Both sentences are literally true. Neither says that a
process **is** one invocation here, so a reader concludes a bound exists where the product has none.
§0's cell still opens "never served and never retraced again" and adds the limit afterwards. And the
CLI message a user reads — "this process will not serve it again" — is true of a process that exits
one line later, which reads as a retirement that did not happen.

**Fix that would close it** (record only, no rule change): say in §13.3 and §8.9 that `tracejit run`
is one process per command, so the excess is not bounded across invocations while the stamp cannot be
written, and that the decision is re-taken each time and can reverse. The alternative — refusing the
hit for the rest of the process *and* saying what that means for the CLI — is what the code does; the
sentence is what is missing.

## 29. B20 — the two numbers. **CLOSED**, with one inference left

* **Run-3 sha.** §3.1 row 3 now prints `e650df1a…` and line 138 names the mistake. The committed
  `evidence/host_calibration_r3.json` holds
  `"tracejit_sha256": "e650df1afb81aafcd06e1ff9afb5e382941e885a1d33b0640bb726040504dee4"`. §7 no
  longer calls `ef435686…` the calibration binary; the only places it still appears are the two
  correction sentences. Correct.
* **Stamp count.** Recomputed from `evidence/e2e.json`: `file-writer` has two invocations per round
  carrying `the admission policy abandoned this identity…`, in all three rounds = **6**;
  `small-gzip` has 2, 1 and 0 = **3**; total **9**, which is what §13.3 and §14.2 now say. "Nine
  stamps" is gone. The stamps themselves: `file-writer` shows one hit per round, and each is followed
  by the abandoned reason, so **three** stamps are visible. `small-gzip` shows that in rounds 1 and 2;
  in round 0 its hit is the **last** invocation, so nothing later can show the stamp. The record says
  "three `small-gzip` stamps" — five are shown by the file, the sixth is inferred from the rule and
  the other two rounds. One clause would make it exact, and it is not the error B20 named.

## 30. B21 — the short-command test. **CLOSED**

Five full-file runs of `cargo test -p tracejit-cli --test adaptive_admission`, with the workspace
suite and clippy running beside them on this 2-vCPU VM: **6 passed, 0 failed** in every one. At
`cf41fe4` the same file failed 2 runs in 5 on this host with the same load. I could not reproduce the
failure.

The test now accepts `G1`, `G2` or `G5` (test line ~127). That is a loosening of the *gate name*, not
of the property: the test still asserts the decision is `Skipped`, the kind is `Executed`, the command
runs, and that the reason is a stated refusal by this rule. A regression that admitted `/bin/true`
would produce no refusal and still fail. `HOST_HIT_MIN_NS` is unchanged at 0.919 ms, and the comment
in the test names the load condition that produced the old failure. I find no admission rule weakened
here (see §32 for the rules that did move).

"444 passed" **reproduces**: `cargo test --workspace` at `78878af` on this host printed 444 passed, 0
failed, 1 ignored, and `linux_integration` 97.

## 31. B22 — a refused record write on a restored hit. **CLOSED**, one path remains

**Measured with a database error, not the test hook.** A child that spins and writes a 16 MiB
`out.bin`; two adaptive invocations (G1 native, then the trace, native sample 15.67 ms); then a
`BEFORE UPDATE ON executions … RAISE(ABORT, 'injected record write failure')` trigger; then the first
hit:

* exit status **0**, JSON report printed;
* `out.bin` restored to `ca380018e866b959cd214f974f42764b3f2f956dc3a346fe0d8479b7f002ae8b`,
  16,777,216 bytes, mode 644 — identical to the native run;
* `decision: Reused`, decision reason "all guards passed and cached outputs were restored";
* reasons: `the execution record was not persisted: cache database failed: injected record write
  failure`, then the abandonment note (`the measured hit (64.56 ms) is not cheaper than the native
  runtime (15.67 ms)`).

At `cf41fe4` the same trigger produced exit 1, no report and no stdout after the restore. The hit
path now pushes the error onto `bookkeeping_errors` (core ~868) and `store_outcome` builds its report
before the write (core ~1727). The CLI test `a_record_write_failure_keeps_the_restored_hit` passes
here too.

**One path of the same class remains** — see B29.

## 32. B23–B26, and the admission rules

**B23 — true.** The migrations add only `deopts` and `abandoned_unix_ms` (`tracejit-cache` ~1745,
~1751); nothing rewrites `direct_ns`. §13.2 states the rule and the consequence for a warm identity.
True of the code.

**B24 — true, with an unstated consequence.** The check is now `options.admission != Admission::Never
&& cache.is_abandoned(...)`, so `auto` and `auto-v1` honour the stamp as §14.1 says. It also makes
**`always`** honour it, and the CLI help for `always` still says "Trace and cache every invocation".
No test covers `always` against a stamped record. That is a behaviour change to a documented policy
that the record does not name. See B28.

**B25 — true.** `ADMISSION_SAMPLE_TTL_MS` moved into `admission_adaptive`, `abandonment` takes
`now_ms` and returns `None` for a sample older than the limit, the boundary is tested inclusively
(`a_stale_sample_does_not_retire_a_record`), and `admission_rule.py` mirrors it with a default age of
zero, so `offline_eval.json` is unchanged. True of the code.

**B26 — true.** §0 and §7.1 both name round 2 and its 254.98 ms loss, and the per-round table prints
the disagreement. The number is presented as a median of three with the dissenting round beside it.
That is the honest form, and it is now where the reader meets it.

**Is any admission rule weakened to win a benchmark?** No. The diff touches no classification, no
`cache_eligible`, no guard, no restore verification, no typestate gate. The constants and the gates
are unchanged from `cf41fe4`; the only rule-shaped changes are the 30-day limit on the judged sample
(stricter) and honouring the stamp in more policies (stricter). The one loosened assertion is in a
test, not in the rule (§30).

## 33. The numbers against the files

**They hold, exactly.** Recomputed from `evidence/e2e.json` with the record's method (sum of five
invocations, median of three rounds):

| workload | native | always | adaptive | always − adaptive | adaptive − native | reused |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tiny-true` | 2.72 | 51.01 | 54.22 | −3.21 | +51.50 | 0 |
| `small-gzip` | 21.35 | 71.80 | 121.12 | −49.31 | +99.77 | 3 |
| `mid-gzip` | 805.26 | 783.33 | 1034.25 | −250.92 | +228.99 | 9 |
| `file-writer` | 80.84 | 287.77 | 238.15 | +49.62 | +157.31 | 3 |
| `cpu-spin` | 3234.84 | 730.09 | 1450.74 | −720.65 | −1784.10 | 9 |
| **sum** | **4145.02** | **1924.01** | **2898.47** | **−974.46** | **−1246.54** | 24 |

Every cell equals §7's table, including the per-round totals it prints. `file-writer` round 2 is
735.42 against 480.44 ms — the 254.98 ms loss §0 names. Restored hits are **12** in the always arm
and **3** in the adaptive arm, as §7.3 says (four hits per round in every always arm, three rounds).
The two new totals follow: adaptive is 974.46 ms worse than always and 1246.54 ms better than native.

**The flips are in the record, not hidden.** `tiny-true` −3.21, `small-gzip` −49.31, `mid-gzip`
−250.92 plus +228.99 against native, `cpu-spin` −720.65 and `file-writer` +49.62 with round 2
printed. §0's "Does it flip a net loss end to end?" row says "one of them on this run, the other
moved" and names `tiny-true`'s reversal and `mid-gzip`'s. That is what the file holds.

**Does §0 still overstate?** Partly, in one way it did before. "+1,246.54 ms better than native" is
arithmetically true but it is **one workload**: four workloads lose 537.57 ms against native, and
`cpu-spin` alone saves 1,784.10 ms. §0 says "partly" and names the losses, but it does not say that
the net is `cpu-spin`. §7.1 says only "it pays against native on `cpu-spin` and loses on `mid-gzip`",
which omits that `tiny-true`, `small-gzip` and `file-writer` are also slower than native. One clause
would fix it. New finding B30.

**One more thing the file shows.** My own harness run passed the same gate and then kept
`file-writer`'s record instead of retiring it, because the measured hit was not dearer than the run
on that load. The retirement is a decision on a measurement, so a host that is busy changes whether
the record lives. The record already says the totals move; it does not say the *decision* moves, and
its §0/§7.1 read as if the stamp always fires for `file-writer`.

## 34. New findings at this head

### B27 — the record does not say what a "process" is in the CLI. **Blocking** (the B19 remainder).

See §28. The fix is one paragraph in §13.3 and §8.9, plus a decision about the CLI message "this
process will not serve it again", which a user reads as a retirement. No code change is needed for
the record to be true; the code change that would make the sentence a bound (a durable marker that
does not need SQLite, or a refusal that survives in the record's own files) is a design question for
the owner.

### B28 — `--admission always` now honours the stamp, and the record does not say so. **Non-blocking.**

`is_abandoned` is consulted for every policy except `never`, so a record an adaptive run retired is
also refused by `auto`, `auto-v1` **and** `always`. The CLI still describes `always` as "Trace and
cache every invocation". §14.1 names only `auto` and `auto-legacy`. Either say it in §13.3/§14.1, or
scope the check to the measuring policies and leave `always` alone — but the two documents should
agree with the code. No test covers `always` on a stamped record.

### B29 — two `?` remain on `put_execution`. **Non-blocking**, narrow.

`cache.put_execution(&candidate)?` survives at core ~826 and ~988. The second runs before the command
executes, so a failure there aborts a run that has not started — fail-closed, like the bootstrap
reservation. The first runs **after** `restore_outputs` returned `Ok` and only when
`apply_inherited_stream_offsets` fails: the workspace already holds the restored files, and a refused
record write then aborts with no execution and no report. It needs a record with an inherited regular
file stream whose seek cannot be reproduced, and I could not reach it in the lab, so I state it from
the code and not from a run.

### B30 — three small record items. **Non-blocking.**

1. `cargo test -p tracejit-cache --lib` is **78 passed** on the merged head the PR ships (and 58 at
   `78878af`). §6 and §14.7 print 58 without saying which tree; the sentence sits after the
   merged-tree counts.
2. §0's "+1,246.54 ms better than native" does not say the net is one workload (§33).
3. §13.3's "three `small-gzip` stamps": five of the six stamps are shown by `e2e.json`; round 0's is
   an inference (§29).

## 35. Verdict for head `c6d842c`

| item | state |
| --- | --- |
| **B19** the abandonment bound is false while the stamp write fails | **OPEN** — the library now refuses a refused stamp for the rest of the process, with a real test; but the CLI is one process per command, so three consecutive invocations still served and re-judged the same record, and the verdict reversed once the rule saw two reuses. The record's "one hit per process" does not say that this is one hit per invocation (B27) |
| **B20** two numbers not in the evidence | **CLOSED** (sha and stamp count both corrected; five of six stamps shown, one inferred) |
| **B21** a CLI test failing on this host | **CLOSED** (5 of 5 runs green under load; 444 and 97 reproduce at `78878af`) |
| **B22** a refused record write destroys a completed hit | **CLOSED** (measured with a real `RAISE(ABORT)` on `executions`: exit 0, restored bytes, the failure on the report; the traced path fixed too; one deopt path remains → B29) |
| B10, B9, B16, B17, B18 from the earlier reviews | still closed; nothing in this revision moves them |
| B23, B24, B25, B26 (open points) | answered: B23 true, B24 true but `always` also honours the stamp (B28), B25 true, B26 true |

**Verdict: CHANGES REQUIRED for `c6d842c`.**

**Merge clearance is not granted.**

The code in this revision is the best it has been. Every check the record lists reproduces on my
host, including 444 and 465 and both `linux_integration` counts, and the four blockers are answered
at the code level: the refusal is remembered, the sha and the stamp count come from their files, the
short-command test is green five times in a row, and a refused record write no longer costs a
restored hit. No safety rule moved and I found no benchmark weakened.

What blocks the merge is one claim, in three places, that the product does not keep. B19 asked for a
bound or an honest statement of its absence. The revision added a mechanism that binds one process
and a sentence that says the bound is "per process" — while `tracejit run` is one process per
command, so a losing record is still served and judged anew on every invocation, and can even be
re-admitted. Measured, three times in a row, with the stamp refused and the column at 0. The fix is
a paragraph in §13.3 and §8.9 and a decision about the CLI message; it changes no rule. B28, B29 and
B30 are the smaller items to take with it.
# Fifth review — head `b2f313d`

Reviewed on 2026-12-14. Head under review: `b2f313da843211ee6298023312fe3bc8b103fa5e` on
`feature/tj-admit-001-adaptive-admission`. This section reviews that head only, against what §27–§35
required. Nothing on the PR branch was edited, pushed, merged or checked out.

## 36. What I verified at this head

* **API first, before any diff.** `GET /repos/Satwik-P28/tracejit/pulls/92` (HTTP 200): `state open`,
  `draft true`, `merged false`, `head.sha b2f313da843211ee6298023312fe3bc8b103fa5e`, `head.ref
  feature/tj-admit-001-adaptive-admission`, `base.sha c0a24f780dd5929e1b42946cd8b20c236b4a9c3c`,
  `commits 10`, `changed_files 24`, `mergeable true`, `mergeable_state unstable`. The fetched branch
  is the same sha, and its commit list is `0ceaeca`, `869ae2d`, `7255132`, `2fd7962`, `cf41fe4`,
  `78878af`, `6c9300b`, `c6d842c`, `31b69c1`, `b2f313d` — ten commits, as the API says. `origin/main`
  is still `c0a24f780dd5929e1b42946cd8b20c236b4a9c3c`, so `main` was not rewritten. `git merge-tree
  --write-tree b2f313d c0a24f7` exits **0**.
* **The head after the code commit changes one file.** `git diff --stat 31b69c1 b2f313d` is
  `REPORT.md` only (+2 / −3). That matters for the harness: the measured tree `31b69c1` carries the
  same source as the head I built.
* **A detached worktree**, `.review-pr92e`, at `b2f313d`. The PR branch was never checked out. The
  review branch is clean at the end apart from this review file.
* **Checks I ran myself** in that worktree (`cargo build --release`, then the project's own gate):

| check | this host | the record | verdict |
| --- | --- | --- | --- |
| `cargo build --release --workspace` | exit 0 | exit 0 | matches |
| `cargo fmt --all -- --check` | exit 0 | clean | matches |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 | exit 0 | matches |
| `cargo test --workspace` | **469 passed, 0 failed, 1 ignored** (29 result lines) | 469 | matches |
| `cargo test -p tracejit-cli --test linux_integration -- --test-threads=1` | **98 passed** | 98 | matches |
| `cargo test -p tracejit-cache --lib` | **79 passed** | 79 | matches |
| `cargo test -p tracejit-core admission_adaptive` | **19 passed** | 19 | matches |
| `cargo test -p tracejit-cli --test adaptive_admission`, three full runs | **10 passed, 0 failed** in each | 10, two runs | matches |
| `e2e_admission.py --reps 5 --rounds 3` on my own binary | 225 invocations, gate **passed** | 225, gate passed | matches |
| `evaluate_rule.py`, `reproduce_b2.py`, `verify_restore_share.py` | 0, 0, 0; each JSON byte-identical to the committed one | 0, unchanged | matches |

* **One counting trap, for the next reader.** The `linux_integration` binary runs one nested
  `cargo test` and prints its own result line ("1 passed; 97 filtered out"). A naive sum over the
  workspace log therefore reads 470. The true total is 469, and the record's number is right.
* **The binary sha is not reproducible off-tree.** My build of the same tree hashes `d19c7ff8…`, not
  the record's `8cfcc910…`, because a Rust binary embeds its build path. What is checkable is the
  tree, and `31b69c1..b2f313d` changes no source, so the record's claim that the harness binary is the
  code at this head is supported; the sha itself I take from its file.
* **Live experiments on my own release build** (`.lab5/`): two C children (one 17 ms / 16 MiB, one
  300 ms / 4 KiB), run under `adaptive` with a real SQLite `RAISE(ABORT)` trigger, a paused restore
  killed with `SIGKILL`, a read-only database file, a read-only cache directory, and a child that
  reads a regular file from inherited descriptor 0.

## 37. B19 — durable pre-use authorisation. **CLOSED**

**The four things B19 asked for, each measured.**

1. **Persist before serving.** `begin_admission_evaluation` is called at
   `crates/tracejit-core/src/lib.rs` ~824, before `cache.restore_outputs` (~831); the row is in
   `admission_pending` (schema 5, `crates/tracejit-cache/src/lib.rs` ~1806). Measured: with the
   process paused at the `after-intent` restore boundary, the database held `pending=1` while
   `out.bin` had not been written yet.
2. **Native fallback when the claim cannot be written.** With a trigger
   `BEFORE INSERT ON admission_pending … RAISE(ABORT, 'injected pending failure')`, three consecutive
   adaptive processes against one cache:

| invocation | decision | kind | exit | out.bin | hits | pending |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | `Skipped` | `Executed` | 0 | 4096 B, `c93eee2d…`, mode 644 | 1 | 0 |
| 2 | `Skipped` | `Executed` | 0 | same bytes | 1 | 0 |
| 3 | `Skipped` | `Executed` | 0 | same bytes | 1 | 0 |

   Each report says "adaptive admission could not record the pending evaluation that authorises a
   hit (…injected pending failure); running natively…". The hit counter did not move. After the
   trigger was dropped, the next adaptive process **served the record** (`Reused`, hits 1 → 2), so a
   refused claim does not retire a healthy record. That is the right trade: no hit, no loss.
3. **Clear only after the decision is committed.** The clear is gated on
   `cost_history_recorded && abandonment_recorded` (core ~962). Two cases: the ordinary hit clears
   (`pending` 0 after the hit, `stamped` 1 when the rule abandons, measured), and a refused cost
   history or a refused stamp leaves the row in place.
4. **No readmission, across a restart or after write access returns.** I killed a process with
   `SIGKILL` at the `after-intent` boundary. The row stayed (`pending=1`), and three later adaptive
   processes never served that record:

| after the kill | decision | reason |
| --- | --- | --- |
| 1 | `Executed` | "previous multi-output restore was interrupted; refusing HIT until a clean execution" |
| 2 | `Skipped` | "a pending admission evaluation for this identity was never cleared…" |
| 3 | `Skipped` | same |

   `hits` stayed 1 and `pending` stayed 1 in every one; `out.bin` was the native bytes each time. The
   record's tests do the same across five processes each, with the counter read from the database
   (`crates/tracejit-cli/tests/adaptive_admission.rs` ~619 and ~682); I read them and ran them three
   times green. They are real process boundaries, not one process with several handles.

**The claim itself holds.** Since the refusal is a row another process can see, the bound no longer
depends on process lifetime, which is what §28 measured as missing at `c6d842c`.

**Three qualifications, one of which the record gets wrong.**

* **One trace still happens after a killed restore.** The first invocation after the kill is
  *executed* — because the interrupted-restore recovery runs before the admission block (core ~423)
  and must re-execute to repair a mixed workspace. It does not serve the hit, so the invariant "never
  reused" holds, but §15.1's "so neither a hit nor a second trace can pay" is not exact in that one
  window. B33.
* **A read-only database file behaves exactly as the record says.** `chmod 444` on `db.sqlite3` (with
  a writable directory) left one recorded hit; two adaptive invocations were `Skipped`/`Executed`,
  exit 0, with the claim refusal on the report and `out.bin` byte-identical. So "an adaptive cache
  that cannot be written serves no hits and the command still runs" is **true for the case that can
  actually happen**.
* **A read-only file system does not.** With the whole cache directory `chmod 555`, `always`, `auto`
  and `adaptive` all exit **1** with "cache database failed: attempt to write a readonly database" and
  no report and no `out.bin`; only `--admission never` runs. The failure is at `Cache::open`
  (`journal_mode=WAL`, the migration stamp), so it predates this revision and is not caused by the
  claim — but §13.3's "(a full disk, a read-only file system)" and §15.1's "the command still runs,
  natively, with the same bytes" describe a case where the command does **not** run. B31.

**Is the consequence acceptable?** Yes, both halves.

* **A killed process retires its identity.** One identity loses its warm record; every later run is a
  native run with the same bytes, and it is reported. The alternative — a lease or a timeout on the
  claim — reintroduces exactly the oscillation the stamp exists to stop, because a second process
  could then judge the same record again after the lease expires. The cost is one premium per killed
  hit, and it is fail-closed. Stated in §13.3, §15.1 and §8.9.
* **An unwritable cache serves no adaptive hits.** That is the price of a decision that must be
  durable before it is taken. It costs hits, never correctness, and the command still runs in the
  configuration where a write can fail while reads succeed. Stated, and measured above.

## 38. B28 — `always` and the stamp. **CLOSED, and the premise was mine**

My §32 sentence — "It also makes **`always`** honour it" — was **wrong**. The admission block,
including the check, sits inside `if options.admission != Admission::Always`, and that was already
true at `c6d842c`: `git show c6d842c:crates/tracejit-core/src/lib.rs` puts the same guard above the
same block. I read a diff hunk without its enclosing `if`, and I did not test `always` against a
stamped record before writing it down. The record's §15.2 is right: nothing changed in the code,
because nothing needed to change.

**Is the resolution right?** Yes. Honouring a stamp in `always` to match a help string would be the
wrong direction on both sides: it would change a documented policy that never consults measured cost,
and the string would then have to be rewritten anyway. The test
`always_does_not_consult_the_abandonment_stamp` (test ~765) now pins the behaviour against the help
text, which is the useful outcome of a wrong premise.

**One sentence is still missing.** `always` also ignores the *pending* row, because the whole block is
skipped: a record whose claim was never cleared is still served by `always`. That follows from the
design (`always` does not judge, so it has no decision to make durable), but §13.3 and §14.1 say
"every measuring policy" without saying that `always` is not one of them, and a reader of §15.1's
"a record with an outstanding claim is never reused" will think otherwise. Add "for the measuring
policies; `always` never reads this state" once. Covered by B33.

## 39. B29 — both writes are non-fatal. **CLOSED**, but the reachability reason is false

**The fix is in.** Both former `?` sites build their reason and put the refusal on the report:
`cache.put_execution(&candidate)` on the inherited-stream deopt (core ~864) and on the
pre-enforcement deoptimisation (core ~1080). The test
`a_refused_record_write_before_an_enforced_retrace_keeps_the_run` (~847) creates a `Guarded` record,
changes its input, runs `--enforce` with `TRACEJIT_TEST_RECORD_FAIL`, and asserts exit 0, a printed
report, `Deoptimized`, the retraced bytes, and both notes. It passes here, three runs out of three.

**The claim that the second site cannot be reached is wrong.** §15.3 says "this tree classifies a read
from inherited descriptor 0 as `not replayable` … so that guard cannot be produced here", and cites
`docs/audits/PHASE2D_DIRECT_COMPATIBILITY.md`. The tracer models that read:
`crates/tracejit-trace/src/linux.rs` ~3367 takes `FdState::InheritedFile` on fd 0 with a recorded
stdin stream, accumulates its offsets, and pushes an `InheritedStream` effect; the "not replayable"
message two arms below (~3385) is for an inherited descriptor **other than 0**, or for fd 0 with no
stdin stream. Measured: a child that reads `data.txt` from fd 0 and writes `out.bin`, run with
`--admission always` and `< data.txt`, is `Guarded`, `eligible_for_reuse true`, and its stored
`record_json` contains

```
{"InheritedStream": {"path": "…/.lab5/work/data.txt", "expected_hash": […], "fingerprint": {…}, …}}
```

and the next two runs are `Reused` with the 18-byte output restored. So the guard is produced here, on
this tree, from an ordinary shell redirect. (The audit line for `tr` predates this modelling, or
describes a different read.)

**What is still true.** The *failure* branch needs `verify_inherited_stream_offsets` to pass and
`apply_inherited_stream_offsets` to fail, and those run back to back in the supervisor; I did not
reach it either, and no test does.

**Is an inspected fix acceptable?** For this change, yes — it is the same three lines as the tested
site, it cannot serve a wrong result, and the branch it changes ends with a retrace either way. What
is **not** acceptable is the stated reason, because it turns "not tested" into "cannot be tested".
The site is reachable, and a test is possible without a new hook: the file description is the
caller's, so a second process can share and drain it between the two calls, which is a real user
scenario, not an artefact. If that is too contrived, say plainly that the site is reachable and
untested. B32.

## 40. B30 — the three record items. **CLOSED**

1. **The cache count names its tree.** §6 prints 79 for this head and says "Revision 4 printed 58:
   that is the pre-merge count at `78878af`, and 78 on the merged tree". 58/78/79 are now attributed.
2. **§0 names the one workload.** It says the net is `cpu-spin` alone, prints "53.53 + 71.93 + 166.07
   − 2.15" = 289.38 ms for the other four, and §7.1 names all four. Recomputed from `e2e.json`: the
   four unrounded deltas sum to **289.39 ms**, so the parenthesised sum of the printed cells is right
   and the 0.01 is rounding, not an error.
3. **§13.3 states the stamp-visibility rule** — a stamp written after the last invocation of a round
   cannot be shown in that round — and names the ten abandoned-reason invocations by workload. The
   file holds exactly that: `file-writer` 6, `small-gzip` 2, `mid-gzip` 2.

## 41. The numbers against the committed file

**They hold, cell by cell.** Recomputed from `evidence/e2e.json` with the record's method (sum of five
invocations, median of three rounds):

| workload | native | always | adaptive | always − adaptive | adaptive − native | reused (always / adaptive) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `tiny-true` | 2.37 | 47.29 | 55.90 | −8.61 | +53.53 | 12 / 0 |
| `small-gzip` | 20.13 | 58.49 | 92.06 | −33.57 | +71.93 | 12 / 4 |
| `mid-gzip` | 682.40 | 518.69 | 680.25 | −161.56 | −2.15 | 12 / 7 |
| `file-writer` | 79.96 | 437.14 | 246.04 | +191.11 | +166.07 | 12 / 3 |
| `cpu-spin` | 3073.06 | 633.08 | 1291.08 | −657.99 | −1781.98 | 12 / 9 |
| **sum** | **3857.92** | **1694.70** | **2365.32** | **−670.62** | **−1492.60** | 60 / 23 |

Every cell equals §7's table, including the per-round totals and the totals of the five invocations in
each round. The two headline claims follow: adaptive is **1,492.60 ms better than native** and
**670.62 ms worse than always**. `file-writer` is **191.11 ms better than always** on two of three
rounds (round 0 loses 24.67 ms, rounds 1 and 2 win 198.59 and 213.28) — exactly what §0 and §7.1 say.
`mid-gzip` is 2.15 ms better than native. `cpu-spin` alone supplies the net: it saves 1,781.98 ms
while the other four lose 289.39 ms. `file-writer`'s 12 restored hits in the always arm and 3 in the
adaptive arm match §7.3. I found no cell, sum, count or sign that the file does not support.

**My own harness run moves the signs, as the record says it will.** On my host, while other work ran
beside it: `tiny-true` always − adaptive **+16.7** (not −8.61), `file-writer` **+476.3**,
`mid-gzip` **−421.6**, `cpu-spin` **−512.1**. The gate passed on all 225 invocations and every
restored output matched. Three points are now on record (revision 4, revision 5, mine) with different
per-workload signs; §7.1's "the signs move with the host" is the correct reading, and no claim in §0
rests on a single run.

## 42. The two fail-closed consequences

* **A killed process retires the identity.** Acceptable, for the reason in §37: the alternative is a
  lease that lets a second process judge the same record again. The record says it plainly in §13.3
  ("a process killed between the claim and the clear retires that identity from reuse") and §8.9.
  One correction: §15.1's "neither a hit nor a second trace can pay" is not exact for the very
  invocation that repairs the interrupted restore (B33).
* **A cache that cannot be written serves no hits.** Acceptable, and measured for a read-only database
  file: no hits, exit 0, identical bytes. Not stated plainly for a read-only *file system*, where the
  run fails at open for every caching policy (B31). The record's own §8.9 lists "a full disk, a
  read-only file system" as the same case; they are not the same.

## 43. The missing red run

The record says the new tests were not run against `c6d842c`. That gap does **not** block, for two
reasons. First, the new tests cannot compile at `c6d842c`: `admission_counts` selects from
`admission_pending`, which does not exist there, and the file's `rusqlite` dev-dependency was added in
this revision. Second, the red state it would show is already on record from the same experiment: §28
of this review drove the refused stamp at `c6d842c` and measured three consecutive invocations serving
and re-judging the same record. The post-fix state is now measured with a real database error (§37).
A red run of the *old code with the new tests* would add nothing that these two do not already say.

## 44. New findings at this head

### B31 — the read-only file system is described as a native run. **Non-blocking, open.**

§15.1 ("the command still runs, natively, with the same bytes"), §13.3 ("a full disk, a read-only file
system") and §8.9 describe one case; measured, there are two. A read-only **database file** with a
writable directory gives the described behaviour (exit 0, native, no hits). A read-only **cache
directory** makes `always`, `auto` and `adaptive` exit 1 at `Cache::open` with no report and no
output; `--admission never` is the only policy that runs. The failure is pre-existing and not caused
by the claim, but the parenthetical and the consequence sentence must separate the two, or drop the
file-system case.

### B32 — the inherited-stream site is reachable, and §15.3 says it is not. **Non-blocking, open.**

See §39. The `InheritedStream` guard is produced by a read from inherited fd 0 at a regular file on
this tree; I read it out of the stored record. Either test the site (a second process sharing the
description is enough) or state that it is reachable and untested, and remove the `not replayable`
reason and the `PHASE2D` citation.

### B33 — two sentences that are exact only outside one window. **Non-blocking, open.**

1. §15.1's "neither a hit nor a second trace can pay" — the first invocation after a killed restore
   *does* trace, through the interrupted-restore recovery at core ~423, before the admission block.
   It serves no hit and the record stays retired, so the invariant is intact; the sentence is not.
2. §13.3/§14.1's "every measuring policy honours the stamp" should add that `always` never reads the
   stamp **or** the pending row, because its block is skipped entirely. A record with an uncleared
   claim is still served by `always`, and a reader of §15.1 will not expect that.

## 45. What did not move

The diff from `c6d842c` touches `tracejit-cache` (the table, `AdmissionBlock`, begin/clear, the
fault-injection hook, one cache test), `tracejit-core` (the block, the release helper, two non-fatal
writes), the CLI tests, `Cargo.toml`/`Cargo.lock` for `rusqlite`, `PROJECT_STATE.md`, `REPORT.md` and
the new `e2e.json`. It touches no classification, no guard, no restore check, no cache key, no
admission constant, no threshold and no typestate gate; `admission_adaptive.rs` is byte-identical. The
new writes can refuse a hit; none can permit one. I found no benchmark weakened and no safety rule
relaxed. The schema bump is additive: `PRAGMA user_version < 5` runs the same batch that creates
`admission_pending` with `IF NOT EXISTS` inside its transaction, so a v4 cache gains the table and
keeps its records; I read that path rather than building a v4 binary to test it.

## 46. Verdict for head `b2f313d`

| item | state |
| --- | --- |
| **B19** the abandonment bound is false while the stamp write fails | **CLOSED** — a durable claim before the restore, cleared only after the decision, refused-claim runs natively with the bytes and loses nothing, and an uncleared claim is never reused across processes, across a restart and after write access returns. Measured with a real trigger, a real `SIGKILL` and a read-only database file; their tests use five processes each and read the counter from the cache |
| **B28** `always` and the stamp | **CLOSED** — my premise was wrong; `always` never read the stamp at `c6d842c` either, nothing changed, and the new test pins it against the help text. Keep the behaviour, keep the help |
| **B29** two `put_execution` calls abort a result | **CLOSED** — both sites are non-fatal and state the refusal; the pre-enforcement site is tested and green. The inherited-stream site is **reachable**, not unreachable as §15.3 says (B32) |
| **B30** three record items | **CLOSED** — the cache count names its tree, §0 names `cpu-spin` and the 289.38 ms of the other four, §13.3 states the stamp-visibility rule and the ten reasons match the file |
| **B20, B21, B22** | still closed; nothing here moves them |
| **B10, B9, B16, B17, B18, B23–B26** | still closed; nothing here moves them |
| **B31, B32, B33** | new, non-blocking, record text only |

**Verdict: ACCEPT WITH CHANGES for `b2f313d`.**

**Merge clearance is granted.** Nothing in this revision blocks a merge. The code is sound, every
check the record lists reproduces on my host, every number recomputes from the committed file, and the
one claim four reviews were blocked on — that a losing record cannot be served again when its
bookkeeping cannot be written — is now true, durable and measured across processes. No safety rule
moved and no benchmark was weakened.

The three findings are text: one consequence sentence that describes the wrong failure mode of a
read-only cache (B31), one false reason for not testing a reachable site (B32), and two sentences that
are exact everywhere except in one recovery window and for one policy (B33). None of them changes what
the product does, and none touches a rule, a check or a number. They must be corrected before this
record is cited, and B32 is the one I would not leave: it converts "we did not test this" into "this
cannot be tested", which is the kind of sentence that stops the next person from testing it.

## 47. Follow-up review of `e66aa11` (gate for the output-file tests)

**Head read through the API before any diff read.** `e66aa11ed5272d65401276e41e1fe35e36f41bde`,
parent `b2f313da843211ee6298023312fe3bc8b103fa5e`, draft `true`, base `c0a24f780dd5…` (`main`),
`commits 11`, `changed_files 24`, `mergeable true`, `mergeable_state clean`. The compare API
`b2f313d...e66aa11` returns `ahead_by 1`, `behind_by 0`, one file. The commit API agrees:
`crates/tracejit-cli/tests/adaptive_admission.rs`, `+59`, `−0`. `REPORT.md` and
`evidence/e2e.json` are not in the commit, so no record sentence and no research number moved.

### What the commit does

One doc paragraph, two helpers, five early returns. `output_filesystem_is_verifiable_for(path)` is
the predicate, and `require_verifiable_output_filesystem(test, path)` prints
`RESULT <test> SKIP: this host cannot verify an output filesystem identity` and returns `false`.
The five gates are at the top of `a_restored_output_file_and_stderr_match_direct_execution`,
`a_record_write_failure_keeps_the_restored_hit`, `an_unrecordable_pending_evaluation_runs_natively`,
`an_uncleared_pending_evaluation_is_never_reused` and `always_does_not_consult_the_abandonment_stamp`.

**Test-only, and no rule moved.** Zero deleted lines means no assertion was edited, and the five
gates run before any setup. The five ungated tests still run everywhere; I read each one and none
needs an output-file hit: `SOURCE` writes fd 1 only, `READER_SOURCE` reads `data.txt`, and the
shell children write stdout and stderr. The diff holds no admission constant, threshold,
exemption, guard, classification, cache key, restore check or benchmark number.

### The gate is the right predicate

It is the same expression `linux_integration` (line 7052) and `phase_d_verification` already use,
and it is exactly the classifier's own admission test. `tracejit-core` marks an output `Unknown`
unless `supported_filesystem(&identity) && identity.idmap == MountIdMapping::Absent` (core
1636–1676), and `validate_filesystem` refuses on the same two conditions at replay (guards
1408–1426). So an output-file hit can exist only where the gate is true, and a test that asserts
such a hit has nothing to assert where it is false. The gate ignores `read_only` and
`mount_id == 0`; a host that fails either still runs the test and fails it, which is the safe
direction. The probe is asked of the directory each test writes to, and `out.bin` is created
there.

### The kernel claim is right

`mount_idmap` (guards 1215–1252) asks `statmount(2)` for `STATMOUNT_MNT_UIDMAP |
STATMOUNT_MNT_GIDMAP` and requires `STATMOUNT_SUPPORTED_MASK` to report both, else it returns an
error. `filesystem_identity` propagates that error and the classifier records `Unknown`. Those
two bits and the supported mask arrived in Linux 6.15 (man-pages: "since Linux 6.15"; the 6.15
merge of `784ed4354c90`). A 6.8 kernel cannot answer the question, so it cannot admit an
output-file record, so it cannot produce an output-file hit. The claim holds.

What I could not check: the job log needs a token (HTTP 403), so the runner's
`6.8.0-1073-azure` line is the implementer's reading, not mine. The mechanism it implies is
verified from the guard code and from kernel history.

### The five still assert where the host is capable

On my host (kernel `7.0.0-38-generic`, ext4, target tree on `/workspace`) the suite ran all ten:
`10 passed; 0 failed`, and not one `SKIP` line. The five gated tests did their work: the 4 MiB
`out.bin` restored with the same bytes and mode, the refused record write that keeps the hit, the
refused claim that runs the command natively and moves no hit counter, the uncleared claim across
five processes, and `always` keeping its documented hit while `auto` honours the stamp.

### The skip is narrow, and I watched it fire

I mounted an overlayfs over `CARGO_TARGET_TMPDIR` in a private mount namespace and ran the same
test binary there. Exactly the five named tests printed
`RESULT <test> SKIP: this host cannot verify an output filesystem identity`; the other five ran
and passed; exit status 0. So the gate does not fire on a capable host, and where it fires it
stops only tests whose property the fail-closed contract forbids the host to exercise.

### B34 — a green run no longer says the five ran. **Non-blocking, open.**

In that lab run the harness printed `test result: ok. 10 passed; 0 failed` — the same line a
fully capable host prints. Only the `RESULT … SKIP` lines distinguish the two. The workspace step
(`ci.yml` line 52) runs `cargo test --workspace -- --nocapture` and reads no SKIP line; the one
explicit SKIP guard in CI is `RESULT sandbox SKIP` for `linux_integration` (`ci.yml` 114). State
in the record that the 22.04 leg now reports five skips, or add a count. This is not a masked
failure: the gate is the admission condition, so a host that could fail cannot skip. The one
narrow risk is a test filesystem that becomes unsupported — the target tmpdir moving to overlay,
for example — and five assertions leave without a red check.

### CI now agrees with the fix

At `b2f313d` four checks were red: `verify (ubuntu-22.04)` and the three `ubuntu-22.04 / …` matrix
legs. Every `ubuntu-24.04` leg was green at the same commit and ran the same five tests, so that
leg's kernel is capable and the five still run in CI. At `e66aa11` all twenty-one checks are
green, including `verify (ubuntu-22.04)`, `verify (ubuntu-24.04)`, `validate` and the Phase 11
legs.

### Verdict

**My clearance for `b2f313d` carries to `e66aa11`.** The commit changes no code that clearance
rests on, no admission rule, no guard, no threshold and no number, and no sentence of the record.
It stops an incapable host from asserting a hit the fail-closed contract forbids there, and it
does so with the predicate the product itself uses.

**Verdict for `e66aa11`: ACCEPT. Merge clearance stands, unchanged from §46.**

| item | state |
| --- | --- |
| **B19, B28, B29, B30** | unchanged — CLOSED |
| **B31, B32, B33** | unchanged — new at `b2f313d`, non-blocking, record text only |
| **B34** | new, non-blocking — a run summary cannot tell ten executed tests from five executed and five skipped |

Nothing here blocks a merge. B34 is a note about what a green CI leg now means, not a defect in
the gate.
