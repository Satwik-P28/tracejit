# TJ-RESTORE-001 — independent review of PR #91

| field | value |
| --- | --- |
| subject | `Satwik-P28/tracejit#91`, branch `feature/tj-restore-001-elide-identical-restore` |
| head reviewed | `a17c4121822d0b46edb16f66b5407427a454224c` |
| base | `ed18578` (`main`) |
| reviewer branch | `review/tj-restore-001`, created from `ed18578` |
| mode | read only: no file of the PR branch changed, `main` not touched |
| verdict | **ACCEPT WITH CHANGES** — two blocking findings |

## 0. What I did

I read the whole diff against `ed18578` (`crates/tracejit-cache`, `crates/tracejit-core`,
`crates/tracejit-cli`, the integration test, `PROJECT_STATE.md`, `.gitignore`,
`research/tj-restore-001/*`). I read the guard enum and the `FileFingerprint` comparison it uses, the
restore transaction, the output capture, the core hit path and its error mapping. I recomputed every
number in `README.md` §4 from `research/tj-restore-001/session.json`. I verified the moved restore
body by diffing the two function bodies textually.

I did **not** run anything: this host has no Rust toolchain (`cargo` is absent), so the claim that
`cargo test --workspace` is green is not reproduced here. What I could check about the test evidence
is in §3.

## 1. Fields and fallback paths against the code

### 1.1 Fields

`OutputArtifact` names `path`, `kind`, `content`, `unix_mode`, `unix_file_type`, `permission`,
`unix_uid`, `unix_gid`, `unix_accessed_ns`, `unix_modified_ns`, `artifact_version`,
`allows_create` (`crates/tracejit-cache/src/lib.rs:51-72`). For a `File` output the comparison at
`crates/tracejit-cache/src/lib.rs:1153-1252` tests all of them that are post-state:

| field | compared? | note |
| --- | --- | --- |
| `content` | yes | whole-file BLAKE3, `lib.rs:1248` |
| `unix_mode` | yes | `0o7777` mask, `lib.rs:1212-1217` |
| `unix_file_type` | yes | must equal `S_IFREG`, `lib.rs:1205-1211` |
| `unix_uid`, `unix_gid` | yes | `lib.rs:1212-1217` |
| `unix_modified_ns` | yes | `lib.rs:1241-1243` |
| `unix_accessed_ns` | not compared, re-applied then verified | `lib.rs:2104-2136` |
| `kind` | yes | non-`File` returns `NotApplicable`, `lib.rs:1158-1161` |
| `artifact_version` | **no** | see N7 |
| `permission` | no | `restore_materialized` does not replay it either, so no disagreement |
| `allows_create` | no | not a post-state field; an absent destination is `NotApplicable` |

Beyond the artifact, the comparison also requires `nlink == 1`, the size from the CAS object and a
dense `st_blocks` (`lib.rs:1212-1239`), which the restore's publication check requires as well.

So: no field the artifact names is left unenforced on the elided path, except the version gate.

### 1.2 Fallback paths

1. **Timestamp re-application fails.** `apply_elided_post_state` returns the error, and the file is
   restored in full (`lib.rs:800-804`). Fail-closed per file, but see **B2** for what happens when
   that restore also fails.
2. **A probe fails.** Every `Err` in the comparison is `NotApplicable` (`lib.rs:1173-1180`,
   `1218-1252`), which materializes. Correct.
3. **Size unknown or different.** The CAS object supplies the size; a missing object or a different
   size is `NotApplicable` (`lib.rs:1183-1191`, `1225-1227`). Correct, and fail-closed on a pruned
   object.
4. **Sparse or preallocated, wrong owner/mode, wrong `mtime`.** `NotApplicable`. Correct.
5. **`OutputKind::Deleted`.** Always materialized (`lib.rs:1158-1161`). Correct.
6. **ACL / capability / inode flags.** Refused for the whole hit before the decision
   (`lib.rs:4761-4790`), unchanged. Correct.

Two paths disagree with the README:

* **B1** — content is compared on one open and published through another; a write between them is
  delivered as the hit.
* **B2** — the elision loop is outside the restore transaction, so a failure in a fallback leaves
  earlier elisions applied and never rolled back.

## 2. Blocking findings

### B1. The digest and the publication are not bound to one file description

`destination_matches_post_state` hashes `File::open(&output.path)`
(`crates/tracejit-cache/src/lib.rs:1248`, `:2084-2095`). `apply_elided_post_state` then opens
`&output.path` **again** (`:2104-2110`) and sets the timestamps on whatever that second open
resolves to. The final check passes `staged: None` and `backup: None`
(`:2113`), so it checks type, mode, uid, gid, `nlink` and the xattr refusals (`:4602-4710`) after
`verify_elided_timestamps` checked the times — but **not content and not the inode**.

Concrete input: a second process holds `output.bin` open `O_WRONLY` (opened before the hit) and
writes at any point between the digest read and `set_times`. The hit delivers those bytes and still
returns `Reused`; the report says nothing about it. With the flag off the same writer is harmless:
the restore's `rename` publishes the staged inode (`:818-956`), so the writer's descriptor stays on
the unlinked backup and the destination keeps the record's bytes.

This is a difference in **content**, a field the artifact names, so it is inside the claim that
`README.md:36-38` makes, not only inside the disclosed inode/`ctime` gap (`README.md:98-105`). The
window is not small: the hash read is 6.139 ms median for 16 MiB (`session.json`) against a 1.1 ms
guard pass, and a byte hashed early is exposed for almost all of it.

The existing project residual is "a mutation after the surviving validation pass serves stale bytes"
(`PROJECT_STATE.md`). This case fits that category, but it changes two things it does not mention:
the *destination* becomes a validated input, and the window grows from one guard pass to the whole
comparison read. That must be stated where a reader of this record will see it.

Required: open the destination once, `fstat` it, hash that descriptor, `set_times` on that
descriptor, `fstat` again (this removes the second path resolution and the swap-under-the-name case);
and add the residual to `README.md` §2 "Where the argument fails" and to the `--elide-identical-restore`
help text. A single-fd change does not close the race, because an already-open writer can still
write; the disclosure is the part that must not be missing.

### B2. A failed fallback leaves the workspace partially applied

`restore_outputs` splits the output set into one transaction (`restore_materialized(&remaining)`,
`lib.rs:795`) and a loop over the elided outputs (`:796-806`). In the loop, a failure calls
`restore_materialized` for that single output (`:801`) and propagates the error if it fails. When it
does fail, every elided output **already** processed keeps its re-applied timestamps and is never
rolled back, and no restore intent covers it (the elision writes none).

`restore_materialized`'s own doc comment, carried unchanged from `main`
(`lib.rs:818-825`), promises "a failure ... rolls the already-applied outputs back ... so the caller
observes either the fully restored workspace or the one it started with". `PROJECT_STATE.md` and
`scripts/phase_k4_restore_fault.sh` assert the same for the default path. `README.md:29` says
"Nothing else changes", and fallback rule 1 (`README.md:84-87`) says the file "is restored in full"
without saying what happens if that restore also fails. On the opt-in path the invariant is false
across the output set.

Reachable without a test hook: `set_times` fails with `EPERM` on a destination whose owner is not the
runner while its recorded `uid` matches the file (the comparison only compares `uid`), or `EROFS`
after a remount; the single-output fallback then fails in `stage_output` for the same reason. With
`TRACEJIT_TEST_RESTORE_FAIL_PATH` it is reproducible immediately. The failure is usually masked
because core turns `OutputPrecondition` into a retrace and re-executes
(`crates/tracejit-core/src/lib.rs:809-828`); it is not masked when the retrace fails too, and the
pinned property is false in between.

Required: record each elided output's pre-hit `atime`/`mtime` before touching it and put them back if
a later step fails, **or** state this exception in `README.md` §1/§2, in the `restore_materialized`
doc comment and in `PROJECT_STATE.md`.

## 3. Non-blocking findings

* **N1 — the guard-path exclusion cannot change an outcome and is justified by an argument that also
  condemns the restore.** `crates/tracejit-core/src/lib.rs:708-722` builds `observed_metadata_paths`
  from `FileMetadata` and `DirectoryOpened` guards, and `lib.rs:1162-1170` refuses to elide those
  paths. A record whose own `FileMetadata` guard names its output path can never hit anyway: the
  fingerprint includes `changed_ns` (`crates/tracejit-guards/src/lib.rs:291-316`) and the guard
  compares the whole struct (`:790-822`), while the native run already moved that inode's `ctime`,
  and the elision moves it again with `set_times`. So the rule costs one vector allocation per
  guarded hit and buys nothing. Keep it if it is cheap insurance, but `README.md:76-80` presents it
  as load-bearing ("The rule that follows from that, and is implemented"), which is not what the code
  shows. Two further points: it matches `PathBuf`s by exact equality, which nothing documents, and it
  names two guard types while `SymlinkMetadata`, `DirectoryEnumerated`, `FilesystemStats` and
  `InheritedStream` also carry a `FileFingerprint` (`guards lib:60-160`). Correctness is unaffected
  because those paths are directory paths or are refused by `validate_output_precondition`.
