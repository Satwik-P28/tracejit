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
- A descriptor-flag query is process-local only for a description this execution created. Descriptor 0 belongs to whoever started TraceJIT, so its answer is recorded and re-observed on descriptor 0 at replay; descriptors 1 and 2 are the capture pipe TraceJIT constructs, and a query is admitted only when its value is the one that construction fixes. Inherited descriptors above 2 still refuse.
- Admission (`--admission`) is an economic pre-trace decision only; it can never promote a record, bypass a guard, or change a classification.

## Architecture

`effects -> guards -> cache -> trace -> sandbox -> core -> cli`
Linux x86_64. ptrace. BLAKE3 CAS. SQLite. Whole-command reuse. Strict hashing. Synchronous guards.

## Phase 5 (research branch `research/immutable-generations`)

- **The Rust toolchain block is gone.** `rustup` installed user-local from `rust-toolchain.toml`
  (`stable`, minimal + clippy + rustfmt); `rustc 1.100.1`. The engine builds, `cargo fmt --check`,
  `cargo clippy -D warnings`, `cargo test --workspace` and the 93-test integration suite pass.
  Non-Rust tooling (`firebuild`, `strace`, `perf`, `xdelta3`, …) remains uninstallable: uid
  `206223326`, `CapEff=0`, `NoNewPrivs=1`, so no `sudo`.
- **Two semantic refusal classes resolved** (engine, not harness): a denied `open` is now a guarded
  effect (`FailedOpen`, re-validated from discretionary state, never by retrying the call), and
  `fcntl` queries about the standard descriptors are recorded with a typed origin. See
  `docs/research/FAILED_EFFECT_CONTRACT.md` and `DESCRIPTOR_STATE_SPEC.md`.
- **One newly discovered defect repaired**: a HIT that had to restore an output into a directory
  that had become read-only aborted the user's command with a cache I/O error instead of
  deoptimizing; the restore now proves create permission first.
- **CPython is no longer `UNKNOWN`.** Its refusal composition is four genuine runtime observations
  (`getrandom`, monotonic and realtime clock, `gettid`), down from 47 unmodelled syscalls. It is
  still **not** eligible: certified Python coverage remains zero, and reporting the reason-count drop
  as coverage would be wrong.
- One workload is newly certified (a denied-create fixture) and is reused across runs; the record is
  withdrawn when the directory becomes writable. Evidence: `benchmarks/results/generations5/`,
  narrative in `docs/research/PHASE5_REPORT.md`.
- Storage, packed generations, verification latency, crash injection, external competitors and the
  holdout campaign were **not** attempted in this round; they are listed as untested, not as
  results.

## Phase 6 (research branch `research/immutable-generations`)

- **Failed-open contract audited adversarially**: 14 mutation cases through the real binary, 3
  confirmed hits, 0 incorrect hits. One proof-obligation defect found and repaired — a directory
  recreated in place can receive the recycled inode, so the denial guard now also compares the
  inode change time. Hit rate went down; the proof got stronger.
- **Undisclosed contract boundary measured**: `RDTSC`, `AT_RANDOM` and address observation are
  classified `Guarded` and reused with stale values. Transparent reuse is sound only for
  syscall-mediated observations; the vDSO clock is already disarmed by the tracer, these channels
  need no syscall and cannot be intercepted. See `docs/research/HIDDEN_NONDETERMINISM_AUDIT.md`.
- **First real warm-hit measurement**: 3.2–5.5 ms per hit (1.6 ms of it is CLI startup). Reuse is
  1.8×–12× faster than native above ~4 ms of native runtime and 3–5× *slower* below it. An
  ineligible command pays 30× native on every invocation (15.6× with `--admission auto`).
- **Packed store prototype** `crates/tracejit-pack`: append-only pack, bounded delta chains,
  validated index, digest-checked reconstruction, 9 tests. 1.08 MB vs 1.98 MB per-object CAS vs
  0.68 MB for `git gc` on the same 40-revision corpus. Research-only; not wired into the cache.
- Not attempted: deterministic execution mode, certificate checker, formal model, crash injection,
  guard scheduling, deep corpora, external competitors.

## Phase 7 (research branch `research/immutable-generations`)

