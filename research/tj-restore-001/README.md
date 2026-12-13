# TJ-RESTORE-001 — elide the restore when the destination already matches

| field | value |
| --- | --- |
| branch | `feature/tj-restore-001-elide-identical-restore` |
| base | `ed18578` (`main`; nothing on `main` touched, nothing merged) |
| starts from | `research/tj-exp-002-live-session` at `231580313b52d62623b32391ce35f8f3043fccc2`, `research/b1-reuse-hypotheses` (H2, §5) |
| product change | `crates/tracejit-cache`, `crates/tracejit-core`, `crates/tracejit-cli` |
| opt-in | `--elide-identical-restore`, default off |
| reviewed at | `a17c412` (PR #91), review on `review/tj-restore-001` at `58f57ea`: **ACCEPT WITH CHANGES**, two blocking findings |
| revised | B1 and B2 fixed on this branch as new commits on top of `a17c412`; the measurement below is from the revised binary |
| spend | zero; local toolchain, local build, local session |
| measured session | `research/tj-restore-001/session.json`, one run of `measure.py` |

The starting facts are TJ-EXP-002's, not mine: on 39 benign hits whose destination already equalled
the recorded post-state, the restore was 26.01 ms of a 27.24 ms median hit (95.5 %); equality held
39/39 on content, owner and mode; a strict rule failed only on `atime`; the record stores no size,
so content equality costs a full read (1.28 ms); and no elision was implemented. This record
implements it, argues why skipping equals restoring, and measures it on a real session.

## 1. What was built

`Cache::restore_outputs` takes a `RestorePolicy`. With `RestorePolicy::default()` — the only thing
the default CLI path now builds — the body is the previous restore, moved into
`restore_materialized` with the lock and the two destination validations hoisted to the caller and
run for every output as before. With `elide_identical: true` (`--elide-identical-restore`) the
restore first decides **per output** whether that destination already holds the recorded post-state,
re-applies the recorded timestamps to the ones that do, and materializes the rest.

The guard pass, the precondition and inspection checks, the admission policy, the permission model,
the sandbox and the cache key are untouched, and every destination went through the same
`validate_output_precondition` and `validate_destination_inspection` as a restored one.

**Order of operations, and what happens when one fails.** The comparison opens each destination once
and reads it; then the recorded timestamps are re-applied to every match, on that same descriptor;
then every other output is materialized in the one transaction `restore_materialized` runs. So:

* if the materialization refuses or rolls back, the timestamps already applied are put back through
  the same descriptors, and the hit fails with the restore's own error (plus a note when a put-back
  itself failed). The destination set is then the one the restore found;
* if re-applying the timestamps to one match fails, the timestamps of every match are put back and
  **the whole output set** is restored in one transaction. If that succeeds the hit is a normal
  `Reused` hit with `elided = 0`; if it fails, the transaction rolls itself back, the put-back has
  already returned the matches to their pre-hit timestamps, and the error names both failures.

`ctime` still advances on the elided outputs (and on a put-back, and on a rollback), because nothing
can set it. That is the one field this ordering cannot return to its pre-hit value.

## 2. The soundness argument

**Claim.** For an output `o` of kind `File`, if the destination `d` at the moment of the restore
satisfies the comparison `C` below, leaving `d` in place and re-applying the record's timestamps
through the descriptor `C` read leaves the workspace in the recorded post-state `P` in every field
`P` names, which is what the restore would do.

**`P` is exactly what the artifact stores.** `OutputArtifact` records: content digest `h`; permission
bits `m = st_mode & 0o7777`; type (must be `S_IFREG` for version 3); `uid`; `gid`; access time `a`;
modification time `t`. It records **no size, no inode, no `ctime`, no block count**.

**One file description.** The comparison opens the destination with `O_NOFOLLOW`; the `fstat`, the
digest, the `set_times` and the second `fstat` all run on that descriptor. A writer that replaces the
*name* cannot change what the hit publishes, and the final check confirms that the name still
resolves to the inode the descriptor names. What this does not exclude is a writer that already
holds the destination open: it writes through its own descriptor, so bytes hashed early are not the
bytes a later writer leaves. See "where the argument fails" below.

