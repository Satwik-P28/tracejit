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
* Whether the 2× extrapolation band stays (D4), and whether a research record may pin a behaviour with
  a unit test that no measurement supports.
