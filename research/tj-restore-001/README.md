# TJ-RESTORE-001 — elide the restore when the destination already matches

| field | value |
| --- | --- |
| branch | `feature/tj-restore-001-elide-identical-restore` |
| base | `ed18578` (`main`; nothing on `main` touched, nothing merged) |
| starts from | `research/tj-exp-002-live-session` at `231580313b52d62623b32391ce35f8f3043fccc2`, `research/b1-reuse-hypotheses` (H2, §5) |
| product change | `crates/tracejit-cache`, `crates/tracejit-core`, `crates/tracejit-cli` |
| opt-in | `--elide-identical-restore`, default off |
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
materializes the rest, and then re-applies the recorded timestamps to the elided ones instead of
rewriting them.

Nothing else changes: the guard pass, the precondition and inspection checks, the admission policy,
the permission model, the sandbox and the cache key are untouched, and every elided output went
through the same `validate_output_precondition` and `validate_destination_inspection` as a restored
one.

## 2. The soundness argument

**Claim.** For an output `o` of kind `File`, if the destination `d` at the moment of the restore
satisfies the comparison `C` below, then leaving `d` in place and re-applying the record's
timestamps leaves the workspace in the recorded post-state `P` in every field `P` names, which is
what the restore would do.

**`P` is exactly what the artifact stores.** `OutputArtifact` records: content digest `h`; permission
bits `m = st_mode & 0o7777`; type (must be `S_IFREG` for version 3); `uid`; `gid`; access time `a`;
modification time `t`. It records **no size, no inode, no `ctime`, no block count**.

**`C` — the fields that must match, and why each one is enough:**

| field | compared | why |
| --- | --- | --- |
| content | BLAKE3 of the **whole** destination equals `h` | the only sound content test; `(size, mtime)` cannot see a same-size rewrite with a restored mtime (regression below) |
| type | `is_file()` and `st_mode & S_IFMT == S_IFREG == recorded` | the restore publishes a regular file |
| permission bits | `st_mode & 0o7777 == m` | the restore sets exactly `m` |
| uid, gid | `== recorded` | the restore chowns to exactly these |
| link count | `== 1` | the restore's staged inode and its publication check require `nlink == 1` |
| size | `==` the **CAS object's length** | the record stores no size; the artifact *is* those bytes, so the object's length is the recorded size. This also bounds the comparison read: it can never read more bytes than the restore would read *and* write |
| block allocation | `st_blocks * 512 == ceil(size / st_blksize) * st_blksize` | a restore publishes a densely written fresh inode; a sparse or preallocated destination would publish a different `st_blocks`, which a guarded `stat` compares |
| mtime | `== t` | `t` is a fixpoint of this implementation (TJ-EXP-002 §3.2) and the restore sets it |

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

**The rule that follows from that, and is implemented:** if this record itself observes the
destination's metadata through a guard (`FileMetadata` or `DirectoryOpened` on the same path), that
output is **never** elided. Such an observation includes `ctime` and the inode number, and the
elision cannot reproduce them. It is restored. This is `RestorePolicy::observed_metadata_paths`,
computed in `tracejit-core` from `candidate.guards`, and only when the flag is on.

**The remaining fallback rules, all fail-closed to the restore:**

1. **The timestamps cannot be re-applied.** If `set_times` or the timestamp re-check fails, the
   comparison is rejected and the file is restored in full. This is the `ctime` policy in
   operational form: the elision must *advance* `ctime` (leaving the old one would be a state
   neither a native write nor a restore produces), and if it cannot, it does not happen.
2. **Any probe fails.** A read error, a missing CAS object or a `stat` error is `NotApplicable`,
   which materializes the file from verified bytes.
3. **The destination is a different size from the artifact.** Refused before any read: this is the
   case where reading the destination would cost more than restoring it.
4. **The destination is sparse or preallocated, not a regular single-link file with the recorded
   owner and mode, or its `mtime` differs.**
