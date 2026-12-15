# P0-F1 Phase D: implementation and measured evidence

Design approved at `52be8d2` (revision 3). Production base `2dd1272`. Branch
`fix/output-prestate-permission-soundness` (PR #79). Nothing merged or self-approved.

## 1. What was implemented

A permission layer alongside the existing effect pipeline, not a rewrite of it.

| Area | Change |
| --- | --- |
| `tracejit-effects` | `permission.rs`: `PathState`, `ParentContext`, `FilesystemIdentity`, `CredentialDomain`, `LifetimeId`, ordered `PermissionObservation` with `ObligationId { effect_sequence, process, lifetime, operation, path }`, `ObligationManifest` (schema `2`), `derive_required/observed/enforced`. New `ReadEffect::Permission` and `ControlEffect::Umask`. |
| `tracejit-trace` | Capture at syscall exit for write-capable opens (destination pre-state from the existing entry-time fingerprint, umask/credential at exit), `umask(2)`, `mkdir`, `chmod`, `chown`, `unlink`, `rename`, and the initial umask/credential of the root and of every forked child. `clone`/`clone3` flags are parsed; `CLONE_FS` is refused. An `exec` that changes credentials is refused. |
| `tracejit-guards` | Four new guards: `Permission`, `ProcessUmask`, `CredentialDomain`, `FilesystemContext`, plus `compile`, mode arithmetic with `CAP_DAC_OVERRIDE`/`CAP_DAC_READ_SEARCH`, sticky/`CAP_FOWNER`, ordered umask replay, filesystem allowlist (`ext4`, `xfs`, `btrfs`, `tmpfs`). |
| `tracejit-cache` | Output artifact version `3`: normalized `unix_mode (0o7777)` and `unix_file_type (0o170000)`; staged metadata verification (mode, type, uid/gid, `nlink == 1`, `security.capability`); destination inspection (ACL, capability, inode flags). An output that cannot be read back (a mode with no owner-read bit) is a typed capture refusal, not a fatal cache error. |
| `tracejit-core` | Manifest construction, A/B/C completeness reconciliation, admission gate before `can_reuse`, four guard kinds compiled per record, per-output `PermissionArtifact` anchor, `permission_obligations` stored with each record. |
| `tracejit-cli` | Report lines for the new guard kinds. |

Binding corrections from the review, as implemented:

- `R-UMASK-MASK-BITS`: the argument is normalized to `0777`; `umask(07777)` then a `0666`
  creation produces `0000`, tested.
- `R-UMASK-CHILD-INHERIT`: a child's inherited mask is replayed from the parent's mask at the fork
  sequence; the test fixture starts from a mask different from the replayed one.
- `R-COMPLETE-UNKNOWN-VERSION`: schema `2` is current; unknown-version tests use `0`, `1`, `3`,
  `99` (artifact version) and any non-`2` manifest schema.
- Unchanged-ownership `chown` still changes metadata (both `chown` paths are obligations).
- Privilege-changing executables: a credential change at `exec` is refused (unmodelled).
- Mount identity and namespace mappings: `statfs` `f_type`, `f_fsid` and `st_dev` must match; an
  unsupported filesystem refuses the execution; a probe falls back to the parent when the
  destination does not exist yet (same filesystem, `st_dev` compared).
- Open-flag semantics: write-capable opens without `O_CREAT` on an absent path, non-regular
  destinations, `O_EXCL` destination changes, ACLs, capabilities, immutable/append-only inodes,
  overlayfs/FUSE/network filesystems and multi-linked outputs are refused.
- Append-only parents refused; rename exchange and other unmodelled rename forms refused.
- Semantic payload consistency: every compiled `Permission` guard's stored expectation must equal
  its manifest entry, in addition to occurrence identity.
- Permission-relevant failed syscalls: failed operations stay ordinary failed reads/writes; no
  observation is recorded for them, and the existing refusal rules cover the unmodelled cases.

## 2. Phase D-1: counterexamples on a freshly built original-base binary

Base worktree: `git worktree add --detach /tmp/tracejit-base-2dd1272 2dd1272`, built with a
separate target directory (`CARGO_TARGET_DIR=/tmp/tracejit-base-target`), `2dd1272` clean,
`rustc 1.100.1`, kernel `7.0.0-38-generic`.

```
python3 research/p0/campaign/minimal_repro.py --expect divergence --trials 2 --out /tmp/base-divergence.json
```

14/14 trials reproduced (7 cases × 2), each a real `Reused` hit with content equal and the
tabulated permission divergence:

| Case | Restored / fresh mode |
| --- | --- |
| `PROC-01` | 0644 / 0600 |
| `PROC-03` | 0644 / 0664 |
| `PROC-04` | 0600 / 0644 |
| `PROC-08` | 0644 / 0600 |
| `FD-06` | 0644 / 0600 |
| `RESTORE-02` | 0600 / 0644 |
| `RESTORE-03` | 0644 / 0755 |

`R-UMASK-RETURN` (the hypothesis that the `umask(2)` return value is unobservable) is **false**: the
base served a cached `printf("%03o", umask(0022))` that printed `022` while the native oracle under
an inherited `077` printed `077`. Reproduced 2/2. The correction covers it by guarding the
inherited mask, not by modelling the return.

The mask-normalization rows (`R-UMASK-MASK-BITS`) are acceptance-only; on the base binary the
`07777` row additionally aborted with `EACCES` while reading back the mode-`0000` output.

## 3. Phase D-2: corrected binary

Built with `cargo build --release -p tracejit-cli` in a separate target directory.
SHA-256 `a86273f5edee5023dcf2a0d7856883a65720ecf4c3c228454cea77dcd4b3008e`.

```
python3 research/p0/campaign/minimal_repro.py --expect sound --trials 2 --out /tmp/final-sound.json
python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2 --out /tmp/final-umask.json
```

- 14/14 sound acceptance trials: every case is either a correct hit or a conservative retrace; in
  this environment all seven retrace (`Executed`), and stdout, stderr, exit status, content and
  permissions equal a fresh native execution, including the recipe's expected native mode.
- 6/6 sound for `R-UMASK-RETURN`, `R-UMASK-MASK-BITS-07777` and `R-UMASK-MASK-BITS-07111`; the
  return now prints `077` and the `07777` case produces an unreadable mode-`0000` output without
  aborting.

Full suite on the final code (`TMPDIR` pointed at an ext4 directory, because this VM's `/tmp` is
overlayfs and the design refuses overlayfs for output reuse):

```
TMPDIR=$PWD/target/testtmp cargo test --workspace
```

All build configurations pass: 48 cache, 5 certificate, 91 `linux_integration`, plus the remaining
unit and integration binaries (23 effects, 44 guards, 60 trace, 11 core, 8 tracejit-sandbox, …).
`cargo clippy --workspace --all-targets` was reported as "clean except pre-existing style lints"
at `c84ba73`; that was not a strict check. Revision 2 runs
`cargo clippy --workspace --all-targets --all-features -- -D warnings` to a clean exit (§8.7).

## 4. Performance (§8)

`python3 research/p0/campaign/perf_compare.py`, same protocol and environment, 20 warm runs each:

| Workload | Base cold | Base hit median (p90) | Corrected cold | Corrected hit median (p90) | Hits |
| --- | --- | --- | --- | --- | --- |
| `filter` (`/bin/true`) | 15.5 ms | 4.10 ms (4.58) | 15.5 ms | 4.81 ms (5.09) | 20/20 both |
| `output` (`create_out`) | 15.5 ms | 7.27 ms (10.31) | 17.1 ms | 8.43 ms (12.78) | 20/20 both |

Hit-path cost rises by about 0.7 ms (filter) and 1.2 ms (output); cold cost is unchanged within
noise. No workload lost its eligibility in this environment. A performance loss was not allowed to
justify any incorrect hit.

## 5. Behaviour changes to existing tests

An earlier version of this section claimed three integration expectations were updated. The
reviewed `c84ba73` diff changed **two**, not three:

- `enforced_execution_is_proven_reused_and_invalidated`: deleting the recorded output became a
  changed destination pre-state, so the test stopped deleting it before asserting a `Proven`
  reuse. Revision 2 restores deletion as a *separate negative control* instead of mixing it into
  the positive one (§8, B1).
- `a_hard_linked_output_retraces_instead_of_aborting`: the refusal now happens in the permission
  guard (`nlink > 1`) rather than in the restore precondition, so the assertion is "not served"
  rather than "aborted". Revision 2 requires an actual warm hit before the link is created
  (§8, B1).
- **Withdrawn:** the claim that a rename test was modified at `c84ba73`. The reviewed diff
  contains no rename-test change. `rename_source_bytes_are_an_input_even_when_the_source_is_recreated`
  already asserted the pre-existing write-input classification of the rename source; it was not
  edited, and it never covered permission metadata at either rename endpoint. Revision 2 adds that
  coverage as a new test rather than re-labelling this one (§8, B3).

## 6. Reproduction commands

```
git worktree add --detach /tmp/tracejit-base-2dd1272 2dd1272711e09fea79c8fa3d803bc32425c66acb
CARGO_TARGET_DIR=/tmp/tracejit-base-target cargo build --release -p tracejit-cli \
  --manifest-path /tmp/tracejit-base-2dd1272/Cargo.toml
cargo build --release -p tracejit-cli           # corrected
python3 research/p0/campaign/minimal_repro.py --expect divergence --trials 2   # with the base binary
python3 research/p0/campaign/minimal_repro.py --expect sound --trials 2        # with the corrected binary
python3 research/p0/campaign/umask_return_repro.py --expect divergence --trials 2
python3 research/p0/campaign/umask_return_repro.py --expect sound --trials 2
TMPDIR=$PWD/target/testtmp cargo test --workspace
TMPDIR=$PWD/target/testtmp python3 research/p0/campaign/perf_compare.py \
  --base /tmp/tracejit-base-bin --corrected "$PWD/target/release/tracejit"
```

## 7. Remaining limitations

- Overlayfs, FUSE and network filesystems refuse output reuse by design; on such a workspace every
  output-producing command retraces.
- ACL digesting and inode-flag modelling are deferred; their presence refuses reuse.
- Thread-creating commands remain ineligible under the existing rule.
- The `umask(2)` return is covered by the inherited-mask guard, which is conservative: a changed
  inherited mask retraces even if the program never observes the return value.

## 8. Revision 2 (review of `c84ba73`: B1–B8)

Revision 2 is on the same branch (`fix/output-prestate-permission-soundness`) on top of `c84ba73`.
No new PR, nothing merged, nothing self-approved. Provenance for every run in this section:

| Item | Value |
| --- | --- |
| Reviewed parent | `c84ba73d6fdd27d3f0b09dc3239ccfc9a7b477af` |
| Reviewed binary, preserved for the whole campaign | `target/old/tracejit-c84ba73`, sha256 `a86273f5edee5023dcf2a0d7856883a65720ecf4c3c228454cea77dcd4b3008e` |
| Revision-2 binary | `target/release/tracejit`, sha256 `9e7bd5be398df259d1baf99a22ff2efb10052b8d8d31f1257963c175b4119c1f` |
| Fixture driver | `research/p0/campaign/bin/p0-driver`, sha256 `8b75f0cd036fee5c3a08e30da4c3750f506433a7b900268065bb303b47a48000`; source `tests/fixtures/fixture_driver.c`, sha256 `c26879a038c916d341763d61b1ccdd1037a0413f7bfbcc317aa31b0748236aee` |
| Host | Linux 7.0.0-38-generic, unprivileged (no `CAP_CHOWN`, no mount capability), `TMPDIR=$PWD/target/testtmp` on ext4 |
| Harness | `research/p0/campaign/revision2_repro.py` (`--binary`, `--expect sound|divergence`, `--label`, `--out`, `--trials`) |

Raw records, committed with this document, are under `research/p0/campaign/raw/revision2/`:
`old-c84ba73-divergence.json`, `new-sound.json`, `minimal-repro-sound.json`,
`umask-return-sound.json`, `perf.json`, `perf-run1.json`–`perf-run3.json`, and
`perf.provenance.json` for the harness that records only measurements. Every record pins the
exact binary it measured (sha256 `9e7bd5be…` for Revision 2, `a86273f5…` for the reviewed binary),
the fixture driver and its source sha256, the compiler and the kernel; `old-c84ba73-divergence.json`
and `new-sound.json` additionally carry `git_head` `132a491…` with `git_status_clean: true`,
recorded by a run whose outputs were written outside the tree. `minimal_repro.py` and
`umask_return_repro.py` pin `tracejit_sha256` instead of the commit, and `perf*.json` carries no
provenance of its own: `perf.provenance.json` records both binaries, the commit and the four
exact commands. The campaigns also carry every trial's cold/warm/decision invocations,
observations, decision reason and fresh-oracle observation. The binary measured was rebuilt from
the committed tree and confirmed byte-identical (same sha256) before and after the re-record.

Every decision run is compared against a **fresh native execution** of the same mutated state in a
sibling directory (`run_native`), not against the same binary's own retrace.

### 8.1 B1 — exact external destination class

**Change.** `validate_permission`'s `Creation` arm (`crates/tracejit-guards/src/permission.rs`) no
longer accepts "absent or existing". It probes the live path and requires the class recorded at
creation (`destination`: mode, uid, gid and type, `nlink` for regular files) **or** the class the
creation itself produced (`produced`, captured at exit from the bound descriptor). Device and
inode numbers are deliberately not compared: a legitimate restore publishes the artifact, which
replaces the inode. Anything else is `PermissionFailure("creation destination class changed")`.
Exclusive creates (`O_EXCL`, `O_DIRECTORY`, path-only opens) additionally require confirmed
absence; `nlink > 1`, an ACL/capability/inode flag on the destination, or a non-writable parent are
refused.

**Counterexample.** Record with an absent destination under umask 022 → output 0644. Reuse where
the destination already exists with mode 0600 and umask 022: the cached restoration publishes 0644
while a fresh truncating run yields 0600.

**Regression.** `R2-B1-MODE` in `revision2_repro.py` (differential, expected
`(recorded=0644, fresh=0600)`), plus `permission_admission_tests` in `tracejit-core` (artifact
mode/payload/anchor mismatches) and the existing create tests in `linux_integration`.

**Outcome on `c84ba73` (both trials): reproduced.** `Reused`, `restored=0644`, `fresh=0600`. The
reviewed binary serves the file the review predicted.

**Outcome on Revision 2 (both trials): sound.** The record is refused at the creation guard and
the fresh execution's 0600 is observed; `R2-POS-CREATE` and `R2-POS-UMASK` still hit on the same
binary, so the guard does not reject ordinary reuse.

Two companion differentials were attempted and are reported as they actually behaved:

- `R2-B1-ACCESS` (destination present but 0444): **negative on `c84ba73`** — the pre-existing
  output write-open precondition already refuses it (`Executed`/`Ineligible`), so no incorrect hit
  exists to reproduce. The corrected binary is sound as well.
- `R2-B1-OWNER` (destination owned by another uid): **skipped** — `chown` to another uid returns
  `EPERM` on this unprivileged host, so the transition cannot be created. Ownership is covered by
  the guard's mode+uid+gid comparison and by unit tests; the skip is recorded with its `EPERM`.

### 8.2 B2 — occurrence-specific decisions, not `(pid, path)`

**Change.** `permission_completeness` (`crates/tracejit-core/src/lib.rs`) now builds anchors from
the recorded observations as `(effect_sequence, ObligationKind, path)` — one anchor per actual
decision, never collapsed by process and path. Each anchor must have exactly one compiled
decision; a creation counts only when the open actually carried `O_CREAT` (a plain `write(2)` is
not a permission decision, which is what made the collapsed count wrong in both directions).
Process-level obligations are reconciled by full ordered equality between `compile(manifest)` and
the recorded guard vector (`permission_guard_correspondence`), and `artifact_correspondence`
compares each artifact path *and* normalized mode with the manifest's final post-state for that
obligation. `ProcessUmask` anchors are the recorded `umask(2)` sequences plus every creation
sequence; `FilesystemContext` must exist once per output path; `CredentialDomain` must be present.

**Regression.** `permission_admission_tests` (new module): jointly omitted observation *and* its
guard, a dropped guard, a tampered payload, a missing intermediate operation, an artifact whose
anchor/mode/path differs, and a manifest whose guard set is a strict subset of the compiled one.
Each fails admission with the specific reason.

**Outcome on `c84ba73`: negative, and recorded as such.** These are structural omissions inside a
record; the CLI cannot inject a forged record, so there is no binary-level counterexample to
reproduce. The reviewed implementation's rule (one decision per observed `(pid, path)`, no
guard-set equality) is what the new unit tests exercise, and each of them asserts a refusal the old
rule would not produce.

