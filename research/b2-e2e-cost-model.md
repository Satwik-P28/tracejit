# B2 — A realistic end-to-end workload and the full cost model

Status: research record, revision 1. Branch `research/b2-e2e-cost-model`, based on `main`
`ed18578deda93217b4bb9794b97a0a903f4eb31a`. No product code, guard, cache or harness is
changed. One cheap measurement campaign was run (host M2, §8); no long campaign was run, because
this host has no Rust toolchain and therefore no `tracejit` binary. Every product-side number in
this record is either read from committed evidence (with commit and digest) or marked unknown.

Question: what does one realistic tracejit workload and its complete cost look like, and which
cost terms do the current microbenchmarks hide?

## 1. Evidence base

| id | what | commit | digest / detail |
| --- | --- | --- | --- |
| E1 | Phase AA corpus results, 59 workloads × 3 policies = 177 rows, 20 timed rows, 19 with a per-stage breakdown | results produced at `0c8f0d401b2396994016f2bd27a31e3e6dc12e9d`; read at `ed18578` | `benchmarks/results/phaseaa/results.json` sha256 `9fa3e85f68b4acce5a95b9d780384e584ff0dced01da2c4c63b741087a4b2773`; environment `benchmarks/results/phaseaa/environment.json` sha256 `2705221670b3eb7d876db15e700eada332099f4ec37747d4e7a69c1cc29ead6e` |
| E1 host | host A: AMD EPYC 7003 (Milan), 2 logical vCPU, 4 GiB, Ubuntu 24.04.5, kernel 6.1.102, ext4, glibc 2.39-0ubuntu8.12, no Landlock, `perf` absent, package cache warm only | — | `environment.json` → `cpu`, `kernel`, `filesystem`, `libc`, `hardware_counters`, `page_cache_control` |
| E1 binary | `tracejit 0.2.0-beta.1`, release build | — | sha256 `7b79883f92a5721c830d697622a35ac66c6e128c9847c793194abb67431a1bda` |
| E2 | harness: `time_workload` (timed arms, session model, break-even), `phase_probe` (per-stage probe) | `ed18578` | `benchmarks/realworld_v2/runner.py` sha256 `10f22dd31e278335f64cd3a04ef211fde904662b8a62bb1ae659daddba8b67d6` |
| E3 | corpus definition, 59 workloads, 12 families, three splits | `ed18578` | `benchmarks/realworld_v2/corpus.py` sha256 `3650df662916e39f001b7200013adb55304f6f39c017e240e6402d20039d8d94` |
| E4 | warm-hit phase profile, restore-intent fix, persistence cost | Phase AB, host A | `docs/HIT_OVERHEAD_PROFILE.md` |
| E5 | verified-replay floor, 100 MiB cases, copy/read/fsync bounds | Phase AE, host A | `docs/VALIDATED_REPLAY_PERFORMANCE.md`, `benchmarks/results/phaseae/replay_profile.json` |
| E6 | session-level build economics on Lua 5.4.6 (32 TUs) | Phase AB, host A | `docs/OUTPUT_INTEGRITY_ECONOMICS.md` |
| E7 | mixed 24-step session, admission policies | Phase AD, host A | `docs/ECONOMIC_ADMISSION.md` |
| E8 | Firebuild 0.8.2 and 0.8.6.2, configs and measured digests | Phase AE, host A | `docs/PHASE_AE_REPORT.md` §4, `docs/FIREBUILD_COMPARISON.md` |
| E9 | identity = executable hash + argv + cwd + environment + runtime identity + contract; inputs are guards, not key | `ed18578` | `crates/tracejit-core/src/lib.rs:1652-1674`; `crates/tracejit-cache/src/lib.rs:184-188` |
| E10 | measured probe on host M2 (this session) | run at `ed18578`, script sha256 `f3ddeb5eaaa766c0cbc607c97a7ccb74e54ec45bea062b504f899b32d79298d6`, power script `d882e002b9f02894450e1d47cc95561c32c52e2bde1cede4a9827ec4b0b66f3a` | §8 |

Host M2 (this session, E10): Intel Xeon E-2386G @ 3.50 GHz, 2 vCPU, 4,004,696 kB RAM, kernel
`7.0.0-38-generic`, glibc 2.39, gcc 13.3.0, gzip 1.12, bzip2 1.0.8, Python 3.12.3, workspace on
**overlayfs**, non-root, no `cargo`/`rustc`, no `firebuild`, no `perf`, frequency governor
unreadable. Host A and host M2 are different machines; absolute milliseconds are never pooled.

