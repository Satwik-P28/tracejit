# Project state

## Thesis

Infer observable dependencies of an unmodified Linux process and reuse computation only when safety is enforced. Fail closed. Correctness beats performance.

## Safety invariants

- Reuse only `PROVEN` and `GUARDED`. `UNKNOWN`, `NONDETERMINISTIC`, and `EMPIRICALLY_STABLE` never reuse in V1.
- `PROVEN` requires seccomp plus Landlock ABI 3+ actually installed.
- Every guard must pass before cached stdout, stderr, exit status, or files are exposed.
- Writable file-backed `MAP_SHARED` and anonymous `MAP_SHARED` are `UNKNOWN`. vDSO time is redirected or `UNKNOWN`.
- Path guards replay the pathname the process passed (no lexical `..` collapse). Uncertainty fails closed.
- Controlled execution (`--contract`) is a separate tier: its results are reproducible under that contract and are never mixed with native records.
- A status-flag rewrite is admitted only when it changes `O_NONBLOCK` alone, on a regular file this process opened, before it created any child.
- A descriptor-flag query is process-local only for a description this execution created; on an inherited descriptor the flags belong to whoever started us and are not guarded, so the query refuses.
- Admission (`--admission`) is an economic pre-trace decision only; it can never promote a record, bypass a guard, or change a classification.

## Architecture

`effects -> guards -> cache -> trace -> sandbox -> core -> cli`
Linux x86_64. ptrace. BLAKE3 CAS. SQLite. Whole-command reuse. Strict hashing. Synchronous guards.

## Engineering pass 001 (no engine change, one harness defect fixed)

- **Harness defect reproduced and fixed:** `benchmarks/differential/fuzz.py` reported
  `RESULT differential PASS` with `observed_reuse_cases: 0` — 108 cases, every refusal labelled
  `ok`. A refusal is now `refused-or-retraced`, a refusal whose bytes differ from the native
  twin is `INCORRECT_RUN`, the artifact carries `vacuous`, the run prints `VACUOUS`, and
  `--require-reuse` makes it exit 1. Verified both ways on this host.
- **New campaign** `benchmarks/pass001/adversarial.py`: reusable `cc -O0` fixtures (this host
  refuses `sed`/`wc`/`gzip`/`cp` as `Nondeterministic` via `getpid`, so the old corpus could not
  hit), native twin oracle, 13 axes. Three seeds: 0 incorrect hits, 0 incorrect runs, 3 observed
  reuses each. Covers same-size content with restored mtime, hard-link aliasing, a negative
  dependency appearing, partial-write pre-state, directory replacement, deleted/typed output
  pre-state, withdrawn permission, CAS corruption, environment change and inherited stdin
  offsets (5→5 reused, 5→0 refused).
- **Fresh decomposition** `benchmarks/pass001/decompose.py`: on this host a warm hit is
  **9.18–13.68× slower** than direct execution for a 1 KiB–1 MiB copy, over three committed
  runs of 30 samples each (`decompose/run-{1,2}` and the headline `decompose/`); hit IQR
  0.9–6.0 / 2.4–6.0 ms, p95 9.7–15.0 / 15.9–24.3 ms. Inside `runtime_ns`, restore is the
  median **79.1–88.8%** (3.06–9.20 ms, per-sample low 54–77%, p95 87–95%) and guard
  validation 9.6–16.8%; record decode is 1.5–3.5% and the residual is **≤0.1%** once the
  phases are split at the intervals the code uses (`record_decode_ns` is *inside* `runtime_ns`;
  `sqlite_query_ns` is before it; `decision_persist_ns` is additional). Pre-runtime is
  0.63–0.68 ms. Every committed artifact records `tree_dirty: false` and the commit it ran on.
  The only components above the 1.10× gate are the restore and guard validation, **neither
  removable**, so this pass ships **no** performance optimisation.
  Restore is dominated by two `fdatasync` (median 0.51–3.36 ms across runs of the same probe,
  p95 0.58–8.21); a directory fsync is 0.0005 ms, so the redundant pre-rename fsync is
  ~0.01% of a hit and was rejected on measurement rather than shipped.
  `process_startup_ns` is a quantized upper bound (10 ms quantum): the committed
  `startup_probe.c` reports 4.72–5.81 ms against a 0.38–0.46 ms whole-process wall, and
  `tracejit --version` is 0.67–0.78 ms. Never summed. No `strace` on this host, so the
  restore's own durability split is an inference from the probe, not a measurement.