### 8.3 B3 — rename endpoints

**Change.** `PermissionExpectation::Rename` now carries the recorded source and destination
`PathState`, both parent contexts (including the sticky bit), and the credential digest. The guard
validates both endpoints' type, mode, owner, group and link count; the destination may also be the
source's class, because a rename installs the source inode there. Either endpoint that is
`PathState::Other`, a source with `nlink > 1`, an endpoint carrying an ACL, capability or inode
flag, a non-writable or non-searchable parent, and an unauthorized sticky-directory replacement are
refused. `RenameSource` and `RenameDestination` remain distinct obligations, so the source and the
destination are validated separately even when they share a path string.

**Counterexamples.** `R2-B3-RENAME-SOURCE` (source recreated with 0664 where the record saw 0644)
and `R2-B3-RENAME-DEST` (destination already present with 0700 where the record saw it absent).

**Outcome on `c84ba73`: both negative at the CLI level, with the actual reasons preserved.** The
source is refused by the pre-existing file fingerprint (`dev, ino, mode, …`): a recreated source
has a new inode, so the reviewed binary deoptimises before its permission layer is consulted. The
destination is refused by the pre-existing pre-state metadata read for the same reason. The
records keep those outcomes rather than claiming a divergence.

**Positive, unit-level coverage of the new guard.** `rename_requires_both_endpoint_metadata`
(`tracejit-guards`) validates a real source (0644) with an absent destination, then asserts
refusal after the source is chmod-ed to 0664 and after a 0700 destination appears. The integration
test `a_renamed_source_whose_metadata_changed_is_not_served` asserts that the delivered output
never becomes the recorded 0644 when the source is recreated with 0664.

### 8.4 B4 — mount identity

**Change.** `FilesystemIdentity` now records `f_type`, `fsid` and `st_dev` (from `statfs`), the
kernel `mount_id` and the mount's `ro`/`idmapped` options (`/proc/self/mountinfo`). The identity is
compared whole, and `validate_filesystem` refuses: a filesystem type outside the supported
allowlist (ext/xfs/btrfs/tmpfs), `mount_id == 0` (which is exactly what a pre-Revision-2 record
decodes to, so old records are refused rather than silently accepted), an id-mapped mount, a
read-only mount, an unreadable identity, and any change. The parent fallback is used only when the
path is confirmed absent; the identity is re-keyed to the rule's path so a fallback is not reported
as a filesystem change, and `PathState::Other` yields no identity and therefore a refusal.

**Outcome on `c84ba73`: negative / not constructible.** The reviewed record has no mount fields at
all, so there is nothing to forge against it. A same-device bind mount and an id-mapped mount both
require `CAP_SYS_ADMIN`, which this host does not grant, so those differentials are **skipped**
with the actual failure. The refusal arms are covered by unit tests; `/workspace` (ext4) is
supported while `/tmp` (overlayfs) is refused, which is why every harness sets `TMPDIR`.

### 8.5 B5 — capture, exit consistency, lifetimes

**Change.** Permission-relevant syscalls capture their pre-state at entry (`probe_path_state`,
`PathSnapshot`). Write-capable opens bind the descriptor (`/proc/<pid>/fd/<fd>`) to the path and
inode and record `produced` at exit; metadata changes, deletes and renames re-check that the exit
state is consistent with the modelled change and refuse when it is not. `lifetime_existing` binds a
logical lifetime to `(dev, ino)` and returns `None` when that inode was already retired by this
execution (`retired_inodes`); the caller turns that into a refusal instead of letting a recycled
inode inherit an earlier lifetime. Delete and rename retire the old identity.

**Outcome on `c84ba73`: negative at CLI level.** Forcing the kernel to recycle a specific inode
through the trace surface is not deterministic, so no CLI counterexample is claimed. The recycling
check is covered by the trace unit test in `phase3d_tests` and by the `retired_inodes` refusal.

### 8.6 B6 — privilege-changing executables

**Change.** `refuse_privilege_changing_executable` runs at the root exec and every child exec. An
executable whose mode has `S_ISUID`/`S_ISGID` (`mode & 0o6000`) or that carries a
`security.capability` attribute is recorded as an `Unknown` effect, so the execution is ineligible
**independently of whether a credential change was observed**; an unreadable metadata probe is
likewise `Unknown`.

**Counterexample.** `R2-B6-SETUID-EXEC`: a 04755 copy of the driver.

**Outcome on `c84ba73`: reproduced at the eligibility level.** The record is admitted
(`cold_eligible=True`) and served (`Reused`). Revision 2: `cold_eligible=False`, never served.

### 8.7 B7 — staged metadata, ACLs, publication, artifact correspondence

**Change.** Capture refuses an output that carries a POSIX access ACL, a `security.capability`
attribute, or an immutable/append-only inode flag (`supported_output_metadata`), and a parent
carrying an ACL or inode flags. The staged artifact is inspected before publication and the
published result is verified afterwards (`verify_published_metadata`) with rollback on drift. The
artifact must correspond exactly to the manifest's final post-state for that obligation
(`artifact_correspondence`: path and normalized `07777` mode). The existing journal and recovery
boundaries are unchanged.

**Counterexample.** `R2-B7-ACL-OUTPUT`: an output with an access ACL granting access beyond 0640.

**Outcome on `c84ba73`: reproduced at the eligibility level** — `cold_eligible=True`, i.e. the
reviewed binary records an output whose ACL it cannot restore. Revision 2 refuses the record
(`cold_eligible=False`). Cache unit tests cover the refusal, the published-metadata drift and the
deletion post-condition.

### 8.8 B8 — evidence, controls, verification

- Raw trial records committed under `research/p0/campaign/raw/revision2/`, with provenance and
  every trial's invocations.
- The harness supports explicit binary selection, `--expect sound|divergence`, labels, output
  paths, and records skipped and negative outcomes instead of failing on them. A harness defect
  found during this revision (it passed the operation name where the program belonged, so every
  invocation exited 63 and produced meaningless records) was fixed; the run made before the fix
  was discarded and is not cited here.
- Positive controls: `R2-POS-CREATE` (0644) and `R2-POS-UMASK` (0600 after `umask(077)`) hit on
  both binaries.
- Invalidation control: `R2-INVAL-DELETE` (recorded output deleted) is a **negative on
  `c84ba73`** — the pre-existing pre-state fingerprint already refuses it — and is retained as the
  negative control. The enforced integration test asserts the same behaviour separately from its
  positive control.
- The fourteen original mandatory trials: `minimal_repro.py --expect sound --trials 2` → 14/14
  sound against the Revision-2 binary. `umask_return_repro.py --expect sound --trials 2` → 6/6.

Verification on the final tree (all commands below were run from the repository root):

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 357 passed, 0 failed, 1 ignored; `linux_integration` 92, guards 63, cache 50, effects 46, core 27, trace 24 |
| `revision2_repro.py --expect divergence` (old binary) | 0 failures over 20 trials: 6 reproduced (B1-MODE, B6, B7 ×2 each), 8 negative (B1-ACCESS, B3-SOURCE, B3-DEST, INVAL-DELETE ×2 each), 2 skipped (B1-OWNER), 4 positive controls |
| `revision2_repro.py --expect sound` (Revision 2) | 0 failures over 20 trials: 18 sound, 2 skipped (B1-OWNER) |
| `minimal_repro.py --expect sound` | 14/14 |
| `umask_return_repro.py --expect sound` | 6/6 |

Strict `-D warnings` surfaced four lints that the earlier non-strict run had not reported: two
casts inside the creation guard (removed), `iter().any(..)` on a string slice (now `contains`), and
two test borrows (removed). Two `#[allow]`s are deliberate and documented at the site:
`clippy::large_enum_variant` on `PendingSyscall` (transient per-syscall state; boxing would add an
allocation to every traced rename) and `clippy::too_many_arguments` on `record_open_permission`
(matching the existing `record_rename_permission`).

### 8.9 Performance after correctness

`perf_compare.py`, 20 warm trials per workload per session, same host and `TMPDIR`. One session
runs the old binary then the new one; `perf-run2` swaps the roles so ordering and warm-up drift do
not favour either binary. Hit-path medians in milliseconds:

| Session | Order | filter old → new | output old → new |
| --- | --- | --- | --- |
| `perf.json` (earlier, pre-commit tree) | old → new | 4.374 → 3.857 | 7.584 → 7.337 |
| `perf.json` (post-commit) | old → new | 4.204 → 3.747 | 7.322 → 8.616 |
| `perf-run1.json` | old → new | 3.853 → 3.951 | 7.102 → 8.521 |
| `perf-run2.json` | new → old | 4.150 → 4.410 | 7.599 → 7.490 |
| `perf-run3.json` | old → new | 3.935 → 3.453 | 6.720 → 7.302 |

| Workload | Old median of session medians | New median of session medians | Delta |
| --- | --- | --- | --- |
| `filter` (`/bin/true`) | 4.204 ms | 3.857 ms | −8.3% |
| `output` (`create_out`) | 7.322 ms | 7.599 ms | +3.8% |

Cold paths are within noise across sessions (output cold ranged 15.2–23.4 ms for the old binary and
15.8–19.8 ms for the new one), and every session hit 20/20 on both binaries.

The output-hit delta is +3.8% by median of session medians (+8.7% by mean); individual sessions
ranged from −3.3% to +17.7%. The reported +16.0% is inside that spread but is not the reproducible
centre: on this host a 20-trial median varies by about ±10% between sessions, so neither the +16.0%
reported in review nor a "no regression" claim is supported by a single run. What the numbers do
support is a small residual increase on the output-hit path and no measurable change on the cold
path. Correctness was not traded for speed, and no optimisation was attempted (deferred).

### 8.10 Remaining limitations

- Ownership-transition and mount-configuration differentials cannot be created unprivileged; they
  are skipped with their actual errors and covered at unit level (§8.1, §8.4).
- Overlayfs, FUSE and network filesystems refuse output reuse, so `/tmp` workspaces always retrace.
- ACL digesting and inode-flag modelling remain deferred; their presence refuses reuse.
- Thread-creating commands remain ineligible under the existing rule.

## 9. Revision 3 (review of `ac9de00`: B1–B5, B7, B8)

Revision 3 keeps the approved design and every Revision 2 correction; B6 and the disclosed `EPERM`
limitations are closed and are not revisited. Only the seven findings the review left open are
addressed, on the same branch, with conservative refusal wherever equivalence could not be
established.

| Item | Value |
| --- | --- |
| Reviewed head | `ac9de00c0b9eb10d29a4c9c5b942fc6cf0249b31` |
| Reviewed binary, preserved for the whole campaign | `target/rev3-old/release/tracejit` (built from a `target/rev3/ac9de00` worktree), sha256 `9e7bd5be398df259d1baf99a22ff2efb10052b8d8d31f1257963c175b4119c1f` |
| Revision 3 implementation commit | `f0d97c2` |
| Revision 3 binary | `target/release/tracejit`, sha256 `c0726744dbc2b22e89453d2cff3137c435529d6f155e6d4341df86d0e189dc32` |
| Original-base binary for the performance pairs | `target/base-target/release/tracejit` from `2dd1272`, sha256 `988a872e435467a0e1c37a7f3bb5ee6d2af55b282d48c83894a62702927734aa` |
| Fixture driver source | `tests/fixtures/fixture_driver.c`, sha256 `eafe3c5a5129a1cf97d626f9d07a190382e340ed8a88f6d13774d601b2d0b35e`; built driver sha256 `31ac46c3fb8b785af0c26869b19c69c9724dadacd1e8048b1d19d0515aa26efb` (cc 13.3.0) |
| Host | Linux 7.0.0-38-generic, unprivileged (no `CAP_CHOWN`, no `CAP_SYS_ADMIN`), `TMPDIR=$PWD/target/testtmp` on ext4 |
| Harnesses | `research/p0/campaign/revision3_repro.py` (new differentials, reuses `revision2_repro.run_trial`), `revision2_repro.py` (Revision 2 corpus, unchanged), `minimal_repro.py`, `umask_return_repro.py`, `perf_compare.py`, `perf_reconcile.py` |
| Raw records | `research/p0/campaign/raw/revision3/` (new), `raw/revision2/` (unchanged, preserved) |

### 9.1 B1 — creation is not interchangeable with a failed existing open

The produced-destination rule is kept, and the equivalence the review asked for is now established
explicitly instead of assumed. `crates/tracejit-guards/src/permission.rs` admits a repeat creation
onto a *present* destination only when all of the following hold, each checked against the live
destination, not the record:

- the live destination's class equals the class the recorded creation produced (mode, uid, gid,
  type, `nlink`, as in Revision 2);
- the live destination can actually be opened with the recorded access mode and credentials
  (`check_access` with the record's uid/gid, including `CAP_DAC_OVERRIDE`/`CAP_DAC_READ_SEARCH`
  arithmetic) — this is the existing-open authorization the review found missing;
- the live destination carries no set-user-ID, set-group-ID or sticky bit (`mode & 0o6000 == 0`
  and no sticky bit), because an unprivileged `O_TRUNC` clears the special bits and file ownership
  may change, so the second run would produce metadata the record does not establish;
- `nlink == 1` and exclusive creates still require confirmed absence.

Capture closes the same hole from the other side: in `crates/tracejit-core/src/lib.rs` a creation
whose bound produced mode carries a special bit is classified `Unknown` with an explicit reason, so
no record is stored that any reuse must reject (the guard check remains as defence in depth).

