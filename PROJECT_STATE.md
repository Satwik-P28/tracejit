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

## TJ-WO-02 — FIFO-safe inode-flag probes (`fix/tj-wo-02-fifo-inode-probe`)

- Issue #126: `inode_restriction_present` in `tracejit-cache`, `inode_flags` in
  `tracejit-guards` (and now the third copy in `tracejit-trace`) used path-based `File::open`,
  which blocks on a FIFO swapped in at an output path. All three now open with
  `O_NOFOLLOW | O_NONBLOCK`, inspect the opened descriptor, refuse non-regular replacements and
  symlinks, and fail closed. The cache and trace probes also bind the opened descriptor's
  device/inode to the inspected metadata when available.
- Regression tests fail before the fix: FIFO capture, destination inspection and trace output
  metadata probes time out on base `f35ccf1` (and trace base after the `main` merge), replacement
  inode and symlink are wrongly accepted, and the guard probe times out. After the fix all pass;
  regular files and directories still pass. Branch merged current `main` (`72a2fc6`) without
  force-push. Draft PR only; not merged.

## Architecture

`effects -> guards -> cache -> trace -> sandbox -> core -> cli`
Linux x86_64. ptrace. BLAKE3 CAS. SQLite. Whole-command reuse. Strict hashing. Synchronous guards.

## Test infrastructure: the signal-termination hang (TJ-INFRA-001)

- **Root cause supported for the reproduced background-launch failures.**
  `phase13_signal_semantics::signal_termination_is_numeric_and_never_zero` asks the kernel to kill
  its fixture with `SIGINT`, and that takes effect only while `SIGINT` has its default action. In
  the reproduced failures the disposition was ignored before the test started: `bash` and `dash`
  set `SIGINT` and `SIGQUIT` to `SIG_IGN` for an asynchronous command when job control is off,
  `nohup` adds `SIGHUP`, and `execve` keeps an ignored disposition (only caught handlers are reset).
  So it reached the test binary, `tracejit` and the traced fixture, the fixture's self-directed
  `tgkill(SIGINT)` did nothing, and it stayed in its `pause()` loop. `tracejit` waited in `waitpid`
  because no child state ever changed, and its reader threads waited for pipes that never closed.
  Nothing failed and nothing finished.
- **What was observed.** In every replica the tracee showed `State: S`, a `SigIgn` mask with the
  `SIGINT` bit set, and `wchan=__do_sys_pause`; the tracer showed `wchan=do_wait`. The condition was
  reproduced 3/3 under load and 1/1 through `cargo test ... &` from a non-interactive shell, and did
  not appear in the foreground single-test or full-workspace runs. The foreground runs observed
  here inherited default dispositions, which is the difference between them and the reproduced
  failures. The launch conditions of the earlier recorded full runs are not documented, so tying
  those records to this mechanism is an inference, not an observation.
- **Other causes were not needed to explain the observed replicas.** The foreground runs of the same
  file and of the whole workspace passed without them. A `/proc` snapshot shows the disposition in
  force, not where it came from, so this record does not claim a snapshot rules out a disposition
  installed earlier by another test thread. It says those explanations were not needed for the
  replicas that were reproduced, and no shared handler, unreleased lock, library-side pipe or
  harness/background-thread deadlock was observed as the acting cause.
- **Fix, test side only.** `run_contained()` in `phase13_signal_semantics.rs` sets `SIGHUP`,
  `SIGINT` and `SIGQUIT` to `SIG_DFL` and clears the signal mask in the child it creates, and the
  spawn fails if that setup fails. Only `SIGINT` is demonstrated to be necessary; the other two are
  normalised because the same launchers change them together. No engine code, admission rule or
  existing assertion changed.
- **What the deadlines cover, and in what order.** One invocation gets a 60 s execution deadline,
  measured from a successful spawn to the first observed exit. On expiry, or on a wait failure, the
  helper kills the child and its process group, then takes a best-effort process-tree snapshot, and
  then reaps. The snapshot and the reap share one 5 s cleanup budget, and the destructor's two
  attempts share that same budget rather than getting one each, so the budget bounds the whole
  destructor. None of this bounds the whole test: fixture compilation, the spawn call itself and
  fixture setup are outside it.
- **Containment is a validated configuration.** A top-level invocation gets its own process group. A
  nested test run is given a group of its own, and the marker it passes must name its parent *and*
  match a process group its own pid leads. That is a process-relationship check: it shows the
  relationships a supervising caller produces, and it does not prove that the caller owns a
  supervisor with a live timeout. A marker inherited from a launcher, an empty value or a mismatched
  one fails the check, so the run falls back to a group of its own. The probe reports the group the
  child was *observed* in and compares it with the group the parent leads; a group it cannot read is
  reported as unobservable, and a third, unexpected group is reported as unexpected, so neither
  counts as contained. A group kill reaches the descendants that stayed in that group, and only when
  the kill succeeds; a child that leaves the group is out of reach. Observed during a nested run:
  one process group for the inner test binary, `tracejit` and the fixture.
- **Regression tests and demonstration.** `the_signal_precondition_is_set_in_the_child_not_inherited_from_the_runner`,
  `an_ignored_sigint_inherited_from_the_runner_cannot_hang_the_signal_case`,
  `a_stalled_nested_worker_is_killed_by_the_outer_deadline`,
  `a_panicking_owner_still_kills_its_child`,
  `the_containment_decision_is_verified_and_contains_a_stalled_grandchild` and
  `nested_containment_is_established_and_a_stray_marker_is_rejected`. Each negative test spawns the
  child first, takes ownership of each process it starts as soon as its pid appears, and only then
  makes a blocking call or an assertion. Ownership is a pidfd opened while the process exists, and
  termination goes through that handle, so the kernel refuses a signal to a process that merely
  reused the number. When no pidfd can be opened, the guard refuses to terminate and reports that
  instead of falling back to a number. A process whose number cannot be read is recorded as an
  obligation the test could not establish, and that record survives a later passing assertion. This
  is not a guarantee for every path: no guard can exist before the process it owns.
  Observed with the gate `scripts/signal-harness-mutations.sh`. It requires the named test to report
  FAILED with its own assertion text, keeps the applied diff, the exit status, the failing assertion
  and a byte comparison with the original, restores the source after every case, and exits nonzero
  for any case it cannot apply or does not detect. Forcing the containment choice to either value,
  forcing the traced-run helper to create a group, and removing the group kill are all detected, and
  the source is restored. With the signal setup removed the two signal regressions fail loudly:
  one on the inherited mask bits, the other at its 60 s deadline, not by hanging.
- **Observed results.** The unfiltered `cargo test --workspace` run recorded for this round passed
  with 420 passed, 0 failed, 1 ignored; `cargo fmt --all -- --check` and strict Clippy
  `-D warnings` were clean. The fixture compiler path has the containment marker removed, so it
  cannot inherit harness state. The previously skipped test ran and passed in the unfiltered runs
  observed here, and `cargo test ... &` from a non-interactive shell, which hung 3/3 before, passed.
  These are observations about the runs made, not a guarantee for every host or launcher.
- **Residual risk, not fixed here.** Two follow-ups are recorded and not started: a general
  per-test watchdog for the workspace, so a stalled test fails through an independent boundary, and
  a research task on making the engine's signal dispositions transparent to the traced program. The
  tracer cannot tell "the traced program is still running" from "the traced program will never
  report again": a command that ignores every signal and spins keeps `tracejit` alive by design, and
  only the test deadline bounds it. The process snapshot
  follows `/proc/<pid>/task/<tid>/children` for every thread while a process exists, so it is
  evidence and not an authoritative inventory. The workspace has no general per-test time limit, so
  a future test that assumes a default signal disposition must state it the same way.

## TJ-WO-01 — restore rollback keeps the only backup and the restore intent