- Eligibility on this host: eligible **1 of 29 attempted (3.45%)**, reused 1 (`/bin/true`).
  Blocker ranking: randomness 6, clock 5, failed `__pycache__` effect 4, short pipe read 2,
  `process_identity` 1, `system_information` 1. Unmodelled syscalls observed: `fstat` on an
  inherited fd 1 in 16 workloads, `fcntl` 5, `getrusage` 4 (a different aggregate). No
  eligibility extension was implemented.
- Report: `docs/ENGINEERING_PASS_001_REPORT.md`. Evidence:
  `benchmarks/results/pass001/`. No Rust file changed. CI now requires reuse for the shell
  corpus and runs the C corpus too (unverified: nothing was pushed).
- Limits found by review, not by the campaign: the content-hash guard **is** decisive for an
  in-place mutation here (the metadata failure falls back to the hash when mode/uid/gid are
  unchanged; the engine reports `file content changed`), while the artifact's
  `decision_reason` is too coarse to say so and now records `guard_failure` too; and
  `output_replaced_by_directory` is refused *before* the record is considered.

## Engineering pass 002 (engine change: atomic single-output restore, versioned timing)

- Branch `engineering/freebuff-major-pass-002`, from the preserved Pass 001 head
  `59d65a8`; merges with `origin/main` without conflicts. Pass 001 is **pushed** to
  `origin/engineering/freebuff-major-pass-001`; no PR tool exists here, so no draft PR.
- **Restoration:** exactly one output is one atomic mutation (`rename(2)`/`unlink(2)`), so the
  durable restore intent and the private backup namespace are skipped: there is no earlier
  output to roll back and no half-applied set to repair. Paired against the Pass 001 binary
  (30 samples, balanced order, equivalent pre-state): 1 KiB copy −1.466 ms (ratio 0.624),
  1 MiB copy −0.809 ms (0.859), one-output deletion −1.151 ms (0.669), all with a 95% CI
  below zero; the no-output control is unchanged, while the journalled control shifts by
  −0.120 ms (−3.2%) for a reason this pass does not explain (recorded, not claimed).
  Absolute levels move by up to 40% between runs on this host, so the claim is the sign and
  the paired interval, not the level. New integration test kills a real process between
  staging and the single rename: the pre-state is intact, no intent and no backup exist, and
  the next run restores and reuses.
- **Restoration profiling** (`TRACEJIT_RESTORE_PROFILE=1`): `RestoreTimings` per call; 150
  profiles (90 atomic, 30 journalled, 30 with no restore path). Candidate medians:
  1 KiB copy total 1.641 ms (staging 1.112, `sync_data` 1.019, dir sync 0.455, apply 0.025),
  1 MiB total 4.160 ms (3.496 / 2.562 / 0.565 / 0.036), deletion 1.399 ms (0.927 / 0.856 /
  0.382 / 0.023). `measured: false` means unavailable, not zero; `defects()` detects double
  counting and overstated buckets.
- **Admission evaluated, not changed** (`cargo run -p tracejit-core --release --example
  pass002_admission`): on 10-invocation sessions built from the measured components, `Always`
  costs 164.48 ms on the mixed matrix vs 265.68 ms for the production `auto` and 409.91 ms
  for `never`; `auto` leaves 101.20 ms of regret because the 6 ms floor and the 2× rule block
  reuse, and on the 1 MiB workload it traces only after paying a cold run and missing the
  first hit. The default stays `never`: one host, one session length and a synthetic
  repetition are not the held-out evidence a default change needs, and `Always` loses 6.05 ms
  on the journalled control.
- **Timing model:** `PhaseTimings` schema 1 (legacy) or 2, plus `restore_recovery_ns` and the
  nested `restore` profile. `timing::PHASES` classifies every interval as measured /
  inclusive / exclusive / quantized and inside / before / after / outside `runtime_ns`;
  `timing::validate` flags a bucket larger than the hit interval and exclusive buckets that
  sum to more than it; `describe` publishes the split and `not_additive` under `timing` in
  `--json`. The quantized startup is never added. No existing field was reinterpreted.
