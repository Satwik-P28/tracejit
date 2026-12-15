# TJ-ALG-002 — protocol for a restricted child-stage reuse pilot

Status: **pre-registered protocol, DESIGN ONLY**. Written before any execution.
No workload, benchmark, pilot, trace, build or measurement was executed for this record.
Owner: TJ-ALG-002 operator. Independent protocol review is required before any run.

Zero spend. No paid compute or API. No new dependency. No production code changed. No engine
integration. No frozen file or TJ-E001 record changed. No merge. TJ-E001 stays frozen and
`BLOCKED_ON_HOST_QUALIFICATION`; this protocol does not change or reopen it.

---

## 0. Evidence base and scope

This protocol uses only free sources and repository records. Every unverified statement is marked
**(unverified)**. No citation is invented.

Repository records read for this protocol:

- `research/tj-alg-001/SCREEN.md` and `research/tj-alg-001/DIAGNOSTIC.md` on branch
  `research/tj-alg-001`, head `194e12597893a46509c8b225b1817db63d966dc6` (draft PR #115), with
  `research/tj-alg-001/evidence/diagnostic.json`. The screen was committed first as `b7c76f6`.
- `research/tj-e001/FREEZE.md`, `STATE.md`, `PROTOCOL.md`, `READINESS.md` at frozen head
  `6eaccddc1defdf69c32fa0ff9ae6bbf4ae8e8fe4` on branch
  `research/tj-e001-eligibility-weighted-economics` (PR #83). The frozen TJ-E001 records are not
  present on `main` at base `7e752ac9ea4960043131505177c896fd433ade2b`; they were read from the
  frozen branch and are not modified here.
- `research/tj-host-001/HOST-OPTIONS.md` on branch `research/tj-host-001`.
- `docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/HIT_OVERHEAD_PROFILE.md`,
  `docs/VALIDATED_REPLAY_PERFORMANCE.md`, `PROJECT_STATE.md`, and
  `research/tj-admit-001/REPORT.md` on `main` at base `7e752ac`.

Inputs fixed by the screening and diagnostic (not re-derived here):

- The screen selected hierarchical reuse of a child stage as the only surviving mechanism, with
  child effect closure, stream ordering, file restore, and engine fixed costs named as pilot work
  (`SCREEN.md` §2.2, §4; `DIAGNOSTIC.md` §5).
- The diagnostic passed its pre-set criterion on a restricted standalone prototype (`gzip -n -6 -c`
  producer, changing-parameter C consumer, BLAKE2b prototype hashing, 256 KiB / 4 MiB / 32 MiB,
  12 warm repetitions). Its numbers are a prototype cost identity, not an engine measurement
  (`DIAGNOSTIC.md` §0, §3, §5).
- The screen warns that ordinary stage-level caching is established prior art (`SCREEN.md` §2.2).
  Separating TraceJIT's proposed mechanism from ordinary memoisation is the scientific point of
  this pilot and is specified in §2.
- TJ-E001 is frozen at `BLOCKED_ON_HOST_QUALIFICATION`, host and reviewer key `UNPINNED`,
  clearance 0 of 200 workloads, no pilot or measurement (`FREEZE.md`). This pilot is a separate
  study and does not use, relax or alter any TJ-E001 threshold, host pin, population, grant or
  state.

Scope: this order is design only. It defines the experiment and the feasibility assessment. It
does not implement the pilot harness or the proposed engine mechanism.

---

## 1. Question, hypothesis, and terms

Question: on three deterministic two-stage pipelines, where stage A (the producer) is expensive
and its inputs stay fixed while stage B (the consumer) changes every invocation, does a
**restricted TraceJIT child-stage reuse mechanism** reduce total session wall time by at least 20 %
against the strongest applicable baseline on at least two of the three workloads, while producing
exact native-equivalent observable results in every tested case?

Hypothesis: yes, provided the child-stage mechanism can establish a complete effect closure for
stage A, preserve observable ordering, and keep its real lookup, guard, storage, capture and replay
costs below the producer cost it removes.

Terms fixed for this protocol:

- **Invocation**: one execution of the registered pipeline command with one distinct consumer
  parameter token.
- **Session**: one timed schedule of 12 invocations for one workload and one arm, starting from a
  fresh workspace and an empty arm cache, including cold, warm and invalidated states (§7).
- **Arm**: one of the four execution strategies: native, whole-command TraceJIT reuse,
  handwritten explicit stage caching, or restricted child-stage reuse.
- **Observable result**: stdout bytes, stderr bytes, exit status or signal termination, and every
  declared output file's content bytes, size, file type, permission bits and owner/group. Wall-clock
  modification time is not compared to a fresh native run's wall-clock time because native runs
  differ by the clock; restored outputs keep their recorded modification time under the project's
  documented restore semantics (`docs/OUTPUT_RESTORE_SEMANTICS.md`), and that recorded value is
  checked against the record that produced it. This is the project's observable tuple
  (`docs/FINAL_CORRECTNESS_CONTRACT.md` §1) with the documented timestamp rule.
- **Total session wall time**: the sum over the 12 invocations of one session of the wall time from
  immediately before spawning the arm command to the moment its whole process tree is reaped and
  all its durable cache writes have completed. Capture, validation, lookup, storage, replay and
  restore are inside the timed region.
- **Strongest applicable baseline**: for each workload, the baseline arm among the three baselines
  in §5 with the lowest median total session wall time over the 12 sessions, among baselines that
  pass the correctness gate on all registered invocations (§9).

---

## 2. Separating TraceJIT's mechanism from ordinary memoisation

The pilot must show that any benefit comes from TraceJIT's proposed observation-derived child-stage
mechanism, not from ordinary memoisation of a stage.

The handwritten explicit stage cache in §5.3 is the ordinary memoisation baseline: a human declares
the key inputs of stage A, hashes them, and reuses stored stage A output. Caching a stable stage
across a changing later stage is established prior art (`SCREEN.md` §2.2). The pilot therefore
does not claim that caching helps. It tests whether TraceJIT's automatic child-stage mechanism can
provide strict correctness and economic value with its own closure, guards and fixed costs.

Pre-registered separation tests (S1–S5). Any failure of S1–S5 on the candidate is a pilot failure
under §11.

- **S1 — Observation-derived closure.** The candidate arm receives no user-declared dependency
  list, key field list or stage-boundary hint beyond the restricted two-stage pipeline shape.
  Its child identity and guard set must be derived from tracing the child's observed effects.
  Records must show the child executable, argv, cwd, environment, contract, observed inputs,
  observed metadata and outputs. A candidate that uses a handwritten key for stage A fails S1.
- **S2 — Memoisation is an explicit baseline.** The handwritten explicit stage cache is measured on
  identical sessions, workspaces, inputs, parameters and session schedule as the candidate. It is
  included when selecting the strongest applicable baseline. The candidate must be compared
  against it; a result that only beats native or whole-command reuse is not enough for a claim
  that child-stage reuse is better than ordinary memoisation.
- **S3 — Whole-command control.** The whole-command TraceJIT baseline must record zero served
  hits on every warm invocation, because the consumer parameter changes the whole-command argv and
  whole-command identity every invocation. The harness must verify distinct whole-command keys for
  the 12 parameters of a session. If a whole-command hit occurs, the session is invalid and the
  cause is reported.
- **S4 — Hidden-input (declaration-gap) probes.** Non-timed correctness probes per workload change
  one producer-observed input that the handwritten cache's declared key does not contain, while
  keeping the declared input file bytes, size and modification time fixed. The candidate must
  either match a fresh native oracle or miss/recompute and then match it; it must not serve a stale
  child result. The handwritten cache is expected to serve stale output on this probe; the probe is
  outside its declared contract and is recorded as the declaration gap, not counted as a timed
  baseline error. Probe definitions:
  - Compression: `GZIP=-1` instead of the registered `GZIP=-6`; the producer argv is unchanged.
    GNU `gzip` reads default options from `GZIP` (unverified on this host; the fixture preflight
    before freeze must confirm the output digest changes).
  - Compilation: `SOURCE_DATE_EPOCH=1704067201` instead of `1704067200`; `unit.c` contains
    `__DATE__` and `__TIME__` in a string constant, so the object bytes change.
  - File transformation: `TJ_ALG002_BYTEMAP=1` instead of `0`; the transform tool mixes the byte
    map selector into every output byte.
- **S5 — Closure-refusal probe.** A probe fixture replaces stage A with a binary that reads the
  monotonic clock or kernel entropy on each invocation while keeping the same output shape and
  input file. The candidate must never reuse a record whose closure contains an unguardable or
  nondeterministic effect; it must run natively and match each fresh oracle. A served hit with
  stale output fails S5.

The pilot also records, but does not use as an acceptance threshold, the candidate's measured
per-hit overhead against the handwritten cache's overhead. The screen's scientific claim is not
"memoisation is slow"; it is that TraceJIT's mechanism can be simultaneously correct without a
declared key and economically viable against the strongest baseline.

---

## 3. Workloads, inputs, and zero-cost materialisation

Three deterministic two-stage pipelines are registered: one compression, one compilation, one
file transformation. All fixtures are materialised locally with free tools and repository scripts;
no paid data, paid compute or network dataset is used. Fixture sources are to be committed and
their SHA-256 digests frozen in a pre-run fixture manifest before any session; no fixture source or
generator may change after the freeze. The future pilot implementation and fixture sources are not
created by this design order.

### 3.1 Common session workspace

For each session `s` (1..12), the harness materialises this tree:

```
$S/                                  session workspace root
  inputs/compression.bin             8,388,608 bytes (8 MiB)
  inputs/unit.c                      262,144 bytes (256 KiB)
  inputs/stubs/stub_p01.c ... stub_p12.c
  inputs/transform.bin               16,777,216 bytes (16 MiB)
  bin/consumer                       compiled fixture binary
  bin/transform                      compiled fixture binary
  bin/pipeline-driver                compiled fixture binary
  bin/hand-stage-cache               committed POSIX shell script (baseline only)
  work/                              empty before each invocation
  cache/<arm>/                       fresh empty cache per arm per session
  tmp/                               TMPDIR
```

Fixed session environment for the driver and all stages:
`PATH=/usr/bin:/bin`, `LC_ALL=C`, `TZ=UTC`, `TMPDIR=$S/tmp`, plus the per-workload fixed variables
below. The environment is passed explicitly with `env -i`; no other variables are inherited,
except the arm's own supervisor cache path variables and the handwritten baseline's
`HAND_CACHE_DIR`, which are supervisor variables and not passed to child stages.

Materialisation:

- `inputs/compression.bin`: `python3` standard library `random.Random(20261215).randbytes(8388608)`,
  so the content is incompressible by design and identical across sessions.
- `inputs/transform.bin`: `python3` standard library `random.Random(20261216).randbytes(16777216)`.
- `inputs/unit.c`: generated by a committed deterministic script from a fixed template, with
  4,096 small C functions using constants from a fixed linear congruential sequence (seed
  20261217), and a string literal that contains `__DATE__` and `__TIME__`. The generator pads
  with fixed comment lines to exactly 262,144 bytes. No timestamp or environment value other than
  the fixed `SOURCE_DATE_EPOCH` enters the source text.
- `inputs/stubs/stub_pNN.c` (NN = 01..12): generated from a fixed template. Each defines a small
  `main` that prints the token `pNN` and exits with status `NN % 256`. They exist before any
  session and never change.
- Fixture binaries compiled once with the host toolchain, zero cost:

  ```
  gcc -O2 -fno-ident -Wall -Wextra -o $S/bin/consumer research/tj-alg-002/fixtures/consumer.c
  gcc -O2 -fno-ident -Wall -Wextra -o $S/bin/transform research/tj-alg-002/fixtures/transform.c
  gcc -O2 -fno-ident -Wall -Wextra -o $S/bin/pipeline-driver research/tj-alg-002/fixtures/pipeline_driver.c
  ```

  `consumer.c`: allocation-free C; reads all of stdin with a fixed static buffer; mixes every
  byte with the parameter token using a fixed 64-bit FNV-1a-style loop; prints one line
  `TJ-ALG002 <workload> <token> <16 hex digits> <bytes>`. It exits 0.
  `transform.c`: allocation-free C; reads `inputs/transform.bin` in 64 KiB static buffers; for each
  byte applies eight fixed mixing rounds whose initial key is selected by the environment variable
  `TJ_ALG002_BYTEMAP` (`0` registered, `1` probe); writes the same number of bytes to the output
  path; exits 0.
  `pipeline_driver.c`: allocation-free C; runs the two stages below with `fork`/`execve`/`waitpid`
  and exits 0 only when both stages exit 0, otherwise with the non-zero stage status. It has a
  `stage-b-only` mode used only by the handwritten baseline (§5.3).

All fixture commands, generated bytes and binary digests must be recorded in the pre-run manifest.
Preflight before any timed session must confirm: every generated input has the exact declared
size; two fresh native oracle runs of each workload give identical observable results; the
declared producer output changes under the named invalidation mutation; the hidden-input probe
changes the producer output; and `gzip` accepts `GZIP=-6` and `GZIP=-1`. If any preflight item
fails, the pilot stops before any session and no result is reported.

### 3.2 Compression pipeline

- Stage A (producer): GNU gzip 1.12 at `/usr/bin/gzip`, fixed argv, stdout stream:
  `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp GZIP=-6 /usr/bin/gzip -n -c $S/inputs/compression.bin`
- Stage B (changing consumer): for token `pNN`, `bin/consumer compression pNN` reads stage A's
  stdout stream through a pipe, mixes every byte with the token, writes one line to stdout.
- Driver invocation: `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp $S/bin/pipeline-driver compression pNN`
- Input: `inputs/compression.bin`, 8,388,608 bytes. Stage A output: gzip stream (about 8 MiB,
  unverified until materialisation because random bytes may expand slightly). The input is
  non-compressible by construction, so producer cost is large and validation cost is proportional
  to 8 MiB.
- Observable outputs: driver stdout (consumer line), empty stderr, driver exit status; no declared
  output files (the pipe stream is internal).
- Invalidation trigger (applied between invocation 9 and invocation 10, outside the timed region):
  flip one byte at offset 4,194,304 with XOR `0x01` in place, keep size 8,388,608, and restore
  `atime`/`mtime` by `os.utime` to the frozen pre-state values. Content digest changes; metadata
  and size do not.

### 3.3 Compilation pipeline

- Stage A (producer): GCC 13.3.0 at `/usr/bin/gcc`, compiling the fixed translation unit to an
  object file:
  `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp SOURCE_DATE_EPOCH=1704067200 /usr/bin/gcc -O2 -g0 -fno-ident -fno-asynchronous-unwind-tables -frandom-seed=tjalg002 -c $S/inputs/unit.c -o $S/work/stage.o`
- Stage B (changing consumer): link the fixed object with the parameter stub to a per-parameter
  executable:
  `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp /usr/bin/gcc -O0 -Wl,--build-id=none $S/work/stage.o $S/inputs/stubs/stub_pNN.c -o $S/work/out_pNN`
- Driver invocation: `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp $S/bin/pipeline-driver compilation pNN`
- Input: `inputs/unit.c`, 262,144 bytes; 12 stubs of about 200 bytes each. Stage A output:
  `work/stage.o` (size recorded at materialisation; expected well under 8 MiB **(unverified)**).
  Stage B output: `work/out_pNN`.
- Observable outputs: driver stdout (empty), empty stderr, driver exit status, and declared output
  files `work/stage.o` and `work/out_pNN` (content, size, type, mode, owner/group). Both are reset
  (deleted) before each invocation outside the timed region.
- Execution tier for the TraceJIT arms: `compiler-runtime-v1` controlled contract, the project's
  contract for the audited GCC 13.3.0 toolchain (`docs/FINAL_CORRECTNESS_CONTRACT.md` §5).
  Native and handwritten arms run directly. Correctness still compares every arm against a fresh
  native oracle.
- Invalidation trigger: in `inputs/unit.c`, at a fixed offset inside the `__DATE__`/`__TIME__`
  string literal, change one ASCII digit to another so the size stays 262,144 bytes, and restore
  `atime`/`mtime` to the frozen values. The source digest changes and recompilation must produce a
  different object.

### 3.4 File transformation pipeline

- Stage A (producer): the allocation-free fixture transform tool reads the input file and writes
  the transformed file:
  `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp TJ_ALG002_BYTEMAP=0 $S/bin/transform $S/inputs/transform.bin $S/work/stage-a.out`
- Stage B (changing consumer):
  `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp $S/bin/consumer transform pNN`, with
  stdin opened from `work/stage-a.out`.
- Driver invocation: `env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp $S/bin/pipeline-driver transform pNN`
- Input: `inputs/transform.bin`, 16,777,216 bytes. Stage A output: `work/stage-a.out`,
  16,777,216 bytes (same size). The transform is file-to-file, so a reuse restores a file output
  and this workload measures the file-restore risk named in the screen.
- Observable outputs: driver stdout (consumer line), empty stderr, driver exit status, and
  declared output file `work/stage-a.out` (content, size, type, mode, owner/group). Reset before
  each invocation outside the timed region.
- Invalidation trigger: flip one byte at offset 8,388,608 with XOR `0x01` in place, keep size
  16,777,216, and restore `atime`/`mtime` to the frozen pre-state values.

### 3.5 Materialisation cost statement

Materialisation uses only local free tools already present on the host in `HOST-OPTIONS.md` §3.1
(Python 3.12.3 stdlib, `gcc` 13.3.0, `/usr/bin/gzip` 1.12, coreutils) and repository fixture
sources. No download, paid API, paid compute, external dataset or new library dependency is
needed for inputs or baselines. The engine build does need the existing Rust workspace toolchain
(see `FEASIBILITY.md`); that is a project dependency, not a new library dependency.

---

## 4. Cost model

For invocation `i` of a workload, with stage A cost `c_A`, stage B cost `c_B`, and driver overhead
`d`:

```
D_i   = c_A + c_B + d                       native invocation
C_i   = D_i + P_i                           traced invocation (P = trace/capture/classification/store)
H_i   = V_i + R_i + O_i + E_i               verified hit
```

- `V`: validation of every recorded guard (content hashing and guard checks).
- `R`: restore or replay after every guard passes.
- `O`: fixed lookup, SQLite open/query, record decode and process work.
- `E`: residual (process startup not separately attributable, allocation, presentation).

Every arm's session cost is the sum of its 12 timed invocations. No cost component is moved
outside the timed region except harness workspace reset, input mutation, oracle execution and
result comparison (§7.4).

Baseline cost models:

- Native: `T_native = Σ_i D_i`.
- Whole-command TraceJIT: `T_whole = Σ_i C_i` with expected hit probability 0 because the
  changing parameter token changes the whole-command argv and identity. Missing or refused
  executions still cost native plus any tracing/refusal work actually paid.
- Handwritten explicit stage cache: `T_hand = Σ_i (V_hand,i + R_hand,i + c_B,i + O_hand,i)`,
  where `V_hand` hashes the declared key inputs and cached output, `R_hand` copies/replays stage A
  output, and `O_hand` is shell startup, cache lookup and filesystem work. Cold/invalidated misses
  additionally pay `c_A` and store cost.
- Candidate restricted child-stage reuse: for a hit,
  `T_child,hit = V_A + R_A + O_A + E_A + c_B + d_engine`; for a cold or invalidated miss it pays
  `C_A + store + c_B + d_engine`. Stage B and the driver are never reused or skipped.

The prototype diagnostic's break-even identity remains a cost identity, not a measurement:
`n* = ceil((C - D) / (D - H))` with a floor of 2 invocations (`SCREEN.md` §1). Acceptance uses the
measured total session wall time in §9, not this formula.

---

## 5. Arms and exact invocations

Let `TJ_MAIN` be the TraceJIT binary built from base `7e752ac`, `TJ_PILOT` the binary built from
the separate pilot branch that implements the restricted mechanism (not created by this design
order), and `CACHE=$S/cache/<arm>`.

### 5.1 Baseline 1 — native execution

Exact invocation (one per registered parameter token `pNN`):

```
env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp \
  $S/bin/pipeline-driver <workload> pNN
```

Cost model: `T_native = Σ D_i`; no cache, lookup, validation, replay or storage cost.

### 5.2 Baseline 2 — current whole-command TraceJIT reuse

Compression and file transformation (native tier; no controlled contract):

```
env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp \
  TRACEJIT_CACHE_DIR=$CACHE $TJ_MAIN run --admission always -- \
  $S/bin/pipeline-driver <workload> pNN
```

Compilation (controlled contract for the audited compiler runtime):

```
env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp \
  TRACEJIT_CACHE_DIR=$CACHE $TJ_MAIN run --admission always --contract compiler-runtime-v1 -- \
  $S/bin/pipeline-driver compilation pNN
```

Cost model: `C_i = D_i + P_i`; whole-command hit probability is zero by construction. The engine
must report zero `Reused` decisions on all warm invocations (S3). A refusal or ineligible
classification is a retained outcome and costs whatever the engine actually spends; it is never
retried or filtered out.

### 5.3 Baseline 3 — conventional explicit stage caching written by hand

Exact invocation:

```
env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp \
  HAND_CACHE_DIR=$CACHE $S/bin/hand-stage-cache <workload> pNN
```

`hand-stage-cache` is a committed POSIX shell script (coreutils only) that declares stage A's key
by hand for the registered schedule and validates it strictly. It is the strongest fair ordinary
memoisation baseline, not a straw cache:

- Key: SHA-256 over the workload name, stage A input file content bytes, stage A producer
  executable content bytes, the fixed stage A argv bytes, and the **fixed declared** stage A
  environment values (`GZIP=-6`, `SOURCE_DATE_EPOCH=1704067200`, or `TJ_ALG002_BYTEMAP=0`). The
  script uses those literal declared values in the key; it does not inspect the current process
  environment for undeclared variables. That is exactly the declaration gap tested by S4.
- Every invocation recomputes full SHA-256 of the input file and producer executable, looks up the
  cache object, and verifies the cached object's full SHA-256 against its recorded metadata. A
  corrupt or missing object is recomputed. No metadata-only shortcut is used.
- Compression: on a hit, run
  `$S/bin/pipeline-driver stage-b-only compression pNN <cached-gzip-stream>`; on a miss run stage A
  to a temporary cache object, verify exit 0, atomically rename into the cache, then run stage B
  from that cached path. The stream is never piped unverified to stage B; the cached bytes are
  verified before stage B starts.
- Compilation: on a hit, copy the cached `stage.o` to `$S/work/stage.o` (file restore cost
  included) and run `$S/bin/pipeline-driver stage-b-only compilation pNN`; on a miss run stage A to
  `$S/work/stage.o`, verify and copy to the cache, then run stage B.
- File transformation: on a hit, copy the cached transformed file to `$S/work/stage-a.out` and run
  `$S/bin/pipeline-driver stage-b-only transform pNN $S/work/stage-a.out`; on a miss run stage A,
  verify and copy to the cache, then run stage B.

Cost model: `T_hand = Σ_i (V_hand,i + R_hand,i + c_B,i + O_hand,i)` with cold/invalidation misses
also paying `c_A + store`. Shell startup, hashing, filesystem lookup, copy/restore and storage are
all inside the timed region. The baseline is correct for all registered sessions because the
invalidation trigger changes a declared input's content; S4 probes are outside its declared
contract.

### 5.4 Candidate — restricted child-stage reuse only

Exact planned invocation (the `--child-stage-reuse` flag is a pilot-only mechanism; it does not
exist on `main` and this design order does not add it):

```
env -i PATH=/usr/bin:/bin LC_ALL=C TZ=UTC TMPDIR=$S/tmp \
  TRACEJIT_CACHE_DIR=$CACHE $TJ_PILOT run --admission always --child-stage-reuse \
  -- $S/bin/pipeline-driver <workload> pNN
```

For compilation, the planned candidate invocation adds `--contract compiler-runtime-v1` before
`--`, matching the controlled tier. The pilot branch must refuse any command other than the
registered restricted two-stage shape, and must never expose cached bytes or files before every
child guard passes.

Candidate mechanism restrictions:

1. Only producer child stage A is reused. Stage B, the driver and the outer process are always
   executed natively. No whole-command reuse, partial execution, admission optimisation or guard
   weakening is included.
2. The child record key is the observed child identity (executable identity, argv, cwd,
   environment, contract) plus the observed input state. Guards are compiled from the child's
   traced effects. No user-declared key is supplied by the harness.
3. On every hit, all child guards are validated synchronously before any cached stream byte or
   restored file is exposed to stage B. Validation includes full content checks for observed
   content inputs and the cached output's BLAKE3 address check (project contract §7). A failed
   guard or corrupt object produces a miss/recompute; stale bytes are never exposed.
4. If child effect closure cannot be established (unmodelled syscall, unguarded descriptor,
   shared state, nondeterministic observation), the candidate must fail closed: run stage A
   natively, expose no cached output, and record the refusal. It must not fall back to memoisation
   without closure.
5. Observable ordering is preserved: stream bytes reach stage B only after verification, stage B
   runs after stage A's verified result is complete (or after stage A completes or fails natively
   with its exact status), and exit status propagates exactly.

Cost model: `T_child` includes child capture and classification on the cold invocation and on
every miss, all lookup/guard/restore/replay/storage work on every hit, driver and stage B cost on
every invocation, and the engine's real fixed costs. No component is excluded.

---

## 6. Pre-registered thresholds and analysis

All thresholds and the analysis are fixed here, before any run. No threshold may be changed after
a run; no run may be repeated to obtain a better result; no optional stopping is allowed.

### 6.1 Thresholds

| item | pre-registered value |
| --- | --- |
| sessions per workload | 12 paired sessions, indices 1..12 |
| invocations per session | 12: 1 cold, 8 warm, 1 invalidated, 2 warm-after-recovery |
| parameters per session | distinct `p01`..`p12` in fixed order across all arms and sessions |
| arm order | fixed balanced Latin square: arm position rotates with `(s-1) mod 4`; no adaptive ordering |
| primary metric | total session wall time, sum of 12 invocation wall times, all capture/validation/lookup/storage/replay included |
| primary statistic per workload | `R_w = median over s of (1 - T_candidate,w,s / T_strongest,w,s)` (paired by session index) |
| interval | 95 % percentile bootstrap, 10,000 resamples of the 12 session pairs, fixed seed 20261215 |
| acceptance threshold | `R_w >= 0.20` with bootstrap 95 % CI lower bound > 0, on at least 2 of 3 workloads, after all correctness/closure/ordering gates pass |
| strongest baseline | lowest median total session wall time among baselines passing correctness on all registered invocations; ties broken by lower mean |
| drift probe | fixed non-economic `sha256sum` over a fixed 1 MiB file before and after each session; a session with > 10 % slowdown is drift-flagged |
| drift sensitivity | primary analysis keeps all 12 sessions; sensitivity analysis excludes drift-flagged sessions; a PASS requires the same `R_w >= 0.20` and CI lower bound > 0 in both analyses |
| tie / no-difference band | `|R_w| < 0.05` with 95 % CI containing 0 -> no economic difference |
| worse threshold | `R_w <= -0.05` with 95 % CI upper bound < 0 (candidate at least 5 % slower) |
| whole-command warm hits | must be 0; any warm hit invalidates the session and is reported |
| correctness mismatches | 0 allowed in any tested case |
| candidate whole-command key uniqueness | 12 distinct parameters produce 12 distinct whole-command keys per session |

### 6.2 Analysis

1. For each workload `w`, arm `a`, session `s`, compute `T_a,w,s` and retain all 12 invocations'
   raw wall times and phase components.
2. Check the correctness, closure and ordering gates (§9, §10) before any timing comparison. A
   failing candidate gate stops the pilot; no economic claim is made.
3. Determine the strongest applicable baseline for `w` by lowest median `T` among baselines that
   passed correctness on all registered sessions for `w`.
4. Compute `R_w` and the paired median difference in milliseconds (`median(T_strong - T_cand)`)
   with bootstrap 95 % CI. Also report the ratio of session medians as a secondary descriptive
   statistic; if the two disagree in sign, `R_w` is primary.
5. Report the same statistics against every baseline, not only the strongest, so a comparison
   against native, whole-command and handwritten caching is visible.
6. Apply the acceptance rule: ≥ 20 % reduction against the strongest applicable baseline on ≥ 2
   of 3 workloads, with CI lower bound > 0, in both primary and drift-sensitivity analyses.
7. Report all 12 sessions for every arm and workload; do not drop outliers. The drift sensitivity
   is the only pre-registered exclusion, and both results are reported.

Three workload-level comparisons are reported without a multiplicity correction because the
decision rule is a fixed conjunction on the observed reduction and bootstrap interval over three
named workloads; no p-value threshold is used.

### 6.3 What counts as no difference, and what counts as worse

Per workload, after correctness/closure/ordering gates pass:

- **Reduction (beneficial)** if `R_w > 0` and the 95 % CI lower bound > 0.
- **No difference** if `|R_w| < 0.05` and the 95 % CI contains 0; also report "positive but below
  threshold" if `0.05 <= R_w < 0.20` or the interval does not support 20 %.
- **Worse** if `R_w <= -0.05` and the 95 % CI upper bound < 0.

Overall pilot verdict:

- **SUPPORTED** only when all correctness/closure/ordering gates pass and acceptance is met
  (`R_w >= 0.20`, CI lower bound > 0 on ≥ 2 of 3 workloads, both primary and drift sensitivity).
- **NO DIFFERENCE** when all gates pass but acceptance is not met, and the candidate is not
  worse; specifically call it "no economic difference from the strongest baseline" when no-difference
  applies on at least 2 of 3 workloads, otherwise "insufficient economic improvement".
- **WORSE** when all gates except economics pass and `worse` applies on at least 2 of 3 workloads,
  or when the candidate's median is slower than the strongest baseline by > 5 % with a CI excluding
  zero on at least 2 workloads.
- **FAILED (fatal)** on any verified correctness discrepancy, any failure to establish child
  effect closure required for a workload, any observable ordering failure, any S1–S5 failure, or
  any protocol deviation that cannot be evaluated under the pre-registered rule.

Any fatal correctness/closure/ordering failure stops the pilot immediately and is reported
regardless of measured speed.

---

## 7. Session schedule and measurement

### 7.1 Sessions and states

For each workload, run 12 sessions (s = 1..12). Each session is paired across the four arms:
every arm receives the same session index, the same pristine inputs, the same parameter sequence
and the same invalidation mutation, in a fresh workspace and with a fresh cache directory for that
arm and session.

Within one session, the 12 invocations are fixed:

| invocation | parameter | state | required arm behaviour on this invocation |
| ---: | --- | --- | --- |
| 1 | p01 | cold | empty cache; producer must execute and be captured/stored |
| 2–9 | p02..p09 | warm | recorded producer should hit for candidate/handwritten; whole-command must not hit |
| — | — | invalidation trigger applied between 9 and 10 | declared input content changed, size and mtime restored |
| 10 | p10 | invalidated | producer must miss/recompute on the mutated input; stale output forbidden |
| 11–12 | p11, p12 | warm after recovery | repaired/new record should hit; stage B still runs |

The invalidation trigger for each workload is fixed in §3.2–§3.4. The harness records the input
digest before and after (they must differ), size (must not change), and restored `atime`/`mtime`.
Warm invocations use different parameter tokens and therefore different whole-command identities.

### 7.2 Paired arm order

All four arms run within the same session block, on the same host, with workspace reset and fresh
cache between arms. The arm order for session `s` is determined by `(s-1) mod 4` from the fixed
cyclic order (native, whole-command, handwritten, candidate); each arm occupies each position
three times over 12 sessions. No order is chosen after seeing timings. If a session is
drift-flagged, it is retained in the primary analysis and excluded only in the pre-registered
sensitivity analysis.

### 7.3 Timed region and reset

- Before each invocation, outside the timed region, the harness resets `work/` to empty, verifies
  the input tree and metadata equal the session pre-state (or the mutated state for invocation 10
  onward), and preserves the arm's cache directory. Workspace reset is not part of the invocation
  time but is identical across arms; cache state persists within the session as defined.
- The timer is `CLOCK_MONOTONIC` (nanosecond resolution), starting immediately before spawning the
  arm command and stopping after the whole process tree is reaped and any durable cache writes are
  complete. Wall time includes shell/engine/CLI startup, config, capture, tracing, validation,
  lookup, storage, replay, restore and stage B. For the handwritten arm it includes shell startup
  and coreutils. For the whole-command and candidate arms it includes the TraceJIT process and all
  its children.
- A fresh native oracle for the invocation's current input pre-state is run outside the timed
  region on an identical twin workspace; its observable result is the truth for comparison. Oracle
  and comparison time is not part of any arm's primary metric but is included in the feasibility
  cost estimate.
- Host drift probe: a fixed 1 MiB `sha256sum` probe is measured before and after each session;
  > 10 % slowdown flags the session as in §6.1.

### 7.4 Invocation validity

An invocation is invalid if the harness detects a setup error (wrong input digest, wrong size,
stale workspace, wrong parameter) before timing. Invalid invocations are retained and reported; a
session with an invalid invocation cannot be used for acceptance. No silent retry replaces a
valid timed invocation.

---

## 8. Primary metric

The single primary metric is **total session wall time** per workload, arm and session: the sum of
the 12 invocation wall times defined in §7.3. It includes capture, validation, lookup, storage and
replay, plus stage B, driver, engine startup, storage writes and restore. It excludes only the
harness's workspace reset, input mutation, fresh native oracle execution, and post-run comparison.
No secondary metric can substitute for it in the acceptance rule; secondary phase breakdowns,
per-hit costs, hit counts and cache sizes are reported descriptively.

---

## 9. Correctness gate

The candidate must produce exact native-equivalent observable results in every tested case. The
same observable comparison is checked for every baseline on the registered sessions.

1. **Every registered invocation** (12 sessions × 12 invocations × 3 workloads for the candidate;
   same for baselines): compare the observable tuple (§1) against the fresh native oracle for the
   same pre-state and parameter token. Require exact equality of stdout bytes, stderr bytes, exit
   status/signal, and every declared output file's content bytes, size, file type, permission bits
   and owner/group. Modification time is checked against the recorded restore rule, not against
   the fresh native wall-clock time.
2. **Whole-command key check**: verify 12 distinct whole-command keys per session and 0 served
   whole-command hits on warm invocations (S3).
3. **Invalidation correctness**: invocation 10 in every session must match the oracle on the
   mutated input; stale pre-mutation output is forbidden for every arm.
4. **Corrupt cache probe**: after a warm hit, the harness flips one byte in the cached stage A
   object (stream or file), runs the next invocation, and requires: no stale byte reaches stage B,
   stage B's output matches the fresh oracle, the record is repaired/recomputed, and a following
   invocation hits correctly. A cache corruption must never surface as a hit.
5. **Ordering and fail-closed probes**:
   - Corrupted-cache invocation must emit zero stage B stdout/stderr bytes before validation
     completes or recomputation starts; only the correct recomputed result is exposed.
   - Stage B ordering probe: a probe consumer writes one marker to stderr before reading its input
     and one marker to stdout after; observable stdout/stderr bytes and exit status must match the
     native oracle exactly.
   - Stage A failure probe: a probe input causes stage A to exit non-zero; the driver must exit
     non-zero, no cached success output may be exposed, and stdout/stderr must match the native
     oracle.
6. **Separation probes S4/S5** (§2): candidate must match fresh oracle or fail closed; a stale
   candidate hit fails.
7. **Closure recording check**: for every candidate hit, the retained record must show the child
   identity, observed effects, compiled guards and guard validation before replay; missing child
   effects or missing guards are a closure failure (S1/S5).

Any verified discrepancy on any tested case is a failure condition (§11) and stops the pilot.

---

## 10. Child effect closure and observable ordering requirements

These are pre-registered gates, not implementation details left to the operator.

### 10.1 Child effect closure

For each workload and child stage A, the candidate must establish and retain a complete closure of
the child's observable inputs and side effects, including at least:

- executable path identity and content digest; exact argv; cwd; entire inherited environment;
  execution contract;
- every file, directory, metadata item, statfs value, descriptor, pipe and mapping the child
  observed and could branch on;
- every side effect (stdout/stderr stream bytes, declared output files and metadata, directory
  changes, process exits/signals) that the child produces;
- inherited descriptors and shared-state conditions, with fail-closed refusal for unmodelled
  descriptors, shared `MAP_SHARED`, shared descriptor tables and unknown effects.

If any observed effect is unmodelled, nondeterministic, or lacks a guard, the candidate must not
reuse that child record. A workload where closure cannot be established cannot contribute to
acceptance; if closure fails on more than one workload, the acceptance condition (at least two of
three workloads) is not met.

### 10.2 Observable ordering

The candidate must preserve the native observable order:

- no cached stream byte or restored file is exposed before every child guard passes and the cached
  object's content address is verified;
- stage A's complete verified output is available to stage B before stage B reads it, exactly as
  in native execution; a partial file or partial stream is forbidden;
- stdout, stderr, file writes and exit status order across stage A, stage B and the driver match
  the native oracle in the ordering probes; separate stream capture must not reorder bytes within
  a stream or change status propagation;
- a failing stage A cannot be masked by a cached successful stage A record;
- fail closed on unmodelled descriptors, sibling interleaving or shared state.

---

## 11. Failure conditions

Any one of the following is a failure:

1. **Any verified correctness discrepancy** in the candidate in any tested case (registered
   invocation, corruption probe, invalidation, ordering probe, or S4/S5 probe), or a baseline
   failing correctness on its registered sessions. A candidate discrepancy is fatal and stops the
   pilot regardless of timing.
2. **Inability to establish child effect closure** for a workload, including missing observed
   inputs, unguarded effects, shared state, or a failure to fail closed. Closure failure on two or
   more workloads makes acceptance impossible.
3. **Failure to preserve observable ordering**, including exposure of unverified bytes, partial
   file/stream exposure, wrong interleaving or wrong exit-status propagation.
4. **Insufficient economic improvement**: acceptance not met (`R_w >= 0.20` with 95 % CI lower
   bound > 0 on fewer than two of three workloads, or failure in the pre-registered drift
   sensitivity analysis).
5. **Protocol violation**: any post-run threshold change, selective session/outlier removal,
   retry to improve a result, undeclared input change, or non-frozen fixture change.

Failure is reported with the failing check and retained evidence; it is not retried or hidden.
An economic failure is a negative result, not a correctness failure.

---

## 12. Pre-registration and records

- This `PROTOCOL.md` is the pre-registered protocol. Before any run, an independent review must
  accept it and a freeze record must commit the SHA-256 of this protocol, the fixture sources and
  generated inputs, the harness and analysis scripts, and the two TraceJIT binary digests
  (`TJ_MAIN`, `TJ_PILOT`).
- The analysis script must be committed and frozen before any run and must implement §6 exactly.
- No workload, benchmark, pilot, trace or measurement has been executed for this record. No
  production code, frozen TJ-E001 record, TJ-ALG-001 record or threshold was changed. Spend was
  zero.
- Feasibility, host limits, engine integration points, estimated cost and risks are in
  `research/tj-alg-002/FEASIBILITY.md`.