* **N2 — test coverage of the comparison is partial.** Removing the whole comparison breaks four of
  the six new unit tests (`lib.rs:3748-3940`), so the tests are not decorative (see §5). But there is
  no test for `uid`, `gid`, `nlink != 1`, a non-regular type, a size mismatch, a sparse `st_blocks`, a
  `Deleted` output, a missing CAS object, or the **apply-failure fallback of B2**. Any of those checks
  can be deleted and the suite stays green. There is also no test that runs one record through both
  policies and compares the delivered metadata field by field; the unit test checks inode, `atime`,
  `mtime` and bytes, the integration test checks inode and bytes only. That is the test that would
  pin the equivalence claim.
* **N3 — the two headline deltas are different statistics.** `23.872 ms` is the difference of the two
  *hit* medians (`README.md:146`); the difference of the two *restore-region* medians is
  `30.192 − 6.139 = 24.053 ms`. The residual differs by 0.18 ms (1.547 off, 1.728 on), well inside
  the arm noise, so nothing is wrong — but the "saved" figure and the "20 %" figure come from two
  independent median estimates and should be reported together. The `20 %` itself is right:
  `6.139 / 30.192 = 20.33 %`, and 16.78 MB in 6.139 ms (2.73 GB/s including BLAKE3) is plausible.
  The share column is the median of per-sample ratios, not the ratio of medians
  (`6.139 / 7.867 = 0.7803` vs the stated `0.7811`); state the method once.
* **N4 — `RestoreOutcome::compared` does not mean what its doc comment says.** `lib.rs:98-99`:
  "Outputs whose content was read in full and hashed for the comparison". `NotApplicable` is not
  counted (`:779-789`), including the case where a read was attempted and failed. The README §5 table
  uses the counter as evidence that "the full read is paid", so the name should mean "entered the
  content comparison" or the doc should say what it excludes.
* **N5 — the CLI help describes a different rule from the one implemented.**
  `crates/tracejit-cli/src/main.rs:75-82` says "a file whose `ctime` this record itself observed ...
  is restored as usual". The code matches a path against two guard variants; it does not test what was
  observed. Say what the code does, or drop the sentence (see N1).
* **N6 — `elided_outputs` is not visible outside the phase block.** It is emitted only with
  `TRACEJIT_PHASE_TIMING` (`crates/tracejit-core/src/lib.rs:289-296`, `:732-733`), and `--json` does
  not carry it (the new integration test reads the phase file). `README.md:102` says the feature "is
  ... reported (`elided_outputs`)", which reads as always. Say "in the phase block".
* **N7 — the elision bypasses the artifact-version and shape gates.** `stage_output` refuses a
  non-current artifact and calls `validate_artifact_shape` (`lib.rs:1046-1056`, `:1632-1661`); an
  elided output reaches neither. Not reachable from a record TraceJIT wrote (a legacy artifact has
  `unix_file_type: None` or a whole-`st_mode` `unix_mode`, so the comparison answers
  `NotApplicable`), but a hand-made record with `artifact_version: 2` and version-3 fields would be
  elided where `main` retraces. Call `validate_artifact_shape` from the comparison, or record the
  invariant.

## 4. Attack on the equivalence claim

I looked for an input where the elided workspace differs from the full restore in a way a downstream
user can observe, beyond inode and `ctime`. Three exist; none is a field the artifact names.

1. **Birth time (`statx` `STATX_BTIME`).** The elision keeps the destination's birth time; the restore
   publishes a new inode and therefore a new one. `btime` is set by neither path and recorded by
   neither, and `FileFingerprint` does not compare it (`guards lib:291-316`). Observable with
   `statx` or `stat -c %w`. Same class as `ctime`, but it is a third field and the record does not
   name it.
2. **`user.*` extended attributes on the destination.** `validate_destination_inspection` and
   `verify_published_metadata` refuse only `system.posix_acl_access`, `security.capability` and the
   immutable/append-only flag (`lib.rs:4682-4700`, and at capture `:1574-1591`). A `user.foo` on the
   destination survives the elision and is dropped by the restore, which publishes a fresh inode from
   the CAS. A downstream `getfattr` sees the difference.
3. **The parent directory's `mtime`/`ctime`.** The restore creates a temp file, a backup namespace
   and renames, which moves them; the elision does not touch the directory. Observable with `stat` on
   the directory, and guard-visible because `FileFingerprint` compares both fields. Here the elision
   is *closer* to a native run than the restore is, so it cannot produce a stale pass; it is still a
   difference between the arms that the record does not mention.

I could **not** construct an input where the elided file differs from the restore in a field the
artifact names — content, mode, type, uid, gid, link count, size, block count, `mtime`, `atime` — with
one exception: B1, where a concurrent writer changes the content between the digest and the
publication. I could also not construct a stale guard pass that the restore would have refused: the
one field the elision preserves and the restore destroys is the inode, and every guard that compares
an inode also compares `ctime`, which both paths move. The single-command-to-two-command chain that
would test this is the author's own §7.2 and is still unbuilt.

Items 1 and 2 belong in the disclosure list at `README.md:98-105`; item 3 is worth one sentence
because it explains why a later directory observation is *more* likely to pass after an elision.

## 5. Test evidence

Read, not run (no toolchain on this host).

* Counts: 59 `#[test]` in `crates/tracejit-cache/src/lib.rs`, 98 `#[test]` at the start of a line in
  `crates/tracejit-cli/tests/linux_integration.rs`. That matches the claimed 59 and 98. It does not
  prove they pass.
* Would the new tests fail if the comparison were removed? Four of the six would: a mode mismatch, a
  same-size content mismatch with a restored `mtime`, an `mtime` mismatch, and the
  observed-metadata exclusion all assert `elided == 0` and `materialized == 1`
  (`lib.rs:3795-3822`, `:3824-3851`, `:3853-3880`, `:3882-3908`). The identical-destination test
  would pass, by design. The default-off test (`:3910-3940`) does not exercise the comparison at all;
  it pins that the off path still rewrites. So removing any one of the four checks is caught, and
  removing the whole comparison is caught.
* No test is weakened, skipped or `#[ignore]`d. `git diff` adds no `ignore`. The existing suite only
  gained `RestorePolicy::default()` at 31 call sites, which is the pre-change behaviour. The
  integration test has one `SKIP` branch, `output_filesystem_is_verifiable_for`
  (`tests/linux_integration.rs:6998-7001`, helper at `:7052`), the same guard the neighbouring tests
  use.
* Gaps: N2.

## 6. `main` and the default path

* The flag-off path is the same code in the same order with the same errors.
  `restore_materialized` (`lib.rs:818-958`) is textually identical to `main`'s `restore_outputs` body
  apart from the hoisted empty-check, lock and the two destination validations (which now run in
  `restore_outputs` before the branch, `lib.rs:757-762`) and the extracted `recorded_file_times`
  (`lib.rs:2051-2081`), which returns the same three errors in the same order. I diffed the two
  bodies to confirm this.
* `RestorePolicy::default()` runs `restore_materialized(outputs)` and reports
  `elided: 0, compared: 0, materialized: len` (`lib.rs:764-771`). `phases.elided_outputs` stays 0.
* No guard, admission rule, permission check, sandbox, cache key or output-artifact change. New
  `PhaseTimings::elided_outputs` carries `#[serde(default)]` (`core:289-296`).
* Behaviour that did move, for every caller and not only the opt-in one: `RunOptions` gained a public
  field (`core:64-70`) and `Cache::restore_outputs` changed signature
  (`lib.rs:740-744`). Both are source-breaking for an out-of-tree struct literal or caller. The only
  production call site is `core:723`; the 31 test call sites are updated. Acceptable for a 0.x crate,
  but worth naming in the PR.

## 7. Does the measurement support the claim?

Recomputed from `session.json` (identical binary hash `c161863f…`, order `off-1, on-1, on-2, off-2`,
25 hits per session, 16 777 216-byte output):

| arm | n | hit median | restore median | share median | hit CV | elided | inode kept |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| off | 50 | 31.739 ms | 30.192 ms | 0.9490 | 13.11 % | 0/50 | 0/50 |
| on | 50 | 7.867 ms | 6.139 ms | 0.7811 | 27.73 % | 50/50 | 50/50 |