- **Contract hierarchy implemented, not just documented.** Every stored execution now requires
  `contract_version`, `contract_tier` and `observation_model`, and all three are part of the reuse
  identity (schema v3; pre-hierarchy rows are deleted, and a record missing the fields fails to
  decode). T1 conditional (default) / T2 audited / T3 enforced; every run prints its tier.
  `--observation-model strict` asserts a property the engine cannot establish, so it never reuses.
  The three Phase 6 hidden-channel hits are unchanged under T1 and are now a labelled contract
  condition with a refusal mode. See `docs/research/EXECUTION_CONTRACT_HIERARCHY.md`.
- **Negative admission.** Bounded advisory file (BLAKE3-checksummed, 512 entries, 7-day TTL,
  `flock`, every 16th invocation re-traced) consulted before identity hashing; it can only recommend
  native execution. Ineligible `cat`: 3.65 ms → 1.30 ms (2.65× native, floor = 0.79 ms CLI startup
  + 0.49 ms command). `--admission always` unchanged by design.
- **Packed compression.** `RawZstd`, `DeltaZstd`, and adaptive full-vs-delta selection by final
  encoded size. 40-revision corpus: packed-delta 1.081 MB → compressed full 0.754 MB → adaptive
  **0.553 MB**, versus `git gc` 0.589 MB and `git gc --aggressive` 0.588 MB. Class A only (content
  history, not execution generations). The Phase 6 denominator is corrected here too: packed delta
  was **84 % larger** than Git on the re-measured corpus, and Git was 45.5 % smaller.
- **Bounded checkpoints.** Exact O(n·K) DP, validated against exhaustive enumeration on 40 seeds;
  0.59–1.07 % smaller than periodic checkpoints at K = 4/8/16, and at K = 16 a read penalty keeps
  the minimum-storage plan with 9.1 % fewer reconstruction steps.
- **Restore fault matrix found and fixed a real defect**: replacing an existing output in a
  read-only directory aborted the command with `CacheError::Io` instead of deoptimising. Staging now
  proves create permission for every output and maps staging failure to `OutputPrecondition`.
  Seven end-to-end cases pass, including `SIGKILL` during restore.
- **Independent certificate checker**: contract version/tier/model/assumptions bound into the
  certificate; 13/13 mutations rejected after two real checker gaps were found and repaired.
- `PR_SET_TSC`/`PR_TSC_SIGSEGV` works unprivileged here and survives `execve`, `fork`, threads, DSOs
  and static binaries — detection is feasible, but emulating a counter is not transparent, so no
  enforcement mode was added. Dynamic binary instrumentation was unavailable.
- Not attempted: deterministic execution, descriptor re-audit, deep corpora/holdouts, Class B
  storage equivalence, external competitors, power-loss injection, low-rank/multiscale models.
  Full report: `docs/research/PHASE7_REPORT.md`.

## Phase 8 (research branch `research/immutable-generations`)

- **Replay is opt-in; the default runs the command and touches nothing.** Modes: `native` (default),
  `discover` (records, never replays), `conditional`, `audited` (needs `--contract`), `enforced`
  (needs `--enforce`), `empirical` (separate identity, never certified). The mode and the digest of a
  project `.tracejit.json` are part of the reuse key; a changed policy cannot reach older records.
  The three Phase 6 hidden-channel hits are unreachable by default and the acceptance test asserts
  it (no `Reused`, mode `native`, no cache directory). See `docs/research/SAFE_DEFAULT_CONTRACT.md`.
- **Warm-hit profile** (engine instrumentation; no `perf` here): 1 MiB gzip hit ≈ 2.5–2.7 ms, of
  which guard validation is 0.85 ms and SQLite 0.62 ms; 3.3 MB hashed per hit because the
  dependency set includes `libc`. Two optimizations were implemented (file-sized content read
  buffer; `/proc/self/stat` only when timings are on) and both measure **inside the noise floor**
  on this 2-vCPU host (paired ratios 0.98–1.04). Not claimed as wins.
- **Admission tail**: a doubling retrace interval (16…512) replaces fixed 1-in-16. On a 300-command
  mixed sequence: p95 5.25 → 2.90 ms, p99 6.88 → 5.09 ms, total 0.72 → 0.64 s versus the fixed
  policy; `always` costs 4.69 s.
- **Independent holdout**: 20 chronological revisions of bitcoin/bips (398 MB logical). Adaptive
  pack 12.435 MB vs `git gc` 13.659 MB (9.0 % smaller) and zstd CAS 20.095 MB, on a corpus that did
  not shape the codec. Class A only; Git's gc CPU time unmeasured.
