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
`cargo clippy --workspace --all-targets` is clean except pre-existing style lints; `cargo fmt` run.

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

Three integration expectations were tied to the absence of a destination pre-state guard and were
updated to the approved semantics, with comments at each site:

- `enforced_execution_is_proven_reused_and_invalidated`: deleting a recorded output is now a
  changed destination pre-state (the same change `RESTORE-02` requires to retrace), so the test no
  longer deletes it before asserting a `Proven` reuse.
- `a_hard_linked_output_retraces_instead_of_aborting`: the hard link is now refused by the
  permission guard (`nlink > 1`) before the restore precondition, so the refusal is reported as a
  deoptimisation; the test asserts the entry was not served.
- `rename_source_bytes_are_an_input_even_when_the_source_is_recreated`: the source's exact
  permission pre-state is compared, so the third invocation retraces once and the immediately
  following identical invocation reuses.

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