## 2. The workload family

The microbenchmark unit is "one command, repeated on unchanged inputs". The realistic unit is a
**revision session**: one workspace, one cache, a fixed command mix, and changes that arrive on a
schedule. Two profiles are defined. Both are deterministic given the seed, and both are built
from commands the corpus has already shown to be eligible.

### 2.1 W1 `rebuild-32` (primary profile)

One session = 33 invocations: 32 × `gcc -O2 -Wall -I<inc> -c tu_<i>.c -o tu_<i>.o`
(`i = 1..32`) then 1 × `ar rcs libapp.a tu_*.o`. Source tree is the pinned Lua 5.4.6 tarball
used by E6, so the compressor/compiler physics is real, not generated.

Campaign: 30 sessions back to back (`s = 1..30`), one workspace and one cache reused throughout.
`gcc` is invoked 32 times per session *from the same cwd*, so the identity (E9) is stable.

Change schedule, fixed before any measurement:

| event | sessions | identities affected | class of the next invocation |
| --- | --- | --- | --- |
| first run of every identity | `s = 1` | 33 | COLD |
| one `tu_<i>.c` edited (one line) | `s % 3 == 0` → 10 sessions | 1 | NEAR (deopt, retrace) |
| shared header edited | `s ∈ {10, 20}` | 32 | INVALID (deopt, retrace) |
| no change | the other 17 sessions | 0 | REPEAT (hit) |

Resulting class histogram over 30 × 33 = 990 invocations: **COLD 33 (3.3 %), NEAR 10 (1.0 %),
INVALID 64 (6.5 %), REPEAT 883 (89.2 %), REFUSE 0**. Declaration order matters: at `s = 30` both
schedules fire, and the single-TU edit is charged as NEAR.

A NEAR or INVALID invocation is **not** a cache-key miss (E9): inputs are guards. It costs a
lookup, a failing guard pass, a fresh trace and a native execution. Section 3 keeps that distinct
from COLD, because the two have different costs.

### 2.2 W2 `mixed-24` (secondary profile, measured precedent)

The 24-step mixed session of E7: 5 × `bzip2 -9` (2 MiB, output deleted), 6 × `gzip -9 -n -c`
(256 KiB text), 4 × `sha256sum`, 3 × `sed` (200k lines), 3 × `gzip` with a changed input, 2 × a
clock-reading command, 1 × one-shot `bzip2`. Class histogram under admission `always`, as
measured: **HIT 14 (58 %), REFUSE 2 (8 %), NEAR 3 (12.5 %), COLD/one-shot 5 (21 %)**. Measured
totals on host A: direct 1,638.8 / 1,564.1 ms; `always` 1,229.3 / 1,240.2; `auto` 1,284.7 /
1,292.3; retrospective oracle 653.5 / 631.0. These are the sanity targets a new harness must
reproduce before it is trusted on W1.

### 2.3 Size and distribution, stated once

- 30 sessions × 33 invocations = **990 invocations per arm per W1 campaign**; 3 campaigns per
  cell (3 seeds) = 2,970.
- Command mix: 32 compiles + 1 archiver per session (97 % compile, 3 % link/archive).
- Input sizes: Lua 5.4.6 sources (largest TU reads 2.9 MB of dependencies per E1 `gcc-cc-heavy-tu`
  → 2.87 MB cache entry), 4.7 MB total cache per build (E1 rows `zlib-compile-*`,
  `gcc-noopt-compile`).
- Eligibility profile: W1 needs the `compiler-runtime-v1` contract (17/49 eligible strict-A/contract
  rows, 0.347, E1 `results.md` §Eligibility). Under strict native, 1/49 = **0.020**, so a strict
  native W1 is 0 % hits and is reported as a negative control, not as a speedup.
- Strict-native realism check: of 177 attempted cells in E1, **129 were refused** and only 28
  ever reused (E1 `results.json`). A realistic strict-native session is therefore dominated by
  refusal, not by reuse. W2 and W1 both need the contract tier to have anything to measure.

## 3. The complete cost model