**Reproduction attempt against `ac9de00` and outcome.** Two differentials were built in
`p0_driver.c` (`create_readonly`, `create_setuid`) and run twice each against both binaries:

| Case | `ac9de00` (expect divergence) | Revision 3 (expect sound) |
| --- | --- | --- |
| `R3-B1-READONLY` (create 0644, then `chmod 0644` on a 0444 destination) | **negative**: 2/2 `Deoptimized` — the Revision 1 restore precondition already refused the hit, so no incorrect hit was constructible. The record was still *admitted* (`cold_eligible: true`), which is the defect the review described. | 2/2 refused at the guard, warm and fresh both `0444`, observation equal |
| `R3-B1-SPECIAL` (create, `chmod 4644`) | **negative**: 2/2 agreed (`4644`/`4644`); the program's own final `chmod` restores the bit, so no output divergence exists on this host. `cold_eligible: true`. | 2/2 agreed (`4644`/`4644`); `cold_eligible: false` — the creation record is refused at capture |

Both negatives are preserved in `raw/revision3/old-ac9de00-divergence.json`. The claim made here is
therefore the narrow one the evidence supports: the reviewed implementation admitted both records,
and Revision 3 refuses them at admission and at reuse; neither case produced a wrong output on
`ac9de00` on this host. The regression that distinguishes a successful creation from a failed
existing-file open is
`a_created_output_the_recorded_open_could_not_write_is_not_reused`
(`crates/tracejit-cli/tests/linux_integration.rs`, fixture case `create_then_readonly`): a warm hit
is required, the destination is made `0444`, and the next run must not be served and must leave the
native mode. Unit coverage: `a_creation_destination_that_the_recorded_access_cannot_open_is_refused`.

### 9.2 B2 — completeness reconciled independently

`ManifestDerivation` no longer reduces every dimension to the occurrence map. `derive_required` in
`crates/tracejit-effects/src/permission.rs` now derives, independently: `credential_domain`
(`Option<u32>`, the root's pid, required exactly once), `initial_umask_processes` (one entry per
process), `operations` (a *set* of admissible `OperationClass`es per anchor) and `lifetime_classes`
(a set of admissible classes per anchor). `lifetime_consistency` is a new effect-level check.

`crates/tracejit-core/src/lib.rs` reconciles the three views separately: initial umask B == C,
credential domain A == B == C, operations A ⊇ B and B == C, lifetimes contained in A and exactly
reconciled with B/C. Because a set-valued anchor legitimately admits more than one class, admission
requires the observation to be *in* the admissible set rather than equal to one derived value; a
plain `O_WRONLY` open and `utimensat`/`ftruncate` share the `Metadata | ExistingWrite` shape.

A capture bug found while doing this is fixed: the rename *destination* occurrence recorded
`ObligationKind::RenameSource`, so both rename occurrences shared one kind. `push_observation_with_kind`
now lets each occurrence carry its own, and the destination is `RenameDestination`.

Tests (all in `permission_admission_tests`): `a_complete_stream_admits`, plus one test per required
observation that drops the observation *together with* its manifest entry and its compiled guard and
requires detection — `dropping_the_initial_umask_observation_with_its_entry_and_guard_is_detected`,
`dropping_the_credential_domain_observation_with_its_entry_and_guard_is_detected`,
`dropping_the_creation_observation_with_its_entry_and_guard_is_detected` — and
`a_lifetime_that_contradicts_the_effect_stream_is_detected`,
`a_manifest_payload_that_disagrees_with_the_observation_is_detected`,
`a_metadata_outcome_that_is_not_a_captured_success_is_refused`,
`a_metadata_change_is_its_own_operation_class`.

### 9.3 B3 — rename authorization and internal sources

`crates/tracejit-guards/src/permission.rs` checks sticky-directory replacement authorization with
the **actual current destination owner** from the live entry (falling back to the recorded owner only
when the entry is absent), on both endpoints, instead of trusting the recorded owner on the
destination side. A `Rename` expectation gained `internal_source: Option<u64>`: when a sequence moves
a lifetime this execution created, the expectation must name that lifetime's creation anchor, the
anchor must be a created regular file, and the moved lifetime must be the same lifetime. A rename
whose source is internal but cannot be established is refused rather than assumed. Unit coverage:
`sticky_authorization_uses_the_actual_entry_owner`, `created_lifetime_must_name_a_creation_anchor`,
`external_lifetime_must_name_the_first_observation_of_its_inode`.

### 9.4 B4 — a real supported-mount predicate

`filesystem_identity` now returns `Result<_, String>` and the predicate is no longer "ask once and
believe it":

- two independent `fdinfo` mount-id probes must agree and be non-zero;
- exactly one `mountinfo` entry must match that id, and its field count must be fully understood;
- its `major:minor` must equal the probed path's `st_dev`;
- only allowlisted optional fields may appear (`idmapped`, `unbindable`, `shared:*`, `master:*`,
  `propagate_from:*`); any other optional field, a missing entry, a duplicate, a zero id or a
  disagreement between the probes is a **refusal**, not a fallback.

`crates/tracejit-core/src/lib.rs` maps `Err(detail)` to an ineligibility reason, so an ambiguous mount
is never admitted. Coverage: `the_live_filesystem_identity_is_a_supported_writable_mount`. Bind-mount
and id-mapped differentials still need `CAP_SYS_ADMIN`; they remain disclosed skips, now backed by
refusal logic rather than by absence of a check.

### 9.5 B5 — capture context, exit consistency, lifetime table

`crates/tracejit-trace/src/linux.rs` gains `LifetimeTable`, which owns the associations between
lifetimes and pathnames:

- a created lifetime is bound to the descriptor's `(device, inode)` pair at creation, not to a name;
- an existing pathname association is **revalidated by identity** before being returned (a name that
  now resolves to a different inode is not silently reused);
- retired inodes are recorded and refused for every name afterwards;
- closing a descriptor forgets its association, and a rename moves it.

`OpenEntryContext` samples the mask, parent identity and credential context at entry and re-checks
them at exit, so an entry-time observation cannot be paired with a post-syscall world; `state_from_descriptor`
reads the state through the descriptor rather than the path. Tests (`lifetime_table_tests`):
`a_created_lifetime_is_bound_to_the_descriptor_identity`,
`an_already_associated_path_is_revalidated_against_its_inode`,
`a_retired_inode_number_is_refused_for_every_name`,
`a_rename_moves_the_association_and_closing_forgets_it`,
`a_rename_continues_the_moved_lifetime`. Deterministic inode recycling is tested directly at unit
level, as the review allows.

### 9.6 B7 — transaction-aware publication and final metadata outcomes

`crates/tracejit-cache/src/lib.rs` captures the staged identity *before* apply and verifies
publication with `verify_published_metadata(output, staged, backup)`, which requires the published
inode to be the staged inode, the published inode to differ from the private backup link's inode, and
`verify_backup_link` to still name the recorded pre-state — so a private backup link can no longer be
mistaken for the published output. The existing staged/published mode, type, uid/gid, `nlink` and
`security.capability` checks are unchanged.

Metadata operations now capture their final outcome (`MetadataOutcome::{Succeeded, Failed{errno}}`,
`Unrecorded` by default so a legacy record is refused) and reconciliation requires `Succeeded`; a
failed or unrecorded metadata obligation is refused rather than treated as a no-op. Artifact
correspondence is exact: `entry.id.lifetime == permission.final_lifetime` for every artifact, not a
subset match. Coverage: `publication_identity_is_checked_against_the_transaction`,
`a_metadata_operation_without_a_captured_success_is_refused`.

### 9.7 B8 — recomputed campaign and accounting

All Revision 2 raw records are preserved unchanged under `raw/revision2/`. The Revision 2 corpus was
re-run against both binaries with the unchanged harness; every trial pins the binary sha256 and the
fixture driver hashes:

| Corpus, binary | Trials | Sound | Refusals / negatives | Skips | Positive controls | Failures |
| --- | --- | --- | --- | --- | --- | --- |
| Revision 2 corpus, `ac9de00` (`9e7bd5be…`) | 20 | 18 | 10 guard refusals (`Deoptimized`), 2 admission refusals (`no eligible…`), 2 completeness refusals | 2 (`B1-OWNER`, `EPERM`) | 4 reused with equal observation | 0 |
| Revision 2 corpus, Revision 3 (`c0726744…`) | 20 | 18 | identical counts and reasons | 2 | 4 | 0 |
| Revision 3 differentials, `ac9de00` | 4 | 0 (by construction) | 4 negative, 0 reproduced | 0 | 0 | 0 |
| Revision 3 differentials, Revision 3 | 4 | 4 | — | 0 | — | 0 |
| `minimal_repro.py` (original 14), Revision 3 | 14 | 14 | — | 0 | — | 0 |
| `umask_return_repro.py` (6), Revision 3 | 6 | 6 | — | 0 | — | 0 |

The supported-incorrect-hit count for Revision 3 is **zero** on the entire corpus: no trial in which
the corrected binary served a record whose native twin differed in mode, content, stdout or exit
status. Planted refusal detection is 14/14 refusals per binary for the same corpus, and the four
positive controls are still real hits. No guard or restoration invariant was weakened to obtain a
positive; the two Revision 3 differentials are recorded as negatives on `ac9de00` and are not
presented as reproductions.

### 9.8 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 378 passed, 0 failed, 1 ignored; `linux_integration` 93, cache 51, effects 50, guards 67, core 33, trace 28, sandbox 8, and the remaining integration binaries |
| `revision2_repro.py --expect sound` (Revision 3) | 18 sound, 2 skipped, 0 failures |
| `revision3_repro.py --expect sound` (Revision 3) | 4/4 sound |
| `revision3_repro.py --expect divergence` (`ac9de00`) | 4 negatives, 0 reproduced, 0 failures |
| `minimal_repro.py --expect sound` | 14/14 |
| `umask_return_repro.py --expect sound` | 6/6 |

Strict Clippy surfaced two Revision 3 lints (a hand-written `Default` that `#[derive]` now provides,
and a field assignment outside a struct initializer) and one Revision 2 assertion that the new
set-valued operation class made too strict; all are fixed at the source, with no `#[allow]` added.

### 9.9 Performance inventory reconciled

The earlier inventory mixed revisions: the committed sessions in `raw/revision2/` compare the
original base (`c84ba73` is Revision 1, not the base) — the reviewed Revision 2 evidence reported
them as "old → new" without naming which revision each role was. `perf_reconcile.py` now reads every
committed session, normalizes each session's declared roles (including the swapped ones), and reports
the three pairs separately; the output is `raw/revision3/perf-reconciliation.json` with its
provenance in `raw/revision3/perf.provenance.json`.

| Pair | Sessions | filter hit median | output hit median | Sign consistent | Hits retained |
| --- | --- | --- | --- | --- | --- |
| original base `2dd1272` → Revision 1 `c84ba73` | 3 | 4.143 → 4.599 ms (+0.430, range +0.100…+0.639) | 6.949 → 7.726 ms (+0.634, range +0.623…+0.777) | yes | 20/20 both |
| Revision 1 `c84ba73` → Revision 2 `ac9de00` | 7 | 3.939 → 3.951 ms (+0.059, range −0.482…+0.552) | 7.322 → 8.319 ms (+0.582, range −1.730…+1.526) | **no** | 20/20 both |
| Revision 2 `ac9de00` → Revision 3 | 2 | 4.309 → 4.220 ms (−0.090, range −0.483…+0.303) | 7.614 → 7.728 ms (+0.114, range −0.258…+0.486) | no | 20/20 both |

The Revision 1 hit-path cost is the only one that reproduces with a consistent sign across sessions
(+0.43 ms filter, +0.63 ms output, three sessions). The Revision 2 and Revision 3 deltas change sign
between sessions and their ranges straddle zero, so on this host neither revision's hit-path cost is
distinguishable from session-to-session noise at 20 trials; the earlier Revision 2 "+3.8% output"
figure is inside that spread and should not be read as a stable cost. Cold-path deltas are likewise
inconsistent in sign for the two later pairs. Every session hit 20/20 on both binaries, so no
performance measurement involved a lost hit. No optimisation was attempted, and no measurement was
used to justify any admission rule.

### 9.10 Remaining limitations

- Sticky-directory foreign-owner construction and bind/id-mapped mounts need privileges this host
  does not have (euid is unprivileged). They are skipped in the differential corpus and reflected by
  the new refusal logic and its unit tests; the review accepts these skips.
- Neither Revision 3 differential produces an observable divergence on `ac9de00`; the corrections
  are demonstrated at admission and guard level, not as prevented wrong outputs. No further
  divergence is claimed.
- The `R3-B1-SPECIAL` case is only observable through `cold_eligible`, because the fixture program's
  own final `chmod` restores the special bit on both binaries.
- Inode recycling is covered at unit level only; no privileged or timing-dependent kernel behaviour
  is exercised.
- Overlayfs, FUSE and network filesystems still refuse output reuse, ACL digesting and inode-flag
  modelling remain deferred, and thread-creating commands remain ineligible (unchanged from
  Revision 2).
- The performance figures remain a 20-trial sample on one host; they establish consistency of sign,
  not a confidence interval.

## 10. Revision 4 (review of `0e4281b`: B2, B4, B5, B7 prepublication, B7 final metadata state, B8)

Reviewed binary: `0e4281bdeab21e4adab2d50c9417a4856d0d595e`, release build
`sha256 c0726744dbc2b22e89453d2cff3137c435529d6f155e6d4341df86d0e189dc32` (stored as
`target/campaign/r4/tracejit-0e4281b`, outside the tree). Corrected binary: `sha256
28a73e2a1144f68596504e1ce79232cba3e56aa7c259edc722ca88dc5b4005d8`. Every differential below runs the
reviewed binary first with `--expect divergence` (a defect must reproduce, negatives preserved) and
then the corrected binary with `--expect sound`, always against a fresh native oracle built from the
same mutated pre-state. Raw records: `research/p0/campaign/raw/revision4/`.

### 10.1 B2 — an ordinary effect now names exactly one operation class

`FileWrite` carried `operation: CreateOrModify` and no semantic, so `required_operation` /
`preferred_operation` returned a *set* of classes for one anchor: an observation naming any one of
them was accepted, and an anchor that admitted several classes could never contradict the record.
The effect now carries `semantic: FileWriteSemantic { Create, ExistingWrite, Metadata, Unrecorded }`,
captured at every write-effect site from the syscall and its entry probe (open with `O_CREAT` →
`Create`, an existing-file open or a `write(2)` continuation → `ExistingWrite`, `chmod`/`chown` →
`Metadata`), and `OperationClasses::single` exists for the exactly-one-class comparisons. Core
requires, per anchor, observed class == effect class == exactly one class; an `Unrecorded` anchor and
an anchor that still admits several classes are refusals, and a captured `Create` admits only
`LifetimeClass::Created`.