- **CI:** `benchmarks/differential/fuzz.py` assigns one of 7 categories per case
  (`VERIFIED_REUSE`, `VERIFIED_DEOPTIMIZATION`, `EXPECTED_REFUSAL`, `INCORRECT_REUSE`,
  `INCORRECT_EXECUTION`, `INCONCLUSIVE`, `ENVIRONMENT_UNSUPPORTED`), requires a verified
  case and fails on an unsupported environment; `--require-reuse` additionally requires
  `VERIFIED_REUSE`. `benchmarks/differential/test_qualification.py` (10 tests) injects each
  false pass and requires the gate to refuse it; the workflow runs it before the corpus.
- **Economics:** cumulative cost for 5/10/25/50 invocations is an arithmetic projection of
  the measured cold run and steady-state hit (candidate 1 MiB copy: 30.1/60.9/153.2/307.1 ms).
  The artifact's native column disagrees with its own `native_execution_ns` for
  `stdout-filter-1m` (8.8 ms at n=5 vs 9.570 ms), so only the trace column is used.
- **Admission:** no change. The hit got ~1 ms cheaper, so the break-even moves, but this pass
  collected no held-out regret for any policy; the default stays `never`.
- **Eligibility:** the inherited-descriptor `fstat` is **not** admitted. Measured
  counterexample: another process changes the file's size, the recorded output is stale, and
  the engine refuses and serves the native bytes; the inherited pipe identity differs per run.
  12 of 16 census commands are blocked *only* by that observation, so admitting it would
  remove 12 classification errors and add **0** safe reusable workloads without a content
  guard. New unmodelled calls on `cp`: `copy_file_range`, `ioctl(TIOCGWINSZ)`.
- Gates: fmt, clippy, `cargo test --workspace`, MSRV `+1.89.0`, release build, restore set
  under `TRACEJIT_REQUIRE_PROVEN=1` — all exit 0. Report:
  `docs/ENGINEERING_PASS_002_REPORT.md`; evidence: `benchmarks/results/pass002/`.

## Current state (public research beta, v0.3.0-beta.1)

- Release candidate: **`0.3.0-beta.1`**, named from the qualified `0.3.0-alpha.1` candidate after
  the release-gate correctness fixes below. **Not yet published**: the repository owner authorised
  publication, but this build environment has no GitHub credentials (no token, no `gh`, anonymous
  reads only), so the tag and release could not be created here. The exact commands, at the release
  revision `9f07f7b`, are `docs/RELEASE_QUALIFICATION_V03.md` §12. The `v0.2.0-beta.1` release is
  unchanged.
- Phase AF/AF1/AF2 work is on `research/phase-af`; the AF1 head and its workflow conclusions are in
  `docs/PHASE_AF1_REPORT.md`, the AF2 correctness patch and its release-gate follow-up in
  `docs/PHASE_AF2_REPORT.md` §1–§7.
- **The last open correctness defects are closed (release gates).** Recovery of an interrupted
  restore first decided what to delete from a generated file name, so a pre-existing file at a
  planned backup path could have been deleted, and the intent could name a path it did not create.
  Backups now live in an exclusively created `0700` namespace per destination directory, the intent
  records each link's `(device, inode)` identity, and a taken name is never adopted. Recovery then
  still accepted a directory on name, owner and mode alone, so an empty `0700` directory with the
  generated name could be removed. Schema 3 (`restore-intent.v3.<pid>.json`) records an
  unguessable 128-bit token written inside each directory the transaction created; recovery
  requires that token, and requires the directory to hold nothing but it. Pinned by a real
  `SIGKILL` at `after-intent` with a planted file at one namespace path and a planted empty
  directory at the other, plus unit regressions for every rejected path and directory shape.
- **Phase AF2 replaced the prefix-wide `TRACEJIT_TEST_*` identity exclusion.** It was unsound: an
  application-visible variable with that prefix was skipped in the lookup key while still reaching
  the child, so a record made while it was *absent* was replayed after it appeared (reproduced on
  the AF1 head with a minimal C `getenv` program). The exclusion is now a closed list of
  supervisor-only knobs (`SUPERVISOR_INSTRUMENTATION`) that are *removed from the child's
  environment* before the identity is computed. Every other variable, including other
  `TRACEJIT_TEST_*` names, is hashed and forwarded like any other application environment.
- **Phase AF2 made the restore intent write-ahead.** The intent is now persisted before the first
  hard-link backup exists and names every link the restore will create, so a killed restore cannot
  leave an unnamed second link. Recovery unlinks a recorded path only when it is provably a backup
  of a recorded destination (recorded namespace token, recorded inode identity, regular file, not
  the destination), and recovery takes the same `<cache root>/restore.lock` as restoration.
