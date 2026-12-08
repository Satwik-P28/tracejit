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