Reproduction is unit-level only: reaching the disagreement needs a stored record whose effect stream
and permission observations disagree, which the CLI never emits. `SKIPPED["R4-B2-SEMANTIC"]` records
that construction attempt; the regression ids are
`permission::tests::a_captured_semantic_narrows_every_anchor_to_one_class`,
`permission::tests::an_unrecorded_semantic_leaves_an_indistinguishable_anchor`,
`permission::tests::a_captured_creation_admits_only_a_created_lifetime`,
`permission_admission_tests::an_unrecorded_semantic_is_refused_as_indistinguishable` and
`permission_admission_tests::an_operation_that_contradicts_the_captured_semantic_is_refused`.

The strict rule surfaced one real capture bug rather than a test that had to be relaxed: a
metadata-*preserving* change (`utimensat`, `ftruncate`, descriptor flags) recorded an `ExistingWrite`
observation while the ordinary effect claimed `Metadata`, so
`metadata_preserving_program_reuses_and_replays_mode_and_times` failed at sequence 43 with
“recorded as OperationClasses(2) but the ordinary effect establishes Metadata”. The semantic is now
derived from the captured `MetadataChange` (Preserve → `ExistingWrite`, Chmod/ChownGid → `Metadata`);
the check was not weakened.

### 10.2 B4 — the id-mapped predicate comes from statmount, not from mountinfo

`FilesystemIdentity.id_mapped: bool` was captured from the optional `mountinfo` `idmapped` token —
the same unverified token the review objected to. It is replaced by
`MountIdMapping { Unverified (default), Absent, Present }`. Capture takes the *unique* mount id from
`statx(STATX_MNT_ID_UNIQUE)` and asks `statmount` (`SYS_statmount = 457`) for
`STATMOUNT_MNT_UIDMAP | GIDMAP | MNT_BASIC | SB_BASIC | SUPPORTED_MASK`: `Absent` requires the kernel
to report the supported-mask bits and neither the uid-mapping nor the gid-mapping bit; anything
unknown, short or unsupported is `Unverified`, and reuse refuses every identity that is not `Absent`.
The `mountinfo` `idmapped` token is removed from `supported_optional_field`, so the old
approximation no longer feeds the decision.

Host probe (kernel `7.0.0-38-generic`, unprivileged): `statmount` works without privilege, but
`fdinfo`'s `mnt_id` is the *old* id and `statmount` answers `EINVAL` for it — the unique id must come
from `statx`; a non-id-mapped mount reports `mask = 0x3` (no uidmap/gidmap bits); requesting the map
masks with a buffer that only holds the fixed part reports `EOVERFLOW`. Construction of a real
id-mapped mount is a recorded negative: it needs an idmap user namespace different from the
filesystem's, nested user namespaces are `EPERM` here, and creating a tmpfs in a user namespace and
then `mount_setattr`/`open_tree_attr` with an idmap answers `EINVAL`. `SKIPPED["R4-B4-IDMAP"]` records
this; refusal is pinned by `permission::tests::a_mount_without_a_verified_absence_of_an_id_mapping_is_refused`
(simulated `Present` and `Unverified`) and by the live-mount predicate test.

### 10.3 B5 — retired inode numbers are refused throughout the lifetime table

`retire()` now purges both the path association and the inode association, `existing()` checks the
retired set *before* returning the cached association, `created()` returns `Option` and refuses a
retired number, and `inode_lifetime()` refuses a retired number. Both `created()` call sites push a
permission refusal, so the record is `Unknown` rather than silently inconsistent.

Reproduced end to end. `R4-B5-RETIRED-CREATE` runs a command that unlinks its destination and
recreates it (the compiler pattern; `research/p0/campaign/revision4_driver.c`). On `0e4281b` the cold
record is `Guarded`, `eligible_for_reuse: true`, and the second run reuses it; on Revision 4 the cold
record is `Unknown` / `Ineligible` with
`inode 64800:532320 was recycled after this execution removed it: …/out.txt`, and the delivered
observation still equals the oracle. Four trials (two per binary), 2 reproduced / 2 sound, 0 failures.
The refusal's reason list also carries the completeness diagnostic (the refused creation leaves one
of two ordinary-write anchors without an observation); the classification is `Unknown` either way.

This is a behaviour change with a cost, and it is the design's: `R-INODE-RECYCLE` and obligation O36
require an identity that a later creation reports after the execution removed it to be refused as
ambiguous rather than merged. The consequence is that a delete-then-recreate command is no longer
recordable on a filesystem that recycles the number — the pattern the earlier
`superseded_delete_does_not_pin_the_next_run_to_the_old_bytes` test exercised. That test is replaced
by `a_delete_then_recreate_that_recycles_the_inode_number_is_refused`, which asserts the implication
(if the record names the recycled identity then it must be `Unknown` and ineligible), that the
refusal is per execution, and that every run still leaves exactly the bytes a native run leaves. The
deterministic table rule is pinned by
`lifetime_table_tests::a_retired_inode_is_refused_on_already_associated_and_created_paths`. The four
corpus positive controls still reuse, so the corpus did not lose a hit to this rule.

### 10.4 B7 — prepublication revalidation is inside the transaction, before the replacement

The comment said “Prepublication” over a check that ran after `apply_output()`. The new
`verify_destination_before_publication(output, backup)` runs inside the apply loop — after the backup
links and the durable intent, after the per-output pause, and before `apply_output` — and checks the
destination against the *plan*: a creation artifact must still be absent, an existing-file artifact
must still be the backed-up inode, the transaction's own hard link must be the destination's second
link (`nlink == 2`), `allows_create` must match, and the ACL/capability/inode flags must be
unchanged. A failure releases the unapplied backups and rolls back what was applied. The post-apply
check remains, relabelled as publication verification after the apply; the documented external-writer
race boundary is unchanged — this is the approved transaction-aware checkpoint, not its elimination.

Reproduced end to end, with an observable divergence. `R4-B7-PREPUBLICATION` records a write over an
existing 0644 destination, then starts a real reuse with
`TRACEJIT_TEST_RESTORE_PAUSE_PATH`/`_MARKER`: the restore blocks after the backups and before the
rename. Another writer then replaces the destination with a different inode (mode 0600) and the run
resumes. On `0e4281b` the reuse succeeds (`Reused`), destroys the foreign inode and publishes the
record's 0644 while the native oracle from the same pre-state leaves 0600 — four trials: 2 reproduced
(restored 0644 / fresh 0600, `foreign_inode_survived: false`). On Revision 4 the restore refuses
inside the transaction: the foreign inode survives, the re-executed command truncates it in place,
and the delivered mode equals the oracle (0600) — 2 sound, 0 failures. Unit-level regression id:
`tests::a_destination_replaced_after_the_backup_is_refused_before_publication` (absence, identity,
`nlink`, `allows_create`, and the rollback-link cases).

### 10.5 B7 — the artifact is compared with the observed post-operation metadata state