- A failed restore that also failed to roll back could delete its last backup and clear the
  restore intent, losing the only copy and the record needed for recovery. Rollback now keeps
  every backup whose rollback rename failed, removes the other planned backups, keeps the
  namespace token while a surviving link exists, and clears the restore intent only when
  rollback and cleanup fully unwound the transaction. Three regression tests cover the failure
  sequence and adjacent cases. On `fix/tj-wo-01-restore-rollback` (draft PR #127, not merged).

## Current state (public research beta, v0.3.0-beta.1)

- Release candidate: **`0.3.0-beta.1`**, named from the qualified `0.3.0-alpha.1` candidate after
  the release-gate correctness fixes below. **Not yet published**: the repository owner authorised
  publication, but this build environment has no GitHub credentials (no token, no `gh`, anonymous
  reads only), so the tag and release could not be created here. The exact commands, at the release
  revision `9f07f7b`, are `docs/RELEASE_QUALIFICATION_V03.md` §12. The `v0.2.0-beta.1` release is
  unchanged.
- **A destination lost at the backup link is a refusal, not an abort (TJ-T2-002).** `linkat` cannot
  link an inode whose link count already reached zero, so a concurrent rename over a destination
  made `fs::hard_link` return `ENOENT` during a hit, and that was reported as a fatal
  `CacheError::Io`: the command aborted with exit 1 and the workspace untouched. `NotFound` now maps
  to `OutputPrecondition` carrying the destination path, so the existing fallback retraces;   every other link error stays fatal, and so does any outcome whose cleanup cannot be proven complete.
  Cleanup on that failure path now attempts every planned backup link, keeps the first failure, keeps
  the namespace ownership token while a link survives, and clears the restore intent only after
  cleanup is complete; an incomplete cleanup reports `RestorationRollback` and keeps the intent, so
  recovery can still name the links. On `fix/backup-link-enoent-refusal` (draft PR, not merged).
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

## TJ-ADMIT-001 — adaptive admission (`feature/tj-admit-001-adaptive-admission`)

- B2 reproduces exactly from `benchmarks/results/phaseaa/results.json` (sha256 `9fa3e85f…`):
  `C = 95.93 + 1.119 D`, `H = 38.18 + 0.048 D`, 14 of 20 timed rows are net losses, and
  `gcc-noopt-compile` needs 128 repeats after the cold run (129 invocations). Break-even is the
  harness definition `max(1, ceil((C-D)/(D-H)))`; both units are stated in the record.
- Revision 2 replaced the imported B2 fit with **measurements of this host**
  (`calibrate_host.py`): a hit ceiling of 35.606 ms, a premium ceiling of 29.560 ms and a minimum
  hit of 0.919 ms. Revision 3 calls them **estimates, not bounds**: three committed runs measured
  35.606 / 22.652 / 29.028 ms (hit) and 29.560 / 9.020 / 14.942 ms (premium), the constants are the
  largest hit, largest premium and smallest minimum of the three, and a unit test derives them from
  the three evidence files. A per-identity measurement replaces the estimate; there is no
  extrapolation gate. A refuted identity may spend one budgeted exploration trace (2 s cumulative per
  cache, charged before it runs), and only when the charge can be repaid within 10 reuses.
- Opt-in `--admission adaptive`: admit when `p (D - H) >= 1.25 (C - D)` with
  `p = (hits + 0.5)/(hits + deopts + 1)`, refusing with no direct sample, a run shorter than every
  measured hit, a measured hit dearer than the run, no observed repeat, or a failing margin. Default
  remains `never`; the decision only selects the existing direct or traced path.
- Revision 3 closed the three blockers of the second review (`research/tj-admit-001-review.md`
  §10–§17): a completed run keeps its result when a bookkeeping write fails (`an_admission_write_
  failure_keeps_the_completed_native_result`); `direct_ns` is written only by a native execution,
  with no blend (`the_direct_column_holds_only_the_native_sample`); and the first hit after a trace
  judges the record once on measurement, retiring a loser permanently
  (`measured_evidence_retires_a_record_the_rule_would_refuse`).
- Revision 4 closed the four blockers of the third review (`research/tj-admit-001-review.md`
  §18–§26): a stamp whose write is refused is remembered in memory and refuses the record for the life
  of the process (`a_refused_stamp_refuses_the_record_for_the_life_of_the_process`); two record numbers
  now match their evidence (the run-3 calibration sha is `e650df1a…`, and the revision-4 run writes
  three stamps per abandoning identity, not nine); the short-command CLI test accepts the gate the rule
  actually produces and passed 6 of 6 in five full-file runs; and a refused record write keeps a
  restored hit (`a_record_write_failure_keeps_the_restored_hit`). Every measuring policy honours the
  stamp, and `abandonment` ignores a sample older than 30 days. The branch merges `main` `c0a24f7`;
  only `.gitignore` conflicted and both sides are kept.
- Revision 5 closed the fourth review (`research/tj-admit-001-review.md` §27–§35). **B19 was still open**: a
  process-local refusal bounds nothing when `tracejit run` is one process per command, and the reviewer
  measured three invocations serving a refused record. An adaptive hit now writes a durable **pending
  evaluation** to the cache before any output is restored (`admission_pending`, schema 5); if that write
  fails the command runs natively, and the claim is cleared only after the decision is committed
  (`an_unrecordable_pending_evaluation_runs_natively`, `an_uncleared_pending_evaluation_is_never_reused`,
  both across five separate processes, plus `a_pending_evaluation_refuses_the_record_until_it_is_cleared`).
  Both remaining `put_execution` calls are non-fatal
  (`a_refused_record_write_before_an_enforced_retrace_keeps_the_run`); B28 was a wrong premise (`always`
  never reads the stamp, `always_does_not_consult_the_abandonment_stamp`); and §0 now says the net figure
  is `cpu-spin` alone. No admission rule, guard, constant or threshold changed.
- Offline on this host's own measured rows (5 identities, 5 invocations each): **+1,109.44 ms**
  against never-admitting, **−390.43 ms** against always-admitting, and one record abandoned. The
  revision-1 evaluation on the 20 host-A rows is kept as a historical benchmark (+3,982.49 ms
  against always) and is no longer the rule's basis.
- End to end (5 workloads × 5 invocations × 3 rounds, fresh cache per arm): **225 invocations**, gate
  passed on every one for stdout bytes, **stderr bytes**, exit status and the **16 MiB restored output
  file's content, mode and size** (12 restores in the always arm, 3 in the adaptive arm, which abandons
  after one hit). The revision-5 run prints: `file-writer` abandons its record and ends **191.11 ms
  better than always** (2 of 3 rounds; round 0 loses 24.67 ms); `tiny-true` is refused and ends 8.61 ms
  worse than always, which is tracejit's own startup; `small-gzip` is traced, abandoned and ends 33.57 ms
  worse. Totals are **+1,492.60 ms better than native** and 670.62 ms worse than always, and that net is
  `cpu-spin` alone: the other four lose 289.38 ms together. This host's measured hits are 0.9–35.6 ms.
  The revision-4 run's figures are kept in the record (§7, §14.7).