Notation: one invocation of one identity. `D` = native direct cost. `C` = cold traced cost.
`H` = hit cost. `M` = near-miss / invalidated cost. `X` = refusal cost. All in ms of wall clock
measured from an external clock around the whole process, as a user pays it.

### 3.1 Terms, each with a measurement status

| # | term | definition | status | evidence |
| --- | --- | --- | --- | --- |
| T1 | `L` launch | process creation, dynamic linking, clap parse, version floor | **measured** | `/bin/true` via `subprocess` 0.358 ms median on M2 (E10); `tracejit --version` 2.3–2.9 ms on host A (E4 §1) |
| T2 | `K` identity | argv/cwd/env/runtime-identity hashing, executable hash | **measured** | 0.60 ms median over 19 rows (E1 stages `identity_prepare_ns`) |
| T3 | `O` cache open | SQLite open + schema check | **measured** | 0.27 + 0.44 = 0.71 ms median (E1) |
| T4 | `Q` lookup | candidate query | **measured** | 0.60 ms median (E1) |
| T5 | `DC` decode | record decode | **measured** | 0.63 ms median (E1) |
| T6 | `G` guard validation | re-hash and compare every recorded observation | **measured**, size-dependent | 6.83 ms median, 1.20–80.07 ms range (E1); 85 % of a gcc hit (E4 §1); 39 ms per 100 MiB input at ≈2.54 GiB/s (E5 §1) |
| T7 | `R_file` restore files | stage, verify, back up, rename, `fsync` intent | **measured** | 2.27 ms median (E1); ≈10 ms per 2.8 MB output (E5); 100 MiB write + `fdatasync` 269.5 ms median on M2 overlayfs (E10) |
| T8 | `PR` present stdout | write cached bytes to the caller's descriptor | **measured**, output-bound | 0.08 ms median for small captures (E1); 57.5 ms for a 100 MiB stdout (E5) |
| T9 | `PE` decision persist | durable write of the record's decision | **measured**, once per record lifetime | 4.57 ms on the first hit, 0 on a steady-state hit (E4 §3); 6.04 ms median inside the instrumented probe (E1) |
| T10 | `TR` trace | ptrace stops, syscall capture, effect model, CAS writes, SQLite insert, all of the native run | **derived only** | `C − D`; affine fit below. Never decomposed. **Unknown** as separate terms |
| T11 | `AD` admission | the pre-trace economic decision and its sample bookkeeping | **measured** at session level only | `auto` 1,284.7 vs oracle 653.5 ms, E7 §3 |
| T12 | `D` native | the command run directly | **measured** per row | E1 `direct.median_ns` |
| T13 | `X` refusal | trace attempt reaches `UNKNOWN`/`Nondeterministic`, then the native run | **unknown** | census records the decision, not a cost (E1 `decisions`, `docs/REALISTIC_SESSION_BENCHMARKS.md` §1) |
| T14 | `M` near-miss | lookup + partial guard pass + full trace + native run + new candidate insert | **partially**: counted, not timed | `deoptimised_after_mutation` is a boolean in E1; E6 row "shared header edit" 16.1 s vs 7.76 s make |
| T15 | `EV` eviction | 9th distinct input version of one identity evicts the oldest record | **structural, unmeasured** | `DEFAULT_MAX_CANDIDATES_PER_IDENTITY = 8` (`crates/tracejit-cache/src/lib.rs:188`) |
| T16 | `CD` cwd split | same command from a different directory is a different identity | **structural, unmeasured** | `crates/tracejit-core/src/lib.rs:1656` |
| T17 | `CS` cache growth | SQLite and CAS size, page-cache pressure, no eviction policy | **footprint measured, cost unknown** | 0.09–4.66 MB per record (E1 `cache_storage_bytes`); E5 floor analysis |
| T18 | `HZ` harness | twin clone, output deletion, prestate scan, stdout SHA-256, decision parse, prime + calibration + 2 warm-ups | **measured here**, excluded from every published number | §4, `runner.py:822-1045` |

### 3.2 Per-invocation costs

```
COLD      C = L + K + O + TR + PE + D
REPEAT    H = L + K + O + Q + DC + G + R_file + PR + PE(first hit only)
NEAR/INV  M = L + K + O + Q + G_until_first_failure + TR + PE + D
REFUSE    X = L + K + O + Q + G? + TR_until_refusal + D          (unknown split)
```