`MetadataOutcome` established *whether* an operation succeeded, and `artifact_correspondence` only
checked `outcome.succeeded()`, so a successful request whose result differs from the request (the
review's cleared special bit) was indistinguishable from one that applied as asked.
`PermissionExpectation::Metadata` now carries `observed: PathState` (serde default `Other` for older
records), captured by probing the path *after* the syscall in `record_metadata_permission`; core
requires a captured success, a recorded observed state, and
`observed.same_permissions(artifact_final_state)`. A request, a success marker or an absent
observation is not accepted in place of the observed state.

The review's construction (a successful `chmod` whose set-GID bit is cleared) needs the file's group
to become one the process is not a member of, which needs `CAP_CHOWN` here; `SKIPPED["R4-B7-METADATA-STATE"]`
records that attempt. Regression id:
`permission_admission_tests::a_metadata_artifact_must_match_the_observed_post_operation_state`.

### 10.6 B8 — the Revision 2/3/4 differential corpora, re-run on both binaries

| Phase | Command | Reviewed `0e4281b` | Revision 4 |
| --- | --- | --- | --- |
| Revision 2 corpus | `revision2_repro.py --expect sound` | 18 sound, 2 skipped, 0 failures | 18 sound, 2 skipped, 0 failures |
| Revision 3 differentials | `revision3_repro.py --expect sound` | 4/4 sound | 4/4 sound |
| Revision 4 counterexamples | `revision4_repro.py --expect divergence` | 4/4 reproduced (B5 eligibility, B7 prepublication) | — |
| Revision 4 corrective | `revision4_repro.py --expect sound` | — | 4/4 sound, 0 failures |

Raw: `raw/revision4/corpus-0e4281b.json`, `corpus-r4.json`, `revision3-sound-0e4281b.json`,
`revision3-sound-r4.json`, `divergence-0e4281b.json`, `sound-r4.json`. Each file carries the binary
sha256, git head, driver source/binary hashes, compiler, kernel, python and `TMPDIR` filesystem.

This table is the three differential corpora, **not** the protocol's acceptance campaign. The
original PR #78 evidence is the 111-record amended campaign (`matrix_v2.json`) plus its 14 minimal
trials and 6 umask trials; Revision 4 did not re-execute those, and passing the corpora above does
not establish that they pass against the modified implementation. They are run on the final binary
in §11.3, which supersedes this table for acceptance purposes.

### 10.7 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 387 passed, 0 failed, 1 ignored |
| `linux_integration` | 93 passed |
| `tracejit-cache` / `tracejit-core` / `tracejit-effects` / `tracejit-guards` / `tracejit-trace` | 52 / 36 / 53 (1 ignored) / 68 / 29 |

Strict Clippy found one unused import in the new cache test, fixed at the source. No `#[allow]` was
added and no guard was relaxed.

### 10.8 Remaining limitations

- The B2 semantic rule and the B7 metadata-state comparison are reachable only through a stored
  record that disagrees with itself, so they are reproduced at unit level; the CLI cannot emit such a
  record, and forging one would test the fixture rather than the implementation.
- A real id-mapped mount and a cleared-set-GID metadata outcome cannot be constructed unprivileged on
  this host (nested user namespaces `EPERM`; `mount_setattr` idmap `EINVAL`; no `CAP_CHOWN`). Both
  are recorded as skips with their refusal predicates tested.
- The B5 rule makes delete-then-recreate commands unrecordable on filesystems that recycle the inode
  number. That is the design's `R-INODE-RECYCLE` refusal, not a defect, and it is the one place where
  Revision 4 removes a previously reusable pattern.
- The prepublication differential exercises one output and one boundary; it shows a refused
  replacement, not atomicity against a writer that acts after the check.

## 11. Revision 5 (review of `1052ef6`: prepublication permission state, creation-state separation,
the PR #78 acceptance campaign)

Reviewed binary: the release build of `1052ef6`, whose `crates/` tree is identical to `e0f2727`
(only evidence and docs differ between the two commits), `sha256
28a73e2a1144f68596504e1ce79232cba3e56aa7c259edc722ca88dc5b4005d8`, stored as
`target/campaign/r4/tracejit-r4` outside the tree. Corrected binary: `143a45a`, release build
`sha256 d7a137cb50eaeab4846b130abf3c3459ec70e146933c8f0d833a49d6da9ea8c4`. Every differential runs
the reviewed binary first with `--expect divergence` and then the corrected binary with
`--expect sound`. Raw records: `research/p0/campaign/raw/revision5/`.

### 11.1 The prepublication checkpoint compares the validated permission state

The checkpoint compared the destination's inode identity and transaction-adjusted link count but
not its permission state. The destination and the private rollback link are one inode, so an
in-place `chmod` (or `chown`) after the plan validated it changes both names at once while leaving
identity, name and link count unchanged: the restore then publishes the record's mode over a state
it never validated, and a rollback would restore the mutated state as if it were the validated
pre-state. `RestoreBackup` now records the mode, UID and GID the plan read at planning time, and
`verify_destination_before_publication` compares the live destination against them after the
identity check and before the link-count check. A mismatch refuses inside the transaction and rolls
back what was applied.

Reproduced end to end. `R5-B7-PREPUBLICATION-PERMISSION` records a write over an existing 0644
destination, then starts a real reuse with `TRACEJIT_TEST_RESTORE_PAUSE_PATH`/`_MARKER`. While the
restore is paused after the backups, another writer changes the destination's mode in place
(same inode, same name, same link count, 0644 → 0600), and the run resumes. On `28a73e2a` the reuse
succeeds (`Reused`), destroys the mutated inode and publishes the record's 0644 while the native
oracle from the same pre-state leaves 0600 — 2/2 reproduced. On Revision 5 the restore refuses
(`Executed`, `cache_decision: Executed`, reason “the destination's permission state changed after
it was validated and backed up …; retracing”), the mutated inode survives, and the retraced
execution leaves 0600, equal to the oracle — 2/2 sound, 0 failures. Records:
`raw/revision5/r5-repro-reviewed.json`, `r5-repro-corrected.json`. Regression ids:
`permission_artifact_tests::an_in_place_permission_change_after_the_backup_is_refused_before_publication`
(mode, UID and GID, with the inode identity and link count held constant) and
`linux_integration::an_in_place_permission_mutation_after_the_backup_is_refused` (the paused-restore
differential; it asserts the refusal reason, the 0600 the retraced execution leaves and that no
backup namespace is left behind, but it does **not** compare inode numbers). Inode survival rests on
the Python differential `R5-B7-PREPUBLICATION-PERMISSION`, which records `mutated_inode_survived` for each
trial; the CLI test alone does not establish it.

### 11.2 Creation and final state are kept apart

The artifact's final metadata was written into the creation observation's `produced` field by
`bind_creation_post_state`, so the record no longer carried what the creating syscall's descriptor
showed, and `artifact_correspondence` compared the artifact with a rewritten copy of itself. The
rewrite is removed. `produced` is now never written; a later final state is carried in a distinct
`CreationTransition { sequence, final_state }`, which capture fills only when the effect stream
contains a chain of succeeded `Metadata` observations that starts at `produced` and reaches the
artifact's state, walked in execution order. Anything else makes the record `Unknown`
(“the created output … carries metadata that its descriptor-observed creation state and the recorded
transitions do not establish; retracing”). The creation guard admits the live destination when it
matches the external pre-state, the creation's own `produced` state, or a recorded transition's
final state — the third only when the transition exists. `artifact_correspondence` re-walks the
chain from the manifest entries and rejects a payload the recorded operations do not reach, even
when the artifact agrees with that payload.

Regression id:
`permission_admission_tests::a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition`,
which asserts three things: an artifact publishing 0600 from a 0644 creation with no recorded
operation is refused and `produced` stays 0644; the same artifact is admitted once the `chmod` is
recorded, with `produced` still 0644 and the transition carrying `[4]` and the observed 0600; and a
transition payload claiming a state the chain does not reach is refused even when the artifact
matches the payload. Reaching the old behaviour through an honest CLI record is argued, not shown: the
rewrite only fired when `produced` and the artifact differed, and in that case a metadata operation
that changed the state is recorded, so on the capture paths this code constructs the rewrite
coincided with a real transition. That is a reading of the capture code, not an impossibility
result; the reachability claim is stronger than the evidence, and no experiment establishes it in
general. What the evidence does establish is the unit-level treatment: an admitted record cannot
publish a state that no recorded chain reaches. The construction attempt is declared in
`SKIPPED["R5-B7-CREATION-TRANSITION"]`, and the harness executes no trial for it — the entry is a
documented skip with no executed result entry (`counts.skipped: 0` in both committed records), not a
trial that ran and was counted. The positive
end-to-end path is unchanged: `metadata_preserving_program_reuses_and_replays_mode_and_times` still
reuses (now through the recorded transition), and the campaign's create-then-chmod records still
hit.

### 11.3 The PR #78 acceptance campaign on the final binary

The original acceptance evidence is the amended 111-record campaign (`matrix_v2.json`, 109 distinct
specifications), the 14 minimal trials and the 6 umask trials. All three were executed on
`143a45a` / `d7a137cb`, with the evidence directory outside the repository and copied in
afterwards. The campaign record carries `worktree_clean: true` and the three corpora records carry
`git_status_clean: true`. That statement does **not** extend to every differential run in this
round: `r5-repro-reviewed.json` and `r5-repro-corrected.json` both report `git_status_clean: false`,
and `minimal.json` and `umask.json` carry no clean-tree field at all. Their binary, driver and
kernel hashes are recorded, but a claim that all differential runs used a clean tree is not
supported by these records.

**Measurement boundary.** Every figure in this section, and every campaign figure elsewhere in this
document, describes the binary `d7a137cb` built from `143a45a`. That is an **earlier binary**, not
the head of PR #79 discussed in §13, not the head of this round. None of those figures is a
measurement of this head, and no claim in §13 depends on them. The only measurements of this head
are the targeted runs in §13.8.

| Phase | Command | Result |
| --- | --- | --- |
| Acceptance campaign | `run_campaign.py --matrix matrix_v2.json --out-dir …` | exit 0: 111 records, 108 fully verified, 3 partial (`META-01`, `META-10`, `NEG-05`) |
| Minimal trials | `minimal_repro.py --expect sound` | 14/14 sound, 0 failures |
| Umask trials | `umask_return_repro.py --expect sound` | 6/6 sound, 0 failures |
| Control accounting | `recompute_r5.py` | summary matches recomputation |
| Earlier differential corpora | `revision2_repro.py`, `revision3_repro.py`, `revision4_repro.py` `--expect sound` | 18 sound / 2 skipped, 4/4 sound, 4/4 sound; 0 failures |

The three earlier differential corpora are re-run on the same binary so no earlier trial is
claimed only on an older implementation; every one is sound with 0 failures
(`raw/revision5/revision2_repro-sound.json`, `revision3_repro-sound.json`,
`revision4_repro-sound.json`). The two R2 skips remain the privileged constructions (`EPERM`).

Campaign outcomes (111 records, 108 verified): **31 hits** — 26 native core-matching, 1 controlled
hit with unverified contract equivalence (`CONTRACT-01`), 4 planted-control false hits that the
harness detects and labels (`HIDDEN-01…04`, `false_hit_boundary`); **0 unsupported false hits**;
**63 deoptimized** (60 in the verified population), **12 identity misses**, **5 refusals**
(`ORDER-05`, `RESTORE-05/06/08`, `PROC-02`). Timestamp accounting over the 31 hits: 15
measurement-induced input atime, 12 documented output-timestamp boundary, 4 diverged (the planted
controls), 0 unexplained. Prediction deviations: 33 records at one or more stages (25 decision, 20
warm, 0 observation); every decision-stage deviation is conservative — deoptimised, refused or an
identity miss, never a hit — and the list contains the seven umask counterexamples and `RESTORE-06`
by construction.

Control accounting, recomputed from the committed records by `recompute_r5.py` with the verified and
partial populations kept apart (`raw/revision5/control-accounting.json`):

| Population | Cases | Control | Count |
| --- | --- | --- | --- |
| Verified | 108 | forced-invalidation cases | 54 |
| Verified | 108 | demonstrated invalidations | 43 |
| Verified | 108 | non-reuse without a warm hit | 11 |
| Verified | 108 | reuse after a warm hit | 0 |
| Verified | 108 | positive-hit controls | 41 |
| Verified | 108 | native core-matching verified positives | 26 |
| Verified | 108 | controlled positives with unverified equivalence | 1 |
| Verified | 108 | failed positives | 14 |
| Verified | 108 | planted mismatches detected | 4 of 4 |
| Verified | 108 | identity-isolation demonstrations | 2 of 2 |
| Partial | 3 | demonstrated invalidations | 3 |
| Both | 111 | observed warm-hit → non-hit transitions | 46 |

`controls_satisfied` 75, `controls_unsatisfied` 26. The observed 46 transitions are not the
verified-control count; 43 of them are in the verified population and 3 in the partial one.

Against the committed pre-correction records (`raw/run-d`, original base `8718b9a`): the seven
supported false hits (`FD-06`, `PROC-01/03/04/08`, `RESTORE-02/03`) are gone — all seven now
deoptimise conservatively with observation equality; `PROC-02` moved from deoptimised to refused;
`RENAME-09`, `RESTORE-11`, `RESTORE-12` moved from miss/refused to deoptimised (still
conservative); `RESTORE-04` moved from deoptimised to an identity miss. One positive control changed
hands: `RESTORE-06` (`delete_then_create`) was a verified positive hit and is now a refusal, because
Revision 4's `R-INODE-RECYCLE` rule refuses a creation that reports the identity the same execution
retired. An attribution run of that single case on `28a73e2a` reproduces the same refusal
(`raw/revision5/attribution/`), so the change belongs to Revision 4, not Revision 5; it is the
documented cost of the retired-inode rule. `CONTRACT-01` is counted as a controlled positive with
unverified equivalence rather than a native verified positive, per the R3 accounting convention
(the decision itself is unchanged: a hit with matching observations).

`R5-B7-PREPUBLICATION-PERMISSION` is executed on both binaries: 2/2 reproduced on `28a73e2a`, 2/2
sound on `d7a137cb`. The 14 minimal trials are **not** a paired run in this round: `minimal.json`
records one binary (`d7a137cb`) and one set of 14 results, and no separately verified reviewed-binary
minimal run exists, so neither a reviewed-binary minimal count nor "both binaries" is claimed for
them. The six umask trials are sound on the corrected binary, including `R-UMASK-BITS-07111`, whose
two trials are sound hits (equal stdout and identical 0666 on both sides) rather than refusals.

### 11.4 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 390 passed, 0 failed, 1 ignored |
| `linux_integration` | 94 passed |
| `tracejit-cache` / `tracejit-core` / `tracejit-effects` / `tracejit-guards` / `tracejit-trace` | 53 / 37 / 53 (1 ignored) / 68 / 29 |

Strict Clippy caught two `clone_on_copy` calls in the new transition code, fixed at the source by
dereferencing (`PathState` is `Copy`). No `#[allow]` was added and no guard was relaxed.

### 11.5 Remaining limitations

- The creation/final separation is not demonstrated end to end. Reaching it through an honest CLI
  record is argued to be impossible, because the rewrite only fired when `produced` and the artifact
  differed and the mutation is recorded in that case; §11.2 states that this argument is stronger
  than the evidence. The treatment is therefore unit-level, and the attempt is declared as a skip
  rather than claimed as unreachable.
- The in-place permission differential exercises one output, one mode change and one boundary. It
  shows a refused replacement, not atomicity against a writer that acts after the checkpoint. UID and
  GID are compared by the same code path and pinned by the unit regression with a foreign owner and
  group; changing ownership of a live file unprivileged is not possible on this host.
- The retired-inode rule still makes `delete_then_create` unrecordable when ext4 recycles the number,
  and `RESTORE-06` is the campaign case that now shows it. That is the design's accepted cost.
- Three records (`META-01`, `META-10`, `NEG-05`) remain partial reconstructions and are excluded from
  the verified population; their observed invalidations are reported separately.

## 12. Revision 5, review of `975ba6b` (three findings, no measurement re-run)

The review of `975ba6b` accepted the experimental evidence, the prepublication permission-state
checkpoint and the permission-soundness fix, and required three bounded repairs. Nothing in this
round re-runs a campaign, regenerates an artifact or changes a reported number: the campaign,
corpora, counterexample and verification counts above stand as recorded for `975ba6b`. The round
adds admission checks, refusal paths and unit tests.

PR #80 was merged as `b3bbe9d` while this round ran. The PR #79 branch merged that commit; every
`research/tj-r001/` artifact is byte-identical to the merged commit (`git diff b3bbe9d -- research/tj-r001`
is empty), and the production crates are the reviewed #79 files plus the three repairs below.

### 12.1 R5-B1 — strict transition chronology

A `CreationTransition` names recorded metadata occurrences. The review's record named `[5, 4]`,
which reverses the execution order the trace recorded, and the local verifier accepted it because it
looked each sequence up independently. `creation_transition_is_established` now requires every named
occurrence to be strictly greater than the creation sequence **and** strictly greater than the
occurrence before it in the chain, before it reconstructs anything. `establish_creation_transitions`
also emits the chain in recorded order and refuses a duplicated sequence.

### 12.2 R5-B2 — independent metadata-history reconstruction

The construction path used to skip metadata occurrences whose input state did not match its current
state, stop at the first state equal to the artifact, and omit the transition entirely when the
creation's own state already equalled the artifact; admission then checked only the occurrences the
record had selected. That is a record choosing its own evidence.

Two functions replace it:

- `relevant_metadata_history` rebuilds the ordered metadata history of the anchored lifetime from
the obligation records **alone** — pathname, lifetime and sequence — never from the transition
payload. A failed metadata operation, an occurrence at or before the creation, a duplicate
sequence, an occurrence of another lifetime, and a creation or rename of the pathname inside the
lifetime are all refused. A lifetime or pathname transition the model does not support is a
conservative refusal, not a skipped record.
- `walk_metadata_history` walks that history from the creation's descriptor-observed state. A step
whose input state is not the preceding output state is an unexplained discontinuity and is refused;
the terminal state must be the state the artifact publishes. The construction path walks the whole
history the same way, and the four branches that skipped, short-circuited or omitted it are gone.

Admission additionally refuses an artifact whose state equals the creation state while its lifetime
records a later metadata mutation: the record would be omitting a transition, not lacking one. The
identity of the checked history comes from the manifest, and the payload is only compared with it.

> **Correction (round 6).** The paragraph above overstated what `975ba6b` implemented, and the review
> of `962d51a` said so. The code refused a creation or rename at the pathname only when it also
> changed the lifetime (`entry.id.lifetime != Some(lifetime) && entry.id.effect_sequence >
> creation_sequence`), so a same-lifetime rename, a same-lifetime re-creation and a deletion were not
> refused, and an occurrence of the anchored lifetime at another pathname was discarded by the
> pathname filter. §13.2 states the rule that is implemented now.

Nine malformed-record unit tests in `crates/tracejit-core/src/lib.rs` (`permission_admission_tests`)
fix the outcomes:

| Case | Test | Outcome |
| --- | --- | --- |
| Valid ordered metadata chain | `a_valid_ordered_metadata_chain_is_accepted` | accepted |
| Reversed chain | `a_reversed_metadata_chain_is_rejected` | refused (chronology) |
| Duplicate occurrence | `a_duplicated_metadata_occurrence_is_rejected` | refused |
| Occurrence preceding the creation | `a_metadata_occurrence_before_the_creation_is_rejected` | refused |
| Omitted later metadata mutation | `an_omitted_later_metadata_mutation_is_rejected` | refused |
| Unexplained intermediate state | `an_unexplained_intermediate_state_is_rejected` | refused |
| Artifact matches creation, contradicts later metadata | `an_artifact_that_ignores_a_later_metadata_mutation_is_rejected` | refused |
| Wrong lifetime or pathname | `a_wrong_lifetime_or_pathname_is_rejected` | refused |
| Failed metadata operation | `a_failed_metadata_operation_is_rejected` | refused |

These are unit tests on malformed records. The structures they exercise are not constructible through
the CLI, so no end-to-end experiment is manufactured for them; the existing
`a_creation_and_its_final_state_must_be_connected_by_a_recorded_transition` still covers the
original circularity defect and still passes.

### 12.3 R5-B3 — descriptor-target identity for descriptor metadata mutations

`fchmod`, `fchown`, `ftruncate` and `utimensat(fd, NULL, ...)` act on a descriptor, but the trace
resolved the descriptor through the pathname it was opened with (`resolution_for_fd`) and read the
recorded target state from that pathname. After the name is unlinked and recreated, the descriptor
and the pathname name different inodes — with different inode numbers, so the retired-inode rule
does not cover the case — and the recorded metadata would describe the replacement while the kernel
changed the original.

The four handlers now resolve through `descriptor_metadata_path`, which compares the inode
`/proc/<pid>/fd/<fd>` names with the inode the stored pathname names and refuses an unlinked
descriptor (`st_nlink == 0`), an unresolvable one, or a mismatch. The refusal marks the syscall
`Unknown`, which the existing pipeline already turns into a conservative deoptimisation; nothing is
attributed through the path. This is a refusal-only check, not a descriptor-state model.
`a_descriptor_metadata_target_must_still_be_named_by_its_path` pins the accept case and both refusal
cases (replaced name, orphaned descriptor). The path-based `chmod`/`chown` handlers and the existing
`descriptor_metadata` checks are unchanged.

Unlink precedence was inspected and left as it is, as instructed: a failed deletion is an unknown
effect (`tracejit-trace/src/linux.rs`), restoration requires a regular-file target
(`tracejit-guards/src/permission.rs`), and PR #79 refuses failed filesystem effects.

### 12.4 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | clean |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | clean, exit 0 |
| `cargo test --workspace -- --skip signal_termination_is_numeric_and_never_zero` (`TMPDIR` on the ext4 workspace volume) | 399 passed, 0 failed, 1 ignored |
| `phase13_signal_semantics::signal_termination_is_numeric_and_never_zero` alone | 1 passed |
| `linux_integration` (inside the workspace run) | 94 passed |
| `minimal_repro.py --expect sound --trials 2` | 14/14 sound |
| `umask_return_repro.py --expect sound --trials 2` | 6/6 sound |
| `revision2_repro.py --expect sound` (Revision 2 corpus) | 18 sound, 2 skipped, 0 failed |
| `revision3_repro.py --expect sound` | 4/4 sound |
| `revision4_repro.py --expect sound` | 4/4 sound |
| `revision5_repro.py --expect sound` (prepublication differential) | 2/2 sound |

The regression runs used the release build of this tree, sha256
`0a104addc2621b54f5869ae04dfdc6572069dee04f090a588649a2d5d97c3e1a`, and wrote their records to
`/tmp`; the committed campaign records under `research/p0/campaign/raw/` were not overwritten. The
corpus totals are unchanged at 26 sound / 2 skipped / 0 failed.

`/tmp` is overlayfs on this host, so the documented `TMPDIR=<ext4 volume>` is required: without it the
filesystem-type allowlist refuses every output and 39 integration tests fail for that reason alone.
`signal_termination_is_numeric_and_never_zero` hung in full-suite runs on this host. The untouched
reviewed head `975ba6b`, built separately from the same source, hung at the same test in the same way,
and the test passes on both trees when it runs alone, so the hang is a pre-existing environment
property and not an effect of this round. No tracer code was changed for it.

### 12.5 What this round does not claim

- No committed acceptance campaign, corpus or differential was re-run. The recorded counts belong to
  `975ba6b` and are unchanged. The targeted regression suites listed in §12.4 *were* run locally
  against this tree; they are not the campaign, and their records were written to `/tmp` instead of
  over the committed evidence. (§13.5 commits the round-6 records.)
- No corrected-binary testing against PR #80 is authorised or attempted; the descriptor finding is a
  static one plus the unit regression.
- PR #79 stays unmerged and unapproved by its author. No rebase, no force-push, no new PR.

## 13. Revision 6, review of `962d51a` (four findings, CI reconciliation, no measurement re-run)

The review of `962d51a` (tree `9fdc5ad`, target `main` at `b3bbe9d`) accepted the experimental
acceptance within its recorded scope and the prepublication permission-state correction, and
confirmed the merge state: `975ba6b` and `b3bbe9d` are both ancestors of `962d51a`, no production
crate differs between `2dd1272` and `b3bbe9d`, `research/tj-r001/` is unchanged against merged main,
and the `PROJECT_STATE.md` reconciliation stands. It withheld approval on four findings. This round
re-runs no campaign and changes no reported count; it tightens admission, repairs CI compatibility
and corrects the wording of §12.

### 13.1 R6-B1 — every guard-consumed creation transition is validated

The transition verifier ran only inside `artifact_correspondence`, so it was reached only when an
output artifact anchored a `Creation` expectation. The creation guard, however, uses
`transition.final_state` as an additional admissible destination class; artifact construction picks
the *last* permission observation for a pathname, so a later metadata observation can become the
artifact's origin and the creation transition is never re-walked. The review's record — creation at
sequence 3, metadata `0644 -> 0600` at 4, metadata `0600 -> 0640` at 5, creation transition `[5, 4]`,
artifact anchored to occurrence 5 — was admitted by matching effect, manifest and guard payloads
alone.

`admit_permission_manifest` now calls `guard_creation_transitions_are_established` before any artifact
anchoring. It walks `compile_permission_guards(manifest)` — exactly the guard payloads enforcement
consumes — and re-establishes every `Creation` transition it finds against the history rebuilt from
the manifest. The checking logic stays in one place: the payload is compared with the reconstructed
history, so a record still cannot choose its own evidence. This is a static admission-path repair.
No executed production false hit is claimed or observed.

### 13.2 R6-B2 — the reconstructed history refuses unsupported transitions

`relevant_metadata_history` now scans every file occurrence after the creation, not only entries at
the anchored pathname. An entry that carries the anchored lifetime at another pathname is a pathname
transition; an entry at the pathname that carries another lifetime is a lifetime transition; a
same-lifetime `Create`, `RenameSource`, `RenameDestination` or `Delete` ends or moves the inode. All of
them are refused under the restricted model instead of being skipped or silently falling through the
wildcard match. An occurrence recorded twice in the manifest is refused even when the transition
payload names it once. A metadata occurrence with no inspected state (`Other`) is refused like a
failed one. Non-occurrence obligations, such as the output's `FilesystemContext`, name a pathname
without touching its inode and are ignored.

`establish_creation_transitions` now builds the same reconstruction from the trace's observations and
calls the same two functions, so construction and admission share one set of semantics. The old
construction filter — skip a failed or uninspectable observation — is gone: it is a refusal now.

Eight further malformed-record tests, added in `permission_admission_tests`. The first two call
`admit_permission_manifest` itself, because the defect was whether the helper is reached:

| Case | Test | Outcome |
| --- | --- | --- |
| Reversed transition, artifact anchored to a later metadata occurrence | `a_reversed_transition_is_refused_when_the_artifact_anchors_a_later_occurrence` | refused at admission (chronology) |
| Fabricated transition final state, non-creation artifact origin | `a_fabricated_transition_state_is_refused_without_a_creation_artifact_anchor` | refused at admission (terminal state) |
| Same-lifetime rename after the creation | `a_same_lifetime_rename_is_refused` | refused (pathname transition) |
| Deletion inside the asserted lifetime | `a_deletion_inside_the_asserted_lifetime_is_refused` | refused (lifetime change) |
| Metadata occurrence at another pathname with the anchored lifetime | `a_metadata_occurrence_on_another_pathname_is_refused` | refused (pathname transition) |
| Duplicate manifest occurrence, not a duplicate payload reference | `a_duplicated_manifest_occurrence_is_refused` | refused |
| Valid chain returning to the creation mode | `a_chain_that_returns_to_the_creation_mode_is_accepted` | accepted at admission |
| Empty transition payload on an otherwise valid record | `an_empty_transition_payload_on_a_valid_record_is_refused` | refused |

The module now runs 31 tests; all pass.

### 13.3 R6-B4 — the `AT_EMPTY_PATH` descriptor form

`utimensat` reached the descriptor identity check only through a null pathname. Linux also supports
`utimensat(fd, "", times, AT_EMPTY_PATH)` since 5.8, and that form was resolved through the stored
pathname, bypassing the check. `utimensat_uses_descriptor` now decides the target form: a null
pathname, or an empty pathname with `AT_EMPTY_PATH`, is a descriptor mutation and takes
`descriptor_metadata_path`; an empty pathname without the flag is refused (it is `ENOENT`); any flag
outside `AT_SYMLINK_NOFOLLOW | AT_EMPTY_PATH` is refused (fail closed). The accepted identity helper is
unchanged.

One limitation is now explicit in the code and here: the identity check is point-in-time, not atomic.
Identity is compared at entry, the pathname is returned, the recorded target state is read at exit,
and the exit comparison is against that captured pathname target, not the original descriptor
identity. A rename in that window is not detected by this check. Closing it needs the descriptor
identity bound to the pending operation and compared at exit, which is the descriptor-state model
this round does not implement. No false hit from that race is demonstrated or claimed.

`utimensat_descriptor_forms_are_recognised_and_unknown_flags_are_refused` pins the flag matrix; the
five `phase3d_tests` pass.

### 13.4 CI status and the classification of each failure

At `962d51a` GitHub reported ten runs: five workflows failed (six runs, because Phase AE ran twice)
and four succeeded. The same five workflows failed at the round-5 anchor `975ba6b`, while `b3bbe9d`
on `main` is green. The failures are therefore properties of PR #79 as a whole, not effects of rounds 5
or 6; each is classified below. Job logs are not readable from this environment (the log endpoint
returns 403), so the classification rests on public check-run annotations and on local reruns of the
same code at `975ba6b` and at this tree, not on the runner's own log text.

| Workflow | Job | Observed | Cause | Class |
| --- | --- | --- | --- | --- |
| Phase 11 matrix | `ubuntu-24.04 / 1.89 / debug` | strict Clippy rejects an `i64 -> i64` cast (`guards/permission.rs:1380`) | `clippy::unnecessary_cast` on the MSRV toolchain | actual defect — fixed (`f_type` is already `i64`) |
| Phase 11 matrix | `ubuntu-24.04 / stable / debug` | the proven-reuse test above | same cause | resolved below, still open |
| Phase 11 matrix | `ubuntu-22.04 / 1.89 / debug`, `ubuntu-22.04 / stable / release` | `permission::tests::the_live_filesystem_identity_is_a_supported_writable_mount` and `permission::tests::a_mount_without_a_verified_absence_of_an_id_mapping_is_refused` panic with `the live mount is resolvable: this kernel does not report mount id mappings`; the 66 other guards tests pass | the two tests assumed a live mount that reports its id mapping; on that kernel the guard refuses the mount, which is the documented contract | test assumption defect — repaired (§13.5), guard untouched |
| CI | `validate` / Tests | 93 passed, 1 failed: `enforced_execution_is_proven_reused_and_invalidated` | the third invocation reports `Executed`/`Proven`, 205 guards passed, `writes: 2`, `output_count: 1`, `decision_reason: executed under policy compiled from the guarded profile`: the guarded record was adopted and the proven record of the previous enforced run was not. The test passes on the build host and fails identically at `975ba6b`. `--verbose` prints no refusal line, so the CLI reports no admission refusal for the skipped candidate | unresolved eligibility/lookup regression in the enforce-to-reuse step on that image (`7.0.0-1018-aws`); guards pass, no incorrect hit; open |
| Clean-checkout workspace reproduction | both `verify` jobs | workspace regression suite | same class | conservative refusal + test assumption |
| Phase 11 matrix | `ubuntu-22.04 / stable / debug` | `phase_k4_restore_fault_harness_passes` fails; the harness reports `classified UNKNOWN` and `permission completeness: output paths {...} but recorded filesystem obligations {}` | that kernel does not report a mount id mapping, so the output identity is unresolved, the record is `UNKNOWN` and no restore is reached. The refusal chain is the documented contract | legitimate conservative refusal + test assumption — the harness now skips (§13.5) |
| Phase AE environment | `probe` / Enforcement lifecycle | two lifecycle assertions; all four runs report `cache_decision: Skipped` and `classification: UNKNOWN` although `landlock_abi: 8` and `proven: true` | the records are not eligible on that runner, so neither arm reaches guarded or enforced reuse; `label_never_exceeds_capability` holds and `enforce_commands_still_succeed` holds. Same class as the proven-reuse failure: reuse not obtained, no incorrect hit | open eligibility question on that runner (`7.0.0-1020-azure`); not a guard failure and not an observed false hit |
| Real-world benchmark v2 | `correctness` / Adversarial suite | `preserved_counterexamples_pass: false` | 9/13 preserved-counterexample cases pass; the same four cases fail identically with the `975ba6b` binary | pre-existing PR #79 eligibility regression, not R6 — open |

The benchmark reported zero incorrect hits; its failure is an eligibility expectation, not an
observed false hit. The mount-ID guard was not weakened and no positive reuse assertion was deleted:
where a host can verify an output filesystem, positive reuse is still asserted.

### 13.5 Repairs that make the gates agree with the contract

- `linux_integration` gains `output_filesystem_is_verifiable()`. It asks the same library code the
  classifier uses whether this host can verify an output's filesystem identity. The 39 tests that
  assert positive output reuse report `RESULT <test> SKIP: this host cannot verify an output
  filesystem identity` and return when it cannot; on a capable host they run unchanged. Measured on
  this tree: `TMPDIR` on the ext4 workspace volume — 94 passed, 0 failed; `TMPDIR=/tmp` (overlayfs,
  unverifiable) — 94 passed, 0 failed, 39 skips. The refusal paths still run on both.
- `benchmarks/phase_af/enforcement_lifecycle.py` gains a copy producer that creates one output and
  writes nothing else to it, and asserts positive guarded reuse of it when the host can verify an
  output filesystem (the documented refusal otherwise). The `gzip -k` arm now records what it
  actually measures: its output's timestamps are a metadata obligation on that output, the guard for
  it runs before the artifact is restored, and the record is conservatively refused. The arm asserts
  correct bytes and that no hit is served. The whole probe passes locally with
  `--assert-capability`.
- `tracejit-guards` `permission::tests` no longer assumes a live mount it cannot have. Both live-mount
  tests resolve the temporary filesystem through the helper `live_mount_identity`, which reports a
  skip when the kernel cannot report a mount id mapping or the filesystem is outside the allowlist,
  and asserts nothing else in that case. The two id-mapping refusal assertions (`Present`,
  `Unverified`) were moved ahead of that gate and now run on every kernel, because
  `validate_filesystem` decides them on the recorded identity before it re-probes the mount. The 22.04
  failures are therefore resolved without weakening the guard: `permission::tests` is 13 passed under
  both a supported and an unsupported temporary filesystem.
- `phase_d_verification.rs` gates its three positive-reuse scenarios (adversarial, concurrency,
  recovery) behind the same capability check and reports `RESULT phase-d-* SKIP` where the host
  cannot verify an output filesystem identity. On an ext4 volume all six tests run unchanged; on an
  unverifiable temporary filesystem the three refusal tests still run and the other three skip.
- `scripts/phase_k4_restore_fault.sh` probes the host before it injects a fault: when the plain
  report says `reuse disabled: output filesystem <...>`, the restore path cannot be reached and both
  scenarios report `RESULT ... SKIP` instead of failing. The Rust test requires exactly one `PASS` or
  `SKIP` marker per scenario. On the ext4 volume the harness still runs all five scenarios and
  passes; on an unverifiable temporary filesystem it reports the two skips.
- The Phase 11 matrix now publishes the bounded test-failure summary that the main CI job already
  published, so a failing leg on an older image is diagnosable from the run page instead of from an
  unreadable log. The proven-reuse test also re-runs once with `--verbose` on a non-hit and includes
  that output in its failure message, because `--json` names the chosen path but not the reason a
  candidate was refused.
- The `975ba6b` baseline used for classification was built from that commit in a separate worktree
  (`/tmp/base975`, target `/tmp/base-target`) and used only to compare outcomes; it is not evidence
  for this tree.

### 13.6 The standard-input identity is content, not the descriptor

The runtime identity used to include `target`, `dev`, `ino`, `mode`, `size` and `mtime` of
`/proc/self/fd/0`. Those fields describe the object that delivered the bytes, not the bytes. On the
`ubuntu-24.04` image they changed between invocations of one job, so the three runs of
`enforced_execution_is_proven_reused_and_invalidated` had three different `execution_id` values, the
third run reported `cache MISS` with no candidate and no refusal line, and a legitimate reuse was
blocked. The identity now depends on the content: a regular file is read through a second open of
the link (the command's offset is untouched) and contributes its length and a BLAKE3 digest. One
source is `Empty` because its **file type** establishes that content: the character device whose
device number is the null device. Nothing else is classified by a byte count. A pipe, FIFO or
socket carries `Unfingerprintable`, whether or not bytes happen to be available right now, and a
run with one refuses reuse with the reason `standard input cannot be fingerprinted for reuse: ...`;
descriptor metadata is never used as a fallback.

The earlier form of this rule asked `FIONREAD` how many bytes were pending and treated zero as
`Empty`. That is unsound: zero pending bytes means only that no writer has delivered bytes *yet*,
and a writer may deliver them after the probe. Such a record would carry the empty stream, and a
later run that reads real bytes could be answered from it — a false hit. The probe is removed, so an
unresolved result cannot be treated as `Empty` and there is no fallback path to descriptor metadata.

Tests:
- `stdin_identity_tests::the_stdin_identity_is_the_content_and_never_the_descriptor`: identical
  bytes in two files share one identity, different bytes differ, a FIFO with no bytes available is
  `Unfingerprintable`, a socket and a directory (probe cannot resolve a content) are
  `Unfingerprintable` rather than matched on metadata, and `/dev/null` is `Empty`.
- `linux_integration::a_standard_input_that_cannot_be_fingerprinted_is_never_reused`: a piped
  standard input carrying bytes is refused with that reason and the bytes match native.
- `linux_integration::a_late_writer_on_standard_input_is_never_adopted`: the writer closes standard
  input 250 ms after the probe, so the pipe holds zero bytes when the identity is computed. Both
  runs refuse reuse, neither prints the recorded `EOF` answer, and both print the `DATA` the command
  actually read. This is the delayed-writer false hit, and it cannot occur.
- `linux_integration::a_dev_null_record_is_never_adopted_by_a_pipe_with_no_bytes_yet`: a record made
  with standard input on `/dev/null` is not adopted by an empty pipe with the same zero bytes; the
  pipe run refuses and names standard input.

Harness input. `benchmarks/phase_w1/audit.py`, `benchmarks/phase_af/enforcement_lifecycle.py`,
`benchmarks/realworld_v2/adversarial.py` and the CI census (`benchmarks/realworld/census.py`) run
workloads that read no standard input, so each arm now opens `/dev/null` for it, native and traced
alike. `scripts/demo.sh` does the same for its traced runs. Their previous standard input was the CI
process's inherited pipe: that has no content identity, the refusal is correct, and the harnesses
read a correct refusal as a failed reuse instead of supplying a defined input. No assertion changed.
With an inherited pipe, `phase_w1/audit.py` reported 8/13 with two cases as failed non-reuse; with
`/dev/null` it reports 13/13 (those two stay `REFUSED`), Phase AE reports `capable=True
assertions_passed=True`, and `adversarial.py` reports `incorrect_hits 0`,
`preserved_counterexamples_pass true`. The census previously reported `reuse_was_not_obtained` for
every workload on the CI image and now exits 0. `scripts/demo.sh` printed `cache SKIP (admission
policy)` with `missing 'cache          MISS' in first run` and now prints all five `RESULT … PASS`
lines with the same assertions.

### 13.7 The credential domain keeps `NoNewPrivs`, read from the supervisor

The permission manifest's credential domain holds the digest, `CapBnd`, the user namespace, the id
maps, the LSM label and `NoNewPrivs`. Capture ran in the tracee and validation runs in the
supervisor. When TraceJIT installs the enforcement policy it sets `NoNewPrivs` before `execve`, so
the captured tracee showed `1` while the validating supervisor showed `0`. That pair is not a
difference between the record and its replay; it is a difference between *the policy TraceJIT
imposes* and *the process that checks it*. Comparing it refused every `PROVEN` record with `replay
credentials changed`: `enforced_execution_is_proven_reused_and_invalidated` and Phase AE
`read_only_enforced_reuse_when_capable` failed on a host where `can_prove()` is true, with
`candidates 3` and two `PROVEN` candidates that the guard refused.

Removing the field from both sides would have cleared the failure and lost the property: whether a
replay inherits a different privilege restriction than the record did. The correction keeps the
field and makes both sides name the same thing — the value the command **inherited**. Capture reads
`NoNewPrivs` from the supervisor (`/proc/self/status`) instead of the tracee, and validation reads
it from the supervisor, which never had the policy applied to itself. `CapBnd` still comes from the
tracee. So an ordinary record stores `0` and matches; a supervisor that itself starts with the bit
set stores `1`, and only an equally restricted replay matches. The exec-time privilege gain that
the field was also expected to catch stays covered by `digest`, which carries `CapInh`/`CapPrm`/
`CapEff`/`CapAmb` of the observed credential.

Test: `linux::tests::the_credential_domain_records_the_inherited_no_new_privs` spawns a child that
sets `NoNewPrivs` in `pre_exec`, exactly as a tracee does under the policy, and asserts that the
recorded domain carries the supervisor's inherited value rather than the child's `1`. On a host
whose supervisor starts with `0` (every CI image) the two differ, so the test distinguishes the
sources; on a host whose supervisor starts with `1` the test still asserts the recorded value is
the supervisor's, and that case is reported by the assertion message.

### 13.8 Verification on this tree

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | clean |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo +1.89.0 clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `tracejit-trace --lib the_credential_domain_records_the_inherited_no_new_privs` | 1 passed, 0 failed |
| `linux_integration -- _never_adopted` | 2 passed, 0 failed |
| `cargo test --workspace -- --test-threads=1 --skip signal_termination_is_numeric_and_never_zero` (`TMPDIR` on ext4) | 413 passed, 0 failed, 1 ignored |
| `linux_integration`, `TMPDIR` on ext4 | 97 passed, 0 failed |
| `linux_integration`, `TMPDIR=/tmp` (unverifiable output filesystem) | 97 passed, 0 failed; the host-dependent cases report `RESULT … SKIP` |
| `tracejit-guards --lib permission::tests`, supported and unsupported temporary filesystem | 13 passed, 0 failed in both |
| `scripts/phase_k4_restore_fault.sh`, supported temporary filesystem | five `RESULT ... PASS` |
| `scripts/phase_k4_restore_fault.sh`, unverifiable temporary filesystem | two `RESULT ... SKIP`, exit 0 |
| `phase_k_crash_recovery`, both temporary filesystems | 1 passed, 0 failed in both |
| `phase_d_verification`, ext4 and unverifiable temporary filesystem | 6 passed, 0 failed in both (three SKIP markers on the latter) |
| `minimal_repro.py --expect sound --trials 2` | 14/14 sound, 0 failed |
| `umask_return_repro.py --expect sound --trials 2` | 6/6 sound, 0 failed |
| `revision2_repro.py --expect sound` | 20 trials, 0 failed |
| `revision3_repro.py --expect sound` | 4/4 sound, 0 failed |
| `revision4_repro.py --expect sound` | 4/4 sound, 0 failed |
| `revision5_repro.py --expect sound` | 2/2 sound, 0 failed |
| `enforcement_lifecycle.py --assert-capability` | `capable=True assertions_passed=True` |
| `phase_w1/audit.py`, `realworld_v2/adversarial.py --trials 2` | 13/13 cases; `incorrect_hits 0`, `preserved_counterexamples_pass true` |

The regression runs used the release build of this tree, sha256
`f87a4cb1e371a4f98796b827c5a7a166ea55371961cb9e428fd5244cc7ff3434`. Their machine-readable records
are committed under `research/p0/campaign/raw/revision6-regression/` so the results can be recomputed;
nothing under the existing campaign raw directories was overwritten. The campaign counts of §11 stay
those of `143a45a`/binary `d7a137cb`, an earlier binary: the 111 records were not measured against
this tree, they are not a measurement of this head, and no figure in §13 derives from them. The
table above and the regression records listed with it are the whole measured basis of this round.

`signal_termination_is_numeric_and_never_zero` still hangs in full-suite runs and still passes alone;
the untouched `975ba6b` hangs the same way. No tracer code was changed for it.

### 13.9 What this round does not claim

- No campaign, corpus or committed differential was re-run; no reported number changed. The
  committed regression records are the targeted suites of §13.6, not a campaign.
- The 111-record campaign result is inherited from the earlier binary `d7a137cb` (`143a45a`). It is
  not evidence about this head and is not presented as such.
- The four preserved-counterexample cases stay refused; this is recorded as an open eligibility
  regression of PR #79, not repaired here because a repair would change the admission contract this
  round was not authorised to change.
- The descriptor identity check is not atomic, and no descriptor-state model is implemented.
- PR #79 stays unmerged and unapproved by its author. No rebase, no force-push, no new PR.

Claim wording that this evidence supports: “PR #79 implements a conservative output-permission reuse
contract for TraceJIT. An earlier binary (`d7a137cb`, from `143a45a`) observed zero unsupported
false hits in the previously accepted 111-record campaign, subject to the documented
reconstruction, observation and timestamp limitations; that campaign was not re-run against the
current head, so it is not a measurement of it. The current revision adds stricter
history checks, content-based standard-input identity and descriptor-target identity refusals.
Independent review identified remaining admission and descriptor-coverage gaps, and merge
approval remains withheld.”

## 14. Revision 7, retrospective review of `975ba6b` (R5-B1 restored; R5-B2 and R5-B3 already closed)

The review of `975ba6b` is retrospective: PR #79 was merged at
`f395a9815d11a30a2edfc4cc9fe134cdbd9a6a92` (merge commit `3fe2d399`), so the review neither accepts
nor rejects what landed afterwards. This round works on a new branch off current `main` (`ed18578`).
It does not rewrite `main`, force-push, merge, re-run a campaign or re-run a corpus.

### 14.1 R5-B1 — the backup plan is bound to the validation boundary

The restore validated every output, staged the contents, synchronized the staged parents and only
then planned the backup, and namespace collision handling re-planned the whole set. Both planning
paths read the live destination themselves, so a `chmod`/`chown` in that window became the new
comparison baseline without any check against the permission authorization that had been granted.
The committed regression changes the destination after the backup exists; the earlier window was
unprotected.

`ValidatedDestination::capture` recorded the presence of each destination and its device, inode,
mode with special bits, UID and GID immediately after the two validation calls. It took that
observation with its own `symlink_metadata` call, so it recorded a post-validation observation, not
necessarily the state that passed validation; §15.1 binds the two. `BackupPlan::plan` and
`resequence` take that capture instead of sampling on their own, compare the live destination with
it, and refuse a difference:

- “the destination's permission state changed after it was validated and before it was backed up
  (validated 0644 … now 0600 …)”;
- “the destination appeared after it was validated as absent and before it was backed up”;
- “the destination validated as inode X:Y was removed before it was backed up”;
- “the destination no longer names the inode this restore validated (X:Y)”.

`RestoreBackup` takes its identity and permission state from the capture, not from the planning
read, so the prepublication checkpoint compares against the validation boundary as well. The chain
is: validation capture, plan comparison, resequencing comparison, prepublication comparison. It is
not a filesystem atomicity guarantee, and the documented external-writer race after the
prepublication comparison is unchanged.

Regressions:

| Test | What it establishes |
| --- | --- |
| `permission_artifact_tests::a_permission_change_between_validation_and_planning_is_refused` | the unchanged destination plans against the validated mode; a 0644 → 0600 change is refused by the plan, and the destination keeps its mode and content |
| `permission_artifact_tests::a_permission_change_before_planning_is_refused_by_the_restore` | the same window through `Cache::restore_outputs` itself: refused, destination untouched |
| `permission_artifact_tests::a_permission_change_between_planning_and_resequencing_is_refused` | the second sampling cannot re-baseline either |
| `linux_integration::a_permission_mutation_between_validation_and_backup_planning_is_refused` | a real reuse paused at the new `before-planning` boundary, mode changed in place; refusal reason, unchanged inode, mutated mode delivered, no backup namespace left |

### 14.2 R5-B2 — already enforced on `main` by `962d51a` and `25a7bcc`

No code changed in this round. `creation_transition_is_established` requires every named occurrence
to be strictly greater than the creation and than its predecessor, and then requires the payload to
equal the lifetime's metadata history rebuilt from the manifest alone, so a reordered, repeated,
omitted (prematurely terminated) or unrecognised occurrence is refused. `walk_metadata_history`
requires continuity from `produced` and a terminal state equal to the artifact's, so a chain that
stops at an intermediate state which happens to match the artifact is refused. The capture path no
longer stops at the first matching state: `establish_creation_transitions` walks the whole history
and refuses a discontinuity. Negative regressions: `a_reversed_metadata_chain_is_rejected`,
`a_duplicated_metadata_occurrence_is_rejected` (one occurrence used twice),
`an_omitted_later_metadata_mutation_is_rejected` (premature termination),
`an_unexplained_intermediate_state_is_rejected`,
`a_metadata_occurrence_before_the_creation_is_rejected`, and the positive control
`a_chain_that_returns_to_the_creation_mode_is_accepted`.

### 14.3 R5-B3 — already enforced on `main` by `25a7bcc`

No code changed in this round. `admit_permission_manifest` calls
`guard_creation_transitions_are_established` before `artifact_correspondence`; it walks
`compile_permission_guards(manifest)` — the payloads enforcement consumes — and re-establishes every
`Creation` transition, so the check no longer depends on which obligation anchors the artifact.
Regressions: `a_reversed_transition_is_refused_when_the_artifact_anchors_a_later_occurrence`
(a metadata-anchored artifact with a contradictory payload) and
`a_fabricated_transition_state_is_refused_without_a_creation_artifact_anchor`. As in the review,
this round demonstrates no executed production divergence for this finding; the repair is on the
admission path.

### 14.4 Documentation qualifications (review section 9)

| Overstated claim | Where | Correction |
| --- | --- | --- |
| the CLI regression asserts inode survival | §11.1 | it asserts the refusal reason, the delivered 0600 and backup cleanup; `mutated_inode_survived` comes from the Python differential |
| an honest CLI record cannot expose the defect | §11.2 | stated as a reading of the capture code, not an impossibility result; the general reachability claim is not established |
| the construction attempt is recorded with unit-level treatment | §11.2 | it is a `SKIPPED` declaration that no harness executes (`counts.skipped: 0`), not a counted trial |
| all differential runs used a clean tree | §11.3 | the campaign is `worktree_clean: true` and the corpora are `git_status_clean: true`; `r5-repro-{reviewed,corrected}.json` are `git_status_clean: false`, and the minimal and umask records carry no such field |
| the counterexample and the 14 minimal trials ran on both binaries | §11.3 | only the counterexample did (2/2 reviewed, 2/2 corrected); the minimal record covers one binary |

### 14.5 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 418 passed, 0 failed, 1 ignored, 28 suites; `linux_integration` 98 passed |
| `cargo test -p tracejit-cache --lib` | 56 passed, 0 failed |

The campaign, the differential corpora and the counterexample are not re-run: their counts belong
to `143a45a`/`d7a137cb` and are unchanged. The `before-planning` boundary and the thread-local
`fault::arm_before_planning` arm exist for tests only. The arm is compiled out of production builds.
`fault::boundary` still calls the environment-controlled restore boundary hook in a production
build: it is inactive while `TRACEJIT_TEST_RESTORE_PAUSE_AT` is unset, not compiled out.

## 15. Revision 8, review of `d0ef087` (PR87-B1, PR87-B2, three wording fixes)

The review of `d0ef087` accepted R5-B3, the chronology checks, the planning, resequencing and
prepublication comparisons, and the four R5-B1 regressions. It withheld approval on two findings
and three wording issues. R5-B3, the chronology implementation and the post-capture comparisons are
unchanged. No campaign, corpus, counterexample or optimisation was run.

### 15.1 PR87-B1 — validation returns the state it inspected

Revision 7 captured the destination after both validation calls and took its own
`symlink_metadata`. Neither validation returned the metadata it had checked, so a `chmod` between a
successful validation and that second sample was recorded as the authorized pre-state: planning,
resequencing and the prepublication check would then all agree with it, and the restore would
publish the artifact over a state it never validated.

`validate_output_precondition` now returns `Result<Option<fs::Metadata>, _>` — the metadata the
validation inspected, or `None` when it confirmed absence. `restore_outputs` retains exactly that
value through `ValidatedDestination::from_validated`, and `validate_destination_inspection` decides
presence from the same metadata instead of another path lookup. No sample is taken between a
successful validation and the retained state. The planning and resequencing path is untouched: it
still compares the live destination with the retained state and refuses a difference.

This is state retention inside the cache, not production permission authorization. The cache checks
that a destination is a regular single-link file a writable open would succeed on; it does not
establish that the observed mode, owner and group satisfy the recorded permission expectation, and
that expectation is evaluated by the guard pass in `tracejit-core` before the cache is called.
§16.1 carries the state the guards actually observed across that boundary.

- Regression: `permission_artifact_tests::a_change_between_validation_and_the_retained_state_is_refused`.
  A test-only arm changes the destination from 0644 to 0600 after the validation observed and
  checked 0644, but before the restore retains it. The run must refuse (“changed after it was
  validated and before it was backed up”) and leave the destination at 0600 with its content.
- Control: with `from_validated` changed back to an independent `symlink_metadata` sample, the new
  regression fails and the restore completes. With the binding it passes. The observation that is
  retained is the one the checks applied to; a later change is caught by the plan comparison.

### 15.2 PR87-B2 — an intermediate metadata anchor cannot stand for the terminal state

Inherited from the base, not introduced by revision 7. The metadata-anchored branch compared the
artifact only with the observation it named. A complete, valid history could therefore end at 0640
while the artifact was anchored to occurrence 4 (0600): the guard check passed, the anchor's state
matched the artifact, and the terminal state was never consulted.

The branch now reconstructs the lifetime's metadata history with `relevant_metadata_history` and
requires the anchored observation to equal the history's terminal observation. When the anchored
occurrence is itself the last one — an external lifetime whose first occurrence is the anchor, or
the final metadata operation — the history adds nothing and the anchor's own state is the terminal
state. A mismatch refuses:

“file artifact metadata is anchored to an intermediate metadata state that a later recorded
occurrence supersedes: …; retracing”.

Regressions, both through `admit_permission_manifest`, so admission itself is exercised:

| Test | Outcome |
| --- | --- |
| `an_artifact_anchored_to_an_intermediate_metadata_state_is_refused` | refused (the review's construction: history 0644 → 0600 → 0640, artifact anchored to occurrence 4 at 0600) |
| `an_artifact_anchored_to_the_terminal_metadata_state_is_accepted` | accepted (the same record anchored to occurrence 5 at 0640), so the check rejects the shape, not the history |

Control: with the terminal comparison disabled, the first test fails, so it targets this defect.
`CreationTransition` is not redesigned and the chronology checks are unchanged.

### 15.3 Wording fixes

| Claim | Where | Correction |
| --- | --- | --- |
| the defect is only reachable through a stored record and the CLI cannot emit one | §11.5 | now agrees with §11.2: the argument is stronger than the evidence |
| the capture records the state inside the validation loop | §14.1 | now states that it re-sampled after validation, and points to §15.1 |
| both test mechanisms are inert in production | §14.5 | the arm is compiled out; the boundary hook still runs in production and is inactive while its environment variable is unset |

### 15.4 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 421 passed, 0 failed, 1 ignored, 28 suites |
| `cargo test -p tracejit-cache --lib` | 57 passed, 0 failed |
| `cargo test -p tracejit-core --lib` | 56 passed, 0 failed |
| control: `from_validated` re-sampling the path | `a_change_between_validation_and_the_retained_state_is_refused` fails |
| control: terminal comparison disabled | `an_artifact_anchored_to_an_intermediate_metadata_state_is_refused` fails |

The CLI regression
`linux_integration::a_permission_mutation_between_validation_and_backup_planning_is_refused` returns
early on a host that cannot verify an output filesystem identity. Its PASS in the aggregate run does
not show that the pause-and-mutation experiment ran, and no such claim is made here. The
deterministic evidence for PR87-B1 is the unit regression above.

## 16. Revision 9, review of `de69959` (PR87-R8-B1, and one qualification)

The review of `de69959` closed the cache-local resampling defect, PR87-B2 and the three wording
fixes, and withheld approval on one item: the retained cache metadata was not necessarily the state
the production permission guards authorized. The guard pass runs in `tracejit-core` and the cache is
called afterwards, with no state carried between them. This round closes that boundary. The
chronology checks, R5-B3, the planning and resequencing comparisons, and the historical accounting
are unchanged. No campaign, corpus, counterexample or optimisation was run.

### 16.1 PR87-R8-B1 — the guard's own observation is the authorization the restore retains

`validate_all` returned what it decided, not what it observed. The cache then validated its own
preconditions — regular file, one link, a writable open — which do not establish that the mode,
owner and group satisfy the recorded permission expectation. A `chmod` between the guard pass and
the cache's read therefore passed both and became the restore's baseline.

- `tracejit_guards::validate_all_observing_destinations` runs the same single guard pass and records
the destination state each permission check decided against
  (`permission::observe_destinations`, filled by the creation, metadata, rename-destination and
  `check_path_state` probes). No second read is taken to build the record.
- `tracejit_core::authorized_destinations` turns those observations into one
  `AuthorizedDestination` per output. An output the guard pass did not observe, or one it observed
  in a state the restore cannot serve, is a refusal naming the path.
- One destination can be inspected by several guards under different predicates, so every
  observation of that path contributes to the authorization. All of them must agree on presence,
  device, inode, mode, UID, GID and link count; a disagreement is a refusal, not a choice between
  observations (§17.1). The link count is part of the authorized state and of the cache comparison.
- `Cache::restore_outputs_authorized` validates and retains as before, then requires the retained
  state to equal the authorized state. A difference refuses: “the destination's permission state
  changed after the permission guards authorized reuse and before the restore validated it
  (authorized …, now …); retracing”.
- The comparison is against the observed pre-state, never the artifact's final mode. A creation, a
  write pre-state and a metadata transition authorize different pre-states, and each keeps its own.
- `Cache::restore_outputs` (no authorization argument) remains for tests and for callers with no
  permission-guard boundary; the production hit path uses the authorized entry point.

### 16.2 Regression and control

`linux_integration::a_permission_mutation_after_guard_acceptance_is_refused` drives a real reuse.
`TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` chmods the destination to 0600 after the guard pass and
before the cache validates it, with the inode, name and link count unchanged. The variable is
filtered from the traced child's environment, so it does not change the lookup identity. The run
must not be `Reused`, the reason must name the guard boundary, the inode must survive, the retraced
execution must leave 0600, and no backup namespace may remain.

Control: with `verify_authorized_destinations` returning `Ok(())`, the same test fails and the hit
is served, so the test targets this boundary.

### 16.3 Qualification and wording

Presence and the retained permission state now come from the metadata the validation inspected, and
the retained state is compared with the state the permission guards observed. The ACL, capability
attribute and immutable/append-only inode-flag inspections still run through the pathname, so a name
replaced between the validation and the probe could be inspected instead of the inode the metadata
described. The prepublication check re-runs them against the destination it is about to replace,
which narrows the window without making them descriptor-bound. The code contract
(`validate_destination_inspection` in `crates/tracejit-cache/src/lib.rs`) and this document state
that limit. No descriptor-based redesign is attempted.

The terminal-fallback comment in `artifact_correspondence` is corrected: the anchor's own observed
state is used only when the reconstructed history is empty, which is an external lifetime whose
first occurrence is the anchor and which records no later metadata operation. A final metadata
anchor is in the reconstructed list, with the earlier occurrences, and reaches its own state through
it. §15.1 is narrowed: the cache-level state retention is not production permission authorization,
and §16.1 carries the latter.

`toctou::maybe_test_mutate_after_guard_acceptance` is compiled into production builds and is
inactive while `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` is unset, the same category as the restore
boundary hook.

### 16.4 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 422 passed, 0 failed, 1 ignored, 28 suites (pre-merge branch head; integrated head: 485 passed, 0 failed, 1 ignored, 29 suites) |
| `cargo test -p tracejit-cli --test linux_integration` | 99 passed, 0 failed (pre-merge branch head; integrated head: 101 passed, 0 failed) |
| control: `verify_authorized_destinations` disabled | `a_permission_mutation_after_guard_acceptance_is_refused` fails |

The campaign, the differential corpora and the counterexample are not re-run: their counts belong
to `143a45a`/`d7a137cb` and are unchanged.

## 17. Revision 10, review of `7e8f28a` (PR87-R9-B1)

The review of `7e8f28a` accepted the guard-to-cache bridge: the production path carries the guard
pass's own observations, the cache compares presence, device, inode, mode, UID and GID, a
disagreement refuses before anything is staged, and the artifact's final permissions are not
treated as a universal pre-state. It found one defect inside the handoff and one conservative
refusal. Both are corrected here. The cache retention, the planning, resequencing and
prepublication comparisons are unchanged.

### 17.1 PR87-R9-B1 — all observations of one destination must agree

The defect is real. `authorized_destinations` selected the last observation of each path:

```rust
let state = observed
    .iter()
    .rev()
    .find(|(path, _)| path == &output.path)
    .map(|(_, state)| *state);
```

That assumed earlier observations agree with the last one, and nothing enforced it. Different
guards inspect one destination under different predicates: an existing-write guard requires
permission equality, while a metadata guard compares identity only, and `same_identity` leaves
the mode out. A permission guard that observed 0644 and passed could therefore be followed, after
a concurrent `chmod` to 0600, by a metadata guard that observed 0600 and passed its identity
comparison. The collector discarded 0644, kept 0600, and the cache accepted 0600 as the baseline.
The retained state was then not the state every applicable predicate passed.

The policy is now explicit. `authorized_destinations` collects every observation of the output's
path and requires exact agreement through `same_observation`: presence, device, inode, mode, UID,
GID and link count. Identical repeats authorize the destination. Any disagreement refuses with
“the permission guards observed conflicting destination states for ⟨path⟩ (⟨first⟩ then ⟨other⟩);
retracing”. Neither the first nor the last observation is selected. No second guard pass and no
new sampling was added.

The link count is now carried: `PathState::Regular` has `nlink`, `AuthorizedDestination` keeps it,
`DestinationState` compares it, and a destination whose link count changed after the guard pass is
refused with the permission-change reason. The cache still requires a single link on its own, so
this closes a completeness gap in the handoff rather than a live hole.

### 17.2 Regression and controls

| Test | Crate | Kind |
| --- | --- | --- |
| `authorized_destination_tests::conflicting_observations_of_one_destination_are_refused` | core | conflicting 0644 then 0600, same inode → refusal |
| `authorized_destination_tests::repeated_identical_observations_authorize_the_destination` | core | positive control, 0644 twice → authorized |
| `authorized_destination_tests::observations_that_differ_only_in_link_count_are_refused` | core | 1 link then 2 links → refusal |
| `permission_artifact_tests::an_authorized_link_count_that_differs_is_refused` | cache | authorized 2 links against 1 → permission-change refusal, output untouched |

With the comparison disabled (`if false && !same_observation(..)`), the first test fails and the
destination is authorized from the first observation. The historical implementation authorized it
from the last observation. Both select one of two conflicting states and both violate the rule, and
the regression catches either, so its result does not depend on which observation an implementation
keeps.

### 17.3 The rename source observation

The second point is real as well. `PermissionExpectation::Rename` inspects the source and uses it,
but only the destination was recorded, so a rename source that becomes an output with no separate
destination observation could be refused as unobserved. The rename check now records the source
as it inspected it. This can only admit an authorization the guard already granted for that exact
state. It does not weaken the missing-observation refusal, which still has no fallback to fresh
metadata.

Coverage: `permission::tests::a_rename_observation_records_both_endpoints` (guards) checks that a
successful rename validation records both endpoints, and
`authorized_destination_tests::a_deleted_output_is_authorized_by_the_observation_for_its_path`
(core) checks that a deleted output is authorized by the observation for its path, and that no
observation is still refused.

### 17.4 Collector scope

The observer is nesting-safe on a normal return: a nested pass restores the outer collector instead
of discarding it. It is **not unwind-safe**. If a nested pass panics and an outer scope catches that
panic, the outer scope can return the inner collector's observations, because the restoration does
not run during unwinding. While a panic propagates out of the pass, the installed collection is
replaced by the next call. An RAII drop guard that restores the previous collector during unwinding
is the future improvement; it is not part of this PR. The collector stays private to the guard
pass, and no path was found where it is entered concurrently on one thread.

### 17.5 Verification

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 428 passed, 0 failed, 1 ignored, 28 suites (pre-merge branch head; integrated head: 485 passed, 0 failed, 1 ignored, 29 suites) |
| `cargo test -p tracejit-cli --test linux_integration` | 99 passed, 0 failed (pre-merge branch head; integrated head: 101 passed, 0 failed) |

No campaign, corpus, counterexample or optimisation was run.

## 18. Integration with `main` `18491f9` (normal merge)

The branch merged `main` (`18491f9`) normally, without rebase or force-push. The merge resolves
the cache and core conflicts as ordered by `research/p0-observation-audit/INTEGRATION-ASSESSMENT.md`:

- **Decision A (cache):** `restore_outputs_authorized` takes `RestorePolicy` and returns
  `RestoreOutcome`, keeps `restore_outputs` for the existing call sites, and runs validation and
  `verify_authorized_destinations` before the elision decision. An elided output is therefore held
  to the authorized state and is never left unchecked. `restore_materialized` carries the retained
  `ValidatedDestination` capture for the materialized subset and the elision fallback.
- **Decision B (core):** the hit path keeps guard observations through authorization and restore:
  guard pass with observations, `GuardsPassed::admit`, `authorized_destinations`, output metadata
  observation and the durable adaptive admission claim (`begin_admission_evaluation`),
  `maybe_test_mutate_after_guard_acceptance`, then `restore_outputs_authorized` with
  `RestorePolicy`. The `Ok(outcome)` arm keeps `outcome.elided`. `TRACEJIT_TEST_ADMISSION_FAIL`
  and `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` are both in `SUPERVISOR_INSTRUMENTATION`.
- **Decision C (regression):** `linux_integration::an_elided_output_changed_after_guard_acceptance_is_refused`
  runs with `--elide-identical-restore`; the destination starts as the recorded post-state, the
  guard pass accepts it, `TRACEJIT_TEST_AFTER_GUARD_CHMOD_PATH` changes its mode, and the restore
  refuses with the authorization reason instead of serving, materializing or eliding it.

**Intentional behaviour change.** Refusing reuse when a permission observation is missing or
conflicting is an intentional production behaviour change. Reuse eligibility may drop as a result.
No performance-neutrality or speed claim is made without measurements; none was measured in this
integration.

### 18.1 Verification on the integrated head

| Command | Result |
| --- | --- |
| `cargo fmt --all -- --check` | exit 0 |
| `cargo clippy --workspace --all-targets --all-features -- -D warnings` | exit 0 |
| `cargo test --workspace` (`TMPDIR=$PWD/target/testtmp`) | 485 passed, 0 failed, 1 ignored, 29 suites |
| `cargo test -p tracejit-cli --test linux_integration` (`--nocapture`) | 101 passed, 0 failed, 0 ignored |
| PR #87 regressions (5 cache, 6 core, 1 guards, 2 integration) | all passed |
| New elision-authorization regression | passed |
| `main` elision tests (1 integration, 4 cache) and adaptive admission tests (10) | all passed |

Skip report: one unit test skipped its positive check because this host's assembler build is not
the audited profile (`compiler-runtime-guard SKIP unaudited build c08d1da1...`); no privileged or
Landlock skip occurred on this host (seccomp and Landlock ABI 3+ were available and the sandbox
integration test passed). One unrelated unit test is ignored
(`effects::tests::audited_sites_match_a_reference_library`). No campaign, corpus, counterexample
or measurement was run.
