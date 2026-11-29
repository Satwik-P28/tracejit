# Changelog

## 0.3.0-beta.1 (public research beta; prepared, publication needs explicit approval)

The qualified `0.3.0-alpha.1` candidate was renamed before publication. The rename is not a claim of
stability. It records that the last open correctness defect against the candidate — recovery
deciding which files to delete from a generated file name — is closed, and that the remaining limits
are documented rather than pending. The alpha section below is kept as the history of that
candidate; its artifact was never published and must not be published.

- **Backup ownership is proven, not inferred (release gate).** Recovery accepted any regular file
  that carried the generated backup name in a recorded destination's directory, and the intent could
  name a path that already held an unrelated file: a pre-existing file at a planned backup path
  could have been deleted by cleanup. Backups now live in an exclusively created `0700` directory
  per destination directory (`.tracejit-restore-backup.<pid>.<sequence>.d`); a name that is already
  occupied is never adopted (the restore re-sequences and rewrites the intent before any link
  exists), and the intent records each link's `(device, inode)` identity. Recovery unlinks a
  recorded link only when it sits in a namespace the intent records and the transaction owns, has
  the recorded identity and is a regular file.
- **A pre-existing empty directory is never mistaken for a namespace (final release gate).**
  Ownership by name, owner and mode is not ownership: an empty `0700` directory with the exact
  generated name could still be removed by recovery. The intent now records an unguessable 128-bit
  ownership token per directory, written inside the directory the transaction created (schema 3,
  `restore-intent.v3.<pid>.json`); recovery requires that token and requires the directory to hold
  nothing but it, so a directory that merely looks like a namespace is left untouched. Schema-1 and
  schema-2 markers are consumed without deleting anything, because neither records a token.
  `tests::a_preexisting_empty_namespace_at_a_recorded_path_is_never_removed` and
  `tests::previous_schema_marker_is_consumed_without_deleting_anything` pin it.
- **Deterministic collision regressions, one with a real kill.**
  `linux_integration::a_preexisting_file_and_empty_directory_at_recorded_backup_paths_survive_kill_and_recovery`
  plants a file at one recorded namespace path and an empty private directory at the other while a
  real process is paused at `after-intent`, kills it, and requires both to survive recovery (bytes,
  inode, still-empty directory) while the destinations are restored and later reused.
  `tests::a_preexisting_entry_at_the_planned_namespace_name_is_never_adopted` covers the same
  collision without a kill, and `tests::recovery_removes_only_transaction_owned_backups` covers
  every rejected path shape.
- **The reserved supervisor environment names are documented** in
  `docs/OUTPUT_RESTORE_SEMANTICS.md` §10 and `SAFETY.md`, together with the rule that makes the
  identity exclusion sound: the listed names are removed from the child's environment before the
  identity is computed.
- **The restore lock's scope is stated correctly.** It is an exclusive `flock` on
  `<cache root>/restore.lock`, not a host-wide lock: restores that share a cache root serialise,
  restores with different cache roots do not.
- **Public research beta material.** `CONTRIBUTING.md` gained the research workflow; new
  `docs/RESEARCH_GUIDELINES.md` states the falsifiable-hypothesis, prior-art, reproducible-
  experiment and acceptance-criteria obligations and the preservation of negative results; new
  `docs/EXTERNAL_BENCHMARK_REPRODUCTION.md` is the external operator's reproduction guide; the
  issue templates gained `research-proposal` and `benchmark-reproduction`; `ROADMAP.md` records the
  public research roadmap and the stable-versus-experimental branch policy; the README now starts
  with what the tool is, what a first run looks like and what it will not do.