- Version under qualification: **`0.3.0-beta.1`**, a public research beta. The published beta
  `v0.2.0-beta.1` (`7a594b9`) is untouched and is not replaced.
- Enforcement is qualified on a Landlock ABI 8 host, including enforced reuse, with the full
  lifecycle asserted (11/11) and exercised by hosted CI.
- A real `SIGKILL` during a two-output restore now has a passing experiment: the next run refuses
  the hit, retraces to correct bytes, cleans up its backups, and later reuse succeeds. Multi-output
  restoration is still not crash-atomic.
- The pinned benchmark input is acquired with a verified fallback chain, bounded timeouts and
  retries, and digest-checked before atomic promotion; a corrupt cached archive is removed and
  repaired.
- The authoritative current status is `docs/PHASE_AF1_REPORT.md`; the contract is
  `docs/FINAL_CORRECTNESS_CONTRACT.md`; release evidence is `docs/RELEASE_QUALIFICATION_V03.md`.

## Phase AF (from `b81242d`)

- Enforcement lifecycle qualified end to end on a capable host: GUARDED → `PROVEN` → Reused
  `PROVEN` → mutation → deopt → `PROVEN`. Producer-style commands still cannot reach `PROVEN`.
- Four sandbox policy tests plus two integration regressions added; `PROVEN` redefined in public
  docs as "the policy was installed and the execution observed under it", not as an equivalence
  proof.
- Publication tables are generated from raw evidence (`benchmarks/phase_af/build_tables.py`,
  8 tables, 10 integrity tests); no benchmark number in the paper is transcribed by hand.
- Claims corrected: 5.22× / 80.84% for the bzip2 session against native, Firebuild 3119.4 ms as an
  applicability baseline only, four explicit break-even definitions, and the 95 ms replay figure
  restated as a serial cost model rather than a lower bound.
- `scripts/phase_k4_restore_fault.sh` repaired: its fault hooks are environment variables, and the
  environment is part of the cache key, so the old version never reached the restore path; the
  cache also lived inside the observed directory. The soft-fail scenario now proves it reached
  `restore_outputs`; the hard-kill scenario reports `SKIP` here.
- `0.3.0-alpha.1` packaged and qualified, then renamed `0.3.0-beta.1`; `0.3.0-beta.1` is rebuilt
  and qualified from the clean post-merge revision. Nothing is published or tagged.
- Public-beta material is in place: `docs/RESEARCH_GUIDELINES.md`,
  `docs/EXTERNAL_BENCHMARK_REPRODUCTION.md`, the research/branch policy in `ROADMAP.md`, the
  research and benchmark issue templates, and `docs/PUBLIC_RELEASE_AUDIT.md` for the release audit.
- Research launch: `docs/RESEARCH_PROPOSALS.md` states the five open experiments (enforceably
  immutable inputs, generalized runtime determinism, predictive economic admission, scientific
  pipeline integration, independent benchmark reproduction) with hypothesis, prior art, harness and
  acceptance criteria. None has been started.

## Phase AC (correctness recovery, output semantics, non-compiler workloads)

- PR #44's `tar-create` cold mismatch was a **benchmark fixture defect**: twins prepared at
  different wall-clock times, and `tar` serialises member mtimes. 81/120 reproduced, 0/200 after
  preparing once and cloning with metadata preserved; the harness now gates on a pre-state
  metadata comparison.
- Restored outputs keep their **recorded** mtime, so a `make`/`ar` chain can skip an archive
  update (reproduced on Lua 5.4.6 + zlib 1.3.1). Kept deliberately (`docs/OUTPUT_RESTORE_SEMANTICS.md`).
- Field-precise metadata guards audited and **not** adopted; a 9-mutation matrix shows the
  conservative guard is load-bearing.
- Non-compiler niche is real but narrow: `bzip2`/`gzip` on multi-megabyte artifacts, `sed` on
  large text (n=25 savings 85 %/65 %/51 %). `xz`, `tar`, `sort`, `awk`, `perl` refuse.

## Phase AE (`research/phase-ad`, from `98cbb84`)

- Corrected Phase AD's measurement defects: cold-inclusive and steady-state sessions are now
  separate; every invocation carries its own engine decision, exit status, output oracle and
  cache size; break-even is `ceil((C-H)/(D-H))` with a floor of 2; cache footprint and peak RSS
  are measured per arm and defined (`docs/PHASE_AE_REPORT.md`).
