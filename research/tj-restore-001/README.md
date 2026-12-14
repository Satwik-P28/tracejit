# TJ-RESTORE-001 — elide the restore when the destination already matches

| field | value |
| --- | --- |
| branch | `feature/tj-restore-001-elide-identical-restore` |
| base | `ed18578` (`main`; nothing on `main` touched, nothing merged) |
| starts from | `research/tj-exp-002-live-session` at `231580313b52d62623b32391ce35f8f3043fccc2`, `research/b1-reuse-hypotheses` (H2, §5) |
| product change | `crates/tracejit-cache`, `crates/tracejit-core`, `crates/tracejit-cli` |
| opt-in | `--elide-identical-restore`, default off |
| reviewed at | `a17c412` (PR #91), review on `review/tj-restore-001` at `58f57ea`: **ACCEPT WITH CHANGES**, two blocking findings |
| re-reviewed | `7c8864c`, on the same branch at `b3f43e2`: **ACCEPT WITH CHANGES** — B1 and B2 closed, B3 (the disclosed window was described wrongly) and B4 (B1's fix had no test that fails when it is reverted) raised |
| re-reviewed again | `6df0b0b`, on the same branch at `448ca98`: **ACCEPT WITH CHANGES** — B3 and B4 closed; B5 (the remedy offered for the writer window was false) raised, and B6 still open |
| fourth review | `3b7dfbd`, on the same branch at `a7309f5`: **CHANGES REQUIRED** — B5, N13, N14, N15 and N16 closed; B6 (the fallback's error names the elided output's path) still blocks, and N10 (the comparison open can wait on a FIFO) was raised |
| revised again | B6 and N10 fixed as new commits on top of `3b7dfbd`, each with a regression test; 73 cache unit tests |
| revised | B1 and B2 fixed as new commits on top of `a17c412` (`74c0716`); B3, B4, N8 and N9 answered as new commits on top of `7c8864c`; B5 and N13–N16 answered as new commits on top of `6df0b0b`; the measurement below is from the head's own binary |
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
holds the destination open. It writes through its own descriptor, and that exposure outlives the
comparison read: a same-size write before `set_times` is masked by it, and one after the second
`fstat` is never read. See "where the argument fails" below.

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
  hit's output, so a process that already holds it open and writes changes what the hit delivers,
  and the hit still reports `Reused`. The comparison hashes one pass of the descriptor and the
  second `fstat` re-checks size, type, mode, owner, link count, block count and `mtime`, so a write
  that changes any of those is caught. A **same-size** write is not, in either of its two windows:
  one that lands before the elision's own `set_times` is masked by it, because `set_times` writes
  the recorded `mtime` over the write's and the second `fstat` therefore reads the recorded value;
  and one that lands after that `fstat` is never read again. **The exposure starts at the comparison
  read and lasts as long as a writer holds that inode open, including after the hit is reported** —
  not just the read (5.604 ms median for 16 MiB here), and not just the ~1 ms guard pass. Nothing on
  this path closes it, and this record offers no check that would: a second full read only moves the
  point at which the writer can act (its descriptor stays open), and an inode-level lock does not
  bind a writer that does not take it, because `flock` is advisory. The one remedy is the default
  path: its `rename` publishes a new inode, so the writer's descriptor stays on the unlinked backup.
  With the flag on, this window is an accepted limit, not a defect to be patched later.
  This is inside the class `PROJECT_STATE.md` already carries ("a mutation after the surviving
  validation pass serves stale bytes"), with one addition it must be read with: the *destination*
  becomes a validated input.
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

The comparison cost is measured below (5.604 ms for a 16 MiB output, hash included) and the restore
it replaced was 27.902 ms. The elision's whole cost sits inside `Cache::restore_outputs`, which is
the region `cas_restore_ns` has always timed: no phase boundary moved, and no work is counted outside
the hit.

## 4. Measurement on one live session

Same host (`7qtrjvknsy`, `Linux 7.0.0-38-generic`, 2 vCPU, ext4), one release build
(`tracejit` sha256 `4a7eff8aefae72c2135e9521c64c78f561b6fe124f7be0a48140284c5c515b15`), the workload in
`workload.c` (allocation-free, clock-free, 64 KiB in, 16 MiB out), one fixed environment of six
entries plus the tcache knob `GLIBC_TUNABLES` (seven in total, `measure.py:55-63`), `--admission
always`, stdin `/dev/null`. Four sessions in the
order **off, on, on, off**, each with a fresh cache and a fresh workspace, one cold invocation and
**25 hits** with the destination left exactly where the previous invocation published it. 50 hits
per arm. Every hit reported `Reused`, and every hit's output digest equalled the expected bytes.

**Not re-measured after the fourth review.** The two production edits added then put `O_NONBLOCK`
on the comparison open and keep the fallback's own path in the failed-fallback error. The first is
an open flag the kernel ignores for a regular file, and the second only builds an error on a
restore that already failed, so neither changes the work a successful hit does; but no session was
run on this head, so these figures describe the build above, not this commit.

| session | arm | hits | median hit ms | median restore ms | restore share | elided | inode preserved |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `off-1` | off | 25 | 30.004 | 28.424 | 0.9513 | 0/25 | 0/25 |
| `on-1` | on | 25 | 7.111 | 5.597 | 0.7851 | 25/25 | 25/25 |
| `on-2` | on | 25 | 7.163 | 5.629 | 0.7834 | 25/25 | 25/25 |
| `off-2` | off | 25 | 29.411 | 27.886 | 0.9499 | 0/25 | 0/25 |

| arm | n | median hit ms | median restore ms | median restore share | hit CV | share CV |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 50 | **29.423** | **27.902** | **0.9499** | 16.58 % | 2.02 % |
| on | 50 | **7.120** | **5.604** | **0.7842** | 16.08 % | 4.61 % |

Every "median" above is the median of the per-sample values. The **restore share** is the median of
the per-sample ratios `cas_restore_ns / runtime_ns`, not the ratio of the two medians (that ratio is
`5.604 / 7.120 = 0.7871` on, `27.902 / 29.423 = 0.9483` off).

**The before/after, and its noise.** The median hit falls from 29.423 ms to 7.120 ms: **22.303 ms**,
75.8 % of the before value, on this session. The same saving computed on the restore region is
**22.298 ms** (`27.902 − 5.604`); the two figures differ because they are two different median
differences of the same data, and both are reported here so neither stands alone. The sign holds in
both orderings — the paired session differences are 22.893 ms (`off-1` vs `on-1`) and 22.248 ms
(`off-2` vs `on-2`) — so it is not drift. The restore share falls from 0.9499 to 0.7842.

**The comparison cost as a share of the restore it replaces.** The on arm's restore region is the
comparison: a `stat` of the CAS object, one `open`, an `fstat`, the full read + BLAKE3, `set_times`,
a second `fstat`, and the publication checks. Its median is 5.604 ms against the 27.902 ms the
default path spends restoring: **20.08 %** (`5.604 / 27.902`). TJ-EXP-002 estimated 4.9 % from a
bare read without a hash, and the hash is the difference: 16.78 MB in 5.604 ms is about 2.99 GB/s
including BLAKE3.

The noise is in the hit total, not in the share. Hit CV is 16.58 % without the flag and 16.08 % with
it, on a 2-vCPU shared container; the hit range was 25.329–55.854 ms off and 5.966–13.213 ms on. The
**difference** is 22.3 ms against a within-arm spread of 0.593 ms between the two off session
medians and 0.052 ms between the two on session medians, so it is far outside the noise. Direct
(untraced) runs of the same workload timed through the shell gave a median of 9.956 ms with a CV of
78 % and one 46 ms excursion (measured in the first revision of this record), so this host cannot
resolve small differences in a 16 MiB write path; it can resolve a 22 ms change on a ~29 ms hit.

**What the numbers do not say.** The elision does not make the hit free: 7.120 ms remains, of which
the median guard validation is ~1.07–1.08 ms on both arms and the comparison read plus hash is most
of the rest. On a smaller output the ratio is worse and the elision is worth less; on an output whose
destination is not in the page cache it is worth less again. All of that is inside the measurement,
not outside it.

## 5. Tests

Every test below passes. `cargo test -p tracejit-cache --lib` → 73 passed; `cargo test --workspace`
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
| `a_destination_swapped_for_a_fifo_is_refused_without_waiting` | a FIFO takes the destination after the match → the comparison answers `NotApplicable` within a 10 s timeout instead of waiting in `open`, because the comparison open carries `O_NONBLOCK` and the `fstat` that follows refuses the FIFO. This is the assertion that fails, on the timeout, when `O_NONBLOCK` is removed |
| `the_comparison_refuses_a_destination_of_a_different_size` | one byte more than the CAS object's length → `NotApplicable`, before any read |
| `the_comparison_refuses_a_sparse_destination_of_the_recorded_size` | same length and recorded `mtime`, `st_blocks == 0` → `NotApplicable`, so the block-count rule is what refuses it |
| `a_recorded_deletion_is_never_elided` | a `Deleted` artifact → `NotApplicable`, and end to end `elided == 0`, `compared == 0`, `materialized == 1`, the path stays absent |
| `a_failed_fallback_puts_back_the_timestamps_the_elision_applied` | two matches; the second's recorded `atime` is before the Unix epoch so its elision fails and the full restore cannot stage it either → the call is an `OutputPrecondition` naming both failures, the first destination carries the `atime` it had before the comparison read and the recorded `mtime`, the second carries its pre-read `atime`, and both keep the recorded bytes |
| `a_failed_fallback_keeps_the_class_it_failed_with` | `elision_fallback_failure` called directly: a refused fallback → `OutputPrecondition` naming both failures and the put-back; an I/O fallback → `RestorationRollback` naming the path, the fallback's source and the failed put-back. This is the assertion that fails when the mapping is reverted to always build an `OutputPrecondition` |
| `a_refused_fallback_names_the_path_the_fallback_refused` | `elision_fallback_failure` given an elided output `work/out.bin` and a fallback refusal at `work/removed.bin` → the `OutputPrecondition` returned names `work/removed.bin`, the path the fallback refused, not the elided one, and the reason names both failures. Core decides fatality from this path, so this is the assertion that fails when the arm keeps the elided path (B6) |
| `the_elided_name_must_still_name_the_descriptor_that_was_read` | a match whose name is moved aside after the open and replaced by a **different inode** with the same bytes, mode and `mtime` → `apply_elided_post_state` fails, and the reason is asserted to name **both** inodes (`names inode D:I … staged d:i`), so the test pins the inode check, not just the variant. This is the assertion that fails when the name-to-inode check is relaxed to `None` |
| `the_digest_is_read_from_the_descriptor_not_from_the_name` | the name is moved aside after the open and a **same-size** (19-byte) replacement with the recorded mode and `mtime` takes it. The test first asserts that the replacement passes every stat check (`post_state_mismatch` is `None`, `mtime` equal), so a read through the name would reach the digest and answer `Differs`; `compare_open_destination` must still answer `Identical` from the descriptor. This is the assertion that fails if the digest is read through the path |
| `the_comparison_read_refuses_a_destination_that_grows_past_its_recorded_size` | `hash_descriptor` with a limit below the file's length → `InvalidData` ("grew past"); at exactly the recorded length → `Ok`. This is the assertion that fails when the growth guard is deleted |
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
   destination open can change bytes after the digest read, for as long as it holds that inode. No
   check on the elided path closes it. The remedy is the default restore, which publishes a new
   inode. A second read is not one, although it is cheap by this record's own numbers (5.604 ms
   against a 27.902 ms restore): the writer keeps its descriptor and can write again after the
   second read.
3. **`ctime`- and inode-sensitive workloads.** The rule refuses the elision when *this* record
   observes the path, but a *different* record's later observation is covered only by the argument
   in §2, not by a test on a two-command chain. Building that chain is the obvious next experiment.
4. **The `e` of a general session.** TJ-EXP-002 measured `e = 1` only on a benign repeated run. A
   rebuild session still has `e = 0`, and the elision then pays the comparison read (5.604 ms here)
   for nothing. The flag stays off by default for that reason.
5. **A hard kill during the timestamp re-application.** The timestamps are re-applied to every
   match before the materialized set writes its restore intent, so a `SIGKILL` in that loop leaves
   part of the set carrying the recorded timestamps with no marker for the next run. Every such
   destination already holds the recorded bytes, so no stale content can be served; the residue is
   its `atime` and `ctime`. A kill inside the fallback or the materialized set is covered by their
   intent. Recording an intent for the elided outputs as well is a design change, so this is a
   known limit, not a fix.
6. **`st_blocks`.** The dense-allocation check uses the destination's `st_blksize`. On a filesystem
   with delayed allocation or compression it can refuse the elision (safe) or, in principle,
   over-accept. Only ext4 was measured.
7. **`user.*` extended attributes** are not removed by the default restore and not detected by this
   comparison, so a destination that carries one keeps it either way. Named in §2 as a difference
   from a *fresh* inode, not as something the elision makes worse.
8. **The second blocking open, on the shared path (N10, half fixed).** The comparison open carries
   `O_NONBLOCK` (`crates/tracejit-cache/src/lib.rs:2152-2168`), so a destination swapped for a FIFO
   after `validate_output_precondition` is refused by the `fstat` instead of waited on. The
   validation open itself (`:1822-1829`) is shared with the default path and still opens the
   destination write-only after an `lstat` that refuses a non-regular file; a FIFO swapped in
   between that `lstat` and that `open` still blocks, on both paths. It is named here, not fixed.