- Record: `research/tj-admit-001/REPORT.md`; scripts and evidence beside it. The restore finding (a
  hit is 95.5 % restore, 26.01 of 27.24 ms; median per-hit share) is durable at `main` in
  `research/tj-restore-001/README.md` and `session.json` (merged as PR #91, `c0a24f7`).
  `verify_restore_share.py` recomputes that record's arms (0.9499 off, 0.7842 on) from a
  byte-identical session copy shipped in `evidence/`.

## TJ-ECON-001 — measured cost decomposition (`research/tj-econ-001/`)

- Branch `research/tj-econ-001-cost-decomposition`, branch point `main` `082cc98` (`origin/main`
  is `b8ea79c`, four merges ahead). Protocol text frozen at `90d69c0` before the study run;
  amendment A1 (timing arm uses the default presentation, not `--json`) written before it. The
  harness that produced the evidence is the version committed in `9afbf98`, not the freeze version.
  No commit shows that harness existing before the measurement; the freeze covers `PROTOCOL.md`
  only. The pilot in `evidence/pilot-raw.json` is the only committed support for A1's chronology.
  Zero spend, no product change, nothing merged.
- Eight benign local workloads on synthetic instances (fixed LCG stream, 64 KiB/1 MiB/16 MiB).
  Four admitted: `/bin/true` and `gzip -c` at three sizes. Four refused: `gzip -kf` for `getrandom`;
  `wc`, `cat`, `sed` because they `fstat` the stdout pipe the supervisor gives them (the refusal
  survives redirecting the CLI's stdout to a file).
- Hit cost has a large unattributed residual on small workloads and a delivery cost on large
  outputs. Delivery is 27.9 % at 64 KiB, 36.0 % at 1 MiB, 26.4 % for `/bin/true` and 52.9 % on the
  one 16 MiB workload admitted (presentation is separate from the frozen delivery definition).
  Input and output grow together in every admitted workload, so the rows cannot separate them.
  Break-even is 1 at 1 MiB and 16 MiB on the median, never at 64 KiB and `/bin/true` (`H > D`); one
  of ten 1 MiB hits flips it to 2.
- Defect found, not fixed: `process_startup_ns` is derived from `/proc/self/stat` start time in
  `_SC_CLK_TCK` ticks (10 ms here), so it is biased up and exceeds the whole hit wall on 3 of 4
  admitted workloads. Retrospective correction (branch `research/tj-econ-001-correction`,
  `research/tj-econ-001/CORRECTION.md`): the startup field, the fixed total and share that include
  it, the accounted total and every U/H value are withdrawn; true startup time remains unknown and
  the corrected residual still includes startup. Dispositions: H1 `REJECTED_UNCHANGED`, H2
  `SUPPORTED_BY_POSTHOC_LOWER_BOUND` (0.527 ms non-startup sum next to 0.401 ms native latency), H3
  `UNGRADABLE_MEASUREMENT_DEFECT` (18.7% corrected residual), H4 `CONSISTENCY_CHECK_ONLY`. Original
  raw data, analyzer and historical `analysis.json` are unchanged; corrected analyzer and derived
  result are `analyze_correction.py` and `evidence/analysis-correction.json`.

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

## P0 observation-completeness audit (branch `research/p0-observation-completeness-audit`, base `8718b9a`)

- Preregistered 109-case campaign, amended to 111 records / 109 distinct specifications, and
  re-run after a second review. Corrected runs `run-c`/`run-d` come from the clean tree `ea5683f`:
  108 reconstructions fully verified, 3 partial (`META-01`, `META-10`, `NEG-05`) and excluded.
  Counted outcomes: 39 hits (27 native core matches, 1 controlled case with unverified contract
  semantics, 7 supported-contract false hits, 4 planted controls), 52 deoptimised, 12 identity
  misses, 5 refusals.
- **Blocking finding (metadata-only, not fixed):** the mode of a restored output is replayed from
  the record. `umask` is not in the reuse identity and `Guard::OutputPrestate` compares only the
  destination's pre-state class. **Seven** reproductions, each verified twice: `PROC-01/03/04/08`,
  `FD-06`, `RESTORE-02/03`; content, stdout, stderr and exit matched every time. `PROC-08` (warm
  `Deoptimized`, decision `Reused`, 20/20 guards, restored 0644 vs fresh 0600) is the case the
  original verdict precedence had concealed.
- Precision corrections: unreadable pre-state content now makes a reconstruction partial rather
  than valid; hardlink topology is compared as canonical inode groups; timestamp differences are
  classified as documented output boundary (13 hits), measurement-induced input atime (15 hits) or
  unexplained (0) — no hit is timestamp-identical.
- Control accounting (review R3, recomputed from stored records in `raw/recomputed-r3/`):
  verified-reconstruction population 43 demonstrated invalidations of 54, 11 non-reuse without a
  warm hit, 27 native verified positive hits, 1 controlled hit with unverified equivalence
  (`CONTRACT-01`), 13 failed positives; partial population 3 observed transitions. 46 is the
  observed warm-hit-to-non-hit total, not a verified-control count.
- The reproducer separates defect reproduction from the corrective-acceptance branch. Acceptance
  permits a correction to refuse admission from the cold invocation onward and requires a present
  expected output with the recipe's fresh mode; the fixture is rebuilt from source each run.
  14/14 trials reproduced; acceptance mode correctly rejects the current behaviour.
- Contract §1 includes output metadata and §11 does not list output mode, so either umask plus
  destination-mode guarding or mode recomputation at restoration is required; narrowing the
  contract is rejected. No production change was made; corrective implementation awaits review.
- Non-blocking: atime guards deoptimise read+stat commands (removal suggestion withdrawn);
  directory outputs are never restorable; `append`/self-overwrite correctly never re-hit.
- Validation: `cargo fmt --check`, `cargo clippy -D warnings`, `cargo test --workspace` 332 passed
  / 0 failed (28 binaries); 63 harness tests pass.
- Docs: `docs/P0_OBSERVATION_COMPLETENESS_AUDIT.md`, `research/p0/PROTOCOL.md` §14,
  `research/p0/README.md`; evidence in `research/p0/campaign/raw/` (R3 populations in
  `raw/recomputed-r3/`).

## P0-F1 output-permission design gate (branch `fix/output-prestate-permission-soundness`)

- Base is the merged audit: `2dd1272711e09fea79c8fa3d803bc32425c66acb` (PR #78 approved at
  `b9d3b7e`). This branch is **design only**: no `crates/` file is modified, no guard, cache or
  restore behaviour changes, and no production implementation is authorized until the design is
  independently approved.
- Design: `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md`. It maps the seven accepted counterexamples to
  three production gaps (truncating opens record no destination pre-state; umask is ignored as a
  known internal syscall; restoration replays the recorded mode), then specifies a per-output
  `OutputCreation` capture + guard with umask, destination prestate, parent setgid and ACL
  obligations, artifact/record version gates for legacy records, an explicit refusal policy, and
  the preregistered regression matrix.
- Chosen over umask-in-identity (total key change and no existing-destination coverage),
  mode-only guards (misses all umask cases), and mode recomputation at restore (racy umask, no ACL
  model, violates recorded-metadata contract).
- **Design review 01: CHANGES REQUIRED at `f8c858b`.** The six blocking findings (B1 observable
  umask; B2 complete credential context; B3 ordered permission effects; B4 operation-specific
  authorization; B5 special-bit and restoration postconditions; B6 structural completeness) are
  closed in the revised `docs/P0_F1_OUTPUT_PERMISSION_DESIGN.md` (P0-F1-D2). The revision adds the
  supported/refused/limitation contract, an ordered `PermissionTimeline` with inode lifetimes, a
  typed `SYS_umask` model with entry/exit checks, enforced per-obligation credential digests,
  per-operation parent/authorization obligations, staged-metadata verification before publication,
  an obligation manifest with a construction/admission bijection, and the amended regression
  matrix. Architecture retained; no production change.
- **Design review 02: CHANGES REQUIRED at `38009aa`.** The six review-01 findings remain closed at
  design level; review 02 asks for six bounded corrections and nine regression specifications, all
  incorporated in the same document (P0-F1-D3). C1: decide shared `fs_struct` state from parsed
  `clone`/`clone3` flags (not the ptrace event class, which follows the child's exit signal) and
  normalize umask arguments and returns to `0777`. C2: separate `chmod` from `chown`
  (`CAP_FOWNER` vs `CAP_CHOWN`) and define an enforceable credential domain over user namespace and
  LSM label. C3: occurrence-specific obligation identities and logical inode lifetimes. C4: parent
  access ACLs, parent inode flags, rename-destination ownership, recorded access mode,
  filesystem/mount context and a confirmed-absence vs unresolved probe taxonomy; the default-ACL
  precedence description is corrected. C5: compare normalized `07777` modes with a separate file
  type, because the recorded `st_mode` includes `S_IFREG`. C6: reconcile ordinary effects,
  observations and guards independently so a jointly omitted observation and guard still fails.
  Nine new regression rows are indexed in §7.10. No production change; implementation still awaits
  independent approval. Phase D requires reproducing all seven counterexamples on a freshly built
  original-base binary and 14/14 sound acceptance trials on a freshly built corrected binary.

### P0-F1 Phase D: permission layer implemented and measured (`fix/output-prestate-permission-soundness`)

- Implemented the approved D3 design in production code: a permission effect/observation model with
  ordered `ObligationId`s and an obligation manifest (schema 2), trace capture for write-capable
  opens, `umask`, metadata changes, delete/rename and fork/exec credential state, four new guards
  (`Permission`, `ProcessUmask`, `CredentialDomain`, `FilesystemContext`), output artifact version 3
  with normalized mode and staged-metadata verification, and an admission gate that reconciles
  ordinary effects, observations and compiled guards before any reuse.
- Counterexamples: all seven reproduce 14/14 on a freshly built `2dd1272` binary. `R-UMASK-RETURN`
  is also a real divergence and is covered by the inherited-mask guard. The corrected binary passes
  14/14 sound acceptance trials and 6/6 umask/mask-normalization trials; `cargo test --workspace`
  is green (including 91 `linux_integration` tests).
- Performance: hit path +0.7 ms (filter) and +1.2 ms (output) median; cold path unchanged.
- Evidence: `docs/P0_F1_PHASE_D_EVIDENCE.md`. Not merged; no self-approval.

### P0-F1 Phase D, Implementation Revision 2 (review of `c84ba73`, findings B1–B8)

- **B1 closed:** the creation guard no longer treats an absent and an existing destination as
  interchangeable. It requires the recorded external destination class or the class the creation
  itself produced (mode, uid, gid, type, `nlink`), and refuses everything else; exclusive creates
  require confirmed absence. The review's predicted incorrect hit (record 0644 with an absent
  destination, reuse with a 0600 destination under the same umask) reproduces on the reviewed
  binary and is refused by Revision 2. Accessibility is a negative on `c84ba73` (already refused
  by the output precondition); ownership cannot be created unprivileged and is skipped with its
  `EPERM`.
- **B2 closed:** admission anchors are occurrence-specific `(sequence, kind, path)` decisions, not
  `(pid, path)`; creations count only for `O_CREAT` opens; the compiled guard vector must equal
  `compile(manifest)` in order; artifacts must equal the manifest's final post-state. New
  `permission_admission_tests` cover jointly omitted observations and guards, payload tampering,
  missing intermediate operations and artifact mismatches.
- **B3 closed:** rename validates both endpoints' type, metadata, ownership, link count, parents
  (including sticky authorization) and metadata extensions; unsound internal transitions are
  refused. The two rename differentials are negatives on `c84ba73` (the pre-existing fingerprint
  refuses a recreated source and a changed destination), preserved as such; the new guard is
  covered positively at unit and integration level. The earlier report that a rename test was
  modified at `c84ba73` is withdrawn — it was not.
- **B4 closed:** mount identity is real (`statfs` `f_type`/`fsid`, `st_dev`, kernel mount id,
  `ro`/`idmapped`); pre-Revision-2 records without a mount id, id-mapped, read-only and
  unsupported filesystems are refused; parent fallback only for confirmed absence. Bind-mount and
  id-mapped differentials need `CAP_SYS_ADMIN` and are skipped.
- **B5 closed:** entry capture and exit consistency for permission-relevant syscalls, descriptor-
  bound open observations, lifetimes bound to `(dev, ino)`, ambiguous recycling refused.
- **B6 closed:** set-user-ID/set-group-ID or capability-bearing executables are refused
  independently of an observed credential change (reproduced as an eligibility gap on `c84ba73`).
- **B7 closed:** ACL/capability/inode-flag outputs and parents are refused at capture; staged and
  published metadata are verified with rollback; artifact↔obligation correspondence is exact
  (reproduced as an eligibility gap on `c84ba73`).
- **B8 closed:** raw records with provenance are committed under
  `research/p0/campaign/raw/revision2/`; the harness selects the binary explicitly, compares every
  decision against a fresh native execution, and preserves negative, skipped and positive-control
  outcomes. Fourteen original trials 14/14 sound, umask trials 6/6 sound, `cargo test --workspace`
  357 passed / 0 failed, strict Clippy `-D warnings` and `cargo fmt --check` clean.
- **Performance, re-measured after the B1 removal:** five sessions with the roles swapped in one
  of them (20 trials each): output-hit median 7.322 → 7.599 ms (+3.8% by median of session
  medians; individual sessions −3.3% to +17.7%), filter-hit 4.204 → 3.857 ms (−8.3%), cold path
  within noise. The reported +16.0% lies inside the session-to-session spread rather than being a
  stable figure; a small residual output-hit cost is real and no optimisation was attempted
  (deferred). Records: `research/p0/campaign/raw/revision2/perf*.json` plus
  `perf.provenance.json`.
- Evidence: `docs/P0_F1_PHASE_D_EVIDENCE.md` §8. Not merged; no self-approval.

### P0-F1 Phase D, Implementation Revision 3 (review of `ac9de00`, findings B1–B5, B7, B8)

- **B1 closed by establishing equivalence, not by deleting the rule:** a repeat creation onto a
  present destination now also requires that the live destination opens with the recorded access
  mode and credentials and carries no set-user-ID/set-group-ID/sticky bit; a creation whose produced
  mode carries a special bit is refused at capture. The regression
  `a_created_output_the_recorded_open_could_not_write_is_not_reused` (fixture case
  `create_then_readonly`) distinguishes a successful creation from a failed existing-file open.
  Both Revision 3 differentials are **negatives on `ac9de00`** — `R3-B1-READONLY` was already
  refused by the Revision 1 restore precondition and `R3-B1-SPECIAL` produces no divergent output,
  because the fixture's own final `chmod` restores the bit — but on `ac9de00` both records were
  admitted (`cold_eligible: true`) and Revision 3 refuses them.
- **B2 closed:** initial umask, credential domain, operation identities and lifetime classes are
  derived independently in `ManifestDerivation` and reconciled separately in core (B == C, A == B ==
  C, A ⊇ B, lifetime containment). One capture bug is fixed: the rename destination occurrence
  recorded `RenameSource`, so both occurrences shared a kind. Three tests drop a required
  observation together with its manifest entry and guard and require detection.
- **B3 closed:** sticky replacement authorization uses the live entry owner on both endpoints; a
  rename's internal source is validated against its creation anchor or refused.
- **B4 closed:** `filesystem_identity` requires two agreeing non-zero `fdinfo` mount-id probes, one
  fully understood `mountinfo` entry whose `major:minor` equals `st_dev`, and only allowlisted
  optional fields; anything else is a refusal returned as a reason, not a fallback.
- **B5 closed:** `LifetimeTable` binds created lifetimes to the descriptor's `(dev, ino)`,
  revalidates existing path associations by identity, and refuses retired inodes; entry-time mask,
  parent and credentials are sampled at entry and re-checked at exit.
- **B7 closed:** publication is verified transaction-aware against the staged identity and the
  private backup link; metadata outcomes are captured and must be `Succeeded`; artifact lifetime
  correspondence is exact.
- **B8 closed:** the Revision 2 corpus was re-run unchanged on both binaries (18 sound, 2 disclosed
  `EPERM` skips, 4 real positive controls, 14 refusals, 0 failures on each), the original 14 minimal
  trials and 6 umask trials are 14/14 and 6/6 sound, and the Revision 3 differentials are 4/4 sound
  on Revision 3 and 4/4 negatives on `ac9de00`. Records: `research/p0/campaign/raw/revision3/`
  beside the preserved `raw/revision2/`.
- **Performance reconciled by pair:** `perf_reconcile.py` normalizes every committed session's
  declared roles and reports base→R1, R1→R2 and R2→R3 separately. Base→R1 is the only pair with a
  consistent sign across sessions (+0.43 ms filter, +0.63 ms output); R1→R2 and R2→R3 deltas change
  sign across sessions and their ranges straddle zero, so the earlier “+3.8% output” figure is not a
  stable cost on this host. Hits 20/20 in every session; no optimisation attempted.
- Verification: `cargo test --workspace` 378 passed / 0 failed / 1 ignored, `linux_integration` 93,
  strict Clippy `-D warnings` and `cargo fmt --check` clean. Evidence: `docs/P0_F1_PHASE_D_EVIDENCE.md`
  §9. Not merged; no self-approval.

### P0-F1 Phase D, Implementation Revision 4 (review of `0e4281b`, findings B2, B4, B5, B7, B8)

- **B2 closed by making one anchor name one class:** the ordinary `FileWrite` effect carries a
  captured `FileWriteSemantic` (`Create`, `ExistingWrite`, `Metadata`, `Unrecorded`) instead of
  `CreateOrModify`, and core requires observed class == effect class == exactly one class per
  anchor; an `Unrecorded` anchor or an anchor that still admits several classes is a refusal. A
  metadata-*preserving* change now records `ExistingWrite` (the strict rule caught that capture bug
  in `metadata_preserving_program_reuses_and_replays_mode_and_times`). Regressions:
  `a_captured_semantic_narrows_every_anchor_to_one_class`,
  `an_unrecorded_semantic_is_refused_as_indistinguishable`,
  `an_operation_that_contradicts_the_captured_semantic_is_refused`.
- **B4 closed with a real predicate:** `MountIdMapping { Unverified, Absent, Present }` from
  `statx(STATX_MNT_ID_UNIQUE)` + `statmount(457)` uidmap/gidmap/supported masks replaces the
  `mountinfo` `idmapped` token (also removed from the allowlist), and only `Absent` is admissible.
  A real id-mapped mount cannot be built here (nested user namespaces `EPERM`, `mount_setattr` idmap
  `EINVAL`), recorded as a skip with the refusal pinned by
  `a_mount_without_a_verified_absence_of_an_id_mapping_is_refused`.
- **B5 closed throughout the table:** `retire()` purges path and inode associations, `existing()`
  checks retirement before the cache, `created()` refuses a retired number, `inode_lifetime()`
  refuses one. Reproduced end to end: `R4-B5-RETIRED-CREATE` is admitted (`Guarded`) on `0e4281b`
  and refused as `Unknown` / `Ineligible` on Revision 4. Accepted cost: delete-then-recreate is no
  longer recordable when the filesystem recycles the number (design `R-INODE-RECYCLE`), so
  `superseded_delete_does_not_pin_the_next_run_to_the_old_bytes` became
  `a_delete_then_recreate_that_recycles_the_inode_number_is_refused`.
- **B7 prepublication closed:** `verify_destination_before_publication` runs inside the apply loop
  after the backups and before `apply_output` (absence vs plan, backed-up identity, `nlink == 2`,
  `allows_create`, ACL/capability/flag digests), with rollback of what was applied. Reproduced end
  to end with the restore paused after the backups and a foreign replacement: `0e4281b` reuses,
  destroys the foreign inode and publishes 0644 where the oracle leaves 0600; Revision 4 refuses,
  the foreign inode survives and the delivered mode equals the oracle.
- **B7 final metadata state closed:** `PermissionExpectation::Metadata` records the observed
  post-operation `PathState` and core compares it with the artifact's final permission state, so a
  success marker or the requested mode is no longer sufficient. The review's cleared-set-GID
  construction needs `CAP_CHOWN` here and is a recorded skip.
- **B8 closed:** Revision 2 corpus 18 sound / 2 skipped / 0 failures and Revision 3 differentials
  4/4 sound on both binaries; the Revision 4 counterexamples are 4/4 reproduced on `0e4281b` and
  4/4 sound on Revision 4. Records: `research/p0/campaign/raw/revision4/` (binary sha256, git head,
  driver hashes, compiler, kernel, python, `TMPDIR` filesystem per file).
- Verification: `cargo test --workspace` 387 passed / 0 failed / 1 ignored, `linux_integration` 93,
  strict Clippy `-D warnings` and `cargo fmt --check` clean. Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §10. Not merged; no self-approval; no optimisation attempted.

### P0-F1 Phase D, Implementation Revision 5 (review of `1052ef6`, three corrections)

- **Prepublication permission state closed:** `RestoreBackup` records the mode, UID and GID the
  plan validated, and `verify_destination_before_publication` compares the live destination against
  them next to the inode identity and link count. The destination and the rollback link are one
  inode, so an in-place `chmod`/`chown` after validation was invisible to both. Reproduced
  (`R5-B7-PREPUBLICATION-PERMISSION`): on the reviewed binary a paused restore publishes the
  record's 0644 over a destination mutated to 0600 and destroys the mutated inode (2/2); Revision 5
  refuses, the inode survives and the retraced run delivers the oracle's 0600 (2/2). Regressions:
  `permission_artifact_tests::an_in_place_permission_change_after_the_backup_is_refused_before_publication`,
  `linux_integration::an_in_place_permission_mutation_after_the_backup_is_refused`.
- **Creation observations preserved:** `bind_creation_post_state`, which wrote the artifact's final
  metadata into the creation's descriptor-observed `produced` and made the correspondence check
  compare the artifact with a copy of itself, is removed. A later final state is carried in a
  distinct `CreationTransition { sequence, final_state }`, filled only when recorded succeeded
  metadata observations connect `produced` to it; the guard admits the transition state only then,
  and correspondence re-walks the chain and refuses a payload it cannot reach. Regression:
  `permission_admission_tests::a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition`.
  Reaching the old behaviour through an honest record is argued, not shown: the rewrite only fired
  when `produced` and the artifact differed, and the mutation is recorded in that case. The
  construction attempt is a `SKIPPED` declaration with no executed trial (`counts.skipped: 0`).
- **The original acceptance campaign is now executed on the final binary** (`143a45a`, release
  sha256 `d7a137cb…`): the amended 111-record campaign (108 verified, 3 partial) gives 31 hits
  (26 native core-matching, 1 controlled with unverified equivalence, 4 planted and detected),
  **0 unsupported false hits**, 63 deoptimised, 12 identity misses, 5 refusals; the 14 minimal
  trials are 14/14 sound and the 6 umask trials 6/6 sound. Control accounting recomputed from the
  records (`recompute_r5.py`, `raw/revision5/control-accounting.json`): verified population 108 —
  43 demonstrated invalidations of 54, 11 non-reuse without a warm hit, 26 native verified positive
  hits, 1 controlled with unverified equivalence, 14 failed positives; partial population 3 — 3
  observed transitions; 46 observed warm-hit→non-hit transitions overall. The seven supported false
  hits of the pre-correction records are gone. `RESTORE-06` moved from a verified positive to a
  refusal by Revision 4's `R-INODE-RECYCLE` rule; an attribution run on the same case reproduces
  that refusal.
- Verification: `cargo test --workspace` 390 passed / 0 failed / 1 ignored, `linux_integration` 94,
  strict Clippy `-D warnings` and `cargo fmt --check` clean. Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §11. Not merged; no self-approval; no optimisation attempted.

### P0-F1 Phase D, review of `975ba6b` (three findings, no measurement re-run)

- **R5-B1 strict transition chronology:** every metadata occurrence a `CreationTransition` names
  must be strictly after the creation and strictly after the occurrence before it. The review's
  reversed `[5, 4]` record is refused at admission.
- **R5-B2 independent history:** `relevant_metadata_history` rebuilds the ordered metadata history of
  the anchored lifetime from the obligation records alone and `walk_metadata_history` refuses an
  unexplained input state and compares the terminal state with the artifact. The construction path
  no longer skips non-matching occurrences, stops early or omits the transition, and an artifact
  that equals the creation state while its lifetime records a later mutation is refused. Nine
  malformed-record unit tests cover accept, reversed, duplicate, pre-creation, omitted mutation,
  unexplained state, ignored mutation, wrong lifetime or pathname, and a failed metadata operation.
- **R5-B3 descriptor target identity:** `fchmod`, `fchown`, `ftruncate` and `utimensat(fd, NULL, ...)`
  resolve through `descriptor_metadata_path`, which refuses a descriptor `/proc/<pid>/fd/<fd>` shows
  as unlinked, unresolvable or naming a different inode than its stored path. An orphan and its
  replacement have different inode numbers, so the retired-inode rule alone did not cover it.
  Refusal only; no descriptor-state model. Unlink precedence is unchanged, as instructed.
- **Merge:** PR #80 merged as `b3bbe9d`; this branch merged that commit with `PROJECT_STATE.md`
  reconciled by keeping both sections. `git diff b3bbe9d -- research/tj-r001` is empty, so every PR
  #80 artifact is unchanged, and the production crates are the reviewed #79 files plus these three
  repairs. Both claim boundaries stand: neither PR establishes the other's claim.
- **No measurement re-run and no reported number changed.** The campaign, corpora and verification
  counts remain those of `975ba6b`. Verification: `cargo fmt --all -- --check` clean; strict Clippy
  `-D warnings` exit 0; `cargo test --workspace -- --skip
  signal_termination_is_numeric_and_never_zero` 399 passed / 0 failed / 1 ignored with `TMPDIR` on
  the ext4 workspace volume; `linux_integration` 94 passed; the skipped test passes alone and hangs
  in a full run on the untouched `975ba6b` too, so that hang is a host property. The authorised
  regression suite is unchanged on a release build of this tree (sha256 `0a104add…`): minimal 14/14,
  umask 6/6, corpora 26 sound / 2 skipped / 0 failed, prepublication differential 2/2 sound, and its
  records went to `/tmp`, not over the committed evidence. Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §12. Not merged; no self-approval; no optimisation attempted.
- **Wording correction (round 6).** The bullets above describe R5-B2 as if it refused every
  same-lifetime rename, re-creation and deletion inside the anchored lifetime. It did not: at
  `975ba6b` those were refused only when they also changed the lifetime, and an occurrence of the
  anchored lifetime at another pathname was discarded by the pathname filter. The implemented rule is
  the one in the round-6 section below.

### P0-F1 Phase D, review of `962d51a` (four findings, CI reconciliation, no measurement re-run)

- **R6-B1 every guard-consumed transition is validated.** `admit_permission_manifest` calls
  `guard_creation_transitions_are_established`, which walks the compiled permission guards and
  re-establishes each `Creation` transition from the manifest's own occurrences before any artifact
  anchoring. A record whose artifact is anchored to a later metadata occurrence no longer skips the
  verifier. Two admission-path tests call `admit_permission_manifest` itself (reversed transition,
  fabricated final state). Static admission-path repair; no executed production false hit claimed.
- **R6-B2 the history refuses unsupported transitions.** `relevant_metadata_history` scans every file
  occurrence after the creation: a same-lifetime rename, re-creation or deletion, an occurrence of the
  anchored lifetime at another pathname, an entry at the pathname with another lifetime, and a
  duplicated manifest occurrence are all refused. `establish_creation_transitions` uses the same two
  functions, so construction and admission share one semantics. Six further malformed-record tests
  cover rename, deletion, other pathname, duplicate occurrence, a chain returning to the creation
  mode (accepted) and an empty transition payload.
- **R6-B4 `utimensat` descriptor forms.** A null pathname, and an empty pathname with `AT_EMPTY_PATH`,
  both take the descriptor identity check; an empty pathname without the flag and any unmodeled flag
  are refused. The identity check stays point-in-time: a rename between the entry and exit readings
  is not detected, and that limitation is now explicit in the code. No descriptor-state model.
- **CI.** At this head five workflows failed; the same five failed at `975ba6b` and `main` is green,
  so they are PR #79 properties, not R5/R6 regressions. Rust 1.89 strict Clippy rejected an
  unnecessary `i64` cast — an actual defect, fixed. The integration suite now reports `SKIP` for the
  39 positive-reuse tests when the host cannot verify an output filesystem identity (94 passed, 0
  failed both on ext4 and on an unverifiable overlay), so the older-kernel expectation agrees with the
  fail-closed contract; the mount-ID guard is untouched. The Phase AE lifecycle probe asserts the
  documented conservative refusal of the `gzip` producer and adds a copy producer whose positive
  guarded reuse it asserts when capability allows; it passes locally. Real-world benchmark v2 still
  fails four preserved-counterexample eligibility expectations, identically with the `975ba6b`
  binary; that is an open pre-existing eligibility regression, and it reported zero incorrect hits.
  On `ubuntu-22.04` two `permission::tests` assumed a live mount that reports its id mapping and
  panicked where the guard refuses it by design; they now skip through `live_mount_identity` when the
  kernel cannot report a mapping or the temporary filesystem is outside the allowlist, while the two
  id-mapping refusal assertions run on every kernel. The 66 other guards tests were already green.
  The `phase_k4_restore_fault.sh` harness now probes the host first and reports both scenarios as
  `SKIP` when the plain report says `reuse disabled: output filesystem ...`, because the restore path
  cannot be reached there; the Rust test requires exactly one `PASS` or `SKIP` per scenario, and all
  five scenarios still pass on an ext4 volume. The Phase AE lifecycle probe remains open: on
  The three positive-reuse scenarios of `phase_d_verification` are gated the same way: on the
  22.04 image they reported `Guarded`-reuse failures because the output identity is unresolved there,
  and they now report `RESULT phase-d-* SKIP` while the three refusal tests still run. In Phase AE on
  `7.0.0-1020-azure` all four runs report `Skipped`/`UNKNOWN` with Landlock ABI 8 and `proven: true`,
  so neither arm reaches reuse and two lifecycle assertions fail; `label_never_exceeds_capability`
  and `enforce_commands_still_succeed` hold.   The permission credential domain keeps `NoNewPrivs`, and both capture and validation read the
  value the command **inherited**: capture reads it from the supervisor (`/proc/self/status`), not
  from the tracee, because TraceJIT sets the bit in the tracee when it installs the enforcement
  policy, and validation already ran in the supervisor, which never had the policy applied. An
  earlier form compared the tracee's `1` with the supervisor's `0` and refused every `PROVEN`
  record with `replay credentials changed`; removing the field would have lost the property, so the
  field stays and both sides name the same inherited value. Phase AE
  `read_only_enforced_reuse_when_capable` passes. `linux::tests::the_credential_domain_records_the_inherited_no_new_privs`
  proves the recorded value comes from the supervisor.
  The runtime identity now describes standard input by content, not by descriptor: a regular file
  contributes its length and a BLAKE3 digest, and `/dev/null` is the empty stream because its
  character-device type establishes that content. Nothing is classified by a byte count: a pipe,
  FIFO or socket is unfingerprintable whether or not bytes are available now, so a writer that
  starts after the probe cannot produce a reuse. Descriptor dev/ino/mtime are no longer part of the
  lookup key. Four tests prove it: identical bytes in different files share one identity and
  different bytes do not, a FIFO/socket/directory is unfingerprintable, a late writer on standard
  input is never adopted, and a `/dev/null` record is never adopted by an empty pipe. The earlier failure of
  `enforced_execution_is_proven_reused_and_invalidated` on
  `7.0.0-1018-aws`: its third run reports `Executed`/`Proven` with 205 guards passed and adopts the
  guarded record instead of the proven record of the previous enforced run, and `--verbose` reports no
  refusal for the skipped candidate. It passes on the build host and fails identically at `975ba6b`,
  so it is an unresolved eligibility/lookup regression of PR #79, not a guard failure and not an
  observed incorrect hit.
- **Evidence and records.** `docs/P0_F1_PHASE_D_EVIDENCE.md` §13 records the four repairs, the CI
  classification and the §12.5 wording correction (the committed campaign was not re-run; the
  targeted regression suites were). Regression records now live in
  `research/p0/campaign/raw/revision6-regression/`: minimal 14/14, umask 6/6, revision 2 20 trials,
  revisions 3–5 4/4, 4/4, 2/2, all sound, 0 failed, on release binary `f87a4cb1…`. Checks: `cargo fmt
  --check` clean; strict Clippy 1.100 and 1.89 exit 0; workspace 408 passed / 0 failed / 1 ignored;
  `linux_integration` 94 passed. The campaign counts stay those of `143a45a`/`d7a137cb`; nothing is
  claimed for this tree beyond the targeted suites. Not merged; no self-approval; no optimisation.

### P0-F1 Phase D, retrospective review of `975ba6b` (branch `fix/r5-b1-b2-b3-admission-binding`, base `ed18578`)

- **R5-B1 restored: the backup plan is bound to the validation boundary.** `restore_outputs`
  validated, staged, synced and only then planned, and `resequence` re-planned the whole set; both
  read live metadata, so a `chmod`/`chown` between validation and planning (or between planning and
  resequencing) became the comparison baseline unchecked. `ValidatedDestination` captures presence,
  device/inode, mode with special bits, UID and GID inside the validation loop;
  `plan_with_sequence` and `resequence` take that capture and refuse a mismatch (“changed after it
  was validated and before it was backed up”); `RestoreBackup` takes its identity and permission
  state from the capture, not from the planning read. Regressions:
  `permission_artifact_tests::a_permission_change_between_validation_and_planning_is_refused`,
  `permission_artifact_tests::a_permission_change_before_planning_is_refused_by_the_restore`,
  `permission_artifact_tests::a_permission_change_between_planning_and_resequencing_is_refused`,
  `linux_integration::a_permission_mutation_between_validation_and_backup_planning_is_refused`
  (reuse paused at the new `before-planning` boundary).
- **R5-B2 and R5-B3 were already closed on `main`** by `962d51a` and `25a7bcc`, before this branch:
  strict creation-relative chronology, the manifest-rebuilt history as the only admissible payload
  (so a reordered, repeated or prematurely terminated chain is refused), the artifact's state as
  the only admissible terminal state, and `guard_creation_transitions_are_established` called before
  artifact anchoring. Regressions `a_reversed_metadata_chain_is_rejected`,
  `an_omitted_later_metadata_mutation_is_rejected`, `a_duplicated_metadata_occurrence_is_rejected`,
  `a_reversed_transition_is_refused_when_the_artifact_anchors_a_later_occurrence`. No code change in
  this round.
- **Documentation qualifications** (review section 9): §11.1 no longer attributes inode survival to
  the CLI test; §11.2 marks the “honest record” argument as a reading of the code and states that
  the skip entry has no executed trial; §11.3 separates the clean-tree records from the two
  counterexample records and stops claiming a paired reviewed-binary minimal run.
- Checks: `cargo fmt --check` clean; strict Clippy exit 0; `cargo test --workspace` 418 passed / 0
  failed / 1 ignored (`linux_integration` 98); `tracejit-cache` 56. The campaign, corpora and
  counterexample were not re-run. Evidence: `docs/P0_F1_PHASE_D_EVIDENCE.md` §14. Not merged; no
  self-approval; no optimisation.

### P0-F1 Phase D, review of `d0ef087` (branch `fix/r5-b1-b2-b3-admission-binding`)

- **PR87-B1 closed:** `validate_output_precondition` now returns the metadata it inspected, and
  `restore_outputs` retains exactly that value through `ValidatedDestination::from_validated`;
  `validate_destination_inspection` decides presence from the same metadata instead of a second path
  lookup. No sample sits between a successful validation and the retained state, so a `chmod` there
  is a refusal, not an authorized baseline. The planning and resequencing path is unchanged.
  Regression:
  `permission_artifact_tests::a_change_between_validation_and_the_retained_state_is_refused` — it
  fails when `from_validated` re-samples the path and passes with the binding.
- **PR87-B2 closed (inherited defect):** the metadata-anchored artifact branch now requires the
  anchored observation to equal the lifetime's reconstructed terminal observation, so an
  intermediate anchor cannot stand for the final state. Regressions:
  `permission_admission_tests::an_artifact_anchored_to_an_intermediate_metadata_state_is_refused`
  (the review's construction) and
  `permission_admission_tests::an_artifact_anchored_to_the_terminal_metadata_state_is_accepted`.
  `CreationTransition` unchanged; chronology checks untouched.
- **Wording:** §11.5 now agrees with §11.2 on the reachability argument, §14.1 states that
  revision 7 re-sampled after validation, and §14.5 distinguishes the compiled-out test arm from the
  boundary hook that stays in production and is inactive while its variable is unset.
- Checks: fmt and strict Clippy exit 0; `cargo test --workspace` 421 passed / 0 failed / 1 ignored /
  28 suites; `tracejit-cache` 57, `tracejit-core` 56. Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §15. No campaign, corpus or counterexample re-run. Not merged; no
  self-approval; no optimisation.

### P0-F1 Phase D, review of `de69959` (branch `fix/r5-b1-b2-b3-admission-binding`)

- **PR87-R8-B1 closed:** the permission guard pass now records the destination state each check
  decided against (`tracejit_guards::validate_all_observing_destinations`), `tracejit-core` turns
  those observations into one `AuthorizedDestination` per output, and
  `Cache::restore_outputs_authorized` refuses a retained state that differs from it (“changed after
  the permission guards authorized reuse and before the restore validated it”). The comparison is
  against the observed pre-state, never the artifact's final mode. Regression:
  `linux_integration::a_permission_mutation_after_guard_acceptance_is_refused`
  (`TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH`); with the comparison disabled the test fails.
- **Authorization policy (review of `7e8f28a`, PR87-R9-B1):** an output can be inspected by several
  guards under different predicates, so `authorized_destinations` requires every observation of the
  destination to agree on presence, device, inode, mode, UID, GID and link count. Identical repeats
  authorize it; any disagreement refuses (“conflicting destination states”) instead of selecting the
  first or the last observation. The link count is carried into `AuthorizedDestination` and compared
  by the cache. Regressions: `authorized_destination_tests::*` (conflict, identical-repeat control,
  link-count, deleted output) and `permission_artifact_tests::an_authorized_link_count_that_differs_is_refused`.
  The rename check now also records the source it inspected, so a rename source that becomes an
  output is not refused for lack of an observation
  (`permission::tests::a_rename_observation_records_both_endpoints`); the missing-observation
  refusal is unchanged.
- **Qualification:** presence and the retained permission state come from the validated metadata,
  but the ACL, capability and immutable/append-only probes still run through the pathname. The
  code contract in `validate_destination_inspection` and `docs/P0_F1_PHASE_D_EVIDENCE.md` §16.3 say
  so; no descriptor-based redesign.
- **Wording:** §15.1 is narrowed to cache-level retention, and the terminal-fallback comment in
  `artifact_correspondence` now says the anchor's own state is used only when the reconstructed
  history is empty.
- Checks on the pre-merge branch head: fmt and strict Clippy exit 0; `cargo test --workspace`
  422 passed / 0 failed / 1 ignored / 28 suites; `linux_integration` 99 passed. Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §16. No campaign or corpus re-run. Not merged; no self-approval;
  no optimisation.

### P0-F1 integration of PR #87 with `main` `18491f9` (normal merge)

- PR #87 branch `fix/r5-b1-b2-b3-admission-binding` merged `main` `18491f9` normally (no rebase,
  no force-push). Cache resolution validates destinations and verifies guard authorization before
  the elision decision (`restore_outputs_authorized` takes `RestorePolicy` and returns
  `RestoreOutcome`; `restore_outputs` and its call sites are preserved). Core keeps guard
  observations through authorization and restoration alongside adaptive admission, durable
  admission claims and `outcome.elided`. New regression:
  `linux_integration::an_elided_output_changed_after_guard_acceptance_is_refused`.
- Refusing reuse when a permission observation is missing or conflicting is an intentional
  production behaviour change; reuse eligibility may drop. No performance-neutrality or speed
  claim is made without measurements; nothing was measured in this integration.
- Checks on the integrated head: `cargo fmt --all -- --check` exit 0; strict Clippy exit 0;
  `cargo test --workspace` 485 passed / 0 failed / 1 ignored / 29 suites; `linux_integration`
  101 passed / 0 failed (no privileged or Landlock skips here; one unit test skipped its
  unaudited-assembler check, one unrelated test is ignored). Evidence:
  `docs/P0_F1_PHASE_D_EVIDENCE.md` §18.

## TJ-R001 permission-state contract (branch `research/tj-r001-permission-contract`, base `2dd1272`)

- Revision 4, the final targeted repair authorised by the third PR #80 review (three blocking
  findings, one round only, then the frozen confirmation experiment). `unlink` now discovers an
  absent destination before it checks parent write permission (`ENOENT`, not `EACCES`); the model and
  the oracle had the same wrong rule, which is why the oracle agreed. Propositions 2 and 4 are
  proved correctly, the witness claim is narrowed to the bounded set, and the gate recomputes compiler
  pair counts, oracle disagreements, control outcomes and inode identity.
- Post-review-4 integrity cleanup (R4-B1, R4-B2): the `unlink` regression is cited by its unique
  label, `R3-B1: unlink absent dest, parent 0555: ENOENT` (native run 48), in the report, the source
  commentary and the PR description; the gate also compares `key_facts_mean`, the published
  `obs_totals` block and the repeated witness inode numbers with their sources. No measurement was
  re-run and no reported value changed. See `research/tj-r001/REPAIR_NOTES.md`.
- No production change, no crate built, PR #79 read only. 4,266 states × 39 declared sequences =
  166,374 evaluations (amended cap 250,000), 26.7 s CPU (cap 2 h) including the gate's own
  recomputation; 81,054 transitions checked with 0 out-of-domain successors; 77/77 fixed native runs
  match on `ext4`, unprivileged, kernel `7.0.0-38-generic`, including the `unlink` regression. Oracle
  agreement is a coding check only; the kernel evidence is the probe and the native sample.
- **Decision: FEASIBLE, for the bounded model only.** `Kstar_stable` has 850 classes (646 for the
  single-invocation quotient) with 13,264 sound merges, 0 unsound pairs, and a directly verified
  congruence. The reference compiler (recorded evidence only) has 0 false acceptances and 9,081,072
  false refusals (12.65 % of safe pairs); the exact-pre-state compiler refuses 71,502,321 sound
  merges. The gate self-test accepts the 2 committed artifacts and rejects 22 tampered copies,
  including fabricated compiler rows and contradictory inode identities.
- The separating witness (orphaned vs bound description) runs natively with `fstat`/`stat`
  identity: inodes differ (`531347` vs `531346`) and the final modes are `0o644` and `0o600`. It is
  equal on all 39 declared sequences (one bounded class) but the stable refinement splits it (two
  classes), so bounded equality is not preserved by composition; the binding obligation stays
  occurrence-specific.
- Necessity is occurrence-specific: no dimension is necessary for every sequence; destination
  presence and mode lead at 27 and 22 of 39. `PC4` fails and is kept; `PC4b`, `PC4c`, `PC6` and the
  counterexample control `PCX1` replace the revision-2 control set.
- Not claimed: production correctness, implementation-level minimality, key-size reduction,
  superiority over Riker, cache improvement. PR #80 cannot establish PR #79's production
  correctness and PR #79 cannot establish PR #80's minimality. Corrected-binary testing stays
  blocked until PR #79 is independently approved.
- Revision-1, revision-2 and revision-3 evidence is kept
  (`evidence/native_sample_v1_original_40.json`, `evidence/superseded/*_v2.json`,
  `evidence/superseded/*_v3.json`) and is not reused.
- `docs/`: none. Study artifacts: `research/tj-r001/{PROTOCOL,MODEL,PRIOR_ART,REPORT,REPAIR_NOTES}.md`,
  `model/*.py`, `evidence/*.json`, `ARTIFACTS.json`.
- Next step (blocked by instruction): test the dependency rule on the corrected binary with the P0
  harness, after PR #79 is independently approved.

## TJ-Q002 (research/tj-q002, PR #82, draft)

- Bounded permission-model-to-production conformance, **INCOMPLETE** by the frozen threshold: 48
  prespecified pairs, 14 verified reuses (6 model-label cross-state: 5 latent tree, 1 physical parent
  mode), 19 conservative refusals, 15 correct non-reuse, 0 incorrect hits, 0 model disagreements.
- 77/77 native probes agree; 39/39 sequences classified; verifier rejects 26/26 tamper cases.
- Amended-protocol measurement (A-1 fixture encoding, A-2 state reconstruction); superseded runs kept.
- No production, admission or guard change.

## TJ-RESTORE-001 (draft PR #91, branch `feature/tj-restore-001-elide-identical-restore`)

- Implements B1/TJ-EXP-002's H2 as an **opt-in** restore-tier elision: `--elide-identical-restore`
  (default off; `RestorePolicy::default()` is the unmodified restore, verified by an integration
  test). The decision is per output and fail-closed: content digest over a whole read, type,
  permission bits, uid, gid, `nlink == 1`, size taken from the CAS object (the record stores none),
  dense block allocation, `mtime`, and the artifact schema/shape gates `stage_output` applies;
  `atime` is re-applied from the record, never compared. `ctime` and the inode are reproduced by
  neither path, so an output whose metadata this record guards is never elided (insurance: such a
  record cannot hit either way), and a file whose timestamps cannot be re-applied is restored.
- **One file description.** The comparison opens the destination once (`O_NOFOLLOW|O_NONBLOCK`),
  `fstat`s it,
  hashes that descriptor, `set_times` on it and `fstat`s it again, then confirms the name resolves
  to that inode. The honest residual, in the record: a writer that already holds the destination
  open is not detected. A same-size write before `set_times` is masked by the elision's own
  `set_times`, and one after the second `fstat` is never read again, so the exposure lasts as long
  as that writer holds the inode, including after the hit is reported — not "the comparison read".
  No check on this path closes it: a second read only moves the point at which the writer acts, and
  `flock` is advisory. The remedy is the default path, whose rename publishes a new inode. With the
  flag on this is an accepted limit, not a defect a later check is expected to fix. `O_NONBLOCK`
  makes a destination swapped for a FIFO after the validation `lstat` a refusal by the `fstat`
  instead of a blocked `open` (N10, pinned by `a_destination_swapped_for_a_fifo_is_refused_without_
  waiting`). The validation open in `validate_output_precondition` now also carries `O_NONBLOCK`
  and checks the opened descriptor is the single-link regular file `lstat` inspected (issue #93,
  pinned by `a_fifo_swapped_before_the_writable_open_is_refused_without_waiting` and
  `a_fifo_that_opens_before_the_writable_open_is_refused_by_descriptor_identity`).
- **All or nothing over the output set.** The recorded timestamps are re-applied to every match
  before anything is materialized; if a materialization then fails, they are put back through the
  same descriptors. If one re-application fails, every match is put back and the whole output set is
  restored in one transaction, so the hit is either fully reused, fully restored, or left as found
  (except `ctime`, which no path can set). The failed-fallback path is pinned by a test. A
  fallback that fails and cannot roll back keeps the class it failed with: an `OutputPrecondition`
  stays retraceable, anything else is fatal.
- **Class mapping and path pinned:** a failed fallback that was an `OutputPrecondition` stays one
  (core retraces it) and anything else becomes `RestorationRollback` (core treats it as fatal); a
  unit test calls the mapping directly. The `OutputPrecondition` arm keeps the path the *fallback*
  refused, not the elided output's (B6, fourth review), because `tracejit-core` decides fatality
  from that path and a refused recorded deletion must stay fatal
  (`docs/FINAL_CORRECTNESS_CONTRACT.md:187`).
- **Known limit:** a hard kill during the timestamp re-application leaves those outputs carrying the
  recorded timestamps with no restore intent (the fallback and the materialized set do write one).
  They already hold the recorded bytes, so no stale content is served; the residue is `atime` and
  `ctime`. Recording an intent for the elided outputs is a design change, so this is documented, not
  fixed. The three B1 mutations are pinned: the name-to-inode check, the descriptor digest and the
  read bound each have a test.
- One live session, one release build (`sha256 4a7eff8a…`, before the fourth review's two production
  edits: `O_NONBLOCK` on the comparison open, and the fallback's path in the failed-fallback error),
  50 hits per arm, order off/on/on/off:
  median hit **29.423 → 7.120 ms** (difference 22.303 ms), median restore **27.902 → 5.604 ms**
  (difference 22.298 ms), median restore share **0.9499 → 0.7842**; the comparison is 20.08 % of the
  restore it replaces. Sign stable in both orderings. The comparison is inside `cas_restore_ns`; no
  phase boundary moved.
- No guard, admission rule, permission check, sandbox or cache-key change.   `cargo test --workspace`
  green including all 98 `linux_integration` tests; 73 cache unit tests. Record:
  `research/tj-restore-001/README.md`, review at `research/tj-restore-001-review.md` (branch
  `review/tj-restore-001`).

## TJ-CACHE-001 budgeted materialisation (`research/tj-cache-001`, decision REVISE)

- Mathematics and prior-art study, no product change, no candidate implemented, no runtime
  measured or claimed, zero spend. Three freezes, each before the run it governs: protocol
  `8a19ead`, A-1 `298215a`, A-2 `ec1e118`. Protocol sha256 at freeze
  `3b3cf19c1976bf4afbc222bdb4acef098d177c48d753f50c185fd942dbd5e522`; after A-2
  `282008cb37731c41124b5abb9635a94633d23b64a6ff9f92bfcd863fe4be4420`.
- Formal statement, revision 2 (amendment A-2, after the independent review at `da1f3ce`):
  a DAG with sizes, compute, reuse and write costs, a budget `B`, a known workload `W`; choose
  `S` with `Σs ≤ B`; the store is **charged**,
  `C(S) = Σ_{closure(S)} c(v) + Σ_S m(v) + Σ_t E(r_t,S)`, with one fill pass whose scratch is
  discarded. Revision 1's pre-populated reading is kept as the labelled variant `C₁`, and the
  frozen evidence is labelled that way. `E` pays a node once per visit of the walk from the
  target, so it is an upper bound on the least cost of serving, with `E = L` iff every node
  visited more than once costs zero there (`MODEL.md` Lemma 1, corrected after rv101 and
  rv102). Out-degree ≤ 1 implies equality but is not necessary. Both witnesses, the family and
  the strata `|E| ≤ 2` are in the equality case; the `|E| = 3` stratum is the diamond, where
  the over-charging applies to some sets and not to others, so its 39.07 % is not uniformly a
  statement about the least cost.
- Prior art: all seven deployed build caches screened are online and claim no optimality
  (ccache, sccache, Bazel, BuildXL, Firebuild, Nix, Buck2/DICE). Equal-size paging is optimal
  (Belady; Mattson et al.), weighted caching is polynomial offline, **variable-size caching is
  strongly NP-hard offline** (Chrobak et al. 2012; sizes `{1,2,3}` in Folwarczný–Sgall 2017;
  best ratio 4, Bar-Noy et al., *J. ACM* 48(5), 2001), chain checkpointing is optimal (Revolve;
  Aupy et al. 2016), DAG reversal under a memory bound is NP-complete (Naumann 2009), pebbling
  feasibility is PSPACE-complete (Gilbert–Lengauer–Tarjan 1980). Corrections recorded: bounded
  treewidth does **not** bound the pebbling number (the binary tree has `tw = 1`, `pw = ⌈h/2⌉`);
  there is no "Bodlaender–Gilbert" pebbling paper; black-white PSPACE is Hertel–Pitassi; no
  "Fiat–Rosen 2012 caching with recomputation" exists.
- Revision 1's two witnesses **do not survive the charged store**: strict `{1}:7 {0}:7 {2}:6
  ∅:6`, primary `{1}:5 {0}:4 {2}:5 ∅:5`, so `never` or a screened rule attains `OPT` in each.
  Their "minimal separating instance" claim is withdrawn; they remain as the `C₁` record.
- Charged witnesses, first in the declared key order `(n, |E|, B, T, c, h, m, topology, W)`:
  pass A at index 45,396 — 3 nodes, edge `1→2`, `c=[1,2,1]`, `h=m=0`, `B=1`, `W=[2,2,0]`,
  `OPT 4` at `{2}`, `never`/`all`/`roots`/`lru`/`belady` 7, `density`/`knapsack` 5, `Σu' 2 > 1`,
  gap 1.25; pass B at 45,504 — `m=[0,1,1]`, `OPT 5`, every comparator ≥ 6, and a node with
  `u' = 0` inside the optimum, gap 1.20.
- Census, charged, stratified 50,000 per `|E|` (all four capped): the exact per-item rule is
  optimal on 100 % at `|E| = 0` (degenerate by construction: `uses ≡ 1` forces `u' ≤ 0`),
  **98.35 %** at `|E| = 1`, **84.58 %** at `|E| = 2`, **60.93 %** at `|E| = 3`; `never` 88.51 /
  49.16 / 13.09 %. Budgets: 184,992 instances at `B = 1` and 15,008 at `B = 2`, all of the
  latter in the edgeless stratum; `B = 3` is never sampled, and the three strata with edges
  are entirely at `B = 1`. The edgeless additivity identity passed 245,024 set-cost checks
  with 0 violations. The submodularity probe found **0 admissible triples**, so revision 1's
  815,088 checks are not evidence and `LB2` is **withdrawn**.
- Family `F(k,T)` (leaves + root, `c=h=1`, `B=1`, root repeated `T` times), charged:
  `OPT = T+k+1` for `T ≥ 2`, no-store `T(k+1)`, ratio `T(k+1)/(T+k+1)` — unbounded, about
  `k/2` at `T = k`. Verified for `k ≤ 8`, `T ≤ 8`. `roots`, `lru` and `belady` are optimal
  there, so the gap is against per-item rules that admit a node only when `u'(v) > 0`, not
  against the per-item class as a whole.
- Bounds: `UB1 = C(∅)`, `UB2` = best screened rule; `LB1` valid but 0 or 1 on these instances;
  `LB2` withdrawn. No constant-factor guarantee for the composite survived the screen.
- Complexity: exact `O((|V|+|E|)·B²)` for **one** query on a tree, with the stored branch
  paying the closure fill (corrected after review rv100); the edgeless static case is exactly
  0/1 knapsack (weak NP-hard); no additive per-item identity holds in general once a closure
  has an edge (two queries on a chain already break it by `c(0)`); eviction is strongly
  NP-hard; working-set feasibility is PSPACE-complete. All hardness is inherited; the
  mappings are this study's.
- Nothing merged. Draft PR #99; the reviews are draft PRs #100 (rv99, seven blockers), #103
  (rv100, ACCEPT WITH CHANGES, D1–D3), #105 (rv101, ACCEPT WITH CHANGES, K1–K3, which
  reproduced the tree recursion on 885,804 instances with 0 mismatches) and #106 (rv102, ACCEPT
  WITH CHANGES, L1, which computed `E` and `L` on 67,136 triples). `REPORT.md` §11 lists
  prohibited claims, §12 answers rv99, §12.2 answers rv100, §12.3 answers rv101 and records
  the supersession of `PROTOCOL.md` §2 H3 (the file itself is unchanged), and §12.4 answers
  rv102. Both charged witnesses sit at `T = 3`, not `T = 2`.