Session cost for a campaign with classes `n_C, n_H, n_M, n_X`:

```
W = n_C·C + n_H·H + n_M·M + n_X·X + Σ_events HZ_event + growth term
```

Full-cost identity, the thing a complete model must close:

```
W_total = trace + admission + lookup + validation + restoration + invalidation + eviction
        + cwd splits + cache growth + refusal + harness/workflow overhead + native work
```

### 3.3 What the committed numbers already say

Reproducible from `benchmarks/results/phaseaa/results.json` (20 timed rows, E1):

| quantity | value | method |
| --- | --- | --- |
| rows that are net losses vs native | **14 of 20** (`loss`), 1 `marginal_win`, 1 `indistinguishable`, 4 `clear_win` | `timing.assessment` count |
| median `C − D` | **51.55 ms** | per-row `cold − direct` medians |
| median `H − D` | **13.24 ms** | per-row `warm − direct` medians |
| rows where `H < D` | **6 of 20** | per-row comparison |
| fit `C = a + b·D` | **a = 95.93 ms, b = 1.119, R² = 0.871** | ordinary least squares over the 20 rows |
| fit `H = a + b·D` | **a = 38.18 ms, b = 0.048, R² = 0.097** | same |

Three consequences.

1. **Cold cost is affine in `D` with a large constant, not a percentage.** `C ≈ 96 ms + 1.12·D`
   on host A. The often-quoted "cold premium is 8–15 % of `D`" (`docs/ECONOMIC_ADMISSION.md` §2,
   `docs/ARTIFACT_BENCHMARKS.md` §3.4) is true only where `D ≫ 96 ms` — the 1–100 MiB
   compression rows. For a 6 ms `gzip -c` it is +550 % (E1: `D = 6.19`, `C = 40.18`).
2. **Hit cost is nearly independent of `D`.** `H ≈ 38 ms + 0.05·D` is a floor, not a
   proportional cost. Any command cheaper than ≈40 ms loses on a hit. That is why 14 of 20 timed
   rows are losses and **14 of 20** have `break_even_repeats = null`: there is no repeat count
   that repays a hit slower than the command.
3. **The integer break-even hides a cliff.** `gcc-noopt-compile` has `D = 73.28`, `H = 70.98`,
   `C = 365.46` → `n* = 128`. A 32-TU build gives each identity 30 observations in W1, so that
   row *never* repays inside the campaign, while the same table shows `n* = 1` next to it. A
   single `n*` column makes both look like "caching works".

## 4. Hidden bottlenecks, and why each is invisible today

**B1 — The constant in `C`.** The tracer's fixed cost (≈96 ms on host A) is invisible because
break-even is published as `ceil((C−D)/(D−H))` per row and the premium is summarised as a
percentage of `D`. Every headline row has large `D`, where the constant is a rounding error. It
dominates exactly the short, frequent commands that a real session is made of.

**B2 — Refusal cost (`X`).** Invisible because a refused row is never timed: `time_workload`
returns `not_eligible_for_timing` before any clock starts (`runner.py:822-1045`), and the census
records decisions only. Yet 129 of 177 E1 cells are refusals. A user's session pays for the trace
attempt *and* the native run on every refusal, and that number appears nowhere.

**B3 — Admission cost.** The timed arm always passes `--admission always`
(`runner.py:305-310`), so the measured hit is the hit *without* the economic layer's extra
direct sample and bookkeeping. The default `auto` policy is measured only in a 24-step session
(E7), never on the 59-workload corpus. A session total from the corpus is therefore an `always`
total, which is not the default user experience.

**B4 — Harness work that the published number excludes.** Before `reps` timed samples, the
harness runs: 1 native reference, 1 prime trace, 1 calibration trace, 2 warm-ups per arm
(`runner.py:822-1045`). Per sample it also deletes declared outputs, scans pre-state metadata,
hashes stdout, and parses the decision — all outside the clock. The session model
`C + (R−1)·H` (`runner.py:~1013`) contains none of the four setup invocations, so an
end-to-end session built from it understates the real user's time by those invocations plus the
per-sample bookkeeping. Measured on M2: a `sh -c` wrapper adds 0.29–0.44 ms and a two-stage
pipeline adds 0.81 ms per invocation (E10), none of which the harness's direct-argv timing sees.