- Firebuild 0.8.2 (pinned debs) and 0.8.6.2 (pinned source build) both measured. 0.8.6.2
  **does** cache `gzip -k` (1.67× faster than TraceJIT there) and still refuses `bzip2 -k`;
  `docs/FIREBUILD_CROSS_VERSION_RESULTS.md`.
- Phase AD's "Firebuild performs unvalidated reuse" claim is **retracted**: Firebuild validates
  recorded inputs by content hash at reuse. Two measured distinctions survive: default Firebuild
  replays stale clock output, and it replays a corrupted cached blob
  (`docs/COMPETITIVE_EVIDENCE_AUDIT.md`).
- Two userspaces on one kernel (glibc 2.39 guarded reuse works; glibc 2.42 correct but no reuse
  because `allocator-entropy-v1` is libc-build specific); no Landlock anywhere, so `--enforce`
  never reuses and never labels `PROVEN` (`docs/MULTI_ENVIRONMENT_VALIDATION.md`).
- TOCTOU corrected: one surviving validation pass; a mutation after it serves stale bytes. The
  race is measured, not assumed (`docs/TOCTOU_CORRECTNESS_BOUNDARY.md`).
- Verified replay profiled against measured bounds; no product optimisation promoted
  (`docs/VALIDATED_REPLAY_PERFORMANCE.md`).

## Phase AD (`research/phase-ad`, based on `3f054ed`)

- Firebuild 0.8.2 (pinned Ubuntu debs, user prefix, no root) compared on this host: it does not
  cache timestamp-preserving file-output commands (`gzip -k`, `bzip2 -k`, `objcopy`) and it
  replays clock-dependent commands by default (`ignore-time-queries`) while TraceJIT refuses
  them. TraceJIT's artifact niche is 3–64× faster than native and faster than Firebuild; tuned
  Firebuild beats TraceJIT on `sed` and cheap stdout filters (`docs/FIREBUILD_COMPARISON.md`).
- Authentic artifact scale (Linux 6.6.50 archive, 1/10/100 MiB): integer break-even 2 for every
  compression workload, "never" for hash-only work ≤10 MiB, 9 at 100 MiB
  (`docs/ARTIFACT_BENCHMARKS.md`).
- Descriptor audit: `tar` blocks on inherited `F_GETFD` plus a realtime clock read and a socket
  control; `xz` blocks on `F_SETFL(O_NONBLOCK)` on its own pipes. Promoting inherited `F_GETFD`
  is sound but changed 0/48 census cells, so it was reverted; a unit test pins the refusal
  (`docs/INHERITED_DESCRIPTOR_SEMANTICS.md`).
- Admission audited (24-step mixed session: `always` 1229 ms, `auto` 1285 ms, `never` 1663 ms,
  direct 1639 ms, oracle 653 ms). No production change (`docs/ECONOMIC_ADMISSION.md`).
- TOCTOU window unchanged; no Landlock here (`capability,selinux`), so `PROVEN` is unenforced.
  Full report: `docs/PHASE_AD_REPORT.md`. Paper verdict **B**.

## Phase 11 (corrective review, declared-input baseline, manifest ablations)

- **Corrective-release review:** `main` and `fix/public-hidden-channels` are siblings off the
  published tag (`9f07f7b`). The published binary replays all three hidden channels on an ordinary
  invocation (reproduced); the corrective binary skips all three. Of seven review properties, four
  hold and three fail: explicit reuse does not disclose its conditional nature, and an unusable or
  corrupt cache root still aborts ordinary execution. Full detail: `CORRECTIVE_RELEASE_FINAL_REVIEW.md`.
  Release verdict: **conditional**, not ready as it stands.
- **Declared-input baseline:** `benchmarks/declared_input/` (standalone, not a workspace member)
  beats TraceJIT on hit latency at every size except 16 MiB vs CLI, and serves a **measured stale
  hit** when an undeclared `GZIP` variable changes. Discovery, not latency, is TraceJIT's measured
  advantage. Detail: `DECLARED_ACTION_BASELINE.md`.
- **Eligibility is narrower than reported:** on glibc 2.39 `gzip -k`, `bzip2`, `cat`, `wc`, `sed`,
  `sha256sum` and `/bin/echo` all refuse as `Nondeterministic` (`getrandom`); only `gzip -c` and
  `/bin/true` are reused. Detail: `REALISTIC_SESSION_BENCHMARKS.md`.