Every session median in `README.md` §4 matches the data (32.266 / 8.128 / 7.782 / 31.541 ms; restore
30.745 / 6.433 / 5.978 / 29.297 ms), the per-session guard median is 1.05–1.17 ms as stated, the
sign holds in both orderings, and no sample reported anything but `Reused` with the expected bytes
(the harness raises otherwise). So: **yes for this session**, and **no as a general "per hit" figure**,
which is what the record says too (one 16 MiB output, page-cache-warm, one host, 2 vCPU). The 20 %
figure is measured, not derived, and is correct: `6.139 / 30.192 = 20.33 %`. The caveat is N3: 23.872
and 24.053 are two different median differences for the same saving.

## 8. Verdict and required changes

**ACCEPT WITH CHANGES.** The argument holds for every field the artifact names, the default path is
untouched, and the measurement is honest and reproducible from the committed samples. B1 is a real
gap between what the two paths deliver and what the record discloses; B2 is a fallback path that is
not fail-closed over the output set. Neither is expensive to fix.

Blocking:

1. **B1** — bind the digest and the timestamp application to one descriptor, and disclose that the
   destination is now a validated input whose mutation after the read is delivered as a `Reused` hit
   (`crates/tracejit-cache/src/lib.rs:1248`, `:2084-2095`, `:2104-2113`; `README.md:82-105`).
2. **B2** — roll back the timestamps of already-elided outputs when a fallback restore fails, or state
   the exception in the README, the `restore_materialized` doc comment and `PROJECT_STATE.md`
   (`crates/tracejit-cache/src/lib.rs:796-806`, `:818-825`; `README.md:29`, `:84-87`).

Recommended before merge: N1 (correct or drop the exclusion claim), N2 (pin the remaining comparison
fields and add one both-policies metadata test), N3 and N6 (state the statistic and where the counter
is reported), N5 and N7 (help text and the shape gate), and add §4 items 1–2 to the disclosure list.

## 9. Re-review at `7c8864c`

| field | value |
| --- | --- |
| subject | same PR, branch `feature/tj-restore-001-elide-identical-restore` |
| head reviewed | `7c8864cf2f507f38caf5a30d1c7daac3c240a8ea` |
| commits since `a17c412` | `74c0716` (code and tests), `7c8864c` (record only: `PROJECT_STATE.md`, `README.md`, `session.json`) |
| base | `ed18578` (`main`, unchanged) |
| mode | read only: nothing on the PR branch changed, `main` not touched |
| verdict | **ACCEPT WITH CHANGES** — B1 and B2 are closed in the code; two new blocking findings, B3 (the disclosed window is wrong) and B4 (the B1 fix has no test) |

### 9.0 What I did

I read the whole `a17c412..7c8864c` diff (6 files), the new `destination_matches_post_state`,
`open_destination`, `post_state_mismatch`, `hash_descriptor`, `apply_elided_post_state`,
`roll_back_elided_times` and the two error helpers, the changed `restore_outputs` split, the core
hit-path error mapping, the CLI help, the 8 new tests, and the rewritten README and
`PROJECT_STATE.md`. I recomputed every figure in `README.md` §4 from `session.json` with Python.
I checked that the integration test file is byte-identical to the old head and that no removed line
in the diff is a test.

I did **not** run anything: this host still has no Rust toolchain (`cargo` and `rustc` are absent).
The build, the 67 cache tests, the 98 integration tests and the fmt/clippy claims are **not**
reproduced here. I also cannot rebuild the binary, so the link between `session.json` and the source
at this head rests on the committed `binary_sha256`, not on my own build.

### 9.1 B1 — closed in the code

**One descriptor.** `open_destination` opens the destination read-only with `O_NOFOLLOW`
(`crates/tracejit-cache/src/lib.rs:2171-2181`). The first `fstat` is `descriptor.metadata()`
(`:1286`), the field, size and `mtime` checks run on that `Metadata` (`:1291-1316`), the digest is
`hash_descriptor(&descriptor, recorded_size)` (`:1319-1324`), the descriptor is moved into
`PostStateComparison::Identical` (`:1320-1324`), and the timestamps are set through it
(`:2313`), followed by a second `fstat` of the same descriptor (`:2321`) and the field, size and
`mtime` re-checks on that `Metadata` (`:2324-2364`). No path lookup sits between the hash and the
`set_times` any more. That is the fix the finding asked for.

**The name-to-inode check.** `apply_elided_post_state` ends with
`verify_published_metadata(output, Some(file_identity(&metadata)), None)` (`:2370`). That function
re-`lstat`s the path (`:5234`) and, because `staged` is `Some`, refuses when the path's `(device,
inode)` is not the descriptor's (`:5269-5281`). A destination replaced between the open and the check
therefore fails the elision and takes the fallback. A symlink cannot be used (`O_NOFOLLOW` at
`:2177`, plus the `is_file()` refusal at `:5240`), and a second hard link to the same inode is
refused by `nlink == 1` in both stats (`:2223-2226`, `:5247`). The only miss is a swap that happens
after `:5281`; that is the same point-in-time limit as the default path's publication check, which
has the same shape, and it is not new.

**The size bound.** The size comes from the CAS object (`:1272-1276`) and is compared to the
`fstat` (`:2226`). Growth during the read is refused: `hash_descriptor` errors once `total > limit`
(`:2260-2279`, guard at `:2271`). Growth after the read reaches EOF is refused by the size check on
the second `fstat` (`:2226` reached again from `:2353-2364`). A shrink gives fewer bytes, so the
digest cannot match. I see no growth path that both changes the delivered bytes and still produces
`expected_content`.

**The window that remains — the answer to "do delivered bytes differ from the validated bytes?"**
Yes, in one case, and it is wider than the record says:

1. A same-size write through an already-open descriptor that lands **before** `set_times`
   (`:2313`) is undetected: `set_times` writes the recorded `(atime, mtime)` back over the write's
   `mtime`, so the second `fstat` (`:2321`) sees the recorded value and reports nothing. The comment
   above that `fstat` says "a writer that wrote through an already-open descriptor can, and this is
   what reports it" (`:2317-2320`); that is false for this sub-window, because the elision itself
   erases the evidence.
2. A same-size write **after** the second `fstat` is never observed at all. `verify_published_metadata`
   compares mode, owner, link count and inode, not `mtime` or content (`:5234-5281`), and nothing
   re-reads the file. The hit then returns `Reused` and the consumer reads whatever the writer left.

So the surviving exposure lasts **as long as a writer holds that inode open**, including long after
the hit is reported — not "the whole comparison read". The same-inode write cannot be closed
without a second full read or an inode-level lock, and it is the residue B1 always had once the
descriptor was bound. What is wrong at this head is the size of the window in the record, not the
binding.

### 9.2 B2 — closed for soft failures

The split is at `crates/tracejit-cache/src/lib.rs:803-826`; the timestamp application runs over
every match (`:833-841`); an application failure puts every match's timestamps back and restores the
**whole** output set in one `restore_materialized` call (`:842-861`); a failure of the materialized
set puts the timestamps back before returning (`:863-870`). The put-back runs on the same descriptor
(`:2417`), so it cannot land on a replaced name. `restore_materialized` keeps its own rollback for
the set it mutates (`:880-1021`).

The soft-failure exit states are:

| ordering | end state | reported |
| --- | --- | --- |
| all applied, remaining restored | fully reused | `elided = matches`, `materialized = rest` |
| apply fails on match *k* | put-back, then whole set restored | `Reused`, `elided = 0` |
| apply fails, whole set restore fails | set back to its pre-hit state (transaction rollback), matches put back | `OutputPrecondition` naming both failures and the put-back result (`:2426-2447`) |
| remaining restore fails | that transaction rolls itself back, matches put back | the restore's error plus the put-back note (`:2452-2478`) |
| any of the above with a failed put-back | the failed destination keeps re-applied timestamps | the message says so (`:2437-2441`, `:2456-2468`) |

I found no soft-failure ordering where a match keeps re-applied timestamps and the error does not
say it, and no ordering where the put-back is hidden. B2 is closed.

Residuals, none of which reopens it:

* **N8 — the fallback error changes class.** `elision_fallback_failure` always returns
  `OutputPrecondition` (`:2443-2447`). When the fallback itself failed *after* mutating and could not
  roll back, the default path returns `RestorationRollback`, which `tracejit-core` treats as fatal
  (`crates/tracejit-core/src/lib.rs:852`); the elision reports the same failure as an
  `OutputPrecondition`, which core retraces (`:832-855`). So the same underlying failure aborts a
  hit on one path and re-executes the command on the other. The text still names the mutation, and a
  retrace rewrites this record's outputs, so the damage is to the error contract, not to the bytes.
  Related: `with_rollback_note`'s comment says "the restore's own error is kept, so its retrace
  classification does not change" (`:2449-2451`); that is false for its non-`OutputPrecondition`
  arm (`:2463`), which converts the error to `RestorationRollback` and drops the path and `source`.
* **N9 — a hard kill in the apply loop is outside the either/or claim.** The timestamps are applied
  (`:833-841`) before `restore_materialized` writes any intent (`:880-920`). A `SIGKILL` there leaves
  part of the set re-timestamped with no restore-intent marker, so the next run is not forced to
  refuse `HIT`. No stale bytes can be served (every match already holds the recorded content), so
  the residue is `atime`/`ctime` and the missing marker. The doc sentence "It keeps the same
  either/or property by a different means" (`:728-735`) does not cover a kill.
* **N10 — the open now precedes the type check.** The comparison opens the destination (`:1282`) and
  only then looks at its type (`:2201`); the old code `lstat`ed first. `validate_output_precondition`
  (`:1811-1825`) refuses a non-regular destination, so this only matters when the path is swapped to
  a FIFO between that check and the open: `open(O_RDONLY)` on a FIFO blocks instead of falling back.
  `O_NONBLOCK` on the comparison open, or an `lstat` before it, removes the hang.

### 9.3 The tests at this head

`crates/tracejit-cli/tests/linux_integration.rs` is byte-identical to `a17c412` (`git diff
--stat a17c412 7c8864c -- crates/tracejit-cli/tests/` is empty), so no existing test was weakened
there. In `crates/tracejit-cache/src/lib.rs` every removed line of the diff is production code; the
test hunk is additions only (`@@ -3929,6 +4265,278 @@`). The counts are 67 `#[test]` in the cache
crate (was 59) and 98 in the integration file, with no `#[ignore]` in either, which matches
`README.md` §5. The 8 new tests assert what the table in §5 says they assert, and
`a_failed_fallback_puts_back_the_timestamps_the_elision_applied` is a real regression test: the
first destination's `atime` is deliberately not the recorded one (`assert_ne`), so deleting the
put-back fails it.