**B5 — Guard cost scales with dependency bytes, not with command cost.** A gcc hit spends
50–80 ms in `guard_validation_ns` while `D` is 73–611 ms (E1 rows `zlib-compile-*`,
`gcc-*`); 107 MB is hashed per hit, 66 MB of it the same compiler image under three guard kinds
(E4 §5). Invisible because the per-stage probe is reported per workload and no cross-row law is
fitted: "the hit floor is ~11 ms" and "a gcc hit costs 70 ms" are both true and neither is
written down as one function of dependency bytes.

**B6 — The per-stage probe cannot be reconciled with the hit it claims to explain.** It runs
with `TRACEJIT_PHASE_TIMING=1`, which is hashed into the identity, so it is a different identity
from the timed arm; and it reports `decision_persist_ns` (3.0–26.1 ms) on a "hit" that
steady-state skips (E4 §3). Its stage sums are therefore both above the timed `H` (sed: 24.5 vs
79.9; readelf: 28.2 vs 16.1 — opposite signs) and below it. One of 20 rows (`gcc-cc-heavy-tu`,
the second most expensive row) has no breakdown at all because the instrumented run lost its
hit. So "which stage is the bottleneck" cannot be answered from this file for the rows that
matter.

**B7 — Restoration is charged or skipped by fixture accident.** The harness deletes declared
outputs before every timed sample (`runner.py:314-327`), so every file-output hit pays the full
restore path, including a durable intent and `fsync` (`docs/HIT_OVERHEAD_PROFILE.md` §2). A real
session that keeps its outputs pays nothing there but pays instead in the *next* command's guards,
because the restored file's recorded mtime and atime are stale. Both directions are real and the
harness measures only the first. The withdrawn destination-match "skip" study is the same effect
seen from the other side (`BENCHMARKS.md`, Phase AA §3 step 8).

**B8 — State the corpus never reaches.** One process, one cwd, one cache, no concurrent writer,
no cache growth past 4.7 MB, no 9th candidate version for one identity. Identity contains the
cwd (E9), the cache directory is hashed into the identity (`docs/BENCHMARK_COVERAGE_MATRIX.md`
§6), and only 8 candidates are retained per identity (E9,
`crates/tracejit-cache/src/lib.rs:188`). None of these has a measured cost; each turns a repeat
into a cold trace in a real workflow.

**B9 — Machine noise sets the resolution.** Measured on M2: 40 paired runs of byte-identical
inputs gave a paired-ratio geometric mean of **1.0094** with a 95 % interval **[0.969, 1.055]**,
per-run CV **16.3 %**, worst single pair 1.56 (E10). With that noise, a 5 % effect is detectable
only at n = 40 pairs; 10 % at n = 20; 15 % at n = 10. `corpus.COST_REPS` gives heavy rows
`n = 5` (10 with `--reps-scale 1`), which cannot resolve anything below ≈20 %. Absolute
milliseconds also do not transfer: the same `gzip -6 -c` of 256 KiB text costs 4.34 ms on M2 and
the corpus records 6.19–7.29 ms direct on host A.

**B10 — The refused majority.** 129/177 refused, 1/49 eligible under strict native (E1). A
real session is mostly refusal paths; the benchmark suite is 100 % eligible-by-construction
successes. Any end-to-end claim built from the corpus is a claim about the 2–35 % tail of a real
session, not about the session.

**B11 — Invalidation is counted, not priced.** `deoptimised_after_mutation` is a boolean (E1).
E6 gives one build-level number (shared header edit: 7.76 s make, 16.1 s traced) but no
per-invocation `M`, and no experiment separates "guard fails on the first dependency" from
"guard fails after hashing 80 MB". `M` is the single largest term in W1's INVALID class (64 of
990 invocations), and it is the least measured term in the model.

## 5. Why the current measurements cannot separate these

1. The timed table contains only rows that hit; `X` and `M` are structurally absent (§4 B2, B11).
2. The timed arm pins `--admission always`, so `AD` never appears (B3).
3. The only per-stage instrument changes the identity and reports a write that steady state
   skips, so the stage vector does not add up to the hit it is paired with (B6).
4. `process_startup_ns` is tick-granular (10 ms quantum) and `decision_persist_ns` lies outside
   `runtime_ns`, so no stage percentage may be summed across that boundary
   (`docs/REAL_WORLD_BENCHMARK_PROTOCOL.md` §4.4(3)).