- **Manifest representation:** independent zstd compression already cuts manifest bytes 57.5%/58.6%
  (`docs/`/`crates/`, 40 revisions), so the persistent Merkle directory DAG was **not** built;
  adjacent deltas reach −93.5%/−97.5% and beat Git's trees, but their reconstruction depth is
  unmeasured. Detail: `STRUCTURAL_MANIFEST_COMPRESSION.md`.
- Hosted CI still unexecuted; the matrix is `.github/workflows/phase11-matrix.yml`. Phase 11 index:
  `PHASE11_REPORT.md`.

## Phase 12

Bounded campaign on dependency precision, plus the corrective release gate.
`PHASE12_REPORT.md`, `CORRECTIVE_QUALIFICATION.md`, evidence in
`benchmarks/results/generations12/`.

- Corrective line (`phase12/corrective-gate`, off `ec607ab`): the three Phase 11 property failures
  are fixed. `admission = never` with no enforcement and no contract now opens **no cache**, so an
  unusable or corrupt cache cannot abort a native run; a served hit prints
  `reuse conditional (assumes syscall-mediated observations; not certified)` and `--json` carries
  `reuse_assumption`. P3/P6/P7 pass; P5 does not exist on this line. `cargo fmt`, workspace Clippy,
  `cargo test --workspace` and `linux_integration` (90 tests) all pass. Not published.
- Group S fixture: an allocation-free C workload (`fixtures/workload.c`). Allocation matters — on
  this glibc the malloc path reads `getrandom`, so allocating programs are `Nondeterministic`.
  Nine of twelve authentic candidates refuse for that or an adjacent reason.
- Result: the declared-input oracle cache wins at every size (0.65× native, 95 % CI 0.63–0.73);
  TraceJIT's conditional cache is 2.70× native (2.50–3.01) at 100 files despite 94.8 % hits, beats
  the conservative declaration at 500 files (1.5–1.6×), and reuses **never** at 2,000 files.
- New mechanism defect: the `DirectoryEnumerated` guard records raw `getdents64` payloads, so it only
  validates while the listing fits one 32 KiB read. Reuse holds at 852 entries and fails at 902.
- Discovery-to-contract gate **not passed**: closure is complete on the fixture and survives 11/11
  adversarial cases, but the per-hit cost is process start, identity, SQLite and guard validation —
  not contract processing — and no authentic workload has a dependency set worth compiling.

## Phase 13 — stateful observation validation, process termination, economic crossover

- Process termination is typed end to end: `Termination::{Exited, Signaled}` in the trace, the cache
  record, the report and `--json`. A child killed by a signal now reports 128 + signal (never a
  masked 0), `exit 143` and `SIGTERM` are distinguishable in machine-readable output, and a
  signal-terminated execution is never reused. Records from before the change are retraced once when
  their status is in 128–255. The wrapper returns a numeric status; it does not re-raise signals.
- Root cause of the Phase 12 directory collapse: the guard compared bytes the kernel never writes.
  `getdents64` leaves alignment padding inside each record as it found it, so records carried
  unrelated stack residue while the replay buffer was zeroed. The fix records and compares the
  kernel-initialized prefix (`directory_initialized_prefix`) plus the syscall return value.
  Repaired reuse holds from 100 to 10,000 entries; the Phase 12 binary deoptimized from 902 up.
  Programs that read that padding are outside the syscall-mediated contract (12/12 distinct native
  digests over one unchanged directory).
- 23-case directory matrix: 0 incorrect hits. Seeks, `dup`, shared `fork` descriptions and >1 MiB
  transcripts are refused. The validate-to-restore race is unchanged and was observed (13/20
  concurrent insertions produced a hit stale at comparison time).
- Economic result (5,600 invocations, 0 incorrect hits): intensity alone does not make discovery
  beat a correct declaration. At 100 files the conservative declaration wins at every intensity
  (50 ms: 66.8 % vs 53.2 % saved); at 2,000 files it collapses (45–55 ms per hit) and TraceJIT wins
  from 50 ms upward (+48 % to +80 %). The stationary cost model fits tracing (±35 %) and fails for
  declaration (up to +357 %), so it needs a declaration-size term.