* **B4 — nothing pins B1's fix.** Replace `Some(file_identity(&metadata))` at `:2370` with `None`
  (the exact old bug), hash `output.path` instead of the descriptor at `:1319`, or delete the
  `total > limit` guard at `:2271`: all 67 tests still pass. `comparison_matches` (`:4272-4279`)
  only inspects the enum the comparison returns, which is decided before `apply_elided_post_state`
  runs; none of the new tests swaps the name after the comparison or calls `hash_descriptor` with a
  file larger than its limit. A fix is small: in the module, take a match, move the name aside and
  put a different file at it, then call `apply_elided_post_state` with a candidate built from the
  descriptor and assert `OutputPrecondition`; and call `hash_descriptor(&file, limit)` on a file of
  `limit + 1` bytes and assert the error. Both reach only module-private functions, so no test hook
  is needed.
* **N11 — the fallback test only covers the stage refusal.** Its fallback fails in `stage_output`
  (`unix_accessed_ns = Some(-1)`, refused by `recorded_file_times` at `:2138-2155`), before the
  fallback transaction renames anything. The mid-apply ordering, where the fallback publishes some
  destinations and then rolls back, is not covered, although `TRACEJIT_TEST_RESTORE_FAIL_PATH`
  already exists to drive it. The claim in `PROJECT_STATE.md` that "The failed-fallback path is
  pinned by a test" is true only for the stage-refusal ordering.

### 9.4 The measurement

Recomputed from `research/tj-restore-001/session.json` (host `7qtrjvknsy`, kernel
`7.0.0-38-generic`, 16 777 216-byte output, order `off-1, on-1, on-2, off-2`, 25 hits each, binary
`ed93143df6b6…`):

| session | arm | hit ms | restore ms | share | elided | inode kept |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `off-1` | off | 28.739 | 27.223 | 0.9473 | 0/25 | 0/25 |
| `on-1` | on | 7.256 | 5.682 | 0.7884 | 25/25 | 25/25 |
| `on-2` | on | 7.739 | 5.392 | 0.7793 | 25/25 | 25/25 |
| `off-2` | off | 29.836 | 27.871 | 0.9495 | 0/25 | 0/25 |

| arm | n | hit median | restore median | share median | hit CV | range |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| off | 50 | 29.093 ms | 27.576 ms | 0.9493 | 20.89 % | 22.863–53.543 ms |
| on | 50 | 7.362 ms | 5.658 ms | 0.7878 | 31.00 % | 5.758–15.836 ms |

Every figure in `README.md` §4 matches the data: both tables, the 21.731 ms hit difference, the
21.918 ms restore difference, the 20.52 % (`5.658 / 27.576`), the two paired differences (21.483 and
22.098 ms), the CVs, the ranges and the binary hash. The previous N3 is closed: the record now
reports both median differences and says they are different statistics. One wording nit stands:
§4 says "one fixed seven-entry environment plus `GLIBC_TUNABLES`", while `measure.py:52-64` has
seven keys *including* `GLIBC_TUNABLES` (six plus the knob). It changes no number.

### 9.5 Judgement: is opt-in enough?

Yes for the flag, once B3 is corrected. Inode identity, `ctime`, `btime`, `user.*` xattrs and the
parent-directory timestamps all follow from not publishing a new inode; the record names every one
of them, and the default path is byte-for-byte the old restore (`restore_outputs` at `:794-801` still
calls `restore_materialized` with the same validations). The same-inode writer window is the one
residual that is a deliberate trade, and it sits inside the class `PROJECT_STATE.md` already
carries. A user who needs "an output whose inode changed" or whose bytes no other process can
overwrite must not turn the flag on, and the record says so.

Before it could ever be default I would require, in order:

1. the destination stops being a validated input: publish by rename, take an inode-level lock, or
   re-hash after `set_times` and compare (the second read costs what the restore costs, so this is a
   product decision, not a patch);
2. the `ctime`/inode divergence becomes a contract: a later guard that fingerprints the path must be
   able to observe that the output was elided, instead of relying on the "insurance" exclusion,
   which cannot change an outcome;
3. a two-command chain test — a downstream consumer that `stat`s or `mtime`-orders the output — which
   `README.md` §7.3 already names as the next experiment;
4. `btime` and `user.*` xattr parity, or a documented refusal for both;
5. the measurement on a second workload family and filesystem (`README.md` §7.1, §7.5), on a
   cold-cache destination and in a rebuild session (§4, §7.4), so the value claim is not one benign
   repeated run.

### 9.6 Verdict

**ACCEPT WITH CHANGES.** B1 is closed: one descriptor, one `fstat` pair, one `set_times`, and a
name-to-inode check that cannot be bypassed except by a swap after the check, which the default path
shares. B2 is closed: every soft failure leaves the set fully reused, fully restored, or back at its
pre-hit timestamps, and both failures and a failed put-back are named in the error. The code answers
the two findings; the record and the tests do not yet answer them fully.

Blocking:

1. **B3 — the disclosed window is wrong, in all three places, and contradicts itself.**
   `README.md:132-143` says a same-size write between the digest and `set_times` is not caught and
   then says "The window is the whole comparison read" (line 139); `crates/tracejit-cache/src/lib.rs:1221`
   and `PROJECT_STATE.md:775` repeat that bound, and the comment at `lib.rs:2317-2320` claims the
   second `fstat` reports a write through an open descriptor, which `set_times` makes false for the
   pre-`set_times` window. A write after the second `fstat` (`:2321`) is never observed at all. The
   correct statement is: the window starts at the comparison read and lasts as long as a writer holds
   the inode open, including after the hit is reported; a same-size write before `set_times` is
   masked by the elision's own `set_times`, and a same-size write after the second `fstat` is not
   checked. `crates/tracejit-cli/src/main.rs:84-87` is already accurate and can be the model.
2. **B4 — the B1 fix has no test that fails when it is reverted.** No test in the 8 new ones swaps
   the destination name after the comparison, and none calls `hash_descriptor` above its limit, so
   `Some(inode) → None` at `lib.rs:2370`, a hash of the path instead of the descriptor at `:1319`, and
   the removal of the growth guard at `:2271` all pass all 67 tests (`lib.rs:4265-4539`).

Recommended before merge: N8 (make the fallback failure keep the fallback's class, and fix the
`with_rollback_note` comment), N9 (extend or drop the "same either/or property" sentence), N10
(`O_NONBLOCK` or an `lstat` before the comparison open), N11 (drive the mid-apply fallback through
the existing fault hook), and the §4 environment wording.

Branch `review/tj-restore-001`; this section is a new commit on top of `58f57ea`, the only commit
made for this re-review. No PR was opened and `main` is still `ed18578`.

What I could not check: no Rust toolchain on this host, so nothing was built and no test, `cargo fmt`
or `clippy` result is reproduced; the binary behind `session.json` is identified by its committed
hash only; the race windows in B3 and N10 need a live concurrent writer and were derived from the
code, not observed; and the timing claims are this session's committed samples on one host, not
re-measured.

---

## 10. Third review at `6dfb0b0`: B3 and B4, and what they left

### 10.0 What I read, and what I did not do