5. Cold samples are unpaired by construction (a cold run needs an empty cache), so `C − D` is
   two independent medians, not a paired difference (same protocol, §4.1).
6. Nothing in the suite changes the cwd, exceeds 8 candidates, grows the cache, or runs two
   processes at once (B8).
7. No hardware counters and no cold page cache; the host cannot drop caches (E1
   `page_cache_control`, `hardware_counters`).
8. Every reported number is a per-command ratio; the session is a model, not a measurement
   (`C + (R−1)·H`), and it is never validated against a measured session total on the same host
   and binary.

## 6. Experiment E2E-1 (design, frozen; another worker can run it)

**Question.** For a revision session, is the complete cost of tracing, admitting, validating,
restoring and invalidating lower than running natively — and in which term does the answer turn?

**Hypotheses and decision rules.** All intervals are paired bootstrap 95 % over session totals.

| id | hypothesis | accept | reject (falsifier) |
| --- | --- | --- | --- |
| H1 | W1 under `compiler-runtime-v1` is faster than native end to end | ratio > 1 with lower bound > 1 | any interval containing 1 |
| H2 | `C = a + b·D` explains cold cost across the 20-row corpus with R² ≥ 0.8 | fit on the campaign's own rows | R² < 0.8 |
| H3 | `M` (deopt) ≥ `C` on the same identity | interval of `M − C` excludes 0 | interval contains 0 |
| H4 | `X` (refusal) is within 20 % of `C` | interval within ±20 % of `C` | outside ±20 % |
| H5 | the cost identity in §3.2 closes within 5 % of measured session wall | residual ≤ 5 % on every session | residual > 5 % on any session |

**Protocol, frozen before data.**

- Seeds: master `20261213`. Per-cell stream = `BLAKE3(master ‖ arm ‖ profile ‖ session_index)`
  first 8 bytes, big-endian, as the Python `random` seed. The schedule in §2.1 is fixed, not
  drawn; the seed only orders the arms inside a pair.
- Repetitions: 30 sessions per campaign (990 invocations), 3 campaigns per cell (3 seeds), which
  is ≥ 40 pairs at the per-invocation level. Justification: measured noise on M2 (§4 B9) makes
  40 pairs the smallest count that resolves 5 %.
- Machine: one Linux x86_64 host, ≥ 4 physical cores recommended, `ext4` (not overlayfs; M2's
  overlayfs gave a 150.8–269.5 ms spread on a 100 MiB `fdatasync`), `perf` optional but recorded
  as present/absent, non-root, page cache warm and said so. Record kernel, CPU model, glibc,
  filesystem, governor, RAM.
- Build: `cargo build --workspace --release` at the campaign commit; record binary sha256, git
  `rev-parse HEAD`, `tracejit doctor` output.
- Workspace: outside `$TMPDIR` (Firebuild refuses cached paths under it), one workspace per arm,
  cloned from a single prepared tree with metadata preserved (the Phase AC fixture rule).
- Outputs: deleted before every invocation in **both** arms, so the pre-state is identical. A
  second arm pair keeps outputs, to price B7.
- Timed region: external `CLOCK_MONOTONIC` around the whole child process, from a small driver
  that does no work between `fork` and `wait` except the clock. The driver's own overhead is
  measured once with `/bin/true` and published.
- Cost classes: every invocation is labelled `COLD`, `REPEAT`, `NEAR`, `INVALID`, `REFUSE` from
  TraceJIT's own `kind`/`cache_decision` plus the schedule, and the label is committed with the
  sample. An unlabelled sample fails the run.

**Arms.**

1. `native` — the same argv, cwd and environment, outputs deleted identically, no tracer, no
   wrapper. This is the fair baseline: same pre-state, same deletion, same external clock.
2. `tj-always` — `tracejit run --admission always`, plain mode (no `--json` inside the timer).
3. `tj-auto` — default policy, to price `AD` (B3).
4. `firebuild-0862-default` and `firebuild-0862-tuned` — 0.8.6.2, own `$HOME`, own cache,
   `processes.skip_cache` cleared in the tuned arm only, statistics read from a separate untimed
   run, workspace outside `$TMPDIR`. 0.8.2 as a secondary arm for the version-specific
   timestamp refusal.