- Authentic: `gzip -9 -c` over three real revisions reuses correctly (Guarded, 9 dependencies),
  but its content closure is one file, so external validity for "synthetic mutations only" is
  blocked. Census unchanged: `/bin/true` and `gzip` reuse; `xz`/`tar`/`python3` are unknown
  semantics (`fcntl`, failed `__pycache__` writes); `sed`/`awk`/`git`/`cc` are nondeterministic.
- `A5`/session remains unavailable on a feature-matched binary; the batch line predates the
  corrective semantics and was not merged. Hosted CI, MSRV and the Landlock tier remain unexecuted.
- Report: `PHASE13_REPORT.md`. Evidence: `benchmarks/results/generations13/`.

## Phase 14 — semantic reuse research (prototypes, not engine)

- Three certificate families implemented outside the engine: shortest paths (distances + tight
  predecessors), maximum flow (feasible flow + min cut), top-k (sorted result + boundary + floor
  bound). Each has a full verifier and a change-local verifier; 14,640 trials, 0 incorrect accepts.
- Change-local verification is proved equivalent to full verification for all three and measured at
  0.0004-0.067 ms against 0.08-91.7 ms recomputation.
- Economic result: certificate reuse **loses** to incremental shortest-path repair (0.179 vs 0.017 ms
  per query) and is a wash against a maintained top-k index, but **wins** for max flow (0.043 vs
  0.278 ms warm start and 0.383 ms recompute) at the sizes tested, on synthetic data only.
- Two negative structural results: certificate selection has no coverage structure here (survival
  depends only on predecessor-set size), and the certificate order is a join-semilattice without
  meets. Nothing was integrated; no engine commit came from this phase.
- Report: `PHASE14_REPORT.md`. Memory: `research/` (STATE, CLAIMS, HYPOTHESES, FORMAL_RESULTS,
  FAILURES, APPLICATION_MATRIX, WORLD_CLASS_SCORECARD). Evidence: `research/evidence/`.

## Phase 15 — dynamic optimization, minimum-cut lattices, certificate sensitivity

- Isolated research crate `crates/tracejit-reuse` (not a dependency of the engine): exact flow
  certificates, fixed-cut and monotone-decrease delta verifiers, residual refresh, the residual SCC
  minimum-cut lattice, exact witness relocation, portfolio selection, Dinic/push-relabel/Edmonds–Karp
  and an exhaustive min-cut oracle. 17,768 correctness trials, 1,120 held-out session queries, 0
  incorrect accepts.
- **Corrected the Phase 14 economics.** The reported "break-even survival probability" was
  `(N−H)/(M−H) = 1 − H/N`, the complement of the threshold. The correct threshold is `H/N` (0.043 for
  flow, 0.0019 for shortest paths, 0.00015 for top-k). The contradiction between a 0.938 hit rate and
  a 0.957 "requirement" was an inversion, plus a pilot/holdout population difference and asymmetric
  construction accounting. `PHASE14_REPORT.md` §W records the correction; `research/evidence15/
  economics_audit.json` has every intermediate quantity.
- **Positive result (synthetic, one host).** Composing an `O(|Δ|)` certificate check with a strong warm
  start beats the warm start by **3.9×** and recomputation by **51×** on held-out mixed-capacity
  sessions; the monotone-decrease fast path is **61×** faster than the warm start by median session
  cost. The certificate *alone* loses to the warm start (0.0087 vs 0.0041 ms/query): verification is
  0.02 µs, so survival and the fallback cost decide.
- **Negative structural result.** No fixed portfolio of minimum cuts beats one adaptively relocated
  cut (Lemma 16), and measured `k=3,5` portfolios never exceeded `k=1`. The coverage structure that
  Phase 14's shortest-path certificates lacked *does* exist here, but adaptivity dominates it.
- Proofs: `research/FORMAL_RESULTS15.md` (Lemmas 9–17). Paper proofs only; exhaustive finite checks
  substitute, recorded as blocked for machine verification.
- Authentic dynamic max-flow data remains unavailable (no network, no dataset), so the composition is
  not claimed for real workloads. Report: `PHASE15_REPORT.md`; evidence: `research/evidence15/`;
  reproduction: `bash research/reproduce15.sh`.

## Known limitations

- Metadata guards include `accessed_ns`, which the traced command's own reads update. Commands
  that `stat` before reading (`strip`, `objcopy`, `unzip`) classify `Guarded` then deoptimise.
- Cache-hit fixed cost is ~11 ms plus ~6 ms of strict hashing; commands under ~15 ms are net
  losses on a hit, which is what `--admission auto` exists for.
