# TJ-ALG-002 independent design review

Status: read-only design review. This is not execution approval. Execution needs separate
clearance.

Reviewed on 2026-12-15:

- Author branch `research/tj-alg-002` at `9096ac49cfb47c26f6a9d648bf15f1b2d52ae1fa` (draft PR
  #116), files `research/tj-alg-002/PROTOCOL.md` and `research/tj-alg-002/FEASIBILITY.md`.
- Screening branch `research/tj-alg-001` at `194e12597893a46509c8b225b1817db63d966dc6` (draft PR
  #115), `SCREEN.md`, `DIAGNOSTIC.md` and `evidence/diagnostic.json`.
- `main` at `7e752ac9ea4960043131505177c896fd433ade2b`.
- `research/tj-host-001/HOST-OPTIONS.md` at `c7c7a8f23f8bb1d8cbcdf4299c5b76a7c15ad7c6` on branch
  `research/tj-host-001` (PR #114).
- `FREEZE.md`, `STATE.md`, `PROTOCOL.md`, `READINESS.md` under `research/tj-e001/` at
  `6eaccddc1defdf69c32fa0ff9ae6bbf4ae8e8fe4` on branch
  `research/tj-e001-eligibility-weighted-economics` (PR #83).

Provenance note: `FREEZE.md` and `research/tj-e001/` are not on `main` at `7e752ac`; they are on
the frozen TJ-E001 branch head above. The reviewed protocol and feasibility record state this
correctly (`PROTOCOL.md` §0; `FEASIBILITY.md` opening list). They were read from the frozen branch
for this review. Nothing under `research/tj-e001/` or `research/tj-host-001/` was changed.

Read-only checks for this review: host facts and tool versions only. No workload, benchmark, pilot,
input materialisation, build or engine test was run. Spend was zero. No dependency was added.

---

## 1. Fixed requirements

| # | Requirement | Verdict | Evidence or violation |
| ---: | --- | --- | --- |
| 1 | Three deterministic two-stage workloads: compression, compilation, file transformation, each with exact commands, inputs and sizes | **PASS** (minor freeze gap) | `PROTOCOL.md` §3.1–§3.4 define the shared workspace, generated inputs, exact stage commands and sizes: compression input 8,388,608 bytes (§3.2), `unit.c` 262,144 bytes and 12 stubs (§3.3), transform input 16,777,216 bytes (§3.4). Seeds and deterministic templates are fixed. Caveat: some auxiliary or output sizes are still approximate or unverified: "about 8 MiB" (`PROTOCOL.md:228`), "about 200 bytes each" and "well under 8 MiB" (`PROTOCOL.md:248-249`). These must be frozen exactly before a run. |
| 2 | Three baselines: native, current whole-command TraceJIT reuse, conventional explicit stage caching; each with exact invocation and cost model | **PASS** (with baseline caveat) | Baselines are in `PROTOCOL.md` §5.1 (native), §5.2 (current whole-command TraceJIT), §5.3 (handwritten explicit stage cache), with cost models in §4 (`PROTOCOL.md:313-326`) and §5.1–§5.3. Caveat: `T_hand` at `PROTOCOL.md:317` and `:404` omits the driver-overhead symbol `d` that `D_i` includes; the timed wall-clock metric still captures it. The handwritten arm uses POSIX shell plus `sha256sum`, while the candidate uses in-process BLAKE3, so it is not shown to be the strongest possible conventional cache. |
| 3 | Candidate: restricted child-stage reuse only | **PASS** | `PROTOCOL.md` §5.4 ("Candidate — restricted child-stage reuse only", lines 410–451). Restriction 1 reuses only producer child stage A; stage B, the driver and the outer process run natively; no whole-command reuse, partial execution, admission optimisation or guard weakening. Restrictions 2–5 require observed closure, synchronous full guard validation before exposure, fail-closed behaviour and preserved ordering. |
| 4 | Twelve paired sessions per workload covering cold, warm and invalidated states, with the invalidation trigger named per workload | **PASS** | `PROTOCOL.md` §6.1 and §7.1: 12 paired sessions per workload, each with 12 invocations (1 cold, 8 warm, 1 invalidated, 2 warm after recovery), all four arms paired on the same session index, workspace, parameters and mutation (§7.1–§7.2). Triggers are named in §3.2 (flip one byte at offset 4,194,304; restore atime/mtime), §3.3 (change one digit in `unit.c`; restore atime/mtime) and §3.4 (flip one byte at offset 8,388,608; restore atime/mtime). |
| 5 | Primary metric: total session wall time including capture, validation, lookup, storage and replay | **PASS** | `PROTOCOL.md` §1 lines 82–90, §7.3 lines 560–578 and §8 lines 588–597. The timer starts before spawning the arm and stops after the process tree is reaped and durable writes complete. The sum over all 12 invocations includes capture, tracing, validation, lookup, storage, replay, restore, stage B, driver and engine startup. Only harness reset, mutation, fresh oracle and comparison are outside the timed region. |
| 6 | Acceptance: at least 20 percent reduction against the strongest applicable baseline on at least two of the three workloads | **PASS** | `PROTOCOL.md` §6.1 lines 466–471, §6.2 lines 491–496, §6.3 lines 510–512. `R_w = median_s(1 - T_candidate / T_strongest)`, acceptance is `R_w >= 0.20` with bootstrap 95 % CI lower bound > 0 on at least 2 of 3 workloads, in primary and drift-sensitivity analyses. The strongest baseline is the lowest median total session time among baselines that pass correctness, ties by lower mean. |
| 7 | Correctness: exact native-equivalent observable results in every tested case | **FAIL** | `PROTOCOL.md` §9.1 lines 599–612 and §1 lines 76–80 exclude wall-clock modification time from native comparison: restored files keep the recorded mtime and are checked against the record, not the fresh native run. The project itself calls recorded metadata restoration observable and a known correctness boundary (`docs/FINAL_CORRECTNESS_CONTRACT.md` §8 and §11.2; `docs/OUTPUT_RESTORE_SEMANTICS.md` §3). Output file content, size, type, mode, owner/group, stdout, stderr and status are compared, but literal native-equivalent metadata is not. File-output workloads (compilation and transform) therefore accept an observable difference by design. |
| 8 | Failure conditions: verified correctness discrepancy, inability to establish child effect closure, failure to preserve observable ordering, insufficient economic improvement | **PASS** | `PROTOCOL.md` §11 lines 676–699 lists all four conditions (items 1–4), plus protocol violations (item 5). Caveat: §10.1 lines 652–655 suggests one workload's closure failure may only prevent that workload from contributing, while §6.3 line 519 and §11 item 2 make a closure failure for a workload fatal. Clarify the scope before freeze. |

---

## 2. Scientific judgement

### 2.1 Separation from ordinary memoisation: **No, the protocol does not separate them**

The protocol does not separate TraceJIT's observation-derived child-stage mechanism from ordinary
memoisation in its timed economic test. A passing economic result can be explained by conventional
child-stage caching with a cheaper implementation.

The timed schedule in §7.1 applies no hidden-input probe and no undeclared-input change. On all 12
invocations, the handwritten explicit stage cache and the candidate have the same logical reuse
pattern: cold miss, eight warm hits, one invalidated miss, two warm hits. Both validate the input
and cached output, both replay or restore stage A, and both always run stage B. The only timed
difference is implementation overhead: the candidate uses automatic tracing, TraceJIT engine
fixed costs and in-process BLAKE3, while the handwritten arm uses a shell script and `sha256sum`.
A 20 % win over that handwritten arm would show that the candidate's implementation is faster
than the shell arm, not that child-stage reuse is a distinct mechanism from ordinary caching. A
compiled ordinary cache using BLAKE3 could remove that implementation gap.

The separation tests S1–S5 do not repair this:

- S1 (`PROTOCOL.md:106-110`) checks that the candidate derives its key and guards by tracing. That
  checks construction of the record, not that the timed benefit differs from ordinary caching.
- S2 (`PROTOCOL.md:111-115`) includes the handwritten cache as a baseline.
- S3 (`PROTOCOL.md:116-120`) ensures whole-command reuse cannot hit.
- S4 (`PROTOCOL.md:121-134`) and S5 (`PROTOCOL.md:135-143`) are **non-timed** correctness probes.
  They can show that the candidate fails closed on a hidden environment change or nondeterministic
  child while the handwritten declared key serves stale data. That is a correctness difference on
  probes outside the timed metric. It does not make the measured economic reduction attributable
  to the TraceJIT mechanism, because those probes are not in the timed sessions and are expressly
  outside the handwritten baseline's declared contract.

Plain statement: the pilot can produce a negative result showing that automatic closure overhead
does not beat an explicit cache, but it cannot produce a positive result that separates child-stage
reuse from conventional caching. This is the central scientific question, and the design fails it.

### 2.2 Cost model honesty: **mostly honest accounting, but the comparison baseline is not settled**

The accounting of the primary metric is honest. `PROTOCOL.md` §4 defines `D`, `C`, `H` with
validation `V`, restore/replay `R`, lookup/process overhead `O` and residual `E`; traced cold/miss
cost includes trace, capture, classification and store. §5.4 and §7.3 include all lookup, guard,
restore, replay, storage and engine costs. File restore is explicitly inside the timed metric
for both file-output workloads (`PROTOCOL.md` §3.3–§3.4, §5.3–§5.4; `FEASIBILITY.md` §5.3), and
the feasibility record cites the screen's 27.902 ms 16 MiB restore warning. The real engine fixed
costs named in `SCREEN.md` §1 and `DIAGNOSTIC.md` §5 are not hidden: `FEASIBILITY.md` §3.1 and
§5.4 cite the about 11 ms fixed hit cost plus about 6 ms strict hashing, the 2.3–2.9 ms CLI floor,
the 6.90 ms `gzip-6-stdout` wall, and the 63.79 ms `gcc-cc-small-tu` wall with 48.44 ms guard
validation. The protocol also says these numbers are single-host records, not constants for this
pilot, and marks unverified estimates.

Two issues remain. First, the hand baseline cost formula `T_hand` omits `d` (see requirement 2).
Second, calling the shell/`sha256sum` arm the "strongest fair ordinary memoisation baseline" is
not established. Because the comparison is against that arm, a candidate win can be an artifact
of `sha256sum`/shell overhead rather than a property of TraceJIT's mechanism. The timed
wall-clock metric itself is sound; the baseline implementation is not equivalent enough to
attribute the difference.

### 2.3 Pre-registration: **main thresholds yes, decision rule has gaps**

The main thresholds are pre-registered before any run: sessions, invocations, parameter order,
arm order, primary metric, `R_w`, bootstrap resamples and seed, acceptance threshold, strongest
baseline tie rule, 10 % drift probe and sensitivity rule, zero warm whole-command hits, zero
correctness mismatches and whole-command key uniqueness (`PROTOCOL.md` §6.1). §6.3 states bands
for reduction, no difference and worse before execution, and §12 requires a pre-run freeze of the
protocol, fixtures, harness, analysis and binaries. No threshold is set after a run in the design.

However, the decision rule is incomplete in three places that a reviewer should require fixed
before freeze:

1. Per-workload outcome bands leave some results unclassified. `PROTOCOL.md:504-507` calls
   `R_w > 0` with CI lower > 0 "beneficial", no difference requires `|R_w| < 0.05` with CI
   containing 0, and worse requires `R_w <= -0.05` with CI upper < 0. A result such as
   `R_w = -0.03` with CI excluding 0 is neither "no difference" nor "worse"; `R_w = -0.06` with
   CI crossing 0 is also unclassified.
2. The overall verdict does not cover a mixed outcome with one "worse" workload and two
   no-difference or insufficient-improvement workloads. `PROTOCOL.md:513-517` requires the
   candidate "not worse" for NO DIFFERENCE and at least two worse workloads for WORSE.
3. `PROTOCOL.md:682` makes any baseline failing correctness fatal, while §1 and §6.1/§6.2 choose
   the strongest baseline from baselines that pass correctness. Clarify whether a failing
   baseline excludes that arm or stops the pilot. A per-invocation timeout and abort rule are
   also absent; add them before execution.

### 2.4 Feasibility record

**Host and toolchain needs are correct in substance.** The Rust gap is stated correctly:
`rustc` and `cargo` are absent here; the engine requires Rust 1.89 or newer with edition 2021
(`Cargo.toml`), the stable toolchain with `clippy` and `rustfmt` (`rust-toolchain.toml`), and a
release build of the workspace (`FEASIBILITY.md` §1–§2.2). The diagnostic avoided Rust by using a
standalone Python prototype (`DIAGNOSTIC.md` §1, §4). The feasibility record correctly says no
new crate is needed, that Cargo cache/network availability is unverified, and that installing a
toolchain must be approved on the qualified host.

Local read-only checks confirm the stated class: Linux `7.0.0-38-generic` x86_64, 2 vCPU,
3.8 GiB RAM, `/workspace` ext4 with 13 GiB free, `/tmp` on overlay, gcc 13.3.0, gzip 1.12,
Python 3.12.3, glibc 2.39, no `rustc`/`cargo`, and no visible Landlock entry
(`/sys/kernel/security/lsm` is absent here). The observed uid is `184901305`; the author recorded
`47703627` and `HOST-OPTIONS.md` §3.1 recorded `66209299`. The changing uid supports the point
that this workspace is ephemeral and cannot be pinned.

**Zero-cost wall time and disk estimate is reasonable and marked unverified.** The 1–3 hour
single-run estimate on 2 vCPU is consistent with the diagnostic reference points and the stated
compilation uncertainty; disk estimates (well under 1 GiB for one session's caches, about
1–2 GiB if all session caches are retained, against 13 GiB free) are plausible. This is an
estimate, not a measured claim, and the record says so.

**Engine integration points are real and largely accurate.** On base `7e752ac`, the named symbols
exist: `tracejit-trace` `Contract`/`TraceRequest`/`trace_command` (`src/lib.rs:32/59/94`);
`tracejit-effects` `Effect`/`EffectRecord`/`ExecutionIdentity` (`src/lib.rs:110/1120/1373`);
`tracejit-guards` `Guard`/`validate_all`/`compile_guards` (`src/lib.rs:60/1948/2254`);
`tracejit-cache` `OutputArtifact`/`DecisionRecord`/`Cache`/`restore_outputs`/
`restore_outputs_authorized` (`src/lib.rs:74/168/415/816/851`); `tracejit-core` `RunOptions`/
`Admission`/`RunReport`/`run` (`src/lib.rs:59/76/266/368`), with `admission_adaptive.rs`,
`admission_research.rs` and `certificate.rs` present; CLI admission and contract arguments exist
and `--child-stage-reuse` does not. Minor line-number drift should be corrected before
implementation: `Command` is at `crates/tracejit-cli/src/main.rs:34`, not 29; `RunArgs` starts at
line 51; `PhaseTimings` is at `crates/tracejit-core/src/lib.rs:298`, not 285. The integration
surface is accurately described as substantial: child-boundary tracing and attribution, closure,
guards, cache schema/stream artifacts, restore transactions, core orchestration and CLI flag.

**Runnable at zero cost today: no, and the host facts support that conclusion.**
`FEASIBILITY.md` §1, §2.4 and §6 say the pilot is not runnable today because there is no Rust
toolchain here, this workspace is not a pinnable host, the `--child-stage-reuse` mechanism does
not exist, and protocol review and freeze are incomplete. The read-only checks confirm the
toolchain and host facts. `HOST-OPTIONS.md` §0 and §3–§5 confirms that no zero-cost host option
it examined qualifies for TJ-E001 and that only an owner-controlled dedicated Linux x86_64
machine is the qualifying class. One qualification: `HOST-OPTIONS.md` evaluates TJ-E001's stricter
pin, and TJ-ALG-002's own protocol does not inherit that exact pin; `FEASIBILITY.md` says this
correctly and gives its own minimal host conditions. The direct blockers (no Rust, no
implementation, no stable zero-cost host confirmed) still make "not runnable today" correct.
The protocol does not claim a host is available.

---

## 3. Required changes before reconsideration

1. **Redesign the separation test.** The timed comparison must not depend on a shell/`sha256sum`
   baseline or on a candidate implementation advantage. Use an equally efficient conventional
   explicit cache (for example, compiled code with the same hash and process structure) and state
   the claimed contribution precisely: automatic discovery matching a correct declaration is not
   the same as beating a declared cache by 20 %. If the claim is that observation-derived closure
   has value, add a timed or acceptance-relevant test where a correct declared key cannot be
   supplied without tracing. Do not present a win over a slower memoisation implementation as
   evidence that the child-stage mechanism beats ordinary caching.
2. **Resolve requirement 7 explicitly.** Either require exact fresh-native metadata equivalence,
   or obtain an explicit waiver for the project's documented recorded-mtime boundary. The current
   protocol fails the literal requirement because the output file mtime is not native-equivalent.
   Also state how the controlled `compiler-runtime-v1` compilation arm is checked against a fresh
   execution under its own contract as well as against the native oracle.
3. **Close the pre-registration gaps.** Define every outcome band, including small significant
   negative results and mixed overall verdicts; add a timeout/abort rule; and resolve whether a
   baseline correctness failure excludes that baseline or stops the pilot.
4. **Complete fixture and cost details.** Freeze exact stub byte sizes and stage-A output sizes at
   preflight; include driver overhead `d` in the handwritten cost formula; correct the minor
   line-number citations in the integration list.
5. **No execution approval.** This review does not clear the design for execution. A corrected
   protocol, fixture freeze, harness/analysis implementation, independent review and separate
   clearance are still required.

---

## Verdict

**NOT SUPPORTED.**

The design meets most formal checklist items, but it does not answer its central scientific
question: a passing economic result can be explained by conventional child-stage caching plus a
faster implementation, because the timed sessions do not separate TraceJIT's observation-derived
closure from ordinary memoisation. Requirement 7 is also not met literally because output file
mtime is excluded from fresh-native equivalence, and the decision rule has unresolved outcome
bands.

Execution is not approved. Zero spend. No workload, benchmark, pilot, trace, input
materialisation, build or engine test was run.