5. **`OutputKind::Deleted`.** A recorded deletion is always applied.
6. **ACL / `security.capability` / immutable-append flags.** These refuse the whole hit before the
   decision, as they do today; they are not a class the elision makes worse.

**Where the argument fails, stated plainly.** The elided post-state is *not* byte-identical to the
restored one in inode identity and `ctime`, and no comparison can make it so. A workload that treats
"the output inode changed" as evidence that the command ran, or that compares the `ctime` ordering of
two output files (one elided, one restored), can observe the difference. That is why the feature is
opt-in, per file, and reported (`elided_outputs`), and why this record makes no claim that the two
paths are indistinguishable to such a program: it claims they are indistinguishable in every field
the artifact records and every field a cache record compares, in the direction that cannot produce a
stale pass. The `atime` value is observable only until the next read of the file (`relatime`), on
both paths alike.

## 3. Economics, per file

The record stores no size, so the only sound content test is a full read. Two things keep it cheap
and accounted for:

* the read is **bounded by the recorded size**, taken from the CAS object with one `stat`, and a
  destination of a different size is refused without reading it;
* the read replaces work the restore would do anyway — the restore reads the same bytes from the CAS
  and writes them to the destination, plus two `fsync`s, a rename, a backup link and a verification
  pass. The comparison is one pass where the restore is two passes and a barrier.

The comparison cost is measured below (6.139 ms of a 16 MiB output, hash included) and the restore it
replaced was 30.192 ms. The elision's whole cost sits inside `Cache::restore_outputs`, which is the
region `cas_restore_ns` has always timed: no phase boundary moved, and no work is counted outside the
hit.

## 4. Measurement on one live session

Same host (`7qtrjvknsy`, `Linux 7.0.0-38-generic`, 2 vCPU, ext4), one release build
(`tracejit` sha256 `c161863f0c832843d1812a9992ff5d9b9553a8b4248e53e2c6627b4beec5094c`), the workload in
`workload.c` (allocation-free, clock-free, 64 KiB in, 16 MiB out), one fixed seven-entry
environment plus `GLIBC_TUNABLES`, `--admission always`, stdin `/dev/null`. Four sessions in the
order **off, on, on, off**, each with a fresh cache and a fresh workspace, one cold invocation and
**25 hits** with the destination left exactly where the previous invocation published it. 50 hits
per arm. Every hit reported `Reused`, and every hit's output digest equalled the expected bytes.

| session | arm | hits | median hit ms | median restore ms | restore share | elided | inode preserved |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `off-1` | off | 25 | 32.266 | 30.745 | 0.9487 | 0/25 | 0/25 |
| `on-1` | on | 25 | 8.128 | 6.433 | 0.7834 | 25/25 | 25/25 |
| `on-2` | on | 25 | 7.782 | 5.978 | 0.7782 | 25/25 | 25/25 |
| `off-2` | off | 25 | 31.541 | 29.297 | 0.9493 | 0/25 | 0/25 |

| arm | n | median hit ms | median restore ms | median restore share | hit CV | share CV |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 50 | **31.739** | **30.192** | **0.9490** | 13.11 % | 2.92 % |
| on | 50 | **7.867** | **6.139** | **0.7811** | 27.73 % | 5.74 % |

**The before/after, and its noise.** The median hit falls from 31.739 ms to 7.867 ms, a fall of
23.872 ms (75.2 % of the before value) on this session. The sign holds in both orderings: 32.266 →
8.128 ms and 7.782 → 31.541 ms, so the difference is not drift. The restore share falls from 0.9490
to 0.7811: the restore is no longer 95 % of the hit because what remains of the hit is the guard
pass (median 1.1 ms on both arms) and the comparison itself, which *is* the restore work now.

The noise is in the hit total, not in the share. Hit CV is 13.11 % without the flag and 27.73 % with
it, on a 2-vCPU shared container; the *difference* between the arms is 23.9 ms against a within-arm
spread of 1–2 ms between session medians, so it is far outside the noise. Direct (untraced) runs of
the same workload timed through the shell gave a median of 9.956 ms with a CV of 78 % and one 46 ms
excursion, so this host cannot resolve small differences in a 16 MiB write path; it can resolve a
24 ms change on a ~31 ms hit.