- **Release audit.** Tracked files were scanned for credentials, personal information and build
  output; obsolete claims (the superseded bzip2 speedup, "atomic restore", "race-free", "host-wide
  lock") were corrected or marked superseded. Results: `docs/PUBLIC_RELEASE_AUDIT.md`.

## 0.3.0-alpha.1 (research prerelease, prepared, not published)

First research prerelease after `v0.2.0-beta.1`. It is labelled alpha because the
correctness contract now states an operating assumption it cannot enforce: no
external process may mutate an input during the reuse window
(`docs/FINAL_CORRECTNESS_CONTRACT.md` §11). It is a research artefact, not a
stable tool.

- **Stale reuse from a test-style environment variable fixed (Phase AF2).** Every variable whose
  name started with `TRACEJIT_TEST_` was skipped when hashing the environment but still handed to
  the traced command, so a program that read one could be served the previous value's cached
  output; a record made while the variable was absent was replayed after it appeared (reproduced
  on the Phase AF1 head). The exclusion is now a closed list of supervisor-only fault-injection
  knobs, and those are removed from the traced command's environment before the identity is
  computed. Any other variable — including other `TRACEJIT_TEST_*` names — is ordinary
  application environment: hashed, recorded and forwarded unchanged.
- **Restore intent is written ahead of its backups (Phase AF2).** Creating a backup before
  persisting the intent left a window in which a killed restore orphaned a second hard link that
  nothing named, making the destination permanently unrestorable. The intent is now durable first
  and names every backup; a name that was never created is skipped by recovery. Process-kill
  experiments now cover every boundary of the protocol.
- **Recovery validates recorded backup paths (Phase AF2).** Recovery unlinks a path only when it is
  a regular file in a recorded destination's directory carrying the generated backup name, never a
  symlink, directory or the destination itself, so a malformed intent cannot delete unrelated
  files. Recovery and restoration hold the same host-wide `restore.lock`.
- **Benchmark input acquisition repaired (Phase AF1).** The workflow failed with a digest
  mismatch because the fetched bytes were not the pinned archive; the old code promoted whatever
  it downloaded, had no fallback, and never removed a bad file, so the failure repeated. The
  downloader now validates HTTP status, content type, length and archive structure, verifies the
  pinned SHA-256, promotes atomically, falls back to a verified second source, repairs a corrupt
  cache and supports offline verification. The pinned digest is unchanged.
- **Hard-kill restore recovery actually exercised (Phase AF1).** A real `SIGKILL` between two
  output renames now has a passing integration experiment and a repaired standalone harness. It
  found a product defect: backups created by the interrupted restore were never removed, leaving
  destinations multi-linked and permanently unrestorable. The intent now records them and recovery
  removes them for a provably dead writer. Multi-output restoration remains non-atomic
  (refuse-and-retrace).
- **Concurrent restores of one record are serialized (Phase AF1).** A backup hard link makes a
  destination multi-linked during the restore, so two concurrent restores could each refuse the
  other's backup with `the current output has multiple hard links` (found by hosted CI). An
  exclusive `flock` on `restore.lock` now covers validate, stage, backup, apply and cleanup; the
  kernel releases it if the process is killed.
- **Harness defect corrected.** The restore-fault harness's discovery and reuse runs had different
  stdin targets, which is part of the execution identity, so the "hit" was a miss. Both harnesses
  pin stdin to `/dev/null` and close descriptors deterministically.
- **Enforcement is qualified on a capable host.** The complete lifecycle
  (discovery, candidate, policy installation, `PROVEN`, enforced reuse, mutation,
  re-execution) is measured and asserted end to end for read-only commands on a
  kernel with Landlock ABI 8. `benchmarks/phase_af/enforcement_lifecycle.py`,
  `benchmarks/results/phaseaf/enforcement_lifecycle.json`.
- **`PROVEN` is now visible on a hit.** The plain-mode report prints the record's
  class on the reuse path; previously a `PROVEN` record could be reused without
  the report saying the policy had been installed. The label means "policy
  installed", never equivalence, and the explanation is unchanged.
- **New negative regression.** `a_producer_that_replaces_an_existing_output_is_not_promoted`
  pins the fail-closed refusal that stops a timestamp-setting producer from being
  promoted to `PROVEN`.
- **Four new policy tests** in `tracejit-sandbox`: read/write separation, an
  undeclared neighbour of a declared path, a policy that cannot be installed, and
  a policy the mechanism cannot express.
- **Corrected headline arithmetic.** The `bzip2` applicability result is `5.22x`
  and `80.8%` less cumulative execution time against native, recomputed from the
  raw session rows; the earlier `5.6x` was arithmetic drift. Tables are generated
  from evidence by `benchmarks/phase_af/build_tables.py`, and
  `benchmarks/phase_af/test_tables.py` fails when a table disagrees with it.
- **Break-even is defined four ways** (equal cost, strictly positive saving,
  measured session, model estimate) and documents must say which one they use.
- **The verified-replay figure is a cost model, not a lower bound.** The estimate
  is a serial sum of measured components; overlapping implementations can beat it.
- **Documentation:** `docs/FINAL_CORRECTNESS_CONTRACT.md`, `docs/FINAL_RESEARCH_REPORT.md`,
  `docs/PAPER_REVIEW_AUDIT.md`, `docs/RELEASE_QUALIFICATION_V03.md`,
  `docs/REPRODUCTION_PACKAGE.md`, `paper/`. Phase AD/AE reports are marked
  superseded where they disagree with the contract.
- No product behaviour changed outside the report line and the new tests.

## Unreleased (`development/v0.3`, Phase U)

Compatibility modelling and verification work on top of the published
`v0.2.0-beta.1`. No version bump, no release. Native reuse semantics are
unchanged; the additions only admit observations whose value is already
reproduced by existing guards.

- The null device is classified by device identity (character device 1:3,
  checked on the open descriptor) instead of being refused as an unhashable
  path, so `open("/dev/null")` reads and writes no longer block reuse.
- Create-only `epoll_create1` instances are process-internal; `epoll_ctl`,
  `epoll_wait`, reads from the descriptor and failed creation still refuse.
- `fcntl(F_SETFL)`/`ioctl(FIONBIO)` are admitted only when the sole changed
  bit is `O_NONBLOCK` on a regular file this process opened and before it has
  created a child. `O_APPEND`, pipe and inherited-descriptor rewrites refuse.
- Pure `prlimit64` queries for the four limits `RuntimeIdentity` already
  guards are no longer effects; installing a limit still is.
- `EBADF` on a negative descriptor and `ENOTTY` from `TCGETS` on an internal
  pipe are treated as the deterministic observations they are.
- New `benchmarks/realworld/census_v03.py`: a twenty-workload held-out corpus
  that imports the existing census harness. `docs/COMPATIBILITY_V03.md`
  records the measured blocker taxonomy, the accepted and rejected models, and
  the metadata-guard (`atime`) deopt it found.

### Phase U1 (CI stabilisation)

- `fcntl` flag queries (`F_GETFL`, `F_GETFD`, `F_GETOWN`, `F_GETLEASE`,
  `F_GETPIPE_SZ`) are process-local only for descriptors this execution
  created. On an inherited descriptor the flags were chosen elsewhere and no
  guard records them, so the query now refuses instead of replaying the
  previous run's branch.
- Integration harness: `pipe2(O_CLOEXEC)` for test-created pipes, no
  descriptor is ever closed by the harness, `pre_exec` closures touch only
  descriptor 9, the two tests that install descriptor 9 run in their own
  re-executed process, and the timing lock recovers from poisoning. The
  inherited-descriptor enforcement itself is unchanged.
- Descriptors the test process inherited from its parent (for example the
  two GitHub Actions hands to the step) are dropped from every child. Phase
  U2 replaced the first process-wide marking with a per-spawn sweep; see
  below. Nothing is closed, so no component's descriptor becomes invalid; the
  assertion that used to fail the run on their presence is gone.
- `auto_admission_skips_short_commands_and_caches_expensive_ones` asserts
  the admission rule against the cost the measuring run reports, not
  against an assumption that the host runs `wc` inside the break-even
  window. `tracejit_core::HIT_COST_FLOOR_NS` is public for that test.
- New regression `an_inheritable_parent_descriptor_is_refused` proves a real
  parent-held descriptor is refused by number, cannot produce a HIT, falls
  back to a native run, and stops blocking reuse once closed.
- `docs/PHASE_U1_REPORT.md` records the root causes, the syscall-model audit,
  the warm-hit profile against `v0.2.0-beta.1`, and the `atime` analysis.

### Phase U2 (descriptor race elimination)

- The integration harness no longer modifies the descriptor table of the
  shared test process. Each spawn marks the descriptors it did not hand over
  `FD_CLOEXEC` in `pre_exec`, with one `close_range(3, …, CLOSE_RANGE_CLOEXEC)`
  call in the forked child. That child has one thread and a private copy of
  the table, so no unrelated test or thread can observe the change; nothing is
  closed; descriptors above 1023 are covered; and there is no
  `F_GETFD`/`F_SETFD` window. Older kernels fall back to a loop bounded by
  `RLIMIT_NOFILE`, race-free for the same reason.
- `invoke_inheriting` states explicitly when a spawn must keep the table, and
  is used only by the inherited-descriptor regressions.
- New regression
  `runner_inherited_descriptors_do_not_contaminate_runs_and_are_still_refused`
  re-executes the test binary with 142, 145 and 1500 open and inheritable,
  reproducing CI run `44235001207` across a real `exec`: ordinary runs reuse
  with no `EBADF`, handing the table over is refused by descriptor number
  (including above 1023) with native output and status, and closing restores
  reuse.
- Production code is untouched; `target/release/tracejit` is byte-identical
  before and after the change.

## 0.2.0-beta.1

First independently packaged public beta. No optimization research branch was
merged: Phase Q, R and S all produced negative results, so newest-first
candidate selection and strict hashing remain the production defaults.

- Single-source version declaration in `VERSION`, with
  `scripts/check-version-consistency.sh` and CI enforcement.
- `scripts/package-release.sh` builds the archive with README, licenses,
  security/safety/architecture docs, install and benchmark guides, provenance
  manifest and CycloneDX SBOM; `SHA256SUMS` covers the archive, manifest and SBOM.
- `scripts/release_manifest.py` records commit, commit date, Rust toolchain,
  lockfile hash, target, and per-file hashes. Byte-for-byte reproducibility is
  not claimed.
- `scripts/install-release.sh` and `scripts/test-install-release.sh` are
  version-parameterized, verify the archive checksum, the archive layout, and
  the binary's reported version, and refuse corrupt or truncated archives.
- Release and public-install workflows derive the version instead of hardcoding
  it, and the public install check now verifies the current release.
- `benchmarks/releases/run_release.py` produces the committed release benchmark
  package: direct vs cold vs warm on CPU-heavy, short-command, compression, ETL
  session, 64 MiB restore, invalidation and concurrency scenarios, plus the
  real-world census and Make/Ninja comparison.
- New `docs/LIMITATIONS.md`, `docs/INSTALL.md` and
  `docs/BENCHMARK_REPRODUCTION.md`; README states the prototype status and the
  supported platform explicitly.

## Unreleased (final adversarial package on main@827b776)

Documentation and verification packaging for mandate §§1–18 (PRs #26–#30): live baseline/invariants; P0 process/TOCTOU/restore-intent; P1 census/e2e/admission/CEGAR/assurance/security/prior-art matrix; artifact evaluation and FINAL_ANSWER. Product semantics of #27–#28 remain as merged; no version bump. See `docs/final/FINAL_ANSWER.md`. Open `cargo audit` finding RUSTSEC-2026-0459 deferred.

## 0.1.1

- `tracejit explain` prints observed inputs, outputs, and guards without environment values.
- `tracejit doctor` names an unsupported OS and architecture, explains a ptrace denial, and separates `GUARDED` reuse from `PROVEN`.
- A file-backed `MAP_SHARED` mapping that is writable, or that `mprotect` makes writable, is `UNKNOWN`. `mremap` of a recorded file mapping is `UNKNOWN`. v0.1.0 ignored these syscalls.
- vDSO `clock_gettime`, `gettimeofday`, and `time` are redirected to real syscalls before the first userspace instruction. If that cannot be completed, the trace is `UNKNOWN` and is not reused.
- The 312.913 ms and 7.396 ms results stay attached to commits `e9684c1` and `63e3363`. They were not remeasured for 0.1.1.

## 0.1.0

Linux x86_64 release. The published measurements are the synthetic C transform at `e9684c1` (312.913 ms to 3.972 ms) and the short C ETL at `63e3363` (7.396 ms to 7.957 ms).
