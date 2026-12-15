# TJ-ALG-002 independent design re-review

Status: read-only design review. This is not execution approval. Execution needs separate
clearance.

Reviewed on 2026-12-15:

- Author branch `research/tj-alg-002` at `2800805287f618077ea27cf3c78b321f78497801` (draft PR
  #116), files `research/tj-alg-002/PROTOCOL.md` and `research/tj-alg-002/FEASIBILITY.md`.
- First review at `research/tj-alg-002/REVIEW.md` on branch `review/tj-alg-002`, head
  `084ddfab232c0620104d45e5c57f5971aa127cc3` (draft PR #117), verdict NOT SUPPORTED.
- Screening record `research/tj-alg-001/SCREEN.md`, `DIAGNOSTIC.md` on branch
  `research/tj-alg-001`, head `194e12597893a46509c8b225b1817db63d966dc6`.
- `main` at `7e752ac9ea4960043131505177c896fd433ade2b`.

Read-only checks for this re-review: document and source-line checks only. No workload, benchmark,
pilot, input materialisation, trace, engine test or build was run. No dependency was installed.
Spend was zero. No author file was changed. No merge was done.

---

## 1. The three first-review defects

### Defect 1 — correctness, requirement 7 (mtime)

**Verdict: PASS** (mtime defect closed; one smaller timestamp exclusion remains).

The rule is settled by `PROTOCOL.md` §1 lines 78–87 and §9.1 lines 786–799.

- **Well defined.** The harness samples `CLOCK_REALTIME` immediately before spawning the arm
  (`start_ns`) and after the process tree is reaped and durable writes finish (`end_ns`). Every
  declared output created or restored by the invocation must have
  `start_ns <= statx.mtime_ns <= end_ns` and must not equal the frozen pre-state mtime. There is no
  tolerance. Numeric equality to another run's oracle is explicitly out of scope for the right
  reason: wall-clock values differ between native runs too.
- **Checkable by the executor.** The harness controls the arm spawn and reaping, so it can sample
  `start_ns`/`end_ns` and call `statx` on each declared output after the invocation. The predicate
  needs no engine internals. Preflight must also confirm fresh native outputs pass the predicate
  (`PROTOCOL.md` §3.1 lines 318–325).
- **Achievable by a reuse mechanism.** A copy or stream restore can set a current timestamp during
  restore (for example `utimensat`/`FileTimes::set_modified` from the current clock) instead of
  replaying the recorded mtime. That timestamp is inside the invocation window. A restored file
  that is then **rewritten** also passes: the rewrite updates mtime to the current clock inside the
  same window. The registered fixtures do not rewrite a restored stage A output in stage B
  (`compilation` links `stage.o` into `out_pNN`; `transform` reads `stage-a.out` as stdin), and
  both fixtures stamp fresh mtimes where they write. Thus the rule is not impossible for any reuse
  mechanism and the pilot still tests real reuse. It does require a pilot-only change: the current
  project restore path replays recorded `atime`/`mtime` and would fail (`PROTOCOL.md` §9.1 lines
  817–827).
- **Controlled compile check.** §9.1 lines 812–815 now also require a fresh
  `compiler-runtime-v1` execution to agree with the candidate, while the candidate is still
  compared against the native oracle and records from the two tiers never mix. This closes the
  second half of first-review change 2.

Out-of-scope properties are listed in §9.1 lines 801–810. The mtime hole is not reopened:
`ctime`, inode/device/nlink/blocks, xattrs/ACLs and directory metadata cannot be made equal by a
copy restore, and `wall`/CPU/RSS/syscalls are not declared outputs. The one remaining timestamp
carve-out is **`atime`**, which the current restore path also replays from the record. A restored
file can therefore carry an old atime where a fresh native output carries a current atime. The
stated reasons are fair (atime depends on read order and mount policy, and the fixtures do not
consume output atime), but if requirement 7 is read literally as all recorded output metadata, this
is still a small waiver, not a fresh-native equivalence rule. It does not reopen the mtime/make
hole and it does not make the pilot meaningless.

### Defect 2 — mechanism separation

**Verdict: FAIL.** The protocol text, hidden fixtures and scoped disqualification are mostly in
place, and the candidate can decide correctly from observations. The central scientific claim is
still not separated from ordinary memoisation.

What the protocol now says:

- §2.1 lines 117–147: both reuse arms are compiled native parents using the same
  `pipeline-driver`, stage A on a miss, stage B every invocation, and the same in-process BLAKE3
  (`blake3` 1.8.7). The only intended decision difference is observed child effects versus the
  named explicit `key_hand`.
- §2.2 lines 154–183: invocation 6 changes a hidden side input while every field of `key_hand` is
  byte-identical; the handwritten cache must hit stale output and the candidate must fail its
  observed content guard, recompute, match the oracle and store a new record.
- §5.3 lines 504–546: the handwritten arm is a compiled Rust fixture, not a shell/`sha256sum`
  script, and uses the same hash path.
- §6.2 lines 630–635 and §6.3 lines 676–681: the handwritten stale result is separation evidence,
  not a fatal baseline failure; it disqualifies that baseline from strongest-baseline selection on
  compilation and transformation. §11 item 1 lines 915–922 repeats the scoped exception. It is not
  written as a fatal pilot failure for the baseline.
- Fixtures: `hidden_config.h` is specified as exactly 128 bytes, generated deterministically,
  included by `unit.c` through `#include "hidden_config.h"` and not in argv (§3.1 lines 283–285,
  §3.3 lines 355–365); `transform.rule` is a fixed 64-byte file from seed 20261218 read from the
  fixed relative path and not in argv (§3.1 lines 286–288, §3.4 lines 390–394). Preflight must
  confirm each mutation changes the producer output while `key_hand` is unchanged.
  Caveat: the mutation offsets are still only "a fixed offset", not a numeric offset, and some
  non-side-input fixture sizes remain approximate ("about 200 bytes", "about 8 MiB", "well under
  8 MiB"). Those must be frozen before a run.
- Observation-only decision: **yes, in principle.** The trace sees GCC open/read
  `inputs/hidden_config.h` and `transform` open/read `inputs/transform.rule`. Because the mutation
  keeps size and mtime fixed, a metadata guard would not catch it, but §5.4 item 3, §9.2 item 3 and
  §10.1 require full content validation of observed inputs. The content guard fails on invocation
  6 and the candidate recomputes. S1 (§2.3 lines 191–196) forbids a handwritten key. So the
  candidate can decide correctly from its own observations where the deliberately incomplete
  `key_hand` cannot.

Why the separation still fails:

**A candidate win is still explainable by ordinary memoisation.** The matched explicit-key cache is
disqualified from strongest-baseline selection on **two of the three workloads** — compilation and
transformation — because of one stale invocation out of twelve. Under §1 lines 92–99, §6.1 line
613, §6.2 item 3 and §6.2 item 6, the strongest remaining baseline on those two workloads is native
or whole-command TraceJIT, both of which lack child-stage reuse. Acceptance still requires only
2 of 3 workloads at 20 %. Compression compares against the handwritten cache, but the second
accepted workload can be compilation or transformation compared against native. On that workload
the candidate can win simply by caching stage A across the other invocations, which is ordinary
child-stage memoisation plus engine overhead; the hidden invocation 6 only forces one recompute.

A stronger conventional cache is easy to state and is excluded by construction: add
`hidden_config.h` / `transform.rule` to the explicit key, or derive them with a compiler dependency
scan (`gcc -M`) or by hashing the declared input directory. That cache is correct on every
invocation and should be faster than the candidate because it has no tracer or SQLite. The protocol
never builds or measures it, and its claim that a correct key "cannot be supplied without tracing"
(§2 lines 111–113) is too strong for these fixtures. Tracing discovers the dependency
automatically, but a human or a dependency tool can declare it.

What the hidden state does prove is narrower: the candidate's automatic discovery avoids a stale
hit that the named incomplete key serves. It does not prove that observation-derived reuse beats a
correct conventional cache by 20 %. This is the same central gap as first-review change 1. Before a
freeze, either (a) add a correct explicit-key baseline that includes the hidden side inputs and
keep it in strongest-baseline selection on all workloads, or (b) restate the claim as automatic
discovery/correctness and drop the economic-superiority claim over ordinary caching. Under the
current acceptance rule, the hidden workload can still be won by ordinary memoisation against a
weaker remaining baseline.

### Defect 3 — cost and hashing parity

**Verdict: PASS** (counted region and parity fixed; one formula notation gap should be corrected).

The arithmetic is settled by `PROTOCOL.md` §4 lines 411–447, §5.3 lines 504–534, §5.4 lines
587–592, §7.3 lines 733–743 and §8 lines 758–763.

- Native `D_i = c_A + c_B + d`; the handwritten formula now includes `d` on every invocation:
  `T_hand = Σ_i (V_hand,i + R_hand,i + c_B,i + O_hand,i + d + m_i*(c_A,i + S_hand,i))`
  (§4 lines 437–442; repeated in §5.3 lines 530–534). On a hit `m_i = 0`; on a miss it pays stage
  A and store. Each term survives a hit or miss consistently.
- Hashing parity: both arms use compiled native code and in-process `blake3` 1.8.7 over full file
  contents (the same lockfile version on `main`, `Cargo.lock` line 108–109). The handwritten arm
  has no shell or `sha256sum` subprocess. The candidate hashes the extra 64/128-byte side inputs
  and pays tracer/SQLite costs; the baseline has lower fixed overhead, so a candidate win cannot
  be attributed to a faster hash path.
- Counted region: §7.3 starts the timer before spawning the arm and stops after the whole process
  tree is reaped and durable writes complete; §8 says capture, validation, lookup, storage and
  replay plus stage B, driver, engine startup and restore are inside. Only harness reset, input
  mutation, fresh oracle and comparison are outside.
- File-restore cost is inside `R_A` / `R_hand` (copy/replay plus fresh mtime stamping) and therefore
  inside the timed region. The screen's 27.902 ms 16 MiB restore risk is named in `FEASIBILITY.md`
  §5.3 lines 327–342 and not excluded.
- Lookup and trace fixed costs are inside `O_A` (SQLite open/query, record decode, process work),
  `C_A` (trace/capture/classification), `E_A` (residual startup/allocation) and the wall timer;
  cold states are part of the 12-invocation session, so the trace premium is measured.
- Minor notation gap: the candidate miss expression `C_A + S_A + c_B + d` (§5.4 line 587) does
  not list `O_A + E_A` even though a miss pays lookup/startup, and the whole-command `C_i = D_i +
  P_i` (§4 line 416) does not separately show refusal/refusal-path work. Since the primary metric
  is measured wall time over the whole process tree, no cost is actually outside the counted
  region. Add the terms to the symbolic formulas so the cost model matches the metric.

---

## 2. Fixed requirements check

| # | Requirement | Verdict | Evidence |
| ---: | --- | --- | --- |
| 1 | Three deterministic two-stage workloads: compression, compilation, file transformation, with exact commands, inputs, sizes | **PASS** (freeze gaps remain) | §3.2–§3.4 keep the three workloads and commands. Side-input sizes are now exact (128 and 64 bytes). Still approximate: stub sizes, compressed stream size, `stage.o` size, and the hidden-mutation offsets ("a fixed offset"). Freeze them before a run. |
| 2 | Three baselines with exact invocations and cost models | **PASS** (with defect 2 caveat) | §5.1–§5.3: native, whole-command TraceJIT, compiled explicit-key cache. Cost model now includes `d` and same BLAKE3. The explicit cache's exclusion from strongest-baseline selection on two workloads is the defect-2 problem, not a missing baseline. |
| 3 | Candidate restricted child-stage reuse only | **PASS** | §5.4 lines 564–585: only stage A reused; stage B, driver and outer process native; no whole-command reuse, partial execution, admission optimisation or guard weakening. |
| 4 | Twelve paired sessions per workload with cold, warm and invalidated states | **PASS** | §7.1 lines 690–716: 12 sessions, 12 invocations each; 1 cold, 4 warm, hidden/warm invocation 6, 3 warm, 1 invalidated, 2 warm after recovery. Hidden mutation only for compilation/transformation. |
| 5 | Total session wall time as primary metric | **PASS** | §1 lines 88–91, §7.3 lines 733–743, §8 lines 758–763. Sum of 12 invocation wall times, all engine/stage costs inside. |
| 6 | 20 % acceptance on at least two of three workloads | **PASS in text, weakened in effect** | §6.1 line 612 and §6.2 item 6 keep `R_w >= 0.20`, CI lower bound > 0, 2 of 3, primary and drift sensitivity. But disqualifying the explicit cache on compilation and transformation makes native/whole-command the comparison there, so a passing result can come from ordinary caching (defect 2). |
| 7 | Exact native-equivalent observable results in every tested case | **PASS** (mtime fixed) | §9.1 predicate and §9.2 gates. mtime is fresh-window checked; `atime` remains an explicit out-of-scope carve-out (see defect 1). |
| 8 | Failure conditions | **PASS with unresolved closure wording** | §11 items 1–5 keep candidate correctness, closure, ordering, economic failure and protocol violation. Handwritten hidden stale is scoped as non-fatal. But §6.2 item 2 / §6.3 call any closure failure fatal, while §10.1 lines 890–893 and §11 item 2 lines 923–925 say closure failure on two or more workloads makes acceptance impossible. Clarify whether one workload's closure failure stops the pilot or only excludes that workload. |

Line-reference drift — **FAIL.** First-review change 4 is not corrected. Stronger than drift:
`FEASIBILITY.md` lines 42 and 113 state `rust-version = "1.89"` at `Cargo.toml:18`; on reviewed
`main`, `Cargo.toml:18` is `rust-version = "1.85"`. The integration list in `FEASIBILITY.md` §4
lines 232–285 remains stale against `main`:

- `tracejit-trace/src/linux.rs`: ptrace options are lines 33–36, not 32–36; `TraceeGuard` is line
  344, not 499; fork/clone-sharing checks are around lines 866–884, not 1553–1588 (which is
  rename/network/clock parsing); shared-memory checks are around lines 1670–1676, not 1982 (which
  is path snapshot hashing). The wait/event loop is around lines 803–980, not 970–1120.
- `tracejit-effects/src/lib.rs`: `Effect` 100 (cited 110), `EffectRecord` 1058 (cited 1120),
  `Termination` 1070 (cited 1132), `ExecutionMetadata` 1088 (cited 1150), `Trace` 1128 (cited
  1190), `ExecutionIdentity` 1293 (cited 1373).
- `tracejit-guards/src/lib.rs`: `Guard` 51 (cited 60), `Guard::validate` 590 (cited 741),
  `validate_all` 1751 (cited 1948), `compile_guards` 2036 (cited 2254).
- `tracejit-cache/src/lib.rs`: `OutputArtifact` 51 (cited 74), `DecisionRecord` 85 (cited 168),
  `Cache` 298 (cited 415), `restore_outputs` 657 (cited 816/851); `restore_outputs_authorized`
  does not appear on reviewed `main`.
- `tracejit-core/src/lib.rs`: `RunOptions` 57 (cited 59), `Admission` 71 (cited 76), `RunReport`
  241 (cited 266), `PhaseTimings` 273 (cited 298 after the repair), `run` 339 (cited 368).
- CLI `Command` line 34 and `RunArgs` line 51 are correct. `SandboxCapabilities::can_prove` line
  27 is correct; `capabilities` runs to line 139, not 133.
- `FEASIBILITY.md` line 323 cites protocol §9.5; the ordering probes are §9.2 item 5.

These are documentation errors, not correctness defects in the experimental design, but the first
review explicitly required them corrected before freeze and the Rust version claim is factual.

---

## 3. Required changes before reconsideration

1. **Fix the separation test or narrow the claim.** Either add a correct conventional baseline
   whose declared key includes `hidden_config.h` / `transform.rule` (and keep it eligible on all
   workloads), or state that the hidden test demonstrates automatic discovery/correctness only and
   remove the claim of a 20 % win over ordinary child-stage memoisation. Do not let the only
   matched explicit cache disappear from strongest-baseline selection on the two workloads where
   acceptance can be won against native.
2. **Freeze the remaining fixture details.** Give numeric hidden-mutation offsets and exact stub
   and stage-A output sizes before preflight/freeze.
3. **Correct the FEASIBILITY line references and toolchain fact.** Update every `src/...:line`
   citation in §4 against `main`, change Rust `1.89` to the actual `Cargo.toml` value `1.85` (or
   state a separately approved host minimum), and fix the §9.5 citation to §9.2 item 5.
4. **Resolve the closure-failure scope.** Make §6.2, §6.3, §10.1 and §11 item 2 say the same
   thing for one workload versus two or more workloads.
5. **Decide the atime waiver explicitly.** Either add a fresh-atime predicate like mtime, or record
   that output `atime` is intentionally outside requirement 7 for these fixtures.
6. **No execution approval.** This re-review does not clear the design for execution. A corrected
   protocol, fixture freeze, harness/analysis implementation, independent review and separate
   clearance are still required.

---

## Verdict

**NOT SUPPORTED.**

The mtime rule is now well defined, checkable and achievable, and the cost/hashing parity defect
is fixed. The central separation defect remains: the matched explicit-key baseline is disqualified
on compilation and transformation, so a candidate win on those workloads can still be explained by
ordinary child-stage memoisation against native rather than by the observation-derived mechanism
beating ordinary caching. The integration line references and the Rust version fact are also not
corrected.

Execution is not approved. Zero spend. No workload, benchmark, pilot, trace, input materialisation,
build or engine test was run. Nothing was merged.