- **Reproducibility**: `benchmarks/reproduce.sh` runs the suites and writes a provenance manifest
  (commit, binary digest, contract version, host, seed, artifact digests).
- Not attempted: descriptor re-audit, enforced observation mode (detection works, transparent
  emulation does not), audited workload registry, Class B generation storage, packed-store
  integration, external competitors, formal model, mathematical prediction experiment.
  Full report: `docs/research/PHASE8_REPORT.md`.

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

## Research: generation consistency (second experiment, not merged)

- Corrected the first experiment's oracle: it conflated point-in-time, committed-generation,
  per-file and cross-file consistency. Deterministic schedules now produce captures that provably
  never existed, and separate captures that existed briefly but were never committed.
- Authentic workloads: CPython 3.12.7→3.12.8 (152 files, 11.4 MB), two public E. coli genomes
  (v1 of the first does not exist upstream), 24 pinned Wikipedia revisions (3.15 MB).
- Published baseline refuses Python reuse on this host (`UNKNOWN`, every run a MISS); for the C
  genomics workload it reuses and generation reuse is 3–8× faster warm (5–17 ms vs 42–56 ms).
  Cold construction ≈ native; storage ≈2×; managed explicit-root lookup is 0.2–0.8 ms but is a
  different contract. CDC adds cold cost without measurable warm benefit on these revisions.
- No snapshot filesystem here (no btrfs/reflink/fs-verity/CAP_SYS_ADMIN); the decisive
  snapshot-backed construction experiment is blocked and documented.
- Protocol + bounded model: guarded protocol reaches no violation at depth 8; 8/8 implementation
  tests pass; concurrent GC lost a chunk before the store lock (negative result, fixed), and
  concurrent publishers with concurrent readers remains unverified.
- Reports: `docs/research/GENERATION_{METHODOLOGY_CORRECTION,CONSISTENCY_REPORT,PROTOCOL,
  WORKLOADS,NOVELTY_ASSESSMENT_2}.md`; code `benchmarks/research/generations2/`.

## Research: generation-bound reuse (`research/immutable-generations`, not merged)

- Experiment 1 measured whether reuse bound to an immutable generation of the automatically
  discovered dependency set beats the released guarded reuse. 222 adversarial interleavings with
  the published `v0.3.0-beta.1` binary as the live arm: the released contract served stale bytes in
  45/45 post-validation interleavings (reproducing the documented race from the released artifact);
  a verified copy generation was correct 55/55 under its own contract; a hard-linked generation
  leaked in-place writes (20/45); a re-hash-then-replay manifest leaked 44/45.
- Construction is the weak point: copying while a writer alternated two consistent states produced
  a state that never existed in 21/30 attempts, and re-hash-and-retry reduced that to 2/30 at 51
  retries. Generation reuse cost 4.5–5.7× guarded reuse at 100 MiB–1 GiB, missing the 15 % target.
- reflink and fs-verity are unavailable on this host (`EOPNOTSUPP`/`ENOTTY`); unprivileged user
  namespaces and read-only bind mounts do work. Reports: `docs/research/GENERATION_*.md`, evidence
  `benchmarks/results/generations/`, reproduction `benchmarks/research/generations/run_all.sh`.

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

## Research 03 (branch `research/immutable-generations`)

- Repaired seven contract defects; 7/7 regressions in `benchmarks/results/generations3/regressions.json`.
- Verified-closure engine over real discovery: warm 7–33 ms vs 0.34–2.09 s native on genomics, IR and a predeclared CPython subset; zero incorrect hits.
- Published engine reused nothing on the two Python workloads (`MISS`) and 8.8× on genomics (`HIT`, mixed with `DEOPT`).
- Storage: whole CAS 1.4–2.0× source; no storage advantage. Concurrency gate open.
- Report: `docs/research/VERIFIED_GENERATIONS_REPORT.md`. No release, no merge.

## Research 04 (branch `research/immutable-generations`)

- Refusal census: bytecode-cache EACCES writes are 86%/94% of IR/CPython reasons; `-B` and
  `-X pycache_prefix` cut reasons to 23/15 but classification stays `Unknown` (tail: fcntl,
  clone, close_range, fstat-on-pipe). Certified coverage unchanged.
- Warm verification profile: 29.5 ms p50 (file hashing 14.5, executable 9.5). Parallel hashing
  is 12-30% slower: negative result.