**`C` — the fields that must match, and why each one is enough:**

| field | compared | why |
| --- | --- | --- |
| content | BLAKE3 of the **whole** destination equals `h` | the only sound content test; `(size, mtime)` cannot see a same-size rewrite with a restored mtime (regression below) |
| type | `is_file()` and `st_mode & S_IFMT == S_IFREG == recorded` | the restore publishes a regular file |
| permission bits | `st_mode & 0o7777 == m` | the restore sets exactly `m` |
| uid, gid | `== recorded` | the restore chowns to exactly these |
| link count | `== 1` | the restore's staged inode and its publication check require `nlink == 1` |
| size | `==` the **CAS object's length** | the record stores no size; the artifact *is* those bytes, so the object's length is the recorded size. This also bounds the comparison read: a destination that grows past it is refused rather than hashed |
| block allocation | `st_blocks * 512 == ceil(size / st_blksize) * st_blksize` | a restore publishes a densely written fresh inode; a sparse or preallocated destination would publish a different `st_blocks`, which a guarded `stat` compares |
| mtime | `== t` | `t` is a fixpoint of this implementation (TJ-EXP-002 §3.2) and the restore sets it |
| artifact version and shape | `artifact_version == OUTPUT_ARTIFACT_VERSION` and `validate_artifact_shape` accepts | the elision does not call `stage_output`, so it applies that function's gates itself |

**Timestamps, explicitly.** `mtime` is compared, because the restore would set it and a wrong
`mtime` is observable. `atime` is **not** compared: it is not a fixpoint (TJ-EXP-002 measured it
different on 39/39 hits) and the comparison's own read moves it under `relatime`. It is re-applied
from the record on both paths, so the two paths end equal.

`ctime` and the inode number are the fields **neither path can restore**. The restore's `rename`
publishes a fresh inode with `ctime` = publication time; the elision keeps the inode and
`set_times` advances `ctime` to the elision's own time. The artifact states no value for either, so
no record claims one. What matters is which way the two paths can differ for a *later* guarded
`stat` (`FileFingerprint` compares `device`, `inode`, `size`, `blocks`, `block_size`, `atime`,
`mtime`, `ctime`, `mode`, `link_count`, `uid`, `gid`):

* the elision preserves the inode the guard pass just accepted and advances `ctime`, so a later
  record that guarded this path's `(inode, ctime)` **fails**, exactly as it fails after a restore —
  a stale pass cannot be produced, because `ctime` moved;
* the elision's inode is the pre-hit one; the restore's is new. Neither is the value a record could
  name.

**The guard-path exclusion, and what it is worth.** If this record observes the destination's
metadata through a guard that carries a `FileFingerprint` — `FileMetadata`, `SymlinkMetadata`,
`DirectoryEnumerated`, `DirectoryOpened`, or a `FilesystemStats`/`InheritedStream` with a
fingerprint — the output is **never** elided (`RestorePolicy::observed_metadata_paths`, computed in
`tracejit-core` from `candidate.guards`, only when the flag is on; the match is on the exact
`PathBuf` the guard recorded). This is **insurance, not a load-bearing rule**: a record whose own
guard names its output path cannot hit anyway, because such a fingerprint includes `ctime`, the
native run already moved it, and the elision moves it again. It is kept because it is cheap and
fail-closed, not because it decides an outcome.

**The remaining fallback rules, all fail-closed to the restore:**

1. **The timestamps cannot be re-applied.** If `set_times` or the timestamp re-check on the
   descriptor fails, the elision is abandoned: every match gets its timestamps put back and the
   whole set is restored in one transaction (§1).
2. **Any probe fails.** A read error, a missing CAS object or an `fstat` error is `NotApplicable`,
   which materializes the file from verified bytes.
3. **The destination is a different size from the artifact.** Refused before any read: this is the
   case where reading the destination would cost more than restoring it.
4. **The destination is sparse or preallocated, not a regular single-link file with the recorded
   owner and mode, or its `mtime` differs.**
5. **`OutputKind::Deleted`.** A recorded deletion is always applied.
6. **ACL / `security.capability` / immutable-append flags.** These refuse the whole hit before the
   decision, as they do today; the elision re-checks them on the descriptor's inode before it
   reports.