5. `oracle` — retrospective: a hit only where one was actually produced, direct elsewhere. Bound,
   never a target.

A fair Firebuild comparison must satisfy all of: same pre-state bytes, same output deletion,
same external clock, same workspace filesystem, no statistics inside the timed region, both
configurations reported, and **applicability reported separately from speed** — where only one
engine reuses, the row is an applicability statement, not a performance comparison (E8 §5).

**Measurements per invocation.** external wall; `kind`, `cache_decision`, `classification`,
`decision_reason`; class label; output byte digest; exit status; workspace digest from the
independent oracle; for traced arms, `TRACEJIT_PHASE_TIMING` in a *separate* probe pass (never
inside the timed campaign) with its own cache, so the identity change of B6 is paid outside the
headline.

**Artifacts.** `research/b2/e2e/raw/<arm>/<profile>/<seed>.jsonl` (one line per invocation, all
fields), `sessions.json`, `fit.json`, `identity.json` (cost-identity residuals), `provenance.json`
(binary sha256, commit, kernel, cpu, fs, glibc, seeds, script sha256, digest of every input
tree). Total size estimate: 990 invocations × 5 arms × 3 seeds ≈ 15 k lines, < 20 MB.

**Analysis.** Per class: median and CI of `D`, `C`, `H`, `M`, `X`; the affine fits of H2;
per-session total ratio native vs each arm; residual of the §3.2 identity; the B9 power table
recomputed on the campaign's own noise. Report every refusal and every lost hit; no row is
filtered.

**Stop conditions.** If fewer than 3 campaigns per cell complete, no claim. If any arm has an
unlabelled invocation, the campaign is void. If the host lacks a contract-eligible libc
(`allocator-entropy-v1` is build-specific), W1 runs on `compiler-runtime-v1` only and the strict
native cell is a negative control. If the cost identity residual exceeds 5 % on any session, H5 is
rejected and the residual term is reported rather than hidden.

**Cost.** ≈ 15 k invocations; at the E1 command mix this is roughly 2–3 hours of single-core
wall time per arm (W1 sessions are dominated by gcc at 0.6 s × 32). Under the zero-spend rule it
runs on the research host, not paid compute.

## 7. The cheapest falsification experiment

One identity, two runs, three samples each, on host A's class of machine:

```
cache=/tmp/e2e/c; rm -rf /tmp/e2e; mkdir -p /tmp/e2e/ws
# cold: D, C ; hit: H ; near: M ; refuse: X
```

1. `D`: run the command natively 3× (`gzip -6 -n -c 256 KiB text`).
2. `C`: run traced with an empty cache 3×.
3. `H`: run traced again 3× (same workspace, outputs kept).
4. `M`: edit one byte of the input, run traced 3×.
5. `X`: wrap a clock-reading command, run 3×.