- Concurrency/durability: 8/8 process-level checks (CAS, leases, SIGKILL, stale temps, readers);
  directory fsync added. No power-loss or block-level crash evidence.
- Storage: per-file zstd 0.24-0.32x and git pack 0.15-0.24x beat whole-file CAS (1.5x after
  removing a double-charged tree snapshot). Storage hypothesis rejected.
- Artifacts: `docs/research/{NEXT_GENERATION_REPORT,SEMANTIC_REFUSAL_CENSUS,
  REPLAY_CERTIFICATE_SPEC,CONCURRENCY_AND_DURABILITY,ADAPTIVE_STORAGE_REPORT,EXTERNAL_BASELINES,
  NEGATIVE_RESULTS,RIEMANN_TRANSFER_EXPERIMENTS,PRIOR_ART_MATRIX,REPRODUCIBILITY}.md`.
- No product change (no Rust toolchain). No promotion, no merge, no release.

## Phase 9 (branch `research/immutable-generations`)

- Published `v0.3.0-beta.1` serves **incorrect replays** for `rdtsc`/`auxv`/`addr` under the default
  `--admission always`, reproduced on a tag build. Corrective branch `fix/public-hidden-channels`
  (`8eab2c2`): default `never`, `TRACEJIT_ADMISSION` for harnesses, green workspace suite. Not merged.
- Descriptor audit executed with native oracles: four classes admitted and byte-identical, two
  (`F_DUPFD_CLOEXEC`+`F_SETFL`, `close_range`) refused. `CLONE_FILES` and parent-side description
  mutation remain untested.
- Frozen-input contracts: `contract freeze|verify`, `run --frozen`; refuses on content/size/mode,
  argv or body changes. Conditional basis only, caller-declared.
- Storage on three independent 30-revision histories: adaptive 2.314/0.164/3.092 MB vs `git gc`
  2.461/0.172/3.152 MB and compressed CAS 5.956/1.008/6.984 MB; loses to `git gc --aggressive` on
  django by 0.3 %. Class A only.
- M1: mutation matrices are low-rank (stable rank 1.27-3.00) but a forward-only low-rank predictor
  does not beat recency/frequency. Negative result.
- Not done: sessions, SQLite profiling, Class B, external baselines, restore/certificate expansion.
- Reports: `docs/research/PHASE9_REPORT.md` (+ `PUBLISHED_RELEASE_CORRECTNESS_AUDIT`,
  `DESCRIPTOR_SOUNDNESS_RESULTS`, `DISCOVERY_TO_CONTRACT`, `PACKED_STORAGE_DEEP_HISTORIES`,
  `MATHEMATICAL_TRANSFER_RESULTS`).

## Phase 10 (corrective release, session, generation recovery)

- Published defect reproduced from tag `9f07f7b` (binary sha256 `5af3330c…`): `rdtsc`, `auxv` and
  `addr` are Executed then Reused with the previous run's bytes. `v0.2.0-beta.1` is affected too.
  Corrective branch `fix/public-hidden-channels` (`8eab2c2`) returns Skipped for all three.
- Corrective patch: `--admission` default `never` plus `TRACEJIT_ADMISSION`; flag beats environment
  in both directions, unknown values fail closed, streams and exit status preserved. Four
  regression tests. Schema unchanged; legacy records are not invalidated.
- D1 descriptor case: parent-side mutation of the inherited stdin description is refused with
  native-equivalent output. Descriptors above stderr still refuse reuse.
- `tracejit_core::Session` + `tracejit batch`: one open cache, many requests, lazy open, bounded
  versioned manifest. `/bin/true` hits: 4.81 ms (CLI) → 1.08 ms (session) at 1000 requests.
  `sha256sum` is Nondeterministic (`getrandom`), so it cannot be measured on the hit path.
- `tracejit generation save|verify|restore|list|stats`: exact Class B recovery for a stated metadata
  contract; 40/40 generations across two corpora restored with 0 mismatches; corrupt object refused
  without creating the destination.
- Fair cold construction (both arms from empty, same 20 revisions): Git 0.332/0.903 MiB after `gc`
  vs generation 0.550/1.586 MiB, and Git 2–5x faster to build. Phase 9's storage advantage does not
  generalise to small-text corpora.
- Not done this phase: D2–D4 descriptors, adversarial frozen-contract matrix, discovery-generated
  contracts, declared-input baseline, SQLite query-plan profiling, obligation deduplication, bounded
  formal model, new optimisation, hosted CI, MSRV.
