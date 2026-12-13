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