- Large-output restoration dominates big outputs; reflink is unavailable on ext4.
- Multi-output restore: single-path rename atomic; soft rollback verified; hard-kill is not
  crash-atomic. Restore-intent refuses the next HIT.
- Validate→restore TOCTOU residual remains; guards run once, immediately before the restore.
- `rustc` needs `statx`, `prctl`, create-only `eventfd2` and a procfs decision before eligibility.
- Landlock is unavailable on this host, so `PROVEN`/sandbox tests SKIP.
- Firebuild evidence is version-, configuration- and host-specific: 0.8.2, 0.8.6.2, default /
  tuned / strict, Linux 6.1.102, one operator. 0.8.6.2 caches `gzip -k` and not `bzip2 -k`.
- Reuse on an unaudited libc is unavailable for malloc-using programs; `allocator-entropy-v1`
  is admitted only for the audited 2.39 build.

## Validation

```bash
cargo fmt --all -- --check
cargo clippy --workspace --all-targets --all-features -- -D warnings
cargo test --workspace
cargo test -p tracejit-cli --test linux_integration -- --test-threads=4
cargo build --workspace --release
python3 scripts/modelcheck/check_state_machines.py
python3 benchmarks/realworld_v2/test_harness.py
bash scripts/phase_k4_restore_fault.sh
python3 benchmarks/realworld_v2/runner.py --tracejit target/release/tracejit --mode both \
  --policies native,compiler-runtime-v1 --splits dev --reps-scale 0.25 --output-dir /tmp/smoke \
  --vendor /tmp/ac-vendor
```

Historical phase narratives live in `docs/PHASE_*_REPORT.md`; gate evidence in
`benchmarks/results/`.

Phase 13 commits: repair `c103b58` (cherry-picked onto the corrective branch as `5fedfbd`), research `7c1543e`. Phase 15 integrated the corrective, Phase 13 and Phase 14 lines into `phase15/integration` on top of `origin/main` `abc3198`; `main` now carries that integration plus the parallel `research/evolution/` Phase 15 line (`4c9d9a3`) merged in. Exact refs are in `PHASE15_REPORT.md` §P. Nothing is tagged or published.

Phase 13 commits: repair `c103b58` (cherry-picked onto the corrective branch as `5fedfbd`), research `7c1543e`. Branches `phase13/corrective-signals` and `phase13/integration` are local; nothing was pushed, merged into `main`, tagged or published.

## Phase 15 — autonomous verified algorithm discovery (`research/evolution/`)

Isolated stdlib-Python research engine. This host has no Rust toolchain, so **no engine claim
is made** and nothing here is linked into or executed by the crates.

- Base commit: `phase14/semantic-reuse` (`a36404f`), 11 ahead of `origin/main` (`abc3198`).
- Domains activated: A (exact dynamic top-k) and D (dependency invalidation). B was already
  falsified in Phase 14, C needs a compiled solver, E has no recovered baseline.
- Resolves Phase 14 F8: with a single metric (examinations) the top-k question has a single
  answer — certified reuse cannot beat a maintained sorted index; the earlier sign flip was a
  metric artifact, not a disagreement about the algorithm (N15-1).
- Results: Lemma A1 (break-even, after one self-detected correction N15-5), Lemma A2 (no
  scan-free top-k repair), D1 (cone-intersection exactness), D2 (input-closed states form a
  distributive lattice — this phase's own duality conjecture was false, N15-4), D3 (closure =
  minimum sound certificate), D4 (re-derives Phase-14 Lemma 3 on every DAG with ≤4 nodes).
- Dependency verification over 126 cases: guarded 3,137 examinations vs recompute 13,186 and
  forward propagation 16,882, all exact; the advantage vanishes exactly when the change set
  lies inside the target's cone (D5).
- Campaigns A–G pass; verifier fault injection 9/9 detected; 45 infrastructure tests pass.
- Reproduction is a clean directory plus a separate interpreter on one host, not a second
  machine. Stage 8 (symbolic) is blocked: no solver, no network. Holdouts are synthetic.

```bash
python3 research/evolution/campaigns.py --campaign all
python3 -m unittest discover -s research/evolution/tests -v
```

Docs: `research/evolution/README.md`, `FORMAL_RESULTS_PHASE15.md`,
`constitution/CONSTITUTION.md`, `reports/*.md`, `state/latest.md`.