Head `6dfb0b0d53224a30a7079e43b4e2b602397adb8cc`, three commits on top of `7c8864c`: `66779a4`
(cache, `PROJECT_STATE.md`, README), `7c682cd` (README, re-measurement) and `6dfb0b0` (one README
sentence). I read the whole `7c8864c..6dfb0b0` diff in a detached worktree of `refs/pull/91/head`:
`PROJECT_STATE.md` +18/−7, `crates/tracejit-cache/src/lib.rs` +232/−59, `README.md` +63/−46 and
`session.json` ±523 (data only). I recomputed every figure in §4 of the record from `session.json`
with `python3` (§10.5). No Rust toolchain is on this host, so nothing was built, no test ran, and no
`fmt` or `clippy` result is mine. Every statement below comes from reading the code or recomputing
the committed samples. `main` stayed at `ed18578`; I made no commit on the PR branch.

### 10.1 B3: the window is now right in all four places, and the fix added a false remedy (B5)

The old sentence is gone. `README.md:143-147`, `crates/tracejit-cache/src/lib.rs:1225-1232`,
`:2364-2368` and `PROJECT_STATE.md:772-780` now say that the exposure starts at the comparison read
and lasts while a writer holds that inode open, including after the hit is reported; that a
same-size write before `set_times` is masked by the elision's own `set_times`; and that one after the
second `fstat` is never read again. Each part is true of this head: `set_times` on the descriptor at
`:2360-2364`, the second `fstat` at `:2369-2372`, `verify_elided_timestamps` and `post_state_mismatch`
at `:2374-2415`, and the name-to-inode check at `:2418`. No place is left claiming the window is the
comparison read; `crates/tracejit-cli/src/main.rs:84-87` was already correct and is unchanged.

One statement in the same four places is false under the corrected description:

1. **B5 — a second full read does not close the exposure, and four places say it would.**
   `README.md:145-146` ("No surviving check closes it; a second full read after `set_times`, or an
   inode-level lock, would."), `crates/tracejit-cache/src/lib.rs:1231-1232` ("Closing it would take a
   second full read or an inode-level lock.") and `PROJECT_STATE.md:778` ("No surviving check closes
   it; a second full read would.") are new in `66779a4`; `README.md:283-286` ("Closing it would need
   a second full read, which costs what the restore costs, or a filesystem-level guarantee this
   design does not have") was older but is false under the new framing. A second full read catches the
   same-size write that `set_times` masked, up to that read, but the writer keeps its open descriptor
   and can write again after it. In-place reuse then publishes the same inode, so the delivered
   bytes still change. `flock` is advisory and cannot bind a writer that does not take it, so "an
   inode-level lock" does not close it either. Only publishing a new inode (that is the default
   restore) or a filesystem guarantee closes it. The cost half of the §7.2 sentence is also wrong
   by this record's own numbers: a full read is 5.604 ms median against the 27.902 ms restore
   (`README.md:175-176`). This is a text change only; the code does not change.

### 10.2 B4: the three tests fail under the three named mutations

Each test is at the head's own lines, and each is reachable only through the code path it names.

1. **`lib.rs:4498`, `the_elided_name_must_still_name_the_descriptor_that_was_read`.** The fixture
   opens the destination, renames the name aside, and writes a **different inode** with the same
   bytes, mode and `mtime` at the old name; it asserts the two identities differ, then expects
   `apply_elided_post_state` to return `OutputPrecondition`. With `:2418` relaxed from
   `Some(file_identity(&metadata))` to `None`, `verify_published_metadata` skips the inode comparison
   (`:5442-5455`), and its mode/uid/gid/nlink and attribute checks all pass on that fixture, so the
   call returns `Ok(())` and the `matches!` assertion fails. The mutation is pinned, and by reading
   the fixture I found no other precondition that can refuse it. The assertion names only the
   variant, not the reason (N14).
2. **`lib.rs:4547`, `the_digest_is_read_from_the_descriptor_not_from_the_name`.** The name is moved
   aside after the open and a different file takes it over; the comparison must still answer
   `Identical` from the descriptor. Under a path hash the answer is not `Identical`, so the test
   fails. Two limits on what it proves: `compare_open_destination` (`:2186`) takes no path at all, so
   the named mutation needs a signature change before it can be written; and the replacement is
   "different-post-state", 20 bytes against a 19-byte recorded size, so a path read is refused by
   the bound at `:2316-2319` before any digest can differ (N13).
3. **`lib.rs:4575`, `the_comparison_read_refuses_a_destination_that_grows_past_its_recorded_size`.**
   With `total > limit` at `:2316` deleted, `hash_descriptor` with a limit of 1 returns `Ok` and the
   test's `panic!` fires. The mutation is pinned. The test drives the helper directly, so it does
   not pin the caller's bound: replacing `state.recorded_size` with `u64::MAX` at `:2220` keeps all
   70 tests green (N12). Its doc comment says "grows while it is read" while the fixture is
   statically larger; the guard is the same line, so the pin stands.

B4 is closed for the three mutations I named in §9.3, and none of the three tests can pass with its
mutation in place, as far as reading the paths can settle without a build.

### 10.3 N8 is right in variant and wrong in path (B6); N9 is recorded and true

N8's class mapping is correct: `elision_fallback_failure` keeps an `OutputPrecondition` and turns
anything else into `RestorationRollback` (`lib.rs:2496-2502`), and `tracejit-core` retraces only an
`OutputPrecondition` and aborts on every other error (`core/lib.rs:830-843`).

2. **B6 — the `OutputPrecondition` arm rewrites the path core uses to decide fatality.**
   `lib.rs:2497-2499` builds the error with `path: path.to_path_buf()`, where `path` is the output
   whose *elision* failed, not the output the *fallback* refused. Core decides whether a refused
   precondition is fatal by asking whether that path is a recorded deletion
   (`core/lib.rs:830-843`, with the rule stated at `:826-829`). In a set with one matching file whose
   elision fails and one recorded deletion whose fallback check trips (for example the deletion's
   path reappears, refused at `lib.rs:5295-5330` or `:5383-5400`), the fallback's error names the
   deletion, but `elision_fallback_failure` reports it against the file. Core then retraces a
   refused deletion that the default path treats as fatal, and the retrace re-executes a command
   over a substituted deletion path. The same set on the default path aborts. The trigger needs a
   race on the deletion's path, but the divergence is the one core documents as forbidden. The fix
   is small: keep the fallback's own path in the `OutputPrecondition` arm and append the elision
   note to the reason; the existing `TRACEJIT_TEST_RESTORE_FAIL_PATH` hook can drive a test.
   `with_rollback_note` keeps its error's path (`:2512-2530`) and has no such problem.
3. **N8 has no test (N15).** No test in the 70 mentions `RestorationRollback`; reverting
   `lib.rs:2496-2502` to always build an `OutputPrecondition` keeps all 70 green, because the
   existing fallback test fails with an `OutputPrecondition` in staging.

N9 is recorded in `lib.rs:736-742`, `PROJECT_STATE.md:787-792` and `README.md:293-298`, and it is
true of the code: the timestamp loop at `lib.rs:835-843` runs before `restore_materialized`, and the
elided path writes no restore intent, so a `SIGKILL` in that loop leaves the earlier candidates with
the recorded timestamps and the rest with the comparison read's `atime`, and no marker. The stated
residue (`atime`, `ctime`) and the "no stale content" claim are correct, because every candidate's
bytes already equal the record. A known limit, accepted; no further action.

### 10.4 Tests at this head

`crates/tracejit-cache/src/lib.rs` has 70 `#[test]` functions (67 at `7c8864c`), no `#[ignore]`.
`crates/tracejit-cli/tests/linux_integration.rs` still has 98 and its file is byte-identical to
`7c8864c`. The only test-module hunk is `@@ -4412,6 +4472,119 @@`, additions only; every removed
line in `lib.rs` is production code (the comparison split and the fallback match). No existing test
was changed, and the README's "70 passed / 98 passed" matches the inventory. I did not run any of
them (§10.0).

### 10.5 The re-measurement

I recomputed every figure in `README.md` §4 from `session.json` at this head. All of them match.