**What the numbers do not say.** The elision does not make the hit free: 7.867 ms remains, of which
the median guard validation is ~1.1 ms and the comparison read plus hash is most of the rest
(6.139 ms median restore region for 16.78 MB, i.e. about 2.7 GB/s including BLAKE3). The comparison
is 20 % of the restore it replaces here; TJ-EXP-002 estimated 4.9 % from a bare read without a
hash, and the hash is the difference. On a smaller output the ratio is worse and the elision is
worth less; on an output whose destination is not in the page cache it is worth less again. All of
that is inside the measurement, not outside it.

## 5. Tests

Added (all pass; `cargo test -p tracejit-cache --lib` 59 passed, `linux_integration` target 98
tests where this one passes):

| test | asserts |
| --- | --- |
| `tests::an_output_that_already_matches_the_recorded_post_state_is_not_rewritten` | `elided == 1`, `compared == 1`, `materialized == 0`, the inode is unchanged, bytes unchanged, `mtime` equals the record, and a deliberately moved `atime` is re-applied from the record (not compared), no restore intent left |
| `tests::a_destination_whose_permission_bits_differ_is_restored` | one differing field (`chmod 0600`) → `elided == 0`, `materialized == 1`, new inode, recorded mode restored |
| `tests::a_same_size_destination_with_different_content_is_restored` | same size **and** `mtime` put back by hand → the full read is paid (`compared == 1`), `elided == 0`, recorded bytes restored |
| `tests::a_destination_whose_modification_time_differs_is_restored` | the timestamp rule forbids the skip → restored, recorded `mtime` restored |
| `tests::an_output_the_record_observes_the_metadata_of_is_never_elided` | everything matches, but the record guards the path's metadata → `elided == 0`, `compared == 0`, new inode |
| `tests::without_the_opt_in_an_identical_destination_is_rewritten_as_before` | `RestorePolicy::default()` → `elided == 0`, `compared == 0`, `materialized == 1`, the inode changes, bytes and both timestamps equal the record |
| `linux_integration::the_restore_elision_is_opt_in_and_skips_only_an_identical_destination` | end to end, flag off: `Reused`, new inode, `elided_outputs == 0`; flag on: `Reused`, same inode, same bytes, `elided_outputs == 1` |

No existing test was changed to pass, and no correctness suite was touched. The 31 existing
`restore_outputs` call sites in the cache's own tests now pass `RestorePolicy::default()`, which is
the pre-change behaviour verbatim.

## 6. Reproduce

```bash
cargo build --release --workspace
python3 research/tj-restore-001/measure.py
```

The script builds `workload.c` with `cc`, creates and removes its own per-session caches and
workspaces under `.tjrestore001/` (git-ignored, on the ext4 workspace volume — `/tmp` here is
overlayfs and the output-filesystem allowlist refuses it), and writes `session.json` with every
sample.

## 7. What remains unknown

1. **One workload family, one host, one filesystem, 2 vCPU.** No claim about compilers, build
   systems, outputs larger than 16 MiB, or a destination that is not in the page cache.
2. **`ctime`- and inode-sensitive workloads.** The rule refuses the elision when *this* record
   guards the path, but a *different* record's later observation is covered only by the argument in
   §2, not by a test on a two-command chain. Building that chain is the obvious next experiment.
3. **The `e` of a general session.** TJ-EXP-002 measured `e = 1` only on a benign repeated run. A
   rebuild session still has `e = 0`, and the elision then pays the comparison read (6.139 ms here)
   for nothing. The flag stays off by default for that reason.
4. **`st_blocks`.** The dense-allocation check uses the destination's `st_blksize`. On a filesystem
   with delayed allocation or compression it can refuse the elision (safe) or, in principle,
   over-accept. Only ext4 was measured.