It falsifies the two load-bearing claims of this record in under a minute: that `H` is a floor
independent of `D` (H2's slope ≈ 0) and that `M > C` (H3). If `H` tracks `D` instead, §3.3 is
wrong and the losses in the corpus are an artefact of specific workloads. If `M < C`, the model's
largest W1 term is overpriced. Nothing here needs a long campaign.

## 8. Measurements taken this session (host M2)

Script sha256 in E10. Method: `subprocess.run` from Python, external `perf_counter_ns` around the
whole child, 3 warm-ups excluded, medians over the stated n; workspace on overlayfs; page cache
warm. These are **native-side** numbers only: there is no `tracejit` binary here.

| id | what | result |
| --- | --- | --- |
| M1 | process floor, `/bin/true`, no capture | median 0.358 ms, min 0.321, p95 0.492, n = 100 |
| M1′ | process floor, `/bin/true`, captured | median 0.388 ms, min 0.361, p95 0.442, n = 100 |
| M1″ | `/usr/bin/python3 -c pass` | median 12.116 ms, n = 30 |
| M2 | `gzip -6 -n -c` 256 KiB text | median **4.34** ms, min 4.15, p95 4.94, n = 20 |
| M2′ | `gzip -9 -n -c` 10 MiB text | median **443.48** ms, min 437.88, n = 7 |
| M3 | `sha256sum` 10 MiB | median **5.32** ms, p95 7.12, n = 10 |
| M4 | `sed` 200k lines → stdout | median **28.55** ms, p95 46.83, n = 10 |
| M5 | `gcc -O2 -c` 400-function generated TU | median **226.36** ms, n = 10 |
| M6 | 100 MiB write + `fdatasync` | median **269.5** ms, min 150.8, n = 5; reflink **unsupported** |
| M7 | shell wrapper overhead, same command | direct 4.37; `sh -c exec` 4.663; `sh -c` 4.806; `sh -c 'gzip \| wc -c'` 5.178 ms (n = 20 each) |
| M8 | paired noise, 40 pairs, byte-identical inputs | ratio geomean **1.0094**, 95 % CI **[0.969, 1.055]**, per-run CV 16.3 %, worst pair 1.56 |
| M9 | detection power from M8 by resampling | 15 % at n = 10; 10 % at n = 20; 5 % at n = 40 (5 % at n = 20 not detected) |

Reading of M1 vs E4: the process floor on M2 is 0.358 ms while `tracejit --version` costs
2.3–2.9 ms on host A. The product's own launch floor is therefore 6–8× the operating system's,
and a 4.3 ms `gzip` (M2) is the same size as the launch floor. That is the mechanism behind B1
and B9, measured rather than assumed.

What these numbers do **not** establish: nothing about TraceJIT's own `L, K, G, R, PE, TR`. They
are one host, warm cache, overlayfs, no counters, no pinned frequency.

## 9. Unknowns this record does not close

1. `TR` (trace) split into ptrace stop overhead, hashing, CAS write and SQLite insert. Derived
   only from `C − D`.
2. `X` (refusal) cost, though it is the majority class of a strict-native session.
3. `M` (near-miss) cost separated from `C`.
4. Eviction (`EV`), cwd splits (`CD`) and cache growth (`CS`) costs.
5. Any cost on a machine with hardware counters, a cold page cache, or more than 2 vCPUs.
6. Whether `H`'s constant is the same on the current `0.3.0-beta.1` line as on the `0.2.0-beta.1`
   binary E1 used. The permission layer added +0.7 ms (filter) and +1.2 ms (output) per hit at
   its implementation revision (`PROJECT_STATE.md`, P0-F1 Phase D), measured on another host.

## 10. Reproduction of this record

Every derived number in §3.3 comes from one command:

```bash
python3 - <<'PY'
import json, statistics
d = json.load(open("benchmarks/results/phaseaa/results.json"))
rows = [r for r in d["workloads"] if (r.get("timing") or {}).get("status") == "measured"]
D = [r["timing"]["direct"]["median_ns"]/1e6 for r in rows]
H = [r["timing"]["warm"]["median_ns"]/1e6 for r in rows]
C = [r["timing"]["cold"]["median_ns"]/1e6 for r in rows]
def fit(xs, ys):
    n = len(xs); mx = sum(xs)/n; my = sum(ys)/n
    b = sum((x-mx)*(y-my) for x, y in zip(xs, ys)) / sum((x-mx)**2 for x in xs)
    a = my - b*mx
    ss = sum((y-my)**2 for y in ys); res = sum((y-(a+b*x))**2 for x, y in zip(xs, ys))
    return a, b, 1 - res/ss
for name, ys in (("C", C), ("H", H)):
    print(name, [round(v, 4) for v in fit(D, ys)])
    # printed: C [95.9286, 1.1186, 0.871]   H [38.1779, 0.0478, 0.0966]
print("H<D", sum(1 for x, y in zip(D, H) if y < x), "of", len(D))
print("null break_even", sum(1 for r in rows if r["timing"].get("break_even_repeats") is None), "of", len(rows))
PY
```

Digest of the file it reads: `9fa3e85f68b4acce5a95b9d780384e584ff0dced01da2c4c63b741087a4b2773`.
The M1–M9 campaign's script is not committed (a scratch file); its method, parameters and every
result are in §8, and the exact script is reproducible from that description in under 40 lines.

## 11. Decisions the owner may need to make

1. Whether the permission-layer hit-cost delta (`+0.7 / +1.2 ms`) should be re-measured on the
   release line before any end-to-end claim is made.
2. Whether refusal cost (`X`) is worth a dedicated measurement. It is the majority class and the
   least characterised.
3. Whether a session-level experiment (E2E-1) is authorised at all, or whether the corpus stays
   the only public evidence.

No merge, no release and no product change is proposed by this record.