| figure | record | recomputed from `session.json` |
| --- | --- | --- |
| sessions, hits, bytes, order | `off-1`, `on-1`, `on-2`, `off-2`; 25 hits; 16 777 216 B; off, on, on, off | same |
| `off-1` | 30.004 / 28.424 ms, share 0.9513, 0/25 elided, 0/25 inode | same |
| `on-1` | 7.111 / 5.597 ms, share 0.7851, 25/25, 25/25 | same |
| `on-2` | 7.163 / 5.629 ms, share 0.7834, 25/25, 25/25 | same |
| `off-2` | 29.411 / 27.886 ms, share 0.9499, 0/25, 0/25 | same |
| `off` arm | 29.423 / 27.902 ms, 0.9499, hit CV 16.58 %, share CV 2.02 % | same |
| `on` arm | 7.120 / 5.604 ms, 0.7842, hit CV 16.08 %, share CV 4.61 % | same |
| ratio of medians | 0.7871 on, 0.9483 off | same |
| difference | 22.303 ms hit (75.8 %), 22.298 ms restore | same |
| paired sessions | 22.893 ms and 22.248 ms | same |
| comparison share | 5.604 / 27.902 = 20.08 % | same |
| throughput | 16.78 MB in 5.604 ms ≈ 2.99 GB/s | 2993.9 MB/s |
| hit range | 25.329–55.854 ms off, 5.966–13.213 ms on | same |
| guard median per arm | ~1.07–1.08 ms | 1.0729 ms off, 1.0789 ms on |
| binary, hits per arm | `4a7eff8a…`, 50 | same |

The figures quoted in the request (30.004 ms off, 7.111 ms on, 22.303 ms difference, 20.08 %) are
the `off-1`/`on-1` session medians and the pooled difference and share, and all four are in the
record and in `session.json`.

4. **N16 — the environment count is described two ways.** `README.md:184-185` now says "one fixed
   seven-entry environment of six entries plus `GLIBC_TUNABLES` (seven in total, `measure.py:52-64`)".
   The dict at `measure.py:55-63` has exactly seven entries including `GLIBC_TUNABLES`, so the total
   is right, but `measure.py:54`'s docstring still reads "The same seven-entry environment TJ-EXP-002
   used, plus the tcache knob", which says eight. The sample figures are not affected. Non-blocking.

### 10.6 Verdict

**ACCEPT WITH CHANGES.** B3's window description is now true everywhere it appears and no place
claims the window is the comparison read. B4 is closed: each of the three tests fails under the
mutation it is named for, and the suite grew by those three only, with no existing test changed. The
re-measurement reproduces exactly from `session.json`. N8's variant mapping is right. N9 is recorded
and true.

What still blocks, and nothing else does:

* **B5** — the "second full read / inode-level lock would close it" remedy is false in four places
  (`README.md:145-146`, `README.md:283-286`, `lib.rs:1231-1232`, `PROJECT_STATE.md:778`) and
  contradicts the corrected window. Text only.
* **B6** — `elision_fallback_failure` (`lib.rs:2497-2499`) rewrites the fallback's path, so an
  `OutputPrecondition` that names a recorded deletion reaches core as a retrace instead of the fatal
  error the default path produces (`core/lib.rs:830-843`). Keep the fallback's path and add a test.

With those two in, nothing else blocks.

Branch `review/tj-restore-001`; this section is one new commit on top of `b3f43e2`. No PR was opened
and `main` is still `ed18578`.

What I could not check: no Rust toolchain here, so no build, no `cargo test` (70 cache, 98
integration), no `fmt` and no `clippy`; the mutation failures in §10.2 and the two race paths in §10.1
and §10.3 are read from the code, not observed; the timing figures are recomputed from the committed
`session.json`, not re-run; and the "2 vCPU, ext4" part of §4 is not in `session.json`.

---

## 11. Fourth review at `3b7dfbd`: B5 is fixed, B6 still blocks

### 11.0 What I read

The request names the parent `6df0b0b`; `origin/pr-91^` is `6df0b0d53224a30a7079e43b4e2b602397adb8cc`
(the §10 head), and no object `6df0b0b` exists in this repository, so I reviewed
`6df0b0d..3b7dfbd`. That is one commit, `3b7dfbdd9bb9462370e232752a6aaaf9b7f644be`, 4 files +142/−26:
`PROJECT_STATE.md` +8/−3, `crates/tracejit-cache/src/lib.rs` +108/−11, `README.md` +25/−11,
`measure.py` +1/−1. In `lib.rs` the only production lines touched are two comment blocks
(`:1229-1236` and `:2369-2373`); every other line of that file is in `mod tests`. `session.json` and
`linux_integration.rs` are unchanged, so the §10.5 recomputation and the measured binary
`4a7eff8a…` still describe this head: the release code is the same code with two comments edited.

The diff does **not** move the window start. The sentence that fixes it at the comparison read is
unchanged from `6df0b0d` (`README.md:144-146`, `PROJECT_STATE.md:776-777`; `lib.rs:1227-1229`
states the same bound), and §10 verified it, so no move was needed. Nothing in the commit depends on
a moved start, and no new claim rests on where the window begins.

I read the whole diff in a detached worktree of `refs/pull/91/head`, plus the head's call sites,
`elision_fallback_failure`, `open_destination`, `validate_output_precondition`, the three changed
tests and `tracejit-core`'s retrace rule. No Rust toolchain is on this host, so nothing was built,
no test ran, and no `fmt` or `clippy` result is mine. I made no commit on `main`; the local branch is
`30cb163` and `origin/main` is `ed18578`, neither touched by this review.

### 11.1 B5, line by line: the false remedy is gone

The finding was one sentence, repeated: a second full read, or an inode-level lock, would close the
writer window. At this head there are five places where the window and its remedy are stated. Each
claim, and whether it is true:

| site | new text | true? |
| --- | --- | --- |
| `lib.rs:1231-1235` | "Nothing on this path closes it: a second full read only moves the point at which the writer can act, and `flock` is advisory, so it cannot bind a writer that does not take it. Only publishing a new inode closes it, and that is what the default restore does — the remedy is the default path" | yes: the writer keeps its descriptor, so any later read still ends in a race it can write after; `flock`/`fcntl` locks are advisory; the elided path keeps the inode and the default path's `rename` publishes a new one |
| `lib.rs:2371-2373` | "the exposure is the writer's open descriptor, not this read, and it lasts while the writer holds that inode … No check here closes it; the default path does, by publishing a new inode" | yes |
| `README.md:146-151` | "Nothing on this path closes it, and this record offers no check that would … an inode-level lock does not bind a writer that does not take it, because `flock` is advisory. The one remedy is the default path … With the flag on, this window is an accepted limit, not a defect to be patched later" | yes |
| `README.md:289-294` (§7.2) | "No check on the elided path closes it. The remedy is the default restore, which publishes a new inode. A second read is not one … the writer keeps its descriptor and can write again after the second read" | yes; the old cost claim ("costs what the restore costs") is gone and the replacement uses 5.604 ms against 27.902 ms correctly |
| `PROJECT_STATE.md:777-781` | "No check on this path closes it: a second read only moves the point at which the writer acts, and `flock` is advisory. The remedy is the default path … an accepted limit, not a defect a later check is expected to fix" | yes |

The old sentence is gone from every place it stood. A search over the tree finds no remaining claim
that a second full read or an inode-level lock closes the window; `crates/tracejit-cli/src/main.rs:84-87`
and `README.md:65-70` were already correct and are unchanged. This is not a fix that only moves the
window or renames a class: it deletes the remedy, names the default path as the only way to get the
guarantee, and states the elided window as an accepted limit. The code agrees with it: the elided path
keeps the destination's inode (`an_output_that_already_matches_the_recorded_post_state_is_not_rewritten`
asserts it), and the default path publishes a new one (`one_record_through_both_policies_delivers_the_same_metadata`
asserts the inodes differ). **B5 is FIXED.**

One precision note, non-blocking (**N17**): "Only publishing a new inode closes it" is true of every
operation this path may perform, but not of every mechanism a filesystem has — an immutable inode
flag would also block a write through an open descriptor, and this code refuses that flag on
publication (`verify_published_metadata`, `inode_restriction_present`). And "which is why this flag
is opt-in" gives the window as the only reason; §7.4 records another (a rebuild session, `e = 0`,
pays the read for nothing). Neither sentence is a false remedy.

### 11.2 N13, N14, N15 and N16 against this head

| item | state | what changed, and what it now pins |
| --- | --- | --- |
| N13 | **FIXED** | `the_digest_is_read_from_the_descriptor_not_from_the_name` (`lib.rs:4559`) now puts `recorded-post-statE` — 19 bytes, one byte from the record — at the name, with the recorded mode and `mtime`, and asserts `len == recorded_size`, `post_state_mismatch` is `None` and `nanos(mtime) == state.modified` before the call. So a read through the name would pass the stat checks, reach `hash_descriptor`, and answer `Differs`; the assertion is `Identical`. The previous 20-byte fixture was refused by the size bound at `:2318-2323` before a digest could differ. The mutation is now reached |
| N14 | **FIXED** | `the_elided_name_must_still_name_the_descriptor_that_was_read` (`lib.rs:4503`) destructures the reason and asserts it contains `names inode D:I` and `staged d:i` built from the path's and the descriptor's identities. With `Some(file_identity(…))` relaxed to `None` the call returns `Ok`, the `let … else` panics, and the reason assertions are never reached. The reason strings are the ones `verify_published_metadata` builds |
| N15 | **FIXED** | `a_failed_fallback_keeps_the_class_it_failed_with` (`lib.rs:4648`) calls `elision_fallback_failure` directly. The refused-fallback half expects `OutputPrecondition` and checks both failures and "were put back"; the I/O half expects `RestorationRollback` and checks the path, the fallback's source and the failed put-back. Reverting the match to always build an `OutputPrecondition` fails the second half, and always building `RestorationRollback` fails the first. It does not catch B6: both errors are built with the same `Path::new("work/out.bin")`, so `assert_eq!(named, path)` cannot tell the two paths apart |
| N16 | **FIXED** | `measure.py:54` now says "six-entry … plus the tcache knob: seven in total", the dict at `:55-63` has exactly those seven keys including `GLIBC_TUNABLES`, and `README.md:189-190` cites the same range and total. No "seven-entry … plus" wording remains |