**Where the argument fails, stated plainly.**

* **Inode identity and `ctime`.** The elided post-state is not byte-identical to the restored one in
  inode identity and `ctime`, and no comparison can make it so. A workload that treats "the output
  inode changed" as evidence that the command ran, or that orders two outputs by `ctime`, can
  observe the difference. That is why the feature is opt-in, per file, and counted (`elided_outputs`,
  **only in the phase block** — `TRACEJIT_PHASE_TIMING=1`; `--json` does not carry it).
* **The destination is now a validated input.** On the default path a destination that a second
  process writes is harmless: the restore's `rename` publishes the staged inode, so the writer's
  descriptor stays on the unlinked backup. On the elided path the destination's own bytes are the
  hit's output, so a process that already holds it open and writes during the restore changes what
  the hit delivers, and the hit still reports `Reused`. The comparison hashes one pass of the
  descriptor and the second `fstat` re-checks size, type, mode, owner, link count, block count and
  `mtime`, so a write that changes any of those is caught; a same-size write that lands between the
  digest read and `set_times` is not. **The window is the whole comparison read** (5.658 ms median
  for 16 MiB here), not the ~1 ms guard pass, and a byte hashed early is exposed for almost all of
  it. This is inside the class `PROJECT_STATE.md` already carries ("a mutation after the surviving
  validation pass serves stale bytes"), with two additions it must be read with: the *destination*
  becomes a validated input, and the window grows from one guard pass to the whole read.
* **Birth time (`statx` `STATX_BTIME`).** The elision keeps the destination's birth time; the restore
  publishes a new inode and therefore a new one. Neither path records or compares `btime`.
* **`user.*` extended attributes on the destination.** Only `system.posix_acl_access`,
  `security.capability` and the immutable/append-only flag are refused. A `user.foo` on the
  destination survives an elision and is dropped by a restore, which publishes a fresh inode from
  the CAS.
* **The parent directory's `mtime`/`ctime`.** A restore creates a temporary file, a backup namespace
  and a rename, which moves them; an elision does not touch the directory. Here the elision is
  *closer* to a native run than the restore is, so it cannot produce a stale pass; it is still a
  difference between the arms.

The `atime` value is observable only until the next read of the file (`relatime`), on both paths
alike.

## 3. Economics, per file

The record stores no size, so the only sound content test is a full read. Two things keep it cheap
and accounted for:

* the read is **bounded by the recorded size**, taken from the CAS object with one `stat`, and a
  destination of a different size is refused without reading it;
* the read replaces work the restore would do anyway — the restore reads the same bytes from the CAS
  and writes them to the destination, plus two `fsync`s, a rename, a backup link and a verification
  pass. The comparison is one pass where the restore is two passes and a barrier.

The comparison cost is measured below (5.658 ms for a 16 MiB output, hash included) and the restore
it replaced was 27.576 ms. The elision's whole cost sits inside `Cache::restore_outputs`, which is
the region `cas_restore_ns` has always timed: no phase boundary moved, and no work is counted outside
the hit.

## 4. Measurement on one live session

Same host (`7qtrjvknsy`, `Linux 7.0.0-38-generic`, 2 vCPU, ext4), one release build
(`tracejit` sha256 `ed93143df6b65a3703f213a48165070130b98322fe32603b1a53e64573611529`), the workload in
`workload.c` (allocation-free, clock-free, 64 KiB in, 16 MiB out), one fixed seven-entry
environment plus `GLIBC_TUNABLES`, `--admission always`, stdin `/dev/null`. Four sessions in the
order **off, on, on, off**, each with a fresh cache and a fresh workspace, one cold invocation and
**25 hits** with the destination left exactly where the previous invocation published it. 50 hits
per arm. Every hit reported `Reused`, and every hit's output digest equalled the expected bytes.

| session | arm | hits | median hit ms | median restore ms | restore share | elided | inode preserved |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `off-1` | off | 25 | 28.739 | 27.223 | 0.9473 | 0/25 | 0/25 |
| `on-1` | on | 25 | 7.256 | 5.682 | 0.7884 | 25/25 | 25/25 |
| `on-2` | on | 25 | 7.739 | 5.392 | 0.7793 | 25/25 | 25/25 |
| `off-2` | off | 25 | 29.836 | 27.871 | 0.9495 | 0/25 | 0/25 |

| arm | n | median hit ms | median restore ms | median restore share | hit CV | share CV |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 50 | **29.093** | **27.576** | **0.9493** | 20.89 % | 2.23 % |
| on | 50 | **7.362** | **5.658** | **0.7878** | 31.00 % | 8.01 % |

Every "median" above is the median of the per-sample values. The **restore share** is the median of
the per-sample ratios `cas_restore_ns / runtime_ns`, not the ratio of the two medians (that ratio is
`5.658 / 7.362 = 0.7686` on, `27.576 / 29.093 = 0.9479` off).

**The before/after, and its noise.** The median hit falls from 29.093 ms to 7.362 ms: **21.731 ms**,
74.7 % of the before value, on this session. The same saving computed on the restore region is
**21.918 ms** (`27.576 − 5.658`); the two figures differ because they are two different median
differences of the same data, and both are reported here so neither stands alone. The sign holds in
both orderings — the paired session differences are 21.483 ms (`off-1` vs `on-1`) and 22.098 ms
(`off-2` vs `on-2`) — so it is not drift. The restore share falls from 0.9493 to 0.7878.

**The comparison cost as a share of the restore it replaces.** The on arm's restore region is the
comparison: a `stat` of the CAS object, one `open`, an `fstat`, the full read + BLAKE3, `set_times`,
a second `fstat`, and the publication checks. Its median is 5.658 ms against the 27.576 ms the
default path spends restoring: **20.52 %** (`5.658 / 27.576`). TJ-EXP-002 estimated 4.9 % from a
bare read without a hash, and the hash is the difference: 16.78 MB in 5.658 ms is about 2.97 GB/s
including BLAKE3.

The noise is in the hit total, not in the share. Hit CV is 20.89 % without the flag and 31.00 % with
it, on a 2-vCPU shared container; the hit range was 22.863–53.543 ms off and 5.758–15.836 ms on. The
**difference** is 21.7 ms against a within-arm spread of about 0.5 ms between the two session
medians of each arm, so it is far outside the noise. Direct (untraced) runs of the same workload
timed through the shell gave a median of 9.956 ms with a CV of 78 % and one 46 ms excursion (measured
in the first revision of this record), so this host cannot resolve small differences in a 16 MiB write
path; it can resolve a 21 ms change on a ~29 ms hit.

**What the numbers do not say.** The elision does not make the hit free: 7.362 ms remains, of which
the median guard validation is ~1.0–1.1 ms on both arms and the comparison read plus hash is most of
the rest. On a smaller output the ratio is worse and the elision is worth less; on an output whose
destination is not in the page cache it is worth less again. All of that is inside the measurement,
not outside it.

## 5. Tests

Every test below passes. `cargo test -p tracejit-cache --lib` → 67 passed; `cargo test --workspace`
→ exit 0; `cargo test -p tracejit-cli --test linux_integration` → 98 passed; `cargo fmt --all --
--check` and `cargo clippy --workspace --all-targets --all-features -- -D warnings` → clean.

| test | asserts |
| --- | --- |
| `an_output_that_already_matches_the_recorded_post_state_is_not_rewritten` | `elided == 1`, `compared == 1`, `materialized == 0`, the inode is unchanged, bytes unchanged, `mtime` equals the record, a deliberately moved `atime` is re-applied from the record (not compared), no restore intent left |
| `a_destination_whose_permission_bits_differ_is_restored` | one differing field (`chmod 0600`) → `elided == 0`, `compared == 0`, `materialized == 1`, new inode, recorded mode restored |
| `a_same_size_destination_with_different_content_is_restored` | same size **and** `mtime` put back by hand → the full read is paid (`compared == 1`), `elided == 0`, recorded bytes restored |
| `a_destination_whose_modification_time_differs_is_restored` | the timestamp rule forbids the skip → restored, recorded `mtime` restored |
| `an_output_the_record_observes_the_metadata_of_is_never_elided` | everything matches, but the record guards the path's metadata → `elided == 0`, `compared == 0`, new inode |
| `without_the_opt_in_an_identical_destination_is_rewritten_as_before` | `RestorePolicy::default()` → `elided == 0`, `compared == 0`, `materialized == 1`, the inode changes, bytes and both timestamps equal the record |
| `the_comparison_refuses_a_destination_with_a_different_owner_or_group` | `uid` alone and `gid` alone make the comparison answer `NotApplicable` |
| `the_comparison_refuses_a_destination_with_a_second_link` | `nlink == 2` → `NotApplicable` |
| `the_comparison_refuses_a_destination_that_is_not_a_regular_file` | a directory at the destination → `NotApplicable` |
| `the_comparison_refuses_a_destination_of_a_different_size` | one byte more than the CAS object's length → `NotApplicable`, before any read |
| `the_comparison_refuses_a_sparse_destination_of_the_recorded_size` | same length and recorded `mtime`, `st_blocks == 0` → `NotApplicable`, so the block-count rule is what refuses it |
| `a_recorded_deletion_is_never_elided` | a `Deleted` artifact → `NotApplicable`, and end to end `elided == 0`, `compared == 0`, `materialized == 1`, the path stays absent |
| `a_failed_fallback_puts_back_the_timestamps_the_elision_applied` | two matches; the second's recorded `atime` is before the Unix epoch so its elision fails and the full restore cannot stage it either → the call is an `OutputPrecondition` naming both failures, the first destination carries the `atime` it had before the comparison read and the recorded `mtime`, the second carries its pre-read `atime`, and both keep the recorded bytes |
| `one_record_through_both_policies_delivers_the_same_metadata` | one artifact through `RestorePolicy::default()` and the same content through the eliding policy: `mode`, `uid`, `gid`, `nlink`, `len`, `blocks`, `atime`, `mtime` are equal field by field, the inode differs (asserted, not hidden), and the bytes are equal |
| `linux_integration::the_restore_elision_is_opt_in_and_skips_only_an_identical_destination` | end to end, flag off: `Reused`, new inode, `elided_outputs == 0`; flag on: `Reused`, same inode, same bytes, `elided_outputs == 1` |

No existing test was changed to pass, and no correctness suite was touched. The 31 existing
`restore_outputs` call sites in the cache's own tests pass `RestorePolicy::default()`, which is the
pre-change behaviour verbatim.

## 6. Reproduce

```bash
cargo build --release --workspace
python3 research/tj-restore-001/measure.py
```

The script builds `workload.c` with `cc`, creates and removes its own per-session caches and
workspaces under `.tjrestore001/` (git-ignored, on the ext4 workspace volume — `/tmp` here is
overlayfs and the output-filesystem allowlist refuses it), and writes `session.json` with every
sample. It raises if a hit is not `Reused`, if a hit leaves the wrong bytes, or if the cold run is not
`Executed`.

## 7. What remains unknown

1. **One workload family, one host, one filesystem, 2 vCPU.** No claim about compilers, build
   systems, outputs larger than 16 MiB, or a destination that is not in the page cache.
2. **The concurrent-writer window is disclosed, not closed** (§2). A writer that already holds the
   destination open can change bytes after the digest read. Closing it would need a second full
   read, which costs what the restore costs, or a filesystem-level guarantee this design does not
   have.
3. **`ctime`- and inode-sensitive workloads.** The rule refuses the elision when *this* record
   observes the path, but a *different* record's later observation is covered only by the argument
   in §2, not by a test on a two-command chain. Building that chain is the obvious next experiment.
4. **The `e` of a general session.** TJ-EXP-002 measured `e = 1` only on a benign repeated run. A
   rebuild session still has `e = 0`, and the elision then pays the comparison read (5.658 ms here)
   for nothing. The flag stays off by default for that reason.
5. **`st_blocks`.** The dense-allocation check uses the destination's `st_blksize`. On a filesystem
   with delayed allocation or compression it can refuse the elision (safe) or, in principle,
   over-accept. Only ext4 was measured.
6. **`user.*` extended attributes** are not removed by the default restore and not detected by this
   comparison, so a destination that carries one keeps it either way. Named in §2 as a difference
   from a *fresh* inode, not as something the elision makes worse.