The cache crate has 71 `#[test]` functions at this head (70 at `6df0b0d`), none `#[ignore]`; the
integration file is byte-identical at 98. `README.md:242` ("71 passed") and `PROJECT_STATE.md:804`
("71 cache unit tests") match that inventory. I did not run any of them (§11.5).

### 11.3 The still-open items: N10, N11, B6

**B6 — blocking.** `elision_fallback_failure` still keeps the wrong path in its
`OutputPrecondition` arm: `lib.rs:2501-2504`, with `path: path.to_path_buf()` at `:2503`. The caller
passes `&path` from `lib.rs:841-843`, which is the *elided* output whose `apply_elided_post_state`
failed; the fallback's own `OutputPrecondition.path` is only copied into the reason text. Core
decides fatality from the path: a refused precondition is a retrace unless some recorded output with
that path has `content.is_none()` (`crates/tracejit-core/src/lib.rs:829-843`). So with one matching
file whose elision fails and one recorded deletion whose fallback check trips (the deletion's path is
recreated after its unlink, refused at `lib.rs:5496-5498`), the fallback's error names the deletion, the
mapping reports the file, and core retraces a command the default path aborts. The retrace re-executes
the command over the substituted deletion path — the exact divergence the core comment forbids. The
new class test cannot see it because it uses one path for both errors. No test names the fallback's
path. The fix is small: destructure `CacheError::OutputPrecondition { path, .. }` from `fallback` and
use that path, and add a two-path unit test. `README.md:314-319` discloses B6 correctly, though its
line reference (`:2497-2499`) is now `:2501-2504`. Nothing in this commit touches the arm. Blocking
because a refused deletion is retraced instead of aborted, which is the fail-closed rule core states.

**N10 — non-blocking.** `open_destination` (`lib.rs:2154-2166`) opens `O_RDONLY|O_NOFOLLOW` and only
then `fstat`s the type; `open(O_RDONLY)` on a FIFO blocks until a writer appears, so a path swapped to
a FIFO after `validate_output_precondition` (`lib.rs:799`) and before the comparison open (`:1295`)
hangs the hit. The fix is `O_NONBLOCK` on that open — an `lstat` first still leaves the race — and the
`fstat` then refuses the FIFO as not a regular file. Non-blocking: the window needs a concurrent swap,
it serves no wrong byte, and the flag is off by default. It is not strictly an elision-only hazard:
`validate_output_precondition` itself opens the destination write-only (`:1822-1828`), which a FIFO
would also block, and that line is shared with the default path. So this is a second racy blocking
open, not the first. It is not disclosed in §7; it should be, and `O_NONBLOCK` should be fixed before
the flag is ever default-on.

**N11 — non-blocking.** `a_failed_fallback_puts_back_the_timestamps_the_elision_applied` still fails
the fallback in `stage_output` (the recorded `atime` is before the Unix epoch, refused in
`recorded_file_times`), so the fallback never renames anything. No test drives the fallback's apply
loop through `TRACEJIT_TEST_RESTORE_FAIL_PATH` and then checks the elided timestamps are put back and
the class is kept. What N11 asked for is coverage of that ordering. The mapping is now directly
tested (N15), the rollback is the same one the default path uses, and no behavior is left unread, so
this is a test gap, not a defect. It stays open and is worth a test; it does not block.

### 11.4 Would any test catch a regression of the false-remedy defect?

No. The defect was a statement in comments and Markdown. `lib.rs` has no fenced code block, so
`cargo test --doc` has nothing to run, and no test reads these files. The two thread-using tests are
`concurrent_restores_of_one_record_all_produce_the_cached_bytes` and
`concurrent_first_initialization_never_refuses_its_own_marker`; neither holds a destination
descriptor across an elision and writes through it afterwards. A person could re-add "a second full
read would close it" and all 71 tests would stay green.

The behavior the text describes is pinned on one side only: the elided path must keep the inode
(`an_output_that_already_matches_the_recorded_post_state_is_not_rewritten`), so code that started
publishing a new inode on the elided path would fail. The text has no pin. A deterministic test
could pin the limit itself — hold a write descriptor, elide, write, read the path and see the new
bytes — but that fixes the limitation as expected behavior and still would not stop the sentence
from being re-added. So no test would catch the defect, and none would catch B6 either: the new
class test passes whether or not the path is fixed.

### 11.5 Verdict for `3b7dfbdd9bb9462370e232752a6aaaf9b7f644be`

**CHANGES REQUIRED.** Merge clearance is **not granted** for this exact head: B6 is still in the
code, unchanged, and the commit's own record discloses it. Everything else the commit claims holds.
The false remedy is gone from all five places and the replacement is true; N13, N14, N15 and N16 are
fixed; B3 and B4 stay closed; the production path is the reviewed one, so §10.5's recomputation still
stands and no re-measurement is needed.

Blocking, and nothing else:

* **B6** — `elision_fallback_failure` reports the elided output's path, not the fallback's
  (`lib.rs:2501-2504`), so a refused recorded deletion reaches core as a retrace instead of the
  fatal error the default path gives (`core/lib.rs:829-843`). Keep the fallback's path and add a
  test with two different paths.

Non-blocking: N10 (`O_NONBLOCK` on the comparison open, plus a §7 disclosure), N11 (a mid-apply
fallback test), N17 (two phrases broader than the code).

What only the owner can decide: whether B6's trigger (a race on the elided file and on the deletion's
path at once) is worth a documented limit rather than a fix — I advise the fix, because core's rule
is explicit and the divergence is the one it forbids; whether N10's hang is acceptable for an opt-in
flag used in untrusted workspaces, which should at least be disclosed; and whether the flag may ever
default on while §2's window stands.

Branch `review/tj-restore-001`; this section is one new commit on top of `448ca98`. No PR was opened,
and I did not touch `main` (local `30cb163`, `origin/main` `ed18578`).

What I could not check: no Rust toolchain here, so no build, no `cargo test` (71 cache, 98
integration), no `fmt` and no `clippy`; the 71 is an inventory, not a run; the N13 and N14 mutation
failures and B6's double race are read from the code, not observed; the FIFO hang is POSIX semantics,
not a run; and the writer window is unchanged and still not observed.

---

## 12. Fifth review at `b070ee6`: B6 and N10 are fixed, nothing blocks

### 12.0 What I read

One commit on top of §11's head: `3b7dfbd..b070ee6`, `b070ee64c84612f14f75083fa93870f272be82e2`,
3 files +123/−21 — `PROJECT_STATE.md` +18/−9, `crates/tracejit-cache/src/lib.rs` +88/−5,
`research/tj-restore-001/README.md` +17/−7. `lib.rs` has exactly two production edits: the open
flag (`:2167`) and the `OutputPrecondition` arm of `elision_fallback_failure` (`:2516-2521`). The
rest is two doc-comment blocks (11 lines) and two new tests (66 lines). The five removed `lib.rs`
lines are the two old doc lines, the old `custom_flags` line and the two old arm lines, so no test
line was removed or changed. `session.json`, `linux_integration.rs`, `crates/tracejit-core` and
`crates/tracejit-cli/src/main.rs` are untouched. The cache crate has 73 `#[test]` functions at
this head (71 at `3b7dfbd`), none `#[ignore]`, and `README.md:250` and `PROJECT_STATE.md:813` both
say 73.

I read the whole diff and the head's call sites in a detached worktree of `refs/pull/91/head`, plus
`tracejit-core`'s retrace rule. I did not check out or edit the PR branch, made no push to it, and
touched neither `main` (`30cb163`) nor `origin/main` (`ed18578`).

### 12.1 B6: FIXED

The arm now destructures the fallback's own path:

```rust
match fallback {
    CacheError::OutputPrecondition { path: refused, .. } => CacheError::OutputPrecondition {
        path: refused.clone(),
        reason,
    },
```

Core reads that field and only that field: `tracejit-core/src/lib.rs:829-843` binds
`CacheError::OutputPrecondition { path, .. }` and sets `deletion` when `candidate.outputs` holds an
output with `output.path == *path && output.content.is_none()`; `deletion` returns the error, and
everything else retraces.

| question | answer |
| --- | --- |
| does core's fatality decision read this path? | yes: `output.path == *path` uses the error's field, nothing else |
| does a refused recorded deletion stay fatal? | yes. The fallback is `restore_materialized`, which does not re-run `validate_output_precondition` (that runs once, at `:799`, before the policy split), so the deletion refusal that can arrive as the fallback error comes from `verify_published_metadata` (`:5563`; deletion branches `:5570-5582`: "the deleted output cannot be re-inspected after restore" and "the deleted output is present after restore"), each built with `path: output.path.clone()`. With the fix core sees a recorded deletion and returns the error, the same outcome the default path gives for the same refusal. Before it, the mapping replaced that path with the elided file's, core found `content: Some`, and retraced over the substituted deletion path |
| is a refused replacement still retraced? | yes: the path is the replacement's, `content` is `Some`, `deletion` is false, and core records a refusal and retraces, as the default path does |
| is the class still the fallback's? | yes, the mapping still keys on `fallback` only; `RestorationRollback` stays fatal, and `with_rollback_note` keeps an existing path |
| is the elided path still visible? | yes, in the reason: `{elision}` and `{fallback}` both format through `CacheError`'s Display (`lib.rs:30-31`, "cached output precondition failed at {path}: {reason}"), so the operator sees both paths while core reads the fallback's |

This is a change to the value that decides the class, not a renamed class or a moved window.
**B6 is FIXED.** It cannot change the default path: `elision_fallback_failure` has one production
caller, `:860`, on the elision path.

### 12.2 N10: FIXED for the site §11 named

`open_destination` (`:2161-2170`) now opens `O_RDONLY|O_NOFOLLOW|O_NONBLOCK` (`:2167`). A
destination swapped for a FIFO after the validation returns from `open` at once with a descriptor;
`compare_open_destination` (`:2196`) calls `descriptor.metadata()` first and `post_state_mismatch`
refuses "not a regular file of the recorded type" before `hash_descriptor` is reached, so the
answer is `NotApplicable` and no read happens on the FIFO. On a regular file the kernel ignores
`O_NONBLOCK`, so the open, the `fstat`, the bounded digest read and `set_times` are unchanged, and
the descriptor is still the one file description the whole decision uses. An `open` error was
already mapped to `NotApplicable` (`:1293-1296`), so every remaining open error still fails closed.
**N10 is FIXED.**

### 12.3 The two tests the author cites

| test | fails if its fix is removed? | catches the defect returning elsewhere? |
| --- | --- | --- |
| `a_refused_fallback_names_the_path_the_fallback_refused` (`:4737`) | **yes.** Restoring `path: path.to_path_buf()` makes `assert_eq!(path, refused)` fail (the value is `work/out.bin`) and `assert_ne!(path, elided)` fail. The two-path fixture is exactly what the class test lacks, because it builds both errors from one `Path::new("work/out.bin")` | **no.** It calls `elision_fallback_failure` directly: it cannot see a caller that hands it a different error, a change to core's rule at `:829-843`, or a new construction site. No test drives `restore_outputs` through core's deletion decision, so the end-to-end abort is pinned nowhere. The regression surface is small — `:860` is the only production call — but the test pins the function, not the outcome |
| `a_destination_swapped_for_a_fifo_is_refused_without_waiting` (`:4426`) | **yes, from reading.** Without `O_NONBLOCK` the spawned thread blocks in `open(O_RDONLY)` on a FIFO with no writer, `recv_timeout(10 s)` returns `Err`, and `.expect` panics, so the test fails in about ten seconds instead of hanging the suite. `Cache` holds a `Connection` and a `Cell`, so it is `Send` and the closure compiles | **no.** It calls `destination_matches_post_state`, so it never enters `validate_output_precondition`: the residual hang in §12.4 would pass it. Its `assert!(refused)` half is also weaker than the timeout — if the type check were removed, `hash_descriptor`'s `EAGAIN` on a non-blocking FIFO is mapped to `NotApplicable` too — so the timeout is the real pin, and the test's doc comment says so |

Both tests fail when their fix is reverted, which is what the author claims. Neither would catch the
same defect in a different place.

### 12.4 The shared validation open: correctly deferred, not blocking

`validate_output_precondition` (`:1772`) `lstat`s, refuses a non-regular file and a multi-linked one,
then opens the destination write-only at `:1823-1831`. A FIFO swapped in after the `lstat` blocks
that open (a writer-less `O_WRONLY` open waits for a reader). The function runs for every output on
every restore, at `:799` before the policy split, so both paths carry the window.

It is **not** blocking for this PR, and the reason is provenance, not the author's framing:
`git show ed18578:crates/tracejit-cache/src/lib.rs` carries the identical `lstat`-then-write-open at
`main:1543-1571`, reason string included. This branch neither adds that open nor widens the window
between its check and its `open`; the default restore has had it since before the PR. A pre-existing
hang on `main` is not a regression this PR has to repair, and refusing clearance over it would be
refusing clearance for `main`.

Deferral is acceptable here because the record says what the code does: §7 item 8 calls it "the
second blocking open, on the shared path", says it is "shared with the default path and still blocks,
on both paths", and calls it "named here, not fixed". It does not present a pre-existing default-path
hang as an elision limit, which is the failure that would make a deferral wrong.

It is still a real defect and should be tracked on its own: the fix is one flag (`O_NONBLOCK` on that
open; a writer-less `O_WRONLY|O_NONBLOCK` returns `ENXIO`, which the existing `map_err` already turns
into an `OutputPrecondition`) plus a test, and unlike §12.3's FIFO test it would cover the default
path. Severity: a hang, no wrong byte, needs the race. I advise its own issue, fixed before the flag
is ever default-on — not a change to this PR.

### 12.5 N11, N17 and the old measurement

**N11 — still open, non-blocking.** Unchanged: `a_failed_fallback_puts_back_the_timestamps_the_elision_applied`
still fails the fallback inside `stage_output` through the negative recorded `atime`, and
`TRACEJIT_TEST_RESTORE_FAIL_PATH` still appears only in the hook and its doc (`:950`, `:2972`,
`:3003`, `:3076`); no test sets it. The ordering N11 asked for — a put-back after a failure inside
the fallback's own apply loop — has no test. The class mapping is tested directly, the rollback is
the one the default path uses, and no behaviour here is unread, so this is coverage, not a defect.

**N17 — still open, non-blocking.** This commit does not touch the two phrases §11 named, so they are
as broad as they were: "Only publishing a new inode closes it" and "which is why this flag is
opt-in". Neither is a false remedy.

**The measurement — acceptable for this merge.** The figures come from a binary built before the two
production edits. Both edits are off the work of a successful hit: `O_NONBLOCK` is ignored for a
regular file (same syscalls, same bytes read), and the error arm runs only on a restore that already
failed. So the numbers describe the same work — but that is my reading, not a run, and
`4a7eff8a…` is not this head's binary. The record now says so in both places (README §4 "Not
re-measured after the fourth review"; `PROJECT_STATE.md` "before the fourth review's two production
edits"), which is what a record has to do when the build and the claim part company. Two conditions:
re-run before the flag defaults on or before a release quotes these numbers, and CI green on
`b070ee6`.

Nit, non-blocking: `PROJECT_STATE.md` has a triple space in "change.   `cargo test --workspace`"
and breaks "`fstat`s it," onto its own line mid-sentence.

### 12.6 Verdict for `b070ee64c84612f14f75083fa93870f272be82e2`

**ACCEPT.** Merge clearance is **granted** for exactly this head, provided the owner's CI run (fmt,
clippy, `cargo test --workspace`, the 98 `linux_integration` tests) is green on it: there is no Rust
toolchain here and I ran nothing.

Blocking: none. B6 is fixed at the value core reads, so a refused recorded deletion is fatal again
and a refused replacement is still retraced; N10 is fixed where §11 raised it; both are pinned by
tests that fail when the fix is reverted.

Non-blocking and carried forward: §7 item 8 (the shared validation open, pre-existing on `main` and
now disclosed), N11 (a mid-apply fallback test), N17 (two phrases broader than the code), the two
test-precision notes in §12.3, and the re-measurement condition in §12.5.

What only the owner can decide: whether the shared validation open gets its own issue now or waits —
I advise its own issue, because it affects the default path today; whether a session runs on this
head before the flag is ever default-on; and whether the flag may default on while §2's writer
window stands.

What I could not check: no Rust toolchain here, so no build, no `cargo test` (73 cache, 98
integration), no `fmt` and no `clippy`; the 73 and the 98 are inventories, not runs; the two mutation
failures and the FIFO non-wait are read from the code and from POSIX semantics, not observed; the
writer window is unchanged and still not observed.
